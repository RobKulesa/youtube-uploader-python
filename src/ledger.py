"""Durable side-effect journal. Serialize organizers per channel, not upload workers."""

import hashlib
from uuid import uuid4
from contextlib import closing, contextmanager
from src import database as db
from src.youtube.playlists import Review


@contextmanager
def channel_lock(channel):
    with closing(db.connect()) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_try_advisory_lock(hashtextextended(%s,0))", (channel,)
            )
            if not cur.fetchone()[0]:
                raise Review("Another job is active on this channel.")
        yield


def fingerprint(path):
    stat = path.stat()
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    after = path.stat()
    if not stat.st_size or (stat.st_size, stat.st_mtime_ns) != (
        after.st_size,
        after.st_mtime_ns,
    ):
        raise Review("File is empty or changed during verification.")
    return stat.st_size, stat.st_mtime_ns, digest


def event(channel, folder):
    rows = db.query(
        """SELECT e.*,p.playlist_id FROM events e
        LEFT JOIN playlists p ON p.id=e.playlist_fk WHERE channel=%s AND folder=%s""",
        (channel, folder),
    )
    return rows[0] if rows else None


def prepare(channel, folder, title, privacy, files, *, importing=False):
    existing = event(channel, folder)
    if existing and (existing["privacy"] != privacy or existing["title"] != title):
        raise Review("Existing event settings differ. Check folder and privacy.")
    old = (
        {
            r["filename"]: r
            for r in db.query(
                "SELECT * FROM recordings WHERE event_id=%s", (existing["id"],)
            )
        }
        if existing
        else {}
    )
    # Hash outside the transaction. Reuse a fingerprint only for an unchanged stat.
    info = []
    for path in files:
        row = old.get(path.name)
        stat = path.stat()
        if row and (row["size"], row["mtime_ns"]) == (stat.st_size, stat.st_mtime_ns):
            data = row["size"], row["mtime_ns"], row["digest"]
        else:
            data = fingerprint(path)
        info.append((path, *data))
    with db.transaction() as cur:
        ev = db.one(
            cur,
            """INSERT INTO events(channel,folder,title,privacy,generation)
            VALUES (%s,%s,%s,%s,1) ON CONFLICT(channel,folder) DO UPDATE
            SET generation=events.generation+1 RETURNING *""",
            (channel, folder, title, privacy),
        )
        if importing:
            cur.execute(
                "UPDATE events SET state='needs_review' WHERE id=%s", (ev["id"],)
            )
        seen = set()
        for index, (path, size, mtime, digest) in enumerate(info):
            if digest in seen:
                raise Review("Duplicate file content within this event.")
            seen.add(digest)
            cur.execute(
                """SELECT r.* FROM recordings r JOIN events e ON r.event_id=e.id
                  WHERE e.channel=%s AND r.digest=%s""",
                (channel, digest),
            )
            matching = cur.fetchall()
            if len(matching) > 1 or (matching and matching[0]["event_id"] != ev["id"]):
                raise Review(
                    "Possible event rename or duplicate content. Review existing event."
                )
            prior = old.get(path.name)
            if prior and prior["digest"] != digest:
                raise Review("File replaced at a known path. Review before upload.")
            if matching:
                db.one(
                    cur,
                    """UPDATE recordings SET filename=%s,mtime_ns=%s,ordinal=%s
                      WHERE id=%s RETURNING id""",
                    (path.name, mtime, index, matching[0]["id"]),
                )
            else:
                if not importing:
                    cur.execute(
                        """SELECT id FROM uploads WHERE filename=%s
                        AND status IN ('PENDING','UPLOADED') LIMIT 1""",
                        (path.name,),
                    )
                    if cur.fetchone():
                        raise Review(
                            "Unmapped historical file. Use migrate-history before uploading."
                        )
                db.one(
                    cur,
                    """INSERT INTO recordings(event_id,filename,size,mtime_ns,digest,title,ordinal)
                      VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (
                        ev["id"],
                        path.name,
                        size,
                        mtime,
                        digest,
                        path.stem.replace("_", " ").replace(":", "/"),
                        index,
                    ),
                )
        if not importing and any(r["digest"] not in seen for r in old.values()):
            raise Review("Previously tracked file missing. Restore it or review event.")
    return Ledger(ev["id"], ev["generation"])


class Ledger:
    def __init__(self, event_id, generation):
        self.id = event_id
        self.generation = generation

    @contextmanager
    def write(self):
        with db.transaction() as cur:
            db.one(
                cur,
                "SELECT id FROM events WHERE id=%s AND generation=%s FOR UPDATE",
                (self.id, self.generation),
            )
            yield cur

    def recordings(self):
        return db.query(
            "SELECT * FROM recordings WHERE event_id=%s ORDER BY ordinal", (self.id,)
        )

    def begin(self, action, target):
        with self.write() as cur:
            cur.execute(
                """INSERT INTO operations(event_id,action,target,generation,state)
              VALUES (%s,%s,%s,%s,'in_progress')
              ON CONFLICT(event_id,action,target) DO UPDATE SET state='in_progress',
              generation=excluded.generation,updated=now()
              WHERE operations.state='retryable' OR (operations.action='move' AND operations.state='confirmed')""",
                (self.id, action, str(target), self.generation),
            )
            if cur.rowcount != 1:
                raise Review(f"Unresolved {action} for event {self.id}. Run reconcile.")
            if action == "upload":
                return db.one(
                    cur,
                    """INSERT INTO upload_attempts(recording_id,generation,state,
                    started,heartbeat,lease_until,session_ref,final_possible) VALUES (%s,%s,'active',now(),now(),
                    now()+interval '10 minutes',%s,false) RETURNING id""",
                    (target, self.generation, uuid4().hex),
                )["id"]

    def _confirm(self, cur, action, target, remote):
        cur.execute(
            """UPDATE operations SET state='confirmed',remote_id=%s,updated=now()
               WHERE event_id=%s AND action=%s AND target=%s""",
            (remote, self.id, action, str(target)),
        )

    def finish(self, action, target, remote):
        with self.write() as cur:
            self._confirm(cur, action, target, remote)

    def link_playlist(self, remote):
        with self.write() as cur:
            pl = db.one(
                cur,
                """INSERT INTO playlists(playlist_id,title,privacy)
                SELECT %s,title,privacy FROM events WHERE id=%s
                ON CONFLICT(playlist_id) DO UPDATE SET playlist_id=excluded.playlist_id RETURNING id""",
                (remote, self.id),
            )
            db.one(
                cur,
                """UPDATE events SET playlist_fk=%s WHERE id=%s AND
                (playlist_fk IS NULL OR playlist_fk=%s) RETURNING id""",
                (pl["id"], self.id, pl["id"]),
            )
            self._confirm(cur, "create", self.id, remote)

    def video(self, recording, remote):
        with self.write() as cur:
            db.one(
                cur,
                """UPDATE recordings SET video_id=%s WHERE id=%s AND event_id=%s
                    AND (video_id IS NULL OR video_id=%s) RETURNING id""",
                (remote, recording, self.id, remote),
            )
            cur.execute(
                """UPDATE upload_attempts SET state='confirmed',finished=now(),
                    acknowledged=(SELECT size FROM recordings WHERE id=recording_id),
                    lease_until=NULL,session_ref=NULL
                    WHERE recording_id=%s AND state='active'""",
                (recording,),
            )
            self._confirm(cur, "upload", recording, remote)

    def known(self):
        return {
            r["video_id"]
            for r in db.query(
                """SELECT r.video_id FROM playlist_items i
                JOIN recordings r ON i.recording_id=r.id WHERE r.event_id=%s""",
                (self.id,),
            )
        }

    def observe(self, video, item):
        with self.write() as cur:
            db.one(
                cur,
                """INSERT INTO playlist_items(playlist_fk,recording_id,ordinal,remote_id)
              SELECT e.playlist_fk,r.id,r.ordinal,%s FROM recordings r JOIN events e ON r.event_id=e.id
              WHERE e.id=%s AND r.video_id=%s ON CONFLICT(playlist_fk,recording_id) DO UPDATE
              SET remote_id=excluded.remote_id,ordinal=excluded.ordinal,verified=now() RETURNING remote_id""",
                (item, self.id, video),
            )
            self._confirm(cur, "insert", video, item)

    def claim(self, recording):
        with self.write() as cur:
            db.one(
                cur,
                "SELECT id FROM recordings WHERE id=%s AND event_id=%s AND video_id IS NULL FOR UPDATE",
                (recording, self.id),
            )
            cur.execute(
                """SELECT a.* FROM upload_attempts a JOIN recordings r ON r.id=a.recording_id
                WHERE a.recording_id=%s AND r.event_id=%s AND r.video_id IS NULL
                AND a.state='active' FOR UPDATE""",
                (recording, self.id),
            )
            attempt = cur.fetchone()
            if attempt:
                if attempt["generation"] == self.generation:
                    raise Review("Recording already claimed.")
                return db.one(
                    cur,
                    """UPDATE upload_attempts SET generation=%s,heartbeat=now(),
                  lease_until=now()+interval '10 minutes' WHERE id=%s RETURNING *""",
                    (self.generation, attempt["id"]),
                )
        attempt_id = self.begin("upload", recording)
        return db.query("SELECT * FROM upload_attempts WHERE id=%s", (attempt_id,))[0]

    def checkpoint(self, attempt, offset, final_possible):
        with self.write() as cur:
            db.one(
                cur,
                """UPDATE upload_attempts SET acknowledged=%s,final_possible=%s,
                   heartbeat=now(),lease_until=now()+interval '10 minutes'
                   WHERE id=%s AND generation=%s AND state='active' RETURNING id""",
                (offset, final_possible, attempt, self.generation),
            )

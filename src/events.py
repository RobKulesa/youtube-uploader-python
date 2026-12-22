"""Event planning is independent of upload completion order."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import os
import argparse
import json
from src import database as db
from src.ledger import Ledger, channel_lock, event, prepare
from src.youtube import auth, playlists
from src.youtube.playlists import Review
from src.youtube.upload_video import send, STOP


def processed(api, ledger, rows, privacy, channel):
    ids = [row["video_id"] for row in rows]
    statuses = {}
    for i in range(0, len(ids), 50):
        response = (
            api.videos()
            .list(part="snippet,status,processingDetails", id=",".join(ids[i : i + 50]))
            .execute()
        )
        for video in response.get("items", []):
            if (
                video["snippet"]["channelId"] != channel
                or video["status"]["privacyStatus"] != privacy
            ):
                raise Review(
                    "Video ownership or visibility changed. Check YouTube Studio."
                )
            status = video["status"]["uploadStatus"]
            if status in ("rejected", "failed", "deleted"):
                raise Review("Video unavailable. Check YouTube Studio.")
            state = video.get("processingDetails", {}).get("processingStatus")
            if state in ("failed", "terminated"):
                raise Review("Video processing failed. Check YouTube Studio.")
            statuses[video["id"]] = state or (
                "succeeded" if status == "processed" else "processing"
            )
    with ledger.write() as cur:
        for row in rows:
            db.one(
                cur,
                "UPDATE recordings SET processing=%s WHERE id=%s RETURNING id",
                (statuses.get(row["video_id"], "pending"), row["id"]),
            )
    return all(statuses.get(video) == "succeeded" for video in ids)


def run(command, args, files):
    channel = os.environ["YOUTUBE_CHANNEL_ID"]
    credentials = auth.load_verified()
    api = auth.get_authenticated_service(credentials)
    folder = args.directory.resolve().name
    if args.directory.resolve() == Path("/videos") and args.playlist:
        folder = args.playlist
    title = args.playlist or folder
    if not title:
        raise Review("Specify an event title.")
    with channel_lock(channel):
        prior = event(channel, folder)
        if prior and prior["state"] == "needs_review":
            raise Review("Incomplete history import. Finish migrate-history first.")
        saved = prior and prior["playlist_id"]
        if not saved and db.query("SELECT id FROM playlists WHERE title=%s", (title,)):
            raise Review(
                "Historical playlist found. Import verified history before running."
            )
        remote = playlists.resolve(api, channel, title, args.privacy, saved)
        if args.dry_run:
            existing = Ledger(prior["id"], prior["generation"]) if prior else None
            rows = existing.recordings() if existing else []
            by_name = {r["filename"]: r["video_id"] for r in rows}
            desired = []
            for path in files:
                video = by_name.get(path.name)
                print(path.name, video or "unmapped")
                if video:
                    desired.append(video)
            if remote:
                playlists.sync(api, remote, desired, existing.known())
            else:
                print("No linked playlist.")
            return 0

        sync_only = command == "sync-playlist"
        if sync_only and not remote:
            raise Review("Link an existing playlist first.")
        ledger = prepare(channel, folder, title, args.privacy, files)
        print(f"Event {ledger.id}: {title}", flush=True)
        if STOP.is_set():
            raise Review("Shutdown requested.")
        manifest = getattr(args, "manifest", None)
        if manifest:
            from src.discovery import snapshot

            if snapshot(args.directory) != (manifest, files):
                raise Review("Folder changed during preparation.")
        if not remote:
            ledger.begin("create", ledger.id)
            remote = playlists.create(api, title, args.privacy)
            ledger.link_playlist(remote)
        failures = []
        if not sync_only:
            with ThreadPoolExecutor(max_workers=args.concurrent_uploads) as pool:
                jobs = {
                    pool.submit(
                        send,
                        r,
                        args.directory / r["filename"],
                        args.privacy,
                        credentials,
                        ledger,
                    ): r
                    for r in ledger.recordings()
                    if not r["video_id"]
                }
                for job in as_completed(jobs):
                    try:
                        job.result()
                    except Exception as exc:
                        reason = (
                            str(exc)
                            if isinstance(exc, (auth.AuthError, Review))
                            else type(exc).__name__
                        )
                        print(f"Recording {jobs[job]['id']} incomplete ({reason})")
                        failures.append(exc)
                        if STOP.is_set() or not isinstance(exc, Review):
                            for pending in jobs:
                                pending.cancel()
        if STOP.is_set():
            raise Review("Work paused. Resolve any errors and resume this event.")
        rows = ledger.recordings()
        print(
            f"Uploaded {sum(bool(row['video_id']) for row in rows)}/{len(rows)} recordings."
        )
        desired = [r["video_id"] for r in rows if r["video_id"]]
        playlists.sync(
            api, remote, desired, ledger.known(), ledger=ledger, reorder=args.reorder
        )
        if failures or len(desired) != len(rows):
            raise Review("Incomplete recordings. Check reconcile before retrying.")
        ready = processed(api, ledger, rows, args.privacy, channel)
        with ledger.write() as cur:
            db.one(
                cur,
                "UPDATE events SET state=%s,manifest=%s WHERE id=%s RETURNING id",
                ("complete" if ready else "processing", manifest, ledger.id),
            )
        if not ready:
            print("Waiting for YouTube processing. Run again to recheck.")
        elif args.privacy == "private":
            print(f"Verified {len(rows)} private videos. Playlist remains private.")
        else:
            print(
                f"Ready to watch ({len(rows)} videos). 4K may take longer. https://www.youtube.com/playlist?list={remote}"
            )
        return 0


def verify_video(api, channel, video):
    rows = api.videos().list(part="snippet", id=video).execute()["items"]
    if len(rows) != 1 or rows[0]["snippet"]["channelId"] != channel:
        raise Review("Cannot verify channel ownership of the video.")


def reconcile(argv):
    parser = argparse.ArgumentParser(prog="uploader reconcile")
    parser.add_argument("--event", type=int, required=True)
    parser.add_argument("--recording", type=int)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--link-playlist")
    group.add_argument("--link-video")
    group.add_argument(
        "--confirm-absent", choices=["create", "upload", "insert", "move"]
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    channel = os.environ["YOUTUBE_CHANNEL_ID"]
    api = auth.get_authenticated_service(auth.load_verified())
    with channel_lock(channel):
        events = db.query(
            "SELECT * FROM events WHERE id=%s AND channel=%s", (args.event, channel)
        )
        if not events:
            raise Review("Unknown event.")
        ev = events[0]
        ledger = Ledger(ev["id"], ev["generation"])
        for r in ledger.recordings():
            print(r["id"], r["filename"], r["video_id"])
        print(
            db.query(
                "SELECT action,target,state FROM operations WHERE event_id=%s AND state!='confirmed'",
                (ledger.id,),
            )
        )
        if args.dry_run:
            return 0
        if args.link_playlist:
            playlists.resolve(
                api, channel, ev["title"], ev["privacy"], args.link_playlist
            )
            ledger.link_playlist(args.link_playlist)
        elif args.link_video and args.recording:
            verify_video(api, channel, args.link_video)
            ledger.video(args.recording, args.link_video)
        elif args.confirm_absent:
            action = args.confirm_absent
            target = ledger.id
            if action != "create":
                row = next(
                    (r for r in ledger.recordings() if r["id"] == args.recording), None
                )
                if not row:
                    raise Review("Supply the affected recording ID.")
                target = row["id"] if action == "upload" else row["video_id"]
            with ledger.write() as cur:
                db.one(
                    cur,
                    """UPDATE operations SET state='retryable',updated=now() WHERE event_id=%s
                    AND action=%s AND target=%s AND state IN ('in_progress','needs_review') RETURNING target""",
                    (ledger.id, action, str(target)),
                )
                if action == "upload":
                    cur.execute(
                        """UPDATE upload_attempts SET state='failed',finished=now()
                        WHERE recording_id=%s AND state='active'""",
                        (target,),
                    )
        elif args.link_video:
            raise Review("Supply --recording with --link-video.")
    return 0


def migrate(argv):
    parser = argparse.ArgumentParser(prog="uploader migrate-history")
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--mapping", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--apply", action="store_true")
    group.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    print(
        db.query("""SELECT status,count(*) attempts,count(video_id) with_id
               FROM uploads GROUP BY status""")
    )
    remaining = db.query("""SELECT u.id,u.filename,u.video_id FROM uploads u LEFT JOIN upload_attempts a
              ON u.id=a.legacy_id WHERE a.id IS NULL ORDER BY u.id""")
    print("Unresolved legacy rows:", len(remaining))
    if not args.mapping:
        for r in remaining:
            print(r["id"], r["filename"], r["video_id"])
        return 0
    if not args.directory:
        raise Review("Supply the event directory for the reviewed mapping.")
    channel = os.environ["YOUTUBE_CHANNEL_ID"]
    api = auth.get_authenticated_service(auth.load_verified())
    mapping = json.loads(args.mapping.read_text(encoding="utf8"))
    with channel_lock(channel):
        import_event(args.directory, mapping, api, channel, args.apply)
    return 0


def import_event(folder, mapping, api, channel, apply):
    title = folder.name
    remote = mapping["playlist_id"]
    privacy = mapping["privacy"]
    playlists.resolve(api, channel, title, privacy, remote)
    items = playlists.members(api, remote)
    existing = event(channel, title)
    if existing and existing["playlist_id"] not in (None, remote):
        raise Review("Event already linked elsewhere.")
    selected = []
    for name, legacy in mapping["files"].items():
        path = folder / name
        if path.name != name or not path.is_file() or path.is_symlink():
            raise Review("Invalid event filename.")
        rows = db.query(
            "SELECT * FROM uploads WHERE id=%s AND status='UPLOADED' AND video_id IS NOT NULL",
            (legacy,),
        )
        if not rows:
            raise Review("Legacy upload missing a confirmed ID.")
        video = rows[0]["video_id"]
        verify_video(api, channel, video)
        matches = [item for v, item in items if v == video]
        if len(matches) != 1:
            raise Review(
                "Resolve absent or duplicate playlist membership before importing."
            )
        print(name, legacy, video)
        selected.append((path, legacy, video, matches[0]))
    if not apply or not selected:
        return
    ledger = prepare(
        channel, title, title, privacy, [s[0] for s in selected], importing=True
    )
    ledger.link_playlist(remote)
    recordings = {r["filename"]: r for r in ledger.recordings()}
    for path, legacy, video, item in selected:
        rid = recordings[path.name]["id"]
        ledger.video(rid, video)
        with ledger.write() as cur:
            db.one(
                cur,
                """INSERT INTO upload_attempts(recording_id,legacy_id,state,generation)
                 VALUES (%s,%s,'confirmed',%s) ON CONFLICT(legacy_id) DO UPDATE
                 SET state='confirmed' WHERE upload_attempts.recording_id=excluded.recording_id RETURNING id""",
                (rid, legacy, ledger.generation),
            )
        ledger.observe(video, item)
    with ledger.write() as cur:
        cur.execute("UPDATE events SET state='pending' WHERE id=%s", (ledger.id,))

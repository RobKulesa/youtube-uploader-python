"""One short transaction per unit of work. Never log the connection or SQL values."""

import os
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator

import psycopg2
from psycopg2.extensions import cursor
from psycopg2.extras import RealDictCursor


def connect():
    password = Path(os.environ["DB_PASSWORD_FILE"]).read_text().rstrip("\r\n")
    return psycopg2.connect(
        host=os.environ["PGHOST"],
        port=os.getenv("PGPORT", "5432"),
        dbname=os.environ["PGDATABASE"],
        user=os.environ["PGUSER"],
        password=password,
        connect_timeout=5,
        options="-c search_path=volleyball_uploader,pg_catalog -c lock_timeout=5000",
    )


@contextmanager
def transaction() -> Iterator[cursor]:
    with (
        closing(connect()) as conn,
        conn,
        conn.cursor(cursor_factory=RealDictCursor) as cur,
    ):
        yield cur


def query(sql, params=()):
    with transaction() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def one(cur, sql, params=()):
    cur.execute(sql, params)
    if cur.rowcount != 1:
        raise RuntimeError("Expected exactly one record")
    return cur.fetchone()


def preview(title, names):
    with transaction() as cur:
        cur.execute("SELECT playlist_id FROM playlists WHERE title=%s", (title,))
        saved = cur.fetchone()
        cur.execute(
            "SELECT filename,video_id FROM uploads WHERE status='UPLOADED' AND filename=ANY(%s)",
            (names,),
        )
        by_name = {}
        for row in cur:
            by_name.setdefault(row["filename"], []).append(row["video_id"])
        return saved["playlist_id"] if saved else None, by_name

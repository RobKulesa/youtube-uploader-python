"""Poll direct, explicitly marked children of the read-only media mount."""

import hashlib
import json
import os
from argparse import Namespace
from src import database as db, events
from src.main import files_in
from src.youtube.playlists import Review
from src.youtube.auth import AuthError


def snapshot(folder):
    ready = folder / "READY.txt"
    if not ready.is_file() or ready.is_symlink():
        return None
    marker = ready.stat().st_mtime_ns
    files = files_in(folder)
    if not files:
        return None
    manifest = []
    for path in files:
        stat = path.stat()
        if not stat.st_size or stat.st_mtime_ns > marker:
            return None
        manifest.append((path.name, stat.st_size, stat.st_mtime_ns))
    digest = hashlib.sha256(json.dumps([marker, manifest]).encode()).hexdigest()
    return digest, files


def stable(channel, folder, manifest):
    with db.transaction() as cursor:
        row = db.one(
            cursor,
            """INSERT INTO discovery_scans(channel,folder,manifest)
            VALUES (%s,%s,%s) ON CONFLICT(channel,folder) DO UPDATE SET
            stable=discovery_scans.manifest=excluded.manifest,manifest=excluded.manifest
            RETURNING stable""",
            (channel, folder, manifest),
        )
        return row["stable"]


def discover(args):
    if args.playlist:
        raise Review("Discovery uses each child folder as its own playlist.")
    channel = os.environ["YOUTUBE_CHANNEL_ID"]
    failed = False
    for folder in sorted(args.directory.iterdir()):
        if events.STOP.is_set():
            return 2
        if folder.is_symlink() or not folder.is_dir() or folder.name.startswith("."):
            continue
        try:
            result = snapshot(folder)
            if result is None:
                continue
            manifest, paths = result
            prior = events.event(channel, folder.name)
            if prior and prior["manifest"] == manifest and prior["state"] == "complete":
                continue
            if not args.dry_run and not stable(channel, folder.name, manifest):
                print("Waiting for second scan:", folder.name)
                continue
            job = Namespace(**vars(args))
            job.directory = folder
            job.manifest = manifest
            events.run("upload", job, paths)
        except AuthError:
            raise
        except Exception as exc:
            print(folder.name, exc if isinstance(exc, Review) else type(exc).__name__)
            failed = True
    return 2 if failed else 0

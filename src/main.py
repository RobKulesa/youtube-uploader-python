import argparse
import os
import sys
from pathlib import Path
from src.youtube import auth, playlists

EXTENSIONS = {".mp4", ".mov", ".mkv"}


def files_in(folder):
    if not folder.is_dir() or folder.is_symlink():
        raise playlists.Review("Choose an existing event directory.")
    return sorted(
        [
            p
            for p in folder.iterdir()
            if not p.is_symlink()
            and p.is_file()
            and not p.name.startswith((".", "~"))
            and p.suffix.lower() in EXTENSIONS
        ],
        key=playlists.order_key,
    )


def media(command, argv):
    parser = argparse.ArgumentParser(prog=f"uploader {command}")
    parser.add_argument("--directory", type=Path, default=Path("/videos"))
    parser.add_argument("--playlist")
    parser.add_argument(
        "--privacy", choices=["private", "unlisted", "public"], default="private"
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--reorder", action="store_true")
    parser.add_argument("--concurrent-uploads", type=int, default=2)
    parser.add_argument("--force", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.force:
        parser.error("--force disabled. Use sync-playlist or reconcile the recording.")
    if args.concurrent_uploads < 1:
        parser.error("Choose at least one worker.")
    return run(command, args)


def run(command, args):
    from src import database as db

    if not args.dry_run:
        raise playlists.Review("Preview only until event migration. Use --dry-run.")
    paths = files_in(args.directory)
    if not paths:
        return 0
    title = args.playlist or args.directory.name
    api = auth.get_authenticated_service(auth.load_verified())
    table = db.get_playlists()
    matching = table[table.title == title]
    saved = None if matching.empty else matching.playlist_id.iloc[0]
    by_name = {}
    for row in db.get_uploads().itertuples():
        if row.status == "UPLOADED":
            by_name.setdefault(row.filename, []).append(row.video_id)
    playlist = playlists.resolve(
        api, os.environ["YOUTUBE_CHANNEL_ID"], title, args.privacy, saved
    )
    ids = []
    for path in paths:
        matches = by_name.get(path.name, [])
        if len(matches) == 1 and matches[0]:
            ids.append(matches[0])
        print(path.name, matches or "unmapped")
    if playlist:
        playlists.sync(api, playlist, ids, set(), reorder=args.reorder)
    else:
        print("No saved playlist.")
    return 0


def main():
    argv = sys.argv[1:]
    command = argv.pop(0) if argv and not argv[0].startswith("-") else "upload"
    try:
        if command == "auth":
            return auth.authorize(argv)
        if command == "auth-check":
            return auth.check(argv)
        if command in ("upload", "sync-playlist"):
            return media(command, argv)
        raise playlists.Review(
            "Unknown command. Use auth, auth-check, upload or sync-playlist."
        )
    except auth.AuthError as exc:
        print(exc, file=sys.stderr)
        return exc.code
    except playlists.Review as exc:
        print(exc, file=sys.stderr)
        return 2
    except Exception as exc:
        print(
            f"Operation failed ({type(exc).__name__}). Check settings and retry safely.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())

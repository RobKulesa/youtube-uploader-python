import argparse
import sys
import signal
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
    if command == "discover":
        from src.discovery import discover

        return discover(args)
    return run(command, args)


def run(command, args):
    from src import events

    if any(p.is_dir() for p in args.directory.iterdir()):
        raise playlists.Review("Select one event folder without nested directories.")
    paths = files_in(args.directory)
    if not paths:
        print("No files found.")
        return 0
    return events.run(command, args, paths)


def main():
    argv = sys.argv[1:]
    if argv in (["--help"], ["-h"]):
        print(
            "uploader {auth,auth-check,upload,sync-playlist,discover,migrate-history,reconcile} [options]"
        )
        print("Use uploader COMMAND --help for options. Flag-only commands run upload.")
        return 0
    command = argv.pop(0) if argv and not argv[0].startswith("-") else "upload"
    try:
        if command == "auth":
            return auth.authorize(argv)
        if command == "auth-check":
            return auth.check(argv)
        if command in ("migrate-history", "reconcile"):
            from src import events

            return (
                events.migrate(argv)
                if command == "migrate-history"
                else events.reconcile(argv)
            )
        if command in ("upload", "sync-playlist", "discover"):
            from src.youtube.upload_video import STOP

            previous = {
                sig: signal.signal(sig, lambda *_: STOP.set())
                for sig in (signal.SIGTERM, signal.SIGINT)
            }
            try:
                return media(command, argv)
            finally:
                for sig, handler in previous.items():
                    signal.signal(sig, handler)
        raise playlists.Review(
            "Unknown command. Use auth, auth-check, upload, discover, sync-playlist, reconcile or migrate-history."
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

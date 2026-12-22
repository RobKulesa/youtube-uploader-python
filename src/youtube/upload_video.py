"""Resumable YouTube data transfer. Never log request URLs or response bodies."""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import os
import random
import re
import time
from threading import Event
from urllib.parse import urlsplit

import requests
from google.auth.transport.requests import AuthorizedSession

from src.ledger import fingerprint
from src.youtube import auth
from src.youtube.playlists import Review

INIT = "https://www.googleapis.com/upload/youtube/v3/videos"
STOP = Event()
TYPES = {".mov": "video/quicktime", ".mp4": "video/mp4", ".mkv": "video/x-matroska"}


def check_session(uri):
    parts = urlsplit(uri)
    if parts.scheme != "https" or not (parts.hostname or "").endswith(
        ".googleapis.com"
    ):
        raise Review("Unexpected resumable session host.")
    return uri


def retry_after(response):
    value = response.headers.get("Retry-After", "0")
    if value.isdecimal():
        return int(value)
    try:
        return max(
            0,
            (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds(),
        )
    except (ValueError, TypeError, OverflowError):
        return 0


def wait(failures, minimum=0):
    if failures > 6 or minimum > 120:
        raise Review("Transfer paused after repeated errors or a long retry delay.")
    if STOP.wait(max(minimum, random.uniform(0, 2**failures))):
        raise Review("Transfer paused for shutdown.")


def checked_stat(path, row):
    stat = path.stat()
    if path.is_symlink() or (stat.st_size, stat.st_mtime_ns) != (
        row["size"],
        row["mtime_ns"],
    ):
        raise Review("Source changed during transfer.")


def send(row, path, privacy, credentials, ledger):
    if STOP.is_set():
        raise Review("Shutting down.")
    chunk = int(os.getenv("UPLOAD_CHUNK_MIB", "16")) * 1024 * 1024
    if chunk <= 0:
        raise Review("Choose a positive chunk size.")
    checked_stat(path, row)
    # Each worker owns its HTTP session. Only the locked token store can refresh.
    with AuthorizedSession(auth.SharedCredentials(credentials)) as http:
        upload(http, ledger, row, path, privacy, chunk)


def upload(http, ledger, row, path, privacy, chunk):
    total = row["size"]
    content_type = TYPES[path.suffix.lower()]
    attempt = ledger.claim(row["id"])
    key = attempt["session_ref"]
    if not re.fullmatch(r"[0-9a-f]{32}", key or ""):
        raise Review("Untracked legacy attempt. Verify completion before retrying.")
    session_file = auth.token_path().parent / f"session-{key}.json"
    uri = None
    probe = False
    final_possible = attempt["final_possible"]
    offset = attempt["acknowledged"]
    if session_file.exists():
        if fingerprint(path) != (total, row["mtime_ns"], row["digest"]):
            raise Review("Source differs from the saved upload.")
        session = json.loads(session_file.read_text(encoding="utf8"))
        if session["digest"] != row["digest"]:
            raise Review("Session fingerprint mismatch.")
        uri = check_session(session["uri"])
        probe = True
    elif offset or final_possible:
        raise Review("Missing active session. Check YouTube before retrying.")

    replacements = 0
    failures = 0
    last_print = 0
    last_offset = offset
    started = time.monotonic()
    with path.open("rb") as stream:
        while not STOP.is_set():
            checked_stat(path, row)
            try:
                if uri is None:
                    # No media can be sent until the session is durably installed.
                    result = http.post(
                        INIT,
                        params={"uploadType": "resumable", "part": "snippet,status"},
                        headers={
                            "X-Upload-Content-Length": str(total),
                            "X-Upload-Content-Type": content_type,
                        },
                        json={
                            "snippet": {"title": row["title"]},
                            "status": {"privacyStatus": privacy},
                        },
                        timeout=(10, 60),
                        allow_redirects=False,
                    )
                    if result.status_code == 200:
                        uri = check_session(result.headers["Location"])
                        auth.atomic_write(
                            session_file,
                            json.dumps({"uri": uri, "digest": row["digest"]}),
                        )
                        ledger.checkpoint(attempt["id"], 0, False)
                        offset = 0
                        failures = 0
                        probe = False
                        continue
                else:
                    if probe:
                        data = b""
                        span = f"bytes */{total}"
                    else:
                        stream.seek(offset)
                        data = stream.read(min(chunk, total - offset))
                        if not data or len(data) != min(chunk, total - offset):
                            raise Review("File truncated. Transfer paused.")
                        end = offset + len(data) - 1
                        span = f"bytes {offset}-{end}/{total}"
                        final_possible = end + 1 == total
                        # Fence stale workers before each write, including the final PUT.
                        ledger.checkpoint(attempt["id"], offset, final_possible)
                    result = http.put(
                        uri,
                        data=data,
                        headers={
                            "Content-Range": span,
                            "Content-Type": content_type,
                            "Content-Length": str(len(data)),
                        },
                        timeout=(15, 180),
                        allow_redirects=False,
                    )
            except requests.RequestException:
                failures += 1
                probe = bool(uri)
                wait(failures)
                continue

            code = result.status_code
            if code in (200, 201) and uri:
                video = result.json()["id"]
                if not video:
                    raise Review("Missing completed video ID.")
                ledger.video(row["id"], video)
                session_file.unlink(missing_ok=True)
                print(f"{path.name} 100% uploaded", flush=True)
                return
            if code == 308 and uri:
                confirmed = result.headers.get("Range")
                match = re.fullmatch(r"bytes=0-(\d+)", confirmed) if confirmed else None
                received = int(match[1]) + 1 if match else 0
                if (confirmed and not match) or received >= total:
                    raise Review("Unclear server offset. Verify the session.")
                if received > offset:
                    failures = 0
                elif not probe:
                    failures += 1
                    wait(failures)
                probe = False
                offset = received
                final_possible = False
                ledger.checkpoint(attempt["id"], offset, False)
                now = time.monotonic()
                if now - last_print >= 10 and offset > last_offset:
                    rate = (offset - last_offset) / max(now - started, 0.001)
                    print(
                        f"{path.name} {offset / total:.1%} {rate / 1048576:.1f} MiB/s ETA {(total - offset) / rate:.0f}s",
                        flush=True,
                    )
                    last_print = started = now
                    last_offset = offset
                if retry_after(result):
                    wait(0, retry_after(result))
                continue
            if code in (404, 410) and uri and not final_possible and replacements < 1:
                replacements += 1
                failures += 1
                wait(failures)
                uri = None
                continue
            if code == 429 or code >= 500 or code == 408:
                failures += 1
                wait(failures, retry_after(result))
                probe = bool(uri)
                continue
            if code in (401, 403):
                STOP.set()
                raise Review(
                    f"HTTP {code}. Check authorization, quota and channel limits."
                )
            raise Review(f"HTTP {code}. Verify upload outcome in YouTube Studio.")
    raise Review("Transfer paused for shutdown.")

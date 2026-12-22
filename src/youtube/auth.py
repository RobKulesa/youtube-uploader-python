"""Desktop consent and shared, noninteractive YouTube credentials."""

import argparse
import json
import os
import time
import random
from datetime import datetime, timezone
import tempfile
from pathlib import Path

from filelock import FileLock
from httplib2 import HttpLib2Error
from google.auth.credentials import Credentials as BaseCredentials
from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from requests.exceptions import RequestException

SCOPE = "https://www.googleapis.com/auth/youtube"


class AuthError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def atomic_write(path, content):
    """Keep the old file if the share disappears or replacement fails."""
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, mode="w", encoding="utf-8"
    ) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def verify(credentials, channel):
    if not credentials.refresh_token:
        raise AuthError(10, "Missing offline access. Run uploader auth.")
    if not channel or not credentials.has_scopes([SCOPE]):
        raise AuthError(11, "Check channel ID and authorization scope.")
    service = build("youtube", "v3", credentials=credentials)
    result = service.channels().list(part="id", mine=True).execute()
    if [item["id"] for item in result["items"]] != [channel]:
        raise AuthError(11, "Unexpected YouTube channel. Check channel ID and sign-in.")


def authorize(argv):
    parser = argparse.ArgumentParser(prog="uploader auth")
    parser.add_argument("--client-file", type=Path, required=True)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--channel-id", required=True)
    args = parser.parse_args(argv)
    path = args.token_file
    if not path.parent.is_dir() or path.resolve() == args.client_file.resolve():
        raise AuthError(
            11, "Choose a separate token file in an existing private folder."
        )
    config = json.loads(args.client_file.read_text(encoding="utf8"))
    if "installed" not in config:
        raise AuthError(11, "Choose a Desktop OAuth client.")
    flow = InstalledAppFlow.from_client_config(config, [SCOPE])
    credentials = flow.run_local_server(
        host="127.0.0.1",
        port=0,
        access_type="offline",
        prompt="consent",
        authorization_prompt_message="Complete authorization in your browser.",
        timeout_seconds=300,
    )
    verify(credentials, args.channel_id)
    with FileLock(str(path) + ".lock", timeout=30):
        atomic_write(path, credentials.to_json())
    print("Channel verified. Credentials saved.")
    return 0


def token_path():
    return Path(os.getenv("TOKEN_FILE", "/config/token.json"))


def load_verified(force=False, previous=None):
    path = token_path()
    if not path.is_file():
        raise AuthError(10, "Check the token mount or run uploader auth.")
    channel = os.getenv("YOUTUBE_CHANNEL_ID")
    if not channel:
        raise AuthError(11, "Set YOUTUBE_CHANNEL_ID.")
    try:
        with FileLock(str(path) + ".lock", timeout=60):
            credentials = Credentials.from_authorized_user_file(str(path))
            changed = (
                not credentials.valid
                or force
                or (previous is not None and credentials.token == previous)
            )
            if changed:
                credentials.refresh(Request())
            verify(credentials, channel)
            if changed:
                atomic_write(path, credentials.to_json())
            return credentials
    except RefreshError as exc:
        if exc.retryable:
            raise AuthError(12, "Temporary Google authorization failure.") from None
        if "invalid_grant" in str(exc):
            raise AuthError(10, "Authorization expired. Run uploader auth.") from None
        raise AuthError(11, "Check the OAuth client configuration.") from None
    except HttpError as exc:
        if exc.resp.status == 429 or exc.resp.status >= 500:
            raise AuthError(12, "Temporary channel verification failure.") from None
        raise AuthError(
            11, "Check YouTube API access and channel configuration."
        ) from None
    except (
        TransportError,
        RequestException,
        HttpLib2Error,
        ConnectionError,
        TimeoutError,
    ):
        raise AuthError(12, "Temporary connection failure.") from None
    except (ValueError, KeyError, OSError):
        raise AuthError(11, "Check the credential file and mount.") from None


class SharedCredentials(BaseCredentials):
    """Workers use distinct transports and refresh through the same locked store."""

    def __init__(self, initial):
        super().__init__()
        self.token, self.expiry = initial.token, initial.expiry

    def refresh(self, request):
        current = load_verified(previous=self.token)
        self.token, self.expiry = current.token, current.expiry


def get_authenticated_service(initial):
    return build("youtube", "v3", credentials=SharedCredentials(initial))


def check(argv):
    parser = argparse.ArgumentParser(prog="uploader auth-check")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args(argv)
    for attempt in range(4):
        try:
            load_verified(force=args.refresh)
            atomic_write(
                token_path().with_name("auth-health.json"),
                json.dumps({"last_success": datetime.now(timezone.utc).isoformat()}),
            )
            print("Authorization valid.")
            return 0
        except AuthError as exc:
            if exc.code != 12 or attempt == 3:
                raise
            time.sleep(random.uniform(0, 2 ** (attempt + 1)))
        except OSError:
            raise AuthError(11, "Cannot write authentication health status.") from None

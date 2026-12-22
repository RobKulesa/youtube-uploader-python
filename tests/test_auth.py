from unittest.mock import Mock
import pytest
from src.youtube import auth


@pytest.fixture
def setup(tmp_path, monkeypatch):
    folder = tmp_path / "private folder"
    folder.mkdir()
    client = folder / "client.json"
    client.write_text('{"installed": {}}')
    token = folder / "token.json"
    token.write_text("old")
    monkeypatch.setenv("TOKEN_FILE", str(token))
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", "channel")
    service = Mock()
    monkeypatch.setattr(auth, "build", Mock(return_value=service))
    service.channels.return_value.list.return_value.execute.return_value = {
        "items": [{"id": "channel"}]
    }
    creds = Mock(token="abc", valid=True)
    creds.to_json.return_value = "new"
    factory = Mock()
    factory.return_value.run_local_server.return_value = creds
    monkeypatch.setattr(auth.InstalledAppFlow, "from_client_config", factory)
    monkeypatch.setattr(
        auth.Credentials, "from_authorized_user_file", Mock(return_value=creds)
    )
    return (
        token,
        creds,
        [
            "--client-file",
            str(client),
            "--token-file",
            str(token),
            "--channel-id",
            "channel",
        ],
    )


def test_login(setup):
    token, creds, args = setup
    assert auth.authorize(args) == 0
    assert token.read_text() == "new"
    creds.valid = False
    auth.load_verified()
    creds.refresh.assert_called_once()


def test_preserve_token(setup):
    token, creds, args = setup
    with pytest.raises(auth.AuthError):
        auth.authorize(args[:-1] + ["wrong"])
    creds.refresh_token = None
    with pytest.raises(auth.AuthError):
        auth.authorize(args)
    assert token.read_text() == "old"
    token.unlink()
    with pytest.raises(auth.AuthError):
        auth.load_verified()


def test_worker_reuses_refresh(setup):
    _, creds, _ = setup
    worker = auth.SharedCredentials(creds)
    creds.token = "rotated"
    worker.refresh(None)
    creds.refresh.assert_not_called()
    assert worker.token == "rotated"


def test_monthly_check(setup, monkeypatch):
    token, creds, _ = setup
    monkeypatch.setattr(auth.time, "sleep", Mock())
    creds.refresh.side_effect = [auth.TransportError("offline"), None]
    assert auth.check(["--refresh"]) == 0
    assert creds.refresh.call_count == 2
    assert "last_success" in token.with_name("auth-health.json").read_text()


def test_revoked(setup):
    token, creds, _ = setup
    creds.refresh.side_effect = auth.RefreshError("invalid_grant")
    with pytest.raises(auth.AuthError) as exc:
        auth.check(["--refresh"])
    assert exc.value.code == 10 and token.read_text() == "old"
    creds.refresh.assert_called_once()

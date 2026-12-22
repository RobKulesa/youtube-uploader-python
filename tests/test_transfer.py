from unittest.mock import Mock
import pytest
import requests
from src.ledger import prepare
from src.youtube import upload_video as u


def response(code, headers=None):
    result = Mock(status_code=code, headers=headers or {})
    result.json.return_value = {"id": "remote"}
    return result


@pytest.fixture
def transfer(store, tmp_path, monkeypatch):
    monkeypatch.setenv("TOKEN_FILE", str(tmp_path / "token.json"))
    monkeypatch.setattr(u.STOP, "wait", Mock(return_value=False))
    path = tmp_path / "game.MOV"
    path.write_bytes(b"123456")
    http = Mock()
    http.post.return_value = response(
        200, {"Location": "https://www.googleapis.com/upload/test"}
    )

    def run():
        ledger = prepare("owner", "event", "event", "private", [path])
        row = ledger.recordings()[0]
        if not row["video_id"]:
            u.upload(http, ledger, row, path, "private", 3)
        return ledger.recordings()[0]["video_id"]

    return http, run


def test_restart_with_partial_server_offset(transfer):
    http, run = transfer
    http.put.side_effect = [response(308, {"Range": "bytes=0-2"}), SystemExit()]
    with pytest.raises(SystemExit):
        run()
    http.put.side_effect = [response(308, {"Range": "bytes=0-3"}), response(201)]
    assert run() == run() == "remote"
    assert http.post.call_count == 1
    assert http.put.call_args_list[-2].kwargs["headers"]["Content-Range"] == "bytes */6"
    assert http.put.call_args.kwargs["data"] == b"56"


def test_lost_final_response(transfer):
    http, run = transfer
    http.put.side_effect = [
        response(308, {"Range": "bytes=0-2"}),
        requests.Timeout(),
        response(201),
    ]
    assert run() == "remote"
    assert http.put.call_args.kwargs["data"] == b""
    assert http.post.call_count == 1


def test_ambiguous_expiry_never_recreates(transfer):
    http, run = transfer
    http.put.side_effect = [response(308, {"Range": "bytes=0-2"}), SystemExit()]
    with pytest.raises(SystemExit):
        run()
    http.put.side_effect = [response(404), response(404)]
    for _ in range(2):
        with pytest.raises(u.Review):
            run()
    assert http.post.call_count == 1


def test_expiry_before_final_can_restart(transfer):
    http, run = transfer
    http.put.side_effect = [
        response(404),
        response(308, {"Range": "bytes=0-2"}),
        response(201),
    ]
    assert run() == "remote"
    assert http.post.call_count == 2


def test_retry_limits(transfer):
    http, run = transfer
    http.put.side_effect = [
        response(503, {"Retry-After": "1"}),
        response(308),
        response(308, {"Range": "bytes=0-2"}),
        response(201),
    ]
    assert run() == "remote"
    assert u.STOP.wait.call_args.args[0] >= 1


def test_session_host():
    with pytest.raises(u.Review):
        u.check_session("https://example.org/upload")


def test_processing_and_privacy(store, tmp_path):
    from src.events import processed

    path = tmp_path / "game.mov"
    path.write_bytes(b"small")
    ledger = prepare("owner", "event", "event", "private", [path])
    ledger.video(ledger.recordings()[0]["id"], "v")
    rows = ledger.recordings()
    api = Mock()
    video = {
        "id": "v",
        "snippet": {"channelId": "owner"},
        "status": {"privacyStatus": "private", "uploadStatus": "uploaded"},
    }
    api.videos.return_value.list.return_value.execute.return_value = {"items": [video]}
    assert not processed(api, ledger, rows, "private", "owner")
    video["status"]["uploadStatus"] = "processed"
    assert processed(api, ledger, rows, "private", "owner")
    with pytest.raises(u.Review):
        processed(api, ledger, rows, "unlisted", "owner")
    with pytest.raises(RuntimeError):
        ledger.claim(rows[0]["id"])

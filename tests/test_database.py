import pytest


def test_rollback_and_names(store):
    title = "Captain's game"
    with store.transaction() as cur:
        store.one(
            cur,
            "INSERT INTO playlists(title,playlist_id,privacy) VALUES (%s,'p','private') RETURNING id",
            (title,),
        )
    with pytest.raises(RuntimeError):
        with store.transaction() as cur:
            cur.execute("DELETE FROM playlists")
            store.one(cur, "SELECT id FROM playlists")
    assert (
        store.query("SELECT playlist_id FROM playlists WHERE title=%s", (title,))[0][
            "playlist_id"
        ]
        == "p"
    )


def test_connect_failure(monkeypatch):
    from src import database

    monkeypatch.delenv("DB_PASSWORD_FILE", raising=False)
    with pytest.raises(KeyError):
        database.query("SELECT 1")


def test_crash_overlap_and_rename(store, tmp_path):
    from src.ledger import channel_lock, prepare
    from src.youtube.playlists import Review

    path = tmp_path / "test.mov"
    path.write_bytes(b"one")
    with channel_lock("channel"):
        with pytest.raises(Review), channel_lock("channel"):
            pass
    ledger = prepare("channel", "event", "title", "private", [path])
    row = ledger.recordings()[0]
    ledger.begin("upload", row["id"])
    new = prepare("channel", "event", "title", "private", [path])
    with pytest.raises(Review):
        new.begin("upload", row["id"])
    with pytest.raises(RuntimeError):
        ledger.video(row["id"], "stale")
    new.video(row["id"], "original")
    renamed = path.rename(tmp_path / "renamed.mov")
    later = prepare("channel", "event", "title", "private", [renamed])
    assert later.recordings()[0]["video_id"] == "original"
    with pytest.raises(Review):
        prepare("channel", "new", "new", "private", [renamed])
    renamed.write_bytes(b"different")
    with pytest.raises(Review):
        prepare("channel", "event", "title", "private", [renamed])


def test_history_import_is_repeatable(store, tmp_path):
    from src.events import import_event
    from unittest.mock import Mock

    path = tmp_path / "Clip.mov"
    path.write_bytes(b"clip")
    with store.transaction() as cur:
        legacy = store.one(
            cur,
            """INSERT INTO uploads(filename,path,status,privacy,video_id)
           VALUES ('old.mov','/videos','UPLOADED','private','video') RETURNING id""",
        )["id"]
    api = Mock()
    api.playlists.return_value.list.return_value.execute.return_value = {
        "items": [
            {"snippet": {"channelId": "owner"}, "status": {"privacyStatus": "private"}}
        ]
    }
    api.videos.return_value.list.return_value.execute.return_value = {
        "items": [{"snippet": {"channelId": "owner"}}]
    }
    api.playlistItems.return_value.list.return_value.execute.return_value = {
        "items": [{"contentDetails": {"videoId": "video"}, "id": "item"}]
    }
    mapping = {
        "playlist_id": "playlist",
        "privacy": "private",
        "files": {"Clip.mov": legacy},
    }
    import_event(tmp_path, mapping, api, "owner", False)
    assert not store.query("SELECT id FROM events")
    for _ in range(2):
        import_event(tmp_path, mapping, api, "owner", True)
    assert len(store.query("SELECT id FROM upload_attempts")) == 1
    assert len(store.query("SELECT id FROM uploads")) == 1
    assert len(store.query("SELECT * FROM playlist_items")) == 1
    api.videos.return_value.insert.assert_not_called()


def test_event_rerun(store, tmp_path, monkeypatch):
    from src import events
    from src.youtube.playlists import Review
    from argparse import Namespace
    from unittest.mock import Mock

    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", "owner")
    api = Mock()
    monkeypatch.setattr(events.auth, "load_verified", lambda: Mock())
    monkeypatch.setattr(events.auth, "get_authenticated_service", lambda _: api)
    api.videos.return_value.list.return_value.execute.return_value = {
        "items": [
            {
                "id": name,
                "snippet": {"channelId": "owner"},
                "status": {"privacyStatus": "private", "uploadStatus": "processed"},
            }
            for name in ("a.mov", "b.mov")
        ]
    }
    lists = api.playlists.return_value
    lists.list.return_value.execute.side_effect = lambda: {
        "items": [
            {"snippet": {"channelId": "owner"}, "status": {"privacyStatus": "private"}}
        ]
        if lists.insert.called
        else []
    }
    lists.insert.return_value.execute.return_value = {"id": "pl"}
    items = []
    resource = api.playlistItems.return_value
    resource.list.return_value.execute.side_effect = lambda: {"items": list(items)}

    def insert(part, body):
        snippet = body["snippet"]
        vid = snippet["resourceId"]["videoId"]
        record = {"id": "i" + vid, "contentDetails": {"videoId": vid}}
        items.insert(snippet["position"], record)
        result = Mock()
        result.execute.return_value = record
        return result

    resource.insert.side_effect = insert
    sent = []

    def send(row, path, privacy, creds, ledger):
        if not sent and row["ordinal"] == 0:
            raise Review("simulated preflight failure")
        sent.append(path.name)
        ledger.begin("upload", row["id"])
        ledger.video(row["id"], path.name)

    monkeypatch.setattr(events, "send", send)
    args = Namespace(
        directory=tmp_path,
        playlist=None,
        privacy="private",
        dry_run=False,
        reorder=False,
        concurrent_uploads=1,
    )
    paths = [tmp_path / name for name in ("a.mov", "b.mov")]
    for path in paths:
        path.write_bytes(path.name.encode())
    with pytest.raises(Review):
        events.run("upload", args, paths)
    for command in ("upload", "upload", "sync-playlist"):
        assert events.run(command, args, paths) == 0
    assert sent == ["b.mov", "a.mov"]
    assert [r["contentDetails"]["videoId"] for r in items] == ["a.mov", "b.mov"]
    assert lists.insert.call_count == 1 and resource.insert.call_count == 2

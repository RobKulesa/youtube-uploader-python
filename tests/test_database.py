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
    assert store.preview(title, ["a.mov"]) == ("p", {})


def test_connect_failure(monkeypatch):
    from src import database

    monkeypatch.delenv("DB_PASSWORD_FILE", raising=False)
    with pytest.raises(KeyError):
        database.query("SELECT 1")

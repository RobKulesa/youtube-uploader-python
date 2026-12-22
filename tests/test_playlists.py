from pathlib import Path
from unittest.mock import Mock
import pytest
from src.youtube import playlists as p


def test_natural_order():
    names = ["Finals", "Semis", "Game 10", "Quarters", "Game 2", "Play-in", "01 first"]
    assert [v.name for v in sorted(map(Path, names), key=p.order_key)] == [
        "01 first",
        "Game 2",
        "Game 10",
        "Play-in",
        "Quarters",
        "Semis",
        "Finals",
    ]


def test_existing_and_pages():
    api = Mock()
    api.playlists.return_value.list.return_value.execute.return_value = {
        "items": [
            {"snippet": {"channelId": "owner"}, "status": {"privacyStatus": "private"}}
        ]
    }
    assert p.resolve(api, "owner", "event", "private", "saved") == "saved"
    with pytest.raises(p.Review):
        p.resolve(api, "other", "event", "private", "saved")
    api.playlistItems.return_value.list.return_value.execute.side_effect = [
        {"items": [], "nextPageToken": "next"},
        {"items": [{"contentDetails": {"videoId": "v"}, "id": "i"}]},
    ]
    assert p.members(api, "saved") == [("v", "i")]


def test_retry_then_noop(monkeypatch):
    ids = list("abcdefgh")
    initial = list("acdef")
    api = Mock()
    ledger = Mock()

    def rows(values):
        return [(v, v + "id") for v in values]

    monkeypatch.setattr(
        p, "members", Mock(side_effect=[rows(initial), rows(ids), rows(ids), rows(ids)])
    )
    insert = api.playlistItems.return_value.insert
    insert.return_value.execute.return_value = {"id": "item"}
    for _ in range(2):
        p.sync(api, "saved", ids, set(initial), ledger=ledger)
    snippets = [c.kwargs["body"]["snippet"] for c in insert.call_args_list]
    assert [s["position"] for s in snippets] == [1, 6, 7]
    assert all(s["playlistId"] == "saved" for s in snippets)
    api.videos.assert_not_called()


def test_lost_response(monkeypatch):
    api = Mock()
    result = [("v", "i")]
    monkeypatch.setattr(p, "members", Mock(side_effect=[[], result, result]))
    api.playlistItems.return_value.insert.side_effect = TimeoutError()
    ledger = Mock()
    p.sync(api, "saved", ["v"], set(), ledger=ledger)
    ledger.observe.assert_called_once_with("v", "i")


def test_removal_and_preview(monkeypatch):
    api = Mock()
    monkeypatch.setattr(p, "members", lambda *_: [("external", "x")])
    p.sync(api, "saved", ["v"], set())
    with pytest.raises(p.Review):
        p.sync(api, "saved", ["v"], {"v"}, ledger=Mock())
    api.playlistItems.assert_not_called()

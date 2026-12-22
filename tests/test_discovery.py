from argparse import Namespace
import os
from unittest.mock import Mock
from src import discovery


def test_ready_and_copy(tmp_path):
    clip = tmp_path / "game.MoV"
    clip.write_bytes(b"one")
    assert discovery.snapshot(tmp_path) is None
    marker = tmp_path / "READY.txt"
    marker.touch()
    assert discovery.snapshot(tmp_path)[1] == [clip]
    os.utime(marker, (1, 1))
    assert discovery.snapshot(tmp_path) is None
    clip.write_bytes(b"")
    marker.touch()
    assert discovery.snapshot(tmp_path) is None


def test_scans(store, tmp_path, monkeypatch):
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", "test")
    for name in ("A+ event", "B", "Unmarked"):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "clip.mov").write_bytes(name.encode())
        if name != "Unmarked":
            (folder / "READY.txt").touch()

    def complete(command, job, paths):
        with store.transaction() as cur:
            cur.execute(
                """INSERT INTO events(channel,folder,title,privacy,state,manifest)
             VALUES ('test',%s,%s,'private','complete',%s)""",
                (job.directory.name, job.directory.name, job.manifest),
            )

    run = Mock(side_effect=complete)
    monkeypatch.setattr(discovery.events, "run", run)
    args = Namespace(directory=tmp_path, playlist=None, dry_run=False)
    assert discovery.discover(args) == 0
    run.assert_not_called()
    for _ in range(10):
        assert discovery.discover(args) == 0
    assert run.call_count == 2
    assert {r["title"] for r in store.query("SELECT title FROM events")} == {
        "A+ event",
        "B",
    }

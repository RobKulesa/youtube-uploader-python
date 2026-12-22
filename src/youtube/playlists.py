"""Resolve and synchronize a single playlist independently of media uploads."""

import re
from collections import Counter


class Review(Exception):
    """An ambiguous mapping or remote change needs owner review."""


def order_key(path):
    stem = path.stem.lower()
    prefix = re.match(r"^(\d+)[ ._-]", stem)
    natural = tuple(int(s) if s.isdigit() else s for s in re.split(r"(\d+)", stem))
    if prefix:
        return (0, int(prefix[1]), natural, path.name)
    rounds = (r"play[ -]?in", r"quarter|qf\b", r"semi|sf\b", r"final")
    rank = next((i for i, p in enumerate(rounds, 2) if re.search(p, stem)), 1)
    return (rank, 0, natural, path.name)


def pages(resource, **kwargs):
    token = None
    while True:
        data = resource.list(maxResults=50, pageToken=token, **kwargs).execute()
        yield from data.get("items", [])
        token = data.get("nextPageToken")
        if not token:
            break


def resolve(api, channel, title, privacy, saved):
    resource = api.playlists()
    if not saved:
        existing = pages(resource, part="snippet", mine=True)
        if any(item["snippet"]["title"] == title for item in existing):
            raise Review("Matching online playlist. Link its ID before continuing.")
        return None
    result = list(pages(resource, part="snippet,status", id=saved))
    if len(result) != 1 or result[0]["snippet"]["channelId"] != channel:
        raise Review("Saved playlist unavailable or belongs to another channel.")
    if result[0]["status"]["privacyStatus"] != privacy:
        raise Review("Playlist visibility differs from the requested setting.")
    return saved


def create(api, title, privacy):
    return (
        api.playlists()
        .insert(
            part="snippet,status",
            body={"snippet": {"title": title}, "status": {"privacyStatus": privacy}},
        )
        .execute()["id"]
    )


def members(api, playlist):
    return [
        (item["contentDetails"]["videoId"], item["id"])
        for item in pages(
            api.playlistItems(), part="contentDetails", playlistId=playlist
        )
    ]


def sync(api, playlist, desired, known, *, ledger=None, reorder=False):
    """ledger=None previews only. An operation must commit before each API mutation."""
    rows = members(api, playlist)
    counts = Counter(video for video, _ in rows)
    if len(set(desired)) != len(desired) or any(counts[v] > 1 for v in desired):
        raise Review("Duplicate managed video. Review playlist before syncing.")
    for video in desired:
        if not counts[video] and video in known:
            raise Review(
                f"Previously present video {video} was removed. Review before restoring."
            )
    if ledger:
        for video, item in rows:
            if video in desired:
                ledger.observe(video, item)
    for i, video in enumerate(desired):
        if counts[video]:
            continue
        later = set(desired[i + 1 :])
        position = next((j for j, (v, _) in enumerate(rows) if v in later), len(rows))
        print(f"Insert {video} at {position + 1}")
        item = None
        if ledger:
            ledger.begin("insert", video)
            snippet = {
                "playlistId": playlist,
                "position": position,
                "resourceId": {"kind": "youtube#video", "videoId": video},
            }
            try:
                item = (
                    api.playlistItems()
                    .insert(part="snippet", body={"snippet": snippet})
                    .execute()["id"]
                )
            except Exception:
                matches = [k for v, k in members(api, playlist) if v == video]
                if len(matches) != 1:
                    raise
                item = matches[0]
            ledger.observe(video, item)
        rows.insert(position, (video, item))
    # Preserve the slots occupied by external clips when moving managed entries.
    desired_set = set(desired)
    slots = [i for i, (v, _) in enumerate(rows) if v in desired_set]
    for dest, video in zip(slots, desired):
        current = next(j for j, (v, _) in enumerate(rows) if v == video)
        if current == dest:
            continue
        print(f"Move {video} to {dest + 1}")
        if ledger and not reorder:
            raise Review("Preview moves with --dry-run and approve using --reorder.")
        _, item = rows.pop(current)
        rows.insert(dest, (video, item))
        if ledger:
            ledger.begin("move", video)
            api.playlistItems().update(
                part="snippet",
                body={
                    "id": item,
                    "snippet": {
                        "playlistId": playlist,
                        "position": dest,
                        "resourceId": {"kind": "youtube#video", "videoId": video},
                    },
                },
            ).execute()
            ledger.finish("move", video, item)
    if ledger:
        actual = [v for v, _ in members(api, playlist) if v in desired_set]
        if actual != desired:
            raise Review(
                "Playlist missing or out of order. Check manual sorting and retry sync."
            )

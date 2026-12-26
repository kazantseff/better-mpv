"""Match persistent track preferences without selecting an ambiguous dub."""


def track_key(track):
    return [
        str(track.get(field_name) or "").strip().casefold() for field_name in ("lang", "title", "codec")
    ] + [
        bool(track.get("forced")),
        bool(track.get("external")),
    ]


def preference(raw, kind):
    selected = raw.get("aid" if kind == "audio" else "sid")
    if kind == "sub" and selected in ("no", False, None):
        return {"id": "no"}
    for track in raw.get("tracks", []):
        if track["type"] == kind and track["id"] == selected:
            return {"id": selected, "key": track_key(track)}


def match_track(tracks, kind, saved_track):
    if saved_track.get("id") == "no":
        return "no"
    key = saved_track["key"]
    candidates = [track for track in tracks if track["type"] == kind]
    exact = [track for track in candidates if track_key(track) == key]
    if exact:
        return next((track["id"] for track in exact if track["id"] == saved_track["id"]), exact[0]["id"])
    # Avoid silently switching dubs when more than one has the same language.
    for field in (1, 0):
        hits = [
            track
            for track in candidates
            if key[field] and track_key(track)[field] == key[field] and track_key(track)[3] == key[3]
        ]
        if len(hits) == 1:
            return hits[0]["id"]

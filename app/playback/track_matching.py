"""Match persistent track preferences without selecting an ambiguous dub."""


def track_key(track):
    return [str(track.get(k) or "").strip().casefold() for k in ("lang", "title", "codec")] + [
        bool(track.get("forced")),
        bool(track.get("external")),
    ]


def preference(raw, kind):
    selected = raw.get("aid" if kind == "audio" else "sid")
    if kind == "sub" and selected in ("no", False, None):
        return {"id": "no"}
    for t in raw.get("tracks", []):
        if t["type"] == kind and t["id"] == selected:
            return {"id": selected, "key": track_key(t)}


def match_track(tracks, kind, pref):
    if pref.get("id") == "no":
        return "no"
    key = pref["key"]
    candidates = [t for t in tracks if t["type"] == kind]
    exact = [t for t in candidates if track_key(t) == key]
    if exact:
        return next((t["id"] for t in exact if t["id"] == pref["id"]), exact[0]["id"])
    # Avoid silently switching dubs when more than one has the same language.
    for field in (1, 0):
        hits = [
            t
            for t in candidates
            if key[field] and track_key(t)[field] == key[field] and track_key(t)[3] == key[3]
        ]
        if len(hits) == 1:
            return hits[0]["id"]

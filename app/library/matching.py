"""Identify releases from published cards without making provider requests."""

from collections import Counter, defaultdict
from collections.abc import Sequence

from metadata import normalize_title, release_title
from views import ShowView

def library_release(view, *, match_entry=False):
    """Resolve local aliases and release year for library and recommendation matching."""
    ref = view.get("catalogRef", "")
    episodic = match_entry and not view["fileless"] and view["kind"] != "movie"
    folder, released = release_title(view["folder"], episodic=episodic)
    year = view["year"] or int(released or 0)
    aliases = {normalize_title(view["displayTitle"]), normalize_title(view["originalTitle"])}
    if not ref or (match_entry and not view["metaAvailable"]):
        aliases.add(normalize_title(folder))
    return ref, year, aliases - {""}

def entry_matches(cards: Sequence[ShowView], *, allow_names: bool) -> dict[str, str]:
    """Require one manual entry and one playable title. Never pick by scan order."""
    saved = [card for card in cards if card["fileless"]]
    if not saved:
        return {}
    by_ref: dict[tuple[str, str], set[str]] = defaultdict(set)
    by_name: dict[tuple[str, str], list[tuple[str, str, int]]] = defaultdict(list)
    for card in cards:
        if card["fileless"] or card["missing"]:
            continue
        key, kind = card["id"], card["kind"]
        ref, year, aliases = library_release(card, match_entry=True)
        if ref:
            by_ref[kind, ref].add(key)
        for name in aliases:
            by_name[kind, name].append((key, ref, year))

    candidates = {}
    for entry in saved:
        ref, year, aliases = library_release(entry, match_entry=True)
        kind = entry["kind"]
        keys = by_ref.get((kind, ref))
        if not keys:
            if not allow_names:
                continue
            keys = {
                key
                for name in aliases
                for key, other, released in by_name.get((kind, name), ())
                if not (ref and other) and not (year and released and year != released)
            }
        if len(keys) == 1:
            candidates[entry["id"]] = next(iter(keys))
    owners = Counter(candidates.values())
    return {entry: key for entry, key in candidates.items() if owners[key] == 1}

"""Validate and enrich recommendation cards before display or storage."""

import json
import re
from typing import NotRequired, TypedDict
from urllib.parse import urlencode

from chatgpt import Failure
from tmdb import IMAGE_BASE, TMDB_BASE, ProviderError, http_json, title_score


class Pick(TypedDict):
    key: str
    title: str
    year: int
    kind: str
    format: str
    genres: list[str]
    originalTitle: str
    synopsis: str
    why: str
    poster: str
    rating: str
    url: str
    tmdbRef: NotRequired[str]
    genreLocale: NotRequired[str]


def genre_names(values):
    names: dict[str, str] = {}
    if isinstance(values, list):
        for value in values:
            name = value.get("name") if isinstance(value, dict) else value
            if isinstance(name, str):
                name = " ".join(name.split())
                if 0 < len(name) <= 48:
                    names.setdefault(name.casefold(), name)
            if len(names) == 3:
                break
    return list(names.values())


def parse_cards(raw: str) -> list[Pick]:
    try:
        values = json.loads(raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```"))
    except ValueError:
        raise Failure("invalid") from None
    cards: list[Pick] = []
    seen = set()
    for item in values if isinstance(values, list) else []:
        if not isinstance(item, dict) or item.get("kind") not in ("movie", "series", "anime"):
            continue
        if item.get("format") not in ("movie", "tv") or type(item.get("year")) is not int:
            continue
        if not 1800 <= item["year"] <= 2100 or not all(
            isinstance(item.get(field_name), str)
            and item[field_name].strip()
            and len(item[field_name]) <= limit
            for field_name, limit in (("title", 180), ("synopsis", 800), ("why", 800))
        ):
            continue
        title = item["title"].strip()
        key = f"{title.casefold()}|{item['year']}|{item['format']}"
        if key in seen:
            continue
        seen.add(key)
        original = item.get("original_title")
        cards.append(
            Pick(
                key=key,
                title=title,
                year=item["year"],
                kind=item["kind"],
                genres=genre_names(item.get("genres")),
                originalTitle=original.strip()[:180] if isinstance(original, str) else "",
                format=item["format"],
                synopsis=item["synopsis"],
                why=item["why"],
                poster="",
                rating="",
                url="",
            )
        )
        if len(cards) == 5:
            break
    if not cards:
        raise Failure("invalid")
    return cards


def _pick_match(card, tmdb, token):
    """Search the international title, with an original-language or English retry."""
    titles = list(dict.fromkeys(filter(None, (card["title"], card.get("originalTitle")))))
    queries = [(titles[0], tmdb.locale), (titles[-1], "en-US")]
    candidates: dict[int, tuple[tuple[bool, bool, float], dict]] = {}
    for term, language in dict.fromkeys(queries):
        query = urlencode(dict(query=term, language=language, include_adult="false"))
        data = http_json(
            f"{TMDB_BASE}/search/{card['format']}?{query}", {"Authorization": "Bearer " + token}, timeout=4
        )
        for candidate in data.get("results", []):
            date = candidate.get("release_date") or candidate.get("first_air_date") or ""
            if not date[:4].isdigit() or not candidate.get("id"):
                continue
            distance = abs(int(date[:4]) - card["year"])
            names = [
                candidate.get(field_name)
                for field_name in ("title", "original_title", "name", "original_name")
                if candidate.get(field_name)
            ]
            scores = [title_score(title, names) for title in titles]
            exact = max(scores) == 1
            if distance > 1 or (distance and not exact) or max(scores) < 0.85:
                continue
            rank = (not distance, exact, sum(scores))
            if candidate["id"] not in candidates or rank > candidates[candidate["id"]][0]:
                candidates[candidate["id"]] = rank, candidate
        if any(rank[:2] == (True, True) for rank, _ in candidates.values()):
            break
    ordered = sorted(candidates.values(), key=lambda pair: pair[0], reverse=True)
    if not ordered or (len(ordered) > 1 and ordered[0][0] == ordered[1][0]):
        return None, False
    rank, candidate = ordered[0]
    # Festival and theatrical years may differ. Only exact releases can become library links.
    return candidate, all(rank[:2])


def enrich(card, tmdb):
    """Only trust poster paths and IDs from TMDB. A failed lookup must not discard a pick."""
    try:
        if not tmdb.settings.get("features", {}).get("online", True):
            return
        token = tmdb._token()
        if not token:
            return "token"
        category = card["format"]
        ref = card.get("tmdbRef", "")
        if ref and re.fullmatch(category + r":[1-9]\d*", ref):
            number = int(ref.split(":")[1])
            candidate = tmdb._fetch_details(number, token, category)
        elif card.get("year"):
            candidate, exact = _pick_match(card, tmdb, token)
            if not candidate:
                return
            number = int(candidate["id"])
            if exact and (card["kind"] == "anime" or (card["kind"] == "movie") == (category == "movie")):
                card["tmdbRef"] = f"{category}:{number}"
        else:
            return
        if not candidate:
            return
        card["url"] = f"https://www.themoviedb.org/{category}/{number}"
        if candidate.get("vote_average"):
            card["rating"] = f"★ {float(candidate['vote_average']):.1f}"
        path = candidate.get("poster_path") or ""
        genres = genre_names(candidate.get("genres"))
        if not ref and (not path or not genres):
            details = tmdb._fetch_details(number, token, category)
            if isinstance(details, dict):
                path = path or details.get("poster_path") or ""
                genres = genres or genre_names(details.get("genres"))
        if genres:
            card.update(genres=genres, genreLocale=tmdb.locale)
        if re.fullmatch(r"/[\w-]+\.\w+", path):
            card["poster"] = IMAGE_BASE + "/w342" + path
    except (ProviderError, OSError, TypeError, ValueError, KeyError, AttributeError):
        return

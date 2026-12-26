#!/usr/bin/env python3
"""Open-API helper for mpv intro_skip.lua.

Resolves the show (TMDB for series, Kitsu -> MAL for anime), fetches skip
intervals from TheIntroDB / AniSkip and caches the result. Standard library
only. Always prints a single JSON object to stdout.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

VERSION = 1
JSON_LIMIT = 8 * 1024 * 1024
UA = "mpv-intro-skip/1.0 (personal mpv helper)"
MAPPING_TTL = 30 * 24 * 3600
EPISODE_TTL = 30 * 24 * 3600
EMPTY_TTL = 6 * 3600


class ProviderError(Exception):
    pass


def log(msg: str) -> None:
    print(f"intro_skip_helper: {msg}", file=sys.stderr)


def normalize_title(value: object) -> str:
    text = str(value or "").lower().replace("ё", "е")
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


def has_cyrillic(text: str) -> bool:
    return any("\u0400" <= ch <= "\u04ff" for ch in text or "")


def title_score(query: str, names: list[str]) -> float:
    q = normalize_title(query)
    if not q:
        return 0.0
    best = 0.0
    q_tokens = set(q.split())
    for raw in names:
        n = normalize_title(raw)
        if not n:
            continue
        if q == n:
            return 1.0
        if n.startswith(q) or q.startswith(n):
            score = 0.85 + 0.1 * min(len(q), len(n)) / max(len(q), len(n))
        else:
            ratio = difflib.SequenceMatcher(None, q, n).ratio()
            n_tokens = set(n.split())
            union = q_tokens | n_tokens
            jaccard = len(q_tokens & n_tokens) / len(q_tokens | n_tokens) if union else 0.0
            score = max(ratio, 0.6 * ratio + 0.4 * jaccard)
        if score > best:
            best = score
    return best


def http_json(url: str, headers: dict[str, str] | None = None, timeout: float = 8.0):
    req_headers = {"User-Agent": UA, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read(JSON_LIMIT + 1)
            if len(body) > JSON_LIMIT:
                raise ProviderError("JSON response too large")
            return response.status, json.loads(body.decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        # Keep the status for no-data handling. Provider bodies may echo credentials.
        exc.close()
        raise ProviderError(f"HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"network error ({type(exc).__name__})") from None
    except (ValueError, RecursionError):
        raise ProviderError("invalid JSON") from None


def read_json_file(path: str):
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_json_file(path: str, data) -> None:
    try:
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
    except OSError as exc:
        log(f"cannot write cache ({type(exc).__name__})")


def read_token(path: str) -> str:
    if path and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as handle:
                for line in handle:
                    line = line.strip()
                    if line.startswith("#") or "=" not in line:
                        continue
                    key, value = line.split("=", 1)
                    if key.strip() == "TMDB_BEARER_TOKEN":
                        return value.strip().strip('"').strip("'")
        except OSError:
            pass
    return os.environ.get("TMDB_BEARER_TOKEN", "").strip()


# ---------------------------------------------------------------------------
# Resolve show mapping
# ---------------------------------------------------------------------------

def override_mapping(mappings: dict, title: str, show_dir: str):
    shows = mappings.get("shows") if isinstance(mappings, dict) else None
    if not isinstance(shows, dict):
        return None
    wanted = {normalize_title(title)}
    if show_dir:
        wanted.add(normalize_title(os.path.basename(show_dir.rstrip("/\\"))))
        wanted.add(normalize_title(show_dir))
    wanted.discard("")
    for key, value in shows.items():
        if str(key).startswith("_") or not isinstance(value, dict):
            continue
        if normalize_title(key) in wanted:
            return value
    return None


def search_tmdb_tv(title: str, token: str):
    if not token:
        raise ProviderError("TMDB token is missing")
    params = urllib.parse.urlencode({"query": title, "language": "ru-RU", "include_adult": "false"})
    url = "https://api.themoviedb.org/3/search/tv?" + params
    _, data = http_json(url, {"Authorization": "Bearer " + token})
    results = data.get("results") if isinstance(data, dict) else None
    best = None
    for item in results or []:
        names = [item.get("name") or "", item.get("original_name") or ""]
        score = title_score(title, names)
        if score > (best[0] if best else 0.0):
            best = (score, item.get("id"), item.get("name") or item.get("original_name") or "")
    if not best or not best[1] or best[0] < 0.62:
        return None
    return {"source": "theintrodb", "tmdb_id": int(best[1]), "name": best[2]}


def tmdb_search_tv_names_en(title: str, token: str):
    """Find English/romaji names for a (possibly Russian) anime title via TMDB."""
    if not token:
        return []
    params = urllib.parse.urlencode({"query": title, "language": "en-US", "include_adult": "false"})
    _, data = http_json("https://api.themoviedb.org/3/search/tv?" + params,
                        {"Authorization": "Bearer " + token})
    results = data.get("results") if isinstance(data, dict) else None
    if not results:
        return []
    if has_cyrillic(title):
        best = results[0]
    else:
        scored = []
        for index, item in enumerate(results):
            names = [item.get("name") or "", item.get("original_name") or ""]
            scored.append((title_score(title, names), -index, item))
        scored.sort(reverse=True, key=lambda x: (x[0], x[1]))
        if not scored or scored[0][0] < 0.6:
            return []
        best = scored[0][2]
    names = []
    for key in ("name", "original_name"):
        value = best.get(key)
        if value and value not in names:
            names.append(value)
    return names


def kitsu_resolve_title(title: str, episode: int | None, trust_top: bool = False):
    params = urllib.parse.urlencode({"filter[text]": title, "page[limit]": "8"})
    url = "https://kitsu.io/api/edge/anime?" + params
    _, data = http_json(url, {"Accept": "application/vnd.api+json"})
    items = data.get("data") if isinstance(data, dict) else None
    candidates = []
    for index, item in enumerate(items or []):
        attrs = item.get("attributes") or {}
        titles = attrs.get("titles") or {}
        names = [attrs.get("canonicalTitle") or ""]
        names.extend(str(titles.get(k) or "") for k in ("en", "en_jp", "en_us", "ja_jp"))
        score = title_score(title, names)
        candidates.append((score, -index, str(item.get("id") or ""), attrs))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    score, _, kitsu_id, attrs = candidates[0]
    episode_count = attrs.get("episodeCount")
    if episode_count and episode and episode > int(episode_count):
        log(f"Kitsu episodeCount={episode_count} < requested episode {episode}")

    if score < 0.6:
        if not trust_top:
            return None
        score, _, kitsu_id, attrs = sorted(candidates, key=lambda c: (c[1], c[0]), reverse=True)[0]
    if not kitsu_id:
        return None

    _, maps = http_json(
        f"https://kitsu.io/api/edge/anime/{urllib.parse.quote(kitsu_id)}/mappings?page[limit]=20",
        {"Accept": "application/vnd.api+json"},
    )
    mal_id = None
    for mapping in maps.get("data", []) if isinstance(maps, dict) else []:
        ma = mapping.get("attributes") or {}
        if ma.get("externalSite") == "myanimelist/anime":
            try:
                mal_id = int(ma.get("externalId"))
            except (TypeError, ValueError):
                mal_id = None
            break
    if not mal_id:
        return None
    return {"source": "aniskip", "mal_id": mal_id, "name": attrs.get("canonicalTitle") or title}


def search_kitsu_anime(title: str, episode: int | None, token: str = ""):
    # 1. Direct Kitsu search (works for English/romaji titles, sometimes Russian).
    resolved = kitsu_resolve_title(title, episode)
    if resolved:
        return resolved

    # 2. Russian/other title: let TMDB find the English name, then search Kitsu.
    if has_cyrillic(title) and token:
        try:
            names = tmdb_search_tv_names_en(title, token)
        except ProviderError as exc:
            log(f"TMDB name lookup failed: {exc}")
            names = []
        for name in names:
            resolved = kitsu_resolve_title(name, episode)
            if resolved:
                resolved["resolved_name"] = name
                return resolved

    # 3. Last resort: trust Kitsu's own relevance ordering for Cyrillic.
    if has_cyrillic(title):
        return kitsu_resolve_title(title, episode, trust_top=True)
    return None


def resolve_mapping(kind: str, title: str, show_dir: str, mappings: dict, cache: dict,
                    token: str, refresh: bool, episode: int | None):
    override = override_mapping(mappings, title, show_dir)
    if override:
        source = str(override.get("source") or "").lower()
        if source in ("theintrodb", "tv", "series") and override.get("tmdb_id"):
            return {"source": "theintrodb", "tmdb_id": int(override["tmdb_id"])}, "override"
        if source in ("aniskip", "anime") and override.get("mal_id"):
            return {"source": "aniskip", "mal_id": int(override["mal_id"])}, "override"
        if override.get("tmdb_id"):
            return {"source": "theintrodb", "tmdb_id": int(override["tmdb_id"])}, "override"
        if override.get("mal_id"):
            return {"source": "aniskip", "mal_id": int(override["mal_id"])}, "override"

    cache_map = cache.setdefault("mappings", {})
    now = time.time()

    def cached(kind_key: str):
        if refresh:
            return None
        entry = cache_map.get(kind_key)
        if isinstance(entry, dict) and now - float(entry.get("updated") or 0) < MAPPING_TTL:
            source = entry.get("source")
            if source == "theintrodb" and entry.get("tmdb_id"):
                return {"source": "theintrodb", "tmdb_id": int(entry["tmdb_id"])}
            if source == "aniskip" and entry.get("mal_id"):
                return {"source": "aniskip", "mal_id": int(entry["mal_id"])}
        return None

    kinds = [kind] if kind in ("series", "anime") else ["series", "anime"]
    for current in kinds:
        key = f"{current}:{normalize_title(title)}"
        hit = cached(key)
        if hit:
            return hit, "cache"

        resolved = None
        if current == "series":
            resolved = search_tmdb_tv(title, token)
        else:
            resolved = search_kitsu_anime(title, episode, token)
        if resolved:
            cache_map[key] = {**resolved, "updated": int(now)}
            cache["dirty"] = True
            return resolved, "search"

    return None, "none"


# ---------------------------------------------------------------------------
# Episode timestamps
# ---------------------------------------------------------------------------

def normalize_intervals(items, duration: float, default_kind: str | None = None):
    out = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        kind = default_kind or item.get("kind") or ""
        try:
            start = float(item.get("start"))
            end = float(item.get("end"))
        except (TypeError, ValueError):
            continue
        if duration > 0:
            end = min(end, duration + 0.5)
        if start < 0:
            start = 0.0
        if end - start < 0.5:
            continue
        if duration > 0 and start >= duration - 0.5:
            continue
        out.append({"kind": kind, "start": round(start, 3), "end": round(end, 3)})
    # Remove overlapping intervals of the same kind.
    out.sort(key=lambda x: (x["start"], x["end"]))
    cleaned = []
    for item in out:
        if cleaned and cleaned[-1]["kind"] == item["kind"] and item["start"] <= cleaned[-1]["end"] + 0.2:
            cleaned[-1]["end"] = max(cleaned[-1]["end"], item["end"])
        else:
            cleaned.append(item)
    return cleaned


def fetch_theintrodb(tmdb_id: int, season: int, episode: int, duration: float):
    params = {"tmdb_id": tmdb_id, "season": season, "episode": episode}
    if duration > 0:
        params["duration_ms"] = int(round(duration * 1000))
    url = "https://api.theintrodb.org/v4/media?" + urllib.parse.urlencode(params)
    try:
        _, data = http_json(url)
    except ProviderError as exc:
        if "HTTP 404" in str(exc):
            return [], True, "not_found"
        raise
    if not isinstance(data, dict):
        return [], True, "not_found"

    intervals = []
    kinds = (("recap", "recap"), ("intro", "opening"), ("credits", "ending"), ("preview", "preview"))
    for source_key, kind in kinds:
        raw_items = data.get(source_key) or []
        if isinstance(raw_items, dict):
            raw_items = [raw_items]
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            start_ms = item.get("start_ms")
            end_ms = item.get("end_ms")
            start = 0.0 if start_ms is None else float(start_ms) / 1000.0
            if end_ms is None:
                if duration <= 0:
                    continue
                end = float(duration)
            else:
                end = float(end_ms) / 1000.0
            intervals.append({"kind": kind, "start": start, "end": end})
    return normalize_intervals(intervals, duration), False, "ok"


def fetch_aniskip(mal_id: int, episode: int, duration: float):
    base = f"https://api.aniskip.com/v2/skip-times/{mal_id}/{episode}"

    def call(types: list[str]):
        params = [("types[]", t) for t in types]
        if duration > 0:
            params.append(("episodeLength", str(int(round(duration)))))
        url = base + "?" + urllib.parse.urlencode(params)
        try:
            _, data = http_json(url)
        except ProviderError as exc:
            # For an unknown episode / length AniSkip answers 404 (or 400 if no
            # episodeLength was supplied). This is "no data", not a failure.
            if "HTTP 404" in str(exc) or "HTTP 400" in str(exc):
                return {}
            raise
        return data if isinstance(data, dict) else {}

    kind_map = {
        "op": "opening", "mixed-op": "opening",
        "ed": "ending", "mixed-ed": "ending",
        "recap": "recap",
    }
    data = call(["op", "ed", "recap"])
    results = data.get("results") if data.get("found") else []
    if not results:
        data = call(["op", "ed", "mixed-op", "mixed-ed", "recap"])
        results = data.get("results") if data.get("found") else []
    if not results:
        return [], True, "not_found"

    intervals = []
    for result in results:
        if not isinstance(result, dict):
            continue
        kind = kind_map.get(str(result.get("skipType") or ""))
        interval = result.get("interval") or {}
        if not kind:
            continue
        try:
            start = float(interval.get("startTime"))
            end = float(interval.get("endTime"))
        except (TypeError, ValueError):
            continue
        intervals.append({"kind": kind, "start": start, "end": end})
    return normalize_intervals(intervals, duration), False, "ok"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--kind", default="auto", choices=["auto", "series", "anime"])
    parser.add_argument("--title", default="")
    parser.add_argument("--show-dir", default="")
    parser.add_argument("--season", type=int, default=0)
    parser.add_argument("--episode", type=int, default=0)
    parser.add_argument("--duration", type=float, default=0.0)
    parser.add_argument("--mappings", default="")
    parser.add_argument("--cache", default="")
    parser.add_argument("--token-file", default="")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError, ValueError):
        pass

    result = {"ok": False, "error": "unknown"}
    try:
        show_title = (args.title or "").strip()
        episode = int(args.episode or 0)
        duration = max(0.0, float(args.duration or 0.0))
        season = int(args.season or 0)

        if not show_title or episode <= 0:
            result = {"ok": False, "error": "no_episode", "detail": "title or episode is missing"}
            print(json.dumps(result, ensure_ascii=False))
            return 0

        mappings = read_json_file(args.mappings) if args.mappings else {}
        cache = read_json_file(args.cache) if args.cache else {}
        if not isinstance(cache, dict):
            cache = {}
        token = read_token(args.token_file) if args.token_file else ""

        resolved, how = resolve_mapping(
            args.kind, show_title, args.show_dir or "", mappings, cache, token, args.refresh, episode
        )
        if not resolved:
            if cache.get("dirty"):
                cache.pop("dirty", None)
                save_json_file(args.cache, cache)
            result = {"ok": False, "error": "no_match", "detail": f"show '{show_title}' not resolved"}
            print(json.dumps(result, ensure_ascii=False))
            return 0

        source = resolved["source"]
        if source == "theintrodb":
            if season <= 0:
                # Some folder structures omit the season in filenames; fall back to 1.
                season = 1
            cache_key = f"theintrodb:{resolved['tmdb_id']}:s{season}:e{episode}:d{int(round(duration / 5.0)) * 5}"
        else:
            cache_key = f"aniskip:{resolved['mal_id']}:e{episode}"

        episodes = cache.setdefault("episodes", {})
        now = time.time()
        cached = None if args.refresh else episodes.get(cache_key)
        if isinstance(cached, dict):
            age = now - float(cached.get("updated") or 0)
            if cached.get("empty"):
                if age < EMPTY_TTL:
                    cached = cached
                else:
                    cached = None
            elif age < EPISODE_TTL:
                cached = cached
            else:
                cached = None

        if cached is not None:
            intervals = cached.get("intervals") or []
            empty = bool(cached.get("empty"))
            status = str(cached.get("status") or ("empty" if empty else "ok"))
            from_cache = True
        else:
            if source == "theintrodb":
                intervals, empty, status = fetch_theintrodb(resolved["tmdb_id"], season, episode, duration)
            else:
                intervals, empty, status = fetch_aniskip(resolved["mal_id"], episode, duration)
            from_cache = False
            episodes[cache_key] = {
                "intervals": intervals,
                "empty": empty,
                "status": status,
                "updated": int(now),
            }
            cache["dirty"] = True

        # Keep cache bounded.
        if len(episodes) > 1500:
            for key in sorted(episodes, key=lambda k: float((episodes[k] or {}).get("updated") or 0))[:300]:
                episodes.pop(key, None)

        if cache.get("dirty"):
            cache["version"] = VERSION
            cache["dirty"] = False
            save_json_file(args.cache, cache)

        result = {
            "ok": True,
            "source": source,
            "id": resolved.get("tmdb_id") or resolved.get("mal_id"),
            "resolved_via": how,
            "intervals": intervals,
            "empty": bool(empty),
            "status": status,
            "from_cache": from_cache,
            "episode": episode,
            "season": season,
        }
    except Exception as exc:  # noqa: BLE001
        result = {"ok": False, "error": "exception", "detail": type(exc).__name__}

    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

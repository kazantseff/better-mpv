"""Build and enrich recommendation cards and run the jobs that publish them."""

from __future__ import annotations

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Event
from typing import TYPE_CHECKING, Any, NamedTuple, NotRequired, TypedDict
from urllib.parse import urlencode

from PySide6.QtCore import QTimer, SignalInstance

from chatgpt import Failure, Plan, ProtectedFile
from library.matching import library_release
from tmdb import IMAGE_BASE, TMDB_BASE, ProviderError, http_json, normalize_title, title_score
from views import ShowView

from .profile import INSTRUCTIONS, request_data

if TYPE_CHECKING:
    from journal import Journal
    from tmdb import MetadataService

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

_EAST_ASIAN_SCRIPT = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uff66-\uff9f]")

def _prefer_translation(card, alternate):
    if (_EAST_ASIAN_SCRIPT.search(card["title"]) and isinstance(alternate, str)
            and alternate.strip() and len(alternate) <= 180 and alternate.isprintable()
            and not _EAST_ASIAN_SCRIPT.search(alternate)):
        # Keep the original alias for matching and the existing key for votes and bookmarks.
        card["originalTitle"] = card["title"]
        card["title"] = alternate.strip()

def _decode_response(raw: str) -> Any:
    try:
        return json.loads(raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```"))
    except ValueError:
        raise Failure("invalid") from None

def parse_cards(raw: str) -> list[Pick]:
    return _parse_cards(_decode_response(raw))

def _parse_cards(values: Any) -> list[Pick]:
    cards: list[Pick] = []
    seen = set()
    for item in values if isinstance(values, list) else []:
        if not isinstance(item, dict) or item.get("kind") not in ("movie", "series", "anime"):
            continue
        if item.get("format") not in ("movie", "tv") or type(item.get("year")) is not int:
            continue
        if not 1800 <= item["year"] <= 2100 or not all(
                isinstance(item.get(field_name), str) and item[field_name].strip() and len(item[field_name]) <= limit
                for field_name, limit in (("title", 180), ("synopsis", 800), ("why", 800))):
            continue
        title = item["title"].strip()
        key = f"{title.casefold()}|{item['year']}|{item['format']}"
        if key in seen:
            continue
        seen.add(key)
        original = item.get("original_title")
        cards.append(
            Pick(key=key, title=title, year=item["year"], kind=item["kind"], genres=genre_names(item.get("genres")),
                 originalTitle=original.strip()[:180] if isinstance(original, str) else "", format=item["format"],
                 synopsis=item["synopsis"], why=item["why"], poster="", rating="", url=""))
        _prefer_translation(cards[-1], original)
        if len(cards) == 5:
            break
    if not cards:
        raise Failure("invalid")
    return cards

def _pick_match(card, tmdb, token, epoch):
    """Search the international title, with an original-language or English retry."""
    titles = list(dict.fromkeys(filter(None, (card["title"], card.get("originalTitle")))))
    queries = [(titles[0], tmdb.locale), (titles[-1], "en-US")]
    candidates: dict[int, tuple[tuple[bool, bool, float], dict]] = {}
    failure = None
    for term, language in dict.fromkeys(queries):
        if not tmdb._downloads or epoch != tmdb.cache_epoch:
            return None, False
        query = urlencode(dict(query=term, language=language, include_adult="false"))
        try:
            data = http_json(f"{TMDB_BASE}/search/{card['format']}?{query}", {"Authorization": "Bearer " + token},
                             timeout=4)
        except ProviderError as exc:
            if str(exc).startswith("HTTP 4"):
                raise
            failure = exc
            continue
        if epoch != tmdb.cache_epoch:
            return None, False
        for candidate in data.get("results", []):
            date = candidate.get("release_date") or candidate.get("first_air_date") or ""
            if not date[:4].isdigit() or not candidate.get("id"):
                continue
            distance = abs(int(date[:4]) - card["year"])
            names = [
                candidate.get(field_name) for field_name in ("title", "original_title", "name", "original_name")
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
    if not ordered and failure:
        raise failure
    if not ordered or (len(ordered) > 1 and ordered[0][0] == ordered[1][0]):
        return None, False
    rank, candidate = ordered[0]
    # Festival and theatrical years may differ. Only exact releases can become library links.
    return candidate, all(rank[:2])

def enrich(card, tmdb):
    """Only trust poster paths and IDs from TMDB. A failed lookup must not discard a pick."""
    try:
        if not tmdb._downloads or not tmdb.settings.get("features", {}).get("online", True):
            return
        epoch = tmdb.cache_epoch
        token = tmdb._token()
        if not token:
            return "token"
        category = card["format"]
        ref = card.get("tmdbRef", "")
        if ref and re.fullmatch(category + r":[1-9]\d*", ref):
            number = int(ref.split(":")[1])
            candidate = tmdb._fetch_details(number, token, category, report_errors=True)
        elif card.get("year"):
            candidate, exact = _pick_match(card, tmdb, token, epoch)
            if not candidate:
                return
            number = int(candidate["id"])
            if exact and (card["kind"] == "anime" or (card["kind"] == "movie") == (category == "movie")):
                card["tmdbRef"] = f"{category}:{number}"
        else:
            return
        if not candidate or epoch != tmdb.cache_epoch:
            return
        if card.get("tmdbRef"):
            _prefer_translation(card, candidate.get("title") or candidate.get("name"))
        card["url"] = f"https://www.themoviedb.org/{category}/{number}"
        if candidate.get("vote_average"):
            card["rating"] = f"★ {float(candidate['vote_average']):.1f}"
        path = candidate.get("poster_path") or ""
        genres = genre_names(candidate.get("genres"))
        if not ref and (not path or not genres):
            try:
                details = tmdb._fetch_details(number, token, category, report_errors=True)
            except ProviderError:
                if not path:
                    raise
                details = None
            if epoch != tmdb.cache_epoch:
                return
            if isinstance(details, dict):
                path = path or details.get("poster_path") or ""
                genres = genres or genre_names(details.get("genres"))
        if genres:
            card.update(genres=genres, genreLocale=tmdb.locale)
        if re.fullmatch(r"/[\w-]+\.\w+", path):
            card["poster"] = IMAGE_BASE + "/original" + path
    except ProviderError as exc:
        if str(exc) in ("HTTP 401", "HTTP 403"):
            return "token"
        return "unavailable" if str(exc).startswith("HTTP 4") else "temporary"
    except (OSError, TypeError, ValueError, KeyError, AttributeError):
        return

def fresh_picks(cards, views, backlog, turns=()):
    """Filter enriched candidates against the current local collection before saving a turn."""
    releases: dict[str, list[tuple[str, int, str]]] = {}
    known: set[str] = set()

    def remember(ref, year, media, aliases):
        if ref:
            known.add(ref)
        for name in aliases:
            releases.setdefault(name, []).append((ref, year, media))

    def names(card):
        return {normalize_title(card.get(k)) for k in ("title", "originalTitle")} - {""}

    def record(card):
        remember(card.get("tmdbRef", ""), card["year"] or 0, card["format"], names(card))

    for view in views:
        ref, year, aliases = library_release(view)
        media = ref.partition(":")[0] or {"movie": "movie", "series": "tv"}.get(view["kind"], "")
        remember(ref, year, media, aliases)
    for saved in backlog:
        record(saved)
    for _, picks in turns:
        for prior in picks:
            record(prior)
    fresh = []
    for card in cards:
        ref = card.get("tmdbRef", "")
        if ref in known:
            continue
        # Two different trusted IDs distinguish namesakes, even in the same year.
        if any(not (ref and other) and (not media or media == card["format"]) and
               (not year or year == card["year"])
               for alias in names(card) for other, year, media in releases.get(alias, ())):
            continue
        fresh.append(card)
        record(card)
    return fresh

@dataclass(frozen=True, slots=True, kw_only=True)
class RecommendationJob:
    action: str
    model: str = ""
    prompt: str = ""
    registration: int | None = None
    language: str = ""
    category: str = ""
    conversation_id: int = 0
    turns: tuple[tuple[str, list[Pick]], ...] = ()
    discussion: tuple[tuple[str, str], ...] = ()
    views: dict[str, ShowView] | None = None

@dataclass(slots=True, kw_only=True)
class RecommendationWorker:
    plan: Plan
    profile: ProtectedFile
    journal: "Journal"
    tmdb: "MetadataService"
    logger: logging.Logger
    cancel: Event
    completed: SignalInstance

    def execute(self, job: RecommendationJob) -> dict[str, Any]:
        if job.action == "login":
            return self.plan.run(job.action, self.cancel, job.registration)
        if job.action not in ("ask", "preview"):
            return self.plan.run(job.action, self.cancel)
        data = request_data(self.profile.read(), job.prompt, job.language, job.turns, self.journal, job.views,
                            job.discussion)
        if job.category:
            data["category"] = job.category
        if job.action == "preview":
            return {"preview": json.dumps(data, ensure_ascii=False, indent=2)}
        payload = dict(model=job.model, instructions=INSTRUCTIONS,
                       input=[dict(role="user", content=json.dumps(data, ensure_ascii=False))])
        response = _decode_response(self.plan.run(job.action, self.cancel, payload))
        if job.turns and isinstance(response, dict) and response.keys() == {"answer"}:
            answer = response["answer"]
            if not isinstance(answer, str) or not answer.strip() or len(answer) > 4000:
                raise Failure("invalid")
            return dict(answer=answer.strip(), prompt=job.prompt, conversation_id=job.conversation_id)
        cards = _parse_cards(response)
        if job.category:
            media = {"movie": "movie", "series": "tv"}.get(job.category)
            cards = [c for c in cards if c["kind"] == job.category and (not media or c["format"] == media)]
            if not cards:
                raise Failure("category")
        shown = {card["key"] for _, picks in job.turns for card in picks}
        cards = [card for card in cards if card["key"] not in shown]
        if not cards:
            raise Failure("repeated")
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda card: enrich(card, self.tmdb), cards))
        return dict(cards=cards, prompt=job.prompt, conversation_id=job.conversation_id)

    def run(self, job: RecommendationJob) -> None:
        try:
            result = self.execute(job)
        except Failure as exc:
            result = dict(error=exc.args[0], http=exc.args[1] if len(exc.args) > 1 else 0)
        except ImportError:
            result = dict(error="setup")
        except OSError:
            result = dict(error="network")
        except Exception:
            # Always clear busy state, including unexpected provider failures.
            self.logger.exception("Recommendation job failed")
            result = dict(error="service")
        try:
            self.completed.emit(result)
        except RuntimeError:
            pass  # The window closed during the request.

class DetailKey(NamedTuple):
    key: str
    original: str
    reference: str
    epoch: int
    online: bool
    poster: str
    genres: tuple[str, ...]

class PickDetails:
    def __init__(self, *, tmdb, lifetime, ready, updated, logger):
        self.tmdb = tmdb
        self.lifetime = lifetime
        self.ready = ready
        self.updated = updated
        self.logger = logger
        self._images = ThreadPoolExecutor(max_workers=3, thread_name_prefix="pick-metadata")
        self._pending: set[DetailKey] = set()
        self._details: dict[DetailKey, tuple[float, dict[str, Any]]] = {}

    def shutdown(self):
        self._images.shutdown(wait=False, cancel_futures=True)

    def request(self, key, source, online):
        tmdb = self.tmdb
        epoch = tmdb.cache_epoch
        identity = DetailKey(key, source.get("originalTitle", ""), source.get("tmdbRef", ""), epoch, online,
                             source.get("poster", ""), tuple(source.get("genres", ())))
        until, result = self._details.get(identity, (0, {}))
        if identity in self._pending or time.monotonic() < until:
            return result
        self._pending.add(identity)
        card = source.copy()
        retrying = bool(result.get("retrying"))

        def work():
            result: dict[str, Any] = {}
            try:
                if epoch != tmdb.cache_epoch or self.lifetime.closing:
                    return
                needs_genres = not card.get("genres") or card.get("genreLocale", tmdb.locale) != tmdb.locale
                if needs_genres and card.get("tmdbRef"):
                    cached = tmdb.cached({"tmdb_ref": card["tmdbRef"]}) or {}
                    if cached.get("genres"):
                        card["genres"] = genre_names(cached["genres"])
                        needs_genres = False
                _prefer_translation(card, card.get("originalTitle"))
                needs_title = bool(_EAST_ASIAN_SCRIPT.search(card["title"]) and card.get("why"))
                lookup = online and (not card.get("poster") or needs_genres or needs_title)
                reason = enrich(card, tmdb) if lookup else ""
                result = {
                    field_name: card[field_name]
                    for field_name in ("rating", "url", "tmdbRef", "genres") if card.get(field_name)
                }
                if card["title"] != source["title"]:
                    result["title"] = card["title"]
                result["needsToken"] = reason == "token"
                result["posterUrl"] = tmdb.pick_poster(card.get("poster", ""), card.get("tmdbRef", ""), epoch, online)
                if online and not result["posterUrl"] and not retrying and (
                        reason == "temporary" or (card.get("poster") and not reason)):
                    result["retry"] = True
            except (OSError, ValueError, TypeError, KeyError):
                self.logger.debug("Recommendation details unavailable", exc_info=True)
            finally:
                try:
                    self.ready.emit((identity, result))
                except RuntimeError:
                    pass

        self._images.submit(work)
        return result

    def publish(self, payload):
        identity, result = payload
        self._pending.discard(identity)
        if self.lifetime.closing or identity.epoch != self.tmdb.cache_epoch:
            return
        lifetime = 3600 if result.get("posterUrl") else 60
        if len(self._details) >= 256:
            self._details.pop(next(iter(self._details)))
        should_retry = result.pop("retry", False)
        self._details[identity] = time.monotonic() + lifetime, result
        self.updated.emit(identity.key)
        if should_retry:
            # Only a still-visible card will ask for the retry. Never regenerate picks.
            def retry():
                if self.lifetime.closing or self.tmdb.cache_epoch != identity.epoch:
                    return
                cached = self._details.get(identity)
                if cached and cached[1] is result:
                    self._details[identity] = 0, dict(result, retrying=True)
                    self.updated.emit(identity.key)

            QTimer.singleShot(2000, retry)

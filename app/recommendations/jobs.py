"""Background work for recommendation requests and visible card details."""

from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Event
from typing import TYPE_CHECKING, Any, NamedTuple

from PySide6.QtCore import SignalInstance

from chatgpt import Failure, Plan, ProtectedFile
from views.models import ShowView

from .cards import Pick, enrich, genre_names, parse_cards
from .profile import INSTRUCTIONS, request_data

if TYPE_CHECKING:
    from journal import Journal
    from tmdb import MetadataService


@dataclass(frozen=True, slots=True, kw_only=True)
class RecommendationJob:
    action: str
    model: str = ""
    prompt: str = ""
    registration: int | None = None
    language: str = ""
    conversation_id: int = 0
    turns: tuple[tuple[str, list[Pick]], ...] = ()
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
        data = request_data(self.profile.read(), job.prompt, job.language, job.turns, self.journal, job.views)
        if job.action == "preview":
            return {"preview": json.dumps(data, ensure_ascii=False, indent=2)}
        payload = dict(
            model=job.model,
            instructions=INSTRUCTIONS,
            input=[dict(role="user", content=json.dumps(data, ensure_ascii=False))],
        )
        cards = parse_cards(self.plan.run(job.action, self.cancel, payload))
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
        identity = DetailKey(
            key,
            source.get("tmdbRef", ""),
            epoch,
            online,
            source.get("poster", ""),
            tuple(source.get("genres", ())),
        )
        until, result = self._details.get(identity, (0, {}))
        if identity in self._pending or time.monotonic() < until:
            return result
        self._pending.add(identity)
        card = source.copy()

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
                reason = enrich(card, tmdb) if online and (not card.get("poster") or needs_genres) else ""
                result = {
                    field_name: card[field_name]
                    for field_name in ("rating", "url", "tmdbRef", "genres")
                    if card.get(field_name)
                }
                result["needsToken"] = reason == "token"
                result["posterUrl"] = tmdb.pick_poster(
                    card.get("poster", ""), card.get("tmdbRef", ""), epoch, online
                )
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
        self._details[identity] = time.monotonic() + lifetime, result
        self.updated.emit(identity.key)

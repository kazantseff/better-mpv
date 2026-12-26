"""Load visible artwork off the UI thread and reject stale cache generations."""

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, NamedTuple

from .cards import enrich, genre_names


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

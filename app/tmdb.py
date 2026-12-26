"""Метаданные и постеры TMDB для центра управления (только stdlib).

Токен читается из intro_skip/.env на сервере и никогда не попадает в API,
логи или ответы. Все сетевые ошибки превращаются в заглушку/старый кэш.
"""
from __future__ import annotations

from datetime import date
import difflib
import json
import os
import re
import shutil
import threading
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from config import parse_float, parse_int

TMDB_BASE = "https://api.themoviedb.org/3"
IMAGE_BASE = "https://image.tmdb.org/t/p"
OMDB_BASE = "https://www.omdbapi.com/"
CACHE_TTL = 30 * 24 * 3600
RETRY_AFTER_FAILURE = 5 * 60
RATING_RETRY_AFTER_FAILURE = 30 * 60
PROBE_TIMEOUT = 7.0
UA = "better-mpv-control/1.0 (personal mpv control center)"


class ProviderError(Exception):
    pass


def normalize_title(value: Any) -> str:
    text = str(value or "").lower().replace("ё", "е")
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


def _clean_title(value: Any) -> str:
    """Нормализовать название эпизода; пустые и N/A не считаются названием."""
    if not isinstance(value, str):
        return ""
    text = " ".join(value.replace("\x00", " ").split())
    if not text or text.upper() in ("N/A", "NONE", "NULL"):
        return ""
    return text[:200]


def has_cyrillic(text: Any) -> bool:
    return any("\u0400" <= ch <= "\u04ff" for ch in str(text or ""))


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


def _suggestion_queries(title):
    """Broaden a failed TMDB query, then rank the results against the original input."""
    yield title
    if len(title) < 4:
        return
    # Accidental key repeats. Try one change at a time to preserve valid double letters.
    for match in re.finditer(r"([^\W\d_])\1+", title):
        yield title[:match.start()] + title[match.start()+1:]
    words = title.split()
    if len(words) > 1:
        yield " ".join(words[:-1])
        yield " ".join(words[1:])
        yield max(words, key=len)
    else:
        yield title[:max(2, len(title) * 2 // 3)]
        yield title[:max(2, len(title) // 2)]


def read_env_value(path: str, name: str) -> str:
    """Читает значение KEY=VALUE из .env, не логируя содержимое файла."""
    if path and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as handle:
                for line in handle:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, value = line.split("=", 1)
                    if key.strip() == name:
                        return value.strip().strip('"').strip("'")
        except (OSError, UnicodeError):
            pass
    return ""


def read_token_file(path: str) -> str:
    """Читает TMDB_BEARER_TOKEN из .env, не логируя и не возвращая его наружу."""
    return read_env_value(path, "TMDB_BEARER_TOKEN") or (os.environ.get("TMDB_BEARER_TOKEN") or "").strip()


def read_omdb_key(path: str) -> str:
    """Читает OMDB_API_KEY из .env или переменной окружения (только для Python)."""
    return read_env_value(path, "OMDB_API_KEY") or (os.environ.get("OMDB_API_KEY") or "").strip()


def http_json(url: str, headers: dict[str, str] | None = None, timeout: float = 8.0) -> Any:
    req_headers = {"User-Agent": UA, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    request = urllib.request.Request(url, headers=req_headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", "replace")
            return json.loads(body)
    except urllib.error.HTTPError as exc:
        raise ProviderError(f"HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"network error: {type(exc).__name__}") from exc
    except (json.JSONDecodeError, ValueError) as exc:
        raise ProviderError("invalid JSON") from exc


def _download_file(url: str, destination: Path, timeout: float = 12.0) -> bool:
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "image/*"})
    tmp = destination.with_suffix(destination.suffix + ".tmp")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > 12 * 1024 * 1024:
                    return False
                chunks.append(chunk)
        data = b"".join(chunks)
        if not data:
            return False
        destination.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "wb") as handle:
            handle.write(data)
        os.replace(tmp, destination)
        return True
    except Exception:  # noqa: BLE001
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


class MetadataService:
    def __init__(self, settings: dict[str, Any], timeout: float = 8.0):
        self.settings = settings
        self.timeout = timeout
        self.language = "en" if settings.get("language") == "en" else "ru"
        self.control_dir = Path(settings["control_dir"])
        self.cache_dir = self.control_dir / "cache"
        self.image_dir = self.cache_dir / "images"
        self._downloads = settings.get("features", {}).get("online", True)
        self.meta_path = self.cache_dir / "metadata.json"
        self.mappings_file = settings.get("intro_mappings_file") or ""
        self.token_file = settings.get("intro_token_file") or ""
        self._lock = threading.RLock()
        self._disk_lock = threading.Lock()
        self._epoch = 0
        self._queued: dict[str, dict[str, Any]] = {}
        self._revisions: dict[str, int] = {}
        self._meta: dict[str, Any] = self._load_meta()
        self._worker: threading.Thread | None = None
        self._fetching: set[tuple[int, str]] = set()
        self._failed: dict[str, float] = {}
        self._rating_queue: OrderedDict[tuple[str, int], dict[str, Any]] = OrderedDict()
        self._rating_worker: threading.Thread | None = None
        self._rating_fetching: set[tuple[str, int]] = set()
        self._rating_failed: dict[tuple[str, int], float] = {}
        self._rating_pending: dict[str, dict[str, Any]] = {}
        self.last_error: str | None = None
        self.generation = 0  # растёт после каждого успешного обновления метаданных

    # ---------- кэш на диске ----------

    def _load_meta(self) -> dict[str, Any]:
        try:
            with open(self.meta_path, "r", encoding="utf-8-sig") as handle:
                raw = json.load(handle)
            if isinstance(raw, dict) and isinstance(raw.get("shows"), dict):
                ratings = raw.get("episode_ratings")
                return {
                    "version": 1,
                    "shows": raw["shows"],
                    "episode_ratings": ratings if isinstance(ratings, dict) else {},
                }
        except (OSError, ValueError, RecursionError):
            pass
        return {"version": 1, "shows": {}, "episode_ratings": {}}

    def _save_meta(self, snapshot: dict[str, Any]) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.meta_path.with_suffix(".json.tmp")
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(snapshot, handle, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, self.meta_path)
        except OSError:
            pass

    def _token(self) -> str:
        return read_token_file(self.token_file)

    def set_language(self, code: str) -> None:
        with self._lock:
            if self.language != code:
                self.language = code
                self._invalidate_requests()

    @property
    def locale(self) -> str:
        return "en-US" if self.language == "en" else "ru-RU"

    def cache_key(self, show: dict[str, Any]) -> str:
        if show.get("tmdb_ref"):
            return ("en:" if self.language == "en" else "") + "tmdb:" + show["tmdb_ref"]
        key = normalize_title(show.get("folder") or show.get("title") or "")
        if key and show.get("kind") == "movie":
            key = "movie:" + key
        # Unprefixed keys preserve the original Russian cache.
        return "en:" + key if key and self.language == "en" else key

    # ---------- привязки ----------

    def _mapping_for(self, show: dict[str, Any]) -> dict[str, Any] | None:
        if not self.mappings_file:
            return None
        try:
            with open(self.mappings_file, "r", encoding="utf-8-sig") as handle:
                raw = json.load(handle)
        except (OSError, ValueError, RecursionError):
            return None
        shows = raw.get("shows") if isinstance(raw, dict) else None
        if not isinstance(shows, dict):
            return None
        wanted = {
            normalize_title(show.get("folder")),
            normalize_title(show.get("title")),
            normalize_title(os.path.basename(str(show.get("show_dir") or "").rstrip("/\\"))),
        }
        wanted.discard("")
        for key, value in shows.items():
            if str(key).startswith("_") or not isinstance(value, dict):
                continue
            if normalize_title(key) in wanted:
                return value
        return None

    # ---------- проверка свежести ----------

    def _image_exists(self, filename: Any) -> bool:
        if not isinstance(filename, str) or not filename or "\x00" in filename:
            return False
        name = os.path.basename(filename)
        return (self.image_dir / name).is_file()

    def _entry_needs_refresh(self, key: str, entry: Any, now: float) -> bool:
        if not isinstance(entry, dict):
            return True
        updated = parse_float(entry.get("updated"), 0.0)
        if not 0 <= now - updated <= CACHE_TTL or entry.get("image_retry"):
            return True
        if entry.get("poster_file") and not self._image_exists(entry.get("poster_file")):
            return True
        if entry.get("backdrop_file") and not self._image_exists(entry.get("backdrop_file")):
            return True
        return False

    def _recently_failed(self, key: str, now: float) -> bool:
        return now - self._failed.get(key, 0.0) < RETRY_AFTER_FAILURE

    def _rating_entry_locked(self, key: str) -> dict[str, Any] | None:
        ratings = self._meta.get("episode_ratings")
        entry = ratings.get(key) if isinstance(ratings, dict) else None
        return entry if isinstance(entry, dict) else None

    def _rating_season_locked(self, key: str, season: int) -> dict[str, Any] | None:
        entry = self._rating_entry_locked(key)
        seasons = entry.get("seasons") if isinstance(entry, dict) else None
        item = seasons.get(str(int(season))) if isinstance(seasons, dict) else None
        return item if isinstance(item, dict) else None

    def _omdb_key(self) -> str:
        return read_omdb_key(self.token_file)

    def _rating_needs_refresh_locked(self, key: str, season: int, now: float) -> bool:
        item = self._rating_season_locked(key, season)
        if item is None:
            return True
        source = str(item.get("source") or "")
        if source == "tmdb":
            # Резервные оценки TMDB: старый кэш без названий обновим один раз,
            # затем пробуем OMDb снова после бэкоффа.
            if not item.get("titles_checked"):
                return True
            return now >= parse_float(item.get("retry_at"), 0.0)
        if source != "omdb":
            return True
        if not item.get("stills_checked"):
            # Старый кэш без миниатюр — обновим один раз.
            return True
        if not item.get("titles_checked"):
            # Старый кэш без названий серий — обновим один раз.
            return True
        updated = parse_float(item.get("updated"), 0.0)
        return not (0 <= now - updated <= CACHE_TTL)

    def needs_refresh(self, show: dict[str, Any], now: float | None = None) -> bool:
        now = time.time() if now is None else now
        key = self.cache_key(show)
        with self._lock:
            entry = self._meta["shows"].get(key)
        return self._entry_needs_refresh(key, entry, now)

    def revisions(self) -> tuple[int, dict[str, int]]:
        with self._lock:
            return self._epoch, self._revisions.copy()

    @property
    def cache_epoch(self) -> int:
        with self._lock:
            return self._epoch

    def is_fetching(self) -> bool:
        with self._lock:
            worker = self._worker
            rating_worker = self._rating_worker
            return bool(
                (worker is not None and worker.is_alive())
                or (rating_worker is not None and rating_worker.is_alive())
                or self._fetching
                or self._rating_fetching
                or self._rating_queue
            )

    # ---------- публичное чтение ----------

    @staticmethod
    def _other_language_key(key: str) -> str:
        return key[3:] if key.startswith("en:") else "en:" + key

    def _other_language_entry(self, key: str) -> dict[str, Any]:
        entry = self._meta["shows"].get(self._other_language_key(key))
        return entry if isinstance(entry, dict) else {}

    def cached(self, show: dict[str, Any]) -> dict[str, Any] | None:
        key = self.cache_key(show)
        with self._lock:
            entry = self._meta["shows"].get(key) or self._other_language_entry(key)
            if not isinstance(entry, dict) or not entry:
                return None
            data = dict(entry)
        year = str(data.get("year") or "")
        if not year.isascii() or not year.isdecimal() or len(year) > 4:
            data["year"] = None
        for field in ("title", "original_title", "overview"):
            if not isinstance(data.get(field), str):
                data[field] = ""
        genres = data.get("genres")
        data["genres"] = [s for s in genres if isinstance(s, str) and s] if isinstance(genres, list) else []
        rating = parse_float(data.get("rating"), -1.0)
        data["rating"] = rating if 0 <= rating <= 10 else None
        for field in ("poster_file", "backdrop_file"):
            if not isinstance(data.get(field), str) or "\x00" in data[field]:
                data[field] = None
        return data

    def poster_file(self, show: dict[str, Any]) -> Path | None:
        entry = self.cached(show)
        if not entry:
            return None
        filename = os.path.basename(str(entry.get("poster_file") or ""))
        if not filename:
            return None
        path = self.image_dir / filename
        return path if path.is_file() else None

    def backdrop_file(self, show: dict[str, Any]) -> Path | None:
        entry = self.cached(show)
        if not entry:
            return None
        filename = os.path.basename(str(entry.get("backdrop_file") or ""))
        if not filename:
            return None
        path = self.image_dir / filename
        return path if path.is_file() else None

    def allow_downloads(self, enabled):
        with self._lock:
            self._downloads = enabled
            if not enabled:
                self._queued.clear()
                self._rating_queue.clear()
                self._rating_pending.clear()

    def prefetch(self, shows: list[dict[str, Any]], *, expected_epoch: int | None = None) -> bool:
        # Один проход без токена вместо чтения файла для каждой папки.
        if not self._downloads or not shows or not self._token():
            return False
        now = time.time()
        with self._lock:
            epoch = self._epoch
            if expected_epoch is not None and expected_epoch != epoch:
                return False
            pending = {key: show for show in shows if (key := self.cache_key(show))
                       and (epoch, key) not in self._fetching and not self._recently_failed(key, now)}
            entries = self._meta["shows"].copy()
        needed = {key: show for key, show in pending.items()
                  if self._entry_needs_refresh(key, entries.get(key), now)}
        with self._lock:
            if epoch != self._epoch:
                return False
            if not self._downloads:
                return False
            self._queued.update(needed)
            if self._worker is not None:
                return True
            if not self._queued:
                return False
            self._worker = threading.Thread(target=self._prefetch_worker, daemon=True, name="tmdb-prefetch")
            self._worker.start()
            return True

    def _prefetch_worker(self) -> None:
        while True:
            with self._lock:
                if not self._queued:
                    self._worker = None
                    return
                key = next(iter(self._queued))
                show = self._queued.pop(key)
                epoch = self._epoch
            try:
                self.ensure_show(show, epoch=epoch)
            except Exception as exc:
                self.last_error = type(exc).__name__

    # ---------- оценки эпизодов (OMDb / IMDb, резервно TMDB) ----------

    @staticmethod
    def _season_list(seasons: Any) -> list[int]:
        if isinstance(seasons, (int, float, str)):
            seasons = [seasons]
        result: list[int] = []
        for value in seasons or []:
            if isinstance(value, bool):
                continue
            try:
                season = int(value)
            except (TypeError, ValueError):
                continue
            if season < 0 or season in result:
                continue
            result.append(season)
        return result

    def _tmdb_id_for(self, key: str, show: dict[str, Any] | None = None) -> int:
        if show and show.get("tmdb_ref"):
            category, number = show["tmdb_ref"].split(":")
            return int(number) if category == "tv" else 0
        with self._lock:
            show_entry = self._meta["shows"].get(key)
            if isinstance(show_entry, dict):
                tmdb_id = parse_int(show_entry.get("tmdb_id"), 0)
                if tmdb_id > 0:
                    return tmdb_id
            entry = self._rating_entry_locked(key)
            tmdb_id = parse_int(entry.get("tmdb_id"), 0) if entry else 0
            if tmdb_id > 0:
                return tmdb_id
        if show is not None:
            mapping = self._mapping_for(show) or {}
            tmdb_id = parse_int(mapping.get("tmdb_id"), 0)
            if tmdb_id > 0:
                return tmdb_id
        return 0

    def episode_rating(self, show: dict[str, Any], season: Any, episode: Any) -> dict[str, Any] | None:
        """Оценка эпизода из кэша TMDB: {"rating": 8.4, "votes": 1200} или None."""
        if not isinstance(show, dict):
            return None
        key = self.cache_key(show)
        if not key:
            return None
        if isinstance(season, bool) or isinstance(episode, bool):
            return None
        season_number = parse_int(season, -1)
        episode_number = parse_int(episode, 0)
        if season_number < 0 or episode_number <= 0:
            return None
        with self._lock:
            item = (self._rating_season_locked(key, season_number)
                    or self._rating_season_locked(self._other_language_key(key), season_number))
            episodes = item.get("episodes") if isinstance(item, dict) else None
            raw = episodes.get(str(episode_number)) if isinstance(episodes, dict) else None
            if not isinstance(raw, dict):
                return None
            rating = parse_float(raw.get("rating"), -1.0)
            votes = max(0, parse_int(raw.get("votes"), 0))
            source = str(raw.get("source") or "TMDB")
        if not (0 < rating <= 10):
            return None
        return {"rating": round(rating, 1), "votes": votes, "source": source}

    def episode_title(self, show: dict[str, Any], season: Any, episode: Any) -> str:
        """Название эпизода из кэша TMDB/OMDb (без сетевых запросов)."""
        if not isinstance(show, dict):
            return ""
        key = self.cache_key(show)
        if not key:
            return ""
        if isinstance(season, bool) or isinstance(episode, bool):
            return ""
        season_number = parse_int(season, -1)
        episode_number = parse_int(episode, 0)
        if season_number < 0 or episode_number <= 0:
            return ""
        with self._lock:
            item = (self._rating_season_locked(key, season_number)
                    or self._rating_season_locked(self._other_language_key(key), season_number))
            episodes = item.get("episodes") if isinstance(item, dict) else None
            raw = episodes.get(str(episode_number)) if isinstance(episodes, dict) else None
            title = raw.get("title") if isinstance(raw, dict) else ""
        return _clean_title(title)

    def still_file(self, show: dict[str, Any], season: Any, episode: Any) -> Path | None:
        """Файл миниатюры (кадра) эпизода из кэша TMDB, если он уже скачан."""
        if not isinstance(show, dict):
            return None
        key = self.cache_key(show)
        if not key:
            return None
        if isinstance(season, bool) or isinstance(episode, bool):
            return None
        season_number = parse_int(season, -1)
        episode_number = parse_int(episode, 0)
        if season_number < 0 or episode_number <= 0:
            return None
        with self._lock:
            item = (self._rating_season_locked(key, season_number)
                    or self._rating_season_locked(self._other_language_key(key), season_number))
            episodes = item.get("episodes") if isinstance(item, dict) else None
            raw = episodes.get(str(episode_number)) if isinstance(episodes, dict) else None
            filename = os.path.basename(str(raw.get("still") or "")) if isinstance(raw, dict) else ""
        if not filename or "\x00" in filename:
            return None
        path = self.image_dir / filename
        return path if path.is_file() else None

    @staticmethod
    def _local_episode_map(show: dict[str, Any]) -> dict[int, list[int]]:
        result: dict[int, list[int]] = {}
        for ep in show.get("episodes") or []:
            if not isinstance(ep, dict):
                continue
            try:
                season = int(ep.get("season") or 0)
                episode = int(ep.get("episode") or 0)
            except (TypeError, ValueError):
                continue
            if season < 0 or episode <= 0:
                continue
            numbers = result.setdefault(season, [])
            if episode not in numbers:
                numbers.append(episode)
        return result

    @staticmethod
    def _valid_imdb_id(value: Any) -> str:
        text = str(value or "").strip()
        if len(text) > 2 and text[:2] == "tt" and text[2:].isdigit():
            return text
        return ""

    def _show_title_for_ratings(self, key: str, show: dict[str, Any] | None = None) -> str:
        with self._lock:
            entry = self._meta["shows"].get(key)
            if isinstance(entry, dict):
                title = str(entry.get("original_title") or entry.get("title") or "").strip()
                if title:
                    return title
        if show is not None:
            return str(show.get("title") or show.get("folder") or "").strip()
        return ""

    def request_episode_ratings(
        self, show: dict[str, Any], seasons: Any, *, priority: bool = False, force: bool = False,
    ) -> bool:
        """Поставить сезоны в фоновую очередь оценок (OMDb/IMDb, резервно TMDB)."""
        if not isinstance(show, dict) or show.get("tmdb_ref", "").startswith("movie:"):
            return False
        if not self._downloads:
            return False
        key = self.cache_key(show)
        seasons_list = self._season_list(seasons)
        if not key or not seasons_list:
            return False
        if not self._omdb_key() and not self._token():
            return False
        tmdb_id = self._tmdb_id_for(key, show)
        local_map = self._local_episode_map(show)
        title = self._show_title_for_ratings(key, show)
        now = time.time()
        with self._lock:
            if tmdb_id <= 0:
                pending = self._rating_pending.get(key)
                if not isinstance(pending, dict):
                    pending = {"seasons": set(), "episodes": {}, "title": title}
                    self._rating_pending[key] = pending
                pending.setdefault("seasons", set()).update(seasons_list)
                if title and not pending.get("title"):
                    pending["title"] = title
                episodes = pending.setdefault("episodes", {})
                for season in seasons_list:
                    if local_map.get(season):
                        episodes[season] = list(local_map[season])
                return False
            return self._queue_ratings_locked(
                key, tmdb_id, seasons_list, now=now, priority=priority, force=force,
                local_map=local_map, title=title,
            )

    def _queue_ratings_locked(
        self, key: str, tmdb_id: int, seasons: list[int], *, now: float,
        priority: bool = False, force: bool = False,
        local_map: dict[int, list[int]] | None = None,
        title: str = "",
    ) -> bool:
        queued = False
        local_map = local_map or {}
        for raw_season in seasons:
            season = int(raw_season)
            if not force:
                if not self._rating_needs_refresh_locked(key, season, now):
                    continue
                if now - self._rating_failed.get((key, season), 0.0) < RATING_RETRY_AFTER_FAILURE:
                    continue
            if (key, season) in self._rating_fetching:
                continue
            token_key = (key, season)
            self._rating_queue[token_key] = {
                "tmdb_id": int(tmdb_id),
                "local_episodes": list(local_map.get(season) or []),
                "title": title,
            }
            if priority:
                self._rating_queue.move_to_end(token_key, last=False)
            queued = True
        if queued and (self._rating_worker is None or not self._rating_worker.is_alive()):
            self._rating_worker = threading.Thread(
                target=self._rating_worker_main, name="tmdb-ratings", daemon=True,
            )
            self._rating_worker.start()
        return queued

    def _activate_pending_ratings(self, key: str, tmdb_id: Any) -> None:
        resolved = parse_int(tmdb_id, 0)
        if resolved <= 0:
            return
        with self._lock:
            pending = self._rating_pending.pop(key, None)
            if not isinstance(pending, dict):
                return
            seasons = sorted(pending.get("seasons") or [])
            if not seasons:
                return
            local_map = pending.get("episodes") or {}
            title = str(pending.get("title") or "")
            if not title:
                entry = self._meta["shows"].get(key)
                if isinstance(entry, dict):
                    title = str(entry.get("original_title") or entry.get("title") or "").strip()
            self._queue_ratings_locked(
                key, resolved, seasons, now=time.time(), local_map=local_map, title=title,
            )

    def _rating_worker_main(self) -> None:
        while True:
            with self._lock:
                if not self._rating_queue:
                    self._rating_worker = None
                    return
                (key, season), meta = self._rating_queue.popitem(last=False)
                if (key, season) in self._rating_fetching:
                    continue
                self._rating_fetching.add((key, season))
                epoch = self._epoch
            result = None
            try:
                result = self._fetch_combined_episode_ratings(key, season, meta, epoch)
            except Exception as exc:  # noqa: BLE001
                self.last_error = type(exc).__name__
                result = None
            self._store_episode_ratings(key, season, meta, result, epoch)

    def _resolve_imdb_id(self, key: str, tmdb_id: int, title: str, token_tmdb: str, omdb_key: str) -> str:
        with self._lock:
            entry = self._rating_entry_locked(key)
            cached = self._valid_imdb_id(entry.get("imdb_id")) if entry else ""
        if cached:
            return cached
        if tmdb_id > 0 and token_tmdb:
            try:
                data = http_json(
                    f"{TMDB_BASE}/tv/{int(tmdb_id)}/external_ids",
                    {"Authorization": "Bearer " + token_tmdb}, timeout=self.timeout,
                )
            except ProviderError:
                data = None
            if isinstance(data, dict):
                imdb = self._valid_imdb_id(data.get("imdb_id"))
                if imdb:
                    return imdb
        if omdb_key and title:
            params = urllib.parse.urlencode({"apikey": omdb_key, "t": title, "type": "series"})
            try:
                data = http_json(OMDB_BASE + "?" + params, timeout=self.timeout)
            except ProviderError:
                data = None
            if isinstance(data, dict) and str(data.get("Response")).lower() == "true":
                imdb = self._valid_imdb_id(data.get("imdbID"))
                if imdb:
                    return imdb
        return ""

    def _fetch_omdb_ratings(self, imdb_id: str, season: int, omdb_key: str) -> dict[str, Any] | None:
        params = urllib.parse.urlencode({"apikey": omdb_key, "i": imdb_id, "Season": str(int(season))})
        try:
            data = http_json(OMDB_BASE + "?" + params, timeout=self.timeout)
        except ProviderError as exc:
            self.last_error = str(exc)
            return None
        if not isinstance(data, dict):
            self.last_error = "bad_omdb_payload"
            return None
        if str(data.get("Response")).lower() != "true":
            self.last_error = "omdb: " + str(data.get("Error") or "error")[:80]
            return None
        listed = data.get("Episodes")
        if not isinstance(listed, list):
            self.last_error = "bad_omdb_payload"
            return None
        episodes: dict[str, dict[str, Any]] = {}
        unrated: list[int] = []
        for item in listed:
            if not isinstance(item, dict):
                continue
            try:
                number = int(str(item.get("Episode") or "").strip())
            except (TypeError, ValueError):
                continue
            if number <= 0:
                continue
            entry: dict[str, Any] = {}
            title = _clean_title(item.get("Title"))
            if title:
                entry["title"] = title
            rating = parse_float(str(item.get("imdbRating") or "").replace(",", "."), -1.0)
            if 0 < rating <= 10:
                votes_text = str(item.get("imdbVotes") or "").replace(",", "").strip()
                votes = max(0, parse_int(votes_text, 0)) if votes_text and votes_text.upper() != "N/A" else 0
                entry.update({
                    "rating": round(rating, 1), "votes": votes, "source": "IMDb",
                })
            else:
                unrated.append(number)
            if entry:
                episodes[str(number)] = entry
        return {"episodes": episodes, "unrated": unrated}

    def _fetch_episode_ratings(self, tmdb_id: int, season: int, epoch: int) -> dict[str, Any] | None:
        """Данные сезона TMDB: названия серий, резервные оценки и still_path."""
        token = self._token()
        if not token:
            self.last_error = "no_token"
            return None
        params = urllib.parse.urlencode({"language": self.locale})
        url = f"{TMDB_BASE}/tv/{int(tmdb_id)}/season/{int(season)}?{params}"
        try:
            data = http_json(url, {"Authorization": "Bearer " + token}, timeout=self.timeout)
        except ProviderError as exc:
            if str(exc) == "HTTP 404":
                # Сезона нет в TMDB (например, другая нумерация) — не долбим API.
                return {"updated": int(time.time()), "episodes": {}}
            self.last_error = str(exc)
            return None
        if epoch != self._epoch:
            return None
        if not isinstance(data, dict) or not isinstance(data.get("episodes"), list):
            self.last_error = "bad_episode_payload"
            return None

        def item_title(item: dict[str, Any]) -> str:
            for field in ("name", "original_name"):
                title = _clean_title(item.get(field))
                if title:
                    return title
            return ""

        raw_episodes = [item for item in data["episodes"] if isinstance(item, dict)]
        titles: dict[int, str] = {}
        for item in raw_episodes:
            number = parse_int(item.get("episode_number"), 0)
            if number > 0:
                titles[number] = item_title(item)
        missing = {
            number for item in raw_episodes
            for number in (parse_int(item.get("episode_number"), 0),)
            if number > 0 and "name" in item and not _clean_title(item.get("name"))
            and not titles.get(number)
        }
        if missing and self.language == "ru":
            # В русской локализации имя может быть пустым — берём английское.
            en_params = urllib.parse.urlencode({"language": "en-US"})
            try:
                en_data = http_json(
                    f"{TMDB_BASE}/tv/{int(tmdb_id)}/season/{int(season)}?{en_params}",
                    {"Authorization": "Bearer " + token}, timeout=self.timeout,
                )
            except ProviderError:
                en_data = None
            if epoch != self._epoch:
                return None
            if isinstance(en_data, dict) and isinstance(en_data.get("episodes"), list):
                for item in en_data["episodes"]:
                    if not isinstance(item, dict):
                        continue
                    number = parse_int(item.get("episode_number"), 0)
                    if number in missing and not titles.get(number):
                        titles[number] = item_title(item)

        episodes: dict[str, dict[str, Any]] = {}
        for item in raw_episodes:
            number = parse_int(item.get("episode_number"), 0)
            if number <= 0:
                continue
            entry: dict[str, Any] = {"still_path": str(item.get("still_path") or "")}
            title = titles.get(number) or ""
            if title:
                entry["title"] = title
            rating = parse_float(item.get("vote_average"), -1.0)
            votes = max(0, parse_int(item.get("vote_count"), 0))
            if 0 < rating <= 10 and votes > 0:
                entry["rating"] = round(rating, 1)
                entry["votes"] = votes
            episodes[str(number)] = entry
        return {"updated": int(time.time()), "episodes": episodes}

    def _collect_stills(
        self, tmdb_id: int, season: int, episodes: dict[str, Any], epoch: int,
        only: list[int] | None = None,
    ) -> dict[str, str]:
        """Скачать недостающие кадры эпизодов (w300) в кэш изображений."""
        if tmdb_id <= 0 or not episodes:
            return {}
        wanted = {int(x) for x in (only or []) if int(x) > 0}
        jobs: list[tuple[str, str, str]] = []
        for raw_number, item in episodes.items():
            if not isinstance(item, dict):
                continue
            still_path = str(item.get("still_path") or "")
            if not still_path.startswith("/"):
                continue
            number = parse_int(raw_number, 0)
            if number <= 0 or (wanted and number not in wanted):
                continue
            filename = f"still_{int(tmdb_id)}_{int(season)}_{number}.jpg"
            jobs.append((str(number), still_path, filename))
        if not jobs:
            return {}
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

        def fetch(job: tuple[str, str, str]) -> tuple[str, str] | None:
            number, still_path, filename = job
            target = self.image_dir / filename
            if not target.is_file():
                if not self._download_image(f"{IMAGE_BASE}/w300{still_path}", filename, epoch):
                    return None
            return number, filename

        result: dict[str, str] = {}
        with ThreadPoolExecutor(max_workers=min(8, len(jobs))) as pool:
            for outcome in pool.map(fetch, jobs):
                if outcome:
                    result[outcome[0]] = outcome[1]
        return result

    def _fetch_combined_episode_ratings(
        self, key: str, season: int, meta: dict[str, Any], epoch: int,
    ) -> dict[str, Any] | None:
        token_tmdb = self._token()
        omdb_key = self._omdb_key()
        tmdb_id = parse_int(meta.get("tmdb_id"), 0)
        title = str(meta.get("title") or "")
        local_episodes = [int(x) for x in (meta.get("local_episodes") or []) if int(x) > 0]
        imdb_id = ""
        omdb_result = None
        if omdb_key:
            imdb_id = self._resolve_imdb_id(key, tmdb_id, title, token_tmdb, omdb_key)
            if imdb_id:
                omdb_result = self._fetch_omdb_ratings(imdb_id, season, omdb_key)
        if epoch != self._epoch:
            return None
        tmdb_loaded = False
        tmdb_eps: dict[str, Any] = {}
        if tmdb_id > 0 and token_tmdb:
            tmdb_data = self._fetch_episode_ratings(tmdb_id, season, epoch)
            if epoch != self._epoch:
                return None
            if isinstance(tmdb_data, dict):
                tmdb_loaded = True
                tmdb_eps = tmdb_data.get("episodes") or {}
        stills = self._collect_stills(tmdb_id, season, tmdb_eps, epoch, local_episodes) if tmdb_loaded else {}
        if epoch != self._epoch:
            return None
        stills_checked = bool(tmdb_loaded or not token_tmdb or tmdb_id <= 0)
        titles_checked = bool(tmdb_loaded or not token_tmdb or tmdb_id <= 0)
        if omdb_result is not None:
            episodes: dict[str, dict[str, Any]] = {}
            for raw_number, raw_item in (omdb_result.get("episodes") or {}).items():
                if isinstance(raw_item, dict):
                    episodes[str(raw_number)] = dict(raw_item)
            # Какие серии остались без оценки IMDb: локальные номера сезона,
            # а если их нет — серии, для которых OMDb вернул N/A.
            needed = set(local_episodes) if local_episodes else set(omdb_result.get("unrated") or [])
            for raw_number, item in tmdb_eps.items():
                if not isinstance(item, dict):
                    continue
                number = parse_int(raw_number, 0)
                if number <= 0:
                    continue
                episode_key = str(number)
                entry = episodes.get(episode_key)
                if not isinstance(entry, dict):
                    entry = {}
                title = _clean_title(item.get("title"))
                if title:
                    entry["title"] = title
                current_rating = parse_float(entry.get("rating"), -1.0) if entry else -1.0
                if not (0 < current_rating <= 10) and number in needed and item.get("rating"):
                    entry.update({
                        "rating": item["rating"],
                        "votes": int(item.get("votes") or 0),
                        "source": "TMDB",
                    })
                if entry:
                    episodes[episode_key] = entry
            for number, filename in stills.items():
                entry = episodes.get(str(number))
                if not isinstance(entry, dict):
                    entry = {}
                    episodes[str(number)] = entry
                entry["still"] = filename
            return {
                "updated": int(time.time()), "episodes": episodes,
                "source": "omdb", "imdb_id": imdb_id,
                "stills_checked": stills_checked, "titles_checked": titles_checked,
            }
        if tmdb_loaded:
            episodes = {}
            for number, item in tmdb_eps.items():
                if not isinstance(item, dict):
                    continue
                entry: dict[str, Any] = {}
                title = _clean_title(item.get("title"))
                if title:
                    entry["title"] = title
                if item.get("rating"):
                    entry.update(rating=item["rating"], votes=int(item.get("votes") or 0), source="TMDB")
                if number in stills:
                    entry["still"] = stills[number]
                if entry:
                    episodes[str(number)] = entry
            if episodes:
                return {
                    "updated": int(time.time()), "episodes": episodes, "source": "tmdb",
                    "imdb_id": imdb_id, "stills_checked": True, "titles_checked": True,
                }
        if not omdb_key and not token_tmdb:
            self.last_error = "no_token"
        return None

    def _store_episode_ratings(
        self, key: str, season: int, meta: dict[str, Any], result: dict[str, Any] | None, epoch: int,
    ) -> bool:
        with self._disk_lock:
            with self._lock:
                self._rating_fetching.discard((key, season))
                if self._epoch != epoch:
                    return False
                if result is None:
                    self._rating_failed[(key, season)] = time.time()
                    if not self.last_error:
                        self.last_error = "ratings_failed"
                    return False
                ratings = self._meta.setdefault("episode_ratings", {})
                if not isinstance(ratings, dict):
                    ratings = {}
                    self._meta["episode_ratings"] = ratings
                show_ratings = ratings.get(key)
                if not isinstance(show_ratings, dict):
                    show_ratings = {}
                    ratings[key] = show_ratings
                seasons = show_ratings.get("seasons")
                if not isinstance(seasons, dict):
                    seasons = {}
                    show_ratings["seasons"] = seasons
                tmdb_id = parse_int(meta.get("tmdb_id"), 0)
                if tmdb_id > 0:
                    show_ratings["tmdb_id"] = tmdb_id
                imdb_id = self._valid_imdb_id(result.get("imdb_id"))
                if imdb_id:
                    show_ratings["imdb_id"] = imdb_id
                source = str(result.get("source") or "omdb")
                season_entry: dict[str, Any] = {
                    "updated": int(result.get("updated") or time.time()),
                    "source": source,
                    "stills_checked": bool(result.get("stills_checked")),
                    "titles_checked": bool(result.get("titles_checked")),
                    "episodes": result.get("episodes") or {},
                }
                if source == "tmdb":
                    season_entry["retry_at"] = int(time.time() + RATING_RETRY_AFTER_FAILURE)
                seasons[str(int(season))] = season_entry
                self._rating_failed.pop((key, season), None)
                self.generation += 1
                self._revisions[key] = self.generation
                snapshot = {
                    "version": 1,
                    "shows": self._meta["shows"].copy(),
                    "episode_ratings": self._meta["episode_ratings"].copy(),
                }
            self._save_meta(snapshot)
            return True

    # ---------- загрузка метаданных ----------

    def suggest_titles(self, kind, query, cancelled):
        """Return ranked candidates only. A partial title must never bind a library item."""
        title = normalize_title(query)
        if not self._downloads or len(title) < 2:
            return []
        token = self._token()
        if not token:
            raise ProviderError("no_token")
        endpoint = {"movie": "movie", "series": "tv", "anime": "multi"}[kind]
        language = "ru-RU" if has_cyrillic(query) else "en-US"
        year = ""
        match = re.fullmatch(r"(.+) ((?:19|20)\d{2})", title)
        if match:
            title, year = match.groups()
        candidates = {}
        attempted = set()
        for term in _suggestion_queries(title):
            if cancelled() or not self._downloads or len(attempted) >= 4:
                break
            if term in attempted or len(term) < 2:
                continue
            attempted.add(term)
            params = urllib.parse.urlencode(dict(query=term, language=language, include_adult="false"))
            data = http_json(f"{TMDB_BASE}/search/{endpoint}?{params}",
                             {"Authorization": "Bearer " + token}, timeout=min(4, self.timeout))
            for hit in data.get("results") or []:
                media = hit.get("media_type", endpoint)
                if media not in ("movie", "tv") or hit.get("adult"):
                    continue
                if kind == "anime" and 16 not in (hit.get("genre_ids") or []):  # TMDB Animation
                    continue
                number = parse_int(hit.get("id"), 0)
                name = _clean_title(hit.get("title") or hit.get("name"))
                original = _clean_title(hit.get("original_title") or hit.get("original_name"))
                if number <= 0 or not name:
                    continue
                released = str(hit.get("release_date") or hit.get("first_air_date") or "")[:4]
                if not released.isdecimal():
                    released = ""
                score = title_score(title, [name, original])
                if term != title and score < 0.58:
                    continue
                ref = f"{media}:{number}"
                weight = score + (0.25 if year and year == released else 0)
                candidates.setdefault(ref, (weight, dict(title=name, original=original,
                                                           year=released, media=media, ref=ref,
                                                           rating=parse_float(hit.get("vote_average"), 0),
                                                           posterPath=hit.get("poster_path") or "")))
            if candidates and max(s for s, _ in candidates.values()) >= 0.8:
                break
        return [item for _, item in sorted(candidates.values(), key=lambda pair: -pair[0])[:5]]

    def _search_show(self, folder: str, token: str, category="tv") -> int | None:
        year = ""
        if category == "movie":
            title = folder.replace(".", " ").replace("_", " ")
            match = re.search(r"(?<!\d)(?:19|20)\d{2}(?!\d)", title)
            if match and title[:match.start()].strip(" (["):
                year = match.group()
                title = title[:match.start()].strip(" ([")
            folder = re.split(r"\b(?:2160p|1080p|720p|4k|bluray|web-dl)\b", title, flags=re.I)[0].strip(" -[(") or folder
        attempts = [self.locale, "ru-RU" if self.language == "en" else "en-US"]
        for language in attempts:
            params = urllib.parse.urlencode({"query": folder, "language": language, "include_adult": "false"})
            if year:
                params += "&primary_release_year=" + year
            try:
                data = http_json(f"{TMDB_BASE}/search/{category}?{params}",
                                 {"Authorization": "Bearer " + token}, timeout=self.timeout)
            except ProviderError:
                continue
            results = data.get("results") if isinstance(data, dict) else None
            best: tuple[float, int] | None = None
            for item in results or []:
                if not isinstance(item, dict):
                    continue
                tmdb_id = parse_int(item.get("id"), 0)
                if tmdb_id <= 0:
                    continue
                names = [str(item.get("name") or item.get("title") or ""), str(item.get("original_name") or item.get("original_title") or "")]
                score = title_score(folder, names)
                if best is None or score > best[0]:
                    best = (score, tmdb_id)
            if best and best[0] >= 0.55:
                return best[1]
        return None

    def series_id(self, show):
        if show.get("kind") == "movie" or show.get("tmdb_ref", "").startswith("movie:"):
            return 0
        if show.get("tmdb_ref"):
            return int(show["tmdb_ref"].split(":")[1])
        return parse_int((self.cached(show) or {}).get("tmdb_id"), 0)

    def upcoming(self, series_id, today):
        """Use broadcast dates as supplied, without guessing time zones or weekly intervals."""
        token = self._token()
        if not self._downloads or not token:
            raise ProviderError("no_token")
        show = self._fetch_details(series_id, token)
        if not show:
            raise ProviderError("details_failed")
        episodes = {}

        def add(ep):
            try:
                day = date.fromisoformat(ep.get("air_date") or "")
            except (TypeError, ValueError):
                return
            season = parse_int(ep.get("season_number"), 0)
            number = parse_int(ep.get("episode_number"), 0)
            if day >= today and season > 0 and number > 0:
                episodes[season, number] = dict(day=day.isoformat(), label=f"S{season:02}E{number:02}")

        upcoming = show.get("next_episode_to_air") or {}
        add(upcoming)
        seasons = {parse_int(upcoming.get("season_number"), 0)}
        if show.get("status") not in ("Ended", "Canceled"):
            seasons.add(parse_int(show.get("number_of_seasons"), 0))
        seasons.update(parse_int(s.get("season_number"), 0) for s in show.get("seasons") or []
                       if str(s.get("air_date") or "") >= today.isoformat())
        for season in sorted(seasons):
            if season <= 0 or not self._downloads:
                continue
            url = f"{TMDB_BASE}/tv/{series_id}/season/{season}?language={self.locale}"
            data = http_json(url, {"Authorization": "Bearer " + token}, timeout=self.timeout)
            for ep in data.get("episodes") or []:
                add(ep)
        return [episodes[key] for key in sorted(episodes)]

    def _fetch_details(self, tmdb_id: int, token: str, category="tv") -> dict[str, Any] | None:
        headers = {"Authorization": "Bearer " + token}
        for language in (["en-US"] if self.language == "en" else ["ru-RU", "en-US"]):
            try:
                data = http_json(f"{TMDB_BASE}/{category}/{tmdb_id}?language={language}", headers, timeout=self.timeout)
            except ProviderError:
                continue
            if isinstance(data, dict) and data.get("id"):
                return data
        return None

    def _download_image(self, url: str, filename: str, epoch: int) -> bool:
        # Загрузка в отдельную папку. Очистка кэша не ждёт сеть и отменяет
        # публикацию старого результата, в том числе самого файла картинки.
        with tempfile.TemporaryDirectory(dir=self.cache_dir) as tmp:
            image = Path(tmp) / filename
            if not _download_file(url, image):
                return False
            with self._disk_lock:
                if epoch != self._epoch:
                    return False
                self.image_dir.mkdir(parents=True, exist_ok=True)
                os.replace(image, self.image_dir / filename)
                return True

    def pick_poster(self, url, ref, epoch, online):
        """Share local library posters and cache provider images for the recommendation UI."""
        if re.fullmatch(r"(?:movie|tv):[1-9]\d*", ref):
            category, number = ref.split(":")
            media_id = "movie_" + number if category == "movie" else number
            for prefix in (("en_", "") if self.language == "en" else ("", "en_")):
                local = self.image_dir / f"poster_{prefix}{media_id}.jpg"
                if local.is_file():
                    return local.resolve().as_uri()
        match = re.fullmatch(re.escape(IMAGE_BASE) + r"/w342/([\w-]+\.(?:jpg|jpeg|png|webp))", url)
        if not match:
            return ""
        filename = "pick_" + match[1]
        local = self.image_dir / filename
        if not local.is_file() and online and self._downloads and epoch == self.cache_epoch:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            self._download_image(url, filename, epoch)
        return local.resolve().as_uri() if local.is_file() else ""

    def _fetch_metadata(self, show: dict[str, Any], epoch: int) -> dict[str, Any] | None:
        token = self._token()
        if not token:
            self.last_error = "no_token"
            return None

        if show.get("tmdb_ref"):
            category, number = show["tmdb_ref"].split(":")
            tmdb_id = int(number)
            source = "selection"
        else:
            category = "movie" if show.get("kind") == "movie" else "tv"
            mapping = {} if category == "movie" else self._mapping_for(show) or {}
            tmdb_id = parse_int(mapping.get("tmdb_id"), 0)
            source = "mapping" if tmdb_id > 0 else "search"
        movie = category == "movie"
        if tmdb_id <= 0:
            with self._lock:
                existing = self._other_language_entry(self.cache_key(show))
                tmdb_id = parse_int(existing.get("tmdb_id"), 0)

        if tmdb_id <= 0:
            tmdb_id = self._search_show(show.get("folder") or "", token, category) or 0
        if tmdb_id <= 0:
            self.last_error = "no_match"
            return None

        details = self._fetch_details(tmdb_id, token, category)
        if details is None:
            self.last_error = "details_failed"
            return None

        self.image_dir.mkdir(parents=True, exist_ok=True)
        media_id = f"movie_{tmdb_id}" if movie else str(tmdb_id)
        if self.language == "en":
            media_id = "en_" + media_id
        poster_file = f"poster_{media_id}.jpg"
        backdrop_file = f"backdrop_{media_id}.jpg"
        poster_path = str(details.get("poster_path") or "")
        backdrop_path = str(details.get("backdrop_path") or "")
        poster_ok = (self.image_dir / poster_file).is_file()
        if not poster_ok and poster_path:
            poster_ok = self._download_image(f"{IMAGE_BASE}/w500{poster_path}", poster_file, epoch)
        backdrop_ok = (self.image_dir / backdrop_file).is_file()
        if not backdrop_ok and backdrop_path:
            backdrop_ok = self._download_image(f"{IMAGE_BASE}/w1280{backdrop_path}", backdrop_file, epoch)

        if movie:
            details = dict(details, name=details.get("title"), original_name=details.get("original_title"),
                           first_air_date=details.get("release_date"))
        first_air = str(details.get("first_air_date") or "")
        year = parse_int(first_air[:4], 0) if len(first_air) >= 4 else 0
        genres = []
        for genre in details.get("genres") or []:
            if isinstance(genre, dict) and genre.get("name"):
                genres.append(str(genre["name"]))

        result = {
            "tmdb_id": tmdb_id,
            "title": str(details.get("name") or details.get("original_name") or show.get("folder") or ""),
            "original_title": str(details.get("original_name") or ""),
            "overview": str(details.get("overview") or ""),
            "year": year or None,
            "genres": genres[:4],
            "rating": round(parse_float(details.get("vote_average"), 0.0), 1) or None,
            "seasons": parse_int(details.get("number_of_seasons"), 0) or None,
            "episodes": parse_int(details.get("number_of_episodes"), 0) or None,
            "status": str(details.get("status") or ""),
            "image_retry": bool((poster_path and not poster_ok) or (backdrop_path and not backdrop_ok)),
            "poster_file": poster_file if poster_ok else None,
            "backdrop_file": backdrop_file if backdrop_ok else None,
            "updated": int(time.time()),
            "source": source,
        }
        return result

    def ensure_show(self, show: dict[str, Any], force: bool = False, *, epoch: int | None = None) -> dict[str, Any] | None:
        key = self.cache_key(show)
        if not key:
            return None
        now = time.time()
        with self._lock:
            if epoch is not None and epoch != self._epoch:
                return None
            epoch = self._epoch
            existing = self._meta["shows"].get(key)
            existing_copy = dict(existing) if isinstance(existing, dict) else None
            if not force and isinstance(existing, dict) and not self._entry_needs_refresh(key, existing, now):
                return existing_copy
            if (epoch, key) in self._fetching:
                return existing_copy
            self._fetching.add((epoch, key))

        try:
            result = self._fetch_metadata(show, epoch)
        except Exception as exc:  # noqa: BLE001
            self.last_error = type(exc).__name__
            result = None

        with self._disk_lock:
            with self._lock:
                self._fetching.discard((epoch, key))
                if self._epoch != epoch:
                    return None
                if result is None:
                    self._failed[key] = time.time()
                    return existing_copy
                self._meta["shows"][key] = result
                if result.get("image_retry"):
                    self._failed[key] = time.time()
                else:
                    self._failed.pop(key, None)
                self.last_error = None
                self.generation += 1
                self._revisions[key] = self.generation
                snapshot = {
                    "version": 1,
                    "shows": self._meta["shows"].copy(),
                    "episode_ratings": self._meta.get("episode_ratings", {}).copy(),
                }
            self._save_meta(snapshot)
        self._activate_pending_ratings(key, result.get("tmdb_id"))
        return dict(result)

    # ---------- очистка и статистика ----------

    def _invalidate_requests(self) -> None:
        self._epoch += 1
        self.generation += 1
        self._queued.clear()
        self._revisions.clear()
        self._failed.clear()
        self._rating_queue.clear()
        self._rating_fetching.clear()
        self._rating_failed.clear()
        self._rating_pending.clear()

    def clear_cache(self) -> None:
        with self._disk_lock:
            # Публикуем пустой снимок и его поколение одновременно.
            self.meta_path.unlink(missing_ok=True)
            with self._lock:
                self._invalidate_requests()
                self._meta = {"version": 1, "shows": {}, "episode_ratings": {}}
            try:
                shutil.rmtree(self.image_dir)
            except FileNotFoundError:
                pass

    def cache_info(self) -> dict[str, Any]:
        with self._lock:
            count = len(self._meta["shows"])
        files = 0
        size = 0
        try:
            with os.scandir(self.image_dir) as paths:
                for path in paths:
                    try:
                        if path.is_file():
                            size += path.stat().st_size
                            files += 1
                    except OSError:
                        continue
        except OSError:
            pass
        return {"metadata_entries": count, "image_files": files, "image_bytes": size}


# ---------------------------------------------------------------------------
# Проверка доступности API
# ---------------------------------------------------------------------------

def _probe_http(url: str, headers: dict[str, str] | None = None, accept_json: bool = True) -> dict[str, Any]:
    started = time.monotonic()
    request_headers = {"User-Agent": UA, "Accept": "application/json" if accept_json else "*/*"}
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(url, headers=request_headers)
    try:
        with urllib.request.urlopen(request, timeout=PROBE_TIMEOUT) as response:
            response.read(4096)
            code = response.status
        latency = int((time.monotonic() - started) * 1000)
        ok = 200 <= code < 300
        return {
            "ok": ok,
            "label": "Доступен" if ok else "Ошибка API",
            "status": "ok" if ok else f"http_{code}",
            "http_status": code,
            "latency_ms": latency,
            "detail": f"HTTP {code}",
        }
    except urllib.error.HTTPError as exc:
        latency = int((time.monotonic() - started) * 1000)
        code = int(exc.code)
        if code in (401, 403):
            label, status = "Ошибка авторизации", "unauthorized"
        else:
            label, status = "Ошибка API", f"http_{code}"
        return {
            "ok": False, "label": label, "status": status,
            "http_status": code, "latency_ms": latency, "detail": f"HTTP {code}",
        }
    except (TimeoutError, OSError, urllib.error.URLError) as exc:
        latency = int((time.monotonic() - started) * 1000)
        reason = getattr(exc, "reason", exc)
        is_timeout = isinstance(reason, TimeoutError) or "timed out" in str(reason).lower()
        return {
            "ok": False,
            "label": "Таймаут" if is_timeout else "Нет соединения",
            "status": "timeout" if is_timeout else "network",
            "http_status": None,
            "latency_ms": latency,
            "detail": "Сервер не ответил вовремя" if is_timeout else "Сетевая ошибка",
        }


def probe_providers(service: MetadataService | None) -> dict[str, Any]:
    """Проверяет TMDB, TheIntroDB и AniSkip. Возвращает только статусы, без секретов."""

    def probe_tmdb() -> dict[str, Any]:
        token = service._token() if service is not None else read_token_file("")
        if not token:
            return {
                "ok": False, "label": "Нет токена", "status": "no_token",
                "http_status": None, "latency_ms": 0,
                "detail": "Файл intro_skip/.env не содержит TMDB_BEARER_TOKEN",
            }
        params = urllib.parse.urlencode({"language": "ru-RU"})
        result = _probe_http(f"{TMDB_BASE}/configuration?{params}", {"Authorization": "Bearer " + token})
        if result["status"] == "http_404":
            # Другой безопасный эндпоинт, если /configuration недоступен.
            result = _probe_http(f"{TMDB_BASE}/tv/1399?{params}", {"Authorization": "Bearer " + token})
        return result

    def probe_theintrodb() -> dict[str, Any]:
        params = urllib.parse.urlencode({
            "tmdb_id": 1399, "season": 2, "episode": 6, "duration_ms": 3239456,
        })
        return _probe_http(f"https://api.theintrodb.org/v4/media?{params}")

    def probe_aniskip() -> dict[str, Any]:
        params = urllib.parse.urlencode([
            ("types[]", "op"), ("types[]", "ed"), ("types[]", "recap"), ("episodeLength", 1447),
        ])
        return _probe_http(f"https://api.aniskip.com/v2/skip-times/16498/5?{params}")

    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {
            "tmdb": pool.submit(probe_tmdb),
            "theintrodb": pool.submit(probe_theintrodb),
            "aniskip": pool.submit(probe_aniskip),
        }
        providers: dict[str, Any] = {}
        for name, future in futures.items():
            try:
                providers[name] = future.result(timeout=PROBE_TIMEOUT + 3)
            except Exception as exc:  # noqa: BLE001
                providers[name] = {
                    "ok": False, "label": "Нет соединения", "status": "network",
                    "http_status": None, "latency_ms": 0, "detail": type(exc).__name__,
                }
    return {"checked_at": int(time.time()), "providers": providers}

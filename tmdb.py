"""Метаданные и постеры TMDB для центра управления (только stdlib).

Токен читается из intro_skip/.env на сервере и никогда не попадает в API,
логи или ответы. Все сетевые ошибки превращаются в заглушку/старый кэш.
"""
from __future__ import annotations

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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from config import parse_float, parse_int

TMDB_BASE = "https://api.themoviedb.org/3"
IMAGE_BASE = "https://image.tmdb.org/t/p"
CACHE_TTL = 30 * 24 * 3600
RETRY_AFTER_FAILURE = 5 * 60
PROBE_TIMEOUT = 7.0
UA = "better-mpv-control/1.0 (personal mpv control center)"


class ProviderError(Exception):
    pass


def normalize_title(value: Any) -> str:
    text = str(value or "").lower().replace("ё", "е")
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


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


def read_token_file(path: str) -> str:
    """Читает TMDB_BEARER_TOKEN из .env, не логируя и не возвращая его наружу."""
    if path and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as handle:
                for line in handle:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, value = line.split("=", 1)
                    if key.strip() == "TMDB_BEARER_TOKEN":
                        return value.strip().strip('"').strip("'")
        except (OSError, UnicodeError):
            pass
    return (os.environ.get("TMDB_BEARER_TOKEN") or "").strip()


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
        self.last_error: str | None = None
        self.generation = 0  # растёт после каждого успешного обновления метаданных

    # ---------- кэш на диске ----------

    def _load_meta(self) -> dict[str, Any]:
        try:
            with open(self.meta_path, "r", encoding="utf-8-sig") as handle:
                raw = json.load(handle)
            if isinstance(raw, dict) and isinstance(raw.get("shows"), dict):
                return {"version": 1, "shows": raw["shows"]}
        except (OSError, ValueError, RecursionError):
            pass
        return {"version": 1, "shows": {}}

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

    @staticmethod
    def cache_key(show: dict[str, Any]) -> str:
        key = normalize_title(show.get("folder") or show.get("title") or "")
        return "movie:" + key if key and show.get("kind") == "movie" else key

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
            return bool((worker is not None and worker.is_alive()) or self._fetching)

    # ---------- публичное чтение ----------

    def cached(self, show: dict[str, Any]) -> dict[str, Any] | None:
        key = self.cache_key(show)
        with self._lock:
            entry = self._meta["shows"].get(key)
            if not isinstance(entry, dict):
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

    # ---------- загрузка метаданных ----------

    def _search_show(self, folder: str, token: str, category="tv") -> int | None:
        year = ""
        if category == "movie":
            title = folder.replace(".", " ").replace("_", " ")
            match = re.search(r"(?<!\d)(?:19|20)\d{2}(?!\d)", title)
            if match and title[:match.start()].strip(" (["):
                year = match.group()
                title = title[:match.start()].strip(" ([")
            folder = re.split(r"\b(?:2160p|1080p|720p|4k|bluray|web-dl)\b", title, flags=re.I)[0].strip(" -[(") or folder
        attempts = ["ru-RU"]
        if not has_cyrillic(folder):
            attempts.append("en-US")
        else:
            attempts.append("en-US")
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

    def _fetch_details(self, tmdb_id: int, token: str, category="tv") -> dict[str, Any] | None:
        headers = {"Authorization": "Bearer " + token}
        for language in ("ru-RU", "en-US"):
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

    def _fetch_metadata(self, show: dict[str, Any], epoch: int) -> dict[str, Any] | None:
        token = self._token()
        if not token:
            self.last_error = "no_token"
            return None

        movie = show.get("kind") == "movie"
        category = "movie" if movie else "tv"
        mapping = {} if movie else self._mapping_for(show) or {}
        tmdb_id = parse_int(mapping.get("tmdb_id"), 0)
        source = "mapping" if tmdb_id > 0 else "search"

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
                snapshot = {"version": 1, "shows": self._meta["shows"].copy()}
            self._save_meta(snapshot)
            return dict(result)

    # ---------- очистка и статистика ----------

    def clear_cache(self) -> None:
        with self._disk_lock:
            # Публикуем пустой снимок и его поколение одновременно.
            self.meta_path.unlink(missing_ok=True)
            with self._lock:
                self._epoch += 1
                self.generation += 1
                self._queued.clear()
                self._revisions.clear()
                self._failed.clear()
                self._meta = {"version": 1, "shows": {}}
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

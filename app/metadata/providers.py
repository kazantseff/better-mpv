from __future__ import annotations

import os
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from network_io import read_json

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
            return read_json(response)
    except urllib.error.HTTPError as exc:
        raise ProviderError(f"HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"network error: {type(exc).__name__}") from exc
    except (ValueError, RecursionError) as exc:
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
    except (OSError, ValueError):
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


from typing import Protocol


class TokenSource(Protocol):
    def _token(self) -> str: ...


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
            "ok": False,
            "label": label,
            "status": status,
            "http_status": code,
            "latency_ms": latency,
            "detail": f"HTTP {code}",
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


def probe_providers(service: TokenSource | None) -> dict[str, Any]:
    """Проверяет TMDB, TheIntroDB и AniSkip. Возвращает только статусы, без секретов."""

    def probe_tmdb() -> dict[str, Any]:
        token = service._token() if service is not None else read_token_file("")
        if not token:
            return {
                "ok": False,
                "label": "Нет токена",
                "status": "no_token",
                "http_status": None,
                "latency_ms": 0,
                "detail": "Файл intro_skip/.env не содержит TMDB_BEARER_TOKEN",
            }
        params = urllib.parse.urlencode({"language": "ru-RU"})
        result = _probe_http(f"{TMDB_BASE}/configuration?{params}", {"Authorization": "Bearer " + token})
        if result["status"] == "http_404":
            # Другой безопасный эндпоинт, если /configuration недоступен.
            result = _probe_http(f"{TMDB_BASE}/tv/1399?{params}", {"Authorization": "Bearer " + token})
        return result

    def probe_theintrodb() -> dict[str, Any]:
        params = urllib.parse.urlencode(
            {
                "tmdb_id": 1399,
                "season": 2,
                "episode": 6,
                "duration_ms": 3239456,
            }
        )
        return _probe_http(f"https://api.theintrodb.org/v4/media?{params}")

    def probe_aniskip() -> dict[str, Any]:
        params = urllib.parse.urlencode(
            [
                ("types[]", "op"),
                ("types[]", "ed"),
                ("types[]", "recap"),
                ("episodeLength", 1447),
            ]
        )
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
                    "ok": False,
                    "label": "Нет соединения",
                    "status": "network",
                    "http_status": None,
                    "latency_ms": 0,
                    "detail": type(exc).__name__,
                }
    return {"checked_at": int(time.time()), "providers": providers}

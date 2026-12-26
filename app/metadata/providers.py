from __future__ import annotations

import os
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Protocol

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
    """Read a named .env value without logging file contents."""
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
    """Read the TMDB access token for provider requests only."""
    return read_env_value(path, "TMDB_BEARER_TOKEN") or (os.environ.get("TMDB_BEARER_TOKEN") or "").strip()


def read_omdb_key(path: str) -> str:
    """Read the OMDb key from the environment or the configured file."""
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
            limit = 12 * 1024 * 1024
            data = bytearray()
            while chunk := response.read(65536):
                if len(data) + len(chunk) > limit:
                    return False
                data.extend(chunk)
        if not data:
            return False
        destination.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(data)
        os.replace(tmp, destination)
        return True
    except (OSError, ValueError):
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


class TokenSource(Protocol):
    def _token(self) -> str: ...


def _probe_result(label: str, status: str, detail: str, code: int | None = None, latency: int = 0):
    return {
        "ok": status == "ok",
        "label": label,
        "status": status,
        "http_status": code,
        "latency_ms": latency,
        "detail": detail,
    }


def _probe_http(url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    started = time.monotonic()
    request = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept": "application/json", **(headers or {})}
    )
    try:
        with urllib.request.urlopen(request, timeout=PROBE_TIMEOUT) as response:
            response.read(4096)
            code = response.status
        ok = 200 <= code < 300
        label, status = ("Доступен", "ok") if ok else ("Ошибка API", f"http_{code}")
    except urllib.error.HTTPError as exc:
        code = int(exc.code)
        exc.close()
        label, status = (
            ("Ошибка авторизации", "unauthorized") if code in (401, 403) else ("Ошибка API", f"http_{code}")
        )
    except OSError as exc:
        reason = getattr(exc, "reason", exc)
        latency = int((time.monotonic() - started) * 1000)
        if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
            return _probe_result("Таймаут", "timeout", "Сервер не ответил вовремя", latency=latency)
        return _probe_result("Нет соединения", "network", "Сетевая ошибка", latency=latency)
    return _probe_result(label, status, f"HTTP {code}", code, int((time.monotonic() - started) * 1000))


def probe_providers(service: TokenSource | None) -> dict[str, Any]:
    """Probe provider availability and expose only status information."""

    def probe_tmdb() -> dict[str, Any]:
        token = service._token() if service is not None else read_token_file("")
        if not token:
            return _probe_result(
                "Нет токена", "no_token", "Файл intro_skip/.env не содержит TMDB_BEARER_TOKEN"
            )
        params = urllib.parse.urlencode({"language": "ru-RU"})
        result = _probe_http(f"{TMDB_BASE}/configuration?{params}", {"Authorization": "Bearer " + token})
        if result["status"] == "http_404":
            # Try an alternate endpoint if configuration is unavailable.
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
            except (OSError, ValueError, RuntimeError, ProviderError) as exc:
                providers[name] = _probe_result("Нет соединения", "network", type(exc).__name__)
    return {"checked_at": int(time.time()), "providers": providers}

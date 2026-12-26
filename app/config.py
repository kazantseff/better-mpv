"""Read mpv script options and persist library folders in resume_last.conf."""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from i18n import tr

APP_NAME = "BetterMPV"
APP_VERSION = "1.0.0"

RESUME_DEFAULTS = {
    "autoload": "yes",
    "autoload_delay_ms": "800",
    "save_interval_ms": "2000",
    "end_threshold_seconds": "5",
    "auto_next": "yes",
    "menu_key": "F8",
    "state_file": "",
    "legacy_state_file": "",
    "history_file": "",
    "library_roots": "",
    "max_entries": "300",
    "menu_limit": "12",
}

INTRO_DEFAULTS = {
    "enabled": "yes",
    "python_exe": "python",
    "helper_path": "~~/intro_skip/intro_skip_helper.py",
    "mappings_file": "~~/intro_skip/mappings.json",
    "cache_file": "~~state/intro_skip_cache.json",
    "token_file": "~~/intro_skip/.env",
    "skip_categories": "opening,recap,ending",
    "mode": "auto",
    "countdown_ms": "2000",
    "show_osd": "yes",
    "osd_duration_ms": "1500",
}

COMFORT_DEFAULTS = {
    "night_mode_key": "F6",
    "night_filter_label": "night_mode",
    "night_filter": "lavfi=[dynaudnorm=f=500:g=15:p=0.9:m=20]",
    "sleep_key": "F7",
    "sleep_presets": "15,30,45,60,90",
    "sleep_fade_seconds": "10",
    "sleep_action": "pause",
    "pause_on_minimize": "no",
    "show_osd": "yes",
    "osd_duration_ms": "2500",
}

CENSOR_DEFAULTS = {
    "toggle_key": "b",
    "hold_key": "h",
    "fallback_hold_ms": "2000",
    "show_osd": "yes",
    "osd_duration_ms": "1500",
    "sigma_ratio": "0.05",
    "sigma_min": "8",
    "sigma_max": "120",
    "cover_before_blur": "yes",
    "cover_delay_ms": "50",
    "cover_timeout_ms": "2500",
}

WATCH_TIME_DEFAULTS = {
    "enabled": "yes",
    "flush_interval": "5",
    "ledger_file": "",
}


def default_config_dir() -> Path:
    env = (os.environ.get("MPV_HOME") or "").strip()
    if env:
        return Path(os.path.expandvars(env)).expanduser()
    appdata = (os.environ.get("APPDATA") or "").strip()
    if appdata:
        return Path(appdata) / "mpv"
    return Path.home() / ".config" / "mpv"


def default_state_dir() -> Path:
    local = (os.environ.get("LOCALAPPDATA") or "").strip()
    if local:
        return Path(local) / "mpv"
    xdg = (os.environ.get("XDG_STATE_HOME") or "").strip()
    if xdg:
        return Path(xdg) / "mpv"
    return Path.home() / ".local" / "state" / "mpv"


def parse_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value if value is not None else "").strip().lower()
    if text in ("yes", "true", "1", "on"):
        return True
    if text in ("no", "false", "0", "off", ""):
        return False
    return default


def parse_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(str(value).strip())
        return number if math.isfinite(number) else default
    except (TypeError, ValueError, OverflowError):
        return default


def parse_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError, OverflowError):
        return default


_KINDS_COMMENT = "# better-mpv:library_kinds="


def read_script_conf(config_dir: Path, script_name: str) -> dict[str, str]:
    """Parse key=value options with hash and semicolon comments."""
    path = Path(config_dir) / "script-opts" / f"{script_name}.conf"
    try:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    return _parse_conf(raw)


def _parse_conf(raw: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped.startswith(_KINDS_COMMENT):
            values[_KINDS_COMMENT] = stripped[len(_KINDS_COMMENT) :]
            continue
        if not stripped or stripped.startswith("#") or stripped.startswith(";"):
            continue
        if "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        if key:
            values[key] = value.strip()
    return values


def with_defaults(defaults: dict[str, str], values: dict[str, str]) -> dict[str, str]:
    merged = dict(defaults)
    merged.update(values)
    return merged


def expand_mpv_path(value: str, config_dir: Path, state_dir: Path) -> str:
    text = str(value or "").strip().strip('"').strip("'")
    if not text:
        return ""
    config_str = str(Path(config_dir))
    state_str = str(Path(state_dir))

    if text == "~~state" or text.startswith("~~state/") or text.startswith("~~state\\"):
        rest = text[len("~~state") :].lstrip("/\\")
        text = os.path.join(state_str, rest.replace("/", os.sep)) if rest else state_str
    elif text == "~~" or text.startswith("~~/") or text.startswith("~~\\"):
        rest = text[2:].lstrip("/\\")
        text = os.path.join(config_str, rest.replace("/", os.sep)) if rest else config_str
    else:
        text = os.path.expandvars(text)
        text = os.path.expanduser(text)
    return os.path.normpath(text)


def parse_roots(value: str, config_dir: Path, state_dir: Path) -> list[str]:
    roots: list[str] = []
    seen: set[str] = set()
    for item in re.split(r"[,;]", str(value or "")):
        item = item.strip().strip('"').strip("'")
        if not item:
            continue
        path = expand_mpv_path(item, config_dir, state_dir)
        if not path:
            continue
        key = os.path.normcase(os.path.normpath(path))
        if key in seen:
            continue
        seen.add(key)
        roots.append(os.path.normpath(path))
    return roots


def _folder_options(settings: dict[str, Any], folders: list[dict[str, str]]) -> tuple[str, dict[str, str]]:
    config_dir = Path(settings["config_dir"])
    state_dir = Path(settings["state_dir"])
    # Preserve the original ~~ notation and environment variables.
    existing: dict[str, str] = {}
    for item in re.split(r"[,;]", settings["resume"]["library_roots"]):
        for root in parse_roots(item, config_dir, state_dir):
            existing.setdefault(root, item.strip())
    kinds = {}
    items = []
    seen = set()
    for folder in folders:
        root = str(folder.get("path") or "")
        kind = folder.get("kind")
        if kind not in ("series", "anime", "movie") or not root:
            raise ValueError(tr("Выберите папку и раздел библиотеки."))
        if any(character in root for character in ",;\r\n\0"):
            raise ValueError(tr("В пути к папке нельзя использовать запятую или точку с запятой."))
        root = os.path.normpath(root)
        if root not in existing and not Path(root).is_absolute():
            raise ValueError(tr("Выберите полный путь к папке."))
        key = os.path.normcase(root)
        if key in seen:
            raise ValueError(tr("Эта папка уже есть в списке."))
        seen.add(key)
        kinds[root] = kind
        items.append(existing.get(root, Path(root).as_posix()))
    value = ",".join(items)
    if parse_roots(value, config_dir, state_dir) != list(kinds):
        raise ValueError(tr("Не удалось сохранить путь без изменений. Выберите другую папку."))
    return value, kinds


def save_library_folders(settings: dict[str, Any], folders: list[dict[str, str]]) -> None:
    """Save paths and categories together. mpv ignores the category comment."""
    value, kinds = _folder_options(settings, folders)
    path = Path(settings["config_dir"]) / "script-opts" / "resume_last.conf"
    try:
        original = path.read_bytes()
    except FileNotFoundError:
        original = b""
    raw = original.decode("utf-8-sig")
    current = with_defaults(RESUME_DEFAULTS, _parse_conf(raw))
    if any(current.get(key) != settings["resume"].get(key) for key in ("library_roots", _KINDS_COMMENT)):
        raise ValueError(tr("Папки изменены вне приложения. Перезапустите центр управления."))

    metadata = json.dumps(kinds, ensure_ascii=False, separators=(",", ":"))
    newline = "\r\n" if "\r\n" in raw else "\n"
    lines = [line for line in raw.splitlines(keepends=True) if not line.strip().startswith(_KINDS_COMMENT)]
    block = [f"library_roots={value}{newline}", f"{_KINDS_COMMENT}{metadata}{newline}"]
    for i in reversed(range(len(lines))):
        key, sep, _ = lines[i].partition("=")
        if sep and key.strip() == "library_roots":
            lines[i : i + 1] = block
            break
    else:
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines.append(newline)
        lines.extend(block)
    encoding = "utf-8-sig" if original.startswith(b"\xef\xbb\xbf") else "utf-8"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write("".join(lines).encode(encoding))
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    settings["resume"].update({"library_roots": value, _KINDS_COMMENT: metadata})
    settings["library_roots"] = list(kinds)
    settings["library_kinds"] = kinds


def _resolve_option(value: str, default_path: Path, config_dir: Path, state_dir: Path) -> str:
    text = str(value or "").strip()
    if not text:
        return os.path.normpath(str(default_path))
    return expand_mpv_path(text, config_dir, state_dir)


def load_settings(config_dir: str | os.PathLike, state_dir: str | os.PathLike) -> dict[str, Any]:
    config_path = Path(config_dir).expanduser().resolve()
    state_path = Path(state_dir).expanduser().resolve()

    resume = with_defaults(RESUME_DEFAULTS, read_script_conf(config_path, "resume_last"))
    intro = with_defaults(INTRO_DEFAULTS, read_script_conf(config_path, "intro_skip"))
    comfort = with_defaults(COMFORT_DEFAULTS, read_script_conf(config_path, "comfort"))
    censor = with_defaults(CENSOR_DEFAULTS, read_script_conf(config_path, "censor_blur"))
    watch_time = with_defaults(WATCH_TIME_DEFAULTS, read_script_conf(config_path, "watch_time"))
    open_gui = with_defaults(
        {"enabled": "yes", "key": "F9", "python_exe": "pythonw", "server_script": "~~/gui/server.py"},
        read_script_conf(config_path, "open_gui"),
    )

    resume_state_raw = str(resume.get("state_file") or "").strip()
    state_file = _resolve_option(
        resume_state_raw, state_path / "watch_progress.json", config_path, state_path
    )

    legacy_raw = str(resume.get("legacy_state_file") or "").strip()
    if legacy_raw:
        legacy_state_file: str | None = expand_mpv_path(legacy_raw, config_path, state_path)
    elif not resume_state_raw:
        legacy_state_file = os.path.normpath(str(state_path / "last_watched.json"))
    else:
        legacy_state_file = None

    history_file = _resolve_option(
        resume.get("history_file") or "", state_path / "watch_history.jsonl", config_path, state_path
    )

    intro_cache_file = _resolve_option(
        intro.get("cache_file") or "", state_path / "intro_skip_cache.json", config_path, state_path
    )
    intro_mappings_file = _resolve_option(
        intro.get("mappings_file") or "",
        config_path / "intro_skip" / "mappings.json",
        config_path,
        state_path,
    )
    intro_token_file = _resolve_option(
        intro.get("token_file") or "", config_path / "intro_skip" / ".env", config_path, state_path
    )
    intro_helper_file = _resolve_option(
        intro.get("helper_path") or "",
        config_path / "intro_skip" / "intro_skip_helper.py",
        config_path,
        state_path,
    )

    roots = parse_roots(resume.get("library_roots") or "", config_path, state_path)
    try:
        kinds = json.loads(resume.get(_KINDS_COMMENT, "{}"))
    except ValueError:
        kinds = {}

    return {
        "config_dir": str(config_path),
        "state_dir": str(state_path),
        "control_dir": str(state_path / "control_center"),
        "cache_dir": str(state_path / "control_center" / "cache"),
        "resume": resume,
        "intro": intro,
        "comfort": comfort,
        "censor": censor,
        "open_gui": open_gui,
        "library_roots": roots,
        "library_kinds": {
            folder_path: kinds[folder_path]
            for folder_path in roots
            if isinstance(kinds, dict) and kinds.get(folder_path) in ("series", "anime", "movie")
        },
        "resume_state_file": state_file,
        "resume_legacy_state_file": legacy_state_file,
        "resume_history_file": history_file,
        "watch_time": watch_time,
        "watch_time_file": _resolve_option(
            watch_time.get("ledger_file") or "", state_path / "watch_time.jsonl", config_path, state_path
        ),
        "intro_cache_file": intro_cache_file,
        "intro_mappings_file": intro_mappings_file,
        "intro_token_file": intro_token_file,
        "intro_helper_file": intro_helper_file,
        "end_threshold_seconds": max(0.0, parse_float(resume.get("end_threshold_seconds"), 5.0)),
        "max_entries": max(10, parse_int(resume.get("max_entries"), 300)),
    }

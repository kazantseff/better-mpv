"""Interface strings. Only application-owned text is looked up in this catalog."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile

_LANGUAGE = "ru"


KIND_LABELS = {
    "opening": "Опенинг",
    "recap": "Рекап",
    "ending": "Титры",
    "preview": "Превью",
}


def read_preference(control_dir) -> str:
    # Standalone mpv and the desktop app share this per-profile preference.
    try:
        if (Path(control_dir) / "language.txt").read_bytes().strip() == b"en":
            return "en"
    except OSError:
        pass
    return "ru"


def save_preference(control_dir, code: str) -> None:
    if code not in ("en", "ru"):
        raise ValueError(code)
    directory = Path(control_dir)
    directory.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=directory, delete=False) as handle:
        temp = Path(handle.name)
        handle.write(code.encode("ascii"))
    try:
        temp.replace(directory / "language.txt")
    finally:
        temp.unlink(missing_ok=True)


def set_language(code: str) -> None:
    # The desktop process hosts one profile and one shared UI language.
    global _LANGUAGE
    _LANGUAGE = "en" if code == "en" else "ru"


def language() -> str:
    return _LANGUAGE


def tr(source: str) -> str:
    return ENGLISH.get(source, source) if _LANGUAGE == "en" else source


ENGLISH: dict[str, str] = json.loads(Path(__file__).with_name("en.json").read_text(encoding="utf-8"))

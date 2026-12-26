"""QML view exports and application-wide reports."""

from __future__ import annotations

import os
import time
from typing import Any

from config import APP_NAME, APP_VERSION, INTRO_DEFAULTS, parse_int
from i18n import tr
from library.models import CatalogSnapshot
from media import (
    read_intro_skip_cache,
)
from playback.state import PlayerState
from views.episodes import build_episode_view, quality_labels
from views.formatting import (
    fmt_bytes,
    fmt_human,
    fmt_time,
    hue_for,
    initials,
    kind_label,
    lang_label,
    local_file_url,
    plural,
    rel_time,
)
from views.player import build_player_view, with_position
from views.progress import build_progress_model
from views.shows import build_show_view

__all__ = [
    "fmt_time",
    "fmt_human",
    "fmt_bytes",
    "rel_time",
    "plural",
    "hue_for",
    "initials",
    "local_file_url",
    "kind_label",
    "lang_label",
    "build_progress_model",
    "build_episode_view",
    "quality_labels",
    "build_show_view",
    "with_position",
    "build_player_view",
    "build_intro_entries",
    "build_status_view",
    "build_providers",
    "storage_report",
]

PROVIDERS = [
    ("tmdb", "TMDB", "Постеры, описания, рейтинги"),
    ("theintrodb", "TheIntroDB", "Таймкоды опенингов и титров сериалов"),
    ("aniskip", "AniSkip", "Таймкоды опенингов и титров аниме"),
]


def build_providers(checks: dict[str, Any] | None) -> tuple[list[dict[str, Any]], str]:
    providers = (checks or {}).get("providers") if isinstance(checks, dict) else None
    result: list[dict[str, Any]] = []
    for key, name, purpose in PROVIDERS:
        purpose = tr(purpose)
        item = (providers or {}).get(key)
        if not isinstance(item, dict):
            result.append(
                {
                    "key": key,
                    "name": name,
                    "purpose": purpose,
                    "checked": False,
                    "ok": False,
                    "warn": False,
                    "dot": "",
                    "badge": "",
                    "badgeClass": "",
                    "label": tr("Не проверено"),
                    "detailText": purpose,
                    "latencyText": "",
                }
            )
            continue
        ok = bool(item.get("ok"))
        warn = item.get("status") == "no_token"
        detail = tr(str(item.get("detail") or ""))
        latency = int(item.get("latency_ms") or 0)
        result.append(
            {
                "key": key,
                "name": name,
                "purpose": purpose,
                "checked": True,
                "ok": ok,
                "warn": warn,
                "dot": "ok" if ok else ("warn" if warn else "bad"),
                "badgeClass": "ok" if ok else ("warn" if warn else "bad"),
                "label": tr(str(item.get("label") or ("Доступен" if ok else "Ошибка"))),
                "detailText": f"{purpose} · {detail}" if detail else purpose,
                "latencyText": tr("{} мс").format(latency) if latency > 0 else "",
            }
        )
    checked_text = tr("TMDB, TheIntroDB и AniSkip")
    if isinstance(checks, dict) and checks.get("checked_at"):
        checked_text = tr("Проверено {}").format(rel_time(checks.get("checked_at")))
    return result, checked_text


def build_intro_entries(cache: dict[str, Any]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for item in cache.get("entries") or []:
        found = item["intervals_count"] > 0 and not item["empty"]
        intervals = []
        for interval in item.get("intervals") or []:
            kind = interval.get("kind") or ""
            intervals.append(
                {
                    "kind": kind,
                    "label": interval.get("label") or kind_label(kind),
                    "text": f"{interval.get('label') or kind_label(kind)} {fmt_time(interval.get('start'))}–{fmt_time(interval.get('end'))}",
                }
            )
        status_label = (
            tr("Найдено")
            if found
            else (tr("Нет данных") if item.get("status") == "not_found" else tr("Пусто"))
        )
        entries.append(
            {
                "key": item["key"],
                "source": item["source"],
                "sourceIsAniSkip": item["source"] == "AniSkip",
                "label": item["label"],
                "found": found,
                "statusLabel": status_label,
                "updatedText": rel_time(item.get("updated")),
                "intervals": intervals,
                "intervalsText": " · ".join(i["text"] for i in intervals),
                "intervalsCount": len(intervals),
            }
        )
    return entries


def build_status_view(
    *,
    settings: dict[str, Any],
    built: CatalogSnapshot,
    tmdb: Any,
    player_state: PlayerState,
    checks: dict[str, Any] | None,
    started_at: float,
    engine_label: str = "PySide6 6.12 · Qt Quick",
) -> dict[str, Any]:
    built_shows = built.get("shows") or []
    roots = []
    for root in built.get("roots") or []:
        roots.append(
            {
                "path": root.get("path") or "",
                "exists": bool(root.get("exists")),
                "kind": root.get("kind") or "series",
                "showCount": int(root.get("show_count") or 0),
                "episodeCount": int(root.get("episode_count") or 0),
            }
        )
    progress = built.get("progress") or {}
    progress_parts = [tr("источник: {}").format(progress.get("source") or "—")]
    if progress.get("relocated_count"):
        progress_parts.append(tr("перенесено: {}").format(int(progress["relocated_count"])))
    if progress.get("unresolved"):
        progress_parts.append(tr("не найдено: {}").format(int(progress["unresolved"])))

    meta_info = tmdb.cache_info()
    meta_pending = sum(1 for show in built_shows if tmdb.needs_refresh(show))
    intro_cfg = settings.get("intro") or {}
    intro_cache = read_intro_skip_cache(settings.get("intro_cache_file") or "")
    intro_entries = build_intro_entries(intro_cache)
    countdown_ms = parse_int(intro_cfg.get("countdown_ms"), int(INTRO_DEFAULTS["countdown_ms"]))
    countdown_s = max(0, countdown_ms) / 1000.0
    mode = str(intro_cfg.get("mode") or "auto")
    mode_label = (
        tr("auto · отсчёт {:g} с").format(countdown_s) if mode != "prompt" else tr("prompt · только Enter")
    )
    categories = [
        category.strip()
        for category in str(intro_cfg.get("skip_categories") or "").replace(";", ",").split(",")
        if category.strip()
    ]
    enabled = str(intro_cfg.get("enabled") or "yes").strip().lower() in ("yes", "true", "1", "on")

    providers, checks_text = build_providers(checks)

    running = bool(player_state.get("running"))
    idle = bool(player_state.get("idle"))
    player_label = (
        tr("не запущен") if not running else (tr("запущен · idle") if idle else tr("воспроизводит"))
    )
    if running and not idle and player_state.get("paused"):
        player_label = tr("на паузе")
    player_ok = running

    uptime = max(0.0, time.time() - started_at)
    series_count = sum(1 for show in built_shows if show.get("kind") == "series")
    movies = sum(1 for show in built_shows if show.get("kind") == "movie")
    anime_count = sum(1 for show in built_shows if show.get("kind") == "anime")
    show_count = len(built_shows)
    episode_count = sum(show["available_count"] for show in built_shows if show.get("kind") != "movie")

    return {
        "app": {
            "name": APP_NAME,
            "version": APP_VERSION,
            "engine": engine_label,
            "pid": os.getpid(),
            "uptimeText": fmt_human(uptime),
            "configDir": settings.get("config_dir") or "",
            "stateDir": settings.get("state_dir") or "",
        },
        "library": {
            "roots": roots,
            "showCount": show_count,
            "showCountText": tr("Фильмов: {} · Серий: {}").format(movies, episode_count)
            if movies
            else f"{show_count} {plural(show_count, tr('сериал'), tr('сериала'), tr('сериалов'))} · {episode_count} {plural(episode_count, tr('серия'), tr('серии'), tr('серий'))}",
            "episodeCount": episode_count,
            "seriesCount": series_count,
            "movieCount": movies,
            "animeCount": anime_count,
            "countsText": tr("Сериалы: {} · Аниме: {}").format(series_count, anime_count),
            "progressText": tr("Прогресс: ") + " · ".join(progress_parts),
            "scannedText": tr("Скан: {}").format(rel_time(built.get("scanned_at"))),
        },
        "meta": {
            "metadataEntries": meta_info["metadata_entries"],
            "metadataText": tr("{} {} в кэше").format(
                meta_info["metadata_entries"],
                plural(meta_info["metadata_entries"], tr("запись"), tr("записи"), tr("записей")),
            ),
            "imageFiles": meta_info["image_files"],
            "imageBytes": meta_info["image_bytes"],
            "imagesText": f"{meta_info['image_files']} {plural(meta_info['image_files'], tr('файл'), tr('файла'), tr('файлов'))} · {fmt_bytes(meta_info['image_bytes'])}",
            "tokenPresent": bool(tmdb._token()),
            "pending": meta_pending,
            "pendingText": f"{meta_pending}" + (tr(" · загружаю…") if tmdb.is_fetching() else ""),
            "cacheDir": str(tmdb.cache_dir),
        },
        "intro_skip": {
            "enabled": enabled,
            "enabledLabel": tr("включён") if enabled else tr("выключен"),
            "modeLabel": mode_label,
            "categoriesText": ", ".join(categories) or "—",
            "exists": bool(intro_cache.get("exists")),
            "size": int(intro_cache.get("size") or 0),
            "sizeText": fmt_bytes(intro_cache.get("size") or 0)
            if intro_cache.get("exists")
            else tr("файла ещё нет"),
            "cacheFile": intro_cache.get("path") or "",
            "entries": intro_entries,
            "entriesCount": len(intro_entries),
            "entriesText": f"{len(intro_entries)} {plural(len(intro_entries), tr('запись'), tr('записи'), tr('записей'))}",
            "empty": not intro_entries,
        },
        "player": {
            "running": running,
            "idle": idle,
            "ok": player_ok,
            "label": player_label,
        },
        "providers": providers,
        "checksCheckedText": checks_text,
        "providersAllOk": all(provider["ok"] for provider in providers),
        "note": tr(
            "Папки библиотеки сохраняются в script-opts\\resume_last.conf. Токен TMDB хранится в intro_skip\\.env и в интерфейс не передаётся."
        ),
    }


def storage_report(shows, views):
    """Logical video bytes, excluding duplicate paths and non-media cache files."""
    groups = {"movie": tr("Фильмы"), "series": tr("Сериалы"), "anime": tr("Аниме")}
    totals = dict.fromkeys(groups, 0)
    quality: dict[str, int] = {}
    seen, rows = set(), []
    unavailable = 0
    for key, show in shows.items():
        if show.get("missing") or show.get("fileless"):
            continue
        by_season: dict[int, int] = {}
        size = count = 0
        for episode in show["episodes"]:
            if episode.get("missing"):
                continue
            path = episode["path"].replace(chr(92), "/").casefold()
            if path in seen:
                continue
            seen.add(path)
            count += 1
            if episode.get("bytes") is None:
                unavailable += 1
                continue
            amount = episode["bytes"]
            size += amount
            season_number = episode["season"]
            by_season[season_number] = by_season.get(season_number, 0) + amount
            labels = quality_labels(episode["filename"]) or quality_labels(show["folder"])
            label = next(iter(labels)) if len(labels) == 1 else tr("Без метки")
            quality[label] = quality.get(label, 0) + amount
        if not count:
            continue
        totals[show["kind"]] += size
        view = views.get(key, {})
        seasons = [
            f"{season['label']}   {fmt_bytes(by_season[season['season']])}"
            for season in show["seasons"]
            if season["season"] in by_season and show["kind"] != "movie"
        ]
        rows.append(
            dict(
                key=key,
                title=view.get("displayTitle", show["folder"]),
                size=size,
                kind=show["kind"],
                label=groups[show["kind"]],
                poster=view.get("posterUrl", ""),
                amount=fmt_bytes(size),
                count=count,
                seasons=seasons,
            )
        )
    rows.sort(key=lambda row: (-row["size"], row["title"].casefold()))
    total = sum(totals.values())
    for row in rows:
        row["fraction"] = row.pop("size") / max(1, total)

    def segments(values):
        return [
            dict(
                label=groups.get(group_key, group_key),
                amount=fmt_bytes(byte_count),
                fraction=byte_count / max(1, total),
            )
            for group_key, byte_count in values.items()
        ]

    return dict(
        total=fmt_bytes(total),
        files=len(seen),
        unavailable=unavailable,
        groups=segments(totals),
        qualities=segments(dict(sorted(quality.items(), key=lambda quality_total: -quality_total[1]))),
        rows=rows,
    )

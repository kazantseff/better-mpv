from __future__ import annotations

from typing import Any

from i18n import tr
from library.models import Episode, LibraryShow
from views.formatting import (
    fmt_human,
    fmt_time,
)
from views.models import ProgressView


def _episode_by_path(show: LibraryShow, path: Any) -> Episode | None:
    if not path:
        return None
    for ep in show.get("episodes") or []:
        if ep.get("path") == path:
            return ep
    return None


def _continue_action(model: ProgressView) -> None:
    label = model["activeLabel"]
    position, duration = model["position"], model["duration"]
    remaining = model["remaining"]
    percent = model["percentInt"]
    caption = tr("{} из {}").format(fmt_time(position), fmt_time(duration))
    status = (
        tr("Осталось {} · {} из {}").format(fmt_human(remaining), fmt_time(position), fmt_time(duration))
        if remaining
        else caption
    )
    card = f"{label} · {percent}%" if position > 0 else tr("{} · не начато").format(label)
    if duration <= 0:
        caption = fmt_time(position)
        status = tr("Продолжить с {}").format(caption)
        card = f"{label} · {caption}"
    model.update(
        {
            "primaryKind": "continue",
            "shortPrimary": tr("Продолжить"),
            "primaryLabel": tr("Продолжить · {}").format(label),
            "percentBar": percent,
            "caption": caption,
            "remainingSeconds": remaining,
            "statusLine": status,
            "cardStatus": card,
            "showNext": bool(model["nextPath"]),
            "restartLabel": tr("Начать сначала"),
            "restartPath": model["activePath"],
        }
    )


def _next_action(model: ProgressView, following: Episode | None, missing: bool) -> None:
    label, target = model["activeLabel"], model["nextLabel"]
    summary = tr("{} досмотрена · далее {}").format(label, target)
    model.update(
        {
            "primaryKind": "next",
            "shortPrimary": tr("Следующая серия"),
            "primaryLabel": tr("Следующая серия · {}").format(target),
            "primaryPath": model["resumePath"] or (following["path"] if following else model["activePath"]),
            "percentBar": 100,
            "barGreen": True,
            "caption": summary,
            "statusLine": summary,
            "cardStatus": summary,
        }
    )
    if not missing:
        model.update(
            {"restartLabel": tr("Пересмотреть {}").format(label), "restartPath": model["activePath"]}
        )
    progress = following.get("progress") if following else None
    if not following or not progress or progress.get("finished"):
        return
    position = float(progress.get("position") or 0)
    if position <= 0:
        return
    duration = float(progress.get("duration") or 0)
    remaining = max(0.0, duration - position)
    percent = min(99, round(max(0.0, min(1.0, float(progress.get("percent") or 0))) * 100))
    model.update(
        {
            "primaryLabel": tr("Продолжить · {}").format(target),
            "primaryPath": following["path"],
            "percentBar": percent,
            "barGreen": False,
            "caption": tr("{} из {}").format(fmt_time(position), fmt_time(duration)),
            "remainingSeconds": remaining,
            "statusLine": tr("{} досмотрена · осталось {}").format(label, fmt_human(remaining)),
        }
    )


def _apply_action(model: ProgressView, show: LibraryShow, missing: bool) -> None:
    kind = model["resumeKind"]
    label = model["activeLabel"]
    if kind == "continue":
        _continue_action(model)
    elif kind == "next":
        _next_action(model, _episode_by_path(show, model["nextPath"]), missing)
    elif kind == "restart":
        status = tr("{} досмотрена · финал").format(label)
        model.update(
            {
                "primaryKind": "restart",
                "shortPrimary": tr("Сначала"),
                "primaryLabel": tr("Смотреть сначала · {}").format(label),
                "percentBar": 100,
                "barGreen": True,
                "caption": tr("{} досмотрена · это последняя серия").format(label),
                "statusLine": status,
                "cardStatus": status,
            }
        )
    elif missing and _episode_by_path(show, model["nextPath"]):
        target = model["nextLabel"]
        status = tr("{} · не начато").format(target)
        model.update(
            {"primaryLabel": tr("Смотреть · {}").format(target), "statusLine": status, "cardStatus": status}
        )
    if model["finished"] and kind not in ("next", "restart"):
        model.update({"barGreen": True, "percentBar": 100})
    if model["remainingSeconds"] > 0:
        model["remainingLabel"] = tr("осталось {}").format(fmt_human(model["remainingSeconds"]))
    elif kind == "continue" and model["duration"] <= 0:
        model["remainingLabel"] = tr("Длительность неизвестна")
    else:
        model["remainingLabel"] = f"{model['percentBar']}%"


def build_progress_model(show: LibraryShow) -> ProgressView | None:
    progress = show.get("progress")
    if not progress:
        return None

    active_label = progress["active_label"]
    active_path = progress["active_path"]
    active_season = progress.get("active_season") or 0
    next_path = progress.get("next_path")
    next_label = progress.get("next_label")
    resume_kind = progress["resume_kind"]
    resume_path = progress["resume_path"]
    resume_position = float(progress.get("resume_position") or 0)
    position = float(progress.get("position") or 0)
    duration = float(progress.get("duration") or 0)
    percent = max(0.0, min(1.0, float(progress.get("percent") or 0)))
    percent_int = int(round(percent * 100))
    remaining = max(0.0, float(progress.get("remaining") or 0))
    finished = bool(progress.get("finished"))
    finished_count = int(progress.get("finished_count") or 0)
    if not finished:
        percent_int = min(percent_int, 99)

    model: ProgressView = {
        "activePath": active_path,
        "activeLabel": active_label,
        "activeSeason": active_season,
        "position": position,
        "duration": duration,
        "percent": percent,
        "percentInt": percent_int,
        "finished": finished,
        "finishedCount": finished_count,
        "remaining": remaining,
        "remainingLabel": "",
        "remainingSeconds": 0.0,
        "resumeKind": resume_kind,
        "resumePath": resume_path,
        "resumePosition": resume_position,
        "nextPath": next_path or "",
        "nextLabel": next_label or "",
        "primaryKind": "start",
        "primaryLabel": tr("Смотреть · {}").format(active_label),
        "primaryPath": resume_path or active_path or "",
        "shortPrimary": tr("Смотреть"),
        "statusLine": tr("Не начато · {}").format(active_label),
        "cardStatus": tr("{} · не начато").format(active_label),
        "caption": tr("Серия ещё не начата"),
        "percentBar": 0,
        "barGreen": False,
        "showNext": False,
        "restartLabel": "",
        "restartPath": "",
        "positionText": fmt_time(position),
        "durationText": fmt_time(duration),
    }
    _apply_action(model, show, bool(progress.get("active_missing")))
    return model

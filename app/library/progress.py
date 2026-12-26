"""Shared resume and completed-watch rules for scans, live samples and mpv events."""

from collections.abc import Mapping
from typing import Any, NamedTuple

from config import parse_float

from .models import Episode, LibraryShow, PlaybackProgress, ProgressSummary, ScannedShow, Season
from .scanner import normalize_key


class ResumeTarget(NamedTuple):
    path: str
    position: float
    kind: str


def end_threshold(settings: Mapping[str, Any]) -> float:
    return max(0.0, parse_float(settings.get("end_threshold_seconds"), 5.0))


def reached_end(position: float, duration: float, threshold: float) -> bool:
    return duration > 0 and position >= duration - threshold


def completed_watch(position: float, duration: float, threshold: float) -> bool:
    # A generous resume cutoff must not turn a partial play into a full watch.
    return reached_end(position, duration, min(threshold, 5.0, duration * 0.05))


def resume_finished(position: float, duration: float, threshold: float, marked: bool | None) -> bool:
    """A manual mark or the configured cutoff suppresses resume, independently of watch counts."""
    return bool(marked) or reached_end(position, duration, threshold)


def resume_position(episode: Mapping[str, Any] | None, threshold: float) -> float:
    progress = episode.get("progress") if episode else None
    if not progress:
        return 0.0
    position = float(progress.get("position") or 0)
    duration = float(progress.get("duration") or 0)
    return (
        0.0
        if resume_finished(position, duration, threshold, progress.get("finished"))
        else max(0.0, position)
    )


def _episode_progress(entry: PlaybackProgress | None, threshold: float) -> PlaybackProgress | None:
    if entry is None:
        return None
    position, duration = entry["position"], entry["duration"]
    percent = min(1.0, max(0.0, position / duration)) if duration > 0 else 0.0
    return PlaybackProgress(
        position=position,
        duration=duration,
        updated=entry["updated"],
        finished=resume_finished(position, duration, threshold, entry["finished"]),
        percent=round(percent, 4),
    )


def apply_episode_progress(
    raw: ScannedShow,
    progress: dict[str, PlaybackProgress],
    threshold: float,
    spoilers: bool,
    watch_counts: dict[str, int],
) -> list[Episode]:
    episodes = []
    for index, source in enumerate(raw["episodes"], 1):
        episode = source.copy()
        if spoilers and raw["kind"] != "movie" and not episode["episode"] and not episode["season"]:
            episode["label"] = f"#{index}"
        path = normalize_key(episode["path"])
        episode["watch_count"] = watch_counts.get(path, 0)
        episode["progress"] = _episode_progress(progress.get(path), threshold)
        episodes.append(episode)
    return episodes


def _is_finished(episode: Episode) -> bool:
    progress = episode.get("progress")
    return bool(progress and progress["finished"])


def select_active_episode(episodes: list[Episode]) -> Episode | None:
    # Prefer resumable files, then use the most recent mark as a reference.
    def priority(episode: Episode) -> tuple[bool, bool, float, str]:
        progress = episode["progress"]
        assert progress is not None
        return (
            not episode.get("missing", False),
            not progress["finished"],
            progress["updated"],
            episode["path"],
        )

    return max((episode for episode in episodes if episode.get("progress")), key=priority, default=None)


def find_next_episode(episodes: list[Episode], active: Episode) -> Episode | None:
    index = episodes.index(active)
    if _is_finished(active) or active.get("missing"):
        # Bulk marks can leave holes before or after the last finished item.
        for offset in range(1, len(episodes)):
            candidate = episodes[(index + offset) % len(episodes)]
            if not candidate.get("missing") and not _is_finished(candidate):
                return candidate
        return None
    return next(
        (
            episodes[offset]
            for offset in range(index + 1, len(episodes))
            if not episodes[offset].get("missing")
        ),
        None,
    )


def calculate_resume_target(active: Episode, following: Episode | None, threshold: float) -> ResumeTarget:
    if not _is_finished(active):
        if active.get("missing") and following:
            return ResumeTarget(following["path"], 0.0, "start")
        position = resume_position(active, threshold)
        return ResumeTarget(active["path"], position, "continue" if position > 0 else "start")
    if following:
        return ResumeTarget(following["path"], resume_position(following, threshold), "next")
    return ResumeTarget(active["path"], 0.0, "restart")


def build_progress_summary(
    active: Episode, following: Episode | None, target: ResumeTarget, completed_episode_count: int
) -> ProgressSummary:
    active_progress = active["progress"]
    assert active_progress is not None
    remaining = 0.0
    if not active_progress["finished"] and active_progress["duration"] > 0:
        remaining = max(0.0, active_progress["duration"] - active_progress["position"])

    return {
        "active_path": active["path"],
        "active_missing": active.get("missing", False),
        "active_episode_id": active["id"],
        "active_label": active["label"],
        "active_season": active["season"],
        "position": active_progress["position"],
        "duration": active_progress["duration"],
        "percent": active_progress["percent"],
        "finished": active_progress["finished"],
        "updated": active_progress["updated"],
        "next_path": following["path"] if following else None,
        "next_label": following["label"] if following else None,
        "resume_path": target.path,
        "resume_position": target.position,
        "resume_kind": target.kind,
        "remaining": remaining,
        "finished_count": completed_episode_count,
    }


def summarize_seasons(source: list[Season], with_progress: list[Episode]) -> list[Season]:
    seasons = {season["season"]: season.copy() for season in source}
    for episode in with_progress:
        season = seasons[episode["season"]]
        mark = episode["progress"]
        assert mark is not None
        if mark["finished"]:
            season["completed_episode_count"] += 1
        elif mark["position"] > 0:
            season["started_count"] += 1
    return [seasons[number] for number in sorted(seasons)]


def apply_progress(
    raw: ScannedShow,
    progress: dict[str, PlaybackProgress],
    threshold: float,
    spoilers: bool,
    watch_counts: dict[str, int],
) -> LibraryShow:
    episodes = apply_episode_progress(raw, progress, threshold, spoilers, watch_counts)
    with_progress = [episode for episode in episodes if episode.get("progress")]
    playable = [episode for episode in episodes if not episode.get("missing")]
    seasons = summarize_seasons(raw["seasons"], with_progress)
    completed_episode_count = sum(season["completed_episode_count"] for season in seasons)
    started_count = sum(season["started_count"] for season in seasons)
    active = select_active_episode(with_progress)
    progress_summary = None
    if active:
        following = find_next_episode(episodes, active)
        target = calculate_resume_target(active, following, threshold)
        progress_summary = build_progress_summary(active, following, target, completed_episode_count)
    updated = max((mark["updated"] for item in with_progress if (mark := item.get("progress"))), default=0.0)
    return {
        "id": raw["id"],
        "folder": raw["folder"],
        "added": raw.get("added", 0),
        "show_dir": raw["show_dir"],
        "root": raw["root"],
        "kind": raw["kind"],
        "missing": raw.get("missing", False),
        "episode_count": raw["episode_count"],
        "available_count": len(playable),
        "can_continue": bool(with_progress and any(not _is_finished(item) for item in playable)),
        "seasons": seasons,
        "episodes": episodes,
        "completed_episode_count": completed_episode_count,
        "watch_count": min((episode["watch_count"] for episode in episodes), default=0),
        "started_count": started_count,
        "progress": progress_summary,
        "updated": updated,
        "has_progress": progress_summary is not None,
    }

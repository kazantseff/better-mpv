"""Plan the next episode and handle the countdown."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from config import parse_bool
from desktop.events import WindowEvents
from desktop.state import CatalogState, PlaybackSession
from journal import Journal
from media import normalize_key
from personal import Preferences
from playback.dispatch import CommandDispatcher
from tmdb import MetadataService


@dataclass(eq=False, kw_only=True)
class AutoplayController:
    events: WindowEvents
    catalog: CatalogState
    commands: CommandDispatcher
    journal: Journal
    logger: logging.Logger
    preferences: Preferences
    session: PlaybackSession
    settings: dict[str, Any]
    tmdb: MetadataService

    def __post_init__(self) -> None:
        self.plan: dict[str, Any] | None = None
        self.active_countdown: dict[str, Any] = {}

    @property
    def autoplay(self):
        return self.journal.options.get("autoplay", parse_bool(self.settings["resume"]["auto_next"]))

    def set_autoplay(self, enabled):
        if self.preferences.save("autoplay", enabled):
            if not enabled and self.active_countdown:
                self.countdown_action(False)
            self.update()

    @property
    def countdown(self):
        return self.active_countdown

    def countdown_action(self, play):
        if self.active_countdown:
            self.commands.send("night-play" if play else "night-cancel")

    def update(self):
        raw = self.session.raw
        night = raw.get("night") or {}
        countdown = night if isinstance(night, dict) and night.get("seconds") else {}
        if countdown != self.active_countdown:
            self.active_countdown = countdown
            self.events.countdown_changed.emit()
        if self.session.busy:
            self.plan = None
            return
        if not isinstance(raw.get("night"), dict) or raw.get("idle") or not raw.get("connected"):
            self.plan = None
            return
        path = raw["path"]
        episode_match = self.catalog.playable.get(normalize_key(path))
        target = (
            episode_match and episode_match["next"] if self.autoplay and not raw.get("sleep_active") else None
        )
        if target and episode_match:
            here = episode_match["episode"]
            if (
                here["season"] == target["season"]
                and here["episode"]
                and target["episode"]
                and target["episode"] != here["episode"] + 1
            ):
                target = None
        dest = target["path"] if target else ""
        label = target["label"] if target else ""
        progress = target.get("progress") if target else None
        if target and (not self.preferences.features.get("spoilers") or (progress and progress["finished"])):
            title = ""
            tmdb = self.tmdb
            if tmdb is not None and episode_match is not None:
                try:
                    title = str(
                        tmdb.episode_title(episode_match["show"], target.get("season"), target.get("episode"))
                        or ""
                    )
                except (KeyError, AttributeError, TypeError, ValueError):
                    self.logger.exception("Invalid episode title in cache")
                    title = ""
            if title and title != label:
                label = f"{label} · {title}" if label else title
        plan = dict(
            current=path,
            path=dest,
            label=label,
            position=self.preferences.resume_start(self.catalog.resume_target(dest)[0]) if dest else 0,
        )
        if plan != self.plan:
            self.plan = plan
            self.commands.send("night_plan", plan)

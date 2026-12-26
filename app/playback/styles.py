"""Apply subtitle and audio preferences for the current file."""

from __future__ import annotations

from dataclasses import dataclass

from desktop.state import PlaybackSession
from journal import Journal
from personal import Preferences
from playback.dispatch import CommandDispatcher
from player import SUB_DEFAULTS


@dataclass(eq=False, kw_only=True)
class PlaybackStyles:
    commands: CommandDispatcher
    journal: Journal
    preferences: Preferences
    session: PlaybackSession

    def apply_style(self):
        if self.session.raw.get("path") and not self.session.busy:
            self.commands.send(
                "sub_style", {"style": self.subtitle_style if self.preferences.features["custom"] else {}}
            )

    def sync_levels(self, raw):
        if self.session.busy or not raw.get("connected") or raw.get("idle"):
            self.session.level_path = ""
            return
        desired = self.preferences.features["levels"] and not raw.get("af_night")
        if desired and not any(track["type"] == "audio" for track in raw.get("tracks", [])):
            return
        signature = (raw["path"], desired, raw.get("pid"))
        if signature != self.session.level_path:
            self.session.level_path = signature
            if desired != bool(raw.get("levels")):
                self.commands.send("levels", {"enabled": desired})

    @property
    def subtitle_style(self):
        return self.journal.options.get("sub_style") or SUB_DEFAULTS

    def subtitle_delay(self, delay):
        if -30 <= delay <= 30:
            self.commands.send("sub_delay", {"delay": round(delay, 2)})

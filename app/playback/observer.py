"""Observe player transitions and restore track choices."""

from __future__ import annotations

import logging
import sqlite3
import time
from dataclasses import dataclass
from typing import Any

from desktop.events import WindowEvents
from desktop.state import CatalogState, PlaybackSession, ScanState
from history.controller import HistoryController
from journal import Journal
from media import normalize_key
from personal import Preferences
from playback.autoplay import AutoplayController
from playback.dispatch import CommandDispatcher
from playback.styles import PlaybackStyles
from playback.track_matching import match_track, preference


@dataclass(eq=False, kw_only=True)
class PlaybackObserver:
    autoplay_actions: AutoplayController
    catalog: CatalogState
    commands: CommandDispatcher
    events: WindowEvents
    history_actions: HistoryController
    journal: Journal
    logger: logging.Logger
    preferences: Preferences
    scan_state: ScanState
    session: PlaybackSession
    styles: PlaybackStyles

    def __post_init__(self) -> None:
        self.ledger_poll = 0.0
        self.previous_tracks: dict[str, Any] = {}
        self.restoring: dict[str, Any] = {}

    def observe(self):
        raw = self.session.raw
        self.autoplay_actions.update()
        path = normalize_key(raw.get("path")) if raw.get("connected") and not raw.get("idle") else ""
        self.styles.sync_levels(raw)
        if not self.session.busy and path != self.session.style_path:
            self.session.style_path = path
            if path and self.preferences.features["custom"]:
                self.commands.send("sub_style", {"style": self.styles.subtitle_style})
        episode_match = self.catalog.playable.get(path)
        key = episode_match["show"]["id"] if episode_match else ""
        title = self.catalog.cards[key]["displayTitle"] if key in self.catalog.cards else ""
        try:
            if raw.get("watch_time"):
                # When watch_time.lua tracks playback, live polling only
                # closes an earlier session from a player without the script.
                if self.journal.finish_session():
                    self.events.activity_changed.emit()
            elif (
                self.preferences.features["record"] or self.preferences.features["progress"]
            ) and self.journal.sample(raw, episode_match, title):
                self.events.activity_changed.emit()
                self.scan_state.schedule(120)
        except sqlite3.Error:
            self.logger.exception("Cannot save session")
        now = time.monotonic()
        if self.catalog.snapshot is not None and now - self.ledger_poll >= 1.0:
            self.ledger_poll = now
            self.history_actions.ingest()
        if not episode_match or self.session.busy or not self.preferences.features["tracks"]:
            self.session.track_path = ""
            return
        if not raw.get("tracks"):
            return
        name = "tracks/" + key
        saved = self.journal.options.get(name, {})
        current = {kind: preference(raw, kind) for kind in ("audio", "sub")}
        current["visibility"] = raw["sub_visibility"]
        if path != self.session.track_path:
            self.session.track_path = path
            self.previous_tracks = current
            self.restoring.clear()
            for kind in ("audio", "sub"):
                if kind in saved:
                    choice = match_track(raw["tracks"], kind, saved[kind])
                    if choice is not None and choice != (current[kind] or {}).get("id"):
                        self.restoring[kind] = choice
                        self.commands.send("audio" if kind == "audio" else "subtitle", {"id": choice})
            if "visibility" in saved and saved["visibility"] != current["visibility"]:
                self.commands.send("visibility", {"visible": saved["visibility"]})
        else:
            changes = {
                track_kind: selected_track
                for track_kind, selected_track in current.items()
                if selected_track is not None and selected_track != self.previous_tracks[track_kind]
            }
            for kind in ("audio", "sub"):
                if kind in changes and self.restoring.pop(kind, None) == changes[kind]["id"]:
                    del changes[kind]
            if changes:
                self.preferences.save(name, {**saved, **changes})
            self.previous_tracks = current

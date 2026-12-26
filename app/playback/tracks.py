"""Match and apply audio and subtitle preferences for the current file."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from desktop.events import WindowEvents
from desktop.state import CatalogState, PlaybackSession
from i18n import tr
from media import normalize_key
from personal import Preferences
from playback.dispatch import CommandDispatcher
from playback.state import PlayerState
from player import SUB_DEFAULTS


@dataclass(eq=False, kw_only=True)
class TrackPreferences:
    catalog: CatalogState
    events: WindowEvents
    preferences: Preferences
    session: PlaybackSession

    commands: CommandDispatcher

    def __post_init__(self) -> None:
        self.previous_tracks: dict[str, Any] = {}
        self.restoring: dict[str, Any] = {}

    def observe(self, raw: PlayerState, path: str, key: str | None) -> None:
        if key is None or self.session.busy or not self.preferences.features["tracks"]:
            self.session.track_path = ""
            return
        if not raw.get("tracks"):
            return
        name = "tracks/" + key
        saved = self.preferences.options.get(name, {})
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

    def remember_selected(self, kind, value):
        # A click on a track already active in mpv produces no state change.
        raw = self.session.raw
        episode_match = self.catalog.playable.get(normalize_key(raw.get("path")))
        saved_track = preference(raw, kind)
        if (
            self.preferences.features["tracks"]
            and episode_match
            and saved_track
            and str(saved_track["id"]) == str(value)
        ):
            name = "tracks/" + episode_match["show"]["id"]
            self.preferences.save(name, {**self.preferences.options.get(name, {}), kind: saved_track})

    def forget_tracks(self, key):
        if key and self.preferences.save("tracks/" + key, {}):
            self.events.toast.emit(tr("Выбор дорожек сброшен для следующих серий"), "success")


def track_key(track):
    return [
        str(track.get(field_name) or "").strip().casefold() for field_name in ("lang", "title", "codec")
    ] + [
        bool(track.get("forced")),
        bool(track.get("external")),
    ]


def preference(raw, kind):
    selected = raw.get("aid" if kind == "audio" else "sid")
    if kind == "sub" and selected in ("no", False, None):
        return {"id": "no"}
    for track in raw.get("tracks", []):
        if track["type"] == kind and track["id"] == selected:
            return {"id": selected, "key": track_key(track)}


def match_track(tracks, kind, saved_track):
    if saved_track.get("id") == "no":
        return "no"
    key = saved_track["key"]
    candidates = [track for track in tracks if track["type"] == kind]
    exact = [track for track in candidates if track_key(track) == key]
    if exact:
        return next((track["id"] for track in exact if track["id"] == saved_track["id"]), exact[0]["id"])
    # Avoid silently switching dubs when more than one has the same language.
    for field in (1, 0):
        hits = [
            track
            for track in candidates
            if key[field] and track_key(track)[field] == key[field] and track_key(track)[3] == key[3]
        ]
        if len(hits) == 1:
            return hits[0]["id"]


@dataclass(eq=False, kw_only=True)
class PlaybackStyles:
    commands: CommandDispatcher
    preferences: Preferences
    session: PlaybackSession

    def observe(self, raw: PlayerState, path: str) -> None:
        self.sync_levels(raw)
        if not self.session.busy and path != self.session.style_path:
            self.session.style_path = path
            if path and self.preferences.features["custom"]:
                self.commands.send("sub_style", {"style": self.subtitle_style})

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
        return self.preferences.options.get("sub_style") or SUB_DEFAULTS

    def subtitle_delay(self, delay):
        if -30 <= delay <= 30:
            self.commands.send("sub_delay", {"delay": round(delay, 2)})

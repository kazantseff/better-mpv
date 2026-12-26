"""Store and clear per-show audio and subtitle choices."""

from __future__ import annotations

from dataclasses import dataclass

from desktop.events import WindowEvents
from desktop.state import CatalogState, PlaybackSession
from i18n import tr
from journal import Journal
from media import normalize_key
from personal import Preferences
from playback.track_matching import preference


@dataclass(eq=False, kw_only=True)
class TrackPreferences:
    catalog: CatalogState
    events: WindowEvents
    journal: Journal
    preferences: Preferences
    session: PlaybackSession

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
            self.preferences.save(name, {**self.journal.options.get(name, {}), kind: saved_track})

    def forget_tracks(self, key):
        if key and self.preferences.save("tracks/" + key, {}):
            self.events.toast.emit(tr("Выбор дорожек сброшен для следующих серий"), "success")

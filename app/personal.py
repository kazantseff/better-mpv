"""Qt bindings for the local journal, library facets and episode transitions."""
import i18n
from i18n import tr
import re
import shutil
import sqlite3
import subprocess
import threading
import time

from PySide6.QtCore import QObject, Property, Signal, Slot

from config import parse_bool
from player import SUB_DEFAULTS
from journal import Journal, match_track, preference
from media import normalize_key


class PersonalBridge(QObject):
    _qualityResult = Signal(object)
    themeChanged = Signal()
    languageChanged = Signal()
    optionsChanged = Signal()
    filtersChanged = Signal()
    probeChanged = Signal()
    filterSelectionChanged = Signal()
    activityChanged = Signal()
    countdownChanged = Signal()

    def _init_personal(self):
        self.journal = Journal(self.settings["control_dir"], self.settings.get("watch_time_file"))
        self.library.journal = self.journal
        self.settings["language"] = i18n.read_preference(self.settings["control_dir"])
        i18n.set_language(self.languageId)
        self._ledger_poll = 0.0
        self._level_path = ""
        self._defaults = dict(series=True, anime=True, autoScan=True, tracks=True, record=True, progress=True, online=True,
                              probe=True, filters=True, collections=True, marks=True, movie=True,
                              recent=True, history=True, stats=True, storage=True, resume=True,
                              levels=False, custom=bool(self.journal.options.get("sub_style")),
                              intro=parse_bool(self.settings["intro"].get("enabled"), True),
                              blur=True, night=True, sleep=True, continuePage=True, shortcuts=True)
        self.settings["features"] = self._defaults | self.journal.options.get("features", {})
        self._filters = {}
        self._facets = {}
        self._style_path = ""
        self._track_path = ""
        self._previous_tracks = {}
        self._restoring = {}
        self._plan = None
        self._countdown = {}
        self._last_scan = time.monotonic()
        self._history_limit = 100
        self._probe = shutil.which("ffprobe")
        self._qualities = {}
        self._probing = False
        self._qualityResult.connect(self._receive_quality)

    def _save(self, name, value):
        try:
            self.journal.save(name, value)
        except sqlite3.Error as exc:
            self.toast.emit(tr('Не удалось сохранить изменения: {}').format(exc), "error")
            return False
        self.optionsChanged.emit()
        return True

    @Property(str, notify=languageChanged)
    def languageId(self):
        return self.settings["language"]

    @Property("QVariantMap", notify=languageChanged)
    def translations(self):
        return i18n.ENGLISH if self.languageId == "en" else {}

    @Slot(str)
    def setLanguage(self, code):
        if code not in ("ru", "en") or code == self.languageId:
            return
        try:
            i18n.save_preference(self.settings["control_dir"], code)
        except OSError as exc:
            self.toast.emit(tr("Не удалось сохранить изменения: {}").format(exc), "error")
            return
        statuses = ("Не начато", "В процессе", "Просмотрено")
        status = next((s for s in statuses if tr(s) == self._filters.get("status")), None)
        i18n.set_language(code)
        self.settings["language"] = code
        if status:
            self._filters["status"] = tr(status)
        # TMDB genre names are language-specific. A stale selection hides results.
        self._filters.pop("genre", None)
        self.filtersChanged.emit()
        self.filterSelectionChanged.emit()
        self.tmdb.set_language(code)
        self.languageChanged.emit()
        self._language_changed()

    @Property(str, notify=themeChanged)
    def themeId(self):
        return "dark" if self.journal.options.get("theme") == "dark" else "light"

    @Slot(str)
    def setTheme(self, theme_id):
        if theme_id in ("light", "dark") and theme_id != self.themeId:
            if self._save("theme", theme_id):
                self.themeChanged.emit()

    @Property("QVariantMap", notify=optionsChanged)
    def features(self):
        return self.settings["features"]

    @Slot(str, bool)
    def setFeature(self, key, enabled):
        if key not in self._defaults or self.features[key] == enabled:
            return
        values = {**self.features, key: enabled}
        try:
            if key in ("record", "progress"):
                self.journal.flush()
                self.journal.current = self.journal.last = None
            self.journal.save("features", values)
        except sqlite3.Error as exc:
            self.toast.emit(str(exc), "error")
            return
        self.settings["features"] = values
        self.optionsChanged.emit()
        if key == "filters" and not enabled:
            self.setFilter("", "")
        if key == "collections" and not enabled:
            self.setFilter("collection", "")
        if key == "tracks":
            self._track_path = ""
        if key == "online":
            self.tmdb.allow_downloads(enabled)
        if key in ("movie", "recent", "storage") or (key in ("autoScan", "online") and enabled):
            self._reload_library(force_scan=True)
        if key == "probe":
            self._qualities.clear()
            self._recompute_library_views()
        if key == "custom":
            self._apply_style()
        if key == "levels":
            self._level_path = ""
            self._sync_levels(self._player_raw)
        if key == "intro" and self._player_raw.get("running"):
            self.toast.emit(tr("Настройка вступит в силу после перезапуска mpv"), "info")

    def _resolve_watch_time(self, key, event):
        hit = self._episode_index.get(key)
        if not hit:
            return None
        show_id = hit["show"]["id"]
        return {
            "series": show_id,
            "title": self._by_id.get(show_id, {}).get("displayTitle", ""),
            "label": hit["episode"]["label"],
        }

    def _ingest_watch_time(self):
        if self._closing or self._built is None:
            return
        try:
            changed = self.journal.ingest_ledger(
                self._resolve_watch_time,
                record=bool(self.features.get("record", True)),
                progress=bool(self.features.get("progress", True)),
            )
        except Exception:  # noqa: BLE001
            self.logger.exception("watch time ledger import failed")
            return
        if changed:
            self.activityChanged.emit()
            self._schedule_library_reload(120)

    def _apply_style(self):
        if self._player_raw.get("path") and not self._player_busy:
            self._command("sub_style", {"style": self.subtitleStyle if self.features["custom"] else {}})

    def _sync_levels(self, raw):
        if self._player_busy or not raw.get("connected") or raw.get("idle"):
            self._level_path = ""
            return
        desired = self.features["levels"] and not raw.get("af_night")
        if desired and not any(t["type"] == "audio" for t in raw.get("tracks", [])):
            return
        signature = (raw["path"], desired, raw.get("pid"))
        if signature != self._level_path:
            self._level_path = signature
            if desired != bool(raw.get("levels")):
                self._command("levels", {"enabled": desired})

    @Property("QVariantMap", notify=optionsChanged)
    def subtitleStyle(self):
        return self.journal.options.get("sub_style") or SUB_DEFAULTS

    @Slot(bool)
    def normalizeAudio(self, enabled):
        if enabled == self.features["levels"]:
            self._level_path = ""
            self._sync_levels(self._player_raw)
        else:
            self.setFeature("levels", enabled)

    @Slot(float)
    def subtitleDelay(self, delay):
        if -30 <= delay <= 30:
            self._command("sub_delay", {"delay": round(delay, 2)})

    @Slot(str, int, str, int, int)
    def saveSubtitles(self, font, size, color, outline, position):
        style = {}
        if font:
            if not (10 <= size <= 100 and 0 <= outline <= 8 and 0 <= position <= 100 and
                    re.fullmatch("#[0-9a-fA-F]{6}", color)):
                return
            style = {"sub-font": font, "sub-font-size": size, "sub-color": color,
                     "sub-outline-size": outline, "sub-pos": position, "sub-ass-override": "force"}
        if self._save("sub_style", style):
            if self.features["custom"] == bool(style):
                self._apply_style()
            else:
                self.setFeature("custom", bool(style))

    @Property(int, notify=optionsChanged)
    def rewindSeconds(self):
        return self.journal.options.get("rewind", 7)

    @Slot(int)
    def setRewind(self, seconds):
        if seconds in (0, 5, 7, 10, 15):
            self._save("rewind", seconds)

    def resume_start(self, position):
        return max(0, position - self.rewindSeconds) if self.features["resume"] else 0

    @Property(bool, notify=optionsChanged)
    def autoplay(self):
        return self.journal.options.get("autoplay", parse_bool(self.settings["resume"]["auto_next"]))

    @Slot(bool)
    def setAutoplay(self, enabled):
        if self._save("autoplay", enabled):
            if not enabled and self._countdown:
                self.countdownAction(False)
            self._update_plan()

    @Property("QVariantMap", notify=countdownChanged)
    def countdown(self):
        return self._countdown

    @Slot(bool)
    def countdownAction(self, play):
        if self._countdown:
            self._command("night-play" if play else "night-cancel")

    def _update_plan(self):
        raw = self._player_raw
        if self._player_busy:
            self._plan = None
            return
        if not isinstance(raw.get("night"), dict) or raw.get("idle") or not raw.get("connected"):
            self._plan = None
            return
        path = raw["path"]
        hit = self._episode_index.get(normalize_key(path))
        target = hit and hit["next"] if self.autoplay and not raw.get("sleep_active") else None
        if target:
            here = hit["episode"]
            if (here["season"] == target["season"] and here["episode"] and target["episode"]
                    and target["episode"] != here["episode"] + 1):
                target = None
        target = target or {}
        dest = target.get("path", "")
        label = target.get("label", "")
        if target:
            title = ""
            tmdb = getattr(self, "tmdb", None)
            if tmdb is not None and hit is not None:
                try:
                    title = str(tmdb.episode_title(
                        hit["show"], target.get("season"), target.get("episode")) or "")
                except Exception:  # noqa: BLE001
                    title = ""
            if title and title != label:
                label = f"{label} · {title}" if label else title
        plan = dict(current=path, path=dest, label=label,
                    position=self.resume_start(self._resume_target(dest)[0]) if dest else 0)
        if plan != self._plan:
            self._plan = plan
            self._command("night_plan", plan)

    def _observe_playback(self):
        raw = self._player_raw
        night = raw.get("night") or {}
        countdown = night if isinstance(night, dict) and night.get("seconds") else {}
        if countdown != self._countdown:
            self._countdown = countdown
            self.countdownChanged.emit()
        self._update_plan()
        path = normalize_key(raw.get("path")) if raw.get("connected") and not raw.get("idle") else ""
        self._sync_levels(raw)
        if not self._player_busy and path != self._style_path:
            self._style_path = path
            if path and self.features["custom"]:
                self._command("sub_style", {"style": self.subtitleStyle})
        hit = self._episode_index.get(path)
        key = hit["show"]["id"] if hit else ""
        title = self._by_id.get(key, {}).get("displayTitle", "")
        try:
            if raw.get("watch_time"):
                # Время ведёт сам mpv (watch_time.lua); живой опрос лишь
                # закрывает старую сессию, оставшуюся от mpv без скрипта.
                if self.journal.current:
                    if self.journal.flush():
                        self.activityChanged.emit()
                    self.journal.current = self.journal.last = None
            elif (self.features["record"] or self.features["progress"]) and self.journal.sample(raw, hit, title):
                self.activityChanged.emit()
                self._schedule_library_reload(120)
        except sqlite3.Error:
            self.logger.exception("Cannot save session")
        now = time.monotonic()
        if self._built is not None and now - self._ledger_poll >= 1.0:
            self._ledger_poll = now
            self._ingest_watch_time()
        if not hit or self._player_busy or not self.features["tracks"]:
            self._track_path = ""
            return
        if not raw.get("tracks"):
            return
        name = "tracks/" + key
        saved = self.journal.options.get(name, {})
        current = {kind: preference(raw, kind) for kind in ("audio", "sub")}
        current["visibility"] = raw["sub_visibility"]
        if path != self._track_path:
            self._track_path = path
            self._previous_tracks = current
            self._restoring.clear()
            for kind in ("audio", "sub"):
                if kind in saved:
                    choice = match_track(raw["tracks"], kind, saved[kind])
                    if choice is not None and choice != (current[kind] or {}).get("id"):
                        self._restoring[kind] = choice
                        self._command("audio" if kind == "audio" else "subtitle", {"id": choice})
            if "visibility" in saved and saved["visibility"] != current["visibility"]:
                self._command("visibility", {"visible": saved["visibility"]})
        else:
            changes = {k: v for k, v in current.items() if v is not None and v != self._previous_tracks[k]}
            for kind in ("audio", "sub"):
                if kind in changes and self._restoring.pop(kind, None) == changes[kind]["id"]:
                    del changes[kind]
            if changes:
                self._save(name, {**saved, **changes})
            self._previous_tracks = current

    def _remember_selected(self, kind, value):
        # A click on a track already active in mpv produces no state change.
        raw = self._player_raw
        hit = self._episode_index.get(normalize_key(raw.get("path")))
        pref = preference(raw, kind)
        if self.features["tracks"] and hit and pref and str(pref["id"]) == str(value):
            name = "tracks/" + hit["show"]["id"]
            self._save(name, {**self.journal.options.get(name, {}), kind: pref})

    @Slot(str)
    def forgetTracks(self, key):
        if key and self._save("tracks/" + key, {}):
            self.toast.emit(tr("Выбор дорожек сброшен для следующих серий"), "success")

    @Property("QVariantMap", notify=activityChanged)
    def history(self):
        return self.journal.history(self._by_id, self._history_limit)

    @Slot()
    def moreHistory(self):
        self._history_limit += 100
        self.activityChanged.emit()

    @Property("QVariantMap", notify=activityChanged)
    def statistics(self):
        return self.journal.stats(self._by_id)

    @Slot(str, str, int, bool)
    def markProgress(self, key, path, season, watched):
        show = self._built_by_id.get(key)
        if not show:
            return
        episodes = [e for e in show["episodes"] if (not path or path == e["path"])
                    and (season < 0 or season == e["season"])]
        if not episodes:
            return
        try:
            self.journal.mark(episodes, watched)
        except sqlite3.Error as exc:
            self.toast.emit(str(exc), "error")
            return
        self._reload_library()
        self.toast.emit(tr("Отмечено как просмотренное") if watched else tr("Прогресс сброшен"), "success")

    @Property("QVariantMap", notify=optionsChanged)
    def collections(self):
        return self.journal.options.get("collections", {})

    @Slot(str, str, str, result=bool)
    def editCollection(self, operation, name, value):
        groups = dict(self.collections)
        value = value.strip()
        if operation in ("create", "rename"):
            if not value or len(value) > 60 or any(k.casefold() == value.casefold()
                                                   for k in groups if k != name):
                self.toast.emit(tr("Введите уникальное название коллекции"), "error")
                return False
            if operation == "rename" and name not in groups:
                return False
            groups[value] = groups.pop(name) if operation == "rename" else []
        elif operation == "delete" and name in groups:
            del groups[name]
        elif operation == "toggle" and name in groups and value in self._by_id:
            members = groups[name]
            groups[name] = [s for s in members if s != value] if value in members else members + [value]
        else:
            return False
        if not self._save("collections", groups):
            return False
        if name and self._filters.get("collection") == name and operation in ("rename", "delete"):
            self.setFilter("collection", value if operation == "rename" else "")
        else:
            self._recompute_library_views()
        return True

    @Property("QVariantMap", notify=filtersChanged)
    def filters(self):
        return self._filters

    @Property("QVariantMap", notify=filtersChanged)
    def facets(self):
        return self._facets

    @Slot(str, str)
    def setFilter(self, field, value):
        if not field:
            self._filters = {}
        elif value:
            self._filters[field] = value
        else:
            self._filters.pop(field, None)
        self.filtersChanged.emit()
        self.filterSelectionChanged.emit()
        self._recompute_library_views()
        self._update_header()

    @Property(bool, notify=probeChanged)
    def probing(self):
        return self._probing

    @Property(bool, notify=optionsChanged)
    def canProbe(self):
        return bool(self._probe and self.features["probe"])

    def _probe_missing(self, views):
        # Only sample one file per unlabelled show while a quality filter is in use.
        if (not self.canProbe or self._probing or not self._async_scans or "quality" not in self._filters
                or self._page not in ("series", "anime", "movie", "recent", "library")):
            return
        paths = [v["seasons"][0]["episodes"][0]["path"] for v in views if not v["qualities"] and not v.get("missing")
                 and v["seasons"] and v["seasons"][0]["episodes"]]
        batch = [p for p in paths if p not in self._qualities][:6]
        if batch:
            self._probing = True
            self.probeChanged.emit()
            threading.Thread(target=self._probe_worker, args=(batch,), daemon=True).start()

    def _probe_worker(self, batch):
        result = {}
        for path in batch:
            if self._closing or not self.features["probe"] or "quality" not in self._filters:
                break
            result[path] = ""
            try:
                output = subprocess.run(
                    [self._probe, "-v", "error", "-protocol_whitelist", "file", "-select_streams", "V:0",
                     "-show_entries", "stream=width,height", "-of", "csv=p=0", path],
                    timeout=4, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                width, height = map(int, output.stdout.strip().split(b","))
                lines = max(height, width * 9 / 16)
                result[path] = next((str(n) + "p" for n in (2160,1440,1080,720,576,480) if lines >= n*.96), "")
            except (OSError, ValueError, subprocess.TimeoutExpired):
                continue
        if not self._closing:
            self._qualityResult.emit(result)

    @Slot(object)
    def _receive_quality(self, result):
        self._probing = False
        if self._closing:
            return
        self._qualities.update(result)
        self.probeChanged.emit()
        self._recompute_library_views()
        self._update_header()

    def _filter_library(self, views):
        f = self._filters
        if not f:
            return views
        self._probe_missing(views)
        group = set(self.collections.get(f.get("collection"), []))
        def matches(v):
            status = tr("Просмотрено") if v["watchedCount"] == v["episodeCount"] else (
                tr("В процессе") if v["hasProgress"] else tr("Не начато"))
            qualities = v["qualities"]
            if "quality" in f and not qualities and v["seasons"] and v["seasons"][0]["episodes"]:
                qualities = [self._qualities.get(v["seasons"][0]["episodes"][0]["path"])]
            return (("collection" not in f or v["id"] in group)
                    and ("status" not in f or f["status"] == status)
                    and ("genre" not in f or f["genre"] in v["genres"])
                    and ("year" not in f or f["year"] == v["yearText"])
                    and ("quality" not in f or f["quality"] in qualities)
                    and ("rating" not in f or v["rating"] >= float(f["rating"].rstrip("+"))))
        return [v for v in views if matches(v)]

"""Qt-мост нативного центра управления: свойства, слоты и сигналы для QML.

Работает в UI-потоке Qt. Долгие операции (запуск/загрузка mpv, проверка API)
выполняются в фоновых потоках, результат возвращается через сигналы.
"""
from __future__ import annotations

from i18n import tr
from collections import deque
import logging
from pathlib import Path
import secrets
import sqlite3
import os
import re
import threading
import time
from typing import Any

from PySide6.QtCore import QEvent, QAbstractListModel, QModelIndex, Qt, QUrl
from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from library.progress import resume_position
import links
import storage_delete
import viewmodel as vm
from personal import PersonalBridge
from releases import ReleaseCalendar
from recommendations import Recommendations
from config import APP_VERSION, load_settings, save_library_folders
from media import (
    MediaLibrary, clear_intro_skip_cache, end_threshold, library_kind, normalize_key, scan_show,
)
from player import FILE_ACTIONS
from player import PlayerError, PlayerManager, default_state
from tmdb import MetadataService, ProviderError, probe_providers

LIST_PAGES = ("continue", "series", "anime", "movie", "library")
NAV_PAGES = LIST_PAGES + ("player", "status", "history", "stats", "storage", "settings", "backlog", "calendar")
VALID_PAGES = NAV_PAGES + ("show",)


def setup_logger(control_dir: str) -> logging.Logger:
    logger = logging.getLogger("better_mpv_native")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:  # noqa: BLE001
            pass
    try:
        os.makedirs(control_dir, exist_ok=True)
        log_path = os.path.join(control_dir, "native.log")
        try:
            if os.path.isfile(log_path) and os.path.getsize(log_path) > 1024 * 1024:
                backup = log_path + ".1"
                try:
                    os.remove(backup)
                except OSError:
                    pass
                os.replace(log_path, backup)
        except OSError:
            pass
        handler = logging.FileHandler(log_path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    except OSError:
        logger.addHandler(logging.NullHandler())
    return logger


class _LibraryRows(QAbstractListModel):
    """Стабильная модель позиций сетки. Qt запрашивает карточки по мере показа."""

    CardRole = int(Qt.ItemDataRole.UserRole) + 1

    def __init__(self, parent: QObject):
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = []

    def roleNames(self):
        return {self.CardRole: b"showCard"}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role == self.CardRole and index.isValid():
            return ControlBridge._card_at(self._rows, index.row())
        return None

    def update_rows(self, rows: list[dict[str, Any]]) -> None:
        before, after = len(self._rows), len(rows)
        changed = [i for i, (a, b) in enumerate(zip(self._rows, rows)) if a is not b]
        if after < before:
            self.beginRemoveRows(QModelIndex(), after, before - 1)
        elif after > before:
            self.beginInsertRows(QModelIndex(), before, after - 1)
        self._rows = rows
        if after < before:
            self.endRemoveRows()
        elif after > before:
            self.endInsertRows()
        if changed:
            self.dataChanged.emit(self.index(changed[0]), self.index(changed[-1]), [self.CardRole])


class ControlBridge(PersonalBridge):
    # --- сигналы свойств ---
    pageChanged = Signal()
    navSectionChanged = Signal()
    searchChanged = Signal()
    headerChanged = Signal()
    continueShowsChanged = Signal()
    libraryShowsChanged = Signal()
    storageChanged = Signal()
    countsChanged = Signal()
    selectedShowChanged = Signal()
    playerChanged = Signal()
    statusChanged = Signal()
    metaChanged = Signal()
    loadingChanged = Signal()
    libraryErrorChanged = Signal()
    busyChanged = Signal()

    # --- события для QML ---
    toast = Signal(str, str)
    checksFinished = Signal(object)
    playFinished = Signal(bool, str)
    quitFinished = Signal()
    _commandFinished = Signal(str, str)
    _scanFinished = Signal(object, object, str)
    _statusFinished = Signal(object)
    _cacheFinished = Signal(str, str, object)
    playerPanelChanged = Signal()
    slidersReset = Signal()
    rootsChanged = Signal()
    scanActiveChanged = Signal()
    titleSuggestions = Signal(int, "QVariantList", str)

    def __init__(
        self,
        config_dir: str | None = None,
        state_dir: str | None = None,
        mpv_exe: str | None = None,
        extra_args: list[str] | None = None,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
        external_pipe: str | None = None,
    ):
        super().__init__(parent)
        from config import default_config_dir, default_state_dir

        config_path = os.path.abspath(config_dir) if config_dir else str(default_config_dir())
        state_path = os.path.abspath(state_dir) if state_dir else str(default_state_dir())
        self.settings = load_settings(config_path, state_path)
        self.logger = logger or setup_logger(self.settings["control_dir"])
        self.library = MediaLibrary(self.settings)
        self._init_personal()
        self._revealed = set()
        self._holding = False
        self._space_down = False
        self._space_timer = QTimer(self)
        self._space_timer.setSingleShot(True)
        self._space_timer.timeout.connect(lambda: self.fastForward(True))
        self.tmdb = MetadataService(self.settings)
        self._calendar = ReleaseCalendar(self)
        self._suggestion_seq = 0
        self._suggestion_slots = threading.BoundedSemaphore(2)
        self._recommendations = Recommendations(self)
        self.player_manager = PlayerManager(
            self.settings, mpv_exe=mpv_exe, extra_args=[
                *(extra_args or []), "--script-opts=resume_last-auto_next=no",
                "--script=" + os.path.join(os.path.dirname(os.path.abspath(__file__)), "night_next.lua")
            ], logger=self.logger, external_pipe=external_pipe,
        )
        self.started_at = time.time()
        self.checks: dict[str, Any] | None = None

        # Навигация
        self._page = "continue" if self.features["continuePage"] else "library"
        self._nav_section = self._return_page = self._page
        self._search = ""
        self._selected_id = ""
        self._header_title = tr("Продолжить просмотр") if self._page == "continue" else tr("Вся библиотека")
        self._header_subtitle = tr("Загрузка библиотеки…")

        # Данные
        self._built: dict[str, Any] | None = None
        self._library_snapshot = self._storage_snapshot = self._index_revision = None
        self._built_by_id: dict[str, dict[str, Any]] = {}
        self._all_views: list[dict[str, Any]] = []
        self._by_id: dict[str, dict[str, Any]] = {}
        self._continue_views: list[dict[str, Any]] = []
        self._library_views: list[dict[str, Any]] = []
        self._library_rows = _LibraryRows(self)
        self._selected_view: dict[str, Any] = {}
        self._counts: dict[str, Any] = {"continue": 0, "series": 0, "anime": 0, "movie": 0, "all": 0, "missing": {}}
        self._retained_episodes: dict[str, tuple[str, str]] = {}
        self._episode_index: dict[str, dict[str, Any]] = {}
        self._player_raw: dict[str, Any] = default_state()
        self._player_view: dict[str, Any] = vm.build_player_view(self._player_raw, {}, self.tmdb)
        self._rating_player_key = ""
        self._status: dict[str, Any] = {}
        self._media_title_lock = threading.Lock()
        self._media_title_apply_lock = threading.Lock()
        self._media_title_seq = 0
        self._media_title_sent: tuple[str, str] | None = None
        self._media_title_pending: tuple[str, str] | None = None

        # Флаги
        self._loading = True
        self._library_error = ""
        self._refresh_busy = False
        self._rescan_busy = False
        self._checks_busy = False
        self._cache_busy = ""
        self._player_busy = False
        self._player_busy_text = ""
        self._meta_fetching = False

        # Служебное
        self._last_meta_gen = -1
        self._progress_mtime = ()
        self._started = False
        self._timer: QTimer | None = None
        self._reload_timer: QTimer | None = None
        self._reconnect_running = False
        self._last_reconnect_probe = 0.0

        self.checksFinished.connect(self._on_checks_finished)
        self.playFinished.connect(self._on_play_finished)
        self.quitFinished.connect(self._on_quit_finished)
        self._commandFinished.connect(self._on_command_finished)
        self._pending_commands: deque[tuple[str, dict[str, Any], str | None]] = deque()
        self._command_active = False
        self._quit_failed = False
        self._async_commands = False
        self._async_scans = False
        self._scan_active = False
        self._scan_pending: set[str] = set()
        self._scan_epoch = self.tmdb.cache_epoch
        self._scanFinished.connect(self._on_scan_finished)
        self._view_sources: dict[str, dict[str, Any]] = {}
        self._view_generation = -1
        self._views_pending = False
        self._published_revisions = self.tmdb.revisions()
        self._cacheFinished.connect(self._finish_cache_clear)
        self._panel_source = self._player_view
        self.playerChanged.connect(self._notify_panel)
        self._roots: list[dict[str, Any]] = []
        self._status_active = False
        self._status_pending = False
        self._statusFinished.connect(self._on_status_finished)
        self._closing = False
        self._deletion = None
        self.busyChanged.connect(self._discard_obsolete_commands)

    # ------------------------------------------------------------------
    # Инициализация
    # ------------------------------------------------------------------

    def initialize(self) -> None:
        if self._started:
            return
        self._started = True

        self._reload_timer = QTimer(self)
        self._reload_timer.setSingleShot(True)
        self._reload_timer.timeout.connect(self._scheduled_reload)

        self._reload_library(force_scan=True, initial=True)

        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

        threading.Thread(target=self._reconnect_worker, name="native-reconnect", daemon=True).start()
        self._sync_player()

    def _reconnect_worker(self) -> None:
        try:
            if self.player_manager.try_reconnect():
                self.logger.info("reconnected to existing mpv")
        except Exception:  # noqa: BLE001
            self.logger.exception("reconnect failed")

    @Slot()
    def clearMpvOsd(self) -> None:
        """Убрать в mpv возможное зависшее OSD-сообщение (в фоне)."""
        if self._closing:
            return
        threading.Thread(target=self._clear_osd_worker, name="native-clear-osd", daemon=True).start()

    def _clear_osd_worker(self) -> None:
        try:
            self.player_manager.clear_osd()
        except Exception:  # noqa: BLE001
            pass

    def _probe_external_mpv(self) -> None:
        # Если центр открыт без mpv, а mpv появился позже (например, F9 в уже
        # запущенном вручную mpv открыл общий IPC-канал), подключаемся к нему.
        if self._closing or self._reconnect_running:
            return
        if self._player_raw.get("running"):
            return
        now = time.monotonic()
        if now - self._last_reconnect_probe < 1.0:
            return
        self._last_reconnect_probe = now
        self._reconnect_running = True
        threading.Thread(target=self._probe_reconnect_once, name="native-reconnect-probe", daemon=True).start()

    def _probe_reconnect_once(self) -> None:
        try:
            if not self._closing and self.player_manager.try_reconnect():
                self.logger.info("reconnected to existing mpv")
        except Exception as exc:  # noqa: BLE001
            try:
                self.logger.debug("reconnect probe: %s", exc)
            except Exception:  # noqa: BLE001
                pass
        finally:
            self._reconnect_running = False

    # ------------------------------------------------------------------
    # Qt properties
    # ------------------------------------------------------------------

    def _get_page(self) -> str:
        return self._page

    page = Property(str, _get_page, notify=pageChanged)

    def _get_nav_section(self) -> str:
        return self._nav_section

    navSection = Property(str, _get_nav_section, notify=navSectionChanged)

    def _get_search(self) -> str:
        return self._search

    search = Property(str, _get_search, notify=searchChanged)

    def _get_header_title(self) -> str:
        return self._header_title

    headerTitle = Property(str, _get_header_title, notify=headerChanged)

    def _get_header_subtitle(self) -> str:
        return self._header_subtitle

    headerSubtitle = Property(str, _get_header_subtitle, notify=headerChanged)

    def _get_continue_shows(self) -> list[dict[str, Any]]:
        return self._continue_views

    continueShows = Property("QVariantList", _get_continue_shows, notify=continueShowsChanged)

    def _get_library_shows(self) -> list[dict[str, Any]]:
        return self._library_views

    libraryShows = Property("QVariantList", _get_library_shows, notify=libraryShowsChanged)

    # Проекции для видимых строк. Полные модели доступны через прежние свойства.
    @staticmethod
    def _card_at(views: list[dict[str, Any]], index: int) -> dict[str, Any]:
        if not 0 <= index < len(views):
            return {}
        card = views[index].copy()
        card.pop("seasons", None)
        return card

    @Property(QObject, constant=True)
    def recommendations(self):
        return self._recommendations

    @Property(QObject, constant=True)
    def libraryRows(self) -> QObject:
        return self._library_rows

    @Property(int, notify=libraryShowsChanged)
    def librarySize(self) -> int:
        return len(self._library_views)

    @Slot(int, result="QVariantMap")
    def libraryCard(self, index: int) -> dict[str, Any]:
        return self._card_at(self._library_views, index)

    @Property("QVariantMap", notify=continueShowsChanged)
    def latestCard(self) -> dict[str, Any]:
        return self._card_at(self._continue_views, 0)

    @Slot(int, result="QVariantMap")
    def continueCard(self, index: int) -> dict[str, Any]:
        return self._card_at(self._continue_views, index)

    @Property("QVariantMap", notify=selectedShowChanged)
    def selectedOverview(self) -> dict[str, Any]:
        show = self._selected_view.copy()
        if show:
            seasons = []
            for item in show["seasons"]:
                season = item.copy()
                season["rowCount"] = len(season.pop("episodes"))
                seasons.append(season)
            show["seasons"] = seasons
        return show

    @Slot(int, int, result="QVariantMap")
    def selectedEpisode(self, season_index: int, index: int) -> dict[str, Any]:
        seasons = self._selected_view.get("seasons") or []
        if not 0 <= season_index < len(seasons):
            return {}
        episodes = seasons[season_index]["episodes"]
        return self._episode_display(episodes[index]) if 0 <= index < len(episodes) else {}

    def _episode_display(self, episode):
        if not self.features["spoilers"] or episode.get("finished"):
            return episode
        if normalize_key(episode["path"]) in self._revealed:
            return dict(episode, revealed=True)
        return dict(episode, concealed=True, episodeTitle="", filename="", stillUrl="",
                    hasRating=False, ratingText="", ratingVotes=0, rating=0, ratingSource="")

    @Slot(str)
    def revealEpisode(self, path):
        key = normalize_key(path)
        self._revealed.symmetric_difference_update({key})
        self.selectedShowChanged.emit()
        self._refresh_player_view()

    @Slot(result="QVariantList")
    def playbackEpisodes(self):
        current = self._player_view.get("current") or {}
        show = self._by_id.get(current.get("showId"), {})
        return [self._episode_display(ep) for season in show.get("seasons", [])
                for ep in season["episodes"]]

    def _player_snapshot(self):
        view = vm.build_player_view(self._player_raw, self._episode_index, self.tmdb)
        cur = view.get("current")
        if not self.features["spoilers"] or not cur or not cur.get("inLibrary") or cur["kind"] == "movie":
            return view
        hit = self._episode_index[normalize_key(cur["path"])]

        def hidden(ep):
            return (ep and not (ep.get("progress") or {}).get("finished")
                    and normalize_key(ep["path"]) not in self._revealed)

        if hidden(hit["episode"]):
            cur.update(episodeTitle="", stillUrl="", filename="", subtitle=cur["label"],
                       hasRating=False, ratingText="", ratingVotes=0, rating=0, ratingSource="")
        if hidden(hit.get("next")):
            cur["next"].update(title="", filename="")
            view["nextLabel"] = cur["next"]["label"]
        return view

    @Property("QVariantMap", notify=playerChanged)
    def playbackSummary(self) -> dict[str, Any]:
        return {k: self._player_view.get(k) for k in ("running", "connected", "paused", "idle", "current")}

    @Property("QVariantMap", notify=storageChanged)
    def storage(self):
        return vm.storage_report(self._built_by_id, self._by_id)

    @Slot(result="QVariantList")
    def missingTitles(self):
        return [dict(id=v["id"], title=v["displayTitle"]) for v in self._all_views
                if v.get("missing") and self._page in ("library", v["kind"])]

    @Slot("QStringList", bool)
    def removeMissingTitles(self, ids, erase):
        keys = set(ids)
        if not keys:
            return
        try:
            # Only remove the exact cards shown in the confirmation. A file may
            # have returned since the last scan, even with auto-scan disabled.
            for key in keys:
                title = self._built_by_id.get(key)
                if not title or not title.get("missing"):
                    raise ValueError(tr("Список файлов изменился. Проверьте его снова."))
                path = title["show_dir"]
                # Series directories can still contain subtitles after deletion.
                restored = (os.path.exists(path) if title["kind"] == "movie" else
                            scan_show(path, sizes=False, dates=False,
                                      root_keys={normalize_key(r) for r in self.settings["library_roots"]}))
                if restored:
                    raise ValueError(tr("Список файлов изменился. Проверьте его снова."))
            self.journal.remove_titles(keys, erase)
        except (ValueError, sqlite3.Error) as exc:
            self.toast.emit(str(exc), "error")
        else:
            self.optionsChanged.emit()
            self.activityChanged.emit()
        self._reload_library(force_scan=True)

    def _deletion_snapshot(self, key):
        show = self._built_by_id.get(key)
        if (self._page != "storage" or not show or show.get("missing") or show.get("fileless")
                or self._player_busy or self._rescan_busy):
            raise ValueError(tr("Обновите библиотеку и повторите попытку"))
        if not self.features.get("storage"):
            raise ValueError(tr("Хранилище отключено"))
        roots = tuple(Path(root) for root in self.settings["library_roots"])
        state = self.player_manager.state()
        active = state.get("path") if state.get("running") and not state.get("idle") else None
        return roots, storage_delete.snapshot(show, roots, active)

    @Slot(str, result="QVariantMap")
    def prepareDeletion(self, key):
        self._deletion = None
        try:
            roots, files = self._deletion_snapshot(key)
        except (OSError, RuntimeError, ValueError) as exc:
            self.toast.emit(str(exc), "error")
            return {}
        token = secrets.token_hex(16)
        self._deletion = token, key, roots, files
        return dict(token=token, title=self._by_id[key]["displayTitle"], kind=self._by_id[key]["kind"],
                    files=[str(file.path) for file in files],
                    amount=vm.fmt_bytes(sum(file.size for file in files)))

    @Slot()
    def cancelDeletion(self):
        self._deletion = None

    @Slot(str)
    def confirmDeletion(self, token):
        pending, self._deletion = self._deletion, None
        if not pending or pending[0] != token:
            return
        _, key, roots, files = pending
        deleted = 0
        try:
            # Recheck the entire selection before deleting even the first file.
            if self._deletion_snapshot(key) != (roots, files):
                raise ValueError(tr("Список файлов изменился. Проверьте его снова."))
            show = self._built_by_id[key]
            self.journal.retain_title(show)
            for file in files:
                if storage_delete.inspect_video(file.path, roots) != file:
                    raise ValueError(tr("Файл изменился. Проверьте список снова."))
                file.path.unlink()
                deleted += 1
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
            message = tr('Удалено файлов: {} из {}. {}').format(deleted, len(files), exc)
            kind = "error"
        else:
            message, kind = tr('Удалено видеофайлов: {}').format(deleted), "success"
        if self._async_scans:
            self._request_scan("deletion")
        else:
            self._reload_library(force_scan=True)
        self.toast.emit(message, kind)

    @Property("QVariantList", notify=rootsChanged)
    def libraryRoots(self) -> list[dict[str, Any]]:
        return self._roots

    @Property(bool, notify=scanActiveChanged)
    def scanActive(self) -> bool:
        return self._scan_active

    @Slot(result="QVariantList")
    def configuredFolders(self) -> list[dict[str, Any]]:
        # Настройки доступны даже до первого успешного сканирования.
        scanned = {row["path"]: row for row in self._roots}
        return [
            {"path": path, "kind": library_kind(path, self.settings["library_kinds"]),
             "missing": scanned.get(path, {}).get("exists") is False}
            for path in self.settings["library_roots"]
        ]

    @Slot(str, result=QUrl)
    def folderUrl(self, path: str) -> QUrl:
        return QUrl.fromLocalFile(path)

    @Slot(QUrl, result="QVariantMap")
    def selectedFolder(self, url: QUrl) -> dict[str, Any]:
        if not url.isLocalFile() or not url.toLocalFile():
            return {}
        path = os.path.normpath(url.toLocalFile())
        return {"path": path, "kind": library_kind(path, self.settings["library_kinds"]), "missing": False}

    @Slot("QVariantList", result=str)
    def saveLibraryFolders(self, folders: list[dict[str, str]]) -> str:
        if self._scan_active:
            return tr("Дождитесь завершения сканирования.")
        try:
            save_library_folders(self.settings, folders)
        except UnicodeError:
            return tr("Не удалось прочитать или записать resume_last.conf в кодировке UTF-8.")
        except ValueError as exc:
            return str(exc)
        except OSError as exc:
            return tr('Не удалось сохранить resume_last.conf. {}').format(exc.strerror or exc)
        self.rescan()
        return ""

    @Property("QVariantMap", notify=playerChanged)
    def playerTime(self) -> dict[str, Any]:
        return {key: self._player_view[key] for key in ("position", "positionText", "duration", "remainingText")}

    @Property("QVariantMap", notify=playerPanelChanged)
    def playerPanel(self) -> dict[str, Any]:
        return {key: value for key, value in self._player_view.items()
                if key not in ("tracks", "position", "positionText", "remainingText")}

    @Property("QVariantMap", notify=playerPanelChanged)
    def playerIndicator(self) -> dict[str, Any]:
        return self.playbackSummary

    def _notify_panel(self) -> None:
        # Изменение времени не перестраивает обложку, меню и дорожки.
        if self._panel_source is not self._player_view:
            self._panel_source = self._player_view
            self.playerPanelChanged.emit()

    @Property("QVariantMap", notify=statusChanged)
    def statusOverview(self) -> dict[str, Any]:
        result = self._status.copy()
        if result.get("intro_skip"):
            intro = result["intro_skip"].copy()
            intro["entriesCount"] = len(intro.pop("entries"))
            result["intro_skip"] = intro
        return result

    @Slot(int, result="QVariantMap")
    def introEntry(self, index: int) -> dict[str, Any]:
        entries = self._status.get("intro_skip", {}).get("entries", [])
        return entries[index] if 0 <= index < len(entries) else {}

    def _get_counts(self) -> dict[str, Any]:
        return self._counts

    counts = Property("QVariantMap", _get_counts, notify=countsChanged)

    def _get_selected_show(self) -> dict[str, Any]:
        return self._selected_view

    selectedShow = Property("QVariantMap", _get_selected_show, notify=selectedShowChanged)

    def _get_player(self) -> dict[str, Any]:
        return self._player_view

    player = Property("QVariantMap", _get_player, notify=playerChanged)

    def _get_status(self) -> dict[str, Any]:
        return self._status

    status = Property("QVariantMap", _get_status, notify=statusChanged)

    def _get_meta_fetching(self) -> bool:
        return self._meta_fetching

    metaFetching = Property(bool, _get_meta_fetching, notify=metaChanged)

    def _get_loading(self) -> bool:
        return self._loading

    loading = Property(bool, _get_loading, notify=loadingChanged)

    def _get_library_error(self) -> str:
        return self._library_error

    libraryError = Property(str, _get_library_error, notify=libraryErrorChanged)

    def _get_refresh_busy(self) -> bool:
        return self._refresh_busy

    refreshBusy = Property(bool, _get_refresh_busy, notify=busyChanged)

    def _get_rescan_busy(self) -> bool:
        return self._rescan_busy

    rescanBusy = Property(bool, _get_rescan_busy, notify=busyChanged)

    def _get_checks_busy(self) -> bool:
        return self._checks_busy

    checksBusy = Property(bool, _get_checks_busy, notify=busyChanged)

    def _get_cache_busy(self) -> str:
        return self._cache_busy

    cacheBusy = Property(str, _get_cache_busy, notify=busyChanged)

    def _get_player_busy(self) -> bool:
        return self._player_busy

    playerBusy = Property(bool, _get_player_busy, notify=busyChanged)

    def _get_busy_text(self) -> str:
        return self._player_busy_text

    busyText = Property(str, _get_busy_text, notify=busyChanged)

    def _get_version(self) -> str:
        return APP_VERSION

    version = Property(str, _get_version, constant=True)

    def _emit_busy(self) -> None:
        self.busyChanged.emit()

    def _emit_meta(self) -> None:
        self.metaChanged.emit()

    # ------------------------------------------------------------------
    # Загрузка и пересборка библиотеки
    # ------------------------------------------------------------------

    def _file_mtime(self) -> tuple:
        stamps = []
        for key in ("resume_state_file", "resume_legacy_state_file"):
            path = self.settings.get(key)
            if path:
                try:
                    info = os.stat(path)
                    stamps.append((info.st_mtime_ns, info.st_size))
                except OSError:
                    stamps.append(None)
        return tuple(stamps)

    def _build_episode_index(self, built: dict[str, Any]) -> None:
        if self._built_by_id:
            self._set_episode_index(*self._updated_indices(built))
            return
        self._set_episode_index(*self._index_shows(built))

    @staticmethod
    def _index_shows(built: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        index: dict[str, dict[str, Any]] = {}
        by_id: dict[str, dict[str, Any]] = {}
        for show in built.get("shows") or []:
            by_id[show["id"]] = show
            if show.get("missing"):
                continue
            episodes = [ep for ep in show["episodes"] if not ep.get("missing")]
            for i, ep in enumerate(episodes):
                index[normalize_key(ep["path"])] = {
                    "show": show,
                    "episode": ep,
                    "next": episodes[i + 1] if i + 1 < len(episodes) else None,
                }
        return by_id, index

    def _set_episode_index(self, by_id: dict[str, Any], index: dict[str, Any]) -> None:
        if self._index_revision != self._library_snapshot:
            self._retained_episodes = {
                normalize_key(episode["path"]): (show["id"], episode["label"])
                for show in by_id.values() for episode in show["episodes"]
                if episode.get("missing")
            }
        self._index_revision = self._library_snapshot
        self._built_by_id = by_id
        self._episode_index = index

    def _updated_indices(self, built: dict[str, Any]) -> tuple[dict, dict]:
        # Fileless entries can survive a scan unchanged. A union would keep old
        # paths after a rename, so only patch progress within one catalog revision.
        if self._index_revision != built["catalog_revision"]:
            return self._index_shows(built)
        shows = built["shows"]
        before = self._built_by_id
        changed = [s for s in shows if before.get(s["id"]) is not s]
        if (len(before) != len(shows) or len(changed) == len(shows)
                or any(s["id"] not in before or s.get("missing") != before[s["id"]].get("missing")
                       for s in changed)):
            return self._index_shows(built)
        if not changed:
            return before, self._episode_index
        by_id, index = self._index_shows({"shows": changed})
        return before | by_id, self._episode_index | index

    def _updated_views(self, built: dict[str, Any], generation: int) -> list[dict[str, Any]]:
        # Фоновый проход читает предыдущий опубликованный снимок целиком.
        sources, views = self._view_sources, self._by_id
        same_meta = self._view_generation == generation
        epoch, revisions = self.tmdb.revisions()
        old_epoch, old_revisions = self._published_revisions
        check_keys = epoch == old_epoch and revisions != old_revisions
        result = []
        for show in built["shows"]:
            key = show["id"]
            reuse = same_meta
            if not reuse and check_keys:
                meta_key = self.tmdb.cache_key(show)
                reuse = revisions.get(meta_key) == old_revisions.get(meta_key)
            if reuse and sources.get(key) is show and key in views:
                result.append(views[key])
            else:
                result.append(vm.build_show_view(show, self.tmdb))
        return result

    def enable_async_scans(self) -> None:
        """Сканировать вне потока GUI, публиковать снимки только в потоке Qt."""
        self._async_scans = True

    def _request_scan(self, reason: str) -> None:
        if self._closing:
            return
        self._scan_pending.add(reason)
        self._scan_epoch = self.tmdb.cache_epoch
        self._start_pending_scan()

    def _start_pending_scan(self) -> None:
        if self._scan_active:
            return
        # Один проход за раз. Повторные запросы объединяются, принудительный
        # пересмотр папок имеет приоритет над обновлением прогресса.
        reasons, self._scan_pending = self._scan_pending, set()
        self._scan_active = True
        self.scanActiveChanged.emit()
        threading.Thread(
            target=self._scan_worker, args=(reasons, self._scan_epoch), name="native-scan", daemon=True,
        ).start()

    def _scan_worker(self, reasons: set[str], epoch: int) -> None:
        result = None
        error = ""
        try:
            mtime = self._file_mtime()
            if "folders" in reasons:
                self.library.expire_scan()
            built = self.library.build(force_scan=bool(reasons & {"initial", "rescan", "deletion", "language"}))
            if not self._closing and self.features["online"]:
                shows = built.get("shows") or []
                if reasons == {"folders"}:
                    shows = [s for s in shows if s["id"] not in self._built_by_id]
                if shows or reasons != {"folders"}:
                    self.tmdb.prefetch(shows, expected_epoch=epoch)
            generation = self.tmdb.generation
            if self._view_sources:
                updated = self._updated_views(built, generation)
                result = built, updated, mtime, generation, self._updated_indices(built)
                if not self._closing:
                    self._scanFinished.emit(reasons, result, "")
                return
            views = [vm.build_show_view(show, self.tmdb) for show in built["shows"]]
            result = built, views, mtime, generation, self._index_shows(built)
        except Exception as exc:
            self.logger.exception("library scan failed")
            error = str(exc) or tr("Ошибка загрузки библиотеки")
        if not self._closing:
            self._scanFinished.emit(reasons, result, error)

    @Slot(object, object, str)
    def _on_scan_finished(self, reasons: set[str], result: Any, error: str) -> None:
        if self._closing:
            return
        if error:
            self._library_error = error
            self.libraryErrorChanged.emit()
            self.toast.emit(error, "error")
        else:
            built, views, mtime, generation, indices = result
            self._install_library(built)
            self._set_episode_index(*indices)
            self._request_current_episode_ratings(self._player_raw)
            self._prefetch_metadata(built)
            # Во время сканирования могли записать новый прогресс или постер.
            if mtime != self._progress_mtime:
                self._scan_pending.add("progress")
            if generation != self.tmdb.generation:
                self._rebuild_views_only()
            else:
                self._publish_views(views)
            self._refresh_player_view()
            if "refresh" in reasons:
                self._sync_player()
            if self._page == "status" or "rescan" in reasons or ("refresh" in reasons and self._status):
                self._refresh_status()

        if "initial" in reasons:
            self._loading = False
            self.loadingChanged.emit()
            self._update_header(force=True)
        if "refresh" in reasons or "rescan" in reasons:
            if "refresh" in reasons:
                self._refresh_busy = False
            if "rescan" in reasons:
                self._rescan_busy = False
            self._emit_busy()
            if not error:
                message = tr("Библиотека пересканирована") if "rescan" in reasons else tr("Данные обновлены")
                self.toast.emit(message, "success")
        self._scan_active = False
        if self._scan_pending:
            self._start_pending_scan()
        else:
            self.scanActiveChanged.emit()

    def _reload_library(self, force_scan: bool = False, initial: bool = False) -> None:
        if self._async_scans:
            self._request_scan("initial" if initial else "rescan" if force_scan else "progress")
            return
        try:
            built = self.library.build(force_scan=force_scan)
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("library build failed")
            self._library_error = str(exc) or tr("Ошибка загрузки библиотеки")
            self._loading = False
            self.loadingChanged.emit()
            self.libraryErrorChanged.emit()
            if not initial:
                self.toast.emit(self._library_error, "error")
            return
        self._install_library(built)
        self._finish_synchronous_scan(built, initial)

    def _install_library(self, built: dict[str, Any]) -> None:
        self._built = built
        self._library_snapshot = built.get("catalog_revision")
        self._views_pending = True
        roots = built.get("roots") or []
        if roots != self._roots:
            self._roots = roots
            self.rootsChanged.emit()
        self._library_error = ""
        self.libraryErrorChanged.emit()

    def _finish_synchronous_scan(self, built: dict[str, Any], initial: bool) -> None:
        self._build_episode_index(built)
        self._request_current_episode_ratings(self._player_raw)
        self._prefetch_metadata(built)
        self._finish_library_reload(initial)

    def _prefetch_metadata(self, built: dict[str, Any]) -> None:
        self._progress_mtime = self._file_mtime()

        gen_before = self.tmdb.generation
        if self._async_scans:
            # В оконном режиме проверка файлов уже выполнена в _scan_worker.
            self._sync_metadata_state(gen_before)
            return
        if self.features["online"]:
            self.tmdb.prefetch(built.get("shows") or [])
        self._sync_metadata_state(gen_before)

    def _sync_metadata_state(self, gen_before: int) -> None:
        self._last_meta_gen = gen_before
        fetching_now = self.tmdb.is_fetching()
        if fetching_now != self._meta_fetching:
            self._meta_fetching = fetching_now
            self.metaChanged.emit()

    def _language_changed(self) -> None:
        if self._player_raw.get("connected"):
            self._command("language")
        self._view_sources = {}
        self._update_header(force=True)
        self._refresh_player_view()
        self.activityChanged.emit()
        self.storageChanged.emit()
        if self._status or self._status_active:
            self._refresh_status()
        # A fresh scan also regenerates season names and cached movie labels.
        if self._async_scans:
            self._request_scan("language")
        else:
            self._reload_library(force_scan=True)

    def _finish_library_reload(self, initial: bool) -> None:
        self._rebuild_views_only()
        self._refresh_player_view()
        if initial:
            self._loading = False
            self.loadingChanged.emit()
            self._update_header(force=True)

        # Если метаданные успели обновиться, пока мы строили представления,
        # ближайший tick сам пересоберёт списки (по generation).

    def _rebuild_views_only(self) -> None:
        if self._built is None:
            return
        if self._view_sources and (self._views_pending or self._async_scans):
            self._publish_views(self._updated_views(self._built, self.tmdb.generation))
            return
        views = [vm.build_show_view(show, self.tmdb) for show in self._built.get("shows") or []]
        self._publish_views(views)

    def _publish_views(self, views: list[dict[str, Any]]) -> None:
        self._views_pending = False
        storage_dirty = self._view_generation != self._last_meta_gen or self._storage_snapshot != self._library_snapshot
        self._storage_snapshot = self._library_snapshot
        self._view_sources = self._built_by_id
        self._view_generation = self._last_meta_gen
        if self.tmdb.generation == self._view_generation:
            self._published_revisions = self.tmdb.revisions()
        if len(views) == len(self._all_views) and all(a is b for a, b in zip(views, self._all_views)):
            self._update_header()
            return
        refresh_history = self._page == "history" and (
            self._by_id.keys() != self._built_by_id.keys() or any(
                self._by_id[v["id"]]["posterUrl"] != v["posterUrl"] or
                self._by_id[v["id"]]["displayTitle"] != v["displayTitle"] for v in views))
        self._all_views = views
        facets = dict(genre=sorted({g for v in views for g in v["genres"]}),
                      year=sorted({v["yearText"] for v in views if v["yearText"]}, reverse=True))
        if self._facets != facets:
            self._facets = facets
            self.filtersChanged.emit()
        self._by_id = {view["id"]: view for view in views}
        self._recommendations.sync_library()
        if storage_dirty:
            self.storageChanged.emit()
        if refresh_history:
            self.activityChanged.emit()
        self._continue_views = [view for view in views if self._built_by_id[view["id"]]["can_continue"]]
        self.continueShowsChanged.emit()

        series_count = sum(1 for view in views if view.get("kind") == "series")
        anime_count = sum(1 for view in views if view.get("kind") == "anime")
        counts = {
            "continue": len(self._continue_views),
            "series": series_count,
            "anime": anime_count,
            "movie": sum(1 for view in views if view.get("kind") == "movie"),
            "missing": {kind: sum(1 for v in views if v.get("missing") and kind in ("library", v["kind"]))
                        for kind in ("library", "movie", "series", "anime")},
            "all": len(views),
        }
        if counts != self._counts:
            self._counts = counts
            self.countsChanged.emit()

        if self._selected_id:
            selected = self._by_id.get(self._selected_id, {})
            self._selected_view = selected
            if not selected and self._page == "show":
                # Сериал исчез из библиотеки — возвращаемся на список.
                target = self._return_page if self._return_page in LIST_PAGES + ("player", "history", "stats", "storage") else "continue"
                self._selected_id = ""
                self._set_page_internal(target)
            self.selectedShowChanged.emit()

        self._recompute_library_views()
        self._update_header()

    def _recompute_library_views(self) -> None:
        kind = self._page if self._page in ("series", "anime", "movie") else "all"
        views = self._all_views
        if kind != "all":
            views = [v for v in views if v.get("kind") == kind]
        query = self._search.strip().lower()
        if query:
            tokens = query.split()
            filtered = []
            for view in views:
                hay = " ".join([
                    str(view.get("displayTitle") or ""), str(view.get("folder") or ""),
                    str(view.get("originalTitle") or ""), view["kindLabel"],
                ]).lower()
                if all(token in hay for token in tokens):
                    filtered.append(view)
            views = filtered
        views = self._filter_library(views)
        views = sorted(views, key=lambda v: str(v.get("displayTitle") or v.get("folder") or "").casefold())
        self._library_views = views
        self._library_rows.update_rows(views)
        self.libraryShowsChanged.emit()

    def _scheduled_reload(self) -> None:
        if self._async_scans:
            self._request_scan("progress")
            return
        self._reload_library(force_scan=False)
        if self._page == "status":
            self._refresh_status()

    def _schedule_library_reload(self, delay_ms: int = 500) -> None:
        if self._closing:
            return
        if self._reload_timer is not None:
            self._reload_timer.start(max(0, int(delay_ms)))

    def _refresh_player_view(self) -> None:
        view = self._player_snapshot()
        if view != self._player_view:
            self._player_view = view
            self.playerChanged.emit()
            self._update_header()
            self._sync_media_title()

    def _desired_media_title(self) -> tuple[str, str]:
        """Реальное название для mpv: «Сериал · S02E08 · Название серии»."""
        path = self._playing_path()
        if not path:
            return "", ""
        current = self._player_view.get("current") or {}
        if not isinstance(current, dict) or not current.get("inLibrary"):
            return "", ""
        if not self._same_path(path, str(current.get("path") or "")):
            return "", ""
        show_title = str(current.get("showTitle") or "").strip()
        if not show_title:
            return "", ""
        if current.get("kind") == "movie":
            title = show_title
            year = str(current.get("yearText") or "").strip()
            if year and year not in title:
                title = f"{title} ({year})"
            return path, title
        parts = [show_title]
        label = str(current.get("label") or "").strip()
        if label:
            parts.append(label)
        episode_title = str(current.get("episodeTitle") or "").strip()
        if episode_title:
            parts.append(episode_title)
        return path, " · ".join(parts)

    def _sync_media_title(self, force: bool = False) -> None:
        if self._closing:
            return
        job = self._desired_media_title()
        path, title = job
        if not path or not title:
            return
        with self._media_title_lock:
            if self._closing:
                return
            if not force and (job == self._media_title_sent or job == self._media_title_pending):
                return
            self._media_title_seq += 1
            seq = self._media_title_seq
            self._media_title_pending = job
        threading.Thread(
            target=self._apply_media_title, args=(job, seq), name="native-media-title", daemon=True,
        ).start()

    def _apply_media_title(self, job: tuple[str, str], seq: int) -> None:
        path, title = job
        ok = False
        with self._media_title_apply_lock:
            with self._media_title_lock:
                if self._closing or seq != self._media_title_seq:
                    return
            try:
                ok = self.player_manager.set_media_title(path, title)
            except Exception:  # noqa: BLE001
                ok = False
            with self._media_title_lock:
                if self._closing or seq != self._media_title_seq:
                    return
                if self._media_title_pending == job:
                    self._media_title_pending = None
                if ok:
                    self._media_title_sent = job
                else:
                    try:
                        self.logger.debug("media title was not applied for %s", os.path.basename(path))
                    except Exception:  # noqa: BLE001
                        pass

    # ------------------------------------------------------------------
    # Оценки эпизодов TMDB (фоновая загрузка по запросу)
    # ------------------------------------------------------------------

    def _show_seasons(self, raw: dict[str, Any]) -> list[int]:
        seasons: list[int] = []
        for ep in raw.get("episodes") or []:
            if not isinstance(ep, dict):
                continue
            try:
                season = int(ep.get("season") or 0)
            except (TypeError, ValueError):
                continue
            if season not in seasons:
                seasons.append(season)
        if not seasons:
            for info in raw.get("seasons") or []:
                if not isinstance(info, dict):
                    continue
                try:
                    season = int(info.get("season") or 0)
                except (TypeError, ValueError):
                    continue
                if season not in seasons:
                    seasons.append(season)
        return seasons

    def _preferred_season(self, raw: dict[str, Any]) -> int | None:
        target = None
        progress = raw.get("progress") or {}
        if isinstance(progress, dict) and progress.get("active_season") is not None:
            target = progress.get("active_season")
        current = self._player_view.get("current") or {}
        if current and current.get("showId") == raw.get("id") and current.get("season") is not None:
            target = current.get("season")
        if target is None:
            return None
        try:
            return int(target)
        except (TypeError, ValueError):
            return None

    def _request_show_ratings(self, show_id: str, preferred_season: int | None = None) -> None:
        if not self.features.get("online", True):
            return
        raw = self._built_by_id.get(show_id)
        if not raw:
            return
        seasons = self._show_seasons(raw)
        if preferred_season is not None:
            try:
                season = int(preferred_season)
            except (TypeError, ValueError):
                season = None
            if season is not None and season in seasons:
                seasons.remove(season)
                seasons.insert(0, season)
        if not seasons:
            return
        try:
            self.tmdb.request_episode_ratings(raw, seasons)
        except Exception:  # noqa: BLE001
            self.logger.exception("episode ratings request failed")

    def _request_current_episode_ratings(self, raw: dict[str, Any]) -> None:
        if not self.features.get("online", True):
            return
        if not raw.get("running") or raw.get("idle"):
            self._rating_player_key = ""
            return
        path = str(raw.get("path") or "")
        key = normalize_key(path) if path else ""
        if not key or key == self._rating_player_key:
            return
        hit = self._episode_index.get(key)
        if not hit:
            return
        self._rating_player_key = key
        show = hit.get("show")
        ep = hit.get("episode") or {}
        if not isinstance(show, dict) or not show:
            return
        try:
            season = int(ep.get("season") or 0)
            self.tmdb.request_episode_ratings(show, [season], priority=True)
        except Exception:  # noqa: BLE001
            self.logger.exception("episode rating request failed")

    # ------------------------------------------------------------------
    # Периодическая синхронизация
    # ------------------------------------------------------------------

    def _tick(self) -> None:
        if self._closing:
            return
        self._sync_player()
        self._probe_external_mpv()
        self._observe_playback()
        if (self._async_scans and self.features["autoScan"] and not self._scan_active and self.settings["library_roots"]
                and time.monotonic() - self._last_scan >= 30):
            self._last_scan = time.monotonic()
            self._request_scan("folders")
        # Остановленный плеер не требует частых проверок. Во время запуска,
        # воспроизведения и получения постеров сохраняем прежний интервал.
        if self._timer is not None:
            active = self._player_raw.get("running") or self._player_busy or self._meta_fetching
            interval = 150 if active else 600
            if interval != self._timer.interval():
                self._timer.setInterval(interval)
        # Метаданные TMDB (фоновая загрузка постеров/описаний)
        gen_now = self.tmdb.generation
        fetching_now = self.tmdb.is_fetching()
        changed = False
        if gen_now != self._last_meta_gen:
            self._last_meta_gen = gen_now
            changed = True
        if fetching_now != self._meta_fetching:
            self._meta_fetching = fetching_now
            self.metaChanged.emit()
            changed = True
        if changed and self._built is not None:
            self._rebuild_views_only()
            self._refresh_player_view()
            if self._page == "status":
                self._refresh_status()
        # Изменение watch_progress.json (mpv сохраняет каждые 2 с)
        mtime = self._file_mtime()
        if mtime != self._progress_mtime:
            self._progress_mtime = mtime
            self._schedule_library_reload(120)

    def _update_time_only(self, raw: dict[str, Any]) -> bool:
        if raw.get("position") == self._player_raw.get("position"):
            return False
        previous = self._player_raw.copy()
        previous["position"] = raw.get("position")
        if previous != raw:
            return False
        self._player_raw = raw
        self._player_view = vm.with_position(self._player_view, raw.get("position"))
        self._panel_source = self._player_view
        self.playerChanged.emit()
        return True

    def _sync_player(self) -> None:
        try:
            raw = self.player_manager.state()
        except Exception:  # noqa: BLE001
            return
        if raw == self._player_raw:
            return
        if self._update_time_only(raw):
            return
        old_playing_path = self._player_raw.get("path") if (self._player_raw.get("running") and not self._player_raw.get("idle")) else ""
        old_idle = self._player_raw.get("idle")
        old_paused = self._player_raw.get("paused")
        old_running = bool(self._player_raw.get("running"))
        self._player_raw = raw
        self._player_view = self._player_snapshot()
        self.playerChanged.emit()
        self._update_header()
        self._request_current_episode_ratings(raw)
        new_playing_path = raw.get("path") if (raw.get("running") and not raw.get("idle")) else ""
        playing_changed = old_playing_path != new_playing_path or old_running != bool(raw.get("running"))
        if playing_changed:
            self._cancel_hold()
            self._sync_media_title(force=True)
        else:
            self._sync_media_title()
        if playing_changed:
            if not raw.get("running"):
                self._pending_commands.clear()
            elif old_playing_path:
                self._pending_commands = deque(
                    cmd for cmd in self._pending_commands if cmd[0] not in FILE_ACTIONS
                )
            self._schedule_library_reload(600)
        if self._page == "status" and old_running != bool(raw.get("running")):
            self._refresh_status()
        elif self._page == "status" and (old_idle != raw.get("idle") or old_paused != raw.get("paused")):
            self._refresh_status()

    def _update_header(self, force: bool = False) -> None:
        title = self._header_title
        subtitle = self._header_subtitle
        built = self._built
        views = self._all_views
        total = len(views)
        episodes = int((built or {}).get("episode_count") or 0)
        if self._page in ("series", "anime"):
            episodes = sum(v["episodeCount"] for v in views if v["kind"] == self._page)

        if self._page == "continue":
            title = tr("Продолжить просмотр")
            if built is None:
                subtitle = tr("Загрузка библиотеки…")
                if self._library_error and not self._loading:
                    subtitle = tr("Ошибка загрузки библиотеки")
            else:
                n = len(self._continue_views)
                subtitle = tr('Начато: {} · В библиотеке: {}').format(n, total)
        elif self._page == "series":
            title = tr("Сериалы")
            query = self._search.strip()
            if query:
                subtitle = tr('Поиск «{}» · найдено {}').format(query, len(self._library_views))
            else:
                subtitle = tr('{} {} · {} {} в библиотеке').format(self._counts['series'], vm.plural(self._counts['series'], tr('сериал'), tr('сериала'), tr('сериалов')), episodes, vm.plural(episodes, tr('серия'), tr('серии'), tr('серий')))
        elif self._page == "anime":
            title = tr("Аниме")
            query = self._search.strip()
            if query:
                subtitle = tr('Поиск «{}» · найдено {}').format(query, len(self._library_views))
            else:
                subtitle = tr('{} {} · {} {} в библиотеке').format(self._counts['anime'], vm.plural(self._counts['anime'], tr('сериал'), tr('сериала'), tr('сериалов')), episodes, vm.plural(episodes, tr('серия'), tr('серии'), tr('серий')))
        elif self._page == "movie":
            title, subtitle = tr("Фильмы"), tr('В библиотеке: {}').format(self._counts['movie'])
        elif self._page == "settings":
            title, subtitle = tr("Настройки"), tr("Изменения сохраняются на этом устройстве")
        elif self._page == "storage":
            title, subtitle = tr("Хранилище"), tr("Размер видео в доступных папках библиотеки")
        elif self._page == "library":
            title = tr("Вся библиотека")
            query = self._search.strip()
            if query:
                subtitle = tr('Поиск «{}» · найдено {}').format(query, len(self._library_views))
            else:
                subtitle = tr('В библиотеке: {}  ·  Видеофайлов: {}').format(total, episodes)
        elif self._page == "calendar":
            title, subtitle = tr("Календарь релизов"), tr("Даты выхода серий по данным TMDB")
        elif self._page == "backlog":
            title, subtitle = tr("На потом"), tr("Сохранённые фильмы, сериалы и аниме")
        elif self._page == "history":
            title, subtitle = tr("История просмотра"), tr("По дням · первый запуск и общее время просмотра")
        elif self._page == "stats":
            title, subtitle = tr("Статистика"), tr("Время просмотра без пауз и перемоток")
        elif self._page == "show":
            selected = self._selected_view
            if selected:
                title = selected.get("displayTitle") or selected.get("folder") or tr("Сериал")
                parts = [selected.get("kindLabel") or tr("Сериал")]
                original = str(selected.get("originalTitle") or "").strip()
                if original and original != title:
                    parts.append(original)
                year = str(selected.get("yearText") or "").strip()
                if year:
                    parts.append(year)
                subtitle = " · ".join(p for p in parts if p)
            else:
                title = tr("Сериал")
                subtitle = ""
        elif self._page == "player":
            title = tr("Сейчас в плеере")
            p = self._player_view
            current = p.get("current")
            if p.get("playerState") == "playing" and current:
                show = str(current.get("showTitle") or "").strip()
                sub = str(current.get("subtitle") or "").strip()
                if not sub:
                    sub = str(current.get("filename") or "").strip()
                subtitle = f"{show} · {sub}".strip(" ·") if sub and sub != show else show
            elif p.get("running"):
                subtitle = tr("mpv запущен, файл не открыт")
            else:
                subtitle = tr("mpv не запущен")
        elif self._page == "status":
            title = tr("Статус и кэш")
            subtitle = tr("Библиотека, доступность API, постеры и таймкоды Intro Skip")

        if self._filters and self._page in ("series", "anime", "movie", "library"):
            subtitle = tr('Найдено: {}').format(len(self._library_views))
        if force or title != self._header_title or subtitle != self._header_subtitle:
            self._header_title = title
            self._header_subtitle = subtitle
            self.headerChanged.emit()

    # ------------------------------------------------------------------
    # Навигация и поиск
    # ------------------------------------------------------------------

    def _set_page_internal(self, page: str) -> None:
        if page not in VALID_PAGES:
            page = "continue"
        if page != "storage":
            self.cancelDeletion()
        old_page = self._page
        old_nav = self._nav_section
        self._page = page
        if page in NAV_PAGES:
            self._nav_section = page
        elif page == "show":
            self._nav_section = self._return_page if self._return_page in NAV_PAGES else ""
        if page != old_page:
            self.pageChanged.emit()
        if self._nav_section != old_nav:
            self.navSectionChanged.emit()

    @Slot(str)
    def navigate(self, page: str) -> None:
        if page not in NAV_PAGES:
            return
        if page == "backlog":
            self._recommendations.refresh_backlog()
        if page in ("history", "stats"):
            if self.journal.flush():
                self.activityChanged.emit()
            self._ingest_watch_time()
        if self._search:
            self._search = ""
            self.searchChanged.emit()
        if page in LIST_PAGES:
            self._return_page = page
        if page == "player":
            if self._selected_id or self._selected_view:
                self._selected_id = ""
                self._selected_view = {}
                self.selectedShowChanged.emit()
        elif self._page == "show":
            self._leave_show()
        self._set_page_internal(page)
        if page in LIST_PAGES:
            self._recompute_library_views()
        if page == "player":
            self._sync_player()
        if page == "status":
            self._refresh_status()
        self._update_header()

    def _leave_show(self) -> None:
        self._selected_id = ""
        self._selected_view = {}
        self.selectedShowChanged.emit()

    @Slot(str)
    def removeEntry(self, key):
        try:
            if self.journal.remove_entry(key):
                self.optionsChanged.emit()
                self._reload_library()
        except sqlite3.Error:
            self.toast.emit(tr("Не удалось удалить запись"), "error")

    @Slot(str, int)
    def rateTitle(self, key, score):
        view = self._by_id.get(key)
        if not view or not 0 <= score <= 10 or (view["fileless"] and not view["watched"]):
            return
        try:
            self.journal.rate(key, score)
            self._reload_library()
        except sqlite3.Error:
            self.toast.emit(tr("Не удалось сохранить оценку"), "error")

    @Slot()
    def cancelSuggestions(self):
        self._suggestion_seq += 1

    @Slot(str, str, result=int)
    def suggestTitles(self, kind, text):
        self.cancelSuggestions()
        seq = self._suggestion_seq
        query = text.strip()
        if (kind not in ("movie", "series", "anime") or not 2 <= len(query) <= 200
                or not self.features["online"] or os.path.isabs(query) or "\\" in query):
            return 0

        def cancelled():
            return self._closing or seq != self._suggestion_seq

        def lookup():
            with self._suggestion_slots:
                if cancelled():
                    return
                results, error = [], ""
                try:
                    results = self.tmdb.suggest_titles(kind, query, cancelled)
                except ProviderError as exc:
                    error = "token" if str(exc) == "no_token" else "network"
                except Exception:
                    error = "network"
                if not cancelled():
                    self.titleSuggestions.emit(seq, results, error)

        threading.Thread(target=lookup, name="title-search", daemon=True).start()
        return seq

    @Property(QObject, constant=True)
    def releases(self):
        return self._calendar

    @Slot(str, str, result=str)
    def fixMatch(self, key, ref):
        show = self._built_by_id.get(key)
        if not show or show.get("fileless"):
            return tr("Обновите библиотеку и повторите попытку")
        if ref and (not re.fullmatch(r"(movie|tv):[1-9][0-9]{0,9}", ref)
                    or (show["kind"] != "anime" and ref.startswith("movie:") != (show["kind"] == "movie"))):
            return tr("Выберите совпадение в TMDB")
        matches = dict(self.journal.options.get("matches", {}))
        if ref:
            matches[key] = ref
        else:
            matches.pop(key, None)
        if not self._save("matches", matches):
            return tr("Не удалось сохранить запись")
        self._reload_library()
        corrected = dict(show, tmdb_ref=ref)
        if self.features["online"] and show["kind"] != "movie" and not ref.startswith("movie:"):
            self.tmdb.request_episode_ratings(corrected, self._show_seasons(corrected), priority=True)
        return ""

    @Slot(str, str, str, bool, int, str, result=str)
    @Slot(str, str, str, int, int, str, str, str, result=str)
    def saveEntry(self, key, kind, title, watched, score, tmdb_ref="", pick_key="", why=""):
        """Return a localized error to the editor, or an empty string on success."""
        title = title.strip()
        if (kind not in ("series", "movie", "anime") or not 0 < len(title) <= 200
                or not 0 <= watched <= 9999 or not 0 <= score <= 10 or (score and not watched)
                or os.path.isabs(title) or "\\" in title):
            return tr("Проверьте название и оценку")
        if tmdb_ref and (not re.fullmatch(r"(movie|tv):[1-9][0-9]{0,9}", tmdb_ref)
                         or (kind != "anime" and tmdb_ref.startswith("movie:") != (kind == "movie"))):
            return tr("Проверьте название и оценку")
        creating = not key
        try:
            key = self.journal.save_entry(key, kind, title, watched, score, tmdb_ref)
        except ValueError as exc:
            return str(exc)
        except sqlite3.Error:
            return tr("Не удалось сохранить запись")
        if pick_key:
            error = self._recommendations.move_to_library([(pick_key, key, why[:800])], notify=False)
            if error:
                # The protected backlog and SQLite cannot share a transaction.
                # Undo only a freshly created entry so Save can be retried safely.
                if creating:
                    try:
                        self.journal.remove_entry(key)
                    except sqlite3.Error:
                        self.logger.error("Could not undo a partial backlog transfer")
                    else:
                        return error
                self._reload_library()
                return tr("Запись сохранена, но список на потом не обновлён")
        self._reload_library()
        self.toast.emit(tr("Запись сохранена"), "success")
        return ""

    @Slot(str)
    def openShow(self, show_id: str) -> None:
        view = self._by_id.get(show_id)
        if not view:
            return
        if self._page in NAV_PAGES:
            self._return_page = self._page
        self._selected_id = show_id
        self._selected_view = view
        self.selectedShowChanged.emit()
        self._set_page_internal("show")
        self._update_header()
        raw = self._built_by_id.get(show_id)
        if raw:
            self._request_show_ratings(show_id, self._preferred_season(raw))

    @Slot()
    def openCurrentShow(self) -> None:
        current = self._player_view.get("current")
        show_id = current.get("showId") if current else ""
        if not show_id or show_id not in self._by_id:
            return
        self._return_page = "player"
        self._selected_id = show_id
        self._selected_view = self._by_id[show_id]
        self.selectedShowChanged.emit()
        self._set_page_internal("show")
        self._update_header()
        raw = self._built_by_id.get(show_id)
        if raw:
            self._request_show_ratings(show_id, self._preferred_season(raw))

    @Slot(int)
    def requestSeasonRatings(self, season: int) -> None:
        """Приоритетно запросить оценки выбранного сезона на странице сериала."""
        if not self.features.get("online", True):
            return
        raw = self._built_by_id.get(self._selected_id)
        if not raw:
            return
        try:
            season_number = int(season)
        except (TypeError, ValueError):
            return
        try:
            self.tmdb.request_episode_ratings(raw, [season_number], priority=True)
        except Exception:  # noqa: BLE001
            self.logger.exception("episode ratings request failed")

    @Slot()
    def goBack(self) -> None:
        target = self._return_page
        if target not in NAV_PAGES:
            target = "continue"
        self._selected_id = ""
        self._selected_view = {}
        self.selectedShowChanged.emit()
        self._set_page_internal(target)
        if target in LIST_PAGES:
            self._recompute_library_views()
        if target == "status":
            self._refresh_status()
        if target == "player":
            self._sync_player()
        self._update_header()

    @Slot(str)
    def setSearch(self, text: str) -> None:
        text = str(text or "")
        if text == self._search:
            return
        self._search = text
        self.searchChanged.emit()
        if text.strip() and self._page not in ("library", "movie"):
            self._return_page = "library"
            self._selected_id = ""
            self._selected_view = {}
            self.selectedShowChanged.emit()
            self._set_page_internal("library")
        if self._page in LIST_PAGES:
            self._recompute_library_views()
        self._update_header()

    @Slot()
    def clearSearch(self) -> None:
        if not self._search:
            return
        self._search = ""
        self.searchChanged.emit()
        if self._page in LIST_PAGES:
            self._recompute_library_views()
        self._update_header()

    # ------------------------------------------------------------------
    # Внешний поиск The Pirate Bay (открывается в системном браузере)
    # ------------------------------------------------------------------

    def _open_tracker_url(self, url: str) -> bool:
        try:
            opened = links.open_url(url)
        except Exception:  # noqa: BLE001
            self.logger.exception("cannot open tracker search in browser")
            opened = False
        if not opened:
            self.toast.emit(tr("Не удалось открыть браузер"), "error")
        return bool(opened)

    @Slot(str, result=bool)
    def openTrackerSearch(self, query: str) -> bool:
        """Открыть поиск The Pirate Bay по произвольному запросу (пустой — форма поиска)."""
        return self._open_tracker_url(links.tracker_search_url(query))

    @Slot(str, result=bool)
    def openTrackerForShow(self, show_id: str) -> bool:
        """Открыть поиск The Pirate Bay по реальному названию фильма/сериала/аниме."""
        view = self._by_id.get(str(show_id or ""))
        query = ""
        if isinstance(view, dict):
            query = str(view.get("displayTitle") or view.get("originalTitle") or view.get("folder") or "")
        if not links.clean_query(query):
            return self.openTrackerSearch("")
        return self.openTrackerSearch(query)

    @Slot(result=bool)
    def openTrackerForCurrent(self) -> bool:
        """Открыть поиск The Pirate Bay по текущему Playing-элементу (или его названию)."""
        current = self._player_view.get("current") or {}
        show_id = current.get("showId") if isinstance(current, dict) else ""
        if show_id and show_id in self._by_id:
            return self.openTrackerForShow(show_id)
        query = ""
        if isinstance(current, dict) and current.get("inLibrary"):
            query = str(current.get("showTitle") or current.get("episodeTitle") or "")
        elif isinstance(current, dict) and "://" not in str(current.get("path") or ""):
            query = str(current.get("episodeTitle") or current.get("showTitle") or "")
        if "://" in query:
            query = ""
        return self.openTrackerSearch(query)

    # ------------------------------------------------------------------
    # Действия с библиотекой
    # ------------------------------------------------------------------

    @Slot()
    def manualRefresh(self) -> None:
        if self._refresh_busy:
            return
        self._refresh_busy = True
        self._emit_busy()
        if self._async_scans:
            self._request_scan("refresh")
            return
        self._reload_library(force_scan=False)
        self._sync_player()
        if self._status:
            self._refresh_status()
        self._refresh_busy = False
        self._emit_busy()
        if self._library_error:
            return
        self.toast.emit(tr("Данные обновлены"), "success")

    @Slot()
    def rescan(self) -> None:
        if self._rescan_busy:
            return
        self._rescan_busy = True
        self._emit_busy()
        if self._async_scans:
            self._request_scan("rescan")
            return
        self._reload_library(force_scan=True)
        self._refresh_status()
        self._rescan_busy = False
        self._emit_busy()
        if self._library_error:
            return
        self.toast.emit(tr("Библиотека пересканирована"), "success")

    @Slot(str)
    def clearCache(self, target: str) -> None:
        if self._cache_busy:
            return
        target = str(target or "").strip().lower()
        if target not in ("intro_skip", "posters", "all"):
            return
        self._cache_busy = target
        self._emit_busy()
        if self._async_scans:
            threading.Thread(target=self._clear_worker, args=(target,), name="native-cache", daemon=True).start()
        else:
            self._clear_worker(target)

    def _clear_worker(self, target: str) -> None:
        error = ""
        removed = []
        try:
            removed = self._remove_cache_files(target)
        except Exception:
            self.logger.exception("cache cleanup failed")
            error = tr("Не удалось очистить кэш. Проверьте права доступа и занятость файлов.")
        if not self._closing:
            self._cacheFinished.emit(target, error, removed)

    def _remove_cache_files(self, target: str) -> list[str]:
        cleared: list[str] = []
        if target in ("intro_skip", "all"):
            clear_intro_skip_cache(self.settings["intro_cache_file"])
            cleared.append("intro_skip")
        if target in ("posters", "all"):
            self.tmdb.clear_cache()
        return cleared

    @Slot(str, str, object)
    def _finish_cache_clear(self, target: str, error: str, cleared: list[str]) -> None:
        if self._closing:
            return
        if error:
            # При частичной очистке всё равно перечитываем фактическое состояние.
            self._refresh_after_cache_clear(target)
            self.toast.emit(error, "error")
            return
        if target in ("posters", "all"):
            cleared.append("posters")
        self.logger.info("cache cleared: %s", ",".join(cleared))
        self._refresh_after_cache_clear(target)
        self._cache_success(target)

    def _refresh_after_cache_clear(self, target: str) -> None:
        if target in ("posters", "all"):
            # Перерисовать карточки без немедленной повторной загрузки с TMDB.
            self._sync_metadata_state(self.tmdb.generation)
            self._rebuild_views_only()
            self._refresh_player_view()
        self._refresh_status()
        self._cache_busy = ""
        self._emit_busy()

    def _cache_success(self, target: str) -> None:
        if target == "intro_skip":
            self.toast.emit(tr("Кэш Intro Skip очищен"), "success")
        elif target == "posters":
            self.toast.emit(tr("Кэш постеров и метаданных очищен"), "success")
        else:
            self.toast.emit(tr("Кэши очищены"), "success")

    @Slot()
    def checkApis(self) -> None:
        if self._checks_busy:
            return
        self._checks_busy = True
        self._emit_busy()
        threading.Thread(target=self._check_worker, name="native-api-check", daemon=True).start()

    def _check_worker(self) -> None:
        try:
            result = probe_providers(self.tmdb)
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("api check failed")
            result = {"checked_at": int(time.time()), "providers": {}, "error": str(exc)}
        if self._closing:
            return
        self.checksFinished.emit(result)

    def _on_checks_finished(self, result: dict[str, Any]) -> None:
        self.checks = result
        self._checks_busy = False
        self._emit_busy()
        self._refresh_status()
        providers = (result or {}).get("providers") or {}
        all_ok = bool(providers) and all(bool(item.get("ok")) for item in providers.values() if isinstance(item, dict))
        if all_ok:
            self.toast.emit(tr("Все API доступны"), "success")
        else:
            self.toast.emit(tr("Проверка завершена — есть замечания"), "info")

    # ------------------------------------------------------------------
    # Статус
    # ------------------------------------------------------------------

    def _refresh_status(self) -> None:
        if self._built is None:
            return
        if self._async_scans:
            if self._closing:
                return
            if self._status_active:
                self._status_pending = True
                return
            self._status_active = True
            threading.Thread(target=self._status_worker, name="native-status", daemon=True).start()
            return
        self._on_status_finished(self._build_status())

    def _status_worker(self) -> None:
        status = self._build_status()
        if not self._closing:
            self._statusFinished.emit(status)

    def _build_status(self) -> dict[str, Any] | None:
        try:
            status = vm.build_status_view(
                settings=self.settings,
                built=self._built,
                tmdb=self.tmdb,
                player_state=self.player_manager.state(),
                checks=self.checks,
                started_at=self.started_at,
            )
        except Exception:  # noqa: BLE001
            self.logger.exception("status build failed")
            return None
        return status

    @Slot(object)
    def _on_status_finished(self, status: dict[str, Any] | None) -> None:
        self._status_active = False
        if self._closing:
            return
        if self._status_pending:
            self._status_pending = False
            self._refresh_status()
        if status is None:
            self.toast.emit(tr("Не удалось прочитать статус и кэш"), "error")
            return
        self._status = status
        self.statusChanged.emit()

    # ------------------------------------------------------------------
    # Плеер
    # ------------------------------------------------------------------

    def _resume_target(self, path: str) -> tuple[float, dict[str, Any] | None]:
        hit = self._episode_index.get(normalize_key(path))
        if not hit:
            return 0.0, None
        return resume_position(hit["episode"], end_threshold(self.settings)), hit

    def _validate_play(self, path: str, show_id: str | None) -> tuple[str, float, str] | None:
        path = str(path or "")
        if not path:
            self.toast.emit(tr("Не указан видеофайл"), "error")
            return None
        hit = self._episode_index.get(normalize_key(path))
        if not hit:
            self.toast.emit(tr("Видео не найдено в библиотеке"), "error")
            return None
        if show_id and hit["show"]["id"] != show_id:
            self.toast.emit(tr("Файл не относится к выбранному видео"), "error")
            return None
        actual = hit["episode"]["path"]
        position, _ = self._resume_target(actual)
        return actual, position, hit["show"]["id"]

    def _start_play(self, actual_path: str, position: float, show_id: str) -> None:
        if self._player_busy:
            return
        self._player_busy = True
        self._style_path = self._level_path = ""
        self._player_busy_text = tr("Открываю видео…")
        self._emit_busy()
        self._selected_id = ""
        self._selected_view = {}
        self.selectedShowChanged.emit()
        self._set_page_internal("player")
        self._update_header()
        threading.Thread(
            target=self._play_worker, args=(actual_path, self.resume_start(position), show_id),
            name="native-player-play", daemon=True,
        ).start()

    def _play_worker(self, path: str, position: float, show_id: str) -> None:
        try:
            self.logger.info("play request: %s @ %.3f", os.path.basename(path), position)
            self.player_manager.play(path, position)
            if self._closing:
                return
            self.playFinished.emit(True, "")
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("play failed")
            if self._closing:
                return
            self.playFinished.emit(False, str(exc) or tr("Не удалось открыть видео"))

    @Slot(bool, str)
    def _on_play_finished(self, ok: bool, message: str) -> None:
        self._player_busy = False
        self._player_busy_text = ""
        # Publish the loaded file before the UI decides whether to leave fullscreen.
        self._sync_player()
        self._emit_busy()
        self._sync_media_title(force=True)
        if not ok:
            self.toast.emit(message or tr("Не удалось открыть видео"), "error")
        self._schedule_library_reload(650)
        if self._page == "status":
            self._refresh_status()

    @Slot(str)
    def playShow(self, show_id: str) -> None:
        if self._player_busy:
            return
        show = self._built_by_id.get(show_id)
        if not show or show.get("fileless"):
            return
        p = show.get("progress")
        if p:
            path = p.get("resume_path") or ""
        else:
            path = next((ep["path"] for ep in show["episodes"] if not ep.get("missing")), "")
        validated = self._validate_play(path, show_id)
        if validated:
            actual, position, sid = validated
            self._start_play(actual, position, sid)

    @Slot(str)
    def playShowNext(self, show_id: str) -> None:
        if self._player_busy:
            return
        show = self._built_by_id.get(show_id)
        if not show:
            return
        p = show.get("progress") or {}
        path = p.get("next_path") or ""
        validated = self._validate_play(path, show_id)
        if validated:
            actual, position, sid = validated
            self._start_play(actual, position, sid)

    @Slot(str, str, bool)
    def playEpisode(self, path: str, show_id: str, restart: bool) -> None:
        if self._player_busy:
            return
        validated = self._validate_play(path, show_id)
        if not validated:
            return
        actual, position, sid = validated
        if restart:
            position = 0.0
        self._start_play(actual, position, sid)

    @Slot()
    def launchPlayer(self) -> None:
        if self._player_busy:
            return
        self._player_busy = True
        self._player_busy_text = tr("Запускаю mpv…")
        self._emit_busy()
        threading.Thread(target=self._launch_worker, name="native-player-launch", daemon=True).start()

    def _launch_worker(self) -> None:
        try:
            self.player_manager.launch()
            if self._closing:
                return
            self.playFinished.emit(True, "")
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("launch failed")
            if self._closing:
                return
            self.playFinished.emit(False, str(exc) or tr("Не удалось запустить mpv"))

    @Slot()
    def quitMpv(self) -> None:
        if self._player_busy:
            return
        self._player_busy = True
        self._player_busy_text = tr("Закрываю mpv…")
        self._emit_busy()
        threading.Thread(target=self._quit_worker, name="native-player-quit", daemon=True).start()

    def _quit_worker(self) -> None:
        self._quit_failed = False
        try:
            self.player_manager.quit()
        except Exception:  # noqa: BLE001
            self._quit_failed = True
            self.logger.exception("quit failed")
        if self._closing:
            return
        self.quitFinished.emit()

    def _on_quit_finished(self) -> None:
        self._player_busy = False
        self._player_busy_text = ""
        self._emit_busy()
        self._sync_player()
        if self._quit_failed or self._player_raw.get("running"):
            self.toast.emit(tr("Не удалось закрыть mpv"), "error")
            return
        self.toast.emit(tr("mpv закрыт"), "success")
        if self._page == "player":
            # QML перерисует страницу по playerState; заголовок обновляем сразу.
            self._update_header()
        self._schedule_library_reload(300)

    def enable_async_commands(self) -> None:
        """Для GUI с циклом событий. Прямые вызовы без GUI остаются синхронными."""
        self._async_commands = True

    def _discard_obsolete_commands(self) -> None:
        if self._player_busy:
            # При смене файла или закрытии не переносим команды на новый файл.
            self._pending_commands.clear()

    def _enqueue_command(self, action: str, params: dict[str, Any]) -> None:
        # Только абсолютные позиции и громкость можно заменить более свежим значением.
        if action in ("seek", "volume", "sub_delay") and self._pending_commands and self._pending_commands[-1][0] == action:
            self._pending_commands.pop()
        self._pending_commands.append((action, params, self._command_path(action)))
        self._run_next_command()

    def _run_next_command(self) -> None:
        if self._command_active or self._closing or not self._pending_commands:
            return
        self._command_active = True
        threading.Thread(
            target=self._command_worker, args=self._pending_commands.popleft(),
            name="native-player-command", daemon=True,
        ).start()

    def _command_path(self, action: str) -> str | None:
        return (self._player_raw.get("path") or "") if action in FILE_ACTIONS else None

    def _command_worker(self, action: str, params: dict[str, Any], expected_path: str | None) -> None:
        if self._closing:
            return
        if self._player_busy:
            self._commandFinished.emit(action, "")
            return
        error = ""
        try:
            self.player_manager.command(action, params, expected_path=expected_path)
        except Exception as exc:
            self.logger.exception("player command failed: %s", action)
            error = str(exc) or tr("Команда не выполнена")
        if not self._closing:
            self._commandFinished.emit(action, error)

    @Slot(str, str)
    def _on_command_finished(self, action: str, error: str) -> None:
        self._command_active = False
        if self._closing or self._player_busy:
            return
        if error:
            self.toast.emit(error, "error")
        self._sync_player()
        if error and action in ("seek", "volume"):
            self.slidersReset.emit()
        if not error and action in ("seek", "seek_by", "next_episode", "audio", "subtitle"):
            self._schedule_library_reload(500 if action == "next_episode" else 900)
        self._run_next_command()

    def _command(self, action: str, params: dict[str, Any] | None = None) -> None:
        if self._player_busy:
            return
        if self._async_commands:
            if not self._closing:
                self._enqueue_command(action, params or {})
            return
        try:
            self.player_manager.command(action, params or {}, expected_path=self._command_path(action))
        except PlayerError as exc:
            self.toast.emit(str(exc) or tr("Команда не выполнена"), "error")
            return
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("player command failed: %s", action)
            self.toast.emit(str(exc) or tr("Команда не выполнена"), "error")
            return
        self._sync_player()
        if action in ("seek", "seek_by", "next_episode", "audio", "subtitle"):
            self._schedule_library_reload(900 if action != "next_episode" else 500)

    @Property(bool, notify=playerPanelChanged)
    def embeddedVideo(self):
        return bool(self._player_raw.get("embedded") and self._player_raw.get("path")
                    and not self._player_raw.get("idle") and self._player_raw.get("running"))

    @Slot(str)
    def videoKey(self, key: str) -> None:
        if self.embeddedVideo and key in {"F6", "F7", "F8", "ENTER", "ESC",
                                          "LEFT", "RIGHT", "m", "j", "v", "a", "s", "[", "]"}:
            self._command("keypress", {"key": key})

    @Slot(float)
    def setSpeed(self, speed):
        if 0.5 <= speed <= 3:
            self._command("speed", {"value": speed})

    @Slot(bool)
    def fastForward(self, held):
        if held == self._holding:
            return
        if held and (not self.embeddedVideo or self._player_busy or self._player_raw.get("paused")):
            return
        self._holding = held
        self._command("boost" if held else "end_boost")

    def _cancel_hold(self):
        self._space_down = False
        self._space_timer.stop()
        self.fastForward(False)

    @Slot(QObject)
    def bindPlaybackKeys(self, window):
        window.installEventFilter(self)

    def eventFilter(self, source, event):
        # A Shortcut fires on press and auto-repeat. Space needs both edges.
        if event.type() == QEvent.WindowDeactivate:
            self._cancel_hold()
        elif event.type() in (QEvent.KeyPress, QEvent.KeyRelease) and event.key() == Qt.Key_Space:
            if self._space_down:
                if event.type() == QEvent.KeyRelease and not event.isAutoRepeat():
                    tap = self._space_timer.isActive()
                    self._cancel_hold()
                    if tap and source.property("spaceEnabled"):
                        self.togglePause()
                return True
            if (event.type() == QEvent.KeyPress and not event.isAutoRepeat()
                    and not event.modifiers() and source.property("spaceEnabled")):
                self._space_down = True
                self._space_timer.start(350)
                return True
        return False

    @Slot()
    def togglePause(self) -> None:
        self._command("play_pause")

    @Slot(float)
    def seek(self, position: float) -> None:
        self._command("seek", {"position": float(position)})

    @Slot(float)
    def seekBy(self, delta: float) -> None:
        self._command("seek_by", {"delta": float(delta)})

    @Slot(float)
    def setVolume(self, value: float) -> None:
        self._command("volume", {"value": float(value)})

    @Slot(float)
    def adjustVolume(self, delta: float) -> None:
        self._command("volume_by", {"delta": delta})

    @Slot()
    def toggleMute(self) -> None:
        self._command("mute_toggle")

    @Slot(int)
    def selectAudio(self, track_id: int) -> None:
        self._remember_selected("audio", track_id)
        self._command("audio", {"id": int(track_id)})

    @Slot(str)
    def selectSubtitle(self, raw_id: str) -> None:
        text = str(raw_id)
        self._remember_selected("sub", text)
        if text in ("no", "off", "", "0"):
            self._command("subtitle", {"id": "no"})
        else:
            try:
                track_id = int(text)
            except ValueError:
                return
            self._command("subtitle", {"id": track_id})

    @Slot()
    def toggleSubtitles(self) -> None:
        self._command("subtitles_toggle")

    @Slot(str)
    def playerAction(self, command: str) -> None:
        if command in ("blur", "night", "sleep"):
            self._command(command)

    @Slot()
    def skipAccept(self) -> None:
        self._command("skip_accept")

    @Slot()
    def skipCancel(self) -> None:
        self._command("skip_cancel")

    @Slot()
    def nextEpisode(self) -> None:
        self._command("next_episode")
        self._schedule_library_reload(700)

    @staticmethod
    def _same_path(first: str, second: str) -> bool:
        first = str(first or "")
        second = str(second or "")
        if not first or not second:
            return first == second
        return os.path.normcase(os.path.normpath(first)) == os.path.normcase(os.path.normpath(second))

    def _playing_path(self) -> str:
        raw = self._player_raw
        if not raw.get("running") or raw.get("idle"):
            return ""
        path = raw.get("path")
        if not isinstance(path, str) or not path or "://" in path:
            return ""
        return path

    @Slot()
    def shutdown(self) -> None:
        """Закрываем встроенный плеер. От внешнего mpv только отключаемся."""
        if self._closing:
            return
        self._closing = True
        self._recommendations.shutdown()
        with self._media_title_lock:
            self._media_title_seq += 1
            self._media_title_pending = None
        try:
            self.journal.flush()
        except Exception:
            self.logger.exception("Cannot save session")
        self._pending_commands.clear()
        if self._reload_timer is not None:
            self._reload_timer.stop()
        try:
            if self._timer is not None:
                self._timer.stop()
            self.player_manager.shutdown(terminate=False)
        except Exception:  # noqa: BLE001
            pass

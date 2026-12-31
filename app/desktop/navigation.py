"""Page transitions, title selection, headings and tracker actions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlencode

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

import viewmodel as vm
from desktop import NavigationState, ViewState, WindowContext, WindowEvents
from i18n import tr
from media import normalize_key

if TYPE_CHECKING:
    from desktop.status import StatusController
    from history.controller import HistoryController
    from library.presentation import CatalogPresenter
    from playback.presentation import PlayerPresenter

LIST_PAGES = ("continue", "series", "anime", "movie", "library")
PAGE_HEADERS = {
    "settings": ("Настройки", "Изменения сохраняются на этом устройстве"),
    "storage": ("Хранилище", "Размер видео в доступных папках библиотеки"),
    "calendar": ("Календарь релизов", "Даты выхода серий по данным TMDB"),
    "backlog": ("На потом", "Сохранённые фильмы, сериалы и аниме"),
    "history": ("История просмотра", "По дням · первый запуск и общее время просмотра"),
    "stats": ("Статистика", "Время просмотра без пауз и перемоток"),
    "status": ("Статус и кэш", "Библиотека, доступность API, постеры и таймкоды Intro Skip"),
}
NAV_PAGES = (*LIST_PAGES, "player", *PAGE_HEADERS)
VALID_PAGES = NAV_PAGES + ("show", )

@dataclass(frozen=True)
class Visit:
    page: str
    search: str
    show_id: str = ""
    origin: str = ""

    @classmethod
    def capture(cls, location: NavigationState) -> Visit:
        if location.page == "show":
            return cls(location.page, location.search, location.selected_id, location.return_page)
        return cls(location.page, location.search)

@dataclass(eq=False)
class Navigator:
    events: WindowEvents
    location: NavigationState

    def __post_init__(self) -> None:
        self.visits = [Visit.capture(self.location)]
        self.index = 0

    def record_visit(self) -> None:
        visit = Visit.capture(self.location)
        current = self.visits[self.index]
        if visit == current:
            return
        del self.visits[self.index + 1:]
        # Editing the query on one page should not add a visit per keystroke.
        if (visit.page, visit.show_id) == (current.page, current.show_id):
            self.visits[self.index] = visit
        else:
            self.visits.append(visit)
            self.index += 1

    def change_page(self, page: str) -> None:
        if page not in VALID_PAGES:
            page = "continue"
        if page != "storage":
            self.cancel_deletion()
        old_page = self.location.page
        old_nav = self.location.nav_section
        self.location.page = page
        if page in NAV_PAGES:
            self.location.nav_section = page
        elif page == "show":
            self.location.nav_section = (self.location.return_page if self.location.return_page in NAV_PAGES else "")
        self.record_visit()
        if page != old_page:
            self.events.page_changed.emit()
        if self.location.nav_section != old_nav:
            self.events.nav_section_changed.emit()

    def leave_show(self) -> None:
        self.location.selected_id = ""
        self.location.selected_view = None
        self.events.selected_show_changed.emit()

    def cancel_deletion(self):
        self.location.pending_deletion = None

def show_header(selected):
    if not selected:
        return tr("Сериал"), ""
    title = selected.get("displayTitle") or selected.get("folder") or tr("Сериал")
    original = str(selected.get("originalTitle") or "").strip()
    year = str(selected.get("yearText") or "").strip()
    parts = [selected.get("kindLabel") or tr("Сериал"), original if original != title else "", year]
    return title, " · ".join(filter(None, parts))

def player_header(player):
    title = tr("Сейчас в плеере")
    current = player.get("current")
    if player.get("playerState") == "playing" and current:
        show = str(current.get("showTitle") or "").strip()
        sub = str(current.get("subtitle") or "").strip()
        if not sub:
            sub = str(current.get("filename") or "").strip()
        subtitle = f"{show} · {sub}".strip(" ·") if sub and sub != show else show
    elif player.get("running"):
        subtitle = tr("mpv запущен, файл не открыт")
    else:
        subtitle = tr("mpv не запущен")
    return title, subtitle

@dataclass(eq=False)
class Headings:
    state: ViewState
    events: WindowEvents

    def refresh(self, force: bool = False) -> None:
        location, catalog = self.state.location, self.state.catalog
        page = location.page
        built = catalog.snapshot
        total = len(catalog.all_cards)
        visible = len(catalog.visible_cards)
        if page in PAGE_HEADERS:
            title, subtitle = map(tr, PAGE_HEADERS[page])
        elif page == "continue":
            title = tr("Продолжить просмотр")
            if built is not None:
                subtitle = tr("Начато: {} · В библиотеке: {}").format(len(catalog.continue_cards), total)
            elif self.state.scan.library_error and not self.state.scan.loading:
                subtitle = tr("Ошибка загрузки библиотеки")
            else:
                subtitle = tr("Загрузка библиотеки…")
        elif page in ("library", "anime", "series"):
            title = tr({"series": "Сериалы", "anime": "Аниме", "library": "Вся библиотека"}[page])
            if query := location.search.strip():
                subtitle = tr("Поиск «{}» · найдено {}").format(query, visible)
            elif page == "library":
                subtitle = tr("В библиотеке: {}  ·  Видеофайлов: {}").format(total,
                                                                             built["episode_count"] if built else 0)
            else:
                count = catalog.counts[page]
                episodes = sum(card["episodeCount"] for card in catalog.all_cards if card["kind"] == page)
                subtitle = tr("{} {} · {} {} в библиотеке").format(
                    count, vm.plural(count, tr("сериал"), tr("сериала"), tr("сериалов")), episodes,
                    vm.plural(episodes, tr("серия"), tr("серии"), tr("серий")))
        elif page == "movie":
            title, subtitle = tr("Фильмы"), tr("В библиотеке: {}").format(catalog.counts["movie"])
        elif page == "show":
            title, subtitle = show_header(location.selected_view)
        elif page == "player":
            title, subtitle = player_header(self.state.session.view)
        else:
            title, subtitle = location.header_title, location.header_subtitle
        if location.selected_filters and page in ("series", "anime", "movie", "library"):
            subtitle = tr("Найдено: {}").format(visible)
        if force or title != location.header_title or subtitle != location.header_subtitle:
            location.header_title = title
            location.header_subtitle = subtitle
            self.events.header_changed.emit()

@dataclass(eq=False)
class NavigationController:
    state: ViewState
    window: WindowContext
    views: CatalogPresenter
    history_actions: HistoryController
    now_playing: PlayerPresenter
    status_page: StatusController

    def navigate(self, page: str, search: str = "") -> None:
        if page not in NAV_PAGES:
            return
        if page == "backlog":
            self.views.backlog.refresh_backlog()
        if page in ("history", "stats"):
            self.history_actions.refresh()
        self._set_query(search)
        if page in LIST_PAGES:
            self.state.location.return_page = page
        if page == "player":
            if self.state.location.selected_id or self.state.location.selected_view:
                self.views.pages.leave_show()
        elif self.state.location.page == "show":
            self.views.pages.leave_show()
        self._show_page(page)

    def go_back(self) -> None:
        target = self.state.location.return_page
        pages = self.views.pages
        if pages.index and pages.visits[pages.index - 1].page == target:
            self.visit_history(False)
            return
        self.views.pages.leave_show()
        self._show_page(target if target in NAV_PAGES else "continue")

    def visit_history(self, forward: bool) -> None:
        if self.state.session.busy:
            return
        pages = self.views.pages
        step = 1 if forward else -1
        index = pages.index + step
        while 0 <= index < len(pages.visits):
            visit = pages.visits[index]
            if visit.page == "show" and visit.show_id not in self.state.catalog.cards:
                index += step
                continue
            # Select the destination before change_page so replay preserves the forward path.
            pages.index = index
            if visit.page == "show":
                self._set_query(visit.search)
                self._select(visit.show_id, visit.origin)
            else:
                self.navigate(visit.page, visit.search)
            return

    def _show_page(self, page: str) -> None:
        self.views.pages.change_page(page)
        if page in LIST_PAGES:
            self.views.grid.refresh()
        elif page == "player":
            self.now_playing.sync()
        elif page == "status":
            self.status_page.refresh()
        self.views.headings.refresh()

    def open_show(self, show_id: str) -> None:
        self._select(show_id, self.state.location.page)

    def open_current_show(self) -> None:
        current = self.state.session.view.get("current")
        if current and (show_id := current.get("showId")):
            self._select(show_id, "player")

    def _select(self, show_id: str, origin: str) -> None:
        view = self.state.catalog.cards.get(show_id)
        if not view:
            return
        location = self.state.location
        if origin in NAV_PAGES:
            location.return_page = origin
        location.selected_id = show_id
        location.selected_view = view
        self.window.events.selected_show_changed.emit()
        self.views.pages.change_page("show")
        self.views.headings.refresh()
        raw = self.state.catalog.shows.get(show_id)
        if raw:
            self.views.lookups.request_show_ratings(raw)

    def _set_query(self, text: str) -> None:
        if text != self.state.location.search:
            self.state.location.search = text
            self.window.events.search_changed.emit()

    def set_search(self, text: str) -> None:
        text = str(text or "")
        if text == self.state.location.search:
            return
        self._set_query(text)
        if text.strip() and self.state.location.page not in ("library", "movie"):
            self.state.location.return_page = "library"
            self.views.pages.leave_show()
            self.views.pages.change_page("library")
        else:
            self.views.pages.record_visit()
        if self.state.location.page in LIST_PAGES:
            self.views.grid.refresh()
        self.views.headings.refresh()

    def clear_search(self) -> None:
        self.set_search("")

    def open_tracker_url(self, url: str) -> bool:
        try:
            opened = open_url(url)
        except (OSError, RuntimeError, TypeError):
            self.window.logger.exception("cannot open tracker search in browser")
            opened = False
        if not opened:
            self.window.events.toast.emit(tr("Не удалось открыть браузер"), "error")
        return bool(opened)

    def open_tracker_search(self, tracker: str, query: str) -> bool:
        """Open a search for the query or the search form when empty."""
        if tracker not in TRACKERS:
            return False
        url, parameter = TRACKERS[tracker]
        if text := clean_query(query):
            url += "?" + urlencode({parameter: text})
        return self.open_tracker_url(url)

    def open_tracker_for_show(self, tracker: str, show_id: str) -> bool:
        """Search for the resolved movie, series or anime title."""
        view = self.state.catalog.cards.get(str(show_id or ""))
        query = (view.get("displayTitle") or view.get("originalTitle") or view.get("folder")) if view else ""
        return self.open_tracker_search(tracker, str(query or ""))

    def open_tracker_for_current(self, tracker: str) -> bool:
        current = self.state.session.view.get("current")
        if not current:
            return self.open_tracker_search(tracker, "")
        if (key := current.get("showId")) and key in self.state.catalog.cards:
            return self.open_tracker_for_show(tracker, key)
        show, episode = current.get("showTitle"), current.get("episodeTitle")
        if current.get("inLibrary"):
            return self.open_tracker_search(tracker, show or episode or "")
        query = "" if "://" in str(current.get("path")) else episode or show or ""
        return self.open_tracker_search(tracker, query)

    def reveal_episode(self, path):
        key = normalize_key(path)
        self.state.catalog.revealed.symmetric_difference_update({key})
        self.window.events.selected_show_changed.emit()
        self.now_playing.refresh()

TRACKERS = {
    "piratebay": ("https://thepiratebay.org/search.php", "q"),
    "rutracker": ("https://rutracker.org/forum/tracker.php", "nm"),
}
MAX_QUERY_LENGTH = 200

def clean_query(value: object) -> str:
    """Normalize whitespace and bound the query length."""
    text = str(value or "").replace("\x00", " ")
    if "://" in text or "\\" in text or text.startswith("/"):
        return ""
    return " ".join(text.split())[:MAX_QUERY_LENGTH].strip()

def open_url(url: str) -> bool:
    """Open the link in the default browser."""
    try:
        return bool(QDesktopServices.openUrl(QUrl(url)))
    except (RuntimeError, TypeError):
        return False

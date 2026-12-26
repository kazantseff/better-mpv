"""Page transitions, title selection, headings and tracker actions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import links
import viewmodel as vm
from desktop.state import NavigationState, ViewState, WindowContext, WindowEvents
from i18n import tr
from media import normalize_key

if TYPE_CHECKING:
    from desktop.status import StatusController
    from history.controller import HistoryController
    from library.presentation import LibraryGrid
    from metadata.requests import MetadataRequests
    from playback.presentation import PlayerPresenter
    from recommendations.backlog import BacklogController


LIST_PAGES = ("continue", "series", "anime", "movie", "library")
NAV_PAGES = LIST_PAGES + (
    "player",
    "status",
    "history",
    "stats",
    "storage",
    "settings",
    "backlog",
    "calendar",
)
VALID_PAGES = NAV_PAGES + ("show",)


@dataclass(eq=False)
class Navigator:
    events: WindowEvents
    location: NavigationState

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
            self.location.nav_section = (
                self.location.return_page if self.location.return_page in NAV_PAGES else ""
            )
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
    if selected:
        title = selected.get("displayTitle") or selected.get("folder") or tr("Сериал")
        parts = [selected.get("kindLabel") or tr("Сериал")]
        original = str(selected.get("originalTitle") or "").strip()
        if original and original != title:
            parts.append(original)
        year = str(selected.get("yearText") or "").strip()
        if year:
            parts.append(year)
        subtitle = " · ".join(part for part in parts if part)
    else:
        title = tr("Сериал")
        subtitle = ""
    return title, subtitle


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
        location = self.state.location
        catalog = self.state.catalog
        page = location.page
        title = location.header_title
        subtitle = location.header_subtitle
        built = catalog.snapshot
        views = catalog.all_cards
        total = len(views)
        episodes = built["episode_count"] if built else 0
        if page in ("series", "anime"):
            episodes = sum(card["episodeCount"] for card in views if card["kind"] == page)

        if page == "continue":
            title = tr("Продолжить просмотр")
            if built is None:
                subtitle = tr("Загрузка библиотеки…")
                if self.state.scan.library_error and not self.state.scan.loading:
                    subtitle = tr("Ошибка загрузки библиотеки")
            else:
                continue_count = len(catalog.continue_cards)
                subtitle = tr("Начато: {} · В библиотеке: {}").format(continue_count, total)
        elif page in ("series", "anime"):
            title = tr("Сериалы") if page == "series" else tr("Аниме")
            query = location.search.strip()
            if query:
                subtitle = tr("Поиск «{}» · найдено {}").format(query, len(catalog.visible_cards))
            else:
                subtitle = tr("{} {} · {} {} в библиотеке").format(
                    catalog.counts[page],
                    vm.plural(
                        catalog.counts[page],
                        tr("сериал"),
                        tr("сериала"),
                        tr("сериалов"),
                    ),
                    episodes,
                    vm.plural(episodes, tr("серия"), tr("серии"), tr("серий")),
                )
        elif page == "movie":
            title, subtitle = tr("Фильмы"), tr("В библиотеке: {}").format(catalog.counts["movie"])
        elif page == "settings":
            title, subtitle = tr("Настройки"), tr("Изменения сохраняются на этом устройстве")
        elif page == "storage":
            title, subtitle = tr("Хранилище"), tr("Размер видео в доступных папках библиотеки")
        elif page == "library":
            title = tr("Вся библиотека")
            query = location.search.strip()
            if query:
                subtitle = tr("Поиск «{}» · найдено {}").format(query, len(catalog.visible_cards))
            else:
                subtitle = tr("В библиотеке: {}  ·  Видеофайлов: {}").format(total, episodes)
        elif page == "calendar":
            title, subtitle = tr("Календарь релизов"), tr("Даты выхода серий по данным TMDB")
        elif page == "backlog":
            title, subtitle = tr("На потом"), tr("Сохранённые фильмы, сериалы и аниме")
        elif page == "history":
            title, subtitle = tr("История просмотра"), tr("По дням · первый запуск и общее время просмотра")
        elif page == "stats":
            title, subtitle = tr("Статистика"), tr("Время просмотра без пауз и перемоток")
        elif page == "show":
            title, subtitle = show_header(location.selected_view or {})
        elif page == "player":
            title, subtitle = player_header(self.state.session.view)
        elif page == "status":
            title = tr("Статус и кэш")
            subtitle = tr("Библиотека, доступность API, постеры и таймкоды Intro Skip")

        if location.selected_filters and page in (
            "series",
            "anime",
            "movie",
            "library",
        ):
            subtitle = tr("Найдено: {}").format(len(catalog.visible_cards))
        if force or title != location.header_title or subtitle != location.header_subtitle:
            location.header_title = title
            location.header_subtitle = subtitle
            self.events.header_changed.emit()


@dataclass(eq=False)
class NavigationController:
    state: ViewState
    window: WindowContext
    grid: LibraryGrid
    headings: Headings
    history_actions: HistoryController
    lookups: MetadataRequests
    now_playing: PlayerPresenter
    pages: Navigator
    backlog: BacklogController
    status_page: StatusController

    def navigate(self, page: str) -> None:
        if page not in NAV_PAGES:
            return
        if page == "backlog":
            self.backlog.refresh_backlog()
        if page in ("history", "stats"):
            self.history_actions.refresh()
        if self.state.location.search:
            self.state.location.search = ""
            self.window.events.search_changed.emit()
        if page in LIST_PAGES:
            self.state.location.return_page = page
        if page == "player":
            if self.state.location.selected_id or self.state.location.selected_view:
                self.pages.leave_show()
        elif self.state.location.page == "show":
            self.pages.leave_show()
        self._show_page(page)

    def go_back(self) -> None:
        target = self.state.location.return_page
        self.pages.leave_show()
        self._show_page(target if target in NAV_PAGES else "continue")

    def _show_page(self, page: str) -> None:
        self.pages.change_page(page)
        if page in LIST_PAGES:
            self.grid.refresh()
        elif page == "player":
            self.now_playing.sync()
        elif page == "status":
            self.status_page.refresh()
        self.headings.refresh()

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
        self.pages.change_page("show")
        self.headings.refresh()
        raw = self.state.catalog.shows.get(show_id)
        if raw:
            self.lookups.request_show_ratings(show_id, self.lookups.preferred_season(raw))

    def set_search(self, text: str) -> None:
        text = str(text or "")
        if text == self.state.location.search:
            return
        self.state.location.search = text
        self.window.events.search_changed.emit()
        if text.strip() and self.state.location.page not in ("library", "movie"):
            self.state.location.return_page = "library"
            self.pages.leave_show()
            self.pages.change_page("library")
        if self.state.location.page in LIST_PAGES:
            self.grid.refresh()
        self.headings.refresh()

    def clear_search(self) -> None:
        self.set_search("")

    def open_tracker_url(self, url: str) -> bool:
        try:
            opened = links.open_url(url)
        except (OSError, RuntimeError, TypeError):
            self.window.logger.exception("cannot open tracker search in browser")
            opened = False
        if not opened:
            self.window.events.toast.emit(tr("Не удалось открыть браузер"), "error")
        return bool(opened)

    def open_tracker_search(self, query: str) -> bool:
        """Open a search for the query or the search form when empty."""
        return self.open_tracker_url(links.tracker_search_url(query))

    def open_tracker_for_show(self, show_id: str) -> bool:
        """Search for the resolved movie, series or anime title."""
        view = self.state.catalog.cards.get(str(show_id or ""))
        query = ""
        if isinstance(view, dict):
            query = str(view.get("displayTitle") or view.get("originalTitle") or view.get("folder") or "")
        if not links.clean_query(query):
            return self.open_tracker_search("")
        return self.open_tracker_search(query)

    def open_tracker_for_current(self) -> bool:
        """Search for the current player item by title."""
        current = self.state.session.view.get("current")
        show_id = current.get("showId") if isinstance(current, dict) else ""
        if show_id and show_id in self.state.catalog.cards:
            return self.open_tracker_for_show(show_id)
        query = ""
        if isinstance(current, dict) and current.get("inLibrary"):
            query = str(current.get("showTitle") or current.get("episodeTitle") or "")
        elif isinstance(current, dict) and "://" not in str(current.get("path") or ""):
            query = str(current.get("episodeTitle") or current.get("showTitle") or "")
        if "://" in query:
            query = ""
        return self.open_tracker_search(query)

    def reveal_episode(self, path):
        key = normalize_key(path)
        self.state.catalog.revealed.symmetric_difference_update({key})
        self.window.events.selected_show_changed.emit()
        self.now_playing.refresh()

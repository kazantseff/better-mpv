"""Open titles, navigate history and dispatch explicit tracker searches."""

from __future__ import annotations

from dataclasses import dataclass

import links
from desktop.pages import LIST_PAGES, NAV_PAGES, Headings, Navigator
from desktop.state import ViewState, WindowContext
from desktop.status import StatusController
from history.controller import HistoryController
from i18n import tr
from library.grid import LibraryGrid
from media import normalize_key
from metadata.requests import MetadataRequests
from playback.presentation import PlayerPresenter
from recommendations.backlog import BacklogController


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

"""Open titles, navigate history and dispatch explicit tracker searches."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import links
from desktop.events import WindowEvents
from desktop.headings import Headings
from desktop.pages import LIST_PAGES, NAV_PAGES, Navigator
from desktop.state import CatalogState, NavigationState, PlaybackSession
from desktop.status import StatusController
from history.controller import HistoryController
from i18n import tr
from journal import Journal
from library.grid import LibraryGrid
from media import normalize_key
from metadata.requests import MetadataRequests
from playback.presentation import PlayerPresenter
from recommendations import Recommendations


@dataclass(eq=False, kw_only=True)
class NavigationController:
    catalog: CatalogState
    events: WindowEvents
    grid: LibraryGrid
    headings: Headings
    history_actions: HistoryController
    journal: Journal
    location: NavigationState
    logger: logging.Logger
    lookups: MetadataRequests
    now_playing: PlayerPresenter
    pages: Navigator
    recommendations: Recommendations
    session: PlaybackSession
    status_page: StatusController

    def navigate(self, page: str) -> None:
        if page not in NAV_PAGES:
            return
        if page == "backlog":
            self.recommendations.backlog_store.refresh_backlog()
        if page in ("history", "stats"):
            if self.journal.flush():
                self.events.activity_changed.emit()
            self.history_actions.ingest()
        if self.location.search:
            self.location.search = ""
            self.events.search_changed.emit()
        if page in LIST_PAGES:
            self.location.return_page = page
        if page == "player":
            if self.location.selected_id or self.location.selected_view:
                self.location.selected_id = ""
                self.location.selected_view = None
                self.events.selected_show_changed.emit()
        elif self.location.page == "show":
            self.pages.leave_show()
        self.pages.change_page(page)
        if page in LIST_PAGES:
            self.grid.refresh()
        if page == "player":
            self.now_playing.sync()
        if page == "status":
            self.status_page.refresh()
        self.headings.refresh()

    def go_back(self) -> None:
        target = self.location.return_page
        if target not in NAV_PAGES:
            target = "continue"
        self.location.selected_id = ""
        self.location.selected_view = None
        self.events.selected_show_changed.emit()
        self.pages.change_page(target)
        if target in LIST_PAGES:
            self.grid.refresh()
        if target == "status":
            self.status_page.refresh()
        if target == "player":
            self.now_playing.sync()
        self.headings.refresh()

    def open_show(self, show_id: str) -> None:
        view = self.catalog.cards.get(show_id)
        if not view:
            return
        if self.location.page in NAV_PAGES:
            self.location.return_page = self.location.page
        self.location.selected_id = show_id
        self.location.selected_view = view
        self.events.selected_show_changed.emit()
        self.pages.change_page("show")
        self.headings.refresh()
        raw = self.catalog.shows.get(show_id)
        if raw:
            self.lookups.request_show_ratings(show_id, self.lookups.preferred_season(raw))

    def open_current_show(self) -> None:
        current = self.session.view.get("current")
        show_id = current.get("showId") if current else ""
        if not show_id or show_id not in self.catalog.cards:
            return
        self.location.return_page = "player"
        self.location.selected_id = show_id
        self.location.selected_view = self.catalog.cards[show_id]
        self.events.selected_show_changed.emit()
        self.pages.change_page("show")
        self.headings.refresh()
        raw = self.catalog.shows.get(show_id)
        if raw:
            self.lookups.request_show_ratings(show_id, self.lookups.preferred_season(raw))

    def set_search(self, text: str) -> None:
        text = str(text or "")
        if text == self.location.search:
            return
        self.location.search = text
        self.events.search_changed.emit()
        if text.strip() and self.location.page not in ("library", "movie"):
            self.location.return_page = "library"
            self.location.selected_id = ""
            self.location.selected_view = None
            self.events.selected_show_changed.emit()
            self.pages.change_page("library")
        if self.location.page in LIST_PAGES:
            self.grid.refresh()
        self.headings.refresh()

    def clear_search(self) -> None:
        if not self.location.search:
            return
        self.location.search = ""
        self.events.search_changed.emit()
        if self.location.page in LIST_PAGES:
            self.grid.refresh()
        self.headings.refresh()

    def open_tracker_url(self, url: str) -> bool:
        try:
            opened = links.open_url(url)
        except (OSError, RuntimeError, TypeError):
            self.logger.exception("cannot open tracker search in browser")
            opened = False
        if not opened:
            self.events.toast.emit(tr("Не удалось открыть браузер"), "error")
        return bool(opened)

    def open_tracker_search(self, query: str) -> bool:
        """Open a search for the query or the search form when empty."""
        return self.open_tracker_url(links.tracker_search_url(query))

    def open_tracker_for_show(self, show_id: str) -> bool:
        """Search for the resolved movie, series or anime title."""
        view = self.catalog.cards.get(str(show_id or ""))
        query = ""
        if isinstance(view, dict):
            query = str(view.get("displayTitle") or view.get("originalTitle") or view.get("folder") or "")
        if not links.clean_query(query):
            return self.open_tracker_search("")
        return self.open_tracker_search(query)

    def open_tracker_for_current(self) -> bool:
        """Search for the current player item by title."""
        current = self.session.view.get("current") or {}
        show_id = current.get("showId") if isinstance(current, dict) else ""
        if show_id and show_id in self.catalog.cards:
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
        self.catalog.revealed.symmetric_difference_update({key})
        self.events.selected_show_changed.emit()
        self.now_playing.refresh()

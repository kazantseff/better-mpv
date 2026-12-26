"""Rebuild changed show cards and publish a coherent catalog."""

from __future__ import annotations

from dataclasses import dataclass

import viewmodel as vm
from desktop.events import WindowEvents
from desktop.pages import LIST_PAGES, Headings, Navigator
from desktop.state import ViewState
from library.grid import LibraryGrid
from library.models import CatalogSnapshot, LibraryShow
from recommendations.backlog import BacklogController
from tmdb import MetadataService
from views.models import ShowView


@dataclass(eq=False)
class CatalogPresenter:
    state: ViewState
    events: WindowEvents
    grid: LibraryGrid
    headings: Headings
    pages: Navigator
    backlog: BacklogController
    tmdb: MetadataService

    def __post_init__(self) -> None:
        self.view_sources: dict[str, LibraryShow] = {}
        self.view_generation = -1
        self.published_revisions = self.tmdb.revisions()

    def updated_cards(self, built: CatalogSnapshot, generation: int) -> list[ShowView]:
        # Workers read one complete, published snapshot.
        sources, views = self.view_sources, self.state.catalog.cards
        same_meta = self.view_generation == generation
        epoch, revisions = self.tmdb.revisions()
        old_epoch, old_revisions = self.published_revisions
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

    def rebuild(self) -> None:
        if self.state.catalog.snapshot is None:
            return
        if self.view_sources and (self.state.scan.views_pending or self.state.scan.asynchronous):
            self.publish(self.updated_cards(self.state.catalog.snapshot, self.tmdb.generation))
            return
        views = [
            vm.build_show_view(show, self.tmdb) for show in self.state.catalog.snapshot.get("shows") or []
        ]
        self.publish(views)

    def publish(self, views: list[ShowView]) -> None:
        self.state.scan.views_pending = False
        storage_dirty = (
            self.view_generation != self.state.scan.metadata_generation
            or self.state.catalog.storage_revision != self.state.catalog.revision
        )
        self.state.catalog.storage_revision = self.state.catalog.revision
        self.view_sources = self.state.catalog.shows
        self.view_generation = self.state.scan.metadata_generation
        if self.tmdb.generation == self.view_generation:
            self.published_revisions = self.tmdb.revisions()
        if len(views) == len(self.state.catalog.all_cards) and all(
            updated_card is previous_card
            for updated_card, previous_card in zip(views, self.state.catalog.all_cards)
        ):
            self.headings.refresh()
            return
        refresh_history = self.state.location.page == "history" and (
            self.state.catalog.cards.keys() != self.state.catalog.shows.keys()
            or any(
                self.state.catalog.cards[card["id"]]["posterUrl"] != card["posterUrl"]
                or self.state.catalog.cards[card["id"]]["displayTitle"] != card["displayTitle"]
                for card in views
            )
        )
        self.state.catalog.all_cards = views
        facets = dict(
            genre=sorted({genre_name for card in views for genre_name in card["genres"]}),
            year=sorted({card["yearText"] for card in views if card["yearText"]}, reverse=True),
        )
        if self.state.catalog.available_filters != facets:
            self.state.catalog.available_filters = facets
            self.events.filters_changed.emit()
        self.state.catalog.cards = {view["id"]: view for view in views}
        self.backlog.sync_library()
        if storage_dirty:
            self.events.storage_changed.emit()
        if refresh_history:
            self.events.activity_changed.emit()
        self.state.catalog.continue_cards = [
            view for view in views if self.state.catalog.shows[view["id"]]["can_continue"]
        ]
        self.events.continue_shows_changed.emit()

        series_count = sum(1 for view in views if view.get("kind") == "series")
        anime_count = sum(1 for view in views if view.get("kind") == "anime")
        counts = {
            "continue": len(self.state.catalog.continue_cards),
            "series": series_count,
            "anime": anime_count,
            "movie": sum(1 for view in views if view.get("kind") == "movie"),
            "missing": {
                kind: sum(1 for card in views if card.get("missing") and kind in ("library", card["kind"]))
                for kind in ("library", "movie", "series", "anime")
            },
            "all": len(views),
        }
        if counts != self.state.catalog.counts:
            self.state.catalog.counts = counts
            self.events.counts_changed.emit()

        if self.state.location.selected_id:
            selected = self.state.catalog.cards.get(self.state.location.selected_id)
            self.state.location.selected_view = selected
            if not selected and self.state.location.page == "show":
                # Return to the list if the selected show disappeared.
                target = (
                    self.state.location.return_page
                    if self.state.location.return_page
                    in LIST_PAGES + ("player", "history", "stats", "storage")
                    else "continue"
                )
                self.state.location.selected_id = ""
                self.pages.change_page(target)
            self.events.selected_show_changed.emit()

        self.grid.refresh()
        self.headings.refresh()

    def invalidate(self) -> None:
        self.view_sources = {}

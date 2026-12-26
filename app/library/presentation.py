"""Build, filter and publish library cards and Qt rows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, Qt

import viewmodel as vm
from desktop.navigation import LIST_PAGES, Headings, Navigator
from desktop.state import CatalogState, NavigationState, ViewState, WindowEvents
from i18n import tr
from library.models import CatalogSnapshot, LibraryShow
from media import normalize_key
from personal import Preferences
from recommendations.backlog import BacklogController
from tmdb import MetadataService
from views.models import ShowView


@dataclass(eq=False)
class CardPresenter:
    catalog: CatalogState
    location: NavigationState
    preferences: Preferences

    @property
    def library_rows(self) -> QObject:
        return self.catalog.rows

    @property
    def library_size(self) -> int:
        return len(self.catalog.visible_cards)

    def library_card(self, index: int) -> dict[str, Any]:
        return card_at(self.catalog.visible_cards, index)

    @property
    def latest_card(self) -> dict[str, Any]:
        return card_at(self.catalog.continue_cards, 0)

    def continue_card(self, index: int) -> dict[str, Any]:
        return card_at(self.catalog.continue_cards, index)

    @property
    def selected_overview(self) -> dict[str, Any]:
        show: dict[str, Any] = dict(self.location.selected_view) if self.location.selected_view else {}
        if show:
            seasons = []
            for item in show["seasons"]:
                season = dict(item)
                season["rowCount"] = len(season.pop("episodes"))
                seasons.append(season)
            show["seasons"] = seasons
        return show

    def selected_episode(self, season_index: int, index: int) -> dict[str, Any]:
        seasons = self.location.selected_view["seasons"] if self.location.selected_view else []
        if not 0 <= season_index < len(seasons):
            return {}
        episodes = seasons[season_index]["episodes"]
        return self.display_episode(episodes[index]) if 0 <= index < len(episodes) else {}

    def display_episode(self, episode):
        if not self.preferences.features["spoilers"] or episode.get("finished"):
            return episode
        if normalize_key(episode["path"]) in self.catalog.revealed:
            return dict(episode, revealed=True)
        return dict(
            episode,
            concealed=True,
            episodeTitle="",
            filename="",
            stillUrl="",
            hasRating=False,
            ratingText="",
            ratingVotes=0,
            rating=0,
            ratingSource="",
        )


def card_at(views: list[ShowView], index: int) -> dict[str, Any]:
    if not 0 <= index < len(views):
        return {}
    card = dict(views[index])
    card.pop("seasons", None)
    return card


class LibraryRows(QAbstractListModel):
    """Expose stable grid positions and let Qt request cards on demand."""

    CardRole = int(Qt.ItemDataRole.UserRole) + 1

    def __init__(self, parent: QObject):
        super().__init__(parent)
        self._rows: list[ShowView] = []

    def roleNames(self):
        return {self.CardRole: b"showCard"}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role == self.CardRole and index.isValid():
            return card_at(self._rows, index.row())
        return None

    def update_rows(self, rows: list[ShowView]) -> None:
        before, after = len(self._rows), len(rows)
        changed = [
            i
            for i, (previous_card, updated_card) in enumerate(zip(self._rows, rows))
            if updated_card is not previous_card
        ]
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


@dataclass(eq=False)
class LibraryGrid:
    catalog: CatalogState
    events: WindowEvents
    headings: Headings
    location: NavigationState
    preferences: Preferences

    def refresh(self) -> None:
        kind = self.location.page if self.location.page in ("series", "anime", "movie") else "all"
        views = self.catalog.all_cards
        if kind != "all":
            views = [card for card in views if card.get("kind") == kind]
        query = self.location.search.strip().lower()
        if query:
            tokens = query.split()
            filtered = []
            for view in views:
                hay = " ".join(
                    [
                        str(view.get("displayTitle") or ""),
                        str(view.get("folder") or ""),
                        str(view.get("originalTitle") or ""),
                        view["kindLabel"],
                    ]
                ).lower()
                if all(token in hay for token in tokens):
                    filtered.append(view)
            views = filtered
        views = self.filter_library(views)
        views = sorted(
            views, key=lambda card: str(card.get("displayTitle") or card.get("folder") or "").casefold()
        )
        self.catalog.visible_cards = views
        self.catalog.rows.update_rows(views)
        self.events.library_shows_changed.emit()

    def filter_library(self, views):
        filters = self.location.selected_filters
        if not filters:
            return views
        group = set(self.collections.get(filters.get("collection"), []))

        def matches(view):
            status = (
                tr("Просмотрено")
                if view["watched"]
                else (tr("В процессе") if view["hasProgress"] else tr("Не начато"))
            )
            return (
                ("collection" not in filters or view["id"] in group)
                and ("status" not in filters or filters["status"] == status)
                and ("genre" not in filters or filters["genre"] in view["genres"])
                and ("year" not in filters or filters["year"] == view["yearText"])
                and ("rating" not in filters or view["rating"] >= float(filters["rating"].rstrip("+")))
            )

        return [view for view in views if matches(view)]

    def set_filter(self, field, value):
        if not field:
            self.location.selected_filters = {}
        elif field not in ("status", "genre", "year", "rating", "collection"):
            return
        elif value:
            self.location.selected_filters[field] = value
        else:
            self.location.selected_filters.pop(field, None)
        self.events.filters_changed.emit()
        self.events.filter_selection_changed.emit()
        self.refresh()
        self.headings.refresh()

    def edit_collection(self, operation, name, value):
        groups = dict(self.collections)
        value = value.strip()
        if operation in ("create", "rename"):
            if (
                not value
                or len(value) > 60
                or any(
                    collection_name.casefold() == value.casefold()
                    for collection_name in groups
                    if collection_name != name
                )
            ):
                self.events.toast.emit(tr("Введите уникальное название коллекции"), "error")
                return False
            if operation == "rename" and name not in groups:
                return False
            groups[value] = groups.pop(name) if operation == "rename" else []
        elif operation == "delete" and name in groups:
            del groups[name]
        elif operation == "toggle" and name in groups and value in self.catalog.cards:
            members = groups[name]
            groups[name] = (
                [member for member in members if member != value] if value in members else members + [value]
            )
        else:
            return False
        if not self.preferences.save("collections", groups):
            return False
        if (
            name
            and self.location.selected_filters.get("collection") == name
            and operation in ("rename", "delete")
        ):
            self.set_filter("collection", value if operation == "rename" else "")
        else:
            self.refresh()
        return True

    @property
    def collections(self):
        return self.preferences.options.get("collections", {})

    @property
    def filters(self):
        return self.location.selected_filters

    @property
    def facets(self):
        return self.catalog.available_filters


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

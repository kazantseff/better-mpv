"""Apply library filters, collections and search."""

from __future__ import annotations

from dataclasses import dataclass

from desktop.events import WindowEvents
from desktop.headings import Headings
from desktop.state import CatalogState, NavigationState
from i18n import tr
from journal import Journal
from personal import Preferences


@dataclass(eq=False, kw_only=True)
class LibraryGrid:
    catalog: CatalogState
    events: WindowEvents
    headings: Headings
    journal: Journal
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
        return self.journal.options.get("collections", {})

    @property
    def filters(self):
        return self.location.selected_filters

    @property
    def facets(self):
        return self.catalog.available_filters

"""Project individual cards and expose them lazily through the Qt row model."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, Qt

from desktop.state import CatalogState, NavigationState
from media import normalize_key
from personal import Preferences
from views.models import ShowView


@dataclass(eq=False, kw_only=True)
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

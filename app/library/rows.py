"""Lazy QML grid projection without per-card episode lists."""

from typing import Any

from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, Qt

from views.models import ShowView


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

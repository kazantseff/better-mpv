"""Backlog matching, protected storage and its Qt actions."""

import re

from PySide6.QtCore import QLockFile

from chatgpt import STORAGE_ERRORS, ProtectedFile
from i18n import tr
from tmdb import IMAGE_BASE, normalize_title


def library_matches(cards, views):
    """Match only playable, unambiguous releases. Explicitly conflicting IDs always win over names."""
    by_ref: dict[str, set[str]] = {}
    by_name: dict[tuple[str, str], list[tuple[str, int, str]]] = {}
    for view in views:
        if view.get("missing") or view.get("fileless"):
            continue
        key = view["id"]
        ref = view.get("catalogRef", "")
        if ref:
            by_ref.setdefault(ref, set()).add(key)
        folder = normalize_title(view["folder"].replace("_", " "))
        folder = re.split(r"\b(?:2160p|1080p|720p|4k|bluray|web dl|webrip)\b", folder)[0].strip()
        match = re.fullmatch(r"(.+) ((?:18|19|20|21)\d\d)", folder)
        year = view["year"] or (int(match[2]) if match else 0)
        aliases = {normalize_title(view["displayTitle"]), normalize_title(view["originalTitle"])}
        if not ref:
            aliases.add(match[1] if match else folder)
        for name in aliases - {""}:
            by_name.setdefault((view["kind"], name), []).append((key, year, ref))

    moves = []
    for card in cards:
        ref = card.get("tmdbRef", "")
        candidates = by_ref.get(ref, set())
        if not candidates:
            names = by_name.get((card["kind"], normalize_title(card["title"])), [])
            candidates = {
                key
                for key, year, other in names
                if not (ref and other) and (not card["year"] or card["year"] == year)
            }
        if len(candidates) == 1:
            moves.append((card["key"], next(iter(candidates)), card["why"]))
    return moves


class BacklogController:
    def __init__(self, *, catalog, preferences, events, changed, directory, journal):
        self.catalog = catalog
        self.preferences = preferences
        self.events = events
        self.changed = changed
        self.saved = ProtectedFile(directory, "backlog")
        self._backlog = {}
        self._reasons = {}
        self._sort = journal.options.get("backlogSort", "added")
        self.refresh_backlog()

    def lookup(self, key):
        return self._backlog.get(key)

    @property
    def backlog(self):
        cards = list(self._backlog.values())
        if self._sort == "rating":

            def rating(card):
                score = re.search(r"\d+(?:\.\d+)?", card.get("rating", ""))
                return float(score[0]) if score else -1

            cards.sort(key=rating, reverse=True)
        elif self._sort == "priority":
            cards.sort(key=lambda saved_card: saved_card.get("priority", 1), reverse=True)
        return cards

    @property
    def backlog_sort(self):
        return self._sort

    def sort_backlog(self, order):
        if order in ("added", "rating", "priority") and self.preferences.save("backlogSort", order):
            self._sort = order
            self.changed.emit()

    def set_priority(self, key, level):
        if key in self._backlog and 0 <= level <= 2:

            def change(saved):
                if key in saved:
                    saved[key]["priority"] = level

            self._change_backlog(change)

    @property
    def backlog_keys(self):
        return list(self._backlog)

    def refresh_backlog(self):
        try:
            saved = self.saved.read()
        except STORAGE_ERRORS:
            self.events.toast.emit(tr("Не удалось открыть список на потом"), "error")
            return
        self._install_backlog(saved)
        self.sync_library()

    def sync_library(self):
        if self._backlog and self.catalog.cards:
            moves = library_matches(self._backlog.values(), self.catalog.cards.values())
            if moves and not self.move_to_library(moves):
                if len(moves) == 1:
                    message = tr("Уже в библиотеке: {}").format(
                        self.catalog.cards[moves[0][1]]["displayTitle"]
                    )
                else:
                    message = tr("Перенесено из списка на потом в библиотеку: {}").format(len(moves))
                self.events.toast.emit(message, "success")

    @property
    def library_reasons(self):
        return self._reasons

    def _install_backlog(self, saved):
        reasons = saved.pop("@reasons", {})
        if self._backlog != saved or self._reasons != reasons:
            self._backlog = saved
            self._reasons = reasons
            self.changed.emit()

    def move_to_library(self, moves, *, notify=True):
        """Archive the first explanation and remove each pick in one protected write."""

        def move(saved):
            reasons = saved.setdefault("@reasons", {})
            for key, title_id, explanation in moves:
                original = saved.pop(key, {})
                why = original.get("why") or explanation
                if why:
                    reasons.setdefault(title_id, why)
            if not reasons:
                saved.pop("@reasons")

        return self._change_backlog(move, notify=notify)

    def set_saved(self, key, save, card):
        # Only persist cards produced by the recommendation parser. Never accept URLs from QML.
        if save and not card:
            return
        self._change_backlog(lambda saved: saved.setdefault(key, card) if save else saved.pop(key, None))
        if save:
            self.sync_library()

    def add_manual(self, kind, title, search_result):
        title = title.strip()
        ref = search_result.get("ref", "")
        if kind not in ("movie", "series", "anime") or not 0 < len(title) <= 200:
            return tr("Проверьте название и оценку")
        if ref and (
            not re.fullmatch(r"(movie|tv):[1-9]\d{0,9}", ref)
            or (kind != "anime" and ref.startswith("movie:") != (kind == "movie"))
        ):
            return tr("Проверьте название и оценку")
        media = ref.split(":")[0] if ref else ("movie" if kind == "movie" else "tv")
        match = re.fullmatch(r"(.+?)\s+\(((?:18|19|20|21)\d\d)\)", title)
        name, year = match.groups() if match else (title, "")
        key = f"{name.casefold()}|{year}|{media}"
        card = dict(
            key=key,
            title=name,
            year=int(year) if year else "",
            kind=kind,
            format=media,
            synopsis="",
            why="",
            poster="",
            rating="",
            url="",
            tmdbRef=ref,
        )
        if ref:
            card["url"] = "https://www.themoviedb.org/" + ref.replace(":", "/")
            score = search_result.get("rating")
            if isinstance(score, (float, int)) and 0 < score <= 10:
                card["rating"] = f"★ {score:.1f}"
            path = search_result.get("posterPath", "")
            if re.fullmatch(r"/[\w-]+\.\w+", path):
                card["poster"] = IMAGE_BASE + "/w342" + path

        def add(saved):
            if key in saved or (
                ref and any(saved_card.get("tmdbRef") == ref for saved_card in saved.values())
            ):
                return tr("Уже в списке на потом")
            saved[key] = card
            return ""

        error = self._change_backlog(add)
        if not error:
            self.sync_library()
        return error

    def _change_backlog(self, change, *, notify=True):
        lock = QLockFile(str(self.saved.path) + ".lock")
        try:
            if not lock.tryLock(100):
                raise OSError
            saved = self.saved.read()
            previous = set(saved)
            result = change(saved)
            if isinstance(result, str) and result:
                return result
            # Keep newest first, preserving order and notes when a card is saved twice.
            saved = dict(sorted(saved.items(), key=lambda item: item[0] in previous))
            self.saved.save(saved)
        except STORAGE_ERRORS:
            if notify:
                self.events.toast.emit(tr("Не удалось обновить список на потом"), "error")
            return tr("Не удалось обновить список на потом")
        finally:
            if lock.isLocked():
                lock.unlock()
        self._install_backlog(saved)
        return ""

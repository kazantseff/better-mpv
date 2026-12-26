"""Page transitions, selection and headings."""

from __future__ import annotations

from dataclasses import dataclass

import viewmodel as vm
from desktop.events import WindowEvents
from desktop.state import NavigationState, ViewState
from i18n import tr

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

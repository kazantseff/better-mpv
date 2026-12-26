"""Project current navigation and playback information into window headings."""

from __future__ import annotations

from dataclasses import dataclass

import viewmodel as vm
from desktop.events import WindowEvents
from desktop.state import CatalogState, NavigationState, PlaybackSession, ScanState
from headers import player_header, show_header
from i18n import tr


@dataclass(eq=False, kw_only=True)
class Headings:
    catalog: CatalogState
    events: WindowEvents
    location: NavigationState
    scan_state: ScanState
    session: PlaybackSession

    def refresh(self, force: bool = False) -> None:
        title = self.location.header_title
        subtitle = self.location.header_subtitle
        built = self.catalog.snapshot
        views = self.catalog.all_cards
        total = len(views)
        episodes = built["episode_count"] if built else 0
        if self.location.page in ("series", "anime"):
            episodes = sum(card["episodeCount"] for card in views if card["kind"] == self.location.page)

        if self.location.page == "continue":
            title = tr("Продолжить просмотр")
            if built is None:
                subtitle = tr("Загрузка библиотеки…")
                if self.scan_state.library_error and not self.scan_state.loading:
                    subtitle = tr("Ошибка загрузки библиотеки")
            else:
                continue_count = len(self.catalog.continue_cards)
                subtitle = tr("Начато: {} · В библиотеке: {}").format(continue_count, total)
        elif self.location.page in ("series", "anime"):
            title = tr("Сериалы") if self.location.page == "series" else tr("Аниме")
            query = self.location.search.strip()
            if query:
                subtitle = tr("Поиск «{}» · найдено {}").format(query, len(self.catalog.visible_cards))
            else:
                subtitle = tr("{} {} · {} {} в библиотеке").format(
                    self.catalog.counts[self.location.page],
                    vm.plural(
                        self.catalog.counts[self.location.page], tr("сериал"), tr("сериала"), tr("сериалов")
                    ),
                    episodes,
                    vm.plural(episodes, tr("серия"), tr("серии"), tr("серий")),
                )
        elif self.location.page == "movie":
            title, subtitle = tr("Фильмы"), tr("В библиотеке: {}").format(self.catalog.counts["movie"])
        elif self.location.page == "settings":
            title, subtitle = tr("Настройки"), tr("Изменения сохраняются на этом устройстве")
        elif self.location.page == "storage":
            title, subtitle = tr("Хранилище"), tr("Размер видео в доступных папках библиотеки")
        elif self.location.page == "library":
            title = tr("Вся библиотека")
            query = self.location.search.strip()
            if query:
                subtitle = tr("Поиск «{}» · найдено {}").format(query, len(self.catalog.visible_cards))
            else:
                subtitle = tr("В библиотеке: {}  ·  Видеофайлов: {}").format(total, episodes)
        elif self.location.page == "calendar":
            title, subtitle = tr("Календарь релизов"), tr("Даты выхода серий по данным TMDB")
        elif self.location.page == "backlog":
            title, subtitle = tr("На потом"), tr("Сохранённые фильмы, сериалы и аниме")
        elif self.location.page == "history":
            title, subtitle = tr("История просмотра"), tr("По дням · первый запуск и общее время просмотра")
        elif self.location.page == "stats":
            title, subtitle = tr("Статистика"), tr("Время просмотра без пауз и перемоток")
        elif self.location.page == "show":
            title, subtitle = show_header(self.location.selected_view or {})
        elif self.location.page == "player":
            title, subtitle = player_header(self.session.view)
        elif self.location.page == "status":
            title = tr("Статус и кэш")
            subtitle = tr("Библиотека, доступность API, постеры и таймкоды Intro Skip")

        if self.location.selected_filters and self.location.page in ("series", "anime", "movie", "library"):
            subtitle = tr("Найдено: {}").format(len(self.catalog.visible_cards))
        if force or title != self.location.header_title or subtitle != self.location.header_subtitle:
            self.location.header_title = title
            self.location.header_subtitle = subtitle
            self.events.header_changed.emit()

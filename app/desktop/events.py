"""Window signals and QML container types. Controllers receive only bound notifications."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from PySide6.QtCore import QObject, Signal, SignalInstance


class RefreshTrigger(QObject):
    requested = Signal()


@dataclass(frozen=True, slots=True)
class WindowEvents:
    page_changed: SignalInstance
    nav_section_changed: SignalInstance
    search_changed: SignalInstance
    header_changed: SignalInstance
    continue_shows_changed: SignalInstance
    library_shows_changed: SignalInstance
    storage_changed: SignalInstance
    counts_changed: SignalInstance
    selected_show_changed: SignalInstance
    status_changed: SignalInstance
    meta_changed: SignalInstance
    loading_changed: SignalInstance
    library_error_changed: SignalInstance
    busy_changed: SignalInstance
    toast: SignalInstance
    checks_finished: SignalInstance
    scan_finished: SignalInstance
    status_finished: SignalInstance
    cache_finished: SignalInstance
    roots_changed: SignalInstance
    scan_active_changed: SignalInstance
    title_suggestions: SignalInstance
    player_changed: SignalInstance
    play_finished: SignalInstance
    quit_finished: SignalInstance
    command_finished: SignalInstance
    player_panel_changed: SignalInstance
    sliders_reset: SignalInstance
    theme_changed: SignalInstance
    language_changed: SignalInstance
    options_changed: SignalInstance
    filters_changed: SignalInstance
    filter_selection_changed: SignalInstance
    activity_changed: SignalInstance
    countdown_changed: SignalInstance


# Qt accepts type names for container types. Its Python stubs only describe classes.
QVARIANT_MAP = cast(type, "QVariantMap")
QVARIANT_LIST = cast(type, "QVariantList")
QSTRING_LIST = cast(type, "QStringList")

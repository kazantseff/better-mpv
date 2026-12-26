"""Page transitions and cancellation of page-specific actions."""

from __future__ import annotations

from dataclasses import dataclass

from desktop.events import WindowEvents
from desktop.state import NavigationState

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


@dataclass(eq=False, kw_only=True)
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

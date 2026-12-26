"""Public entry points for the Qt controller and offline recommendation utilities."""

from .backlog import library_matches
from .cards import enrich, parse_cards
from .controller import Recommendations
from .profile import viewing

__all__ = ["Recommendations", "enrich", "parse_cards", "library_matches", "viewing"]

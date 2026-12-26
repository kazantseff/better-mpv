"""One immutable publication of catalog identities and playback links."""

from dataclasses import dataclass, field
from typing import TypedDict

from .models import CatalogSnapshot, Episode, LibraryShow
from .scanner import normalize_key


class PlaybackLink(TypedDict):
    show: LibraryShow
    episode: Episode
    next: Episode | None


@dataclass(frozen=True)
class CatalogIndex:
    revision: int | None = None
    shows: dict[str, LibraryShow] = field(default_factory=dict)
    playable: dict[str, PlaybackLink] = field(default_factory=dict)
    retained: dict[str, tuple[str, str]] = field(default_factory=dict)

    def update(self, catalog: CatalogSnapshot) -> "CatalogIndex":
        revision = catalog["catalog_revision"]
        shows = catalog["shows"]
        # Fileless entries can survive a scan unchanged. Only patch progress
        # within the same revision, when all playable paths are guaranteed stable.
        if self.revision == revision and self.shows.keys() == {show["id"] for show in shows}:
            changed = [show for show in shows if self.shows[show["id"]] is not show]
            if not changed:
                return self
            return CatalogIndex(
                revision,
                self.shows | {show["id"]: show for show in changed},
                self.playable | _playable(changed),
                self.retained,
            )
        retained = {
            normalize_key(episode["path"]): (show["id"], episode["label"])
            for show in shows
            for episode in show["episodes"]
            if episode.get("missing")
        }
        return CatalogIndex(revision, {show["id"]: show for show in shows}, _playable(shows), retained)


def _playable(shows: list[LibraryShow]) -> dict[str, PlaybackLink]:
    index: dict[str, PlaybackLink] = {}
    for show in shows:
        if show.get("missing"):
            continue
        episodes = [item for item in show["episodes"] if not item.get("missing")]
        for position, episode in enumerate(episodes):
            following = episodes[position + 1] if position + 1 < len(episodes) else None
            index[normalize_key(episode["path"])] = PlaybackLink(show=show, episode=episode, next=following)
    return index

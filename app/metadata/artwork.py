"""Publish downloaded artwork only if its cache epoch is still current."""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from metadata.cache import MetadataCache
from metadata.providers import (
    IMAGE_BASE,
)


class ShowImages(NamedTuple):
    poster: str | None
    backdrop: str | None
    retry: bool


class Artwork:
    def __init__(self, cache: MetadataCache, download: Callable[[str, Path], bool]):
        self.cache = cache
        self.download = download

    def download_image(self, url: str, filename: str, epoch: int) -> bool:
        # Stage downloads separately so clearing the cache can invalidate
        # in-flight images immediately without waiting for the network.
        with tempfile.TemporaryDirectory(dir=self.cache.cache_dir) as tmp:
            image = Path(tmp) / filename
            if not self.download(url, image):
                return False
            with self.cache.disk_lock:
                if epoch != self.cache.epoch:
                    return False
                self.cache.image_dir.mkdir(parents=True, exist_ok=True)
                os.replace(image, self.cache.image_dir / filename)
                return True

    def pick_poster(self, url, ref, epoch, online):
        """Share local library posters and cache provider images for the recommendation UI."""
        if re.fullmatch(r"(?:movie|tv):[1-9]\d*", ref):
            category, number = ref.split(":")
            media_id = "movie_" + number if category == "movie" else number
            for prefix in ("en_", "") if self.cache.language == "en" else ("", "en_"):
                local = self.cache.image_dir / f"poster_{prefix}{media_id}.jpg"
                if local.is_file():
                    return local.resolve().as_uri()
        match = re.fullmatch(re.escape(IMAGE_BASE) + r"/w342/([\w-]+\.(?:jpg|jpeg|png|webp))", url)
        if not match:
            return ""
        filename = "pick_" + match[1]
        local = self.cache.image_dir / filename
        if (
            not local.is_file()
            and online
            and self.cache.downloads_enabled
            and epoch == self.cache.cache_epoch
        ):
            self.cache.cache_dir.mkdir(parents=True, exist_ok=True)
            self.download_image(url, filename, epoch)
        return local.resolve().as_uri() if local.is_file() else ""

    def for_show(self, tmdb_id: int, movie: bool, details, epoch: int) -> ShowImages:
        self.cache.image_dir.mkdir(parents=True, exist_ok=True)
        media_id = f"movie_{tmdb_id}" if movie else str(tmdb_id)
        if self.cache.language == "en":
            media_id = "en_" + media_id
        poster_file = f"poster_{media_id}.jpg"
        backdrop_file = f"backdrop_{media_id}.jpg"
        poster_path = str(details.get("poster_path") or "")
        backdrop_path = str(details.get("backdrop_path") or "")
        poster_ok = (self.cache.image_dir / poster_file).is_file()
        if not poster_ok and poster_path:
            poster_ok = self.download_image(f"{IMAGE_BASE}/w500{poster_path}", poster_file, epoch)
        backdrop_ok = (self.cache.image_dir / backdrop_file).is_file()
        if not backdrop_ok and backdrop_path:
            backdrop_ok = self.download_image(f"{IMAGE_BASE}/w1280{backdrop_path}", backdrop_file, epoch)

        return ShowImages(
            poster_file if poster_ok else None,
            backdrop_file if backdrop_ok else None,
            bool((poster_path and not poster_ok) or (backdrop_path and not backdrop_ok)),
        )

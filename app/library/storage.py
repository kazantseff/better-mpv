"""Storage operations keep the confirmation snapshot separate from the live library."""

import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import storage_delete
from i18n import tr

from .scanner import normalize_key, scan_show


def validate_missing(keys, shows, roots):
    # Only remove the exact cards shown in the confirmation. A file may
    # have returned since the last scan, even with auto-scan disabled.
    for key in keys:
        title = shows.get(key)
        if not title or not title.get("missing"):
            raise ValueError(tr("Список файлов изменился. Проверьте его снова."))
        path = title["show_dir"]
        # Series directories can still contain subtitles after deletion.
        restored = (
            os.path.exists(path)
            if title["kind"] == "movie"
            else scan_show(
                path,
                sizes=False,
                dates=False,
                root_keys={normalize_key(library_root) for library_root in roots},
            )
        )
        if restored:
            raise ValueError(tr("Список файлов изменился. Проверьте его снова."))


@dataclass(frozen=True)
class DeletionPlan:
    key: str
    roots: tuple[Path, ...]
    files: tuple[storage_delete.Video, ...]

    @classmethod
    def capture(cls, show, roots, active):
        return cls(show["id"], roots, storage_delete.snapshot(show, roots, active))

    def execute(self, capture, shows, journal) -> tuple[str, str]:
        deleted = 0
        try:
            if capture(self.key) != self:
                raise ValueError(tr("Список файлов изменился. Проверьте его снова."))
            journal.retain_title(shows[self.key])
            for video in self.files:
                if storage_delete.inspect_video(video.path, self.roots) != video:
                    raise ValueError(tr("Файл изменился. Проверьте список снова."))
                video.path.unlink()
                deleted += 1
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
            return tr("Удалено файлов: {} из {}. {}").format(deleted, len(self.files), error), "error"
        return tr("Удалено видеофайлов: {}").format(deleted), "success"

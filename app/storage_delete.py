"""Plan permanent removal from indexed local videos, never a folder tree."""

import stat
from dataclasses import dataclass
from pathlib import Path

from i18n import tr
from media import is_video_path, normalize_key


@dataclass(frozen=True)
class Video:
    path: Path
    device: int
    inode: int
    size: int
    modified: int


def inspect_video(path, roots):
    # Reject redirected directories, junctions and links, including targets
    # inside the same library. Keep the confirmed path as the deletion target.
    if not path.is_absolute() or not is_video_path(path.name) or ".." in path.parts:
        raise ValueError(tr("Недопустимый путь к видео"))
    if not any(root in path.parents for root in roots) or path.resolve(strict=True) != path:
        raise ValueError(tr("Файл вне папок библиотеки или доступен по ссылке"))
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError(tr("Удаление ссылок и специальных файлов недоступно"))
    return Video(path, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def snapshot(show, roots, playing):
    paths = dict.fromkeys(Path(episode["path"]) for episode in show["episodes"] if not episode.get("missing"))
    if not paths or (show["kind"] == "movie" and len(paths) != 1):
        raise ValueError(tr("Список файлов изменился. Обновите библиотеку."))
    if playing and any(normalize_key(path) == normalize_key(playing) for path in paths):
        raise ValueError(tr("Сначала закройте это видео в плеере"))
    return tuple(inspect_video(path, roots) for path in paths)

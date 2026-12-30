"""Move a downloaded title into a configured library, then refresh discovery."""

import errno
import filecmp
import os
import shutil
import stat
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import Property, QObject, QStandardPaths, QUrl, Signal, Slot

from desktop import WindowContext
from i18n import tr
from library.scanner import is_extra_file, is_video_path, scan_show
from library.storage import FolderController

def _identity(path: Path):
    info = path.lstat()
    if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))):
        raise ValueError(tr("Нельзя перемещать ссылки и специальные файлы."))
    return stat.S_ISDIR(info.st_mode), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns

def _inventory(source: Path):
    entries = {}
    pending = [source]
    while pending:
        path = pending.pop()
        item = _identity(path)
        entries[path.relative_to(source)] = item
        if item[0]:
            pending.extend(path.iterdir())
    return entries

def _cross_volume(source: Path, target: Path, entries) -> bool:
    # A dot-prefixed staging folder stays invisible to library scans. Never
    # recursively delete the source, which can gain new files during a copy.
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".import-") as staging:
        staged = Path(staging) / source.name
        verified = {}
        for relative, item in entries.items():
            original, copy = source / relative, staged / relative
            if _identity(original) != item:
                raise ValueError(tr("Содержимое папки изменилось. Повторите попытку."))
            if item[0]:
                copy.mkdir()
            else:
                shutil.copy2(original, copy)
                if not filecmp.cmp(original, copy, shallow=False):
                    raise ValueError(tr("Не удалось проверить копию. Исходная папка сохранена."))
                verified[relative] = _identity(copy)
        if _inventory(source) != entries:
            raise ValueError(tr("Содержимое папки изменилось. Повторите попытку."))
        staged.rename(target)

    try:
        for relative, item in reversed(entries.items()):
            path = source / relative
            current = _identity(path)
            if item[0] and current[:3] == item[:3]:
                path.rmdir()
            elif not item[0] and current == item and _identity(target / relative) == verified[relative]:
                path.unlink()
            else:
                return False
    except (OSError, ValueError):
        return False
    return True

def move_title(source: Path, root: Path, kind: str, roots: tuple[Path, ...]) -> bool:
    """Return False if a verified copy was published but originals remain."""
    if (not source.is_absolute() or not source.name or source.name.startswith(".") or root not in roots
            or not source.is_dir() or not root.is_dir() or source.resolve(strict=True) != source
            or root.resolve(strict=True) != root):
        raise ValueError(tr("Выберите доступную папку с одним фильмом или сериалом."))
    for location in QStandardPaths.StandardLocation:
        special = QStandardPaths.writableLocation(location)
        if special and Path(special).is_relative_to(source):
            raise ValueError(tr("Выберите папку фильма или сериала, а не всю системную папку."))
    target = root / source.name
    for folder in roots:
        folder = folder.resolve()
        if source.is_relative_to(folder) or folder.is_relative_to(source) or folder.is_relative_to(target):
            raise ValueError(tr("Выберите папку за пределами библиотеки."))
    if os.path.lexists(target):
        raise ValueError(tr("Такая папка уже есть в библиотеке. Файлы не изменены."))
    entries = _inventory(source)
    if kind == "movie":
        if not any(
                len(p.parts) == 1 and not item[0] and not p.name.startswith(".") and is_video_path(p.name)
                and not is_extra_file(p.name) for p, item in entries.items()):
            raise ValueError(tr("Выберите папку, где лежит видеофайл фильма."))
    elif not scan_show(str(source), sizes=False, dates=False):
        raise ValueError(tr("В папке и подпапках сезонов нет подходящих видео."))
    try:
        # Windows rename fails if the destination appeared during validation.
        source.rename(target)
    except OSError as exc:
        if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:
            raise
        return _cross_volume(source, target, entries)
    return True

class TitleImport(QObject):
    busyChanged = Signal()
    _finished = Signal(bool, str)

    def __init__(self, parent: QObject, window: WindowContext, folders: FolderController):
        super().__init__(parent)
        self.window = window
        self.folders = folders
        self._busy = False
        self._finished.connect(self._finish)

    @Property(bool, notify=busyChanged)
    def busy(self):
        return self._busy

    @Slot(QUrl, str, str)
    def start(self, url: QUrl, destination: str, kind: str):
        if self._busy or self.window.lifetime.closing:
            return
        rows = self.folders.configured_folders()
        if not url.isLocalFile() or not any(r["path"] == destination and r["kind"] == kind for r in rows):
            self.window.events.toast.emit(tr("Папка недоступна"), "error")
            return
        self._busy = True
        self.busyChanged.emit()
        roots = tuple(Path(r["path"]) for r in rows)
        self.window.events.toast.emit(tr("Перемещаю папку…"), "info")
        threading.Thread(target=self._run, args=(Path(url.toLocalFile()), Path(destination), kind, roots),
                         name="title-import", daemon=False).start()

    def _run(self, source, root, kind, roots):
        try:
            complete = move_title(source, root, kind, roots)
            message = "" if complete else tr("Копия добавлена. Часть исходных файлов осталась на месте.")
            success = True
        except ValueError as exc:
            success, message = False, str(exc)
        except OSError as exc:
            success, message = False, tr("Не удалось переместить папку. {}").format(exc.strerror or exc)
        except Exception:
            self.window.logger.exception("Title import failed")
            success, message = False, tr("Не удалось переместить папку. {}").format("")
        if not self.window.lifetime.closing:
            self._finished.emit(success, message)

    @Slot(bool, str)
    def _finish(self, success, message):
        self._busy = False
        self.busyChanged.emit()
        if success:
            self.folders.scans.reload(force_scan=True)
        self.window.events.toast.emit(message or tr("Папка перемещена в библиотеку."),
                                      "error" if message else "success")

"""Use only synthetic downloads and library roots."""
import errno
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from library.imports import move_title
from library.scanner import scan_library


class TitleImportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "Library"
        self.root.mkdir()
        self.source = self.base / "Inbox" / "Synthetic"
        self.source.mkdir(parents=True)
        self.target = self.root / self.source.name
        self.video = self.source / "Example.mkv"
        self.video.write_bytes(b"synthetic video")

    def move(self, kind="movie"):
        return move_title(self.source, self.root, kind, (self.root,))

    def test_move_intact_without_copy_and_discover(self):
        for kind in ("movie", "series", "anime"):
            with self.subTest(kind=kind), patch("library.imports.shutil.copy2") as copy:
                (self.source / "Example.srt").write_bytes(b"subtitles")
                self.assertTrue(self.move(kind))
                copy.assert_not_called()
                self.assertFalse(self.source.exists())
                self.assertEqual((self.target / "Example.srt").read_bytes(), b"subtitles")
                result = scan_library([str(self.root)], kinds={str(self.root): kind})
                show, = result["shows"]
                self.assertEqual(show["kind"], kind)
                self.assertEqual(show["episodes"][0]["path"], str(self.target / self.video.name))
                self.target.rename(self.source)

    def test_season_subfolder_requires_a_series_or_anime_root(self):
        season = self.source / "Season 02"
        season.mkdir()
        self.video.rename(season / "S02E01.mkv")
        with self.assertRaises(ValueError):
            self.move()
        self.assertTrue(self.move("anime"))
        self.assertTrue((self.target / season.name / "S02E01.mkv").exists())

    def test_reject_overlaps_and_collisions_without_changes(self):
        other = self.base / "Other"
        other.mkdir()
        for source, root, roots in (
            (self.source, other, (self.root,)),
            (self.source, self.root, (self.root, self.source.parent)),
            (self.base, self.root, (self.root,)),
            (self.root, other, (self.root, other)),
            (other, self.root, (self.root,)),
        ):
            with self.subTest(source=source, root=root), self.assertRaises(ValueError):
                move_title(source, root, "series", roots)
        self.target.mkdir()
        old = self.target / self.video.name
        old.write_bytes(b"existing")
        with self.assertRaises(ValueError):
            self.move()
        self.assertEqual(self.video.read_bytes(), b"synthetic video")
        self.assertEqual(old.read_bytes(), b"existing")

    def test_protect_entire_downloads_folder(self):
        with patch("library.imports.QStandardPaths.writableLocation", return_value=str(self.source)):
            with self.assertRaises(ValueError):
                self.move()
        self.assertTrue(self.video.exists())
        self.assertFalse(self.target.exists())

    def simulate_other_volume(self):
        rename = Path.rename
        def cross_volume(path, target):
            if path == self.source:
                raise OSError(errno.EXDEV, "Different volume")
            return rename(path, target)
        return patch.object(Path, "rename", cross_volume)

    def test_other_volume_verifies_before_removing_source(self):
        (self.source / "Subs").mkdir()
        (self.source / "Subs" / "A.srt").write_bytes(b"text")
        with self.simulate_other_volume():
            self.assertTrue(self.move())
        self.assertFalse(self.source.exists())
        self.assertEqual((self.target / "Subs" / "A.srt").read_bytes(), b"text")
        self.assertEqual((self.target / self.video.name).read_bytes(), b"synthetic video")

    def test_failed_or_changed_copy_preserves_source_and_cleans_staging(self):
        copy = shutil.copy2
        def introduce_file(original, staged):
            copy(original, staged)
            (self.source / "Later.srt").touch()
        for action in (OSError("full"), lambda src, dst: dst.write_bytes(b"bad"), introduce_file):
            with self.subTest(action=action), self.simulate_other_volume(), patch(
                    "library.imports.shutil.copy2", side_effect=action), self.assertRaises((OSError, ValueError)):
                self.move()
            self.assertEqual(list(self.root.iterdir()), [])
            self.assertEqual(self.video.read_bytes(), b"synthetic video")
        self.assertTrue((self.source / "Later.srt").exists())

    def test_locked_original_keeps_verified_copy_and_reports_partial_cleanup(self):
        unlink = Path.unlink
        def locked(path, *args, **kwargs):
            if path == self.video:
                raise PermissionError("locked")
            return unlink(path, *args, **kwargs)
        with self.simulate_other_volume(), patch.object(Path, "unlink", locked):
            self.assertFalse(self.move())
        self.assertEqual(self.video.read_bytes(), (self.target / self.video.name).read_bytes())

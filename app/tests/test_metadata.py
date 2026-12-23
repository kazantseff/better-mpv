import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from tmdb import MetadataService


class MetadataTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.meta = MetadataService({"control_dir": temp.name})
        self.meta._token = Mock(return_value="")
        self.show = {"folder": "Example"}

    def test_missing_credentials_do_not_launch_worker(self):
        self.assertFalse(self.meta.prefetch([self.show] * 100))
        self.meta._token.assert_called_once()
        self.assertFalse(self.meta.is_fetching())

    def test_old_fetch_cannot_restore_cleared_cache(self):
        started = threading.Event()
        release = threading.Event()

        def fetch(show, epoch):
            started.set()
            release.wait(2)
            return {"title": "stale"}

        self.meta._fetch_metadata = fetch
        worker = threading.Thread(target=self.meta.ensure_show, args=(self.show,))
        worker.start()
        self.assertTrue(started.wait(1))
        self.meta.clear_cache()
        release.set()
        worker.join(timeout=3)
        self.assertFalse(worker.is_alive())
        self.assertIsNone(self.meta.cached(self.show))
        self.assertFalse(self.meta.meta_path.exists())

    def test_clear_during_image_write(self):
        self.meta.cache_dir.mkdir()
        epoch, _ = self.meta.revisions()

        def write(url, target):
            target.write_bytes(b"test")
            self.meta.clear_cache()
            return True

        with patch("tmdb._download_file", side_effect=write):
            self.assertFalse(self.meta._download_image("offline", "test.jpg", epoch))
        self.assertEqual(self.meta.cache_info()["image_files"], 0)

    def test_retry_after_partial_download(self):
        self.meta._fetch_metadata = lambda *args: {"updated": int(time.time()), "image_retry": True}
        self.meta.ensure_show(self.show)
        self.assertTrue(self.meta.needs_refresh(self.show))
        self.assertTrue(self.meta._recently_failed("example", time.time()))

    def test_refetch_after_clear_during_active_request(self):
        started, release = threading.Event(), threading.Event()
        calls = []

        def fetch(show, epoch):
            calls.append(epoch)
            started.set()
            release.wait(2)
            return {"title": str(epoch), "updated": time.time()}

        self.meta._token = lambda: "offline"
        self.meta._fetch_metadata = fetch
        self.meta.prefetch([self.show])
        self.assertTrue(started.wait(1))
        worker = self.meta._worker
        self.meta.clear_cache()
        self.meta.prefetch([self.show])
        release.set()
        worker.join(timeout=3)
        self.assertEqual(calls, [0, 1])
        self.assertEqual(self.meta.cached(self.show)["title"], "1")

    def test_malformed_fields_and_future_cache_time(self):
        self.meta._meta["shows"]["example"] = {
            "title": ["broken"], "genres": [None, {}, "Sample"], "rating": 10**400,
            "updated": 2 * time.time(),
        }
        cached = self.meta.cached(self.show)
        self.assertIsNone(cached["rating"])
        self.assertFalse(cached["title"])
        self.assertEqual(cached["genres"], ["Sample"])
        self.assertTrue(self.meta.needs_refresh(self.show))

    def test_deeply_nested_cache_is_ignored(self):
        self.meta.cache_dir.mkdir()
        self.meta.meta_path.write_text("[" * 10000 + "]" * 10000)
        self.assertEqual(self.meta._load_meta()["shows"], {})

    def test_add_while_prefetch_active(self):
        started, release = threading.Event(), threading.Event()
        calls = []

        def fetch(show, epoch):
            calls.append(show["folder"])
            started.set()
            release.wait(2)
            return {"title": show["folder"], "updated": time.time()}

        self.meta._fetch_metadata = fetch
        self.meta._token = lambda: True
        self.meta.prefetch([self.show])
        self.assertTrue(started.wait(1))
        worker = self.meta._worker
        self.meta.prefetch([self.show, {"folder": "Other"}])
        release.set()
        worker.join(timeout=3)
        self.assertEqual(calls, ["Example", "Other"])
        self.assertFalse(self.meta.is_fetching())
        self.assertEqual(self.meta.cache_info()["metadata_entries"], 2)

"""Construct domain components independently of the desktop window."""

import tempfile
import unittest
from unittest.mock import Mock

from metadata.cache import MetadataCache
from metadata.episode_cache import EpisodeCache
from metadata.episodes import EpisodeQueue
from metadata.refresh import ShowRefresh
from metadata.models import SeasonRequest


class MetadataCompositionTests(unittest.TestCase):
    def test_invalidation_reaches_both_independent_queues(self):
        with tempfile.TemporaryDirectory() as root:
            cache = MetadataCache({"control_dir": root})
            source = Mock()
            show_queue = ShowRefresh(cache, lambda: "", Mock(), Mock())
            rating_queue = EpisodeQueue(cache, EpisodeCache(cache), source)
            show_queue._queued["demo"] = {"id": "demo"}
            rating_queue._rating_queue["demo", 1] = SeasonRequest(12, (1, 2), "Synthetic")
            self.assertTrue(rating_queue.busy())
            cache.allow_downloads(False)
            self.assertFalse(show_queue._queued)
            self.assertFalse(rating_queue.busy())
            self.assertEqual(cache.cache_epoch, 0)
            cache.clear_cache()
            self.assertEqual(cache.cache_epoch, 1)
            source.fetch.assert_not_called()

    def test_cached_reads_need_no_credentials_or_workers(self):
        with tempfile.TemporaryDirectory() as root:
            cache = MetadataCache({"control_dir": root})
            show = {"id": "demo", "folder": "Demo"}
            cache.data["episode_ratings"][cache.cache_key(show)] = {
                "seasons": {"1": {"episodes": {"1": {"title": "First"}}}}
            }
            self.assertEqual(EpisodeCache(cache).episode_title(show, 1, 1), "First")

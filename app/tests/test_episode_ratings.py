"""Test OMDb ratings, TMDB fallback, caching, errors and QML projections."""
import json
import pathlib
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import viewmodel as vm
from media import normalize_key
from player import default_state
from tmdb import CACHE_TTL, MetadataService, ProviderError, read_env_value, read_omdb_key


def omdb_queries(calls):
    return [parse_qs(urlparse(u).query) for u in calls if "omdbapi.com" in u]


class EpisodeRatingsMetadataTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.settings = {"control_dir": str(self.root / "control_center")}
        self.meta = MetadataService(self.settings)
        self.meta._token = lambda: "test-token"
        self.meta._omdb_key = lambda: "test-omdb-key"
        self.show = {
            "folder": "SIGNAL",
            "episodes": [{"season": 2, "episode": n} for n in range(1, 5)],
        }
        self.meta.cache.data["shows"]["signal"] = {
            "tmdb_id": 990091, "title": "Девятый сигнал", "original_title": "Signal Nine",
            "updated": int(time.time()),
        }

    def wait_idle(self, timeout=3.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.meta.is_fetching():
                return
            time.sleep(0.01)
        self.fail("ratings worker did not finish")

    @staticmethod
    def omdb_season(*episodes):
        return {"Response": "True", "Episodes": list(episodes)}

    def test_tmdb_fills_only_local_rating_gaps_without_mutating_imdb(self):
        from metadata.episodes import merge_sources

        imdb = {"episodes": {"1": {"rating": 7, "source": "IMDb"}}, "unrated": [3]}
        rows = {str(n): {"title": f"Part {n}", "rating": 8, "votes": 4} for n in (1, 2, 3)}
        merged = merge_sources(imdb, rows, [1, 2], {"3": "still.jpg"}, "tt123", True)
        episodes = merged["episodes"]
        self.assertEqual(episodes["1"]["rating"], 7)
        self.assertNotIn("title", imdb["episodes"]["1"])
        self.assertEqual(episodes["2"]["source"], "TMDB")
        self.assertEqual(episodes["3"], {"title": "Part 3", "still": "still.jpg"})
        self.assertIsNone(merge_sources(None, {}, [], {}, "", False))

    def test_language_switch_uses_localized_metadata_without_replacing_russian_cache(self):
        meta = self.meta
        original = meta.cached(self.show)["title"]
        epoch = meta.cache_epoch
        meta.set_language("en")
        self.assertNotEqual(epoch, meta.cache_epoch)
        self.assertEqual(meta.cached(self.show)["title"], original)
        with patch("tmdb.http_json", side_effect=[
            {"id": 990091, "name": "Signal Nine", "overview": "An evening at the station."},
            {"episodes": [{"episode_number": 1, "name": "The Arrival"}]},
        ]) as fetch:
            meta.ensure_show(self.show)
            episode = meta.source._fetch_episode_ratings(990091, 2, meta.cache_epoch)
            self.assertEqual(episode["episodes"]["1"]["title"], "The Arrival")
            self.assertEqual(fetch.call_count, 2)
            for call in fetch.call_args_list:
                self.assertIn("language=en-US", call.args[0])
        self.assertEqual(meta.cached(self.show)["title"], "Signal Nine")
        meta.set_language("ru")
        self.assertEqual(meta.cached(self.show)["title"], original)
        meta.set_language("en")
        self.assertEqual(meta.cached(self.show)["title"], "Signal Nine")

    def test_prefers_omdb_and_fills_unrated_from_tmdb(self):
        calls = []

        def fake_http(url, headers=None, timeout=8.0):
            calls.append(url)
            if "omdbapi.com" in url:
                query = parse_qs(urlparse(url).query)
                self.assertEqual(query.get("apikey"), ["test-omdb-key"])
                self.assertEqual(query.get("i"), ["tt0000919"])
                self.assertEqual(query.get("Season"), ["2"])
                return self.omdb_season(
                    {"Episode": "1", "Title": "Green Beacon", "imdbRating": "8.6", "imdbID": "tt1"},
                    {"Episode": "2", "Title": "Second Signal", "imdbRating": "N/A", "imdbID": "tt2"},
                    {"Episode": "4", "Title": "Garden of Bones", "imdbRating": "9.3"},
                    "garbage",
                )
            if url.endswith("/external_ids"):
                self.assertEqual(headers["Authorization"], "Bearer test-token")
                return {"imdb_id": "tt0000919"}
            if "/season/2" in url:
                return {"episodes": [
                    {"episode_number": 2, "name": "Второй сигнал", "vote_average": 8.04, "vote_count": 11},
                    {"episode_number": 3, "name": "Возвращение на базу", "vote_average": 8.24, "vote_count": 22},
                    {"episode_number": 4, "name": "Тихая долина"},
                    {"episode_number": 5, "name": "Старая обсерватория"},
                ]}
            self.fail("unexpected request to " + urlparse(url).netloc)

        with patch("tmdb.http_json", side_effect=fake_http):
            self.assertTrue(self.meta.request_episode_ratings(self.show, [2]))
            self.wait_idle()

        self.assertEqual(self.meta.episode_rating(self.show, 2, 1), {"rating": 8.6, "votes": 0, "source": "IMDb"})
        self.assertEqual(self.meta.episode_rating(self.show, 2, 2), {"rating": 8.0, "votes": 11, "source": "TMDB"})
        self.assertEqual(self.meta.episode_rating(self.show, 2, 3), {"rating": 8.2, "votes": 22, "source": "TMDB"})
        self.assertEqual(self.meta.episode_rating(self.show, 2, 4), {"rating": 9.3, "votes": 0, "source": "IMDb"})
        self.assertIsNone(self.meta.episode_rating(self.show, 2, 5))
        # Prefer localized TMDB titles over English OMDb titles.
        self.assertEqual(self.meta.episode_title(self.show, 2, 1), "Green Beacon")
        self.assertEqual(self.meta.episode_title(self.show, 2, 2), "Второй сигнал")
        self.assertEqual(self.meta.episode_title(self.show, 2, 3), "Возвращение на базу")
        self.assertEqual(self.meta.episode_title(self.show, 2, 4), "Тихая долина")
        self.assertEqual(self.meta.episode_title(self.show, 2, 5), "Старая обсерватория")
        self.assertEqual(self.meta.episode_title(self.show, 2, 9), "")
        self.assertEqual(sum("omdbapi.com" in u for u in calls), 1)
        self.assertEqual(sum("/season/" in u for u in calls), 1)
        self.assertEqual(sum(u.endswith("/external_ids") for u in calls), 1)

        data = json.loads(Path(self.meta.meta_path).read_text(encoding="utf-8"))
        signal = data["episode_ratings"]["signal"]
        self.assertEqual(signal["imdb_id"], "tt0000919")
        self.assertEqual(signal["seasons"]["2"]["source"], "omdb")
        self.assertTrue(signal["seasons"]["2"]["titles_checked"])
        reloaded = MetadataService(self.settings)
        self.assertEqual(reloaded.episode_rating(self.show, 2, 1)["source"], "IMDb")
        self.assertEqual(reloaded.episode_rating(self.show, 2, 2)["source"], "TMDB")
        self.assertEqual(reloaded.episode_title(self.show, 2, 1), "Green Beacon")
        self.assertEqual(reloaded.episode_title(self.show, 2, 3), "Возвращение на базу")

        with patch("tmdb.http_json") as http:
            self.assertFalse(self.meta.request_episode_ratings(self.show, [2]))
            http.assert_not_called()

    def test_imdb_id_resolved_via_title_search_and_cached(self):
        show = {
            "folder": "SIGNAL",
            "episodes": [{"season": 2, "episode": 1}, {"season": 3, "episode": 1}],
        }
        calls = []

        def fake_http(url, headers=None, timeout=8.0):
            calls.append(url)
            if url.endswith("/external_ids"):
                raise ProviderError("HTTP 500")
            if "omdbapi.com" in url:
                query = parse_qs(urlparse(url).query)
                if query.get("t"):
                    self.assertEqual(query.get("t"), ["Signal Nine"])
                    return {"Response": "True", "imdbID": "tt0000919"}
                if query.get("Season") == ["2"]:
                    return self.omdb_season({"Episode": "1", "imdbRating": "8.6"})
                if query.get("Season") == ["3"]:
                    return self.omdb_season({"Episode": "1", "imdbRating": "9.0"})
            if "/season/" in url:
                return {"episodes": [{"episode_number": 1, "still_path": None}]}
            self.fail("unexpected request to " + urlparse(url).netloc)

        with patch("tmdb.http_json", side_effect=fake_http):
            self.assertTrue(self.meta.request_episode_ratings(show, [2]))
            self.wait_idle()
            self.assertEqual(self.meta.episode_rating(show, 2, 1), {"rating": 8.6, "votes": 0, "source": "IMDb"})
            self.assertTrue(self.meta.request_episode_ratings(show, [3]))
            self.wait_idle()
        self.assertEqual(self.meta.episode_rating(show, 3, 1), {"rating": 9.0, "votes": 0, "source": "IMDb"})
        self.assertEqual(sum(u.endswith("/external_ids") for u in calls), 1)
        self.assertEqual(sum(1 for q in omdb_queries(calls) if q.get("t")), 1)
        self.assertEqual(sum(1 for q in omdb_queries(calls) if q.get("i") == ["tt0000919"]), 2)

    def test_omdb_failure_uses_tmdb_then_retries_omdb(self):
        calls = []
        working = [False]

        def fake_http(url, headers=None, timeout=8.0):
            calls.append(url)
            if url.endswith("/external_ids"):
                return {"imdb_id": "tt0000919"}
            if "omdbapi.com" in url:
                if not working[0]:
                    return {"Response": "False", "Error": "Request limit reached!"}
                return self.omdb_season({"Episode": "1", "imdbRating": "9.9"})
            if "/season/2" in url:
                return {"episodes": [{"episode_number": 1, "vote_average": 8.1, "vote_count": 5}]}
            self.fail("unexpected request to " + urlparse(url).netloc)

        show = {"folder": "SIGNAL", "episodes": [{"season": 2, "episode": 1}]}
        with patch("tmdb.http_json", side_effect=fake_http):
            self.assertTrue(self.meta.request_episode_ratings(show, [2]))
            self.wait_idle()
        self.assertEqual(self.meta.episode_rating(show, 2, 1), {"rating": 8.1, "votes": 5, "source": "TMDB"})
        season = self.meta.cache.data["episode_ratings"]["signal"]["seasons"]["2"]
        self.assertEqual(season["source"], "tmdb")
        self.assertGreater(season["retry_at"], time.time())
        with patch("tmdb.http_json") as http:
            self.assertFalse(self.meta.request_episode_ratings(show, [2]))
            http.assert_not_called()

        self.meta.cache.data["episode_ratings"]["signal"]["seasons"]["2"]["retry_at"] = 0
        working[0] = True
        with patch("tmdb.http_json", side_effect=fake_http):
            self.assertTrue(self.meta.request_episode_ratings(show, [2]))
            self.wait_idle()
        self.assertEqual(self.meta.episode_rating(show, 2, 1), {"rating": 9.9, "votes": 0, "source": "IMDb"})
        self.assertEqual(self.meta.cache.data["episode_ratings"]["signal"]["seasons"]["2"]["source"], "omdb")
        self.assertEqual(sum("omdbapi.com" in u for u in calls), 2)

    def test_stale_keeps_old_rating_and_total_failure_backs_off(self):
        old = int(time.time()) - CACHE_TTL - 10
        self.meta.cache.data["episode_ratings"]["signal"] = {
            "tmdb_id": 990091, "imdb_id": "tt0000919",
            "seasons": {"2": {"updated": old, "source": "omdb",
                              "episodes": {"1": {"rating": 8.0, "votes": 10, "source": "TMDB"}}}},
        }
        show = {"folder": "SIGNAL", "episodes": [{"season": 2, "episode": 1}]}
        calls = []

        def failing(url, headers=None, timeout=8.0):
            calls.append(url)
            raise ProviderError("HTTP 503")

        with patch("tmdb.http_json", side_effect=failing):
            self.assertTrue(self.meta.request_episode_ratings(show, [2]))
            self.wait_idle()
        self.assertEqual(self.meta.episode_rating(show, 2, 1), {"rating": 8.0, "votes": 10, "source": "TMDB"})
        self.assertIn(("signal", 2), self.meta.ratings._rating_failed)
        self.assertIsNone(self.meta.cache.revisions_by_key.get("signal"))
        count = len(calls)
        with patch("tmdb.http_json") as http:
            self.assertFalse(self.meta.request_episode_ratings(show, [2]))
            http.assert_not_called()

        self.meta.ratings._rating_failed.clear()
        self.meta.last_error = None
        ok_payload = self.omdb_season({"Episode": "1", "imdbRating": "9.1"})
        with patch("tmdb.http_json", return_value=ok_payload):
            self.assertTrue(self.meta.request_episode_ratings(show, [2]))
            self.wait_idle()
        self.assertEqual(self.meta.episode_rating(show, 2, 1), {"rating": 9.1, "votes": 0, "source": "IMDb"})
        self.assertEqual(count, len(calls))

    def test_split_release_reuses_absolute_cache_and_fetches_missing_stills(self):
        from library.scanner import scan_library

        self.meta._omdb_key = lambda: ""
        folder = self.root / "Anime" / "Signal"
        folder.mkdir(parents=True)
        for name in ("S01E01", "S01E02", "Signal 2 - 01 [1080p]", "Signal 2 - 02 [1080p]"):
            (folder / (name + ".mkv")).touch()
        show = scan_library([str(folder.parent)])["shows"][0]
        self.meta.cache.data["shows"]["signal"].update(seasons=1, episodes=4, status="Ended")
        rows = [dict(episode_number=i, name=f"Part {i}", vote_average=7 + i / 10, vote_count=5,
                     still_path=f"/part{i}.jpg") for i in range(1, 5)]

        def download(url, path):
            path.write_bytes(url.rsplit("/", 1)[1].encode())
            return True

        with patch("tmdb.http_json", return_value={"episodes": rows}) as fetch, patch(
                "tmdb._download_file", side_effect=download) as image:
            # The old scan checked only the first local season, but cached all provider titles.
            first = dict(show, episodes=show["episodes"][:2])
            self.assertTrue(self.meta.request_episode_ratings(first, [1]))
            self.wait_idle()
            self.assertEqual(self.meta.episode_title(show, 2, 1), "Part 3")
            self.assertIsNone(self.meta.still_file(show, 2, 1))
            self.assertTrue(self.meta.request_episode_ratings(show, [2, 1]))
            self.wait_idle()
            self.assertFalse(self.meta.request_episode_ratings(show, [2]))
            self.assertEqual(fetch.call_count, 2)
            self.assertTrue(all("/season/1?" in call.args[0] for call in fetch.call_args_list))
            self.assertEqual(image.call_count, 4)

        offline = MetadataService(self.settings)
        offline.allow_downloads(False)
        view = vm.build_show_view(show, offline)
        first, second = [season["episodes"] for season in view["seasons"]]
        self.assertEqual(first[-1]["episodeTitle"], "Part 2")
        self.assertEqual([(ep["label"], ep["episodeTitle"], ep["ratingText"]) for ep in second],
                         [("S02E01", "Part 3", "7.3"), ("S02E02", "Part 4", "7.4")])
        self.assertEqual(offline.still_file(show, 2, 1).read_bytes(), b"part3.jpg")
        self.assertTrue(second[1]["stillUrl"].endswith("_1_4.jpg"))
        ep, following = show["episodes"][2:]
        index = {normalize_key(ep["path"]): dict(show=show, episode=ep, next=following)}
        raw = dict(default_state(), running=True, connected=True, idle=False, path=ep["path"])
        panel = vm.build_player_view(raw, index, offline)
        self.assertEqual(panel["current"]["subtitle"], "S02E01 · Part 3")
        self.assertEqual(panel["current"]["stillUrl"], second[0]["stillUrl"])
        self.assertEqual(panel["nextLabel"], "S02E02 · Part 4")

    def test_split_release_waiting_for_title_uses_all_local_seasons(self):
        self.meta._omdb_key = lambda: ""
        show = dict(folder="Tower", kind="anime", episodes=[
            dict(season=s, episode=i) for s, i in [(1, 1), (2, 1), (2, 2), (3, 1)]])
        self.assertFalse(self.meta.request_episode_ratings(show, [3]))
        details = dict(tmdb_id=123, seasons=1, episodes=4, title="Tower")
        rows = [dict(episode_number=i, name=f"Part {i}") for i in range(1, 5)]
        with patch.object(self.meta, "_fetch_metadata", return_value=details), patch(
                "tmdb.http_json", return_value={"episodes": rows}) as fetch:
            self.meta.ensure_show(show)
            self.wait_idle()
            self.assertIn("/season/1?", fetch.call_args.args[0])
            self.assertEqual(self.meta.episode_title(show, 3, 1), "Part 4")
            self.assertFalse(self.meta.episode_title(show, 2, 3))
            self.assertFalse(self.meta.request_episode_ratings(show, [1, 2, 3]))

    def test_explicit_match_rechecks_split_when_series_details_arrive(self):
        self.meta._omdb_key = lambda: ""
        show = dict(folder="Tower", kind="anime", tmdb_ref="tv:123", seasons=[dict(season=1), dict(season=2)],
                    episodes=[dict(season=s, episode=1) for s in (1, 2)])
        details = dict(tmdb_id=123, seasons=1, episodes=2, title="Tower")
        rows = [dict(episode_number=i, name=f"Part {i}") for i in (1, 2)]
        with patch.object(self.meta, "_fetch_metadata", return_value=details), patch(
                "tmdb.http_json", side_effect=[ProviderError("HTTP 404"), {"episodes": rows}]) as fetch:
            self.assertTrue(self.meta.request_episode_ratings(show, [2]))
            self.wait_idle()
            self.meta.ensure_show(show)
            self.wait_idle()
            self.assertIn("/season/1?", fetch.call_args.args[0])
            self.assertEqual(self.meta.episode_title(show, 2, 1), "Part 2")
            self.meta.set_language("en")
            self.assertEqual(self.meta.episode_title(show, 2, 1), "Part 2")

    def test_ambiguous_or_separate_seasons_keep_direct_numbering(self):
        self.meta.cache.data["episode_ratings"]["signal"] = {"seasons": {
            "1": {"episodes": {"2": {"title": "Absolute"}}},
            "2": {"episodes": {"1": {"title": "Direct"}}},
        }}
        for seasons, total, numbers in [
            (2, 2, [(1, 1), (2, 1)]), (1, 3, [(1, 1), (2, 1)]),
            (1, 2, [(1, 2), (2, 1)]), (1, 3, [(1, 1), (2, 1), (2, 1)]),
            (1, 2, [(2, 1), (2, 2)]), (1, 3, [(1, 1), (2, 1), (4, 1)]),
        ]:
            with self.subTest(numbers=numbers, seasons=seasons, total=total):
                self.meta.cache.data["shows"]["signal"].update(seasons=seasons, episodes=total)
                show = dict(self.show, kind="anime", episodes=[dict(season=s, episode=i) for s, i in numbers])
                self.assertEqual(self.meta.episode_title(show, 2, 1), "Direct")

    def test_pending_season_waits_for_show_tmdb_id(self):
        show = {"folder": "New Show", "episodes": [{"season": 1, "episode": 1}]}
        calls = []

        def fake_http(url, headers=None, timeout=8.0):
            calls.append(url)
            if url.endswith("/external_ids"):
                return {"imdb_id": "tt55"}
            if "omdbapi.com" in url:
                return self.omdb_season({"Episode": "1", "imdbRating": "7.8"})
            if "/season/" in url:
                return {"episodes": [{"episode_number": 1, "still_path": None}]}
            self.fail("unexpected request to " + urlparse(url).netloc)

        with patch("tmdb.http_json", side_effect=fake_http) as http:
            self.assertFalse(self.meta.request_episode_ratings(show, [1]))
            http.assert_not_called()
            with patch.object(self.meta, "_fetch_metadata", return_value={
                "title": "New Show", "original_title": "New Show",
                "updated": int(time.time()), "tmdb_id": 55,
            }):
                self.meta.ensure_show(show)
            self.wait_idle()
        self.assertEqual(self.meta.episode_rating(show, 1, 1), {"rating": 7.8, "votes": 0, "source": "IMDb"})
        self.assertEqual(self.meta.cache.data["episode_ratings"]["new show"]["imdb_id"], "tt55")
        self.assertTrue(any(u.endswith("/tv/55/external_ids") for u in calls))
        self.assertTrue(any(q.get("i") == ["tt55"] and q.get("Season") == ["1"] for q in omdb_queries(calls)))

    def test_movies_never_queue_tv_season_requests(self):
        movie = dict(kind="movie", folder="Sample", episodes=[dict(season=0, episode=0)])
        self.meta.cache.data["shows"][self.meta.cache_key(movie)] = {"tmdb_id": 42}
        with patch("tmdb.http_json") as fetch:
            for show in (movie, dict(movie, kind="anime", tmdb_ref="movie:42")):
                self.assertFalse(self.meta.request_episode_ratings(show, [0], priority=True))
            self.assertFalse(self.meta.ratings._rating_pending)
            fetch.assert_not_called()

    def test_missing_season_is_not_cached_as_rating(self):
        show = {"folder": "SIGNAL", "episodes": [{"season": 99, "episode": 1}]}

        def fake_http(url, headers=None, timeout=8.0):
            if url.endswith("/external_ids"):
                return {"imdb_id": "tt0000919"}
            if "omdbapi.com" in url:
                return {"Response": "False", "Error": "Series or season not found!"}
            raise ProviderError("HTTP 404")

        with patch("tmdb.http_json", side_effect=fake_http):
            self.assertTrue(self.meta.request_episode_ratings(show, [99]))
            self.wait_idle()
        self.assertIsNone(self.meta.episode_rating(show, 99, 1))
        self.assertIn(("signal", 99), self.meta.ratings._rating_failed)
        with patch("tmdb.http_json") as http:
            self.assertFalse(self.meta.request_episode_ratings(show, [99]))
            http.assert_not_called()

    def test_no_credentials_does_not_start_worker(self):
        self.meta._token = lambda: ""
        self.meta._omdb_key = lambda: ""
        with patch("tmdb.http_json") as http:
            self.assertFalse(self.meta.request_episode_ratings(self.show, [1]))
            http.assert_not_called()
        self.assertFalse(self.meta.is_fetching())

    def test_clear_cache_drops_ratings_and_discards_inflight_result(self):
        started, release = threading.Event(), threading.Event()
        show = {"folder": "SIGNAL", "episodes": [{"season": 3, "episode": 1}]}

        def stalled(url, headers=None, timeout=8.0):
            if url.endswith("/external_ids"):
                return {"imdb_id": "tt0000919"}
            started.set()
            release.wait(2)
            return self.omdb_season({"Episode": "1", "imdbRating": "9.0"})

        with patch("tmdb.http_json", side_effect=stalled):
            self.assertTrue(self.meta.request_episode_ratings(show, [3]))
            self.assertTrue(started.wait(1))
            self.meta.clear_cache()
            release.set()
            self.wait_idle()
        self.assertIsNone(self.meta.episode_rating(show, 3, 1))
        self.assertEqual(self.meta.cache.data.get("episode_ratings"), {})
        self.assertFalse(Path(self.meta.meta_path).exists())

    def test_disable_downloads_during_season_request_blocks_stills_and_publication(self):
        self.meta._omdb_key = lambda: ""

        def finish_request(*args, **kwargs):
            self.meta.allow_downloads(False)
            self.meta.allow_downloads(True)
            return {"episodes": [{"episode_number": 1, "name": "Stale", "still_path": "/one.jpg"}]}

        with patch("tmdb.http_json", side_effect=finish_request), patch("tmdb._download_file") as download:
            self.assertTrue(self.meta.request_episode_ratings(self.show, [2]))
            self.wait_idle()
            download.assert_not_called()
        self.assertFalse(self.meta.episode_title(self.show, 2, 1))
        self.assertTrue(self.meta.cached(self.show))

    def test_stills_downloaded_and_cached(self):
        show = {"folder": "SIGNAL", "episodes": [{"season": 2, "episode": 1}, {"season": 2, "episode": 2}]}
        downloads = []

        def fake_http(url, headers=None, timeout=8.0):
            if url.endswith("/external_ids"):
                return {"imdb_id": "tt0000919"}
            if "omdbapi.com" in url:
                return self.omdb_season({"Episode": "1", "imdbRating": "8.5"}, {"Episode": "2", "imdbRating": "8.0"})
            if "/season/2" in url:
                return {"episodes": [
                    {"episode_number": 1, "still_path": "/one.jpg", "vote_average": 8.0, "vote_count": 10},
                    {"episode_number": 2, "still_path": "/two.jpg"},
                    {"episode_number": 3, "still_path": None},
                ]}
            self.fail("unexpected request to " + urlparse(url).netloc)

        def fake_download(url, filename, epoch):
            downloads.append((url, filename))
            target = self.meta.image_dir / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"jpeg")
            return True

        with patch("tmdb.http_json", side_effect=fake_http), \
                patch.object(self.meta, "_download_image", side_effect=fake_download):
            self.assertTrue(self.meta.request_episode_ratings(show, [2]))
            self.wait_idle()
        self.assertEqual(len(downloads), 2)
        self.assertTrue(all("/w300/" in url for url, _ in downloads))
        first = self.meta.still_file(show, 2, 1)
        second = self.meta.still_file(show, 2, 2)
        self.assertTrue(first and first.is_file())
        self.assertTrue(second and second.is_file())
        self.assertIsNone(self.meta.still_file(show, 2, 3))
        self.assertEqual(self.meta.episode_rating(show, 2, 1), {"rating": 8.5, "votes": 0, "source": "IMDb"})
        season = self.meta.cache.data["episode_ratings"]["signal"]["seasons"]["2"]
        self.assertTrue(season["stills_checked"])
        self.assertEqual(season["episodes"]["1"]["still"], "still_990091_2_1.jpg")
        reloaded = MetadataService(self.settings)
        self.assertEqual(reloaded.still_file(show, 2, 1), first)
        first.unlink()
        self.assertIsNone(self.meta.still_file(show, 2, 1))
        with patch("tmdb.http_json") as http:
            self.assertFalse(self.meta.request_episode_ratings(show, [2]))
            http.assert_not_called()

    def test_new_episode_refreshes_only_uncovered_season_even_with_cached_title(self):
        show = dict(folder="SIGNAL", episodes=[dict(season=2, episode=1)])
        rows = {"episodes": [dict(episode_number=2, name="Second", vote_average=8, vote_count=5,
                                  still_path="/second.jpg")]}
        imdb = self.omdb_season({"Episode": "1", "imdbRating": "8.5"})
        replies = [{"imdb_id": "tt0000919"}, imdb, rows, imdb, rows]
        with patch("tmdb.http_json", side_effect=replies), patch.object(self.meta, "_download_image") as image:
            self.assertTrue(self.meta.request_episode_ratings(show, [2]))
            self.wait_idle()
            image.assert_not_called()
            self.assertEqual(self.meta.episode_title(show, 2, 2), "Second")
            self.assertIsNone(self.meta.episode_rating(show, 2, 2))
            show["episodes"].append(dict(season=2, episode=2))
            self.assertTrue(self.meta.request_episode_ratings(show, [2]))
            self.wait_idle()
            image.assert_called_once()
            self.assertEqual(self.meta.episode_rating(show, 2, 2)["rating"], 8)
            self.assertFalse(self.meta.request_episode_ratings(show, [2]))

    def test_inflight_request_queues_one_followup_when_local_episodes_grow(self):
        self.meta._omdb_key = lambda: ""
        show = dict(folder="SIGNAL", episodes=[dict(season=2, episode=1)])
        calls = []

        def fetch(*args, **kwargs):
            if not calls:
                calls.append(self.meta.request_episode_ratings(show, [2]))
                show["episodes"].append(dict(season=2, episode=2))
                calls.append(self.meta.request_episode_ratings(show, [2]))
            return {"episodes": [dict(episode_number=1, name="First")]}

        with patch("tmdb.http_json", side_effect=fetch) as http:
            self.assertTrue(self.meta.request_episode_ratings(show, [2]))
            self.wait_idle()
            self.assertEqual(calls, [False, True])
            self.assertEqual(http.call_count, 2)
            self.assertFalse(self.meta.request_episode_ratings(show, [2]))

    def test_english_title_fallback_and_old_cache_gets_titles(self):
        show = {"folder": "SIGNAL", "episodes": [{"season": 1, "episode": 1}, {"season": 1, "episode": 2}]}
        now = int(time.time())
        # Legacy cache has ratings and stills but no titles or titles_checked flag.
        self.meta.cache.data["episode_ratings"]["signal"] = {
            "tmdb_id": 990091, "imdb_id": "tt0000919",
            "seasons": {"1": {"updated": now, "source": "omdb", "stills_checked": True, "episodes": {
                "1": {"rating": 9.0, "votes": 0, "source": "IMDb"},
                "2": {"rating": 8.5, "votes": 0, "source": "IMDb"},
            }}},
        }
        calls = []

        def fake_http(url, headers=None, timeout=8.0):
            calls.append(url)
            if "omdbapi.com" in url:
                return self.omdb_season(
                    {"Episode": "1", "Title": "Orbit Seven", "imdbRating": "9.0"},
                    {"Episode": "2", "Title": "Cloud Maps", "imdbRating": "8.5"},
                )
            if "/season/1" in url:
                if "language=en-US" in url:
                    return {"episodes": [{"episode_number": 2, "name": "Cloud Maps"}]}
                return {"episodes": [
                    {"episode_number": 1, "name": "Новая орбита"},
                    {"episode_number": 2, "name": ""},
                ]}
            if url.endswith("/external_ids"):
                return {"imdb_id": "tt0000919"}
            self.fail("unexpected request " + url)

        with patch("tmdb.http_json", side_effect=fake_http):
            self.assertTrue(self.meta.request_episode_ratings(show, [1]))
            self.wait_idle()
        self.assertEqual(self.meta.episode_title(show, 1, 1), "Новая орбита")
        self.assertEqual(self.meta.episode_title(show, 1, 2), "Cloud Maps")
        self.assertEqual(self.meta.episode_rating(show, 1, 1), {"rating": 9.0, "votes": 0, "source": "IMDb"})
        season = self.meta.cache.data["episode_ratings"]["signal"]["seasons"]["1"]
        self.assertTrue(season["titles_checked"])
        self.assertEqual(sum("/season/1" in u for u in calls), 2)
        self.assertTrue(any("language=ru-RU" in u for u in calls if "/season/1" in u))
        self.assertTrue(any("language=en-US" in u for u in calls if "/season/1" in u))
        with patch("tmdb.http_json") as http:
            self.assertFalse(self.meta.request_episode_ratings(show, [1]))
            http.assert_not_called()

    def test_offline_mode_stops_rating_and_still_requests(self):
        self.meta.allow_downloads(False)
        with patch("tmdb.http_json") as http:
            self.assertFalse(self.meta.request_episode_ratings(self.show, [2]))
            http.assert_not_called()
        self.assertFalse(self.meta.is_fetching())

    def test_env_reader_returns_omdb_key_without_logging(self):
        env = self.root / ".env"
        env.write_text('TMDB_BEARER_TOKEN="tmdb-test"\nOMDB_API_KEY=omdb-test\n', encoding="utf-8")
        self.assertEqual(read_env_value(str(env), "TMDB_BEARER_TOKEN"), "tmdb-test")
        self.assertEqual(read_omdb_key(str(env)), "omdb-test")


class EpisodeRatingsViewModelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.meta = MetadataService({"control_dir": temp.name})
        self.meta._token = lambda: ""
        self.meta._omdb_key = lambda: ""
        now = int(time.time())
        self.meta.cache.data["shows"]["signal"] = {
            "tmdb_id": 990091, "title": "Девятый сигнал", "updated": now,
            "year": 2011, "genres": ["Драма"], "rating": 8.5,
        }
        image_dir = pathlib.Path(temp.name) / "cache" / "images"
        image_dir.mkdir(parents=True, exist_ok=True)
        (image_dir / "still_990091_2_1.jpg").write_bytes(b"jpeg")
        self.meta.cache.data["episode_ratings"]["signal"] = {
            "tmdb_id": 990091, "imdb_id": "tt0000919",
            "seasons": {"2": {"updated": now, "source": "omdb", "stills_checked": True,
                              "titles_checked": True, "episodes": {
                "1": {"rating": 8.4, "votes": 0, "source": "IMDb", "still": "still_990091_2_1.jpg",
                      "title": "Первый спутник"},
                "2": {"title": "Старая обсерватория"},
            }}},
        }
        self.show = {
            "id": "signal", "folder": "SIGNAL", "kind": "series",
            "episodes": [
                {"id": "e1", "path": "D:/Series/SIGNAL/S02E01.mkv", "filename": "SIGNAL.S02E01.mkv",
                 "label": "S02E01", "season": 2, "episode": 1},
                {"id": "e2", "path": "D:/Series/SIGNAL/S02E02.mkv", "filename": "SIGNAL.S02E02.mkv",
                 "label": "S02E02", "season": 2, "episode": 2},
            ],
            "seasons": [{"season": 2, "label": "Сезон 2", "episode_count": 2, "completed_episode_count": 0}],
            "episode_count": 2,
        }

    def test_show_view_episode_rating_fields(self):
        view = vm.build_show_view(self.show, self.meta)
        episodes = view["seasons"][0]["episodes"]
        self.assertEqual(
            {k: episodes[0][k] for k in ("hasRating", "rating", "ratingText", "ratingVotes", "ratingSource")},
            {"hasRating": True, "rating": 8.4, "ratingText": "8.4", "ratingVotes": 0, "ratingSource": "IMDb"},
        )
        self.assertTrue(episodes[0]["stillUrl"].startswith("file:///"))
        self.assertIn("still_990091_2_1.jpg", episodes[0]["stillUrl"])
        self.assertEqual(episodes[0]["episodeTitle"], "Первый спутник")
        self.assertEqual(episodes[1]["episodeTitle"], "Старая обсерватория")
        self.assertEqual(
            {k: episodes[1][k] for k in ("hasRating", "rating", "ratingText", "ratingVotes", "ratingSource", "stillUrl")},
            {"hasRating": False, "rating": 0.0, "ratingText": "", "ratingVotes": 0, "ratingSource": "", "stillUrl": ""},
        )

    def test_player_current_rating_fields(self):
        ep = self.show["episodes"][0]
        ep2 = self.show["episodes"][1]
        index = {
            normalize_key(ep["path"]): {"show": self.show, "episode": ep, "next": ep2},
            normalize_key(ep2["path"]): {"show": self.show, "episode": ep2, "next": None},
        }
        raw = dict(default_state(), running=True, connected=True, idle=False,
                   path=ep["path"], duration=900, position=10, volume=50)
        view = vm.build_player_view(raw, index, self.meta)
        self.assertEqual(
            {k: view["current"][k] for k in ("hasRating", "rating", "ratingText", "ratingVotes", "ratingSource")},
            {"hasRating": True, "rating": 8.4, "ratingText": "8.4", "ratingVotes": 0, "ratingSource": "IMDb"},
        )
        self.assertTrue(view["current"]["stillUrl"].startswith("file:///"))
        self.assertIn("still_990091_2_1.jpg", view["current"]["stillUrl"])
        self.assertEqual(view["current"]["episodeTitle"], "Первый спутник")
        self.assertEqual(view["current"]["subtitle"], "S02E01 · Первый спутник")
        self.assertEqual(view["nextLabel"], "S02E02 · Старая обсерватория")
        self.assertEqual(view["current"]["next"]["title"], "Старая обсерватория")
        raw2 = dict(raw, path="D:/Series/SIGNAL/S02E02.mkv")
        second = vm.build_player_view(raw2, index, self.meta)
        self.assertFalse(second["current"]["hasRating"])
        self.assertEqual(second["current"]["ratingText"], "")
        self.assertEqual(second["current"]["subtitle"], "S02E02 · Старая обсерватория")
        external = vm.build_player_view(dict(raw, path="D:/Other/clip.mkv"), index, self.meta)
        self.assertFalse(external["current"]["hasRating"])
        self.assertEqual(external["current"]["subtitle"], "clip · clip.mkv")

    def test_movie_view_and_player_use_real_title(self):
        movie_show = {
            "id": "movie-1", "folder": "Movie.2024.1080p", "kind": "movie",
            "episodes": [{"id": "m1", "path": "D:/Films/Movie.2024.1080p.mkv",
                          "filename": "Movie.2024.1080p.mkv", "label": "Фильм",
                          "season": 0, "episode": 0}],
            "seasons": [{"season": 0, "label": "Фильм", "episode_count": 1, "completed_episode_count": 0}],
            "episode_count": 1,
        }
        self.meta.cache.data["shows"]["movie:movie 2024 1080p"] = {
            "title": "Настоящее кино", "original_title": "Real Movie", "year": 2024,
            "updated": int(time.time()),
        }
        view = vm.build_show_view(movie_show, self.meta)
        self.assertEqual(view["displayTitle"], "Настоящее кино")
        self.assertEqual(view["seasons"][0]["episodes"][0]["episodeTitle"], "")
        ep = movie_show["episodes"][0]
        index = {normalize_key(ep["path"]): {"show": movie_show, "episode": ep, "next": None}}
        raw = dict(default_state(), running=True, connected=True, idle=False,
                   path=ep["path"], filename=ep["filename"], duration=6000, position=10, volume=50)
        player = vm.build_player_view(raw, index, self.meta)
        current = player["current"]
        self.assertEqual(current["showTitle"], "Настоящее кино")
        self.assertEqual(current["episodeTitle"], "")
        self.assertEqual(current["subtitle"], "Фильм · 2024")
        self.assertTrue(current["metaAvailable"])


if __name__ == "__main__":
    unittest.main()

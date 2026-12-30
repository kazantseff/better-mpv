import json
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from tmdb import MetadataService


class MetadataTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.meta = MetadataService({"control_dir": temp.name})
        self.meta._token = Mock(return_value="")
        self.show = {"folder": "Example"}

    def test_provider_status_omits_raw_exceptions_and_distinguishes_unchecked(self):
        from io import BytesIO
        from urllib.error import HTTPError, URLError
        from metadata.providers import _probe_http
        from viewmodel import build_providers

        url = "https://example.invalid"
        body = BytesIO(b"private")
        cases = [
            (HTTPError(url, 401, "private", {}, body), "unauthorized"),
            (URLError(TimeoutError("private")), "timeout"),
            (OSError("private"), "network"),
        ]
        for error, status in cases:
            with patch("metadata.providers.urllib.request.urlopen", side_effect=error):
                report = _probe_http(url)
            self.assertNotIn("private", str(report))
            self.assertFalse(report["ok"])
            self.assertEqual(report["status"], status)
        self.assertTrue(body.closed)
        rows, _ = build_providers({"providers": {"tmdb": report, "aniskip": {"ok": True}}})
        self.assertEqual([row["badgeClass"] for row in rows], ["bad", "", "ok"])
        self.assertFalse(rows[1]["checked"])

    def test_artwork_rejects_excess_chunks_without_overwriting_cached_file(self):
        from pathlib import Path
        from metadata.providers import _download_file

        destination = Path(self.meta.cache_dir) / "cover.jpg"
        destination.parent.mkdir(exist_ok=True)
        destination.write_bytes(b"old")
        with patch("metadata.providers.urllib.request.urlopen") as request:
            read = request.return_value.__enter__.return_value.read
            read.return_value = b"x" * 65536
            self.assertFalse(_download_file("https://example.invalid", destination))
            self.assertEqual(read.call_count, 193)
            self.assertEqual(destination.read_bytes(), b"old")
            read.side_effect = [b"a", b"b", b""]
            self.assertTrue(_download_file("https://example.invalid", destination))
            self.assertEqual(destination.read_bytes(), b"ab")

    def test_fresh_resized_art_upgrades_by_existing_id_once_in_both_languages(self):
        meta = self.meta
        meta._token.return_value = "synthetic"
        meta.image_dir.mkdir(parents=True)
        for language, kind, category, number in (("ru", "series", "tv", 37), ("en", "movie", "movie", 42),
                                                  ("en", "anime", "tv", 73)):
            with self.subTest(kind=kind):
                meta.set_language(language)
                show = dict(folder="Sample " + kind, kind=kind)
                key = meta.cache_key(show)
                suffix = ("en_" if language == "en" else "") + ("movie_" if category == "movie" else "") + str(number)
                poster = meta.image_dir / f"poster_{suffix}.jpg"
                backdrop = meta.image_dir / f"backdrop_{suffix}.jpg"
                for path in (poster, backdrop):
                    path.write_bytes(b"small")
                meta.cache.data["shows"][key] = dict(tmdb_id=number, updated=time.time(), status="Ended",
                                                     poster_file=poster.name, backdrop_file=backdrop.name)
                self.assertTrue(meta.needs_refresh(show))
                self.assertEqual(meta.backdrop_file(show), backdrop)

                def download(url, target):
                    target.write_bytes(b"original")
                    return True

                details = dict(id=number, status="Ended", poster_path="/cover.jpg", backdrop_path="/wide.jpg")
                with patch("tmdb.http_json", return_value=details) as request, \
                        patch("tmdb._download_file", side_effect=download) as fetch:
                    meta.ensure_show(show)
                    meta.ensure_show(show)
                    self.assertFalse(meta.needs_refresh(show))
                    request.assert_called_once()
                    self.assertIn(f"/{category}/{number}?", request.call_args.args[0])
                    self.assertEqual([urlsplit(call.args[0]).path for call in fetch.call_args_list],
                                     ["/t/p/original/cover.jpg", "/t/p/original/wide.jpg"])
                    self.assertEqual(meta.poster_file(show).read_bytes(), b"original")
                    self.assertEqual(meta.backdrop_file(show).read_bytes(), b"original")
                    self.assertNotEqual(meta.backdrop_file(show), backdrop)
                    self.assertEqual(meta.pick_poster("", f"{category}:{number}", meta.cache_epoch, False),
                                     meta.poster_file(show).resolve().as_uri())
                reopened = MetadataService(dict(meta.settings, language=language))
                reopened.allow_downloads(False)
                self.assertEqual(reopened.backdrop_file(show), meta.backdrop_file(show))
                self.assertFalse(reopened.needs_refresh(show))

    def test_offline_title_art_prefers_original_across_lookup_keys(self):
        meta = self.meta
        meta.image_dir.mkdir(parents=True)
        meta.allow_downloads(False)
        alias = dict(folder="Alternate name", tmdb_ref="tv:42")
        for field, read in (("poster", meta.poster_file), ("backdrop", meta.backdrop_file)):
            resized = meta.image_dir / f"{field}_42.jpg"
            original = meta.image_dir / ("original_" + resized.name)
            resized.write_bytes(b"small")
            for show, path in ((self.show, resized), (alias, original)):
                entry = meta.cache.data["shows"].setdefault(meta.cache_key(show), dict(tmdb_id=42))
                entry[field + "_file"] = path.name
            self.assertEqual(read(alias), resized)
            original.write_bytes(b"large")
            self.assertEqual(read(self.show), original)
            self.assertEqual(read(alias), original)

    def test_original_failure_keeps_cached_poster_and_uses_resized_backdrop(self):
        meta = self.meta
        meta._token.return_value = "synthetic"
        meta.image_dir.mkdir(parents=True)
        poster = meta.image_dir / "poster_76.jpg"
        poster.write_bytes(b"existing")
        show = dict(self.show, tmdb_ref="tv:76")

        def download(url, path):
            if "/original/" in url:
                return False
            path.write_bytes(b"resized")
            return True

        details = dict(id=76, poster_path="/cover.jpg", backdrop_path="/wide.jpg")
        with patch("tmdb.http_json", return_value=details), patch("tmdb._download_file", side_effect=download) as fetch:
            meta.ensure_show(show)
            self.assertEqual(meta.poster_file(show).read_bytes(), b"existing")
            self.assertEqual(meta.backdrop_file(show).read_bytes(), b"resized")
            self.assertEqual(fetch.call_count, 3)
            self.assertFalse(meta.needs_refresh(show))

    def test_saved_pick_reuses_old_art_offline_then_upgrades_without_a_lookup(self):
        from tmdb import IMAGE_BASE

        meta = self.meta
        meta.image_dir.mkdir(parents=True)
        old = meta.image_dir / "pick_sample.jpg"
        old.write_bytes(b"small")
        url = IMAGE_BASE + "/w342/sample.jpg"

        def download(source, target):
            target.write_bytes(b"large")
            return True

        with patch("tmdb._download_file", side_effect=download) as fetch:
            self.assertEqual(meta.pick_poster(url, "", meta.cache_epoch, False), old.resolve().as_uri())
            fetch.assert_not_called()
            updated = meta.pick_poster(url, "", meta.cache_epoch, True)
            self.assertTrue(updated)
            self.assertNotEqual(updated, old.resolve().as_uri())
            self.assertEqual(updated, meta.pick_poster(url, "", meta.cache_epoch, False))
            self.assertEqual(fetch.call_args.args[0], IMAGE_BASE + "/original/sample.jpg")
            fetch.assert_called_once()

    def test_calendar_splits_continuous_anime_numbers_without_splitting_short_breaks(self):
        from datetime import date, timedelta
        from tmdb import ProviderError

        self.meta._token.return_value = "synthetic"
        start = date(2031, 1, 1)
        dates = [start + timedelta(days=offset + 7 * i)
                 for offset, size in [(0, 10), (340, 13), (820, 9), (980, 4)] for i in range(size)]
        episodes = [dict(id=100 + i, season_number=1, episode_number=i, air_date=day.isoformat())
                    for i, day in enumerate(dates, 1)]
        details = dict(id=19, original_language="ja", genres=[dict(id=16)],
                       next_episode_to_air=episodes[-4], number_of_seasons=1)

        def schedule(show, response, *extra):
            with patch("tmdb.http_json", side_effect=[show, dict(episodes=episodes), response, *extra]):
                return self.meta.upcoming(19, dates[-4])

        expected = [dict(day=d.isoformat(), label=f"S03E{i:02}") for i, d in enumerate(dates[-4:], 10)]
        self.assertEqual(schedule(details, {"results": []}), expected)
        group = dict(id="abc123", type=7, group_count=3)
        groups = [dict(order=i, episodes=episodes[a:b])
                  for i, (a, b) in enumerate([(0, 10), (10, 23), (23, len(episodes))], 1)]
        # A TV order can supply a split even if broadcast dates are incomplete.
        groups.append(dict(order=0, episodes=[dict(id=1010, season_number=0)]))
        episodes[22]["air_date"] = None
        self.assertEqual(schedule(details, ProviderError("HTTP 503"))[0]["label"], "S01E33")
        self.assertEqual(schedule(details, {"results": [group]}, {"groups": groups}), expected)
        with patch.dict(episodes[22], id=None):
            self.assertEqual(schedule(details, {"results": [group]}, {"groups": groups})[0]["label"], "S01E33")
        groups[2]["episodes"].pop(0)
        self.assertEqual(schedule(details, {"results": [group]}, {"groups": groups})[0]["label"], "S01E33")
        episodes[22]["air_date"] = dates[22].isoformat()
        episodes.append(dict(id=211, season_number=1, episode_number=len(episodes) + 1, air_date=None))
        self.assertEqual(schedule(details, {"results": []}), expected)
        for other in (dict(details, original_language="en"), dict(details, genres=[])):
            self.assertEqual(schedule(other, {})[0]["label"], "S01E33")

    def test_calendar_does_not_turn_six_broadcast_blocks_into_six_seasons(self):
        from datetime import date, timedelta

        self.meta._token.return_value = "synthetic"
        start = date(2031, 1, 1)
        days = [start + timedelta(days=offset + 7 * i)
                for offset in (0, 42, 390, 432, 805, 930) for i in range(6)]
        episodes = [dict(id=100 + i, season_number=1, episode_number=i, air_date=d.isoformat())
                    for i, d in enumerate(days, 1)]
        show = dict(id=19, original_language="ja", genres=[dict(id=16)], number_of_seasons=1)
        groups = [dict(order=i, episodes=episodes[i * 6:i * 6 + 6]) for i in range(6)]
        expected = [f"S03E{n:02}" for n in range(7, 13)]
        for incomplete in (False, True):
            if incomplete:
                episodes[23]["air_date"] = None
            responses = [show, dict(episodes=episodes), dict(results=[dict(id="abc", type=7, group_count=6)]),
                         dict(groups=groups)]
            with patch("tmdb.http_json", side_effect=responses) as fetch:
                result = self.meta.upcoming(19, days[30])
            self.assertEqual([item["label"] for item in result], expected)
            self.assertEqual(fetch.call_count, 4 if incomplete else 2)

    def test_calendar_keeps_single_run_and_restarts_at_second_anime_season(self):
        from datetime import date, timedelta

        self.meta._token.return_value = "synthetic"
        start = date(2031, 1, 1)
        episodes = [dict(id=i, season_number=1, episode_number=i,
                         air_date=(start + timedelta(days=7 * i)).isoformat()) for i in range(1, 21)]
        show = dict(id=19, number_of_seasons=1, original_language="ja", genres=[dict(id=16)])
        with patch("tmdb.http_json", side_effect=[show, dict(episodes=episodes), {"results": []}]):
            self.assertEqual(self.meta.upcoming(19, start)[-1]["label"], "S01E20")
        episodes[-1]["air_date"] = date(2032, 1, 1).isoformat()
        with patch("tmdb.http_json", side_effect=[show, dict(episodes=episodes), {"results": []}]):
            self.assertEqual(self.meta.upcoming(19, start)[-1]["label"], "S02E01")

    def test_upcoming_episodes_include_today_and_deduplicate_the_next_air_date(self):
        from datetime import date
        self.meta._token.return_value = "synthetic"
        today = date(2035, 6, 8)
        first = dict(season_number=2, episode_number=4, air_date="2035-06-08")
        future = dict(season_number=3, episode_number=1, air_date="2035-12-01")
        details = dict(id=19, next_episode_to_air=first, number_of_seasons=3, original_language="ja",
                       genres=[dict(id=16)],
                       seasons=[dict(season_number=3, air_date=future["air_date"])])
        second = dict(episodes=[first, dict(first, episode_number=3, air_date="2035-06-07"),
                                dict(first, episode_number=5, air_date=None)])
        with patch("tmdb.http_json", side_effect=[details, second, dict(episodes=[future])]) as fetch:
            self.assertEqual(self.meta.upcoming(19, today), [
                dict(day="2035-06-08", label="S02E04"), dict(day="2035-12-01", label="S03E01")])
            self.assertIn("/tv/19/season/3?", fetch.call_args.args[0])

    def test_ongoing_series_upgrades_by_id_and_refreshes_after_a_day(self):
        self.meta._token.return_value = "synthetic"
        key = self.meta.cache_key(self.show)
        old = dict(tmdb_id=45, episodes=2, status="Returning Series", updated=time.time())
        self.meta.cache.data["shows"][key] = old
        self.assertTrue(self.meta.cached(self.show)["ongoing"])
        self.assertTrue(self.meta.needs_refresh(self.show))
        next_air = dict(season_number=1, episode_number=3, air_date="2098-04-15", name="Unreleased title")
        last_air = dict(season_number=1, episode_number=2, air_date="2020-04-01")
        scheduled = dict(id=45, number_of_episodes=2, next_episode_to_air=next_air, last_episode_to_air=last_air)
        ended = dict(id=45, number_of_episodes=3, status="Ended", next_episode_to_air=None)
        with patch("tmdb.http_json", side_effect=[scheduled, ended]) as request:
            entry = self.meta.ensure_show(self.show)
            self.assertIn("/tv/45?", request.call_args.args[0])
            self.assertTrue(entry["ongoing"])
            self.assertFalse(self.meta.needs_refresh(self.show))
            self.assertNotIn("Unreleased title", self.meta.meta_path.read_text(encoding="utf-8"))
            offline = MetadataService(self.meta.settings)
            offline.allow_downloads(False)
            self.assertTrue(offline.cached(self.show)["ongoing"])
            self.assertEqual(offline.cached(self.show)["next_episode_to_air"]["air_date"], "2098-04-15")
            self.assertEqual(offline.cached(self.show)["last_episode_to_air"], last_air)
            with patch("metadata.refresh.time.time", return_value=entry["updated"] + 86401):
                self.assertTrue(self.meta.needs_refresh(self.show))
                final = self.meta.ensure_show(self.show)
            self.assertFalse(final["ongoing"])
            self.assertIsNone(final["next_episode_to_air"])
            self.assertEqual(final["episodes"], 3)
            self.assertFalse(self.meta.needs_refresh(self.show, final["updated"] + 86401))
            self.assertEqual(request.call_count, 2)

    def test_existing_ongoing_cache_upgrades_once_and_keeps_dates_on_failed_refresh(self):
        self.meta._token.return_value = "synthetic"
        key = self.meta.cache_key(self.show)
        self.meta.cache.data["shows"][key] = dict(tmdb_id=37, ongoing=True, updated=time.time())
        self.assertTrue(self.meta.needs_refresh(self.show))
        upcoming = dict(season_number=2, episode_number=1, air_date="2097-08-03")
        with patch("tmdb.http_json", return_value=dict(id=37, next_episode_to_air=upcoming)) as request:
            self.meta.ensure_show(self.show)
            self.assertIn("/tv/37?", request.call_args.args[0])
        self.assertFalse(self.meta.needs_refresh(self.show))
        with patch("tmdb.http_json", return_value=None):
            self.meta.ensure_show(self.show, force=True)
        self.assertEqual(self.meta.cached(self.show)["next_episode_to_air"], upcoming)

    def test_corrected_identity_takes_precedence_over_episode_mapping(self):
        show = dict(self.show, tmdb_ref="tv:42", kind="series")
        with patch.object(self.meta.cache, "mapping_for", return_value={"tmdb_id": 88}):
            self.assertEqual(self.meta.episodes.tmdb_id_for(self.meta.cache_key(show), show), 42)
            self.assertEqual(self.meta.series_id(show), 42)

    def test_missing_credentials_do_not_launch_worker(self):
        self.assertFalse(self.meta.prefetch([self.show] * 100))
        self.meta._token.assert_called_once()
        self.assertFalse(self.meta.is_fetching())

    def test_release_search_cleans_tags_and_checks_alternate_titles_by_format(self):
        for folder, category, query, year_key in (
            ("[Group] Sample_Name.S02.[WEB-DL 1080p]", "tv", "Sample Name", ""),
            ("Дальний.Берег (2017) Сезон 1 [720p]", "tv", "Дальний Берег", "first_air_date_year"),
            ("Example.Film.2011.Blu-Ray.x264", "movie", "Example Film", "primary_release_year"),
        ):
            with self.subTest(folder=folder):
                def search(url, *args, **kwargs):
                    path = urlsplit(url).path
                    if path.endswith("/search/" + category):
                        params = parse_qs(urlsplit(url).query)
                        self.assertEqual(params["query"], [query])
                        if year_key:
                            self.assertEqual(params[year_key], ["2011" if category == "movie" else "2017"])
                        return dict(results=[dict(id=12, name="遠い岸")])
                    self.assertTrue(path.endswith(f"/{category}/12/alternative_titles"))
                    return {"titles" if category == "movie" else "results": [dict(title=query.upper())]}

                with patch("tmdb.http_json", side_effect=search) as request:
                    self.assertEqual(self.meta.lookup.search_show(folder, "synthetic", category), 12)
                    self.assertEqual(sum("alternative_titles" in c.args[0] for c in request.call_args_list), 1)

    def test_release_search_requires_unique_evidence(self):
        def search(url, *args, **kwargs):
            if "/search/" in url:
                return dict(results=[dict(id=1, name="遠い岸"), dict(id=2, name="小さな駅")])
            return dict(results=[dict(title="Sample Name")])

        with patch("tmdb.http_json", side_effect=search):
            self.assertIsNone(self.meta.lookup.search_show("Sample Name [WEBRip]", "synthetic"))
            self.assertIsNone(self.meta.lookup.search_show("Sample [WEBRip]", "synthetic"))
        with patch("tmdb.http_json", return_value=dict(results=[dict(id=1, name="1984")])) as request:
            self.assertEqual(self.meta.lookup.search_show("1984 [1080p]", "synthetic"), 1)
            self.assertEqual(request.call_count, 1)
            self.assertEqual(parse_qs(urlsplit(request.call_args.args[0]).query)["query"], ["1984"])

    def test_release_search_respects_year_and_limits_alias_requests(self):
        versions = [dict(id=i, name="Sample", first_air_date=f"201{i}-01-01") for i in range(1, 4)]
        with patch("tmdb.http_json", return_value=dict(results=versions)):
            self.assertIsNone(self.meta.lookup.search_show("Sample [1080p]", "synthetic"))
            self.assertEqual(self.meta.lookup.search_show("Sample (2012) [1080p]", "synthetic"), 2)
            self.assertIsNone(self.meta.lookup.search_show("Sample (2020) [1080p]", "synthetic"))

        candidates = [dict(id=i, name="遠い岸") for i in range(1, 5)]
        with patch("tmdb.http_json", return_value=dict(results=candidates)) as request:
            self.assertIsNone(self.meta.lookup.search_show("Ambiguous [720p]", "synthetic"))
            self.assertEqual(request.call_count, 2)

    def test_suggestions_recover_repetition_and_rank_remakes(self):
        self.meta._token.return_value = "synthetic"
        queries = []

        def search(url, *args, **kwargs):
            params = parse_qs(urlsplit(url).query)
            self.assertEqual(params["language"], ["ru-RU"])
            queries.append(params["query"][0])
            if queries[-1] != "лунная дорога":
                return {"results": []}
            return {"results": [dict(id=i, title="Лунная дорога", release_date=str(y))
                                for i, y in enumerate([1998, 2019], 1)]}

        with patch("tmdb.http_json", search):
            rows = self.meta.suggest_titles("movie", "Лунная доррога (2019)", lambda: False)
        self.assertEqual([row["ref"] for row in rows], ["movie:2", "movie:1"])
        self.assertLessEqual(len(queries), 4)

    def test_suggestions_partial_title_fuzzy_search_and_anime_formats(self):
        self.meta._token.return_value = "synthetic"
        tv = dict(id=14, name="Synthetic Island", media_type="tv", genre_ids=[16])
        film = dict(id=14, title="Synthetic Island", media_type="movie", genre_ids=[16])
        hits = {"results": [tv, film, dict(film, id=22, genre_ids=[18]),
                            dict(tv, media_type="person"), dict(tv, id=13, adult=True)]}
        with patch("tmdb.http_json", side_effect=[{"results": []}, hits]) as get:
            rows = self.meta.suggest_titles("anime", "Synthetic Islnad", lambda: False)
            self.assertIn("/search/multi?", get.call_args.args[0])
            self.assertEqual({row["ref"] for row in rows}, {"tv:14", "movie:14"})
        with patch("tmdb.http_json", return_value={"results": [tv]}) as get:
            self.assertTrue(self.meta.suggest_titles("series", "Synt", lambda: False))
            self.assertEqual(get.call_count, 1)
            self.assertIn("/search/tv?", get.call_args.args[0])
            self.assertFalse(self.meta.suggest_titles("series", "Synt", lambda: True))
            self.meta.allow_downloads(False)
            self.assertFalse(self.meta.suggest_titles("series", "Synt", lambda: False))
            self.assertEqual(get.call_count, 1)

    def test_pinned_anime_movie_bypasses_title_search_and_keeps_language_caches(self):
        self.meta._token.return_value = "synthetic"
        show = dict(folder="Sample", kind="anime", fileless=True, tmdb_ref="movie:56")
        self.assertNotEqual(self.meta.cache_key(show), self.meta.cache_key(dict(show, tmdb_ref="tv:56")))
        with patch("tmdb.http_json", side_effect=[dict(id=56, title="Образец"), dict(id=56, title="Sample")]) as get:
            self.assertEqual(self.meta.ensure_show(show)["title"], "Образец")
            self.meta.set_language("en")
            self.assertEqual(self.meta.ensure_show(show)["title"], "Sample")
            self.assertEqual(get.call_count, 2)
            self.assertIn("/movie/56?language=en-US", get.call_args.args[0])
            self.meta.set_language("ru")
            self.assertEqual(self.meta.cached(show)["title"], "Образец")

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

    def test_disable_downloads_stops_search_retries_and_pending_artwork(self):
        self.meta._token.return_value = "synthetic"
        self.meta.cache_dir.mkdir()
        epoch = self.meta.cache_epoch

        def disable(*args, **kwargs):
            self.meta.allow_downloads(False)
            return {"results": []}

        with patch("tmdb.http_json", side_effect=disable) as search, patch("tmdb._download_file") as image:
            self.assertIsNone(self.meta.ensure_show(self.show))
            self.assertEqual(search.call_count, 1)
            self.assertFalse(self.meta._download_image("offline", "cover.jpg", epoch))
            image.assert_not_called()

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
        self.assertTrue(self.meta.refresh._recently_failed("example", time.time()))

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
        worker = self.meta.refresh._worker
        self.meta.clear_cache()
        self.meta.prefetch([self.show])
        release.set()
        worker.join(timeout=3)
        self.assertEqual(calls, [0, 1])
        self.assertEqual(self.meta.cached(self.show)["title"], "1")

    def test_malformed_fields_and_future_cache_time(self):
        self.meta.cache.data["shows"]["example"] = {
            "title": ["broken"], "genres": [None, {}, "Sample"], "rating": 10**400,
            "updated": 2 * time.time(), "tmdb_id": ["invalid"],
        }
        cached = self.meta.cached(self.show)
        self.assertIsNone(cached["rating"])
        self.assertIsNone(cached["tmdb_id"])
        self.assertFalse(cached["title"])
        self.assertEqual(cached["genres"], ["Sample"])
        self.assertTrue(self.meta.needs_refresh(self.show))

    def test_deeply_nested_cache_is_ignored(self):
        self.meta.cache_dir.mkdir()
        self.meta.meta_path.write_text("[" * 10000 + "]" * 10000)
        self.assertEqual(self.meta.cache._load_meta()["shows"], {})

    def test_prefetch_batches_writes_even_when_last_lookup_fails(self):
        self.meta._token.return_value = "synthetic"
        self.meta._fetch_metadata = lambda show, epoch: None if show["folder"] == "Last" else dict(title=show["folder"])
        shows = [dict(folder=f"Sample {i}") for i in range(100)]
        with patch("metadata.cache.json.dump", wraps=json.dump) as write:
            with self.meta.cache.lock:
                self.assertTrue(self.meta.prefetch([*shows, dict(folder="Last")]))
                worker = self.meta.refresh._worker
            worker.join(3)
            self.assertFalse(self.meta.is_fetching())
            self.assertEqual(self.meta.generation, 100)
            self.assertEqual(write.call_count, 1)
        self.assertEqual(len(self.meta.cache._load_meta()["shows"]), 100)

    def test_deferred_write_checkpoints_and_respects_clear(self):
        cache = self.meta.cache
        with patch("metadata.cache.time.monotonic", return_value=10) as clock:
            with cache.disk_lock, cache.lock:
                cache.data["shows"]["sample"] = {"title": "Sample"}
                cache.publish_locked("sample")
            cache.flush(pending=True)
            self.assertFalse(cache.meta_path.exists())
            clock.return_value += 6
            cache.flush(pending=True)
            self.assertTrue(cache.meta_path.exists())
        with cache.disk_lock, cache.lock:
            cache.publish_locked("sample")
        cache.clear_cache()
        cache.flush()
        self.assertFalse(cache.meta_path.exists())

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
        worker = self.meta.refresh._worker
        self.meta.prefetch([self.show, {"folder": "Other"}])
        release.set()
        worker.join(timeout=3)
        self.assertEqual(calls, ["Example", "Other"])
        self.assertFalse(self.meta.is_fetching())
        self.assertEqual(self.meta.cache_info()["metadata_entries"], 2)

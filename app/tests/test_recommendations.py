"""Synthetic plan login, session renewal and recommendation failures. No external traffic."""
from io import BytesIO
import json
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock
from urllib.parse import parse_qs, urlsplit, urlencode
from urllib.request import build_opener, ProxyHandler
from urllib.error import HTTPError

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

import chatgpt as cg
from journal import Journal
from recommendations import enrich, parse_cards, viewing


def reply(**fields):
    return BytesIO(json.dumps(fields).encode())


class CollectionTests(unittest.TestCase):
    def test_aliases_ids_unknown_years_and_media_formats(self):
        from recommendations.cards import fresh_picks

        def pick(title, year=2020, media='tv', **extra):
            return dict(title=title, year=year, kind='anime', format=media, **extra)

        library = [dict(kind='series', displayTitle='Local', originalTitle='雲の駅',
                        folder='Cloud_Station.2020.1080p', year=0)]
        backlog = [pick('Saved', tmdbRef='tv:42'), pick('Manual', year=''),
                   pick('Alternate', originalTitle='遠い町')]
        repeats = [pick('Cloud Station'), pick('Translation', originalTitle='雲の駅'),
                   pick('Other', tmdbRef='tv:42'), pick('MANUAL'), pick('遠い町')]
        keep = [pick('Cloud Station', 2021), pick('Manual', media='movie'),
                pick('Saved', tmdbRef='tv:43')]
        self.assertEqual(fresh_picks(repeats + keep, library, backlog), keep)
        self.assertEqual(fresh_picks([pick('Renamed', tmdbRef='tv:43')], [], [], [('First', keep)]), [])


class PlanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.plan = cg.Plan(tmp.name)
        self.cancel = threading.Event()

    def test_browser_callback_checks_state_and_issued_client(self):
        def browser(url):
            params = parse_qs(urlsplit(url).query)
            self.assertEqual(params["client_id"], [cg.DYNAMIC])
            self.assertEqual(params["code_challenge_method"], ["S256"])
            self.assertIn(cg.PLAN, params["scope"][0].split())
            callback = params["redirect_uri"][0]
            self.assertEqual(urlsplit(callback).hostname, "127.0.0.1")
            def respond():
                opener = build_opener(ProxyHandler({}))
                try:
                    opener.open(callback + "?state=wrong&code=ignored", timeout=3)
                except HTTPError as exc:
                    exc.close()
                query = urlencode(dict(code="test-code", state=params["state"][0], client_id="issued"))
                with opener.open(callback + "?" + query, timeout=3):
                    pass
            threading.Thread(target=respond, daemon=True).start()
            return True

        with patch.object(cg.webbrowser, "open", browser):
            form, nonce = cg.authorize("test-host", None, self.cancel)
        self.assertTrue(nonce)
        self.assertEqual(form["client_id"], "issued")
        self.assertEqual(form["code"], "test-code")

    def test_identity_validation(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        token = jwt.encode(dict(iss=cg.AUTH, aud="issued", sub="sample", nonce="unique",
                                exp=int(time.time()) + 500), key, algorithm="RS256")
        with patch.object(jwt.PyJWKClient, "get_signing_key_from_jwt", return_value=Mock(key=key.public_key())):
            self.assertEqual(cg.identity(token, "issued", "unique", None)["subject"], "sample")
            for args in [("wrong", "unique", None), ("issued", "wrong", None), ("issued", "unique", "other")]:
                with self.assertRaises(cg.Failure):
                    cg.identity(token, *args)

    @patch("chatgpt.request")
    def test_refuse_missing_plan_scope(self, request):
        request.return_value = reply(scope="openid", access_token="synthetic", expires_in=600)
        with self.assertRaisesRegex(cg.Failure, "auth"):
            cg.exchange({"client_id": "test"})

    @patch("chatgpt.identity")
    @patch("chatgpt.exchange")
    @patch("chatgpt.authorize")
    def test_registration_reused_after_signout_and_failed_login_preserves_it(self, authorize, exchange, identity):
        authorize.return_value = (dict(client_id="sample"), "nonce")
        exchange.return_value = dict(id_token="sample-token")
        identity.return_value = dict(client_id="sample", subject="one", email="test@example.invalid")
        self.assertTrue(self.plan.run("login", self.cancel, 0)["welcome"])
        host, client, _ = authorize.call_args.args
        self.assertIsNone(client)
        self.plan.run("logout", self.cancel)
        identity.side_effect = cg.Failure("auth")
        with self.assertRaises(cg.Failure):
            self.plan.run("login", self.cancel, 0)
        authorize.assert_called_with(host, "sample", self.cancel)
        self.assertNotIn("tokens", self.plan.store.read())
        identity.side_effect = None
        self.assertFalse(self.plan.run("login", self.cancel, 0)["welcome"])
        self.assertEqual(len(self.plan.store.read()["registrations"]), 1)

    @patch("chatgpt.request")
    def test_model_catalog_and_explicit_selection(self, request):
        self.plan.store.save(dict(client_id="sample", tokens=dict(
            expires=time.time() + 3600, access="test", scope=cg.PLAN)))
        instant, astra = cg.PRESETS
        base = cg.PRESETS[instant]["base"]
        catalog = [dict(visibility="list", slug=slug) for slug in ("other", base, astra, instant)]
        stream = b'data: {"type":"response.completed"}\n'
        request.side_effect = [reply(models=catalog), reply(models=catalog), BytesIO(stream),
                               reply(models=catalog), BytesIO(stream), reply(models=catalog[:-1])]
        self.assertEqual(self.plan.run("models", self.cancel)["models"], [instant, astra])
        self.plan.run("ask", self.cancel, dict(input=[], model=astra))
        self.assertEqual(request.call_args.kwargs["body"]["reasoning"], {"effort": "medium"})
        self.plan.run("ask", self.cancel, dict(input=[], model=instant))
        self.assertEqual(request.call_args.kwargs["body"]["model"], instant)
        with self.assertRaisesRegex(cg.Failure, "unavailable"):
            self.plan.run("ask", self.cancel, dict(input=[], model=instant))
        self.assertEqual(request.call_count, 6)

    @patch("chatgpt.request")
    def test_refresh_model_selection_stream_and_logout(self, request):
        self.plan.store.save(dict(client_id="sample", tokens=dict(
            refresh="old", expires=0, access="expired", scope=cg.PLAN)))
        stream = BytesIO(b'data: {"type":"response.output_text.delta","delta":"sample"}\n'
                         b'data: {"type":"response.completed"}\n')
        revoked = BytesIO()
        revoked.status = 200
        request.side_effect = [
            reply(access_token="new", refresh_token="replacement", expires_in=3600),
            reply(models=[dict(visibility="hidden", slug="skip"), dict(visibility="list", slug=next(iter(cg.PRESETS)))]),
            stream, revoked]
        self.assertEqual(self.plan.run("ask", self.cancel, dict(input=[], model=next(iter(cg.PRESETS)))), "sample")
        self.assertEqual(request.call_args.kwargs["body"],
                         dict(input=[], stream=True, store=False, model=next(iter(cg.PRESETS))))
        self.assertEqual(request.call_args.kwargs["access"], "new")
        self.assertNotIn(b"replacement", self.plan.store.path.read_bytes())
        self.plan.run("logout", self.cancel)
        self.assertEqual(request.call_args.kwargs["form"]["token"], "replacement")
        self.assertNotIn("tokens", self.plan.store.read())

    @patch("chatgpt.request")
    def test_bounded_provider_reads(self, request):
        from network_io import JSON_LIMIT
        from tmdb import http_json, ProviderError

        class Response(BytesIO):
            def read(self, size=-1):
                self.read_size = size
                return super().read(size)

        response = Response(b" " * (JSON_LIMIT + 2))
        with patch("metadata.providers.urllib.request.urlopen", return_value=response):
            with self.assertRaises(ProviderError):
                http_json("https://example.invalid")
        self.assertEqual(response.read_size, JSON_LIMIT + 1)
        request.return_value = Response(b" " * (JSON_LIMIT + 2))
        with self.assertRaisesRegex(cg.Failure, "service"):
            cg.exchange({})
        stream = BytesIO(b"x" * 4_100_000)
        with self.assertRaisesRegex(cg.Failure, "incomplete"):
            cg.stream_text(stream)
        self.assertEqual(stream.tell(), 4_000_001)

    def test_incomplete_stream_and_limit(self):
        with self.assertRaisesRegex(cg.Failure, "incomplete"):
            cg.stream_text([b'data: {"type":"response.output_text.delta","delta":"partial"}'])
        with self.assertRaisesRegex(cg.Failure, "limit"):
            cg.stream_text([b'data: {"type":"response.failed","response":{"error":{"code":"usage_limit"}}}'])

    def test_history_is_bounded_and_excludes_paths(self):
        journal = Journal(self.plan.store.path.parent)
        with journal.db() as db:
            db.executemany("INSERT INTO sessions(series, title, path, seconds, started) VALUES(?,?,?,?,?)",
                           [(f"/private/id{i}", f"Film {i}", "/private/file", 300, i) for i in range(120)])
        result = viewing(journal, {})
        self.assertEqual(len(result["recent"]), 80)
        self.assertEqual(result["recent"][0]["minutes"], 5)
        self.assertNotIn("private", json.dumps(result))

    def test_viewing_groups_renamed_titles_before_limiting_results(self):
        journal = Journal(self.plan.store.path.parent)
        with journal.db() as db:
            db.executemany("INSERT INTO sessions(series,title,path,seconds,started,finished) VALUES(?,?,?,?,?,?)",
                           [("stable", "First", "one", 3600, 1, 1), ("stable", "Second", "two", 120, 2, 0),
                            ("", "Separate", "three", 60, 3, 0), ("", "Another", "four", 60, 4, 0)])
        recent = viewing(journal, {})["recent"]
        self.assertEqual(len(recent), 3)
        self.assertEqual(recent[-1], dict(title="Second", minutes=62, finished_at_least_one=True))

    def test_preview_payload_omits_paths_and_private_profile_fields(self):
        from recommendations.profile import request_data
        journal = Journal(self.plan.store.path.parent)
        journal.save_entry("", "movie", "sample/private.mkv", 1, 8)
        profile = dict(title_notes={"id": "private note"}, model_choices={"id": "private model"})
        public = request_data(profile, "Sample", "en", [], journal, {})
        self.assertNotIn("private", json.dumps(public))
        self.assertFalse(public["viewing"]["personal_ratings"])
        self.assertNotIn("viewing", request_data(profile, "Sample", "en", [], journal, None))

    def test_progress_and_genres_without_sessions(self):
        journal = Journal(self.plan.store.path.parent)
        view = dict(id="test", displayTitle="Sample", updated=1, genre="Drama", genres=["Drama"],
                    watchedCount=1, episodeCount=8, kind="series", year=2011, hasProgress=True)
        result = viewing(journal, {"test": view, "new": dict(view, id="new", watchedCount=0, hasProgress=False)})
        self.assertEqual(result["genre_counts"], {"Drama": 1})
        self.assertEqual(result["recent"][0]["watch_count"], 1)
        self.assertEqual(len(result["recent"]), 1)

    def test_pick_genres_are_bounded_and_tmdb_names_take_precedence(self):
        item = dict(kind="anime", title="Tide", year=2015, format="tv", synopsis="short", why="match",
                    genres=["Mystery", "mystery", "  ", 17, "A" * 60, "Drama", "Action", "Extra"])
        card = parse_cards(json.dumps([item]))[0]
        self.assertEqual(card["genres"], ["Mystery", "Drama", "Action"])
        provider = Mock(settings={"features": {"online": True}}, locale="ru-RU")
        provider._token.return_value = "test"
        provider._fetch_details.return_value = dict(genres=[dict(name="Драма"), dict(name="Мультфильм")])
        hit = dict(name="Tide", first_air_date="2015-03-04", poster_path="/x.jpg", id=11)
        with patch("recommendations.cards.http_json", return_value={"results": [hit]}):
            enrich(card, provider)
        provider._fetch_details.assert_called_once_with(11, "test", "tv", report_errors=True)
        self.assertEqual(card["genres"], ["Драма", "Мультфильм"])
        self.assertEqual(card["genreLocale"], "ru-RU")
        self.assertTrue(card["poster"].endswith("/x.jpg"))
        for bad in (None, {}, "Mystery"):
            self.assertEqual(parse_cards(json.dumps([dict(item, genres=bad)]))[0]["genres"], [])

    def test_international_pick_retries_original_title_and_checks_release(self):
        item = dict(kind="movie", title="Coast", original_title="Побережье", year=2015,
                    format="movie", synopsis="short", why="match")
        provider = Mock(settings={"features": {"online": True}}, locale="ru-RU")
        provider._token.return_value = "test"
        card = parse_cards(json.dumps([item]))[0]
        hit = dict(title="Побережье", release_date="2015-03-04", id=11)
        provider._fetch_details.return_value = {"poster_path": "/cover.jpg"}
        with patch("recommendations.cards.http_json", side_effect=[{"results": []}, {"results": [hit]}]) as fetch:
            enrich(card, provider)
        self.assertEqual(parse_qs(urlsplit(fetch.call_args.args[0]).query)["query"], ["Побережье"])
        self.assertTrue(card["poster"].endswith("/cover.jpg"))
        self.assertEqual(card["tmdbRef"], "movie:11")
        card = parse_cards(json.dumps([item]))[0]
        adjacent = dict(hit, release_date="2016-01-02", poster_path="/near.jpg")
        with patch("recommendations.cards.http_json", return_value={"results": [adjacent]}):
            enrich(card, provider)
        self.assertTrue(card["poster"].endswith("/near.jpg"))
        self.assertNotIn("tmdbRef", card)
        card = parse_cards(json.dumps([item]))[0]
        with patch("recommendations.cards.http_json", return_value={"results": [hit, dict(hit, id=12)]}):
            enrich(card, provider)
        self.assertFalse(card["poster"] or card["url"])

    def test_readable_recommendation_title_preserves_native_alias_and_key(self):
        item = dict(kind="anime", title="星の港", original_title="Harbor of Stars", year=2015,
                    format="tv", synopsis="short", why="match")
        card = parse_cards(json.dumps([item]))[0]
        self.assertEqual((card["title"], card["originalTitle"]), ("Harbor of Stars", "星の港"))
        card = parse_cards(json.dumps([dict(item, original_title=item["title"])]))[0]
        key = card["key"]
        provider = Mock(settings={"features": {"online": True}}, locale="en-US")
        provider._token.return_value = "test"
        hit = dict(name="Star Port", original_name=item["title"], first_air_date="2015-03-04",
                   poster_path="/x.jpg", genres=["Drama"], id=11)
        with patch("recommendations.cards.http_json", return_value={"results": [hit]}):
            enrich(card, provider)
        self.assertEqual((card["title"], card["originalTitle"], card["key"]), ("Star Port", "星の港", key))

    def test_saved_release_reports_transient_detail_failure_only_for_recommendations(self):
        from tmdb import MetadataService, ProviderError

        provider = MetadataService({"control_dir": str(self.plan.store.path.parent), "language": "en"})
        provider._token = lambda: "test"
        card = dict(kind="series", title="Sunrise", year=2015, format="tv", tmdbRef="tv:42")
        with patch.object(provider.lookup, "request", side_effect=ProviderError("HTTP 503")):
            self.assertIsNone(provider.lookup.fetch_details(42, "test"))
            self.assertEqual(enrich(card, provider), "temporary")
        with patch.object(provider.lookup, "request", side_effect=ProviderError("HTTP 401")) as fetch:
            self.assertEqual(enrich(card, provider), "token")
            fetch.assert_called_once()
        with patch.object(provider.lookup, "request", return_value={"id": 42, "poster_path": "/sun.jpg"}):
            enrich(card, provider)
        self.assertTrue(card["poster"].endswith("/sun.jpg"))

    def test_poster_search_survives_temporary_errors_and_keeps_good_artwork(self):
        from tmdb import ProviderError

        item = dict(kind="anime", title="Blue Marbles", original_title="青いビー玉", year=2015,
                    format="tv", synopsis="short", why="match")
        provider = Mock(settings={"features": {"online": True}}, locale="en-US", cache_epoch=1)
        provider._token.return_value = "test"
        provider._fetch_details.side_effect = ProviderError("network error: TimeoutError")
        hit = dict(name=item["original_title"], first_air_date="2015-03-04", poster_path="/cover.jpg", id=11)
        card = parse_cards(json.dumps([item]))[0]
        with patch("recommendations.cards.http_json", side_effect=[
                ProviderError("HTTP 503"), {"results": [hit]}]) as fetch:
            enrich(card, provider)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(parse_qs(urlsplit(fetch.call_args.args[0]).query)["query"], [item["original_title"]])
        self.assertEqual(card["tmdbRef"], "tv:11")
        self.assertTrue(card["poster"].endswith("/cover.jpg"))
        for code in (401, 403, 429):
            card = parse_cards(json.dumps([item]))[0]
            with patch("recommendations.cards.http_json", side_effect=ProviderError(f"HTTP {code}")) as fetch:
                enrich(card, provider)
            fetch.assert_called_once()
            self.assertFalse(card["poster"])

    def test_untrusted_output_and_optional_metadata(self):
        item = dict(kind="movie", title="Synthetic Tide", year=2015, format="movie",
                    synopsis="short", why="match", url="file:///ignored", poster="ignored")
        cards = parse_cards(json.dumps([item, item, {}, None]))
        self.assertEqual(len(cards), 1)
        self.assertFalse(cards[0]["url"] or cards[0]["poster"])
        with self.assertRaises(cg.Failure):
            parse_cards('[]')
        provider = Mock(settings={"features": {"online": False}}, locale="en-US")
        enrich(cards[0], provider)
        provider._token.assert_not_called()
        provider.settings["features"]["online"] = True
        provider._token.return_value = "test"
        hit = dict(title=item["title"], release_date="2015-03-04", poster_path="/x.jpg", id=11, vote_average=8)
        with patch("recommendations.cards.http_json", return_value=dict(results=[dict(hit, release_date="2010"), hit])):
            enrich(cards[0], provider)
        self.assertEqual(cards[0]["url"], "https://www.themoviedb.org/movie/11")
        self.assertEqual(cards[0]["tmdbRef"], "movie:11")
        self.assertEqual(cards[0]["rating"], "★ 8.0")

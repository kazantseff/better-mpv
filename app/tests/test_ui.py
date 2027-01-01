"""Headless Qt interaction checks. No external mpv, network or user media."""
import json
import logging
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
if "WINDIR" in os.environ:
    os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, QUrl, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

from bridge import ControlBridge
from player import default_state


def walk(item: QQuickItem):
    if item.isVisible():
        yield item
        for child in item.childItems():
            yield from walk(child)


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        QQuickStyle.setStyle("Basic")
        cls.qt = QGuiApplication.instance() or QGuiApplication(["test"])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.messages = []
        previous = qInstallMessageHandler(lambda level, context, message: self.messages.append(message))
        self.addCleanup(qInstallMessageHandler, previous)
        self.app = app = ControlBridge(tmp.name, tmp.name, logger=logging.getLogger("test"))
        app.tmdb._token = lambda: ""
        app.tmdb._omdb_key = lambda: ""
        app.player_manager.try_reconnect = lambda: False
        # Windows runners may expose TEMP through an 8.3 alias. The storage
        # guard expects canonical paths and rejects redirected files.
        folder = Path(tmp.name).resolve(strict=True) / "Series"
        app.settings["library_roots"] = [str(folder)]
        for i in range(18):
            show = folder / f"Sample {i:02}"
            show.mkdir(parents=True)
            for season in range(1, 3):
                (show / f"S{season:02}E01.mkv").touch()
        self.first = str(folder / "Sample 00" / "S01E01.mkv")
        self.second = str(folder / "Sample 00" / "S02E01.mkv")
        Path(app.settings["resume_state_file"]).write_text(json.dumps({
            "entries": {"a": {"path": self.first, "position": 60, "duration": 900}}
        }), encoding="utf-8")
        self.raw = dict(default_state(), running=True, connected=True, idle=False,
                        path=self.first.upper().replace("\\", "/"), duration=900, position=60, volume=35)
        app.player_manager.state = lambda: self.raw.copy()
        self.commands = []
        app.player_manager.command = lambda name, params, **kw: self.commands.append((name, params))
        app.components.scans.reload(True, True)
        app.components.now_playing.sync()
        self.engine = QQmlApplicationEngine()
        self.engine.rootContext().setContextProperty("app", app)
        self.engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "qml" / "Main.qml")))
        self.assertTrue(self.engine.rootObjects(), self.messages)
        self.window = self.engine.rootObjects()[0]
        self.window.resize(1020, 700)
        QTest.qWait(40)

    def tearDown(self):
        self.window.close()
        self.engine.deleteLater()
        self.qt.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertFalse(self.messages, self.messages[:4])

    def find(self, key, value):
        for item in walk(self.window.contentItem()):
            if item.property(key) == value:
                return item
        self.fail(f"Missing visible {key}={value!r} on {self.app.page}")

    def click(self, item):
        point = item.mapToScene(item.boundingRect().center()).toPoint()
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(35)

    def wait_for(self, condition):
        deadline = time.monotonic() + 4
        while not condition():
            self.assertLess(time.monotonic(), deadline)
            # Release the GIL between Qt event batches so Python scan workers can finish on CI.
            time.sleep(0.005)
            QTest.qWait(10)

    def test_title_completion_debounce_selection_and_retyping(self):
        app = self.app
        app.navigate("movie")
        calls = []
        release = threading.Event()
        self.addCleanup(release.set)

        def suggest(kind, text, cancelled):
            calls.append((kind, text))
            if text == "ab":
                release.wait(3)
            return [dict(ref=f"movie:{i}", title=text.upper(), original="", year=str(2000 + i),
                         media="movie") for i in range(1, 6)]

        app.tmdb.suggest_titles = suggest
        self.click(self.find("objectName", "entry-add"))
        for key in (Qt.Key_A, Qt.Key_B):
            QTest.keyClick(self.window, key)
        self.wait_for(lambda: len(calls) == 1)
        for key in (Qt.Key_C, Qt.Key_D):
            QTest.keyClick(self.window, key)
        self.wait_for(lambda: len(calls) == 2)
        QTest.qWait(70)
        release.set()
        QTest.qWait(70)
        self.assertEqual(calls, [("movie", "ab"), ("movie", "abcd")])
        self.find("objectName", "title-match-0")
        for key in (Qt.Key_Down, Qt.Key_Down, Qt.Key_Return):
            QTest.keyClick(self.window, key)
        self.assertEqual(self.find("objectName", "entry-title").property("text"), "ABCD (2002)")
        self.click(self.find("objectName", "entry-save"))
        self.assertEqual(app.libraryCard(0)["tmdbRef"], "movie:2")
        app.openShow(app.libraryCard(0)["id"])
        QTest.qWait(60)
        self.click(self.find("objectName", "show-more"))
        self.click(self.find("objectName", "entry-edit"))
        QTest.keyClick(self.window, Qt.Key_E)
        self.click(self.find("objectName", "entry-save"))
        self.assertEqual(app.selectedOverview["tmdbRef"], "")

    def test_backlog_priority_and_tmdb_sort(self):
        api = self.app.recommendations
        for i, rating in enumerate([8.2, 10.0, 0]):
            api.addManual("series", "Example " + str(i), dict(ref=f"tv:{10+i}", rating=rating))
        self.app.navigate("backlog")
        QTest.qWait(60)
        self.click(self.find("objectName", "sort-rating"))
        self.assertEqual([c["title"] for c in api.backlog], ["Example 1", "Example 0", "Example 2"])
        self.click(self.find("objectName", "priority-1"))
        self.click(self.find("objectName", "priority-level-2"))
        self.click(self.find("objectName", "sort-priority"))
        restored = self.app.components.create_recommendations(self.app)
        self.assertEqual(restored.backlogSort, "priority")
        self.assertEqual(restored.backlog[0]["title"], "Example 0")
        self.assertEqual(restored.backlog[0]["priority"], 2)

    def test_manual_backlog_offline_and_tmdb(self):
        app = self.app
        api = app.recommendations
        app.navigate("backlog")
        QTest.qWait(50)
        self.click(self.find("objectName", "backlog-add"))
        self.find("objectName", "entry-title").setProperty("text", "Clouds (2018)")
        self.click(self.find("objectName", "entry-save"))
        self.assertEqual(api.backlog[0]["year"], 2018)
        self.assertTrue(api.addManual("movie", "Clouds (2018)", {}))
        self.assertFalse(api.addManual("series", "Plain title", {}))
        self.assertFalse(api.addManual("anime", "Sea (2020)", dict(ref="movie:18", rating=8.2)))
        self.assertEqual(api.backlog[0]["rating"], "★ 8.2")
        self.assertEqual(api.backlog[0]["tmdbRef"], "movie:18")
        self.assertEqual(len(api.backlog_store.saved.read()), 3)
        self.assertFalse(any(v["fileless"] for v in app.components.catalog.cards.values()))

    def test_backlog_persistence_and_move_to_library(self):
        from recommendations import parse_cards
        api = self.app.recommendations
        title = "Необыкновенно длинное название вымышленного фильма " * 3
        api.cards = parse_cards(json.dumps([dict(title=title + str(i), year=2012, kind="movie",
            format="movie", synopsis="Сюжет", why="Причина") for i in range(2)]))
        api.cards[1]["tmdbRef"] = "movie:77"
        for card in api.cards:
            api.setSaved(card["key"], True)
        api.setSaved(api.cards[1]["key"], True)
        self.assertEqual(len(api.backlog), 2)
        api.resetTaste()
        self.assertEqual(self.app.components.create_recommendations(self.app).backlog, api.backlog)
        api.cards = []
        self.click(self.find("section", "backlog"))
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(70)
            self.find("text", title + "1")
        self.click(self.find("objectName", "entry-pick-0"))
        self.click(self.find("text", "Отмена"))
        self.assertEqual(len(api.backlog), 2)
        self.click(self.find("objectName", "entry-pick-0"))
        self.click(self.find("objectName", "entry-watched"))
        self.click(self.find("objectName", "score-8"))
        self.click(self.find("objectName", "entry-save"))
        self.assertEqual(len(api.backlog), 1)
        entry = next(v for v in self.app.components.catalog.cards.values() if v["fileless"])
        self.assertEqual(entry["personalRating"], 8)
        self.assertEqual(entry["tmdbRef"], "movie:77")
        self.click(self.find("objectName", "save-pick-0"))
        self.assertFalse(self.app.components.create_recommendations(self.app).backlog)
        self.find("title", "Список пока пуст")
        self.assertEqual(self.app.components.create_recommendations(self.app).libraryReasons[entry["id"]], "Причина")
        self.app.openShow(entry["id"])
        QTest.qWait(70)
        self.assertEqual(self.find("objectName", "recommendation-reason").property("text"), "Причина")

    def test_late_metadata_combines_existing_cards_during_async_scans(self):
        app = self.app
        app.enable_async_scans()
        app.navigate("series")
        key = app.latestCard["id"]
        title = "Необыкновенно длинное название вымышленного сериала " * 3
        self.assertFalse(app.saveEntry("", "series", title, 2, 9, "tv:88"))
        self.wait_for(lambda: not app.scanActive)
        self.assertEqual(app.librarySize, 19)
        old = next(card["id"] for card in app.components.catalog.all_cards if card["fileless"])
        app.openShow(old)
        cache = app.tmdb.cache
        with cache.disk_lock, cache.lock:
            for source in (old, key):
                meta_key = cache.cache_key(app.components.catalog.shows[source])
                cache.data["shows"][meta_key] = dict(tmdb_id=88, title=title, year=2019)
                cache.publish_locked(meta_key)
        app.components.scans.poll_updates()
        self.wait_for(lambda: not app.scanActive)
        self.assertEqual(app.librarySize, 18)
        self.assertNotIn(old, app.components.catalog.cards)
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(60)
            card = app.selectedOverview
            self.assertEqual((card["id"], card["personalRating"], card["year"]), (key, 9, 2019))
            self.assertEqual((card["watchedCount"], card["playCount"]), (1, 2))
            self.assertEqual(card["progress"]["position"], 60)
            self.assertFalse(card["fileless"])
            self.find("title", title)

    def test_fileless_poster_year_and_watch_status(self):
        app = self.app
        app.navigate("library")
        QTest.qWait(60)
        self.find("title", "Sample 00")
        self.assertFalse(any(i.objectName() == "no-file-badge" for i in walk(self.window.contentItem())))
        app.settings["library_roots"] = []
        app.components.scans.reload(True)
        title = "Необыкновенно длинное название вымышленного произведения " * 2
        app.tmdb.cached = lambda show: {"year": 2018, "title": title} if show["kind"] == "anime" else None
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(60)
            self.assertEqual(app.librarySize, 0)
            self.find("title", "Библиотека пуста")
            for kind, suffix in (("anime", " (2017)"), ("series", " (2002)"), ("movie", " (1999)"), ("movie", "")):
                self.assertFalse(app.saveEntry("", kind, title + kind + suffix, int(kind == "anime"), 0))
            QTest.qWait(70)
            for line in ("2018 · Просмотрено", "2002 · Не просмотрено", "1999 · Не просмотрено", "Не просмотрено"):
                label = self.find("text", line)
                self.assertFalse(label.property("truncated"), (width, line))
            badges = [item for item in walk(self.window.contentItem()) if item.objectName() == "no-file-badge"]
            self.assertEqual(len(badges), 4)
            for badge in badges:
                self.assertEqual(badge.property("glyph"), "folder_off")
                self.assertEqual(badge.width(), badge.height())
                self.assertLess(badge.y() + badge.height(), badge.parentItem().property("posterHeight"))
            badge = badges[0]
            QTest.mouseMove(self.window, badge.mapToScene(badge.boundingRect().center()).toPoint())
            self.wait_for(lambda: any(i.property("text") == "Без файла" for i in walk(self.window.contentItem())))
            self.click(badge)
            self.assertTrue(app.selectedOverview["fileless"])
            app.goBack()
            for key in list(app.components.catalog.cards):
                app.removeEntry(key)

    def test_manual_series_release_labels_preserve_watch_status_and_scores(self):
        import i18n
        self.addCleanup(i18n.set_language, "ru")
        app = self.app
        app.settings["library_roots"] = []
        app.components.scans.reload(True)
        app.navigate("library")
        title = "Необыкновенно длинное название вымышленного приключения " * 2
        self.assertFalse(app.saveEntry("", "series", title + "А", 3, 8, "tv:41"))
        self.assertFalse(app.saveEntry("", "anime", title + "Б", 0, 0, "tv:42"))
        cache = app.tmdb.cache
        upcoming = dict(season_number=2, episode_number=1, air_date="2098-04-15")
        with cache.disk_lock, cache.lock:
            for show in app.components.catalog.shows.values():
                key = cache.cache_key(show)
                cache.data["shows"][key] = dict(year=2035, episodes=12, status="Returning Series", rating=7.6,
                                                next_episode_to_air=upcoming if show["kind"] == "series" else None)
                cache.publish_locked(key)
        app.components.scans.poll_updates()
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            app.setFilter("status", "")
            QTest.qWait(70)
            for status, release in (("Просмотрено", "Серия · 15.04.2098"), ("Не просмотрено", "Ждём продолжения")):
                summary = self.find("text", "2035 · " + status)
                label = self.find("text", release)
                self.assertFalse(summary.property("truncated"))
                self.assertFalse(label.property("truncated"))
                self.assertGreaterEqual(label.y(), summary.y() + summary.height())
                self.assertLessEqual(label.y() + label.height(), label.parentItem().parentItem().height())
            score = self.find("text", "8/10")
            badge = self.find("objectName", "no-file-badge")
            self.assertLess(badge.mapToScene(QPointF(badge.width(), 0)).x(), score.mapToScene(QPointF()).x())
            app.setFilter("status", "Просмотрено")
            QTest.qWait(60)
            self.assertEqual(app.librarySize, 1)
            self.find("text", "Серия · 15.04.2098")
            card = app.libraryCard(0)
            self.assertTrue(card["watched"])
            self.assertEqual((card["playCount"], card["personalRating"], card["rating"]), (3, 8, 7.6))
            self.assertIsNone(card["progress"])
            self.assertFalse(app.continueShows)
            app.openShow(card["id"])
            QTest.qWait(60)
            self.find("text", "Серия · 15.04.2098")
            self.find("text", "Полных просмотров · 3")
            app.goBack()
        app.setFilter("status", "")
        app.setLanguage("en")
        QTest.qWait(70)
        for text in ("2035 · Watched", "Episode · 15.04.2098", "Awaiting new episodes"):
            self.assertFalse(self.find("text", text).property("truncated"))
        badge = self.find("objectName", "no-file-badge")
        QTest.mouseMove(self.window, badge.mapToScene(badge.boundingRect().center()).toPoint())
        self.wait_for(lambda: any(i.property("text") == "No file" for i in walk(self.window.contentItem())))

    def test_fileless_library_editor_and_rating(self):
        app = self.app
        app.settings["library_roots"] = []
        app.components.scans.reload(True)
        app.navigate("anime")
        app.enable_async_scans()
        title = "Необыкновенно длинное название вымышленного аниме " * 3
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(70)
            self.click(self.find("objectName", "entry-add"))
            self.find("objectName", "entry-title").setProperty("text", title)
            self.click(self.find("objectName", "entry-watched"))
            self.find("objectName", "entry-watches").setProperty("value", 3)
            self.click(self.find("objectName", "score-10"))
            self.click(self.find("objectName", "entry-save"))
            self.wait_for(lambda: not app.scanActive)
            self.assertEqual(app.librarySize, 1)
            card = app.libraryCard(0)
            self.assertEqual(card["personalRating"], 10)
            self.assertEqual(card["playCount"], 3)
            self.assertEqual(card["kind"], "anime")
            app.openShow(card["id"])
            QTest.qWait(60)
            self.assertEqual(self.find("objectName", "full-watches").property("text"), "Полных просмотров · 3")
            self.click(self.find("objectName", "score-3"))
            self.wait_for(lambda: not app.scanActive)
            self.assertEqual(app.selectedOverview["personalRating"], 3)
            self.click(self.find("objectName", "show-more"))
            self.click(self.find("objectName", "entry-edit"))
            self.assertEqual(self.find("objectName", "entry-watches").property("value"), 3)
            self.click(self.find("text", "Удалить"))
            self.click(self.find("text", "Подтвердить удаление"))
            self.wait_for(lambda: not app.scanActive)
            self.assertEqual(app.page, "anime")
            self.assertEqual(app.librarySize, 0)

    def test_recommendation_recovers_posters_without_another_generation(self):
        from unittest.mock import patch
        from PySide6.QtGui import QImage
        from chatgpt import PRESETS
        from tmdb import ProviderError

        app = self.app
        api = app.recommendations
        app.setLanguage('en')
        api.plan.store.save(dict(client_id='sample', tokens={'test': True}))
        api.profile.save(dict(include_history=True))
        requests = []
        title = 'Длинное русское название ' * 4 + 'Луна'
        def fake(action, cancel, payload=None, **kwargs):
            if action == 'models':
                return dict(client='sample', models=list(PRESETS))
            requests.append(json.loads(payload['input'][0]['content']))
            return json.dumps([dict(kind='anime', format='tv', title=title, year=2012,
                                    synopsis='Story', why='Reason', genres=['Drama'])])
        def download(url, destination):
            image = QImage(112, 168, QImage.Format_RGB32)
            image.fill(0xff126e80)
            return image.save(str(destination))
        api.plan.run = fake
        self.click(self.find('objectName', 'recommendations-open'))
        self.wait_for(lambda: api.state['modelReady'])
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(50)
            self.find('placeholderText', 'A mood, genre or favorite film…')
            self.assertFalse(self.find("objectName", "pick-heading").property("truncated"))
        self.find('objectName', 'recommendation-prompt').setProperty('text', 'Something new')
        hit = dict(id=14, name=title, first_air_date='2012-01-01', poster_path='/sky.jpg',
                   vote_average=8, genres=[dict(name='Adventure')])
        with patch.object(app.tmdb, '_token', return_value='test'), \
                patch('recommendations.cards.http_json', side_effect=[
                    ProviderError('HTTP 503'), ProviderError('HTTP 503'), {'results': [hit]}]) as search, \
                patch('tmdb._download_file', side_effect=download) as fetch:
            self.click(self.find('text', 'Get picks'))
            self.wait_for(lambda: bool(api.results))
            self.wait_for(lambda: search.call_count >= 2)
            QTest.qWait(120)
            poster = self.find('objectName', 'pick-poster-0')
            self.wait_for(lambda: poster.property('path').startswith('file:') and not poster.property('typographic'))
            for width, height in ((1020, 700), (1400, 900)):
                self.window.resize(width, height)
                QTest.qWait(50)
                info = self.find('objectName', 'pick-info-0').property('text')
                self.assertIn('★ 8.0', info)
                self.assertFalse(poster.property('typographic'))
            fetch.assert_called_once()
            self.assertEqual(len(requests), 1)

    def test_saved_pick_displays_readable_title_without_changing_bookmark(self):
        from recommendations import parse_cards
        app = self.app
        api = app.recommendations
        card = parse_cards(json.dumps([dict(title="星の港", year=2015, format="tv", kind="anime",
                                            synopsis="Synopsis", why="Original reason")]))[0]
        card.update(tmdbRef="tv:42", genres=["Drama"])
        api._finish(dict(prompt="Test", cards=[card]))
        api.setSaved(card["key"], True)
        app.tmdb._token = lambda: "test"
        app.tmdb._fetch_details = lambda *args, **kwargs: dict(name="Star Port")
        app.navigate("backlog")
        self.wait_for(lambda: any(i.property("text") == "Star Port" for i in walk(self.window.contentItem())))
        self.assertEqual(api.backlogKeys, [card["key"]])
        self.assertEqual(api.backlog[0]["title"], "星の港")

    def test_recommendation_artwork_for_older_cards_and_offline_cache(self):
        from unittest.mock import patch
        from PySide6.QtGui import QImage
        from recommendations import parse_cards
        from tmdb import IMAGE_BASE
        app = self.app
        api = app.recommendations
        title = "Необыкновенно длинное название вымышленного сериала " * 3
        card = parse_cards(json.dumps([dict(title=title, year=2016, format="tv", kind="series",
                                            synopsis="Synopsis", why="Original reason")]))[0]
        api._finish(dict(prompt="Test", cards=[card]))
        api.setSaved(card["key"], True)
        app.tmdb._token = lambda: "test"
        hit = dict(id=14, name=title.strip(), first_air_date="2016-01-01", poster_path="/art.jpg")
        def download(url, destination):
            image = QImage(112, 168, QImage.Format_RGB32)
            image.fill(0xff126e80)
            return image.save(str(destination))
        app.tmdb._fetch_details = lambda *args, **kwargs: dict(genres=[dict(name="Драма"), dict(name="Детектив")])
        with patch("recommendations.cards.http_json", return_value={"results": [hit]}), \
                patch("tmdb._download_file", side_effect=download) as fetch:
            app.navigate("backlog")
            QTest.qWait(70)
            poster = self.find("objectName", "pick-poster-0")
            self.wait_for(lambda: poster.property("path").startswith("file:") and not poster.property("typographic"))
            fetch.assert_called_once()
            self.assertEqual(fetch.call_args.args[0], IMAGE_BASE + "/original/art.jpg")
            self.assertEqual(api.backlog[0]["why"], "Original reason")
            self.assertIn("Драма, Детектив", self.find("objectName", "pick-info-0").property("text"))
            self.assertFalse(app.tmdb.pick_poster("file:///ignored", "", app.tmdb.cache_epoch, True))
            app.tmdb.allow_downloads(False)
            self.assertEqual(app.tmdb.pick_poster(IMAGE_BASE + "/w342/art.jpg", "", app.tmdb.cache_epoch, False),
                             poster.property("path"))
            fetch.assert_called_once()

    def test_past_recommendations_backlog_and_votes(self):
        from recommendations import parse_cards
        api = self.app.recommendations
        api._save(requests=["Старый запрос"])
        title = "Необыкновенно длинное название вымышленного фильма " * 3
        for i in range(2):
            cards = parse_cards(json.dumps([dict(title=title + str(i), year=2012, kind="movie",
                format="movie", synopsis="Сюжет", why="Причина " + str(i))]))
            api._finish(dict(prompt="Повтор", cards=cards))
        reopened = self.app.components.create_recommendations(self.app)
        reopened.load()
        self.assertEqual(reopened.state["requestPicks"], api.state["requestPicks"])
        self.click(self.find("objectName", "recommendations-open"))
        self.click(self.find("text", "Мои вкусы"))
        self.assertFalse(self.find("objectName", "taste-request-2").isEnabled())
        self.click(self.find("objectName", "taste-request-1"))
        self.find("text", "Причина 0")
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(70)
            label = self.find("text", title + "0")
            self.assertLessEqual(label.property("paintedWidth"), label.width() + 1)
        self.click(self.find("objectName", "save-pick-0"))
        self.assertEqual(api.backlog[0]["why"], "Причина 0")
        self.click(self.find("text", "Больше похожего"))
        key = api.backlog[0]["key"]
        self.assertEqual(api.state["votes"], {key: 1})
        self.click(self.find("text", "Не для меня"))
        self.assertEqual(api.state["votes"], {key: -1})
        self.click(self.find("text", "Не для меня"))
        self.assertFalse(api.state["votes"])
        self.assertEqual(api.results[0]["title"], title + "1")
        QTest.keyClick(self.window, Qt.Key_Escape)
        QTest.qWait(50)
        self.click(self.find("objectName", "taste-remove-1"))
        self.assertEqual(api.state["requestPicks"], [[], cards])
        for i in range(5):
            api.newConversation()
            api._finish(dict(prompt=str(i), cards=cards))
        self.assertEqual(api.state["requests"], list("01234"))
        self.assertEqual(api.state["requestPicks"], [cards] * 5)
        api.resetTaste()
        reopened.load()
        self.assertEqual(reopened.state["requestPicks"], [])
        self.assertEqual(self.app.components.create_recommendations(self.app).backlog[0]["why"], "Причина 0")

    def test_similar_prompt_with_personal_note_and_optional_criteria(self):
        app = self.app
        key = app.latestCard["id"]
        app.openShow(key)
        QTest.qWait(70)
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(60)
            self.click(self.find("objectName", "find-similar"))
            note = self.find("objectName", "title-note")
            self.assertEqual(note.property("text"), "" if width == 1020 else "Slow build")
            note.setProperty("text", "Slow build")
            for i in (0, 4, 6):
                self.click(self.find("objectName", "criterion-" + str(i)))
            self.click(self.find("objectName", "review-similar"))
            field = self.find("objectName", "recommendation-prompt")
            prompt = field.property("text")
            self.assertGreater(field.property("lineCount"), 1)
            self.assertNotIn("S01E01", prompt)
            self.assertNotIn("S02E01", prompt)
            for expected in ("Sample 00", "Slow build", "Тот же режиссёр", "Менее предсказуемо"):
                self.assertIn(expected, prompt)
            self.assertNotIn("Похожий сюжет", prompt)
            self.assertEqual(app.recommendations.profile.read()["title_notes"], {key: "Slow build"})
            QTest.keyClick(self.window, Qt.Key_Escape)
            QTest.qWait(40)
        app.recommendations.resetTaste()
        self.assertEqual(app.recommendations.state["titleNotes"], {})

    def test_taste_profile_details_and_preview(self):
        api = self.app.recommendations
        self.click(self.find("objectName", "recommendations-open"))
        self.find("objectName", "recommendation-prompt").setProperty("text", "  Кино  ")
        self.click(self.find("text", "Мои вкусы"))
        self.find("text", "Сохранённых запросов пока нет.")
        title = "Необыкновенно длинное название вымышленного сериала " * 3
        api._save(requests=["А", "Б", "А"], notes="Тайны", include_history=False,
                  feedback=[dict(key="internal", title=title, year=2001, vote=1)])
        QTest.qWait(50)
        self.click(self.find("objectName", "taste-remove-0"))
        self.assertEqual(api.profile.read()["requests"], ["А", "Б"])
        self.click(self.find("objectName", "taste-ratings"))
        self.find("text", title + " (2001)")
        self.click(self.find("text", "Не для меня"))
        self.assertEqual(api.state["votes"], {"internal": -1})
        self.click(self.find("text", "Данные для ChatGPT"))
        self.wait_for(lambda: not api.state["busy"])
        data = json.loads(self.find("objectName", "taste-preview").property("text"))
        self.assertEqual(data["request"], "Кино")
        self.assertEqual(data["preferences"], "Тайны")
        self.assertEqual(data["previous_requests"], ["А", "Б"])
        self.assertEqual(data["feedback"], [dict(title=title, year=2001, vote=-1)])
        self.assertNotIn("viewing", data)
        QTest.keyClick(self.window, Qt.Key_Escape)
        QTest.qWait(50)
        self.click(self.find("objectName", "taste-remove-0"))
        self.find("text", "Вы ещё не оценивали рекомендации.")
        self.assertEqual(api.profile.read()["feedback"], [])
        self.assertEqual(api.profile.read()["requests"], ["А", "Б"])

    def test_recommendations_follow_category_and_library_stays_global(self):
        from chatgpt import PRESETS
        app = self.app
        api = app.recommendations
        api.plan.store.save(dict(client_id="sample", tokens={"test": True}))
        api.setHistory(False)
        requests, previews = [], []
        api.previewReady.connect(previews.append)
        title = "Необыкновенно длинное название вымышленного произведения " * 2
        kinds = [("anime", "tv"), ("anime", "movie"), ("movie", "movie"), ("series", "tv")]

        def fake(action, cancel, payload=None):
            if action == "models":
                return dict(client="sample", models=list(PRESETS))
            requests.append(json.loads(payload["input"][0]["content"]))
            choices = kinds if requests[-1]["request"] != "Other" else [("anime", "tv"), ("movie", "tv")]
            return json.dumps([dict(title=title + str(len(requests)) + str(i), year=2015,
                                    kind=k, format=f, synopsis="Сюжет", why="Причина")
                               for i, (k, f) in enumerate(choices)])

        api.plan.run = fake
        for page in ("anime", "movie", "series", "library"):
            app.navigate(page)
            QTest.qWait(60)
            self.click(self.find("objectName", "recommendations-open"))
            self.wait_for(lambda: not api.state["busy"])
            prompt = self.find("objectName", "recommendation-prompt")
            self.assertFalse(prompt.property("text") or api.lastPrompt or api.results)
            category = "" if page == "library" else page
            self.assertEqual(api.category, category)
            for width, height in ((1020, 700), (1400, 900)):
                self.window.resize(width, height)
                QTest.qWait(40)
                self.assertLess(self.find("objectName", "recommendation-body").height(), height / 2)
                self.assertFalse(self.find("objectName", "pick-heading").property("truncated"))
                if category:
                    self.find("objectName", "recommendation-category")
            api.preview("Start", False)
            self.wait_for(lambda: not api.state["busy"])
            prompt.setProperty("text", "Start")
            self.click(self.find("text", "Подобрать"))
            self.wait_for(lambda: not api.state["busy"])
            self.assertEqual(json.loads(previews[-1]), requests[-1])
            self.assertEqual(requests[-1].get("category", ""), category)
            self.assertNotIn("conversation", requests[-1])
            expected = [pair for pair in kinds if not category or pair[0] == category]
            self.assertEqual([(c["kind"], c["format"]) for c in api.results], expected)
            for width, height in ((1400, 900), (1020, 700)):
                self.window.resize(width, height)
                QTest.qWait(50)
                label = self.find("text", api.results[0]["title"])
                self.assertLessEqual(label.property("paintedWidth"), label.width() + 1)
            if page == "movie":
                api.continueRequest(0)
                self.assertEqual(api.results[0]["kind"], "movie")
                api.ask("Other", False)
                self.wait_for(lambda: not api.state["busy"])
                self.assertEqual(requests[-1]["category"], page)
                self.assertEqual(requests[-1]["conversation"][0]["picks"][0]["kind"], "movie")
                self.assertEqual(api.state["error"], "category")
                self.assertEqual(api.results[0]["kind"], "movie")
            prompt.setProperty("text", "Unsent")
            QTest.keyClick(self.window, Qt.Key_Escape)
            QTest.qWait(50)

    def test_new_picks_exclude_current_library_and_backlog_without_sharing(self):
        from chatgpt import PRESETS

        app = self.app
        api = app.recommendations
        app.journal.save_entry('', 'series', 'Manual entry', 0, 0)
        app.components.scans.reload(True, True)
        api.plan.store.save(dict(client_id='sample', tokens={'test': True}))
        api.setHistory(False)
        self.assertEqual(api.addManual('series', 'Saved series (2000)', {}), '')
        requests = []
        started = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def fake(action, cancel, payload=None):
            if action == 'models':
                return dict(client='sample', models=list(PRESETS))
            requests.append(json.loads(payload['input'][0]['content']))
            titles = ['Sample 00', 'Manual entry', 'Saved series', 'Just added']
            if len(requests) == 1:
                started.set()
                release.wait(4)
                titles.append('Fresh')
            return json.dumps([dict(title=name, kind='series', year=2000, format='tv',
                                    synopsis='Story', why='Reason') for name in titles])

        api.plan.run = fake
        self.click(self.find('objectName', 'recommendations-open'))
        self.wait_for(lambda: api.state['modelReady'])
        api.ask('Start', False)
        self.wait_for(started.is_set)
        self.assertEqual(api.addManual('series', 'Just added', {}), '')
        release.set()
        self.wait_for(lambda: not api.state['busy'])
        self.assertEqual([c['title'] for c in api.results], ['Fresh'])
        self.assertEqual(api.state['requestPicks'], [api.results])
        prompt = self.find('objectName', 'recommendation-prompt')
        prompt.setProperty('text', 'Next')
        self.click(self.find('text', 'Уточнить'))
        self.wait_for(lambda: not api.state['busy'])
        self.assertEqual(api.state['error'], 'no_fresh')
        self.assertEqual(api.state['requests'], ['Start'])
        self.assertEqual(prompt.property('text'), 'Next')
        self.assertEqual([c['title'] for c in api.results], ['Fresh'])
        self.assertEqual(len(requests), 2)
        for name in ('Sample 00', 'Manual entry', 'Saved series', 'Just added', 'viewing'):
            self.assertNotIn(name, str(requests))

    def test_conversational_picks_preview_retries_and_fresh_start(self):
        from chatgpt import PRESETS
        api = self.app.recommendations
        api.plan.store.save(dict(client_id="sample", tokens={"test": True}))
        requests, previews = [], []
        api.previewReady.connect(previews.append)
        title = "Необыкновенно длинное название вымышленного фильма " * 3

        def fake(action, cancel, payload=None):
            if action == "models":
                return {"client": "sample", "models": list(PRESETS)}
            requests.append(json.loads(payload["input"][0]["content"]))
            # Third response is entirely repeats, fourth has one new pick.
            order = [(1, 2), (3, 4), (2, 4), (3, 5), (1, 2)][len(requests) - 1]
            return json.dumps([dict(title=title + str(i), year=2015, kind="movie", format="movie",
                                    synopsis="Сюжет", why="Личная причина") for i in order])

        api.plan.run = fake
        api.setHistory(False)
        self.click(self.find("objectName", "recommendations-open"))
        self.wait_for(lambda: not api.state["busy"])
        prompt = self.find("objectName", "recommendation-prompt")

        def send(text):
            prompt.setProperty("text", text)
            self.click(self.find("text", "Уточнить" if api.lastPrompt else "Подобрать"))
            self.wait_for(lambda: not api.state["busy"])

        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(50)
            self.assertLess(self.find("objectName", "recommendation-body").height(), height / 2)
        send("Кино про путешествия")
        self.assertNotIn("conversation", requests[0])
        self.assertEqual(prompt.property("text"), "")
        for width, height in ((1400, 900), (1020, 700)):
            self.window.resize(width, height)
            QTest.qWait(60)
            self.find("text", "#1")
            label = self.find("text", title + "1")
            self.assertLessEqual(label.property("paintedWidth"), label.width() + 1)
            self.assertGreater(self.find("objectName", "recommendation-results").height(), 200)
        api.preview("Похожее на второй вариант", False)
        self.wait_for(lambda: bool(previews))
        send("Похожее на второй вариант")
        self.assertEqual(json.loads(previews[0]), requests[-1])
        self.assertNotIn("viewing", requests[-1])
        turn, = requests[-1]["conversation"]
        self.assertEqual(turn["request"], requests[0]["request"])
        self.assertEqual([(p["number"], p["title"]) for p in turn["picks"]], [(1, title + "1"), (2, title + "2")])
        self.assertEqual(set(turn["picks"][0]), {"title", "year", "number", "kind", "format", "genres"})
        send("Это уже смотрел")
        self.assertEqual(api.state["error"], "repeated")
        self.assertEqual(prompt.property("text"), "Это уже смотрел")
        self.assertEqual(api.results[1]["title"], title + "4")
        send("Что-нибудь мрачнее")
        self.assertEqual(len(requests[-1]["conversation"]), 2)
        self.assertEqual([p["title"] for p in api.results], [title + "5"])
        self.assertEqual(api.state["count"], 3)
        self.click(self.find("text", "Новая подборка"))
        send("Новая тема")
        self.assertNotIn("conversation", requests[-1])
        self.click(self.find("text", "Мои вкусы"))
        self.click(self.find("objectName", "taste-request-2"))
        self.click(self.find("text", "Продолжить подборку"))
        self.assertEqual(api.lastPrompt, "Похожее на второй вариант")
        self.assertEqual(api.results[1]["title"], title + "4")
        api.removeRequest(1)
        self.assertFalse(api.lastPrompt or api.results)

    def test_questions_keep_the_list_and_share_only_the_active_discussion(self):
        from chatgpt import PRESETS
        api = self.app.recommendations
        api.plan.store.save(dict(client_id="sample", tokens={"test": True}))
        api.setHistory(False)
        requests, previews = [], []
        api.previewReady.connect(previews.append)
        title = "Необыкновенно длинное название вымышленного фильма " * 3
        answer = "<b>Второй вариант</b>\n" + "Описание без спойлеров. " * 50 + "Конец."

        def fake(action, cancel, payload=None):
            if action == "models":
                return dict(client="sample", models=list(PRESETS))
            requests.append(json.loads(payload["input"][0]["content"]))
            if len(requests) in (1, 5):
                return json.dumps([dict(title=title + str(len(requests)) + str(i), year=2015,
                                        kind="movie", format="movie", synopsis="Сюжет", why="Причина")
                                   for i in range(5)])
            return json.dumps({"answer": {2: answer, 3: "", 4: "Да."}[len(requests)]})

        api.plan.run = fake
        self.app.navigate("movie")
        QTest.qWait(60)
        self.click(self.find("objectName", "recommendations-open"))
        self.wait_for(lambda: api.state["modelReady"])
        prompt = self.find("objectName", "recommendation-prompt")

        def send(text):
            prompt.setProperty("text", text)
            self.click(self.find("text", "Уточнить" if api.lastPrompt else "Подобрать"))
            self.wait_for(lambda: not api.state["busy"])
            QTest.qWait(40)

        send("Приключения")
        original = api.results
        results = self.find("objectName", "recommendation-results")
        results.setProperty("contentY", 170)
        send("Какой из них спокойнее?")
        self.assertEqual(api.results, original)
        self.assertEqual(results.property("contentY"), 170)
        self.assertEqual(api.lastPrompt, "Приключения")
        self.assertEqual(api.state["requests"], ["Приключения"])
        self.assertNotIn("спойлеров", str(api.profile.read()))
        self.assertEqual(prompt.property("text"), "")
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(50)
            chat = self.find("objectName", "pick-discussion")
            self.assertGreater(chat.height(), 90)
            self.assertGreater(chat.property("contentHeight"), chat.height())
            self.assertGreater(results.height(), 170)
            label = self.find("text", answer)
            self.assertLessEqual(label.property("paintedWidth"), label.width() + 1)
            self.assertGreater(chat.mapToScene(QPointF()).y(), results.mapToScene(QPointF()).y() + results.height())
        chat.setProperty("contentY", 60)
        question = "А он смешной?"
        api.preview(question, False)
        self.wait_for(lambda: bool(previews))
        send(question)
        self.assertEqual(api.state["error"], "invalid")
        self.assertEqual(chat.property("contentY"), 60)
        self.assertEqual(prompt.property("text"), question)
        self.assertEqual(api.results, original)
        send(question)
        self.assertEqual(requests[2], requests[3])
        self.assertEqual(json.loads(previews[0]), requests[3])
        self.assertNotIn("viewing", requests[3])
        self.assertEqual(requests[3]["conversation"][-1]["discussion"],
                         [dict(question="Какой из них спокойнее?", answer=answer)])
        self.find("text", "Да.")
        self.assertTrue(chat.property("atYBeginning"))
        send("Можно ещё похожих?")
        self.assertEqual(len(requests), 5)
        self.assertEqual(requests[-1]["conversation"][-1]["discussion"][-1], dict(question=question, answer="Да."))
        self.assertFalse(api.discussion)
        self.assertEqual(api.state["requests"], ["Приключения", "Можно ещё похожих?"])
        self.assertEqual(len(api.results), 5)
        self.assertNotEqual(api.results, original)

    def test_discussion_expires_and_late_answers_cannot_reopen_it(self):
        from recommendations import parse_cards
        api = self.app.recommendations
        cards = parse_cards(json.dumps([dict(title="Synthetic", year=2012, kind="movie",
                                             format="movie", synopsis="Story", why="Reason")]))
        api._finish(dict(prompt="Start", cards=cards))
        reply = dict(prompt="Question", answer="Answer", conversation_id=api._conversation_id)
        for i in range(7):
            api._finish(dict(reply, prompt=str(i)))
        self.assertEqual([entry["question"] for entry in api.discussion], list("23456"))
        api.newConversation()
        self.assertFalse(api.discussion)
        api.continueRequest(0)
        api._finish(reply)
        self.assertFalse(api.discussion)
        api._finish(dict(reply, conversation_id=api._conversation_id))
        self.assertTrue(api.discussion)
        api.removeRequest(0)
        self.assertFalse(api.discussion or api.results)

    def test_follow_up_context_expires_and_respects_profile_changes(self):
        from recommendations import parse_cards
        api = self.app.recommendations
        previews = []
        api.previewReady.connect(previews.append)
        for i in range(7):
            cards = parse_cards(json.dumps([dict(title=f"Film {i}", year=2012, kind="movie",
                format="movie", synopsis="Story", why="Reason")]))
            api._finish(dict(prompt=str(i), cards=cards))
        api.preview("Next", False)
        self.wait_for(lambda: len(previews) == 1)
        self.assertEqual([turn["request"] for turn in json.loads(previews[0])["conversation"]], list("23456"))
        api.removeRequest(2)
        api.preview("Next", False)
        self.wait_for(lambda: len(previews) == 2)
        self.assertEqual([turn["request"] for turn in json.loads(previews[1])["conversation"]], list("2356"))
        api.profile.save({})
        api.preview("Next", False)
        self.wait_for(lambda: not api.state["busy"])
        self.assertEqual(len(previews), 2)
        self.assertEqual(api.state["error"], "changed")
        self.assertFalse(api.lastPrompt or api.results)

    def test_recommendations_local_profile_history_and_cards(self):
        api = self.app.recommendations
        title = "Необыкновенно длинное название вымышленного сериала " * 3
        requests = []

        from chatgpt import PRESETS
        first, second = PRESETS

        def fake(action, cancel, payload=None):
            if action == "login":
                api.plan.store.save(dict(client_id="sample", email="test@example.invalid", tokens={"test": True}))
                return {"welcome": True}
            if action == "models":
                return {"client": "sample", "models": [first, second]}
            if payload["model"] != second:
                raise ValueError("Incorrect model")
            requests.append(json.loads(payload["input"][0]["content"]))
            return json.dumps([dict(title=title + str(i), year=2000, kind="series", format="tv",
                                    genres=["Драма", "Фантастика"], synopsis="Сюжет", why="Причина") for i in range(5)])

        api.plan.run = fake
        self.click(self.find("objectName", "recommendations-open"))
        self.click(self.find("text", "Продолжить с ChatGPT"))
        self.wait_for(lambda: api.state["signed"])
        self.click(self.find("text", "Понятно"))
        self.wait_for(lambda: not api.state["busy"])
        self.assertFalse(any(i.objectName() == "recommendation-model" or i.property("text") == "test@example.invalid"
                             for i in walk(self.window.contentItem())))
        prompt = self.find("objectName", "recommendation-prompt")
        prompt.setProperty("text", "Черновик")
        self.click(self.find("objectName", "pick-settings"))
        self.find("text", "test@example.invalid")
        picker = self.find("objectName", "recommendation-model")
        self.assertEqual(picker.property("displayText"), PRESETS[first]["label"])
        self.click(picker)
        QTest.keyClick(self.window, Qt.Key_Down)
        QTest.keyClick(self.window, Qt.Key_Return)
        QTest.qWait(50)
        self.assertEqual(picker.property("displayText"), PRESETS[second]["label"])
        self.click(self.find("objectName", "close-pick-settings"))
        self.assertEqual(prompt.property("text"), "Черновик")
        self.assertIn("150", self.find("objectName", "pick-disclosure").property("text"))
        self.click(self.find("text", "Мои вкусы"))
        self.find("placeholderText", "Что вам нравится и чего стоит избегать?").setProperty("text", "Тайны")
        self.click(self.find("text", "Сохранить"))
        self.find("objectName", "recommendation-prompt").setProperty("text", "Сериал")
        previews = []
        api.previewReady.connect(previews.append)
        api.preview("Сериал", True)
        self.wait_for(lambda: bool(previews))
        self.assertFalse(requests)
        self.click(self.find("text", "Подобрать"))
        self.wait_for(lambda: len(api.results) == 5)
        self.assertEqual(json.loads(previews[0]), requests[0])
        self.assertIn("viewing", requests[0])
        self.assertNotIn(self.first, str(requests))
        self.assertEqual(requests[0]["preferences"], "Тайны")
        QTest.qWait(70)  # Let the asynchronous results delegate complete its first layout.
        self.click(self.find("objectName", "save-pick-0"))
        self.assertEqual(api.backlog[0]["title"], title + "0")
        self.assertIn("Драма, Фантастика", self.find("objectName", "pick-info-0").property("text"))
        self.assertEqual(api.backlog[0]["genres"], ["Драма", "Фантастика"])
        self.click(self.find("objectName", "entry-pick-0"))
        self.assertEqual(self.find("objectName", "entry-title").property("text"), title + "0")
        self.click(self.find("objectName", "entry-watched"))
        self.click(self.find("objectName", "score-8"))
        self.click(self.find("objectName", "entry-save"))
        self.click(self.find("text", "Новая подборка"))
        self.find("objectName", "recommendation-prompt").setProperty("text", "Сериал")
        self.click(self.find("text", "Подобрать"))
        self.wait_for(lambda: not api.state["busy"])
        self.assertEqual(requests[-1]["viewing"]["personal_ratings"][0]["score"], 8)
        self.assertTrue(requests[-1]["viewing"]["saved_titles"][0]["is_watched"])
        self.assertEqual([card["title"] for card in api.results], [title + str(i) for i in range(1, 5)])
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(70)
            label = self.find("text", title + "1")
            self.assertLessEqual(label.property("paintedWidth"), label.width() + 1)
            self.assertGreater(self.find("objectName", "recommendation-results").height(), 200)
        self.click(self.find("text", "Больше похожего"))
        self.click(self.find("text", "Учитывать историю просмотров"))
        self.assertNotIn("150", self.find("objectName", "pick-disclosure").property("text"))
        self.click(self.find("text", "Новая подборка"))
        self.find("objectName", "recommendation-prompt").setProperty("text", "Сериал")
        self.click(self.find("text", "Подобрать"))
        self.wait_for(lambda: not api.state["busy"])
        self.assertNotIn("viewing", requests[-1])
        self.assertEqual(requests[-1]["previous_requests"], ["Сериал", "Сериал"])
        self.assertNotIn(title + "0", [card["title"] for card in api.results])
        self.assertEqual(requests[-1]["feedback"][0]["vote"], 1)
        self.assertNotIn("request_picks", requests[-1])
        self.assertEqual(api.state["requestPicks"][0][0]["title"], title + "0")
        self.click(self.find("text", "Мои вкусы"))
        self.click(self.find("objectName", "taste-request-1"))
        self.assertTrue(self.find("text", "Больше похожего").property("checked"))
        self.click(self.find("text", "Не для меня"))
        QTest.keyClick(self.window, Qt.Key_Escape)
        QTest.qWait(50)
        self.click(self.find("text", "К подборке"))
        self.assertTrue(self.find("text", "Не для меня").property("checked"))
        self.assertEqual(len(requests), 3)
        reopened = self.app.components.create_recommendations(self.app)
        reopened.load()
        reopened.plan.run = fake
        reopened.refreshModels()
        self.wait_for(lambda: not reopened.state["busy"])
        self.assertEqual(reopened.state["modelIndex"], 1)
        reopened.plan.run = lambda *args: {"client": "sample", "models": [first]}
        reopened.refreshModels()
        self.wait_for(lambda: not reopened.state["busy"])
        self.assertEqual(reopened.state["modelIndex"], 1)
        self.assertFalse(reopened.state["modelReady"])
        reopened.plan.store.save(dict(client_id="other", tokens={"test": True}))
        reopened.load()
        self.assertFalse(reopened.state["modelReady"])
        reopened.plan.run = lambda *args: {"client": "other", "models": [first, second]}
        reopened.refreshModels()
        self.wait_for(lambda: not reopened.state["busy"])
        self.assertEqual(reopened.state["modelIndex"], 0)
        self.assertEqual(reopened.state["notes"], "Тайны")
        self.assertFalse(reopened.state["includeHistory"])
        self.assertEqual(reopened.state["count"], 3)
        reopened.resetTaste()
        self.assertFalse(reopened.state["votes"] or reopened.state["notes"] or reopened.state["count"])

    def test_language_updates_open_settings_and_persists_per_profile(self):
        import i18n
        import viewmodel as vm
        self.addCleanup(i18n.set_language, "ru")
        app = self.app
        app.enable_async_scans()
        app.navigate("settings")
        QTest.qWait(50)
        self.assertEqual(app.languageId, "ru")
        self.click(self.find("objectName", "language-en"))
        self.wait_for(lambda: not app.scanActive)
        self.assertEqual(app.headerTitle, "Settings")
        self.assertEqual(self.window.title(), "BetterMPV — Control center")
        self.find("text", "App language")
        self.find("text", "Playback")
        self.find("text", "Remember tracks")
        self.assertEqual(vm.plural(21, "hour", "hours", "hours"), "hours")
        self.assertEqual(vm.fmt_bytes(2048), "2.0 KB")
        self.assertEqual(app.storage["rows"][0]["seasons"][0].split("   ")[0], "Season 1")
        self.assertEqual(app.playerPanel["current"]["kindLabel"], "TV show")
        app.navigate("storage")
        QTest.qWait(60)
        key = app.storage["rows"][0]["key"]
        message = []
        app.toast.connect(lambda text, kind: message.append(text))
        self.assertFalse(app.prepareDeletion(key))
        self.assertIn("Close this video in the player first", message)
        other = ControlBridge(app.settings["config_dir"], app.settings["state_dir"],
                              logger=logging.getLogger("test"))
        self.assertEqual(other.languageId, "en")
        with tempfile.TemporaryDirectory() as separate:
            self.assertEqual(i18n.read_preference(separate), "ru")
        app.navigate("settings")
        QTest.qWait(50)
        self.click(self.find("objectName", "language-ru"))
        self.wait_for(lambda: not app.scanActive)
        self.assertEqual(app.headerTitle, "Настройки")
        self.find("text", "Воспроизведение")
        self.assertEqual(i18n.read_preference(app.settings["control_dir"]), "ru")

    def test_theme_shortcut_keeps_page_and_syncs_with_picker(self):
        self.app.navigate("library")
        self.app.setSearch("Sample 01")
        toggle = self.find("objectName", "theme-toggle")
        self.assertEqual(toggle.property("glyph"), "light_mode")
        self.click(toggle)
        self.assertEqual(self.app.themeId, "light")
        self.assertEqual(toggle.property("glyph"), "dark_mode")
        self.assertEqual(self.app.page, "library")
        self.assertEqual(self.app.search, "Sample 01")
        self.app.clearSearch()
        self.click(self.find("section", "settings"))
        self.click(self.find("text", "Оформление"))
        self.assertTrue(self.find("objectName", "theme-light").property("active"))
        self.click(toggle)
        self.assertTrue(self.find("objectName", "theme-dark").property("active"))
        self.assertEqual(self.commands, [])

    def test_theme_picker_updates_live_and_persists(self):
        app = self.app
        self.assertEqual(app.themeId, "dark")
        original = self.window.color()
        self.click(self.find("section", "settings"))
        self.click(self.find("text", "Оформление"))
        self.click(self.find("objectName", "theme-light"))
        self.assertEqual(app.themeId, "light")
        self.assertGreater(self.window.color().lightness(), original.lightness())
        self.assertTrue(self.find("objectName", "theme-light").property("active"))
        app.setTheme("unknown")
        self.assertEqual(app.themeId, "light")
        other = ControlBridge(app.settings["config_dir"], app.settings["state_dir"],
                              logger=logging.getLogger("test"))
        self.assertEqual(other.themeId, "light")
        self.click(self.find("objectName", "theme-dark"))
        self.assertEqual(self.window.color(), original)
        self.assertEqual(app.themeId, "dark")
        self.assertEqual(self.commands, [])

    def test_settings_toggles_and_subtitle_preview(self):
        app = self.app
        self.click(self.find("section", "settings"))
        self.assertFalse(any(i.property("key") == "intro" for i in walk(self.window.contentItem())))
        self.click(self.find("text", "Умное продолжение"))
        self.assertEqual(app.rewindSeconds, 0)
        self.click(self.find("text", "10 с"))
        self.assertEqual(app.rewindSeconds, 10)
        self.click(self.find("text", "Стиль субтитров"))
        self.click(self.find("text", "Georgia"))
        self.click(self.find("text", "+0,1 с"))
        self.click(self.find("text", "Применить стиль"))
        self.assertTrue(app.features["custom"])
        self.assertEqual(app.subtitleStyle["sub-font"], "Georgia")
        self.assertIn(("sub_delay", {"delay": .1}), self.commands)
        self.click(self.find("text", "Свой стиль субтитров"))
        self.assertFalse(app.features["custom"])
        self.click(self.find("text", "Данные"))
        self.click(self.find("text", "Автоматический поиск файлов"))
        self.assertFalse(app.features["autoScan"])
        self.click(self.find("text", "Записывать историю и статистику"))
        self.assertFalse(app.features["record"])
        self.click(self.find("text", "Интерфейс"))
        self.click(self.find("text", "Раздел «История»"))
        self.assertFalse(app.features["history"])
        self.assertFalse(any(i.property("glyph") == "schedule" for i in walk(self.window.contentItem())))
        self.click(self.find("text", "Раздел «История»"))
        self.click(self.find("section", "history"))

    def test_movie_and_storage_pages(self):
        app = self.app
        self.click(self.find("section", "movie"))
        self.click(self.find("text", "Папки библиотеки"))
        editor = self.window.findChild(QObject, "libraryFolders")
        other = Path(self.first).parents[2] / "Films"
        other.mkdir()
        (other / "Fictional 1080p.mp4").write_bytes(b"x" * 2048)
        editor.applySelection(-1, QUrl.fromLocalFile(str(other)))
        QTest.qWait(40)
        self.click(self.find("text", "Сохранить"))
        self.assertEqual(app.librarySize, 1)
        self.click(self.find("title", "Fictional 1080p"))
        self.assertEqual(app.selectedOverview["kind"], "movie")
        self.find("text", "Смотреть")
        self.click(self.find("section", "storage"))
        self.assertEqual(app.storage["total"], "2.0 КБ")
        self.click(self.find("text", "По разрешению"))
        self.find("text", "1080p")
        self.click(self.find("hint", "Открыть"))
        self.assertEqual(app.page, "show")
        app.goBack()
        self.assertEqual(app.page, "storage")

        app.enable_async_scans()
        key = app.storage["rows"][0]["key"]
        plan = app.prepareDeletion(key)
        self.assertEqual(plan["files"], [str(other / "Fictional 1080p.mp4")])
        app.confirmDeletion(plan["token"])
        self.wait_for(lambda: not app.scanActive)
        self.assertFalse((other / "Fictional 1080p.mp4").exists())
        self.assertTrue(Path(self.first).exists())
        self.assertNotIn(key, {row["key"] for row in app.storage["rows"]})

    def test_caught_up_series_leaves_watched_filter_when_metadata_arrives(self):
        app = self.app
        key = app.latestCard["id"]
        app.navigate("series")
        app.markProgress(key, "", -1, True)
        app.setFilter("status", "Просмотрено")
        self.assertEqual(app.librarySize, 1)
        cache = app.tmdb.cache
        title = "Необыкновенно длинное название вымышленного сериала " * 3
        meta_key = cache.cache_key(app.components.catalog.shows[key])
        with cache.disk_lock, cache.lock:
            cache.data["shows"][meta_key] = dict(title=title, episodes=8, status="Returning Series")
            cache.publish_locked(meta_key)
        app.components.scans.poll_updates()
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            app.setFilter("status", "Просмотрено")
            QTest.qWait(60)
            self.assertEqual(app.librarySize, 0)
            app.setFilter("status", "В процессе")
            QTest.qWait(60)
            self.assertEqual(app.librarySize, 1)
            self.assertEqual(app.libraryCard(0)["progress"]["cardStatus"], "Ждём продолжения")
            self.assertFalse(self.find("text", "Ждём продолжения").property("truncated"))
            self.find("title", title)
            app.openShow(key)
            QTest.qWait(60)
            self.assertFalse(self.find("objectName", "watch-status").property("done"))
            self.assertFalse(self.find("text", "2/8").property("truncated"))
            self.assertEqual(app.selectedOverview["watchedCount"], 2)
            app.goBack()

    def test_release_captions_update_on_cards_and_title_pages(self):
        app = self.app
        key = app.latestCard["id"]
        app.navigate("series")
        app.markProgress(key, "", -1, True)
        app.setFilter("status", "В процессе")
        cache = app.tmdb.cache
        meta_key = cache.cache_key(app.components.catalog.shows[key])
        title = "Длинное название вымышленного приключенческого сериала " * 3
        upcoming = dict(season_number=2, episode_number=3, air_date="2098-04-15")
        aired = dict(season_number=2, episode_number=2, air_date="2020-05-01")
        for facts, caption in [
            (dict(next_episode_to_air=upcoming), "Серия · 15.04.2098"),
            (dict(ongoing=True, last_episode_to_air=aired), "Есть новые серии"),
            (dict(status="Ended", last_episode_to_air=aired), "Доступно 2 из 8 серий"),
        ]:
            with cache.disk_lock, cache.lock:
                cache.data["shows"][meta_key] = dict(title=title, episodes=8, **facts)
                cache.publish_locked(meta_key)
            app.components.scans.poll_updates()
            for width, height in ((1020, 700), (1400, 900)):
                self.window.resize(width, height)
                QTest.qWait(60)
                self.assertEqual(app.librarySize, 1)
                self.find("title", title)
                self.assertFalse(self.find("text", caption).property("truncated"))
                app.openShow(key)
                QTest.qWait(60)
                self.assertFalse(self.find("text", caption).property("truncated"))
                self.assertFalse(self.find("text", "2/8").property("truncated"))
                app.goBack()

    def test_library_lists_playable_titles_first_across_categories(self):
        app = self.app
        folders, removed = [], []
        kinds = ("movie", "series", "anime")
        for kind in kinds:
            root = Path(self.first).parents[2] / ("Examples " + kind)
            folders.append(dict(path=str(root), kind=kind))
            for title in ("Zulu", "Beta", "Delta"):
                video = root / (title + ".mkv") if kind == "movie" else root / title / "S01E01.mkv"
                video.parent.mkdir(parents=True, exist_ok=True)
                video.touch()
                if title == "Beta":
                    removed.append(video)
                if title == "Delta" and kind != "movie":
                    video.with_name("S01E02.mkv").touch()
                    removed.append(video)
        self.assertEqual(app.saveLibraryFolders(folders), "")
        for video in removed:
            video.unlink()
        app.rescan()
        for kind in kinds:
            self.assertFalse(app.saveEntry("", kind, "Alpha", 0, 0))
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            app.navigate("continue")
            QTest.qWait(60)
            shelf = self.find("objectName", "home-library")
            self.assertEqual(shelf.property("count"), 6)
            for i in range(min(6, shelf.property("columns"))):
                poster = self.find("objectName", f"home-poster-{i}")
                self.assertEqual(poster.property("title"), "Delta" if i < 3 else "Zulu")
            for page in (*kinds, "library"):
                app.navigate(page)
                QTest.qWait(50)
                copies = len(kinds) if page == "library" else 1
                expected = [name for name in ("Delta", "Zulu", "Alpha", "Beta") for _ in range(copies)]
                self.assertEqual([app.libraryCard(i)["folder"] for i in range(app.librarySize)], expected)
                self.find("title", "Delta")
        app.setSearch("ta")
        self.assertEqual([app.libraryCard(i)["folder"] for i in range(app.librarySize)], ["Delta"] * 3 + ["Beta"] * 3)

    def test_year_and_genre_choices_follow_the_open_category(self):
        app = self.app
        self.assertEqual(app.saveLibraryFolders([]), "")
        app.navigate("anime")
        for kind, title in (("movie", "Feature (1987)"), ("series", "Drama (1993)")):
            self.assertFalse(app.saveEntry("", kind, title, 0, 0))
        self.assertEqual(app.facets["year"], [])
        self.assertFalse(app.saveEntry("", "anime", "Voyage (2032)", 0, 0))
        self.assertFalse(app.saveEntry("", "anime", "Untitled", 0, 0))
        self.assertEqual(app.facets["year"], ["2032"])
        cache = app.tmdb.cache
        with cache.disk_lock, cache.lock:
            for title, year, genre in (("Untitled", 2033, "Adventure"), ("Drama (1993)", 1993, "Mystery")):
                key = cache.cache_key({"folder": title})
                cache.data["shows"][key] = dict(year=year, genres=[genre])
                cache.publish_locked(key)
        app.components.scans.poll_updates()
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            app.navigate("anime")
            QTest.qWait(50)
            self.assertEqual(app.facets, dict(year=["2033", "2032"], genre=["Adventure"]))
            self.click(self.find("field", "year"))
            self.click(self.find("modelData", "2033"))
            self.assertEqual(app.librarySize, 1)
            self.assertEqual(app.libraryCard(0)["folder"], "Untitled")
            self.assertEqual(app.facets["year"], ["2033", "2032"])
            app.setFilter("genre", "Adventure")
            app.navigate("library")
            self.assertEqual(app.facets["year"], ["2033", "2032", "1993", "1987"])
            self.assertEqual(app.filters, dict(year="2033", genre="Adventure"))
            app.navigate("series")
            self.assertEqual(app.filters, {})
            self.assertEqual(app.librarySize, 1)
            self.assertEqual(app.facets, dict(year=["1993"], genre=["Mystery"]))
            app.navigate("movie")
            self.assertEqual(app.facets, dict(year=["1987"], genre=[]))

    def test_library_filters_across_categories(self):
        app = self.app
        self.raw.update(default_state())
        app.components.now_playing.sync()
        kinds = ("movie", "series", "anime")
        folders = []
        for kind in kinds:
            root = Path(self.first).parents[2] / ("Examples " + kind)
            title = "Путешествие сквозь далёкие галактики " * 2 + kind
            folder = root if kind == "movie" else root / title
            folder.mkdir(parents=True)
            (folder / (title + ".mkv" if kind == "movie" else "S01E01.mkv")).touch()
            folders.append(dict(path=str(root), kind=kind))
        for roots in ([], folders):
            self.assertEqual(app.saveLibraryFolders(roots), "")
            for width, height in ((1020, 700), (1400, 900)):
                self.window.resize(width, height)
                for page in (*kinds, "library"):
                    app.navigate(page)
                    QTest.qWait(50)
                    self.assertEqual(app.librarySize, len(roots) if page == "library" else int(bool(roots)))
                    fields = [i.property("field") for i in walk(self.window.contentItem()) if i.property("field")]
                    self.assertCountEqual(fields, ["status", "genre", "year", "rating", "collection"])
                    if roots:
                        self.find("title", app.libraryCard(0)["displayTitle"])

    def test_annual_review_empty_populated_and_year_navigation(self):
        app = self.app
        app.navigate("stats")
        QTest.qWait(60)
        self.click(self.find("objectName", "year-review"))
        self.find("text", "Запустите видео из библиотеки, чтобы увидеть статистику.")
        with app.journal.db() as db:
            db.executemany("INSERT INTO sessions(day,series,title,path,seconds) VALUES (?,?,?,?,?)",
                           [(f"{year}-03-15", "test", "Очень длинное название " * 9, "a", duration)
                            for year, duration in [(2021, 25), (2022, 45)]])
        app.activityChanged.emit()
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(80)
            self.assertEqual(self.find("objectName", "report-year").property("text"), "2022")
            self.assertEqual(self.find("objectName", "annual-total").property("text"), "45 с")
            for m in range(12):
                self.assertFalse(self.find("objectName", "month-" + str(m)).property("truncated"))
        self.click(self.find("objectName", "previous-year"))
        self.assertEqual(self.find("objectName", "annual-total").property("text"), "25 с")

    def test_viewing_calendar_labels_align_with_alternate_rows(self):
        import i18n
        self.addCleanup(i18n.set_language, "ru")
        self.app.navigate("stats")
        for language, labels in (("ru", ("Пн", "Ср", "Пт", "Вс")), ("en", ("Mon", "Wed", "Fri", "Sun"))):
            self.app.setLanguage(language)
            for width, height in ((1020, 700), (1400, 900)):
                self.window.resize(width, height)
                QTest.qWait(60)
                chart = self.find("objectName", "viewing-calendar")
                cells = [cell for cell in chart.childItems() if cell.property("modelData")]
                self.assertEqual(len(cells), 26 * 7)
                for label, cell in zip(labels, cells[:7:2]):
                    text = self.find("text", label)
                    self.assertAlmostEqual(text.mapToScene(text.boundingRect().center()).y(),
                                           cell.mapToScene(cell.boundingRect().center()).y(), delta=0.5)

    def test_new_controls(self):
        app = self.app
        key = app.latestCard["id"]
        app.navigate("library")
        QTest.qWait(50)
        self.click(self.find("text", "Просмотр"))
        self.click(self.find("text", "В процессе"))
        self.assertEqual(app.librarySize, 1)
        self.click(self.find("hint", "Сбросить фильтры"))
        self.click(self.find("title", "Sample 00"))
        self.click(self.find("text", "Коллекции"))
        field = self.find("placeholderText", "Название коллекции")
        field.setProperty("text", "Offline")
        self.click(self.find("text", "Создать"))
        self.assertEqual(app.collections, {"Offline": [key]})
        self.click(self.find("text", "Offline   ·   1"))
        self.assertEqual(app.collections["Offline"], [])
        QTest.keyClick(self.window, Qt.Key_Escape)
        QTest.qWait(50)
        self.click(self.find("objectName", "watch-status"))
        self.click(self.find("text", "Весь сериал"))
        self.click(self.find("text", "Просмотрено"))
        self.assertEqual(app.selectedOverview["watchedCount"], 2)
        self.click(self.find("objectName", "watch-status"))
        self.click(self.find("text", "Не просмотрено"))
        self.assertEqual(app.selectedOverview["watchedCount"], 1)
        self.click(self.find("section", "history"))
        self.find("text", "История пока пуста")
        self.click(self.find("section", "stats"))
        self.find("text", "Календарь просмотра")
        self.click(self.find("section", "player"))
        self.click(self.find("text", "Автопереход"))
        self.assertFalse(app.autoplay)

    def test_auto_discovery_and_history(self):
        app = self.app
        app.enable_async_scans()
        new = Path(self.first).parent / "S01E02.mkv"
        new.touch()
        app.components.scans.last_scan -= 31
        app.components.loop.tick()
        self.wait_for(lambda: not app.scanActive)
        self.assertEqual(app.libraryCard(0)["episodeCount"], 3)
        hit = app.components.catalog.playable[self.first.lower().replace(chr(92), "/")]
        app.journal.sampler.last = None
        for i in range(8):
            app.journal.sample(dict(self.raw, position=60+i), hit, "Synthetic", now=i)
        app.navigate("history")
        QTest.qWait(60)
        self.click(self.find("text", "Sample 00"))
        self.assertEqual(app.page, "show")
        app.goBack()
        self.assertEqual(app.page, "history")
        app.navigate("stats")
        QTest.qWait(50)
        self.find("text", "7 с")

    def test_delete_history_outside_library(self):
        app = self.app
        title = "Очень длинное название вымышленного фильма " * 4
        app.navigate("history")
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(60)
            self.find("text", "История пока пуста")
            with app.journal.db() as db:
                db.executemany("""INSERT INTO sessions
                    (path,series,title,label,started,seconds,day,finished)
                    VALUES('gone.mkv','missing',?,'Фильм',?,60,?,1)""",
                    [(title, 100+i, day) for i, day in enumerate(["2024-01-01", "2024-01-02", "2024-01-02"])])
            app.activityChanged.emit()
            QTest.qWait(70)
            self.click(self.find("objectName", "history-delete-0"))
            self.find("text", "Вся история этого фильма")
            self.click(self.find("objectName", "history-all"))
            self.click(self.find("text", "Отмена"))
            self.assertEqual(len(app.history["rows"]), 2)
            self.click(self.find("objectName", "history-delete-0"))
            self.assertFalse(self.find("objectName", "history-all").property("checked"))
            self.click(self.find("objectName", "history-confirm"))
            self.assertEqual([r["day"] for r in app.history["rows"]], ["01.01.2024"])
            self.assertEqual(app.statistics["days"], 1)
            self.click(self.find("objectName", "history-delete-0"))
            self.click(self.find("objectName", "history-all"))
            self.click(self.find("objectName", "history-confirm"))
            self.assertFalse(app.history["rows"])
            self.assertEqual(app.statistics["days"], 0)

    def test_daily_history_expands_and_keeps_the_same_file_open(self):
        from datetime import datetime
        import i18n
        self.addCleanup(i18n.set_language, "ru")
        app = self.app
        app.setLanguage("en")
        start = datetime(2024, 5, 5, 18, 30).timestamp()
        sql = """INSERT INTO sessions
            (path,series,title,label,started,seconds,day,finished)
            VALUES(?,?,?,?,?,?, '2024-05-05', 0)"""
        key = app.latestCard["id"]
        with app.journal.db() as db:
            db.executemany(sql, [
                ("gone.mkv", "removed", "Left", "Фильм", start, 7),
                ("gone.mkv", "removed", "Ушёл", "Movie", start + 11, 14),
                (self.first, key, "Sample", "S01E01", start + 20, 6),
                (self.first, key, "Sample", "S01E01", start + 35, 9),
            ])
        app.navigate("history")
        QTest.qWait(70)
        self.assertEqual(len(app.history["rows"]), 2)
        self.find("text", "Movie   ·   Outside library")
        self.find("text", "15 s")
        self.click(self.find("objectName", "history-summary-0"))
        self.find("text", "18:30:20")
        self.find("text", "18:30:35")
        with app.journal.db() as db:
            db.execute(sql, (self.second, key, "Sample", "S02E01", start + 45, 3))
        app.activityChanged.emit()
        QTest.qWait(50)
        self.find("objectName", "history-session-1-0")
        self.find("text", "18:30:35")
        self.click(self.find("objectName", "history-toggle-1"))
        self.assertFalse(any(i.property("text") == "18:30:35" for i in walk(self.window.contentItem())))
        self.click(self.find("objectName", "history-toggle-2"))
        self.find("text", "18:30:11")
        self.click(self.find("objectName", "history-open-1"))
        self.assertEqual(app.page, "show")

    def test_import_title_from_category_picker_and_rescan(self):
        app = self.app
        app.enable_async_scans()
        app.navigate("series")
        QTest.qWait(40)
        root = Path(self.first).parents[1]
        inbox = root.parent / "Inbox"
        title = "Очень длинное название вымышленного сериала для проверки импорта"
        source = inbox / title
        source.mkdir(parents=True)
        (source / "S01E01.mkv").write_bytes(b"synthetic")
        dialog = self.window.findChild(QObject, "import-picker")
        dialog.setProperty("currentFolder", QUrl.fromLocalFile(str(inbox)))
        self.click(self.find("objectName", "title-import"))
        self.assertEqual(dialog.property("destination"), str(root))
        dialog.reject()
        self.assertTrue(source.is_dir())
        self.click(self.find("objectName", "title-import"))
        picker = next(w for w in self.qt.topLevelWindows() if w.isVisible() and w != self.window)
        for label in (title, "Переместить"):
            def target():
                return next((i for i in walk(picker.contentItem()) if i.property("text") == label), None)
            self.wait_for(target)
            item = target()
            QTest.mouseClick(picker, Qt.LeftButton, Qt.NoModifier,
                             item.mapToScene(item.boundingRect().center()).toPoint())
            QTest.qWait(40)
        self.wait_for(lambda: not app.titleImport.busy and not app.scanActive and app.counts["series"] == 19)
        self.assertFalse(source.exists())
        self.assertEqual((root / title / "S01E01.mkv").read_bytes(), b"synthetic")

    def test_import_destinations_and_empty_category(self):
        app = self.app
        root = Path(self.first).parents[1]
        other = root.parent / ("Дополнительная библиотека с очень длинным названием " * 2).strip()
        other.mkdir()
        app.settings["library_roots"].append(str(other))
        app.components.scans.reload(True, True)
        picker = self.window.findChild(QObject, "import-picker")
        picker.setProperty("currentFolder", QUrl.fromLocalFile(str(root.parent)))
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            app.navigate("anime")
            QTest.qWait(50)
            self.click(self.find("objectName", "title-import"))
            self.assertTrue(self.window.findChild(QObject, "libraryFolders").property("visible"))
            self.click(self.find("text", "Отмена"))
            app.navigate("series")
            QTest.qWait(50)
            self.click(self.find("objectName", "title-import"))
            option = self.find("text", str(other))
            self.assertLessEqual(option.mapToScene(QPointF()).x() + option.width(), width)
            self.click(option)
            self.assertEqual(picker.property("destination"), str(other))
            self.assertTrue(picker.property("visible"))
            picker.reject()
            self.window.requestActivate()
            QTest.qWait(30)
        self.assertEqual(app.counts["series"], 18)

    def test_library_folder_picker_and_cancel(self):
        self.app.navigate("library")
        QTest.qWait(30)
        self.click(self.find("text", "Папки библиотеки"))
        self.click(self.find("text", "Изменить"))
        # Offscreen uses Qt's own picker. Exercise its real acceptance signal.
        picker = next(w for w in self.qt.topLevelWindows() if w.isVisible() and w != self.window)
        for label in ("Sample 02", "Open"):
            def target():
                return next((i for i in walk(picker.contentItem()) if i.property("text") == label), None)
            self.wait_for(target)
            item = target()
            QTest.mouseClick(picker, Qt.LeftButton, Qt.NoModifier,
                             item.mapToScene(item.boundingRect().center()).toPoint())
            QTest.qWait(40)
        original = Path(self.first).parents[1]
        self.find("path", str(original / "Sample 02"))
        self.click(self.find("text", "Отмена"))
        self.click(self.find("text", "Папки библиотеки"))
        self.find("path", str(original))
        self.window.requestActivate()
        QTest.qWait(20)
        QTest.keyClick(self.window, Qt.Key_Escape)
        self.assertFalse(self.window.findChild(QObject, "libraryFolders").property("visible"))
        self.assertFalse((original.parent / "script-opts").exists())

    def test_library_folder_editor_rescans_and_reopens(self):
        app = self.app
        app.enable_async_scans()
        app.navigate("library")
        QTest.qWait(30)
        self.click(self.find("text", "Папки библиотеки"))
        editor = self.window.findChild(QObject, "libraryFolders")
        other = Path(self.first).parents[2] / "Подборка #2"
        (other / "Beta").mkdir(parents=True)
        (other / "Beta" / "01.mp4").touch()
        editor.applySelection(-1, QUrl.fromLocalFile(str(other)))
        QTest.qWait(40)
        row = self.find("path", str(other))
        self.click(next(i for i in walk(row) if i.property("text") == "Аниме"))
        self.click(self.find("text", "Сохранить"))
        self.wait_for(lambda: not (app.scanActive or app.components.status_page.status_active))
        self.assertEqual((app.counts["series"], app.counts["anime"]), (18, 1))
        self.assertEqual(app.status["library"]["animeCount"], 1)
        self.click(self.find("text", "Папки библиотеки"))
        self.assertEqual(self.find("path", str(other)).property("kind"), "anime")
        editor.applySelection(-1, QUrl.fromLocalFile(str(other)))
        QTest.qWait(40)
        self.click(self.find("text", "Сохранить"))
        self.assertTrue(editor.property("visible"))
        self.assertIn("уже есть", editor.property("error"))
        self.click(self.find("text", "Отмена"))
        self.click(self.find("text", "Папки библиотеки"))
        self.click(self.find("hint", "Убрать из библиотеки"))
        self.click(self.find("text", "Сохранить"))
        self.wait_for(lambda: not (app.scanActive or app.components.status_page.status_active))
        self.assertEqual((app.counts["series"], app.counts["anime"]), (0, 1))
        self.assertTrue(Path(self.first).exists())

    def test_folder_editor_waits_for_active_scan(self):
        app = self.app
        app.enable_async_scans()
        release = threading.Event()
        build = app.library.build

        def delayed(force_scan):
            release.wait(4)
            return build(force_scan)

        app.library.build = delayed
        app.manualRefresh()
        try:
            self.click(self.find("text", "Папки библиотеки"))
            self.click(self.find("hint", "Убрать из библиотеки"))
            self.assertFalse(self.find("text", "Сканирую…").isEnabled())
            self.assertTrue(app.saveLibraryFolders([]))
            self.assertEqual(len(app.configuredFolders()), 1)
        finally:
            release.set()
        self.wait_for(lambda: not app.scanActive)
        self.click(self.find("text", "Сохранить"))
        self.wait_for(lambda: not (app.scanActive or app.components.status_page.status_active))
        self.assertEqual(app.counts["all"], 0)
        QTest.qWait(60)  # Let the new empty state finish layout before hit testing.
        self.click(self.find("text", "Выбрать папки"))
        self.find("text", "Нет папок для сканирования")
        self.click(self.find("text", "Отмена"))

    def test_single_result_opens_correct_title_after_grid_and_empty_state(self):
        app = self.app
        app.navigate("library")
        QTest.qWait(40)
        grid = self.find("reuseItems", True)
        grid.positionViewAtEnd()
        QTest.qWait(40)
        for query in ("Sample 17", "Sample 00"):
            app.setSearch("nothing here")
            QTest.qWait(40)
            self.find("text", "Ничего не найдено")
            app.setSearch(query)
            QTest.qWait(60)
            preview = self.find("preview", True)
            self.assertEqual(preview.property("title"), query)
            self.assertGreater(preview.height(), 200)
            self.assertAlmostEqual(preview.width(), grid.width(), delta=1)
            self.assertGreaterEqual(grid.property("cellHeight"), preview.height() - 1)
            self.click(self.find("text", "Подробнее"))
            self.assertEqual(app.selectedShow["folder"], query)
            self.assertEqual(self.commands, [])
            app.goBack()
            app.clearSearch()
            QTest.qWait(50)
            grid = self.find("reuseItems", True)
            self.assertLess(grid.property("cellWidth"), grid.width())
            self.assertEqual(app.librarySize, 18)

    def test_navigation_and_empty_home_fit_across_sidebar_breakpoint(self):
        Path(self.app.settings["resume_state_file"]).write_text('{"entries":{}}', encoding="utf-8")
        self.app.components.scans.reload(True, True)
        self.app.navigate("continue")
        for width, height in ((1020, 700), (1139, 700), (1140, 700), (1400, 900), (1920, 1080)):
            self.window.resize(width, height)
            QTest.qWait(60)
            entries = [item for item in walk(self.window.contentItem()) if item.property("section")]
            tabs = ["continue", "movie", "series", "anime", "backlog", "library"]
            rail = ["player", "calendar", "history", "stats", "storage", "status", "settings"]
            self.assertCountEqual([item.property("section") for item in entries], tabs + rail)
            for sections in (tabs, rail):
                edge = 0
                for section in sections:
                    item = self.find("section", section)
                    pos = item.mapToScene(QPointF())
                    if sections is tabs:
                        self.assertGreaterEqual(pos.x(), edge)
                        edge = pos.x() + item.width()
                        self.assertLessEqual(edge, self.find("objectName", "search-box").mapToScene(QPointF()).x())
                    else:
                        self.assertGreaterEqual(pos.y(), edge)
                        edge = pos.y() + item.height()
                        self.assertLessEqual(edge, height)
            for text in ("Открыть библиотеку", "Выбрать папки", "Папки библиотеки"):
                item = self.find("text", text)
                pos = item.mapToScene(QPointF())
                self.assertGreaterEqual(pos.x(), self.window.property("sideWidth"))
                self.assertGreaterEqual(pos.y(), 0)
                self.assertLessEqual(pos.x() + item.width(), width)
                self.assertLessEqual(pos.y() + item.height(), height)

    def test_backdrop_decode_size_follows_wide_window(self):
        from PySide6.QtGui import QImage

        app = self.app
        image = QImage(3840, 2160, QImage.Format_RGB32)
        image.fill(0xff304060)
        wide = Path(self.first).parent / "wide.jpg"
        self.assertTrue(image.save(str(wide)))
        app.tmdb.backdrop_file = lambda show: wide
        app.components.scans.reload(True, True)
        app.navigate("continue")
        for width in (1020, 2560, 4100):
            self.window.resize(width, 700)
            QTest.qWait(45)
            still = self.find("objectName", "backdrop-image")
            target = min(3840, max(1920, int(still.width() * self.window.devicePixelRatio())))
            self.wait_for(lambda: still.property("sourceSize").width() >= target)
            self.assertLessEqual(still.property("sourceSize").width(), 3840)
            self.assertEqual(still.property("source").toLocalFile().replace("/", os.sep), str(wide))

    def test_backdrop_keeps_native_pixels_for_smaller_and_full_hd_sources(self):
        from PySide6.QtGui import QImage

        app = self.app
        app.navigate("continue")
        for width in (1280, 1920, 2048):
            image = QImage(width, width * 9 // 16, QImage.Format_RGB32)
            image.fill(0xff304060)
            file = Path(self.first).parent / f"wide-{width}.jpg"
            self.assertTrue(image.save(str(file)))
            app.tmdb.backdrop_file = lambda show, path=file: path
            app.components.scans.reload(True, True)
            QTest.qWait(60)
            still = self.find("objectName", "backdrop-image")
            self.assertEqual(still.property("sourceSize").width(), width)
            self.wait_for(lambda: still.implicitWidth() == width)

    def test_detail_backdrop_fits_complete_image_beside_long_title(self):
        from PySide6.QtGui import QImage

        app = self.app
        title = "Необыкновенно длинное название вымышленного произведения " * 3
        app.tmdb.cached = lambda show: dict(title=title, overview=title * 3, year=2031)
        for kind, aspect in (("anime", (16, 9)), ("series", (4, 3)), ("movie", (21, 9))):
            image = QImage(aspect[0] * 60, aspect[1] * 60, QImage.Format_RGB32)
            image.fill(0xffe6c153)
            path = Path(self.first).parent / (kind + ".png")
            self.assertTrue(image.save(str(path)))
            app.tmdb.backdrop_file = lambda show, file=path: file
            app.navigate(kind)
            if kind == "series":
                app.components.scans.reload(True, True)
                key = app.latestCard["id"]
            else:
                self.assertFalse(app.saveEntry("", kind, "Sample " + kind, 0, 0))
                key = app.libraryCard(0)["id"]
            app.openShow(key)
            QTest.qWait(60)
            still = self.find("objectName", "backdrop-image")
            self.wait_for(lambda: still.implicitWidth() == image.width())
            for width, height in ((1020, 700), (1400, 900), (1920, 760)):
                with self.subTest(kind=kind, width=width):
                    self.window.resize(width, height)
                    QTest.qWait(60)
                    banner = still.parentItem()
                    painted = still.property("paintedWidth")
                    self.assertGreater(painted, 0)
                    self.assertLessEqual(painted, still.width() + 1)
                    self.assertLessEqual(still.property("paintedHeight"), banner.height() + 1)
                    self.assertAlmostEqual(painted / still.property("paintedHeight"), aspect[0] / aspect[1], places=2)
                    self.assertAlmostEqual(still.x() + still.width(), banner.width(), delta=1)
                    headline = self.find("objectName", "hero-title")
                    self.assertEqual(headline.property("text"), title)
                    self.assertLess(headline.mapToItem(banner, QPointF(headline.width(), 0)).x(),
                                    banner.width() - painted / 2)
                    more = self.find("objectName", "show-more")
                    self.assertLessEqual(more.mapToScene(QPointF(0, more.height())).y(), height)
            app.goBack()

    def test_idle_player_uses_resume_art_then_poster_then_scalable_mark(self):
        from PySide6.QtGui import QImage

        app = self.app
        self.raw.update(default_state())
        app.components.now_playing.sync()
        files = {}
        for role, size in (("wide", (800, 450)), ("poster", (300, 450))):
            image = QImage(*size, QImage.Format_RGB32)
            image.fill(0xff304060)
            files[role] = Path(self.first).parent / (role + ".jpg")
            self.assertTrue(image.save(str(files[role])))
        app.tmdb.backdrop_file = lambda show: files.get("wide")
        app.tmdb.poster_file = lambda show: files.get("poster")
        app.components.scans.reload(True, True)
        app.navigate("player")
        QTest.qWait(60)
        still = self.find("objectName", "backdrop-image")
        poster = self.find("objectName", "backdrop-poster")
        self.assertEqual(still.property("source"), QUrl(app.latestCard["backdropUrl"]))
        self.assertTrue(still.property("source").isLocalFile())
        self.assertTrue(poster.property("source").isEmpty())
        del files["wide"]
        app.components.scans.reload(True, True)
        QTest.qWait(60)
        self.assertEqual(poster.property("source"), QUrl(app.latestCard["posterUrl"]))
        self.assertTrue(poster.property("source").isLocalFile())
        self.assertEqual(poster.property("sourceSize").width(), 300)
        del files["poster"]
        app.components.scans.reload(True, True)
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(60)
            mark = self.find("objectName", "backdrop-mark")
            self.assertTrue(mark.property("source").toString().endswith(".svg"))
            self.wait_for(lambda: mark.implicitWidth() >= mark.width())

    def open_home_with_progress(self, count):
        app = self.app
        source = Path(app.settings["resume_state_file"])
        entries = {str(i): dict(path=str(Path(self.first).parents[1] / f"Sample {i:02}" / "S01E01.mkv"),
                                position=60, duration=900, updated=1000 - i) for i in range(count)}
        source.write_text(json.dumps({"entries": entries}), encoding="utf-8")
        app.components.scans.reload(True, True)
        app.navigate("continue")
        return source

    def test_home_feature_and_resume_row_fit_and_follow_progress(self):
        app = self.app
        title = "Необыкновенно длинное название вымышленного сериала " * 4
        app.tmdb.cached = lambda show: dict(title=title, overview=title * 3, year=2025, rating=8.2,
                                            genres=["Приключения", "Фантастика"])
        source = self.open_home_with_progress(6)
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(70)
            self.assertEqual(self.find("objectName", "hero-title").property("text"), title)
            play = self.find("objectName", "hero-play")
            details = self.find("objectName", "hero-details")
            self.assertGreaterEqual(play.mapToScene(QPointF()).y(), self.window.property("headerHeight"))
            self.assertLessEqual(play.mapToScene(QPointF()).x() + play.width(), details.mapToScene(QPointF()).x())
            self.assertLessEqual(details.mapToScene(QPointF()).y() + details.height(), height)
            cards = [item for item in walk(self.window.contentItem()) if item.objectName() == "resume-image"]
            self.assertEqual(len(cards), 3)
            for card in cards:
                pos = card.mapToScene(QPointF())
                self.assertGreaterEqual(pos.y(), details.mapToScene(QPointF()).y() + details.height())
                self.assertLessEqual(pos.x() + card.width(), width)
        self.click(self.find("objectName", "hero-details"))
        self.assertEqual(app.selectedOverview["id"], app.latestCard["id"])
        app.goBack()
        source.write_text('{"entries":{}}', encoding="utf-8")
        app.components.scans.reload(True, True)
        QTest.qWait(60)
        self.find("title", "Пока нечего продолжить")
        self.assertFalse(any(i.objectName() == "resume-image" for i in walk(self.window.contentItem())))

    def test_home_library_pages_resize_and_open_after_rescan(self):
        app = self.app
        app.navigate("continue")
        QTest.qWait(60)
        shelf = self.find("objectName", "home-library")
        first = self.find("objectName", "home-poster-0")
        previous = self.find("objectName", "home-library-previous")
        forward = self.find("objectName", "home-library-next")
        self.assertEqual(app.counts["continue"], 1)
        self.assertFalse(previous.isEnabled())
        self.click(forward)
        self.assertEqual(first.property("title"), app.libraryCard(1)["displayTitle"])
        self.click(previous)
        self.assertEqual(first.property("title"), app.libraryCard(0)["displayTitle"])
        columns = shelf.property("columns")
        for _ in range(app.librarySize - columns):
            self.click(forward)
        self.assertFalse(forward.isEnabled())
        self.assertEqual(shelf.property("offset"), app.librarySize - columns)
        self.window.resize(1400, 900)
        QTest.qWait(80)
        self.assertGreater(shelf.property("columns"), columns)
        self.assertEqual(shelf.property("offset"), app.librarySize - shelf.property("columns"))
        self.assertFalse(forward.isEnabled())

        # Insert a new first title, then shrink the results without leaving Home.
        folder = Path(self.first).parents[1] / "A new series"
        folder.mkdir()
        (folder / "S01E01.mkv").touch()
        app.tmdb.cached = lambda show: dict(year=2025 if show["folder"].startswith("A") else 2024)
        app.components.scans.reload(True, True)
        QTest.qWait(70)
        first = self.find("objectName", "home-poster-0")
        self.assertEqual(first.property("title"), app.libraryCard(shelf.property("offset"))["displayTitle"])
        app.setFilter("year", "2025")
        QTest.qWait(60)
        self.assertEqual(app.librarySize, 1)
        self.assertEqual(shelf.property("offset"), 0)
        self.assertTrue(shelf.isVisible())
        self.assertFalse(forward.isVisible())
        first = self.find("objectName", "home-poster-0")
        self.assertEqual(first.property("title"), folder.name)
        self.click(first)
        self.assertEqual(app.selectedOverview["folder"], folder.name)
        app.goBack()
        app.setFilter("status", "В процессе")
        QTest.qWait(60)
        self.assertEqual(app.librarySize, 0)
        self.assertFalse(any(i.objectName() == "home-library" for i in walk(self.window.contentItem())))
        app.setFilter("year", "")
        QTest.qWait(60)
        self.assertEqual(app.librarySize, 1)
        self.assertEqual(app.libraryCard(0)["id"], app.latestCard["id"])
        self.assertFalse(any(i.objectName() == "home-library" for i in walk(self.window.contentItem())))

    def test_home_library_hides_when_last_file_disappears(self):
        app = self.app
        root = Path(self.first).parents[2] / "Films"
        root.mkdir()
        video = root / "Feature.mkv"
        video.touch()
        self.assertEqual(app.saveLibraryFolders([dict(path=str(root), kind="movie")]), "")
        self.assertFalse(app.saveEntry("", "movie", "Manual", 0, 0))
        app.navigate("continue")
        QTest.qWait(60)
        self.assertEqual(self.find("objectName", "home-library").property("count"), 1)
        video.unlink()
        app.rescan()
        QTest.qWait(60)
        self.assertEqual(app.librarySize, 2)
        self.assertFalse(any(i.objectName() == "home-library" for i in walk(self.window.contentItem())))
        video.touch()
        app.rescan()
        QTest.qWait(60)
        self.assertEqual(self.find("objectName", "home-poster-0").property("title"), "Feature")

    def test_home_library_scroll_and_independent_rows(self):
        app = self.app
        source = self.open_home_with_progress(7)
        QTest.qWait(60)
        self.click(self.find("objectName", "home-started-next"))
        shelf = self.find("objectName", "home-library")
        scroller = shelf.parentItem()
        while scroller.property("contentY") is None:
            scroller = scroller.parentItem()
        bottom = scroller.property("contentHeight") - scroller.height()
        self.assertGreater(bottom, 0)
        scroller.setProperty("contentY", bottom)
        QTest.qWait(40)
        self.click(self.find("objectName", "home-library-next"))
        self.assertEqual(shelf.property("offset"), 1)
        self.assertEqual(self.find("objectName", "home-started").property("offset"), 1)
        expected = app.libraryCard(2)["id"]
        self.click(self.find("objectName", "home-poster-1"))
        self.assertEqual(app.selectedOverview["id"], expected)
        app.goBack()
        source.write_text('{"entries":{}}', encoding="utf-8")
        app.components.scans.reload(True, True)
        QTest.qWait(60)
        self.assertEqual(app.counts["continue"], 0)
        self.find("objectName", "home-poster-0")
        self.assertFalse(any(i.objectName() == "home-started" for i in walk(self.window.contentItem())))

    def test_equal_length_search_and_reset(self):
        self.app.setSearch("Sample 01")
        QTest.qWait(40)
        self.find("title", "Sample 01")
        self.app.setSearch("Sample 11")
        QTest.qWait(40)
        self.click(self.find("title", "Sample 11"))
        self.assertEqual(self.app.selectedShow["folder"], "Sample 11")
        self.app.goBack()
        self.app.setSearch("missing")
        QTest.qWait(30)
        self.click(self.find("text", "Сбросить поиск"))
        self.assertEqual(self.app.librarySize, 18)
        self.assertTrue(self.find("reuseItems", True).property("atYBeginning"))

    def test_search_focuses_on_matches_and_restores_filters(self):
        app = self.app
        app.navigate("library")
        app.setFilter("status", "В процессе")
        self.assertEqual(app.librarySize, 1)
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            for query, count in (("Sample 1", 9), ("Sample 11", 1), ("No match", 0), ("Sample 01", 1)):
                app.setSearch(query)
                QTest.qWait(50)
                self.assertEqual(app.librarySize, count)
                self.assertFalse(any(i.property("field") or i.property("text") in ("Поиск", app.headerSubtitle)
                                     for i in walk(self.window.contentItem())))
            self.click(self.find("title", "Sample 01"))
            self.assertEqual(app.selectedShow["folder"], "Sample 01")
            app.goBack()
            QTest.qWait(50)
            self.assertEqual(app.search, "Sample 01")
            self.find("title", "Sample 01")
            app.clearSearch()
            QTest.qWait(50)
            self.find("field", "status")
            self.find("text", app.headerSubtitle)
            self.assertEqual(app.librarySize, 1)
            self.assertEqual(app.libraryCard(0)["folder"], "Sample 00")

    def test_folder_scan_retries_failed_title_after_cooldown(self):
        from metadata.providers import RETRY_AFTER_FAILURE

        app = self.app
        app.enable_async_scans()
        folder = Path(app.settings["library_roots"][0]) / "New Show"
        folder.mkdir()
        (folder / "S01E01.mkv").touch()
        calls = []

        def fetch(show, epoch):
            calls.append(show["folder"])
            if len(calls) == 1:
                return None
            return dict(title="Recovered", year=2031, rating=7.6, updated=time.time())

        def scan():
            app.components.scans.request_scan("folders")
            self.wait_for(lambda: not (app.components.scan_state.active or app.tmdb.is_fetching()))
            app.components.scans.poll_updates()

        app.tmdb._token = lambda: "synthetic"
        app.tmdb._fetch_metadata = fetch
        scan()
        scan()
        self.assertEqual(calls, [folder.name])
        show = next(s for s in app.components.catalog.shows.values() if s["folder"] == folder.name)
        app.tmdb.refresh._failed[app.tmdb.cache_key(show)] -= RETRY_AFTER_FAILURE
        scan()
        self.assertEqual(calls, [folder.name, folder.name])
        card = app.components.catalog.cards[show["id"]]
        self.assertEqual((card["displayTitle"], card["yearText"], card["ratingText"]), ("Recovered", "2031", "7.6"))
        scan()
        self.assertEqual(len(calls), 2)

    def test_manual_refresh_retries_recent_failure_and_keeps_fresh_cards(self):
        app = self.app
        app.enable_async_scans()
        calls = []

        def fetch(show, epoch):
            calls.append(show["folder"])
            if show["folder"] == "Sample 00" and calls.count("Sample 00") == 1:
                return None
            return dict(title=show["folder"], updated=time.time())

        app.tmdb._token = lambda: "synthetic"
        app.tmdb._fetch_metadata = fetch
        for expected in (18, 19, 19):
            app.manualRefresh()
            self.wait_for(lambda: not (app.components.scan_state.active or app.tmdb.is_fetching()))
            self.assertEqual(len(calls), expected)
        self.assertEqual(calls[-1], "Sample 00")
        self.assertEqual(app.tmdb.retry_keys(), set())

    def test_clear_posters_does_not_trigger_download(self):
        app = self.app
        app.enable_async_scans()
        requests = []
        app.tmdb.prefetch = lambda shows, **kw: requests.append(len(shows))
        app.tmdb._fetch_metadata = lambda *a: {"title": "Changed"}
        app.tmdb.ensure_show({"folder": "Sample 00"})
        app.components.loop.tick()
        self.assertEqual(app.latestCard["displayTitle"], "Changed")
        app.clearCache("posters")
        self.wait_for(lambda: not (app.cacheBusy or app.components.scan_state.active or app.components.status_page.status_active))
        self.assertEqual(app.latestCard["displayTitle"], "Sample 00")
        app.components.scans.request_scan("folders")
        self.wait_for(lambda: not app.components.scan_state.active)
        self.assertEqual(requests, [])
        app.manualRefresh()
        self.wait_for(lambda: not (app.components.scan_state.active or app.components.status_page.status_active))
        self.assertEqual(requests, [18])

    def test_scan_started_before_clear_does_not_restore_posters(self):
        app = self.app
        entered, release = threading.Event(), threading.Event()
        build = app.library.build
        calls = []

        def delayed(force_scan):
            entered.set()
            release.wait(3)
            return build(force_scan)

        def fetch(show, epoch):
            calls.append(show["id"])
            return {"title": "obsolete", "updated": time.time()}

        app.library.build = delayed
        app.tmdb._token = lambda: "offline"
        app.tmdb._fetch_metadata = fetch
        app.enable_async_scans()
        app.rescan()
        self.assertTrue(entered.wait(1))
        app.clearCache("posters")
        self.wait_for(lambda: not app.cacheBusy)
        release.set()
        self.wait_for(lambda: not (app.components.scan_state.active or app.components.status_page.status_active or app.tmdb.is_fetching()))
        self.assertEqual(calls, [])
        self.assertEqual(app.tmdb.cache_info()["metadata_entries"], 0)

    def test_slider_recovers_after_rejected_command_with_unchanged_state(self):
        self.app.navigate("player")
        QTest.qWait(30)
        def reject(*args, **kwargs):
            raise RuntimeError("rejected")
        self.app.player_manager.command = reject
        self.app.enable_async_commands()
        for maximum, expected in ((900, 60), (100, 35)):
            slider = self.find("to", maximum)
            with self.assertLogs("test", level="ERROR"):
                self.click(slider)
                self.wait_for(lambda: not self.app.components.commands.active)
            self.assertEqual(slider.property("value"), expected)

    def test_volume_above_100_and_unknown_duration(self):
        self.raw.update(volume=125, duration=0)
        self.app.navigate("player")
        QTest.qWait(30)
        self.find("text", "125%")
        self.assertEqual(self.find("objectName", "time-remaining").property("text"), "—")
        slider = self.find("dragPath", "")
        self.assertFalse(slider.isEnabled())
        self.assertEqual(slider.property("value"), 0)

    def test_sliders_update_immediately_when_range_grows(self):
        self.app.navigate("player")
        QTest.qWait(30)
        for duration, position, volume in [(0, 0, 35), (1600, 1300, 145), (1800, 1630, 180)]:
            self.raw.update(duration=duration, position=position, volume=volume, paused=True)
            self.app.components.now_playing.sync()
            QTest.qWait(20)
            self.assertEqual(self.find("stepSize", 0.1).property("value"), position)
            self.assertEqual(self.find("stepSize", 1).property("value"), volume)

    def test_current_episode_and_season(self):
        self.app.navigate("player")
        self.app.openCurrentShow()
        QTest.qWait(50)
        self.assertEqual(self.app.navSection, "player")
        self.find("isCurrent", True)
        self.click(self.find("text", "Сезон 2  0/1"))
        self.app.components.scans.reload(True)
        QTest.qWait(50)
        self.find("season", 2)
        self.assertEqual(self.app.selectedEpisode(1, 0)["path"], self.second)

    def test_position_only_and_cross_file_drag(self):
        self.app.navigate("player")
        QTest.qWait(30)
        panel_changes = []
        self.app.playerPanelChanged.connect(lambda: panel_changes.append(True))
        for i in range(1, 41):
            self.raw["position"] = i
            self.app.components.now_playing.sync()
        slider = self.find("to", 900)
        self.assertEqual(slider.property("value"), 40)
        self.assertEqual(self.app.player["remainingText"], "−14:20")
        remaining = self.find("objectName", "time-remaining")
        self.assertEqual(remaining.property("text"), "−14:20")
        self.assertFalse(panel_changes)
        point = slider.mapToScene(QPointF(slider.width() * 0.6, slider.height() / 2)).toPoint()
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, point)
        self.assertTrue(slider.property("pressed"))
        seconds = int(900 - slider.property("value"))
        self.assertEqual(remaining.property("text"), f"−{seconds // 60}:{seconds % 60:02}")
        self.raw.update(position=5, path=self.second)
        self.app.components.now_playing.sync()
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, point)
        self.assertFalse(self.commands)
        self.assertEqual(slider.property("value"), 5)
        self.assertEqual(remaining.property("text"), "−14:55")

    def test_remaining_time_and_volume_keys_in_player_and_fullscreen(self):
        self.raw.update(embedded=True, duration=7500, position=1200, paused=True)
        self.app.navigate("player")
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(60)
            self.find("text", "20:00")
            self.find("text", "−1:45:00")
            self.assertFalse(any(i.property("text") == "2:05:00" for i in walk(self.window.contentItem())))
        for key in (Qt.Key_Up, Qt.Key_Up, Qt.Key_Down):
            QTest.keyClick(self.window, key)
        self.click(self.find("objectName", "video-fullscreen"))
        self.find("text", "−1:45:00")
        QTest.keyClick(self.window, Qt.Key_Down)
        self.click(self.find("objectName", "video-tracks"))
        QTest.keyClick(self.window, Qt.Key_Up)
        QTest.keyClick(self.window, Qt.Key_Escape)
        QTest.keyClick(self.window, Qt.Key_Escape)
        self.app.navigate("library")
        QTest.keyClick(self.window, Qt.Key_Down)
        self.assertEqual(self.commands, [("volume_by", {"delta": step}) for step in (5, 5, -5, -5)])

    def test_delayed_cache_clear_is_nonblocking(self):
        self.app.enable_async_scans()
        entered, release = threading.Event(), threading.Event()
        calls = []

        def delayed():
            calls.append(True)
            entered.set()
            release.wait(2)

        self.app.tmdb.clear_cache = delayed
        self.app.clearCache("posters")
        self.assertTrue(entered.wait(1))
        self.assertTrue(self.app.cacheBusy)
        self.app.clearCache("posters")
        self.app.navigate("library")
        self.assertEqual(self.app.page, "library")
        release.set()
        self.wait_for(lambda: not (self.app.cacheBusy or self.app.components.scan_state.active or self.app.components.status_page.status_active))
        self.assertEqual(len(calls), 1)

    def test_file_switch_discards_pending_seek(self):
        started, release = threading.Event(), threading.Event()

        def command(name, params, *, expected_path):
            if name == "next_episode":
                self.assertEqual(expected_path, self.raw["path"])
            self.commands.append((name, params))
            started.set()
            release.wait(2)

        self.app.player_manager.command = command
        self.app.enable_async_commands()
        self.app.nextEpisode()
        self.assertTrue(started.wait(1))
        self.app.seek(50)
        self.app.selectAudio(2)
        self.app.setVolume(35)
        self.app.setVolume(70)
        self.raw["path"] = self.second
        release.set()
        self.wait_for(lambda: not self.app.components.commands.active)
        self.assertEqual(self.commands, [("next_episode", {}), ("volume", {"value": 70})])

    def test_fractional_scroll_moves_native_picture_without_resizing(self):
        from video_host import surface_rect

        original = QRectF(20, 138, 621, 349)
        for offset in (0, 0.1, 0.5, 0.9, 131.6, 212.1, 213):
            rect = surface_rect(original.translated(0, -offset))
            self.assertEqual(rect.size(), original.size().toSize())
            self.assertAlmostEqual(rect.y(), original.y() - offset, delta=0.5)

    def test_video_scrolls_with_controls_to_make_space_for_settings(self):
        self.app.navigate("player")
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            self.raw.update(default_state())
            self.app.components.now_playing.sync()
            QTest.qWait(50)
            self.assertIsNone(self.window.property("videoTarget"))
            self.find("text", "Запустить mpv")
            self.raw.update(running=True, connected=True, embedded=True, idle=False, duration=900,
                            path="https://example.invalid/test.mkv", media_title="Очень длинное название " * 12)
            self.app.components.now_playing.sync()
            QTest.qWait(60)
            scroll = self.find("objectName", "player-scroll")
            slot = self.window.property("videoTarget")
            control = self.find("objectName", "video-pip")
            settings = self.find("text", "Стиль субтитров")
            footer = self.find("text", "Закрыть mpv")

            def bounds(item):
                return item.mapRectToScene(item.boundingRect())

            picture, button, options = bounds(slot), bounds(control), bounds(settings)
            self.assertLess(picture.bottom(), button.top())
            self.assertLess(button.bottom(), height - 90)
            QTest.wheelEvent(self.window, picture.center().toPoint(), QPoint(0, -120))
            QTest.qWait(100)
            self.assertGreater(scroll.property("contentY"), 0)
            self.assertLess(bounds(slot).top(), picture.top())
            self.wait_for(lambda: not scroll.property("scrolling"))
            bottom = scroll.property("contentHeight") - scroll.height()
            for fraction in (0.25, 0.6, 0.85, 1):
                scroll.setProperty("contentY", bottom * fraction)
                QTest.qWait(20)
                for item, initial in ((slot, picture), (control, button), (settings, options)):
                    self.assertAlmostEqual(bounds(item).top(), initial.top() - bottom * fraction, delta=1)
                    self.assertEqual(bounds(item).size(), initial.size())
            self.assertLess(bounds(self.find("text", "Автопереход")).top(), bounds(scroll).center().y())
            self.assertGreater(bounds(settings).top(), bounds(control).bottom())
            self.assertLess(bounds(footer).bottom(), height)
            self.click(settings)
            self.assertIsNone(self.window.property("videoTarget"))
            QTest.keyClick(self.window, Qt.Key_Escape)
            self.raw.update(tracks=[dict(type="audio", id=i, lang="ru", title=f"Звуковая дорожка {i}")
                                    for i in range(1, 25)])
            self.app.components.now_playing.sync()
            QTest.qWait(60)
            scroll.setProperty("contentY", scroll.property("contentHeight") - scroll.height())
            QTest.qWait(30)
            self.assertLess(bounds(slot).bottom(), bounds(scroll).top())
            self.assertLess(bounds(footer).bottom(), height)
            self.app.navigate("movie")
            self.app.navigate("player")
            QTest.qWait(50)
            self.assertEqual(bounds(slot), picture)

    def test_embedded_scroll_moves_one_window_and_returns_keyboard_focus(self):
        from unittest.mock import patch

        from video_host import VideoHost

        # Offscreen window IDs aren't Win32 handles. Exercise Qt's window hierarchy.
        with patch("ctypes.windll", create=True):
            video = VideoHost(self.window)
        self.raw.update(embedded=True)
        self.app.navigate("player")
        self.wait_for(lambda: video.surface.isVisible() and video.surface.parent() == video.sheet)
        scroll = self.find("objectName", "player-scroll")
        pause = next(i for i in walk(video.sheet.contentItem()) if i.property("glyph") == "pause")
        self.assertIs(self.window.property("videoTarget").window(), pause.window())
        self.assertIs(video.sheet.parent(), video.viewport)
        picture = video.surface.geometry()
        viewport = video.viewport.geometry()
        button = pause.mapToScene(QPointF())
        for delta in (-120, -120, -120, 120):
            QTest.wheelEvent(video.sheet, picture.center() - video.sheet.position(), QPoint(0, delta))
            QTest.qWait(70)
            self.assertAlmostEqual(video.sheet.y(), -scroll.property("contentY"), delta=1)
            self.assertEqual(video.viewport.geometry(), viewport)
            self.assertEqual(video.surface.geometry(), picture)
            self.assertEqual(pause.mapToScene(QPointF()), button)
        self.assertLess(video.sheet.y(), 0)
        self.window.requestActivate()
        self.wait_for(lambda: self.qt.focusWindow() == self.window)
        search = next(i for i in walk(self.window.contentItem()) if i.property("placeholderText") in
                      ("Поиск", "Поиск по библиотеке"))
        self.click(search)
        self.assertFalse(self.window.property("spaceEnabled"))
        point = pause.mapToScene(pause.boundingRect().center()).toPoint()
        QTest.mouseClick(video.sheet, Qt.LeftButton, Qt.NoModifier, point)
        self.assertTrue(self.window.property("spaceEnabled"))
        self.assertEqual(self.commands, [("play_pause", {})])
        self.messages[:] = [msg for msg in self.messages if msg not in (
            "This plugin does not support setParent!", "This plugin does not support setting window masks")]

    def test_native_player_menus_follow_controls_and_episode_picker_scrolls_independently(self):
        from unittest.mock import call, patch

        from video_host import VideoHost

        with patch("ctypes.windll", create=True):
            video = VideoHost(self.window)
        self.raw.update(embedded=True, pictureSupported=True)
        self.app.navigate("player")
        self.wait_for(lambda: video.surface.isVisible() and video.surface.parent() == video.sheet)
        scroll = self.find("objectName", "player-scroll")

        def check_panel(name):
            button = next(i for i in walk(video.sheet.contentItem()) if i.objectName() == name)
            QTest.mouseClick(video.sheet, Qt.LeftButton, Qt.NoModifier,
                             button.mapToScene(button.boundingRect().center()).toPoint())
            QTest.qWait(60)
            panel = self.window.property("videoOverlay")
            bounds = panel.mapRectToScene(panel.boundingRect())
            on_card = name != "quick-episodes"
            self.assertIs(panel.window(), video.sheet if on_card else self.window)
            QTest.wheelEvent(panel.window(), bounds.center().toPoint(), QPoint(0, -120))
            self.wait_for(lambda: not scroll.property("scrolling"))
            self.assertEqual(scroll.property("contentY"), 0)
            self.assertTrue(self.window.property("nativePage"))
            picture = video.surface.geometry()
            outside = QPoint(50, 180)
            mask = video.viewport.mask()
            if on_card:
                self.assertTrue(mask.isEmpty())
                overlap = bounds.toRect().intersected(picture)
                self.assertFalse(overlap.isEmpty())
                self.assertFalse(video.surface.mask().contains(overlap.center() - picture.topLeft()))
                self.assertTrue(video.surface.mask().contains(QPoint(10, 10)))
            else:
                self.assertFalse(mask.contains(bounds.center().toPoint() - video.viewport.position()))
                self.assertTrue(mask.contains(outside))
            for delta in (-120, 120):
                QTest.wheelEvent(video.sheet, outside - video.sheet.position(), QPoint(0, delta))
                self.wait_for(lambda: not scroll.property("scrolling"))
                self.assertEqual(video.sheet.y() < 0, delta < 0)
                self.assertIs(video.surface.parent(), video.sheet)
                self.assertEqual(video.surface.geometry(), picture)
                self.assertEqual(video.viewport.mask(), mask)
                self.assertIs(self.window.property("videoOverlay"), panel)
                self.assertEqual(panel.mapRectToScene(panel.boundingRect()), bounds)
                if on_card:
                    self.assertEqual(panel.mapToGlobal(QPointF()).y() - button.mapToGlobal(QPointF()).y(),
                                     bounds.top() - button.mapToScene(QPointF()).y())
            QTest.mouseClick(video.sheet, Qt.LeftButton, Qt.NoModifier, outside)
            self.wait_for(lambda: not self.window.property("tool") and video.viewport.mask().isEmpty())

        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(60)
            for name in ("video-picture", "video-speed", "quick-episodes"):
                with self.subTest(width=width, panel=name), patch("video_host.set_sheet_layer") as layer:
                    check_panel(name)
                    expected = [call(video.sheet, True), call(video.sheet, False)] if name == "quick-episodes" else []
                    self.assertEqual(layer.call_args_list, expected)
            # Opening the menu after scrolling must still expose the close button and all options.
            scroll.setProperty("contentY", scroll.property("contentHeight") - scroll.height())
            QTest.qWait(50)
            self.window.setProperty("tool", "picture")
            QTest.qWait(50)
            panel = self.window.property("videoOverlay")
            visible_bounds = panel.mapRectToScene(panel.boundingRect()).translated(video.sheet.position())
            self.assertGreaterEqual(visible_bounds.top(), 0)
            self.assertLessEqual(visible_bounds.bottom(), video.viewport.height())
            close = next(i for i in walk(video.sheet.contentItem()) if i.objectName() == "close-playback-tools")
            QTest.mouseClick(video.sheet, Qt.LeftButton, Qt.NoModifier,
                             close.mapToScene(close.boundingRect().center()).toPoint())
            self.wait_for(lambda: not self.window.property("tool") and video.surface.mask().isEmpty())
            scroll.setProperty("contentY", 0)
        self.assertFalse(self.commands)
        self.messages[:] = [msg for msg in self.messages if msg not in (
            "This plugin does not support setParent!", "This plugin does not support setting window masks")]

    def test_episode_picker_keeps_wheel_input_at_both_ends(self):
        for number in range(2, 32):
            Path(self.first).with_name(f"S01E{number:02} " + "Длинное название серии " * 3 + ".mkv").touch()
        self.app.components.scans.reload(True, True)
        self.raw.update(embedded=True)
        self.app.navigate("player")
        QTest.qWait(60)
        scroll = self.find("objectName", "player-scroll")
        self.click(self.find("objectName", "quick-episodes"))
        episodes = self.find("objectName", "quick-episode-list")
        inside = episodes.mapToScene(episodes.boundingRect().center()).toPoint()
        outside = scroll.mapToScene(QPointF(40, scroll.height() / 2)).toPoint()

        def wheel(point, delta):
            QTest.wheelEvent(self.window, point, QPoint(0, delta))
            self.wait_for(lambda: not scroll.property("scrolling") and not episodes.property("moving"))

        wheel(inside, -120)
        self.assertGreater(episodes.property("contentY"), 0)
        self.assertEqual(scroll.property("contentY"), 0)
        bottom = episodes.property("contentHeight") - episodes.height()
        episodes.setProperty("contentY", bottom)
        wheel(inside, -120)
        self.assertEqual(scroll.property("contentY"), 0)
        wheel(outside, -120)
        page_offset = scroll.property("contentY")
        self.assertGreater(page_offset, 0)
        self.assertEqual(episodes.property("contentY"), bottom)
        episodes.setProperty("contentY", 0)
        wheel(inside, 120)
        wheel(episodes.mapToScene(QPointF(40, -20)).toPoint(), 120)
        self.assertEqual(scroll.property("contentY"), page_offset)
        self.assertEqual(self.window.property("tool"), "episodes")

    def test_player_wheel_reverses_immediately_and_stops_at_bounds(self):
        self.raw.update(embedded=True)
        self.app.navigate("player")
        QTest.qWait(60)
        scroll = self.find("objectName", "player-scroll")
        slot = self.window.property("videoTarget")
        point = slot.mapToScene(slot.boundingRect().center()).toPoint()

        def wheel(delta):
            QTest.wheelEvent(self.window, point, QPoint(0, delta))

        wheel(-120)
        self.wait_for(lambda: not scroll.property("scrolling"))
        self.assertAlmostEqual(scroll.property("contentY"), min(self.qt.styleHints().wheelScrollLines() * 48,
                                                               scroll.property("contentHeight") - scroll.height()))
        wheel(120)
        self.wait_for(lambda: not scroll.property("scrolling"))
        self.assertEqual(scroll.property("contentY"), 0)
        for _ in range(6):
            wheel(-120)
        self.wait_for(lambda: scroll.property("contentY") > 30)
        before = scroll.property("contentY")
        wheel(120)
        self.wait_for(lambda: not scroll.property("scrolling"))
        self.assertLess(scroll.property("contentY"), before)
        # A burst in a single frame must still accumulate all the wheel notches.
        for _ in range(6):
            wheel(-120)
        self.wait_for(lambda: not scroll.property("scrolling"))
        self.assertAlmostEqual(scroll.property("contentY"), scroll.property("contentHeight") - scroll.height(), delta=1)
        self.assertFalse(self.commands)

    def test_optional_skip_button_over_embedded_video_and_fullscreen(self):
        self.raw.update(embedded=True)
        self.app.navigate("player")
        QTest.qWait(60)
        self.assertIsNone(self.window.property("videoSkip"))
        self.raw.update(intro_skip_active=True, intro_skip_kind="opening")
        self.app.components.now_playing.sync()
        button = self.find("objectName", "skip-segment")
        self.assertEqual(button.property("text"), "Пропустить заставку")
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(50)
            slot = self.find("objectName", "videoSlot")
            bounds = button.mapRectToScene(button.boundingRect())
            area = slot.mapRectToScene(slot.boundingRect())
            self.assertTrue(area.contains(bounds))
            self.assertLess(area.right() - bounds.right(), 30)
            self.assertLess(area.bottom() - bounds.bottom(), 30)
            slider = self.find("to", 900)
            QTest.mouseMove(self.window, slider.mapToScene(QPointF(slider.width() - 1, 16)).toPoint())
            preview = self.find("objectName", "seek-preview")
            self.assertFalse(bounds.intersects(preview.mapRectToScene(QRectF(0, 0, preview.width(), preview.height()))))
            self.assertEqual(self.window.property("videoSkip"), button)
        self.raw.update(intro_skip_active=False, intro_skip_kind="")
        self.app.components.now_playing.sync()
        self.assertFalse(button.isVisible())
        self.assertFalse(self.commands)
        self.click(self.find("objectName", "video-fullscreen"))
        self.raw.update(intro_skip_active=True, intro_skip_kind="ending")
        self.app.components.now_playing.sync()
        self.window.setProperty("controlsShown", False)
        QTest.qWait(40)
        self.assertTrue(button.isVisible())
        self.assertEqual(button.property("text"), "Пропустить титры")
        self.click(button)
        self.assertEqual(self.commands, [("skip_accept", {})])
        self.raw.update(default_state())
        self.app.components.now_playing.sync()
        self.assertIsNone(self.window.property("videoSkip"))

    def test_next_episode_offer_after_outro(self):
        played = []

        def play(path, position, *, after_outro):
            played.append((path, after_outro))
            self.raw.update(path=path, position=0, outro_end=0)

        self.app.player_manager.play = play
        self.app.tmdb.cached = lambda show: {"title": "Очень длинное название сериала " * 8}
        self.raw.update(embedded=True, position=780)
        self.app.navigate("player")
        QTest.qWait(60)

        def update(**values):
            self.raw.update(values)
            self.app.components.now_playing.sync()
            QTest.qWait(30)
            return self.window.property("videoSkip")

        self.assertIsNone(update(position=781))
        self.assertIsNone(update(outro_end=780, position=779))
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            button = update(position=780)
            self.assertEqual(button.property("text"), "Следующая серия")
            slot = self.window.property("videoTarget")
            self.assertTrue(slot.mapRectToScene(slot.boundingRect()).contains(
                button.mapRectToScene(button.boundingRect())))
            self.assertIsNone(update(position=779))
        self.click(self.find("objectName", "video-fullscreen"))
        button = update(intro_skip_active=True, intro_skip_kind="ending")
        point = button.mapToScene(button.boundingRect().center()).toPoint()
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, point)
        button = update(position=781, intro_skip_active=False, intro_skip_kind="")
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, point)
        self.assertFalse(played or self.commands)
        self.assertEqual(button.property("text"), "Следующая серия")
        source = self.raw["path"]
        match = self.app.components.catalog.resume_target(self.first)[1]
        for tick in range(3):
            button = update(position=871 + tick)
            self.app.journal.sample(self.raw, match, "Synthetic", now=tick)
        self.click(button)
        self.wait_for(lambda: not self.app.playerBusy)
        self.assertEqual(played, [(self.second, source)])
        self.assertTrue(self.window.property("cinema"))
        self.assertIsNone(update(position=873, outro_end=780))
        self.app.components.scans.reload()
        episode = self.app.playbackEpisodes()[0]
        self.assertTrue(episode["finished"])
        self.assertEqual((episode["progressPercent"], episode["playCount"]), (100, 1))
        self.assertEqual(self.app.components.catalog.resume_target(self.first)[0], 0)
        with self.app.journal.db() as db:
            self.assertEqual(db.execute("SELECT seconds, finished FROM sessions").fetchall(), [(2, 1)])

    def test_transport_next_confirms_completion_only_after_outro_and_keeps_pip(self):
        self.raw.update(embedded=True, position=700, outro_end=780)
        self.app.navigate("player")
        QTest.qWait(60)
        button = self.find("objectName", "next-episode")
        self.click(button)
        self.assertEqual(self.commands, [("next_episode", {})])
        self.assertFalse(self.app.journal.play_counts())

        source = self.raw["path"]
        played = []

        def play(path, position, *, after_outro):
            played.append((path, after_outro))
            self.raw.update(path=path, position=0, outro_end=0)

        self.app.player_manager.play = play
        self.raw.update(position=873)
        self.app.components.now_playing.sync()
        self.app.navigate("anime")
        pip = self.window.property("floatingPlayer")
        self.wait_for(lambda: pip.isVisible() and button.window() == pip and
                      pip.contentItem().boundingRect().contains(button.mapRectToScene(button.boundingRect())))
        QTest.mouseClick(pip, Qt.LeftButton, Qt.NoModifier, button.mapToScene(button.boundingRect().center()).toPoint())
        self.wait_for(lambda: not self.app.playerBusy)
        self.assertEqual(played, [(self.second, source)])
        self.assertEqual(self.app.page, "anime")
        self.assertTrue(pip.isVisible())
        self.app.components.scans.reload()
        self.assertTrue(self.app.playbackEpisodes()[0]["finished"])

    def test_failed_outro_advance_leaves_partial_progress(self):
        self.raw.update(embedded=True, position=873, outro_end=780)
        self.app.components.now_playing.sync()
        Path(self.second).unlink()
        with self.assertLogs("test", level="ERROR") as errors:
            self.app.playAfterOutro(self.second)
            self.wait_for(lambda: not self.app.playerBusy)
        self.assertIn("play failed", errors.records[0].getMessage())
        self.app.components.scans.reload()
        self.assertEqual(self.app.components.catalog.resume_target(self.first)[0], 60)
        self.assertFalse(self.app.journal.play_counts())

    def test_skip_button_leaves_video_visible_at_all_four_corners(self):
        from video_host import overlay_region

        self.raw.update(embedded=True, intro_skip_active=True, intro_skip_kind="ending")
        self.app.navigate("player")
        QTest.qWait(50)
        button = self.window.property("videoSkip")
        bounds = button.mapRectToScene(button.boundingRect()).toRect()
        radius = button.property("rounding")
        for scale in (1.0, 1.25, 1.5, 2.0):
            hole = overlay_region(bounds, radius, scale)
            self.assertEqual(hole.boundingRect(), bounds)
            self.assertTrue(hole.contains(bounds.center()))
            for corner in (bounds.topLeft(), bounds.topRight(), bounds.bottomLeft(), bounds.bottomRight()):
                self.assertFalse(hole.contains(corner))
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, bounds.center())
        QTest.qWait(130)
        self.assertTrue(button.property("down"))
        self.assertEqual(button.mapRectToScene(button.boundingRect()).toRect(), bounds)
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, bounds.center())
        self.assertEqual(self.commands, [("skip_accept", {})])

    def test_seek_preview_follows_pointer_without_seeking(self):
        self.raw.update(embedded=True, duration=7500, position=1200, paused=True)
        self.app.navigate("player")
        QTest.qWait(40)
        slider = self.find("to", 7500)

        def hover(x):
            point = slider.mapToScene(QPointF(x, slider.height() / 2)).toPoint()
            QTest.mouseMove(self.window, point)
            preview = self.find("objectName", "seek-preview")
            self.assertIsNone(self.window.property("videoOverlay"))
            bounds = preview.mapRectToScene(QRectF(0, 0, preview.width(), preview.height()))
            clip = self.window.property("videoClip")
            target = self.window.property("videoTarget")
            video = target.mapRectToScene(target.boundingRect()).intersected(clip.mapRectToScene(clip.boundingRect()))
            self.assertGreater(bounds.top(), video.bottom())
            self.assertAlmostEqual(bounds.center().x(), point.x(), delta=1)
            self.assertLess(bounds.bottom(), point.y())
            self.assertEqual(slider.property("value"), 1200)
            self.assertFalse(self.commands)
            return point, preview.property("text")

        self.assertEqual(hover(1)[1], "0:00")
        self.assertEqual(hover(slider.width() - 1)[1], "2:05:00")
        preview = self.find("objectName", "seek-preview")
        QTest.mouseMove(self.window, slider.mapToScene(QPointF(0, -5)).toPoint())
        self.assertFalse(preview.isVisible())

        def sweep():
            for fraction in (0.25, 0.55, 0.88, 0.69, 0.36, 0.12):
                hover(slider.width() * fraction)

        sweep()
        self.click(self.find("objectName", "video-pip"))
        sweep()
        self.click(self.find("objectName", "video-pip"))
        self.messages[:] = [msg for msg in self.messages if msg != "This plugin does not support propagateSizeHints()"]
        self.click(self.find("objectName", "video-fullscreen"))
        sweep()
        point, timestamp = hover(slider.width() * 0.73)
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, point)
        self.assertEqual([name for name, _ in self.commands], ["seek"])
        minutes, seconds = divmod(int(self.commands[0][1]["position"]), 60)
        self.assertEqual(timestamp, f"{minutes // 60}:{minutes % 60:02}:{seconds:02}")

    def test_seek_preview_updates_for_changed_and_unknown_duration(self):
        self.raw.update(embedded=True, paused=True)
        self.app.navigate("player")
        QTest.qWait(40)
        slider = self.find("to", 900)
        point = slider.mapToScene(QPointF(slider.width() - 1, slider.height() / 2)).toPoint()
        QTest.mouseMove(self.window, point)
        preview = self.find("objectName", "seek-preview")
        self.assertEqual(preview.property("text"), "15:00")
        self.raw.update(duration=3599.96)
        self.app.components.now_playing.sync()
        self.assertEqual(preview.property("text"), "59:59")
        self.raw.update(duration=0)
        self.app.components.now_playing.sync()
        self.assertFalse(preview.isVisible())
        self.assertIsNone(self.window.property("videoOverlay"))
        self.assertFalse(self.commands)

    def test_seek_commits_once_on_release(self):
        self.app.navigate("player")
        QTest.qWait(40)
        slider = self.find("to", 900)
        point = slider.mapToScene(QPointF(slider.width() * 0.7, slider.height() / 2)).toPoint()
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, point)
        value = slider.property("value")
        self.raw.update(position=100)
        self.app.components.now_playing.sync()
        self.assertEqual(slider.property("value"), value)
        self.assertFalse(self.commands)
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, point)
        self.assertEqual([name for name, _ in self.commands], ["seek"])

    def test_volume_changes_during_drag_without_echoing_player_updates(self):
        self.app.navigate("player")
        QTest.qWait(40)
        slider = self.find("stepSize", 1)
        middle = slider.mapToScene(slider.boundingRect().center()).toPoint()
        right = slider.mapToScene(QPointF(slider.width() - 1, slider.height() / 2)).toPoint()
        for maximum in (100, 125):
            self.raw.update(volume=maximum)
            self.app.components.now_playing.sync()
            self.assertFalse(self.commands)
            QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, right)
            QTest.mouseMove(self.window, middle)
            value = slider.property("value")
            self.assertAlmostEqual(value, maximum / 2, delta=2)
            self.assertEqual(self.commands, [("volume", {"value": value})])
            self.raw.update(volume=value)
            self.app.components.now_playing.sync()
            self.assertEqual(slider.property("to"), maximum)
            QTest.mouseMove(self.window, right)
            self.assertEqual(self.commands[-1], ("volume", {"value": maximum}))
            QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, right)
            self.assertEqual(slider.property("value"), maximum)
            self.assertEqual(len(self.commands), 2)
            self.commands.clear()

    def test_grid_at_end_after_history_change(self):
        self.app.navigate("library")
        QTest.qWait(40)
        grid = self.find("reuseItems", True)
        grid.positionViewAtEnd()
        QTest.qWait(40)
        end = grid.property("contentY")
        self.assertGreater(end, 0)
        history = Path(self.app.settings["resume_state_file"])
        history.write_text('{"entries":[]}', encoding="utf-8")
        self.app.components.scans.reload()
        QTest.qWait(40)
        self.assertAlmostEqual(grid.property("contentY"), end, delta=2)
        self.assertEqual(self.app.counts["continue"], 0)
        self.click(self.find("title", "Sample 17"))
        self.assertEqual(self.app.selectedShow["folder"], "Sample 17")

    def test_track_changes_and_disabled_overlay(self):
        self.raw.update(tracks=[{"id": 2, "type": "audio", "lang": "ru", "title": "First"},
                                {"id": 4, "type": "sub", "lang": "en", "selected": True}])
        self.app.navigate("player")
        QTest.qWait(40)
        self.raw["tracks"] = [{"id": 3, "type": "audio", "lang": "en", "title": "Second"},
                              {"id": 4, "type": "sub", "lang": "en", "selected": True}]
        self.app.components.now_playing.sync()
        QTest.qWait(40)
        self.click(self.find("text", "EN · Second"))
        self.click(self.find("text", "Выкл"))
        self.assertEqual(self.commands, [("audio", {"id": 3}), ("subtitle", {"id": "no"})])
        self.app.components.session.busy = True
        self.app.busyChanged.emit()
        self.click(self.find("section", "library"))
        self.assertEqual(self.app.page, "player")

    def test_failed_quit_is_reported(self):
        self.app.navigate("player")
        errors = []
        self.app.toast.connect(lambda message, kind: errors.append(kind))
        self.app.player_manager.quit = lambda: None
        self.app.quitMpv()
        self.wait_for(lambda: not self.app.playerBusy)
        self.assertEqual(errors, ["error"])

    def test_playback_commands_and_season_deletion(self):
        app = self.app
        app.openShow(app.latestCard["id"])
        QTest.qWait(50)
        play = []
        app.components.playback.start_play = lambda path, position, key: play.append((path, position))
        app.playShow(app.latestCard["id"])
        app.playShowNext(app.latestCard["id"])
        app.playEpisode(self.first, app.latestCard["id"], True)
        self.assertEqual(play, [(self.first, 60), (self.second, 0), (self.first, 0)])
        self.click(self.find("text", "Сезон 2  0/1"))
        app.enable_async_scans()
        Path(self.second).unlink()
        app.components.scans.last_scan -= 31
        app.components.loop.tick()
        self.wait_for(lambda: not app.scanActive)
        QTest.qWait(40)
        self.find("season", 2)
        self.assertTrue(app.selectedEpisode(1, 0)["missing"])
        self.assertFalse(app.selectedEpisode(0, 0)["missing"])
        self.find("text", "Нет на диске")
        self.assertFalse(app.latestCard["progress"]["showNext"])
        app.playEpisode(self.second, app.latestCard["id"], True)
        self.assertEqual(len(play), 3)
        Path(self.second).touch()
        app.rescan()
        self.wait_for(lambda: not app.scanActive)
        self.assertFalse(app.selectedEpisode(1, 0)["missing"])
        self.assertTrue(app.latestCard["progress"]["showNext"])

    def test_manual_refresh_during_initial_scan(self):
        self.app.enable_async_scans()
        build = self.app.library.build
        calls = []

        def delayed(force_scan):
            calls.append(force_scan)
            time.sleep(0.04)
            return build(force_scan)

        self.app.library.build = delayed
        self.app.initialize()
        self.app.manualRefresh()
        self.app.rescan()
        self.app.rescan()
        self.app.setSearch("Sample 13")
        self.wait_for(lambda: not self.app.components.scan_state.active and not self.app.components.status_page.status_active)
        self.assertEqual(calls, [True, True])
        self.assertFalse(self.app.rescanBusy or self.app.refreshBusy)
        self.assertEqual(self.app.libraryCard(0)["folder"], "Sample 13")

    def test_real_titles_in_show_player_and_mpv(self):
        app = self.app
        show_id = app.latestCard["id"]
        raw_show = app.components.catalog.shows[show_id]
        key = app.tmdb.cache_key(raw_show)
        now = int(time.time())
        app.tmdb.cache.data["shows"][key] = {
            "title": "Настоящее шоу", "original_title": "Real Show", "year": 2024,
            "updated": now, "tmdb_id": 99,
        }
        app.tmdb.cache.data.setdefault("episode_ratings", {})[key] = {
            "tmdb_id": 99,
            "seasons": {
                "1": {"updated": now, "source": "omdb", "stills_checked": True, "titles_checked": True,
                      "episodes": {"1": {"rating": 9.1, "votes": 5, "source": "IMDb",
                                          "title": "Настоящая серия"}}},
                "2": {"updated": now, "source": "omdb", "stills_checked": True, "titles_checked": True,
                      "episodes": {"1": {"title": "Вторая серия"}}},
            },
        }
        app.components.views.rebuild()
        app.components.now_playing.refresh()
        captured = []
        app.player_manager.set_media_title = lambda path, title: captured.append((path, title)) or True
        app.components.titles.sync(force=True)
        self.wait_for(lambda: bool(captured))
        self.assertEqual(captured[-1][0].replace("\\", "/").lower(),
                         self.raw["path"].replace("\\", "/").lower())
        self.assertEqual(captured[-1][1], "Настоящее шоу · S01E01 · Настоящая серия")
        self.assertEqual(app.playerPanel["nextLabel"], "S02E01 · Вторая серия")
        app.openShow(show_id)
        QTest.qWait(50)
        self.find("text", "Настоящая серия")
        self.assertEqual(app.headerTitle, "Настоящее шоу")
        self.assertIn("Real Show", app.headerSubtitle)
        self.assertIn("2024", app.headerSubtitle)
        self.assertNotIn("Sample 00", app.headerSubtitle)
        app.navigate("player")
        QTest.qWait(50)
        self.assertEqual(app.headerSubtitle, "Настоящее шоу · S01E01 · Настоящая серия")
        self.find("text", "S01E01 · Настоящая серия")
        self.find("hint", "Следующая серия · S02E01 · Вторая серия")

    def test_episode_ratings_in_show_and_player(self):
        app = self.app
        show_id = app.latestCard["id"]
        app.openShow(show_id)
        QTest.qWait(40)
        raw = app.components.catalog.shows[show_id]
        key = app.tmdb.cache_key(raw)
        app.tmdb.cache.data.setdefault("episode_ratings", {})[key] = {
            "tmdb_id": 123,
            "seasons": {"1": {"updated": int(time.time()),
                              "episodes": {"1": {"rating": 8.7, "votes": 321}}}},
        }
        app.components.views.rebuild()
        QTest.qWait(60)
        episode = app.selectedEpisode(0, 0)
        self.assertTrue(episode["hasRating"])
        self.assertEqual(episode["ratingText"], "8.7")
        self.assertEqual(episode["ratingVotes"], 321)
        self.find("text", "8.7")

        app.components.now_playing.refresh()
        QTest.qWait(50)
        self.assertTrue(app.components.session.view["current"]["hasRating"])
        self.assertEqual(app.components.session.view["current"]["ratingText"], "8.7")
        app.navigate("player")
        QTest.qWait(60)
        self.find("text", "8.7")

    def test_tracker_is_explicit_and_uses_current_context(self):
        from unittest.mock import patch
        from urllib.parse import parse_qs, urlsplit

        def check_toolbar(query):
            for button, host, path, key in (
                ("tracker-search", "thepiratebay.org", "/search.php", "q"),
                ("rutracker-search", "rutracker.org", "/forum/tracker.php", "nm"),
            ):
                self.click(self.find("objectName", "tracker-menu"))
                self.click(self.find("objectName", button))
                url = urlsplit(open_url.call_args.args[0])
                self.assertEqual((url.scheme, url.netloc, url.path), ("https", host, path))
                self.assertEqual(parse_qs(url.query), {key: [query]} if query else {})
                self.assertFalse(url.fragment)

        with patch("desktop.navigation.open_url", return_value=True) as open_url:
            app = self.app
            app.navigate("library")
            app.setSearch("Сигнал & #7")
            QTest.qWait(50)
            open_url.assert_not_called()
            check_toolbar("Сигнал & #7")
            app.clearSearch()
            app.openShow(app.latestCard["id"])
            QTest.qWait(60)
            check_toolbar(app.latestCard["displayTitle"])
            app.navigate("player")
            QTest.qWait(50)
            check_toolbar(app.playerPanel["current"]["showTitle"])
            app.navigate("settings")
            check_toolbar("")
            self.assertEqual(open_url.call_count, 8)

    def test_rutracker_empty_results_and_title_menu(self):
        from unittest.mock import patch
        from urllib.parse import urlencode

        app = self.app
        base = "https://rutracker.org/forum/tracker.php"
        title = ("Длинное название вымышленного сериала " * 4).strip()

        self.assertEqual(app.saveEntry("", "series", title, 0, 0), "")
        show_id = next(k for k, card in app.components.catalog.cards.items() if card["displayTitle"] == title)

        def check_action(label, query=""):
            button = next(i for i in walk(self.window.contentItem())
                          if i.property("text") == label and i.property("glyph") == "open_in_new"
                          and i.objectName() != "rutracker-search")
            self.click(button)
            open_url.assert_called_once_with(base + ("?" + urlencode({"nm": query}) if query else ""))
            open_url.reset_mock()

        with patch("desktop.navigation.open_url", return_value=True) as open_url:
            for width, height in ((1020, 700), (1400, 900)):
                self.window.resize(width, height)
                app.navigate("movie")
                QTest.qWait(60)
                check_action("RuTracker")
                app.setSearch(title)
                QTest.qWait(60)
                check_action("Искать на RuTracker", title)
                app.clearSearch()
                app.navigate("series")
                QTest.qWait(60)
                self.click(self.find("objectName", "tracker-menu"))
                pirate = self.find("objectName", "tracker-search")
                ru = self.find("objectName", "rutracker-search")
                self.assertLessEqual(pirate.y() + pirate.height(), ru.y())
                self.assertLessEqual(ru.x() + ru.width(), ru.parentItem().width())
                QTest.keyClick(self.window, Qt.Key_Escape)
                app.openShow(show_id)
                QTest.qWait(60)
                self.click(self.find("objectName", "show-more"))
                check_action("RuTracker", title)

    def test_tracker_rejects_unknown_sites_and_keeps_paths_local(self):
        from unittest.mock import patch

        with patch("desktop.navigation.open_url", return_value=True) as open_url:
            self.assertFalse(self.app.openTrackerSearch("unknown", "Sample"))
            open_url.assert_not_called()
            for query in ("https://example.invalid/video", r"C:\Media\Sample.mkv", "/media/sample"):
                self.app.openTrackerSearch("rutracker", query)
                open_url.assert_called_once_with("https://rutracker.org/forum/tracker.php")
                open_url.reset_mock()

    def test_storage_confirmation_and_permanent_delete(self):
        app = self.app
        app.navigate("storage")
        QTest.qWait(60)
        key = app.storage["rows"][0]["key"]
        target = app.components.catalog.shows[key]["episodes"]
        paths = [Path(ep["path"]) for ep in target]
        sidecar = paths[0].with_suffix(".srt")
        sidecar.write_text("test")
        other = Path(self.first).parents[1] / "Sample 17" / "S01E01.mkv"
        self.raw.update(default_state())
        app.components.now_playing.sync()
        self.click(self.find("objectName", "delete-" + key))
        self.click(self.find("objectName", "cancel-delete"))
        self.assertTrue(all(path.exists() for path in paths))
        self.click(self.find("objectName", "delete-" + key))
        self.click(self.find("objectName", "confirm-delete"))
        self.assertFalse(any(path.exists() for path in paths))
        self.assertTrue(sidecar.exists())
        self.assertTrue(other.exists())
        self.assertTrue(app.components.catalog.cards[key]["missing"])
        self.assertNotIn(key, [row["key"] for row in app.storage["rows"]])

    def test_missing_series_and_anime_controls(self):
        app = self.app
        self.raw.update(default_state())
        app.components.now_playing.sync()
        for kind in ("series", "anime"):
            root = Path(self.first).parents[2] / ("Examples " + kind)
            folder = root / ("Путешествие сквозь далёкие галактики " * 2 + kind)
            folder.mkdir(parents=True)
            for season in (1, 2):
                (folder / f"S{season:02}E01.mkv").touch()
            app.saveLibraryFolders([dict(path=str(root), kind=kind)])
            app.navigate("storage")
            key = app.storage["rows"][0]["key"]
            app.markProgress(key, "", 1, True)
            app.confirmDeletion(app.prepareDeletion(key)["token"])
            for width, height in ((1020, 700), (1400, 900)):
                self.window.resize(width, height)
                app.navigate(kind)
                QTest.qWait(60)
                self.find("text", "Нет на диске")
                self.find("objectName", "clear-missing")
                app.openShow(key)
                QTest.qWait(60)
                self.find("text", "Нет на диске")
                self.find("text", "Сезон 1  1/1")
                self.find("text", "Сезон 2  0/1")
                self.assertFalse(any(item.property("glyph") in ("play_arrow", "restart_alt", "skip_next")
                                     for item in walk(self.window.contentItem())))
            self.click(self.find("objectName", "show-more"))
            self.click(self.find("objectName", "remove-title"))
            self.click(self.find("objectName", "confirm-removal"))
            self.assertEqual(app.page, kind)
            for width, height in ((1020, 700), (1400, 900)):
                self.window.resize(width, height)
                QTest.qWait(60)
                self.find("text", "Аниме пока не найдено" if kind == "anime" else "Сериалов пока не найдено")

    def test_storage_retains_partial_movie_in_grid_preview_and_details(self):
        import i18n
        self.addCleanup(i18n.set_language, "ru")
        app = self.app
        folder = Path(self.first).parents[2] / "Films"
        folder.mkdir()
        video = folder / ("В поисках далёкой планеты " * 3 + "2020.mkv")
        video.write_bytes(b"synthetic")
        other = folder / "Январь.mkv"
        other.touch()
        Path(app.settings["resume_state_file"]).write_text(json.dumps({
            "entries": {"a": {"path": str(video), "position": 60, "duration": 900}}
        }), encoding="utf-8")
        self.raw.update(default_state())
        app.components.now_playing.sync()
        self.assertEqual(app.saveLibraryFolders([dict(path=str(folder), kind="movie")]), "")
        key = app.latestCard["id"]
        app.enable_async_scans()
        app.navigate("storage")
        QTest.qWait(60)
        self.click(self.find("objectName", "delete-" + key))
        self.find("text", "Фильм останется в библиотеке. Прогресс и история просмотра сохранятся.")
        self.click(self.find("objectName", "confirm-delete"))
        self.wait_for(lambda: not app.scanActive)
        self.assertFalse(video.exists())
        self.assertEqual(app.counts["continue"], 0)
        self.assertEqual(app.counts["movie"], 2)
        self.assertEqual(len(app.storage["rows"]), 1)
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            app.navigate("movie")
            QTest.qWait(60)
            self.find("text", "Нет на диске")
            clear = self.find("objectName", "clear-missing")
            self.assertLessEqual(clear.mapToScene(QPointF()).x() + clear.width(), width)
            self.click(clear)
            self.find("text", video.stem)
            self.click(self.find("objectName", "cancel-removal"))
            app.setSearch("планеты")
            QTest.qWait(60)
            self.assertFalse(clear.isVisible())
            self.find("preview", True)
            self.find("text", "Нет на диске")
            app.openShow(key)
            QTest.qWait(60)
            self.find("text", "Нет на диске")
            self.assertTrue(app.selectedShow["hasProgress"])
            self.assertFalse(app.selectedShow["progress"]["primaryPath"])
            self.assertFalse(app.selectedShow["restartLabel"])
            self.assertFalse(any(item.property("glyph") in ("play_arrow", "restart_alt")
                                 for item in walk(self.window.contentItem())))
            app.goBack()
            app.clearSearch()
            app.setSearch("нет совпадений")
            QTest.qWait(60)
            self.find("text", "Ничего не найдено")
            app.clearSearch()
        app.setLanguage("en")
        self.wait_for(lambda: not app.scanActive)
        QTest.qWait(60)
        self.find("text", "Not on disk")
        self.click(self.find("objectName", "clear-missing"))
        self.click(self.find("objectName", "erase-watch-data"))
        self.find("text", "Watch history and progress will be permanently erased.")
        self.click(self.find("objectName", "cancel-removal"))
        self.assertIn(key, app.components.catalog.cards)
        app.openShow(key)
        QTest.qWait(60)
        self.click(self.find("objectName", "show-more"))
        self.click(self.find("objectName", "remove-title"))
        self.assertFalse(self.find("objectName", "erase-watch-data").property("checked"))
        self.click(self.find("objectName", "confirm-removal"))
        self.wait_for(lambda: not app.scanActive)
        self.assertEqual(app.page, "movie")
        self.assertNotIn(key, app.components.catalog.cards)
        self.assertTrue(other.is_file())

    def open_card_menu(self, card):
        key = ("missing-card-" if card["missing"] else "library-card-") + card["id"]
        area = self.find("objectName", key)
        point = area.mapToScene(area.boundingRect().center()).toPoint()
        QTest.mouseClick(self.window, Qt.RightButton, Qt.NoModifier, point)
        QTest.qWait(50)
        self.find("objectName", "card-details")

    def test_card_menu_follows_series_and_anime_but_skips_movies(self):
        from journal import Journal
        app = self.app
        app.navigate("library")
        QTest.qWait(60)
        card = app.libraryCard(0)
        self.open_card_menu(card)
        self.click(self.find("objectName", "card-follow"))
        self.assertIn(card["id"], app.following)
        self.open_card_menu(card)
        self.click(self.find("text", "Перестать следить"))
        app.settings["library_roots"] = []
        app.components.scans.reload(True)
        app.tmdb.upcoming = lambda number, day: [dict(day=day.isoformat(), label="S02E03")]
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            for kind, ref in (("series", "tv:72"), ("anime", ""), ("anime", "movie:42"), ("movie", "")):
                app.navigate(kind)
                self.assertFalse(app.saveEntry("", kind, "Длинное название " * 7 + kind, 0, 0, ref))
                QTest.qWait(60)
                card = app.libraryCard(0)
                self.open_card_menu(card)
                if kind == "movie" or ref.startswith("movie:"):
                    self.assertFalse(any(i.objectName() == "card-follow" for i in walk(self.window.contentItem())))
                    QTest.keyClick(self.window, Qt.Key_Escape)
                else:
                    self.click(self.find("text", "Следить за выходом"))
                    self.assertIn(card["id"], Journal(app.settings["control_dir"]).options["following"])
                    app.navigate("calendar")
                    self.wait_for(lambda: not app.releases.busy)
                    row, = app.releases.rows
                    self.assertEqual(row["key"], card["id"])
                    if ref:
                        self.assertEqual(row["label"], "S02E03")
                    else:
                        self.assertTrue(row["note"])
                    app.navigate(kind)
                    QTest.qWait(60)
                    self.open_card_menu(card)
                    self.click(self.find("text", "Перестать следить"))
                    self.assertFalse(app.following or app.releases.rows)
                app.removeEntry(card["id"])

    def test_rate_library_cards_without_changing_watch_status(self):
        app = self.app
        app.navigate("library")
        QTest.qWait(60)
        card = app.libraryCard(0)
        self.open_card_menu(card)
        self.click(self.find("objectName", "score-7"))
        self.assertEqual(app.components.catalog.cards[card["id"]]["personalRating"], 7)
        app.settings["library_roots"] = []
        app.components.scans.reload(True)
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            for kind in ("movie", "series", "anime"):
                app.navigate(kind)
                self.assertFalse(app.saveEntry("", kind, "Длинное название " * 8 + kind, 0, 0))
                QTest.qWait(60)
                key = app.libraryCard(0)["id"]
                self.open_card_menu(app.libraryCard(0))
                self.click(self.find("objectName", "score-9"))
                self.assertEqual(app.libraryCard(0)["personalRating"], 9)
                self.open_card_menu(app.libraryCard(0))
                self.click(self.find("objectName", "card-edit"))
                self.click(self.find("objectName", "entry-save"))
                self.assertEqual(app.libraryCard(0)["personalRating"], 9)
                self.assertFalse(app.libraryCard(0)["watched"] or app.libraryCard(0)["playCount"])
                self.open_card_menu(app.libraryCard(0))
                self.click(self.find("objectName", "clear-rating"))
                self.assertFalse(app.libraryCard(0)["personalRating"])
                app.removeEntry(key)

    def test_manual_card_menu_edit_and_confirm_removal(self):
        app = self.app
        app.settings["library_roots"] = []
        app.components.scans.reload(True)
        app.navigate("library")
        title = "Необыкновенно длинное название вымышленного произведения " * 3
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(50)
            self.assertEqual(app.librarySize, 0)
            for kind in ("movie", "series", "anime"):
                self.assertFalse(app.saveEntry("", kind, title + kind, 0, 0))
            QTest.qWait(60)
            card = app.libraryCard(0)
            self.open_card_menu(card)
            self.click(self.find("objectName", "card-edit"))
            field = self.find("objectName", "entry-title")
            self.assertEqual(field.property("text"), card["folder"])
            field.setProperty("text", "Edited")
            self.click(self.find("objectName", "entry-save"))
            self.assertEqual(app.components.catalog.cards[card["id"]]["folder"], "Edited")
            for kind in ("movie", "series", "anime"):
                app.navigate(kind)
                QTest.qWait(60)
                self.assertEqual(app.librarySize, 1)
                self.open_card_menu(app.libraryCard(0))
                self.click(self.find("objectName", "card-remove"))
                self.assertEqual(app.librarySize, 1)
                self.click(self.find("text", "Подтвердить удаление"))
                self.assertEqual(app.librarySize, 0)
            app.navigate("library")

    def test_right_click_selection_removes_only_chosen_missing_titles(self):
        app = self.app
        folders, videos = [], []
        for i, kind in enumerate(("movie", "series", "anime", "movie")):
            root = Path(self.first).parents[2] / ("Collection " + str(i))
            title = str(i) + " Путешествие сквозь далёкие галактики" * 2
            video = root / (title + ".mkv") if kind == "movie" else root / title / "S01E01.mkv"
            video.parent.mkdir(parents=True)
            video.touch()
            folders.append(dict(path=str(root), kind=kind))
            videos.append(video)
        self.assertEqual(app.saveLibraryFolders(folders), "")
        app.navigate("library")
        keys = [app.libraryCard(i)["id"] for i in range(4)]
        for video in videos[:3]:
            video.unlink()
        app.rescan()
        QTest.qWait(70)

        def menu(index):
            card = self.find("objectName", "missing-card-" + keys[index])
            point = card.mapToScene(card.boundingRect().center()).toPoint()
            QTest.mouseClick(self.window, Qt.RightButton, Qt.NoModifier, point)
            QTest.qWait(45)
            self.find("objectName", "select-missing")

        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(50)
            menu(0)
            self.click(self.find("objectName", "select-missing"))
            self.click(self.find("objectName", "missing-card-" + keys[1]))
            menu(2)
            self.click(self.find("objectName", "select-missing"))
            self.find("text", "Выбрано: 3")
            menu(1)
            self.click(self.find("text", "Снять выделение"))
            self.find("text", "Выбрано: 2")
            self.click(self.find("objectName", "remove-selected"))
            self.find("text", "Отсутствующих записей: 2")
            self.assertFalse(self.find("objectName", "erase-watch-data").property("checked"))
            self.click(self.find("objectName", "cancel-removal"))
            self.click(self.find("objectName", "cancel-selection"))
            self.assertEqual(app.librarySize, 4)
        menu(0)
        self.click(self.find("objectName", "select-missing"))
        self.click(self.find("objectName", "missing-card-" + keys[2]))
        menu(2)
        self.click(self.find("objectName", "remove-missing"))
        self.click(self.find("objectName", "confirm-removal"))
        self.assertEqual(set(app.components.catalog.cards), {keys[1], keys[3]})
        self.assertTrue(videos[3].exists())
        self.assertEqual(app.page, "library")
        app.navigate("series")
        QTest.qWait(70)
        self.find("preview", True)
        menu(1)
        QTest.keyClick(self.window, Qt.Key_Delete)
        QTest.qWait(50)
        self.click(self.find("objectName", "confirm-removal"))
        self.assertEqual(app.page, "series")
        self.assertEqual(set(app.components.catalog.cards), {keys[3]})

    def test_missing_selection_tracks_restores_and_resets_on_search(self):
        import i18n
        self.addCleanup(i18n.set_language, "ru")
        app = self.app
        app.setLanguage("en")
        app.navigate("library")
        folder = Path(self.first).parents[1]
        for i in (0, 1):
            for path in (folder / f"Sample {i:02}").glob("*.mkv"):
                path.unlink()
        app.rescan()
        QTest.qWait(60)

        def right_click(i):
            card = self.find("title", f"Sample {i:02}")
            point = card.mapToScene(card.boundingRect().center()).toPoint()
            QTest.mouseClick(self.window, Qt.RightButton, Qt.NoModifier, point)
            QTest.qWait(40)

        right_click(2)
        self.find("objectName", "card-details")
        self.assertFalse(any(item.objectName() == "remove-missing" for item in walk(self.window.contentItem())))
        QTest.keyClick(self.window, Qt.Key_Escape)
        QTest.qWait(50)
        self.find("reuseItems", True).positionViewAtEnd()
        QTest.qWait(50)
        right_click(0)
        self.click(self.find("text", "Select"))
        self.click(self.find("title", "Sample 01"))
        self.find("text", "Selected: 2")
        Path(self.first).touch()
        app.rescan()
        QTest.qWait(50)
        self.assertEqual(app.libraryCard(0)["folder"], "Sample 00")
        self.find("text", "Selected: 1")
        app.setSearch("Sample 01")
        QTest.qWait(60)
        self.assertFalse(any(item.objectName() == "remove-selected" for item in walk(self.window.contentItem())))
        right_click(1)
        self.click(self.find("text", "Remove from library"))
        self.click(self.find("objectName", "confirm-removal"))
        self.assertEqual(app.librarySize, 0)
        self.assertEqual(app.counts["all"], 17)
        self.assertTrue(Path(self.first).is_file())

    def test_bulk_removal_resets_progress_only_for_missing_movies(self):
        app = self.app
        folder = Path(self.first).parents[2] / "Films"
        folder.mkdir()
        videos = [folder / f"Пример {i}.mkv" for i in range(3)]
        for path in videos:
            path.touch()
        self.assertEqual(app.saveLibraryFolders([dict(path=str(folder), kind="movie")]), "")
        app.navigate("storage")
        keys = [row["key"] for row in app.storage["rows"]]
        for key in keys:
            app.markProgress(key, "", -1, True)
            path = app.components.catalog.shows[key]["show_dir"]
            with app.journal.db() as db:
                db.execute("""INSERT INTO sessions(path, series, title, label, started, seconds, day, finished)
                              VALUES (?, ?, 'Example', 'Movie', 1714923000, 100, '2024-05-05', 1)""", (path, key))
        for key in keys[:2]:
            app.confirmDeletion(app.prepareDeletion(key)["token"])
        app.navigate("library")
        QTest.qWait(60)
        self.click(self.find("objectName", "clear-missing"))
        self.find("text", "Отсутствующих записей: 2")
        self.click(self.find("objectName", "erase-watch-data"))
        self.click(self.find("objectName", "confirm-removal"))
        self.assertEqual(list(app.components.catalog.cards), keys[2:])
        self.assertEqual([r["series"] for r in app.history["rows"]], keys[2:])
        self.assertEqual(sum(p.exists() for p in videos), 1)
        for path in videos:
            path.touch()
        app.components.scans.reload(True)
        self.assertEqual([app.components.catalog.cards[key]["watchedCount"] for key in keys], [0, 0, 1])
        app.saveLibraryFolders([])
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(60)
            self.find("text", "Библиотека пуста")
            self.assertFalse(any(item.objectName() == "clear-missing" for item in walk(self.window.contentItem())))

    def test_storage_invalidates_changed_and_active_files(self):
        app = self.app
        key = app.latestCard["id"]
        app.navigate("storage")
        self.assertEqual(app.prepareDeletion(key), {})
        self.raw.update(default_state())
        token = app.prepareDeletion(key)["token"]
        Path(self.second).write_bytes(b"changed")
        app.confirmDeletion(token)
        self.assertTrue(Path(self.first).exists())
        self.assertTrue(Path(self.second).exists())
        token = app.prepareDeletion(key)["token"]
        app.navigate("library")
        app.navigate("storage")
        app.confirmDeletion(token)
        self.assertTrue(Path(self.first).exists())

    def test_release_calendar_follow_and_locale(self):
        from journal import Journal
        import i18n
        self.addCleanup(i18n.set_language, "ru")
        app = self.app
        key = app.latestCard["id"]
        raw = app.components.catalog.shows[key]
        title = "Длинное название для проверки календаря " * 5
        app.tmdb.cache.data["shows"][app.tmdb.cache_key(raw)] = dict(title=title, tmdb_id=72)
        app.components.views.rebuild()
        requests = []
        app.tmdb.upcoming = lambda number, day: requests.append(number) or [
            dict(day=day.isoformat(), label="S04E01"), dict(day=day.isoformat(), label="S04E02")]
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            app.navigate("calendar")
            QTest.qWait(60)
            self.find("text", "Вы пока не следите за сериалами")
            app.openShow(key)
            QTest.qWait(60)
            self.click(self.find("objectName", "follow-releases"))
            self.assertIn(key, Journal(app.settings["control_dir"]).options["following"])
            app.navigate("calendar")
            self.wait_for(lambda: not app.releases.busy)
            QTest.qWait(60)
            self.assertEqual(len(app.releases.rows), 1)
            self.find("text", title)
            self.find("text", "S04E01")
            self.assertFalse(any(i.property("text") == "S04E02" for i in walk(self.window.contentItem())))
            self.click(self.find("objectName", "release-toggle-0"))
            self.find("text", "S04E02")
            self.click(self.find("objectName", "release-summary-0"))
            self.assertFalse(any(i.property("text") == "S04E02" for i in walk(self.window.contentItem())))
            self.click(self.find("hint", "Перестать следить"))
            self.assertFalse(app.following)
        self.assertEqual(requests, [72])
        app.setLanguage("en")
        QTest.qWait(60)
        self.find("text", "Release calendar")
        self.find("text", "No shows followed yet")

    def test_calendar_refreshes_old_numbering_and_keeps_new_labels_offline(self):
        from datetime import date, timedelta
        from unittest.mock import patch

        app = self.app
        app.settings["library_roots"] = []
        app.components.scans.reload(True)
        self.assertFalse(app.saveEntry("", "anime", "Длинное название " * 7, 0, 0, "tv:72"))
        app.navigate("anime")
        key = app.libraryCard(0)["id"]
        app.followReleases(key, True)
        today = date.today()
        old = dict(day=today.isoformat(), label="S04E01")
        app.components.preferences.save("air_dates", {"72": dict(episodes=[old], updated=time.time(), label_version=2)})
        episodes = [dict(season_number=1, episode_number=i + 1, id=100 + i,
                         air_date=(today + timedelta(days=7 * (i - 10) - (365 if i < 10 else 0))).isoformat())
                    for i in range(12)]
        show = dict(id=72, original_language="ja", genres=[dict(id=16)], number_of_seasons=1)
        app.tmdb._token = lambda: "test"
        with patch.object(app.tmdb.lookup, "request", side_effect=[show, dict(episodes=episodes), {"results": []}]):
            app.navigate("calendar")
            self.wait_for(lambda: not app.releases.busy)
        self.assertEqual(app.releases.rows[0]["label"], "S02E01")
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(60)
            self.find("text", "S02E01")
            self.click(self.find("objectName", "release-toggle-0"))
            self.find("text", "S02E02")
            self.click(self.find("objectName", "release-summary-0"))
        app.setFeature("online", False)
        self.assertEqual(app.releases.rows[0]["episodes"][1]["label"], "S02E02")

    def test_calendar_sorts_followed_shows_and_keeps_dates_offline(self):
        from datetime import date, timedelta
        from tmdb import ProviderError

        app = self.app
        keys = [v["id"] for v in app.components.catalog.all_cards[:3]]
        for number, key in enumerate(keys, 1):
            self.assertFalse(app.fixMatch(key, f"tv:{number}"))
            app.followReleases(key, True)
        today = date.today()
        app.tmdb.upcoming = lambda number, day: [] if number == 1 else [
            dict(day=(day + timedelta(days=4 - number)).isoformat(), label="S01E02")]
        app.navigate("calendar")
        self.wait_for(lambda: not app.releases.busy)
        rows = app.releases.rows
        self.assertEqual([row["key"] for row in rows], keys[::-1])
        self.assertFalse(rows[-1]["day"])

        def unavailable(number, day):
            raise ProviderError("offline")

        app.tmdb.upcoming = unavailable
        app.releases.refresh(True)
        self.wait_for(lambda: not app.releases.busy)
        self.assertEqual(app.releases.rows[0]["note"], "TMDB недоступен")
        app.setFeature("online", False)
        self.assertEqual(app.releases.rows[0]["day"], (today + timedelta(days=1)).isoformat())
        app.followReleases(keys[2], False)
        self.assertEqual(len(app.releases.rows), 2)

    def test_correct_scanned_match_and_hide_spoilers(self):
        app = self.app
        key = app.latestCard["id"]
        app.openShow(key)
        QTest.qWait(50)
        self.click(self.find("objectName", "show-more"))
        self.click(self.find("objectName", "fix-match"))
        self.assertFalse(self.find("objectName", "entry-save").isEnabled())
        QTest.keyClick(self.window, Qt.Key_Escape)
        self.click(self.find("objectName", "score-7"))
        self.assertEqual(app.selectedOverview["personalRating"], 7)
        self.click(self.find("objectName", "clear-rating"))
        self.assertEqual(app.selectedOverview["personalRating"], 0)
        self.assertTrue(app.fixMatch(key, "movie:42"))
        self.assertTrue(app.fixMatch(key, "tv:0"))
        self.assertFalse(app.fixMatch(key, "tv:42"))
        app.components.scans.reload(True)
        self.assertEqual(app.selectedOverview["tmdbRef"], "tv:42")
        self.assertEqual(app.tmdb.series_id(app.components.catalog.shows[key]), 42)
        self.assertEqual(app.selectedEpisode(0, 0)["percentInt"], 7)
        app.tmdb.episode_title = lambda *a: "Секрет"
        app.tmdb.episode_rating = lambda *a: {"rating": 8.5, "votes": 15}
        app.components.views.rebuild()
        app.setFeature("spoilers", True)
        QTest.qWait(60)
        self.assertFalse(app.playerPanel["current"]["hasRating"])
        self.assertNotIn("Секрет", app.components.titles.desired()[1])
        self.assertNotIn("Секрет", app.playerPanel["nextLabel"])
        with app.journal.db() as db:
            db.execute("""INSERT INTO sessions(path,series,title,label,started,seconds,day,finished)
                          VALUES(?,?,?,?,?,?,?,0)""", (self.first, key, "Sample", "S01E01", time.time(),
                                                       16, "2035-01-03"))
        self.assertNotIn("Секрет", app.history["rows"][0]["label"])
        self.assertFalse(app.selectedEpisode(0, 0)["filename"])
        self.assertTrue(all(ep["concealed"] for ep in app.playbackEpisodes()))
        self.window.resize(1400, 900)
        QTest.qWait(100)
        self.click(self.find("objectName", "reveal-episode"))
        self.assertEqual(app.selectedEpisode(0, 0)["episodeTitle"], "Секрет")
        self.assertIn("Секрет", app.components.titles.desired()[1])
        self.assertTrue(app.selectedEpisode(1, 0)["concealed"])
        app.markProgress(key, self.second, -1, True)
        self.assertTrue(app.selectedEpisode(1, 0)["finished"])
        self.assertEqual(app.selectedEpisode(1, 0)["episodeTitle"], "Секрет")
        self.assertFalse(app.fixMatch(key, ""))
        self.assertFalse(app.selectedOverview["tmdbRef"])

    def test_seek_arrows_after_player_controls_without_resuming(self):
        def arrows(enabled=True):
            self.commands.clear()
            QTest.keyClick(self.window, Qt.Key_Left)
            QTest.keyClick(self.window, Qt.Key_Right)
            expected = [("keypress", {"key": key}) for key in ("LEFT", "RIGHT")] if enabled else []
            self.assertEqual(self.commands, expected)

        self.app.navigate("player")
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            self.raw.update(embedded=True, paused=True, pictureSupported=True)
            self.app.components.now_playing.sync()
            QTest.qWait(60)
            self.click(self.find("objectName", "video-picture"))
            self.click(self.find("objectName", "shader-soft"))
            self.click(self.find("objectName", "close-playback-tools"))
            self.assertFalse(self.window.property("tool"))
            arrows()
            for step in (0.1, 1):
                self.click(self.find("stepSize", step))
                arrows()
            self.click(self.find("objectName", "video-speed"))
            self.click(self.find("objectName", "custom-speed"))
            arrows(False)
            QTest.keyClick(self.window, Qt.Key_Escape)
            arrows()
            self.click(self.find("objectName", "quick-episodes"))
            QTest.keyClick(self.window, Qt.Key_Escape)
            arrows()
            self.click(self.find("objectName", "video-fullscreen"))
            self.click(self.find("objectName", "video-picture"))
            self.click(self.find("objectName", "shader-sharp"))
            QTest.keyClick(self.window, Qt.Key_Escape)
            arrows()
            self.click(self.find("objectName", "video-tracks"))
            arrows(False)
            QTest.keyClick(self.window, Qt.Key_Escape)
            arrows()
            QTest.keyClick(self.window, Qt.Key_Escape)
            self.raw.update(paused=False)
            self.app.components.now_playing.sync()
            self.click(self.find("objectName", "video-pip"))
            arrows()
            self.click(self.find("objectName", "video-pip"))
            arrows()
        self.messages[:] = [msg for msg in self.messages if msg != "This plugin does not support propagateSizeHints()"]
        self.raw.update(embedded=False)
        self.app.components.now_playing.sync()
        arrows()
        search = next(i for i in walk(self.window.contentItem()) if i.property("placeholderText") in
                      ("Поиск", "Поиск по библиотеке"))
        self.click(search)
        arrows(False)
        self.app.navigate("library")
        arrows(False)

    def test_shader_panel_and_button_use_the_same_translated_name(self):
        import i18n
        self.addCleanup(i18n.set_language, "ru")
        self.raw.update(embedded=True, pictureSupported=True)
        self.app.navigate("player")
        QTest.qWait(60)
        button = self.find("objectName", "video-picture")
        self.click(button)
        for language, label in (("ru", "Шейдеры"), ("en", "Shaders")):
            self.app.setLanguage(language)
            self.assertEqual(button.property("hint"), label)
            self.find("text", label)

    def test_picture_controls_follow_video_size_and_player_state(self):
        self.app.navigate("player")
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            self.raw.update(default_state())
            self.app.components.now_playing.sync()
            QTest.qWait(45)
            self.assertFalse(any(i.objectName() == "video-picture" for i in walk(self.window.contentItem())))
            self.raw.update(running=True, connected=True, embedded=True, idle=False, duration=7200,
                            path="https://example.invalid/test.mkv", media_title="Очень длинное название " * 12,
                            pictureSupported=True)
            self.app.components.now_playing.sync()
            QTest.qWait(60)
            self.click(self.find("objectName", "video-picture"))
            self.assertTrue(self.find("objectName", "shader-off").property("checked"))
            self.assertIn("1,3", self.find("objectName", "artcnn-status").property("text"))
            deband = self.find("objectName", "picture-deband")
            self.click(deband)
            self.assertEqual(self.commands[-1], ("deband", {}))
            self.raw.update(deband=True)
            self.app.components.now_playing.sync()
            for name in ("soft", "sharp", "artcnn", "off"):
                item = self.find("objectName", "shader-" + name)
                self.click(item)
                self.assertEqual(self.commands[-1], ("shader", {"name": name}))
                self.raw.update(shader=name)
                self.app.components.now_playing.sync()
                self.assertTrue(item.property("checked"))
                self.assertTrue(deband.property("checked"))
            QTest.keyClick(self.window, Qt.Key_Escape)
            self.click(self.find("objectName", "video-fullscreen"))
            self.raw.update(artcnnScale=True)
            self.app.components.now_playing.sync()
            self.click(self.find("objectName", "video-picture"))
            self.assertIn("подходит", self.find("objectName", "artcnn-status").property("text"))
            QTest.keyClick(self.window, Qt.Key_Escape)
            QTest.keyClick(self.window, Qt.Key_Escape)

    def test_side_buttons_follow_tabs_titles_and_search_history(self):
        app = self.app
        initial = app.page
        key = app.latestCard["id"]

        def side(button, page):
            QTest.mouseClick(self.window, button, Qt.NoModifier, QPoint(240, 260))
            QTest.qWait(35)
            self.assertEqual(app.page, page)

        side(Qt.BackButton, initial)
        side(Qt.ForwardButton, initial)
        app.navigate("series")
        app.setSearch("Sam")
        app.setSearch("Sample 00")
        app.openShow(key)
        app.navigate("settings")
        app.navigate("settings")
        side(Qt.BackButton, "show")
        self.assertEqual(app.selectedOverview["id"], key)
        self.assertEqual(app.navSection, "library")
        side(Qt.BackButton, "library")
        self.assertEqual(app.search, "Sample 00")
        side(Qt.BackButton, "series")
        self.assertEqual(app.search, "")
        side(Qt.ForwardButton, "library")
        side(Qt.ForwardButton, "show")
        self.click(self.find("glyph", "arrow_back"))
        self.assertEqual(app.page, "library")
        side(Qt.ForwardButton, "show")
        side(Qt.ForwardButton, "settings")
        side(Qt.BackButton, "show")
        self.click(self.find("text", "Фильмы"))
        side(Qt.ForwardButton, "movie")
        side(Qt.BackButton, "show")
        side(Qt.ForwardButton, "movie")
        del app.components.catalog.cards[key]
        side(Qt.BackButton, "library")
        side(Qt.ForwardButton, "movie")
        self.assertFalse(self.commands)

    def test_side_buttons_move_video_between_player_and_pip(self):
        self.raw.update(embedded=True)
        self.app.navigate("series")
        self.app.openShow(self.app.latestCard["id"])
        self.app.navigate("player")
        QTest.qWait(50)
        pip = self.window.property("floatingPlayer")
        video = self.window.property("videoTarget")
        point = video.mapToScene(video.boundingRect().center()).toPoint()
        QTest.mouseClick(self.window, Qt.BackButton, Qt.NoModifier, point)
        QTest.qWait(50)
        self.assertEqual(self.app.page, "show")
        self.assertTrue(pip.isVisible())
        QTest.mouseClick(pip, Qt.ForwardButton, Qt.NoModifier, QPoint(100, 100))
        QTest.qWait(50)
        self.assertEqual(self.app.page, "player")
        self.assertFalse(pip.isVisible())
        self.app.components.session.busy = True
        self.app.busyChanged.emit()
        QTest.mouseClick(self.window, Qt.BackButton, Qt.NoModifier, point)
        self.assertEqual(self.app.page, "player")
        self.assertFalse(self.commands)

    def test_queued_video_sync_cannot_reopen_windows_after_close(self):
        from unittest.mock import patch

        from PySide6.QtCore import QMetaObject

        from video_host import VideoHost

        with patch("ctypes.windll", create=True):
            video = VideoHost(self.window)
        self.raw.update(embedded=True)
        self.app.navigate("player")
        self.wait_for(lambda: video.surface.isVisible() and video.surface.parent() == video.sheet)
        self.window.setCinema(True)
        self.wait_for(lambda: video.surface.parent() == self.window)
        self.window.setCinema(False)
        # A final rendered frame can queue sync just before the user closes the window.
        QMetaObject.invokeMethod(video, "sync", Qt.QueuedConnection)
        self.assertTrue(self.window.close())
        self.qt.sendPostedEvents(video, QEvent.MetaCall)
        self.assertFalse(any(w.isVisible() for w in (self.window, video.viewport, video.sheet, video.surface)))
        self.messages[:] = [msg for msg in self.messages if msg not in (
            "This plugin does not support setParent!", "This plugin does not support setting window masks")]

    def test_hidden_pip_does_not_veto_main_window_shutdown(self):
        self.raw.update(embedded=True)
        self.app.navigate("player")
        self.app.navigate("movie")
        QTest.qWait(50)
        pip = self.window.property("floatingPlayer")
        self.assertTrue(pip.isVisible())
        self.app.navigate("player")
        QTest.qWait(50)
        self.assertFalse(pip.isVisible())
        self.assertTrue(self.window.close())
        # Qt visits the previously shown PiP window again during application quit.
        self.assertTrue(pip.close())
        self.assertFalse(self.app.playerBusy)

    def test_search_keeps_focus_when_playback_floats_and_arrows_return_with_player(self):
        self.raw.update(embedded=True)
        self.app.navigate("player")
        QTest.qWait(60)
        search = next(i for i in walk(self.window.contentItem()) if i.property("placeholderText") in
                      ("Поиск", "Поиск по библиотеке"))
        self.click(search)
        for key in (Qt.Key_S, Qt.Key_A, Qt.Key_M):
            QTest.keyClick(self.qt.focusWindow(), key)
            QTest.qWait(40)
            self.assertTrue(search.hasActiveFocus())
        self.assertEqual(self.app.search.lower(), "sam")
        self.assertTrue(self.window.property("floatingPlayer").isVisible())
        QTest.keyClick(self.window, Qt.Key_Left)
        self.assertFalse(self.commands)
        self.app.navigate("player")
        QTest.qWait(60)
        self.assertFalse(search.hasActiveFocus())
        for key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            QTest.keyClick(self.qt.focusWindow(), key)
        self.assertEqual(self.commands, [("keypress", {"key": "LEFT"}), ("keypress", {"key": "RIGHT"}),
                                         ("volume_by", {"delta": 5}), ("volume_by", {"delta": -5})])

    def test_close_floating_player_stops_playback_without_leaving_tab(self):
        pip = self.window.property("floatingPlayer")
        stops = []

        def stop():
            stops.append(self.app.page)
            self.raw.update(default_state())

        self.app.player_manager.quit = stop
        for page, size in (("anime", (340, 220)), ("movie", (480, 315))):
            self.raw.update(embedded=True, running=True, connected=True, idle=False, path=self.first, duration=7200)
            self.app.navigate("player")
            self.app.components.now_playing.sync()
            QTest.qWait(60)
            self.assertFalse(any(i.objectName() == "close-floating-player" for i in walk(self.window.contentItem())))
            self.click(self.find("section", page))
            pip.resize(*size)
            QTest.qWait(60)
            close = next(i for i in walk(pip.contentItem()) if i.objectName() == "close-floating-player")
            self.assertIs(self.window.property("videoOverlay"), close)
            target = self.window.property("videoTarget")
            video = target.mapRectToScene(target.boundingRect())
            bounds = close.mapRectToScene(close.boundingRect())
            self.assertTrue(video.contains(bounds))
            self.assertLess(bounds.top() - video.top(), bounds.height())
            self.assertLess(video.right() - bounds.right(), bounds.width())
            QTest.mouseClick(pip, Qt.LeftButton, Qt.NoModifier, bounds.center().toPoint())
            self.wait_for(lambda: not self.app.playerBusy and not pip.isVisible())
            self.assertTrue(self.window.isVisible())
            self.assertEqual(self.app.page, page)
            self.assertIsNone(self.window.property("videoTarget"))
        self.assertEqual(stops, ["anime", "movie"])

    def test_browsing_moves_playback_to_pip_and_back(self):
        pip = self.window.property("floatingPlayer")
        self.assertFalse(pip.isVisible())  # External playback stays in its own window.
        self.raw.update(embedded=True, intro_skip_active=True, intro_skip_kind="opening")
        self.app.navigate("player")
        QTest.qWait(60)
        button = self.find("objectName", "video-pip")

        def click_pip(item):
            self.assertIs(item.window(), pip)
            self.assertTrue(item.isVisible() and item.isEnabled())
            point = item.mapToScene(item.boundingRect().center()).toPoint()
            self.assertTrue(pip.contentItem().boundingRect().contains(point))
            QTest.mouseClick(pip, Qt.LeftButton, Qt.NoModifier, point)
            QTest.qWait(40)

        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(50)
            for page in ("continue", "movie", "series", "anime", "library"):
                self.click(self.find("section", page))
                self.assertEqual(self.app.page, page)
                self.assertTrue(pip.isVisible())
                self.assertTrue(pip.flags() & Qt.WindowStaysOnTopHint)
                self.assertEqual((self.window.width(), self.window.height()), (width, height))
                self.assertIs(self.window.property("videoTarget").window(), pip)
                self.assertIs(self.window.property("videoSkip").window(), pip)
            click_pip(next(item for item in walk(pip.contentItem()) if item.property("glyph") == "pause"))
            self.assertEqual(self.commands.pop(), ("play_pause", {}))
            click_pip(button)
            self.assertEqual(self.app.page, "player")
            self.assertFalse(pip.isVisible())
            self.assertIs(self.window.property("videoTarget").window(), self.window)
            self.assertIs(self.find("objectName", "video-pip"), button)
        self.assertFalse(self.commands)
        self.app.setSearch("Sample")
        QTest.qWait(50)
        self.assertTrue(pip.isVisible())
        self.app.player_manager.quit = lambda: self.raw.update(default_state())
        pip.close()
        self.wait_for(lambda: not self.app.playerBusy and not pip.isVisible())
        self.assertTrue(self.window.isVisible())
        self.assertEqual(self.app.page, "library")
        self.assertIsNone(self.window.property("videoTarget"))

    def test_boost_badge_only_during_active_hold(self):
        self.raw.update(embedded=True, speed=1.25, intro_skip_active=True, intro_skip_kind="opening")
        self.app.navigate("player")
        QTest.qWait(60)
        for mode, speed, rate in (("normal", 1.25, 2), ("fullscreen", 2, 3), ("mini", 1, 2)):
            self.raw.update(speed=speed)
            self.app.components.now_playing.sync()
            if mode != "normal":
                self.click(self.find("objectName", "video-" + ("pip" if mode == "mini" else mode)))
            target = self.window.property("videoTarget")
            point = target.mapToScene(target.boundingRect().center()).toPoint()
            QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, point)
            self.assertIsNone(self.window.property("videoBoost"))
            QTest.qWait(450)
            self.raw.update(speed=rate)
            self.app.components.now_playing.sync()
            badge = self.window.property("videoBoost")
            self.assertIsNotNone(badge)
            self.assertTrue(any(item.property("text") == f"{rate}×" for item in walk(badge)))
            self.assertTrue(target.mapRectToScene(target.boundingRect()).contains(
                badge.mapRectToScene(badge.boundingRect())))
            self.assertIsNotNone(self.window.property("videoSkip"))
            QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, point)
            self.assertIsNone(self.window.property("videoBoost"))
            if mode != "normal":
                QTest.keyClick(self.window, Qt.Key_Escape)
                QTest.qWait(50)
        self.messages[:] = [msg for msg in self.messages if msg != "This plugin does not support propagateSizeHints()"]
        QTest.keyPress(self.window, Qt.Key_Space)
        QTest.qWait(450)
        self.assertIsNotNone(self.window.property("videoBoost"))
        self.app.navigate("library")
        QTest.keyRelease(self.window, Qt.Key_Space)
        self.assertEqual(self.app.boostRate, 0)
        self.assertEqual([cmd for cmd, _ in self.commands], ["boost", "end_boost"] * 4)

    def test_hold_speed_mini_and_episode_switch(self):
        self.raw.update(embedded=True, speed=1.25)
        self.app.components.now_playing.sync()
        self.app.navigate("player")
        QTest.qWait(80)
        for width, height in ((1020, 700), (1400, 900)):
            self.window.resize(width, height)
            QTest.qWait(60)
            slot = self.find("objectName", "videoSlot")
            self.assertGreater(slot.width(), 580 if width == 1020 else 700)
            pip = self.find("objectName", "video-pip")
            self.assertLess(pip.mapToScene(pip.boundingRect().center()).y(), height)
            self.click(pip)
            self.assertTrue(self.window.property("mini"))
            self.assertLess(self.window.width(), 600)
            self.assertTrue(self.window.flags() & Qt.WindowStaysOnTopHint)
            self.click(self.find("objectName", "video-pip"))
            self.assertEqual((self.window.width(), self.window.height()), (width, height))
        # Qt offscreen cannot propagate the PiP minimum-size hints to an OS window.
        self.messages[:] = [msg for msg in self.messages if msg != "This plugin does not support propagateSizeHints()"]
        QTest.keyClick(self.window, Qt.Key_Space)
        QTest.keyPress(self.window, Qt.Key_Space)
        QTest.qWait(450)
        QTest.keyRelease(self.window, Qt.Key_Space)
        point = slot.mapToScene(slot.boundingRect().center()).toPoint()
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(450)
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(450)
        self.assertEqual([cmd for cmd, _ in self.commands],
                         ["play_pause", "boost", "end_boost", "boost", "end_boost"])
        self.click(self.find("objectName", "video-speed"))
        field = self.find("objectName", "custom-speed")
        self.assertEqual(field.property("text"), "1.25")
        field.setProperty("text", "3.2")
        self.assertFalse(self.find("objectName", "apply-speed").isEnabled())
        field.setProperty("text", "1,325")
        self.click(self.find("objectName", "apply-speed"))
        self.assertEqual(self.commands[-1], ("speed", {"value": 1.325}))
        self.click(self.find("objectName", "video-fullscreen"))
        self.click(self.find("objectName", "quick-episodes"))
        played = []
        self.app.components.playback.start_play = lambda *args: played.append(args)
        self.click(self.find("objectName", "quick-episode-1"))
        self.assertEqual(played[0][0], self.second)
        self.assertTrue(self.window.property("cinema"))
        # During loadfile, mpv can temporarily report idle before the next snapshot.
        self.app.components.session.busy = True
        self.app.busyChanged.emit()
        self.raw.update(idle=True)
        self.app.components.now_playing.sync()
        self.raw.update(idle=False, path=self.second)
        self.app._on_play_finished(True, "")
        self.assertTrue(self.window.property("cinema"))

    def test_fullscreen_idle_hides_cursor_with_controls_and_motion_restores_both(self):
        from unittest.mock import patch

        from video_host import VideoHost

        with patch("ctypes.windll", create=True):
            video = VideoHost(self.window)
        self.raw.update(embedded=True)
        self.app.navigate("player")
        self.wait_for(lambda: video.surface.isVisible())
        self.window.setCinema(True)
        self.wait_for(lambda: video.surface.parent() == self.window)
        point = video.surface.geometry().center()
        QTest.mouseMove(self.window, point)
        self.assertEqual(self.window.cursor().shape(), Qt.PointingHandCursor)
        self.assertTrue(video._hide.isActive())
        video._hide.start(30)
        self.wait_for(lambda: not self.window.property("controlsShown"))
        self.assertEqual(self.window.cursor().shape(), Qt.BlankCursor)
        QTest.mouseMove(self.window, point + QPoint(1, 0))
        self.assertTrue(self.window.property("controlsShown"))
        self.assertEqual(self.window.cursor().shape(), Qt.PointingHandCursor)
        self.messages[:] = [msg for msg in self.messages if msg not in (
            "This plugin does not support setParent!", "This plugin does not support setting window masks")]

    def test_embedded_fullscreen_and_return(self):
        self.raw["embedded"] = True
        self.app.components.now_playing.sync()
        self.app.navigate("player")
        QTest.qWait(70)
        slot = self.find("objectName", "videoSlot")
        self.assertGreater(slot.width(), 350)
        self.click(self.find("objectName", "video-fullscreen"))
        self.assertTrue(self.window.property("cinema"))
        self.find("glyph", "fullscreen_exit")
        QTest.keyClick(self.window, Qt.Key_Escape)
        QTest.qWait(60)
        self.assertFalse(self.window.property("cinema"))
        self.assertEqual(self.app.page, "player")
        self.assertEqual(self.commands, [])
        self.click(self.find("objectName", "video-fullscreen"))
        self.raw.update(default_state())
        self.app.components.now_playing.sync()
        self.assertFalse(self.window.property("cinema"))

    def test_fullscreen_track_picker_and_compact_bar(self):
        self.raw.update(embedded=True, sub_visibility=False, tracks=[
            dict(type="audio", id=1, lang="eng", selected=True),
            dict(type="audio", id=2, lang="rus", selected=False),
            dict(type="sub", id=3, lang="eng", selected=True),
        ])
        self.app.components.now_playing.sync()
        self.app.navigate("player")
        QTest.qWait(70)
        self.click(self.find("objectName", "video-fullscreen"))
        self.assertLess(self.find("objectName", "cinemaBar").height(), 55)
        self.click(self.find("objectName", "video-tracks"))
        self.assertTrue(self.find("objectName", "sub-no").property("selected"))
        self.click(self.find("objectName", "audio-2"))
        self.click(self.find("objectName", "sub-3"))
        self.click(self.find("objectName", "sub-no"))
        self.assertEqual(self.commands, [("audio", {"id": 2}), ("subtitle", {"id": 3}),
                                         ("subtitle", {"id": "no"})])
        QTest.keyClick(self.window, Qt.Key_Escape)
        self.assertFalse(self.window.property("tracksOpen"))
        self.assertTrue(self.window.property("cinema"))
        QTest.keyClick(self.window, Qt.Key_Escape)
        self.assertFalse(self.window.property("cinema"))

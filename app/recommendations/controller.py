"""Qt recommendation controller. Background jobs publish results through signals."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import Property, QObject, Signal, Slot

from chatgpt import PRESETS, STORAGE_ERRORS, Failure, Plan, ProtectedFile
from i18n import tr

from .backlog import BacklogController
from .cards import enrich, genre_names, parse_cards
from .profile import INSTRUCTIONS, request_data, request_history


class Recommendations(QObject):
    changed = Signal()
    resultsChanged = Signal()
    welcome = Signal()
    completed = Signal(object)
    previewReady = Signal(str)
    pickUpdated = Signal(str)
    _detailsReady = Signal(object)

    backlogChanged = Signal()

    @Property("QVariantList", notify=backlogChanged)
    def backlog(self):
        return self.backlog_store.backlog

    @Property(str, notify=backlogChanged)
    def backlogSort(self):
        return self.backlog_store.backlog_sort

    @Slot(str)
    def sortBacklog(self, order):
        return self.backlog_store.sort_backlog(order)

    @Slot(str, int)
    def setPriority(self, key, level):
        return self.backlog_store.set_priority(key, level)

    @Property("QStringList", notify=backlogChanged)
    def backlogKeys(self):
        return self.backlog_store.backlog_keys

    @Property("QVariantMap", notify=backlogChanged)
    def libraryReasons(self):
        return self.backlog_store.library_reasons

    def _cards_for(self, request):
        if request == -1:
            return self.cards
        picks = self.status["requestPicks"]
        return picks[request] if 0 <= request < len(picks) else []

    @Slot(str, bool)
    @Slot(str, bool, int)
    def setSaved(self, key, save, request=-1):
        card = next((item for item in self._cards_for(request) if item["key"] == key), None)
        self.backlog_store.set_saved(key, save, card)

    @Slot(str, str, "QVariantMap", result=str)
    def addManual(self, kind, title, hit):
        return self.backlog_store.add_manual(kind, title, hit)

    def __init__(self, *, parent, directory, preferences, catalog, lifetime, events, journal, logger, tmdb):
        super().__init__(parent)
        self.catalog = catalog
        self.preferences = preferences
        self.lifetime = lifetime
        self.journal = journal
        self.logger = logger
        self.tmdb = tmdb
        self.backlog_store = BacklogController(
            catalog=catalog,
            preferences=preferences,
            events=events,
            changed=self.backlogChanged,
            directory=directory,
            journal=journal,
        )
        self.plan = Plan(directory)
        self.profile = ProtectedFile(directory, "taste")
        self.cancel = threading.Event()
        self.status = dict(
            busy="",
            error="",
            http=0,
            signed=False,
            email="",
            notes="",
            votes={},
            count=0,
            requests=[],
            requestPicks=[],
            feedback=[],
            accounts=[],
            includeHistory=False,
        )
        self.cards = []
        self._turns = []
        self._conversation_id = 0
        self.client = ""
        self.models = {}
        self.status.update(modelNames=[], modelIndex=-1, modelReady=False)
        self.completed.connect(self._finish)
        self._images = ThreadPoolExecutor(max_workers=3, thread_name_prefix="pick-metadata")
        self._pending = set()
        self._details = {}
        self._detailsReady.connect(self._show_details)

    def shutdown(self):
        self.stopLogin()
        self._images.shutdown(wait=False, cancel_futures=True)

    @Slot(str, int, result="QVariantMap")
    def pickDetails(self, key, request):
        """Load metadata for visible cards only, including older Backlog and request records."""
        tmdb = self.tmdb
        if self.lifetime.closing or not key:
            return {}
        if request == -2:
            source = self.backlog_store.lookup(key)
        else:
            source = next((c for c in self._cards_for(request) if c["key"] == key), None)
        if not source:
            return {}
        epoch = tmdb.cache_epoch
        online = self.preferences.features["online"]
        identity = (
            key,
            source.get("tmdbRef", ""),
            epoch,
            online,
            source.get("poster", ""),
            tuple(source.get("genres", ())),
        )
        until, result = self._details.get(identity, (0, {}))
        if identity in self._pending or time.monotonic() < until:
            return result
        self._pending.add(identity)
        card = source.copy()

        def work():
            result = {}
            try:
                if epoch != tmdb.cache_epoch or self.lifetime.closing:
                    return
                needs_genres = not card.get("genres") or card.get("genreLocale", tmdb.locale) != tmdb.locale
                if needs_genres and card.get("tmdbRef"):
                    cached = tmdb.cached({"tmdb_ref": card["tmdbRef"]}) or {}
                    if cached.get("genres"):
                        card["genres"] = genre_names(cached["genres"])
                        needs_genres = False
                reason = enrich(card, tmdb) if online and (not card.get("poster") or needs_genres) else ""
                result = {k: card[k] for k in ("rating", "url", "tmdbRef", "genres") if card.get(k)}
                result["needsToken"] = reason == "token"
                result["posterUrl"] = tmdb.pick_poster(
                    card.get("poster", ""), card.get("tmdbRef", ""), epoch, online
                )
            except OSError:
                pass
            finally:
                try:
                    self._detailsReady.emit((identity, result))
                except RuntimeError:
                    pass

        self._images.submit(work)
        return result

    @Slot(object)
    def _show_details(self, payload):
        identity, result = payload
        self._pending.discard(identity)
        if self.lifetime.closing or identity[2] != self.tmdb.cache_epoch:
            return
        lifetime = 3600 if result.get("posterUrl") else 60
        if len(self._details) >= 256:
            self._details.pop(next(iter(self._details)))
        self._details[identity] = time.monotonic() + lifetime, result
        self.pickUpdated.emit(identity[0])

    @Property("QVariantMap", notify=changed)
    def state(self):
        return self.status

    @Property("QVariantList", notify=resultsChanged)
    def results(self):
        return self.cards

    @Property(str, notify=resultsChanged)
    def lastPrompt(self):
        return self._turns[-1][0] if self._turns else ""

    def _set_turns(self, turns):
        self._conversation_id += 1
        self._turns = turns
        self.cards = turns[-1][1] if turns else []
        self.resultsChanged.emit()

    @Slot()
    def newConversation(self):
        if self.status["error"] == "repeated":
            self.status.update(error="")
            self.changed.emit()
        self._set_turns([])

    @Slot(int)
    def continueRequest(self, index):
        if self.status["busy"] or not 0 <= index < len(self.status["requests"]):
            return
        cards = self.status["requestPicks"][index]
        if cards:
            self._set_turns([(self.status["requests"][index], cards)])

    @Slot()
    def load(self):
        try:
            account = self.plan.store.read()
            profile = self.profile.read()
            client = account.get("client_id", "") if account.get("tokens") else ""
            if self.client != client:
                self.models = {}
                self.client = client
                self.newConversation()
            # A removed or expired request must not be sent again, even if another
            # window edited the shared profile. Losing the visible turn ends the chat.
            saved = request_history(profile)
            if self._turns:
                if self._turns[-1] not in saved:
                    self.newConversation()
                else:
                    self._turns = [turn for turn in self._turns if turn in saved]
            preferred = profile.get("model_choices", {}).get(client)
            choices = list(PRESETS) if client else []
            if not preferred:
                preferred = next((key for key in choices if key in self.models), None)
            names = [
                PRESETS[key]["label"] + ("" if key in self.models else tr(" (недоступно)")) for key in choices
            ]
            self.status.update(
                modelNames=names,
                modelReady=preferred in self.models,
                modelIndex=choices.index(preferred) if preferred in choices else -1,
            )
            self.status.update(
                signed=bool(account.get("tokens")),
                email=account.get("email", ""),
                includeHistory=profile.get(
                    "include_history",
                    self.preferences.features["history"] and self.preferences.features["record"],
                ),
                accounts=[r["email"] + " · " + r["client_id"][-6:] for r in account.get("registrations", [])],
                titleNotes=profile.get("title_notes", {}),
                notes=profile.get("notes", ""),
                count=len(profile.get("requests", [])),
                requests=profile.get("requests", []),
                feedback=profile.get("feedback", []),
                requestPicks=[cards for _, cards in saved],
                votes={v["key"]: v["vote"] for v in profile.get("feedback", [])},
            )
        except STORAGE_ERRORS:
            self.status.update(error="storage")
        self.changed.emit()

    def _save(self, **changes):
        try:
            self.profile.save(self.profile.read() | changes)
            if self.status["error"] == "storage":
                self.status.update(error="")
            self.load()
        except STORAGE_ERRORS:
            self.status.update(error="storage")
            self.changed.emit()

    @Slot(str)
    def saveNotes(self, notes):
        self._save(notes=notes.strip()[:1000])

    @Slot(str, str, result=bool)
    def saveTitleNote(self, key, note):
        if key not in self.catalog.cards or len(note) > 800:
            return False
        try:
            notes = self.profile.read().get("title_notes", {})
            if note.strip():
                notes[key] = note.strip()
            else:
                notes.pop(key, None)
            self._save(title_notes=notes)
            return self.status["error"] != "storage"
        except STORAGE_ERRORS:
            return False

    @Slot(bool)
    def setHistory(self, enabled):
        self._save(include_history=enabled)

    @Slot()
    def resetTaste(self):
        self._save(notes="", title_notes={}, feedback=[], requests=[], request_picks=[])

    def _save_history(self, history):
        recent = history[-5:]
        self._save(requests=[prompt for prompt, _ in recent], request_picks=[cards for _, cards in recent])

    @Slot(int)
    def removeRequest(self, index):
        requests = self.status["requests"]
        if not 0 <= index < len(requests):
            return
        try:
            history = request_history(self.profile.read())
            if history != list(zip(requests, self.status["requestPicks"])):
                self.load()
                return
            del history[index]
            self._save_history(history)
        except STORAGE_ERRORS:
            self.status.update(error="storage")
            self.changed.emit()

    @Slot(str, int)
    def changeFeedback(self, key, vote):
        item = next((v for v in self.status["feedback"] if v["key"] == key), None)
        if item and vote in (-1, 0, 1):
            self._vote(item, vote)

    @Slot(int, int)
    @Slot(int, int, int)
    def rate(self, index, vote, request=-1):
        cards = self._cards_for(request)
        if not 0 <= index < len(cards) or vote not in (-1, 1):
            return
        self._vote(cards[index], vote)

    def _vote(self, card, vote):
        try:
            feedback = self.profile.read().get("feedback", [])
        except STORAGE_ERRORS:
            self.status.update(error="storage")
            self.changed.emit()
            return
        items = [v for v in feedback if v["key"] != card["key"]]
        if vote and not any(v["key"] == card["key"] and v["vote"] == vote for v in feedback):
            items.append(dict(key=card["key"], title=card["title"], year=card["year"], vote=vote))
        self._save(feedback=items[-60:])

    @Slot()
    def refreshModels(self):
        if self.client:
            self._start("models")

    @Slot(int)
    def chooseModel(self, index):
        if self.status["busy"] or not self.client or not 0 <= index < len(PRESETS):
            return
        try:
            choices = self.profile.read().get("model_choices", {})
            choices[self.client] = list(PRESETS)[index]
            if self.status["error"] == "unavailable":
                self.status.update(error="")
            self._save(model_choices=choices)
        except STORAGE_ERRORS:
            self.status.update(error="storage")
            self.changed.emit()

    @Slot()
    def stopLogin(self):
        self.cancel.set()

    @Slot(int)
    def login(self, registration):
        self._start("login", registration=registration)

    @Slot()
    def logout(self):
        self._start("logout")

    @Slot(str, bool)
    def ask(self, prompt, history):
        self._start("ask", prompt=prompt, history=history)

    @Slot(str, bool)
    def preview(self, prompt, history):
        self._start("preview", prompt=prompt, history=history)

    def _start(self, action, prompt="", history=False, registration=None):
        if self.status["busy"] or action not in ("login", "logout", "ask", "models", "preview"):
            return
        prompt = prompt.strip()[:1500]
        if action == "ask":
            if not prompt or not self.status["modelReady"]:
                return
            model = list(PRESETS)[self.status["modelIndex"]]
        self.cancel.clear()
        self.status.update(busy=action)
        if action != "preview":
            self.status.update(error="", http=0)
        self.changed.emit()
        views = self.catalog.cards.copy() if history else None
        language = self.preferences.language_id
        turns = self._turns
        conversation_id = self._conversation_id

        def work():
            result = {}
            try:
                if action in ("ask", "preview"):
                    data = request_data(self.profile.read(), prompt, language, turns, self.journal, views)
                if action == "preview":
                    result = dict(preview=json.dumps(data, ensure_ascii=False, indent=2))
                elif action == "ask":
                    payload = dict(
                        model=model,
                        instructions=INSTRUCTIONS,
                        input=[dict(role="user", content=json.dumps(data, ensure_ascii=False))],
                    )
                    cards = parse_cards(self.plan.run(action, self.cancel, payload))
                    shown = {card["key"] for _, picks in turns for card in picks}
                    cards = [card for card in cards if card["key"] not in shown]
                    if not cards:
                        raise Failure("repeated")
                    with ThreadPoolExecutor(max_workers=3) as pool:
                        list(pool.map(lambda card: enrich(card, self.tmdb), cards))
                    result = dict(cards=cards, prompt=prompt, conversation_id=conversation_id)
                elif action == "login":
                    result = self.plan.run(action, self.cancel, registration)
                else:
                    result = self.plan.run(action, self.cancel)
            except Failure as exc:
                result = dict(error=exc.args[0], http=exc.args[1] if len(exc.args) > 1 else 0)
            except ImportError:
                result = dict(error="setup")
            except OSError:
                result = dict(error="network")
            except Exception:
                # Jobs must always clear the busy state, including unexpected provider failures.
                self.logger.exception("Recommendation job failed")
                result = dict(error="service")
            try:
                self.completed.emit(result)
            except RuntimeError:
                pass  # The window closed during the request.

        threading.Thread(target=work, daemon=True).start()

    @Slot(object)
    def _finish(self, result):
        action = self.status["busy"]
        if action == "preview":
            self.status.update(busy="")
            if "preview" not in result:
                self.status.update(error=result.get("error", "storage"), http=0)
                self.load()
            self.changed.emit()
            if "preview" in result:
                self.previewReady.emit(result["preview"])
            return
        self.status.update(busy="", error=result.get("error", ""), http=result.get("http", 0))
        if action == "models" and result.get("client") == self.client:
            self.models = result["models"]
        if result.get("error") in ("model", "unavailable"):
            self.models = {}
        if "cards" in result:
            turn = (result["prompt"], result["cards"])
            # Find similar can start a fresh draft while a request is running.
            active = result.get("conversation_id", self._conversation_id) == self._conversation_id
            client = self.client
            try:
                recent = request_history(self.profile.read())
                self._save_history(recent + [turn])
            except STORAGE_ERRORS:
                self.status.update(error="storage")
            if active and client == self.client:
                if self.status["error"] == "storage":
                    self._turns = []
                    self.cards = result["cards"]
                    self.resultsChanged.emit()
                else:
                    self._set_turns((self._turns + [turn])[-5:])
        elif action == "logout":
            self.newConversation()
        self.load()
        if action == "login" and not result.get("error"):
            self.refreshModels()
        if result.get("welcome"):
            self.welcome.emit()

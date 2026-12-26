"""Run account and recommendation requests with a snapshot of the chosen inputs."""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Event
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import SignalInstance

from chatgpt import Failure, Plan, ProtectedFile
from views.models import ShowView

from .cards import Pick, enrich, parse_cards
from .profile import INSTRUCTIONS, request_data

if TYPE_CHECKING:
    from journal import Journal
    from tmdb import MetadataService


@dataclass(frozen=True, slots=True, kw_only=True)
class RecommendationJob:
    action: str
    model: str = ""
    prompt: str = ""
    registration: int | None = None
    language: str = ""
    conversation_id: int = 0
    turns: tuple[tuple[str, list[Pick]], ...] = ()
    views: dict[str, ShowView] | None = None


@dataclass(slots=True, kw_only=True)
class RecommendationWorker:
    plan: Plan
    profile: ProtectedFile
    journal: "Journal"
    tmdb: "MetadataService"
    logger: logging.Logger
    cancel: Event
    completed: SignalInstance

    def execute(self, job: RecommendationJob) -> dict[str, Any]:
        if job.action == "login":
            return self.plan.run(job.action, self.cancel, job.registration)
        if job.action not in ("ask", "preview"):
            return self.plan.run(job.action, self.cancel)
        data = request_data(self.profile.read(), job.prompt, job.language, job.turns, self.journal, job.views)
        if job.action == "preview":
            return {"preview": json.dumps(data, ensure_ascii=False, indent=2)}
        payload = dict(
            model=job.model,
            instructions=INSTRUCTIONS,
            input=[dict(role="user", content=json.dumps(data, ensure_ascii=False))],
        )
        cards = parse_cards(self.plan.run(job.action, self.cancel, payload))
        shown = {card["key"] for _, picks in job.turns for card in picks}
        cards = [card for card in cards if card["key"] not in shown]
        if not cards:
            raise Failure("repeated")
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda card: enrich(card, self.tmdb), cards))
        return dict(cards=cards, prompt=job.prompt, conversation_id=job.conversation_id)

    def run(self, job: RecommendationJob) -> None:
        try:
            result = self.execute(job)
        except Failure as exc:
            result = dict(error=exc.args[0], http=exc.args[1] if len(exc.args) > 1 else 0)
        except ImportError:
            result = dict(error="setup")
        except OSError:
            result = dict(error="network")
        except Exception:
            # Always clear busy state, including unexpected provider failures.
            self.logger.exception("Recommendation job failed")
            result = dict(error="service")
        try:
            self.completed.emit(result)
        except RuntimeError:
            pass  # The window closed during the request.

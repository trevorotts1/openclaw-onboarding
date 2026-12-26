"""The ladder (spec Part 1 R3, Part 2 section 5) and the silence limits (R16).

One Ladder is kept for each unit. It knows which rung the unit is on, how many calls that rung
allows, and the one question to ask the person at rung 5. After the second "Try again" the third
question has no "Try again" choice and the 15 minute timer may not answer it.

    ladder = Ladder("bulk", "copy/slide-001", run_id="run-1")
    step = ladder.start()                       # Step("try", rung=1)
    step = ladder.failed("the words did not come back")   # retry, rung up, or Step("ask", decision=...)
    step = ladder.answer("Try again")           # Step("try", rung=1) or Step("accepted")
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Tuple

WRITING_KINDS = ("bulk", "strong", "check")  # only these see rung 2 (repair) and rung 4 (strong writer)
RETRIES_ON_RUNG_1 = 2               # R3: do it again, up to 2 times
MAX_TRY_AGAIN = 2                   # R3: "Try again" at most 2 times per unit
AUTO_PICK_SECONDS = 900             # 15 minutes, R30
# The ids only the person can answer (decisions.PERSON_ONLY, kept in step here): a
# Failed(ask=...) question with one of these ids keeps its Try again button on the
# third ask too, because the person must fix the thing (a key, credits) and then retry.
PERSON_ONLY_IDS = frozenset({"build_it", "credits_out", "key_refused", "key_cap", "over_budget",
                             "stop", "test_decks_go"})
RUNG_ORDER = {"writing": (1, 2, 3, 4), "other": (1, 3)}
# Starting values (R16). Kinds R16 does not name: check is a writing unit (3 min), voice is a
# service job (10 min, no auto re-send), and local long work calls given.alive() (15 min here).
SILENCE_SECONDS = {
    "bulk": 180.0,
    "strong": 480.0,
    "check": 180.0,
    "picture": 600.0,
    "voice": 600.0,
    "page_install": 600.0,
    "local": 900.0,
}
PICTURE_RESEND_SECONDS = 600.0      # R16: one re-send, at 10 minutes
HOLD_WAIT_SECONDS = 60.0            # R3: a service that cannot be reached is retried once a minute


def silence_limit(kind: str) -> float:
    """How long a started unit of this kind may be silent before it is lost or re-sent."""
    try:
        return SILENCE_SECONDS[kind]
    except KeyError:
        raise ValueError(f"no silence limit for kind {kind!r}") from None


@dataclass(frozen=True)
class Step:
    """What the runner does next with one unit."""
    action: str                      # "try", "ask" or "accepted"
    rung: int = 1
    wait_seconds: float = 0.0
    decision: Optional[Dict[str, Any]] = None
    rung_changed: bool = False


def _plain(reason: str) -> str:
    words = (reason or "").strip()
    if words and words[-1] not in ".?!":
        words += "."
    return words


class Ladder:
    def __init__(self, kind: str, unit_name: str, *, run_id: str = "", passes: int = 0,
                 rung: int = 1, calls_at_rung: int = 0) -> None:
        silence_limit(kind)
        self.kind = kind
        self.unit_name = unit_name
        self.run_id = run_id
        self.passes = max(0, int(passes))
        self.rung = int(rung)
        self.calls_at_rung = max(0, int(calls_at_rung))
        self.open_question: Optional[Dict[str, Any]] = None

    @property
    def writing(self) -> bool:
        return self.kind in WRITING_KINDS

    def _order(self) -> Tuple[int, ...]:
        return RUNG_ORDER["writing" if self.writing else "other"]

    def bound(self, rung: int) -> int:
        """Calls allowed at this rung on the current pass. The first pass has its first try too."""
        if rung == 1:
            return (1 + RETRIES_ON_RUNG_1) if self.passes == 0 else RETRIES_ON_RUNG_1
        return 1

    def start(self) -> Step:
        """The next try, at the rung the unit is on now."""
        if self.open_question is not None:
            raise RuntimeError("a question is already open for this unit")
        return Step("try", rung=self.rung, wait_seconds=0.0)

    def failed(self, reason: str, *, wait_seconds: Optional[float] = None,
               ask: Optional[str] = None) -> Step:
        """One try did not work. Return the next try, or the rung 5 question."""
        if self.open_question is not None:
            raise RuntimeError("a question is already open for this unit")
        if ask:
            decision = self._decision_for_ask(ask, reason)
            self.open_question = decision
            return Step("ask", rung=self.rung, decision=decision)
        self.calls_at_rung += 1
        wait = max(0.0, float(wait_seconds)) if wait_seconds else 0.0
        order = self._order()
        if self.rung not in order:
            raise RuntimeError(f"rung {self.rung} is not on this kind's ladder")
        if self.calls_at_rung < self.bound(self.rung):
            return Step("try", rung=self.rung, wait_seconds=wait)
        pos = order.index(self.rung)
        if pos + 1 < len(order):
            self.rung, self.calls_at_rung = order[pos + 1], 0
            return Step("try", rung=self.rung, wait_seconds=wait, rung_changed=True)
        decision = self._rung5_decision(reason)
        self.open_question = decision
        return Step("ask", rung=self.rung, decision=decision)

    def force_rung(self, rung: int) -> None:
        """R16/R22: a picture silent after its one re-send climbs to the other model (rung 3)."""
        if rung not in self._order():
            raise ValueError(f"rung {rung} is not on this kind's ladder")
        self.rung, self.calls_at_rung = rung, 0

    def answer(self, choice: Any) -> Step:
        """The person (or the timer) answered the open rung 5 question."""
        question = self.open_question
        if question is None:
            raise RuntimeError("there is no open question for this unit")
        self.open_question = None  # cleared first, so a typed answer that raises leaves no stale question
        chosen = self._chosen(question, choice)
        label = chosen["label"].strip().lower()
        if label == "try again":
            if self.passes >= MAX_TRY_AGAIN and question.get("id") not in PERSON_ONLY_IDS:
                raise ValueError("this question has no Try again choice")
            self.passes += 1
            self.rung, self.calls_at_rung = 1, 0
            return Step("try", rung=1, rung_changed=False)
        if label in ("use this one", "use this version"):
            return Step("accepted", rung=5)
        # The person asked for a change: run again, with their answer handed to the unit.
        self.rung, self.calls_at_rung = 1, 0
        return Step("try", rung=1, rung_changed=False)

    # --- the questions ---------------------------------------------------------

    def _decision_id(self) -> str:
        if self.kind == "picture":
            return "picture_fix"
        if self.writing:
            return "copy_fix"
        return "unit_fix"

    def _rung5_decision(self, reason: str) -> Dict[str, Any]:
        third = self.passes >= MAX_TRY_AGAIN
        why = _plain(reason)
        if self.kind == "picture":
            choices = [{"key": "A", "label": "Use this one", "recommended": True}]
            if not third:
                choices.append({"key": "B", "label": "Try again"})
            choices.append({"key": "C" if not third else "B",
                            "label": "Let me change the words on this slide"})
            question = f"This slide's picture still has a problem. {why} What should I do?"
            rec = "A"
        elif self.writing:
            choices = [{"key": "A", "label": "Use this version", "recommended": True}]
            if not third:
                choices.append({"key": "B", "label": "Try again"})
            choices.append({"key": "C" if not third else "B", "label": "Let me tell you what to change"})
            question = f"I could not get this piece right. {why} What should I do?"
            rec = "A"
        else:
            if third:
                choices = [{"key": "A", "label": "Tell me what to change", "recommended": True}]
                question = f"I could not finish this piece. {why} What should I do?"
            else:
                choices = [{"key": "A", "label": "Try again", "recommended": True},
                           {"key": "B", "label": "Tell me what to change"}]
                question = f"I could not finish this piece. {why} Try again, or tell me what to change?"
            rec = "A"
        return {
            "id": self._decision_id(),
            "unit": self.unit_name,
            "run": self.run_id,
            "state": "open",
            "opened_at": None,
            "question": question,
            "choices": choices,
            "recommended": rec,
            "auto_pick_after_seconds": None if third else AUTO_PICK_SECONDS,
            "person_only": bool(third),  # R3: the third time the 15 minute timer does not answer it
            "allow_typed_answer": True,
            "blocks": [self.unit_name],
            "answer": None,
            "answered_at": None,
            "answered_by": None,
            "answered_from": None,
        }

    def _decision_for_ask(self, decision_id: str, reason: str) -> Dict[str, Any]:
        """A Failed(ask="...") decision: only the person can fix it (contract: Failed.ask)."""
        why = _plain(reason)
        # A question only the person can answer keeps Try again even on the third ask:
        # the lane's own words say to fix the thing, then pick Try again.
        third = self.passes >= MAX_TRY_AGAIN and decision_id not in PERSON_ONLY_IDS
        if third:
            choices = [{"key": "A", "label": "Tell me what to change", "recommended": True}]
        else:
            choices = [{"key": "A", "label": "Try again", "recommended": True},
                       {"key": "B", "label": "Tell me what to change"}]
        return {
            "id": decision_id,
            "unit": self.unit_name,
            "run": self.run_id,
            "state": "open",
            "opened_at": None,
            "question": f"{why} What should I do?",
            "choices": choices,
            "recommended": "A",
            "auto_pick_after_seconds": None if third else AUTO_PICK_SECONDS,
            "person_only": bool(third),
            "allow_typed_answer": True,
            "blocks": [self.unit_name],
            "answer": None,
            "answered_at": None,
            "answered_by": None,
            "answered_from": None,
        }

    @staticmethod
    def _chosen(question: Mapping[str, Any], choice: Any) -> Mapping[str, Any]:
        choices = list(question["choices"])
        wanted = choice
        if isinstance(choice, Mapping):
            for key in ("answer", "choice", "key", "value", "label"):
                if choice.get(key) is not None:
                    wanted = choice[key]
                    break
        if isinstance(wanted, int) and 0 <= wanted < len(choices):
            return choices[wanted]
        if isinstance(wanted, str):
            word = wanted.strip().lower()
            for item in choices:
                if item["key"].lower() == word:
                    return item
            for item in choices:
                if item["label"].strip().lower() == word:
                    return item
        raise ValueError(f"that is not one of the choices: {choice!r}")

    @staticmethod
    def label_of(question: Mapping[str, Any], choice: Any) -> str:
        return Ladder._chosen(question, choice)["label"].strip().lower()

"""The learning ledger for one client: what won, what lost, and the next idea to try (D15).

The ledger lives on the client's own machine, one small JSON-lines file per client:

    <root>/<client_id>/ledger.jsonl

Nothing is ever read from another client's folder: every path is built from the validated
client id alone. One line holds one finished test's Decision record exactly as F01 freezes it.
Only the number verdict is read when the next idea is chosen; the decision's reason and
verdict words cannot change it. A record with no number verdict teaches nothing and is refused.

The written order of the ideas is B0 to B8: an audience page starts with B0, the second angle,
and the eight single ideas of the design order follow. An idea tested on one page kind and
visitor temperature is not proposed again for the same pair. An idea whose requirement is
unmet (B2 needs the recorded paid-picture approval; B8 needs real proof that is allowed) is
never proposed: the caller names what is not possible, either by idea code or by requirement
name.

    from learning_ledger import LearningLedger, IDEAS, REQUIREMENTS
    ledger = LearningLedger(root)
    ledger.add(decision)
    idea = ledger.next_idea("client-a", "opt_in", "cold", not_possible=("proof",))
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
ENGINE = REPO / "86-ultimate-funnel-ai"

IDEAS = ("B0", "B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8")
IDEA_NAMES = {
    "B0": "Second angle",
    "B1": "Hero layout",
    "B2": "Hero picture",
    "B3": "Opening claim",
    "B4": "Button words",
    "B5": "Offer strip",
    "B6": "Stay-on-screen phone button",
    "B7": "Layout",
    "B8": "Proof strip place",
}
# What each idea needs before it can be tried. The caller says which needs are unmet.
REQUIREMENTS = {"B2": ("paid_picture_approval",), "B8": ("proof",)}
REQUIREMENT_ALIASES = {
    "paid_picture_approval": ("B2",),
    "picture_approval": ("B2",),
    "b2_picture_approval": ("B2",),
    "proof": ("B8",),
    "real_proof": ("B8",),
    "substantiated_proof": ("B8",),
}
_ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")


def _contracts():
    """F01's frozen contracts, read from the engine beside this shared folder."""
    if str(ENGINE) not in sys.path:
        sys.path.insert(0, str(ENGINE))
    from ufa.core.contracts import interfaces, records, validate
    return interfaces, records, validate


def _client_id(client_id):
    interfaces, _, _ = _contracts()
    if not isinstance(client_id, str) or not client_id.strip():
        raise interfaces.NoClient("no client is named")
    if not _ID.fullmatch(client_id):
        raise interfaces.Refusal(f"{client_id!r} is not a client id")
    return client_id


def requirements(idea):
    """The requirement names one idea needs; empty when it needs nothing special."""
    if idea not in IDEAS:
        raise ValueError(f"{idea!r} is not one of {', '.join(IDEAS)}")
    return REQUIREMENTS.get(idea, ())


class LearningLedger:
    """One client's ledger at a time; `root` is the folder that holds each client's folder."""

    def __init__(self, root):
        self.root = Path(root)

    def ledger_path(self, client_id):
        """The client's own ledger file: <root>/<client_id>/ledger.jsonl."""
        client_id = _client_id(client_id)
        folder = self.root / client_id
        return folder / "ledger.jsonl"

    def _read(self, client_id):
        _, records, _ = _contracts()
        interfaces, _, _ = _contracts()
        path = self.ledger_path(client_id)
        if not path.is_file():
            return []
        found = []
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise interfaces.Refusal(f"cannot read the ledger of {client_id}: {exc}")
        for number, raw in enumerate(text.splitlines(), 1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                doc = json.loads(raw)
            except ValueError as exc:
                raise interfaces.Refusal(f"the ledger of {client_id}, line {number}, is not readable JSON: {exc}") from None
            try:
                doc = records.check("decision", doc)
            except records.ContractError as exc:
                raise interfaces.Refusal(f"the ledger of {client_id}, line {number}, is not a decision record: {exc}") from None
            if doc["client_id"] != client_id:
                raise interfaces.Refusal(f"the ledger of {client_id} holds a line for another client")
            found.append(doc)
        return found

    def lines(self, client_id):
        """Every finished test recorded for this client, oldest first."""
        return self._read(client_id)

    def add(self, decision):
        """Add one finished test. Only a Decision with a number verdict is accepted."""
        interfaces, records, _ = _contracts()
        if not isinstance(decision, dict):
            raise interfaces.Refusal("a ledger line comes only from a decision record")
        if not isinstance(decision.get("client_id"), str) or not decision["client_id"].strip():
            raise interfaces.NoClient("no client is named")
        try:
            checked = records.check("decision", decision)
        except records.ContractError as exc:
            raise interfaces.Refusal(f"not a decision record: {exc}") from None
        if not isinstance(checked.get("number_verdict"), dict):
            raise interfaces.Refusal("a decision with no number verdict teaches nothing")
        client_id = _client_id(checked["client_id"])
        path = self.ledger_path(client_id)
        existing = self._read(client_id)
        line = records.canonical(checked)
        for old in existing:
            if old.get("decision_id") == checked["decision_id"]:
                if records.canonical(old) == line:
                    return None
                raise interfaces.Conflict(
                    f"decision {checked['decision_id']!r} is already in the ledger with other content")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError as exc:
            raise interfaces.Refusal(f"cannot write the ledger of {client_id}: {exc}")
        return None

    def next_idea(self, client_id, page_kind, visitor_temperature, *, not_possible=()):
        """The next idea to test, or None when every idea is tried or cannot be done now.

        `not_possible` names unmet ideas (B1) or unmet requirements (proof,
        paid_picture_approval); either form excludes the matching ideas.
        """
        interfaces, _, validate = _contracts()
        client_id = _client_id(client_id)
        for field, value in (("page_kind", page_kind), ("visitor_temperature", visitor_temperature)):
            found = validate.problems(value, {"$ref": "#/$defs/" + field}, "common.json")
            if found:
                raise interfaces.Refusal(f"{field} is refused: {found[0]}")
        if isinstance(not_possible, str) or not isinstance(not_possible, (list, tuple, set, frozenset)):
            raise interfaces.Refusal("not_possible is a list of idea codes or requirement names")
        blocked = set()
        for entry in not_possible:
            text = str(entry).strip()
            if text in IDEAS:
                blocked.add(text)
            elif text in REQUIREMENT_ALIASES:
                blocked.update(REQUIREMENT_ALIASES[text])
            elif text.lower() in REQUIREMENT_ALIASES:
                blocked.update(REQUIREMENT_ALIASES[text.lower()])

        lines = self._read(client_id)
        wins = {idea: 0 for idea in IDEAS}
        tested_here = set()
        for line in lines:
            idea = line.get("idea")
            if idea not in wins:
                continue
            verdict = line.get("number_verdict") or {}
            if verdict.get("winner") == "B":
                wins[idea] += 1
            if (line.get("page_kind"), line.get("visitor_temperature")) == (page_kind, visitor_temperature):
                tested_here.add(idea)

        candidates = [idea for idea in IDEAS if idea not in tested_here and idea not in blocked]
        if not candidates:
            return None
        candidates.sort(key=lambda idea: (-wins[idea], IDEAS.index(idea)))
        return candidates[0]

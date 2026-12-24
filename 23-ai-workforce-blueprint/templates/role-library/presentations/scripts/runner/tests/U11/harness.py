"""Fakes and fixtures for the U11 plan lane tests. No network, no real provider, no paid call."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
REPO = next(p for p in (SCRIPTS, *SCRIPTS.parents)
            if (p / "51-signature-presentation" / "scripts" / "prove_sp_structure.py").is_file())
S51 = REPO / "51-signature-presentation"
STRUCTURE = S51 / "structure" / "sp_structure.json"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner import unit_api  # noqa: E402
from runner.lanes import plan as plan_lane  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.unit_api import Answer  # noqa: E402

TITLE = "The Quiet Habit"
OFFER = "The Quiet Habit Course"
FRAME = "quest"
STEPS = ["Name the habit", "Pick one cue", "Keep it small", "Mark the day", "Share the win"]


def structure():
    return json.loads(STRUCTURE.read_text(encoding="utf-8"))


def plain_sp_intake(title=TITLE, offer=OFFER, frame=FRAME):
    answers = {
        "q1": title,
        "q2": "yes",
        "q3": "Busy people who start strong and stop.",
        "q4": "I lost my rhythm and found it again one small step at a time.",
        "q5": "The Quiet Habit method: name it, pick one cue, keep it small, mark the day, share the win.",
        "q6": "yes",
        "q7": offer,
        "q8": "Keep it plain and warm.",
    }
    return {
        "deck_type": "signature_presentation",
        "record_committed_atomically": True,
        "record_commit_ids": "rec_u11",
        "delivery": {"mode": "one_block"},
        "answers": answers,
        "signature_frame": frame,
        "offer_token_ledger": [offer],
        "q7_offer_products": [offer],
    }


def make_run(tmp_path, *, minutes=90, signature=True, title=TITLE, offer=OFFER, frame=FRAME,
             asked=("deck",), pin_structure=True):
    path = Path(tmp_path) / "run"
    pin = {"sp_structure.json": STRUCTURE} if pin_structure else None
    RunFolder.create(path, run="run-1", title=title, asked=list(asked), pin=pin)
    intake = {
        "deck_type": "signature_presentation" if signature else "presentation",
        "presentation_type": "signature" if signature else "talk",
        "duration_min": minutes,
        "topic": "A calm way to build one small habit.",
        "audience": "Busy people who start strong and stop.",
        "goal": "Buy my offer" if signature else "Just learn",
        "named_methodology": "The Quiet Habit method",
    }
    if signature:
        intake.update({"offer_name": offer, "final_price": "$497", "signature_frame": frame})
    (path / "plan" / "intake.json").write_text(json.dumps(intake), encoding="utf-8")
    if signature:
        (path / "plan" / "sp_intake.json").write_text(json.dumps(plain_sp_intake(title, offer, frame)),
                                                      encoding="utf-8")
    return path


def outline_answer(count, title=TITLE, steps=None):
    steps = list(STEPS if steps is None else steps)
    return {
        "title": title,
        "research": {"key_points": ["One small habit beats a big plan."],
                     "audience_pains": ["They stop after a week."],
                     "proof": ["A reader kept it for a year."]},
        "arc": {"promise": "A steady rhythm in ten minutes a day.",
                "turning_point": "The first week they kept the habit small.",
                "phases": {"avatar": "Their story", "story": "My story",
                           "teaching": "The steps", "pitch": "The offer"}},
        "teaching_steps": steps,
        "hooks": {"central": "Small steps keep the promise you made to yourself.",
                  "sections": ["You already know the ache of stopping.",
                               "I stopped too, until one small cue stayed.",
                               "Here is the simple way that held.",
                               "The next step is yours to take."]},
        "slides": [{"slide": n, "title": "Slide %d" % n, "purpose": "Purpose for slide %d." % n,
                    "suggested_image": "Picture idea for slide %d." % n}
                   for n in range(1, count + 1)],
    }


def offer_answer(offer=OFFER):
    return {
        "offer": {"name": offer, "price": "",
                  "promise": "A steady habit in ten minutes a day.",
                  "what_you_get": ["Five short lessons", "A one-page tracker"],
                  "proof": ["One reader kept it a year."],
                  "guarantee": "Try it for two weeks.",
                  "honest_scarcity": "The group starts once this season.",
                  "close": "Start with one small step today."},
        "research": {"key_points": ["Small cues win."],
                     "audience_pains": ["Starting strong then stopping."],
                     "sources": []},
    }


class FakeWriter:
    """Answers from a fixed plan or offer JSON; a list gives one answer per call."""

    def __init__(self, outline=None, offer=None):
        self.calls = []
        self.outline = outline_answer(100) if outline is None else outline
        self.offer = offer_answer() if offer is None else offer

    def write(self, shared, own, pictures=()):
        self.calls.append({"shared": shared, "own": own})
        value = self.outline if "slide list" in own else self.offer

        def take(item):
            if isinstance(item, list):
                return item.pop(0) if len(item) > 1 else item[0]
            if callable(item):
                return item(own, len(self.calls))
            if isinstance(item, BaseException):
                raise item
            return item

        raw = take(value)
        return Answer(raw if isinstance(raw, str) else json.dumps(raw))


def real_run_program(argv):
    return subprocess.run([str(a) for a in argv], capture_output=True, text=True)


def run_unit(unit, run_dir, writer, **changes):
    fields = dict(unit=unit, run_dir=Path(run_dir), inputs={}, writer=writer,
                  write_line=lambda line: None, run_program=real_run_program,
                  alive=lambda: None, overdue=lambda: False)
    fields.update(changes)
    return unit_api.run_once(unit_api.Given(**fields))


def unit_named(name, run_dir):
    for unit in plan_lane.units(Path(run_dir), ["deck"]):
        if unit.name == name:
            return unit
    raise KeyError(name)


def stage_for_provers(tmp_path, outline, sp_intake, intake=None):
    stage = Path(tmp_path) / "staged"
    copy_dir = stage / "working" / "copy"
    copy_dir.mkdir(parents=True, exist_ok=True)
    (copy_dir / "intake.json").write_text(json.dumps(
        intake or {"deck_type": "signature_presentation", "presentation_type": "signature"}),
        encoding="utf-8")
    (copy_dir / "sp_intake.json").write_text(json.dumps(sp_intake), encoding="utf-8")
    (copy_dir / "sp_structure.json").write_text(json.dumps(outline), encoding="utf-8")
    return stage


def run_prover(name, args, env=None):
    cmd = [sys.executable, "-I", str(S51 / "scripts" / name)] + [str(a) for a in args]
    return subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, **(env or {})})


def signed_sp_intake(tmp_path, title=TITLE, offer=OFFER, frame=FRAME):
    """A client-confirmed Signature intake signed with a throwaway test key (never a real key)."""
    doc = plain_sp_intake(title, offer, frame)
    key = secrets.token_hex(32)
    key_id = "u11-test-key"
    signed_at = "2026-01-01T00:00:00Z"
    turns = [{"question_id": "q%d" % i, "turn": i,
              "asked_at": "2026-01-01T00:0%d:00" % i, "validated_at": "2026-01-01T00:0%d:30" % i}
             for i in range(1, 9)]
    payload = {"deck_type": "signature_presentation", "record_commit_ids": "rec_u11",
               "turns": turns, "key_id": key_id, "signed_at": signed_at}
    digest = hmac.new(key.encode("utf-8"),
                      json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"),
                      hashlib.sha256).hexdigest()
    doc["answer_provenance"] = {
        q: {"client_text": text, "origin": "client", "confirmed_by_client": True,
            "confirmation": "direct"}
        for q, text in doc["answers"].items()
    }
    doc["turn_ledger_provenance"] = {"turns": turns, "signature": digest,
                                     "key_id": key_id, "signed_at": signed_at}
    keys_path = Path(tmp_path) / "sp-turn-ledger-keys.json"
    keys_path.write_text(json.dumps({"current_key": key, "current_key_id": key_id,
                                     "rotation_started_at": "2000-01-01T00:00:00Z"}),
                         encoding="utf-8")
    return doc, {"PRESENTATION_SP_TURN_LEDGER_KEYS_FILE": str(keys_path)}


class FakeRoom:
    def __init__(self, capacity=1000):
        self.capacity = capacity

    def room(self, in_flight):
        return max(0, self.capacity - in_flight)

    def heavy_fits(self, kind, in_flight):
        return True

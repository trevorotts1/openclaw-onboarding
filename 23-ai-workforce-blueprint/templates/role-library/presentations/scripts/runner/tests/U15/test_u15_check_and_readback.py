"""U15 unit behaviour: lane shape, the word read-back, the fix turn, the timer pick and plain words.

Offline only: fake picture-reading writers and a fake KIE-free run folder. The word read-back is
build_deck's own (`_verify_aspect_and_readback` -> prompt_gate.ocr_readback), with the OCR engine
replaced by a fake where the test needs an engine answer.
"""
from __future__ import annotations

import ast
import json
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
import build_deck as bd  # noqa: E402
import prompt_gate  # noqa: E402
from runner import unit_api  # noqa: E402
from runner.decisions import Decisions  # noqa: E402
from runner.lanes import picture_check  # noqa: E402
from runner.ledger import LEDGER_FILE  # noqa: E402

LANE = SCRIPTS / "runner" / "lanes" / "picture_check.py"


def _append_failed_redos(run, number, count):
    target = "picture/slide-%03d" % number
    path = Path(run) / LEDGER_FILE
    with open(path, "a", encoding="utf-8") as out:
        for i in range(count):
            out.write(json.dumps({"t": "2026-12-22T21:15:04-05:00", "lane": "deck",
                                  "unit": "picture_check/slide-%03d" % number, "event": "failed",
                                  "rung": 1, "reason": "The words are too small. I will try again.",
                                  "redo": target}) + "\n")


# --- lane shape ----------------------------------------------------------------------------------------

def test_the_lane_gives_one_check_unit_per_slide_and_nothing_when_the_deck_is_not_asked(tmp_path):
    run = H.make_run(tmp_path / "run", slides=3)
    units = picture_check.units(run, ["deck", "speech"])
    assert [u.name for u in units] == ["picture_check/slide-001", "picture_check/slide-002",
                                       "picture_check/slide-003"]
    assert [u.name for u in units] == [u.name for u in picture_check.units(run, ["deck", "speech"])]
    unit = units[1]
    assert (unit.lane, unit.kind, unit.makes) == ("deck", "check", "checks/picture-slide-002.json")
    assert unit.needs == ("picture/slide-002",)
    assert picture_check.units(run, ["speech"]) == []
    assert picture_check.AFTER == ("plan/outline",)


def test_a_missing_outline_raises_instead_of_guessing(tmp_path):
    (tmp_path / "plan").mkdir()
    with pytest.raises(RuntimeError):
        picture_check.units(tmp_path, ["deck"])


# --- the passed check file and its provenance ----------------------------------------------------------

def test_a_good_picture_writes_the_check_file_and_runs_the_word_read_back(tmp_path, quiet_ocr):
    run = H.make_run(tmp_path / "run", slides=1, copies={1: {
        "slide": 1, "on_slide_words": ["Welcome", "A simple plan"], "cast": [
            {"role": "one woman with dark hair", "wardrobe": "navy blazer"}]}},
        style={"look": "calm editorial look", "palette": {"background": "#0B1F3A", "accent": "#D4A24C"}})
    picture = H.put_picture(run, 1)
    writers = H.FakeWriters()
    unit = H.unit_for(run, 1)
    result, _ = H.run_unit(unit, run, writers.writer_for(unit, 1))
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert len(writers.calls) == 1
    call = writers.calls[0]
    assert call["pictures"] == [picture]
    assert call["shared"] == picture_check.CHECK_RULES
    assert "Check the picture for slide 1 of 1." in call["own"]
    assert "- Welcome" in call["own"] and "- A simple plan" in call["own"]
    assert "navy blazer" in call["own"] and "calm editorial look" in call["own"]
    assert "No people" not in call["own"]
    doc = json.loads((run / "checks" / "picture-slide-001.json").read_text(encoding="utf-8"))
    assert doc["slide"] == 1 and doc["picture"] == "renders/slide-001.png"
    assert doc["passed"] is True and doc["problems"] == []
    assert doc["accepted_by_person"] is False and doc["picked_for_you"] is False
    assert doc["checker_family"] == "gemini" and doc["writer_family"] == "deepseek"
    assert doc["receipt_line"] == "" and doc["family_exception"] is False
    assert doc["picture_reader"]["model"] == writers.checker.model
    assert doc["ocr_readback"]["available"] is False and doc["ocr_readback"]["checked"] is False
    sidecar = run / "renders" / "slide-001.ocr.json"
    assert sidecar.is_file(), "build_deck's word read-back writes its provenance record"
    saved_ocr = json.loads(sidecar.read_text(encoding="utf-8"))
    assert saved_ocr == doc["ocr_readback"]
    assert saved_ocr["expected"] == ["Welcome", "A simple plan"]
    assert saved_ocr["available"] is False


def test_cast_is_named_or_nobody_is_named_for_this_slide(tmp_path, quiet_ocr):
    run = H.make_run(tmp_path / "run", slides=1, copies={1: {
        "slide": 1, "on_slide_words": ["Start today", "Your first step"], "cast": []}})
    H.put_picture(run, 1)
    writers = H.FakeWriters()
    unit = H.unit_for(run, 1)
    result, _ = H.run_unit(unit, run, writers.writer_for(unit, 1))
    assert isinstance(result, unit_api.Done)
    assert "No people" in writers.calls[0]["own"]
    assert "nobody should be in the picture" in writers.calls[0]["own"].lower()


# --- the word read-back: a mismatch sends the picture back before any model call -----------------------

def test_an_ocr_word_mismatch_sends_the_picture_back_and_makes_no_model_call(tmp_path, monkeypatch):
    run = H.make_run(tmp_path / "run", slides=1, copies={1: {
        "slide": 1, "on_slide_words": ["Your Blueprint For Growth"]}})
    H.put_picture(run, 1)

    def mismatch(path, expected, slide_id=None):
        return {"engine": "pytesseract", "available": True, "checked": True, "matched": False,
                "expected": list(expected), "misses": ["Your Blueprint For Growth"],
                "ocr_text": "Your Bluprint For Growth"}

    monkeypatch.setattr(prompt_gate, "ocr_readback", mismatch)
    monkeypatch.setattr(bd, "_owner_skip_approved", lambda run_dir, code: None)
    writers = H.FakeWriters()
    unit = H.unit_for(run, 1)
    result, _ = H.run_unit(unit, run, writers.writer_for(unit, 1))
    assert isinstance(result, unit_api.Failed)
    assert result.redo == "picture/slide-001", "the picture is sent back for a re-render"
    assert result.best == "renders/slide-001.png"
    assert writers.calls == [], "no paid picture-reading call on a deterministic word mismatch"
    assert "words on this slide" in result.reason.lower()
    assert result.reason.endswith(".") and "I will try again" in result.reason
    assert not re.search(r"[0-9_/\\{}%]|\.py|AF-|renders", result.reason)
    sidecar = json.loads((run / "renders" / "slide-001.ocr.json").read_text(encoding="utf-8"))
    assert sidecar["checked"] is True and sidecar["matched"] is False
    assert not (run / "checks" / "picture-slide-001.json").exists()


def test_an_ocr_pass_lets_the_picture_reading_model_judge(tmp_path, monkeypatch):
    run = H.make_run(tmp_path / "run", slides=1, copies={1: {
        "slide": 1, "on_slide_words": ["Welcome"]}})
    H.put_picture(run, 1)

    def matched(path, expected, slide_id=None):
        return {"engine": "pytesseract", "available": True, "checked": True, "matched": True,
                "expected": list(expected), "misses": [], "ocr_text": "welcome"}

    monkeypatch.setattr(prompt_gate, "ocr_readback", matched)
    writers = H.FakeWriters()
    unit = H.unit_for(run, 1)
    result, _ = H.run_unit(unit, run, writers.writer_for(unit, 1))
    assert isinstance(result, unit_api.Done)
    assert len(writers.calls) == 1
    doc = json.loads((run / "checks" / "picture-slide-001.json").read_text(encoding="utf-8"))
    assert doc["ocr_readback"]["checked"] is True and doc["ocr_readback"]["matched"] is True


def test_a_wrong_shape_picture_is_sent_back_before_any_model_call(tmp_path, quiet_ocr):
    run = H.make_run(tmp_path / "run", slides=1, copies=H.copies_for(1))
    H.put_picture(run, 1, H.F.png(1024, 1024, "square"))
    writers = H.FakeWriters()
    unit = H.unit_for(run, 1)
    result, _ = H.run_unit(unit, run, writers.writer_for(unit, 1))
    assert isinstance(result, unit_api.Failed)
    assert result.redo == "picture/slide-001"
    assert writers.calls == []
    assert "shape or size" in result.reason and re.search(r"I will (rewrite|try)", result.reason)


# --- failure paths that do not spend --------------------------------------------------------------------

def test_check_without_a_writer_fails_plainly(tmp_path, quiet_ocr):
    run = H.make_run(tmp_path / "run", slides=1, copies=H.copies_for(1))
    H.put_picture(run, 1)
    unit = H.unit_for(run, 1)
    result, _ = H.run_unit(unit, run, None)
    assert isinstance(result, unit_api.Failed)
    assert "not ready" in result.reason and "I will try again" in result.reason
    assert not (run / "checks" / "picture-slide-001.json").exists()


def test_with_no_picture_reading_model_the_word_read_back_gives_the_words_only_receipt(
        tmp_path, monkeypatch, quiet_ocr):
    run = H.make_run(tmp_path / "run", slides=1, copies={1: {
        "slide": 1, "on_slide_words": ["Welcome"]}})
    H.put_picture(run, 1)

    def matched(path, expected, slide_id=None):
        return {"engine": "pytesseract", "available": True, "checked": True, "matched": True,
                "expected": list(expected), "misses": [], "ocr_text": "welcome"}

    monkeypatch.setattr(prompt_gate, "ocr_readback", matched)
    unit = H.unit_for(run, 1)
    result, _ = H.run_unit(unit, run, None)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    doc = json.loads((run / "checks" / "picture-slide-001.json").read_text(encoding="utf-8"))
    assert doc["passed"] is True and doc["checked_words_only"] is True
    assert doc["receipt_note"] == "pictures were checked for words only."
    assert doc["ocr_readback"]["checked"] is True and doc["ocr_readback"]["matched"] is True


def test_an_unreadable_check_answer_fails_plainly(tmp_path, quiet_ocr):
    run = H.make_run(tmp_path / "run", slides=1, copies=H.copies_for(1))
    H.put_picture(run, 1)
    writers = H.FakeWriters(answer_for=lambda *a: "this is not JSON")
    unit = H.unit_for(run, 1)
    result, _ = H.run_unit(unit, run, writers.writer_for(unit, 1))
    assert isinstance(result, unit_api.Failed)
    assert result.redo is None, "a model answer problem climbs the check ladder instead of re-rendering"
    assert "shape I could not read" in result.reason and "I will try again" in result.reason
    assert len(writers.calls) == 1


def test_a_bad_picture_is_sent_back_with_the_reason_and_best_try(tmp_path, quiet_ocr):
    run = H.make_run(tmp_path / "run", slides=1, copies=H.copies_for(1))
    H.put_picture(run, 1)
    writers = H.FakeWriters(failing=[1], problems=["The headline spells Blueprint wrong as Bluprint."])
    unit = H.unit_for(run, 1)
    result, _ = H.run_unit(unit, run, writers.writer_for(unit, 1))
    assert isinstance(result, unit_api.Failed)
    assert result.redo == "picture/slide-001" and result.best == "renders/slide-001.png"
    assert "Blueprint" in result.reason and "I will fix this and try again" in result.reason
    assert not re.search(r"[0-9_/\\{}%]|\.py|AF-|renders", result.reason)


def test_checker_words_with_codes_or_paths_are_cleaned_for_the_person(tmp_path, quiet_ocr):
    run = H.make_run(tmp_path / "run", slides=1, copies=H.copies_for(1))
    H.put_picture(run, 1)
    writers = H.FakeWriters(failing=[1], problems=[
        "AF-OBI-2 broke /secret/path/picture-slide-001.json and https://bad.example/x on slide 1"])
    unit = H.unit_for(run, 1)
    result, _ = H.run_unit(unit, run, writers.writer_for(unit, 1))
    assert isinstance(result, unit_api.Failed)
    assert "AF-" not in result.reason and "secret" not in result.reason and ".json" not in result.reason
    assert "http" not in result.reason and "example" not in result.reason


# --- the person may keep the best try ("Use this one") -------------------------------------------------

def test_use_this_one_keeps_the_best_try_without_a_new_render_or_a_paid_call(tmp_path, quiet_ocr):
    run = H.make_run(tmp_path / "run", slides=1, copies=H.copies_for(1))
    H.put_picture(run, 1, name="slide-001.png")
    _append_failed_redos(run, 1, 3)
    book = Decisions(run)
    book.open("picture_fix", "picture/slide-001", "Slide 1 still has a problem. What should I do?",
              [{"key": "A", "label": "Use this one", "image": "renders/slide-001.png"},
               {"key": "B", "label": "Try again"},
               {"key": "C", "label": "Let me change the words on this slide"}],
              recommended="A", blocks=["picture/slide-001"])
    book.answer("picture_fix", "picture/slide-001", "A", answered_from="card")
    writers = H.FakeWriters(failing=[1], problems=["Should not be called."])
    unit = H.unit_for(run, 1)
    result, _ = H.run_unit(unit, run, writers.writer_for(unit, 1))
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert writers.calls == [], "the person's yes to keep the best try makes no paid check call"
    doc = json.loads((run / "checks" / "picture-slide-001.json").read_text(encoding="utf-8"))
    assert doc["passed"] is True and doc["accepted_by_person"] is True
    assert doc["picked_for_you"] is False and doc["answer"] == "A"


# --- the timer may pick "Use this one"; it is never a yes to more spending ------------------------------

class _Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 22, 21, 0, 0, tzinfo=timezone(timedelta(hours=-5)))

    def now(self):
        return self.t


def test_the_timer_picks_use_this_one_and_never_spends_more(tmp_path, monkeypatch, quiet_ocr):
    run = H.make_run(tmp_path / "run", slides=1, copies=H.copies_for(1))
    H.put_picture(run, 1)
    _append_failed_redos(run, 1, 3)  # this pass's 2 + 1 re-renders are already done
    clock = _Clock()
    monkeypatch.setattr(picture_check, "_decisions", lambda run_dir: Decisions(run_dir, clock=clock.now))
    writers = H.FakeWriters(failing=[1], problems=["The headline is cut off at the edge."])
    unit = H.unit_for(run, 1)
    box = {}

    def work():
        box["result"], _ = H.run_unit(unit, run, writers.writer_for(unit, 1))

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    F_wait = H.F.wait_for
    F_wait(lambda: picture_check._history(Path(run), "picture/slide-001")
           and picture_check._history(Path(run), "picture/slide-001")[-1]["state"] == "open", limit=20)
    question = picture_check._history(Path(run), "picture/slide-001")[-1]
    assert question["recommended"] == "A" and question["auto_pick_after_seconds"] == 900
    assert question["person_only"] is False
    clock.t += timedelta(seconds=901)
    thread.join(20)
    assert not thread.is_alive()
    assert isinstance(box["result"], unit_api.Done), getattr(box["result"], "reason", box["result"])
    records = picture_check._history(Path(run), "picture/slide-001")
    assert [r["state"] for r in records] == ["open", "picked_for_you"]
    assert records[-1]["answer"] == "A" and records[-1]["answered_by"] == "timer"
    doc = json.loads((run / "checks" / "picture-slide-001.json").read_text(encoding="utf-8"))
    assert doc["passed"] is True and doc["picked_for_you"] is True
    assert doc["accepted_by_person"] is False and doc["note"] == "picked for you"
    assert len(writers.calls) == 1, "the timer's pick makes no new paid call"
    assert len([ln for ln in picture_check.read_lines(run / LEDGER_FILE) if ln.get("redo")]) == 3


# --- Q11/Q12: no typed model id, limit, price, operator path or client name; plain words ----------------

def test_the_lane_source_carries_no_model_id_limit_price_operator_path_or_client_name():
    source = LANE.read_text(encoding="utf-8")
    low = source.lower()
    for token in ("deepseek", "openrouter", "gemini", "claude", "gpt-", "ollama", "opus-chain",
                  "nano-banana", "gpt-image", "happywan", "sunburst", "flare", "2,500", "2500",
                  "64,000", "64000", "0.30", "1.20", "0.005", "/volumes/", "/users/", "trevor",
                  "blackceo"):
        assert token not in low, token
    assert not re.search(r"\$\d", source)
    banned_roots = ("/" + "Volumes/", "/" + "Users/", "/" + "home/", "/" + "tmp/")
    assert not any(root in source for root in banned_roots)


def test_every_line_a_person_reads_from_the_lane_is_plain_and_ends_on_a_next_step():
    tree = ast.parse(LANE.read_text(encoding="utf-8"))
    said = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_fail" and node.args:
            if isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                said.append(node.args[0].value)
    faults = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
              and getattr(n.func, "id", "") == "_send_back" and len(n.args) >= 3]
    assert len(said) >= 6 and faults
    for line in said:
        assert not re.search(r"[0-9_/\\{}%]|\bAPI\b|\bKIE\b|\.json|\.py|https?://", line), line
        assert re.search(r"I will|[Tt]ry again|not ready", line), line

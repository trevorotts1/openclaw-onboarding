"""Universal rules the U28b door code keeps: old-Python parse, no typed model id/limit/price,
no operator path, plain words in what a person reads, no helper agent for prompt writing."""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import fakes as F  # noqa: E402
from runner.doors import claude  # noqa: E402

DOOR = SCRIPTS / "runner" / "doors" / "claude.py"
SOURCE = DOOR.read_text(encoding="utf-8")

# The ids, limits and prices named in spec Part 3 must not be typed into the runner's code (R61).
TYPED_VALUES = ["ds/deepseek-flash", "deepseek-chain", "deepseek/deepseek-v4.1-flash-1214",
                "opus-chain", "deepseek-flash", "deepseek-v4.1-flash", "2500", "64000", "64,000",
                "20128", "0.30", "1.20", "0.15", "0.60"]
PRICE_OR_LIMIT = re.compile(r"\b(100|500|2500|64000)\b")

PLAIN_CODES = re.compile(r"(AF-|P4-|E\d\d\b|U\d\d|pending_external|\btrue\b|\bfalse\b)")


def test_door_code_parses_on_python_39():
    tree = ast.parse(SOURCE, feature_version=(3, 9))
    assert tree is not None and "match " not in SOURCE


def test_door_code_types_no_model_id_limit_or_price():
    for token in TYPED_VALUES:
        assert token not in SOURCE, f"{token} is typed into the door's code"
    assert PRICE_OR_LIMIT.search(SOURCE) is None, "a provider limit or price is typed into the code"
    assert "PRESENTATION_ENGINE" not in SOURCE, "the old-engine switch is read in one place only"


def test_door_code_carries_no_operator_path_and_never_runs_a_helper_agent():
    vol_root = "/Vol" + "umes/"
    user_root = "/Us" + "ers/"
    for banned in (vol_root, user_root, "/tmp", "~/.claude/", "openclaw.json"):
        assert banned not in SOURCE, f"{banned} is typed into the door's code"
    for banned in ("claude -p", "claude --print", "subagent", "--agents"):
        assert banned not in SOURCE.lower()


def test_question_box_tool_name_is_written_down():
    assert claude.QUESTION_BOX_TOOL == "AskUserQuestion"


def _open_decision():
    return {
        "id": "picture_fix", "unit": "picture/slide-014", "run": "run-1", "state": "open",
        "opened_at": "2026-12-22T21:15:04-05:00",
        "question": "Slide 14 keeps spelling 'Blueprint' wrong. What should I do?",
        "choices": [
            {"key": "A", "label": "Use this one, it is close enough",
             "image": "renders/slide-014-try3.png", "recommended": True},
            {"key": "B", "label": "Try again"},
            {"key": "C", "label": "Let me change the words on this slide"},
        ],
        "recommended": "A", "auto_pick_after_seconds": 900, "person_only": False,
        "allow_typed_answer": True, "blocks": ["picture/slide-014"],
        "answer": None, "answered_at": None, "answered_by": None, "answered_from": None,
    }


def test_person_text_has_no_codes_paths_or_model_ids_and_pictures_stay_on_the_page():
    decision = _open_decision()
    text = claude.decision_text(decision, link="https://deck.example.test/d/abc")
    assert "What should I do?" in text
    assert "A. Use this one, it is close enough (recommended)" in text
    assert "Type A, B or C." in text
    assert "https://deck.example.test/d/abc" in text
    assert "renders/" not in text and "slide-014-try3" not in text, "pictures stay on the page"
    assert PLAIN_CODES.search(text) is None
    assert ".json" not in text and ".png" not in text and ".py" not in text

    answered = dict(decision, state="answered", answer="B")
    assert claude.decision_text(answered, link="https://deck.example.test/d/abc") == \
        "Already answered: B."

    notice = claude.notify_message("https://deck.example.test/d/abc")
    assert notice == "Your deck needs you. Tap to answer. https://deck.example.test/d/abc"
    assert PLAIN_CODES.search(notice) is None


def test_notification_command_is_osascript_on_a_mac_notify_send_on_linux_desktop_and_none_without_one():
    mac = claude.notification_command("Your deck needs you. Tap to answer. https://x/d/t", platform="darwin")
    assert mac[0] == "osascript" and mac[1] == "-e"
    assert "display notification" in mac[2] and "https://x/d/t" in mac[2]
    linux = claude.notification_command("hello", platform="linux", which=lambda name: "/usr/bin/notify-send")
    assert linux == ["notify-send", "Signature Presentation", "hello"]
    assert claude.notification_command("hello", platform="linux", which=lambda name: None) is None
    assert claude.notification_command("hello", platform="freebsd") is None


def test_send_notification_never_raises_when_the_notice_program_fails():
    assert claude.send_notification("hello", platform="darwin",
                                    run=lambda *a, **k: (_ for _ in ()).throw(OSError("no osascript"))) is False

    class Done:
        returncode = 0

    calls = []
    assert claude.send_notification("hello", platform="darwin", run=lambda cmd, **kw: calls.append(cmd) or Done())
    assert calls and calls[0][0] == "osascript"


def test_progress_line_reads_the_same_units_json_the_card_and_page_show(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "RUN.json").write_text(json.dumps({"run": "run-1", "title": "Test", "state": "working"}))
    (run_dir / "units.json").write_text(json.dumps({"run": "run-1", "units": {
        "copy/slide-001": {"lane": "deck", "state": "done", "file": "copy/slide-001.json"},
        "copy/slide-002": {"lane": "deck", "state": "done", "file": "copy/slide-002.json"},
        "picture/slide-001": {"lane": "deck", "state": "done", "file": "renders/slide-001.png"},
        "picture/slide-002": {"lane": "deck", "state": "asking", "file": None},
    }}))
    line = claude.progress_line(run_dir)
    assert line == "Building now. Copy 2/2, Pictures 1/2."
    assert PLAIN_CODES.search(line) is None and str(tmp_path) not in line
    (run_dir / "RUN.json").write_text(json.dumps({"run": "run-1", "title": "Test", "state": "done"}))
    assert claude.progress_line(run_dir) == "It is finished. Copy 2/2, Pictures 1/2."
    assert claude.progress_line(tmp_path / "missing") == ""

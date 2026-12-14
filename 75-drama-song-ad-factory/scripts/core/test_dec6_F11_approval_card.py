#!/usr/bin/env python3
"""DEC6 F11 -- one shared approval record for Skill 75: approve in chat or on the card.

Three fixtures against a STUB board (the outbox's own `sender` seam), no
network, no real Command Center:

  a. approving in chat clears the card -- the chat send parks the stage card on
     the same question, and the recorded chat answer releases it;
  b. approving on the card releases the run on the next `next` -- the card's
     answer is read back and handed to the same reply path a chat answer takes;
  c. with the board down the run still completes in chat -- every board call is
     best effort and the approval ask itself is unaffected.

Run: python3 -m pytest -q scripts/core/test_dec6_F11_approval_card.py
Or:  python3 scripts/core/test_dec6_F11_approval_card.py
"""
from __future__ import annotations
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _p in (str(HERE),):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

import approval_send as AS        # noqa: E402


class Board:
    """A stub Command Center: records every call, answers with what it is told."""

    def __init__(self, card_questions=None, down=False):
        self.calls = []
        self.card_questions = card_questions or []
        self.down = down

    def __call__(self, method, path, payload):
        if self.down:
            raise ConnectionRefusedError("stub board is down")
        self.calls.append((method, path, payload))
        if method == "POST" and path == "/api/ad-campaigns":
            return 201, {"parent_id": "epic-1",
                         "stages": [{"slug": "music", "id": "task-music",
                                     "status": "backlog"},
                                    {"slug": "storyboard", "id": "task-sb",
                                     "status": "backlog"}]}
        if method == "GET" and path.startswith("/api/ad-campaigns/"):
            return 200, {"cards": [], "card_questions": self.card_questions}
        if method == "PATCH" and path.startswith("/api/ad-campaigns/"):
            return 200, {"ok": True}
        return 200, {}


def _run(tmp_path, order_id="run-f11", studio=False):
    run = tmp_path / "run"
    (run / "control").mkdir(parents=True)
    if studio:
        (run / "control" / "studio-order.json").write_text(
            json.dumps({"order_id": order_id, "base_url": "http://studio.test"}),
            "utf-8")
    from choice_card.intake_card import delivery_outbox as DO
    DO.save_origin(str(run), DO.origin_record(channel="telegram",
                                              conversation_id="900100200"))
    return str(run)


@pytest.fixture(autouse=True)
def _board_env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CC_WORKSPACE", "ws-f11")
    monkeypatch.setenv("CC_OUTBOX_DIR", str(tmp_path / "outbox"))


@pytest.fixture
def board(monkeypatch):
    """Swap the outbox transport for the stub: the ONE seam production uses."""
    b = Board()
    monkeypatch.setattr("cc_sync.Outbox._http_sender",
                        lambda self, method, path, payload: b(method, path, payload))
    return b


def _moves(board):
    return [(p.get("stage_slug"), p.get("status"), p)
            for m, path, p in board.calls
            if m == "PATCH" and isinstance(p, dict)]


def test_approving_in_chat_parks_the_card_and_then_clears_it(tmp_path, board):
    """(a) the chat ask parks the stage card; the chat answer releases it."""
    run = _run(tmp_path, studio=True)     # a studio order names the campaign id
    sent = AS.send_approval_request(
        run, "song", "Which of these three songs do you want?",
        media=[_file(tmp_path, "s1.mp3")], runner=lambda argv: {"ok": True},
        channel="telegram", target="900100200")
    assert sent["card_parked"] == "ok"

    parked = [m for m in _moves(board) if m[1] == "blocked"]
    assert parked and parked[0][2]["asked_in_chat"] is True
    assert parked[0][2]["ask"].startswith("Which of these three songs")

    assert AS.clear_card(run, "song", evidence="the client picked song 2 in chat") == "ok"
    released = [m for m in _moves(board) if m[1] == "in_progress"]
    assert released and released[-1][0] == "music"


def test_approving_on_the_card_releases_the_run(tmp_path, board, monkeypatch):
    """(b) a card answer is read back and takes the chat answer's reply path."""
    board.card_questions[:] = [{
        "card_id": "task-sb", "stage_slug": "storyboard", "kind": "owner_block",
        "question": "Do you like the pictures?",
        "answer": "go", "answer_source": "board",
        "asked_at": "2026-12-07T01:00:00Z", "answered_at": "2026-12-07T01:05:00Z"}]
    run = _run(tmp_path, studio=True)
    answer = AS.card_answer(run, "storyboard")
    assert answer and answer["value"] == "go"
    assert answer["who"] == "board" and answer["digest"] is None

    # the same read is what `next` consults before it reports a wait
    sys.path.insert(0, str(HERE / "intake_preflight"))
    import factory as F                                    # noqa: PLC0415
    assert F._card_answer(run, "storyboard")["value"] == "go"
    assert F._card_answer(run, "song") is None
    # a stage the client never answered on the card still answers nothing
    assert AS.card_answer(run, "script") is None


def test_with_the_board_down_the_run_still_completes_in_chat(tmp_path, board):
    """(c) every board call is best effort; the chat path is untouched."""
    board.down = True
    run = _run(tmp_path, studio=True)
    sent = AS.send_approval_request(
        run, "song", "Which of these three songs do you want?",
        media=[_file(tmp_path, "s1.mp3")], runner=lambda argv: {"ok": True},
        channel="telegram", target="900100200")
    assert sent["ok"] is True                       # the ask went out
    assert sent["card_parked"].startswith("failed")  # the card did not
    assert AS.clear_card(run, "song").startswith("failed")
    assert AS.card_answer(run, "song") is None      # and no gate opens on it

def test_campaign_create_carries_the_runs_original_requester(tmp_path, board):
    """Z19 B4: the campaign the run creates is bound to the conversation the
    work was asked in -- the create body carries the run's canonical origin
    record (channel + conversation id), so report-back returns to the
    requester the work belongs to."""
    from choice_card.intake_card import delivery_outbox as DO
    run = _run(tmp_path, order_id="run-z19", studio=True)
    origin = DO.resolve_origin(run)
    sent = AS.send_approval_request(
        run, "song", "Which of these three songs do you want?",
        media=[_file(tmp_path, "s2.mp3")], runner=lambda argv: {"ok": True},
        channel="telegram", target="900100200")
    assert sent["card_parked"] == "ok"
    creates = [(path, p) for m, path, p in board.calls
               if m == "POST" and path == "/api/ad-campaigns"]
    assert len(creates) == 1, board.calls
    payload = creates[0][1]
    assert payload["requester_channel"] == origin["channel"], payload
    assert payload["requester_chat_id"] == \
        str(origin["conversation_id"]), payload


def _file(tmp_path, name):
    p = tmp_path / name
    p.write_bytes(b"x")
    return str(p)

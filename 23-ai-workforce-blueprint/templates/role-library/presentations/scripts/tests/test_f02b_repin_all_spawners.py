"""F2b -- the board never dispatches the old engine on a stale pin.

`cc_board._dispatch_engine_if_idle` launches the old engine only on a box that still has it. It
asks the launcher's own `auto_repin_gate` first. This checkout no longer ships that launcher, so
the gate is stood in here; what is proven is what the board does with each answer.
"""
from __future__ import annotations

import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

import cc_board  # noqa: E402
import presentation_job  # noqa: E402


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A box that still has the old engine: its entry beside cc_board, and an unfinished run."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "presentation_job.py").write_text("")
    monkeypatch.setattr(cc_board, "__file__", str(scripts / "cc_board.py"))
    run = tmp_path / "run"
    (run / "working").mkdir(parents=True)
    (run / "state.json").write_text(json.dumps({"schema_version": 1, "job_id": "pj_f02b", "terminal": None}))
    happened = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, *a, **k: happened.append([str(x) for x in argv]))
    return run, happened


def _gate(monkeypatch, happened, answer):
    def auto_repin_gate(run_path, engine_entry, scripts):
        happened.append("gate")
        if isinstance(answer, BaseException):
            raise answer
        return answer

    launcher = types.ModuleType("presentation_job.launcher")
    launcher.auto_repin_gate, launcher.REPIN_AUTOFAIL_CODE = auto_repin_gate, "AF-MANIFEST-REPIN-FAILED"
    monkeypatch.setitem(sys.modules, "presentation_job.launcher", launcher)
    monkeypatch.setattr(presentation_job, "launcher", launcher, raising=False)


def test_g_cc_board_asks_the_gate_before_it_dispatches(box, monkeypatch):
    run, happened = box
    _gate(monkeypatch, happened, None)
    assert cc_board._dispatch_engine_if_idle(run) is None
    assert happened[0] == "gate" and len(happened) == 2 and "--run" in happened[1], happened


def test_h_cc_board_does_not_dispatch_a_corpse(box, monkeypatch, capsys):
    run, happened = box
    _gate(monkeypatch, happened, -11)
    assert cc_board._dispatch_engine_if_idle(run) is None
    assert happened == ["gate"], happened
    assert "AF-MANIFEST-REPIN-FAILED" in capsys.readouterr().err


@pytest.mark.parametrize("boom", [RuntimeError("gate exploded"), SystemExit(7)])
def test_i_cc_board_is_fail_soft_when_the_gate_explodes(box, monkeypatch, boom):
    run, happened = box
    _gate(monkeypatch, happened, boom)
    assert cc_board._dispatch_engine_if_idle(run) is None
    assert happened[0] == "gate" and "--run" in happened[1], happened


def test_j_cc_board_dispatches_on_the_existing_pin_without_the_gate(box, monkeypatch):
    run, happened = box
    monkeypatch.setitem(sys.modules, "presentation_job.launcher", None)
    assert cc_board._dispatch_engine_if_idle(run) is None
    assert len(happened) == 1 and "--run" in happened[0], happened


def test_a_parked_run_is_left_to_the_old_engine_where_it_still_exists(box, monkeypatch):
    run, happened = box
    _gate(monkeypatch, happened, None)
    (run / "state.json").write_text(json.dumps({"job_id": "pj_f02b", "terminal": "BLOCKED"}))
    assert cc_board._dispatch_engine_if_idle(run) is None
    assert happened == []

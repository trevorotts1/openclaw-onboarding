"""Z17 D1/D4 closure: decision survives an ordinary engine save; one carrier."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SCRIPTS = _HERE.parent
sys.path.insert(0, str(_SCRIPTS))

from presentation_job import persona, persona_decision as pd  # noqa: E402
from presentation_job.state import StateStore  # noqa: E402


def _run_dir(tmp_path: Path) -> Path:
    rd = tmp_path / "run"
    rd.mkdir()
    (rd / "state.json").write_text(json.dumps({
        "schema_version": 1, "job_id": "pj-z17", "phases": [{"id": "P4-COPY"}],
        "events": [], "heartbeat": {},
    }), encoding="utf-8")
    return rd


def test_engine_stamp_survives_next_save(tmp_path):
    """D1: stamp via engine-shaped write, then one ordinary save keeps it."""
    rd = _run_dir(tmp_path)
    bundle = persona.resolve_for_phase.__wrapped__ if hasattr(
        persona.resolve_for_phase, "__wrapped__") else None
    # Flag-off resolution returns the legacy marker bundle (real seam path).
    os.environ["SKILL51_BLEND_GOVERNS"] = "0"
    try:
        resolved = persona.resolve_for_phase(rd, "P4-COPY")
    finally:
        os.environ.pop("SKILL51_BLEND_GOVERNS", None)
    assert isinstance(resolved, dict)
    decision = pd.build(resolved, phase="P4-COPY", executor="",
                        executor_source="unrecorded", source="absent")
    store = StateStore(rd)
    state = store.load()
    ps = [p for p in state["phases"] if p["id"] == "P4-COPY"][0]
    ps["persona_bundle"] = resolved
    ps["persona_decision"] = decision
    store.save(state)
    again = StateStore(rd).load()  # one ordinary engine save round-trip
    again_ps = [p for p in again["phases"] if p["id"] == "P4-COPY"][0]
    assert again_ps["persona_decision"]["decision_id"] == decision["decision_id"]
    assert again_ps["persona_bundle"] == resolved


def test_persona_module_no_longer_writes_decision_itself():
    src = (_SCRIPTS / "presentation_job" / "persona.py").read_text(encoding="utf-8")
    assert 'ps["persona_decision"]' not in src
    assert 'ps["persona_bundle"]' not in src


def test_cc_board_sends_structured_key_not_description_text(tmp_path, monkeypatch):
    """D4: payload carries persona_decision key; description has no copy."""
    import cc_board

    captured = {}

    def fake_request(method, url, payload, cfg):
        captured["payload"] = payload
        return 201, {"task_id": "task-1", "deduped": False}

    monkeypatch.setattr(cc_board, "_request", fake_request)
    decision = {"decision_id": "pd-x", "voice": "v1", "digest": "d" * 64,
                "source": "local", "executor": "e1"}
    env = {"COMMAND_CENTER_URL": "http://cc.test", "MC_API_TOKEN": "t",
           "WEBHOOK_SECRET": "s"}
    td = cc_board.ingest_deck_task(tmp_path, "deck-slug", "Title", "Body",
                                   env=env, persona_decision=decision)
    assert td == "task-1"
    assert captured["payload"]["persona_decision"] == decision
    assert "Persona decision:" not in captured["payload"]["description"]

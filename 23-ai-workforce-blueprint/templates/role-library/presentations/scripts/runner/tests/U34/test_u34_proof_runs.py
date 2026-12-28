"""U34: the six-test-deck proof tool (tools/proof_runs.py) against fake providers on this computer's loopback.

No test here reaches a real provider or spends money: the live price read is a plain number, and
the six decks are run by a fake `run_one` handed to run_after_go. The gate is the real
test_decks_go decision in a real proof run folder.
"""
import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
RUN_DIR = HERE.parents[1]
SCRIPT = RUN_DIR / "tools" / "proof_runs.py"
OPERATOR = "the-operator-box"

sys.path[:0] = [str(SCRIPTS), str(HERE)]

from runner import decisions as decisions_module  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402

def load_tool():
    spec = importlib.util.spec_from_file_location("proof_runs", SCRIPT)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool

@pytest.fixture
def tool(tmp_path):
    t = load_tool()
    (tmp_path / "settings.json").write_text(json.dumps({"operator_box_id": OPERATOR}))
    t.SETTINGS = tmp_path / "settings.json"
    return t

def fake_price():
    return {"dollars": 0.09635}

# --- U34-AT74 -----------------------------------------------------------------------------------

def test_at74_any_other_box_gets_the_exact_line_and_nothing_is_called(tmp_path, monkeypatch, capsys):
    """The real program, as its own process: this computer is not the box the settings names."""
    (tmp_path / "s.json").write_text(json.dumps({"operator_box_id": "some-other-box"}))
    for arguments in (["--settings", str(tmp_path / "s.json"), "--price", "--proof-dir", str(tmp_path)],
                      ["--settings", str(tmp_path / "s.json")], []):
        done = subprocess.run([sys.executable, "-B", str(SCRIPT), *arguments],
                              capture_output=True, text=True, timeout=60)
        assert done.stdout == "Proof runs only on the operator box.\n"
        assert done.returncode == 2

def test_at74_a_computer_with_no_readable_id_is_never_the_operator_box(tool, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(tool, "box_id", lambda: "")
    assert tool.main(["--settings", str(tmp_path / "settings.json"), "--price",
                      "--proof-dir", str(tmp_path / "proof")]) == 2
    assert capsys.readouterr().out == "Proof runs only on the operator box.\n"
    assert not (tmp_path / "proof").exists()

# --- U34-AT51 -----------------------------------------------------------------------------------

def test_at51_price_shown_first_then_the_owner_go_gates_every_deck(tool, tmp_path):
    proof, results = tmp_path / "proof", tmp_path / "proof-six-decks.json"
    doc = tool.show_price(proof, results, reader=fake_price)
    assert doc["price_line"].startswith("The six test decks will cost about $")
    assert doc["price_shown_at"] and doc["go_at"] is None
    book = decisions_module.Decisions(proof)
    rec = book.get("test_decks_go", "run")
    assert rec["state"] == "open" and rec["person_only"] is True
    assert rec["auto_pick_after_seconds"] is None and rec["recommended"] == "A"
    assert doc["price_line"].rstrip(".") in rec["question"]

    # price shown, no go: zero decks start, even an hour later
    called = []
    out = tool.run_after_go(proof, tmp_path / "runs", results, run_one=lambda s, d: called.append(s) or {})
    assert out == {"started": False, "go_at": None, "runs": [],
                   "reason": "The owner has not said go to test_decks_go yet, so no deck was started."}
    assert called == []
    assert book.tick(now=datetime.now(timezone.utc).replace(year=2030)) == []
    assert book.get("test_decks_go", "run")["state"] == "open"

    # the timer never answers it: still no go after the tick
    assert tool.go_time(proof) is None

def test_at51_answering_not_yet_is_not_a_go(tool, tmp_path):
    proof, results = tmp_path / "proof", tmp_path / "proof-six-decks.json"
    tool.show_price(proof, results, reader=fake_price)
    decisions_module.Decisions(proof).answer("test_decks_go", "run", "B", answered_from="chat")
    assert tool.go_time(proof) is None
    called = []
    out = tool.run_after_go(proof, tmp_path / "runs", results, run_one=lambda s, d: called.append(s) or {})
    assert out["started"] is False and called == []

def test_at51_after_the_go_six_rows_are_written_and_the_file_opens_with_the_go(tool, tmp_path):
    proof, results = tmp_path / "proof", tmp_path / "proof-six-decks.json"
    tool.show_price(proof, results, reader=fake_price)
    answered = decisions_module.Decisions(proof).answer("test_decks_go", "run", "A", answered_from="chat")
    called = []

    def fake_run(spec, run_dir):
        called.append(spec["run"])
        return {"deliverables": [{"path": "delivery/%s.pptx" % spec["run"], "bytes": 1234}],
                "wall_time_seconds": 60.5, "cost_usd": 1.0, "restarts": 0, "decisions": 0,
                "top_width": 10, "peak_memory_bytes": 200, "checks_failed": 0,
                "signature": "opus-chain", "router_highest_clean_width": 10,
                "balance_at_start": 5.0, "not_enough_money_replies": 0}

    out = tool.run_after_go(proof, tmp_path / "runs", results, run_one=fake_run)
    assert out["started"] is True and out["go_at"] == answered["answered_at"]
    saved = json.loads(results.read_text())
    assert saved["go_at"] == answered["answered_at"]
    assert saved["price_line"].startswith("The six test decks will cost about $")
    assert [row["run"] for row in saved["runs"]] == [spec["run"] for spec in tool.SIX]
    assert len(saved["runs"]) == 6 and len(called) == 6
    for row in saved["runs"]:
        assert row["deliverables"] and row["passed"] is True
        assert row["wall_time_seconds"] == 60.5 and row["target_seconds"] == 3600
        assert row["top_width"] == 10 and row["peak_memory_bytes"] == 200
        assert row["cost_usd"] == 1.0 and row["cost_guess_usd"] is not None
    assert sum(1 for row in saved["runs"] if row["openrouter_only"]) == 1
    assert all("router_highest_clean_width" in row for row in saved["runs"] if row["door"] == "claude-nine")

def test_at44_a_row_missing_a_deliverable_or_signature_fails(tool):
    spec = tool.SIX[0]
    good = {"deliverables": [{"path": "delivery/deck.pptx", "bytes": 1}], "checks_failed": 0,
            "signature": "opus-chain"}
    assert tool.row_passed(tool.row_for(spec, good)) is True
    assert tool.row_passed(tool.row_for(spec, {**good, "deliverables": []})) is False
    assert tool.row_passed(tool.row_for(spec, {**good, "signature": None})) is False
    assert tool.row_passed(tool.row_for(spec, {**good, "checks_failed": 1})) is False

# --- the six runs --------------------------------------------------------------------------------

def test_the_six_runs_are_ten_forty_hundred_two_doors_and_one_openrouter_only(tool):
    six = tool.SIX
    assert [s["slides"] for s in six] == [10, 10, 40, 40, 100, 100]
    assert [s["door"] for s in six].count("openclaw") == 3
    assert [s["door"] for s in six].count("claude-nine") == 3
    assert all(s["mode"] == "ultra" for s in six)
    assert [s["run"] for s in six if s["openrouter_only"]] == ["signature-100-claude-nine"]

def test_price_of_six_sums_the_live_price_into_one_line(tool):
    p = tool.price_of_six(fake_price)
    assert p["total_usd"] == pytest.approx(sum(p["per_run"].values()), abs=1e-4)
    assert len(p["per_run"]) == 6 and p["live"] is True
    assert p["price_line"] == "The six test decks will cost about $%.2f." % p["total_usd"]
    assert tool.go_question(p["price_line"]) == "The six test decks will cost about $%.2f. Go?" % p["total_usd"]

def test_make_run_folder_is_made_once_and_keeps_the_answers(tool, tmp_path):
    spec = tool.SIX[0]
    root = tool.make_run_folder(spec, tmp_path / "runs" / spec["run"])
    first = (root / "RUN.json").read_text()
    again = tool.make_run_folder(spec, tmp_path / "runs" / spec["run"])
    assert again == root and (root / "RUN.json").read_text() == first
    assert json.loads(first)["mode"] == "ultra" and json.loads(first)["deliverables"] == []

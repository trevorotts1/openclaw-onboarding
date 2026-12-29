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
import types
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
    # The selling deck is the plan lane's own count for its talk length (30 min -> 45, the floor
    # from 20 to 45 min), so the price and the real plan build the same deck.
    assert [s["slides"] for s in six] == [10, 10, 45, 45, 100, 100]
    assert [s["door"] for s in six].count("openclaw") == 3
    assert [s["door"] for s in six].count("claude-nine") == 3
    assert all(s["mode"] == "ultra" for s in six)
    assert [s["run"] for s in six if s["openrouter_only"]] == ["signature-100-claude-nine"]
    for spec in six:
        # the slide count the row prints IS the count the plan lane builds for its minutes
        assert spec["slides"] == tool.interview_helpers.plan_counts(tool.answers_for(spec)).slides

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

# --- the real-run ledger shapes (the L22b run-real ledger, 2026-12-28) ---------------------------

def _ledger(root, lines):
    (root / "ledger.jsonl").write_text("\n".join(json.dumps(line) for line in lines) + "\n")

def _done(t, unit, credits=0.0, dollars=0.0, **extra):
    return {"t": t, "lane": "deck", "unit": unit, "event": "done", "rung": 1,
            "file": "renders/x", "credits": credits, "dollars": dollars, **extra}

def test_a_check_that_failed_then_passed_is_not_an_open_check_failure(tool, tmp_path):
    """Real ledger: copy_check/slide-001 failed 6 tries, then ended done; no check was left open."""
    root = tmp_path / "run"
    root.mkdir()
    _ledger(root, [
        {"t": "2026-12-28T14:31:27-05:00", "lane": "deck", "unit": "copy_check/slide-001", "event": "failed",
         "rung": 1, "reason": "x", "credits": 0.0, "dollars": 0.0, "tag": "a"},
        {"t": "2026-12-28T14:43:32-05:00", "lane": "deck", "unit": "copy_check/slide-001", "event": "done",
         "rung": 1, "file": "checks/copy-slide-001.json", "credits": 0.0, "dollars": 0.0},
        {"t": "2026-12-28T14:46:57-05:00", "lane": "deck", "unit": "picture_check/slide-001", "event": "done",
         "rung": 1, "file": "checks/picture-slide-001.json", "credits": 0.0, "dollars": 0.0},
        # a slide whose picture check is still being worked on is the one OPEN check failure
        {"t": "2026-12-28T15:09:36-05:00", "lane": "deck", "unit": "picture_check/slide-008", "event": "started", "rung": 1},
        {"t": "2026-12-28T15:09:37-05:00", "lane": "deck", "unit": "picture_check/slide-008", "event": "failed",
         "rung": 1, "reason": "x", "redo": "picture/slide-008", "credits": 0.0, "dollars": 0.0},
        {"t": "2026-12-28T15:11:36-05:00", "lane": "deck", "unit": "picture_check/slide-008", "event": "started", "rung": 1},
    ])
    facts = tool.facts_from_run(root, {"slides": 10})
    assert facts["checks_failed"] == 1

def test_a_checkout_page_is_not_a_check_unit(tool, tmp_path):
    root = tmp_path / "run"
    root.mkdir()
    _ledger(root, [
        {"t": "2026-12-28T15:09:37-05:00", "lane": "checkout_page", "unit": "page/checkout", "event": "failed",
         "rung": 1, "reason": "x", "credits": 0.0, "dollars": 0.0},
    ])
    assert tool.facts_from_run(root, {"slides": 10})["checks_failed"] == 0

def test_cost_sums_credits_at_the_runs_credit_rate_and_dollars_apart(tool, tmp_path):
    """Real ledger: picture done lines carry credits 11.16 with dollars 0.0; cost is not None."""
    root = tmp_path / "run"
    (root / "plan").mkdir(parents=True)
    (root / "plan" / "cost.json").write_text(json.dumps({"guess": 1.55, "usd_per_credit": 0.005, "line": ""}))
    _ledger(root, [
        _done("2026-12-28T14:46:10-05:00", "picture/slide-001", credits=11.16, dollars=0.0),
        _done("2026-12-28T14:46:57-05:00", "voice/slide-001", credits=0.0, dollars=0.25),
    ])
    facts = tool.facts_from_run(root, {"slides": 10})
    assert facts["cost_usd"] == pytest.approx(11.16 * 0.005 + 0.25, abs=1e-6)
    assert facts["credits_per_slide"] == pytest.approx(11.16 / 10, abs=1e-4)

def test_picture_seconds_are_keyed_by_the_submitted_model_and_voice_by_submitting(tool, tmp_path):
    root = tmp_path / "run"
    root.mkdir()
    _ledger(root, [
        {"t": "2026-12-28T14:45:27-05:00", "lane": "deck", "unit": "picture/slide-001", "event": "submitting",
         "rung": 1, "tag": "t1", "model": "gpt-image-2-6/sunburst-text-to-image"},
        {"t": "2026-12-28T14:45:27-05:00", "lane": "deck", "unit": "picture/slide-001", "event": "submitted",
         "rung": 1, "tag": "t1", "task_id": "k1", "model": "gpt-image-2-6/sunburst-text-to-image"},
        _done("2026-12-28T14:46:10-05:00", "picture/slide-001", credits=11.16),
        {"t": "2026-12-28T14:50:00-05:00", "lane": "speech", "unit": "voice/slide-001", "event": "submitting",
         "rung": 1, "tag": "t2"},
        _done("2026-12-28T14:50:07-05:00", "voice/slide-001", dollars=0.1),
    ])
    facts = tool.facts_from_run(root, {"slides": 10})
    assert facts["kie_seconds_per_picture"] == {"gpt-image-2-6/sunburst-text-to-image": 43.0}
    assert facts["voice_seconds_per_slide"] == 7.0

def test_openrouter_balance_reads_credits_minus_usage_without_needing_a_key(tool):
    class Reply:
        def __init__(self, body):
            self.body = json.dumps(body).encode()
        def read(self):
            return self.body
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False
    seen = []
    def opener(req, timeout=15):
        seen.append(req.full_url)
        return Reply({"data": {"total_credits": 30.0, "total_usage": 2.6567}})
    assert tool.openrouter_balance("sk-fake", opener=opener) == 27.3433
    assert seen == ["https://openrouter.ai/api/v1/credits"]
    assert tool.openrouter_balance("", opener=opener) is None      # no key, no call
    assert tool.openrouter_balance("sk-fake", opener=lambda *a, **k: (_ for _ in ()).throw(OSError())) is None

def test_not_enough_money_wrap_counts_the_402_replies_of_the_openrouter_only_row(tool):
    class Boom(Exception):
        code = 402
    class Inner:
        calls = 0
        def open(self, request, timeout=None):
            Inner.calls += 1
            if Inner.calls <= 2:
                raise Boom()
            return "stream"
    wrapped = tool._NotEnoughMoney(Inner())
    for _ in range(3):
        try:
            wrapped.open({})
        except Boom:
            pass
    assert wrapped.count == 2
    spec = tool.SIX[-1]
    row = tool.row_for(spec, {"deliverables": [{"path": "delivery/deck.pptx", "bytes": 1}],
                             "signature": "opus-chain", "balance_at_start": 27.34,
                             "not_enough_money_replies": wrapped.count})
    assert row["openrouter_only"] is True and row["balance_at_start"] == 27.34
    assert row["not_enough_money_replies"] == 2

def test_router_token_comes_from_the_hosts_own_key_helper_and_is_never_logged(tool, tmp_path, monkeypatch):
    helper = tmp_path / "key-helper.sh"
    helper.write_text("#!/bin/sh\necho fake-router-token\n")
    helper.chmod(0o700)
    settings = tmp_path / ".claude-nine" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"apiKeyHelper": str(helper)}))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.delenv("NINEROUTER_API_KEY", raising=False)
    assert tool.router_token() == "fake-router-token"

def test_openclaw_door_box_ignores_a_claude_nine_loopback_env(tool, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:20128/v1")
    monkeypatch.setenv("PRESENTATION_HOST", "claude-nine")
    box = tool._openclaw_door_box()
    assert box.kind == "openclaw"

# --- writer spend: the guard's total is the run total ---------------------------------------------

def test_guard_cost_adds_writer_spend_once_to_the_runs_ledger_total(tool, tmp_path):
    """The ledger's done/failed dollars omit writer usage; MoneyGuard holds both, so the run total is its spend."""
    from runner.money import MoneyGuard
    from runner.runner import Runner
    from runner.unit_api import Answer, Unit

    run_dir = tmp_path / "run"
    RunFolder.create(run_dir, run="run-1", title="Test run", asked=["deck"])

    class Room:
        def room(self, in_flight):
            return 100
        def heavy_fits(self, kind, in_flight):
            return True

    class FakeWriter:
        money = None

        def write(self, shared, own, pictures=()):
            self.money.record(dollars=0.09)  # writer usage: guard only, not a ledger line
            return Answer("the words")

    unit = Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json",
                lambda given: given.save(given.writer.write("shared", "own").text, dollars=0.25))
    guard = MoneyGuard(10.0)
    runner = Runner(run_dir, modules=[types.SimpleNamespace(AFTER=(), units=lambda r, a: [unit])],
                    writer=FakeWriter(), provider_limit=10, safe_width=Room(), money=guard,
                    tick_seconds=0.01, idle_seconds=0.05)
    runner.run()
    facts = tool.facts_from_run(run_dir, {"slides": 1})
    assert facts["cost_usd"] == pytest.approx(0.25, abs=1e-9)   # ledger alone misses the writer spend
    total = tool.with_guard_cost(facts, guard)["cost_usd"]
    assert total == pytest.approx(0.34, abs=1e-9)               # 0.25 ledger + 0.09 writer, counted once
    assert guard.spend == pytest.approx(0.34, abs=1e-9)

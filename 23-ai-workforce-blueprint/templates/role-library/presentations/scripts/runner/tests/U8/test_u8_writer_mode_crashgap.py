"""Mode mapping (one place) and the R5 crash gap for writer calls.

Spec (Presentation-Dept.spec.md): modes are Ultra / Standard / Saver (lines 199,
768-778); R5 (line 165) writes intent before any paid call; R6 (line 171) allows
the crash-gap repeat, counted and capped at one per crash. A run recorded as
Economy (the value behind the plan screen's "Saver" label) uses the writer's
Standard mode (DECISIONS.md 2026-12-24 ECONOMY RULING): old Economy is
DeepSeek's cheap flash at width 100 (model_router.py), which is Standard;
Saver is Ollama Cloud at width 3, another provider.
"""
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE)]

import harness as H  # noqa: E402
from runner import writer_client as wc  # noqa: E402
from runner.ledger import Ledger, read_lines  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.unit_api import Unit  # noqa: E402


@pytest.mark.parametrize("recorded,want", [
    ("ultra", "ultra"), ("Ultra", "ultra"), ("ULTRA", "ultra"),
    ("standard", "standard"), ("Standard", "standard"),
    ("saver", "saver"), ("Saver", "saver"),
    ("economy", "standard"), ("Economy", "standard"), ("ECONOMY", "standard"),
    (None, "ultra"), ("", "ultra"),  # no recorded choice: the spec default
])
def test_writer_mode_mapping(recorded, want):
    assert wc.writer_mode(recorded) == want


def test_economy_is_standard_not_saver():
    # Old Economy: DeepSeek cheap flash, ceiling 100 (model_router.py). Writer
    # Standard: flash-first bulk pick, standard_cap 100 (providers.yaml).
    # Saver would be Ollama-only at width 3: a different provider entirely.
    client = H.make_client(H.box_deepseek_only(), mode="Economy")
    assert client.mode == "standard"
    assert client.picks()["bulk"].provider == "deepseek"
    assert "flash" in client.picks()["bulk"].model
    assert client.settings.standard_cap == 100
    assert wc.ProviderWidth(None, client.settings, client.mode).cap == 100


@pytest.mark.parametrize("recorded", ["turbo", "fastest"])
def test_unknown_or_unmapped_mode_is_refused_never_ultra(recorded):
    with pytest.raises(ValueError):
        wc.writer_mode(recorded)
    with pytest.raises(ValueError):
        H.make_client(H.box_deepseek_only(), mode=recorded)


def _killed_run(tmp_path):
    run_dir = tmp_path / "run"
    RunFolder.create(run_dir, run="run-1", title="Test run", asked=["deck"])
    ledger = Ledger(run_dir)
    ledger.declare("deck", "copy/slide-001")
    ledger.send("started", "deck", "copy/slide-001", rung=1).result()
    ledger.send("submitting", "deck", "copy/slide-001", rung=1, tag="old-tag",
                model="deepseek-flash").result()
    ledger.close()  # the hard kill: intent on disk, no answer, no done
    return run_dir


def _restarted_client(run_dir, tmp_path, name):
    ledger = Ledger(run_dir)
    ledger.recover()
    client = H.make_client(H.box_deepseek_only(), counter_dir=str(tmp_path / name))
    client.sink = ledger.send
    return ledger, client


def _write(client):
    unit = Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json",
                lambda given: given.save("x"))
    return client.writer_for(unit, 1).write("shared", "own")


def _lines(run_dir, event):
    return [l for l in read_lines(run_dir / "ledger.jsonl") if l["event"] == event]


def test_writer_repeat_after_hard_kill_is_counted_once_per_crash(tmp_path):
    run_dir = _killed_run(tmp_path)
    ledger, client = _restarted_client(run_dir, tmp_path, "ctr1")
    _write(client)
    # Same process again (a normal retry): no second count for this crash.
    _write(client)
    doubles = _lines(run_dir, "possible_double_pay")
    assert len(doubles) == 1 and doubles[0]["tag"] == "old-tag"
    assert len(_lines(run_dir, "submitting")) == 3  # killed call + two counted tries
    ledger.close()

    # A second hard kill during the next call: one more count, one per crash.
    ledger2, client2 = _restarted_client(run_dir, tmp_path, "ctr2")
    _write(client2)
    doubles = _lines(run_dir, "possible_double_pay")
    assert len(doubles) == 2
    ledger2.close()

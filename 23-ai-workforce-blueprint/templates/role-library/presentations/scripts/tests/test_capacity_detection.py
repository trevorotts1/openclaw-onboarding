#!/usr/bin/env python3
"""test_capacity_detection.py -- unit u07: client-capacity detection + its teeth.

Locks the four things that make capacity a GATE instead of an advisory print:

  1. the cap table maps (provider, plan) onto the right number, and every
     unknown collapses to DEFAULT_CONSERVATIVE = 3 -- never upward;
  2. detection order a -> b -> c -> d -> e, first hit wins, with a loud
     UNDETERMINED when nothing is found;
  3. wave width is min(ready phases, measured available) -- a probe of 3 over
     five independent phases yields waves of 3 then 2, and a probe of 10 yields
     one wave of 5 (the mutation proof: change the probe, the plan changes);
  4. the dispatch path REFUSES (non-zero, nothing spawned) when the probe
     cannot produce a number.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from presentation_job import capacity  # noqa: E402
from presentation_job import execution_plan  # noqa: E402


# ---------------------------------------------------------------------------
# 1. The cap table
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("provider,plan,expected", [
    ("ollama-cloud", "$20/month", 3),
    # 8, not 10: operator ruling 2026-09-04 deliberately leaves the client 2
    # free agent slots so a presentation build never starves whatever else
    # they are running on the same seat.
    ("ollama-cloud", "$100/month", 8),
])
def test_cap_table_exact(provider, plan, expected):
    assert capacity.CAP_TABLE[(provider, plan)] == expected


def test_cap_table_has_ollama_rows_only():
    """Owner ruling 2026-10-15 (doctrine wins): deepseek-direct is a
    bring-your-own-key exemption again -- it has NO provider cap, so it
    carries no CAP_TABLE row. The structural cap table is ollama-cloud
    ONLY: the fix/capacity-uncap-byok premise, which the 2026-09-04 ruling
    had replaced and the 2026-10-15 ruling restored.

    Renamed from test_cap_table_has_ollama_and_deepseek_rows, whose
    premise the 2026-10-15 ruling replaced."""
    providers_on_table = {p for p, _plan in capacity.CAP_TABLE}
    assert providers_on_table == {"ollama-cloud"}
    assert "openrouter" not in providers_on_table
    assert "deepseek-direct" not in providers_on_table


def test_no_cap_providers_doctrine():
    """Owner ruling 2026-10-15: deepseek-direct is BACK in NO_CAP_PROVIDERS
    beside openrouter, under the original fix/capacity-uncap-byok doctrine
    ('do not limit someone who brought their own capacity'). The 2026-09-04
    ruling that moved it onto the cap table is reversed: neither provider
    has an observable structural ceiling this module may enforce."""
    assert capacity.NO_CAP_PROVIDERS == frozenset(
        {capacity.PROVIDER_OPENROUTER, capacity.PROVIDER_DEEPSEEK_DIRECT})
    assert capacity.PROVIDER_OPENROUTER in capacity.NO_CAP_PROVIDERS
    assert capacity.PROVIDER_DEEPSEEK_DIRECT in capacity.NO_CAP_PROVIDERS
    assert capacity.PROVIDER_OLLAMA_CLOUD not in capacity.NO_CAP_PROVIDERS


def test_default_conservative_is_three():
    assert capacity.DEFAULT_CONSERVATIVE == 3


@pytest.mark.parametrize("raw,expected", [
    ("ollama-cloud", "ollama-cloud"),
    ("Ollama Cloud", "ollama-cloud"),
    ("deepseek", "deepseek-direct"),
    ("ds-max", "deepseek-direct"),
    ("ollama-local", None),      # local Ollama buys no plan
    ("openrouter", "openrouter"),
    ("OpenRouter", "openrouter"),
    ("open-router", "openrouter"),
    ("", None),
    (None, None),
    ("some-random-unknown-llm", None),
])
def test_normalize_provider_never_guesses(raw, expected):
    assert capacity.normalize_provider(raw) == expected


@pytest.mark.parametrize("raw,provider,expected", [
    ("$20", "ollama-cloud", "$20/month"),
    ("20/month", "ollama-cloud", "$20/month"),
    ("$100/month", "ollama-cloud", "$100/month"),
    ("v4 Pro", "deepseek-direct", "v4-pro"),
    ("v4-flash", "deepseek-direct", "v4-flash"),
    ("enterprise", "ollama-cloud", None),
])
def test_normalize_plan(raw, provider, expected):
    assert capacity.normalize_plan(raw, provider) == expected


# ---------------------------------------------------------------------------
# 2. Detection order
# ---------------------------------------------------------------------------
def _isolate(monkeypatch, tmp_path):
    """No 9Router db, no OpenClaw config, no harness settings -- steps b and c
    are structurally unreachable so a test can assert on a and e alone."""
    monkeypatch.setattr(capacity, "NINEROUTER_DB", tmp_path / "absent.sqlite")
    monkeypatch.setattr(capacity, "OPENCLAW_CONFIG", tmp_path / "absent.json")
    monkeypatch.setattr(capacity, "HARNESS_SETTINGS_CANDIDATES",
                        (tmp_path / "absent-settings.json",))


def test_step_a_declared_override_wins(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / capacity.OVERRIDE_FILENAME).write_text(
        json.dumps({"provider": "ollama-cloud", "plan": "$20/month"}), encoding="utf-8")
    result = capacity.probe(cfg)
    assert result["status"] == capacity.STATUS_MEASURED
    assert result["detection_source"] == capacity.SOURCE_OVERRIDE
    assert result["available"] == 3


def test_step_a_deepseek_flash_no_declared_number_is_unbounded(
        monkeypatch, tmp_path):
    """Owner ruling 2026-10-15: deepseek-direct is a NO_CAP_PROVIDERS entry
    again -- it has NO provider cap. The v4-flash tier label in the record
    is metadata; with no declared max_concurrent this resolves MEASURED /
    UNBOUNDED, never a table number.

    This is the test's original fix/capacity-uncap-byok name and premise,
    restored: the 2026-09-04 ruling renamed it to
    test_step_a_deepseek_flash_no_declared_number_is_measured_at_cap_table
    when deepseek-direct stood on the cap table at 2500."""
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / capacity.OVERRIDE_FILENAME).write_text(
        json.dumps({"provider": "deepseek-direct", "plan": "v4-flash"}), encoding="utf-8")
    result = capacity.probe(cfg)
    assert result["status"] == capacity.STATUS_MEASURED
    assert capacity.is_unbounded(result["available"])
    assert capacity.is_unbounded(capacity.available_or_none(result))


def test_step_a_deepseek_pro_no_declared_number_is_unbounded(
        monkeypatch, tmp_path):
    """Same doctrine as the Flash case above: the Pro tier label changes
    nothing, because there is no ceiling for it to change."""
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / capacity.OVERRIDE_FILENAME).write_text(
        json.dumps({"provider": "deepseek-direct", "plan": "v4-pro"}), encoding="utf-8")
    result = capacity.probe(cfg)
    assert result["status"] == capacity.STATUS_MEASURED
    assert capacity.is_unbounded(result["available"])
    assert capacity.is_unbounded(capacity.available_or_none(result))


def test_step_a_deepseek_flash_over_declaration_is_a_self_throttle(
        monkeypatch, tmp_path):
    """Owner ruling 2026-10-15: deepseek-direct is a NO_CAP_PROVIDERS entry,
    so a declared max_concurrent is the operator's own self-throttle and is
    honoured VERBATIM -- there is no table row to clamp it against (the
    ollama-cloud clamp in test_declared_max_concurrent_never_raises_the_table
    is the cap-table behaviour, and it does not apply here).

    Replaces test_step_a_deepseek_flash_over_declaration_clamps_to_cap_table
    (2026-09-04 coverage), whose clamp premise the 2026-10-15 ruling
    retired."""
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / capacity.OVERRIDE_FILENAME).write_text(
        json.dumps({"provider": "deepseek-direct", "plan": "v4-flash",
                    "max_concurrent": 9999}), encoding="utf-8")
    result = capacity.probe(cfg)
    assert result["status"] == capacity.STATUS_MEASURED
    assert result["available"] == 9999


def test_step_a_deepseek_pro_over_declaration_is_a_self_throttle(
        monkeypatch, tmp_path):
    """The Pro tier label's equivalent of the Flash self-throttle above."""
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / capacity.OVERRIDE_FILENAME).write_text(
        json.dumps({"provider": "deepseek-direct", "plan": "v4-pro",
                    "max_concurrent": 9999}), encoding="utf-8")
    result = capacity.probe(cfg)
    assert result["status"] == capacity.STATUS_MEASURED
    assert result["available"] == 9999


def test_step_a_openrouter_no_declared_number_is_unbounded(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / capacity.OVERRIDE_FILENAME).write_text(
        json.dumps({"provider": "openrouter"}), encoding="utf-8")
    result = capacity.probe(cfg)
    assert result["status"] == capacity.STATUS_MEASURED
    assert capacity.is_unbounded(result["available"])


def test_step_a_deepseek_declared_100_is_measured_at_100(monkeypatch, tmp_path):
    """ACCEPTANCE: deepseek-direct declaring 100 -> available 100, status
    MEASURED, dispatch proceeds (the operator's own capacity declaration for
    this run -- self-throttling is always honoured, verbatim, never clamped)."""
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / capacity.OVERRIDE_FILENAME).write_text(
        json.dumps({"provider": "deepseek-direct", "plan": "v4-flash",
                    "max_concurrent": 100}), encoding="utf-8")
    result = capacity.probe(cfg)
    assert result["status"] == capacity.STATUS_MEASURED
    assert result["available"] == 100
    assert capacity.available_or_none(result) == 100


def test_step_a_deepseek_unknown_plan_never_parks(monkeypatch, tmp_path):
    """Owner ruling 2026-10-15: deepseek-direct is a NO_CAP_PROVIDERS entry,
    so there is no plan to know and no interview to PARK behind -- a
    declared max_concurrent is honoured verbatim as a self-throttle, the
    original fix/capacity-uncap-byok premise of this scenario (then named
    test_step_a_deepseek_declared_number_never_clamped). The 2026-09-04
    interval asserted PARK here (test_step_a_deepseek_unknown_plan_parks_
    not_clamped); the ollama-cloud PARK case lives on in
    test_declared_max_concurrent_cannot_bypass_park_via_ordering."""
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / capacity.OVERRIDE_FILENAME).write_text(
        json.dumps({"provider": "deepseek-direct", "max_concurrent": 9000}),
        encoding="utf-8")
    result = capacity.probe(cfg)
    assert result["status"] == capacity.STATUS_MEASURED
    assert result["available"] == 9000
    assert capacity.available_or_none(result) == 9000
    assert result["autofail_code"] is None
    assert result["interview_question"] is None


def test_interview_question_deepseek_names_no_cap_rows():
    """Owner ruling 2026-10-15: interview_question() is never owed for a
    NO_CAP_PROVIDERS entry (there is no plan that would change a ceiling
    that does not exist), and if it is ever called for deepseek-direct it
    names NO tier rows and NO cap numbers -- PLANS_BY_PROVIDER carries no
    deepseek entry, so no stale 2500/500 can leak into an operator-facing
    question. Replaces the 2026-09-04 coverage that asserted the question
    composed the live cap-table rows."""
    question = capacity.interview_question("deepseek-direct")
    assert question == "Which plan is your deepseek-direct account on?"
    assert "2500" not in question
    assert "500" not in question


def test_declared_max_concurrent_never_raises_the_table(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / capacity.OVERRIDE_FILENAME).write_text(
        json.dumps({"provider": "ollama-cloud", "plan": "$20/month",
                    "max_concurrent": 900}), encoding="utf-8")
    assert capacity.probe(cfg)["available"] == 3


def test_step_e_nothing_found_is_undetermined_and_three(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    result = capacity.probe(cfg)
    assert result["status"] == capacity.STATUS_UNDETERMINED
    assert result["undetermined"] is True
    assert result["available"] == capacity.DEFAULT_CONSERVATIVE == 3
    assert "UNDETERMINED" in capacity.format_report(result)


def test_step_d_provider_known_plan_unknown_parks_with_one_question(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    openclaw = tmp_path / "openclaw.json"
    openclaw.write_text(json.dumps({
        "agents": {"defaults": {"model": {"primary": "ollama/some-model:cloud"}}},
        "models": {"providers": {"ollama": {"baseUrl": "https://ollama.com/v1",
                                            "apiKey": "NEVER-READ"}}},
    }), encoding="utf-8")
    monkeypatch.setattr(capacity, "OPENCLAW_CONFIG", openclaw)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    result = capacity.probe(cfg)
    assert result["status"] == capacity.STATUS_PARKED
    assert result["provider"] == "ollama-cloud"
    assert result["available"] is None
    assert capacity.available_or_none(result) is None
    assert "Which plan is your ollama-cloud account on?" in result["interview_question"]
    # ...and the credential value never leaves the module.
    assert "NEVER-READ" not in json.dumps(result)


def test_local_ollama_is_not_a_cap_table_provider(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    openclaw = tmp_path / "openclaw.json"
    openclaw.write_text(json.dumps({
        "agents": {"defaults": {"model": {"primary": "ollama/llama:local"}}},
        "models": {"providers": {"ollama": {"baseUrl": "http://127.0.0.1:11434"}}},
    }), encoding="utf-8")
    monkeypatch.setattr(capacity, "OPENCLAW_CONFIG", openclaw)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    assert capacity.probe(cfg)["status"] == capacity.STATUS_UNDETERMINED


def test_interview_answer_is_asked_once(monkeypatch, tmp_path):
    """operator ruling 2026-09-04: ollama-cloud $100/month is 8, not 10 (see
    test_cap_table_exact)."""
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    written = capacity.persist_plan_answer("ollama-cloud", "$100", cfg)
    assert written.is_file()
    result = capacity.probe(cfg)
    assert result["detection_source"] == capacity.SOURCE_OVERRIDE
    assert result["available"] == 8
    assert result["interview_question"] is None


def test_deepseek_tier_label_persists_as_metadata_and_never_parks(
        monkeypatch, tmp_path):
    """Owner ruling 2026-10-15: deepseek-direct has NO interview (it is not
    a CAP_TABLE provider), so there is no ask-once mechanism for it to go
    through. Persisting its tier label through the deprecated writer still
    works -- the label is metadata on a NO_CAP_PROVIDERS entry -- and the
    probe resolves UNBOUNDED with no question attached.

    Replaces test_interview_answer_is_asked_once_deepseek (2026-09-04
    coverage), which asserted the tier resolved to the Pro row's 500."""
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    written = capacity.persist_plan_answer("deepseek-direct", "v4-pro", cfg)
    assert written.is_file()
    result = capacity.probe(cfg)
    assert result["detection_source"] == capacity.SOURCE_OVERRIDE
    assert capacity.is_unbounded(result["available"])
    assert result["interview_question"] is None


def test_declared_max_concurrent_cannot_bypass_park_via_ordering(monkeypatch, tmp_path):
    """The breach: a KNOWN cap-table provider with no plan but a declared
    max_concurrent must PARK, not MEASURE the declared number verbatim. Before
    the fix, the bare-declared-int branch sat ahead of the PARK branch and
    9999 came back as status=MEASURED, available=9999, autofail_code=None --
    the launcher gate would have passed a 9999-wide dispatch against a
    provider whose highest cap-table row anywhere is 10."""
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / capacity.OVERRIDE_FILENAME).write_text(
        json.dumps({"provider": "ollama-cloud", "max_concurrent": 9999}),
        encoding="utf-8")
    result = capacity.probe(cfg)
    assert result["status"] == capacity.STATUS_PARKED
    assert result["available"] is None
    assert capacity.available_or_none(result) is None
    assert result["autofail_code"] == "AF-CAPACITY-UNMEASURED"
    assert "Which plan is your ollama-cloud account on?" in result["interview_question"]


def test_unknown_provider_declared_is_bounded_and_not_measured(monkeypatch, tmp_path):
    """A provider that is not on the cap table at all: a declared
    max_concurrent is a self-report, never a measurement. It is honoured only
    up to DEFAULT_CONSERVATIVE and must never be labelled MEASURED."""
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / capacity.OVERRIDE_FILENAME).write_text(
        json.dumps({"provider": "some-random-unknown-llm", "max_concurrent": 50}),
        encoding="utf-8")
    result = capacity.probe(cfg)
    assert result["status"] == capacity.STATUS_DECLARED_UNVERIFIED
    assert result["status"] != capacity.STATUS_MEASURED
    assert result["available"] == capacity.DEFAULT_CONSERVATIVE == 3
    assert capacity.available_or_none(result) == 3


def test_unknown_provider_declared_below_default_is_honoured(monkeypatch, tmp_path):
    """A self-throttling declaration below DEFAULT_CONSERVATIVE is still
    honoured -- only upward guesses are bounded, never downward caution."""
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / capacity.OVERRIDE_FILENAME).write_text(
        json.dumps({"provider": "some-random-unknown-llm", "max_concurrent": 1}),
        encoding="utf-8")
    result = capacity.probe(cfg)
    assert result["status"] == capacity.STATUS_DECLARED_UNVERIFIED
    assert result["available"] == 1


def test_broken_override_fails_closed_never_defaults(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / capacity.OVERRIDE_FILENAME).write_text("{ not json", encoding="utf-8")
    result = capacity.probe(cfg)
    assert result["status"] == capacity.STATUS_FAILED
    assert result["available"] is None
    assert capacity.autofail_payload(result)["code"] == "AF-CAPACITY-UNMEASURED"


# ---------------------------------------------------------------------------
# 3. Wave width is driven by the probe, not by a constant
# ---------------------------------------------------------------------------
FIVE_INDEPENDENT = {
    "manifest_version": 9901,
    "phases": [
        {"id": "A-alpha", "order": 1},
        {"id": "B-bravo", "order": 2},
        {"id": "C-charlie", "order": 3},
        {"id": "D-delta", "order": 4},
        {"id": "E-echo", "order": 5},
    ],
}


def _manifest(tmp_path) -> Path:
    path = tmp_path / "PIPELINE-MANIFEST.json"
    path.write_text(json.dumps(FIVE_INDEPENDENT), encoding="utf-8")
    return path


def _probe(available: int) -> dict:
    return {"probe_mode": "live", "status": "MEASURED", "provider": "ollama-cloud",
            "plan": "$20/month", "available": available, "dispatchable": available}


def test_five_independent_phases_at_three_dispatch_three_then_two(tmp_path):
    plan = execution_plan.build_execution_plan(_manifest(tmp_path), _probe(3))
    assert plan["wave_widths"] == [3, 2]
    assert plan["waves"] == [["A-alpha", "B-bravo", "C-charlie"], ["D-delta", "E-echo"]]


def test_same_dag_at_ten_is_one_wave(tmp_path):
    """Mutation proof: only the probe changed, and the plan changed with it."""
    plan = execution_plan.build_execution_plan(_manifest(tmp_path), _probe(10))
    assert plan["wave_widths"] == [5]


def test_five_item_wave_at_available_100_dispatches_5_not_100(tmp_path):
    """ACCEPTANCE: a 5-item wave with available=100 dispatches 5, not 100 --
    wave width is bounded by the actual number of ready items even when the
    account's declared/measured ceiling is far wider."""
    plan = execution_plan.build_execution_plan(_manifest(tmp_path), _probe(100))
    assert plan["wave_widths"] == [5]
    assert len(plan["waves"][0]) == 5


def test_five_item_wave_at_unbounded_dispatches_5_not_unbounded(tmp_path):
    """ACCEPTANCE (uncap doctrine): a NO_CAP_PROVIDERS UNBOUNDED measurement
    still only dispatches as many agents as there is ready work for -- the
    wave never becomes literally unbounded, never hangs, never tries to
    range()/spawn the sentinel itself."""
    probe = {"probe_mode": "live", "status": "MEASURED", "provider": "deepseek-direct",
             "plan": "v4-flash", "available": capacity.UNBOUNDED,
             "dispatchable": capacity.UNBOUNDED}
    plan = execution_plan.build_execution_plan(_manifest(tmp_path), probe)
    assert plan["wave_widths"] == [5]
    assert len(plan["waves"][0]) == 5
    assert plan["waves"][0] == ["A-alpha", "B-bravo", "C-charlie", "D-delta", "E-echo"]


def test_plan_refuses_without_a_measurement(tmp_path):
    with pytest.raises(capacity.CapacityUnmeasured):
        execution_plan.build_execution_plan(_manifest(tmp_path), None)
    with pytest.raises(capacity.CapacityUnmeasured):
        execution_plan.build_execution_plan(_manifest(tmp_path), {"available": None})


def test_cap_wave_width_has_no_constant_fallback():
    assert execution_plan.cap_wave_width(3, 5) == 3
    assert execution_plan.cap_wave_width(10, 5) == 5
    with pytest.raises(capacity.CapacityUnmeasured):
        execution_plan.cap_wave_width(None, 5)


def test_cap_wave_width_unbounded_is_still_bounded_by_ready_items():
    assert execution_plan.cap_wave_width(capacity.UNBOUNDED, 5) == 5
    assert execution_plan.cap_wave_width(capacity.UNBOUNDED, 1) == 1
    assert execution_plan.cap_wave_width(capacity.UNBOUNDED, 0) == 1  # max(1, ...) floor
    # No ready-item count to bound against -> refuses rather than reporting an
    # unbounded "width".
    with pytest.raises(capacity.CapacityUnmeasured):
        execution_plan.cap_wave_width(capacity.UNBOUNDED, None)


def test_cap_wave_width_unbounded_does_not_hang_on_a_large_ready_count():
    """No literal range()/loop over the sentinel: a wide ready set resolves
    instantly and correctly even against UNBOUNDED."""
    assert execution_plan.cap_wave_width(capacity.UNBOUNDED, 50_000) == 50_000


def test_dependency_logic_untouched(tmp_path):
    """A dependent phase never lands in the same wave as its dependency.

    Rewritten: the manifest's `order` field has not created cross-phase
    dependency edges since MASTER Part 8 FIX 8 -- edges come from the
    produces/consumes artifact graph, and `order` is only the intra-wave
    tie-break (execution_plan.py:13-15, build_edges' docstring). The
    original version of this test relied on same-order-only phases still
    serialising into three single-phase waves, a premise FIX 8 removed (three
    independent phases with no shared artifacts now land in ONE wave, capped
    only by measured capacity) -- unrelated to this unit's deepseek/ollama
    capacity doctrine, but still an assertion against behaviour this module
    no longer has. Rewritten with a real produces->consumes chain so the
    scenario the docstring names (a dependent phase never joins its
    dependency's wave) is actually exercised again."""
    path = tmp_path / "PIPELINE-MANIFEST.json"
    path.write_text(json.dumps({
        "manifest_version": 9902,
        "phases": [
            {"id": "A-one", "order": 1,
             "produces_artifact": "working/copy/a.txt"},
            {"id": "A-two", "order": 2,
             "consumes": ["working/copy/a.txt"],
             "produces_artifact": "working/copy/b.txt"},
            {"id": "A-three", "order": 3,
             "consumes": ["working/copy/b.txt"]},
        ],
    }), encoding="utf-8")
    plan = execution_plan.build_execution_plan(path, _probe(10))
    assert plan["waves"] == [["A-one"], ["A-two"], ["A-three"]]

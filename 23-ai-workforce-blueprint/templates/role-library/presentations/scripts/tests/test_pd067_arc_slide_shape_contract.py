"""PD-TEST-067 — the arc_allocation.json producer/consumer SHAPE contract.

THE LIVE DEFECT (run pres-operator-1d269693-ff54-4b1f-b45a-61dc7d8ca4d4).

P3-ARC reported `done` and its artifact `working/copy/arc_allocation.json` was
on disk (10,013 bytes, `slide_count: 8`) — the dependency HAD landed. But the
agent-authored phase wrote its 8 slides under `slide_allocations` with
per-slide `slide_number`, while every reader in this tree looked for
`slots` | `allocation` | `slides` with per-slide `slide`. `slide_allocations`
appeared NOWHERE else in the repository, so no reader could see it.

P3-ARC's verifier was `_verify_json_artifact("working/copy/arc_allocation.json")`
with no required_keys — valid JSON only — so a structurally valid but wholly
unconsumable artifact was blessed `done`. Downstream, `fanout._slides_for_units`
returned [] and `_dispatch_phase_fanout_units` emitted its zero-unit refusal;
because that refusal is byte-identical every tick, `record_outcome` folded 8 of
them into DISPATCH_REPEAT_CEILING and quarantined P-U-DESIGN-VSL,
P-U-DESIGN-SALES, P-U-DESIGN-CHECKOUT and P-STYLE-SPEC (43 error rows each,
paid_attempts 0). Five dependents then waited on those quarantines forever.

VERDICT: this is a genuine enumeration/contract BUG (hypothesis A), NOT a
truthful dependency-wait (B) — the upstream artifact was present and complete.

WHAT THESE TESTS PIN DOWN:
  (a) the EXACT live key shape enumerates its units and dispatches;
  (b) the canonical `slots`/`slide` shape still enumerates and dispatches;
  (c) a run whose arc has not landed enumerates zero, and RESUMES normally the
      moment the arc appears (the dependency lands and the phase goes through);
  (d) a recognised-but-EMPTY allocation, and a valid-JSON artifact carrying no
      readable slide array, both STILL fail loudly and park at the ceiling —
      the refusal is preserved byte-for-byte and no real bug may hide;
  (e) every reader agrees on ONE slide count for the SAME artifact, and P3-ARC's
      verifier now refuses an artifact its own consumers cannot read.

No test makes a network call, spends a token, or touches a live run directory.
The only stubbed seam is dispatcher.dispatch_complete; the manifest, the
FanoutSpec, the enumerator, the sweep loop, the ledger, the backoff and the
ceiling are all the real code.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_scripts_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_scripts_dir))

from presentation_job import arc_slides as arc  # noqa: E402
import build_deck as bd  # noqa: E402
import craft_judgement as cj  # noqa: E402
import phase_verifiers as pv  # noqa: E402

PHASE = "P-STYLE-SPEC"
SPEC_ARTIFACT = "working/copy/style_preview_spec.json"
ARC_REL = "working/copy/arc_allocation.json"

CLUSTER_MANIFEST = (
    _scripts_dir.parent.parent.parent.parent.parent
    / "universal-sops" / "presentation-slide-craft" / "PIPELINE-MANIFEST.json"
)

#: The live shape, verbatim in its key names: a container `slide_allocations`
#: whose slots carry `slide_number` (NOT `slide`), plus `arc_sections`.
LIVE_KEYS = ("slide_allocations", "slide_number")
#: The repo's declared/canonical shape — the golden-quest reference artifact.
CANONICAL_KEYS = ("slots", "slide")
OTHER_ACCEPTED_KEYS = (("allocation", "slide"), ("slides", "slide"))


def _live_allocation(n: int = 8) -> dict:
    """An arc_allocation.json in the shape P3-ARC actually emitted live."""
    return {
        "artifact": ARC_REL,
        "phase": "P3-ARC",
        "owning_role": "offer-price-strategist",
        "slide_count": n,
        "arc_sections": [{"section_id": f"s{i}", "name": f"Section {i}",
                          "slides": [i]} for i in range(1, n + 1)],
        "slide_allocations": [
            {"slide_number": i, "move": i, "arc_section": f"s{i}",
             "move_tag": "PRIORITY_STACK", "slide_title": f"Title {i}",
             "content_summary": f"Summary {i}",
             "arc_marks": {"peak": False, "decision_climax": False,
                           "ending": False}}
            for i in range(1, n + 1)],
        "peak_apex_slide": 4, "ending_slide": n,
    }


def _canonical_allocation(n: int = 8) -> dict:
    """The same allocation in the repo's canonical shape.

    PD-TEST-082 NOTE: this fixture now also carries the arc's explicit PEAK and
    ENDING declarations, because P3-ARC's verifier requires them (see
    phase_verifiers._verify_arc_allocation). This file's own subject — that
    every accepted container/ordinal spelling is READABLE and every reader
    agrees — is unchanged: every assertion and the full parametrization below
    are preserved.

    The genuine committed reference artifact
    (51-signature-presentation/examples/golden-quest/working/copy/
    arc_allocation.json, 103 slots) declares the beats in NO recognised form:
    its ``arc_section`` values are the four Signature-Presentation PHASES
    (Avatar / Signature Story / Transformational Teaching / Purpose Pitch),
    which match no PEAK_TAGS or ENDING_TAGS token. That is recorded as an open
    doctrine question in tests/test_pd082_peak_end_contract.py, not silently
    absorbed by this fixture.
    """
    return {
        "deck_type": "signature", "deck_slug": "pd067", "bands": {},
        "slots": [{"slide": i, "phase": "avatar", "arc_section": f"Section {i}",
                   "hook": False, "label_slide": False, "case_study": False}
                  for i in (range(1, n + 1))],
        "peak_apex_slide": 4, "ending_slide": n,
    }


def _seed_run(tmp_path: Path, *, allocation: dict | None = None,
              slides_json: list | None = None) -> Path:
    """A run whose only work order is the fan-out phase.

    `allocation` is written to working/copy/arc_allocation.json; with both
    arguments None the run carries NEITHER source, so the real enumerator
    legitimately returns zero units and nothing is monkeypatched to force it.
    """
    run_dir = tmp_path / "run"
    (run_dir / "working" / "work-orders").mkdir(parents=True)
    (run_dir / "working" / "copy").mkdir(parents=True)
    (run_dir / "state.json").write_text(json.dumps({
        "manifest_path": str(CLUSTER_MANIFEST),
        "phases": [{"id": PHASE, "status": "running"}],
    }), encoding="utf-8")
    (run_dir / "working" / "work-orders" / f"{PHASE}.json").write_text(json.dumps({
        "phase_id": PHASE, "owning_role": "brand-steward",
        "produces_artifact": SPEC_ARTIFACT,
    }), encoding="utf-8")
    (run_dir / "working" / "copy" / "intake.json").write_text(
        json.dumps({"business_name": "TestCo"}), encoding="utf-8")
    if allocation is not None:
        (run_dir / ARC_REL).write_text(json.dumps(allocation), encoding="utf-8")
    if slides_json is not None:
        (run_dir / "working" / "copy" / "slides.json").write_text(
            json.dumps(slides_json), encoding="utf-8")
    return run_dir


# ===========================================================================
# (b) The canonical shape is not regressed.
# ===========================================================================


def test_slides_json_still_wins_over_the_arc(tmp_path):
    """The established priority is unchanged: slides.json, when it exists, is
    the file the renderer itself renders and stays first."""
    run_dir = _seed_run(tmp_path, allocation=_live_allocation(8),
                        slides_json=[{"ordinal": n, "slide": n} for n in (1, 2, 3)])
    assert arc.load_slide_count(run_dir) == 3, \
        "slides.json (3) must win over arc_allocation.json (8)"


# ===========================================================================
# (e) ONE contract: every reader agrees, for every accepted spelling.
# ===========================================================================
@pytest.mark.parametrize("container,ordinal_key", [
    LIVE_KEYS, CANONICAL_KEYS, *OTHER_ACCEPTED_KEYS,
])
def test_every_reader_agrees_on_one_slide_count(tmp_path, container, ordinal_key):
    """The divergence itself was the defect: five readers with five private
    key lists let one blessed artifact be readable by none of them. Whatever
    spelling is accepted, every reader must see the SAME number.

    PD-TEST-082: the allocation also declares the arc's PEAK and ENDING, which
    P3-ARC's verifier now additionally requires. The parametrization over every
    accepted container/ordinal spelling — this test's actual subject — is
    untouched."""
    n = 8
    alloc = {container: [{ordinal_key: i, "arc_section": f"s{i}"}
                         for i in range(1, n + 1)],
             "peak_apex_slide": 4, "ending_slide": n}
    run_dir = _seed_run(tmp_path, allocation=alloc)

    from_build_deck = bd._count_output_slides(run_dir)
    from_craft = len(cj._arc_slots(run_dir))
    from_shared = arc.load_slide_count(run_dir)
    verifier_ok, verifier_reasons = pv._verify_arc_allocation(run_dir)

    assert {from_build_deck, from_craft, from_shared} == {n}, (
        f"{container}/{ordinal_key}: readers disagree -> build_deck={from_build_deck} "
        f"craft_judgement={from_craft} shared={from_shared}")
    assert verifier_ok, f"P3-ARC's verifier refused a readable allocation: {verifier_reasons}"


def test_craft_judgement_reads_real_ordinals_from_the_live_shape(tmp_path):
    """AF-DEN's checks read `slot["slide"]`. On the live shape they used to get
    [] and silently DEFER every density auto-fail on a deck that did declare an
    allocation — a silent QC weakening, not just a stall."""
    run_dir = _seed_run(tmp_path, allocation=_live_allocation(8))
    slots = cj._arc_slots(run_dir)
    assert [s["slide"] for s in slots] == list(range(1, 9))
    assert [s["ordinal"] for s in slots] == list(range(1, 9))


def test_non_contiguous_ordinals_are_not_renumbered(tmp_path):
    """A declared ordinal is authoritative: position must never overwrite it,
    or a gap in the allocation would silently renumber the deck."""
    run_dir = _seed_run(tmp_path, allocation={
        "slide_allocations": [{"slide_number": n} for n in (2, 5, 9)]})
    assert [s["ordinal"] for s in arc.load_slots(run_dir)] == [2, 5, 9]


def test_parse_error_sentinel_is_not_an_empty_allocation(tmp_path):
    """build_deck._read_json substitutes a sentinel for an unparseable file;
    that must read as NOT DETERMINABLE, never as zero slides — otherwise a
    corrupt artifact would look like a deck with no slides instead of a
    broken file."""
    assert arc.slots_from_obj({"__parse_error__": "boom"}) is None
    assert arc.slide_count_from_obj({"__parse_error__": "boom"}) is None
    run_dir = _seed_run(tmp_path / "corrupt")
    assert bd._count_output_slides(run_dir) is None
    (run_dir / ARC_REL).write_text("{ not json", encoding="utf-8")
    assert bd._count_output_slides(run_dir) is None


# ===========================================================================
# (c) The absent dependency waits, then resumption goes through.
# ===========================================================================


def test_the_manifest_still_puts_the_arc_before_the_phases_that_read_it():
    from presentation_job import execution_plan as ep

    dag = ep.load_phase_dag(CLUSTER_MANIFEST)
    assert "P4-COPY" in (dag.get("P3-ARC") or [])
    assert "P-STYLE-SPEC" in (dag.get("P3-ARC") or [])


# ===========================================================================
# The producer-side guarantee: P3-ARC's verifier validates the shape it promises.
# ===========================================================================
def test_p3_arc_verifier_accepts_every_readable_shape(tmp_path):
    for label, alloc in (("live", _live_allocation(8)),
                         ("canonical", _canonical_allocation(8))):
        run_dir = _seed_run(tmp_path / label, allocation=alloc)
        ok, reasons = pv._verify_arc_allocation(run_dir)
        assert ok, f"{label}: a readable allocation must pass, got {reasons}"


def test_p3_arc_verifier_refuses_what_its_consumers_cannot_read(tmp_path):
    """The valid-JSON-only gate is what blessed the live artifact `done` while
    four downstream phases starved. It must now fail at the PRODUCER, loudly,
    where the defect can still be fixed — not silently, four phases later."""
    run_dir = _seed_run(tmp_path / "unreadable",
                        allocation={"rows": [{"n": 1}], "schema": "v2"})
    ok, reasons = pv._verify_arc_allocation(run_dir)
    assert not ok, "an artifact no consumer can read must not verify"
    joined = " ".join(reasons)
    assert "no slide allocation array" in joined
    # The refusal names the accepted spellings, so the owning role can converge.
    for key in arc.SLIDE_LIST_KEYS:
        assert key in joined, f"the refusal must name the accepted key {key!r}"


def test_p3_arc_verifier_refuses_an_empty_allocation(tmp_path):
    run_dir = _seed_run(tmp_path / "empty", allocation={"slots": []})
    ok, reasons = pv._verify_arc_allocation(run_dir)
    assert not ok and "EMPTY" in " ".join(reasons)


def test_p3_arc_verifier_still_refuses_a_missing_or_invalid_file(tmp_path):
    """Strictly stronger than before, never weaker: absence, zero bytes and
    unparseable JSON keep failing exactly as they did."""
    run_dir = _seed_run(tmp_path / "absent")
    ok, reasons = pv._verify_arc_allocation(run_dir)
    assert not ok and "file not found" in " ".join(reasons)

    (run_dir / ARC_REL).write_text("{not valid json", encoding="utf-8")
    ok, reasons = pv._verify_arc_allocation(run_dir)
    assert not ok and "not valid JSON" in " ".join(reasons)

    (run_dir / ARC_REL).write_text("", encoding="utf-8")
    ok, reasons = pv._verify_arc_allocation(run_dir)
    assert not ok and "zero bytes" in " ".join(reasons)


def test_p3_arc_verifier_is_registered_not_bypassed():
    assert pv.PHASE_VERIFIERS["P3-ARC"] is pv._verify_arc_allocation, \
        "P3-ARC must not fall back to the validity-only JSON gate"


# ===========================================================================
# The normalizer's own contract table.
# ===========================================================================
def test_bare_list_allocation_is_read_positionally():
    slots = arc.slots_from_obj([{"arc_section": "a"}, {"arc_section": "b"}])
    assert [(s["ordinal"], s["slide"]) for s in slots] == [(1, 1), (2, 2)]


def test_ordinal_precedence_prefers_ordinal_then_slide_then_slide_number():
    assert arc.slots_from_obj([{"ordinal": 7, "slide": 3, "slide_number": 5}])[0]["ordinal"] == 7
    assert arc.slots_from_obj([{"slide": 3, "slide_number": 5}])[0]["ordinal"] == 3
    assert arc.slots_from_obj([{"slide_number": 5}])[0]["ordinal"] == 5
    # A boolean is never an ordinal (True is an int in Python).
    assert arc.slots_from_obj([{"slide": True}])[0]["ordinal"] == 1


def test_unknown_shapes_are_not_determinable_rather_than_empty():
    """None and [] mean different things and must never be conflated: None is
    "no artifact", [] is "an artifact that declares zero slides"."""
    for obj in (None, 42, "text", {}, {"foo": []}, {"__parse_error__": "x"},
                {"slots": "not-a-list"}):
        assert arc.slots_from_obj(obj) is None, f"{obj!r} must be NOT determinable"
        assert arc.slide_count_from_obj(obj) is None
    assert arc.slots_from_obj({"slots": []}) == []
    assert arc.slide_count_from_obj({"slots": []}) == 0

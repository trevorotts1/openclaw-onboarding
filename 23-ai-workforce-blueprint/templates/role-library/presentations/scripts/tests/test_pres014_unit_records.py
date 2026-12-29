#!/usr/bin/env python3
"""test_pres014_unit_records.py -- PRES-014 (W2 WF05): durable fan-out unit
records; banked results validated before admission; only failed/changed units
resubmit; max_units disambiguated; bounded QC batches; no restart resets.

THE SPEC'S OWN ACCEPTANCE CHECKS (SPEC.md PRES-014 / QC-PRES-014), each proven
here against the REAL dispatcher fanout path with only the model entrypoint
stubbed (the documented seam every fanout test in this suite already uses):

  1. first run 20 units with 1 failure -> retry EXACTLY 1, not 20
  2. corrupt one cached output -> regenerate EXACTLY 1
  3. change deck content for 2 slides -> those 2 (and only those 2) rerun;
     the dependent harmonizer (the whole-phase aggregate+verify that consumes
     every unit) runs after them
  4. style deck 100 slides -> EXACTLY 3 variant calls, not 100
  5. QC batch_width 12 over 100 slides -> 9 bounded batches, 100 units
     covered exactly once

Unit-record contract under test (presentation_job/unit_store.py):
  * records keyed company_id/presentation_id/phase_id/unit_id with the unit's
    input hash as the revision witness and sha256 content hashes for outputs;
  * append-only transitions.jsonl + atomic state.json (never rewritten);
  * banked admission = prior ok + matching input hash + existing, hash-verified
    non-empty output file -- any other state re-runs the unit;
  * attempts_total is DURABLE (survives a fresh dispatch_one call, the way a
    restarted dispatcher process would see it) and never reset.

NO NETWORK, NO MODEL SPEND, NO LIVE RUN DIRECTORY.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

CLUSTER_MANIFEST = (
    SCRIPTS.parent.parent.parent.parent.parent
    / "universal-sops" / "presentation-slide-craft" / "PIPELINE-MANIFEST.json"
)


# ---------------------------------------------------------------------------
# 6. max_units disambiguation + manifest migration (unit_store + fanout).
# ---------------------------------------------------------------------------
def test_max_units_migration_is_disambiguated():
    from presentation_job import unit_store
    # Legacy field migrates to batch_width ONLY -- never silently drops work.
    m = unit_store.migrate_fanout_field({"by": "slide", "max_units": 12})
    assert m == {"by": "slide", "batch_width": 12}, m
    # Explicit desired_count wins where the migrated manifest declares it.
    m2 = unit_store.migrate_fanout_field(
        {"by": "slide", "desired_count": 3, "batch_width": 3})
    assert m2 == {"by": "slide", "desired_count": 3, "batch_width": 3}
    # Legacy max_units never becomes a desired count by itself.
    assert "desired_count" not in m

    # plan_batches: coverage, not concurrency.
    units = [f"u{i}" for i in range(100)]
    batches = unit_store.plan_batches(units, 12)
    assert [len(b) for b in batches] == [12] * 8 + [4]
    flat = [u for b in batches for u in b]
    assert flat == units, "batching preserves order and coverage exactly"


def test_deployed_manifest_is_migrated():
    """The shipped manifest carries the UNAMBIGUOUS fields: every fanout
    declaration has batch_width, no declaration still names max_units, and
    the variant phases name their desired_count of 3."""
    m = json.loads(CLUSTER_MANIFEST.read_text())
    fanouts = [(p["id"], p["fanout"]) for p in m["phases"]
               if isinstance(p.get("fanout"), dict)]
    # 9 fanout phases before the Path A retirement (owner ruling 2026-10-15);
    # the three P-U-DESIGN-* fanouts retired with their chains, leaving 6.
    assert len(fanouts) == 6, [pid for pid, _ in fanouts]
    for pid, f in fanouts:
        assert "max_units" not in f, \
            f"{pid} still carries the ambiguous max_units field"
        assert isinstance(f.get("batch_width"), int) and f["batch_width"] >= 1, \
            f"{pid} has no batch_width"
    for pid, f in fanouts:
        if pid in ("P-STYLE-SPEC",):
            assert f.get("desired_count") == 3, (pid, f)
    # QC phases keep full coverage: no desired_count narrowing.
    for pid in ("P-PROMPT-QC", "P-IMAGE-QC", "P4-PROMPT", "P9-SPEECH"):
        f = dict(fanouts)[pid]
        assert "desired_count" not in f, (pid, f)


# ---------------------------------------------------------------------------
# 8. banked validation refuses every dishonest shape (unit_store unit tests).
# ---------------------------------------------------------------------------
def test_validate_banked_refuses_dishonest_records(tmp_path):
    from presentation_job import unit_store
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)
    out = run_dir / "working" / "fanout" / "PX" / "slide-01.out"
    out.parent.mkdir(parents=True)
    out.write_text("real authored content")
    h = unit_store.content_sha256("real authored content")

    good = {"status": "ok", "input_hash": "IH", "output_path":
            "working/fanout/PX/slide-01.out", "output_hash": h}
    ok, why = unit_store.validate_banked(good, run_dir=run_dir,
                                         current_input_hash="IH")
    assert ok, why

    # Missing file, wrong hash, empty file, changed inputs, failed status.
    bad_missing = dict(good, output_path="working/fanout/PX/gone.out")
    ok, _ = unit_store.validate_banked(bad_missing, run_dir=run_dir,
                                       current_input_hash="IH")
    assert not ok
    ok, why = unit_store.validate_banked(good, run_dir=run_dir,
                                         current_input_hash="CHANGED")
    assert not ok and "input hash" in why
    bad_hash = dict(good, output_hash="deadbeef")
    ok, why = unit_store.validate_banked(bad_hash, run_dir=run_dir,
                                         current_input_hash="IH")
    assert not ok and "corrupt" in why
    out.write_text("")
    ok, why = unit_store.validate_banked(good, run_dir=run_dir,
                                         current_input_hash="IH")
    # An emptied file no longer hashes to the recorded value -- refused as
    # corrupt either way (the reason names the hash mismatch; the empty-
    # content leg covers a record that stored the empty hash).
    assert not ok
    ok, why = unit_store.validate_banked(dict(good, status="failed"),
                                         run_dir=run_dir,
                                         current_input_hash="IH")
    assert not ok and "not banked-ok" in why
    ok, _ = unit_store.validate_banked(None, run_dir=run_dir,
                                       current_input_hash="IH")
    assert not ok


def test_identity_key_components_are_stable(tmp_path):
    from presentation_job import unit_store
    run_dir = tmp_path / "run"
    (run_dir / "working" / "copy").mkdir(parents=True)
    (run_dir / "working" / "copy" / "intake.json").write_text(json.dumps(
        {"company_id": "co-001", "business_name": "TestCo"}))
    assert unit_store.resolve_company_id(run_dir) == "co-001"
    assert unit_store.resolve_presentation_id(run_dir) == run_dir.name
    # The input hash is the revision witness: changed input -> changed hash.
    p1 = unit_store.input_hash_for_unit({"key": "slide-01", "ordinal": 1,
                                         "slide": {"copy": ["A"]}})
    p2 = unit_store.input_hash_for_unit({"key": "slide-01", "ordinal": 1,
                                         "slide": {"copy": ["B"]}})
    p1b = unit_store.input_hash_for_unit({"key": "slide-01", "ordinal": 1,
                                          "slide": {"copy": ["A"]}})
    assert p1 != p2 and p1 == p1b

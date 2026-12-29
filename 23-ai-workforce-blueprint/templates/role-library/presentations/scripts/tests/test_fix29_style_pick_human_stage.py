#!/usr/bin/env python3
"""test_fix29_style_pick_human_stage.py — FIX 29 (workflow R-B02, unit [opus] R-B02-B3).

PROOF (verbatim, from the fix brief / QC.md): a fresh deck-12 run stops at
P-STYLE-PICK with a delivered message (stub transport log) and continues only
after style_preview_choice.json with a verified owner_msg_id is written. A
choice without an id is rejected.

What FIX 29 declares and this file proves, without any network or model spend:

  1. The manifest declares the two new stages: P-STYLE-SPEC (order 4.84, agent,
     brand-steward, fanout by slide) authors working/copy/style_preview_spec.json
     — the spec P-STYLE-PREVIEW consumes — and P-STYLE-PICK (order 4.86, kind
     "human") is the owner gateway whose produces_artifact is
     working/copy/style_preview_choice.json.
  2. The engine dispatches kind "human" to a REAL executor (_run_human_phase),
     never the agent work-order loop that would forge the owner decision.
  3. THE LIVE PROOF RUN: a fresh run entering P-STYLE-PICK DELIVERS one pick
     request through the same reporter transport every client message uses
     (monkeypatched dispatch3 = the stub transport log), then STOPS — the run
     parks BLOCKED on the phase when the wait times out without a signed choice
     and without a recorded intake opt-in. Nothing is picked, nothing advances.
  4. The run CONTINUES only after style_preview_choice.json carries
     owner_approved:true + a chosen_variant from the offered set + an
     owner_msg_id the Fix 32 approvals oracle resolves to a REAL owner-authored
     message AND whose message TEXT names the gate (PD-305: an ids-only oracle
     never proves an approval; stubbed oracle). The phase then attests done
     through the same substance verifier every phase runs.
  5. A choice WITHOUT an id is REJECTED: the file is denied loudly, the phase
     never completes, and the run still parks at the pick. A choice whose id
     resolves but whose message text is absent/does not name the gate is
     likewise REJECTED (PD-305 flip).
  6. The only auto-pick is the recorded opt-in: intake.style_pick_auto:true lets
     the timeout auto-pick variant 1 with auto_pick:true provenance — never a
     forged owner_msg_id. A falsy/missing field is never an opt-in.

Flat file inside tests/, manages its own import path — matching every sibling.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

from presentation_job.manifest import Manifest  # noqa: E402

PICK = "P-STYLE-PICK"
SPEC = "P-STYLE-SPEC"
CHOICE_REL = "working/copy/style_preview_choice.json"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _canonical_manifest_path() -> Path:
    deployed = SCRIPTS.parent / "sops" / "PIPELINE-MANIFEST.json"
    if deployed.is_file():
        return deployed
    cur = SCRIPTS
    for _ in range(12):
        cand = cur / "universal-sops" / "presentation-slide-craft" / "PIPELINE-MANIFEST.json"
        if cand.is_file():
            return cand
        if cur.parent == cur:
            break
        cur = cur.parent
    raise FileNotFoundError("PIPELINE-MANIFEST.json not found from " + str(SCRIPTS))


def _manifest() -> Manifest:
    return Manifest(_canonical_manifest_path())


def _phase(rd: Path):
    return _manifest().phase_or_none(PICK)


# ---------------------------------------------------------------------------
# 1. Manifest wiring — the two new stages exactly as FIX 29 declares them.
# ---------------------------------------------------------------------------
class TestManifestWiring:
    def test_style_spec_agent_phase_4_84_authors_the_spec(self):
        m = _manifest()
        ph = m.phase_or_none(SPEC)
        assert ph is not None
        assert ph.order == pytest.approx(4.84)
        assert ph.executor_kind == "agent"
        assert ph.owning_role == "brand-steward"
        assert ph.produces_artifact == ["working/copy/style_preview_spec.json"]
        # PRES-014 (W2 WF05): max_units migrated to the unambiguous pair
        # {desired_count, batch_width} on this variant phase.
        assert ph.fanout == {"by": "slide", "desired_count": 3, "batch_width": 3}
        assert "working/copy/slides.json" in ph.consumes
        assert "working/copy/intake.json" in ph.consumes

    def test_style_pick_human_stage_4_86(self):
        m = _manifest()
        ph = m.phase_or_none(PICK)
        assert ph is not None
        assert ph.order == pytest.approx(4.86)
        assert ph.executor_kind == "human", (
            "P-STYLE-PICK must declare executor kind 'human' — an agent executor "
            "on this phase is the forged-decision vector FIX 29 closes")
        assert ph.produces_artifact == [CHOICE_REL]
        assert "working/style-preview/style_samples_manifest.json" in ph.consumes

    def test_spec_feeds_preview_dag_edge(self):
        m = _manifest()
        preview = m.phase_or_none("P-STYLE-PREVIEW")
        spec = m.phase_or_none(SPEC)
        assert "working/copy/style_preview_spec.json" in preview.consumes
        assert spec.order < preview.order < m.phase_or_none(PICK).order

    def test_budgets_declared(self):
        from presentation_job.manifest import PHASE_BUDGET_MINUTES
        assert PHASE_BUDGET_MINUTES.get(SPEC) == 20
        assert PHASE_BUDGET_MINUTES.get(PICK) == 45

    def test_verifiers_registered(self):
        import phase_verifiers as pv
        assert pv.PHASE_VERIFIERS.get(SPEC) is not None
        assert pv.PHASE_VERIFIERS.get(PICK) is not None

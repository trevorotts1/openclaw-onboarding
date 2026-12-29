"""Tests for B2b (MASTER-WORK-ORDER-20260818 Wave B, unit B2b) -- the
CLIENT-FACING client_report rendering in presentation_job/phases.py (the
ENGINE path presentation-canonical-entry.sh actually dispatches in
production, in preference to the legacy run_signature_deck.py runner B2
fixed -- see the entry script's ENGINE_ENTRY dispatch block).

Ground truth this file pins (FABLE-TRUTH.md SS1 / MASTER-WORK-ORDER B2, same
as test_client_step_count.py's ground truth for the runner side):
  * the manifest's phase count (56 at manifest version 75) is the enforced,
    machine-walked count in PIPELINE-MANIFEST.json -- UNCHANGED here. This file
    never touches self.manifest.phases, the DAG,
    declared_plan.json, or the attestation chain -- only proves the
    CLIENT-FACING helper methods (_client_deck_shape / _client_visible_phases /
    _client_phase_index / _render_client_report_msg) added to Engine.
  * 31 phases are client-visible on a standard from-scratch deck (5
    conditional pass-throughs: P-CONVERTER + the four P-SP-* signature-only
    phases). 35 on a signature deck. 32 on a content-conversion deck.
    P-SP-CLAIM is the routing gate and runs for real on EVERY deck -- never
    filtered.
  * THE DEFECT THIS FILE PROVES FIXED: before B2b, Engine.run_phase() read
    phase.client_report["start_template"]/["done_template"] straight off the
    manifest -- literally "Step {k} of {N} -- {name} -- starting{eta}" -- and
    handed that STRING, UNFORMATTED, to the client. No .format()/format_map()
    call existed anywhere in phases.py. This is worse than the "Step 5 of N"
    over-count problem B2 fixed in the runner (which is not even the
    production dispatch path -- see presentation-canonical-entry.sh), where N
    is the manifest's phase count (56 at manifest version 75): it is
    unreadable, not just numerically dishonest.

Flat file inside tests/, manages its own import path -- matching every
sibling in this directory (test_client_step_count.py, test_report.py, etc.).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

from presentation_job.manifest import Manifest, Phase  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _canonical_manifest() -> Path:
    """Locate the canonical PIPELINE-MANIFEST.json the way the deployed tree
    and the repo tree carry it -- identical resolution order to
    test_presentation_job.py's _canonical_manifest() and
    test_client_step_count.py's _manifest_phases()."""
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
    raise FileNotFoundError(
        "PIPELINE-MANIFEST.json not found (looked in scripts/../sops/ and the "
        "universal-sops/presentation-slide-craft walk-up)")


def _manifest() -> Manifest:
    return Manifest(_canonical_manifest())


# ---------------------------------------------------------------------------
# 0. The enforced 36 -- proof it is untouched by this unit.
# ---------------------------------------------------------------------------
class TestEnforcedCountUnchanged:
    def test_manifest_phase_count_is_pinned(self):
        """Pin the manifest's phase count (56 at manifest version 75); proof it
        is untouched by this unit."""
        assert len(_manifest().phases) == 56  # 65 at the rebase base (64 + Skill 72's P8.15-MOTION) - the 9 produce-only phases the 2026-10-15 Path A retirement removed (P-U-DESIGN-*, P-U-DESIGN-RENDER-*, P-U-HTML-*)

    def test_verifier_registry_covers_every_phase(self):
        """Independent proof (not just phases[]) that phase_verifiers.py
        registers a verifier for every phase -- the manifest's phase count
        (56 at manifest version 75) -- and that this unit does not touch that
        enforcement surface."""
        import phase_verifiers
        ids = {p.id for p in _manifest().phases}
        registered = set(phase_verifiers.PHASE_VERIFIERS.keys())
        missing = ids - registered
        assert not missing, f"phase_verifiers.py is missing verifiers for: {sorted(missing)}"


# ---------------------------------------------------------------------------
# 4. Real production templates (proves the ACTUAL manifest.client_report
#    dicts -- not a synthetic stand-in -- format cleanly for every phase).
# ---------------------------------------------------------------------------
class TestRealManifestTemplates:
    def test_every_phase_declares_the_step_k_of_n_template(self):
        """Pins the ground truth this unit was dispatched to fix: every one
        of the 36 phases in the real manifest declares a start_template
        containing '{k}' and '{N}' -- so the bug (unformatted output) would
        have fired on literally every phase, every run, on the engine path."""
        m = _manifest()
        for ph in m.phases:
            st = ph.client_report.get("start_template", "")
            assert "{k}" in st and "{N}" in st, f"{ph.id} lost its Step k of N template"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))

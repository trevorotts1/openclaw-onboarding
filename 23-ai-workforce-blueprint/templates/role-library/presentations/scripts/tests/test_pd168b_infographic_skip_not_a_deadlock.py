"""PD-TEST-168 part B -- a legitimately SKIPPED infographic must not deadlock P8.3.

THE DEFECT. `phases.py` parks a phase on `waiting_for = list(produces_artifact)`,
and `P8.3-INFOGRAPHIC` produces `working/deliverables/infographic.png`. But
`sops/slide-image-creator-sops.md` step 1 tells the role to SKIP the infographic
-- recording `infographic_skipped: true` -- when the deck does not require one:

    "Confirm the run requires an infographic by checking
     `deliverable_bundle.checklist_items` in intake.json. If the key is absent
     or empty and the run is NOT a converter origin, skip this SOP and record
     `infographic_skipped: true` ... Do NOT produce the file speculatively."

`build_infographic.py:702-711` already honours that marker, but the WALK did
not: the phase stayed scheduled, the script exited 0 having produced nothing,
and `phase_verifiers` has NO skip path -- it hard-requires the PNG (>=102,400
bytes), `status: "ready"`, `qc_passed: true` and a passing QC verdict. So a
correctly-skipped infographic parked the phase forever, exactly as `P4-PROMPT`
parked on the prompt the copywriter was never tasked to write.

WHAT THESE TESTS PIN
  * a deck that POSITIVELY does not require an infographic does not WALK the
    phase -- so it can never be dispatched, and so it can never park;
  * a deck that requires one still walks it (the extra is not silently dropped);
  * the decision FAILS OPEN: an absent or unreadable intake.json, or an
    unconfirmed creation_mode, keeps the phase exactly as before;
  * the routing is not disguised as a verified execution -- status=done for
    accounting, but verifier_ok is None, artifacts is empty, and
    routed_around/routed_around_reason are recorded.

NO HAND-BUILT MANIFEST: every case drives the REAL on-disk manifest, so the
`infographic_path` flag is exercised where it actually ships.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

from presentation_job.manifest import Manifest  # noqa: E402

PHASE = "P8.3-INFOGRAPHIC"


def _repo_root() -> Path:
    for p in [SCRIPTS] + list(SCRIPTS.parents):
        if (p / "universal-sops").is_dir():
            return p
    raise AssertionError("repo root not found from %s" % SCRIPTS)


def _real_manifest_path() -> Path:
    deployed = SCRIPTS.parent / "sops" / "PIPELINE-MANIFEST.json"
    if deployed.is_file():
        return deployed
    return _repo_root() / "universal-sops" / "presentation-slide-craft" / "PIPELINE-MANIFEST.json"


# ---------------------------------------------------------------------------
# The flag must actually ship on the phase
# ---------------------------------------------------------------------------

def test_the_shipped_manifest_marks_the_infographic_stage():
    m = json.loads(_real_manifest_path().read_text(encoding="utf-8"))
    ph = next(p for p in m["phases"] if p["id"] == PHASE)
    assert ph.get("infographic_path") is True, (
        "P8.3-INFOGRAPHIC is not marked infographic_path -- part B cannot route "
        "it around and the skip deadlock remains")
    # and the marker must be READ into the Phase object, not merely present
    eng_ph = None
    eng = None
    for p in Manifest(_real_manifest_path()).phases:
        if p.id == PHASE:
            eng_ph = p
    assert getattr(eng_ph, "infographic_path", None) is True, (
        "manifest.py does not read the infographic_path flag into Phase")

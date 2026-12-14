"""Z17 — the persona DECISION record keeps the approved voice attached to the
deliverable. Stdlib + pytest only; hermetic (no network, no live DB, no
operator roots). Real packaged resources, not mocks.

Pins the four Z17 behaviours:
  B1/B2  a decision names voice, executor, audience(+source), topic, task
         experts, override, revision, source and digest — and the executor is
         NEVER the client-facing voice (a routing label cannot overwrite it).
  B3     the digest/revision a phase recorded is compared to what is in force:
         a changed digest or a moved audience is a CONTRADICTION (fail the
         proof); an absent record is 'unrecorded', never approval.
  B4     one expert may fill compatible (voice+topic) roles; a degraded or
         absent voice is visibly degraded, never rendered as approved.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
_SCRIPTS = _HERE.parent
sys.path.insert(0, str(_SCRIPTS))

os.environ["SCORING_MODE"] = "heuristic"

from presentation_job import persona_decision as pd  # noqa: E402
from presentation_job.persona_service import (  # noqa: E402
    FileStorage,
    PersonaContext,
    PersonaService,
)

RESOURCES = Path(_SCRIPTS, "presentation_job", "persona_service", "resources")


def _bundle(voice="td-jakes-instinct", topic="miller-building-storybrand",
            collapsed=False, audience="pastors", audience_source="onboarding_icp"):
    return {
        "persona_id": voice,
        "voice": {
            "collapsed": collapsed,
            "collapsed_persona_id": voice if collapsed else None,
            "audience_persona": None if collapsed else {"id": voice, "why": "audience fit"},
            "topic_persona": {"id": topic, "why": "topic fit"},
        },
        "resolved_audience": {"label": audience, "source": audience_source},
        "blend_directive": "Write in the owner voice. STYLE-INSPIRED, NEVER IMPERSONATION.",
        "task_personas": [{"seq": 1, "persona_id": "slide-copywriter"}],
        "catalog_version": "7",
        "context_hash": "rev-abc",
    }


# ---------------------------------------------------------------------------
# B1/B2 — three distinct identities: audience voice, topic/craft, executor
# ---------------------------------------------------------------------------
def test_decision_names_three_distinct_identities():
    d = pd.build(_bundle(), phase="P4-COPY", executor="slide-copywriter",
                 executor_source="policy.execution_specialist",
                 revision="rev-abc", revision_source="catalog-7",
                 source="local")
    # audience voice (what the reader hears)
    assert d["voice"] == "td-jakes-instinct"
    # topic / craft expertise (a DIFFERENT expert)
    assert d["topic"] == "miller-building-storybrand"
    # executor (who performs the work) — never conflated with either
    assert d["executor"] == "slide-copywriter"
    assert d["executor"] != d["voice"]
    assert d["task_experts"] == ["slide-copywriter"]
    assert d["audience"] == "pastors"
    assert d["audience_source"] == "onboarding_icp"
    assert d["revision"] == "rev-abc"
    assert d["source"] == "local"
    assert d["digest"] and len(d["digest"]) == 64
    assert d["decision_id"].startswith("pd-")


def test_executor_cannot_overwrite_a_chosen_voice():
    """A director/routing label passed as executor must not touch the voice."""
    d = pd.build(_bundle(voice="client-owner-voice"), phase="P4-COPY",
                 executor="Director of Presentations", source="local")
    assert d["voice"] == "client-owner-voice"
    assert d["executor"] == "Director of Presentations"


def test_single_expert_fills_compatible_roles():
    """A collapsed persona is BOTH the audience voice and the topic expert —
    compatible, not a conflict (and not a degraded record)."""
    d = pd.build(_bundle(voice="one-expert", topic="one-expert", collapsed=True),
                 phase="P4-COPY", executor="slide-copywriter", source="local")
    assert d["voice"] == "one-expert"
    assert d["topic"] == "one-expert"
    assert pd.is_degraded(d) is False


# ---------------------------------------------------------------------------
# B3 — the recorded decision is compared to what is in force at completion
# ---------------------------------------------------------------------------
def test_matching_decision_has_no_contradiction():
    b = _bundle()
    d = pd.build(b, phase="P4-COPY", revision="rev-abc", source="local")
    assert pd.compare(d, b, live_revision="rev-abc") == []


def test_changed_bundle_digest_is_a_contradiction():
    d = pd.build(_bundle(), phase="P4-COPY", revision="rev-abc", source="local")
    mutated = _bundle()
    mutated["blend_directive"] += " (edited)"
    problems = pd.compare(d, mutated, live_revision="rev-abc")
    assert problems and "digest changed" in problems[0]


def test_moved_audience_revision_is_a_contradiction():
    """Same stored pair, but the LIVE intake rebuilt from a new audience —
    exactly the case a self-consistent stored copy cannot catch."""
    b = _bundle()
    d = pd.build(b, phase="P4-COPY", revision="rev-abc", source="local")
    problems = pd.compare(d, b, live_revision="rev-NEW-audience")
    assert problems and "input revision changed" in problems[0]


def test_unrebuilt_context_is_undetermined_not_a_contradiction():
    b = _bundle()
    d = pd.build(b, phase="P4-COPY", revision="rev-abc", source="local")
    assert pd.compare(d, b, live_revision="") == []


def test_absent_decision_is_not_a_contradiction():
    """Legacy bundles predate the record: absence is unrecorded, not a fail —
    and never approval either (is_degraded says so)."""
    assert pd.compare(None, _bundle(), live_revision="rev-abc") == []
    assert pd.is_degraded(None) is True


# ---------------------------------------------------------------------------
# B4 — fallback visibility
# ---------------------------------------------------------------------------
def test_absent_bundle_is_degraded_and_says_so():
    d = pd.build({}, phase="P4-COPY", source="absent")
    assert d["source"] == "absent"
    assert pd.is_degraded(d) is True
    line = pd.provenance_line(d)
    assert "state=DEGRADED" in line and "voice=none" in line


def test_legacy_marker_is_absent_not_local():
    """gov. The flag-off legacy-intake-tone marker carries no voice: it must
    record as absent (a visible fallback), never as a resolved local voice."""
    from presentation_job import persona as persona_mod
    assert persona_mod._decision_source(
        {"persona_governance": "legacy-intake-tone", "phase_id": "P4-COPY"}
    ) == "absent"
    assert persona_mod._decision_source(_bundle()) == "local"


def test_provenance_line_names_everything_the_owner_needs():
    d = pd.build(_bundle(), phase="P4-COPY", executor="slide-copywriter",
                 override="client-owner-voice", override_source="client-choice",
                 revision="rev-abc", source="local")
    line = pd.provenance_line(d)
    for frag in ("state=approved", "voice=td-jakes-instinct",
                 "executor=slide-copywriter", "audience=pastors",
                 "audience_source=onboarding_icp", "topic=miller-building-storybrand",
                 "override=client-owner-voice", "revision=rev-abc"):
        assert frag in line


# ---------------------------------------------------------------------------
# The service attaches the record to a real receipt (end to end, hermetic)
# ---------------------------------------------------------------------------
def test_service_receipt_carries_the_decision(tmp_path):
    svc = PersonaService(RESOURCES, storage=FileStorage(tmp_path))
    ctx = PersonaContext(company_id="acme-co", presentation_id="deck-q3",
                         run_id="run-1", audience="pastors", topic="stewardship",
                         offer="give", role="slide-copywriter", phase="P4-COPY",
                         hermetic=True)
    receipt = svc.resolve(ctx)
    d = (receipt.bundle or {}).get(pd.DECISION_KEY)
    assert isinstance(d, dict), "every resolved receipt must carry the decision"
    assert d["voice"] == receipt.voice_persona_id
    assert d["executor"] == receipt.policy["execution_specialist"]
    assert d["executor"] != d["voice"]              # routing != client voice
    assert d["revision"] == receipt.context_hash
    assert d["digest"]
    assert pd.compare(d, receipt.bundle, live_revision=receipt.context_hash) == []
    # The receipt still round-trips through its stored JSON (additive key).
    again = svc.cached_receipt(ctx)
    assert again is not None
    assert (again.bundle or {}).get(pd.DECISION_KEY, {}).get("decision_id") == d["decision_id"]


def test_human_gate_receipt_is_not_turned_into_an_approved_voice(tmp_path):
    svc = PersonaService(RESOURCES, storage=FileStorage(tmp_path))
    ctx = PersonaContext(company_id="acme-co", presentation_id="deck-q3",
                         run_id="run-1", phase="P-STYLE-PICK", hermetic=True)
    receipt = svc.resolve(ctx)
    assert receipt.no_persona_required is True
    assert pd.is_degraded((receipt.bundle or {}).get(pd.DECISION_KEY)) is True


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))

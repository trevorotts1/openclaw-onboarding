"""Per-phase persona policy — execution specialist vs client voice (PRES-053).

Two independent dimensions, never conflated:

  * execution_persona — the craft specialist that OWNS the work process
    (the manifest owning_role; a Skill23 task persona for the phase job).
  * client_voice — the audience-facing blended voice governing WRITTEN
    output (Skill23 voice/topic blend; Skill51 governed_phase_voice for
    the four narrative phases).

Policy kinds:
  * "governed-blend" — client-facing copy: resolve the full blend bundle
    and attach the relevant sections to the work unit.
  * "execution-only" — research/render/ops phases: execution specialist
    only, no audience voice (mirrors the blender's non-content branch).
  * "qc-independent" — QC phases: an independent reviewer persona that
    MUST differ from the producing phase's voice.
  * "human-gate" — owner-gateway phases: no persona resolution; the owner
    decides (style pick, intake confirm).
  * "approved-transport" — brief-emit phases: they never write client
    words; they carry already-approved copy bytes forward, so the rule is
    verify-the-digest and do not rewrite (if a caller ever emits words
    instead, that caller needs the governed blend).
  * "missing-policy" — no entry in this table for the phase. The caller
    gets a diagnostic, never an unnamed executor and never a silent
    voice-off.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional

# The four Skill51 narrative phases (blend_voice_governance.PHASES) mapped
# from pipeline phase ids (presentation_job.persona.BLEND_PHASE_FOR).
NARRATIVE_PHASE_FOR = {
    "P-SP-STRUCTURE": "avatar-section",
    "P4-COPY": "signature-story",
    "P-SP-P3-HYGIENE": "transformational-teaching",
    "P4-PROMPT": "purpose-pitch",
}

NARRATIVE_PHASES = ("avatar-section", "signature-story",
                    "transformational-teaching", "purpose-pitch")

# Phases whose artifact is client-facing written copy/speech/page/VSL and
# therefore needs the governed blend voice (beyond the four narrative
# phases, which always resolve).
GOVERNED_BLEND_PHASES = frozenset({
    "P-SP-STRUCTURE",
    "P4-COPY",
    "P-SP-P3-HYGIENE",
    "P4-PROMPT",
    "P-U-SALES-COPY",
    "P-U-CHECKOUT-COPY",
    "P-U-VSL-COPY",
    "P-U-VSL-RESEARCH",
    "P9-SPEECH",
    "P9.1-SPEECH-PDF",
    "P7-TELEPROMPTER",
    "P9-SPEECH-WEBINAR-INTRO",
    "P8.2-GUIDE",
    "P8.25-WORKBOOK",
    "P8.4-FISH-TAG",
    "P-CONVERTER",
})

# QC phases: independent reviewer, must differ from the producer voice.
QC_PHASES = frozenset({
    "P1Q-COPY-QC",
    "P-TYPO-QC",
    "P-PROMPT-QC",
    "P-IMAGE-QC",
    "P-SPEECH-QC",
    "P-SHIFT-QC",
    "P-QC-AGGREGATE",
    "P-U-QC",
    "P-BUNDLE-GATE",
})

# Owner-gateway phases: a human decides; no persona resolution.
HUMAN_GATE_PHASES = frozenset({
    "P-STYLE-PICK",
    "P0A-INTAKE",
})

# Phases whose artifact is APPROVED BYTES carried forward, not words this
# job writes: the page-brief seam embeds the run's own copy artifacts
# verbatim with their sha256 (page_brief.py copy_blocks). The voice rule is
# therefore "verify the digest, do not rewrite" — a rewrite would break the
# digest and every downstream binding.
APPROVED_TRANSPORT_PHASES = frozenset({
    "P-U-BRIEF-SALES",
    "P-U-BRIEF-VSL",
})

# Execution specialist per pipeline phase (manifest owning_role verbatim).
# Source: universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json.
# Joined on the exact phase id; the base count is NOT pinned here — the
# manifest is the count (test_policy_covers_all_manifest_phases derives it).
EXECUTION_SPECIALIST_FOR: Dict[str, str] = {
    "P-CONVERTER": "content-to-presentation-architect",
    "P-0.5-RESEARCH": "deep-research-specialist-presentations",
    "P0A-INTAKE": "director-of-presentations",
    "P-SP-CLAIM": "signature-presentation-architect",
    "P-SP-INTAKE": "signature-presentation-architect",
    "P-SP-INTAKE-TRACE": "signature-presentation-architect",
    "P0B-PRIORITY": "attention-content-strategist",
    "P3-ARC": "offer-price-strategist",
    "P-3.5-RESEARCH-MAP": "deep-research-specialist-presentations",
    "P-U-SALES-COPY": "slide-copywriter",
    "P-U-CHECKOUT-COPY": "slide-copywriter",
    "P-U-VSL-RESEARCH": "deep-research-specialist-presentations",
    "P-U-VSL-COPY": "slide-copywriter",
    "P-U-BRIEF-SALES": "media-librarian-ghl-updater",
    "P-U-BRIEF-VSL": "media-librarian-ghl-updater",
    "P4-COPY": "slide-copywriter",
    "P-SP-STRUCTURE": "signature-presentation-architect",
    "P-SP-P3-HYGIENE": "qc-specialist-signature-presentations",
    "P1Q-COPY-QC": "qc-specialist-presentations",
    "PF-DESIGN": "typography-architect",
    "P-TYPO-QC": "qc-specialist-typography-presentations",
    "P4-PROMPT": "prompt-author-presentations",
    "P-PROMPT-QC": "qc-specialist-prompt-presentations",
    "P-STYLE-PREVIEW": "slide-image-creator",
    "P-STYLE-SPEC": "brand-steward",
    "P-STYLE-PICK": "brand-steward",
    "P4-RENDER": "slide-image-creator",
    "P-IMAGE-QC": "qc-specialist-image-presentations",
    "P-U-FORM-GATE": "media-librarian-ghl-updater",
    "P-U-GHL-SALES": "media-librarian-ghl-updater",
    "P-U-GHL-VSL": "media-librarian-ghl-updater",
    "P-SHIFT-QC": "qc-specialist-presentations",
    "P8-ASSEMBLE": "pptx-assembly-specialist",
    "P8.1-PDF-EXPORT": "pptx-assembly-specialist",
    "P8.15-MOTION": "pptx-assembly-specialist",
    "P8.2-GUIDE": "presenters-guide-specialist",
    "P8.25-WORKBOOK": "pptx-assembly-specialist",
    "P8.3-INFOGRAPHIC": "slide-image-creator",
    "P9-SPEECH": "presenters-speech-writer",
    "P8.4-FISH-TAG": "fish-audio-expression-specialist",
    "P9-SPEECH-WEBINAR-INTRO": "audio-demonstration-specialist",
    "P9.1-SPEECH-PDF": "presenters-speech-writer",
    "P-SPEECH-QC": "qc-specialist-speech-presentations",
    "P-QC-AGGREGATE": "qc-specialist-presentations",
    "P9.5-NOTES-SYNC": "pptx-assembly-specialist",
    "P-U-SALES-BUILD": "media-librarian-ghl-updater",
    "P-U-CHECKOUT-BUILD": "media-librarian-ghl-updater",
    "P-U-FORM-CHECKOUT": "media-librarian-ghl-updater",
    "P-U-COLLATERAL": "delivery-concierge",
    "P9.2-GHL-UPLOAD": "media-librarian-ghl-updater",
    "P9.6-WEBINAR-VIDEO": "media-librarian-ghl-updater",
    "P-U-VSL-BUILD": "media-librarian-ghl-updater",
    "P7-TELEPROMPTER": "presenters-speech-writer",
    "P9-DELIVER": "audio-demonstration-specialist",
    "P-U-QC": "qc-specialist-presentations",
    "P-BUNDLE-GATE": "pptx-assembly-specialist",
}

# Producer phase per QC phase — the QC voice must differ from this voice.
QC_PRODUCER_FOR: Dict[str, str] = {
    "P1Q-COPY-QC": "P4-COPY",
    "P-TYPO-QC": "PF-DESIGN",
    "P-PROMPT-QC": "P4-PROMPT",
    "P-IMAGE-QC": "P4-RENDER",
    "P-SPEECH-QC": "P9-SPEECH",
    "P-SHIFT-QC": "P0B-PRIORITY",
    "P-QC-AGGREGATE": "",
    "P-U-QC": "P-U-SALES-BUILD",
    "P-BUNDLE-GATE": "P9-DELIVER",
}

# Motion audit: the phase's execution owner is the manifest's
# pptx-assembly-specialist, and that same role IS the assembly producer
# (P8-ASSEMBLE). So an audit by that identity would grade its own work:
# P8.15-MOTION therefore takes an independent reviewer drawn from a
# different qualified craft role, and the receipt records the producer it
# must differ from.
MOTION_PHASE_ID = "P8.15-MOTION"
MOTION_PRODUCER_PHASE = "P8-ASSEMBLE"
# Qualified, motion-aware reviewers that are never the assembly producer.
# Ordered: the first is used unless the caller names another.
MOTION_REVIEWER_ROLES = ("qc-specialist-presentations",
                         "qc-specialist-image-presentations")


def _manifest_path() -> Optional[Path]:
    """The canonical presentation manifest, when this package can see it.

    Resolved by walking up from this file (scripts/presentation_job/
    persona_service -> repo root), the same layout the tests use. Returns
    None in a vendored copy that carries no manifest; callers then keep
    the packaged tables (never a fabricated reading).
    """
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = (parent / "universal-sops" / "presentation-slide-craft"
                     / "PIPELINE-MANIFEST.json")
        if candidate.is_file():
            return candidate
    return None


def _manifest_phases() -> Dict[str, dict]:
    """Phase id -> manifest row. Empty when no manifest is reachable."""
    path = _manifest_path()
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {p["id"]: p for p in data.get("phases") or []
            if isinstance(p, dict) and p.get("id")}


def policy_table() -> Dict[str, dict]:
    """Every ACTIVE phase's policy, exactly once, joined on the exact phase
    id of the live manifest. The manifest is the phase universe and the
    count (never a hard-coded total); each row is the same dict
    policy_for_phase returns, with the manifest's owning_role and sop_refs
    attached. A manifest phase with no policy is emitted as an explicit
    missing-policy row, so drift is visible instead of silent."""
    rows: Dict[str, dict] = {}
    phases = _manifest_phases()
    if not phases:
        # No manifest reachable: evaluate the packaged universe so coverage
        # is never an empty success (Z14-D1).
        for phase_id in all_policy_phases():
            rows[phase_id] = dict(policy_for_phase(phase_id))
        return rows
    for phase_id, row in phases.items():
        policy = dict(policy_for_phase(phase_id))
        policy["owning_role"] = row.get("owning_role", "")
        policy["sop_refs"] = list(row.get("sop_refs") or [])
        rows[phase_id] = policy
    return rows


def missing_policy_phases() -> List[str]:
    """Active manifest phases with no policy entry — the drift signal."""
    return sorted(p for p, row in policy_table().items()
                  if row.get("kind") == "missing-policy")


def policy_source() -> Dict[str, str]:
    """Where the policy came from and its revision, for downstream owners.

    revision is the content digest of the packaged tables plus the manifest
    version when reachable, so a consumer (Skill 16 packaging) can tell
    whether the policy it shipped is the policy this run used."""
    import hashlib
    body = json.dumps({
        "execution": EXECUTION_SPECIALIST_FOR,
        "governed_blend": sorted(GOVERNED_BLEND_PHASES),
        "qc": sorted(QC_PHASES),
        "qc_producer": QC_PRODUCER_FOR,
        "human_gate": sorted(HUMAN_GATE_PHASES),
        "approved_transport": sorted(APPROVED_TRANSPORT_PHASES),
        "narrative": NARRATIVE_PHASE_FOR,
        "motion_reviewers": list(MOTION_REVIEWER_ROLES),
    }, sort_keys=True, separators=(",", ":"))
    manifest = _manifest_path()
    return {
        "module": "presentation_job.persona_service.policy",
        "manifest": str(manifest) if manifest else "",
        "revision": hashlib.sha256(body.encode("utf-8")).hexdigest(),
    }


def policy_for_phase(phase_id: str) -> dict:
    """Return the persona policy for any pipeline phase.

    Never raises. A phase with no entry in this table gets an explicit
    "missing-policy" diagnostic: no fabricated specialist and no silent
    drop of the voice requirement (a fail-closed signal the caller must
    surface, not an execution-only pass).
    """
    if phase_id in HUMAN_GATE_PHASES:
        return {
            "phase": phase_id,
            "kind": "human-gate",
            "execution_specialist": EXECUTION_SPECIALIST_FOR.get(phase_id, ""),
            "client_voice": False,
            "narrative_phase": NARRATIVE_PHASE_FOR.get(phase_id, ""),
            "note": "owner gateway decides; no persona resolution",
        }
    if phase_id in APPROVED_TRANSPORT_PHASES:
        return {
            "phase": phase_id,
            "kind": "approved-transport",
            "execution_specialist": EXECUTION_SPECIALIST_FOR.get(phase_id, ""),
            "client_voice": False,
            "carries_approved_bytes": True,
            "voice_rule": "verify the approved copy's digest; never rewrite "
                          "it (a rewrite breaks every downstream binding)",
            "narrative_phase": NARRATIVE_PHASE_FOR.get(phase_id, ""),
            "note": "brief emit; approved copy travels forward verbatim",
        }
    if phase_id == MOTION_PHASE_ID:
        return {
            "phase": phase_id,
            "kind": "qc-independent",
            "execution_specialist": EXECUTION_SPECIALIST_FOR.get(phase_id, ""),
            "client_voice": False,
            "independent_of": MOTION_PRODUCER_PHASE,
            "producer_role": EXECUTION_SPECIALIST_FOR.get(
                MOTION_PRODUCER_PHASE, ""),
            "reviewer_roles": list(MOTION_REVIEWER_ROLES),
            "narrative_phase": "",
            "note": "motion audit; the assembly producer may not approve its "
                    "own work, so a different qualified reviewer signs",
        }
    if phase_id in QC_PHASES:
        return {
            "phase": phase_id,
            "kind": "qc-independent",
            "execution_specialist": EXECUTION_SPECIALIST_FOR.get(phase_id, ""),
            "client_voice": False,
            "independent_of": QC_PRODUCER_FOR.get(phase_id, ""),
            "narrative_phase": "",
            "note": "independent reviewer; must differ from producer voice",
        }
    if phase_id in GOVERNED_BLEND_PHASES:
        return {
            "phase": phase_id,
            "kind": "governed-blend",
            "execution_specialist": EXECUTION_SPECIALIST_FOR.get(phase_id, ""),
            "client_voice": True,
            "narrative_phase": NARRATIVE_PHASE_FOR.get(phase_id, ""),
            "note": "execution specialist does the work; blended client voice governs the words",
        }
    specialist = EXECUTION_SPECIALIST_FOR.get(phase_id, "")
    if not phase_id:
        # No phase declared at all is not drift: a caller may resolve a
        # bare context. It gets execution-only with no pinned specialist.
        return {
            "phase": phase_id,
            "kind": "execution-only",
            "execution_specialist": "",
            "client_voice": False,
            "narrative_phase": "",
            "note": "no phase declared; no audience voice",
        }
    if not specialist:
        # No table entry AND no owning role: never invent one, never
        # silently downgrade to execution-only (which would drop the voice
        # requirement without a trace). The caller gets a named diagnostic.
        return {
            "phase": phase_id,
            "kind": "missing-policy",
            "execution_specialist": "",
            "client_voice": False,
            "narrative_phase": "",
            "diagnostic": (
                f"missing-policy: phase {phase_id!r} has no entry in "
                f"EXECUTION_SPECIALIST_FOR and no policy kind; the persona "
                f"policy table and the pipeline manifest have drifted. "
                f"Add the phase to policy.py (kind + owning role) before "
                f"running it — no owner is fabricated here."),
            "note": "missing policy — packaging drift, not a pass",
        }
    return {
        "phase": phase_id,
        "kind": "execution-only",
        "execution_specialist": specialist,
        "client_voice": False,
        "narrative_phase": "",
        "note": "craft/ops phase; no audience voice (blend non-content branch)",
    }


def all_policy_phases() -> List[str]:
    return sorted(set(EXECUTION_SPECIALIST_FOR)
                  | set(GOVERNED_BLEND_PHASES)
                  | set(QC_PHASES)
                  | set(HUMAN_GATE_PHASES)
                  | set(APPROVED_TRANSPORT_PHASES))


def unresolved_phases(phase_ids: List[str]) -> List[str]:
    """Phases with no pinned execution specialist — packaging drift signal."""
    return [p for p in phase_ids if p not in EXECUTION_SPECIALIST_FOR]

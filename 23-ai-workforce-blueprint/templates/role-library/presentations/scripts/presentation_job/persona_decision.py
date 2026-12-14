"""Z17 — the persona DECISION record: one small, digestable reference that
travels with a resolved persona bundle so the owner can tell an approved voice
from a routing label or a department default.

WHY THIS EXISTS
---------------
A card's ``persona`` field is a ROUTING label ("Director of Presentations"):
it says which worker takes the job, never which voice wrote the words. A
department default / house voice fills the same columns when nothing better
resolved. Both read back as "a persona", so the owner could not tell whether
the approved voice survived to the artifact.

This module builds ONE additive record and nothing else:

  {decision_id, revision, revision_source, executor, executor_source,
   audience, audience_source, topic, task_experts, override, override_source,
   source, digest, phase, recorded_at}

EVERY name is an existing field in the selection path, not new vocabulary:
  * revision / revision_source  — PersonaContext.context_hash() and the
    packaged catalog content_version() (the two halves persona_service
    already keys its receipt cache on).
  * executor                    — policy["execution_specialist"] (the craft
    specialist) and ctx.role. NEVER the client-facing voice.
  * audience / audience_source  — resolved_audience + its `source`
    (onboarding_icp | operator_confirmed | asked | n/a) or the explicit
    context override.
  * topic                       — topic_persona_id.
  * task_experts                — task_personas ids (task/section experts).
  * override                    — an owner-named voice (client_persona_id) or
    an explicit audience answer; override_source names where it came from.
  * source                      — the persona_bundle_ladder vocabulary:
    threaded | cc | local | absent. A local resolution is "local"; a bundle
    that never resolved is "absent", never silently upgraded.
  * digest                      — sha256 over the canonical bundle. The
    canonicalization is fixed here (sorted keys, compact separators, UTF-8
    kept literal, default=str) and is what persona_decision.compare() and
    prove-deck.py recompute; a mutation after the artifact was written shows
    up as a digest change, which is the whole point.

The record is ADDITIVE. Absent on any bundle produced before this module
existed; consumers must treat absence as "unrecorded", never as a pass and
never as a contradiction.

stdlib only; never raises out of build()/compare().
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

DECISION_KEY = "decision"
DECISION_SCHEMA = "persona-decision-v1"

# persona_bundle_ladder.py's acquisition vocabulary — reused, not re-invented.
SOURCE_ENUM = ("threaded", "cc", "local", "absent")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def bundle_digest(bundle: Any) -> Optional[str]:
    """Stable sha256 over a bundle. None when the bundle is not serializable
    (a digest that cannot be computed is unknown, never fabricated).

    The decision record itself is EXCLUDED from its own input: the record is
    stored inside the bundle, so digesting it whole would make every record
    contradict itself the moment it was attached (and churn on recorded_at).
    Everything else is covered, including unknown future keys."""
    if not isinstance(bundle, dict):
        return None
    payload = {k: v for k, v in bundle.items() if k != DECISION_KEY}
    try:
        blob = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, default=str).encode("utf-8")
    except (TypeError, ValueError):
        return None
    return hashlib.sha256(blob).hexdigest()


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ids(personas: Any) -> List[str]:
    out: List[str] = []
    if not isinstance(personas, list):
        return out
    for p in personas:
        pid = _text(p.get("persona_id")) if isinstance(p, dict) else _text(p)
        if pid:
            out.append(pid)
    return out


def build(bundle: Dict[str, Any], *, phase: str = "",
          executor: str = "", executor_source: str = "",
          audience: str = "", audience_source: str = "",
          override: str = "", override_source: str = "",
          revision: str = "", revision_source: str = "",
          source: str = "") -> Dict[str, Any]:
    """Build the decision record for `bundle`. Pure; no I/O; never raises.

    `source` defaults from the bundle's own provenance: a resolved bundle is
    "local" here (this service resolves in-process), and an empty bundle is
    "absent" — the two values an offline caller can honestly claim.
    """
    b = bundle if isinstance(bundle, dict) else {}
    voice = b.get("voice") if isinstance(b.get("voice"), dict) else {}
    if voice.get("collapsed"):
        voice_id = _text(voice.get("collapsed_persona_id"))
    else:
        voice_id = _text((voice.get("audience_persona") or {}).get("id")) \
            if isinstance(voice.get("audience_persona"), dict) else ""
    if not voice_id:
        voice_id = _text((voice.get("topic_persona") or {}).get("id")) \
            if isinstance(voice.get("topic_persona"), dict) else ""
    if not voice_id:
        voice_id = _text(b.get("persona_id"))

    topic_id = _text((voice.get("topic_persona") or {}).get("id")) \
        if isinstance(voice.get("topic_persona"), dict) else ""
    if not topic_id:
        topic_id = _text(b.get("topic_persona_id"))
    if not topic_id:
        # A collapsed persona fills the topic role too; it is compatible, not
        # a conflict (one expert may fill compatible roles).
        topic_id = voice_id

    resolved_audience = b.get("resolved_audience")
    if not audience:
        if isinstance(resolved_audience, dict):
            audience = _text(resolved_audience.get("label")
                             or resolved_audience.get("id")
                             or resolved_audience.get("value"))
        else:
            audience = _text(resolved_audience)
    if not audience_source:
        if isinstance(resolved_audience, dict):
            audience_source = _text(resolved_audience.get("source")) or "n/a"
        else:
            audience_source = "n/a" if not audience else "unrecorded"

    if not revision:
        revision = _text(b.get("context_hash"))
    if not revision_source:
        revision_source = _text(b.get("catalog_version"))

    digest = bundle_digest(b)
    src = _text(source) or ("absent" if not b else "local")
    if src not in SOURCE_ENUM:
        src = "unrecorded"

    id_input = "|".join((DECISION_SCHEMA, _text(phase), revision,
                         _text(voice_id), digest or ""))
    decision_id = "pd-" + hashlib.sha256(id_input.encode("utf-8")).hexdigest()[:16]

    return {
        "schema": DECISION_SCHEMA,
        "decision_id": decision_id,
        "phase": _text(phase),
        "revision": revision,
        "revision_source": revision_source,
        "executor": _text(executor),
        "executor_source": _text(executor_source),
        "voice": voice_id,
        "audience": audience,
        "audience_source": audience_source or "n/a",
        "topic": topic_id,
        "task_experts": _ids(b.get("task_personas")),
        "override": _text(override),
        "override_source": _text(override_source),
        "source": src,
        "digest": digest,
        "recorded_at": _now(),
    }


def is_degraded(decision: Any) -> bool:
    """True when the record proves a fallback or an unresolved voice: no
    voice, no digest, or a source that resolved nothing. A degraded decision
    must be shown as degraded — never rendered as an approved voice."""
    if not isinstance(decision, dict):
        return True
    return (not _text(decision.get("voice"))
            or not _text(decision.get("digest"))
            or _text(decision.get("source")) == "absent")


def compare(decision: Any, bundle: Dict[str, Any],
            live_revision: str = "") -> List[str]:
    """Compare a recorded decision against what is in force NOW.

    Two independent checks, both about the same question — did the approved
    voice attach to the deliverable?

      * digest    — the bundle today vs the bundle the phase recorded. A
                    change means the artifact was written under a different
                    voice than the run now claims.
      * revision  — `live_revision` is the input revision recomputed from the
                    CURRENT sealed intake (persona_context.build_persona_context).
                    A change means the audience/topic/offer moved after the
                    phase ran, so the dependent client wording (and any
                    approval of it) is stale even though the stored pair still
                    agrees with itself. Pass "" when the live context could not
                    be rebuilt — undetermined is never a contradiction.

    Returns the contradictions (empty = consistent). Absence of a decision is
    NOT a contradiction (legacy bundles predate the record); the caller reports
    that separately.
    """
    if not isinstance(decision, dict):
        return []
    problems: List[str] = []
    recorded = _text(decision.get("digest"))
    current = bundle_digest(bundle if isinstance(bundle, dict) else {})
    if recorded and current and recorded != current:
        problems.append(
            "persona decision digest changed after the phase recorded it "
            f"(recorded {recorded[:16]}…, current {current[:16]}…): the "
            "artifact was written under a different voice than the run now claims")
    rec_rev = _text(decision.get("revision"))
    cur_rev = _text(live_revision)
    if rec_rev and cur_rev and rec_rev != cur_rev:
        problems.append(
            "persona decision input revision changed after the phase recorded "
            f"it (recorded {rec_rev[:16]}…, live intake now {cur_rev[:16]}…): "
            "dependent client wording and its approvals are stale and must be "
            "invalidated and re-run")
    return problems


def provenance_line(decision: Any) -> str:
    """One description line for a CC card. Names every identity the owner
    needs, and says DEGRADED when the record proves a fallback."""
    if not isinstance(decision, dict):
        return ""
    state = "DEGRADED" if is_degraded(decision) else "approved"
    parts = [
        f"Persona decision: {_text(decision.get('decision_id')) or 'unrecorded'}",
        f"state={state}",
        f"source={_text(decision.get('source')) or 'unrecorded'}",
        f"voice={_text(decision.get('voice')) or 'none'}",
        f"executor={_text(decision.get('executor')) or 'none'}",
        f"audience={_text(decision.get('audience')) or 'none'}",
        f"audience_source={_text(decision.get('audience_source')) or 'n/a'}",
        f"topic={_text(decision.get('topic')) or 'none'}",
        "task_experts=" + (",".join(decision.get("task_experts") or []) or "none"),
        f"override={_text(decision.get('override')) or 'none'}",
        f"revision={_text(decision.get('revision')) or 'none'}",
        f"digest={(_text(decision.get('digest')) or 'none')[:16]}",
    ]
    return " ".join(parts)

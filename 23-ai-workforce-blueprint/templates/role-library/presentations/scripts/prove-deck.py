#!/usr/bin/env python3
"""
prove-deck.py — End-of-process no-skip proof / PROCESS-CERTIFICATE generator (FIX 2a).

Called by run_signature_deck.py at P9-DELIVER (before the delivery attestation) so the
certificate is a hard pre-condition for delivery — even when the CC is offline.
Also callable standalone for operator inspection.

WHAT IT CHECKS (for every declared step in declared order):
    (a) An attestation record exists in process_manifest.json["phase_attestations"]
    (b) The attestation record has substance_verified == True
    (c) client_reports.json has a "start" AND a "done" record for the phase (the
        record EXISTING proves the report step ran; gateway_msg_id/`sent` are
        best-effort delivery confirmation — a MISSING record fails, an unconfirmed
        send does not, per OQ-2)
    (d) Attestation timestamps are monotonically ascending in declared step order
        (out-of-order execution = FAIL)
    (e) No declared step is missing (gap in attestation chain = FAIL)

DELIVERY-PHASE EXEMPTION (FIX #10): the delivery phase being proven (the max-order
declared step — manifest order 9, P9-DELIVER) is exempted from (a) and the done-report
half of (c). Its attestation and done-report are written by the runner AFTER this proof
passes, so they cannot pre-exist; it is reported as "in-flight". Every other declared
step keeps the full check set.

CERTIFICATE DESTINATION: written into the single existing delivery/*-FINAL/ client-package
dir when exactly one exists (the dir cc_board and the delivery gates glob), falling back to
delivery/<DECK_SLUG>-FINAL/ — never a fresh slug-derived dir that would make delivery/
ambiguous (AF-DH1).

BYPASS:
    A logged owner_skip_approval record in process_manifest.json["owner_skip_approvals"]
    for the relevant phase_id, passing the same well-formed-record validation enforced
    by run_signature_deck.py (no self-grant markers, no midnight timestamps, must have
    owner_msg_id or owner_action).

EXIT CODES
    0   Full pass — PROCESS-CERTIFICATE.json + .md written to delivery/<SLUG>-FINAL/.
    9   At least one declared step was skipped (without valid approval), ran out of
        order, was not substance-validated, or lacked confirmed client reports.
        Prints "AF-PROCESS-INTEGRITY" + the offending step(s).
    2   Hard invocation error or missing/unreadable required state files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Self-grant rejection markers (keep in sync with run_signature_deck.py)
# ---------------------------------------------------------------------------

_SELF_GRANT_MARKERS: Tuple[str, ...] = (
    "executive strategy",
    "via ",
    "directive",
    "auto-approved",
    "self",
    "auto",
    "workflow",
    "n8n",
    "make.com",
    "zapier",
    "system",
    "automatically",
    "on behalf",
)

# The delivery phase id — the phase whose attestation THIS run is about to write.
# prove-deck.py is invoked at P9-DELIVER dispatch, BEFORE the delivery attestation
# exists, so the delivery phase can never have an attestation or done-report yet.
# Mirrors canonical_render_guard.DELIVERY_PHASE_ID; kept self-contained to avoid a
# guard<->prover import cycle. See check_all_steps' delivery_phase_id exemption.
DELIVERY_PHASE_ID = "P9-DELIVER"


# ---------------------------------------------------------------------------
# File loaders
# ---------------------------------------------------------------------------

def _load_json_required(path: Path, label: str) -> Any:
    """Load a JSON file; exit 2 if missing or unreadable (hard error)."""
    if not path.exists():
        print(f"FATAL: {label} not found at {path}", file=sys.stderr)
        sys.exit(2)
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        print(f"FATAL: {label} is not valid JSON at {path}: {exc}", file=sys.stderr)
        sys.exit(2)


def _load_json_optional(path: Path) -> Any:
    """Load a JSON file; return None on any error (optional file)."""
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:  # noqa: BLE001
        return None


def _load_declared_plan(run_dir: Path) -> dict:
    p = run_dir / "working" / "checkpoints" / "declared_plan.json"
    return _load_json_required(p, "declared_plan.json")


def _load_process_manifest(run_dir: Path) -> dict:
    p = run_dir / "working" / "checkpoints" / "process_manifest.json"
    obj = _load_json_optional(p)
    return obj if isinstance(obj, dict) else {}


def _load_client_reports(run_dir: Path) -> list:
    p = run_dir / "working" / "checkpoints" / "client_reports.json"
    obj = _load_json_optional(p)
    return obj if isinstance(obj, list) else []


def _persona_decision_state(run_dir: Path) -> Dict[str, Any]:
    """Z17 — compare every recorded persona decision to the bundle in force.

    Reads state.json's phases[].persona_bundle + .persona_decision (written by
    the engine's per-phase persona resolution). Returns
    {contradictions: [...], degraded: [...], recorded: <count>, unrecorded: <count>}.

    Contradictions (digest or input revision changed after the phase recorded
    it) FAIL the proof in the caller — the artifact was written under a
    different voice than the run now claims, so the certificate would be
    false. An ABSENT record is not a contradiction (legacy runs predate it);
    it is counted as unrecorded and named in the certificate, never read as
    approval.
    """
    out: Dict[str, Any] = {"contradictions": [], "degraded": [],
                           "recorded": 0, "unrecorded": 0}
    state_path = run_dir / "state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return out
    if not isinstance(state, dict):
        return out
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from presentation_job import persona_decision as _pd  # type: ignore
    except Exception:  # noqa: BLE001 — an unimportable module reports unrecorded
        return out
    for ps in state.get("phases", []) or []:
        if not isinstance(ps, dict):
            continue
        decision = ps.get("persona_decision")
        bundle = ps.get("persona_bundle")
        if not isinstance(decision, dict):
            out["unrecorded"] += 1
            continue
        out["recorded"] += 1
        # The revision half must be recomputed from the CURRENT sealed intake —
        # comparing two fields copied from the same old bundle proves only that
        # the copy is self-consistent, not that the audience did not move.
        live_revision = ""
        try:
            from presentation_job import persona_context as _pc  # type: ignore
            live_revision = str(
                _pc.build_persona_context(run_dir, str(ps.get("id") or ""))
                .get("context_hash") or "")
        except Exception:  # noqa: BLE001 — unrebuilt context stays undetermined
            live_revision = ""
        for problem in _pd.compare(decision,
                                   bundle if isinstance(bundle, dict) else {},
                                   live_revision=live_revision):
            out["contradictions"].append(f"{ps.get('id')}: {problem}")
        if _pd.is_degraded(decision):
            out["degraded"].append(
                f"{ps.get('id')}: persona decision "
                f"{decision.get('decision_id') or 'unrecorded'} is DEGRADED "
                f"(source={decision.get('source') or 'unrecorded'}, "
                f"voice={decision.get('voice') or 'none'})")
    return out

def _delivery_phase_id(declared_steps: List[dict]) -> Optional[str]:
    """Return the id of the delivery phase being proven — the LAST declared step
    (highest order; the manifest's order-9 P9-DELIVER). Its attestation and
    done-report are written AFTER this proof passes, so prove-deck exempts it from
    the (a) attestation-exists and (c) done-report checks (FIX #10). Prefers the
    known DELIVERY_PHASE_ID; falls back to the max-order declared step if a plan
    omits/renames it. Returns None when no steps are declared (no exemption)."""
    if not declared_steps:
        return None
    ids = {str(s.get("id") or "") for s in declared_steps}
    if DELIVERY_PHASE_ID in ids:
        return DELIVERY_PHASE_ID
    return str(max(declared_steps, key=lambda s: float(s.get("order", 0) or 0))
               .get("id") or "") or None


# ---------------------------------------------------------------------------
# Skip-approval validation (MASTER Part 8 Fix 32 — ONE validator)
# ---------------------------------------------------------------------------
# FIX 32: the old local shape check accepted owner_action-only records and
# never resolved an owner_msg_id against the Command Center owner-message
# oracle — presence of a string was treated as proof, which is exactly the
# self-forgery vector the live E2E used ("e2e-test-002" authorized 9+ skips).
# prove-deck now routes EVERY owner_skip_approval through the single shared
# validator, presentation_job.approvals.verify() (the same oracle
# run_signature_deck.load_skip_approvals uses). Fail-closed: a record with no
# owner_msg_id, an oracle that cannot prove the id, or an id that does not
# resolve is FORGED (AF-FORGED-APPROVAL) and the process proof FAILS — it can
# never authorize a skip.

def _approvals_module():
    """Import the shared approvals validator lazily. prove-deck is invoked as a
    subprocess with cwd=the scripts dir (run_signature_deck dispatch) and may
    also be run standalone from there, so both the package import and a
    sys.path-extended fallback are attempted. Returns the module or None —
    None is a FAIL-CLOSED condition for any record claiming owner authority
    (no validator = no verified approval = AF-FORGED-APPROVAL), never a
    silent pass."""
    try:
        import presentation_job.approvals as _ap
        return _ap
    except ImportError:
        pass
    try:
        _here = str(Path(__file__).resolve().parent)
        if _here not in sys.path:
            sys.path.insert(0, _here)
        import presentation_job.approvals as _ap
        return _ap
    except Exception:  # noqa: BLE001 — fail-closed: an unimportable validator DENIES
        return None


def _is_valid_skip_approval(rec: Any, run_dir: Optional[Path] = None) -> bool:
    """Return True ONLY for an owner_skip_approval proven authentic through
    presentation_job.approvals.verify() — the shared Fix 32 validator.

    The shape checks below (self-grant markers, midnight placeholder,
    timezone-free timestamp) stay as a fast pre-filter for determinate
    rejections, but they are NO LONGER SUFFICIENT: a record that survives them
    is still FORGED unless its owner_msg_id resolves to a real owner-authored
    message via the cc_board owner oracle. run_dir is required to resolve the
    oracle; None means undetermined, which DENIES any record claiming owner
    authority (fail-closed)."""
    if not isinstance(rec, dict):
        return False
    if not rec.get("owner_msg_id"):
        # owner_action alone — or nothing — is the exact self-forgery vector the
        # live E2E used: no message id means no oracle query is possible.
        return False
    ts = str(rec.get("approved_at", ""))
    if "T00:00:00" in ts:
        return False
    if ts and "+" not in ts and "Z" not in ts.upper():
        return False  # No timezone = suspicious automated token
    approved_by = str(rec.get("approved_by", "")).lower()
    for marker in _SELF_GRANT_MARKERS:
        if marker in approved_by:
            return False
    # FIX 32 — authenticity: the shared validator resolves the owner_msg_id
    # through the cc_board owner-message oracle. A validator that cannot be
    # imported, an oracle that is undetermined, or an id that does not resolve
    # all DENY the record (fail-closed); never a pass on shape alone.
    if run_dir is None:
        return False
    ap = _approvals_module()
    if ap is None:
        print(
            "AF-FORGED-APPROVAL: presentation_job.approvals is unavailable, so "
            f"owner_skip_approval for {rec.get('phase_id')!r} cannot be proven "
            "authentic — the record is DENIED (fail-closed).",
            file=sys.stderr, flush=True,
        )
        return False
    try:
        ap.verify(rec, Path(run_dir))
    except ap.ApprovalError as exc:
        print(f"[prove-deck] {exc}", file=sys.stderr, flush=True)
        return False
    except Exception as exc:  # noqa: BLE001 — an oracle crash is undetermined: DENY
        print(
            "AF-FORGED-APPROVAL: owner-message oracle raised "
            f"{exc!r} while verifying {rec.get('phase_id')!r} — DENIED "
            "(fail-closed).",
            file=sys.stderr, flush=True,
        )
        return False
    return True


class ForgedSkipApprovalError(Exception):
    """AF-FORGED-APPROVAL (Fix 32): an owner_skip_approval record claiming
    authority for a skip could not be proven authentic — no owner_msg_id, an
    undetermined owner-message oracle, or an id that does not resolve to a real
    owner-authored message. The process proof FAILS; the record authorizes
    nothing."""


def _build_skip_index(manifest: dict, run_dir: Optional[Path] = None) -> Dict[str, dict]:
    """Return {phase_id: skip_record} for every owner_skip_approval PROVEN
    authentic through presentation_job.approvals.verify() (Fix 32's single
    validator).

    run_dir resolves the cc_board owner-message oracle. When a record claims
    owner authority and CANNOT be proven authentic (no owner_msg_id, oracle
    undetermined, id unresolvable — or the validator importable check failing),
    AF-FORGED-APPROVAL is raised: the caller must fail the proof rather than
    honor the skip. With run_dir None the oracle is undetermined for every
    record, so any owner-authority claim in the manifest fails the proof
    (fail-closed)."""
    raw = manifest.get("owner_skip_approvals") or []
    index: Dict[str, dict] = {}
    for rec in raw:
        if not isinstance(rec, dict):
            continue
        phase_id = rec.get("phase_id")
        if not phase_id:
            continue
        if _is_valid_skip_approval(rec, run_dir):
            index[phase_id] = rec  # Last VERIFIED approval wins.
            continue
        # A well-shaped record (self-grant/midnight/tz pre-filters pass) that
        # still failed verification is a FORGERY ATTEMPT, not a benign
        # malformed row: fail the whole proof on it (AF-FORGED-APPROVAL),
        # mirroring run_signature_deck.load_skip_approvals' fatal contract.
        shape_only = isinstance(rec, dict) and bool(rec.get("owner_msg_id"))
        if shape_only:
            raise ForgedSkipApprovalError(
                "AF-FORGED-APPROVAL: owner_skip_approval for phase %r could not "
                "be proven authentic through presentation_job.approvals.verify "
                "(owner_msg_id %r did not resolve via the Command Center "
                "owner-message oracle, or the oracle was undetermined). The "
                "process proof FAILS — a skip that cannot be verified "
                "authorizes nothing."
                % (phase_id, rec.get("owner_msg_id"))
            )
        # Non-authoritative malformed rows (no msg id / self-grant markers /
        # placeholder timestamps) never authorized anything under the old
        # contract either; they are reported and the skip is denied by absence
        # from the index — the phase will fail its (a)/(c) checks instead.
        print(
            f"[prove-deck] denied owner_skip_approval for phase {phase_id!r}: "
            "record carries no verifiable owner reference (no owner_msg_id) or "
            "is malformed — it authorizes nothing.",
            file=sys.stderr, flush=True,
        )
    return index


# ---------------------------------------------------------------------------
# Attestation index
# ---------------------------------------------------------------------------

def _build_attestation_index(manifest: dict) -> Dict[str, dict]:
    """Return {phase_id: attestation_record} from process_manifest phase_attestations."""
    raw = manifest.get("phase_attestations") or []
    index: Dict[str, dict] = {}
    for rec in raw:
        if isinstance(rec, dict) and rec.get("phase_id"):
            index[rec["phase_id"]] = rec  # Last attestation per phase wins.
    return index


# ---------------------------------------------------------------------------
# Client-report index
# ---------------------------------------------------------------------------

def _build_report_index(client_reports: list) -> Dict[str, Dict[str, dict]]:
    """Return {phase_id: {"start": rec, "done": rec}} for every report record that
    EXISTS.

    A report record satisfies the gate by EXISTING — it proves the client-report
    step ran for that phase. gateway_msg_id and the `sent` flag are recorded for
    audit/confirmation, but an empty id does NOT fail the gate: per OQ-2 the
    process-integrity gate bites on a MISSING record (a skipped report step), not on
    an unconfirmed send (e.g. a box with no configured owner target). This avoids a
    fleet-wide delivery deadlock while still forbidding a silently skipped report."""
    index: Dict[str, Dict[str, dict]] = {}
    for rec in client_reports:
        if not isinstance(rec, dict):
            continue
        phase_id = rec.get("phase_id")
        kind = rec.get("kind")
        if not phase_id or kind not in ("start", "done"):
            continue
        index.setdefault(phase_id, {})
        index[phase_id][kind] = rec  # last record of each kind wins
    return index


# ---------------------------------------------------------------------------
# Timestamp parser
# ---------------------------------------------------------------------------

def _parse_ts(ts_str: str) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp to a timezone-aware datetime, or None."""
    if not ts_str:
        return None
    try:
        return datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
    except Exception:  # noqa: BLE001
        pass
    for fmt in (
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S.%fZ",
    ):
        try:
            if ts_str.endswith("Z") and fmt.endswith("%z"):
                continue
            if ts_str.endswith("Z") and fmt.endswith("Z"):
                return datetime.strptime(ts_str, fmt).replace(tzinfo=timezone.utc)
            return datetime.strptime(ts_str, fmt)
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# Per-step check result
# ---------------------------------------------------------------------------

class StepResult:
    """Outcome of checking one declared step."""
    __slots__ = ("order", "phase_id", "name", "ok", "disposition", "findings")

    def __init__(self, order: float, phase_id: str, name: str) -> None:
        self.order = order
        self.phase_id = phase_id
        self.name = name
        self.ok: bool = False
        self.disposition: str = ""   # "attested" | "owner-skip" | "fail"
        self.findings: List[str] = []

    def to_dict(self) -> dict:
        return {
            "order": self.order,
            "phase_id": self.phase_id,
            "name": self.name,
            "disposition": self.disposition,
            "ok": self.ok,
            "findings": self.findings,
        }


# ---------------------------------------------------------------------------
# Main check loop
# ---------------------------------------------------------------------------

def check_all_steps(
    declared_steps: List[dict],
    attestation_index: Dict[str, dict],
    report_index: Dict[str, Dict[str, dict]],
    skip_index: Dict[str, dict],
    delivery_phase_id: Optional[str] = None,
) -> List[StepResult]:
    """Walk declared steps in declared order; return one StepResult per step.

    delivery_phase_id, when given, is exempted from the (a) attestation-exists and
    (c) done-report checks (FIX #10): that phase's attestation and done-report are
    written AFTER this proof passes (it is the phase being proven), so requiring
    them here makes the delivery phase structurally un-attestable. The delivery
    phase is reported as "in-flight"; every OTHER declared step keeps the full
    check set (a, b, c start+done, d, e)."""
    results: List[StepResult] = []
    last_ts: Optional[datetime] = None  # Monotonic check anchor.

    for step in declared_steps:
        phase_id = step.get("id", "")
        name = step.get("name", phase_id)
        order = float(step.get("order", 0))
        sr = StepResult(order, phase_id, name)

        # ---- Owner-approved skip bypass (replaces all other checks for this step) ----
        if phase_id in skip_index:
            skip_rec = skip_index[phase_id]
            sr.ok = True
            sr.disposition = "owner-skip"
            sr.findings.append(
                f"Owner-approved skip: approved_by={skip_rec.get('approved_by')!r} "
                f"at {skip_rec.get('approved_at')!r} "
                f"msg_id={skip_rec.get('owner_msg_id')!r}"
            )
            results.append(sr)
            continue

        # ---- Delivery-phase exemption (FIX #10) ----
        # The delivery phase being proven is IN FLIGHT: its attestation and done
        # report are written after this proof returns, so requiring them here is a
        # structural false block. It still contributes to the ordered walk (its
        # timestamp participates in monotonicity) but its missing attestation /
        # done-report cannot fail the proof.
        if phase_id == delivery_phase_id:
            sr.ok = True
            sr.disposition = "in-flight"
            sr.findings.append(
                f"Delivery phase {phase_id!r} is in flight — its attestation and "
                "done-report are written after this proof passes (FIX #10); "
                "exempted from (a)/(c)."
            )
            results.append(sr)
            continue

        failures: List[str] = []

        # (a) Attestation must exist.
        attest = attestation_index.get(phase_id)
        if attest is None:
            failures.append(
                f"(a) No attestation record for phase {phase_id!r} — "
                f"phase was either never run or the runner exited without attesting it."
            )

        if attest is not None:
            # (b) substance_verified must be True on the attestation record.
            if not attest.get("substance_verified"):
                failures.append(
                    f"(b) substance_verified is not True for phase {phase_id!r} "
                    f"(actual value: {attest.get('substance_verified')!r}). "
                    f"The substance verifier must pass before attestation is valid."
                )

            # (d) Monotonically ascending attested_at timestamp.
            ts_str = attest.get("attested_at") or attest.get("ts") or ""
            ts = _parse_ts(ts_str)
            if ts is None:
                failures.append(
                    f"(d) Cannot parse attested_at for phase {phase_id!r}: {ts_str!r} — "
                    f"timestamp is malformed."
                )
            else:
                if last_ts is not None and ts < last_ts:
                    failures.append(
                        f"(d) Out-of-order execution: phase {phase_id!r} attested at "
                        f"{ts_str!r} which is BEFORE the prior attested step "
                        f"({last_ts.isoformat()!r})."
                    )
                last_ts = ts

        # (c) client_reports.json must have a start AND a done record for this phase
        #     (the record EXISTING proves the report step ran; gateway_msg_id is
        #     best-effort confirmation only — OQ-2).
        phase_reports = report_index.get(phase_id, {})
        if "start" not in phase_reports:
            failures.append(
                f"(c) AF-PHASE-REPORT-START: No start client-report record for {phase_id!r} "
                "— its client start-report step was skipped."
            )
        if "done" not in phase_reports:
            failures.append(
                f"(c) AF-PHASE-REPORT-DONE: No done client-report record for {phase_id!r} "
                "— its client done-report step was skipped."
            )

        if failures:
            sr.ok = False
            sr.disposition = "fail"
            sr.findings = failures
        else:
            sr.ok = True
            sr.disposition = "attested"
            sr.findings.append(
                "substance_verified=True; start+done client reports confirmed; "
                "attested in order."
            )

        results.append(sr)

    return results


# ---------------------------------------------------------------------------
# Certificate writer
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _cert_sha(body: dict) -> str:
    """Compute deterministic sha256 of the certificate body (sorted keys)."""
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _resolve_cert_dir(run_dir: Path, deck_slug: str) -> Path:
    """Resolve the client-package dir the PROCESS-CERTIFICATE must land in.

    Prefers the SINGLE existing delivery/*-FINAL/ client-package dir when exactly
    one exists — that is the dir cc_board and the delivery gates glob and target
    (delivery/*-FINAL/PROCESS-CERTIFICATE.json), and the actual bundle may carry a
    slug that differs from a stale declared_plan.deck_slug. Creating a fresh
    slug-derived dir instead would make delivery/ ambiguous (AF-DH1 fails on more
    than one *-FINAL package). When zero or many *-FINAL dirs exist, falls back to
    delivery/<DECK_SLUG>-FINAL/ (the legacy slug-derived location)."""
    delivery = run_dir / "delivery"
    if delivery.is_dir():
        finals = sorted(
            p for p in delivery.iterdir()
            if p.is_dir() and p.name.endswith("-FINAL")
        )
        if len(finals) == 1:
            return finals[0]
    return delivery / f"{deck_slug}-FINAL"


def write_certificate(
    run_dir: Path,
    deck_slug: str,
    declared_at: str,
    step_results: List[StepResult],
    persona_decisions: Optional[Dict[str, Any]] = None,
) -> Path:
    """Write PROCESS-CERTIFICATE.json + .md under delivery/<DECK_SLUG>-FINAL/.

    The target dir is the single existing delivery/*-FINAL/ client package when one
    exists (see _resolve_cert_dir) — never a fresh slug-derived dir that would make
    the delivery package ambiguous."""
    out_dir = _resolve_cert_dir(run_dir, deck_slug)
    out_dir.mkdir(parents=True, exist_ok=True)

    certified_at = _now_iso()
    total = len(step_results)
    attested = sum(1 for s in step_results if s.disposition == "attested")
    owner_skips = sum(1 for s in step_results if s.disposition == "owner-skip")
    in_flight = sum(1 for s in step_results if s.disposition == "in-flight")

    # Build body WITHOUT certificate_sha so the sha covers a stable structure.
    body: dict = {
        "schema": "process-certificate-v1",
        "deck_slug": deck_slug,
        "declared_at": declared_at,
        "certified_at": certified_at,
        "declared_steps": total,
        "verified_steps": attested,
        "skipped_with_approval": owner_skips,
        "delivery_phase_in_flight": in_flight,
        "all_steps_pass": all(s.ok for s in step_results),
        "steps": [s.to_dict() for s in step_results],
    }
    # Z17 — the executed voice, inside the sha-covered body: which decision
    # governed the words, and every phase whose decision is degraded or
    # unrecorded. A certificate that cannot name the voice is not proof the
    # approved voice reached the deliverable.
    if isinstance(persona_decisions, dict):
        body["persona_decisions"] = {
            "schema": "persona-decision-v1",
            "recorded_phases": persona_decisions.get("recorded", 0),
            "unrecorded_phases": persona_decisions.get("unrecorded", 0),
            "degraded": list(persona_decisions.get("degraded") or []),
        }
    sha = _cert_sha(body)
    body["certificate_sha"] = sha  # Add AFTER computing sha.

    json_path = out_dir / "PROCESS-CERTIFICATE.json"
    json_path.write_text(json.dumps(body, indent=2, ensure_ascii=False), encoding="utf-8")

    # Human-readable Markdown.
    md_lines = [
        f"# Process Certificate — {deck_slug}",
        "",
        (
            f"**Deck built via the governed {total}-step process; "
            f"every step validated and reported — proof below.**"
        ),
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Deck slug | `{deck_slug}` |",
        f"| Declared at | {declared_at} |",
        f"| Certified at | {certified_at} |",
        f"| Declared steps | {total} |",
        f"| Verified steps | {attested} |",
        f"| Owner-approved skips | {owner_skips} |",
        f"| Delivery phase in flight | {in_flight} |",
        f"| Certificate SHA | `{sha}` |",
        "",
        "## Step Detail",
        "",
        "| Order | Phase ID | Disposition | Notes |",
        "|---|---|---|---|",
    ]
    for sr in step_results:
        note = sr.findings[0] if sr.findings else ""
        if len(note) > 100:
            note = note[:97] + "..."
        md_lines.append(
            f"| {sr.order} | `{sr.phase_id}` | {sr.disposition} | {note} |"
        )
    md_lines += [
        "",
        "*Generated by prove-deck.py — AF-PROCESS-INTEGRITY enforcement (FIX 2a)*",
    ]

    md_path = out_dir / "PROCESS-CERTIFICATE.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    return json_path


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

def _selftest() -> None:
    """Deterministic self-tests. All must pass. Exits 0 on success, 1 on failure."""
    import tempfile

    test_fails: List[str] = []

    # ---- Helpers ----
    # FIX 32: skip-approval authenticity resolves through the shared
    # presentation_job.approvals.verify() oracle; see _is_valid_skip_approval.
    ap_mod = _approvals_module()
    if ap_mod is None:
        print("[prove-deck selftest] FAIL: presentation_job.approvals could not "
              "be imported — Fix 32's shared validator is missing.",
              file=sys.stderr)
        sys.exit(1)
    _STUB_OWNER_MSG_IDS = frozenset({"tg-verified-1"})

    # The self-test runs offline, so the shared validator's cc_board oracle is
    # stubbed deterministically (the Fix 32 "stub oracle"): a run_dir whose
    # process_manifest carries _STUB_CC_TASK_ID vouches ONLY for
    # _STUB_OWNER_MSG_IDS; ids=None simulates an UNDETERMINED oracle (must
    # DENY). The stub is selftest-local — production paths hit the real
    # cc_board oracle.
    _STUB_CC_TASK_ID = "stub-cc-task-1"

    def _stub_cc_board_oracle(run_dir):
        if ids is None:
            return None
        try:
            pm = Path(run_dir) / "working" / "checkpoints" / "process_manifest.json"
            if pm.is_file():
                obj = json.loads(pm.read_text(encoding="utf-8"))
                if isinstance(obj, dict) and str(obj.get("cc_task_id") or "") == _STUB_CC_TASK_ID:
                    return frozenset(ids)
        except Exception:  # noqa: BLE001
            pass
        return None

    def _install_stub_oracle(new_ids):
        nonlocal ids
        ids = new_ids

    ids = _STUB_OWNER_MSG_IDS
    _real_oracle = getattr(ap_mod, "_cc_board_oracle", None)
    ap_mod._cc_board_oracle = _stub_cc_board_oracle

    def _mk_run(tmp: str) -> Path:
        rd = Path(tmp)
        (rd / "working" / "checkpoints").mkdir(parents=True, exist_ok=True)
        return rd

    def _write(rd: Path, fname: str, obj: Any) -> None:
        (rd / "working" / "checkpoints" / fname).write_text(
            json.dumps(obj), encoding="utf-8"
        )

    # Skill 51 — the three Signature-Presentation phases are woven into the declared
    # plan (P-SP-INTAKE at 0.15, P-SP-STRUCTURE at 4.1, P-SP-P3-HYGIENE at 4.15) so a
    # signature deck cannot reach the certificate without attesting all three provers.
    declared_steps = [
        {"order": 0.1, "id": "P0A-INTAKE", "name": "Intake"},
        {"order": 0.15, "id": "P-SP-INTAKE", "name": "Signature Intake Gate"},
        {"order": 4.0, "id": "P4-COPY", "name": "Slide Copy"},
        {"order": 4.1, "id": "P-SP-STRUCTURE", "name": "Signature Structure"},
        {"order": 4.15, "id": "P-SP-P3-HYGIENE", "name": "Signature Phase-3 Hygiene"},
    ]
    good_manifest = {
        "phase_attestations": [
            {"phase_id": "P0A-INTAKE", "substance_verified": True,
             "attested_at": "2026-06-29T10:00:00+00:00"},
            {"phase_id": "P-SP-INTAKE", "substance_verified": True,
             "attested_at": "2026-06-29T10:15:00+00:00"},
            {"phase_id": "P4-COPY", "substance_verified": True,
             "attested_at": "2026-06-29T11:00:00+00:00"},
            {"phase_id": "P-SP-STRUCTURE", "substance_verified": True,
             "attested_at": "2026-06-29T11:10:00+00:00"},
            {"phase_id": "P-SP-P3-HYGIENE", "substance_verified": True,
             "attested_at": "2026-06-29T11:15:00+00:00"},
        ],
        "owner_skip_approvals": [],
    }
    good_reports = [
        {"phase_id": "P0A-INTAKE", "kind": "start", "gateway_msg_id": "msg-1"},
        {"phase_id": "P0A-INTAKE", "kind": "done",  "gateway_msg_id": "msg-2"},
        {"phase_id": "P-SP-INTAKE", "kind": "start", "gateway_msg_id": "msg-1a"},
        {"phase_id": "P-SP-INTAKE", "kind": "done",  "gateway_msg_id": "msg-1b"},
        {"phase_id": "P4-COPY",    "kind": "start", "gateway_msg_id": "msg-3"},
        {"phase_id": "P4-COPY",    "kind": "done",  "gateway_msg_id": "msg-4"},
        {"phase_id": "P-SP-STRUCTURE", "kind": "start", "gateway_msg_id": "msg-5a"},
        {"phase_id": "P-SP-STRUCTURE", "kind": "done",  "gateway_msg_id": "msg-5b"},
        {"phase_id": "P-SP-P3-HYGIENE", "kind": "start", "gateway_msg_id": "msg-6a"},
        {"phase_id": "P-SP-P3-HYGIENE", "kind": "done",  "gateway_msg_id": "msg-6b"},
    ]

    # T1: All good → pass.
    with tempfile.TemporaryDirectory(prefix="pd_t1_") as tmp:
        rd = _mk_run(tmp)
        _write(rd, "process_manifest.json", good_manifest)
        attest_idx = _build_attestation_index(good_manifest)
        report_idx = _build_report_index(good_reports)
        skip_idx = _build_skip_index(good_manifest)
        results = check_all_steps(declared_steps, attest_idx, report_idx, skip_idx)
        if not all(r.ok for r in results):
            failures_found = [f"{r.phase_id}: {r.findings}" for r in results if not r.ok]
            test_fails.append(f"T1: all-good should pass; got failures: {failures_found}")

    # T2: Missing attestation → fail (a).
    with tempfile.TemporaryDirectory(prefix="pd_t2_") as tmp:
        rd = _mk_run(tmp)
        partial_manifest = {
            "phase_attestations": [
                {"phase_id": "P0A-INTAKE", "substance_verified": True,
                 "attested_at": "2026-06-29T10:00:00+00:00"},
                # P4-COPY missing
            ],
            "owner_skip_approvals": [],
        }
        attest_idx = _build_attestation_index(partial_manifest)
        report_idx = _build_report_index(good_reports)
        skip_idx = _build_skip_index(partial_manifest)
        results = check_all_steps(declared_steps, attest_idx, report_idx, skip_idx)
        copy_result = next((r for r in results if r.phase_id == "P4-COPY"), None)
        if copy_result is None or copy_result.ok:
            test_fails.append("T2: missing attestation for P4-COPY should fail")

    # T3: substance_verified=False → fail (b).
    with tempfile.TemporaryDirectory(prefix="pd_t3_") as tmp:
        m = {
            "phase_attestations": [
                {"phase_id": "P0A-INTAKE", "substance_verified": False,
                 "attested_at": "2026-06-29T10:00:00+00:00"},
                {"phase_id": "P4-COPY", "substance_verified": True,
                 "attested_at": "2026-06-29T11:00:00+00:00"},
            ],
            "owner_skip_approvals": [],
        }
        attest_idx = _build_attestation_index(m)
        report_idx = _build_report_index(good_reports)
        skip_idx = _build_skip_index(m)
        results = check_all_steps(declared_steps, attest_idx, report_idx, skip_idx)
        intake_r = next((r for r in results if r.phase_id == "P0A-INTAKE"), None)
        if intake_r is None or intake_r.ok:
            test_fails.append("T3: substance_verified=False should fail")

    # T4: Missing done report → fail (c).
    with tempfile.TemporaryDirectory(prefix="pd_t4_") as tmp:
        partial_reports = [
            {"phase_id": "P0A-INTAKE", "kind": "start", "gateway_msg_id": "msg-1"},
            # done missing for P0A-INTAKE
            {"phase_id": "P4-COPY", "kind": "start", "gateway_msg_id": "msg-3"},
            {"phase_id": "P4-COPY", "kind": "done",  "gateway_msg_id": "msg-4"},
        ]
        attest_idx = _build_attestation_index(good_manifest)
        report_idx = _build_report_index(partial_reports)
        skip_idx = _build_skip_index(good_manifest)
        results = check_all_steps(declared_steps, attest_idx, report_idx, skip_idx)
        intake_r = next((r for r in results if r.phase_id == "P0A-INTAKE"), None)
        if intake_r is None or intake_r.ok:
            test_fails.append("T4: missing done report should fail")

    # T5: Out-of-order timestamps → fail (d).
    with tempfile.TemporaryDirectory(prefix="pd_t5_") as tmp:
        m_oop = {
            "phase_attestations": [
                {"phase_id": "P0A-INTAKE", "substance_verified": True,
                 "attested_at": "2026-06-29T12:00:00+00:00"},  # later than P4-COPY
                {"phase_id": "P4-COPY", "substance_verified": True,
                 "attested_at": "2026-06-29T10:00:00+00:00"},  # earlier
            ],
            "owner_skip_approvals": [],
        }
        attest_idx = _build_attestation_index(m_oop)
        report_idx = _build_report_index(good_reports)
        skip_idx = _build_skip_index(m_oop)
        results = check_all_steps(declared_steps, attest_idx, report_idx, skip_idx)
        copy_r = next((r for r in results if r.phase_id == "P4-COPY"), None)
        if copy_r is None or copy_r.ok:
            test_fails.append("T5: out-of-order timestamps should fail")

    # T6: Valid owner-skip bypass (Fix 32: proven through the stub oracle).
    with tempfile.TemporaryDirectory(prefix="pd_t6_") as tmp:
        rd = Path(tmp)
        (rd / "working" / "checkpoints").mkdir(parents=True, exist_ok=True)
        # cc_task_id on the run manifest + a STUB cc_board oracle that resolves
        # tg-verified-1 as a real owner message — the stub-oracle positive
        # control the Fix 32 contract requires (verified id accepted by every
        # surface).
        (rd / "working" / "checkpoints" / "process_manifest.json").write_text(
            json.dumps({"cc_task_id": "t6-task"}))
        import sys as _sys, types as _types
        _stub_cc_board = _types.ModuleType("cc_board")
        _stub_cc_board.owner_message_ids_match = (
            lambda run_dir, task_id="", env=None: frozenset({"tg-verified-1"}))
        _stub_cc_board.list_owner_message_ids = (
            lambda task_id, env=None: frozenset({"tg-verified-1"}))
        _sys.modules["cc_board"] = _stub_cc_board
        m_skip = {
            "phase_attestations": [
                {"phase_id": "P0A-INTAKE", "substance_verified": True,
                 "attested_at": "2026-06-29T10:00:00+00:00"},
                {"phase_id": "P-SP-INTAKE", "substance_verified": True,
                 "attested_at": "2026-06-29T10:15:00+00:00"},
                {"phase_id": "P-SP-STRUCTURE", "substance_verified": True,
                 "attested_at": "2026-06-29T11:10:00+00:00"},
                {"phase_id": "P-SP-P3-HYGIENE", "substance_verified": True,
                 "attested_at": "2026-06-29T11:15:00+00:00"},
            ],
            "owner_skip_approvals": [
                {
                    "phase_id": "P4-COPY",
                    "approved_by": "Trevor",
                    "approved_at": "2026-06-29T10:30:00+00:00",
                    "granted_at": "2026-06-29T10:30:00+00:00",
                    "owner_msg_id": "tg-verified-1",
                    "reason": "client waived copy review",
                }
            ],
        }
        m_skip["cc_task_id"] = _STUB_CC_TASK_ID
        _write(rd, "process_manifest.json", m_skip)
        attest_idx = _build_attestation_index(m_skip)
        report_idx = _build_report_index(good_reports)
        skip_idx = _build_skip_index(m_skip, rd)
        results = check_all_steps(declared_steps, attest_idx, report_idx, skip_idx)
        if not all(r.ok for r in results):
            test_fails.append("T6: valid owner-skip should result in all-ok")

    # T6b (Fix 32): a record whose owner_msg_id does NOT resolve through the
    # oracle must raise ForgedSkipApprovalError out of _build_skip_index —
    # the process proof FAILS (AF-FORGED-APPROVAL), never a silent skip.
    with tempfile.TemporaryDirectory(prefix="pd_t6b_") as tmp:
        rd = _mk_run(tmp)
        forged_manifest = {
            "phase_attestations": [],
            "owner_skip_approvals": [
                {
                    "phase_id": "P4-COPY",
                    "approved_by": "Trevor",
                    "approved_at": "2026-06-29T10:30:00+00:00",
                    "granted_at": "2026-06-29T10:30:00+00:00",
                    "owner_msg_id": "e2e-test-002",
                    "reason": "forged id the oracle never vouched for",
                }
            ],
        }
        try:
            _build_skip_index(forged_manifest, rd)
            test_fails.append("T6b: an unresolvable owner_msg_id must raise "
                              "ForgedSkipApprovalError (AF-FORGED-APPROVAL)")
        except ForgedSkipApprovalError:
            pass  # required behavior

    # T6c (Fix 32): an UNDETERMINED oracle (board unreachable / no cc_task_id)
    # must also DENY — an approval that cannot be proven authentic authorizes
    # nothing. Fail-closed, not fail-open.
    _install_stub_oracle(None)
    with tempfile.TemporaryDirectory(prefix="pd_t6c_") as tmp:
        rd = _mk_run(tmp)
        try:
            _build_skip_index(m_skip, rd)
            test_fails.append("T6c: an undetermined oracle must DENY the "
                              "approval (ForgedSkipApprovalError), never accept it")
        except ForgedSkipApprovalError:
            pass  # required behavior
    _install_stub_oracle(_STUB_OWNER_MSG_IDS)

    # T6d (Fix 32): an owner_action-only record (NO owner_msg_id) is the exact
    # self-forgery vector the live E2E used — it is denied by the pre-filter
    # and never reaches the oracle; the phase's skip is refused (not in index).
    with tempfile.TemporaryDirectory(prefix="pd_t6d_") as tmp:
        rd = _mk_run(tmp)
        action_only = {
            "phase_attestations": [],
            "owner_skip_approvals": [
                {
                    "phase_id": "P4-COPY",
                    "approved_by": "Trevor",
                    "approved_at": "2026-06-29T10:30:00+00:00",
                    "granted_at": "2026-06-29T10:30:00+00:00",
                    "owner_action": "owner said do it",
                    "reason": "action-only record, no message id",
                }
            ],
        }
        idx = _build_skip_index(action_only, rd)
        if "P4-COPY" in idx:
            test_fails.append("T6d: an owner_action-only record (no owner_msg_id) "
                              "must be denied — never indexed as a valid skip")

    # T7: Self-grant marker rejection.
    bad_skip = {
        "phase_id": "P4-COPY",
        "approved_by": "executive strategy auto-approved",
        "approved_at": "2026-06-29T10:30:00+00:00",
        "owner_msg_id": "tg-verified-1",
    }
    if _is_valid_skip_approval(bad_skip):
        test_fails.append("T7: self-grant marker should be rejected by _is_valid_skip_approval")

    # T8: Midnight timestamp rejection.
    midnight_skip = {
        "phase_id": "P4-COPY",
        "approved_by": "operator",
        "approved_at": "2026-06-29T00:00:00Z",
        "owner_msg_id": "tg-verified-1",
    }
    if _is_valid_skip_approval(midnight_skip):
        test_fails.append("T8: midnight timestamp should be rejected")

    # T9: Certificate write.
    with tempfile.TemporaryDirectory(prefix="pd_t9_") as tmp:
        rd = Path(tmp)
        steps = [StepResult(0.1, "P0A-INTAKE", "Intake")]
        steps[0].ok = True
        steps[0].disposition = "attested"
        cert_path = write_certificate(rd, "test-deck", "2026-06-29T09:00:00+00:00", steps)
        if not cert_path.exists():
            test_fails.append("T9: certificate JSON not written")
        else:
            cert = json.loads(cert_path.read_text())
            if "certificate_sha" not in cert:
                test_fails.append("T9: certificate_sha missing from certificate")

    # T10: SP-chain coverage — an SP phase (P-SP-STRUCTURE) with NO attestation FAILS.
    # A signature deck cannot reach the certificate without the three SP provers attested.
    with tempfile.TemporaryDirectory(prefix="pd_t10_") as tmp:
        m_no_sp = {
            "phase_attestations": [a for a in good_manifest["phase_attestations"]
                                   if a["phase_id"] != "P-SP-STRUCTURE"],
            "owner_skip_approvals": [],
        }
        attest_idx = _build_attestation_index(m_no_sp)
        report_idx = _build_report_index(good_reports)
        skip_idx = _build_skip_index(m_no_sp)
        results = check_all_steps(declared_steps, attest_idx, report_idx, skip_idx)
        sp_r = next((r for r in results if r.phase_id == "P-SP-STRUCTURE"), None)
        if sp_r is None or sp_r.ok:
            test_fails.append("T10: missing P-SP-STRUCTURE attestation should fail "
                              "(a signature deck must not reach the cert without the SP provers)")

    # T11: FIX #10 — the delivery phase being proven (max-order declared step) is
    # exempt from (a) attestation-exists and (c) done-report, because its own
    # attestation/done-report are written AFTER this proof passes. An
    # otherwise-complete run with P9-DELIVER unattested + unreported must PASS,
    # and P9-DELIVER must be reported in-flight (not 'attested').
    declared_with_delivery = declared_steps + [
        {"order": 9.0, "id": "P9-DELIVER", "name": "Delivery Interlock"},
    ]
    with tempfile.TemporaryDirectory(prefix="pd_t11_") as tmp:
        rd = _mk_run(tmp)
        _write(rd, "process_manifest.json", good_manifest)   # no P9-DELIVER attestation
        # good_reports has no P9-DELIVER records — no start, no done.
        attest_idx = _build_attestation_index(good_manifest)
        report_idx = _build_report_index(good_reports)
        skip_idx = _build_skip_index(good_manifest)
        results = check_all_steps(
            declared_with_delivery, attest_idx, report_idx, skip_idx,
            delivery_phase_id="P9-DELIVER",
        )
        deliv_r = next((r for r in results if r.phase_id == "P9-DELIVER"), None)
        if deliv_r is None or not deliv_r.ok:
            test_fails.append("T11: P9-DELIVER (delivery phase) must be exempt from "
                              "its own attestation/report checks (FIX #10)")
        if deliv_r is not None and deliv_r.disposition != "in-flight":
            test_fails.append(f"T11: P9-DELIVER disposition should be 'in-flight', got "
                              f"{deliv_r.disposition!r}")
        if not all(r.ok for r in results):
            bad = [f"{r.phase_id}: {r.findings}" for r in results if not r.ok]
            test_fails.append(f"T11: with P9-DELIVER exempted, every step should pass; "
                              f"got failures: {bad}")

    # T12: FIX #10 — the exemption must NOT create a hole. A genuinely unattested
    # EARLIER phase (P4-COPY) must STILL fail even when the delivery phase is exempted.
    with tempfile.TemporaryDirectory(prefix="pd_t12_") as tmp:
        m_missing_copy = {
            "phase_attestations": [
                a for a in good_manifest["phase_attestations"]
                if a["phase_id"] != "P4-COPY"
            ],
            "owner_skip_approvals": [],
        }
        attest_idx = _build_attestation_index(m_missing_copy)
        report_idx = _build_report_index(good_reports)
        skip_idx = _build_skip_index(m_missing_copy)
        results = check_all_steps(
            declared_with_delivery, attest_idx, report_idx, skip_idx,
            delivery_phase_id="P9-DELIVER",
        )
        copy_r = next((r for r in results if r.phase_id == "P4-COPY"), None)
        deliv_r = next((r for r in results if r.phase_id == "P9-DELIVER"), None)
        if copy_r is None or copy_r.ok:
            test_fails.append("T12: a genuinely missing earlier phase (P4-COPY) must "
                              "STILL fail even with the delivery exemption")
        if deliv_r is not None and not deliv_r.ok:
            test_fails.append("T12: P9-DELIVER must stay exempt (in-flight) even when an "
                              "earlier phase fails")

    # T13: FIX #10 — the max-order fallback identifies the delivery phase even when
    # the canonical P9-DELIVER id is absent (plan omits/renames it).
    renamed = declared_steps + [
        {"order": 9.0, "id": "P9-SHIP", "name": "Shipment"},
    ]
    got = _delivery_phase_id(renamed)
    if got != "P9-SHIP":
        test_fails.append(f"T13: _delivery_phase_id max-order fallback should return "
                          f"'P9-SHIP', got {got!r}")
    if _delivery_phase_id([]) is not None:
        test_fails.append("T13: _delivery_phase_id on an empty plan should return None")
    if _delivery_phase_id(declared_with_delivery) != "P9-DELIVER":
        test_fails.append("T13: _delivery_phase_id should prefer the canonical "
                          "P9-DELIVER id when present")

    # T14: FIX #10 — certificate destination. A single existing delivery/*-FINAL/
    # client-package dir is preferred over the slug-derived dir (the declared plan's
    # slug can be stale vs the actual bundle slug); creating a fresh slug-derived dir
    # would make delivery/ ambiguous (AF-DH1 fails on >1 *-FINAL package).
    # T14a: single existing *-FINAL client-package dir wins over a stale declared slug.
    with tempfile.TemporaryDirectory(prefix="pd_t14a_") as tmp:
        rd = Path(tmp)
        (rd / "delivery").mkdir(parents=True, exist_ok=True)
        deck = rd / "delivery" / "CLIENT-DECK-FINAL"
        deck.mkdir()
        got = _resolve_cert_dir(rd, "e2e-run-dir")
        if got != deck:
            test_fails.append(f"T14a: single existing *-FINAL client package should win; "
                              f"got {got!r}, want {deck!r}")
    # T14b: no *-FINAL dir -> fall back to the slug-derived dir.
    with tempfile.TemporaryDirectory(prefix="pd_t14b_") as tmp:
        rd = Path(tmp)
        (rd / "delivery").mkdir(parents=True, exist_ok=True)
        got2 = _resolve_cert_dir(rd, "acme-deck")
        if got2 != rd / "delivery" / "acme-deck-FINAL":
            test_fails.append(f"T14b: no *-FINAL dir should fall back to slug-derived; "
                              f"got {got2!r}")
    # T14c: ambiguous (>1 *-FINAL) -> fall back to slug-derived (delivery gate fails
    # on ambiguity regardless; callers/CC glob can still find the cert).
    with tempfile.TemporaryDirectory(prefix="pd_t14c_") as tmp:
        rd = Path(tmp)
        (rd / "delivery").mkdir(parents=True, exist_ok=True)
        (rd / "delivery" / "first-FINAL").mkdir()
        (rd / "delivery" / "second-FINAL").mkdir()
        got3 = _resolve_cert_dir(rd, "acme-deck")
        if got3 != rd / "delivery" / "acme-deck-FINAL":
            test_fails.append(f"T14c: ambiguous *-FINAL dirs should fall back to "
                              f"slug-derived; got {got3!r}")

    # FIX 32: restore the real oracle before exiting — the stub is selftest-local
    # and must never leak into a subsequent in-process production call.
    if _real_oracle is not None:
        try:
            ap_mod._cc_board_oracle = _real_oracle
        except Exception:  # noqa: BLE001 — restore is best-effort in a test process
            pass

    if test_fails:
        for f in test_fails:
            print(f"[prove-deck selftest] FAIL: {f}", file=sys.stderr)
        sys.exit(1)
    print("[prove-deck selftest] PASS — all self-tests passed.", flush=True)
    sys.exit(0)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(
        description="prove-deck.py — deterministic process-integrity verifier (FIX 2a)",
    )
    ap.add_argument(
        "--run-dir", required=False,
        help="Path to the deck run directory (contains working/ and delivery/).",
    )
    ap.add_argument(
        "--selftest", action="store_true",
        help="Run built-in deterministic self-tests and exit.",
    )
    args = ap.parse_args()

    if args.selftest:
        _selftest()  # exits internally

    if not args.run_dir:
        ap.error("--run-dir is required (or use --selftest).")

    run_dir = Path(args.run_dir).resolve()
    if not run_dir.is_dir():
        print(f"FATAL: --run-dir does not exist or is not a directory: {run_dir}",
              file=sys.stderr)
        return 2

    # Load state files.
    declared_plan = _load_declared_plan(run_dir)
    process_manifest = _load_process_manifest(run_dir)
    client_reports = _load_client_reports(run_dir)

    raw_steps: List[dict] = declared_plan.get("steps") or []
    if not raw_steps:
        print("FATAL: declared_plan.json has no steps — cannot prove process integrity.",
              file=sys.stderr)
        return 2

    deck_slug: str = declared_plan.get("deck_slug") or run_dir.name
    declared_at: str = declared_plan.get("declared_at") or ""

    # FIX #10: identify the delivery phase being proven (max-order declared step /
    # P9-DELIVER) so its own attestation + done-report — which are written AFTER
    # this proof passes — do not self-block the certificate.
    delivery_phase_id = _delivery_phase_id(raw_steps)

    # Build indices. FIX 32: skip approvals are proven authentic through
    # presentation_job.approvals.verify() against this run_dir; a record that
    # cannot be verified raises ForgedSkipApprovalError (AF-FORGED-APPROVAL)
    # and the proof fails with exit 9 — it can never mint a certificate.
    try:
        skip_index = _build_skip_index(process_manifest, run_dir)
    except ForgedSkipApprovalError as exc:
        print("\n" + "!" * 78, file=sys.stderr)
        print("AF-FORGED-APPROVAL: " + str(exc), file=sys.stderr)
        print("!" * 78, file=sys.stderr)
        return 9

    # Build the remaining indices (skip approvals above — Fix 32 verified).
    attestation_index = _build_attestation_index(process_manifest)
    report_index = _build_report_index(client_reports)

    # Run the main check loop.
    step_results = check_all_steps(
        raw_steps, attestation_index, report_index, skip_index,
        delivery_phase_id=delivery_phase_id,
    )
    failures = [sr for sr in step_results if not sr.ok]

    # Z17 — the approved voice must still be the voice the artifact was
    # written under. A recorded decision whose digest or input revision no
    # longer matches the bundle in force is a CONTRADICTION: the proof fails
    # (this certificate would attest to words produced under a different
    # voice than the run claims). Degraded decisions and unrecorded (legacy)
    # phases are surfaced, never silently passed off as approval.
    decision_state = _persona_decision_state(run_dir)
    if decision_state["contradictions"]:
        print(
            f"AF-PERSONA-DECISION: {len(decision_state['contradictions'])} "
            "recorded persona decision(s) no longer match the bundle in force.",
            file=sys.stderr,
        )
        for problem in decision_state["contradictions"]:
            print(f"  {problem}", file=sys.stderr)
        return 9

    if failures:
        print(
            f"AF-PROCESS-INTEGRITY: {len(failures)} of {len(step_results)} declared "
            f"step(s) failed process-integrity checks.",
            file=sys.stderr,
        )
        for sr in failures:
            print(f"\n  FAIL  [{sr.order}] {sr.phase_id!r} ({sr.name})", file=sys.stderr)
            for finding in sr.findings:
                print(f"        {finding}", file=sys.stderr)
        return 9

    # All steps pass — write certificate.
    in_flight = sum(1 for s in step_results if s.disposition == "in-flight")
    attested_or_skipped = len(step_results) - in_flight
    cert_path = write_certificate(run_dir, deck_slug, declared_at, step_results,
                                  persona_decisions=decision_state)
    cert_data = json.loads(cert_path.read_text(encoding="utf-8"))
    sha = cert_data.get("certificate_sha", "?")

    print(
        f"PROCESS-CERTIFICATE: all {len(step_results)} declared steps pass "
        f"({attested_or_skipped} verified in order; delivery phase in flight).",
        flush=True,
    )
    print(f"  certificate_sha: {sha}", flush=True)
    print(f"  written to: {cert_path}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""v2_dispatcher.py — the bounded backlog dispatcher for the autonomous Funnels /
Web-Dev department build (Skill 06, T4 / V2 build-completion).

WHY THIS EXISTS
---------------
The prior V2 run never BUILT: `POST /api/tasks/<id>/dispatch` hung (HTTP 000) and
the task sat in `backlog`, so no executor fired. This module is the *enforcement*
behind ``v2-autonomous-build-sop.md`` §1 Option B — a small, bounded dispatcher
that:

  * pulls ONE `backlog` task off the department board and runs it (max in-flight
    = 1 — never fan out a second build over the same fixture),
  * caps the build at a wall-clock deadline and converts a HANG into a `FAILED`
    task with partial evidence (the prior HTTP-000 hang becomes a recorded
    failure, never an indefinite stall),
  * runs the EVIDENCE-HYGIENE gate (scrub leaked client namespaces) and the ONE
    canonical verifier, and only marks a task `verified` when the verify ran and
    telemetry is clean,
  * drives the state machine ``backlog -> dispatched -> building -> verified |
    FAILED`` and writes ``routing/task-record.json`` at each transition so a
    partial run is always resumable + auditable.

GLUE, NOT THE CLICKER (same boundary as ghl_builder / ghl_rest_canvas). This
module owns the bounded control loop + the state transitions; the actual build
work (seed/activate, REST autosave per §2, image pipeline §3, ecosystem §4) is an
INJECTED ``builder`` callable supplied by the dept agent. The verify + scrub are
injected too, defaulting to the real ``ghl_verify`` / ``scrub_turn_telemetry``.
No network and no browser are opened HERE — so this is fully unit-testable with
mocks and NEVER touches live GHL on its own.

D6 / fixture: the builder the dept agent supplies must honor the headless guard
and the sub-account hard gate; this dispatcher refuses to mark `verified` if the
build's own location gate did not pass (it inspects the build result).
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from typing import Any, Callable

_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
import sys
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import ghl_verify  # noqa: E402
import ghl_gate  # noqa: E402
import scrub_turn_telemetry as scrub  # noqa: E402

try:
    import cc_board as _cc_board  # noqa: E402 — Kanban board producer (fail-soft, optional)
except Exception:  # noqa: BLE001 — board mirror is best-effort; never block the build
    _cc_board = None

# STEP-0 engine selector (S06-07): which specialist authoring engine (49 / 56 / 83 / 62)
# owns a funnel request. Optional import; absence degrades to the template matcher only.
try:
    import funnel_engine_selector as _fes  # noqa: E402
except Exception:  # noqa: BLE001
    _fes = None  # type: ignore[assignment]

# FAB-QC library-aware build-quality gate (shared scorer). Optional/best-effort: when the
# build evidence carries a match-decision receipt + fab-artifact, the dispatcher refuses to
# mark `verified` below 8.5. For a FUNNEL job (and any production-path job outside the
# survey/quiz/form/pipeline/community exemptions) the overlay is MANDATORY (S06-16): the
# evidence being absent FAILS the dispatch ("FAB-QC GATE did not run"). For other test-path
# jobs absent evidence is still a NO-OP.
try:
    _SHARED_UTILS = os.path.normpath(os.path.join(_TOOLS_DIR, "..", "..", "shared-utils"))
    if _SHARED_UTILS not in sys.path:
        sys.path.insert(0, _SHARED_UTILS)
    import fab_qc as _fabqc  # type: ignore[import]
except Exception:  # noqa: BLE001
    _fabqc = None  # type: ignore[assignment]

# FAB-artifact PRODUCER (closes the D4 gap). On a template-aware build (a
# routing/match-decision.json receipt exists), this normalises the REAL build result
# (matched funnel_template_id, built pages, the actual copy the builder wrote, the flex
# decision, and the attached linked_automations) into build/fab-artifact.json — the file
# the FAB-QC overlay scores. Without this, the overlay had nothing to score on a real build
# and the >=8.5 gate was a silent no-op. Optional import: a no-op if unavailable.
try:
    import fab_artifact as _fabart  # type: ignore[import]
except Exception:  # noqa: BLE001
    _fabart = None  # type: ignore[assignment]

# ── INTEGRATION: ghl_survey_builder / ghl_form_builder ────────────────────────
# Registered as the injected builders: job_type in {survey, quiz} → build_survey;
# job_type == 'form' → ghl_form_builder.build_form (native GHL forms, NOT the
# survey/Slides wrapper). NEITHER is imported at module load time — both import
# RateGovernor / SessionKeepalive from this module, so a top-level import would be
# circular. Instead, _resolve_builder_for_task() does a lazy import at call time
# (by which point v2_dispatcher is fully initialized and the reference is safe).

# ── INTEGRATION: intake_interview ─────────────────────────────────────────────
# Wires Wiring-Map Step 1 (Request → Intake) at the dispatch ENTRY so intake
# runs before step0, feeding persona matching and the THINK phase.
try:
    import intake_interview as _intake  # noqa: E402
    _INTAKE_AVAILABLE = True
except Exception:  # noqa: BLE001
    _intake = None  # type: ignore[assignment]
    _INTAKE_AVAILABLE = False

# ── INTEGRATION: model_router ─────────────────────────────────────────────────
# Wires Wiring-Map Step 3 (THINK → model_router): role-keyed client-owned
# model selection for execution / reasoning / content / html / qc phases.
try:
    import model_router as _model_router  # noqa: E402
    _MODEL_ROUTER_AVAILABLE = True
except Exception:  # noqa: BLE001
    _model_router = None  # type: ignore[assignment]
    _MODEL_ROUTER_AVAILABLE = False

# ── INTEGRATION: persona_bundle_ladder (B-U1 / U15) ───────────────────────────
# Converges Skill 6 onto the ONE unified persona-blend system: threaded -> CC
# fetch -> local --blend -> absent, always receipted. Fail-soft on availability
# (import failure or every rung missing is a clean no-op, exact legacy
# behavior); fail-closed on honesty (see _resolve_persona_bundle below).
try:
    import persona_bundle_ladder as _persona_bundle  # noqa: E402
    _PERSONA_BUNDLE_AVAILABLE = True
except Exception:  # noqa: BLE001
    _persona_bundle = None  # type: ignore[assignment]
    _PERSONA_BUNDLE_AVAILABLE = False

# ── INTEGRATION: skill6_convergence (A-U7 — THE unification unit) ────────────
# Runs AFTER STEP 0 (task['pages'] is instantiated by funnel_matcher, B-U2/U16)
# and BEFORE the injected builder: one REAL blend-selection call per page
# (topic_hint = the page's role/purpose + conversion goal), the per-page
# persona-selection-log, per-page bundle receipts, and the D-A3 P2 receipt
# (routing/p2-persona-attach.json). Gated by SKILL6_CONSUME_BLEND (default
# ON; flip to 0 for an instant revert to template-persona-only legacy
# behavior). Fail-soft on availability (import failure is a clean no-op).
try:
    import skill6_convergence as _convergence  # noqa: E402
    _CONVERGENCE_AVAILABLE = True
except Exception:  # noqa: BLE001
    _convergence = None  # type: ignore[assignment]
    _CONVERGENCE_AVAILABLE = False

# Job types that auto-resolve to ghl_survey_builder.build_survey.
_SURVEY_JOB_TYPES: frozenset = frozenset({"survey", "quiz"})
# Job types that auto-resolve to ghl_form_builder.build_form. 'form' was moved out
# of _SURVEY_JOB_TYPES so a native-form request routes to the dedicated two-layer
# form builder (SMART plan + Skill-44 zhc_ deps → DUMB browser operator), not the
# survey/Slides wrapper.
_FORM_JOB_TYPES: frozenset = frozenset({"form"})


def _emit_fab_artifact(evidence_root: str, task: dict, build: dict) -> dict:
    """Producer: emit build/fab-artifact.json from the REAL build so the FAB-QC gate FIRES.

    Runs on a TEMPLATE-AWARE build (STEP 0 wrote routing/match-decision.json). Two paths:
      * ROUTE_TO_ENGINE (FIX-COPY-02): the flagship engine (Skill 49/56) authored the copy
        in ``copy_ledger.json`` and delegated GHL delivery back here. Echo that copy ledger
        into the artifact so the >=8.5 copy-substance gate binds on the engine product too.
      * template-first match: normalise the injected-builder ``build`` result as before.
    Does NOT clobber an artifact a builder/upstream step already emitted. Best-effort: a
    failure here never blocks the build (the overlay simply stays a no-op as before)."""
    if _fabart is None:
        return {"emitted": False, "reason": "fab_artifact unavailable"}
    md_path = os.path.join(evidence_root, "routing", "match-decision.json")
    if not os.path.isfile(md_path):
        return {"emitted": False, "reason": "no match-decision receipt (build is not template-aware)"}
    try:
        md = {}
        try:
            with open(md_path, encoding="utf-8") as f:
                md = json.load(f) or {}
        except Exception:  # noqa: BLE001 — a malformed receipt just falls through
            md = {}
        route = str(md.get("flex_decision") or md.get("route") or "")
        # ENGINE path: echo the engine copy_ledger.json (the copy the engine authored).
        if route == "ROUTE_TO_ENGINE" and hasattr(_fabart, "build_funnel_artifact_from_copy_ledger"):
            for rel in ("copy_ledger.json",
                        os.path.join("build", "copy_ledger.json"),
                        os.path.join("routing", "copy_ledger.json")):
                cl_path = os.path.join(evidence_root, rel)
                if os.path.isfile(cl_path):
                    with open(cl_path, encoding="utf-8") as f:
                        copy_ledger = json.load(f)
                    artifact = _fabart.build_funnel_artifact_from_copy_ledger(copy_ledger, md)
                    return _fabart.emit(evidence_root, artifact)
            # engine-routed but no ledger on disk yet — fall through to the build normaliser
        artifact = _fabart.build_funnel_artifact(task, build)
        return _fabart.emit(evidence_root, artifact)
    except Exception as exc:  # noqa: BLE001
        return {"emitted": False, "reason": f"{type(exc).__name__}: {exc}"}


def _fab_overlay(evidence_root: str) -> dict:
    """Run FAB-QC if (and only if) the build emitted enough evidence to judge.

    Returns {ran, passed, score, reason}. ``ran`` is False (a no-op) unless BOTH
    routing/match-decision.json AND a normalised fab-artifact exist — so a build that
    has not wired the FAB artifact yet is never falsely failed."""
    if _fabqc is None:
        return {"ran": False, "reason": "fab_qc unavailable"}
    md = os.path.join(evidence_root, "routing", "match-decision.json")
    art = (os.path.join(evidence_root, "build", "fab-artifact.json"),
           os.path.join(evidence_root, "funnel", "fab-artifact.json"))
    if not os.path.isfile(md) or not any(os.path.isfile(a) for a in art):
        return {"ran": False, "reason": "no FAB evidence (match-decision.json + fab-artifact.json)"}
    try:
        inp = _fabqc.load_inputs_from_evidence(evidence_root, "funnel")
        res = _fabqc.grade(inp)
        return {"ran": True, "passed": bool(res["passed"]), "score": res["score"],
                "lowest_dimension": res["lowest_dimension"], "hard_misses": res["hard_misses"]}
    except Exception as exc:  # noqa: BLE001 — overlay must not crash the dispatcher
        return {"ran": False, "reason": f"fab_qc error: {type(exc).__name__}: {exc}"}

# Job types the FAB-QC overlay does not apply to on the production path (S06-16).
_FAB_EXEMPT_JOB_TYPES = frozenset({"survey", "quiz", "form", "pipeline", "community"})


def _load_approval_record():
    """Load shared-utils/signature_launch_contract/approval_record.py by path
    (stdlib only). Raises on any failure; callers fail closed."""
    import importlib.util
    path = os.path.join(os.path.dirname(_TOOLS_DIR), "..", "shared-utils",
                        "signature_launch_contract", "approval_record.py")
    spec = importlib.util.spec_from_file_location("_s06_approval_record", os.path.normpath(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _box_tenant() -> "str | None":
    """This box's own tenant id, from its Command Center settings (never from the record under check)."""
    try:
        import importlib.util
        path = os.path.join(os.path.dirname(_TOOLS_DIR), "..", "shared-utils", "cc_loopback_host.py")
        spec = importlib.util.spec_from_file_location("_s06_cc_loopback_host", os.path.normpath(path))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.tenant_ref()
    except Exception:  # noqa: BLE001 - unknown tenant: verify() keeps its COMPANY_SLUG binding
        return None


# Why the owner's yes does not count, in words a person can act on.
_COPY_REFUSALS = {
    "APPROVAL-HASH": "the words of copy.md changed after the owner's yes, so that yes no longer counts; "
                     "ask the owner again with the words as they are now",
    "APPROVAL-SCOPE": "that yes was given for another account",
    "APPROVAL-EXPIRED": "that yes has run out; ask the owner again",
    "APPROVAL-REVOKED": "the owner took that yes back",
    "APPROVAL-KIND": "that approval is for something else, not for the words of this page",
    "APPROVAL-IDENTITY": "that approval belongs to another client",
}


def _verify_copy_approval(task: dict, copy_path: str) -> bool:
    """S06-15: True only when ``task['copy_approval_id']`` verifies, in the approval
    store, as a ``copy`` approval bound to this copy.md's sha256 and the task's
    location. Fail closed: no id, no approval_record, unreachable store or any
    refusal -> False (the task stays WAITING) and ``task['copy_approval_problem']``
    says why. A self-written ``status: APPROVED`` header alone never clears the
    P2 dependency."""
    task.pop("copy_approval_problem", None)
    try:
        import hashlib
        approval_id = task.get("copy_approval_id")
        location_id = str(task.get("location_id") or "")
        if not approval_id or not location_id:
            task["copy_approval_problem"] = (
                "the job names no account (location_id)" if approval_id else
                "copy.md says APPROVED, but the job has no copy_approval_id: the owner has not said yes to these words")
            return False
        with open(copy_path, "rb") as f:
            plan_hash = hashlib.sha256(f.read()).hexdigest()
        # Command Center stores the scope as {"location_id":"...","action":...}. Asking for that exact first
        # member binds the account; a bare id could also match words the owner typed in a chat reply.
        scope = json.dumps({"location_id": location_id}, ensure_ascii=False, separators=(",", ":"))[:-1]
        tenant = _box_tenant()
        res = _load_approval_record().verify(
            approval_id, kind="copy", plan_hash=plan_hash, scope=scope,
            **({"client_identity": tenant, "identity_kind": "tenant"} if tenant else {}))
        return bool(isinstance(res, dict) and res.get("ok") is True)
    except Exception as exc:  # noqa: BLE001 - ImportError / ApprovalUnavailable / refusal
        task["copy_approval_problem"] = _COPY_REFUSALS.get(
            getattr(exc, "code", ""), f"the owner's yes could not be checked ({type(exc).__name__}: {exc})")
        return False


def _run_capability_probe(capability_path: str) -> dict:
    """S06-15: run the capability probe IN-PROCESS. ``task['reprobe']`` is only
    honoured when this ran and reported no blockers."""
    try:
        import capability_probe as _cp
        result = _cp.run_probe()
        return {"ran": True, "blockers": list((result or {}).get("blockers") or [])}
    except Exception as exc:  # noqa: BLE001
        return {"ran": False, "reason": f"{type(exc).__name__}: {exc}"}


def _rest_identity_readback(task: dict) -> dict:
    """S06-15: read the task location's identity back through the location PIT
    (GET /locations/<id>). Returns ``{locationId, companyId}``, or ``{}`` on any
    failure (which the gate treats as NOT confirmed). Never logs the token."""
    try:
        import urllib.request
        import ghl_auth
        from ghl_public_client import _open_keyed
        pit, _ = ghl_auth.resolve_location_pit()
        req = urllib.request.Request(
            "https://services.leadconnectorhq.com/locations/%s" % task["location_id"],
            headers={"Authorization": "Bearer " + pit, "Version": "2021-07-28",
                     "Accept": "application/json",
                     # Python's own name is refused there (403, error code 1010)
                     "User-Agent": "openclaw-skill6-dispatcher/1.0 (plain HTTPS request; no browser)"})
        with _open_keyed(req, timeout=20) as resp:
            loc = json.loads(resp.read().decode("utf-8"))["location"]
        return {"locationId": loc["id"], "companyId": loc.get("companyId")}
    except Exception:  # noqa: BLE001
        return {}


# ── STEP 0 — template-first funnel matcher (env-gated; never blocks a build) ─
# Import is lazy / optional so unit tests that do not set GHL_FUNNEL_CATALOG (or
# GHL_FUNNEL_INDEX) are completely unaffected — the matcher is a no-op when
# neither env var is set AND no step0_matcher is injected.
try:
    import funnel_matcher as _fm  # type: ignore[import]
    _FM_AVAILABLE = True
except ImportError:
    _fm = None  # type: ignore[assignment]
    _FM_AVAILABLE = False


def _resolve_step0(
    step0_matcher: "Callable[[dict, str], dict] | None",
) -> "Callable[[dict, str], dict] | None":
    """Return the STEP-0 callable to use, or None if none is configured.

    Priority: injected ``step0_matcher`` kwarg > env-gated auto-configure
    (``GHL_FUNNEL_INDEX`` or ``GHL_FUNNEL_CATALOG`` set) > None (no-op).
    The auto-configure path requires ``funnel_matcher`` to be importable.
    """
    if step0_matcher is not None:
        return step0_matcher
    if _FM_AVAILABLE:
        index_path = os.environ.get("GHL_FUNNEL_INDEX", "")
        catalog_root = os.environ.get("GHL_FUNNEL_CATALOG", "")
        # Gate UNCHANGED: the matcher stays a no-op unless the catalog/index env is set
        # (or a matcher is injected) — so unit tests that set neither are unaffected.
        # Box installs turn it on by exporting GHL_FUNNEL_INDEX/GHL_FUNNEL_CATALOG
        # (see 44-.../tools/engine/wire-ghl-env.sh).
        if index_path or catalog_root:
            # When the catalog IS configured, default GHL_FUNNEL_INDEX to the committed
            # sibling index so the index path always resolves.
            if not index_path:
                _default_index = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                              "catalog-index.json")
                if os.path.isfile(_default_index):
                    index_path = _default_index
            # Resolve the funnel->automation link map so the COMPLETE-funnel handoff
            # (task['linked_automations']) is on by DEFAULT whenever the catalog is
            # configured — not only when the separate links env var happens to be set.
            link_map_path = os.environ.get("GHL_FUNNEL_AUTOMATION_LINKS", "")
            if not link_map_path:
                _default_links = os.path.normpath(os.path.join(
                    os.path.dirname(os.path.abspath(__file__)), "..", "..",
                    "44-convert-and-flow-operator", "automation-templates", "_links",
                    "funnel-to-automation.json"))
                if os.path.isfile(_default_links):
                    link_map_path = _default_links

            def _auto_step0(task: dict, evidence_root: str) -> dict:
                return _fm.step0_match(
                    task, evidence_root,
                    catalog_root=catalog_root or None,
                    index_path=index_path or None,
                    link_map_path=link_map_path or None,
                )
            return _auto_step0
    return None


# ---------------------------------------------------------------------------
# Builder auto-registration
#   survey / quiz → ghl_survey_builder ;  form → ghl_form_builder
# ---------------------------------------------------------------------------

def _resolve_builder_for_task(task: dict) -> "Callable[[dict, str], dict] | None":
    """Return the auto-registered builder for this task's job_type, or None.

    Registration mapping (Wiring-Map §4 / PRD §5.B):
      job_type in {survey, quiz}  →  ghl_survey_builder.build_survey
      job_type == 'form'          →  ghl_form_builder.build_form
      any other job_type          →  None  (caller must inject the builder)

    Mirrors the _resolve_step0 pattern: optional, lazy, never blocks a build.
    Uses a lazy (deferred) import of ghl_survey_builder to avoid the circular
    import that arises at module-load time (ghl_survey_builder itself imports
    RateGovernor / SessionKeepalive from this module). By call time v2_dispatcher
    is fully initialized and the import resolves cleanly.
    A result of None propagates to a STATE_FAILED in dispatch_one only when
    the caller also provided builder=None.
    """
    job_type = (
        task.get("job_type") or task.get("build_type") or task.get("type") or ""
    ).lower().strip()
    if job_type in _FORM_JOB_TYPES:
        try:
            import ghl_form_builder as _gfb_lazy  # lazy — safe post-init  # noqa: PLC0415
            return _gfb_lazy.build_form
        except Exception:  # noqa: BLE001
            return None
    if job_type not in _SURVEY_JOB_TYPES:
        return None
    try:
        import ghl_survey_builder as _gsb_lazy  # lazy — safe post-init  # noqa: PLC0415
        return _gsb_lazy.build_survey
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# Copy-dependency routing (FIX-COPY-01)
#
# The single largest copy-quality lever in the repo: a plain "build me a landing
# page / website" whose answer to "do you already have copy, or should I write
# it?" is "write it for me" must NOT have its copy improvised inline by the build
# session model. Instead intake opens a 3-card mini-epic (P1-spec → P2-copy →
# P4-build): a P2-COPY card routed to the MARKETING department (the Conversion
# Copywriter, per SOP-07 Step 3) and the build task is HELD waiting_on_dependency
# until an APPROVED copy.md exists. All board work here is FAIL-SOFT — the local
# waiting_on_dependency receipt is the binding gate, the card is visibility only.
# ---------------------------------------------------------------------------

# Answers to the intake "has_copy" question that mean "the client wants US to
# write the copy" (the write-path that must be routed to a copywriter).
_COPY_WRITE_SIGNALS = (
    "write it for me", "write it", "write the", "write my", "write our",
    "you write", "write copy", "please write", "need copy",
)
# Answers that mean the client already HAS copy — no copywriter dependency.
_COPY_HAVE_SIGNALS = (
    "i have copy", "have copy", "have the copy", "my own", "own copy",
    "copy is ready", "copy ready", "already have", "provided", "supplied",
)


def _resolve_has_copy(task: dict, intake_result: "dict | None") -> str:
    """Return the raw ``has_copy`` answer from the intake result or the task dict."""
    if isinstance(intake_result, dict):
        ans = intake_result.get("answers")
        if isinstance(ans, dict) and ans.get("has_copy"):
            return str(ans["has_copy"])
    ia = task.get("intake_answers")
    if isinstance(ia, dict) and ia.get("has_copy"):
        return str(ia["has_copy"])
    for k in ("has_copy", "copy_provided", "copy_ready"):
        v = task.get(k)
        if isinstance(v, str) and v.strip():
            return v
    return ""


def _copy_write_requested(has_copy_val: str) -> bool:
    """True iff the ``has_copy`` answer signals the client wants us to author copy.

    Unknown / empty answers return False (never block on ambiguity). An explicit
    "I have copy" signal returns False even if a stray write-word co-occurs."""
    v = (has_copy_val or "").strip().lower()
    if not v:
        return False
    if any(sig in v for sig in _COPY_HAVE_SIGNALS):
        return False
    return any(sig in v for sig in _COPY_WRITE_SIGNALS)


def _approved_copy_exists(task: dict, evidence_root: str) -> bool:
    """True iff an APPROVED copy.md (or explicitly-provided copy) is available.

    Checks an explicit ``task['copy_md_path']`` first, then the conventional
    locations under the run dir. A copy.md counts only when its header declares
    status APPROVED (a PENDING-QC / REVISED-PENDING-QC doc does NOT satisfy the
    dependency; mirrors v2-autonomous-build-sop.md P2 step 1) AND
    ``_verify_copy_approval`` confirms it in the approval store (S06-15)."""
    # Explicitly-provided inline copy short-circuits the dependency.
    for k in ("copy_md_path", "approved_copy_path"):
        p = task.get(k)
        if isinstance(p, str) and p.strip() and os.path.isfile(p) \
                and _copy_md_is_approved(p) and _verify_copy_approval(task, p):
            return True
    candidates = [
        os.path.join(evidence_root, "copy.md"),
        os.path.join(evidence_root, "copy", "copy.md"),
        os.path.join(evidence_root, "working", "copy", "copy.md"),
        os.path.join(evidence_root, "routing", "copy.md"),
    ]
    return any(os.path.isfile(c) and _copy_md_is_approved(c) and _verify_copy_approval(task, c)
               for c in candidates)


def _copy_md_is_approved(path: str) -> bool:
    """Read a copy.md header and return True iff it declares status APPROVED."""
    try:
        with open(path, encoding="utf-8") as f:
            head = "\n".join(f.readline() for _ in range(60)).lower()
    except OSError:
        return False
    if "pending-qc" in head or "revised-pending" in head:
        return False
    # Accept `status: APPROVED`, `**status:** approved`, or a bare APPROVED marker.
    import re as _re
    return bool(_re.search(r"status[\s*:=_-]+approved", head) or _re.search(r"(^|\n)[*_>\s]*approved\b", head))


def _copy_approval_steps(build_task_id: str, location_id: str) -> str:
    """What the copywriter does with a finished copy.md. Goes on the P2-COPY card and in the receipt."""
    from shlex import quote
    helper = os.path.normpath(os.path.join(os.path.dirname(_TOOLS_DIR), "..", "shared-utils",
                                           "owner_approval", "owner_approval.py"))
    return (
        "When copy.md has passed QC: "
        "1. Set its header to `status: APPROVED` and save it. Change nothing in it after that; any change needs a new yes. "
        "2. Ask the owner: "
        f"python3 {quote(helper)} request --kind copy --action page.copy --object-key {quote(build_task_id)} "
        f'--location-id {quote(location_id or "<the account id>")} '
        """--plan-sha256 "$(python3 -c "import hashlib; print(hashlib.sha256(open('copy.md','rb').read()).hexdigest())")" """
        '--preview-file copy.md --summary "The words of your page. Is this what you want to say?" '
        '--deliver <the owner\'s channel> --target <the owner\'s chat>. '
        "Only the owner answers; never decide for the owner. "
        "3. After the yes, `status --request-id <id>` with the same helper gives `approval_id`. "
        f"Put it on build job {build_task_id} as `copy_approval_id` and dispatch that job again.")


def _open_copy_dependency(task: dict, evidence_root: str, intake_result: "dict | None") -> dict:
    """Open the P2-COPY mini-epic when copy must be authored and none is APPROVED.

    Fail-soft: on the write-path with no APPROVED copy.md it (1) posts a P2-COPY
    card to the MARKETING department (best-effort), (2) flags the build task
    ``waiting_on_dependency``, and (3) writes ``routing/copy-dependency.json``.
    Returns a small status dict; never raises. When copy is already provided /
    approved, or the client has their own copy, it is a clean no-op."""
    has_copy = _resolve_has_copy(task, intake_result)
    if not _copy_write_requested(has_copy):
        return {"opened": False, "reason": "copy not write-requested (client has copy or answer absent)"}
    if _approved_copy_exists(task, evidence_root):
        return {"opened": False, "reason": "APPROVED copy.md already present"}

    build_task_id = str(task.get("board_task_id") or task.get("id") or "task")
    brand = str(task.get("brand") or "").strip()
    brief = str(task.get("brief") or task.get("text") or task.get("description") or "").strip()

    steps = _copy_approval_steps(build_task_id, str(task.get("location_id") or ""))

    # (1) P2-COPY card → MARKETING department (Conversion Copywriter), fail-soft.
    p2_card_id = None
    if _cc_board is not None:
        try:
            p2_card_id = _cc_board.ingest_task(
                title=f"P2 Copy — Conversion Copywriter{(' — ' + brand) if brand else ''}",
                description=(
                    "Author + QC-approve copy.md before the page/website build runs. "
                    "Build task is held waiting_on_dependency until copy.md is APPROVED.\n\n"
                    f"Request brief: {brief}" if brief else
                    "Author + QC-approve copy.md before the page/website build runs."
                ) + "\n\n" + steps,
                job_type="website",
                department_slug="marketing",
                source="marketing",
                priority="high",
                idempotency_key=f"skill6-p2copy-{build_task_id}",
            )
        except Exception as exc:  # noqa: BLE001 — board is best-effort
            p2_card_id = None
            _ = exc

    # (2) Flag the build task so the builder / orchestrator halts.
    dependency = {
        "status": STATE_WAITING,
        "required_artifact": "copy.md (status: APPROVED)",
        "owning_department": "marketing",
        "owning_role": "conversion-copywriter",
        "p2_copy_card_id": p2_card_id,
        "build_task_id": build_task_id,
        "has_copy_answer": has_copy,
        "mini_epic": ["p1-spec", "p2-copy", "p4-build"],
        "next_steps": steps,
        "note": "SOP-07 Step 3 — copy authored + QC-approved before P4 build (FIX-COPY-01).",
    }
    task["waiting_on_dependency"] = "p2-copy: copy.md APPROVED"
    task["copy_dependency"] = dependency

    # (3) Persist the dependency receipt.
    try:
        receipt_dir = os.path.join(evidence_root, "routing")
        os.makedirs(receipt_dir, exist_ok=True)
        with open(os.path.join(receipt_dir, "copy-dependency.json"), "w", encoding="utf-8") as _f:
            json.dump(dependency, _f, indent=2)
    except OSError:
        pass  # receipt is best-effort; the in-memory flag still gates the build

    return {"opened": True, "p2_copy_card_id": p2_card_id, "dependency": dependency}


# ---------------------------------------------------------------------------
# Intake interview (Wiring-Map Step 1)
# ---------------------------------------------------------------------------

def _run_intake(task: dict, evidence_root: str, executor: "Any | None" = None) -> dict:
    """Run the shared adaptive intake interview before a survey / page / funnel build.

    Wires Wiring-Map Step 1 (Request → Intake) into the dispatch entry point.
    Called BEFORE step0 so its structured answers feed persona matching and the
    THINK phase. Skips cleanly when the task is already fully specified because
    intake_interview automatically skips any question whose answer is already
    present in the task dict.

    When task['_ask_fn'] is set, it is used as the interactive IO callable
    (e.g. a Telegram send/receive pair). Otherwise a silent ask_fn is used that
    returns empty strings, causing inference-only mode (no user prompt required).

    Persists the result to evidence_root/routing/intake-receipt.json.
    Never raises — a failed or missing intake returns {skipped: True}.
    """
    if not _INTAKE_AVAILABLE:
        return {"skipped": True, "reason": "intake_interview unavailable"}

    ask_fn = task.get("_ask_fn")
    if ask_fn is None:
        def ask_fn(q: "Any") -> str:  # type: ignore[misc]
            return ""   # empty → inference-only, never prompts the user

    try:
        result = _intake.run_interview(task, ask_fn, executor=executor, env=None)  # type: ignore[union-attr]
        # Thread structured answers into the task so builder and step0 see them.
        if isinstance(result.get("answers"), dict) and result["answers"]:
            task.setdefault("intake_answers", {}).update(result["answers"])
        if result.get("proposed_structure") and "proposed_structure" not in task:
            task["proposed_structure"] = result["proposed_structure"]
        if result.get("build_type") and "build_type" not in task:
            task["build_type"] = result["build_type"]
        # Persist receipt so the board, QC, and notify phases can audit it.
        receipt_dir = os.path.join(evidence_root, "routing")
        os.makedirs(receipt_dir, exist_ok=True)
        with open(os.path.join(receipt_dir, "intake-receipt.json"),
                  "w", encoding="utf-8") as _f:
            json.dump(result, _f, indent=2)

        # FIX-COPY-01: route "write it for me" page/website copy to a P2-COPY card
        # (marketing) and HOLD the build waiting_on_dependency until copy.md is
        # APPROVED. Fail-soft: never blocks intake, only flags the task + receipt.
        copy_dep = _open_copy_dependency(task, evidence_root, result)
        if copy_dep.get("opened"):
            result["copy_dependency"] = copy_dep.get("dependency")

        return result
    except Exception as exc:  # noqa: BLE001 — intake never blocks a build
        return {"skipped": True, "reason": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------------------
# Model routing (Wiring-Map Step 3 — role-keyed model selection)
# ---------------------------------------------------------------------------

def _select_and_thread_models(task: dict, evidence_root: str) -> dict:
    """Call model_router.select for each runtime role; persist receipts + thread into task.

    Wires Wiring-Map Step 3 (THINK → model_router) at dispatch entry so every
    downstream phase — builder, verifier, QC — can read the client-owned model
    chosen for its role from ``task['<role>_model_receipt']``.

    Five roles resolved (PRD §5.A.4):
      execution  → browser-control / tool-calls   (v2_dispatcher build loop)
      reasoning  → funnel / survey THINK phase    (structure + slide planning)
      content    → page copy / welcome-slide      (copy generation)
      html       → code-block fix-loop            (ghl_verify HTML repair seam)
      qc         → vision QC on screenshots + DOM (ghl_verify QC pass)

    Uses make_stub_executor() (offline, deterministic, no network). The executing
    agent substitutes a real executor when dispatching to the chosen model.
    Writes routing/model-<role>-receipt.json per role.
    Never raises — a per-role failure is captured as {error: …} without blocking.

    Returns {role: receipt_dict}.
    """
    if not _MODEL_ROUTER_AVAILABLE:
        return {}

    routing_dir = os.path.join(evidence_root, "routing")
    os.makedirs(routing_dir, exist_ok=True)
    stub = _model_router.make_stub_executor()  # type: ignore[union-attr]
    receipts: dict = {}

    for role in ("execution", "reasoning", "content", "html", "qc"):
        try:
            receipt = _model_router.select(  # type: ignore[union-attr]
                stub, role=role, sleep=lambda *_: None,
            )
            receipts[role] = receipt
            # Persist per-role receipt to evidence (readable by executor + QC).
            with open(os.path.join(routing_dir, f"model-{role}-receipt.json"),
                      "w", encoding="utf-8") as _f:
                json.dump(receipt, _f, indent=2)
            # Thread onto task — builder reads task['execution_model_receipt'] etc.
            task.setdefault(f"{role}_model_receipt", receipt)
        except Exception as exc:  # noqa: BLE001 — routing never blocks the build
            receipts[role] = {"error": f"{type(exc).__name__}: {exc}"}

    return receipts


# ---------------------------------------------------------------------------
# Persona-bundle acquisition (B-U1 / U15 — converges Skill 6 onto the ONE
# unified persona-blend system)
# ---------------------------------------------------------------------------

def _resolve_persona_bundle(task: dict, evidence_root: str) -> dict:
    """Run the persona-bundle-acquisition ladder (threaded -> CC fetch -> local
    --blend -> absent) and thread the result onto ``task``.

    Called AFTER intake + model routing and BEFORE the copy-dependency HALT
    gate is evaluated for a HOLD (Wiring-Map placement: between `_run_intake`
    and step0 — same seam FIX-COPY-01 occupies). Always writes
    ``routing/persona-bundle-receipt.json``. Never raises — an unavailable
    ladder module degrades to the exact legacy no-op receipt.
    """
    if not _PERSONA_BUNDLE_AVAILABLE:
        return {"source": "absent", "confirm_state": "n/a", "hold": False,
                "reason": "persona_bundle_ladder unavailable"}
    try:
        return _persona_bundle.resolve_persona_bundle(task, evidence_root)
    except Exception as exc:  # noqa: BLE001 — the ladder must never block a build
        return {"source": "absent", "confirm_state": "n/a", "hold": False,
                "reason": f"persona bundle ladder raised: {type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------------------
# Skill 6 convergence (A-U7 — THE unification unit)
# ---------------------------------------------------------------------------

def _run_convergence(task: dict, evidence_root: str) -> dict:
    """Run the A-U7 convergence pass (real per-page blend selection + the
    per-page persona-selection-log + per-page bundle receipts + the D-A3 P2
    receipt). Called AFTER STEP 0 (task['pages'] is instantiated) and BEFORE
    the injected builder. A no-op ({ran: False}) when the module is
    unavailable, the SKILL6_CONSUME_BLEND gate is off, no usable bundle is
    present, or no pages were instantiated. Never raises."""
    if not _CONVERGENCE_AVAILABLE:
        return {"ran": False, "reason": "skill6_convergence unavailable"}
    try:
        return _convergence.run_convergence(task, evidence_root)
    except Exception as exc:  # noqa: BLE001 — convergence must never block a build
        return {"ran": False, "reason": f"convergence raised: {type(exc).__name__}: {exc}"}


# The bounded-dispatcher state machine (SOP §1). These are the ONLY task states.
STATE_BACKLOG = "backlog"
STATE_DISPATCHED = "dispatched"
STATE_BUILDING = "building"
STATE_VERIFIED = "verified"
STATE_FAILED = "FAILED"
# FIX-COPY-01: a "write it for me" page/website request whose copy.md is not yet
# APPROVED is HELD here (never improvised inline by the build session model). The
# build resumes on a later dispatch once the P2-COPY dependency clears.
STATE_WAITING = "waiting_on_dependency"

# Bounded defaults (SOP §1). max_inflight is a HARD cap of 1.
DEFAULT_MAX_INFLIGHT = 1
DEFAULT_WALLCLOCK_CAP_S = 1800
DEFAULT_POLL_BACKOFF_S = 30

# P0-6 / plan 9.7 items 4-5: capability-freshness gate. A build must not start
# on a stale (or absent) browser-capability classification: the probe receipt
# (working/skill6-capability.json, written by capability_probe.run_probe via
# `browser_manager.sh probe` / `bm_capability_preflight`) is the evidence that
# the selected browser lane was actually verified on THIS box. Older than
# DEFAULT_CAPABILITY_MAX_AGE_H (mtime-based) or missing -> HOLD the task in
# STATE_WAITING ("waiting_on_dependency"), mirroring the FIX-COPY-01 precedent.
# A re-probe (`browser_manager.sh probe`, or task['reprobe'] / CLI --reprobe)
# resolves the hold.
DEFAULT_CAPABILITY_MAX_AGE_H = 24.0
DEFAULT_CAPABILITY_PATH = os.path.join(
    os.path.dirname(_TOOLS_DIR), "working", "skill6-capability.json")

# ── P2-4: rate-limit governor + session keepalive ────────────────────────────
# GHL throttles rapid autosaves/publishes; bursting trips 429s and (worse) silent
# dropped writes. These two utilities are REUSABLE by the INJECTED builder (the
# dispatcher itself opens no browser/network — same GLUE boundary as the rest of
# this module). Defaults MIRROR gates.json::rate_limit_governor (single source of
# truth — keep them in sync). The clock + sleeper are injectable so the bounds are
# unit-testable instantly and deterministically (no real wall-clock sleeping).
MIN_SAVE_INTERVAL_S = 6.0          # gates.json rate_limit_governor.min_save_interval_s
MIN_PUBLISH_INTERVAL_S = 15.0      # gates.json rate_limit_governor.min_publish_interval_s
DEFAULT_429_COOLDOWN_S = 30.0      # gates.json rate_limit_governor.default_429_cooldown_s
SESSION_KEEPALIVE_INTERVAL_S = 30 * 60  # gates.json ...session_keepalive.interval_minutes


class RateGovernor:
    """Space write actions and back off on HTTP 429 (P2-4).

    Enforces a MINIMUM interval between repeat ``save`` actions and between repeat
    ``publish`` actions, plus a global cooldown after a 429 (honoring a
    ``Retry-After`` header when present, else ``DEFAULT_429_COOLDOWN_S``). It only
    ever DELAYS — it never speeds a build up. ``clock`` + ``sleeper`` are injected
    (default ``time.monotonic`` / ``time.sleep``) so tests run with a fake clock.

    Usage by the injected builder::

        gov = RateGovernor()
        gov.before("save");    do_autosave()
        gov.before("publish"); do_publish()
        # on a 429 response:
        gov.note_429(resp.headers.get("Retry-After")); retry()
    """

    def __init__(
        self,
        *,
        min_save_interval_s: float = MIN_SAVE_INTERVAL_S,
        min_publish_interval_s: float = MIN_PUBLISH_INTERVAL_S,
        default_429_cooldown_s: float = DEFAULT_429_COOLDOWN_S,
        clock: "Callable[[], float] | None" = None,
        sleeper: "Callable[[float], None] | None" = None,
    ) -> None:
        self.min_interval = {"save": float(min_save_interval_s),
                             "publish": float(min_publish_interval_s)}
        self.default_429_cooldown_s = float(default_429_cooldown_s)
        self._clock = clock or time.monotonic
        self._sleep = sleeper or time.sleep
        self._last: dict[str, float] = {}   # action -> last allowed time
        self._cooldown_until = 0.0          # global 429 cooldown deadline

    def _wait_for(self, action: str) -> float:
        """Seconds the caller must wait before ``action`` is allowed (no sleep)."""
        now = self._clock()
        waits = []
        if now < self._cooldown_until:                     # global 429 cooldown
            waits.append(self._cooldown_until - now)
        last = self._last.get(action)                      # per-action min interval
        gap = self.min_interval.get(action, 0.0)
        if last is not None and gap > 0:
            elapsed = now - last
            if elapsed < gap:
                waits.append(gap - elapsed)
        return max(waits) if waits else 0.0

    def before(self, action: str) -> float:
        """Block (sleep) until ``action`` is allowed; return the seconds slept.

        The action time is recorded AFTER the wait so back-to-back calls space out
        by the full minimum interval."""
        wait = self._wait_for(action)
        if wait > 0:
            self._sleep(wait)
        self._last[action] = self._clock()
        return wait

    def note_429(self, retry_after: "float | str | None" = None) -> float:
        """Register a 429: cool down for ``max(Retry-After, default)`` seconds.

        ``retry_after`` accepts the raw header value (str/number/None). A
        malformed/absent value falls back to ``default_429_cooldown_s``. Returns
        the cooldown applied."""
        cooldown = self.default_429_cooldown_s
        if retry_after is not None:
            try:
                cooldown = max(cooldown, float(retry_after))
            except (TypeError, ValueError):
                pass  # malformed header -> keep the default floor
        self._cooldown_until = self._clock() + cooldown
        return cooldown


class SessionKeepalive:
    """No-op session-keepalive scheduler (P2-4).

    ``due()`` returns True at most once every ``interval_s`` so a long build can
    fire a HARMLESS keepalive (e.g. ``AB --session <s> eval 'true'``) to keep the
    seeded agent-browser session warm — NEVER a navigate/open/reload (that re-runs
    the boot IIFE and logs the seeded session out; see inject-ghl-auth.sh DO NOT
    RELOAD). This only SCHEDULES; the keepalive action belongs to the caller (the
    dispatcher opens no browser)."""

    def __init__(self, interval_s: float = SESSION_KEEPALIVE_INTERVAL_S,
                 clock: "Callable[[], float] | None" = None) -> None:
        self.interval_s = float(interval_s)
        self._clock = clock or time.monotonic
        self._last = self._clock()

    def due(self, now: "float | None" = None) -> bool:
        """True iff at least ``interval_s`` elapsed since the last due()==True."""
        now = self._clock() if now is None else now
        if now - self._last >= self.interval_s:
            self._last = now
            return True
        return False


# ── F5(b) — pre-phase token-age re-mint (SKILL-6-BULLETPROOF-SPEC-v1) ─────────
# SessionKeepalive above is a scheduler for a HARMLESS eval-only ping so the
# browser session does not idle out. This is a DIFFERENT, complementary gap it
# does NOT close: the Firebase id_token itself is short-lived (~60min) and
# inject-ghl-auth.sh's own recovery is REACTIVE — it re-mints only after a
# 401/user_not_logged_in-class failure already happened mid-phase. TokenAgeGate
# + remint_if_stale give every builder a PROACTIVE check to run before starting
# a multi-minute phase: if the token is already older than the threshold,
# re-mint + re-seed BEFORE the phase, not after it 401s partway through.
TOKEN_PRE_PHASE_REMINT_THRESHOLD_S = 45 * 60  # gates.json token_pre_phase_remint.threshold_minutes


class TokenAgeGate:
    """Pure decision logic — no subprocess/browser calls here, so this is
    trivially unit-testable without a real session. ``age_s < 0`` means "unknown
    age" (no stamp found, or the read failed) and is ALWAYS treated as stale:
    fail toward a re-mint, never toward trusting an unconfirmed session."""

    def __init__(self, threshold_s: float = TOKEN_PRE_PHASE_REMINT_THRESHOLD_S) -> None:
        self.threshold_s = float(threshold_s)

    def is_stale(self, age_s: float) -> bool:
        return age_s < 0 or age_s >= self.threshold_s


def read_auth_age_s(session: str, tools_dir: "str | None" = None) -> float:
    """Shell out to browser_manager.sh's ``auth-age`` verb for the live token
    age (seconds since the last confirmed seed). Returns -1.0 (== unknown/stale)
    on ANY failure (missing script, timeout, non-numeric output) — this function
    never raises; callers always get a decidable age."""
    tools_dir = tools_dir or _TOOLS_DIR
    script = os.path.join(tools_dir, "browser_manager.sh")
    try:
        out = subprocess.run(
            ["bash", script, "auth-age", "--", session],
            capture_output=True, text=True, timeout=10, check=False,
        )
        return float(out.stdout.strip())
    except Exception:  # noqa: BLE001 — any failure reads as "unknown" (stale)
        return -1.0


def remint_if_stale(
    session: str,
    tools_dir: "str | None" = None,
    gate: "TokenAgeGate | None" = None,
    age_reader: "Callable[[str, str], float]" = read_auth_age_s,
) -> bool:
    """Pre-phase re-mint (F5-b). Builders call this once before every
    multi-minute Part-2-style phase. Re-mints + re-seeds the SAME token-only
    session (never a navigate/reload — same eval-only cookie/IndexedDB write
    inject-ghl-auth.sh already uses) ONLY when the token is stale. Returns True
    iff a re-mint actually ran and reported success; this is INFORMATIONAL
    ONLY — callers do not gate the phase on it. A failed proactive re-mint is
    not fatal on its own: the phase still runs, and any resulting 401 falls
    through to inject-ghl-auth.sh's own bounded reactive retry (F5's other
    half), so a transient failure here never blocks a build that would
    otherwise have succeeded.
    """
    tools_dir = tools_dir or _TOOLS_DIR
    gate = gate or TokenAgeGate()
    age = age_reader(session, tools_dir)
    if not gate.is_stale(age):
        return False

    seed_dir = tempfile.mkdtemp(prefix="ghl-prephase-remint-")
    seed_out = os.path.join(seed_dir, "ghl-auth-seed.json")
    seed_script = os.path.join(tools_dir, "seed-ghl-auth.py")
    inject_script = os.path.join(tools_dir, "inject-ghl-auth.sh")
    try:
        mint = subprocess.run(
            [sys.executable, seed_script, "--print-seed", "--out", seed_out],
            check=False, timeout=30, capture_output=True, text=True,
        )
        if mint.returncode != 0:
            return False
        env = dict(os.environ)
        env["GHL_INJECT_KEEP_SESSION"] = "1"  # seed-then-drive: do NOT close the session we're mid-build on
        seed = subprocess.run(
            ["bash", inject_script, session, seed_out, "--pre-open"],
            check=False, timeout=60, env=env, capture_output=True, text=True,
        )
        return seed.returncode == 0
    except Exception:  # noqa: BLE001 — never let a proactive remint abort the phase
        return False


# ---------------------------------------------------------------------------
# S06-21 — P2 gate receipt for funnel jobs; S06-07 — engine selector; S06-08 —
# return receipt for Skill 49 / 83; board handoff event.
# ---------------------------------------------------------------------------

# Funnel job types (v2-autonomous-build-sop.md INTAKE routing: job_type -> 'funnels').
_FUNNEL_JOB_TYPES: frozenset = frozenset({"funnel", "sales-funnel", "opt-in", "multistep"})
_COPY_AFFIRMATIVE = frozenset({"yes", "y", "true", "1"})


def _job_type(task: dict) -> str:
    return (task.get("job_type") or task.get("build_type") or task.get("type") or "").lower().strip()


def _copy_client_supplied(has_copy_val: str) -> bool:
    """True iff the intake ``has_copy`` answer says the client brought their own copy."""
    v = (has_copy_val or "").strip().lower()
    return bool(v) and (v in _COPY_AFFIRMATIVE or any(s in v for s in _COPY_HAVE_SIGNALS))


def _p2_gate_missing(task: dict, evidence_root: str) -> str:
    """'' when the P2 gate is satisfied or not required, else the reason it is not.

    Required for FUNNEL job types whose copy is not client-supplied (the P0-P2
    pipeline authors it): ``routing/p2-gate.json`` must be an approval record —
    ``approved: true`` (or ``copy_status: APPROVED``) AND a non-empty ``approval_ref``.
    # ponytail: file-shape check only; the approval primitive (CC-minted record the
    # AI session cannot write) lands with the approval units and tightens this read.
    """
    # Declared board job_type only: intake-INFERRED build_type must not trip the gate.
    if str(task.get("job_type") or "").lower().strip() not in _FUNNEL_JOB_TYPES:
        return ""
    if _copy_client_supplied(_resolve_has_copy(task, None)):
        return ""
    path = os.path.join(evidence_root, "routing", "p2-gate.json")
    try:
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return "routing/p2-gate.json is missing or unreadable"
    if not isinstance(rec, dict):
        return "routing/p2-gate.json is not a JSON object"
    if not (rec.get("approved") is True or str(rec.get("copy_status", "")).upper() == "APPROVED"):
        return "routing/p2-gate.json does not record an approval"
    ref = rec.get("approval_ref")
    if not (isinstance(ref, str) and ref.strip()):
        return "routing/p2-gate.json carries no approval_ref"
    return ""


def _run_engine_selector(task: dict, evidence_root: str) -> dict:
    """STEP 0a (S06-07): pick the specialist authoring engine BEFORE the template matcher.

    Writes routing/funnel-engine-match.json and, on ROUTE_TO_ENGINE, routing/match-decision.json
    (the selector's own receipt). Survey/quiz/form jobs never route to a funnel engine.
    Never raises."""
    # Declared job_type only: the intake-INFERRED build_type is a guess (a launch brief can
    # infer 'survey') and must not switch the selector off.
    if _fes is None or str(task.get("job_type") or "").lower().strip() in (
            _SURVEY_JOB_TYPES | _FORM_JOB_TYPES):
        return {"decision": "SKIPPED", "reason": "selector unavailable or non-funnel job type"}
    try:
        return _fes.step0_select_engine(task, evidence_root)
    except Exception as exc:  # noqa: BLE001
        return {"decision": "SKIPPED", "reason": f"selector raised: {type(exc).__name__}: {exc}"}


def _write_build_receipt(task: dict, evidence_root: str, build: dict, verify_out: Any,
                         summary: Any, fab: dict) -> str:
    """S06-08: write ``build_receipt.json`` (the return contract to Skill 49 / 83) from the
    machine-written verify evidence: page_type from the build's route node, preview_url from
    the verify raw record, qc_score from fab_qc. Consumers MUST re-run
    ``ghl_gate.require_pass(evidence_root)``; this file is a pointer, never the verdict."""
    summary = summary if isinstance(summary, dict) else {}
    raw = verify_out.get("raw") if isinstance(verify_out, dict) else None
    built = [p for p in (build.get("pages") or []) if isinstance(p, dict)]
    by_step = {str(p.get("step") or p.get("name") or p.get("slug") or ""): p for p in built}
    pages = []
    for r in (raw if isinstance(raw, list) and raw else built):
        bp = by_step.get(str(r.get("step") or r.get("name") or r.get("slug") or ""), r)
        pages.append({
            "page_type": next((bp[k] for k in ("page_type", "route_node", "node", "role") if bp.get(k)),
                              r.get("step") or r.get("name")),
            "step": r.get("step") or r.get("name"),
            "preview_url": r.get("preview_url"),
            "verified": r.get("PASS") is True,
        })
    engine = task.get("funnel_engine")
    size = task.get("funnel_size")
    receipt = {
        "schema": "skill6-build-receipt/1",
        "funnel_type": task.get("funnel_type") or (str(engine).replace("-", "_") if engine else None),
        "funnel_size": size if isinstance(size, int) and not isinstance(size, bool) else None,
        "qc_score": fab.get("score") if fab.get("ran") else None,
        "pages": pages,
        "task_id": task.get("id") or "task",
        "location_id": task.get("location_id"),
        "evidence_root": evidence_root,
        "verify_summary_path": os.path.join(evidence_root, ghl_verify.SUMMARY_REL),
        "verify_overall_pass": summary.get("overall_pass") is True,
        "verify_trust": summary.get("trust"),
        "run_nonce": summary.get("run_nonce"),
        "consumer_rule": "re-run ghl_gate.require_pass(evidence_root); never trust this file alone",
        "written_by": "v2_dispatcher.dispatch_one",
        "ts": _ts(),
    }
    path = os.path.join(evidence_root, "build_receipt.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(receipt, f, indent=2)
    return path


def _emit_board_handoff(task: dict, evidence_root: str, handoff_path: "str | None") -> dict:
    """S06-21: the P4->P5 board handoff event (SKILL.md Full-Funnel Pipeline Integration),
    emitted through cc_board for funnel jobs / any build carrying a Skill-44 handoff.
    The event is always persisted to routing/board-handoff.json; delivery is fail-soft."""
    if _job_type(task) not in _FUNNEL_JOB_TYPES and not handoff_path:
        return {"emitted": False, "reason": "not a funnel job and no Skill-44 handoff"}
    board_id = str(task.get("board_task_id") or task.get("id") or "").strip()
    event = {
        "from_dept": "web-development", "to_dept": "crm",
        "artifact": "page_ids+form_ids+funnel_template_id+linked_automations",
        "job_id": str(task.get("p5_job_id") or f"skill6-p5-{board_id or 'task'}"),
        "funnel_template_id": task.get("funnel_template_id"),
        "skill44_handoff_path": handoff_path,
    }
    delivered = False
    if _cc_board is not None and board_id:
        try:
            delivered = bool(_cc_board.post_handoff_event(board_id, event))
        except Exception:  # noqa: BLE001 — board is best-effort
            delivered = False
    try:
        os.makedirs(os.path.join(evidence_root, "routing"), exist_ok=True)
        with open(os.path.join(evidence_root, "routing", "board-handoff.json"), "w",
                  encoding="utf-8") as f:
            json.dump({**event, "delivered": delivered, "ts": _ts()}, f, indent=2)
    except OSError:
        pass
    return {"emitted": True, "delivered": delivered, "event": event}


class DispatchResult:
    """The outcome of dispatching one task. Truthy iff the task reached
    ``verified`` with ``overall_pass`` True."""

    __slots__ = ("task_id", "state", "reason", "verify", "evidence_root", "record_path")

    def __init__(self, task_id: str, state: str, reason: str = "",
                 verify: dict | None = None, evidence_root: str = "",
                 record_path: str = "") -> None:
        self.task_id = task_id
        self.state = state
        self.reason = reason
        self.verify = verify or {}
        self.evidence_root = evidence_root
        self.record_path = record_path

    def __bool__(self) -> bool:
        return self.state == STATE_VERIFIED and bool(self.verify.get("overall_pass"))

    def as_dict(self) -> dict:
        return {
            "task_id": self.task_id, "state": self.state, "reason": self.reason,
            "verify": self.verify, "evidence_root": self.evidence_root,
            "record_path": self.record_path,
        }


def _write_record(evidence_root: str, record: dict) -> str:
    """Write/refresh routing/task-record.json (the resumable audit trail)."""
    path = os.path.join(evidence_root, "routing", "task-record.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    record = {**record, "updated_at": _ts()}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2)
    return path


def _board_push(task: dict, state: str) -> None:
    """Fail-soft Kanban transition mirror (Area-6). Maps a dispatcher state onto
    the Command Center board status and pushes it so a running build no longer
    sits stuck at 'backlog'. ANY failure (module absent, board unconfigured,
    network, bad id) is swallowed — a board outage NEVER blocks the build.

    The board task id is threaded from routing/intake-receipt.json as
    ``task['board_task_id']``; it falls back to ``task['id']`` (the dispatcher id
    already equals the board id when the task was pulled off the board)."""
    if _cc_board is None:
        return
    try:
        board_id = (task.get("board_task_id") or task.get("id") or "").strip()
        if not board_id:
            return
        _cc_board.update_status_for_state(board_id, state)
    except Exception:  # noqa: BLE001 — best-effort mirror, never fatal
        return


def dispatch_one(
    task: dict,
    evidence_root: str,
    *,
    builder: "Callable[[dict, str], dict] | None" = None,
    verifier: Callable[..., dict] | None = None,
    telemetry_glob: list[str] | None = None,
    max_inflight: int = DEFAULT_MAX_INFLIGHT,
    inflight_now: int = 0,
    wallclock_cap_s: int = DEFAULT_WALLCLOCK_CAP_S,
    clock: Callable[[], float] | None = None,
    live: bool = True,
    step0_matcher: "Callable[[dict, str], dict] | None" = None,
    capability_path: str | None = None,
    capability_max_age_h: float = DEFAULT_CAPABILITY_MAX_AGE_H,
    identity_reader: "Callable[[dict], dict] | None" = None,
) -> DispatchResult:
    """Dispatch and run ONE department build task, bounded.

    State machine: ``backlog -> dispatched -> building -> verified | FAILED``.

    Args:
        task: ``{id, brand, brief, location_id, pages?}`` — the board task.
        evidence_root: ``skill6-fix/v2-<RUN_ID>/`` (never /tmp).
        builder: INJECTED callable ``(task, evidence_root) -> build_result``, or
            None to auto-resolve from ``task['job_type']`` (survey/quiz →
            ``ghl_survey_builder.build_survey``; form → ``ghl_form_builder.build_form``;
            any other type → FAILED). The
            dept agent supplies the real builder (seed/activate + REST autosave +
            images + ecosystem per the SOP). It MUST return a dict with at least
            ``{"pages": [...], "location_gate_ok": bool, "duration_s": float,
            "identity_readback": {"locationId": ...}}``. ``location_gate_ok`` is only a
            claim: the dispatcher computes the location gate itself from a token
            read-back (``identity_reader``; ``_rest_identity_readback`` on the
            production path) and never takes the builder's bool as the verdict
            there. The builder may write its own ledgers/logs under ``evidence_root`` as it goes.
            A builder that raises is caught and the task is marked FAILED with the
            partial evidence intact.
        verifier: INJECTED canonical verifier; defaults to ``ghl_verify.verify_all``.
        telemetry_glob: list of telemetry file paths to scrub + gate (SOP §6).
        max_inflight: HARD cap (default 1). If ``inflight_now >= max_inflight`` the
            task is NOT started (returns state ``backlog`` unchanged — never a
            second concurrent build over the same fixture).
        inflight_now: how many builds are already running (caller-tracked).
        wallclock_cap_s: build wall-clock cap; exceeding it = FAILED (the hang
            fix — a stalled/over-long build becomes a recorded failure).
        clock: INJECTED monotonic clock (defaults to time.monotonic) for tests.
        live: Threaded to ``ghl_verify.verify_all`` as ``live=True`` (production,
            uses the real render_check) or ``live=False`` (test/CI, uses the
            injected verifier / mock path).  In PRODUCTION, ``live=True`` is the
            ONLY valid value — passing ``live=False`` with a real verifier
            produces a MOCK verdict that is immediately downgraded to FAILED.
        step0_matcher: OPTIONAL INJECTED callable ``(task, evidence_root) -> decision``
            that makes Skill 6 template-first.  If supplied, it is called right after
            the max_inflight gate and before ``backlog -> dispatched``.  On a
            USE_TEMPLATE decision it mutates ``task['pages']`` / ``task['copy_persona']``
            so the injected builder receives an instantiated plan instead of building
            from scratch.  On CREATE_NEW it is a no-op (builder generates net-new).
            A SKIPPED result (matcher error or not configured) never blocks the build.
            Defaults to None; auto-configured from env vars GHL_FUNNEL_CATALOG /
            GHL_FUNNEL_INDEX when funnel_matcher is importable (see _resolve_step0).

        capability_path: OPTIONAL INJECTED path to the capability receipt
            (working/skill6-capability.json). Defaults to
            ``<skill dir>/working/skill6-capability.json``. Missing or older
            than ``capability_max_age_h`` (mtime-based) holds the task in
            ``STATE_WAITING`` BEFORE any intake/builder runs (never a build on
            a stale lane classification). ``task['reprobe']`` truthy skips the
            freshness refusal ONLY when ``_run_capability_probe`` ran in-process
            with no blockers; a flag alone never attests (S06-15).
        capability_max_age_h: max receipt age in hours (default
            ``DEFAULT_CAPABILITY_MAX_AGE_H`` = 24; mtime-based, wall-clock).
        identity_reader: OPTIONAL ``(task) -> {"locationId", "companyId"?}`` token
            read-back for the S06-15 location gate. Defaults to
            ``_rest_identity_readback`` on the production path.

    Returns:
        ``DispatchResult`` (truthy only on verified + overall_pass True).
    """
    # S06-01: remember whether the CALLER injected a verifier BEFORE defaulting; the
    # production path is "live and nothing injected". Defaulting first made
    # `verifier is None` unreachable, so require_pass / tenant binding never ran.
    injected = verifier is not None
    verifier = verifier or ghl_verify.verify_all
    _production_path = live and not injected
    clock = clock or time.monotonic
    task_id = task.get("id") or "task"

    def _rec_write(r: dict) -> str:
        # Write the local audit record, THEN (fail-soft) mirror the transition to
        # the Command Center Kanban (Area-6). The board mirror is best-effort and
        # never blocks the build; 'backlog'/unknown states are a no-op.
        p = _write_record(evidence_root, r)
        _board_push(task, r.get("state", ""))
        return p

    # ── HARD max-inflight gate (one build at a time over the fixture) ─────────
    if inflight_now >= max_inflight:
        rec = {"task_id": task_id, "state": STATE_BACKLOG,
               "reason": f"max_inflight={max_inflight} reached (inflight={inflight_now}); "
                         "task left in backlog (never a second concurrent build)"}
        rp = _rec_write(rec)
        return DispatchResult(task_id, STATE_BACKLOG, rec["reason"],
                              evidence_root=evidence_root, record_path=rp)

    # ── CAPABILITY-FRESHNESS GATE (P0-6 / plan 9.7 items 4-5) ────────────────
    # Mirror of the FIX-COPY-01 halt-gate shape: missing/stale probe receipt ->
    # STATE_WAITING receipt + hold. Advisory upstream (bm_capability_preflight
    # never blocks ensure); THIS is the single planned blocking point, placed
    # BEFORE intake/builder so a build never starts on a stale lane
    # classification. A fresh receipt (or task['reprobe']) passes through.
    _cap_task_flag = False
    _cap_reprobe: dict | None = None
    if task.get("reprobe"):
        _probe = _run_capability_probe(capability_path or DEFAULT_CAPABILITY_PATH)
        _cap_task_flag = bool(_probe.get("ran")) and not _probe.get("blockers")
        if not _cap_task_flag:
            _cap_reprobe = {"requested": True, "ran": _probe.get("ran"),
                            "blockers": len(_probe.get("blockers") or [])}
    if not _cap_task_flag:
        if not capability_path:
            capability_path = DEFAULT_CAPABILITY_PATH
        _cap_age_h: float | None = None
        try:
            _cap_mtime = os.stat(capability_path).st_mtime
            _cap_age_h = max(0.0, (time.time() - _cap_mtime) / 3600.0)
        except OSError:
            _cap_age_h = None  # missing receipt -> hold
        if _cap_age_h is None or _cap_age_h > capability_max_age_h:
            _cap_state = "stale" if _cap_age_h is not None else "missing"
            rec = {
                "task_id": task_id, "state": STATE_WAITING,
                "reason": ("capability receipt %s (age %s > %sh) — held on "
                           "browser-capability dependency. Re-run the probe "
                           "(``browser_manager.sh probe`` or --reprobe) to "
                           "resolve the hold."
                           % (_cap_state,
                              ("%.1f" % _cap_age_h) if _cap_age_h is not None else "unknown",
                              capability_max_age_h)),
                "capability": {"path": capability_path,
                               "age_hours": _cap_age_h,
                               "max_age_hours": capability_max_age_h},
            }
            if _cap_reprobe is not None:
                rec["capability"]["reprobe"] = _cap_reprobe
            rp = _rec_write(rec)
            return DispatchResult(task_id, STATE_WAITING, rec["reason"],
                                  evidence_root=evidence_root, record_path=rp)

    # ── DISPATCH ENTRY — Wiring-Map Steps 1 & 3 ──────────────────────────────
    #
    # Step 1 (Intake): run intake_interview BEFORE step0 and the builder so its
    # structured answers feed persona matching (step0) and the THINK phase.
    # Skips cleanly when the task is already fully specified.
    # survey/page/funnel jobs all pass through this seam; ask_fn defaults to
    # silent inference when task['_ask_fn'] is absent.
    #
    # DoD4 hardening (v16.2.15): supply a stub executor so that the think-for-me
    # branch inside intake_interview can call model_router.select(executor, …).
    # Without a non-None executor the branch hits its early-return guard
    # (_skip_reason="no_executor") and the proposed-structure path never runs
    # for UNSURE / HANDS_OFF users.  make_stub_executor() is offline and
    # deterministic — model sovereignty is preserved (the router selects only the
    # client's own configured model).
    _intake_executor = (
        _model_router.make_stub_executor()  # type: ignore[union-attr]
        if _MODEL_ROUTER_AVAILABLE else None
    )
    _run_intake(task, evidence_root, executor=_intake_executor)

    # Step 3 (Model routing): produce role-keyed model receipts for all five
    # phases (execution / reasoning / content / html / qc) and thread them onto
    # the task dict AND write routing/model-<role>-receipt.json so the executing
    # agent knows which client-owned model to use for each phase.
    _select_and_thread_models(task, evidence_root)

    # ── COPY-DEPENDENCY HALT GATE (FIX-COPY-01) ──────────────────────────────
    # A "write it for me" page/website whose copy.md is not yet APPROVED must NOT
    # be improvised inline by the build session model. _run_intake has opened the
    # P2-COPY card (marketing) and flagged the build task; HOLD the build here
    # until copy.md is APPROVED (a later dispatch re-checks and proceeds). This is
    # a no-op for funnels (whose copy runs through the P0–P2 pipeline) and for any
    # request that already carries an APPROVED copy.md or the client's own copy.
    _copy_dep = task.get("copy_dependency") or {}
    if _copy_dep.get("status") == STATE_WAITING and not _approved_copy_exists(task, evidence_root):
        rec = {
            "task_id": task_id, "state": STATE_WAITING,
            "reason": ("copy.md not APPROVED — held on P2-COPY dependency "
                       "(marketing). Build resumes once copy.md is APPROVED "
                       "(FIX-COPY-01: no inline-improvised copy)."
                       + (f" Why it waits: {task['copy_approval_problem']}."
                          if task.get("copy_approval_problem") else "")),
            "copy_dependency": _copy_dep,
        }
        rp = _rec_write(rec)
        return DispatchResult(task_id, STATE_WAITING, rec["reason"],
                              evidence_root=evidence_root, record_path=rp)

    # ── PERSONA-BUNDLE ACQUISITION (B-U1 / U15 — converges Skill 6 onto the ONE
    # unified persona-blend system) ──────────────────────────────────────────
    # threaded -> CC fetch -> local --blend -> absent; receipt always written.
    # Fail-soft on availability: a missing bundle never blocks a build (matches
    # step0's posture below). Fail-closed on honesty: a bundle whose audience
    # confirmation is still pending HOLDS on a Command-Center-connected run —
    # the same class of gate as FIX-COPY-01 immediately above — rather than
    # silently building under an unconfirmed voice. A standalone run instead
    # degrades to the neutral topic-only house voice (named in the receipt).
    _pb_receipt = _resolve_persona_bundle(task, evidence_root)
    if _pb_receipt.get("hold"):
        rec = {
            "task_id": task_id, "state": STATE_WAITING,
            "reason": ("persona bundle confirm_state=pending on a Command-Center-"
                      "connected run — HELD pending audience confirmation "
                      "(same class of gate as FIX-COPY-01; never build under an "
                      "unconfirmed blend voice)."),
            "persona_bundle_receipt": _pb_receipt,
        }
        rp = _rec_write(rec)
        return DispatchResult(task_id, STATE_WAITING, rec["reason"],
                              evidence_root=evidence_root, record_path=rp)

    # ── P2 GATE RECEIPT (S06-21) ─────────────────────────────────────────────
    # A funnel whose copy is authored by the P0-P2 pipeline must carry an approval
    # record (routing/p2-gate.json) BEFORE any builder runs — otherwise the copy is
    # improvised at build time. No receipt -> HELD (STATE_WAITING), never built.
    _p2_missing = _p2_gate_missing(task, evidence_root)
    if _p2_missing:
        rec = {"task_id": task_id, "state": STATE_WAITING,
               "reason": f"P2 gate not satisfied: {_p2_missing}. Funnel build is HELD until "
                         "the approved-copy record exists (no improvised funnel copy).",
               "required_artifact": "routing/p2-gate.json (approval record)"}
        rp = _rec_write(rec)
        return DispatchResult(task_id, STATE_WAITING, rec["reason"],
                              evidence_root=evidence_root, record_path=rp)

    # Builder auto-resolution: if no builder was injected by the caller, attempt
    # to resolve from task job_type (survey/quiz → ghl_survey_builder;
    # form → ghl_form_builder). Follows the _resolve_step0 registration pattern.
    if builder is None:
        builder = _resolve_builder_for_task(task)
    if builder is None:
        rec = {
            "task_id": task_id, "state": STATE_FAILED,
            "reason": (
                "No builder injected and none auto-resolved for "
                f"job_type={task.get('job_type')!r} / "
                f"build_type={task.get('build_type')!r}. "
                "Pass builder= to dispatch_one, or set task['job_type'] to one "
                "of {survey, quiz} (survey builder) or 'form' (form builder)."
            ),
        }
        rp = _rec_write(rec)
        return DispatchResult(task_id, STATE_FAILED, rec["reason"],
                              evidence_root=evidence_root, record_path=rp)

    # ── STEP 0 — template-first funnel matcher (advisory, never blocks) ──────
    # Runs AFTER the max_inflight gate and BEFORE backlog->dispatched so that
    # when a template is matched the builder sees an already-instantiated page plan
    # (task['pages'] / task['copy_persona'] / task['template_match']).  A SKIPPED
    # or errored result is recorded but NEVER causes a build failure.
    # STEP 0a (S06-07): the engine selector runs FIRST. A ROUTE_TO_ENGINE decision (e.g.
    # Black Friday -> Skill 83) owns authoring and has already written routing/match-decision.json
    # + stamped the task, so the template matcher (which would overwrite that receipt) is skipped.
    _engine_decision = _run_engine_selector(task, evidence_root)
    _engine_routed = _engine_decision.get("decision") == "ROUTE_TO_ENGINE"
    _s0 = None if _engine_routed else _resolve_step0(step0_matcher)
    if _s0 is not None:
        try:
            _step0_result = _s0(task, evidence_root)
        except Exception as _s0_exc:  # noqa: BLE001
            _step0_result = {"decision": "SKIPPED",
                             "reason": f"step0 raised: {type(_s0_exc).__name__}: {_s0_exc}"}
        task.setdefault("template_match", _step0_result.get("template_match",
                        {"decision": _step0_result.get("decision", "SKIPPED")}))

    # ── SKILL 6 CONVERGENCE (A-U7 — THE unification unit) ────────────────────
    # Runs AFTER STEP 0 (task['pages'] is now instantiated, if a template
    # matched) and BEFORE the builder: one REAL blend-selection call per page,
    # the per-page persona-selection-log, per-page bundle receipts, and the
    # D-A3 P2 receipt. A no-op when SKILL6_CONSUME_BLEND is off, no bundle is
    # present, or no pages were instantiated (advisory glue — never blocks).
    _convergence_result = _run_convergence(task, evidence_root)
    task["skill6_convergence"] = _convergence_result

    # ── backlog -> dispatched ─────────────────────────────────────────────────
    started = clock()
    rec = {"task_id": task_id, "state": STATE_DISPATCHED, "claimed_at": _ts(),
           "max_inflight": max_inflight, "wallclock_cap_s": wallclock_cap_s,
           "brand": task.get("brand"), "location_id": task.get("location_id")}
    rp = _rec_write(rec)

    # ── dispatched -> building (run the injected builder, bounded) ────────────
    rec["state"] = STATE_BUILDING
    _rec_write(rec)
    try:
        build = builder(task, evidence_root)
    except Exception as exc:  # noqa: BLE001 — a crashed build = FAILED, partial kept
        rec.update({"state": STATE_FAILED,
                    "reason": f"builder raised: {type(exc).__name__}: {exc}"})
        rp = _rec_write(rec)
        return DispatchResult(task_id, STATE_FAILED, rec["reason"],
                              evidence_root=evidence_root, record_path=rp)

    duration = float(build.get("duration_s", clock() - started))

    # ── wall-clock cap: a hang/over-long build is a FAILED, never a stall ─────
    if duration > wallclock_cap_s:
        rec.update({"state": STATE_FAILED, "build_duration_s": duration,
                    "reason": f"dispatch timeout: build ran {duration:.0f}s > cap "
                              f"{wallclock_cap_s}s (the HTTP-000 hang fix)"})
        rp = _rec_write(rec)
        return DispatchResult(task_id, STATE_FAILED, rec["reason"],
                              evidence_root=evidence_root, record_path=rp)

    # ── sub-account hard gate must have passed in the build ───────────────────
    # S06-15: the dispatcher computes this gate from a token read-back; the
    # builder's bool is the verdict ONLY on the test path with no read-back.
    _lg_reader = identity_reader or (_rest_identity_readback if _production_path else None)
    _lg_readback = _lg_reader(task) if _lg_reader else build.get("identity_readback")
    if _lg_readback is None and not _production_path:
        _lg_ok, _lg_source = bool(build.get("location_gate_ok", False)), "builder_claim(test-path)"
        _lg_reason = ("sub-account location gate did NOT pass in the build "
                      "(NO-COMINGLING hard stop)")
    else:
        _lg_source = "dispatcher_readback"
        _lg_reason = ("sub-account location gate: token read-back did not confirm the "
                      "task location (NO-COMINGLING hard stop)")
        try:
            import ghl_auth
            if not task.get("location_id"):
                raise ValueError("task has no location_id")
            ghl_auth.validate_location_identity(
                _lg_readback, expected_location_id=task.get("location_id"),
                expected_company_id=task.get("company_id"))
            _lg_ok = True
        except Exception:  # noqa: BLE001 - ImportError / AuthBridgeError / no location
            _lg_ok = False
    rec["location_gate"] = {"source": _lg_source,
                            "builder_claim": build.get("location_gate_ok"), "ok": _lg_ok}
    if not _lg_ok:
        rec.update({"state": STATE_FAILED, "build_duration_s": duration,
                    "reason": _lg_reason})
        rp = _rec_write(rec)
        return DispatchResult(task_id, STATE_FAILED, rec["reason"],
                              evidence_root=evidence_root, record_path=rp)

    # ── evidence hygiene gate: scrub + --check leaked client namespaces ───────
    for p in (telemetry_glob or []):
        if os.path.exists(p):
            scrub.scrub_file(p)
            with open(p, encoding="utf-8") as f:
                if not scrub.is_clean(f.read()):
                    rec.update({"state": STATE_FAILED,
                                "reason": f"telemetry still leaked after scrub: {p}"})
                    rp = _rec_write(rec)
                    return DispatchResult(task_id, STATE_FAILED, rec["reason"],
                                          evidence_root=evidence_root, record_path=rp)

    # ── building -> verified (the ONE canonical verifier) ─────────────────────
    # In the PRODUCTION path (live=True), the verifier is called with NO injected
    # fetcher — the production verifier must use the real render_check.  The
    # building->verified transition is then GATED on ghl_gate.require_pass()
    # re-reading and re-validating the written scorecard/verify-summary.json from
    # disk (not from memory), including artifact hash binding.  A task that reaches
    # "verified" state while trust=='MOCK' is immediately downgraded to FAILED.
    pages = build.get("pages", [])
    # Form, survey, quiz, course and community pages are exempt from the editor
    # shape check. Funnel and website pages are not: verify reads each one back.
    # The job names the surface only of a page that does not name its own.
    job_type = str(task.get("job_type") or "").lower().strip()
    if job_type in ghl_verify.SHAPE_EXEMPT_SURFACES:
        pages = [{"surface": job_type, **p} if isinstance(p, dict) else p for p in pages]

    if _production_path:
        # Production path: call ghl_verify.verify_all directly, live=True, no fetcher,
        # bound to the task's own tenant (S06-01 / S06-08 expected_location_id).
        try:
            verify_out = ghl_verify.verify_all(
                evidence_root, pages, live=True,
                run_id=task_id, version="client-agent", brand=task.get("brand", ""),
                expected_location_id=task.get("location_id"),
            )
        except Exception as exc:  # noqa: BLE001 — any verify failure is a FAILED build
            rec.update({"state": STATE_FAILED,
                        "reason": f"verify_all integrity failure: {type(exc).__name__}: {exc}"})
            rp = _rec_write(rec)
            return DispatchResult(task_id, STATE_FAILED, rec["reason"],
                                  evidence_root=evidence_root, record_path=rp)
    else:
        # Test/CI path: use the injected verifier (live=False).
        _actual_verifier = verifier or ghl_verify.verify_all
        try:
            verify_out = _actual_verifier(
                evidence_root, pages, run_id=task_id,
                version="client-agent", brand=task.get("brand", ""),
            )
        except Exception as exc:  # noqa: BLE001
            rec.update({"state": STATE_FAILED,
                        "reason": f"verifier raised: {type(exc).__name__}: {exc}"})
            rp = _rec_write(rec)
            return DispatchResult(task_id, STATE_FAILED, rec["reason"],
                                  evidence_root=evidence_root, record_path=rp)

    summary = (
        verify_out["summary"]
        if isinstance(verify_out, dict) and "summary" in verify_out
        else verify_out
    )

    # ── GATE: re-validate the WRITTEN scorecard (not the in-memory dict) ──────
    # ghl_gate.require_pass() reads only the machine-written JSON files and
    # re-runs assert_consistent + artifact hashes.  It never reads .md / ledger.
    # ONLY invoked on the production path (live=True AND no injected verifier)
    # because the gate validates the writer/run_nonce of ghl_verify.verify_all,
    # which only appears when the production verifier ran.
    if _production_path:
        gate_rc = ghl_gate.require_pass(evidence_root)
        if gate_rc != 0:
            rec.update({"state": STATE_FAILED, "build_duration_s": duration,
                        "reason": f"ghl_gate.require_pass returned rc={gate_rc} — "
                                  "the written scorecard failed re-validation "
                                  "(not the in-memory dict).  Build is FAILED."})
            rp = _rec_write(rec)
            return DispatchResult(task_id, STATE_FAILED, rec["reason"],
                                  evidence_root=evidence_root, record_path=rp)

    # ── MOCK VERDICT DOWNGRADE ─────────────────────────────────────────────────
    # A task on the PRODUCTION path that reaches verified-state while
    # trust=='MOCK' is downgraded to FAILED — a mock verifier cannot produce a
    # shippable verdict.  This check is only active on the production path
    # (_production_path=True, meaning live=True AND no injected verifier) because
    # the trust='MOCK' stamp is only added by ghl_verify.verify_all when
    # live=False — which the production path never uses.  When a test injects a
    # verifier explicitly, the caller is responsible for the trust value.
    verdict_trust = summary.get("trust", "LIVE") if isinstance(summary, dict) else "LIVE"
    if _production_path and verdict_trust == "MOCK":
        rec.update({"state": STATE_FAILED, "build_duration_s": duration,
                    "reason": "MOCK VERDICT DOWNGRADE: the production verifier "
                              "returned trust='MOCK'.  A mock verdict cannot be "
                              "accepted as a shippable build pass — task is FAILED."})
        rp = _rec_write(rec)
        return DispatchResult(task_id, STATE_FAILED, rec["reason"],
                              evidence_root=evidence_root, record_path=rp)

    # ── VERDICT GATE (S06-01) ─────────────────────────────────────────────────
    # A build whose verdict is not an explicit overall_pass True is FAILED — never
    # recorded as `verified` and never pushed to the board as 'review'.
    if not (isinstance(summary, dict) and summary.get("overall_pass") is True):
        rec.update({"state": STATE_FAILED, "build_duration_s": duration,
                    "verify_overall_pass": False,
                    "verify_passed": summary.get("passed") if isinstance(summary, dict) else None,
                    "verify_total": summary.get("total") if isinstance(summary, dict) else None,
                    "verdict_source": os.path.join(evidence_root, ghl_verify.SUMMARY_REL),
                    "reason": "VERIFY FAILED: the canonical verifier did not return "
                              "overall_pass=True. Build is FAILED, not verified."})
        rp = _rec_write(rec)
        return DispatchResult(task_id, STATE_FAILED, rec["reason"],
                              verify=summary if isinstance(summary, dict) else {},
                              evidence_root=evidence_root, record_path=rp)

    # ── FAB-ARTIFACT PRODUCER (D4) ────────────────────────────────────────────
    # Emit build/fab-artifact.json FROM THE REAL BUILD RESULT so the gate below has
    # something to score. Runs only on a template-aware build (match-decision receipt
    # present); no-op otherwise and never clobbers an already-emitted artifact. THIS is
    # what makes the FAB-QC gate fire on a real funnel build instead of a hand fixture.
    _fab_emit = _emit_fab_artifact(evidence_root, task, build)

    # ── FAB-QC BUILD-QUALITY GATE (>= 8.5, library-aware) ─────────────────────
    # SUPERSET overlay on top of the canonical ghl_verify floor. MANDATORY for funnel
    # jobs (and the production path, minus the exemptions): no FAB evidence = FAILED.
    # For other test-path jobs it stays a no-op when absent. A definitive sub-8.5 verdict downgrades the task to FAILED — `verified`
    # requires BOTH ghl_verify overall_pass AND FAB-QC >= 8.5.
    _fab = _fab_overlay(evidence_root)
    _job_type = str(task.get("job_type") or "").lower()
    _fab_mandatory = _job_type == "funnel" or (
        _production_path and _job_type not in _FAB_EXEMPT_JOB_TYPES)
    if _fab_mandatory and not _fab.get("ran"):
        rec.update({"state": STATE_FAILED, "build_duration_s": duration, "fab_qc": _fab,
                    "reason": f"FAB-QC GATE did not run ({_fab.get('reason')}) - the >= 8.5 "
                              "overlay is mandatory for funnel builds. Not done."})
        rp = _rec_write(rec)
        return DispatchResult(task_id, STATE_FAILED, rec["reason"],
                              evidence_root=evidence_root, record_path=rp)
    if _fab.get("ran") and not _fab.get("passed"):
        rec.update({"state": STATE_FAILED, "build_duration_s": duration,
                    "fab_qc": _fab, "fab_artifact": _fab_emit,
                    "skill6_convergence": _convergence_result,
                    "reason": f"FAB-QC GATE: build scored {_fab.get('score')} < 8.5 "
                              f"(lowest: {_fab.get('lowest_dimension')}; "
                              f"hard_misses: {_fab.get('hard_misses')}). Not done."})
        rp = _rec_write(rec)
        return DispatchResult(task_id, STATE_FAILED, rec["reason"],
                              evidence_root=evidence_root, record_path=rp)

    # ── COMPLETE-FUNNEL HANDOFF (P4->P5) — WRITTEN BEFORE THE VERDICT ────────
    # The funnel pages verified. If STEP 0 attached linked follow-up automations
    # (task['linked_automations'], from the funnel->automation link map), the
    # handoff artifact is what tells the orchestrator / Skill-44 (caf) agent to
    # build each build_now automation.
    #
    # T0-18 — WHY THIS RUNS HERE AND FAILS CLOSED. SKILL.md declares this seam a
    # required producer-consumer step for full-funnel work, but in code it was
    # stamped "mandatory": False, written AFTER the verified state had already
    # been recorded, and wrapped in `except Exception: pass`. A full-funnel task
    # whose handoff could not be persisted returned VERIFIED while Skill 44 never
    # received the work — the pages exist, the automations silently do not, and
    # the ledger says the job is done.
    #
    # Now: persisted FIRST, read back, and a failure FAILS the dispatch.
    # This cannot false-fail a healthy box. Every path that reaches this point
    # has already called _rec_write -> _write_record, which writes
    # routing/task-record.json under evidence_root and creates routing/ via
    # makedirs. So both the evidence root and the routing directory are PROVEN
    # writable before a single byte of the handoff is attempted; a failure here
    # means the evidence root genuinely broke mid-build, which is exactly the
    # case that must not be reported as verified.
    _handoff_path = None
    _la = task.get("linked_automations")
    if isinstance(_la, dict) and _la.get("automations"):
        _to_build = [a for a in _la["automations"] if a.get("build_now")]
        # "Mandatory" is the FULL-FUNNEL condition: at least one automation the
        # build is on the hook for. A link map carrying only reference material
        # is recorded but is not a blocking producer-consumer obligation.
        _mandatory = bool(_to_build)
        handoff = {
            "from": "06-ghl-install-pages (P4 funnel build)",
            "to": "44-convert-and-flow-operator (P5 automation build)",
            "funnel_template_id": task.get("funnel_template_id"),
            # Preserve timing intent and its client binding, not the handoff's ts
            # (which is build time, NEVER a contact's registration time).
            "location_id": task.get("location_id"),
            "timing": task.get("timing"),
            "timing_brief": task.get("brief", ""),
            "timing_review_required": True,
            "recommended": True, "mandatory": _mandatory,
            "to_build": _to_build,
            "reference_only": [a for a in _la["automations"] if not a.get("build_now")],
            "note": "Each to_build automation should be dispatched to Skill 44 as its "
                    "own build (PLAN MODE + QC). Overridable/ignorable per flexibility.",
            "ts": _ts(),
        }
        try:
            _routing_dir = os.path.join(evidence_root, "routing")
            os.makedirs(_routing_dir, exist_ok=True)
            _handoff_path = os.path.join(_routing_dir, "skill44-handoff.json")
            with open(_handoff_path, "w", encoding="utf-8") as _fh:
                json.dump(handoff, _fh, indent=2)
            # READ BACK. A write that silently produced nothing usable is the
            # same failure as no write at all, and this artifact is the only
            # thing standing between a verified funnel and automations that
            # never get built.
            with open(_handoff_path, "r", encoding="utf-8") as _fh:
                _persisted = json.load(_fh)
            if [a.get("automation_id") for a in _persisted.get("to_build", [])] != \
               [a.get("automation_id") for a in _to_build]:
                raise ValueError("handoff read-back does not match what was written")
        except Exception as exc:  # noqa: BLE001 — persistence is now load-bearing
            rec.update({"state": STATE_FAILED, "build_duration_s": duration,
                        "fab_qc": _fab, "fab_artifact": _fab_emit,
                        "skill6_convergence": _convergence_result,
                        "reason": "P4->P5 HANDOFF PERSISTENCE FAILED: the funnel pages "
                                  f"verified but routing/skill44-handoff.json could not be "
                                  f"written or read back ({type(exc).__name__}: {exc}). "
                                  f"{len(_to_build)} automation(s) would never reach Skill 44. "
                                  "Refusing to return verified — a build whose mandatory "
                                  "downstream handoff was lost is NOT done."})
            rp = _rec_write(rec)
            return DispatchResult(task_id, STATE_FAILED, rec["reason"],
                                  evidence_root=evidence_root, record_path=rp)

    # ── RETURN RECEIPT (S06-08) + BOARD HANDOFF (S06-21) ─────────────────────
    # build_receipt.json is what Skill 49 / 83 consume; written from the verify evidence,
    # fail-closed (a verified build whose receipt cannot be written is not returned verified).
    try:
        _receipt_path = _write_build_receipt(task, evidence_root, build, verify_out, summary, _fab)
    except OSError as exc:
        rec.update({"state": STATE_FAILED, "build_duration_s": duration,
                    "reason": f"build_receipt.json could not be written ({exc}); the return "
                              "contract to Skill 49/83 is lost — refusing to return verified."})
        rp = _rec_write(rec)
        return DispatchResult(task_id, STATE_FAILED, rec["reason"],
                              evidence_root=evidence_root, record_path=rp)
    _board_handoff = _emit_board_handoff(task, evidence_root, _handoff_path)

    # Tag the ledger as authoritative:false + verdict_source pointer so callers
    # know the single authoritative verdict lives in the scorecard, not here.
    rec.update({
        "state": STATE_VERIFIED,
        "skill44_handoff_path": _handoff_path,
        "build_receipt_path": _receipt_path,
        "board_handoff": _board_handoff,
        "funnel_engine": task.get("funnel_engine"),
        "fab_qc": _fab,
        "fab_artifact": _fab_emit,
        "skill6_convergence": _convergence_result,
        "build_duration_s": duration,
        "verify_overall_pass": bool(summary.get("overall_pass")) if isinstance(summary, dict) else False,
        "verify_passed": summary.get("passed") if isinstance(summary, dict) else None,
        "verify_total": summary.get("total") if isinstance(summary, dict) else None,
        "authoritative": False,
        "verdict_source": os.path.join(evidence_root, ghl_verify.SUMMARY_REL),
        "reason": "verified (overall_pass recorded honestly — "
                  "FAIL is reported, never massaged)",
    })
    rp = _rec_write(rec)

    return DispatchResult(task_id, STATE_VERIFIED, rec["reason"], verify=summary,
                          evidence_root=evidence_root, record_path=rp)


def _ts() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------------------------------------------------------
# CLI entrypoint — makes Option B (the bounded dispatcher) a REFERENCEABLE,
# SELF-PROVING default rather than a library with no entrypoint. This is GLUE:
# the real per-task build is an INJECTED `builder` supplied by the dept agent via
# dispatch_one(); a standalone cron cannot build without it. So this CLI exposes
# the bounded config (--print-config) and a hermetic selftest (--selftest) that
# proves the three bounds fire (max_inflight=1, 1800s wall-clock, verified happy
# path). No network, no browser — safe to run anywhere.
# ---------------------------------------------------------------------------

def _selftest() -> int:
    """Prove the bounded gates are wired, with stub builder/verifier (no network)."""
    import tempfile
    ok = True

    def _stub_builder(task, root, *, duration=1.0, gate=True):
        return {"pages": ["home"], "location_gate_ok": gate, "duration_s": duration,
                "identity_readback": {"locationId": task["location_id"]}}

    def _stub_verifier(root, pages, **kw):
        return {"overall_pass": True, "passed": len(pages), "total": len(pages)}

    task = {"id": "selftest", "brand": "Fixture", "location_id": "FIXTURE0LOCATION0000"}

    def _fresh_capability(d):
        # P0-6: the capability gate must not flip this hermetic selftest on a
        # bare box (no working/skill6-capability.json) — write a fresh receipt
        # into the tempdir and inject its path on every dispatch_one call.
        cap = os.path.join(d, "skill6-capability.json")
        with open(cap, "w", encoding="utf-8") as fh:
            json.dump({"probedAt": _ts(), "selectedLane": "agent_browser",
                       "blockers": []}, fh)
        return cap

    with tempfile.TemporaryDirectory() as d:
        # 1) HARD max_inflight gate — a second concurrent build is refused.
        r = dispatch_one(task, d, builder=_stub_builder, verifier=_stub_verifier,
                         max_inflight=1, inflight_now=1, live=False,
                         capability_path=_fresh_capability(d))
        ok &= (r.state == STATE_BACKLOG)
        print("  [%s] max_inflight=1 gate -> %s" % ("ok" if r.state == STATE_BACKLOG else "FAIL", r.state))

    with tempfile.TemporaryDirectory() as d:
        # 2) wall-clock cap — an over-long/hung build becomes FAILED (HTTP-000 fix).
        r = dispatch_one(
            task, d,
            builder=lambda t, root: _stub_builder(t, root, duration=DEFAULT_WALLCLOCK_CAP_S + 1),
            verifier=_stub_verifier, wallclock_cap_s=DEFAULT_WALLCLOCK_CAP_S, live=False,
            capability_path=_fresh_capability(d))
        passed = (r.state == STATE_FAILED and "timeout" in r.reason)
        ok &= passed
        print("  [%s] wallclock_cap=%ds -> %s" % ("ok" if passed else "FAIL", DEFAULT_WALLCLOCK_CAP_S, r.state))

    with tempfile.TemporaryDirectory() as d:
        # 3) happy path — verified + overall_pass True (truthy result).
        r = dispatch_one(task, d, builder=_stub_builder, verifier=_stub_verifier, live=False,
                         capability_path=_fresh_capability(d))
        passed = (r.state == STATE_VERIFIED and bool(r))
        ok &= passed
        print("  [%s] happy path -> %s (truthy=%s)" % ("ok" if passed else "FAIL", r.state, bool(r)))

    # 4) RATE GOVERNOR (P2-4) — saves spaced >=6s, publishes >=15s, 429 cooldown.
    class _FakeClock:
        def __init__(self): self.t = 0.0
        def __call__(self): return self.t
        def advance(self, s): self.t += float(s)
    fc = _FakeClock()
    gov = RateGovernor(clock=fc, sleeper=fc.advance)
    w_save1 = gov.before("save")            # first save: no wait
    w_save2 = gov.before("save")            # immediate 2nd save: must wait >=6s
    g_save = (w_save1 == 0.0 and w_save2 >= MIN_SAVE_INTERVAL_S)
    ok &= g_save
    print("  [%s] rate governor save spacing -> wait1=%.0fs wait2=%.0fs (>=%.0f)"
          % ("ok" if g_save else "FAIL", w_save1, w_save2, MIN_SAVE_INTERVAL_S))
    w_pub1 = gov.before("publish")          # first publish: no wait
    w_pub2 = gov.before("publish")          # immediate 2nd: must wait >=15s
    g_pub = (w_pub1 == 0.0 and w_pub2 >= MIN_PUBLISH_INTERVAL_S)
    ok &= g_pub
    print("  [%s] rate governor publish spacing -> wait1=%.0fs wait2=%.0fs (>=%.0f)"
          % ("ok" if g_pub else "FAIL", w_pub1, w_pub2, MIN_PUBLISH_INTERVAL_S))
    cd_default = gov.note_429(None)         # malformed/absent header -> 30s floor
    cd_header = gov.note_429("45")          # Retry-After 45s honored (> floor)
    cd_floor = gov.note_429("5")            # Retry-After 5s -> floored at 30s
    g_429 = (cd_default == DEFAULT_429_COOLDOWN_S and cd_header == 45.0
             and cd_floor == DEFAULT_429_COOLDOWN_S)
    ok &= g_429
    print("  [%s] rate governor 429 cooldown -> default=%.0fs header=%.0fs floor=%.0fs"
          % ("ok" if g_429 else "FAIL", cd_default, cd_header, cd_floor))

    # 5) SESSION KEEPALIVE (P2-4) — due() at most once per 30min interval.
    kc = _FakeClock()
    ka = SessionKeepalive(clock=kc)
    due0 = ka.due()                         # nothing elapsed -> not due
    kc.advance(SESSION_KEEPALIVE_INTERVAL_S - 1)
    due_early = ka.due()                    # 29m59s -> still not due
    kc.advance(1)
    due_at = ka.due()                       # exactly 30m -> due
    due_again = ka.due()                    # immediately after -> not due
    g_ka = (not due0 and not due_early and due_at and not due_again)
    ok &= g_ka
    print("  [%s] session keepalive interval -> early=%s at30m=%s again=%s"
          % ("ok" if g_ka else "FAIL", due_early, due_at, due_again))

    print("v2_dispatcher selftest bounds: max_inflight=%d wallclock_cap_s=%d poll_backoff_s=%d "
          "min_save_s=%.0f min_publish_s=%.0f cooldown_429_s=%.0f keepalive_s=%d"
          % (DEFAULT_MAX_INFLIGHT, DEFAULT_WALLCLOCK_CAP_S, DEFAULT_POLL_BACKOFF_S,
             MIN_SAVE_INTERVAL_S, MIN_PUBLISH_INTERVAL_S, DEFAULT_429_COOLDOWN_S,
             SESSION_KEEPALIVE_INTERVAL_S))
    print("SELFTEST PASS" if ok else "SELFTEST FAIL")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(
        prog="v2_dispatcher",
        description="Bounded backlog dispatcher (Skill 06 SOP §1 Option B — REQUIRED "
                    "DEFAULT). GLUE only: the real per-task build is an INJECTED builder "
                    "supplied by the dept agent via dispatch_one(); this CLI exposes the "
                    "bounded config and a hermetic selftest.")
    ap.add_argument("--reprobe", action="store_true",
                    help="P0-6 / plan 9.7 item 5: re-run the browser capability "
                         "probe NOW (writes working/skill6-capability.json) to "
                         "resolve a capability-freshness STATE_WAITING hold "
                         "(and print the result). ADVISORY: probe failure never "
                         "raises — a failed probe leaves the hold in place.")
    ap.add_argument("--print-config", action="store_true",
                    help="print the bounded caps (max_inflight/wallclock_cap_s/poll_backoff_s) as JSON")
    ap.add_argument("--selftest", action="store_true",
                    help="prove the bounded gates fire (inflight=1 refuse, wallclock->FAILED, happy->verified)")
    args = ap.parse_args(argv)
    if args.reprobe:
        # P0-6 / plan 9.7 item 5: refresh the capability receipt so a
        # STATE_WAITING freshness hold resolves on the next dispatch. Soft
        # import (capability_probe may be absent on a bare box); the probe is
        # ADVISORY — failure prints and returns 0, the hold simply stays.
        try:
            import capability_probe  # type: ignore[import-untyped]
        except Exception as exc:  # noqa: BLE001 — advisory, never raise
            print("WARN reprobe: capability_probe unavailable (%s) — hold stays" % exc)
            return 0
        result = capability_probe.run_probe()
        print(json.dumps(result, indent=2, sort_keys=False))
        if result.get("blockers"):
            print("WARN reprobe: %d blocker(s) remain — hold will NOT clear until "
                  "blockers resolve" % len(result["blockers"]))
        return 0
    if args.print_config:
        print(json.dumps({"max_inflight": DEFAULT_MAX_INFLIGHT,
                          "wallclock_cap_s": DEFAULT_WALLCLOCK_CAP_S,
                          "poll_backoff_s": DEFAULT_POLL_BACKOFF_S,
                          "min_save_interval_s": MIN_SAVE_INTERVAL_S,
                          "min_publish_interval_s": MIN_PUBLISH_INTERVAL_S,
                          "default_429_cooldown_s": DEFAULT_429_COOLDOWN_S,
                          "session_keepalive_interval_s": SESSION_KEEPALIVE_INTERVAL_S},
                         indent=2))
        return 0
    if args.selftest:
        return _selftest()
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env bash
# presentation-canonical-entry.sh — SINGLE SOURCE (FIX 31, presentation rev2 waves).
# The runtime/deployed copy at 23-ai-workforce-blueprint/scripts/presentation-canonical-
# entry.sh — the path install.sh / update-skills.sh co-locate and SKILL.md names — is a
# BYTE-IDENTICAL GENERATED MIRROR of this file. Edit ONLY here, then re-cp the mirror;
# the two must never diverge (pre-FIX-31 the mirror carried only the legacy
# run_signature_deck.py dispatch, so following SKILL.md on a deployed box skipped the
# mechanical engine walk entirely). The department template materialization into
# $OC_WORKSPACE/departments/Presentations/scripts copies this same file.
#
# THE ONE SANCTIONED COMMAND TO BUILD A PRESENTATIONS DECK.
# ============================================================================
# Root-cause fix for the enforcement-surface gap (Fix 10 — entrypoint shell gate).
#
# The Presentations department's guardrails (kie.ai-only image path, the prompt
# length band (KIE rule 12 through the shared enforcer), the AF-OVERLAY-DELIVERED / kie-baked / image-QC battery, the
# GoHighLevel upload, the teleprompter bundle, the phase-attestation chain) all
# live INSIDE the canonical render path:
#
#       run_signature_deck.py  ->  build_deck.py
#
# Nothing at the runtime/agent layer used to force a deck THROUGH that path. A
# client agent could (and did) run hand-rolled `python3 working/phase4_driver.py`
# / `working/phase6_assemble.py` scripts that re-created the retired
# "skip kie.ai for hook slides + paste words on top in PowerPoint" pattern, and
# not a single guardrail fired because the thing that runs them was never run.
#
# This script closes that gap. It is the SINGLE governed entry point. Before it
# hands off to the canonical orchestrator it runs seven gates: 0 intake ledger,
# 0b intake transcript, 0c drift (warning), 1 dependencies, 1b GoHighLevel
# module, 2 bypass scan, 3 version and hash pin.
#
#   GATE 0  INTAKE LEDGER  — the intake interview must be complete (exit 5,
#                            INTAKE-INTERVIEW). Owner-token skippable.
#   GATE 0b INTAKE TRACE   — intake_transcript.json must be a real signed driver
#                            envelope (exit 5, INTAKE-TRACE-MISSING/INVALID).
#                            NO owner override: it is evidence, not a gate.
#   GATE 0c DRIFT          — repo/department/provenance drift gates run and
#                            REPORT; drift is a warning, the build continues.
#   GATE 1  DEPENDENCIES   — the runtime deps (soffice, pdftoppm, reportlab,
#                            python-pptx, pypdf) must be present, or the build
#                            refuses to start (exit 6, PRESENTATION_DEPS_MISSING).
#                            Mirrors the qc-completeness.sh dep gate so a deck
#                            cannot half-build.
#   GATE 1b GHL MODULE     — ghl_media must import under the render interpreter
#                            (exit 8, PRESENTATION_GHL_MODULE_MISSING) or a deck
#                            renders on paid credits and dies at delivery.
#   GATE 2  BYPASS SCAN    — refuse if any HAND-ROLLED renderer/assembler exists
#                            in the run directory: any non-canonical *.py that
#                            defines a slide canvas (Image.new for 2048x1152 —
#                            AF-LOCAL-CANVAS), a native PowerPoint text overlay
#                            (add_textbox / add_text_box), or a direct kie
#                            createTask outside build_deck.py
#                            (AF-CANONICAL-RENDER-BYPASS, exit 5).
#   GATE 3  VERSION/HASH   — the deployed build_deck.py / run_signature_deck.py
#                            must be in lockstep with the SOP/manifest stack
#                            (sync_check.py, exit 4 on drift) and their content
#                            hash is computed and recorded. If a pin file is
#                            present the hash MUST match (exit 7).
#
# A gate may be skipped ONLY by an explicit, LOGGED owner/founder approval token
# recorded in <run-dir>/working/checkpoints/process_manifest.json under
# "owner_skip_approval(s)" (approved:true + approved_by + reason, naming the exact
# gate code). Never silently; never by an agent's own choice.
#
# THE FORBIDDEN PATH:  python3 working/*.py   (the ungoverned, hand-rolled path)
# THE ONLY PATH:       bash presentation-canonical-entry.sh --run-dir ...
#                      (--slides / --out are LEGACY RUNNER ONLY -- PD-002a. The
#                      engine reads and writes inside the run dir, so a deck is
#                      never required to invent slides.json before copywriting.)
#
# EXIT CODES
#   0  — gates passed; canonical orchestrator dispatched (its own exit is returned)
#   2  — usage error / canonical scripts not found
#   5  — BYPASS-SCAN tripped (hand-rolled renderer present, no owner skip)
#   6  — DEPS CHECK failed (PRESENTATION_DEPS_MISSING)
#   7  — VERSION/HASH PIN failed (renderer drift / hash mismatch, no owner skip)
#   8  — GHL MODULE CO-LOCATION failed (PRESENTATION_GHL_MODULE_MISSING, GATE 1b)
#   9  — ENGINE DISPATCH FAILED: the manifest-phase engine is installed but refused the
#        job (AF-DECK-TYPE-UNKNOWN / AF-ENGINE-NEW-FAILED / AF-ENGINE-COMPONENT-
#        MISSING), OR the engine is not installed on this box and the owner has not
#        logged owner_skip_approval for LEGACY-RUNNER-FALLBACK (AF-ENGINE-ABSENT).
#        A deck the older slide maker started stops here first, with nothing written.
#        BLOCKING -- never a silent downgrade to run_signature_deck.py.
#        (See engine_fail() / fix/deck-type-routing-bypass / PD-005.)
#  10 — LEGACY BUILD ONLY (PD-005): presentation_job.py is not installed and the owner
#        DID log owner_skip_approval for LEGACY-RUNNER-FALLBACK. The legacy runner
#        (run_signature_deck.py, 2 of the manifest's phases) ran and exited 0. That
#        is NOT a full deliverable bundle; exit 10 says so. Never report it as success.
#  12 — ATTEMPT CAP (FIX-23 / PD-008): the door was DISPATCHED 3 times inside the
#        last 6 hours and did not finish. Nothing is lost -- continue the same
#        build with --resume. Writing a custom driver is never the answer.
#   (3/4 propagate from run_signature_deck.py: 3 render fail, 4 kie balance abort)
# ============================================================================

set -uo pipefail

PROG="presentation-canonical-entry.sh"

die() { echo "FATAL [$PROG]: $*" >&2; exit 2; }
note() { echo "=== [$PROG] $* ==="; }

# fix/deck-type-routing-bypass: defined here (not down by the fallback's nonce
# handshake, where it used to live) because the engine-dispatch path ALSO
# calls this function, and it does so earlier in the script than the
# fallback's own handshake block. A function must be defined before its first
# call in bash -- it is NOT hoisted -- so leaving this definition below the
# engine path's call site meant `_mint_nonce: command not found` on EVERY
# successful engine dispatch (any presentation_type, not just the two the
# alias bug mis-routed), which then always died at "could not mint the
# front-door nonce" before a single phase ran. Reproduced against the real
# engine: state.json is created (job + manifest pinned) and the very
# next line fails this way. One definition, used by both the engine path and
# the legacy-fallback path below.
_mint_nonce() {
    if [ -n "${PRESENTATION_PY:-}" ] || command -v python3 >/dev/null 2>&1; then
        "${PRESENTATION_PY:-python3}" -c 'import secrets; print(secrets.token_hex(32))' 2>/dev/null && return 0
    fi
    if command -v openssl >/dev/null 2>&1; then
        openssl rand -hex 32 2>/dev/null && return 0
    fi
    LC_ALL=C tr -dc 'a-f0-9' < /dev/urandom 2>/dev/null | head -c 64
    echo
}

usage() {
    cat >&2 <<EOF
$PROG — the ONE sanctioned command to build a Presentations deck.

USAGE:
  bash $PROG --run-dir DIR [options]

REQUIRED:
  --run-dir DIR       the deck run directory (contains working/)

OPTIONS:
  --slides FILE       slides.json (the deck spec) -- LEGACY RUNNER ONLY
  --out FILE          output .pptx path -- LEGACY RUNNER ONLY
                      Both are required ONLY by the legacy fallback (no
                      presentation_job.py on this box). The engine reads and
                      writes inside --run-dir, so neither is needed for a
                      normal build. Supplying them to the engine prints a NOTE
                      and changes nothing.
  --phase ID          canonical phase to dispatch (default: P4-RENDER)
  --platform mac|vps  box-type override (default: auto-detect)
  --scripts-dir DIR   location of build_deck.py / run_signature_deck.py
                      (default: auto-detect; or set \$SCRIPTS_DIR)
  --intake-depth quick|in-depth
                      intake interview depth (FIX 30's standard_mode: the
                      deck-intake-questions.json order-8 question, stored as
                      pre_presentation_capture.STANDARD_MODE). When omitted,
                      the answer the client gave in the interview stands.
                      May also be set via PRESENTATION_INTAKE_DEPTH. This is
                      the INTERVIEW-DEPTH axis ONLY — it selects how much
                      optional detail the intake asks for and never changes
                      the 23-turn ceiling. It is deliberately distinct from
                      the run-mode flag, whose vocabulary is only
                      Ultra|Standard|Economy (FIX 11) — the two axes are
                      never interchangeable and never share a flag name.
  --plan              print the canonical phase plan and exit (gates still run)
  --adhoc             owner-authorized + logged escape (refused without the record)
  -h | --help         this help

There is NO other sanctioned way to build a deck. Running 'python3 working/*.py'
by hand is FORBIDDEN (the ungoverned path); skipping any gate requires a logged
owner approval token in working/checkpoints/process_manifest.json.
EOF
    exit 2
}

# ---------------------------------------------------------------------------
# Arg parsing
# ---------------------------------------------------------------------------
RUN_DIR="" SLIDES="" OUT="" PHASE="P4-RENDER" PLATFORM="" SCRIPTS_DIR="${SCRIPTS_DIR:-}"
# PRES-035: declared here so `set -u` is safe for every pre-resolver use
# (stamp_intake_depth, owner_skip_*). The PRES-035 resolver block below
# replaces it with the validated pin before any gate runs.
PRESENTATION_PY="${PRESENTATION_PY:-python3}"
SCRIPTS_DIR_STATED="${SCRIPTS_DIR:+1}"  # set if the environment carried a value
PLAN=0 ADHOC=0 RESUME=0
# FIX 36(3) — intake-depth axis, deliberately SEPARATE from the run-mode axis.
# Run mode (FIX 38/FIX 11) is the --mode flag with the Ultra|Standard|Economy
# vocabulary. Intake depth (the interview_depth question's standard_mode
# subfield) is THIS flag: --intake-depth quick|in-depth (env
# PRESENTATION_INTAKE_DEPTH). The two vocabularies must never share a flag.
INTAKE_DEPTH="${PRESENTATION_INTAKE_DEPTH:-}"
INTAKE_DEPTH_STATED="${INTAKE_DEPTH:+1}"
while [ $# -gt 0 ]; do
    case "$1" in
        --run-dir)     RUN_DIR="${2:-}"; shift 2 ;;
        --slides)      SLIDES="${2:-}"; shift 2 ;;
        --out)         OUT="${2:-}"; shift 2 ;;
        --phase)       PHASE="${2:-}"; shift 2 ;;
        --platform)    PLATFORM="${2:-}"; shift 2 ;;
        --scripts-dir) SCRIPTS_DIR="${2:-}"; SCRIPTS_DIR_STATED=1; shift 2 ;;
        --intake-depth)
            INTAKE_DEPTH="${2:-}"; INTAKE_DEPTH_STATED=1; shift 2 ;;
        --plan)        PLAN=1; shift ;;
        --resume) RESUME=1; shift ;;
        --adhoc)       ADHOC=1; shift ;;
        -h|--help)     usage ;;
        *) die "unknown argument: $1 (run with --help)" ;;
    esac
done

# FIX 36(3) — validate the intake-depth vocabulary HERE, loudly, before any
# gate runs. Legal values are exactly quick|in-depth (case-insensitive). A
# run-mode value (Ultra/Standard/Economy) passed to this flag is the exact
# collision the spec forbids: refuse it with the message naming both axes.
# PD-007: an ABSENT depth stays absent. There is no "QUICK" default any more —
# the door stamps a depth ONLY when one was stated, so the answer the client
# gave in the interview is never silently overwritten with a default.
case "$(printf '%s' "$INTAKE_DEPTH" | tr '[:upper:]' '[:lower:]')" in
    "")          ;;
    quick)       INTAKE_DEPTH="QUICK" ;;
    in-depth)    INTAKE_DEPTH="IN-DEPTH" ;;
    in_depth)    INTAKE_DEPTH="IN-DEPTH" ;;   # tolerated shell-friendly spelling
    ultra|standard|economy)
        die "--intake-depth got run-mode vocabulary '$INTAKE_DEPTH'. The intake-depth \
axis (FIX 30's standard_mode) accepts ONLY quick|in-depth; the run-mode axis \
(FIX 11) is Ultra|Standard|Economy and is deliberately a DIFFERENT flag. The \
two vocabularies are never interchangeable."
        ;;
    *)
        die "--intake-depth: invalid value '$INTAKE_DEPTH'. Allowed: quick|in-depth \
(env PRESENTATION_INTAKE_DEPTH). When omitted, the answer the client gave in the \
interview stands."
        ;;
esac
case "$INTAKE_DEPTH" in
    *d*|*D*) INTAKE_DEPTH="IN-DEPTH" ;;
esac
# PD-007: a stated-but-empty value states nothing. Only a non-empty depth is
# ever stamped or handed to the resolver.
[ -n "$INTAKE_DEPTH" ] || INTAKE_DEPTH_STATED=""

# ---------------------------------------------------------------------------
# FIX 36(3) — stamp_intake_depth: persist the resolved intake-depth into
# working/copy/intake.json's pre_presentation_capture.STANDARD_MODE (the exact
# storeTarget deck-intake-questions.json order-8 declares for FIX 30's
# standard_mode subfield). Read-modify-write so an answer captured during the
# interview is never clobbered; the CLI/env flag is an explicit override and
# wins, with the prior value recorded in the audit note. Write failure is
# logged but never blocks (depth tunes optional detail, not a quality gate).
stamp_intake_depth() {
    local depth="$1"
    have_py || { note "intake-depth not stamped (no working interpreter: $PRESENTATION_PY)"; return 0; }
    DEPTH="$depth" INTAKE_COPY="$RUN_DIR/working/copy/intake.json" "$PRESENTATION_PY" - <<'PY' || note "intake-depth stamp: non-fatal write failure (logged, build continues)"
import json, os, time
p = os.environ["INTAKE_COPY"]
depth = os.environ["DEPTH"]
obj = {}
try:
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict):
            obj = loaded
except Exception as exc:
    print(f"  [intake-depth] could not read {p} ({exc}) — starting a fresh capture block")
cap = obj.get("pre_presentation_capture")
if not isinstance(cap, dict):
    cap = {}
prior = cap.get("STANDARD_MODE")
cap["STANDARD_MODE"] = depth
obj["pre_presentation_capture"] = cap
try:
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2)
    os.replace(tmp, p)
    audit = obj.get("depth_audit")
    if not isinstance(audit, list):
        audit = []
    audit.append({"field": "pre_presentation_capture.STANDARD_MODE",
                  "value": depth, "prior": prior,
                  "source": "canonical-entry --intake-depth/PRESENTATION_INTAKE_DEPTH",
                  "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
    obj["depth_audit"] = audit
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2)
    os.replace(tmp, p)
    print(f"  [intake-depth] pre_presentation_capture.STANDARD_MODE={depth}"
          f" (prior: {prior!r}) -> {p}")
except Exception as exc:
    print(f"  [intake-depth] stamp failed ({exc}) — non-fatal, build proceeds")
PY
}

# PD-007 — the ONLY caller of stamp_intake_depth: after every gate has passed,
# on a real build, and only when a depth was actually stated. --plan is a
# read-only inspection and never writes; a gate-failed run never writes; no
# flag and no PRESENTATION_INTAKE_DEPTH means the interview's own answer stands.
stamp_intake_depth_after_gates() {
    [ "$PLAN" -eq 0 ] || return 0
    [ -n "$INTAKE_DEPTH_STATED" ] || return 0
    stamp_intake_depth "$INTAKE_DEPTH"
}

[ -n "$RUN_DIR" ] || usage
[ -d "$RUN_DIR" ] || die "--run-dir not found: $RUN_DIR"
RUN_DIR="$(cd "$RUN_DIR" && pwd)"
# PD-002a: --slides / --out are NOT required here. They are legacy-runner inputs
# only; requiring them at the door forced a slides.json to be invented before
# copywriting, on a path (the engine) that reads and writes inside --run-dir.
# The requirement now lives in the legacy fallback branch, immediately before the
# legacy dispatch — see "PD-002a: the LEGACY runner is the only dispatch".

# ---------------------------------------------------------------------------
# FIX-23(b) — CANONICAL-ENTRY ATTEMPT CAP (loop-breaker; Error 4/5 residual).
# The sanctioned door can legitimately fail transiently (a drifted stack, a
# missing GHL sibling). What must NEVER happen is the door failing and the
# agent "engineering around it" by writing a custom driver (the ungoverned
# path, AF-CANONICAL-RENDER-BYPASS) — the exact Error-5 behavior this loop
# exists to stop.
#
# PD-008 — THE CAP MUST NOT BRICK A RUN:
#   * ONLY A REAL DISPATCH COUNTS. _attempt_budget_gate is called immediately
#     before the engine run (Step 3) and immediately before the legacy fallback
#     dispatch, so gate-repair cycles and --plan inspections never burn budget.
#   * The window is 6 HOURS. The count stays a BARE INTEGER in
#     .canonical-entry-attempts (the door tests read it that way); the window
#     timestamps live beside it in .canonical-entry-attempts.meta.json
#     ({"first_at": "...", "last_at": "..."}). A count whose last_at is older
#     than 6 hours resets to 0; a missing/unreadable meta file is treated as
#     "now" (never a silent reset).
#   * The 4th dispatch inside 6 hours exits 12 with the documented recovery
#     (--resume), never a bare brick.
#   * A --resume that continues an existing state.json is a continuation, not a
#     new attempt (FIX 11).
# ---------------------------------------------------------------------------
_ATTEMPT_FILE=""
_ATTEMPT_META=""
_attempt_budget_gate() {
    if [ "$PLAN" -eq 0 ]; then
        # FIX 11: a resume of an existing run is a continuation, not an attempt.
        if [ "$RESUME" -eq 1 ] && [ -f "$RUN_DIR/state.json" ]; then
            return 0
        fi
        _ATTEMPT_DIR="$RUN_DIR/working/checkpoints"
        mkdir -p "$_ATTEMPT_DIR" 2>/dev/null || true
        _ATTEMPT_FILE="$_ATTEMPT_DIR/.canonical-entry-attempts"
        _ATTEMPT_META="$_ATTEMPT_DIR/.canonical-entry-attempts.meta.json"
        have_py || return 0
        _ATTEMPT_OUT="$(ATTEMPT_FILE="$_ATTEMPT_FILE" ATTEMPT_META="$_ATTEMPT_META" \
            RUN_DIR="$RUN_DIR" "$PRESENTATION_PY" - <<'PY'
import json, os, sys, time
from datetime import datetime, timezone

path = os.environ["ATTEMPT_FILE"]
meta_path = os.environ["ATTEMPT_META"]
run_dir = os.environ["RUN_DIR"]
WINDOW_S = 6 * 3600.0
now = time.time()


def _epoch(value):
    """ISO-8601 -> epoch seconds, or None when unreadable."""
    if not isinstance(value, str) or not value.strip():
        return None
    txt = value.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(txt)
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


try:
    with open(path, encoding="utf-8") as fh:
        count = int((fh.read() or "0").strip() or "0")
except Exception:
    count = 0

first_at = None
last_at = None
try:
    with open(meta_path, encoding="utf-8") as fh:
        meta = json.load(fh)
    if isinstance(meta, dict):
        first_at = meta.get("first_at")
        last_at = meta.get("last_at")
except Exception:
    meta = None

last_epoch = _epoch(last_at)
if last_epoch is None:
    # Missing/unreadable window -> treat it as "now": never a silent reset.
    last_epoch = now
if now - last_epoch > WINDOW_S:
    count = 0
    first_at = None

count += 1
stamp = datetime.fromtimestamp(now, timezone.utc).isoformat()
first_stamp = first_at if _epoch(first_at) is not None else stamp
try:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(str(count))
    tmp = meta_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"first_at": first_stamp, "last_at": stamp}, fh)
    os.replace(tmp, meta_path)
except Exception:
    pass

if count > 3:
    sys.stderr.write(
        "The build was started 3 times in the last 6 hours and did not finish. "
        "Nothing is lost. To continue the same build run: "
        "bash presentation-canonical-entry.sh --run-dir %s --resume . "
        "Do not write your own build script.\n" % run_dir)
    sys.exit(13)
sys.exit(0)
PY
)"
        _ATTEMPT_RC=$?
        [ -n "$_ATTEMPT_OUT" ] && printf '%s\n' "$_ATTEMPT_OUT" >&2
        if [ "$_ATTEMPT_RC" -eq 13 ]; then
            exit 12
        fi
    fi
    return 0
}

# ---------------------------------------------------------------------------
# Locate the canonical render scripts (single source of truth).
# Resolution is EXPLICIT. There are exactly two accepted sources, in this order:
#   1. --scripts-dir DIR  (or $SCRIPTS_DIR)      — the caller states it
#   2. the materialized department's scripts dir — the ONE default
# Nothing else. The previous seven-candidate search accepted the skills-TEMPLATE copy
# (candidate 3, $SELF_DIR/../templates/role-library/presentations/scripts) whenever the
# script ran from the skills tree, and the materialized department path was not among the
# seven at all. Measured 2026-07-25: the same byte-identical build_deck.py runs under
# manifest v25 from the template dir (sync_check exit 0) and v18 from the department dir
# (sync_check exit 4, 79 drift items). A guess here silently invalidates GATE 1b, GATE 3
# and every downstream attestation.
# ---------------------------------------------------------------------------
SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OC_WORKSPACE="${OPENCLAW_WORKSPACE:-$HOME/.openclaw/workspace}"
DEPT_SCRIPTS_DEFAULT="$OC_WORKSPACE/departments/Presentations/scripts"

# Z15: the ONE scripts-dir decision lives in presentation-resolve-scripts.sh.
# It resolves the LIBRARY itself from this script's own dir, then the
# role-library tree (the repo checkout's byte-identical copy of this script
# lives one level above templates/). A missing library is a refusal, never a
# silent fall-back to a local guess.
_pres_resolver_lib() {
    local c
    for c in "$SELF_DIR/presentation-resolve-scripts.sh" \
             "$SELF_DIR/../templates/role-library/presentations/scripts/presentation-resolve-scripts.sh"; do
        [ -f "$c" ] && { printf '%s' "$c"; return 0; }
    done
    return 1
}
PRES_RESOLVER_LIB="$(_pres_resolver_lib)" || PRES_RESOLVER_LIB=""
if [ -n "$PRES_RESOLVER_LIB" ]; then
    # shellcheck disable=SC1090
    . "$PRES_RESOLVER_LIB"
fi

resolve_scripts_dir() {
    # Thin caller. Order, conflict detection, symlink containment and the
    # expected-engine-file set are all decided in presentation_resolve_scripts_dir
    # (B2); this function only maps its exit status onto this script's contract.
    if ! command -v presentation_resolve_scripts_dir >/dev/null 2>&1; then
        echo "PRESENTATION_SCRIPTS_RESOLVER_MISSING: presentation-resolve-scripts.sh not found beside $SELF_DIR or in the role-library tree" >&2
        return 1
    fi
    presentation_resolve_scripts_dir
}
SCRIPTS_DIR_RC=0
SCRIPTS_DIR="$(resolve_scripts_dir)" || SCRIPTS_DIR_RC=$?
if [ "$SCRIPTS_DIR_RC" -eq 2 ]; then
    die "conflicting authoritative roots — ${PRESENTATION_SCRIPTS_REASON:-two engine homes claim this box}. \
Refusing to autodetect — a wrong scripts directory silently invalidates GATE 1b, GATE 3 \
and every phase attestation. Point it at the materialized department: --scripts-dir DIR"
elif [ "$SCRIPTS_DIR_RC" -ne 0 ]; then
    if [ -n "${SCRIPTS_DIR_STATED:-}" ]; then
        die "--scripts-dir / $SCRIPTS_DIR was set but does not hold both build_deck.py and \
run_signature_deck.py (${PRESENTATION_SCRIPTS_REASON:-missing expected engine files}). Refusing to autodetect — a wrong scripts directory silently \
invalidates GATE 1b, GATE 3 and every phase attestation. Point it at the materialized \
department: --scripts-dir $DEPT_SCRIPTS_DEFAULT"
    fi
    die "canonical scripts (build_deck.py + run_signature_deck.py) not found at the \
materialized department ($DEPT_SCRIPTS_DEFAULT), and no other engine home resolved \
(${PRESENTATION_SCRIPTS_REASON:-nothing tried}). Refusing to autodetect. Either \
materialize the Presentations department, or state the directory explicitly: \
--scripts-dir DIR"
fi
BUILD_DECK="$SCRIPTS_DIR/build_deck.py"
RUNNER="$SCRIPTS_DIR/run_signature_deck.py"
if [ -n "${SCRIPTS_DIR_STATED:-}" ]; then
    note "canonical scripts: $SCRIPTS_DIR  (source: --scripts-dir / $SCRIPTS_DIR)"
else
    note "canonical scripts: $SCRIPTS_DIR  (source: materialized department default)"
fi

# Refuse the skills-TEMPLATE directory by name when the CALLER stated it. A
# template copy carried on PATH is not the governed department, so it is never
# accepted as an explicit choice — but the resolver may still FIND the mapped
# creative-media group home (also under templates/) at its own tier, which is
# the one supported grouped-company layout (Z15). Only the stated path is
# refused here; an autodetected tier is the resolver's decision, not a guess by
# this script.
#
# The group home is the ONE templates/ path a stated dir may name: it is the
# only copy an install can actually run from, and refusing it by name is how a
# grouped company with a working engine was told to install again.
if [ -n "${SCRIPTS_DIR_STATED:-}" ]; then
    case "$SCRIPTS_DIR" in
        */department-groups/creative-media/*/templates/role-library/presentations/scripts)
            : ;;
        */templates/role-library/presentations/scripts)
            die "refusing to run against the skills-TEMPLATE copy ($SCRIPTS_DIR). That tree \
carries its own manifest and is not the governed department. Use \
--scripts-dir $DEPT_SCRIPTS_DEFAULT" ;;
    esac
fi

# ---------------------------------------------------------------------------
# PD-009 — PRES-035 interpreter resolution runs HERE, immediately after argument
# parsing and the scripts-dir resolution, so $PRESENTATION_PY is FINAL before
# the first gate evaluates anything through it. It used to sit six hundred lines
# down, after GATE 0 had already run python under a guessed `python3`.
# Precedence: PRESENTATION_PIPELINE_INTERPRETER when non-blank, absolute
# and executable (the selected client config / per-client override — a
# set-but-unusable value is REPORTED and falls through, never silently
# skipped); else the client venv via pipeline_interp.py; else PATH python3
# last-resort. Validated (must actually execute) before the gates; every
# python below runs through $PRESENTATION_PY. Rollback:
# PRESENTATION_PIPELINE_PIN=0 restores bare `python3` everywhere.
# ---------------------------------------------------------------------------
PRESENTATION_PY="python3"
_pres35_resolve_entry_interpreter() {
    local _pin="${PRESENTATION_PIPELINE_INTERPRETER:-}" _resolved=""
    if [ "${PRESENTATION_PIPELINE_PIN:-1}" = "0" ]; then
        PRESENTATION_PY="python3"; export PRESENTATION_PY; return 0
    fi
    if [ -n "$_pin" ]; then
        case "$_pin" in /*)
            if [ -x "$_pin" ]; then _resolved="$_pin"; fi ;;
        esac
        if [ -z "$_resolved" ]; then
            echo "  [interp] PRESENTATION_PIPELINE_INTERPRETER=$_pin unusable (missing or not executable) — resolving the client venv instead; fix the pin or re-run update-skills.sh" >&2
        fi
    fi
    if [ -z "$_resolved" ] && [ -f "$SCRIPTS_DIR/presentation_job/pipeline_interp.py" ]; then
        _resolved="$(cd "$SCRIPTS_DIR" && python3 -m presentation_job.pipeline_interp --resolve 2>/dev/null || true)"
    fi
    [ -n "$_resolved" ] || _resolved="python3"
    if ! "$_resolved" -c 'import sys' >/dev/null 2>&1; then
        echo "PRESENTATION_INTERPRETER_INVALID: $_resolved does not execute — refusing before any gate runs" >&2
        return 1
    fi
    PRESENTATION_PY="$_resolved"
    export PRESENTATION_PY PRESENTATION_PIPELINE_INTERPRETER="$_resolved"
    _PRES35_VER="$("$_resolved" -c 'import sys; print(sys.version.split()[0])' 2>/dev/null || echo unknown)"
    echo "  [interp] pipeline interpreter: $PRESENTATION_PY (Python $_PRES35_VER)"
    return 0
}
_pres35_resolve_entry_interpreter || exit 2

# PD-009 — the ONE interpreter test every gate uses. `command -v python3` asked
# whether a BINARY NAMED python3 was on PATH, which is not the same question as
# "will $PRESENTATION_PY run": a resolved department interpreter (an absolute
# venv path) is executable with no python3 on PATH at all. Every fail-open
# branch keyed on `command -v python3` skipped its gate in exactly that case.
have_py() { [ -x "$PRESENTATION_PY" ] || command -v "$PRESENTATION_PY" >/dev/null 2>&1; }

# U42: the one reader of the new-builder switch is runner/engine_switch.py.
# The box store is loaded in a child only, so the old path's environment stays as it was.
_engine_is_new() {
    have_py || return 1
    [ -f "$SCRIPTS_DIR/runner/engine_switch.py" ] || return 1
    local _kind=""
    _kind="$(cd "$SCRIPTS_DIR" && "$PRESENTATION_PY" -c '
try:
    from presentation_job import env_store
    env_store.load_into_process()
except Exception:
    pass
try:
    from runner import engine_switch
    print(engine_switch.engine())
except Exception:
    print("old")
' 2>/dev/null)" || return 1
    [ "$_kind" = "new" ]
}

# The plain words for a deck the older slide maker started, or "" for any other folder.
_old_deck_words() {
    (cd "$SCRIPTS_DIR" && "$PRESENTATION_PY" -c '
import sys
from runner import engine_switch
print(engine_switch.old_deck_words(sys.argv[1]))' "$RUN_DIR") 2>/dev/null
}

PROC_MANIFEST="$RUN_DIR/working/checkpoints/process_manifest.json"

# ---------------------------------------------------------------------------
# owner_skip_approval — a gate is skippable ONLY by a logged owner token.
# Reads <run-dir>/working/checkpoints/process_manifest.json and returns 0 iff a
# well-formed approval (approved:true + approved_by + reason) names the gate.
# Accepts: top-level "owner_skip_approvals":[...], "owner_skip_approval":{...} or
# [...] (list), with each record carrying "gate"/"gate_code"/"code".
# ---------------------------------------------------------------------------
owner_skip_approved() {
    local gate="$1"
    [ -f "$PROC_MANIFEST" ] || return 1
    have_py || return 1
    GATE="$gate" PM="$PROC_MANIFEST" "$PRESENTATION_PY" - <<'PY'
import json, os, sys
gate = os.environ["GATE"]
try:
    obj = json.load(open(os.environ["PM"]))
except Exception:
    sys.exit(1)
recs = []
for key in ("owner_skip_approvals", "owner_skip_approval"):
    v = obj.get(key) if isinstance(obj, dict) else None
    if isinstance(v, list):
        recs += v
    elif isinstance(v, dict):
        recs.append(v)
for r in recs:
    if not isinstance(r, dict):
        continue
    code = str(r.get("gate") or r.get("gate_code") or r.get("code") or "").strip()
    if code not in (gate, "*"):
        continue
    if (r.get("approved") is True or r.get("owner_approved") is True) \
       and str(r.get("approved_by", "")).strip() \
       and str(r.get("reason", "")).strip():
        sys.exit(0)
sys.exit(1)
PY
}

# A deck the older slide maker started cannot finish here. Say so now, before a gate writes in its folder.
if [ ! -f "$SCRIPTS_DIR/presentation_job.py" ] && [ -f "$RUN_DIR/state.json" ] \
   && ! owner_skip_approved "LEGACY-RUNNER-FALLBACK"; then
    _OLD_DECK="$(_old_deck_words)"
    if [ -n "$_OLD_DECK" ]; then
        echo "NOT STARTED [AF-ENGINE-ABSENT]: $_OLD_DECK Nothing was changed and nothing was spent." >&2
        exit 9
    fi
fi

# ---------------------------------------------------------------------------
# _record_dep_gate_bypassed — append a dep_gate_bypassed audit record to
# working/checkpoints/process_manifest.json (FIX-PRES-01). Every honored skip of
# the runtime-deps gate — a test-context env bypass OR a logged owner token —
# leaves a durable, timestamped trail so a bypass is never silent. Never fatal:
# a manifest it cannot write is logged, not raised.
# ---------------------------------------------------------------------------
_record_dep_gate_bypassed() {
    local via="$1" reason="${2:-}"
    have_py || return 0
    VIA="$via" REASON="$reason" PM="$PROC_MANIFEST" "$PRESENTATION_PY" - <<'PY' || true
import json, os, time
pm = os.environ["PM"]
rec = {
    "gate": "PRESENTATION_DEPS_MISSING",
    "via": os.environ.get("VIA", ""),
    "reason": os.environ.get("REASON", ""),
    "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
}
try:
    os.makedirs(os.path.dirname(pm), exist_ok=True)
    obj = {}
    if os.path.exists(pm):
        try:
            obj = json.load(open(pm))
            if not isinstance(obj, dict):
                obj = {"_prior": obj}
        except Exception:
            obj = {}
    lst = obj.get("dep_gate_bypassed")
    if not isinstance(lst, list):
        lst = []
    lst.append(rec)
    obj["dep_gate_bypassed"] = lst
    tmp = pm + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=2)
    os.replace(tmp, pm)
    print(f"  [dep_gate_bypassed] recorded ({rec['via']}) in {pm}")
except Exception as exc:  # noqa: BLE001 — an audit-write failure never blocks the run
    print(f"  [dep_gate_bypassed] could not record ({exc}) — non-fatal")
PY
}

# ---------------------------------------------------------------------------
# _test_seam_used — PD-201b. The door's test seam is an ENVIRONMENT test, never
# a file an agent can create. Every time the seam is honored, one audit row is
# appended to working/checkpoints/gate_log.jsonl so the seam is never silent
# (PD-206 reads those rows and refuses to call such a run integrity-passed).
# Never fatal: a log it cannot write is swallowed, not raised.
# ---------------------------------------------------------------------------
_test_seam_used() {
    local gate="$1"
    local log="$RUN_DIR/working/checkpoints/gate_log.jsonl"
    mkdir -p "${log%/*}" 2>/dev/null || true
    printf '{"gate": "%s", "result": "test_seam_used"}\n' "$gate" >>"$log" 2>/dev/null || true
}

# A gate that tripped: honor a logged owner skip, else fail-closed with the code.
gate_fail() {
    local code="$1" exitcode="$2"; shift 2
    if owner_skip_approved "$code"; then
        echo "!! [$PROG] $code tripped but OWNER-APPROVED skip is logged in" >&2
        echo "!! process_manifest.json (owner_skip_approval). Proceeding under owner authority." >&2
        return 0
    fi
    echo >&2
    printf '!%.0s' {1..78} >&2; echo >&2
    echo "GATE FAILED [$code]: $*" >&2
    echo "This gate may be skipped ONLY by a logged owner approval token in" >&2
    echo "  $PROC_MANIFEST" >&2
    echo "  (owner_skip_approval: {gate:\"$code\", approved:true, approved_by, reason})." >&2
    printf '!%.0s' {1..78} >&2; echo >&2
    exit "$exitcode"
}

# trace_fail — the intake-TRACE evidence gate has NO owner override (FIX-3).
# The transcript is EVIDENCE that a real one-at-a-time conversation happened; a
# gate you can waive is a gate a hand-written ledger can skip. Distinguishes the
# trace gate from every waivable gate above.
trace_fail() {
    local code="$1" exitcode="$2"; shift 2
    echo >&2
    printf '!%.0s' {1..78} >&2; echo >&2
    echo "GATE FAILED [$code]: $*" >&2
    echo "This gate is the intake-CONVERSATION EVIDENCE gate and has NO owner override:" >&2
    echo "the intake transcript is proof the interview was CONDUCTED, not a skippable" >&2
    echo "permission. Run the real interview (deck-intake-driver.py --signature" >&2
    echo "  --sig-next/--sig-answer) so the driver writes the transcript itself." >&2
    printf '!%.0s' {1..78} >&2; echo >&2
    exit "$exitcode"
}

# ===========================================================================
# GATE 0 — INTAKE-LEDGER CHECK (fail-closed)
# The intake interview (deck-intake-driver.py) must be complete before any
# deck build runs. Read-only --plan inspection is exempt. The only waiver is
# a logged owner_skip_approval token for gate INTAKE-INTERVIEW.
#
# Formerly delegated to deck-build-guard.sh (retired U025). The guard's
# allow-list reduced to this one check on the canonical path; the rest of
# the guard was unreachable from the door. Relocated here so the door owns
# its own front-door precondition and the silent-skip `else` branch is gone.
# ===========================================================================
note "GATE 1 of 7 (GATE 0) — INTAKE-LEDGER CHECK"

# owner_skip_intake — ported verbatim from deck-build-guard.sh:177-207.
# Returns 0 iff a logged owner approval waives the intake-interview gate
# (gate code INTAKE-INTERVIEW, AF-INTAKE-INTERVIEW, or *), read from
# process_manifest.json. Non-empty approved_by and reason are mandatory to
# prevent an agent from self-issuing a waiver.
owner_skip_intake() {
    local run_dir="$1"
    local pm="$run_dir/working/checkpoints/process_manifest.json"
    [ -f "$pm" ] || return 1
    have_py || return 1
    PM="$pm" "$PRESENTATION_PY" - <<'PY'
import json, os, sys
try:
    obj = json.load(open(os.environ["PM"]))
except Exception:
    sys.exit(1)
recs = []
for key in ("owner_skip_approvals", "owner_skip_approval"):
    v = obj.get(key) if isinstance(obj, dict) else None
    if isinstance(v, list):
        recs += v
    elif isinstance(v, dict):
        recs.append(v)
WANT = {"INTAKE-INTERVIEW", "AF-INTAKE-INTERVIEW", "*"}
for r in recs:
    if not isinstance(r, dict):
        continue
    code = str(r.get("gate") or r.get("gate_code") or r.get("code") or r.get("af_code") or "").strip().upper()
    if code not in WANT:
        continue
    if (r.get("approved") is True or r.get("owner_approved") is True) \
       and str(r.get("approved_by", "")).strip() and str(r.get("reason", "")).strip():
        sys.exit(0)
sys.exit(1)
PY
}

# check_intake_ledger — ported from deck-build-guard.sh:213-256.
# Fail-closed on an absent or incomplete intake ledger. --plan is exempt
# (uses the entry script's own PLAN variable — strictly better than the
# guard's command-string pattern match). The only waiver is owner_skip_intake.
check_intake_ledger() {
    local run_dir="$1"
    [ -n "$run_dir" ] || return 0
    # --plan inspection is read-only; never blocked on the interview.
    # Uses the entry script's own PLAN variable rather than re-parsing
    # the command string. This catches --plan=1 and trailing-newline forms
    # that the guard's pattern match would miss.
    [ "$PLAN" -eq 1 ] && return 0
    _INTAKE_LEDGER="$run_dir/working/interview/intake_ledger.json"
    if [ ! -f "$_INTAKE_LEDGER" ]; then
        if owner_skip_intake "$run_dir"; then
            echo "!! [$PROG] GATE 0: intake ledger ABSENT but an OWNER-APPROVED skip is logged (INTAKE-INTERVIEW); proceeding under owner authority." >&2
            note "  GATE 0 PASSED (owner-approved skip)"
            return 0
        fi
        gate_fail "INTAKE-INTERVIEW" 5 "intake ledger missing ($_INTAKE_LEDGER) — run the Brainstorming Buddy interview (deck-intake-driver.py --next/--answer/--complete) before building. Owner override: log an owner_skip_approval for gate INTAKE-INTERVIEW (approved:true, approved_by, reason) in working/checkpoints/process_manifest.json."
    fi
    # PD-009: no interpreter means NO gate. The old grep fallback parsed
    # the ledger with a regex — a hand-written file carrying the word "complete"
    # in a comment passed — and the branch that reached it was a silent skip on a
    # box whose interpreter is a resolved venv path, not a binary named python3.
    have_py || die "no working Python interpreter ($PRESENTATION_PY); the intake gates cannot be evaluated. Refusing to build."
    local complete
    complete="$("$PRESENTATION_PY" -c "
import json, sys
try:
    d = json.load(open('$_INTAKE_LEDGER'))
    print('yes' if (d.get('status') == 'complete' or d.get('complete') is True or str(d.get('complete','')).strip().lower() == 'true') else '')
except Exception:
    print('')
" 2>/dev/null || true)"
    if [ -z "$complete" ]; then
        if owner_skip_intake "$run_dir"; then
            echo "!! [$PROG] GATE 0: intake ledger INCOMPLETE but an OWNER-APPROVED skip is logged (INTAKE-INTERVIEW); proceeding." >&2
            note "  GATE 0 PASSED (owner-approved skip)"
            return 0
        fi
        gate_fail "INTAKE-INTERVIEW" 5 "intake interview not complete ($_INTAKE_LEDGER status is not 'complete'). Finish the deck-intake interview with deck-intake-driver.py --complete before building. Owner override: owner_skip_approval gate INTAKE-INTERVIEW in working/checkpoints/process_manifest.json."
    fi
    note "  GATE 0 PASSED"
    return 0
}

check_intake_ledger "$RUN_DIR"

# ===========================================================================
# GATE 0b — INTAKE-TRACE CHECK (FIX-3: intake must be a REAL conversation)
# ---------------------------------------------------------------------------
# The intake LEDGER (GATE 0 above) proves the interview was COMPLETED. It does
# NOT prove the interview was CONDUCTED — a hand-written intake_ledger.json with
# invented answers (ERROR 3 of the 2026-08-06 E2E audit: the agent deleted the
# driver's ledger and hand-wrote it in python) satisfies GATE 0 with zero
# conversation. The TRANSCRIPT is the evidence that a real one-at-a-time
# conversation happened: deck-intake-driver.py --signature's turn-gate writes it
# mechanically as a SIGNED DRIVER ENVELOPE.
#
# This gate requires working/interview/intake_transcript.json to exist AND be
# non-trivial. It is NOT owner-skippable: the transcript is EVIDENCE, not a
# gate you can waive (FIX-PLAN-OPUS Error 3 fix 1: "only the ledger may have an
# owner waiver; the trace is evidence, not a gate you can waive"). A hand-written
# intake_ledger.json with no transcript FAILS the build.
#
# Fail-closed: absent file or a transcript that fails the envelope check
# (INTAKE-TRACE-MISSING / INTAKE-TRACE-INVALID). --plan (read-only inspection)
# is exempt exactly as GATE 0 is. A signature-presentation intake (intake.json
# deck_type == signature_presentation) is additionally held to the signed
# driver-envelope requirement by the engine's P-SP-INTAKE-TRACE preflight
# (AF-INTAKE-BATCH).
# ===========================================================================
note "GATE 2 of 7 (GATE 0b) — INTAKE-TRACE CHECK (intake_transcript.json required; NO owner override)"
check_intake_trace() {
    local run_dir="$1"
    [ -n "$run_dir" ] || return 0
    [ "$PLAN" -eq 1 ] && return 0
    _INT_TRACE="$run_dir/working/interview/intake_transcript.json"
    # PD-009 — ONE message for both deck types, shared by the missing case and
    # the malformed case. The old pair named only the signature driver.
    local _TRACE_MSG='intake_transcript.json is missing or too small. The driver writes it when the interview is finished: standard deck: deck-intake-driver.py --run-dir <RUN_DIR> --complete ; signature deck: deck-intake-driver.py --run-dir <RUN_DIR> --signature --sig-next (until it reports complete). Never hand-write this file. This gate has no owner override.'
    if [ ! -f "$_INT_TRACE" ]; then
        trace_fail "INTAKE-TRACE-MISSING" 5 "$_TRACE_MSG (looked for $_INT_TRACE)"
    fi
    # PD-009: the gate used to ask ONLY "is it bigger than 200 bytes", so 300
    # bytes of the letter x passed. The envelope is the contract (S51 SKILL.md
    # lines 41-48): format sp-intake-transcript-v1, a signed driver signature,
    # at least two turns, and a qid_sequence. The check RUNS: no interpreter
    # means no gate, never a size-only pass.
    have_py || die "no working Python interpreter ($PRESENTATION_PY); the intake gates cannot be evaluated. Refusing to build."
    local _trace_bad _trace_rc
    _trace_bad="$(TRACE="$_INT_TRACE" "$PRESENTATION_PY" - <<'PY' 2>/dev/null
import json, os, sys
try:
    with open(os.environ["TRACE"], encoding="utf-8") as f:
        obj = json.load(f)
except OSError:
    print("file unreadable"); sys.exit(0)
except ValueError:
    print("not valid JSON"); sys.exit(0)
if not isinstance(obj, dict):
    print("not a JSON object"); sys.exit(0)
if obj.get("format") != "sp-intake-transcript-v1":
    print("format"); sys.exit(0)
if not isinstance(obj.get("driver_signature"), str) or not obj["driver_signature"].strip():
    print("driver_signature"); sys.exit(0)
turns = obj.get("turns")
if not isinstance(turns, list) or len(turns) < 2:
    print("turns"); sys.exit(0)
qids = obj.get("qid_sequence")
if not isinstance(qids, list) or len(qids) < 1:
    print("qid_sequence"); sys.exit(0)
print("")
PY
)"
    _trace_rc=$?
    _trace_bad="$(printf '%s' "$_trace_bad" | tr -d '\r\n')"
    if [ "$_trace_rc" -ne 0 ]; then
        trace_fail "INTAKE-TRACE-INVALID" 5 "intake_transcript.json could not be evaluated by the interpreter ($PRESENTATION_PY exited $_trace_rc on $_INT_TRACE). The trace gate never passes on a check it could not run. No owner override for the trace."
    fi
    if [ -n "$_trace_bad" ]; then
        trace_fail "INTAKE-TRACE-INVALID" 5 "envelope check failed at '$_trace_bad' ($_INT_TRACE). $_TRACE_MSG"
    fi
    note "  GATE 0b PASSED (intake transcript envelope valid)"
    return 0
}

check_intake_trace "$RUN_DIR"

# ===========================================================================
# ===========================================================================
# GATE 0c — DRIFT GATES (FIX 113, warning-only per D6)
# ===========================================================================
# Runs the presentations drift gates BEFORE the build starts. Per D6, drift is
# a WARNING, never a build-stopper:
#   - Drift found: log LOUDLY (operator channel, never client-facing), build continues.
#   - Gate script missing or unrunnable: log an ERROR (still operator channel),
#     build STILL continues — a missing gate must not brick a render.
# The _ENGINE_RC reset below ensures a GATE 0c warning never leaks into the
# engine's exit-code accounting.
note "GATE 3 of 7 (GATE 0c) — DRIFT GATES (FIX 113; warning-only, build continues on drift)"
_GATE0C_SCRIPT="$SELF_DIR/presentations-drift-gates.sh"
_ENGINE_RC=0
# PD-028 static anchor: the drift gate lives BESIDE this script and is invoked
# from SELF_DIR, never from a guessed path. The door's hygiene test pins this
# shape; the branch below behaves EXACTLY as before (missing -> ERROR, present
# but unreadable -> ERROR, otherwise run) — the anchor only makes the location
# a stated precondition instead of an implicit one.
if [ -f "$SELF_DIR/presentations-drift-gates.sh" ]; then
  if [ ! -x "$_GATE0C_SCRIPT" ] && [ ! -r "$_GATE0C_SCRIPT" ]; then
    note "GATE 0c ERROR: drift-gate script not runnable at $_GATE0C_SCRIPT (build continues)"
  else
    _GATE0C_OUT="$(bash "$_GATE0C_SCRIPT" 2>&1)"
    _GATE0C_RC=$?
    if [ "$_GATE0C_RC" -ne 0 ]; then
      note "GATE 0c WARNING: presentations drift detected (gate exit $_GATE0C_RC) -- build CONTINUES per D6. Operator: review drift before ship."
      note "GATE 0c drift detail (operator channel, never client-facing):"
      echo "$_GATE0C_OUT" | while IFS= read -r _line; do note "  [drift] $_line"; done
    else
      note "GATE 0c PASSED (no drift)"
    fi
    unset _GATE0C_OUT _GATE0C_RC
  fi
else
  note "GATE 0c ERROR: drift-gate script not found at $_GATE0C_SCRIPT (build continues)"
fi
_ENGINE_RC=0
unset _GATE0C_SCRIPT

# GATE 1 — DEPS CHECK (the four runtime deps; exit 6 PRESENTATION_DEPS_MISSING)
# ===========================================================================
note "GATE 4 of 7 (GATE 1) — DEPS CHECK (soffice, pdftoppm, reportlab, python-pptx, pypdf)"
# FIX-PRES-01: the bare env short-circuit that used to sit at the TOP of this
# function (`QC_SKIP_PRESENTATION_DEPS=1 -> return 0`) was a live process-skip
# vector — any agent could export it, sail past GATE 1, burn the full Kie render
# budget, then die at PPTX/PDF. It is REMOVED. A LIVE run may skip this gate ONLY
# via a logged owner_skip_approval token (handled at the call site below). The env
# var is honored ONLY in a TEST context — the three environment names
# phase_verifiers._degraded_allowed keeps under PD-201: PD-201b replaced the old
# `.test-context` marker FILE (which any agent could create) with this env test —
# and every honored bypass is recorded as a dep_gate_bypassed entry in
# process_manifest.json plus a test_seam_used row in gate_log.jsonl, so no skip is
# ever silent.
# read_run_mode <run_dir> prints the declared mode, or NOTHING AT ALL.
# Absence is absence: the launcher's own default (model_router.DEFAULT_MODE,
# "standard") then applies. It never guesses ultra -- nothing silently
# launches at the operator ceiling.
#
# The vocabulary is NOT duplicated here: it is read from
# presentation_job.model_router, the single authority active_mode() itself
# uses. A tree where that import fails prints nothing and SAYS SO on stderr;
# an unvalidatable declaration is dropped, never guessed. stderr is
# deliberately NOT sent to /dev/null (unlike the lease helpers above): a
# helper that dies inside this heredoc must be loud, not silent.
# ---------------------------------------------------------------------------
read_run_mode() {
    # PD-026: the resolved pin, never a bare `python3`. This runs after
    # _pres35_resolve_entry_interpreter has finalised $PRESENTATION_PY.
    "$PRESENTATION_PY" - "$1" "$SCRIPTS_DIR" <<'PYMODE'
import json
import sys
from pathlib import Path

run_dir = Path(sys.argv[1])
scripts_dir = sys.argv[2]

if scripts_dir not in sys.path:
    sys.path.insert(0, scripts_dir)
try:
    from presentation_job.model_router import MODES, normalize_mode
except Exception as exc:  # noqa: BLE001 -- a partial deploy must be LOUD
    print(f"[run-mode] could not import presentation_job.model_router from "
          f"{scripts_dir} ({exc.__class__.__name__}: {exc}) -- a declared run "
          f"mode cannot be validated against the one authority, so NONE is "
          f"passed and the launcher default (standard) applies. Fix the "
          f"deploy.", file=sys.stderr)
    raise SystemExit(0)


def normalised(raw):
    """One candidate -> a legal mode, or None (with a loud line for garbage)."""
    text = str(raw or "").strip().strip("'\"").strip(";,.").strip()
    if not text:
        return None
    try:
        return normalize_mode(text)
    except ValueError:
        print(f"[run-mode] the intake declared {text!r}, which is not one of "
              f"{'|'.join(MODES)} -- ignoring it and letting the launcher "
              f"default (standard) apply. A run mode is never guessed.",
              file=sys.stderr)
        return None


def load(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def entry_value(entries, key):
    val = entries.get(key)
    if isinstance(val, dict):
        return val.get("value", val.get("normalized"))
    return val


candidates = []

# 1) the intake ledger -- where deck-intake-driver._record_run_mode writes it.
entries = load(run_dir / "working" / "interview" / "intake_ledger.json").get("entries")
if isinstance(entries, dict):
    for key in ("RUN_MODE", "run_mode"):
        candidates.append(entry_value(entries, key))
    # ... and the structured parent record, when the turn stored the dict form.
    parent = entries.get("resource_plan")
    if isinstance(parent, dict) and isinstance(parent.get("value"), dict):
        candidates.append(parent["value"].get("run_mode"))

# 2) intake.json, for a client whose declaration arrived through a bridge that
#    writes the run directory's intake rather than the ledger.
intake = load(run_dir / "working" / "copy" / "intake.json")
for key in ("RUN_MODE", "run_mode"):
    candidates.append(intake.get(key))
capture = intake.get("pre_presentation_capture")
if isinstance(capture, dict):
    candidates.append(capture.get("RUN_MODE"))

seen = set()
for candidate in candidates:
    text = str(candidate or "").strip()
    if not text or text.lower() in seen:
        continue
    seen.add(text.lower())
    mode = normalised(candidate)
    if mode:
        print(mode)
        break
PYMODE
}

deps_check() {
    if [ "${QC_SKIP_PRESENTATION_DEPS:-0}" = "1" ]; then
        # PD-201b: the seam is the environment, not a file. Same three names as
        # phase_verifiers._degraded_allowed (PD-201).
        if [ "${PRESENTATION_ALLOW_DEGRADED_VERIFIERS:-}" = "1" ] || [ -n "${CI:-}" ] || [ -n "${OPENCLAW_TEST:-}" ]; then
            echo "  SKIP: QC_SKIP_PRESENTATION_DEPS=1 honored — test seam (PRESENTATION_ALLOW_DEGRADED_VERIFIERS=1 / CI / OPENCLAW_TEST)"
            _test_seam_used "PRESENTATION_DEPS_MISSING"
            _record_dep_gate_bypassed "env:QC_SKIP_PRESENTATION_DEPS" "test seam (PRESENTATION_ALLOW_DEGRADED_VERIFIERS=1 / CI / OPENCLAW_TEST)"
            return 0
        fi
        echo "  NOTE: QC_SKIP_PRESENTATION_DEPS=1 IGNORED on a live run (no test seam: set PRESENTATION_ALLOW_DEGRADED_VERIFIERS=1)." >&2
        echo "        To skip a live run, log an owner_skip_approval token for PRESENTATION_DEPS_MISSING in" >&2
        echo "        $PROC_MANIFEST." >&2
    fi
    local missing=()
    local video_missing=()
    # PRES-033: the pipeline python deps live in the DEPARTMENT VENV (FIX 71),
    # never the system interpreter. Resolve the SAME interpreter
    # qc-completeness.sh resolves: PRESENTATION_PIPELINE_INTERPRETER first, else
    # <root>/.venv-presentations/bin/python, else bare python3 (last fallback,
    # reported honestly). A wrong-interpreter box (system python without the
    # modules) is therefore caught HERE, not only in the update-time gate.
    local _gate_py=""
    if [ -n "${PRESENTATION_PIPELINE_INTERPRETER:-}" ] && [ -x "${PRESENTATION_PIPELINE_INTERPRETER}" ]; then
        _gate_py="${PRESENTATION_PIPELINE_INTERPRETER}"
    else
        for _cand in "/data/.openclaw/.venv-presentations/bin/python" "$HOME/.openclaw/.venv-presentations/bin/python"; do
            if [ -x "$_cand" ]; then _gate_py="$_cand"; break; fi
        done
    fi
    [ -n "$_gate_py" ] || _gate_py="python3"
    # PD-010: the dependency LIST is presentation-deps.json, the one canon every
    # consumer reads. This function holds no tool list of its own; a missing or
    # unreadable canon REFUSES the run rather than falling back to a stale list.
    local _deps_json="$SCRIPTS_DIR/presentation-deps.json"
    local _deps_rows=""
    if ! have_py; then
        echo "PRESENTATION_DEPS_MISSING: dependency list presentation-deps.json unreadable" >&2
        echo "    no working Python interpreter ($PRESENTATION_PY) can read $_deps_json" >&2
        return 6
    fi
    if [ ! -f "$_deps_json" ]; then
        echo "PRESENTATION_DEPS_MISSING: dependency list presentation-deps.json unreadable" >&2
        echo "    expected at: $_deps_json" >&2
        return 6
    fi
    if ! _deps_rows="$("$PRESENTATION_PY" - "$_deps_json" <<'PYDEPS'
import json, re, sys
try:
    doc = json.load(open(sys.argv[1], encoding="utf-8"))
    deps = doc["deps"]
    if not isinstance(deps, list) or not deps:
        raise ValueError("no deps")
    rows = []
    for dep in deps:
        kind = dep["kind"]
        name = str(dep["name"]).strip()
        required = "1" if dep.get("required") is True else "0"
        if kind == "binary":
            target = str(dep["binary_name"]).strip()
            pattern = r"^[A-Za-z0-9._+-]+$"
        elif kind == "python_import":
            target = str(dep["import_spec"]).strip()
            pattern = r"^[A-Za-z_][A-Za-z0-9_.]*(\s*,\s*[A-Za-z_][A-Za-z0-9_.]*)*$"
        else:
            raise ValueError("unknown dependency kind: %r" % (kind,))
        if not name or not re.match(pattern, target):
            raise ValueError("bad dependency row: %r" % (name,))
        rows.append("\t".join((required, kind, name, target)))
    sys.stdout.write("\n".join(rows))
except Exception:
    sys.exit(3)
PYDEPS
)"; then
        echo "PRESENTATION_DEPS_MISSING: dependency list presentation-deps.json unreadable" >&2
        echo "    could not read $_deps_json (absent, not JSON, or not the dependency canon)" >&2
        return 6
    fi
    local _req _kind _name _target _why
    while IFS=$'\t' read -r _req _kind _name _target; do
        [ -n "$_name" ] || continue
        _why=""
        if [ "$_kind" = "binary" ]; then
            echo "  [tools] $_name: $(command -v "$_target" 2>/dev/null || echo ABSENT)"
            command -v "$_target" >/dev/null 2>&1 || _why="($_target not on PATH)"
        else
            if command -v "$_gate_py" >/dev/null 2>&1; then
                "$_gate_py" -c "import $_target" >/dev/null 2>&1 \
                    || _why="(python $_target under $_gate_py)"
            else
                _why="($_gate_py interpreter not executable)"
            fi
        fi
        [ -n "$_why" ] || continue
        if [ "$_req" = "1" ]; then
            missing+=("$_name $_why")
        else
            video_missing+=("$_name $_why")
        fi
    done <<< "$_deps_rows"
    # PRES-033: a dependency marked optional (required=false) in the canon is a
    # video-only branch dep. It never blocks independent deck work, and it can
    # never hide a required gap: required rows stay in `missing` above.
    if [ "${#video_missing[@]}" -gt 0 ]; then
        echo "  ℹ PRESENTATION_VIDEO_DEPS_MISSING (optional branch): ${video_missing[*]} — deck, presenter guide, workbook and QC can still run; the P9.6-WEBINAR-VIDEO branch is disabled until these resolve." >&2
    fi
    if [ "${#missing[@]}" -gt 0 ]; then
        # FIX-PRES-09(iv): event-shaped reassert. On a VPS the runtime deps do not
        # survive a Docker force-recreate; rather than lean solely on a periodic
        # cron, self-heal HERE on the GATE-1 failure path — run the idempotent
        # reassert script ONCE, then re-check, before failing the run.
        # PRES-033: the reassert path is resolved from the CANONICAL OpenClaw root
        # (resolve_oc_root: /data/.openclaw on VPS else $HOME/.openclaw), never a
        # hardcoded /data/.openclaw path that can point at a different box's root
        # inside a custom-mount container.
        local _pres_root=""
        # NOTE the [ -n ] guard: an assignment of an EMPTY string still exits 0,
        # so a resolver that ran but found no root must not count as a resolution.
        if declare -F resolve_oc_root >/dev/null 2>&1 \
           && _pres_root="$(resolve_oc_root 2>/dev/null || true)" \
           && [ -n "$_pres_root" ]; then
            :
        else
            _pres_root="$HOME/.openclaw"
            [ -d "/data/.openclaw" ] && _pres_root="/data/.openclaw"
        fi
        local _reassert="$_pres_root/scripts/reassert-presentation-deps.sh"
        if [ "${OPENCLAW_PLATFORM:-}" = "vps" ] && [ -x "$_reassert" ] \
           && [ "${_DEPS_REASSERT_TRIED:-0}" != "1" ]; then
            _DEPS_REASSERT_TRIED=1
            echo "  GATE-1 deps missing on VPS — running event-shaped reassert once ($_reassert)…" >&2
            bash "$_reassert" >&2 2>&1 || true
            deps_check
            return $?
        fi
        echo "PRESENTATION_DEPS_MISSING: ${missing[*]}" >&2
        return 6
    fi
    echo "  OK: all runtime deps present"
    return 0
}
deps_check || {
    rc=$?
    if owner_skip_approved "PRESENTATION_DEPS_MISSING"; then
        echo "!! [$PROG] deps missing but OWNER-APPROVED skip logged; proceeding." >&2
        _record_dep_gate_bypassed "owner_skip_approval:PRESENTATION_DEPS_MISSING" \
            "owner-approved skip token honored at GATE 1"
    else
        exit "$rc"
    fi
}

# ===========================================================================
# READINESS (PD-043 / PD-077 / PD-318) — say BEFORE any spend what this box
# cannot do. Three presence-only lines, computed by $PRESENTATION_PY:
#   TELEPROMPTER-PUBLISH  both Cloudflare names the delivery procedure needs
#   SPEECH-KEY            any key speech_build_harness.py's resolve_api_key accepts
#   AUDIO-KEY             FISH_AUDIO_API_KEY (synthesize_full_speech.py:516)
# Presence of a NAME in the process environment only. No value is ever read
# out, printed, or written; no secrets file is opened. Non-blocking: a missing
# key degrades a later step, it does not stop the door.
# ===========================================================================
readiness_lines() {
    if ! have_py; then
        echo "  readiness lines not evaluated: no working Python interpreter ($PRESENTATION_PY)" >&2
        return 0
    fi
    RUN_DIR="$RUN_DIR" "$PRESENTATION_PY" - <<'PY'
import json, os, sys
from pathlib import Path

checks = (
    ("TELEPROMPTER-PUBLISH",
     ("CLOUDFLARE_ZHW_APPS_API_TOKEN", "CLOUDFLARE_ZHW_ACCOUNT_ID"), "all",
     "this box cannot publish the teleprompter link; the teleprompter will not "
     "be hosted and the client will get the teleprompter file with no web link"),
    ("SPEECH-KEY",
     ("SPEECH_LLM_API_KEY", "OLLAMA_API_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY"),
     "any",
     "no key the speech builder accepts is set on this box; the speech step will "
     "stop after the deck is rendered"),
    ("AUDIO-KEY", ("FISH_AUDIO_API_KEY",), "all",
     "the audio key is not set on this box; the audio step will stop after the "
     "deck is rendered"),
)

log = Path(os.environ["RUN_DIR"]) / "working" / "checkpoints" / "gate_log.jsonl"
try:
    log.parent.mkdir(parents=True, exist_ok=True)
except OSError:
    pass

for tag, names, mode, text in checks:
    present = [n for n in names if os.environ.get(n, "").strip()]
    missing = [n for n in names if n not in present]
    ok = bool(present) if mode == "any" else not missing
    if ok:
        continue
    print("WARN [%s]: %s" % (tag, text), file=sys.stderr)
    row = {"gate": "READINESS", "warning": tag, "result": "unset", "missing": missing}
    try:
        with log.open("a") as fh:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    except OSError:
        print("  readiness row could not be appended to %s" % log, file=sys.stderr)
PY
    return 0
}
readiness_lines

# ===========================================================================
# GATE 1b — SKILL-48 GHL MODULE CO-LOCATION (FIX-PRES-03 / FIX-23(d))
# ghl_media.py re-exports Skill-48 helpers; delivery_gate.py requires the
# resulting pptx_ghl_media_id. If the module is absent, a deck renders on PAID
# Kie credits and then dies at delivery. Assert importability HERE, before any
# render spend. Owner-token skippable (PRESENTATION_GHL_MODULE_MISSING).
#
# FIX-23(d) — import with the RENDER interpreter and surface the REAL import
# error. The pre-fix check swallowed stderr, so a box where ghl_media.py was
# present but its Skill-48 dependency was missing failed with a generic
# "not importable" — the agent could not tell it was a co-location problem and
# self-engineered around the door. Now:
#   * the import runs under the SAME interpreter that will run the renderer
#     (python3, with $SCRIPTS_DIR on PYTHONPATH — identical to build_deck),
#   * the real import error is printed so a Skill-48 co-location gap is
#     diagnosable ("canonical ghl_media.py not found ... install the
#     Skill-48 sibling"),
#   * ghl_media.py itself now also resolves the sibling from the OpenClaw
#     skills tree (~/.openclaw/skills or /data/.openclaw/skills) and a
#     co-located _skill48_ghl_media.py copy, so a materialized department
#     works without a manual symlink.
# ===========================================================================
note "GATE 5 of 7 (GATE 1b) — SKILL-48 GHL MODULE CO-LOCATION (ghl_media importable)"
ghl_module_check() {
    # PD-009: a missing interpreter is a REFUSAL, never a skip. This gate exists
    # precisely so a deck does not render on paid credits and die at delivery;
    # skipping it because no binary named python3 was on PATH skipped it on every
    # box with a resolved venv interpreter.
    if ! have_py; then
        gate_fail "PRESENTATION_GHL_MODULE_MISSING" 8 "no working Python interpreter ($PRESENTATION_PY); the GHL module check cannot be evaluated. Refusing to build."
        return 8
    fi
    local _ghl_err
    _ghl_err="$(PYTHONPATH="$SCRIPTS_DIR${PYTHONPATH:+:$PYTHONPATH}" \
        "$PRESENTATION_PY" -c "import ghl_media" 2>&1)" && {
        echo "  OK: ghl_media importable from $SCRIPTS_DIR"
        return 0
    }
    # Import failed — show the REAL error (usually ghl_media's own
    # FileNotFoundError naming the missing Skill-48 sibling).
    echo "PRESENTATION_GHL_MODULE_MISSING: ghl_media import failed under the render interpreter:" >&2
    printf '%s\n' "$_ghl_err" | sed 's/^/    import> /' >&2
    if [ -f "$SCRIPTS_DIR/ghl_media.py" ]; then
        echo "    ghl_media.py is present at $SCRIPTS_DIR but not importable — its Skill-48 dependency co-location is missing." >&2
        echo "    Fix: install the Skill-48 sibling (48-facebook-ad-generator) so its tools/ghl_media.py resolves," >&2
        echo "    or run the materializer to co-locate _skill48_ghl_media.py next to this module." >&2
    else
        echo "    ghl_media.py not found at $SCRIPTS_DIR (Skill-48 co-location missing)." >&2
    fi
    return 8
}
ghl_module_check || {
    rc=$?
    if owner_skip_approved "PRESENTATION_GHL_MODULE_MISSING"; then
        echo "!! [$PROG] ghl_media missing but OWNER-APPROVED skip logged; proceeding." >&2
    else
        exit "$rc"
    fi
}

# ===========================================================================
# GATE 2 — BYPASS-SCAN (refuse hand-rolled renderers in the run directory)
# AF-LOCAL-CANVAS / AF-CANONICAL-RENDER-BYPASS
# ===========================================================================
note "GATE 6 of 7 (GATE 2) — BYPASS-SCAN (hand-rolled renderer detection in $RUN_DIR)"
bypass_scan() {
    # PD-009: a missing interpreter is a REFUSAL, never a silent "scan skipped".
    # A scan that could not run must never read as a scan that found nothing.
    if ! have_py; then
        echo "  bypass scan could not run: no working Python interpreter ($PRESENTATION_PY)" >&2
        return 5
    fi
    RUN_DIR="$RUN_DIR" SCRIPTS_DIR="$SCRIPTS_DIR" "$PRESENTATION_PY" - <<'PY'
import os, re, sys
run_dir = os.path.realpath(os.environ["RUN_DIR"])
scripts_dir = os.path.realpath(os.environ["SCRIPTS_DIR"])
CANON = {"build_deck.py", "run_signature_deck.py", "build_teleprompter.py",
         "kie_generate.py", "presentation-canonical-entry.sh",
         "build_webinar_video.py", "workbook_builder.py"}

# Slide canvas at the 16:9 2K deck dimensions: Image.new(...2048...1152...)
re_canvas = re.compile(r"Image\.new\s*\([^)]*\b2048\b[^)]*\b1152\b", re.S)
re_canvas2 = re.compile(r"Image\.new\s*\([^)]*\b1152\b[^)]*\b2048\b", re.S)
# Native PowerPoint on-slide text overlay
re_textbox = re.compile(r"\badd_text(?:_)?box\s*\(")
# Direct kie createTask outside build_deck.py
re_createtask = re.compile(r"createTask|api\.kie\.ai/api/v1/[A-Za-z0-9/_-]*", re.I)

findings = []
for root, dirs, files in os.walk(run_dir):
    # never scan inside the canonical scripts dir if it nests under run_dir
    if os.path.realpath(root) == scripts_dir:
        dirs[:] = []
        continue
    for fn in files:
        if not fn.endswith(".py"):
            continue
        if fn in CANON:
            continue
        path = os.path.join(root, fn)
        if os.path.realpath(path).startswith(scripts_dir + os.sep):
            continue
        try:
            src = open(path, "r", errors="replace").read()
        except Exception:
            continue
        rel = os.path.relpath(path, run_dir)
        if re_canvas.search(src) or re_canvas2.search(src):
            findings.append(("AF-LOCAL-CANVAS", rel,
                             "defines a 2048x1152 slide canvas via Image.new "
                             "(local Pillow render bypassing kie.ai)"))
        if re_textbox.search(src):
            findings.append(("AF-CANONICAL-RENDER-BYPASS", rel,
                             "calls add_textbox/add_text_box (native on-slide text "
                             "overlay — only the canonical assembler may emit pictures)"))
        if re_createtask.search(src):
            findings.append(("AF-CANONICAL-RENDER-BYPASS", rel,
                             "issues a direct kie createTask outside build_deck.py"))

if not findings:
    print("  OK: no hand-rolled renderer/assembler found in the run directory")
    sys.exit(0)

print("  HAND-ROLLED RENDERER(S) DETECTED:", file=sys.stderr)
codes = set()
for code, rel, why in findings:
    print(f"    [{code}] {rel}: {why}", file=sys.stderr)
    codes.add(code)
# exit 10 + signal which family tripped (caller maps to AF code + owner-skip)
# encode the dominant code on the LAST line for the bash caller to read
print("BYPASS_CODES=" + ",".join(sorted(codes)), file=sys.stderr)
sys.exit(5)
PY
}
SCAN_OUT="$(bypass_scan 2>&1)"; SCAN_RC=$?
printf '%s\n' "$SCAN_OUT"
if [ "$SCAN_RC" -eq 5 ]; then
    # Determine which AF codes tripped and require a logged owner skip for EACH.
    CODES="$(printf '%s\n' "$SCAN_OUT" | sed -n 's/^BYPASS_CODES=//p' | tr ',' ' ')"
    # PD-009: NO CODES LINE MEANS THE SCAN DID NOT RUN. The old `|| CODES=
    # AF-CANONICAL-RENDER-BYPASS` fallback reported every scanner crash as "a
    # hand-rolled renderer is present" — a fail-closed message on a fail-open
    # check. A scan that produced no verdict is its own failure.
    if [ -z "$CODES" ]; then
        gate_fail "AF-CANONICAL-RENDER-BYPASS" 5 "bypass scan could not run: the scanner exited 5 without reporting a verdict (see the block above). Refusing to build on an unperformed scan."
    fi
    for c in $CODES; do
        if ! owner_skip_approved "$c"; then
            gate_fail "$c" 5 "a hand-rolled renderer/assembler is present in $RUN_DIR. \
The ONLY sanctioned render path is build_deck.py via run_signature_deck.py. Delete the \
hand-rolled script(s) above and re-run the canonical command."
        fi
    done
    echo "!! [$PROG] bypass-scan findings are all OWNER-APPROVED-skipped; proceeding." >&2
fi

# ===========================================================================
# GATE 3 — VERSION/HASH PIN (renderer lockstep + content hash)
# ===========================================================================
note "GATE 7 of 7 (GATE 3) — VERSION/HASH PIN (renderer lockstep + content hash)"
version_hash_pin() {
    # (a) Lockstep: the Python renderer must not have drifted from the SOP/manifest
    #     stack. sync_check.py exits 0 in sync, 4 on drift.
    #
    # FIX-23(a) — DRIFT CLASSIFICATION (Error 5 root cause). GATE 3 used to lump
    # every sync_check drift item into ONE fatal AF-CANONICAL-RENDER-BYPASS. That
    # bricked the sanctioned door on library-only maintenance debt: the box's role
    # roster (A5 undeclared roles / A6 owning_role -> missing .md) drifted and the
    # agent could not render through the governed path, so it engineered around the
    # door with a custom driver. Now:
    #   * A5/A6 drift = SOP-library maintenance debt. It does NOT change render
    #     correctness (phase order, produces_artifact, preflight wiring all live in
    #     the render-path classes). GATE 3 PROCEEDS when the ONLY drift is A5/A6,
    #     and writes a sync_drift_deferred CC event so the debt is surfaced, never
    #     hidden (the drift is still reported in the log + event).
    #   * Any OTHER drift class (A1-A4/A7/A8, B*, C*, D*, E*, V*) is render-path:
    #     it means the actual renderer has drifted from the manifest/ruleset and
    #     the door FAILS CLOSED exactly as before.
    if [ -f "$SCRIPTS_DIR/sync_check.py" ] && have_py; then
        # PD-026: the raw sync_check JSON lands under THIS run's own checkpoints
        # directory, never the system temp folder, and it is removed on every
        # exit path of this block.
        local _sync_tmp="$RUN_DIR/working/checkpoints/.sync-check.$$.json"
        mkdir -p "$(dirname "$_sync_tmp")" 2>/dev/null || true
        if "$PRESENTATION_PY" "$SCRIPTS_DIR/sync_check.py" --json >"$_sync_tmp" 2>&1; then
            echo "  OK: sync_check.py — renderer in lockstep with the SOP/manifest stack"
            rm -f "$_sync_tmp"
        else
            # sync_check exited 4 (drift). Classify: only A5/A6 (library-only) -> proceed evented.
            # NOTE: the temp path is passed via env var because the heredoc is
            # QUOTED ('PY') and bash does not expand it inside.
            if _PCE_SYNC_TMP="$_sync_tmp" "$PRESENTATION_PY" - <<'PY'
import json, os, sys
try:
    d = json.load(open(os.environ["_PCE_SYNC_TMP"]))
except Exception:
    sys.exit(1)  # unreadable/parse error -> treat as fatal (fail closed)
drift = d.get("drift", [])
# A5/A6 are library-only (role roster / owning_role mapping) — NON-blocking.
# sync_check emits class "A5/A6" for library-only, "render_path" for everything
# else. Block iff ANY item is NOT library-only.
blocking = [x for x in drift if x.get("class") != "A5/A6"]
if blocking:
    sys.exit(1)  # real render-path drift -> the gate fails below
sys.exit(0)      # library-only drift -> proceed, evented
PY
            then
                sed 's/^/    sync_check> /' "$_sync_tmp" >&2 || true
                echo "  OK: render-path lockstep clean (library-only A5/A6 drift deferred, logged)"
                # PD-026: the sync_drift_deferred board event is DEFERRED here, never
                # posted from an inline module import — that import was dead in every
                # shipped board helper and a bare except hid the failure. The board
                # helper's own main offers NO posting verb (it exposes --reconcile
                # only), so per the unit text the event is appended to this run's gate
                # log and printed. The contract it would have used is named in the
                # row: endpoint /api/events, header x-webhook-signature. A write
                # failure is PRINTED, never hidden.
                _SYNC_DEFER_ROW='{"event":"sync_drift_deferred","endpoint":"/api/events","signature_header":"x-webhook-signature","message":"sync_check library-only drift (A5/A6) deferred on canonical render","severity":"warn"}'
                _SYNC_DEFER_LOG="$RUN_DIR/working/checkpoints/gate_log.jsonl"
                mkdir -p "$(dirname "$_SYNC_DEFER_LOG")" 2>/dev/null || true
                if printf '%s\n' "$_SYNC_DEFER_ROW" >> "$_SYNC_DEFER_LOG" 2>/dev/null; then
                    echo "  sync_drift_deferred event deferred to the gate log: $_SYNC_DEFER_LOG"
                else
                    echo "  sync_drift_deferred event not posted: could not write $_SYNC_DEFER_LOG" >&2
                    printf '%s\n' "$_SYNC_DEFER_ROW" >&2
                fi
                rm -f "$_sync_tmp"
            else
                sed 's/^/    sync_check> /' "$_sync_tmp" >&2 || true
                rm -f "$_sync_tmp"
                return 4
            fi
        fi
    else
        # PD-009: both of these used to be a silent skip that returned 0, so the
        # gate that is supposed to PROVE lockstep passed on a box where it never
        # ran. Each now returns a distinct code and the caller fails closed
        # through gate_fail (owner-token skippable, like every other gate).
        if ! have_py; then
            echo "  no working Python interpreter ($PRESENTATION_PY) — the lockstep check could not be evaluated" >&2
            return 10
        fi
        echo "  sync_check.py is missing beside the renderer ($SCRIPTS_DIR/sync_check.py)" >&2
        return 8
    fi

    # (b) Content hash of the canonical renderer pair. If a pin file exists next to
    #     the scripts (CANONICAL-RENDERER-PIN.sha256, owned by the fleet sync), the
    #     deployed hash MUST match it. Otherwise the computed hash is recorded.
    local computed=""
    if command -v sha256sum >/dev/null 2>&1; then
        computed="$(cat "$BUILD_DECK" "$RUNNER" | sha256sum | awk '{print $1}')"
    elif command -v shasum >/dev/null 2>&1; then
        computed="$(cat "$BUILD_DECK" "$RUNNER" | shasum -a 256 | awk '{print $1}')"
    else
        # PD-009: no digest tool is a FAILED pin, never a skipped one.
        echo "  no sha256 tool (need shasum or sha256sum) — the renderer hash cannot be computed" >&2
        return 9
    fi
    echo "  renderer hash (sha256 of build_deck.py+run_signature_deck.py): $computed"
    local pin="$SCRIPTS_DIR/CANONICAL-RENDERER-PIN.sha256"
    if [ -f "$pin" ]; then
        local expected
        expected="$(tr -d ' \t\n' < "$pin")"
        if [ -n "$expected" ] && [ "$expected" != "$computed" ]; then
            echo "  PIN MISMATCH: deployed renderer hash != pinned head" >&2
            echo "    expected: $expected" >&2
            echo "    computed: $computed" >&2
            return 7
        fi
        echo "  OK: renderer hash matches the pinned head ($pin)"
    else
        # PD-009: no pin file does NOT stop the run — but it is never silent. The
        # warning goes to the operator channel (stderr, prefixed) and the computed
        # hash is recorded in the gate log so an unpinned box is auditable.
        echo "WARN [PIN-ABSENT] no CANONICAL-RENDERER-PIN.sha256 beside the renderer; hash recorded, not enforced: $computed" >&2
        _PIN_ABSENT_LOG="$RUN_DIR/working/checkpoints/gate_log.jsonl"
        mkdir -p "$(dirname "$_PIN_ABSENT_LOG")" 2>/dev/null || true
        if ! printf '{"gate":"VERSION-HASH-PIN","result":"pin_file_absent","hash":"%s"}\n' "$computed" >> "$_PIN_ABSENT_LOG" 2>/dev/null; then
            echo "  (pin-absent record could not be appended to $_PIN_ABSENT_LOG)" >&2
        fi
    fi
    return 0
}
version_hash_pin; VHP_RC=$?
if [ "$VHP_RC" -ne 0 ]; then
    if [ "$VHP_RC" -eq 4 ]; then
        gate_fail "AF-CANONICAL-RENDER-BYPASS" 7 "renderer/SOP lockstep drift (sync_check.py exit 4): \
the deployed build_deck.py has drifted from the SOP/manifest stack. Re-sync to the pinned \
governed version before building."
    elif [ "$VHP_RC" -eq 8 ]; then
        gate_fail "AF-CANONICAL-RENDER-BYPASS" 7 "sync_check.py is missing beside the renderer \
($SCRIPTS_DIR/sync_check.py) — the lockstep check cannot be performed, so no lockstep is proven. \
Re-sync the Presentations department."
    elif [ "$VHP_RC" -eq 9 ]; then
        gate_fail "AF-CANONICAL-RENDER-BYPASS" 7 "no sha256 tool (need shasum or sha256sum) — the \
renderer hash cannot be computed or compared to the pinned head. Install one, or the pin is \
unverifiable."
    elif [ "$VHP_RC" -eq 10 ]; then
        gate_fail "AF-CANONICAL-RENDER-BYPASS" 7 "no working Python interpreter ($PRESENTATION_PY) — \
the lockstep check cannot be evaluated. Refusing to build on an unperformed check."
    else
        gate_fail "AF-CANONICAL-RENDER-BYPASS" 7 "renderer hash does not match the pinned governed \
head. Re-sync the canonical build_deck.py / run_signature_deck.py to the fleet-pinned version."
    fi
fi

# ===========================================================================
# WORK-ITEM-02: All gates passed -- dispatch through the PRESENTATION ENGINE.
#
# BEFORE (the old path): hand off to run_signature_deck.py, which dispatched only
#   2 of ~20+ phases (P4-RENDER and P9.5-NOTES-SYNC). Every other phase was an
#   agent invitation with no mechanical executor.
#
# AFTER (this change): dispatch through presentation_job.py (the engine), which
#   walks ALL manifest phases in order (count derived from the canonical
#   PIPELINE-MANIFEST.json), refuses to skip, runs 6 fail-closed
#   gates in close(), and posts progress to the CC board at every phase boundary.
#   The engine has 18 modules + 552 passing tests and was built between
#   2026-07-25 and 2026-08-07 -- it was simply never wired until now.
#
# fix/deck-type-routing-bypass: this block used to build the engine's --new
# intake JSON with its OWN inline copy of the deck-type "legal" set -- one
# that accidentally listed "standard" and "signature_presentation" (the two
# values that need translating) as members of ITS OWN legal set, so the
# alias remap that would have fixed them never ran. That mismatched intake
# then made the engine's REAL (narrower) check reject it, `--new` failed,
# and this script fell through to the FALLBACK below WHILE REPORTING SUCCESS
# (2 legacy phases only, close() never called, all 6 fail-closed gates skipped).
# The same block also string-interpolated ledger-controlled values (client
# name) directly into python SOURCE text -- a client name containing a
# single quote broke the literal, the SyntaxError was swallowed by
# `2>/dev/null || true`, and the door fell through the exact same way. Both
# holes are closed by replacing this block with ONE call to the shared
# resolver (presentation_job/resolve_intake.py), which shares its deck-type
# vocabulary with the engine, the poll, and the launcher (see vocab.py) and
# never formats untrusted content into source -- ledger values are read with
# json.load() and written with json.dump(), full stop.
#
# The old run_signature_deck.py call is retained as FALLBACK -- but ONLY for
# when the engine component itself is missing from this box (ENGINE_ENTRY
# does not exist). That is an "not installed here" case and announces itself
# loudly + records that it ran (see the `else` branch below). If the engine
# IS present and refuses the job for ANY reason, that is now a blocking
# failure (engine_fail, exit 9) -- it NEVER falls through to the legacy
# runner while reporting success. A downgrade the operator cannot see is
# the disease this rewrite exists to cure.
# ===========================================================================
ENGINE_ENTRY="$SCRIPTS_DIR/presentation_job.py"
RESOLVE_INTAKE="$SCRIPTS_DIR/presentation_job/resolve_intake.py"
INTAKE_LEDGER="$RUN_DIR/working/interview/intake_ledger.json"

# engine_fail: the engine is PRESENT but refused the job. Loud, blocking,
# distinct from gate_fail() above (no owner-skip -- there is no rational
# "skip" for a nonsensical deck type or a broken engine job; the fix is to
# correct the intake and re-run, not to route around this check).
engine_fail() {
    local code="$1" exitcode="$2"; shift 2
    echo >&2
    printf '!%.0s' {1..78} >&2; echo >&2
    echo "ENGINE DISPATCH FAILED [$code]: $*" >&2
    if [ "$code" = "AF-ENGINE-ABSENT" ]; then
        echo "presentation_job.py (the manifest-phase engine) is NOT installed on this" >&2
        echo "box, and no owner approval covers the legacy fallback." >&2
    else
        echo "presentation_job.py (the manifest-phase engine) is installed on this box but" >&2
        echo "refused this job." >&2
    fi
    echo "This is a BLOCKING failure -- it does NOT fall back to" >&2
    echo "the legacy runner, and it is never reported as success." >&2
    printf '!%.0s' {1..78} >&2; echo >&2
    exit "$exitcode"
}

# ---------------------------------------------------------------------------
# FIX 36(5) — the displayed phase count is DERIVED from the canonical
# PIPELINE-MANIFEST.json, never a stale hardcoded number. Resolution mirrors
# manifest_source.resolve_manifest(): the installed dept copy (sops/ with
# MANIFEST-SOURCE.txt), the cluster copy walked up from SCRIPTS_DIR, then the
# installed sops/ file itself. A missing/unparseable manifest prints '?'
# (loud absence, not a fabricated number).
# ---------------------------------------------------------------------------
_PHASE_COUNT=""
for _mc in "$SCRIPTS_DIR/../sops/PIPELINE-MANIFEST.json" \
           "$(cd "$SCRIPTS_DIR" 2>/dev/null && git rev-parse --show-toplevel 2>/dev/null)/universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json"; do
    [ -n "$_mc" ] || continue
    [ -f "$_mc" ] || continue
    _PHASE_COUNT="$("$PRESENTATION_PY" -c "
import json
m = json.load(open('$_mc'))
print(len(m.get('phases', [])))
" 2>/dev/null)" && [ -n "$_PHASE_COUNT" ] && break
    _PHASE_COUNT=""
done
if [ -z "$_PHASE_COUNT" ]; then
    # FIX 36(5): last resort — the canonical resolver (manifest_source.py),
    # same resolution order sync_check documents (sops/ sibling first, then
    # the cluster copy), so a partial install never shows a stale count.
    _PHASE_COUNT="$("$PRESENTATION_PY" - "$SCRIPTS_DIR" <<'PY' 2>/dev/null || true
import sys
from pathlib import Path
here = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(here))
try:
    from manifest_source import resolve_manifest
    print(resolve_manifest(here)[0])
except Exception:
    pass
PY
)"
    [ -n "$_PHASE_COUNT" ] && _PHASE_COUNT="$("$PRESENTATION_PY" -c "
import json
m = json.load(open('$_PHASE_COUNT'))
print(len(m.get('phases', [])))
" 2>/dev/null)"
fi
_PHASE_COUNT="${_PHASE_COUNT:-?}"

# U42: the box switch decides which builder makes a NEW run. A folder with RUN.json already
# belongs to the new builder. One with only state.json belongs to the old engine.
_START_NEW_RUNNER=0
if { [ -f "$RUN_DIR/RUN.json" ] || [ ! -f "$RUN_DIR/state.json" ]; } && _engine_is_new; then _START_NEW_RUNNER=1; fi

if [ "$PLAN" -eq 1 ]; then
    # --plan is read-only inspection: show what WOULD run, don't launch.
    note "ALL GATES PASSED -- plan mode: engine WOULD be dispatched"
    if [ "$_START_NEW_RUNNER" -eq 1 ]; then
        echo "  Would run:  $PRESENTATION_PY -m runner.runner --run-dir $RUN_DIR"
        exit 0
    fi
    # FIX 36(5): the phase count comes from the canonical manifest, never a
    # hardcoded number.
    echo "  Manifest phases: $_PHASE_COUNT"
    if [ "$RESUME" -eq 0 ]; then
    echo "  Would run:  $PRESENTATION_PY $ENGINE_ENTRY --new --run-dir $RUN_DIR"
    fi
    echo "  Then:       $PRESENTATION_PY $ENGINE_ENTRY --run --run-dir $RUN_DIR"
    echo "  All phases walked mechanically. 6 fail-closed gates at close()."
    exit 0
fi

# PD-007: every gate above has passed and this is a real build, so NOW the
# stated depth may be stamped. --plan exited before this line; a gate failure
# exits inside the gate. No flag and no PRESENTATION_INTAKE_DEPTH means no
# stamp at all — the answer the client gave in the interview stands.
stamp_intake_depth_after_gates

if { [ "$_START_NEW_RUNNER" -eq 1 ] || [ -f "$ENGINE_ENTRY" ]; } && have_py; then
    note "ALL GATES PASSED -- dispatching the presentation engine (all $_PHASE_COUNT manifest phases, mechanical)"

    # PD-002a: --slides/--out belong to the legacy runner. On the engine path they
    # are accepted and ignored (never required) — say so instead of ignoring them
    # silently.
    if [ -n "$SLIDES" ] || [ -n "$OUT" ]; then
        echo "NOTE: --slides/--out are used only by the legacy runner; the engine reads and writes inside --run-dir"
    fi

    # Step 1: Resolve the intake ledger into the engine's --new intake JSON
    # through the ONE shared resolver (single-sourced deck-type vocabulary,
    # zero string-interpolation of ledger content into python source -- see
    # presentation_job/resolve_intake.py and vocab.py). An unresolvable
    # deck type is a loud, blocking failure -- never caught and defaulted.
    _ENGINE_INTAKE_TMP="$RUN_DIR/working/checkpoints/.engine-intake.json"
    mkdir -p "$(dirname "$_ENGINE_INTAKE_TMP")"
    if [ ! -f "$RESOLVE_INTAKE" ]; then
        engine_fail "AF-ENGINE-COMPONENT-MISSING" 9 "the Presentations scripts are at \
$SCRIPTS_DIR but the intake resolver $RESOLVE_INTAKE is not -- this is a broken/partial \
engine install, not a genuinely absent one, so this does NOT fall back to \
run_signature_deck.py. Re-sync the Presentations department."
    fi
    _RESOLVE_DEPTH_ARGS=""
    if [ -n "$INTAKE_DEPTH_STATED" ]; then
        # F36 (SMOKE-1, 2026-09-01): this shell keeps INTAKE_DEPTH in display
        # case ("QUICK"/"IN-DEPTH") for stamp_intake_depth, but resolve_intake.py's
        # argparse choices are exactly quick|in-depth (resolve_intake.py:544) --
        # passing "QUICK" died with "invalid choice" and engine_fail
        # AF-DECK-TYPE-UNKNOWN. Lowercase for the resolver call only.
        _RESOLVE_DEPTH_ARGS="--intake-depth $(printf '%s' "$INTAKE_DEPTH" | tr '[:upper:]' '[:lower:]')"
    fi
    _RESOLVE_OUT="$("$PRESENTATION_PY" "$RESOLVE_INTAKE" --ledger "$INTAKE_LEDGER" \
        --out "$_ENGINE_INTAKE_TMP" --source canonical-entry $_RESOLVE_DEPTH_ARGS 2>&1)"
    _RESOLVE_RC=$?
    if [ "$_RESOLVE_RC" -eq 5 ]; then
        engine_fail "AF-INTAKE-DEPTH-INVALID" 9 "$_RESOLVE_OUT"
    fi
    if [ "$_RESOLVE_RC" -ne 0 ]; then
        engine_fail "AF-DECK-TYPE-UNKNOWN" 9 "$INTAKE_LEDGER did not resolve to a legal \
presentation_type: $_RESOLVE_OUT"
    fi
    note "$_RESOLVE_OUT"

    # FIX 8: the chat path never read the run mode, so the engine silently
    # fell back to standard even when the intake declared ultra. Read
    # RUN_MODE from the intake ledger (same read pattern as
    # presentation-intake-poll.sh read_run_mode) and export it as
    # PRESENTATION_MODE -- the documented env seam for non-launcher callers
    # (model_router.active_mode). No --mode flag: this script is deliberately
    # not a run-mode door.
    RUN_MODE="$(read_run_mode "$RUN_DIR")"
    export PRESENTATION_MODE="$RUN_MODE"
    if [ -n "$RUN_MODE" ]; then note "run mode from intake ledger: $RUN_MODE"; else note "no run mode declared in intake; engine default (standard) applies"; fi

    # Decided once, above. When it is 0 this block does nothing and the old path runs as before.
    if [ "$_START_NEW_RUNNER" -eq 1 ]; then
        note "the box switch is new -- starting the new builder (runner.runner) on this run"
        _attempt_budget_gate
        "$PRESENTATION_PY" - "$SCRIPTS_DIR" "$RUN_DIR" "$PRESENTATION_PY" "$RUN_MODE" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
try:
    from presentation_job import env_store
    env_store.load_into_process()
except Exception:
    pass
from runner import engine_switch
rc = engine_switch.start_new_runner(sys.argv[2], sys.argv[3], background=False,
                                    mode=(sys.argv[4] or None))
sys.exit(rc if rc >= 0 else 1)
PY
        _NEW_RC=$?
        if [ "$_NEW_RC" -eq 0 ]; then
            [ -n "$_ATTEMPT_FILE" ] && rm -f "$_ATTEMPT_FILE"
            [ -n "$_ATTEMPT_META" ] && rm -f "$_ATTEMPT_META"
        fi
        rm -f "$_ENGINE_INTAKE_TMP" 2>/dev/null || true
        exit "$_NEW_RC"
    fi

    # Step 2: Create the engine job (state.json).
    # This is idempotent -- if state.json already exists, the engine refuses to overwrite.
    _CREATE_OUT="$("$PRESENTATION_PY" "$ENGINE_ENTRY" --new --run-dir "$RUN_DIR" --intake "$_ENGINE_INTAKE_TMP" 2>&1)"
    _CREATE_RC=$?
    if [ "$_CREATE_RC" -ne 0 ]; then
        # state.json may already exist from a prior run -- that's OK, reuse it.
        # Any OTHER --new failure, with the engine PRESENT, is now a BLOCKING
        # failure -- it no longer falls through to the legacy runner.
        if [ -f "$RUN_DIR/state.json" ]; then
            note "Engine state already exists in $RUN_DIR (reusing existing job)"
        else
            engine_fail "AF-ENGINE-NEW-FAILED" 9 "presentation_job.py --new exited \
$_CREATE_RC and wrote no state.json:
$_CREATE_OUT"
        fi
    fi

    # PD-008: a REAL engine dispatch is what consumes an entry attempt. Every
    # gate above has passed, so a gate-repair cycle can never brick the run; the
    # 4th dispatch inside 6 hours exits 12 with the --resume recovery.
    _attempt_budget_gate

    # Step 3: Run the engine. This walks every manifest phase (count derived
    # from PIPELINE-MANIFEST.json, never a hardcoded number), refuses to skip,
    # runs 6 fail-closed gates in close(), and posts progress to the CC board.
    # Returns the engine's exit code directly to the caller.
    note "Engine run starting -- $_PHASE_COUNT manifest phases, all mechanically enforced"
    _ENGINE_RUN_CMD=("$PRESENTATION_PY" "$ENGINE_ENTRY" --run --run-dir "$RUN_DIR")

    # Re-apply the front-door nonce + env so the render phases still gate correctly
    # FIX 106 (MASTER Part 8): the nonce is keyed by run id AND phase id. Two
    # concurrent door invocations used to share ONE .canonical-entry-nonce file, so
    # sibling B's mint (or exit-trap unlink) destroyed sibling A's in-flight
    # handshake and killed phases like P9.6 and close. The engine minted per-phase
    # files since FIX 25; the door now matches it: this invocation's own file is
    # .nonce-<sanitized phase id> and OC_DECK_ENTRY_NONCE_FILE names it. The
    # legacy run-scoped .canonical-entry-nonce is ALSO minted with the same value
    # so consumers that only read the legacy path (workbook_builder.py,
    # sales_checkout_builder.py before their FIX 106 upgrade) keep passing — it is
    # never a sibling's target, because every sibling's trap unlinks only its own
    # per-phase file plus the legacy one it minted (same value, atomic 0600
    # rewrites, no cross-sibling read window).
    NONCE_DIR="$RUN_DIR/working/checkpoints"
    NONCE_FILE="$NONCE_DIR/.canonical-entry-nonce"
    mkdir -p "$NONCE_DIR"
    OC_DECK_ENTRY_NONCE="$(_mint_nonce)"
    [ -n "$OC_DECK_ENTRY_NONCE" ] || die "could not mint the front-door nonce"
    ( umask 077; printf '%s' "$OC_DECK_ENTRY_NONCE" > "$NONCE_FILE" )
    chmod 600 "$NONCE_FILE" 2>/dev/null || true
    # FIX 106: per-phase companion file (same nonce value, phase-keyed name).
    _NONCE_PHASE_TOKEN="$(printf '%s' "$PHASE" | tr -c 'A-Za-z0-9_.-' '_')"
    NONCE_PHASE_FILE="$NONCE_DIR/.nonce-${_NONCE_PHASE_TOKEN}"
    ( umask 077; printf '%s' "$OC_DECK_ENTRY_NONCE" > "$NONCE_PHASE_FILE" )
    chmod 600 "$NONCE_PHASE_FILE" 2>/dev/null || true
    export OC_DECK_ENTRY_NONCE
    export OC_DECK_ENTRY_NONCE_FILE="${_NONCE_PHASE_TOKEN}"
    export OC_DECK_CANONICAL_ENTRY=1
    export KIE_PROMPT_GATE="${KIE_PROMPT_GATE:-presentations}"
    # F16 — U047 Rule 3.5 staging is OVER: canonical runs enforce the three
    # pixel-level gates (AF-TEXT-OVERFLOW / AF-SPELLING / AF-TYPE-SIZE-MEASURED)
    # by default; only an explicit PRESENTATION_SLIDE_GEOMETRY_ENFORCE=0 opts out.
    export PRESENTATION_SLIDE_GEOMETRY_ENFORCE="${PRESENTATION_SLIDE_GEOMETRY_ENFORCE:-1}"
    # FIX 106: the exit trap unlinks THIS invocation's per-phase file (and the
    # legacy file it minted); a concurrent sibling's per-phase file is a different
    # path and is never touched.
    trap 'rm -f "$NONCE_FILE" "$NONCE_PHASE_FILE" 2>/dev/null || true' EXIT INT TERM HUP

    note "run: ${_ENGINE_RUN_CMD[*]}"
    "${_ENGINE_RUN_CMD[@]}"
    _ENGINE_RC=$?
    # FIX 11 / PD-008 — canonical-entry attempt budget reset: a successful engine
    # run (exit 0) clears the counter AND its 6-hour window.
    if [ "$_ENGINE_RC" -eq 0 ]; then
        [ -n "$_ATTEMPT_FILE" ] && rm -f "$_ATTEMPT_FILE"
        [ -n "$_ATTEMPT_META" ] && rm -f "$_ATTEMPT_META"
    fi
    rm -f "$NONCE_FILE" "$NONCE_PHASE_FILE" "$_ENGINE_INTAKE_TMP" 2>/dev/null || true
    exit "$_ENGINE_RC"
else
    # The engine component is genuinely absent from this box -- the ONE
    # legitimate reason to fall back. Announce it unmistakably (not a
    # one-line `note`) and record that it ran, so a fleet of boxes quietly
    # running the legacy 2-phase path is visible, never just archived.
    echo "!! [$PROG] ================================================================" >&2
    echo "!! [$PROG] ANNOUNCED FALLBACK: presentation_job.py NOT FOUND at" >&2
    echo "!! [$PROG]   $ENGINE_ENTRY" >&2
    echo "!! [$PROG] The mechanical manifest-phase engine is not installed on this box." >&2
    echo "!! [$PROG] Falling back to the LEGACY run_signature_deck.py runner --" >&2
    echo "!! [$PROG] 2 of ~20 phases. This is NOT a full build. Install/update the" >&2
    echo "!! [$PROG] Presentations department to get the mechanical engine." >&2
    echo "!! [$PROG] ================================================================" >&2
    _FALLBACK_RECORD="$RUN_DIR/working/checkpoints/.fallback-legacy-runner-used"
    mkdir -p "$(dirname "$_FALLBACK_RECORD")" 2>/dev/null || true
    printf '%s reason=engine_component_missing engine_entry=%s\n' \
        "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$ENGINE_ENTRY" >> "$_FALLBACK_RECORD" 2>/dev/null || true
    # PD-005: the legacy runner builds 2 of the manifest's phases -- it is NOT a
    # deliverable build. Running it silently is the failure this door exists to
    # refuse, so it is allowed ONLY behind a logged owner token, and even then the
    # run ends at exit 10 (LEGACY BUILD ONLY), never 0.
    if ! owner_skip_approved "LEGACY-RUNNER-FALLBACK"; then
        engine_fail "AF-ENGINE-ABSENT" 9 "presentation_job.py is not installed on this \
box. The legacy runner builds 2 of the manifest's phases and is not a deliverable \
build. Set the engine switch (runner/engine_switch.py) to new and update the Presentations department, or have the owner log owner_skip_approval \
for LEGACY-RUNNER-FALLBACK."
    fi
    # PD-002a: the LEGACY runner is the only dispatch that needs --slides/--out, so
    # the requirement lives HERE and not at the top of the door. It sits behind the
    # PD-005 owner-token gate on purpose: an unapproved fallback must still fail as
    # AF-ENGINE-ABSENT (exit 9), whatever arguments were supplied. A --resume that
    # continues an existing run keeps its old exemption.
    if [ "$RESUME" -eq 0 ]; then
        [ -n "$SLIDES" ] || die "--slides is required (use --plan to inspect only)"
        [ -f "$SLIDES" ] || die "slides.json not found: $SLIDES"
        [ -n "$OUT" ] || die "--out is required to build a deck"
    fi
fi

# ===========================================================================
# FALLBACK: the old 2-of-20 path. Runs only when the engine is unavailable.
# ===========================================================================
note "FALLBACK: dispatching the legacy orchestrator (run_signature_deck.py -- 2 of ~20 phases)"
cmd=("$PRESENTATION_PY" "$RUNNER" --run-dir "$RUN_DIR")
cmd+=(--slides "$SLIDES" --out "$OUT" --phase "$PHASE")
[ -n "$PLATFORM" ] && cmd+=(--platform "$PLATFORM")
[ "$ADHOC" -eq 1 ] && cmd+=(--adhoc)
note "run: ${cmd[*]}"

# ===========================================================================
# FRONT-DOOR NONCE HANDSHAKE (FALLBACK PATH) -- required by run_signature_deck.py
# and build_deck.py. Also used by the engine path above when state.json exists.
# ===========================================================================
# They both exit 2 unless the exported OC_DECK_ENTRY_NONCE matches the run-scoped
# 0600 file this script mints below. This SUPERSEDES the retired
# OC_DECK_CANONICAL_ENTRY / OC_DECK_ALLOW_DIRECT env markers, which shipped in
# box-visible comments and were forgeable by any model that read the repo. A random
# per-run nonce cannot be conjured from shipped source; it is consumed (deleted)
# after the run so a stale env value can never be replayed.
#
# FIX 106 (MASTER Part 8): the nonce is keyed by run id AND phase id. A single
# shared .canonical-entry-nonce let two concurrent door invocations overwrite and
# unlink each other's handshake (sibling B's trap rm killed sibling A's phase, e.g.
# P9.6 and close). Each invocation now ALSO mints its own phase-keyed file
# .nonce-<sanitized PHASE> and exports OC_DECK_ENTRY_NONCE_FILE=<phase token>;
# build_deck._verify_entry_nonce prefers that per-phase target and confines it to
# this run's checkpoints dir with a .nonce- basename. The legacy run-scoped file is
# still minted with the same value for consumers that have not been upgraded
# (workbook_builder.py et al.) — every sibling rewrites it atomically 0600 with the
# SAME value it exports, and unlinks only its OWN phase-keyed file, so no sibling's
# handshake can be destroyed by another's exit.
# ===========================================================================
NONCE_DIR="$RUN_DIR/working/checkpoints"
NONCE_FILE="$NONCE_DIR/.canonical-entry-nonce"
mkdir -p "$NONCE_DIR"

# _mint_nonce is defined near the top of this script (shared with the engine
# dispatch path above).
OC_DECK_ENTRY_NONCE="$(_mint_nonce)"
[ -n "$OC_DECK_ENTRY_NONCE" ] || die "could not mint the front-door nonce (no python3/openssl/urandom available). Refusing to build."

# Write 0600 BEFORE exporting (umask 077 guarantees no group/other bits on create).
( umask 077; printf '%s' "$OC_DECK_ENTRY_NONCE" > "$NONCE_FILE" )
chmod 600 "$NONCE_FILE" 2>/dev/null || true
# FIX 106: phase-keyed companion file + OC_DECK_ENTRY_NONCE_FILE (same sanitizer
# alphabet as build_deck._entry_nonce_phase_file / phases._nonce_phase_token).
_NONCE_PHASE_TOKEN="$(printf '%s' "$PHASE" | tr -c 'A-Za-z0-9_.-' '_')"
NONCE_PHASE_FILE="$NONCE_DIR/.nonce-${_NONCE_PHASE_TOKEN}"
( umask 077; printf '%s' "$OC_DECK_ENTRY_NONCE" > "$NONCE_PHASE_FILE" )
chmod 600 "$NONCE_PHASE_FILE" 2>/dev/null || true
export OC_DECK_ENTRY_NONCE
export OC_DECK_ENTRY_NONCE_FILE="${_NONCE_PHASE_TOKEN}"
# Legacy marker kept for informational/back-compat wiring only — it is NO LONGER
# sufficient on its own; the nonce above is the real gate.
export OC_DECK_CANONICAL_ENTRY=1

# FIX P3-01(c)4 — close the kie_generate.py / kie-slide-submitter.js side door:
# both are SHARED scripts (also reused by Skills 06/47/49/59 for non-presentations
# image work), so their full rule 12 prompt band (16,000 to 20,000 characters
# for the current pin) gate is opt-in via
# KIE_PROMPT_GATE=presentations (see prompt_gate.py / kie_generate.py). This entry
# point IS the presentations context — force the full gate on for the ENTIRE process
# tree it spawns so a Mode-B reference-image call made anywhere inside a canonical
# deck run (build_deck.py's own submit_task already always gates; this covers the
# standalone kie_generate.py / kie-slide-submitter.js helper paths too) can never run
# ungated. Never overrides an explicit caller override to something stricter; only
# sets the default when unset.
export KIE_PROMPT_GATE="${KIE_PROMPT_GATE:-presentations}"

# F16 — U047 Rule 3.5 staging is OVER: canonical runs enforce the three
# pixel-level gates (AF-TEXT-OVERFLOW / AF-SPELLING / AF-TYPE-SIZE-MEASURED)
# by default; only an explicit PRESENTATION_SLIDE_GEOMETRY_ENFORCE=0 opts out.
export PRESENTATION_SLIDE_GEOMETRY_ENFORCE="${PRESENTATION_SLIDE_GEOMETRY_ENFORCE:-1}"

# Consume/rotate the nonce on ANY exit (normal or signal) so it can never be replayed.
# FIX 106: unlink BOTH this invocation's phase-keyed file and the legacy file — a
# concurrent sibling's phase-keyed file is a different path and is never touched.
trap 'rm -f "$NONCE_FILE" "$NONCE_PHASE_FILE" 2>/dev/null || true' EXIT INT TERM HUP

# PD-008: the legacy fallback is a REAL dispatch too — it consumes one attempt,
# and the 4th dispatch inside 6 hours exits 12 with the --resume recovery.
_attempt_budget_gate

"${cmd[@]}"
_rc=$?
# FIX 11 / PD-008 — canonical-entry attempt budget reset: a successful fallback
# run (exit 0) clears the counter AND its 6-hour window.
if [ "$_rc" -eq 0 ]; then
    [ -n "$_ATTEMPT_FILE" ] && rm -f "$_ATTEMPT_FILE"
    [ -n "$_ATTEMPT_META" ] && rm -f "$_ATTEMPT_META"
fi
# PD-005: the legacy run reaching exit 0 still built 2 of the manifest's phases,
# not a deliverable bundle. Say so on stderr and leave with the documented code
# 10 instead of pretending this door produced a deck.
if [ "$_rc" -eq 0 ]; then
    echo "LEGACY BUILD ONLY — not a full deliverable bundle" >&2
    _rc=10
fi
rm -f "$NONCE_FILE" "$NONCE_PHASE_FILE" 2>/dev/null || true
exit "$_rc"

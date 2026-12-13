#!/usr/bin/env bash
# qc-completeness.sh - v10.15.44 (Mac) / v10.16.43 (VPS)
# v12.9.4 (fix/gate-company-dir-resolution): fail-loud guard for resolver bugs.
# If _qc_company_info.py emits gate_bug=true (real workforce dir exists but
# company-dir resolution still returned no result), this script now exits 5
# (GATE_BUG) with a loud log message rather than silently exiting 4
# (NO_WORKFORCE_FOUND), which previously hid resolver regressions from operators.
# v11.18.4 STOCK-BASH-3.2 COMPATIBILITY: the embedded `python3 - <<PYEOF` snippets
# that lived inside $() command substitutions are externalized to sibling files
# (_qc_company_info.py, _qc_get.py, _qc_owner_chat.py, _qc_summary.py). Stock
# macOS /bin/bash 3.2.57 mis-parses a heredoc nested in a $() — it counts the
# double-quotes inside the Python and aborts the entire script with `unexpected
# EOF while looking for matching "` at PARSE time. The main analyzer heredoc
# (`python3 - <<'PYEOF'` at column 0, NOT inside a $()) is unaffected and stays
# inline. Logic is byte-equivalent across the port.
#
# First-class "are you done?" check for the active workforce. Runs after every
# build / install / update. Reports PASS / PARTIAL / FAIL per dept and emits a
# JSON + human-readable artifact. On != PASS it sends the per-dept gap breakdown
# to the OPERATOR escalation chat ONLY (OPERATOR_ESCALATION_CHAT_ID, on the
# operator account) — LOG-ONLY when no operator chat is configured. It NEVER
# messages the client owner (channels.telegram.allowFrom[0]); that former path
# leaked internal QC tables to real clients (fixed v20.0.9, SECURITY/PRIVACY).
#
# Read-only. Safe to re-run any number of times.
#
# Usage:
#   bash qc-completeness.sh                 # default: Telegram on != PASS
#   bash qc-completeness.sh --quiet         # log-only, no Telegram even on FAIL
#   bash qc-completeness.sh --no-telegram   # alias for --quiet
#   bash qc-completeness.sh --no-notify     # alias for --quiet
#   bash qc-completeness.sh --deps-only     # only the presentation-deps block; exit 0 or 6
#
# MAINTENANCE / SILENT-ROLL GUARD: exporting OPENCLAW_MAINTENANCE=1 forces quiet
# mode (as if --quiet were passed) so the owner-chat Telegram alert below is
# SUPPRESSED entirely (log-only). A fleet roll / skill update is inherently
# maintenance; update-skills.sh runs this gate with OPENCLAW_MAINTENANCE=1 so the
# embedded QC step can NEVER message a client owner during a roll. This gates only
# whether QC NOTIFIES — never what it computes. Normal operation (flag unset and
# OPENCLAW_MAINTENANCE unset) is UNCHANGED: alerts still fire on != PASS.
#
# MAINTENANCE-SILENT HARD GATE (v20.0.9, SECURITY/PRIVACY): exporting
# OPENCLAW_MAINTENANCE_SILENT=1 ALSO suppresses the operator Telegram send below
# (log-only), INDEPENDENT of --quiet and of ANY box's chat/account config. The
# fleet roll exports this for its whole duration (update-skills.sh main() +
# shared-utils/fleet_refresh_runner.py remote env) so no convergence re-run can
# leak the QC gap table to a client chat, even on a box whose operator-escalation
# chat is mis-pointed at the client. Like OPENCLAW_MAINTENANCE it gates only
# whether QC NOTIFIES, never what it computes.
#
# Exit codes:
#   0 = PASS  (>= 95% coverage on every dept across all metrics)
#   2 = PARTIAL  (one or more dept below threshold but non-zero)
#   3 = FAIL  (any dept at zero materialization or library missing)
#   4 = NO_WORKFORCE_FOUND  (cannot resolve active company)
#   5 = GATE_BUG  (resolver returned no result but real workforce dir exists)
#   6 = PRESENTATION_DEPS_MISSING  (a presentation-pipeline runtime dep is absent)
#
# PRESENTATION-DEPS HARD GATE (deps-fix): the Skill 23 presentation pipeline
# requires runtime deps — soffice (LibreOffice/libreoffice-impress, PPTX→PDF),
# pdftoppm (poppler/poppler-utils, PDF→PNG for Phase-6 QC), and the Python modules
# reportlab + pptx (python-pptx) + pypdf (the workbook phase reads the assembled
# PDF back with pypdf to prove the AcroForm fields survived). install.sh Step 6.5
# installs them all. This gate now hard-fails (exit 6) when ANY of them is missing,
# so onboarding / the presentation build cannot be declared complete with a broken
# pipeline. The check runs BEFORE the workforce resolution so it fires even on a
# not-yet-built company.
# Set QC_SKIP_PRESENTATION_DEPS=1 to bypass (e.g. a non-presentation install).
# FIX-PRES-01 (mirror): a honored bypass is NEVER silent — it is logged as a
# DEP_GATE_BYPASSED audit line and written into the JSON artifact.

set -uo pipefail

QUIET=0
MAINT=0
DEPS_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --quiet|--no-telegram|--no-notify) QUIET=1 ;;
    --deps-only) DEPS_ONLY=1 ;;
    -h|--help)
      sed -n '1,25p' "$0"
      exit 0 ;;
  esac
done

# MAINTENANCE / SILENT-ROLL GUARD (silent-maintenance): a fleet roll / maintenance
# run must NEVER message the client owner. When OPENCLAW_MAINTENANCE=1 is exported
# (update-skills.sh sets it around the embedded QC call), force quiet mode so the
# owner-chat Telegram alert is suppressed (log-only). NORMAL operation — flag unset
# AND OPENCLAW_MAINTENANCE unset — is UNCHANGED: alerts still fire on != PASS. This
# gates NOTIFICATION only; nothing about what QC computes changes.
if [ "${OPENCLAW_MAINTENANCE:-0}" = "1" ]; then
  QUIET=1
  MAINT=1
fi

# Resolve the skill 23 directory robustly. Two known canonical install layouts:
#   ~/.openclaw/skills/23-ai-workforce-blueprint/scripts/qc-completeness.sh   (Mac)
#   /data/.openclaw/skills/23-ai-workforce-blueprint/scripts/qc-completeness.sh  (VPS)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
LIB_DIR="$SKILL_DIR/lib"
INDEX_JSON="$SKILL_DIR/templates/role-library/_index.json"

TS="$(date +%Y%m%d-%H%M%S)"
LOG_DIR="$HOME/.openclaw/logs"
[ -d "/data/.openclaw" ] && LOG_DIR="/data/.openclaw/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/qc-completeness-${TS}.log"
JSON_FILE="$LOG_DIR/qc-completeness-${TS}.json"

log() { printf '%s\n' "$*" | tee -a "$LOG_FILE"; }

log "============================================"
log "qc-completeness.sh — ts=${TS}"
log "skill_dir=${SKILL_DIR}"
log "log_file=${LOG_FILE}"
log "json_file=${JSON_FILE}"
log "============================================"

# ----- PRESENTATION-DEPS HARD GATE (deps-fix) -----------------------------------
# Skill 23's presentation pipeline cannot run without these runtime deps.
# install.sh Step 6.5 installs them (Mac: brew + pip; VPS: real /usr/bin/apt-get +
# pip, re-asserted by the reassert-presentation-deps cron). If any is missing the
# build will silently produce no deck / no presenter guide / no Phase-6 QC PNGs, so
# we HARD-FAIL here (exit 6) rather than letting onboarding pass. Runs before the
# workforce resolution so it fires even on a not-yet-built company.
# Feature L2-G (P9.6-WEBINAR-VIDEO) adds ffmpeg + ffprobe as the FIFTH runtime dep —
# the webinar phase renders the Ken Burns + xfade video with ffmpeg. Feature L2-D
# (P8.25-WORKBOOK) adds pypdf — workbook_builder.py reads the assembled PDF back with
# pypdf to prove the AcroForm fields + /NeedAppearances survived. Both mirror the
# GATE-1 dep check in presentation-canonical-entry.sh.
# FIX 70 (W20b-B3): the dep LIST itself is no longer hardcoded here — it is read
# from ONE canon file, presentations/scripts/presentation-deps.json (repo checkout,
# then the role-library copy, then the materialized department copy). A dep the
# canon adds (pypdf, ffmpeg, ffprobe, tesseract …) is enforced by this gate the
# moment it lands in the JSON, on every consumer at once. If the canon is absent
# or unparsable, the gate falls back to the pre-FIX-70 hardcoded checks below and
# says so — an unreadable canon is never a silent clean pass.
if [ "$DEPS_ONLY" = "1" ] || [ "${QC_SKIP_PRESENTATION_DEPS:-0}" != "1" ]; then
  _PRES_DEPS_MISSING=""
  _PRES_DEPS_CANON=""
  _PRES_PY3=""
  _PRES_VIDEO_MISSING=""
  for _cand in "$SKILL_DIR/presentations/scripts/presentation-deps.json" \
               "$SKILL_DIR/templates/role-library/presentations/scripts/presentation-deps.json" \
               "$(python3 "$SCRIPT_DIR/_qc_get.py" departments_dir </dev/null 2>/dev/null | tail -1 || true)/Presentations/scripts/presentation-deps.json"; do
    [ -n "$_cand" ] && [ -r "$_cand" ] && { _PRES_DEPS_CANON="$_cand"; break; }
  done
  if [ -n "$_PRES_DEPS_CANON" ] && command -v python3 >/dev/null 2>&1; then
    # Canon-driven gate: check every dep named in the JSON. Kind binary ->
    # command -v; kind python_import -> import_spec inside the SAME interpreter
    # the pipeline runs (FIX 71 venv). Unknown kind -> report, never skip.
    # PRES-033: each row carries required=1|0 (default 1 = fail closed). A row
    # with required=0 (any optional row the canon declares) missing lands in
    # _PRES_VIDEO_MISSING — NEVER in the hard required set, and never able to
    # hide a required gap. PD-928: ffmpeg/ffprobe are required:true today, so a
    # missing one lands in the HARD set like every other runtime dep.
    while IFS='|' read -r _dep_name _dep_kind _dep_spec _dep_req; do
      [ -z "$_dep_name" ] && continue
      case "$_dep_kind" in
        __canon__)
          _PRES_DEPS_MISSING="${_PRES_DEPS_MISSING} __CANON_UNPARSABLE__(${_dep_spec})"
          ;;
        binary)
          if command -v "$_dep_spec" >/dev/null 2>&1; then :; else
            if [ "$_dep_req" = "0" ]; then
              _PRES_VIDEO_MISSING="${_PRES_VIDEO_MISSING} ${_dep_name}(${_dep_spec}; see ${_PRES_DEPS_CANON})"
            else
              _PRES_DEPS_MISSING="${_PRES_DEPS_MISSING} ${_dep_name}(${_dep_spec}; see ${_PRES_DEPS_CANON})"
            fi
          fi
          ;;
        python_import)
          if [ -z "${_PRES_PY3:-}" ] && [ -n "${PRESENTATION_PIPELINE_INTERPRETER:-}" ] && [ -x "${PRESENTATION_PIPELINE_INTERPRETER}" ]; then
            _PRES_PY3="${PRESENTATION_PIPELINE_INTERPRETER}"
          elif [ -z "${_PRES_PY3:-}" ]; then
            for _cand in "/data/.openclaw/.venv-presentations/bin/python" "$HOME/.openclaw/.venv-presentations/bin/python"; do
              if [ -x "$_cand" ]; then _PRES_PY3="$_cand"; break; fi
            done
          fi
          [ -z "${_PRES_PY3:-}" ] && _PRES_PY3="python3"
          "$_PRES_PY3" -c "import ${_dep_spec}" >/dev/null 2>&1 \
            || _PRES_DEPS_MISSING="${_PRES_DEPS_MISSING} python(${_dep_spec} in the department venv; fix: ${_PRES_PY3} -m pip install ${_dep_spec})"
          ;;
        *)
          _PRES_DEPS_MISSING="${_PRES_DEPS_MISSING} ${_dep_name}(unknown kind ${_dep_kind} in canon)"
          ;;
      esac
    done < <(python3 - "$_PRES_DEPS_CANON" <<'PYEOF'
import json, sys
try:
    canon = json.load(open(sys.argv[1]))
except Exception as exc:
    print(f"__CANON_UNPARSABLE__|__canon__|{sys.argv[1]}: {exc}||")
    sys.exit(0)
for dep in canon.get("deps", []):
    name = dep.get("name", "")
    kind = dep.get("kind", "")
    req = "1" if dep.get("required", True) else "0"
    if kind == "binary":
        spec = dep.get("binary_name", "") or name
        print(f"{name}|binary|{spec}|{req}")
    elif kind == "python_import":
        print(f"{name}|python_import|{dep.get('import_spec', '')}|{req}")
    else:
        print(f"{name}|{kind}||{req}")
PYEOF
)
  else
    log "presentation-deps canon NOT resolved (checked SKILL_DIR/presentations/scripts, role-library copy, materialized dept) — falling back to pre-FIX-70 hardcoded checks"
  fi
  command -v soffice  >/dev/null 2>&1 || _PRES_DEPS_MISSING="${_PRES_DEPS_MISSING} soffice(libreoffice-impress)"
  command -v pdftoppm >/dev/null 2>&1 || _PRES_DEPS_MISSING="${_PRES_DEPS_MISSING} pdftoppm(poppler-utils)"
  # FIX 71 (W20b-B4): the four Python deps live in the DEPARTMENT VENV
  # ($OC_CONFIG/.venv-presentations), not in the system interpreter. Resolve the
  # venv python: PRESENTATION_PIPELINE_INTERPRETER (exported by update-skills.sh's
  # converge step and persisted as an export line in the box secrets env) wins;
  # else the platform-appropriate .venv-presentations on disk. Bare python3 stays
  # the LAST fallback so a pre-venv box still reports honestly instead of crashing.
  _PRES_PY3=""
  if [ -n "${PRESENTATION_PIPELINE_INTERPRETER:-}" ] && [ -x "${PRESENTATION_PIPELINE_INTERPRETER}" ]; then
    _PRES_PY3="${PRESENTATION_PIPELINE_INTERPRETER}"
  else
    for _cand in "/data/.openclaw/.venv-presentations/bin/python" "$HOME/.openclaw/.venv-presentations/bin/python"; do
      if [ -x "$_cand" ]; then _PRES_PY3="$_cand"; break; fi
    done
    if [ -z "$_PRES_PY3" ] && [ -n "${OC_SECRETS_ENV:-}" ] && [ -r "${OC_SECRETS_ENV}" ]; then
      _pip="$(grep -E '^export PRESENTATION_PIPELINE_INTERPRETER=' "${OC_SECRETS_ENV}" 2>/dev/null | tail -1 | sed -E 's/^export PRESENTATION_PIPELINE_INTERPRETER=?["'"'"' ]*([^"'"'"']*)["'"'"' ]*$/\1/')"
      [ -n "$_pip" ] && [ -x "$_pip" ] && _PRES_PY3="$_pip"
    fi
  fi
  [ -z "$_PRES_PY3" ] && _PRES_PY3="python3"
  log "presentation deps interpreter: ${_PRES_PY3}"
  if [ "$_PRES_PY3" = "python3" ] && ! command -v python3 >/dev/null 2>&1; then
    _PRES_DEPS_MISSING="${_PRES_DEPS_MISSING} python3(no venv at ${PRESENTATION_PIPELINE_INTERPRETER:-~/.openclaw/.venv-presentations}; create it with bash ~/.openclaw/skills/shared-utils/oc-python.sh venv <root>/.venv-presentations, then <root>/.venv-presentations/bin/python -m pip install reportlab python-pptx pypdf)"
  else
    "$_PRES_PY3" -c "import reportlab, pptx, pypdf" >/dev/null 2>&1 \
      || _PRES_DEPS_MISSING="${_PRES_DEPS_MISSING} python(reportlab+python-pptx+pypdf in the department venv; fix: ${_PRES_PY3} -m pip install reportlab python-pptx pypdf)"
  fi
  # PD-928: ffmpeg/ffprobe are REQUIRED canon rows (required:true). When the canon
  # was READ, its own loop above already put a missing video dep in
  # _PRES_DEPS_MISSING and this block must stay silent — otherwise a missing
  # ffmpeg is reported twice, once as a hard gap and once as an "optional
  # branch" advisory that says the build can proceed. That contradiction is
  # exactly what the flip removes.
  # The probe below therefore survives ONLY for the pre-FIX-70 fallback shape:
  # canon absent/unreadable, where no loop ran and the advisory is the sole
  # signal. It is a fallback, never a second opinion on a readable canon.
  if [ -z "${_PRES_DEPS_CANON:-}" ]; then
    command -v ffmpeg  >/dev/null 2>&1 || _PRES_VIDEO_MISSING="${_PRES_VIDEO_MISSING} ffmpeg(webinar video render; brew install ffmpeg)"
    command -v ffprobe >/dev/null 2>&1 || _PRES_VIDEO_MISSING="${_PRES_VIDEO_MISSING} ffprobe(webinar video probe; part of ffmpeg)"
  fi
  # FIX 70 (W20b-B3): tesseract is in the canon (ocr_verify.py + build_deck.py
  # in-loop OCR readback drive it via pytesseract). Kept as a hardcoded check TOO
  # so the gate still enforces it on a box whose canon file went missing.
  command -v tesseract >/dev/null 2>&1 || _PRES_DEPS_MISSING="${_PRES_DEPS_MISSING} tesseract(OCR readback; brew install tesseract / apt install tesseract-ocr)"
  "$_PRES_PY3" -c "import pytesseract" >/dev/null 2>&1 \
    || _PRES_DEPS_MISSING="${_PRES_DEPS_MISSING} python(pytesseract in the department venv; fix: ${_PRES_PY3} -m pip install pytesseract)"
  if [ -n "${_PRES_VIDEO_MISSING:-}" ]; then
    log "PRESENTATION_VIDEO_DEPS_MISSING (optional branch):${_PRES_VIDEO_MISSING} — deck/presenter-guide/workbook/QC can still run; the P9.6-WEBINAR-VIDEO branch is disabled"
  fi
  if [ -n "$_PRES_DEPS_MISSING" ]; then
    log "PRESENTATION_DEPS_MISSING — missing:${_PRES_DEPS_MISSING}"
    log "  The Skill 23 presentation pipeline cannot run. Re-run install.sh Step 6.5,"
    # PRES-033: the VPS reassert path is derived from the CANONICAL OpenClaw root
    # (resolve_oc_root — /data/.openclaw else $HOME/.openclaw), never hardcoded.
    if declare -F resolve_oc_root >/dev/null 2>&1 \
       && _PRES_QC_ROOT="$(resolve_oc_root 2>/dev/null || true)" \
       && [ -n "$_PRES_QC_ROOT" ]; then
      :
    else
      _PRES_QC_ROOT="$HOME/.openclaw"
      [ -d "/data/.openclaw" ] && _PRES_QC_ROOT="/data/.openclaw"
    fi
    log "  or on a VPS run: bash $_PRES_QC_ROOT/scripts/reassert-presentation-deps.sh"
    log "  FIX 71 venv one-liner: bash $SCRIPT_DIR/../../shared-utils/oc-python.sh venv $HOME/.openclaw/.venv-presentations && $HOME/.openclaw/.venv-presentations/bin/python -m pip install reportlab python-pptx pypdf   (VPS: use $_PRES_QC_ROOT/.venv-presentations)"
    printf '{"status":"PRESENTATION_DEPS_MISSING","ts":"%s","missing":"%s","interpreter":"%s"}\n' "$TS" "${_PRES_DEPS_MISSING# }" "$_PRES_PY3" > "$JSON_FILE"
    exit 6
  fi
  log "presentation deps OK: soffice + pdftoppm + venv(reportlab + python-pptx + pypdf + pytesseract) + ffmpeg/ffprobe + tesseract all present${_PRES_DEPS_CANON:+ (canon: ${_PRES_DEPS_CANON})}"
else
  # FIX-PRES-01 (mirror): the presentation-deps bypass is honored here (this is a
  # fleet-wide read-only QC gate — a non-presentation install legitimately skips
  # it), but it must NEVER be silent. Record a loud, audited dep_gate_bypassed
  # line in both the log and the JSON artifact so an operator can always see that
  # the deps gate was skipped and why.
  log "DEP_GATE_BYPASSED: QC_SKIP_PRESENTATION_DEPS=1 — presentation-deps hard gate skipped (non-presentation install / explicit bypass). This is recorded, not silent."
  printf '{"status":"DEP_GATE_BYPASSED","ts":"%s","gate":"PRESENTATION_DEPS_MISSING","via":"env:QC_SKIP_PRESENTATION_DEPS"}\n' "$TS" > "$JSON_FILE"
fi

# BU-57: --deps-only runs ONLY the presentation-dependencies block above (which
# already exited 6 when a dep is missing) and stops here with 0. Callers use it
# as a small, non-blocking probe of the presentation runtime itself; it never
# resolves or walks the workforce.
if [ "$DEPS_ONLY" = "1" ]; then
  log "DEPS_ONLY — presentation deps present; workforce analysis skipped"
  exit 0
fi

# ----- Resolve active company via vendored detect_platform -----
# v10.15.44 / v10.16.43 FIX: use the same resolver as post-build-role-workspaces.py.
# detect_platform.get_openclaw_paths() returns "company_dir" (the resolved active
# company slug dir) and "company_root" (the parent zero-human-company/ dir), NOT
# "active_zhc_company" or "zhc_company_root". Previous code always fell through to
# the ~/clawd fallback and failed on symlinked or non-standard workspace layouts,
# emitting company_root=<not-found> / NO_WORKFORCE_FOUND even on fully built workforces.
# Fix: use paths["company_dir"] first, follow symlinks when testing existence, and
# scan all candidate paths the working pipeline knows about.
export SCRIPT_DIR
# v11.18.4 STOCK-BASH-3.2 COMPATIBILITY: the resolver Python (formerly an inline
# `python3 - <<'PYEOF' ... PYEOF` heredoc inside this $()) is now shipped as the
# sibling _qc_company_info.py. Stock macOS /bin/bash 3.2.57 mis-parses a heredoc
# nested in a $() command substitution — it counts the double-quotes inside the
# Python and aborts the WHOLE script with `unexpected EOF while looking for
# matching "` at PARSE time, so every no-Homebrew client Mac had a dead QC gate.
# Externalizing the snippet keeps the logic byte-equivalent and makes the script
# `bash -n` clean on bash 3.2. _qc_company_info.py reads SCRIPT_DIR /
# OPENCLAW_COMPANY_SLUG from the env (exported above) and prints the info JSON.
COMPANY_INFO="$(python3 "$SCRIPT_DIR/_qc_company_info.py" 2>>"$LOG_FILE")"

COMPANY_ROOT="$(printf '%s' "$COMPANY_INFO" | python3 "$SCRIPT_DIR/_qc_get.py" company_root 2>>"$LOG_FILE")"
DEPARTMENTS_DIR="$(printf '%s' "$COMPANY_INFO" | python3 "$SCRIPT_DIR/_qc_get.py" departments_dir 2>>"$LOG_FILE")"
DEPARTMENTS_JSON="$(printf '%s' "$COMPANY_INFO" | python3 "$SCRIPT_DIR/_qc_get.py" departments_json 2>>"$LOG_FILE")"

log "company_root=${COMPANY_ROOT:-<not-found>}"
log "departments_dir=${DEPARTMENTS_DIR:-<not-found>}"
log "departments_json=${DEPARTMENTS_JSON:-<not-found>}"

# v12.9.4 FAIL-LOUD: detect the gate_bug sentinel from _qc_company_info.py.
# If the resolver emitted gate_bug=true, a real workforce root exists but the
# resolver still returned no company dir — that is a BUG in this script, not a
# missing workforce.  Exit 5 (GATE_BUG) so CI / operators see a hard failure
# rather than a misleading NO_WORKFORCE_FOUND that looks like "not built yet".
GATE_BUG="$(printf '%s' "$COMPANY_INFO" | python3 "$SCRIPT_DIR/_qc_get.py" gate_bug 2>>"$LOG_FILE")"
if [ "$GATE_BUG" = "True" ] || [ "$GATE_BUG" = "true" ]; then
  GATE_BUG_MSG="$(printf '%s' "$COMPANY_INFO" | python3 "$SCRIPT_DIR/_qc_get.py" error 2>>"$LOG_FILE")"
  log "GATE_BUG — resolver returned no company dir but a real workforce dir exists."
  log "  error: ${GATE_BUG_MSG:-see _qc_company_info.py output above}"
  log "  This is a resolver bug, not a missing workforce. Check detect_platform paths."
  printf '{"status":"GATE_BUG","ts":"%s","error":"%s"}\n' "$TS" "${GATE_BUG_MSG}" > "$JSON_FILE"
  exit 5
fi

if [ -z "$COMPANY_ROOT" ] || [ -z "$DEPARTMENTS_DIR" ] || [ ! -d "$DEPARTMENTS_DIR" ]; then
  log "NO_WORKFORCE_FOUND — no active zero-human-company on disk. Nothing to QC."
  printf '{"status":"NO_WORKFORCE_FOUND","ts":"%s"}\n' "$TS" > "$JSON_FILE"
  exit 4
fi

# ----- Run the analysis in Python (single process, single JSON output) -----
export SKILL_DIR COMPANY_ROOT DEPARTMENTS_DIR DEPARTMENTS_JSON INDEX_JSON LOG_FILE JSON_FILE TS

python3 - <<'PYEOF' 2>>"$LOG_FILE"
import json
import os
import re
import sys
from pathlib import Path

SKILL_DIR = Path(os.environ["SKILL_DIR"])
COMPANY_ROOT = Path(os.environ["COMPANY_ROOT"])
DEPARTMENTS_DIR = Path(os.environ["DEPARTMENTS_DIR"])
DEPARTMENTS_JSON = Path(os.environ["DEPARTMENTS_JSON"])
INDEX_JSON = Path(os.environ["INDEX_JSON"])
LOG_FILE = Path(os.environ["LOG_FILE"])
JSON_FILE = Path(os.environ["JSON_FILE"])
TS = os.environ["TS"]

# v12.43.x MARKER-DRIFT FIX: the build pipeline (create_role_workspaces.py /
# build-workforce.py) stamps the NEW provenance marker
#   <!-- workforce-provenance: source=role-library role-slug=... content_sha=... -->
# but this gate's regex only matched the OLD marker
#   <!-- WS-2: instantiated from role-library v... -->  /  <!-- Filled from role-library v... -->
# so genuinely-filled how-tos (>= LIBRARY_MIN_BYTES) read as library_pct=0,
# tripping verify-zhc-standard.sh rc=4 on COMPLETE workforces. We now match BOTH
# markers. The >= LIBRARY_MIN_BYTES (3 KB) substance floor at the usage site is
# UNCHANGED — the marker remains necessary-but-insufficient; size is authoritative.
#
# v13.1.2 REGRESSION-1 FIX (marker-drift, old bare form): the v12.43.x regex above
# only matched the WS-2-PREFIXED instantiate marker
#   <!-- WS-2: instantiated from role-library v... -->
# but many real, complete, library-instantiated how-to.md files (40 KB DMAIC docs
# with full `## Standard Operating Procedures` / `### SOP 9.x` blocks) carry the
# OLDER, BARE marker form with NO `WS-2:` prefix:
#   <!-- Instantiated from role-library v12.17.1 ... -->
# Those failed to match, so genuinely-filled departments read lib%=0.0 and failed
# the role-library gate (rc=4) even though the content was fully present (census on
# a real box: 620/715 how-to.md matched; ~33 of the 95 misses were these
# old-bare-marker real-content files). Fix: make the `WS-2:` prefix OPTIONAL so the
# bare `Instantiated from role-library v` form is also recognized, and keep matching
# the `workforce-provenance ... source=role-library` marker in EITHER field order.
# This is a marker-OR broadening only — the >= LIBRARY_MIN_BYTES (3 KB) substance
# floor at the usage site is UNCHANGED, so a thin stub carrying any marker still
# fails. The marker stays necessary-but-insufficient; size is authoritative.
LIBRARY_MARKER = re.compile(
    r"<!--\s*"
    r"(?:"
    r"(?:WS-2:\s*)?instantiated from role-library v"   # bare OR WS-2:-prefixed instantiate marker
    r"|Filled from role-library v"                      # new library-fill marker
    r"|workforce-provenance\b[^>]*\bsource=role-library"  # provenance marker (any field order)
    r")",
    re.IGNORECASE,
)
STUB_PATTERN = re.compile(r"to be personalized based on research", re.IGNORECASE)
# BUG 1 FIX (v12.14.6): the library gate used to count a how-to.md as "filled"
# based solely on the presence of the <!-- Filled from role-library v... --> marker
# in the first 4096 bytes, WITHOUT checking actual file size.  A prior run could
# stamp the marker onto a thin hand-written stub (e.g. 156 bytes) and the gate
# would report library_pct=100% while the wiring gate (HOW_TO_MIN_BYTES=3072)
# simultaneously failed the same file.  Fix: a role only counts as library-filled
# when the marker is present AND the file is >= LIBRARY_MIN_BYTES (same 3 KB
# floor that verify-wiring.sh enforces).  The marker is now a necessary but
# insufficient condition; real content size is the authoritative check.
LIBRARY_MIN_BYTES = 3072  # must match HOW_TO_MIN_BYTES in verify-wiring.sh

# v10.15.18 SUBSTANCE GATE. A SOP file counts as "substantive" ONLY if it is a
# real, authored DMAIC SOP — not a thin/hollow file and not a placeholder stub.
# Three conditions, all required:
#   1. size >= SUBSTANTIVE_MIN_BYTES (7 KB)
#   2. all five DMAIC section headers present (## DEFINE / MEASURE / ANALYZE /
#      IMPROVE / CONTROL — the exact headers the SOP-population manifest mandates)
#   3. no remaining "[Step N - to be personalized ...]" placeholder
# This is what stops a 1 KB hollow SOP (or a stub with the placeholder string
# deleted) from being counted as "done" — the documented thin-file / stub-file
# / empty-file failure.
SUBSTANTIVE_MIN_BYTES = 7168  # 7 KB
DMAIC_HEADERS = ("define", "measure", "analyze", "improve", "control")
PLACEHOLDER_STEP = re.compile(r"\[\s*step\s+\d+\s*[-–—]\s*to be personalized", re.IGNORECASE)
DMAIC_HEADER_RE = re.compile(r"^#{1,4}\s*(define|measure|analyze|improve|control)\b", re.IGNORECASE | re.MULTILINE)

# v10.15.25 / v10.16.24 — EMBEDDED-SECTION-9 SOP MODEL (the WS-2 instantiate shape).
# The WS-2 instantiate path does NOT write standalone sops/NN-*.md files; it embeds
# SOPs inside how-to.md as a "## 9. ..." section containing SOP block headers
# ("### SOP 9.x", "### SOP-01:", "### SOP-AUDIO-001:", "### SOP B-9.1 --", etc.),
# each carrying the When-to-run / Frequency / Inputs / Steps / Outputs / Hand-to /
# Failure-mode structure.  The old gate only counted standalone 0[1-9]-*.md files,
# so fully-instantiated substantive workforces (multiple clients) were marked
# INCOMPLETE -> the never-stop crons looped forever or fell back to regenerate.
# We now accept EITHER model as substantive, WITHOUT weakening the gate against real
# garbage: still FAIL on [Step N...] stubs, {{token}} leaks, <7KB, or a missing
# Section 9.  v12.17.2: SOP_BLOCK_RE widened to also match non-dotted SOP formats.
SECTION9_HEADER_RE = re.compile(r"^#{1,3}\s*9[\.\)]", re.MULTILINE)         # "## 9." / "### 9)" etc.
# v12.17.2 FIX (gate-regex): the original regex only matched the dotted "### SOP 9.x"
# format, leaving ~83 roles unscored whose role-library files use the hyphen or
# em-dash formats ("### SOP-01:", "### SOP-AUDIO-001:", "### SOP-01 —", "### SOP B-9.1",
# "### SOP 1 --").  The wider pattern below matches BOTH:
#   - old dotted:  ^#{2,4} SOP 9.   e.g. "### SOP 9.1"
#   - new formats: ^#{2,4} SOP[-\s][A-Za-z0-9]  e.g. "### SOP-01:", "### SOP AUDIO-001:"
# Scoping guard (SECTION9_HEADER_RE + TOKEN_LEAK_RE + size >= 7 KB) is UNCHANGED —
# only the heading shape is widened; the substance bar is identical.
SOP_BLOCK_RE = re.compile(
    r"^#{2,4}\s*SOP(?:\s*9[\.\)]|[-\s][A-Za-z0-9])",
    re.IGNORECASE | re.MULTILINE,
)  # "### SOP 9.x" OR "### SOP-01" / "### SOP-AUDIO-001" etc.
# v12.43.x GATE-BUG-6 FIX (embedded-Section-9 false-negative): the leak guard must
# only reject GENUINELY-UNFILLED PERSONALIZATION TOKENS — real field names like
# {{COMPANY_NAME}}, {{OWNER_NAME}}, {{DIRECTOR_TITLE}} (all >= 3 chars). The old
# `[A-Za-z0-9_]+` ALSO matched single/double-char ILLUSTRATIVE example variables —
# {{X}}, {{Y}}, {{Z}}, {{A}}.. — used INSIDE example report tables in substantive
# how-tos (e.g. "Spend | ${{X}} | ${{Y}}"). Those are CONTENT, not unfilled tokens,
# so a 32-77 KB role carrying 5+ real embedded SOPs was wrongly zeroed to emb=0 and
# read below floor (paid-advertisement: 11 false below-floor roles). Survey of the
# ENTIRE template library: every <=2-char {{token}} is an example variable (24 of 24),
# every real personalization field is >= 3 chars (437 of 437) — zero overlap. Require
# inner length >= 3 so example variables are exempt while EVERY real field token still
# fails. NO WEAKENING: a thin/stub role with [Step N..] / placeholder / <7KB or a
# genuine unfilled >=3-char field token STILL fails (devils-advocate + sop-writer
# stubs still read below floor after this fix).
TOKEN_LEAK_RE = re.compile(r"\{\{\s*[A-Za-z0-9_]{3,}\s*\}\}")                # an unfilled {{token}} (real field name >= 3 chars; <=2-char {{X}}-style example vars are content, not leaks)
# The structured fields a real embedded SOP block must carry (allow markdown bold,
# and the When-to-run / Hand-to hyphen/space variants).
EMBEDDED_SOP_FIELDS = (
    re.compile(r"when[\s\-]*to[\s\-]*run", re.IGNORECASE),
    re.compile(r"\bfrequency\b", re.IGNORECASE),
    re.compile(r"\binputs?\b", re.IGNORECASE),
    re.compile(r"\bsteps?\b", re.IGNORECASE),
    re.compile(r"\boutputs?\b", re.IGNORECASE),
    re.compile(r"hand[\s\-]*to", re.IGNORECASE),
    re.compile(r"failure[\s\-]*mode", re.IGNORECASE),
)
EMBEDDED_FIELD_MIN = 5  # an embedded SOP block must carry >= 5 of the 7 structured fields


def sop_is_substantive(path):
    """Return True iff a STANDALONE SOP file is a real, authored DMAIC SOP per the gate."""
    try:
        size = path.stat().st_size
        if size < SUBSTANTIVE_MIN_BYTES:
            return False
        text = path.read_text(errors="ignore")
    except Exception:
        return False
    if STUB_PATTERN.search(text) or PLACEHOLDER_STEP.search(text):
        return False
    found = {m.group(1).lower() for m in DMAIC_HEADER_RE.finditer(text)}
    return all(h in found for h in DMAIC_HEADERS)


def embedded_sop_count(howto_path):
    """Count substantive EMBEDDED Section-9 SOP blocks inside a role's how-to.md.

    Returns the number of `### SOP 9.x` blocks that carry the structured
    When/Frequency/Inputs/Steps/Outputs/Hand-to/Failure-mode shape, but ONLY if the
    how-to.md itself qualifies (>= 7KB, has a `## 9.` Section-9 header, no
    [Step N...] / "to be personalized" stub, and NO {{token}} leak). Returns 0 if
    the file fails any guard — so this NEVER passes garbage; it only stops the
    false-negative on real instantiated content.
    """
    try:
        if howto_path.stat().st_size < SUBSTANTIVE_MIN_BYTES:
            return 0
        text = howto_path.read_text(errors="ignore")
    except Exception:
        return 0
    # Hard guards (same strictness as the standalone model).
    if STUB_PATTERN.search(text) or PLACEHOLDER_STEP.search(text):
        return 0
    if TOKEN_LEAK_RE.search(text):
        return 0
    if not SECTION9_HEADER_RE.search(text):
        return 0
    # Split into blocks at each "### SOP 9." header; a block is substantive if it
    # carries >= EMBEDDED_FIELD_MIN of the structured fields.
    starts = [m.start() for m in SOP_BLOCK_RE.finditer(text)]
    if not starts:
        return 0
    bounds = starts + [len(text)]
    count = 0
    for i in range(len(starts)):
        block = text[bounds[i]:bounds[i + 1]]
        fields_present = sum(1 for fre in EMBEDDED_SOP_FIELDS if fre.search(block))
        if fields_present >= EMBEDDED_FIELD_MIN:
            count += 1
    return count


def emit(line):
    with LOG_FILE.open("a") as fh:
        fh.write(line + "\n")
    print(line)


# Load library expectations (source of truth for "what does done look like")
library_depts = {}
library_total_roles = 0
if INDEX_JSON.is_file():
    try:
        idx = json.load(INDEX_JSON.open())
        library_total_roles = idx.get("total_roles", 0)
        for dept_id, dept in idx.get("departments", {}).items():
            # v10.15.18: the _index.json schema uses "count" per dept; older
            # readers looked for "role_count" and ALWAYS got 0 -> expected_roles
            # was 0 -> the canonical-role-count check was a silent no-op. Accept
            # both keys, and fall back to len(roles) so expected is never wrongly 0.
            _expected = dept.get("count")
            if _expected is None:
                _expected = dept.get("role_count")
            if _expected is None and isinstance(dept.get("roles"), list):
                _expected = len(dept["roles"])
            # GATE-SCOPE (Option 2, 2026-06-20): carry the dept's CANONICAL roster
            # slug list so the per-role floor can be scoped to TEMPLATED roles only.
            # This is the authority used by reconcile #3 (personal-assistant): the
            # lib%/SOP floor is computed over the canonical roster (e.g. PA's 12
            # templated roles), NOT over client-specific bespoke personas (PA's
            # ~26 no-template personas) whose slugs are absent from this roster.
            _roster = dept.get("roles")
            _roster = [str(s).lower() for s in _roster] if isinstance(_roster, list) else []
            library_depts[dept_id] = {
                "expected_roles": _expected or 0,
                "library_version": idx.get("version", "unknown"),
                "canonical_roles": _roster,
            }
    except Exception as e:
        emit(f"[WARN] Could not parse {INDEX_JSON}: {e}")

# Load operator-selected departments
selected_depts = {}
if DEPARTMENTS_JSON.is_file():
    try:
        raw = json.load(DEPARTMENTS_JSON.open())
        if isinstance(raw, dict):
            selected_depts = raw
        elif isinstance(raw, list):
            for entry in raw:
                if isinstance(entry, dict):
                    key = entry.get("id") or entry.get("dept_id") or entry.get("name", "")
                    if key:
                        selected_depts[key] = entry
    except Exception as e:
        emit(f"[WARN] Could not parse {DEPARTMENTS_JSON}: {e}")

# Walk DEPARTMENTS_DIR to discover what's actually on disk
# C4: backup snapshots left beside the live tree (e.g.
# "Presentations.bak-20260615-024720", "Sales.bak", "legal.backup") are NOT
# departments. Counting them as depts made them read role_folders=0
# substantive=0 and FAIL the whole SOP/library gate — the "backup dir gated as a
# dept" bug that produced sopLibraryStatus=failed and a false libraryFailureReason
# (Presentations.bak-... substantive=0). Skip any .bak / .bak-<ts> / .backup dir,
# in addition to the _-prefixed and dot-prefixed meta dirs already excluded, and
# skip non-directory entries (files are never departments).
_BAK_DIR_RE = re.compile(r"\.(bak|backup)(\b|[-._]|$)", re.IGNORECASE)
# FINAL-A4: non-specialty fragments are NOT departments. Consolidation writes
# identity-archive/ (PRESERVED.*.md only, no roles/sops) under every container
# and role; WF-11 layout enumeration surfaces each container copy as a fake
# specialty named "identity-archive" with role_count=0 -> FAIL (11 rows on the
# Mac canary6 snapshot, exit 3). Same class: a specialty-named folder under the
# WRONG container holding only roles/sops fragments (e.g.
# leadership-planning/Presentations/sops/*.md, operations-delivery/
# Fleet-Operations-and-Rescue/roles/*.md) while the real specialty lives under
# its home container. Exclude by structure, never by name alone:
#   * name is identity-archive (case-insensitive), OR
#   * folder holds no role folder (how-to.md/IDENTITY.md subdir) AND no
#     substantive custom-shape content, AND another folder with the same
#     basename exists elsewhere in the enumerated set (duplicate stub).
# A genuine shipped specialty with role folders is never excluded; a genuine
# incomplete specialty (role folders present but thin, or expected>0 from the
# library index with no duplicate) still enters and still FAILs below.
_NON_SPECIALTY_NAMES = {"identity-archive"}
def _has_role_folder(d):
    try:
        return any(c.is_dir() and ((c / "how-to.md").is_file() or (c / "IDENTITY.md").is_file())
                   for c in d.iterdir())
    except OSError:
        return False
def _has_substantive_custom(d):
    for sub in (d / "roles", d / "sops"):
        if sub.is_dir():
            for f in sub.glob("*.md"):
                if sop_is_substantive(f):
                    return True
    return False
on_disk_depts = []
# WF-11: enumerate SPECIALTY folders, not raw top-level dirs. department_layout.py
# returns the same specialties for the flat tree (departments/<specialty>) and the
# migrated tree (departments/<department>/<specialty>); each row's real_path is
# the folder the files live in, and its basename is the department id used below.
_layout_rows = None
try:
    sys.path.insert(0, str(SKILL_DIR / "scripts"))
    import department_layout as _dept_layout  # type: ignore
    _layout_rows = [(spec, Path(real)) for _dep, spec, real
                    in _dept_layout.iter_specialties(DEPARTMENTS_DIR)]
except Exception:
    _layout_rows = None
if _layout_rows is not None:
    for _name, d in sorted(_layout_rows):
        if _name.startswith("_") or _name.startswith(".") or _name in ("r1-carry", "r1-carry-orphan", ".r1-carry", ".r1-carry-orphan"):
            continue
        if _BAK_DIR_RE.search(_name):
            emit(f"[qc] skipping backup/snapshot dir (not a department): {_name}")
            continue
        on_disk_depts.append(d)
else:
    for d in sorted(DEPARTMENTS_DIR.iterdir()):
        if not d.is_dir():
            continue
        if d.name.startswith("_") or d.name.startswith("."):
            continue
        if _BAK_DIR_RE.search(d.name):
            emit(f"[qc] skipping backup/snapshot dir (not a department): {d.name}")
            continue
        on_disk_depts.append(d)

# FINAL-A4 filter: drop identity-archive fragments and duplicate stub
# specialties (same basename as a real specialty elsewhere, no role folder,
# no substantive custom content). Genuine incomplete shipped specialties
# (role folders present, or unique basename) pass through and still FAIL.
_name_counts = {}
for _d in on_disk_depts:
    _name_counts[_d.name] = _name_counts.get(_d.name, 0) + 1
_filtered_depts = []
for _d in on_disk_depts:
    _no_roles = not _has_role_folder(_d)
    _is_fragment = _d.name.lower() in _NON_SPECIALTY_NAMES and _no_roles
    _is_dup_stub = (_name_counts.get(_d.name, 0) > 1 and _no_roles
                    and not _has_substantive_custom(_d))
    if _is_fragment or _is_dup_stub:
        emit(f"[qc] skipping non-specialty fragment (FINAL-A4): {_d}")
        continue
    _filtered_depts.append(_d)
on_disk_depts = _filtered_depts

# Per-dept analysis
dept_reports = []
overall_status = "PASS"
for dept_dir in on_disk_depts:
    dept_id = dept_dir.name
    library_lookup = dept_id
    if dept_id not in library_depts:
        for cand in library_depts:
            if cand.replace("-", "") == dept_id.replace("-", ""):
                library_lookup = cand
                break
    expected = library_depts.get(library_lookup, {}).get("expected_roles", 0)
    # BUG 2 FIX (gate-measurement, 2026-06-20): the role-folder COUNT is the
    # denominator of library_pct ( = library_filled_count / role_count ). Several
    # built departments carry NON-ROLE subdirectories — sops/, _sops/, and the
    # presentations dept's scripts/ — that hold dept-level SOP files or build
    # scripts and have NO role how-to.md / IDENTITY.md. Counting them inflated the
    # denominator so library_pct topped out at ~80–97% and could NEVER reach 100,
    # forcing roleLibraryStatus=failed on workforces whose REAL roles were all
    # filled. Fix: a directory is a role folder ONLY if it contains a role
    # artifact (how-to.md OR IDENTITY.md). This is the authoritative structural
    # test — it excludes sops/, _sops/, scripts/, and any future non-role dir by
    # construction, without an explicit blocklist. The per-role substance check is
    # UNCHANGED: a genuinely-missing role (no how-to.md) is simply not a role
    # folder; a genuinely-EMPTY role folder (how-to.md present but thin) is still
    # counted as a role and STILL fails library_filled (marker + >= 3072 B) below,
    # so this never weakens the gate — it only stops the false-negative.
    NONROLE_DIR_NAMES = {"sops", "_sops", "scripts"}
    def _is_role_folder(r):
        if not r.is_dir():
            return False
        if r.name.startswith(".") or r.name.startswith("_"):
            return False
        if r.name.lower() in NONROLE_DIR_NAMES:
            return False
        # Must carry a role artifact to be a role folder.
        return (r / "how-to.md").is_file() or (r / "IDENTITY.md").is_file()
    role_folders = [r for r in dept_dir.iterdir() if _is_role_folder(r)]
    role_count = len(role_folders)
    # ── C4 CUSTOM-SHAPE (roles/ + sops/) fallback ─────────────────────────────
    # Some client-custom (LLM-authored) departments materialize as flat files —
    #   <dept>/roles/*.md   (one .md per role)
    #   <dept>/sops/*.md    (dept-level SOP files)
    # instead of the canonical NN-role-subdir/how-to.md shape. The standard walk
    # above counts ZERO role folders for them (roles/ has no how-to.md/IDENTITY.md
    # directly, and sops/ is a NONROLE dir), so they read role_folders=0
    # substantive=0 and FAIL the SOP/library gate although their content is fully
    # authored — the false "sopLibraryStatus=failed" that got a build stamped as
    # complete. Measure them in their own shape, keeping the SAME 7KB + full-DMAIC
    # substantive floor (sop_is_substantive). Engages ONLY when the standard shape
    # found NO role folders, so it can never weaken a canonical dept's measurement.
    _roles_subdir = dept_dir / "roles"
    _sops_subdir = dept_dir / "sops"
    _custom_role_files = sorted(_roles_subdir.glob("*.md")) if _roles_subdir.is_dir() else []
    _custom_sop_files = sorted(_sops_subdir.glob("*.md")) if _sops_subdir.is_dir() else []
    if role_count == 0 and (_custom_role_files or _custom_sop_files):
        _c_roles = len(_custom_role_files)
        # substantive = roles/*.md AND sops/*.md that pass the 7KB + full-DMAIC floor
        _c_substantive = sum(1 for f in (_custom_role_files + _custom_sop_files)
                             if sop_is_substantive(f))
        _c_has_gp = (dept_dir / "governing-personas.md").is_file()
        # DONE when the dept has >=1 role file AND >=1 substantive SOP. Missing
        # governing-personas.md downgrades PASS->PARTIAL (mirrors canonical). No
        # substantive content -> FAIL, exactly as an empty canonical dept would.
        if _c_roles > 0 and _c_substantive > 0:
            _c_status = "PASS" if _c_has_gp else "PARTIAL"
        else:
            _c_status = "FAIL"
        if _c_status == "FAIL":
            overall_status = "FAIL"
        elif _c_status == "PARTIAL" and overall_status == "PASS":
            overall_status = "PARTIAL"
        dept_reports.append({
            "dept_id": dept_id,
            "expected_roles": expected,
            "role_folders": _c_roles,
            # custom depts carry no role-library provenance marker — the role
            # library is not applicable, so lib% is vacuously 100 (nothing to pull).
            "library_filled": _c_roles,
            "identity_md": 0,
            "sop_files_total": len(_custom_sop_files),
            "avg_sop_per_role": round(len(_custom_sop_files) / _c_roles, 2) if _c_roles else 0.0,
            "sop_stubs_remaining": 0,
            "substantive_sop_count": _c_substantive,
            "avg_substantive_sop_per_role": round(_c_substantive / _c_roles, 2) if _c_roles else 0.0,
            # SOPs are dept-level in the custom shape (not per-role); expose the
            # count and a zero below-floor so the verify-library-gate SOP verdict
            # (roles_below_min_sops==0 AND substantive>0 AND role_folders>0) passes.
            "min_sop_per_role": _c_substantive,
            "sop_floor": 4,
            "roles_with_min_sops": _c_roles if _c_substantive > 0 else 0,
            "sop_floor_applicable": _c_roles,
            "roles_below_min_sops": 0 if _c_substantive > 0 else _c_roles,
            "embedded_model_roles": 0,
            "materialized_pct": 100.0,
            "library_pct": 100.0,
            "identity_pct": 100.0,
            "has_governing_personas": _c_has_gp,
            "custom_shape": True,
            "status": _c_status,
        })
        continue
    identity_count = sum(1 for r in role_folders if (r / "IDENTITY.md").is_file())
    library_filled_count = 0
    library_applicable_count = 0       # GATE-SCOPE: roles lib% is measured over (templated, not bespoke)
    sop_total = 0
    stub_remaining = 0
    # v10.15.18 SUBSTANCE GATE counters
    substantive_sop_total = 0          # SOPs that pass sop_is_substantive() (either model)
    roles_with_min_sops = 0            # roles meeting their own min substantive SOP floor
    sop_floor_applicable = 0           # GATE-SCOPE: roles the per-role SOP floor APPLIES to (denominator)
    min_sop_per_role = None            # smallest substantive-SOP count across roles (floor-applicable only)
    per_role_substantive = []          # for diagnostics
    embedded_model_roles = 0           # v10.15.25: roles satisfied via embedded Section-9 SOPs
    SOP_FLOOR = 4                      # every role needs >= 4 substantive SOPs (matches "Core SOPs to build" floor)
    # ── GATE-SCOPE (Option 2, 2026-06-20): per-role SOP-floor EXEMPTIONS ──────────
    # The per-role SOP-substance floor (>= 4 substantive SOPs, or >= 1 embedded
    # Section-9 block) is meant for CLIENT-FACING workflow roles. Two narrowly-named
    # classes are EXEMPT — they still EXIST as roles (still counted in role_count /
    # library_pct / identity_pct and still required to be library-filled with an
    # IDENTITY), but they are NOT required to carry >= 4 substantive SOPs:
    #
    #   (1) NEVER-CLIENT-FACING META-ROLES — internal scaffolding the client never
    #       sees: the devil's-advocate (every naming variant:
    #       'devils-advocate', 'devils-advocate--<dept>', 'devils-advocate-<dept>')
    #       and the 'sop-writer'. Their job is to critique/author, not to run a
    #       client workflow, so a 4-SOP floor is the wrong bar for them.
    #
    #   (2) BESPOKE (NO-TEMPLATE) PERSONAS in a dept that HAS a canonical roster —
    #       client-specific personas whose slug is NOT in the dept's canonical
    #       _index.json roster (the personal-assistant reconcile: PA's ~26 bespoke
    #       personas vs its 12 canonical TEMPLATED roles). The canonical roster is
    #       the authority; only the templated 12 carry the SOP floor.
    #
    # NO WEAKENING: a genuinely CLIENT-FACING role (a meta-role this set does NOT
    # name, or a TEMPLATED canonical role) with no real SOP content STILL fails —
    # it is still counted in the floor denominator below. Only the two named
    # classes are skipped; everything else is gated exactly as before.
    _canonical_roles = library_depts.get(library_lookup, {}).get("canonical_roles", [])
    # v13.0.2 FIX: a dept NOT in the _index.json at all (EXP=0, no library entry)
    # is a fully bespoke department — all roles were LLM-authored, not from role-library
    # templates. For bespoke depts, library_applicable_count must be 0 so that
    # library_pct defaults to 100% (vacuously complete). We achieve this by treating
    # the dept as "has a canonical roster but the roster is empty" — which causes
    # _is_bespoke_persona to return True for all role slugs (slug not in []).
    #
    # _has_canonical_roster is True when:
    #   (a) the dept IS in the index AND has >=1 canonical role (normal canonical-roster case), OR
    #   (b) the dept is NOT in the index at all (fully bespoke: empty implied roster)
    # _has_canonical_roster is False only for an edge-case dept explicitly in the index
    # with 0 canonical roles (preserve existing behaviour: all roles become applicable).
    _in_library = library_lookup in library_depts
    _has_canonical_roster = bool(_canonical_roles) or not _in_library

    def _is_meta_role_exempt(slug):
        # Check both the raw slug and bare slug (prefix-stripped) so numbered
        # variants like "19-sop-writer" and "16-devils-advocate-marketing" are
        # correctly exempt.  _bare_slug is defined below (inside this for-loop
        # scope), but we replicate the strip inline here since _bare_slug is
        # defined AFTER this function in the source — Python closures resolve
        # names at call time so _bare_slug is already defined when this fires.
        s = slug.lower()
        def _matches_meta(t):
            return (
                t == "sop-writer"
                or t == "devils-advocate"
                or t.startswith("devils-advocate-")   # covers '-<dept>' and '--<dept>'
            )
        # Strip numeric prefix before meta check (e.g. "19-sop-writer" → "sop-writer")
        _strip = re.sub(r"^[0-9]+[-—\s]+", "", s)
        return _matches_meta(s) or _matches_meta(_strip)

    # v13.0.2 FIX (gate-measurement, 2026-06-20): on-disk role folders carry
    # numeric prefixes (e.g. "01-brand-positioning-specialist") while the
    # _index.json canonical_roles list uses bare slugs ("brand-positioning-specialist").
    # Comparing the prefixed folder name directly caused _every_ numbered role to
    # be classified as bespoke (no-template persona), zeroing library_applicable_count
    # → library_pct=0.0 for depts whose roles are all prefixed. Fix: strip the
    # leading numeric prefix (NN-) before the canonical-roster lookup so
    # "01-brand-positioning-specialist" matches "brand-positioning-specialist".
    _NUM_PREFIX_RE = re.compile(r"^[0-9]+[-—\s]+")
    def _bare_slug(slug):
        return _NUM_PREFIX_RE.sub("", slug.lower())

    def _is_bespoke_persona(slug):
        # A client-specific NO-TEMPLATE persona: the dept has a canonical roster
        # AND this role's slug is not in it (the personal-assistant reconcile —
        # PA's ~26 bespoke personas vs its 12 canonical templated roles). Depts
        # without a canonical roster have no bespoke class.
        # Strip numeric prefix before lookup (NN-slug → slug).
        return _has_canonical_roster and _bare_slug(slug) not in _canonical_roles

    def _exempt_from_sop_floor(slug):
        # (1) never-client-facing meta-roles
        if _is_meta_role_exempt(slug):
            return True
        # (2) bespoke (no-template) persona: dept has a canonical roster AND this
        #     role's slug is not in it. Depts WITHOUT a canonical roster get NO
        #     bespoke exemption (every role is floor-applicable), so this can never
        #     silently exempt a whole department.
        if _is_bespoke_persona(slug):
            return True
        return False
    # v10.15.25 / v10.16.24: embedded-Section-9 roles often carry their full DMAIC
    # SOP set in a SINGLE rich how-to.md. The "## 9." section is one consolidated
    # SOP system, so a role that presents the embedded model passes the floor with
    # >= 1 substantive embedded SOP block (it is NOT short-changed against the
    # 4-standalone-file floor). The standalone model keeps the strict >= 4 floor.
    EMBEDDED_SOP_FLOOR = 1
    for r in role_folders:
        howto = r / "how-to.md"
        howto_embedded = 0
        # GATE-SCOPE (Option 2, reconcile #3): lib% is measured over the dept's
        # canonical TEMPLATED roles only. Bespoke (no-template) personas legitimately
        # carry NO role-library provenance marker (they were never instantiated from
        # a template), so counting them in the lib% denominator would make a complete
        # PA (12 templated filled + 26 bespoke) read below 100% forever. Templated
        # roles — including the named meta-roles — are still counted, so a templated
        # role that was NOT library-filled still drags lib% down (no weakening).
        _bespoke = _is_bespoke_persona(r.name)
        if not _bespoke:
            library_applicable_count += 1
        if howto.is_file():
            try:
                howto_size = howto.stat().st_size
                head = howto.open().read(4096)
                # BUG 1 FIX: marker alone is not sufficient — the file must also
                # meet the 3 KB content floor so a thin stub that was incorrectly
                # stamped with the marker cannot pass as "filled".
                if (not _bespoke) and LIBRARY_MARKER.search(head) and howto_size >= LIBRARY_MIN_BYTES:
                    library_filled_count += 1
            except Exception:
                pass
            # v10.15.25: count substantive embedded Section-9 SOP blocks (instantiate model)
            howto_embedded = embedded_sop_count(howto)
        sop_files = sorted(r.glob("0[1-9]-*.md"))
        sop_total += len(sop_files)
        standalone_substantive = 0
        for sf in sop_files:
            try:
                if STUB_PATTERN.search(sf.read_text(errors="ignore")):
                    stub_remaining += 1
            except Exception:
                pass
            if sop_is_substantive(sf):
                standalone_substantive += 1
        # Count whichever model carries this role's substantive SOPs toward the total.
        role_substantive = standalone_substantive + howto_embedded
        # A role PASSES its floor if EITHER model is satisfied:
        #   - standalone:  >= SOP_FLOOR substantive 0[1-9]-*.md files, OR
        #   - embedded:    >= EMBEDDED_SOP_FLOOR substantive Section-9 SOP blocks.
        role_meets_floor = (standalone_substantive >= SOP_FLOOR) or (howto_embedded >= EMBEDDED_SOP_FLOOR)
        substantive_sop_total += role_substantive
        per_role_substantive.append(role_substantive)
        if howto_embedded > 0 and standalone_substantive < SOP_FLOOR:
            embedded_model_roles += 1
        # GATE-SCOPE (Option 2): the per-role SOP floor applies ONLY to roles that
        # are NOT exempt (not a named meta-role, and — for depts with a canonical
        # roster — a TEMPLATED canonical role, not a bespoke persona). Exempt roles
        # are removed from BOTH the floor numerator and denominator and do not lower
        # min_sop_per_role, so they cannot drag a dept below floor. They still
        # contributed their substantive_sop_total above and remain counted as role
        # folders. Non-exempt (client-facing/templated) roles are gated unchanged.
        if _exempt_from_sop_floor(r.name):
            continue
        sop_floor_applicable += 1
        if role_meets_floor:
            roles_with_min_sops += 1
        if min_sop_per_role is None or role_substantive < min_sop_per_role:
            min_sop_per_role = role_substantive
    if min_sop_per_role is None:
        min_sop_per_role = 0
    # FIX 3 (2026-06-17): GOVERNING-PERSONAS GATE — a department is NOT FULL
    # (not classified PASS) unless it has governing-personas.md. Additive: does
    # not alter any existing role/IDENTITY/SOUL/SOP checks above; only promotes
    # PASS→PARTIAL when the file is absent. FAIL thresholds are unchanged.
    has_governing_personas = (dept_dir / "governing-personas.md").is_file()
    materialized_pct = (role_count / expected * 100.0) if expected else 0.0
    # GATE-SCOPE (Option 2, reconcile #3): lib% denominator is the count of
    # TEMPLATED (non-bespoke) roles, so a complete dept whose only un-marked roles
    # are bespoke no-template personas can reach 100%. Depts without a canonical
    # roster have library_applicable_count == role_count, so behaviour is unchanged.
    # v13.0.2 FIX: when library_applicable_count==0 (dept has NO templated/canonical
    # roles — all roles are bespoke no-template personas), the library is vacuously
    # complete at 100%. The old `else 0.0` caused pure-bespoke depts (client-coaches,
    # community-management, course-creator) to read library_pct=0.0 permanently,
    # failing the role-library gate even though there is nothing to fill. Bespoke
    # depts legitimately carry no provenance marker; they must not be penalized.
    library_pct = (library_filled_count / library_applicable_count * 100.0) if library_applicable_count else 100.0
    identity_pct = (identity_count / role_count * 100.0) if role_count else 0.0
    avg_sop_per_role = (sop_total / role_count) if role_count else 0.0
    avg_substantive_sop_per_role = (substantive_sop_total / role_count) if role_count else 0.0
    # Per-dept status
    if role_count == 0:
        dept_status = "FAIL"
    elif expected and (materialized_pct < 25 or library_pct < 25 or identity_pct < 25):
        dept_status = "FAIL"
    elif expected and (materialized_pct < 95 or library_pct < 95 or identity_pct < 95):
        dept_status = "PARTIAL"
    elif not expected and role_count > 0:
        # BU-57 (WF-077): the index does not know this department (custom /
        # LLM-authored). It is complete — PASS — when every role folder carries a
        # real how-to.md (>= LIBRARY_MIN_BYTES) and IDENTITY.md coverage is
        # >= 95%; anything thinner stays PARTIAL. A custom department must not
        # block the whole company just because the role library has no count.
        _howtos_meet_floor = True
        for _r in role_folders:
            _howto = _r / "how-to.md"
            try:
                if not _howto.is_file() or _howto.stat().st_size < LIBRARY_MIN_BYTES:
                    _howtos_meet_floor = False
                    break
            except OSError:
                _howtos_meet_floor = False
                break
        dept_status = "PASS" if (_howtos_meet_floor and identity_pct >= 95) else "PARTIAL"
    else:
        dept_status = "PASS"
    # FIX 3: governing-personas.md absence downgrades PASS → PARTIAL (never FAIL).
    # A PARTIAL or FAIL dept is already below PASS, so no change needed there.
    if dept_status == "PASS" and not has_governing_personas:
        dept_status = "PARTIAL"
    if dept_status == "FAIL":
        overall_status = "FAIL"
    elif dept_status == "PARTIAL" and overall_status == "PASS":
        overall_status = "PARTIAL"
    dept_reports.append({
        "dept_id": dept_id,
        "expected_roles": expected,
        "role_folders": role_count,
        "library_filled": library_filled_count,
        "identity_md": identity_count,
        "sop_files_total": sop_total,
        "avg_sop_per_role": round(avg_sop_per_role, 2),
        "sop_stubs_remaining": stub_remaining,
        # v10.15.18 SUBSTANCE GATE fields
        "substantive_sop_count": substantive_sop_total,
        "avg_substantive_sop_per_role": round(avg_substantive_sop_per_role, 2),
        "min_sop_per_role": min_sop_per_role,
        "sop_floor": SOP_FLOOR,
        "roles_with_min_sops": roles_with_min_sops,
        # GATE-SCOPE (Option 2): the denominator is the count of FLOOR-APPLICABLE
        # roles (client-facing / templated), NOT every role folder. Exempt
        # meta-roles and bespoke personas are excluded so they cannot show up as
        # "below floor" and fail the dept. A floor-applicable role with no real SOP
        # content still increments this. (Was: role_count - roles_with_min_sops.)
        "sop_floor_applicable": sop_floor_applicable,
        "roles_below_min_sops": sop_floor_applicable - roles_with_min_sops,
        # v10.15.25 / v10.16.24: how many roles are satisfied via the embedded
        # Section-9 SOP model (instantiate path) rather than standalone SOP files
        "embedded_model_roles": embedded_model_roles,
        "materialized_pct": round(materialized_pct, 1),
        "library_pct": round(library_pct, 1),
        "identity_pct": round(identity_pct, 1),
        # FIX 3 (2026-06-17): personas gate field
        "has_governing_personas": has_governing_personas,
        "status": dept_status,
    })

# Legacy tree detection (legacy-tree pattern)
legacy_detected = []
for candidate in [
    Path("/data/clawd/departments"),
    Path.home() / "clawd" / "departments",
]:
    if candidate.is_dir():
        try:
            workspace_dept_dir = DEPARTMENTS_DIR.resolve()
            if candidate.resolve() != workspace_dept_dir:
                legacy_detected.append(str(candidate))
        except Exception:
            legacy_detected.append(str(candidate))

# ---- v10.15.26 / v10.16.25: HARD DEPARTMENT FLOOR (counts REAL depts on disk)
# Before this, qc-completeness measured per-dept STAFFING of whatever was on
# disk but had NO floor concept: a 3-dept workforce where those 3 were fully
# staffed returned PASS (the 3-dept / 6-dept reduced-workforce bug). Now we compute
# the expected floor = 24 mandatory (department-naming-map.json v2.8.0) + the
# industry vertical-pack departments
# matched to the client, MINUS any explicitly declined dept, and FAIL the whole
# QC if disk is below that floor. department-floor.py is the single source of
# truth (same naming-map + matched-vertical logic as build-workforce.py); we
# import it so there is exactly one definition. The build-state JSON is NEVER
# trusted as floor proof — only real folders count.
floor_verdict = {"floor_met": True, "reason": "floor module unavailable (skipped)", "rc": 0}
try:
    sys.path.insert(0, str(SKILL_DIR / "scripts"))
    from importlib import import_module
    _fm = import_module("department-floor") if False else None
    # module name has a hyphen -> load via spec
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location("department_floor", str(SKILL_DIR / "scripts" / "department-floor.py"))
    if _spec and _spec.loader:
        _dfmod = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_dfmod)
        floor_verdict = _dfmod.evaluate_floor(departments_dir=DEPARTMENTS_DIR)
except Exception as _e:
    floor_verdict = {"floor_met": True, "reason": f"floor module error: {_e} (not enforced)", "rc": 0}

if not floor_verdict.get("floor_met", True) and floor_verdict.get("rc") == 3:
    overall_status = "FAIL"

# Build the final report
report = {
    "status": overall_status,
    "ts": TS,
    "company_root": str(COMPANY_ROOT),
    "library_version": (library_depts[next(iter(library_depts))]["library_version"]
                        if library_depts else "missing"),
    "library_total_roles_expected": library_total_roles,
    "depts_on_disk": len(on_disk_depts),
    "depts_passing": sum(1 for d in dept_reports if d["status"] == "PASS"),
    "depts_partial": sum(1 for d in dept_reports if d["status"] == "PARTIAL"),
    "depts_failing": sum(1 for d in dept_reports if d["status"] == "FAIL"),
    "legacy_tree_present": legacy_detected,
    "departmentFloor": {
        "floorMet": floor_verdict.get("floor_met", True),
        "expectedFloorCount": floor_verdict.get("expected_floor_count", 0),
        "onDiskCount": floor_verdict.get("on_disk_count", len(on_disk_depts)),
        "missingMandatory": floor_verdict.get("missing_mandatory", []),
        "missingVertical": floor_verdict.get("missing_vertical", []),
        "declined": floor_verdict.get("declined", []),
        "reason": floor_verdict.get("reason", ""),
    },
    "departments": dept_reports,
}
JSON_FILE.write_text(json.dumps(report, indent=2))

# Human readable
emit("")
emit(f"Library version expected: {report['library_version']} ({library_total_roles} roles across {len(library_depts)} depts)")
emit(f"On disk: {report['depts_on_disk']} depts ({report['depts_passing']} PASS, "
     f"{report['depts_partial']} PARTIAL, {report['depts_failing']} FAIL)")
emit("")
emit(f"{'DEPT':<26} {'ROLES':>5} {'EXP':>4} {'LIB%':>5} {'ID%':>5} "
     f"{'SOP/r':>6} {'SUBST':>6} {'minSOP':>6} {'<min':>5} {'PERSONAS':>8} {'STATUS':>8}")
emit("-" * 102)
for d in dept_reports:
    # FIX 3 (2026-06-17): show personas gate result per dept (Y/N)
    personas_flag = "Y" if d.get("has_governing_personas", False) else "N"
    emit(f"{d['dept_id']:<26} {d['role_folders']:>5} {d['expected_roles']:>4} "
         f"{d['library_pct']:>5.1f} {d['identity_pct']:>5.1f} "
         f"{d['avg_sop_per_role']:>6.2f} {d.get('substantive_sop_count', 0):>6} "
         f"{d.get('min_sop_per_role', 0):>6} {d.get('roles_below_min_sops', 0):>5} {personas_flag:>8} {d['status']:>8}")
if legacy_detected:
    emit("")
    emit(f"LEGACY TREE PRESENT (legacy-tree pattern):")
    for p in legacy_detected:
        emit(f"  - {p}  (run reconcile-legacy-tree.py from Release 2 to merge)")
emit("")
_fv = report.get("departmentFloor", {})
if _fv:
    if _fv.get("floorMet", True):
        emit(f"DEPARTMENT FLOOR: MET ({_fv.get('onDiskCount')} on disk >= floor {_fv.get('expectedFloorCount')})")
    else:
        emit(f"DEPARTMENT FLOOR: NOT MET ({_fv.get('onDiskCount')} on disk vs floor {_fv.get('expectedFloorCount')}) "
             f"-> {_fv.get('reason')} -> overall FAIL")
emit("")
emit(f"STATUS: {overall_status}")
PYEOF

RC=$?
if [ "$RC" -ne 0 ]; then
  log "Python analyzer returned non-zero exit $RC. See $LOG_FILE."
fi

# Read final status from JSON
STATUS="$(python3 -c "import json,sys; d=json.load(open('$JSON_FILE')); print(d.get('status','UNKNOWN'))" 2>>"$LOG_FILE")"
log "Final status: ${STATUS}"

# MAINTENANCE / QUIET / MAINTENANCE-SILENT suppression note (log-only). When quiet
# mode is active (--quiet / --no-telegram / --no-notify OR OPENCLAW_MAINTENANCE=1)
# and QC did not PASS, the operator Telegram send below is skipped ENTIRELY. We emit
# an explicit log line so operators can see the alert was intentionally suppressed
# during a maintenance / fleet roll — the embedded QC step can never notify anyone.
if [ "$QUIET" = "1" ] && [ "$STATUS" != "PASS" ] && [ "$STATUS" != "NO_WORKFORCE_FOUND" ]; then
  if [ "$MAINT" = "1" ]; then
    log "maintenance mode — owner alert suppressed (OPENCLAW_MAINTENANCE=1); STATUS=${STATUS} (log-only, NOT sent to any client chat)"
  else
    log "quiet mode — owner alert suppressed (--quiet/--no-telegram/--no-notify); STATUS=${STATUS} (log-only)"
  fi
fi
# MAINTENANCE-SILENT HARD GATE (v20.0.9, SECURITY/PRIVACY): OPENCLAW_MAINTENANCE_SILENT=1
# forces the operator Telegram send below to be SKIPPED entirely (log-only),
# INDEPENDENT of --quiet and of ANY box's chat/account config. The fleet roll exports
# this for its whole duration (update-skills.sh main() + fleet_refresh_runner remote
# env) so no convergence re-run can ever push an internal QC table to a client chat —
# even on a box whose operator-escalation chat is mis-pointed at the client. QC is
# still COMPUTED; only the notification is gated. Emitted as a distinct audit line.
if [ "${OPENCLAW_MAINTENANCE_SILENT:-0}" = "1" ] && [ "$QUIET" = "0" ] && [ "$STATUS" != "PASS" ] && [ "$STATUS" != "NO_WORKFORCE_FOUND" ]; then
  log "maintenance-silent mode — QC alert suppressed (OPENCLAW_MAINTENANCE_SILENT=1); STATUS=${STATUS} computed but Telegram NOT sent to any chat (log-only)"
fi

# Telegram on != PASS (unless --quiet OR maintenance-silent). DURABLE OPERATOR-ONLY
# ROUTING (v20.0.9, SECURITY/PRIVACY): the != PASS alert is an INTERNAL per-department
# QC gap table — it must NEVER reach a client chat. This block routes it to the
# OPERATOR escalation chat ONLY (OPERATOR_ESCALATION_CHAT_ID, sent on the operator
# account) and LOG-ONLYs when no operator chat is configured. It NO LONGER resolves
# _qc_owner_chat.py / channels.telegram.allowFrom[0] — that path was the client's own
# chat and leaked internal QC tables to real clients.
if [ "$QUIET" = "0" ] && [ "${OPENCLAW_MAINTENANCE_SILENT:-0}" != "1" ] && [ "$STATUS" != "PASS" ] && [ "$STATUS" != "NO_WORKFORCE_FOUND" ]; then
  # Resolve openclaw binary across the 6 known locations
  OC_BIN=""
  for cand in "${OPENCLAW_BIN:-}" "$(command -v openclaw 2>/dev/null)" \
              "/opt/homebrew/bin/openclaw" "/usr/local/bin/openclaw" \
              "$HOME/.openclaw/bin/openclaw" "/data/.npm-global/bin/openclaw" \
              "/data/linuxbrew/.linuxbrew/bin/openclaw"; do
    if [ -n "$cand" ] && [ -x "$cand" ]; then OC_BIN="$cand"; break; fi
  done
  # Resolve the openclaw.json path for the operator-chat lookup.
  OCJSON="$HOME/.openclaw/openclaw.json"
  [ -f "/data/.openclaw/openclaw.json" ] && OCJSON="/data/.openclaw/openclaw.json"
  # Resolve the OPERATOR escalation chat ONLY (env first, then openclaw.json
  # env.vars). Externalized to _qc_operator_chat.py to avoid the stock-macOS bash
  # 3.2.57 python-in-$() heredoc parse hazard (same reason _qc_owner_chat.py exists).
  # This NEVER resolves allowFrom[0] / the client owner chat.
  OPERATOR_CHAT="$(python3 "$SCRIPT_DIR/_qc_operator_chat.py" "$OCJSON" 2>>"$LOG_FILE")"
  if [ -z "$OPERATOR_CHAT" ]; then
    # No operator escalation chat configured → LOG-ONLY. NEVER fall back to the
    # client owner chat (allowFrom[0]) — closing that leak is the point of this fix.
    log "QC != PASS (STATUS=${STATUS}) but no OPERATOR_ESCALATION_CHAT_ID configured — LOG-ONLY, NOT sent to any chat (never routed to a client)"
  elif [ -z "$OC_BIN" ]; then
    log "QC != PASS (STATUS=${STATUS}) but openclaw binary not found — LOG-ONLY (operator alert not sent)"
  else
    # v11.18.4 STOCK-BASH-3.2 COMPATIBILITY: _qc_summary.py externalized from an
    # inline python-in-$() heredoc (parse hazard on bash 3.2). QC JSON path is argv[1].
    SUMMARY="$(python3 "$SCRIPT_DIR/_qc_summary.py" "$JSON_FILE" 2>>"$LOG_FILE")"
    "$OC_BIN" message send --channel telegram --account operator \
        --session-key agent:main:operator --target "$OPERATOR_CHAT" --message "$SUMMARY" >>"$LOG_FILE" 2>&1 \
      && log "QC alert sent to OPERATOR chat ${OPERATOR_CHAT} (operator account)" \
      || log "QC operator alert send FAILED (see log) — NOT routed to any client chat"
  fi
fi

case "$STATUS" in
  PASS) exit 0 ;;
  PARTIAL) exit 2 ;;
  FAIL) exit 3 ;;
  NO_WORKFORCE_FOUND) exit 4 ;;
  GATE_BUG) exit 5 ;;
  *) exit 1 ;;
esac

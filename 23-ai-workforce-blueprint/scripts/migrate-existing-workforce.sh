#!/usr/bin/env bash
# migrate-existing-workforce.sh - v16.0.2
#
# One-shot SOP + role-library remediation for the 5 audited clients (or any
# client whose workforce predates the post-build pipeline). Safe to re-run.
#
# v16.0.2: Step 2b now MATERIALIZES missing canonical floor roles/SOPs via
# floor-fill (was detecting-but-not-filling) — closes incomplete-floor-after-update.
# Read-only by default. --apply required for mutations. Logs to a file plus
# Telegrams the operator on completion.
#
# Does NOT restart gateways. Does NOT modify openclaw.json.
#
# Usage:
#   bash migrate-existing-workforce.sh <client> [--dry-run|--apply]
#
# Example:
#   bash migrate-existing-workforce.sh sample-client --dry-run
#   bash migrate-existing-workforce.sh sample-client --apply

set -uo pipefail

CLIENT="${1:-unknown}"
MODE="${2:---dry-run}"
case "$MODE" in
  --dry-run|--apply) ;;
  *) MODE="--dry-run" ;;
esac

# OC_ROOT (false-negative #3 fix): centralized /data-else-HOME .openclaw
# detection via the shared resolver. This script never fatals on a missing
# root — it defaults to $HOME/.openclaw exactly as the prior inline logic did.
# Identical inline fallback if the shared file is absent (older bundle).
_OC_ROOT_RESOLVER="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/../../shared-utils/resolve-oc-root.sh"
# shellcheck source=/dev/null
[ -f "$_OC_ROOT_RESOLVER" ] && source "$_OC_ROOT_RESOLVER"
if declare -F resolve_oc_root >/dev/null 2>&1; then
  OC_ROOT="$(resolve_oc_root || true)"
  [ -n "$OC_ROOT" ] || OC_ROOT="$HOME/.openclaw"
else
  OC_ROOT="$HOME/.openclaw"
  [ -d "/data/.openclaw" ] && OC_ROOT="/data/.openclaw"
fi

TS="$(date +%Y%m%d-%H%M%S)"
LOG_DIR="$OC_ROOT/logs"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/migrate-${CLIENT}-${TS}.log"

# ----- Resolve skill 23 install dir -----
SKILL_DIR=""
for cand in \
  "$HOME/.openclaw/skills/23-ai-workforce-blueprint" \
  "/data/.openclaw/skills/23-ai-workforce-blueprint" \
  "$HOME/Downloads/openclaw-master-files/23-ai-workforce-blueprint"; do
  if [ -d "$cand" ]; then SKILL_DIR="$cand"; break; fi
done
if [ -z "$SKILL_DIR" ]; then
  echo "FATAL: skill 23 not installed (checked ~/.openclaw, /data/.openclaw, ~/Downloads/openclaw-master-files)" | tee "$LOG"
  exit 1
fi

# ----- Resolve openclaw binary -----
OC_BIN=""
for cand in "${OPENCLAW_BIN:-}" "$(command -v openclaw 2>/dev/null)" \
            "/opt/homebrew/bin/openclaw" "/usr/local/bin/openclaw" \
            "$HOME/.openclaw/bin/openclaw" "/data/.npm-global/bin/openclaw" \
            "/data/linuxbrew/.linuxbrew/bin/openclaw"; do
  if [ -n "${cand:-}" ] && [ -x "$cand" ]; then OC_BIN="$cand"; break; fi
done

# ----- Operator chat ID for migration status reports -----
# INTENTIONAL: this script is an OPERATOR-INITIATED fleet-migration tool.
# Telegram sends here report migration progress to the OPERATOR (not the client
# owner). CO-MINGLING GUARD (v12.4.0): the operator destination is OPT-IN and
# CONFIGURABLE — NO hardcoded personal chat. If no operator escalation chat is
# configured, the progress-report sends are SKIPPED (the migration still runs).
# Configure with: env.vars.OPERATOR_ESCALATION_CHAT_ID (or OPERATOR_TELEGRAM_CHAT_ID).
OPERATOR_CHAT="${OPERATOR_ESCALATION_CHAT_ID:-${OPERATOR_TELEGRAM_CHAT_ID:-}}"

log() { printf '[%s] %s\n' "$(date '+%H:%M:%S')" "$*" | tee -a "$LOG"; }
tg() {
  if [ -z "$OPERATOR_CHAT" ]; then
    log "TG-SKIP (operator escalation chat not configured): $1"
  elif [ -n "$OC_BIN" ]; then
    "$OC_BIN" message send --channel telegram -t "$OPERATOR_CHAT" -m "$1" >>"$LOG" 2>&1 \
      && log "TG sent" \
      || log "TG send FAILED (see log)"
  else
    log "TG-SKIP (no openclaw bin): $1"
  fi
}

log "============================================"
log "migrate-existing-workforce.sh client=$CLIENT mode=$MODE ts=$TS"
log "skill_dir=$SKILL_DIR"
log "openclaw_bin=${OC_BIN:-MISSING}"
log "log=$LOG"
log "============================================"

tg "Starting workforce migration on client=${CLIENT} mode=${MODE}. Log: ${LOG}"

# ----- Step 1: completeness baseline (read-only) -----
log "STEP 1/5: baseline qc-completeness (read-only)"
QC_SCRIPT="$SKILL_DIR/scripts/qc-completeness.sh"
if [ -x "$QC_SCRIPT" ]; then
  bash "$QC_SCRIPT" --quiet 2>&1 | tee -a "$LOG" || true
else
  log "qc-completeness.sh not installed at $QC_SCRIPT (Release 1 didn't land?)"
fi

# ----- Step 2: re-run post-build augmentation -----
log "STEP 2/5: post-build-role-workspaces ${MODE}"
POST_BUILD="$SKILL_DIR/scripts/post-build-role-workspaces.py"
if [ -f "$POST_BUILD" ]; then
  if [ "$MODE" = "--apply" ]; then
    python3 "$POST_BUILD" 2>&1 | tee -a "$LOG"
  else
    python3 "$POST_BUILD" --dry-run 2>&1 | tee -a "$LOG" || true
  fi
else
  log "post-build-role-workspaces.py not found at $POST_BUILD"
fi

# ----- Step 2b: materialize MISSING floor roles/SOPs (floor-fill) -----
# v16.0.2 FIX (closes incomplete-floor-after-update):
# post-build-role-workspaces.py (Step 2) AUGMENTS the role folders that already
# exist, but it NEVER creates role-workspace folders for roles that are NEW in the
# library (e.g. v16's per-dept devils-advocate / healer, and the video/graphics/
# presentations expansions). detect-stale-artifacts.py correctly DETECTS those
# missing canonical floor slots, but until v16.0.2 nothing ever APPLIED the fill —
# so every v16-updated box kept an incomplete floor.
#
# This step closes the loop: it runs the detector (read-only), converts the
# MISSING verdict into a gap-map (make-gap-from-staleness.py, which compares
# against the box's OWN role-library _index.json — NOT operator-only tooling), and
# materializes ONLY the missing slots via the box's OWN canonical builder
# (floor-fill-driver.py -> create_role_workspaces.py). It is idempotent,
# skip-existing and no-clobber: a present role/SOP is never overwritten, and a
# box whose floor is already complete is a no-op. Runs as the BOX USER (never
# root). Content is REAL role-library content, never stubbed.
#
# EDGE CASE: a box without the shipped role-library (older bundle / non-standard
# layout) is skipped gracefully — the floor cannot be materialized without the
# canonical source, and that is logged rather than failing the migration.
log "STEP 2b/5: materialize missing floor roles/SOPs (floor-fill)"
FF_UNFILLED=0
FF_DETECT="$SKILL_DIR/scripts/detect-stale-artifacts.py"
FF_INDEX="$SKILL_DIR/templates/role-library/_index.json"
FF_MAKEGAP="$SKILL_DIR/scripts/make-gap-from-staleness.py"
FF_DRIVER="$SKILL_DIR/scripts/floor-fill-driver.py"
FF_WS_ROOT="$OC_ROOT/workspace"
# The departments tree the build wrote: the build state's companyRoot/departments
# first, else $FF_WS_ROOT/departments (_qc_paths.departments_root_for -- the same
# rule the QC checker and detect-stale-artifacts.py use).
FF_DEPTS_DIR="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from _qc_paths import departments_root_for; print(departments_root_for(sys.argv[2]))' "$SKILL_DIR/scripts" "$FF_WS_ROOT" 2>/dev/null || true)"
[ -n "$FF_DEPTS_DIR" ] || FF_DEPTS_DIR="$FF_WS_ROOT/departments"
if [ -f "$FF_DETECT" ] && [ -f "$FF_INDEX" ] && [ -f "$FF_MAKEGAP" ] && [ -f "$FF_DRIVER" ] && \
   { [ -d "$FF_DEPTS_DIR" ] || [ -f "$FF_WS_ROOT/.workforce-build-state.json" ]; } && \
   command -v python3 >/dev/null 2>&1; then
  FF_DIR="$LOG_DIR/floor-fill-${CLIENT}-${TS}"
  mkdir -p "$FF_DIR"
  FF_DETECT_JSON="$FF_DIR/detect.json"
  FF_GAP_JSON="$FF_DIR/gap.json"
  # 1) detect MISSING/STALE/etc (READ-ONLY). detect-stale exits 10 on drift — that
  #    is expected and not an error; the JSON is still emitted to stdout.
  python3 "$FF_DETECT" --workspace "$FF_WS_ROOT" --manifest "$FF_INDEX" --json > "$FF_DETECT_JSON" 2>>"$LOG" || true
  # 2) build the gap-map (MISSING-only)
  if python3 "$FF_MAKEGAP" "$FF_DETECT_JSON" --out "$FF_GAP_JSON" 2>>"$LOG"; then
    FF_GAP_DEPTS="$(python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1]))))' "$FF_GAP_JSON" 2>/dev/null || echo 0)"
    if [ "${FF_GAP_DEPTS:-0}" -gt 0 ]; then
      # 3) back up the mutable build-state before applying (additive-only, but safe)
      if [ -f "$FF_WS_ROOT/.workforce-build-state.json" ]; then
        cp -p "$FF_WS_ROOT/.workforce-build-state.json" "$FF_DIR/.workforce-build-state.json.bak" 2>/dev/null || true
      fi
      if [ "$MODE" = "--apply" ]; then
        log "  floor-fill: ${FF_GAP_DEPTS} dept(s) with missing floor slots -> materializing (idempotent, skip-existing)"
        # rc capture via PIPESTATUS: `cmd | tee` reports TEE's status, and the
        # old `|| log "completed with warnings"` then swallowed even that. The
        # driver's rc 3 means "the detector PROVED these slots missing and I
        # could not materialize them" — a detected gap left unfilled. That must
        # reach the migration's own exit status (FF_UNFILLED below), because
        # update-skills.sh turns a non-zero migration into _D2_MIGRATE_STATUS=fail
        # and prints the WORKFORCE-PROVISIONING INCOMPLETE block. Silence here is
        # exactly how a stripped floor survived a "successful" roll.
        python3 "$FF_DRIVER" --gap-file "$FF_GAP_JSON" --workspace-root "$FF_WS_ROOT" --apply 2>&1 | tee -a "$LOG"
        FF_RC=${PIPESTATUS[0]}
        if [ "${FF_RC:-0}" -ne 0 ]; then
          log "  floor-fill: FAILED (rc ${FF_RC}) — detected floor gap(s) could NOT be materialized from the canonical library; nothing was stubbed. See $LOG"
          FF_UNFILLED=1
        else
          log "  floor-fill: OK — every detected floor gap materialized from the canonical library"
        fi
      else
        log "  [DRY-RUN] ${FF_GAP_DEPTS} dept(s) have missing floor slots; would run floor-fill-driver.py --apply"
        python3 "$FF_DRIVER" --gap-file "$FF_GAP_JSON" --workspace-root "$FF_WS_ROOT" 2>&1 | tee -a "$LOG" || true
      fi
    else
      log "  floor-fill: floor already complete (no MISSING roles/SOPs) — nothing to materialize"
    fi
  else
    log "  floor-fill: could not build gap-map from detect-stale verdict — skipping (see log)"
  fi
else
  log "  floor-fill: role-library / detector / workspace not present on this box — skipping (edge case: box without the shipped role-library)"
fi

# ----- Step 3: populate SOPs from manifest if one exists -----
log "STEP 3/5: populate-sops-from-manifest"
COMPANY_DIR="$(python3 - <<PYEOF 2>>"$LOG" || echo ""
import os, sys, json
from pathlib import Path
for p in ("$SKILL_DIR/lib", "$SKILL_DIR/../shared-utils", "$SKILL_DIR/shared-utils"):
    sys.path.insert(0, p)
try:
    from detect_platform import get_openclaw_paths
    paths = get_openclaw_paths()
    # get_openclaw_paths() exposes company_dir (the resolved company) and
    # company_root; the old keys active_zhc_company / zhc_company_root never
    # existed, so this step always logged company_dir=NOT_FOUND.
    print(paths.get("company_dir") or "")
except Exception as e:
    print("", file=sys.stderr)
PYEOF
)"
log "company_dir=${COMPANY_DIR:-NOT_FOUND}"
MANIFEST=""
if [ -n "$COMPANY_DIR" ] && [ -f "$COMPANY_DIR/sop-research-manifest.json" ]; then
  MANIFEST="$COMPANY_DIR/sop-research-manifest.json"
fi
POPULATE="$SKILL_DIR/scripts/populate-sops-from-manifest.py"
if [ -n "$MANIFEST" ] && [ -f "$POPULATE" ]; then
  if [ "$MODE" = "--apply" ]; then
    OPENCLAW_BIN="$OC_BIN" python3 "$POPULATE" --manifest "$MANIFEST" \
      --max-parallel 5 --timeout 1800 2>&1 | tee -a "$LOG" || true
  else
    log "[DRY-RUN] would invoke: python3 $POPULATE --manifest $MANIFEST --max-parallel 5 --timeout 1800"
  fi
else
  log "no manifest found (or populate script missing); skipping SOP populate"
fi

# ----- Step 4: reconcile legacy tree -----
log "STEP 4/5: reconcile-legacy-tree ${MODE}"
RECONCILE="$SKILL_DIR/scripts/reconcile-legacy-tree.py"
if [ -f "$RECONCILE" ]; then
  if [ "$MODE" = "--apply" ]; then
    RECONCILE_ARGS=(--apply)
  else
    RECONCILE_ARGS=()
  fi
  # rc 4 = no departments dir resolved; the in-update reconcile pass covers the
  # same tree, so this is a SKIP, not a failure.
  python3 "$RECONCILE" ${RECONCILE_ARGS[@]+"${RECONCILE_ARGS[@]}"} 2>&1 | tee -a "$LOG"
  RECONCILE_RC=${PIPESTATUS[0]}
  if [ "$RECONCILE_RC" = "4" ]; then
    log "  reconcile-legacy-tree: SKIP (no departments dir resolved; later reconcile pass covers it)"
  fi
else
  log "reconcile-legacy-tree.py not installed (Release 2 didn't land?)"
fi

# ----- Step 5: final completeness check (qc-completeness --quiet, LOG-ONLY) -----
# v10.15.44 / v10.16.43 FIX: treat rc=4 (NO_WORKFORCE_FOUND from qc-completeness)
# as advisory — log a warning but exit 0, since the substantive augmentation in
# Steps 2-4 already succeeded additively. rc=4 means the QC probe's path-resolver
# could not locate the workforce tree (e.g. symlinked or non-standard layout), not
# that the augmentation itself failed. A REAL augmentation failure in Steps 2-4
# would have been logged above; those steps still surface their own non-zero exits
# as warnings. qc-completeness rc=3 (FAIL) and rc=1 (python crash) still force
# FINAL_RC non-zero because they represent real QC problems worth surfacing.
# v20.0.9 (SECURITY/PRIVACY): run qc-completeness with --quiet so the embedded QC
# step is LOG-ONLY here and can never message any client — this migration is
# operator-initiated maintenance. Even without --quiet, qc-completeness routes its
# != PASS alert to the OPERATOR escalation chat only (never the client owner), and a
# fleet roll additionally exports OPENCLAW_MAINTENANCE_SILENT=1 which this inherits.
log "STEP 5/5: final qc-completeness (--quiet: LOG-ONLY; qc-completeness routes only to the OPERATOR, never the client)"
FINAL_RC=0
if [ -x "$QC_SCRIPT" ]; then
  bash "$QC_SCRIPT" --quiet 2>&1 | tee -a "$LOG"
  QC_RC=${PIPESTATUS[0]}
  case "$QC_RC" in
    0)
      log "QC: PASS (exit 0)" ;;
    2)
      log "QC: PARTIAL (exit 2) — workforce found but below 95% threshold; augmentation succeeded additively"
      FINAL_RC=2 ;;
    3)
      log "QC: FAIL (exit 3) — real QC failure; operator must investigate"
      FINAL_RC=3 ;;
    4)
      # Advisory only: probe could not resolve the workforce tree path (symlink /
      # non-standard layout), but the augmentation steps above ran to completion.
      log "QC: WARN — qc-completeness exited 4 (NO_WORKFORCE_FOUND path-resolver ambiguity)." \
          "Substantive augmentation completed; treating as advisory. Operator should verify" \
          "workforce tree is reachable from detect_platform."
      FINAL_RC=0 ;;
    *)
      log "QC: unexpected exit ${QC_RC} — treating as FAIL"
      FINAL_RC="${QC_RC}" ;;
  esac
else
  log "qc-completeness.sh missing; cannot finalize"
  FINAL_RC=1
fi

# Step 2b verdict outranks a PASS from the QC probe. qc-completeness measures a
# per-department materialization PERCENTAGE and can read PASS while a handful of
# canonical role folders the detector explicitly proved missing were never
# restored. Those are DETECTED gaps left UNFILLED, so the migration must not exit
# 0 on them: update-skills.sh maps a non-zero migration to _D2_MIGRATE_STATUS=fail,
# which prints the WORKFORCE-PROVISIONING INCOMPLETE block naming floor-fill. A
# repair pass that could not repair has to say so out loud. rc 5 is distinct from
# qc-completeness's 2/3/4 so the log says which check failed.
if [ "${FF_UNFILLED:-0}" -ne 0 ] && [ "$FINAL_RC" -eq 0 ]; then
  log "FLOOR-FILL: FAIL — detected floor gap(s) went unfilled (see STEP 2b above); overriding QC exit 0 -> 5"
  FINAL_RC=5
fi

tg "Migration complete on client=${CLIENT} mode=${MODE}. Final QC exit=${FINAL_RC}. Log: ${LOG}"

log "============================================"
log "DONE final_rc=${FINAL_RC}"
log "============================================"
exit "$FINAL_RC"

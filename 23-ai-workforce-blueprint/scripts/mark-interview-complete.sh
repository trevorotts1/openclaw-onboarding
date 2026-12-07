#!/usr/bin/env bash
# DONE-C: record the operator's word that an interview finished, then heal the flag.
#
# For a box that lost every other piece of evidence. The receipt is the record;
# the heal repairs the build-state flag so the forty-odd direct readers agree.
#
#   mark-interview-complete.sh --reason "finished in March, confirmed by phone"
#
# A reason is required: a receipt with no reason is a claim with no evidence.
set -euo pipefail

REASON=""
STATE=""
WORKSPACE=""
DRY_RUN=0

usage() {
  cat >&2 <<'USAGE'
usage: mark-interview-complete.sh --reason "<text>" [--state FILE] [--workspace DIR] [--dry-run]

  --reason    required. Why this box counts as finished; recorded in the receipt.
  --state     the .workforce-build-state.json to heal (default: the platform path).
  --workspace the client workspace that owns the receipt (default: resolved).
  --dry-run   show what would happen; write nothing.
USAGE
}

while [ $# -gt 0 ]; do
  case "$1" in
    --reason)    REASON="${2-}"; shift 2 ;;
    --reason=*)  REASON="${1#--reason=}"; shift ;;
    --state)     STATE="${2-}"; shift 2 ;;
    --state=*)   STATE="${1#--state=}"; shift ;;
    --workspace) WORKSPACE="${2-}"; shift 2 ;;
    --workspace=*) WORKSPACE="${1#--workspace=}"; shift ;;
    --dry-run)   DRY_RUN=1; shift ;;
    -h|--help)   usage; exit 0 ;;
    *) echo "mark-interview-complete: unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done

# Trim leading and trailing whitespace, in shell only (no external tool).
REASON="${REASON#"${REASON%%[![:space:]]*}"}"
REASON="${REASON%"${REASON##*[![:space:]]}"}"
if [ -z "$REASON" ]; then
  echo 'mark-interview-complete: --reason "<text>" is required' >&2
  exit 2
fi

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKFILL="$HERE/backfill-interview-receipt.py"
if [ ! -f "$BACKFILL" ]; then
  echo "mark-interview-complete: backfill-interview-receipt.py is missing beside this script: $HERE" >&2
  exit 3
fi
PYTHON="${WORKFORCE_PYTHON:-$(command -v python3 || true)}"
if [ -z "$PYTHON" ]; then
  echo "mark-interview-complete: python3 not found" >&2
  exit 3
fi

ARGS=(--operator --reason "$REASON")
[ -n "$STATE" ] && ARGS+=(--state "$STATE")
[ -n "$WORKSPACE" ] && ARGS+=(--workspace "$WORKSPACE")
[ "$DRY_RUN" -eq 1 ] && ARGS+=(--dry-run)

exec "$PYTHON" "$BACKFILL" "${ARGS[@]}"

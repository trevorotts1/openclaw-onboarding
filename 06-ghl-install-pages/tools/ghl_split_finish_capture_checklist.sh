#!/usr/bin/env bash
# ghl_split_finish_capture_checklist.sh — the one authorised capture session that
# unblocks `funnels.split_finish` (stop a split, keep a version) and
# `funnels.split_stats` (read each version's numbers).
#
# This script never captures anything itself and never invents a control. It
# (1) prints what the session must record: the STOP control, the WINNER control
# for version A and version B, and the numbers table's selector, columns and
# version row labels; and (2) validates/binds a filled capture against the same
# schema the runtime gate uses.
#
# A capture is BOUND, not merely shaped: the artifact bytes are hashed from the
# file and an independent reviewer signs that hash. Without an approved capture
# both operations answer NEEDS_CAPTURE with the by-hand steps.
#
# Usage:
#   ./ghl_split_finish_capture_checklist.sh checklist
#   ./ghl_split_finish_capture_checklist.sh state   [capture.json]
#   ./ghl_split_finish_capture_checklist.sh validate capture.json
#   ./ghl_split_finish_capture_checklist.sh bind <evidence-dir> <artifact>
#            <selectors.json> --company ID --session ID --revision SHA
#            [--reviewer NAME] [--captured-at ISO]
#
# Exit: 0 ok/enabled-for-review, 3 still pending (not an error), 2 usage,
#       1 invalid capture.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MOD="$HERE/playwright_recipes/split_finish.py"
PY="${PYTHON:-python3}"

if [ ! -f "$MOD" ]; then
  echo "REFUSE: $MOD missing — split_finish.py must ship with this script" >&2
  exit 2
fi

cmd="${1:-}"; shift || true

case "$cmd" in
  checklist)
    "$PY" -I - "$MOD" <<'PYEOF'
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
import split_finish
print(json.dumps(split_finish.capture_checklist(), indent=2))
PYEOF
    ;;
  state)
    cap="${1:-}"
    "$PY" -I - "$MOD" "$cap" <<'PYEOF'
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
import split_finish
cap = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] else None
try:
    state = split_finish.capability_state(split_finish.load_capture(cap) if cap else None, capture_path=cap or "")
except split_finish.CaptureRequired as exc:
    print(f"REFUSE: {exc}", file=sys.stderr)
    raise SystemExit(1)
print(json.dumps(state, indent=2))
print(f"\n[gate] state={state['state']} enabled={state['enabled']}")
raise SystemExit(0 if state["state"] != split_finish.PENDING_STATE else 3)
PYEOF
    ;;
  validate)
    cap="${1:-}"
    if [ -z "$cap" ]; then
      echo "usage: $0 validate <capture.json>" >&2
      exit 2
    fi
    if [ ! -f "$cap" ]; then
      echo "REFUSE: $cap does not exist" >&2
      exit 2
    fi
    "$PY" -I - "$MOD" "$cap" <<'PYEOF'
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
import split_finish
try:
    split_finish.load_capture(sys.argv[2])
except split_finish.CaptureRequired as exc:
    print(f"INVALID: {exc}", file=sys.stderr)
    raise SystemExit(1)
print(f"VALID: {sys.argv[2]} passes the split finish capture schema and bindings.")
print("NEXT: an independent reviewer approves it; enablement is a separate tested change.")
PYEOF
    ;;
  bind)
    edir="${1:-}"; artifact="${2:-}"; sels="${3:-}"; shift 3 2>/dev/null || true
    company=""; session=""; revision=""; reviewer=""; captured_at=""
    while [ $# -gt 0 ]; do
      case "$1" in
        --company)     company="${2:-}"; shift 2 ;;
        --session)     session="${2:-}"; shift 2 ;;
        --revision)    revision="${2:-}"; shift 2 ;;
        --reviewer)    reviewer="${2:-}"; shift 2 ;;
        --captured-at) captured_at="${2:-}"; shift 2 ;;
        *) echo "unknown bind option: $1" >&2; exit 2 ;;
      esac
    done
    if [ -z "$edir" ] || [ -z "$artifact" ] || [ -z "$sels" ]; then
      echo "usage: $0 bind <evidence-dir> <artifact> <selectors.json> --company ID --session ID --revision SHA [--reviewer NAME] [--captured-at ISO]" >&2
      exit 2
    fi
    for missing in "$artifact" "$sels"; do
      if [ ! -f "$missing" ]; then
        echo "REFUSE: $missing does not exist" >&2
        exit 2
      fi
    done
    if [ -z "$company" ] || [ -z "$session" ] || [ -z "$revision" ]; then
      echo "REFUSE: --company, --session and --revision are required; a capture with no authorised target, session or candidate revision is not bound" >&2
      exit 2
    fi
    "$PY" -I - "$MOD" "$edir" "$artifact" "$sels" "$company" "$session" "$revision" "$reviewer" "$captured_at" <<'PYEOF'
import datetime, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
import split_finish
mod, edir, artifact, sels = sys.argv[1:5]
company, session, revision, reviewer, captured_at = sys.argv[5:10]
selectors = json.load(open(sels, encoding="utf-8"))
data = open(artifact, "rb").read()
out = split_finish.write_capture_bundle(
    edir, selectors, data,
    company_id=company,
    captured_at=captured_at or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    session_id=session, candidate_revision=revision, reviewer=reviewer, reviewed_at="")
print(json.dumps(out, indent=2))
if not reviewer:
    sys.stderr.write("NO RECEIPT: no --reviewer given, so this capture is UNREVIEWED and load_capture() refuses it until an independent reviewer signs the artifact hash.\n")
raise SystemExit(0 if reviewer else 3)
PYEOF
    exit $?
    ;;
  *)
    sed -n '2,24p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 2
    ;;
esac

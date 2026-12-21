#!/usr/bin/env bash
# Item 73: _oc_retired_ids reads done before restored. A row a later run properly retired
# (done=true, archived_to) must count as retired even with a stale restored=true.
set -uo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
UPDATER="$REPO_ROOT/update-skills.sh"
WORK="$(mktemp -d -t item73-XXXXXX)"; trap 'rm -rf "$WORK"' EXIT
for fn in _oc_bound_pin _oc_root_dir _oc_receipt_path _oc_retired_ids; do
  awk -v fn="$fn() {" '$0==fn{p=1} p{print} p&&$0=="}"{exit}' "$UPDATER"
done > "$WORK/fn.inc"
[ "$(grep -c '^_oc_' "$WORK/fn.inc")" -ge 3 ] || { echo "FATAL: functions not extracted"; exit 2; }
mkdir -p "$WORK/home/.openclaw/workspace"
python3 -I - "$WORK/home/.openclaw/workspace/.core-company-convert.receipt.json" <<'PY'
import json, sys
rows = [
 {"id": "dept-audio", "done": True, "restored": True, "archived_to": "agents-retired/dept-audio"},
 {"id": "dept-graphics", "done": True, "restored": True, "archived_to": "agents-retired/dept-graphics"},
 {"id": "dept-restored", "done": False, "restored": True, "entry": {}, "head": "h"},
 {"id": "dept-planned", "done": False, "entry": {"a": 1}, "head": "h"},
 {"id": "dept-bare", "done": False},
]
json.dump({"retired": rows}, open(sys.argv[1], "w"))
PY
got="$(HOME="$WORK/home" bash -c 'source "$1"; _oc_retired_ids' _ "$WORK/fn.inc")"
want="dept-audio,dept-graphics,dept-planned"
if [ "$got" = "$want" ]; then echo "ok item73 retired ids = $got"; else echo "FAIL item73 got [$got] want [$want]"; exit 1; fi

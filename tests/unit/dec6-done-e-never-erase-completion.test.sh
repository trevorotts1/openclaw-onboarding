#!/usr/bin/env bash
# DEC6 DONE-E — a finished interview is never re-opened by a repair.
#
# Finding DONE-4: two repair scripts seeded `"interviewComplete": false` over a
# corrupt build-state, and backfill-build-state.py created the same stub when
# the file was missing. Finding DONE-6: the nudge cron and the pipeline-cron
# registrar read the flag themselves, so a receipt, a missing file or a moved
# workspace all read "not finished".
#
# Every case runs with HOME=$(mktemp -d) and a hard timeout.
set -uo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PASS=0; FAIL=0
ok() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
no() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }
TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/done-e.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

# backfill-build-state.py needs PEP 604 (3.10+); the box's `python3` resolves
# through PATH, exactly as the scripts themselves do.
PY=""
for candidate in "$(command -v python3 2>/dev/null)" /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  [[ -n "$candidate" && -x "$candidate" ]] || continue
  if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PY="$candidate"; break
  fi
done
[[ -n "$PY" ]] || { echo "SKIP: no python3 >= 3.10 on this host"; exit 0; }
export PATH="$(dirname "$PY"):$PATH"

echo "=== dec6-done-e-never-erase-completion.test.sh ==="

# A box in a fresh HOME: <home>/.openclaw/workspace, a corrupt state file, and
# a completion receipt written by the shipped module (no hand-built JSON).
make_box() {
  local home="$1"
  mkdir -p "$home/.openclaw/workspace/company-discovery"
  printf '{"schemaVersion":2,"interviewComplete":' > "$home/.openclaw/workspace/.workforce-build-state.json"
  HOME="$home" "$PY" -I - "$REPO_ROOT" "$home/.openclaw/workspace" <<'PY'
import sys
repo, workspace = sys.argv[1], sys.argv[2]
sys.path.insert(0, repo + "/scripts")
from interview_receipt import write
write("web", evidence={"questionCount": 24}, quality_verdict="pass",
      company_name="Fixture Client", workspace=workspace,
      state_path=workspace + "/.workforce-build-state.json")
PY
}

reads_complete() {  # $1 state file, $2 HOME
  HOME="$2" timeout 60 "$PY" -I "$REPO_ROOT/scripts/interview_status.py" \
    --state "$1" --json 2>/dev/null
}

# The fresh file itself must say complete and name the receipt (DONE-4's own
# wording). The derived reader verdict is not enough: DONE-A's receipt rule
# already answers COMPLETE above a false flag, which is exactly how a rewrite
# could hide — so the FILE is what is asserted.
file_says_complete_with_receipt() {  # $1 state file, $2 label
  "$PY" -I - "$1" <<'PY' 2>/dev/null
import json, sys
try:
    state = json.load(open(sys.argv[1]))
except Exception:
    sys.exit(1)
sys.exit(0 if state.get("interviewComplete") is True
         and isinstance(state.get("interviewCompletionReceipt"), str)
         and state["interviewCompletionReceipt"] else 1)
PY
}

# --- u126-remediate.sh: quarantine seeds COMPLETE when a receipt exists -------
home="$TMP_ROOT/u126"; make_box "$home"
state="$home/.openclaw/workspace/.workforce-build-state.json"
HOME="$home" timeout 120 bash "$REPO_ROOT/scripts/u126-remediate.sh" --apply >/dev/null 2>&1
file_says_complete_with_receipt "$state" \
  && ok "u126: the repaired file says complete and names the receipt" \
  || no "u126: the repaired file is $(cat "$state" 2>/dev/null | head -c 200)"
verdict="$(reads_complete "$state" "$home")"
[[ "$verdict" == *'"COMPLETE"'* ]] \
  && ok "u126: the repaired file reads COMPLETE" \
  || no "u126: repaired state reads $verdict"

# --- u126-remediate.sh: no receipt keeps today's behaviour -------------------
home="$TMP_ROOT/u126-none"; mkdir -p "$home/.openclaw/workspace"
printf 'not json' > "$home/.openclaw/workspace/.workforce-build-state.json"
HOME="$home" timeout 120 bash "$REPO_ROOT/scripts/u126-remediate.sh" --apply >/dev/null 2>&1
"$PY" -I -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d.get("interviewComplete") is False else 1)' \
  "$home/.openclaw/workspace/.workforce-build-state.json" 2>/dev/null \
  && ok "u126: no receipt, no completion invented" \
  || no "u126: no receipt but state claims completion"

# --- fleet-audit-remediate.sh: the same rule on the audit path ---------------
home="$TMP_ROOT/fleet"; make_box "$home"
state="$home/.openclaw/workspace/.workforce-build-state.json"
HOME="$home" timeout 120 bash "$REPO_ROOT/scripts/fleet-audit-remediate.sh" --apply >/dev/null 2>&1
file_says_complete_with_receipt "$state" \
  && ok "fleet-audit: the repaired file says complete and names the receipt" \
  || no "fleet-audit: the repaired file is $(cat "$state" 2>/dev/null | head -c 200)"

# --- backfill-build-state.py: a MISSING file beside a receipt is complete ----
home="$TMP_ROOT/backfill"; mkdir -p "$home/.openclaw/workspace"
HOME="$home" "$PY" -I - "$REPO_ROOT" "$home/.openclaw/workspace" <<'PY'
import sys
repo, workspace = sys.argv[1], sys.argv[2]
sys.path.insert(0, repo + "/scripts")
from interview_receipt import write
write("backfill", evidence={"note": "fixture"}, quality_verdict="pass",
      company_name="Fixture Client", workspace=workspace,
      state_path=workspace + "/.workforce-build-state.json")
PY
HOME="$home" timeout 180 "$PY" -I \
  "$REPO_ROOT/23-ai-workforce-blueprint/scripts/backfill-build-state.py" >/dev/null 2>&1
state="$home/.openclaw/workspace/.workforce-build-state.json"
if [[ -f "$state" ]]; then
  file_says_complete_with_receipt "$state" \
    && ok "backfill: the file it created says complete and names the receipt" \
    || no "backfill: the file it created says $(head -c 300 "$state")"
else
  no "backfill: no state file was created"
fi

# --- backfill-build-state.py: an existing file that LOST the flag is repaired -
home="$TMP_ROOT/backfill-lost"; mkdir -p "$home/.openclaw/workspace"
HOME="$home" "$PY" -I - "$REPO_ROOT" "$home/.openclaw/workspace" <<'PY'
import json, sys
repo, workspace = sys.argv[1], sys.argv[2]
sys.path.insert(0, repo + "/scripts")
from interview_receipt import write
write("web", evidence={"questionCount": 24}, quality_verdict="pass",
      company_name="Fixture Client", workspace=workspace,
      state_path=workspace + "/.workforce-build-state.json")
json.dump({"version": 1, "interviewComplete": False},
          open(workspace + "/.workforce-build-state.json", "w"))
PY
HOME="$home" timeout 180 "$PY" -I \
  "$REPO_ROOT/23-ai-workforce-blueprint/scripts/backfill-build-state.py" >/dev/null 2>&1
file_says_complete_with_receipt "$home/.openclaw/workspace/.workforce-build-state.json" \
  && ok "backfill: a file that lost the flag is repaired from the receipt" \
  || no "backfill: the lost flag was not repaired"

# --- interview-nudge-cron.sh: finds the state where the platform helper says --
# A workspace declared in openclaw.json's agents.defaults.workspace, outside
# <root>/workspace, is the DONE-6 case: the old hard-coded $OC_ROOT/workspace
# path read as "no state file" (i.e. "not finished") on such a box. The state
# carries a fresh lastQuestionAt, so a cron that fails to find it would report
# "no state file" or idle<24h, never the completion kill.
home="$TMP_ROOT/nudge-moved"
mkdir -p "$home/.openclaw/workspace" "$home/declared-workspace"
printf '{"agents":{"defaults":{"workspace":"%s"}}}\n' "$home/declared-workspace" > "$home/.openclaw/openclaw.json"
HOME="$home" "$PY" -I - "$REPO_ROOT" "$home/declared-workspace" <<'PY'
import json, sys
repo, workspace = sys.argv[1], sys.argv[2]
sys.path.insert(0, repo + "/scripts")
from interview_receipt import write
write("web", evidence={"questionCount": 24}, quality_verdict="pass",
      company_name="Fixture Client", workspace=workspace,
      state_path=workspace + "/.workforce-build-state.json")
json.dump({"schemaVersion": 2, "interviewComplete": True,
           "interviewProgress": {"lastQuestionAt": "2020-01-01T00:00:00Z"}},
          open(workspace + "/.workforce-build-state.json", "w"))
PY
HOME="$home" timeout 120 bash \
  "$REPO_ROOT/23-ai-workforce-blueprint/scripts/interview-nudge-cron.sh" \
  >"$TMP_ROOT/nudge-moved.out" 2>&1
if grep -q 'no state file' "$TMP_ROOT/nudge-moved.out"; then
  no "nudge: did not find the state in the workspace openclaw.json declares"
elif grep -q 'dispatching nudge worker' "$TMP_ROOT/nudge-moved.out"; then
  no "nudge: dispatched a worker for a completed interview"
elif grep -qi 'complete' "$TMP_ROOT/nudge-moved.out"; then
  ok "nudge: found the declared workspace and killed on completion"
else
  no "nudge: neither found nor killed — $("$PY" -c 'import sys;print(open(sys.argv[1]).read()[:300])' "$TMP_ROOT/nudge-moved.out")"
fi

# --- interview-nudge-cron.sh: sends nothing when a receipt exists ------------
# The kill condition sits before the lock, the worker and any Telegram send, so
# a run that leaves no "dispatching nudge worker" line sent nothing.
home="$TMP_ROOT/nudge"; mkdir -p "$home/.openclaw/workspace"
HOME="$home" "$PY" -I - "$REPO_ROOT" "$home/.openclaw/workspace" <<'PY'
import json, sys
repo, workspace = sys.argv[1], sys.argv[2]
sys.path.insert(0, repo + "/scripts")
from interview_receipt import write
write("web", evidence={"questionCount": 24}, quality_verdict="pass",
      company_name="Fixture Client", workspace=workspace,
      state_path=workspace + "/.workforce-build-state.json")
json.dump({"schemaVersion": 2, "interviewComplete": False,
           "interviewProgress": {"lastQuestionAt": "2020-01-01T00:00:00Z"}},
          open(workspace + "/.workforce-build-state.json", "w"))
PY
HOME="$home" timeout 120 bash \
  "$REPO_ROOT/23-ai-workforce-blueprint/scripts/interview-nudge-cron.sh" \
  >"$TMP_ROOT/nudge.out" 2>&1
if grep -q 'dispatching nudge worker' "$TMP_ROOT/nudge.out"; then
  no "nudge: dispatched a worker although a receipt exists"
else
  ok "nudge: nothing sent when a receipt exists"
fi

# --- the reader is asked, not the flag (DONE-6 wiring) -----------------------
grep -q '_interview_is_complete' "$REPO_ROOT/scripts/ensure-pipeline-crons.sh" \
  && ok "ensure-pipeline-crons asks the shared reader" \
  || no "ensure-pipeline-crons still reads the flag itself"
grep -q 'interview_completion.py' "$REPO_ROOT/23-ai-workforce-blueprint/scripts/interview-nudge-cron.sh" \
  && ok "nudge cron resolves the state through the platform helper" \
  || no "nudge cron does not consult the shared reader"

echo "Results: $PASS passed, $FAIL failed"
[[ "$FAIL" -eq 0 ]]

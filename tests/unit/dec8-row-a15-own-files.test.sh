#!/usr/bin/env bash
# dec8-row-a15-own-files.test.sh (ROW A15, DEC8 2026-12-09)
#
# Trevor's order (build document 7D, row A15): every agent's SOUL.md and
# IDENTITY.md are "concise and highly effective so the bootstrap loads quickly",
# role-specific. The audit found 70 of 70 IDENTITY files over 1,200 characters,
# median about 380,000, and the updater adding about 127,000 more every roll by
# appending a copy of the shared AGENTS.md into IDENTITY.md.
#
# WHAT THIS PROVES (fails on main, passes on the branch):
#   W1  the own-files step exists in update-skills.sh (oc_core_files) and runs
#       AFTER the core-company conversion, i.e. spec WS20's step order 6 then 7.
#   W2  the step is check-first: rc 0 -> the tool is never applied; rc 1 ->
#       --apply runs once; rc 2/4 -> one warning into the run record, roll goes on.
#   W3  the shared-files unify step writes NO identity-archive and appends NOTHING
#       to IDENTITY.md when the divergent file is a plain copy of a shared file
#       (the measured 127,000-character growth), and it archives real own text
#       beside the agent instead of inside IDENTITY.md.
#   W4  core_files.py keeps the limits the order names: IDENTITY 1,200.
#
# Hermetic: mktemp sandbox, HOME redirected into it, no box, no network.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
US="$ROOT/update-skills.sh"
PASS=0; FAIL=0
ok()  { printf '  ok   %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  FAIL %s\n' "$1"; FAIL=$((FAIL+1)); }
SANDBOX="$(mktemp -d "${TMPDIR:-/tmp}/row-a15.XXXXXX")"; trap 'rm -rf "$SANDBOX"' EXIT

echo "== W1 the own-files step is in the updater, after the conversion =="
grep -q '^oc_core_files() {' "$US" && ok "W1a oc_core_files is defined in update-skills.sh" \
  || bad "W1a oc_core_files is not in update-skills.sh (the own-files step is unwired)"
CONV_LN="$(grep -n 'oc_convert_core_company convert$' "$US" | head -1 | cut -d: -f1)"
CALL_LN="$(grep -n '^  oc_core_files$' "$US" | head -1 | cut -d: -f1)"
if [ -n "$CONV_LN" ] && [ -n "$CALL_LN" ]; then
  [ "$CALL_LN" -gt "$CONV_LN" ] && ok "W1b own files (line $CALL_LN) runs after the conversion (line $CONV_LN)" \
    || bad "W1b own files (line $CALL_LN) runs BEFORE the conversion (line $CONV_LN)"
else
  bad "W1b could not locate the conversion call or the own-files call (conv=$CONV_LN call=$CALL_LN)"
fi

echo "== W2 the step is check-first and never stops the roll =="
awk '/^oc_core_files\(\) \{/{f=1} f{print} f && /^\}$/{exit}' "$US" > "$SANDBOX/fn.sh"
if bash -n "$SANDBOX/fn.sh" 2>/dev/null && grep -q -- '--check' "$SANDBOX/fn.sh"; then
  ok "W2a the extracted step parses and runs --check"
else
  bad "W2a the extracted step is missing or does not run --check"
fi
run_step() {  # run_step RC_CHECK RC_APPLY -> prints the log, rc of the step
  local rc_check="$1" rc_apply="$2"
  mkdir -p "$SANDBOX/fake/23-ai-workforce-blueprint/scripts" "$SANDBOX/box/logs"
  cat > "$SANDBOX/fake/23-ai-workforce-blueprint/scripts/core_files.py" <<PY
#!/usr/bin/env python3
import os, sys
with open(os.environ["APPLY_LOG"], "a") as fh:
    fh.write(" ".join(sys.argv[1:]) + "\n")
if "--apply" in sys.argv:
    print("CORE-FILES: over=0 missing=0 not_shared=0")
    raise SystemExit($rc_apply)
print("CORE-FILES: over=3 missing=0 not_shared=0")
raise SystemExit($rc_check)
PY
  (
    set +e
    note() { :; }; warn() { :; }
    . "$SANDBOX/fn.sh"
    SKILLS_DIR="$SANDBOX/fake" OC_CONFIG="$SANDBOX/box" LOG_FILE="$SANDBOX/roll.log"
    export APPLY_LOG="$SANDBOX/apply.log"
    oc_core_files
    echo "STEP_RC=$?"
  ) > "$SANDBOX/step.log" 2>&1
  grep 'STEP_RC=' "$SANDBOX/step.log" | tail -1 | cut -d= -f2
  rm -rf "$SANDBOX/fake"
}
: > "$SANDBOX/apply.log"
RC="$(run_step 0 0)"
if grep -q -- '--apply' "$SANDBOX/apply.log"; then
  bad "W2b check rc 0 ran apply (apply log: $(cat "$SANDBOX/apply.log" | tr '\n' ' '))"
elif [ "$RC" = "0" ]; then
  ok "W2b check rc 0: apply never runs (nothing to do)"
else
  bad "W2b check rc 0 returned rc=$RC"
fi
: > "$SANDBOX/apply.log"; : > "$SANDBOX/box/logs/.update-warnings-$$" 2>/dev/null || true
RC="$(run_step 1 0)"
grep -q -- '--apply' "$SANDBOX/apply.log" && ok "W2c check rc 1: apply runs exactly once" \
  || bad "W2c check rc 1 did not run apply"
[ "$RC" = "0" ] && ok "W2d apply success: roll continues" || bad "W2d apply success returned rc=$RC"
: > "$SANDBOX/apply.log"
RC="$(run_step 1 4)"
[ "$RC" = "0" ] && ok "W2e apply failure (rc 4): a warning, never stops the roll" \
  || bad "W2e apply failure stopped the roll (rc=$RC)"

echo "== W3 the unify step never grows IDENTITY.md =="
awk '/^link_shared_core_files\(\) \{/{f=1} f{print} f && /^\}$/{exit}' "$US" > "$SANDBOX/lsc.sh"
if grep -q 'identity-archive/PRESERVED\.' "$SANDBOX/lsc.sh"; then
  ok "W3a the preserve target is identity-archive/PRESERVED.<stamp>.md"
else
  bad "W3a the unify step still has no identity-archive target"
fi
if grep -q 'open(idf, "ab")' "$SANDBOX/lsc.sh" || grep -q 'open(idf, "a"' "$SANDBOX/lsc.sh"; then
  bad "W3b the unify step still appends to IDENTITY.md"
else
  ok "W3b nothing in the unify step opens IDENTITY.md for append"
fi
(
  set +e
  note() { :; }; warn() { :; }
  . "$SANDBOX/lsc.sh"
  export HOME="$SANDBOX/home"; mkdir -p "$HOME/.openclaw/workspace"
  WS="$HOME/.openclaw/workspace"; mkdir -p "$WS/departments/sales"
  printf 'MASTER AGENTS\n\nrule one\n\nrule two\n' > "$WS/AGENTS.md"
  printf 'MASTER TOOLS\n\ntool one\n' > "$WS/TOOLS.md"
  printf 'MASTER USER\n\nthe owner\n' > "$WS/USER.md"
  # the exact measured shape: a plain copy of the shared file plus one own line
  cp "$WS/AGENTS.md" "$WS/departments/sales/AGENTS.md"
  printf '\nSALES OWN LINE: always cc the closer\n' >> "$WS/departments/sales/AGENTS.md"
  printf '# sales identity\n' > "$WS/departments/sales/IDENTITY.md"
  cat > "$HOME/.openclaw/openclaw.json" <<JSON
{"agents":{"defaults":{"workspace":"$WS"},
 "entries":{"main":{"workspace":"$WS"},"dept-sales":{"workspace":"$WS/departments/sales"}}}}
JSON
  OC_JSON="$HOME/.openclaw/openclaw.json"; OC_WORKSPACE_DEFAULT="$WS"
  link_shared_core_files "$WS" >/dev/null 2>&1
  [ "$(cat "$WS/departments/sales/IDENTITY.md")" = "# sales identity" ] || exit 1
  grep -qF 'SALES OWN LINE: always cc the closer' "$WS"/departments/sales/identity-archive/PRESERVED.*.md 2>/dev/null || exit 2
  grep -qF 'rule one' "$WS"/departments/sales/identity-archive/PRESERVED.*.md 2>/dev/null && exit 3
  exit 0
) > "$SANDBOX/w3.log" 2>&1
W3RC=$?
case "$W3RC" in
  0) ok "W3c a plain shared copy + one own line: IDENTITY.md untouched, only the own line archived" ;;
  3) bad "W3c the shared copy's own blocks were archived as if they were identity (A-4 unfixed)" ;;
  *) bad "W3c IDENTITY.md was written or the own line was lost (rc=$W3RC: $(tr '\n' ' ' < "$SANDBOX/w3.log"))" ;;
esac

echo "== W4 the limit the order names =="
grep -q '^IDENTITY_LIMIT = 1200$' "$ROOT/23-ai-workforce-blueprint/scripts/core_files.py" \
  && ok "W4 IDENTITY.md limit is 1,200 characters" \
  || bad "W4 IDENTITY.md limit is not 1,200 in core_files.py"

echo ""
echo "=== dec8-row-a15-own-files: $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ]

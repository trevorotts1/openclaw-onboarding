#!/usr/bin/env bash
# test-closeout-unbuilt-notice.sh -- DEC8 WS17-a(2) acceptance fixture.
#
# run-closeout.sh on a box whose interview is complete but whose build never
# stamped buildCompletedAt (parked, or unfinished) used to log "nothing to do"
# and exit silently, for ever. It must now tell the operator ONE line and the
# owner ONE plain-words line once the wait passes 24 hours, and NOTHING on the
# second run. Runs the REAL run-closeout.sh in a throwaway fake box; the
# openclaw CLI is a stub that only appends to a log. Nothing leaves this machine.
#
# EXIT: 0 all PASS, 1 any FAIL, 2 environment.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/../.." && pwd)"
SRC37="$REPO/37-zhc-closeout/scripts"; SRC23="$REPO/23-ai-workforce-blueprint/scripts"; SRCSU="$REPO/shared-utils"
for _b in bash jq python3; do command -v "$_b" >/dev/null 2>&1 || { echo "env: $_b not found" >&2; exit 2; }; done

PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); printf 'PASS: %s\n' "$1"; }
fail() { FAIL=$((FAIL+1)); printf 'FAIL: %s\n' "$1"; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/unbuilt-notice.XXXXXX")" || exit 2
trap '[[ -n "${KEEP:-}" ]] || rm -rf "$WORK"' EXIT

build_box() { # <box>
  local BOX="$1" OC="$1/.openclaw" SK="$1/.openclaw/skills"
  mkdir -p "$SK/37-zhc-closeout/scripts" "$SK/23-ai-workforce-blueprint/scripts" "$SK/shared-utils" "$OC/workspace" "$BOX/bin"
  cp "$SRC37/run-closeout.sh" "$SRC37/lib-closeout-state.sh" "$SK/37-zhc-closeout/scripts/" || return 1
  cp "$SRC37/closeout_facts.py" "$SK/37-zhc-closeout/scripts/" 2>/dev/null || true
  cp "$SRC23/lib-workforce-state.sh" "$SRC23/workforce_state.py" "$SRC23/workforce_completion.py" \
     "$SRC23/interview_eligibility.py" "$SRC23/department_layout.py" "$SRC23/department_groups.py" \
     "$SK/23-ai-workforce-blueprint/scripts/" || return 1
  cp "$SRCSU/resolve-oc-root.sh" "$SRCSU/operator-chat-id.sh" "$SK/shared-utils/" || return 1
  cat > "$BOX/bin/openclaw" <<'STUB'
#!/usr/bin/env bash
case "${1:-}" in
  message) printf '%s\n' "$*" >> "${OC_LOG:-/dev/null}"; exit 0 ;;
  *) exit 0 ;;
esac
STUB
  chmod +x "$BOX/bin/openclaw"
  printf '{"env":{"vars":{"OPERATOR_ESCALATION_CHAT_ID":"8888888888"}}}\n' > "$OC/openclaw.json"
}

# seed <state> <interviewComplete> <interviewCompletedAt>
seed() {
  jq -n --argjson ic "$2" --arg at "$3" '{
    version: 1, companySlug: "fixture-co", companyName: "Fixture Co",
    ownerChat: 9999999999, ownerName: "Test Owner", agentName: "TestCEO",
    interviewComplete: $ic, interviewQc: {status: "pass", reasons: []},
    buildId: "22222222-2222-2222-2222-222222222222",
    closeoutStatus: "pending", departments: []
  } + (if $at == "" then {} else {interviewCompletedAt: $at} end)' > "$1"
}

run_box() { # <box> <state> <log> [extra env assignments...]
  local _box="$1" _st="$2" _log="$3"; shift 3
  env -i "PATH=$_box/bin:/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin" "HOME=$_box" "TMPDIR=$WORK" \
    "OC_LOG=$_log" "OPENCLAW_ROOT=$_box/.openclaw" "ZHC_SKIP_TG_PREFLIGHT=1" \
    "ZHC_STATE_FILE=$_st" "WORKFORCE_BUILD_STATE_FILE=$_st" "$@" \
    bash "$_box/.openclaw/skills/37-zhc-closeout/scripts/run-closeout.sh" >"$WORK/run.out" 2>&1
}

count() { local n=0; [[ -f "$1" ]] && n="$(grep -c "$2" "$1" || true)"; echo "${n:-0}"; }

# ---- C1: complete interview, build unset, waiting 3 days -> 1 operator + 1 owner ----
B="$WORK/b1"; build_box "$B" || { echo "fixture build failed" >&2; exit 2; }
ST="$B/.openclaw/workspace/.workforce-build-state.json"; L="$WORK/c1.log"; : > "$L"
seed "$ST" true "$(date -u -v-3d +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -d '3 days ago' +%Y-%m-%dT%H:%M:%SZ)"
run_box "$B" "$ST" "$L"
[[ "$(count "$L" '8888888888')" == 1 ]] && pass "C1 operator told exactly once" || fail "C1 operator lines: $(count "$L" 8888888888) (log: $(cat "$L"))"
[[ "$(count "$L" '9999999999')" == 1 ]] && pass "C1 owner told exactly once" || fail "C1 owner lines: $(count "$L" 9999999999)"
grep 9999999999 "$L" | grep -q 'still being built' && pass "C1 owner line is plain words (team still being built)" || fail "C1 owner wording"
grep 9999999999 "$L" | grep -qiE 'buildCompletedAt|state:|ZHC|parked' && fail "C1 owner line leaks internal terms" || pass "C1 owner line has no internal terms"
grep 8888888888 "$L" | grep -q 'buildCompletedAt unset' && pass "C1 operator line names the unset build" || fail "C1 operator wording"
run_box "$B" "$ST" "$L"
[[ "$(count "$L" '8888888888')" == 1 && "$(count "$L" '9999999999')" == 1 ]] && pass "C1 second run sends nothing more" || fail "C1 second run re-sent (op=$(count "$L" 8888888888) owner=$(count "$L" 9999999999))"
[[ "$(jq -r '.buildCompletedAt // "unset"' "$ST")" == "unset" ]] && pass "C1 the build state itself is untouched" || fail "C1 buildCompletedAt was written"

# ---- C2: parked marker, interview time unknown, marker 3 days old ----
B="$WORK/b2"; build_box "$B"; ST="$B/.openclaw/workspace/.workforce-build-state.json"; L="$WORK/c2.log"; : > "$L"
seed "$ST" true ""
mkdir -p "$B/.openclaw/workspace/.park"; : > "$B/.openclaw/workspace/.park/workforce-build.parked"
touch -t "$(date -u -v-3d +%Y%m%d%H%M 2>/dev/null || date -u -d '3 days ago' +%Y%m%d%H%M)" "$B/.openclaw/workspace/.park/workforce-build.parked"
run_box "$B" "$ST" "$L"
[[ "$(count "$L" '8888888888')" == 1 && "$(count "$L" '9999999999')" == 1 ]] && pass "C2 parked box (marker age) gets one operator + one owner line" || fail "C2 got op=$(count "$L" 8888888888) owner=$(count "$L" 9999999999)"
grep 8888888888 "$L" | grep -q 'parked=yes' && pass "C2 operator line says parked" || fail "C2 operator line lacks parked=yes"

# ---- C3: waiting only 2 hours -> nothing ----
B="$WORK/b3"; build_box "$B"; ST="$B/.openclaw/workspace/.workforce-build-state.json"; L="$WORK/c3.log"; : > "$L"
seed "$ST" true "$(date -u -v-2H +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -d '2 hours ago' +%Y-%m-%dT%H:%M:%SZ)"
run_box "$B" "$ST" "$L"
[[ ! -s "$L" ]] && pass "C3 under 24 hours: no message" || fail "C3 messaged too early: $(cat "$L")"

# ---- C4: interview NOT complete -> nothing (not this notice's job) ----
B="$WORK/b4"; build_box "$B"; ST="$B/.openclaw/workspace/.workforce-build-state.json"; L="$WORK/c4.log"; : > "$L"
seed "$ST" false "$(date -u -v-3d +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -d '3 days ago' +%Y-%m-%dT%H:%M:%SZ)"
run_box "$B" "$ST" "$L"
[[ ! -s "$L" ]] && pass "C4 interview incomplete: no message" || fail "C4 messaged an incomplete interview"

# ---- C5: a failed send retries, then stops ----
B="$WORK/b5"; build_box "$B"; ST="$B/.openclaw/workspace/.workforce-build-state.json"; L="$WORK/c5.log"; : > "$L"
seed "$ST" true "$(date -u -v-3d +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -d '3 days ago' +%Y-%m-%dT%H:%M:%SZ)"
printf '#!/usr/bin/env bash\necho "$*" >> "${OC_LOG:-/dev/null}"; exit 1\n' > "$B/bin/openclaw"
run_box "$B" "$ST" "$L"
[[ "$(jq -r '.unbuiltNotice // "none"' "$ST")" == "none" ]] && pass "C5 a failed send is not recorded as sent" || fail "C5 recorded a failed send"
printf '#!/usr/bin/env bash\ncase "${1:-}" in message) echo "$*" >> "${OC_LOG:-/dev/null}";; esac; exit 0\n' > "$B/bin/openclaw"
: > "$L"; run_box "$B" "$ST" "$L"; run_box "$B" "$ST" "$L"
[[ "$(count "$L" '8888888888')" == 1 && "$(count "$L" '9999999999')" == 1 ]] && pass "C5 the retry succeeds once, then stops" || fail "C5 retry counts op=$(count "$L" 8888888888) owner=$(count "$L" 9999999999)"

# ---- C6: mutation. The old two-line block (silent exit) sends nothing, so C1 can fail ----
B="$WORK/b6"; build_box "$B"; ST="$B/.openclaw/workspace/.workforce-build-state.json"; L="$WORK/c6.log"; : > "$L"
seed "$ST" true "$(date -u -v-3d +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -d '3 days ago' +%Y-%m-%dT%H:%M:%SZ)"
sed -i.bak 's/^  _zhc_unbuilt_notice$/  :/' "$B/.openclaw/skills/37-zhc-closeout/scripts/run-closeout.sh"
run_box "$B" "$ST" "$L"
[[ ! -s "$L" ]] && pass "C6 MUT: without the call the box stays silent (the defect), so C1 discriminates" || fail "C6 MUT: still messaged without the call"

# ---- C7: I2 holds. One case per switch: the OWNER is never messaged. ---------
# Closeout lessons 2026-12-21 3:57-3:59 PM: _zhc_unbuilt_notice ignored every
# hold. Each switch below must suppress the owner line. The operator line (not
# a client message) still goes, except under BFR_ROLL_TAG where nothing is sent.
hold_case() { # <name> <want-op 0|1> <setup fn> [env assignments...]
  local name="$1" want_op="$2" setup="$3"; shift 3
  local B="$WORK/h-$name" ST L
  build_box "$B" || { echo "fixture build failed" >&2; exit 2; }
  ST="$B/.openclaw/workspace/.workforce-build-state.json"; L="$WORK/h-$name.log"; : > "$L"
  seed "$ST" true "$(date -u -v-3d +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -d '3 days ago' +%Y-%m-%dT%H:%M:%SZ)"
  "$setup" "$ST"
  run_box "$B" "$ST" "$L" "$@"
  [[ "$(count "$L" '9999999999')" == 0 ]] && pass "C7-$name: owner NOT messaged" || fail "C7-$name: owner messaged: $(cat "$L")"
  if [[ "$want_op" == "1" ]]; then
    [[ "$(count "$L" '8888888888')" == 1 ]] && pass "C7-$name: operator line still sent (not a client message)" || fail "C7-$name: operator line missing (log: $(cat "$L"))"
  else
    [[ ! -s "$L" ]] && pass "C7-$name: nothing at all sent" || fail "C7-$name: a message went out: $(cat "$L")"
  fi
}
noop() { :; }
set_owner_hold() { jq --arg k ownerSendsHold '.[$k] = true' "$1" > "$1.t" && mv "$1.t" "$1"; }
set_welcome_hold() { jq '.zhcWelcomeHold = "interview not started"' "$1" > "$1.t" && mv "$1.t" "$1"; }
hold_case "OC_ZHC_WELCOME=0" 1 noop "OC_ZHC_WELCOME=0"
hold_case "BFR_ROLL_TAG" 0 noop "BFR_ROLL_TAG=roll-x"
hold_case "OWNER_SENDS_HOLD_REASON" 1 noop "OWNER_SENDS_HOLD_REASON=held for review"
hold_case "ownerSendsHold" 1 set_owner_hold
hold_case "zhcWelcomeHold" 1 set_welcome_hold

echo
echo "PASS=$PASS FAIL=$FAIL"
[[ "$FAIL" -eq 0 ]]

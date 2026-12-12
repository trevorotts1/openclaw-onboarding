#!/usr/bin/env bash
# final-a7-ghl-mcp-retire.test.sh — canary6 Mac line 563 regression.
# VERIFIED_OFF branch never rewrote /tmp/ghl-mcp-autostart.log; R14 reap at
# end of main re-reported a stale prior-roll MIGRATION_FAILED. Fix: wire
# truncates the log at entry (once-latch) and VERIFIED_OFF writes its STATUS.
# Stage-2 semantics unchanged: live box + missing official -> blocked, reap
# still reports MIGRATION_FAILED from THIS run.
set -uo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
UPDATER="$REPO_ROOT/update-skills.sh"
PASS=0; FAIL=0
ok(){ PASS=$((PASS+1)); echo "  ✓ $1"; }
bad(){ FAIL=$((FAIL+1)); echo "  ✗ $1"; }
WORK="$(mktemp -d -t a7f-retire-XXXXXX)"; trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/box/scripts" "$WORK/box/bundle/scripts" "$WORK/state" "$WORK/bin" "$WORK/home/.openclaw/scripts" "$WORK/skills/06-ghl-install-pages" "$WORK/skills/38-conversational-ai-system" "$WORK/skills/44-convert-and-flow-operator"
for t in bash grep sed tr rm mkdir cat dirname basename tail head printf; do ln -s "$(command -v "$t")" "$WORK/bin/$t" 2>/dev/null || true; done
awk -v fn="wire_ghl_mcp() {" '$0==fn{p=1} p{print} p&&$0=="}"{exit}' "$UPDATER" > "$WORK/wire.inc"
awk '/^  GHL_MCP_STATUS_LINE=""/{p=1} p{print} p&&/^  esac$/{exit}' "$UPDATER" > "$WORK/reap.inc"
[ -s "$WORK/wire.inc" ] && [ -s "$WORK/reap.inc" ] || { echo "FATAL: extract failed"; exit 2; }
bash -n "$WORK/wire.inc" && bash -n "$WORK/reap.inc" || { echo "FATAL: parse"; exit 2; }
cat > "$WORK/box/scripts/ghl-mcp-autostart.sh" <<'STUB'
#!/usr/bin/env bash
state="$(cat "${STUB_STATE_DIR:?}/state" 2>/dev/null || echo fresh)"
case " $* " in
 *" --status "*) [ "$state" = retired ] && echo "STATUS: ghl-mcp-autostart=RETIRED_VERIFIED_OFF" || echo "STATUS: ghl-mcp-autostart=STILL_RUNNING" ;;
 *" --retire "*) echo retired > "${STUB_STATE_DIR}/state"; echo "STATUS: ghl-mcp-autostart=RETIRED_VERIFIED_OFF" ;;
esac
STUB
cat > "$WORK/box/scripts/ghl-mcp-assert-runtime.sh" <<'STUB'
#!/usr/bin/env bash
echo "[ghl-mcp-runtime] VERDICT: RETIRED_OK"; exit 0
STUB
chmod +x "$WORK/box/scripts/"*.sh; cp "$WORK/box/scripts/"*.sh "$WORK/box/bundle/scripts/"
printf '{"mcp":{"servers":{}}}\n' > "$WORK/box/openclaw.json"
STALE='STATUS: ghl-mcp-autostart=MIGRATION_FAILED (stage=replacement-incomplete missing= official-ghl-mcp-registration; service left untouched)'
run_case() { # run_case <state> ; echoes wire output, sets STATE_AFTER
  printf '%s\n' "$1" > "$WORK/state/state"; printf '%s\n' "$STALE" > /tmp/ghl-mcp-autostart.log
  PATH="$WORK/bin" HOME="$WORK/home" STUB_STATE_DIR="$WORK/state" SKILLS_DIR="$WORK/skills" OC_CONFIG="$WORK/box" OC_PERSISTENT_SCRIPTS_DIR="$WORK/box/scripts" ONBOARDING_DIR="$WORK/box/bundle" LOG_FILE="$WORK/roll.log" ONBOARDING_VERSION="v-test" bash -c '
    set -u; source "$1"; GHL_MCP_RUNTIME_FATAL="no"; GHL_MCP_RUNTIME_DETAIL=""; _GHL_MCP_RETIREMENT_CHECKED=0
    wire_ghl_mcp "36-ghl-mcp-setup" || true
    printf "FATAL=%s\n" "${GHL_MCP_RUNTIME_FATAL:-no}"
    GHL_MCP_STATUS_LINE=""; if [ -f /tmp/ghl-mcp-autostart.log ]; then GHL_MCP_STATUS_LINE="$(grep -E "^STATUS:" /tmp/ghl-mcp-autostart.log 2>/dev/null | tail -1 || true)"; fi
    case "$GHL_MCP_STATUS_LINE" in *MIGRATION_FAILED*) echo "REAP=MIGRATION_FAILED";; *RETIRED_VERIFIED_OFF*) echo "REAP=VERIFIED_OFF";; "") echo "REAP=EMPTY";; *) echo "REAP=OTHER:$GHL_MCP_STATUS_LINE";; esac
  ' _ "$WORK/wire.inc" 2>&1
}
echo "== A7F-1: VERIFIED_OFF box + stale MIGRATION_FAILED log (canary6 line 563) =="
OUT="$(run_case retired)"
echo "$OUT" | grep -q 'REAP=VERIFIED_OFF' && ok "reap reports VERIFIED_OFF, not stale MIGRATION_FAILED" || bad "reap wrong: $OUT"
echo "$OUT" | grep -q 'FATAL=no' && ok "no fatal latched" || bad "fatal latched: $OUT"
grep -q 'RETIRED_VERIFIED_OFF' /tmp/ghl-mcp-autostart.log && ok "log rewritten this run" || bad "log not rewritten: $(cat /tmp/ghl-mcp-autostart.log)"
echo "== A7F-2: live box, official missing (empty mcp.servers, no openclaw CLI) -> stage2 blocks, reap honest =="
OUT="$(run_case running)"
echo "$OUT" | grep -q 'FATAL=yes' && ok "stage-2 blocks live retirement without official" || bad "stage-2 did not block: $OUT"
echo "$OUT" | grep -q 'REAP=MIGRATION_FAILED' && ok "reap reports THIS run MIGRATION_FAILED" || bad "reap not MIGRATION_FAILED: $OUT"
echo "== A7F-3: missing tool + stale log -> reap empty, fatal honest =="
rm -f "$WORK/box/scripts/ghl-mcp-autostart.sh" "$WORK/box/bundle/scripts/ghl-mcp-autostart.sh" "$WORK/home/.openclaw/scripts/ghl-mcp-autostart.sh"
OUT="$(run_case retired)"
echo "$OUT" | grep -q 'FATAL=yes' && ok "missing tool latches fatal" || bad "missing tool not fatal: $OUT"
echo "$OUT" | grep -q 'REAP=EMPTY' && ok "reap empty (stale cleared at wire entry)" || bad "reap stale: $OUT"
echo ""; echo "  PASS: $PASS    FAIL: $FAIL"
[ "$FAIL" -eq 0 ] || exit 1

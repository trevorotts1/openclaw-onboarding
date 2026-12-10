#!/usr/bin/env bash
# Folded from .github/workflows/skill44-install-path.yml (jobs install-path-wrapper-exec, install-path-core-updates-action, install-path-env-wiring). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: install-path-wrapper-exec
( # step: caf wrapper: exec line correct (no .main suffix)
echo "--- step: "'caf wrapper: exec line correct (no .main suffix)'
set -e
fg_step='caf wrapper: exec line correct (no .main suffix)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-install-path: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
WRAPPER="44-convert-and-flow-operator/tools/engine/caf"
echo "--- Checking $WRAPPER ---"
cat "$WRAPPER"
echo ""
# Must contain the correct entrypoint
if grep -q 'cli_anything\.gohighlevel "$@"' "$WRAPPER"; then
  echo "PASS: exec line uses cli_anything.gohighlevel"
else
  echo "FAIL: exec line missing or wrong in $WRAPPER"
  grep 'cli_anything' "$WRAPPER" || true
  exit 1
fi
# Must NOT contain the stale .main suffix
if grep -q 'cli_anything\.gohighlevel\.main' "$WRAPPER"; then
  echo "FAIL: stale .main suffix found in $WRAPPER (pre-#167 entrypoint)"
  exit 1
fi
echo "PASS: .main suffix absent"
)
( # step: convertandflow wrapper: exec line correct (no .main suffix)
echo "--- step: "'convertandflow wrapper: exec line correct (no .main suffix)'
set -e
fg_step='convertandflow wrapper: exec line correct (no .main suffix)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-install-path: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
WRAPPER="44-convert-and-flow-operator/tools/engine/convertandflow"
echo "--- Checking $WRAPPER ---"
if grep -q 'cli_anything\.gohighlevel "$@"' "$WRAPPER"; then
  echo "PASS: exec line uses cli_anything.gohighlevel"
else
  echo "FAIL: exec line missing or wrong in $WRAPPER"
  grep 'cli_anything' "$WRAPPER" || true
  exit 1
fi
if grep -q 'cli_anything\.gohighlevel\.main' "$WRAPPER"; then
  echo "FAIL: stale .main suffix found in $WRAPPER"
  exit 1
fi
echo "PASS: .main suffix absent"
)
( # step: ghl wrapper: exec line correct (no .main suffix)
echo "--- step: "'ghl wrapper: exec line correct (no .main suffix)'
set -e
fg_step='ghl wrapper: exec line correct (no .main suffix)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-install-path: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
WRAPPER="44-convert-and-flow-operator/tools/engine/ghl"
echo "--- Checking $WRAPPER ---"
if grep -q 'cli_anything\.gohighlevel "$@"' "$WRAPPER"; then
  echo "PASS: exec line uses cli_anything.gohighlevel"
else
  echo "FAIL: exec line missing or wrong in $WRAPPER"
  grep 'cli_anything' "$WRAPPER" || true
  exit 1
fi
if grep -q 'cli_anything\.gohighlevel\.main' "$WRAPPER"; then
  echo "FAIL: stale .main suffix found in $WRAPPER"
  exit 1
fi
echo "PASS: .main suffix absent"
)
( # step: INSTALL.md Action 3: uses cp (single-source wrapper — no inline heredoc)
echo "--- step: "'INSTALL.md Action 3: uses cp (single-source wrapper — no inline heredoc)'
set -e
fg_step='INSTALL.md Action 3: uses cp (single-source wrapper — no inline heredoc)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-install-path: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
INSTALL="44-convert-and-flow-operator/INSTALL.md"
echo "--- Checking Action 3 in $INSTALL ---"
# The single-source fix replaces the heredoc with a cp of the committed wrapper.
# Assert the cp form is present.
if grep -q 'cp.*tools/engine/caf\|cp.*engine.*caf' "$INSTALL"; then
  echo "PASS: Action 3 uses cp (single-source)"
else
  echo "FAIL: Action 3 does not use cp — may still have inline heredoc"
  grep -A5 'Action 3' "$INSTALL" || true
  exit 1
fi
# Assert the stale heredoc exec form is gone.
# Pattern is intentionally narrow: only matches the Python -m invocation form
# (e.g. `-m cli_anything.gohighlevel.main`) so prose references like
# "the gohighlevel.main bug" in CHANGELOG/comments don't false-positive.
if grep -qE '\-m cli_anything\.gohighlevel\.main' "$INSTALL"; then
  echo "FAIL: stale '-m cli_anything.gohighlevel.main' exec form still present in INSTALL.md"
  grep -E '\-m cli_anything\.gohighlevel\.main' "$INSTALL" || true
  exit 1
fi
echo "PASS: no stale -m cli_anything.gohighlevel.main exec form in INSTALL.md"
)
# job: install-path-core-updates-action
( # step: INSTALL.md: sentinel string present in Action 7 block
echo "--- step: "'INSTALL.md: sentinel string present in Action 7 block'
set -e
fg_step='INSTALL.md: sentinel string present in Action 7 block'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-install-path: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
INSTALL="44-convert-and-flow-operator/INSTALL.md"
SENTINEL="skill:44-convert-and-flow-operator:core-update-applied"
echo "--- Checking CORE_UPDATES auto-apply in $INSTALL ---"
if grep -qF "$SENTINEL" "$INSTALL"; then
  echo "PASS: sentinel $SENTINEL found in INSTALL.md"
else
  echo "FAIL: sentinel not found — INSTALL.md is missing the CORE_UPDATES auto-apply (Action 7)"
  echo "Hint: agents on boxes installed without Action 7 will not know Skill 44 exists."
  exit 1
fi
)
( # step: INSTALL.md: CORE_UPDATES block writes to AGENTS.md
echo "--- step: "'INSTALL.md: CORE_UPDATES block writes to AGENTS.md'
set -e
fg_step='INSTALL.md: CORE_UPDATES block writes to AGENTS.md'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-install-path: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
INSTALL="44-convert-and-flow-operator/INSTALL.md"
if grep -q 'AGENTS.md' "$INSTALL" && grep -q 'TOOLS.md' "$INSTALL" && grep -q 'MEMORY.md' "$INSTALL"; then
  echo "PASS: INSTALL.md references AGENTS.md, TOOLS.md, MEMORY.md in CORE_UPDATES block"
else
  echo "FAIL: INSTALL.md missing CORE_UPDATES target file references"
  exit 1
fi
)
( # step: CORE_UPDATES.md: sentinel matches INSTALL.md sentinel
echo "--- step: "'CORE_UPDATES.md: sentinel matches INSTALL.md sentinel'
set -e
fg_step='CORE_UPDATES.md: sentinel matches INSTALL.md sentinel'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-install-path: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
CORE_UPDATES="44-convert-and-flow-operator/CORE_UPDATES.md"
SENTINEL="skill:44-convert-and-flow-operator:core-update-applied"
if grep -qF "$SENTINEL" "$CORE_UPDATES"; then
  echo "PASS: CORE_UPDATES.md sentinel matches"
else
  echo "FAIL: CORE_UPDATES.md sentinel mismatch — install and CORE_UPDATES.md are out of sync"
  exit 1
fi
)
# job: install-path-env-wiring
( # step: Both env scripts exist and are syntactically valid
echo "--- step: "'Both env scripts exist and are syntactically valid'
set -e
fg_step='Both env scripts exist and are syntactically valid'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-install-path: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
WIRE="44-convert-and-flow-operator/tools/engine/wire-ghl-env.sh"
VERIFY="44-convert-and-flow-operator/tools/engine/verify-ghl-live.sh"
for f in "$WIRE" "$VERIFY"; do
  [ -f "$f" ] || { echo "FAIL: missing $f"; exit 1; }
  bash -n "$f" || { echo "FAIL: $f has a syntax error"; exit 1; }
  echo "PASS: $f present + valid"
done
)
( # step: wire-ghl-env.sh: deep-merge fallback + all 5 vars + docker placeholder-replace
echo "--- step: "'wire-ghl-env.sh: deep-merge fallback + all 5 vars + docker placeholder-replace'
set -e
fg_step='wire-ghl-env.sh: deep-merge fallback + all 5 vars + docker placeholder-replace'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-install-path: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
WIRE="44-convert-and-flow-operator/tools/engine/wire-ghl-env.sh"
# JSON deep-merge fallback (config-set-rejects-nested-key path on 2026.5.20+)
grep -q 'JSON deep-merge fallback' "$WIRE" || { echo "FAIL: no JSON deep-merge fallback"; exit 1; }
grep -q "setdefault('env'" "$WIRE" || { echo "FAIL: deep-merge does not target env.vars"; exit 1; }
# All 5 canonical vars wired
for v in GOHIGHLEVEL_API_KEY GOHIGHLEVEL_LOCATION_ID GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN GOHIGHLEVEL_ALLOWED_LOCATION_IDS GOHIGHLEVEL_DRAFT_ONLY; do
  grep -q "wire_var $v" "$WIRE" || { echo "FAIL: $v not wired"; exit 1; }
done
# VPS docker env_file placeholder REPLACE-in-place (not append-after)
grep -q 'removing empty placeholder' "$WIRE" || { echo "FAIL: no empty-placeholder removal"; exit 1; }
grep -q 'replacing existing' "$WIRE" || { echo "FAIL: no in-place replace"; exit 1; }
grep -q 'force-recreate' "$WIRE" || { echo "FAIL: no force-recreate guidance"; exit 1; }
# Mac rescue rule: no gateway restart
grep -qi 'NOT restarting the gateway' "$WIRE" || { echo "FAIL: missing rescue-Mac no-restart note"; exit 1; }
echo "PASS: wire-ghl-env.sh has deep-merge fallback, all 5 vars, placeholder-replace, force-recreate + rescue-Mac notes"
)
( # step: verify-ghl-live.sh: real read, inherited env only, fail-loud, missing-prereqs
echo "--- step: "'verify-ghl-live.sh: real read, inherited env only, fail-loud, missing-prereqs'
set -e
fg_step='verify-ghl-live.sh: real read, inherited env only, fail-loud, missing-prereqs'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-install-path: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
VERIFY="44-convert-and-flow-operator/tools/engine/verify-ghl-live.sh"
grep -q 'workflows list' "$VERIFY" || { echo "FAIL: does not run a workflows read"; exit 1; }
grep -q 'contacts list' "$VERIFY" || { echo "FAIL: no PIT-only fallback read"; exit 1; }
grep -q 'exit 1' "$VERIFY" || { echo "FAIL: no fail-loud exit"; exit 1; }
grep -q 'exit 2' "$VERIFY" || { echo "FAIL: no missing-prereqs exit-2 path"; exit 1; }
# Must NOT hand-source a secrets file before invoking caf (would feed env
# the gateway would not have — defeats the purpose of the gate).
if grep -qE '^\s*source .*secrets/\.env' "$VERIFY"; then
  echo "FAIL: verify gate sources secrets/.env (must use inherited env only)"; exit 1
fi
echo "PASS: verify gate runs a real read on inherited env, fails loud, has exit-2 missing-prereqs path"
)
( # step: Functional: wire-ghl-env.sh exit-2 when required creds absent
echo "--- step: "'Functional: wire-ghl-env.sh exit-2 when required creds absent'
set -e
fg_step='Functional: wire-ghl-env.sh exit-2 when required creds absent'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-install-path: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
WIRE="44-convert-and-flow-operator/tools/engine/wire-ghl-env.sh"
SB="$(mktemp -d)"; mkdir -p "$SB/.openclaw/secrets"
printf '{"version":1}\n' > "$SB/.openclaw/openclaw.json"
printf 'ANTHROPIC_API_KEY=sk-ant-x\n' > "$SB/.openclaw/secrets/.env"
chmod 600 "$SB/.openclaw/secrets/.env"   # sandbox fixture file; QC static requires every .sh that writes secrets/.env to chmod 600 it
set +e
OC_JSON="$SB/.openclaw/openclaw.json" OC_SECRETS_ENV="$SB/.openclaw/secrets/.env" SKILL44_NO_DOCKER_ENV=1 bash "$WIRE" >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -eq 2 ] || { echo "FAIL: expected exit 2 (missing prereqs), got $rc"; exit 1; }
echo "PASS: exit 2 on absent required creds"
)
( # step: Functional: wire-ghl-env.sh deep-merges all 5 vars + replaces docker placeholders
echo "--- step: "'Functional: wire-ghl-env.sh deep-merges all 5 vars + replaces docker placeholders'
set -e
fg_step='Functional: wire-ghl-env.sh deep-merges all 5 vars + replaces docker placeholders'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-install-path: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
WIRE="44-convert-and-flow-operator/tools/engine/wire-ghl-env.sh"
SB="$(mktemp -d)"; mkdir -p "$SB/.openclaw/secrets" "$SB/docker/oc"
printf '{"version":1,"agents":{"defaults":{}}}\n' > "$SB/.openclaw/openclaw.json"
printf 'GOHIGHLEVEL_API_KEY=pit-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\nGOHIGHLEVEL_LOCATION_ID=Loc12345678901234567890\n' > "$SB/.openclaw/secrets/.env"
chmod 600 "$SB/.openclaw/secrets/.env"   # sandbox fixture file; QC static requires every .sh that writes secrets/.env to chmod 600 it
printf 'OPENCLAW_OWNER_NAME=Test\nGOHIGHLEVEL_API_KEY=\nGOHIGHLEVEL_LOCATION_ID=\n' > "$SB/docker/oc/.env"
# openclaw is not installed in CI → forces the JSON deep-merge fallback.
OC_JSON="$SB/.openclaw/openclaw.json" OC_SECRETS_ENV="$SB/.openclaw/secrets/.env" DOCKER_ENV_FILE="$SB/docker/oc/.env" bash "$WIRE"
# Assert all present vars landed in env.vars (python -c avoids YAML heredoc indent traps).
OCJ="$SB/.openclaw/openclaw.json" python3 -c 'import json,os; v=json.load(open(os.environ["OCJ"]))["env"]["vars"]; [__import__("sys").exit("missing env.vars."+k) for k in ("GOHIGHLEVEL_API_KEY","GOHIGHLEVEL_LOCATION_ID","GOHIGHLEVEL_ALLOWED_LOCATION_IDS","GOHIGHLEVEL_DRAFT_ONLY") if not v.get(k)]; assert v["GOHIGHLEVEL_DRAFT_ONLY"]=="true"; assert v["GOHIGHLEVEL_ALLOWED_LOCATION_IDS"]==v["GOHIGHLEVEL_LOCATION_ID"]; print("PASS: openclaw.json env.vars has all present vars via deep-merge")'
# docker .env: no empty placeholder remains; real values present.
if grep -qE '^GOHIGHLEVEL_API_KEY=$' "$SB/docker/oc/.env"; then echo "FAIL: empty placeholder survived"; exit 1; fi
grep -qE '^GOHIGHLEVEL_API_KEY=pit-' "$SB/docker/oc/.env" || { echo "FAIL: real API key not in docker .env"; exit 1; }
grep -qE '^GOHIGHLEVEL_LOCATION_ID=Loc' "$SB/docker/oc/.env" || { echo "FAIL: real location id not in docker .env"; exit 1; }
echo "PASS: docker env_file placeholders replaced in place with real values"
)
( # step: INSTALL.md Action 5 calls wire-ghl-env.sh; Action 6b runs verify-ghl-live.sh
echo "--- step: "'INSTALL.md Action 5 calls wire-ghl-env.sh; Action 6b runs verify-ghl-live.sh'
set -e
fg_step='INSTALL.md Action 5 calls wire-ghl-env.sh; Action 6b runs verify-ghl-live.sh'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-install-path: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
INSTALL="44-convert-and-flow-operator/INSTALL.md"
grep -q 'wire-ghl-env.sh' "$INSTALL" || { echo "FAIL: INSTALL.md does not call wire-ghl-env.sh"; exit 1; }
grep -q 'verify-ghl-live.sh' "$INSTALL" || { echo "FAIL: INSTALL.md does not run verify-ghl-live.sh (Action 6b)"; exit 1; }
grep -qi 'installed-with-missing-prereqs' "$INSTALL" || { echo "FAIL: INSTALL.md missing the missing-prereqs handling"; exit 1; }
echo "PASS: INSTALL.md wires env (Action 5) + runs fail-loud verify (Action 6b)"
)
( # step: Root install.sh: Step 14e wires env + runs verify
echo "--- step: "'Root install.sh: Step 14e wires env + runs verify'
set -e
fg_step='Root install.sh: Step 14e wires env + runs verify'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-install-path: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
ROOT="install.sh"
grep -q 'install_skill_44_convert_and_flow_operator_env' "$ROOT" || { echo "FAIL: install.sh has no Step 14e env-wiring function"; exit 1; }
grep -q 'wire-ghl-env.sh' "$ROOT" || { echo "FAIL: install.sh does not invoke wire-ghl-env.sh"; exit 1; }
grep -q 'verify-ghl-live.sh' "$ROOT" || { echo "FAIL: install.sh does not invoke verify-ghl-live.sh"; exit 1; }
echo "PASS: install.sh Step 14e wires env + runs fail-loud verify"
)

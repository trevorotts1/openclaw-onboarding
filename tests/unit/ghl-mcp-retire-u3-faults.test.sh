#!/usr/bin/env bash
# tests/unit/ghl-mcp-retire-u3-faults.test.sh
#
# U3 regression tests for the 2026-12-31 fleet-roll GHL retirement faults:
#   A  an unknown flag refuses (exit 2) and starts nothing — never falls
#      through to the start path
#   B  the GHL LOCATION ID is NOT a secret: old configs carrying GHL_LOCATION_ID
#      matching openclaw.json's GOHIGHLEVEL_LOCATION_ID retire cleanly
#   C  a refused archive names the matched file and the secret LABEL, never the
#      value; the failure receipt carries the same names
#   D  a VERIFIED_OFF receipt whose archive.path is missing reads as NOT retired:
#      --status says RETIRE_RECEIPT_PENDING, the runtime gate names the
#      re-archive command, --retire re-archives + rewrites the receipt, and a
#      second run is a no-op
#
# HERMETIC: every supervisor is a PATH stub in a throwaway sandbox; nothing
# outside it is read or written. No real service, box or credential is touched.
set -u

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AUTOSTART="$REPO_ROOT/scripts/ghl-mcp-autostart.sh"
ASSERT="$REPO_ROOT/scripts/ghl-mcp-assert-runtime.sh"
PATHS_LIB="$REPO_ROOT/scripts/lib/ghl-mcp-paths.sh"
BASE="${GHL_U3_TEST_ROOT:-${TMPDIR:-/tmp}/ghl-u3-test}"

PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); printf 'PASS %s\n' "$1"; }
fail() { FAIL=$((FAIL+1)); printf 'FAIL %s\n' "$1" >&2; }

[ -f "$AUTOSTART" ] || { echo "missing $AUTOSTART" >&2; exit 1; }
[ -f "$ASSERT" ] || { echo "missing $ASSERT" >&2; exit 1; }
[ -f "$PATHS_LIB" ] || { echo "missing $PATHS_LIB" >&2; exit 1; }
mkdir -p "$BASE" || exit 1
WORK="$(mktemp -d "$BASE/ghl-u3.XXXXXX")" || exit 1
trap 'rm -rf "$WORK"' EXIT

# ── stubs ───────────────────────────────────────────────────────────────────
mkdir -p "$WORK/bin"
cat > "$WORK/bin/launchctl" <<'STUB'
#!/bin/sh
S="${LAUNCHCTL_STATE:?}"; mkdir -p "$S"
case "$1" in
  print)
    label="${2##*/}"
    [ -f "$S/loaded.$label" ] && exit 0
    exit 1 ;;
  print-disabled)
    printf 'disabled services = {\n'
    printf '\t"com.clawd.ghl-mcp" => %s\n' "$(cat "$S/ovr.com.clawd.ghl-mcp" 2>/dev/null || echo enabled)"
    printf '\t"com.clawd.ghl-mcp-probe" => %s\n' "$(cat "$S/ovr.com.clawd.ghl-mcp-probe" 2>/dev/null || echo enabled)"
    printf '}\n'
    exit 0 ;;
  bootout)
    if [ -n "${3:-}" ] && [ -f "${3:-}" ]; then label="$(basename "$3" .plist)"; else label="${2##*/}"; fi
    rm -f "$S/loaded.$label"; exit 0 ;;
  disable) printf 'disabled\n' > "$S/ovr.${2##*/}"; exit 0 ;;
esac
exit 0
STUB
cat > "$WORK/bin/pm2" <<'STUB'
#!/bin/sh
S="${PM2_STATE:?}"; mkdir -p "$S"
case "$1" in
  jlist)
    if [ -f "$S/app" ]; then printf '[{"name":"ghl-community-mcp","pm2_env":{}}]\n'; else printf '[]\n'; fi ;;
  delete) rm -f "$S/app" ;;
  save)   touch "$S/saved" ;;
esac
exit 0
STUB
cat > "$WORK/bin/crontab" <<'STUB'
#!/bin/sh
S="${CRON_STATE:?}"; mkdir -p "$S"
case "$1" in
  -l) [ -f "$S/table" ] && cat "$S/table" || exit 1 ;;
  -)  cat > "$S/table" ;;
esac
exit 0
STUB
cat > "$WORK/bin/openclaw" <<'STUB'
#!/bin/sh
S="${OC_STATE:?}"; mkdir -p "$S"
case "$1 $2" in
  "cron list")   [ -f "$S/cron" ] && cat "$S/cron" || echo "No cron jobs." ;;
  "cron delete") rm -f "$S/cron" ;;
  "mcp list")    echo "ghl-mcp  https://example.invalid/mcp" ;;
esac
exit 0
STUB
for _s in lsof ps pgrep curl; do printf '#!/bin/sh\nexit 0\n' > "$WORK/bin/$_s"; done
printf '#!/bin/sh\nexit 1\n' > "$WORK/bin/curl"
chmod +x "$WORK/bin/"*

SECRET_VALUE='pit-secret-value-0123456789'
LOC_VALUE='loc-fixture-9f3a2b'

make_box() {  # make_box <dir>
  local W="$1" H="$1/home" OC="$1/home/.openclaw"
  mkdir -p "$H" "$OC/scripts/lib" "$OC/config" "$OC/mcp-servers/ghl-community-mcp/dist" \
           "$OC/mcp-servers/ghl-community-mcp/node_modules/foo" \
           "$W/logs" "$W/lc" "$W/pm2" "$W/cron" "$W/oc" "$H/Library/LaunchAgents"
  cp "$AUTOSTART" "$OC/scripts/ghl-mcp-autostart.sh"
  cp "$ASSERT" "$OC/scripts/ghl-mcp-assert-runtime.sh"
  cp "$PATHS_LIB" "$OC/scripts/lib/ghl-mcp-paths.sh"

  cat > "$OC/config/ghl-mcp-pin.env" <<'PIN'
GHL_MCP_VETTED_COMMIT="0e417166569064f5ccc3c694f745dbb74004852b"
GHL_MCP_PIN_VETTED_VERDICT="CLEAN"
GHL_MCP_TOOL_PROFILE="curated"
GHL_MCP_REPO_URL="https://example.invalid/ghl-mirror.git"
GHL_MCP_PORT="18765"
GHL_MCP_BIND_HOST="127.0.0.1"
PIN

  local M="$OC/mcp-servers/ghl-community-mcp"
  echo "source tree" > "$M/README.md"
  echo "console.log('ok')" > "$M/dist/main.js"
  printf 'GHL_API_KEY=%s\nGHL_LOCATION_ID=%s\n' "$SECRET_VALUE" "$LOC_VALUE" > "$M/.env"
  printf 'GHL_API_KEY=%s\n' "$SECRET_VALUE" > "$M/.ghl-mcp.env"
  # old community-MCP configs carrying the same location id as openclaw.json
  printf 'module.exports = { env: { GHL_LOCATION_ID: "%s" } }\n' "$LOC_VALUE" > "$M/ecosystem.config.js"
  printf '#!/bin/sh\nGHL_LOCATION_ID=%s\n' "$LOC_VALUE" > "$M/start-server.sh"
  echo "x" > "$M/node_modules/foo/index.js"
  echo '{"commit":"0e417166569064f5ccc3c694f745dbb74004852b"}' > "$M/.ghl-mcp-build.json"
  printf '#!/bin/sh\nwhile true; do :; done\n' > "$M/.ghl-mcp-supervise.sh"

  printf '<plist><dict><key>Label</key><string>com.clawd.ghl-mcp</string><key>RunAtLoad</key><true/></dict></plist>\n' \
    > "$H/Library/LaunchAgents/com.clawd.ghl-mcp.plist"
  printf '<plist><dict><key>Label</key><string>com.clawd.ghl-mcp-probe</string></dict></plist>\n' \
    > "$H/Library/LaunchAgents/com.clawd.ghl-mcp-probe.plist"
  touch "$W/lc/loaded.com.clawd.ghl-mcp"
  touch "$W/pm2/app"
  printf '*/15 * * * * bash x --once --heal # managed:ghl-mcp-probe\n@reboot PM2_HOME=x pm2 resurrect # managed:ghl-mcp-pm2-resurrect\n' \
    > "$W/cron/table"
  printf '{"mcp":{"servers":{"ghl-mcp":{}}},"env":{"vars":{"GOHIGHLEVEL_API_KEY":"%s","GOHIGHLEVEL_LOCATION_ID":"%s"}}}\n' \
    "$SECRET_VALUE" "$LOC_VALUE" > "$OC/openclaw.json"
}

run_as() {  # run_as <box> <extra env> [script args...]
  local W="$1" extra="${2:-}"
  shift 2
  env -i \
    PATH="$WORK/bin:/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/opt/homebrew/bin" \
    HOME="$W/home" OPENCLAW_ROOT="$W/home/.openclaw" \
    GHL_MCP_UNAME_S=Darwin GHL_MCP_PLATFORM_OVERRIDE=mac \
    GHL_MCP_DIR="$W/home/.openclaw/mcp-servers/ghl-community-mcp" \
    GHL_MCP_LOG_DIR_OVERRIDE="$W/logs" PM2_HOME="$W/pm2" \
    LAUNCHCTL_STATE="$W/lc" PM2_STATE="$W/pm2" CRON_STATE="$W/cron" OC_STATE="$W/oc" \
    ${extra} \
    bash "$W/home/.openclaw/scripts/ghl-mcp-autostart.sh" "$@"
}

run_verify() {  # run_verify <box>
  local W="$1"
  env -i \
    PATH="$WORK/bin:/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/opt/homebrew/bin" \
    HOME="$W/home" OPENCLAW_ROOT="$W/home/.openclaw" \
    GHL_MCP_UNAME_S=Darwin GHL_MCP_PLATFORM_OVERRIDE=mac \
    GHL_MCP_DIR="$W/home/.openclaw/mcp-servers/ghl-community-mcp" \
    GHL_MCP_LOG_DIR_OVERRIDE="$W/logs" PM2_HOME="$W/pm2" \
    GHL_MCP_PLIST="$W/home/Library/LaunchAgents/com.clawd.ghl-mcp.plist" \
    GHL_MCP_PROBE_PLIST="$W/home/Library/LaunchAgents/com.clawd.ghl-mcp-probe.plist" \
    GHL_MCP_OC_JSON="$W/home/.openclaw/openclaw.json" \
    GHL_MCP_SYSTEMD_UNIT="$W/no-such.service" \
    GHL_MCP_RETIREMENT_RECEIPT="$W/home/.openclaw/.retired/ghl-mcp-retirement.json" \
    GHL_MCP_RETIREMENT_FAIL_RECEIPT="$W/home/.openclaw/.retired/ghl-mcp-migration-failed.json" \
    GHL_MCP_ARCHIVE_ROOT="$W/home/.openclaw/.retired" \
    bash "$W/home/.openclaw/scripts/ghl-mcp-assert-runtime.sh" 2>&1
}

status_of() { printf '%s\n' "$1" | grep -E '^STATUS:' | tail -1; }
arc_of()    { ls -d "$1"/home/.openclaw/.retired/archive-* 2>/dev/null | head -1; }

# ── A. unknown flag refuses, starts nothing ─────────────────────────────────
BOX="$WORK/box-a"; make_box "$BOX"
OUT="$(run_as "$BOX" "" --bogus 2>&1)"; RC=$?
S="$(status_of "$OUT")"
[ "$RC" = "2" ] && pass "(A1) unknown flag exits 2" || fail "(A1) unknown flag rc=$RC ($S)"
case "$S" in
  *UNKNOWN_ARGUMENT*) pass "(A2) STATUS names UNKNOWN_ARGUMENT" ;;
  *) fail "(A2) unknown flag produced no UNKNOWN_ARGUMENT status: '$S'" ;;
esac
case "$OUT" in
  *START_REFUSED_RETIRED*) fail "(A3) unknown flag fell through to the start path" ;;
  *) pass "(A3) unknown flag never reaches the start path" ;;
esac
[ -f "$BOX/home/Library/LaunchAgents/com.clawd.ghl-mcp.plist" ] && [ ! -e "$BOX/home/.openclaw/.retired" ] \
  && pass "(A4) unknown flag touched nothing" || fail "(A4) unknown flag changed the box"

# ── B. location id is not a secret; old configs carrying it archive cleanly ──
BOX="$WORK/box-b"; make_box "$BOX"
OUT="$(run_as "$BOX" "" --retire 2>&1)"; RC=$?
S="$(status_of "$OUT")"
case "$S" in
  *RETIRED_VERIFIED_OFF*) pass "(B1) old config with GHL_LOCATION_ID retires to VERIFIED_OFF" ;;
  *) fail "(B1) location-id config blocked retirement: '$S' (rc=$RC)" ;;
esac
[ "$RC" = "0" ] && pass "(B2) exit 0" || fail "(B2) rc=$RC"
ARCB="$(arc_of "$BOX")"
if [ -n "$ARCB" ] && [ -d "$ARCB" ]; then
  pass "(B3) archive created"
  grep -rIlF -- "$LOC_VALUE" "$ARCB" 2>/dev/null | grep -q . \
    && pass "(B4) the old GHL_LOCATION_ID config was archived (not treated as a secret)" \
    || fail "(B4) the old config was not archived"
  grep -rIlF -- "$SECRET_VALUE" "$ARCB" 2>/dev/null | grep -q . \
    && fail "(B5) the live API key reached the archive" \
    || pass "(B5) the live API key is absent from the archive"
else
  fail "(B3) no archive produced"
fi

# ── C. refused archive names the file and the LABEL, never the value ─────────
BOX="$WORK/box-c"; make_box "$BOX"
MC="$BOX/home/.openclaw/mcp-servers/ghl-community-mcp"
echo "const k='$SECRET_VALUE'" > "$MC/dist/leak.js"
echo '{}' > "$MC/credentials.json"
OUT="$(run_as "$BOX" "" --retire 2>&1)"; RC=$?
S="$(status_of "$OUT")"
case "$S" in
  *MIGRATION_FAILED*) pass "(C1) live value still refuses the archive" ;;
  *) fail "(C1) leak not refused: '$S'" ;;
esac
[ "$RC" = "1" ] && pass "(C2) refusal exits 1" || fail "(C2) rc=$RC"
case "$OUT" in
  *"secret-scan: live value from GHL_API_KEY found in tree/dist/leak.js"*)
    pass "(C3) scan names the matched file and label (GHL_API_KEY)" ;;
  *) fail "(C3) scan did not name file+label" ;;
esac
case "$OUT" in
  *"credential-shaped file tree/credentials.json"*)
    pass "(C4) scan names a credential-shaped file" ;;
  *) fail "(C4) scan did not name credentials.json" ;;
esac
case "$OUT" in
  *"$SECRET_VALUE"*) fail "(C5) scan printed the secret value" ;;
  *) pass "(C5) the secret value is not printed" ;;
esac
RCPT="$BOX/home/.openclaw/.retired/ghl-mcp-migration-failed.json"
if [ -f "$RCPT" ]; then
  grep -q 'archive-secret-risk' "$RCPT" && pass "(C6) receipt stage archive-secret-risk" || fail "(C6) receipt stage missing"
  grep -q 'tree/dist/leak.js' "$RCPT" && grep -q 'GHL_API_KEY' "$RCPT" \
    && pass "(C7) receipt names the file and label" || fail "(C7) receipt does not name file+label"
  grep -qF "$SECRET_VALUE" "$RCPT" && fail "(C8) receipt contains the secret value" || pass "(C8) receipt is secret-free"
else
  fail "(C6) no failure receipt written"
fi

# ── D. a receipt whose archive is missing reads as NOT retired ────────────────
BOX="$WORK/box-d"; make_box "$BOX"
OUT="$(run_as "$BOX" "" --retire 2>&1)"; RC=$?
ARCD="$(arc_of "$BOX")"
[ "$RC" = "0" ] && [ -n "$ARCD" ] && [ -d "$ARCD" ] \
  && pass "(D1) first retirement VERIFIED_OFF with an archive" \
  || fail "(D1) first retirement failed: $(status_of "$OUT") rc=$RC"
rm -rf "$ARCD"
OUT="$(run_as "$BOX" "" --status 2>&1)"; S="$(status_of "$OUT")"
case "$S" in
  *RETIRE_RECEIPT_PENDING*) pass "(D2) --status reports RETIRE_RECEIPT_PENDING when the archive is gone" ;;
  *) fail "(D2) --status: '$S'" ;;
esac
case "$S" in
  *"does not exist"*) pass "(D3) --status names the missing archive path" ;;
  *) fail "(D3) --status does not name the missing archive: '$S'" ;;
esac
OUTV="$(run_verify "$BOX")"; RCV=$?
[ "$RCV" = "3" ] && printf '%s' "$OUTV" | grep -q 'which does not exist' \
  && pass "(D4) the runtime gate still refuses a missing archive (check stays strict)" \
  || fail "(D4) verifier rc=$RCV (expected 3) $(printf '%s' "$OUTV" | grep -E 'VERDICT|FAIL' | head -2)"
printf '%s' "$OUTV" | grep -q 'ghl-mcp-autostart.sh --retire' \
  && pass "(D5) the runtime gate names the re-archive command" \
  || fail "(D5) verifier does not point at the re-archive command"

OUT="$(run_as "$BOX" "" --retire 2>&1)"; RC=$?; S="$(status_of "$OUT")"
case "$S" in
  *RETIRED_VERIFIED_OFF*) pass "(D6) --retire no longer short-circuits: re-archives to VERIFIED_OFF" ;;
  *) fail "(D6) --retire after missing archive: '$S' (rc=$RC)" ;;
esac
[ "$RC" = "0" ] && pass "(D7) re-archive exits 0" || fail "(D7) rc=$RC"
NEWARC="$(arc_of "$BOX")"
if [ -n "$NEWARC" ] && [ -d "$NEWARC" ]; then
  python3 -I -c 'import json,os,sys; d=json.load(open(sys.argv[1])); p=(d.get("archive") or {}).get("path",""); sys.exit(0 if d.get("final_state")=="VERIFIED_OFF" and p and os.path.isdir(p) else 1)' \
    "$BOX/home/.openclaw/.retired/ghl-mcp-retirement.json" 2>/dev/null \
    && pass "(D8) new receipt records VERIFIED_OFF and an existing archive.path" \
    || fail "(D8) new receipt does not name an existing archive"
else
  fail "(D8) no new archive after re-archive"
fi
OUTV="$(run_verify "$BOX")"; RCV=$?
[ "$RCV" = "0" ] && printf '%s' "$OUTV" | grep -q 'RETIRED_OK' \
  && pass "(D9) verifier is green again (RETIRED_OK)" \
  || fail "(D9) verifier after re-archive rc=$RCV"
N_BEFORE="$(ls -d "$BOX"/home/.openclaw/.retired/archive-* 2>/dev/null | wc -l | tr -d ' ')"
OUT="$(run_as "$BOX" "" --retire 2>&1)"; RC=$?
N_AFTER="$(ls -d "$BOX"/home/.openclaw/.retired/archive-* 2>/dev/null | wc -l | tr -d ' ')"
[ "$RC" = "0" ] && [ "$N_BEFORE" = "$N_AFTER" ] \
  && pass "(D10) a second --retire is a no-op (archive count $N_BEFORE -> $N_AFTER)" \
  || fail "(D10) second --retire rc=$RC archives $N_BEFORE -> $N_AFTER"

echo ""
echo "ghl-mcp-retire-u3-faults: $PASS passed, $FAIL failed"
[ "$FAIL" = "0" ] || exit 1
exit 0

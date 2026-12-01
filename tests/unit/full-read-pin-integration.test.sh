#!/usr/bin/env bash
# tests/unit/full-read-pin-integration.test.sh
# FULL-READ, NO-SKIP RULE pin: integration regressions.
#  1. The REAL _strip_update_pending_sections (extracted verbatim from
#     update-skills.sh) must NOT eat the "FULL-READ-NO-SKIP BOTTOM BEGIN" marker
#     that sits right after an UPDATE PENDING flag (hazard H2).
#  2. update-skills.sh / install.sh / apply-fleet-standards.sh / the keeper
#     files carry the wiring (static drift checks).
set -uo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
UPDATER="$REPO_ROOT/update-skills.sh"
PIN="$REPO_ROOT/scripts/pin-full-read-rule.py"
PASS=0; FAIL=0
ok()  { PASS=$((PASS+1)); echo "  ok   $1"; }
bad() { FAIL=$((FAIL+1)); echo "  FAIL $1"; }
WORK="$(mktemp -d -t full-read-pin-it-XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

awk '$0 == "_strip_update_pending_sections() {" {p=1} p {print} p && $0 == "}" {exit}' "$UPDATER" > "$WORK/strip.inc"
[ -s "$WORK/strip.inc" ] || { echo "FATAL: cannot extract _strip_update_pending_sections"; exit 2; }
# shellcheck source=/dev/null
source "$WORK/strip.inc"

echo "== H2: pending-flag strip keeps the BOTTOM BEGIN marker =="
F="$WORK/AGENTS.md"
printf '# Agent\nbody\n' > "$F"
OC_ROOT="$WORK/oc" python3 "$PIN" --file "$F" >/dev/null
# the flag lands where the old writer put it: at EOF, directly above the BOTTOM block
python3 - "$F" <<'PY'
import sys
p = sys.argv[1]
t = open(p, encoding="utf-8").read()
i = t.index("<!-- FULL-READ-NO-SKIP BOTTOM BEGIN -->")
t = t[:i] + "## UPDATE PENDING -- Skill Update to v0\nold flag body line\n" + t[i:]
open(p, "w", encoding="utf-8").write(t)
PY
_strip_update_pending_sections "$F" >/dev/null 2>&1
b=$(grep -c '^<!-- FULL-READ-NO-SKIP BOTTOM BEGIN -->$' "$F"); e=$(grep -c '^<!-- FULL-READ-NO-SKIP BOTTOM END -->$' "$F")
[ "$b" = 1 ] && [ "$e" = 1 ] && ok "BOTTOM BEGIN/END both survive the strip (BEGIN=$b END=$e)" || bad "BOTTOM markers damaged (BEGIN=$b END=$e)"
grep -q 'old flag body line' "$F" && bad "stale flag body was not removed" || ok "stale flag body removed"
OC_ROOT="$WORK/oc" python3 "$PIN" --file "$F" --check >/dev/null && ok "file still pinned after strip" || bad "file not pinned after strip"

echo "== install.sh Step 10 strip regex carries the same fix =="
grep -q '<!--\[^\\n\]\*\\b(?:BEGIN|END)\\b' "$REPO_ROOT/install.sh" && ok "install.sh regex stops at any BEGIN/END marker comment" || bad "install.sh regex not updated"

echo "== static wiring =="
grep -q '_full_read_pin_apply --all' "$UPDATER" && ok "update-skills.sh runs the pinner" || bad "update-skills.sh missing pinner call"
awk '/_full_read_pin_apply --all/{n++} END{exit !(n>=3)}' "$UPDATER" && ok "pinner runs before link_shared, after the flag, and in the fast path" || bad "expected >=3 pinner calls"
grep -q 'FULL-READ-PIN-BEGIN' "$UPDATER" && grep -q '<<< UPDATE-PENDING-FLAG-LIFECYCLE-END' "$UPDATER" && ok "pin block present after the flag lifecycle" || bad "pin block missing"
awk '/UPDATE-PENDING-FLAG-LIFECYCLE-END/{a=NR} /FULL-READ-PIN-BEGIN/{b=NR} END{exit !(b>a && a>0)}' "$UPDATER" && ok "pin block comes AFTER the last AGENTS.md writer" || bad "pin block is not after the flag lifecycle"
grep -q '_full_read_pin_probe || \[ "\$?" -ne 1 \] || _CONVERGENCE_TRIGGERS' "$UPDATER" && ok "convergence trigger registered" || bad "convergence trigger missing"
grep -q 'pin-full-read-rule.py' "$REPO_ROOT/install.sh" && ok "install.sh ships and runs the pinner" || bad "install.sh missing pinner"
grep -q 'pin-full-read-rule.py' "$REPO_ROOT/scripts/apply-fleet-standards.sh" && ok "apply-fleet-standards.sh pins at the end" || bad "apply-fleet-standards.sh missing pin"
grep -q 'install-full-read-pin.sh' "$UPDATER" && ok "update-skills.sh installs the Mac keeper" || bad "update-skills.sh missing keeper install"
[ -x "$REPO_ROOT/platform/mac/full-read-pin/install-full-read-pin.sh" ] && ok "keeper installer is executable" || bad "keeper installer not executable"
if command -v plutil >/dev/null 2>&1; then
  plutil -lint "$REPO_ROOT/platform/mac/full-read-pin/com.openclaw.full-read-pin.plist.template" >/dev/null && ok "plist template passes plutil -lint" || bad "plist template invalid"
fi
bash -n "$REPO_ROOT/platform/mac/full-read-pin/install-full-read-pin.sh" && bash -n "$REPO_ROOT/scripts/full-read-pin-tick.sh" && ok "keeper scripts parse" || bad "keeper scripts do not parse"

echo "== tick wrapper runs the pinner with no model =="
mkdir -p "$WORK/oc" "$WORK/ocscripts"
cp "$PIN" "$REPO_ROOT/scripts/full-read-no-skip-rule.md" "$REPO_ROOT/scripts/full-read-pin-tick.sh" "$WORK/ocscripts/"
printf '# root\n' > "$WORK/oc/AGENTS.md"
OC_ROOT="$WORK/oc" bash "$WORK/ocscripts/full-read-pin-tick.sh" >/dev/null 2>&1
OC_ROOT="$WORK/oc" python3 "$PIN" --file "$WORK/oc/AGENTS.md" --check >/dev/null && ok "tick pinned the box root AGENTS.md" || bad "tick did not pin"

echo "== step gate: status is assigned BEFORE the gate reads it =="
GATE_LN="$(grep -n 'if \[ "\${_FULLREADPIN_STATUS:-ok}" != "ok" \]' "$UPDATER" | head -1 | cut -d: -f1)"
SET_LN="$(grep -n '_FULLREADPIN_STATUS="fail"' "$UPDATER" | head -1 | cut -d: -f1)"
STOP_LN="$(grep -n 'CONTENT-COMPLETENESS GATE FAILED' "$UPDATER" | head -1 | cut -d: -f1)"
[ -n "$GATE_LN" ] && [ -n "$SET_LN" ] && [ "$SET_LN" -lt "$GATE_LN" ] && ok "status assigned (line $SET_LN) before the gate check (line $GATE_LN)" || bad "status assigned after the gate check ($SET_LN vs $GATE_LN)"
[ -n "$STOP_LN" ] && [ "$GATE_LN" -lt "$STOP_LN" ] && ok "gate check precedes the gate exit" || bad "gate check is not before the gate exit"
awk '/^  _STEP_GATE_FAILS=""/{a=NR} /_FULLREADPIN_STATUS="ok"      #/{b=NR} END{exit !(a>0 && b>a)}' "$UPDATER" && ok "status initialised with the other latches" || bad "status not initialised"

echo "== probe: zero files is NOT a pass; custom root honoured =="
EMPTY="$WORK/emptyroot"; mkdir -p "$EMPTY"
OC_ROOT="$EMPTY" python3 "$PIN" --all --check >/dev/null 2>&1; RC=$?
[ "$RC" -eq 3 ] && ok "--all --check with zero files exits 3 (not judged)" || bad "zero files exit was $RC, expected 3"
awk '$0 == "_full_read_pin_script() {" {p=1} p {print} p && $0 == "}" {p=0} $0 == "_full_read_pin_probe() {" {q=1} q {print} q && $0 == "}" {q=0}' "$UPDATER" > "$WORK/probe.inc"
(
  source "$WORK/probe.inc"
  EXTRACTED_DIR="$REPO_ROOT"; HOME="$WORK/nohome"; mkdir -p "$HOME"
  OC_CONFIG="$EMPTY"; _full_read_pin_probe; r1=$?
  CUSTOM="$WORK/custom-root"; mkdir -p "$CUSTOM"; printf '# a\n' > "$CUSTOM/AGENTS.md"
  OC_CONFIG="$CUSTOM"; _full_read_pin_probe; r2=$?
  python3 "$PIN" --file "$CUSTOM/AGENTS.md" >/dev/null
  _full_read_pin_probe; r3=$?
  echo "$r1 $r2 $r3" > "$WORK/probe.out"
)
[ "$(cat "$WORK/probe.out")" = "2 1 0" ] && ok "probe: empty root=2 (not judged), custom root unpinned=1, pinned=0 (HOME elsewhere)" || bad "probe results: $(cat "$WORK/probe.out")"

echo "== tick finds the box root from its own location =="
mkdir -p "$WORK/box/scripts" "$WORK/h2"
cp "$PIN" "$REPO_ROOT/scripts/full-read-no-skip-rule.md" "$REPO_ROOT/scripts/full-read-pin-tick.sh" "$WORK/box/scripts/"
printf '# root\n' > "$WORK/box/AGENTS.md"
env -u OC_ROOT HOME="$WORK/h2" bash "$WORK/box/scripts/full-read-pin-tick.sh" >/dev/null 2>&1
env -u OC_ROOT HOME="$WORK/h2" OC_ROOT="$WORK/box" python3 "$PIN" --file "$WORK/box/AGENTS.md" --check >/dev/null && ok "tick pinned a root that is neither HOME nor /data" || bad "tick missed a custom root"

echo "== keeper plist: label is substitutable =="
grep -q '<string>__LABEL__</string>' "$REPO_ROOT/platform/mac/full-read-pin/com.openclaw.full-read-pin.plist.template" && ok "template carries __LABEL__" || bad "template hardcodes the label"
awk "/<<'PYEOF'/{p=1;next} /^PYEOF/{p=0} p" "$REPO_ROOT/platform/mac/full-read-pin/install-full-read-pin.sh" > "$WORK/subst.py"
python3 "$WORK/subst.py" "$REPO_ROOT/platform/mac/full-read-pin/com.openclaw.full-read-pin.plist.template" "$WORK/out.plist" /usr/bin/python3 /x/pin.py /x/log "    <string>/x/AGENTS.md</string>" "com.example.adopted" "/x/root"
grep -q '<string>com.example.adopted</string>' "$WORK/out.plist" && ! grep -q '<string>[^<]*__[A-Z_]*__' "$WORK/out.plist" && ok "FULL_READ_PIN_LABEL lands in the generated plist, no placeholder left" || bad "label override not substituted"
command -v plutil >/dev/null 2>&1 && { plutil -lint "$WORK/out.plist" >/dev/null && ok "generated plist lints" || bad "generated plist invalid"; }
grep -q '<string>/x/root</string>' "$WORK/out.plist" && ok "OC_ROOT handed to the keeper" || bad "keeper OC_ROOT missing"

echo ""
echo "full-read-pin-integration: PASS=$PASS FAIL=$FAIL"
[ "$FAIL" -eq 0 ]

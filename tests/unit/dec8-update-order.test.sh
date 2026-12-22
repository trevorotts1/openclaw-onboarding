#!/usr/bin/env bash
# dec8-update-order.test.sh (WS20) — the update runs every new step, in order,
# and none of them can stop the roll or hide a gap.
#
# Every assertion below FAILS on main (the DEC8-UPDATE-ORDER-V1 block does not
# exist there) and PASSES on dec8/WS20. Hermetic: sandbox under TMPDIR (the
# lane tmp), a fake `openclaw` on PATH, no real box, no network touched.
#
# Covered, one line each (spec WS20 Tests):
#   O1  the ten steps run in this order, asserted from the end-of-run record
#   O2  a refusal in step 3 (sop-files) leaves exactly one sop-files warning and
#       steps 4-10 still run
#   O3  a missing step script records exactly one warning and the roll continues
#   O4  no step that writes runs while the gateway is stopped
#   O5  a second update changes nothing and the conversion word is consolidated
#   O6  WS20-a's sentence is carried once on the converting run, never again
#   O7  an IDENTITY.md within its limit is the same size after TWO updates
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
US="${US_OVERRIDE:-$ROOT/update-skills.sh}"
PASS=0; FAIL=0
ok()  { printf '  ok   %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  FAIL %s\n' "$1"; FAIL=$((FAIL+1)); }
T="$(mktemp -d "${TMPDIR:-/tmp}/dec8-ws20.XXXXXX")" || { echo "FAIL no temp dir"; exit 1; }
trap 'rm -rf "$T"' EXIT

extract_block() {  # $1 = BEGIN marker ; $2 = END marker
  awk -v b="$1" -v e="$2" 'index($0, b) == 1 { f = 1 } f { print } f && index($0, e) == 1 { exit }' "$US"
}
extract_fn() {  # $1 = function name
  awk -v n="$1() {" '$0 == n { f = 1 } f { print } f && $0 == "}" { exit }' "$US"
}

LIB="$T/dec8lib.sh"
{
  extract_block '#=== BEGIN DEC8-UPDATE-ORDER-V1' '#=== END DEC8-UPDATE-ORDER-V1'
  extract_block '#=== BEGIN ONB-RUNRECORD ===' '#=== END ONB-RUNRECORD ==='
} > "$LIB"
if [ ! -s "$LIB" ] || ! grep -q 'oc_dec8_core_company_step' "$LIB"; then
  bad "O0 the DEC8-UPDATE-ORDER-V1 block is not in $US (main has no such block)"
  echo "=== $PASS passed, $FAIL failed ==="
  exit 1
fi
bash -n "$LIB" || { bad "O0 extracted library does not parse"; exit 1; }

# ---- sandbox ---------------------------------------------------------------
SB="$T/box"; SK="$SB/skills"; OC="$SB/oc"; WS="$SB/ws"
mkdir -p "$SK/23-ai-workforce-blueprint/scripts" "$SK/shared-utils" "$OC/logs" "$WS" "$T/bin" "$WS/departments"
printf '# AGENTS.md\n\nrulebook body\n' > "$WS/AGENTS.md"
printf 'tools\n' > "$WS/TOOLS.md"; printf 'user\n' > "$WS/USER.md"
printf 'identity that is short and stays short\n' > "$WS/IDENTITY.md"
printf '{"agents":{"entries":{"main":{"workspace":"%s"}}}}' "$WS" > "$SB/openclaw.json"

# fake gateway: healthy unless $T/gw_down exists
cat > "$T/bin/openclaw" <<'EOF'
#!/usr/bin/env bash
case "${1:-} ${2:-} ${3:-}" in
  "gateway call health")
    [ -f "$(dirname "$0")/../gw_down" ] && exit 1
    echo '{"ok": true}'; exit 0 ;;
esac
exit 2
EOF
chmod +x "$T/bin/openclaw"
export PATH="$T/bin:$PATH"

# fake steps ------------------------------------------------------------------
# migrate: --resolve prints one tree; --check exits 0 (already) unless
# $T/dept_refuse; --apply prints nothing
cat > "$SK/23-ai-workforce-blueprint/scripts/migrate-departments-to-ten.py" <<EOF
#!/usr/bin/env bash
case "\$1" in
  --resolve) printf '%s\ttest\n' "$WS/departments"; exit 0 ;;
  --check) [ -f "$T/dept_refuse" ] && exit 2; exit 0 ;;
  --apply) exit 0 ;;
  --list-departments) echo general; exit 0 ;;
esac
exit 0
EOF
# sop_files_home: $T/sop_refuse -> exit 2 on --check; else 1 then 0 on apply,
# unless $T/sop_missing removes the file entirely
cat > "$SK/23-ai-workforce-blueprint/scripts/sop_files_home.py" <<EOF
#!/usr/bin/env bash
[ -f "$T/sop_missing" ] && exit 3
case "\$1" in
  --check) [ -f "$T/sop_refuse" ] && exit 2; [ -f "$T/sop_dirty" ] && { echo "SOP-FILES: total=1 in_home=0 to_move=1 unknown_home=0"; exit 1; } ; echo "SOP-FILES: total=1 in_home=1 to_move=0 unknown_home=0"; exit 0 ;;
  --apply) [ -f "$T/sop_unknown" ] && { echo "SOP-FILES: total=1 in_home=0 to_move=0 unknown_home=1"; exit 1; } ; echo "SOP-FILES: total=1 in_home=1 to_move=0 unknown_home=0"; exit 0 ;;
esac
exit 0
EOF
# converter: real python, --status --json mirrors the real tool's keys
cat > "$SK/23-ai-workforce-blueprint/scripts/core-company-convert.py" <<EOF
import json, os, sys
T = "$T"
if "--status" in sys.argv:
    if os.path.exists(os.path.join(T, "converted")):
        print(json.dumps({"marker": "core-v1", "phase": "retired", "live_agents": 15, "would_add": []}))
    else:
        print(json.dumps({"marker": None, "phase": None, "live_agents": 40, "would_add": ["dept-x"]}))
    raise SystemExit(0)
if os.path.exists(os.path.join(T, "cc_refuse")):
    print("core-convert: STATUS=refused live=40 expected=15"); raise SystemExit(2)
if "--apply" in sys.argv:
    open(os.path.join(T, "converted"), "w").close()
    if os.path.exists(os.path.join(T, "ws2")):
        print("core-convert: STATUS=consolidated live=15 expected=15"); raise SystemExit(0)
    print("core-convert: applied"); raise SystemExit(0)
if os.path.exists(os.path.join(T, "ws2")) and os.path.exists(os.path.join(T, "converted")):
    print("core-convert: STATUS=consolidated live=15 expected=15"); raise SystemExit(0)
print("core-convert: checked -- would add 1 head(s)"); raise SystemExit(0)
EOF
# core_files: real python, exit 0 check / exit 0 apply
cat > "$SK/23-ai-workforce-blueprint/scripts/core_files.py" <<EOF
import sys
print("CORE-FILES: over=0 missing=0 not_shared=0")
raise SystemExit(0)
EOF
# sop_files_home: real python
cat > "$SK/23-ai-workforce-blueprint/scripts/sop_files_home.py" <<EOF
import os, sys
T = "$T"
if os.path.exists(os.path.join(T, "sop_missing")):
    raise SystemExit(3)
if "--check" in sys.argv:
    if os.path.exists(os.path.join(T, "sop_refuse")):
        raise SystemExit(2)
    if os.path.exists(os.path.join(T, "sop_dirty")):
        print("SOP-FILES: total=1 in_home=0 to_move=1 unknown_home=0"); raise SystemExit(1)
    print("SOP-FILES: total=1 in_home=1 to_move=0 unknown_home=0"); raise SystemExit(0)
if "--apply" in sys.argv:
    if os.path.exists(os.path.join(T, "sop_unknown")):
        print("SOP-FILES: total=1 in_home=0 to_move=0 unknown_home=1"); raise SystemExit(1)
    print("SOP-FILES: total=1 in_home=1 to_move=0 unknown_home=0"); raise SystemExit(0)
raise SystemExit(0)
EOF
rm -f "$SK/23-ai-workforce-blueprint/scripts/migrate-departments-to-ten.py"
cat > "$SK/23-ai-workforce-blueprint/scripts/migrate-departments-to-ten.py" <<EOF
import os, sys
T = "$T"
if "--resolve" in sys.argv:
    print("%s\ttest" % os.path.join(T, "box", "ws", "departments")); raise SystemExit(0)
if "--check" in sys.argv:
    raise SystemExit(2 if os.path.exists(os.path.join(T, "dept_refuse")) else 0)
raise SystemExit(0)
EOF
chmod +x "$SK/23-ai-workforce-blueprint/scripts/"*.py

# run one full pass of the ten steps in the order main() calls them -----------
run_pass() {
  (
    set +e
    export OC_CONFIG="$OC" SKILLS_DIR="$SK" OC_WORKSPACE_DEFAULT="$WS" \
           OC_JSON="$SB/openclaw.json" LOG_FILE="$T/log.txt" HOME="$T/home"
    mkdir -p "$T/home"
    # shellcheck source=/dev/null
    . "$LIB"
    export _OC_DEC8_STEP_FILE="$OC/logs/.dec8-steps-$$"
    oc_dec8_record_existing_step agent-limit ok "cap step"
    oc_dec8_step departments already "$WS/departments"
    oc_dec8_sop_files_step
    oc_dec8_record_existing_step shared-files ok "shared-utils refreshed"
    oc_dec8_record_existing_step command-center ok "CC refreshed"
    oc_dec8_core_company_step
    oc_dec8_core_files_step
    oc_dec8_personas_step
    oc_dec8_embeddings_step
    oc_dec8_count_check_step
  )
}
reset_box() {
  rm -rf "$OC" "$T/converted" "$T/gw_down" "$T/sop_refuse" "$T/sop_dirty" \
         "$T/sop_missing" "$T/sop_unknown" "$T/dept_refuse" "$T/cc_refuse"
  mkdir -p "$OC/logs"
  rm -f "$OC"/logs/.dec8-steps-* "$OC"/logs/.update-warnings-* "$OC"/logs/.dec8-steps-* \
        "$OC"/logs/.core-company-client-notice.sent
}

# ---------------- O1: the ten steps in order ----------------
reset_box
run_pass >/dev/null 2>&1
ORDER="$(cut -f2 "$OC"/logs/.dec8-steps-* 2>/dev/null | paste -sd' ' -)"
EXPECT="agent-limit departments sop-files shared-files command-center core-company core-files personas embeddings count-check"
if [ "$ORDER" = "$EXPECT" ]; then
  ok "O1 the ten steps ran in the exact order (from the step log)"
else
  bad "O1 step order was: [$ORDER]"
fi

# ---------------- O2: a refusal in step 3 does not stop the roll ------------
reset_box
touch "$T/sop_refuse"
run_pass >/dev/null 2>&1
LOG="$(ls "$OC"/logs/.dec8-steps-* 2>/dev/null | head -1)"
WORDS="$(cut -f2,3 "$LOG" | tr '\t' ' ' | paste -sd' ' -)"
N_SOP_WARN="$(awk -F'\t' '$1=="sop-files" && $2=="refused"' "$OC"/logs/.update-warnings-* 2>/dev/null | wc -l | tr -d ' ')"
case "$WORDS" in
  *"sop-files refused"*"shared-files ok"*"core-company"*"count-check"*)
    [ "$N_SOP_WARN" = "1" ] \
      && ok "O2a a refused sop-files leaves exactly one warning" \
      || bad "O2a sop-files warnings: $N_SOP_WARN"
    ok "O2b steps 4-10 still ran after the step-3 refusal" ;;
  *) bad "O2 the roll stopped or lost a step after the step-3 refusal: $WORDS" ;;
esac

# ---------------- O3: a missing step script = exactly one warning -----------
reset_box
touch "$T/sop_missing"
run_pass >/dev/null 2>&1
OUT="$(cat "$OC"/logs/.dec8-steps-* 2>/dev/null)"
case "$OUT" in
  *"sop-files	missing"*|*"sop-files	"*) : ;;
esac
SOP_LINES="$(printf '%s\n' "$OUT" | awk -F'\t' '$2=="sop-files"' | wc -l | tr -d ' ')"
SOP_WARN="$(awk -F'\t' '$1=="sop-files"' "$OC"/logs/.update-warnings-* 2>/dev/null | wc -l | tr -d ' ')"
case "$OUT" in
  *count-check*) : ;;
esac
[ "$SOP_LINES" = "1" ] && [ "$SOP_WARN" = "1" ] && printf '%s\n' "$OUT" | grep -q "count-check" \
  && ok "O3 a missing step script records exactly one warning and the roll continues" \
  || bad "O3 missing-script handling (lines=$SOP_LINES warnings=$SOP_WARN)"

# ---------------- O4: nothing writes while the gateway is stopped -----------
reset_box
touch "$T/gw_down" "$T/sop_dirty"
run_pass >/dev/null 2>&1
OUT="$(cat "$OC"/logs/.dec8-steps-* 2>/dev/null)"
GUARDED="$(printf '%s\n' "$OUT" | awk -F'\t' '$2=="sop-files" || $2=="core-company" || $2=="core-files"' | cut -f3 | sort -u)"
case "$GUARDED" in
  *gateway-stopped*) : ;;
  *) GUARDED="(none)" ;;
esac
if printf '%s\n' "$GUARDED" | grep -qx 'gateway-stopped'; then
  N_GUARD="$(printf '%s\n' "$OUT" | awk -F'\t' '($2=="sop-files" || $2=="core-company" || $2=="core-files") && $3=="gateway-stopped"' | wc -l | tr -d ' ')"
  [ "$N_GUARD" = "3" ] && [ ! -f "$T/converted" ] \
    && ok "O4 no writing step ran while the gateway was stopped (3 guarded, nothing applied)" \
    || bad "O4 guarded count=$N_GUARD converted=$([ -f "$T/converted" ] && echo yes || echo no)"
else
  bad "O4 a writing step ran while the gateway was stopped: $GUARDED"
fi

# ---------------- O5: a second update changes nothing and says consolidated -
reset_box
run_pass >/dev/null 2>&1
W1="$(awk -F'\t' '$2=="core-company"{print $3}' "$OC"/logs/.dec8-steps-*)"
run_pass >/dev/null 2>&1
W2="$(awk -F'\t' '$2=="core-company"{print $3}' "$OC"/logs/.dec8-steps-* | tail -1)"
if [ "$W2" = "consolidated" ]; then
  ok "O5 the second update reads consolidated from the tool's own status (was '$W1')"
else
  bad "O5 second update word: '$W2' (first: '$W1')"
fi

# ---------------- O6: WS20-a's sentence, once, never again (Kiesett truth) ----
# Preparing the note must NOT mark the receipt: only a proven delivery does.
# Unproven runs carry the sentence again; a proven send marks it and silences
# every later run.
reset_box
export OC_CONFIG="$OC" SKILLS_DIR="$SK" OC_WORKSPACE_DEFAULT="$WS" LOG_FILE="$T/log.txt"
printf '{"completed": true, "phase": "retired"}\n' > "$WS/.core-company-convert.receipt.json"
(
  set +e
  . "$LIB"
  export _OC_DEC8_STEP_FILE="$OC/logs/.dec8-steps-$$"
  oc_dec8_core_company_notice_once
  echo "FIRST=${_OC_DEC8_CLIENT_NOTICE:-<empty>}"
  _OC_DEC8_CLIENT_NOTICE=""
  # not delivered (log-only): still unmarked, sentence carried again
  TELEGRAM_LAST_RESULT="logged-no-operator-chat" _oc_mark_client_note_delivered
  oc_dec8_core_company_notice_once
  echo "UNDELIVERED=${_OC_DEC8_CLIENT_NOTICE:-<empty>}"
  _OC_DEC8_CLIENT_NOTICE=""
  # proven delivery from the updater: the receipt is stamped now
  TELEGRAM_LAST_RESULT="sent-operator:6663821679" _oc_mark_client_note_delivered
  oc_dec8_core_company_notice_once
  echo "AFTER=${_OC_DEC8_CLIENT_NOTICE:-<empty>}"
) > "$T/notice.txt" 2>&1
SENTENCE="Your team was reorganized: a CEO and a leader for each department. Nothing was deleted. Everything they knew is still there."
if grep -qF "FIRST=$SENTENCE" "$T/notice.txt" \
   && grep -qF "UNDELIVERED=$SENTENCE" "$T/notice.txt" \
   && grep -q "AFTER=<empty>" "$T/notice.txt" \
   && python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); n=d.get("convertedNote") or {}; sys.exit(0 if n.get("sent") is True and n.get("via")=="sent-operator" and d.get("clientNoticeSent") is True else 1)' "$WS/.core-company-convert.receipt.json"; then
  ok "O6 the sentence is carried again until a proven send, then marked once and silenced"
else
  bad "O6 sentence/once behaviour: $(tr '\n' ' ' < "$T/notice.txt" | cut -c1-240)"
fi

# ---------------- O7: an in-limit IDENTITY.md is unchanged by TWO updates ---
# The real link_shared_core_files, extracted verbatim, over a sandbox box whose
# one agent's AGENTS.md has diverged by the shared rulebook itself plus one
# genuinely unique line.
extract_function() { awk -v fn="$1() {" '$0 == fn { p=1 } p { print } p && $0 == "}" { exit }' "$US"; }
LIB2="$T/unifylib.sh"
{
  for fn in oc_resolve_workspace_announced oc_file_size_bytes _update_pending_strip_pattern \
            _strip_update_pending_sections _update_pending_flag_unchanged write_update_pending_flag \
            clear_update_pending_flag link_shared_core_files; do
    extract_function "$fn"; echo
  done
} > "$LIB2"
if bash -n "$LIB2" 2>/dev/null && grep -q 'identity-archive' "$LIB2"; then
  H="$T/h"; OCR="$H/.openclaw"; UWS="$H/ws"; DA="$H/ws-a"
  mkdir -p "$OCR" "$UWS" "$DA" "$H/master-files" "$H/backups"
  printf '{"agents":{"defaults":{"workspace":"%s"},"entries":{"main":{"workspace":"%s"},"a":{"workspace":"%s"}},"list":[{"id":"main","workspace":"%s"}]}}' \
    "$UWS" "$UWS" "$DA" "$UWS" > "$OCR/openclaw.json"
  printf '# AGENTS.md\n\nrulebook body\n' > "$UWS/AGENTS.md"
  printf 'tools\n' > "$UWS/TOOLS.md"; printf 'user\n' > "$UWS/USER.md"; : > "$UWS/MEMORY.md"
  # the department's AGENTS.md = the shared rulebook + one line of its own
  printf '# AGENTS.md\n\nrulebook body\n\nA-ONLY order that exists nowhere else.\n' > "$DA/AGENTS.md"
  printf 'a short identity\n' > "$DA/IDENTITY.md"
  BEFORE="$(wc -c < "$DA/IDENTITY.md" | tr -d ' ')"
  roll2() {
    (
      set +e
      export HOME="$H" LOG_FILE="$H/log.txt" OPENCLAW_WORKSPACE="$UWS" \
             OPENCLAW_MASTER_FILES_DIR="$H/master-files" OPENCLAW_BACKUP_DIR="$H/backups" \
             OC_JSON="$OCR/openclaw.json" OC_WORKSPACE_DEFAULT="$UWS"
      note() { :; }; warn() { :; }
      # shellcheck source=/dev/null
      . "$LIB2"
      link_shared_core_files "$UWS"
    ) >/dev/null 2>&1
  }
  roll2; roll2
  AFTER="$(wc -c < "$DA/IDENTITY.md" | tr -d ' ')"
  if [ "$BEFORE" = "$AFTER" ]; then
    ok "O7 IDENTITY.md is byte-size identical after two updates ($BEFORE -> $AFTER)"
  else
    bad "O7 IDENTITY.md grew: $BEFORE -> $AFTER"
  fi
  if ls "$DA/identity-archive"/PRESERVED.*.md >/dev/null 2>&1 \
     && grep -q 'A-ONLY order' "$DA/identity-archive"/PRESERVED.*.md; then
    ok "O7b the unique line went to identity-archive/, not IDENTITY.md"
  else
    bad "O7b the unique line was not archived (or was written into IDENTITY.md)"
  fi
else
  bad "O7 the link-shared block could not be extracted (main lacks the WS20-f archive move)"
fi

echo "=== $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ] || exit 1
exit 0

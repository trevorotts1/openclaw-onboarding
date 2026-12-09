#!/usr/bin/env bash
# unify-runs-once-after-canonical-final.test.sh (FLEETFIX ONB-UNIFYORDER)
#
# THE DEFECT. On a 16-core box one update spent about 39 minutes of a 2-hour roll
# copying the canonical AGENTS.md into 1,972 department folders (~1.2 s each), and
# the NEXT roll did it again (5,781 files the roll before). Three causes, all about
# WHEN files are written, never about what they say:
#   1. the unify step ran BEFORE the roll finished editing the canonical AGENTS.md
#      (fleet standards stamp blocks, the UPDATE PENDING notice is rewritten), so
#      every department copy was out of date the moment the roll ended;
#   2. the UPDATE PENDING notice sits at the END of AGENTS.md. The skill 38
#      installer re-appended its stanzas AFTER the notice and the wire.sh installers
#      (07 63 64 66 67 68 70 74) trimmed the notice's trailing blank line, so each
#      one rewrote (and backed up) the canonical file on every roll;
#   3. the notice was stripped and re-appended on every roll, with a new date in
#      its text, so the canonical file changed even when nothing else had.
# Each divergent copy also gets its unique text appended to that agent's IDENTITY.md
# as a PRESERVED block, so the churn polluted IDENTITY.md every roll too.
#
# WHAT THIS PROVES (every assertion below fails on main before this fix):
#   A. link_shared_core_files runs once, AFTER the fleet-standards step and AFTER
#      the UPDATE PENDING lifecycle, so the canonical file is final when it runs.
#   B. Two rolls in a row on a sandbox tree: the second writes NOTHING anywhere
#      (no canonical rewrite, no backup, no department copy, no IDENTITY.md block).
#      The roll is built from the REAL installers and the REAL extracted functions.
#   C. What the files SAY is unchanged: after roll one the department copies are
#      byte-identical to the canonical file, the notice is there exactly once, and
#      a department's own unique text is preserved into IDENTITY.md exactly once.
#   D. A notice about a NEW version still rewrites the canonical file and the
#      department copies follow it (the no-op is not a frozen file).
#
# Hermetic: mktemp sandbox, no box, no network. Nothing under the real $HOME.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
US="$ROOT/update-skills.sh"
PASS=0; FAIL=0
ok()  { printf '  ok   %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  FAIL %s\n' "$1"; FAIL=$((FAIL+1)); }
SANDBOX="$(mktemp -d "${TMPDIR:-/tmp}/unify-once.XXXXXX")"; [ -n "${KEEP_SANDBOX:-}" ] || trap 'rm -rf "$SANDBOX"' EXIT

# ---------------------------------------------------------------- A. order ----
echo "== A. the unify call sits after the canonical file is final =="
awk '/^main\(\) \{/{m=1} m' "$US" > "$SANDBOX/main.txt"
LSC_CALLS="$(grep -c 'link_shared_core_files' "$SANDBOX/main.txt")"
LSC_LN="$(grep -n '^  if link_shared_core_files; then' "$SANDBOX/main.txt" | head -1 | cut -d: -f1)"
FLEET_LN="$(grep -n 'bash "\$FLEET_STD"' "$SANDBOX/main.txt" | head -1 | cut -d: -f1)"
FLAG_LN="$(grep -n 'UPDATE-PENDING-FLAG-LIFECYCLE-END' "$SANDBOX/main.txt" | head -1 | cut -d: -f1)"
STAMP_LN="$(grep -n 'echo "\$ONBOARDING_VERSION" > "\$SKILLS_DIR/.onboarding-version"' "$SANDBOX/main.txt" | head -1 | cut -d: -f1)"
WIRE_LN="$(grep -n 'wire_core_updates "\$SKILL_NAME"' "$SANDBOX/main.txt" | head -1 | cut -d: -f1)"
if [ -n "$LSC_LN" ] && [ -n "$FLEET_LN" ] && [ -n "$FLAG_LN" ] && [ -n "$WIRE_LN" ]; then
  [ "$LSC_LN" -gt "$WIRE_LN" ]  && ok "A1 unify runs after the skill installers" || bad "A1 unify runs before the skill installers"
  [ "$LSC_LN" -gt "$FLEET_LN" ] && ok "A2 unify runs after the fleet-standards step (which stamps blocks into AGENTS.md)" || bad "A2 unify (line $LSC_LN) runs BEFORE the fleet-standards step (line $FLEET_LN): the copies are stale when the roll ends"
  [ "$LSC_LN" -gt "$FLAG_LN" ]  && ok "A3 unify runs after the UPDATE PENDING notice is written" || bad "A3 unify (line $LSC_LN) runs BEFORE the UPDATE PENDING lifecycle (line $FLAG_LN)"
else
  bad "A0 could not locate the anchors (unify=$LSC_LN fleet=$FLEET_LN flag=$FLAG_LN wire=$WIRE_LN)"
fi
[ -n "$STAMP_LN" ] && [ -n "$LSC_LN" ] && [ "$LSC_LN" -gt "$STAMP_LN" ] \
  && grep -q 'rm -f "\$SKILLS_DIR/.onboarding-version"' "$SANDBOX/main.txt" \
  && ok "A4 a unify failure after the stamp withdraws the stamp (the old stamp-gating contract is kept)" \
  || bad "A4 a unify failure no longer holds back the version stamp"
[ "$(grep -c '^  if link_shared_core_files; then' "$SANDBOX/main.txt")" = 1 ] \
  && ok "A5 exactly one unify call in main()" || bad "A5 more or fewer than one unify call in main()"

# ------------------------------------------------------------------ B. roll ----
echo "== B. two rolls in a row: the second writes nothing =="
# Real extracted functions (verbatim).
extract_function() {
  awk -v fn="$1() {" '$0 == fn { p=1 } p { print } p && $0 == "}" { exit }' "$US"
}
LIB="$SANDBOX/lib.sh"
{
  for fn in oc_resolve_workspace_announced oc_file_size_bytes _update_pending_strip_pattern _strip_update_pending_sections \
            _update_pending_flag_unchanged write_update_pending_flag clear_update_pending_flag link_shared_core_files; do
    extract_function "$fn"; echo
  done
} > "$LIB"
bash -n "$LIB" || { bad "B0 extracted library does not parse"; echo "=== $PASS passed, $FAIL failed ==="; exit 1; }

H="$SANDBOX/home"; OCR="$H/.openclaw"; WS="$H/ws"; MF="$H/master-files"; BK="$H/backups"
DA="$H/ws-sales"; DB="$H/ws-ops"
mkdir -p "$OCR" "$WS" "$MF" "$BK" "$DA" "$DB"
cat > "$OCR/openclaw.json" <<JSON
{"agents":{"defaults":{"workspace":"$WS"},
 "entries":{"main":{"workspace":"$WS"},"sales":{"workspace":"$DA"},"ops":{"workspace":"$DB"}},
 "list":[{"id":"main","workspace":"$WS"}]}}
JSON
printf '# AGENTS.md\n\nOperator rulebook text.\n\n## Section\nbody\n' > "$WS/AGENTS.md"
printf 'tools text\n' > "$WS/TOOLS.md"; printf 'user text\n' > "$WS/USER.md"; : > "$WS/MEMORY.md"
# a department that has its OWN extra text in AGENTS.md (must be preserved once)
printf '# AGENTS.md\n\nOperator rulebook text.\n\nOPS-ONLY standing order that exists nowhere else.\n' > "$DB/AGENTS.md"
printf 'ops identity\n' > "$DB/IDENTITY.md"
printf 'sales identity\n' > "$DA/IDENTITY.md"

roll() {  # roll <date> <version>|CLEAR  (CLEAR = the gate passed: remove the notice)
  local d="$1" v="$2"
  (
    set +e
    export OPENCLAW_WORKSPACE="$WS" OPENCLAW_MASTER_FILES_DIR="$MF" OPENCLAW_BACKUP_DIR="$BK"
    for s in 07-kie-setup 63-agnes-image 64-agnes-video 66-kie-image 67-kie-video 68-kie-audio 74-kie-live-adapter; do
      bash "$ROOT/$s/wire.sh" --idempotent >/dev/null 2>&1
    done
    bash "$ROOT/70-lean-core-file-system/wire.sh" --idempotent --no-cron >/dev/null 2>&1
    AGENTS_MD="$WS/AGENTS.md" SKILL38_MASTER_FILES_DIR="$MF" SKILL38_COREFILE_VAULT="$H/vault" \
      bash "$ROOT/38-conversational-ai-system/scripts/05-update-agents-md.sh" >/dev/null 2>&1
    # the updater's own two late steps, in the real order: notice, then unify
    export HOME="$H" LOG_FILE="$H/log.txt" UPDATE_SUMMARY_TEXT="- summary line"
    OC_JSON="$OCR/openclaw.json"; OC_WORKSPACE_DEFAULT="$WS"
    note() { :; }; warn() { :; }
    date() { if [ "${1:-}" = "+%Y-%m-%d" ]; then echo "$d"; else command date "$@"; fi; }
    . "$LIB"
    if [ "$v" = CLEAR ]; then clear_update_pending_flag >/dev/null 2>&1; else write_update_pending_flag "$v" "" >/dev/null 2>&1; fi
    link_shared_core_files "$WS" >/dev/null 2>&1
  )
}
snapshot() {
  ( cd "$H" && find . -type f ! -name log.txt -print0 | sort -z | xargs -0 shasum -a 256 ) > "$1"
}

# INCIDENT SHAPE: the box already holds an UPDATE PENDING notice from an earlier
# version, so the first roll below REPLACES a notice (strip + append) instead of
# writing one into a clean file. This is where two blank lines used to pile up
# and make every later roll rewrite the canonical file and all department copies.
roll 2026-12-05 v28.0.0
roll 2026-12-06 v28.0.1
snapshot "$SANDBOX/after1.txt"
roll 2026-12-07 v28.0.1
snapshot "$SANDBOX/after2.txt"

if diff -q "$SANDBOX/after1.txt" "$SANDBOX/after2.txt" >/dev/null 2>&1; then
  ok "B1 second roll (same version, next day) changed nothing: no rewrite, no backup, no department copy, no IDENTITY.md block"
else
  bad "B1 the second roll wrote files:"
  diff "$SANDBOX/after1.txt" "$SANDBOX/after2.txt" | sed 's/^/        /' | cut -c1-170 | head -20
fi
roll 2026-12-07 v28.0.1
snapshot "$SANDBOX/after3.txt"
diff -q "$SANDBOX/after2.txt" "$SANDBOX/after3.txt" >/dev/null 2>&1 \
  && ok "B2 a third roll is also a no-op" || bad "B2 the third roll wrote files"

# The notice replaced above must sit behind exactly ONE blank line (the way the
# skill 38 renderer leaves it), never two.
BL="$(awk '/^## UPDATE PENDING/{print n; exit} {if ($0=="") n++; else n=0}' "$WS/AGENTS.md")"
[ "$BL" = 1 ] && ok "B3 a replaced notice sits behind exactly one blank line" || bad "B3 blank lines before the notice: $BL"

# ---------------------------------------------------- C. content unchanged ----
echo "== C. what the files say =="
cmp -s "$WS/AGENTS.md" "$DA/AGENTS.md" && cmp -s "$WS/AGENTS.md" "$DB/AGENTS.md" \
  && ok "C1 every department AGENTS.md is byte-identical to the final canonical file" \
  || bad "C1 a department AGENTS.md differs from the canonical file after the roll"
[ "$(grep -c '^## UPDATE PENDING' "$WS/AGENTS.md")" = 1 ] \
  && ok "C2 the UPDATE PENDING notice is in the canonical file exactly once" || bad "C2 notice count != 1"
tail -n 3 "$WS/AGENTS.md" | grep -q 'Skills activated' && ok "C3 the notice is still the last thing in the canonical file" \
  || bad "C3 the notice is no longer at the end of the canonical file"
grep -q 'applied via update-skills.sh on 2026-12-06' "$WS/AGENTS.md" \
  && ok "C4 the notice keeps the date it was first written (same version, nothing new to say)" \
  || bad "C4 the notice date was rewritten"
# WS20-f: preserved into identity-archive/, exactly once, never into IDENTITY.md.
C5_N="$(cat "$DB"/identity-archive/PRESERVED.*.md 2>/dev/null | grep -c 'OPS-ONLY standing order')"
C5_ID="$(grep -c 'OPS-ONLY standing order' "$DB/IDENTITY.md" 2>/dev/null || true)"
[ "$C5_N" = 1 ] && [ "${C5_ID:-0}" = 0 ] \
  && ok "C5 the department's own text is preserved into identity-archive/ exactly once (IDENTITY.md untouched)" \
  || bad "C5 archive count=$C5_N IDENTITY.md count=${C5_ID:-0}"
[ "$(grep -c '^<!-- BEGIN SKILL38' "$WS/AGENTS.md")" -ge 10 ] && [ "$(grep -c '<!-- BEGIN skill:07-kie-setup:agents -->' "$WS/AGENTS.md")" = 1 ] \
  && ok "C6 the installers' blocks are all present, once" || bad "C6 an installer block is missing or doubled"

# ------------------------------------------------ D. a real change still lands ----
echo "== D. a new version still rewrites the notice, and the copies follow =="
roll 2026-12-08 v28.0.2
if grep -q 'Skill Update to v28.0.2' "$WS/AGENTS.md" && ! grep -q 'Skill Update to v28.0.1' "$WS/AGENTS.md" \
   && cmp -s "$WS/AGENTS.md" "$DA/AGENTS.md" && cmp -s "$WS/AGENTS.md" "$DB/AGENTS.md"; then
  ok "D1 new version: the notice is replaced and the department copies match it"
else
  bad "D1 the new-version notice did not land / the copies did not follow"
fi

# ------------------- E. the notice REMOVED (gate went green), then clean updates ----
echo "== E. notice removed: two identical clean updates in a row rewrite nothing =="
roll 2026-12-09 CLEAR
snapshot "$SANDBOX/c1.txt"
roll 2026-12-10 CLEAR
snapshot "$SANDBOX/c2.txt"
roll 2026-12-11 CLEAR
snapshot "$SANDBOX/c3.txt"
if diff -q "$SANDBOX/c1.txt" "$SANDBOX/c2.txt" >/dev/null 2>&1 && diff -q "$SANDBOX/c2.txt" "$SANDBOX/c3.txt" >/dev/null 2>&1; then
  ok "E1 after the notice is removed, the next two clean updates change nothing (no rewrite, no backup, no copy)"
else
  bad "E1 a clean update after the removal wrote files:"
  diff "$SANDBOX/c1.txt" "$SANDBOX/c2.txt" | sed 's/^/        /' | cut -c1-170 | head -20
  diff "$SANDBOX/c2.txt" "$SANDBOX/c3.txt" | sed 's/^/        /' | cut -c1-170 | head -20
fi
grep -q 'UPDATE PENDING' "$WS/AGENTS.md" && bad "E2 a notice is still in the canonical file" || ok "E2 the notice is gone from the canonical file"
[ "$(tail -c 2 "$WS/AGENTS.md" | od -An -c | tr -d ' ')" != '\n\n' ] && [ -n "$(tail -n 1 "$WS/AGENTS.md")" ] \
  && ok "E3 the file ends in exactly one newline after the removal" || bad "E3 the file ends in a blank line after the removal"
cmp -s "$WS/AGENTS.md" "$DA/AGENTS.md" && cmp -s "$WS/AGENTS.md" "$DB/AGENTS.md" \
  && ok "E4 department copies match the canonical file after the removal" || bad "E4 department copy differs after the removal"

# --------------------- F. a notice ADDED to a clean file, then the same update again ----
echo "== F. notice added to a clean file: the identical update again rewrites nothing =="
roll 2026-12-12 v28.0.3
snapshot "$SANDBOX/n1.txt"
roll 2026-12-13 v28.0.3
snapshot "$SANDBOX/n2.txt"
diff -q "$SANDBOX/n1.txt" "$SANDBOX/n2.txt" >/dev/null 2>&1 \
  && ok "F1 first-time notice, then the identical update: nothing rewritten" \
  || { bad "F1 the identical update after a first-time notice wrote files:"; diff "$SANDBOX/n1.txt" "$SANDBOX/n2.txt" | sed 's/^/        /' | cut -c1-170 | head -20; }
cmp -s "$WS/AGENTS.md" "$DA/AGENTS.md" && cmp -s "$WS/AGENTS.md" "$DB/AGENTS.md" \
  && ok "F2 department copies match after the added notice" || bad "F2 department copy differs after the added notice"
# and the full cycle again: remove it once more, then two clean updates are quiet
roll 2026-12-14 CLEAR; roll 2026-12-15 CLEAR; snapshot "$SANDBOX/d1.txt"; roll 2026-12-16 CLEAR; snapshot "$SANDBOX/d2.txt"
diff -q "$SANDBOX/d1.txt" "$SANDBOX/d2.txt" >/dev/null 2>&1 \
  && ok "F3 add, remove, clean, clean: quiet" || bad "F3 a clean update after add+remove wrote files"

# ------- G. a version bump / a removal must add NOTHING to any IDENTITY.md ----
echo "== G. the pending notice is never preserved into a department IDENTITY.md =="
idsum() { cat "$DA/IDENTITY.md" "$DB/IDENTITY.md" | shasum -a 256; }
roll 2026-12-17 v28.0.4
B0="$(idsum)"
roll 2026-12-18 v28.0.5
B1="$(idsum)"
roll 2026-12-19 CLEAR
B2="$(idsum)"
[ "$B0" = "$B1" ] && ok "G1 a version bump (notice replaced) adds no block to any IDENTITY.md" || bad "G1 a version bump changed an IDENTITY.md"
[ "$B1" = "$B2" ] && ok "G2 a notice removal adds no block to any IDENTITY.md" || bad "G2 a removal changed an IDENTITY.md"
if grep -qE 'UPDATE PENDING|ONBOARDING PENDING|run the verification gate' "$DA/IDENTITY.md" "$DB/IDENTITY.md"; then
  bad "G3 a pending notice is in a department IDENTITY.md"
else
  ok "G3 no department IDENTITY.md carries a pending notice, even after the whole sequence"
fi

# ---- H. PRESERVE omits ONLY the notice's own bytes; nothing already in IDENTITY.md changes ----
echo "== H. text a department wrote after the notice is preserved; IDENTITY.md is only ever appended to =="
# An IDENTITY.md with an old polluted block (as main's code left them), a latin-1 byte and CRLF lines:
# none of it may be deleted, rewritten or re-encoded.
printf '\n\n<!-- PRESERVED FROM ws-sales AGENTS.md (unification 20261201-000000) blocks=aaaaaaaaaaaaaaaa -->\nSALES-ONLY legit paragraph caf\xe9\r\n\n## UPDATE PENDING -- Skill Update to v27.9.9\n- Activate each new skill and run the verification gate.\n\nMy own sales identity notes: I own the Q1 pipeline.\n' >> "$DA/IDENTITY.md"
cp "$DA/IDENTITY.md" "$SANDBOX/ident-before.bin"; cp "$DB/IDENTITY.md" "$SANDBOX/identb-before.bin"
roll 2026-12-20 v28.0.6
# reviewer cases: a department agent appends after the notice (plain note; a ### section)
printf 'SALES agent note: always cc finance on every quote.\n' >> "$DA/AGENTS.md"
printf '\n### Ops personal rules\n- OPS rule one: confirm shipping dates.\n' >> "$DB/AGENTS.md"
roll 2026-12-21 v28.0.7
cmp -s "$SANDBOX/ident-before.bin" <(head -c "$(wc -c < "$SANDBOX/ident-before.bin")" "$DA/IDENTITY.md") \
  && cmp -s "$SANDBOX/identb-before.bin" <(head -c "$(wc -c < "$SANDBOX/identb-before.bin")" "$DB/IDENTITY.md") \
  && ok "H1 every existing byte of IDENTITY.md (old pollution, latin-1, CRLF) is untouched; the roll only appended" \
  || bad "H1 an existing byte of IDENTITY.md was deleted, rewritten or re-encoded"
# WS20-f: the preserved copy now lands in <workspace>/identity-archive/, never in
# IDENTITY.md. "Preserved" still means exactly once.
H2_N="$(cat "$DA"/identity-archive/PRESERVED.*.md 2>/dev/null | grep -c 'SALES agent note: always cc finance')"
[ "$H2_N" = 1 ] \
  && ok "H2 an agent note appended right after the notice is preserved once (in identity-archive/)" \
  || bad "H2 the note after the notice count = $H2_N"
H3_N="$(cat "$DB"/identity-archive/PRESERVED.*.md 2>/dev/null | grep -c 'OPS rule one: confirm shipping dates')"
[ "$H3_N" = 1 ] && cat "$DB"/identity-archive/PRESERVED.*.md 2>/dev/null | grep -q '^### Ops personal rules' \
  && ok "H3 a ### section after the notice is preserved once (in identity-archive/)" \
  || bad "H3 the ### section after the notice was lost"
if tail -c +"$(( $(wc -c < "$SANDBOX/ident-before.bin") + 1 ))" "$DA/IDENTITY.md" | grep -qE 'UPDATE PENDING|run the verification gate|When the GATE passes|removed AUTOMATICALLY'; then
  bad "H4 the appended block carries the notice's own text"
else
  ok "H4 the notice's own bytes are not in what was appended"
fi
# the notice template this omission matches is the one write_update_pending_flag writes
awk '/^## UPDATE PENDING/{p=1} p' "$DB/AGENTS.md" | grep -q 'update applied on' && ok "H5 the department copy really carried a notice (the omission was exercised)" || bad "H5 no notice in the department copy"

echo ""
echo "=== unify-runs-once-after-canonical-final: $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ]

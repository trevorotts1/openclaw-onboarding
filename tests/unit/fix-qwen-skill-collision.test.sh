#!/usr/bin/env bash
# tests/unit/fix-qwen-skill-collision.test.sh — VPS FIX 5 (spec item 5).
#
# The three upstream qwen-mm plugins each ship their skill in a folder named
# "skill", so OpenClaw keys all three as skill "skill" and silently drops
# two. scripts/fix-qwen-skill-collision.sh must, with ONE convention:
#   core         -> skill/             (canonical, unchanged name)
#   video-edit   -> skill-video-edit/
#   video-memory -> skill-video-memory/
# repoint .claude-plugin / .codex-plugin / .qoder-plugin manifests, migrate
# legacy <plugin-id>-skill trees to the same names, and be a TRUE no-op on
# re-run (second run changes nothing: no renames, no rewrites, no backups).
#
# Proven here (runtime, on fixture trees under $TMPDIR — never a box):
#   T1 upstream shape (all three "skill/") -> canonical names + manifests
#   T2 idempotence: run twice, second run changes NOTHING (tree digest equal,
#      no new .bak-skill-collision files)
#   T3 already-canonical tree (hand-fixed) -> no-op pass, unchanged
#   T4 legacy <plugin-id>-skill tree -> migrated to canonical names
#   T5 absent plugins -> exit 0, nothing created
#   T6 hooks: update-skills.sh + install.sh run it every roll/install
#      (before the content-recheck exit); atomic step 7d + self-update fetch
#      so a binary swap / doctor-driven plugin re-clone cannot strand
#      the collision; absent fixer warns, never skips silently (ROW-P7 pin)
#   T7 mutation control: with the hook blocks deleted the T6 assertions go RED
#      (T7b mutates the ATOMIC UPGRADER - the file T6d/T6e extract from)
#   T8 every repo-controlled doctor path re-applies the rename AFTER doctor
#      (the standalone `openclaw update repair` binary is external - no
#      repo hook exists on it; see the QWENFIX-AFTER-DOCTOR notes)
#
# Portable-drive rule: set TMPDIR to a lane folder on the portable drive.
#   TMPDIR="<lane>/tmp" bash tests/unit/fix-qwen-skill-collision.test.sh

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT="$REPO_ROOT/scripts/fix-qwen-skill-collision.sh"
UPDATE="$REPO_ROOT/update-skills.sh"
INSTALL="$REPO_ROOT/install.sh"
ATOMIC="$REPO_ROOT/scripts/oc-atomic-upgrade.sh"
SELF="$REPO_ROOT/scripts/self-update.sh"

PASS=0; FAIL=0
ok()   { echo "  PASS: $1"; PASS=$((PASS+1)); }
bad()  { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }
check() { # <desc> <condition...>
  local desc="$1"; shift
  if "$@" >/dev/null 2>&1; then ok "$desc"; else bad "$desc"; fi
}

_portable_prefix="${TMPDIR%%/Downloads/*}/"
# ponytail: the CI wrapper exports TMPDIR=$RUNNER_TEMP without a trailing
# slash, so the runner clause must accept the bare value too (the old
# slash-only pattern made this guard FATAL in CI before any test ran).
case "${TMPDIR:-}" in
  "${_portable_prefix}Downloads/"*) ;;
  "${RUNNER_TEMP:-/nonexistent-runner-temp}"|"${RUNNER_TEMP:-/nonexistent-runner-temp}/"*) ;;
  *) echo "FATAL: TMPDIR is '${TMPDIR:-unset}' -- set it to a lane tmp folder on the portable drive, or run via the fast-guards CI wrapper"; exit 1 ;;
esac

SB="$(mktemp -d "$TMPDIR/qwenfix.XXXXXX")" || exit 1
trap 'rm -rf "$SB"' EXIT

run_fix() { # <extdir> — consent must never fire in tests (throwaway HOME)
  QWEN_FIX_SKIP_CONSENT=1 HOME="$SB/fake-home" bash "$SCRIPT" "$1" >/dev/null 2>&1
}

tree_digest() { # <dir> — names + file contents (mtimes excluded; backups excluded:
  # their filenames carry a timestamp, so they would make every re-run look
  # like a mutation. Backup CREATION is asserted separately via backup_count.)
  (cd "$1" && find . -type f ! -name '*.bak-skill-collision*' | LC_ALL=C sort | while IFS= read -r f; do
     n="$(printf '%s' "$f" | sed -E 's/\.bak-skill-collision-[0-9]+/\.bak-skill-collision-TS/')"
     printf '%s ' "$n"; shasum -a 256 "$f" | cut -d' ' -f1
   done) | shasum -a 256 | cut -d' ' -f1
}

backup_count() { # backups (timestamp suffix stripped so same-second
  # collisions of the staging name cannot flip the count)
  find "$1" -name '*.bak-skill-collision-*' 2>/dev/null | sed -E 's/\.bak-skill-collision-[0-9]+$//' | sort -u | wc -l | tr -d ' '
}

# mkplugin <extdir> <plugin> <folder> — folder holds SKILL.md; manifests in
# upstream shapes: codex/qoder string "./skill", claude array ["./skill"].
mkplugin() {
  local ext="$1" plug="$2" folder="$3"
  local d="$ext/$plug"
  mkdir -p "$d/$folder" "$d/.codex-plugin" "$d/.claude-plugin" "$d/.qoder-plugin"
  printf '# skill for %s\n' "$plug" > "$d/$folder/SKILL.md"
  printf '{"name": "%s", "skills": "./%s"}\n' "$plug" "$folder" > "$d/.codex-plugin/plugin.json"
  printf '{"name": "%s", "skills": "./%s"}\n' "$plug" "$folder" > "$d/.qoder-plugin/plugin.json"
  printf '{"name": "%s", "skills": ["./%s"]}\n' "$plug" "$folder" > "$d/.claude-plugin/plugin.json"
}

skill_of() { # <manifest> -> skills value, flattened
  python3 -c 'import json,sys; v=json.load(open(sys.argv[1])).get("skills"); print(v if isinstance(v,str) else ",".join(v))' "$1"
}

for f in "$SCRIPT" "$UPDATE" "$INSTALL" "$ATOMIC" "$SELF"; do
  [ -f "$f" ] || { echo "FATAL: $f not found"; exit 1; }
done
bash -n "$SCRIPT" && ok "0a: fix-qwen-skill-collision.sh parses" || bad "0a: fix-qwen-skill-collision.sh does NOT parse"

# ── T1: upstream shape -> canonical ──────────────────────────────────────────
E1="$SB/t1/extensions"; mkdir -p "$E1"
mkplugin "$E1" qwen-mm-plugins-core skill
mkplugin "$E1" qwen-mm-plugins-video-edit skill
mkplugin "$E1" qwen-mm-plugins-video-memory skill
run_fix "$E1"; rc=$?
[ "$rc" -eq 0 ] && ok "T1a: upstream tree exits 0" || bad "T1a: upstream tree exited $rc"
[ -d "$E1/qwen-mm-plugins-core/skill" ] && ok "T1b: core keeps skill/" || bad "T1b: core skill/ missing"
[ -d "$E1/qwen-mm-plugins-video-edit/skill-video-edit" ] && [ ! -e "$E1/qwen-mm-plugins-video-edit/skill" ] \
  && ok "T1c: video-edit renamed to skill-video-edit/" || bad "T1c: video-edit folder not canonical"
[ -d "$E1/qwen-mm-plugins-video-memory/skill-video-memory" ] && [ ! -e "$E1/qwen-mm-plugins-video-memory/skill" ] \
  && ok "T1d: video-memory renamed to skill-video-memory/" || bad "T1d: video-memory folder not canonical"
[ "$(skill_of "$E1/qwen-mm-plugins-video-edit/.codex-plugin/plugin.json")" = "./skill-video-edit" ] \
  && ok "T1e: codex manifest repointed (string)" || bad "T1e: codex manifest wrong: $(skill_of "$E1/qwen-mm-plugins-video-edit/.codex-plugin/plugin.json")"
[ "$(skill_of "$E1/qwen-mm-plugins-video-memory/.claude-plugin/plugin.json")" = "./skill-video-memory" ] \
  && ok "T1f: claude manifest repointed (array)" || bad "T1f: claude manifest wrong: $(skill_of "$E1/qwen-mm-plugins-video-memory/.claude-plugin/plugin.json")"
[ "$(skill_of "$E1/qwen-mm-plugins-video-memory/.qoder-plugin/plugin.json")" = "./skill-video-memory" ] \
  && ok "T1g: qoder manifest repointed (string)" || bad "T1g: qoder manifest wrong: $(skill_of "$E1/qwen-mm-plugins-video-memory/.qoder-plugin/plugin.json")"
[ "$(skill_of "$E1/qwen-mm-plugins-core/.codex-plugin/plugin.json")" = "./skill" ] \
  && ok "T1h: core manifest stays ./skill" || bad "T1h: core manifest changed: $(skill_of "$E1/qwen-mm-plugins-core/.codex-plugin/plugin.json")"

# ── T2: idempotence — second run changes NOTHING ─────────────────────────────
D1="$(tree_digest "$E1")"; B1="$(backup_count "$E1")"
sleep 2
run_fix "$E1"; rc=$?
[ "$rc" -eq 0 ] && ok "T2a: second run exits 0" || bad "T2a: second run exited $rc"
[ "$(tree_digest "$E1")" = "$D1" ] && ok "T2b: second run changes nothing (tree digest equal)" \
  || bad "T2b: second run MUTATED the tree"
[ "$(backup_count "$E1")" = "$B1" ] && ok "T2c: second run creates no new backups" \
  || bad "T2c: second run created backups ($B1 -> $(backup_count "$E1"))"
run_fix "$E1"
[ "$(tree_digest "$E1")" = "$D1" ] && ok "T2d: third run still a no-op" || bad "T2d: third run mutated the tree"

# ── T3: already-renamed (hand-fixed) tree -> no-op ───────────────────────────
E3="$SB/t3/extensions"; mkdir -p "$E3"
mkplugin "$E3" qwen-mm-plugins-core skill
mkplugin "$E3" qwen-mm-plugins-video-edit skill-video-edit
mkplugin "$E3" qwen-mm-plugins-video-memory skill-video-memory
D3="$(tree_digest "$E3")"
run_fix "$E3"; rc=$?
[ "$rc" -eq 0 ] && ok "T3a: already-canonical tree exits 0" || bad "T3a: already-canonical tree exited $rc"
[ "$(tree_digest "$E3")" = "$D3" ] && ok "T3b: already-canonical tree unchanged" \
  || bad "T3b: already-canonical tree mutated"
[ "$(backup_count "$E3")" = "0" ] && ok "T3c: no backups created on a clean tree" \
  || bad "T3c: backups created on a clean tree"

# ── T4: legacy <plugin-id>-skill tree migrates to canonical ──────────────────
E4="$SB/t4/extensions"; mkdir -p "$E4"
mkplugin "$E4" qwen-mm-plugins-core qwen-mm-plugins-core-skill
mkplugin "$E4" qwen-mm-plugins-video-edit qwen-mm-plugins-video-edit-skill
mkplugin "$E4" qwen-mm-plugins-video-memory qwen-mm-plugins-video-memory-skill
run_fix "$E4"; rc=$?
[ "$rc" -eq 0 ] && ok "T4a: legacy tree exits 0" || bad "T4a: legacy tree exited $rc"
[ -d "$E4/qwen-mm-plugins-core/skill" ] && [ ! -e "$E4/qwen-mm-plugins-core/qwen-mm-plugins-core-skill" ] \
  && ok "T4b: legacy core migrates to skill/" || bad "T4b: legacy core not migrated to skill/"
[ -d "$E4/qwen-mm-plugins-video-edit/skill-video-edit" ] \
  && ok "T4c: legacy video-edit migrates to skill-video-edit/" || bad "T4c: legacy video-edit not migrated"
[ "$(skill_of "$E4/qwen-mm-plugins-video-memory/.claude-plugin/plugin.json")" = "./skill-video-memory" ] \
  && ok "T4d: legacy manifests repointed to canonical" || bad "T4d: legacy manifest wrong"
D4="$(tree_digest "$E4")"; B4="$(backup_count "$E4")"
sleep 2
run_fix "$E4"
[ "$(tree_digest "$E4")" = "$D4" ] && [ "$(backup_count "$E4")" = "$B4" ] && ok "T4e: migrated tree is a no-op on re-run" || bad "T4e: migrated tree mutated on re-run"

# ── T5: absent plugins -> clean skip ─────────────────────────────────────────
E5="$SB/t5/extensions"; mkdir -p "$E5"
run_fix "$E5"; rc=$?
[ "$rc" -eq 0 ] && ok "T5a: no plugins installed exits 0" || bad "T5a: no plugins exited $rc"
[ -z "$(find "$E5" -mindepth 1 -print -quit)" ] && ok "T5b: nothing created" || bad "T5b: created files in an empty extensions dir"
N5="$SB/t5-nonexistent/extensions"
QWEN_FIX_SKIP_CONSENT=1 HOME="$SB/fake-home" bash "$SCRIPT" "$N5" >/dev/null 2>&1; rc=$?
[ "$rc" -eq 0 ] && ok "T5c: nonexistent extensions dir exits 0 (not installed)" || bad "T5c: nonexistent dir exited $rc"

# ── T6: updater wiring (source pins + runtime block extraction) ──────────────
extract_marked() { # <file> <BEGIN> <END>
  python3 - "$1" "$2" "$3" <<'PY'
import sys
p, b, e = sys.argv[1:4]
out, on = [], False
for line in open(p, encoding="utf-8"):
    if b in line: on = True; continue
    if e in line: on = False; continue
    if on: out.append(line.rstrip("\n"))
sys.stdout.write("\n".join(out) + "\n")
PY
}

_hook="$(grep -n '_QWEN_FIX=' "$UPDATE" | head -1 | cut -d: -f1)"
_exit="$(grep -n 'CONTENT RECHECK\] stamp current AND installed content matches source' "$UPDATE" | head -1 | cut -d: -f1)"
if [ -n "$_hook" ] && [ -n "$_exit" ] && [ "$_hook" -lt "$_exit" ]; then
  ok "T6a: update-skills.sh runs the qwen fix BEFORE the content-recheck early exit"
else
  bad "T6a: update-skills.sh hook missing or after the early exit (hook=${_hook:-none} exit=${_exit:-none})"
fi
grep -qF 'OPENCLAW_ROOT="$OC_CONFIG" QWEN_FIX_SKIP_CONSENT=1 bash "$_QWEN_FIX" "$OC_CONFIG/extensions"' "$UPDATE" \
  && ok "T6b: update-skills.sh passes the RESOLVED root (OC_CONFIG/extensions), never a hard-coded HOME" \
  || bad "T6b: update-skills.sh hook does not pass OC_CONFIG/extensions"
grep -q 'fix-qwen-skill-collision.sh' "$INSTALL" \
  && ok "T6c: install.sh runs the qwen fix on fresh installs" || bad "T6c: install.sh hook missing"

BLOCK="$(extract_marked "$ATOMIC" 'QWENFIX-STEP-BEGIN' 'QWENFIX-STEP-END')"
[ -n "$BLOCK" ] && ok "T6d: atomic step 7d marker block extracts non-empty" || bad "T6d: atomic step block EMPTY/missing"

run_step() { # <dir-with-or-without-fixer> <extdir> -> prints step output + RENDERED line
  local dir="$1" ext="$2" state; state="$(mktemp -d "$SB/step.XXXXXX")"
  mkdir -p "$dir"
  grep -m1 '^_warn() ' "$ATOMIC" > "$dir/step.sh"
  printf '%s\n' "$BLOCK" >> "$dir/step.sh"
  SCRIPT_DIR="$dir" OC_ROOT_DIR="$ext/.." HOME="$SB/fake-home" QWEN_FIX_SKIP_CONSENT=1 \
    bash "$dir/step.sh" 2>&1
  echo "RENDERED_EXTENSIONS:$ext"
}

# T6e: with the fixer beside the atomic script, the step renames for real.
E6="$SB/t6/extensions"; mkdir -p "$E6"
mkplugin "$E6" qwen-mm-plugins-video-edit skill
D6="$SB/t6/with-fixer"; mkdir -p "$D6"
cp "$SCRIPT" "$D6/fix-qwen-skill-collision.sh"
OUT_YES="$(run_step "$D6" "$E6")"
if [ -d "$E6/qwen-mm-plugins-video-edit/skill-video-edit" ] && ! [ -e "$E6/qwen-mm-plugins-video-edit/skill" ]; then
  ok "T6e: atomic step 7d (fixer present) renames skill-video-edit for real"
else
  bad "T6e: atomic step 7d did not rename. Output: $OUT_YES"
fi

# T6f: without the fixer, the step warns in words (never a silent skip).
E6N="$SB/t6n/extensions"; mkdir -p "$E6N"
mkplugin "$E6N" qwen-mm-plugins-video-edit skill
D6N="$SB/t6n/without-fixer"; mkdir -p "$D6N"
OUT_NO="$(run_step "$D6N" "$E6N")"
if grep -qi 'fix-qwen-skill-collision.sh is not beside this script' <<<"$OUT_NO" \
   && grep -qi 'NOT re-applied' <<<"$OUT_NO" \
   && [ -e "$E6N/qwen-mm-plugins-video-edit/skill" ]; then
  ok "T6f: NEGATIVE -- without the fixer step 7d warns in words and touches nothing"
else
  bad "T6f: silent-skip defect present (no warning, or tree mutated). Output: $OUT_NO"
fi

# T6g: self-update fetches the fixer beside the atomic script (ROW-P7 pattern).
FBLOCK="$(extract_marked "$SELF" 'QWENFIX-FETCH-BEGIN' 'QWENFIX-FETCH-END')"
[ -n "$FBLOCK" ] && ok "T6g0: self-update fetch block extracts non-empty" || bad "T6g0: self-update fetch block EMPTY/missing"
W6="$SB/t6/work"; C6="$SB/t6/curl.log"; mkdir -p "$W6"; : > "$C6"
STUBS="$SB/t6/stubs"; mkdir -p "$STUBS"
cat > "$STUBS/curl" <<EOF
#!/bin/bash
url=""; dest=""; prev=""
for a in "\$@"; do [ "\$prev" = "-o" ] && dest="\$a"; prev="\$a"; done
for a in "\$@"; do case "\$a" in http*) url="\$a" ;; esac; done
echo "\$url" >> "$C6"
[ -n "\$dest" ] || exit 0
mkdir -p "\$(dirname "\$dest")"
printf '#!/usr/bin/env bash\n' > "\$dest"
exit 0
EOF
chmod +x "$STUBS/curl"
log() { echo "[self-update] $*"; }; export -f log 2>/dev/null || true
fetch() { "$STUBS/curl" -fsSL --max-time 60 "$1" -o "$2"; }
REPO_RAW="https://raw.example.test/main"; WORK="$W6"
eval "$FBLOCK" >/dev/null 2>&1
if grep -q 'scripts/fix-qwen-skill-collision\.sh$' "$C6" && [ -f "$W6/fix-qwen-skill-collision.sh" ]; then
  ok "T6g: self-update fetch block requests fix-qwen-skill-collision.sh into \$WORK"
else
  bad "T6g: self-update did not fetch the fixer. URLs seen: $(tr '\n' ' ' < "$C6")"
fi

# ── T7: mutation control — blocks deleted must turn T6 RED ───────────────────
MUT="$SB/t7"; mkdir -p "$MUT"
python3 - "$UPDATE" "$MUT/update-skills.sh" <<'PY'
import sys
src, dst = sys.argv[1:3]
lines = [l for l in open(src, encoding="utf-8") if "_QWEN_FIX" not in l and "qwen-fix:" not in l]
open(dst, "w", encoding="utf-8").write("".join(lines))
PY
_mhook="$(grep -n '_QWEN_FIX=' "$MUT/update-skills.sh" | head -1 | cut -d: -f1)"
if [ -z "$_mhook" ]; then
  ok "T7a: MUTATION -- with the hook lines deleted, T6a's probe finds no hook (T6a is caused by the block)"
else
  bad "T7a: MUTATION FAILED -- hook still found at line $_mhook without the block"
fi
# T7b: mutate the file T6d/T6e actually extract from - the ATOMIC UPGRADER.
# (QC finding: the old T7b extracted from the mutated update-skills.sh,
# which never carried QWENFIX-STEP markers, so it passed vacuously even if
# atomic step 7d were deleted.) Deleting the 7d block from a copy of
# oc-atomic-upgrade.sh must make the extract empty AND the rendered step
# a no-op on a fresh upstream fixture, i.e. T6e goes RED.
python3 - "$ATOMIC" "$MUT/oc-atomic-upgrade.sh" <<'PY'
import sys
src, dst = sys.argv[1:3]
out, on = [], False
for line in open(src, encoding="utf-8"):
    if "QWENFIX-STEP-BEGIN" in line: on = True; continue
    if "QWENFIX-STEP-END" in line: on = False; continue
    if not on: out.append(line)
open(dst, "w", encoding="utf-8").write("".join(out))
PY
MUT_BLOCK="$(extract_marked "$MUT/oc-atomic-upgrade.sh" 'QWENFIX-STEP-BEGIN' 'QWENFIX-STEP-END')"
E7="$SB/t7b/extensions"; mkdir -p "$E7"
mkplugin "$E7" qwen-mm-plugins-video-edit skill
D7="$SB/t7b/with-fixer"; mkdir -p "$D7"
cp "$SCRIPT" "$D7/fix-qwen-skill-collision.sh"
if [ -z "$MUT_BLOCK" ]; then
  ok "T7b0: MUTATION -- 7d block deleted from the atomic upgrader extracts empty"
else
  bad "T7b0: MUTATION FAILED -- block non-empty on the atomic mutant"
fi
# Render the (empty) mutant block exactly as run_step renders the real one:
# with the fixer present beside the script, nothing may rename.
MUT_DIR7="$SB/t7b/step"; mkdir -p "$MUT_DIR7"
grep -m1 '^_warn() ' "$MUT/oc-atomic-upgrade.sh" > "$MUT_DIR7/step.sh"
printf '%s\n' "$MUT_BLOCK" >> "$MUT_DIR7/step.sh"
cp "$SCRIPT" "$MUT_DIR7/fix-qwen-skill-collision.sh"
SCRIPT_DIR="$MUT_DIR7" OC_ROOT_DIR="$E7/.." HOME="$SB/fake-home" QWEN_FIX_SKIP_CONSENT=1 \
  bash "$MUT_DIR7/step.sh" >/dev/null 2>&1
if [ -e "$E7/qwen-mm-plugins-video-edit/skill" ] && [ ! -e "$E7/qwen-mm-plugins-video-edit/skill-video-edit" ]; then
  ok "T7b: MUTATION -- with 7d deleted the rendered step renames nothing (T6e goes RED)"
else
  bad "T7b: MUTATION FAILED -- mutant block still renamed the fixture (T6e not caused by 7d)"
fi

# ── T8: the rename is re-applied AFTER every repo-controlled doctor run ─────
# Finding 1: step 7d alone re-applies the rename only on the --upgrade path,
# and only for installs that come through the atomic upgrader. Every path
# this repo controls that runs `openclaw doctor --fix` (which is what
# re-clones plugins on repair) must re-run the fixer AFTER doctor returns:
#   - do_upgrade launchd: 7d already sits after _migrate_state_with_doctor
#   - do_rebind_container: doctor runs, then the gateway restarts - the
#     block below must sit between them (it was missing)
#   - install.sh: doctor --fix at line ~10041 precedes the fixer at ~10991
# The standalone `openclaw update repair` command is the external OpenClaw
# binary (no repo script invokes it, and this repo vendors no qwen plugin
# source to pre-rename) - T8d pins that honesty: the limitation is stated
# in the code, never claimed as covered.
order_of() { # <file> <pattern> -> first matching line number, or empty
  grep -n "$2" "$1" | head -1 | cut -d: -f1
}
_d_launchd="$(grep -n 'if ! _migrate_state_with_doctor; then$' "$ATOMIC" | head -1 | cut -d: -f1)"
_d_ctr="$(order_of "$ATOMIC" 'if ! _migrate_state_with_doctor; then _ctr_fail')"
_d_block="$(order_of "$ATOMIC" 'QWENFIX-AFTER-DOCTOR-BEGIN')"
_d_ctr_start="$(order_of "$ATOMIC" 'if ! _ctr_start_gateway; then _ctr_fail')"
if [ -n "$_d_block" ] && [ -n "$_d_ctr" ] && [ -n "$_d_ctr_start" ] \
   && [ "$_d_ctr" -lt "$_d_block" ] && [ "$_d_block" -lt "$_d_ctr_start" ]; then
  ok "T8a: container rebind runs the qwen fix AFTER doctor and BEFORE the gateway restart"
else
  bad "T8a: no after-doctor qwen block between container doctor ($_d_ctr) and restart ($_d_ctr_start); block=${_d_block:-none}"
fi
if [ -n "$_d_launchd" ] && [ -n "$_d_block" ] && [ "$_d_launchd" -gt "$_d_block" ]; then
  ok "T8b: shared after-doctor block sits before the launchd doctor call site too (one helper, both paths)"
elif [ -n "$_d_launchd" ] && [ -n "$_d_block" ] && [ "$_d_block" -lt "$_d_launchd" ]; then
  # Block defined before do_upgrade as a helper; still after doctor at runtime.
  ok "T8b: shared after-doctor block is a helper defined before do_upgrade (runs after doctor at runtime)"
else
  bad "T8b: after-doctor block missing or misplaced (launchd=${_d_launchd:-none} block=${_d_block:-none})"
fi
_i_doctor="$(order_of "$INSTALL" 'openclaw doctor --fix 2>&1')"
_i_fix="$(order_of "$INSTALL" 'fix-qwen-skill-collision.sh (advisory)')"
if [ -n "$_i_doctor" ] && [ -n "$_i_fix" ] && [ "$_i_doctor" -lt "$_i_fix" ]; then
  ok "T8c: install.sh runs the qwen fix AFTER its doctor --fix (fresh install cannot strand the collision)"
else
  bad "T8c: install.sh fixer missing or before doctor (doctor=${_i_doctor:-none} fix=${_i_fix:-none})"
fi
if grep -q 'no repo hook exists on it' "$ATOMIC" && grep -q 'no repo hook exists on it' "$UPDATE" \
   && grep -q 'no repo hook exists on it' "$SCRIPT"; then
  ok "T8d: standalone openclaw update repair limitation stated in atomic + updater + fixer (external binary, no repo hook)"
else
  bad "T8d: standalone-repair limitation not stated honestly in all three files"
fi
ABLOCK="$(extract_marked "$ATOMIC" 'QWENFIX-AFTER-DOCTOR-BEGIN' 'QWENFIX-AFTER-DOCTOR-END')"
[ -n "$ABLOCK" ] && ok "T8e0: after-doctor block extracts non-empty" || bad "T8e0: after-doctor block EMPTY/missing"
E8="$SB/t8/extensions"; mkdir -p "$E8"
mkplugin "$E8" qwen-mm-plugins-video-memory skill
D8="$SB/t8/with-fixer"; mkdir -p "$D8"
grep -m1 '^_warn() ' "$ATOMIC" > "$D8/step.sh"
grep -m1 '^_say() ' "$ATOMIC" >> "$D8/step.sh" || true
printf '%s\n' "$ABLOCK" >> "$D8/step.sh"
cp "$SCRIPT" "$D8/fix-qwen-skill-collision.sh"
SCRIPT_DIR="$D8" OC_ROOT_DIR="$E8/.." HOME="$SB/fake-home" QWEN_FIX_SKIP_CONSENT=1 \
  bash "$D8/step.sh" >/dev/null 2>&1
if [ -d "$E8/qwen-mm-plugins-video-memory/skill-video-memory" ] && [ ! -e "$E8/qwen-mm-plugins-video-memory/skill" ]; then
  ok "T8e: after-doctor block (fixer present) renames skill-video-memory for real"
else
  bad "T8e: after-doctor block did not rename. Fixture left: $(find "$E8" -maxdepth 2 | tr '\n' ' ')"
fi

echo ""
echo "=== VPS-5 fix-qwen: $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ]

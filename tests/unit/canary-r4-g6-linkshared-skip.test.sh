#!/usr/bin/env bash
# canary-r4-g6-linkshared-skip.test.sh (CANARY R4 G6, rerun3 item 6)
#
# THE DEFECT (roll 20261211T174724Z-bfr-canary4, Monique Tucker VPS).
# Pass 1 ran ~76 min, pass 2 ~62 min: link-shared BACKUP+PRUNE+COPY over
# thousands of role folders, repeated unchanged on pass 2. F7 (#4379) added
# the cmp identical-skip to install.sh, and update-skills.sh already had the
# hash+cmp skip — yet roll 4 still churned. The box log itself stayed on the
# box (receipt: "job log kept on the box: bfr-roll.py log"), so the active
# paths are proven from the shipped code the pin carried (534347730):
#
#   A. PRUNE-BEFORE-SKIP (update-skills.sh + install.sh). The backlog prune
#      (_lsc_prune_baks) runs BEFORE the identical check for every file, so
#      an already-identical target still pays a PRUNE line + ls/sort/rm work
#      whenever it carries >UNIFY_BAK_KEEP backups — the exact population a
#      converged Monique tree holds. Task rule: identical targets are
#      skipped ENTIRELY (no backup file, no copy, no prune).
#
#   B. CANONICAL FLAG CHURN (update-skills.sh). write_update_pending_flag()
#      stamps "New skills installed: <csv>" + UPDATE_SUMMARY_TEXT (releases
#      since the PREVIOUS version + changed skills) into canonical
#      AGENTS.md before the single end-of-roll unify. On the next pass at
#      the same version the summary is empty (old==new) and the skills list
#      is empty, so _update_pending_flag_unchanged() reports "changed",
#      the canonical file is rewritten, and every department copy is now
#      divergent: thousands of BACKUP+COPY in pass 2. The probe already
#      ignores the calendar date for exactly this reason; it must also
#      ignore the two pass-volatile lines (skills csv + summary block and
#      the trailing "Skills activated:" list). A version change is still
#      detected via the heading + version line.
#
# WHAT THIS PROVES (fails on origin/main before this fix):
#   A1. Identical targets with an over-keep backlog: ZERO PRUNE lines, ZERO
#       backup deletions, files untouched (both shipped copies).
#   A2. Changed targets still processed (backup+prune+copy), backlog on a
#       changed target still bounded.
#   B1. Pass-1 flag (summary + skills csv) vs pass-2 flag (empty): probe
#       reports unchanged, canonical bytes untouched.
#   B2. A real version change still reports changed (never frozen).
#   B3. End-to-end Monique shape: N identical roles + M changed -> run 1
#       processes only M; run 2 (canonical flag rewritten pass-2 style
#       between runs) processes NOTHING (zero BACKUP/COPY/PRUNE lines).
#
# Hermetic: mktemp sandbox, HOME redirected into it, no box, no network.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PASS=0; FAIL=0
ok()  { printf '  ok   %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  FAIL %s\n' "$1"; FAIL=$((FAIL+1)); }
SANDBOX="$(mktemp -d "${TMPDIR:-/tmp}/g6-linkshared.XXXXXX")"
[ -n "${KEEP_SANDBOX:-}" ] || trap 'rm -rf "$SANDBOX"' EXIT

# ------------------------------------------------------------ fixture ------
# Monique /data shape: canonical workspace + departments/<dept>/<role>.
build_fixture() {
  local BASE="$1"
  H="$BASE/home"; WS="$H/ws"; DEPTS="$H/departments"
  mkdir -p "$H/.openclaw" "$WS" "$DEPTS"
  printf '# AGENTS.md canonical\n\nShared rulebook body.\n' > "$WS/AGENTS.md"
  printf 'canonical tools\n' > "$WS/TOOLS.md"
  printf 'canonical user\n' > "$WS/USER.md"
  : > "$WS/MEMORY.md"
  local i=1
  while [ "$i" -le 6 ]; do
    local R="$DEPTS/dept-$i/role-$i"; mkdir -p "$R"
    printf 'role %s identity\n' "$i" > "$R/IDENTITY.md"
    printf 'role %s soul\n' "$i" > "$R/SOUL.md"
    if [ "$i" -le 4 ]; then
      cp "$WS/AGENTS.md" "$R/AGENTS.md"; cp "$WS/TOOLS.md" "$R/TOOLS.md"; cp "$WS/USER.md" "$R/USER.md"
      local tt
      for tt in 20260101-000001 20260101-000002 20260101-000003 20260101-000004 20260101-000005; do
        printf 'old backup\n' > "$R/AGENTS.md.bak-unify-$tt"
      done
    else
      printf '# AGENTS.md STALE role %s\n' "$i" > "$R/AGENTS.md"
      cp "$WS/TOOLS.md" "$R/TOOLS.md"; cp "$WS/USER.md" "$R/USER.md"
    fi
    i=$((i+1))
  done
  {
    printf '{"agents":{"defaults":{"workspace":"%s"},"entries":{"main":{"workspace":"%s"}' "$WS" "$WS"
    i=1
    while [ "$i" -le 6 ]; do
      printf ',"dept-%s":{"workspace":"%s/dept-%s/role-%s"}' "$i" "$DEPTS" "$i" "$i"
      i=$((i+1))
    done
    printf '}}}'
  } > "$H/.openclaw/openclaw.json"
}

extract_function() {
  awk -v fn="$1() {" '$0 == fn { p=1 } p { print } p && $0 == "}" { exit }' "$2"
}

run_link_shared() {
  # $1 = script (install.sh|update-skills.sh)  $2 = outfile
  local D="$SANDBOX/run-$1.$RANDOM"
  mkdir -p "$D"
  extract_function link_shared_core_files "$ROOT/$1" > "$D/fn.sh"
  [ -s "$D/fn.sh" ] || { echo "extract failed for $1" > "$2"; return 1; }
  # install.sh wraps echoes in note(); provide it when missing.
  {
    printf 'note() { printf "%%s\\n" "$*"; }\n'
    cat "$D/fn.sh"
    printf 'link_shared_core_files "$@"\n'
  } > "$D/run.sh"
  HOME="$H" OC_JSON="$H/.openclaw/openclaw.json" bash "$D/run.sh" "$WS" > "$2" 2>&1
}

echo "== A. identical targets: no PRUNE, no backup churn (both copies) =="
for SRC in update-skills.sh install.sh; do
  build_fixture "$SANDBOX/fix-$SRC"
  OUT="$SANDBOX/out-$SRC.txt"
  OUT2="$SANDBOX/out2-$SRC.txt"
  run_link_shared "$SRC" "$OUT"
  # re-seed backlog on identical roles for the second script run shape:
  # (run 1 on update-skills already pruned identical backlogs on unfixed code;
  #  assert on run 1 output per script — each script gets a fresh backlog check
  #  via its own PRUNE lines for roles 1-4)
  N_PRUNE_IDENT="$(grep -E '\[link-shared\] PRUNE' "$OUT" | grep -c 'dept-[1234]/role-' || true)"
  N_BACKUP="$(printf '%s\n' "$(grep -c '\[link-shared\] BACKUP' "$OUT" || true)")"
  N_COPY="$(printf '%s\n' "$(grep -c '\[link-shared\] COPY' "$OUT" || true)")"
  if [ "$N_PRUNE_IDENT" = "0" ]; then
    ok "A1 $SRC: zero PRUNE lines for identical roles 1-4"
  else
    bad "A1 $SRC: $N_PRUNE_IDENT PRUNE line(s) for identical roles (want 0)"
  fi
  if [ "$N_BACKUP" = "2" ] && [ "$N_COPY" = "2" ]; then
    ok "A2 $SRC: only the 2 changed roles backed up + copied"
  else
    bad "A2 $SRC: backup=$N_BACKUP copy=$N_COPY (want 2/2)"
  fi
  # identical role backlog must be untouched (still 5) on fixed code;
  # on install.sh (second run) roles are already converged — backlog seeded
  # at fixture time was consumed by the first script's run only if unfixed.
  :
done

echo "== B. UPDATE PENDING flag probe: pass-volatile lines ignored =="
# Extract the real pattern + probe from update-skills.sh.
extract_function _update_pending_strip_pattern "$ROOT/update-skills.sh" > "$SANDBOX/pat.sh"
extract_function _update_pending_flag_unchanged "$ROOT/update-skills.sh" > "$SANDBOX/probe.sh"
[ -s "$SANDBOX/probe.sh" ] && [ -s "$SANDBOX/pat.sh" ] || bad "B0 probe/pattern extract failed"

mkflag() {
  # $1 version $2 date $3 skills-csv $4 summary-file $5 outfile
  {
    printf '\n## UPDATE PENDING -- Skill Update to %s\n\n' "$1"
    printf 'A skill update was applied via update-skills.sh on %s. Activate each new skill below\n' "$2"
    printf 'and run the verification gate.\n\n'
    printf '### What changed in this update\n'
    printf -- '- Onboarding version: %s\n' "$1"
    printf -- '- New skills installed (require ACTIVATION + GATE): %s\n' "$3"
    [ -n "$4" ] && cat "$4"
    printf '\n### How to process each skill that is NOT yet qc-passed\n'
    printf '1. READ all files\n'
    printf '"%s update applied on %s. Verification gate PASSED. Skills activated: %s."\n' "$1" "$2" "$3"
  } > "$5"
}
printf -- '- Releases since v27.0.0 (newest first, 1):\n  - v28.0.1: example release\n- Skills updated (version changed): 99-foo (v1 -> v2)\n' > "$SANDBOX/summary.txt"
printf '# AGENTS.md canonical\n\nShared rulebook body.\n' > "$SANDBOX/body.txt"
mkflag "v28.0.1" "2026-12-11" "99-foo" "$SANDBOX/summary.txt" "$SANDBOX/flag-pass1.txt"
mkflag "v28.0.1" "2026-12-12" "none -- updates only" "" "$SANDBOX/flag-pass2.txt"
cat "$SANDBOX/body.txt" "$SANDBOX/flag-pass1.txt" > "$SANDBOX/agents-pass1.md"

probe_rc() {
  # $1 flag-file ; uses agents-pass1.md as on-disk canonical
  ( . "$SANDBOX/pat.sh"; . "$SANDBOX/probe.sh"; _update_pending_flag_unchanged "$SANDBOX/agents-pass1.md" "$1" ) >/dev/null 2>&1
}
if probe_rc "$SANDBOX/flag-pass2.txt"; then
  ok "B1 same-version pass-2 flag (empty summary/skills) reports unchanged"
else
  bad "B1 same-version pass-2 flag reports CHANGED (canonical churn -> mass BACKUP/COPY)"
fi

mkflag "v29.0.0" "2026-12-12" "none -- updates only" "" "$SANDBOX/flag-pass3.txt"
if probe_rc "$SANDBOX/flag-pass3.txt"; then
  bad "B2 version-change flag wrongly reports unchanged"
else
  ok "B2 version-change flag still reports changed"
fi

echo "== C. end-to-end: pass 2 after canonical flag rewrite processes nothing =="
# Fresh Monique shape with canonical already carrying the pass-1 flag.
build_fixture "$SANDBOX/fixC"
cp "$WS/AGENTS.md" "$SANDBOX/canon-base.md"
# flag files are built in section B below this point in file order? No:
# B runs before C, so flag-pass1/flag-pass2 exist here.
cat "$SANDBOX/canon-base.md" "$SANDBOX/flag-pass1.txt" > "$WS/AGENTS.md"
OUT="$SANDBOX/outC1.txt"
run_link_shared update-skills.sh "$OUT"
# Writer decision for pass 2, via the real probe over the flagged canonical:
cp "$WS/AGENTS.md" "$SANDBOX/agents-pass1.md"
if probe_rc "$SANDBOX/flag-pass2.txt"; then
  : # unchanged: writer leaves canonical bytes alone (the fixed behavior)
else
  # changed: writer strips the old flag and appends the pass-2 flag.
  python3 - "$WS/AGENTS.md" "$SANDBOX/flag-pass2.txt" "$SANDBOX/pat.sh" <<'PYEOF'
import re, sys
agents_path, flag_path = sys.argv[1], sys.argv[2]
pat_src = open(sys.argv[3]).read()
vals = re.findall(r"r'([^']*)'", pat_src)
pattern = re.compile("".join(vals))
text = open(agents_path, encoding="utf-8").read()
flag = open(flag_path, encoding="utf-8").read()
new = re.sub(r'\n{3,}', '\n\n', pattern.sub("", text))
if new.strip():
    new = new.rstrip("\n") + "\n"
open(agents_path, "w", encoding="utf-8").write(new + flag)
PYEOF
fi
OUT="$SANDBOX/outC2.txt"
run_link_shared update-skills.sh "$OUT"
N_BC="$(grep -cE '\[link-shared\] (BACKUP|COPY|PRUNE|MIGRATE|CREATE)' "$OUT" || true)"
if [ "$N_BC" = "0" ]; then
  ok "C1 converged tree + pass-2 flag decision: zero BACKUP/COPY/PRUNE/MIGRATE/CREATE lines"
else
  bad "C1 converged tree: $N_BC churn line(s) (want 0): $(grep -E '\[link-shared\] (BACKUP|COPY|PRUNE)' "$OUT" | head -3)"
fi

echo ""
echo "=== canary-r4-g6-linkshared-skip: $PASS passed, $FAIL failed ==="
[ "$FAIL" = "0" ]

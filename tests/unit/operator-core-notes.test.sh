#!/usr/bin/env bash
# tests/unit/operator-core-notes.test.sh
# -----------------------------------------------------------------------------
# ROW-Q6 / DEC8 order Q6 (audit P10#59): Eddie's Mac mini access must be written
# into the core files the agents actually LOAD, on the operator box only, and it
# must be a managed block a roll keeps rather than a hand-edit a wipe removes.
#
# THE DEFECT THIS LOCKS (measured on the operator Mac 2026-12-09):
#   The section existed only in <root>/workspace/AGENTS.md and TOOLS.md —
#   agents.defaults.workspace is a DIFFERENT folder, so 67 of 70 registered
#   agents carried 0 lines about it, and nothing in this repo shipped it.
#
# WHAT THIS PROVES (runs the REAL shipped driver + block library):
#   T1  NOT-OPERATOR-BOX: no OPERATOR_BOX=1 marker -> exit 0, VERDICT
#       NOT-OPERATOR-BOX, and NOTHING is written into a client-box workspace.
#   T2  --check on the operator box with the section only in a folder nobody
#       loads -> exit 1, VERDICT MISSING naming the canonical files. This is the
#       pre-fix state and the test fails on main because the driver is absent.
#   T3  --apply stamps BOTH files, read-back verified, VERDICT STAMPED; the block
#       carries the alias, both env variable-name families, and the headless and
#       GO rules; a second --apply is a byte-identical no-op (idempotent).
#   T4  a hand-written section (the old shape, heading only, no marker) is
#       recognised: --check reports PRESENT and --apply never duplicates it.
#   T5  wiring: apply-fleet-standards.sh runs the driver (source assertion), so a
#       roll in the update path keeps the block without anyone remembering it.
#   T6  ANTI-VACUITY: on a client-shaped box (no marker) the same driver that
#       stamps T3 writes nothing — so T3 measures the marker, not the driver.
#
# Hermetic: its own sandbox, HOME pointed inside it, read-only over the checkout,
# no network, no real box. Never reads the real secrets file.
# Run: bash tests/unit/operator-core-notes.test.sh
# -----------------------------------------------------------------------------
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DRIVER="$ROOT/scripts/operator-core-notes.sh"
BLOCKS="$ROOT/shared-utils/operator-notes-blocks.sh"
PASS=0; FAIL=0
ok()  { printf '  ok   %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  FAIL %s\n' "$1"; FAIL=$((FAIL+1)); }
SANDBOX="$(mktemp -d)"; trap 'rm -rf "$SANDBOX"' EXIT

# the driver resolves BLOCKS beside its own checkout; run the real tree
mkbox() { # $1=label $2=operator(1|0) -> prints HOME
  local D="$SANDBOX/$1" home="$SANDBOX/$1/home"
  mkdir -p "$home/.openclaw/secrets" "$home/clawd"
  cat > "$home/.openclaw/openclaw.json" <<JSON
{"agents":{"defaults":{"workspace":"$home/clawd"},"entries":{"main":{"workspace":"$home/clawd"}}}}
JSON
  if [ "$2" = "1" ]; then printf 'OPERATOR_BOX=1\n' > "$home/.openclaw/secrets/.env"
  else printf 'SOMEKEY=x\n' > "$home/.openclaw/secrets/.env"; fi
  chmod 600 "$home/.openclaw/secrets/.env"
  printf '%s' "$home"
}

# --- T1 client box: no marker -> NOT-OPERATOR-BOX, nothing written -----------
H="$(mkbox client 0)"
OUT="$(HOME="$H" bash "$DRIVER" --apply 2>&1)"; RC=$?
printf '%s' "$OUT" | grep -q '^OPERATOR-NOTES: NOT-OPERATOR-BOX$' && [ "$RC" -eq 0 ] \
  && ok "T1 client box reports NOT-OPERATOR-BOX (rc=0)" || bad "T1 verdict/rc wrong: rc=$RC out=$OUT"
[ ! -s "$H/clawd/AGENTS.md" ] && [ ! -s "$H/clawd/TOOLS.md" ] \
  && ok "T1 client box workspace left untouched" || bad "T1 client box was written"

# --- T2 operator box, section only in the folder nobody loads -> MISSING -----
H="$(mkbox operator 1)"
mkdir -p "$H/.openclaw/workspace"
printf '<!-- EDDOE_MAC_MINI_V1 -->\nold hand copy\n<!-- END EDDOE_MAC_MINI_V1 -->\n' > "$H/.openclaw/workspace/TOOLS.md"
OUT="$(HOME="$H" bash "$DRIVER" --check 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && printf '%s' "$OUT" | grep -q '^OPERATOR-NOTES: MISSING ' \
  && ok "T2 --check: canonical files MISSING on the pre-fix state (rc=1)" || bad "T2 rc=$RC out=$OUT"
printf '%s' "$OUT" | grep -q "agents_file=$H/clawd/AGENTS.md" \
  && ok "T2 verdict names the file agents actually load" || bad "T2 verdict does not name $H/clawd/AGENTS.md"

# --- T3 --apply stamps both, verified, idempotent ----------------------------
OUT="$(HOME="$H" bash "$DRIVER" --apply 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && printf '%s' "$OUT" | grep -q '^OPERATOR-NOTES: STAMPED ' \
  && ok "T3 --apply STAMPED (rc=0)" || bad "T3 rc=$RC out=$OUT"
for f in AGENTS.md TOOLS.md; do
  grep -qF '<!-- EDDOE_MAC_MINI_V1 -->' "$H/clawd/$f" && grep -qF '<!-- END EDDOE_MAC_MINI_V1 -->' "$H/clawd/$f" \
    && ok "T3 $f carries the managed block with its END marker" || bad "T3 $f missing the block/marker"
done
grep -q 'rescue-eddie-otts' "$H/clawd/AGENTS.md" && grep -q 'EDDOE_MAC_MINI_' "$H/clawd/TOOLS.md" \
  && grep -q 'CF_ACCESS_EDDIE_OTTS_' "$H/clawd/TOOLS.md" \
  && ok "T3 block names the alias and both variable families" || bad "T3 block missing alias/variable names"
grep -q 'Headless only' "$H/clawd/AGENTS.md" && grep -q 'explicit GO' "$H/clawd/AGENTS.md" \
  && ok "T3 headless rule and GO rule present" || bad "T3 rules missing"
S1="$(cat "$H/clawd/AGENTS.md")"
OUT="$(HOME="$H" bash "$DRIVER" --apply 2>&1)"
S2="$(cat "$H/clawd/AGENTS.md")"
[ "$S1" = "$S2" ] && ok "T3 second --apply is a byte-identical no-op" || bad "T3 second --apply rewrote the file"
OUT="$(HOME="$H" bash "$DRIVER" --check 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && printf '%s' "$OUT" | grep -q '^OPERATOR-NOTES: PRESENT ' \
  && ok "T3 --check now PRESENT (rc=0)" || bad "T3 post-check rc=$RC out=$OUT"

# --- T4 hand-written heading only (old shape) is never duplicated ------------
H4="$(mkbox hand 1)"
printf "## Eddie's Mac mini — access (added 2026-12-09)\nhand text\n" > "$H4/clawd/AGENTS.md"
printf "## Eddie's Mac mini — tool commands\nhand text\n" > "$H4/clawd/TOOLS.md"
B4="$(cat "$H4/clawd/AGENTS.md" | wc -c | tr -d ' ')"
OUT="$(HOME="$H4" bash "$DRIVER" --check 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && printf '%s' "$OUT" | grep -q '^OPERATOR-NOTES: PRESENT ' \
  && ok "T4 hand-written section recognised as PRESENT" || bad "T4 rc=$RC out=$OUT"
OUT="$(HOME="$H4" bash "$DRIVER" --apply 2>&1)"
A4="$(cat "$H4/clawd/AGENTS.md" | wc -c | tr -d ' ')"
[ "$B4" = "$A4" ] && ok "T4 --apply adds nothing to a file that already has the section" || bad "T4 duplicated the section ($B4 -> $A4)"

# --- T5 wiring: the roll path runs the driver -------------------------------
grep -q 'operator-core-notes.sh' "$ROOT/scripts/apply-fleet-standards.sh" \
  && grep -q 'bash "\$_OCN_SCRIPT" --apply' "$ROOT/scripts/apply-fleet-standards.sh" \
  && ok "T5 apply-fleet-standards.sh (run by update-skills.sh and install.sh) stamps it" \
  || bad "T5 driver is not wired into the roll path"

# --- T6 anti-vacuity: same driver, client box, writes nothing ---------------
H6="$(mkbox clientv 0)"
HOME="$H6" bash "$DRIVER" --apply >/dev/null 2>&1
{ [ ! -s "$H6/clawd/AGENTS.md" ] && [ ! -s "$H6/clawd/TOOLS.md" ]; } \
  && ok "T6 T3 measures the operator marker, not the driver" || bad "T6 client box got the operator block"

echo ""
echo "operator-core-notes: PASS=$PASS FAIL=$FAIL"
[ "$FAIL" -eq 0 ]

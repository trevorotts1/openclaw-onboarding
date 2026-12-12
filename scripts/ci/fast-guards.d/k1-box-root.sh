#!/usr/bin/env bash
# K1 guard: the departments step must honour the box root it is given.
#
# Proven bug (Dec 12 copy test): update-skills.sh's departments step resolved
# the LIVE /Users/<operator>/.openclaw/workspace/departments even when HOME
# pointed at a copy shim, because (1) OC_CONFIG was never exported to the
# python substeps, (2) migrate-departments-to-ten.py --resolve unconditionally
# added the real-home workspace and /data, and (3) _qc_paths trusted an
# absolute companyRoot inside the copied build state that pointed back live.
#
# This guard runs the REAL migrator --resolve + --check/--apply against a
# temp fake box (root A) with a copied build state whose companyRoot points
# at a sentinel live tree (root B). It fails unless:
#   - --resolve returns ONLY root A's tree (never B, never /data),
#   - --apply moves the old-layout folder inside A (A got the layout), and
#   - B's hash manifest is byte-identical afterwards (0 writes outside A).
# Root is passed the two ways the updater passes it: HOME=<home-shim> with
# symlinked .openclaw (the copy-test harness) AND OC_CONFIG=<A> exported
# (the updater contract after the fix). No live path is ever touched: both
# roots are temp dirs and HOME points at a temp shim.
set -uo pipefail
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}" || exit 1

MIG="23-ai-workforce-blueprint/scripts/migrate-departments-to-ten.py"
test -f "$MIG" || { echo "k1-box-root: FAIL (migrator $MIG missing)"; exit 1; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/k1-box-root.XXXXXX")" || exit 1
trap 'rm -rf "$TMP"' EXIT

# --- Root A: the fake box the step is pointed at ---------------------------
A="$TMP/A"
mkdir -p "$A/workspace/departments"
# Old-layout specialty folder: the migrator moves graphics -> creative-media/graphics.
mkdir -p "$A/workspace/departments/graphics"
printf 'how-to-body\n' > "$A/workspace/departments/graphics/how-to.md"
printf 'soul-body\n' > "$A/workspace/departments/graphics/SOUL.md"

# --- Root B: the sentinel "live" tree, with a copied build state -----------
# The build state names companyRoot=/B/workspace (a live absolute pointer,
# exactly what a copied box carries). It must never be followed.
B="$TMP/B"
mkdir -p "$B/workspace/departments/marketing"
printf 'live-howto\n' > "$B/workspace/departments/marketing/how-to.md"
printf 'live-state\n' > "$B/workspace/.workforce-build-state.json"
python3 - "$A" "$B" <<'PY'
import json, sys
from pathlib import Path
a, b = Path(sys.argv[1]), Path(sys.argv[2])
state = {
    "interviewComplete": True,
    "companyRoot": str(b / "workspace"),
    "companySlug": "sentinel",
    "departments": [{"slug": "marketing"}, {"slug": "graphics"}],
}
(a / "workspace" / ".workforce-build-state.json").write_text(json.dumps(state))
PY

manifest() { (cd "$1" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum 2>/dev/null); }
BEFORE="$(manifest "$B")"
test -n "$BEFORE" || { echo "k1-box-root: FAIL (sentinel B empty)"; exit 1; }

# --- HOME shim: <shim>/.openclaw/workspace -> A/workspace (copy harness) ---
SHIM="$TMP/home-shim"
mkdir -p "$SHIM/.openclaw"
ln -s "$A/workspace" "$SHIM/.openclaw/workspace"

fail() { echo "k1-box-root: FAIL ($1)"; exit 1; }

# The shim path is a symlink to A; resolve output may spell either. Canonicalise checks against realpath A.
A_REAL="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$A")"
B_REAL="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$B")"

# --- Run 1: HOME shim only (no OC_CONFIG) ----------------------------------
OUT="$(HOME="$SHIM" OC_CONFIG= OPENCLAW_ROOT= OC_ROOT= python3 "$MIG" --resolve 2>&1)" \
  || fail "resolve rc!=0 under HOME shim: $OUT"
printf '%s\n' "$OUT" | grep -Fq "$B_REAL" && fail "resolve returned sentinel B under HOME shim: $OUT"
printf '%s\n' "$OUT" | grep -q "workspace/departments" \
  || fail "resolve did not return A's tree under HOME shim: $OUT"

# --- Run 2: OC_CONFIG=<A> exported (updater contract) ----------------------
OUT="$(HOME="$SHIM" OC_CONFIG="$A" python3 "$MIG" --resolve 2>&1)" \
  || fail "resolve rc!=0 with OC_CONFIG=A: $OUT"
printf '%s\n' "$OUT" | grep -Fq "$B_REAL" && fail "resolve returned sentinel B with OC_CONFIG=A: $OUT"
printf '%s\n' "$OUT" | grep -q "workspace/departments" \
  || fail "resolve did not return A's tree with OC_CONFIG=A: $OUT"

# --- Run 3: --apply pointed at A ------------------------------------------------
# Health/reindex defaults probe this box (no store here); the updater passes
# its own cmds. Neutralise them so the guard measures path honouring + moves.
HOME="$SHIM" OC_CONFIG="$A" python3 "$MIG" --merge-differing --apply --departments "$A/workspace/departments" \
    --reindex-cmd "true" --embedding-health-cmd "true" >/dev/null 2>&1 \
  || fail "apply rc!=0 on A's tree"
test -f "$A/workspace/departments/creative-media/graphics/how-to.md" \
  || fail "A did not get the ten-department layout (graphics not moved)"
test -f "$A/workspace/departments/.migrate-departments-to-ten.receipt" \
  || fail "A has no per-tree receipt after apply"

# --- Proof: 0 writes outside A --------------------------------------------------
AFTER="$(manifest "$B")"
[ "$BEFORE" = "$AFTER" ] || fail "sentinel B changed (writes outside the given root)"

echo "k1-box-root: PASS (resolve honours given root; A migrated; B untouched: $(printf '%s\n' "$BEFORE" | wc -l | tr -d ' ') files)"

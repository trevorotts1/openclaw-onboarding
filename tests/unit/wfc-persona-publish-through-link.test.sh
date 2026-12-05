#!/usr/bin/env bash
# tests/unit/wfc-persona-publish-through-link.test.sh
# ─────────────────────────────────────────────────────────────────────────────
# F-15 (I-25): the persona publish tools must work through the `personas` LINK.
#
#   22-book-to-persona-coaching-leadership-system/personas
#     -> ../23-ai-workforce-blueprint/department-groups/quality-reliability/
#        22-book-to-persona-coaching-leadership-system/personas
#
# A bare `find "$SK22/personas"` does not descend a symlink given as its start
# path, so it counted 0 blueprint dirs: build-and-publish.sh refused the triad,
# and publish-personas-to-fleet.sh would publish N=0. Worse, the rollback did
# `rm -rf "$REPO_PERSONAS"`, which for a symlink removes the LINK and orphans
# the real Skill-23 home, then re-created it as a plain directory.
#
# This test is HERMETIC and NEVER PUBLISHES ANYTHING: it runs the publish
# script only in --no-asset mode (embed + upload stubbed out — documented in
# the script header as "HERMETIC: ... SKIP the embed + asset publish (d)").
#
#   (a) the REAL tree: `find -L` through the link counts the real folder's 105
#       persona dirs; the old bare `find` counts 0 — proving the fix is load
#       bearing, not cosmetic.
#   (b) both scripts carry `find -L` at the counting sites and a refuse-when-0.
#   (c) a fixture whose `personas` is a symlink publishes through it: count
#       moves to N, the new blueprint lands in the REAL folder, the link is
#       still a symlink afterwards.
#   (d) a forced mid-publish failure (out-of-vocabulary tag, exit 4 — it fails
#       AFTER the blueprint writes) restores the real tree BYTE FOR BYTE and
#       leaves the link a link.
#   (e) a dangling `personas` link refuses (nonzero) instead of publishing N=0.
# ─────────────────────────────────────────────────────────────────────────────
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SK22="$REPO_ROOT/22-book-to-persona-coaching-leadership-system"
PIPE="$SK22/pipeline"
PUBLISH="$PIPE/publish-personas-to-fleet.sh"
BUILD_PUBLISH="$REPO_ROOT/shared-utils/prebuilt-index/build-and-publish.sh"

PASS=0; FAIL=0
pass() { echo "  PASS: $*"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $*"; FAIL=$((FAIL+1)); }

for f in "$PUBLISH" "$BUILD_PUBLISH"; do
    [ -f "$f" ] || { echo "FATAL: missing $f"; exit 2; }
done

SB="$(mktemp -d -t wfc-f15-link.XXXXXX)"
trap 'rm -rf "$SB"' EXIT

# ── (a) the real tree counts through the link ────────────────────────────────
echo "=== (a) real tree: count through the personas link ==="
[ -L "$SK22/personas" ] && pass "repo personas is a symlink (the F-15 premise holds)" \
    || fail "repo personas is NOT a symlink — this test no longer proves F-15"
REAL_N="$(find -L "$SK22/personas" -mindepth 1 -maxdepth 1 -type d | wc -l | tr -d ' ')"
BARE_N="$(find "$SK22/personas" -mindepth 1 -maxdepth 1 -type d | wc -l | tr -d ' ')"
[ "$REAL_N" = "105" ] && pass "find -L through the link counts 105 real persona dirs" \
    || fail "find -L counted $REAL_N (expected 105 on the real tree)"
[ "$BARE_N" = "0" ] && pass "old bare find counted 0 (the exact bug F-15 fixes)" \
    || fail "bare find counted $BARE_N (expected 0 — fixture drifted, test is blind)"

# ── (b) the scripts carry the fix at the counting sites ─────────────────────
echo "=== (b) scripts use find -L and refuse a 0 count ==="
grep -q 'find -L "$SK22/personas" -mindepth 1 -maxdepth 1 -type d' "$BUILD_PUBLISH" \
    && pass "build-and-publish.sh counts with find -L" || fail "build-and-publish.sh has no find -L count"
grep -q 'REFUSING TO PUBLISH: found 0 persona blueprint dirs' "$BUILD_PUBLISH" \
    && pass "build-and-publish.sh refuses a 0 count" || fail "build-and-publish.sh does not refuse 0"
grep -q 'find -L "$REPO_PERSONAS" -mindepth 1 -maxdepth 1 -type d' "$PUBLISH" \
    && pass "publish-personas-to-fleet.sh counts with find -L" || fail "publish script has no find -L count"
grep -q 'found 0 persona blueprint dirs' "$PUBLISH" \
    && pass "publish-personas-to-fleet.sh refuses a 0 count" || fail "publish script does not refuse 0"
grep -q 'pwd -P' "$PUBLISH" \
    && pass "publish script resolves REPO_PERSONAS to its real path (pwd -P)" \
    || fail "publish script does not resolve REPO_PERSONAS with pwd -P"
grep -q 'rm -rf "\$REPO_PERSONAS"' "$PUBLISH" \
    && fail "publish script still rm -rf's REPO_PERSONAS (would delete the link)" \
    || pass "publish script never rm -rf's REPO_PERSONAS"

# ── fixture builders (real persona home + symlinked personas) ───────────────
mk_repo_linked() {  # $1=root $2..=slugs ; personas is a RELATIVE symlink
    local root="$1"; shift
    local sk="$root/22-book-to-persona-coaching-leadership-system"
    mkdir -p "$sk" "$root/persona-home" "$root/shared-utils/prebuilt-index"
    ln -s ../persona-home "$sk/personas"
    ROOT="$root" python3 - "$@" <<'PY'
import json, os, sys
root = os.environ["ROOT"]; slugs = sys.argv[1:]
sk = root + "/22-book-to-persona-coaching-leadership-system"
cat = {"schemaVersion": "1.1", "created": "2026-01-01",
       "domainTags": ["leadership"], "perspectiveTags": ["mens-challenges"],
       "personas": {}, "lastUpdated": "2026-01-01"}
for s in slugs:
    cat["personas"][s] = {"author": "A", "book": "B",
                          "domain": ["leadership"], "perspective": [], "custom": ["x-tag"]}
json.dump(cat, open(sk + "/persona-categories.json", "w"), indent=2)
man = {"persona_count": len(slugs), "canonical_persona_count": len(slugs),
       "chunk_count": 10, "sha256": "deadbeef",
       "release_tag": "prebuilt-index-v0.0.1",
       "asset_url": "https://example.invalid/none.gz", "persona_set_md5": "x"}
json.dump(man, open(root + "/shared-utils/prebuilt-index/INDEX-MANIFEST.json", "w"), indent=2)
PY
    local s
    for s in "$@"; do
        mkdir -p "$root/persona-home/$s"
        printf '# %s\n\nRepo blueprint body.\n' "$s" > "$root/persona-home/$s/persona-blueprint.md"
    done
}

mk_ws() {  # $1=ws $2..=slugs  ; $3 onward may include p-bad-* to force exit 4
    local ws="$1"; shift
    mkdir -p "$ws/personas"
    WS="$ws" python3 - "$@" <<'PY'
import json, os, sys
ws = os.environ["WS"]; slugs = sys.argv[1:]
cat = {"schemaVersion": "1.1", "created": "2026-01-01",
       "domainTags": ["leadership"], "perspectiveTags": ["mens-challenges"],
       "personas": {}, "lastUpdated": "2026-06-30"}
for s in slugs:
    # p-bad-* gets an out-of-vocabulary tag -> controlled-vocab violation (exit 4)
    custom = ["NOT-IN-THE-CONTROLLED-VOCAB"] if s.startswith("p-bad") else ["x-tag"]
    cat["personas"][s] = {"author": "A", "book": "B",
                          "domain": ["leadership"], "perspective": [], "custom": custom}
json.dump(cat, open(ws + "/persona-categories.json", "w"), indent=2)
PY
    local s
    for s in "$@"; do
        mkdir -p "$ws/personas/$s"
        printf '# %s\n\nWorkspace blueprint body.\n' "$s" > "$ws/personas/$s/persona-blueprint.md"
        cat > "$ws/personas/$s/embedding-receipt.json" <<JSON
{"persona_id": "$s", "status": "deferred",
 "reason": "embedding: deferred (no key / key invalid)",
 "indexer_exit_code": 4, "timestamp": "2026-06-30T00:00:00"}
JSON
    done
}

tree_md5_through_link() {  # fingerprint the REAL folder through the link
    local root="$1"
    ( cd "$root" && \
      find -L 22-book-to-persona-coaching-leadership-system/personas -type f | sort | xargs cat 2>/dev/null; \
      cat 22-book-to-persona-coaching-leadership-system/persona-categories.json; \
      cat shared-utils/prebuilt-index/INDEX-MANIFEST.json ) | \
      { md5sum 2>/dev/null || md5 -q 2>/dev/null; } | awk '{print $1}'
}

real_dir_count() { find -L "$1/22-book-to-persona-coaching-leadership-system/personas" \
                     -mindepth 1 -maxdepth 1 -type d | wc -l | tr -d ' '; }

# ── (c) publish --no-asset writes THROUGH the link ──────────────────────────
echo "=== (c) publish --no-asset through a symlinked personas folder ==="
RC="$SB/c-repo"; WC="$SB/c-ws"
mk_repo_linked "$RC" p-one p-two
mk_ws          "$WC" p-one p-two p-three-new
[ -L "$RC/22-book-to-persona-coaching-leadership-system/personas" ] \
    && pass "fixture personas is a relative symlink" || fail "fixture symlink not created"
before_n="$(real_dir_count "$RC")"
[ "$before_n" = "2" ] && pass "fixture real folder starts at 2 persona dirs" \
    || fail "fixture baseline wrong: $before_n"
rc=0; "$PUBLISH" --repo "$RC" --workspace "$WC" --no-asset --yes >"$SB/c.log" 2>&1 || rc=$?
[ "$rc" -eq 0 ] && pass "publish --no-asset exit 0 through the link" \
    || { fail "publish --no-asset exit $rc through the link"; sed -n '1,40p' "$SB/c.log"; }
after_n="$(real_dir_count "$RC")"
[ "$after_n" = "3" ] && pass "count through the link moved to N=3 (was 0 before F-15)" \
    || fail "count through the link is $after_n after publish (expected 3)"
[ -f "$RC/persona-home/p-three-new/persona-blueprint.md" ] \
    && pass "new blueprint landed in the REAL folder behind the link" \
    || fail "new blueprint did NOT land in the real folder"
[ -L "$RC/22-book-to-persona-coaching-leadership-system/personas" ] \
    && pass "personas is STILL a symlink after a successful publish" \
    || fail "publish replaced the link with a real directory"
rc=0; "$PIPE/assert-personas-published.sh" --repo "$RC" --repo-only >/dev/null 2>&1 || rc=$?
[ "$rc" -eq 0 ] && pass "guard --repo-only agrees after a publish through the link" \
    || fail "guard --repo-only exit $rc after publish through the link"

# ── (d) forced mid-publish failure restores byte for byte ───────────────────
echo "=== (d) mid-publish failure restores the real tree byte for byte ==="
RD="$SB/d-repo"; WD="$SB/d-ws"
mk_repo_linked "$RD" p-one p-two
mk_ws          "$WD" p-one p-two p-three-new p-bad-vocab
snap_before="$(tree_md5_through_link "$RD")"
n_before="$(real_dir_count "$RD")"
rc=0; "$PUBLISH" --repo "$RD" --workspace "$WD" --no-asset --yes >"$SB/d.log" 2>&1 || rc=$?
[ "$rc" -eq 4 ] && pass "publish exits 4 (out-of-vocab tag — fails AFTER blueprint writes)" \
    || { fail "publish exit was $rc (expected 4)"; sed -n '1,40p' "$SB/d.log"; }
[ -f "$RD/persona-home/p-three-new/persona-blueprint.md" ] \
    && fail "the mid-run write to p-three-new survived (no rollback)" \
    || pass "mid-run blueprint write was rolled back out of the real folder"
snap_after="$(tree_md5_through_link "$RD")"
[ "$snap_before" = "$snap_after" ] \
    && pass "real tree restored BYTE FOR BYTE through the link (rollback)" \
    || fail "real tree changed after rollback ($snap_before != $snap_after)"
[ "$(real_dir_count "$RD")" = "$n_before" ] \
    && pass "real folder still has its $n_before persona dirs after rollback" \
    || fail "real folder drifted after rollback: $(real_dir_count "$RD") dirs"
[ -L "$RD/22-book-to-persona-coaching-leadership-system/personas" ] \
    && pass "personas is STILL a symlink after rollback (link never rm -rf'd)" \
    || fail "rollback destroyed the symlink (the F-15 data-loss bug)"

# ── (e) a dangling link refuses instead of publishing N=0 ───────────────────
echo "=== (e) dangling personas link refuses (never publishes N=0) ==="
RE="$SB/e-repo"; WE="$SB/e-ws"
mk_repo_linked "$RE" p-one
mk_ws          "$WE" p-one
rm -rf "$RE/persona-home"
rc=0; "$PUBLISH" --repo "$RE" --workspace "$WE" --no-asset --yes >"$SB/e.log" 2>&1 || rc=$?
[ "$rc" -ne 0 ] && pass "publish refuses a dangling personas link (exit $rc)" \
    || fail "publish exited 0 on a dangling link (would publish N=0)"
grep -qi 'found 0 persona blueprint dirs\|repo personas dir unresolvable' "$SB/e.log" \
    && pass "refusal names the 0-count / unresolvable cause" \
    || { fail "refusal message does not name the cause"; sed -n '1,20p' "$SB/e.log"; }

echo ""
echo "=== Results: $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ] || exit 1
exit 0

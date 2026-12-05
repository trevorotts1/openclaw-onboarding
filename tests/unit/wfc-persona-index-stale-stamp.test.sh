#!/usr/bin/env bash
# tests/unit/wfc-persona-index-stale-stamp.test.sh
# ─────────────────────────────────────────────────────────────────────────────
# D-10 (FABLE-PERSONA-DESIGN-ANSWERS-20261205) — "Check the persona index
# freshness stamp — investigate, then decide".
#
# THE SUSPECTED HOLE. `reconcile_persona_assets()` rewrites
# `<coaching_db_dir>/.persona-set-version` from the installed persona LIST
# (shared-utils/provision-persona-index.sh, the section that stamps md5 +
# persona_count + lastUpdated). `check_index_freshness()` then reads that same
# file as its proof that the INDEX matches the list
# (shared-utils/decision_engine/retrieval/freshness.py). Nothing in either
# module reads the index DB's own build provenance. So when the list moves to
# a NEW persona set and the index re-download FAILS, the stamp is already the
# new set's md5 while the index on disk is still the OLD one — and the
# freshness question is asked of a file that was written from the list, not
# from the index.
#
# WHAT THIS TEST DOES (exactly D-10's instruction):
#   1. throws away HOME into a temp dir,
#   2. builds an OLD index (old chunk count, old persona rows) carrying the OLD
#      set's .persona-set-version + .prebuilt-index-version,
#   3. ships a NEW persona list in the Skill-22 source,
#   4. runs reconcile_persona_assets() (the real provisioner) — it unions/copies
#      the NEW list and re-stamps .persona-set-version,
#   5. runs provision_persona_index() with the download BLOCKED (a curl shim
#      first on PATH that refuses to resolve, plus an asset_url on 127.0.0.1:9),
#   6. asks freshness.check_index_freshness(index_dir, live_categories) and
#      records the verdict.
#
# The verdict is the FINDING, not a pass/fail: if it says "fresh" with a failed
# download, the stamp is reporting on the list and not on the index (a fix item
# follows; this lane does not implement it). If it says "stale", the guard
# holds and this test closes the item.
#
# What IS asserted: every precondition that makes the verdict meaningful, so
# the test can never pass vacuously —
#   C  control: a stamp that agrees with the live set answers "fresh" (the
#      instrument discriminates at all);
#   P1 the reconcile actually rewrote the stamp to the NEW set's md5;
#   P2 the index DB was genuinely NOT rebuilt (old chunk count preserved);
#   P3 the provisioner genuinely REACHED the download and reported the failure
#      (a gate skip would mean the failure path was never exercised).
#
# Offline: no network. curl is shimmed to fail before it can open a socket.
# Stdlib only (bash + python3).
#
# Exit 0 = all preconditions held and the verdict was recorded.
# Exit 1 = a precondition failed (the verdict would be meaningless).
# ─────────────────────────────────────────────────────────────────────────────

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
HELPER="$REPO_ROOT/shared-utils/provision-persona-index.sh"
FRESHNESS="$REPO_ROOT/shared-utils/decision_engine/retrieval/freshness.py"

PASS=0; FAIL=0
pass() { echo "  PASS: $*"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $*"; FAIL=$((FAIL+1)); }

echo "=== wfc-persona-index-stale-stamp.test.sh (D-10) ==="

for f in "$HELPER" "$FRESHNESS"; do
    [ -f "$f" ] || { echo "  FATAL: missing $f"; exit 2; }
done

# ── throwaway home + throwaway TMPDIR: nothing this test does touches the box ─
WORK="$(mktemp -d "${TMPDIR:-/tmp}/wfc3504.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
export HOME="$WORK/home"; mkdir -p "$HOME"
export TMPDIR="$WORK/tmp"; mkdir -p "$TMPDIR"

# ── download block: a curl shim that cannot reach anything ───────────────────
# The provisioner shells out to `curl -sSL ... --fail`. Put a refusing shim
# first on PATH so the download can never even resolve a name. The manifest's
# asset_url is additionally a 127.0.0.1 discard port, so a leaked real curl
# also fails. Two independent layers; neither needs network.
SHIM="$WORK/shim"; mkdir -p "$SHIM"
cat > "$SHIM/curl" <<'SHIM_EOF'
#!/usr/bin/env bash
echo "curl: (6) Could not resolve host: download-blocked.invalid" >&2
exit 6
SHIM_EOF
chmod +x "$SHIM/curl"
export PATH="$SHIM:$PATH"

CDB="$WORK/cdb"; mkdir -p "$CDB"
SK22="$WORK/sk22"; mkdir -p "$SK22/personas"
WS="$WORK/ws"; mkdir -p "$WS"
MANIFEST="$WORK/INDEX-MANIFEST.json"

# ── fixtures ────────────────────────────────────────────────────────────────
# OLD set: 2 personas. NEW set: 3 personas. Different bytes, different md5.
python3 - "$SK22" "$CDB" "$MANIFEST" <<'PY'
import hashlib, json, os, sqlite3, sys

sk22, cdb, manifest = sys.argv[1], sys.argv[2], sys.argv[3]

def write_set(root, slugs):
    """persona-categories.json + one blueprint dir per slug."""
    personas = {s: {"author": "A", "book": "B", "domain": ["leadership"],
                    "perspective": [], "custom": []} for s in slugs}
    doc = {"schemaVersion": "1.4", "created": "2026-01-01",
           "domainTags": ["leadership"], "perspectiveTags": [],
           "personas": personas, "lastUpdated": "2026-01-01"}
    p = os.path.join(root, "persona-categories.json")
    with open(p, "w") as fh:
        json.dump(doc, fh, indent=2, sort_keys=True)
    for s in slugs:
        d = os.path.join(root, "personas", s)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "persona-blueprint.md"), "w") as fh:
            fh.write("# %s\n\nbody\n" % s)
    return p

# NEW list lives in the Skill-22 source the reconcile reads.
NEW_SLUGS = ["p-new-1", "p-new-2", "p-new-3"]
new_cats = write_set(sk22, NEW_SLUGS)
new_md5 = hashlib.md5(open(new_cats, "rb").read()).hexdigest()

# OLD list is what the box was serving BEFORE the update. Deliberately a
# SUBSET of the new list (no box-local personas) so reconcile's union merge is
# a byte-identical seed copy: the stamp md5 and the live-file md5 must be the
# SAME bytes, and the ONLY disagreement left for check_index_freshness to find
# would be the index itself. A local delta would make the live file differ from
# the stamp for an unrelated reason (the merge), which would mask the question
# D-10 actually asks.
OLD_SLUGS = NEW_SLUGS[:2]
old_cats = write_set(cdb, OLD_SLUGS)
old_md5 = hashlib.md5(open(old_cats, "rb").read()).hexdigest()

# OLD index: an index genuinely built for the OLD set (2 personas / 12 chunks),
# stamped by that build. This is the state the box is in before the update.
db = os.path.join(cdb, "gemini-index.sqlite")
c = sqlite3.connect(db)
c.execute("CREATE TABLE embeddings(id INTEGER, file_path TEXT, "
          "section_number INTEGER, mode TEXT, provider TEXT, persona_id TEXT)")
rows = []
for i in range(12):
    slug = OLD_SLUGS[i % len(OLD_SLUGS)]
    rows.append((i, "/cdb/personas/%s/f.md" % slug, 3, "both", "gemini", slug))
c.executemany("INSERT INTO embeddings VALUES(?,?,?,?,?,?)", rows)
c.commit(); c.close()

with open(os.path.join(cdb, ".persona-set-version"), "w") as fh:
    json.dump({"md5": old_md5, "persona_count": 2,
               "lastUpdated": "2026-01-01",
               "stampedAt": "2026-01-01T00:00:00Z"}, fh)
with open(os.path.join(cdb, ".prebuilt-index-version"), "w") as fh:
    fh.write("prebuilt-index-v0-old\n")

# Synthetic manifest: guarantees the gate takes the DOWNLOAD path (chunks and
# personas are far above the old index), with an asset_url that cannot resolve
# and a sha256 that will never be reached.
with open(manifest, "w") as fh:
    json.dump({
        "model": "gemini-embedding-2", "dims": 3072, "provider": "gemini",
        "persona_count": 9, "chunk_count": 400, "file_count": 9,
        "sha256": "0" * 64,
        "build_date": "2026-01-01", "release_tag": "prebuilt-index-v9-new",
        "asset_url": "http://127.0.0.1:9/download-blocked/gemini-index.sqlite.gz",
        "asset_rebuild_required": False,
        "schema": {"columns_required": ["section_number", "mode"]},
    }, fh)

print("old_md5=%s" % old_md5)
print("new_md5=%s" % new_md5)
PY
[ $? -eq 0 ] || { echo "  FATAL: fixture build failed"; exit 2; }

OLD_MD5="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["md5"])' "$CDB/.persona-set-version")"
NEW_MD5="$(python3 -c 'import hashlib,sys; print(hashlib.md5(open(sys.argv[1],"rb").read()).hexdigest())' "$SK22/persona-categories.json")"
OLD_CHUNKS="$(python3 -c 'import sqlite3,sys
c=sqlite3.connect(sys.argv[1]); print(c.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]); c.close()' "$CDB/gemini-index.sqlite")"
OLD_DB_BYTES="$(wc -c < "$CDB/gemini-index.sqlite" | tr -d ' ')"

_ask_freshness() {  # $1=label -> echoes "status|served_path|reason"
    FRESHNESS_PATH="$FRESHNESS" INDEX_DIR="$CDB" \
    LIVE_CATS="$CDB/persona-categories.json" python3 - <<'PY'
import importlib.util, os, sys
spec = importlib.util.spec_from_file_location("wfc3504_fresh", os.environ["FRESHNESS_PATH"])
mod = importlib.util.module_from_spec(spec)
sys.modules["wfc3504_fresh"] = mod
spec.loader.exec_module(mod)
v = mod.check_index_freshness(os.environ["INDEX_DIR"], os.environ["LIVE_CATS"])
print("%s|%s|%s" % (v.status, v.served_path, v.reason))
PY
}

echo ""
echo "--- C: control — stamp agrees with the live set BEFORE any update ---"
BEFORE="$(_ask_freshness)"
echo "    verdict: $BEFORE"
[ "${BEFORE%%|*}" = "fresh" ] \
    && pass "C: agreeing stamp answers 'fresh' (instrument discriminates)" \
    || fail "C: agreeing stamp did not answer 'fresh' (got '$BEFORE') — instrument broken"

# ── source the provisioner and drive it ─────────────────────────────────────
# shellcheck source=/dev/null
source "$HELPER"

echo ""
echo "--- reconcile: NEW persona list installed, stamp re-written from the LIST ---"
REC_OUT="$(reconcile_persona_assets "$SK22" "$CDB" "$WS" 2>&1)"
REC_RC=$?
echo "$REC_OUT" | sed 's/^/    /'
[ "$REC_RC" -eq 0 ] \
    && pass "reconcile returned 0" \
    || fail "reconcile returned $REC_RC"

STAMP_MD5="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("md5",""))' "$CDB/.persona-set-version" 2>/dev/null)"
echo "    stamp md5 now: ${STAMP_MD5:-<none>}"
echo "    new set  md5 : $NEW_MD5  (old was $OLD_MD5)"
if [ "$STAMP_MD5" = "$NEW_MD5" ] && [ "$NEW_MD5" != "$OLD_MD5" ]; then
    pass "P1: .persona-set-version re-stamped to the NEW list md5 by reconcile"
else
    fail "P1: stamp not re-stamped to the new list md5 (stamp='$STAMP_MD5') — reconcile did not run as expected"
fi

# P1b: the stamp and the LIVE file must be the same bytes, or a "stale" verdict
# below could be caused by the union merge rather than by the index.
LIVE_MD5="$(python3 -c 'import hashlib,sys; print(hashlib.md5(open(sys.argv[1],"rb").read()).hexdigest())' "$CDB/persona-categories.json" 2>/dev/null || echo missing)"
echo "    live file md5: $LIVE_MD5"
if [ "$LIVE_MD5" = "$STAMP_MD5" ]; then
    pass "P1b: stamp md5 == live persona set md5 (the stamp agrees with the LIST)"
else
    fail "P1b: stamp md5 ('$STAMP_MD5') != live set md5 ('$LIVE_MD5') — merge polluted the control"
fi

echo ""
echo "--- provision: index download BLOCKED ---"
PROV_OUT="$(provision_persona_index "$MANIFEST" "$CDB" 2>&1)"
PROV_RC=$?
echo "$PROV_OUT" | sed 's/^/    /'
echo "    (exit $PROV_RC)"

echo "$PROV_OUT" | grep -q "download failed" \
    && pass "P3: the download path was reached and reported the failure" \
    || fail "P3: provisioner never reported a download failure — the failure path was NOT exercised (out above)"

NEW_CHUNKS="$(python3 -c 'import sqlite3,sys
c=sqlite3.connect(sys.argv[1]); print(c.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]); c.close()' "$CDB/gemini-index.sqlite" 2>/dev/null || echo 0)"
NEW_DB_BYTES="$(wc -c < "$CDB/gemini-index.sqlite" | tr -d ' ')"
echo "    index chunks: $OLD_CHUNKS -> $NEW_CHUNKS   bytes: $OLD_DB_BYTES -> $NEW_DB_BYTES"
if [ "$NEW_CHUNKS" = "$OLD_CHUNKS" ] && [ "$NEW_DB_BYTES" = "$OLD_DB_BYTES" ]; then
    pass "P2: index DB NOT rebuilt — still the OLD index ($OLD_CHUNKS chunks)"
else
    fail "P2: index DB changed ($OLD_CHUNKS->$NEW_CHUNKS chunks, $OLD_DB_BYTES->$NEW_DB_BYTES bytes) — a download got through; the block is not real"
fi

# ── the finding ─────────────────────────────────────────────────────────────
echo ""
echo "--- THE FINDING: check_index_freshness() on an OLD index + NEW list ---"
AFTER="$(_ask_freshness)"
STATUS="${AFTER%%|*}"
REST="${AFTER#*|}"
SERVED="${REST%%|*}"
REASON="${REST#*|}"
echo "    status       : $STATUS"
echo "    served_path  : $SERVED"
echo "    reason       : $REASON"
echo ""
echo "VERDICT: $STATUS"
echo "VERBATIM: check_index_freshness(index_dir, live_persona_set) -> ($STATUS, '$REASON', '$SERVED')"
echo "          old_index_chunks=$OLD_CHUNKS  new_set_md5=$NEW_MD5  download=failed"
echo ""

# ── the pinned finding ──────────────────────────────────────────────────────
# D-10 ran this on 2026-12-05 and got "fresh". That is the defect: the stamp is
# written from the LIST, so it always agrees with the list, and the index the
# stamp is supposed to vouch for was never consulted. Pinning the observed
# verdict makes the finding executable instead of prose:
#   * if the verdict changes, this goes RED and whoever changed it must decide
#     whether the follow-up fix landed (then update EXPECTED and delete the
#     finding note) or something else moved (then investigate);
#   * if it stays "fresh", the failure mode cannot silently disappear from the
#     repo's memory.
# A "stale" verdict is also accepted — that means the guard already holds on
# this path, which is the close condition D-10 names.
EXPECTED_D10_VERDICT="fresh"
case "$STATUS" in
    "$EXPECTED_D10_VERDICT")
        pass "D-10: verdict reproduces the pinned finding ($STATUS)"
        ;;
    fresh|stale|unknown)
        fail "D-10: verdict changed from '$EXPECTED_D10_VERDICT' to '$STATUS' — re-read the finding above and update EXPECTED_D10_VERDICT deliberately"
        ;;
    *)
        fail "D-10: unexpected freshness status '$STATUS'"
        ;;
esac

if [ "$STATUS" = "fresh" ]; then
    echo "  FINDING (D-10): 'fresh' with a FAILED download and the OLD index still on disk."
    echo "    The freshness stamp is written from the persona LIST by"
    echo "    reconcile_persona_assets(), never from the INDEX, so it cannot detect"
    echo "    an index that failed to rebuild. Follow-up fix item required: stamp the"
    echo "    index with the persona set it was actually BUILT for, and compare that."
    echo "    NOT implemented here (D-10 instructs: investigate, then decide)."
else
    echo "  FINDING (D-10): '$STATUS' — the guard holds on this path; D-10 closes"
    echo "    with this test kept as the regression guard."
fi

echo ""
echo "=== Results: $PASS passed, $FAIL failed ==="
if [ "$FAIL" -gt 0 ]; then
    echo "FAIL: $FAIL precondition(s) failed — the verdict above is not trustworthy"
    exit 1
fi
echo "PASS: preconditions held, verdict recorded"
exit 0

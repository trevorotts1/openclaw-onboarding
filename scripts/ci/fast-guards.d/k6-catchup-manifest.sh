#!/usr/bin/env bash
# K6 guard: retired-folder catch-up must yield on already-converted boxes,
# and MANIFEST-SOURCE.txt must not flip when nothing changed.
#
# D1 (catch-up unreachable): update-skills.sh's already-converted skip gates
# (oc_convert_core_company + oc_dec8_core_company_step) returned without
# running the converter whenever marker+receipt said done, yielding only on
# a due retention sweep. Receipt-retired shaped folders still sitting in
# agents/ (the R1 catch-up case: _pending_retired_folders non-empty,
# consolidated_now False) were therefore never archived on live boxes --
# the converter's catch-up only ran inside a convert/add that the skip
# gate prevented. Fix: cheap probe reusing the converter's own
# _pending_retired_folders; pending yields the skip and runs ONLY
# --apply --phase catchup-retired.
#
# D2 (manifest flip): _u001_presentations_manifest_placement rewrote
# MANIFEST-SOURCE.txt every pass with installed_at=$(date), flipping hash +
# mtime on identical content. Fix: skip the write when source_path +
# content_sha256 match the existing file (installed_at preserved).
#
# Against temp fixtures only (never a live home): a real converted box is
# built with the shared test_wfc_core09_convert fixture + stub gateway,
# then a shaped receipt-retired folder is planted in agents/. The updater
# functions are extracted verbatim (k1-box-root pattern) and run against
# the fixture root. Unpinned live behaviour is unchanged: no shaped folder
# -> the skip fires exactly as before.
set -uo pipefail
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}" || exit 1

US="$PWD/update-skills.sh"
CONV="$PWD/23-ai-workforce-blueprint/scripts/core-company-convert.py"
test -f "$US" || { echo "k6-catchup-manifest: FAIL (update-skills.sh missing)"; exit 1; }
test -f "$CONV" || { echo "k6-catchup-manifest: FAIL (converter missing)"; exit 1; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/k6-catchup-manifest.XXXXXX")" || exit 1
trap 'rm -rf "$TMP"' EXIT

fail() { echo "k6-catchup-manifest: FAIL ($1)"; exit 1; }

# --- Build a real consolidated fixture box (shared CORE-09 fixture) -------
FIX="$TMP/fixture.py"
cat > "$FIX" <<'PYEOF'
import json, os, shutil, subprocess, sys
from pathlib import Path
repo, tmp = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(repo / "23-ai-workforce-blueprint" / "scripts"))
from test_wfc_core09_convert import build_tree  # noqa: E402
stub = tmp / "bin"; stub.mkdir(parents=True)
root = build_tree(tmp / "box" / ".openclaw", stub)
# build_tree writes the stub into stub_dir; jobs live beside it.
env = dict(os.environ)
env["HOME"] = str(tmp / "box")
env["PATH"] = str(stub) + os.pathsep + env.get("PATH", "")
env["STUB_BOX"] = str(root)
env["STUB_JOBS"] = str(stub / "jobs.json")
proc = subprocess.run([sys.executable, "-I", str(repo / "23-ai-workforce-blueprint/scripts/core-company-convert.py"),
                       "--root", str(root), "--apply", "--phase", "convert"],
                      capture_output=True, text=True, timeout=600, env=env)
print(proc.stdout[-2000:])
if proc.returncode != 0 or "STATUS=consolidated" not in proc.stdout:
    print("FIXTURE CONVERT FAILED rc=%s" % proc.returncode)
    raise SystemExit(1)
print("BOX=%s" % root)
print("STUB=%s" % stub)
PYEOF
FIX_OUT="$(python3 -I "$FIX" "$PWD" "$TMP" 2>&1)" || fail "fixture convert failed: $FIX_OUT"
BOX="$(printf '%s\n' "$FIX_OUT" | sed -n 's/^BOX=//p' | tail -1)"
STUBBIN="$(printf '%s\n' "$FIX_OUT" | sed -n 's/^STUB=//p' | tail -1)"
[ -n "$BOX" ] && [ -d "$BOX" ] || fail "fixture box missing: $FIX_OUT"
test -f "$BOX/workspace/.core-company-convert.receipt.json" || fail "fixture: no receipt"

# Marker state the updater's _oc_already_converted reads.
python3 - "$BOX" <<'PYEOF'
import json, shutil, sys
from pathlib import Path
root = Path(sys.argv[1])
state_p = root / "workspace" / ".workforce-build-state.json"
state = json.loads(state_p.read_text())
state["rosterModel"] = "core-v1"
state["coreCompanyPhase"] = "retired"
state_p.write_text(json.dumps(state, indent=2))
receipt_p = root / "workspace" / ".core-company-convert.receipt.json"
receipt = json.loads(receipt_p.read_text())
assert receipt.get("completed") is True, receipt.get("completed")
retired_ids = [r.get("id") for r in (receipt.get("retired") or []) if isinstance(r, dict) and r.get("id")]
assert retired_ids, "fixture receipt has no retired rows"
victim = retired_ids[0]
# Plant the shaped leftover the bug is about: agents/<retired-id>/agent/.
# The converted fixture archived that folder already; this leftover is one
# the old converter never archived, so its archive target starts absent.
shutil.rmtree(root / "agents-retired" / victim, ignore_errors=True)
folder = root / "agents" / victim
(folder / "agent").mkdir(parents=True, exist_ok=True)
(folder / "agent" / "keep.txt").write_text("leftover agent data\n", encoding="utf-8")
print(victim)
PYEOF
VICTIM="$(python3 -I -c "
import json,sys
r=json.load(open(sys.argv[1]))
print([x['id'] for x in r.get('retired') or [] if isinstance(x,dict) and x.get('id')][0])
" "$BOX/workspace/.core-company-convert.receipt.json" 2>/dev/null)" \
  || fail "could not read fixture victim id"
test -d "$BOX/agents/$VICTIM/agent" || fail "fixture: shaped leftover not planted ($VICTIM)"

# --- Extract updater functions verbatim ------------------------------------
LIB="$TMP/extracted.sh"
python3 - "$US" "$LIB" <<'PYEOF'
import re, sys
src = open(sys.argv[1]).read().splitlines()
out = []
for name in ["_oc_bound_pin", "_registry_parity_ocjson", "_oc_root_dir",
             "_oc_already_converted", "_oc_retired_sweep_due",
             "_oc_retired_catchup_due", "_oc_cc_field",
             "_oc_catchup_pending_with_retired_marker", "_oc_run_retired_catchup",
             "oc_convert_core_company", "_u001_presentations_manifest_placement"]:
    hits = [i for i, l in enumerate(src) if re.match(r'^\s*%s\(\) \{' % re.escape(name), l)]
    if not hits:
        sys.exit("extract: %s not found verbatim" % name)
    s = hits[0]
    indent = src[s][:len(src[s]) - len(src[s].lstrip())]
    e = next(j for j in range(s + 1, len(src)) if src[j] == indent + "}")
    out.extend(src[s:e + 1]); out.append("")
open(sys.argv[2], "w").write("\n".join(out) + "\n")
PYEOF
[ -s "$LIB" ] || fail "function extraction produced nothing"
grep -q "_oc_retired_catchup_due" "$LIB" || fail "probe helper not extracted (fix missing?)"
grep -q "catchup-retired" "$LIB" || fail "catchup branch not extracted (fix missing?)"

# Stubs for unrelated updater machinery the extracted convert touches.
cat >> "$LIB" <<'SH'
oc_run_warn() { printf 'OC_RUN_WARN %s %s %s\n' "${1:-}" "${2:-}" "${3:-}"; }
_oc_proof_snapshot_before_convert() { return 0; }
oc_resolve_workspace_announced() { return 0; }
SH

run_convert() {
  # $1 = box root. HOME shim = box parent so unpinned resolution lands on
  # the fixture; OPENCLAW_ROOT pins it explicitly (the roll contract).
  HOME="$TMP/box" OPENCLAW_ROOT="$1" OC_ROOT="$1" OC_CONFIG="$1" \
  PATH="$STUBBIN:$PATH" STUB_BOX="$1" STUB_JOBS="$STUBBIN/jobs.json" \
  SKILLS_DIR="$PWD" EXTRACTED_DIR= ONBOARDING_DIR= LOG_FILE="$TMP/updater.log" \
  bash -c '. "$1" || exit 99; oc_convert_core_company convert' _ "$LIB" 2>&1
}

# --- Run 1: pending shaped folder -> catch-up archives it -------------------
OUT="$(run_convert "$BOX")" || fail "convert step rc!=0 with pending folder: $OUT"
printf '%s\n' "$OUT" | grep -q "catchup-retired: consolidated" \
  || fail "pending folder did not run catch-up (skip gate still swallows it): $OUT"
test ! -e "$BOX/agents/$VICTIM" \
  || fail "shaped retired folder still in agents/ after catch-up: $OUT"
test -d "$BOX/agents-retired/$VICTIM" \
  || fail "folder not archived to agents-retired/: $OUT"
test -f "$BOX/agents-retired/$VICTIM/.moved-at" \
  || fail "archived folder carries no .moved-at stamp: $OUT"
test -f "$BOX/agents-retired/$VICTIM/agent/keep.txt" \
  || fail "archived folder lost its contents: $OUT"

# --- Run 2: nothing pending -> normal consolidated skip ---------------------
OUT="$(run_convert "$BOX")" || fail "second convert rc!=0: $OUT"
printf '%s\n' "$OUT" | grep -q "already consolidated" \
  || fail "second run did not take the normal skip: $OUT"
printf '%s\n' "$OUT" | grep -q "catchup-retired" \
  && fail "second run re-ran catch-up (not a clean skip): $OUT"

# --- Run 3: unpinned live behaviour unchanged (no shaped -> skip) -----------
# Fresh copy of the box with NO shaped leftover: skip must fire, no archive.
BOX2="$TMP/box2/.openclaw"
mkdir -p "$TMP/box2"
cp -R "$BOX" "$BOX2"
rm -rf "$BOX2/agents-retired"
OUT="$(run_convert "$BOX2")" || fail "no-shaped convert rc!=0: $OUT"
printf '%s\n' "$OUT" | grep -q "already consolidated" \
  || fail "no-shaped box did not skip as before: $OUT"
printf '%s\n' "$OUT" | grep -q "catchup-retired" \
  && fail "no-shaped box ran catch-up (behaviour changed): $OUT"

# --- D2: MANIFEST-SOURCE.txt flip -------------------------------------------
DEPT="$BOX/workspace/departments/Presentations"
mkdir -p "$DEPT/sops" "$DEPT/scripts"
printf '#!/usr/bin/env true\n' > "$DEPT/scripts/build_deck.py"
run_u001() {
  HOME="$TMP/box" OPENCLAW_ROOT="$1" OC_ROOT="$1" OC_CONFIG="$1" \
  SKILLS_DIR="$PWD" LOG_FILE="$TMP/updater.log" OC_WS_RESOLVED= \
  bash -c '. "$1" || exit 99; _u001_presentations_manifest_placement' _ "$LIB" 2>&1
}
OUT="$(run_u001 "$BOX")" || fail "U001 first pass rc!=0: $OUT"
SRC_TXT="$DEPT/sops/MANIFEST-SOURCE.txt"
test -f "$SRC_TXT" || fail "U001 wrote no MANIFEST-SOURCE.txt: $OUT"
H1="$(python3 -I -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$SRC_TXT")"
M1="$(stat -c %Y "$SRC_TXT" 2>/dev/null || stat -f %m "$SRC_TXT")"
sleep 2
OUT="$(run_u001 "$BOX")" || fail "U001 second pass rc!=0: $OUT"
H2="$(python3 -I -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$SRC_TXT")"
M2="$(stat -c %Y "$SRC_TXT" 2>/dev/null || stat -f %m "$SRC_TXT")"
[ "$H1" = "$H2" ] || fail "MANIFEST-SOURCE.txt hash flipped on identical content ($H1 -> $H2): $OUT"
[ "$M1" = "$M2" ] || fail "MANIFEST-SOURCE.txt mtime flipped on identical content ($M1 -> $M2): $OUT"
printf '%s\n' "$OUT" | grep -q "MANIFEST-SOURCE.txt unchanged" \
  || fail "second U001 pass did not log the identical-content skip: $OUT"

echo "k6-catchup-manifest: PASS"

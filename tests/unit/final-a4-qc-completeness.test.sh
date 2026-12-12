#!/usr/bin/env bash
# final-a4-qc-completeness.test.sh — FINAL-A4 (Mac qc-completeness exit 3).
#
# Defect: on the Mac canary6 snapshot, qc-completeness counted per-container
# identity-archive/ fragments (PRESERVED.*.md only) and duplicate specialty
# stubs under wrong containers (leadership-planning/Presentations/sops/,
# operations-delivery/Fleet-Operations-and-Rescue/roles/) as departments.
# 16 FAIL rows on the whitelisted snapshot tree (17 on the live box), exit 3.
#
# Fix (qc-completeness.sh only): exclude identity-archive fragments and
# duplicate stubs with no role folder and no substantive custom content.
# Genuine incomplete shipped specialty (role folders present, thin) still FAILs.
#
# Not used: fast-guards.json. No box writes; sandboxed HOME fixtures only.
set -uo pipefail
TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$TESTS_DIR/../.." && pwd)"
QC="$REPO_ROOT/23-ai-workforce-blueprint/scripts/qc-completeness.sh"
[ -f "$QC" ] || { echo "missing $QC" >&2; exit 1; }
bash -n "$QC" || exit 1
TMP="$(mktemp -d "${TMPDIR:-/tmp}/final-a4-qc.XXXXXX")"; trap 'rm -rf "$TMP"' EXIT
TMP="$(cd "$TMP" && pwd -P)"
PASS=0; FAIL=0
ok() { echo "  PASS: $*"; PASS=$((PASS+1)); }
bad() { echo "  FAIL: $*" >&2; FAIL=$((FAIL+1)); }

# Dept with real roles: role folders with how-to >=3072 + IDENTITY.
make_real() {
  local d="$1"; mkdir -p "$d/00-director" "$d/01-worker"
  python3 -c "open('$d/00-director/how-to.md','w').write('x'*4000)"
  python3 -c "open('$d/01-worker/how-to.md','w').write('x'*4000)"
  echo identity > "$d/00-director/IDENTITY.md"; echo identity > "$d/01-worker/IDENTITY.md"
  echo gp > "$d/governing-personas.md"
}
run_qc() {
  local home="$1" out="$2"
  HOME="$home" QC_SKIP_PRESENTATION_DEPS=1 bash "$QC" --quiet > "$out" 2>&1
  echo $?
}
latest_json() {
  python3 -c "
import glob,json,sys
fs=sorted(glob.glob(sys.argv[1]+'/.openclaw/logs/qc-completeness-*.json'))
print(json.dumps(json.load(open(fs[-1]))))" "$1"
}

# S1: identity-archive fragment + duplicate Presentations stub excluded.
echo "=== S1: fragments excluded, real specialty kept ==="
H="$TMP/s1"; mkdir -p "$H/.openclaw/workspace/departments/creative-media" "$H/.openclaw/workspace/departments/leadership-planning"
make_real "$H/.openclaw/workspace/departments/creative-media/Presentations"
mkdir -p "$H/.openclaw/workspace/departments/creative-media/identity-archive"
echo preserved > "$H/.openclaw/workspace/departments/creative-media/identity-archive/PRESERVED.x.md"
mkdir -p "$H/.openclaw/workspace/departments/leadership-planning/Presentations/sops"
echo stub > "$H/.openclaw/workspace/departments/leadership-planning/Presentations/sops/a.md"
mkdir -p "$H/.openclaw/workspace/departments/leadership-planning/identity-archive"
echo preserved > "$H/.openclaw/workspace/departments/leadership-planning/identity-archive/PRESERVED.x.md"
RC="$(run_qc "$H" "$TMP/s1.log")"; J="$(latest_json "$H")"
echo "$J" | python3 -c "
import json,sys; d=json.load(sys.stdin)
ids=[x['dept_id'] for x in d['departments']]
assert 'identity-archive' not in ids, ids
assert ids.count('Presentations')==1, ids
assert not any(x['status']=='FAIL' and x['dept_id'] in ('identity-archive','Presentations') for x in d['departments'])
" && ok "identity-archive excluded; duplicate Presentations stub excluded; real Presentations kept" \
  || bad "S1 rc=$RC json=$J"
grep -q "skipping non-specialty fragment (FINAL-A4)" "$TMP/s1.log" && ok "skip logged" || bad "skip not logged"

# S2: genuine incomplete shipped specialty still FAILs (not excluded).
echo "=== S2: genuine incomplete dept still FAIL ==="
H2="$TMP/s2"; mkdir -p "$H2/.openclaw/workspace/departments/graphics/00-chief"
echo thin > "$H2/.openclaw/workspace/departments/graphics/00-chief/how-to.md"
echo identity > "$H2/.openclaw/workspace/departments/graphics/00-chief/IDENTITY.md"
RC="$(run_qc "$H2" "$TMP/s2.log")"; J="$(latest_json "$H2")"
echo "$J" | python3 -c "
import json,sys; d=json.load(sys.stdin)
rows=[x for x in d['departments'] if x['dept_id']=='graphics']
assert rows and rows[0]['status'] in ('FAIL','PARTIAL'), rows
assert d['depts_failing']>=1 or d['status']=='FAIL', d['status']
" && ok "graphics thin role folder retained and failing (rc=$RC)" || bad "S2 json=$J"

# S3: unique empty specialty (no duplicate) still FAILs — exclusion never hides a sole dept.
echo "=== S3: unique empty specialty still FAIL ==="
H3="$TMP/s3"; mkdir -p "$H3/.openclaw/workspace/departments/lonely-dept/sops"
echo stub > "$H3/.openclaw/workspace/departments/lonely-dept/sops/a.md"
RC="$(run_qc "$H3" "$TMP/s3.log")"; J="$(latest_json "$H3")"
echo "$J" | python3 -c "
import json,sys; d=json.load(sys.stdin)
rows=[x for x in d['departments'] if x['dept_id']=='lonely-dept']
assert rows and rows[0]['status']=='FAIL', rows
" && ok "unique lonely-dept stub still FAIL" || bad "S3 json=$J"

echo "passed=$PASS failed=$FAIL"
[ "$FAIL" -eq 0 ] || exit 1
echo "ALL PASS"

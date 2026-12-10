#!/usr/bin/env bash
# test-consolidation-end-to-end.sh - WF-19, the one end-to-end proof and guard.
#
# Fable plan (Trevor SUP-1796425481) WF-19 and section 7.
#
# DEFAULT MODE (fixture only, never a client box):
#   1. build a standard workforce in the OLD layout from the start pin
#      1fdaa68d (the pre-consolidation builder/materializer);
#   2. finalise it (workforce_completion.finalize -> verified, buildCompletedAt);
#   3. run the update with the migration (migrate-departments-to-ten.py --apply);
#   4. assert plan section 7 on the result: ten real department folders, every
#      specialty inside its department, every old workspace path opens through
#      a relative link, the completion digest is invariant for versions 1/2/3,
#      zero content and zero SOP-section loss, the floor verdict is met, the
#      persona mirror passes with both selector copies byte-identical, and the
#      interview records the ten departments.
#
# --repo-guards MODE (the guard workflow's second step):
#   sop_zero_loss.py against the committed baseline in
#   department-groups/_baseline/ (a missing baseline is FAIL), the tree-scan
#   duplicate check (sop_duplicate_scan.py), sop_path_alias.py --check,
#   sop_catalogs.py --check, generate_how_to_use_docs.py --check, unindexed
#   Markdown = 0, plus the persona/interview checks.
#
# The frozen control files used to be external. F-11 commits them, gzipped,
# under 23-ai-workforce-blueprint/department-groups/_baseline/, so the guard is
# armed on GitHub with no repository variable. Set WFC_CONTROL_DIR to override
# the folder (a sandbox with the uncompressed originals); absence is no longer
# an excuse to skip.
#
# Exit 0 = every executed check passed; 1 = at least one failed; 2 = usage/tooling.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
PY="${WFC_PYTHON:-python3}"
PIN="${WFC_E2E_START_PIN:-1fdaa68d041a60f8f70a622094ab4a7921d4cfbf}"
S23="$ROOT/23-ai-workforce-blueprint/scripts"
CONTROL_DIR="${WFC_CONTROL_DIR:-}"
export PYTHONDONTWRITEBYTECODE=1

PASS=0
FAIL=0
SKIP=0
ok()    { printf '  PASS  %s\n' "$*"; PASS=$((PASS + 1)); }
bad()   { printf '  FAIL  %s\n' "$*"; FAIL=$((FAIL + 1)); }
skip()  { printf '  SKIP  %s\n' "$*"; SKIP=$((SKIP + 1)); }
head_() { printf '\n== %s ==\n' "$*"; }

run_check() { # <label> <command...>
  local label="$1"; shift
  local out="$TMP/check.out"
  if "$@" >"$out" 2>&1; then
    ok "$label"
    # F-13: report the counts the test itself printed, so the log carries the
    # numbers instead of an unexplained PASS.
    local counts
    counts="$(grep -Eo '[0-9]+ (passed|failed|skipped|cases|aliases|entries|files|sections|departments|specialties|links|guides|personas)' "$out" | sort -u | tr '\n' ' ')"
    [ -n "$counts" ] && printf '        counts: %s\n' "$counts"
    return 0
  fi
  bad "$label"
  sed 's/^/        /' "$out" | tail -12
  return 1
}

TMP="$(mktemp -d "${TMPDIR:-/tmp}/wfc-e2e.XXXXXX")" || exit 2
WT="$TMP/pin"
COMPANY="$TMP/company"
CLEANUP_WT=0
cleanup() {
  if [ "$CLEANUP_WT" = 1 ]; then
    git -C "$ROOT" worktree remove --force "$WT" >/dev/null 2>&1 || true
  fi
  rm -rf "$TMP"
}
trap cleanup EXIT INT TERM

MODE="${1:-fixture}"
case "$MODE" in
  fixture|--fixture) MODE=fixture ;;
  --repo-guards|repo-guards) MODE=repo ;;
  *) echo "usage: $0 [--fixture|--repo-guards]" >&2; exit 2 ;;
esac

# ─────────────────────────────────────────────────────────────────────────────
repo_guards() {
  head_ "Repository guards (plan section 7, repo-level lines)"
  run_check "sop_path_alias.py --check (every old repository path resolves)" \
    "$PY" -B "$S23/sop_path_alias.py" --check "$ROOT"
  run_check "sop_catalogs.py --check (ten catalogs match the derived rows)" \
    "$PY" -B "$S23/sop_catalogs.py" --check
  run_check "generate_how_to_use_docs.py --check (68 of 68 guides labelled)" \
    "$PY" -B "$S23/generate_how_to_use_docs.py" --check
  run_check "department_groups.py --check (ten-department map is current)" \
    "$PY" -B "$S23/department_groups.py" --check
  run_check "hash-content-manifest.py --check (role library stamps match)" \
    "$PY" -B "$S23/hash-content-manifest.py" --check

  # unindexed Markdown under the role library must be 0 (WF-16).
  local inv="$TMP/repo-inventory.jsonl"
  if "$PY" -B "$S23/sop_inventory.py" --after "$ROOT" --out "$inv" >"$TMP/inv.out" 2>&1 \
     && grep -q '^unindexed_markdown_files=0$' "$TMP/inv.out"; then
    ok "unindexed Markdown under the role library = 0"
  else
    bad "unindexed Markdown under the role library = 0"
    grep '^unindexed_markdown_files=' "$TMP/inv.out" 2>/dev/null | sed 's/^/        /' || tail -6 "$TMP/inv.out" | sed 's/^/        /'
  fi

  # Every real file under department-groups and the old SOP homes is hashed and
  # grouped; a byte-identical group that no allowlist rule covers fails. This is
  # a tree scan, not a re-hash of a known list, so a NEW copy fails it (F-11).
  run_check "sop_duplicate_scan.py RESULT PASS (no unallowed byte-identical SOP copy)" \
    "$PY" -B "$S23/sop_duplicate_scan.py" --repo-root "$ROOT"

  # sop_zero_loss.py reads the committed baseline by default; a missing baseline
  # is FAIL, never a silent skip (F-11). --local-no-baseline is for sandboxes.
  local zl_args=(--repo-root "$ROOT")
  if [ -n "$CONTROL_DIR" ]; then
    zl_args+=(
      --before "$CONTROL_DIR/SOP-INVENTORY-BEFORE.jsonl"
      --map "$CONTROL_DIR/SOP-MAP.csv"
      --changes "$CONTROL_DIR/SOP-CHANGES.csv"
    )
  fi
  run_check "sop_zero_loss.py RESULT PASS (Onboarding, committed baseline)" \
    "$PY" -B "$S23/sop_zero_loss.py" "${zl_args[@]}"

  personas_and_interview
}

# F-13: the persona and interview checks live here once; both modes call it.
personas_and_interview() {
  head_ "Personas and interview (plan section 7 lines 6 and 7)"
  run_check "persona mirror test (11 passed)" "$PY" -B "$S23/test-dept-domain-mirror.py"
  local copy_a="$S23/persona-selector-v2.py"
  local copy_b="$ROOT/23-ai-workforce-blueprint/templates/role-library/presentations/scripts/presentation_job/persona_service/resources/scripts/persona-selector-v2.py"
  if cmp -s "$copy_a" "$copy_b"; then
    ok "both persona-selector-v2.py copies are byte-identical"
  else
    bad "both persona-selector-v2.py copies are byte-identical"
  fi

  # F-13: state the shape of the workforce the checks just proved. Neither
  # number is typed: the department count must equal the committed fragments
  # (eleven since CORE-02 added `general`) and the specialty total must equal
  # the live floor, so the shape is proved against its own source.
  if "$PY" -B - "$ROOT/23-ai-workforce-blueprint/department-groups.json" \
      "$ROOT/23-ai-workforce-blueprint/department-groups.d" "$S23" <<'PY'
import glob, json, os, sys
groups = json.load(open(sys.argv[1]))["departments"]
fragments = sorted(glob.glob(os.path.join(sys.argv[2], "*.json")))
expected_departments = sum(1 for path in fragments
                           if json.load(open(path)).get("id"))
specialties = sum(len(card.get("specialties", [])) for card in groups.values())
sys.path.insert(0, sys.argv[3])
import importlib.util
spec = importlib.util.spec_from_file_location(
    "df", os.path.join(sys.argv[3], "department-floor.py"))
df = importlib.util.module_from_spec(spec)
spec.loader.exec_module(df)
nm = df.load_naming_map()
floor_ids = set(df.mandatory_ids(nm)) | set(df.universal_primary_vertical_departments(nm))
assert expected_departments, "no committed department fragments found"
assert len(groups) == expected_departments, (
    "expected %d departments (one per committed fragment), found %d"
    % (expected_departments, len(groups)))
assert specialties == len(floor_ids), (
    "expected %d specialties (the live floor), found %d"
    % (len(floor_ids), specialties))
print("%d specialties inside %d departments" % (specialties, len(groups)))
PY
  then
    ok "every floor specialty inside the departments the fragments define"
  else
    bad "every floor specialty inside the departments the fragments define"
  fi

  run_check "interview records the ten departments (test_answers_to_config.py)" \
    "$PY" -B "$S23/test_answers_to_config.py"

  if "$PY" -B - "$S23" "$ROOT/23-ai-workforce-blueprint/department-groups.json" <<'PY'
import importlib.util, json, os, sys
scripts, groups_path = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location("ps", scripts + "/persona-selector-v2.py")
sys.path.insert(0, scripts)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
# The selector canonicalises --department BEFORE the lookup (main() runs it
# through canonical_dept_slug), so an id that is not idempotent-canonical is
# looked up under its canonical slug: `general` -> `general-task`. Model that
# here, or this check would report a pool the selector never asks for.
sys.path.insert(0, os.path.join(os.path.dirname(scripts), "..", "shared-utils"))
from canonical_slug import canonical_dept_slug  # noqa: E402

def pool_for(identity):
    return module.DEPT_DOMAIN_TAGS.get(canonical_dept_slug(identity) or identity)

groups = json.load(open(groups_path))["departments"]
missing = []
for department, card in groups.items():
    if not pool_for(department):
        missing.append(department)
    for specialty in card.get("specialties", []):
        if not pool_for(specialty):
            missing.append(specialty)
assert not missing, "no non-generic persona pool for: %s" % missing
print("all %d departments and their specialties return a non-generic persona pool" % len(groups))
PY
  then
    ok "6. every department identifier and its specialties return a non-generic pool"
  else
    bad "6. every department identifier and its specialties return a non-generic pool"
  fi
}

# ─────────────────────────────────────────────────────────────────────────────
fixture() {
  head_ "Build a standard workforce in the OLD layout at pin ${PIN:0:8}"
  if ! git -C "$ROOT" rev-parse --verify "${PIN}^{commit}" >/dev/null 2>&1; then
    echo "error: start pin $PIN is not in this clone (fetch full history)" >&2
    exit 2
  fi
  git -C "$ROOT" worktree add --detach "$WT" "$PIN" >"$TMP/worktree.out" 2>&1 || {
    echo "error: could not create the start-pin worktree" >&2
    tail -6 "$TMP/worktree.out" >&2
    exit 2
  }
  CLEANUP_WT=1

  mkdir -p "$COMPANY/departments"
  local mat="$WT/23-ai-workforce-blueprint/scripts/materialize-missing-departments.py"
  if "$PY" -B "$mat" --departments-dir "$COMPANY/departments" --apply --json --skip-join-verify \
      >"$TMP/materialize.json" 2>"$TMP/materialize.err"; then
    ok "materialized the standard workforce from the start pin (old layout)"
  else
    bad "materialized the standard workforce from the start pin (old layout)"
    tail -20 "$TMP/materialize.err" | sed 's/^/        /'
  fi

  local depts="$COMPANY/departments"
  local state="$COMPANY/build-state.json"
  "$PY" -B - "$depts" "$state" <<'PY'
import json, pathlib, sys
root, state_path = pathlib.Path(sys.argv[1]), sys.argv[2]
specialties = sorted(p.name for p in root.iterdir() if p.is_dir() and not p.is_symlink())
assert specialties, "materializer produced no specialty folders"
state = {
    "version": 1,
    "companyId": "wf19-fixture",
    "companySlug": "wf19-fixture",
    "buildId": "11111111-1111-1111-1111-111111111111",
    "interviewComplete": True,
    "interviewQc": {"status": "pass"},
    "roleLibraryStatus": "done",
    "sopLibraryStatus": "done",
    "commsAutomationStatus": "not-applicable",
    "departments": [{"slug": s, "status": "done"} for s in specialties],
    "canonicalReconciliation": {"chosenDepartments": {"slugs": specialties}},
}
pathlib.Path(state_path).write_text(json.dumps(state, indent=2))
print("old-layout specialties: %d" % len(specialties))
PY

  # The old layout must be the old layout: no department container is a real
  # top-level folder yet.
  if "$PY" -B - "$depts" "$ROOT/23-ai-workforce-blueprint/department-groups.json" <<'PY'
import json, pathlib, sys
root, groups = pathlib.Path(sys.argv[1]), json.load(open(sys.argv[2]))["departments"]
ids = set(groups)
real = {p.name for p in root.iterdir() if p.is_dir() and not p.is_symlink()}
assert not (real & ids), "pin build already used the ten-department layout: %s" % sorted(real & ids)
assert len(real) >= 10, "too few old-layout specialties: %d" % len(real)
PY
  then
    ok "the pin build is genuinely the OLD layout (no department containers)"
  else
    bad "the pin build is genuinely the OLD layout (no department containers)"
  fi

  head_ "Finalise the client (verified, completion digest recorded)"
  if "$PY" -B - "$state" "$depts" "$S23" <<'PY'
import json, sys
state, root, scripts = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, scripts)
import workforce_completion as wc
ok = wc.finalize(state, check_results={"registration": 0, "postBuild": 0, "qc": 0, "libraries": 0}, artifact_root=root)
s = wc.read(state)
verification = s.get("completionVerification") or {}
assert ok and verification.get("status") == "verified", verification
assert s.get("buildCompletedAt"), "finalize did not record buildCompletedAt"
digests = {str(v): wc.artifact_digest(root, v) for v in (1, 2, 3)}
assert all(digests.values()), "a completion digest version is empty"
json.dump(digests, open(root + "/../digests-before.json", "w"), indent=2)
print("completion verified; digests %s" % digests)
PY
  then
    ok "client finalised before the update (completion verified)"
  else
    bad "client finalised before the update (completion verified)"
  fi

  # Content + SOP-section manifest before the move.
  if "$PY" -B - "$depts" "$COMPANY/manifest-before.json" <<'PY'
import hashlib, json, pathlib, re, sys
root, out = pathlib.Path(sys.argv[1]), sys.argv[2]
files, sections = {}, []
heading = re.compile(r"^### SOP.*$", re.M)
for path in sorted(root.rglob("*")):
    if not path.is_file() or path.is_symlink():
        continue
    rel = str(path.relative_to(root))
    data = path.read_bytes()
    files[rel] = hashlib.sha256(data).hexdigest()
    if path.suffix == ".md":
        text = data.decode("utf-8", "replace")
        marks = list(heading.finditer(text))
        for i, match in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
            body = text[match.end():end]
            sections.append([match.group(0).strip(), hashlib.sha256(body.encode()).hexdigest()])
json.dump({"files": files, "sections": sections}, open(out, "w"))
print("manifest: %d files, %d SOP sections" % (len(files), len(sections)))
PY
  then
    ok "recorded the pre-update content and SOP-section manifest"
  else
    bad "recorded the pre-update content and SOP-section manifest"
  fi

  head_ "Run the update with the migration"
  local migrate="$S23/migrate-departments-to-ten.py"
  if "$PY" -B "$migrate" --departments "$depts" --apply \
      --reindex-cmd "$PY -c pass" --embedding-health-cmd "$PY -c pass" \
      --receipt "$COMPANY/migration-receipt.json" >"$TMP/migrate.out" 2>&1; then
    ok "migrate-departments-to-ten.py --apply"
  else
    bad "migrate-departments-to-ten.py --apply"
    tail -12 "$TMP/migrate.out" | sed 's/^/        /'
  fi

  head_ "Plan section 7 - one line at a time"
  if "$PY" -B - "$depts" "$COMPANY/manifest-before.json" "$ROOT/23-ai-workforce-blueprint/department-groups.json" "$S23" <<'PY'
import json, pathlib, sys
root, manifest_path, groups_path = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3]
sys.path.insert(0, sys.argv[4])
import department_groups  # noqa: E402
cards = json.load(open(groups_path))["departments"]
ids = set(cards)
# The real folders are the PHYSICAL homes the committed map declares, not the
# owning departments: `general` owns General Task while its folder stays under
# `operations-delivery` (CORE-02, department_groups.PHYSICAL_HOME), so it has
# no folder of its own. Derived from the map so the number can never rot.
expected = {department_groups.department_of(specialty)
            for card in cards.values() for specialty in card.get("specialties", [])}
# WS4 Part B item 1 (Dec 8 orders): General is a real department folder and
# General Task lives inside it, so a migrated tree carries `general` beside the
# ten physical homes. Keep the set strict otherwise: anything else is still a
# failure.
if any(card.get("id") == "general" for card in cards.values()):
    expected.add("general")
real = {p.name for p in root.iterdir() if p.is_dir() and not p.is_symlink()}
assert real == expected, (
    "expected one real folder per physical department home (%s), got: %s"
    % (sorted(expected), sorted(real)))
before = json.load(open(manifest_path))
specialties = sorted({rel.split("/", 1)[0] for rel in before["files"]})
for specialty in specialties:
    old = root / specialty
    assert old.is_symlink(), "old workspace path is not a link: %s" % specialty
    target = old.resolve()
    assert target.is_dir(), "link target missing: %s" % specialty
    dept = target.parent.name
    assert dept in ids and target.name == specialty, "unexpected target for %s: %s" % (specialty, target)
    for rel in [r for r in before["files"] if r.startswith(specialty + "/")]:
        assert (old / rel.split("/", 1)[1]).is_file(), "old path does not open: %s" % rel
print("real department folders: %s" % ", ".join(sorted(expected)))
print("specialties inside, every old workspace path opens: %d" % len(specialties))
PY
  then
    ok "1-2. ten real department folders; specialties inside; every old workspace path opens"
  else
    bad "1-2. ten real department folders; specialties inside; every old workspace path opens"
  fi

  if "$PY" -B - "$state" "$COMPANY/digests-before.json" "$S23" <<'PY'
import json, sys
state, before_path, scripts = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, scripts)
import workforce_completion as wc
s = wc.read(state)
root = (s.get("buildArtifactVerification") or {}).get("root")
before = json.load(open(before_path))
after = {str(v): wc.artifact_digest(root, v) for v in (1, 2, 3)}
assert before == after, "digest changed: before=%s after=%s" % (before, after)
missing = wc.evaluate(s)
assert missing == [], "finished client is no longer verified: %s" % missing
assert (s.get("completionVerification") or {}).get("status") == "verified"
assert s.get("buildCompletedAt")
print("digests invariant (v1/v2/v3): %s" % before)
print("completion still verified; unmet requirements: 0")
PY
  then
    ok "4. a client finished before the update is still finished (digest equal)"
  else
    bad "4. a client finished before the update is still finished (digest equal)"
  fi

  if "$PY" -B - "$depts" "$COMPANY/manifest-before.json" <<'PY'
import collections, hashlib, json, pathlib, re, sys
root, before = pathlib.Path(sys.argv[1]), json.load(open(sys.argv[2]))
files = {}
sections = collections.Counter()
heading = re.compile(r"^### SOP.*$", re.M)
for path in sorted(root.rglob("*")):
    if not path.is_file() or path.is_symlink():
        continue
    data = path.read_bytes()
    files[hashlib.sha256(data).hexdigest()] = str(path.relative_to(root))
    if path.suffix == ".md":
        text = data.decode("utf-8", "replace")
        marks = list(heading.finditer(text))
        for i, match in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
            sections[(match.group(0).strip(), hashlib.sha256(text[match.end():end].encode()).hexdigest())] += 1
missing_files = [rel for rel, sha in before["files"].items() if sha not in files]
missing_sections = [pair for pair in before["sections"] if sections[tuple(pair)] <= 0]
assert not missing_files, "content lost: %s" % missing_files[:5]
assert not missing_sections, "SOP sections lost: %s" % missing_sections[:5]
print("content bytes preserved: %d files; SOP sections preserved: %d" % (len(before["files"]), len(before["sections"])))
PY
  then
    ok "3. zero content loss and zero SOP-section loss through the migration"
  else
    bad "3. zero content loss and zero SOP-section loss through the migration"
  fi

  if "$PY" -B "$S23/department-floor.py" --departments-dir "$depts" --json \
      >"$TMP/floor.json" 2>"$TMP/floor.err" \
     && "$PY" -B -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d.get("floor_met") is True, d.get("missing_mandatory") or d.get("reason"); print("floor met: %s departments, 0 missing specialties" % d.get("expected_floor_count"))' "$TMP/floor.json"; then
    ok "1. floor verdict met at ten (every required specialty present)"
  else
    bad "1. floor verdict met at ten (every required specialty present)"
    tail -6 "$TMP/floor.err" | sed 's/^/        /'
  fi

  # Second run changes nothing (idempotent).
  if "$PY" -B "$migrate" --departments "$depts" >"$TMP/migrate2.out" 2>&1 \
     && grep -q "nothing to move: already in the ten-department layout" "$TMP/migrate2.out"; then
    ok "migration is idempotent (a second run changes nothing)"
  else
    bad "migration is idempotent (a second run changes nothing)"
    tail -6 "$TMP/migrate2.out" | sed 's/^/        /'
  fi

  personas_and_interview
}

case "$MODE" in
  repo) repo_guards ;;
  fixture) fixture; repo_guards ;;
esac

head_ "RESULT"
printf 'passed=%d failed=%d skipped=%d\n' "$PASS" "$FAIL" "$SKIP"
if [ "$FAIL" -ne 0 ]; then
  echo "RESULT FAIL"
  exit 1
fi
echo "RESULT PASS"

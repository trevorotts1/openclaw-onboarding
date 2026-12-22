#!/usr/bin/env bash
# Fable Dec 21 unit E1: one alias map for every script (department-aliases.json).
#
# Picked up by wfc-consolidation-guard (globs tests/unit/wfc-*.test.sh on every
# pull request), so this file needs no workflow edit.
#
# The proofs:
#   * every key in department-aliases.json resolves to a name
#     department_for_specialty knows (aliases, targets);
#   * no key maps to two groups;
#   * the old constants equal the views built from the file (build-workforce
#     CANONICAL_ID_ALIASES / CANONICAL_VARIANT_SLUGS / SEMANTIC_OVERLAP_KEYWORDS /
#     SEMANTIC_OVERLAP_KEYWORDS_VERTICAL / LEGACY_DEPT_ALIASES, department-floor
#     CANONICAL_VARIANT_SLUGS, create_role_workspaces _LIBRARY_DEPT_ALIASES,
#     sop_boundary_gate _CANONICAL_ALIASES, converter _GOVERNING_ALIASES);
#   * the generator output equals the committed file (fails when stale);
#   * core_roster.resolve_ours returns the PLAN E2 rows (every row fails on the
#     base commit because the function does not exist);
#   * _head_for in core_roster, core-company-convert and core_ceo_repair agree
#     (one resolver).
#
# Read-only: all work is in-process; HOME is the caller's.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
exec python3 -I - "$ROOT" <<'PY'
import importlib.util, json, subprocess, sys
from pathlib import Path

ROOT = Path(sys.argv[1])
SCRIPTS = ROOT / "23-ai-workforce-blueprint" / "scripts"
FILE = ROOT / "23-ai-workforce-blueprint" / "department-aliases.json"
sys.path.insert(0, str(SCRIPTS))
FAILS = []

def check(label, cond, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label + ("" if cond else (" - " + str(detail))))
    if not cond:
        FAILS.append(label)

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def load_gen():
    spec = importlib.util.spec_from_file_location("gen_department_aliases", str(ROOT / "scripts" / "gen-department-aliases.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

doc = json.loads(FILE.read_text(encoding="utf-8"))
aliases = doc.get("aliases") or {}
tables = doc.get("_tables") or {}
roster = load("wfc_e_roster", SCRIPTS / "core_roster.py")
table = roster.department_table()

# 1. every key resolves to a name department_for_specialty knows; one group each.
bad_target, two_groups = [], []
groups_of = {}
for key, value in aliases.items():
    detail = roster.department_for_specialty(value, table)
    if detail is None:
        for did, dept in (table.get("departments") or {}).items():
            if did == value:
                detail = (did, dept)
                break
    if detail is None:
        bad_target.append((key, value))
    else:
        groups_of[key] = detail[0]
        # a key that is itself a known shipped name must agree with its home
        native = roster.department_for_specialty(key, table)
        if native is not None and native[0] != detail[0]:
            two_groups.append((key, native[0], detail[0]))
check("every alias key resolves to a name department_for_specialty knows",
      not bad_target, bad_target[:10])
check("no alias key maps to two groups", not two_groups, two_groups[:10])

# 2. the shape from PLAN E1
for field in ("version", "strip_prefixes", "strip_suffixes", "strip_trailing_number",
              "junk_names", "junk_id_patterns", "aliases"):
    check("shape carries %s" % field, field in doc)
check("junk names exact", doc.get("junk_names") == [
    "departments", "company", "total-departments", "total-roles",
    "memory", "identity-archive", "no-custom-teams", "runs"], doc.get("junk_names"))
check("strip prefixes exact", doc.get("strip_prefixes") == [
    "dept-", "cc-", "healer-", "brainstorming-buddy-"])
check("junk patterns exact", doc.get("junk_id_patterns") == [
    "-bak(-|$)", "-backup(-|$)", "-copy(-|$)", "-old$", "-v[0-9]+$", "[0-9]{8}"])

# 3. the old constants equal the views built from the file.
bw = load("wfc_e_bw", SCRIPTS / "build-workforce.py")
df = load("wfc_e_df", SCRIPTS / "department-floor.py")
crw = load("wfc_e_crw", SCRIPTS / "create_role_workspaces.py")
sbg = load("wfc_e_sbg", SCRIPTS / "sop_boundary_gate.py")
conv = load("wfc_e_conv", SCRIPTS / "core-company-convert.py")
repair = load("wfc_e_rep", SCRIPTS / "core_ceo_repair.py")
views = [
    ("build-workforce:CANONICAL_ID_ALIASES", bw.CANONICAL_ID_ALIASES),
    ("build-workforce:CANONICAL_VARIANT_SLUGS", bw.CANONICAL_VARIANT_SLUGS),
    ("build-workforce:SEMANTIC_OVERLAP_KEYWORDS", bw.SEMANTIC_OVERLAP_KEYWORDS),
    ("build-workforce:SEMANTIC_OVERLAP_KEYWORDS_VERTICAL", bw.SEMANTIC_OVERLAP_KEYWORDS_VERTICAL),
    ("build-workforce:LEGACY_DEPT_ALIASES", bw.LEGACY_DEPT_ALIASES),
    ("department-floor:CANONICAL_VARIANT_SLUGS", df.CANONICAL_VARIANT_SLUGS),
    ("create_role_workspaces:_LIBRARY_DEPT_ALIASES", crw._LIBRARY_DEPT_ALIASES),
    ("sop_boundary_gate:_CANONICAL_ALIASES", sbg._CANONICAL_ALIASES),
    ("core-company-convert:_GOVERNING_ALIASES", conv._GOVERNING_ALIASES),
    ("core-company-convert:_GOVERNING_SPEC_ALIASES", conv._GOVERNING_SPEC_ALIASES),
]
for table_id, value in views:
    check("%s equals its view of the file" % table_id, value == tables.get(table_id),
          "%r != %r" % (value, tables.get(table_id)))

# 4. generator output equals the committed file (stale check).
gen = load_gen()
check("generator output equals the committed file",
      gen.build() == FILE.read_bytes(), "run scripts/gen-department-aliases.py")
proc = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "scripts" / "gen-department-aliases.py"), "--check"],
                      capture_output=True, text=True, timeout=60)
check("generator --check exits 0", proc.returncode == 0, proc.stdout + proc.stderr)

# 5. resolve_ours table rows (PLAN E2): every row fails on base (no function).
ROWS = [
    ("marketing", "old", "marketing-growth"),
    ("cc-sales", "old", "sales-partnerships"),
    ("healer-graphics", "old", "creative-media"),
    ("brainstorming-buddy-video", "old", "creative-media"),
    ("dept-legal-dept", "old", "finance-legal"),
    ("dept-finance-ops", "old", "finance-legal"),
    ("dept-webdev", "old", "technology-automation"),
    ("dept-client-success", "old", "customer-success"),
    ("general-purpose-2", "old", "general"),
    ("dept-departments", "junk", "general"),
    ("dept-audio-bak-20261101", "junk", "general"),
    ("andrea", None, None),
    ("dept-alumni-community", None, None),
]
fn = getattr(roster, "resolve_ours", None)
check("core_roster.resolve_ours exists", callable(fn))
if callable(fn):
    for agent_id, kind, group in ROWS:
        got = fn(agent_id)
        ok = isinstance(got, dict) and got.get("kind") == kind and got.get("group") == group
        check("resolve_ours(%r) -> %s/%s" % (agent_id, kind, group), ok, got)
    # standard set ids
    for std in ("main", "dept-rescue-rangers", "remote-rescue", "dept-presentations",
                "dept-podcast", "dept-master-orchestrator"):
        got = fn(std)
        check("resolve_ours(%r) is standard" % std, got.get("kind") == "standard", got)
    # the three _head_for modules agree (one resolver)
    for agent_id, head in (("dept-finance-ops", "dept-finance-legal"),
                           ("dept-client-success", "dept-customer-success"),
                           ("healer-graphics", "dept-creative-media"),
                           ("dept-webdev", "dept-technology-automation"),
                           ("dept-departments", "dept-general-task")):
        a = roster._head_for(table, {}, agent_id)
        b = conv._head_for(agent_id, table)
        c = repair._head_for(agent_id, table)
        check("_head_for agrees for %s -> %s" % (agent_id, head),
              a == head and b == head and c == head, (a, b, c))

if FAILS:
    print("\nFAIL %d of the alias-map checks: %s" % (len(FAILS), FAILS))
    raise SystemExit(1)
print("\nAll department-alias checks passed")
PY

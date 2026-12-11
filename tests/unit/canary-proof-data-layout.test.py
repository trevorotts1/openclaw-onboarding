#!/usr/bin/env python3
"""canary-proof-data-layout: the consolidation proof finds its tools on /data boxes.

C4 (canary problem 23). On a Docker /data box the blueprint lives at
<box-root>/skills/23-ai-workforce-blueprint/ (or onboarding/...), never at
<box-root>/23-ai-workforce-blueprint/. The proof resolved only the last one,
so every tool read UNREAD even though the files were on the box.

Each case builds a fake box root holding ONLY one layout, puts a stub of each
tool the proof calls into that layout, runs snapshot+verify, and proves:

  * zero UNREAD reasons point at a missing tool (department-groups.json,
    migrate-departments-to-ten.py, persona-selector-v2.py,
    core-company-convert.py, personas folder, embedding_health.py,
    owner_approval_selftest.py);
  * the blueprint line names the layout that was used.

The stubs answer only the flags the proof calls, exactly like
tests/unit/consolidation-proof.test.py's stubs.

Run: python3 -I tests/unit/canary-proof-data-layout.test.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "consolidation-proof.py"
RECEIPT = REPO / "scripts" / "fleet-consolidation-receipt.sh"

TEN = ["creative-media", "customer-success", "finance-legal",
       "leadership-planning", "marketing-growth", "operations-delivery",
       "personal-assistance", "quality-reliability", "sales-partnerships",
       "technology-automation"]
ELEVEN = TEN + ["general"]

# Words that mark an UNREAD caused by a tool the proof failed to FIND.
MISSING_TOOL_WORDS = (
    "department-groups.json unread",
    "migrate-departments-to-ten.py not on this box",
    "persona-selector-v2.py not on this box",
    "core-company-convert.py not on this box",
    "personas folder not on this box",
    "embedding_health.py not on this box",
    "owner_approval_selftest.py not on this box",
    "core_roster.py not on this box",
)

MIGRATE_STUB = '''#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
if "--resolve" in args:
    print(json.dumps({"trees": [{"path": FIXTURE_TREE, "source": "test"}], "searched": []}))
    sys.exit(0)
if "--list-departments" in args:
    print(json.dumps(sorted(FIXTURE_DEPARTMENTS)))
    sys.exit(0)
if "--json" in args:
    print(json.dumps({"mode": "check", "moves": [], "repairs": [],
                      "preservedInPlace": [], "refusedDepartments": []}))
else:
    print("nothing to move: already in the ten-department layout")
sys.exit(0)
'''

SELECTOR_STUB = '''#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
if "--pool-for" not in args:
    sys.stderr.write("stub supports only --pool-for\\n")
    sys.exit(2)
target = args[args.index("--pool-for") + 1]
pools = json.load(open(FIXTURE_POOLS))
print(json.dumps({"pool": pools.get(target, [])}))
'''

CONVERT_STUB = '''#!/usr/bin/env python3
import json, sys
# --status --json: a consolidated box, matching the proof's expectations.
print("core-convert: STATUS=consolidated live=1 expected=1 added=0 retired=0 kept=1 reason=ok")
print(json.dumps({"status": "consolidated", "marker": "core-v1",
                  "phase": "retired", "live": ["main"], "expected": ["main"]}))
'''

ROSTER_STUB = '''#!/usr/bin/env python3
import sys
print("main")
'''

EMBEDDING_STUB = '''#!/usr/bin/env python3
import json, sys
print(json.dumps({"overall": "pass", "cc_db_path": FIXTURE_DB,
                  "indexes": {}}))
'''

SELFTEST_STUB = '''#!/usr/bin/env python3
import json, sys
kinds = [{"kind": "k%d" % i, "accepted": True} for i in range(9)]
print(json.dumps({"kinds": kinds}))
'''


def build_box(tmp: Path, layout: str):
    """A fake /data box root whose ONLY blueprint layout is `layout`.

    layout: "skills" | "onboarding" | "root" -- the folder under the box
    root that holds 23-ai-workforce-blueprint/.
    """
    box = tmp / "data" / ".openclaw"
    box.mkdir(parents=True)
    (box / "workspace").mkdir()
    work = tmp
    # departments tree (the migrate stub resolves to this path)
    tree = work / "departments"
    tree.mkdir()
    for name in ELEVEN + ["daily-briefings"]:
        (tree / name).mkdir()
        (tree / name / "how-to.md").write_text("### SOP\n", encoding="utf-8")
    (tree / "old-link").symlink_to(tree / ELEVEN[0])

    # department table: one unique specialty per shipped department
    table = {"aliases": {}, "departments": {}}
    specialties = {}
    for name in ELEVEN:
        spec = "%s-specialty" % name
        table["departments"][name] = {
            "id": name, "label": name.title(),
            "agent": "dept-general-task" if name == "general" else "dept-%s" % name,
            "specialties": [spec],
        }
        specialties[name] = spec

    # blueprint in the chosen layout only
    if layout == "skills":
        bp = box / "skills" / "23-ai-workforce-blueprint"
    elif layout == "onboarding":
        bp = box / "onboarding" / "23-ai-workforce-blueprint"
    else:
        bp = box / "23-ai-workforce-blueprint"
    (bp / "scripts").mkdir(parents=True)
    (bp / "department-groups.json").write_text(json.dumps(table), encoding="utf-8")

    pools = {}
    for name in ELEVEN:
        pools[specialties[name]] = ["persona-a"]
        pools[name] = ["persona-a"]
    pools_path = tmp / "pools.json"
    pools_path.write_text(json.dumps(pools), encoding="utf-8")

    (bp / "scripts" / "migrate-departments-to-ten.py").write_text(
        MIGRATE_STUB.replace("FIXTURE_TREE", repr(str(tree)))
        .replace("FIXTURE_DEPARTMENTS", repr(sorted(ELEVEN + ["daily-briefings"]))),
        encoding="utf-8")
    (bp / "scripts" / "persona-selector-v2.py").write_text(
        SELECTOR_STUB.replace("FIXTURE_POOLS", repr(str(pools_path))), encoding="utf-8")
    (bp / "scripts" / "core-company-convert.py").write_text(CONVERT_STUB, encoding="utf-8")
    (bp / "scripts" / "core_roster.py").write_text(ROSTER_STUB, encoding="utf-8")

    # siblings under the same skills root the blueprint was found in
    skills_root = bp.parent
    personas = skills_root / "22-book-to-persona-coaching-leadership-system"
    (personas / "personas" / "persona-0").mkdir(parents=True)
    (personas / "persona-categories.json").write_text(
        json.dumps({"personas": {"persona-0": {}}}), encoding="utf-8")
    (skills_root / "shared-utils" / "prebuilt-index").mkdir(parents=True)
    (skills_root / "shared-utils" / "prebuilt-index" / "INDEX-MANIFEST.json").write_text(
        json.dumps({"persona_count": 1}), encoding="utf-8")
    # embedding_health.py needs the live db path the proof will compare
    # against; the proof only checks it when a CC exists. No CC here, so the
    # E1 branch must still FIND the tool (its absence is the C4 symptom).
    (skills_root / "shared-utils" / "embedding_health.py").write_text(
        EMBEDDING_STUB.replace("FIXTURE_DB", repr("")), encoding="utf-8")
    (skills_root / "shared-utils" / "owner_approval_selftest.py").write_text(
        SELFTEST_STUB, encoding="utf-8")

    # box config + build state: main agent only, own files present
    home_ws = work / "ws-main"
    home_ws.mkdir()
    for name in ("IDENTITY.md", "SOUL.md", "MEMORY.md"):
        (home_ws / name).write_text("# %s\n" % name, encoding="utf-8")
    (home_ws / "AGENTS.md").write_text(
        "# Shared\n\n## PLAIN_STOP_MESSAGE_V1 — the rule\nSay it plainly.\n",
        encoding="utf-8")
    (box / "workspace" / ".workforce-build-state.json").write_text(json.dumps(
        {"interviewComplete": True,
         "customDepartments": [{"slug": "daily-briefings"}],
         "departments": [{"slug": "daily-briefings", "status": "done"}]}),
        encoding="utf-8")
    (box / "openclaw.json").write_text(json.dumps({
        "agents": {"entries": {"main": {"name": "CEO",
                                        "workspace": str(home_ws)}}},
        "bindings": []}), encoding="utf-8")
    # the proof copy lives at <box>/scripts/ like the installed /data layout,
    # so skill_dir() is the box root and only the layout differs
    (box / "scripts").mkdir()
    shutil.copy2(str(TOOL), str(box / "scripts" / "consolidation-proof.py"))
    return box


def run_proof(box: Path, *args):
    env = dict(os.environ)
    env.pop("CC_DIR", None)
    env["OC_CONFIG"] = str(box)
    env["WORKFORCE_BUILD_STATE_FILE"] = str(box / "workspace" / ".workforce-build-state.json")
    tool = box / "scripts" / "consolidation-proof.py"
    proc = subprocess.run([sys.executable, "-I", str(tool)] + list(args),
                          capture_output=True, text=True, cwd=str(box), env=env,
                          timeout=300)
    return proc.returncode, proc.stdout, proc.stderr


class DataLayoutTest(unittest.TestCase):
    def check_layout(self, layout):
        with tempfile.TemporaryDirectory() as td:
            box = build_box(Path(td), layout)
            snap = Path(td) / "snap.json"
            rc, out, err = run_proof(box, "snapshot", "--out", str(snap))
            self.assertEqual(rc, 0, out + err)
            data = json.loads(snap.read_text(encoding="utf-8"))
            self.assertEqual(data["blueprint"]["layout"],
                             {"skills": "skills/23-ai-workforce-blueprint",
                              "onboarding": "onboarding/23-ai-workforce-blueprint",
                              "root": "23-ai-workforce-blueprint"}[layout])
            unread = [p for p in data.get("problems") or []
                      if any(w in p for w in MISSING_TOOL_WORDS)]
            self.assertEqual(unread, [], "snapshot problems: %s" % unread)
            rc, out, err = run_proof(box, "verify", "--before", str(snap))
            missing = [w for w in MISSING_TOOL_WORDS if w in out]
            self.assertEqual(missing, [], out)
            self.assertIn("blueprint:", err)
            return out

    def test_skills_layout(self):
        self.check_layout("skills")

    def test_onboarding_layout(self):
        self.check_layout("onboarding")

    def test_root_layout_still_works(self):
        self.check_layout("root")

    def test_no_blueprint_is_unread_not_pass(self):
        with tempfile.TemporaryDirectory() as td:
            box = build_box(Path(td), "skills")
            shutil.rmtree(str(box / "skills" / "23-ai-workforce-blueprint"))
            snap = Path(td) / "snap.json"
            rc, out, err = run_proof(box, "snapshot", "--out", str(snap))
            self.assertEqual(rc, 0, out + err)
            rc, out, err = run_proof(box, "verify", "--before", str(snap))
            self.assertIn("UNREAD", out)
            self.assertNotIn("CONSOLIDATED agents=", out)


class ReceiptLayoutTest(unittest.TestCase):
    def run_receipt(self, tmp: Path, layout: str):
        box = build_box(tmp, layout)
        # department_layout.py stub beside the tools, in a scripts dir the
        # receipt resolves through its blueprint walk
        bp = {"skills": box / "skills" / "23-ai-workforce-blueprint",
              "onboarding": box / "onboarding" / "23-ai-workforce-blueprint",
              "root": box / "23-ai-workforce-blueprint"}[layout]
        (bp / "scripts" / "department_layout.py").write_text(
            "def department_ids():\n    return set()\n"
            "def is_department_container(p):\n    return False\n"
            "def iter_specialties(root):\n    return []\n", encoding="utf-8")
        env = dict(os.environ)
        env["OC_CONFIG"] = str(box)
        env["HOME"] = str(tmp / "no-home")
        proc = subprocess.run(
            ["bash", str(RECEIPT), "--workspace", str(box)],
            capture_output=True, text=True, cwd=str(tmp), env=env, timeout=120)
        return proc.returncode, proc.stdout, proc.stderr, bp

    def test_receipt_finds_groups_in_skills_layout(self):
        with tempfile.TemporaryDirectory() as td:
            rc, out, err, bp = self.run_receipt(Path(td), "skills")
            self.assertEqual(rc, 0, out + err)
            self.assertIn("department_groups: %s" % (bp / "department-groups.json"), out)
            self.assertNotIn("department_groups: ABSENT", out)

    def test_receipt_finds_groups_in_onboarding_layout(self):
        with tempfile.TemporaryDirectory() as td:
            rc, out, err, bp = self.run_receipt(Path(td), "onboarding")
            self.assertEqual(rc, 0, out + err)
            self.assertIn("department_groups: %s" % (bp / "department-groups.json"), out)
            self.assertNotIn("department_groups: ABSENT", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)

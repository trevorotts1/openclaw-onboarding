#!/usr/bin/env python3
"""Z09 — a SOP counted is not a SOP correct (B1-B4).

Each QC question gets a fixture that can only pass the way it is supposed to:
Z09.1 every distinct rejection point, Z09.2 one valid move through database,
search, open and edit, Z09.3 an unexpected marker cannot swallow client text
and a link cycle is reported, never counted visible.

Run: python3 -I tests/unit/z09-sop-identity.test.py
"""
import json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "ready-check.py"
TEN = ["creative-media", "customer-success", "finance-legal", "leadership-planning",
       "marketing-growth", "operations-delivery", "personal-assistance",
       "quality-reliability", "sales-partnerships", "technology-automation"]
HEADS = ["dept-%s" % d for d in TEN] + ["dept-general-task"]
SOP_COLS = ("id TEXT PRIMARY KEY, name TEXT, slug TEXT, description TEXT, steps TEXT, "
            "success_criteria TEXT, task_keywords TEXT, persona_hints TEXT, deleted_at TEXT, "
            "department TEXT, home_department TEXT, specialty TEXT, department_original TEXT, "
            "file_path TEXT, attachment_refs TEXT")


def build(root: Path):
    (root / "workspace" / "departments").mkdir(parents=True)
    agents = {"main": {"name": "CEO"}}
    for h in HEADS: agents[h] = {"name": h}
    for aid in agents:
        ws = root / "agents" / aid / "workspace"; ws.mkdir(parents=True)
        for n, body in (("IDENTITY.md", "id\n"), ("SOUL.md", "soul\n"), ("MEMORY.md", "mem\n")):
            (ws / n).write_text(body)
        agents[aid]["workspace"] = str(ws)
    (root / "openclaw.json").write_text(json.dumps({"agents": {"entries": agents, "list": [{"id": k} for k in agents]}}))
    (root / "workspace" / ".workforce-build-state.json").write_text(json.dumps({"interviewComplete": True, "departments": []}))
    (root / "workspace" / ".core-company-convert.receipt.json").write_text(json.dumps({"kept": []}))
    dept = root / "workspace" / "departments"
    for d in TEN + ["general"]:
        f = dept / d; f.mkdir(); (f / "how-to.md").write_text("sop %s\n" % d)
        mem = f / "memory"; mem.mkdir(); (mem / "MEMORY.md").write_text("real memory %s\n" % d)
    bp = root / "23-ai-workforce-blueprint"; bp.mkdir()
    shutil.copy2(REPO / "23-ai-workforce-blueprint" / "department-groups.json", bp / "department-groups.json")
    return root, dept


def seed_db(root: Path, rows, columns=SOP_COLS):
    cc = root.parent / "ccz09"; cc.mkdir(exist_ok=True); db = cc / "mission-control.db"
    if db.exists(): db.unlink()
    conn = sqlite3.connect(str(db))
    conn.execute("create table sops (%s)" % columns)
    keys = ["id", "name", "slug", "steps", "home_department", "specialty", "department_original",
            "file_path", "attachment_refs"]
    for r in rows:
        vals = {k: r.get(k) for k in keys}
        vals["name"] = vals.get("name") or "n"; vals["slug"] = vals.get("slug") or vals.get("id")
        vals["steps"] = "[]"
        conn.execute("insert into sops (%s) values (%s)" % (",".join(vals), ",".join("?" for _ in vals)),
                     list(vals.values()))
    conn.execute("create table sop_embeddings (sop_id TEXT, embedding_model TEXT)")
    conn.executemany("insert into sop_embeddings values (?, 'm')",
                     [(r["id"],) for r in rows if r.get("indexed")])
    conn.commit(); conn.close()
    (root / "skills").mkdir(exist_ok=True)
    (root / "skills" / ".command-center-state").write_text("dir=%s\n" % cc)
    return db


def proc_file(dept: Path, rel: str, body: str):
    p = dept / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(body); return p


class Z09(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="z09-"))
        self.root, self.dept = build(self.tmp / "box")
        self.env = dict(os.environ); self.env["PATH"] = "/usr/bin:/bin"
        self.env.pop("READY_CHECK_ROOT", None)
    def tearDown(self): shutil.rmtree(self.tmp, ignore_errors=True)
    def run_tool(self, *a):
        r = subprocess.run([sys.executable, "-I", str(TOOL), *a], capture_output=True,
                           text=True, env=self.env, timeout=90)
        return r.returncode, r.stdout + r.stderr
    def seed(self, rows, columns=SOP_COLS):
        self.db = seed_db(self.root, rows, columns)
        return self.snap()
    def snap(self, name="before.json", extra=()):
        p = self.tmp / name
        rc, out = self.run_tool("snapshot", "--out", str(p), "--root", str(self.root), *extra)
        self.assertEqual(rc, 0, out); return p
    def verify(self, before, *extra):
        return self.run_tool("verify", "--before", str(before), "--root", str(self.root), "--updater-rc", "0", *extra)

    # ---------------------------------------------------------------- Z09.1 ---
    def test_same_id_blank_body_rejected(self):
        f = proc_file(self.dept, "marketing-growth/growth.md", "### SOP Growth\nweekly\n")
        before = self.seed([{"id": "s1", "home_department": "marketing-growth", "specialty": "growth",
                             "department_original": "growth", "file_path": str(f)}])
        f.write_text("")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out)
        self.assertIn("SOP body changed without a matching transformation record", out)

    def test_transformation_record_authorizes_the_body_change(self):
        f = proc_file(self.dept, "marketing-growth/growth.md", "### SOP Growth\nweekly\n")
        before = self.seed([{"id": "s1", "home_department": "marketing-growth", "specialty": "growth",
                             "department_original": "growth", "file_path": str(f)}])
        old = json.loads(before.read_text())["sop_company_map"]["rows"]["s1"]
        f.write_text("### SOP Growth\ndaily, approved\n")
        self.assertEqual(self.verify(before)[0], 1)
        (self.root / "state").mkdir(exist_ok=True)
        new = subprocess.run([sys.executable, "-I", "-c",
                              "import importlib.util as u;"
                              "s=u.spec_from_file_location('rc',%r);m=u.module_from_spec(s);s.loader.exec_module(m);"
                              "import json;r=m.sop_company_map(%r,[%r])['rows']['s1'];"
                              "print(json.dumps({'body':r['body'],'file':r['file_sha256']}))"
                              % (str(TOOL), str(self.db), str(self.dept))],
                             capture_output=True, text=True, env=self.env).stdout.strip()
        got = json.loads(new)
        (self.root / "state" / "sop-transformations.json").write_text(json.dumps(
            {"transformations": [{"sop_id": "s1", "old_sha256": old["body"], "new_sha256": got["body"],
                                  "old_file_sha256": old["file_sha256"], "new_file_sha256": got["file"],
                                  "authority": "client-approved edit 2026-12-13"}]}))
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("without a matching transformation record", out)

    def test_swapped_homes_rejected(self):
        a = proc_file(self.dept, "marketing-growth/a.md", "### SOP A\n")
        b = proc_file(self.dept, "finance-legal/b.md", "### SOP B\n")
        before = self.seed([
            {"id": "s1", "home_department": "marketing-growth", "specialty": "marketing", "department_original": "marketing", "file_path": str(a)},
            {"id": "s2", "home_department": "finance-legal", "specialty": "finance", "department_original": "finance", "file_path": str(b)}])
        conn = sqlite3.connect(str(self.db))
        conn.execute("update sops set home_department='finance-legal' where id='s1'")
        conn.execute("update sops set home_department='marketing-growth' where id='s2'"); conn.commit(); conn.close()
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("SOP home changed without a transformation record", out)

    def test_removed_db_is_unprovable_not_clean(self):
        f = proc_file(self.dept, "marketing-growth/a.md", "### SOP A\n")
        before = self.seed([{"id": "s1", "home_department": "marketing-growth", "specialty": "marketing",
                             "department_original": "marketing", "file_path": str(f)}])
        self.db.unlink()
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("SOP identity unprovable", out)

    def test_duplicate_in_another_team_rejected_as_path_loss(self):
        # Z09.2 sibling: identical bytes elsewhere never stand in for the path.
        f = proc_file(self.dept, "marketing-growth/plan.md", "### SOP Plan\nunique body\n")
        before = self.seed([{"id": "s1", "home_department": "marketing-growth", "specialty": "marketing",
                             "department_original": "marketing", "file_path": str(f)}])
        shutil.copy2(f, self.dept / "creative-media" / "plan.md"); f.unlink()
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out)
        self.assertIn("identical bytes sit in another team", out)

    def test_unauthorized_reader_rejected(self):
        f = proc_file(self.dept, "marketing-growth/a.md", "### SOP A\n")
        before = self.seed([{"id": "s1", "home_department": None, "specialty": None,
                             "department_original": None, "file_path": str(f)}])
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("without exactly one authorized reader", out)

    def test_deleted_learned_tail_rejected(self):
        # Z09.3 sibling: the client's own MEMORY.md tail outside the machine block.
        agents = self.root / "workspace" / "departments" / "marketing-growth" / "memory" / "MEMORY.md"
        agents.write_text("<!-- CORE-05:BEGIN MEMORY -->\n# index\n<!-- CORE-05:END MEMORY -->\n"
                          "CLIENT LEARNED: always CC Trevor\n")
        before = self.seed([])
        agents.write_text("<!-- CORE-05:BEGIN MEMORY -->\n# index\n<!-- CORE-05:END MEMORY -->\n")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("client content tail(s) gone outside machine blocks", out)

    # ---------------------------------------------------------------- Z09.2 ---
    def test_valid_path_only_move_preserves_digest_and_passes(self):
        f = proc_file(self.dept, "marketing-growth/old/plan.md", "### SOP Plan\nbody\n")
        before = self.snap_with([{"id": "s1", "home_department": "marketing-growth", "specialty": "marketing",
                                  "department_original": "marketing", "file_path": str(f), "indexed": True}])
        new = self.dept / "marketing-growth" / "new" / "plan.md"; new.parent.mkdir(parents=True)
        shutil.move(str(f), str(new))
        (self.dept / ".sop-files-move.receipt.json").write_text(json.dumps({"moved": [
            {"path_before": str(f), "path_after": str(new),
             "sha256": __import__("hashlib").sha256(new.read_bytes()).hexdigest()}]}))
        conn = sqlite3.connect(str(self.db)); conn.execute("update sops set file_path=? where id='s1'", (str(new),))
        conn.commit(); conn.close()
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out)
        self.assertIn("SAFE-VISIBLE", out)
        self.assertIn("SOP-PROOF: PENDING future retrieval and edit proof", out)

    def test_rollout_requires_retrieval_and_edit_proof(self):
        f = proc_file(self.dept, "marketing-growth/a.md", "### SOP A\n")
        before = self.snap_with([{"id": "s1", "home_department": "marketing-growth", "specialty": "marketing",
                                  "department_original": "marketing", "file_path": str(f)}])
        rc, out = self.verify(before, "--rollout")
        self.assertEqual(rc, 1, out); self.assertIn("rollout requires retrieval and edit proof", out)
        (self.root / "state").mkdir(exist_ok=True)
        (self.root / "state" / "sop-retrieval-edit-proof.json").write_text(json.dumps(
            {"retrieval": {"found": True}, "edit": {"authorized_reader": "dept-marketing-growth",
                                                    "before_sha256": "a", "after_sha256": "b"},
             "search": {"hit": True}}))
        rc, out = self.verify(before, "--rollout")
        self.assertEqual(rc, 0, out)
        self.assertIn("retrieval and edit proven by the new head", out)

    def snap_with(self, rows):
        self.db = seed_db(self.root, rows)
        return self.snap()

    # ---------------------------------------------------------------- Z09.3 ---
    def test_unexpected_marker_cannot_swallow_client_text(self):
        mem = self.root / "workspace" / "departments" / "marketing-growth" / "memory" / "MEMORY.md"
        mem.write_text("<!-- CORE-05:BEGIN MEMORY -->\n# index\n<!-- CORE-05:END MEMORY -->\nHEAD\n"
                       "<!-- HAND-ROLLED:BEGIN -->\nSECRET CLIENT TAIL\n")  # unterminated
        before = self.snap_with([])
        rec = json.loads(before.read_text())["client_files"]
        got = [v for k, v in rec.items() if k.endswith("marketing-growth/memory/MEMORY.md")][0]
        self.assertEqual(got["state"], "unknown-boundary", got)
        self.assertIn("SECRET CLIENT TAIL", mem.read_text())
        # Control: deleting that tail is a loss, not a silent pass.
        mem.write_text("<!-- CORE-05:BEGIN MEMORY -->\n# index\n<!-- CORE-05:END MEMORY -->\nHEAD\n")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("client content tail(s) gone outside machine blocks", out)

    def test_link_cycle_reported_never_visible(self):
        # Two tracked client files pointing at each other, by absolute path, so
        # each edge resolves to the other node (B2: cycles are reported).
        a = self.root / "workspace" / "departments" / "marketing-growth" / "memory" / "MEMORY.md"
        b = self.root / "agents" / "main" / "workspace" / "MEMORY.md"
        a.write_text(mem_body("[other](../../../../agents/main/workspace/MEMORY.md)"))
        b.write_text(mem_body("[back](../../../workspace/departments/marketing-growth/memory/MEMORY.md)"))
        before = self.snap_with([])
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out)
        self.assertIn("SOP-LINK: cycle", out)

    def test_inaccessible_link_target_reported(self):
        a = self.root / "workspace" / "departments" / "marketing-growth" / "memory" / "MEMORY.md"
        a.write_text(mem_body("[gone](./never-there.md)"))
        before = self.snap_with([])
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out)
        self.assertIn("SOP-LINK: missing", out)


def mem_body(link):
    return ("<!-- CORE-05:BEGIN MEMORY -->\n# index\n<!-- CORE-05:END MEMORY -->\n"
            "client notes %s\n" % link)


if __name__ == "__main__":
    unittest.main(verbosity=2)

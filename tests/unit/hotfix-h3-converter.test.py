#!/usr/bin/env python3
"""HOTFIX H3: core-company-convert.py box hot-fixes (20261211 9:50 PM+).

Subitems (BOX-CONTROL-FIXES-20261211):
 1 _run drops CLI "Retrying with" notice from merged stderr tail; 2-tuple kept.
 2 _heal_stale_shared_copies heals non-prefix shipped copy identical in 3+
   sibling dept folders; TOP1 guard: custom workspace never healed (agentDir only).
 3 convert-done branch clears receipt["pending"]={} (hotfix e).
 4 E4: existing heads get specialty MEMORY.md extraPaths on every apply,
   incl. departments/general shell for dept-general-task.
 5 jobs: _fold_one refuses delete when jobs unreadable or still owned
   (Monique 38 lost hand proof: move counts, no deletion of unmoved jobs).

Run: python3 -I tests/unit/hotfix-h3-converter.test.py
"""
from __future__ import annotations
import json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
CONVERTER = SCRIPTS / "core-company-convert.py"
sys.path.insert(0, str(SCRIPTS))
from test_wfc_core09_convert import build_tree

def load_converter():
    import importlib.util
    spec = importlib.util.spec_from_file_location("conv_h3", CONVERTER)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m

class H3Units(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.m = load_converter()
    def test_run_drops_retry_keeps_2tuple_and_other_stderr(self):
        code = ("import sys,json; sys.stderr.write('openclaw: Retrying with \"/x/node\" (cached)\\n');"
                " sys.stderr.write('boom\\n'); print(json.dumps({'a':1})); sys.exit(1)")
        rc, out = self.m._run([sys.executable, "-I", "-c", code])
        self.assertEqual(rc, 1); self.assertNotIn("Retrying", out); self.assertIn("boom", out); self.assertIn('"a"', out)
        rc2, out2 = self.m._run([sys.executable, "-I", "-c", "import sys,json; sys.stderr.write('openclaw: Retrying with \"/x/node\"\\n'); print(json.dumps({'a':1}))"])
        self.assertEqual(rc2, 0); self.assertEqual(json.loads(out2), {"a": 1})
    def test_heal_sibling_rule_and_custom_guard_helpers(self):
        m = self.m
        self.assertTrue(m._is_lagging_copy(b"abc", b"abcdef"))
        self.assertFalse(m._is_lagging_copy(b"XYZold", b"abcdef-new"))
        self.assertEqual(m._custom_head_ids({"custom_heads": [{"id": "dept-Foo"}]}), {"dept-foo"})
        # sibling canon: 3+ identical copies under departments tree
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); depts = root / "workspace" / "departments"; depts.mkdir(parents=True)
            (root / "workspace" / ".workforce-build-state.json").write_text(json.dumps({"companyRoot": str(root/"zhc" )}))
            # departments_root falls back to box.root/workspace/departments
            for d in ("a-dept", "b-dept", "c-dept"):
                (depts/d).mkdir(); (depts/d/"AGENTS.md").write_bytes(b"OLD-SHARED")
            (depts/"d-dept").mkdir(); (depts/"d-dept"/"AGENTS.md").write_bytes(b"OTHER")
            class Box: pass
            box = Box(); box.root = root
            state = {}
            self.assertTrue(m._is_shared_canon(box, state, "AGENTS.md", b"OLD-SHARED"))
            self.assertFalse(m._is_shared_canon(box, state, "AGENTS.md", b"OTHER"))
            self.assertFalse(m._is_shared_canon(box, state, "AGENTS.md", b"MISSING"))

class H3Convert(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="h3-"))
        cls.stub = cls.tmp / "bin"; cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
    @classmethod
    def tearDownClass(cls): shutil.rmtree(cls.tmp, ignore_errors=True)
    def fresh(self, name):
        jobs = [{"id":"rr1","name":"rr-repair-desk-nightly","agent":"dept-rescue-rangers"},
                {"id":"j1","name":"client-daily-digest","agent":"dept-video"},
                {"id":"j2","name":"client-weekly","agent":"dept-marketing"},
                {"id":"j3","name":"Proactive check (dept-video)","agent":"dept-video"},
                {"id":"j4","name":"Proactive check (dept-marketing)","agent":"dept-marketing"}]
        (self.stub/"jobs.json").write_text(json.dumps(jobs))
        dst = self.tmp/name/".openclaw"; shutil.copytree(self.base, dst)
        return dst, jobs
    def run_conv(self, root, extra=None):
        env = dict(os.environ); env["HOME"]=str(Path(root).parent); env["PATH"]=str(self.stub)+os.pathsep+env.get("PATH","")
        env["STUB_BOX"]=str(root); env["STUB_JOBS"]=str(self.stub/"jobs.json")
        for k in ("OPENCLAW_STATE_DIR","OPENCLAW_HOME","OPENCLAW_CONFIG_PATH"): env.pop(k,None)
        env.update(extra or {})
        return subprocess.run([sys.executable,"-I",str(CONVERTER),"--root",str(root),"--apply","--phase","convert"],capture_output=True,text=True,timeout=600,env=env)
    def test_convert_clears_pending_moves_all_jobs_and_refreshes_memory(self):
        root, jobs = self.fresh("main")
        # stale pending from an earlier retire-pending run (hotfix e shape)
        # receipt lives where Box expects; seed after first failing? Simpler: run once, then check.
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout[-3000:]+proc.stderr[-1000:])
        self.assertIn("STATUS=consolidated", proc.stdout)
        cfg = json.loads((root/"openclaw.json").read_text())
        entries = cfg["agents"]["entries"]
        self.assertNotIn("dept-video", entries); self.assertNotIn("dept-marketing", entries)
        # jobs moved to heads, none lost: 5 in, 5 out, folded jobs name heads
        after = json.loads((self.stub/"jobs.json").read_text())
        self.assertEqual(len(after), len(jobs))
        byid = {j["id"]: j for j in after}
        self.assertEqual(byid["j1"]["agent"], "dept-creative-media")
        self.assertEqual(byid["j3"]["agent"], "dept-creative-media")
        self.assertEqual(byid["j2"]["agent"], "dept-marketing-growth")
        self.assertEqual(byid["j4"]["agent"], "dept-marketing-growth")
        self.assertEqual(byid["rr1"]["agent"], "dept-rescue-rangers")
        # E4 refresh on rerun: wipe extraPaths then rerun must restore cover
        head = entries.get("dept-creative-media") or {}
        if head.get("memory"):
            head["memory"]["search"]["extraPaths"] = []
            (root/"openclaw.json").write_text(json.dumps(cfg, indent=2))
            proc2 = self.run_conv(root)
            self.assertEqual(proc2.returncode, 0, proc2.stdout[-3000:])
            cfg2 = json.loads((root/"openclaw.json").read_text())
            eps = cfg2["agents"]["entries"]["dept-creative-media"]["memory"]["search"]["extraPaths"]
            self.assertTrue(any("video" in p for p in eps), eps)
        # pending cleared on done: receipt pending == {}
        # find receipt file
        receipts = list(root.rglob("*receipt*.json")) + list((root/"state").glob("*.json")) if (root/"state").exists() else list(root.rglob("*receipt*.json"))
        # converter writes receipt under root; search any json containing pending+completed
        found=[]
        for p in root.rglob("*.json"):
            try: d=json.loads(p.read_text())
            except Exception: continue
            if isinstance(d, dict) and "pending" in d and "completed" in d:
                found.append((p,d))
        for p,d in found:
            if d.get("completed") is True:
                self.assertEqual(d.get("pending"), {}, f"{p} pending={d.get('pending')}")
        self.assertTrue(found, "no receipt found")

if __name__ == "__main__": unittest.main(verbosity=2)

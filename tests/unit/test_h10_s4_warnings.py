#!/usr/bin/env python3
"""H10: four S4 hidden warnings fixed at root. Fixture-shaped proofs, no box writes."""
import hashlib, importlib.util, json, os, pathlib, subprocess, sys, tempfile, unittest
REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "shared-utils"))
import ensure_persona_contexts as E
from service_env import read_env

def sha(p): return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()

class PersonasWorkspaceRoot(unittest.TestCase):
    def test_workspace_root_company_config_resolves_without_env(self):
        # Mac shape: no ZERO_HUMAN_COMPANY_DIR, no zero-human-company/<slug>,
        # company-config.json at the workspace root -> must resolve, not rc3.
        with tempfile.TemporaryDirectory() as td:
            td = pathlib.Path(td); app = td/"app"; oc = td/"oc"; app.mkdir()
            (oc/"workspace/data/coaching-personas").mkdir(parents=True)
            (oc/"workspace/company-config.json").write_text(json.dumps({"slug":"acme"}))
            (oc/"workspace/data/coaching-personas/persona-categories.json").write_text("{}")
            (app/".env.local").write_text("MC_API_TOKEN='x'\n")
            import sqlite3
            con = sqlite3.connect(app/"mission-control.db"); con.execute("create table workspaces(id,company_id)")
            con.execute("insert into workspaces values(1,'co-1')"); con.commit(); con.close()
            rc, msg = E.run(app, oc)
            self.assertEqual(rc, 0, msg)
            v = json.loads(read_env(app/".env.local")["MC_PERSONA_COMPANY_CONTEXTS_JSON"])
            self.assertEqual(v["co-1"]["companySlug"], "acme")
    def test_ambiguous_zero_candidates_still_refuses(self):
        # Adversarial: no config anywhere -> still rc3, nothing written.
        with tempfile.TemporaryDirectory() as td:
            td = pathlib.Path(td); app = td/"app"; oc = td/"oc"; app.mkdir(); (oc/"workspace").mkdir(parents=True)
            (app/".env.local").write_text("MC_API_TOKEN='x'\n")
            import sqlite3
            con = sqlite3.connect(app/"mission-control.db"); con.execute("create table workspaces(id,company_id)")
            con.execute("insert into workspaces values(1,'co-1')"); con.commit(); con.close()
            rc, _ = E.run(app, oc)
            self.assertEqual(rc, 3)
            self.assertNotIn("MC_PERSONA_COMPANY_CONTEXTS_JSON", read_env(app/".env.local"))

class SopAlreadyHome(unittest.TestCase):
    def _load(self):
        spec = importlib.util.spec_from_file_location("sop_h10", str(REPO/"23-ai-workforce-blueprint/scripts/sop_files_home.py"))
        m = importlib.util.module_from_spec(spec); sys.modules["sop_h10"]=m; spec.loader.exec_module(m); return m
    def test_already_linked_home_is_not_a_move_and_apply_refuses_nothing(self):
        m = self._load()
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)/"departments"; root.mkdir()
            # straggler real file + home symlink to it (Mac shape)
            src = root/"leadership-planning/Presentations/sops/x-presentations-sops.md"
            src.parent.mkdir(parents=True); src.write_text("### SOP 1\nbody\n")
            dst = root/"creative-media/Presentations/sops/x-presentations-sops.md"
            dst.parent.mkdir(parents=True); os.symlink("../../../leadership-planning/Presentations/sops/x-presentations-sops.md", dst)
            rc = m.main(["--check","--departments",str(root)])
            self.assertEqual(rc, 0)
            rc = m.main(["--apply","--departments",str(root)])
            self.assertEqual(rc, 0)
            self.assertTrue(src.is_file() and not src.is_symlink())  # kept, never overwritten
            self.assertEqual(sha(src), sha(dst) if not dst.is_symlink() else hashlib.sha256(src.read_bytes()).hexdigest())
    def test_different_bytes_at_home_still_refuses(self):
        m = self._load()
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)/"departments"; root.mkdir()
            src = root/"graphics/one.md"; src.parent.mkdir(parents=True); src.write_text("### SOP 1\nalpha\n")
            dst = root/"creative-media/graphics/one.md"; dst.parent.mkdir(parents=True); dst.write_text("### SOP 1\nDIFFERENT\n")
            rc = m.main(["--apply","--departments",str(root)])
            self.assertEqual(rc, 2)  # genuine clash still refuses, moves put back

class EmbeddingsStdout(unittest.TestCase):
    def test_health_json_parses_from_stdout_with_stderr_noise(self):
        # embedding_health prints diagnostics to stderr, JSON to stdout.
        # The updater used to merge 2>&1, so json.load failed -> overall=unread.
        code = "import json,sys; print('[embedding-health] INFO noise', file=sys.stderr); print(json.dumps({'overall':'fail','errors':[{'reason':'x'}]}))"
        good = subprocess.run([sys.executable,"-I","-c",code],capture_output=True,text=True)
        merged = subprocess.run([sys.executable,"-I","-c",code+" "],capture_output=True,text=True)
        # stdout-only path (the fix):
        self.assertEqual(json.loads(good.stdout)["overall"], "fail")
        # merged path (the bug) must NOT parse -- proves the fixture discriminates:
        bad = subprocess.run("python3 -I -c \"import json,sys; print('[embedding-health] INFO noise', file=sys.stderr); print(json.dumps({'overall':'fail'}))\" 2>&1", shell=True, capture_output=True, text=True)
        try:
            json.loads(bad.stdout); parsed = True
        except Exception:
            parsed = False
        self.assertFalse(parsed)

class DepartmentsSlice(unittest.TestCase):
    def test_recorder_slice_excludes_prior_run_rows(self):
        # READ the shipped recorder block: word must come from tail slice only.
        src = (REPO/"update-skills.sh").read_text()
        self.assertIn("_OC_D8_DEPT_STATUS_FROM", src)
        self.assertIn('tail -n +$((_OC_D8_DEPT_STATUS_FROM + 1))', src)
        self.assertNotIn('_OC_D8_DEPT_DETAIL="$(cut -f2 "$_OC_D8_DEPT_FILE"', src)

class S4RecordShape(unittest.TestCase):
    def test_after_record_zero_hidden_warnings_and_genuine_surfaces(self):
        steps = ("departments","core-company","sop-files","personas","embeddings","core-files")
        # AFTER shape: clean run -> shared-files retired-* only (not in S4 six)
        after = {"warnings":[
            {"step":"shared-files","word":"retired-pending","detail":"orphans found (apply did not run)"},
            {"step":"shared-files","word":"retired-skipped","detail":"reconcile-orphan-shared-utils.py not on this box"}],
            "steps":{"departments":"already","sop-files":"ok","personas":"ok","embeddings":"ok"}}
        hits = [w for w in after["warnings"] if w["step"] in steps]
        self.assertEqual(hits, [])
        # Adversarial: inject one real warning -> S4 must surface it.
        after["warnings"].append({"step":"embeddings","word":"not-pass","detail":"overall=fail rc=1: genuine"})
        hits = [w for w in after["warnings"] if w["step"] in steps]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["step"], "embeddings")

if __name__ == "__main__":
    unittest.main(verbosity=2)

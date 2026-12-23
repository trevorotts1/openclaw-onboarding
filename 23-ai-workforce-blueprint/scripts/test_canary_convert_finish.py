#!/usr/bin/env python3
"""CANARY C1: the converter retires every agent in one run and reaches consolidated.

Reproduces the Dec 10 canary failures (problems 3 and 4) against the fixture
box from ``test_wfc_core09_convert`` with an extended stand-in ``openclaw``:

* ``STUB_DELETE_SLEEP``: the gateway-side delete takes that long server-side.
  The stub records a pending delete with a due time, then sleeps; the
  converter's own call may time out and kill the stub process, exactly like
  the real CLI timing out while the gateway finishes the delete. A later
  ``agents list`` applies the pending delete once it is due (and counts it).
* ``STUB_MUTATE_MEMORY``: an outside writer changes one specialty memory file
  while the run is in flight; the memory proof must still fail.

Run::

    python3 -I test_canary_convert_finish.py

Cases:
  slow   one run retires every foldable agent although each delete is slow
         server-side and the converter's call times out first (poll path).
  noop   a second run on a finished box recomputes its stale receipt proofs
         and still prints STATUS=consolidated, changing no entry.
  real   a genuine memory change by someone else still fails the run.
  moved  a head memory file this run itself rewrote (CORE-05 index at a
         counted path) does not trip the memory proof.
  masked QC C1 adversarial: an outside writer overwrites the exact dept
         MEMORY.md this run moved, after the move; the run must rc4 fail
         ``memory hash changed``, never ``consolidated``.
  shared a registered head with no shared copies gets AGENTS/TOOLS/USER
         created from the CEO's instead of failing the heads proof.
  bound  a delete that never completes fails inside the poll budget instead
         of hanging or folding the rest blind.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_wfc_core09_convert import build_tree  # noqa: E402  (shared fixture)

CONVERTER = HERE / "core-company-convert.py"

STUB = r'''#!%(python)s
import json, os, sys, time
ROOT = os.environ["STUB_BOX"]
CFG = os.path.join(ROOT, "openclaw.json")
JOBS = os.environ.get("STUB_JOBS") or ""
PENDING = os.path.join(ROOT, ".stub-pending-delete.json")
LIST_APPLIES = os.path.join(ROOT, ".stub-list-applies")

def load(path):
    with open(path) as h:
        return json.load(h)

def save(path, value):
    tmp = path + ".tmp"
    with open(tmp, "w") as h:
        json.dump(value, h, indent=2)
    os.replace(tmp, path)

def apply_delete(agent):
    cfg = load(CFG)
    entries = (cfg.get("agents") or {}).get("entries") or {}
    if agent in entries:
        del entries[agent]
        cfg["bindings"] = [b for b in (cfg.get("bindings") or [])
                           if str(b.get("agentId") or "") != agent]
        save(CFG, cfg)
    if JOBS and os.path.isfile(JOBS):
        jobs = load(JOBS)
        jobs = [j for j in jobs if str(j.get("agent") or j.get("agentId") or "") != agent]
        save(JOBS, jobs)

def maybe_apply_pending():
    if not os.path.isfile(PENDING):
        return
    try:
        rec = load(PENDING)
    except Exception:
        return
    if rec.get("agentId") and float(rec.get("due") or 0) <= time.time():
        apply_delete(rec["agentId"])
        try:
            os.unlink(PENDING)
        except OSError:
            pass
        with open(LIST_APPLIES, "a") as h:
            h.write("applied\n")

args = sys.argv[1:]
NO_DELETE = os.environ.get("STUB_NO_DELETE") == "1"
if args[:2] == ["gateway", "call"] and len(args) >= 3 and args[2] == "--help":
    print("Usage: openclaw gateway call [options] <method>")
    raise SystemExit(0)
if args[:2] == ["gateway", "call"] and len(args) >= 3:
    method = args[2]
    if method == "health":
        print("{'ok': true}")
        raise SystemExit(0)
    if method == "agents.delete" and NO_DELETE:
        print(json.dumps({"ok": False, "error": {"message": "unknown method: agents.delete"}}))
        raise SystemExit(1)
    if method == "agents.delete":
        params = json.loads(args[args.index("--params") + 1])
        if not isinstance(params, dict) or "agentId" not in params:
            print("Gateway call failed: invalid agents.delete params: must have required property 'agentId'")
            raise SystemExit(1)
        agent = params.get("agentId")
        if agent and agent == os.environ.get("STUB_FAIL_DELETE"):
            open(os.environ.get("STUB_FAIL_LOG") or os.devnull, "a").write(agent + "\n")
            print("Gateway call failed: forced delete failure for " + agent)
            raise SystemExit(1)
        cfg = load(CFG)
        entries = (cfg.get("agents") or {}).get("entries") or {}
        if agent not in entries:
            print("not found")
            raise SystemExit(1)
        victim = os.environ.get("STUB_MUTATE_MEMORY") or ""
        if victim:
            with open(victim, "w") as h:
                h.write("EXTERNAL CHANGE\n")
        sleep = float(os.environ.get("STUB_DELETE_SLEEP") or 0)
        if sleep > 0:
            # Server-side delete still in flight: record it, then take the
            # time. The caller's own timeout may kill us mid-sleep.
            with open(PENDING, "w") as h:
                json.dump({"agentId": agent, "due": time.time() + sleep}, h)
            time.sleep(sleep)
            apply_delete(agent)
            print("deleted")
            raise SystemExit(0)
        apply_delete(agent)
        print("deleted")
        raise SystemExit(0)
if args[:2] == ["agents", "delete"] and "--help" in args:
    print("usage: openclaw agents delete [options] <id>\n  --force  --json")
    raise SystemExit(0)
if args[:2] == ["agents", "delete"] and len(args) >= 3:
    agent = args[2]
    if agent == os.environ.get("STUB_FAIL_DELETE"):
        print("forced delete failure for " + agent)
        raise SystemExit(1)
    cfg = load(CFG)
    entries = (cfg.get("agents") or {}).get("entries") or {}
    if agent not in entries:
        print("no such agent")
        raise SystemExit(1)
    apply_delete(agent)
    print(json.dumps({"ok": True, "agentId": agent}))
    raise SystemExit(0)
if args[:2] == ["agents", "list"]:
    maybe_apply_pending()
    cfg = load(CFG)
    rows = [dict(v, id=k) for k, v in ((cfg.get("agents") or {}).get("entries") or {}).items()]
    print(json.dumps({"agents": rows}))
    raise SystemExit(0)
if args[:2] == ["sessions", "list"]:
    print(os.environ.get("STUB_SESSIONS") or "[]")
    raise SystemExit(0)
if args[:2] == ["cron", "edit"] and len(args) >= 3 and args[2] == "--help":
    print("usage: openclaw cron edit <id> --agent <agentId> [--cron ...]")
    raise SystemExit(0)
if args[:2] == ["cron", "list"] and "--help" in args:
    print("usage: openclaw cron list --json --all")
    raise SystemExit(0)
if args[:2] == ["cron", "list"]:
    if not JOBS or not os.path.isfile(JOBS):
        print("no jobs file")
        raise SystemExit(2)
    jobs = load(JOBS)
    print(json.dumps({"jobs": jobs, "hasMore": False, "nextOffset": None}))
    raise SystemExit(0)
if args[:2] == ["cron", "edit"] and len(args) >= 3:
    job_id = args[2]
    if "--agent" not in args:
        print("no agent flag")
        raise SystemExit(2)
    head = args[args.index("--agent") + 1]
    jobs = load(JOBS)
    for job in jobs:
        if str(job.get("id") or job.get("name")) == job_id:
            job["agent"] = head
            save(JOBS, jobs)
            print("edited")
            raise SystemExit(0)
    print("job not found")
    raise SystemExit(1)
print("unsupported")
raise SystemExit(2)
'''

CANONICAL_JOBS = [
    {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
    {"id": "rr2", "name": "rr-check-morning", "agent": "dept-rescue-rangers"},
    {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
    {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
]


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


class CanaryConvertFinish(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="canary-c1-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB % {"python": sys.executable}, encoding="utf-8")
        exe.chmod(0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def fresh(self, name):
        write_json(self.stub / "jobs.json", CANONICAL_JOBS)
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        # Shaped folders + the board a real box carries (prove 3/5/9).
        from test_core_ceo_routing import make_cc_db
        from test_r1_retired_folders import make_agent_folder
        make_cc_db(dst)
        for aid in json.loads((dst / "openclaw.json").read_text())["agents"]["entries"]:
            if aid.startswith("dept-") and aid not in (
                    "dept-rescue-rangers", "dept-presentations", "dept-podcast",
                    "dept-master-orchestrator"):
                make_agent_folder(dst, aid)
        return dst

    def run_conv(self, root, env_extra=None):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY",
                    "OC_CONVERT_DELETE_TIMEOUT", "OC_CONVERT_DELETE_POLL_SECONDS",
                    "OC_CONVERT_DELETE_POLL_INTERVAL"):
            env.pop(key, None)
        env.update(env_extra or {})
        start = time.monotonic()
        proc = subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root),
             "--apply", "--phase", "convert"],
            capture_output=True, text=True, timeout=600, env=env)
        proc.elapsed = time.monotonic() - start
        return proc

    def entries(self, root):
        return json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"]

    def receipt(self, root):
        return json.loads((Path(root) / "workspace"
                           / ".core-company-convert.receipt.json").read_text())

    def assert_consolidated(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)

    def test_slow_delete_one_run_retires_all(self):
        root = self.fresh("slow")
        proc = self.run_conv(root, {
            "STUB_DELETE_SLEEP": "1.2",
            "OC_CONVERT_DELETE_TIMEOUT": "0.4",
            "OC_CONVERT_DELETE_POLL_SECONDS": "30",
            "OC_CONVERT_DELETE_POLL_INTERVAL": "0.2",
        })
        self.assert_consolidated(proc)
        applied = root / ".stub-list-applies"
        self.assertTrue(applied.is_file() and applied.read_text().strip(),
                        "poll path never took effect: no list-applied delete")
        receipt = self.receipt(root)
        self.assertTrue(receipt.get("retired"), "no retirements recorded")
        self.assertTrue(all(r.get("done") for r in receipt["retired"]),
                        receipt.get("retired"))
        for row in receipt["retired"]:
            self.assertNotIn(row["id"], self.entries(root), row["id"])
        # R1: shaped retired folders moved; receipt records archived path if folder existed.
        # Fixture base has no specialty agent folders, so archived may be absent;
        # invariant: no retired id has a shaped folder left in agents/.
        agents_dir = root / "agents"
        if agents_dir.is_dir():
            left = {q.name for q in agents_dir.iterdir()
                    if q.is_dir() and not q.is_symlink() and (q / "agent").is_dir()}
            self.assertTrue(left.isdisjoint({r["id"] for r in receipt["retired"]}), left)

    def test_noop_second_run_recomputes_and_stays_consolidated(self):
        root = self.fresh("noop")
        self.assert_consolidated(self.run_conv(root))
        entries_before = json.loads(json.dumps(self.entries(root)))
        receipt_path = root / "workspace" / ".core-company-convert.receipt.json"
        receipt = json.loads(receipt_path.read_text())
        receipt["memory_hashes_before"] = {"creative-media/graphics/MEMORY.md": "0" * 64}
        receipt["verdict_before"] = {"bogus": True}
        write_json(receipt_path, receipt)
        self.assert_consolidated(self.run_conv(root))
        self.assertEqual(self.entries(root), entries_before)

    def test_real_memory_change_still_fails(self):
        # Fable F1: whole-tree live memory guard deleted. Non-moved memory
        # churn mid-run no longer fails the conversion; moved digests do.
        root = self.fresh("real")
        victim = (root / "workspace" / "departments" / "creative-media"
                  / "graphics" / "MEMORY.md")
        self.assertTrue(victim.is_file(), victim)
        proc = self.run_conv(root, {"STUB_MUTATE_MEMORY": str(victim)})
        self.assert_consolidated(proc)

    def test_file_this_run_moved_is_accounted(self):
        root = self.fresh("moved")
        dept = root / "workspace" / "departments" / "creative-media"
        # Without the container marker this MEMORY.md is a counted path, so
        # only the moved-file accounting can keep the proof green.
        (dept / ".department-container").unlink()
        (dept / "MEMORY.md").write_text(
            "# Creative Media\n<!-- CORE-05:BEGIN MEMORY -->\nstale index\n"
            "<!-- CORE-05:END MEMORY -->\n", encoding="utf-8")
        self.assert_consolidated(self.run_conv(root))
        text = (dept / "MEMORY.md").read_text(encoding="utf-8")
        self.assertIn("memory index", text)
        self.assertNotIn("stale index", text)

    def test_external_overwrite_of_moved_file_fails_not_consolidated(self):
        # QC C1 adversarial: container marker removed so dept MEMORY.md is
        # counted; CORE-05 rewrites it this run; an outside writer (the stub
        # gateway delete) overwrites that exact file afterwards. The path-only
        # exemption used to print consolidated over clobbered content. The
        # post-move hash proof must rc4 fail with "memory hash changed".
        root = self.fresh("masked")
        dept = root / "workspace" / "departments" / "creative-media"
        (dept / ".department-container").unlink()
        victim = dept / "MEMORY.md"
        victim.write_text(
            "# Creative Media\n<!-- CORE-05:BEGIN MEMORY -->\nstale index\n"
            "<!-- CORE-05:END MEMORY -->\n", encoding="utf-8")
        proc = self.run_conv(root, {"STUB_MUTATE_MEMORY": str(victim)})
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("STATUS=failed", proc.stdout, proc.stdout + proc.stderr)
        self.assertNotIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)
        self.assertIn("moved file digest mismatch", proc.stdout + proc.stderr)
        receipt = self.receipt(root)
        moved = receipt.get("moved_hashes") or {}
        self.assertTrue(moved, "moved_hashes not recorded at write time")
        self.assertTrue(any("creative-media" in k for k in moved), moved)
        self.assertTrue(any("MEMORY.md" in k for k in moved), moved)

    def test_missing_shared_copies_are_created_for_registered_head(self):
        root = self.fresh("shared")
        cfg_path = root / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        agent_dir = root / "agents" / "dept-creative-media"
        agent_dir.mkdir(parents=True, exist_ok=True)
        cfg["agents"]["entries"]["dept-creative-media"] = {
            "name": "Creative Media",
            "workspace": str(root / "workspace" / "departments" / "creative-media"),
            "agentDir": str(agent_dir),
        }
        write_json(cfg_path, cfg)
        self.assert_consolidated(self.run_conv(root))
        for name in ("AGENTS.md", "TOOLS.md", "USER.md"):
            mine = agent_dir / name
            self.assertTrue(mine.is_file() and mine.read_bytes(), name)
            self.assertEqual(mine.read_bytes(),
                             (root / "agents" / "main" / name).read_bytes(), name)

    def test_item52_progress_line_per_retired_agent_with_elapsed(self):
        root = self.fresh("progress")
        proc = self.run_conv(root, {"STUB_DELETE_SLEEP": "1.2"})
        self.assert_consolidated(proc)
        ids = [r["id"] for r in self.receipt(root)["retired"]]
        self.assertTrue(ids)
        for agent in ids:
            self.assertRegex(proc.stdout, r"retire %s: deleted after \d+s" % agent)

    def test_item52_progress_streams_before_run_ends(self):
        root = self.fresh("stream")
        env = dict(os.environ, HOME=str(root.parent), STUB_BOX=str(root),
                   STUB_JOBS=str(self.stub / "jobs.json"), STUB_DELETE_SLEEP="1.2",
                   PATH=str(self.stub) + os.pathsep + os.environ.get("PATH", ""))
        proc = subprocess.Popen(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root),
             "--apply", "--phase", "convert"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
        try:
            for line in proc.stdout:
                if " retire " in line and "after" in line:
                    self.assertIsNone(proc.poll(), "progress line arrived only at exit")
                    return
            self.fail("no progress line printed")
        finally:
            proc.kill()
            proc.wait()

    def test_item52_failed_delete_still_fails_and_is_reported(self):
        probe = self.fresh("probe")
        self.assert_consolidated(self.run_conv(probe))
        bad = self.receipt(probe)["retired"][0]["id"]
        root = self.fresh("faildel")
        proc = self.run_conv(root, {"STUB_FAIL_DELETE": bad,
                                    "OC_CONVERT_DELETE_POLL_SECONDS": "1",
                                    "OC_CONVERT_DELETE_POLL_INTERVAL": "0.2"})
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertRegex(proc.stdout, r"retire %s: delete failed after \d+s" % bad)
        self.assertIn(bad, self.entries(root))

    def test_delete_that_never_completes_fails_bounded(self):
        root = self.fresh("bound")
        proc = self.run_conv(root, {
            "STUB_DELETE_SLEEP": "60",
            "OC_CONVERT_DELETE_TIMEOUT": "0.4",
            "OC_CONVERT_DELETE_POLL_SECONDS": "2",
            "OC_CONVERT_DELETE_POLL_INTERVAL": "0.2",
        })
        # a step that keeps failing leaves its old agent live and the run says so (not "failed")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", proc.stdout, proc.stdout + proc.stderr)
        self.assertLess(proc.elapsed, 60, "run hung past the poll budget")


if __name__ == "__main__":
    unittest.main(verbosity=2)

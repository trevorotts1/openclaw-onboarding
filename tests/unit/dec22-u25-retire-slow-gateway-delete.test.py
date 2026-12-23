#!/usr/bin/env python3
"""Dec 22 U25: a gateway delete slower than the CLI's own patience still retires.

    python3 -I tests/unit/dec22-u25-retire-slow-gateway-delete.test.py

The openclaw CLI gives up after ~18s ("took too long to respond. Your request may
have completed.") while the server-side delete needs ~89s. The old 60s poll ended
~11s early, the fold was undone and the delete issued again, forever.

  budget   (fake clock, default budgets) a delete landing 89s after the request is
           confirmed; one that never lands ends bounded as unknown; a refused
           delete keeps its short budget and stays a failure.
  pending  a delete still in flight after the budget is issued ONCE, not undone,
           and leaves the agent live (retire-pending).
  landed   the next pass finds it gone and finishes (done, archived, no delete),
           whether the settings file or only the gateway list dropped the agent.
  rollback a pending delete rolls back its moved connections and jobs too.
  refused  a real refusal keeps today's three tries and undo.
  cleanup  a "no longer owns database cleanup" reply is in flight too: one
           delete, no undo; the next apply finishes it once it lands, and a
           reply whose delete never lands ends bounded pending.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
CONVERTER = SCRIPTS / "core-company-convert.py"
sys.path.insert(0, str(SCRIPTS))
from test_wfc_core09_convert import build_tree, write_json  # noqa: E402
from test_canary_convert_finish import STUB, CANONICAL_JOBS  # noqa: E402
from test_r1_retired_folders import make_agent_folder  # noqa: E402

JUNK = "dept-memory"
TOO_LONG = "OpenClaw took too long to respond.\nYour request may have completed."
KNOBS = ("OC_CONVERT_DELETE_TIMEOUT", "OC_CONVERT_DELETE_POLL_SECONDS", "OC_CONVERT_DELETE_POLL_INTERVAL")

# The shared fake gateway, plus a log of every delete request and a way to hide
# an id from `agents list` while the settings file still names it.
LOGGING_STUB = STUB.replace(
    "args = sys.argv[1:]\n",
    "args = sys.argv[1:]\n"
    "if args[2:3] == ['agents.delete'] and '--params' in args:\n"
    "    with open(os.path.join(ROOT, '.stub-deletes'), 'a') as h:\n"
    "        h.write(args[args.index('--params') + 1] + '\\n')\n", 1).replace(
    'print(json.dumps({"agents": rows}))',
    'print(json.dumps({"agents": [r for r in rows if r["id"] != os.environ.get("STUB_HIDE")]}))', 1).replace(
    'sleep = float(os.environ.get("STUB_DELETE_SLEEP") or 0)',
    'reply = os.environ.get("STUB_DELETE_REPLY") or ""\n'
    '        if reply:\n'
    '            with open(PENDING, "w") as h:\n'
    '                json.dump({"agentId": agent, "due": time.time() + float(os.environ.get("STUB_DELETE_DUE") or 3600)}, h)\n'
    '            print(reply)\n'
    '            raise SystemExit(1)\n'
    '        sleep = float(os.environ.get("STUB_DELETE_SLEEP") or 0)', 1)


class Budget(unittest.TestCase):
    """gateway_delete on a fake clock with the shipped default budgets."""

    def delete(self, lands_at, reply=TOO_LONG, cli_seconds=18):
        saved = {k: os.environ.pop(k, None) for k in KNOBS}
        try:
            spec = importlib.util.spec_from_file_location("u25_conv", str(CONVERTER))
            conv = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(conv)
        finally:
            os.environ.update({k: v for k, v in saved.items() if v is not None})
        clock = [0.0]

        def run(args, timeout=120, env_extra=None):
            clock[0] += cli_seconds
            return 1, reply
        conv.time = SimpleNamespace(monotonic=lambda: clock[0],
                                    sleep=lambda s: clock.__setitem__(0, clock[0] + s))
        conv._openclaw = lambda: "openclaw"
        conv._run = run
        conv._wait_gateway_ready = lambda what="gateway": (True, "")
        conv._gateway_agents = lambda: {} if clock[0] >= lands_at else {"dept-frontdoor-a": {}}
        good, why = conv.gateway_delete("dept-frontdoor-a")
        return good, why, clock[0]

    def test_a_delete_landing_after_89_seconds_is_confirmed(self):
        good, why, took = self.delete(lands_at=89)
        self.assertIs(good, True, why)
        self.assertLess(took, 95)

    def test_a_delete_that_never_lands_ends_bounded_and_unknown(self):
        good, why, took = self.delete(lands_at=float("inf"))
        self.assertIsNone(good, why)
        self.assertIn("still on the gateway list", why)
        self.assertLess(took, 330)

    def test_a_refused_delete_keeps_the_short_budget_and_fails(self):
        good, why, took = self.delete(float("inf"), "Gateway call failed: refused", 1)
        self.assertIs(good, False, why)
        self.assertLess(took, 65)

    # Exact replies from the installed gateway dist (transport + deletion
    # worker/journal), grouped by family. Each means the delete was
    # dispatched and may still land, or this operation lost cleanup
    # ownership to the one that still owns it: full budget, unknown end.
    IN_FLIGHT = {
        "cleanup-owns": "Agent dept-frontdoor-a deletion no longer owns database cleanup.",
        "lost-connection": "Lost the connection to OpenClaw.\nYour request may have completed. Check its result before trying again.",
        "timeout-after": "gateway timeout after 15000ms\nThe request was already sent to the gateway, so the operation may have been applied even though no response arrived; its outcome is unknown.",
        "closed-dispatched": "gateway closed (1006): abnormal closure\nThe request was already sent to the gateway, so the operation may have been applied even though no response arrived; its outcome is unknown.",
        "journal-owns": "Agent dept-frontdoor-a deletion recovery no longer owns its journal.",
        "already-completed": 'Agent "dept-frontdoor-a" deletion already completed.',
        "tombstone-changed": 'Agent "dept-frontdoor-a" deletion tombstone changed before fresh deletion.',
        "cleanup-pending": 'Agent "dept-frontdoor-a" is no longer configured, but deletion cleanup is still pending: session-store cleanup failed.',
        "lease-lost": "Agent deletion lost its live lease admission",
        "lease-required": "Agent deletion requires its original target lease",
        "journal-retire": "Failed to retire deletion journal for agent dept-frontdoor-a.",
        "journal-fence": "Failed to fence cleanup paths for agent dept-frontdoor-a.",
        "journal-complete": "Failed to complete deletion journal for agent dept-frontdoor-a.",
        "journal-handoff": "Failed to hand off deletion journal for agent dept-frontdoor-a.",
        "journal-rollback": "Failed to roll back deletion journal for agent dept-frontdoor-a.",
        "template-owns": "Template removal no longer owns agent dept-frontdoor-a.",
        "draining": "Agent dept-frontdoor-a deletion is still draining active work for sessions: s1",
    }

    def test_in_flight_replies_land_within_the_full_budget(self):
        for name, reply in self.IN_FLIGHT.items():
            with self.subTest(reply=name):
                good, why, took = self.delete(lands_at=89, reply=reply)
                self.assertIs(good, True, why)
                self.assertLess(took, 95)

    def test_in_flight_replies_that_never_land_end_bounded_and_unknown(self):
        for name, reply in self.IN_FLIGHT.items():
            with self.subTest(reply=name):
                good, why, took = self.delete(lands_at=float("inf"), reply=reply)
                self.assertIsNone(good, why)
                self.assertLess(took, 330)


class SlowDelete(unittest.TestCase):
    """The converter on a finished box that an updater gave one junk agent."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="u25-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        (cls.stub / "openclaw").write_text(LOGGING_STUB % {"python": sys.executable}, encoding="utf-8")
        (cls.stub / "openclaw").chmod(0o755)
        write_json(cls.stub / "jobs.json", CANONICAL_JOBS)
        # Shaped folders + the board a real box carries (prove 3/5/9).
        from test_core_ceo_routing import make_cc_db
        make_cc_db(cls.base)
        for aid in json.loads((cls.base / "openclaw.json").read_text())["agents"]["entries"]:
            if aid.startswith("dept-") and aid not in (
                    "dept-rescue-rangers", "dept-presentations", "dept-podcast",
                    "dept-master-orchestrator"):
                make_agent_folder(cls.base, aid)
        done = cls.convert(cls.base)
        assert "STATUS=consolidated" in done.stdout, done.stdout + done.stderr
        cls.jobs = json.loads((cls.stub / "jobs.json").read_text())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def env(cls, root, **extra):
        env = {k: v for k, v in os.environ.items() if k not in KNOBS and not k.startswith("STUB_")}
        env.update(HOME=str(root.parent), STUB_BOX=str(root), STUB_JOBS=str(cls.stub / "jobs.json"),
                   PATH=str(cls.stub) + os.pathsep + env.get("PATH", ""), **extra)
        return env

    @classmethod
    def convert(cls, root, *args, **extra):
        return subprocess.run([sys.executable, "-I", str(CONVERTER), "--root", str(root)]
                              + list(args or ("--apply", "--phase", "convert")),
                              capture_output=True, text=True, timeout=300, env=cls.env(root, **extra))

    def box(self, name):
        root = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, root, symlinks=True)
        (root / ".stub-deletes").unlink(missing_ok=True)
        # the receipt and state name the base box's own folder
        for path in (root / "workspace").glob(".*.json"):
            path.write_text(path.read_text().replace(str(self.base), str(root)))
        cfg = self.cfg(root)
        cfg["agents"]["entries"][JUNK] = {"name": JUNK, "agentDir": str(root / "agents" / JUNK),
                                          "workspace": str(root / "workspace" / "departments" / "general")}
        cfg["bindings"].append({"agentId": JUNK, "match": {"channel": "buzz", "peer": {"id": "100000001"}}})
        write_json(root / "openclaw.json", cfg)
        make_agent_folder(root, JUNK)
        # The base box's board lives beside its tree; copy it and card the junk
        # agent like every other live agent, so the proof can pass (5/9).
        import sqlite3
        board_dir = root.parent / "data"
        board_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.base.parent / "data" / "mission-control.db",
                        board_dir / "mission-control.db")
        con = sqlite3.connect(str(board_dir / "mission-control.db"))
        con.execute("INSERT INTO agents (id, workspace_id, name, role, is_master, openclaw_agent_id) "
                    "VALUES (?,?,?,?,0,?)", ("card-" + JUNK, "default", JUNK, "Head", JUNK))
        con.commit()
        con.close()
        write_json(self.stub / "jobs.json", self.jobs + [{"id": "m1", "name": "memory check", "agent": JUNK}])
        return root

    def cfg(self, root):
        return json.loads((root / "openclaw.json").read_text())

    def owner(self, root):
        return next(b["agentId"] for b in self.cfg(root)["bindings"]
                    if (b["match"].get("peer") or {}).get("id") == "100000001")

    def receipt(self, root):
        return json.loads((root / "workspace" / ".core-company-convert.receipt.json").read_text())

    def row(self, root):
        return next(r for r in self.receipt(root)["retired"] if r["id"] == JUNK)

    def deletes(self, root):
        log = root / ".stub-deletes"
        return log.read_text().count('"%s"' % JUNK) if log.is_file() else 0

    def pending_box(self, name):
        """Pass 1: the CLI gives up and the delete is still running past the budget."""
        root = self.box(name)
        proc = self.convert(root, STUB_DELETE_SLEEP="3600", OC_CONVERT_DELETE_TIMEOUT="0.4",
                            OC_CONVERT_DELETE_POLL_SECONDS="1", OC_CONVERT_DELETE_POLL_INTERVAL="0.2")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", proc.stdout)
        self.assertEqual(self.deletes(root), 1, "an in-flight delete was issued again\n" + proc.stdout)
        self.assertIn(JUNK, self.cfg(root)["agents"]["entries"], "the agent stays live while pending")
        self.assertEqual(self.owner(root), "dept-general-task", "the move was undone under a running delete")
        self.assertEqual(self.receipt(root)["step_failures"][JUNK]["runs"], 1, "three such runs must raise the flag")
        return root

    def assert_finished(self, root, proc):
        # The finish itself must land (asserted below). The word follows the
        # proof on the final state: where this run recorded a
        # settings_proof_failure (condition 6), the word is retire-pending
        # naming it, never consolidated -- no exemption.
        line = [l for l in proc.stdout.splitlines() if "STATUS=" in l][-1]
        if "STATUS=consolidated" in line:
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        else:
            self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
            self.assertIn("STATUS=retire-pending", line)
            self.assertIn("6 receipt finished", line)
        self.assertEqual(self.deletes(root), 1, "a landed delete was issued again\n" + proc.stdout)
        self.assertNotIn(JUNK, self.cfg(root)["agents"]["entries"])
        self.assertFalse((root / "agents" / JUNK).exists())
        self.assertTrue((root / "agents-retired" / JUNK / ".moved-at").is_file())
        row = self.row(root)
        self.assertTrue(row["done"])
        self.assertNotIn("delete_pending", row)
        self.assertEqual([j["id"] for j in row["jobs_moved"]], ["m1"], "the moved job must stay rollbackable")
        self.assertEqual(self.owner(root), "dept-general-task")

    def land(self, root):
        """The running server-side delete completes; `agents list` applies it."""
        write_json(root / ".stub-pending-delete.json", {"agentId": JUNK, "due": 0})
        subprocess.run([str(self.stub / "openclaw"), "agents", "list"], env=self.env(root),
                       capture_output=True, check=True)
        self.assertNotIn(JUNK, self.cfg(root)["agents"]["entries"])

    def pending_box_cleanup(self, name):
        """Pass 1: cleanup-ownership reply; the server-side delete still runs."""
        root = self.box(name)
        reply = "Gateway call failed: Agent %s deletion no longer owns database cleanup." % JUNK
        proc = self.convert(root, STUB_DELETE_REPLY=reply, STUB_DELETE_DUE="3600",
                            OC_CONVERT_DELETE_POLL_SECONDS="1", OC_CONVERT_DELETE_POLL_INTERVAL="0.2")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", proc.stdout)
        self.assertEqual(self.deletes(root), 1, "a cleanup reply was re-deleted\n" + proc.stdout)
        self.assertIn(JUNK, self.cfg(root)["agents"]["entries"], "the agent stays live while pending")
        self.assertEqual(self.owner(root), "dept-general-task", "the move was undone under a running delete")
        self.assertTrue(self.row(root).get("delete_pending"))
        return root

    def test_cleanup_reply_lands_later_and_next_apply_finishes_without_a_new_delete(self):
        root = self.pending_box_cleanup("cleanup-landed")
        self.land(root)
        self.assert_finished(root, self.convert(root))

    def test_cleanup_reply_that_never_lands_ends_bounded_pending_without_churn(self):
        root = self.pending_box_cleanup("cleanup-never")
        self.assertIn(JUNK, self.cfg(root)["agents"]["entries"])
        self.assertEqual(self.deletes(root), 1)

    def test_landed_delete_is_finished_by_the_next_apply_without_a_new_delete(self):
        root = self.pending_box("landed")
        cfg = self.cfg(root)
        cfg.setdefault("tools", {})["agentToAgent"] = {"enabled": True, "allow": ["main", JUNK]}
        write_json(root / "openclaw.json", cfg)
        self.land(root)
        self.assert_finished(root, self.convert(root))
        self.assertNotIn(JUNK, self.cfg(root)["tools"]["agentToAgent"]["allow"], "allow list names a dead id")

    def test_gone_from_the_gateway_list_only_is_finished_without_a_new_delete(self):
        root = self.pending_box("listgone")
        (root / ".stub-pending-delete.json").unlink()
        self.assert_finished(root, self.convert(root, STUB_HIDE=JUNK))

    def test_retire_phase_finishes_a_landed_delete_too(self):
        root = self.pending_box("retirephase")
        self.land(root)
        proc = self.convert(root, "--apply", "--phase", "retire", "--only", JUNK)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.deletes(root), 1)
        self.assertTrue(self.row(root)["done"])
        self.assertTrue((root / "agents-retired" / JUNK).is_dir())

    def test_rollback_of_a_pending_delete_puts_its_connections_and_jobs_back(self):
        root = self.pending_box("rollback")
        (root / ".stub-pending-delete.json").unlink()
        proc = self.convert(root, "--rollback", "--only", JUNK)
        # Rolled back on purpose: the receipt is not the finished convert
        # receipt, so condition 6 fails and the word is retire-pending (3).
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", proc.stdout, proc.stdout + proc.stderr)
        self.assertIn("6 receipt finished", proc.stdout, proc.stdout + proc.stderr)
        self.assertEqual(self.owner(root), JUNK)
        jobs = json.loads((self.stub / "jobs.json").read_text())
        self.assertEqual(next(j["agent"] for j in jobs if j["id"] == "m1"), JUNK)
        self.assertNotIn("delete_pending", self.row(root))

    def test_a_real_refusal_keeps_three_tries_and_the_undo(self):
        root = self.box("refused")
        proc = self.convert(root, STUB_FAIL_DELETE=JUNK, OC_CONVERT_DELETE_POLL_SECONDS="0.3",
                            OC_CONVERT_DELETE_POLL_INTERVAL="0.1")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertEqual(self.deletes(root), 3)
        self.assertRegex(proc.stdout, r"retire %s: delete failed after \d+s" % JUNK)
        self.assertIn(JUNK, self.cfg(root)["agents"]["entries"])
        self.assertEqual(self.owner(root), JUNK, "a refused fold must put its connection back")


if __name__ == "__main__":
    unittest.main(verbosity=2)

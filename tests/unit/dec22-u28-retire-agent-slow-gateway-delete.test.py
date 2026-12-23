#!/usr/bin/env python3
"""Dec 22 U28: retire-agent.py waits out a slow gateway delete and finishes it later.

    python3 -I tests/unit/dec22-u28-retire-agent-slow-gateway-delete.test.py

The CLI gives up on agents.delete after ~18s while the gateway may need minutes.
retire-agent.py polled 60s, then said "gateway unreachable, nothing changed"; the
delete landed later, the gateway took the entry out of openclaw.json, and the
retire was left half done with nothing to undo from.

Every run loads the script fresh (a new process, as far as state goes) with its
shipped default budgets, on a fake clock, against a fake gateway that prunes the
config, the cron store and the journal the way the installed one does.

  budget    300s, the converter's own default and decision; one shared list.
  slow      a delete landing after 89s completes in that run.
  pending   one that outlives the budget changes nothing, says so, exits 2; the
            next run finishes it with no second delete; --undo is exact.
  never     bounded; a later run sends at most one more delete.
  handover  a job or account given to a live agent meanwhile is left alone.
  crash     a retire that fails after its delete landed is finished by a rerun.
  archived  so is one whose folder the converter archived between the runs.
  controls  a real refusal and a gateway that is down behave as before.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "retire-agent.py"
SHARED = REPO / "shared-utils" / "gateway_delete_reply.py"
CONVERTER = REPO / "23-ai-workforce-blueprint" / "scripts" / "core-company-convert.py"
sys.path.insert(0, str(REPO / "scripts"))
from test_retire_agent import REAL_CRON_DDL, REAL_JOURNAL_DDL, sha_tree, write_json  # noqa: E402

AGENT = "dept-custom-a"
OTHER = "dept-custom-b"
TOKEN = "SENTINEL-TOKEN-DO-NOT-PRINT-U28"
STORE_KEY = "/data/example/.openclaw/cron/jobs.json"  # live rows are keyed by a path
TOO_LONG = "OpenClaw took too long to respond.\nYour request may have completed."
CLEANUP = "Gateway call failed: Agent %s deletion no longer owns database cleanup." % AGENT
REFUSED = "Gateway call failed: refused"
NEVER = float("inf")


def load(path, name):
    """The script with its shipped budgets, whatever this shell exports."""
    keep = {k: v for k, v in os.environ.items() if not k.startswith("OC_CONVERT_")}
    with mock.patch.dict(os.environ, keep, clear=True):
        spec = importlib.util.spec_from_file_location(name, str(path))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    return mod


class Gateway:
    """agents.list / agents.delete on a fake clock, pruning like the real one."""

    def __init__(self, root, reply=TOO_LONG, lands_after=89.0, down=False):
        self.root, self.reply, self.lands_after, self.down = Path(root), reply, lands_after, down
        self.clock, self.due, self.deletes, self.listed = 0.0, NEVER, 0, {"main", AGENT, OTHER}

    def run(self, args, timeout=120, env=None):
        self.clock += 1
        if self.down:
            return 1, "gateway unreachable (fake down)"
        if args[1:3] == ["agents", "list"]:
            if self.clock >= self.due:
                self.land()
            return 0, json.dumps({"agents": [{"id": a} for a in sorted(self.listed)]})
        params = json.loads(args[args.index("--params") + 1])
        assert params == {"agentId": AGENT, "deleteFiles": False}, params
        self.deletes += 1
        self.due = min(self.due, self.clock + self.lands_after)
        self.clock += 18
        return 1, self.reply

    def land(self):
        self.due = NEVER
        self.listed.discard(AGENT)
        path = self.root / "openclaw.json"
        cfg = json.loads(path.read_text())
        cfg["agents"]["entries"].pop(AGENT, None)
        cfg["bindings"] = [b for b in cfg["bindings"] if b["agentId"] != AGENT]
        for allow in (cfg["tools"]["agentToAgent"]["allow"],
                      cfg["agents"]["entries"]["main"]["subagents"]["allowAgents"]):
            if AGENT in allow:
                allow.remove(AGENT)
        write_json(path, cfg)
        con = sqlite3.connect(str(self.root / "state" / "openclaw.sqlite"))
        con.execute("DELETE FROM cron_jobs WHERE agent_id=?", (AGENT,))
        con.execute("INSERT OR REPLACE INTO agent_deletion_journal (agent_id, operation_id, agent_dir,"
                    " workspace_dir, sessions_dir, created_at, cleanup_completed, delete_files, phase)"
                    " VALUES (?, 'op-gateway', '', '', '', 1, 1, 0, 'retiring')", (AGENT,))
        con.commit()
        con.close()


class SlowDelete(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="u28-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / ".openclaw"
        self.retired = self.root / "agents-retired" / AGENT
        self.saved = self.root / "agents-retired" / (".retire-pending-%s.json" % AGENT)

        def bind(agent, account):
            return {"agentId": agent, "match": {"channel": "telegram", "accountId": account}}
        cfg = {
            "channels": {"telegram": {"defaultAccount": "front", "accounts": {
                "front": {"botToken": "front-token"},
                "desk-a": {"botToken": TOKEN, "allowFrom": ["100000001"]},
                AGENT: {"botToken": TOKEN},
                "tail": {"botToken": "tail-token"}}}},
            "agents": {"entries": {
                "main": {"name": "CEO", "subagents": {"allowAgents": [OTHER, AGENT]}},
                AGENT: {"name": "Custom A", "model": "client-choice"},
                OTHER: {"name": "Custom B"}}},
            "bindings": [bind(AGENT, "desk-a"), bind("main", "front"), bind(AGENT, AGENT), bind(OTHER, "tail")],
            "tools": {"agentToAgent": {"enabled": True, "allow": ["main", AGENT, OTHER]}},
        }
        for suffix in ("", ".bak", ".last-good"):
            write_json(str(self.root / "openclaw.json") + suffix, cfg)
        for agent in ("main", AGENT, OTHER):
            (self.root / "agents" / agent / "sessions").mkdir(parents=True)
            (self.root / "agents" / agent / "MEMORY.md").write_text("# %s\n" % agent)
        (self.root / "state").mkdir()
        con = sqlite3.connect(str(self.root / "state" / "openclaw.sqlite"))
        con.execute(REAL_CRON_DDL)
        con.execute(REAL_JOURNAL_DDL)
        for order, (jid, agent, on) in enumerate((("j-main", "main", True), ("j-a", AGENT, True),
                                                  ("j-b", OTHER, True), ("j-a-off", AGENT, False))):
            job = {"id": jid, "name": jid, "agentId": agent, "enabled": on}
            con.execute("INSERT INTO cron_jobs (store_key, job_id, name, description, enabled, agent_id,"
                        " payload_kind, job_json, state_json, sort_order, updated_at)"
                        " VALUES (?,?,?,?,?,?,'agentTurn',?,'{\"runs\": 3}',?,1794000000000)",
                        (STORE_KEY, jid, jid, "about " + jid, int(on), agent, json.dumps(job), order))
        con.commit()
        con.close()
        self.before = self.state()

    def state(self):
        """Everything a retire may touch, by meaning (JSON key order aside)."""
        con = sqlite3.connect("file:%s?mode=ro" % (self.root / "state" / "openclaw.sqlite"), uri=True)
        rows = [con.execute("SELECT * FROM %s ORDER BY 1, 2" % t).fetchall()
                for t in ("cron_jobs", "agent_deletion_journal")]
        con.close()
        return {"config": [json.loads(Path(str(self.root / "openclaw.json") + s).read_text())
                           for s in ("", ".bak", ".last-good")],
                "accounts": list(self.cfg()["channels"]["telegram"]["accounts"]),
                "entries": list(self.cfg()["agents"]["entries"]),
                "db": rows, "agents": sha_tree(self.root / "agents")}

    def cfg(self):
        return json.loads((self.root / "openclaw.json").read_text())

    def sql(self, query, *args):
        con = sqlite3.connect(str(self.root / "state" / "openclaw.sqlite"))
        try:
            rows = con.execute(query, args).fetchall()
            con.commit()
            return rows
        finally:
            con.close()

    def run_script(self, gateway, *args, rename=os.rename):
        mod = load(SCRIPT, "u28_retire")
        mod._gw_run = gateway.run
        mod.time = SimpleNamespace(time=time.time, monotonic=lambda: gateway.clock,
                                   sleep=lambda s: setattr(gateway, "clock", gateway.clock + s))
        out = io.StringIO()
        with mock.patch.object(shutil, "which", return_value="openclaw"), \
                mock.patch.object(os, "rename", rename), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = mod.main(["--agent", AGENT, "--root", str(self.root)] + list(args))
        self.assertNotIn(TOKEN, out.getvalue())
        return code, out.getvalue()

    def assert_retired(self, code, out, gateway, deletes=1):
        self.assertEqual(code, 0, out)
        self.assertEqual(gateway.deletes, deletes, out)
        self.assertFalse(self.saved.exists(), "the saved copy outlived the retire")
        self.assertFalse((self.root / "agents" / AGENT).exists())
        self.assertTrue((self.retired / "MEMORY.md").is_file())
        for cfg in self.state()["config"]:
            self.assertNotIn(AGENT, cfg["agents"]["entries"])
            self.assertEqual([b["agentId"] for b in cfg["bindings"]], ["main", OTHER])
            self.assertEqual(list(cfg["channels"]["telegram"]["accounts"]), ["front", "tail"])
        self.assertEqual(self.sql("SELECT job_id FROM cron_jobs ORDER BY sort_order"), [("j-main",), ("j-b",)])
        self.assertEqual(self.sql("SELECT * FROM agent_deletion_journal"), [])
        text = (self.retired / "retire-receipt.json").read_text()
        self.assertNotIn(TOKEN, text)
        receipt = json.loads(text)
        self.assertEqual(receipt["entry"], {"name": "Custom A", "model": "client-choice"})
        self.assertEqual(len(receipt["bindingsRemoved"]), 2)
        self.assertEqual({j["id"] for j in receipt["cronJobsExported"]}, {"j-a", "j-a-off"})
        self.assertEqual({a["accountId"] for a in receipt["channelAccountsRemoved"]}, {"desk-a", AGENT})
        self.assertEqual(receipt["journalRowsRemoved"], [])
        self.assertEqual(receipt["gatewayDrop"]["status"], "dropped")

    def assert_undo_is_exact(self, gateway):
        code, out = self.run_script(gateway, "--undo")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.state(), self.before)

    def pending_run(self, gateway, force=True):
        """One run whose delete outlives the budget: nothing but the saved copy."""
        before, sent, started = self.state(), gateway.deletes, gateway.clock
        code, out = self.run_script(gateway, *(("--force",) if force else ()))
        self.assertEqual(code, 2, out)
        self.assertEqual(gateway.deletes, sent + 1, out)
        self.assertLess(gateway.clock - started, 340)
        self.assertIn("still processing the delete", out)
        self.assertNotIn("unreachable", out)
        self.assertEqual(self.state(), before)
        self.assertEqual([p.name for p in self.saved.parent.iterdir()], [self.saved.name])
        self.assertEqual(stat.S_IMODE(self.saved.stat().st_mode), 0o600)
        return out

    # -- budget ------------------------------------------------------------
    def test_budget_and_decision_are_the_converters(self):
        mod, conv = load(SCRIPT, "u28_retire"), load(CONVERTER, "u28_conv")
        self.assertEqual(mod.GW_POLL_SECONDS, 300)
        self.assertEqual(conv.DELETE_POLL_SECONDS, 300)
        self.assertEqual(mod.GW_REFUSED_POLL_SECONDS, conv.DELETE_REFUSED_POLL_SECONDS)
        for fn in (mod.delete_in_flight, conv.delete_in_flight):
            self.assertEqual(Path(fn.__code__.co_filename).resolve(), SHARED.resolve())
        for phrase in load(SHARED, "u28_shared").IN_FLIGHT:
            self.assertTrue(mod.delete_in_flight("Gateway call failed: X %s Y" % phrase.upper()))
        self.assertFalse(mod.delete_in_flight(REFUSED))
        # A CLI that outlives the script's own patience counts as in flight too.
        code, out = mod._gw_run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.2)
        self.assertTrue(code == 127 and mod.delete_in_flight(out), out)

    def test_a_box_finds_the_shared_decision_beside_its_skills(self):
        for src, rel in ((SCRIPT, "scripts"), (SHARED, "skills/shared-utils")):
            (self.root / rel).mkdir(parents=True)
            shutil.copy(src, self.root / rel)
        code = ("import importlib.util as u; s = u.spec_from_file_location('r', %r); m = u.module_from_spec(s);"
                "s.loader.exec_module(m); print(m.delete_in_flight.__code__.co_filename)"
                % str(self.root / "scripts" / SCRIPT.name))
        env = dict(os.environ, HOME=str(self.tmp / "nohome"))
        proc = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, env=env)
        self.assertEqual(Path(proc.stdout.strip()).resolve(),
                         (self.root / "skills/shared-utils" / SHARED.name).resolve(), proc.stderr)

    # -- slow, inside the budget -------------------------------------------
    def test_a_delete_landing_after_89_seconds_completes(self):
        for reply in (TOO_LONG, CLEANUP):
            with self.subTest(reply=reply):
                gateway = Gateway(self.root, reply)
                self.assert_retired(*self.run_script(gateway, "--force"), gateway)
                self.assertLess(gateway.clock, 100)
                self.assert_undo_is_exact(gateway)
                shutil.rmtree(self.retired)

    # -- pending, finished by the next run ---------------------------------
    def test_pending_then_the_next_run_finishes_without_a_new_delete(self):
        for reply in (TOO_LONG, CLEANUP):
            with self.subTest(reply=reply):
                gateway = Gateway(self.root, reply, lands_after=900)
                out = self.pending_run(gateway)
                self.assertIn("--force does not override a pending delete", out)
                code, out = self.run_script(gateway, "--undo")
                self.assertEqual(code, 2, out)
                self.assertIn("run the retire command again", out)
                gateway.clock = 2000
                gateway.run(["openclaw", "agents", "list"])
                self.assertNotIn(AGENT, self.cfg()["agents"]["entries"], "the gateway drops the entry itself")
                # --force was given when the delete was sent; finishing needs no second one.
                self.assert_retired(*self.run_script(gateway), gateway)
                self.assert_undo_is_exact(gateway)
                shutil.rmtree(self.retired)

    def test_a_plain_retire_is_pending_and_finished_the_same_way(self):
        self.unblock()
        self.before = self.state()
        gateway = Gateway(self.root, lands_after=900)
        self.assertNotIn("--force", self.pending_run(gateway, force=False))
        gateway.clock = 2000
        code, out = self.run_script(gateway)
        self.assertEqual((code, gateway.deletes), (0, 1), out)
        self.assertFalse(self.saved.exists())
        self.assert_undo_is_exact(gateway)

    def test_a_rerun_while_it_is_still_running_keeps_the_first_snapshot(self):
        gateway = Gateway(self.root, lands_after=900)
        self.pending_run(gateway)
        # The gateway's cron and journal writes can land before its config write.
        self.sql("DELETE FROM cron_jobs WHERE agent_id=?", AGENT)
        self.sql("INSERT INTO agent_deletion_journal (agent_id, agent_dir, workspace_dir, sessions_dir,"
                 " created_at, phase) VALUES (?, '', '', '', 1, 'deleting')", AGENT)
        self.pending_run(gateway)
        gateway.clock = 2000
        self.assert_retired(*self.run_script(gateway, "--force"), gateway, deletes=2)
        self.assert_undo_is_exact(gateway)

    def test_a_folder_the_converter_archived_meanwhile_does_not_block_the_finish(self):
        gateway = Gateway(self.root, lands_after=900)
        self.pending_run(gateway)
        gateway.clock = 2000
        gateway.run(["openclaw", "agents", "list"])
        # The converter's catch-up on an --apply between the two runs.
        (self.root / "agents" / AGENT).rename(self.retired)
        (self.retired / ".moved-at").write_text("1794000000\n")
        self.assert_retired(*self.run_script(gateway, "--force"), gateway)
        self.assert_undo_is_exact(gateway)

    def test_a_delete_that_never_lands_is_bounded_and_sent_once_per_run(self):
        gateway = Gateway(self.root, CLEANUP, lands_after=NEVER)
        self.pending_run(gateway)
        self.pending_run(gateway)
        self.assertEqual(gateway.deletes, 2)

    def test_what_a_live_agent_was_given_meanwhile_is_left_alone(self):
        gateway = Gateway(self.root, lands_after=900)
        self.pending_run(gateway)
        self.sql("UPDATE cron_jobs SET agent_id=?, job_json=replace(job_json, ?, ?) WHERE job_id='j-a'",
                 OTHER, AGENT, OTHER)
        gateway.clock = 2000
        gateway.run(["openclaw", "agents", "list"])
        cfg = self.cfg()
        cfg["bindings"].append({"agentId": OTHER, "match": {"channel": "telegram", "accountId": "desk-a"}})
        write_json(self.root / "openclaw.json", cfg)
        code, out = self.run_script(gateway, "--force")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.sql("SELECT agent_id FROM cron_jobs WHERE job_id='j-a'"), [(OTHER,)])
        self.assertEqual(self.cfg()["channels"]["telegram"]["accounts"]["desk-a"]["botToken"], TOKEN)
        self.assertNotIn(AGENT, self.cfg()["channels"]["telegram"]["accounts"])

    def test_a_list_account_without_an_id_never_drops_a_stranger(self):
        mod = load(SCRIPT, "u28_retire")
        mine, stranger = {"agentId": AGENT, "botToken": TOKEN}, {"agentId": OTHER, "botToken": "b"}
        cfg = {"agents": {"entries": {}}, "channels": {"telegram": {"accounts": [stranger]}}}
        write_json(self.root / "openclaw.json", cfg)
        snap = mod.collect(self.root, AGENT)
        saved = dict({k: snap[k] for k in mod.PENDING_KEYS}, entry={}, account_candidates=[
            {"channel": "telegram", "accountId": "0", "isList": True, "index": 0, "row": mine}])
        mod.merge_pending(snap, saved)
        self.assertEqual([c["row"] for c in snap["account_candidates"]], [mine], "still exported for undo")
        self.assertEqual(mod.drop_channel_accounts(cfg, snap["account_candidates"]), 0)

    # -- the delete landed, then this run failed ---------------------------
    def test_a_retire_that_failed_after_its_delete_landed_is_finished_by_a_rerun(self):
        gateway = Gateway(self.root)

        def no_rename(src, dst):
            raise OSError("disk full")
        code, out = self.run_script(gateway, "--force", rename=no_rename)
        self.assertEqual(code, 4, out)
        self.assertTrue(self.saved.is_file())
        self.assert_retired(*self.run_script(gateway, "--force"), gateway)
        self.assert_undo_is_exact(gateway)

    # -- cleanup-stubs -----------------------------------------------------
    def test_cleanup_stubs_leaves_a_pending_delete_alone(self):
        gateway = Gateway(self.root)
        self.assert_retired(*self.run_script(gateway, "--force"), gateway)
        stub = self.root / "agents" / AGENT
        stub.mkdir()
        gateway.listed.add(AGENT)
        gateway.lands_after = 900
        receipt = (self.retired / "retire-receipt.json").read_bytes()
        for args in ((), ("--force",)):
            code, out = self.run_script(gateway, "--cleanup-stubs", *args)
            self.assertEqual(code, 2, out)
            self.assertNotIn("unreachable", out)
            self.assertTrue(stub.is_dir())
            self.assertEqual((self.retired / "retire-receipt.json").read_bytes(), receipt)
        gateway.clock += 2000
        code, out = self.run_script(gateway, "--cleanup-stubs")
        self.assertEqual(code, 0, out)
        self.assertFalse(stub.exists())

    # -- controls: as before -----------------------------------------------
    def unblock(self):
        """Take away what needs --force, so a plain retire reaches the gateway."""
        cfg = self.cfg()
        cfg["bindings"] = [b for b in cfg["bindings"] if b["agentId"] != AGENT]
        for account in ("desk-a", AGENT):
            del cfg["channels"]["telegram"]["accounts"][account]
        for suffix in ("", ".bak", ".last-good"):
            write_json(str(self.root / "openclaw.json") + suffix, cfg)
        self.sql("DELETE FROM cron_jobs WHERE agent_id=?", AGENT)

    def test_a_real_refusal_and_a_down_gateway_leave_nothing_behind(self):
        self.unblock()
        before = sha_tree(self.root)
        for gateway, deletes in ((Gateway(self.root, REFUSED, lands_after=NEVER), 1),
                                 (Gateway(self.root, down=True), 0)):
            with self.subTest(deletes=deletes):
                code, out = self.run_script(gateway)
                self.assertEqual((code, gateway.deletes), (2, deletes), out)
                self.assertIn("gateway unreachable", out)
                self.assertLess(gateway.clock, 90 if deletes else 330)
                self.assertEqual(sha_tree(self.root), before)
                self.assertFalse((self.root / "agents-retired").exists())

    def test_force_still_overrides_a_refusal_and_a_down_gateway(self):
        self.unblock()
        for gateway in (Gateway(self.root, REFUSED, lands_after=NEVER), Gateway(self.root, down=True)):
            with self.subTest(down=gateway.down):
                before = self.state()
                code, out = self.run_script(gateway, "--force")
                self.assertEqual(code, 0, out)
                self.assertIn("WARNING --force", out)
                receipt = json.loads((self.retired / "retire-receipt.json").read_text())
                self.assertEqual(receipt["gatewayDrop"]["status"], "skipped-force")
                self.assertFalse(self.saved.exists())
                self.assertEqual(self.run_script(gateway, "--undo")[0], 0)
                self.assertEqual(self.state(), before)
                shutil.rmtree(self.retired)

    def test_a_gateway_that_goes_down_while_pending_keeps_the_saved_copy(self):
        gateway = Gateway(self.root, lands_after=NEVER)
        self.pending_run(gateway)
        saved = self.saved.read_bytes()
        gateway.down = True
        code, out = self.run_script(gateway)
        self.assertEqual((code, gateway.deletes), (2, 1), out)
        self.assertIn("gateway unreachable", out)
        self.assertEqual(self.saved.read_bytes(), saved)
        self.assertEqual(self.state(), self.before)


if __name__ == "__main__":
    unittest.main(verbosity=2)

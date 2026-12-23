#!/usr/bin/env python3
"""Dec 22 U30: retire, --undo, retire again finishes; --undo restores list-row allow lists.

    python3 -I tests/unit/dec22-u30-retire-undo-retire.test.py

--undo leaves its records in agents-retired/<id>/. The next retire took that folder
for a stale copy, merged the live agent into it, printed "deduped" and exited 0 with
the config entry, bindings, cron jobs and channel accounts still there. And mentions
in other agents' legacy agents.list rows were never saved, so --undo lost them.

The fake gateway registers from openclaw.json and prunes like pruneAgentConfig
(src/commands/agents.config.ts): own row, bindings, tools.agentToAgent.allow,
agents.defaults and every row's subagents.allowAgents, every row's
tools.agentToAgent.send, hooks.allowedAgentIds, broadcast lists, talk.agentId.

  rounds     retire/undo five times over, both roster shapes, full dumps equal.
  leftover   the same from what an older --undo, or its false "deduped", left.
  live       no other mode moves, merges or drops a restored agent.
  slow       a slow delete on the second retire is pending, then finished.
  refused    a refused second retire leaves agents-retired/ byte for byte.
  rows       list-row allow lists, per config file, and what changed meanwhile.
  controls   a stub that prunes nothing is caught; true copy-era duplicates merge.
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
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "retire-agent.py"
sys.path.insert(0, str(REPO / "scripts"))
from test_retire_agent import REAL_CRON_DDL, REAL_JOURNAL_DDL, sha_tree, write_json  # noqa: E402

A, B, C = "dept-custom-a", "dept-custom-b", "dept-custom-c"
SPELLED = "Dept-Custom-A"  # the gateway compares trimmed and lowercased
TOKEN = "SENTINEL-TOKEN-DO-NOT-PRINT-U30"
COPIES = ("", ".bak", ".last-good")
TOO_LONG = "OpenClaw took too long to respond.\nYour request may have completed."
NEVER = float("inf")


def load_script():
    keep = {k: v for k, v in os.environ.items() if not k.startswith("OC_CONVERT_")}
    with mock.patch.dict(os.environ, keep, clear=True):
        spec = importlib.util.spec_from_file_location("u30_retire", str(SCRIPT))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    return mod


def rows_of(cfg):
    """Every agent row as (id, row), whichever roster shape the file has."""
    agents = cfg["agents"]
    if "entries" in agents:
        return list(agents["entries"].items())
    return [(r["id"], r) for r in agents["list"]]


def row_mentions(cfg):
    """Where the other agents' rows name A: (row id, list name, index, spelling)."""
    return [(aid, name, i, v) for aid, row in rows_of(cfg)
            for name, holder in (("allowAgents", row.get("subagents")),
                                 ("send", (row.get("tools") or {}).get("agentToAgent")))
            for i, v in enumerate((holder or {}).get(name) or []) if v.strip().lower() == A]


class Gateway:
    """agents.list / agents.delete on a fake clock."""

    def __init__(self, root, lands_after=0, reply=TOO_LONG, down=False, prunes=True,
                 converts=False, drops_empty=False):
        self.root, self.lands_after, self.reply, self.down = Path(root), lands_after, reply, down
        self.prunes, self.converts, self.drops_empty = prunes, converts, drops_empty
        self.clock, self.due, self.deletes = 0.0, NEVER, 0

    def cfg(self):
        return json.loads((self.root / "openclaw.json").read_text())

    def run(self, args, timeout=120, env=None):
        self.clock += 1
        if self.down:
            return 1, "gateway unreachable (fake down)"
        if args[1:3] == ["agents", "list"]:
            if self.clock >= self.due:
                self.land()
            return 0, json.dumps({"agents": [{"id": aid} for aid, _ in rows_of(self.cfg())]})
        assert json.loads(args[args.index("--params") + 1]) == {"agentId": A, "deleteFiles": False}, args
        self.deletes += 1
        if not self.lands_after:
            self.land()
            return 0, "ok"
        self.due = min(self.due, self.clock + self.lands_after)
        self.clock += 18
        return 1, self.reply

    def prune(self, holder, *keys):
        for key in keys[:-1]:
            holder = (holder or {}).get(key)
        if holder and isinstance(holder.get(keys[-1]), list):
            holder[keys[-1]] = [v for v in holder[keys[-1]] if v.strip().lower() != A]
            if self.drops_empty and not holder[keys[-1]]:
                del holder[keys[-1]]

    def land(self):
        self.due = NEVER
        cfg = self.cfg()
        agents, rows = cfg["agents"], [(aid, row) for aid, row in rows_of(cfg) if aid != A]
        if self.prunes:
            for _, row in rows:
                self.prune(row, "subagents", "allowAgents")
                self.prune(row, "tools", "agentToAgent", "send")
            self.prune(agents, "defaults", "subagents", "allowAgents")
            self.prune(cfg, "hooks", "allowedAgentIds")
            self.prune(cfg, "broadcast", "100000001")
            if cfg.get("talk", {}).get("agentId") == A:
                del cfg["talk"]
        allow = [v for v in cfg["tools"]["agentToAgent"].pop("allow") if v != A]
        if allow:
            cfg["tools"]["agentToAgent"]["allow"] = allow
        cfg["bindings"] = [b for b in cfg["bindings"] if b["agentId"] != A]
        if not cfg["bindings"]:
            del cfg["bindings"]
        if "entries" in agents or self.converts:
            agents.pop("list", None)
            agents["entries"] = {aid: {k: v for k, v in row.items() if k != "id"} for aid, row in rows}
        else:
            agents["list"] = [row for _, row in rows]
        write_json(self.root / "openclaw.json", cfg)
        if (self.root / "state").is_dir():
            con = sqlite3.connect(str(self.root / "state" / "openclaw.sqlite"))
            con.execute("DELETE FROM cron_jobs WHERE agent_id=?", (A,))
            con.execute("INSERT OR REPLACE INTO agent_deletion_journal (agent_id, operation_id, agent_dir,"
                        " workspace_dir, sessions_dir, created_at, cleanup_completed, delete_files, phase)"
                        " VALUES (?, 'op-gateway', '', '', '', 1, 1, 0, 'retiring')", (A,))
            con.commit()
            con.close()


class Box(unittest.TestCase):
    def build(self, shape="entries", db=True, folder=True, twin=None):
        tmp = Path(tempfile.mkdtemp(prefix="u30-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.root = tmp / ".openclaw"
        self.home, self.retired = self.root / "agents" / A, self.root / "agents-retired" / A
        self.saved = self.root / "agents-retired" / (".retire-pending-%s.json" % A)
        rows = [{"id": "main", "name": "CEO", "subagents": {"allowAgents": [B, A, C]}},
                {"id": A, "name": "Custom A", "model": "client-choice"},
                {"id": B, "name": "Custom B", "subagents": {"mode": "ask", "allowAgents": [SPELLED], "depth": 1}},
                {"id": C, "name": "Custom C", "tools": {"agentToAgent": {"send": ["main", A]}}}]
        jobs = [{"id": "j-main", "agentId": "main", "enabled": True}, {"id": "j-a", "agentId": A, "enabled": True},
                {"id": "j-b", "agentId": B, "enabled": True}, {"id": "j-a-off", "agentId": A, "enabled": False}]
        cfg = {
            "channels": {"telegram": {"defaultAccount": "front", "accounts": {
                "front": {"botToken": "front-token"}, "desk-a": {"botToken": TOKEN, "allowFrom": ["100000001"]},
                "tail": {"botToken": "tail-token"}}}},
            "agents": {"defaults": {"subagents": {"allowAgents": [A, B]}},
                       **({"list": rows} if shape == "list" else
                          {"entries": {r["id"]: {k: v for k, v in r.items() if k != "id"} for r in rows}})},
            "bindings": [{"agentId": agent, "match": {"channel": "telegram", "accountId": account}}
                         for agent, account in (("main", "front"), (A, "desk-a"), (B, "tail"))],
            "tools": {"agentToAgent": {"enabled": True, "allow": [A]}},
            "hooks": {"allowedAgentIds": ["main", A]}, "broadcast": {"100000001": [A, B]},
            "cron": {"jobs": [] if db else jobs},
            "talk": {"agentId": A},
        }
        for suffix in COPIES:
            write_json(str(self.root / "openclaw.json") + suffix, cfg)
        if twin:
            for suffix in COPIES[1:]:
                self.edit(twin, suffix)
        for agent in ("main", A, B, C):
            if agent != A or folder:
                (self.root / "agents" / agent / "sessions").mkdir(parents=True)
                (self.root / "agents" / agent / "MEMORY.md").write_text("# %s\n" % agent)
        if db:
            (self.root / "state").mkdir()
            con = sqlite3.connect(str(self.root / "state" / "openclaw.sqlite"))
            con.execute(REAL_CRON_DDL)
            con.execute(REAL_JOURNAL_DDL)
            for order, job in enumerate(jobs):
                con.execute("INSERT INTO cron_jobs (store_key, job_id, name, enabled, agent_id, payload_kind,"
                            " job_json, state_json, sort_order, updated_at) VALUES ('cron/jobs.json',?,?,?,?,"
                            "'agentTurn',?,'{\"runs\": 3}',?,1794000000000)",
                            (job["id"], job["id"], int(job["enabled"]), job["agentId"], json.dumps(job), order))
            con.execute("INSERT INTO agent_deletion_journal (agent_id, operation_id, agent_dir, workspace_dir,"
                        " sessions_dir, created_at, cleanup_completed) VALUES (?, 'op-old', '/a', '/w', '/s', 7, 1)", (A,))
            con.commit()
            con.close()
        self.before = self.dump()

    def cfg(self, suffix=""):
        return json.loads(Path(str(self.root / "openclaw.json") + suffix).read_text())

    def edit(self, change, suffix=""):
        cfg = self.cfg(suffix)
        change(cfg)
        write_json(str(self.root / "openclaw.json") + suffix, cfg)

    def dump(self):
        """The whole box: configs parsed and in key order, stores, folder tree."""
        out = {"openclaw.json" + s: json.dumps(self.cfg(s)) for s in COPIES}
        if (self.root / "state").is_dir():
            con = sqlite3.connect("file:%s?mode=ro" % (self.root / "state" / "openclaw.sqlite"), uri=True)
            out["cron"] = con.execute("SELECT * FROM cron_jobs ORDER BY sort_order").fetchall()
            out["journal"] = con.execute("SELECT * FROM agent_deletion_journal ORDER BY 1").fetchall()
            con.close()
        agents = self.root / "agents"
        out["folders"] = sorted(str(p.relative_to(agents)) for p in agents.rglob("*") if p.is_dir())
        return dict(out, files=sha_tree(agents))

    def run_script(self, gateway, *args, **patched):
        mod = load_script()
        mod._gw_run = gateway.run
        for name, stand_in in patched.items():
            setattr(mod, name, stand_in)
        mod.time = SimpleNamespace(time=time.time, monotonic=lambda: gateway.clock,
                                   sleep=lambda s: setattr(gateway, "clock", gateway.clock + s))
        out = io.StringIO()
        with mock.patch.object(shutil, "which", return_value="openclaw"), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = mod.main(["--root", str(self.root)] + list(args))
        self.assertNotIn(TOKEN, out.getvalue())
        return code, out.getvalue()

    def retire(self, gateway, *args):
        """One whole retire: exit 0 AND everything really gone."""
        sent = gateway.deletes
        code, out = self.run_script(gateway, "--agent", A, "--force", *args)
        self.assertEqual(code, 0, out)
        self.assertIn("retired: %s" % A, out)
        self.assertEqual(gateway.deletes, sent + 1, "the gateway was never asked")
        self.assert_retired()

    def assert_retired(self):
        for suffix in COPIES:
            cfg = self.cfg(suffix)
            self.assertNotIn(A, dict(rows_of(cfg)), suffix)
            self.assertEqual([b["agentId"] for b in cfg["bindings"]], ["main", B], suffix)
            self.assertEqual(list(cfg["channels"]["telegram"]["accounts"]), ["front", "tail"], suffix)
        state = self.dump()
        if "cron" in state:
            self.assertEqual([r[1] for r in state["cron"]], ["j-main", "j-b"])
            self.assertEqual(state["journal"], [])
        self.assertFalse(self.home.exists())
        self.assertFalse(self.saved.exists())
        receipt = json.loads((self.retired / "retire-receipt.json").read_text())
        self.assertNotIn(TOKEN, json.dumps(receipt))
        self.assertEqual(receipt["entry"]["name"], "Custom A")
        self.assertEqual(len(receipt["bindingsRemoved"]), 1)
        self.assertEqual({j["id"] for j in receipt["cronJobsExported"]}, {"j-a", "j-a-off"})
        self.assertEqual([a["accountId"] for a in receipt["channelAccountsRemoved"]], ["desk-a"])
        self.assertEqual(sorted(p.name for p in self.retired.parent.iterdir()), [A], "one folder per retired id")

    def undo(self, gateway, exact=True):
        code, out = self.run_script(gateway, "--agent", A, "--undo")
        self.assertEqual(code, 0, out)
        if exact:
            self.assertEqual(self.dump(), self.before)

    def merge_away(self):
        """What the false "deduped" left: folder merged away, all else live."""
        for child in list(self.home.iterdir()):
            shutil.move(str(child), str(self.retired / child.name))
        self.home.rmdir()

    def records(self):
        """Content of every retire record, wherever it is filed under the id."""
        return sorted((p.name, p.read_bytes(), stat.S_IMODE(p.stat().st_mode))
                      for p in self.retired.rglob("*") if p.name.endswith((".json", ".backup")))


class RetireUndoRetire(Box):
    def test_every_round_retires_everything_and_undoes_exactly(self):
        for shape, db in (("entries", True), ("list", True), ("entries", False), ("list", False)):
            with self.subTest(shape=shape, db=db):
                self.build(shape, db=db)
                gateway, kept = Gateway(self.root), []
                for _ in range(3):
                    self.retire(gateway)
                    for record in kept:
                        self.assertIn(record, self.records(), "an earlier record was lost or changed")
                    self.undo(gateway)
                    kept = self.records()
                self.retire(gateway)
                self.assertEqual(gateway.deletes, 4)
                exports = [r for r in self.records() if r[0] == "channel-accounts-export.json"]
                self.assertEqual([(TOKEN.encode() in body, mode) for _, body, mode in exports], [(True, 0o600)] * 4)

    def age_records(self):
        """The records as the script before U30 wrote them."""
        path = self.retired / "retire-receipt.json"
        receipt = json.loads(path.read_text())
        for key in ("twins", "earlierRetire", "undone"):
            receipt.pop(key, None)
        receipt["positions"] = {"entryIndex": None if receipt["entryWasList"] else receipt["positions"]["entryIndex"],
                                "bindings": receipt["positions"]["bindings"]}
        receipt["references"] = [{k: v for k, v in r.items() if k in ("path", "index", "key", "value")}
                                 for r in receipt["references"] if "list" not in r["path"]]
        write_json(path, receipt)
        for name in ("channel-accounts-export.json", "cron-jobs-export.json"):
            export = json.loads((self.retired / name).read_text())
            export.pop("twins", None)
            for job in export.get("jobs", ()):
                job.pop("index", None)
            write_json(self.retired / name, export)

    def test_what_an_older_undo_left_does_not_stop_the_next_retire(self):
        for shape in ("entries", "list"):
            with self.subTest(shape=shape):
                self.build(shape)
                gateway = Gateway(self.root)
                self.retire(gateway)
                self.undo(gateway)
                self.age_records()
                self.retire(gateway)
                self.undo(gateway)

    def test_an_older_receipt_still_undoes(self):
        self.build("entries")
        gateway = Gateway(self.root)
        self.retire(gateway)
        self.age_records()
        self.undo(gateway, exact=False)
        for suffix in COPIES:
            self.assertEqual(self.cfg(suffix), json.loads(self.before["openclaw.json" + suffix]))
        self.assertEqual((self.dump()["cron"], self.dump()["files"]), (self.before["cron"], self.before["files"]))

    def half_retire(self):
        gateway = Gateway(self.root)
        self.retire(gateway)
        self.undo(gateway)
        self.age_records()
        self.merge_away()
        return gateway

    def test_an_agent_the_false_dedupe_half_retired_is_finished_or_restored(self):
        self.build("entries")
        gateway = self.half_retire()
        self.retire(gateway)
        self.assertTrue((self.retired / "MEMORY.md").is_file(), "the agent's own files stay the archive")
        self.undo(gateway)
        self.build("entries")
        self.undo(self.half_retire())

    def test_an_agent_that_never_had_a_folder(self):
        self.build("entries", folder=False)
        gateway = Gateway(self.root)
        self.retire(gateway)
        self.undo(gateway)
        for _ in range(2):
            self.retire(gateway)
            self.undo(gateway)
        before = sha_tree(self.root)
        code, out = self.run_script(gateway, "--agent", A, "--undo")
        self.assertEqual(code, 2, out)
        self.assertIn("live in openclaw.json", out)
        self.assertEqual(sha_tree(self.root), before)

    def test_no_other_mode_touches_a_restored_live_agent(self):
        self.build("entries")
        gateway = Gateway(self.root)
        self.retire(gateway)
        self.undo(gateway)
        before = sha_tree(self.root)
        for want, args in ((0, ("--dedupe-agents-retired",)), (2, ("--dedupe-agents-retired", "--agent", A)),
                           (2, ("--cleanup-stubs", "--agent", A)), (2, ("--cleanup-stubs", "--force", "--agent", A)),
                           (2, ("--undo", "--agent", A))):
            with self.subTest(args=args):
                code, out = self.run_script(gateway, *args)
                self.assertEqual(code, want, out)
                self.assertEqual((sha_tree(self.root), gateway.deletes), (before, 1), out)
                self.assertNotIn("deduped", out)

    def test_a_config_that_cannot_be_read_never_makes_an_agent_stale(self):
        self.build("entries")
        gateway = Gateway(self.root)
        self.retire(gateway)
        self.undo(gateway)
        (self.root / "openclaw.json").write_text("{ torn")
        before = sha_tree(self.root)
        for args in (("--agent", A), ("--dedupe-agents-retired",), ("--cleanup-stubs", "--force", "--agent", A)):
            code, out = self.run_script(gateway, *args)
            self.assertEqual((code, sha_tree(self.root)), (2, before), out)

    def test_an_old_copy_beside_a_live_agent_is_kept_whole(self):
        self.build("entries")
        self.retired.mkdir(parents=True)
        (self.retired / "MEMORY.md").write_text("the only copy of older notes\n")
        gateway = Gateway(self.root)
        self.retire(gateway)
        self.undo(gateway)
        self.assertEqual([p.read_text() for p in self.retired.rglob("MEMORY.md")], ["the only copy of older notes\n"])

    def test_a_true_copy_era_duplicate_still_merges(self):
        for args in (("--agent", A), ("--dedupe-agents-retired",), ("--dedupe-agents-retired", "--agent", A)):
            with self.subTest(args=args):
                self.build("entries")
                for suffix in COPIES:
                    self.edit(lambda cfg: cfg["agents"]["entries"].pop(A), suffix)
                shutil.copytree(self.home, self.retired)
                (self.home / "late.md").write_text("only in the source\n")
                gateway = Gateway(self.root)
                code, out = self.run_script(gateway, *args)
                self.assertEqual((code, gateway.deletes), (0, 0), out)
                self.assertIn("deduped", out)
                self.assertFalse(self.home.exists())
                self.assertTrue((self.retired / "late.md").is_file())

    def test_exit_0_never_comes_with_the_entry_still_there(self):
        for folder in (True, False):
            with self.subTest(folder=folder):
                self.build("entries", folder=folder)

                def rewritten(root, agent_id, _sweep=load_script().sweep_stub):
                    # Another writer puts its own copy of the entry back.
                    self.edit(lambda cfg: cfg["agents"]["entries"].update({A: {"name": "Custom A"}}))
                    return _sweep(root, agent_id)
                gateway = Gateway(self.root)
                code, out = self.run_script(gateway, "--agent", A, "--force", sweep_stub=rewritten)
                self.assertEqual(code, 4, out)
                self.assertIn("is in openclaw.json again", out)
                self.assertNotIn("retired: ", out)
                self.undo(gateway, exact=False)
                now = self.dump()
                for what in ("cron", "journal", "files", "folders"):
                    self.assertEqual(now[what], self.before[what])
                self.assertEqual(self.cfg()["bindings"], json.loads(self.before["openclaw.json"])["bindings"])


class SecondRetireAndTheGateway(Box):
    def second(self, shape="entries"):
        self.build(shape)
        self.retire(Gateway(self.root))
        self.undo(Gateway(self.root))

    def test_a_slow_delete_on_the_second_retire_is_pending_then_finished(self):
        for shape in ("entries", "list"):
            for archived in (False, True):
                with self.subTest(shape=shape, archived=archived):
                    self.second(shape)
                    gateway = Gateway(self.root, lands_after=900)
                    code, out = self.run_script(gateway, "--agent", A, "--force")
                    self.assertEqual((code, gateway.deletes), (2, 1), out)
                    self.assertIn("still processing the delete", out)
                    self.assertEqual(self.dump(), self.before)
                    self.assertEqual(stat.S_IMODE(self.saved.stat().st_mode), 0o600)
                    code, out = self.run_script(gateway, "--agent", A, "--undo")
                    self.assertEqual(code, 2, out)
                    self.assertIn("run the retire command again", out.replace("\n", " "))
                    gateway.clock = 2000
                    if archived:  # the converter's catch-up archives a folder the config dropped
                        gateway.run(["openclaw", "agents", "list"])
                        self.home.rename(self.retired)
                        (self.retired / ".moved-at").write_text("1794000000\n")
                    code, out = self.run_script(gateway, "--agent", A)
                    self.assertEqual((code, gateway.deletes), (0, 1), out)
                    self.assert_retired()
                    self.undo(gateway)

    def test_a_refused_second_retire_changes_nothing(self):
        down, refused = {"down": True}, {"lands_after": NEVER, "reply": "Gateway call failed: refused"}
        for gateway_args, half in ((down, False), (refused, False), (down, True), (refused, True)):
            with self.subTest(gateway=gateway_args, half=half):
                self.build("entries")
                for suffix in COPIES:  # nothing left that needs --force
                    self.edit(lambda cfg: (cfg.update(bindings=[b for b in cfg["bindings"] if b["agentId"] != A]),
                                           cfg["channels"]["telegram"]["accounts"].pop("desk-a")), suffix)
                con = sqlite3.connect(str(self.root / "state" / "openclaw.sqlite"))
                con.execute("DELETE FROM cron_jobs WHERE agent_id=?", (A,))
                con.commit()
                con.close()
                for step in ((), ("--undo",)):
                    code, out = self.run_script(Gateway(self.root), "--agent", A, *step)
                    self.assertEqual(code, 0, out)
                if half:
                    self.merge_away()
                before = sha_tree(self.root)
                code, out = self.run_script(Gateway(self.root, **gateway_args), "--agent", A)
                self.assertEqual(code, 2, out)
                self.assertEqual(sha_tree(self.root), before)
                self.assertEqual([p.name for p in self.retired.parent.iterdir()], [A])

    def test_the_second_retire_still_needs_force(self):
        self.second()
        before, gateway = sha_tree(self.root), Gateway(self.root)
        code, out = self.run_script(gateway, "--agent", A)
        self.assertEqual((code, gateway.deletes, sha_tree(self.root)), (3, 0, before), out)


class ListRowAllowLists(Box):
    def test_the_stub_really_prunes_the_rows(self):
        """Control: with a stub that prunes nothing every restore below would
        pass by itself, so the prune is proved first, and its absence caught."""
        for prunes in (True, False):
            self.build("list")
            saved = row_mentions(self.cfg())
            self.assertEqual(len(saved), 3)
            self.retire(Gateway(self.root, prunes=prunes))
            self.assertEqual(row_mentions(self.cfg()), [] if prunes else saved)

    def test_a_list_the_gateway_removed_when_it_became_empty(self):
        for shape in ("list", "entries"):
            with self.subTest(shape=shape):
                self.build(shape)
                gateway = Gateway(self.root, drops_empty=True)
                self.retire(gateway)
                self.assertNotIn("allowAgents", dict(rows_of(self.cfg()))[B]["subagents"])
                self.undo(gateway)

    def test_a_key_the_gateway_dropped_comes_back_in_its_place(self):
        self.build("entries")

        def reorder(cfg):
            mine = [b for b in cfg.pop("bindings") if b["agentId"] == A]
            rest = {k: cfg.pop(k) for k in list(cfg) if k != "talk"}
            cfg.update(dict(rest, bindings=mine, extra={"keep": "me"},
                            tools={"agentToAgent": {"allow": [A], "enabled": True}}))
        for suffix in COPIES:
            self.edit(reorder, suffix)
        self.before = self.dump()
        gateway = Gateway(self.root)
        self.assertEqual(self.run_script(gateway, "--agent", A, "--force")[0], 0)
        self.assertNotIn("bindings", self.cfg())
        self.undo(gateway)

    def test_rows_that_moved_changed_or_vanished_meanwhile(self):
        self.build("list")
        gateway = Gateway(self.root)
        self.retire(gateway)

        def meanwhile(cfg):
            rows = dict(rows_of(cfg))
            rows["main"]["subagents"]["allowAgents"] = [B, "dept-new"]  # C taken out, a new one added
            cfg["agents"]["list"] = [{"id": "dept-new", "name": "New"}, rows[B], rows["main"]]  # C's row is gone
        self.edit(meanwhile)
        self.undo(gateway, exact=False)
        rows = dict(rows_of(self.cfg()))
        self.assertEqual(set(rows), {"dept-new", B, A, "main"})
        self.assertEqual(rows["main"]["subagents"]["allowAgents"], [B, A, "dept-new"])
        self.assertEqual(rows[B]["subagents"], {"mode": "ask", "allowAgents": [SPELLED], "depth": 1})
        self.assertEqual(rows["dept-new"], {"name": "New", "id": "dept-new"})

    def test_a_mention_put_back_by_hand_is_not_doubled(self):
        self.build("list")
        gateway = Gateway(self.root)
        self.retire(gateway)

        def by_hand(cfg):
            rows = dict(rows_of(cfg))
            rows[B]["subagents"]["allowAgents"] = [A]  # was spelled differently
            del rows["main"]["subagents"]["allowAgents"]  # it named live agents too: an operator's choice
        self.edit(by_hand)
        self.undo(gateway, exact=False)
        rows = dict(rows_of(self.cfg()))
        self.assertEqual(rows[B]["subagents"]["allowAgents"], [A])
        self.assertEqual(rows["main"]["subagents"], {})

    def test_a_list_two_retires_emptied_comes_back_in_either_order(self):
        mod = load_script()
        for first, last in ((A, B), (B, A)):
            cfg = {"agents": {"list": [{"id": "main", "subagents": {"allowAgents": [A, B]}}]}}
            allow = cfg["agents"]["list"][0]["subagents"]
            of_a = mod.agent_refs(cfg, A)
            allow["allowAgents"] = [B]
            saved = {A: of_a, B: mod.agent_refs(cfg, B)}
            del allow["allowAgents"]
            for agent in (first, last):
                self.assertTrue(mod.put_refs(cfg, saved[agent]))
            self.assertEqual(sorted(allow["allowAgents"]), [A, B])

    def test_two_spellings_in_one_list_come_back_as_they_were(self):
        self.build("list")
        for suffix in COPIES:
            self.edit(lambda cfg: dict(rows_of(cfg))["main"]["subagents"].update(
                allowAgents=[A, B, SPELLED, " %s " % A, A]), suffix)
        self.before = self.dump()
        gateway = Gateway(self.root)
        self.retire(gateway)
        self.undo(gateway)

    def test_a_roster_the_gateway_moved_to_entries_is_not_split_in_two(self):
        """2026.8.35 writes agents.entries when it deletes from agents.list, and
        a gateway that finds both ignores the list."""
        self.build("list")
        gateway = Gateway(self.root, converts=True)
        self.retire(gateway)
        self.undo(gateway, exact=False)
        want = json.loads(self.before["openclaw.json"])
        self.assertNotIn("list", self.cfg()["agents"])
        self.assertEqual(rows_of(self.cfg()), [(aid, {k: v for k, v in row.items() if k != "id"})
                                               for aid, row in rows_of(want)])
        for suffix in COPIES[1:]:
            self.assertEqual(json.dumps(self.cfg(suffix)), self.before["openclaw.json" + suffix])

    def test_each_config_file_gets_back_what_it_held_itself(self):
        def older(cfg):  # a restorable copy from before the row lists, other order, older token
            rows = dict(rows_of(cfg))
            del rows["main"]["subagents"], rows[C]["tools"]
            rows[B]["subagents"]["allowAgents"] = [C, A]
            rows[A]["model"] = "older-choice"
            cfg["agents"]["list"].reverse()
            cfg["bindings"].reverse()
            cfg["tools"]["agentToAgent"].pop("allow")
            accounts = cfg["channels"]["telegram"]["accounts"]
            accounts["desk-a"]["botToken"] = "older-" + TOKEN
            accounts["front"] = accounts.pop("front")
        self.build("list", twin=older)

        def seen(cfg):  # .last-good is rewritten from the live file once the gateway runs
            for _, row in rows_of(cfg):
                gateway.prune(row, "subagents", "allowAgents")
        gateway = Gateway(self.root)
        code, out = self.run_script(gateway, "--agent", A, "--force")
        self.assertEqual(code, 0, out)
        self.edit(seen, ".last-good")
        self.undo(gateway)

    def test_a_copy_without_the_agent_does_not_gain_it(self):
        def without(cfg):
            cfg["agents"]["list"] = [r for r in cfg["agents"]["list"] if r["id"] != A]
            cfg["bindings"] = [b for b in cfg["bindings"] if b["agentId"] != A]
            cfg["channels"]["telegram"]["accounts"].pop("desk-a")
        self.build("list", twin=without)
        gateway = Gateway(self.root)
        self.assertEqual(self.run_script(gateway, "--agent", A, "--force")[0], 0)
        self.undo(gateway)

    def test_a_record_saved_by_the_version_before_is_still_finished(self):
        self.build("list")
        gateway = Gateway(self.root, lands_after=900)
        self.assertEqual(self.run_script(gateway, "--agent", A, "--force")[0], 2)
        saved = json.loads(self.saved.read_text())
        saved.pop("twins", None)
        write_json(self.saved, saved)
        gateway.clock = 2000
        code, out = self.run_script(gateway, "--agent", A)
        self.assertEqual((code, gateway.deletes), (0, 1), out)
        self.assert_retired()
        self.undo(gateway)


if __name__ == "__main__":
    unittest.main(verbosity=2)

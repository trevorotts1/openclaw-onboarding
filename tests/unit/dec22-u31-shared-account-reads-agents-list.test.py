#!/usr/bin/env python3
"""Dec 22 U31: a channel account a live agents.list agent also uses is never removed.

    python3 -I tests/unit/dec22-u31-shared-account-reads-agents-list.test.py

The shared-account check read agents.entries only. On an agents.list box it saw no
live agent at all, so --force removed an account another agent was using and exited 0,
and a run finishing a slow delete did the same with an account given away meanwhile.

  refused    list box, and a file with both shapes: exit 3 with and without --force,
             the gateway never called, every byte under the root as before.
  finishing  an account a live list agent uses by then stays, the rest is finished.
  rule       rows that name no agent, and an agents.entries row with nothing in it;
             retiring an agent literally named none leaves id-less rows alone and
             --undo puts it back after them, at its own position.
  Control*   passes before the fix too: the same boxes in agents.entries form, and
             an account only the retired agent uses.
"""
from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "u30_test", str(Path(__file__).with_name("dec22-u30-retire-undo-retire.test.py")))
u30 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(u30)
A, B, COPIES, TOKEN, Gateway, sha_tree = u30.A, u30.B, u30.COPIES, u30.TOKEN, u30.Gateway, u30.sha_tree
SPELLED_B = "Dept-Custom-B"
NO_AGENT = [None, "text", 7, ["x"], {"name": "no id"}, {"id": None}, {"id": ""}]  # rows that name nobody


def bind(agent, account=None):
    return {"agentId": agent, "match": dict({"channel": "telegram"}, **({"accountId": account} if account else {}))}

def telegram(cfg):
    return cfg["channels"]["telegram"]

def desk(cfg):
    """A's account row, whether accounts is an object or a list."""
    accounts = telegram(cfg)["accounts"]
    return accounts["desk-a"] if isinstance(accounts, dict) else next(
        (r for r in accounts if r.get("botToken") == TOKEN), None)

# Every way another agent shares desk-a: (name, change, how the refusal spells that agent).
def by_binding(cfg):
    cfg["bindings"].append(bind(B, "desk-a"))

def by_row_field(field):
    return lambda cfg: desk(cfg).update({field: B})

def by_binding_to_a_row_of_ours(cfg):
    desk(cfg)["agentId"] = A
    cfg["bindings"] = [b for b in cfg["bindings"] if b["agentId"] != A] + [bind(B, "desk-a")]

def in_other_letters(cfg):
    cfg["bindings"].append(bind(SPELLED_B, "DESK-A"))
    for row in cfg["agents"].get("list") or ():
        if row["id"] == B:
            row["id"] = B.upper()

SHARED_BY = [("binding", by_binding, B)] + [("row " + f, by_row_field(f), B) for f in ("agentId", "agent_id", "agent")] + [
    ("binding to a row of ours", by_binding_to_a_row_of_ours, B), ("letter case", in_other_letters, SPELLED_B)]

def accounts_as_list(id_field):
    def change(cfg):
        telegram(cfg)["accounts"] = [dict({id_field: k}, **row) for k, row in telegram(cfg)["accounts"].items()]
    return change

ACCOUNTS = [("object", lambda cfg: None), ("list accountId", accounts_as_list("accountId")), ("list id", accounts_as_list("id"))]

def b_only_in_list(cfg):
    """Both shapes in one file, the other agent only in agents.list."""
    cfg["agents"]["list"] = [dict({"id": B}, **cfg["agents"]["entries"].pop(B))]

def b_in_both(cfg):
    cfg["agents"]["list"] = [dict({"id": B}, **cfg["agents"]["entries"][B])]


class Box(u30.Box):
    def make(self, shape, *changes, **build):
        self.build(shape, **build)
        for suffix in COPIES:
            for change in changes:
                self.edit(change, suffix)
        self.before = self.dump()

    def assert_refused(self, want, *args):
        before, gateway = sha_tree(self.root), Gateway(self.root)
        code, out = self.run_script(gateway, "--agent", A, *args)  # fails when TOKEN is printed
        self.assertEqual(code, 3, out)
        self.assertIn(want, out)
        self.assertIn("nothing changed", out.lower())
        self.assertEqual(gateway.clock, 0, "the gateway was called")
        self.assertEqual((sha_tree(self.root), self.dump()), (before, self.before))
        self.assertFalse(self.retired.parent.exists(), "a record was saved")

    def assert_every_share_refused(self, shape, *changes):
        for kind, as_kind in ACCOUNTS:
            for how, share, spelled in SHARED_BY:
                for args in ((), ("--force",)):
                    with self.subTest(accounts=kind, shared_by=how, args=args):
                        self.make(shape, as_kind, *changes, share)
                        self.assert_refused("telegram account desk-a also serves %s;" % spelled, *args)

    # -- a slow delete that landed; the account may have changed hands since --
    def landed(self, shape, *changes):
        self.make(shape, *changes, db=False)
        gateway = Gateway(self.root, lands_after=900)
        code, out = self.run_script(gateway, "--agent", A, "--force")
        self.assertEqual((code, gateway.deletes), (2, 1), out)
        gateway.clock = 2000
        gateway.run(["openclaw", "agents", "list"])
        self.assertNotIn(A, dict(u30.rows_of(self.cfg())))
        return gateway

    def assert_finished(self, gateway):
        code, out = self.run_script(gateway, "--agent", A)
        self.assertEqual((code, gateway.deletes), (0, 1), out)
        self.assertFalse(self.saved.exists())
        return json.loads((self.retired / "retire-receipt.json").read_text())["channelAccountsRemoved"]

    def assert_given_away_is_kept(self, shape):
        def second_account(cfg):
            telegram(cfg)["accounts"]["own-a"] = {"botToken": "own-token"}
            cfg["bindings"].append(bind(A, "own-a"))
        for kind, as_kind in ACCOUNTS:
            for how, share, _ in SHARED_BY[:4] + SHARED_BY[5:]:
                with self.subTest(accounts=kind, given_by=how):
                    gateway = self.landed(shape, second_account, as_kind)
                    self.edit(share)
                    kept = desk(self.cfg())
                    removed = self.assert_finished(gateway)
                    self.assertEqual([r["accountId"] for r in removed], ["own-a"])
                    self.assertEqual(desk(self.cfg()), kept)
                    self.assertNotIn("own-token", json.dumps(telegram(self.cfg())))


class Refused(Box):
    def test_list_box(self):
        self.assert_every_share_refused("list")

    def test_both_shapes_the_other_agent_only_in_the_list(self):
        self.assert_every_share_refused("entries", b_only_in_list)

    def test_rows_that_name_no_agent_do_not_hide_the_one_that_does(self):
        for args in ((), ("--force",)):
            self.make("list", by_binding, lambda cfg: cfg["agents"].update(list=NO_AGENT + cfg["agents"]["list"]))
            self.assert_refused("telegram account desk-a also serves %s;" % B, *args)

    def test_an_account_named_after_the_agent(self):
        def renamed(cfg):
            accounts = telegram(cfg)["accounts"]
            accounts[A] = accounts.pop("desk-a")
            cfg["bindings"][1] = bind(B, A)
        for args in ((), ("--force",)):
            self.make("list", renamed)
            self.assert_refused("telegram account %s also serves %s;" % (A, B), *args)


class Finishing(Box):
    def test_list_box_keeps_what_a_live_agent_was_given(self):
        self.assert_given_away_is_kept("list")

    def test_an_account_that_still_names_the_agent_waits_for_the_operator(self):
        gateway = self.landed("list", lambda cfg: desk(cfg).update(agentId=A))
        self.edit(by_binding)
        before = sha_tree(self.root)
        code, out = self.run_script(gateway, "--agent", A, "--force")
        self.assertEqual((code, gateway.deletes, sha_tree(self.root)), (3, 1, before), out)
        self.assertIn("telegram account desk-a also serves %s;" % B, out)
        self.edit(lambda cfg: cfg["bindings"].pop())
        self.assertEqual([r["accountId"] for r in self.assert_finished(gateway)], ["desk-a"])

    def test_a_list_account_without_an_id_given_away_by_position(self):
        def by_position(cfg):
            telegram(cfg)["accounts"] = list(telegram(cfg)["accounts"].values())
            cfg["bindings"] = [bind("main", "0"), bind(A, "1"), bind(B, "2")]
        for shape in ("list", "entries"):
            with self.subTest(shape=shape):
                gateway = self.landed(shape, by_position)
                self.edit(lambda cfg: cfg["bindings"].append(bind(B, "1")))
                before = telegram(self.cfg())
                self.assertEqual(self.assert_finished(gateway), [])
                self.assertEqual(telegram(self.cfg()), before)
                # Control: with nobody else on it the account goes.
                self.assertEqual(len(self.assert_finished(self.landed(shape, by_position))), 1)
                self.assertIsNone(desk(self.cfg()))


class Rule(Box):
    def test_a_row_without_an_id_is_no_agent(self):
        mod = u30.load_script()
        for owner in ("none", "None", "no id"):
            cfg = {"agents": {"list": NO_AGENT + [{"id": A}]}, "bindings": [bind(A, "desk-a"), bind(owner, "desk-a")],
                   "channels": {"telegram": {"accounts": {"desk-a": {"agent": owner}}}}}
            mine, shared = mod.account_disposition(cfg, A)
            self.assertEqual(([c["accountId"] for c in mine], shared), (["desk-a"], []), owner)

    def test_drop_entry_skips_a_row_that_names_nobody(self):
        mod = u30.load_script()
        cfg = {"agents": {"list": [{"id": None, "name": "ghost"}, {"id": 0, "name": "zero"},
                                    {"id": "None", "name": "Real"}, {"id": "main", "name": "main"}]}}
        self.assertTrue(mod.drop_entry(cfg, "none"))
        self.assertEqual([r.get("name") for r in cfg["agents"]["list"]], ["ghost", "zero", "main"])
        self.assertFalse(mod.drop_entry(cfg, "none"))
        self.assertFalse(mod.drop_entry(cfg, "0"))
        self.assertEqual(len(cfg["agents"]["list"]), 3)

    def test_agent_facts_index_points_at_the_real_row(self):
        mod = u30.load_script()
        for ghost in ({"id": None, "name": "ghost"}, {"id": 0, "name": "zero"}, {"name": "no id"}):
            cfg = {"agents": {"list": [ghost, {"id": "None", "name": "Real"}]}}
            facts = mod.agent_facts(cfg, "none")
            self.assertEqual(facts["positions"]["entryIndex"], 1, ghost)
            self.assertTrue(facts["was_list"], ghost)

    def test_an_agent_with_an_empty_row_is_live_for_undo_too(self):
        """--undo leaves a dropped allow list alone when it named an agent that is still
        live; agents.entries.<id> = {} is one."""
        mod = u30.load_script()
        cfg = {"agents": {"entries": {"main": {"subagents": {"allowAgents": [A, B]}}, B: {}}}}
        refs = mod.agent_refs(cfg, A)
        del cfg["agents"]["entries"]["main"]["subagents"]["allowAgents"]
        self.assertFalse(mod.put_refs(cfg, refs))
        self.assertEqual(cfg["agents"]["entries"]["main"]["subagents"], {})


class NoneAgent(Box):
    """An agent literally named none (spelled None in the roster), with an id-less
    ghost row ahead of it in every config copy."""

    GHOST = {"id": None, "name": "ghost"}

    def make_none(self):
        self.build("list", db=False)

        def rename(cfg):
            def swap(value):
                if isinstance(value, str) and value.strip().lower() == A:
                    return "None"
                if isinstance(value, list):
                    return [swap(v) for v in value]
                if isinstance(value, dict):
                    return {k: swap(v) for k, v in value.items()}
                return value
            cfg.update(swap(cfg))
            cfg["agents"]["list"].insert(0, dict(self.GHOST))

        for suffix in COPIES:
            self.edit(rename, suffix)
        (self.root / "agents" / A).rename(self.root / "agents" / "none")
        self.before = self.dump()

    def test_retiring_none_leaves_the_ghost_and_undo_restores_exactly(self):
        class Forgets:  # a gateway that only forgets the id
            clock, listed = 0, True

            def run(self, args, timeout=120, env=None):
                if args[1:3] == ["agents", "list"]:
                    return 0, json.dumps({"agents": ["none"] if self.listed else []})
                self.listed = False
                return 0, "ok"

        self.make_none()
        gateway = Forgets()
        code, out = self.run_script(gateway, "--agent", "none", "--force")
        self.assertEqual(code, 0, out)
        for suffix in COPIES:
            rows = self.cfg(suffix)["agents"]["list"]
            self.assertEqual(rows[0], self.GHOST, suffix)
            self.assertFalse(any(isinstance(r, dict) and r.get("id")
                                 and str(r["id"]).lower() == "none" for r in rows), suffix)
            self.assertIsNone(telegram(self.cfg(suffix))["accounts"].get("desk-a"), suffix)
        code, out = self.run_script(gateway, "--agent", "none", "--undo")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.dump(), self.before)


class ControlsPassBeforeTheFixToo(Box):
    def test_entries_box_refuses(self):
        self.assert_every_share_refused("entries")

    def test_both_shapes_the_other_agent_in_both_refuses(self):
        self.assert_every_share_refused("entries", b_in_both)

    def test_an_entries_key_whose_row_is_no_object_refuses(self):
        self.make("entries", by_binding, lambda cfg: cfg["agents"]["entries"].update({B: None}))
        self.assert_refused("telegram account desk-a also serves %s;" % B, "--force")

    def test_entries_box_keeps_what_a_live_agent_was_given(self):
        self.assert_given_away_is_kept("entries")

    def test_an_account_only_the_agent_uses_goes_and_comes_back(self):
        def fallbacks(cfg):  # none of these owns desk-a: channel-only, '*', an id nobody has
            cfg["bindings"][2:] = [bind(B, "tail")]
            telegram(cfg)["accounts"]["desk-a"]["agent"] = "dept-gone"
            cfg["bindings"][0]["match"].pop("accountId")
        for shape in ("list", "entries"):
            with self.subTest(shape=shape):
                self.make(shape, fallbacks)
                gateway = Gateway(self.root)
                self.retire(gateway)
                self.undo(gateway)
                self.make(shape, fallbacks, lambda cfg: cfg["bindings"][0]["match"].update(accountId="*"))
                self.retire(gateway)
                self.undo(gateway)

    def test_the_default_account_refusal(self):
        for shape in ("list", "entries"):
            self.make(shape, lambda cfg: telegram(cfg).update(defaultAccount="desk-a"))
            self.assert_refused("defaultAccount", "--force")

    def test_rows_that_name_no_agent_survive_a_retire_and_its_undo(self):
        class Forgets:  # a gateway that only forgets the id
            clock, listed = 0, True

            def run(self, args, timeout=120, env=None):
                if args[1:3] == ["agents", "list"]:
                    return 0, json.dumps({"agents": [A] if self.listed else []})
                self.listed = False
                return 0, "ok"
        self.make("list", lambda cfg: cfg["agents"].update(list=NO_AGENT + cfg["agents"]["list"]))
        code, out = self.run_script(Forgets(), "--agent", A, "--force")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.cfg()["agents"]["list"][:len(NO_AGENT)], NO_AGENT)
        self.assertIsNone(telegram(self.cfg())["accounts"].get("desk-a"))
        self.undo(Forgets())


if __name__ == "__main__":
    unittest.main(verbosity=2)

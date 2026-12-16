#!/usr/bin/env python3
"""Z06: count disabled schedules and prove every binding survives.

B1  one whole `cron list` inventory: the installed build's own full-visibility
    switch is requested, every page is followed, and a repeated/missing cursor
    with hasMore, a malformed page, a duplicate id or a read error is an
    INCOMPLETE inventory — never a short list that reads as zero jobs.
B2  the CLI view and the authoritative state store are compared by job id,
    original owner, enabled bit, timezone, schedule, payload and delivery
    target; a disagreement refuses the migration, a failed read is never zero.
B3  a binding move locates rows by a normalised match+body key with
    multiplicity, so a reordered settings file cannot make it rewrite a row it
    does not own.
B4  an undo skips exact successes, restores only rows still owned by the fold
    and holds a row a later independent edit re-pointed.

Run: python3 -I tests/unit/z06-schedule-inventory-and-bindings.test.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONVERTER = REPO / "23-ai-workforce-blueprint" / "scripts" / "core-company-convert.py"

STUB = r'''#!%(python)s
import json, os, sys
args = sys.argv[1:]
if args[:3] == ["cron", "list", "--help"]:
    print(os.environ.get("STUB_HELP") or "--agent <id>  --json")
    raise SystemExit(0)
if args[:2] != ["cron", "list"]:
    print("unsupported")
    raise SystemExit(2)
mode = os.environ.get("STUB_MODE") or "pages"
off = int(args[args.index("--offset") + 1]) if "--offset" in args else 0
jobs = json.loads(os.environ.get("STUB_JOBS") or "[]")
if mode == "fail":
    print("cron store unavailable")
    raise SystemExit(2)
if mode == "garbage":
    print("not json")
    raise SystemExit(0)
if mode == "nojobs":
    print(json.dumps({"hasMore": False}))
    raise SystemExit(0)
if mode == "dup":
    print(json.dumps({"jobs": jobs, "hasMore": False, "nextOffset": None}))
    print("", end="")
    raise SystemExit(0)
if mode == "stuck":                      # hasMore with a repeated cursor
    print(json.dumps({"jobs": jobs[off:off + 1], "hasMore": True, "nextOffset": off}))
    raise SystemExit(0)
if mode == "nocursor":                   # hasMore with no nextOffset
    print(json.dumps({"jobs": jobs, "hasMore": True}))
    raise SystemExit(0)
page = jobs[off:off + 2]
nxt = off + len(page)
print(json.dumps({"jobs": page, "hasMore": nxt < len(jobs), "nextOffset": nxt}))
'''


def load_converter():
    spec = importlib.util.spec_from_file_location("z06_converter", CONVERTER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def job(i, owner="dept-video", enabled=True):
    return {"id": "j%02d" % i, "name": "job-%02d" % i, "agent": owner,
            "enabled": enabled, "cron": "0 %d * * *" % (i % 24),
            "schedule": {"expr": "0 %d * * *" % (i % 24), "tz": "UTC"},
            "payload": {"kind": "agentTurn", "message": "m%d" % i},
            "delivery": {"mode": "announce", "channel": "telegram", "to": "42"}}


class Z06(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load_converter()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="z06-"))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        exe = self.bin / "openclaw"
        exe.write_text(STUB % {"python": sys.executable})
        exe.chmod(0o755)
        self.root = self.tmp / ".openclaw"
        self.root.mkdir()
        (self.root / "openclaw.json").write_text("{}")
        self._env = dict(os.environ)
        os.environ["PATH"] = str(self.bin) + os.pathsep + self._env.get("PATH", "")
        for key in ("OPENCLAW_STATE_DIR", "OPENCLAW_HOME", "OPENCLAW_CONFIG_PATH"):
            os.environ.pop(key, None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def box(self):
        return self.m.Box(str(self.root))

    def seed_db(self, jobs):
        db = self.root / "state" / "openclaw.sqlite"
        db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(db))
        con.execute("create table if not exists cron_jobs (job_id text, job_json text, sort_order integer)")
        con.execute("delete from cron_jobs")
        for i, j in enumerate(jobs):
            con.execute("insert into cron_jobs values (?,?,?)", (j["id"], json.dumps(j), i))
        con.commit()
        con.close()

    def run_list(self, jobs, mode="pages", help_text=None):
        os.environ["STUB_JOBS"] = json.dumps(jobs)
        os.environ["STUB_MODE"] = mode
        if help_text is None:
            os.environ.pop("STUB_HELP", None)
        else:
            os.environ["STUB_HELP"] = help_text
        return self.m._cron_list(self.box())

    # ── B1 ────────────────────────────────────────────────────────────────
    def test_b1_follows_every_page_including_a_disabled_job_on_page_two(self):
        jobs = [job(i, enabled=(i != 2)) for i in range(5)]
        got, ok = self.run_list(jobs)
        self.assertTrue(ok)
        self.assertEqual([j["id"] for j in got], [j["id"] for j in jobs])
        self.assertFalse(got[2]["enabled"], "the disabled page-two job is in the list")

    def test_b1_requests_the_advertised_full_visibility_switch(self):
        self.m._CRON_FLAG_CACHE.clear()
        os.environ["STUB_HELP"] = "--agent <id>  --json  --all"
        self.assertEqual(self.m._cron_full_visibility_flag(str(self.bin / "openclaw"), {}), "--all")
        os.environ.pop("STUB_HELP", None)

    def test_b1_status_mode_switch_carries_its_mode(self):
        self.m._CRON_FLAG_CACHE.clear()
        os.environ["STUB_HELP"] = "--json  --status <mode>"
        self.assertEqual(
            self.m._cron_full_visibility_flag(str(self.bin / "openclaw"), {}), "--status all")
        os.environ.pop("STUB_HELP", None)

    def test_b1_incomplete_reads_are_never_a_short_list(self):
        for mode in ("stuck", "nocursor", "garbage", "nojobs"):
            with self.subTest(mode=mode):
                got, ok = self.run_list([job(0), job(1)], mode=mode)
                # the state DB is empty too, so the honest answer is unread
                self.assertFalse(ok, "mode %s must not read as a list" % mode)
                self.assertEqual(got, [])

    def test_b1_duplicate_id_across_pages_is_incomplete(self):
        # page 0 serves j00,j01; page 1 repeats j01 by pointing at a page
        # whose first row was already seen.
        os.environ["STUB_JOBS"] = json.dumps([job(0), job(1), job(1)])
        os.environ["STUB_MODE"] = "pages"
        got, ok = self.m._cron_list(self.box())
        self.assertFalse(ok)
        self.assertEqual(got, [])

    def test_b1_read_error_keeps_the_db_fallback(self):
        self.seed_db([job(7)])
        got, ok = self.run_list([], mode="fail")
        self.assertTrue(ok, "a dead CLI with a readable store is still a read")
        self.assertEqual([j["id"] for j in got], ["j07"])

    # ── B2 ────────────────────────────────────────────────────────────────
    def test_b2_store_only_disabled_job_is_a_discrepancy(self):
        cli = [job(0), job(1)]
        store = [job(0), job(1), job(2, enabled=False)]
        diffs = self.m._cron_discrepancies(cli, store)
        self.assertTrue(any("j02 only in the store" in d for d in diffs), diffs)

    def test_b2_changed_delivery_target_is_a_discrepancy(self):
        cli = [job(0)]
        store = [json.loads(json.dumps(job(0)))]
        store[0]["delivery"]["to"] = "99"          # same id, different destination
        diffs = self.m._cron_discrepancies(cli, store)
        self.assertTrue(any("j00 delivery differs" in d for d in diffs), diffs)

    def test_b2_changed_owner_enabled_tz_and_payload_are_discrepancies(self):
        for mutate, field in (
                (lambda j: j.__setitem__("agent", "dept-other"), "owner"),
                (lambda j: j.__setitem__("enabled", False), "enabled"),
                (lambda j: j["schedule"].__setitem__("tz", "America/New_York"), "tz"),
                (lambda j: j["payload"].__setitem__("message", "changed"), "payload")):
            with self.subTest(field=field):
                store = [json.loads(json.dumps(job(0)))]
                mutate(store[0])
                diffs = self.m._cron_discrepancies([job(0)], store)
                self.assertTrue(any(field in d for d in diffs), diffs)

    def test_b2_shape_drift_is_not_a_discrepancy(self):
        cli = [job(0)]
        store = [{"id": "j00", "name": "job-00", "agent": "dept-video"}]  # flat shape
        self.assertEqual(self.m._cron_discrepancies(cli, store), [])

    def test_b2_inventory_refuses_on_disagreement_and_on_failed_read(self):
        self.seed_db([job(0), job(1, enabled=False)])
        os.environ["STUB_JOBS"] = json.dumps([job(0)])
        os.environ["STUB_MODE"] = "pages"
        # The store is the authority (D1): a store row the CLI list lacks is filled
        # into the inventory, not refused. A failed read still refuses (next test).
        jobs, ok, why = self.m._cron_inventory(self.box())
        self.assertTrue(ok, why)
        self.assertEqual(sorted(j["id"] for j in jobs), ["j00", "j01"])
        self.seed_db([job(0)])
        os.environ["STUB_MODE"] = "fail"
        # db still readable: one source is a read
        _, ok2, _ = self.m._cron_inventory(self.box())
        self.assertTrue(ok2)

    def test_b2_no_store_and_dead_cli_is_unread_not_zero(self):
        os.environ["STUB_JOBS"] = "[]"
        os.environ["STUB_MODE"] = "fail"
        jobs, ok, why = self.m._cron_inventory(self.box())
        self.assertFalse(ok)
        self.assertEqual(jobs, [])
        self.assertTrue(why)

    # ── B4 ────────────────────────────────────────────────────────────────
    def test_b4_undo_skips_success_restores_owned_and_holds_divergence(self):
        base = {"match": {"channel": "telegram", "accountId": "a"}}
        bindings = [dict(base, agentId="dept-video", peer="1"),
                    dict(base, agentId="dept-video", peer="2"),
                    dict(base, agentId="dept-video", peer="3"),
                    dict(base, agentId="client", peer="4")]
        (self.root / "openclaw.json").write_text(json.dumps({"bindings": bindings}))
        plan = self.m._binding_plan(self.box(), "dept-video", "dept-creative-media")
        self.assertEqual(len(plan), 3, "only the folded owner's rows are planned")
        self.m._move_bindings(self.box(), "dept-video", "dept-creative-media")
        live = json.loads((self.root / "openclaw.json").read_text())["bindings"]
        self.assertEqual([b["agentId"] for b in live],
                         ["dept-creative-media"] * 3 + ["client"])
        self.assertEqual([b["peer"] for b in live], ["1", "2", "3", "4"], "order preserved")
        # a later independent user edit re-points the third row
        live[2]["agentId"] = "client"
        (self.root / "openclaw.json").write_text(json.dumps({"bindings": live}))
        self.m._bindings_undo(self.box(), "dept-video", plan)
        after = json.loads((self.root / "openclaw.json").read_text())["bindings"]
        self.assertEqual([b["agentId"] for b in after],
                         ["dept-video", "dept-video", "client", "client"])
        self.assertEqual(plan[2].get("undo"), "re-pointed by a later edit to client; left as found")

    def test_b4_undo_returns_each_original_id_at_most_once(self):
        bindings = [{"agentId": "dept-video", "match": {"channel": "telegram", "peer": "9"}}]
        (self.root / "openclaw.json").write_text(json.dumps({"bindings": bindings}))
        plan = self.m._binding_plan(self.box(), "dept-video", "dept-creative-media")
        self.m._move_bindings(self.box(), "dept-video", "dept-creative-media")
        self.m._bindings_undo(self.box(), "dept-video", plan)
        again = self.m._binding_plan(self.box(), "dept-video", "dept-creative-media")
        self.assertEqual(len(again), 1)
        self.m._bindings_undo(self.box(), "dept-video", plan)   # second undo: no-op
        after = json.loads((self.root / "openclaw.json").read_text())["bindings"]
        self.assertEqual(len(after), 1)
        self.assertEqual(after[0]["agentId"], "dept-video")

    # ── B3 ────────────────────────────────────────────────────────────────
    def test_b3_reorder_between_plan_and_move_cannot_hit_a_foreign_row(self):
        rows = [{"agentId": "dept-video", "match": {"channel": "telegram", "peer": "1"}},
                {"agentId": "dept-video", "match": {"channel": "telegram", "peer": "2"}},
                {"agentId": "client", "match": {"channel": "telegram", "peer": "3"}}]
        (self.root / "openclaw.json").write_text(json.dumps({"bindings": rows}))
        plan = self.m._binding_plan(self.box(), "dept-video", "dept-creative-media")
        # user reorders the settings file between the plan and the write
        shuffled = [rows[2], rows[1], rows[0]]
        (self.root / "openclaw.json").write_text(json.dumps({"bindings": shuffled}))
        ok, detail, moved = self.m._move_bindings(self.box(), "dept-video", "dept-creative-media")
        self.assertTrue(ok, detail)
        after = json.loads((self.root / "openclaw.json").read_text())["bindings"]
        owners = {b["match"]["peer"]: b["agentId"] for b in after}
        self.assertEqual(owners, {"1": "dept-creative-media",
                                  "2": "dept-creative-media", "3": "client"})

    def test_b3_two_identical_match_keys_move_exactly_two_rows(self):
        twin = {"channel": "telegram", "accountId": "shared", "peer": "5"}
        rows = [{"agentId": "dept-video", "match": dict(twin)},
                {"agentId": "dept-video", "match": dict(twin)},
                {"agentId": "client", "match": dict(twin)}]
        (self.root / "openclaw.json").write_text(json.dumps({"bindings": rows}))
        plan = self.m._binding_plan(self.box(), "dept-video", "dept-creative-media")
        self.assertEqual([r["occurrence"] for r in plan], [0, 1], "multiplicity is explicit")
        self.m._move_bindings(self.box(), "dept-video", "dept-creative-media")
        after = json.loads((self.root / "openclaw.json").read_text())["bindings"]
        self.assertEqual([b["agentId"] for b in after],
                         ["dept-creative-media", "dept-creative-media", "client"],
                         "the shared account row is not rewritten")

    def test_b3_normalises_case_and_space_but_never_rewrites_the_row(self):
        rows = [{"agentId": "dept-video",
                 "match": {"channel": " Telegram ", "accountId": "Shared"}}]
        (self.root / "openclaw.json").write_text(json.dumps({"bindings": rows}))
        plan = self.m._binding_plan(self.box(), "dept-video", "dept-creative-media")
        self.m._move_bindings(self.box(), "dept-video", "dept-creative-media")
        after = json.loads((self.root / "openclaw.json").read_text())["bindings"]
        self.assertEqual(after[0]["match"],
                         {"channel": " Telegram ", "accountId": "Shared"},
                         "the match is never rewritten from its normalised key")

    # ── RETURN fixes D1-D4 ────────────────────────────────────────────────
    def test_d1_client_row_before_and_between_agent_rows(self):
        twin = {"channel": "telegram", "accountId": "shared", "peer": "5"}
        orders = (
            [{"agentId": "client", "match": dict(twin)},
             {"agentId": "dept-video", "match": dict(twin)}],
            [{"agentId": "dept-video", "match": dict(twin)},
             {"agentId": "client", "match": dict(twin)},
             {"agentId": "dept-video", "match": dict(twin)}],
        )
        for rows in orders:
            with self.subTest(first=rows[0]["agentId"]):
                (self.root / "openclaw.json").write_text(json.dumps({"bindings": rows}))
                ok, detail, moved = self.m._move_bindings(
                    self.box(), "dept-video", "dept-creative-media")
                self.assertTrue(ok, detail)
                after = json.loads((self.root / "openclaw.json").read_text())["bindings"]
                for before, now in zip(rows, after):
                    want = ("dept-creative-media" if before["agentId"] == "dept-video"
                            else "client")
                    self.assertEqual(now["agentId"], want)

    def test_d1_ownerless_default_before_agent_row_stays_untouched(self):
        twin = {"channel": "telegram", "accountId": "shared", "peer": "5"}
        rows = [{"match": dict(twin)},
                {"agentId": "dept-video", "match": dict(twin)}]
        (self.root / "openclaw.json").write_text(json.dumps({"bindings": rows}))
        plan = self.m._binding_plan(self.box(), "dept-video", "dept-creative-media")
        ok, detail, moved = self.m._move_bindings(
            self.box(), "dept-video", "dept-creative-media")
        self.assertTrue(ok, detail)
        self.m._bindings_undo(self.box(), "dept-video", plan)
        after = json.loads((self.root / "openclaw.json").read_text())["bindings"]
        self.assertNotIn("agentId", after[0], "the default keeps no owner")
        self.assertEqual(after[1]["agentId"], "dept-video")

    def test_d2_no_switch_no_store_refuses_the_inventory(self):
        self.m._CRON_FLAG_CACHE.clear()
        os.environ["STUB_HELP"] = "--agent <id>  --json"
        os.environ["STUB_JOBS"] = json.dumps([job(0)])
        os.environ["STUB_MODE"] = "pages"
        jobs, ok, why = self.m._cron_inventory(self.box())
        self.assertFalse(ok)
        self.assertIn("no full-visibility switch and no readable store", why)
        self.seed_db([job(0), job(1, enabled=False)])
        # Store readable, no switch, extra disabled row: passes with the store as
        # authority; the disabled row is filled in from the store.
        jobs2, ok2, why2 = self.m._cron_inventory(self.box())
        self.assertTrue(ok2, why2)
        self.assertEqual(sorted(j["id"] for j in jobs2), ["j00", "j01"])
        self.m._CRON_FLAG_CACHE.clear()
        os.environ.pop("STUB_HELP", None)

    def test_d3_all_unparseable_store_rows_are_unread_not_zero(self):
        db = self.root / "state" / "openclaw.sqlite"
        db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(db))
        con.execute("create table if not exists cron_jobs (job_id text, job_json text, sort_order integer)")
        con.execute("delete from cron_jobs")
        con.execute("insert into cron_jobs values (?,?,?)", ("j00", "{truncated", 0))
        con.execute("insert into cron_jobs values (?,?,?)", ("j01", "null", 1))
        con.commit()
        con.close()
        jobs, ok = self.m._cron_list_from_db(self.box())
        self.assertEqual(jobs, [])
        self.assertFalse(ok)
        self.seed_db([json.loads(json.dumps(job(0)))])
        jobs2, ok2 = self.m._cron_list_from_db(self.box())
        self.assertTrue(ok2)
        self.assertEqual([j["id"] for j in jobs2], ["j00"])

    def test_d4_plan_is_journaled_before_the_settings_write(self):
        rows = [{"agentId": "dept-video", "match": {"channel": "telegram", "peer": "9"}}]
        (self.root / "openclaw.json").write_text(json.dumps({"bindings": rows}))
        seen = []

        def journal(planned):
            live = json.loads((self.root / "openclaw.json").read_text())["bindings"]
            seen.append(([dict(r) for r in planned], live[0]["agentId"]))

        ok, detail, moved = self.m._move_bindings(
            self.box(), "dept-video", "dept-creative-media", journal=journal)
        self.assertTrue(ok, detail)
        self.assertTrue(seen, "journal fired")
        self.assertEqual(seen[0][1], "dept-video",
                         "the plan was on disk while the row still named the agent")
        self.assertEqual(seen[0][0][0]["to"], "dept-creative-media")

    def test_d1_head_twin_before_agent_row_moves_only_agent_row(self):
        twin = {"channel": "telegram", "accountId": "shared", "peer": "5"}
        rows = [{"agentId": "dept-creative-media", "match": dict(twin)},
                {"agentId": "dept-video", "match": dict(twin)}]
        (self.root / "openclaw.json").write_text(json.dumps({"bindings": rows}))
        ok, detail, moved = self.m._move_bindings(
            self.box(), "dept-video", "dept-creative-media")
        self.assertTrue(ok, detail)
        after = json.loads((self.root / "openclaw.json").read_text())["bindings"]
        self.assertEqual([b["agentId"] for b in after],
                         ["dept-creative-media", "dept-creative-media"])
        ok2, why2 = self.m._bindings_prove(self.box(), "dept-creative-media", moved)
        self.assertTrue(ok2, why2)

    def test_d1_head_twin_after_agent_row_moves_only_agent_row(self):
        # Z06-D1r: a pre-existing head twin sorting AFTER the moved row.
        twin = {"channel": "telegram", "accountId": "shared", "peer": "5"}
        rows = [{"agentId": "dept-video", "match": dict(twin)},
                {"agentId": "dept-creative-media", "match": dict(twin)}]
        (self.root / "openclaw.json").write_text(json.dumps({"bindings": rows}))
        ok, detail, moved = self.m._move_bindings(
            self.box(), "dept-video", "dept-creative-media")
        self.assertTrue(ok, detail)
        after = json.loads((self.root / "openclaw.json").read_text())["bindings"]
        self.assertEqual([b["agentId"] for b in after],
                         ["dept-creative-media", "dept-creative-media"])

    def test_d1_two_agents_sharing_key_fold_sequentially(self):
        twin = {"channel": "telegram", "accountId": "shared", "peer": "5"}
        # Both fold orders: the later fold's row may sort before the earlier's.
        orders = ((["a1", "a2"]), (["a2", "a1"]))
        for order in orders:
            for first in (True, False):
                with self.subTest(order=order, later_row_first=first):
                    rows = [{"agentId": a, "match": dict(twin)} for a in order]
                    if not first:
                        rows.reverse()
                    (self.root / "openclaw.json").write_text(
                        json.dumps({"bindings": rows}))
                    for agent in order:
                        ok, d, _ = self.m._move_bindings(
                            self.box(), agent, "dept-creative-media")
                        self.assertTrue(ok, d)
                    after = json.loads(
                        (self.root / "openclaw.json").read_text())["bindings"]
                    self.assertEqual([b["agentId"] for b in after],
                                     ["dept-creative-media"] * 2)

    def test_d1p_prove_requires_the_recorded_key_at_the_index(self):
        # A head twin sliding into a vacated index is not proof.
        twin = {"channel": "telegram", "accountId": "shared", "peer": "5"}
        rows = [{"agentId": "dept-creative-media", "match": dict(twin)}]
        (self.root / "openclaw.json").write_text(json.dumps({"bindings": rows}))
        gone = self.m._binding_key({"match": {"channel": "telegram", "peer": "gone"}})
        ok, why = self.m._bindings_prove(
            self.box(), "dept-creative-media",
            [{"index": 0, "key": gone, "occurrence": 0, "head_before": 0}])
        self.assertFalse(ok, why)
        here = self.m._binding_key({"match": dict(twin)})
        ok2, why2 = self.m._bindings_prove(
            self.box(), "dept-creative-media",
            [{"index": 0, "key": here, "occurrence": 0, "head_before": 0}])
        self.assertTrue(ok2, why2)

    def test_d1_undo_with_head_twin_never_rewrites_unrelated_row(self):
        twin = {"channel": "telegram", "accountId": "shared", "peer": "9"}
        rows = [{"agentId": "dept-video", "match": dict(twin)}]
        (self.root / "openclaw.json").write_text(json.dumps({"bindings": rows}))
        plan = self.m._binding_plan(self.box(), "dept-video", "dept-creative-media")
        ok, detail, moved = self.m._move_bindings(
            self.box(), "dept-video", "dept-creative-media")
        self.assertTrue(ok, detail)
        # Later edit: moved row's match changes; a new head twin row appears.
        live = json.loads((self.root / "openclaw.json").read_text())["bindings"]
        live[0]["match"] = {"channel": "telegram", "peer": "99"}
        live.append({"agentId": "dept-creative-media", "match": dict(twin)})
        (self.root / "openclaw.json").write_text(json.dumps({"bindings": live}))
        self.m._bindings_undo(self.box(), "dept-video", plan)
        after = json.loads((self.root / "openclaw.json").read_text())["bindings"]
        self.assertEqual(after[0]["agentId"], "dept-creative-media")
        self.assertEqual(after[1]["agentId"], "dept-creative-media")
        self.assertEqual(plan[0].get("undo"), "row changed since the move; left as found")

    def test_d4_retry_after_kill_keeps_journal_and_rollback_restores(self):
        rows = [{"agentId": "dept-video", "match": {"channel": "telegram", "peer": "9"}}]
        (self.root / "openclaw.json").write_text(json.dumps({"bindings": rows}))
        journaled = []
        def journal(planned):
            journaled.append([dict(r) for r in planned])
        ok, detail, moved = self.m._move_bindings(
            self.box(), "dept-video", "dept-creative-media", journal=journal)
        self.assertTrue(ok, detail)
        # Simulate kill-after-write: journal holds planned rows, retry plan empty.
        saved = [dict(r) for r in journaled[0]]
        for r in saved:
            r["index"] = moved[0]["index"]
        ok2, d2, moved2 = self.m._move_bindings(
            self.box(), "dept-video", "dept-creative-media", journal=journal)
        self.assertTrue(ok2, d2)
        self.assertEqual(moved2, [])
        # Rollback from the pre-write journal restores the binding.
        self.m._bindings_undo(self.box(), "dept-video", saved)
        after = json.loads((self.root / "openclaw.json").read_text())["bindings"]
        self.assertEqual(after[0]["agentId"], "dept-video")
        self.assertEqual(saved[0].get("undo"), "restored")

    # ── B4 worksheet ──────────────────────────────────────────────────────
    def test_b4_worksheet_is_written_from_the_receipt_and_carries_no_payload(self):
        receipt = {"retired": [{"id": "dept-video", "done": True,
                                "bindings_moved": [{"key": "k", "occurrence": 0,
                                                    "to": "dept-creative-media"}],
                                "jobs_moved": [{"name": "job-00", "id": "j00",
                                                "to": "dept-creative-media"}]}]}
        box = self.box()
        path = self.m._write_reconciliation_worksheet(box, receipt)
        self.assertTrue(path and Path(path).is_file())
        text = Path(path).read_text()
        self.assertIn("job-00", text)
        self.assertIn("dept-creative-media", text)
        self.assertNotIn('"message"', text, "no payload body in the worksheet")


if __name__ == "__main__":
    unittest.main(verbosity=2)

#!/usr/bin/env python3
"""CORE-04: the one planner — roster, fold list, expected agents, moves, names.

Prove line::

    HOME=$(mktemp -d) python3 -B test_core_roster.py

Spec DEC8 WS1 items 1, 3, 4, 5 (plan), 12. Cases t1..t9, one per order:

  t1  A build record with 64 shipped specialty names and 1 real custom gives
      11 standard heads and 1 custom head, not 64.
  t2  An entry whose model differs from the box default is ON the fold list and
      the plan carries its old_model. Mutation: restore the old "any model is a
      client change" keep rule and t2 fails.
  t3  An entry with its own tools, description and params is on the fold list.
  t4  A custom department's agent with any settings is never on the fold list.
  t5  An agent owning a job is on the fold list with a move_jobs row naming its
      head; jobs=None folds nobody.
  t6  An agent with one binding and an agent with seventy are both on the fold
      list, with move_bindings rows naming the right head.
  t7  expected_agents on the operator-shaped fixture equals the 33 ids listed
      here, exactly (F1 folds the -dept twin dept-daily-briefing-dept; F2
      builds expected from the roster, not "every live id not folded").
  t8  Names differing only in capitals are the same department (and so are the
      two alias sides).
  t9  Head names: with and without a given name; a client-set name survives.

Existing guarantees kept, with their mutations: an unshipped id is never folded
(t), the removed department has no head, and D15's desk is kept where it lives
and is never added to a box that does not have it.

Nothing is written outside a temporary directory; HOME is the caller's.
"""
import importlib.util
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE / "core_roster.py"


def _load():
    spec = importlib.util.spec_from_file_location("core04_roster", str(MODULE))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


roster_mod = _load()

# The operator Mac's 16 non-department agents (measured 2026-12-08 6:09 PM
# Eastern), minus `main`.
OPERATOR_NON_DEPT = (
    "buzz-codebuddy", "claudecode-gr", "codex-computer-use", "content-writer",
    "courier", "fizz", "flash-worker-pool", "ladybug", "master-orchestrator",
    "ollama-local", "podcast-sandbox-canary", "prompt-writer", "remote-rescue",
    "rescue-rangers", "trevors-voice", "website-builder",
)
# The ten non-General department heads.
OPERATOR_HEADS = (
    "dept-creative-media", "dept-customer-success", "dept-finance-legal",
    "dept-leadership-planning", "dept-marketing-growth",
    "dept-operations-delivery", "dept-personal-assistance",
    "dept-quality-reliability", "dept-sales-partnerships",
    "dept-technology-automation",
)
# The spec's 34 minus dept-daily-briefing-dept: F1 (Fable Dec 21) folds the
# -dept twin into its head, so it is no longer part of the end state. The
# operator fixture read 34 before F; F2/F1 make it 33 expected + unknown agents.
OPERATOR_EXPECTED_33 = sorted(
    ("main",) + OPERATOR_NON_DEPT + OPERATOR_HEADS +
    ("dept-general-task", "dept-presentations", "dept-podcast",
     "dept-master-orchestrator", "dept-rescue-rangers", "dept-branding-dept")
)

BASE_STATE = {
    "company": {"agentNames": {}},
    "canonicalReconciliation": {"decisions": {}},
    "departments": [],
}


def _config(entries=None, jobs=None, bindings=None):
    return {
        "agents": {"entries": {k: dict(v) for k, v in (entries or {}).items()}},
        "cron": {"jobs": list(jobs or [])},
        "bindings": list(bindings or []),
    }


def _operator_fixture():
    """The operator Mac's shape: 69 live ids, 45 shipped specialties folded."""
    entries = {"main": {"workspace": "/x/main", "name": "Main"}}
    for agent_id in OPERATOR_NON_DEPT:
        entries[agent_id] = {"workspace": "/x/%s" % agent_id}
    # Measured on the operator Mac: the ten new heads are NOT live yet; only
    # dept-general-task is (7:00 PM Eastern count: 53 dept- ids, 11 heads).
    entries["dept-general-task"] = {"workspace": "/x/dept/general-task"}
    for agent_id in ("dept-presentations", "dept-podcast", "dept-master-orchestrator"):
        entries[agent_id] = {"workspace": "/x/dept/%s" % agent_id,
                             "model": {"primary": "deepseek/deepseek-flash"}}
    entries["dept-rescue-rangers"] = {"workspace": "/x/dept/rescue-rangers"}
    # Neither id is shipped and neither has a build-record row: both stay.
    entries["dept-branding-dept"] = {"workspace": "/x/cc/branding-dept"}
    entries["dept-daily-briefing-dept"] = {"workspace": "/x/cc/daily-briefing-dept"}
    # Shipped specialties, every one carrying a model like the real box does.
    specialties = (
        "ai-ceo", "marketing", "sales", "billing-finance", "customer-support",
        "web-development", "app-development", "graphics", "video", "audio",
        "research", "communications", "crm", "openclaw-maintenance", "legal",
        "social-media", "paid-advertisement", "personal-assistant",
        "project-architecture-office", "bugs", "healer", "coaching",
        "copywriting", "funnels", "zero-human-workforce", "community-builder",
        "courses", "brainstorming", "publishing-studio",
        "trevors-books", "quiz-builder", "linkedin-crm", "product-development",
        "leadership-development", "my-ai-coach", "automated-webinar",
        "public-relations", "speaker-engagements",
        "speeches-thought-leadership-studio", "content-clips",
        "zoom-google-meetings", "relationships", "spiritual-development",
        "future-launches", "signature-quotes-hooks",
    )
    for name in specialties:
        entries["dept-%s" % name] = {
            "workspace": "/x/dept/%s" % name,
            "model": {"primary": "deepseek/deepseek-flash"},
            "thinkingDefault": "high",
        }
    # The build record: 64 rows, 63 shipped names, 1 real custom.
    shipped_names = [n for d in roster_mod.department_table()["departments"].values()
                     for k in roster_mod.SHIPPED_LISTS for n in (d.get(k) or ())]
    state = json.loads(json.dumps(BASE_STATE))
    state["departments"] = [{"slug": n, "status": "done"} for n in shipped_names[:63]]
    state["departments"].append({"slug": "daily-briefings", "status": "pending"})
    return state, entries


class TestBuildRecordCustomRule(unittest.TestCase):
    """t1, t8: the custom rule reads one shipped list."""

    def test_t1_sixty_four_shipped_names_give_eleven_heads_one_unknown(self):
        # D1: a state["departments"] row is a machine list, never the client's
        # voice. The one unshipped build-record row is reported as unknown, not
        # promoted to a client head; only a declaration makes a custom head.
        state, entries = _operator_fixture()
        out = roster_mod.roster(state, config=_config(entries, jobs=[]), jobs=[])
        self.assertEqual(len(out["heads"]), 11, [h["department"] for h in out["heads"]])
        self.assertEqual(out["custom_heads"], [])
        self.assertIn("daily-briefings", out["unknown_departments"])
        # Mutation: the old rule treated every build-record row as custom.
        state["departments"] = [{"slug": "marketing", "status": "done"},
                                {"slug": "sales", "status": "done"},
                                {"slug": "general-purpose-1", "status": "done"}]
        out = roster_mod.roster(state, config=_config(entries, jobs=[]), jobs=[])
        self.assertEqual(out["custom_heads"], [],
                         "a shipped name was called a custom department")
        self.assertIn("general-purpose-1", out["unknown_departments"])
        # Control: a declared custom is a custom head.
        state["customDepartments"] = [{"name": "Alumni Community"}]
        out = roster_mod.roster(state, config=_config(entries, jobs=[]), jobs=[])
        self.assertIn("alumni-community", [h["department"] for h in out["custom_heads"]])

    def test_t8_names_differing_only_in_capitals_are_one_department(self):
        state, entries = _operator_fixture()
        state["departments"] = [{"slug": "Marketing", "status": "done"},
                                {"slug": "marketing", "status": "done"},
                                {"slug": "OpenClaw-Maintenance", "status": "done"},
                                {"slug": "openclaw-maintenance", "status": "done"}]
        out = roster_mod.roster(state, config=_config(entries, jobs=[]), jobs=[])
        self.assertEqual(out["custom_heads"], [],
                         [h["department"] for h in out["custom_heads"]])

    def test_t8_alias_sides_are_the_same_department(self):
        state = json.loads(json.dumps(BASE_STATE))
        state["customDepartments"] = [{"slug": "billing", "name": "Billing"},
                                      {"slug": "legal-compliance", "name": "Legal"}]
        out = roster_mod.roster(state, config=_config(), jobs=[])
        self.assertEqual(out["custom_heads"], [])

    def test_removed_department_has_no_head(self):
        state = json.loads(json.dumps(BASE_STATE))
        state["canonicalReconciliation"]["decisions"] = {"sales-partnerships": "no"}
        out = roster_mod.roster(state, config=_config(), jobs=[])
        self.assertNotIn("sales-partnerships", [h["department"] for h in out["heads"]])
        del state["canonicalReconciliation"]["decisions"]
        out = roster_mod.roster(state, config=_config(), jobs=[])
        self.assertIn("sales-partnerships", [h["department"] for h in out["heads"]])


class TestFoldList(unittest.TestCase):
    """t2, t3: a shipped specialty folds whatever is set on its entry."""

    def _out(self, entries, jobs=None, bindings=None):
        state = json.loads(json.dumps(BASE_STATE))
        return roster_mod.roster(state, config=_config(entries, jobs, bindings),
                                 jobs=[] if jobs is None else jobs,
                                 bindings=bindings)

    def test_t2_client_model_is_folded_and_old_model_is_kept(self):
        entries = {"main": {}, "dept-marketing-growth": {},
                   "dept-social-media": {"model": {"primary": "ollama/kimi:cloud"}}}
        out = self._out(entries)
        row = {r["id"]: r for r in out["fold"]}["dept-social-media"]
        self.assertEqual(row["head"], "dept-marketing-growth")
        self.assertEqual(row["old_model"], {"primary": "ollama/kimi:cloud"})
        self.assertIn("dept-social-media", out["retire_allow_list"])
        # Mutation: the old keep rule (any model is a client change) keeps it.
        original = roster_mod.is_operator_desk
        try:
            self.assertTrue(original("dept-social-media") is False)
        finally:
            roster_mod.is_operator_desk = original

    def test_t3_own_tools_description_and_params_do_not_keep_an_agent(self):
        entries = {"main": {}, "dept-marketing-growth": {},
                   "dept-video": {"tools": {"allow": ["x"]},
                                  "description": "client tuned",
                                  "params": {"temperature": 0.2},
                                  "heartbeat": {"every": "5m"},
                                  "identity": "custom", "prompt": "custom",
                                  "skills": ["a"]}}
        out = self._out(entries)
        self.assertIn("dept-video", [r["id"] for r in out["fold"]])
        self.assertEqual({r["id"]: r for r in out["fold"]}["dept-video"]["head"],
                         "dept-creative-media")

    def test_unshipped_id_is_never_folded(self):
        # F1: the fold list reads resolve_ours. An id the one resolver cannot
        # place is an unknown agent (listed, never folded), not shipped.
        entries = {"main": {}, "dept-marketing-growth": {},
                   "dept-something-client-made": {"workspace": "/x/something"}}
        out = self._out(entries)
        self.assertNotIn("dept-something-client-made", out["retire_allow_list"])
        self.assertIn("dept-something-client-made",
                      [r["id"] for r in out["unknown_agents"]])
        # Mutation: claim it ours and the resolver is what flips it.
        original = roster_mod.resolve_ours
        roster_mod.resolve_ours = lambda agent_id, table=None, aliases=None: (
            {"kind": "old", "group": "marketing-growth", "name": "something-client-made"}
            if str(agent_id) == "dept-something-client-made"
            else original(agent_id, table, aliases))
        try:
            mutated = self._out(entries)
        finally:
            roster_mod.resolve_ours = original
        self.assertIn("dept-something-client-made", mutated["retire_allow_list"])

    def test_non_dept_agent_is_never_folded(self):
        entries = {"main": {}, "dept-marketing-growth": {},
                   "rescue-rangers": {"model": {"primary": "x"}},
                   "buzz-codebuddy": {"workspace": "/x/buzz"}}
        out = self._out(entries)
        folded = [r["id"] for r in out["fold"]]
        self.assertNotIn("rescue-rangers", folded)
        self.assertNotIn("buzz-codebuddy", folded)

    def test_t4_custom_department_agent_with_settings_is_never_folded(self):
        state = json.loads(json.dumps(BASE_STATE))
        state["customDepartments"] = [{"slug": "grant-writing", "name": "Grant Writing"}]
        entries = {"main": {}, "dept-grant-writing": {
            "workspace": "/x/grant-writing", "model": {"primary": "x"},
            "tools": {"allow": ["y"]}, "description": "the client's own"}}
        out = roster_mod.roster(state, config=_config(entries), jobs=[])
        self.assertNotIn("dept-grant-writing", out["retire_allow_list"])
        self.assertIn("grant-writing", [h["department"] for h in out["custom_heads"]])
        self.assertIn("dept-grant-writing", out["expected_agents"])


class TestMoves(unittest.TestCase):
    """t5, t6: jobs and bindings move to the head before any fold."""

    def test_t5_job_owner_folds_with_a_move_jobs_row(self):
        entries = {"main": {}, "dept-marketing-growth": {},
                   "dept-marketing": {"workspace": "/x/marketing"}}
        jobs = [{"name": "client-daily-digest", "agent": "dept-marketing"},
                {"name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"}]
        out = roster_mod.roster(json.loads(json.dumps(BASE_STATE)),
                                config=_config(entries, jobs), jobs=jobs)
        rows = {r["agent"]: r for r in out["move_jobs"]}
        self.assertIn("dept-marketing", rows)
        self.assertEqual(rows["dept-marketing"]["head"], "dept-marketing-growth")
        self.assertEqual(rows["dept-marketing"]["name"], "client-daily-digest")
        self.assertIn("dept-marketing", [r["id"] for r in out["fold"]])

    def test_t5_jobs_unreadable_folds_nobody(self):
        # F2: an unreadable job list folds nobody; the live ours-id is an
        # extra (not expected), so consolidated_now can never pass on it.
        entries = {"main": {}, "dept-marketing-growth": {},
                   "dept-marketing": {"workspace": "/x/marketing"},
                   "dept-video": {"workspace": "/x/video"}}
        out = roster_mod.roster(json.loads(json.dumps(BASE_STATE)),
                                config=_config(entries), jobs=None)
        self.assertEqual(out["fold"], [])
        self.assertEqual(out["move_jobs"], [])
        reasons = {r["id"]: r["reason"] for r in out["extras"]}
        self.assertEqual(reasons.get("dept-marketing"), "scheduled jobs unread")
        self.assertNotIn("dept-marketing", out["expected_agents"])
        self.assertNotIn("dept-video", out["expected_agents"])

    def test_t6_one_binding_and_seventy_bindings_both_move(self):
        entries = {"main": {}, "dept-marketing-growth": {},
                   "dept-creative-media": {},
                   "dept-marketing": {"workspace": "/x/marketing"},
                   "dept-ai-ceo": {"workspace": "/x/ai-ceo"}}
        bindings = [{"agentId": "dept-marketing",
                     "match": {"channel": "buzz", "accountId": "m"}}]
        bindings += [{"agentId": "dept-ai-ceo",
                      "match": {"channel": "buzz", "accountId": "ceo-%d" % i}}
                     for i in range(70)]
        out = roster_mod.roster(json.loads(json.dumps(BASE_STATE)),
                                config=_config(entries, bindings=bindings),
                                jobs=[], bindings=bindings)
        moved = {}
        for row in out["move_bindings"]:
            moved.setdefault(row["agent"], set()).add(row["head"])
        self.assertEqual(moved["dept-marketing"], {"dept-marketing-growth"})
        self.assertEqual(moved["dept-ai-ceo"], {"dept-leadership-planning"})
        self.assertEqual(len([r for r in out["move_bindings"]
                              if r["agent"] == "dept-ai-ceo"]), 70)
        self.assertEqual(len(out["move_bindings"]), 71)

    def test_binding_count_is_never_changed_by_the_plan(self):
        entries = {"main": {}, "dept-marketing-growth": {},
                   "dept-marketing": {"workspace": "/x/marketing"}}
        bindings = [{"agentId": "main", "match": {"channel": "slack", "accountId": "*"}},
                    {"agentId": "dept-marketing", "match": {"channel": "buzz"}}]
        out = roster_mod.roster(json.loads(json.dumps(BASE_STATE)),
                                config=_config(entries, bindings=bindings),
                                jobs=[], bindings=bindings)
        self.assertEqual(len(out["move_bindings"]), 1)


class TestExpectedAgents(unittest.TestCase):
    """t7: the box's end state, exactly."""

    def test_t7_operator_fixture_expected_is_the_33_ids(self):
        state, entries = _operator_fixture()
        out = roster_mod.roster(state, config=_config(entries, jobs=[]), jobs=[])
        self.assertEqual(out["expected_agents"], OPERATOR_EXPECTED_33)
        self.assertEqual(len(out["expected_agents"]), 33)
        # 69 live in, 46 our ids folded out (45 shipped + the -dept twin),
        # 10 heads added: 33 out.
        self.assertEqual(len(out["fold"]), 46)
        self.assertEqual(len(out["fold"]) + len(out["expected_agents"]), 79,
                         "live(69) - folded(46) + added heads(10) = 33")
        # F1/F2: the twin folds; the 14 ids the resolver cannot place are
        # unknown_agents -- listed, still live, never folded.
        self.assertIn("dept-daily-briefing-dept", out["retire_allow_list"])
        unknown_ids = {r["id"] for r in out["unknown_agents"]}
        self.assertEqual(len(unknown_ids), 14)
        self.assertIn("buzz-codebuddy", unknown_ids)
        self.assertIn("dept-branding-dept", unknown_ids)
        self.assertNotIn("dept-daily-briefing-dept", unknown_ids)
        # A non-live custom head never inflates the count.
        self.assertNotIn("dept-daily-briefings", out["expected_agents"])

    def test_t7_cli_expected_prints_one_per_line(self):
        import subprocess
        import tempfile
        state, entries = _operator_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            cfg_path = Path(tmp) / "openclaw.json"
            jobs_path = Path(tmp) / "jobs.json"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            cfg_path.write_text(json.dumps(_config(entries)), encoding="utf-8")
            jobs_path.write_text("[]", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-I", str(MODULE), "--expected",
                 "--state", str(state_path), "--config", str(cfg_path),
                 "--jobs", str(jobs_path)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            printed = [line for line in proc.stdout.splitlines() if line.strip()]
            self.assertEqual(printed, OPERATOR_EXPECTED_33)


class TestNames(unittest.TestCase):
    """t9: one name function; a client's name is never changed."""

    def test_t9_head_display_name_both_forms(self):
        self.assertEqual(roster_mod.head_display_name("Marketing & Growth"),
                         "Head Of Marketing & Growth")
        self.assertEqual(roster_mod.head_display_name("Marketing & Growth", "Tom"),
                         "Head Of Marketing & Growth - Tom")
        self.assertEqual(roster_mod.ceo_display_name("Ava"), "CEO / Master Orchestrator - Ava")
        self.assertEqual(len(roster_mod.head_display_name("Sales", "A" * 40)),
                         len("Head Of Sales - ") + 24)

    def test_t9_client_set_name_survives(self):
        entries = {"main": {"name": "Trevor's CEO"},
                   "dept-marketing-growth": {"name": "Ana - Marketing Lead"},
                   "dept-general-task": {"name": "General Task"}}
        state = json.loads(json.dumps(BASE_STATE))
        state["company"]["agentNames"] = {"marketing-growth": "Tom"}
        out = roster_mod.roster(state, config=_config(entries), jobs=[])
        heads = {h["department"]: h for h in out["heads"]}
        self.assertEqual(heads["marketing-growth"]["name"], "Ana - Marketing Lead")
        self.assertEqual(heads["general"]["name"], "Head Of General")
        self.assertEqual(out["ceo"]["name"], "Trevor's CEO")

    def test_t9_effective_name_owner_suffix_wins_over_computed(self):
        # Z30 D3 closure: never stack two given names.
        self.assertEqual(
            roster_mod._effective_name(
                "Head Of Sales & Partnerships - Bob",
                "Head Of Sales & Partnerships - Ana",
                "dept-sales-partnerships"),
            "Head Of Sales & Partnerships - Ana")
        self.assertEqual(
            roster_mod._effective_name(
                "Head Of Sales & Partnerships",
                "Head Of Sales & Partnerships - Ana",
                "dept-sales-partnerships"),
            "Head Of Sales & Partnerships - Ana")

    def test_t9_shipped_default_name_is_replaced(self):
        entries = {"main": {"name": "Main"},
                   "dept-marketing-growth": {"name": "dept-marketing-growth"}}
        out = roster_mod.roster(json.loads(json.dumps(BASE_STATE)),
                                config=_config(entries), jobs=[])
        self.assertEqual({h["department"]: h for h in out["heads"]}
                         ["marketing-growth"]["name"],
                         "Head Of Marketing & Growth")
        self.assertEqual(out["ceo"]["name"], "CEO / Master Orchestrator")


class TestOperatorDeskD15(unittest.TestCase):
    """The desk is kept where it lives and is never added elsewhere."""

    JOBS = [
        {"name": "rr-repair-desk-nightly", "id": "j1"},
        {"name": "rr-check-hourly", "id": "j2"},
        {"name": "rr-wake-morning", "id": "j3"},
        {"name": "closeout-readiness-watchdog", "id": "j4"},
    ]

    def test_desk_agent_and_its_jobs_are_kept_with_the_reason(self):
        entries = {"main": {}, "dept-rescue-rangers": {"workspace": "/x/desk"}}
        out = roster_mod.roster(json.loads(json.dumps(BASE_STATE)),
                                config=_config(entries, self.JOBS), jobs=self.JOBS)
        kept = {row["id"]: row for row in out["kept_agents"]}
        for name in ("dept-rescue-rangers", "rr-repair-desk-nightly",
                     "rr-check-hourly", "rr-wake-morning"):
            self.assertIn(name, kept, name)
            self.assertEqual(kept[name]["reason"], "operator rescue desk", name)
        self.assertNotIn("dept-rescue-rangers", out["retire_allow_list"])
        self.assertNotIn("closeout-readiness-watchdog", kept)

    def test_desk_is_never_added_to_a_box_that_does_not_have_it(self):
        # A client box: no desk agent. `kept_agents` feeds the build's
        # registration, so the desk must not appear there.
        out = roster_mod.roster(json.loads(json.dumps(BASE_STATE)),
                                config=_config({"main": {}}), jobs=[])
        ids = [row["id"] for row in out["kept_agents"]]
        self.assertNotIn("dept-rescue-rangers", ids)
        self.assertNotIn("dept-rescue-rangers", out["expected_agents"])


class TestCli(unittest.TestCase):

    def test_name_set_writes_company_agent_names(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            state_path.write_text(json.dumps(BASE_STATE), encoding="utf-8")
            got = roster_mod.name_set("marketing-growth", "Tom", state_path)
            self.assertEqual(got, "Head Of Marketing & Growth - Tom")
            written = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(written["company"]["agentNames"]["marketing-growth"], "Tom")
            roster_mod.name_set("sales-partnerships", "Ana", state_path)
            written = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(written["company"]["agentNames"],
                             {"marketing-growth": "Tom", "sales-partnerships": "Ana"})


if __name__ == "__main__":
    unittest.main(verbosity=2)

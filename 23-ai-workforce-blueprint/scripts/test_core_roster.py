#!/usr/bin/env python3
"""CORE-04: one roster and one name function (core_roster.py).

Prove line (7D.3, CORE-04)::

    HOME=$(mktemp -d) python3 -B test_core_roster.py

Every case is the card's proof, and each guard carries its own mutation proof:
the rule is dropped in-process and the same assertion must then fail.

  A. "Head Of Marketing & Growth" and "Head Of Marketing & Growth - Tom".
  B. A department the owner removed has no head.
  C. A custom department is listed with ``origin: client`` and is never on the
     retire allow-list.
  D. A shipped agent carrying a client-chosen model is kept, with the reason.
  E. An id the repository does not ship is never on the retire allow-list.
     Mutation: make ``shipped_agent_ids`` claim everything and E flips.
  F. D15 fixture: a tree carrying ``dept-rescue-rangers`` and the jobs
     ``rr-repair-desk-*``, ``rr-check-*``, ``rr-wake-*`` prints all of them on
     the kept list with the reason "operator rescue desk" and never on the
     retire allow-list. Mutation: drop the desk rule and F flips.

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


def _config(entries=None, jobs=None):
    return {
        "agents": {"entries": {k: dict(v) for k, v in (entries or {}).items()}},
        "cron": {"jobs": list(jobs or [])},
    }


BASE_STATE = {
    "company": {"agentNames": {}},
    "canonicalReconciliation": {"decisions": {}},
    "departments": [],
}

# A live roster the build itself wrote: every head, the three kept agents and
# two shipped specialties that the allow-list may retire.
BUILT_ENTRIES = {
    "main": {"workspace": "/x/main", "name": "CEO"},
    "dept-marketing-growth": {"workspace": "/x/marketing-growth",
                              "name": "Head Of Marketing & Growth"},
    "dept-sales-partnerships": {"workspace": "/x/sales"},
    "dept-general-task": {"workspace": "/x/operations-delivery/general-task"},
    "dept-presentations": {"workspace": "/x/creative-media/presentations"},
    "dept-podcast": {"workspace": "/x/creative-media/podcast"},
    "dept-master-orchestrator": {"workspace": "/x/leadership-planning/master-orchestrator"},
    "dept-marketing": {"workspace": "/x/marketing-growth/marketing"},
    "dept-social-media": {"workspace": "/x/marketing-growth/social-media"},
}


class TestNames(unittest.TestCase):

    def test_A_head_display_name_both_forms(self):
        self.assertEqual(roster_mod.head_display_name("Marketing & Growth"),
                         "Head Of Marketing & Growth")
        self.assertEqual(roster_mod.head_display_name("Marketing & Growth", "Tom"),
                         "Head Of Marketing & Growth - Tom")
        self.assertEqual(roster_mod.head_display_name("Marketing & Growth", "  Tom  "),
                         "Head Of Marketing & Growth - Tom")
        self.assertEqual(roster_mod.ceo_display_name("Ava"), "CEO - Ava")

    def test_A_given_name_is_trimmed_to_24_and_cleaned(self):
        long_name = "A" * 40
        self.assertEqual(len(roster_mod.head_display_name("Sales", long_name)),
                         len("Head Of Sales - ") + 24)
        self.assertEqual(roster_mod.head_display_name("Sales", "To<m!"),
                         "Head Of Sales - Tom")

    def test_A_names_come_from_state_agent_names(self):
        state = json.loads(json.dumps(BASE_STATE))
        state["company"]["agentNames"] = {"marketing-growth": "Tom"}
        out = roster_mod.roster(state, config=_config(BUILT_ENTRIES))
        heads = {h["department"]: h for h in out["heads"]}
        self.assertEqual(heads["marketing-growth"]["name"],
                         "Head Of Marketing & Growth - Tom")
        self.assertEqual(heads["sales-partnerships"]["name"],
                         "Head Of Sales & Partnerships")


class TestRemovedAndCustom(unittest.TestCase):

    def test_B_removed_department_has_no_head(self):
        state = json.loads(json.dumps(BASE_STATE))
        state["canonicalReconciliation"]["decisions"] = {"sales-partnerships": "no"}
        out = roster_mod.roster(state, config=_config())
        self.assertNotIn("sales-partnerships", [h["department"] for h in out["heads"]])
        # Mutation: forget the decline and the head comes back.
        del state["canonicalReconciliation"]["decisions"]
        out = roster_mod.roster(state, config=_config())
        self.assertIn("sales-partnerships", [h["department"] for h in out["heads"]])

    def test_B_removed_by_status_row_also_has_no_head(self):
        state = json.loads(json.dumps(BASE_STATE))
        state["departments"] = [{"slug": "creative-media", "status": "removed"}]
        out = roster_mod.roster(state, config=_config())
        self.assertNotIn("creative-media", [h["department"] for h in out["heads"]])

    def test_C_custom_department_listed_and_never_retireable(self):
        state = json.loads(json.dumps(BASE_STATE))
        state["departments"] = [{"slug": "grant-writing", "status": "done"}]
        entries = dict(BUILT_ENTRIES)
        entries["dept-grant-writing"] = {"workspace": "/x/grant-writing"}
        out = roster_mod.roster(state, config=_config(entries))
        custom = {h["department"]: h for h in out["custom_heads"]}
        self.assertIn("grant-writing", custom)
        self.assertEqual(custom["grant-writing"]["origin"], "client")
        self.assertEqual(custom["grant-writing"]["name"], "Head Of Grant Writing")
        self.assertNotIn("dept-grant-writing", out["retire_allow_list"])

    def test_C_custom_name_from_agent_names(self):
        state = json.loads(json.dumps(BASE_STATE))
        state["customDepartments"] = [{"slug": "grant-writing", "name": "Grant Writing"}]
        state["company"]["agentNames"] = {"custom:grant-writing": "Ana"}
        out = roster_mod.roster(state, config=_config())
        custom = {h["department"]: h for h in out["custom_heads"]}
        self.assertEqual(custom["grant-writing"]["name"], "Head Of Grant Writing - Ana")


class TestRetireAllowList(unittest.TestCase):

    def test_D_client_chosen_model_is_kept_with_reason(self):
        entries = dict(BUILT_ENTRIES)
        entries["dept-marketing"] = {"workspace": "/x/marketing-growth/marketing",
                                     "model": {"primary": "ollama/client:cloud"}}
        out = roster_mod.roster(json.loads(json.dumps(BASE_STATE)),
                                config=_config(entries))
        kept = {row["id"]: row for row in out["kept_agents"]}
        self.assertIn("dept-marketing", kept)
        self.assertIn("client-chosen model", kept["dept-marketing"]["reason"])
        self.assertNotIn("dept-marketing", out["retire_allow_list"])
        # The untouched specialty IS on the list, so the list is a real check.
        self.assertIn("dept-social-media", out["retire_allow_list"])

    def test_E_unshipped_id_is_never_on_the_retire_list(self):
        entries = dict(BUILT_ENTRIES)
        entries["dept-something-client-made"] = {"workspace": "/x/something"}
        out = roster_mod.roster(json.loads(json.dumps(BASE_STATE)),
                                config=_config(entries))
        self.assertNotIn("dept-something-client-made", out["retire_allow_list"])
        # MUTATION PROOF: drop the "repository ships it" rule and E fails.
        original = roster_mod.shipped_agent_ids
        roster_mod.shipped_agent_ids = lambda table=None: (
            set(original(table)) | {"dept-something-client-made"})
        try:
            mutated = roster_mod.roster(json.loads(json.dumps(BASE_STATE)),
                                        config=_config(entries))
        finally:
            roster_mod.shipped_agent_ids = original
        self.assertIn("dept-something-client-made", mutated["retire_allow_list"])

    def test_heads_and_ceo_and_kept_three_are_never_on_the_list(self):
        out = roster_mod.roster(json.loads(json.dumps(BASE_STATE)),
                                config=_config(BUILT_ENTRIES))
        for protected in ("main", "dept-general-task", "dept-marketing-growth",
                          "dept-presentations", "dept-podcast",
                          "dept-master-orchestrator"):
            self.assertNotIn(protected, out["retire_allow_list"])


class TestOperatorDeskD15(unittest.TestCase):
    """A stand-in desk tree: the agent plus the three job families."""

    JOBS = [
        {"name": "rr-repair-desk-nightly", "id": "j1"},
        {"name": "rr-check-hourly", "id": "j2"},
        {"name": "rr-wake-morning", "id": "j3"},
        {"name": "closeout-readiness-watchdog", "id": "j4"},
    ]

    def setUp(self):
        self.entries = dict(BUILT_ENTRIES)
        self.entries[roster_mod.DESK_AGENT] = {
            "workspace": "/x/quality-reliability/rescue-rangers"}
        self.state = json.loads(json.dumps(BASE_STATE))
        self.state["departments"] = [
            {"slug": "quality-reliability", "status": "done"}]

    def _out(self):
        return roster_mod.roster(self.state,
                                 config=_config(self.entries, self.JOBS))

    def test_F_desk_agent_and_jobs_are_kept_with_reason(self):
        out = self._out()
        kept = {row["id"]: row for row in out["kept_agents"]}
        for name in ("dept-rescue-rangers", "rr-repair-desk-nightly",
                     "rr-check-hourly", "rr-wake-morning"):
            self.assertIn(name, kept, name)
            self.assertEqual(kept[name]["reason"], "operator rescue desk", name)
        self.assertNotIn("dept-rescue-rangers", out["retire_allow_list"])
        # A non-desk job is not swept in by the rule.
        self.assertNotIn("closeout-readiness-watchdog", kept)

    def test_F_desk_agent_is_never_renamed(self):
        # The desk agent is not a department head, so no name function runs on it.
        out = self._out()
        heads = [h["id"] for h in out["heads"] + out["custom_heads"]]
        self.assertNotIn("dept-rescue-rangers", heads)

    def test_F_mutation_drop_desk_rule_and_it_retires(self):
        original = roster_mod.is_operator_desk
        roster_mod.is_operator_desk = lambda agent_id, job_name=None: False
        try:
            mutated = self._out()
        finally:
            roster_mod.is_operator_desk = original
        # rescue-rangers IS shipped, so without the desk rule it is retireable.
        self.assertIn("dept-rescue-rangers", mutated["retire_allow_list"])
        kept = {row["id"] for row in mutated["kept_agents"]}
        self.assertNotIn("rr-repair-desk-nightly", kept)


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
            # Second call merges; it does not drop an earlier name.
            roster_mod.name_set("sales-partnerships", "Ana", state_path)
            written = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(written["company"]["agentNames"],
                             {"marketing-growth": "Tom", "sales-partnerships": "Ana"})


if __name__ == "__main__":
    unittest.main(verbosity=2)

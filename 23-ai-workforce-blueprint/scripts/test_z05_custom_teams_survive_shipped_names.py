#!/usr/bin/env python3
"""Z05: a client's own team survives even when its name matches shipped work.

Prove line::

    python3 -B test_z05_custom_teams_survive_shipped_names.py

The defect (ZH-005): an id was treated as proof of ownership, so a client team
called Video or Billing could be retired and its settings lost. These cases are
the QC questions:

  Z05.1  dept-video, dept-billing and studio99 trace through the keep set with
         no later filter reclassifying them by id.
  Z05.2  an unused renamed custom agent, an ambiguous import, a tuned shipped
         agent and an untouched standard default: only the last two may fold,
         and a tuned shipped agent states its destination.
  Z05.3  a second pass re-reads the persisted plan, and a client-chosen name
         cannot be reset by normalisation.
"""
import importlib.util
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load(name):
    spec = importlib.util.spec_from_file_location(name, str(HERE / (name + ".py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


roster_mod = _load("core_roster")


def _config(entries, jobs=None, bindings=None):
    config = {"agents": {"entries": entries}}
    if bindings is not None:
        config["bindings"] = bindings
    return config


BASE_STATE = {
    "company": {"agentNames": {}},
    "canonicalReconciliation": {"decisions": {}},
    "departments": [],
}


def _state(**over):
    state = json.loads(json.dumps(BASE_STATE))
    state.update(over)
    return state


class TestZ051ClientTeamsMatchShippedNames(unittest.TestCase):
    """QC Z05.1: the collision survives the keep set and the fold list."""

    def test_declared_video_team_is_a_client_head_and_never_folds(self):
        state = _state(canonicalReconciliation={
            "decisions": {},
            "customDepartments": [{"name": "Video", "sentence": "cuts our reels"}],
        })
        entries = {"main": {}, "dept-video": {"workspace": "/x/video",
                                             "model": {"primary": "x"}}}
        out = roster_mod.roster(state, config=_config(entries), jobs=[])
        self.assertNotIn("dept-video", out["retire_allow_list"])
        self.assertIn("dept-video", [h["id"] for h in out["custom_heads"]])
        self.assertIn("dept-video", out["expected_agents"])
        self.assertIn("dept-video", out["client_owned"])

    def test_shipped_id_with_client_entry_provenance_never_folds(self):
        # "billing" is a shipped alias and dept-billing-finance a shipped
        # specialty; the entry itself says the client made this one.
        entries = {"main": {}, "dept-billing": {"workspace": "/x/billing",
                                               "createdBy": "client"}}
        out = roster_mod.roster(_state(), config=_config(entries), jobs=[])
        self.assertNotIn("dept-billing", out["retire_allow_list"])
        self.assertIn("dept-billing", out["expected_agents"])

    def test_unshipped_studio99_is_untouched_with_its_identity(self):
        entries = {"main": {}, "dept-studio99": {"workspace": "/x/studio99",
                                                "model": {"primary": "x"}}}
        out = roster_mod.roster(_state(), config=_config(entries), jobs=[])
        self.assertNotIn("dept-studio99", out["retire_allow_list"])
        # Its identity is carried into expected_agents unchanged, so no later
        # filter sees a missing shipped id where a client's team stands.
        self.assertIn("dept-studio99", out["expected_agents"])
        self.assertEqual([r for r in out["fold"] if r["id"] == "dept-studio99"], [])


class TestZ052OnlyProvenStandardsFold(unittest.TestCase):
    """QC Z05.2: contrast the four shapes; only a proven standard may fold."""

    def test_unused_renamed_custom_agent_is_kept_with_its_name(self):
        state = _state(canonicalReconciliation={
            "decisions": {}, "customDepartments": [{"name": "Grant Writing"}]})
        entries = {"main": {}, "dept-grant-writing": {"workspace": "/x/gw"},
                   "dept-marketing-growth": {"name": "Head Of Marketing & Growth"}}
        out = roster_mod.roster(state, config=_config(entries), jobs=[])
        self.assertNotIn("dept-grant-writing", out["retire_allow_list"])
        self.assertIn("dept-grant-writing", [h["id"] for h in out["custom_heads"]])

    def test_ambiguous_import_is_held_for_review_not_folded(self):
        # The id is one the repository ships AND the entry states client
        # creation: both kinds of evidence exist, so it is retained and named.
        entries = {"main": {}, "dept-video": {"workspace": "/x/video",
                                             "provenance": {"origin": "ai"}}}
        out = roster_mod.roster(_state(), config=_config(entries), jobs=[])
        self.assertNotIn("dept-video", out["retire_allow_list"])
        held = {row["id"]: row for row in out["held"]}
        self.assertIn("dept-video", held)
        self.assertEqual(held["dept-video"]["reason"], "shipped and client evidence")

    def test_tuned_shipped_agent_folds_with_a_stated_destination(self):
        entries = {"main": {}, "dept-marketing-growth": {},
                   "dept-video": {"workspace": "/x/video", "model": {"primary": "x"},
                                  "tools": {"allow": ["x"]}}}
        out = roster_mod.roster(_state(), config=_config(entries), jobs=[])
        row = {r["id"]: r for r in out["fold"]}["dept-video"]
        self.assertEqual(row["head"], "dept-creative-media",
                         "settings and assignments must have a destination")
        self.assertEqual(row["destination"], "dept-creative-media")
        self.assertEqual(row["disposition"], "fold")
        self.assertEqual(row["reason"], "shipped id, no client evidence")
        self.assertIn("dept-video", out["retire_allow_list"])

    def test_untouched_standard_default_folds(self):
        entries = {"main": {}, "dept-marketing-growth": {}, "dept-social-media": {}}
        out = roster_mod.roster(_state(), config=_config(entries), jobs=[])
        self.assertIn("dept-social-media", out["retire_allow_list"])


class TestZ053SecondPassAndNames(unittest.TestCase):
    """QC Z05.3: the plan is persisted; normalisation never resets a name."""

# --- Z05 correction (QC RETURN b17f75a7): D1/D3/D4 closure cases ---
    def test_declaration_only_video_is_held_for_review(self):
        # Z05-D1: declaration evidence alone (no entry provenance) + shipped id
        state = _state(canonicalReconciliation={
            "decisions": {}, "customDepartments": [{"name": "Video"}]})
        entries = {"main": {}, "dept-video": {"workspace": "/x/video"}}
        out = roster_mod.roster(state, config=_config(entries), jobs=[])
        held = {row["id"]: row for row in out["held"]}
        self.assertIn("dept-video", held)
        self.assertEqual(held["dept-video"]["kept_reason"],
                         "explicit custom declaration")

    def test_raw_slug_is_slugified_no_duplicate_raise(self):
        # Z05-D3: {"slug":"Grant Writing"} must not yield dept-Grant Writing
        state = _state(customDepartments=[{"slug": "Grant Writing"}])
        entries = {"main": {}, "dept-grant-writing": {"workspace": "/x/gw"}}
        out = roster_mod.roster(state, config=_config(entries), jobs=[])
        ids = [h["id"] for h in out["custom_heads"]]
        self.assertEqual(ids.count("dept-grant-writing"), 1)
        self.assertNotIn("dept-Grant Writing", ids)

    def test_declaration_main_no_duplicate_raise(self):
        # Z05-D3: {"name":"Main"} must not create a head duplicating the CEO
        for entries in ({"main": {}}, {"main": {"createdBy": "client"}}, {"main": {}, "dept-main": {}}):
            state = _state(canonicalReconciliation={
                "decisions": {}, "customDepartments": [{"name": "Main"}]})
            out = roster_mod.roster(state, config=_config(entries), jobs=[])
            self.assertEqual([h["id"] for h in out["custom_heads"] if h["id"] == "main"], [])

    def test_client_owned_reason_accepted_by_release_gates(self):
        # Z05-D2: 'client-owned' must be in both fixed reason sets.
        import importlib.util as _ilu
        from pathlib import Path as _P
        repo = HERE.parents[1]
        for rel, names in (("scripts/ready-check.py", ("KEPT_REASONS",)),
                           ("scripts/consolidation-proof.py", ("A3_REASONS",))):
            src = (repo / rel).read_text()
            self.assertIn("client-owned", src, rel)
            for n in names:
                self.assertIn(n, src, rel)
        # converter still emits the true reason, not a relabel
        conv = (HERE / "core-company-convert.py").read_text()
        self.assertIn('"client-owned"', conv)
        self.assertIn('"reason": "client-owned"', conv)

    def test_build_workforce_exempts_client_owned_shipped_head(self):
        # Z05-D4: build-workforce must not skip a client-owned shipped head.
        src = (HERE / "build-workforce.py").read_text()
        self.assertIn("kept_reason", src)
        self.assertIn("client_owned", src)
        # shipped skip is now guarded (not a bare continue on shipped alone)
        self.assertIn('row["id"] not in (result.get("client_owned") or [])', src)

    def _load_build_workforce(self):
        spec = importlib.util.spec_from_file_location(
            "build_workforce_z05", str(HERE / "build-workforce.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_fresh_build_declared_video_gets_a_head_row(self):
        # Z05-D4 (correction 3): on a fresh build there is no live config, so
        # roster() alone never yields dept-video. core_roster_entries must
        # carry the explicit declaration onto the build path.
        bw = self._load_build_workforce()
        state = {"company": {"agentNames": {}},
                 "canonicalReconciliation": {
                     "decisions": {},
                     "customDepartments": [{"name": "Video"}]},
                 "departments": []}
        rows = bw.core_roster_entries(build_state=state)
        heads = [r["id"] for r in rows if r["kind"] == "head"]
        self.assertIn("dept-video", heads)

    def test_fresh_build_legacy_floor_slug_still_folds(self):
        # CORE-08 guard: a legacy floor slug in state.departments with NO
        # explicit declaration must still fold -- no 37-agent build.
        bw = self._load_build_workforce()
        state = {"company": {"agentNames": {}},
                 "canonicalReconciliation": {"decisions": {}},
                 "departments": [{"slug": "marketing", "name": "Marketing"}]}
        rows = bw.core_roster_entries(build_state=state)
        heads = [r["id"] for r in rows if r["kind"] == "head"]
        self.assertNotIn("dept-marketing", heads)
        self.assertEqual(len(heads), 11)

    def test_fresh_build_general_and_kept_three_yield_no_extra_heads(self):
        # Z05-D5: "General" must not yield bogus dept-general, and declaring
        # a kept three id must not duplicate/override the kept row.
        bw = self._load_build_workforce()
        for name in ("General", "Master Orchestrator", "Presentations", "Podcast"):
            state = {"company": {"agentNames": {}},
                     "canonicalReconciliation": {
                         "decisions": {},
                         "customDepartments": [{"name": name}]},
                     "departments": []}
            rows = bw.core_roster_entries(build_state=state)
            heads = [r["id"] for r in rows if r["kind"] == "head"]
            ids = [r["id"] for r in rows]
            self.assertNotIn("dept-general", heads, name)
            self.assertEqual(len(heads), 11, name)
            self.assertEqual(ids.count("dept-master-orchestrator"), 1, name)
            mo = [r for r in rows if r["id"] == "dept-master-orchestrator"]
            self.assertEqual(mo[0]["kind"], "kept", name)
            self.assertEqual(mo[0]["name"], "Master Orchestrator Desk (Leadership & Planning)", name)

    def test_second_pass_over_the_persisted_plan_is_stable(self):
        state = _state(canonicalReconciliation={
            "decisions": {}, "customDepartments": [{"name": "Video"}]})
        entries = {"main": {}, "dept-video": {"workspace": "/x/video"},
                   "dept-social-media": {}}
        first = roster_mod.roster(state, config=_config(entries), jobs=[])
        persisted = json.loads(json.dumps(first))
        second = roster_mod.roster(state, config=_config(entries), jobs=[])
        self.assertEqual(persisted["retire_allow_list"], second["retire_allow_list"])
        self.assertEqual(persisted["expected_agents"], second["expected_agents"])
        self.assertEqual(persisted["custom_heads"], second["custom_heads"])

    def test_client_chosen_name_survives_normalisation_of_its_slug(self):
        state = _state(canonicalReconciliation={
            "decisions": {}, "customDepartments": [{"name": "Video"}]})
        state["company"]["agentNames"] = {"custom:video": "Rae"}
        entries = {"main": {}, "dept-video": {"workspace": "/x/video"}}
        out = roster_mod.roster(state, config=_config(entries), jobs=[])
        row = {h["id"]: h for h in out["custom_heads"]}["dept-video"]
        self.assertEqual(row["name"], "Head Of Video - Rae")

    def test_conflict_is_retained_even_when_jobs_are_unreadable(self):
        # An unreadable job list folds nobody anyway; the conflict hold must not
        # depend on it, or the same box would fold on a later successful read.
        entries = {"main": {}, "dept-video": {"createdBy": "client"}}
        out = roster_mod.roster(_state(), config=_config(entries), jobs=None)
        self.assertNotIn("dept-video", out["retire_allow_list"])
        self.assertIn("dept-video", [r["id"] for r in out["held"]])


if __name__ == "__main__":
    unittest.main(verbosity=2)

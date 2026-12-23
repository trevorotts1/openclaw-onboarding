"""F60-W1, F60-W2, F60-W3 and F60-J3: the store and the clock the composition hands to F20, F37 and F44."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from world import CLIENT, LOCATION, RUN, SCOPE, SENTENCE, VERSION_B, World, neighbour, rig  # noqa: E402

from ufa.adapters.skill06 import blocks  # noqa: E402
from ufa.adapters.skill06.guards import seo_payload  # noqa: E402
from ufa.campaign.composition.joins import Sources  # noqa: E402
from ufa.core.contracts import records  # noqa: E402
from ufa.experiments.evaluate.decision import DecisionCalculator  # noqa: E402
from ufa.measurement.reconcile import Reconciler  # noqa: E402

WEEK = {"start": "2026-12-14T00:00:00Z", "end": "2026-12-21T00:00:00Z"}
DAY = 24 * 60 * 60


def counts(visitors, registrations, attended):
    return records.check_shape("outcome_counts", {"assigned": visitors, "by_kind": {"registration": registrations},
                                                   "unattributed": 0, "mature_by_kind": {"registration": 60, "attendance": attended}})


def trusted(period):
    return records.check_shape("reconciliation", {
        "period": period, "gaps": [], "unmatched": [], "corrections": [], "trusted": True,
        "sources": [{"name": "convert_and_flow", "state": "fresh", "read_at": period["end"], "total": 182,
                     "spend": None, "given_by_owner": False}]})


class TestTheWirings(World):
    def test_w1_an_opt_out_survives_a_new_suppression_object(self):
        self.ask("campaign.start", {"goal": SENTENCE})
        spec = {"audience_id": "audience-1", "run_id": RUN, "purpose": "retargeting", "behaviors": ["video_view"],
                "lookback_days": 30, "permitted_sources": ["convert_and_flow", "meta"], "goal_ids": ["registration"],
                "audience_tag": "solo"}
        plan = self.engine.suppression.build_audience(CLIENT, spec)
        merged = self.engine.suppression.reconcile(CLIENT, plan, [
            {"contact_id": "contact-1", "kind": "opt_out", "event_at": "2026-12-22T10:00:00Z", "source": "meta"}])
        self.assertEqual(2, merged["revision"])
        self.assertTrue(self.engine.suppression.check(CLIENT, "contact-1", "retargeting")["excluded"])
        self.assertTrue(self.store.get(CLIENT, "contact_fact", "contact-1")["body"]["suppressed"])
        first = self.engine.suppression
        self.restart()  # a new engine, and with it a new Suppression built by the composition
        self.assertIsNot(first, self.engine.suppression)
        self.assertIs(self.engine.store, self.engine.suppression.store)
        left = self.engine.suppression.check(CLIENT, "contact-1", "retargeting")
        self.assertTrue(left["excluded"])

    def test_w2_a_late_correction_is_seen_through_the_store(self):
        self.ask("campaign.start", {"goal": SENTENCE})
        self.sign_up("solo", "A", "contact-a", "sub-a-1")
        first = self.engine.reconciliation.reconcile(CLIENT, RUN, WEEK)
        self.assertTrue(first["trusted"], first)
        used = next(iter(self.engine.reconciliation._made.values()))
        self.assertIsInstance(used, Reconciler)
        self.assertIs(used.store, self.engine.store)
        # the daily import keeps the day's reconciliation, as the scheduler does
        self.store.put("daily_reconciliation", records.new("stored_record", **SCOPE, kind="daily_reconciliation",
                                                           record_id=f"{RUN}:{WEEK['start'][:10]}", revision=1, body=first))
        self.sign_up("solo", "B", "contact-b", "sub-b-1")
        # a fresh reconciliation, built by the composition on the same store (as after a restart), sees the correction
        again = Sources(self.store, self.engine.outcomes, self.engine.meta, self.now).reconcile(CLIENT, RUN, WEEK)
        self.assertIn("convert_and_flow: total corrected from 1 to 2", again["corrections"])
        self.assertTrue(again["trusted"], again)

    def seed_split(self):
        """A planned test for the page solo: both stored revisions, the installed step and the owner's yes."""
        fx = neighbour("F42", "split_fixtures")
        experiment = fx.experiment(state="planned")
        self.store.put("experiment", experiment)
        self.store.put("destination", fx.destination())
        rig.seed_page(self, self.host, self.store, page_key="solo", version="A", html=rig.FIXTURE_HTML)
        rig.seed_page(self, self.host, self.store, page_key="solo", version="B", html=VERSION_B)
        self.store.put("funnel_step", records.new("stored_record", **SCOPE, kind="funnel_step", record_id=f"{RUN}:solo", revision=1,
                                                  body={"step_id": "step-1", "page_name": "Solo owners"}))
        plan_a = blocks.plan_blocks(rig.FIXTURE_HTML, "solo", 0)
        self.store.put("skill06_current", records.new("stored_record", **SCOPE, kind="skill06_current", record_id=f"{RUN}:solo:A", revision=1,
                                                      body={"funnel_id": "funnel-1", "funnel_name": "Evening class", "page_id": "page-1",
                                                            "blocks": [{"name": b["name"], "place": b["place"], "bytes": b["bytes"],
                                                                        "sha256": b["sha256"], "marker": b["marker"],
                                                                        "receipt": "skill06/receipts/a.json", "file": "skill06/blocks/a.html"}
                                                                       for b in plan_a["blocks"]],
                                                            "order_ok": True, "look_passed": True, "design_system": 2,
                                                            "seo": seo_payload({"title": "Evening class", "description": "Outline your book in one evening.",
                                                                                "keywords": ["book class"], "author": "Example Company",
                                                                                "canonical": "https://www.example.com/solo"}, "")}))
        capture = self.host.keep_file(CLIENT, RUN, "split/approved-capture.json", b'{"approved": true}\n')
        self.store.put("split_capture", records.new("stored_record", **SCOPE, kind="split_capture", record_id=f"{RUN}:approved", revision=1,
                                                    body={"capture_file": capture, "approved_by": "independent-reviewer"}))
        asked = self.ask("approval.ask", {"request": {
            "kind": "traffic_routing", "action": "split.start",
            "object": {"kind": "experiment", "id": "experiment-1", "revision": 1},
            "plan": "Start the even split of the page for solo owners.", "audience": "Solo owners who clicked the ad",
            "amount": None, "expires_at": "2027-01-10T00:00:00Z", "undo": "Stop the split and keep version A."}},
            target={"kind": "experiment", "id": "experiment-1"})
        approval_id = asked["details"]["approval_id"]
        self.host.inbox.owner_decides(approval_id)
        return experiment, approval_id

    def test_w3_and_j3_the_decision_reads_the_start_the_real_split_wrote(self):
        self.ask("campaign.start", {"goal": SENTENCE})
        experiment, approval_id = self.seed_split()
        self.assertIsInstance(self.engine.decisions, DecisionCalculator)
        self.assertEqual(self.engine.started_at_of, self.engine.decisions.started_at_of)
        # a test with no recorded start waits before any number is read
        a, b = counts(700, 70, 50), counts(700, 112, 55)
        no_start = self.engine.decisions.decide(experiment, a, b, trusted(WEEK))
        self.assertEqual("wait", no_start["verdict"])
        self.assertIn("no recorded start", no_start["reason"])
        # the split starts through the composition root: the real F42 split, F25 Skill 6 and F44's reader
        started = self.ask("split.start", {"experiment_id": "experiment-1"}, target={"kind": "experiment", "id": "experiment-1"},
                           approval_refs=[approval_id])
        self.assertEqual({"A": "page-1", "B": "page-2"}, started["details"]["page_ids"])
        run = self.store.get(CLIENT, "split_run", f"{RUN}:experiment-1")
        self.assertEqual(records.time_text(self.now()), run["body"]["started_at"])
        self.assertEqual((50, 50), (run["body"]["control_traffic"], run["body"]["variant_traffic"]))
        collecting = self.store.get(CLIENT, "experiment", "experiment-1")
        self.assertEqual("collecting", collecting["state"])
        self.assertEqual(run["body"]["started_at"], self.engine.started_at_of(collecting))
        # one day after the real start the winning counts wait and name the clock
        self.now.forward(DAY)
        early = self.engine.decisions.decide(collecting, a, b, trusted(WEEK))
        self.assertEqual("wait", early["verdict"])
        self.assertIn("The clock is not ready", early["reason"])
        self.assertIn(run["body"]["started_at"], run["body"]["started_at"])
        self.assertIn("enrollment is still open until", early["reason"])
        # after the planned days the same counts give the decision
        self.now.forward(48 * DAY)
        ready = self.engine.decisions.decide(collecting, a, b, trusted(WEEK))
        self.assertEqual("recommend_b", ready["verdict"])
        self.assertEqual("B", ready["number_verdict"]["winner"])
        self.assertIn("B is ahead by", ready["reason"])
        self.assertEqual([], self.store.find(CLIENT, "decision", run_id=RUN))  # nothing decided by the walk yet


if __name__ == "__main__":
    unittest.main()

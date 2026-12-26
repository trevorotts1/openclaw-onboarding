"""F60-W1, F60-W2, F60-W3 and F60-J3: the store and the clock the composition hands to F20, F37 and F44."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from world import BINDING, CLIENT, LOCATION, RUN, SCOPE, SENTENCE, VERSION_B, WORKSPACE, World, neighbour, rig  # noqa: E402

from ufa.adapters.access import access as access_module, providers  # noqa: E402
from ufa.adapters.skill06 import blocks  # noqa: E402
from ufa.adapters.skill06.guards import seo_payload  # noqa: E402
from ufa.campaign.composition import Engine  # noqa: E402
from ufa.campaign.composition.joins import Sources  # noqa: E402
from ufa.core.contracts import contract_tests, records  # noqa: E402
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
        state = {"total": 1, "ids": ["sub-a-1"]}

        def live(client_id, run_id, period):
            return {"read_at": records.time_text(self.now()), "total": state["total"], "spend": None,
                    "ids": list(state["ids"]), "given_by_owner": False}

        self.engine.reconciliation.register_source("submissions_export", live, authoritative=True)
        first = self.engine.reconciliation.reconcile(CLIENT, RUN, WEEK)
        self.assertEqual(["convert_and_flow: not connected"], first["gaps"])
        self.assertEqual([], first["corrections"])
        used = next(iter(self.engine.reconciliation._made.values()))
        self.assertIsInstance(used, Reconciler)
        self.assertIs(used.store, self.engine.store)
        # the daily import keeps the day's reconciliation, as the scheduler does
        self.store.put("daily_reconciliation", records.new("stored_record", **SCOPE, kind="daily_reconciliation",
                                                           record_id=f"{RUN}:{WEEK['start'][:10]}", revision=1, body=first))
        state.update(total=2, ids=["sub-a-1", "sub-b-1"])
        # a fresh reconciliation, built on the same store (as after a restart), sees the correction
        fresh = Sources(self.store, self.engine.outcomes, self.engine.meta, self.now)
        fresh.register_source("submissions_export", live, authoritative=True)
        again = fresh.reconcile(CLIENT, RUN, WEEK)
        self.assertIn("submissions_export: total corrected from 1 to 2", again["corrections"])
        self.assertFalse(again["trusted"], "Convert & Flow is not connected, so a day is never trusted yet")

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
        self.host.skill6.funnel = {"domain": True, "pages": ["page-1", "page-2"]}
        plan_a = blocks.plan_blocks(rig.FIXTURE_HTML, "solo", 0)
        self.store.put("skill06_current", records.new("stored_record", **SCOPE, kind="skill06_current", record_id=f"{RUN}:solo:A", revision=1,
                                                      body={"funnel_id": "funnel-1", "funnel_name": "Evening class", "page_id": "page-1",
                                                            "blocks": [{"name": b["name"], "place": b["place"], "bytes": b["bytes"],
                                                                        "sha256": b["sha256"], "marker": b["marker"],
                                                                        "receipt": "skill06/receipts/a.json", "file": "skill06/blocks/a.html"}
                                                                       for b in plan_a["blocks"]],
                                                            "order_ok": True, "look_passed": True, "design_system": 2,
                                                            "seo": seo_payload({"title": "Evening class", "description": "Outline your book in one evening.",
                                                                                "keywords": ["evening class", "outline your", "register"], "author": "Example Company",
                                                                                "canonical": "https://www.example.com/solo"}, blocks.visible_text(rig.FIXTURE_HTML))}))
        self.host.keep_file(CLIENT, RUN, "split/experiment-1/split-finish-capture.json", b'{"approved": true}\n')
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
        ended = (datetime.strptime(run["body"]["started_at"], "%Y-%m-%dT%H:%M:%SZ")
                 + timedelta(days=collecting["stopping_rule"]["max_enrollment_days"])).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertIn(f"enrollment is still open until {ended}", early["reason"])
        # after the planned days the same counts give the decision
        self.now.forward(48 * DAY)
        ready = self.engine.decisions.decide(collecting, a, b, trusted(WEEK))
        self.assertEqual("recommend_b", ready["verdict"])
        self.assertEqual("B", ready["number_verdict"]["winner"])
        self.assertIn("B is ahead by", ready["reason"])
        self.assertEqual([], self.store.find(CLIENT, "decision", run_id=RUN))  # nothing decided by the walk yet

    def test_j1_the_real_domain_read_lets_a_split_start_or_refuses_with_the_set_up_step(self):
        """F60-J1: F02's real Access domain reader (Skill 6's funnel list) and F42's real native split, host stand-in."""
        cases = (
            ("a connected domain", [{"locationId": LOCATION, "domainId": "domain-1"}], "yes", 0),
            ("no domain", [{"locationId": LOCATION, "domainId": ""}], "no", 0),
            ("no funnel yet", [], "unknown", 0),
            ("the field is absent", [{"locationId": LOCATION}], "unknown", 0),
            ("the funnel record cannot be read", None, "unknown", 1),
            ("only a deleted funnel carries a domain",
             [{"locationId": LOCATION, "domainId": "domain-1", "deleted": True},
              {"locationId": LOCATION, "domainId": "", "deleted": False}], "no", 0),
        )
        for label, rows, connected, exit_code in cases:
            with self.subTest(label):
                self.new_box()
                self.ask("campaign.start", {"goal": SENTENCE})
                experiment, approval_id = self.seed_split()
                original = self.host.skill6.child

                def skill6(argv, environment, folder, input_text, timeout_seconds, rows=rows, exit_code=exit_code,
                           original=original):
                    payload = json.loads(input_text)
                    if payload.get("op") == "list_funnels":
                        if exit_code:
                            return {"exit_code": exit_code, "output": "", "error_output": "", "timed_out": False}
                        return {"exit_code": 0, "output": json.dumps({"ok": True, "value": rows}),
                                "error_output": "", "timed_out": False}
                    return original(argv, environment, folder, input_text, timeout_seconds)

                self.host.skill6.child = skill6
                access = self.engine.access
                access._probe = providers.operations_around(self.host)
                access._domain_reader = providers.domain_around(self.host)
                access._view_reader = providers.view_around(self.host)
                access._prereq_reader = lambda *asked: []  # the default reader looks for this machine's own keys
                asked = {"experiment_id": "experiment-1"}
                target = {"kind": "experiment", "id": "experiment-1"}
                if connected == "yes":
                    self.ask("split.start", asked, target=target, approval_refs=[approval_id])
                    self.assertEqual("collecting", self.store.get(CLIENT, "experiment", "experiment-1")["state"])
                    run = self.store.get(CLIENT, "split_run", f"{RUN}:experiment-1")
                    self.assertEqual({"A": "page-1", "B": "page-2"}, run["body"]["page_ids"])
                    self.assertTrue(any(r["op"] == "run_recipe" for r in self.host.skill6.requests))
                    step = None
                else:
                    result = self.ask("split.start", asked, target=target, approval_refs=[approval_id], state="refused")
                    self.assertEqual("missing_prerequisite", result["failure_code"])
                    step = access_module.CONNECT_DOMAIN_STEP
                    self.assertEqual((step, [step]), (result["recovery_action"], result["details"]["setup_steps"]))
                    self.assertIn("connect a domain", result["recovery_action"].lower())
                    self.assertIn("A new funnel starts without a domain", result["recovery_action"])
                    self.assertIn("your funnel, Settings, Domain, Save", result["recovery_action"])
                    self.assertEqual(experiment, self.store.get(CLIENT, "experiment", "experiment-1"))
                    for kind in ("split_draft", "split_run"):
                        self.assertIsNone(self.store.get(CLIENT, kind, f"{RUN}:experiment-1"))
                    self.assertEqual([], [r for r in self.host.skill6.requests if r["op"] == "run_recipe"])
                domain = access.cached_report(CLIENT, LOCATION, BINDING)["domain"]
                self.assertEqual((connected, step), (domain["connected"], domain["next_step"]), domain["how_read"])


VISIT_DAY = {"start": "2027-02-04T00:00:00Z", "end": "2027-02-05T00:00:00Z"}
EVENT_START = "2027-02-04T18:00:00Z"


class TestWhatAFinishedTestTaught(World):
    """The app does each job on a computer of its own: the records are the same there, the ledger's file is not."""

    def decided(self, idea, winner="A"):
        verdict = {"A": "keep_a", "B": "recommend_b"}[winner]
        example = contract_tests.example("decision", decision_id=f"decision-{idea}", experiment_id=f"test-{idea}", idea=idea, verdict=verdict)
        return self.store.put("decision", {**example, "number_verdict": {**example["number_verdict"], "winner": winner}})

    def finished(self, decision, ledger_written=True):
        test = decision["experiment_id"]
        self.store.put("test_finish", records.new("stored_record", **SCOPE, kind="test_finish", record_id=f"{RUN}:{test}", revision=1, body={
            "experiment_id": test, "decision_id": decision["decision_id"], "ledger_written": ledger_written}))

    def another_computer(self):
        folder = tempfile.TemporaryDirectory(prefix="ufa-f60-other-")
        self.addCleanup(folder.cleanup)
        return Engine(self.machine(folder.name, self.now), now=self.now, store=self.store).learning_ledger

    def test_the_next_computer_knows_every_test_that_was_finished_and_no_other(self):
        here = self.engine.learning_ledger
        self.assertEqual("B0", here.next_idea(CLIENT, "opt_in", "cold"))
        first = self.decided("B0")
        here.add(first)
        self.finished(first)
        self.assertEqual("B1", here.next_idea(CLIENT, "opt_in", "cold"))
        there = self.another_computer()
        self.assertEqual("B1", there.next_idea(CLIENT, "opt_in", "cold"), "an idea that lost is not offered again")
        self.assertEqual("B0", there.next_idea(CLIENT, "opt_in", "warm"), "it was tried on cold visitors only")
        self.assertEqual("B0", there.next_idea("client-b", "opt_in", "cold"), "nothing crosses from one client to another")
        # a decision whose test is not finished, or whose result the ledger has not taken, teaches nothing yet
        self.decided("B1")
        self.finished(self.decided("B2"), ledger_written=False)
        self.assertEqual("B1", there.next_idea(CLIENT, "opt_in", "cold"))

    def test_the_file_of_a_clients_own_computer_stays_as_it_is(self):
        here = self.engine.learning_ledger
        first = self.decided("B0", winner="B")
        here.add(first)
        self.finished(first)
        [file] = Path(self.host.run_folder(CLIENT, "learning-ledger")).rglob("ledger.jsonl")
        held = file.read_bytes()
        for _ in range(2):
            self.assertEqual("B1", here.next_idea(CLIENT, "opt_in", "cold"))
        self.assertEqual(held, file.read_bytes())

class TestCountingRealRecords(World):
    """INT1FU4: real sign-ups, payments, bookings and attendance reach the engine's counts; the ledger is not reconciled with itself."""

    def at(self, *moment):
        here = self.now()
        there = datetime(*moment, tzinfo=timezone.utc)
        self.now.forward(int((there - here).total_seconds()))
        self.assertEqual(records.time_text(self.now()), records.time_text(there))

    def form_copy(self, page_key="solo", version="A"):
        from ufa.journeys.forms import marks
        return self.store.put("form_copy", records.new(
            "stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION, run_id=RUN, kind="form_copy",
            record_id=f"{RUN}:{page_key}:{version}:copy", revision=1,
            body={"page_key": page_key, "version": version, "form_id": f"form-{page_key}-{version}",
                  "version_tag": marks.version_tag(page_key, version)}))

    def submission(self, page_key="solo", version="A", contact="contact-a", source="sub-a-1", at="2027-02-04T09:00:00Z"):
        return {"client_id": CLIENT, "workspace_id": WORKSPACE, "location_id": LOCATION, "run_id": RUN,
                "form_id": f"form-{page_key}-{version}", "source_record_id": source, "channel": "web_form",
                "state": "completed", "environment": "live", "page_key": page_key, "version": version,
                "contact_id": contact, "audience_tag": "solo", "occurred_at": at}

    def count(self, kind, given):
        """The real count script on the real composed engine and store; (exit code, the one JSON line)."""
        from ufa.campaign import composition
        from ufa.campaign.commands import count as count_script
        folder = tempfile.TemporaryDirectory(prefix="ufa-f60-count-")
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "records.json"
        path.write_text(json.dumps(given), encoding="utf-8")
        out = io.StringIO()
        with mock.patch.object(composition, "compose", return_value=self.engine), contextlib.redirect_stdout(out):
            code = count_script.main(["count", "--client", CLIENT, "--run", RUN, "--kind", kind, "--file", str(path)])
        lines = out.getvalue().splitlines()
        self.assertEqual(1, len(lines), out.getvalue())
        return code, json.loads(lines[0])

    def daily_tick(self):
        """The real scheduler job: the daily import alone for this client, its due time reached, one tick."""
        from ufa.operations.scheduler import times
        self.engine.scheduler.configure(CLIENT, opt_outs=["health_check", "weekly_report"])
        due = times.parse(self.engine.scheduler.schedule(CLIENT)["body"]["jobs"]["daily_import"]["next_due_at"])
        self.now.forward(int((due - self.now()).total_seconds()) + 1)
        return self.engine.scheduler.tick(CLIENT)

    def test_a5_a_sign_up_handed_in_twice_through_count_is_counted_once(self):
        self.ask("campaign.start", {"goal": SENTENCE})
        self.form_copy("solo", "A")
        sub = self.submission("solo", "A", "contact-a", "sub-a-1")
        code, first = self.count("sign_up", [sub])
        self.assertEqual((0, "done", 1, 1, 0), (code, first["state"], first["records"], first["counted"], first["repeated"]), first)
        code, again = self.count("sign_up", [sub])
        self.assertEqual((0, 0, 1), (code, again["counted"], again["repeated"]), again)
        self.assertEqual(1, len(self.engine.outcomes.lines(CLIENT, LOCATION, RUN)))
        # the same contact's second form record is the same registration: still one sign-up
        code, other = self.count("sign_up", [self.submission("solo", "A", "contact-a", "sub-a-2")])
        self.assertEqual((0, "duplicate", 0), (code, other["results"][0]["outcome"], other["counted"]), other)
        self.assertEqual(1, len(self.engine.outcomes.lines(CLIENT, LOCATION, RUN)))
        self.assertEqual(("A", "solo", "confirmed"), tuple(self.engine.outcomes.lines(CLIENT, LOCATION, RUN)[0][name]
                                                           for name in ("arm", "page_key", "status")))

    def test_a5_a_record_with_no_id_is_refused_by_name_and_nothing_of_it_is_counted(self):
        self.ask("campaign.start", {"goal": SENTENCE})
        self.form_copy("solo", "A")
        good = self.submission("solo", "A", "contact-a", "sub-a-1")
        no_id = {name: value for name, value in good.items() if name != "source_record_id"}
        code, said = self.count("sign_up", [no_id])
        self.assertEqual((3, "refused"), (code, said["state"]), said)
        self.assertIn("source_record_id", said["refused"][0]["why"])
        self.assertIsNone(self.engine.outcomes.lines(CLIENT, LOCATION, RUN))
        # the good record beside it is counted; the refused one never is
        code, said = self.count("sign_up", [no_id, good])
        self.assertEqual((3, 1, 1), (code, said["counted"], len(said["refused"])), said)
        self.assertEqual(1, len(self.engine.outcomes.lines(CLIENT, LOCATION, RUN)))
        # each kind names the field that is its record's own id
        payment = {"client_id": CLIENT, "workspace_id": WORKSPACE, "location_id": LOCATION, "run_id": RUN, "source": "stripe",
                   "event_type": "payment", "occurred_at": "2027-02-04T09:10:00Z", "environment": "live", "transaction_id": "txn-1",
                   "contact_id": "contact-a", "status": "succeeded", "amount": {"amount_minor": 5000, "currency": "USD"}}
        code, said = self.count("payment", [payment])
        self.assertEqual((3, "refused"), (code, said["state"]), said)
        self.assertIn("event_id", said["refused"][0]["why"])
        self.assertEqual(1, len(self.engine.outcomes.lines(CLIENT, LOCATION, RUN)))

    def test_a5_a_sign_up_handed_in_twice_through_the_daily_import_is_counted_once(self):
        self.ask("campaign.start", {"goal": SENTENCE})
        self.form_copy("solo", "A")
        sub = self.submission("solo", "A", "contact-a", "sub-a-1")
        self.host.convert_and_flow_records = lambda client_id, run_id, period: [{"kind": "sign_up", "record": dict(sub)}]
        first = self.daily_tick()
        self.assertEqual(1, len(self.engine.outcomes.lines(CLIENT, LOCATION, RUN)))
        self.assertTrue(any("1 handed over, 1 counted, 0 already counted" in line for line in first["ran"]), first["ran"])
        self.now.forward(24 * 3600)
        second = self.engine.scheduler.tick(CLIENT)
        self.assertEqual(1, len(self.engine.outcomes.lines(CLIENT, LOCATION, RUN)))
        self.assertTrue(any("1 handed over, 0 counted, 1 already counted" in line for line in second["ran"]), second["ran"])

    def test_a5_the_daily_import_says_when_the_host_hands_over_nothing_and_counts_nothing(self):
        self.ask("campaign.start", {"goal": SENTENCE})
        self.form_copy("solo", "A")
        summary = self.daily_tick()
        self.assertIsNone(self.engine.outcomes.lines(CLIENT, LOCATION, RUN))
        self.assertTrue(any("the host handed over no Convert & Flow records; nothing was counted" in line for line in summary["ran"]), summary["ran"])
        self.assertTrue(any("Sign-ups by version: not counted" in line for line in summary["ran"]), summary["ran"])

    def test_a5_a_payment_a_booking_and_an_attendance_reach_the_split_and_the_weekly_report_counts(self):
        from ufa.journeys.events import ledger as event_ledger
        self.at(2027, 2, 4, 9, 0)
        self.ask("campaign.start", {"goal": SENTENCE})
        self.form_copy("solo", "A")
        code, done = self.count("sign_up", [self.submission("solo", "A", "contact-a", "sub-a-1")])
        self.assertEqual((0, 1), (code, done["counted"]), done)
        payment = {"client_id": CLIENT, "workspace_id": WORKSPACE, "location_id": LOCATION, "run_id": RUN,
                   "event_id": "evt-pay-1", "source": "stripe", "event_type": "payment", "occurred_at": "2027-02-04T09:10:00Z",
                   "environment": "live", "transaction_id": "txn-1", "order_id": "order-1", "contact_id": "contact-a",
                   "status": "succeeded", "amount": {"amount_minor": 5000, "currency": "USD"}}
        code, paid = self.count("payment", [payment])
        self.assertEqual((0, 1, "paid"), (code, paid["counted"], paid["results"][0]["outcome"]), paid)
        code, again = self.count("payment", [payment])
        self.assertEqual((0, 0, 1), (code, again["counted"], again["repeated"]), again)
        self.engine.events.create_event({"client_id": CLIENT, "workspace_id": WORKSPACE, "location_id": LOCATION, "run_id": RUN,
                                          "event_id": "event-1", "owner_id": "owner-1", "title": "Evening class",
                                          "starts_at": EVENT_START, "zone": "America/New_York"})
        booking = {"client_id": CLIENT, "workspace_id": WORKSPACE, "location_id": LOCATION, "run_id": RUN,
                   "event_id": "event-1", "contact_id": "contact-a", "calendar_id": "calendar-1", "booking_source": "gcal",
                   "booking_record_id": "booking-1", "occurred_at": "2027-02-04T09:20:00Z"}
        code, booked = self.count("booking", [booking])
        self.assertEqual((0, 1, "confirmed"), (code, booked["counted"], booked["results"][0]["outcome"]), booked)
        code, again = self.count("booking", [booking])
        self.assertEqual((0, 0, 1, "duplicate"), (code, again["counted"], again["repeated"], again["results"][0]["outcome"]), again)
        appointment_id = "appt-" + event_ledger.key(CLIENT, LOCATION, RUN, "calendar-1", "gcal", "booking-1")
        self.at(2027, 2, 4, 19, 0)
        mark = {"client_id": CLIENT, "workspace_id": WORKSPACE, "location_id": LOCATION, "run_id": RUN,
                "appointment_id": appointment_id, "attendance_source": "check_in", "source_record_id": "att-1",
                "status": "attended", "occurred_at": "2027-02-04T19:00:00Z"}
        code, came = self.count("attendance", [mark])
        self.assertEqual((0, 1, "attended"), (code, came["counted"], came["results"][0]["outcome"]), came)
        code, again = self.count("attendance", [mark])
        self.assertEqual((0, 0, 1), (code, again["counted"], again["repeated"]), again)
        # all four are lines of the one ledger for this contact, on the sign-up's page and arm
        lines = self.engine.outcomes.lines(CLIENT, LOCATION, RUN)
        self.assertEqual(sorted([("attendance", "attended"), ("booking", "confirmed"), ("registration", "confirmed"), ("sale", "confirmed")]),
                         sorted((line["outcome_kind"], line["status"]) for line in lines))
        self.assertEqual({("solo", "A")}, {(line["page_key"], line["arm"]) for line in lines})
        self.assertEqual({"attendance": 1, "booking": 1, "registration": 1, "sale": 1},
                         self.engine.outcomes.counts(CLIENT, LOCATION, RUN)["by_kind"])
        # the split test reads them: the arm's old-enough counts carry each result
        experiment = neighbour("F42", "split_fixtures").experiment(state="planned")
        numbers = [{"version": "A", "visits": 700, "sign_ups": 1}, {"version": "B", "visits": 700, "sign_ups": 0}]
        a, b = self.engine.counting.arms(experiment, numbers, mature_before="2027-02-05T00:00:00Z")
        self.assertEqual({"registration": 1, "sale": 1, "booking": 1, "attendance": 1}, a["mature_by_kind"])
        self.assertEqual({}, b["mature_by_kind"])
        for metric, quality in (("delivery", "purchase"), ("appointment", "qualified_call"), ("tour_request", "attended_tour")):
            its_words = {**experiment, "outcome": {**experiment["outcome"], "metric": metric}, "quality": {**experiment["quality"], "metric": quality}}
            a, _ = self.engine.counting.arms(its_words, numbers, mature_before="2027-02-05T00:00:00Z")
            self.assertEqual((1, 1), (a["mature_by_kind"][metric], a["mature_by_kind"][quality]), "a test is judged in its playbook's own words")
        # the weekly report reads them too: registrations, a qualified booking, attendance and net sales
        report = self.engine.reports.compose(CLIENT, VISIT_DAY)
        figures = {figure["name"]: figure for figure in report["metrics"]}
        self.assertEqual((1, 1), (figures["registrations"]["count"], figures["registrations"]["value"]))
        self.assertEqual((1, 1), (figures["qualified_bookings"]["count"], figures["qualified_bookings"]["value"]))
        self.assertEqual((1, 1, 1.0), (figures["show_rate"]["count"], figures["show_rate"]["denominator"], figures["show_rate"]["value"]))
        self.assertEqual((1, 5000, "USD"), (figures["net_sales"]["count"], figures["net_sales"]["value"], figures["net_sales"]["currency"]))

    def test_a5_a_test_of_every_playbook_reaches_a_recommendation_and_thin_data_does_not(self):
        offers = neighbour("F10", "test_playbooks")
        self.at(2027, 2, 4, 9, 0)
        self.ask("campaign.start", {"goal": SENTENCE})
        self.engine.events.create_event({**SCOPE, "event_id": "event-1", "owner_id": "owner-1", "title": "Evening class",
                                         "starts_at": EVENT_START, "zone": "America/New_York"})
        for version in "AB":
            self.form_copy("solo", version)

        def counted(kind, given):
            code, said = self.count(kind, given)
            self.assertEqual((0, len(given)), (code, said["counted"]), said)

        def paid(who):
            counted("payment", [{**SCOPE, "event_id": f"evt-{one}", "source": "stripe", "event_type": "payment", "occurred_at": "2027-02-04T09:10:00Z",
                                 "environment": "live", "transaction_id": f"txn-{one}", "order_id": f"order-{one}", "contact_id": one,
                                 "status": "succeeded", "amount": {"amount_minor": 5000, "currency": "USD"}} for one in who])

        def came(who, status="attended"):
            counted("attendance", [{**SCOPE, "booking_record_id": f"booking-{one}", "attendance_source": "check_in", "source_record_id": f"att-{one}",
                                    "status": status, "occurred_at": "2027-02-04T19:00:00Z"} for one in who])

        counts_of_b = {}

        def verdicts(visits=1000, mature_before="2027-02-05T00:00:00Z"):
            """What the test of each playbook's own offer says of the same counted records."""
            said = {}
            for path, offer in {**offers.TestEachPath.OFFERS, "two playbooks": offers.offer("Coaching and a team workshop")}.items():
                rules = offers.rules_for(offer)
                experiment = neighbour("F42", "split_fixtures").experiment(state="collecting")
                experiment = {**experiment, "outcome": {**experiment["outcome"], "metric": rules["primary_record"]},
                              "quality": {**experiment["quality"], "metric": rules["quality_event"]}}
                a, b = self.engine.counting.arms(experiment, [{"version": "A", "visits": visits, "sign_ups": visits // 10},
                                                              {"version": "B", "visits": visits, "sign_ups": visits * 17 // 100}], mature_before=mature_before)
                counts_of_b[path] = b["mature_by_kind"].get(rules["quality_event"])
                said[path] = self.engine.decisions.decide(experiment, a, b, trusted(WEEK), started_at="2026-11-01T00:00:00Z")["verdict"]
            self.assertEqual("generic", offers.rules_for(offers.offer("Coaching and a team workshop"))["path"])
            return said

        def all_say(verdict, said):
            self.assertEqual(dict.fromkeys([*offers.PLAYBOOKS, "two playbooks"], verdict), said)

        a, b = ([f"{version}-{n}" for n in range(60)] for version in "ab")
        counted("sign_up", [self.submission("solo", one[0].upper(), one, f"sub-{one}") for one in a + b])
        counted("booking", [{**SCOPE, "event_id": "event-1", "contact_id": one, "calendar_id": "calendar-1", "booking_source": "gcal",
                             "booking_record_id": f"booking-{one}", "occurred_at": "2027-02-04T09:20:00Z"} for one in a + b])
        self.at(2027, 2, 4, 19, 0)
        all_say("wait", verdicts())  # a booking alone shows no quality
        # of A's sixty 30 pay and 30 come, 10 of them do both; of B's far fewer do
        paid(a[:30] + b[:20])
        came(a[20:50] + b[20:40])
        all_say("repair", verdicts())
        paid(b[20:30])
        came(b[40:50])
        came(b[50:], "absent")
        all_say("recommend_b", verdicts())
        self.assertEqual((30, 50, 50), (counts_of_b["workshop"], counts_of_b["generic"], counts_of_b["two playbooks"]), "who came and paid is one person")
        # the same results do not name a winner on too few visitors, or while no result is old enough
        all_say("wait", verdicts(visits=50))
        all_say("wait", verdicts(mature_before="2027-02-04T00:00:00Z"))

    def test_a5_the_unconnected_source_has_no_total_and_the_report_says_so_in_plain_words(self):
        self.ask("campaign.start", {"goal": SENTENCE})
        reconciled = self.engine.reconciliation.reconcile(CLIENT, RUN, WEEK)
        self.assertEqual({"convert_and_flow": ("missing", None, None, None, False)},
                         {row["name"]: (row["state"], row["read_at"], row["total"], row["spend"], row["given_by_owner"])
                          for row in reconciled["sources"]})
        self.assertEqual(["convert_and_flow: not connected"], reconciled["gaps"])
        self.assertEqual(([], False), (reconciled["unmatched"], reconciled["trusted"]))
        self.assertIsNone(reconciled["sources"][0]["total"])
        # a decision on an unreconciled day gets no verdict: it waits for repair
        experiment = neighbour("F42", "split_fixtures").experiment(state="collecting")
        decided = self.engine.decisions.decide(experiment, counts(700, 70, 50), counts(700, 112, 55), reconciled,
                                               started_at="2026-11-01T00:00:00Z")
        self.assertEqual(("repair", None), (decided["verdict"], decided["number_verdict"]))
        self.assertIn("convert_and_flow: not connected", decided["reason"])
        # the weekly report repeats the sentence in plain words and recommends nothing
        report = self.engine.reports.compose(CLIENT, WEEK)
        self.assertTrue(report["action"].startswith("Recommendation withheld: "), report["action"])
        self.assertIn("convert_and_flow: not connected", report["action"])
        self.assertIn("convert_and_flow: not connected", report["missing_counts"])
        self.assertEqual([("convert_and_flow", "missing")], [(row["source"], row["state"]) for row in report["freshness"]])
        text = self.host.fetch_file(CLIENT, RUN, report["text_file"]).decode("utf-8")
        self.assertIn("convert_and_flow: not connected", text)


if __name__ == "__main__":
    unittest.main()

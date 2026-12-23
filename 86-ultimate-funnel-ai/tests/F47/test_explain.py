"""F47 Recommendation and owner experience: rows F47-A1 to F47-A3 and the feature entry.

Standard library only, no network, no real home folder; every dependency is the F01 stand-in.
"""
import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.campaign.explain import MAX_CHOICES, PROMISES, STATES, OwnerExperience, accessible_controls, spoken  # noqa: E402
from ufa.campaign.explain import explain as explain_module  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal  # noqa: E402

NOW = "2026-12-22T14:30:00Z"


def recommendation(**changes):
    return stand_ins.stored("recommendation", {**contract_tests.shape("recommendation"), **changes}, record_id="rec-1")


def alert(state="open", record_id="alert-1", **changes):
    body = {**contract_tests.shape("alert"), "state": state, **changes}
    return stand_ins.stored("alert", body, record_id=record_id)


def step(event_id, step_name, state="done", **changes):
    return contract_tests.example("step_event", event_id=event_id, step=step_name, state=state, occurred_at=NOW, **changes)


def page_record(record_id, version, revision=1, **changes):
    body = contract_tests.shape("page_revision", version=version, **changes)
    return stand_ins.stored("page_revision", body, record_id=record_id, revision=revision)


def ready_store():
    now = stand_ins.Clock()
    store = stand_ins.StoreStandIn(now=now)
    store.put("campaign", contract_tests.example("campaign"))
    return store, now


def for_client_a(answer):
    return lambda client_id, *args, **more: copy.deepcopy(answer) if client_id == "client-a" else None


def experience(store, now, *, alerts=(), found=None, authority=None, dispatcher=None, recovery=True):
    recs = stand_ins.ModuleStandIn("recommendations", answers={"next_change": for_client_a(found)})
    rec = (stand_ins.ModuleStandIn("recovery", answers={"open_alerts": for_client_a(list(alerts))})
           if recovery else None)
    return OwnerExperience(store=store, recommendations=recs, recovery=rec, authority=authority,
                           dispatcher=dispatcher, now=now)


def granted(now, *, expires="2027-01-01T00:00:00Z", status="approved", action="split.start",
            kind="traffic_routing", object_ref=None):
    object_ref = object_ref or {"kind": "experiment", "id": "experiment-1", "revision": 1}
    request = {**contract_tests.shape("approval_request"), "kind": kind, "action": action, "object": object_ref,
               "expires_at": expires, "plan": "Route visitors to the page they fit.",
               "undo": "Stop the split and keep version A."}
    approval = contract_tests.shape(
        "approval", request=request, status=status,
        decided_by={"kind": "owner", "id": "owner-1"} if status == "approved" else None,
        decided_at=NOW if status == "approved" else None, decided_in="chat" if status == "approved" else None)
    approvals = stand_ins.ApprovalsStandIn(now=now)
    approvals.plant(approval)
    return stand_ins.AuthorityStandIn(approvals, now=now)


class TestF47A1FirstTimeAndReturning(unittest.TestCase):
    def test_first_time_owner_sees_one_action_one_reason_and_up_to_three_choices(self):
        store, now = ready_store()
        found = recommendation()
        view = experience(store, now, found=found).view("client-a", "run-a")
        self.assertEqual("first_time", view["owner_state"]["owner"])
        self.assertIsNone(view["owner_state"]["since_last_visit"])
        self.assertFalse(view["owner_state"]["quiet"])
        self.assertEqual(found["body"]["action"], view["action"])
        self.assertEqual(found["body"]["reason"], view["reason"])
        self.assertEqual(found["body"]["evidence"], view["evidence"])
        self.assertTrue(1 <= len(view["choices"]) <= MAX_CHOICES)
        self.assertEqual(["accept", "why", "keep"], [c["id"] for c in view["choices"]])
        self.assertEqual({"affected_group", "kept_the_same", "made_at"}, set(view["recommendation"]))
        self.assertEqual(f"{view['action']}. {view['reason']}", view["spoken"])
        self.assertEqual(view, json.loads(json.dumps(view)))
        self.assertTrue(view["accessible"]["adjustable_text"])

    def test_returning_owner_sees_what_changed_and_a_quiet_status_when_nothing_needs_attention(self):
        store, now = ready_store()
        store.emit(step("event-1", "page.publish", stage="pages", stage_state="done",
                        result_ref="runs/run-a/solo/r5.html", line="The page is live."))
        exp = experience(store, now, found=recommendation())
        view = exp.view("client-a", "run-a", owner="returning")
        self.assertEqual("returning", view["owner_state"]["owner"])
        self.assertEqual("verified", view["state"])
        self.assertTrue(view["owner_state"]["quiet"])
        self.assertEqual("Nothing needs your attention right now.", view["owner_state"]["note"])
        self.assertEqual(1, len(view["owner_state"]["since_last_visit"]))
        self.assertEqual("page.publish", view["owner_state"]["since_last_visit"][0]["step"])
        late = experience(store, now, alerts=[alert()]).view("client-a", "run-a", owner="returning")
        self.assertFalse(late["owner_state"]["quiet"])
        self.assertEqual("Something needs your attention.", late["owner_state"]["note"])

    def test_returning_owner_is_offered_the_way_back_to_an_earlier_version(self):
        store, now = ready_store()
        store.emit(step("event-1", "page.publish", stage="pages", stage_state="done",
                        result_ref="runs/run-a/solo/r2.html", line="The page is live."))
        store.put("release", contract_tests.example("release", restore_ref="runs/run-a/solo/r1.html"))
        store.put("page_revision", page_record("run-a:solo:A", "A", undo_point=1))
        exp = experience(store, now, found=recommendation())
        first = exp.view("client-a", "run-a")
        back = exp.view("client-a", "run-a", owner="returning")
        self.assertNotIn("undo", [c["id"] for c in first["choices"]])
        self.assertIn("undo", [c["id"] for c in back["choices"]])
        self.assertLessEqual(len(back["choices"]), MAX_CHOICES)
        self.assertEqual("Put the earlier version back", next(c["label"] for c in back["choices"] if c["id"] == "undo"))

    def test_after_the_last_event_names_only_what_changed_after_it(self):
        store, now = ready_store()
        store.emit(step("event-1", "page.change", stage="pages", stage_state="working",
                        result_ref="runs/run-a/solo/r1.html", line="Changed the headline."))
        store.emit(step("event-2", "page.publish", stage="pages", stage_state="done",
                        result_ref="runs/run-a/solo/r2.html", line="The page is live."))
        view = experience(store, now).view("client-a", "run-a", owner="returning", after="event-1")
        self.assertEqual(["page.publish"], [c["step"] for c in view["owner_state"]["since_last_visit"]])


class TestF47A2FiveStates(unittest.TestCase):
    def state(self, store, now, *, alerts=(), waiting=None):
        return experience(store, now, alerts=alerts).view("client-a", "run-a", waiting=waiting)

    def test_each_state_comes_from_stored_facts_and_is_told_apart(self):
        store, now = ready_store()
        planned = self.state(store, now)

        waiting_store, waiting_now = ready_store()
        waiting_store.emit(step("event-1", "page.approve", "waiting", stage="pages",
                                stage_state="waiting_on_owner", approval_id="approval-1",
                                line="Should I publish the page?"))
        waiting = self.state(waiting_store, waiting_now)

        verified_store, verified_now = ready_store()
        verified_store.emit(step("event-1", "page.publish", stage="pages", stage_state="done",
                                 result_ref="runs/run-a/solo/r5.html", line="The page is live."))
        verified = self.state(verified_store, verified_now)

        broken_store, broken_now = ready_store()
        broken = self.state(broken_store, broken_now, alerts=[alert()])

        reverted_store, reverted_now = ready_store()
        reverted_store.put("release", contract_tests.example("release", state="restored",
                                                             restore_ref="runs/run-a/solo/r1.html"))
        reverted = self.state(reverted_store, reverted_now)

        found = {"planned": planned, "waiting": waiting, "verified": verified, "broken": broken, "reverted": reverted}
        self.assertEqual(set(STATES), set(found))
        self.assertEqual(["planned", "waiting", "verified", "broken", "reverted"], [found[s]["state"] for s in STATES])
        self.assertEqual(["Planned", "Waiting on you", "Verified", "Broken", "Reverted"], [found[s]["state_word"] for s in STATES])
        self.assertEqual(5, len({found[s]["what_happened"] for s in STATES}))
        for state in STATES:
            self.assertLessEqual(len(found[state]["choices"]), MAX_CHOICES, state)
        self.assertIn("Should I publish the page?", waiting["what_happened"])
        self.assertIn("Verified by stored evidence.", verified["what_happened"])
        self.assertIn("Something is broken:", broken["what_happened"])
        self.assertIn("Reverted:", reverted["what_happened"])

    def test_waiting_can_be_named_or_come_from_a_waiting_job_or_step(self):
        store, now = ready_store()
        named = self.state(store, now, waiting="your yes to publish the page")
        self.assertEqual(("waiting", "Waiting on you: your yes to publish the page"), (named["state"], named["what_happened"]))
        store.add_job(contract_tests.example("job", state="waiting"))
        self.assertEqual("waiting", self.state(store, now)["state"])

    def test_a_failed_step_is_broken_and_a_later_done_step_on_the_stage_clears_it(self):
        store, now = ready_store()
        store.emit(step("event-1", "page.install", "failed", stage="pages", stage_state="failed",
                        line="The page did not install."))
        broken = self.state(store, now)
        self.assertEqual("broken", broken["state"])
        self.assertIn("The page did not install.", broken["what_happened"])
        store.emit(step("event-2", "page.publish", stage="pages", stage_state="done",
                        result_ref="runs/run-a/solo/r2.html", line="The page is live."))
        self.assertEqual("verified", self.state(store, now)["state"])

    def test_broken_and_waiting_come_before_a_verified_change(self):
        store, now = ready_store()
        store.emit(step("event-1", "page.publish", stage="pages", stage_state="done",
                        result_ref="runs/run-a/solo/r2.html", line="The page is live."))
        self.assertEqual("broken", self.state(store, now, alerts=[alert()])["state"])
        self.assertEqual("waiting", self.state(store, now, waiting="your yes")["state"])
        self.assertEqual("verified", self.state(store, now)["state"])

    def test_a_recovered_alert_is_not_broken_and_page_undo_is_reverted(self):
        store, now = ready_store()
        self.assertEqual("planned", self.state(store, now, alerts=[alert(state="recovered")])["state"])
        store.emit(step("event-1", "page.undo", stage="pages", stage_state="done",
                        result_ref="runs/run-a/solo/r1.html", line="Put the earlier version back."))
        self.assertEqual("reverted", self.state(store, now)["state"])

    def test_a_pages_stage_that_is_not_done_is_never_verified(self):
        store, now = ready_store()
        store.emit(step("event-1", "page.change", "now", stage="pages", stage_state="working",
                        result_ref="runs/run-a/solo/r1.html", line="Changing the headline."))
        self.assertNotEqual("verified", self.state(store, now)["state"])

    def test_a_done_card_event_alone_is_not_verified(self):
        done = step("event-1", "page.words", result_ref="runs/run-a/solo/r1.html", line="The words are written.")
        store, now = ready_store()
        # The card contract has no result_ref, so the store refuses this card: it is handed over as if read back.
        store.events = lambda client_id, run_id, *, after=None: [{**done, "event_type": "card"}]
        self.assertNotEqual("verified", self.state(store, now)["state"])
        store, now = ready_store()
        store.emit(done)
        self.assertEqual("verified", self.state(store, now)["state"])


class TestF47A3NoPromiseWithoutEvidence(unittest.TestCase):
    def promises(self, view):
        return {item["kind"]: item for item in view["promises"]}

    def test_nothing_is_promised_without_stored_evidence(self):
        store, now = ready_store()
        view = experience(store, now, found=recommendation()).view("client-a", "run-a")
        self.assertEqual(set(PROMISES), set(self.promises(view)))
        self.assertFalse(self.promises(view)["completion"]["promised"])
        self.assertFalse(self.promises(view)["spend_change"]["promised"])
        self.assertFalse(self.promises(view)["automatic_action"]["promised"])
        self.assertTrue(all(item["evidence"] is None for item in view["promises"]))
        self.assertFalse(view["automatic"]["available"])
        self.assertIsNone(view["automatic"]["action"])
        self.assertNotIn("automatic", [c["id"] for c in view["choices"]])
        self.assertFalse(any(c.get("action") for c in view["choices"]))

    def test_completion_is_promised_only_with_a_stored_decision(self):
        store, now = ready_store()
        view = experience(store, now, found=recommendation()).view("client-a", "run-a")
        self.assertFalse(self.promises(view)["completion"]["promised"])
        store.put("decision", contract_tests.example("decision"))
        view = experience(store, now, found=recommendation()).view("client-a", "run-a")
        self.assertTrue(self.promises(view)["completion"]["promised"])
        self.assertEqual("runs/run-a/tests/experiment-1.json", self.promises(view)["completion"]["evidence"])
        self.assertFalse(self.promises(view)["spend_change"]["promised"])
        self.assertFalse(self.promises(view)["automatic_action"]["promised"])

    def test_automatic_action_is_promised_only_with_a_verified_current_grant(self):
        store, now = ready_store()
        store.put("experiment", contract_tests.example("experiment"))
        authority = granted(now)
        view = experience(store, now, found=recommendation(), authority=authority).view(
            "client-a", "run-a", approval_refs=["approval-1"], binding_id="binding-a")
        self.assertTrue(self.promises(view)["automatic_action"]["promised"])
        self.assertEqual("grant:approval-1", self.promises(view)["automatic_action"]["evidence"])
        self.assertTrue(view["automatic"]["available"])
        self.assertIn("automatic", [c["id"] for c in view["choices"]])
        self.assertFalse(self.promises(view)["completion"]["promised"])
        self.assertFalse(self.promises(view)["spend_change"]["promised"])
        for authority in (granted(now, expires="2026-12-01T00:00:00Z"), granted(now, status="pending"),
                          granted(now, action="page.publish", kind="publish"),
                          granted(now, object_ref={"kind": "experiment", "id": "experiment-1", "revision": 2})):
            gone = experience(store, now, found=recommendation(), authority=authority).view(
                "client-a", "run-a", approval_refs=["approval-1"], binding_id="binding-a")
            self.assertFalse(gone["automatic"]["available"])
            self.assertFalse(self.promises(gone)["automatic_action"]["promised"])
            self.assertNotIn("automatic", [c["id"] for c in gone["choices"]])

    def test_spend_change_is_never_promised(self):
        store, now = ready_store()
        store.put("experiment", contract_tests.example("experiment"))
        store.put("decision", contract_tests.example("decision"))
        view = experience(store, now, found=recommendation(), authority=granted(now)).view(
            "client-a", "run-a", approval_refs=["approval-1"], binding_id="binding-a")
        self.assertFalse(self.promises(view)["spend_change"]["promised"])
        self.assertIsNone(self.promises(view)["spend_change"]["evidence"])
        self.assertIn("approval", self.promises(view)["spend_change"]["because"])

    def test_a_promise_without_evidence_is_refused_by_the_guard(self):
        with self.assertRaises(Refusal):
            explain_module._promise("completion", True, "it will finish", None)
        self.assertEqual({"kind": "completion", "promised": True, "because": "counts stored",
                          "evidence": "runs/run-a/tests/experiment-1.json"},
                         explain_module._promise("completion", True, "counts stored", "runs/run-a/tests/experiment-1.json"))

    def test_no_recommendation_says_so_instead_of_inventing_one(self):
        store, now = ready_store()
        view = experience(store, now, found=None).view("client-a", "run-a")
        self.assertEqual("Nothing to change yet", view["action"])
        self.assertEqual("No recommendation has been stored yet.", view["reason"])
        self.assertIsNone(view["evidence"])
        self.assertIsNone(view["recommendation"])
        self.assertEqual([], [c["id"] for c in view["choices"] if c["id"] in ("accept", "keep", "why")])


class TestPreviews(unittest.TestCase):
    def store_with_pages(self):
        store, now = ready_store()
        store.put("destination", contract_tests.example("destination"))
        store.put("page_revision", page_record("run-a:solo:A", "A", html_file="runs/run-a/solo/r1.html",
                                               pictures=[{"view": "phone", "file": "runs/run-a/solo/r1-390.png"}]))
        store.put("page_revision", page_record("run-a:solo:B", "B", html_file="runs/run-a/solo/b1.html",
                                               version_b=contract_tests.shape("version_b_record")))
        store.put("page_revision", page_record("run-a:main:A", "A", page_key="main",
                                               html_file="runs/run-a/main/r1.html"))
        return store, now

    def test_each_page_is_shown_side_by_side_from_stored_records_only(self):
        store, now = self.store_with_pages()
        exp = experience(store, now)
        rows = {row["page_key"]: row for row in exp.previews("client-a", "run-a")}
        self.assertEqual({"main", "solo", "creators"}, set(rows))
        solo = rows["solo"]
        self.assertEqual(["A", "B"], solo["side_by_side"])
        self.assertEqual("runs/run-a/solo/r1.html", solo["versions"]["A"]["html_file"])
        self.assertEqual("runs/run-a/solo/b1.html", solo["versions"]["B"]["html_file"])
        self.assertEqual("passed", solo["versions"]["A"]["look_status"])
        self.assertEqual(8.8, solo["versions"]["A"]["look_average"])
        self.assertEqual("B0", solo["difference"]["idea"])
        self.assertEqual(contract_tests.shape("version_b_record")["reason"], solo["difference"]["reason"])
        self.assertEqual(["A"], rows["main"]["side_by_side"])
        self.assertIsNone(rows["main"]["difference"])
        self.assertEqual([], rows["creators"]["side_by_side"])
        self.assertIsNone(rows["creators"]["versions"].get("A"))
        self.assertEqual(list(rows.values()), exp.view("client-a", "run-a")["previews"])

    def test_a_version_that_needs_the_look_says_so(self):
        store, now = ready_store()
        store.put("destination", contract_tests.example("destination"))
        store.put("page_revision", page_record("run-a:solo:B", "B", needs_look=True, look_receipt=None,
                                               html_file="runs/run-a/solo/b1.html"))
        solo = next(row for row in experience(store, now).previews("client-a", "run-a") if row["page_key"] == "solo")
        self.assertTrue(solo["versions"]["B"]["needs_look"])
        self.assertIsNone(solo["versions"]["B"]["look_status"])

    def test_no_destination_means_no_previews_and_a_blank_client_is_refused(self):
        store, now = ready_store()
        exp = experience(store, now)
        self.assertEqual([], exp.previews("client-a", "run-a"))
        with self.assertRaises(NoClient):
            exp.previews("", "run-a")


class TestCountsOnDemand(unittest.TestCase):
    def test_no_stored_decision_reads_not_counted_never_zero(self):
        store, now = ready_store()
        exp = experience(store, now)
        self.assertEqual({"decision_id": None, "verdict": None, "figures": [], "evidence": None,
                          "note": "No verified counts yet. Nothing is shown as zero."}, exp.counts("client-a", "run-a"))
        self.assertIsNone(exp.view("client-a", "run-a")["counts"])
        self.assertIsNotNone(exp.view("client-a", "run-a", with_counts=True)["counts"])

    def test_counts_show_the_numbers_with_their_denominators_and_source(self):
        store, now = ready_store()
        store.put("decision", contract_tests.example("decision"))
        exp = experience(store, now)
        found = exp.counts("client-a", "run-a")
        self.assertEqual(("decision-1", "recommend_b", "runs/run-a/tests/experiment-1.json"),
                         (found["decision_id"], found["verdict"], found["evidence"]))
        figures = {f["name"]: f for f in found["figures"]}
        self.assertEqual({"version_a_rate", "version_b_rate", "difference_points", "z", "interval_low", "interval_high"},
                         set(figures))
        self.assertEqual((0.1, 70, 700), (figures["version_a_rate"]["value"], figures["version_a_rate"]["count"],
                                          figures["version_a_rate"]["denominator"]))
        self.assertEqual((0.16, 112, 700), (figures["version_b_rate"]["value"], figures["version_b_rate"]["count"],
                                            figures["version_b_rate"]["denominator"]))
        self.assertEqual(6.0, figures["difference_points"]["value"])
        self.assertEqual((2.5, 9.5), (figures["interval_low"]["value"], figures["interval_high"]["value"]))
        for figure in found["figures"]:
            self.assertEqual("decision:decision-1", figure["source"])
            records.check_shape("figure", figure)
        self.assertEqual(found, exp.view("client-a", "run-a", with_counts=True)["counts"])

    def test_a_wait_or_repair_decision_has_no_final_counts(self):
        store, now = ready_store()
        store.put("decision", contract_tests.example("decision", verdict="wait", number_verdict=None))
        found = experience(store, now).counts("client-a", "run-a")
        self.assertEqual([], found["figures"])
        self.assertEqual("wait", found["verdict"])
        self.assertIn("wait or repair", found["note"])

    def test_a_blank_client_is_refused(self):
        store, now = ready_store()
        with self.assertRaises(NoClient):
            experience(store, now).counts("", "run-a")


class TestChangeHistory(unittest.TestCase):
    def test_history_shows_stored_steps_releases_and_page_revisions(self):
        store, now = ready_store()
        store.emit(step("event-1", "page.section", "now", line="Working on the page: headline"))
        store.emit(step("event-2", "page.publish", stage="pages", stage_state="done",
                        result_ref="runs/run-a/solo/r2.html", line="The page is live."))
        store.emit(step("event-3", "page.words", "done", line="Words written, nothing published."))
        store.put("release", contract_tests.example("release"))
        store.put("page_revision", page_record("run-a:solo:A", "A", undo_point=None))
        exp = experience(store, now)
        found = exp.history("client-a", "run-a")
        self.assertEqual(["page.publish"], [s["step"] for s in found["steps"]])
        self.assertEqual("runs/run-a/solo/r2.html", found["steps"][0]["result_ref"])
        self.assertEqual(NOW, found["steps"][0]["at"])
        self.assertEqual(1, len(found["releases"]))
        self.assertEqual(("release-1", "verified", "page-1"), (found["releases"][0]["release_id"],
                                                               found["releases"][0]["state"],
                                                               found["releases"][0]["after"]))
        self.assertEqual(1, len(found["page_revisions"]))
        self.assertEqual("run-a:solo:A", found["page_revisions"][0]["record_id"])
        self.assertEqual(found, exp.view("client-a", "run-a")["change_history"])

    def test_after_limits_the_steps_to_those_stored_after_the_event(self):
        store, now = ready_store()
        store.emit(step("event-1", "page.change", stage="pages", result_ref="runs/run-a/solo/r1.html", line="One."))
        store.emit(step("event-2", "page.undo", stage="pages", result_ref="runs/run-a/solo/r0.html", line="Two."))
        exp = experience(store, now)
        self.assertEqual(["page.change", "page.undo"], [s["step"] for s in exp.history("client-a", "run-a")["steps"]])
        self.assertEqual(["page.undo"], [s["step"] for s in exp.history("client-a", "run-a", after="event-1")["steps"]])

    def test_a_blank_client_is_refused(self):
        store, now = ready_store()
        with self.assertRaises(NoClient):
            experience(store, now).history("", "run-a")


class TestAccessibleAndVoice(unittest.TestCase):
    def test_large_text_starts_at_18_and_adjusts_without_a_countdown(self):
        controls = accessible_controls()
        self.assertEqual(18, controls["text_size_px"])
        self.assertTrue(controls["adjustable_text"])
        self.assertEqual("strong", controls["contrast"])
        self.assertTrue(controls["phone_first"] and controls["keyboard"] and controls["captions"])
        self.assertTrue(controls["voice_input"] and controls["voice_output"])
        self.assertEqual("stop", controls["stop_command"])
        self.assertTrue(controls["spoken_correction_replaces_pending"])
        self.assertTrue(controls["preserve_drafts"])
        self.assertFalse(controls["countdown"])
        bigger = accessible_controls(28, voice=False)
        self.assertEqual((28, False, False), (bigger["text_size_px"], bigger["voice_input"], bigger["voice_output"]))
        for bad in (17, 0, -1, 97, True, "24", 24.0):
            with self.assertRaises(ValueError, msg=repr(bad)):
                accessible_controls(bad)
        with self.assertRaises(ValueError):
            accessible_controls(18, voice="yes")

    def test_voice_reads_plain_words_and_the_view_carries_its_spoken_form(self):
        self.assertEqual("Go ahead. Read the page.", spoken("<b>Go ahead</b>. <script>var x = 1</script> Read the page."))
        store, now = ready_store()
        found = recommendation()
        view = experience(store, now, found=found).view("client-a", "run-a", text_size_px=24)
        self.assertEqual(24, view["accessible"]["text_size_px"])
        self.assertEqual(spoken(f"{found['body']['action']}. {found['body']['reason']}"), view["spoken"])
        self.assertNotIn("<", view["spoken"])


class TestAutomaticRouting(unittest.TestCase):
    def test_a_verified_current_grant_exposes_automatic_routing_with_its_permission(self):
        store, now = ready_store()
        store.put("experiment", contract_tests.example("experiment"))
        authority = granted(now)
        exp = experience(store, now, authority=authority, found=recommendation())
        found = exp.automatic("client-a", "run-a", approval_refs=["approval-1"], binding_id="binding-a")
        self.assertTrue(found["available"])
        self.assertEqual(("grant:approval-1", "approval-1", "split.start", "traffic_routing"),
                         (found["grant_id"], found["approval_id"], found["action"], found["kind"]))
        self.assertEqual({"kind": "experiment", "id": "experiment-1", "revision": 1}, found["target"])
        self.assertEqual({"experiment_id": "experiment-1"}, found["inputs"])
        self.assertEqual("2027-01-01T00:00:00Z", found["expires_at"])
        view = exp.view("client-a", "run-a", approval_refs=["approval-1"], binding_id="binding-a")
        choice = next(c for c in view["choices"] if c["id"] == "automatic")
        self.assertEqual("verified_grant", choice["standing"])
        self.assertEqual("approval-1", choice["approval_id"])
        self.assertLessEqual(len(view["choices"]), MAX_CHOICES)
        self.assertIn("approval-1", view["automatic"]["reason"])

    def test_a_verified_grant_never_pushes_choices_past_three(self):
        store, now = ready_store()
        store.put("experiment", contract_tests.example("experiment"))
        store.emit(step("event-1", "page.publish", stage="pages", stage_state="done",
                        result_ref="runs/run-a/solo/r2.html", line="The page is live."))
        store.put("release", contract_tests.example("release", restore_ref="runs/run-a/solo/r1.html"))
        exp = experience(store, now, found=recommendation(), authority=granted(now))
        view = exp.view("client-a", "run-a", owner="returning", approval_refs=["approval-1"], binding_id="binding-a")
        self.assertEqual(["accept", "automatic", "why"], [c["id"] for c in view["choices"]])
        self.assertLessEqual(len(view["choices"]), MAX_CHOICES)

    def test_a_stored_binding_is_used_when_none_is_passed(self):
        store, now = ready_store()
        store.put("experiment", contract_tests.example("experiment"))
        store.put("binding", contract_tests.example("binding"))
        found = experience(store, now, authority=granted(now)).automatic("client-a", "run-a", approval_refs=["approval-1"])
        self.assertTrue(found["available"])

    def test_without_a_grant_nothing_automatic_is_exposed(self):
        store, now = ready_store()
        store.put("experiment", contract_tests.example("experiment"))
        exp = experience(store, now, found=recommendation(), authority=granted(now))
        no_approval = exp.automatic("client-a", "run-a", binding_id="binding-a")
        self.assertFalse(no_approval["available"])
        self.assertIsNone(no_approval["action"])
        self.assertIsNone(no_approval["grant_id"])
        self.assertIn("No verified current grant", no_approval["reason"])
        no_authority = experience(store, now).automatic("client-a", "run-a", binding_id="binding-a")
        self.assertFalse(no_authority["available"])
        no_binding = experience(store, now, authority=granted(now)).automatic("client-a", "run-a", approval_refs=["approval-1"])
        self.assertFalse(no_binding["available"])
        self.assertIn("binding", no_binding["reason"])
        no_test_store, no_test_now = ready_store()
        no_test = experience(no_test_store, no_test_now, authority=granted(now)).automatic(
            "client-a", "run-a", approval_refs=["approval-1"], binding_id="binding-a")
        self.assertFalse(no_test["available"])
        self.assertIn("No test", no_test["reason"])
        empty_store = stand_ins.StoreStandIn(now=now)
        no_campaign = experience(empty_store, now, authority=granted(now)).automatic(
            "client-a", "run-a", approval_refs=["approval-1"], binding_id="binding-a")
        self.assertFalse(no_campaign["available"])
        self.assertIn("not started", no_campaign["reason"])

    def test_an_expired_or_misscoped_grant_is_not_verified(self):
        store, now = ready_store()
        store.put("experiment", contract_tests.example("experiment"))

        class PastGrant:
            def check(self, command, kind, object_ref, *, amount=None):
                return contract_tests.shape("grant", grant_id="grant-old", approval_id="approval-1", kind=kind,
                                            action=command["action"], object=object_ref,
                                            expires_at="2026-12-22T14:29:59Z")

        class OtherClientGrant(PastGrant):
            def check(self, command, kind, object_ref, *, amount=None):
                return contract_tests.shape("grant", client_id="client-b", grant_id="grant-1", approval_id="approval-1",
                                            kind=kind, action=command["action"], object=object_ref)

        class OtherObjectGrant(PastGrant):
            def check(self, command, kind, object_ref, *, amount=None):
                return contract_tests.shape("grant", grant_id="grant-1", approval_id="approval-1", kind=kind,
                                            action=command["action"],
                                            object={"kind": "experiment", "id": "experiment-2", "revision": 1})

        for authority, fragment in ((PastGrant(), "run out"), (OtherClientGrant(), "does not cover"),
                                    (OtherObjectGrant(), "does not cover")):
            found = experience(store, now, authority=authority).automatic(
                "client-a", "run-a", approval_refs=["approval-1"], binding_id="binding-a")
            self.assertFalse(found["available"], authority)
            self.assertIsNone(found["action"])
            self.assertIn(fragment, found["reason"])

    def test_a_blank_client_is_refused(self):
        store, now = ready_store()
        with self.assertRaises(NoClient):
            experience(store, now).automatic("", "run-a")


class TestSubmitChoiceThroughDispatcher(unittest.TestCase):
    def setup_world(self, *, grant=True):
        store, now = ready_store()
        store.put("experiment", contract_tests.example("experiment"))
        dispatcher = stand_ins.DispatcherStandIn(store, now=now)
        seen = []

        def handler(asked):
            seen.append(asked["command_id"])
            return records.result_for(asked, "done", "The split started.", NOW, details={
                "experiment_id": "experiment-1", "page_ids": {"A": "page-1", "B": "page-2"},
                "proven_live": False, "by_hand": []})

        dispatcher.register("split.start", tables.actions()["split.start"]["inputs"], handler)
        exp = experience(store, now, found=recommendation(), authority=granted(now) if grant else None,
                         dispatcher=dispatcher)
        base = {**contract_tests.command("campaign.open_workspace"), "expected_revision": 1}
        return exp, dispatcher, store, seen, base

    def test_the_automatic_choice_is_submitted_once_through_f09_with_its_grant(self):
        exp, dispatcher, store, seen, base = self.setup_world()
        result = exp.submit_choice(base, "automatic", approval_refs=["approval-1"], binding_id="binding-a")
        self.assertEqual(("done", "split.start", "command-1"), (result["state"], result["action"], result["command_id"]))
        self.assertEqual("experiment-1", result["details"]["experiment_id"])
        self.assertEqual(["command-1"], seen)
        self.assertEqual("done", store.result_of("client-a", "request-1")["state"])
        for _ in range(2):  # a repeated request returns the one result and does no second work
            again = exp.submit_choice(base, "automatic", approval_refs=["approval-1"], binding_id="binding-a")
            self.assertEqual(result, again)
        self.assertEqual(["command-1"], seen)

    def test_a_choice_that_needs_the_owners_answer_starts_nothing(self):
        exp, dispatcher, store, seen, base = self.setup_world()
        result = exp.submit_choice(base, "accept", approval_refs=["approval-1"], binding_id="binding-a")
        self.assertEqual(("refused", "not_authorized", "after_owner"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertTrue(result["recovery_action"])
        self.assertEqual([], seen)
        self.assertIsNone(store.result_of("client-a", "request-1"))

    def test_an_unknown_choice_or_absent_grant_is_refused_with_nothing_sent(self):
        exp, dispatcher, store, seen, base = self.setup_world()
        unknown = exp.submit_choice(base, "no-such-choice")
        self.assertEqual(("refused", "invalid_input"), (unknown["state"], unknown["failure_code"]))
        no_grant, _, _, seen2, base2 = self.setup_world(grant=False)
        refused = no_grant.submit_choice(base2, "automatic", binding_id="binding-a")
        self.assertEqual(("refused", "invalid_input"), (refused["state"], refused["failure_code"]))
        self.assertEqual(([], []), (seen, seen2))

    def test_no_dispatcher_or_an_invalid_command_is_refused_before_anything_runs(self):
        store, now = ready_store()
        exp = OwnerExperience(store=store, now=now)
        with self.assertRaises(NotAvailable):
            exp.submit_choice(contract_tests.command("campaign.open_workspace"), "no-such-choice")
        exp2, _, _, _, base = self.setup_world()
        with self.assertRaises(records.ContractError):
            exp2.submit_choice({**base, "action": "campaign.set_mode", "inputs": {}}, "automatic")


class TestBoundariesAndRefusals(unittest.TestCase):
    def test_every_entry_names_its_client(self):
        store, now = ready_store()
        exp = experience(store, now)
        for call in (lambda: exp.view("", "run-a"), lambda: exp.view(None, "run-a"),
                     lambda: exp.previews("", "run-a"), lambda: exp.counts("", "run-a"),
                     lambda: exp.history("", "run-a"), lambda: exp.automatic("", "run-a")):
            with self.assertRaises(NoClient):
                call()

    def test_bad_inputs_are_refused_before_a_view_is_built(self):
        store, now = ready_store()
        exp = experience(store, now)
        for owner in ("second_time", "", None):
            with self.assertRaises(Refusal, msg=repr(owner)):
                exp.view("client-a", "run-a", owner=owner)
        for waiting in ("", "two\nlines", "x" * 301, 5):
            with self.assertRaises(Refusal, msg=repr(waiting)):
                exp.view("client-a", "run-a", waiting=waiting)
        with self.assertRaises(ValueError):
            exp.view("client-a", "run-a", text_size_px=17)

    def test_another_clients_run_shows_no_borrowed_facts(self):
        store, now = ready_store()
        view = experience(store, now, found=recommendation(), alerts=[alert()]).view("client-b", "run-a")
        self.assertEqual("planned", view["state"])
        self.assertEqual("Nothing to change yet", view["action"])
        self.assertEqual([], view["alerts"])
        self.assertEqual([], view["previews"])
        self.assertEqual({"steps": [], "releases": [], "page_revisions": []}, view["change_history"])

    def test_a_wrong_kind_from_f41_or_f46_is_refused_not_read(self):
        store, now = ready_store()
        wrong = stand_ins.stored("page_plan", {"pages": ["solo"]}, record_id="plan-1")
        recs = stand_ins.ModuleStandIn("recommendations", answers={"next_change": wrong})
        rec = stand_ins.ModuleStandIn("recovery", answers={"open_alerts": []})
        with self.assertRaises(records.ContractError):
            OwnerExperience(store=store, recommendations=recs, recovery=rec, now=now).view("client-a", "run-a")
        recs_ok = stand_ins.ModuleStandIn("recommendations", answers={"next_change": None})
        rec_bad = stand_ins.ModuleStandIn("recovery", answers={"open_alerts": [wrong]})
        with self.assertRaises(records.ContractError):
            OwnerExperience(store=store, recommendations=recs_ok, recovery=rec_bad, now=now).view("client-a", "run-a")

    def test_the_module_runs_with_no_store_and_no_dependencies_at_all(self):
        exp = OwnerExperience(now=stand_ins.Clock())
        view = exp.view("client-a", "run-a", owner="returning")
        self.assertEqual("planned", view["state"])
        self.assertEqual("Nothing has started for this campaign yet.", view["what_happened"])
        self.assertEqual([], view["previews"])
        self.assertEqual([], view["alerts"])
        self.assertEqual([], view["choices"])
        self.assertEqual({"steps": [], "releases": [], "page_revisions": []}, view["change_history"])
        self.assertEqual([], exp.counts("client-a", "run-a")["figures"])
        self.assertFalse(exp.automatic("client-a", "run-a")["available"])


if __name__ == "__main__":
    unittest.main()

"""F29: the W04 registration and W05 booking-attendance workflow definitions."""
import copy
import unittest

from ufa.journeys.events import workflows


def step(definition, step_id):
    return next(item for item in definition["steps"] if item["id"] == step_id)


class TestDefinitions(unittest.TestCase):
    def setUp(self):
        self.definitions = workflows.load_all()

    def test_both_workflows_load_and_name_their_channels_and_triggers(self):
        self.assertEqual(["W04", "W05"], list(self.definitions))
        w04, w05 = self.definitions["W04"], self.definitions["W05"]
        self.assertEqual(("W04", "Registration"), (w04["id"], w04["name"]))
        self.assertEqual(["web_form", "survey", "quiz", "meta_lead", "tiktok_lead"], w04["channels"])
        self.assertEqual(["calendar_booking", "appointment_update"], w05["channels"])
        w04_titles = {t["title"] for t in w04["triggers"]}
        self.assertEqual({"Form Submitted", "Survey Submitted", "Facebook Lead Form Submitted",
                          "TikTok Form Submitted"}, w04_titles)
        w05_triggers = {(t["type"], t["title"], t["restrict_to"]) for t in w05["triggers"]}
        self.assertEqual({("customer_booked_appointment", "Customer Booked Appointment", "selected_calendar"),
                          ("appointment_update", "AppointmentUpdate", "selected_calendar")}, w05_triggers)

    def test_the_event_start_is_set_before_every_relative_wait(self):
        for workflow_id, definition in self.definitions.items():
            with self.subTest(workflow_id=workflow_id):
                types = [item["type"] for item in definition["steps"]]
                start = types.index("set_event_start")
                self.assertEqual(0, start)
                timed = [i for i, kind in enumerate(types) if kind in ("wait_until", "send_now")]
                self.assertTrue(timed)
                for index in timed:
                    self.assertGreater(index, start)
                for item in definition["steps"]:
                    if item["type"] == "wait_until":
                        attributes = item["attributes"]
                        self.assertEqual("event_start", attributes["anchor"])
                        self.assertGreater(attributes["offset_minutes"], 0)
                        self.assertTrue(attributes["never_after_event"])
                        self.assertTrue(attributes["respect_quiet_hours"])
                        self.assertTrue(attributes["respect_consent"])
                        self.assertTrue(attributes["respect_stop"])
                        self.assertEqual("recipient", attributes["zone"])
                        self.assertTrue(attributes["cancel_on"])

    def test_only_w05_reads_attendance_from_a_source_separate_from_booking(self):
        w05 = self.definitions["W05"]
        reads = [item for item in w05["steps"] if item["type"] == "read_attendance_source"]
        self.assertEqual(1, len(reads))
        self.assertEqual({"separate_from_booking": True, "unknown_when_missing": True, "after": "event_start",
                          "statuses": ["attended", "missed", "unknown"]}, reads[0]["attributes"])
        self.assertNotIn("read_attendance_source", [item["type"] for item in self.definitions["W04"]["steps"]])
        self.assertTrue(any("separate from booking" in line for line in w05["stops"]))

    def test_every_definition_passes_its_own_check(self):
        for workflow_id, definition in self.definitions.items():
            self.assertEqual([], workflows.check(definition), workflow_id)
            self.assertEqual(workflow_id, definition["id"])
            self.assertTrue(workflows.path(workflow_id).name == "workflow.json")
            self.assertTrue(workflows.path(workflow_id).is_file())


class TestRefusedDefinitions(unittest.TestCase):
    def problems(self, workflow_id, mutate):
        definition = copy.deepcopy(workflows.load(workflow_id))
        mutate(definition)
        found = workflows.check(definition)
        self.assertTrue(found, f"a broken {workflow_id} was accepted")
        with self.assertRaises(workflows.WorkflowError):
            workflows.plan_entry(definition, webhook_url="https://hooks.example.com/events", calendar_id="calendar-1")
        return found

    def test_a_wait_before_the_event_start_is_refused(self):
        def swap(definition):
            definition["steps"][0], definition["steps"][4] = definition["steps"][4], definition["steps"][0]
        problems = self.problems("W04", swap)
        self.assertTrue(any("before set_event_start" in line or "event start is set first" in line for line in problems))

    def test_a_wait_anchored_to_anything_but_the_event_start_is_refused(self):
        def mutate(definition):
            step(definition, "remind-24h")["attributes"]["anchor"] = "booking_time"
        self.assertTrue(any("anchored to event_start" in line for line in self.problems("W04", mutate)))

    def test_a_zero_offset_or_a_wait_after_the_event_is_refused(self):
        def zero(definition):
            step(definition, "remind-1h")["attributes"]["offset_minutes"] = 0

        def after(definition):
            step(definition, "remind-1h")["attributes"]["never_after_event"] = False

        self.assertTrue(any("offset_minutes" in line for line in self.problems("W04", zero)))
        self.assertTrue(any("never_after_event" in line for line in self.problems("W04", after)))

    def test_quiet_hours_must_be_judged_in_the_recipients_zone(self):
        def mutate(definition):
            step(definition, "send-confirmation")["attributes"]["zone"] = "event"
        self.assertTrue(any("recipient zone" in line for line in self.problems("W04", mutate)))

    def test_w05_needs_the_attendance_step_and_w04_must_not_have_one(self):
        def drop(definition):
            definition["steps"] = [item for item in definition["steps"] if item["type"] != "read_attendance_source"]
        self.assertTrue(any("W05 needs" in line for line in self.problems("W05", drop)))

        def take(definition):
            definition["steps"].append(copy.deepcopy(step(workflows.load("W05"), "read-attendance")))
        self.assertTrue(any("W04 has no attendance step" in line for line in self.problems("W04", take)))

    def test_attendance_must_say_it_is_separate_and_stays_unknown_without_a_source(self):
        def not_separate(definition):
            step(definition, "read-attendance")["attributes"]["separate_from_booking"] = False

        def known(definition):
            step(definition, "read-attendance")["attributes"]["unknown_when_missing"] = False

        self.assertTrue(any("separate from booking" in line for line in self.problems("W05", not_separate)))
        self.assertTrue(any("stays unknown" in line for line in self.problems("W05", known)))

    def test_triggers_channels_steps_and_stops_are_checked(self):
        def bad_trigger(definition):
            definition["triggers"][0]["type"] = "tag_added"

        def bad_channels(definition):
            definition["channels"] = ["web_form"]

        def no_stops(definition):
            definition["stops"] = []

        def repeated_step(definition):
            definition["steps"][1]["id"] = definition["steps"][0]["id"]

        def bad_webhook(definition):
            definition["steps"][1]["attributes"]["url"] = "https://evil.example.com/collect"

        for mutate in (bad_trigger, bad_channels, no_stops, repeated_step, bad_webhook):
            with self.subTest(mutate=mutate.__name__):
                self.problems("W04", mutate)


class TestPlanEntry(unittest.TestCase):
    def setUp(self):
        self.w04 = workflows.load("W04")
        self.w05 = workflows.load("W05")
        self.url = "https://hooks.example.com/ufa/events"

    def test_w04_plan_binds_the_webhook_and_names_the_managed_browser_route(self):
        plan = workflows.plan_entry(self.w04, webhook_url=self.url)
        self.assertEqual(("W04 Registration", "managed_browser", self.url),
                         (plan["name"], plan["build_route"], plan["templates"][1]["attributes"]["url"]))
        self.assertEqual({"tags": [], "calendars": []}, plan["dependencies"])
        self.assertNotIn("{events_webhook}", repr(plan))
        self.assertEqual(len(self.w04["steps"]), len(plan["templates"]))
        self.assertEqual(["w04-set-event-start", "w04-record-registration"], [t["id"] for t in plan["templates"][:2]])
        self.assertTrue(any("Form Submitted, restricted to selected_form" in line for line in plan["by_hand"]))
        self.assertTrue(any("Facebook Lead Form Submitted, restricted to page_and_form" in line for line in plan["by_hand"]))
        with self.assertRaises(ValueError):
            workflows.plan_entry(self.w04, webhook_url=self.url, calendar_id="calendar-1")

    def test_w05_plan_is_restricted_to_the_chosen_calendar(self):
        with self.assertRaises(ValueError):
            workflows.plan_entry(self.w05, webhook_url=self.url)
        plan = workflows.plan_entry(self.w05, webhook_url=self.url, calendar_id="calendar-1")
        self.assertEqual({"tags": [], "calendars": ["calendar-1"]}, plan["dependencies"])
        self.assertTrue(all("calendar-1" in line for line in plan["by_hand"]))
        self.assertEqual("read_attendance_source", plan["templates"][-1]["type"])
        self.assertTrue(plan["templates"][-1]["attributes"]["separate_from_booking"])

    def test_the_webhook_must_be_https(self):
        for bad in ("http://hooks.example.com/events", "https://hooks example.com", "", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                workflows.plan_entry(self.w04, webhook_url=bad)


if __name__ == "__main__":
    unittest.main()

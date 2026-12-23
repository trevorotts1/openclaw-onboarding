"""F29-A1: past dates, quiet hours, consent and STOP, test contacts, one send, never after the start."""
import unittest

from ufa.core.contracts import stand_ins
from ufa.journeys.events import ledger, registration, reminders

import f29_kit as kit


class ReminderCase(unittest.TestCase):
    def setUp(self):
        self.clock = kit.clock_at("2026-12-22T14:30:00Z")
        self.store = stand_ins.StoreStandIn(now=self.clock)

    def register(self, **changes):
        kit.make_event(self.store, self.clock, **{k: changes.pop(k) for k in ("environment",) if k in changes})
        return registration.register(self.store, kit.reg_request(**changes), now=self.clock)

    def body_of(self, outcome):
        return kit.by_reminder(outcome["reminders"])


class TestPlanning(ReminderCase):
    def test_the_event_start_is_set_first_and_relative_waits_are_counted_from_it(self):
        with self.assertRaises(ledger.JourneyRefused):
            registration.register(self.store, kit.reg_request(), now=self.clock)
        outcome = self.register()
        found = self.body_of(outcome)
        self.assertEqual(("scheduled", "2026-12-22T14:30:00Z"),
                         (found[("confirmation", 0)]["state"], found[("confirmation", 0)]["send_at"]))
        self.assertEqual("2026-12-23T23:00:00Z", found[("reminder", 1440)]["send_at"])
        self.assertEqual("2026-12-24T22:00:00Z", found[("reminder", 60)]["send_at"])

    def test_a_reminder_already_in_the_past_is_not_scheduled(self):
        kit.make_event(self.store, self.clock, starts_at="2026-12-22T16:30:00Z")
        outcome = registration.register(self.store, kit.reg_request(quiet_hours=None), now=self.clock)
        found = self.body_of(outcome)
        self.assertEqual(("cancelled", "past_date"),
                         (found[("reminder", 1440)]["state"], found[("reminder", 1440)]["reason"]))
        self.assertEqual("scheduled", found[("reminder", 60)]["state"])
        self.assertEqual("scheduled", found[("confirmation", 0)]["state"])

    def test_quiet_hours_defer_a_reminder_and_never_move_it_after_the_event(self):
        self.clock.time = kit.clock_at("2026-12-22T12:00:00Z").time
        self.store = stand_ins.StoreStandIn(now=self.clock)
        kit.make_event(self.store, self.clock, starts_at="2026-12-23T14:00:00Z")  # 09:00 EST
        outcome = registration.register(self.store, kit.reg_request(quiet_hours={"start": "07:00", "end": "09:30"}),
                                        now=self.clock)
        found = self.body_of(outcome)
        self.assertEqual(("scheduled", "2026-12-22T14:30:00Z"),
                         (found[("confirmation", 0)]["state"], found[("confirmation", 0)]["send_at"]))
        self.assertEqual(("scheduled", "2026-12-22T14:30:00Z"),
                         (found[("reminder", 1440)]["state"], found[("reminder", 1440)]["send_at"]))
        self.assertEqual(("cancelled", "quiet_hours_after_event"),
                         (found[("reminder", 60)]["state"], found[("reminder", 60)]["reason"]))

    def test_quiet_hours_are_judged_in_the_recipients_zone(self):
        kit.make_event(self.store, self.clock, starts_at="2026-12-24T03:00:00Z")  # 22:00 EST, 19:00 PST
        los_angeles = registration.register(self.store, kit.reg_request(
            contact_id="contact-la", source_record_id="submission-la", recipient_zone="America/Los_Angeles"),
            now=self.clock)
        la = self.body_of(los_angeles)
        self.assertEqual(("scheduled", "2026-12-22T16:00:00Z"),
                         (la[("confirmation", 0)]["state"], la[("confirmation", 0)]["send_at"]))
        self.assertEqual(("scheduled", "2026-12-24T02:00:00Z"),
                         (la[("reminder", 60)]["state"], la[("reminder", 60)]["send_at"]))
        new_york = registration.register(self.store, kit.reg_request(contact_id="contact-ny",
                                                                     source_record_id="submission-ny"), now=self.clock)
        ny = self.body_of(new_york)
        self.assertEqual(("scheduled", "2026-12-22T14:30:00Z"),
                         (ny[("confirmation", 0)]["state"], ny[("confirmation", 0)]["send_at"]))
        self.assertEqual(("cancelled", "quiet_hours_after_event"),
                         (ny[("reminder", 60)]["state"], ny[("reminder", 60)]["reason"]))

    def test_daylight_change_between_booking_and_reminder_keeps_the_real_times(self):
        # Event after the spring-forward change: 2027-03-14 09:00 EDT is 13:00Z; 24 hours before is 08:00 EST.
        from ufa.journeys.events import zones
        self.clock.time = kit.clock_at("2027-03-10T12:00:00Z").time
        self.store = stand_ins.StoreStandIn(now=self.clock)
        kit.make_event(self.store, self.clock, starts_at="2027-03-14T13:00:00Z")
        outcome = registration.register(self.store, kit.reg_request(quiet_hours=None), now=self.clock)
        found = self.body_of(outcome)
        self.assertEqual("2027-03-13T13:00:00Z", found[("reminder", 1440)]["send_at"])
        self.assertEqual("2027-03-14T12:00:00Z", found[("reminder", 60)]["send_at"])
        self.assertEqual("2027-03-13T08:00:00-05:00", zones.local_text(found[("reminder", 1440)]["send_at"], kit.NY))
        self.assertEqual("2027-03-14T09:00:00-04:00", zones.local_text("2027-03-14T13:00:00Z", kit.NY))


    def test_quiet_hours_ending_in_the_repeated_fall_back_hour_defer_forward_and_then_send(self):
        self.clock.time = kit.clock_at("2026-11-01T06:15:00Z").time  # 01:15 EST, the second pass, still quiet
        self.store = stand_ins.StoreStandIn(now=self.clock)
        kit.make_event(self.store, self.clock, starts_at="2026-11-01T20:00:00Z", reminder_offsets=[])
        outcome = registration.register(self.store, kit.reg_request(quiet_hours={"start": "21:00", "end": "01:30"}),
                                        now=self.clock)
        found = self.body_of(outcome)
        self.assertEqual(("scheduled", "2026-11-01T06:30:00Z"),
                         (found[("confirmation", 0)]["state"], found[("confirmation", 0)]["send_at"]))
        self.clock.time = kit.clock_at("2026-11-01T06:30:00Z").time
        self.assertEqual(1, len(reminders.dispatch(self.store, "client-a", now=self.clock)["sent"]))


class TestEligibility(ReminderCase):
    def test_dispatch_sends_each_due_reminder_once(self):
        self.register()
        self.clock.time = kit.clock_at("2026-12-23T23:00:00Z").time
        first = reminders.dispatch(self.store, "client-a", now=self.clock)
        self.assertEqual(["confirmation", "reminder"], [m["kind"] for m in first["sent"]])
        self.assertEqual(["2026-12-22T14:30:00Z", "2026-12-23T23:00:00Z"], [m["due_at"] for m in first["sent"]])
        self.assertEqual(("contact-1", "owner-1", "class-1"),
                         tuple(first["sent"][0][k] for k in ("contact_id", "owner_id", "event_id")))
        second = reminders.dispatch(self.store, "client-a", now=self.clock)
        self.assertEqual([], second["sent"])
        self.assertEqual(1, len([r for r in kit.appointment_reminders(self.store, first["sent"][0]["subject_id"])
                                 if r["state"] == "sent" and r["offset_minutes"] == 0]))

    def test_no_reminder_runs_at_or_after_the_event_start(self):
        self.register()
        self.clock.time = kit.clock_at("2026-12-24T23:00:00Z").time
        answer = reminders.dispatch(self.store, "client-a", now=self.clock)
        self.assertEqual([], answer["sent"])
        self.assertEqual(3, len(answer["cancelled"]))
        for body in kit.appointment_reminders(self.store, "reg-" + ledger.key(
                "client-a", "location-a", "run-a", "class-1", "contact-1")):
            self.assertEqual(("cancelled", "event_started"), (body["state"], body["reason"]))

    def test_no_consent_or_a_stop_sends_nothing(self):
        self.register(consent="unknown")
        self.clock.time = kit.clock_at("2026-12-23T23:00:00Z").time
        answer = reminders.dispatch(self.store, "client-a", now=self.clock)
        self.assertEqual([], answer["sent"])
        self.assertTrue(all(r["reason"] == "no_consent" for r in kit.appointment_reminders(
            self.store, "reg-" + ledger.key("client-a", "location-a", "run-a", "class-1", "contact-1"))))

    def test_a_stop_after_booking_cancels_the_reminders_at_dispatch(self):
        self.register()
        ledger.set_consent(self.store, {**kit.SCOPE, "contact_id": "contact-1", "consent": "granted",
                                        "stopped": True}, now=self.clock)
        self.clock.time = kit.clock_at("2026-12-23T23:00:00Z").time
        answer = reminders.dispatch(self.store, "client-a", now=self.clock)
        self.assertEqual([], answer["sent"])
        self.assertEqual(2, len(answer["cancelled"]))
        bodies = kit.appointment_reminders(self.store, "reg-" + ledger.key(
            "client-a", "location-a", "run-a", "class-1", "contact-1"))
        stopped = [b for b in bodies if b["state"] == "cancelled" and b["reason"] == "stopped"]
        self.assertEqual(2, len(stopped))

    def test_a_test_contact_is_never_sent_to(self):
        kit.make_event(self.store, self.clock, environment="test")
        outcome = registration.register(self.store, kit.reg_request(), now=self.clock)
        self.assertTrue(all(r["state"] == "cancelled" and r["reason"] == "test_environment"
                            for r in outcome["reminders"]))
        self.clock.time = kit.clock_at("2026-12-23T23:00:00Z").time
        self.assertEqual([], reminders.dispatch(self.store, "client-a", now=self.clock)["sent"])

    def test_dispatch_rechecks_quiet_hours_and_defers_instead_of_sending_inside_them(self):
        kit.make_event(self.store, self.clock, starts_at="2026-12-24T15:00:00Z")  # 10:00 EST
        registration.register(self.store, kit.reg_request(), now=self.clock)
        self.clock.time = kit.clock_at("2026-12-24T02:30:00Z").time  # 21:30 EST, quiet
        answer = reminders.dispatch(self.store, "client-a", now=self.clock)
        self.assertEqual([], answer["sent"])
        self.assertEqual(2, len(answer["deferred"]))
        self.assertEqual({"2026-12-24T13:00:00Z"}, {item["send_at"] for item in answer["deferred"]})
        self.clock.time = kit.clock_at("2026-12-24T13:00:00Z").time  # 08:00 EST, quiet hours over
        sent = reminders.dispatch(self.store, "client-a", now=self.clock)
        self.assertEqual(2, len(sent["sent"]))
        self.clock.time = kit.clock_at("2026-12-24T14:00:00Z").time
        self.assertEqual(1, len(reminders.dispatch(self.store, "client-a", now=self.clock)["sent"]))

    def test_a_send_that_is_not_taken_leaves_the_reminder_scheduled(self):
        self.register()
        self.clock.time = kit.clock_at("2026-12-23T23:00:00Z").time
        tried = []
        refused = reminders.dispatch(self.store, "client-a", now=self.clock, send=lambda m: tried.append(m) or False)
        self.assertEqual(([], 2), (refused["sent"], len(tried)))
        taken = []
        accepted = reminders.dispatch(self.store, "client-a", now=self.clock, send=lambda m: taken.append(m) or True)
        self.assertEqual((2, 2), (len(accepted["sent"]), len(taken)))

    def test_two_clients_never_see_each_others_reminders(self):
        from ufa.core.contracts import interfaces
        self.register()
        self.assertEqual([], self.store.find("client-b", reminders.REMINDER))
        with self.assertRaises(interfaces.NoClient):
            reminders.dispatch(self.store, "", now=self.clock)


if __name__ == "__main__":
    unittest.main()

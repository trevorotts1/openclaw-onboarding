"""F29-A1: past dates, re-entry, owner reuse and reminder cancellation on a registration."""
import unittest

from ufa.core.contracts import stand_ins
from ufa.journeys.events import appointment, ledger, registration, reminders

import f29_kit as kit


class RegistrationCase(unittest.TestCase):
    def setUp(self):
        self.clock = kit.clock_at("2026-12-22T14:30:00Z")
        self.store = stand_ins.StoreStandIn(now=self.clock)
        kit.make_event(self.store, self.clock)

    def register(self, **changes):
        return registration.register(self.store, kit.reg_request(**changes), now=self.clock)

    def registrations(self, client_id="client-a"):
        return self.store.find(client_id, ledger.REGISTRATION)


class TestEventStart(RegistrationCase):
    def test_a_past_event_date_is_refused_and_nothing_is_written(self):
        for starts_at in ("2026-12-22T14:30:00Z", "2026-12-21T09:00:00Z"):
            with self.subTest(starts_at=starts_at), self.assertRaises(ledger.JourneyRefused):
                registration.create_event(self.store, kit.event_request(event_id="past", starts_at=starts_at),
                                          now=self.clock)
            self.assertIsNone(self.store.get("client-a", ledger.EVENT, "past"))

    def test_a_bad_event_is_refused(self):
        bad = [
            kit.event_request(event_id="bad-1", zone="Mars/Olympus"),
            kit.event_request(event_id="bad-2", reminder_offsets=[0]),
            kit.event_request(event_id="bad-3", reminder_offsets=[60, 60]),
            kit.event_request(event_id="bad-4", reminder_offsets=[-5]),
            kit.event_request(event_id="bad-5", reminder_offsets=[True]),
            kit.event_request(event_id="bad-6", ends_at="2026-12-24T22:00:00Z"),
            kit.event_request(event_id="bad-7", title=""),
            kit.event_request(event_id="bad-8", environment="staging"),
            kit.event_request(event_id="bad-9", starts_at="2026-12-24T23:00:00+00:00"),
        ]
        for event in bad:
            with self.subTest(event=event["event_id"]), self.assertRaises(ledger.JourneyRefused):
                registration.create_event(self.store, event, now=self.clock)
            self.assertIsNone(self.store.get("client-a", ledger.EVENT, event["event_id"]))

    def test_registering_needs_the_event_start_first_and_refuses_a_started_event(self):
        with self.assertRaises(ledger.JourneyRefused):
            self.register(event_id="class-none")
        kit.make_event(self.store, self.clock, event_id="class-early", starts_at="2026-12-22T16:00:00Z")
        self.clock.forward(2 * 3600)
        with self.assertRaises(ledger.JourneyRefused):
            self.register(event_id="class-early", source_record_id="late-1")
        self.assertEqual([], self.registrations())

    def test_a_late_registration_after_the_event_start_is_refused(self):
        kit.make_event(self.store, self.clock, event_id="class-early", starts_at="2026-12-22T16:00:00Z")
        with self.assertRaises(ledger.JourneyRefused):
            self.register(event_id="class-early", source_record_id="late-1", occurred_at="2026-12-22T16:00:00Z")
        self.assertEqual([], self.registrations())


class TestOneRegistration(RegistrationCase):
    def test_one_completed_registration_per_contact_and_event(self):
        first = self.register()
        self.assertEqual(("registered", "owner-1", False), (first["state"], first["owner_id"], first["owner_reused"]))
        self.assertEqual(3, len(first["reminders"]))
        again = self.register()
        self.assertEqual(("duplicate", first["registration_id"]), (again["state"], again["registration_id"]))
        other_source = self.register(channel="survey", source_record_id="survey-1")
        self.assertEqual(("duplicate", first["registration_id"]), (other_source["state"], other_source["registration_id"]))
        self.assertEqual(1, len(self.registrations()))
        self.assertEqual(3, len(kit.appointment_reminders(self.store, first["registration_id"])))
        self.assertEqual(["registered"], kit.statuses(self.store, first["registration_id"]))

    def test_another_contact_is_another_registration(self):
        first = self.register()
        second = self.register(contact_id="contact-2", source_record_id="submission-2")
        self.assertEqual("registered", second["state"])
        self.assertNotEqual(first["registration_id"], second["registration_id"])
        self.assertEqual(2, len(self.registrations()))

    def test_registration_fields_are_checked(self):
        for changes in ({"channel": "carrier_pigeon"}, {"re_entry": "sometimes"}, {"consent": "maybe"},
                        {"stopped": "no"}, {"recipient_zone": "Mars/Olympus"},
                        {"quiet_hours": {"start": "21:00"}}, {"source_record_id": "has a space"},
                        {"occurred_at": "yesterday"}):
            with self.subTest(changes=changes), self.assertRaises(ledger.JourneyRefused):
                self.register(**changes)
        self.assertEqual([], self.registrations())

    def test_two_clients_never_share_a_registration(self):
        with self.assertRaises(ledger.JourneyRefused):
            self.register(client_id="client-b")
        self.assertEqual([], self.registrations("client-b"))
        kit.make_event(self.store, self.clock, client_id="client-b", event_id="class-b", title="Other class",
                       owner_id="owner-b")
        mine = self.register(client_id="client-b", event_id="class-b", source_record_id="submission-b")
        self.assertEqual("registered", mine["state"])
        self.assertEqual(1, len(self.registrations("client-b")))
        self.assertIsNone(self.store.get("client-a", ledger.REGISTRATION, mine["registration_id"]))


class TestReEntryAndOwner(RegistrationCase):
    def test_re_entry_once_refuses_a_second_entry_after_cancelling(self):
        first = self.register(re_entry="once")
        cancelled = registration.cancel_registration(self.store, "client-a", first["registration_id"],
                                                     reason="changed my mind", now=self.clock)
        self.assertEqual(3, len(cancelled["reminders_cancelled"]))
        self.clock.forward(300)
        answer = self.register(re_entry="once", source_record_id="submission-2")
        self.assertEqual("re_entry_refused", answer["state"])
        self.assertFalse(answer["re_entry"])
        self.assertEqual(first["owner_id"], answer["owner_id"])
        rec = self.store.get("client-a", ledger.REGISTRATION, first["registration_id"])
        self.assertEqual("cancelled", rec["body"]["state"])
        self.assertEqual([], [b for b in kit.appointment_reminders(self.store, first["registration_id"])
                              if b["state"] == "scheduled"])
        self.assertEqual(["registered", "cancelled"], kit.statuses(self.store, first["registration_id"]))

    def test_re_entry_multiple_reactivates_the_same_seat_with_the_same_owner_and_only_future_reminders(self):
        first = self.register(re_entry="multiple")
        registration.cancel_registration(self.store, "client-a", first["registration_id"], reason="cancelled",
                                         now=self.clock)
        self.clock.time = kit.clock_at("2026-12-24T00:00:00Z").time
        answer = self.register(re_entry="multiple", source_record_id="submission-2")
        self.assertEqual(("re_entry", first["registration_id"], "owner-1", True),
                         (answer["state"], answer["registration_id"], answer["owner_id"], answer["re_entry"]))
        found = kit.by_reminder(answer["reminders"])
        self.assertEqual(("cancelled", "past_date"),
                         (found[("reminder", 1440)]["state"], found[("reminder", 1440)]["reason"]))
        self.assertEqual(("scheduled", "2026-12-24T22:00:00Z"),
                         (found[("reminder", 60)]["state"], found[("reminder", 60)]["send_at"]))
        self.assertEqual(1, len(self.registrations()))
        rec = self.store.get("client-a", ledger.REGISTRATION, first["registration_id"])
        self.assertEqual(("registered", 1, None), (rec["body"]["state"], rec["body"]["re_entry_count"],
                                                   rec["body"]["cancelled_at"]))
        self.assertEqual(["registered", "cancelled", "re_entry"], kit.statuses(self.store, first["registration_id"]))
        bodies = kit.by_reminder(kit.appointment_reminders(self.store, first["registration_id"]))
        self.assertEqual("cancelled", bodies[("confirmation", 0)]["state"], "no second confirmation on re-entry")

    def test_a_contact_keeps_their_assigned_owner_across_events_and_bookings(self):
        first = self.register()
        self.assertEqual(("owner-1", False), (first["owner_id"], first["owner_reused"]))
        kit.make_event(self.store, self.clock, event_id="class-2", title="Second class", owner_id="owner-2")
        later = self.register(event_id="class-2", source_record_id="submission-2")
        self.assertEqual(("owner-1", True), (later["owner_id"], later["owner_reused"]))
        other = self.register(event_id="class-2", contact_id="contact-2", source_record_id="submission-3")
        self.assertEqual(("owner-2", False), (other["owner_id"], other["owner_reused"]))
        kit.make_event(self.store, self.clock, event_id="slot-1", title="Booked call", owner_id="owner-3")
        booked = appointment.book(self.store, kit.booking_request(), now=self.clock)
        self.assertEqual(("owner-1", True), (booked["owner_id"], booked["owner_reused"]))


class TestCancellation(RegistrationCase):
    def test_cancelling_cancels_every_scheduled_reminder_and_nothing_is_sent(self):
        first = self.register()
        result = registration.cancel_registration(self.store, "client-a", first["registration_id"],
                                                  reason="cancelled", now=self.clock)
        self.assertEqual("cancelled", result["state"])
        self.assertEqual(3, len(result["reminders_cancelled"]))
        self.assertTrue(all(b["state"] == "cancelled" and b["reason"] == "cancelled"
                            for b in kit.appointment_reminders(self.store, first["registration_id"])))
        self.clock.time = kit.clock_at("2026-12-23T23:00:00Z").time
        self.assertEqual([], reminders.dispatch(self.store, "client-a", now=self.clock)["sent"])
        again = registration.cancel_registration(self.store, "client-a", first["registration_id"],
                                                 reason="cancelled", now=self.clock)
        self.assertTrue(again["already"])
        self.assertEqual(["registered", "cancelled"], kit.statuses(self.store, first["registration_id"]))

    def test_cancelling_an_unknown_registration_is_refused(self):
        with self.assertRaises(ledger.JourneyRefused):
            registration.cancel_registration(self.store, "client-a", "reg-made-up", reason="x", now=self.clock)


if __name__ == "__main__":
    unittest.main()

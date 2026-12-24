"""F29-A1 and F29-A2: booking, reschedule, cancellation, and attendance from a separate source."""
import unittest

from ufa.core.contracts import stand_ins
from ufa.journeys.events import appointment, ledger, registration, reminders

import f29_kit as kit

AFTER_START = "2026-12-24T23:30:00Z"


class AppointmentCase(unittest.TestCase):
    def setUp(self):
        self.clock = kit.clock_at("2026-12-22T14:30:00Z")
        self.store = stand_ins.StoreStandIn(now=self.clock)
        kit.make_event(self.store, self.clock, event_id="slot-1", title="Booked call")
        self.booked = appointment.book(self.store, kit.booking_request(), now=self.clock)
        self.appt = self.booked["appointment_id"]

    def body(self, appointment_id=None):
        return self.store.get("client-a", ledger.APPOINTMENT, appointment_id or self.appt)["body"]

    def update(self, **changes):
        return {"client_id": "client-a", "workspace_id": "workspace-a", "location_id": "location-a",
                "run_id": "run-a", "calendar_id": "calendar-1", "appointment_id": self.appt,
                "source": "ghl_calendar", "source_record_id": "update-1", "status": "confirmed", **changes}

    def mark(self, **changes):
        return {**kit.SCOPE, "appointment_id": self.appt, "attendance_source": "door_scan",
                "source_record_id": "scan-1", "status": "attended", **changes}

    def counts(self):
        return appointment.count_attendance(self.store, "client-a", "run-a")


class TestBooking(AppointmentCase):
    def test_a_booking_is_confirmed_and_never_attended(self):
        self.assertEqual(("confirmed", "owner-1", False),
                         (self.booked["state"], self.booked["owner_id"], self.booked["owner_reused"]))
        self.assertEqual(3, len(self.booked["reminders"]))
        body = self.body()
        self.assertEqual(("confirmed", "ghl_calendar", "booking-1", "calendar-1"),
                         (body["state"], body["booking_source"], body["booking_record_id"], body["calendar_id"]))
        self.assertEqual((None, None, None), (body["attendance_source"], body["attendance_record_id"],
                                              body["attended_at"]))
        self.assertEqual({"booked": 1, "attended": 0, "missed": 0, "cancelled": 0, "unknown": 0}, self.counts())

    def test_the_same_booking_is_one_appointment_and_one_set_of_reminders(self):
        again = appointment.book(self.store, kit.booking_request(), now=self.clock)
        self.assertEqual(("duplicate", self.appt), (again["state"], again["appointment_id"]))
        other = appointment.book(self.store, kit.booking_request(booking_source="meta_lead", booking_record_id="lead-1"),
                                 now=self.clock)
        self.assertEqual("duplicate", other["state"])
        self.assertEqual(1, len(self.store.find("client-a", ledger.APPOINTMENT)))
        self.assertEqual(3, len(kit.appointment_reminders(self.store, self.appt)))

    def test_a_past_appointment_and_bad_booking_inputs_are_refused(self):
        for changes in ({"calendar_id": "has space"}, {"booking_source": ""}, {"re_entry": "sometimes"},
                        {"consent": "maybe"}, {"quiet_hours": {"start": "08:00", "end": "08:00"}}):
            with self.subTest(changes=changes), self.assertRaises(ledger.JourneyRefused):
                appointment.book(self.store, kit.booking_request(event_id="slot-x", contact_id="contact-9",
                                                                 booking_record_id="booking-x", **changes),
                                 now=self.clock)
        kit.make_event(self.store, self.clock, event_id="slot-past", title="Past call", starts_at="2026-12-22T16:00:00Z")
        self.clock.forward(2 * 3600)
        with self.assertRaises(ledger.JourneyRefused):
            appointment.book(self.store, kit.booking_request(event_id="slot-past", contact_id="contact-9",
                                                             booking_record_id="booking-past"), now=self.clock)
        with self.assertRaises(ledger.JourneyRefused):
            appointment.book(self.store, kit.booking_request(event_id="slot-none", contact_id="contact-9",
                                                             booking_record_id="booking-none"), now=self.clock)
        self.assertEqual(1, len(self.store.find("client-a", ledger.APPOINTMENT)))

    def test_two_clients_never_share_an_appointment(self):
        with self.assertRaises(ledger.JourneyRefused):
            appointment.book(self.store, kit.booking_request(client_id="client-b"), now=self.clock)
        self.assertEqual([], self.store.find("client-b", ledger.APPOINTMENT))


class TestRescheduleAndCancel(AppointmentCase):
    def test_reschedule_cancels_the_old_reminders_and_anchors_new_ones_to_the_new_start(self):
        self.clock.time = kit.clock_at("2026-12-23T10:00:00Z").time
        result = appointment.reschedule(self.store, "client-a", self.appt, new_starts_at="2026-12-26T23:00:00Z",
                                        source="ghl_calendar", source_record_id="update-1", now=self.clock)
        self.assertEqual(("rescheduled", self.appt, "2026-12-26T23:00:00Z", "2026-12-24T23:00:00Z", "owner-1"),
                         (result["state"], result["appointment_id"], result["starts_at"],
                          result["previous_starts_at"], result["owner_id"]))
        self.assertEqual(3, len(result["reminders_cancelled"]))
        found = kit.by_reminder(result["reminders"])
        self.assertEqual({("reminder", 1440), ("reminder", 60)}, set(found), "no second confirmation")
        self.assertEqual("2026-12-25T23:00:00Z", found[("reminder", 1440)]["send_at"])
        self.assertEqual("2026-12-26T22:00:00Z", found[("reminder", 60)]["send_at"])
        self.assertTrue(all(body["kind"] == "reminder"
                            for body in kit.appointment_reminders(self.store, self.appt) if body["state"] == "scheduled"))
        cancelled = [b for b in kit.appointment_reminders(self.store, self.appt)
                     if b["state"] == "cancelled" and b["reason"] == "rescheduled"]
        self.assertEqual(3, len(cancelled))
        event = self.store.get("client-a", ledger.EVENT, "slot-1")
        self.assertEqual(("2026-12-24T23:00:00Z", 1), (event["body"]["starts_at"], event["revision"]),
                         "the shared event record is not moved by one appointment's reschedule")
        body = self.body()
        self.assertEqual(("rescheduled", 1, "2026-12-24T23:00:00Z"),
                         (body["state"], body["reschedule_count"], body["previous_starts_at"]))
        self.assertEqual(["confirmed", "rescheduled"], kit.statuses(self.store, self.appt))
        self.clock.time = kit.clock_at("2026-12-25T23:00:00Z").time
        sent = reminders.dispatch(self.store, "client-a", now=self.clock)["sent"]
        self.assertEqual(1, len(sent))
        self.assertEqual("2026-12-25T23:00:00Z", sent[0]["due_at"])

    def test_reschedule_to_a_past_date_is_refused_and_changes_nothing(self):
        self.clock.time = kit.clock_at("2026-12-23T10:00:00Z").time
        with self.assertRaises(ledger.JourneyRefused):
            appointment.reschedule(self.store, "client-a", self.appt, new_starts_at="2026-12-23T09:00:00Z",
                                   source="ghl_calendar", source_record_id="update-1", now=self.clock)
        self.assertEqual(("confirmed", "2026-12-24T23:00:00Z"), (self.body()["state"], self.body()["starts_at"]))
        self.assertEqual("2026-12-24T23:00:00Z", self.store.get("client-a", ledger.EVENT, "slot-1")["body"]["starts_at"])
        self.assertEqual(3, len([b for b in kit.appointment_reminders(self.store, self.appt) if b["state"] == "scheduled"]))
        self.assertEqual(["confirmed"], kit.statuses(self.store, self.appt))

    def test_reschedule_links_the_new_appointment_when_the_provider_names_it(self):
        self.clock.time = kit.clock_at("2026-12-23T10:00:00Z").time
        result = appointment.reschedule(self.store, "client-a", self.appt, new_starts_at="2026-12-26T23:00:00Z",
                                        new_appointment_id="appt-2", source="ghl_calendar",
                                        source_record_id="update-1", now=self.clock)
        self.assertEqual("appt-2", result["new_appointment_id"])
        old, new = self.body(self.appt), self.body("appt-2")
        self.assertEqual(("rescheduled", "appt-2"), (old["state"], old["rescheduled_to"]))
        self.assertEqual(("rescheduled", self.appt, "appt-2", "owner-1"),
                         (new["state"], new["rescheduled_from"], new["booking_record_id"], new["owner_id"]))
        self.assertTrue(all(b["state"] == "cancelled" for b in kit.appointment_reminders(self.store, self.appt)))
        scheduled = [b for b in kit.appointment_reminders(self.store, "appt-2") if b["state"] == "scheduled"]
        self.assertEqual({"2026-12-25T23:00:00Z", "2026-12-26T22:00:00Z"}, {b["send_at"] for b in scheduled})
        self.assertEqual(["confirmed", "rescheduled"], kit.statuses(self.store, self.appt))
        self.assertEqual(["rescheduled"], kit.statuses(self.store, "appt-2"))
        self.assertEqual(1, self.counts()["booked"], "the moved-to record is counted once")

    def test_reschedule_links_a_prior_appointment_record(self):
        kit.make_event(self.store, self.clock, event_id="slot-2", title="Second call")
        second = appointment.book(self.store, kit.booking_request(event_id="slot-2", booking_record_id="booking-2"),
                                  now=self.clock)
        self.assertEqual("owner-1", second["owner_id"])
        self.clock.time = kit.clock_at("2026-12-23T10:00:00Z").time
        appointment.reschedule(self.store, "client-a", second["appointment_id"], new_starts_at="2026-12-26T23:00:00Z",
                               prior_appointment_id=self.appt, source="ghl_calendar", source_record_id="update-2",
                               now=self.clock)
        first, moved = self.body(self.appt), self.body(second["appointment_id"])
        self.assertEqual(("rescheduled", second["appointment_id"]), (first["state"], first["rescheduled_to"]))
        self.assertEqual((self.appt, "rescheduled"), (moved["rescheduled_from"], moved["state"]))
        self.assertEqual(1, self.counts()["booked"])

    def test_rescheduling_one_appointment_leaves_a_sibling_on_the_same_event_unchanged(self):
        sibling = appointment.book(self.store, kit.booking_request(contact_id="contact-2",
                                                                  booking_record_id="booking-2"), now=self.clock)
        sib = sibling["appointment_id"]
        self.clock.time = kit.clock_at("2026-12-23T10:00:00Z").time
        appointment.reschedule(self.store, "client-a", self.appt, new_starts_at="2026-12-26T23:00:00Z",
                               source="ghl_calendar", source_record_id="update-1", now=self.clock)
        event = self.store.get("client-a", ledger.EVENT, "slot-1")
        self.assertEqual(("2026-12-24T23:00:00Z", 1), (event["body"]["starts_at"], event["revision"]),
                         "the shared event record is not moved")
        self.assertEqual("2026-12-26T23:00:00Z", self.body()["starts_at"])
        self.assertEqual(("confirmed", "2026-12-24T23:00:00Z"),
                         (self.body(sib)["state"], self.body(sib)["starts_at"]))
        found = kit.by_reminder(kit.appointment_reminders(self.store, sib))
        self.assertEqual({("confirmation", 0): "scheduled", ("reminder", 1440): "scheduled",
                          ("reminder", 60): "scheduled"},
                         {key: item["state"] for key, item in found.items()})
        self.assertEqual("2026-12-23T23:00:00Z", found[("reminder", 1440)]["send_at"])
        self.assertEqual("2026-12-24T22:00:00Z", found[("reminder", 60)]["send_at"])
        self.clock.time = kit.clock_at("2026-12-23T23:00:00Z").time
        sent = reminders.dispatch(self.store, "client-a", now=self.clock)["sent"]
        self.assertTrue(sent)
        self.assertTrue(all(message["subject_id"] == sib for message in sent),
                        "nothing is sent for the moved appointment yet")
        self.assertEqual({"2026-12-24T23:00:00Z"}, {message["starts_at"] for message in sent})
        self.clock.time = kit.clock_at(AFTER_START).time
        waiting = appointment.settle_attendance(self.store, "client-a", self.appt, attendance_reading=None,
                                                now=self.clock)
        self.assertEqual(("rescheduled", False, "the event has not started"),
                         (waiting["state"], waiting["settled"], waiting["reason"]))
        settled = appointment.settle_attendance(
            self.store, "client-a", sib, now=self.clock,
            attendance_reading={"source": "coach_roster", "read_at": "2026-12-24T23:35:00Z",
                                "source_record_id": "roster-sib", "attended": True})
        self.assertEqual(("attended", True, True), (settled["state"], settled["settled"], settled["counted"]))
        self.assertEqual({"booked": 1, "attended": 1, "missed": 0, "cancelled": 0, "unknown": 0}, self.counts())

    def test_a_prior_appointment_link_cancels_the_prior_reminders_and_sends_nothing_for_it(self):
        kit.make_event(self.store, self.clock, event_id="slot-2", title="Second call")
        second = appointment.book(self.store, kit.booking_request(event_id="slot-2", booking_record_id="booking-2"),
                                  now=self.clock)
        prior_id = self.appt
        self.assertEqual(3, len([b for b in kit.appointment_reminders(self.store, prior_id)
                                 if b["state"] == "scheduled"]))
        self.clock.time = kit.clock_at("2026-12-23T10:00:00Z").time
        appointment.reschedule(self.store, "client-a", second["appointment_id"], new_starts_at="2026-12-26T23:00:00Z",
                               prior_appointment_id=prior_id, source="ghl_calendar", source_record_id="update-2",
                               now=self.clock)
        prior = self.body(prior_id)
        self.assertEqual(("rescheduled", second["appointment_id"]), (prior["state"], prior["rescheduled_to"]))
        prior_reminders = kit.appointment_reminders(self.store, prior_id)
        self.assertEqual(3, len(prior_reminders))
        self.assertTrue(all(b["state"] == "cancelled" and b["reason"] == "rescheduled" for b in prior_reminders))
        self.clock.time = kit.clock_at("2026-12-23T23:00:00Z").time
        self.assertEqual([], reminders.dispatch(self.store, "client-a", now=self.clock)["sent"])

    def test_cancel_cancels_the_reminders_and_cancelling_is_never_a_no_show(self):
        self.clock.time = kit.clock_at("2026-12-23T10:00:00Z").time
        result = appointment.cancel(self.store, "client-a", self.appt, reason="customer cancelled",
                                    source="ghl_calendar", source_record_id="update-2", now=self.clock)
        self.assertEqual(("cancelled", 3, False),
                         (result["state"], len(result["reminders_cancelled"]), result["already"]))
        self.assertTrue(all(b["state"] == "cancelled" for b in kit.appointment_reminders(self.store, self.appt)))
        again = appointment.cancel(self.store, "client-a", self.appt, reason="customer cancelled", now=self.clock)
        self.assertTrue(again["already"])
        self.assertEqual(["confirmed", "cancelled"], kit.statuses(self.store, self.appt))
        self.clock.time = kit.clock_at("2026-12-24T23:30:00Z").time
        self.assertEqual([], reminders.dispatch(self.store, "client-a", now=self.clock)["sent"])
        self.assertEqual({"booked": 0, "attended": 0, "missed": 0, "cancelled": 1, "unknown": 0}, self.counts())

    def test_a_cancelled_appointment_cannot_be_rescheduled_and_stays_cancelled_when_settled(self):
        self.clock.time = kit.clock_at("2026-12-23T10:00:00Z").time
        appointment.cancel(self.store, "client-a", self.appt, reason="cancelled", now=self.clock)
        with self.assertRaises(ledger.JourneyRefused):
            appointment.reschedule(self.store, "client-a", self.appt, new_starts_at="2026-12-26T23:00:00Z",
                                   source="ghl_calendar", source_record_id="update-3", now=self.clock)
        self.clock.time = kit.clock_at(AFTER_START).time
        settled = appointment.settle_attendance(self.store, "client-a", self.appt, attendance_reading=None,
                                               now=self.clock)
        self.assertEqual(("cancelled", False), (settled["state"], settled["settled"]))
        self.assertEqual("cancelled", self.body()["state"])


    def test_re_entry_once_refuses_a_second_booking_after_cancelling(self):
        appointment.cancel(self.store, "client-a", self.appt, reason="cancelled", now=self.clock)
        self.clock.forward(300)
        answer = appointment.book(self.store, kit.booking_request(re_entry="once", booking_record_id="booking-2"),
                                  now=self.clock)
        self.assertEqual(("re_entry_refused", self.appt), (answer["state"], answer["appointment_id"]))
        self.assertEqual("cancelled", self.body()["state"])

    def test_re_entry_multiple_reactivates_with_the_same_owner_and_only_future_reminders(self):
        appointment.cancel(self.store, "client-a", self.appt, reason="cancelled", now=self.clock)
        self.clock.time = kit.clock_at("2026-12-24T00:00:00Z").time
        answer = appointment.book(self.store, kit.booking_request(re_entry="multiple", booking_record_id="booking-2"),
                                  now=self.clock)
        self.assertEqual(("re_entry", self.appt, "owner-1", True),
                         (answer["state"], answer["appointment_id"], answer["owner_id"], answer["re_entry"]))
        found = kit.by_reminder(answer["reminders"])
        self.assertEqual(("cancelled", "past_date"),
                         (found[("reminder", 1440)]["state"], found[("reminder", 1440)]["reason"]))
        self.assertEqual(("scheduled", "2026-12-24T22:00:00Z"),
                         (found[("reminder", 60)]["state"], found[("reminder", 60)]["send_at"]))
        self.assertEqual(("confirmed", "booking-2", None),
                         (self.body()["state"], self.body()["booking_record_id"], self.body()["cancelled_at"]))
        self.assertEqual(["confirmed", "cancelled", "re_entry"], kit.statuses(self.store, self.appt))

    def test_re_entry_after_a_moved_appointment_was_cancelled_takes_the_events_start_again(self):
        self.clock.time = kit.clock_at("2026-12-23T10:00:00Z").time
        appointment.reschedule(self.store, "client-a", self.appt, new_starts_at="2026-12-26T23:00:00Z",
                               source="ghl_calendar", source_record_id="update-1", now=self.clock)
        appointment.cancel(self.store, "client-a", self.appt, reason="cancelled", now=self.clock)
        answer = appointment.book(self.store, kit.booking_request(re_entry="multiple", booking_record_id="booking-2"),
                                  now=self.clock)
        self.assertEqual("re_entry", answer["state"])
        self.assertEqual("2026-12-24T23:00:00Z", self.body()["starts_at"])
        scheduled = [b["send_at"] for b in kit.appointment_reminders(self.store, self.appt) if b["state"] == "scheduled"]
        self.assertEqual(["2026-12-23T23:00:00Z", "2026-12-24T22:00:00Z"], sorted(scheduled))
        self.clock.time = kit.clock_at("2026-12-23T23:00:00Z").time
        sent = reminders.dispatch(self.store, "client-a", now=self.clock)["sent"]
        self.assertEqual(["2026-12-24T23:00:00Z"], [message["starts_at"] for message in sent])

    def test_a_record_moved_to_a_new_appointment_is_closed_and_counted_once(self):
        self.clock.time = kit.clock_at("2026-12-23T10:00:00Z").time
        appointment.reschedule(self.store, "client-a", self.appt, new_starts_at="2026-12-26T23:00:00Z",
                               new_appointment_id="appt-2", source="ghl_calendar", source_record_id="update-1",
                               now=self.clock)
        before, once = self.body(), {"booked": 1, "attended": 0, "missed": 0, "cancelled": 0, "unknown": 0}
        for status in ("confirmed", "unknown", "cancelled", "rescheduled"):
            with self.subTest(late=status):
                answer = appointment.apply_update(self.store, self.update(
                    status=status, source_record_id=f"late-{status}", new_starts_at="2026-12-28T23:00:00Z"),
                    now=self.clock)
                self.assertEqual((False, "rescheduled"), (answer["accepted"], answer["state"]))
                self.assertEqual((before, once), (self.body(), self.counts()))
        with self.assertRaises(ledger.JourneyRefused):
            appointment.reschedule(self.store, "client-a", self.appt, new_starts_at="2026-12-28T23:00:00Z",
                                   source="engine", now=self.clock)
        with self.assertRaises(ledger.JourneyRefused):
            appointment.cancel(self.store, "client-a", self.appt, reason="cancelled", now=self.clock)
        self.clock.time = kit.clock_at(AFTER_START).time
        settled = appointment.settle_attendance(self.store, "client-a", self.appt, attendance_reading=None,
                                                now=self.clock)
        self.assertEqual(("rescheduled", False), (settled["state"], settled["settled"]))
        with self.assertRaises(ledger.JourneyRefused):
            appointment.record_attendance(self.store, self.mark(), now=self.clock)
        self.assertEqual((before, once), (self.body(), self.counts()))
        self.assertEqual([], self.store.find("client-a", ledger.ATTENDANCE))
        self.assertEqual([], [b for b in kit.appointment_reminders(self.store, self.appt) if b["state"] == "scheduled"])
        self.assertEqual(2, len([b for b in kit.appointment_reminders(self.store, "appt-2")
                                 if b["state"] == "scheduled"]))

    def test_a_reschedule_update_needs_the_new_start(self):
        with self.assertRaises(ledger.JourneyRefused):
            appointment.apply_update(self.store, self.update(status="rescheduled", source_record_id="update-1"),
                                     now=self.clock)
        self.assertEqual("confirmed", self.body()["state"])


class TestAttendance(AppointmentCase):
    def test_attendance_cannot_be_recorded_before_the_event_starts(self):
        with self.assertRaises(ledger.JourneyRefused):
            appointment.record_attendance(self.store, self.mark(), now=self.clock)
        settled = appointment.settle_attendance(self.store, "client-a", self.appt,
                                                attendance_reading={"source": "door_scan",
                                                                    "read_at": "2026-12-22T14:31:00Z",
                                                                    "source_record_id": "scan-1", "attended": True},
                                                now=self.clock)
        self.assertEqual(("confirmed", False), (settled["state"], settled["settled"]))
        self.assertEqual([], self.store.find("client-a", ledger.ATTENDANCE))
        self.assertEqual(0, self.counts()["attended"])

    def test_the_booking_source_cannot_mark_attendance(self):
        self.clock.time = kit.clock_at(AFTER_START).time
        for status in ("attended", "missed"):
            answer = appointment.apply_update(self.store, self.update(status=status, source_record_id=f"upd-{status}"),
                                              now=self.clock)
            self.assertEqual((False, "confirmed", appointment.ATTENDANCE_REASON),
                             (answer["accepted"], answer["state"], answer["reason"]))
        for changes in ({"attendance_source": "ghl_calendar"}, {"attendance_source": "booking"},
                        {"attendance_source": "appointment"}, {"source_record_id": "booking-1"},
                        {"source_record_id": self.appt}):
            with self.subTest(changes=changes), self.assertRaises(ledger.JourneyRefused) as caught:
                appointment.record_attendance(self.store, self.mark(**changes), now=self.clock)
            self.assertEqual(appointment.ATTENDANCE_REASON, str(caught.exception))
        self.assertEqual("confirmed", self.body()["state"])
        self.assertEqual([], self.store.find("client-a", ledger.ATTENDANCE))
        self.assertEqual({"booked": 1, "attended": 0, "missed": 0, "cancelled": 0, "unknown": 0}, self.counts())

    def test_a_separate_source_records_attendance_once(self):
        self.clock.time = kit.clock_at(AFTER_START).time
        result = appointment.record_attendance(self.store, self.mark(occurred_at="2026-12-24T23:05:00Z"),
                                                now=self.clock)
        self.assertEqual(("attended", True, False), (result["state"], result["counted"], result["duplicate"]))
        body = self.body()
        self.assertEqual(("attended", "door_scan", result["attendance_record_id"]),
                         (body["state"], body["attendance_source"], body["attendance_record_id"]))
        self.assertEqual(["confirmed", "attended"], kit.statuses(self.store, self.appt))
        again = appointment.record_attendance(self.store, self.mark(), now=self.clock)
        self.assertEqual((True, True), (again["duplicate"], again["counted"]))
        self.assertEqual(1, len(self.store.find("client-a", ledger.ATTENDANCE)))
        self.assertEqual({"booked": 0, "attended": 1, "missed": 0, "cancelled": 0, "unknown": 0}, self.counts())
        with self.assertRaises(ledger.JourneyRefused):
            appointment.cancel(self.store, "client-a", self.appt, reason="too late", now=self.clock)
        with self.assertRaises(ledger.JourneyRefused):
            appointment.record_attendance(self.store, self.mark(source_record_id="scan-2", status="absent"),
                                           now=self.clock)

    def test_an_update_from_a_separate_source_can_record_attendance(self):
        self.clock.time = kit.clock_at(AFTER_START).time
        answer = appointment.apply_update(self.store, self.update(status="attended", source="door_scan",
                                                                  source_record_id="update-scan-1"), now=self.clock)
        self.assertEqual((True, "attended"), (answer["accepted"], answer["state"]))
        self.assertEqual(1, self.counts()["attended"])

    def test_no_reading_or_a_booking_reading_leaves_the_appointment_unknown(self):
        self.clock.time = kit.clock_at(AFTER_START).time
        none = appointment.settle_attendance(self.store, "client-a", self.appt, attendance_reading=None, now=self.clock)
        self.assertEqual(("unknown", True, "no attendance source was read"),
                         (none["state"], none["settled"], none["reason"]))
        self.assertEqual("unknown", self.body()["state"])
        self.assertEqual(["confirmed", "unknown"], kit.statuses(self.store, self.appt))
        self.assertEqual(1, self.counts()["unknown"])
        kit.make_event(self.store, self.clock, event_id="slot-2", title="Second call",
                       starts_at="2026-12-25T03:00:00Z")
        second = appointment.book(self.store, kit.booking_request(event_id="slot-2", contact_id="contact-2",
                                                                  booking_record_id="booking-2"), now=self.clock)
        self.clock.time = kit.clock_at("2026-12-25T03:30:00Z").time
        from_booking = appointment.settle_attendance(
            self.store, "client-a", second["appointment_id"], now=self.clock,
            attendance_reading={"source": "ghl_calendar", "read_at": "2026-12-25T03:35:00Z",
                                "source_record_id": "update-9", "attended": True})
        self.assertEqual(("unknown", True, appointment.ATTENDANCE_REASON),
                         (from_booking["state"], from_booking["settled"], from_booking["reason"]))
        counts = self.counts()
        self.assertEqual({"booked": 0, "attended": 0, "missed": 0, "cancelled": 0, "unknown": 2}, counts)

    def test_a_separate_reading_settles_missed_or_attended(self):
        self.clock.time = kit.clock_at(AFTER_START).time
        missed = appointment.settle_attendance(
            self.store, "client-a", self.appt, now=self.clock,
            attendance_reading={"source": "coach_roster", "read_at": "2026-12-24T23:40:00Z",
                                "source_record_id": "roster-1", "attended": False})
        self.assertEqual(("missed", True, False), (missed["state"], missed["settled"], missed["counted"]))
        self.assertEqual(["confirmed", "missed"], kit.statuses(self.store, self.appt))
        kit.make_event(self.store, self.clock, event_id="slot-2", title="Second call",
                       starts_at="2026-12-25T03:00:00Z")
        second = appointment.book(self.store, kit.booking_request(event_id="slot-2", contact_id="contact-2",
                                                                  booking_record_id="booking-2"), now=self.clock)
        self.clock.time = kit.clock_at("2026-12-25T03:30:00Z").time
        present = appointment.settle_attendance(
            self.store, "client-a", second["appointment_id"], now=self.clock,
            attendance_reading={"source": "coach_roster", "read_at": "2026-12-25T03:40:00Z",
                                "source_record_id": "roster-2", "attended": True})
        self.assertEqual(("attended", True, True), (present["state"], present["settled"], present["counted"]))
        self.assertEqual({"booked": 0, "attended": 1, "missed": 1, "cancelled": 0, "unknown": 0}, self.counts())
        again = appointment.settle_attendance(
            self.store, "client-a", self.appt, now=self.clock,
            attendance_reading={"source": "coach_roster", "read_at": "2026-12-24T23:41:00Z",
                                "source_record_id": "roster-1", "attended": False})
        self.assertEqual(("missed", False, "attendance is already recorded"),
                         (again["state"], again["settled"], again["reason"]))

    def test_a_late_door_scan_updates_a_missed_appointment_to_attended(self):
        self.clock.time = kit.clock_at(AFTER_START).time
        appointment.settle_attendance(
            self.store, "client-a", self.appt, now=self.clock,
            attendance_reading={"source": "coach_roster", "read_at": "2026-12-24T23:40:00Z",
                                "source_record_id": "roster-1", "attended": False})
        self.assertEqual("missed", self.body()["state"])
        late = appointment.record_attendance(self.store, self.mark(source_record_id="scan-late",
                                                                   occurred_at="2026-12-24T23:08:00Z"),
                                             now=self.clock)
        self.assertEqual(("attended", True), (late["state"], late["counted"]))
        self.assertEqual(["confirmed", "missed", "attended"], kit.statuses(self.store, self.appt))
        self.assertEqual({"booked": 0, "attended": 1, "missed": 0, "cancelled": 0, "unknown": 0}, self.counts())

    def test_a_late_confirmed_update_cannot_erase_a_separate_source_attendance_mark(self):
        self.clock.time = kit.clock_at(AFTER_START).time
        appointment.record_attendance(self.store, self.mark(), now=self.clock)
        counts = self.counts()
        answer = appointment.apply_update(self.store, self.update(status="confirmed",
                                                                  source_record_id="late-confirm-1"), now=self.clock)
        self.assertEqual((False, "attended"), (answer["accepted"], answer["state"]))
        self.assertEqual("attended", self.body()["state"])
        self.assertEqual(["confirmed", "attended"], kit.statuses(self.store, self.appt))
        self.assertEqual(1, len(self.store.find("client-a", ledger.ATTENDANCE)))
        self.assertEqual(counts, self.counts())
        self.assertEqual({"booked": 0, "attended": 1, "missed": 0, "cancelled": 0, "unknown": 0}, counts)

    def test_a_late_unknown_update_cannot_erase_a_separate_source_attendance_mark(self):
        self.clock.time = kit.clock_at(AFTER_START).time
        appointment.record_attendance(self.store, self.mark(), now=self.clock)
        counts = self.counts()
        answer = appointment.apply_update(self.store, self.update(status="unknown",
                                                                  source_record_id="late-unknown-1"), now=self.clock)
        self.assertEqual((False, "attended"), (answer["accepted"], answer["state"]))
        self.assertEqual("attended", self.body()["state"])
        self.assertEqual(["confirmed", "attended"], kit.statuses(self.store, self.appt))
        self.assertEqual(1, len(self.store.find("client-a", ledger.ATTENDANCE)))
        self.assertEqual(counts, self.counts())
        self.assertEqual({"booked": 0, "attended": 1, "missed": 0, "cancelled": 0, "unknown": 0}, counts)

    def test_late_confirmed_and_unknown_updates_cannot_erase_a_missed_mark(self):
        kit.make_event(self.store, self.clock, event_id="slot-2", title="Second call")
        second = appointment.book(self.store, kit.booking_request(event_id="slot-2", contact_id="contact-2",
                                                                  booking_record_id="booking-2"), now=self.clock)
        other = second["appointment_id"]
        self.clock.time = kit.clock_at(AFTER_START).time
        settled = appointment.settle_attendance(
            self.store, "client-a", other, now=self.clock,
            attendance_reading={"source": "coach_roster", "read_at": "2026-12-24T23:35:00Z",
                                "source_record_id": "roster-2", "attended": False})
        self.assertEqual(("missed", True), (settled["state"], settled["settled"]))
        counts = self.counts()
        for status in ("confirmed", "unknown"):
            with self.subTest(status=status):
                answer = appointment.apply_update(self.store, self.update(
                    appointment_id=other, status=status, source_record_id=f"late-{status}"), now=self.clock)
                self.assertEqual((False, "missed"), (answer["accepted"], answer["state"]))
        self.assertEqual("missed", self.body(other)["state"])
        self.assertEqual(["confirmed", "missed"], kit.statuses(self.store, other))
        self.assertEqual(counts, self.counts())
        self.assertEqual({"booked": 1, "attended": 0, "missed": 1, "cancelled": 0, "unknown": 0}, counts)

    def test_a_cancelled_appointment_refuses_an_attendance_mark_and_stays_cancelled(self):
        self.clock.time = kit.clock_at("2026-12-23T10:00:00Z").time
        appointment.cancel(self.store, "client-a", self.appt, reason="cancelled", now=self.clock)
        self.clock.time = kit.clock_at(AFTER_START).time
        for mark in (self.mark(), self.mark(attendance_source="coach_roster", source_record_id="roster-1",
                                            status="absent")):
            with self.subTest(status=mark["status"]), self.assertRaises(ledger.JourneyRefused) as caught:
                appointment.record_attendance(self.store, mark, now=self.clock)
            self.assertEqual("a cancelled appointment is not counted absent", str(caught.exception))
        with self.assertRaises(ledger.JourneyRefused):
            appointment.apply_update(self.store, self.update(status="attended", source="door_scan",
                                                             source_record_id="update-scan-1"), now=self.clock)
        self.assertEqual("cancelled", self.body()["state"])
        self.assertEqual([], self.store.find("client-a", ledger.ATTENDANCE))
        self.assertEqual(["confirmed", "cancelled"], kit.statuses(self.store, self.appt))
        self.assertEqual({"booked": 0, "attended": 0, "missed": 0, "cancelled": 1, "unknown": 0}, self.counts())

    def test_a_late_unknown_update_cannot_reopen_a_cancelled_appointment_for_attendance(self):
        self.clock.time = kit.clock_at("2026-12-23T10:00:00Z").time
        appointment.cancel(self.store, "client-a", self.appt, reason="cancelled", now=self.clock)
        self.clock.time = kit.clock_at(AFTER_START).time
        answer = appointment.apply_update(self.store, self.update(status="unknown", source_record_id="late-unknown-1"),
                                          now=self.clock)
        self.assertEqual((False, "cancelled"), (answer["accepted"], answer["state"]))
        with self.assertRaises(ledger.JourneyRefused):
            appointment.record_attendance(self.store, self.mark(), now=self.clock)
        self.assertEqual({"booked": 0, "attended": 0, "missed": 0, "cancelled": 1, "unknown": 0}, self.counts())

    def test_an_update_follows_confirmed_rescheduled_unknown_and_cancelled(self):
        self.clock.time = kit.clock_at("2026-12-23T10:00:00Z").time
        same = appointment.apply_update(self.store, self.update(status="confirmed"), now=self.clock)
        self.assertEqual((True, True), (same["accepted"], same["duplicate"]))
        moved = appointment.apply_update(self.store, self.update(status="rescheduled", source_record_id="update-1",
                                                                 new_starts_at="2026-12-26T23:00:00Z"), now=self.clock)
        self.assertEqual((True, "rescheduled", "2026-12-26T23:00:00Z"),
                         (moved["accepted"], moved["state"], moved["starts_at"]))
        self.assertEqual(3, len(moved["reminders_cancelled"]))
        unknown = appointment.apply_update(self.store, self.update(status="unknown", source_record_id="update-2"),
                                           now=self.clock)
        self.assertEqual((True, "unknown"), (unknown["accepted"], unknown["state"]))
        cancelled = appointment.apply_update(self.store, self.update(status="cancelled", source_record_id="update-3"),
                                             now=self.clock)
        self.assertEqual((True, "cancelled"), (cancelled["accepted"], cancelled["state"]))
        self.assertTrue(all(b["state"] == "cancelled" for b in kit.appointment_reminders(self.store, self.appt)))
        after = appointment.apply_update(self.store, self.update(status="confirmed", source_record_id="update-4"),
                                         now=self.clock)
        self.assertEqual((False, "cancelled"), (after["accepted"], after["state"]))
        with self.assertRaises(ledger.JourneyRefused):
            appointment.apply_update(self.store, self.update(calendar_id="calendar-2", source_record_id="update-5"),
                                     now=self.clock)

    def test_a_test_appointment_is_never_sent_to_or_counted(self):
        kit.make_event(self.store, self.clock, event_id="slot-test", title="Test call", environment="test")
        test = appointment.book(self.store, kit.booking_request(event_id="slot-test", contact_id="contact-2",
                                                                booking_record_id="booking-test"), now=self.clock)
        self.assertTrue(all(r["state"] == "cancelled" and r["reason"] == "test_environment"
                            for r in test["reminders"]))
        self.clock.time = kit.clock_at(AFTER_START).time
        appointment.record_attendance(self.store, {
            **kit.SCOPE, "appointment_id": test["appointment_id"], "attendance_source": "door_scan",
            "source_record_id": "test-scan-1", "status": "attended"}, now=self.clock)
        self.assertEqual("attended", self.body(test["appointment_id"])["state"])
        self.assertEqual({"booked": 1, "attended": 0, "missed": 0, "cancelled": 0, "unknown": 0}, self.counts())


if __name__ == "__main__":
    unittest.main()

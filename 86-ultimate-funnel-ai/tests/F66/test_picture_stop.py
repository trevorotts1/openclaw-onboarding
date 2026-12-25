"""F66-A5 and A6: picture cards from Result references, and stop over phase one's interrupt."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import f66_fixtures as fx  # noqa: E402
from ufa.core.contracts import records, tables  # noqa: E402


def picture_ref(number):
    return {"media_id": f"media-{number}", "file": f"runs/run-a/pictures/ad-{number}.png",
            "sha256": f"{number:064x}", "address": f"https://media.example.com/ad-{number}.png"}


class PictureCommand:
    """A studio module that returns the Result's own picture references."""

    module = "pictures"
    ACTIONS = ("picture.show",)
    INPUTS = {"picture.show": {"type": "object", "additionalProperties": False, "required": [], "properties": {}}}

    def __init__(self, now, refs, details=None):
        self.now, self.refs, self.details, self.called = now, list(refs), dict(details or {}), []

    def register(self, dispatcher):
        dispatcher.register("picture.show", self.INPUTS["picture.show"], self.handle, no_model=True)

    def handle(self, command):
        records.check("command", command)
        self.called.append(command["command_id"])
        return records.result_for(command, "done", "Made the pictures.", records.time_text(self.now()),
                                  details=self.details, pictures=list(self.refs),
                                  object_refs=[{"kind": "picture", "id": ref["media_id"]} for ref in self.refs])


class TestA5PictureCards(fx.World):
    def add_media(self, ref, *, caption, width=1200, height=800, size=184320):
        """One F14 media-library record, in the body F14's picture.store writes."""
        at = records.time_text(self.now())
        body = {
            "schema": "ufa-media-upload/v1", "state": "complete", "location_id": "location-a",
            "sha256": ref["sha256"], "file": ref["file"], "usage_rights": "Made for this client",
            "placement": "Square feed ad", "transport": "api", "picture": dict(ref), "checked_by": "session-reviewer-1",
            "folder": {"mode": "folders", "id": "folder-1", "name": "UFA run-a"},
            "media": {"file_id": ref["media_id"], "url": ref["address"], "http": 200, "name": ref["file"].rsplit("/", 1)[-1]},
            "liveness": {"live": True, "http": 200, "bytes": size, "content_type": "image/png", "format": "png",
                         "decodes": True, "width": width, "height": height, "sha256": ref["sha256"]},
            "image_qc": {"decision": "pass", "pass": True, "average": 9.1, "triggered_autofails": [],
                         "overlay_expected": caption, "overlay_seen": caption, "review_id": "review-1",
                         "reviewer_session": "session-reviewer-1", "reviewer_model": "reviewer-model",
                         "author_model": "writer-model", "author_session": "producer-session-1",
                         "independent_review": True, "reviewed_sha256": ref["sha256"], "scores": {"brief": 9.1}},
            "stored_at": at,
        }
        record = records.new("stored_record", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
                             run_id="run-a", kind="media_upload", record_id=f"media-upload-{ref['media_id']}", revision=1, body=body)
        return self.store.put("media_upload", record)

    def show(self, refs, *, origin=None, details=None):
        module = PictureCommand(self.now, refs, details=details)
        self.dispatcher = self.start(studio=[module])
        more = {"origin": origin} if origin is not None else {}
        asked = fx.make_command("picture.show", {}, target={"kind": "picture", "id": refs[0]["media_id"]}, number=1, **more)
        answer = self.dispatcher.submit(asked)
        self.assertEqual("done", answer["state"], answer["message"])
        return answer, module

    def test_with_an_origin_each_picture_in_the_result_gets_exactly_one_card_with_caption_and_size(self):
        first, second = picture_ref(1), picture_ref(2)
        self.add_media(first, caption="Evening class cover", width=1200, height=800, size=184320)
        self.add_media(second, caption="Second picture", width=640, height=480, size=90000)
        # The F14 Result names the picture twice (pictures and details.picture) and lists a second one.
        answer, module = self.show([first, second], origin=fx.APP, details={"picture": first})
        self.assertEqual([first, second], answer["pictures"])
        self.assertEqual(["command-1"], module.called)

        cards = [e for e in self.events("card") if e["card_kind"] == "picture"]
        self.assertEqual(2, len(cards))
        expected = [
            (first, {"media_ref": "media-1", "caption": "Evening class cover", "width": 1200, "height": 800, "bytes": 184320}),
            (second, {"media_ref": "media-2", "caption": "Second picture", "width": 640, "height": 480, "bytes": 90000}),
        ]
        for card, (ref, payload) in zip(cards, expected):
            self.assertEqual(payload, card["content"])
            self.assertEqual({"kind": "picture", "id": ref["media_id"]}, card["record"])
            self.assertEqual([{"view": "creative", "file": ref["file"]}], card["pictures"])
            self.assertEqual(payload["caption"], card["title"])
            self.assertEqual("done", card["state"])
            self.assertEqual(fx.APP, card["origin"])
        self.assertTrue(all(e.get("origin") == fx.APP for e in self.events()))
        self.assertEqual(([], [], {}), (self.host.children, self.host.workers, self.host.messages), "no model call")

    def test_the_same_command_with_no_origin_produces_no_picture_card_and_no_extra_event(self):
        first, second = picture_ref(1), picture_ref(2)
        self.add_media(first, caption="Evening class cover")
        self.add_media(second, caption="Second picture")
        answer, _ = self.show([first, second], origin=None)
        self.assertEqual([first, second], answer["pictures"])
        self.assertEqual([], self.events("card"))
        self.assertEqual(2, len(self.events()))
        self.assertTrue(all(e["event_type"] == "step" for e in self.events()))
        self.assertNotIn('"origin"', records.canonical(self.events()))

    def test_a_picture_whose_media_library_record_is_missing_gets_no_card_and_the_others_do(self):
        first, second = picture_ref(1), picture_ref(2)
        self.add_media(first, caption="Evening class cover")
        self.show([first, second], origin=fx.APP)
        cards = [e for e in self.events("card") if e["card_kind"] == "picture"]
        self.assertEqual(["media-1"], [c["content"]["media_ref"] for c in cards])


class TestA6Stop(fx.World):
    def campaign(self):
        return self.store.get("client-a", "campaign", "run-a")

    def completed_command(self, number):
        asked = fx.command("campaign.set_mode", number, inputs={"working_mode": "drive_it_myself"},
                           source_channel="command_center")
        self.store.begin_command(asked)
        return self.store.finish_command(records.result_for(
            asked, "done", "You are driving now.", records.time_text(self.now()), details={"working_mode": "drive_it_myself"}))

    def test_stop_calls_interrupt_once_lists_everything_and_emits_one_stopped_card_built_from_the_result(self):
        campaign = self.campaign()
        running_job = self.orders.queue_step(campaign, "ads.choose", "ads.choose",
                                             {"ad_set_id": "ads-1", "creative_ids": ["creative-1"]}, doer="agent")
        self.assertEqual(running_job["job_id"], self.store.claim_job("client-a", "agent-1", 600)["job_id"])
        done_job = self.orders.queue_step(campaign, "page.words", "page.build", {"page_key": "solo"}, doer="agent")
        self.assertEqual(done_job["job_id"], self.store.claim_job("client-a", "agent-1", 600)["job_id"])
        self.store.finish_job("client-a", done_job["job_id"], "agent-1", "done", result_ref="runs/run-a/solo/r1.html")
        waiting_job = self.orders.queue_step(campaign, "page.design", "page.build", {"page_key": "solo"}, doer="agent")

        finished = self.completed_command(20)
        open_command = fx.command("page.undo", 21, source_channel="command_center")
        self.store.begin_command(open_command)
        queued_command = fx.command("page.change_text", 22, source_channel="command_center")
        self.pending = [fx.command("campaign.set_mode", 20, inputs={"working_mode": "drive_it_myself"},
                                   source_channel="command_center"), queued_command]

        before_jobs = [job["job_id"] for job in self.store.jobs("client-a", "run-a")]
        stop = fx.command("campaign.stop", 30, source_channel="chat", origin=fx.APP)
        result = self.dispatcher.submit(stop)

        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("Stopped. 2 not started and cancelled, 2 already finished, 1 told to stop while at work, 1 could not be stopped.", result["message"])
        self.assertEqual(1, self.authority.interrupts, "phase one's interrupt was called once")
        details = result["details"]
        self.assertEqual([waiting_job["job_id"]], details["stopped_jobs"])
        self.assertEqual(["command-22"], details["cancelled_commands"])
        self.assertEqual(["command-21"], details["to_reconcile"])
        self.assertEqual([done_job["job_id"]], details["finished_jobs"])
        self.assertEqual(["command-20"], details["finished_commands"])
        self.assertEqual([running_job["job_id"]], details["running_jobs"])
        step = {job["job_id"]: tables.steps()[job["step"]]["words"] for job in (running_job, done_job, waiting_job)}
        self.assertEqual([f"Stopped: {step[waiting_job['job_id']]}", f"Stopped: {tables_words('page.change_text')}",
                          f"Told to stop while it was at work, and not started again: {tables_words('page.undo')}"], details["stopped"])
        self.assertEqual([f"Finished: {step[done_job['job_id']]}", f"Finished: {tables_words('campaign.set_mode')}"], details["finished"])
        self.assertEqual([f"Could not stop, it is still running: {step[running_job['job_id']]}"], details["could_not_stop"])

        states = {job["job_id"]: job["state"] for job in self.store.jobs("client-a", "run-a")}
        self.assertEqual({"running": running_job["job_id"], "done": done_job["job_id"], "stopped": waiting_job["job_id"]},
                         {state: job_id for job_id, state in states.items()})
        self.assertEqual(before_jobs, [job["job_id"] for job in self.store.jobs("client-a", "run-a")], "nothing new was started")
        self.assertEqual(1, self.campaign()["revision"])
        self.assertEqual("cancelled", self.store.result_of("client-a", "request-22")["state"])
        self.assertEqual("done", self.store.result_of("client-a", "request-20")["state"])
        self.assertEqual(finished, self.store.result_of("client-a", "request-20"))
        self.assertIsNone(self.store.result_of("client-a", "request-21"), "the sent command's result is not hidden or invented")
        self.assertIn(open_command["command_id"], [c["command_id"] for c in self.store.open_commands("client-a", "run-a")])

        cards = self.events("card")
        self.assertEqual(1, len(cards))
        card = cards[0]
        self.assertEqual("stopped", card["card_kind"])
        self.assertEqual({"kind": "campaign", "id": "run-a"}, card["record"])
        self.assertEqual("Stopped", card["title"])
        self.assertEqual("done", card["state"])
        self.assertEqual({"stopped": details["stopped"], "finished": details["finished"],
                          "could_not_stop": details["could_not_stop"]}, card["content"])
        self.assertEqual(fx.APP, card["origin"])
        for line in (f"{tables_words('campaign.stop')}: started.", result["message"]):
            matching = [e for e in self.events("step") if e["line"] == line]
            self.assertTrue(matching and all(e["origin"] == fx.APP for e in matching), line)

        again = self.dispatcher.submit(open_command)
        self.assertEqual("unknown", again["state"], "what was already sent is still answered as unknown, never cancelled")
        self.assertNotIn("command-21", result["details"]["cancelled_commands"])

    def test_work_that_was_told_to_stop_is_never_called_a_stop_that_failed(self):
        """The owner of a real page pressed Stop, the build ended 52 seconds later, and the card said three times "Could not stop work"."""
        for number in (40, 41):
            self.store.begin_command(fx.command("page.undo", number))
        result = self.dispatcher.submit(fx.command("campaign.stop", 42, source_channel="chat", origin=fx.APP))
        self.assertEqual("Stopped. 0 not started and cancelled, 0 already finished, 2 told to stop while at work.", result["message"])
        card, = self.events("card")
        self.assertEqual({"stopped": [f"Told to stop while it was at work, and not started again: {tables_words('page.undo')}"], "finished": [],
                          "could_not_stop": []}, card["content"], "said once, without the command's own number")
        self.assertEqual(["command-40", "command-41"], result["details"]["to_reconcile"], "the record still names each of them")

    def test_without_an_origin_the_stop_result_keeps_phase_ones_fields_and_no_card_is_sent(self):
        campaign = self.campaign()
        running = self.orders.queue_step(campaign, "ads.write", "ads.write", {"ad_set_id": "ads-1"}, doer="agent")
        self.store.claim_job("client-a", "agent-1", 600)
        waiting = self.orders.queue_step(campaign, "ads.draft", "ads.write", {"ad_set_id": "ads-2"}, doer="agent")
        sent = fx.command("page.undo", 7)
        self.store.begin_command(sent)
        self.pending = [fx.command("page.change_text", 8, source_channel="command_center")]

        stopped = self.dispatcher.submit(fx.command("campaign.stop", 9))
        self.assertEqual("done", stopped["state"], stopped["message"])
        self.assertEqual("Stopped. 2 not started and cancelled, 1 already sent and still being checked.", stopped["message"])
        self.assertEqual(1, self.authority.interrupts)
        self.assertEqual({"stopped_jobs": [waiting["job_id"]], "cancelled_commands": ["command-8"],
                          "to_reconcile": ["command-7"]}, stopped["details"])
        self.assertEqual(["running", "stopped"], [job["state"] for job in self.store.jobs("client-a", "run-a")])
        self.assertEqual([], self.events("card"))
        self.assertEqual(1, self.store.get("client-a", "campaign", "run-a")["revision"])

    def test_stop_with_no_authority_is_refused_and_nothing_is_touched(self):
        self.dispatcher.authority = None
        answer = self.dispatcher.submit(fx.command("campaign.stop", 1))
        self.assertEqual(("refused", "unavailable"), (answer["state"], answer["failure_code"]))
        self.assertEqual([], self.store.jobs("client-a", "run-a"))


def tables_words(action):
    return tables.actions().get(action, {}).get("words", action)


if __name__ == "__main__":
    fx.unittest.main()

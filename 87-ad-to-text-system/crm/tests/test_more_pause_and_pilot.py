"""The registration's own pilot-only check, and three things a pause report rests on."""
import contextlib
import unittest
from unittest.mock import patch

import crm
import worker
from crm.journal import InstallationBlocked
from crm.tests import test_pause as pause


class RegistrationPilotOnlyTests(unittest.TestCase):
    def test_a_registration_that_is_not_pilot_only_never_turns_the_bot_on(self):
        source = {key: key for key in ("companyId", "workspaceId", "locationId", "installationId")}
        signed = {"pilotOnly": True, "pilotContacts": "contact-list-digest", "scope": dict(source)}
        source["pilotContactDigest"] = "contact-list-digest"
        with patch("crm.registered_lines.verify_registration", return_value=(signed, None)):
            crm._require_pilot(source, True)  # control
            for value in (False, "true", 1, None):
                signed["pilotOnly"] = value
                with self.subTest(pilotOnly=value), self.assertRaisesRegex(InstallationBlocked, "opt-out screen"):
                    crm._require_pilot(source, True)


class OtherBot(pause.Api):
    def request(self, method, path, **options):
        answer = super().request(method, path, **options)
        if "id" in answer:
            answer["id"] = "another-bot"
        return answer


class PauseReportTests(unittest.TestCase):
    def box(self, api):
        return pause.PauseTests().box(api)

    def paused(self, api, lifecycle=None):
        stand_in = patch.object(crm, "_lifecycle", lifecycle) if lifecycle else contextlib.nullcontext()
        with self.box(api) as (root, job), stand_in:
            with self.assertRaises(InstallationBlocked) as ended:
                crm.command(job, root / "crm.json", lambda *_: None)
        return ended.exception

    def test_a_read_of_a_different_bot_is_not_stopped_and_writes_nothing(self):
        api = OtherBot()
        self.assertEqual(self.paused(api).pause_state, "not_stopped")
        self.assertNotIn("PUT bot", api.log)

    def test_unpublished_but_unfinished_says_so(self):
        def fails_after_unpublishing(job, journal, emit):
            emit("workflow", "review")
            emit("page", "review")  # a page not read as paused reports bot_off_page_up instead (test_pause_end)
            raise InstallationBlocked("the pause stopped after the page came down")

        self.assertEqual(self.paused(pause.Api(), fails_after_unpublishing).pause_state, "bot_off_unfinished")

    def test_an_archive_never_reports_the_bot_off(self):
        sent = []

        def post(action, data, signed=False):
            if action == "claim":
                return {"job": job, "fence": "0f8fad5b-d9cb-469f-a165-abcdefabcdef"}
            if "final" in data:
                sent.append(data)
            return {"ok": True}

        with self.box(pause.Api()) as (root, job):
            job["command"] = "archive"
            with patch.object(crm, "command", return_value=job["bindings"]), patch.object(worker, "post", post), \
                    patch.object(worker, "state", return_value=root), \
                    patch.object(worker, "service_scope", return_value=pause.IDENTITY | pause.SCOPE), \
                    patch.object(worker, "_verify_installation_binding"):
                self.assertTrue(worker.install_one())
        [report] = sent
        self.assertEqual(report["final"], "Archived")
        self.assertNotIn("pauseState", report)


if __name__ == "__main__":
    unittest.main()

"""The guard step's on-screen number must be the one the yes/no rows read. Synthetic only, no network or CRM."""
import unittest
from unittest.mock import patch

from crm.journal import InstallationBlocked, WriteRefused, digest
from crm.skill44 import definition, require_step_number
from crm.tests import test_skill44_native as native
from crm.tests.test_guard_credential import TOKEN, compile_screen, screen_fixture

WRONG = r"The safety step is numbered 2 but the yes/no step reads 1\. Stop and report\."
FIELDS = {"decisionField": "1.response.decision", "responseCampaignField": "1.response.campaignId",
          "responseRevisionField": "1.response.revision"}
HELD = {"type": "BEARER_TOKEN", "data": {"token": TOKEN}}


def row(authorization=HELD, number=None):
    guard = {"type": "custom_webhook", "attributes": {"authorization": authorization}}
    if number is not None:
        guard["stepIndex"] = number
    rows = [{"conditionType": "custom_webhook", "conditionSubType": name} for name in FIELDS.values()]
    condition = {"type": "if_else", "attributes": {"branches": [{"segments": [{"conditions": rows}]}]}}
    return {"workflowData": {"templates": [guard, condition]}}


class StepNumberTests(unittest.TestCase):
    def test_bound_with_the_number_the_rows_read_passes(self):
        require_step_number(row(number=1))

    def test_bound_with_another_number_refuses(self):
        with self.assertRaisesRegex(WriteRefused, WRONG):
            require_step_number(row(number=2), WriteRefused)

    def test_bound_without_a_whole_number_refuses(self):
        for number in (None, "1", 1.0, True):
            with self.subTest(number=number), self.assertRaisesRegex(InstallationBlocked, "Stop and report"):
                require_step_number(row(number=number))

    def test_no_saved_key_passes(self):
        for authorization in (None, {"type": "NONE", "data": None}, {"type": "NONE", "data": {}}):
            require_step_number(row(authorization))
        require_step_number(None)  # the captured route has no saved row to read


class PublishGateStepNumberTests(unittest.TestCase):
    """All three managed bound-guard checks, on the raw eight-step save."""

    create, saved = native.AdvancedCanvasBuildTests.create, native.AdvancedCanvasBuildTests.saved
    linked, managed, six, held = (getattr(native.ScreenBoundCredentialTests, name)
                                  for name in ("linked", "managed", "six", "held"))

    def setUp(self):
        fixture = screen_fixture()
        fixture.guard.update(FIELDS)
        self.client, _, self.draft = compile_screen(fixture)
        self.plan, self.token = dict(fixture.plan, publish=True), TOKEN
        self.wanted = dict(definition(self.draft["templates"], self.draft["trigger"], self.draft["allowMultiple"]),
                           name=self.draft["name"], folderId="folder-id",
                           targetActionId=self.draft["templates"][0]["id"])
        self.bindings = {"workflowId": "saved", "workflowApi": "managed", "workflowFolderId": "folder-id",
                         "workflowDigest": digest(self.wanted)}

    def screen(self, number, active=False):
        templates = native.advanced(self.draft["templates"])
        templates[0]["attributes"]["authorization"] = HELD
        templates[0]["stepIndex"] = number
        provider = self.linked(templates, active=active)
        if active:
            provider.row["status"] = "published"
        return self.managed(provider)

    def test_publish_writes_only_when_the_numbers_agree(self):
        from crm.managed import ManagedClient
        for number in (1, 2):
            client, reader = self.screen(number)
            client.routes["workflowDriver"] = "skill44-draft"
            writes = []

            def run(_client, name, _plan, _bindings, *, mutate=False):
                writes.append(name)

            with self.subTest(number=number), reader, patch("crm.managed.run_capture", run), \
                    patch.object(ManagedClient, "observe", return_value={"id": "saved"}):
                if number == 1:
                    client.mutate("workflow-published", self.plan, self.bindings, "key")
                    self.assertEqual(writes, ["workflow-published"])
                else:
                    with self.assertRaisesRegex(WriteRefused, WRONG):
                        client.mutate("workflow-published", self.plan, self.bindings, "key")
                    self.assertEqual(writes, [])

    def test_published_readbacks_refuse_a_wrong_number(self):
        from crm.managed import ManagedClient
        client, reader = self.screen(2, active=True)
        with reader, patch.object(ManagedClient, "check_workflow_graph", return_value=({}, {})):
            with self.assertRaisesRegex(InstallationBlocked, WRONG):
                client.observe("workflow-published", self.plan, self.bindings, "key")
            with self.assertRaisesRegex(InstallationBlocked, WRONG):
                client._workflow_handoff(self.plan, self.bindings, "key")


if __name__ == "__main__":
    unittest.main()

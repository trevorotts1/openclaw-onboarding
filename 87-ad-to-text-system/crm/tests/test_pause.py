"""A pause with no captured pause records: the bot goes off first and the run ends in a named state."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import crm
from crm import managed
from crm.journal import InstallationBlocked
from crm.routes import operation_keys

SCOPE = {"companyId": "co", "workspaceId": "ws", "locationId": "loc", "campaignId": "camp", "revision": 1}


class Api:
    """The CRM: one bot, the location, and nothing else."""

    def __init__(self, log, *, mode="auto-pilot", refuse=False):
        self.location, self.log, self.mode, self.refuse = "loc", log, mode, refuse

    def request(self, method, path, *, version="v3", body=None, **_):
        if path == "/locations/loc":
            return {"location": {"id": "loc", "name": "Workspace", "companyId": "provider"}}
        assert path == "/conversation-ai/agents/bot1", path
        self.log.append(method + " bot")
        if method == "PUT":
            if self.refuse:
                raise InstallationBlocked("refused by the CRM")
            self.mode = body["mode"]
        return {"id": "bot1", "locationId": "loc", "mode": self.mode}


class PauseTests(unittest.TestCase):
    def pause(self, *, agent_api="v3", bindings=None, **api_args):
        log, stages = [], []
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            state = root / "state"  # the journal sits outside it: no identity.json is needed here
            state.mkdir(mode=0o700)
            routes = {"scope": SCOPE, "permissionRevision": "p1", "installationId": "inst", "connectionRef": "ref",
                      "agentApi": agent_api, "agentActionsApi": agent_api, "workflowApi": "managed"}
            routes["operations"] = {key: {"method": routes[key.split(".")[0]], "evidenceRef": "e",
                                          "schemaRef": "s", "permitted": True} for key in operation_keys()}
            # Only what an install leaves behind: no page-pause, workflow-draft or handoff-active record.
            profile = {"scope": SCOPE, "permissionRevision": "p1", "routes": routes, "nativeOperations": {},
                       "appOrigin": sorted(managed.APP_ORIGINS)[0],
                       "locationName": "Workspace", "target": {"providerCompanyId": "provider"}}
            api = Api(log, **api_args)

            def hold(client, name, plan, bound, key, mode):
                log.append(name)
                return {"id": "dep", "operationKey": key, "enrollmentOpen": False,
                        **{k: plan[k] for k in ("locationId", "campaignId", "revision")}}

            job = {**SCOPE, "command": "pause", "commandRevision": 2, "runId": "run", "installationId": "inst",
                   "permissionRevision": "p1", "answers": {"owner": "o", "backupOwner": "b"},
                   "bindings": bindings or {"funnelId": "f", "stepId": "s", "pageId": "pg", "agentId": "bot1",
                                            "workflowId": "wf", "workflowDigest": "d" * 64,
                                            "workflowApi": "managed", "url": "https://x.example/p"}}
            env = {"AD_TO_TEXT_CRM_STATE_DIR": str(state), "AD_TO_TEXT_CRM_PERMISSION_REVISION": "p1"}
            with patch.dict(os.environ, env), patch.object(managed, "HighLevel", return_value=api), \
                    patch.object(crm, "HighLevel", return_value=api), \
                    patch.object(crm, "managed_client", lambda job: managed.ManagedClient(SCOPE, profile)), \
                    patch.object(managed.ManagedClient, "_deployment", hold):
                with self.assertRaises(InstallationBlocked) as ended:
                    crm.command(job, root / "crm.json", lambda name, status, details=None: stages.append((name, status)))
        return api, log, stages, str(ended.exception)

    def test_no_pause_records_ends_with_the_bot_off_and_says_what_is_left(self):
        api, log, stages, words = self.pause()
        self.assertEqual(api.mode, "off")
        self.assertEqual(log[:4], ["GET bot", "PUT bot", "GET bot", "deployment-hold"])
        self.assertEqual(words, "Bot off, automation still published, unpublish by hand")
        self.assertEqual(stages[-1], ("workflow", "blocked"))

    def test_a_bot_already_off_is_only_read(self):
        _, log, _, words = self.pause(mode="off")
        self.assertNotIn("PUT bot", log)
        self.assertIn("Bot off", words)

    def test_a_refused_bot_off_write_is_not_stopped(self):
        api, log, stages, words = self.pause(refuse=True)
        self.assertEqual(api.mode, "auto-pilot")
        self.assertTrue(words.startswith("NOT stopped."), words)
        self.assertEqual(stages[-1], ("agent", "blocked"))
        self.assertIn("deployment-hold", log, "entries are still closed")

    def test_a_route_that_cannot_switch_the_bot_off_is_not_stopped(self):
        api, log, stages, words = self.pause(agent_api="managed")
        self.assertNotIn("PUT bot", log)
        self.assertTrue(words.startswith("NOT stopped."), words)
        self.assertEqual(stages[-1], ("agent", "blocked"))

    def test_no_saved_bot_is_not_stopped(self):
        _, _, stages, words = self.pause(bindings={"funnelId": "f"})
        self.assertTrue(words.startswith("NOT stopped."), words)
        self.assertEqual(stages[-1], ("agent", "blocked"))


if __name__ == "__main__":
    unittest.main()

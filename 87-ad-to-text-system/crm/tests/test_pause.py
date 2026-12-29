"""A pause switches the CRM bot off first and never reports more than a fresh read shows.

The real ManagedClient and worker run against a fake HighLevel API and a fake Command Center.
"""
import contextlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import crm
import worker
from crm import managed
from crm.journal import InstallationBlocked
from crm.routes import operation_keys

SCOPE = {"companyId": "co", "workspaceId": "ws", "locationId": "loc", "campaignId": "camp", "revision": 1}
IDENTITY = {"tenantId": "ten", "installationId": "inst", "permissionRevision": "p1", "origin": "https://cc.example"}
BINDINGS = {"funnelId": "f", "stepId": "s", "pageId": "pg", "agentId": "bot1", "workflowId": "wf",
            "workflowDigest": "d" * 64, "workflowApi": "managed", "url": "https://x.example/p"}


class Api:
    """HighLevel: the location and one bot."""

    def __init__(self, *, mode="auto-pilot", refuse=False):
        self.location, self.mode, self.refuse, self.log = "loc", mode, refuse, []

    def request(self, method, path, *, version="v3", body=None, **_):
        if path == "/locations/loc":
            return {"location": {"id": "loc", "name": "Workspace", "companyId": "provider"}}
        assert path == "/conversation-ai/agents/bot1", path
        self.log.append(method + " bot")
        if method == "PUT":
            if self.refuse:
                raise InstallationBlocked("refused by the CRM: private provider detail")
            self.mode = body["mode"]
        return {"id": "bot1", "locationId": "loc", "mode": self.mode}


class Bots(Api):
    """HighLevel with several bots; the named ones refuse the off write."""

    def __init__(self, *refusing, **modes):
        super().__init__()
        self.modes, self.refusing = modes or {"bot1": "auto-pilot", "bot2": "auto-pilot"}, refusing

    def request(self, method, path, *, version="v3", body=None, **_):
        if path == "/locations/loc":
            return super().request(method, path, version=version)
        bot = path.rsplit("/", 1)[1]
        self.log.append(f"{method} {bot}")
        if method == "PUT":
            if bot in self.refusing:
                raise InstallationBlocked("refused by the CRM: private provider detail")
            self.modes[bot] = body["mode"]
        return {"id": bot, "locationId": "loc", "mode": self.modes[bot]}


class PauseTests(unittest.TestCase):
    @contextlib.contextmanager
    def box(self, api, *, agent_api="v3", bindings=None, bots=None):
        """An installed box with no page-pause, workflow-draft or handoff-active record."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / "state").mkdir(mode=0o700)  # the journal stays outside it: no identity.json needed
            routes = {"scope": SCOPE, "permissionRevision": "p1", "installationId": "inst", "connectionRef": "ref",
                      "agentApi": agent_api, "agentActionsApi": agent_api, "workflowApi": "managed"}
            routes["operations"] = {key: {"method": routes[key.split(".")[0]], "evidenceRef": "e",
                                          "schemaRef": "s", "permitted": True} for key in operation_keys()}
            profile = {"scope": SCOPE, "permissionRevision": "p1", "routes": routes, "nativeOperations": {},
                       "appOrigin": sorted(managed.APP_ORIGINS)[0], "locationName": "Workspace",
                       "target": {"providerCompanyId": "provider"}}

            def hold(client, name, plan, bound, key, mode):
                api.log.append(name)
                return {"id": "dep", "operationKey": key, "enrollmentOpen": False,
                        **{k: plan[k] for k in ("locationId", "campaignId", "revision")}}

            job = {**SCOPE, **IDENTITY, "commandOrigin": IDENTITY["origin"], "version": "ad-to-text.v1",
                   "command": "pause", "commandRevision": 2, "runId": "run", "planDigest": "plan",
                   "answers": {"owner": "o", "backupOwner": "b"}, "bindings": bindings or dict(BINDINGS)}
            if bots:
                job["bots"] = bots
            env = {"AD_TO_TEXT_CRM_STATE_DIR": str(root / "state"), "AD_TO_TEXT_CRM_PERMISSION_REVISION": "p1",
                   "AD_TO_TEXT_LOCATION_ID": "loc"}
            with patch.dict(os.environ, env), patch.object(managed, "HighLevel", return_value=api), \
                    patch.object(crm, "HighLevel", return_value=api), \
                    patch.object(crm, "managed_client", lambda job: managed.ManagedClient(SCOPE, profile)), \
                    patch.object(managed.ManagedClient, "_deployment", hold):
                yield root, job

    def pause(self, *, agent_api="v3", bindings=None, **api_args):
        api, stages = Api(**api_args), []
        with self.box(api, agent_api=agent_api, bindings=bindings) as (root, job):
            with self.assertRaises(InstallationBlocked) as ended:
                crm.command(job, root / "crm.json", lambda name, status, details=None: stages.append((name, status)))
        return api, stages, ended.exception

    def report(self, api, *, lifecycle=None, old_center=False, **box_args):
        """Run one pause through the worker and return every final report it tried to send."""
        sent = []

        def post(action, data, signed=False):
            if action == "claim":
                return {"job": job, "fence": "0f8fad5b-d9cb-469f-a165-70867728950e"}
            if "final" in data:
                sent.append({k: v for k, v in data.items() if k not in ("runId", "fence", "eventId")})
                if old_center and "pauseState" in data:
                    raise RuntimeError("409")
            return {"ok": True}

        records = patch.object(crm, "_lifecycle", lifecycle) if lifecycle else contextlib.nullcontext()
        with self.box(api, **box_args) as (root, job):
            with records, patch.object(worker, "post", post), patch.object(worker, "state", return_value=root), \
                    patch.object(worker, "service_scope", return_value=IDENTITY | SCOPE), \
                    patch.object(worker, "_verify_installation_binding"):
                self.assertTrue(worker.install_one())
        return sent

    def test_the_private_record_keeps_why_the_run_stopped(self):
        from creative import CreativeBlocked
        from crm.highlevel import ProviderRejected
        from crm.journal import WriteRefused
        for error, kept in ((InstallationBlocked("why it stopped"), "why it stopped"),
                            (CreativeBlocked("over the cap"), "over the cap"),
                            (ProviderRejected("/op", 422), "/op: provider status 422"),
                            (WriteRefused("nothing was sent"), "nothing was sent"),
                            (ValueError("may hold a secret"), None)):
            def post(action, data, signed=False):
                return {"job": job, "fence": "0f8fad5b-d9cb-469f-a165-70867728950e"} if action == "claim" else {"ok": True}

            with self.subTest(error=error), self.box(Api()) as (root, job), patch.object(crm, "command", side_effect=error), \
                    patch.object(worker, "post", post), patch.object(worker, "state", return_value=root), \
                    patch.object(worker, "service_scope", return_value=IDENTITY | SCOPE), \
                    patch.object(worker, "_verify_installation_binding"):
                self.assertTrue(worker.install_one())
                [record] = root.glob("*/interruption.json")
                self.assertEqual(json.loads(record.read_text()).get("reason"), kept)

    def test_no_pause_records_ends_with_the_bot_off_and_says_what_is_left(self):
        api, stages, ended = self.pause()
        self.assertEqual(api.mode, "off")
        self.assertEqual(api.log[:4], ["GET bot", "PUT bot", "GET bot", "deployment-hold"])
        self.assertEqual(api.log[-1], "GET bot", "the report rests on a fresh read")
        self.assertEqual(str(ended), "Bot off. The automation is not proven stopped and the page was not taken down: "
                         "unpublish both by hand.")
        self.assertEqual(ended.pause_state, "bot_off_published")
        self.assertEqual(stages[-1], ("workflow", "blocked"))

    def test_a_bot_already_off_is_only_read(self):
        api, _, ended = self.pause(mode="off")
        self.assertNotIn("PUT bot", api.log)
        self.assertEqual(ended.pause_state, "bot_off_published")

    def test_a_refused_bot_off_write_is_not_stopped(self):
        api, stages, ended = self.pause(refuse=True)
        self.assertEqual(api.mode, "auto-pilot")
        self.assertTrue(str(ended).startswith("NOT stopped."), ended)
        self.assertEqual((ended.pause_state, stages[-1]), ("not_stopped", ("agent", "blocked")))
        self.assertIn("deployment-hold", api.log, "entries are still closed")

    def test_a_route_that_cannot_switch_the_bot_off_is_not_stopped(self):
        api, _, ended = self.pause(agent_api="managed")
        self.assertNotIn("PUT bot", api.log)
        self.assertEqual(ended.pause_state, "not_stopped")

    def test_no_saved_bot_is_not_stopped(self):
        _, _, ended = self.pause(bindings={"funnelId": "f"})
        self.assertEqual(ended.pause_state, "not_stopped")

    def test_worker_says_paused_only_when_a_fresh_read_shows_the_bot_off(self):
        def finished(job, journal, emit):
            return {**job["bindings"], "published": False, "lifecycle": "pause"}

        api = Api()
        (only,) = self.report(api, lifecycle=finished)
        self.assertEqual((only["final"], only["pauseState"]), ("Paused", "off"))
        self.assertEqual((api.mode, api.log[-1]), ("off", "GET bot"))

        api = Api()

        def turned_on_again(job, journal, emit):
            api.mode, api.refuse = "auto-pilot", True
            return finished(job, journal, emit)

        (only,) = self.report(api, lifecycle=turned_on_again)
        self.assertEqual((only["final"], only["pauseState"]), ("Needs attention", "not_stopped"))

    def test_worker_sends_a_fixed_code_and_no_provider_text(self):
        (only,) = self.report(Api(refuse=True), lifecycle=lambda job, journal, emit: job["bindings"])
        self.assertEqual(only, {"stage": "agent", "state": "blocked", "final": "Needs attention",
                                "pauseState": "not_stopped"})
        (only,) = self.report(Api())
        self.assertEqual((only["stage"], only["pauseState"]), ("workflow", "bot_off_published"))

    def test_a_command_center_that_refuses_the_field_still_hears_how_the_run_ended(self):
        first, second = self.report(Api(), lifecycle=lambda job, journal, emit: job["bindings"], old_center=True)
        self.assertEqual((first["pauseState"], second["final"], "pauseState" in second), ("off", "Paused", False))
        first, second = self.report(Api(refuse=True), old_center=True)
        self.assertEqual(first["pauseState"], "not_stopped")
        self.assertEqual(second, {"stage": "agent", "state": "blocked", "final": "Needs attention"})

    def test_every_listed_bot_is_switched_off_and_named_as_read_off(self):
        def finished(job, journal, emit):
            return {**job["bindings"], "published": False, "lifecycle": "pause"}

        api = Bots()
        (only,) = self.report(api, lifecycle=finished, bots=["bot1", "bot2"])
        self.assertEqual(api.modes, {"bot1": "off", "bot2": "off"})
        self.assertEqual((only["pauseState"], only["botsOff"]), ("off", ["bot1", "bot2"]))

    def test_a_bot_that_will_not_switch_off_never_hides_or_skips_another(self):
        for refusing, off in (("bot2", ["bot1"]), ("bot1", ["bot2"])):
            with self.subTest(refusing):
                api = Bots(refusing)
                (only,) = self.report(api, bots=["bot1", "bot2"])
                self.assertEqual({bot: mode for bot, mode in api.modes.items() if mode == "off"}, {off[0]: "off"})
                self.assertEqual((only["final"], only["pauseState"], only["botsOff"]),
                                 ("Needs attention", "not_stopped", off))


if __name__ == "__main__":
    unittest.main()

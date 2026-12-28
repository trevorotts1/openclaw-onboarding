"""Until the opt-out screen ships, the CRM's own bot is armed for a pilot only. Offline."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import crm
from crm import digest
from crm.plan import install_plan
from crm.registered_lines import RECORD, provision_lines
import provision
import test_draft_agent_reuse as native

# "pilot mode" is the older refusal of a job whose pilotOnly is not a yes or no.
REFUSED = "opt-out screen isn't installed|pilot mode is unavailable"
BASE_JOB = native._job
GUARD = {"AD_TO_TEXT_GUARD_URL": "https://private.example.test/v1/guard"}
# Command Center never sends the contact list, only the digest of the sorted ids (jobs.ts pilotContactDigest).
CONTACTS = hashlib.sha256(json.dumps(["contact-one"], separators=(",", ":")).encode()).hexdigest()
DROP = object()
NOT_PILOT = {
    "client": {"pilotOnly": False, "pilotContactDigest": DROP},
    "client that carries a digest": {"pilotOnly": False},
    "pilotOnly missing": {"pilotOnly": DROP},
    "pilotOnly None": {"pilotOnly": None},
    "pilotOnly string": {"pilotOnly": "true"},
    "pilotOnly number": {"pilotOnly": 1},
    "digest missing": {"pilotContactDigest": DROP},
    "digest None": {"pilotContactDigest": None},
    "digest empty": {"pilotContactDigest": ""},
    "digest not a string": {"pilotContactDigest": ["contact-one"]},
    "contact list extended since provisioning": {
        "pilotContactDigest": hashlib.sha256(b'["contact-one","contact-two"]').hexdigest()},
    "another contact since provisioning": {"pilotContactDigest": hashlib.sha256(b'["contact-two"]').hexdigest()},
}


class Reached(Exception):
    """The next step after the pilot gate was called."""


def job(over, **more):
    value = {**BASE_JOB({}), "pilotOnly": True, "pilotContactDigest": CONTACTS, **more}
    for key, item in over.items():
        if item is DROP:
            value.pop(key)
        else:
            value[key] = item
    return value


def signed_writer(root, pilot):
    """A real writer registration, as provisioning signs it."""
    env = {"CC_PUBLIC_URL": "https://board.example.test", "AD_TO_TEXT_TENANT_ID": "tenant-one",
           "AD_TO_TEXT_COMPANY_ID": "company-one", "AD_TO_TEXT_INSTALLATION_ID": "installation-one",
           "AD_TO_TEXT_WORKSPACE_ID": "workspace-one", "AD_TO_TEXT_LOCATION_ID": "location-one",
           "AD_TO_TEXT_CRM_PERMISSION_REVISION": "grant-one", "AD_TO_TEXT_CRM_STATE_DIR": str(root),
           "AD_TO_TEXT_WRITER_SECRET": "a" * 64, "AD_TO_TEXT_PILOT_ONLY": "1" if pilot else "0"}
    target = {"origin": env["CC_PUBLIC_URL"], "tenantId": "tenant-one", "companyId": "company-one",
              "installationId": "installation-one", "workspaceId": "workspace-one",
              "locationId": "location-one", "permissionRevision": "grant-one"}
    identity = root / "identity.json"
    identity.write_text(json.dumps({k: v for k, v in target.items() if k != "permissionRevision"}))
    identity.chmod(0o600)
    pin, key, env[RECORD] = provision_lines(env, target, ["+12025550126"], "WRITER", pilot,
                                            ["contact-one"] if pilot else [])
    pin.write_text(json.dumps(key))
    pin.chmod(0o600)
    return env


class ProvisioningTests(unittest.TestCase):
    def profile(self, **over):
        return {"tenantId": "tenant", "installationId": "install", "locationId": "location", "companyId": "company",
                "workspaceId": "workspace", "permissionRevision": "1", "ownerSubject": "owner", "ownerChatId": "1",
                "companyName": "Company", "locationName": "Location", "commandOrigin": "https://console.example",
                "domain": "page.example", "publicBase": "https://relay.example/api/ad-to-text",
                "lines": ["+12025550126"], "calendars": [], "pilotOnly": True, "pilotContactIds": ["contact-one"],
                **over}

    def test_a_pilot_is_provisioned_with_exactly_one_contact(self):
        provision.identity(self.profile())
        provision.identity(self.profile(pilotOnly=False, pilotContactIds=[]))
        for contacts in ([], ["contact-one", "contact-two"], ["contact-one", "contact-one"], "c", None, {"c": 1}):
            with self.subTest(contacts=contacts), \
                    self.assertRaisesRegex(provision.SettingError, "a pilot can have only one contact"):
                provision.identity(self.profile(pilotContactIds=contacts))
        for contacts in ([1], [None], [["contact-one"]], [""], ["two words"]):
            with self.subTest(contacts=contacts), self.assertRaises((ValueError, TypeError)):
                provision.identity(self.profile(pilotContactIds=contacts))


class PilotGateTests(unittest.TestCase):
    def writers(self):
        """Writer environments as provisioning leaves them, then broken ones."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for name in ("pilot", "client"):
            (Path(temp.name).resolve() / name).mkdir(mode=0o700)
        pilot = signed_writer(Path(temp.name).resolve() / "pilot", True)
        client = signed_writer(Path(temp.name).resolve() / "client", False)
        return pilot, {
            "registration says client": client,
            "flag edited to pilot, registration says client": {**client, "AD_TO_TEXT_PILOT_ONLY": "1"},
            "flag says client, registration says pilot": {**pilot, "AD_TO_TEXT_PILOT_ONLY": "0"},
            "no registration": {k: v for k, v in pilot.items() if k != RECORD},
            "unreadable registration": {**pilot, RECORD: "{"},
            "nothing provisioned": {},
        }

    def check(self, call):
        """call(job_overrides) runs one arming route up to the step after the gate."""
        pilot, broken = self.writers()
        cases = [("real pilot", {}, pilot, True)]
        # A registration left over from the pilot must not carry a job that is no longer a pilot.
        cases += [(name, over, pilot, False) for name, over in NOT_PILOT.items()]
        cases += [(name, {}, env, False) for name, env in broken.items()]
        cases += [("registration of another " + key, {key: "another-one"}, pilot, False)
                  for key in ("companyId", "workspaceId", "locationId", "installationId")]
        for label, over, env, allowed in cases:
            with self.subTest(label), patch.dict(os.environ, {**GUARD, **env}, clear=True):
                if allowed:
                    with self.assertRaises(Reached):
                        call(over)
                    continue
                with self.assertRaisesRegex(crm.InstallationBlocked, REFUSED):
                    call(over)

    def test_install_publishes_and_arms_for_a_pilot_only(self):
        def install(over):
            with patch.object(native, "_job", lambda bindings: job(over, bindings=bindings)), \
                    patch("crm.publication_permitted", return_value=True), \
                    patch("crm.attach_domain", side_effect=Reached):
                native.DraftAgentReuseTests()._run("off")

        self.check(install)

    def lifecycle(self, action, over):
        with patch.dict(os.environ, GUARD):
            frozen = install_plan(job({}), native.FRAGMENT)
        bindings = {"funnelId": "funnel-one", "stepId": "step-one", "pageId": "page-one", "agentId": "agent-one",
                    "workflowId": "workflow-one", "fragment": native.FRAGMENT, "url": frozen["url"]}
        sent = job(over, command=action, commandRevision=2, runId="run-one", bindings=bindings)
        sent["approvals"] = {**sent["approvals"], "publish": True}
        with patch("crm._require_native_install_responder"), patch("crm.publication_permitted", return_value=True), \
                patch("crm.HighLevel", side_effect=Reached):
            crm.command(sent, Path(tempfile.gettempdir()) / "unused.json", lambda *_: None)

    def test_resume_arms_for_a_pilot_only(self):
        self.check(lambda over: self.lifecycle("resume", over))

    def test_pause_and_rollback_are_never_refused(self):
        for action in ("pause", "rollback"):
            with self.subTest(action), patch.dict(os.environ, {**GUARD, "AD_TO_TEXT_PILOT_ONLY": "0"}, clear=True), \
                    patch("crm._bot_off"):
                # A pause wraps a later failure in its own report, so look at what caused it.
                with self.assertRaises(Exception) as caught:
                    self.lifecycle(action, NOT_PILOT["client"])
                reached = caught.exception.__cause__ if action == "pause" else caught.exception
                self.assertIsInstance(reached, Reached)

    def test_import_adoption_for_a_pilot_only(self):
        ids = {k: k for k in ("agentId", "workflowId", "pageId", "funnelId", "stepId", "funnelFolderId",
                              "mediaFolderId", "workflowFolderId")}
        bridge = Mock(routes={"workflowApi": "v3"})
        bridge.agent_action_capture.return_value = {"translationReceipt": "verified"}
        bridge.observe.return_value = {"id": "pageId", "published": True,
                                       "pageContentDigest": hashlib.sha256(native.FRAGMENT.encode()).hexdigest()}

        def adopt(over):
            # The worker hands reconcile_import the plan it built from the job, never the job.
            plan = install_plan(job(over), native.FRAGMENT)
            saved = {**ids, "fragment": native.FRAGMENT, "url": plan["url"]}
            observed = {**ids, "url": plan["url"], "contentDigest": digest(native.FRAGMENT), "published": True,
                        "singleResponder": True}
            with patch("crm._recheck", side_effect=Reached):
                crm.reconcile_import(bridge, plan, saved, observed)

        self.check(adopt)


if __name__ == "__main__":
    unittest.main()

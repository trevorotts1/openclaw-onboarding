"""Synthetic v3 working-hours tests. No provider or client account is contacted."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import crm
from crm import activation, provider
from crm.highlevel import ProviderRejected
from crm.journal import InstallationBlocked, open_journal
from crm.managed import ManagedClient


def hours():
    return {"enabled": True, "channels": ["SMS"], "timezoneMode": "business",
            "schedule": {day: {"enabled": False, "slots": []} for day in
                         ("mon", "tue", "wed", "thu", "fri", "sat", "sun")},
            "continueConversations": {"enabled": False,
                "inactivityTimeout": {"value": 15, "unit": "minutes"}},
            "offHoursAutoReply": {"enabled": False, "message": ""},
            "followUp": {"enabled": False, "message": "Follow-up disabled."}}


def capture(settings):
    return {"schema": "ats.ghl.actions-capture.v1", "locationId": "location", "revision": 1,
            "goal": "guide", "translationReceipt": "reviewed", "workingHours": settings,
            "actions": [{"name": "ZHC ATS Stop", "type": "stopBot", "details": {"safe": True}},
                        {"name": "ZHC ATS Handoff", "type": "humanHandOver", "details": {"safe": True}}]}


def invalids():
    cases = []
    for change in (lambda h: h.update(channels=["SMS", "Email"]),
                   lambda h: h.update(timezoneMode="UTC"),
                   lambda h: h["offHoursAutoReply"].pop("message"),
                   lambda h: h.pop("followUp"),
                   lambda h: h.update(followUp=None),
                   lambda h: h["followUp"].update(enabled=True),
                   lambda h: h["followUp"].update(enabled=0),
                   lambda h: h["followUp"].pop("enabled"),
                   lambda h: h["followUp"].pop("message"),
                   lambda h: h["followUp"].update(message=" "),
                   lambda h: h["followUp"].update(message=12),
                   lambda h: h["followUp"].update(extra=True),
                   lambda h: h["offHoursAutoReply"].update(enabled=True),
                   lambda h: h["offHoursAutoReply"].update(sendNotification=True),
                   lambda h: h["schedule"].pop("sun"),
                   lambda h: h["continueConversations"]["inactivityTimeout"].update(value=0)):
        value = hours(); change(value); cases.append(value)
    return cases


class Api:
    location = "location"
    def __init__(self, altered=None):
        self.actions = []; self.hours = None; self.writes = []; self.altered = altered
    def request(self, method, path, body=None, version=None):
        if path.endswith("/actions"):
            if method == "GET": return {"success": True, "data": list(self.actions)}
            self.writes.append((method, path, copy.deepcopy(body)))
            item = {**copy.deepcopy(body), "id": "action-" + str(len(self.actions)), "agentId": "agent"}
            self.actions.append(item); return {"success": True, "data": item}
        if "/actions/" in path:
            return {"success": True, "data": next(a for a in self.actions if a["id"] == path.rsplit("/", 1)[1])}
        if path.endswith("/working-hours"):
            if method == "GET":
                if self.hours is None: raise ProviderRejected("read", 404)
                data = copy.deepcopy(self.hours)
                if self.altered: self.altered(data)
                return {"success": True, "data": data}
            self.writes.append((method, path, copy.deepcopy(body))); self.hours = copy.deepcopy(body)
            return {"success": True, "data": {}}
        raise AssertionError("unexpected provider request")


class State:
    def apply(self, name, intent, write, observe, fields, known_id=None):
        value = observe(known_id, "fixture")
        if value is None:
            result_id = write("fixture")
            value = observe(result_id, "fixture")
        return value


class WorkingHoursTests(unittest.TestCase):
    def test_recover_approved_agent_name_after_lost_create_response(self):
        plan = {"name": "Campaign", "agentName": "Campaign assistant", "goal": "guide",
                "personality": "warm", "prompt": "help"}
        ready = {"agentApi": "v3", "smsPrimaryId": "primary"}
        api, bridge = Mock(location="location"), Mock()
        bridge.agent_action_capture.return_value = capture(hours())
        bridge.sms_primary.return_value = "primary"
        bridge.checked_responder.side_effect = lambda plan, identifier, agent, primary: agent
        bridge.ensure_agent_actions.side_effect = lambda plan, identifier, state: identifier
        row = dict(provider.native_agent_body(plan, ready), id="saved", locationId="location")
        api.search_agents.return_value = []
        api.request.side_effect = [TimeoutError(), row]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "agent.json"
            with self.assertRaises(TimeoutError), open_journal(path, {}) as state:
                provider.ensure_agent(api, state, plan, ready, bridge)
            api.search_agents.return_value = [row]
            with open_journal(path, {}) as state:
                self.assertEqual(provider.ensure_agent(api, state, plan, ready, bridge), "saved")
            with self.assertRaisesRegex(InstallationBlocked, "unbound"), open_journal(path.with_name("other.json"), {}) as state:
                provider.ensure_agent(api, state, plan, ready, bridge)
        self.assertEqual([call.args[0] for call in api.request.call_args_list], ["POST", "GET"])

    def test_full_v3_shape_and_disabled_followup(self):
        valid = hours(); self.assertIs(provider.validate_working_hours(valid), valid)
        contact_time = hours(); contact_time["timezoneMode"] = "contact"
        self.assertIs(provider.validate_working_hours(contact_time), contact_time)
        for value in invalids():
            with self.subTest(value=value), self.assertRaises(InstallationBlocked):
                provider.validate_working_hours(value)

    def test_invalid_capture_blocks_before_journal_and_any_provider_write(self):
        plan = {"locationId": "location"}
        for invalid in invalids():
            bridge = Mock(); bridge.agent_action_capture.return_value = capture(invalid)
            with self.subTest(value=invalid), patch.object(crm, "install_plan", return_value=plan), \
                    patch.object(crm, "identity", return_value={}), \
                    patch.object(crm, "HighLevel") as api, \
                    patch.object(crm, "managed_client", return_value=bridge), \
                    patch.object(crm, "open_journal") as journal:
                with self.assertRaises(InstallationBlocked): crm.install({}, "", None, lambda *_: None)
                journal.assert_not_called(); bridge.preflight.assert_not_called()
                api.return_value.request.assert_not_called()

    def test_missing_capture_blocks_before_journal(self):
        plan = {"locationId": "location"}
        for bad in (None, [], "missing"):
            bridge = Mock(); bridge.agent_action_capture.return_value = bad
            with self.subTest(capture=bad), patch.object(crm, "install_plan", return_value=plan), \
                    patch.object(crm, "identity", return_value={}), \
                    patch.object(crm, "HighLevel"), \
                    patch.object(crm, "managed_client", return_value=bridge), \
                    patch.object(crm, "open_journal") as journal:
                with self.assertRaises(InstallationBlocked): crm.install({}, "", None, lambda *_: None)
                journal.assert_not_called(); bridge.preflight.assert_not_called()

    def test_working_hours_change_during_preflight_blocks_before_page_write(self):
        plan = {"locationId": "location"}
        for mutation in (lambda h: h["followUp"].update(enabled=True),
                         lambda h: h["followUp"].update(message="Changed text")):
            selected = capture(hours()); bridge = Mock(); bridge.agent_action_capture.return_value = selected
            def change(_plan):
                mutation(selected["workingHours"])
                return {}
            bridge.preflight.side_effect = change
            with self.subTest(mutation=mutation), patch.object(crm, "install_plan", return_value=plan), \
                    patch.object(crm, "identity", return_value={}), patch.object(crm, "HighLevel"), \
                    patch.object(crm, "managed_client", return_value=bridge), \
                    patch.object(crm, "_verify_readiness"), patch.object(crm, "_pin") as pin, \
                    patch.object(crm, "draft_page") as draft, patch.object(crm, "open_journal"):
                with self.assertRaises(InstallationBlocked): crm.install({}, "", None, lambda *_: None)
                pin.assert_not_called(); draft.assert_not_called()

    def test_invalid_hours_block_agent_and_actions_before_provider_or_journal(self):
        plan = {"name": "Synthetic", "goal": "guide", "revision": 1}
        for invalid in invalids():
            bridge = Mock(); bridge.agent_action_capture.return_value = capture(invalid)
            api, state = Mock(), Mock(); api.location = "location"
            with self.subTest(value=invalid), self.assertRaises(InstallationBlocked):
                provider.ensure_agent(api, state, plan, {"agentApi": "v3"}, bridge)
            api.request.assert_not_called(); api.search_agents.assert_not_called(); state.apply.assert_not_called()
            with self.subTest(stage="actions", value=invalid), self.assertRaises(InstallationBlocked):
                provider.attach_agent_actions(api, state, plan, "agent", {}, bridge)
            api.request.assert_not_called(); state.apply.assert_not_called()

    def test_valid_followup_is_sent_disabled_and_verified_exactly(self):
        api = Api(); bridge = Mock(); bridge.agent_action_capture.return_value = capture(hours())
        bridge.validate_agent_actions.return_value = True
        bridge.agent_settings.return_value = {"runtime": "native_ghl", "workingHoursVerified": True,
                                               "nonPrimary": True, "mode": "off"}
        plan = {"goal": "guide", "revision": 1}
        provider.attach_agent_actions(api, State(), plan, "agent", {}, bridge)
        sent = [b for method, path, b in api.writes if path.endswith("/working-hours")]
        self.assertEqual(len(sent), 1); self.assertEqual(sent[0]["followUp"], hours()["followUp"])
        self.assertIs(sent[0]["followUp"]["enabled"], False)
        for changed in (lambda h: h["followUp"].update(enabled=True),
                        lambda h: h["followUp"].update(message="Different"),
                        lambda h: h.pop("followUp")):
            fake = Api(altered=changed); fake.hours = hours()
            with self.subTest(changed=changed), self.assertRaises(InstallationBlocked):
                provider.attach_agent_actions(fake, State(), plan, "agent", {}, bridge)
            self.assertEqual(fake.writes, [], "unsafe readback must block every action and hours write")

    def test_disabled_followup_preserves_ordinary_approved_message(self):
        approved = hours(); approved["followUp"]["message"] = "We will respond during business hours."
        api = Api(); bridge = Mock(); bridge.agent_action_capture.return_value = capture(approved)
        bridge.validate_agent_actions.return_value = True
        bridge.agent_settings.return_value = {"runtime": "native_ghl", "workingHoursVerified": True,
                                               "nonPrimary": True, "mode": "off"}
        provider.attach_agent_actions(api, State(), {"goal": "guide", "revision": 1}, "agent", {}, bridge)
        self.assertEqual(api.hours["followUp"], approved["followUp"])
        self.assertIs(api.hours["followUp"]["enabled"], False)

    def test_uncertain_working_hours_write_is_reconciled_never_replayed(self):
        for stored in (True, False):
            class UncertainApi(Api):
                def request(self, method, path, body=None, version=None):
                    if method == "POST" and path.endswith("/working-hours"):
                        self.writes.append((method, path, copy.deepcopy(body)))
                        if stored:
                            self.hours = copy.deepcopy(body)
                        raise ConnectionError("synthetic uncertain response")
                    return super().request(method, path, body=body, version=version)
            api = UncertainApi(); bridge = Mock(); bridge.agent_action_capture.return_value = capture(hours())
            bridge.validate_agent_actions.return_value = True
            bridge.agent_settings.return_value = {"runtime": "native_ghl", "workingHoursVerified": True,
                                                  "nonPrimary": True, "mode": "off"}
            plan = {"goal": "guide", "revision": 1}
            with self.subTest(stored=stored), tempfile.TemporaryDirectory() as directory:
                journal = Path(directory) / "journal.json"
                with open_journal(journal, {}) as state, self.assertRaises(ConnectionError):
                    provider.attach_agent_actions(api, state, plan, "agent", {}, bridge)
                with open_journal(journal, {}) as state:
                    if stored:
                        self.assertEqual(provider.attach_agent_actions(api, state, plan, "agent", {}, bridge)["id"], "agent")
                    else:
                        with self.assertRaises(InstallationBlocked):
                            provider.attach_agent_actions(api, state, plan, "agent", {}, bridge)
                self.assertEqual(sum(path.endswith("/working-hours") for _, path, _ in api.writes), 1)

    def test_activation_and_managed_readback_refuse_unsafe_capture(self):
        for invalid in invalids():
            client = Mock(); client.agent_action_capture.return_value = capture(invalid)
            with self.subTest(value=invalid), self.assertRaises(InstallationBlocked):
                activation.check_actions(client, {"goal": "guide"}, {})
            client.validate_agent_actions.assert_not_called()
            managed = ManagedClient.__new__(ManagedClient); managed._section = Mock(return_value={"workingHours": invalid})
            managed.api = Mock()
            with self.assertRaises(InstallationBlocked): managed.agent_settings({}, "agent")
            managed.api.request.assert_not_called()

    def test_managed_readback_compares_followup_message_and_false(self):
        m = ManagedClient.__new__(ManagedClient); m._section = Mock(return_value={"workingHours": hours()})
        m.checked_responder = Mock(return_value={"mode": "off", "isPrimary": False})
        m.api = Mock()
        for changed, expected in ((None, True), (lambda h: h["followUp"].update(enabled=True), False),
                                  (lambda h: h["followUp"].update(message="changed"), False),
                                  (lambda h: h.pop("followUp"), False)):
            observed = hours()
            if changed: changed(observed)
            m.api.request.side_effect = [{}, {"success": True, "data": observed}]
            with self.subTest(changed=changed): self.assertIs(m.agent_settings({}, "agent")["workingHoursVerified"], expected)

if __name__ == "__main__": unittest.main()

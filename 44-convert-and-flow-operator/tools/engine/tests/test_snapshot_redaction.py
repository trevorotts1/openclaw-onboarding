"""Snapshots never hold a webhook security value, and restore keeps it bound.

Every value here is invented.
"""
import json
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

from cli_anything.gohighlevel import gohighlevel_cli as cli_module
from cli_anything.gohighlevel.internal import guards
from cli_anything.gohighlevel.internal.adapter import (
    AdapterResult, InternalAdapter, drop_read_only_triggers)
from cli_anything.gohighlevel.utils import snapshot_manager as sm

TOKEN, KEY = "fake-bearer-value-alpha", "fake-header-key-value-bravo"
URL = "https://example.invalid/hook"


def _workflow(token=TOKEN, key=KEY, url=URL, step="s1"):
    return {"id": "WF001", "name": "Synthetic", "version": 3, "workflowData": {"templates": [
        {"id": step, "name": "Guard", "type": "custom_webhook", "attributes": {
            "url": url,
            "authorization": {"type": "BEARER", "data": {"token": token}},
            "headers": [{"key": "Content-Type", "value": "application/json"},
                        {"key": "X-Api-Key", "value": key}]}}]}}


def _client(live):
    client = MagicMock()
    client.location_id = "LOC001"
    client.request.side_effect = lambda method, path, body=None, **k: (
        live if method == "GET" else {"ok": True})
    return client


def _puts(client):
    return [c.args[2] for c in client.request.call_args_list if c.args[0] == "PUT"]


@pytest.fixture(autouse=True)
def data_root(tmp_path, monkeypatch):
    monkeypatch.setenv("CAF_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(guards, "data_dir", lambda: tmp_path)
    return tmp_path


def test_no_written_file_holds_a_secret_and_restore_keeps_the_binding(data_root):
    workflow = _workflow()
    adapter = MagicMock(location_id="LOC001")
    adapter.get_workflow.return_value = MagicMock(ok=True, data=_workflow())
    snap = sm.capture_payload("LOC001", "WF001", workflow)
    guards.snapshot_workflow(adapter, "WF001", "guards")
    written = [f.read_text() for f in data_root.rglob("*") if f.is_file()]
    assert len(written) == 2
    assert not any(TOKEN in text or KEY in text for text in written)
    assert workflow == _workflow()  # the caller's dict is not changed
    client = _client(_workflow())
    sm.restore(client, "WF001", snap)
    (body,) = _puts(client)
    assert body["workflowData"] == _workflow()["workflowData"]


@pytest.mark.parametrize("live", [
    _workflow(url="https://elsewhere.invalid/hook"), _workflow(step="other"),
    _workflow(token="", key=""), {"id": "WF001", "workflowData": {"templates": []}},
])
def test_restore_refuses_rather_than_unbind_or_move_a_secret(live):
    snap = sm.capture_payload("LOC001", "WF001", _workflow())
    if not live["workflowData"]["templates"] or not live["workflowData"]["templates"][0][
            "attributes"]["authorization"]["data"]["token"]:
        for step in live["workflowData"]["templates"]:
            step["attributes"].update(authorization={"type": "NONE", "data": None}, headers=[])
    client = _client(live)
    with pytest.raises(ValueError, match="Re-enter them in the CRM by hand for: Guard"):
        sm.restore(client, "WF001", snap)
    assert not _puts(client)


def test_restoring_a_deleted_workflow_says_what_to_re_enter():
    snap = sm.capture_payload("LOC001", "WF001", _workflow())
    client = _client(None)
    with pytest.raises(RuntimeError, match="Re-enter them in the CRM by hand for: Guard"):
        sm.restore(client, "WF001", snap)


def test_an_old_unredacted_snapshot_still_restores(data_root):
    old = data_root / "old.json"
    old.write_text(json.dumps(_workflow()), encoding="utf-8")
    client = _client(_workflow(token="fake-newer-token-000000"))
    sm.restore(client, "WF001", old)
    (body,) = _puts(client)
    assert body["workflowData"] == _workflow()["workflowData"]


def test_a_redacted_body_cannot_be_written_to_the_crm():
    snap = sm.capture_payload("LOC001", "WF001", _workflow())
    with pytest.raises(ValueError, match="redacted snapshot"):
        drop_read_only_triggers(json.loads(snap.read_text()))


def _patch_trigger(data_root, monkeypatch, read_ok=True, live=None):
    """The real command and adapter over a fake CRM; only the transport is replaced."""
    crm = {"workflow": live or _workflow(), "puts": 0}
    adapter = InternalAdapter.__new__(InternalAdapter)
    adapter.location_id = "LOC001"

    def call(method, path, body, **_):
        if method == "GET":
            return AdapterResult(ok=read_ok, data=json.loads(json.dumps(crm["workflow"])) if read_ok else None,
                                 error=None if read_ok else "invented outage")
        crm["puts"] += 1
        crm["workflow"] = body
        return AdapterResult(ok=True, data={})

    adapter._call = call
    monkeypatch.setattr(cli_module, "_get_internal_client", lambda ctx: adapter)
    monkeypatch.setattr(cli_module, "_loc", lambda ctx: "LOC001")
    monkeypatch.setattr(cli_module, "_require_experimental", lambda ctx: None)
    trigger = data_root / "trigger.json"
    trigger.write_text(json.dumps({"type": "customer_reply", "name": "t"}), encoding="utf-8")
    result = CliRunner().invoke(cli_module.cli, [
        "workflows", "patch-trigger", "--workflow-id", "WF001", "--trigger-json", str(trigger)])
    written = [f.read_text() for f in data_root.rglob("*") if f.is_file() and f != trigger]
    return result, crm, written


def test_patch_trigger_keeps_a_bound_webhook_value(data_root, monkeypatch):
    result, crm, written = _patch_trigger(data_root, monkeypatch)
    assert result.exit_code == 0, result.output
    assert crm["puts"] == 1 and crm["workflow"]["newTriggers"] == [{"type": "customer_reply", "name": "t"}]
    assert crm["workflow"]["workflowData"] == _workflow()["workflowData"]
    assert written  # the pre-write snapshot


def test_patch_trigger_puts_no_secret_in_a_file_or_its_output(data_root, monkeypatch):
    result, _, written = _patch_trigger(data_root, monkeypatch)
    assert written and not any(TOKEN in text or KEY in text for text in written + [result.output])


@pytest.mark.parametrize("flags", [[], ["--json"]])
@pytest.mark.parametrize("command", ["patch-trigger", "update"])
def test_dry_run_prints_no_secret(data_root, monkeypatch, command, flags):
    """Real adapter and safety gate; only the network transport is replaced."""
    monkeypatch.setenv("CAF_DRY_RUN", "false")  # the CLI sets it; this restores it afterwards
    transport = MagicMock()
    transport.request.side_effect = lambda method, path, body=None: _workflow()
    adapter = InternalAdapter("LOC001", transport=transport)
    monkeypatch.setattr(cli_module, "_get_internal_client", lambda ctx: adapter)
    monkeypatch.setattr(cli_module, "_loc", lambda ctx: "LOC001")
    monkeypatch.setattr(cli_module, "_require_experimental", lambda ctx: None)
    source = data_root / "source.json"
    source.write_text(json.dumps(_workflow() if command == "update"
                                 else {"type": "customer_reply", "name": "t"}), encoding="utf-8")
    flag = "--from-json" if command == "update" else "--trigger-json"
    result = CliRunner().invoke(cli_module.cli, flags + [
        "--dry-run", "workflows", command, "--workflow-id", "WF001", flag, str(source)])
    assert result.exit_code == 0 and "[DRY RUN] Would send: PUT" in result.output, result.output
    assert TOKEN not in result.output and KEY not in result.output
    assert sm.SNAPSHOT_MARKER in result.output and URL in result.output
    assert all(c.args[0] == "GET" for c in transport.request.call_args_list)


MASKED = {"stars": "********", "dots": "\u2022\u2022\u2022\u2022", "plain dots": "...",
          "partial": "abcd****12", "redacted": "[REDACTED]", "empty": "", "marker": sm.SNAPSHOT_MARKER,
          "null data": None, "empty data": {}, "no data": "absent",
          "all x": "XXXXXXXX", "two stars": "FAKE**37", "nested": {"key": {"value": "********"}},
          "empty authorization": "{}"}
REFUSED = "masked, empty or missing login value for: Guard"


def _masked_workflow(form):
    value = MASKED[form]
    if form == "empty authorization":
        live = _workflow()
        live["workflowData"]["templates"][0]["attributes"]["authorization"] = {}
        return live
    live = _workflow(token=value) if isinstance(value, str) else _workflow()
    attributes = live["workflowData"]["templates"][0]["attributes"]
    if form == "no data":
        del attributes["authorization"]["data"]
    elif not isinstance(value, str):
        attributes["authorization"]["data"] = value
    return live


@pytest.mark.parametrize("form", MASKED)
def test_patch_trigger_refuses_a_masked_read(data_root, monkeypatch, form):
    result, crm, _ = _patch_trigger(data_root, monkeypatch, live=_masked_workflow(form))
    assert result.exit_code == 1 and REFUSED in result.output, result.output
    assert crm["puts"] == 0


def test_a_masked_secret_header_is_refused(data_root, monkeypatch):
    result, crm, _ = _patch_trigger(data_root, monkeypatch, live=_workflow(key="********"))
    assert result.exit_code == 1 and REFUSED in result.output and crm["puts"] == 0, result.output


@pytest.mark.parametrize("authorization", [{"type": "NONE", "data": None}, None])
def test_patch_trigger_still_writes_a_webhook_that_has_no_login(data_root, monkeypatch, authorization):
    live = _workflow()
    live["workflowData"]["templates"][0]["attributes"].update(
        authorization=authorization, headers=[{"key": "Content-Type", "value": ""}])
    result, crm, _ = _patch_trigger(data_root, monkeypatch, live=live)
    assert result.exit_code == 0 and crm["puts"] == 1, result.output


@pytest.mark.parametrize("command", ["patch-email", "update", "restore"])
def test_every_other_write_back_refuses_a_masked_login(data_root, monkeypatch, command):
    snapshot = sm.capture_payload("LOC001", "WF001", _workflow())
    live = _masked_workflow("stars")
    adapter = InternalAdapter.__new__(InternalAdapter)
    adapter.location_id = "LOC001"
    writes = []

    def call(method, path, body, **_):
        if method != "GET":
            writes.append(body)
        return AdapterResult(ok=True, data=json.loads(json.dumps(live)))

    adapter._call = call
    monkeypatch.setattr(cli_module, "_get_internal_client", lambda ctx: adapter)
    monkeypatch.setattr(cli_module, "_loc", lambda ctx: "LOC001")
    monkeypatch.setattr(cli_module, "_require_experimental", lambda ctx: None)
    source = data_root / "source.json"
    source.write_text(json.dumps(live), encoding="utf-8")
    arguments = {"patch-email": ["--step-id", "s1", "--subject", "Invented"],
                 "update": ["--from-json", str(source)],
                 "restore": ["--snapshot", str(snapshot)]}[command]
    result = CliRunner().invoke(cli_module.cli,
                                ["workflows", command, "--workflow-id", "WF001"] + arguments)
    assert result.exit_code == 1 and REFUSED in result.output, result.output
    assert writes == []


@pytest.mark.parametrize("command", ["patch-email", "restore"])
def test_patch_email_and_restore_still_write_a_step_with_no_login(data_root, monkeypatch, command):
    live = _workflow()
    live["workflowData"]["templates"][0]["attributes"].update(
        authorization={"type": "NONE", "data": None}, headers=[], body="Invented body")
    snapshot = sm.capture_payload("LOC001", "WF001", live)
    adapter = InternalAdapter.__new__(InternalAdapter)
    adapter.location_id = "LOC001"
    writes = []

    def call(method, path, body, **_):
        if method != "GET":
            writes.append(body)
        return AdapterResult(ok=True, data=json.loads(json.dumps(live)))

    adapter._call = call
    monkeypatch.setattr(cli_module, "_get_internal_client", lambda ctx: adapter)
    monkeypatch.setattr(cli_module, "_loc", lambda ctx: "LOC001")
    monkeypatch.setattr(cli_module, "_require_experimental", lambda ctx: None)
    arguments = (["--step-id", "s1", "--subject", "Invented"] if command == "patch-email"
                 else ["--snapshot", str(snapshot)])
    result = CliRunner().invoke(cli_module.cli,
                                ["workflows", command, "--workflow-id", "WF001"] + arguments)
    assert result.exit_code == 0 and len(writes) == 1, result.output


def test_patch_trigger_writes_nothing_when_the_live_read_fails(data_root, monkeypatch):
    result, crm, written = _patch_trigger(data_root, monkeypatch, read_ok=False)
    assert result.exit_code == 1
    assert crm["puts"] == 0 and written == []

"""Snapshots never hold a webhook security value, and restore keeps it bound.

Every value here is invented.
"""
import json
from unittest.mock import MagicMock

import pytest

from cli_anything.gohighlevel.internal import guards
from cli_anything.gohighlevel.internal.adapter import drop_read_only_triggers
from cli_anything.gohighlevel.utils import snapshot_manager as sm

TOKEN, KEY = "fake-bearer-0123456789", "fake-header-key-9876543210"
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

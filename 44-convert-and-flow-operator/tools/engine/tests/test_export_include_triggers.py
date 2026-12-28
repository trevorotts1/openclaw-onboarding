"""`workflows export --include-triggers`: request path and no write-back.

Offline: a real InternalGHLClient with a mocked transport records every request.
"""
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from cli_anything.gohighlevel.gohighlevel_cli import cli
from cli_anything.gohighlevel.internal.adapter import drop_read_only_triggers
from cli_anything.gohighlevel.utils.ghl_internal_client import InternalGHLClient

BARE = "/workflow/LOC001/WF001"
WORKFLOW = {
    "id": "WF001", "name": "Synthetic", "status": "draft", "version": 3,
    "workflowData": {"templates": [
        {"id": "n1", "type": "sms", "next": "n2"},
        {"id": "n2", "type": "end", "parentKey": "n1"},
    ]},
}
TRIGGERS = [{"id": "T1", "type": "customer_reply"}]
# The shape the live CRM answers ?includeTriggers=true with.
WRAPPED = {"workflowData": WORKFLOW, "permissionMeta": {}, "triggers": TRIGGERS,
           "dependentAssets": {}}


@pytest.fixture()
def crm(tmp_path, monkeypatch):
    """(run, calls): run a `workflows` verb; calls collects (method, path, body)."""
    monkeypatch.setenv("CAF_DATA_DIR", str(tmp_path))
    # The owner-approval gate is not under test (and needs a live record).
    for gate in ("cli_anything.gohighlevel.utils.ghl_internal_client.check_write",
                 "cli_anything.gohighlevel.utils.safety_gate.check_write"):
        monkeypatch.setattr(gate, lambda *a, **k: None)
    calls, reply = [], [WRAPPED]

    def transport(method, path, body=None):
        calls.append((method, path, body))
        if method == "GET" and path.endswith("?includeTriggers=true"):
            return reply[0]
        return dict(WORKFLOW) if method == "GET" else {"ok": True}

    client = InternalGHLClient(MagicMock(), "LOC001")
    client._adapter.transport = MagicMock(call_count=0)
    client._adapter.transport.request.side_effect = transport

    def run(*args, check=True):
        with patch("cli_anything.gohighlevel.gohighlevel_cli._get_internal_client",
                   return_value=client):
            result = CliRunner().invoke(
                cli, ["--location-id", "LOC001", "--experimental", "workflows", *args])
        if check:
            assert result.exit_code == 0, result.output
        return result

    run.reply = reply
    return run, calls


def _export(run, tmp_path, name, *flags):
    out = tmp_path / name
    run("export", "--workflow-id", "WF001", "--out", str(out), *flags)
    return out


def _puts(calls):
    return [body for method, _path, body in calls if method == "PUT"]


def test_export_asks_for_triggers_only_with_the_flag(crm, tmp_path):
    run, calls = crm
    plain = _export(run, tmp_path, "plain.json")
    full = _export(run, tmp_path, "full.json", "--include-triggers")
    assert [c[1] for c in calls] == [BARE, BARE + "?includeTriggers=true"]
    assert "triggers" not in json.loads(plain.read_text())
    assert json.loads(full.read_text()) == dict(WORKFLOW, triggers=TRIGGERS)


def test_update_sends_the_same_body_from_either_export(crm, tmp_path):
    run, calls = crm
    for name, flags in (("plain.json", ()), ("full.json", ("--include-triggers",))):
        out = _export(run, tmp_path, name, *flags)
        run("update", "--workflow-id", "WF001", "--from-json", str(out))
    plain, full = _puts(calls)
    assert full == plain and "triggers" not in full


def test_restore_of_a_flagged_export_does_not_write_triggers(crm, tmp_path):
    run, calls = crm
    out = _export(run, tmp_path, "full.json", "--include-triggers")
    run("restore", "--workflow-id", "WF001", "--snapshot", str(out))
    (body,) = _puts(calls)
    assert "triggers" not in body and body["workflowData"] == WORKFLOW["workflowData"]


def test_only_workflow_put_bodies_are_stripped():
    definition = {"name": "v4", "triggers": TRIGGERS}
    assert drop_read_only_triggers(definition) is definition
    sync = {"workflowData": {}, "newTriggers": TRIGGERS}
    assert drop_read_only_triggers(sync) is sync


@pytest.mark.parametrize("shape", [
    {}, {"error": "nope"}, dict(WORKFLOW), dict(WORKFLOW, triggers=TRIGGERS),
    dict(WRAPPED, triggers=None), {"workflowData": WORKFLOW},
])
def test_unrecognized_triggers_reply_writes_no_export(crm, tmp_path, shape):
    run, _calls = crm
    run.reply[0] = shape
    out = tmp_path / "bad.json"
    result = run("export", "--workflow-id", "WF001", "--out", str(out),
                 "--include-triggers", check=False)
    assert result.exit_code != 0 and not out.exists()


SKILL = Path(__file__).resolve().parents[3]
FIXTURE = SKILL / "tests" / "fixtures" / "advanced-canvas-guard-first.json"


def _wrapped(flat):
    """The live reply for a saved workflow, from the flat shape export writes."""
    workflow = {k: v for k, v in flat.items() if k != "triggers"}
    return {"workflowData": workflow, "permissionMeta": {},
            "triggers": flat["triggers"], "dependentAssets": {}}


def test_export_of_the_real_reply_shape_passes_the_graph_check(crm, tmp_path):
    run, _calls = crm
    flat = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run.reply[0] = _wrapped(flat)
    out = _export(run, tmp_path, "full.json", "--include-triggers")
    assert json.loads(out.read_text()) == flat
    result = subprocess.run(
        [sys.executable, str(SKILL / "tools" / "validate_graph.py"), "graph",
         "--export", str(out)], capture_output=True, text=True)
    assert json.loads(result.stdout)["verdict"] == "PASS", result.stdout


def test_update_refuses_a_wrapped_file_and_writes_nothing(crm, tmp_path):
    run, calls = crm
    wrapped = tmp_path / "wrapped.json"
    wrapped.write_text(json.dumps(_wrapped(dict(WORKFLOW, triggers=TRIGGERS))), encoding="utf-8")
    result = run("update", "--workflow-id", "WF001", "--from-json", str(wrapped), check=False)
    assert result.exit_code != 0 and "wrapped" in result.output, result.output
    assert not _puts(calls)


def test_the_shared_put_guard_refuses_a_wrapped_body():
    with pytest.raises(ValueError, match="wrapped"):
        drop_read_only_triggers(_wrapped(dict(WORKFLOW, triggers=TRIGGERS)))

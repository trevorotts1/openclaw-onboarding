"""Shared stand-ins for the F115 tests: a recording forwarder, a recording local handler, a quiet host.

No network, no model and no message to any person: the host fails the test if anything tries to
message the owner, and the forwarder only records calls and answers from a script.
"""
import copy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ENGINE))
from ufa.core.contracts import records, stand_ins, tables  # noqa: E402
from ufa.doors.cloud import LostConnection, Unreachable  # noqa: E402

OWNER = {"kind": "owner", "id": "owner-1"}


def example(name, **changes):
    return {**copy.deepcopy(tables.examples()["contracts"][name]), **changes}


def shape(name, **changes):
    return {**copy.deepcopy(tables.examples()["shapes"][name]), **changes}


def command(action="campaign.set_mode", number=1, **changes):
    """A valid Command, the way the F09 tests build one."""
    ask = copy.deepcopy(tables.actions()[action]["example"])
    base = example("command", action=action, target=ask["target"], inputs=ask["inputs"],
                   command_id=f"command-{number}", request_key=f"request-{number}",
                   expected_revision=int(ask["target"]["kind"] == "campaign"))
    base.update(changes)
    return records.check("command", base)


def app_result(asked, now, message="Done by the app."):
    """A checked Result answering `asked`, with the action's own example outputs."""
    outputs = tables.actions()[asked["action"]]["example"]["outputs"]
    return records.result_for(asked, "done", message, records.time_text(now()), details=copy.deepcopy(outputs),
                              object_refs=[dict(asked["target"])])


class QuietHost(stand_ins.OpenClawHostStandIn):
    """Fails the test when anything asks it for a model, a worker or a message to a person."""

    def model_connection(self, role):
        raise AssertionError("a model was asked for")

    def start_skill71_worker(self, *args, **more):
        raise AssertionError("a worker was started")

    def message_owner(self, client_id, text, *, message_key):
        raise AssertionError("a message was sent to a person")


class FakeForwarder:
    """Stands in for Command Center's local forwarder (F120). Records every call; sends nothing.

    `on_forward` is a function of the forwarded command, or an exception to raise.
    `on_status` is a function of the request key, an exception, or None (no answer yet)."""

    def __init__(self, now, *, on_forward=None, on_status=None):
        self.now = now
        self.on_forward, self.on_status = on_forward, on_status
        self.forwards, self.statuses = [], []

    def forward(self, forwarded):
        self.forwards.append(copy.deepcopy(forwarded))
        if isinstance(self.on_forward, BaseException):
            raise self.on_forward
        if callable(self.on_forward):
            return self.on_forward(copy.deepcopy(forwarded))
        return app_result(forwarded, self.now)

    def status(self, request_key):
        self.statuses.append(request_key)
        if isinstance(self.on_status, BaseException):
            raise self.on_status
        if callable(self.on_status):
            return self.on_status(request_key)
        return self.on_status


class RecordingLocal:
    """Stands in for the box dispatcher's submit: records the command, answers with a checked Result."""

    def __init__(self, now):
        self.now, self.commands = now, []

    def __call__(self, asked):
        self.commands.append(copy.deepcopy(asked))
        return app_result(asked, self.now, message="Done here.")


class World(unittest.TestCase):
    """One client's campaign in a stand-in store, a quiet host and a report that says the app is off."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="f115-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.now = stand_ins.Clock()
        self.host = QuietHost(self.folder)
        self.store = stand_ins.StoreStandIn(host=self.host, now=self.now, stage_reporter=stand_ins.StageReporterStandIn())
        self.store.put("campaign", example("campaign"))
        self.store.put("binding", example("binding"))
        self.report = shape("access_report")
        self.access = stand_ins.ModuleStandIn("access", now=self.now, answers={
            "report": lambda *_a, **_k: copy.deepcopy(self.report),
            "run_view": lambda *_a, **_k: shape("run_view", pending_actions=[])})

    def app_on(self):
        self.report = shape("access_report", app={"turned_on": True, "open_path": "/funnel-runs/run-a"})

    def door(self, forwarder=None, local=None, **more):
        from ufa.doors.cloud import CloudDoor
        return CloudDoor(local=local if local is not None else RecordingLocal(self.now),
                         forwarder=forwarder if forwarder is not None else FakeForwarder(self.now),
                         access=self.access, store=self.store, now=self.now, **more)

    def snapshot(self):
        """What the box store holds, read back: the campaign, its events, its jobs and its answers."""
        return (self.store.get("client-a", "campaign", "run-a"),
                self.store.events("client-a", "run-a"),
                self.store.jobs("client-a", "run-a"),
                [self.store.result_of("client-a", f"request-{n}") for n in range(1, 10)])


__all__ = ["ENGINE", "LostConnection", "OWNER", "QuietHost", "RecordingLocal", "FakeForwarder", "Unreachable",
           "World", "app_result", "command", "copy", "example", "records", "shape", "stand_ins", "tables", "unittest"]

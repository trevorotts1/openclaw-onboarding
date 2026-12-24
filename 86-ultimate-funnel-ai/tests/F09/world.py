"""One client's campaign with every neighbour played by its F01 stand-in. No network, no model, no message."""
import copy
import sys
import tempfile
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ENGINE))
from ufa.campaign.commands import Dispatcher  # noqa: E402
from ufa.core.contracts import records, stand_ins, tables  # noqa: E402

OWNER = {"kind": "owner", "id": "owner-1"}
CHAT = {"door": "chat", "ref": "turn-1"}


def example(name, **changes):
    return {**copy.deepcopy(tables.examples()["contracts"][name]), **changes}


def shape(name, **changes):
    return {**copy.deepcopy(tables.examples()["shapes"][name]), **changes}


def command(action, number=1, **changes):
    """A valid Command; `number` makes its command id and request key its own."""
    ask = copy.deepcopy(tables.actions()[action]["example"]) if action in tables.actions() else {"target": {"kind": "campaign", "id": "run-a"}, "inputs": {}}
    base = example("command", action=action, target=ask["target"], inputs=ask["inputs"], command_id=f"command-{number}",
                   request_key=f"request-{number}", expected_revision=int(ask["target"]["kind"] == "campaign"))
    base.update(changes)
    return records.check("command", base)


class QuietHost(stand_ins.OpenClawHostStandIn):
    """A host that fails the test when anything asks it for a model or a worker."""

    def model_connection(self, role):
        raise AssertionError("a model was asked for")

    def start_skill71_worker(self, *args, **more):
        raise AssertionError("a worker was started")


class World(unittest.TestCase):
    """`next_step` and `modules` may be set before `start()`."""
    MODULES = ("history", "skill48_selection", "skill48_creative", "skill71", "skill06", "report_delivery", "skill44")

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now = stand_ins.Clock()
        self.child = {"exit_code": 0, "output": "", "error_output": "", "timed_out": False}
        self.host = QuietHost(folder.name, skills={23: "skills/23"}, child=lambda *_: dict(self.child))
        self.reporter = stand_ins.StageReporterStandIn()
        self.store = stand_ins.StoreStandIn(host=self.host, now=self.now, stage_reporter=self.reporter)
        self.store.put("campaign", example("campaign"))
        self.store.put("binding", example("binding"))
        self.approvals = stand_ins.ApprovalsStandIn(now=self.now)
        self.modules = {name: stand_ins.ModuleStandIn(name, now=self.now) for name in self.MODULES}
        self.pending, self.report = [], shape("access_report")
        self.access = stand_ins.ModuleStandIn("access", now=self.now, answers={
            "report": lambda *_, **__: copy.deepcopy(self.report),
            "run_view": lambda *_: shape("run_view", pending_actions=copy.deepcopy(self.pending))})
        self.orders = stand_ins.WorkOrdersStandIn(self.store, stage_reporter=self.reporter, now=self.now)
        self.start()

    def start(self, **more):
        self.dispatcher = Dispatcher(self.store, self.now, **{
            "host": self.host, "access": self.access, "work_orders": self.orders,
            "authority": stand_ins.AuthorityStandIn(self.approvals, store=self.store, now=self.now),
            "modules": [self.approvals, *self.modules.values()], **more})
        return self.dispatcher

    def do(self, action, number=1, state="done", **changes):
        result = self.dispatcher.submit(command(action, number, **changes))
        self.assertEqual(state, result["state"], result["message"])
        return result

    def events(self, kind=None):
        return [e for e in self.store.events("client-a", "run-a") if kind in (None, e["event_type"])]

    def jobs(self):
        return self.store.jobs("client-a", "run-a")

    def campaign(self):
        return self.store.get("client-a", "campaign", "run-a")

    def handled(self):
        return [c["action"] for m in self.modules.values() for c in m.handled]

    def hand_over(self, step="page.words", inputs=None, **more):
        return self.dispatcher.hand_over("client-a", "run-a", step, more.pop("action", "ads.write"), inputs or {"ad_set_id": "ads-1"},
                                         **{"doer": "agent", "department": "marketing", "origin": CHAT, **more})


__all__ = ["CHAT", "ENGINE", "OWNER", "World", "command", "copy", "example", "records", "shape", "stand_ins", "tables", "unittest"]

"""Shared fixtures for the F66 tests: one client's campaign, a quiet host, stand-in neighbours and a real dispatcher."""
import copy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ENGINE))
from ufa.campaign.commands import Dispatcher  # noqa: E402
from ufa.campaign.commands.pending import run_pending  # noqa: E402
from ufa.core.contracts import records, stand_ins, tables  # noqa: E402

OWNER = {"kind": "owner", "id": "owner-1"}
CHAT = {"door": "chat", "ref": "turn-1"}
APP = {"door": "app", "ref": "studio:chat_demo_1"}
PAGE = "run-a:solo:A"
HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Saved test page</title>
</head>
<body>
<section data-section="hero" id="hero" class="hero">
  <h1 id="title">Start today</h1>
  <p class="lede">Bring your notes and leave with a plan.</p>
</section>
</body>
</html>
"""


def example(name, **changes):
    return {**copy.deepcopy(tables.examples()["contracts"][name]), **changes}


def shape(name, **changes):
    return {**copy.deepcopy(tables.examples()["shapes"][name]), **changes}


def command(action, number=1, **changes):
    """A valid Command; actions not in actions.json get the campaign target and empty inputs."""
    ask = copy.deepcopy(tables.actions()[action]["example"]) if action in tables.actions() else {
        "target": {"kind": "campaign", "id": "run-a"}, "inputs": {}}
    base = example("command", action=action, target=ask["target"], inputs=ask["inputs"], command_id=f"command-{number}",
                   request_key=f"request-{number}", expected_revision=int(ask["target"]["kind"] == "campaign"))
    base.update(changes)
    return records.check("command", base)


def make_command(action, inputs, *, target=None, number=1, **changes):
    base = example("command", action=action, inputs=dict(inputs), target=target or {"kind": "campaign", "id": "run-a"},
                   command_id=f"command-{number}", request_key=f"request-{number}", expected_revision=0)
    base.update(changes)
    return records.check("command", base)


class QuietHost(stand_ins.OpenClawHostStandIn):
    """A host that keeps files and fails the test if anything asks for a model, a worker, a child or a message."""

    def model_connection(self, role):
        raise AssertionError("a model was asked for")

    def run_child(self, argv, **more):
        raise AssertionError("a child process was started")

    def start_skill71_worker(self, *args, **more):
        raise AssertionError("a worker was started")

    def message_owner(self, client_id, text, *, message_key):
        raise AssertionError("a message was sent")


class CountingAuthority(stand_ins.AuthorityStandIn):
    """Phase one's interruption with a count, so a stop that calls it twice is caught."""

    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        self.interrupts = 0

    def interrupt(self, client_id, run_id):
        self.interrupts += 1
        return super().interrupt(client_id, run_id)


class World(unittest.TestCase):
    """`modules` may be set before setUp's Dispatcher is replaced with start()."""
    MODULES = ("history", "skill48_selection", "skill48_creative", "skill71", "skill06", "report_delivery", "skill44")

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="f66-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.now = stand_ins.Clock()
        self.host = QuietHost(self.folder)
        self.reporter = stand_ins.StageReporterStandIn()
        self.store = stand_ins.StoreStandIn(host=self.host, now=self.now, stage_reporter=self.reporter)
        self.store.put("campaign", example("campaign"))
        self.store.put("binding", example("binding"))
        self.approvals = stand_ins.ApprovalsStandIn(now=self.now)
        self.modules = {name: stand_ins.ModuleStandIn(name, now=self.now) for name in self.MODULES}
        self.pending, self.report = [], shape("access_report")
        self.access = stand_ins.ModuleStandIn("access", now=self.now, answers={
            "report": lambda *_: copy.deepcopy(self.report),
            "run_view": lambda *_: shape("run_view", pending_actions=copy.deepcopy(self.pending))})
        self.orders = stand_ins.WorkOrdersStandIn(self.store, stage_reporter=self.reporter, now=self.now)
        self.authority = CountingAuthority(self.approvals, store=self.store, now=self.now)
        self.dispatcher = self.start()

    def start(self, *, studio=(), modules=None):
        chosen = [self.approvals, *(self.modules.values() if modules is None else modules), *studio]
        return Dispatcher(self.store, self.now, host=self.host, access=self.access, work_orders=self.orders,
                          authority=self.authority, modules=chosen)

    def do(self, action, number=1, state="done", **changes):
        result = self.dispatcher.submit(command(action, number, **changes))
        if state is not None:
            self.assertEqual(state, result["state"], result["message"])
        return result

    def submit(self, action, inputs, *, number=1, state="done", target=None, **changes):
        result = self.dispatcher.submit(make_command(action, inputs, number=number, target=target, **changes))
        if state is not None:
            self.assertEqual(state, result["state"], result["message"])
        return result

    def events(self, kind=None, command_id=None):
        return [event for event in self.store.events("client-a", "run-a")
                if kind in (None, event["event_type"]) and (command_id is None or event.get("command_id") == command_id)]

    def add_page(self, html=HTML, *, page_key="solo", version="A", revision=1, client_id="client-a", run_id="run-a"):
        html_file = self.host.keep_file(client_id, run_id, f"{page_key}/{version}/r{revision}.html", html.encode("utf-8"))
        body = shape("page_revision", page_key=page_key, version=version, html_file=html_file)
        record = records.new("stored_record", client_id=client_id, workspace_id="workspace-a", location_id="location-a",
                             run_id=run_id, kind="page_revision", record_id=f"{run_id}:{page_key}:{version}",
                             revision=revision, body=body)
        return self.store.put("page_revision", record)

    def add_page_card(self, record_id=PAGE, revision=1, *, lines=("Built the page",), origin=None, title=None):
        record = self.store.get("client-a", "page_revision", record_id, revision=revision)
        body = record["body"]
        more = {"origin": copy.deepcopy(origin)} if origin is not None else {}
        event = records.new("card_event", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
                            run_id="run-a", event_id=f"card:seed:{record_id}:r{revision}",
                            occurred_at=records.time_text(self.now()), event_type="card", card_kind="page",
                            record={"kind": "page", "id": record_id, "revision": revision},
                            title=title or f"Page {body['page_key']}, version {body['version']}, revision {revision}",
                            state="draft", html_file=body["html_file"], pictures=[], content={"lines": list(lines)},
                            next_actions=[], **more)
        return self.store.emit(event)


__all__ = ["APP", "CHAT", "CountingAuthority", "ENGINE", "HTML", "OWNER", "PAGE", "QuietHost", "World", "command",
           "example", "make_command", "records", "run_pending", "shape", "stand_ins", "tables", "unittest"]

"""One client's schedule on F01's stand-ins, with small scripted modules beside it."""
import copy
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import records, stand_ins  # noqa: E402
from ufa.core.contracts.contract_tests import example, shape  # noqa: E402
from ufa.core.contracts.interfaces import NotAuthorized  # noqa: E402
from ufa.operations.scheduler import Scheduler  # noqa: E402

CLIENT, OTHER, RUN = "client-a", "client-b", "run-a"


def utc(*moment):
    return datetime(*moment, tzinfo=timezone.utc)


class Host(stand_ins.OpenClawHostStandIn):
    """Counts every call for a model, a child process or a worker session. The scheduler turns a raised
    error into a line of its summary, so a test looks at the list and not for an exception."""

    def __init__(self, folder, **more):
        super().__init__(folder, **more)
        self.asked_for, self.tell = [], "sent"

    def model_connection(self, role):
        self.asked_for.append(role)

    def run_child(self, argv, **more):
        self.asked_for.append(argv)

    def start_skill71_worker(self, *asked):
        self.asked_for.append(asked)

    def message_owner(self, client_id, text, *, message_key):
        if self.tell == "unavailable":
            return {"message_key": message_key, "state": "unavailable", "line": "No way to say it."}
        return super().message_owner(client_id, text, message_key=message_key)

    def send_event(self, event):
        # An older Command Center has none of the routes: it knows no run and cannot be told of one.
        return {"state": "unknown_run", "line": "Not found."} if self.view == "older" else super().send_event(event)


class Module:
    """Stands in for one question: `calls` is what was asked, `answer` a value or a function."""

    def __init__(self, method, answer):
        self.calls, self.answer = [], answer
        setattr(self, method, self._ask)

    def _ask(self, *asked):
        self.calls.append(copy.deepcopy(asked))
        return self.answer(*asked)


class Delivery:
    """`report.send` as F49 owes it: the yes is checked again for this very report, then it is sent once."""

    def __init__(self, world):
        self.world, self.sent, self.before = world, [], None

    def handle(self, command):
        world, at, report_id = self.world, records.time_text(self.world.clock()), command["inputs"]["report_id"]
        try:
            world.authority.check(command, "report_delivery", {"kind": "report", "id": report_id})
        except NotAuthorized as exc:
            return records.result_for(command, "refused", str(exc), at, failure_code="not_authorized", retry="after_owner",
                                      recovery_action="Ask the owner.")
        self.sent.append(report_id)
        if self.before:
            self.before()
        report = world.store.get(command["client_id"], "report", report_id)
        world.store.put("report", {**report, "revision": report["revision"] + 1, "provider_status": "sent"})
        return records.result_for(command, "done", "Sent. Sent is not read.", at, details={
            "report_id": report_id, "provider_status": "sent", "provider_message_id": None})


class World:
    def __init__(self, case, at=utc(2026, 12, 22, 14, 30), zone="America/New_York", view="up", **schedule):
        folder = tempfile.mkdtemp()
        case.addCleanup(shutil.rmtree, folder)
        self.clock = stand_ins.Clock(at)
        self.host = Host(folder, view=view)
        self.store = stand_ins.StoreStandIn(host=self.host, now=self.clock)
        self.store.put("campaign", example("campaign"))
        self.store.put("binding", example("binding", timezone=zone))
        self.approvals = stand_ins.ApprovalsStandIn(now=self.clock)
        self.authority = stand_ins.AuthorityStandIn(self.approvals, store=self.store, now=self.clock)
        self.recovery = Module("run_checks", lambda client_id, run_id: [])
        self.reconciliation = Module("reconcile", lambda client_id, run_id, period: shape("reconciliation", period=period))
        self.reports = Module("compose", lambda client_id, period: example(
            "report", client_id=client_id, report_id=f"report-{period['start'][:10]}", period=period))
        self.delivery = Delivery(self)
        self.scheduler = self.worker()
        if schedule:
            self.scheduler.configure(CLIENT, **schedule)

    def worker(self, **more):
        return Scheduler(host=self.host, store=self.store, recovery=self.recovery, reconciliation=self.reconciliation, reports=self.reports,
                         approvals=self.approvals, report_delivery=self.delivery, now=self.clock, **more)

    def tick(self, *moment, client_id=CLIENT):
        if moment:
            self.clock.time = utc(*moment)
        return self.scheduler.tick(client_id)

    @property
    def body(self):
        return self.scheduler.schedule(CLIENT)["body"]

    def due(self, job):
        return self.body["jobs"][job]["next_due_at"]

    def events(self, event_type):
        return [event for event in self.store.events(CLIENT, RUN) if event["event_type"] == event_type]

    def decide(self, status="approved"):
        """The owner answers whatever is asked and still open."""
        for entry in self.body["awaiting_yes"]:
            self.approvals.owner_decides(CLIENT, entry["approval_id"], status)

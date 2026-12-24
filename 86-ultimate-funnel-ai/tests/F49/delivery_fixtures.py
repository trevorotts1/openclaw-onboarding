"""Shared fixtures for the F49 tests: a scripted email channel and a small report delivery world."""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.stand_ins import Clock, OpenClawHostStandIn, StoreStandIn  # noqa: E402
from ufa.reports.delivery.report_delivery import ReportDelivery  # noqa: E402

CLIENT, OTHER, WORKSPACE, LOCATION, RUN = "client-a", "client-b", "workspace-a", "location-a", "run-a"
DEFAULT = object()


class FakeChannel:
    """A stand-in email channel: scripted answers in order, no network. Every call is recorded."""

    name = "fake-email"

    def __init__(self, *send_answers, status_answers=None, available=True):
        self.available = available
        self.send_answers = list(send_answers)
        self.status_answers = list(status_answers or [])
        self.sent, self.asked = [], []

    def send(self, request):
        self.sent.append(dict(request))
        if self.send_answers:
            answer = self.send_answers.pop(0)
        else:
            answer = {"status": "sent", "message_id": f"message-{len(self.sent)}"}
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, str):
            answer = {"status": answer, "message_id": None}
        return dict(answer)

    def status(self, request_key, message_id=None):
        self.asked.append((request_key, message_id))
        if self.status_answers:
            answer = self.status_answers.pop(0)
        else:
            answer = {"status": "unknown", "message_id": None}
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, str):
            answer = {"status": answer, "message_id": None}
        return dict(answer)


class World:
    """One client's report delivery world on F01's stand-ins plus a scripted email channel.

    `channel=DEFAULT` wires a FakeChannel; `channel=None` leaves the module's email port switched off.
    """

    def __init__(self, case, *, channel=DEFAULT, approval_status="approved", expires_at="2027-01-01T00:00:00Z"):
        self.folder = tempfile.mkdtemp()
        case.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.clock = Clock()
        self.host = OpenClawHostStandIn(self.folder)
        self.store = StoreStandIn(host=self.host, now=self.clock)
        self.approvals = stand_ins.ApprovalsStandIn(now=self.clock)
        self.authority = stand_ins.AuthorityStandIn(self.approvals, store=self.store, now=self.clock)
        self.channel = FakeChannel() if channel is DEFAULT else channel
        self.module = ReportDelivery(host=self.host, store=self.store, authority=self.authority,
                                     now=self.clock, channel=self.channel)
        if approval_status:
            self.plant_approval(status=approval_status, expires_at=expires_at)

    def plant_approval(self, *, approval_id="approval-1", client_id=CLIENT, object_id="report-1",
                       action="report.send", kind="report_delivery", status="approved",
                       expires_at="2027-01-01T00:00:00Z"):
        decided = status != "pending"
        approval = records.check_shape("approval", {
            "approval_id": approval_id, "client_id": client_id, "location_id": LOCATION, "run_id": RUN,
            "request": {"kind": kind, "action": action, "object": {"kind": "report", "id": object_id},
                        "plan": "Send the weekly report to the approved recipient and channel.",
                        "audience": "The owner of the client", "amount": None, "expires_at": expires_at,
                        "undo": "Nothing was sent; do not send it."},
            "status": status,
            "decided_by": {"kind": "owner", "id": "owner-1"} if decided else None,
            "decided_at": "2026-12-22T14:00:00Z" if decided else None,
            "decided_in": "chat" if decided else None,
        })
        self.approvals.plant(approval)
        return approval

    def approve(self, recipient_ref="owner-1", *, client_id=CLIENT, channel="email",
                delivery_enabled=True, approved_by="owner-1"):
        return self.module.approve_recipient(client_id, recipient_ref, workspace_id=WORKSPACE,
                                             location_id=LOCATION, channel=channel,
                                             delivery_enabled=delivery_enabled, approved_by=approved_by)

    def report(self, report_id="report-1", *, client_id=CLIENT, run_id=RUN,
               html="<h1>Weekly report</h1>", **changes):
        kept = self.host.keep_file(client_id, run_id, f"reports/{report_id}.html", html.encode("utf-8"))
        fields = {"report_id": report_id, "client_id": client_id, "workspace_id": WORKSPACE,
                  "location_id": LOCATION, "run_ids": [run_id], "text_file": kept, "revision": 1,
                  "provider_status": "not_sent",
                  "delivery_key": changes.get("delivery_key",
                                              f"{report_id}:{changes.get('recipient_ref', 'owner-1')}")}
        fields.update(changes)
        return self.store.put("report", records.check("report", contract_tests.example("report", **fields)))

    def command(self, *, report_id="report-1", client_id=CLIENT, command_id="command-1",
                request_key="request-1", approval_refs=("approval-1",), target_id=None,
                target_kind="report"):
        built = contract_tests.command("report.send", client_id=client_id, command_id=command_id,
                                       request_key=request_key, approval_refs=list(approval_refs))
        built["target"] = {"kind": target_kind, "id": target_id or report_id}
        built["inputs"] = {"report_id": report_id}
        return built

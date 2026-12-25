"""A small test world for F53: the real approvals adapter, a fake Command Center behind the host's
child runner, and the frozen stand-ins. No network, no browser, no credential."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1]
REPOSITORY = ENGINE.parent
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from ufa.adapters.approvals import Approvals, cc_child  # noqa: E402
from ufa.core.contracts import stand_ins  # noqa: E402

BASE = "http://127.0.0.1:43117"
TOKEN = "f53-test-token"
OWNER = "owner@client.test"
TENANT = "company-a"
REQUEST_KINDS = (
    "plan_build", "paid_asset_budget", "publish", "automation_write", "design_board",
    "pin_rotation", "stub_render", "email_deploy", "qc_session",
    "traffic_routing", "paid_launch", "report_delivery", "copy",
)


def cc_time(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def parse_time(text):
    return datetime.fromisoformat(str(text).replace("Z", "+00:00"))


class FakeCommandCenter:
    """The owner-approvals inbox as the child sees it: two routes to read and one to ask.

    It follows Command Center's own rules: the agent may register and read; a decision is the
    owner's alone; the first decision stands; one request mints one approval record; a routing or
    delivery request never carries a cap."""

    def __init__(self, *, clock):
        self.clock, self.base, self.token = clock, BASE, TOKEN
        self.requests, self.launch, self.http_calls = {}, {}, []
        self.mints = 0

    # ---- the HTTP door ---------------------------------------------------------------------------------
    def request(self, method, url, headers, body, timeout):
        parts = urlsplit(url)
        parsed = json.loads(body.decode("utf-8")) if body else None
        self.http_calls.append({"method": method, "path": parts.path, "headers": dict(headers), "body": copy.deepcopy(parsed)})
        if headers.get("Authorization") != "Bearer " + self.token:
            return 401, {"error": "tenant_identity_required"}
        path = parts.path
        if method == "POST" and path == "/api/approval-requests":
            return self._register(parsed)
        if method == "GET" and path.startswith("/api/approval-requests/"):
            return self._read_request(path.rsplit("/", 1)[-1])
        if method == "GET" and path.startswith("/api/launch-approvals/"):
            return self._read_launch(path.rsplit("/", 1)[-1])
        return 404, {"error": "not_found"}

    def _register(self, b):
        if not isinstance(b, dict):
            return 400, {"error": "invalid_body"}
        kind = b.get("kind")
        if kind not in REQUEST_KINDS:
            return 400, {"error": "invalid_kind", "detail": "unknown approval kind"}
        answers = b.get("plan_answers")
        if "plan_answers" in b and not (
                kind == "plan_build" and isinstance(answers, dict) and set(answers) == {"publish", "reentry"}
                and answers["publish"] == "DRAFT" and answers["reentry"] in ("ONCE", "ALLOW-MULTIPLE")):
            return 400, {"error": "invalid_plan_answers"}
        for key in ("location_id", "action", "object_key", "plan_sha256", "title", "summary"):
            if not isinstance(b.get(key), str) or not b[key].strip():
                return 400, {"error": f"invalid_{key}"}
        if len(b["plan_sha256"]) != 64 or any(c not in "0123456789abcdef" for c in b["plan_sha256"]):
            return 400, {"error": "invalid_plan_sha256"}
        if kind != "paid_asset_budget":
            if "cap_minor" in b or "currency" in b:
                return 400, {"error": "cap_not_allowed", "detail": "cap_minor and currency belong to paid_asset_budget only"}
            cap, currency = None, None
        else:
            cap, currency = b.get("cap_minor"), b.get("currency")
            if not isinstance(cap, int) or isinstance(cap, bool) or cap <= 0:
                return 400, {"error": "invalid_cap_minor"}
            if not isinstance(currency, str) or len(currency) != 3 or not currency.isupper():
                return 400, {"error": "invalid_currency"}
        now = self.clock()
        if "expires_at" in b:
            try:
                expires = parse_time(b["expires_at"])
            except (TypeError, ValueError):
                return 400, {"error": "invalid_expires_at"}
            if expires <= now or expires > now + timedelta(days=30):
                return 400, {"error": "invalid_expires_at"}
        else:
            expires = now + timedelta(days=7)
        for row in self.requests.values():
            if (row["kind"], row["location_id"], row["action"], row["object_key"], row["plan_sha256"],
                    row["cap_minor"], row["currency"]) != (kind, b["location_id"], b["action"], b["object_key"],
                                                           b["plan_sha256"], cap, currency):
                continue
            if row["status"] in ("pending", "approved") and parse_time(row["expires_at"]) > now:
                return 200, {**self._view_request(row), "replayed": True}
        request_id = str(uuid.uuid4())
        row = {
            "request_id": request_id, "kind": kind, "location_id": b["location_id"], "action": b["action"],
            "object_key": b["object_key"], "plan_sha256": b["plan_sha256"], "cap_minor": cap, "currency": currency,
            "title": b["title"], "summary": b["summary"], "preview": b.get("preview") or {},
            "requested_by": b.get("requested_by") or "agent", "status": "pending",
            "expires_at": cc_time(expires), "created_at": cc_time(now), "decided_at": None, "decided_by": None,
            "decision_note": None, "approval_id": None, "path": f"/approvals/{request_id}",
        }
        if "plan_answers" in b:
            row["plan_answers"] = copy.deepcopy(answers)
        self.requests[request_id] = row
        return 201, self._view_request(row)

    def _view_request(self, row):
        out = copy.deepcopy(row)
        out.update(path=f"/approvals/{row['request_id']}", short_code=row["request_id"][:6],
                   approve_by=["command_center", "telegram", "chat_app"])
        if out["status"] == "pending" and parse_time(row["expires_at"]) <= self.clock():
            out["status"] = "expired"
        return out

    def _read_request(self, request_id):
        row = self.requests.get(request_id)
        if row is None:
            return 404, {"error": "request_not_found"}
        return 200, self._view_request(row)

    def _read_launch(self, approval_id):
        row = self.launch.get(approval_id)
        if row is None:
            return 404, {"error": "approval_not_found"}
        out = copy.deepcopy(row)
        out["active"] = not out["revoked"] and parse_time(out["expires_at"]) > self.clock()
        return 200, out

    # ---- the owner's decision (outside the engine) ---------------------------------------------------------
    def owner_decides(self, request_id, *, via="page", approver=OWNER, note="", source_suffix=None):
        row = self.requests[request_id]
        now = self.clock()
        if row["status"] == "approved":
            return 200, {**self._view_request(row), "replayed": True}
        if row["status"] != "pending":
            return 409, {"error": "request_not_pending", "detail": row["status"]}
        if parse_time(row["expires_at"]) <= now:
            return 409, {"error": "request_expired"}
        source = (f"approval-request:{request_id}" if via == "page"
                  else f"approval-request:{request_id}:chat:telegram:5550100:9001")
        if source_suffix:
            source += source_suffix
        decided_at = cc_time(now)
        row.update(status="approved", approval_id=str(uuid.uuid4()), decided_at=decided_at, decided_by=approver,
                   decision_note=note or None)
        launch_id = row["approval_id"]
        self.mints += 1
        scope = (["publish:DRAFT", f"reentry:{row['plan_answers']['reentry']}"]
                 if row["kind"] == "plan_build" and row.get("plan_answers")
                 else json.dumps({"location_id": row["location_id"], "action": row["action"], "object_key": row["object_key"]}))
        self.launch[launch_id] = {
            "approval_id": launch_id, "tenant_id": TENANT, "client_identity_ref": approver,
            "kind": row["kind"], "location_id": row["location_id"],
            "action": row["action"], "object_key": row["object_key"], "plan_sha256": row["plan_sha256"],
            "plan_hash": "sha256:" + row["plan_sha256"],
            "scope": scope,
            "cap_minor": row["cap_minor"], "currency": row["currency"],
            "expires_at": cc_time(now + timedelta(days=7)), "created_at": decided_at,
            "revoked": False, "approver": approver, "verification_class": "authenticated_platform_record",
            "request_id": request_id, "source_message_ref": source,
        }
        return 200, self._view_request(row)

    def owner_changes(self, request_id, *, note=""):
        row = self.requests[request_id]
        if row["status"] != "pending":
            return 409, {"error": "request_not_pending", "detail": row["status"]}
        row.update(status="changes_requested", decided_at=cc_time(self.clock()), decided_by=OWNER,
                   decision_note=note or None)
        return 200, self._view_request(row)

    def second_attempt(self, request_id, *, via="chat", decision="approve"):
        """The same request answered again from another place; the first decision stands."""
        row = self.requests[request_id]
        if row["status"] == "approved":
            if decision == "approve":
                return 200, {**self._view_request(row), "replayed": True}
            return 409, {"error": "request_not_pending", "detail": row["status"]}
        if decision != "approve":
            return self.owner_changes(request_id)
        return self.owner_decides(request_id, via=via)

    # ---- planted faults and changes ----------------------------------------------------------------------------
    def revoke(self, approval_id):
        self.launch[approval_id]["revoked"] = True

    def supersede(self, request_id):
        self.requests[request_id]["status"] = "superseded"

    def set_request_status(self, request_id, status):
        self.requests[request_id]["status"] = status

    def expire_request(self, request_id):
        self.requests[request_id]["expires_at"] = cc_time(self.clock() - timedelta(hours=1))

    def expire_launch(self, approval_id):
        self.launch[approval_id]["expires_at"] = cc_time(self.clock() - timedelta(minutes=5))

    def drop_launch(self, approval_id):
        self.launch.pop(approval_id, None)

    def corrupt_launch(self, approval_id, **changes):
        self.launch[approval_id].update(changes)


class World:
    """The real adapter on a stand-in host whose child talks to the fake Command Center."""

    def __init__(self, *, world="works", now=None, stage_reporter=None, settings=None):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)
        self.world = world
        self.now = now or stand_ins.Clock()
        self.cc = FakeCommandCenter(clock=self.now)
        host_settings = {"MISSION_CONTROL_URL": BASE, "MC_API_TOKEN": TOKEN}
        if settings is not None:
            host_settings = dict(settings)
        self.host = stand_ins.OpenClawHostStandIn(self.folder, settings=host_settings, child=self._child)
        self.store = stand_ins.StoreStandIn(host=self.host, now=self.now, stage_reporter=stage_reporter)
        self.adapter = Approvals(self.host, self.store, now=self.now)

    def _child(self, argv, environment, folder, input_text, timeout_seconds):
        if self.world == "no_answer":
            return {"exit_code": -1, "output": "", "error_output": "", "timed_out": True}
        if self.world == "refuses":
            return {"exit_code": 0, "output": json.dumps({"state": "refused", "http": 400, "reason": "planted refusal"}),
                    "error_output": "", "timed_out": False}
        answer = cc_child.execute(input_text, environ=environment, request=self.cc.request)
        return {"exit_code": 0, "output": json.dumps(answer), "error_output": "", "timed_out": False}

    def close(self):
        self._tmp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close_cleanup(self):
        self.close()

    # ---- what the tests ask ----------------------------------------------------------------------------------
    def asked(self):
        """The last request the fake Command Center was asked to register."""
        posts = [call for call in self.cc.http_calls if call["method"] == "POST"]
        return posts[-1] if posts else None

    def gate_record(self, client_id, run_id, approval_id):
        gate = self.adapter.copy_for_publish_gate(client_id, run_id, approval_id, ["page-1"])
        folder = Path(gate["store_folder"])
        raw = (folder / f"{gate['approval_ref']}.json").read_bytes()
        return gate, json.loads(raw.decode("utf-8"))

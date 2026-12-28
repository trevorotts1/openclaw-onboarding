"""Expose one live, fenced Command Center decision to the unmodified Skill 44 reader."""
from __future__ import annotations

from contextlib import contextmanager
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import re
import secrets
import threading
import time

from .journal import InstallationBlocked, digest


def decision(plan, intent, approval_id=None):
    from connection import post
    hint = ""
    try:
        result = post("workflow-approval", {
            "runId": plan["runId"], "fence": plan["fence"],
            "intent": json.dumps(intent, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
        }, signed=True, timeout=6)
        if result.get("status") == "pending" and approval_id is None:
            return None
        row = result["approval"]
        source = intent.get("revisionOf")
        action = "workflow-update" if source else "workflow-create"
        target = source["workflowId"] if source else plan["name"]
        if (result.get("status") == "approved" and row["active"] is True and row["revoked"] is False
                and row["kind"] == "automation_write" and row["action"] == action
                and row["object_key"] == target and row["location_id"] == plan["locationId"]
                and row["tenant_id"] == os.environ["AD_TO_TEXT_TENANT_ID"]
                and row["plan_sha256"] == digest(intent)
                and re.fullmatch(r"[a-zA-Z0-9_-]{8,128}", row["approval_id"])
                and (approval_id is None or row["approval_id"] == approval_id)):
            return row
    except Exception as error:
        # A 409 with these words: the run's saved request is for a different draft, so no later yes can match it.
        # Command Center's other 409s (ended session, changed plan) are not that.
        try:
            stale = (error.code == 409 and json.loads(error.read(4096))["error"]
                     == "Review this workflow in Command Center before installing it.")
        except Exception:
            stale = False
        if stale:
            hint = (". If Skill 87 was updated after this run asked for approval, Retry and approving again "
                    "will not clear it: press Edit campaign, submit again, then approve")
    raise InstallationBlocked("Check the owner's current draft approval in Command Center" + hint)


def draft_packet(location, intent):
    name = intent["draft"]["name"]
    expected = digest(intent)
    scope = {"location_id": location, "action": "workflow-create", "object_key": name}
    return {"schema": "ats.skill44.operator.v1", "enabled": False, "intent": intent,
            "approval": {"kind": "automation_write", "plan_hash": "sha256:" + expected,
                         "scope": json.dumps(scope, separators=(",", ":"))},
            "operatorSettings": {"CAF_WRITE_ACTION": "workflow-create", "CAF_OBJECT_KEY": name,
                                 "CAF_PLAN_SHA256": expected, "CAF_DRAFT_ONLY": "true"}}


def draft_settings(plan, packet):
    """Check the frozen create packet and export only the four approved settings."""
    from .plan import identity
    intent = packet.get("intent") if isinstance(packet, dict) else None
    draft = intent.get("draft") if isinstance(intent, dict) else None
    if (not isinstance(draft, dict) or not draft.get("name") or draft["name"] != plan.get("name")
            or not plan.get("locationId") or packet.get("enabled") is not False
            or packet != draft_packet(plan["locationId"], intent)
            or digest(intent.get("scope")) != digest(identity(plan))):
        raise InstallationBlocked("Skill 44 draft-only settings or approval scope differ")
    return packet["operatorSettings"].copy()


def request_draft(plan, packet):
    if ("MC_API_TOKEN" in os.environ or os.environ.get("CAF_ALLOWED_LOCATION_IDS") != plan["locationId"]
            or os.environ.get("CAF_DRY_RUN", "").lower() not in ("", "0", "false")):
        raise InstallationBlocked("Use the isolated worker with this location's existing write grant")
    # Never hold the shared Skill 44 lock while waiting for an owner. The worker
    # renews the lease independently. A later Retry reopens the same request.
    deadline = time.monotonic() + 90
    while True:
        row = decision(plan, packet["intent"])
        if row:
            return row["approval_id"]
        if time.monotonic() >= deadline:
            raise InstallationBlocked("Review the workflow draft in Command Center Approvals and retry")
        time.sleep(5)


@contextmanager
def live_reader(plan, packet, approval_id):
    """Short-lived loopback GET bridge. No master token, cached approvals or writes."""
    approved_settings = draft_settings(plan, packet)
    token = secrets.token_hex(32)
    target = "/api/launch-approvals/" + approval_id

    class Reader(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(3)
            super().setup()

        def log_message(self, *args):
            pass

        def do_GET(self):
            if (self.path != target or self.headers.get_all("Authorization") is None
                    or len(self.headers.get_all("Authorization")) != 1
                    or not hmac.compare_digest(self.headers["Authorization"].encode(), ("Bearer " + token).encode())
                    or "Origin" in self.headers or "Cookie" in self.headers):
                self.send_error(403)
                return
            try:
                payload = json.dumps(decision(plan, packet["intent"], approval_id)).encode()
            except Exception:
                self.send_error(403)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

    if "MC_API_TOKEN" in os.environ or threading.current_thread() is not threading.main_thread():
        raise InstallationBlocked("Skill 44 requires an isolated foreground installer")
    with HTTPServer(("127.0.0.1", 0), Reader) as server:
        server.handle_error = lambda *_: None
        worker = threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True)
        # This is a one-record bearer to the loopback reader only. Command
        # Center never sends a master credential or grants access to its API.
        settings = {**approved_settings, "CAF_APPROVAL_ID": approval_id,
                    "MISSION_CONTROL_URL": "http://127.0.0.1:" + str(server.server_port),
                    "MC_API_TOKEN": token, "no_proxy": "127.0.0.1"}
        old = {k: os.environ.get(k) for k in settings}
        worker.start()
        try:
            os.environ.update(settings)
            yield
        finally:
            for key, value in old.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            server.shutdown()
            worker.join()

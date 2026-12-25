#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fake_command_center.py - a loopback Command Center stand-in for TESTS (stdlib only).

It serves approval rows in the shape the real Command Center GET returns
(GET /api/launch-approvals/<id>, the wire shape approval_record.normalize_record maps), on 127.0.0.1,
so the REAL shared verifier (shared-utils/signature_launch_contract/approval_record.py,
verify(..., test_only=False)) runs end to end, including its refusals. Nothing in the product reads
this module: it adds no bypass flag and no environment override to any tool. A tool is pointed at it
the way it is pointed at the real service, with MISSION_CONTROL_URL, MC_API_TOKEN and COMPANY_SLUG.

    with FakeCommandCenter() as cc:
        approval_id = cc.mint("stub_render", plan_hash_hex)
        subprocess.run([...], env={**os.environ, **cc.env()})

A row is what the owner's yes to a request leaves behind (Command Center src/lib/approval-requests.ts
decideApprovalRequest, chat-approvals.ts, and the read view in launch-approvals.ts gateFields): `scope` is JSON
TEXT naming account, action and object, `plan_hash` starts with sha256:, `tenant_id` is Command Center's own id
(not COMPANY_SLUG), and the read view repeats the three fields beside it. The two PLAN MODE answers of a
`plan_build` request come back as a list scope, unless the agent only relayed the yes.
"""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Optional

TENANT = "fixture-tenant"
ACCOUNT = "fixtureAccount01"  # the box's own Convert and Flow account
OWNER = "fixture-owner"


class FakeCommandCenter:
    def __init__(self) -> None:
        self.rows: Dict[str, dict] = {}
        self.requests: List[str] = []
        self.answer: Optional[bytes] = None  # served instead of any row: a reply nobody can read
        self._server: Optional[ThreadingHTTPServer] = None

    def start(self) -> "FakeCommandCenter":
        rows, requests, fake = self.rows, self.requests, self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 (http.server API)
                approval_id = self.path.rsplit("/", 1)[-1]
                requests.append(approval_id)
                row = rows.get(approval_id)
                if row and row["tenant_id"] != TENANT and not row.get("_served_anyway"):
                    row = None  # another company's id reads as not found
                body = fake.answer or json.dumps(row or {"error": "approval_not_found"}).encode()
                self.send_response(200 if row or fake.answer else 404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):  # silence the test output
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, args=(0.02,), daemon=True).start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def __enter__(self) -> "FakeCommandCenter":
        return self.start()

    def __exit__(self, *exc) -> bool:
        self.stop()
        return False

    def env(self) -> Dict[str, str]:
        """What a box has on record: how to reach this service, the company it serves, its own account."""
        return {"MISSION_CONTROL_URL": f"http://127.0.0.1:{self._server.server_port}",
                "MC_API_TOKEN": "fixture-token", "COMPANY_SLUG": "fixture-company",
                "MC_TENANT_REGISTRY_JSON": json.dumps({"cc.example.test": {"tenantId": TENANT, "kind": "self"}}),
                "GHL_LOCATION_ID": ACCOUNT}

    def mint(self, kind: str, plan_hash: str, *, location: str = ACCOUNT, action: str = "fixture_action",
             object_key: str = "fixture-object", via: str = "page", answers: Optional[dict] = None,
             cap_minor: Optional[int] = None, currency: Optional[str] = None,
             revoked: bool = False, expires_in: int = 3600, tenant: str = TENANT) -> str:
        """The owner said yes. via: "page" (or a button), "chat" (read back by Command Center), "relayed"."""
        approval_id, request_id = str(uuid.uuid4()), str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        asked = {"location_id": location, "action": action, "object_key": object_key}
        stored = dict(asked)
        ref = "approval-request:" + request_id
        if via != "page":
            stored.update(verification_class="recorded_consent_not_cryptographically_sealed" if via == "relayed"
                          else "authenticated_platform_record", verbatim_text="yes, looks good",
                          received_at=now.isoformat())
            ref += ":chat:telegram:100:7"
        scope = json.dumps(stored, separators=(",", ":"))
        self.rows[approval_id] = {
            "approval_id": approval_id, "tenant_id": tenant, "client_identity_ref": OWNER,
            "kind": kind, "plan_hash": "sha256:" + plan_hash, "scope": scope,
            "cap_minor": cap_minor, "currency": currency, "revoked": revoked,
            "expires_at": (now + timedelta(seconds=expires_in)).isoformat(),
            "source_message_ref": ref, "created_at": now.isoformat(), **asked, "plan_sha256": plan_hash,
            "approver": OWNER, "verification_class": "authenticated_platform_record", "request_id": request_id}
        if answers and kind == "plan_build" and via != "relayed":
            self.rows[approval_id]["scope"] = ["publish:" + answers["publish"], "reentry:" + answers["reentry"]]
        return approval_id

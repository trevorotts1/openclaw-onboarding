"""A small test world for F25: an in-memory store, stand-in host, planted Skill 6 and approvals."""
from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

from ufa.core.contracts import contract_tests, records, stand_ins
from ufa.adapters.skill06 import Skill06, blocks
from ufa.adapters.skill06.guards import seo_payload

from _fake_skill6 import FakeSkill6

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1]
REPOSITORY = ENGINE.parent
SKILL6_FOLDER = REPOSITORY / "06-ghl-install-pages"
SEO = {"title": "Evening class", "description": "Outline your book in one evening.",
       "keywords": ["evening class", "solo owners", "outline your book"], "author": "Example Company",
       "canonical": "https://www.example.com/solo"}
PROBES = {"api_capabilities": {}, "recorded_profiles": [],
          "lanes": {"playwright": {"available": True}, "openclaw_extension": {"available": False},
                    "agent_browser": {"available": False}, "computer_use": {"available": False}}}


class World:
    def __init__(self, *, world="works", skills_folder=None, skill71=None, probes=PROBES):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)
        self.now = stand_ins.Clock()
        self.fake = FakeSkill6(world=world)
        self.host = stand_ins.OpenClawHostStandIn(self.folder, child=self.fake.child,
                                                  skills={6: str(skills_folder or SKILL6_FOLDER)})
        self.store = stand_ins.StoreStandIn(host=self.host, now=self.now)
        self.approvals = stand_ins.ApprovalsStandIn(now=self.now)
        self.authority = stand_ins.AuthorityStandIn(self.approvals, store=self.store, now=self.now)
        self.skill71 = skill71 if skill71 is not None else stand_ins.ModuleStandIn("skill71", now=self.now)
        self.module = Skill06(self.host, self.store, self.approvals, self.authority, self.skill71,
                              probes=probes, now=self.now)
        self.store.put("binding", contract_tests.example("binding"))
        self.store.put("campaign", contract_tests.example("campaign"))
        self.host.keep_file("client-a", "run-a", "image-map-upload/image-map.json", b'{"images": []}\n')

    def close(self):
        self._tmp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---- records ----------------------------------------------------------------------------------------
    def seed_page_revision(self, code, *, page_key="solo", version="A", revision=None, design_system=2,
                           look="passed", pictures=None):
        record_id = f"run-a:{page_key}:{version}"
        existing = self.store.get("client-a", "page_revision", record_id)
        rev = revision if revision is not None else (existing["revision"] + 1 if existing else 1)
        paste_ws = self.host.keep_file("client-a", "run-a", f"{page_key}/{version}-r{rev}-paste.html", code.encode("utf-8"))
        html_ws = self.host.keep_file("client-a", "run-a", f"{page_key}/{version}-r{rev}.html", code.encode("utf-8"))
        if isinstance(look, dict):
            look_receipt = look
        elif look == "passed":
            look_receipt = contract_tests.shape("look_receipt", file="runs/run-a/solo/look.json")
        elif look is None or look == "missing":
            look_receipt = None
        else:
            look_receipt = contract_tests.shape("look_receipt", status="failed", average=7.9,
                                                failing_lines=["line 3: spacing is cramped"], automatic_fails=[],
                                                file="runs/run-a/solo/look.json")
        body = {"page_key": page_key, "version": version, "page_kind": "opt_in", "visitor_temperature": "cold",
                "promise_id": "promise-1", "html_file": html_ws, "paste_ready_file": paste_ws,
                "pictures": pictures or [{"view": "phone", "file": f"runs/run-a/{page_key}/{version}-r{rev}-390.png"}],
                "copy_revision": rev, "creative_ids": ["creative-1"], "form_id": None, "scripts": [],
                "destination_id": "destination-1", "design_system": design_system,
                "design_record": contract_tests.shape("design_record", file="runs/run-a/solo/design-record.json"),
                "look_receipt": look_receipt, "version_b": None, "undo_point": None, "needs_look": False}
        stored = records.new("stored_record", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
                             run_id="run-a", kind="page_revision", record_id=record_id, revision=rev, body=body)
        self.store.put("page_revision", stored)
        return stored

    def seed_installed(self, code, *, page_key="solo", version="A", revision=1, page_id="page-1",
                       funnel_id="funnel-1", order_ok=True, look_passed=True, published=False, seo=None):
        plan = blocks.plan_blocks(code, page_key, 0)
        seo = seo or seo_payload(SEO, blocks.visible_text(code))
        out_blocks = []
        for b in plan["blocks"]:
            file_rel = f"skill06/blocks/{page_key}-{version}-r{revision}/{b['name']}.html"
            file_ws = self.host.keep_file("client-a", "run-a", file_rel, b["code"].encode("utf-8"))
            receipt = {"block": b["name"], "place": b["place"], "bytes": b["bytes"], "sha256": b["sha256"],
                       "marker": b["marker"]}
            receipt_ws = self.host.keep_file("client-a", "run-a",
                                             f"skill06/receipts/{page_key}-{version}-r{revision}/{b['name']}.json",
                                             (json.dumps(receipt, sort_keys=True) + "\n").encode("utf-8"))
            out_blocks.append({"name": b["name"], "place": b["place"], "bytes": b["bytes"], "sha256": b["sha256"],
                               "marker": b["marker"], "receipt": receipt_ws, "file": file_ws})
        body = {"page_key": page_key, "version": version, "page_revision": revision, "funnel_id": funnel_id,
                "funnel_name": "Evening class", "page_id": page_id,
                "preview_address": "https://www.example.com/preview/" + page_id, "blocks": out_blocks,
                "pictures": [{"view": "phone", "file": f"runs/run-a/{page_key}/live-{version}-r{revision}-390.png"},
                             {"view": "desktop", "file": f"runs/run-a/{page_key}/live-{version}-r{revision}-1440.png"}],
                "order_ok": order_ok, "look_passed": look_passed,
                "readback_evidence_dir": f"skill06/evidence/seed-{page_key}-r{revision}/readback",
                "seo": seo, "design_system": 2}
        self._put_state("skill06_current", f"run-a:{page_key}:{version}", body)
        self._put_state("skill06_install", f"run-a:{page_key}:{version}:r{revision}", body)
        if published:
            pub = {"page_key": page_key, "version": version, "revision": revision, "page_id": page_id,
                   "address": "https://www.example.com/solo", "read_back_at": "2026-12-22T14:30:00Z",
                   "published": True, "approval_id": "approval-1"}
            self._put_state("skill06_publish", f"run-a:{page_key}:{version}:r{revision}", pub)
        return body

    def _put_state(self, kind, record_id, body):
        existing = self.store.get("client-a", kind, record_id)
        revision = existing["revision"] + 1 if existing else 1
        stored = records.new("stored_record", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
                             run_id="run-a", kind=kind, record_id=record_id, revision=revision, body=body)
        self.store.put(kind, stored)
        return stored

    # ---- approvals ---------------------------------------------------------------------------------------
    def approve_publish(self, approval_id="approval-1", *, status="approved", kind="publish", action="page.publish",
                        page_key="solo", version="A", revision=1, decided_by=None, plan=None):
        base = contract_tests.shape("approval")["request"]
        request = {**base, "kind": kind, "action": action, "plan": plan or base["plan"],
                   "object": {"kind": "page", "id": f"run-a:{page_key}:{version}", "revision": revision}}
        if status == "approved":
            decided_by = decided_by or {"kind": "owner", "id": "owner-1"}
            decided_at = "2026-12-22T14:30:00Z"
        else:
            decided_by, decided_at = None, None
        approval = contract_tests.shape("approval", approval_id=approval_id, status=status, decided_by=decided_by,
                                        decided_at=decided_at, request=request)
        self.approvals.plant(approval)
        return approval

    # ---- commands ----------------------------------------------------------------------------------------
    def ask(self, action, **changes):
        base = contract_tests.command(action)
        return {**base, **changes}

    def install_ask(self, *, page_key="solo", version="A", revision=1, page_id=None, funnel_id=None,
                    funnel_name="Evening class", page_name="Solo owners", path="/solo", chooser_file=None, seo=None,
                    command_id=None, request_key=None):
        base = self.ask("page.install")
        inputs = dict(base["inputs"], page_key=page_key, version=version, revision=revision, page_id=page_id,
                      funnel_id=funnel_id, funnel_name=funnel_name, page_name=page_name, path=path,
                      chooser_file=chooser_file, seo=seo or dict(SEO))
        changes = {"inputs": inputs, "target": {"kind": "page", "id": f"run-a:{page_key}:{version}"}}
        if command_id is not None:
            changes["command_id"] = command_id
        if request_key is not None:
            changes["request_key"] = request_key
        return {**base, **changes}

    def publish_ask(self, *, page_key="solo", version="A", revision=1, page_id="page-1", approval_refs=None, **changes):
        base = contract_tests.command("page.publish", approval_refs=["approval-1"] if approval_refs is None else approval_refs)
        return {**base, "target": {"kind": "page", "id": f"run-a:{page_key}:{version}"},
                "inputs": {"page_key": page_key, "version": version, "revision": revision, "page_id": page_id}, **changes}

    def put_back_ask(self, *, page_key="solo", version="A", revision=1, page_id="page-1", **changes):
        base = self.ask("page.put_back")
        return {**base, "target": {"kind": "page", "id": f"run-a:{page_key}:{version}"},
                "inputs": {"page_key": page_key, "version": version, "revision": revision, "page_id": page_id}, **changes}

    def recipe_calls(self, operation=None):
        out = [r["args"] for r in self.fake.requests if r["op"] == "run_recipe"]
        return [a for a in out if operation is None or a["operation"] == operation]

    def readbacks(self):
        return [r["args"] for r in self.fake.requests if r["op"] == "readback"]

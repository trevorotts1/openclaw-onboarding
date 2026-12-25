"""A stand-in for Skill 6's child processes, for F25 tests only. No browser, no network, no real Skill 6 code."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path


def _ok(value):
    return {"exit_code": 0, "output": json.dumps({"ok": True, "value": value}), "error_output": "", "timed_out": False}


def _fail(message, error_type="Stop"):
    return {"exit_code": 0, "output": json.dumps({"ok": False, "error_type": error_type, "message": message}),
            "error_output": "", "timed_out": False}


class FakeSkill6:
    """Answers the adapter's child requests the way Skill 6's own entry points would."""

    def __init__(self, *, world="works", page_ids=None, funnel_ids=None):
        self.world = world
        self.requests = []
        self.uploads = []
        self.closed_pages = ()
        self.page_ids = list(page_ids or ["page-1", "page-2", "page-3", "page-4"])
        self.funnel_ids = dict(funnel_ids or {})
        self.fail_operations = {}   # operation -> (status, reason)
        self.fail_blocks = {}       # code_id -> (status, reason)
        self.readback_override = {}
        self.readback_error = None
        self.publish_gate_error = None
        self.publish_proof_run_required = False
        self.publish_returns = {"address": "https://www.example.com/solo", "read_back_at": "2026-12-22T14:30:00Z"}
        self.upload_error = None
        self.split_receipts = {
            "funnels.split_variant": {"status": "SPLIT_VARIANT_SAVED_AND_REOPENED", "control_page_id": "page-1", "variant_page_id": "page-2",
                                      "active": True, "created": True},
            "funnels.split_finish": {"status": "SPLIT_FINISHED_AND_REOPENED", "kept": "B", "kept_page_id": "page-2"},
            "funnels.split_stats": {"status": "SPLIT_STATS_READ", "numbers": [{"version": "A", "visits": 10, "sign_ups": 1},
                                                                              {"version": "B", "visits": 11, "sign_ups": 2}]}}
        self.funnel = {"domain": False, "pages": ["page-1", "page-2", "page-3", "page-4"]}  # a new funnel has no domain; None: it cannot be read
        self.page_step = {"step_id": "step-1", "page_name": "Solo owners"}
        # The shape capability_probe.run_probe() returns: raw lane names plus operationCapabilities.
        self.raw_probe = {
            "probedAt": "2026-12-22T00:00:00Z", "platform": "mac", "blockers": [], "warnings": [],
            "selectedLane": "playwright_direct",
            "lanes": {"agent_browser": {"available": False},
                      "openclaw_managed_browser": {"pluginEnabled": False, "cliWorks": False,
                                                   "playwrightAvailable": False, "extension": {"installed": False}},
                      "existing_session": {"userProfileConfigured": False},
                      "playwright_direct": {"available": True},
                      "cua": {"driverPresent": False},
                      "computer_peekaboo": {"likely": False}},
            "operationCapabilities": {"schema": "skill6-operation-capabilities/1",
                                      "transports": {"browser": {"routes": ["playwright_direct"]}}}}
        self._pages = 0

    def child(self, argv, environment, folder, input_text, timeout_seconds):
        payload = json.loads(input_text)
        self.requests.append(payload)
        if self.world == "no_answer":
            return {"exit_code": -1, "output": "", "error_output": "", "timed_out": True}
        if self.world == "refuses":
            return _fail("Skill 6 refused the planted job")
        op, args = payload["op"], payload["args"]
        try:
            if op == "probe":
                value = json.loads(json.dumps(self.raw_probe))
            elif op == "run_recipe":
                value = self._recipe(args, folder)
            elif op == "readback":
                value = self._readback(args, folder)
            elif op == "require_publish":
                if self.publish_gate_error:
                    return _fail(self.publish_gate_error)
                value = {"approved": True, "approval_ref": args["approval_ref"]}
            elif op == "publish_page":
                if self.publish_proof_run_required:
                    value = {"owner_proof_run_required": True,
                             "line": "The first live publish is an owner-gated proof run on the owner's test list; no publish operation exists in Skill 6 yet."}
                else:
                    value = dict(self.publish_returns)
            elif op == "upload_media":
                if self.upload_error:
                    return _fail(self.upload_error)
                self.uploads.append({"path": args["path"], "name": args["name"], "location_id": args["location_id"]})
                value = {"url": f"https://media.example.com/{args['name']}", "fileId": f"file-{len(self.uploads)}"}
            elif op == "page_step":
                value = dict(self.page_step)
            elif op == "funnel":
                if self.funnel is None:
                    return _fail("GET /funnels/funnel/list: HTTP 401", "FunnelsReadError")
                value = dict(self.funnel)
            elif op == "visit":
                if args["address"] in self.closed_pages:
                    return _fail("the page answered HTTP 404", "RuntimeError")
                value = {}
                for view in ("phone", "desktop"):
                    value[view] = str(Path(args["folder"]) / f"{view}.png")
                    Path(value[view]).write_bytes(f"{view} of {args['address']}".encode("utf-8"))
            elif op == "record_ids":
                value = {"path": args["run_dir"] + "/routing/id-handoff.json",
                         "objects": {"funnel": {"id": args["funnel_id"]},
                                     "pages": [{"step": args["page_name"], "page_id": args["page_id"]}]}, "missing": []}
            else:
                return _fail("unknown fake operation " + op, "ValueError")
        except Exception as exc:  # noqa: BLE001
            return _fail(str(exc), type(exc).__name__)
        return _ok(value)

    def _recipe(self, args, folder):
        operation, inputs = args["operation"], args["inputs"]
        if operation in self.fail_operations:
            status, reason = self.fail_operations[operation]
            return {"status": status, "reason": reason, "route": {"lane": "playwright"}}
        if operation == "pages.install_code" and inputs.get("code_id") in self.fail_blocks:
            status, reason = self.fail_blocks.pop(inputs["code_id"])
            return {"status": status, "reason": reason, "route": {"lane": "playwright"}}
        location_id = inputs["location_id"]
        if operation in ("funnels.create", "funnels.add_page"):
            if operation == "funnels.create":
                name = inputs["container_name"]
                funnel_id = self.funnel_ids.get(name, "funnel-1")
                page_id = self._next_page()
            else:
                name = inputs["container_name"]
                funnel_id = self.funnel_ids.get(name, "funnel-1")
                page_id = self._next_page()
            results = [
                {"id": "navigate1", "action": "navigate", "result": {"area": "Funnels"}},
                {"id": "container2", "action": "container",
                 "result": {"container_url": f"https://app.gohighlevel.com/v2/location/{location_id}/funnels-websites/funnels/{funnel_id}/steps",
                            "name": name}},
                {"id": "page3", "action": "page",
                 "result": {"editor_url": f"https://app.gohighlevel.com/v2/location/{location_id}/page-builder/{page_id}?source=funnel"}}]
            return {"status": "EDITOR_STEPS_COMPLETE", "route": {"lane": "playwright"}, "browser_used": True,
                    "result": {"status": "EDITOR_STEPS_COMPLETE", "location_id": location_id, "results": results}}
        if operation == "pages.install_code":
            file_path = Path(inputs["file"])
            if not file_path.is_absolute():
                file_path = Path(args["input_dir"]) / file_path
            digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
            match = re.search(r"/page-builder/([A-Za-z0-9_-]+)", inputs.get("start_url", ""))
            page_id = match.group(1) if match else "page-1"
            preview = f"https://www.example.com/preview/{page_id}"
            results = [
                {"id": inputs["code_id"], "action": "html",
                 "result": {"status": "RENDERED", "editor_url": inputs["start_url"], "preview_url": preview,
                            "rendered_marker": inputs["marker"], "html_sha256": digest,
                            "element_id": "el-" + inputs["code_id"], "section_id": "sec-1"}},
                {"id": "seo2", "action": "seo", "result": {"status": "SEO_RENDERED", "canonical": inputs["seo"]["canonical"]}}]
            return {"status": "EDITOR_STEPS_COMPLETE", "route": {"lane": "playwright"}, "browser_used": True,
                    "result": {"status": "EDITOR_STEPS_COMPLETE", "location_id": location_id, "results": results}}
        if operation in ("forms.create", "forms.configure", "forms.submission", "forms.settings"):
            results = [{"id": "form1", "action": "form",
                        "result": {"status": "SAVED_AND_REOPENED",
                                   "form_url": f"https://app.gohighlevel.com/v2/location/{location_id}/form-builder-v2/form123"}}]
            return {"status": "EDITOR_STEPS_COMPLETE", "route": {"lane": "playwright"}, "browser_used": True,
                    "result": {"status": "EDITOR_STEPS_COMPLETE", "location_id": location_id, "results": results}}
        if operation in ("surveys.create", "surveys.configure", "quizzes.create", "quizzes.configure"):
            kind = "survey" if operation.startswith("surveys.") else "quiz"
            results = [{"id": "assessment1", "action": "assessment",
                        "result": {"status": "ASSESSMENT_SAVE_SUBMITTED", "kind": kind,
                                   "editor_url": f"https://app.gohighlevel.com/v2/location/{location_id}/{kind}-builder-v2/assessment-1"}}]
            return {"status": "EDITOR_STEPS_COMPLETE", "route": {"lane": "playwright"}, "browser_used": True,
                    "result": {"status": "EDITOR_STEPS_COMPLETE", "location_id": location_id, "results": results}}
        if operation in self.split_receipts:  # Skill 6 leaves every split job waiting for its live proof
            kind = "native_" + operation.split(".")[1]
            results = [{"id": kind + "1", "action": kind,
                        "result": {"editor_url": inputs.get("start_url"), "independent_readback": "VERIFIED", "functional_verified": False,
                                   **self.split_receipts[operation]}}]
            return {"status": "NEEDS_VERIFICATION", "route": {"lane": "playwright"},
                    "result": {"status": "NEEDS_VERIFICATION", "location_id": location_id, "results": results, "verification_required": [kind + "1"]}}
        return {"status": "STOP_UNKNOWN_OPERATION", "route": {"lane": "STOP_UNKNOWN_OPERATION"}, "reason": "planted fake"}

    def _next_page(self):
        self._pages += 1
        return self.page_ids[min(self._pages - 1, len(self.page_ids) - 1)]

    def _readback(self, args, folder):
        run_dir = Path(args["run_dir"])
        (run_dir / "render").mkdir(parents=True, exist_ok=True)
        phone = run_dir / "render" / "live-phone.png"
        desktop = run_dir / "render" / "live-desktop.png"
        phone.write_bytes(b"\x89PNG\r\n\x1a\nphone")
        desktop.write_bytes(b"\x89PNG\r\n\x1a\ndesktop")
        markers = list(args["markers"])
        value = {"ok": True, "http": 200, "render_errors": [],
                 "positions": [50 * i for i in range(len(markers))], "missing_markers": [], "duplicate_ids": [],
                 "screenshots": {"phone": str(phone), "desktop": str(desktop)}, "dom_path": None, "png_path": None}
        value.update(self.readback_override)
        return value

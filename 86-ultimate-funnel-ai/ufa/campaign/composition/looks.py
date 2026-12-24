"""F22's Skill 71 module as the dispatcher uses it: a look that passed on a page's current revision is kept on it.

F22's `page.check` runs Skill 71's own check and look and hands the passing receipt back in its Result, and
does not write it: a revision whose page changed (the one question added to the default page, F22) stays
marked as needing the look. The composition keeps the receipt Skill 71's check gave on that revision, as the
next revision of the same page, so the page holds the passing look receipt it was checked against; and the
destination names that revision, through F21's own `destination.save`.
"""
from __future__ import annotations

import copy
import hashlib

from ufa.core.contracts import records
from ufa.releases.history.history import write_note


class Skill71WithStoredLook:
    module = "skill71"

    def __init__(self, adapter, store, routes, now):
        self.adapter, self.store, self.routes, self.now = adapter, store, routes, now

    def __getattr__(self, name):
        return getattr(self.adapter, name)

    def handle(self, command):
        result = self.adapter.handle(command)
        inputs = command.get("inputs") or {}
        details = (result or {}).get("details") or {}
        receipt = details.get("look_receipt")
        if (command.get("action") == "page.check" and result.get("state") == "done" and inputs.get("with_look") is True
                and not inputs.get("look_only") and details.get("passed") is True
                and isinstance(receipt, dict) and receipt.get("status") == "passed"):
            self._keep(command, receipt)
        return result

    def _keep(self, command, receipt):
        client_id, run_id = command["client_id"], command["run_id"]
        page_key, version, revision = (command["inputs"][name] for name in ("page_key", "version", "revision"))
        record_id, current = f"{run_id}:{page_key}:{version}", None
        current = self.store.get(client_id, "page_revision", record_id)
        if current is None or current["revision"] != revision:
            return
        body = current["body"]
        held = body.get("look_receipt") if isinstance(body.get("look_receipt"), dict) else {}
        if not body.get("needs_look") and held.get("status") == "passed":
            return  # the revision already holds a passing look receipt
        with self.store.transaction(client_id):
            kept = self.store.put("page_revision", {
                "schema_version": current["schema_version"],
                **{name: current[name] for name in ("client_id", "workspace_id", "location_id", "run_id")},
                "kind": "page_revision", "record_id": record_id, "revision": revision + 1,
                "body": {**copy.deepcopy(body), "look_receipt": receipt, "needs_look": False}})
            write_note(self.store, command, record_id, body, revision + 1, records.time_text(self.now()),
                       f"The look passed on revision {revision}")
        self._move_destination(command, page_key, version, revision, kept["revision"])

    def _move_destination(self, command, page_key, version, old, new):
        client_id, run_id = command["client_id"], command["run_id"]
        for destination in self.store.find(client_id, "destination", run_id=run_id):
            pages = copy.deepcopy(destination["pages"])
            page = next((p for p in pages if p["page_key"] == page_key), None)
            slot = page and next((v for v in page["versions"] if v["version"] == version and v["revision"] == old), None)
            if slot is None:
                continue
            slot["revision"] = new
            seed = hashlib.sha256(":".join([client_id, run_id, page_key, version, str(new)]).encode("utf-8")).hexdigest()[:24]
            saved = self.routes.handle({
                "schema_version": command["schema_version"],
                **{name: command[name] for name in ("client_id", "workspace_id", "location_id", "run_id")},
                "command_id": f"command:look-{seed}", "request_key": f"look-destination:{seed}", "source_channel": "chat",
                "principal": {"kind": "engine", "id": "ufa.composition"}, "binding_id": command["binding_id"],
                "action": "destination.save", "target": {"kind": "destination", "id": destination["destination_id"]},
                "expected_revision": destination["revision"], "approval_refs": [],
                "inputs": {"destination_id": destination["destination_id"], "promise_id": destination["promise_id"],
                           "target": copy.deepcopy(destination["target"]), "approved_tags": list(destination["approved_tags"]),
                           "default_page_key": destination["default_page_key"],
                           "default_approval_id": destination["approved_default"]["approval_id"], "pages": pages}})
            if saved.get("state") == "done":
                return

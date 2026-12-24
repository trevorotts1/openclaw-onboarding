"""One door for ads: F16 drafts and launches, and a Google Search ad passes F18's checks on the way.

F16 keeps a `plai_draft` record of every draft it saves and launches only from that record, once. So a
Search draft is saved by F16 too: F18 checks the campaign plan and sends it through the same PLAi
connection, and F16 reopens it, compares it and keeps the record. A Search launch is checked by F18
first (`ready_for_launch`) and the very same command then goes to F16, the only one that sends it.
"""
from __future__ import annotations

from types import SimpleNamespace

from ufa.adapters.plai.draft import Plai
from ufa.adapters.plai.search import GOOGLE_PLACE, build_campaign, route_request
from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NotAvailable, Refusal

PLAN_KIND = "search_plan"


class _SearchConnection:
    """F16's PLAi connection for one Search draft. What F16 saves goes through F18, with the plan beside it."""

    def __init__(self, connection, plan, binding, access_report, now):
        self._connection, self._plan, self._binding, self._report, self._now = connection, plan, binding, access_report, now

    def __getattr__(self, name):
        return getattr(self._connection, name)

    def __dir__(self):  # F16 looks through a connection's names for a direct Meta address
        return dir(self._connection)

    def save_draft(self, fields):
        both = SimpleNamespace(proven_for=self._connection.proven_for,
                               save_draft=lambda request: self._connection.save_draft({**request, **fields}))
        sent = route_request("ads.draft", self._plan, binding=self._binding, access_report=self._report, transport=both, now=self._now)
        if sent["state"] == "done":
            return sent["provider_result"]
        if sent["state"] == "unknown":
            raise TimeoutError
        raise Refusal("; ".join(sent["reasons"]))


class AdsDoor:
    """The `plai` module as the dispatcher sees it."""

    module = "plai"

    def __init__(self, *, access, authority, store, routes, now, mcp=None, browser=None, **given):
        self.access, self.authority, self.store, self.routes, self.now = access, authority, store, routes, now
        self.connections = {"mcp": mcp, "browser": browser}
        self._plai = lambda **connections: Plai(access=access, authority=authority, store=store, routes=routes, now=now, **given, **connections)
        self.plai = self._plai(**self.connections)

    # ---- the campaign plan of a Search ad ------------------------------------------------------------------
    def plan_search(self, client_id, run_id, ad_set_id, spec):
        """Build and keep F18's checked plan for one ad set. The pages and links are the campaign's own (F21)."""
        destinations = self.store.find(client_id, "destination", run_id=run_id)
        if len(destinations) != 1:
            raise Refusal(f"this campaign has {len(destinations)} destinations; a Search ad needs the one its pages are in")
        plan = build_campaign({**spec, "destination": destinations[0], "links": self.routes.links(client_id, run_id) or []})
        known, body = self.plan_of(client_id, run_id, ad_set_id), {"ad_set_id": ad_set_id, "plan": plan}
        if known and known["body"] == body:
            return known
        return self.store.put(PLAN_KIND, records.new(
            "stored_record", **{name: destinations[0][name] for name in records.SCOPE}, kind=PLAN_KIND, record_id=f"{run_id}:{ad_set_id}",
            revision=known["revision"] + 1 if known else 1, body=body))

    def plan_of(self, client_id, run_id, ad_set_id):
        return self.store.get(client_id, PLAN_KIND, f"{run_id}:{ad_set_id}")

    # ---- the three actions ----------------------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        draft = self.store.get(command["client_id"], "plai_draft", command["inputs"]["draft_ref"]) if command["action"] == "ads.launch" else None
        channel = draft["body"].get("channel") if draft else command["inputs"].get("channel")
        if channel != GOOGLE_PLACE or command["action"] == "ads.read_delivery":
            return self.plai.handle(command)  # F16 names the bound account in a delivery read for every channel
        plan = self.plan_of(command["client_id"], command["run_id"], command["target"]["id"])
        if not plan:
            return self._refused(command, "missing_prerequisite", "This Google Search ad has no campaign plan yet; nothing was done.",
                                 "Plan the Search campaign for this ad set first.")
        try:
            binding = self.access.binding(command["client_id"], command["binding_id"])
            report = self.access.report(command["client_id"], command["binding_id"])
        except NotAvailable:
            binding = report = None
        if not binding or not report:
            return self._refused(command, "missing_prerequisite", "This client's accounts are not known; nothing was done.",
                                 "Bind the client's accounts first.")
        return (self._draft if command["action"] == "ads.draft" else self._launch)(command, plan["body"]["plan"], binding, report)

    def _draft(self, command, plan, binding, report):
        connections = {name: found and _SearchConnection(found, plan, binding, report, self.now()) for name, found in self.connections.items()}
        return self._plai(**connections).handle(command)

    def _launch(self, command, plan, binding, report):
        connection = next((c for c in self.connections.values() if c is not None and c.proven_for("ads.launch") is True), None)
        checked = route_request("ads.launch", plan, binding=binding, access_report=report, transport=connection, authority=self.authority,
                                command=command, object_ref={"kind": "ad_set", "id": command["target"]["id"]}, amount=command["inputs"]["budget"],
                                now=self.now())
        if checked["state"] == "ready_for_launch":
            return self.plai.handle(command)
        return self._refused(command, checked["failure_code"], "; ".join(checked["reasons"]) + ". Nothing was launched.",
                             checked["recovery_action"] or "Put right what is named here, then ask again.")

    def _refused(self, command, code, message, recovery):
        return records.result_for(command, "refused", " ".join(message.split())[:300], records.time_text(self.now()), failure_code=code,
                                  retry="after_owner" if code == "not_authorized" else "never", recovery_action=recovery)

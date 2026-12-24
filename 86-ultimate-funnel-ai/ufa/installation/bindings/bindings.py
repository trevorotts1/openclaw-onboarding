"""The `snapshot_bindings` module: plan an install of the snapshot, carry it out on the owner's yes, retire.

    module = SnapshotBindings(host=..., store=..., authority=..., access=..., now=...)
    module.register(dispatcher)          # its three actions, by the dispatcher's own door for later features

* `snapshot.plan`: reads the location, settles what an earlier install left open, compares and stores the
  plan. It changes nothing in Convert & Flow. The plan's id is made from the work in it, so a yes for one
  plan never covers another.
* `snapshot.install`: target {"kind": "binding", "id": the plan's id}. It reads the location again and
  refuses when the work is no longer the same, keeps a record of how things were, writes down what it is
  about to make, and asks for the yes again at every write.
* `snapshot.retire`: only what this snapshot made here and nobody changed.

What a program can do is only what Skill 44's own command line can do and read back: list pipelines, tags,
fields, custom values, forms and workflows, and make a pipeline. Everything else is switched off here: it
comes back as exact steps for the owner, and the next plan finds what was loaded and binds it.
Nothing in Skill 44 deletes these things, so retiring is a step for the owner too.
"""
from __future__ import annotations

import copy
import json
from datetime import timedelta

from ufa.adapters.skill44.caf import WRITE_SETTINGS, Caf, safe_line
from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NotAuthorized, NotAvailable, Refusal
from ufa.installation import snapshot

from .compare import ACTIONS, EMPTY, REASONS, bind, compare, settle, template_assets, why_not_retire

RECORD_KIND, PLAN_KIND = "snapshot_binding", "snapshot_plan"
LEASE_SECONDS, YES_DAYS, PAGE = 1800, 7, 100
# A read is not given the machine's own location: the host blanks every value it gives, and then no answer
# could be seen to come from another location.
READ_SETTINGS = ("GOHIGHLEVEL_API_KEY",)
# class: (what `caf` is asked, the list in its answer, whether that list comes in pages)
READS = {
    "crm_pipeline": (("opportunities", "pipelines"), "pipelines", False),
    "crm_tag": (("locations", "tags"), "tags", False),
    "crm_field": (("locations", "custom-fields"), "customFields", False),
    "custom_value": (("locations", "custom-values"), "customValues", False),
    "form_template": (("forms", "list"), "forms", True),
    "workflow_skeleton": (("workflows", "list"), "workflows", False),
}
GIVEN_BY_OWNER = ("funnel_layout", "tracking_dictionary", "report_layout", "event_hook")
BY_PROGRAM = ("crm_pipeline",)

_ID = {"$ref": "common.json#/$defs/id"}
_LIST = {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["id", "name"],
                                    "properties": {"id": _ID, "name": {"$ref": "common.json#/$defs/line"}}}}
INPUTS = {
    "snapshot.plan": {"type": "object", "additionalProperties": False, "required": [], "properties": {
        "given": {"description": "The owner's full list of what no program can list, by class.", "type": "object",
                  "additionalProperties": False, "properties": {name: _LIST for name in GIVEN_BY_OWNER}}}},
    "snapshot.install": {"type": "object", "additionalProperties": False, "required": [], "properties": {}},
    "snapshot.retire": {"type": "object", "additionalProperties": False, "required": ["target_ids"], "properties": {
        "target_ids": {"type": "array", "items": _ID, "minItems": 1, "uniqueItems": True}}},
}


class _Stop(Exception):
    """The Result that ends this command here."""

    def __init__(self, result):
        super().__init__(result["message"])
        self.result = result


def _target_row(kind, raw):
    """One row of a provider's list in the comparer's words. No value a client wrote is kept, only its digest."""
    definition, stages = None, raw.get("stages")
    if kind == "crm_tag":
        definition = {}
    elif kind == "crm_pipeline" and isinstance(stages, list) and all(isinstance(s, dict) and isinstance(s.get("name"), str) for s in stages):
        definition = {"stages": [s["name"] for s in sorted(stages, key=lambda s: s.get("position") or 0)]}
    elif kind == "crm_field" and raw.get("dataType"):
        definition = {"data_type": str(raw["dataType"]).upper()}
    elif kind == "custom_value":
        definition = {"value_sha256": snapshot.digest(raw.get("value"))}
    row_id, version = raw.get("id") or raw.get("_id"), raw.get("version") or raw.get("updatedAt") or raw.get("dateUpdated")
    return {"id": row_id if _is_id(row_id) else None, "name": raw["name"].strip(), "definition": definition,
            "version": str(version) if version else None, "active": raw.get("status") == "published"}


def _is_id(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/id"}, "common.json")


class SnapshotBindings:
    module = "snapshot_bindings"

    def __init__(self, *, host, store, authority, access, now, manifest=None):
        self.host, self.store, self.authority, self.access, self.now = host, store, authority, access, now
        self.manifest = manifest  # None: the one F31 ships
        self.caf = Caf(host)

    def register(self, dispatcher):
        for action, schema in INPUTS.items():
            dispatcher.register(action, schema, self.handle)

    def mapping(self, client_id, location_id):
        """{logical id: the real id in this location}, or None when nothing was ever bound here."""
        record = self.store.get(client_id, RECORD_KIND, location_id)
        return {name: bound["target_id"] for name, bound in record["body"]["assets"].items()} if record else None

    # ---- the one door ------------------------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        action = command["action"]
        if action not in INPUTS:
            return self._refused(command, "unsupported", "This is not something this part can do.", "Ask for it in another way.")
        broken = validate.problems(command["inputs"], INPUTS[action], "actions.json", "inputs")
        if broken:
            raise records.ContractError("command", broken)
        lease = None
        try:
            self._right_place(command)
            lease = self.store.take_lease(command["client_id"], f"snapshot:{snapshot.digest(command['location_id'])[:32]}",
                                          command["command_id"], LEASE_SECONDS)
            if lease is None:
                return self._refused(command, "conflict", "Another install is at work in this location, so nothing was done.",
                                     "Ask again when it has finished.", retry="same_request")
            return {"snapshot.plan": self._plan, "snapshot.install": self._install, "snapshot.retire": self._retire}[action](command, lease)
        except _Stop as stop:
            return stop.result
        except Refusal as why:
            return self._refused(command, why.code, why, "Put right what is named here, then make a new plan.")
        finally:
            if lease:
                self.store.give_back(lease)

    # ---- answers -------------------------------------------------------------------------------------------
    def _at(self):
        return records.time_text(self.now())

    def _answer(self, command, state, message, **more):
        return records.result_for(command, state, safe_line(message), self._at(), **more)

    def _refused(self, command, code, message, recovery, **more):
        return self._answer(command, "refused", message, failure_code=code, recovery_action=safe_line(recovery), **more)

    def _failed(self, command, code, message, recovery, **more):
        return self._answer(command, "failed", message, failure_code=code, recovery_action=safe_line(recovery), **more)

    # ---- the right client, the right location, the owner's yes ----------------------------------------------
    def _right_place(self, command):
        binding = self.access.binding(command["client_id"], command["binding_id"])
        if not binding or any(binding[name] != command[name] for name in ("client_id", "workspace_id", "location_id", "binding_id")):
            raise _Stop(self._refused(command, "not_authorized", "This is not the location this client is bound to, so nothing was read or changed.",
                                      "Use the client's own bound location."))

    def _yes(self, command, object_id, **more):
        try:
            return self.authority.check(command, "automation_write", {"kind": "binding", "id": object_id})
        except NotAuthorized as why:
            raise _Stop(self._refused(command, "not_authorized", f"This needs the owner's yes for exactly this: {why}",
                                      "Ask the owner for a yes, then send the request again.", retry="after_owner", **more)) from None
        except NotAvailable as why:
            raise self._not_read(command, why) from None

    def _not_read(self, command, why):
        """The yes could not be read: that is not a missing yes, and the owner is not asked again."""
        return _Stop(self._refused(command, "unavailable", str(why), "Send the request again in a few minutes.", retry="same_request"))

    def _gate_yes(self, command, grant):
        """The yes as Skill 44's gate compares it, read again now, just before the write child starts.
        The engine keeps Command Center's request id; the gate knows only the minted one."""
        read = getattr(getattr(self.authority, "approvals", None), "read_for_write_gate", None)
        if read is None:
            raise _Stop(self._refused(command, "not_authorized",
                                      "The owner's yes cannot be read as Skill 44's gate reads it; nothing was made.",
                                      "Ask the owner for a yes, then send the request again.", retry="after_owner"))
        try:
            return read(command["client_id"], command["run_id"], grant["approval_id"])
        except NotAvailable as why:
            raise self._not_read(command, why) from None
        except Refusal as exc:
            raise _Stop(self._refused(command, "not_authorized", " ".join(str(exc).split()),
                                      "Ask the owner for a yes, then send the request again.", retry="after_owner")) from None

    def _request(self, action, object_id, plan, undo):
        return records.check_shape("approval_request", {
            "kind": "automation_write", "action": action, "object": {"kind": "binding", "id": object_id}, "plan": safe_line(plan),
            "audience": "Nobody sees it: everything arrives switched off.", "amount": None,
            "expires_at": records.time_text(self.now() + timedelta(days=YES_DAYS)), "undo": undo})

    # ---- what is in the location ---------------------------------------------------------------------------
    def _list(self, command, kind):
        """The full list of one class. An answer that is not a list is never read as an empty one."""
        args, key, paged = READS[kind]
        rows, ids = [], set()
        while True:
            pages = ["--limit", str(PAGE), "--offset", str(len(rows))] if paged else []
            outcome = self.caf.run_caf(["--location-id", command["location_id"], *args, *pages], settings=READ_SETTINGS)
            if not outcome.ok:
                raise _Stop(self._failed(command, "unavailable", f"The list '{' '.join(args)}' could not be read: {outcome.error or 'no answer came back'}",
                                         "Put right what is named here, then ask again.", retry="same_request"))
            page = outcome.data.get(key) if isinstance(outcome.data, dict) else outcome.data
            if not isinstance(page, list) or not all(isinstance(raw, dict) and isinstance(raw.get("name"), str) for raw in page):
                raise _Stop(self._failed(command, "check_failed", f"The answer to '{' '.join(args)}' was not a list that can be read.",
                                         "Read that list by hand before anything is installed."))
            if any(raw.get("locationId") not in (None, "", command["location_id"]) for raw in page):
                raise _Stop(self._refused(command, "conflict", "The list came from another location, so nothing was planned or changed.",
                                          "Set this machine's Convert & Flow access to the client's own location."))
            found = [_target_row(kind, raw) for raw in page]
            again = paged and bool(page) and all(row["id"] in ids for row in found)
            if not again:
                rows += found
                ids.update(row["id"] for row in found)
            if again or not paged or len(page) < PAGE:
                return {"complete": not again, "rows": rows}

    def _look(self, command, lease, given):
        """Read the location, settle what is open, and say where things stand."""
        inventory = {kind: {"complete": True, "rows": [{**row, "definition": None, "version": None, "active": False} for row in rows]}
                     for kind, rows in given.items()}
        for kind in READS:
            inventory[kind] = self._list(command, kind)
        record = self.store.get(command["client_id"], RECORD_KIND, command["location_id"])
        state = settle(record["body"] if record else EMPTY, inventory)
        return inventory, self._save(command, lease, record, state), state

    def _save(self, command, lease, record, state):
        """The next revision of the binding record; every earlier one stays and is the way back."""
        if state == (record["body"] if record else EMPTY):
            return record
        with self.store.transaction(command["client_id"], lease=lease):
            return self._put(command, RECORD_KIND, command["location_id"], record, state, run_id=None)

    def _put(self, command, kind, record_id, earlier, body, **more):
        scope = {**{name: command[name] for name in records.SCOPE}, **more}
        return self.store.put(kind, records.new("stored_record", **scope, kind=kind, record_id=record_id,
                                                revision=(earlier["revision"] if earlier else 0) + 1, body=copy.deepcopy(body)))

    def _keep(self, command, name, value):
        text = json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        return self.host.keep_file(command["client_id"], command["run_id"], f"installation/{name}.json", text.encode("utf-8"))

    # ---- snapshot.plan ----------------------------------------------------------------------------------------
    def _rows(self, state, inventory):
        manifest = self.manifest or snapshot.build_manifest()
        return manifest, compare(template_assets(manifest), state, inventory)

    @staticmethod
    def _plan_id(command, rows):
        """Named after the work alone: the same work has one id, and any other work has another."""
        work = [row for row in rows if row["action"] in ("create", "reuse")]
        return "snapshot-plan:" + snapshot.digest([[command[name] for name in records.SCOPE], work])[:32]

    def _plan(self, command, lease):
        if command["target"] != {"kind": "binding", "id": command["binding_id"]}:
            return self._refused(command, "invalid_input", "A plan is made for the client's own binding.", "Name the binding as the target.")
        given = command["inputs"].get("given", {})
        inventory, record, state = self._look(command, lease, given)
        manifest, rows = self._rows(state, inventory)
        plan_id = self._plan_id(command, rows)
        counts = {action: sum(row["action"] == action for row in rows) for action in ACTIONS}
        said = f"{counts['create']} to create, {counts['reuse']} to reuse, {counts['skip']} already in order, {counts['conflict']} left alone for you to look at"
        earlier = self.store.get(command["client_id"], PLAN_KIND, plan_id)
        request = earlier["body"]["approval_request"] if earlier else None
        if not request or request["expires_at"] <= self._at():
            request = self._request("snapshot.install", plan_id, f"Install {manifest['snapshot']}: {said}.",
                                    "What this makes can be retired; everything that was here before stays as it is.")
        body = {"plan_id": plan_id, "snapshot": manifest["snapshot"], "template_sha256": snapshot.digest(manifest), "counts": counts,
                "rows": rows, "given": given, "approval_request": request}
        if not earlier or earlier["body"] != body:
            self._put(command, PLAN_KIND, plan_id, earlier, body)
        kept = self._keep(command, plan_id.split(":")[1], body)
        work = counts["create"] + counts["reuse"]
        message = f"The plan is ready: {said}." if work else f"There is nothing to install: {said}."
        if state["switched_on"]:
            message = f"{len(state['switched_on'])} arrived switched on: switch them off first. {message}"
        return self._answer(command, "done", message, evidence=kept, object_refs=[{"kind": "binding", "id": plan_id}], details={
            "plan_id": plan_id, "plan_file": kept, "counts": counts, "approval_request": request if work else None,
            "conflicts": [{**{name: row[name] for name in ("logical_id", "name", "reason", "target_id")}, "line": REASONS[row["reason"]]}
                          for row in rows if row["action"] == "conflict"],
            "switched_on": state["switched_on"], "still_open": sorted(state["pending"]), "binding_revision": record["revision"] if record else 0})

    # ---- snapshot.install ---------------------------------------------------------------------------------------
    def _install(self, command, lease):
        plan_id, client_id = command["target"]["id"], command["client_id"]
        plan = self.store.get(client_id, PLAN_KIND, plan_id)
        if command["target"]["kind"] != "binding" or not plan or any(plan[name] != command[name] for name in records.SCOPE):
            return self._refused(command, "missing_prerequisite", "There is no such plan for this location and campaign.", "Make a plan first.")
        self._yes(command, plan_id)
        inventory, record, state = self._look(command, lease, plan["body"]["given"])
        manifest, rows = self._rows(state, inventory)
        if self._plan_id(command, rows) != plan_id:
            return self._refused(command, "stale_revision", "What is in the location has changed since this plan was made, so nothing was changed.",
                                 "Make a new plan and ask for a yes for that one.", retry="after_fresh_diff")
        if not plan["body"]["counts"]["create"] + plan["body"]["counts"]["reuse"]:
            return self._answer(command, "done", "There is nothing to install.", details={"plan_id": plan_id, "made": [], "by_hand": []})
        before = self._keep(command, f"{plan_id.split(':')[1]}-before", {"binding": record, "inventory": inventory})
        state["rollback"] = {"revision": record["revision"] if record else None, "before_file": before}
        creates = [row for row in rows if row["action"] == "create"]
        for row in rows:
            asked = {**{name: row.get(name) for name in ("class", "name", "definition", "sha256")}, "plan_id": plan_id}
            if row["action"] == "reuse":
                there = next(r for r in inventory[row["class"]]["rows"] if r["id"] == row["target_id"])
                bind(state, row["logical_id"], asked, there, owned=False)
            elif row["action"] == "create":
                state["pending"][row["logical_id"]] = {**asked, "by_program": row["class"] in BY_PROGRAM}
        record = self._save(command, lease, record, state)
        made = []
        for row in creates:
            if row["class"] in BY_PROGRAM:
                record, state = self._make(command, lease, plan["body"]["approval_request"], record, state, row)
                made.append(row["logical_id"])
        by_hand = self._steps(manifest, [row for row in creates if row["class"] not in BY_PROGRAM])
        details = {"plan_id": plan_id, "bound": {name: bound["target_id"] for name, bound in state["assets"].items()}, "made": made,
                   "by_hand": by_hand, "still_open": sorted(state["pending"]), "before_file": before,
                   "binding_revision": record["revision"] if record else 0}
        reused = plan["body"]["counts"]["reuse"]
        message = f"{len(made)} made and {reused} reused."
        if by_hand:
            message += f" {len(state['pending'])} more are for you to load by hand; then ask for a new plan and I will find and bind them."
        return self._answer(command, "waiting_on_owner" if by_hand else "done", message, details=details, evidence=before,
                            object_refs=[{"kind": "binding", "id": plan_id}])

    def _make(self, command, lease, request, record, state, row):
        """One write by program: written down first (it is pending already), then made, then bound."""
        grant = self._yes(command, command["target"]["id"])  # asked again as it acts
        gate_yes = self._gate_yes(command, grant)  # read again, just before the write starts
        name, logical_id = row["name"], row["logical_id"]
        stages = [part for stage in row["definition"]["stages"] for part in ("--stage", stage)]
        outcome = self.caf.run_caf(
            ["--location-id", command["location_id"], "pipelines", "create", "--name", name, *stages], settings=WRITE_SETTINGS,
            environment={"CAF_APPROVAL_ID": gate_yes["approval_id"], "CAF_WRITE_ACTION": gate_yes["action"], "CAF_DRAFT_ONLY": "true",
                         "CAF_OBJECT_KEY": gate_yes["object_key"], "CAF_PLAN_SHA256": gate_yes["plan_sha256"]})
        state, looked = copy.deepcopy(state), True
        answer = outcome.data if outcome.ok and isinstance(outcome.data, dict) else {}
        if _is_id(answer.get("id")) and answer.get("verified") is True:
            bind(state, logical_id, state["pending"][logical_id],
                 {"id": answer["id"], "name": name, "definition": row["definition"], "version": None}, owned=True)
        else:  # it may be there all the same: look, and never send it twice
            try:
                state = settle(state, {row["class"]: {**self._list(command, row["class"]), "complete": False}})
            except _Stop:
                looked = False
        if logical_id in state["pending"]:
            again = "Ask for a new plan: it looks at what is there before anything is made again."
            if not outcome.unavailable and (outcome.ok or outcome.timed_out or outcome.exit_code == 3 or not looked):
                raise _Stop(self._answer(command, "unknown", f"{name} was sent and it is not known whether it was made.", recovery_action=again))
            raise _Stop(self._failed(command, "unavailable" if outcome.unavailable else "provider_refused", f"{name} was not made: {outcome.error}", again,
                                     retry="after_reconcile"))
        try:
            return self._save(command, lease, record, state), state
        except Refusal:
            raise _Stop(self._answer(command, "unknown", f"{name} is there, but that could not be written down.",
                                     recovery_action="Ask for a new plan: it finds what was made and binds it.")) from None

    @staticmethod
    def _steps(manifest, rows):
        """The owner's steps for what no program here can do."""
        steps = [] if manifest["capture"]["captured"] or not rows else [manifest["capture"]["next_step"]]
        for row in rows:
            steps.append(f"The tag {row['name']} comes into being on first use: add it to one test contact in this location." if row["class"] == "crm_tag" else
                         f"Load {row['name']} ({row['class'].replace('_', ' ')}) into this location once, under exactly that name, and leave it switched off.")
        return [safe_line(step) for step in steps]

    # ---- snapshot.retire -----------------------------------------------------------------------------------------
    def _retire(self, command, lease):
        if command["target"] != {"kind": "binding", "id": command["binding_id"]}:
            return self._refused(command, "invalid_input", "Retiring is asked for on the client's own binding.", "Name the binding as the target.")
        inventory, record, state = self._look(command, lease, {})
        gone = {entry["target_id"] for entry in state["retired"]}
        wanted = sorted(set(command["inputs"]["target_ids"]) - gone)
        if not wanted:
            return self._answer(command, "done", "These are retired already.", details={"retired": sorted(command["inputs"]["target_ids"]), "by_hand": []})
        not_allowed = {target_id: why for target_id in wanted for why in [why_not_retire(state, target_id, inventory)] if why}
        if not_allowed:
            return self._refused(command, "conflict", "Nothing was retired: " + "; ".join(f"{target_id}: {why}" for target_id, why in not_allowed.items()),
                                 "Only what this snapshot made here, and nobody changed, can be retired.", details={"not_allowed": not_allowed})
        retire_id = "snapshot-retire:" + snapshot.digest([[command[name] for name in records.SCOPE], wanted])[:32]
        self._yes(command, retire_id, details={"approval_request": self._request(
            "snapshot.retire", retire_id, f"Retire {len(wanted)} that this snapshot made: {', '.join(wanted)}", "Install the snapshot again.")})
        state["retiring"] = sorted({*state["retiring"], *wanted})
        record = self._save(command, lease, record, state)
        names = {row["id"]: (row["name"], kind.replace("_", " ")) for kind, section in inventory.items() for row in section["rows"]}
        return self._answer(
            command, "waiting_on_owner", f"{len(wanted)} may go. No program here can delete them, so that is a step for you.",
            object_refs=[{"kind": "binding", "id": retire_id}], details={"retired": [], "binding_revision": record["revision"], "by_hand": [
                safe_line(f"Make sure nothing uses {names[i][0]}, then delete that {names[i][1]} in this location (its id is {i}).") for i in wanted]})

"""Field and form prerequisites (F24). Entry point: Forms.handle for `form.prerequisites`.

Settles the custom fields and tags a page's form needs on the client's approved Convert & Flow
location, through Skill 44's `caf` command line (looked up in which-skill.json, job `records`):

* reads existing custom fields and tags and reuses any compatible definition by id;
* creates only the missing custom fields, under the owner's yes for `form.prerequisites`
  (kind `automation_write`, which covers the smaller step `records.write`), and proves the
  mapping key -> field id by reading the location's custom fields back;
* never creates a tag: a tag comes into being on first use, so an absent tag is planned for
  first use and read-back (`caf locations tags`) as an owner proof on the approved location;
* writes `routing/form-dependency-plan.json` in the run's workspace folder. The plan keeps the
  shape `06-ghl-install-pages/tools/ghl_form_survey_handoff.py` reads as its dependency_plan;
* keeps contact fields apart from public tracking: only hidden fields (the opaque visit
  reference and other hidden marks) carry a query key and travel in the address;
* never builds or activates a follow-up or workflow.

Each write gives Skill 44 the four values its gate compares, read from the approvals part
(`read_for_write_gate`) just before the write child starts: the minted approval id Command Center
made at the owner's yes, and that yes's action, object and plan hash. The engine keeps the request
id in its own records. Skill 44's own safety gate checks the same yes, location and plan at the
moment of the write; with no list of allowed locations it allows the box's own and no other.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone

from ufa.adapters.skill44.caf import READ_SETTINGS, WRITE_SETTINGS
from ufa.core.contracts import records, tables, validate
from ufa.core.contracts.interfaces import NotAuthorized, NotAvailable, Refusal

FORMS_MODULE = "forms"
ACTION = "form.prerequisites"
OWNER_SKILL = "44-convert-and-flow-operator"
PLAN_REL_PATH = "routing/form-dependency-plan.json"
LOCATION_SETTINGS = ("GOHIGHLEVEL_ALLOWED_LOCATION_IDS", "CAF_ALLOWED_LOCATION_IDS")  # PREREQS.json asks for the first
RECORDS_JOB = "records"

# The form field type a command asks for -> the GHL custom-field dataType it is stored as.
GHL_TYPES = {"text": "TEXT", "email": "EMAIL", "phone": "PHONE", "choice": "SINGLE_OPTIONS", "hidden": "TEXT"}
# A hidden field with one of these names would put client contact data into public tracking.
CONTACT_NAMES = frozenset({"email", "phone", "first_name", "last_name", "full_name", "name", "contact_id"})
VISIT_KEY = "visit_ref"


def _norm(value):
    return str(value).strip() if value is not None else ""


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower().strip()).strip("_")[:48]


def zhc_field_key(name):
    """The zhc_ custom-field name for a field key (idempotent, never double-prefixed)."""
    slug = _slug(name)
    return slug if slug.startswith("zhc_") else "zhc_" + slug


def _planned_fields(raw_fields):
    """(fields, problem). Every field is a zhc_ custom field; the opaque visit reference is always
    present as a hidden field and nothing else may travel in public tracking."""
    fields = [dict(f) for f in raw_fields]
    if not any(zhc_field_key(f["key"]) == "zhc_" + VISIT_KEY for f in fields):
        fields.append({"key": VISIT_KEY, "label": "Visit reference", "type": "hidden"})
    planned, seen = [], {}
    for f in fields:
        key, ftype = f["key"], f["type"]
        slug = _slug(key)
        if not slug:
            return None, "a field key has no letters or digits; nothing was changed."
        name = zhc_field_key(key)
        if name in seen:
            return None, f"two fields map to the same custom field {name!r}; nothing was changed."
        base = name[4:] if name.startswith("zhc_") else name
        if ftype == "hidden" and base in CONTACT_NAMES:
            return None, f"the hidden field {key!r} would put client contact data in public tracking; nothing was changed."
        if name == "zhc_" + VISIT_KEY and ftype != "hidden":
            return None, "the opaque visit reference must be a hidden field; nothing was changed."
        seen[name] = ftype
        planned.append({"key": key, "label": f["label"], "type": ftype, "field_key": name,
                        "data_type": GHL_TYPES[ftype], "hidden": ftype == "hidden",
                        "scope": "tracking" if ftype == "hidden" else "contact"})
    return planned, None


def _planned_tags(raw_tags):
    planned, seen = [], set()
    for raw in raw_tags:
        name = raw.strip()
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        planned.append({"tag": name})
    return planned


def _request_digest(command, planned_fields, planned_tags):
    payload = {"action": command["action"], "client_id": command["client_id"], "workspace_id": command["workspace_id"],
               "location_id": command["location_id"], "run_id": command["run_id"], "page_key": command["inputs"]["page_key"],
               "fields": [{"key": f["key"], "label": f["label"], "type": f["type"]} for f in planned_fields],
               "tags": [t["tag"] for t in planned_tags]}
    return hashlib.sha256(records.canonical(payload).encode("utf-8")).hexdigest()


def plan_digest(command):
    """The sha256 this module binds into the saved plan as its `plan_sha256`."""
    fields, problem = _planned_fields(command["inputs"]["fields"])
    if problem:
        raise ValueError(problem)
    return _request_digest(command, fields, _planned_tags(command["inputs"]["tags"]))


def _refused(command, at, code, message, recovery, *, retry="never"):
    return records.result_for(command, "refused", message, at, failure_code=code, retry=retry, recovery_action=recovery)


def _not_read(command, at, why):
    """The yes could not be read: that is not a missing yes, and the owner is not asked again."""
    return _refused(command, at, "unavailable", str(why), "Send the request again in a few minutes.", retry="same_request")


def _failed(command, at, code, message, recovery, *, retry="never"):
    return records.result_for(command, "failed", message, at, failure_code=code, retry=retry, recovery_action=recovery)


def _answer(command, at, answer):
    """(True, parsed output) or (False, failure Result). A timeout is unknown, never a refusal."""
    if answer.get("timed_out"):
        return False, records.result_for(command, "unknown", "Skill 44 did not answer in time; read the location before sending anything again.", at)
    if answer.get("exit_code") != 0:
        code = "check_failed" if answer.get("exit_code") == 3 else "provider_refused"
        return False, records.result_for(command, "failed", "Skill 44 refused the request; read the location before trying again.", at,
                                         failure_code=code, recovery_action="Read what Skill 44 reported, then read the location's custom fields and tags.")
    try:
        return True, json.loads(answer.get("output") or "")
    except ValueError:
        return False, records.result_for(command, "failed", "Skill 44's answer was not readable.", at,
                                         failure_code="check_failed", recovery_action="Read the location's custom fields and tags by hand.")


def _field_rows(data):
    """Rows from `caf locations custom-fields`, or None when the answer is not a list of fields."""
    rows = data if isinstance(data, list) else None
    if rows is None and isinstance(data, dict):
        for key in ("customFields", "custom_fields", "fields", "data"):
            if isinstance(data.get(key), list):
                rows = data[key]
                break
    if rows is None:
        return None
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = _norm(row.get("name") or row.get("fieldKey") or row.get("key"))
        if not name:
            continue
        out.append({"name": name, "id": _norm(row.get("id") or row.get("_id")),
                    "data_type": _norm(row.get("dataType") or row.get("data_type") or row.get("type")).upper()})
    return out


def _tag_rows(data):
    """Rows from `caf locations tags`, or None when the answer is not a list of tags."""
    rows = data if isinstance(data, list) else None
    if rows is None and isinstance(data, dict):
        for key in ("tags", "data"):
            if isinstance(data.get(key), list):
                rows = data[key]
                break
    if rows is None:
        return None
    out = []
    for row in rows:
        if isinstance(row, str):
            if row.strip():
                out.append({"name": row.strip(), "id": None})
        elif isinstance(row, dict):
            name = _norm(row.get("name") or row.get("tag"))
            if name:
                out.append({"name": name, "id": _norm(row.get("id") or row.get("_id")) or None})
    return out


class Forms:
    """The forms adapter (actions.json module `forms`). Built by F24."""

    module = FORMS_MODULE

    def __init__(self, *, host, authority, access, intake=None, now=None):
        self.host, self.authority, self.access, self.intake = host, authority, access, intake
        self.now = now or (lambda: datetime.now(timezone.utc))

    # -- Skill 44's command line through the host ---------------------------------------------------------
    def _run(self, command, at, argv, *, environment=None, settings=(), optional_settings=()):
        try:
            answer = self.host.run_child(argv, settings=settings, optional_settings=optional_settings,
                                         environment=environment, timeout_seconds=120)
        except NotAvailable as exc:
            reason = " ".join(str(exc).split())[:220]
            return False, records.result_for(command, "failed", "This machine is missing something Skill 44 needs.", at,
                                             failure_code="unavailable",
                                             recovery_action=("Name the missing setting on this machine: " + reason)[:300])
        except Refusal as exc:
            return False, records.result_for(command, "refused", "The host refused to start Skill 44.", at,
                                             failure_code=getattr(exc, "code", "invalid_input"),
                                             recovery_action="Check the host's settings and try again.")
        return _answer(command, at, answer)

    def _gate_yes(self, command, grant):
        """The yes as Skill 44's gate compares it, read again now, just before a write child starts.
        The engine keeps Command Center's request id; the gate knows only the minted one."""
        read = getattr(getattr(self.authority, "approvals", None), "read_for_write_gate", None)
        at = records.time_text(self.now())
        if read is None:
            return None, _refused(command, at, "not_authorized",
                                  "The owner's yes cannot be read as Skill 44's gate reads it; nothing was made for this form.",
                                  "Ask the owner for a yes for this form, then send the request again.", retry="after_owner")
        try:
            return read(command["client_id"], command["run_id"], grant["approval_id"]), None
        except NotAvailable as exc:
            return None, _not_read(command, at, exc)
        except Refusal as exc:
            return None, _refused(command, at, "not_authorized", " ".join(str(exc).split()),
                                  "Ask the owner for a yes for this form, then send the request again.", retry="after_owner")

    def _references(self, client_id, run_id):
        """Resolve event and calendar ids from the confirmed offer facts (F06). Never guessed."""
        out = {"source": "offer facts (F06)", "offer_available": False, "event_ids": [], "calendar_ids": []}
        if self.intake is None:
            return out
        try:
            offer = self.intake.offer(client_id, run_id)
        except Refusal:
            return out
        if not offer:
            return out
        out["offer_available"] = True
        body = offer.get("body") if isinstance(offer, dict) else None
        facts = body.get("facts") if isinstance(body, dict) else None
        for fact in facts if isinstance(facts, list) else []:
            if not isinstance(fact, dict) or fact.get("state") != "confirmed":
                continue
            name, value = _norm(fact.get("name")).lower(), _norm(fact.get("value"))
            if not value:
                continue
            bucket = out["event_ids"] if name in ("event_id", "event_ids") else (
                out["calendar_ids"] if name in ("calendar_id", "calendar_ids") else None)
            if bucket is not None and value not in bucket:
                bucket.append(value)
        return out

    # -- the action -----------------------------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        at = records.time_text(self.now())
        action = tables.actions().get(command["action"])
        if not action or action["module"] != self.module:
            return records.result_for(command, "refused", "This is not something this part can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        if command["target"]["kind"] != "form":
            return _refused(command, at, "invalid_input", "Form prerequisites need a form as the target; nothing was changed.", "Send the form's target.")
        planned_fields, problem = _planned_fields(command["inputs"]["fields"])
        if problem:
            return _refused(command, at, "invalid_input", problem, "Correct the field list and try again.")
        planned_tags = _planned_tags(command["inputs"]["tags"])

        object_ref = {"kind": "form", "id": command["target"]["id"]}
        try:
            grant = self.authority.check(command, action["approval"], object_ref)
        except NotAuthorized as exc:
            return _refused(command, at, "not_authorized", f"This needs the owner's yes for this form first: {' '.join(str(exc).split())}", "Ask the owner for a yes for this form.", retry="after_owner")
        except NotAvailable as exc:
            return _not_read(command, at, exc)
        except Refusal as exc:
            return _refused(command, at, getattr(exc, "code", "not_authorized"), "The permission check refused this step.", "Check the owner's approval for this form.")

        try:
            binding = self.access.binding(command["client_id"], command["binding_id"])
        except Refusal as exc:
            return _refused(command, at, getattr(exc, "code", "invalid_input"), "The client binding could not be read.", "Check the client's binding first.")
        if (not binding or binding.get("client_id") != command["client_id"]
                or binding.get("binding_id") != command["binding_id"]
                or binding.get("location_id") != command["location_id"]):
            return _refused(command, at, "not_authorized", "This location is not the client's approved binding; nothing was changed.", "Use the client's bound location.")

        try:
            row = tables.skill_for(RECORDS_JOB)
            root = self.host.skill_folder(row["skill"])
        except tables.UnknownJob:
            root = None
        if not root:
            return _failed(command, at, "unavailable", "Skill 44 is not on this machine, so the fields and tags cannot be settled.", "Install Skill 44 on this machine.")
        caf = os.path.join(root, row["entry_point"])

        location_id = command["location_id"]
        digest = plan_digest(command)
        read_fields = [caf, "--location-id", location_id, "--json", "locations", "custom-fields"]
        ok, data = self._run(command, at, read_fields, settings=READ_SETTINGS, optional_settings=LOCATION_SETTINGS)
        if not ok:
            return data
        existing = _field_rows(data)
        if existing is None:
            return _failed(command, at, "check_failed", "Skill 44's custom-field list was not a list of fields.", "Read the location's custom fields and try again.")

        by_name = {}
        for found in existing:
            by_name.setdefault(found["name"].lower(), []).append(found)
        mapping, to_create = {}, []
        for f in planned_fields:
            rows = by_name.get(f["field_key"].lower(), [])
            if len(rows) > 1:
                return _refused(command, at, "conflict", f"More than one custom field is named {f['field_key']}; nothing was changed.", "Remove the duplicate field before trying again.")
            if rows:
                found = rows[0]
                if found["data_type"] != f["data_type"]:
                    return _refused(command, at, "conflict", f"The existing custom field {f['field_key']} has a different type than this field needs; nothing was changed.", "Reuse the existing field as it is, or ask for a field key of its own.")
                if not found["id"]:
                    return _refused(command, at, "conflict", f"The existing custom field {f['field_key']} carries no id; nothing was changed.", "Read the location's custom fields by hand.")
                mapping[f["key"]] = {"field_id": found["id"], "action": "reuse"}
            else:
                to_create.append(f)

        created_names = set()
        for f in to_create:
            gate_yes, refused = self._gate_yes(command, grant)
            if refused is not None:
                return refused
            env = {"CAF_APPROVAL_ID": gate_yes["approval_id"], "CAF_WRITE_ACTION": gate_yes["action"],
                   "CAF_OBJECT_KEY": gate_yes["object_key"], "CAF_PLAN_SHA256": gate_yes["plan_sha256"]}
            argv = [caf, "--location-id", location_id, "--json", "custom-fields", "create",
                    "--name", f["field_key"], "--data-type", f["data_type"], "--object-key", "contact"]
            ok, data = self._run(command, at, argv, environment=env, settings=WRITE_SETTINGS, optional_settings=LOCATION_SETTINGS)
            if not ok:
                return data
            created = data.get("customField") if isinstance(data, dict) and isinstance(data.get("customField"), dict) else data
            if not isinstance(created, dict):
                return _failed(command, at, "check_failed", f"Creating the field {f['key']} gave no readable answer.", "Read the location's custom fields before trying again.")
            field_id = _norm(created.get("id") or created.get("_id"))
            if not field_id or created.get("verified") is False or validate.problems(field_id, {"$ref": "#/$defs/id"}, "common.json"):
                return _failed(command, at, "check_failed", f"The field {f['key']} was not verified as created.", "Read the location's custom fields before trying again.")
            mapping[f["key"]] = {"field_id": field_id, "action": "create"}
            created_names.add(f["field_key"].lower())

        if created_names:
            ok, data = self._run(command, at, read_fields, settings=READ_SETTINGS, optional_settings=LOCATION_SETTINGS)
            if not ok:
                return data
            after = _field_rows(data)
            if after is None:
                return _failed(command, at, "check_failed", "The read-back of the location's custom fields was not readable.", "Read the location's custom fields by hand.")
            seen_after = {}
            for found in after:
                seen_after.setdefault(found["name"].lower(), []).append(found)
            for f in planned_fields:
                rows = seen_after.get(f["field_key"].lower(), [])
                got = mapping.get(f["key"], {}).get("field_id")
                if len(rows) != 1 or rows[0]["id"] != got or rows[0]["data_type"] != f["data_type"]:
                    return _failed(command, at, "check_failed", f"The field mapping for {f['key']} was not verified by read-back.", "Read the location's custom fields by hand; nothing more is created.")

        ok, data = self._run(command, at, [caf, "--location-id", location_id, "--json", "locations", "tags"], settings=READ_SETTINGS, optional_settings=LOCATION_SETTINGS)
        if not ok:
            return data
        tag_rows = _tag_rows(data)
        if tag_rows is None:
            return _failed(command, at, "check_failed", "Skill 44's tag list was not a list of tags.", "Read the location's tags and try again.")
        existing_tags = {}
        for found in tag_rows:
            existing_tags.setdefault(found["name"].lower(), found)
        tag_specs, proofs = [], []
        for t in planned_tags:
            found = existing_tags.get(t["tag"].lower())
            state = "read_back" if found else "planned"
            tag_specs.append({"tag": t["tag"], "name": t["tag"], "state": state, "action": "reuse" if found else "create",
                              "tag_id": found["id"] if found else None, "owner_proof": not found})
            if not found:
                proofs.append({"kind": "tag_first_use", "tag": t["tag"], "state": "planned", "location_id": location_id,
                               "approved_test_location": location_id, "owner_must_prove": True,
                               "first_use": "Add it through the form's hidden Tags field, or add it to a test contact with `caf contacts add-tag`.",
                               "read_back": "caf locations tags"})

        custom_fields = [{"key": f["key"], "field_key": f["field_key"], "custom_field_name": f["field_key"],
                          "label": f["label"], "type": f["type"], "data_type": f["data_type"], "options": [], "settings": {},
                          "merge_token": "{{contact." + f["field_key"] + "}}",
                          "action": mapping[f["key"]]["action"], "field_id": mapping[f["key"]]["field_id"], "verified": True,
                          "placement": "hidden" if f["hidden"] else "form", "query_key": f["key"] if f["hidden"] else None,
                          "scope": f["scope"]} for f in planned_fields]
        visit = next(f for f in planned_fields if f["field_key"] == "zhc_" + VISIT_KEY)
        names = [t["tag"] for t in planned_tags]
        plan = {
            "schema_version": "1.0",
            "kind": "form_dependency_plan",
            "generated_at": at,
            "client_id": command["client_id"],
            "workspace_id": command["workspace_id"],
            "location_id": location_id,
            "run_id": command["run_id"],
            "page_key": command["inputs"]["page_key"],
            "owner_skill": OWNER_SKILL,
            "cli": "caf (PIT-authenticated)",
            "plan_sha256": digest,
            "idempotency": {"live_get_required": False,
                            "rule": "GET existing custom fields and tags; reuse any matching zhc_ field or tag; only create the missing custom fields. Never duplicate."},
            "custom_fields": custom_fields,
            "tags": tag_specs,
            "tag_attachment": {
                "method": "hidden_field",
                "owner_skill": OWNER_SKILL,
                "tags": names,
                "workflow": {"trigger": "Form Submitted", "filter": {"form": "<this form>"}, "action": "Add Contact Tag",
                             "tags": names, "active": False,
                             "note": "Wiring is Skill 44's (F26). This stage never builds or activates a workflow."},
                "hidden_field_alt": {"how": "The built-in Tags object-field is placed hidden with the planned values; submitting writes them to the contact.",
                                     "when": "The form builder (F27) places it."},
            },
            "owner_proofs": proofs,
            "references": self._references(command["client_id"], command["run_id"]),
            "visit_reference": {"key": visit["key"], "custom_field_name": visit["field_key"],
                                "field_id": mapping[visit["key"]]["field_id"], "placement": "hidden",
                                "query_key": visit["key"], "opaque": True, "never_from_contact": True},
            "contact_fields": [f["key"] for f in planned_fields if f["scope"] == "contact"],
            "public_tracking": {"keys": [f["key"] for f in planned_fields if f["scope"] == "tracking"],
                                "contains_contact_data": False,
                                "note": "Only the opaque visit reference and other hidden marks travel in the address."},
            "follow_up": {"activated": False, "note": "Field and form prerequisites never activate follow-up."},
            "note": "Skill 44 looks up or creates these on the location before the form is built. A tag is never created here: it appears on first use and is proved by read-back.",
        }
        content = (json.dumps(plan, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            plan_file = self.host.keep_file(command["client_id"], command["run_id"], PLAN_REL_PATH, content)
        except NotAvailable:
            return _failed(command, at, "unavailable", "The form dependency plan could not be saved.", "Check the run folder and run the step again; existing fields are reused.")
        except Refusal:
            return _failed(command, at, "check_failed", "The form dependency plan could not be saved.", "Check the run folder and run the step again; existing fields are reused.")

        details = {"plan_file": plan_file,
                   "fields": [{"key": f["key"], "field_id": mapping[f["key"]]["field_id"]} for f in planned_fields],
                   "tags": [{"name": t["tag"], "state": s["state"]} for t, s in zip(planned_tags, tag_specs)]}
        return records.result_for(command, "done", "Settled the form's fields and tags and saved the form dependency plan.", at,
                                  details=details, object_refs=[object_ref], evidence=plan_file)

"""F27 form builder: the `form_builder` module and its action `form.build`.

One call builds one version's own copy of the form through Skill 6's form operations
(`forms.create`, `forms.configure`, `forms.style` when the owner wants no phone number asked, and
`forms.submission` / `forms.settings` when the plan carries approved values for them), reached through the Skill 6 adapter as `convert_flow.form_step` commands
the same way F25 calls it. A new form of Convert & Flow asks for first name, last name, phone and email;
the ones the owner did not name in the offer's `form_fields` are hidden. The copy carries the hidden fields of `marks.hidden_fields()`: the visit
reference and the audience tag filled from query keys of the address, and the hidden Tags field
preset to this version's mark. The built copy is kept as a `form_copy` stored record so the intake
and the restriction inspection find it by its stored id, never by its name.
"""
from __future__ import annotations

import json

from ufa.adapters.skill71 import writing
from ufa.core.contracts import interfaces, records

from . import marks, restrictions

MODULE = "form_builder"
ACTION = "form.build"
STEP_ACTION = "convert_flow.form_step"
FORM_COPY = restrictions.FORM_COPY

CONTACT_FIELDS = {"first_name": "First Name", "last_name": "Last Name", "phone": "Phone"}  # Skill 6's names; Email stays on every form
NO_TEXT_MESSAGES = {"custom_css": ".terms-and-conditions { display: none !important; }", "css_key": "no-text-messages"}


class PlanError(ValueError):
    """The form-dependency plan cannot build a form; nothing is sent to Skill 6."""


# GHL custom-field dataType -> the native simple field type Skill 6's forms.configure edits.
GHL_FIELD_TYPES = {"TEXT": "text", "EMAIL": "email", "DATE": "date", "SINGLE_OPTIONS": "select",
                   "PHONE": "text", "NUMBER": "text"}
# Skill 6 finds an existing field by its placeholder and current query key. The F24 plan carries the
# field's label and field key; the hidden Tags object field is looked for by the anchors below.
TAGS_FIELD_ANCHORS = {"field_type": "text", "current_placeholder": "Tags", "current_query_key": "tags"}


def read_plan(raw):
    """Parse and minimally check the F24 form-dependency plan kept at `plan_file`."""
    try:
        plan = json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
    except (ValueError, UnicodeDecodeError):
        raise PlanError("the form plan is not readable JSON") from None
    if not isinstance(plan, dict) or not isinstance(plan.get("custom_fields"), list):
        raise PlanError("the form plan needs its custom_fields list")
    return plan


def _plan_fields(plan):
    fields = {}
    for item in plan["custom_fields"]:
        if not isinstance(item, dict):
            raise PlanError("every field in the plan is an object")
        key = item.get("key") or item.get("field_key")
        if not isinstance(key, str) or not key:
            raise PlanError("every field in the plan names its key")
        if key in fields:
            raise PlanError(f"the plan names the field {key!r} twice")
        fields[key] = item
    return fields


def _anchors(item):
    data_type = str(item.get("data_type") or "").upper()
    return {"field_type": item.get("field_type") or GHL_FIELD_TYPES.get(data_type) or "text",
            "current_placeholder": item.get("current_placeholder") or item.get("label"),
            "current_query_key": item.get("current_query_key") or item.get("field_key")}


def configure_fields(plan, page_key, version):
    """The `forms.configure` field edits: hidden query-key fields and the hidden Tags version mark."""
    fields = _plan_fields(plan)
    out = []
    for hidden in marks.hidden_fields(page_key, version):
        if hidden["key"] == marks.TAGS_FIELD:
            inventory = dict(TAGS_FIELD_ANCHORS)
            supplied = fields.get(marks.TAGS_FIELD) or plan.get("tags_field")
            if isinstance(supplied, dict):
                inventory.update({key: value for key, value in supplied.items()
                                  if key in TAGS_FIELD_ANCHORS and isinstance(value, str) and value})
            entry = {"field": marks.TAGS_FIELD, "hidden": True, "required": False,
                     "hidden_value": hidden["preset"], **inventory}
        else:
            item = fields.get(hidden["key"])
            if item is None:
                raise PlanError(f"the plan has no {hidden['key']} field; run form.prerequisites first")
            entry = {"field": item.get("label") or hidden["key"], "hidden": True, "required": False,
                     "query_key": hidden["query_key"], **{key: value for key, value in _anchors(item).items() if value}}
        out.append(entry)
    return out


def form_steps(plan, page_key, version, asked=tuple(writing.FORM_FIELDS)):
    """The ordered Skill 6 operations for one version's own copy of the form, with their inputs. `asked` is what the form may ask for."""
    tag = marks.version_tag(page_key, version)
    steps = [
        ("forms.create", {"name": marks.form_name(page_key, version), "allow_creation": True,
                          "required": {"Email": True}, "plain_names": True}),
        ("forms.configure", {"fields": configure_fields(plan, page_key, version) + [
            {"field": name, "hidden": True, "required": False} for key, name in CONTACT_FIELDS.items() if key not in asked]}),
    ]
    if "phone" not in asked:
        steps.append(("forms.style", dict(NO_TEXT_MESSAGES)))  # a new form's two boxes agree to text messages, to a number nobody gives
    if plan.get("submission") is not None:
        if not isinstance(plan["submission"], dict):
            raise PlanError("the plan's submission must be an object")
        steps.append(("forms.submission", {"submission": plan["submission"]}))
    if plan.get("settings") is not None:
        if not isinstance(plan["settings"], dict):
            raise PlanError("the plan's settings must be an object")
        steps.append(("forms.settings", {"settings": plan["settings"]}))
    return tag, steps


def _line(text):
    return " ".join(str(text).split())[:300]


class FormBuilder:
    """The `form_builder` module: `handle(command)` carries out `form.build`."""

    module = MODULE

    def __init__(self, *, host, store, skill06, now):
        self.host, self.store, self.skill06, self.now = host, store, skill06, now

    def _answer(self, command, original, at, operation):
        """Carry a Skill 6 step's failure or unknown outcome back as this command's Result."""
        if original["state"] == "unknown":
            return records.result_for(
                command, "unknown", _line(f"Skill 6 did not answer for {operation}; read the form in Convert & Flow first."), at)
        state = "refused" if original["state"] == "refused" else "failed"
        return records.result_for(
            command, state, _line(f"Skill 6 could not do {operation}: {original['message']}"), at,
            failure_code=original["failure_code"] or ("invalid_input" if state == "refused" else "provider_refused"),
            retry=original.get("retry") or "never",
            recovery_action=_line(original.get("recovery_action") or "Read the form in Convert & Flow before trying again."))

    def _step_command(self, command, page_key, version, form_id, operation, operation_inputs):
        return records.new(
            "command", **{key: command[key] for key in records.SCOPE},
            command_id=f"{command['command_id'][:80]}:{operation}", request_key=f"{command['request_key'][:80]}:{operation}",
            source_channel=command["source_channel"], principal=dict(command["principal"]),
            binding_id=command["binding_id"], action=STEP_ACTION,
            target={"kind": "form", "id": form_id or f"{command['run_id']}:{page_key}:{version}"},
            expected_revision=1 if form_id else 0,
            inputs={"operation": operation, "operation_inputs": operation_inputs}, approval_refs=[])

    def handle(self, command):
        command = records.check("command", command)
        at = records.time_text(self.now())
        if command["action"] != ACTION:
            return records.result_for(command, "refused", "This is not something this part can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        inputs = command["inputs"]
        page_key, version, plan_file = inputs["page_key"], inputs["version"], inputs["plan_file"]
        try:
            raw = self.host.fetch_file(command["client_id"], command["run_id"], plan_file)
        except interfaces.NotAvailable:
            return records.result_for(
                command, "refused", "The form plan is not in this run's workspace.", at,
                failure_code="missing_prerequisite", recovery_action="Run form.prerequisites for this page first.")
        try:
            offer = self.store.find(command["client_id"], "offer", run_id=command["run_id"]) or [{}]
            asked = writing.form_fields(writing.answers(offer[-1].get("body")).get("form_fields"))
            tag, steps = form_steps(read_plan(raw), page_key, version, asked)
        except ValueError as exc:
            return records.result_for(
                command, "refused", _line(str(exc)), at, failure_code="invalid_input",
                recovery_action="Fix the form-dependency plan from form.prerequisites and build again.")
        form_id = None
        for operation, operation_inputs in steps:
            asked = self._step_command(command, page_key, version, form_id, operation, operation_inputs)
            result = records.check("result", self.skill06.handle(asked))
            if result["state"] != "done":
                return self._answer(command, result, at, operation)
            if result["details"].get("by_hand"):
                return records.result_for(
                    command, "failed", _line(f"Skill 6 left {operation} for the owner by hand."), at,
                    failure_code="unavailable", retry="after_owner",
                    recovery_action=_line("; ".join(result["details"]["by_hand"])))
            if operation == "forms.create":
                found = [obj["id"] for obj in result["details"]["objects"]
                         if obj.get("kind") == "form" and isinstance(obj.get("id"), str) and obj["id"]]
                if len(found) != 1:
                    return records.result_for(
                        command, "failed", "Skill 6 did not name the one form it created.", at,
                        failure_code="provider_refused", retry="after_reconcile",
                        recovery_action="Read the forms list in Convert & Flow before trying again.")
                form_id = found[0]
        if form_id is None:
            return records.result_for(
                command, "failed", "Skill 6 did not name the form it created.", at,
                failure_code="provider_refused", retry="after_reconcile",
                recovery_action="Read the forms list in Convert & Flow before trying again.")
        copy = records.new(
            "stored_record", **{key: command[key] for key in records.SCOPE}, kind=FORM_COPY,
            record_id=f"{command['run_id']}:{page_key}:{version}", revision=1,
            body={"form_id": form_id, "page_key": page_key, "version": version, "version_tag": tag})
        try:
            self.store.put(FORM_COPY, copy)
        except interfaces.Refusal as exc:
            return records.result_for(
                command, "refused", _line(f"The form was built but its copy could not be kept: {exc}"), at,
                failure_code=exc.code if exc.code in ("conflict", "stale_revision", "implicit_default_account", "invalid_input")
                else "conflict", recovery_action="Read the form copy already kept for this page and version.")
        return records.result_for(
            command, "done", f"Built the form for {page_key} {version}.", at,
            details={"form_id": form_id, "page_key": page_key, "version": version, "version_tag": tag},
            object_refs=[{"kind": "form", "id": form_id}])

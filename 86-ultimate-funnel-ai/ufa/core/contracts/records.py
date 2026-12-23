"""The one door for every contract and event: checked before it is written, checked again when it is read.

    text = encode("campaign", record)      # raises ContractError and nothing is written
    record = decode("campaign", text)      # raises ContractError when what was stored is not valid

A record is a plain dict. `check` never fills in or changes a field.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import timezone
from typing import NamedTuple, Optional

from . import tables, validate

SCHEMA_VERSION = "1.0"
SUPPORTED_VERSIONS = ("1.0",)


class ContractError(ValueError):
    """The record is refused and nothing is written. `problems` names every field and why."""
    code = "invalid_input"

    def __init__(self, kind, problems):
        self.kind, self.problems = kind, list(problems)
        super().__init__(f"{kind}: " + "; ".join(map(str, self.problems)))


class UnsupportedVersion(ContractError):
    """Written by another version of the engine. It is neither guessed at nor half read."""
    code = "unsupported_version"


class ImplicitDefaultAccount(ContractError):
    """An account was left out or left to a default. The client's own id must be named."""
    code = "implicit_default_account"


class Kind(NamedTuple):
    schema: str
    id_field: str
    revisioned: bool  # True: put again with the next revision. False: written once.


CONTRACTS = {
    "campaign": Kind("campaign.json", "run_id", True),
    "destination": Kind("destination.json", "destination_id", True),
    "release": Kind("release.json", "release_id", True),
    "binding": Kind("binding.json", "binding_id", True),
    "command": Kind("command.json", "command_id", False),
    "result": Kind("result.json", "command_id", False),
    "creative": Kind("creative.json", "creative_id", True),
    "assignment_outcome": Kind("assignment_outcome.json", "record_id", False),
    "experiment": Kind("experiment.json", "experiment_id", True),
    "report": Kind("report.json", "report_id", True),
}
EVENTS = {
    "step_event": Kind("step_event.json", "event_id", False),
    "card_event": Kind("card_event.json", "event_id", False),
    "named_event": Kind("named_event.json", "event_id", False),
}
KINDS = {
    **CONTRACTS, **EVENTS,
    "decision": Kind("decision.json", "decision_id", False),
    "job": Kind("job.json", "job_id", False),
    "stored_record": Kind("stored_record.json", "record_id", True),
}
# The stored record kinds whose body two or more features share: the body is a shape of that name.
SHARED_BODIES = ("page_revision", "offer", "recommendation", "alert")
# Which stored record holds the revision a command's target is compared with. Any other kind of
# target lives with its provider, so its expected revision is that provider's to compare.
TARGET_RECORDS = {"campaign": "campaign", "page": "page_revision", "offer": "offer", "destination": "destination",
                  "experiment": "experiment", "release": "release", "creative": "creative", "report": "report",
                  "binding": "binding"}

ACCOUNT_FIELDS = ("client_id", "workspace_id", "location_id", "binding_id", "ad_workspace_id", "ad_account_id")
DEFAULT_WORDS = {"default", "primary", "main", "current", "auto", "any", "all", "none", "null", "undefined",
                 "unknown", "global"}
SECRET_NAME = re.compile(r"(?i)^(token|(.*_)?(password|passwd|secret|api_?key|access_token|refresh_token|auth_token|"
                         r"bearer_token|private_key|authorization|cookie))$")
SECRET_VALUE = re.compile(r"^\s*(?i:bearer)\s+\S|\b(sk|pk|rk)[-_][A-Za-z0-9_-]{20,}|\bpit-[0-9a-f]{8}-|"
                          r"\bgh[opsur]_[A-Za-z0-9]{20,}|\bxox[abprs]-\S{8,}|\beyJ[\w-]{10,}\.[\w-]{10,}\.|-----BEGIN [A-Z ]*KEY")


def kind_of(kind):
    """The schema kind behind `kind`: itself, or stored_record for a name a feature chose."""
    return kind if kind in KINDS else "stored_record"


def event_kind(event):
    event_type = event.get("event_type") if isinstance(event, dict) else None
    return f"{event_type}_event" if event_type in ("step", "card") else "named_event"


def record_id(kind, record):
    return record[KINDS[kind_of(kind)].id_field]


def default_account_flags(kind, record):
    """[(field, why)] for every account this record leaves to a default instead of naming it.

    A Command Center can really call its one company `default`, so for client_id that one word is
    flagged for the owner to see and not refused; `check` refuses all the others.
    """
    schema = validate.load(KINDS[kind].schema)
    flags = []
    for field in ACCOUNT_FIELDS:
        if field not in schema["properties"]:
            continue
        value = record.get(field)
        if field not in record or value == "" or (value is None and field not in ("ad_workspace_id", "ad_account_id")):
            flags.append((field, "is not named, and no default is used in its place"))
        elif isinstance(value, str) and (value.strip().lower() in DEFAULT_WORDS or value.strip() in ("", "*")):
            flags.append((field, f"{value!r} is a default, not one account"))
    return flags


def _secrets(value, where=""):
    if isinstance(value, dict):
        for key, item in value.items():
            inside = f"{where}.{key}" if where else str(key)
            if SECRET_NAME.match(str(key)) and item is not None:
                yield validate.Problem(inside, "secret_value", "a secret never goes into a record; name where it is kept")
            else:
                yield from _secrets(item, inside)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _secrets(item, f"{where}[{i}]")
    elif isinstance(value, str) and SECRET_VALUE.search(value):
        yield validate.Problem(where, "secret_value", "looks like a secret; name where it is kept")


def _destination(record):
    key, pages = record["default_page_key"], {}
    for page in record["pages"]:
        if page["page_key"] in pages:
            yield validate.Problem("pages", "repeated", f"names the page {page['page_key']!r} twice")
        pages[page["page_key"]] = page
        tag = page["rules"].get("audience_tag")
        if tag and tag not in record["approved_tags"]:
            yield validate.Problem("pages", "not_allowed", f"the tag {tag!r} is not one the owner approved")
    if bool(pages) != (key is not None) or (key is not None and key not in pages):
        yield validate.Problem("default_page_key", "not_allowed", "a set of pages names one of them as its default")
    elif key is not None and pages[key]["rules"]:
        yield validate.Problem("default_page_key", "not_allowed", "the default page carries no rules")


def _stored_record(record):
    if record["kind"] in KINDS:
        yield validate.Problem("kind", "not_allowed", f"{record['kind']!r} has a contract of its own")
    elif record["kind"] in SHARED_BODIES:
        body, found = record["body"], shape_problems(record["kind"], record["body"], "body")
        yield from found
        if record["kind"] == "page_revision" and not found:
            wanted = f"{record['run_id']}:{body['page_key']}:{body['version']}"
            if record["record_id"] != wanted:
                yield validate.Problem("record_id", "not_allowed", f"a page revision is kept under {wanted!r}")


def _command(record):
    # An action a later feature registers (F09) is not in the table; its own registration checks it.
    action = tables.actions().get(record["action"])
    if action:
        yield from validate.problems(record["inputs"], action["inputs"], "actions.json", "inputs")


def _result(record):
    action = tables.actions().get(record["action"])
    if action and record["state"] == "done":
        yield from validate.problems(record["details"], action["outputs"], "actions.json", "details")


MORE_RULES = {"destination": _destination, "stored_record": _stored_record, "command": _command, "result": _result}


def check(kind, record):
    """The record itself when it keeps its contract; otherwise ContractError with every reason."""
    if kind not in KINDS:
        raise ContractError(kind, [validate.Problem("", "not_allowed", f"there is no contract named {kind!r}")])
    if not isinstance(record, dict):
        raise ContractError(kind, [validate.Problem("", "wrong_type", "must be an object")])
    version = record.get("schema_version")
    if version not in SUPPORTED_VERSIONS:
        raise UnsupportedVersion(kind, [validate.Problem(
            "schema_version", "unsupported_version",
            f"the record says {version!r}; this engine reads {', '.join(SUPPORTED_VERSIONS)}")])
    defaults = [flag for flag in default_account_flags(kind, record)
                if not (flag[0] == "client_id" and str(record.get("client_id")).strip().lower() == "default")]
    if defaults:
        raise ImplicitDefaultAccount(kind, [validate.Problem(f, "implicit_default_account", why) for f, why in defaults])
    name = KINDS[kind].schema
    # A secret is named first and alone: the other messages quote the value they refuse.
    found = list(_secrets(record)) or validate.problems(record, validate.load(name), name)
    if not found and kind in MORE_RULES:
        found = list(MORE_RULES[kind](record))
    if found:
        raise ContractError(kind, found)
    return record


def shape_problems(name, value, where=""):
    schema, file = validate.resolve(f"#/$defs/{name}", "shapes.json")
    return list(_secrets(value, where)) or validate.problems(value, schema, file, where)


def check_shape(name, value):
    """The value itself when it is the shape `name` of shapes.json; otherwise ContractError."""
    found = shape_problems(name, value)
    if found:
        raise ContractError(name, found)
    return value


def canonical(value):
    """One text for one value: sorted keys, no spaces, no NaN."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def encode(kind, record):
    """The text to store. Refuses first, so nothing invalid is ever written."""
    return canonical(check(kind, record))


def decode(kind, text):
    """The record a stored text holds, checked again. What was stored is never repaired in silence."""
    def not_json(token):
        raise ValueError(f"{token} is not JSON")
    try:
        record = json.loads(text, parse_constant=not_json)
    except ValueError as exc:
        raise ContractError(kind, [validate.Problem("", "wrong_type", f"is not readable JSON ({exc})")]) from None
    return check(kind, record)


def new(kind, /, **fields):
    """A checked record with the schema version on it, and a new campaign's starting states."""
    start = {"schema_version": SCHEMA_VERSION}
    if kind == "campaign":
        start.update(revision=1, build_state="draft", provider_delivery_state="absent", experiment_state="none",
                     working_mode="do_it_for_me")
    return check(kind, {**start, **fields})


def time_text(moment):
    """The one form of a time in every record: UTC, to the second. Texts compare as times do."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


SCOPE = ("client_id", "workspace_id", "location_id", "run_id")


def payload_digest(command):
    """What the same request key must come back with. The door, the sender and the command's own id do
    not count: the same request is the same request whichever way it arrived."""
    payload = {key: command[key] for key in SCOPE + ("binding_id", "action", "target", "expected_revision",
                                                     "inputs", "approval_refs")}
    return hashlib.sha256(canonical(payload).encode("utf-8")).hexdigest()


def result_for(command, state, message, observed_at, *, failure_code: Optional[str] = None, retry=None,
               recovery_action: Optional[str] = None, **more):
    """The checked Result of one command. Every module answers through this, so the original request is
    always carried back and an unknown outcome always says 'read the provider first'."""
    if state == "unknown":
        failure_code, retry = failure_code or "unknown_outcome", retry or "after_reconcile"
        recovery_action = recovery_action or "Read the provider before anything is sent again."
    return check("result", {
        "schema_version": SCHEMA_VERSION, **{key: command[key] for key in SCOPE},
        "command_id": command["command_id"], "request_key": command["request_key"], "action": command["action"],
        "state": state, "object_refs": [], "prior_version": None, "observed_version": None, "evidence": None,
        "observed_at": observed_at, "failure_code": failure_code, "retry": retry or "never",
        "recovery_action": recovery_action, "message": message, "details": {}, **more})

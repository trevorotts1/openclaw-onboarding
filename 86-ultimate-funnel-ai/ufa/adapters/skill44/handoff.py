"""Skill 71's automation hand-off, the published-page proof, and the Skill 44 build documents.

Everything here is plain data in and plain data out: no process, no network, no file is read. The
caller (adapter.py) fetches files through the host and stores records through F04's interfaces.

The hand-off file is Skill 71's `handoff/automation-handoff.json` (71-blackceo-signature-page/
scripts/automation_handoff.py, references/automation-handoff.md): ids only, written only for a run
whose intake says `publish_target = "ghl"`. Skill 6's `routing/skill44-handoff.json` carries the
`to_build` automations marked `build_now`.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from typing import Any, Mapping, Optional, Sequence

from ufa.core.contracts import records

HANDOFF_PATH = "handoff/automation-handoff.json"
INTAKE_PATH = "intake.json"
SKILL6_HANDOFF_PATH = "routing/skill44-handoff.json"
CONVERT_AND_FLOW = "ghl"

# Keys a plan could use to say who hosts the page. Any host other than Convert & Flow is refused.
HOST_KEYS = ("publish_target", "host", "hosting", "hosting_provider", "hosted_on", "host_provider",
             "page_host", "outside_host", "hosting_account")
CONVERT_AND_FLOW_NAMES = frozenset(("ghl", "convert_and_flow", "convert-and-flow", "convertandflow",
                                     "gohighlevel", "highlevel", "convert_flow"))


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _id(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and len(value) <= 128 and not any(c.isspace() for c in value)


def visible_words(text: Any) -> str:
    """The words a reader could see in an HTML or plain-text email body."""
    return " ".join(re.sub(r"<[^>]+>", " ", str(text or "")).replace("&nbsp;", " ").split())


def _secret_reasons(value: Any, where: str = "") -> list:
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            inside = f"{where}.{key}" if where else str(key)
            if records.SECRET_NAME.match(str(key)) and item is not None:
                found.append(f"{inside} looks like a secret; a hand-off carries ids only")
            else:
                found.extend(_secret_reasons(item, inside))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            found.extend(_secret_reasons(item, f"{where}[{i}]"))
    elif isinstance(value, str) and records.SECRET_VALUE.search(value):
        found.append(f"{where or 'the hand-off'} looks like a credential; a hand-off carries ids only")
    return found


def parse_json_bytes(data: bytes) -> tuple:
    """(object, problem): the parsed JSON object or None and why not."""
    try:
        value = json.loads((data or b"").decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        return None, f"is not readable JSON ({type(exc).__name__})"
    if not isinstance(value, dict):
        return None, "is not a JSON object"
    return value, None


def outside_host_reasons(*docs: Any) -> list:
    """Every place a plan or hand-off names a page host other than Convert & Flow."""
    reasons = []

    def walk(node: Any, where: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                name = str(key).lower()
                here = f"{where}{key}"
                if name in HOST_KEYS and isinstance(value, str) and value.strip():
                    if value.strip().lower() not in CONVERT_AND_FLOW_NAMES:
                        reasons.append(f"{here} is {value.strip()!r}; every page's automation hand-off "
                                       "must come from a page published to Convert & Flow")
                walk(value, here + ".")
        elif isinstance(node, list):
            for i, item in enumerate(node):
                walk(item, f"{where}{i}.")

    for doc in docs:
        walk(doc, "")
    return reasons


def handoff_reasons(handoff: Any, *, location_id: str) -> list:
    """Why Skill 71's hand-off cannot be linked to this client's location, or empty."""
    reasons = []
    if not isinstance(handoff, dict):
        return ["the automation hand-off is not a JSON object"]
    for field in ("location_id", "funnel_id", "page_id"):
        if not _id(handoff.get(field)):
            reasons.append(f"the automation hand-off carries no {field}")
    if not reasons or _id(handoff.get("location_id")):
        if handoff.get("location_id") != location_id:
            reasons.append(f"the automation hand-off is for location {handoff.get('location_id')!r}, "
                           f"not this client's location {location_id!r}")
    forms = handoff.get("forms")
    if not isinstance(forms, list) or not forms:
        reasons.append("the automation hand-off lists no forms; there is no verified form id to link")
    else:
        for i, form in enumerate(forms):
            if not isinstance(form, dict) or not _id(form.get("form_id")):
                reasons.append(f"hand-off form {i} carries no form_id; a form without an id cannot be linked")
        ids = [form.get("form_id") for form in forms if isinstance(form, dict)]
        if len(ids) != len(set(ids)):
            reasons.append("the automation hand-off lists one form id twice")
    reasons.extend(_secret_reasons(handoff))
    return reasons


def intake_reasons(intake: Any) -> list:
    """The run must have published its page to Convert & Flow (`publish_target == "ghl"`)."""
    if not isinstance(intake, dict):
        return ["intake.json is not a JSON object; the page's publish target is not known"]
    target = intake.get("publish_target")
    if target != CONVERT_AND_FLOW:
        return [outside_host_reasons({"publish_target": target})[0] if isinstance(target, str) and target.strip()
                else "intake.json records no publish target; every page's automation hand-off must come "
                     "from a page published to Convert & Flow"]
    return outside_host_reasons(intake)


def find_page(destinations: Sequence[Mapping[str, Any]], page_key: str):
    """(destination, page) for the first destination of this run that holds `page_key`."""
    for dest in destinations or ():
        if not isinstance(dest, Mapping):
            continue
        for page in dest.get("pages") or ():
            if isinstance(page, Mapping) and page.get("page_key") == page_key:
                return dest, page
    return None, None


def published_page_reasons(destinations: Sequence[Mapping[str, Any]], *, page_key: str, page_id: str,
                           location_id: str) -> list:
    """A hand-off is accepted only from a page published to Convert & Flow (F26-A4)."""
    dest, page = find_page(destinations, page_key)
    if dest is None:
        return [f"no destination record for this run names the page {page_key!r}; the page's published "
                "Convert & Flow address is not known"]
    reasons = []
    if dest.get("location_id") != location_id:
        reasons.append(f"the destination is for location {dest.get('location_id')!r}, not this client's "
                       f"location {location_id!r}")
    state = page.get("state")
    if state != "published":
        reasons.append(f"the page {page_key!r} is {state!r}, not published to Convert & Flow; its "
                       "automation hand-off may only come from a page published to Convert & Flow")
    if not page.get("address"):
        reasons.append(f"the page {page_key!r} has no Convert & Flow address")
    page_ids = [v.get("page_id") for v in page.get("versions") or () if isinstance(v, Mapping)]
    if page_id not in page_ids:
        reasons.append(f"the hand-off page_id {page_id!r} matches no stored version of the page {page_key!r} "
                       f"(Convert & Flow page ids: {[p for p in page_ids if p]})")
    return reasons


def email_reasons(emails: Any, bodies: Mapping[str, str]) -> list:
    """The approved email sequence must be real: a subject and words a reader would see."""
    if not isinstance(emails, list) or not emails:
        return ["the approved email sequence is empty; P2e has not supplied any approved email"]
    reasons = []
    for i, item in enumerate(emails):
        if not isinstance(item, Mapping):
            reasons.append(f"email {i + 1} is not an object")
            continue
        subject = item.get("subject")
        if not isinstance(subject, str) or not subject.strip() or "\n" in subject or len(subject) > 300:
            reasons.append(f"email {i + 1} has no subject that is one plain line")
        body_file = item.get("body_file")
        text = bodies.get(body_file) if isinstance(body_file, str) else None
        if text is None:
            reasons.append(f"email {i + 1} body_file {body_file!r} could not be read in this run")
        elif not visible_words(text):
            reasons.append(f"email {i + 1} body_file {body_file!r} has no approved words")
    return reasons


def _slug(value: str, prefix: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(value).lower()).strip("_")
    return f"{prefix}{cleaned or 'run'}"


def body_html(text: str) -> str:
    """A minimal deterministic HTML block from plain approved words (or HTML passed through)."""
    raw = (text or "").strip()
    if "<" in raw and "</" in raw:
        return raw
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]
    return "\n".join("<p>" + html.escape(p).replace("\n", "<br>\n") + "</p>" for p in paragraphs)


def email_steps(emails: Sequence[Mapping[str, Any]], bodies: Mapping[str, str]) -> list:
    steps = []
    for i, item in enumerate(emails):
        subject = str(item["subject"]).strip()
        rendered = body_html(bodies[item["body_file"]])
        steps.append({
            "id": f"e{i + 1}", "type": "email", "name": f"Email {i + 1}: {subject}"[:300], "order": i,
            "attributes": {
                "subject": subject, "body": rendered, "html": rendered, "fromName": "",
                "attachments": [], "conditions": [],
                "trackingOptions": {"hasTrackingLinks": False, "hasUtmTracking": False, "hasTags": False},
            },
        })
    return steps


def workflow_names(run_id: str, page_key: str) -> tuple:
    """(launch_id, automation_id, workflow_key, workflow_name), all deterministic."""
    launch_id = re.sub(r"[^a-z0-9-]+", "-", f"ufa-{str(run_id).lower()}").strip("-") or "ufa-run"
    automation_id = _slug(page_key, "follow_up_")
    workflow_key = _slug(page_key, "follow_up_")
    workflow_name = f"Skill 86 follow-up: {page_key}"[:300]
    return launch_id, automation_id, workflow_key, workflow_name


def build_document(*, run_id: str, page_key: str, form_id: str, start_tag: str, re_entry: str,
                   emails: Sequence[Mapping[str, Any]], bodies: Mapping[str, str]) -> tuple:
    """(automation-build document, workflow_key, workflow_name) for `caf workflows build
    --from-automation-build`.

    Built to the launch-c automation-build contract Skill 44's `compile_launch_builds` reads:
    draft_only, one ready build, a Tag Added trigger (built without a browser), the approved emails
    as the workflow's email steps, a non-promotional welcome/access phase so no purchase stop is
    invented, and the caller's re-entry answer applied as the native setting.
    """
    launch_id, automation_id, workflow_key, workflow_name = workflow_names(run_id, page_key)
    steps = email_steps(emails, bodies)
    folder = f"launch-{launch_id}"
    lifecycle = {
        "stop_rules": [{"rule": "stop_on_unsubscribe", "scope": "this_campaign_only"}],
        "suppression_rules": [{"rule": "recheck_eligibility_immediately_before_send",
                               "applies_to": "each_scheduled_email_step",
                               "checks": ["unsubscribe", "offer_version_current"]}],
    }
    allow_reentry = re_entry == "multiple"
    workflow = {"key": workflow_key, "name": workflow_name, "tag": start_tag, "status": "draft",
                "folder": folder, "email_count": len(steps), "wait_count": 0, "steps": steps}
    build = {
        "id": automation_id,
        "unit_key": f"{launch_id}/{automation_id}",
        "family": "opt_in",
        "phase": "welcome_access",
        # Not a launch template: the approved emails are the sequence, no template graph is installed.
        "template": "ufa-follow-up",
        "variant_tag": None, "followed_offer_id": None,
        "settings": {"reentry": "allow" if allow_reentry else "block"},
        "allow_reentry": allow_reentry, "allow_enrollment": None, "enrollment": None,
        "purchase_identity": None,
        "build_rail": "skill44_engine", "draft_only": True,
        "trigger": {"type": "tag_added"},
        "waits_for": [], "depends_on": [], "email_sequences": [],
        "workflows": [workflow],
        "eligibility": [], "lifecycle": lifecycle, "lifecycle_source": None, "sender": {},
        "content_hashes": {}, "required_outputs": ["workflows"],
        "schedule": {"timezone": "UTC", "calendar_nodes": [], "nodes": [], "suppressed": []},
        "suppressed": [], "dropped_sends": [], "state": "ready", "blocked_by": [],
    }
    document = {
        "schema_version": "1.0.0",
        "launch_id": launch_id,
        "draft_only": True,
        "owner_acknowledgement": {"required": False, "acknowledged": False,
                                  "dropped_sends_hash": sha256_hex(b"[]"), "dropped_sends": []},
        "sources": {"launch_plan": HANDOFF_PATH, "build_plans": []},
        "builds": [build],
        "unused_build_plan_workflows": [],
        "warnings": [],
    }
    return document, workflow_key, workflow_name


def precheck_plan(*, folder: str, workflow_key: str, workflow_name: str, start_tag: str, steps: Sequence) -> dict:
    """The legacy `caf workflows precheck --from-plan` document for this workflow (no declared
    dependencies: the trigger tag is created by the build itself, never pre-checked)."""
    return {"folder": folder, workflow_key: {"name": workflow_name, "tag": start_tag, "status": "draft",
                                             "templates": list(steps), "dependencies": {}}}


def plan_mode_answers(re_entry: str) -> dict:
    """The owner's two answers a DRAFT build is made under, in PLAN MODE's own words."""
    return {"publish_intent": "DRAFT", "re_entry": "ONCE" if re_entry == "once" else "ALLOW-MULTIPLE"}


def plan_mode_record(*, approval_id: str, plan_hash: str, re_entry: str, build_model: Optional[str] = None) -> dict:
    """Skill 44's PLAN MODE run file for a DRAFT build with the owner's re-entry answer."""
    rec = {"approval_id": approval_id, "plan_hash": plan_hash, **plan_mode_answers(re_entry)}
    if isinstance(build_model, str) and build_model.strip():
        rec["build_model"] = build_model.strip()
    return rec


def plan_mode_scope_missing(answers: Mapping[str, str], scope: Any) -> list:
    """Which of the two answers this yes does not carry where PLAN MODE looks for them. Skill 44 reads a
    scope as text or a list of texts, split at the commas (approval_record.normalize_scope)."""
    entries = scope if isinstance(scope, list) else [scope]
    has = {part.strip() for entry in entries if isinstance(entry, str) for part in entry.split(",")}
    return [answer for answer in (f"publish:{answers['publish_intent']}", f"reentry:{answers['re_entry']}")
            if answer not in has]


def triggers_in(document: Any) -> list:
    """Every trigger object a workflow export carries, in the fields GHL returns them."""
    found = []
    if isinstance(document, dict):
        containers = [document]
        if isinstance(document.get("workflowData"), dict):
            containers.append(document["workflowData"])
        for container in containers:
            for key in ("triggers", "newTriggers", "oldTriggers"):
                value = container.get(key)
                if isinstance(value, list):
                    found.extend(t for t in value if isinstance(t, dict))
    return found


def draft_export_reasons(document: Any) -> list:
    """The exported workflow must be a draft whose trigger is inactive (never switched on)."""
    reasons = []
    if not isinstance(document, dict):
        return ["the exported workflow is not a JSON object"]
    status = document.get("status")
    if status != "draft":
        reasons.append(f"the exported workflow status is {status!r}, not 'draft'")
    triggers = triggers_in(document)
    if not triggers:
        reasons.append("the export carries no trigger state to prove the trigger stays inactive")
        return reasons
    for i, trigger in enumerate(triggers):
        if trigger.get("active") is not False:
            reasons.append(f"trigger {i + 1} in the export is not inactive (active={trigger.get('active')!r})")
    return reasons


def active_export_reasons(document: Any) -> list:
    """After `follow_up.turn_on`, the fresh export must show the trigger active."""
    if not isinstance(document, dict):
        return ["the exported workflow is not a JSON object"]
    triggers = triggers_in(document)
    if not triggers:
        return ["the export carries no trigger state to show the follow-up was switched on"]
    return [f"trigger {i + 1} in the export is still inactive"
            for i, trigger in enumerate(triggers) if trigger.get("active") is not True]


def trigger_for_activation(document: Any) -> Optional[dict]:
    """The first trigger of a draft export, copied, ready to be switched on."""
    triggers = triggers_in(document)
    if not triggers:
        return None
    trigger = dict(triggers[0])
    trigger["active"] = True
    return trigger


def trigger_active_flag(document: Any) -> Optional[bool]:
    triggers = triggers_in(document)
    if not triggers:
        return None
    return all(t.get("active") is True for t in triggers)


def review_reasons(review_record: Any, *, workflow_id: str) -> list:
    """What blocks activation: a missing, non-independent or failed review (F26-A3)."""
    if not isinstance(review_record, dict) or not isinstance(review_record.get("body"), dict):
        return ["no independent review is on record for this follow-up; activation waits for it"]
    body = review_record["body"]
    if body.get("workflow_id") != workflow_id:
        return [f"the independent review is for workflow {body.get('workflow_id')!r}, not {workflow_id!r}"]
    reasons = []
    reviewer, builder = body.get("reviewer_model"), body.get("builder_model")
    if not (isinstance(reviewer, str) and reviewer.strip()) or not (isinstance(builder, str) and builder.strip()):
        reasons.append("the review does not name both the reviewer's model and the builder's model")
    elif reviewer.strip() == builder.strip() or body.get("independent") is not True:
        reasons.append("the reviewer is not a different model from the builder; the review is not independent")
    if body.get("passed") is not True:
        reasons.append("the independent review did not pass")
    qc = body.get("qc")
    if not isinstance(qc, dict):
        reasons.append("the review carries no Skill 44 quality report")
    else:
        if qc.get("exit_code") != 0:
            reasons.append(f"Skill 44's quality check did not exit 0 (exit {qc.get('exit_code')!r})")
        if qc.get("checklist_complete") is not True:
            reasons.append("the Skill 44 QC checklist is not complete")
    return reasons

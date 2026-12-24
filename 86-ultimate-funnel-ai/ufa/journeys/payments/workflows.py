"""The W06, W07 and W08 workflow definitions of the payments journey (F30).

W06 Payment and refund starts on Convert & Flow's Payment Received trigger (a managed browser workflow)
and hands a successful payment or a refund update on the same transaction to the payments intake.
W07 Recovery and suppression starts on the completion tag (Tag Added, built with `caf`) and marks the
contact so the follow-up stops. W08 Results and errors is the outbound return path: one minimal
verified event to the authorized integration or n8n, and errors kept for bounded reconciliation.
The definitions live in 86-ultimate-funnel-ai/workflows/ and stay neutral: no client id, no address,
only placeholders.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from . import common

FOLDERS = {"W06": "W06-payment-refund", "W07": "W07-recovery-suppression", "W08": "W08-results-errors"}
WORKFLOW_IDS = ("W06", "W07", "W08")
WORKFLOW_CHANNELS = {"W06": ("payment_received", "refund_update"), "W07": ("payment_complete",), "W08": ("result", "error")}
WORKFLOW_PLACEHOLDERS = {"W06": "{payments_webhook}", "W07": None, "W08": "{results_webhook}"}
WORKFLOW_ROUTES = {"W06": "managed_browser", "W07": "caf", "W08": "external_integration"}
STEP_TYPES = ("webhook", "add_contact_tag")


class WorkflowError(ValueError):
    """The workflow definition does not say what F30 requires or cannot be built as planned."""


def root():
    """The skill's workflows folder, beside ufa/ (never an absolute path on this machine)."""
    return Path(__file__).resolve().parents[3] / "workflows"


def path(workflow_id):
    if workflow_id not in FOLDERS:
        raise ValueError(f"there is no payments workflow {workflow_id!r}")
    return root() / FOLDERS[workflow_id] / "workflow.json"


def check(definition):
    """Every problem with one definition; empty when it carries the stops F30 requires."""
    problems = []
    if not isinstance(definition, dict):
        return ["a workflow definition is an object"]
    workflow_id = definition.get("id")
    if workflow_id not in FOLDERS:
        return [f"{workflow_id!r} is not one of W06, W07 or W08"]
    if definition.get("schema_version") != "1.0":
        problems.append("schema_version must be 1.0")
    if not isinstance(definition.get("name"), str) or not definition["name"].strip():
        problems.append("name is required")
    if definition.get("build_route") != WORKFLOW_ROUTES[workflow_id]:
        problems.append(f"build_route must be {WORKFLOW_ROUTES[workflow_id]}")
    channels = list(WORKFLOW_CHANNELS[workflow_id])
    if definition.get("channels") != channels:
        problems.append(f"channels must be {channels}")
    trigger = definition.get("trigger")
    if (not isinstance(trigger, dict) or not isinstance(trigger.get("type"), str) or not trigger["type"]
            or not isinstance(trigger.get("title"), str) or not trigger["title"]):
        problems.append("a trigger with a type and a title is required")
    restrictions = definition.get("restrictions")
    if not isinstance(restrictions, dict) or set(restrictions) != {"by_page", "by_form", "by_channel"}:
        problems.append("restrictions must say by_page, by_form and by_channel")
    elif restrictions.get("by_channel") != channels:
        problems.append("restrictions.by_channel does not match the workflow's channels")
    placeholder = WORKFLOW_PLACEHOLDERS[workflow_id]
    steps = definition.get("steps")
    if not isinstance(steps, list) or not steps:
        problems.append("no steps")
    else:
        seen = set()
        for step in steps:
            if (not isinstance(step, dict) or not isinstance(step.get("id"), str) or not step["id"]
                    or step.get("type") not in STEP_TYPES or not isinstance(step.get("name"), str) or not step["name"]
                    or not isinstance(step.get("attributes"), dict) or step["id"] in seen):
                problems.append("every step needs a unique id, a known type, a name and attributes")
                continue
            seen.add(step["id"])
            attributes = step["attributes"]
            if step["type"] == "webhook":
                if placeholder is None:
                    problems.append(f"{workflow_id} has no webhook step")
                elif attributes.get("method") != "POST" or attributes.get("url") != placeholder:
                    problems.append(f"a webhook step posts to {placeholder}")
            elif step["type"] == "add_contact_tag" and (not isinstance(attributes.get("tag"), str)
                                                        or not attributes["tag"].strip()):
                problems.append("an add_contact_tag step names the tag it adds")
    stops = definition.get("stops")
    if not isinstance(stops, list) or not stops or not all(isinstance(line, str) and line.strip() for line in stops):
        problems.append("no stops listed")
    else:
        joined = " ".join(stops).lower()
        if "synthetic" not in joined:
            problems.append("the stops must refuse synthetic and test contacts")
        if "loop" not in joined:
            problems.append("the stops must prevent a loop")
        if workflow_id == "W06" and ("duplicate" not in joined or "refund" not in joined):
            problems.append("W06 stops must hold duplicates and track refunds separately")
        if workflow_id == "W07" and ("opt-out" not in joined or "recovery" not in joined):
            problems.append("W07 stops must put opt-out first and keep the recovery path bounded")
        if workflow_id == "W08" and "verified" not in joined:
            problems.append("W08 stops must send only verified results")
    if isinstance(trigger, dict):
        if workflow_id == "W06":
            if (trigger.get("type"), trigger.get("title")) != ("payment_received", "Payment Received"):
                problems.append("W06 starts on Payment Received")
            if trigger.get("successful_only") is not True or trigger.get("same_transaction_for_refunds") is not True:
                problems.append("W06 takes successful payments only and keeps refunds on the same transaction")
        if workflow_id == "W07":
            if (trigger.get("type"), trigger.get("title"), trigger.get("field"), trigger.get("value")) != (
                    "contact_tag", "Tag Added", "tagsAdded", common.SUPPRESSION_TAG):
                problems.append(f"W07 starts on Tag Added from the completion tag {common.SUPPRESSION_TAG}")
            if not isinstance(steps, list) or not any(
                    isinstance(step, dict) and step.get("type") == "add_contact_tag"
                    and step.get("attributes", {}).get("tag") == common.FOLLOWUP_STOP_TAG for step in steps):
                problems.append(f"W07 adds the follow-up stop tag {common.FOLLOWUP_STOP_TAG}")
        if workflow_id == "W08":
            if (trigger.get("type"), trigger.get("source"), trigger.get("once_per_event_id")) != (
                    "verified_result", common.ENGINE_ORIGIN, True):
                problems.append("W08 takes one verified result at a time from ufa-payments")
    return problems


def load(workflow_id):
    """One checked definition: W06, W07 or W08."""
    definition = json.loads(path(workflow_id).read_text(encoding="utf-8"))
    problems = check(definition)
    if problems:
        raise WorkflowError(f"{workflow_id}: " + "; ".join(problems))
    return definition


def load_all():
    return {workflow_id: load(workflow_id) for workflow_id in WORKFLOW_IDS}


def plan_entry(definition, *, webhook_url=None):
    """One build plan for a workflow, with each webhook placeholder bound here.

    The address is bound at plan time and never stored in the definition; W07 needs no webhook and
    carries the tag it starts on, as Skill 44's `--from-plan` shape gives it.
    """
    problems = check(definition)
    if problems:
        raise WorkflowError("; ".join(problems))
    workflow_id = definition["id"]
    placeholder = WORKFLOW_PLACEHOLDERS[workflow_id]
    if placeholder is not None and (not isinstance(webhook_url, str) or not webhook_url.startswith("https://")
                                    or len(webhook_url) > 400):
        raise ValueError(f"{workflow_id} needs an https webhook address")
    templates = []
    for step in definition["steps"]:
        attributes = {name: (webhook_url if placeholder is not None and value == placeholder else value)
                      for name, value in step["attributes"].items()}
        templates.append({"id": f"{workflow_id.lower()}-{step['id']}", "type": step["type"], "name": step["name"],
                          "attributes": attributes})
    entry = {"id": workflow_id, "name": f"{workflow_id} {definition['name']}", "build_route": definition["build_route"],
             "trigger": copy.deepcopy(definition["trigger"]), "templates": templates, "dependencies": {"tags": []}}
    if workflow_id == "W07":
        entry["tag"] = definition["trigger"]["value"]
    if placeholder is not None and placeholder in json.dumps(entry):
        raise WorkflowError(f"{workflow_id} still carries {placeholder} after binding")
    return entry

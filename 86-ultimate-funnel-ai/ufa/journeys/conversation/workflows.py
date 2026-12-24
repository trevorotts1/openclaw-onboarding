"""The W03 conversation entry workflow definition (F28).

The definition lives in 86-ultimate-funnel-ai/workflows/W03-conversation/ and says how the
Customer Replied trigger of Convert & Flow reaches the conversation entry for a Messenger or
Instagram message: only those two channels, one custom webhook step to the approved
conversation receiver, and the rules and stops every conversation honours.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import rules

FOLDER = "W03-conversation"
WORKFLOW_ID = "W03"
CHANNELS = ("messenger", "instagram")
WEBHOOK_PLACEHOLDER = "{conversation_webhook}"
STEP_TYPES = ("webhook",)


class WorkflowError(ValueError):
    """The W03 conversation entry definition does not say what F28 requires."""


def root():
    """The skill's workflows folder, beside ufa/ (never an absolute path on this machine)."""
    return Path(__file__).resolve().parents[3] / "workflows"


def path():
    return root() / FOLDER / "workflow.json"


def check(definition):
    """Every problem with the W03 definition; empty when it is the conversation entry workflow."""
    problems = []
    if not isinstance(definition, dict):
        return ["a workflow definition is an object"]
    if definition.get("id") != WORKFLOW_ID:
        problems.append(f"{definition.get('id')!r} is not {WORKFLOW_ID}")
    if definition.get("schema_version") != "1.0":
        problems.append("schema_version must be 1.0")
    if definition.get("channels") != list(CHANNELS):
        problems.append(f"channels must be {list(CHANNELS)}")
    trigger = definition.get("trigger")
    if not isinstance(trigger, dict):
        problems.append("no trigger")
    else:
        if trigger.get("type") != "customer_reply":
            problems.append("the trigger is not a customer reply")
        if trigger.get("title") != "Customer Replied":
            problems.append("the trigger is not Customer Replied")
        filters = trigger.get("filters")
        pairs = {(item.get("channel"), item.get("reply_channel"))
                 for item in filters if isinstance(item, dict)} if isinstance(filters, list) else set()
        if pairs != {("messenger", "FB"), ("instagram", "IG")}:
            problems.append("trigger filters must be FB for messenger and IG for instagram")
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
            if attributes.get("method") != "POST" or attributes.get("url") != WEBHOOK_PLACEHOLDER:
                problems.append("a webhook step posts to the conversation webhook placeholder")
    spoken = definition.get("rules")
    if not isinstance(spoken, dict):
        problems.append("no rules")
    else:
        if spoken.get("response_window_hours") != rules.RESPONSE_WINDOW_HOURS:
            problems.append(f"response_window_hours must be {rules.RESPONSE_WINDOW_HOURS}")
        if not isinstance(spoken.get("ignore"), list) or not spoken["ignore"]:
            problems.append("rules.ignore must list what is ignored")
        if not isinstance(spoken.get("one_responder"), str) or not spoken["one_responder"]:
            problems.append("rules.one_responder must say one responder only")
    if not isinstance(definition.get("stops"), list) or not definition["stops"]:
        problems.append("no stops listed")
    return problems


def load():
    """The one checked W03 definition."""
    definition = json.loads(path().read_text(encoding="utf-8"))
    problems = check(definition)
    if problems:
        raise WorkflowError("W03: " + "; ".join(problems))
    return definition


def channel_allowed(channel):
    """True only for a channel the W03 workflow receives: messenger or instagram."""
    return channel in load()["channels"]

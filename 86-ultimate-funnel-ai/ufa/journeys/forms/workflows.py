"""The W01 web capture and W02 native lead workflow definitions (F27-A4).

Both start on Tag Added, fed by the hidden Tags field on the form: the field's preset value is the
version mark. The definitions live in 86-ultimate-funnel-ai/workflows/ and are read, checked and turned
into the Skill 44 workflow plan (`caf workflows build --from-plan`) here.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import marks

FOLDERS = {"W01": "W01-web-capture", "W02": "W02-native-lead"}
WORKFLOW_IDS = tuple(FOLDERS)
WORKFLOW_CHANNELS = {"W01": ("web_form",), "W02": ("meta_lead", "tiktok_lead")}
STEP_TYPES = ("webhook", "add_contact_tag")
WEBHOOK_PLACEHOLDER = "{intake_webhook}"


class WorkflowError(ValueError):
    """The workflow definition does not say what F27-A4 requires."""


def root():
    """The skill's workflows folder, beside ufa/ (never an absolute path on this machine)."""
    return Path(__file__).resolve().parents[3] / "workflows"


def path(workflow_id):
    if workflow_id not in FOLDERS:
        raise ValueError(f"there is no forms workflow {workflow_id!r}")
    return root() / FOLDERS[workflow_id] / "workflow.json"


def check(definition):
    """Every problem with one definition; empty when it starts on Tag Added from the hidden Tags field."""
    problems = []
    if not isinstance(definition, dict):
        return ["a workflow definition is an object"]
    workflow_id = definition.get("id")
    if workflow_id not in FOLDERS:
        problems.append(f"{workflow_id!r} is not W01 or W02")
    if definition.get("schema_version") != "1.0":
        problems.append("schema_version must be 1.0")
    trigger = definition.get("trigger")
    if not isinstance(trigger, dict):
        problems.append("no trigger")
    else:
        if trigger.get("type") != "contact_tag":
            problems.append("the trigger is not a contact tag")
        if trigger.get("title") != "Tag Added":
            problems.append("the trigger is not Tag Added")
        if trigger.get("field") != "tagsAdded":
            problems.append("the trigger condition is not tagsAdded")
        if trigger.get("source") != "hidden_tags_field":
            problems.append("the trigger is not fed by a hidden Tags field")
        if trigger.get("source_field") != marks.TAGS_FIELD:
            problems.append("the hidden field is not Tags")
        template = trigger.get("value")
        if (not isinstance(template, str) or "{page_key}" not in template or "{version}" not in template
                or template.replace("{page_key}", "solo").replace("{version}", "a") != marks.version_tag("solo", "A")):
            problems.append("the trigger value is not the version mark template")
    channels = WORKFLOW_CHANNELS.get(workflow_id, ())
    if definition.get("channels") != list(channels):
        problems.append(f"channels must be {list(channels)}")
    restrictions = definition.get("restrictions")
    if not isinstance(restrictions, dict) or set(restrictions) != {"by_page", "by_form", "by_channel"}:
        problems.append("restrictions must say by_page, by_form and by_channel")
    elif restrictions.get("by_channel") != list(channels):
        problems.append("restrictions.by_channel does not match the workflow's channels")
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
            if step["type"] == "webhook":
                attributes = step["attributes"]
                if attributes.get("method") != "POST" or attributes.get("url") != WEBHOOK_PLACEHOLDER:
                    problems.append("a webhook step posts to the intake webhook placeholder")
    if not isinstance(definition.get("stops"), list) or not definition["stops"]:
        problems.append("no stops listed")
    return problems


def load(workflow_id):
    """One checked definition: W01 or W02."""
    definition = json.loads(path(workflow_id).read_text(encoding="utf-8"))
    problems = check(definition)
    if problems:
        raise WorkflowError(f"{workflow_id}: " + "; ".join(problems))
    return definition


def load_all():
    return {workflow_id: load(workflow_id) for workflow_id in WORKFLOW_IDS}


def tag_for(definition, page_key, version):
    """The version mark this workflow starts on for one page and version."""
    if check(definition):
        raise WorkflowError("; ".join(check(definition)))
    tag = definition["trigger"]["value"].replace("{page_key}", page_key.lower()).replace("{version}", version.lower())
    if tag != marks.version_tag(page_key, version):
        raise WorkflowError("the workflow's tag template does not match the version mark")
    return tag


def plan_entry(definition, page_key, version, *, webhook_url):
    """One workflow in the Skill 44 `--from-plan` shape, for `caf workflows build --from-plan`.

    `tag` makes the workflow start on Tag Added for exactly this page and version; the webhook step
    posts to the approved intake receiver, which is bound here and never stored in the definition.
    """
    if not isinstance(webhook_url, str) or not webhook_url.startswith("https://") or len(webhook_url) > 400:
        raise ValueError("an https intake webhook address is required")
    tag = tag_for(definition, page_key, version)
    templates = []
    for step in definition["steps"]:
        attributes = {key: (webhook_url if value == WEBHOOK_PLACEHOLDER else value)
                      for key, value in step["attributes"].items()}
        templates.append({"id": f"{definition['id'].lower()}-{step['id']}", "type": step["type"],
                          "name": step["name"], "attributes": attributes})
    return {"name": f"{definition['id']} {definition['name']}: {page_key} {version}",
            "tag": tag, "templates": templates, "dependencies": {"tags": []}}

"""Planning and binding for the Google Tag Manager kit. Offline only: no call, publish or write.

Every function returns a plain plan or receipt, or raises GtmRefusal before changing anything. The codes
tell the caller why: publish, overwrite_default, duplicate_container, independent_review,
missing_prerequisite, conflict, duplicate or invalid_input.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ufa.core.contracts import records

from .rules import (
    APPROVED_ENVIRONMENTS, EMAIL_RE, GTM_ID_RE, ID_RE, PARAMETER_PATTERNS, PLACEHOLDER_ANY_RE,
    PLACEHOLDER_RE, REQUIRED_PARAMETERS, SECRET_VALUE_RE, GtmRefusal, Problem, canonical,
    default_dictionary, digest, inspect_artifact, require_valid_artifact, validate_artifact,
    validate_dictionary,
)

TAG_ID_BAD_RE = re.compile(r"[^A-Za-z0-9_.:]+")


# ---- binding the parameters ---------------------------------------------------------------------------------
def _replace_placeholders(value: Any, parameters: Dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {key: _replace_placeholders(item, parameters) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_placeholders(item, parameters) for item in value]
    if isinstance(value, str):
        match = PLACEHOLDER_RE.match(value)
        if match:
            return parameters[match.group(1)]
        return PLACEHOLDER_ANY_RE.sub(lambda m: parameters[m.group(1)], value)
    return value


def _remaining_placeholders(value: Any) -> List[str]:
    found: set = set()
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, str):
            found.update(PLACEHOLDER_ANY_RE.findall(item))
    return sorted(found)


def bind_parameters(template: Dict[str, Any], parameters: Dict[str, str], *,
                    dictionary: Optional[Dict[str, Any]] = None,
                    approved_environments: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """A copy of the template with the approved per-client values in place of every placeholder.

    All seven parameters are required and checked for shape; an unknown environment is refused. Nothing is
    written and no concrete value is echoed in an error."""
    dictionary = dictionary if dictionary is not None else default_dictionary()
    require_valid_artifact(template, dictionary)
    if not isinstance(parameters, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in parameters.items()):
        raise GtmRefusal("parameters must be a mapping of names to text values",
                         problems=[Problem("parameters", "wrong_type", "names to text values")])
    missing = [name for name in REQUIRED_PARAMETERS if name not in parameters]
    extra = sorted(set(parameters) - set(REQUIRED_PARAMETERS))
    if missing:
        raise GtmRefusal("a required parameter is missing: " + ", ".join(missing),
                         problems=[Problem("parameters", "missing", ", ".join(missing))])
    if extra:
        raise GtmRefusal("unknown parameter names: " + ", ".join(extra),
                         problems=[Problem("parameters", "unknown_parameter", ", ".join(extra))])
    approved = list(approved_environments if approved_environments is not None else dictionary.get("approved_environments", []))
    if any(environment not in APPROVED_ENVIRONMENTS for environment in approved):
        raise GtmRefusal("an approved environment is not preview or live",
                         problems=[Problem("approved_environments", "environment", "only preview and live")])
    for name in REQUIRED_PARAMETERS:
        value = parameters[name]
        if name == "UFA_ENVIRONMENT":
            if value not in approved:
                raise GtmRefusal("the environment is not one the owner approved",
                                 problems=[Problem("parameters.UFA_ENVIRONMENT", "environment", "must be preview or live")])
        elif not PARAMETER_PATTERNS[name].match(value):
            raise GtmRefusal(f"the parameter {name} is not in the required form",
                             problems=[Problem(f"parameters.{name}", "bad_form", "not in the required form")])
        if SECRET_VALUE_RE.search(value) or EMAIL_RE.search(value):
            raise GtmRefusal(f"the parameter {name} looks like a secret or personal detail",
                             problems=[Problem(f"parameters.{name}", "secret", "refused")])
    bound = _replace_placeholders(copy.deepcopy(template), parameters)
    remaining = _remaining_placeholders(bound)
    if remaining:
        raise GtmRefusal("placeholders remain after binding",
                         problems=[Problem("template", "missing_parameter", ", ".join(remaining))])
    return bound


# ---- planning a new workspace --------------------------------------------------------------------------------
def plan_new_workspace(template: Dict[str, Any], *, parameters: Dict[str, str], workspace_name: str,
                       current_version: Dict[str, Any], existing_workspaces: Sequence[str] = (),
                       dictionary: Optional[Dict[str, Any]] = None, overwrite: bool = False,
                       publish: bool = False) -> Dict[str, Any]:
    """Plan a new workspace in the authorized container: backup first, new workspace, reviewed import,
    consent defaults before sends, independent review, then the owner publishes separately.

    Never overwrites a default or existing version, never reuses an existing workspace name, and never
    publishes. Raises GtmRefusal before anything is planned when any of those is asked."""
    dictionary = dictionary if dictionary is not None else default_dictionary()
    problems = validate_artifact(template, dictionary)
    if problems:
        raise GtmRefusal("the template is not safe to plan with: " + "; ".join(str(p) for p in problems[:5]), problems=problems)
    if publish:
        raise GtmRefusal("this kit never publishes a container version by import", code="publish")
    if overwrite:
        raise GtmRefusal("an import never overwrites an existing or default version", code="overwrite_default")
    if not isinstance(workspace_name, str) or not workspace_name.strip():
        raise GtmRefusal("a workspace name is required", code="missing_prerequisite")
    low = workspace_name.strip().lower()
    if low in ("default", "default workspace"):
        raise GtmRefusal("the default workspace is never overwritten", code="overwrite_default")
    if any(name.strip().lower() == low for name in existing_workspaces):
        raise GtmRefusal("that workspace already exists; plan a new one", code="conflict")
    if not isinstance(current_version, dict) or not str(current_version.get("version_id", "")).strip():
        raise GtmRefusal("the current container version must be recorded before an import", code="missing_prerequisite")
    bound = bind_parameters(template, parameters, dictionary=dictionary)
    backup_digest = digest(current_version)
    inspected = inspect_artifact(template, dictionary)
    steps = [
        {"order": 1, "action": "backup_version", "note": "Back up the current container version before any change."},
        {"order": 2, "action": "create_workspace", "note": "Create a new workspace in the authorized container."},
        {"order": 3, "action": "import_template", "note": "Import the sanitized template into the new workspace only."},
        {"order": 4, "action": "review_merge", "note": "Rename conflicts for review and keep unselected duplicates paused."},
        {"order": 5, "action": "bind_parameters", "note": "Bind the approved per-client IDs and environment inside the new workspace only."},
        {"order": 6, "action": "consent_defaults", "note": "Confirm consent defaults are denied and fire before every destination tag."},
        {"order": 7, "action": "independent_script_review", "note": "A reviewer other than the author reviews every script and destination before activation."},
    ]
    return {
        "mode": "new_workspace",
        "container_id": parameters["UFA_GTM_CONTAINER_ID"],
        "account_id": parameters["UFA_GTM_ACCOUNT_ID"],
        "workspace_name": workspace_name.strip(),
        "new_workspace": True,
        "environment": parameters["UFA_ENVIRONMENT"],
        "overwrite": False,
        "publish": False,
        "backup": {"version_id": current_version["version_id"], "sha256": backup_digest},
        "steps": steps,
        "requires_independent_review": True,
        "destination_count": inspected["summary"]["destinations"],
        "bound_artifact_digest": digest(bound),
    }


# ---- merge review ---------------------------------------------------------------------------------------------
def _merge_side(artifact: Any) -> Dict[str, Dict[str, Any]]:
    if isinstance(artifact, dict) and isinstance(artifact.get("containerVersion"), dict):
        version = artifact["containerVersion"]
    elif isinstance(artifact, dict):
        version = artifact
    else:
        raise GtmRefusal("a merge review needs two container versions",
                         problems=[Problem("artifact", "wrong_type", "must be an object")])
    out: Dict[str, Dict[str, Any]] = {}
    for singular, plural in (("variable", "variables"), ("trigger", "triggers"), ("tag", "tags")):
        items = version.get(singular, version.get(plural, []))
        if not isinstance(items, list):
            raise GtmRefusal(f"the {singular} list is not a list", problems=[Problem(singular, "wrong_type", "must be a list")])
        named: Dict[str, Any] = {}
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                raise GtmRefusal(f"a {singular} has no name", problems=[Problem(singular, "missing", "every object needs a name")])
            if item["name"] in named:
                raise GtmRefusal(f"two {singular}s share the name {item['name']!r}", code="duplicate")
            named[item["name"]] = item
        out[singular] = named
    return out


def review_merge(existing: Any, incoming: Dict[str, Any], *, dictionary: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Review an import into an existing container: list every variable, trigger and destination as new,
    identical, renamed conflict or kept. Existing objects are never overwritten and conflicts stay paused."""
    dictionary = dictionary if dictionary is not None else default_dictionary()
    problems = validate_artifact(incoming, dictionary)
    if problems:
        code = "duplicate" if any(p.code == "duplicate" for p in problems) else "invalid_input"
        raise GtmRefusal("the incoming template is not safe to merge: " + "; ".join(str(p) for p in problems[:5]),
                         code=code, problems=problems)
    before, after = _merge_side(existing), _merge_side(incoming)
    items: List[Dict[str, Any]] = []
    new: List[Dict[str, str]] = []
    identical: List[Dict[str, str]] = []
    conflicts: List[Dict[str, Any]] = []
    kept: List[Dict[str, str]] = []
    renamed: Dict[str, List[Any]] = {"variable": [], "trigger": [], "tag": []}
    for kind in ("variable", "trigger", "tag"):
        used = set(before[kind]) | set(after[kind])
        for name, item in after[kind].items():
            if name not in before[kind]:
                new.append({"kind": kind, "name": name})
                items.append({"kind": kind, "name": name, "action": "new", "incoming_name": name, "paused": bool(item.get("paused"))})
                renamed[kind].append(copy.deepcopy(item))
            elif canonical(before[kind][name]) == canonical(item):
                identical.append({"kind": kind, "name": name})
                items.append({"kind": kind, "name": name, "action": "identical", "incoming_name": name, "paused": bool(item.get("paused"))})
            else:
                base = f"{name} (review)"
                candidate, number = base, 2
                while candidate in used:
                    candidate, number = f"{name} (review {number})", number + 1
                used.add(candidate)
                changed = copy.deepcopy(item)
                changed["name"] = candidate
                if kind == "tag":
                    changed["paused"] = True
                conflicts.append({"kind": kind, "name": name, "incoming_name": candidate, "paused": kind == "tag"})
                items.append({"kind": kind, "name": name, "action": "conflict_renamed", "incoming_name": candidate, "paused": kind == "tag"})
                renamed[kind].append(changed)
        for name in before[kind]:
            if name not in after[kind]:
                kept.append({"kind": kind, "name": name})
                items.append({"kind": kind, "name": name, "action": "kept", "incoming_name": None,
                              "paused": bool(before[kind][name].get("paused"))})
    return {
        "mode": "merge_review",
        "overwrite": False,
        "publish": False,
        "items": items,
        "new": new,
        "identical": identical,
        "conflicts": conflicts,
        "kept": kept,
        "renamed_incoming": renamed,
        "summary": {"new": len(new), "identical": len(identical), "conflicts": len(conflicts), "kept": len(kept)},
    }


# ---- install: single funnel-wide install and page overrides -------------------------------------------------
def _slot_text(entry: Any) -> str:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        for key in ("html", "script", "content"):
            if isinstance(entry.get(key), str):
                return entry[key]
    return ""


def inventory_page_overrides(funnel: Dict[str, Any], pages: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Inventory every funnel slot and page slot: the one container and the page overrides.

    A page carrying any GTM container is a duplicate installation. Every other page script is a page
    override and is marked for independent script review."""
    funnel = funnel if isinstance(funnel, dict) else {}
    slots = {slot: _slot_text(funnel.get(slot)) for slot in ("head", "body")}
    funnel_ids: List[str] = []
    duplicates: List[Dict[str, str]] = []
    for slot, text in slots.items():
        ids = GTM_ID_RE.findall(text)
        if len(ids) > 1:
            duplicates.append({"where": f"funnel.{slot}", "reason": "more than one container snippet in one slot"})
        for cid in ids:
            if cid not in funnel_ids:
                funnel_ids.append(cid)
    if len(funnel_ids) > 1:
        duplicates.append({"where": "funnel", "reason": "more than one container is installed at funnel level"})
    overrides: List[Dict[str, Any]] = []
    for page in pages:
        if not isinstance(page, dict):
            continue
        page_key = page.get("page_key")
        versions = page.get("versions") if isinstance(page.get("versions"), list) else [page]
        for version in versions:
            if not isinstance(version, dict):
                continue
            version_name = version.get("version")
            for slot in ("head", "body"):
                text = _slot_text(version.get(slot))
                if not text.strip():
                    continue
                ids = GTM_ID_RE.findall(text)
                if ids:
                    for cid in ids:
                        overrides.append({"page_key": page_key, "version": version_name, "slot": slot, "kind": "gtm_container",
                                          "container_id": cid, "duplicate_of_funnel": cid in funnel_ids, "review_required": True})
                    duplicates.append({"where": f"page.{page_key}.{version_name}.{slot}",
                                       "reason": "a page repeats a container snippet; install it once at funnel level"})
                else:
                    overrides.append({"page_key": page_key, "version": version_name, "slot": slot, "kind": "script",
                                      "container_id": None, "duplicate_of_funnel": False, "review_required": True})
    return {
        "funnel_container_ids": funnel_ids,
        "single_container": funnel_ids[0] if len(funnel_ids) == 1 else None,
        "funnel_slots": {"head": bool(slots["head"].strip()), "body": bool(slots["body"].strip())},
        "page_overrides": overrides,
        "duplicate_containers": duplicates,
        "ok": len(funnel_ids) == 1 and not duplicates,
    }


def plan_install(funnel: Dict[str, Any], pages: Sequence[Dict[str, Any]], *,
                 container_id: Optional[str] = None) -> Dict[str, Any]:
    """Plan the one funnel-wide container install and list every page override. A duplicate container or a
    missing head/body slot is refused; every override needs independent script review first."""
    inventory = inventory_page_overrides(funnel, pages)
    if not inventory["funnel_slots"]["head"] or not inventory["funnel_slots"]["body"]:
        raise GtmRefusal("the funnel needs its head and body tracking slots for the one container", code="missing_prerequisite")
    if inventory["duplicate_containers"]:
        raise GtmRefusal("a duplicate container installation is a failure", code="duplicate_container")
    if inventory["single_container"] is None:
        raise GtmRefusal("no single container was found at funnel level", code="missing_prerequisite")
    if container_id is not None and container_id != inventory["single_container"]:
        raise GtmRefusal("the installed container is not the authorized one", code="conflict")
    checked_pages = []
    for page in pages:
        if isinstance(page, dict):
            versions = page.get("versions") if isinstance(page.get("versions"), list) else [page]
            checked_pages.append({"page_key": page.get("page_key"),
                                  "versions": [v.get("version") for v in versions if isinstance(v, dict)]})
    return {
        "mode": "single_funnel_install",
        "container_id": inventory["single_container"],
        "placement": "funnel_wide",
        "funnel_slots": inventory["funnel_slots"],
        "pages_checked": checked_pages,
        "page_overrides": inventory["page_overrides"],
        "duplicate_containers": [],
        "single_install": True,
        "publish": False,
        "steps": [
            "Place the official container snippet once in the funnel head and body tracking slots.",
            "Verify rendered placement and loading order on both versions A and B.",
            "Resolve any page override by independent script review before adding code back.",
        ],
    }


# ---- prior version restore ------------------------------------------------------------------------------------
def plan_restore(prior_version: Dict[str, Any], current_version: Dict[str, Any]) -> Dict[str, Any]:
    """Plan a restore to a known prior container version. The current version is backed up first, the
    default version is never overwritten, and the owner publishes the result separately."""
    if not isinstance(prior_version, dict) or not str(prior_version.get("version_id", "")).strip():
        raise GtmRefusal("a prior container version is required to restore", code="missing_prerequisite")
    if not isinstance(current_version, dict) or not str(current_version.get("version_id", "")).strip():
        raise GtmRefusal("the current container version must be recorded first", code="missing_prerequisite")
    prior_id, current_id = str(prior_version["version_id"]), str(current_version["version_id"])
    if prior_id.strip().lower() in ("0", "default", "default version"):
        raise GtmRefusal("the default version is never overwritten by a restore", code="overwrite_default")
    if prior_id == current_id:
        raise GtmRefusal("that is the current version; name an earlier one", code="invalid_input")
    return {
        "mode": "restore_prior_version",
        "restore_to": prior_version["version_id"],
        "backup_current": {"version_id": current_version["version_id"], "sha256": digest(current_version)},
        "overwrite_default": False,
        "publish": False,
        "steps": [
            "Record the current container version as the restore backup.",
            "Create a new draft workspace from the prior version; never overwrite the default version.",
            "Review every variable, trigger and destination against the prior snapshot.",
            "The owner publishes the restore separately.",
        ],
    }


# ---- independent review of a clone ---------------------------------------------------------------------------
def require_independent_script_review(clone: Dict[str, Any], review: Dict[str, Any]) -> Dict[str, Any]:
    """Check that a clone's scripts were reviewed by someone other than the clone's author.

    Every script id of the clone must be covered, an approved review may carry no open finding, and a
    reviewer who is the author is refused. Returns a receipt; `ready` is true only for a clean approval."""
    if not isinstance(clone, dict) or not isinstance(clone.get("clone_id"), str) or not clone["clone_id"].strip():
        raise GtmRefusal("a clone with an id is required", code="missing_prerequisite")
    scripts = clone.get("scripts", [])
    if not isinstance(scripts, list) or any(not isinstance(s, dict) or not isinstance(s.get("script_id"), str) for s in scripts):
        raise GtmRefusal("clone scripts must be a list of script ids", code="invalid_input")
    script_ids = [s["script_id"] for s in scripts]
    if len(set(script_ids)) != len(script_ids):
        raise GtmRefusal("a clone script id appears twice", code="duplicate")
    author = clone.get("author")
    if not isinstance(author, str) or not author.strip():
        raise GtmRefusal("the clone must name its author", code="missing_prerequisite")
    if not isinstance(review, dict):
        raise GtmRefusal("a clone needs an independent script review", code="independent_review")
    reviewer, decision = review.get("reviewer"), review.get("decision")
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise GtmRefusal("the review must name its reviewer", code="independent_review")
    if reviewer.strip() == author.strip():
        raise GtmRefusal("a clone must be reviewed by someone other than its author", code="independent_review")
    if decision not in ("approved", "rejected", "changes_requested"):
        raise GtmRefusal("the review decision is not one the kit understands", code="invalid_input")
    reviewed = review.get("reviewed_script_ids")
    if not isinstance(reviewed, list) or any(not isinstance(x, str) for x in reviewed):
        raise GtmRefusal("the review must list the script ids it covered", code="independent_review")
    if set(reviewed) != set(script_ids) or len(set(reviewed)) != len(reviewed):
        raise GtmRefusal("the review must cover every clone script and nothing else", code="independent_review")
    findings = review.get("findings", [])
    if not isinstance(findings, list):
        raise GtmRefusal("review findings must be a list", code="invalid_input")
    if decision == "approved" and findings:
        raise GtmRefusal("an approved review cannot carry an open finding", code="independent_review")
    return {
        "clone_id": clone["clone_id"],
        "author": author,
        "reviewer": reviewer,
        "decision": decision,
        "independent": True,
        "scripts_reviewed": sorted(reviewed),
        "findings": list(findings),
        "ready": decision == "approved" and not findings,
    }


# ---- what must be on a page: tracking tags and its stored record --------------------------------------------
def _tag_id(name: str) -> str:
    return TAG_ID_BAD_RE.sub("-", name.strip()).strip("-")


def page_tracking_tags(dictionary: Optional[Dict[str, Any]] = None, page_key: str = "solo", *,
                       versions: Sequence[str] = ("A", "B")) -> Dict[str, Any]:
    """The tracking_tags shape for one page: the Convert & Flow version tags for each stored version and
    the GTM destination tags of every on-page event."""
    dictionary = dictionary if dictionary is not None else default_dictionary()
    problems = validate_dictionary(dictionary)
    if problems:
        raise GtmRefusal("the event dictionary is not valid", problems=problems)
    if not isinstance(page_key, str) or not ID_RE.match(page_key):
        raise GtmRefusal("a page key is an opaque id", problems=[Problem("page_key", "bad_form", "must be an id")])
    tags: List[Dict[str, str]] = []
    for version in versions:
        if version not in ("A", "B"):
            raise GtmRefusal("a page version is A or B", problems=[Problem("versions", "not_allowed", "A or B")])
        tags.append({"tag_id": f"ufa-{page_key}-{version.lower()}", "event": "ufa_registration_confirmed",
                     "sender": "convert_and_flow"})
    for row in dictionary["events"]:
        if not row.get("on_page"):
            continue
        for tag_name in row.get("gtm_tags", []):
            tags.append({"tag_id": _tag_id(tag_name), "event": row["event"], "sender": "gtm"})
    if len({t["tag_id"] for t in tags}) != len(tags):
        raise GtmRefusal("two tracking tags share an id", code="duplicate")
    return records.check_shape("tracking_tags", {"tags": tags})


def plan_record(scope: Dict[str, Any], page_key: str, tags: Dict[str, Any], *, revision: int = 1) -> Dict[str, Any]:
    """The stored_record of kind tracking_plan for one page: record_id '<run_id>:<page_key>'."""
    records.check_shape("tracking_tags", tags)
    if not isinstance(page_key, str) or not ID_RE.match(page_key):
        raise GtmRefusal("a page key is an opaque id", code="invalid_input")
    needed = ("client_id", "workspace_id", "location_id", "run_id")
    if not isinstance(scope, dict) or any(key not in scope for key in needed):
        raise GtmRefusal("the record needs the client, workspace, location and run", code="invalid_input")
    return records.new("stored_record", **{key: scope[key] for key in needed}, kind="tracking_plan",
                       record_id=f"{scope['run_id']}:{page_key}", revision=revision, body=tags)

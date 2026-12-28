"""Shipped setup records: the same for every install, with this install's values filled in.

The files in templates/ hold no id, account, host or credential. Values use the
existing $ATS. (compile time) and ${name} (filled here) substitutions. Nothing
here approves anything: the caller wraps each value in its own approved entry.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from .captured import _resolve
from .domain import _BACKEND
from .highlevel import native_id
from .journal import InstallationBlocked, digest
from .plan import identity, is_external
from .routes import supported_routes

# Open question (gap A): what a new workflow's two end steps must name. Nothing binds
# this value, so compile refuses until unit E6e settles it (templates/workflow.json).
_UNSETTLED = "$ATS.WORKFLOW_ID"
_IDS = ("locationId", "funnelFolderId", "funnelId", "stepId", "pageId", "domainId")


def _load(name):
    return json.loads((Path(__file__).parent / "templates" / f"{name}.json").read_text())


def routes(scope, permission, installation, connection):
    """The 15 operation records for one installation's grant, already validated."""
    value = {**_load("routes"), "scope": scope, "permissionRevision": permission,
             "installationId": installation, "connectionRef": connection}
    return supported_routes(value, scope, permission)


def guard(plan):
    """Guard constants. The caller adds connectionRef, credentialSha256 if known,
    competingResponder (the owner's statement) and evidenceRef."""
    return {**_load("workflow")["guardSettings"], "scope": identity(plan),
            "url": plan["guard"], "pilot": plan["pilot"]}


def workflow(plan):
    """The workflowCapture section: native agent or external responder.

    Skill 44 adds the trigger and the assignment step itself.
    """
    value = _load("workflow")
    del value["guardSettings"]
    scope = identity(plan)
    value.update(scope=scope, locationId=plan["locationId"], offer=plan["offer"])
    if is_external(plan):
        value["nodes"] = {"guard": value["nodes"]["guard"], "end": {"type": "end", "attributes": {}}}
        value["terminalType"] = "end"
        return value
    names = ("branch", "segment", "decisionCondition", "campaignCondition", "revisionCondition")
    fill = {f"{name}Id": str(uuid5(NAMESPACE_URL, digest([scope, name]))) for name in names}
    fill["prefix"] = plan["prefix"].rstrip("-").lower()
    value["nodes"] = _resolve(value["nodes"], fill)
    return value


def require_settled(capture):
    """Say plainly why this capture cannot compile. Compile itself also refuses the placeholder."""
    if _UNSETTLED in json.dumps(capture):
        raise InstallationBlocked(
            "The workflow's two end steps are not settled yet, so no workflow can be built. "
            "This needs one live draft check (unit E6e), then a product update.")


def recipe(name, values):
    """The control part of one screen operation.

    Fills only the keys given and leaves other ${...} in place. The caller adds scope,
    approval fields, permission, installation and times.
    """
    recipes = _load("recipes")
    if name not in recipes:
        raise InstallationBlocked(
            f"No reviewed click recipe for {name} ships yet. Its screen steps have not been recorded and checked.")
    for key in _IDS:
        if key in values:
            native_id(values[key])
    wanted = re.findall(r"\$\{([A-Za-z][A-Za-z0-9_]*)\}", json.dumps(recipes[name]))
    fill = {key: values.get(key, "${%s}" % key) for key in wanted}
    return _resolve(recipes[name], {**fill, "backend": _BACKEND})

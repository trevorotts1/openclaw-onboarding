"""Shipped setup records: the same for every install, with this install's values filled in.

The files in templates/ hold no id, account, host or credential. Values use the
existing $ATS. (compile time) and ${name} (filled here) substitutions. Nothing
here approves anything: the caller wraps each value in its own approved entry.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from .captured import _resolve
from .domain import _BACKEND
from .highlevel import native_id
from .journal import InstallationBlocked, digest
from .plan import https, identity, is_external
from .routes import supported_routes
from .skill44 import ASSIGNMENT, TRIGGER

# Open question (gap A): what a new workflow's two end steps must hold. Unit E6e
# replaces None with the settled step on this one line, after a live draft.
END_STEP = None
_UNSETTLED = "$ATS.END_STEPS_NOT_SETTLED"
_DOMAIN_IDS = ("funnelFolderId", "funnelId", "stepId", "pageId", "domainId")


def _load(name):
    return json.loads((Path(__file__).parent / "templates" / f"{name}.json").read_text())


def routes(scope, permission, installation, connection):
    """The 15 operation records for one installation's grant, already validated."""
    value = {**_load("routes"), "scope": scope, "permissionRevision": permission,
             "installationId": installation, "connectionRef": connection}
    return supported_routes(value, scope, permission)


def guard(plan):
    """Guard constants. The caller adds connectionRef, credentialSha256,
    competingResponder (the owner's statement) and evidenceRef."""
    return {**_load("workflow")["guardSettings"], "scope": identity(plan),
            "url": plan["guard"], "pilot": plan["pilot"]}


def workflow(plan):
    """The workflowCapture record for this plan: native agent or external responder."""
    value = _load("workflow")
    del value["guardSettings"]
    scope = identity(plan)
    nodes = value.pop("nodes")
    value.update(scope=scope, locationId=plan["locationId"], offer=plan["offer"], trigger=copy.deepcopy(TRIGGER))
    if is_external(plan):
        attributes = dict(nodes["guard"]["attributes"], connection="$ATS.CONNECTION_REF")
        value["nodes"] = {"guard": dict(nodes["guard"], attributes=attributes),
                          "end": {"type": "end", "attributes": {}}}
        value["terminalType"] = "end"
        return value
    end = END_STEP or {"type": "remove_from_workflow",
                       "attributes": {"type": "remove_from_workflow", "workflow_id": [_UNSETTLED]}}
    names = ("branch", "segment", "decisionCondition", "campaignCondition", "revisionCondition")
    fill = {f"{name}Id": str(uuid5(NAMESPACE_URL, digest([scope, name]))) for name in names}
    fill["prefix"] = plan["prefix"].rstrip("-").lower()
    value["nodes"] = _resolve({**nodes, "assignment": ASSIGNMENT,
                               "claimedEnd": end, "declinedEnd": end}, fill)
    value["terminalType"] = end["type"]
    return value


def require_settled(capture):
    """Say plainly why this capture cannot compile. Compile itself also refuses the placeholder."""
    if _UNSETTLED in json.dumps(capture):
        raise InstallationBlocked(
            "The workflow's two end steps are not settled yet, so no workflow can be built. "
            "This needs one live draft check (unit E6e), then a product update.")


def recipe(name, values):
    """One reviewed pageOperations value with this run's ids filled in.

    values: scope, appOrigin, url, funnelPath, funnelFolderId, funnelId, stepId, pageId,
    domainId, permissionRevision, installationId, approvalRef, evidenceRef, observedAt,
    inventoryReview (complete, redirectsClear, noReplacement, draftSafe, evidenceRef: what the
    run actually checked, never assumed); optional routeChecks and commandRevision.
    """
    recipes = _load("recipes")
    if name not in recipes:
        raise InstallationBlocked(
            f"No reviewed click recipe for {name} ships yet. Its screen steps have not been recorded and checked.")
    template = recipes[name]
    try:
        for key in _DOMAIN_IDS:
            native_id(values[key])
        if not all(values[key] for key in ("approvalRef", "evidenceRef")):
            raise InstallationBlocked("The domain recipe needs the saved approval and evidence references")
        url = https(values["url"])
        value = _resolve(template, {**values, "locationId": values["scope"]["locationId"],
                                    "host": url.hostname, "path": url.path, "backend": _BACKEND})
        value.update(scope=values["scope"], observedAt=values["observedAt"], approved=True)
        review = values["inventoryReview"]
        value["inventory"].update({key: review[key] for key in
                                   ("complete", "redirectsClear", "noReplacement", "draftSafe", "evidenceRef")})
    except KeyError as missing:
        raise InstallationBlocked(f"The {name} recipe is missing the value {missing.args[0]}") from None
    if "routeChecks" in values:
        value["routeChecks"] = values["routeChecks"]
    if values.get("commandRevision") is not None:
        # A later command may only read the domain back, never pick it again.
        value["commandRevision"] = values["commandRevision"]
        del value["mutation"]
    return value

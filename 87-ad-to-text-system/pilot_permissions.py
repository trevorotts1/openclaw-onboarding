"""Version an observed managed account permission set for one controlled pilot.

These records describe existing permissions, independent of campaign-specific
approval, native operation support, message consent and service activation.
"""
from __future__ import annotations

import time

from crm.highlevel import native_id
from owner_binding import require
from pilot_scope import digest

REQUIRED = frozenset({
    "workflows.base.readonly", "workflows.base.write", "workflows.write",
    "workflows.publish", "workflows.status.write", "conversation-ai.readonly",
    "conversation-ai.write", "conversations.readonly", "funnels.write",
})
FLAGS = {
    "workflowsEnabled": True, "workflowsReadOnly": False, "assignedDataOnly": False,
    "conversationsEnabled": True, "contactsEnabled": True, "funnelsEnabled": True,
    "mediaStorageEnabled": True,
}


def observed_permissions(owner, plan, account, location, principal, user):
    """Use a fresh /users/{current user} response and an independent location read."""
    require(owner["pilotOnly"] is True and account["pilotOnly"] is True and plan["enabled"] is False)
    require(len(owner["pilotContactIds"]) == len(owner["lines"]) == 1)
    require(owner["companyName"] == owner["locationName"] == account["locationName"] == location["name"])
    require(owner["locationId"] == account["locationId"] == native_id(location["id"]))
    require(native_id(principal) == user["id"] and user["email"].casefold() == owner["ownerSubject"].casefold())
    require(native_id(account["providerCompanyId"]) == location["companyId"] == user["companyId"])
    roles = user["roles"]
    require(roles["role"] == "admin" and isinstance(roles["locationIds"], list)
            and roles["locationIds"].count(location["id"]) == 1)
    require(all(user["permissions"].get(k) is v for k,v in FLAGS.items()))
    for key in ("scopes", "scopesAssignedToOnly"):
        require(isinstance(user[key], list) and all(isinstance(s, str) and s for s in user[key]))
    restricted = set(user["scopesAssignedToOnly"])
    require(REQUIRED <= set(user["scopes"]) and not REQUIRED.intersection(restricted))
    # Contact operations are excluded. Independently check the one controlled
    # contact with the scoped sub-account connection when a read is needed.
    return {
        "schema":"ats.managed-permissions.v1",
        "principalDigest":digest([principal, owner["ownerSubject"].casefold()]),
        "providerCompanyId":location["companyId"], "locationId":location["id"],
        "tenantId":plan["tenantId"], "installationId":plan["installationId"],
        "companyId":owner["companyId"], "workspaceId":owner["workspaceId"],
        "controlledScopeDigest":digest([owner["pilotContactIds"], owner["lines"]]),
        "role":roles["role"], "permissions":dict(FLAGS), "scopes":sorted(REQUIRED),
        "assignedOnly":sorted(restricted & {"contacts.readonly","contacts.write"}),
        "pilotOnly":True,
    }


def reconcile(owner, plan, account, location, principal, user, independent, contact, pilot):
    observed = observed_permissions(owner,plan,account,location,principal,user)
    stamp = independent.get("observedAt")
    require(type(stamp) is int and 0 <= time.time() - stamp <= 1800)
    require(independent["source"] == "managed account current user"
            and independent["matchedSessionUser"] is True and independent["locationInRoles"] is True
            and all(independent[k] == observed[k] for k in ("providerCompanyId","locationId","installationId")))
    require(REQUIRED - {"funnels.write"} <= set(independent["scopes"]))
    require(all(independent["permissions"][k] is FLAGS[k]
                for k in ("workflowsEnabled","workflowsReadOnly","conversationsEnabled")))
    require(contact["locationId"] == pilot["locationId"] == observed["locationId"]
            and owner["pilotContactIds"] == [contact["contactId"]] == [native_id(pilot["id"])])
    return {"schema":"ats.pilot-permission-observation.v1", "observed":observed,
            "permissionRevision":"managed-" + digest(observed),
            "crmWritesVerified":False, "releaseAuthorized":False, "messagingAuthorized":False}

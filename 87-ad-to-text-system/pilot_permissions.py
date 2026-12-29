"""Version an observed managed account permission set for one controlled pilot.

These records describe existing permissions, independent of campaign-specific
approval, native operation support, message consent and service activation.
"""
from __future__ import annotations

import time

from crm.highlevel import native_id
from pilot_scope import digest

# 2 hours: the sitting holds the Mac switch, two sign-ins, the build and three owner stops, and the bind cannot
# be redone. Cost: an owner CRM role change is noticed up to 2 hours late; key refresh still checks the user id.
PILOT_OBSERVATION_SECONDS = 2 * 60 * 60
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
# The exact top-level fields of ats.pilot-permissions-input.v1 (see PILOT_SCOPE.md).
INPUT_FIELDS = ("schema", "evidenceRef", "observedAt", "expiresAt",
                "location", "principal", "user", "independent", "pilot")


def need(ok, message):
    """Fail closed and name the evidence group that did not match."""
    if not ok:
        raise ValueError("Pilot permission evidence: " + message)


def observed_permissions(owner, plan, account, location, principal, user):
    """Use a fresh /users/{current user} response and an independent location read."""
    need(owner.get("pilotOnly") is True and account.get("pilotOnly") is True
         and plan.get("enabled") is False,
         "owner/account must be pilotOnly and the plan must be disabled")
    need(len(owner["pilotContactIds"]) == len(owner["lines"]) == 1,
         "exactly one controlled contact and one receiving line are required")
    need(owner["companyName"] == owner["locationName"] == account["locationName"] == location["name"],
         "owner, account and observed location display names differ")
    need(owner["locationId"] == account["locationId"] == native_id(location["id"]),
         "owner, account and observed location ids differ")
    need(native_id(principal) == user["id"]
         and user["email"].casefold() == owner["ownerSubject"].casefold(),
         "observed current user is not the ownerSubject for this principal")
    need(native_id(account["providerCompanyId"]) == location["companyId"] == user["companyId"],
         "provider company, location company and user company differ")
    roles = user["roles"]
    need(isinstance(roles, dict) and roles.get("role") == "admin"
         and isinstance(roles.get("locationIds"), list)
         and roles["locationIds"].count(location["id"]) == 1,
         "user must be admin with this location exactly once in roles.locationIds")
    need(isinstance(user.get("permissions"), dict)
         and all(user["permissions"].get(k) is v for k, v in FLAGS.items()),
         "account permission flags differ from the required exact set")
    for key in ("scopes", "scopesAssignedToOnly"):
        need(isinstance(user.get(key), list)
             and all(isinstance(s, str) and s for s in user[key]),
             f"user.{key} must be a list of non-empty strings")
    restricted = set(user["scopesAssignedToOnly"])
    need(REQUIRED <= set(user["scopes"]) and not REQUIRED.intersection(restricted),
         "a required scope is absent or is assigned-only")
    # Contact operations are excluded. Independently check the one controlled
    # contact with the scoped sub-account connection when a read is needed.
    return {
        "schema": "ats.managed-permissions.v1",
        "principalDigest": digest([principal, owner["ownerSubject"].casefold()]),
        "providerCompanyId": location["companyId"], "locationId": location["id"],
        "tenantId": plan["tenantId"], "installationId": plan["installationId"],
        "companyId": owner["companyId"], "workspaceId": owner["workspaceId"],
        "controlledScopeDigest": digest([owner["pilotContactIds"], owner["lines"]]),
        "role": roles["role"], "permissions": dict(FLAGS), "scopes": sorted(REQUIRED),
        "assignedOnly": sorted(restricted & {"contacts.readonly", "contacts.write"}),
        "pilotOnly": True,
    }


def reconcile(owner, plan, account, location, principal, user, independent, contact, pilot, now=None):
    """Check the current permission record against the independently observed user/location.

    ``now`` defaults to the current clock. The assembler supplies one frozen value so
    absent and expired evidence are classified against the same instant.
    """
    observed = observed_permissions(owner, plan, account, location, principal, user)
    now = time.time() if now is None else now
    stamp = independent.get("observedAt")
    need(type(stamp) is int and 0 <= now - stamp <= PILOT_OBSERVATION_SECONDS,
         "independent current-user observation must be an integer within 2 hours")
    need(independent.get("source") == "managed account current user"
         and independent.get("matchedSessionUser") is True
         and independent.get("locationInRoles") is True,
         "independent observation must be the matched managed account current user in a location role")
    for key in ("providerCompanyId", "locationId", "installationId"):
        need(independent.get(key) == observed[key],
             f"independent {key} differs from the observed account")
    need(REQUIRED - {"funnels.write"} <= set(independent.get("scopes", [])),
         "independent scopes lack a required scope (funnels.write may be excluded)")
    flags = independent.get("permissions")
    need(isinstance(flags, dict) and all(flags.get(k) is FLAGS[k]
         for k in ("workflowsEnabled", "workflowsReadOnly", "conversationsEnabled")),
         "independent permission flags differ from the required current values")
    need(contact["locationId"] == pilot["locationId"] == observed["locationId"]
         and owner["pilotContactIds"] == [contact["contactId"]] == [native_id(pilot["id"])],
         "controlled contact or location differs from the observed account")
    return {"schema": "ats.pilot-permission-observation.v1", "observed": observed,
            "permissionRevision": "managed-" + digest(observed),
            "crmWritesVerified": False, "releaseAuthorized": False, "messagingAuthorized": False}

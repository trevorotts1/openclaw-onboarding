"""Assemble non-authorizing pilot-grant evidence and the exact owner decision request.

Offline only: no provider call, no credential, no approval, no activation.  The
original checks stay authoritative: ``pilot_permissions.reconcile`` for the current
permission set, ``crm.routes.supported_routes`` for the method/schema contract and
``pilot_grant.compile_grant`` for the complete grant.  This module turns
operator-supplied observations into the exact records those checks consume and
reports absent vs expired evidence.

It never sets ``permitted``, ``reviewed``, ``approved``, ``consentConfirmed`` or
``restartEveryMatchingText``.  Those assertions must come from independently
recorded provider/owner evidence or the owner's own decision.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import os
import re
import sys
import time
from pathlib import Path

from crm.routes import ROUTES, operation_keys, supported_routes
from isolation import private
from owner_install import prepared_inputs, read_db
from pilot_permissions import FLAGS, INPUT_FIELDS, PILOT_OBSERVATION_SECONDS, REQUIRED, reconcile
from pilot_scope import checked_edge, digest, reference
from provision import read, save

MAX_AGE = 24 * 60 * 60
METHODS = ("v3", "managed")

REQUEST_SCHEMA = "ats.pilot-evidence-request.v1"
ROUTE_CAPTURE_SCHEMA = "ats.pilot-routes-capture.v1"
DECISION_CAPTURE_SCHEMA = "ats.pilot-owner-decision-capture.v1"
DECISION_REQUEST_SCHEMA = "ats.pilot-owner-decision-request.v1"
STATUS_SCHEMA = "ats.pilot-evidence-status.v1"
ASSEMBLY_SCHEMA = "ats.pilot-evidence-assembly.v1"

ROUTE_CAPTURE_FIELDS = ("schema", "reviewed", "evidenceRef", "observedAt", "expiresAt",
                       "connectionRef", "methods", "operations")
OPERATION_FIELDS = ("evidenceRef", "schemaRef", "permitted", "observedAt", "expiresAt")
DECISION_BOUND_FIELDS = ("ownerSubject", "installationId", "tenantId", "companyId",
                         "workspaceId", "locationId", "contactId", "receivingNumber",
                         "campaignId", "campaignRevision", "permissionRevision",
                         "routeEvidenceSha256")
DECISION_OWNER_FIELDS = ("approved", "consentConfirmed", "restartEveryMatchingText")
DECISION_REFERENCE_FIELDS = ("decisionRef", "consentRef")

# Field trees the original pilot_permissions checks read (for absent-field reporting).
PERMISSION_TREES = {
    "location": {"id": None, "name": None, "companyId": None},
    "user": {
        "id": None, "email": None, "companyId": None,
        "roles": {"role": None, "locationIds": None},
        "permissions": {key: None for key in FLAGS},
        "scopes": None, "scopesAssignedToOnly": None,
    },
    "independent": {
        "source": None, "observedAt": None, "matchedSessionUser": None,
        "locationInRoles": None, "scopes": None,
        "permissions": {"workflowsEnabled": None, "workflowsReadOnly": None,
                        "conversationsEnabled": None},
        "providerCompanyId": None, "locationId": None, "installationId": None,
    },
    "pilot": {"id": None, "locationId": None},
}


# ---------------------------------------------------------------------------
# Small state helpers: a gap is always {field, state, detail}.  State is one of
# current, absent, expired, invalid or blocked (a required human/independent
# assertion that is not true yet).
# ---------------------------------------------------------------------------

def _gap(field, state, detail=""):
    return {"field": field, "state": state, "detail": detail}


def _state(gaps):
    """One word for a group of gaps; absent and expired stay distinct."""
    if not gaps:
        return "current"
    states = {g["state"] for g in gaps}
    for name in ("absent", "expired", "invalid", "blocked"):
        if name in states:
            return name
    return "invalid"


def _missing(record, prefix, spec):
    """Walk a field tree and report the absent paths the original check needs."""
    if not isinstance(record, dict):
        return [_gap(prefix, "absent", "expected a JSON object")]
    gaps = []
    for key, below in spec.items():
        path = prefix + "." + key
        if key not in record:
            gaps.append(_gap(path, "absent", "required field is absent"))
        elif below is not None:
            gaps.extend(_missing(record[key], path, below))
    return gaps


def _field_paths(tree, prefix):
    """Flatten a PERMISSION_TREES-style nested key tree to dotted field paths."""
    paths = []
    for key, below in tree.items():
        path = prefix + "." + key
        paths.append(path)
        if below is not None:
            paths.extend(_field_paths(below, path))
    return paths


def timestamp_gap(record, field, now, max_age=MAX_AGE):
    """Classify a record's timestamps exactly as pilot_grant.fresh does.

    Returns None when current; otherwise one gap with state absent, expired or
    invalid.  ``record`` may be None or a partial object.
    """
    if record is None:
        return _gap(field, "absent", "evidence record is absent")
    if not isinstance(record, dict):
        return _gap(field, "invalid", "evidence record must be a JSON object")
    missing = [key for key in ("observedAt", "expiresAt") if key not in record]
    if missing:
        return _gap(field, "absent", "missing " + " and ".join(missing))
    observed, expires = record["observedAt"], record["expiresAt"]
    if type(observed) is not int or type(expires) is not int:
        return _gap(field, "invalid", "observedAt and expiresAt must be Unix-second integers")
    if observed > now:
        return _gap(field, "invalid", "observedAt is in the future")
    if now >= expires:
        return _gap(field, "expired", f"expiresAt {expires} has passed")
    if now - observed > max_age:
        return _gap(field, "expired", f"observedAt is {now - observed}s old; limit is {max_age}s")
    if expires - observed > max_age:
        return _gap(field, "invalid", f"lifetime {expires - observed}s exceeds {max_age}s")
    return None


# ---------------------------------------------------------------------------
# Permission evidence (ats.pilot-permissions-input.v1)
# ---------------------------------------------------------------------------

def permission_status(owner, plan, account, contact, permission, now):
    """Validate the current permission evidence through the original reconcile()."""
    if permission is None:
        return {"state": "absent", "gaps": [_gap("permission", "absent", "permission evidence is absent")],
                "permissionRevision": None, "observedAt": None, "expiresAt": None}
    if not isinstance(permission, dict):
        return {"state": "invalid", "gaps": [_gap("permission", "invalid", "permission evidence must be a JSON object")],
                "permissionRevision": None, "observedAt": None, "expiresAt": None}
    gaps = []
    for key in INPUT_FIELDS:
        if key not in permission:
            gaps.append(_gap("permission." + key, "absent", "required field is absent"))
    if "schema" in permission and permission.get("schema") != "ats.pilot-permissions-input.v1":
        gaps.append(_gap("permission.schema", "invalid", "expected ats.pilot-permissions-input.v1"))
    if "evidenceRef" in permission:
        try:
            reference(permission["evidenceRef"])
        except Exception:
            gaps.append(_gap("permission.evidenceRef", "invalid",
                             "evidenceRef must be printable nonempty text of at most 512 characters"))
    tg = timestamp_gap(permission, "permission", now)
    if tg is not None:
        gaps.append(tg)
    for key, spec in PERMISSION_TREES.items():
        if key in permission:
            gaps.extend(_missing(permission[key], "permission." + key, spec))
    if "principal" in permission and not (isinstance(permission["principal"], str) and permission["principal"]):
        gaps.append(_gap("permission.principal", "invalid", "principal must be the current user id string"))
    independent = permission.get("independent")
    if isinstance(independent, dict):
        stamp = independent.get("observedAt")
        if type(stamp) is int:
            if stamp > now:
                gaps.append(_gap("permission.independent.observedAt", "invalid", "observation is in the future"))
            elif now - stamp > PILOT_OBSERVATION_SECONDS:
                gaps.append(_gap("permission.independent.observedAt", "expired",
                                 f"independent observation is {now - stamp}s old; limit is {PILOT_OBSERVATION_SECONDS}s"))
    revision = None
    if not gaps:
        try:
            receipt = reconcile(owner, plan, account, permission["location"], permission["principal"],
                                permission["user"], permission["independent"], contact, permission["pilot"],
                                now=now)
            revision = receipt["permissionRevision"]
            if re.fullmatch(r"managed-[a-f0-9]{64}", revision) is None:
                gaps.append(_gap("permission.permissionRevision", "invalid", "derived revision is malformed"))
                revision = None
        except Exception as exc:
            gaps.append(_gap("permission.reconcile", "invalid",
                             f"original permission check refused: {type(exc).__name__}: {exc}"))
    return {"state": _state(gaps), "gaps": gaps, "permissionRevision": revision,
            "observedAt": permission.get("observedAt"), "expiresAt": permission.get("expiresAt")}


# ---------------------------------------------------------------------------
# Route/schema evidence (ats.pilot-routes-capture.v1 -> ats.pilot-routes-evidence.v1)
# ---------------------------------------------------------------------------

def route_status(capture, *, scope, installation_id, permission_revision, now):
    """Check all 15 scoped operation records and build the routes evidence record."""
    base = {"state": "absent", "gaps": [], "operations": {}, "routesEvidence": None}
    if capture is None:
        base["gaps"] = [_gap("routes", "absent", "route evidence capture is absent")]
        return base
    if not isinstance(capture, dict):
        base["state"] = "invalid"
        base["gaps"] = [_gap("routes", "invalid", "route evidence capture must be a JSON object")]
        return base
    gaps = []
    for key in ROUTE_CAPTURE_FIELDS:
        if key not in capture:
            gaps.append(_gap("routes." + key, "absent", "required field is absent"))
    if "schema" in capture and capture.get("schema") != ROUTE_CAPTURE_SCHEMA:
        gaps.append(_gap("routes.schema", "invalid", "expected ats.pilot-routes-capture.v1"))
    if "reviewed" in capture and capture["reviewed"] is not True:
        gaps.append(_gap("routes.reviewed", "blocked",
                         "only an independent reviewer may set reviewed true"))
    for key in ("evidenceRef", "connectionRef"):
        if key in capture:
            try:
                reference(capture[key])
            except Exception:
                gaps.append(_gap("routes." + key, "invalid",
                                 "must be printable nonempty text of at most 512 characters"))
    tg = timestamp_gap(capture, "routes", now)
    if tg is not None:
        gaps.append(tg)
    methods = capture.get("methods")
    if "methods" in capture:
        if not isinstance(methods, dict):
            gaps.append(_gap("routes.methods", "invalid", "methods must be an object"))
            methods = {}
        else:
            for field in ROUTES:
                if field not in methods:
                    gaps.append(_gap("routes.methods." + field, "absent", "method field is absent"))
                elif methods[field] not in METHODS:
                    gaps.append(_gap("routes.methods." + field, "invalid", "must be exactly v3 or managed"))
            for name in sorted(set(methods) - set(ROUTES)):
                gaps.append(_gap("routes.methods." + name, "invalid", "unknown method field"))
    else:
        methods = {}
    operations = capture.get("operations")
    if "operations" in capture and not isinstance(operations, dict):
        gaps.append(_gap("routes.operations", "invalid", "operations must be an object"))
    if not isinstance(operations, dict):
        operations = {}
    states = {}
    for key in operation_keys():
        sub = []
        rec = operations.get(key)
        if rec is None:
            sub.append(_gap("routes.operations." + key, "absent", "operation record is absent"))
        elif not isinstance(rec, dict):
            sub.append(_gap("routes.operations." + key, "invalid", "operation record must be an object"))
        else:
            for field in OPERATION_FIELDS:
                if field not in rec:
                    sub.append(_gap(f"routes.operations.{key}.{field}", "absent", "required field is absent"))
            for name in ("evidenceRef", "schemaRef"):
                if name in rec:
                    try:
                        reference(rec[name])
                    except Exception:
                        sub.append(_gap(f"routes.operations.{key}.{name}", "invalid",
                                        "must be printable nonempty text of at most 512 characters"))
            if "permitted" in rec and rec["permitted"] is not True:
                sub.append(_gap(f"routes.operations.{key}.permitted", "blocked",
                                "current provider entitlement is not established for this operation"))
            if all(field in rec for field in OPERATION_FIELDS):
                otg = timestamp_gap(rec, f"routes.operations.{key}", now)
                if otg is not None:
                    sub.append(otg)
        gaps.extend(sub)
        states[key] = _state(sub)
    for name in sorted(set(operations) - set(operation_keys())):
        gaps.append(_gap("routes.operations." + name, "invalid",
                         "unexpected operation record outside the 15 scoped operations"))
    if "workflowDriver" in capture and (capture["workflowDriver"] != "skill44-draft"
                                        or methods.get("workflowApi") != "managed"):
        gaps.append(_gap("routes.workflowDriver", "invalid",
                         "workflowDriver is allowed only as skill44-draft with workflowApi managed"))
    preconditions = []
    if (scope is None or permission_revision is None
            or not isinstance(installation_id, str) or not installation_id):
        preconditions.append(_gap("routes.precondition", "blocked",
                                  "permissionRevision and the exact campaign scope are not established yet"))
    gaps.extend(preconditions)
    evidence = None
    if not gaps:
        records = {}
        for key in operation_keys():
            family = key.split(".", 1)[0]
            rec = operations[key]
            records[key] = {"method": methods[family], "evidenceRef": rec["evidenceRef"],
                            "schemaRef": rec["schemaRef"], "permitted": rec["permitted"],
                            "observedAt": rec["observedAt"], "expiresAt": rec["expiresAt"]}
        routes = {"scope": scope, "permissionRevision": permission_revision,
                  "installationId": installation_id, "connectionRef": capture["connectionRef"],
                  **{field: methods[field] for field in ROUTES}, "operations": records}
        if "workflowDriver" in capture:
            routes["workflowDriver"] = capture["workflowDriver"]
        evidence = {"schema": "ats.pilot-routes-evidence.v1", "reviewed": capture["reviewed"],
                    "evidenceRef": capture["evidenceRef"], "observedAt": capture["observedAt"],
                    "expiresAt": capture["expiresAt"], "routes": routes}
        try:
            supported_routes(routes, scope, permission_revision)
        except Exception as exc:
            gaps.append(_gap("routes.supportedRoutes", "invalid",
                             f"original route/schema check refused: {type(exc).__name__}: {exc}"))
            evidence = None
    return {"state": _state(gaps), "gaps": gaps, "operations": states, "routesEvidence": evidence}


# ---------------------------------------------------------------------------
# Exact owner decision (ats.pilot-owner-decision.v1) and its request
# ---------------------------------------------------------------------------

def bind_decision(owner, plan, campaign, revision, route_sha):
    """Exact bound values for this one pilot decision.  No approval yet."""
    return {"ownerSubject": owner["ownerSubject"],
            "installationId": plan["installationId"],
            "tenantId": plan["tenantId"],
            "companyId": owner["companyId"],
            "workspaceId": owner["workspaceId"],
            "locationId": owner["locationId"],
            "contactId": owner["pilotContactIds"][0],
            "receivingNumber": owner["lines"][0],
            "campaignId": campaign["campaignId"],
            "campaignRevision": campaign["revision"],
            "permissionRevision": revision,
            "routeEvidenceSha256": route_sha}


def decision_status(capture, bound, now):
    """Check the owner decision capture and build ats.pilot-owner-decision.v1."""
    if capture is None:
        return {"state": "absent", "gaps": [_gap("decision", "absent", "owner decision capture is absent")],
                "decision": None}
    if not isinstance(capture, dict):
        return {"state": "invalid", "gaps": [_gap("decision", "invalid", "decision capture must be a JSON object")],
                "decision": None}
    gaps = []
    if capture.get("schema") not in (DECISION_CAPTURE_SCHEMA, "ats.pilot-owner-decision.v1"):
        gaps.append(_gap("decision.schema", "invalid",
                         "expected ats.pilot-owner-decision-capture.v1"))
    for key in DECISION_OWNER_FIELDS:
        if key not in capture:
            gaps.append(_gap("decision." + key, "absent", "owner decision field is absent"))
        elif capture[key] is not True:
            gaps.append(_gap("decision." + key, "blocked",
                             "the owner must explicitly confirm this; only JSON true is accepted"))
    for key in DECISION_REFERENCE_FIELDS:
        if key not in capture:
            gaps.append(_gap("decision." + key, "absent", "owner decision reference is absent"))
        else:
            try:
                reference(capture[key])
            except Exception:
                gaps.append(_gap("decision." + key, "invalid",
                                 "must be printable nonempty text of at most 512 characters"))
    tg = timestamp_gap(capture, "decision", now)
    if tg is not None:
        gaps.append(tg)
    if "pilotOnly" in capture and capture["pilotOnly"] is not True:
        gaps.append(_gap("decision.pilotOnly", "blocked", "pilotOnly must be true for this pilot decision"))
    if bound is not None:
        for key in DECISION_BOUND_FIELDS:
            if key not in capture:
                gaps.append(_gap("decision." + key, "absent",
                                 "bound echo is required; copy it from decisionRequest.bound"))
            elif capture[key] != bound[key]:
                gaps.append(_gap("decision." + key, "invalid",
                                 "does not match the exact bound pilot scope or evidence digest"))
    else:
        gaps.append(_gap("decision.precondition", "blocked",
                         "permissionRevision and routeEvidenceSha256 are not established yet"))
    decision = None
    if not gaps:
        decision = {"schema": "ats.pilot-owner-decision.v1", "pilotOnly": True,
                    **{key: bound[key] for key in DECISION_BOUND_FIELDS},
                    "approved": capture["approved"],
                    "consentConfirmed": capture["consentConfirmed"],
                    "restartEveryMatchingText": capture["restartEveryMatchingText"],
                    "decisionRef": capture["decisionRef"], "consentRef": capture["consentRef"],
                    "observedAt": capture["observedAt"], "expiresAt": capture["expiresAt"]}
    return {"state": _state(gaps), "gaps": gaps, "decision": decision}


def evidence_expiry_cap(permission, route_evidence):
    """Shortest evidence expiry, exactly as compile_grant would cap the grant."""
    values = [permission["expiresAt"],
              permission["independent"]["observedAt"] + PILOT_OBSERVATION_SECONDS,
              route_evidence["expiresAt"]]
    values += [row["expiresAt"] for row in route_evidence["routes"]["operations"].values()]
    return min(values)


def decision_request(bound, latest_expires_at, now):
    """Exact, bound request for the owner's separate decision.  It is not an approval."""
    template = {"schema": DECISION_CAPTURE_SCHEMA, **bound,
                "approved": None, "consentConfirmed": None, "restartEveryMatchingText": None,
                "decisionRef": None, "consentRef": None,
                "observedAt": None, "expiresAt": None}
    return {
        "schema": DECISION_REQUEST_SCHEMA,
        "status": "awaiting-owner-decision",
        "generatedAt": now,
        "bound": bound,
        "latestExpiresAt": latest_expires_at,
        "requiredOwnerDecision": [
            "approved: JSON true only after the owner approved this exact pilot decision",
            "consentConfirmed: JSON true only when the controlled contact consent was confirmed",
            "restartEveryMatchingText: JSON true only after the owner accepted a fresh start for each matching text",
            "decisionRef: reference to separately retained owner decision evidence",
            "consentRef: reference to separately retained consent evidence",
            "observedAt: Unix seconds when the owner's decision was observed",
            "expiresAt: Unix seconds; after now, no later than latestExpiresAt and observedAt+86400",
        ],
        "noAutomatedApproval": True,
        "decisionCaptureTemplate": template,
    }


def grant_access_handoff(owner_folder, review_directory):
    """Describe the exact grant -> access pointer handoff.  Writes nothing."""
    review = str(review_directory)
    return {
        "schema": "ats.pilot-grant-access-handoff.v1",
        "reviewDirectory": review,
        "reviewDirectoryMustBeOutsideOwnerFolder": True,
        "pointerFile": str(Path(owner_folder) / "pilot-grant-path.json"),
        "pointerExactContent": {"directory": review},
        "pointerFormat": "exactly {\"directory\":\"<absolute review directory>\"} (pilot_scope.md: 'For this reviewed single-contact restart path')",
        "pilotServicesReplacement": (
            "After independent review and while the pilot stays disabled: preserve a private "
            "read-only copy of the setup pair (pilot-scope.json, pilot-services.json) and its "
            "receipts, then put the reviewed pilot-services.json from the review directory "
            "into the owner evidence folder through the documented controlled setup "
            "replacement procedure (PILOT_SCOPE.md#replacing-the-setup-scope). Keep the old "
            "pair archived, stop on identity drift or pending writes, and never edit a "
            "permissionRevision inside an existing credential."),
        "safety": "Separate reviewed handoff only; keeps the pilot disabled and does not release, publish or send.",
        "crossLink": "onb/PILOT_SCOPE.md#replacing-the-setup-scope ; onb/PILOT_SCOPE.md 'For this reviewed single-contact restart path'",
        "then": "run the access owner_service_access.py --resolve (and --readiness) path against the pointer",
    }


# ---------------------------------------------------------------------------
# Evaluation report (absent / expired / invalid) and capture request
# ---------------------------------------------------------------------------

def _dedupe(gaps):
    seen, out = set(), []
    for item in gaps:
        key = (item["field"], item["state"], item["detail"])
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _details(gaps, state):
    """Field + detail objects for one state (expired includes its age/boundary)."""
    return [{"field": g["field"], "detail": g["detail"]}
            for g in sorted(gaps, key=lambda item: (item["field"], item["detail"]))
            if g["state"] == state]


def evaluate(owner, plan, account, contact, setup, campaign, campaign_gaps,
             permission, route_capture, decision_capture, *, read_gaps=(), now=None):
    """Classify all evidence.  Never raises for absent or expired inputs."""
    now = int(time.time()) if now is None else now
    gaps = list(campaign_gaps or [])
    read_by_root = {}
    for item in read_gaps:
        read_by_root.setdefault(item["field"].split(".")[0], item)

    if "permission" in read_by_root:
        item = read_by_root["permission"]
        permission_result = {"state": item["state"], "gaps": [item], "permissionRevision": None,
                             "observedAt": None, "expiresAt": None}
    else:
        permission_result = permission_status(owner, plan, account, contact, permission, now)
    gaps.extend(permission_result["gaps"])
    revision = permission_result["permissionRevision"]

    scope = None
    if campaign is not None and revision is not None:
        scope = {"companyId": owner["companyId"], "workspaceId": owner["workspaceId"],
                 "locationId": owner["locationId"], "campaignId": campaign["campaignId"],
                 "revision": campaign["revision"]}

    if "routes" in read_by_root:
        item = read_by_root["routes"]
        route_result = {"state": item["state"], "gaps": [item], "operations": {}, "routesEvidence": None}
    else:
        route_result = route_status(route_capture, scope=scope,
                                    installation_id=(plan.get("installationId") if scope else None),
                                    permission_revision=revision, now=now)
    gaps.extend(route_result["gaps"])
    route_evidence = route_result["routesEvidence"]
    route_sha = digest(route_evidence) if route_evidence is not None else None

    bound = None
    if scope is not None and revision is not None and route_sha is not None:
        bound = bind_decision(owner, plan, campaign, revision, route_sha)

    if "decision" in read_by_root:
        item = read_by_root["decision"]
        decision_result = {"state": item["state"], "gaps": [item], "decision": None}
    else:
        decision_result = decision_status(decision_capture, bound, now)
    gaps.extend(decision_result["gaps"])
    gaps = _dedupe(gaps)

    grant = None
    if not gaps:
        try:
            from pilot_grant import compile_grant
            grant, _services = compile_grant(owner, plan, account, contact, setup, permission,
                                             route_evidence, decision_result["decision"], now=now)
        except Exception as exc:
            gaps.append(_gap("grant", "invalid",
                             f"original compile_grant refused: {type(exc).__name__}: {exc}"))
            gaps = _dedupe(gaps)

    request = None
    if (campaign is not None and revision is not None and route_evidence is not None
            and not [g for g in gaps if g["field"].startswith(("permission", "routes"))]):
        request = decision_request(bound, min(evidence_expiry_cap(permission, route_evidence),
                                             now + MAX_AGE), now)

    report = {
        "schema": STATUS_SCHEMA,
        "evaluatedAt": now,
        "state": "ready-for-review" if not gaps else "blocked",
        "absent": _details(gaps, "absent"),
        "expired": _details(gaps, "expired"),
        "invalid": _details(gaps, "invalid"),
        "blocked": _details(gaps, "blocked"),
        "checks": {
            "permission": {"state": permission_result["state"]},
            "routes": {"state": route_result["state"], "operations": route_result["operations"]},
            "ownerDecision": {"state": decision_result["state"]},
            "campaign": campaign,
        },
        "permissionRevision": revision,
        "routeEvidenceSha256": route_sha,
        "decisionRequest": request,
        "grant": ({"expiresAt": grant["expiresAt"], "sha256": digest(grant)} if grant else None),
    }
    artifacts = {"permission": permission, "routesEvidence": route_evidence,
                 "decision": decision_result["decision"], "grant": grant,
                 "scope": scope, "permissionRevision": revision,
                 "routeEvidenceSha256": route_sha}
    return report, artifacts


def capture_request(owner, plan, account, contact, campaign, now):
    """The complete operator capture request for this frozen pilot scope."""
    scope = {"tenantId": plan["tenantId"], "installationId": plan["installationId"],
             "companyId": owner["companyId"], "workspaceId": owner["workspaceId"],
             "locationId": owner["locationId"], "ownerSubject": owner["ownerSubject"],
             "contactId": owner["pilotContactIds"][0], "receivingNumber": owner["lines"][0],
             "campaignId": (campaign or {}).get("campaignId"),
             "revision": (campaign or {}).get("revision")}
    bound = {"ownerSubject": owner["ownerSubject"],
             "installationId": plan["installationId"], "tenantId": plan["tenantId"],
             "companyId": owner["companyId"], "workspaceId": owner["workspaceId"],
             "locationId": owner["locationId"], "contactId": owner["pilotContactIds"][0],
             "receivingNumber": owner["lines"][0],
             "campaignId": (campaign or {}).get("campaignId"),
             "campaignRevision": (campaign or {}).get("revision")}
    permission_tree = {"schema": None, "evidenceRef": None, "observedAt": None,
                       "expiresAt": None, "principal": None, **PERMISSION_TREES}
    permission_paths = _field_paths(permission_tree, "permission")
    return {
        "schema": REQUEST_SCHEMA,
        "generatedAt": now,
        "authority": "NONE. A capture request; not a grant, consent, approval or release.",
        "scope": scope,
        "freshness": {"maxAgeSeconds": MAX_AGE, "independentMaxAgeSeconds": PILOT_OBSERVATION_SECONDS,
                      "rule": "observedAt/expiresAt are Unix seconds; now < expiresAt, now - observedAt <= maxAge, expiresAt - observedAt <= maxAge"},
        "permission": {
            "file": "permissions.json", "schema": "ats.pilot-permissions-input.v1",
            "topLevelFields": list(INPUT_FIELDS),
            "requiredFieldTree": permission_tree,
            "requiredFieldPaths": permission_paths,
            "requiredScopes": sorted(REQUIRED),
            "requiredFlags": FLAGS,
            "independentFlags": {"workflowsEnabled": True, "workflowsReadOnly": False, "conversationsEnabled": True},
            "requiredIndependentBooleans": ["matchedSessionUser", "locationInRoles"],
            "requiredIndependentArrays": ["scopes"],
            "requiredIndependentPermissionKeys": ["workflowsEnabled", "workflowsReadOnly", "conversationsEnabled"],
            "requiredIndependentScopes": sorted(REQUIRED - {"funnels.write"}),
            "independentMustMatch": ["providerCompanyId", "locationId", "installationId"],
            "independentSource": "managed account current user",
            "independentObservedAtMaxAgeSeconds": PILOT_OBSERVATION_SECONDS,
            "mustMatchBound": {"location.id": owner["locationId"], "location.companyId": account["providerCompanyId"],
                               "location.name": owner["locationName"], "user.companyId": account["providerCompanyId"],
                               "user.roles.role": "admin", "user.email": owner["ownerSubject"],
                               "user.scopes": "superset of requiredScopes",
                               "user.scopesAssignedToOnly": "must not intersect requiredScopes",
                               "pilot.id": contact["contactId"], "pilot.locationId": owner["locationId"]},
            "readFrom": ["GET /users/{current user} (v3) - user id, email, companyId, roles, permissions, scopes, scopesAssignedToOnly",
                         "GET /locations/{locationId} (v3) - location id, name, companyId",
                         "independent confirmation of the same current managed user and location role"],
        },
        "routes": {
            "file": "routes-capture.json", "schema": ROUTE_CAPTURE_SCHEMA,
            "topLevelFields": list(ROUTE_CAPTURE_FIELDS),
            "allowedMethods": list(METHODS),
            "methodFamilies": {name: {"operations": list(names), "allowedMethods": list(METHODS)}
                               for name, names in ROUTES.items()},
            "operationKeys": list(operation_keys()),
            "operationFields": list(OPERATION_FIELDS),
            "workflowDriverRule": "optional workflowDriver is only allowed as skill44-draft when workflowApi is managed",
            "reviewedRule": "reviewed: true only after an independent reviewer checked this exact evidence",
            "permittedRule": "permitted: true only for an operation with current, actual provider entitlement; absent entitlement stays blocked",
            "lifecycleSeconds": MAX_AGE,
        },
        "ownerDecision": {
            "schema": DECISION_CAPTURE_SCHEMA,
            "requiredExplicitBooleans": list(DECISION_OWNER_FIELDS),
            "requiredReferences": list(DECISION_REFERENCE_FIELDS),
            "requiredTimestamps": ["observedAt", "expiresAt"],
            "bound": bound,
            "derivedAfterEvidence": ["permissionRevision", "routeEvidenceSha256"],
            "rule": "Only the owner's own decision may set these; never infer from a draft or a request.",
        },
        "next": ["python3 -B pilot_evidence.py status OWNER --domain-observation OBSERVATION --permissions P --routes R (emits the exact decisionRequest)",
                 "python3 -B pilot_evidence.py assemble OWNER --domain-observation OBSERVATION --permissions P --routes R --decision D --out-dir NEW_INPUT_DIR --stage NEW_REVIEW_DIR"],
    }


# ---------------------------------------------------------------------------
# Frozen owner context, board campaign selection and CLI plumbing
# ---------------------------------------------------------------------------

def campaign_status(database, owner, campaign_id=None):
    """Find the one existing Draft campaign for this owner, never invent one."""
    try:
        with closing(read_db(database)) as db:
            rows = db.execute(
                "SELECT id, revision, status FROM ats_campaign WHERE company=? AND workspace=? AND location=? ORDER BY updated DESC, id",
                (owner["companyId"], owner["workspaceId"], owner["locationId"])).fetchall()
    except Exception as exc:
        return None, [_gap("campaign", "invalid", f"isolated board campaign read failed: {type(exc).__name__}")]
    if campaign_id is not None:
        matches = [row for row in rows if row[0] == campaign_id]
        if not matches:
            return None, [_gap("campaignId", "absent", "no ats_campaign row with that id for this owner")]
        row = matches[0]
        if row[2] != "Draft":
            return None, [_gap("campaignId", "blocked", f"campaign status is {row[2]!r}, not Draft")]
    else:
        drafts = [row for row in rows if row[2] == "Draft"]
        if not drafts:
            return None, [_gap("campaign", "absent", "no Draft ats_campaign exists for this owner")]
        if len(drafts) > 1:
            names = ", ".join(f"{row[0]}@r{row[1]}" for row in drafts)
            return None, [_gap("campaign", "blocked",
                               "multiple Draft campaigns exist; pass --campaign-id. Candidates: " + names)]
        row = drafts[0]
    id_, revision, status = row[0], row[1], row[2]
    if not isinstance(id_, str) or re.fullmatch(r"[a-f0-9-]{36}", id_) is None:
        return None, [_gap("campaignId", "invalid", "campaign id does not match the exact compiler pattern")]
    if type(revision) is not int or revision < 1:
        return None, [_gap("campaignRevision", "invalid", "campaign revision must be a positive integer")]
    return {"campaignId": id_, "revision": revision}, []


def _load_context(owner_folder, observation_path):
    folder = private(Path(owner_folder), True)
    board = private(folder / "isolated-owner", True)
    inputs, marker, database = prepared_inputs(folder, board)
    plan, owner, *_ = inputs
    account = read(folder.parent / "account.json")
    contact = read(folder.parent / "contact-ref.json")
    setup = read(folder / "pilot-scope.json")
    read(folder / "pilot-services.json")
    checked_edge(folder, Path(observation_path))
    return {"folder": folder, "board": board, "database": database, "plan": plan,
            "owner": owner, "account": account, "contact": contact, "setup": setup}


def _read_evidence(path, label):
    """Read one optional private evidence file.  Return (value, gap-or-None)."""
    if path is None:
        return None, None
    try:
        return read(Path(path)), None
    except FileNotFoundError:
        return None, _gap(label, "absent", "evidence file does not exist")
    except Exception as exc:
        return None, _gap(label, "invalid", f"evidence file is unusable: {type(exc).__name__}: {exc}")


def _emit(record, out_path=None):
    if out_path is None:
        print(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2))
        return
    target = Path(out_path)
    if target.exists():
        raise ValueError("refusing to overwrite an existing output file")
    save(target, record)
    print(json.dumps({"saved": True, "schema": record.get("schema")}, separators=(",", ":")))


def _run_stream(owner_folder, observation_path, campaign_id, now, paths):
    """Shared status/assemble evaluation."""
    ctx = _load_context(owner_folder, observation_path)
    campaign, campaign_gaps = campaign_status(ctx["database"], ctx["owner"], campaign_id)
    permission, p_gap = _read_evidence(paths.get("permission"), "permission")
    route_capture, r_gap = _read_evidence(paths.get("routes"), "routes")
    decision_capture, d_gap = _read_evidence(paths.get("decision"), "decision")
    read_gaps = [g for g in (p_gap, r_gap, d_gap) if g is not None]
    report, artifacts = evaluate(ctx["owner"], ctx["plan"], ctx["account"], ctx["contact"],
                                ctx["setup"], campaign, campaign_gaps, permission,
                                route_capture, decision_capture, read_gaps=read_gaps, now=now)
    return report, artifacts, ctx, campaign


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    req = sub.add_parser("request", help="emit the complete operator capture request")
    req.add_argument("owner", type=Path)
    req.add_argument("--domain-observation", type=Path, required=True)
    req.add_argument("--campaign-id")
    req.add_argument("--out", type=Path)

    st = sub.add_parser("status", help="report absent vs expired evidence and the exact owner decision request")
    st.add_argument("owner", type=Path)
    st.add_argument("--domain-observation", type=Path, required=True)
    st.add_argument("--permissions", type=Path)
    st.add_argument("--routes", type=Path)
    st.add_argument("--decision", type=Path)
    st.add_argument("--campaign-id")
    st.add_argument("--out", type=Path)

    asm = sub.add_parser("assemble", help="build the three grant inputs and optionally stage the candidate")
    asm.add_argument("owner", type=Path)
    asm.add_argument("--domain-observation", type=Path, required=True)
    asm.add_argument("--permissions", type=Path, required=True)
    asm.add_argument("--routes", type=Path, required=True)
    asm.add_argument("--decision", type=Path, required=True)
    asm.add_argument("--out-dir", type=Path, required=True)
    asm.add_argument("--stage", type=Path)
    asm.add_argument("--campaign-id")

    args = parser.parse_args(argv)
    # Operator CLI always uses the wall clock.  Deterministic tests call the
    # functions above with an explicit now= argument instead of overriding it here.
    try:
        if args.command == "request":
            now = int(time.time())
            ctx = _load_context(args.owner, args.domain_observation)
            campaign, campaign_gaps = campaign_status(ctx["database"], ctx["owner"], args.campaign_id)
            record = capture_request(ctx["owner"], ctx["plan"], ctx["account"], ctx["contact"], campaign, now)
            if campaign_gaps:
                record["campaignGaps"] = campaign_gaps
            _emit(record, args.out)
            return 0 if campaign is not None else 2

        if args.command == "status":
            now = int(time.time())
            report, artifacts, ctx, campaign = _run_stream(
                args.owner, args.domain_observation, args.campaign_id, now,
                {"permission": args.permissions, "routes": args.routes, "decision": args.decision})
            _emit(report, args.out)
            return 0 if report["state"] == "ready-for-review" else 2

        # assemble
        now = int(time.time())
        report, artifacts, ctx, campaign = _run_stream(
            args.owner, args.domain_observation, args.campaign_id, now,
            {"permission": args.permissions, "routes": args.routes, "decision": args.decision})
        if report["state"] != "ready-for-review":
            _emit(report)
            return 2
        out = Path(args.out_dir)
        private(out.parent, True)
        if out.exists():
            raise ValueError("out-dir must be a new private directory")
        out.mkdir(mode=0o700)
        private(out, True)
        permission_path = out / "permissions.json"
        routes_path = out / "routes.json"
        decision_path = out / "decision.json"
        save(permission_path, artifacts["permission"])
        save(routes_path, artifacts["routesEvidence"])
        save(decision_path, artifacts["decision"])
        staged = None
        if args.stage is not None:
            from pilot_grant import stage as stage_grant
            staged_grant = stage_grant(Path(args.owner), Path(args.domain_observation),
                                      permission_path, routes_path, decision_path, Path(args.stage))
            if digest(staged_grant) != digest(artifacts["grant"]):
                raise ValueError("staged grant differs from the assembled grant")
            staged = str(args.stage)
        review_directory = staged if staged else "<absolute NEW_REVIEW_DIRECTORY>"
        handoff = grant_access_handoff(args.owner, review_directory)
        result = {
            "schema": ASSEMBLY_SCHEMA,
            "state": "assembled",
            "outDir": str(out),
            "permissionRevision": artifacts["permissionRevision"],
            "routeEvidenceSha256": artifacts["routeEvidenceSha256"],
            "grantSha256": digest(artifacts["grant"]),
            "grantExpiresAt": artifacts["grant"]["expiresAt"],
            "staged": staged,
            "nextCommand": {
                "stage": (None if staged else [
                    "python3", "-B", "pilot_grant.py", str(args.owner), str(args.domain_observation),
                    str(permission_path), str(routes_path), str(decision_path), "NEW_REVIEW_DIRECTORY"]),
                "staged": staged,
                "grantAccessHandoff": handoff,
            },
            "grantAccessHandoff": handoff,
            "note": "Disabled candidate only: enabled, releaseAuthorized and messagingAuthorized are false.",
        }
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"schema": STATUS_SCHEMA, "state": "blocked",
                          "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())

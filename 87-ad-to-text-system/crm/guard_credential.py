"""Fail-closed validation of a redacted, UI-saved native guard credential readback.

HighLevel's Custom Webhook "secure credential management" lets an operator pick an existing
location-scoped key by name under Authorization. The workflow-definition JSON field that
serialises that reference is not documented, so Skill 87 must not write an undocumented field
or embed a literal secret. This module consumes a REDACTED saved-setting readback (the actual
saved draft shape: templates[] with one custom_webhook, plus optional triggers[]) and reports
whether a named credential reference was saved without changing any graph filter.

No I/O. No credential values in the report (candidate reference values are reported only by
their leaf path and sha256 digest). Any ambiguity fails closed ("invalid").
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import urllib.parse

from .journal import InstallationBlocked

SCHEMA = "ats.workflow.guard-credential-readback.v1"
GUARD_TYPE = "custom_webhook"
NONE_AUTHORIZATION = {"type": "NONE", "data": None}
_UNBOUND = "__ats_unbound_authorization__"
_VOLATILE = ("version", "updatedAt", "updatedBy", "dataVersion")


def _canon(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _templates(doc):
    if isinstance(doc, dict):
        if isinstance(doc.get("templates"), list):
            return doc["templates"]
        workflow = doc.get("workflowData")
        if isinstance(workflow, dict) and isinstance(workflow.get("templates"), list):
            return workflow["templates"]
    return None


def _triggers(doc):
    if isinstance(doc, dict) and isinstance(doc.get("triggers"), list):
        return doc["triggers"]
    return None


def _leaf_paths(value, path):
    """Yield (path, str) for every non-empty string leaf."""
    if isinstance(value, str):
        if value:
            yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _leaf_paths(item, path + "." + str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _leaf_paths(item, path + "[" + str(index) + "]")


def _diff(before, after, path, out):
    """Append leaf path strings where the two canonical values differ."""
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(set(before) | set(after)):
            child = path + "." + key if path else key
            if key not in before or key not in after:
                out.append(child)
            else:
                _diff(before[key], after[key], child, out)
    elif isinstance(before, list) and isinstance(after, list):
        if len(before) != len(after):
            out.append(path + ".length")
        for index in range(min(len(before), len(after))):
            _diff(before[index], after[index], path + "[" + str(index) + "]", out)
    elif _canon(before) != _canon(after):
        out.append(path)


def _secret_forms(secret):
    """Literal secret and trivial encodings that must never appear in a saved readback."""
    if isinstance(secret, bytes):
        raw = secret
    elif isinstance(secret, str) and secret:
        raw = secret.encode("utf-8")
    else:
        return []
    text = raw.decode("utf-8", "replace")
    forms = {text, raw.hex(), raw.hex().upper(), base64.b64encode(raw).decode("ascii"),
             base64.urlsafe_b64encode(raw).decode("ascii").rstrip("="),
             urllib.parse.quote(text, safe="")}
    return [form for form in forms if isinstance(form, str) and len(form) >= 6]


def _secret_leak_paths(doc, forbidden_secrets):
    """Return paths where a literal secret or a trivial encoding appears, or a Bearer literal."""
    forms = []
    for secret in forbidden_secrets or ():
        forms.extend(_secret_forms(secret))
    lowered = [(form.lower(), form) for form in forms if form]
    leaks = []
    for path, value in _leaf_paths(doc, "saved"):
        text = value
        low = text.lower()
        if any(low == form or form in low for form in (f for f, _ in lowered)):
            leaks.append(path)
            continue
        if "bearer " in low:
            tail = low.split("bearer ", 1)[1].strip()
            if len(tail) >= 16 and "{{" not in tail and tail not in ("null", "none"):
                leaks.append(path)
    return leaks


def _ref_digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def validate_guard_credential_readback(baseline, saved, *, expected_key_name=None,
                                        forbidden_secrets=()):
    """Validate a saved, redacted guard-credential readback against its unbound baseline.

    baseline/saved: actual saved draft shape - a workflow record with workflowData.templates
    (or a readback with top-level templates[]), optionally with a top-level triggers[].
    expected_key_name: the named credential the operator says they selected (optional).
    forbidden_secrets: plaintext secret(s), supplied in memory only, to prove absence.

    Returns an ats.workflow.guard-credential-readback.v1 report:
      status "bound"   - only the guard authorization changed from NONE to a non-NONE,
                         named reference; no graph/filter change; no literal secret.
      status "unbound" - authorization is still the baseline NONE/null shape.
      status "invalid" - anything else (fail closed).
    """
    errors = []
    report = {
        "schema": SCHEMA,
        "status": "invalid",
        "errors": errors,
        "guard": None,
        "authorization": None,
        "graphChanges": [],
        "triggerChanged": None,
        "unknownFields": [],
        "secretLeak": False,
    }

    bt, st = _templates(baseline), _templates(saved)
    if bt is None:
        errors.append("baseline has no templates[] (workflowData.templates or templates)")
    if st is None:
        errors.append("saved readback has no templates[] (workflowData.templates or templates)")
    if errors:
        return report

    leaks = _secret_leak_paths(saved, forbidden_secrets)
    report["secretLeak"] = bool(leaks)
    if leaks:
        errors.append("saved readback contains a literal secret or trivial encoding")

    bguards = [i for i, row in enumerate(bt) if isinstance(row, dict) and row.get("type") == GUARD_TYPE]
    sguards = [i for i, row in enumerate(st) if isinstance(row, dict) and row.get("type") == GUARD_TYPE]
    if len(bguards) != 1:
        errors.append("baseline must contain exactly one custom_webhook guard (found %d)" % len(bguards))
    if len(sguards) != 1:
        errors.append("saved readback must contain exactly one custom_webhook guard (found %d)" % len(sguards))
    if errors:
        return report
    gi = sguards[0]
    if bguards[0] != gi:
        errors.append("the single guard moved index between baseline and saved readback")

    if len(bt) != len(st):
        errors.append("template count changed between baseline and saved readback")
    else:
        for i, (b, s) in enumerate(zip(bt, st)):
            if isinstance(b, dict) and isinstance(s, dict) and b.get("id") != s.get("id"):
                errors.append("template identity changed at index %d" % i)
        if not errors:
            bred = copy.deepcopy(bt)
            sred = copy.deepcopy(st)
            bred[gi]["attributes"]["authorization"] = _UNBOUND
            sred[gi]["attributes"]["authorization"] = _UNBOUND
            _diff(bred, sred, "templates", report["graphChanges"])
            if report["graphChanges"]:
                errors.append("graph changed outside the guard authorization")

        # unknown shape guard: the saved guard attributes must keep exactly the baseline keys.
        bkeys = set((bt[gi].get("attributes") or {}).keys())
        skeys = set((st[gi].get("attributes") or {}).keys())
        unknown = sorted(skeys - bkeys)
        if unknown:
            report["unknownFields"] = unknown
            errors.append("saved guard attributes contain unknown fields: " + ", ".join(unknown))
        missing = sorted(bkeys - skeys)
        if missing and not report["graphChanges"]:
            errors.append("saved guard attributes lost fields: " + ", ".join(missing))

    btr, strg = _triggers(baseline), _triggers(saved)
    if btr is not None or strg is not None:
        if btr is None or strg is None:
            report["triggerChanged"] = True
            errors.append("trigger readback missing on one side")
        else:
            report["triggerChanged"] = _canon(btr) != _canon(strg)
            if report["triggerChanged"]:
                errors.append("Customer Replied trigger conditions changed")

    if errors:
        return report

    bguard = bt[gi]
    sguard = st[gi]
    b_attr = bguard.get("attributes") or {}
    s_attr = sguard.get("attributes") or {}
    b_auth = b_attr.get("authorization")
    s_auth = s_attr.get("authorization")
    report["guard"] = {"index": gi, "id": sguard.get("id"), "name": sguard.get("name"),
                       "type": sguard.get("type"), "url": s_attr.get("url"),
                       "method": s_attr.get("method")}

    if b_auth != NONE_AUTHORIZATION:
        errors.append("baseline guard authorization is not the unbound NONE/null shape")
    if not isinstance(s_auth, dict):
        errors.append("saved authorization is not an object")
        return report
    if set(s_auth) != set((b_auth or {}).keys()):
        report["unknownFields"] = sorted(set(s_auth) - set((b_auth or {}).keys()))
        errors.append("saved authorization shape differs from the baseline shape")
    if errors:
        return report

    if s_auth == NONE_AUTHORIZATION:
        report["status"] = "unbound"
        report["authorization"] = {"beforeType": "NONE", "afterType": "NONE"}
        return report

    atype = s_auth.get("type")
    if not isinstance(atype, str) or not atype.strip() or atype.strip().upper() == "NONE":
        errors.append("saved authorization.type is empty or NONE")
    if s_auth.get("data") in (None, "", {}, []):
        errors.append("saved authorization has no credential reference data")

    leaves = list(_leaf_paths(s_auth.get("data"), "authorization.data"))
    if not leaves:
        errors.append("saved authorization has no non-empty credential reference value")

    named = None
    ref = None
    if leaves:
        chosen = leaves[0]
        if expected_key_name is not None:
            named = any(v.strip() == str(expected_key_name).strip() for _, v in leaves)
            if named:
                chosen = next((p, v) for p, v in leaves if v.strip() == str(expected_key_name).strip())
            else:
                errors.append("saved authorization does not name the expected credential")
        ref = {"path": chosen[0], "sha256": _ref_digest(chosen[1]), "namedMatch": named}

    data = s_auth.get("data")
    if isinstance(data, dict):
        data_fields = sorted(str(k) for k in data)
    elif isinstance(data, list):
        data_fields = ["[list]"]
    else:
        data_fields = ["[string]"]
    report["authorization"] = {
        "beforeType": "NONE",
        "afterType": atype,
        "dataFieldNames": data_fields,
        "reference": ref,
    }
    report["status"] = "invalid" if errors else "bound"
    return report


# The only documented Builder control for this credential is Authorization -> Bearer Token,
# then select an existing saved key by name. The serialized type literal is provider-owned;
# accept only unambiguous bearer spellings and fail closed on anything else.
_BEARER_AUTH_TYPES = frozenset({"bearer", "bearer_token", "bearer_token_auth", "bearer_auth"})


def guard_authorization_delta_report(before_attributes, after_attributes):
    """Run the readback contract over one guard action's attribute pair.

    crm.routes.verify_saved_graph calls this on the guard step only: the capture's rendered,
    unbound guard attributes are the baseline and the saved action attributes are the saved
    readback. Both are wrapped in the actual saved draft template shape, so the same
    validate_guard_credential_readback contract decides bound/unbound/invalid.
    Returns None when either side is not an attributes dict.
    """
    if not isinstance(before_attributes, dict) or not isinstance(after_attributes, dict):
        return None
    template = {"id": "guard", "type": GUARD_TYPE, "name": "guard"}
    baseline = {"templates": [dict(template, attributes=copy.deepcopy(before_attributes))]}
    saved = {"templates": [dict(template, attributes=copy.deepcopy(after_attributes))]}
    return validate_guard_credential_readback(baseline, saved)


def saved_bearer_authorization_delta(before_attributes, after_attributes, pin):
    """True only for the single authorized guard delta: the approved saved Bearer credential.

    The Builder's secure credential control is the only documented way to select a named,
    location-scoped key (Authorization -> Bearer Token -> saved key). The scoped saved-graph
    gate may accept this one delta instead of failing the guard attribute digest; any other
    change, any non-bearer authorization type or any ambiguity stays rejected (fail closed).

    pin is the SHA-256 of the picker's token id, recorded in the approved guard settings. The
    saved authorization must hold that one id and nothing else; no pin means no binding.
    """
    report = guard_authorization_delta_report(before_attributes, after_attributes)
    if not report or report.get("status") != "bound":
        return False
    after_type = (report.get("authorization") or {}).get("afterType")
    if not isinstance(after_type, str):
        return False
    normalized = after_type.strip().lower().replace("-", "_").replace(" ", "_")
    if normalized not in _BEARER_AUTH_TYPES:
        return False
    data = after_attributes["authorization"]["data"]
    return (isinstance(data, dict) and set(data) == {"token"} and isinstance(data["token"], str)
            and isinstance(pin, str) and _ref_digest(data["token"]) == pin)


def unbound_guard(attributes, load_guard):
    """Read the approved screen binding back as unbound; refuse any other saved credential.

    load_guard is only called when the attributes carry credential data.
    """
    authorization = attributes.get("authorization") if isinstance(attributes, dict) else None
    if authorization is None or (isinstance(authorization, dict) and not authorization.get("data")):
        return attributes
    unbound = dict(attributes, authorization=dict(NONE_AUTHORIZATION))
    if not saved_bearer_authorization_delta(unbound, attributes, load_guard().get("credentialSha256")):
        # Stops here so an unapproved saved value reaches no digest, receipt or later message.
        raise InstallationBlocked("The guard step uses a saved credential that is not approved. Check which "
                                  "credential it uses, then approve it again (guard credentialSha256)")
    return unbound


def redacted(workflow_data):
    """Copy of saved workflow data for disk, without any webhook credential.

    Restoring such a copy leaves the guard unbound, so it fails closed until bound again.
    """
    if not isinstance(workflow_data, dict) or not isinstance(workflow_data.get("templates"), list):
        return workflow_data
    templates = []
    for step in workflow_data["templates"]:
        attributes = step.get("attributes") if isinstance(step, dict) else None
        if isinstance(attributes, dict) and "authorization" in attributes:
            step = dict(step, attributes=dict(attributes, authorization=dict(NONE_AUTHORIZATION)))
        templates.append(step)
    return dict(workflow_data, templates=templates)


def without_pinned_credential(steps, load_guard):
    """unbound_guard over the one webhook of a six-step native graph.

    Two-step external graphs are never touched: their guard still forbids any credential.
    """
    if not isinstance(steps, list) or len(steps) != 6:
        return steps
    found = [i for i, step in enumerate(steps) if isinstance(step, dict) and step.get("type") == GUARD_TYPE]
    if len(found) != 1:
        return steps
    step = steps[found[0]]
    attributes = unbound_guard(step.get("attributes"), load_guard)
    if attributes is step.get("attributes"):
        return steps
    return [*steps[:found[0]], dict(step, attributes=attributes), *steps[found[0] + 1:]]

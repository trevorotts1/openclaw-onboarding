"""F27 intake: web form submissions and native leads, taken through one shared path.

A completed submission from the form copy of a page version (W01, the web intake path) and a confirmed
Meta or TikTok native lead (W02) both go through `accept`. Both use the real source ID of the event;
a completed submission writes one person-event registration and one eligible fulfilment for the
contact Convert & Flow mapped it to, and never creates a contact. A second path for the same contact
is a duplicate: it reuses that contact and the same registration, with no second send. Starts and
abandonments are recorded and make no registration. A native form is filled on Meta or TikTok, never
on a page, so it generates no website view.
"""
from __future__ import annotations

import hashlib

from ufa.core.contracts import interfaces, records, validate

from . import marks, proofs, restrictions

SUBMISSION = "form_submission"
REGISTRATION = "form_registration"
FULFILMENT = "form_fulfilment"
STATES = ("started", "abandoned", "completed")
ENVIRONMENTS = ("live", "test")
SCOPE_FIELDS = ("client_id", "workspace_id", "location_id", "run_id")


class IntakeRefused(ValueError):
    """The submission is not accepted and nothing is written. `code` is a Result failure_code."""
    code = "invalid_input"


def _key(*parts):
    return hashlib.sha256("|".join(str(part) for part in parts).encode("utf-8")).hexdigest()[:32]


def _check(submission):
    if not isinstance(submission, dict):
        raise IntakeRefused("a submission is an object")
    client_id = submission.get("client_id")
    if not isinstance(client_id, str) or not client_id.strip():
        raise interfaces.NoClient("no client is named")
    for field in SCOPE_FIELDS[1:] + ("form_id", "source_record_id"):
        value = submission.get(field)
        if not isinstance(value, str) or not marks.PAGE_KEY.match(value):
            raise IntakeRefused(f"the submission needs a real {field}")
    if submission.get("channel") not in restrictions.CHANNELS:
        raise IntakeRefused(f"{submission.get('channel')!r} is not a form channel")
    if submission.get("state") not in STATES:
        raise IntakeRefused(f"{submission.get('state')!r} is not a submission state")
    if submission.get("environment") not in ENVIRONMENTS:
        raise IntakeRefused(f"{submission.get('environment')!r} is not an environment")
    if submission.get("page_key") is not None and (
            not isinstance(submission["page_key"], str) or not marks.PAGE_KEY.match(submission["page_key"])):
        raise IntakeRefused("the page key is not a page key")
    if submission.get("version") is not None and submission["version"] not in marks.VERSIONS:
        raise IntakeRefused("the version is not A or B")
    if submission.get("occurred_at") is not None and validate.problems(
            submission["occurred_at"], {"$ref": "#/$defs/time"}, "common.json"):
        raise IntakeRefused("occurred_at is not a UTC time")
    for field in ("visit_ref", "audience_tag", "contact_id"):
        value = submission.get(field)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise IntakeRefused(f"{field} must be a non-empty value or null")
    if submission.get("audience_tag") is not None and validate.problems(
            submission["audience_tag"], {"$ref": "#/$defs/tag"}, "common.json"):
        raise IntakeRefused("the audience tag is not a tag")
    if submission["channel"] == "meta_lead":
        if not isinstance(submission.get("page_id"), str) or not marks.PAGE_KEY.match(submission["page_id"]):
            raise IntakeRefused("a Meta lead needs the id of the Facebook page it came from")
    elif "page_id" in submission:
        raise IntakeRefused("only a Meta lead comes from a Facebook page")
    if submission["channel"] in restrictions.NATIVE_CHANNELS and (
            submission.get("website_view") or submission.get("view")):
        raise IntakeRefused("a native form does not generate a website view")


def _record(kind, record_id, submission, body):
    return records.new("stored_record", **{field: submission[field] for field in SCOPE_FIELDS},
                       kind=kind, record_id=record_id, revision=1, body=body)


def _event(submission, row, state, outcome, **more):
    return {"state": state, "channel": row["channel"], "page_key": row["page_key"], "version": row["version"],
            "form_id": row["form_id"], "source_record_id": submission["source_record_id"],
            "occurred_at": submission.get("occurred_at"), "outcome": outcome, **more}


def accept(store, submission, *, entries, now):
    """Take one start, abandonment or completed submission from any of the two import paths.

    Returns the outcome: {"state": "started"|"abandoned"|"registered"|"duplicate", "registration_id",
    "fulfilment_id", "contact_id", "created_contact": False, "website_view": False (native) or None}.
    Raises IntakeRefused (or NoClient) and writes nothing when the submission is not accepted.
    """
    _check(submission)
    client_id, run_id = submission["client_id"], submission["run_id"]
    channel, state = submission["channel"], submission["state"]
    if submission["environment"] == "test":
        raise IntakeRefused("a test send is not a real submission and is rejected")
    row = restrictions.match(entries, submission)
    if row is None:
        raise IntakeRefused("this is not the selected form of any page, version and channel of the run")
    if row.get("restricted") is False or row.get("version") not in marks.VERSIONS or not row.get("version_tag"):
        raise IntakeRefused("the selected form is not restricted to one page and version; inspect the restrictions first")
    if submission.get("page_key") not in (None, row["page_key"]) or submission.get("version") not in (None, row["version"]):
        raise IntakeRefused("the submission names another page or version than its form")
    native = channel in restrictions.NATIVE_CHANNELS
    view = False if native else None
    submission_id = "sub-" + _key(client_id, submission["location_id"], channel, submission["source_record_id"], state)
    with store.transaction(client_id):
        known = store.get(client_id, SUBMISSION, submission_id)
        if known is not None:
            return dict(known["body"]["outcome"])
        if state in ("started", "abandoned"):
            outcome = {"state": state, "registration_id": None, "fulfilment_id": None,
                       "contact_id": submission.get("contact_id"), "created_contact": False, "website_view": view}
            store.put(SUBMISSION, _record(SUBMISSION, submission_id, submission, _event(submission, row, state, outcome)))
            return outcome
        contact_id = submission.get("contact_id")
        if contact_id is None:
            raise IntakeRefused("a completed submission needs the contact Convert & Flow mapped it to; no contact is created here")
        registration_id = "reg-" + _key(client_id, submission["location_id"], run_id, contact_id)
        fulfilment_id = "ful-" + _key(registration_id)
        existing = store.get(client_id, REGISTRATION, registration_id)
        if existing is not None:
            outcome = {"state": "duplicate", "registration_id": registration_id,
                       "fulfilment_id": existing["body"]["fulfilment_id"], "contact_id": contact_id,
                       "created_contact": False, "website_view": view}
            store.put(SUBMISSION, _record(SUBMISSION, submission_id, submission, _event(submission, row, "completed", outcome)))
            return outcome
        visit_ref = submission.get("visit_ref")
        proof_state = {proof_id: proofs.trusted(store, client_id, run_id, proof_id) for proof_id in proofs.PROOF_IDS}
        # The keys carried across the main address's hand-on are an owner proof: until it is proven the
        # visit reference is kept as given and the source counts as unknown.
        precision = "visit" if visit_ref and proof_state[proofs.CHOOSER_HAND_ON_KEYS] else "unknown"
        registration = _record(REGISTRATION, registration_id, submission, {
            "state": "registered", "contact_id": contact_id, "page_key": row["page_key"], "version": row["version"],
            "version_tag": row.get("version_tag"), "channel": channel, "form_id": row["form_id"],
            "source_record_id": submission["source_record_id"], "source_precision": precision,
            "visit_ref": visit_ref, "audience_tag": submission.get("audience_tag"),
            "registered_at": submission.get("occurred_at") or records.time_text(now()), "fulfilment_id": fulfilment_id,
            "website_view": view, "owner_proofs": proof_state})
        store.put(REGISTRATION, registration)
        store.put(FULFILMENT, _record(FULFILMENT, fulfilment_id, submission, {
            "state": "eligible", "registration_id": registration_id, "contact_id": contact_id}))
        outcome = {"state": "registered", "registration_id": registration_id, "fulfilment_id": fulfilment_id,
                   "contact_id": contact_id, "created_contact": False, "website_view": view}
        store.put(SUBMISSION, _record(SUBMISSION, submission_id, submission, _event(submission, row, "completed", outcome)))
        return outcome


def claim_fulfilment(store, client_id, registration_id):
    """Claim the single eligible fulfilment of a registration, once. False: it was claimed already; never send twice."""
    with store.transaction(client_id):
        registration = store.get(client_id, REGISTRATION, registration_id)
        if registration is None:
            raise IntakeRefused("there is no such registration")
        fulfilment = store.get(client_id, FULFILMENT, registration["body"]["fulfilment_id"])
        if fulfilment is None or fulfilment["body"].get("state") != "eligible":
            return False
        store.put(FULFILMENT, {**fulfilment, "revision": fulfilment["revision"] + 1,
                               "body": {**fulfilment["body"], "state": "claimed"}})
        return True


def report_signups(store, client_id, run_id):
    """Sign-ups per version for one run. The version mark is an owner proof: until it is proven no report trusts it."""
    if not isinstance(client_id, str) or not client_id.strip():
        raise interfaces.NoClient("no client is named")
    proof_state = {proof_id: proofs.trusted(store, client_id, run_id, proof_id) for proof_id in proofs.PROOF_IDS}
    if not proof_state[proofs.VERSION_MARK_ARRIVES]:
        return {"by_version": None, "source": "not_counted", "owner_proofs": proof_state,
                "reason": "the version mark has not been proven; read the split's own numbers until it is"}
    counts = {}
    for registration in store.find(client_id, REGISTRATION, run_id=run_id):
        version = registration["body"]["version"]
        counts[version] = counts.get(version, 0) + 1
    return {"by_version": counts, "source": "version_mark", "owner_proofs": proof_state, "reason": None}

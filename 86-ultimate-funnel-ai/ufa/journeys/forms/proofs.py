"""Owner proofs of the forms journey: listed, never assumed (F27-A4).

Two things are unproven on the approved test location: that the link labels and the visit reference
survive the main address's chooser hand-on (F43), and that the hidden Tags version mark arrives on the
contact. No report trusts either until its proof is recorded there.
"""
from __future__ import annotations

from ufa.core.contracts import interfaces, records

KIND = "owner_proof"
APPROVED_TEST_LOCATION = "approved test location"
CHOOSER_HAND_ON_KEYS = "chooser_hand_on_keeps_keys"
VERSION_MARK_ARRIVES = "version_mark_arrives"
OWNER_PROOFS = (
    {"proof_id": CHOOSER_HAND_ON_KEYS, "workflows": ("W01",), "where": APPROVED_TEST_LOCATION,
     "what": "The link labels and the visit reference survive the main address's chooser hand-on (F43) and reach the hidden fields."},
    {"proof_id": VERSION_MARK_ARRIVES, "workflows": ("W01", "W02"), "where": APPROVED_TEST_LOCATION,
     "what": "The hidden Tags value arrives on the contact, so a sign-up says which version of the page it came from."},
)
PROOF_IDS = tuple(row["proof_id"] for row in OWNER_PROOFS)


def listed():
    """The owner proofs as they stand before anyone has proven them: unproven, never assumed."""
    return [dict(row, state="unproven", evidence=None) for row in OWNER_PROOFS]


def _record_id(run_id, proof_id):
    return f"{run_id}:{proof_id}"


def prove(store, *, client_id, workspace_id, location_id, run_id, approved_location_id, proof_id, evidence, now):
    """Record one owner proof, only on the approved test location. Returns the stored record."""
    if proof_id not in PROOF_IDS:
        raise interfaces.Refusal(f"there is no owner proof named {proof_id!r}")
    if not location_id or location_id != approved_location_id:
        raise interfaces.Refusal("an owner proof is recorded only on the approved test location")
    if not evidence:
        raise interfaces.Refusal("an owner proof needs the evidence that showed it")
    record = records.new(
        "stored_record", client_id=client_id, workspace_id=workspace_id, location_id=location_id, run_id=run_id,
        kind=KIND, record_id=_record_id(run_id, proof_id), revision=1,
        body={"proof_id": proof_id, "state": "proven", "location_id": location_id, "evidence": evidence,
              "proven_at": records.time_text(now())})
    return store.put(KIND, record)


def trusted(store, client_id, run_id, proof_id):
    """True only when the proof was shown on the approved test location. Never assumed."""
    if proof_id not in PROOF_IDS:
        raise interfaces.Refusal(f"there is no owner proof named {proof_id!r}")
    record = store.get(client_id, KIND, _record_id(run_id, proof_id))
    return bool(record and record["body"].get("state") == "proven" and record["body"].get("evidence"))

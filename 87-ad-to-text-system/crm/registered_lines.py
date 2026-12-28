"""Owner-selected lines attested by isolated provisioning, independent of carrier."""
from __future__ import annotations

import hashlib
import json
import os
import re

from .inbound import E164
from .journal import InstallationBlocked, digest

RECORD = "AD_TO_TEXT_REGISTERED_LINES"
DOMAIN = b"ats.registered-lines.v1\n"
ROLES = ("WRITER", "EVENT", "HISTORY")
CHANNEL = "SMS"


def _encode(record):
    return json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def _valid(lines):
    return (isinstance(lines, list) and 0 < len(lines) <= 1000
            and all(isinstance(n, str) and E164.fullmatch(n) for n in lines)
            and len(set(lines)) == len(lines))


def _pin(env, role):
    """A separate owner-only trust file per generated service credential."""
    from isolation import state
    secret = env["AD_TO_TEXT_" + role + "_SECRET"]
    if not re.fullmatch("[a-f0-9]{64}", secret):
        raise ValueError("Invalid service identity")
    name = hashlib.sha256(DOMAIN + role.encode() + bytes.fromhex(secret)).hexdigest()
    return state(env) / ("line-key-" + name + ".json")


def provision_lines(env, target, lines, role, pilot, contacts):
    """Called only after independent host, owner, registration and roster checks."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if (role not in ROLES or type(pilot) is not bool or not _valid(lines)
            or bool(contacts) != pilot or (pilot and len(lines) != 1)):
        raise InstallationBlocked("Invalid registered receiving line input")
    signing = Ed25519PrivateKey.generate()
    payload = {"scope": target, "role": role, "pilotOnly": pilot, "channel": CHANNEL,
               "lines": lines if role != "HISTORY" else [],
               "contacts": digest(contacts) if role != "WRITER" else None}
    if role == "WRITER" and pilot:
        # Same digest Command Center puts in a job, so a list changed later needs provisioning again.
        payload["pilotContacts"] = digest(sorted(contacts))
    signed = {"payload": payload, "signature": signing.sign(DOMAIN + _encode(payload)).hex()}
    # Neither the verification key nor the location of its pin can be supplied
    # by a campaign or overridden by the signed record or custom role settings.
    return _pin(env, role), signing.public_key().public_bytes_raw().hex(), _encode(signed).decode()


def verify_registration(env, role):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from isolation import private, scope
    try:
        roles = [r for r in ROLES if "AD_TO_TEXT_" + r + "_SECRET" in env]
        if roles != [role] or "AD_TO_TEXT_LINE_VERIFY_KEY" in env:
            raise ValueError
        public = json.loads(private(_pin(env, role)).read_text(encoding="utf-8"))
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public))
        record = json.loads(env[RECORD])
        data = record["payload"]
        key.verify(bytes.fromhex(record["signature"]), DOMAIN + _encode(data))
        if (data.get("channel") != CHANNEL
                or data["scope"] != scope(env) or data["role"] != role or type(data["pilotOnly"]) is not bool
                or env["AD_TO_TEXT_PILOT_ONLY"] != ("1" if data["pilotOnly"] else "0")):
            raise ValueError
        if role == "HISTORY":
            if data["lines"] != []:
                raise ValueError
        elif not _valid(data["lines"]) or (data["pilotOnly"] and len(data["lines"]) != 1):
            raise ValueError
        if role != "WRITER":
            contacts = json.loads(env["AD_TO_TEXT_PILOT_CONTACT_IDS"])
            if data["contacts"] != digest(contacts) or bool(contacts) != data["pilotOnly"]:
                raise ValueError
        elif data["contacts"] is not None or "AD_TO_TEXT_PILOT_CONTACT_IDS" in env:
            raise ValueError
    except Exception:
        raise InstallationBlocked("Missing or invalid signed receiving line registration") from None
    return data, digest(record)


def registered_number(location, number, *, pilot=None):
    """An unprovisioned standalone reader may use only the native inventory."""
    env = os.environ
    roles = [r for r in ROLES if "AD_TO_TEXT_" + r + "_SECRET" in env]
    if not roles and not any(k in env for k in (RECORD, "AD_TO_TEXT_LINE_VERIFY_KEY", "AD_TO_TEXT_CRM_STATE_DIR")):
        return None
    if len(roles) != 1 or roles[0] == "HISTORY":
        raise InstallationBlocked("Invalid receiving service identity")
    data, evidence = verify_registration(env, roles[0])
    if (location != data["scope"]["locationId"] or number not in data["lines"]
            or pilot is not data["pilotOnly"]):
        raise InstallationBlocked("Receiving line is not in this installation's signed registration")
    # This asserts owner designation only. Delivery still requires a signed
    # HighLevel callback and independent native sender and recipient readback.
    return {"phoneNumber": number, "locationId": location, "channel": CHANNEL,
            "registrationDigest": evidence}

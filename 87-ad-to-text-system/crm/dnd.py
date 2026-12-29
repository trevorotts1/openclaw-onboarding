"""The contact's own SMS Do Not Disturb: the one switch every sender goes through.

Request shape: HighLevel's published v3 contacts spec (lowercase channel keys,
channels left out keep their status). `python3 -m crm.dnd prove CONTACT_ID` is
the only live test, and only a person runs it.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request

from .highlevel import HighLevel, ProviderRejected, native_id
from .journal import InstallationBlocked

MARK = "ats-opt-out"
BLOCKED = ("active", "permanent")
SCHEMA = "ats.stop-enforcement.v1"
FLAGS = ("writeVerified", "controlAccepted", "blockedRefused", "phoneGotOnlyFirst", "restored")


def _contact(api, contact_id):
    contact = api.request("GET", "/contacts/" + native_id(contact_id))["contact"]
    if contact.get("id") != contact_id or contact.get("locationId") != api.location:
        raise InstallationBlocked("The CRM returned a different contact")
    return contact


def _sms(contact):
    settings = contact.get("dndSettings") or {}
    return settings.get("sms") or settings.get("SMS") or {}


def _write(api, contact_id, sms):
    api.request("PUT", "/contacts/" + contact_id, body={"dndSettings": {"sms": sms}})


def enforce(api, contact_id):
    """Turn SMS Do Not Disturb on and read it back. Raises unless confirmed."""
    try:
        contact = _contact(api, contact_id)
    except ProviderRejected as error:
        if error.status == 404:
            return "gone"
        raise
    if _sms(contact).get("status") in BLOCKED:
        return "already"
    _write(api, contact_id, {"status": "active", "message": "Customer asked to stop texts", "code": MARK})
    if _sms(_contact(api, contact_id)).get("status") not in BLOCKED:
        raise InstallationBlocked("stop not confirmed by the CRM")
    return "set"


def release(api, contact_id):
    """Switch off only what `enforce` switched on."""
    contact = _contact(api, contact_id)
    sms = _sms(contact)
    if contact.get("dnd") is True or sms.get("status") != "active" or sms.get("code") != MARK:
        blocked = contact.get("dnd") is True or sms.get("status") in BLOCKED
        return "left-on" if blocked else "already-off"
    _write(api, contact_id, {"status": "inactive"})
    if _sms(_contact(api, contact_id)).get("status") in BLOCKED:
        raise InstallationBlocked("release not confirmed by the CRM")
    return "released"


def proof_path():
    from provider_feed import state_dir
    return state_dir() / "stop-enforcement.json"


def valid_proof(location, number, now):
    """A live proof for this location and receiving number, at most 30 days old."""
    try:
        from provider_feed import private_file
        proof = private_file(str(proof_path()))
        return (proof["schema"] == SCHEMA and proof["locationId"] == location
                and proof["number"] == number and bool(number)
                and all(proof[flag] is True for flag in FLAGS)
                and type(proof["observedAt"]) is int and 0 <= now - proof["observedAt"] <= 30 * 86400)
    except Exception:
        return False


def _call(api, method, path, body=None):
    # The proof's two texts only. They deliberately do not pass the install
    # fence, so they live here and not in HighLevel.request.
    headers = {"Authorization": "Bearer " + api.token, "Version": "v3",
               "Accept": "application/json", "User-Agent": "AdToText-CRM/1"}
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    request = Request("https://services.leadconnectorhq.com" + path, data=data, headers=headers, method=method)
    with api.opener.open(request, timeout=45) as response:
        return json.loads(response.read(1024 * 1024))


def prove(api, contact_id, number, *, ask=input, say=print, wait=time.sleep):
    """Two contact writes, two sends, at most one text on the test phone."""
    from provider_feed import pilot_contacts
    if pilot_contacts() != [contact_id]:
        raise InstallationBlocked("The proof runs only on the single pilot test contact")
    flags = dict.fromkeys(FLAGS, False)

    def send(text):
        return _call(api, "POST", "/conversations/messages",
                     {"type": "SMS", "contactId": contact_id, "message": text, "fromNumber": number})

    # A failed run must not leave an older proof arming the responder.
    proof_path().unlink(missing_ok=True)
    before = _contact(api, contact_id)
    if before.get("dnd") is True or _sms(before).get("status") in BLOCKED:
        raise InstallationBlocked("The test contact already has Do Not Disturb on; turn it off first")
    send("Test 1 of 2. You should get this one.")
    flags["controlAccepted"] = True
    say("L0 control: accepted")
    try:
        flags["writeVerified"] = enforce(api, contact_id) == "set"
        say("L1 write: confirmed by read-back")
        try:
            message = send("Test 2 of 2. You should NOT get this.")
        except HTTPError as error:
            flags["blockedRefused"] = error.code in (400, 403, 422)
            say(f"L2 send: CRM answered {error.code}")
        else:
            wait(30)
            answer = _call(api, "GET", "/conversations/messages/" + native_id(message["messageId"]))
            status = answer.get("message", answer).get("status")
            flags["blockedRefused"] = status in ("failed", "undelivered", "opt_out")
            say(f"L2 send: accepted, status now {re.sub(r'[^a-z_-]', '', str(status))}")
        flags["phoneGotOnlyFirst"] = ask("Did the test phone get ONLY the first text? (yes/no) ").strip().lower() == "yes"
    finally:
        flags["restored"] = release(api, contact_id) == "released"
        say("L5 restore: " + ("switch off again" if flags["restored"] else "NOT restored; check the contact"))
    if not all(flags.values()):
        raise InstallationBlocked("Stop is not proven; no proof written. Failed: "
                                  + ", ".join(k for k, v in flags.items() if not v))
    record = {"schema": SCHEMA, "locationId": api.location, "number": number,
              "observedAt": int(time.time()), **flags}
    handle = os.open(proof_path(), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "w") as target:
        json.dump(record, target)
    say("PASS: proof written")


if __name__ == "__main__":
    from ghl_ingress import live_routes
    if len(sys.argv) != 3 or sys.argv[1] != "prove":
        sys.exit("usage: python3 -m crm.dnd prove CONTACT_ID")
    numbers = {route["number"] for route in live_routes()}
    if len(numbers) != 1:
        sys.exit("The proof needs exactly one live receiving number")
    try:
        prove(HighLevel(os.environ["AD_TO_TEXT_LOCATION_ID"]), sys.argv[2], numbers.pop())
    except (InstallationBlocked, HTTPError, OSError) as error:
        sys.exit(f"FAIL: {getattr(error, 'code', '') or error}")

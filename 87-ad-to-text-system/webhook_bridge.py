"""Signed GoHighLevel callback bridge for the Skill 87 private receiver (item 12).

main already has: receiver.py /v1/webhook -> ghl_ingress.verified_event() (Ed25519
against AD_TO_TEXT_GHL_KEYRING) -> receiver.enqueue() (durable SQLite webhook
rows).  It has no verified key discovery and no capture-first pending record for
an unknown signing key: the keyring starts empty, so a first signed callback is
dropped after a 400 before any webhook row exists.

This module supplies only that missing delta.  It is deliberately small and
offline-testable (fetch and enqueue are injectable):

  raw callback
    -> capture_callback(): durable 0600 record under the caller's private dir,
       written before verification (exact raw bytes, signature, kid);
    -> VerifiedKeyring.ensure(): look up this exact kid at the documented
       HighLevel verification-key endpoint, verify the supplied signature with
       the fetched Ed25519 key, and ONLY THEN add it to the keyring;
    -> bridge_capture(): hand the exact raw bytes/signature/kid to the existing
       receiver.enqueue(), which persists the existing pending webhook row.

It never accepts an unsigned call as proof, never calls /v1/guard, never claims
or sends, and never rewrites receiver.enqueue or the route rules.  The exact
message/conversation join is item 7 (cc inbound-join.ts): this module exposes the
raw signed callback it needs and never fabricates its observations.
"""
from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

KEY_API = "https://services.leadconnectorhq.com/marketplace/webhook/verification-key"
CAPTURE_SCHEMA = "ats.skill87.webhook-capture.v1"
KID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")
MAX_BODY = 65536
DEFAULT_KEY_TTL_DAYS = 30
KEY_REFRESH_WINDOW_SECONDS = 7 * 86400
KEY_REFRESH_RETRY_SECONDS = 3600


class BridgeRefused(ValueError):
    """The callback cannot be used as proof yet; no key or receiver state changed."""


def _ensure_directory(directory):
    from isolation import ensure_state_directory
    try:
        ensure_state_directory(directory)
    except (OSError, KeyError, ValueError):
        raise BridgeRefused("private-state-volume-unavailable") from None


def _require(condition, reason):
    if not condition:
        raise BridgeRefused(reason)


def validate_kid(kid):
    _require(isinstance(kid, str) and KID_RE.fullmatch(kid) is not None,
             "invalid-signature-kid")
    return kid


def decode_signature(signature):
    """Decode the single X-GHL-Signature base64 value to its 64 Ed25519 bytes."""
    _require(isinstance(signature, str) and 0 < len(signature) <= 1024,
             "invalid-signature-header")
    try:
        decoded = base64.b64decode(signature.encode("ascii"), validate=True)
    except Exception:
        raise BridgeRefused("invalid-signature-encoding") from None
    _require(len(decoded) == 64, "invalid-signature-length")
    return decoded


def validate_raw(raw):
    _require(isinstance(raw, (bytes, bytearray)) and 0 < len(raw) <= MAX_BODY,
             "invalid-callback-body")
    return bytes(raw)


def verification_key_url(kid):
    return KEY_API + "/" + urllib.parse.quote(validate_kid(kid), safe="")


def _verification_key_record(obj, kid):
    """Accept only the documented per-kid Ed25519 record; never guess a key."""
    if isinstance(obj, dict) and "kid" not in obj and isinstance(obj.get("data"), dict):
        obj = obj["data"]
    _require(isinstance(obj, dict), "verification-key-response-invalid")
    _require(obj.get("kid") == kid and obj.get("algorithm") == "Ed25519",
             "verification-key-response-invalid")
    pem = obj.get("publicKey")
    _require(isinstance(pem, str) and "-----BEGIN PUBLIC KEY-----" in pem,
             "verification-key-response-invalid")
    return {"kid": kid, "algorithm": "Ed25519", "publicKey": pem}


def fetch_verification_key(kid, api_key=None, *, timeout=10, opener=None):
    """GET the documented HighLevel verification-key endpoint for this exact kid.

    The endpoint is the key-discovery contract in EVENTS.md.  A caller-supplied
    opener makes the function fully offline-testable; production uses
    urllib.request.urlopen.  No bearer is sent when api_key is None.
    """
    kid = validate_kid(kid)
    _require(isinstance(timeout, (int, float)) and timeout > 0 and timeout <= 60,
             "invalid-timeout")
    headers = {"Accept": "application/json",
               "User-Agent": "skill87-webhook-bridge/1.0"}
    if api_key is not None:
        _require(isinstance(api_key, str) and len(api_key) > 0, "invalid-api-key")
        headers["Authorization"] = "Bearer " + api_key
    request = urllib.request.Request(verification_key_url(kid), headers=headers,
                                     method="GET")
    open_ = opener or urllib.request.urlopen
    try:
        with open_(request, timeout=timeout) as response:
            status = getattr(response, "status", None)
            if status is None:
                status = response.getcode()
            _require(status == 200, "verification-key-lookup-http-" + str(status))
            data = json.loads(response.read(200000).decode("utf-8"))
    except BridgeRefused:
        raise
    except urllib.error.HTTPError as exc:
        raise BridgeRefused("verification-key-lookup-http-" + str(exc.code)) from None
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        raise BridgeRefused("verification-key-lookup-unavailable") from None
    return _verification_key_record(data, kid)


def _verify_ed25519(public_key_pem, signature, raw):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        key = serialization.load_pem_public_key(public_key_pem.encode("ascii"))
        _require(isinstance(key, Ed25519PublicKey), "verification-key-wrong-type")
        key.verify(signature, raw)
    except BridgeRefused:
        raise
    except Exception:
        raise BridgeRefused("webhook-signature-invalid") from None


def evidence_ref(kid, raw):
    """The exact evidence reference ghl_ingress.verified_event() returns."""
    return "ghl:" + validate_kid(kid) + ":" + hashlib.sha256(validate_raw(raw)).hexdigest()


class VerifiedKeyring:
    """Discover, add and renew verification keys.

    A key is usable only when active is true and expiresAt is in the future.  A
    new or expired key is fetched again and stored only after the callback's
    signature verifies with the fetched key.  An inactive key stays refused and
    is never fetched.  A failed fetch or check leaves the file unchanged.
    """

    def __init__(self, path, *, fetch=None, api_key=None, ttl_days=DEFAULT_KEY_TTL_DAYS,
                 now=None):
        _require(isinstance(ttl_days, int) and 1 <= ttl_days <= 365, "invalid-ttl")
        self.path = Path(path)
        self.fetch = fetch or fetch_verification_key
        self.api_key = api_key
        self.ttl_days = ttl_days
        self.now = now or time.time

    def _load(self):
        if not self.path.exists():
            return {"keys": {}}
        doc = json.loads(self.path.read_text(encoding="utf-8"))
        _require(isinstance(doc, dict) and isinstance(doc.get("keys"), dict),
                 "verification-keyring-invalid")
        return doc

    def _write(self, doc):
        _ensure_directory(self.path.parent)
        tmp = self.path.with_name("." + self.path.name + ".tmp." + str(os.getpid())
                                  + "-" + str(time.time_ns()))
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(doc, stream, indent=2, sort_keys=True)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(str(tmp), 0o600)
            os.replace(str(tmp), str(self.path))
        finally:
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass

    def _locked(self):
        lock_path = self.path.with_name(self.path.name + ".lock")
        _ensure_directory(lock_path.parent)
        return _FileLock(lock_path)

    def ensure(self, kid, signature, raw):
        """Return {state, kid, record, evidenceRef}; add only after verifying."""
        kid = validate_kid(kid)
        signature_bytes = decode_signature(signature)
        raw = validate_raw(raw)
        with self._locked():
            doc = self._load()
            record = doc["keys"].get(kid)
            now = int(self.now())
            state = "added"
            if record is not None:
                _require(isinstance(record, dict)
                         and record.get("kid") == kid
                         and record.get("algorithm") == "Ed25519"
                         and isinstance(record.get("publicKey"), str),
                         "verification-key-record-invalid")
                _require(record.get("active") is True
                         and isinstance(record.get("expiresAt"), int),
                         "verification-key-inactive")
                if record["expiresAt"] > now:
                    _verify_ed25519(record["publicKey"], signature_bytes, raw)
                    return {"state": "present", "kid": kid, "record": record,
                            "evidenceRef": evidence_ref(kid, raw)}
                state = "refreshed"
            fetched = _verification_key_record(self.fetch(kid, self.api_key), kid)
            _verify_ed25519(fetched["publicKey"], signature_bytes, raw)
            record = {**(record or {}), **fetched, "active": True,
                      "expiresAt": now + self.ttl_days * 86400}
            doc["keys"][kid] = record
            self._write(doc)
            return {"state": state, "kid": kid, "record": record,
                    "evidenceRef": evidence_ref(kid, raw)}

    def refresh(self, attempts):
        """Renew keys close to expiry, so an install without traffic does not lapse.

        With no callback there is no signature to check, so only the identical
        public key is renewed, and an already expired key waits for a signed
        callback.  attempts maps kid to the last try, to retry at most hourly.
        """
        now = int(self.now())

        def due(kid, record):
            return (isinstance(record, dict) and record.get("kid") == kid
                    and record.get("algorithm") == "Ed25519" and record.get("active") is True
                    and isinstance(record.get("expiresAt"), int)
                    and now < record["expiresAt"] <= now + KEY_REFRESH_WINDOW_SECONDS)

        for kid, record in self._load()["keys"].items():
            if not due(kid, record) or now - attempts.get(kid, 0) < KEY_REFRESH_RETRY_SECONDS:
                continue
            attempts[kid] = now
            try:
                fetched = _verification_key_record(self.fetch(kid, self.api_key), kid)
            except Exception:
                continue  # The record stays as it was.
            # Fetched outside the lock so a slow lookup never delays a callback.
            with self._locked():
                doc = self._load()
                current = doc["keys"].get(kid)
                if due(kid, current) and current.get("publicKey") == fetched["publicKey"]:
                    current["expiresAt"] = now + self.ttl_days * 86400
                    self._write(doc)


class _FileLock:
    def __init__(self, path):
        self.path = Path(path)
        self.handle = None

    def __enter__(self):
        self.handle = self.path.open("a+")
        fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        try:
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        finally:
            self.handle.close()
        return False


def capture_document(raw, signature, kid, *, now=None):
    raw = validate_raw(raw)
    decode_signature(signature)
    validate_kid(kid)
    return {"schema": CAPTURE_SCHEMA,
            "receivedAt": int(time.time() if now is None else now),
            "kid": kid, "signature": signature, "contentType": "application/json",
            "rawSha256": hashlib.sha256(raw).hexdigest(), "rawLength": len(raw),
            "rawBodyB64": base64.b64encode(raw).decode("ascii")}


def capture_callback(capture_dir, raw, signature, kid, *, now=None):
    """Durably record the exact signed callback before any verification.

    One file per raw-body hash; a re-delivery returns the existing file without
    overwriting it.  The directory is 0700 and the file is 0600 (owner-only).
    """
    raw = validate_raw(raw)
    doc = capture_document(raw, signature, kid, now=now)
    directory = Path(capture_dir)
    _require(directory.is_absolute(), "capture-dir-not-absolute")
    _ensure_directory(directory)
    _require(directory.is_dir() and not directory.is_symlink(), "capture-dir-invalid")
    path = directory / ("webhook-" + doc["rawSha256"][:24] + ".json")
    if path.exists():
        old, old_raw = read_capture(path)
        _require(old["rawSha256"] == doc["rawSha256"] and old_raw == raw
                 and old["kid"] == kid and old["signature"] == signature,
                 "capture-conflict")
        return path
    payload = json.dumps(doc, separators=(",", ":"), sort_keys=True).encode("utf-8")
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.write(b"\n")
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        raise
    return path


def read_capture(path):
    """Validate a capture file's digest/length and return (document, raw bytes)."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    _require(isinstance(doc, dict) and doc.get("schema") == CAPTURE_SCHEMA,
             "capture-schema-invalid")
    try:
        raw = base64.b64decode(str(doc.get("rawBodyB64", "")).encode("ascii"),
                               validate=True)
    except Exception:
        raise BridgeRefused("capture-body-invalid") from None
    _require(0 < len(raw) <= MAX_BODY and doc.get("rawLength") == len(raw),
             "capture-length-invalid")
    _require(hashlib.sha256(raw).hexdigest() == doc.get("rawSha256"),
             "capture-digest-mismatch")
    validate_kid(doc.get("kid"))
    decode_signature(doc.get("signature"))
    _require(doc.get("contentType") == "application/json", "capture-content-type-invalid")
    return doc, raw


def bridge_capture(capture_path, keyring_path, *, enqueue=None, fetch=None, api_key=None,
                   now=None, ttl_days=DEFAULT_KEY_TTL_DAYS):
    """Route one captured vendor callback into the existing durable receiver.

    The signature must verify under the existing keyring key or under the exact
    key discovered for its kid.  Only after that is the exact raw callback handed
    to enqueue(raw, signature, kid) -- normally receiver.enqueue.  On any failure
    the capture file remains and neither the keyring nor receiver state changes.
    For the item-7 join use join_handoff() below; it exposes exactly the same
    verified bytes/signature/kid/key in a JSON-safe shape and never invents
    message or conversation observations.
    """
    doc, raw = read_capture(capture_path)
    keyring = VerifiedKeyring(keyring_path, fetch=fetch, api_key=api_key,
                              ttl_days=ttl_days, now=now)
    verified = keyring.ensure(doc["kid"], doc["signature"], raw)
    if enqueue is None:
        import receiver  # late import: the bridge is usable without receiver env
        enqueue = receiver.enqueue
    enqueue(raw, doc["signature"], doc["kid"])
    return {"status": "enqueued", "kid": doc["kid"],
            "keyState": verified["state"], "evidenceRef": verified["evidenceRef"],
            "captureSha256": doc["rawSha256"], "capturePath": str(capture_path),
            "rawLength": len(raw), "key": verified["record"]}

JOIN_HANDOFF_SCHEMA = "ats.skill87.webhook-join-handoff.v1"


def join_handoff(capture_path, keyring_path, *, fetch=None, api_key=None, now=None,
                 ttl_days=DEFAULT_KEY_TTL_DAYS):
    """Verified callback material for item 7's signed inbound join.

    This is NOT a join: it adds no message/conversation/permission/ownership
    observation.  It returns the exact verified callback so the caller can pass
    the fields to joinSignedInboundMessage():
      rawBody (string) / rawBodyB64  -> VerifySignedInboundInput.rawBody
      signature, kid, key             -> VerifySignedInboundInput.signature/kid/key
      webhookEvidenceRef              -> expected evidence ref
    """
    doc, raw = read_capture(capture_path)
    verified = VerifiedKeyring(keyring_path, fetch=fetch, api_key=api_key,
                               ttl_days=ttl_days, now=now).ensure(
        doc["kid"], doc["signature"], raw)
    try:
        raw_text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise BridgeRefused("callback-not-utf8-json") from None
    return {"schema": JOIN_HANDOFF_SCHEMA, "rawBody": raw_text,
            "rawBodyB64": doc["rawBodyB64"], "signature": doc["signature"],
            "kid": doc["kid"], "key": verified["record"],
            "webhookEvidenceRef": verified["evidenceRef"],
            "captureSha256": doc["rawSha256"], "keyState": verified["state"]}

PERMISSION_FIELDS = ("locationId", "contactId", "conversationId", "receivingNumber",
                     "replyPermitted", "globalDnd", "smsDnd", "locationSuppressed",
                     "smsOptOut", "observedAtMs")
OWNERSHIP_FIELDS = ("locationId", "contactId", "conversationId", "receivingNumber",
                    "owner", "observedAtMs")


def capture_directory():
    """Private capture directory: explicit override or under the private state dir."""
    configured = os.environ.get("AD_TO_TEXT_WEBHOOK_CAPTURE_DIR")
    if configured:
        return Path(configured)
    from provider_feed import state_dir
    return state_dir() / "webhook-captures"


def capture_path(capture_dir, raw):
    raw = validate_raw(raw)
    return Path(capture_dir) / ("webhook-" + hashlib.sha256(raw).hexdigest()[:24] + ".json")


def _pick(record, fields, label):
    _require(isinstance(record, dict), label + "-invalid")
    missing = [name for name in fields if name not in record]
    _require(not missing, label + "-missing-" + (missing[0] if missing else "field"))
    return {name: record[name] for name in fields}


def signed_inbound_payload(handoff, observed, *, now_ms=None, original=None):
    """Build the inner SignedInboundPayload for the CC events/inbound envelope.

    The route is never supplied: CC resolves it from the current ats_routes
    report.  The body contains only the item-7 contract fields (plus the
    connection layer adds serviceScope/requestNonce inside the signed JSON).
    Message record JSON null optionals that the callback did not have are
    omitted (JS undefined-equivalent) and a string webhook 'type' field is
    never sent as a message record field; numeric 2/20 is preserved.
    """
    _require(isinstance(handoff, dict) and handoff.get("schema") == JOIN_HANDOFF_SCHEMA,
             "join-handoff-schema-invalid")
    _require(isinstance(observed, dict), "signed-inbound-observations-missing")
    for name in ("message", "conversation", "permission", "ownership"):
        _require(isinstance(observed.get(name), dict), "signed-inbound-" + name + "-missing")

    message = observed["message"]
    conversation = observed["conversation"]
    _require(isinstance(message.get("evidenceRef"), str) and message["evidenceRef"].strip()
             and type(message.get("observedAtMs")) is int,
             "signed-inbound-message-observation-invalid")
    _require(isinstance(conversation.get("evidenceRef"), str)
             and conversation["evidenceRef"].strip()
             and type(conversation.get("observedAtMs")) is int,
             "signed-inbound-conversation-observation-invalid")
    _require(isinstance(message.get("record"), dict), "signed-inbound-message-record-invalid")
    _require(isinstance(conversation.get("record"), dict), "signed-inbound-conversation-record-invalid")

    record = message["record"]
    clean_record = {}
    for key, value in record.items():
        if value is None and not (isinstance(original, dict) and key in original
                                  and original.get(key) is None):
            continue
        clean_record[key] = value
    if isinstance(clean_record.get("type"), str):
        clean_record.pop("type")
    conv = conversation["record"]
    _require(all(name in conv for name in ("id", "locationId", "contactId")),
             "signed-inbound-conversation-record-invalid")

    references = [message["evidenceRef"], conversation["evidenceRef"]]
    delivery = observed.get("delivery")
    if delivery is not None:
        _require(isinstance(delivery, dict) and isinstance(delivery.get("evidenceRef"), str)
                 and delivery["evidenceRef"].strip(), "signed-inbound-delivery-invalid")
        references.append(delivery["evidenceRef"])
    _require(len(references) == len(set(references)), "signed-inbound-evidence-not-distinct")

    body = {
        "rawBody": handoff["rawBody"], "signature": handoff["signature"],
        "kid": handoff["kid"],
        "message": {"evidenceRef": message["evidenceRef"],
                    "observedAtMs": message["observedAtMs"], "record": clean_record},
        "conversation": {"evidenceRef": conversation["evidenceRef"],
                         "observedAtMs": conversation["observedAtMs"],
                         "record": {name: conv[name] for name in ("id", "locationId", "contactId")}},
        "permission": _pick(observed["permission"], PERMISSION_FIELDS, "signed-inbound-permission"),
        "ownership": _pick(observed["ownership"], OWNERSHIP_FIELDS, "signed-inbound-ownership"),
    }
    ownership = observed["ownership"]
    # Keep activeAgentId for every owner so CC can reject conflicting ownership
    # (owner none with an active agent) instead of the conflict being dropped here.
    if ownership.get("activeAgentId") is not None:
        body["ownership"]["activeAgentId"] = ownership["activeAgentId"]
    if delivery is not None:
        body["delivery"] = delivery
    if now_ms is not None:
        body["nowMs"] = int(now_ms)
    return body


SIGNED_INBOUND_ENVELOPE_SCHEMA = "ats.ghl.signed-inbound-envelope.v1"
SIGNED_INBOUND_PAYLOAD_REQUIRED = ("rawBody", "signature", "kid", "message", "conversation",
                                   "permission", "ownership")
SIGNED_INBOUND_PAYLOAD_FIELDS = frozenset(SIGNED_INBOUND_PAYLOAD_REQUIRED) | {"delivery", "nowMs"}


def signed_inbound_envelope(payload):
    """Wrap the inner payload in the strict events/inbound marker envelope.

    CC's EVENT /api/ad-to-text/events/inbound handler recognises only this exact
    schema and routes the nested signedInbound object to acceptSignedInbound.
    connection.post() adds serviceScope/requestNonce and signs the actual
    'events/inbound' action; no signed-inbound URL or isolation.ACTIONS change.
    """
    _require(isinstance(payload, dict), "signed-inbound-payload-invalid")
    _require(set(payload) <= SIGNED_INBOUND_PAYLOAD_FIELDS,
             "signed-inbound-payload-unexpected-field")
    _require(set(SIGNED_INBOUND_PAYLOAD_REQUIRED) <= set(payload),
             "signed-inbound-payload-missing-field")
    return {"schema": SIGNED_INBOUND_ENVELOPE_SCHEMA, "signedInbound": payload}

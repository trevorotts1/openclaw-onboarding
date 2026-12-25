#!/usr/bin/env python3
"""Owner approval requests: the ONE path every approval kind goes through.

Why this exists: a write gate (Skill 44 safety_gate.py) needs CAF_APPROVAL_ID, the id of an
approval record that only Command Center can mint. The owner can say yes anywhere and
any one of them works: (1) a reply in the chat they are already using (Telegram, the OpenClaw Mac
or web chat, SMS, WhatsApp or any other channel), (2) a button in Telegram, (3) the optional link
to Command Center. The agent never sends the owner back to Command Center to approve. The agent delivers
the review material INTO the chat (the copy text inline, wireframe / mockup images or a PDF
attached) so the owner never has to leave the conversation to see what they are approving.

    request        register a PENDING request with Command Center (POST), get the owner's link back
    message        print the owner-facing message: plain summary, preview inline, three ways to approve
    deliver        send that message (and the attachments) into the owner's chat through the gateway
    chat-decision  the owner answered in chat: hand Command Center the inbound message reference
    status         ask Command Center what happened (GET); once approved, hand back the approval id
    wait           poll status until approved / changes requested / expired / timeout
    pending        list the requests still waiting on the owner (local state, no network)

THE AGENT NEVER MINTS APPROVAL. A chat reply becomes a record because `chat-decision` gives
Command Center the reference of the real inbound message plus the relayed consent (verbatim text,
sender, time); Command Center stores it (class recorded_consent_not_cryptographically_sealed) with
approver, channel and timestamp for the audit trail, and does not reject a non-Command-Center source. This script cannot create an approval and
the agent's own text is never one. The approval id it hands back is looked up from Command Center
(and re-read with a GET after a chat decision); the write gate still fetches and verifies the
record itself, so a made-up id approves nothing. Something already approved is never asked again.

Every approval message carries "Code: <first 6 characters of the request id>" so a chat reply binds
to the right request when more than one is waiting.

Environment: MISSION_CONTROL_URL (https, or http on loopback) and MC_API_TOKEN.
State: ~/.openclaw/data/owner-approvals/<request_id>.json (override OWNER_APPROVAL_STATE_DIR).
Gateway send command: `openclaw` (override OWNER_APPROVAL_SEND_CMD); Telegram target from
--target or OWNER_APPROVAL_TELEGRAM_TARGET.

Exit codes: 0 ok / approved, 2 usage or configuration, 3 pending (status/wait), 4 changes
requested, 5 expired or revoked, 6 Command Center unreachable or refused (fail closed),
7 Command Center refused a chat decision with a reason (relay it plainly and ask again in the same chat; the link is optional).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ── The wire contract (change here, nowhere else) ────────────────────────────
REQUEST_PATH = "/api/approval-requests"                    # POST: create a pending request
STATUS_PATH = "/api/approval-requests/{request_id}"        # GET: status, short_code, approve_by, minted approval id
APPROVAL_PATH = "/api/launch-approvals/{approval_id}"        # GET: the minted yes itself: active, expires_at
CHAT_DECISION_PATH = "/api/approval-requests/{request_id}/chat-decision"  # POST: owner answered in chat
_LOOPBACK = ("localhost", "127.0.0.1", "::1")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,128}$")

# Response field spellings Command Center may use; first present wins.
_F_REQUEST_ID = ("request_id", "requestId", "id")
_F_URL = ("approval_url", "approvalUrl", "path")
_F_APPROVAL_ID = ("approval_id", "approvalId")
_F_STATUS = ("status", "state")

EXIT_OK, EXIT_USAGE, EXIT_PENDING, EXIT_CHANGES, EXIT_EXPIRED, EXIT_CC = 0, 2, 3, 4, 5, 6
EXIT_REFUSED = 7

#: Every approval kind Command Center mints. Each one travels the same request / deliver /
#: chat-decision / wait path; none implies another.
KINDS = ("plan_build", "paid_asset_budget", "publish", "automation_write", "design_board",
         "pin_rotation", "stub_render", "email_deploy", "qc_session",
         "traffic_routing", "paid_launch", "report_delivery", "copy")
#: Channels the helper itself can DELIVER a request into (it has a send command or posts in place).
CHANNELS = ("telegram", "webchat")
#: Any channel the owner may answer in (Telegram, the OpenClaw Mac or web chat, SMS, WhatsApp, ...).
#: Approval from any channel is valid; the channel is recorded for the audit trail, never rejected.
_CHANNEL_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
DECISIONS = ("approve", "changes")
#: The owner's answer "may one person go through this follow-up more than once?", in the owner's words
#: (Command Center shows the same two lines). The other PLAN MODE answer is always "draft".
RE_ENTRY = {"ONCE": "Re-entry: one person can go through it once.",
            "ALLOW-MULTIPLE": "Re-entry: one person can go through it more than once."}
_TEXT_SUFFIXES = (".txt", ".md", ".markdown", ".json", ".csv", ".html", ".htm")
_MEDIA_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf")
_REF_RE = re.compile(r"^([a-z0-9_-]{1,32}):[^:\s]{1,128}:[^:\s]{1,128}$")


def _channel_slug(value: str) -> str:
    """argparse type: any lowercase channel slug is accepted (audit record, not a gate)."""
    v = str(value or "").strip().lower()
    if not _CHANNEL_RE.fullmatch(v):
        raise argparse.ArgumentTypeError("channel must be a short lowercase name such as telegram, webchat, sms, whatsapp.")
    return v
PREVIEW_INLINE_LIMIT = 6000

_STATUS_MAP = {
    "pending": "pending", "awaiting": "pending", "open": "pending", "requested": "pending",
    "approved": "approved", "granted": "approved",
    "changes_requested": "changes_requested", "changes-requested": "changes_requested",
    "request_changes": "changes_requested", "rejected": "changes_requested",
    "declined": "changes_requested",
    "expired": "expired", "revoked": "expired", "cancelled": "expired", "canceled": "expired",
}


class ApprovalError(RuntimeError):
    """Configuration problem or Command Center failure (always fail closed)."""


class ApprovalHTTPError(ApprovalError):
    """Command Center answered with an HTTP error; keeps the status and the stated reason."""

    def __init__(self, message: str, code: int, reason: str = ""):
        super().__init__(message)
        self.code = code
        self.reason = reason


def _first(d: dict, names: tuple):
    for n in names:
        if isinstance(d, dict) and d.get(n) not in (None, ""):
            return d[n]
    return None


def _config() -> tuple[str, str]:
    base = os.environ.get("MISSION_CONTROL_URL", "").strip().rstrip("/")
    token = os.environ.get("MC_API_TOKEN", "").strip()
    parts = urllib.parse.urlsplit(base)
    if not (base and token and parts.hostname and (
            parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in _LOOPBACK))):
        raise ApprovalError("Command Center is not configured: set MISSION_CONTROL_URL "
                            "(https, or http on loopback) and MC_API_TOKEN.")
    return base, token


def _safe_http():
    """shared-utils/safe_http.py: a key never follows a redirect. A box whose shared-utils is older gets the same in short."""
    import importlib.util, os, pathlib, types
    roots = [*pathlib.Path(globals().get("__file__") or "/").resolve().parents,
             pathlib.Path(os.path.expanduser("~/.openclaw/skills")), pathlib.Path("/data/.openclaw/skills")]
    for helper in (r / "shared-utils" / "safe_http.py" for r in roots):
        if helper.is_file():
            spec = importlib.util.spec_from_file_location("safe_http", helper)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

    class Refuse(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    def open_keyed(request, *args, context=None, **kwargs):
        https = urllib.request.HTTPSHandler(context=context)
        return urllib.request.build_opener(Refuse, https).open(request, *args, **kwargs)

    def open_download(request, *args, **kwargs):
        for name in set(request.headers) - {"User-agent", "Accept", "Range"}:
            request.add_unredirected_header(name, request.headers.pop(name))
        return urllib.request.urlopen(request, *args, **kwargs)
    return types.SimpleNamespace(open_keyed=open_keyed, open_download=open_download)

_open_keyed = _safe_http().open_keyed


def _cc_host_header(url):
    """{"Host": <public host>} for a loopback Command Center call on a box whose
    tenant registry has no loopback entry (else the call gets 403
    unverified_tenant_registration), or {}. Uses shared-utils/cc_loopback_host.py;
    when that is not found, no Host is sent (the old behaviour). Never raises."""
    fn = getattr(_cc_host_header, "_fn", None)
    if fn is None:
        fn = lambda _url: {}  # noqa: E731
        import importlib.util, os, pathlib
        roots = [*pathlib.Path(__file__).resolve().parents,
                 pathlib.Path(os.path.expanduser("~/.openclaw/skills")), pathlib.Path("/data/.openclaw/skills")]
        for helper in (r / "shared-utils" / "cc_loopback_host.py" for r in roots):
            if helper.is_file():
                try:
                    spec = importlib.util.spec_from_file_location("cc_loopback_host", helper)
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    fn = mod.host_header_for
                except Exception:
                    pass
                break
        _cc_host_header._fn = fn
    try:
        return fn(url)
    except Exception:
        return {}


def _call(method: str, path: str, body: dict | None = None) -> dict:
    base, token = _config()
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    headers.update(_cc_host_header(base))
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        timeout = int(os.environ.get("CC_BOARD_TIMEOUT") or 10)
        with _open_keyed(req, timeout=timeout) as resp:
            out = json.loads(resp.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as exc:
        reason = ""
        try:
            payload = json.loads(exc.read().decode("utf-8", "replace") or "{}")
            if isinstance(payload, dict):
                reason = str(payload.get("reason") or payload.get("error") or payload.get("message") or "")[:500]
        except (OSError, ValueError):
            pass
        raise ApprovalHTTPError(f"Command Center answered HTTP {exc.code} for {method} {path}.",
                                exc.code, reason)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise ApprovalError(f"Command Center could not be reached ({type(exc).__name__}).")
    return out if isinstance(out, dict) else {}


def _abs_url(url: str) -> str:
    if url.startswith("/"):
        base, _ = _config()
        return base + url
    return url


# ── State (one small file per request, so reminders and resumes find the link) ─
def _state_dir() -> Path:
    d = Path(os.environ.get("OWNER_APPROVAL_STATE_DIR")
             or Path.home() / ".openclaw" / "data" / "owner-approvals")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _state_path(request_id: str) -> Path:
    if not _ID_RE.match(request_id or ""):
        raise ApprovalError("request id is missing or malformed.")
    return _state_dir() / f"{request_id}.json"


def _load(request_id: str) -> dict:
    p = _state_path(request_id)
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def _save(rec: dict) -> None:
    p = _state_path(rec["request_id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, indent=2, sort_keys=True))
    os.replace(tmp, p)


def _idem_key(a: dict) -> str:
    raw = "|".join(str(a.get(k, "")) for k in ("kind", "location_id", "action", "object_key", "plan_sha256"))
    if a.get("plan_answers"):       # another answer is another question, not a reuse of the last yes
        raw += "|" + a["plan_answers"]["reentry"]
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def _ahead(iso, unknown: bool) -> bool:
    """True while that time is still to come; `unknown` when no readable time was saved."""
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")) > datetime.now(timezone.utc)
    except (TypeError, ValueError):
        return unknown


def _usable(rec: dict) -> dict:
    """The saved request as Command Center knows it now, or {} when it can no longer give a yes.

    Without an answer the saved times decide: a yes with no known end is not a yes, while a question
    with no known end is still a question.
    """
    try:
        rec = check_status(rec["request_id"])
    except ApprovalError:
        pass
    if rec["status"] == "approved":
        return rec if _ahead(rec.get("approval_expires_at"), unknown=False) else {}
    return rec if rec["status"] == "pending" and _ahead(rec.get("expires_at"), unknown=True) else {}


def _find_open(idem: str) -> dict:
    for p in sorted(_state_dir().glob("*.json")):
        try:
            rec = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if rec.get("idem") == idem and rec.get("status") in ("pending", "approved"):
            rec = _usable(rec)
            if rec:
                return rec
    return {}


# ── Preview material (copy inline, images and PDFs attached) ─────────────────
def collect_preview(files: list) -> tuple[str, list]:
    """Split --preview-file paths into inline text and attachments (images / PDF).

    Text-like files (.txt .md .json .html ...) are read and shown inline in the chat; images and
    PDFs are attached with the message. Anything else is refused by name so a review item is never
    silently left out of what the owner sees.
    """
    texts, attachments = [], []
    for raw in files or []:
        path = Path(str(raw)).expanduser()
        if not path.is_file():
            raise ApprovalError(f"preview file {str(raw)[:80]!r} does not exist.")
        suffix = path.suffix.lower()
        if suffix in _MEDIA_SUFFIXES:
            attachments.append(str(path.resolve()))
        elif suffix in _TEXT_SUFFIXES or suffix == "":
            texts.append(path.read_text(errors="replace").strip())
        else:
            raise ApprovalError(f"preview file {path.name!r} is not text, an image or a PDF; "
                                "convert it so the owner can see it in chat.")
    return "\n\n".join(t for t in texts if t)[:PREVIEW_INLINE_LIMIT], attachments


def copy_words(files: list, plan_sha256: str) -> str:
    """Kind `copy`: the page's words, whole and unchanged. A yes counts only for the words the owner was shown,
    so exactly one text file is taken and --plan-sha256 must be the sha256 of its bytes."""
    path = Path(str(files[0])).expanduser() if len(files or []) == 1 else None
    if path is None or not path.is_file() or path.suffix.lower() in _MEDIA_SUFFIXES:
        raise ApprovalError("kind copy needs exactly one --preview-file: the text file with the page's words.")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != str(plan_sha256).strip().lower().removeprefix("sha256:"):
        raise ApprovalError(f"--plan-sha256 is not the sha256 of {path.name}: the owner would be shown other words "
                            "than the ones being approved. Hash the file as it is now and ask again.")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ApprovalError(f"{path.name} is not UTF-8 text; save it as UTF-8, hash it and ask again.")


def _chat_preview(kind: str, text: str) -> str:
    """What fits in one chat message. Page words cut here are never cut silently."""
    if kind != "copy" or len(text) <= PREVIEW_INLINE_LIMIT:
        return text
    return (text[:PREVIEW_INLINE_LIMIT].rstrip() + "\n\n(These are not all the words. Please read all of them "
            "on the Command Center link below before you answer.)")


def normalize_view_urls(items: list, legacy_preview_url: str = "") -> list:
    """Parse repeatable --view-url values ("Label=https://..." or a bare https URL) into labeled links.

    These are where the content actually lives (the Google Sheet, a Google Doc, a PDF, the Command Center
    preview). Only http(s) links are accepted; the older single --preview-url is kept as "Full preview".
    """
    out = []
    for raw in list(items) + ([legacy_preview_url] if legacy_preview_url else []):
        raw = str(raw).strip()
        label, sep, url = raw.partition("=")
        if not sep or "://" in label:
            label, url = ("Full preview" if raw == legacy_preview_url else "View it here"), raw
        label, url = label.strip() or "View it here", url.strip()
        if not re.match(r"^https?://[^\s]+$", url):
            raise ApprovalError(f"view link {url[:60]!r} is not an http(s) link.")
        if url not in [v["url"] for v in out]:
            out.append({"label": label[:80], "url": url})
    return out


def short_code(request_id: str) -> str:
    """The code that binds a chat reply to one request: first six characters of the request id."""
    return str(request_id)[:6]


# ── Operations ───────────────────────────────────────────────────────────────
def request_approval(*, kind: str, location_id: str, action: str, object_key: str,
                     plan_sha256: str, summary: str, preview_text: str = "",
                     preview_url: str = "", skill: str = "", requested_by: str = "agent",
                     title: str = "", valid_until: str = "", owner_hours: int = 0,
                     attachments: list | None = None, view_urls: list | None = None,
                     dry_run: bool = False, cap_minor: int = 0, currency: str = "", re_entry: str = "") -> dict:  # BOX-HOTFIX 20261211: paid_asset_budget needs a cap
    """Register a pending request (idempotent for the same plan) and return its record.

    dry_run=True sends the same body with `dry_run: true`: Command Center runs
    every check and answers the verdict WITHOUT writing an approval or messaging
    anybody. Nothing is saved on this box either. The selftest walks every kind
    through this same function in that mode.
    """
    if not (kind and action and plan_sha256 and summary):
        raise ApprovalError("kind, action, plan_sha256 and summary are required.")
    if kind not in KINDS:
        raise ApprovalError(f"unknown approval kind {kind!r}; use one of {', '.join(KINDS)}.")
    if re_entry and (kind != "plan_build" or re_entry not in RE_ENTRY):
        raise ApprovalError("re_entry goes with kind plan_build only and is ONCE or ALLOW-MULTIPLE.")
    pv = {}
    if preview_text:
        pv["text"] = preview_text
    views = normalize_view_urls(view_urls or [], preview_url)
    if views:
        pv["links"] = [{"label": v["label"], "url": v["url"]} for v in views]
    body = {"kind": kind, "location_id": location_id, "action": action,
            "object_key": object_key, "plan_sha256": plan_sha256,
            "title": (title or summary)[:200], "summary": summary[:4000],
            "requested_by": requested_by}
    if pv:
        body["preview"] = pv
    if cap_minor:  # BOX-HOTFIX 20261211: Command Center requires cap_minor + currency for paid_asset_budget and refuses them for every other kind
        body["cap_minor"] = int(cap_minor)
        body["currency"] = currency or "USD"
    if re_entry:                    # the two PLAN MODE answers Skill 44 checks before it builds a follow-up
        body["plan_answers"] = {"publish": "DRAFT", "reentry": re_entry}
    if valid_until:
        body["valid_until"] = valid_until
    if owner_hours:
        body["expires_at"] = (datetime.now(timezone.utc) + timedelta(hours=owner_hours)).isoformat(timespec="seconds")
    def ask() -> dict:
        try:
            return _call("POST", REQUEST_PATH, body)
        except ApprovalHTTPError as exc:
            if exc.reason != "invalid_kind":
                raise
            raise ApprovalHTTPError(
                f"This box's Command Center is an older version: it cannot ask the owner for a {kind!r} approval yet. "
                "Nothing was asked and nothing was approved. Update Command Center, then ask again.",
                exc.code, exc.reason) from None

    if dry_run:
        # Dry: Command Center checks the whole body and writes nothing. No state file here either.
        body["dry_run"] = True
        resp = ask()
        return {"dry_run": True, "accepted": bool(resp.get("accepted")), "kind": kind,
                "server": resp}
    idem = _idem_key(body)
    existing = _find_open(idem)
    if existing:                       # same plan, still waiting or a yes that still counts: never ask twice
        existing["reused"] = True
        return existing
    resp = ask()
    rid = _first(resp, _F_REQUEST_ID) or _first(resp.get("request", {}) if isinstance(resp.get("request"), dict) else {}, _F_REQUEST_ID)
    url = _first(resp, _F_URL) or _first(resp.get("request", {}) if isinstance(resp.get("request"), dict) else {}, _F_URL)
    if not rid or not url:
        raise ApprovalError("Command Center did not return a request id and an approval link.")
    if _load(str(rid)).get("status") == "expired":
        raise ApprovalError("This box's Command Center is an older version: it handed back a request that has run out "
                            "or was taken back. Nothing was asked. Update Command Center, then ask again.")
    rec = {"request_id": str(rid), "approval_url": _abs_url(str(url)), "status": "pending",
           "approval_id": None, "idem": idem, "location_id": location_id, "object_key": object_key,
           "plan_sha256": plan_sha256, "created_at": _now(), "expires_at": resp.get("expires_at"), "last_reminded_at": None,
           "summary": summary, "preview_text": _chat_preview(kind, preview_text), "preview_url": preview_url,
           "attachments": list(attachments or []), "view_urls": views, "short_code": short_code(str(rid)),
           "kind": kind, "action": action, "skill": skill}
    if re_entry:
        rec["re_entry"] = re_entry
    _save(rec)
    rec["reused"] = False
    return rec


def check_status(request_id: str) -> dict:
    """Ask Command Center for the current answer; record it; return the state record."""
    rec = _load(request_id) or {"request_id": request_id}
    resp = _call("GET", STATUS_PATH.format(request_id=urllib.parse.quote(request_id, safe="")))
    rec = _absorb(rec, request_id, resp)
    if rec["status"] == "approved":
        # The request stays "approved" for good; only the approval record knows a yes that ran out or was taken back.
        try:
            yes = _call("GET", APPROVAL_PATH.format(approval_id=rec["approval_id"]))
        except ApprovalError:
            return rec
        if yes.get("expires_at"):
            rec["approval_expires_at"] = str(yes["expires_at"])
        if yes.get("active") is False:
            rec.update(status="expired", approval_id=None)
        _save(rec)
    return rec


def _absorb(rec: dict, request_id: str, resp: dict) -> dict:
    """Fold a Command Center answer into the state record. Approval needs a usable approval id."""
    raw = str(_first(resp, _F_STATUS) or "").strip().lower()
    status = _STATUS_MAP.get(raw)
    if status is None:
        raise ApprovalError(f"Command Center returned an unknown status {raw!r}; treating as not approved.")
    rec.update(request_id=request_id, status=status, checked_at=_now())
    url = _first(resp, _F_URL)
    if url:
        rec["approval_url"] = _abs_url(str(url))
    if resp.get("short_code"):
        rec["short_code"] = str(resp["short_code"])
    if resp.get("approve_by"):
        rec["approve_by"] = str(resp["approve_by"])
    if resp.get("expires_at"):
        rec["expires_at"] = str(resp["expires_at"])
    note = resp.get("decision_note") or resp.get("note") or ""
    if note:
        rec["note"] = str(note)
    aid = _first(resp, _F_APPROVAL_ID)
    if status == "approved":
        if not aid or not re.match(r"^[A-Za-z0-9_-]{8,128}$", str(aid)):
            raise ApprovalError("Status says approved but no usable approval id came back; not proceeding.")
        rec["approval_id"] = str(aid)
    else:
        rec["approval_id"] = None
    _save(rec)
    return rec


def chat_decision(request_id: str, *, decision: str, channel: str, source_message_ref: str,
                  note: str = "", verbatim_text: str = "", sender_ref: str = "",
                  received_at: str = "") -> dict:
    """The owner answered in chat, on any channel. Give Command Center the inbound message reference
    plus the relayed consent (verbatim text, sender, time); Command Center stores it as an audit
    record (approver, channel, timestamp). The agent's own sentence is never the approval.

    source_message_ref is "<channel>:<chat_or_session_id>:<message_id>" of the INBOUND message.
    Raises ApprovalHTTPError on a refusal so the caller can ask again in the same chat.
    """
    if decision not in DECISIONS:
        raise ApprovalError(f"decision must be one of {', '.join(DECISIONS)}.")
    channel = str(channel or "").strip().lower()
    if not _CHANNEL_RE.fullmatch(channel):
        raise ApprovalError("channel must be a short lowercase name such as telegram, webchat, sms, whatsapp.")
    m = _REF_RE.match(source_message_ref or "")
    if not m or m.group(1) != channel:
        raise ApprovalError("source message reference must look like <channel>:<chat_or_session_id>:<message_id> "
                            "and match --channel; it is the owner's real inbound message, never made up.")
    rec = _load(request_id) or {"request_id": request_id}
    if rec.get("status") == "approved" and rec.get("approval_id") and _usable(rec):
        rec["already_approved"] = True            # never ask, or record, something already approved
        return rec
    body = {"decision": decision, "channel": channel, "source_message_ref": source_message_ref,
            "verification_class": "recorded_consent_not_cryptographically_sealed",
            "received_at": received_at or _now()}
    if verbatim_text:
        body["verbatim_text"] = verbatim_text[:2000]
    if sender_ref:
        body["sender_ref"] = sender_ref[:128]
    if note:
        body["note"] = note[:2000]
    resp = _call("POST", CHAT_DECISION_PATH.format(request_id=urllib.parse.quote(request_id, safe="")), body)
    raw = str(_first(resp, _F_STATUS) or "").strip().lower()
    mapped = _STATUS_MAP.get(raw)
    if decision == "approve" and mapped != "approved":
        raise ApprovalError(f"Command Center answered {raw!r} to an approval; treating as not approved.")
    if mapped == "approved":
        # Trust nothing but Command Center's own record: read it back before handing out an id.
        rec = check_status(request_id)
        if rec["status"] != "approved":
            raise ApprovalError("Command Center did not confirm the approval on read-back; not proceeding.")
        return rec
    if note:
        rec["note"] = note
    rec = _absorb(rec, request_id, dict(resp, status=raw or "changes_requested"))
    return rec


def _ways_to_approve(rec: dict) -> list:
    """The three ways to answer. The LAST line is the exact reply, so the message
    always ends with something the client can do (PLAIN_STOP_MESSAGE_V1's rule)."""
    code = rec.get("short_code") or short_code(rec.get("request_id", ""))
    link = rec.get("approval_url") or "(link missing: re-run `request`)"
    return [
        "Answer wherever you are. Any one of these works (a reply in this chat counts):",
        f'1. Reply right here: "approve" (or "yes"), or "changes: <what to change>".',
        "2. Tap the Approve or Ask for changes button under this message (Telegram).",
        f"3. Optional: open Command Center: {link}",
        "",
        f"Code: {code}",
        'Reply "approve" here, or reply "changes: what to change".',
    ]


def owner_message(rec: dict, *, reminder: bool = False, chat_said_approved: bool = False,
                  refusal: str = "", source_problem: str = "") -> str:
    """The text the agent sends the owner: the material inline, three ways to answer, the code."""
    lines = []
    if refusal:
        lines.append("I could not record your reply yet. " + refusal.strip())
        lines.append("Please reply right here with 'approve <code>' (or 'changes: ...') and I will record it. "
                     "The button or link below is an optional extra.")
    elif chat_said_approved:
        lines.append("Got it, I recorded your approval (Code " +
                     (rec.get("short_code") or short_code(rec.get("request_id", ""))) + ").")
    elif reminder:
        lines.append("A quick reminder: this is still waiting for your OK.")
    else:
        lines.append("I have something ready for your OK.")
    if rec.get("summary"):
        lines += ["", "What will happen:", str(rec["summary"]).strip()]
    if rec.get("re_entry"):
        lines += ["", "Follow-up: drafted only, not switched on.", RE_ENTRY[rec["re_entry"]]]
    if rec.get("preview_text"):
        lines += ["", "Preview:", str(rec["preview_text"]).strip()]
    atts = [Path(a).name for a in rec.get("attachments") or []]
    if atts:
        lines += ["", "Attached for you to look at: " + ", ".join(atts)]
    views = rec.get("view_urls") or ([{"label": "Full preview", "url": rec["preview_url"]}] if rec.get("preview_url") else [])
    if views:
        lines += [""] + [f"View it here ({v['label']}): {v['url']}" if v["label"] != "View it here"
                         else f"View it here: {v['url']}" for v in views]
    if source_problem:
        lines += ["", source_problem.strip()]
    lines += [""] + _ways_to_approve(rec)
    return "\n".join(lines)


def chat_buttons(rec: dict) -> dict:
    """Telegram button presentation: the tap comes back as an ordinary inbound owner message."""
    code = rec.get("short_code") or short_code(rec.get("request_id", ""))
    return {"buttons": [{"label": "Approve", "value": f"approve {code}"},
                        {"label": "Ask for changes", "value": f"changes {code}:"}]}


def send_command(rec: dict, *, channel: str, target: str, account: str = "", buttons: bool = True,
                 reminder: bool = False, dry_run: bool = False, source_problem: str = "") -> list:
    """The gateway send command that puts the review material in the owner's chat.

    Telegram goes out through `openclaw message send` with the attachments as --media. The OpenClaw
    chat app is the conversation the agent is already in, so webchat has no send command: the agent
    posts owner_message(...) and attaches the listed files in its own reply (returns []).
    """
    if channel != "telegram":
        return []
    if not target:
        raise ApprovalError("telegram delivery needs --target (the owner's chat id) or OWNER_APPROVAL_TELEGRAM_TARGET.")
    cmd = shlex.split(os.environ.get("OWNER_APPROVAL_SEND_CMD", "openclaw")) + [
        "message", "send", "--channel", "telegram", "--target", target,
        "--message", owner_message(rec, reminder=reminder, source_problem=source_problem)]
    if account:
        cmd += ["--account", account]
    for media in rec.get("attachments") or []:
        cmd += ["--media", media]
    if buttons:
        cmd += ["--presentation", json.dumps(chat_buttons(rec))]
    if dry_run:
        cmd.append("--dry-run")
    return cmd


def deliver(rec: dict, *, channel: str, target: str = "", account: str = "", reminder: bool = False,
            dry_run: bool = False, source_problem: str = "") -> dict:
    """Send the approval message into the owner's chat. Returns {delivered, command?, text, attachments}."""
    target = target or os.environ.get("OWNER_APPROVAL_TELEGRAM_TARGET", "")
    text = owner_message(rec, reminder=reminder, source_problem=source_problem)
    out = {"channel": channel, "text": text, "attachments": list(rec.get("attachments") or [])}
    cmd = send_command(rec, channel=channel, target=target, account=account, reminder=reminder,
                       dry_run=dry_run, source_problem=source_problem)
    if not cmd:
        out.update(delivered=False, note="webchat: post this text and attach the listed files in your reply.")
        return out
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if res.returncode != 0 and "--presentation" in cmd:        # buttons unsupported here: send without them
        cmd = send_command(rec, channel=channel, target=target, account=account, buttons=False,
                           reminder=reminder, dry_run=dry_run, source_problem=source_problem)
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        out["buttons"] = False
    if res.returncode != 0:
        raise ApprovalError("the chat message could not be sent (the gateway refused it); "
                            "tell the owner plainly and send the Command Center link in your reply.")
    out.update(delivered=True, dry_run=dry_run)
    if rec.get("request_id"):
        rec["delivered_at"] = _now()
        _save({k: v for k, v in rec.items() if k not in ("reused", "already_approved")})
    return out


def list_pending() -> list:
    rows = []
    for p in sorted(_state_dir().glob("*.json")):
        try:
            rec = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if rec.get("status") == "pending":
            rows.append({k: rec.get(k) for k in ("request_id", "short_code", "kind", "summary", "created_at")})
    return rows


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _emit(rec: dict, args, extra: dict | None = None) -> None:
    out = {k: rec.get(k) for k in ("request_id", "short_code", "approval_url", "status", "approval_id",
                                   "note", "reused", "already_approved") if rec.get(k) is not None}
    out.update(extra or {})
    if getattr(args, "shell", False) and rec.get("status") == "approved":
        # Bind the gate to exactly what was registered (the gate compares these to the record).
        for var, key in (("CAF_APPROVAL_ID", "approval_id"), ("CAF_WRITE_ACTION", "action"),
                         ("CAF_OBJECT_KEY", "object_key"), ("CAF_PLAN_SHA256", "plan_sha256")):
            if rec.get(key) is not None:
                print(f"export {var}={shlex.quote(str(rec[key]))}")
    else:
        print(json.dumps(out, indent=2))


_EXIT = {"approved": EXIT_OK, "pending": EXIT_PENDING, "changes_requested": EXIT_CHANGES, "expired": EXIT_EXPIRED}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("request", help="register a pending owner approval request")
    r.add_argument("--kind", required=True, choices=KINDS)
    for f in ("action", "plan-sha256", "summary"):
        r.add_argument("--" + f, required=True)
    r.add_argument("--location-id", default=os.environ.get("GHL_LOCATION_ID", ""))
    r.add_argument("--object-key", default="")
    r.add_argument("--preview-text", default="")
    r.add_argument("--preview-file", action="append", default=[],
                   help="repeatable: a text file is shown inline in chat; an image or PDF is attached")
    r.add_argument("--preview-url", default="", help="older single link; same as one --view-url")
    r.add_argument("--view-url", action="append", default=[],
                   help='repeatable "Label=https://..." (or a bare link): where the content lives, e.g. the '
                        'Google Sheet, a Google Doc, a PDF, the Command Center preview. Sent in EVERY message.')
    r.add_argument("--source-problem", default="",
                   help="plain sentence when the source could not be read (e.g. the Google connection needs a re-login)")
    r.add_argument("--skill", default="")
    r.add_argument("--title", default="")
    r.add_argument("--valid-until", default="", help="ISO end of the window being approved (e.g. end of the week)")
    r.add_argument("--owner-hours", type=int, default=0, help="hours the owner has to answer (default: server 7d)")
    r.add_argument("--message", action="store_true", help="print the owner message instead of JSON")
    r.add_argument("--re-entry", choices=tuple(RE_ENTRY), default="",
                   help="kind plan_build for a follow-up (Skill 44 PLAN MODE): the client's re-entry answer; the "
                        "publish answer that goes with it is always DRAFT")
    r.add_argument("--dry-run", action="store_true",
                   help="send the body with dry_run=true: Command Center checks it and writes nothing")
    r.add_argument("--deliver", choices=CHANNELS, default="",
                   help="also put the message (and attachments) in the owner's chat now")
    r.add_argument("--target", default="", help="telegram chat id for --deliver telegram")
    for name in ("message", "deliver", "chat-decision", "status", "wait"):
        p = sub.add_parser(name)
        if name == "message":
            p.add_argument("--reminder", action="store_true")
            p.add_argument("--source-problem", default="")
            p.add_argument("--chat-said-approved", action="store_true",
                           help="fallback only: a chat decision could not be recorded, send the button / link wording")
        elif name == "deliver":
            p.add_argument("--channel", choices=CHANNELS, required=True)
            p.add_argument("--target", default="")
            p.add_argument("--account", default="")
            p.add_argument("--reminder", action="store_true")
            p.add_argument("--source-problem", default="")
            p.add_argument("--dry-run", action="store_true", help="build the send but do not deliver")
        elif name == "chat-decision":
            p.add_argument("--decision", choices=DECISIONS, required=True)
            p.add_argument("--channel", type=_channel_slug, required=True,
                           help="any channel the owner answered in: telegram, webchat, sms, whatsapp, imessage, slack, ...")
            p.add_argument("--verbatim-text", default="", help="the owner's reply, word for word (audit record)")
            p.add_argument("--sender-ref", default="", help="who sent it, as the channel names them (audit record)")
            p.add_argument("--received-at", default="", help="when the reply arrived, ISO time (audit record)")
            p.add_argument("--source-message-ref", required=True,
                           help="<channel>:<chat_or_session_id>:<message_id> of the owner's inbound message")
            p.add_argument("--note", default="", help="what the owner wants changed, in their words")
            p.add_argument("--shell", action="store_true", help="on approval print: export CAF_APPROVAL_ID=...")
        else:
            p.add_argument("--shell", action="store_true", help="on approval print: export CAF_APPROVAL_ID=...")
            if name == "wait":
                p.add_argument("--timeout", type=int, default=600)
                p.add_argument("--interval", type=int, default=15)
        p.add_argument("--request-id", required=True)
    sub.add_parser("pending", help="list requests still waiting on the owner (no network)")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "pending":
            print(json.dumps(list_pending(), indent=2))
            return EXIT_OK
        if a.cmd == "request":
            if a.kind == "copy":
                preview, attachments = copy_words(a.preview_file, a.plan_sha256), []
            else:
                preview, attachments = collect_preview(a.preview_file)
                preview = "\n\n".join(x for x in (a.preview_text, preview) if x)[:PREVIEW_INLINE_LIMIT]
            rec = request_approval(kind=a.kind, location_id=a.location_id, action=a.action,
                                   object_key=a.object_key, plan_sha256=a.plan_sha256,
                                   summary=a.summary, preview_text=preview,
                                   preview_url=a.preview_url, skill=a.skill, title=a.title,
                                   valid_until=a.valid_until, owner_hours=a.owner_hours,
                                   attachments=attachments, view_urls=a.view_url, dry_run=a.dry_run,
                                   re_entry=a.re_entry)
            if a.dry_run:
                print(json.dumps(rec, indent=2))
                return EXIT_OK if rec.get("accepted") else EXIT_CC
            extra = {}
            if a.deliver:
                extra["delivery"] = deliver(rec, channel=a.deliver, target=a.target, source_problem=a.source_problem)
            if a.message:
                print(owner_message(rec, source_problem=a.source_problem))
            else:
                _emit(rec, a, {"owner_message": owner_message(rec, source_problem=a.source_problem), **extra})
            return EXIT_OK
        if a.cmd == "message":
            rec = _load(a.request_id)
            if not rec.get("approval_url"):
                raise ApprovalError("no saved request with that id; run `request` first.")
            if a.reminder:
                rec["last_reminded_at"] = _now()
                _save(rec)
            print(owner_message(rec, reminder=a.reminder, chat_said_approved=a.chat_said_approved,
                                source_problem=a.source_problem))
            return EXIT_OK
        if a.cmd == "deliver":
            rec = _load(a.request_id)
            if not rec.get("approval_url"):
                raise ApprovalError("no saved request with that id; run `request` first.")
            if rec.get("status") == "approved":
                raise ApprovalError("this was already approved; nothing to send, do not ask again.")
            res = deliver(rec, channel=a.channel, target=a.target, account=a.account,
                          reminder=a.reminder, dry_run=a.dry_run, source_problem=a.source_problem)
            print(json.dumps(res, indent=2))
            return EXIT_OK
        if a.cmd == "chat-decision":
            try:
                rec = chat_decision(a.request_id, decision=a.decision, channel=a.channel,
                                    source_message_ref=a.source_message_ref, note=a.note,
                                    verbatim_text=a.verbatim_text, sender_ref=a.sender_ref,
                                    received_at=a.received_at)
            except ApprovalHTTPError as exc:
                if exc.code in (403, 409):
                    saved = _load(a.request_id)
                    reason = exc.reason or "Command Center could not match that reply to you."
                    print(json.dumps({"request_id": a.request_id, "status": "refused", "reason": reason,
                                      "owner_message": owner_message(saved, refusal=reason) if saved else reason},
                                     indent=2))
                    return EXIT_REFUSED
                raise
            _emit(rec, a)
            return _EXIT[rec["status"]]
        if a.cmd == "status":
            rec = check_status(a.request_id)
            _emit(rec, a)
            return _EXIT[rec["status"]]
        if a.cmd == "wait":
            deadline = time.monotonic() + a.timeout
            while True:
                rec = check_status(a.request_id)
                if rec["status"] != "pending" or time.monotonic() >= deadline:
                    _emit(rec, a)
                    return _EXIT[rec["status"]]
                time.sleep(max(1, a.interval))
    except ApprovalError as exc:
        print(f"owner_approval: {exc}", file=sys.stderr)
        return EXIT_CC if "Command Center" in str(exc) and "configured" not in str(exc) else EXIT_USAGE
    return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())

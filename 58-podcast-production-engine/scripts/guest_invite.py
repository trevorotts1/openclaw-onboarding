#!/usr/bin/env python3
"""Guest invitations through Convert and Flow (Skill 58, F54).

One guest can be in more than one show at once, so every invitation keeps its
own record, its own private link and its own reminders. The invitation record
and the hash-only link token live in the job database through the sole state
writer podcast_state.py (F22 invitation commands). Convert and Flow sends the
text and the email. The engine never messages a guest.

Commands:
  create --job-id <id> --contact-id <id> --purpose <interview|progress>
      Calls podcast_state.py invitation create, builds the guest link as the
      Command Center public address plus /guest/<token>, and hands the link to
      Convert and Flow by posting to the invite workflow's inbound webhook.
      For a new interview invitation the guest contact's
      podcast_guest_voice_state is cleared first, so a ready value from an
      earlier show or invitation never suppresses this invitation's reminders.
  resend --invitation-id <id> [--guest-requested]
      Sends the same invitation again. The raw token is never stored, so a
      fresh token is minted for the same invitation with podcast_state.py
      invitation replace; the invitation content and the guest's progress are
      kept. --guest-requested is the guest tapping Send it again: the 20 hour
      reminder gap does not hold that one resend back, and at most one
      guest-requested resend goes out every 5 minutes.
  replace --invitation-id <id>
      Makes a fresh link for an expired invitation and keeps the guest's
      progress (podcast_state.py invitation replace).

Before every send three checks run. If any check fails, nothing is sent and
the printed reason says why:
  1. the invitation is not finished;
  2. the contact has not opted out in Convert and Flow (contact DND, text or
     email);
  3. the last send was at least reminder_min_gap_hours ago, read from
     config/voice-rules.json. A guest-requested resend is exempt from this gap
     and the 5 minute guest-requested limit holds in its place.

The link is handed over only inside the webhook body. It is never saved in a
contact field, never printed and never logged. The webhook address is read
from the Convert and Flow custom value podcast_roundtable_invite_hook_url when
the invitation's product is roundtable, and from the custom value
podcast_guest_invite_hook_url for every other product. When that one custom
value is missing, empty, still holds SET-AT-PROVISIONING or is not a web
address, the run stops with a plain reason and never falls back to the other
address.

The public address setting is CC_PUBLIC_URL with the legacy fallback
MC_TENANT_PUBLIC_URL (the Command Center's own public origin order). It must
be an HTTPS origin.

Every command prints one JSON object. Exit codes: 0 sent, 1 error, 2 refused
by a pre-send check, 3 refused because the process runs as root.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
_SKILL_ROOT = os.path.dirname(_SCRIPTS_DIR)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

GHL_BASE = "https://services.leadconnectorhq.com"
V_CONTACTS = "v3"        # contacts.get
V_CUSTOM_VALUES = "v3"   # custom_values.list
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
HOOK_CUSTOM_VALUE = "podcast_guest_invite_hook_url"
ROUNDTABLE_HOOK_CUSTOM_VALUE = "podcast_roundtable_invite_hook_url"
ROUNDTABLE_PRODUCT = "roundtable"
PLACEHOLDER_VALUE = "SET-AT-PROVISIONING"
VOICE_RULES_PATH = os.path.join(_SKILL_ROOT, "config", "voice-rules.json")
PUBLIC_URL_VARS = ("CC_PUBLIC_URL", "MC_TENANT_PUBLIC_URL")
DND_BLOCKED = ("active", "permanent")
CHANNELS = ("sms", "email")
GUEST_PATH = "/guest/"
# Flood guard when the guest taps Send it again. Not a timing-table number and
# not in config/voice-rules.json, so it lives here as a named constant; the
# 20 hour reminder gap stays the config number for every other send.
GUEST_RESEND_MIN_GAP_MINUTES = 5

class InviteError(Exception):
    """An invitation run could not finish."""

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None

def _utcnow():
    return datetime.now(timezone.utc)

def _iso(dt):
    # Same text form as podcast_state.py iso(): UTC 'YYYY-MM-DD HH:MM:SS'.
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

def _clean(value):
    if value is None:
        return ""
    return str(value).strip()

def _short(text, limit=200):
    return " ".join(str(text or "").split())[:limit]

def _parse_iso(value):
    text = _clean(value)
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)

def _emit(obj):
    sys.stdout.write(json.dumps(obj, sort_keys=True) + "\n")

def _running_as_root():
    getuid = getattr(os, "geteuid", None)
    return bool(getuid and getuid() == 0)

# ---------------------------------------------------------------------------
# Settings (config/voice-rules.json and the Command Center public address)
# ---------------------------------------------------------------------------

def _reminder_min_gap_hours():
    """Read reminder_min_gap_hours from config/voice-rules.json (single source)."""
    try:
        with open(VOICE_RULES_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        raise InviteError("config/voice-rules.json is missing or unreadable; cannot read reminder_min_gap_hours")
    rules = (data.get("podcast_engine") or {}).get("voice_rules") or {}
    gap = rules.get("reminder_min_gap_hours")
    if isinstance(gap, bool) or not isinstance(gap, (int, float)):
        raise InviteError("config/voice-rules.json has no reminder_min_gap_hours")
    return float(gap)

def _public_base_url():
    """The Command Center public address, CC_PUBLIC_URL first then MC_TENANT_PUBLIC_URL."""
    raw = ""
    for name in PUBLIC_URL_VARS:
        raw = _clean(os.environ.get(name))
        if raw:
            break
    if not raw:
        raise InviteError("the Command Center public address is not set (CC_PUBLIC_URL, or MC_TENANT_PUBLIC_URL)")
    parsed = urllib.parse.urlsplit(raw)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in ("", "/")):
        raise InviteError("the Command Center public address must be an HTTPS origin with no path, query or sign-in part")
    host = parsed.hostname
    if host == "localhost" or host.endswith((".localhost", ".local")):
        raise InviteError("the Command Center public address must not be a local hostname")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise InviteError("the Command Center public address must be a hostname, not an IP address")
    return "https://" + parsed.netloc.lower()

# ---------------------------------------------------------------------------
# Sole state writer (podcast_state.py) calls
# ---------------------------------------------------------------------------

def _parse_state_output(text):
    text = (text or "").strip()
    if not text:
        raise InviteError("podcast_state.py printed nothing")
    try:
        obj = json.loads(text)
    except ValueError:
        obj = None
        for line in reversed(text.splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    obj = json.loads(line)
                except ValueError:
                    obj = None
                break
    if not isinstance(obj, dict):
        raise InviteError("podcast_state.py output was not a JSON object")
    return obj

def _podcast_state(args):
    script = os.path.join(_SCRIPTS_DIR, "podcast_state.py")
    if not os.path.isfile(script):
        raise InviteError("podcast_state.py is missing beside guest_invite.py")
    cmd = [sys.executable, script, "--json"] + [str(a) for a in args]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    except (OSError, subprocess.SubprocessError) as exc:
        raise InviteError("podcast_state.py could not run: %s" % type(exc).__name__)
    if proc.returncode != 0:
        detail = _short(proc.stderr) or "exit %s" % proc.returncode
        raise InviteError("podcast_state.py %s failed: %s" % (args[0] if args else "", detail))
    return _parse_state_output(proc.stdout)

def _mark_sent(invitation_id):
    ts = _iso(_utcnow())
    _podcast_state(["invitation", "set", "--invitation-id", invitation_id,
                    "--state", "sent", "--last-sent-at", ts])
    return ts

# ---------------------------------------------------------------------------
# Job database (read-only)
# ---------------------------------------------------------------------------

def _open_db():
    try:
        from podcast_state import resolve_db_path
    except Exception:
        raise InviteError("podcast_state.py is missing from the build")
    path = resolve_db_path()
    if not os.path.isfile(path):
        raise InviteError("job database not found")
    conn = sqlite3.connect(path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    return conn

def _question_set_version_for_new_invitation():
    """The highest saved question set version beside the job database.

    Same rule as questionSetVersionForNewInvitation in the Command Center: the
    highest v<N>.json (N >= 1) in <dirname(db)>/question-library/versions.
    None before the first save, so invitation create sends no version flag.
    """
    try:
        from podcast_state import resolve_db_path
    except Exception:
        return None
    db_path = resolve_db_path()
    versions_dir = os.path.join(os.path.dirname(os.path.abspath(db_path)),
                                "question-library", "versions")
    try:
        names = os.listdir(versions_dir)
    except OSError:
        return None
    highest = None
    for name in names:
        match = re.fullmatch(r"v(\d+)\.json", name)
        if match is None:
            continue
        number = int(match.group(1))
        if number >= 1 and (highest is None or number > highest):
            highest = number
    return None if highest is None else str(highest)

def _job_row(conn, job_id):
    try:
        row = conn.execute(
            "SELECT job_id, location_id, contact_id, show_name, host_name, product "
            "FROM podcast_jobs WHERE job_id = ?", (job_id,)).fetchone()
    except sqlite3.OperationalError:
        raise InviteError("job database is missing podcast_jobs")
    if row is None:
        raise InviteError("job not found: %s" % job_id)
    job = dict(row)
    _names_from_stored_payload(conn, job)
    return job

def _names_from_stored_payload(conn, job):
    """Learn the show and host names the way podcast_state._job_show_name and
    publish_destination do: the stored canonical intake payload first, then the
    job row. A survey-bridged job keeps them in its stored payload and leaves
    the row empty, so the invite body and the invitation row carry them."""
    try:
        row = conn.execute(
            "SELECT payload_json FROM podcast_job_payloads WHERE job_id = ?",
            (job.get("job_id"),)).fetchone()
        payload = json.loads(row[0]) if row is not None and row[0] else None
    except (sqlite3.Error, TypeError, ValueError):
        payload = None
    if isinstance(payload, dict):
        for field in ("show_name", "host_name"):
            value = _clean(payload.get(field))
            if value:
                job[field] = value

def _invitation_row(conn, invitation_id):
    try:
        row = conn.execute(
            "SELECT * FROM podcast_invitations WHERE invitation_id = ?",
            (invitation_id,)).fetchone()
    except sqlite3.OperationalError:
        raise InviteError("job database is missing podcast_invitations; run podcast_state.py invitation first")
    if row is None:
        raise InviteError("invitation not found: %s" % invitation_id)
    return dict(row)

def _undelivered_replacement(conn, invitation):
    """The fresh row a replace created when sending it failed, or None.

    invitation replace marks the old row `replaced` and creates the fresh row in
    state `created` at the same moment; _deliver moves it to `sent` only after
    the webhook accepts the post. The newest `created` row for the same job,
    guest and purpose is therefore the link that never arrived."""
    if _clean(invitation.get("state")).lower() != "replaced":
        return None
    try:
        row = conn.execute(
            "SELECT * FROM podcast_invitations "
            "WHERE job_id = ? AND contact_id = ? AND purpose = ? "
            "ORDER BY created_at DESC, invitation_id DESC LIMIT 1",
            (invitation.get("job_id"), invitation.get("contact_id"),
             invitation.get("purpose"))).fetchone()
    except sqlite3.Error:
        return None
    if row is None or _clean(row["state"]).lower() != "created":
        return None
    return dict(row)

# ---------------------------------------------------------------------------
# Convert and Flow client (Location Private Integration Token, public rail)
# ---------------------------------------------------------------------------

class GhlClient:
    def __init__(self, location_id, pit):
        self.location_id = str(location_id)
        self._pit = pit
        self._opener = urllib.request.build_opener(_NoRedirect())

    def get(self, path, version):
        url = GHL_BASE + path
        headers = {
            "Authorization": "Bearer " + self._pit,
            "Version": version,
            "Accept": "application/json",
            "User-Agent": UA,
        }
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with self._opener.open(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            try:
                exc.read()
            except Exception:
                pass
            raise InviteError("Convert and Flow read failed (HTTP %s) at %s" % (exc.code, path))
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise InviteError("Convert and Flow request failed: %s" % type(exc).__name__)

def _make_client(location_id):
    location_id = _clean(location_id)
    if not location_id:
        raise InviteError("job has no location_id; the Convert and Flow account cannot be resolved")
    try:
        from caf.field_layer.resolver import resolve_credentials
    except Exception:
        raise InviteError("caf.field_layer.resolver is missing from the build")
    resolution = resolve_credentials(payload_location_id=location_id, run_sweep=False)
    if resolution.payload_location_mismatch:
        raise InviteError("Convert and Flow location isolation refusal: job location differs from the resolved location")
    if not resolution.pit_found or not resolution.prefix_ok:
        raise InviteError("Convert and Flow Location token not resolved")
    resolved_location = _clean(resolution.location_id)
    if resolved_location != location_id:
        raise InviteError("Convert and Flow location isolation refusal: job location differs from the resolved location")
    return GhlClient(resolved_location, resolution.pit())

def _custom_value(client, name):
    payload = client.get("/locations/%s/customValues" % client.location_id, V_CUSTOM_VALUES)
    entries = payload.get("customValues") if isinstance(payload, dict) else payload
    if entries is None and isinstance(payload, dict):
        entries = payload.get("customValue")
    if isinstance(entries, dict):
        entries = entries.get("customValues") or entries.get("customValue") or []
    if not isinstance(entries, list):
        entries = []
    for entry in entries:
        if isinstance(entry, dict) and _clean(entry.get("name")) == name:
            return _clean(entry.get("value"))
    return ""

def _hook_custom_value(product):
    """Roundtable invitations go to workflow 09; every other product to workflow 07."""
    if _clean(product).lower() == ROUNDTABLE_PRODUCT:
        return ROUNDTABLE_HOOK_CUSTOM_VALUE
    return HOOK_CUSTOM_VALUE

def _invite_hook_url(client, product):
    name = _hook_custom_value(product)
    value = _custom_value(client, name)
    if not value:
        raise InviteError(
            "the Convert and Flow custom value %s is missing or empty; the account has no "
            "invite workflow inbound webhook to hand the link to" % name)
    if PLACEHOLDER_VALUE in value.upper():
        raise InviteError(
            "the Convert and Flow custom value %s still holds the placeholder %s; set the "
            "real invite workflow inbound webhook address before sending"
            % (name, PLACEHOLDER_VALUE))
    return value

def _dnd_entry(settings, channel):
    for key, value in settings.items():
        if isinstance(key, str) and key.lower() == channel:
            return value
    return None

def _contact_resolution(result):
    """(refusal, email, phone) from the contact read. A plain string (an older
    caller or a test stub) is a refusal only."""
    if isinstance(result, dict):
        return (_clean(result.get("refusal")), _clean(result.get("email")),
                _clean(result.get("phone")))
    return (_clean(result), "", "")


def _contact_opted_out(client, contact_id):
    """Read the guest contact once. Returns refusal (a plain reason when the
    contact opted out, else empty) plus the contact's email and phone for the
    invite payload; those two values are never printed or logged."""
    payload = client.get("/contacts/%s" % contact_id, V_CONTACTS)
    contact = payload.get("contact") if isinstance(payload, dict) else None
    if not isinstance(contact, dict):
        raise InviteError("Convert and Flow contact read returned no contact for %s" % contact_id)
    if contact.get("dnd") is True:
        refusal = "the contact has opted out in Convert and Flow (Do Not Disturb is on)"
    else:
        settings = contact.get("dndSettings")
        if not isinstance(settings, dict):
            settings = {}
        refusal = ""
        for channel in CHANNELS:
            entry = _dnd_entry(settings, channel)
            if isinstance(entry, dict) and _clean(entry.get("status")).lower() in DND_BLOCKED:
                refusal = "the contact has opted out of %s in Convert and Flow" % channel
                break
    return {"refusal": refusal,
            "email": _clean(contact.get("email")),
            "phone": _clean(contact.get("phone") or contact.get("mobile"))}

# ---------------------------------------------------------------------------
# Pre-send checks (three, before every send)
# ---------------------------------------------------------------------------

def _sent_too_soon(invitation):
    last = _parse_iso(invitation.get("last_sent_at"))
    if last is None:
        return ""
    gap_hours = _reminder_min_gap_hours()
    elapsed = (_utcnow() - last).total_seconds() / 3600.0
    if elapsed < gap_hours:
        return ("the last send was %.1f hours ago; at least %g hours must pass between sends"
                % (elapsed, gap_hours))
    return ""

def _guest_resend_too_soon(conn, invitation):
    """The guest-requested limit: at most one guest-requested resend every
    GUEST_RESEND_MIN_GAP_MINUTES. The previous guest-requested resend marked
    the prior invitation row replaced, so its updated_at is when that resend
    was sent."""
    contact_id = _clean(invitation.get("contact_id"))
    if conn is None or not contact_id:
        return ""
    try:
        row = conn.execute(
            "SELECT MAX(updated_at) AS at FROM podcast_invitations "
            "WHERE contact_id = ? AND state = 'replaced'", (contact_id,)).fetchone()
    except sqlite3.Error:
        return ""
    last = _parse_iso(row["at"] if row is not None else None)
    if last is None:
        return ""
    elapsed = (_utcnow() - last).total_seconds() / 60.0
    if elapsed < GUEST_RESEND_MIN_GAP_MINUTES:
        return ("this guest's link was replaced %.1f minutes ago; at most one "
                "guest-requested resend every %g minutes"
                % (elapsed, GUEST_RESEND_MIN_GAP_MINUTES))
    return ""

def _pre_send_refusal(client, invitation, guest_requested=False, conn=None,
                      check_time=True, contact=None):
    """The three checks from the card. Returns a reason, or empty when all pass.

    guest_requested is the guest tapping Send it again: the 20 hour reminder
    gap does not hold that one resend back, and the 5 minute guest-requested
    limit takes its place. check_time is False only for the send after a
    replace: the time check ran on the invitation being replaced, and the
    fresh row carries that last_sent_at, so checking it again would refuse
    every resend the pre-replace check just allowed. When contact is a dict it
    receives the contact's email and phone from the same contact read, for the
    invite payload only."""
    if _clean(invitation.get("state")).lower() == "finished":
        return "the invitation is finished"
    if check_time:
        if guest_requested:
            soon = _guest_resend_too_soon(conn, invitation)
            if soon:
                return soon
        else:
            gap = _sent_too_soon(invitation)
            if gap:
                return gap
    refusal, email, phone = _contact_resolution(
        _contact_opted_out(client, _clean(invitation.get("contact_id"))))
    if isinstance(contact, dict):
        contact["email"] = email
        contact["phone"] = phone
    if refusal:
        return refusal
    return ""

# ---------------------------------------------------------------------------
# Webhook hand-off to Convert and Flow
# ---------------------------------------------------------------------------

def _build_body(invitation, job, link, contact=None):
    show_name = _clean(invitation.get("show_name")) or _clean(job.get("show_name"))
    host_name = _clean(job.get("host_name"))
    deadline = _clean(invitation.get("token_expires_at"))
    missing = []
    if not show_name:
        missing.append("show name")
    if not host_name:
        missing.append("host name")
    if not deadline:
        missing.append("deadline")
    if missing:
        raise InviteError("cannot build the invitation body; missing: " + ", ".join(missing))
    body = {
        "contact_id": _clean(invitation.get("contact_id")),
        "invitation_id": _clean(invitation.get("invitation_id")),
        "link": link,
        "show_name": show_name,
        "host_name": host_name,
        "deadline": deadline,
    }
    # The template invite workflows may need these to find the contact; they
    # go only in this client's own invite webhook body, never into a log.
    contact = contact if isinstance(contact, dict) else {}
    if _clean(contact.get("email")):
        body["email"] = _clean(contact.get("email"))
    if _clean(contact.get("phone")):
        body["phone"] = _clean(contact.get("phone"))
    return body

def _post_invitation(hook_url, body, custom_value):
    parsed = urllib.parse.urlsplit(hook_url)
    # The body carries a private link token: https only, never plain http.
    if parsed.scheme != "https" or not parsed.netloc:
        raise InviteError("the Convert and Flow custom value %s is not an https web address" % custom_value)
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(hook_url, data=data, method="POST", headers={
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": UA,
    })
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(req, timeout=30) as resp:
            resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        try:
            exc.read()
        except Exception:
            pass
        raise InviteError("Convert and Flow invite webhook refused the post (HTTP %s)" % exc.code)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise InviteError("Convert and Flow invite webhook post failed: %s" % type(exc).__name__)
    if status < 200 or status >= 300:
        raise InviteError("Convert and Flow invite webhook returned HTTP %s" % status)

def _deliver(action, client, invitation, job, token, base, hook_url, check_time=True):
    """Run the three checks, build the link, post to the webhook, record the send."""
    invitation_id = _clean(invitation.get("invitation_id"))
    contact_id = _clean(invitation.get("contact_id"))
    contact = {}
    refusal = _pre_send_refusal(client, invitation, check_time=check_time,
                                contact=contact)
    if refusal:
        _emit({"action": action, "status": "refused", "invitation_id": invitation_id,
               "contact_id": contact_id, "reason": refusal + "; nothing was sent"})
        return 2
    link = base + GUEST_PATH + token
    body = _build_body(invitation, job, link, contact)
    _post_invitation(hook_url, body, _hook_custom_value(invitation.get("product")))
    sent_at = _mark_sent(invitation_id)
    _emit({"action": action, "status": "sent", "invitation_id": invitation_id,
           "contact_id": contact_id, "purpose": _clean(invitation.get("purpose")),
           "deadline": body["deadline"], "sent_at": sent_at})
    return 0

# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def _invitation_create_args(args, show_name=""):
    """The podcast_state.py invitation create argv, with the saved question set
    version when the host question library exists beside the job database and
    the show name the job carries (a survey-bridged job keeps it in its stored
    payload, not the job row).

    An invitation saves the version it was invited with (F56). Before the first
    library save the command is exactly as it was.
    """
    argv = ["invitation", "create", "--job-id", args.job_id,
            "--contact-id", args.contact_id, "--purpose", args.purpose]
    if _clean(show_name):
        argv.extend(["--show-name", _clean(show_name)])
    question_set_version = _question_set_version_for_new_invitation()
    if question_set_version:
        argv.extend(["--question-set-version", question_set_version])
    return argv

def _reset_contact_voice_state(client, contact_id):
    """Clear the guest contact's voice state before a new interview invitation
    goes out. The reminder workflows read podcast_guest_voice_state; a ready
    value left by an earlier show or invitation must never suppress this
    invitation's reminders. The field helpers and Convert and Flow call come
    from job_events.py, the sole writer of this field."""
    import job_events as je
    code, payload = je._ghl_call("GET", "/locations/%s/customFields" % client.location_id,
                                 client._pit)
    if code < 200 or code >= 300:
        raise InviteError("Convert and Flow custom field read failed (HTTP %s)" % code)
    field_id = je._custom_field_id(payload, je.GHL_CONTACT_FIELD)
    if not field_id:
        raise InviteError("contact field %s is missing from the Convert and Flow account"
                          % je.GHL_CONTACT_FIELD)
    code, _unused = je._ghl_call(
        "PUT", "/contacts/%s" % contact_id, client._pit,
        body={"customFields": [{"id": field_id, "value": ""}]})
    if code < 200 or code >= 300:
        raise InviteError("Convert and Flow contact field reset failed (HTTP %s)" % code)
    code, payload = je._ghl_call("GET", "/contacts/%s" % contact_id, client._pit)
    if code < 200 or code >= 300:
        raise InviteError("Convert and Flow contact read-back failed (HTTP %s)" % code)
    contact = je._contact_body(payload)
    location = contact.get("locationId")
    if location is not None and str(location) != str(client.location_id):
        raise InviteError("contact belongs to another location; refusing")
    if je._contact_field_value(contact, field_id, je.GHL_CONTACT_FIELD) == je.GHL_CONTACT_FIELD_VALUE:
        raise InviteError("contact field %s read-back still says %s"
                          % (je.GHL_CONTACT_FIELD, je.GHL_CONTACT_FIELD_VALUE))

def cmd_create(args):
    base = _public_base_url()
    conn = _open_db()
    try:
        job = _job_row(conn, args.job_id)
    finally:
        conn.close()
    client = _make_client(job.get("location_id"))
    # invitation create takes the job's product, so the hook is chosen from it.
    hook_url = _invite_hook_url(client, job.get("product"))
    # A new interview invitation starts the guest's ready state fresh; a
    # progress link for the same guest never clears a finished interview.
    # Reset BEFORE the invitation is created so a failed reset leaves no
    # never-delivered invitation row behind for a retry to resend with the
    # stale ready mark still on the contact.
    if _clean(args.purpose) == "interview":
        _reset_contact_voice_state(client, _clean(args.contact_id))
    out = _podcast_state(_invitation_create_args(args, job.get("show_name")))
    invitation_id = _clean(out.get("invitation_id"))
    token = _clean(out.get("raw_token_shown_once"))
    if not invitation_id or not token:
        raise InviteError("podcast_state.py invitation create did not return an invitation id and a link token")
    conn = _open_db()
    try:
        invitation = _invitation_row(conn, invitation_id)
    finally:
        conn.close()
    return _deliver("create", client, invitation, job, token, base, hook_url)

def _requeue_and_deliver(action, invitation_id, guest_requested=False):
    base = _public_base_url()
    conn = _open_db()
    try:
        invitation = _invitation_row(conn, invitation_id)
        job = _job_row(conn, invitation.get("job_id"))
        client = _make_client(job.get("location_id"))
        # A send that failed after a replace leaves the fresh row in state
        # created: the old link is dead and the new one never arrived. Retrying
        # the old row completes that one undelivered send; a row still created
        # has never been delivered, so the time checks do not hold it back.
        pending = _undelivered_replacement(conn, invitation)
        if pending is not None:
            invitation = pending
        invitation_id = _clean(invitation.get("invitation_id"))
        hook_url = _invite_hook_url(client, invitation.get("product"))
        # The three checks run against the named invitation BEFORE a fresh token
        # is minted, so a finished invitation or a recent send changes nothing.
        refusal = _pre_send_refusal(
            client, invitation, guest_requested=guest_requested, conn=conn,
            check_time=_clean(invitation.get("state")).lower() != "created")
    finally:
        conn.close()
    if refusal:
        _emit({"action": action, "status": "refused", "invitation_id": invitation_id,
               "contact_id": _clean(invitation.get("contact_id")),
               "reason": refusal + "; nothing was sent"})
        return 2
    out = _podcast_state(["invitation", "replace", "--invitation-id", invitation_id])
    new_id = _clean(out.get("invitation_id"))
    token = _clean(out.get("raw_token_shown_once"))
    if not new_id or not token:
        raise InviteError("podcast_state.py invitation replace did not return a new invitation id and a link token")
    conn = _open_db()
    try:
        fresh = _invitation_row(conn, new_id)
    finally:
        conn.close()
    # The time check already ran on the old invitation before it was replaced.
    return _deliver(action, client, fresh, job, token, base, hook_url, check_time=False)

def cmd_resend(args):
    return _requeue_and_deliver("resend", args.invitation_id,
                                guest_requested=bool(getattr(args, "guest_requested", False)))

def cmd_replace(args):
    return _requeue_and_deliver("replace", args.invitation_id)

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def _build_parser():
    parser = argparse.ArgumentParser(
        prog="guest_invite.py",
        description="Guest invitations through Convert and Flow (Skill 58, F54)",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_create = sub.add_parser("create", help="create an invitation and hand its link to Convert and Flow")
    p_create.add_argument("--job-id", required=True)
    p_create.add_argument("--contact-id", required=True)
    p_create.add_argument("--purpose", required=True, choices=["interview", "progress"])
    p_create.set_defaults(func=cmd_create)
    p_resend = sub.add_parser("resend", help="send the same invitation again")
    p_resend.add_argument("--invitation-id", required=True)
    p_resend.add_argument("--guest-requested", dest="guest_requested",
                          action="store_true",
                          help="the guest tapped Send it again: skip the 20 hour "
                               "reminder gap, at most one every 5 minutes")
    p_resend.set_defaults(func=cmd_resend)
    p_replace = sub.add_parser("replace", help="make a fresh link for an expired invitation")
    p_replace.add_argument("--invitation-id", required=True)
    p_replace.set_defaults(func=cmd_replace)
    return parser

def main(argv=None):
    if _running_as_root():
        _emit({"status": "error", "error": "refuses to run as root"})
        return 3
    args = _build_parser().parse_args(argv)
    try:
        return args.func(args)
    except InviteError as exc:
        _emit({"action": getattr(args, "command", ""), "status": "error", "error": str(exc)})
        return 1
    except Exception as exc:  # noqa: BLE001
        _emit({"action": getattr(args, "command", ""), "status": "error",
               "error": "unexpected error: %s: %s" % (type(exc).__name__, str(exc)[:200])})
        return 1

if __name__ == "__main__":
    raise SystemExit(main())

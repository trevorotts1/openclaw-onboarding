#!/usr/bin/env python3
# =============================================================================
# PODCAST PRODUCTION ENGINE :: DETERMINISTIC INTAKE HANDLER (fast-ACK contract)
# webhook-design.md Section 6 (fast-ACK) and Section 7 (chain of custody)
# -----------------------------------------------------------------------------
# The single deterministic entry point (NO language model, NO Model Context
# Protocol). It does only fast work: parse, map (mapper.py), tenant-check,
# dedup-claim (ledger.py), persist, and then fire the durable flow. The response
# means "durably recorded," NOT "produced." An episode takes minutes to hours; a
# webhook request is never held open for production, so the 8-concurrent budget
# stays irrelevant even when several submissions land together.
#
# Because the installed Webhooks plugin assigns the flowId (no client-supplied
# id), dedup is the intake LEDGER's exclusive-create claim (authoritative), and
# the job_key rides in the flow's stateJson so get_flow can map it back. This
# handler runs in one of three modes:
#   no-flow      : map + dedup + persist only (the pure fast-ACK; used by the
#                  T1-T9 verification harness and unit fixtures).
#   in-flow      : the plugin already created a flow (upstream posts
#                  action:create_flow); this handler is the flow's FIRST
#                  deterministic step (a Bash call). A fresh accept advances to
#                  Step 1; a duplicate / needs_input / test / wrong-tenant closes
#                  the plugin-created flow so it never runs the pipeline.
#   trigger-flow : direct/degraded senders (no action wrapper); this handler
#                  creates the durable managed flow itself. Because the route binds
#                  sessionKey podcast:intake:<client-slug>, the flow's controllerId
#                  runbook advances Step 1 onward in the podcast agent's OWN turn
#                  (the tool-bearing session), exactly like in-flow. It is NEVER
#                  dispatched via run_task(runtime="subagent"): sub-agents get NO
#                  Model Context Protocol and Step 1 onward is tool-bearing (Convert
#                  and Flow REST, Podbean, custom-field writes, enrollment).
#
# INBOUND SIGNATURE VERIFICATION (webhook authentication):
#   When PODCAST_INTAKE_INBOUND_SECRET is set, every inbound payload MUST carry
#   an X-Podcast-Intake-Signature header formatted as "sha256=<hex hmac of raw
#   payload bytes>". The handler hashes the raw bytes with HMAC-SHA256 and
#   compares using hmac.compare_digest. Missing or invalid signatures are
#   rejected (FAIL CLOSED): no flow is created, and the rejection is logged.
#   When the secret is NOT configured, an unsigned direct call is refused (FAIL
#   CLOSED): no flow is created. Only the gateway-authenticated --trusted-gateway
#   handoff, accepted for a registered route, runs without the HMAC header.
#
# Silence discipline: this layer emits ZERO client-facing messages. Operator
# alerts (needs_input, tenant mismatch, 409 exhaustion, ledger corruption) are
# written to a durable operator-alert log for alert-dedup.py to route to the
# founder only; nothing here sends Telegram or bypasses the gateway.
#
# EXIT: 0 accepted/duplicate/accepted-incomplete/quarantined/test (all are 200-
#       class fast-ACKs) / 2 handler error (5xx) / 3 usage.
# USAGE:
#   python3 intake_handler.py handle --payload FILE [--mode no-flow|in-flow|trigger-flow]
#       [--flow-id ID] [--base DIR] [--json] [--signature HEADER_VALUE]
#   python3 intake_handler.py --self-test
# Tenant + test-contact identifiers come from the environment; the tenant value is
# never printed (match / mismatch only).
# =============================================================================
"""Deterministic Podcast Engine intake handler implementing the fast-ACK contract.

Inbound webhook signature verification (HMAC-SHA256):
- Env label: PODCAST_INTAKE_INBOUND_SECRET
- Expected header: X-Podcast-Intake-Signature, format ``sha256=<hex digest>``
- The raw payload bytes are hashed BEFORE any parsing.
- Secret configured -> FAIL CLOSED (missing/invalid signature rejected).
- Secret NOT configured -> FAIL CLOSED (unsigned direct call refused).
- Uses hmac.compare_digest for timing-attack resistance.
"""

import argparse
import fcntl
import hashlib
import hmac
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import job_key  # noqa: E402
import ledger  # noqa: E402
import mapper  # noqa: E402
from flow_client import FlowClient, FlowError  # noqa: E402

EXIT_OK = 0
EXIT_HANDLER_ERROR = 2
EXIT_USAGE = 3

ENV_LOCATION = "PODCAST_CLIENT_LOCATION_ID"
ENV_TEST_CONTACT = "PODCAST_TEST_CONTACT_ID"
ENV_ROUTE = "PODCAST_INTAKE_ROUTE_ID"
ENV_SESSION = "PODCAST_INTAKE_SESSION_KEY"
ENV_CONTROLLER = "PODCAST_INTAKE_CONTROLLER_ID"
ENV_INBOUND_SECRET = "PODCAST_INTAKE_INBOUND_SECRET"
ENV_MAX_PAYLOAD_BYTES = "PODCAST_INTAKE_MAX_PAYLOAD_BYTES"
ENV_MAX_FIELD_CHARS = "PODCAST_INTAKE_MAX_FIELD_CHARS"

SIGNATURE_HEADER = "X-Podcast-Intake-Signature"
SIGNATURE_PREFIX = "sha256="

# State bridge (SKILL.md Section "Activation layer"): podcast_state.py is the
# SOLE writer of the SQLite job roster that the step driver, the dashboard, and
# the kanban all read. The webhook layer owns only the intake file ledger, so a
# fresh accept must bridge into SQLite here -- deterministically, with the
# payload file this layer already persisted, never from the raw body.
STATE_BRIDGE_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "..", "podcast_state.py")
STATE_BRIDGE_MODE_STYLE = ("personal_podcast_style", "interview_style_podcast",
                           "counter_intuitive", "vulnerable", "provocative",
                           "passionate")

# Wave 2 event door (SPEC shared event contract and F42). A sender event is a
# JSON object with source set to exactly podcast-event, an event_id made by the
# sender, an event name and at. Before any survey logic, handle() saves it
# durably as events/<event_id>.json in the events folder beside the job
# database, then runs job_events.py handle --payload <that file> and returns
# its result. A file with the same event_id in the events folder or in a
# terminal folder (done, failed, unknown) is answered as an accepted duplicate
# and nothing more happens, so the same event is never handled twice.
# job_events.py resolves the same events folder from podcast_state.resolve_db_path.
EVENT_SOURCE = "podcast-event"
EVENT_FOLDER_NAME = "events"
EVENT_TERMINAL_DIRS = ("done", "failed", "unknown")
EVENT_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
# The host's Start a Roundtable form event. A Convert and Flow workflow can
# send only flat text fields with no list and no unique submission id, so the
# door makes the shared event fields when they are not sent.
ROUNDTABLE_START = "roundtable_start"
ROUNDTABLE_GUEST_SLOTS = 4
# Guest mic refusal (audit fix): one extra field, screen, is voice or answer.
MIC_REFUSED = "mic_refused"
MIC_SCREENS = ("voice", "answer")
JOB_EVENTS_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "..", "job_events.py")
EVENT_HANDLE_TIMEOUT_SECONDS = 900

# Duo guest invitation at survey intake (audit fix 30). A Duo interview survey
# makes its one interview invitation with guest_invite.py create right after
# the job and its stored payload exist, the way group_record.py invites a
# Roundtable guest.
GUEST_INVITE_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "..", "guest_invite.py")
DUO_PRODUCT = "duo"
INTERVIEW_MODE = "interview_style_podcast"
INTERVIEW_PURPOSE = "interview"
# Invitation states that are live and already delivered or answered: a repeat
# reuses the invitation and never sends a second message.
INVITE_LIVE_STATES = ("sent", "opened", "finished")
GUEST_INVITE_TIMEOUT_SECONDS = 180

MAX_PAYLOAD_BYTES_DEFAULT = 512000
MAX_FIELD_CHARS_DEFAULT = 20000


def _verify_signature(raw_bytes, header_value, secret):
    """Verify an HMAC-SHA256 inbound signature against the raw payload bytes.

    The expected header format is ``sha256=<hex-digest>``. Uses
    hmac.compare_digest for timing-attack resistance.

    Returns True when the signature matches, False on mismatch/malformed header.
    Returns True when secret is None (caller must decide whether to fail open).
    """
    if secret is None:
        return True
    if not header_value or not header_value.startswith(SIGNATURE_PREFIX):
        return False
    digest_hex = header_value[len(SIGNATURE_PREFIX):]
    try:
        expected = hmac.HMAC(secret.encode("utf-8"), raw_bytes, "sha256").hexdigest()
    except Exception:
        return False
    return hmac.compare_digest(expected, digest_hex)


def _read_max_payload_bytes():
    val = os.environ.get(ENV_MAX_PAYLOAD_BYTES)
    if val is None:
        return MAX_PAYLOAD_BYTES_DEFAULT
    try:
        return int(val)
    except (ValueError, TypeError):
        print("WARNING: invalid %s, using default %d" % (ENV_MAX_PAYLOAD_BYTES,
              MAX_PAYLOAD_BYTES_DEFAULT), file=sys.stderr)
        return MAX_PAYLOAD_BYTES_DEFAULT


def _read_max_field_chars():
    val = os.environ.get(ENV_MAX_FIELD_CHARS)
    if val is None:
        return MAX_FIELD_CHARS_DEFAULT
    try:
        return int(val)
    except (ValueError, TypeError):
        print("WARNING: invalid %s, using default %d" % (ENV_MAX_FIELD_CHARS,
              MAX_FIELD_CHARS_DEFAULT), file=sys.stderr)
        return MAX_FIELD_CHARS_DEFAULT


def _check_field_lengths(canonical, max_chars):
    """Check every string field in the canonical dict against the per-field char
    limit. Returns a list of (field_name, actual_length) for over-limit fields."""
    over = []
    for field, value in canonical.items():
        if isinstance(value, str) and len(value) > max_chars:
            over.append((field, len(value)))
    return over


def _iso_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _alert_log_path(base):
    return ledger.base_dir(base) / "operator-alerts" / "alerts.ndjson"


def emit_operator_alert(condition, base, **details):
    """Record an operator-only alert intent (labels/identifiers only, never a
    secret). alert-dedup.py (a separate slice) reads this log and routes to the
    founder through the gateway. This function never sends a message itself and
    never fails the handler."""
    alert = {"at": _iso_now(), "condition": condition}
    alert.update({k: v for k, v in details.items() if v is not None})
    try:
        path = _alert_log_path(base)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        with open(str(path), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(alert, sort_keys=True) + "\n")
        try:
            os.chmod(str(path), 0o600)
        except OSError:
            pass
    except OSError:
        pass
    return alert


def _is_test_gated(canonical, config):
    """The _test flag is honored ONLY when the contact matches the designated test
    contact recorded at onboarding (Section 8). Otherwise it is ignored and the
    payload is treated as a real submission, so a stray _test can never suppress a
    real episode."""
    test_contact = config.get("test_contact_id")
    return bool(canonical.get("_test")) and bool(test_contact) \
        and str(canonical.get("contact_id")) == str(test_contact)


def _short_circuit_flow(client, config, marker, base, verdict, fail=False,
                        waiting=False, current_step=None, summary=None):
    """In-flow mode only: close (or park) the plugin-created flow so a
    duplicate / needs_input / test / wrong-tenant redelivery never runs the
    pipeline. Idempotent via the 409 guard."""
    if config.get("mode") != "in-flow" or not client or not config.get("flow_id"):
        return
    fid = config["flow_id"]
    if waiting:
        res = client.set_waiting_idempotent(fid, marker, current_step=current_step)
    elif fail:
        res = client.fail_idempotent(fid, marker, blocked_summary=summary)
    else:
        res = client.finish_idempotent(fid, marker)
    verdict["flow_op"] = {"ok": res.get("ok"), "applied_by": res.get("applied_by"),
                          "code": res.get("code")}
    if not res.get("ok"):
        verdict["operator_alert"] = emit_operator_alert(
            "flow_conflict_exhausted", base, job=verdict.get("job"),
            detail=res.get("error"))


def _launch_pipeline(client, config, jk, base, verdict):
    """Fire the durable flow for a fresh accept (or operator retry)."""
    mode = config.get("mode")
    if mode == "in-flow":
        # the plugin already created the flow; record the binding and advance to
        # Step 1 (the controller runbook continues in the podcast agent's turn)
        fid = config.get("flow_id")
        if fid:
            try:
                ledger.update_state(jk, None, base=base, flow_id=fid,
                                    note="bound to plugin flow %s; advancing to Step 1" % fid)
            except ledger.LedgerCorruption:
                pass
            verdict["flow_id"] = fid
        verdict["advance"] = True
        return
    if mode == "trigger-flow" and client:
        # Degraded/direct sender (no upstream action wrapper): the handler creates
        # the durable managed flow itself. The route binds sessionKey
        # podcast:intake:<client-slug>, so the flow is owned by the client's podcast
        # department agent, and its controllerId runbook advances Step 1 onward in
        # that agent's OWN turn -- the tool-bearing session. The compact, pointer-
        # based payload location rides in stateJson (never payload-inlined), so the
        # controller reads the ledger payload directly; no task instruction and no
        # sub-agent dispatch is issued from here. This is the hard sub-agent-no-MCP
        # boundary: run_task(runtime="subagent") would spawn a Model-Context-Protocol
        # -less sub-agent, but Step 1 onward is tool-bearing (Convert and Flow REST,
        # Podbean, custom-field writes, Skill 44 enrollment). Any pure-content
        # delegation (research synthesis, drafting, QC reads that touch only
        # text/files) is spawned BY the controller runbook for that specific
        # sub-step, never by this intake handler.
        payload = str(ledger.payload_path(jk, base))
        state_json = {"engine": "podcast", "job_key": jk,
                      "ledger_payload_path": payload, "advance_from": "step_1_ingest"}
        st, resp = client.create_flow(
            "Podcast Production Engine intake %s" % jk,
            controller_id=config.get("controller_id"),
            status="queued", notify_policy="silent", state_json=state_json)
        if st != 200 or not (resp or {}).get("ok"):
            # The job was never started: never report it as accepted.
            verdict["operator_alert"] = emit_operator_alert(
                "flow_create_failed", base, job=jk,
                detail=(resp or {}).get("error"))
            verdict["status"] = "flow_create_failed"
            verdict["advance"] = False
            return
        flow = client._extract_flow(resp)
        fid = flow.get("flowId")
        try:
            ledger.update_state(jk, None, base=base, flow_id=fid,
                                note="managed flow %s created; controller runbook advances "
                                     "Step 1 in the podcast agent's own turn" % fid)
        except ledger.LedgerCorruption:
            pass
        verdict["flow_id"] = fid
        verdict["advance"] = True
        return
    # no-flow mode: durably recorded, nothing dispatched
    verdict["advance"] = False


def _bridge_and_record(jk, canonical, base, config, verdict, client):
    """Run the SQLite bridge and fold the result into the verdict. On success
    the flow can keep its pointer-based stateJson untouched (job_id rides in the
    verdict and the ledger record); on failure the verdict and ledger carry the
    job_id plus bridge_error so the runbook can repair deterministically."""
    verdict["job_id"] = "bridge_error"
    bridge_ok, job_id = _bridge_to_sqlite(jk, canonical, base, config)
    if bridge_ok:
        verdict["job_id"] = job_id
        verdict["bridge"] = "ok"
        try:
            ledger.update_state(jk, None, base=base,
                                note="bridged to SQLite job roster (job_id=%s)" % job_id)
        except ledger.LedgerCorruption:
            pass
        return
    verdict["bridge"] = "error"
    verdict["bridge_error"] = job_id
    verdict["operator_alert"] = emit_operator_alert(
        "sqlite_bridge_failed", base, job=jk, detail=str(job_id))
    try:
        ledger.update_state(jk, None, base=base,
                                note=("state bridge FAILED (job_id=bridge_error, error=%s); "
                                      "repair with podcast_state.py create --job-key %s "
                                      "--payload-file <ledger payload>") % (job_id, jk))
    except ledger.LedgerCorruption:
        pass
    if client is not None and config.get("mode") == "in-flow" and config.get("flow_id"):
        try:
            res = client.set_waiting_idempotent(
                config["flow_id"],
                {"podcast_webhook_terminal": "bridge_error", "job_key": jk},
                current_step="bridge_error",
                extra_state={"bridge_error": str(job_id)})
            verdict["flow_op"] = {"ok": res.get("ok"),
                                  "applied_by": res.get("applied_by"),
                                  "code": res.get("code")}
        except FlowError:
            pass


def _bridge_to_sqlite(jk, canonical, base, config):
    """Bridge a fresh accept from the intake file ledger into the SQLite job
    roster via podcast_state.py create (the single writer). Deterministic, never
    a model step. NEVER fails the fast-ACK: the ledger claim is the durable
    record, and an operator alert plus the emitted job_id=bridge_error surface
    every failure for a deterministic repair run (the runbook's own-turn
    continuation then calls podcast_state.py create with the exact same flags).

    Bridge preconditions (all verified): the canonical payload is the mapped
    form the ledger already persisted as <job_key>.payload.json; create is
    idempotent on the same job_key (SK2-14 fingerprints the SQLite dedup with
    the webhook job_key, so the two idempotency layers can never disagree); the
    webhook layer refuses payload-inline dispatches, so passing the persisted
    payload path as --payload-file is the pointer-based contract; absent client
    rows are active by default, so a fresh provision bridges without a roster
    pre-step. Duplicate, needs_input, test, and quarantined verdicts never
    reach here: their jobs must not appear on the kanban. test jobs DO bridge
    (status received): the SOP canary proof requires a _test submission to
    create the job and walk the pipeline, and podcast_state.py advance refuses
    to ever complete a test job. job_id comes from create's own stdout; the
    deterministic flags come from canonical fields plus the route-derived slug.

    Returns (bridge_ok, job_id_or_error)."""
    mode = str(canonical.get("mode", "")).strip()
    style = str(canonical.get("style", "")).strip()
    contact_id = str(canonical.get("contact_id", "")).strip()
    location_id = str(canonical.get("location_id", "")).strip()
    invitation_id = str(canonical.get("invitation_id", "")).strip()
    product = str(canonical.get("product", "")).strip() or "basic"
    if not (mode and style and contact_id and location_id):
        return False, "missing canonical create fields (mode/style/contact_id/location_id)"
    if mode not in STATE_BRIDGE_MODE_STYLE or style not in STATE_BRIDGE_MODE_STYLE:
        return False, "create field outside the writer enums (mode=%s style=%s)" % (mode, style)
    route = config.get("route_id") or os.environ.get(ENV_ROUTE) or ""
    if not route.startswith("podcast-intake-"):
        return False, "route id missing or malformed (got %r)" % route
    client_id = route[len("podcast-intake-"):].strip()
    if not client_id:
        return False, "empty client slug derived from route id"
    payload_file = str(ledger.payload_path(jk, base))
    if not os.path.isfile(payload_file):
        return False, "ledger payload file missing (%s)" % payload_file
    argv = [sys.executable or "python3", STATE_BRIDGE_SCRIPT, "--json", "create",
            "--client-id", client_id, "--location-id", location_id,
            "--contact-id", contact_id, "--mode", mode, "--style", style,
            "--product", product,
            "--payload-file", payload_file, "--job-key", jk,
            "--ledger-dir", str(ledger.ledger_dir(base))]
    if invitation_id:
        argv.extend(["--invitation-id", invitation_id])
    if not os.path.isfile(STATE_BRIDGE_SCRIPT):
        return False, "state writer absent (%s)" % STATE_BRIDGE_SCRIPT
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, "create subprocess failed (%s)" % exc
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().replace("\n", " ")
        return False, ("create exited %d (%s)" % (proc.returncode, err[:400]))
    try:
        job_id = json.loads(proc.stdout.strip().splitlines()[-1]).get("job_id")
    except (ValueError, AttributeError, IndexError):
        job_id = None
    if not job_id:
        return False, "create returned no job_id"
    return True, str(job_id)


def _db_path():
    """The job database path, resolved like podcast_state.resolve_db_path()."""
    explicit = os.environ.get("PODCAST_DB_PATH")
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    return os.path.join(os.path.expanduser("~"), ".openclaw", "podcast-engine",
                        "podcast-engine.db")


def _events_dir():
    """Events folder beside the job database, resolved like podcast_state.resolve_db_path()."""
    return os.path.join(os.path.dirname(_db_path()), EVENT_FOLDER_NAME)


# ---------------------------------------------------------------------------
# Duo guest invitation at survey intake (audit fix 30)
# ---------------------------------------------------------------------------

def _short_detail(text, limit=300):
    return " ".join(str(text or "").split())[:limit]


def _guest_invite_module():
    """guest_invite.py as a module, imported the way group_record.py imports it
    for its Roundtable switch read."""
    scripts_dir = os.path.dirname(os.path.abspath(GUEST_INVITE_SCRIPT))
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import guest_invite
    return guest_invite


def _ro_rows(db_path, sql, params=()):
    """Read rows from the job database read only (podcast_state.py stays its
    sole writer). None when the database cannot be read."""
    if not os.path.isfile(db_path):
        return None
    uri = "file:%s?mode=ro" % urllib.parse.quote(os.path.abspath(db_path))
    conn = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=30.0)
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    except sqlite3.Error:
        return None
    finally:
        if conn is not None:
            conn.close()


def _invitation_job(db_path, job_id):
    rows = _ro_rows(db_path,
                    "SELECT job_id, contact_id, location_id, product, mode "
                    "FROM podcast_jobs WHERE job_id = ?", (job_id,))
    return rows[0] if rows else None


def _interview_invitations(db_path, job_id, contact_id):
    return _ro_rows(db_path,
                    "SELECT invitation_id, contact_id, state FROM podcast_invitations "
                    "WHERE job_id = ? AND contact_id = ? AND purpose = ? "
                    "ORDER BY created_at DESC, invitation_id DESC",
                    (job_id, contact_id, INTERVIEW_PURPOSE))


def _duo_switch(location_id):
    """(state, detail): "on", "off" or "error".

    Duo's switch is the podcast_guest_invite_hook_url custom value, the way
    Roundtable's is podcast_roundtable_invite_hook_url (group_record._roundtable_switch):
    the template ships the placeholder and setup writes a real address only for
    a client that uses Podcast Duo. Missing or placeholder is off, so the intake
    behaves as before; a read failure is an error, treated as a failed send."""
    try:
        guest_invite = _guest_invite_module()
    except Exception as exc:  # noqa: BLE001 - report the class only
        return "error", "guest_invite.py could not be loaded: %s" % type(exc).__name__
    try:
        client = guest_invite._make_client(location_id)
        value = guest_invite._custom_value(client, guest_invite.HOOK_CUSTOM_VALUE)
    except Exception as exc:  # noqa: BLE001 - a read failure is not off
        return "error", "Duo switch check failed: %s" % _short_detail(exc, 200)
    if not value or guest_invite.PLACEHOLDER_VALUE in value.upper():
        return "off", ("Duo is off: %s is missing or holds the placeholder"
                       % guest_invite.HOOK_CUSTOM_VALUE)
    return "on", ""


def _run_guest_invite(argv, db_path):
    """Run guest_invite.py against the job database and read its one JSON
    answer, the way group_record.py's _run_script does: exit 0 sent, 2 refused
    by a pre-send check, other failed. Returns (exit_code, payload or None,
    detail)."""
    if not os.path.isfile(GUEST_INVITE_SCRIPT):
        return 127, None, "guest_invite.py is missing"
    env = dict(os.environ)
    env["PODCAST_DB_PATH"] = db_path
    cmd = [sys.executable or "python3", GUEST_INVITE_SCRIPT] + [str(a) for a in argv]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=GUEST_INVITE_TIMEOUT_SECONDS, env=env)
    except subprocess.TimeoutExpired:
        return 124, None, "guest_invite.py timed out"
    except OSError as exc:
        return 126, None, "guest_invite.py could not start: %s" % type(exc).__name__
    payload = _parse_json_stdout(proc.stdout)
    detail = ""
    if proc.returncode != 0:
        if isinstance(payload, dict):
            detail = payload.get("error") or payload.get("reason") or ""
        detail = _short_detail(detail or ("exit %d" % proc.returncode))
    return proc.returncode, payload, detail


def _duo_invitation_lock(db_path, job_id):
    """Non-blocking exclusive lock for one job's Duo invitation step.

    Held from the first read through the guest_invite.py call so two
    deliveries of the same job can never both invite; the OS releases it if
    the worker dies. The file name is a digest of the job ID only. Returns
    (fd, why): why is "" on success, busy or error otherwise.
    """
    key = hashlib.sha256(str(job_id).encode("utf-8")).hexdigest()[:24]
    path = os.path.join(os.path.dirname(os.path.abspath(db_path)),
                        ".duo-invite-%s.lock" % key)
    try:
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        return None, "error"
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            os.close(fd)
        except OSError:
            pass
        return None, "busy"
    return fd, ""


def _duo_invitation(job_id):
    """Make, finish or reuse the one interview invitation for a Duo interview
    job. Returns None when the job is not a Duo interview job, else a small
    result dict with action already_invited, sent, resent, refused, off or
    failed.

    One exclusive lock per job is held from the first read through the end of
    the guest_invite.py call, and the invitations are read under it, so two
    deliveries of the same event at once send one link. A delivery that finds
    the lock taken leaves the invitation to the holding delivery and answers
    already_invited, as a repeat does. A live invitation (sent, opened,
    finished) is reused: no second invitation and no second message. An
    undelivered invitation (state created: its send failed) is finished with
    guest_invite.py resend. Otherwise guest_invite.py create makes the
    invitation. The opt-out, finished and time checks and the delivery all
    stay in guest_invite.py."""
    db_path = _db_path()
    lock_fd, why = _duo_invitation_lock(db_path, job_id)
    if why:
        job = _invitation_job(db_path, job_id)
        if job is None \
                or _product_value(job.get("product")) != DUO_PRODUCT \
                or str(job.get("mode") or "").strip() != INTERVIEW_MODE:
            return None
        if why == "busy":
            return {"action": "already_invited"}
        return {"action": "failed",
                "detail": "the Duo invitation lock could not be taken"}
    try:
        return _duo_invitation_under_lock(job_id, db_path)
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(lock_fd)
        except OSError:
            pass


def _duo_invitation_under_lock(job_id, db_path):
    """The invitation read and make/resend, under the job's exclusive lock."""
    job = _invitation_job(db_path, job_id)
    if job is None:
        return None
    if _product_value(job.get("product")) != DUO_PRODUCT \
            or str(job.get("mode") or "").strip() != INTERVIEW_MODE:
        return None
    contact_id = str(job.get("contact_id") or "").strip()
    location_id = str(job.get("location_id") or "").strip()
    if not contact_id or not location_id:
        return {"action": "failed", "detail": "the job has no guest contact or location"}
    invitations = _interview_invitations(db_path, job_id, contact_id)
    if invitations is None:
        return {"action": "failed", "detail": "the job database could not be read"}
    latest = invitations[0] if invitations else None
    latest_state = str(latest.get("state") or "").strip().lower() if latest else ""
    if latest is not None and latest_state in INVITE_LIVE_STATES:
        return {"action": "already_invited",
                "invitation_id": str(latest.get("invitation_id") or ""),
                "state": latest_state}
    switch, detail = _duo_switch(location_id)
    if switch == "off":
        return {"action": "off", "detail": detail}
    if switch != "on":
        return {"action": "failed", "detail": detail}
    if latest is not None and latest_state == "created":
        argv = ["resend", "--invitation-id", str(latest.get("invitation_id") or "")]
    else:
        argv = ["create", "--job-id", job_id, "--contact-id", contact_id,
                "--purpose", INTERVIEW_PURPOSE]
    rc, payload, detail = _run_guest_invite(argv, db_path)
    payload = payload if isinstance(payload, dict) else {}
    if rc == 0:
        return {"action": "resent" if argv[0] == "resend" else "sent",
                "invitation_id": str(payload.get("invitation_id") or ""),
                "state": str(payload.get("status") or "") or "sent"}
    if rc == 2:
        return {"action": "refused",
                "invitation_id": str(payload.get("invitation_id") or ""),
                "detail": _short_detail(payload.get("reason") or detail)}
    return {"action": "failed",
            "invitation_id": str(payload.get("invitation_id") or ""),
            "detail": detail or ("guest_invite.py %s exited %d" % (argv[0], rc))}


def _run_duo_invitation(job_id, base, verdict):
    """The Duo invitation step after the survey job is bridged. The job row
    decides (product Duo, interview mode), so Basic, Personal and Roundtable
    jobs and the test-gated canary never invite. A failed make or send leaves
    the survey and the job saved, records the problem for the operator, and a
    later delivery of the same event finishes it."""
    if not job_id:
        return
    try:
        result = _duo_invitation(str(job_id))
    except Exception as exc:  # noqa: BLE001 - never break the fast-ACK
        result = {"action": "failed", "detail": "unexpected error: %s" % type(exc).__name__}
    if result is None:
        return
    verdict["duo_invitation"] = result
    if result.get("action") == "failed":
        try:
            verdict["operator_alert"] = emit_operator_alert(
                "duo_invitation_failed", base, job=str(job_id), detail=result.get("detail"))
        except Exception:  # noqa: BLE001 - an alert write never fails the intake
            pass


def _event_envelope(body):
    """The event object inside body, unwrapping the known webhook containers
    (customData, data and the others mapper.py flattens) when the exact event
    source marker sits inside one. None when body is not an event."""
    if not isinstance(body, dict):
        return None
    if body.get("source") == EVENT_SOURCE:
        return body
    for name in mapper.KNOWN_CONTAINERS:
        inner = body.get(name)
        if isinstance(inner, dict):
            found = _event_envelope(inner)
            if found is not None:
                return found
    return None


def _is_event_body(body):
    """True when body, or a known wrapped container in it, carries the exact
    event source marker."""
    return _event_envelope(body) is not None


def _event_validation_error(body):
    """Return the first invalid event field name, or None when the shape holds."""
    event_id = body.get("event_id")
    if not isinstance(event_id, str) or EVENT_ID_RE.fullmatch(event_id) is None:
        return "event_id"
    event_name = body.get("event")
    if not isinstance(event_name, str) or not event_name.strip():
        return "event"
    at = body.get("at")
    if not isinstance(at, str) or not at.strip():
        return "at"
    if event_name == MIC_REFUSED:
        screen = body.get("screen")
        if screen is None and isinstance(body.get("data"), dict):
            screen = body["data"].get("screen")
        if screen not in MIC_SCREENS:
            return "screen"
    return None


def _plain_text(value):
    if value is None:
        return ""
    return " ".join(str(value).split())


def _roundtable_fields(body):
    """Host form values: a nested data object plus flat top-level fields."""
    data = body.get("data") if isinstance(body.get("data"), dict) else {}
    fields = dict(data)
    for key, value in body.items():
        if key != "data":
            fields[key] = value
    return fields


def _roundtable_stable_id(body):
    """Stable event id from the contact, topic, question and guest list, so a
    repeat of the same host form is one Roundtable and a changed topic is new."""
    fields = _roundtable_fields(body)
    data = body.get("data") if isinstance(body.get("data"), dict) else {}
    guests = []
    raw = data.get("guests")
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, dict):
                guests.append([_plain_text(entry.get(key))
                               for key in ("name", "email", "mobile")])
    else:
        for index in range(1, ROUNDTABLE_GUEST_SLOTS + 1):
            guests.append([_plain_text(fields.get("guest_%d_%s" % (index, part)))
                           for part in ("name", "email", "mobile")])
    seed = [
        _plain_text(body.get("contact_id") or data.get("host_contact_id")),
        _plain_text(fields.get("topic")),
        _plain_text(fields.get("main_question")),
        guests,
    ]
    text = json.dumps(seed, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _blank_event_field(value):
    return value is None or (isinstance(value, str) and not value.strip())


def _normalize_roundtable_event(body):
    """A Convert and Flow workflow sends only flat text fields with no event
    id or time. Give a roundtable_start event those two shared event fields,
    deriving a stable id; any supplied value stays as sent, so every other
    event and any bad supplied field still fail the normal validation."""
    if not isinstance(body, dict) or body.get("event") != ROUNDTABLE_START:
        return body
    if not _blank_event_field(body.get("event_id")) \
            and not _blank_event_field(body.get("at")):
        return body
    out = dict(body)
    if _blank_event_field(body.get("event_id")):
        out["event_id"] = _roundtable_stable_id(body)
    if _blank_event_field(body.get("at")):
        out["at"] = _iso_now()
    return out


def _event_terminal_dir(events_dir, filename):
    """Return done/failed/unknown when a terminal copy of the event already exists."""
    for sub in EVENT_TERMINAL_DIRS:
        if os.path.isfile(os.path.join(events_dir, sub, filename)):
            return sub
    return None


def _event_duplicate_verdict(event_name, event_id, already_in):
    """Accepted result for an event_id that was already saved or handled."""
    return {"ack_http": 200, "ok": True, "status": "accepted",
            "event": event_name, "event_id": event_id, "duplicate": True,
            "already_in": already_in}


def _write_event_file(events_dir, filename, body):
    """Durably create events/<filename> exclusively (file 0600, folder 0700).

    Writes the JSON to a temp sibling, fsyncs it, then hard-links it to the final
    name, so the event file appears only complete and a second delivery of the
    same event_id loses the link. Returns True only when this call created it.
    """
    os.makedirs(events_dir, mode=0o700, exist_ok=True)
    try:
        os.chmod(events_dir, 0o700)
    except OSError:
        pass
    target = os.path.join(events_dir, filename)
    payload = json.dumps(body, sort_keys=True, indent=2, ensure_ascii=False).encode("utf-8")
    tmp = os.path.join(os.path.dirname(events_dir),
                       ".podcast-event-%d-%d.tmp" % (os.getpid(), time.time_ns()))
    fd = None
    try:
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except OSError:
        fd = None
    if fd is not None:
        created = None
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            try:
                os.link(tmp, target)
                created = True
            except FileExistsError:
                created = False
            except OSError:
                created = None
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        if created is not None:
            if created:
                try:
                    dfd = os.open(events_dir, os.O_RDONLY)
                    try:
                        os.fsync(dfd)
                    finally:
                        os.close(dfd)
                except OSError:
                    pass
            return created
    # Fallback for a filesystem without hard links: exclusive create + write.
    try:
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return False
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
    except OSError:
        try:
            os.unlink(target)
        except OSError:
            pass
        raise
    return True


def _parse_json_stdout(text):
    """Parse the one JSON object job_events.py prints on stdout."""
    stripped = (text or "").strip()
    if not stripped:
        return None
    candidates = [stripped]
    lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    if lines:
        candidates.append(lines[-1])
    for candidate in candidates:
        try:
            obj = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def _handle_event(body, config):
    """Validate and durably save one event, then run job_events.py on that file.

    Never falls through to survey logic. Returns the job_events.py result, an
    accepted duplicate result, a rejected result for a bad event shape, or an
    error result when the event cannot be saved.
    """
    body = _event_envelope(body) or body
    body = _normalize_roundtable_event(body)
    field = _event_validation_error(body)
    if field:
        return {"ack_http": 200, "status": "rejected", "reason": "invalid_event",
                "invalid_field": field}
    event_id = body["event_id"]
    event_name = body["event"]
    filename = event_id + ".json"
    events_dir = _events_dir()
    target = os.path.join(events_dir, filename)
    if (os.path.basename(target) != filename
            or os.path.dirname(os.path.abspath(target)) != os.path.abspath(events_dir)):
        return {"ack_http": 200, "status": "rejected", "reason": "invalid_event",
                "invalid_field": "event_id"}
    already = _event_terminal_dir(events_dir, filename)
    if already or os.path.exists(target):
        return _event_duplicate_verdict(event_name, event_id, already or "pending")
    base = (config or {}).get("base")
    try:
        created = _write_event_file(events_dir, filename, body)
    except OSError as exc:
        return {"ack_http": 500, "status": "error", "reason": "event_save_failed",
                "operator_alert": emit_operator_alert("event_save_failed", base,
                                                      detail=type(exc).__name__)}
    if not created:
        return _event_duplicate_verdict(event_name, event_id,
                                        _event_terminal_dir(events_dir, filename) or "pending")
    # A concurrent worker may have finished this event_id between the check and
    # our link: the freshly created copy is then the duplicate, so remove it.
    already = _event_terminal_dir(events_dir, filename)
    if already:
        try:
            os.unlink(target)
        except OSError:
            pass
        return _event_duplicate_verdict(event_name, event_id, already)
    if not os.path.isfile(JOB_EVENTS_SCRIPT):
        return {"ack_http": 200, "ok": True, "status": "accepted", "event": event_name,
                "event_id": event_id, "duplicate": False, "queued": True}
    argv = [sys.executable or "python3", JOB_EVENTS_SCRIPT, "handle", "--payload", target]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=EVENT_HANDLE_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ack_http": 200, "ok": True, "status": "accepted", "event": event_name,
                "event_id": event_id, "duplicate": False, "queued": True,
                "error": type(exc).__name__}
    result = _parse_json_stdout(proc.stdout)
    if result is not None:
        result.setdefault("ack_http", 200)
        return result
    return {"ack_http": 200, "ok": True, "status": "accepted", "event": event_name,
            "event_id": event_id, "duplicate": False, "queued": True,
            "exit_code": proc.returncode}


def _product_value(value):
    return str(value or "").strip().lower() or job_key.DEFAULT_PRODUCT


def _legacy_duplicate_record(legacy_key, canonical, base):
    """The ledger record stored under the pre-change job key when its stored
    payload is the same submission: same invitation_id and same product (a
    stored absent product reads as basic, the mapper default). Otherwise None,
    so a new invitation or product still makes its own job."""
    record = ledger.read_record(legacy_key, base)
    if record is None:
        return None
    try:
        stored = json.loads(
            Path(ledger.payload_path(legacy_key, base)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(stored, dict):
        return None
    if _product_value(stored.get("product")) != _product_value(canonical.get("product")):
        return None
    stored_inv = str(stored.get("invitation_id") or "").strip()
    incoming_inv = str(canonical.get("invitation_id") or "").strip()
    if stored_inv != incoming_inv:
        return None
    return record


def handle(body, config, tables=None, client=None):
    """Run the full deterministic fast-ACK pipeline. Returns the ACK verdict."""
    if _is_event_body(body):  # podcast-event gate: runs before any survey logic
        return _handle_event(body, config)
    tables = tables or mapper.load_tables()
    base = config.get("base")
    expected_loc = config.get("expected_location_id")

    result = mapper.map_payload(body, tables, expected_location_id=expected_loc)
    canonical = result["canonical"]

    # Tenant check is HARD: a wrong-tenant payload is quarantined and NOTHING is
    # processed, so cross-client contamination is structurally impossible.
    if result["status"] == "tenant_mismatch":
        qpath = ledger.quarantine(body, "tenant_mismatch", base=base)
        verdict = {"ack_http": 200, "status": "quarantined", "job": None,
                   "quarantine": qpath}
        verdict["operator_alert"] = emit_operator_alert(
            "tenant_mismatch", base,
            detail="payload location_id does not match this client's configured Location ID",
            quarantine=qpath)
        _short_circuit_flow(client, config, {"podcast_webhook_terminal": "quarantined"},
                            base, verdict, fail=True,
                            summary="wrong-tenant payload quarantined")
        return verdict

    # Per-field string-length limit (checked after mapping; Section R-33).
    max_field_chars = _read_max_field_chars()
    over_fields = _check_field_lengths(canonical, max_field_chars)
    if over_fields:
        over_names = [f for f, _ in over_fields]
        verdict = {"ack_http": 200, "status": "rejected", "job": None,
                   "reason": "field_length_limit",
                   "overlimit_fields": over_names}
        verdict["operator_alert"] = emit_operator_alert(
            "field_length_limit", base,
            detail="fields over %d chars: %s" % (max_field_chars,
                  ", ".join(over_names)))
        _short_circuit_flow(client, config,
                            {"podcast_webhook_terminal": "rejected",
                             "reason": "field_length_limit"}, base, verdict,
                            fail=True, summary="over-limit fields rejected")
        return verdict

    # Job key. contact_id anchors it; a needs_input payload missing contact_id gets
    # a degraded no-identity key so it is still persisted and deduped.
    jk, err = job_key.compute_job_key(canonical)
    if err:
        jk = "pd-noident-%s" % job_key.canonical_hash(canonical)

    if result["status"] == "needs_input":
        initial_state = "needs_input"
    elif _is_test_gated(canonical, config):
        initial_state = "test"
    else:
        initial_state = "received"

    retry_flag = bool(canonical.get("retry"))
    # A repeat of a submission stored under the pre-change job key (before
    # product and invitation_id were hashed) is the same job only when the
    # stored invitation and product match; register it as a duplicate against
    # that older key instead of claiming a second job.
    legacy_jk, _legacy_err = job_key.legacy_job_key(canonical)
    if legacy_jk and legacy_jk != jk:
        try:
            legacy_record = _legacy_duplicate_record(legacy_jk, canonical, base)
            if legacy_record is not None:
                legacy_record = ledger.register_duplicate(legacy_jk, base=base)
        except ledger.LedgerCorruption as exc:
            return {"ack_http": 500, "status": "error", "job": legacy_jk,
                    "operator_alert": emit_operator_alert(
                        "ledger_corruption", base, job=legacy_jk, detail=str(exc))}
        if legacy_record is not None:
            verdict = {"ack_http": 200, "job": legacy_jk,
                       "decision": "duplicate",
                       "state": legacy_record.get("state"),
                       "status": "duplicate",
                       "delivery_count":
                           legacy_record["attempts"]["delivery_count"]}
            _short_circuit_flow(client, config,
                                {"podcast_webhook_terminal": "duplicate",
                                 "job_key": legacy_jk}, base, verdict)
            if initial_state != "test" and legacy_record.get("state") != "test":
                _run_duo_invitation(legacy_record.get("sqlite_job_id"), base, verdict)
            return verdict
    try:
        claim = ledger.dedup_claim(jk, canonical, state=initial_state,
                                   retry_flag=retry_flag, base=base)
    except ledger.LedgerCorruption as exc:
        return {"ack_http": 500, "status": "error", "job": jk,
                "operator_alert": emit_operator_alert("ledger_corruption", base,
                                                      job=jk, detail=str(exc))}

    decision = claim["decision"]
    verdict = {"ack_http": 200, "job": jk, "decision": decision,
               "state": claim["record"].get("state")}

    if decision == "duplicate":
        verdict["status"] = "duplicate"
        verdict["delivery_count"] = claim["record"]["attempts"]["delivery_count"]
        _short_circuit_flow(client, config,
                            {"podcast_webhook_terminal": "duplicate", "job_key": jk},
                            base, verdict)
        # A repeated webhook, an operator retry or a later delivery of the same
        # Duo event reuses the live invitation or finishes an undelivered one.
        if initial_state != "test" and claim["record"].get("state") != "test":
            _run_duo_invitation(claim["record"].get("sqlite_job_id"), base, verdict)
        return verdict

    # A fresh accept (or operator-sanctioned retry of a failed job).
    if initial_state == "needs_input":
        verdict["status"] = "accepted-incomplete"
        verdict["missing"] = result["missing"]
        verdict["operator_alert"] = emit_operator_alert(
            "needs_input", base, job=jk, missing=result["missing"])
        _short_circuit_flow(client, config,
                            {"podcast_webhook_terminal": "needs_input", "job_key": jk},
                            base, verdict, waiting=True, current_step="needs_input")
        return verdict

    if initial_state == "test":
        # A designated canary is terminal at intake.  It is not a production
        # acceptance and the route must not hand it to the step driver.
        verdict["status"] = "test"
        verdict["test"] = True
        _bridge_and_record(jk, canonical, base, config, verdict, client)
        _short_circuit_flow(client, config,
                            {"podcast_webhook_terminal": "test", "job_key": jk},
                            base, verdict)
        return verdict

    verdict["status"] = "accepted"
    if decision == "retry":
        verdict["retry"] = True
    _bridge_and_record(jk, canonical, base, config, verdict, client)
    if verdict.get("bridge") != "ok":
        # The ledger claim is durable, but a missing canonical SQLite job means
        # there is no valid execution owner.  Never run production from a
        # bridge_error placeholder.
        verdict["status"] = "bridge_failed"
        _short_circuit_flow(client, config,
                            {"podcast_webhook_terminal": "bridge_failed", "job_key": jk},
                            base, verdict, waiting=True, current_step="bridge_failed")
        return verdict
    # Right after the job and its stored payload exist: a Duo interview job
    # gets its one guest invitation. (The test-gated canary returned above.)
    _run_duo_invitation(verdict.get("job_id"), base, verdict)
    _launch_pipeline(client, config, jk, base, verdict)
    return verdict


# =============================================================================
# CLI
# =============================================================================
def _config_from_env(args):
    return {
        "expected_location_id": os.environ.get(ENV_LOCATION),
        "test_contact_id": os.environ.get(ENV_TEST_CONTACT),
        "route_id": os.environ.get(ENV_ROUTE),
        "session_key": os.environ.get(ENV_SESSION),
        "controller_id": os.environ.get(ENV_CONTROLLER),
        "base": args.base,
        "mode": args.mode,
        "flow_id": args.flow_id,
    }


def _safe_verdict(verdict):
    """The ACK carries no PII and no secret: job key, status, counts, and alert
    labels only. The raw body and canonical answers never appear here."""
    keep = ("ack_http", "status", "job", "decision", "state", "delivery_count",
            "missing", "flow_id", "advance", "test", "retry", "quarantine",
            "flow_op", "operator_alert", "overlimit_fields", "reason",
            "job_id", "bridge", "bridge_error",
            "ok", "event", "event_id", "duplicate", "already_in", "queued",
            "moved_to", "tries", "exit_code", "case_open", "error", "reasons",
            "handler", "invalid_field")
    return {k: verdict[k] for k in keep if k in verdict}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Podcast Engine deterministic intake handler.")
    ap.add_argument("cmd", nargs="?", choices=("handle",))
    ap.add_argument("--payload", help="path to the raw inbound JSON body")
    ap.add_argument("--mode", choices=("no-flow", "in-flow", "trigger-flow"), default="no-flow")
    ap.add_argument("--flow-id", dest="flow_id", help="in-flow mode: the plugin-created flowId")
    ap.add_argument("--base", help="ledger base dir (default ~/.openclaw/state/podcast-engine)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--signature", help="X-Podcast-Intake-Signature header value for HMAC verification")
    ap.add_argument("--trusted-gateway", action="store_true",
                    help="accept only the post-Bearer gateway handoff used by the registered trigger-flow route")
    ap.add_argument("--self-test", dest="self_test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()
    if args.cmd != "handle":
        ap.error("a command is required (handle) or --self-test")
    if not args.payload or not Path(args.payload).is_file():
        ap.error("handle needs --payload FILE")
    try:
        raw_bytes = Path(args.payload).read_bytes()
    except OSError as exc:
        print("FATAL: cannot read --payload: %s" % exc, file=sys.stderr)
        return EXIT_USAGE

    # Payload-size limit: checked on the raw bytes BEFORE signature verification
    # and parsing, so a multi-megabyte payload is rejected at the boundary with no
    # further processing (Section R-33).
    max_bytes = _read_max_payload_bytes()
    if len(raw_bytes) > max_bytes:
        print("REJECT: payload size %d exceeds limit %d (%s)" %
              (len(raw_bytes), max_bytes, ENV_MAX_PAYLOAD_BYTES), file=sys.stderr)
        return EXIT_HANDLER_ERROR

    # Inbound HMAC-SHA256 verification (before any parsing).  The registered
    # /hooks mapping is already authenticated by the gateway Bearer token and
    # cannot retain the original external header, so it uses this explicit,
    # narrowly scoped trusted handoff instead of pretending an absent HMAC
    # traversed the mapping.
    secret = os.environ.get(ENV_INBOUND_SECRET)
    sig_header = os.environ.get(SIGNATURE_HEADER)
    if args.signature:
        sig_header = args.signature  # CLI override for testing
    if args.trusted_gateway:
        if args.mode != "trigger-flow" or not os.environ.get(ENV_ROUTE, "").startswith("podcast-intake-"):
            print("REJECT: trusted gateway handoff is only valid for a registered trigger-flow route", file=sys.stderr)
            return EXIT_HANDLER_ERROR
    elif secret is None:
        print("REJECT: no PODCAST_INTAKE_INBOUND_SECRET configured; refusing an unsigned intake",
              file=sys.stderr)
        return EXIT_HANDLER_ERROR
    elif not _verify_signature(raw_bytes, sig_header, secret):
        print("REJECT: inbound signature missing or invalid", file=sys.stderr)
        return EXIT_HANDLER_ERROR

    try:
        body = json.loads(raw_bytes)
    except (ValueError) as exc:
        print("FATAL: cannot parse --payload JSON: %s" % exc, file=sys.stderr)
        return EXIT_USAGE

    config = _config_from_env(args)
    client = None
    if args.mode in ("in-flow", "trigger-flow"):
        try:
            client = FlowClient(route_id=config.get("route_id"))
        except FlowError as exc:
            print("FATAL: %s" % exc, file=sys.stderr)
            return EXIT_HANDLER_ERROR

    verdict = handle(body, config, client=client)
    ack = _safe_verdict(verdict)
    if args.json:
        print(json.dumps(ack, indent=2, sort_keys=True))
    else:
        print("ack %s %s job=%s" % (verdict.get("ack_http"), verdict.get("status"),
                                    verdict.get("job")))
    return EXIT_OK if verdict.get("ack_http", 500) < 500 else EXIT_HANDLER_ERROR


# =============================================================================
# SELF-TEST (temp base dir, in-memory fake gateway; no live gateway, no real env)
# =============================================================================
def self_test():
    import tempfile
    _iso = tempfile.mkdtemp(prefix="pd-handler-iso-")
    for _k, _v in (("PODCAST_DB_PATH", "podcast-engine.db"), ("PODCAST_LEDGER_DIR", "intake-ledger"), ("PODCAST_JOBINDEX_DIR", "job-index")):
        os.environ[_k] = os.path.join(_iso, _v)
    from flow_client import _FakeGateway
    ok = True

    def check(name, cond):
        nonlocal ok
        ok = ok and bool(cond)
        print("  [%s] %s" % ("PASS" if cond else "MISS", name))

    tables = mapper.load_tables()
    loc = "LOC0000000000000000abcd"
    tmp = tempfile.mkdtemp(prefix="pd-handler-")

    def full_payload(**over):
        data = {
            "mode": "Interview Style Podcast",
            "style": "Counter Intuitive (challenge the obvious)",
            "contactId": "CNThandlertesttest001", "locationId": loc,
            "podcastId": "pb-77", "firstName": "Dana", "show_name": "Quiet Edge",
            "host_name": "Dana", "q1": "Silence is the strategy.",
            "podcast_interview_smiq": "I disclose the AI assist up front.",
        }
        data.update(over)
        return {"data": data}

    base_cfg = {"expected_location_id": loc, "test_contact_id": "CNTtestcontact999",
                "route_id": "podcast-intake-canary",
                "controller_id": "webhooks/podcast-intake-canary",
                "session_key": "podcast:intake:canary", "base": tmp, "mode": "no-flow"}

    # 1) fresh accept (no-flow): 200 accepted, ledger received
    v1 = handle(full_payload(), dict(base_cfg), tables)
    check("fresh accept -> 200 accepted", v1["ack_http"] == 200 and v1["status"] == "accepted")
    check("ledger state received", v1["state"] == "received")
    check("job key has pd- prefix", v1["job"].startswith("pd-"))

    # 2) identical redelivery -> duplicate, no second record
    v2 = handle(full_payload(), dict(base_cfg), tables)
    check("redelivery -> duplicate", v2["status"] == "duplicate" and v2["job"] == v1["job"])
    check("duplicate delivery_count 2", v2["delivery_count"] == 2)

    # 3) one-answer change -> new job (hash sensitivity)
    v3 = handle(full_payload(q1="A different thesis entirely."), dict(base_cfg), tables)
    check("changed answer -> new job", v3["status"] == "accepted" and v3["job"] != v1["job"])

    # 4) missing style -> accepted-incomplete + needs_input + operator alert names it
    v4 = handle({"data": {"mode": "Personal", "contactId": "CNTneedsinput0000001",
                          "locationId": loc, "podcastId": "pb-1", "firstName": "Ann",
                          "q1": "x"}}, dict(base_cfg), tables)
    check("missing style -> accepted-incomplete", v4["status"] == "accepted-incomplete")
    check("needs_input state", v4["state"] == "needs_input" and "style" in v4["missing"])
    check("operator alert emitted for needs_input", v4["operator_alert"]["condition"] == "needs_input")

    # 5) wrong tenant -> quarantined, nothing processed, alert fired
    v5 = handle(full_payload(locationId="SOMEOTHERTENANTID99999"), dict(base_cfg), tables)
    check("wrong tenant -> quarantined", v5["status"] == "quarantined" and v5["job"] is None)
    check("quarantine file exists", Path(v5["quarantine"]).is_file())
    check("tenant alert fired", v5["operator_alert"]["condition"] == "tenant_mismatch")

    # 6) _test flag gated to the designated test contact
    test_cfg = dict(base_cfg); test_cfg["test_contact_id"] = "CNTdesignatedtest01"
    vt = handle(full_payload(contactId="CNTdesignatedtest01", **{"_test": "true"}),
                dict(test_cfg), tables)
    check("test-gated payload -> terminal test", vt["status"] == "test" and vt["state"] == "test" and vt.get("test") is True)
    # a stray _test from a NON-test contact is ignored (treated as real)
    vt2 = handle(full_payload(contactId="CNTrealcontact00001", **{"_test": "true"}),
                 dict(test_cfg), tables)
    check("stray _test ignored -> received", vt2["state"] == "received")

    # 7) operator-alert log is a durable operator-only artifact (0600), no secrets
    alog = _alert_log_path(tmp)
    check("operator-alert log written", alog.is_file())
    check("operator-alert log mode 0600", oct(alog.stat().st_mode & 0o777) == "0o600")

    # 8) IN-FLOW mode: the plugin created a flow; a duplicate closes it, an accept advances
    fake = _FakeGateway()
    client = FlowClient(route_id="podcast-intake-canary", transport=fake.transport,
                        sleep=lambda _s: None)
    st, resp = client.create_flow("intake", state_json={"engine": "podcast"})
    fid = client._extract_flow(resp)["flowId"]
    inflow_cfg = dict(base_cfg); inflow_cfg["mode"] = "in-flow"; inflow_cfg["flow_id"] = fid
    tmp2 = tempfile.mkdtemp(prefix="pd-handler-inflow-"); inflow_cfg["base"] = tmp2
    vf1 = handle(full_payload(contactId="CNTinflowaccept0001"), dict(inflow_cfg), tables, client=client)
    check("in-flow fresh accept advances", vf1["status"] == "accepted" and vf1.get("advance") is True)

    st2, resp2 = client.create_flow("intake2", state_json={"engine": "podcast"})
    fid2 = client._extract_flow(resp2)["flowId"]
    dup_cfg = dict(inflow_cfg); dup_cfg["flow_id"] = fid2
    handle(full_payload(contactId="CNTinflowaccept0001"), dict(dup_cfg), tables, client=client)  # first claim
    vf2 = handle(full_payload(contactId="CNTinflowaccept0001"), dict(dup_cfg), tables, client=client)  # redelivery
    check("in-flow duplicate closes its flow", vf2["status"] == "duplicate"
          and vf2.get("flow_op", {}).get("ok") is True
          and fake.flows[fid2]["status"] == "done")

    # 9) TRIGGER-FLOW mode: handler creates the managed flow; its controller runbook
    # advances Step 1 in the podcast agent's OWN turn. The handler dispatches NO
    # sub-agent (sub-agents get no Model Context Protocol; Step 1 onward is tool-bearing).
    tf_cfg = dict(base_cfg); tf_cfg["mode"] = "trigger-flow"
    tmp3 = tempfile.mkdtemp(prefix="pd-handler-trigger-"); tf_cfg["base"] = tmp3
    before = fake.counter
    runs_before = len(fake.task_runtimes)
    vtf = handle(full_payload(contactId="CNTtriggerflow00001"), dict(tf_cfg), tables, client=client)
    check("trigger-flow creates a flow", vtf["status"] == "accepted"
          and vtf.get("flow_id") and fake.counter == before + 1)
    check("trigger-flow advances in the agent's own turn", vtf.get("advance") is True)
    check("trigger-flow dispatches NO sub-agent (no MCP-less run_task)",
          len(fake.task_runtimes) == runs_before)
    rec = ledger.read_record(vtf["job"], tmp3)
    check("trigger-flow records flow_id in ledger", rec.get("flow_id") == vtf["flow_id"])

    # 10) PAYLOAD-SIZE LIMIT: a multi-megabyte payload is rejected BEFORE signature
    # verification or parsing (Section R-33). Override the env to a low limit and
    # verify that raw bytes exceeding it are rejected with EXIT_HANDLER_ERROR.
    # A signing secret is set so the signed at-limit call reaches the size gate
    # with a valid HMAC; an unsigned call without a secret is refused.
    self_test_secret = "intake-handler-self-test-secret"
    os.environ[ENV_INBOUND_SECRET] = self_test_secret

    def _signature_args(payload_file):
        raw = Path(payload_file).read_bytes()
        digest = hmac.HMAC(self_test_secret.encode("utf-8"), raw, "sha256").hexdigest()
        return ["--signature", SIGNATURE_PREFIX + digest]

    small_limit = 200
    os.environ[ENV_MAX_PAYLOAD_BYTES] = str(small_limit)
    tmp_payload_file = tmp + "/oversize_payload.json"
    with open(tmp_payload_file, "w", encoding="utf-8") as fh:
        json.dump({"data": {"mode": "Interview", "contactId": "CNTpayloadtest00001",
                   "locationId": loc, "q1": "x" * (small_limit + 50)}}, fh)
    # Simulate the main() payload-size check path by calling main with test args.
    exit_code = main(["handle", "--payload", tmp_payload_file,
                      "--base", tmp, "--mode", "no-flow"] + _signature_args(tmp_payload_file))
    check("oversize payload rejected before signature verification",
          exit_code == EXIT_HANDLER_ERROR)
    # A payload AT the limit should pass; use main() with env vars so the
    # payload-size gate in main() is actually exercised.
    os.environ[ENV_LOCATION] = loc
    at_limit_data = {"data": {"mode": "Interview", "contactId": "CNTattest99",
                     "locationId": loc, "q1": "ok"}}
    with open(tmp_payload_file, "w", encoding="utf-8") as fh:
        json.dump(at_limit_data, fh)
    actual_size = Path(tmp_payload_file).stat().st_size
    os.environ[ENV_MAX_PAYLOAD_BYTES] = str(actual_size)
    exit_code_at = main(["handle", "--payload", tmp_payload_file,
                          "--base", tmp, "--mode", "no-flow"] + _signature_args(tmp_payload_file))
    check("payload at limit accepted", exit_code_at == EXIT_OK)
    # With the secret gone an unsigned direct call is refused, never accepted.
    del os.environ[ENV_INBOUND_SECRET]
    exit_unsigned = main(["handle", "--payload", tmp_payload_file,
                          "--base", tmp, "--mode", "no-flow"])
    check("unsigned intake refused when no secret is set", exit_unsigned == EXIT_HANDLER_ERROR)
    # Restore the env so later tests are not affected.
    del os.environ[ENV_MAX_PAYLOAD_BYTES]

    # 11) FIELD-CHARACTER LIMIT: a string field exceeding the configurable max is
    # rejected with a clear reason (Section R-33). Override the env to a low limit
    # and verify the verdict.
    small_field_limit = 100
    os.environ[ENV_MAX_FIELD_CHARS] = str(small_field_limit)
    over_field_cfg = dict(base_cfg)
    over_field_tmp = tempfile.mkdtemp(prefix="pd-handler-fieldlimit-")
    over_field_cfg["base"] = over_field_tmp
    vf_over = handle(full_payload(q1="x" * (small_field_limit + 1)),
                     dict(over_field_cfg), tables)
    check("over-limit field rejected", vf_over["status"] == "rejected"
          and vf_over.get("reason") == "field_length_limit"
          and "q1_answer" in vf_over.get("overlimit_fields", []))
    check("over-limit field alert fired",
          vf_over.get("operator_alert", {}).get("condition") == "field_length_limit")
    # A field AT the limit should be accepted.
    vf_at = handle(full_payload(q1="x" * small_field_limit),
                   dict(over_field_cfg), tables)
    check("field at limit accepted", vf_at["status"] == "accepted")
    del os.environ[ENV_MAX_FIELD_CHARS]

    print("== intake_handler self-test: %s ==" % ("ALL ASSERTIONS PASSED" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

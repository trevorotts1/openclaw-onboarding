"""cc_sync.py — drama-song factory board sync to Command Center.

Board family: POST /api/ad-campaigns + PATCH /api/ad-campaigns/[id]
(stage-card family). NOT /api/campaigns, NOT Skill 47 cc_board.py default URL.

Contract re-read 2026-11-11 at blackceo-command-center main 86bd193f:
  POST and GET /api/ad-campaigns, PATCH and GET /api/ad-campaigns/[id]

Completion contract (S75-033): the create carries the typed marker
contract={"kind": "skill75", "version": 1} (CampaignContractSchema) plus the
run's requester record, and a move may carry an approval and a review envelope
(Skill75ApprovalEnvelopeSchema / Skill75ReviewEnvelopeSchema), which the board
persists as the durable records its Skill 75 completion guard reads.

Completion contract (S75-033): the create carries the typed marker
contract={"kind": "skill75", "version": 1} (CampaignContractSchema) plus the
run's requester record, and a move may carry an approval and a review envelope
(Skill75ApprovalEnvelopeSchema / Skill75ReviewEnvelopeSchema), which the board
persists as the durable records its Skill 75 completion guard reads.

Directive 20.5 rules enforced here:
  stable keys (job_id == campaign_id == tasks.campaign_id, stage_slug);
  retries update existing cards, stale transitions rejected, never duplicated;
  durable outbox pending -> sent -> acked; rejected = terminal, never sent;
  acknowledged registration required (2xx + idempotent-replay proof), never
  "attempted write counts as done"; replay preserves order + tenant isolation.

Durable state (W08-U1 / finding D13): the outbox defaults to a FILE bound to
the tenant and run identity (default_outbox_path), never :memory:. Passing
db_path=":memory:" is an explicit test seam only. An outage keeps rows
pending/sent in that file (pending_sync() is the visible synchronization
state) and a later flush replays them idempotently -- same key, same row, no
second campaign, no manual database edits. stage_receipts holds the evidence
identity of stage review/completion so a replay can return the existing
receipt instead of re-running transitions. events() projects the run's
state, approval request/decision, failure, recovery and deliverable events
from the same durable rows -- one source of truth.

Out of scope (explicit): POST /api/tasks/{id}/return-to-orchestrator handback
(task family, worker->orchestrator path) and any new Kanban implementation.

Stdlib only: hashlib, hmac, json, os, socket, sqlite3, time, urllib.

Outage policy (20.5: which outages permit work, which stop spend):
  conn-refused/DNS (never dispatched) -> back to pending; local UNPAID work may
    continue; flush reports degraded=True (visibility degradation surfaced).
  timeout/5xx (maybe dispatched)     -> stays sent (UNKNOWN); next flush GET-
    reconciles before any resend; no new paid intent is enqueued during outage.
  3xx redirect                       -> never followed; stays sent (UNKNOWN), and
    the operator is told to check the address.
  401/403                            -> AuthError, flush stops; operator fixes creds.
  4xx validation / 409 stale / 404   -> rejected terminal with code; operator reconciles.
Result column holds tiny ack summaries ({http, created|stage|code}) — never raw
HTTP request/response dumps, never secrets. Auth material lives in env only.
"""

import hashlib
import hmac
import json
import os
import socket
import sqlite3
import time
import urllib.error
import urllib.request

AD_STATUSES = ("backlog", "in_progress", "review", "blocked", "done")

# Ad-status projection of server LEGAL_TRANSITIONS (task-lifecycle.ts L146).
# blocked -> {backlog, in_progress} only: blocked -> review/done is STALE (409).
LEGAL_MOVES = {
    "backlog": frozenset({"in_progress", "review", "blocked"}),
    "in_progress": frozenset({"review", "blocked", "backlog"}),
    "review": frozenset({"done", "in_progress", "blocked", "backlog"}),
    "blocked": frozenset({"backlog", "in_progress"}),
    "done": frozenset({"backlog"}),
}

BLOCKED_REASONS = ("decision", "approval", "credential", "payment")
BLOCKED_ON_HUMAN = ("owner", "operator")

PENDING, SENT, ACKED, REJECTED = "pending", "sent", "acked", "rejected"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS outbox(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  key TEXT UNIQUE,
  kind TEXT NOT NULL,
  job_id TEXT NOT NULL,
  stage_slug TEXT,
  workspace TEXT NOT NULL,
  payload TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'pending',
  attempts INTEGER NOT NULL DEFAULT 0,
  result TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS card_state(
  job_id TEXT NOT NULL,
  stage_slug TEXT NOT NULL,
  status TEXT NOT NULL,
  PRIMARY KEY (job_id, stage_slug)
);
CREATE TABLE IF NOT EXISTS epic_ids(
  job_id TEXT PRIMARY KEY,
  epic_id TEXT NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS card_ids(
  job_id TEXT NOT NULL,
  stage_slug TEXT NOT NULL,
  task_id TEXT NOT NULL,
  PRIMARY KEY (job_id, stage_slug)
);
CREATE TABLE IF NOT EXISTS stage_receipts(
  job_id TEXT NOT NULL,
  stage_slug TEXT NOT NULL,
  phase TEXT NOT NULL,
  evidence TEXT NOT NULL,
  reviewer TEXT NOT NULL,
  actor TEXT NOT NULL,
  receipt TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (job_id, stage_slug, phase)
);
"""

#: Command Center contract markers (src/lib/validation.ts CampaignContractSchema,
#: lines 410-413): a discriminated OBJECT, never a bare string.
CONTRACT_SKILL75 = {"kind": "skill75", "version": 1}
CONTRACT_LEGACY = {"kind": "legacy", "version": 1}

#: Required approval artifact kinds (src/lib/validation.ts lines 449-456).
APPROVAL_KINDS = ("script", "lyrics", "character_bible", "music", "storyboard", "final")

#: Envelope field lists the board schema accepts (src/lib/validation.ts lines
#: 519-533 approval, 537-547 review). Anything else is refused here, before it
#: becomes a row the board would reject forever.
APPROVAL_FIELDS = ("contract", "version", "kind", "artifact_kind", "revision",
                   "sha256", "decision", "approver", "decided_at", "thread_id")
REVIEW_FIELDS = ("contract", "version", "kind", "reviewer", "actor", "verdict",
                 "scope", "revision")

#: CC deliverable types (src/lib/validation.ts CreateDeliverableSchema).
DELIVERABLE_TYPES = ("file", "url", "artifact", "image")

#: Run event taxonomy (spec 13: state, approval request/decision, failure,
#: recovery and deliverable events throughout the run). events() projects them
#: from the durable outbox rows.
EVENT_TYPES = ("state", "approval_request", "approval_decision", "failure",
               "recovery", "deliverable")

#: Receipt phases recorded per stage card.
RECEIPT_PHASES = ("review", "done")


def _loud(kind, code, detail):
    """Named, visible failure/warning that reaches the receipt (loud_failure.py)."""
    import os as _os, sys as _sys
    d = _os.path.dirname(_os.path.abspath(__file__))
    while d != _os.path.dirname(d) and not _os.path.exists(_os.path.join(d, "loud_failure.py")):
        d = _os.path.dirname(d)
    if d not in _sys.path:
        _sys.path.insert(0, d)
    import loud_failure
    getattr(loud_failure, kind)(code, detail)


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


class BoardSyncError(Exception):
    pass


class WrongCompanyError(BoardSyncError):
    """Event workspace != bound workspace. Rejected: never stored, never sent."""


class BlockedGateError(BoardSyncError):
    pass


class EvidenceError(BoardSyncError):
    pass


class SelfApprovalError(BoardSyncError):
    pass


class AuthError(BoardSyncError):
    pass


REDIRECT_SENTENCE = (
    "The Command Center address tried to send this call on to another address, so I stopped before "
    "your private token or signature could go there; check that CC_BASE_URL is Command Center's own "
    "address, then try again."
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A followed redirect would carry the token and signature to another address."""

    def redirect_request(self, *args, **kwargs):
        return None


class WorkspaceBindingError(BoardSyncError):
    """Configured binding does not cover this workspace on this host (XR4
    step 3): the remote projection is refused. Local creation and durable
    pending intent continue; nothing is guessed into another tenant."""


class TransportOutage(BoardSyncError):
    """Network/5xx. dispatched=True means the bytes may have reached the
    server (timeout/5xx) -> row stays sent (UNKNOWN), reconcile-first."""

    def __init__(self, msg, dispatched=False):
        super().__init__(msg)
        self.dispatched = dispatched


def _now():
    return int(time.time())


def _key(kind, job_id, stage_slug, payload):
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha1(canon.encode()).hexdigest()[:12]
    return "%s:%s:%s:%s" % (kind, job_id, stage_slug or "-", digest)


def _slug(value):
    safe = "".join(c if c.isalnum() or c in "._-" else "-" for c in str(value)).strip("-")
    safe = safe or "x"
    return safe if safe == str(value) else "%s-%s" % (
        safe, hashlib.sha1(str(value).encode()).hexdigest()[:8])


def _bounded(value, low, high, what):
    if not isinstance(value, str) or not (low <= len(value) <= high):
        raise BoardSyncError("%s must be a string of %d-%d characters" % (what, low, high))
    return value


def _positive_int(value, what):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise BoardSyncError("%s must be a positive integer" % what)
    return value


def _no_unknown_fields(envelope, fields, what):
    unknown = sorted(set(envelope) - set(fields))
    if unknown:
        raise BoardSyncError("%s carries unknown field(s) %s"
                             % (what, ", ".join(unknown)))
    return envelope


def check_approval(approval):
    """Refuse an approval envelope the board schema would reject (validation.ts
    lines 519-533) while it is still local. Returns it unchanged."""
    if not isinstance(approval, dict):
        raise BoardSyncError("approval must be an object")
    _no_unknown_fields(approval, APPROVAL_FIELDS, "approval")
    if approval.get("contract") != CONTRACT_SKILL75["kind"] or approval.get("version") != 1:
        raise BoardSyncError("approval contract must be skill75 version 1")
    if approval.get("kind") != "approval":
        raise BoardSyncError("approval kind must be 'approval'")
    if approval.get("artifact_kind") not in APPROVAL_KINDS:
        raise BoardSyncError("unknown approval artifact_kind %r"
                             % (approval.get("artifact_kind"),))
    _positive_int(approval.get("revision"), "approval revision")
    if approval.get("sha256") is not None:
        sha = approval.get("sha256")
        if not isinstance(sha, str) or len(sha) != 64 or \
                any(c not in "0123456789abcdefABCDEF" for c in sha):
            raise BoardSyncError("approval sha256 must be 64 hex characters")
    if approval.get("decision") not in ("approved", "revised"):
        raise BoardSyncError("approval decision must be approved or revised")
    _bounded(approval.get("approver"), 1, 200, "approval approver")
    _bounded(approval.get("decided_at"), 1, 64, "approval decided_at")
    if "thread_id" in approval:
        _bounded(approval.get("thread_id"), 0, 128, "approval thread_id")
    return approval


def check_review(review):
    """Refuse a review envelope the board schema would reject (validation.ts
    lines 537-547). Returns it unchanged."""
    if not isinstance(review, dict):
        raise BoardSyncError("review must be an object")
    _no_unknown_fields(review, REVIEW_FIELDS, "review")
    if review.get("contract") != CONTRACT_SKILL75["kind"] or review.get("version") != 1:
        raise BoardSyncError("review contract must be skill75 version 1")
    if review.get("kind") != "review":
        raise BoardSyncError("review kind must be 'review'")
    _bounded(review.get("reviewer"), 1, 200, "review reviewer")
    if not isinstance(review.get("actor"), str) or len(review.get("actor")) > 200:
        raise BoardSyncError("review actor must be a string of 0-200 characters")
    if review.get("verdict") not in ("pass", "fail"):
        raise BoardSyncError("review verdict must be pass or fail")
    if "scope" in review:
        _bounded(review.get("scope"), 0, 64, "review scope")
    if "revision" in review:
        _positive_int(review.get("revision"), "review revision")
    return review


def default_outbox_path(workspace, run_id=None):
    """Durable outbox file bound to the tenant and run identity (D13: the
    default state must never be :memory:). CC_OUTBOX_DIR overrides the root.
    CC_RUN_ID supplies the run when the caller has no explicit run identity.

    Root order, first that applies:
      1. CC_OUTBOX_DIR (an explicit operator choice).
      2. The old ~/.claude/drama-song-factory/outbox file when one already
         exists for this workspace and run -- rows queued before the move are
         never orphaned.
      3. <OPENCLAW_HOME or ~/.openclaw>/drama-runs/.cc-outbox when the box has
         a drama-runs folder (the run's own tree, beside the run data).
      4. The old ~/.claude path (a box with no drama-runs tree).

    ponytail: callers that know their run (the adapter does) pass run_id=;
    studio_bridge._board_epic passes none and lands in the tenant's
    'default' run file -- add run_id there when that file is next owned.
    """
    run = run_id or os.environ.get("CC_RUN_ID") or "default"
    leaf = os.path.join(_slug(workspace), _slug(run) + ".sqlite3")
    explicit = (os.environ.get("CC_OUTBOX_DIR") or "").strip()
    if explicit:
        return os.path.join(explicit, leaf)
    home = os.path.expanduser("~")
    legacy = os.path.join(home, ".claude", "drama-song-factory", "outbox", leaf)
    if os.path.exists(legacy):
        return legacy
    openclaw_home = (os.environ.get("OPENCLAW_HOME") or "").strip() or os.path.join(
        home, ".openclaw")
    drama_runs = os.path.join(openclaw_home, "drama-runs")
    if os.path.isdir(drama_runs):
        return os.path.join(drama_runs, ".cc-outbox", leaf)
    return legacy


def host_identity(env=None):
    """Stable host id used by the binding check: CC_HOST_ID, else the short
    hostname, else 'unknown-host'. Reads no secret and never raises."""
    env = os.environ if env is None else env
    given = (env.get("CC_HOST_ID") or "").strip()
    if given:
        return _slug(given)
    try:
        name = (socket.gethostname() or "").split(".")[0].strip()
    except OSError:
        name = ""
    return _slug(name) if name else "unknown-host"


def load_workspace_binding(source):
    """Read the tenant/workspace/host binding before any projection (XR4
    step 3), so a process workspace never proves the mapping by itself.

    ``source``: mapping, or a JSON file path, or None. Accepted shape:
    ``{"workspaces": {ws: tenant|None}, "hosts": [host, ...]|None}`` or the
    single-pair form ``{"workspace": ws, "tenant": t, "host": h}``.
    Returns ``{"workspaces": {...}, "hosts": [...]|None}``; a malformed
    binding raises WorkspaceBindingError instead of defaulting open.
    """
    if source is None:
        return {"workspaces": {}, "hosts": None}
    if isinstance(source, (str, bytes, os.PathLike)):
        try:
            with open(source, "r", encoding="utf-8") as fh:
                source = json.load(fh)
        except (OSError, ValueError) as e:
            raise WorkspaceBindingError("unreadable binding %r: %s" % (source, e))
    if not isinstance(source, dict):
        raise WorkspaceBindingError("binding must be a mapping")
    workspaces = source.get("workspaces")
    if workspaces is None:
        ws = source.get("workspace")
        if not isinstance(ws, str) or not ws:
            raise WorkspaceBindingError("binding needs 'workspace' or 'workspaces'")
        workspaces = {ws: source.get("tenant")}
    if not isinstance(workspaces, dict) or not workspaces or not all(
            isinstance(k, str) and k for k in workspaces):
        raise WorkspaceBindingError("binding 'workspaces' must map non-empty names")
    hosts = source.get("hosts")
    if hosts is None:
        h = source.get("host")
        hosts = [_slug(h)] if h else None
    if hosts is not None:
        if not isinstance(hosts, list) or not hosts or not all(
                isinstance(h, str) and h for h in hosts):
            raise WorkspaceBindingError("binding 'hosts' must be a non-empty list")
        hosts = [_slug(h) for h in hosts]
    return {"workspaces": workspaces, "hosts": hosts}


class Outbox:
    """Durable board outbox bound to ONE workspace (tenant isolation).

    db_path=None resolves default_outbox_path(workspace, run_id): a durable
    file that survives process restart. db_path=":memory:" is an explicit
    test seam only -- production callers must get the durable default or pass
    a durable path.
    """

    def __init__(self, db_path=None, base_url=None, workspace=None, sender=None,
                 run_id=None, binding=None):
        # CC_PORT is what Command Center's ecosystem.config.cjs exports; default stays 4000.
        # Env order matches every other fleet board client (mc_board.py,
        # cc_board.py): CC_BASE_URL, then COMMAND_CENTER_URL, then MISSION_CONTROL_URL.
        default_url = "http://127.0.0.1:%s" % (os.environ.get("CC_PORT") or "4000")
        self.base_url = (base_url
                         or os.environ.get("CC_BASE_URL")
                         or os.environ.get("COMMAND_CENTER_URL")
                         or os.environ.get("MISSION_CONTROL_URL")
                         or default_url).rstrip("/")
        self.workspace = workspace or os.environ.get("CC_WORKSPACE", "")
        if not self.workspace:
            raise BoardSyncError("workspace binding required (pass workspace= or set CC_WORKSPACE)")
        # XR4 step 3: an explicit tenant/workspace/host binding is validated
        # rather than assumed from the process workspace. No binding configured
        # keeps the prior local-only-tolerant behavior.
        self.run_id = run_id or os.environ.get("CC_RUN_ID") or "default"
        source = binding if binding is not None else os.environ.get("CC_WORKSPACE_BINDING")
        self.binding = load_workspace_binding(source) if source else None
        if db_path is None:
            db_path = default_outbox_path(self.workspace, self.run_id)
        if db_path != ":memory:":
            parent = os.path.dirname(os.path.abspath(db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        self.db_path = db_path
        self.db = sqlite3.connect(db_path)
        self.db.executescript(_SCHEMA)
        self.sender = sender or self._http_sender

    # -- enqueue ---------------------------------------------------------
    def _bind(self, workspace):
        if workspace != self.workspace:
            raise WrongCompanyError("event workspace %r != bound %r: rejected, nothing stored" % (workspace, self.workspace))

    def binding_refusal(self, workspace=None):
        """None when the remote projection of ``workspace`` may be attempted,
        else the named refusal code (XR4 step 3). The local enqueue path never
        consults this: local creation and pending intent continue during an
        absent board or an unknown mapping."""
        ws = self.workspace if workspace is None else workspace
        if ws != self.workspace:
            return "WRONG_COMPANY"
        if self.binding is None:
            return None  # no binding configured: prior behavior, local + remote
        if ws not in self.binding["workspaces"]:
            return "WORKSPACE_UNBOUND"
        hosts = self.binding["hosts"]
        if hosts is not None and host_identity() not in hosts:
            return "HOST_UNBOUND"
        return None

    def binding_state(self):
        """Visible binding state: {configured, workspace, tenant, host, bound,
        code}. Never contacts the board."""
        code = self.binding_refusal()
        return {"configured": self.binding is not None,
                "workspace": self.workspace, "run_id": self.run_id,
                "tenant": (self.binding or {}).get("workspaces", {}).get(self.workspace),
                "host": host_identity(), "bound": code is None, "code": code}

    def _insert(self, kind, job_id, stage_slug, workspace, payload):
        key = _key(kind, job_id, stage_slug, payload)
        ts = _now()
        try:
            cur = self.db.execute(
                "INSERT INTO outbox(key,kind,job_id,stage_slug,workspace,payload,state,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (key, kind, job_id, stage_slug, workspace, json.dumps(payload), PENDING, ts, ts),
            )
            self.db.commit()
            return cur.lastrowid
        except sqlite3.IntegrityError:  # identical intent already queued/resolved: no duplicate
            row = self.db.execute("SELECT id FROM outbox WHERE key=?", (key,)).fetchone()
            return row[0]

    def enqueue_create(self, job_id, show_name, stages, workspace, owner=None,
                       department=None, agent_id=None, money_ceiling_usd=None,
                       estimated_cost_usd=None, show_date=None,
                       title_prefix=None, contract=None,
                       requester_channel=None, requester_chat_id=None,
                       requester_session_key=None):
        """Campaign create intent. Carries the typed contract marker
        (CreateAdCampaignSchema.contract, validation.ts lines 410-413/641) and
        the run's requester record (lines 648-650), so the board holds the
        campaign to the completion contract and report-back returns to the
        conversation that asked for the work. `contract` defaults to the Skill
        75 marker: this module IS the Skill 75 producer."""
        self._bind(workspace)
        if not (1 <= len(job_id) <= 128):
            raise BoardSyncError("job_id length out of range")
        if not (1 <= len(show_name) <= 500):
            raise BoardSyncError("show_name length out of range")
        contract = CONTRACT_SKILL75 if contract is None else contract
        if contract not in (CONTRACT_SKILL75, CONTRACT_LEGACY):
            raise BoardSyncError("unknown contract marker %r (expected %r or %r)"
                                 % (contract, CONTRACT_SKILL75, CONTRACT_LEGACY))
        stages = list(stages or [])
        if len(stages) > 50:
            raise BoardSyncError("too many stages (server max 50)")
        for s in stages:
            if not (1 <= len(s.get("slug", "")) <= 64):
                raise BoardSyncError("stage slug length out of range")
        payload = {"job_id": job_id, "show_name": show_name,
                   "contract": dict(contract)}
        if requester_channel is not None:
            payload["requester_channel"] = _bounded(
                requester_channel, 1, 64, "requester_channel")
        if requester_chat_id is not None:
            payload["requester_chat_id"] = _bounded(
                requester_chat_id, 1, 128, "requester_chat_id")
        if requester_session_key is not None:
            payload["requester_session_key"] = _bounded(
                requester_session_key, 1, 256, "requester_session_key")
        if owner is not None:
            payload["owner"] = owner
        if department is not None:
            payload["department"] = department
        if title_prefix is not None:
            # H3 step 1: CC renders "<title_prefix> — <show_name>" on the epic
            # title (CreateAdCampaignSchema.title_prefix, max 60 chars).
            if not (1 <= len(title_prefix) <= 60):
                raise BoardSyncError("title_prefix length out of range (max 60)")
            payload["title_prefix"] = title_prefix
        if workspace is not None:
            payload["workspace"] = workspace
        if agent_id is not None:
            payload["agent_id"] = agent_id  # provenance ONLY; never assigned_agent_id
        if money_ceiling_usd is not None:
            payload["money_ceiling_usd"] = money_ceiling_usd
        if estimated_cost_usd is not None:
            payload["estimated_cost_usd"] = estimated_cost_usd
        if show_date is not None:
            payload["show_date"] = show_date
        if stages:
            payload["stages"] = [{"slug": s["slug"], **({"title": s["title"]} if s.get("title") else {})} for s in stages]
        return self._insert("create", job_id, None, workspace, payload)

    def enqueue_deliverable(self, epic_id, workspace, path, title,
                            deliverable_type="file", description=None):
        """H3 step 3: register the delivered ad file on its epic card.

        POST /api/tasks/<epic id>/deliverables with
        ``{deliverable_type, path, title}`` (CreateDeliverableSchema). The
        epic id is the create response's ``parent_id`` — the id of the card
        whose stage_slug is 'epic'. Same durable-outbox pattern: pending ->
        sent -> acked, duplicate intents collapse on the derived key.
        """
        self._bind(workspace)
        if not (1 <= len(epic_id) <= 128):
            raise BoardSyncError("epic_id length out of range")
        if deliverable_type not in DELIVERABLE_TYPES:
            raise BoardSyncError("unknown deliverable_type %r" % (deliverable_type,))
        if not (path or "").strip():
            raise BoardSyncError("deliverable path required")
        if not (1 <= len(title) <= 500):
            raise BoardSyncError("deliverable title length out of range")
        payload = {"deliverable_type": deliverable_type, "path": path, "title": title}
        if description is not None:
            payload["description"] = description
        return self._insert("deliverable", epic_id, None, workspace, payload)

    def enqueue_stage_deliverable(self, job_id, stage_slug, url, title, workspace,
                                  description=None, deliverable_type="url",
                                  task_id=None):
        """Register ONE deliverable on ONE stage card through the durable
        outbox (pending -> sent -> acked) -- the same acknowledged contract
        the stage-move guard reads (stage_deliverable_queued).

        The Command Center refuses ``review``/``done`` on a card with no
        registered deliverable (task-lifecycle.ts PRECONDITION_EVIDENCE), so a
        stage card must say where its work landed before it can move up. The
        POST address is the stage card's TASK id (``task_id=`` when the caller
        knows it, else ``card_ids`` from the create response's ``stages[].id``,
        see _seed_cards) -- resolved at send time, so this may be queued in the
        same flush as the create. ``url`` type must be http(s) (CC FIX 27
        refuses a non-http(s) url at registration; fail here instead); file /
        image / artifact types carry the registered path as given.
        """
        self._bind(workspace)
        if not (1 <= len(job_id) <= 128):
            raise BoardSyncError("job_id length out of range")
        if not (1 <= len(stage_slug) <= 64):
            raise BoardSyncError("stage slug length out of range")
        if not (1 <= len(title) <= 500):
            raise BoardSyncError("deliverable title length out of range")
        if deliverable_type not in DELIVERABLE_TYPES:
            raise BoardSyncError("unknown deliverable_type %r" % (deliverable_type,))
        path = (url or "").strip()
        if deliverable_type == "url":
            if not (path.startswith("http://") or path.startswith("https://")):
                raise BoardSyncError("stage deliverable url must be http(s): %r" % (url,))
        elif not path:
            raise BoardSyncError("stage deliverable path required")
        if task_id:
            if not (1 <= len(task_id) <= 128):
                raise BoardSyncError("task_id length out of range")
            self.db.execute(
                "INSERT OR REPLACE INTO card_ids(job_id,stage_slug,task_id) VALUES(?,?,?)",
                (job_id, stage_slug, task_id))
            self.db.commit()
        payload = {"deliverable_type": deliverable_type, "path": path, "title": title}
        if description is not None:
            payload["description"] = description
        return self._insert("deliverable", job_id, stage_slug, workspace, payload)

    def stage_deliverable_queued(self, job_id, stage_slug):
        """True when a stage card already carries a deliverable that is not
        terminal-rejected (pending/sent/acked)."""
        row = self.db.execute(
            "SELECT 1 FROM outbox WHERE kind='deliverable' AND job_id=? AND stage_slug=?"
            " AND state IN (?,?,?) LIMIT 1",
            (job_id, stage_slug, PENDING, SENT, ACKED)).fetchone()
        return row is not None

    def acknowledged_status(self, job_id, stage_slug):
        """The card's current ACKNOWLEDGED status (card_state only ever holds
        create-ack seeds and acked moves), or None when nothing ever acked."""
        row = self.db.execute(
            "SELECT status FROM card_state WHERE job_id=? AND stage_slug=?",
            (job_id, stage_slug)).fetchone()
        return row[0] if row else None

    def reopen_count(self, job_id, stage_slug):
        """How many times this card was legally re-opened (non-rejected moves
        whose reason starts 'reopen:'). Durable and monotonic: replayed flows
        after a re-open carry it in their reason so they queue as NEW intents
        instead of deduping onto the rows of the cycle that was invalidated."""
        row = self.db.execute(
            "SELECT COUNT(*) FROM outbox WHERE kind='move' AND job_id=? AND stage_slug=?"
            " AND state!=? AND payload LIKE ?",
            (job_id, stage_slug, REJECTED, '%"reason":"reopen:%')).fetchone()
        return row[0]

    def record_stage_receipt(self, job_id, stage_slug, phase, evidence,
                             reviewer, actor, receipt):
        """Durable receipt for one stage phase ('review' or 'done'): the
        evidence identity a replay compares against, and the receipt replay
        returns unchanged."""
        if phase not in RECEIPT_PHASES:
            raise BoardSyncError("unknown receipt phase %r" % (phase,))
        ts = _now()
        self.db.execute(
            "INSERT OR REPLACE INTO stage_receipts"
            "(job_id,stage_slug,phase,evidence,reviewer,actor,receipt,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (job_id, stage_slug, phase, evidence, reviewer, actor,
             json.dumps(receipt, sort_keys=True), ts, ts))
        self.db.commit()

    def stage_receipt(self, job_id, stage_slug, phase):
        row = self.db.execute(
            "SELECT evidence,reviewer,actor,receipt,updated_at FROM stage_receipts"
            " WHERE job_id=? AND stage_slug=? AND phase=?",
            (job_id, stage_slug, phase)).fetchone()
        if not row:
            return None
        return {"evidence": row[0], "reviewer": row[1], "actor": row[2],
                "receipt": json.loads(row[3]), "updated_at": row[4]}

    def pending_sync(self, job_id=None):
        """Visible pending-synchronization state: every row not yet
        acknowledged (queued or dispatched-but-unknown), oldest first."""
        sql = ("SELECT id,kind,job_id,stage_slug,state,attempts,updated_at"
               " FROM outbox WHERE state IN (?,?)")
        args = [PENDING, SENT]
        if job_id is not None:
            sql += " AND job_id=?"
            args.append(job_id)
        sql += " ORDER BY id"
        return [{"id": r[0], "kind": r[1], "job_id": r[2], "stage_slug": r[3],
                 "state": r[4], "attempts": r[5], "updated_at": r[6]}
                for r in self.db.execute(sql, args)]

    def events(self, job_id=None):
        """Ordered run events projected from the durable outbox rows
        themselves (spec 13 taxonomy: state, approval_request,
        approval_decision, failure, recovery, deliverable). A rejected row is
        a failure event; a row that acked only after a retry/reconcile is a
        recovery event; blocked-with-ask is the approval request and the
        first acked move off blocked is its decision."""
        rows = self.db.execute(
            "SELECT id,kind,job_id,stage_slug,payload,state,attempts,result"
            " FROM outbox ORDER BY id").fetchall()
        out, last_status = [], {}
        for rid, kind, job, stage, payload, state, attempts, result in rows:
            if job_id is not None and job != job_id:
                continue
            body = json.loads(payload)
            base = {"id": rid, "kind": kind, "job_id": job, "stage_slug": stage,
                    "state": state, "attempts": attempts}
            if state == REJECTED:
                out.append({**base, "type": "failure",
                            "detail": json.loads(result or "{}")})
                continue
            key = (job, stage)
            if kind == "create":
                etype = "state"
            elif kind == "deliverable":
                etype = "deliverable"
            elif body.get("status") == "blocked":
                etype = "approval_request"
            elif last_status.get(key) == "blocked":
                etype = "approval_decision"
            else:
                etype = "state"
            out.append({**base, "type": etype, "detail": body})
            if kind == "move":
                if state == ACKED:
                    last_status[key] = body.get("status")
            if state == ACKED and attempts > 1:
                out.append({**base, "type": "recovery",
                            "detail": json.loads(result or "{}")})
        return out

    def epic_id(self, job_id):
        """The epic card id recorded for this campaign's create, or None."""
        row = self.db.execute("SELECT epic_id FROM epic_ids WHERE job_id=?",
                              (job_id,)).fetchone()
        return row[0] if row else None

    def enqueue_move(self, job_id, stage_slug, status, actor, workspace, reason=None,
                     evidence=None, reviewer=None, blocked_reason=None,
                     blocked_on_human=None, ask=None, approval=None, review=None):
        """A stage move. `approval` and `review` are the board's typed evidence
        envelopes (validation.ts lines 689-691): a revision-bound approval
        decision and an independent review record, persisted as durable rows the
        Skill 75 completion guard reads. Both are validated here against the
        schema's field list, so a malformed envelope never becomes a row."""
        self._bind(workspace)
        if status not in AD_STATUSES:
            raise BoardSyncError("unknown status %r" % (status,))
        if not (1 <= len(stage_slug) <= 64):
            raise BoardSyncError("stage slug length out of range")
        if approval is not None:
            check_approval(approval)
        if review is not None:
            check_review(review)
        if status == "blocked":  # server mirror: ad-campaigns.ts L284-302
            if blocked_reason not in BLOCKED_REASONS:
                raise BlockedGateError("blocked requires blocked_reason")
            if not (ask or "").strip() or "(no ask specified)" in ask:
                raise BlockedGateError("blocked requires a non-empty ask")
            if len(ask) > 500:
                # Server limit (validation.ts ask field, 500). Refuse here: the
                # outbox would otherwise queue a write the board rejects forever.
                raise BlockedGateError(
                    "ask is %d characters; the board accepts 500 at most" % len(ask))
        if status in ("review", "done") and not (evidence or "").strip():
            raise EvidenceError("%s requires completion evidence" % status)
        if status in ("review", "done") and not self.stage_deliverable_queued(job_id, stage_slug):
            # CC answers a review/done move with 422 PRECONDITION_EVIDENCE when
            # the card has no deliverable, and the outbox would mark it rejected.
            # Refuse here instead: the remedy is one enqueue_stage_deliverable call.
            raise EvidenceError(
                "card %r has no registered deliverable: call "
                "enqueue_stage_deliverable(%r, %r, url, title, workspace) before %s"
                % (stage_slug, job_id, stage_slug, status))
        if status == "done":  # independent completion authority: no self-approval
            if not reviewer:
                raise SelfApprovalError("done requires an independent reviewer")
            if reviewer == actor:
                raise SelfApprovalError("actor may not approve own done (self-approval rejected)")
        known = self.db.execute(
            "SELECT status FROM card_state WHERE job_id=? AND stage_slug=?", (job_id, stage_slug)).fetchone()
        if known and known[0] == status:  # same-state: idempotent no-op, no new row
            row = self.db.execute(
                "SELECT id FROM outbox WHERE kind='move' AND job_id=? AND stage_slug=? AND state=? "
                "ORDER BY id DESC LIMIT 1", (job_id, stage_slug, ACKED)).fetchone()
            if row:
                return row[0]
        payload = {"stage_slug": stage_slug, "status": status}
        if reason is not None:
            payload["reason"] = reason
        if actor is not None:
            payload["actor"] = actor
        if evidence is not None:
            # Part of the intent identity (the idempotency key): a changed
            # artifact is a NEW transition intent and must never dedupe onto
            # the earlier row. The server's UpdateAdCampaignStageSchema strips
            # unknown keys today and binds revision evidence when it accepts it.
            payload["evidence"] = evidence
        if reviewer is not None:
            payload["reviewer"] = reviewer
        if approval is not None:
            payload["approval"] = approval
        if review is not None:
            payload["review"] = review
        if blocked_reason is not None:
            payload["blocked_reason"] = blocked_reason
        if blocked_on_human is not None:
            payload["blocked_on_human"] = blocked_on_human
        if ask is not None:
            payload["ask"] = ask
        return self._insert("move", job_id, stage_slug, workspace, payload)

    # -- flush -----------------------------------------------------------
    def counts(self):
        return dict(self.db.execute("SELECT state, COUNT(*) FROM outbox GROUP BY state").fetchall())

    def flush(self):
        """Send pending/sent rows in id order. Order preserved: transport outage
        stops the flush; terminal rejections do not block later rows."""
        report = {"acked": [], "pending": [], "rejected": [], "degraded": False,
                  "auth_error": False, "refused": [], "refused_codes": []}
        rows = self.db.execute(
            "SELECT id,key,kind,job_id,stage_slug,workspace,payload,state,attempts FROM outbox"
            " WHERE state IN (?,?) ORDER BY id", (PENDING, SENT)).fetchall()
        for rid, key, kind, job_id, stage, ws, payload, state, attempts in rows:
            if ws != self.workspace:  # defense in depth: binding re-checked at send time
                self._resolve(rid, REJECTED, {"code": "WRONG_COMPANY"})
                report["rejected"].append(rid)
                continue
            refusal = self.binding_refusal(ws)
            if refusal:
                # Unknown/cross-workspace remote write refused: the row keeps
                # its intent (stays pending, never sent) until a correct
                # binding exists; local operation is unaffected.
                self.db.execute("UPDATE outbox SET result=?,updated_at=? WHERE id=?",
                                (json.dumps({"code": refusal}), _now(), rid))
                self.db.commit()
                report["refused"].append(rid)
                if refusal not in report["refused_codes"]:
                    report["refused_codes"].append(refusal)
                report["degraded"] = True
                continue
            body = json.loads(payload)
            try:
                if state == SENT:
                    self._reconcile(rid, kind, job_id, stage, body, report)
                elif kind == "create":
                    self._send_create(rid, job_id, body, report)
                elif kind == "deliverable":
                    self._send_deliverable(rid, job_id, stage, body, report)
                else:
                    self._send_move(rid, job_id, stage, body, report)
            except AuthError:
                report["auth_error"] = True
                report["degraded"] = True
                break
            except TransportOutage as e:
                self.db.execute("UPDATE outbox SET state=?,updated_at=? WHERE id=?",
                                (SENT if e.dispatched else PENDING, _now(), rid))
                self.db.commit()
                report["degraded"] = True
                report["pending"].append(rid)
                break  # preserve order: nothing behind an outage goes out
        if report["refused"]:
            _loud("warn", "COMMAND_CENTER_BINDING_REFUSED",
                  "%d row(s) refused remote projection (%s); local work continues"
                  % (len(report["refused"]), ", ".join(report["refused_codes"])))
        if report["degraded"] or report["auth_error"]:
            # Documented fail-soft (board unreachable): never silent.
            _loud("warn", "COMMAND_CENTER_UNREACHABLE" if not report["auth_error"]
                  else "COMMAND_CENTER_AUTH_ERROR",
                  "board sync degraded; %d row(s) stay queued, work continues"
                  % len(report["pending"]))
        for (sid, sstate) in self.db.execute("SELECT id,state FROM outbox WHERE state IN (?,?)", (PENDING, SENT)):
            if sid not in report["acked"] and sid not in report["rejected"] and sid not in report["pending"] and sid not in report["refused"]:
                report["pending"].append(sid)
        return report

    # -- internals -------------------------------------------------------
    def _resolve(self, rid, state, summary):
        self.db.execute("UPDATE outbox SET state=?,attempts=attempts+1,result=?,updated_at=? WHERE id=?",
                        (state, json.dumps(summary), _now(), rid))
        self.db.commit()

    def _mark_sent(self, rid):
        self.db.execute("UPDATE outbox SET state=?,attempts=attempts+1,updated_at=? WHERE id=?", (SENT, _now(), rid))
        self.db.commit()

    def _seed_cards(self, job_id, stages):
        for s in stages or []:
            if isinstance(s, dict) and s.get("slug"):
                self.db.execute("INSERT OR IGNORE INTO card_state(job_id,stage_slug,status) VALUES(?,?,?)",
                                (job_id, s["slug"], s.get("status", "backlog")))
                # stages[].id is the card's task id (ad-campaigns.ts StageRef):
                # the deliverable POST is addressed to it, never to the campaign.
                if s.get("id"):
                    self.db.execute(
                        "INSERT OR REPLACE INTO card_ids(job_id,stage_slug,task_id) VALUES(?,?,?)",
                        (job_id, s["slug"], s["id"]))
        self.db.commit()

    def _stage_task_id(self, job_id, stage_slug):
        """Task id of a stage card, or None when the create never landed.
        An epic deliverable row already carries its card id in job_id."""
        if not stage_slug:
            return job_id
        row = self.db.execute(
            "SELECT task_id FROM card_ids WHERE job_id=? AND stage_slug=?",
            (job_id, stage_slug)).fetchone()
        return row[0] if row else None

    def _send_create(self, rid, job_id, body, report):
        self._mark_sent(rid)
        status, resp = self.sender("POST", "/api/ad-campaigns", body)
        if status in (200, 201):
            self._seed_cards(job_id, (resp or {}).get("stages", []))
            # created:false on 200 = server replay proof: already exists, zero writes, no duplicate.
            # parent_id is the epic card's task id (stage_slug 'epic') — H3 step 3
            # needs it to POST the deliverable; record both directions.
            epic = (resp or {}).get("parent_id")
            if epic:
                self.db.execute(
                    "INSERT OR REPLACE INTO epic_ids(job_id,epic_id,updated_at) VALUES(?,?,?)",
                    (job_id, epic, _now()))
                self.db.commit()
            self._resolve(rid, ACKED, {"http": status, "created": bool((resp or {}).get("created"))})
            report["acked"].append(rid)
        else:
            self._resolve(rid, REJECTED, {"http": status, "code": (resp or {}).get("code", "BAD_REQUEST")})
            report["rejected"].append(rid)

    def _send_deliverable(self, rid, job_id, stage, body, report):
        # job_id is the campaign for a stage deliverable (stage slug set) and
        # the epic card for an epic deliverable (stage slug None).
        task_id = self._stage_task_id(job_id, stage)
        if task_id is None:
            # The stage card id never arrived (create rejected or never enqueued):
            # the POST cannot be addressed. Terminal and named, never a blind retry.
            self._resolve(rid, REJECTED, {"http": 0, "code": "CARD_ID_UNKNOWN",
                                          "stage": stage})
            report["rejected"].append(rid)
            return
        self._mark_sent(rid)
        status, resp = self.sender("POST", "/api/tasks/%s/deliverables" % task_id, body)
        if status in (200, 201):
            self._resolve(rid, ACKED, {"http": status, "deliverable": task_id,
                                       "id": (resp or {}).get("id")})
            report["acked"].append(rid)
        elif status == 404:
            # Unknown card: reconciled against the board before any retry —
            # update-existing-only, never auto-created here.
            self._reconcile_deliverable(rid, task_id, body, report)
        else:
            self._resolve(rid, REJECTED, {"http": status, "code": (resp or {}).get("code", "DELIVERABLE_FAILED")})
            report["rejected"].append(rid)

    def _reconcile_deliverable(self, rid, task_id, body, report):
        """Deliverable row left sent (timeout/5xx, maybe dispatched): GET the
        card's deliverable list; ack when the registration already landed
        (server replay), otherwise it never did — terminal, operator reconciles."""
        if task_id is None:
            self._resolve(rid, REJECTED, {"http": 0, "code": "CARD_ID_UNKNOWN"})
            report["rejected"].append(rid)
            return
        try:
            status, resp = self.sender("GET", "/api/tasks/%s/deliverables" % task_id, None)
        except TransportOutage as e:
            raise e
        known = [d for d in (resp or []) if isinstance(d, dict)]
        if status == 200 and any(
                d.get("deliverable_type") == body.get("deliverable_type")
                and d.get("path") == body.get("path")
                for d in known):
            self._resolve(rid, ACKED, {"http": 200, "reconciled": True,
                                       "deliverable": task_id})
            report["acked"].append(rid)
        else:
            self._resolve(rid, REJECTED, {"http": status, "code": (resp or {}).get("code", "EPIC_NOT_FOUND") if status != 200 else "EPIC_NOT_FOUND"})
            report["rejected"].append(rid)

    def _send_move(self, rid, job_id, stage, body, report):
        self._mark_sent(rid)
        status, resp = self.sender("PATCH", "/api/ad-campaigns/" + job_id, body)
        if status == 200:
            self.db.execute("INSERT OR REPLACE INTO card_state(job_id,stage_slug,status) VALUES(?,?,?)",
                            (job_id, stage, body["status"]))
            self.db.commit()
            self._resolve(rid, ACKED, {"http": status, "stage": stage, "status": body["status"]})
            report["acked"].append(rid)
        else:
            # 404 CARD_NOT_FOUND: never auto-create here (update-existing-only);
            # 409 ILLEGAL_TRANSITION: stale write rejected, never duplicated.
            self._resolve(rid, REJECTED, {"http": status, "code": (resp or {}).get("code", "MOVE_FAILED")})
            report["rejected"].append(rid)

    def _reconcile(self, rid, kind, job_id, stage, body, report):
        """Row left sent (UNKNOWN after timeout/5xx): GET first, resend only
        what the server proves missing. Paid intents are never blindly re-sent."""
        # A deliverable row's job_id is a TASK id (stage card id for a stage
        # deliverable), never a campaign id: asking the campaign route about it
        # 404s and would mark work that DID land as rejected.
        if kind == "deliverable":
            return self._reconcile_deliverable(rid, self._stage_task_id(job_id, stage),
                                               body, report)
        try:
            status, resp = self.sender("GET", "/api/ad-campaigns/" + job_id, None)
        except TransportOutage as e:
            raise e
        if status == 404 and kind == "create":
            self._send_create(rid, job_id, body, report)  # proven missing: safe, idempotent key
            return
        if status != 200:
            self._resolve(rid, REJECTED, {"http": status, "code": (resp or {}).get("code", "RECONCILE_FAILED")})
            report["rejected"].append(rid)
            return
        cards = [{"slug": c.get("stage_slug"), "status": c.get("status"), "id": c.get("id")}
                 for c in (resp or {}).get("cards", []) if isinstance(c, dict) and c.get("stage_slug")]
        statuses = {c["slug"]: c["status"] for c in cards}
        if kind == "create":
            self._seed_cards(job_id, cards)
            self._resolve(rid, ACKED, {"http": 200, "created": False, "reconciled": True})
            report["acked"].append(rid)
        elif statuses.get(stage) == body["status"]:
            self.db.execute("INSERT OR REPLACE INTO card_state(job_id,stage_slug,status) VALUES(?,?,?)",
                            (job_id, stage, body["status"]))
            self.db.commit()
            self._resolve(rid, ACKED, {"http": 200, "reconciled": True,
                                       "stage": stage, "status": body["status"]})
            report["acked"].append(rid)
        else:
            self._send_move(rid, job_id, stage, body, report)

    # -- default stdlib transport ----------------------------------------
    def _http_sender(self, method, path, payload):
        raw = "" if payload is None else json.dumps(payload)
        req = urllib.request.Request(self.base_url + path,
                                     data=None if method == "GET" else raw.encode(),
                                     method=method)
        token = os.environ.get("MC_API_TOKEN", "")
        secret = os.environ.get("WEBHOOK_SECRET", "")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        if payload is not None and secret:  # HMAC mirrors route.ts verifyWebhookSignature
            req.add_header("x-webhook-signature",
                           hmac.new(secret.encode(), raw.encode(), hashlib.sha256).hexdigest())
        req.add_header("Content-Type", "application/json")
        for name, value in _cc_host_header(self.base_url).items():
            req.add_header(name, value)
        try:
            with urllib.request.build_opener(_NoRedirect).open(req, timeout=15) as r:
                text = r.read().decode() or "{}"
                return r.status, json.loads(text)
        except urllib.error.HTTPError as e:
            if 300 <= e.code < 400:
                e.close()
                _loud("warn", "COMMAND_CENTER_REDIRECT_REFUSED", REDIRECT_SENTENCE)
                # The first address may have acted before it answered: reconcile first.
                raise TransportOutage(REDIRECT_SENTENCE, dispatched=True)
            try:
                err_body = json.loads(e.read().decode() or "{}")
            except ValueError:
                err_body = {}
            if e.code in (401, 403):
                raise AuthError("board auth refused (%s): fix creds, nothing retried" % e.code)
            if e.code in (408, 425, 429):
                # Transient by contract (timeout / too early / rate limited):
                # the server kept nothing, so retry later as a pending row
                # instead of a terminal rejection the queue would never retry.
                raise TransportOutage("board %s (retry later)" % e.code,
                                      dispatched=False)
            if e.code >= 500:
                raise TransportOutage("board 5xx (maybe dispatched)", dispatched=True)
            return e.code, err_body  # 4xx: caller marks rejected, never retried
        except Exception as e:  # URLError / timeout / refused: never leak details with secrets
            reason = getattr(e, "reason", e)
            refused = isinstance(reason, ConnectionRefusedError) or isinstance(e, ConnectionRefusedError)
            raise TransportOutage("board unreachable (dispatched=%s)" % (not refused,),
                                  dispatched=not refused)

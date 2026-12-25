#!/usr/bin/env python3
"""Zero Human Company update welcome: one message, then a naming chat.

Fires ONCE per box, only after the consolidation convert finished (state
``rosterModel: core-v1`` + ``coreCompanyPhase: retired`` + receipt
``completed: true``), or, for a new client, once the AI workforce interview is complete and the
build is verified with closeout done (``gate_built``; the first sentence differs, nothing else).
Both paths share the one marker file, so a box never gets it twice. The box's own CEO agent delivers it in the owner's
normal channel: Telegram when the box has an owner chat on it (the agent turn is
sent with an explicit reply channel and chat). The app chat is never a delivery
target: an unresolved owner chat refuses the gate and the send. Then one
question at a time: the CEO first, then each of the 11 department heads.
Skipping keeps the standard name. Each answer is written to IDENTITY.md line 1,
the agent's name in the gateway (``openclaw agents set-identity`` plus the
roster ``name``), and the Command Center agent card (PATCH with the box's
registered Host, see cc_loopback_host.py).

  zhc_welcome.py gate                 eligible? (exit 0 yes, 3 no; says why)
  zhc_welcome.py start [--dry-run]    send welcome + first question, once; also retries a
                                      first question that failed to send and any name write
                                      that failed (safe to run on every update)
  zhc_welcome.py answer --text "..."  apply one reply, print what to say next
  zhc_welcome.py next                 print the question now waiting

--dry-run prints every message and sends/writes nothing. --root sets the
OpenClaw root (default /data/.openclaw, else ~/.openclaw). --chat <id> on gate
or start (or env OPENCLAW_OWNER_CHAT_ID) pins the Telegram owner chat explicitly;
the app chat is never a delivery target.
"""
import argparse
import importlib.util
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
try:
    from cc_loopback_host import host_header_for, _read as _read_env, DEFAULT_ENV_PATHS
except Exception:  # noqa: BLE001 - no helper: no Host header (old behaviour)
    host_header_for = lambda *_a: {}  # noqa: E731
    _read_env = lambda _p: {}  # noqa: E731
    DEFAULT_ENV_PATHS = ()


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


ASSETS = json.loads((HERE / "assets.json").read_text(encoding="utf-8"))
MARKER_KEY, MARKER, PHASE_KEY = "rosterModel", "core-v1", "coreCompanyPhase"
STATE_NAME = ".zhc-welcome.json"
CEO_TITLE = "CEO / Master Orchestrator"
SKIP_WORDS = {"", "skip", "no", "none", "keep", "standard", "pass", "n/a", "."}
# "skip it", "no thanks", "keep it", "leave it": a first word that means skip, never a name.
SKIP_FIRST = re.compile(r"^(skip|no|nope|nah|none|keep|pass|standard|default|leave|n/?a)\b", re.I)


# A reply that names a name ("No, call her Ava") is never a skip, even when it starts with "no".
NAME_INTENT = re.compile(r"\b(call|name|go with|use|make it|how about|let'?s|should be|i (want|like|prefer|pick|choose))\b", re.I)
# Chatty lead-ins and tails around a name: "Call him Mark", "I like Queenie", "Mark please".
LEAD_IN = re.compile(r"^(?:(?:no|nope|nah|yes|yeah|ok|okay|well|hmm|um)\b[,.!]*\s*)?(?:please\s+)?"
                     r"(?:(?:call|name)\s+(?:him|her|it|them|me)\b|make\s+it|go\s+with|let'?s\s+(?:go\s+with|call\s+it|use)|"
                     r"use|how\s+about|i(?:'d|\s+would)?\s+(?:like|want|prefer|pick|choose|love|go\s+with)|"
                     r"it\s+should\s+be|(?:the|its|his|her)\s+name\s+is|name\s+is|its)\b[:,]?\s*", re.I)
TAIL = re.compile(r"[\s,.!]*\b(?:please|pls|thanks|thank\s+you|thx|ok|okay)\b[\s.!]*$", re.I)
MAX_NAME_WORDS = 3


def is_skip(raw):
    r = str(raw or "").strip()
    r = r.rstrip(".!").strip() or r
    if r.lower() in SKIP_WORDS:
        return True
    return bool(SKIP_FIRST.match(r)) and not NAME_INTENT.search(r)
LOCK_STALE_SECONDS = 900  # above first send + question (2 x SEND_TIMEOUT)
SEND_TIMEOUT = 300
MAX_WRITE_TRIES = 5
REASK_SECONDS = 24 * 3600  # an unanswered question is sent again (with the instructions) after a day
MAX_REASKS = 3
PTR_RE = re.compile(r"<!-- zhc-welcome:begin -->.*?<!-- zhc-welcome:end -->\n?", re.S)


def _operator_chat_ids():
    """The operator chats listed in shared-utils/resolve-owner-chat.sh (never an owner target)."""
    try:
        txt = (HERE.parent / "resolve-owner-chat.sh").read_text(encoding="utf-8")
        return set(re.search(r'OPERATOR_CHAT_IDS_SH="([^"]*)"', txt).group(1).split())
    except (OSError, AttributeError):
        return set()


OPERATOR_CHAT_IDS = _operator_chat_ids()
# Where the shipped planner lives (core_roster.resolve_ceo_id exists once the consolidation fix is in).
ROSTER_DIRS = (HERE.parent.parent / "23-ai-workforce-blueprint" / "scripts",)
DELIVERY_FAILED = re.compile(r"requires target|delivery target missing|delivery failed|failed to deliver", re.I)
OWNER_CHAT_UNRESOLVED = "owner chat unresolved (no Telegram owner chat)"
DIRECT_TG_RE = re.compile(r"^agent:([^:]+):telegram:(?:([^:]+):)?direct:(-?\d+)$", re.I)
NON_OWNER_TG_ACCOUNTS = ("operator",)

# slug -> (head label, one plain sentence). Order is the order they are asked.
HEADS = [
    ("leadership-planning", "Leadership & Planning", "Leadership and Planning sets your company priorities, does research, and makes project plans."),
    ("marketing-growth", "Marketing & Growth", "Marketing and Growth runs your campaigns, social media, and ads to grow your audience."),
    ("sales-partnerships", "Sales & Partnerships", "Sales and Partnerships finds good leads, closes sales, and works with partners."),
    ("customer-success", "Customer Success", "Customer Success helps your customers, answers questions, and keeps people happy."),
    ("creative-media", "Creative & Media", "Creative and Media makes your graphics, slides, videos, audio, and podcasts."),
    ("operations-delivery", "Operations & Delivery", "Operations and Delivery keeps the days running: scheduling, delivering the work, and people tasks."),
    ("finance-legal", "Finance & Legal", "Finance and Legal handles billing, bookkeeping, and contracts, and keeps you following the rules."),
    ("technology-automation", "Technology & Automation", "Technology and Automation builds your websites, funnels, apps, and automations."),
    ("quality-reliability", "Quality & Reliability", "Quality and Reliability keeps everything healthy and safe, and checks the work."),
    ("personal-assistance", "Personal Assistance", "Personal Assistance helps you directly with your inbox, calendar, errands, and travel."),
    ("general", "General", "General takes anything that does not fit in another department, so nothing gets left behind."),
]
HEAD_AGENT = {s: ("dept-general-task" if s == "general" else "dept-" + s) for s, _l, _t in HEADS}


# ─── messages (fifth-grade, short) ──────────────────────────────────────────
def welcome_text(built=False):
    # built: a brand-new team after the interview (not an update). Only the first sentence differs.
    first = ("Your AI team is ready. You have a CEO on top and 11 department leaders." if built else
             "Good news! You have been updated to the newest version of the Zero Human Company. "
             "Your AI team now has a CEO on top and 11 department leaders.")
    return (first + "\n\n"
            "Watch the short video: %s\n"
            "Or read the 1-page guide: %s\n\n"
            "Next I will ask you a few quick questions so each leader gets a name. "
            "You can skip any one and keep the standard name." % (ASSETS["video_url"], ASSETS["doc_url"]))


def question_text(item):
    if item["kind"] == "ceo":
        return ("First, what name do you want for me, your CEO? "
                "Send a name like Queenie, or say skip to keep the standard name.")
    return ("Next: the head of %s. %s What name do you want for this leader? "
            "Send a name like Mark, or say skip to keep the standard name."
            % (item["label"], item["blurb"]))


def final_text(done):
    return "%s All done! Your team is ready. Just say hello to any of them." % done


def display_title(item, given):
    return ("%s, %s" % (given, CEO_TITLE)) if item["kind"] == "ceo" else (
        "%s, Head of %s" % (given, item["label"]))


# ─── box access ─────────────────────────────────────────────────────────────
def find_root(explicit=None):
    for cand in ([explicit] if explicit else ["/data/.openclaw", "~/.openclaw"]):
        p = Path(str(cand)).expanduser()
        if (p / "openclaw.json").is_file():
            return p
    return Path(str(explicit or "~/.openclaw")).expanduser()


def _json(path):
    try:
        v = json.loads(Path(path).read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def agent_entries(cfg):
    """[(id, entry)] from both roster shapes (agents.entries map, agents.list[])."""
    agents = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    out, seen = [], set()
    ent = agents.get("entries")
    for k, row in (ent.items() if isinstance(ent, dict) else ()):
        if isinstance(row, dict):
            out.append((str(k), row)); seen.add(str(k).lower())
    for row in (agents.get("list") if isinstance(agents.get("list"), list) else ()):
        if isinstance(row, dict) and row.get("id") and str(row["id"]).lower() not in seen:
            out.append((str(row["id"]), row))
    return out


def _roster_resolver():
    """core_roster.resolve_ceo_id when this box has it (the consolidation fix), else None."""
    for d in ROSTER_DIRS:
        f = Path(d) / "core_roster.py"
        if not f.is_file():
            continue
        try:
            spec = importlib.util.spec_from_file_location("zhc_core_roster", str(f))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        except Exception:  # noqa: BLE001 - unreadable planner: use the local walk
            continue
        if callable(getattr(mod, "resolve_ceo_id", None)):
            return mod.resolve_ceo_id
    return None


def _local_ceo(cfg, rows):
    """Same order as core_roster.resolve_ceo_id: owner-bound (Telegram first), default, main, orchestrator."""
    def capable(i):
        low = str(i).lower()
        if low not in rows:
            return ""
        return rows[low][0] if low == "main" or low in ("dept-master-orchestrator", "dept-ceo") or not low.startswith("dept-") else ""
    ranked = []
    for n, b in enumerate(cfg.get("bindings") or ()):
        m = b.get("match") if isinstance(b, dict) and isinstance(b.get("match"), dict) else None
        if m is None or m.get("peer") or m.get("guildId") or m.get("teamId"):
            continue
        ranked.append((0 if str(m.get("channel") or "").lower() == "telegram" else 1, n, b.get("agentId")))
    for _r, _n, i in sorted(ranked, key=lambda r: r[:2]):
        if capable(i or ""):
            return capable(i)
    for i, e in agent_entries(cfg):
        if e.get("default") is True and capable(i):
            return capable(i)
    for cand in ("main", "dept-master-orchestrator", "dept-ceo"):
        if cand in rows:
            return rows[cand][0]
    return ""


def resolve_ceo(cfg):
    """The agent the owner's channel reaches. Uses #4619's core_roster.resolve_ceo_id when present."""
    entries = agent_entries(cfg)
    rows = dict((i.lower(), (i, e)) for i, e in entries)
    fn = _roster_resolver()
    if fn:
        try:
            got = str(fn(cfg, live=entries) or "")
        except Exception:  # noqa: BLE001
            got = ""
        if got.lower() in rows:
            return rows[got.lower()][0]
        return ""
    return _local_ceo(cfg, rows)


def is_default_name(name, agent_id=""):
    """True for an empty or shipped-default name. Any owner-given name is kept, including the
    "Head Of <label> - <name>" and "CEO / Master Orchestrator - <name>" forms the planner writes."""
    v = str(name or "").strip()
    low = v.lower()
    if not v or low == str(agent_id).lower() or v[0] in "_(<[":  # blank or template placeholder
        return True
    if low in ("ceo", "main", "main agent", "general", "general task", CEO_TITLE.lower()):
        return True
    return v.startswith("Head Of ") and " - " not in v


NAME_LINE = re.compile(r"^(\s*[-*]\s*\*\*Name:?\*\*:?)[ \t]*(.*)$", re.M)


def persona_names(entry, live_id_name=None):
    """Every name an owner could have given this agent: roster name, identity.name (config and
    `agents list` identityName), and the IDENTITY.md `- **Name:**` line."""
    ident = entry.get("identity") if isinstance(entry.get("identity"), dict) else {}
    names = [entry.get("name"), ident.get("name"), live_id_name]
    ws = entry.get("workspace")
    try:
        m = NAME_LINE.search((Path(ws) / "IDENTITY.md").read_text(encoding="utf-8")) if ws else None
    except OSError:
        m = None
    if m:
        names.append(m.group(2).strip())
    return names


def has_own_name(entry, agent_id, live_id_name=None):
    return not all(is_default_name(n, agent_id) for n in persona_names(entry, live_id_name))


def _held(st):
    """Operator hold: a non-empty zhcWelcomeHold string in build state stops both gates."""
    h = str(st.get("zhcWelcomeHold") or "").strip()
    return "held: %s" % h if h else ""


def _already_sent(s):
    """Message 1 already went out: anything but an absent or pending-send marker refuses both gates."""
    status = s.get("status")
    if status not in (None, "pending-send"):
        return "already-sent: %s" % status
    if s.get("sent_at") is not None or s.get("queue") is not None or s.get("answers") is not None or "index" in s:
        return "already-sent: %s" % (status or "sent")  # written only after message 1
    return ""


def _owner_chat_ok(root, cfg=None, ceo=None):
    """(ok, reason): the welcome only goes to a Telegram owner chat, never the app chat."""
    cfg = cfg if isinstance(cfg, dict) else _json(root / "openclaw.json")
    ceo = ceo if ceo is not None else resolve_ceo(cfg)
    return (True, "") if owner_route(root, ceo or "")[0] == "telegram" else (False, OWNER_CHAT_UNRESOLVED)


def gate(root):
    """(ok, reason): the consolidation is verified complete, never on a partial run.
    Receipt/build-state verdict only; the owner-chat (delivery) refusal lives in any_gate."""
    st = _json(root / "workspace" / ".workforce-build-state.json")
    rc = _json(root / "workspace" / ".core-company-convert.receipt.json")
    if _held(st):
        return False, _held(st)
    if st.get(MARKER_KEY) != MARKER:
        return False, "rosterModel marker %s not present" % MARKER
    if str(st.get(PHASE_KEY) or "") != "retired":
        return False, "convert phase is %r, not retired" % st.get(PHASE_KEY)
    if st.get("interviewComplete") is not True:
        return False, "interview not complete"
    if rc.get("completed") is not True:
        return False, "convert receipt is not finished"
    if rc.get("finished_phase") != "convert":  # the retire path (--only one agent) also writes completed=true
        return False, "convert receipt finished phase %r, not convert" % rc.get("finished_phase")
    if rc.get("pending") or rc.get("step_failures"):  # settings_proof_failure is a warning (C2)
        return False, "convert receipt still lists pending or failed steps"
    sent = _already_sent(load_state(root))
    if sent:
        return False, sent
    return True, "convert finished"


def gate_built(root):
    """(ok, reason): a NEW team is proven built after the interview (never an update, never partial).
    Needs: interview complete, build verified for this build id, closeout done, a fresh core-v1 box
    (no convert in flight), and the CEO plus all 11 head agents live."""
    st = _json(root / "workspace" / ".workforce-build-state.json")
    if _held(st):
        return False, _held(st)
    if st.get(MARKER_KEY) != MARKER:
        return False, "rosterModel marker %s not present" % MARKER
    if st.get(PHASE_KEY) or _json(root / "workspace" / ".core-company-convert.receipt.json"):
        return False, "box is on the update path (convert state present)"
    if st.get("interviewComplete") is not True:
        return False, "interview not complete"
    ver = st.get("completionVerification") if isinstance(st.get("completionVerification"), dict) else {}
    if not st.get("buildCompletedAt") or ver.get("status") != "verified" \
            or not st.get("buildId") or ver.get("buildId") != st.get("buildId"):
        return False, "build not verified complete"
    if st.get("closeoutStatus") not in ("done", "sent"):
        return False, "closeout not done"
    cfg = _json(root / "openclaw.json")
    live = {i.lower() for i, _e in agent_entries(cfg)}
    if not resolve_ceo(cfg):
        return False, "no CEO agent found"
    gone = [a for a in HEAD_AGENT.values() if a not in live]
    if gone:
        return False, "department heads missing: %s" % ", ".join(sorted(gone))
    sent = _already_sent(load_state(root))
    if sent:
        return False, sent
    return True, "interview complete and workforce build verified"


def any_gate(root):
    """(ok, reason, built): receipt/build gate plus the owner-chat (delivery) refusal, update path
    first, then the new-team gate. The per-path gate() stays a pure receipt verdict."""
    ok, why = gate(root)
    if ok:
        cok, cwhy = _owner_chat_ok(root)
        return (True, why, False) if cok else (False, cwhy, False)
    if why.startswith("already-sent:"):  # shared by both paths: no need to probe the other gate
        return False, why, False
    ok2, why2 = gate_built(root)
    if ok2:
        cok, cwhy = _owner_chat_ok(root)
        return (True, why2, True) if cok else (False, cwhy, False)
    return False, "%s; new team: %s" % (why, why2), False


def _live_identity_names():
    """{agent id: identityName} from `openclaw agents list --json` ({} when unavailable)."""
    rc, out = _run([openclaw_bin(), "agents", "list", "--json"])
    try:
        return {r["id"]: r.get("identityName") for r in json.loads(out) if isinstance(r, dict) and r.get("id")}
    except (ValueError, TypeError, KeyError):
        return {}


def build_plan(root):
    """The questions this box needs: CEO first, then each live head still on a standard name."""
    cfg = _json(root / "openclaw.json")
    live = dict((i.lower(), (i, e)) for i, e in agent_entries(cfg))
    items = []
    ceo = resolve_ceo(cfg)
    idn = _live_identity_names()
    if ceo and not has_own_name(live[ceo.lower()][1], ceo, idn.get(ceo)):
        items.append({"kind": "ceo", "id": ceo, "label": CEO_TITLE, "blurb": ""})
    for slug, label, blurb in HEADS:
        row = live.get(HEAD_AGENT[slug])
        if row and not has_own_name(row[1], row[0], idn.get(row[0])):
            items.append({"kind": "head", "id": row[0], "label": label, "blurb": blurb})
    return ceo, items


# ─── state (durable once-only marker) ───────────────────────────────────────
def state_path(root):
    return root / "workspace" / STATE_NAME


def load_state(root):
    return _json(state_path(root))


def atomic_write(p, data, prefix):
    """Replace `p` with `data`. mkstemp makes 0600 and the caller's owner, which would lock the gateway
    user out of a file written by a root-run updater, so keep the old file's mode and owner (else the
    folder's owner, mode 0644)."""
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=prefix)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(data)
    try:
        ref = p.stat() if p.exists() else p.parent.stat()
        os.chmod(tmp, (ref.st_mode & 0o777) if p.exists() else 0o644)
        os.chown(tmp, ref.st_uid, ref.st_gid)
    except OSError:  # not root: chown is not allowed, and the file is already ours
        pass
    os.replace(tmp, p)


def save_state(root, st):
    atomic_write(state_path(root), json.dumps(st, indent=2, sort_keys=True), ".zhc-welcome.")


def take_lock(root):
    lock = root / "workspace" / (STATE_NAME + ".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        if lock.exists() and time.time() - lock.stat().st_mtime > LOCK_STALE_SECONDS:
            lock.unlink()
        os.close(os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return lock
    except FileExistsError:
        return None


# ─── delivery ───────────────────────────────────────────────────────────────
def openclaw_bin():
    return os.environ.get("OPENCLAW_BIN") or shutil.which("openclaw") or "openclaw"


def _chat_id(v, bot_id="", allow_operator=False):
    """Valid chat id, or "" (operator ids are dropped unless explicitly pinned / owner-bound)."""
    c = str(v).strip().replace("telegram:", "").replace("tg:", "") if isinstance(v, (str, int)) else ""
    d = c.lstrip("-")
    return c if d.isdigit() and 6 <= len(d) <= 20 and c != bot_id \
        and (allow_operator or c not in OPERATOR_CHAT_IDS) else ""


def _owns_chat(entry, chat):
    """False when the account lists an allowFrom that lacks the owner's chat (a rescue/operator bot, never the owner's)."""
    af = entry.get("allowFrom") if isinstance(entry, dict) else None
    return not af or chat in [_chat_id(v, allow_operator=True) for v in af]


def _direct_owner_chats(root, ceo):
    """Chat ids from the CEO's Telegram direct sessions: default-account chats first, newest first.

    Reads the legacy sessions.json files (root/state/sessions.json; agents/<id>/sessions/
    sessions.json) then the OpenClaw 2026.9+ SQLite session store (agents/<id>/agent/openclaw-agent.sqlite)."""
    owner = str(ceo or "").lower()
    if not owner:
        return []
    found = {}  # chat id -> (tier, newest updatedAt); tier 0 = default account, 1 = a named account

    def ts_of(v):
        try:
            return float(v or 0)
        except (TypeError, ValueError):
            return 0.0

    def take(key, ts):
        m = DIRECT_TG_RE.match(str(key or ""))
        if not m or m.group(1).lower() != owner:
            return
        if (m.group(2) or "").lower() in NON_OWNER_TG_ACCOUNTS:  # the operator/rescue bot is never the owner's chat
            return
        c = _chat_id(m.group(3), allow_operator=True)
        if not c:
            return
        tier = 1 if (m.group(2) or "").lower() not in ("", "default") else 0
        cur = found.get(c)
        if cur is None or (tier, -ts_of(ts)) < (cur[0], -cur[1]):
            found[c] = (tier, ts_of(ts))

    paths = [root / "state" / "sessions.json", root / "agents" / owner / "sessions" / "sessions.json"]
    if (root / "agents").is_dir():
        paths += sorted((root / "agents").glob("*/sessions/sessions.json"))
    for p in paths:
        for k, v in _json(p).items():
            take(k, v.get("updatedAt") if isinstance(v, dict) else 0)
    # OpenClaw 2026.9+: the session store moved into the agent's SQLite db (session_nodes).
    for db in [root / "agents" / owner / "agent" / "openclaw-agent.sqlite"] \
            + sorted((root / "agents").glob("*/agent/openclaw-agent.sqlite")):
        if db.is_file():
            try:
                con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=1.0)
                try:
                    for k, t in con.execute("SELECT session_key, updated_at FROM session_nodes"):
                        take(k, t)
                finally:
                    con.close()
            except sqlite3.Error:
                pass
    return [c for c, _tf in sorted(found.items(), key=lambda kv: (kv[1][0], -kv[1][1]))]


def _own_tg_token(cfg):
    """The token of the default Telegram account the CEO (owner) talks on, else the channel-level one."""
    tg = (cfg.get("channels") or {}).get("telegram") or {}
    accts = tg.get("accounts") or {}
    acc = accts.get(tg.get("defaultAccount") or "default") or accts.get("default") or {}
    for src in (acc, tg):
        if isinstance(src, dict):
            t = str(src.get("botToken") or "")
            if t:
                return t
            f = src.get("tokenFile")
            if isinstance(f, str) and f.strip():
                try:
                    return Path(os.path.expanduser(f.strip())).read_text(encoding="utf-8").strip()
                except OSError:
                    pass
    return ""


def owner_route(root, ceo):
    """('telegram', chat_id, account) when the box has an owner chat on Telegram, else ('app', '', '').

    Order: the explicit pin (OPENCLAW_OWNER_CHAT_ID, which may be an operator id: a team member who
    owns her own box), the CEO's Telegram direct-session chat(s), then telegram.allowFrom and
    commands.ownerAllowFrom (operator ids rejected unless they are the CEO's direct chat). The
    account is the CEO's own Telegram binding when it names one."""
    cfg = _json(root / "openclaw.json")
    tg = (cfg.get("channels") or {}).get("telegram")
    if not isinstance(tg, dict):
        return "app", "", ""
    tok = _own_tg_token(cfg)
    bot = tok.split(":")[0] if ":" in tok else ""
    pin = _chat_id(os.environ.get("OPENCLAW_OWNER_CHAT_ID", ""), bot, allow_operator=True)
    directs = _direct_owner_chats(root, ceo)
    chat = pin or (directs[0] if directs else "")
    if not chat:
        cands = list(tg.get("allowFrom") or []) + list((cfg.get("commands") or {}).get("ownerAllowFrom") or [])
        chat = next((c for c in map(lambda v: _chat_id(v, bot), cands) if c), "")
    if not chat:
        return "app", "", ""
    acct = ""
    for b in cfg.get("bindings") or ():
        m = b.get("match") if isinstance(b, dict) and isinstance(b.get("match"), dict) else {}
        a = str(m.get("accountId") or "")
        if str(b.get("agentId") or "").lower() == ceo.lower() and str(m.get("channel") or "").lower() == "telegram" \
                and not m.get("peer") and a.lower() not in ("", "*", "default", "operator") \
                and _owns_chat((tg.get("accounts") or {}).get(a), chat):
            acct = a; break
    return "telegram", chat, acct


def deliver(root, ceo, text, protocol=""):
    """The CEO agent says `text` to the owner. True when the send went out (or timed out, see below).

    Telegram: --deliver with an explicit --reply-channel and --reply-to (a bare --deliver cannot find
    a chat and still exits 0). No Telegram owner chat: refuses (returns False, prints why) and never
    sends to the app chat. The same --session-key is used so the owner's reply lands in the session
    that was told how to run the naming chat."""
    prompt = ("Send the owner exactly the message between the lines. Reply with only that text, "
              "no changes, no extra words.\n---\n%s\n---\n%s" % (text, protocol))
    kind, chat, acct = owner_route(root, ceo)
    if kind != "telegram":
        print("zhc-welcome: %s; refusing to send to channel=app" % OWNER_CHAT_UNRESOLVED)
        return False
    argv = [openclaw_bin(), "agent", "--agent", ceo, "--session-key", "agent:%s:main" % ceo,
            "--deliver", "--reply-channel", "telegram", "--reply-to", chat]
    if acct:
        argv += ["--reply-account", acct]
    argv += ["--message-file", "-"]
    try:
        r = subprocess.run(argv, input=prompt, text=True, capture_output=True, timeout=SEND_TIMEOUT)
    except subprocess.TimeoutExpired:
        return True  # a slow model may still deliver: count it sent (a lost one is asked again after a day, a double is worse)
    except (OSError, subprocess.SubprocessError):
        return False
    # Exit 0 alone proves nothing: a failed Telegram send still exits 0 and says so in its output.
    return r.returncode == 0 and not DELIVERY_FAILED.search((r.stdout or "") + (r.stderr or ""))


def protocol_text():
    me = shlex.quote(os.path.abspath(__file__))
    return ("Then, for each reply the owner sends to a naming question, find the name in it (Mark, not "
            "\"call him Mark\") and run: python3 %s answer --text \"<only the name>\" and send the owner what "
            "it prints. If the owner says skip, pass skip. If the reply is a question or has no name, answer "
            "the owner yourself, do NOT run the command, and ask the naming question again. "
            "If you lose your place, run: python3 %s next. Never ask more than one question at a time."
            % (me, me))


def set_pointer(root, ceo, on):
    """Durable pointer in the CEO's own IDENTITY.md (loaded every session, any channel): while the
    naming chat is open it says how to continue, so a reset or a different session still knows."""
    cfg = _json(root / "openclaw.json")
    ws = dict((i.lower(), e) for i, e in agent_entries(cfg)).get(str(ceo).lower(), {}).get("workspace")
    if not ws:
        return
    p = Path(ws) / "IDENTITY.md"
    try:
        text = PTR_RE.sub("", p.read_text(encoding="utf-8") if p.is_file() else "")
        if on:
            me = shlex.quote(os.path.abspath(__file__))
            text = text.rstrip("\n") + (
                "\n\n<!-- zhc-welcome:begin -->\nThe owner is naming the team. If the owner's message is a "
                "reply to a naming question, run: python3 %s answer --text \"<only the name in it>\" and send "
                "the owner what it prints. If it is a question or has no name, answer it yourself and do not run "
                "the command. If unsure what was asked, run: python3 %s next.\n"
                "<!-- zhc-welcome:end -->\n" % (me, me))
        p.write_text(text, encoding="utf-8")
    except OSError:
        pass


# ─── write-back ─────────────────────────────────────────────────────────────
def clean_name(text):
    """The name inside the owner's reply, or "" when the reply is not just a name (a question, a sentence).
    Letters of any language are kept (José, Zoë); chat filler around the name is dropped."""
    s = unicodedata.normalize("NFC", str(text or "")).strip()
    if "?" in s:
        return ""
    for _ in range(2):
        s = TAIL.sub("", LEAD_IN.sub("", s.strip(), count=1)).strip()
    s = re.sub(r"[^\w '\-.]|_", "", s).strip(" .")
    s = re.sub(r"\s+", " ", s)
    return s[:24].strip() if len(s.split()) <= MAX_NAME_WORDS else ""


def write_identity(workspace, title):
    """Put `title` on the file's name line: `- **Name:**` (what set-identity --from-identity reads)
    and the `# ` heading (unless it is OpenClaw's template heading). A file with neither gets a
    heading, placed after any leading HTML marker comment. Creates the file if missing."""
    p = Path(workspace) / "IDENTITY.md"
    text = p.read_text(encoding="utf-8") if p.is_file() else ""
    lines = text.split("\n")
    named = bool(NAME_LINE.search(text))
    if named:
        lines = [NAME_LINE.sub(lambda m: "%s %s" % (m.group(1), title), ln) for ln in lines]
    head = next((n for n, ln in enumerate(lines) if ln.startswith("# ")), None)
    if head is not None and not (named and "IDENTITY.md" in lines[head]):
        lines[head] = "# " + title
    elif head is None and not named:
        at = 0
        while at < len(lines) and lines[at].lstrip().startswith("<!--") and lines[at].rstrip().endswith("-->"):
            at += 1
        lines[at:at] = ["# " + title, ""]
    atomic_write(p, "\n".join(lines), ".IDENTITY.")


def _run(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def live_name(agent_id):
    rc, out = _run([openclaw_bin(), "agents", "list", "--json"])
    try:
        for row in json.loads(out):
            if row.get("id") == agent_id:
                return row.get("name"), row.get("identityName")
    except (ValueError, TypeError, AttributeError):
        pass
    return None, None


def write_config_name(root, agent_id, title):
    """set-identity (identity.name) then the roster `name`; verified by reading the list back."""
    ok = _run([openclaw_bin(), "agents", "set-identity", "--agent", agent_id, "--name", title])[0] == 0
    cfg = _json(root / "openclaw.json")
    agents = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    path = ""
    if isinstance(agents.get("entries"), dict) and agent_id in agents["entries"]:
        path = "agents.entries.%s.name" % agent_id
    else:
        for idx, row in enumerate(agents.get("list") if isinstance(agents.get("list"), list) else ()):
            if isinstance(row, dict) and row.get("id") == agent_id:
                path = "agents.list[%d].name" % idx
    if path:
        ok = _run([openclaw_bin(), "config", "set", path, json.dumps(title), "--strict-json"])[0] == 0 and ok
    return ok and live_name(agent_id)[0] == title


def write_cc_card(agent_id, title):
    """PATCH the Command Center agent card with the box's REGISTERED Host (never bare localhost)."""
    base = (os.environ.get("MISSION_CONTROL_URL") or "http://localhost:4000").rstrip("/")
    env = next((_read_env(p) for p in DEFAULT_ENV_PATHS if os.path.isfile(p)), {})
    token = os.environ.get("MC_API_TOKEN") or env.get("MC_API_TOKEN", "")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    headers.update(host_header_for(base, DEFAULT_ENV_PATHS))

    def call(method, path, body=None):
        req = urllib.request.Request(base + path, method=method, headers=headers,
                                     data=json.dumps(body).encode() if body is not None else None)
        with _open_keyed(req, timeout=20) as resp:
            return json.loads(resp.read().decode() or "null")
    try:
        rows = call("GET", "/api/agents")
        rows = rows.get("agents", rows) if isinstance(rows, dict) else rows
        mine = [r for r in rows if agent_id in (r.get("id"), r.get("openclaw_agent_id"))]
        for row in mine:
            call("PATCH", "/api/agents/%s" % row["id"], {"name": title})
        return bool(mine)
    except (OSError, ValueError, TypeError, AttributeError, urllib.error.URLError):
        return False


WRITES = ("identity_md", "config", "command_center")


def apply_name(root, item, given, prev=None):
    """Run each write that has not succeeded yet (all of them the first time). Returns the record."""
    title = display_title(item, given)
    prev = prev or {}
    cfg = _json(root / "openclaw.json")
    entry = dict((i.lower(), e) for i, e in agent_entries(cfg)).get(item["id"].lower(), {})
    ws = entry.get("workspace") or ""
    res = {"title": title, "given": given, "item": item, "tries": int(prev.get("tries") or 0) + 1}
    for k in WRITES:
        res[k] = bool(prev.get(k))
    if not res["identity_md"] and ws:
        try:
            write_identity(ws, title); res["identity_md"] = True
        except OSError:
            pass
    if not res["config"]:
        res["config"] = write_config_name(root, item["id"], title)
    if not res["command_center"]:
        res["command_center"] = write_cc_card(item["id"], title)
    return res


def retry_writes(root, st):
    """Re-run name writes that failed earlier (bounded). True if the state changed."""
    changed = False
    for aid, res in list(st.get("answers", {}).items()):
        if res.get("skipped") or all(res.get(k) for k in WRITES) or res.get("tries", 0) >= MAX_WRITE_TRIES:
            continue
        st["answers"][aid] = apply_name(root, res["item"], res["given"], res)
        changed = True
    return changed


def core_ok(res):
    """The owner-facing names are right when IDENTITY.md and the gateway name agree; the card is best effort."""
    return bool(res.get("identity_md") and res.get("config"))


# ─── commands ───────────────────────────────────────────────────────────────
def cmd_gate(a):
    root = find_root(a.root)
    ok, why, _b = any_gate(root)
    print("%s: %s" % ("eligible" if ok else "not-eligible", why))
    proof = str(_json(root / "workspace" / ".core-company-convert.receipt.json").get("settings_proof_failure") or "").strip()
    if proof:  # recorded by the converter, finish anyway: tell the operator, never block the welcome (C2)
        print("warning: convert settings proof failure: %s" % proof)
    return 0 if ok else 3


def cmd_start(a):
    root = find_root(a.root)
    if os.environ.get("OC_ZHC_WELCOME", "1") == "0":  # the switch holds on its own, not only in the two callers (C3)
        print("zhc-welcome: off (OC_ZHC_WELCOME=0); nothing sent")
        return 0
    if a.dry_run:
        ceo, items = build_plan(root)
        ok, why, built = any_gate(root)
        print("[dry-run] gate: %s (%s). Nothing is sent or written." % ("pass" if ok else "WOULD NOT SEND", why))
        kind, chat, _acct = owner_route(root, ceo) if ceo else ("app", "", "")
        print("[dry-run] CEO agent: %s; channel: %s" % (
            ceo or "none found",
            "telegram %s" % chat if kind == "telegram" else "unresolved (refused: %s)" % OWNER_CHAT_UNRESOLVED))
        print("[message 1]\n%s\n" % welcome_text(built))
        for n, it in enumerate(items, 2):
            print("[message %d]\n%s\n" % (n, question_text(it)))
        print("[last message]\n%s" % final_text("Thank you."))
        return 0
    st = load_state(root)
    if st.get("status") and st["status"] != "pending-send":
        lock = take_lock(root)
        if lock is None:
            print("zhc-welcome: another run is sending; skipping"); return 0
        try:
            return _after_sent(root, load_state(root))
        finally:
            lock.unlink(missing_ok=True)
    ok, why, built = any_gate(root)
    if not ok:
        print("zhc-welcome: not yet (%s)" % why)
        return 1 if why == OWNER_CHAT_UNRESOLVED else 0
    ceo, items = build_plan(root)
    if not ceo:
        print("zhc-welcome: no CEO agent found; not sending"); return 0
    lock = take_lock(root)
    if lock is None:
        print("zhc-welcome: another run is sending; skipping"); return 0
    try:
        if load_state(root).get("status") not in (None, "pending-send"):
            return 0
        if not deliver(root, ceo, welcome_text(built)):
            save_state(root, {"status": "pending-send", "failed_at": int(time.time())})
            print("zhc-welcome: send failed (%s); will retry next run" % (
                "owner chat unresolved" if owner_route(root, ceo)[0] != "telegram" else "delivery"))
            return 1
        # Message 1 is out: from here the marker is permanent, a retry never re-sends it.
        st = {"status": "asking", "sent_at": int(time.time()), "ceo": ceo,
              "queue": items, "index": 0, "answers": {}, "question_sent": False}
        if not items:
            st["status"] = "done"
        save_state(root, st)
        if items:
            set_pointer(root, ceo, True)
        print("zhc-welcome: welcome sent (%d questions)" % len(items))
        return _after_sent(root, st)
    finally:
        lock.unlink(missing_ok=True)


def _after_sent(root, st):
    """Message 1 is out. Finish what is owed: the question that never went out, and failed name writes."""
    rc = 0
    if st.get("status") == "asking" and not st.get("question_sent"):
        if deliver(root, st["ceo"], question_text(st["queue"][st["index"]]), protocol_text()):
            st["question_sent"] = True; st["question_at"] = int(time.time())
        else:
            print("zhc-welcome: the question did not send; will retry next run"); rc = 1
        save_state(root, st)
    elif st.get("status") == "asking" and st.get("reasks", 0) < MAX_REASKS \
            and time.time() - st.get("question_at", st.get("sent_at", 0)) > REASK_SECONDS:
        # Unanswered for a day: the CEO may have lost the instructions. Ask again, with them.
        if deliver(root, st["ceo"], question_text(st["queue"][st["index"]]), protocol_text()):
            st["reasks"] = st.get("reasks", 0) + 1; st["question_at"] = int(time.time())
            save_state(root, st)
    if retry_writes(root, st):
        save_state(root, st)
    if rc == 0:
        print("zhc-welcome: already sent (%s); nothing more to send" % st["status"])
    return rc


def cmd_next(a):
    st = load_state(find_root(a.root))
    if st.get("status") != "asking":
        print("DONE"); return 0
    print(question_text(st["queue"][st["index"]])); return 0


def cmd_answer(a):
    root = find_root(a.root)
    lock = None
    for _ in range(30):  # a send holds the lock for up to SEND_TIMEOUT; wait briefly rather than lose or double an answer
        lock = take_lock(root)
        if lock: break
        time.sleep(1)
    if lock is None:
        print("I am busy for a moment. Please run the same command again."); return 0
    try:
        return _answer_locked(root, a)
    finally:
        lock.unlink(missing_ok=True)


def _answer_locked(root, a):
    st = load_state(root)
    if st.get("status") != "asking":
        print("DONE"); return 0
    item = st["queue"][st["index"]]
    raw = (a.text or "").strip()
    skipping = is_skip(raw)
    given = "" if skipping else clean_name(raw)
    if not skipping and not given:
        print("I could not use that name. Please send a short name, or say skip."); return 0
    retry_writes(root, st)
    if given:
        res = apply_name(root, item, given)
        st["answers"][item["id"]] = res
        said = ("Got it: %s." % res["title"]) if core_ok(res) else (
            "I saved %s, but I could not finish setting it everywhere yet. I will try again." % res["title"])
    else:
        st["answers"][item["id"]] = {"skipped": True}
        said = "OK, keeping the standard name."
    st["index"] += 1
    st["question_sent"] = True; st["question_at"] = int(time.time())  # the next question is printed for the CEO to send right now
    if st["index"] >= len(st["queue"]):
        st["status"] = "done"; st["done_at"] = int(time.time())
        out = final_text(said)
        set_pointer(root, st["ceo"], False)
    else:
        out = "%s\n\n%s" % (said, question_text(st["queue"][st["index"]]))
    save_state(root, st)
    print(out); return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--chat", default=None, help="explicit Telegram owner chat id (also OPENCLAW_OWNER_CHAT_ID); may be an operator id on the owner's own box")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("gate"); p.add_argument("--chat", default=argparse.SUPPRESS); p.set_defaults(fn=cmd_gate)
    p = sub.add_parser("start"); p.add_argument("--dry-run", action="store_true")
    p.add_argument("--chat", default=argparse.SUPPRESS); p.set_defaults(fn=cmd_start)
    sub.add_parser("next").set_defaults(fn=cmd_next)
    p = sub.add_parser("answer"); p.add_argument("--text", default=""); p.set_defaults(fn=cmd_answer)
    a = ap.parse_args(argv)
    if getattr(a, "chat", None):
        os.environ["OPENCLAW_OWNER_CHAT_ID"] = str(a.chat).strip()  # this process only: owner_route takes it as the pin
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())

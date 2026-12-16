#!/usr/bin/env python3
"""Zero Human Company update welcome: one message, then a naming chat.

Fires ONCE per box, only after the consolidation convert finished (state
``rosterModel: core-v1`` + ``coreCompanyPhase: retired`` + receipt
``completed: true``). The box's own CEO agent delivers it in the owner's
normal channel (``openclaw agent --agent <ceo> --deliver``). Then one
question at a time: the CEO first, then each of the 11 department heads.
Skipping keeps the standard name. Each answer is written to IDENTITY.md line 1,
the agent's name in the gateway (``openclaw agents set-identity`` plus the
roster ``name``), and the Command Center agent card (PATCH with the box's
registered Host, see cc_loopback_host.py).

  zhc_welcome.py gate                 eligible? (exit 0 yes, 3 no; says why)
  zhc_welcome.py start [--dry-run]    send welcome + first question, once
  zhc_welcome.py answer --text "..."  apply one reply, print what to say next
  zhc_welcome.py next                 print the question now waiting

--dry-run prints every message and sends/writes nothing. --root sets the
OpenClaw root (default /data/.openclaw, else ~/.openclaw).
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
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

ASSETS = json.loads((HERE / "assets.json").read_text(encoding="utf-8"))
MARKER_KEY, MARKER, PHASE_KEY = "rosterModel", "core-v1", "coreCompanyPhase"
STATE_NAME = ".zhc-welcome.json"
CEO_TITLE = "CEO / Master Orchestrator"
SKIP_WORDS = {"", "skip", "no", "none", "keep", "standard", "pass", "n/a", "."}
LOCK_STALE_SECONDS = 600
SENDING = "sending"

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
def welcome_text():
    return ("Good news! You have been updated to the newest version of the Zero Human Company. "
            "Your AI team now has a CEO on top and 11 department leaders.\n\n"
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
    return "All done! Your team is ready. Just say hello to any of them. %s" % done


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


def resolve_ceo(cfg):
    """The agent the owner talks to: `main`, else the default one, else the orchestrator."""
    rows = dict((i.lower(), (i, e)) for i, e in agent_entries(cfg))
    if "main" in rows:
        return rows["main"][0]
    for i, e in agent_entries(cfg):
        if e.get("default"):
            return i
    for cand in ("dept-master-orchestrator", "dept-ceo"):
        if cand in rows:
            return rows[cand][0]
    return ""


def is_default_name(name, agent_id=""):
    """True for an empty or shipped-default name; a client-set name is never replaced."""
    v = str(name or "").strip()
    return (not v or v.lower() == str(agent_id).lower() or v.startswith("Head Of ")
            or v.lower().startswith(CEO_TITLE.lower())
            or v.lower() in ("ceo", "main", "main agent", "general", "general task"))


def gate(root):
    """(ok, reason): the consolidation is verified complete, never on a partial run."""
    st = _json(root / "workspace" / ".workforce-build-state.json")
    rc = _json(root / "workspace" / ".core-company-convert.receipt.json")
    if st.get(MARKER_KEY) != MARKER:
        return False, "rosterModel marker %s not present" % MARKER
    if str(st.get(PHASE_KEY) or "") != "retired":
        return False, "convert phase is %r, not retired" % st.get(PHASE_KEY)
    if rc.get("completed") is not True:
        return False, "convert receipt is not finished"
    if rc.get("pending") or rc.get("step_failures") or rc.get("settings_proof_failure"):
        return False, "convert receipt still lists pending or failed steps"
    return True, "convert finished"


def build_plan(root):
    """The questions this box needs: CEO first, then each live head still on a standard name."""
    cfg = _json(root / "openclaw.json")
    live = dict((i.lower(), (i, e)) for i, e in agent_entries(cfg))
    items = []
    ceo = resolve_ceo(cfg)
    if ceo and is_default_name(live[ceo.lower()][1].get("name"), ceo):
        items.append({"kind": "ceo", "id": ceo, "label": CEO_TITLE, "blurb": ""})
    for slug, label, blurb in HEADS:
        row = live.get(HEAD_AGENT[slug])
        if row and is_default_name(row[1].get("name"), row[0]):
            items.append({"kind": "head", "id": row[0], "label": label, "blurb": blurb})
    return ceo, items


# ─── state (durable once-only marker) ───────────────────────────────────────
def state_path(root):
    return root / "workspace" / STATE_NAME


def load_state(root):
    return _json(state_path(root))


def save_state(root, st):
    p = state_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".zhc-welcome.")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=2, sort_keys=True)
    os.replace(tmp, p)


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


def deliver(ceo, text, protocol=""):
    """The CEO agent says `text` to the owner in their normal channel. True on success."""
    prompt = ("Send the owner exactly the message between the lines. Reply with only that text, "
              "no changes, no extra words.\n---\n%s\n---\n%s" % (text, protocol))
    try:
        r = subprocess.run([openclaw_bin(), "agent", "--agent", ceo, "--deliver",
                            "--message-file", "-"], input=prompt, text=True,
                           capture_output=True, timeout=600)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def protocol_text():
    me = os.path.abspath(__file__)
    return ("Then, for each reply the owner sends to a naming question, run: "
            "python3 %s answer --text \"<their exact reply>\" and send the owner what it prints. "
            "If you lose your place, run: python3 %s next. Never ask more than one question at a time."
            % (me, me))


# ─── write-back ─────────────────────────────────────────────────────────────
def clean_name(text):
    s = re.sub(r"[^A-Za-z0-9 '\-.]", "", str(text or "")).strip(" .")
    return re.sub(r"\s+", " ", s)[:24].strip()


def write_identity(workspace, title):
    """Replace line 1 of IDENTITY.md with `# title` (create the file if missing)."""
    p = Path(workspace) / "IDENTITY.md"
    text = p.read_text(encoding="utf-8") if p.is_file() else ""
    lines = text.split("\n")
    if lines and lines[0].startswith("# "):
        lines[0] = "# " + title
    else:
        lines = ["# " + title, ""] + lines
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".IDENTITY.")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    os.replace(tmp, p)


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
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode() or "null")
    try:
        rows = call("GET", "/api/agents")
        rows = rows.get("agents", rows) if isinstance(rows, dict) else rows
        row = next((r for r in rows if r.get("openclaw_agent_id") == agent_id), None)
        if not row:
            return False
        call("PATCH", "/api/agents/%s" % row["id"], {"name": title})
        return True
    except (OSError, ValueError, TypeError, AttributeError, urllib.error.URLError):
        return False


def apply_name(root, item, given):
    title = display_title(item, given)
    cfg = _json(root / "openclaw.json")
    entry = dict((i.lower(), e) for i, e in agent_entries(cfg)).get(item["id"].lower(), {})
    ws = entry.get("workspace") or ""
    ident = False
    if ws:
        try:
            write_identity(ws, title); ident = True
        except OSError:
            pass
    return {"title": title, "identity_md": ident,
            "config": write_config_name(root, item["id"], title),
            "command_center": write_cc_card(item["id"], title)}


# ─── commands ───────────────────────────────────────────────────────────────
def cmd_gate(a):
    ok, why = gate(find_root(a.root))
    print("%s: %s" % ("eligible" if ok else "not-eligible", why))
    return 0 if ok else 3


def cmd_start(a):
    root = find_root(a.root)
    ceo, items = build_plan(root)
    if a.dry_run:
        ok, why = gate(root)
        print("[dry-run] gate: %s (%s). Nothing is sent or written." % ("pass" if ok else "WOULD NOT SEND", why))
        print("[message 1]\n%s\n" % welcome_text())
        for n, it in enumerate(items, 2):
            print("[message %d]\n%s\n" % (n, question_text(it)))
        print("[last message]\n%s" % final_text("Thank you."))
        return 0
    st = load_state(root)
    if st.get("status") and st["status"] != "pending-send":
        print("zhc-welcome: already sent (%s); nothing to do" % st["status"]); return 0
    ok, why = gate(root)
    if not ok:
        print("zhc-welcome: not yet (%s)" % why); return 0
    if not ceo:
        print("zhc-welcome: no CEO agent found; not sending"); return 0
    lock = take_lock(root)
    if lock is None:
        print("zhc-welcome: another run is sending; skipping"); return 0
    try:
        if load_state(root).get("status") not in (None, "pending-send"):
            return 0
        if not deliver(ceo, welcome_text()):
            save_state(root, {"status": "pending-send", "failed_at": int(time.time())})
            print("zhc-welcome: send failed; will retry next run"); return 1
        # Message 1 is out: from here the marker is permanent, a retry never re-sends it.
        st = {"status": "asking", "sent_at": int(time.time()), "ceo": ceo,
              "queue": items, "index": 0, "answers": {}}
        if not items:
            st["status"] = "done"
        save_state(root, st)
        if items:
            deliver(ceo, question_text(items[0]), protocol_text())
        print("zhc-welcome: sent (%d questions)" % len(items))
        return 0
    finally:
        lock.unlink(missing_ok=True)


def cmd_next(a):
    st = load_state(find_root(a.root))
    if st.get("status") != "asking":
        print("DONE"); return 0
    print(question_text(st["queue"][st["index"]])); return 0


def cmd_answer(a):
    root = find_root(a.root)
    st = load_state(root)
    if st.get("status") != "asking":
        print("DONE"); return 0
    item = st["queue"][st["index"]]
    raw = (a.text or "").strip()
    given = "" if raw.lower() in SKIP_WORDS else clean_name(raw)
    if raw.lower() not in SKIP_WORDS and not given:
        print("I could not use that name. Please send a short name, or say skip."); return 0
    if given:
        res = apply_name(root, item, given)
        st["answers"][item["id"]] = res
        said = "Got it: %s." % res["title"]
    else:
        st["answers"][item["id"]] = {"skipped": True}
        said = "OK, keeping the standard name."
    st["index"] += 1
    if st["index"] >= len(st["queue"]):
        st["status"] = "done"; st["done_at"] = int(time.time())
        out = final_text(said)
    else:
        out = "%s\n\n%s" % (said, question_text(st["queue"][st["index"]]))
    save_state(root, st)
    print(out); return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("gate").set_defaults(fn=cmd_gate)
    p = sub.add_parser("start"); p.add_argument("--dry-run", action="store_true"); p.set_defaults(fn=cmd_start)
    sub.add_parser("next").set_defaults(fn=cmd_next)
    p = sub.add_parser("answer"); p.add_argument("--text", default=""); p.set_defaults(fn=cmd_answer)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())

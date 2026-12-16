#!/usr/bin/env python3
"""Command Center owner questions: list, recognise and answer from chat.

The Command Center stores each question for the client, adds a plain-English
recommendation and pushes ONE message to the client's chat that ends with
"(ref Q-ABC123)". This helper is the agent's side: it finds the open questions,
recognises which one a client reply belongs to, and posts the client's exact
words back. It NEVER sends a Telegram or chat message itself.

Subcommands
  open    [--json]
  match   --text TEXT [--json]
  answer  --ref Q-XXXXXX|ID --text TEXT --chat-id CHAT_ID --source-message-ref MSG_ID [--channel CHANNEL] [--json]
  waiting [--json]
  reply   --text TEXT --chat-id CHAT_ID --source-message-ref MSG_ID [--channel CHANNEL] [--json]

waiting prints the one "waiting on you" list (the Command Center's /api/attention,
E7): each item's code, title, plain text and link. When that route is missing on an
older Command Center it falls back to the open owner questions.

reply is the ONE door for a client reply. It finds the item by its code in the text
(or the single open item) and posts to the right Command Center door: a question
answer, an approval decision (yes = approve, anything with a change word or no
yes = changes), or — for a card paused waiting on the owner with nothing to
answer (code T-XXXXXX) — the card's own resume door, which puts it back in the
queue. A T- item can only resume a card: it never approves money or publishing,
because those only travel the approval door the Command Center itself verifies.
Any channel name is passed through.

Exit codes
  0  success (answer applied, listing printed, or a question matched)
  1  match found nothing / ambiguous, or reply does not know which item
  2  bad usage
  3  Command Center unreachable, or no MC_API_TOKEN on this box
  4  Command Center needs updating (the owner-questions route is missing)
  5  unknown question (404 from a Command Center that has the route)
  6  already answered (409) / approval door unreachable or refused / blocked-card conflict (card still paused, answer did not land)
  7  message not verified by the Command Center (422) / approval decision refused
  8  any other Command Center error
  9  the item has no reply door here; its link says where to answer

Python 3 standard library only. The token is read, sent as a bearer header and
never printed.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE = "http://127.0.0.1:4000"
TIMEOUT = 20
REF_RE = re.compile(r"\bQ-([A-Za-z0-9]{4,12})\b", re.I)
NEEDS_UPDATE = ("The Command Center on this box needs updating: it does not have the "
                "owner-questions route yet. Tell the operator; do not ask the client to retry.")

# Same store order as scripts/mc-route.sh (_ENV_STORES), then the live env.
ENV_STORES = [
    "~/projects/command-center/.env.local",
    "~/projects/command-center/.env",
    "/data/projects/command-center/.env.local",
    "/data/projects/command-center/.env",
    "~/.openclaw/secrets/.env",
    "/data/.openclaw/secrets/.env",
]


def _parse_dotenv(path):
    out = {}
    try:
        with open(os.path.expanduser(path), "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                if s.startswith("export "):
                    s = s[len("export "):]
                if "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k, v = k.strip(), v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                    v = v[1:-1]
                out[k] = v
    except OSError:
        return {}
    return out


def resolve(*keys):
    for store in ENV_STORES:
        kv = _parse_dotenv(store)
        for k in keys:
            if kv.get(k):
                return kv[k]
    for k in keys:
        if os.environ.get(k):
            return os.environ[k]
    return ""


def resolve_base():
    explicit = os.environ.get("CC_OWNER_QUESTIONS_URL", "").strip()
    if explicit:
        return explicit.rstrip("/")
    ingest = os.environ.get("MC_ROUTE_INGEST_URL", "").strip()
    if ingest:
        return re.sub(r"/api/tasks/ingest/?$", "", ingest).rstrip("/")
    mcu = os.environ.get("MISSION_CONTROL_URL", "").strip()
    if mcu:
        return mcu.rstrip("/")
    return DEFAULT_BASE


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect so the bearer token never follows one to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)
SMR_FULL = re.compile(r"^([a-z0-9_-]{1,32}):[^:\s]+:[^:\s]+$")
SMR_PART = re.compile(r"^[^:\s]+$")
CHANNEL_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
REF_OK = re.compile(r"^(Q-[A-Z0-9]{4,12}|[A-Za-z0-9-]{8,64})$")
YES_WORDS = ("yes", "yeah", "yep", "y", "ok", "okay", "sure", "approve", "approved",
             "go ahead", "go for it", "do it", "looks good", "perfect", "yes please")
CHANGE_WORDS = ("no", "nope", "not yet", "wait", "hold", "stop", "changes", "change",
                "fix", "edit", "redo", "revise", "different")
ATTENTION_PATH = "/api/attention"
APPROVAL_DECISION_PATH = "/api/approval-requests/%s/chat-decision"
TASK_RESUME_PATH = "/api/tasks/%s/resume"
TASK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")
BLOCKED_KEY_PREFIX = "blocked:"


class CCError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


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


def _request(method, path, body=None):
    token = resolve("MC_API_TOKEN")
    if not token:
        raise CCError(3, "No MC_API_TOKEN found on this box, so the Command Center cannot be reached.")
    url = resolve_base() + path
    data = None
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    headers.update(_cc_host_header(url))
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", "replace")
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace") if e.fp else ""
        status = e.code
    except (urllib.error.URLError, OSError) as e:
        raise CCError(3, "Command Center unreachable at %s (%s)." % (resolve_base(), getattr(e, "reason", e)))
    if 300 <= status < 400:
        raise CCError(8, "Command Center answered with a redirect (HTTP %s); redirects are refused "
                         "so the token is never forwarded. Check the Command Center address." % status)
    try:
        parsed = json.loads(raw) if raw.strip() else {}
    except ValueError:
        parsed = None
    return status, parsed, raw


def _msg(parsed, fallback):
    """The Command Center's error code plus any hint, message or detail text."""
    parts = []
    if isinstance(parsed, dict):
        for k in ("error", "hint", "message", "detail"):
            v = parsed.get(k)
            if isinstance(v, str) and v.strip() and v.strip() not in parts:
                parts.append(v.strip())
    return ": ".join(parts) if parts else fallback


def _is_route_missing(status, parsed):
    """A 404 with no JSON object body is a Command Center without the route."""
    return status == 404 and not isinstance(parsed, dict)


def list_open():
    status, parsed, _ = _request("GET", "/api/owner-questions?status=open")
    if _is_route_missing(status, parsed) or status == 404:
        raise CCError(4, NEEDS_UPDATE)
    if status != 200 or not isinstance(parsed, dict):
        raise CCError(8, "Command Center returned HTTP %s for the open-questions list." % status)
    qs = parsed.get("questions")
    return qs if isinstance(qs, list) else []


def _show(q):
    return "%s  %s\n  Recommendation: %s" % (
        q.get("short_code") or q.get("id"), q.get("question", ""), q.get("recommendation", ""))


def cmd_open(args):
    qs = list_open()
    if args.json:
        print(json.dumps({"questions": qs}))
    elif not qs:
        print("No open questions.")
    else:
        for q in qs:
            print(_show(q))
    return 0


def find_ref(text):
    m = REF_RE.search(text or "")
    return "Q-" + m.group(1).upper() if m else None


def cmd_match(args):
    ref = find_ref(args.text)
    if ref:
        res = {"match": "explicit", "ref": ref}
        print(json.dumps(res) if args.json else ref)
        return 0
    qs = list_open()
    if len(qs) == 1:
        q = qs[0]
        res = {"match": "single-open", "ref": q.get("short_code") or q.get("id"),
               "question": q.get("question"), "recommendation": q.get("recommendation")}
        print(json.dumps(res) if args.json else "single-open %s  %s" % (res["ref"], res["question"]))
        return 0
    res = {"match": "ambiguous" if qs else "none", "open_count": len(qs)}
    print(json.dumps(res) if args.json else ("none" if not qs else "ambiguous %d open" % len(qs)))
    return 1


def cmd_answer(args):
    if not args.text.strip():
        print("The answer text is empty.", file=sys.stderr)
        return 2
    smr, problem = _source_ref(args.chat_id, args.source_message_ref, args.channel)
    if problem:
        print(problem, file=sys.stderr)
        return 2
    ref = args.ref.strip()
    if ref[:2].upper() == "Q-":
        ref = ref.upper()
    if ".." in ref or not REF_OK.match(ref):
        print("--ref must look like Q-ABC123 or a question id.", file=sys.stderr)
        return 2
    return _post_answer(ref, args.text, args.channel, smr, args.json)

def _source_ref(chat_id, message_id, channel):
    """'<channel>:<chat>:<message>' from the pieces, or (None, why it is wrong)."""
    smr = (message_id or "").strip()
    if not smr:
        return None, "--source-message-ref is required (the real inbound message id)."
    full = SMR_FULL.match(smr)
    if full:
        if full.group(1) != channel:
            return None, "--source-message-ref starts with a different channel than --channel."
        return smr, None
    chat = (chat_id or "").strip()
    if not chat:
        return None, ("--chat-id is required when --source-message-ref is only the message id "
                      "(use the client's chat id for this message).")
    if not SMR_PART.match(chat) or not SMR_PART.match(smr):
        return None, "--chat-id and --source-message-ref must have no spaces or colons."
    return "%s:%s:%s" % (channel, chat, smr), None

def _post_answer(ref, text, channel, smr, as_json):
    path = "/api/owner-questions/%s/chat-answer" % urllib.parse.quote(ref, safe="")
    body = {"answer": text, "channel": channel, "source_message_ref": smr}
    status, parsed, _ = _request("POST", path, body)
    if status == 200:
        if not (isinstance(parsed, dict) and parsed.get("success") is True):
            raise CCError(8, "The Command Center did not confirm the answer was saved.")
        out = parsed
        print(json.dumps(out) if as_json else
              "Answer recorded for %s%s." % (ref, "" if out.get("applied") is not False else
                                              " (recorded, not yet applied)"))
        return 0
    if _is_route_missing(status, parsed):
        raise CCError(4, NEEDS_UPDATE)
    if status == 404:
        raise CCError(5, "No open question matches %s (%s)." % (ref, _msg(parsed, "not found")))
    if status == 409:
        raise CCError(6, "That question was already answered (%s)." % _msg(parsed, "conflict"))
    if status == 422:
        raise CCError(7, "The Command Center could not verify that chat message: %s" %
                      _msg(parsed, "message not verified"))
    raise CCError(8, "Command Center returned HTTP %s: %s" % (status, _msg(parsed, "error")))

def list_waiting():
    """The E7 one list. (rows, from_attention): falls back to open questions on an older box."""
    status, parsed, _ = _request("GET", ATTENTION_PATH)
    if status == 200 and isinstance(parsed, dict) and isinstance(parsed.get("items"), list):
        return parsed, True
    if not _is_route_missing(status, parsed) and status != 404:
        raise CCError(8, "Command Center returned HTTP %s for the waiting list." % status)
    return {"count": len(list_open()), "items": [
        {"code": q.get("short_code") or q.get("id"), "source": "question",
         "title": q.get("task_title") or q.get("question", ""), "text": _show(q),
         "link": "/tasks/all"} for q in list_open()]}, False

def cmd_waiting(args):
    listing, from_attention = list_waiting()
    if args.json:
        print(json.dumps(listing))
        return 0
    items = listing.get("items") or []
    if not items:
        print("Nothing is waiting on the client.")
        return 0
    for it in items:
        print("%s  %s\n%s\nOpen it: %s" % (it.get("code"), it.get("title", ""),
                                           it.get("text", ""), it.get("link", "")))
    return 0

def _norm(text):
    return re.sub(r"\s+", " ", (text or "").lower())

def _has_word(text, words):
    return any(re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(w), text) for w in words)

def _decision_for(text):
    """A yes is a yes word with no change word; anything unclear is changes, never an approval."""
    t = _norm(text).replace("n't", " not")
    if _has_word(t, CHANGE_WORDS):
        return "changes"
    return "approve" if _has_word(t, YES_WORDS) else "changes"

# Resume is the one blocked-card door, and only a clear proceed word opens it.
# "not yet" is a change word in _decision_for terms, so it stays out here too.
RESUME_WORDS = ("resume", "go ahead", "go for it", "do it", "continue", "proceed",
                "yes", "yeah", "yep", "ok", "okay", "sure", "approve", "approved",
                "looks good", "perfect", "yes please", "y")

def _is_resume_reply(text):
    """True only when the owner's words say go: a yes word and no change word."""
    t = _norm(text).replace("n't", " not")
    if _has_word(t, CHANGE_WORDS):
        return False
    return _has_word(t, RESUME_WORDS)

def _find_item(items, text):
    """The item whose code the text carries, the single item, or (None, why)."""
    low = _norm(text)
    for it in items:
        code = str(it.get("code") or "")
        if code and _has_word(low, [code.lower()]):
            return it, None
    if len(items) == 1:
        return items[0], None
    if not items:
        return None, "Nothing is waiting on the client, so there is no reply door for this message."
    return None, ("More than one item is waiting (%s); ask the client once which one, then run "
                  "reply with that item's code." % ", ".join(str(i.get("code")) for i in items))

def cmd_reply(args):
    if not args.text.strip():
        print("The reply text is empty.", file=sys.stderr)
        return 2
    channel = args.channel.strip().lower()
    if not CHANNEL_RE.match(channel):
        print("--channel must be a short lowercase name such as telegram, webchat, sms, whatsapp.",
              file=sys.stderr)
        return 2
    smr, problem = _source_ref(args.chat_id, args.source_message_ref, channel)
    if problem:
        print(problem, file=sys.stderr)
        return 2
    listing, _ = list_waiting()
    item, problem = _find_item(listing.get("items") or [], args.text)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    source, code = item.get("source"), str(item.get("code") or "")
    if source == "question":
        return _post_answer(code, args.text, channel, smr, args.json)
    if source == "approval":
        request_id = str(item.get("key") or "").split(":", 1)[-1]
        if not re.match(r"^[A-Za-z0-9_-]{6,128}$", request_id):
            print("The waiting list gave no usable approval id for %s; open %s instead." %
                  (code, item.get("link") or "/approvals"), file=sys.stderr)
            return 9
        return _post_decision(request_id, code, args.text, channel, smr, args.json)
    if source == "blocked":
        return _answer_blocked(item, args.text, args.json)
    print("%s has no reply door here. Send the client to %s to answer it." %
          (code, item.get("link") or "the Command Center"), file=sys.stderr)
    return 9

def _blocked_task_id(item):
    """The card id behind a blocked item: its key, else its link, else nothing."""
    key = str(item.get("key") or "")
    if key.startswith(BLOCKED_KEY_PREFIX):
        candidate = key[len(BLOCKED_KEY_PREFIX):].strip()
        if TASK_ID_RE.match(candidate):
            return candidate
    m = re.search(r"[?&]task=([^&#]+)", str(item.get("link") or ""))
    if m:
        candidate = urllib.parse.unquote(m.group(1)).strip()
        if TASK_ID_RE.match(candidate):
            return candidate
    return ""

def _answer_blocked(item, text, as_json):
    """A card paused waiting on the owner: answer it through the card's own Resume door.

    The Command Center has one blocked-owner answer path and it is the card's own
    resume (attention.ts source 6 builds each `blocked:` item from the card the
    fan-out messaged; POST /api/tasks/<id>/resume is the door the board's Resume
    button calls). One POST, no state written here, no approval decided here: a
    T- item is a paused card, not a money or publishing approval — those carry
    their own kinds and only travel the approval door the Command Center verifies.
    """
    task_id = _blocked_task_id(item)
    code = str(item.get("code") or "")
    if not task_id:
        print("The waiting list gave no usable card id for %s; open %s instead." %
              (code, item.get("link") or "/tasks/all"), file=sys.stderr)
        return 9
    if not _is_resume_reply(text):
        # An explicit no leaves the card paused. "not yet" answers a card that
        # waits on the owner, not one that asks to proceed now.
        print("Left %s paused: the reply does not say to resume it." % code,
              file=sys.stderr)
        return 9
    resume_path = TASK_RESUME_PATH % urllib.parse.quote(task_id, safe="")
    # The owner's words travel in the body so the request itself carries the
    # answer; today's route resumes on the path and ignores an unknown body.
    status, parsed, _ = _request("POST", resume_path,
                                 {"answer": text[:2000], "source": "owner_chat"})
    if status == 200 and isinstance(parsed, dict):
        out = {"success": True, "code": code, "task_id": task_id,
               "resumed": True, "idempotent": bool(parsed.get("idempotent"))}
        print(json.dumps(out) if as_json else
              "Answer recorded for %s. The card is back in the queue." % code)
        return 0
    if _is_route_missing(status, parsed):
        raise CCError(4, NEEDS_UPDATE)
    if status == 409:
        # Two 409s share this status on the resume route. "Only blocked tasks
        # can be resumed" means the card left blocked while the answer landed:
        # the same answer arriving twice, success. The CAS_CONFLICT 409 means
        # the card is STILL blocked and this answer did not land: report that,
        # never success.
        detail = _msg(parsed, "")
        if str((parsed or {}).get("code") or "") == "CAS_CONFLICT" or "only blocked" not in detail.lower():
            raise CCError(6, "The card for %s is still paused and the answer did not land (%s). "
                             "Open %s and try again." %
                          (code, detail or "conflict", item.get("link") or "/tasks/all"))
        print(json.dumps({"success": True, "code": code, "task_id": task_id, "resumed": False})
              if as_json else "Answer recorded for %s. The card was already moving again." % code)
        return 0
    if status == 404:
        raise CCError(5, "No card matches %s any more (%s)." % (code, _msg(parsed, "not found")))
    raise CCError(8, "Command Center returned HTTP %s answering %s: %s" %
                  (status, code, _msg(parsed, "error")))

def _post_decision(request_id, code, text, channel, smr, as_json):
    decision = _decision_for(text)
    body = {"decision": decision, "channel": channel, "source_message_ref": smr,
            "verification_class": "recorded_consent_not_cryptographically_sealed",
            "received_at": _now(), "verbatim_text": text[:2000]}
    note = text.split(":", 1)[1].strip() if ":" in text else text.strip()
    if decision == "changes" and note:
        body["note"] = note[:2000]
    path = APPROVAL_DECISION_PATH % urllib.parse.quote(request_id, safe="")
    status, parsed, _ = _request("POST", path, body)
    if status == 200 and isinstance(parsed, dict):
        print(json.dumps(parsed) if as_json else
              "Reply recorded for %s (%s)." % (code, decision))
        return 0
    if _is_route_missing(status, parsed):
        raise CCError(4, NEEDS_UPDATE)
    if status == 409:
        raise CCError(6, "That approval was already answered (%s)." % _msg(parsed, "conflict"))
    if status == 422:
        raise CCError(7, "The Command Center could not verify that chat message: %s" %
                      _msg(parsed, "message not verified"))
    raise CCError(6, "Command Center returned HTTP %s for the approval reply: %s" %
                  (status, _msg(parsed, "error")))

def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build_parser():
    p = argparse.ArgumentParser(description="Command Center owner questions (read, match, answer).")
    sub = p.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("open", help="list open owner questions")
    o.add_argument("--json", action="store_true")
    m = sub.add_parser("match", help="find which question a client message answers")
    m.add_argument("--text", required=True)
    m.add_argument("--json", action="store_true")
    a = sub.add_parser("answer", help="post the client's reply back")
    a.add_argument("--ref", required=True)
    a.add_argument("--text", required=True)
    a.add_argument("--source-message-ref", required=True)
    a.add_argument("--chat-id", default="", help="the client's chat id for the inbound message")
    a.add_argument("--channel", default="telegram", help="telegram, webchat, sms, ... (kept as sent)")
    a.add_argument("--json", action="store_true")
    w = sub.add_parser("waiting", help="the one waiting-on-you list (E7)")
    w.add_argument("--json", action="store_true")
    r = sub.add_parser("reply", help="the one door: post a client reply to the right Command Center door")
    r.add_argument("--text", required=True, help="the client's words, verbatim")
    r.add_argument("--source-message-ref", required=True)
    r.add_argument("--chat-id", default="", help="the client's chat id for the inbound message")
    r.add_argument("--channel", default="telegram", help="telegram, webchat, sms, ... (kept as sent)")
    r.add_argument("--json", action="store_true")
    return p


def main(argv=None):
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        return {"open": cmd_open, "match": cmd_match, "answer": cmd_answer,
                "waiting": cmd_waiting, "reply": cmd_reply}[args.cmd](args)
    except CCError as e:
        print(e.message, file=sys.stderr)
        return e.code


if __name__ == "__main__":
    sys.exit(main())

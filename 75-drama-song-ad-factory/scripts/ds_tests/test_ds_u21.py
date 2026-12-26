#!/usr/bin/env python3
"""U21: one decision record, shown everywhere at once; the first answer wins. And the run's one
card on the Command Center, with the open question on it.

Free: the fake KIE and fake writer, the mini app's own service and page code run in node on this
computer over the fakes the skill ships, a pretend `openclaw` program and a pretend board that holds
every message to the Command Center's own schema.
Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u21.py
"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
sys.path.insert(0, str(CORE))

import approval_send                                                 # noqa: E402
from engine import decisions, ledger, pauses, planner, progress      # noqa: E402
from engine.testing.fake_kie import FakeClock, FakeKie               # noqa: E402
from engine.testing.fake_writer import FakeWriter                    # noqa: E402
from choice_card.intake_card import channel_send, delivery_outbox    # noqa: E402

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="node is not on this computer")
MUSIC = {"video": "music", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 2, "places": 2, "products": 1, "see": []}
TV = {"video": "tv", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
      "characters": 1, "places": 1, "products": 0, "see": [], "music": False}
ORDER = "r_ab12cd34"

# The mini app's real service on 127.0.0.1, over the fakes it ships. PUT /r2/... stands in for the
# storage a presigned link points at; POST /phone-notice is a phone that said yes to notices.
SERVICE = r'''
import http from "node:http";
import { pathToFileURL } from "node:url";
const at = (p) => import(pathToFileURL(process.argv[2] + "/mini-app/service/" + p).href);
const { handle } = await at("src/index.js");
const { buildKeyRecord } = await at("src/keys.js");
const { memObjects, memR2Bucket, memStore } = await at("test/fakes.mjs");
const [, , , boxKey, linkKey, push] = process.argv;
const store = memStore(), objects = memObjects(), bucket = memR2Bucket(), notices = [];
const client = "c-" + "a".repeat(32), admin = "admin-placeholder-for-tests";
for (const [kind, secret] of [["box", boxKey], ["link", linkKey]]) {
  const rec = await buildKeyRecord({ clientId: client, kind, secret, nowMs: Date.now() });
  await store.kvPut(`key:${rec.fingerprint}`, JSON.stringify(rec));
}
await store.kvPut(`order:${client}:r_ab12cd34`, JSON.stringify({ order_id: "r_ab12cd34", client_id: client, state: "in_production" }));
const env = { DS_ADMIN_KEY: admin, DRAMA_STUDIO: bucket, R2_ACCOUNT_ID: "f".repeat(32),
  R2_ACCESS_KEY_ID: "test-access", R2_SECRET_ACCESS_KEY: "test-secret",
  ...(push === "on" ? { DS_WEB_PUSH_ENABLED: "true", DS_WEB_PUSH_PRIVATE_KEY: "test-private" } : {}) };
const deps = { pushTransport: async ({ payload }) => { notices.push(payload.body); return { status: 201 }; } };
const ask = (method, path, key, body) => handle(new Request("https://studio.example" + path, { method,
  headers: { "content-type": "application/json", "x-ds-key": key || "" }, body: body ? JSON.stringify(body) : undefined }), env, store, objects, deps);
await ask("POST", "/api/studio/push/subscribe", linkKey, { subscription: { endpoint: "https://push.example/1", keys: { p256dh: "a", auth: "b" } } });
http.createServer(async (req, res) => {
  const parts = []; for await (const c of req) parts.push(c);
  const body = Buffer.concat(parts);
  if (req.url.startsWith("/r2/")) {
    await bucket.put(decodeURIComponent(req.url.slice(4)), body, { httpMetadata: { contentType: req.headers["content-type"] } });
    res.end(); return;
  }
  if (req.url === "/notices") { res.end(JSON.stringify(notices)); return; }
  const out = req.url === "/phone-notice"
    ? await ask("POST", "/api/studio/admin/push/send", "", { admin_key: admin, target_client_id: client, payload: JSON.parse(body) })
    : await handle(new Request("https://studio.example" + req.url, { method: req.method, headers: req.headers,
      body: ["GET", "HEAD"].includes(req.method) ? undefined : body }), env, store, objects, deps);
  res.writeHead(out.status, Object.fromEntries(out.headers)); res.end(Buffer.from(await out.arrayBuffer()));
}).listen(0, "127.0.0.1", function () { console.log(this.address().port); });
'''

# The page's real approvals-view.js and service-client.js with a pretend browser. One JSON command a
# line on stdin, one JSON answer a line on stdout. Its long timers run on the test's clock.
PAGE = r'''
import readline from "node:readline";
import { readFileSync } from "node:fs";
import { basename } from "node:path";
import { pathToFileURL } from "node:url";
const [, , skill, base, key] = process.argv;
const later = [], realTimeout = globalThis.setTimeout, realFetch = globalThis.fetch;
let now = 0;
globalThis.setTimeout = (fn, ms, ...a) => {
  if (ms < 1000 || !(new Error().stack || "").includes("approvals-view.js")) return realTimeout(fn, ms, ...a);
  const id = { ms, unref() { return id; }, ref() { return id; }, hasRef: () => false };
  later.push({ at: now + ms, fn, id });
  return id;
};
const realClear = globalThis.clearTimeout;
globalThis.clearTimeout = (id) => { const i = later.findIndex((t) => t.id === id); if (i >= 0) later.splice(i, 1); else realClear(id); };
globalThis.fetch = (u, o) => {
  const s = String(u);
  if (s.startsWith("/")) return realFetch(base + s, o);
  try {
    const url = new URL(s);
    if (url.hostname.endsWith(".r2.cloudflarestorage.com")) {
      const key = "/" + url.pathname.split("/").filter(Boolean).slice(1).join("/");
      return realFetch(base + "/r2" + key, o);
    }
  } catch { /* not a URL: the real fetch answers as it would */ }
  return realFetch(s, o);
};
globalThis.location = { hash: "#k=" + key, origin: base };
const make = (tag) => ({ tagName: tag.toUpperCase(), attrs: {}, children: [], listeners: {}, textContent: "", value: "",
  readyState: 4, decode: async () => {},
  setAttribute(k, v) { this.attrs[k] = String(v); }, removeAttribute(k) { delete this.attrs[k]; }, getAttribute(k) { return this.attrs[k] ?? null; },
  append(...n) { this.children.push(...n.filter(Boolean)); }, replaceChildren(...n) { this.children = n; },
  contains(n) { return this === n || this.children.some((c) => c.contains && c.contains(n)); },
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }, removeEventListener() {} });
const status = make("p"), root = make("div");
globalThis.document = { createElement: make, getElementById: (id) => (id === "status" ? status : null) };
await import(pathToFileURL(skill + "/mini-app/ui/service-client.js").href);
const { renderApprovalsFor } = await import(pathToFileURL(skill + "/mini-app/ui/approvals-view.js").href);
const all = (n = root) => [n, ...n.children.flatMap(all)];
const settle = () => new Promise((r) => realTimeout(r, 60));
await renderApprovalsFor({ order_id: "r_ab12cd34" }, root); await settle();
const look = () => ({ status: status.textContent, cards: root.children.map((c) => ({
  text: all(c).map((n) => n.textContent).filter(Boolean).join("\n"),
  buttons: all(c).filter((n) => n.tagName === "BUTTON").map((b) => ({ label: b.textContent, locked: "disabled" in b.attrs })),
  media: all(c).filter((n) => ["AUDIO", "IMG", "VIDEO"].includes(n.tagName)).map((n) => String(n.attrs.src || "").slice(0, 5)),
  videos: all(c).filter((n) => n.tagName === "VIDEO").map((n) => ({
    src: String(n.attrs.src || "").slice(0, 5), controls: "controls" in n.attrs,
    autoplay: "autoplay" in n.attrs, preload: n.attrs.preload || null,
    label: n.attrs["aria-label"] || null, style: n.attrs.style || null })) })) });
for await (const line of readline.createInterface({ input: process.stdin })) {
  const c = JSON.parse(line);
  if (c.advance) {
    now += c.advance * 1000;
    for (const t of later.filter((x) => x.at <= now)) { later.splice(later.indexOf(t), 1); t.fn(); }
  }
  if (c.photo) {
    const btn = all().find((n) => n.tagName === "BUTTON" && n.textContent.startsWith("Send a photo"));
    const pending = (btn.listeners.click || []).map((f) => f());
    const input = all().find((n) => n.tagName === "INPUT" && n.attrs.type === "file");
    for (let i = 0; i < 100 && !(input.listeners.change || []).length; i++) await new Promise((r) => setTimeout(r, 20));
    const data = readFileSync(c.photo);
    input.files = [new File([data], basename(c.photo))];
    for (const f of input.listeners.change || []) await f();
    await Promise.all(pending);
  }
  if (c.words !== undefined) all().find((n) => n.tagName === "TEXTAREA").value = c.words;
  if (c.tap) for (const f of all().find((n) => n.tagName === "BUTTON" && n.textContent === c.tap).listeners.click) await f();
  if (c.advance ? later.length || c.settle : true) await settle();
  console.log(JSON.stringify(look()));
}
'''

# A pretend `openclaw`: writes down what it was asked to send and gives back a message id.
OPENCLAW = '''import json, sys
log = %r
lines = open(log, encoding="utf-8").read().splitlines()
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
print(json.dumps({"action": sys.argv[2], "messageId": "m%%d" %% (len(lines) + 1)}))
'''


def text(low, high):
    """A string as the Command Center counts it: in JavaScript's characters."""
    return lambda v: isinstance(v, str) and low <= len(v.encode("utf-16-le")) // 2 <= high


def each(**fields):
    return lambda rows: isinstance(rows, list) and all(misfits(row, fields) == [] for row in rows)


def maybe(check):
    return lambda v: v is None or check(v)


def misfits(got, fields, needed=None):
    """The fields that are not in the schema, do not fit it, or are missing (all, or `needed`)."""
    return ["%s: %.80r" % (k, v) for k, v in got.items() if k not in fields or not fields[k](v)] + [
        "no " + k for k in (fields if needed is None else needed) if k not in got]


# The Command Center's own schemas: CreateAdCampaignSchema and UpdateAdCampaignStageSchema in
# src/lib/validation.ts, RunSummarySchema and RunDecisionSchema in src/lib/ad-campaigns.ts, RUN_COLUMNS
# in src/components/kanban/run-columns.ts. The board forgives a summary field it cannot read by not
# showing it; here that is a fault, and so is a field nobody there reads. A requester is left out on
# purpose: with one, the board writes to the client's chat as well.
COLUMNS = ["questions", "story", "sound", "pictures", "video", "editing", "delivered"]
CREATE = {"job_id": text(1, 128), "show_name": text(1, 500), "title_prefix": text(0, 60),
          "workspace": text(0, 200), "department": text(0, 100),
          "contract": lambda v: v == {"kind": "skill75", "version": 1},
          "stages": lambda rows: len(rows) <= 50 and all(misfits(
              r, {"slug": text(1, 64), "title": text(0, 500)}, ["slug"]) == [] for r in rows)}
MOVE = {"stage_slug": text(1, 64), "actor": text(0, 200), "evidence": text(0, 4000),
        "status": ("backlog", "in_progress", "review", "blocked", "done").__contains__,
        "reason": text(0, 2000), "ask": text(0, 500), "blocked_reason": text(1, 20),
        "blocked_on_human": text(1, 20), "asked_in_chat": lambda v: v is True}
SOME, MONEY = text(1, 4000), lambda v: isinstance(v, (int, float)) and v >= 0
SUMMARY = {"run": SOME, "bar": SOME, "next": SOME, "done": lambda v: type(v) is int and v >= 0,
           "total": lambda v: type(v) is int and v >= 0, "steps": each(name=SOME, says=SOME),
           "why": maybe(lambda v: misfits(v, dict.fromkeys(
               ("what_went_wrong", "what_to_do", "back_on_track"), SOME)) == []),
           "spent_usd": maybe(MONEY), "spend_limit_usd": maybe(MONEY),
           "decisions": each(id=text(1, 80), kind=SOME, ask=SOME, recommended=maybe(SOME),
                             answer=maybe(SOME), status=("open", "answered", "closed").__contains__,
                             parts=maybe(lambda v: len(v) == 3 and all(map(SOME, v))),
                             options=lambda v: v != [] and each(label=SOME, note=maybe(SOME))(v))}
LEGAL = {"backlog": ("in_progress", "review", "blocked"), "blocked": ("backlog", "in_progress"),
         "in_progress": ("review", "blocked", "backlog"), "done": ("backlog",),
         "review": ("done", "in_progress", "blocked", "backlog")}


class Board(http.server.ThreadingHTTPServer):
    """The Command Center's doors for a run, the way src/lib/ad-campaigns.ts answers them."""
    daemon_threads = True

    def __init__(self, monkeypatch):
        self.runs, self.log, self.wrong, self.lock = {}, [], [], threading.RLock()
        self.trouble = lambda n, what: None        # n-th request -> a status to say instead, "lost"
        board = self

        class Door(http.server.BaseHTTPRequestHandler):
            def do(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"] or 0)) or "null")
                with board.lock:
                    board.log.append((self.command, self.path, body))
                    n = len(board.log)
                bad = board.trouble(n, self.command)
                with board.lock:
                    code, told = (bad, {"code": "NO"}) if isinstance(bad, int) else board.answer(
                        self.command, self.path, body)
                if bad == "lost":                  # it was done, and the answer never arrives
                    self.connection.close()
                    return
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(told).encode())

            do_GET = do_POST = do_PATCH = do

            def log_message(self, *a):
                pass

            def handle_error(self, *a):
                pass

        super().__init__(("127.0.0.1", 0), Door)
        self.url = "http://127.0.0.1:%d" % self.server_port
        monkeypatch.setenv("CC_WORKSPACE", "ws-test")
        monkeypatch.setenv("CC_BASE_URL", self.url)
        threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True).start()

    def server_bind(self):                         # no name lookups here
        import socketserver
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, *a):                    # the lost answers
        pass

    def answer(self, method, path, body):
        if path == "/api/ad-campaigns":
            return self.create(body)
        door, name, more = path[len("/api/"):].split("/") + [None] * (2 - path.count("/", 5))
        if door == "ad-campaigns":
            run = self.runs.get(name)
            if method == "PATCH":
                return self.move(run, body)
            return (200, {"campaign": {}, "cards": run["cards"], "card_questions": run["pressed"]}
                    ) if run else (404, {"error": "ad campaign not found"})
        files = next(r for r in self.runs.values() if r["cards"][0]["id"] == name)["files"]
        if method == "GET":
            return 200, files
        if not Path(body["path"]).exists():
            return 422, {"error": "File does not exist"}
        files.append(body)
        return 201, body

    def create(self, body):
        self.wrong += misfits(body, CREATE, ["job_id", "show_name"])
        run, slugs = self.runs.get(body["job_id"]), [s["slug"] for s in body["stages"]]
        if run is None:                            # the seven columns are one card, all else one each
            self.runs[body["job_id"]] = run = {"pressed": [], "files": [], "summary": None, "cards": [
                {"id": "t%d-%s" % (len(self.runs), slug), "stage_slug": slug, "status": "backlog",
                 "title": "%s \u2014 %s" % (body["title_prefix"], body["show_name"])} for slug in (
                    COLUMNS[:1] if sorted(slugs) == sorted(COLUMNS) else ["epic"] + slugs)]}
            return 201, {"created": True, "parent_id": run["cards"][0]["id"], "stages": []}
        return 200, {"created": False, "parent_id": run["cards"][0]["id"], "stages": []}

    def move(self, run, body):
        self.wrong += misfits(body, MOVE, ["stage_slug", "status"])
        slug, status = body["stage_slug"], body["status"]
        one = run and len(run["cards"]) == 1 and slug in COLUMNS and run["cards"][0]
        card = one or next((c for c in run["cards"] if c["stage_slug"] == slug), None) if run else None
        if not card:
            return 404, {"code": "CARD_NOT_FOUND"}
        if one and status == "blocked":
            return 400, {"code": "RUN_CARD_NOT_PARKED"}
        if one and status == "done" and slug != COLUMNS[-1]:
            return 400, {"code": "RUN_NOT_DELIVERED"}
        if one and COLUMNS.index(slug) < COLUMNS.index(card["stage_slug"]):
            return 200, {"task": card}
        if one and card["status"] == "done" != status:
            card["status"] = "backlog"
        if status != card["status"] and status not in LEGAL[card["status"]]:
            return 409, {"code": "ILLEGAL_TRANSITION"}
        if status in ("review", "done") and not run["files"]:
            return 422, {"code": "PRECONDITION_EVIDENCE"}
        card.update(stage_slug=slug, status=status)
        if one:
            run["summary"] = json.loads(body["evidence"])
            self.wrong += misfits(run["summary"], SUMMARY)
        return 200, {"task": card}

    # what a person sees and does there

    def card(self, run="r1"):
        """The run's one card. More than one is a fault."""
        cards = self.runs[run]["cards"] if run in self.runs else []
        assert len(cards) == 1, "%d cards for one run" % len(cards)
        return cards[0]

    def question(self, name, run="r1"):
        summary = (self.runs.get(run) or {}).get("summary") or {"decisions": []}
        return next((d for d in summary["decisions"] if d["id"] == name), None)

    def closing(self, name, run="r1"):
        """What the card says of a question once it is over; None while its buttons are there."""
        d, (card, *_) = self.question(name, run), self.runs[run]["cards"]
        if d["status"] != "open":
            return "Answered: %s." % d["answer"] if d["status"] == "answered" else "taken care of"
        pressed = [p["answer"] for p in self.runs[run]["pressed"] if p["decision_id"] == name]
        return "Answered: %s." % next((o["label"] for o in d["options"] if pressed[0].startswith(
            o["label"] + ": ")), pressed[0]) if pressed else (
                "taken care of" if card["status"] == "done" else None)

    def click(self, name, label, words=None, run="r1"):
        """A press on a button of the card: POST /api/ad-campaigns/<run>/decision."""
        with self.lock:
            d = self.question(name, run)
            if not d:
                return 404, "Nothing is waiting for an answer there."
            if self.closing(name, run):
                return 409, "This was already answered. " + self.closing(name, run)
            assert label in [o["label"] for o in d["options"]]
            self.runs[run]["pressed"].insert(0, {
                "card_id": self.runs[run]["cards"][0]["id"], "decision_id": name,
                "question": d["ask"], "answer": "%s: %s" % (label, words) if words else label,
                "answer_source": "board", "answered_at": "2026-01-01T00:00:00.000Z"})
            return 200, "Thank you. " + self.closing(name, run)


def card_turn(run):
    """The card's part of the engine's turn, and the call it started has come back."""
    progress._keep_card(run)
    progress._cards[str(run.folder)]["last"].join(60)


@pytest.fixture
def board(root, monkeypatch):
    """A scratch run root and a board that finds nothing wrong with what it is sent."""
    made = Board(monkeypatch)
    yield made
    made.shutdown()
    made.server_close()
    assert made.wrong == []


class Studio:
    """One run with every place connected, on a clock the test moves."""

    def __init__(self, tmp, monkeypatch, order=None, push="off"):
        self.tmp, self.clock, self.procs = tmp, FakeClock(time.time()), []
        monkeypatch.setenv("OPENCLAW_HOME", str(tmp / "openclaw"))
        self.board = Board(monkeypatch)
        self.log = tmp / "sent.jsonl"
        self.log.write_text("")
        (tmp / "bin").mkdir()
        (tmp / "bin" / "openclaw.py").write_text(OPENCLAW % str(self.log))
        (tmp / "bin" / "openclaw").write_text("#!/bin/sh\nexec '%s' '%s' \"$@\"\n" % (
            sys.executable, tmp / "bin" / "openclaw.py"))
        (tmp / "bin" / "openclaw").chmod(0o755)
        monkeypatch.setenv("PATH", "%s%s%s" % (tmp / "bin", os.pathsep, os.environ["PATH"]))
        box, link = "b" * 64, "c" * 64
        monkeypatch.setenv("DS_KEY", box)
        self.url = "http://127.0.0.1:%s" % self.node("service.mjs", SERVICE, SKILL, box, link,
                                                     push).stdout.readline().strip()
        self.dir = tmp / "openclaw" / "drama-runs" / "r1"
        self.run = planner.plan(self.dir, order or dict(MUSIC, see=["script", "sound", "pictures"]),
                                clock=self.clock.time)
        (self.dir / "control").mkdir()
        (self.dir / "control" / "studio-order.json").write_text(json.dumps(
            {"order_id": ORDER, "base_url": self.url}))
        self.chat("telegram")
        channel_send._bridge_publish()
        import approvals_bridge
        put = approvals_bridge._put_file
        monkeypatch.setattr(approvals_bridge, "_put_file", lambda url, *a, **k: put(
            self.url + "/r2/" + url.split("?")[0].split("/", 4)[4], *a, **k))
        self.page = self.node("page.mjs", PAGE, SKILL, self.url, link)

    def node(self, name, text, *args):
        (self.tmp / name).write_text(text, encoding="utf-8")
        proc = subprocess.Popen([NODE, str(self.tmp / name)] + [str(a) for a in args], text=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.procs.append(proc)
        return proc

    def close(self):
        self.board.shutdown()
        self.board.server_close()
        for proc in self.procs:
            proc.kill()
            proc.wait(20)
            proc.stdin.close()
            proc.stdout.close()

    def chat(self, channel):
        (self.dir / "control" / "origin.json").unlink(missing_ok=True)
        delivery_outbox.save_origin(str(self.dir), {"channel": channel, "conversation_id": "1001",
                                                    "account_id": "main"})

    def on_page(self, **command):
        self.page.stdin.write(json.dumps(command) + "\n")
        self.page.stdin.flush()
        return json.loads(self.page.stdout.readline())

    def sent(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()]

    def songs(self):
        files = []
        for n in (1, 2, 3):
            files.append(self.tmp / ("take %d.mp3" % n))
            files[-1].write_bytes(b"ID3 song %d" % n)
        return decisions.ask(self.run, "song-choice", options=[
            {"label": "Song 1", "score": 0.9},
            {"label": "Song 2", "score": 0.4, "note": "the opening is sung, not spoken."},
            {"label": "Song 3", "score": 0.7}],
            show=[{"file": str(f), "label": "Song %d" % n} for n, f in enumerate(files, 1)])

    def turn(self):
        """One turn of the engine, and every call it started has come back."""
        turn(self.run)
        card_turn(self.run)
        turn(self.run)

    def places(self):
        """What each place shows about the newest question: "open", "answered" or nothing."""
        d = list(self.run.decisions.values())[-1]
        cards = [c for c in self.seen["cards"] if d["ask"] in c["text"]]
        chat = [a for a in self.sent() if any(d["ask"] in x for x in a)]
        box = decisions.question_box(self.dir, clock=self.clock.time)
        board = self.board.question(d["id"], ORDER)
        return {
            "mini app": None if not cards else "open" if cards[0]["buttons"] else
                        "answered" if "Answered: " in cards[0]["text"] else "unclear",
            "chat": None if not chat else "answered" if any(
                "Answered: " in x for x in chat[-1]) else "open",
            "question box": "open" if d["id"] in [c["id"] for c in box["ask"]] else
                            "answered" if d["answer"] else None,
            "board": board and ("answered" if self.board.closing(d["id"], ORDER) else "open")}

    def until(self, wanted, **every):
        """Seconds on the clock until every place shows `wanted` (more than 60 means never)."""
        every = dict({"mini app": wanted, "chat": wanted, "question box": wanted, "board": wanted},
                     **every)
        for seconds in range(0, 62):
            self.turn()
            self.seen = self.on_page(advance=1 if seconds else 0.001, settle=True)
            if self.places() == every:
                return seconds
            self.clock.sleep(1)
        return 999


@pytest.fixture
def studio(tmp_path, monkeypatch):
    made = []

    def start(**kw):
        made.append(Studio(tmp_path, monkeypatch, **kw))
        return made[-1]

    yield start
    for s in made:
        s.close()
        assert s.board.wrong == []


@pytest.fixture
def root(tmp_path, monkeypatch):
    """A scratch run root with a chat that only writes down what it would send."""
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    monkeypatch.setenv("CC_WORKSPACE", "")
    sent = []
    monkeypatch.setattr(channel_send, "_run_send", lambda argv: sent.append(argv) or {
        "ok": True, "message_id": "m%d" % len(sent)})
    return tmp_path / "openclaw" / "drama-runs", sent


# ── R-DEC-1, R-DEC-2, T04-14: everywhere within 30 seconds, and the first answer wins ───────────

def give(s, place, option):
    """Answer from one place, the way that place does it."""
    if place == "chat":                             # a tap reaches the agent as the button's value
        argv = [a for a in s.sent() if "--presentation" in a][-1]
        buttons = json.loads(argv[argv.index("--presentation") + 1])
        value = next(b["action"]["value"] for b in buttons["blocks"][0]["buttons"]
                     if b["label"].startswith(option))
        return decisions.hand_in("callback_data: " + value, "Telegram")
    if place == "question box":
        return decisions.hand_in(option, "question box", str(s.dir), "song-choice")
    if place == "mini app":
        s.seen = s.on_page(tap=next(b["label"] for c in s.seen["cards"] for b in c["buttons"]
                                    if b["label"].startswith(option)))
        return {"saved": "You picked" in s.seen["status"], "say": s.seen["status"]}
    return s.board.click("song-choice", option, run=ORDER)


@needs_node
@pytest.mark.parametrize("place", ["chat", "mini app", "question box", "board"])
def test_t04_14_one_question_in_every_place_and_the_first_answer_wins(studio, place):
    s = studio()
    decisions.question_box(s.dir, typed=True, clock=s.clock.time)          # at the keyboard
    s.songs()
    assert s.until("open") <= 30, s.places()

    # the same question, with the songs in it, in each place's own way
    card = s.seen["cards"][0]
    assert [b["label"] for b in card["buttons"]] == [
        "Song 1 (recommended)", "Song 2", "Song 3", "Change it"]
    assert not any(b["locked"] for b in card["buttons"]) and card["media"] == ["blob:"] * 3
    assert "Song 2: the opening is sung, not spoken." in card["text"]
    chat, = s.sent()
    assert chat[:4] == ["message", "send", "--channel", "telegram"] and chat[5] == "1001"
    assert [Path(chat[i + 1]).name for i, x in enumerate(chat) if x == "--media"] == [
        "take 1.mp3", "take 2.mp3", "take 3.mp3"]                          # songs as audio
    assert "Three songs for your video. Which one?\nSong 2: the opening" in chat[chat.index("--message") + 1]
    box, = decisions.question_box(s.dir, clock=s.clock.time)["ask"]
    assert [o["label"] for o in box["question"]["options"]] == [b["label"] for b in card["buttons"]]
    assert box["question"]["options"][1]["description"] == "the opening is sung, not spoken."
    assert [a["label"] for a in box["above"]] == ["Song 1", "Song 2", "Song 3"]
    question = s.board.question("song-choice", ORDER)
    assert question["ask"] == "Three songs for your video. Which one?"
    assert [o["label"] for o in question["options"]] == ["Song 1", "Song 2", "Song 3", "Change it"]
    assert question["options"][1]["note"] == "the opening is sung, not spoken."
    assert question["recommended"] == "Song 1" and s.board.card(ORDER)["status"] == "in_progress"

    give(s, place, "Song 2")
    assert s.until("answered") <= 30, s.places()
    d = s.run.decisions["song-choice"]
    assert (d["status"], d["answer"]) == ("answered", "Song 2")
    assert d["answered_by"] == {"chat": "Telegram", "board": "Command Center"}.get(place, place)
    assert decisions.picked(s.run, "song-choice")["label"] == "Song 2"
    assert "Answered: Song 2." in s.seen["cards"][-1]["text"]
    if place != "chat":
        assert s.sent()[-1][:4] == ["message", "edit", "--message-id", "m1"]   # the buttons go
    record = json.loads((s.dir / "decisions" / "song-choice.json").read_text())
    assert record["answer"] == "Song 2" and record["reminders"] == 0

    # a second answer is refused, wherever it comes from, and changes nothing
    s.turn()
    before = (s.dir / "ledger.jsonl").read_bytes()
    told = decisions.hand_in("the first one", "Telegram", str(s.dir), "song-choice")
    assert told == {"saved": False, "say": "This was already answered. Answered: Song 2."}
    assert s.board.click("song-choice", "Song 3", run=ORDER) == (
        409, "This was already answered. Answered: Song 2.")
    s.clock.sleep(60)
    s.turn()
    assert (s.dir / "ledger.jsonl").read_bytes() == before
    s.board.card(ORDER)                            # and all of it on one card


@needs_node
def test_the_page_refuses_a_late_tap_and_a_slow_engine_is_caught(studio, monkeypatch):
    s = studio()
    s.songs()
    s.until("open", **{"question box": None})
    # the chat answers; the page still has its buttons for a moment, and a tap there does not count
    give(s, "chat", "Song 3")
    s.turn()
    seen = s.on_page(tap="Song 2")
    assert "This was already answered" in seen["status"]
    assert not seen["cards"][0]["buttons"] and "Answered: Song 3." in seen["cards"][0]["text"]
    assert s.run.decisions["song-choice"]["answer"] == "Song 3"

    # the 30 second check can fail: an engine that looks only once a minute is too late
    monkeypatch.setattr(decisions, "LOOK_EVERY_S", 60)
    monkeypatch.setattr(decisions, "_calls", {})
    s2_card = decisions.ask(s.run, "money-01", kind="money",
                            ask="This needs about $4 more than your limit. OK?")
    assert s2_card["recommended"] is None
    s.until("open", **{"question box": None})
    s.seen = s.on_page(tap="Yes")
    assert s.until("answered", **{"mini app": "answered"}) > 30


@needs_node
def test_a_card_with_a_video_shows_it_on_the_page_and_still_answers(studio):
    """U49 ADV-1, through the shipped service and page: the quick-test card and the delivery
    card (the two cards that carry a video in `show`) play it in the page and answer."""
    s = studio()
    video = s.tmp / "joined.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"v" * 64)

    decisions.ask(s.run, "quick-test", show=[{"label": "Your quick test", "file": str(video)}])
    assert s.until("open", **{"question box": None}) <= 30, s.places()
    card = [c for c in s.seen["cards"] if "Here is your quick test" in c["text"]][0]
    assert card["videos"] == [{"src": "blob:", "controls": True, "autoplay": False,
                               "preload": "metadata", "label": "Your quick test",
                               "style": "max-width:100%"}], card["videos"]
    assert card["text"].index("Your quick test") < card["text"].index("Yes (recommended)")
    assert not any(b["locked"] for b in card["buttons"])
    s.seen = s.on_page(tap="Yes (recommended)")
    assert s.until("answered") <= 30, s.places()
    assert s.run.decisions["quick-test"]["answer"] == "Yes"

    decisions.ask(s.run, "delivery", show=[{"label": "The video", "file": str(video)}])
    delivery_ask = s.run.decisions["delivery"]["ask"]
    assert s.until("open", **{"question box": None}) <= 30, s.places()
    card = [c for c in s.seen["cards"] if delivery_ask in c["text"]][0]
    assert card["videos"][0]["label"] == "The video" and card["videos"][0]["src"] == "blob:"
    s.seen = s.on_page(tap="No, it is great (recommended)")
    assert s.until("answered") <= 30, s.places()
    assert s.run.decisions["delivery"]["answer"] == "No, it is great"


def test_r_dec_2_of_many_programs_at_the_same_moment_one_gets_in(root):
    folder, _ = root
    run = planner.plan(folder / "r1", dict(MUSIC, see=["sound"]))
    decisions.ask(run, "song-choice", options=["Song 1", "Song 2", "Song 3"])
    script = ("import sys; sys.path.insert(0, sys.argv[1])\n"
              "from engine import decisions\n"
              "print(int(decisions.answer(sys.argv[2], 'song-choice', sys.argv[3], 'p' + "
              "sys.argv[3])['saved']))")
    door = SKILL / "mini-app" / "approvals" / "approvals.mjs"
    js = ("const A = await import(process.argv[1]);"
          "const r = A.recordAnswer(A.decisionStore(process.argv[2]), {clientId: 'c1', itemId: "
          "'song-choice', version: 1, answer: 'Song ' + process.argv[3], actor: 'p' + "
          "process.argv[3]}); console.log(r.ok ? 1 : 0)")
    procs = []
    for n in (1, 2, 3) * 3:
        procs.append(subprocess.Popen([sys.executable, "-c", script, str(CORE), str(run.folder),
                                       str(n)], stdout=subprocess.PIPE, text=True))
        if NODE:
            procs.append(subprocess.Popen([NODE, "--input-type=module", "-e", js, door.as_uri(),
                                           str(run.folder), str(n)], stdout=subprocess.PIPE,
                                          text=True))
    won = [int(p.communicate(timeout=120)[0]) for p in procs]
    assert sum(won) == 1, won
    rec = decisions.read(run.folder, "song-choice")
    assert rec["status"] == "answered" and rec["answered_by"] == "p" + rec["answer"][-1]
    decisions.work(run)
    assert run.decisions["song-choice"]["answer"] == rec["answer"]         # and the engine has it


def test_r_dec_2_an_answer_that_comes_between_the_look_and_the_write_is_the_first(root, monkeypatch):
    run = planner.plan(root[0] / "r1", dict(MUSIC, see=["sound"]))
    decisions.ask(run, "song-choice", options=SONGS)
    write = decisions._first

    def slow(path, line):                           # the chat has seen the question open, and is late
        monkeypatch.setattr(decisions, "_first", write)
        assert decisions.answer(run.folder, "song-choice", "Song 1", "Command Center")["saved"]
        return write(path, line)

    monkeypatch.setattr(decisions, "_first", slow)
    assert decisions.answer(run.folder, "song-choice", "Song 2", "Telegram") == {
        "saved": False, "say": "This was already answered. Answered: Song 1."}
    decisions.work(run)
    assert run.decisions["song-choice"]["answered_by"] == "Command Center"


@needs_node
def test_the_mini_apps_approvals_layer_sits_on_the_same_record(root):
    folder, _ = root
    run = planner.plan(folder / "r1", dict(MUSIC, see=["script"]))
    decisions.ask(run, "script-ok", show=[{"item": "lyrics-01"}])
    js = r'''
const A = await import(process.argv[1]);
const store = A.decisionStore(process.argv[2]);
const say = (answer, s = store) => { try { const r = A.recordAnswer(s, {clientId: "c1", itemId: "script-ok",
  version: 1, answer, actor: "Command Center"}); return r.ok ? "saved" : r.code; } catch (e) { return e.code; } };
const out = [A.registerItem(store, {clientId: "c1", itemId: "script-ok", version: 1}).created,
  A.isApproved(store, {clientId: "c1", itemId: "script-ok", version: 1}),
  store.get("approval:c1:../../x:1"), say("Song 9"), say("Change it")];
// another program answers between this one's look and its write
const slow = {...store, put: (k, v) => { A.recordAnswer(store, {clientId: "c1", itemId: "script-ok",
  version: 1, answer: "Change it: a happier end", actor: "Telegram"}); return store.put(k, v); }};
out.push(say("Good to go", slow), say("Good to go"), store.get("approval:c1:script-ok:1").answer.answer);
try { store.put("approval:c1:new-one:1", {}); } catch (e) { out.push(e.code); }
console.log(JSON.stringify(out));
'''
    got = subprocess.run([NODE, "--input-type=module", "-e", js,
                          (SKILL / "mini-app" / "approvals" / "approvals.mjs").as_uri(),
                          str(run.folder)], capture_output=True, text=True, timeout=60)
    assert json.loads(got.stdout) == [
        False, False, None, "APPROVAL_BAD_INPUT", "APPROVAL_BAD_INPUT", "APPROVAL_ANSWER_TAKEN",
        "APPROVAL_ANSWER_TAKEN", "Change it", "APPROVAL_BAD_INPUT"], got.stderr
    rec = decisions.read(run.folder, "script-ok")
    assert (rec["answer"], rec["change_words"], rec["answered_by"]) == (
        "Change it", "a happier end", "Telegram")


def test_a_chat_without_buttons_gets_numbers_and_no_chat_gets_nothing(root):
    folder, sent = root
    run = planner.plan(folder / "r1", dict(MUSIC, see=["sound"]), clock=FakeClock().time)
    (run.folder / "control").mkdir()
    delivery_outbox.save_origin(str(run.folder), {"channel": "whatsapp", "conversation_id": "1"})
    decisions.ask(run, "song-choice", options=["Song 1", "Song 2", "Song 3"])
    turn(run)
    assert "--presentation" not in sent[0]
    assert sent[0][sent[0].index("--message") + 1].endswith(
        "1. Song 1 (recommended)\n2. Song 2\n3. Song 3\n4. Change it\nReply 1, 2, 3 or 4.")
    assert decisions.hand_in("2", "WhatsApp", str(run.folder))["saved"]
    turn(run)
    assert len(sent) == 1                           # answered here: no second message is needed
    assert decisions.hand_in("2", "WhatsApp", str(run.folder))["say"] == (
        "Nothing is waiting for an answer.")

    other = planner.plan(folder / "r2", dict(MUSIC, see=["sound"]), clock=FakeClock().time)
    decisions.ask(other, "song-choice", options=["Song 1", "Song 2"])
    assert not decisions.told(other, "song-choice")
    turn(other)
    assert len(sent) == 1 and decisions.told(other, "song-choice")


def turn(run):
    decisions.work(run)
    for call in list(decisions._calls.values()):
        if "thread" in call:
            call["thread"].join(60)
    decisions.work(run)


# ── R-DEC-3, T04-15: only four things ever stop and ask ─────────────────────────────────────────

def post(url, body):
    with urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode()),
                                timeout=30) as got:
        return json.loads(got.read())


def worker(kie, writer=None, made=None):
    """The other engine parts, small: send ready paid items, land them, make a failed one again."""
    def work(run):
        busy = False
        for name, item in list(run.items.items()):
            kind, status = item["kind"], item["status"]
            if kind in ledger.KIE_KINDS and status == "ready":
                run.send(name, lambda n=name: (post(kie.url + "/api/v1/jobs/createTask", {
                    "model": "m", "input": {"item": n}}).get("data") or {}).get("taskId"))
                busy = True
            elif kind in ledger.KIE_KINDS and status == "sent":
                with urllib.request.urlopen(kie.url + "/api/v1/jobs/recordInfo?taskId="
                                            + item["jobs"][-1]["task_id"], timeout=30) as got:
                    state = json.loads(got.read())["data"]["state"]
                if state == "success":
                    run.land(name, file="/made/" + name)
                elif state == "fail":
                    run.move(name, "retry", "ready", note="made again another way")
                busy = True
            elif kind == "text" and status == "todo" and run.can_start(item):
                run.move(name, "writing")
                text = "words for " + name
                if writer:
                    text = post(writer.url + "/v1/chat/completions", {"model": "w", "messages": [
                        {"role": "user", "content": "%s: %s" % (name, item["note"])}]})[
                            "choices"][0]["message"]["content"]
                file = run.folder / (name + ".txt")
                file.write_text(text, encoding="utf-8")
                run.land(name, file=file)
                busy = True
            elif status == "ready":
                run.land(name)
                busy = True
        return busy
    return work


def asker(name, ready, **card):
    """The part of the engine that opens one question when the items it is about are done."""
    def work(run):
        if name not in run.decisions and all(run.items[i]["status"] == "done" for i in ready):
            decisions.ask(run, name, **{k: v(run) if callable(v) else v for k, v in card.items()})
        return False
    return work


TAKES = ["check-take-01", "check-take-02", "check-take-03"]


def songs(*scores):
    return [{"label": "Song %d" % n, "score": score, "item": "song-%02d" % ((n + 1) // 2)}
            for n, score in enumerate(scores, 1)]


def engine(run, monkeypatch, parts, when_quiet=lambda: None, clock=time.time):
    """Run the real engine; `when_quiet` is the client, looked at whenever the engine rests a beat."""
    monkeypatch.setattr(ledger, "_workers", lambda: [decisions.work] + parts)
    turns = []

    def sleep(_):
        turns.append(1)
        assert len(turns) < 5000, "the run never came to an end"
        time.sleep(0.002)
        when_quiet()

    ledger.engine(clock=clock, sleep=sleep)
    return ledger.Ledger(run.folder)


def questions(folder, sent):
    return len(list(Path(folder, "decisions").glob("*.json"))) + len(sent)


def test_t04_15_five_failed_jobs_and_not_one_question(root, monkeypatch):
    folder, sent = root
    run = planner.plan(folder / "r1", TV)
    (run.folder / "control").mkdir()
    delivery_outbox.save_origin(str(run.folder), {"channel": "telegram", "conversation_id": "1"})
    with FakeKie() as kie:
        for name in ("face-01", "body-01", "place-01", "clip-01", "clip-02"):
            kie.on('"item": "%s"' % name, fail=True, times=1)
        run = engine(run, monkeypatch, [worker(kie)])
        assert sum(j.get("fail", False) for j in kie.jobs.values()) == 5
    assert run.finished() and sum(i["tries"] for i in run.items.values()) == 5
    assert questions(run.folder, sent) == 0

    # the count can fail: technical trouble may not ask at all, and a real question is counted
    with pytest.raises(ValueError, match="only approval, money, problem, quick-test, delivery"):
        decisions.ask(run, "clip-failed", kind="technical", ask="A clip failed. Try again?",
                      options=["Yes", "No"])
    assert questions(run.folder, sent) == 0
    decisions.ask(run, "no-credits", kind="problem", options=["Show me how", "I added credits"],
                  parts=["The video maker account is out of credits.", "Add credits to your KIE "
                         "account.", "We check every 5 minutes. Nothing is lost."])
    turn(run)
    assert questions(run.folder, sent) == 2
    assert sent[0][sent[0].index("--message") + 1] == (
        "What went wrong: The video maker account is out of credits.\nWhat to do: Add credits to "
        "your KIE account.\nGetting back on track: We check every 5 minutes. Nothing is lost.")
    decisions.close(run, "no-credits")              # the credits came back by themselves
    turn(run)
    assert "This is taken care of. Nothing is needed from you." in sent[1][-1]
    assert decisions.answer(run.folder, "no-credits", "1", "Telegram")["saved"] is False


@pytest.mark.parametrize("card, why", [
    (dict(name="x", kind="problem", parts=["Broken.", "", "Safe."], options=["A", "B"]), "what to do"),
    (dict(name="x", kind="approval", ask="Good?", options=["A", "B"]), "step of question 15"),
    (dict(name="x", kind="money", ask="OK?", recommended="Yes"), "no recommended"),
    (dict(name="x", kind="money", ask="word " * 26), "25 words"),
    (dict(name="x", kind="money", ask="OK?", options=["Yes"]), "2 to 4"),
    (dict(name="x", kind="money", ask="OK?", options=["Yes", "No " * 13]), "12 words"),
    (dict(name="x", kind="money", ask="KIE_RATE_LIMITED. OK?"), "code names"),
    (dict(name="x", kind="money", ask="See /tmp/a/b.json. OK?"), "file path"),
    (dict(name="../x", kind="money", ask="OK?"), "small letters"),
])
def test_a_card_that_breaks_a_rule_is_never_shown(root, card, why):
    run = planner.plan(root[0] / "r1", TV)
    with pytest.raises(ValueError, match=why):
        decisions.ask(run, **card)
    assert not run.decisions and not (run.folder / "decisions").exists()


# ── R-DEC-4, T04-16: work does not wait when it does not have to ────────────────────────────────

def pictures_sent_while_choosing(folder, name, monkeypatch, order):
    """Run to the open song question, count the picture jobs, then pick a song."""
    run, seen = planner.plan(folder / name, order), {}

    def client():
        now = json.loads((run.folder / "STATE.json").read_text(encoding="utf-8"))
        if now["decisions"] and now["decisions"][0]["status"] == "open" and "at" not in seen:
            if not any(i["status"] in ("ready", "sending", "sent", "landed", "checked", "writing")
                       for i in now["items"]):
                seen.update(at=now, sent=[j["input"]["item"] for j in kie.sends])
                assert decisions.hand_in("the second one", "Telegram", str(run.folder))["saved"]

    with FakeKie() as kie:
        done = engine(run, monkeypatch, [worker(kie), asker(
            "song-choice", TAKES, options=songs(0.9, 0.5, 0.2))], client)
        assert done.finished() and decisions.picked(done, "song-choice")["item"] == "song-01"
    return seen


def test_t04_16_the_pictures_are_made_while_the_client_picks_a_song(root, monkeypatch):
    order = dict(MUSIC, see=["sound"])
    seen = pictures_sent_while_choosing(root[0], "r1", monkeypatch, order)
    pictures = [i["id"] for i in seen["at"]["items"] if i["kind"] == "picture"]
    assert len(pictures) == 8 and set(pictures) <= set(seen["sent"])
    assert not {"voice-split", "clip-01", "clip-02"} & set(seen["sent"])    # those need the song
    assert seen["at"]["next"].startswith("We are waiting for your answer: Three songs")

    # a plan where the pictures wait for the song makes this check go red
    real = planner.items
    monkeypatch.setattr(planner, "items", lambda o: [
        dict(i, waits_for=i["waits_for"] + ["song-choice"]) if i["kind"] == "picture" else i
        for i in real(o)])
    slow = pictures_sent_while_choosing(root[0], "r2", monkeypatch, order)
    assert not set(pictures) & set(slow["sent"])


# ── T04-20: question 15 says "nothing" ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("see, cards, used", [((), 0, "Song 2"), (("sound",), 1, "Song 1")])
def test_t04_20_a_step_the_client_does_not_want_to_see(root, monkeypatch, see, cards, used):
    folder, sent = root
    run = planner.plan(folder / "r1", dict(MUSIC, see=list(see)))
    (run.folder / "control").mkdir()
    delivery_outbox.save_origin(str(run.folder), {"channel": "telegram", "conversation_id": "1"})

    def client():
        if sent:                                    # only a client who sees a card can answer it
            decisions.hand_in("song 1", "Telegram", str(run.folder))

    with FakeKie() as kie:
        run = engine(run, monkeypatch, [worker(kie), asker(
            "song-choice", TAKES, options=songs(0.6, 0.8, 0.8))], client)   # a tie: first to land
        assert kie.accepted('"item": "voice-split"') == 1
    assert run.finished()
    assert sum("Three songs" in " ".join(argv) and argv[2] == "send" for argv in sent) == cards
    d = run.decisions["song-choice"]
    assert (d["answer"], d["answered_by"]) == (used, "Telegram" if cards else "question 15")


# ── T04-19: plain words, and "Change it" ────────────────────────────────────────────────────────

def test_t04_19_change_it_rewrites_only_the_script_and_the_card_comes_back(root, monkeypatch):
    folder, sent = root
    run, told = planner.plan(folder / "r1", dict(MUSIC, see=["script"])), {}
    (run.folder / "control").mkdir()
    delivery_outbox.save_origin(str(run.folder), {"channel": "telegram", "conversation_id": "1"})

    def client():
        cards = [a for a in sent if a[2] == "send"]
        if len(cards) == 1 and "first" not in told:
            told["first"] = len(writer.calls), len(kie.sends)
            told["say"] = decisions.hand_in("Change it: make the ending happier", "Telegram",
                                            str(run.folder))["say"]
        if len(cards) == 2 and "second" not in told:
            told["second"] = [c["body"]["messages"][0]["content"] for c in
                              writer.calls[told["first"][0]:]]
            told["songs"] = kie.accepted('"item": "song-')
            assert decisions.hand_in("go ahead", "Telegram", str(run.folder))["saved"]

    with FakeKie() as kie, FakeWriter() as writer:
        made = [asker("script-ok", ["check-lyrics-%02d" % n for n in (1, 2, 3)], show=lambda r: [
            {"item": "lyrics-01", "file": r.items["lyrics-01"]["file"]}]),
            asker("song-choice", TAKES, options=songs(0.9, 0.5, 0.2))]
        run = engine(run, monkeypatch, [worker(kie, writer)] + made, client)
        assert run.finished() and kie.accepted('"item": "song-') == 2
    assert told["say"] == "Thank you. Answered: Change it. We will show it to you again."
    again = [c for c in told["second"] if "make the ending happier" in c]
    assert len(again) == 1 and again[0].startswith("lyrics-01-v2: ")
    assert not [c for c in told["second"] if c.startswith(("bible", "lyrics-02", "reference"))]
    assert told["songs"] == 0                       # no song was made from words nobody approved
    first, second = [a[a.index("--message") + 1] for a in sent if a[2] == "send"]
    assert "Here is the story and the words. Good to go?" in first and "lyrics-01:" in first
    assert second.startswith("Here it is again, with your change.\nHere is the story")
    assert "lyrics-01-v2:" in second
    assert run.items["song-01"]["waits_for"] == ["lyrics-01-v2", "lyrics-02", "lyrics-03",
                                                 "script-ok-2"]
    assert decisions.picked(run, "script-ok")["label"] == "Good to go"
    assert run.decisions["script-ok"]["change_words"] == "make the ending happier"


def test_a_change_to_one_picture_makes_that_one_and_what_is_made_from_it(root):
    run = planner.plan(root[0] / "r1", dict(MUSIC, see=["pictures"]), clock=FakeClock().time)
    names = ["face-01", "face-02", "place-01"]
    decisions.ask(run, "pictures-ok", show=[{"item": n, "file": "/made/%s.png" % n} for n in names])
    before = set(run.items)
    answered = decisions.answer(run.folder, "pictures-ok", "change it, picture 2: red hair", "mini app")
    assert answered["saved"]
    decisions.work(run)
    assert set(run.items) - before == {n + "-v2" for n in (
        "prompt-face-02", "check-prompt-face-02", "face-02", "check-face-02", "body-02",
        "check-body-02")}
    assert run.items["prompt-face-02-v2"]["change_words"] == "picture 2: red hair"
    assert run.items["body-02-v2"]["waits_for"] == ["prompt-body-02", "face-02-v2"]
    waits = run.items["clip-01"]["waits_for"]
    assert {"face-01", "face-02-v2", "body-02-v2", "pictures-ok-2"} <= set(waits)
    assert not {"face-02", "pictures-ok"} & set(waits)
    assert not run.can_start(run.items["clip-01"])

    # dying half way through and doing it again adds nothing twice
    lines = len(run.items)
    decisions._remake(run, dict(run.decisions["pictures-ok"]))
    assert len(run.items) == lines
    for name in ("prompt-face-02-v2", "check-prompt-face-02-v2", "face-02-v2", "check-face-02-v2",
                 "body-02-v2", "check-body-02-v2"):
        assert "pictures-ok-2" not in run.decisions
        run.items[name].update(status="done", file="/made/%s.png" % name)
    decisions.work(run)
    back = run.decisions["pictures-ok-2"]
    assert back["status"] == "open" and [s["file"] for s in back["show"]] == [
        "/made/face-01.png", "/made/face-02-v2.png", "/made/place-01.png"]
    assert decisions.picked(run, "pictures-ok") is None


SONGS = ["Song 1", "Song 2", "Song 3"]


@pytest.mark.parametrize("card, reply, option", [
    ("song", "the first one", "Song 1"), ("song", "yes", "Song 1"), ("song", "go ahead", "Song 1"),
    ("song", "you pick", "Song 1"), ("song", "Recommended", "Song 1"), ("song", "2", "Song 2"),
    ("song", "I like the second one!", "Song 2"), ("song", "the third one looks good", "Song 3"),
    ("song", "the last one", "Song 3"), ("song", "one", "Song 1"), ("song", "song 3 please", "Song 3"),
    ("song", "Song 1 (recommended)", "Song 1"), ("song", "not the first one", None),
    ("song", "1 or 2", None), ("song", "number 9", None), ("song", "what?", None),
    ("song", "the love scene looks sad", None),
    ("script-ok", "yes", "Good to go"), ("script-ok", "go ahead", "Good to go"),
    ("script-ok", "looks great", "Good to go"), ("script-ok", "thanks", None),
    ("script-ok", "no", None),
    ("script-ok", "yes but shorter", None), ("script-ok", "change it: shorter", "Change it"),
    ("script-ok", "Change the ending", "Change it"),
    ("quick-test", "yes", "Yes"), ("quick-test", "stop", "Stop here"),
    ("delivery", "no", "No, it is great"), ("delivery", "perfect", "No, it is great"),
    ("money", "yes", "Yes"), ("money", "No.", "No"), ("money", "2", "No"), ("money", "number 2", "No"),
    ("money", "go ahead", "Yes"), ("money", "you pick", None), ("money", "recommended", None),
    ("money", "looks great", None), ("money", "yes 2", None), ("money", "not yet", None),
])
def test_t04_19_plain_words_find_the_right_option(root, card, reply, option):
    run = planner.plan(root[0] / "r1", dict(MUSIC, see=["script", "sound"]))
    name = {"song": "song-choice", "money": "money-01"}.get(card, card)
    more = {"song": {"options": SONGS}, "money": {"kind": "money", "ask": "About $4 more. OK?"}}
    decisions.ask(run, name, **more.get(card, {}))
    told = decisions.answer(run.folder, name, reply, "Telegram")
    rec = decisions.read(run.folder, name)
    assert (told["saved"], rec["answer"]) == (option is not None, option), told
    if option is None:
        assert told["say"] == (
            "This one is about money, so only you can say yes or no." if card == "money" and reply in (
                "you pick", "recommended") else
            "I did not catch that. Tap one, or say yes or no." if card == "money" else
            "I did not catch that. Tap one, or say recommended.")


def test_change_it_without_words_asks_what_and_takes_the_next_words(root):
    run = planner.plan(root[0] / "r1", dict(MUSIC, see=["script"]))
    decisions.ask(run, "script-ok", show=[{"item": "lyrics-01"}])
    assert decisions.answer(run.folder, "script-ok", "2", "Telegram") == {
        "saved": False, "say": "What should we change? Tell us in your own words."}
    assert decisions.answer(run.folder, "script-ok", "The love scene looks great, longer please",
                            "Telegram")["saved"]
    rec = decisions.read(run.folder, "script-ok")
    assert (rec["answer"], rec["change_words"]) == (
        "Change it", "The love scene looks great, longer please")

    decisions.ask(run, "delivery")                  # "Want anything changed?" "Yes"
    decisions.ask(run, "money-01", kind="money", ask="About $4 more. OK?")
    assert decisions.answer(run.folder, "delivery", "yes", "Telegram")["say"] == (
        "What should we change? Tell us in your own words.")
    both = decisions.hand_in("yes", "Telegram", str(run.folder))            # yes to which one?
    assert both["saved"] is False and "Which one is this about?" in both["say"]


# ── T04-26: the question box and its "at the keyboard" rule ─────────────────────────────────────

def test_t04_26_the_box_pops_up_only_for_a_client_at_the_keyboard(root):
    clock = FakeClock(time.time())
    run = planner.plan(root[0] / "r1", dict(MUSIC, see=["sound"]), clock=clock.time)
    decisions.question_box(run.folder, typed=True, clock=clock.time)
    decisions.ask(run, "song-choice", options=SONGS)
    clock.sleep(9 * 60)
    card, = decisions.question_box(run.folder, clock=clock.time)["ask"]
    assert card["question"]["question"] == "Three songs for your video. Which one?"
    assert [o["label"] for o in card["question"]["options"]] == [
        "Song 1 (recommended)", "Song 2", "Song 3", "Change it"]
    clock.sleep(2 * 60)                             # 11 minutes since the last word
    assert decisions.question_box(run.folder, clock=clock.time) == {"ask": [], "answered": []}
    back = decisions.question_box(run.folder, typed=True, clock=clock.time)
    assert [c["id"] for c in back["ask"]] == ["song-choice"]                # shown first
    decisions.answer(run.folder, "song-choice", "2", "Telegram", clock.time)
    assert decisions.question_box(run.folder, clock=clock.time) == {"ask": [], "answered": [
        "Three songs for your video. Which one? Answered: Song 2."]}

    # with no session open there is no such file, and nothing pops up
    other = planner.plan(root[0] / "r2", dict(MUSIC, see=["sound"]))
    decisions.ask(other, "song-choice", options=SONGS)
    assert decisions.question_box(other.folder)["ask"] == []

    # the same through the command an agent runs
    def agent(*args):
        ran = subprocess.run([sys.executable, "-m", "engine.decisions"] + list(args), cwd=str(CORE),
                             capture_output=True, text=True, timeout=60)
        return ran.returncode, json.loads(ran.stdout)

    assert agent("box", "--run-dir", str(other.folder)) == (0, {"ask": [], "answered": []})
    code, box = agent("box", "--run-dir", str(other.folder), "--typed", "--wait")
    assert code == 0 and box["ask"][0]["id"] == "song-choice"
    asked = ["answer", "--place", "question box", "--run-dir", str(other.folder), "--reply"]
    assert agent(*asked + ["hmm"])[0] == 2
    assert agent(*asked + ["the first one"]) == (0, {
        "saved": True, "say": "Thank you. Answered: Song 1."})


# ── T04-27: the phone notice ────────────────────────────────────────────────────────────────────

@needs_node
@pytest.mark.parametrize("push", ["off", "on"])
def test_t04_27_the_phone_notice(studio, monkeypatch, push):
    s = studio(push=push)

    def notice(folder, text):
        post(s.url + "/phone-notice", {"title": "Your video", "body": text})

    def notices():
        with urllib.request.urlopen(s.url + "/notices", timeout=30) as got:
            return json.loads(got.read())

    if push == "on":                                # nothing turns this on today
        monkeypatch.setattr(decisions, "phone_notice", notice)
    s.songs()
    assert s.until("open", **{"question box": None}) <= 30                  # card, chat and board
    ask = "Three songs for your video. Which one?"
    assert notices() == ([ask] if push == "on" else [])
    for n in (2, 3):                                # a reminder: the chat again, the phone never
        s.clock.sleep(900)
        decisions.remind(s.run, "song-choice")
        s.turn()
        assert len(s.sent()) == n
        assert s.sent()[-1][7].startswith("Still waiting on you. Your video is saved.\n" + ask)
        assert notices() == ([ask] if push == "on" else [])
    decisions.hand_in("2", "question box", str(s.dir))
    s.turn()
    assert [a[1:4] for a in s.sent()[3:]] == [
        ["edit", "--message-id", "m%d" % n] for n in (1, 2, 3)]             # every copy closes
    assert notices() == ([ask] if push == "on" else [])
    if push == "off":                               # and a studio with push off sends none if asked
        with pytest.raises(urllib.error.HTTPError):
            notice(None, "x")


# ── the engine keeps its promises around a question ─────────────────────────────────────────────

def test_a_place_that_is_down_gets_the_card_later_and_no_card_is_sent_twice(root, monkeypatch):
    folder, sent = root
    clock = FakeClock()
    run = planner.plan(folder / "r1", dict(MUSIC, see=["sound"]), clock=clock.time)
    (run.folder / "control").mkdir()
    delivery_outbox.save_origin(str(run.folder), {"channel": "telegram", "conversation_id": "1"})
    works = channel_send._run_send
    monkeypatch.setattr(channel_send, "_run_send", lambda argv: 1 / 0)
    decisions.ask(run, "song-choice", options=SONGS)
    decisions.ask(run, "song-choice", options=SONGS)                        # asking twice is one card
    turn(run)
    turn(run)
    trouble = [json.loads(x) for x in (run.folder / "ledger.jsonl").read_text().splitlines()
               if '"event": "place"' in x]
    assert len(trouble) == 1 and trouble[0]["place"] == "chat"
    monkeypatch.setattr(channel_send, "_run_send", works)
    clock.sleep(decisions.LOOK_EVERY_S)
    turn(run)
    assert len(sent) == 1

    # a new engine knows from the ledger what has been shown
    monkeypatch.setattr(decisions, "_calls", {})
    later = ledger.Ledger(run.folder, clock.time)
    turn(later)
    assert len(sent) == 1
    # it stays awake for an answer until the last reminder, then looks once and rests
    assert decisions.work(later) is True
    clock.sleep(decisions.AWAKE_S)
    turn(later)
    assert decisions.work(later) is False
    assert decisions.hand_in("3", "Telegram", str(run.folder))["saved"]     # and still counts
    turn(later)
    assert later.decisions["song-choice"]["answer"] == "Song 3"


# ── WALK-3, R-DEC-1, R-DEC-2: one card for a run, from start to delivery ───────────────────────

class Minutes:
    """The real engine on one run, started again and again as the computer's own timer does. A
    finished run's last look waits its LATE_S until the engine has let the run go."""

    def __init__(self, run, monkeypatch, kie, *parts):
        self.run, self.patch, self.parts, self.trail = run, monkeypatch, parts, []
        self.kie, self.gone, rest = kie, threading.Event(), time.sleep
        monkeypatch.setattr(decisions, "LOOK_EVERY_S", 0)
        monkeypatch.setattr(progress.time, "sleep", lambda s: self.gone.wait(60) if (
            s == progress.LATE_S) else rest(s))

    def card(self, run):
        progress._keep_card(run)
        if not run.finished():
            progress._cards[str(run.folder)]["last"].join(60)
        return False

    def go(self, client=lambda: None):
        self.gone.clear()
        self.run = engine(self.run, self.patch, [self.card, *self.parts, joined, worker(self.kie)],
                          client)
        self.gone.set()                            # the engine has let it go
        progress._cards[str(self.run.folder)]["last"].join(60)
        return self.run


def joined(run):
    if run.items["join"]["status"] == "ready":
        video = run.folder / "video.mp4"
        video.write_bytes(b"the finished video")
        run.land("join", file=video)
    return False


def with_delivery(folder, name, **order):
    run = planner.plan(folder / name, dict(MUSIC, **order))
    run.add([{"id": "delivery", "kind": "cut", "counted": False, "waits_for": ["join"],
              "note": "Handing the video over"}])
    return run


PRESSES = {"script-ok": ("Change it", "make the ending happier"), "script-ok-2": ("Good to go",),
           "song-choice": ("Song 2",), "pictures-ok": ("Looks right",)}


def test_walk_3_one_card_from_start_to_delivery_and_every_answer_is_pressed_on_it(
        board, root, monkeypatch):
    run, sent = with_delivery(root[0], "r1", see=["script", "sound", "pictures"],
                              spend_limit_usd=20), root[1]
    trail, pressed = [], []

    def client():
        """Presses what is open on the card, and then the other button too."""
        at = board.card()["stage_slug"]
        if trail[-1:] != [at]:
            trail.append(at)
        for d in board.runs["r1"]["summary"]["decisions"]:
            if d["id"] in PRESSES and board.closing(d["id"]) is None:
                pressed.append(d["id"])
                answer = PRESSES[d["id"]][0]
                assert board.click(d["id"], *PRESSES[d["id"]]) == (
                    200, "Thank you. Answered: %s." % answer)
                assert board.click(d["id"], d["options"][0]["label"], "x") == (
                    409, "This was already answered. Answered: %s." % answer)

    with FakeKie() as kie:
        pictures = [i for i in run.items if run.items[i]["kind"] == "picture"]
        minutes = Minutes(
            run, monkeypatch, kie, asker("script-ok", ["check-lyrics-%02d" % n for n in (1, 2, 3)],
                                         show=lambda r: [{"item": "lyrics-01", "file": r.items[
                                             "lyrics-01"]["file"]}]),
            asker("song-choice", TAKES, options=songs(0.9, 0.5, 0.2)),
            asker("pictures-ok", pictures, show=lambda r: [
                {"item": n, "file": str(SKILL / "SKILL.md")} for n in pictures]),
            asker("delivery", ["join"], show=lambda r: [{"file": r.items["join"]["file"]}]))
        run = minutes.go(client)

        # everything was asked on the card and answered there, by its own id, through the one door
        assert sorted(pressed) == sorted(PRESSES)
        for name, (answer, *words) in PRESSES.items():
            d = run.decisions[name]
            assert (d["status"], d["answer"], d["answered_by"], d["change_words"]) == (
                "answered", answer, "Command Center", words[0] if words else None)
        assert "lyrics-01-v2" in run.items         # the words that came with "Change it" did their work
        assert decisions.answer(run.folder, "song-choice", "Song 1", "Telegram") == {
            "saved": False, "say": "This was already answered. Answered: Song 2."}

        # the video is there: the last question is on the card, and it is not called done for the client
        assert run.finished() and board.card()["stage_slug"] == "delivered"
        assert board.card()["status"] == "in_progress" and board.closing("delivery") is None
        assert ledger.open_runs() == [str(run.folder)]                # so the board is looked at again
        assert board.click("delivery", "No, it is great")[0] == 200
        minutes.go()                               # the press is read
        minutes.go()                               # and taken in
    assert minutes.run.decisions["delivery"]["answered_by"] == "Command Center"
    assert board.card()["status"] == "done" and ledger.open_runs() == []
    assert [f["path"] for f in board.runs["r1"]["files"]] == [str(run.folder / "video.mp4")]
    assert board.question("delivery")["status"] == "answered"

    # one card, asked for once with the seven columns, and it only ever went forward
    made = [body for method, path, body in board.log if method == "POST" and "tasks" not in path]
    assert [[s["slug"] for s in body["stages"]] for body in made] == [COLUMNS]
    assert made[0]["job_id"] == "r1" and board.card()["title"] == "Your video — r1"
    posts = [body for method, _, body in board.log if method == "PATCH"]
    went = [COLUMNS.index(body["stage_slug"]) for body in posts]
    assert went == sorted(went) and {"story", "pictures", "video", "delivered"} <= set(trail) | {
        body["stage_slug"] for body in posts}
    assert all(a != b for a, b in zip(posts, posts[1:]))              # nothing is said twice
    end = board.runs["r1"]["summary"]
    assert (end["done"], end["total"], end["spend_limit_usd"]) == (end["total"], end["total"], 20)
    assert not any(str(root[0]) in json.dumps(body) for body in posts)            # no file paths
    assert sent == []


def test_the_card_goes_through_the_seven_columns(board, root):
    clock = FakeClock()
    run = planner.plan(root[0] / "r1", MUSIC, clock=clock.time)
    seen = []
    for name in (None, "bible", "song-01", "face-01", "clip-01", "join", "the end"):
        if name == "bible":
            run.move(name, "writing")
        elif name == "the end":
            decisions.ask(run, "delivery")
        elif name:
            run.move(name, "ready")
        clock.sleep(decisions.LOOK_EVERY_S)
        card_turn(run)
        seen.append(board.card()["stage_slug"])
    assert seen == COLUMNS == list(progress.COLUMNS)
    first = next(body for method, _, body in board.log if method == "POST")
    assert [s["title"] for s in first["stages"]] == [
        "Questions", "Story", "Sound", "Pictures", "Video", "Editing", "Delivered"]


def test_the_chat_was_first_and_the_card_is_put_right(board, root):
    clock = FakeClock()
    run = planner.plan(root[0] / "r1", dict(MUSIC, see=["script"]), clock=clock.time)
    decisions.ask(run, "script-ok", show=[{"item": "lyrics-01"}])
    decisions.ask(run, "money-01", kind="money", ask="About $4 more. OK?")
    decisions.ask(run, "sound-ok")                                    # not wanted: never on the card
    card_turn(run)
    assert [d["id"] for d in board.runs["r1"]["summary"]["decisions"]] == ["script-ok", "money-01"]
    assert board.question("money-01")["recommended"] is None          # nobody answers that for them
    assert decisions.answer(run.folder, "script-ok", "Change it: shorter", "Telegram")["saved"]
    assert board.click("script-ok", "Good to go")[0] == 200           # the board could not know
    for _ in range(2):
        clock.sleep(decisions.LOOK_EVERY_S)
        card_turn(run)
        turn(run)
    d = run.decisions["script-ok"]
    assert (d["answer"], d["answered_by"]) == ("Change it", "Telegram")
    assert board.closing("script-ok") == "Answered: Change it."
    assert run.decisions["money-01"]["status"] == "open" and board.closing("money-01") is None


@pytest.mark.parametrize("trouble", ["lost", 500, 401, 429, "slow", "gone", "typo", "video"])
def test_a_board_in_trouble_never_holds_up_a_run_and_gets_its_one_card_later(
        board, root, monkeypatch, capfd, trouble):
    monkeypatch.setenv("MC_API_TOKEN", "not-a-real-token")
    run, back = with_delivery(root[0], "r1"), threading.Event()
    board.trouble = lambda n, what: None if back.is_set() else (
        back.wait(60) and None if trouble == "slow" else trouble if trouble != "video" else
        500 if what == "POST" and "/api/tasks/" in board.log[n - 1][1] else None)
    if trouble in ("gone", "typo"):
        monkeypatch.setenv("CC_BASE_URL", {
            "gone": "http://127.0.0.1:9", "typo": "no-scheme.example"}[trouble])
    with FakeKie() as kie:
        minutes = Minutes(run, monkeypatch, kie, asker(               # settled: see is empty
            "song-choice", TAKES, options=songs(0.9, 0.5, 0.2)))
        minutes.card = lambda r: progress._keep_card(r)               # nobody waits for the call
        monkeypatch.setattr(ledger, "_list_run", listed := Listed(ledger._list_run))
        listed.when_let_go = back.set if trouble == "slow" else lambda: None
        run = minutes.go()
        assert run.finished()
        assert {d["answered_by"] for d in run.decisions.values()} == {"question 15"}  # nobody asked
        if trouble != "slow":
            assert ledger.open_runs() == [str(run.folder)]            # it is tried again
            back.set()
            monkeypatch.setenv("CC_BASE_URL", board.url)
            minutes.go()
    assert (board.card()["stage_slug"], board.card()["status"]) == ("delivered", "done")
    assert ledger.open_runs() == []
    made = [path for method, path, _ in board.log if method == "POST" and "tasks" not in path]
    assert len(made) == 1 or trouble not in ("lost", "slow")          # the lost one was there already
    told = capfd.readouterr().err + "".join(p.read_text(encoding="utf-8") for p in (
        run.folder / "control").glob("*")) + (run.folder / "ledger.jsonl").read_text()
    assert not any(x in told for x in (
        "not-a-real-token", board.url, "127.0.0.1", "no-scheme.example"))
    if trouble != "slow":                          # told once, and not at every look
        assert told.count("progress: r1:") == 1


class Listed:
    """ledger._list_run, which says when the engine lets a run go."""

    def __init__(self, real):
        self.real = real

    def __call__(self, folder, wanted):
        self.real(folder, wanted)
        if not wanted:
            self.when_let_go()


def test_a_kill_between_the_post_and_its_note_makes_no_second_card(board, root, monkeypatch):
    clock = FakeClock()
    run = planner.plan(root[0] / "r1", dict(MUSIC, see=["sound"]), clock=clock.time)
    decisions.ask(run, "song-choice", options=SONGS)
    with monkeypatch.context() as dies:
        dies.setattr(progress, "_keep", lambda *a: 1 / 0)
        card_turn(run)
    card = board.card()["id"]
    monkeypatch.setattr(progress, "_cards", {})                       # a new engine, with no note
    later = ledger.Ledger(run.folder, clock.time)
    card_turn(later)
    assert board.card()["id"] == card and board.closing("song-choice") is None
    assert [m for m, _, _ in board.log if m == "POST"] == ["POST"]

    # somebody deleted the card on the board: the run gets a new one, and still only one
    del board.runs["r1"]
    for _ in range(2):
        clock.sleep(decisions.LOOK_EVERY_S)
        card_turn(later)
    assert board.card()["stage_slug"] == "questions" and board.closing("song-choice") is None


def test_a_finished_run_that_has_work_again_keeps_its_card(board, root, monkeypatch):
    with FakeKie() as kie:
        run = Minutes(planner.plan(root[0] / "r1", TV), monkeypatch, kie).go()
    assert board.card()["status"] == "done"
    run.add([{"id": "clip-09", "kind": "clip", "note": "One more"}])  # the client wants a change
    card_turn(run)
    assert (board.card()["stage_slug"], board.card()["status"]) == ("delivered", "in_progress")

    # the card is deleted while nothing is asked: the next move finds out, and it is made again
    del board.runs["r1"]
    run.move("clip-09", "ready")
    for _ in range(2):
        card_turn(run)
    assert board.card()["status"] == "in_progress"


def test_a_card_with_too_much_to_say_keeps_the_open_question(board, root):
    run = planner.plan(root[0] / "r1", MUSIC, clock=FakeClock().time)
    parts = ["The video maker \U0001f3ac is out of credits. " * 9, "Add credits. " * 9, "All is safe. " * 9]
    for n in range(1, 9):
        decisions.ask(run, "credits-%d" % n, kind="problem", options=["Show me how", "I added credits"],
                      ask="The video maker is out of credits.", parts=parts)
        if n < 8:
            decisions.close(run, "credits-%d" % n)
    card_turn(run)
    shown = [d["id"] for d in board.runs["r1"]["summary"]["decisions"]]
    assert shown[-1] == "credits-8" and 1 < len(shown) < 8            # and it fits: board.wrong is []


def test_a_planted_stage_card_turns_the_one_card_check_red(board, root, monkeypatch):
    """The parking of before U21, planted back: thirteen cards for one run."""
    import media_campaign_adapter as adapter
    from batch_mode.batch import STAGES
    run = planner.plan(root[0] / "r1", dict(MUSIC, see=["sound"]), clock=FakeClock().time)
    assert "Command Center" not in decisions.FACES

    def park(folder, d, mark):
        out, job = approval_send._card_outbox(str(folder))
        adapter.ensure(out, job, "r1", [{"slug": s[0]} for s in STAGES])
        adapter.park(out, job, "music", "drama-studio", d["ask"])
        adapter.flush(out)
        out.db.close()
        return {}

    monkeypatch.setitem(decisions.FACES, "Command Center", (park, None))
    decisions.ask(run, "song-choice", options=SONGS)
    turn(run)
    with pytest.raises(AssertionError, match="13 cards for one run"):
        board.card()


def test_a_computer_without_a_command_center_asks_nobody(root, monkeypatch):
    run = planner.plan(root[0] / "r1", MUSIC, clock=FakeClock().time)
    assert progress.card(run) is None
    assert progress.work(run) is False                                # and the engine may rest
    progress._cards[str(run.folder)]["last"].join(60)
    assert progress._cards[str(run.folder)]["error"] is None
    assert not (run.folder / progress.CARD).exists()


# ── a photo nobody can open: "Send a photo" takes a photo, from the page and from the chat ──────

PHOTO_PARTS = ["We could not open the photo you sent.",
               'Send it again as a JPG or PNG. Tap "Send a photo".',
               "As soon as it arrives we carry on. Everything else is still being made."]
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"the sent picture"
LEAD_PHOTO = "intake/uploads/star-photo.jpg"


def photo_card(run):
    return decisions.ask(run, "photo", kind="problem", parts=PHOTO_PARTS,
                         options=["Send a photo", "I sent it"])


@needs_node
def test_send_a_photo_on_the_page_puts_the_picture_home_and_the_run_goes_on(studio):
    s = studio(order=dict(MUSIC, see=[], star_photos=[LEAD_PHOTO]))
    picture = s.tmp / "sent.png"
    picture.write_bytes(PNG_BYTES)
    photo_card(s.run)
    assert s.until("open", **{"question box": None}) <= 30, s.places()
    card = [c for c in s.seen["cards"] if "could not open the photo" in c["text"]][0]
    assert [b["label"] for b in card["buttons"]] == ["Send a photo (recommended)", "I sent it"]

    s.seen = s.on_page(photo=str(picture))                    # tap it, pick the picture
    assert s.until("answered") <= 30, s.places()
    dest = s.dir / LEAD_PHOTO
    assert dest.read_bytes() == PNG_BYTES                     # home, at the place the order names
    assert decisions.read(s.dir, "photo")["answer"] == "Send a photo"
    pauses.work(s.run)                                        # the engine finds a picture there
    assert s.run.decisions["photo"].get("over") is True       # ... and the pause is over by itself
    assert pauses._on(pauses._last(s.run, "photo")) is False

    # a second photo for a card that is closed changes nothing (R-DEC-2)
    taken = decisions.place_photo(s.dir, str(picture))
    assert taken["saved"] is False and dest.read_bytes() == PNG_BYTES
    assert decisions.answer(s.dir, "photo", "1", "mini app")["saved"] is False


def test_the_chat_photo_command_puts_the_picture_where_the_order_names_it(root):
    folder, _sent = root
    run = planner.plan(folder / "r1", dict(MUSIC, star_photos=[LEAD_PHOTO]))
    photo_card(run)
    picture = folder / "sent.webp"
    picture.write_bytes(b"RIFF\x10\x00\x00\x00WEBP" + b"the sent picture")
    assert "python3 -m engine.decisions photo" in (SKILL / "QUICKSTART.md").read_text(encoding="utf-8")

    def agent(file):
        return subprocess.run([sys.executable, "-m", "engine.decisions", "photo",
                               "--run-dir", str(run.folder), "--file", str(file)],
                              cwd=str(CORE), capture_output=True, text=True, timeout=60)

    # a file that is no picture: nothing is written, the card stays
    bad = folder / "bad.jpg"
    bad.write_bytes(b"not a picture at all")
    refused = agent(bad)
    assert refused.returncode == 2 and "JPG or PNG" in refused.stdout
    assert json.loads(refused.stdout)["say"] == (
        'We could not open the photo you sent. Send it again as a JPG or PNG. '
        'Tap "Send a photo".')
    assert not (run.folder / LEAD_PHOTO).exists()
    assert decisions.read(run.folder, "photo")["status"] == "open"

    placed = agent(picture)
    assert placed.returncode == 0 and json.loads(placed.stdout)["saved"] is True
    assert (run.folder / LEAD_PHOTO).read_bytes() == picture.read_bytes()
    pauses.work(run)
    assert run.decisions["photo"]["status"] == "closed"

    # and once it is closed, the same command changes nothing
    again = agent(picture)
    assert again.returncode == 2 and json.loads(again.stdout)["saved"] is False
    assert json.loads(again.stdout)["say"] == "Nothing is waiting for an answer there."
    assert (run.folder / LEAD_PHOTO).read_bytes() == picture.read_bytes()


@needs_node
def test_a_non_picture_sent_straight_to_the_service_does_not_mark_the_photo_card_answered(studio):
    """U21-ADV-2: a file that is no picture, sent past the page straight to the
    service, puts nothing home and the photo card stays open (not answered)."""
    s = studio(order=dict(MUSIC, see=[], star_photos=[LEAD_PHOTO]))
    photo_card(s.run)
    assert s.until("open", **{"question box": None}) <= 30, s.places()

    def service(path, body=None, method="POST", key="b" * 64, raw=None, ctype="application/json"):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(s.url + path, data=data, method=method,
                                     headers={"x-ds-key": key, "content-type": ctype})
        with urllib.request.urlopen(req, timeout=30) as got:
            return got.status, json.loads(got.read() or b"{}")

    words = b"normal words, not a picture"
    status, uploaded = service("/api/studio/uploads", {
        "channel": "image", "filename": "photo.png", "size_bytes": len(words),
        "content_type": "image/png", "header_bytes": [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]})
    assert status == 201 and uploaded["upload_id"]
    # the phone's PUT carries words under the claim of a PNG: the service keeps them as sent
    service("/r2/" + uploaded["object_path"], raw=words, method="PUT", key="", ctype="image/png")
    status, answered = service("/api/studio/orders/%s/approvals/script/answer" % ORDER,
                               {"version": 1, "value": "1", "upload_id": uploaded["upload_id"]},
                               key="c" * 64)
    assert status == 200 and answered["answer"]["upload_id"] == uploaded["upload_id"]
    status, listed = service("/api/studio/orders/%s/approvals" % ORDER, method="GET", key="c" * 64)
    assert listed["items"][0]["answer"]["upload_id"] == uploaded["upload_id"]   # the answer is there

    for _ in range(15):                        # the engine looks at the page again
        s.turn()
        s.seen = s.on_page(advance=1, settle=True)
        s.clock.sleep(1)
    assert decisions.read(s.dir, "photo")["status"] == "open"
    assert not (s.dir / "decisions" / "photo.answer.json").exists()
    assert not (s.dir / LEAD_PHOTO).exists()   # nothing was put home
    assert s.run.decisions["photo"]["status"] == "open" and not s.run.decisions["photo"].get("answer")


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))

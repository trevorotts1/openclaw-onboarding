#!/usr/bin/env python3
"""U21: one decision record, shown everywhere at once; the first answer wins.

Free: the fake KIE and fake writer, the mini app's own service and page code run in node on this
computer over the fakes the skill ships, a pretend `openclaw` program and a pretend board.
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
import datetime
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

from engine import decisions, ledger, planner                        # noqa: E402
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
globalThis.fetch = (u, o) => realFetch(String(u).startsWith("/") ? base + u : u, o);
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
  media: all(c).filter((n) => ["AUDIO", "IMG"].includes(n.tagName)).map((n) => String(n.attrs.src || "").slice(0, 5)) })) });
for await (const line of readline.createInterface({ input: process.stdin })) {
  const c = JSON.parse(line);
  if (c.advance) {
    now += c.advance * 1000;
    for (const t of later.filter((x) => x.at <= now)) { later.splice(later.indexOf(t), 1); t.fn(); }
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


class Board(http.server.ThreadingHTTPServer):
    """The Command Center's campaign door: the stage cards, and the questions on them."""
    daemon_threads = True

    def __init__(self, clock):
        self.cards, self.questions, self.clock = {}, [], clock
        board = self

        class Door(http.server.BaseHTTPRequestHandler):
            def reply(self, body, code=200):
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def body(self):
                return json.loads(self.rfile.read(int(self.headers["Content-Length"] or 0)))

            def do_POST(self):
                got = self.body()
                board.cards = {s["slug"]: "backlog" for s in got["stages"]}
                self.reply({"created": True, "stages": [
                    {"slug": s, "id": "t-" + s, "status": "backlog"} for s in board.cards]}, 201)

            def do_PATCH(self):
                got = self.body()
                board.cards[got["stage_slug"]] = got["status"]
                if got["status"] == "blocked":
                    board.questions.insert(0, {"stage_slug": got["stage_slug"], "answer": None,
                                               "question": got["ask"], "answered_at": None})
                self.reply({})

            def do_GET(self):
                self.reply({"campaign": {}, "cards": [], "card_questions": board.questions})

            def log_message(self, *a):
                pass

        super().__init__(("127.0.0.1", 0), Door)
        threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True).start()

    def server_bind(self):                         # no name lookups here
        import socketserver
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def click(self, reply):
        at = datetime.datetime.fromtimestamp(self.clock(), datetime.timezone.utc)
        self.questions[0].update(answer=reply, answered_at=at.isoformat().replace("+00:00", "Z"))


class Studio:
    """One run with every place connected, on a clock the test moves."""

    def __init__(self, tmp, monkeypatch, order=None, push="off"):
        self.tmp, self.clock, self.procs = tmp, FakeClock(time.time()), []
        monkeypatch.setenv("OPENCLAW_HOME", str(tmp / "openclaw"))
        monkeypatch.setenv("CC_WORKSPACE", "ws-test")
        self.board = Board(self.clock.time)
        monkeypatch.setenv("CC_BASE_URL", "http://127.0.0.1:%d" % self.board.server_port)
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
        decisions.work(self.run)
        for call in list(decisions._calls.values()):
            if "thread" in call:
                call["thread"].join(60)
        decisions.work(self.run)

    def places(self):
        """What each place shows about the newest question: "open", "answered" or nothing."""
        d = list(self.run.decisions.values())[-1]
        cards = [c for c in self.seen["cards"] if d["ask"] in c["text"]]
        chat = [a for a in self.sent() if any(d["ask"] in x for x in a)]
        box = decisions.question_box(self.dir, clock=self.clock.time)
        stage = self.board.cards.get(decisions._stage(d))
        return {
            "mini app": None if not cards else "open" if cards[0]["buttons"] else
                        "answered" if "Answered: " in cards[0]["text"] else "unclear",
            "chat": None if not chat else "answered" if any(
                "Answered: " in x for x in chat[-1]) else "open",
            "question box": "open" if d["id"] in [c["id"] for c in box["ask"]] else
                            "answered" if d["answer"] else None,
            "board": {"blocked": "open", "in_progress": "answered"}.get(stage)}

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
    return s.board.click(option)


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
    question = s.board.questions[0]["question"]
    assert s.board.cards["music"] == "blocked" and "Reply 1, 2, 3 or 4." in question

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
    s.board.click("Song 3")
    s.clock.sleep(60)
    s.turn()
    assert (s.dir / "ledger.jsonl").read_bytes() == before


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
            decisions.MONEY if card == "money" and reply in ("you pick", "recommended") else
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
    assert decisions.answer(run.folder, "delivery", "yes", "Telegram")["say"] == decisions.WHAT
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


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))

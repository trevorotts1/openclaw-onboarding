#!/usr/bin/env python3
"""U19: the mini app's questions - save and come back, link-fill, "Why we ask" and
"Back", samples, and a price line built only from real prices.

Covers R-INT-6, R-UI-2, R-UI-3, R-UI-4, R-PRICE-1 and T04-05 to T04-08.

Every check runs on a clean install: a fresh scratch folder holding a copy of the
mini app, the three model lists and the quality modes. A "browser" is one Node
process that loads the real page (ui/studio.js) with a small stand-in for the
screen and sends its calls to the real service (service/src/index.js). What the
service stores is kept in a file, so a second browser really is another browser.
The client's page is a small site on this machine and the writer is U09's
FakeWriter. The planted faults at the end break the copy and must turn it red.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u19.py
No network, no key, no model, no spend; writes only in pytest's own temp folder.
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
import itertools
import json
import shutil
import socket
import subprocess
import sys
import threading
import time
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SKILL / "scripts" / "core"))
from engine import testing                                # noqa: E402
from engine.testing.fake_writer import FakeWriter         # noqa: E402

LISTS = ("66-kie-image/models.json", "67-kie-video/models.json", "68-kie-audio/models.json")
ADMIN = "admin-value-for-tests"
CLIENT = "c-" + "a1" * 16
COULD_NOT_READ = "We could not read that page. No problem - just type it."
OFFER = "The cookie class, learn to decorate"
MOMS = "Moms who want a fun day out."
LINK = "https://shop.example.com/class"

# ---------------------------------------------------------------------------
# One browser: the screen, the buttons, and the way to the service
# ---------------------------------------------------------------------------
BROWSER = r"""
import { readFileSync, writeFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const job = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const load = (rel) => import(pathToFileURL(`${job.skill}/mini-app/${rel}`).href);
const world = JSON.parse(readFileSync(job.world, 'utf8'));
const ORIGIN = 'https://studio.example.com';
const env = {
  ...job.env,
  DS_STUDIO: {
    get: async (k) => world.kv[k] ?? null,
    put: async (k, v) => { world.kv[k] = v; },
    delete: async (k) => { delete world.kv[k]; },
    list: async ({ prefix }) => ({ keys: Object.keys(world.kv).filter((k) => k.startsWith(prefix)).map((name) => ({ name })), list_complete: true }),
  },
  DRAMA_STUDIO: {
    get: async (p) => (p in world.r2 ? { text: async () => world.r2[p] } : null),
    put: async (p, v) => { world.r2[p] = v; },
    delete: async (p) => { delete world.r2[p]; },
    list: async ({ prefix }) => ({ objects: Object.keys(world.r2).filter((key) => key.startsWith(prefix)).map((key) => ({ key })), truncated: false }),
  },
  DS_UPLOAD_ASSETS: {
    fetch: async (request) => {
      try {
        return new Response(readFileSync(`${job.skill}/mini-app/ui${new URL(request.url).pathname}`), { status: 200 });
      } catch { return new Response('', { status: 404 }); }
    },
  },
};
const worker = (await load('service/src/index.js')).default;
const service = (path, init) => worker.fetch(new Request(ORIGIN + path, init), env);

// Same-origin calls go to the service. Outside names are the test's own site.
const realFetch = globalThis.fetch;
const sent = [];
const refused = [];
let busy = 0;
let silent = false;              // the service never answers a page read
globalThis.fetch = async (input, init = {}) => {
  const url = String(input);
  if (url.startsWith('/')) {
    sent.push(`${init.method || 'GET'} ${url}`);
    if (silent && url === '/api/studio/read-page') return new Promise(() => {});
    busy += 1;
    try { return await service(url, init); } finally { busy -= 1; }
  }
  const { hostname, host, pathname } = new URL(url);
  if (hostname.endsWith('.r2.cloudflarestorage.com')) return new Response('', { status: 200 });
  if (hostname === '127.0.0.1') return realFetch(url, init);
  if (job.hosts[host]) return realFetch(job.hosts[host] + pathname, init);
  refused.push(url);
  throw new TypeError('no such host');
};

// ── the screen ──────────────────────────────────────────────────────────────
const walk = (n, out = []) => { out.push(n); for (const c of n.children) walk(c, out); return out; };
class Node_ {
  constructor(tag) {
    Object.assign(this, { tagName: tag.toUpperCase(), attrs: {}, children: [], listeners: {}, style: {}, textContent: '', value: '', checked: false, disabled: false, hidden: false });
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  fire(type) { return Promise.all((this.listeners[type] || []).map((fn) => fn({ target: this }))); }
  querySelector(tag) { return walk(this).find((n) => n !== this && n.tagName === tag.toUpperCase()) || null; }
  get childNodes() { return this.children; }
  focus() { document.activeElement = this; }
}
const frame = Object.fromEntries(['main', 'steps-nav', 'rail', 'rail-fill', 'step-label', 'status'].map((id) => [id, new Node_('div')]));
const byIdNow = (id) => frame[id] || walk(frame.main).find((n) => n.attrs.id === id) || null;
globalThis.document = { activeElement: null, visibilityState: 'visible', createElement: (t) => new Node_(t), getElementById: byIdNow, addEventListener() {} };
globalThis.window = globalThis;
globalThis.addEventListener = () => {};
globalThis.location = { hash: new URL(job.link || `${ORIGIN}/`).hash, origin: ORIGIN, pathname: '/' };
globalThis.history = { replaceState(_, __, next) { location.hash = next; } };
if (job.speech) {
  globalThis.webkitSpeechRecognition = class {
    start() { globalThis.ear = this; }
    stop() { this.stopped = true; this.onend(); }
  };
}

const questions = JSON.parse(readFileSync(`${job.skill}/mini-app/ui/questions.json`, 'utf8')).questions;
const settle = async () => { for (let quiet = 0; quiet < 4;) { await new Promise((r) => setTimeout(r, 1)); quiet = busy ? 0 : quiet + 1; } };
const nodes = (tag) => walk(frame.main).filter((n) => n.tagName === tag);
const labelOf = (input) => walk(nodes('LABEL').find((n) => n.attrs.for === input.attrs.id));
const words = (n) => walk(n).map((x) => x.textContent).filter(Boolean).join(' ').replace(/\s+/g, ' ').trim();

/** What the client sees now. */
function look() {
  const h1 = (nodes('H1')[0] || {}).textContent;
  const question = questions.find((q) => q.title === h1);
  return {
    h1, id: question ? question.id : h1, step: frame['step-label'].textContent, status: frame.status.textContent,
    text: words(frame.main), lines: walk(frame.main).map((n) => n.textContent).filter(Boolean),
    part: (nodes('P').find((n) => n.attrs.class === 'part') || {}).textContent,
    running: (nodes('P').find((n) => n.attrs.class === 'running') || {}).textContent || '',
    box: (byIdNow('q-answer') || {}).value,
    choices: nodes('INPUT').filter((n) => n.attrs.type === 'radio' || n.attrs.type === 'checkbox').map((n) => {
      const label = labelOf(n);
      const of = (name) => (label.find((x) => (x.attrs.class || '').split(' ').includes(name)) || {}).textContent;
      return { id: n.attrs.id, text: of('label'), picked: n.checked, locked: n.disabled, price: (of('price') || '').trim() };
    }),
    buttons: nodes('BUTTON').filter((n) => !n.disabled).map((n) => n.textContent),
    samples: [...nodes('IMG'), ...nodes('AUDIO')].filter((n) => !n.hidden).map((n) => n.attrs.src),
  };
}
const picked = () => look().choices.filter((c) => c.picked).map((c) => c.text);

function tapNow(text) {
  const all = [...walk(frame.main), ...walk(frame['steps-nav'])].filter((n) => n.tagName === 'BUTTON' && n.textContent === text);
  if (!all.length) throw new Error(`no "${text}" button on: ${look().text}`);
  if (all[0].disabled) throw new Error(`"${text}" is not lit on: ${look().text}`);
  return all[0].fire('click');
}
async function tap(text) { const done = tapNow(text); await done; await settle(); return look(); }
async function choose(text) {
  const c = look().choices.find((x) => x.text === text || x.id === text);
  if (!c) throw new Error(`no choice "${text}" on: ${look().text}`);
  const input = byIdNow(c.id);
  input.checked = input.attrs.type === 'checkbox' ? !input.checked : true;
  await input.fire('change');
  await settle();
  return look();
}
async function type(id, value) { const box = byIdNow(id); box.value = value; await box.fire('input'); return look(); }
async function addFile(id, file) { const input = byIdNow(id); input.files = [file]; await input.fire('change'); await settle(); return look(); }

const GREEN = 'Use the recommended answer';
/** Go through the card, one tap or one sentence at a time, to `stop`. */
async function goTo(stop, how = {}) {
  const seen = [];
  for (let k = 0; k < 40; k += 1) {
    const now = look();
    if (now.id === stop) return seen;
    seen.push(now);
    const answer = how[now.id];
    if (typeof answer === 'function') await answer(now);
    else if (answer && questions.find((q) => q.id === now.id).kind === 'text') { await type('q-answer', answer); await next(); }
    else if (answer) { await choose(answer); await next(); }
    else if (now.buttons.includes(GREEN)) await tap(GREEN);
    else if (now.id === 'offer') { await type('q-answer', job.offer); await next(); }
    else if (now.id === 'audience') { await type('q-answer', job.moms); await next(); }
    else if (now.id === 'permission') { await choose('Yes'); await next(); }
    else throw new Error(`stuck on: ${now.text}`);
  }
  throw new Error(`never came to ${stop}`);
}
const next = () => tap(look().buttons.includes('Next') || !look().buttons.includes('Read the recap') ? 'Next' : 'Read the recap');
const RECAP = 'Read this back, then lock it in';
const draft = () => { const at = Object.keys(world.r2).find((p) => p.endsWith('/draft.json')); return at ? JSON.parse(world.r2[at]) : null; };

const page = await load('ui/studio.js');   // the page starts itself
await settle();
const start = () => tap('Order a new video');

const answer = await (async () => { /*STEPS*/ })();
writeFileSync(job.world, JSON.stringify(world));
writeFileSync(job.out, JSON.stringify({ answer: answer ?? null, sent, refused }));
process.exit(0);
"""


class Studio:
    """A clean install and what its service stores. Each browse() is a new browser."""

    def __init__(self, folder):
        self.folder = folder
        skills = folder / "skills"
        self.skill = skills / "75-drama-song-ad-factory"
        for part in ("ui", "service/src"):
            shutil.copytree(SKILL / "mini-app" / part, self.skill / "mini-app" / part)
        for rel in LISTS:
            (skills / rel).parent.mkdir(parents=True)
            shutil.copy(SKILL.parent / rel, skills / rel)
        (self.skill / "references").mkdir()
        for card in ("quality-modes.json", "quality-modes-legacy.json"):
            shutil.copy(SKILL / "references" / card, self.skill / "references")
        self.skills, self.runs = skills, itertools.count()
        self.env, self.hosts = {"DS_ADMIN_KEY": ADMIN}, {}
        self.world = self.new_world()
        self.link = None
        self.link = self.browse("""
          const res = await service('/api/studio/admin/link', { method: 'POST', body: JSON.stringify(
            { admin_key: env.DS_ADMIN_KEY, client_id: '%s' }) });
          return (await res.json()).link;""" % CLIENT)

    def new_world(self):
        world = self.folder / ("world-%d.json" % next(self.runs))
        world.write_text('{"kv": {}, "r2": {}}', encoding="utf-8")
        return world

    def start(self, steps, speech=False):
        """Open the client's link in a new browser; `steps` is what the client does."""
        name = "browser-%d" % next(self.runs)
        script, job, out = (self.folder / (name + end) for end in (".mjs", ".job.json", ".out.json"))
        script.write_text(BROWSER.replace("/*STEPS*/", steps), encoding="utf-8")
        job.write_text(json.dumps({
            "skill": str(self.skill), "world": str(self.world), "out": str(out), "link": self.link,
            "env": self.env, "hosts": self.hosts, "speech": speech, "offer": OFFER, "moms": MOMS,
        }), encoding="utf-8")
        run = subprocess.Popen(["node", str(script), str(job)], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
        run.out = out
        return run

    def finish(self, run):
        try:
            _, err = run.communicate(timeout=90)
        except subprocess.TimeoutExpired:
            run.kill()
            run.communicate()
            raise AssertionError("the browser never finished")
        assert run.returncode == 0 and run.out.exists(), err[-3000:]
        self.last = json.loads(run.out.read_text(encoding="utf-8"))
        assert self.last["refused"] == [], "an outside address was asked for"
        return self.last["answer"]

    def browse(self, steps, **how):
        return self.finish(self.start(steps, **how))

    # the lists, as this install holds them
    def read(self, rel):
        return json.loads((self.skills / rel).read_text(encoding="utf-8"))

    def change(self, rel, edit):
        doc = self.read(rel)
        edit(doc)
        (self.skills / rel).write_text(json.dumps(doc), encoding="utf-8")

    def break_code(self, rel, old, new):
        path = self.skill / "mini-app" / rel
        code = path.read_text(encoding="utf-8")
        assert code.count(old) == 1, "the planted fault no longer fits %s: %r" % (rel, old)
        path.write_text(code.replace(old, new), encoding="utf-8")


@pytest.fixture
def studio(tmp_path):
    return Studio(tmp_path)


def questions(studio):
    return json.loads((studio.skill / "mini-app/ui/questions.json").read_text(encoding="utf-8"))["questions"]


# ---------------------------------------------------------------------------
# R-INT-6, T04-05 - stop and come back
# ---------------------------------------------------------------------------
def check_come_back(studio):
    ids = [q["id"] for q in questions(studio)]
    for done in range(1, 7):                      # after EACH answer, not only the sixth
        studio.browse("if (look().id !== '%s') { if (look().h1.startsWith('Welcome')) await start(); }"
                      "await goTo('%s');" % (ids[done - 1], ids[done]))
        there = studio.browse("return look();")   # another browser: only the link
        assert there["id"] == ids[done], "after %d answers it opened on %r" % (done, there["h1"])
        assert there["step"] == "Question %d of 16" % (done + 1)
    kept = studio.browse("""
      const seen = [];
      while (look().buttons.includes('Back')) { await tap('Back'); seen.unshift([look().id, look().box ?? picked()[0]]); }
      return seen;""")
    assert [k[0] for k in kept] == ids[:6]
    assert dict(kept)["offer"] == OFFER and dict(kept)["audience"] == MOMS
    assert dict(kept)["action"] == "Buy now"


def test_answer_six_close_the_page_and_the_link_opens_on_question_seven(studio):
    check_come_back(studio)


def test_a_service_that_cannot_be_reached_says_so_and_keeps_what_was_typed(studio):
    seen = studio.browse("""
      await start(); await tap(GREEN);
      await type('q-answer', 'My candle shop in town');
      const put = env.DRAMA_STUDIO.put;
      env.DRAMA_STUDIO.put = async () => { throw new TypeError('offline'); };
      await tap('Next');
      const status = look().status;
      env.DRAMA_STUDIO.put = put;
      await tap('Back');
      const box = look().box;
      await tap('Next');
      return { status, box, saved: draft().replies[1] };""")
    assert "Nothing was lost" in seen["status"]
    assert seen["box"] == seen["saved"] == "My candle shop in town"


def test_a_whole_order_reaches_the_studio_with_every_detail(studio):
    story = "She baked at night. " * 400                      # 8000 letters
    seen = studio.browse("""
      env.R2_ACCOUNT_ID = 'a'.repeat(32); env.R2_ACCESS_KEY_ID = 'test'; env.R2_SECRET_ACCESS_KEY = 'test';
      const png = (name) => new File([new Uint8Array([137,80,78,71,13,10,26,10,0,0,0,13,73,72,68,82])], name, { type: 'image/png' });
      const hold = {};
      await start();
      const seen = await goTo(RECAP, {
        story_source: async () => { await choose("It is a client's success story. I will tell it."); await type('story', %s); await next(); },
        who_stars: async () => {
          await choose('Someone else. I will upload their photos.');
          await addFile('add-star_photos', png('star.png'));
          await addFile('add-product_photos', png('logo.png'));
          hold.added = look().text;
          await next();
        },
        permission: async () => {
          hold.green = look().buttons.includes(GREEN); hold.next = look().buttons.includes('Next');
          await choose('Not yet'); await next(); hold.waits = look();
          await choose('Yes'); await next();
        },
        characters: async () => { await choose('3'); await type('person-2-name', 'Maya'); await type('person-2-about', '34, tired but hopeful'); await next(); },
        shape: 'Both',
        checkpoints: async () => { await choose('Let me choose each one.'); await choose('show-sound'); await next(); },
        quality: async () => { await choose('quick-test'); await choose('30 seconds'); await next(); },
        deliverables: async () => { await choose('A trailer'); await type('spend', '$45'); await next(); },
      });
      const recap = look();
      await tap('Lock it in');
      const order = JSON.parse(world.kv[Object.keys(world.kv).find((k) => k.startsWith('order:'))]);
      return { hold, asked: seen.map((s) => s.id), last: seen.at(-1).step, recap: recap.text, after: look().h1, order };""" % json.dumps(story))
    order, hold = seen["order"], seen["hold"]
    assert hold["green"] is False and hold["next"] is False   # Permission: no green, Next is dark
    assert hold["waits"]["id"] == "permission"
    assert "Nothing starts until you have this person's OK." in hold["waits"]["text"]
    assert "Added: star.png" in hold["added"] and "Added: logo.png" in hold["added"]
    assert len(seen["asked"]) == 18 and seen["last"] == "Question 18 of 18"
    assert seen["after"] == "Order received"
    assert order["reply_ids"] == seen["asked"] + [""] and order["brief_complete"] is True
    by_id = dict(zip(order["reply_ids"], order["replies"]))
    more = {i: json.loads(r.split("\n", 1)[1]) for i, r in by_id.items() if "\n" in r}
    assert more["story_source"] == {"story": story.strip()}
    assert len(more["who_stars"]["star_photos"]) == len(more["who_stars"]["product_photos"]) == 1
    assert sorted(order["upload_ids"]) == sorted(sum(more["who_stars"].values(), []))
    assert more["characters"]["rows"][1] == {"name": "Maya", "about": "34, tired but hopeful"}
    assert by_id["characters"].startswith("3. 3\n")
    assert more["checkpoints"] == {"show": ["script", "pictures"]}
    assert more["quality"] == {"quick_test": {"on": True, "seconds": 30}}
    assert more["deliverables"]["spend"] == 45 and "A trailer" in more["deliverables"]["items"]
    assert by_id["permission"] == "1. Yes" and by_id["shape"] == "3. Both"
    assert "Never over $45.00 without asking you." in seen["recap"]


# ---------------------------------------------------------------------------
# R-UI-2, T04-06 - paste a link and three answers fill in
# ---------------------------------------------------------------------------
class ClientSite:
    """The client's own web page, on this machine."""

    PAGE = ("<!doctype html><html><head><title>Cookie class</title><script>var secret='do not read me'</script>"
            "<style>.x{color:red}</style></head><body><h1>Cookie class &amp; fun</h1>"
            "<p>For busy parents near town.</p><p>$49 a seat</p><a href='/book'>Book your call</a></body></html>")

    def __init__(self):
        site = self
        self.hits, self.closing = [], threading.Event()

        class Web(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                site.hits.append(self.path)
                if self.path == "/slow":          # takes the call and never answers
                    site.closing.wait(60)
                    return
                status, kind, body = 200, "text/html; charset=utf-8", site.PAGE
                if self.path == "/gone":
                    status = 404
                if self.path == "/picture":
                    kind = "image/png"
                self.send_response(302 if self.path == "/inside" else status)
                if self.path == "/inside":        # a page that points back at this machine
                    self.send_header("location", site.url + "/class")
                self.send_header("content-type", kind)
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *_):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Web)
        self.server.daemon_threads = True
        self.url = "http://127.0.0.1:%d" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.closing.set()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def linked(studio):
    """The studio with a writer set up, and the client's site at shop.example.com."""
    site = ClientSite()
    with FakeWriter() as writer:
        writer.on("PAGE TEXT", text='Here it is: {"audience": "Busy parents who want an easy treat.", '
                                    '"action": "Book a call", "has_price": true}')
        with socket.socket() as spare:
            spare.bind(("127.0.0.1", 0))
            nobody = "http://127.0.0.1:%d" % spare.getsockname()[1]
        studio.env.update(DS_WRITER_URL=writer.url + "/v1/chat/completions", DS_WRITER_MODEL="fake-writer",
                          DS_WRITER_KEY="writer-value-for-tests")
        studio.hosts = {"shop.example.com": site.url, "closed.example.com": nobody}
        studio.site, studio.writer = site, writer
        try:
            yield studio
        finally:
            site.close()


# Paste a link in question 2, tap Next, and wait for whatever comes instead of "Reading your page ...".
PASTE = """
  if (look().h1.startsWith('Welcome')) await start();
  if (look().id === 'video_kind') await tap(GREEN);
  await type('q-answer', %s);
  const from = Date.now();
  await tap('Next');
  const waiting = look();
  while (look().h1 === 'Reading your page ...') await new Promise((r) => setTimeout(r, 20));
  const took = (Date.now() - from) / 1000;
  await settle();
"""


def check_a_good_link(studio):
    seen = studio.browse(PASTE % json.dumps(LINK) + """
      const q3 = look(); await tap(GREEN);
      const q4 = look(); await tap(GREEN);
      const q5 = look();
      await tap('Back'); await type('q-answer', 'Grandparents who bake'); await tap('Next');
      return { took, q3, q4, q5, q5picked: q5.choices.filter((c) => c.picked).map((c) => c.text), saved: draft().replies };""")
    assert (seen["q3"]["id"], seen["q3"]["box"]) == ("link", LINK)
    assert (seen["q4"]["id"], seen["q4"]["box"]) == ("audience", "Busy parents who want an easy treat.")
    assert (seen["q5"]["id"], seen["q5picked"]) == ("action", ["Book a call"])
    assert COULD_NOT_READ not in seen["q3"]["text"] + seen["q4"]["text"]
    assert seen["took"] < 20
    assert seen["saved"][3] == "Grandparents who bake"            # the client may change it


def test_a_good_link_opens_questions_3_4_and_5_already_filled(linked):
    check_a_good_link(linked)
    # plain text, no browser: the page was asked for once and nothing on it was run or followed
    assert linked.site.hits == ["/class"]
    assert len(linked.writer.calls) == 1                          # one writer call
    body = linked.writer.calls[0]["body"]
    told = body["messages"][-1]["content"]
    assert "Cookie class & fun" in told and "$49 a seat" in told
    assert "do not read me" not in told and "<" not in told
    assert body["reasoning_effort"] == "high" and "thinking" not in body
    offered = [o["text"] for q in questions(linked) if q["id"] == "action" for o in q["options"]]
    assert all(choice in body["messages"][0]["content"] for choice in offered)


def test_a_link_opened_again_elsewhere_still_fills_the_open_questions(linked):
    linked.browse(PASTE % json.dumps("Cookie class, shop.example.com/class.") + "return look();")
    there = linked.browse("await settle(); while (look().h1 === 'Reading your page ...')"
                          " await new Promise((r) => setTimeout(r, 20)); return look();")
    assert (there["id"], there["box"]) == ("link", "shop.example.com/class")


@pytest.mark.parametrize("link", ["https://closed.example.com/", "https://shop.example.com/gone",
                                  "https://shop.example.com/picture", "https://shop.example.com/inside"])
def test_a_dead_link_shows_the_line_and_blocks_nothing(linked, link):
    check_a_dead_link(linked, link)
    assert "/class" not in linked.site.hits                       # "/inside" sent it to this machine
    assert linked.writer.calls == []


def check_a_dead_link(studio, link):
    seen = studio.browse(PASTE % json.dumps(link) + DEAD_LINK)
    dead_link_seen(seen, link)


DEAD_LINK = """
  const q3 = look(); await tap('Next');
  const q4 = look(); await type('q-answer', 'Two words'); const two = look().buttons;
  await type('q-answer', 'Moms near town'); await tap('Next');
  const q5 = look(); await tap('Next');
  return { took, waiting, q3, q4, two, q5, on: look().id };"""


def dead_link_seen(seen, link):
    assert seen["took"] < 20
    assert COULD_NOT_READ in seen["q3"]["lines"], seen["q3"]["text"]
    assert seen["q3"]["box"] == link                              # the client's own words stay
    assert COULD_NOT_READ in seen["q4"]["lines"] and seen["q4"]["box"] == ""
    # question 4 has nothing to recommend now: no green button, and Next waits for three words
    assert "Use the recommended answer" not in seen["q4"]["buttons"] and "Next" not in seen["q4"]["buttons"]
    assert "Next" not in seen["two"]
    assert seen["q5"]["id"] == "action" and seen["on"] == "story_source"


def test_a_page_that_never_answers_gives_the_line_within_20_seconds(linked):
    """The real wait, twice at once: a page that hangs, and a service that does."""
    first = linked.start(PASTE % json.dumps("https://shop.example.com/slow") + DEAD_LINK)
    other = Studio.__new__(Studio)
    other.__dict__.update(linked.__dict__, world=linked.folder / "world-of-another-client.json")
    shutil.copy(linked.world, other.world)
    second = other.start("silent = true;" + PASTE % json.dumps(LINK) + DEAD_LINK)
    page_hangs, service_hangs = linked.finish(first), other.finish(second)
    dead_link_seen(page_hangs, "https://shop.example.com/slow")
    dead_link_seen(service_hangs, LINK)
    assert page_hangs["took"] > 5, "the page did not hang, so this proved nothing"


def test_with_no_writer_set_up_the_client_just_types(linked):
    for name in ("DS_WRITER_URL", "DS_WRITER_MODEL", "DS_WRITER_KEY"):
        del linked.env[name]
    check_a_dead_link(linked, LINK)


def test_the_client_can_type_instead_of_waiting(linked):
    seen = linked.browse("""
      silent = true;
      await start(); await tap(GREEN); await type('q-answer', '%s');
      await tap('Next'); const waiting = look();
      return { waiting, after: await tap('I will type it myself') };""" % LINK)
    assert seen["waiting"]["h1"] == "Reading your page ..."
    assert seen["after"]["id"] == "link" and COULD_NOT_READ not in seen["after"]["text"]


def test_a_link_never_points_the_service_inside(linked):
    port = linked.site.url.rsplit(":", 1)[1]
    links = ["http://127.0.0.1:%s/class" % port, "http://%d:%s/class" % (0x7f000001, port), "http://localhost:%s/class" % port,
             "http://[::1]:%s/class" % port, "http://me:pw@shop.example.com/class", "file:///etc/hosts", "", None, 7]
    said = linked.browse("""
      const key = new URLSearchParams(location.hash.slice(1)).get('k');
      const ask = (url, as = key) => service('/api/studio/read-page', { method: 'POST', headers: { 'x-ds-key': as }, body: JSON.stringify({ url }) });
      const out = [];
      for (const url of %s) { const res = await ask(url); out.push([res.status, (await res.json()).message]); }
      return { out, stranger: (await ask('%s', 'f'.repeat(64))).status };""" % (json.dumps(links), LINK))
    assert said["out"] == [[422, COULD_NOT_READ]] * len(links)
    assert said["stranger"] == 401
    assert linked.site.hits == [] and linked.writer.calls == []


# ---------------------------------------------------------------------------
# R-UI-3, T04-07 - "Why we ask" and "Back"
# ---------------------------------------------------------------------------
def why_problems(studio):
    """Every question without one short sentence, in the file or on its screen."""
    asked = questions(studio)
    bad = ["%s has no why in questions.json" % q["id"] for q in asked if not str(q.get("why") or "").strip()]
    bad += ["%s: more than one short sentence" % q["id"] for q in asked
            if len(str(q.get("why")).split()) > 20]
    seen = studio.browse("""
      await start();
      return goTo(RECAP, { story_source: "It is a client's success story. I will tell it.", shape: 'Both' });""")
    if len(seen) != 18:
        bad.append("%d screens, want 18" % len(seen))
    whys = {q["id"]: q.get("why") for q in asked}
    for k, screen in enumerate(seen):
        if "Why we ask: %s" % whys[screen["id"]] not in screen["lines"]:
            bad.append("%s does not say why we ask" % screen["id"])
        if ("Back" if k else "Home") not in screen["buttons"]:
            bad.append("%s has no way back" % screen["id"])
    return bad


def test_every_question_says_why_we_ask_and_has_back(studio):
    assert len(questions(studio)) == 18
    assert why_problems(studio) == []


# Answers that are nobody's recommended ones, so a lost answer cannot look kept.
OTHERS = """{
  video_kind: 'TV-style drama. People talk. Music plays under it. No singing.', offer: 'Hand made candles, small shop',
  link: '555 0100', audience: 'Night shift nurses in town', action: 'Join my list',
  story_source: async () => { await choose('It is a lesson I want to teach.'); await type('story', 'Rest is not lazy.'); await next(); },
  who_stars: 'Me. I will upload 1 to 3 photos.',
  characters: async () => { await choose('4'); await type('person-1-name', 'Sam'); await next(); },
}"""


def check_back_and_forward(studio):
    seen = studio.browse("""
      const answers = () => ({ id: look().id, said: look().box ?? picked(), story: (byIdNow('story') || {}).value, name: (byIdNow('person-1-name') || {}).value });
      await start();
      await goTo('look', %s);
      await choose('Sketch to Life');                      // question 9: picked, not confirmed yet
      const before = draft().replies.filter(Boolean);
      const back = [answers()];
      while (look().id !== 'audience') { await tap('Back'); back.unshift(answers()); }
      const at = look().step;
      const forward = [answers()];
      while (look().id !== 'look') { await tap('Next'); forward.push(answers()); }
      return { at, back, forward, before, after: draft().replies.filter(Boolean) };""" % OTHERS)
    assert seen["at"] == "Question 4 of 16" and len(seen["back"]) == 6
    assert seen["forward"] == seen["back"]
    assert seen["after"] == seen["before"] and len(seen["after"]) == 8
    said = {s["id"]: s for s in seen["forward"]}
    assert said["audience"]["said"] == "Night shift nurses in town"
    assert said["story_source"]["story"] == "Rest is not lazy."
    assert said["characters"]["name"] == "Sam" and said["look"]["said"] == ["Sketch to Life"]


def test_back_from_9_to_4_and_forward_again_loses_nothing(studio):
    check_back_and_forward(studio)


def test_a_question_that_appears_later_moves_no_answer(studio):
    """Back to question 7, "Someone else": Permission opens and everything after it stays put."""
    seen = studio.browse("""
      await start();
      await goTo('shape', { characters: '4', look: 'Canvas to 3D', length: '3 minutes' });
      while (look().id !== 'who_stars') await tap('Back');
      await choose('Someone else. I will upload their photos.');
      const asked = await tap('Next');
      return { asked: asked.id, saved: draft().replies };""")
    assert seen["asked"] == "permission"
    there = studio.browse("""
      const opened = look().id;
      await choose('Yes'); await tap('Next');
      const said = [];
      while (look().id !== 'shape') { said.push(picked()[0]); await tap('Next'); }
      return { opened, said, step: look().step };""")       # another browser reads the same from the draft
    assert there == {"opened": "permission", "said": ["4", "Canvas to 3D", "3 minutes"],
                     "step": "Question 12 of 17"}


def test_going_back_to_a_tv_drama_asks_the_sound_again(studio):
    """A song style is no answer to a TV drama; it is asked again, and kept for a change of mind."""
    seen = studio.browse("""
      await start();
      await goTo('quality', { sound: async () => { await tap('Show all 18'); await choose('Reggaeton'); await next(); } });
      while (look().id !== 'video_kind') await tap('Back');
      await choose('TV-style drama. People talk. Music plays under it. No singing.'); await tap('Next');
      while (look().id !== 'sound') await tap('Next');
      const tv = { text: look().text, picked: picked() };
      await tap('Next');
      const voices = look();
      while (look().id !== 'video_kind') await tap('Back');
      await choose('Music-video drama. A song tells the story.'); await tap('Next');
      while (look().id !== 'sound') await tap('Next');
      return { tv, voices: voices.choices.map((c) => c.text), music: picked() };""")
    assert "What should the music in your video feel like?" in seen["tv"]["text"]
    assert seen["tv"]["picked"] == ["Hopeful"] and len(seen["voices"]) == 6      # two people, three voices each


# ---------------------------------------------------------------------------
# The rest of the screen: parts, the green button, the microphone
# ---------------------------------------------------------------------------
def test_the_part_name_the_ready_answer_and_the_green_button(studio):
    seen = studio.browse("await start(); return goTo(RECAP);")
    at = {s["id"]: s for s in seen}
    assert at["video_kind"]["part"] == "What we are making - 1 of 5"
    assert at["who_stars"]["part"] == "The story and the people - 2 of 4"
    assert at["deliverables"]["part"] == "Quality, checks, money, what you get - 3 of 3"
    green = "Use the recommended answer"
    assert [s["id"] for s in seen if green not in s["buttons"]] == ["offer", "audience"]
    for name in ("offer", "audience"):
        assert "Next" not in at[name]["buttons"]              # dark until three words are typed
    for screen in seen:
        if screen["id"] not in ("offer", "link", "audience", "deliverables", "quality"):
            assert sum(c["picked"] for c in screen["choices"]) == 1, screen["id"]
    assert at["link"]["box"] == "nothing yet"
    assert [c["text"] for c in at["quality"]["choices"] if c["picked"]][0] == "Best"
    quick = next(c for c in at["quality"]["choices"] if c["id"] == "quick-test")
    assert quick["picked"] is False and "Which tools?" in at["quality"]["lines"]
    assert at["deliverables"]["choices"][0]["locked"] is True


def test_the_recommended_shape_and_voice_follow_the_answers(studio):
    seen = studio.browse("""
      await start();
      await goTo('shape', { length: '3 minutes', characters: async () => { await type('person-1-name', 'Theo'); await type('person-1-about', 'a tired dad'); await next(); } });
      const shape = picked(); await tap(GREEN);
      const where = look().id; await goTo('voice');
      return { shape, where, voice: picked() };""")
    assert seen == {"shape": ["Wide, for YouTube and TV"], "where": "sound", "voice": ["A man"]}


def test_the_microphone_shows_only_where_the_browser_has_one(studio):
    steps = """
      await start(); await goTo('story_source');
      await choose('It is my true story. I will tell it.');
      const mic = 'Speak instead of typing';
      const shown = look().buttons.includes(mic);
      if (!shown) return { shown, box: Boolean(byIdNow('story')) };
      await type('story', 'I started'); tapNow(mic);
      ear.onresult({ resultIndex: 0, results: [[{ transcript: ' with one oven' }]] });
      const heard = byIdNow('story').value;
      await tap('Next');
      return { shown, heard, stopped: ear.stopped, saved: draft().replies[5] };"""
    assert studio.browse(steps) == {"shown": False, "box": True}
    studio.world.write_text(json.dumps(dict(json.loads(studio.world.read_text()), r2={})), encoding="utf-8")
    heard = studio.browse(steps, speech=True)
    assert heard["shown"] and heard["heard"] == "I started with one oven" and heard["stopped"] is True
    assert json.loads(heard["saved"].split("\n")[1]) == {"story": "I started with one oven"}


# ---------------------------------------------------------------------------
# R-UI-4 - samples only when a file is there
# ---------------------------------------------------------------------------
def samples_shown(studio):
    seen = studio.browse("""
      await start();
      await goTo('look'); const looks = look(); await tap('Next');
      await goTo('sound'); const sounds = look(); await tap('Next');
      const voices = look(); await tap('Next');
      return { looks, sounds, voices, on: look().id };""")
    assert seen["on"] == "quality"                            # the questions work either way
    assert [c["text"] for c in seen["looks"]["choices"]] == [
        "Lifelike 3D", "2D Hand-Painted", "Sketch to Life", "Canvas to Life", "Canvas to 3D"]
    return [seen[k]["samples"] for k in ("looks", "sounds", "voices")]


def add_samples(studio):
    for rel in ("look/lifelike-3d.jpg", "look/notes.txt", "sound/r-b-flow.mp3", "voice/a-man.mp3"):
        path = studio.skill / "mini-app/ui/samples" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"sample")


def check_samples(studio):
    add_samples(studio)
    assert samples_shown(studio) == [["/samples/look/lifelike-3d.jpg"], ["/samples/sound/r-b-flow.mp3"],
                                     ["/samples/voice/a-man.mp3"]]


def test_a_sample_file_shows_and_no_file_means_words_only(studio):
    assert samples_shown(studio) == [[], [], []]
    studio.world.write_text(json.dumps(dict(json.loads(studio.world.read_text()), r2={})), encoding="utf-8")
    check_samples(studio)


def test_the_sample_folder_gives_out_samples_and_nothing_else(studio):
    add_samples(studio)
    got = studio.browse("""
      const out = {};
      for (const p of ['/samples/look/lifelike-3d.jpg', '/samples/look/notes.txt', '/samples/', '/samples/look/../../package.json', '/samples/look/%2e%2e%2f%2e%2e%2fpackage.json'])
        out[p] = (await service(p)).status;
      return Object.values(out);""")
    assert got == [200, 404, 404, 404, 404]


# ---------------------------------------------------------------------------
# R-PRICE-1, T04-08 - the price line
# ---------------------------------------------------------------------------
def cents(amount):
    return Decimal(amount).quantize(Decimal("0.01"), ROUND_HALF_UP)


def row(doc, name):
    rows = doc.get("models") or doc.get("entries")
    return next(r for r in rows if r["canonical_model_id"] == name)


PICTURE = "gpt-image-2-6/sunburst-image-to-image"


def fake_prices(studio):
    """Made-up prices in this install's own lists; none is a real one."""
    def video(doc):
        row(doc, "happywan/video")["pricing"].update(usd_per_second={"480P": 0.031, "720P": 0.113})
        row(doc, "happywan/video-prime")["pricing"].update(usd_per_second={"4K": 0.47})
        row(doc, "minimax-h3/reference-to-video")["pricing"] = {
            "usd_per_second": {"768P": 0.057}, "source_url": "https://kie.example.com/h3"}

    def picture(doc):
        for r in doc["models"]:
            if r["canonical_model_id"].startswith("gpt-image-2-6/sunburst"):
                r["pricing"]["usd_per_image"] = 0.083

    def audio(doc):
        row(doc, "suno-generate")["pricing"]["usd"] = 0.071
        row(doc, "ai-music-api/timeStamped-lyrics")["pricing"]["usd"] = 0.0035
        row(doc, "ai-music-api/separate-vocals")["pricing"]["by_type"]["separate_vocal"]["usd"] = 0.053
    for rel, edit in zip(LISTS, (picture, video, audio)):
        studio.change(rel, edit)


def old_card(studio):
    """This install as it was before 2026-12-29: the quality card that has Ultra."""
    shutil.copy(SKILL / "references" / "quality-modes-legacy.json", studio.skill / "references" / "quality-modes.json")


def by_the_formula(studio, seconds, pictures, mode="best", shapes=1):
    """R-PRICE-1 worked out here from this install's lists: (dollars, what is left out)."""
    image, video, audio = (studio.read(rel) for rel in LISTS)
    modes = json.loads((studio.skill / "references/quality-modes.json").read_text(encoding="utf-8"))
    chosen = modes["ultra"] if mode == "ultra" else next(m for m in modes["modes"] if m["id"] == mode)

    def price(pricing, usd):
        return Decimal(str(usd)) if usd and pricing.get("source_url") else None

    clip = row(video, chosen["video_model"]).get("pricing") or {}
    song = row(audio, "suno-generate")
    timing, split = (row(audio, "ai-music-api/" + n)["pricing"] for n in ("timeStamped-lyrics", "separate-vocals"))
    image = row(image, PICTURE)["pricing"]
    requests = -(-3 // song["takes_per_request"])
    parts = [
        ("video clips", seconds * shapes * chosen.get("takes_per_piece", 1),
         price(clip, (clip.get("usd_per_second") or {}).get(chosen["resolution"]))),
        ("pictures", pictures, price(image, image.get("usd_per_image"))),
        ("songs", requests, price(song["pricing"], song["pricing"].get("usd"))),
        ("word times", 3, price(timing, timing.get("usd"))),
        ("the voice split", 1, price(split, split["by_type"]["separate_vocal"].get("usd"))),
    ]
    total = sum(count * usd for _, count, usd in parts if usd is not None)
    return cents(total * Decimal("1.15")), [name for name, _, usd in parts if usd is None]


def words_for(total, left):
    names = " and ".join([", ".join(left[:-1])] * (len(left) > 1) + left[-1:])
    if "video clips" in left:
        return "no price yet for %s" % names
    return "about $%s%s" % (total, ", plus %s" % names if left else "")


def pictures_for(seconds, people=2):
    """planner.py's floor: a face and a body each, the places, the product, one style picture."""
    return 2 * people + -(-seconds // 45) + 1 + 1


SEE_PRICES = """
  await start();
  await goTo('length'); const length = look(); await tap(GREEN);
  const shape = look(); await tap(GREEN);
  await goTo('quality'); const quality = look();
  await choose('quick-test'); const test = look();
  await choose('quick-test');
  await goTo('deliverables');
  return { length, shape, quality, test, limit: byIdNow('spend').value, last: look() };"""


def prices_of(screen):
    """Choice -> its price. "Which tools?" names some choices again, lower down and unpriced."""
    return {c["text"]: c["price"] for c in reversed(screen["choices"])}


def check_the_price_line(studio):
    """Every price on the screen against the formula, to the cent."""
    seen = studio.browse(SEE_PRICES)
    for text, seconds in (("1 minute", 60), ("90 seconds", 90), ("2 minutes", 120), ("3 minutes", 180), ("5 minutes", 300)):
        want = words_for(*by_the_formula(studio, seconds, pictures_for(seconds)))
        assert prices_of(seen["length"])[text] == want, text
    one, left = by_the_formula(studio, 60, 8)
    two, _ = by_the_formula(studio, 60, 8, shapes=2)
    shape = prices_of(seen["shape"])
    assert shape["Tall, for phones"] == words_for(one, left)
    assert shape["Both"] == "about $%s more" % (two - one)
    quality = prices_of(seen["quality"])
    ultra = "ultra" in studio.read("75-drama-song-ad-factory/references/quality-modes.json")
    assert ("Ultra" in quality) == ultra                      # today's card does not have it
    for text, mode in (("Best", "best"), ("Lower cost", "lower-cost")) + (("Ultra", "ultra"),) * ultra:
        assert quality[text] == words_for(*by_the_formula(studio, 60, 8, mode)), text
    rate = Decimal(str(row(studio.read(LISTS[1]), "happywan/video")["pricing"]["usd_per_second"]["480P"]))
    test = prices_of(seen["test"])
    assert test["15 seconds"] == "about $%s" % cents(rate * 15)
    assert test["30 seconds"] == "about $%s" % cents(rate * 30)
    assert seen["length"]["running"] == ""                    # no length yet: no number
    assert seen["last"]["running"] == "Your video: " + words_for(one, left).replace("$%s" % one, "$%s so far" % one)
    assert seen["limit"] == "$%s" % cents(one * Decimal("1.25"))
    return seen


def test_with_fake_prices_the_line_matches_the_formula_to_the_cent(studio):
    fake_prices(studio)
    seen = check_the_price_line(studio)
    assert "plus" not in seen["last"]["running"]              # every part has a price
    # one by hand: (60 x .031 + 8 x .083 + 2 x .071 + 3 x .0035 + .053) x 1.15 = 3.138925
    assert prices_of(seen["length"])["1 minute"] == "about $3.14"


def test_the_old_card_still_prices_every_choice_it_had(studio):
    fake_prices(studio)
    old_card(studio)
    # one by hand: (60 x .113 + 8 x .083 + 2 x .071 + 3 x .0035 + .053) x 1.15 = 8.796925
    assert prices_of(check_the_price_line(studio)["length"])["1 minute"] == "about $8.80"


def test_the_shipped_lists_make_no_number_up(studio):
    check_the_price_line(studio)


def test_with_the_picture_price_gone_the_line_says_plus_pictures(studio):
    fake_prices(studio)
    studio.change(LISTS[0], lambda doc: [r["pricing"].update(usd_per_image=None) for r in doc["models"]
                                         if "usd_per_image" in (r.get("pricing") or {})])
    seen = check_the_price_line(studio)
    assert prices_of(seen["length"])["1 minute"] == "about $2.38, plus pictures"
    assert seen["last"]["running"] == "Your video: about $2.38 so far, plus pictures"


@pytest.mark.parametrize("rel, name, left", [(LISTS[0], None, "plus pictures"), (LISTS[2], "suno-generate", "plus songs"),
                                             (LISTS[1], "happywan/video", "no price yet for video clips")])
def test_a_price_without_the_link_it_came_from_is_no_price(studio, rel, name, left):
    fake_prices(studio)

    def unlink(doc):
        for r in doc.get("models") or doc["entries"]:
            if r.get("pricing") and (r["canonical_model_id"] == name if name else "sunburst" in r["canonical_model_id"]):
                r["pricing"]["source_url"] = None
    studio.change(rel, unlink)
    line = studio.browse("await start(); await goTo('length'); return look();")["choices"][0]["price"]
    assert left in line and line == words_for(*by_the_formula(studio, 60, 8))
    assert ("$" in line) == ("video" not in left)


def test_ultra_is_not_a_choice_without_its_price(studio):
    ask = "if (look().h1.startsWith('Welcome')) await start(); await goTo('quality'); return look();"
    assert "Ultra" not in [c["text"] for c in studio.browse(ask)["choices"]]      # not on today's card
    old_card(studio)
    shown = [c["text"] for c in studio.browse(ask)["choices"]]
    assert "Ultra" in shown
    studio.change(LISTS[1], lambda doc: row(doc, "happywan/video-prime").pop("pricing"))
    assert "Ultra" not in [c["text"] for c in studio.browse(ask)["choices"]]


def check_more_pictures_cost_more(studio):
    """A 30-picture plan against a 10-picture plan, and 4 people against 1 on the screen."""
    ten, thirty = studio.browse("""
      const session = await (await fetch('/api/studio/session', { headers: { 'x-ds-key': new URLSearchParams(location.hash.slice(1)).get('k') } })).json();
      return [10, 30].map((pictures) => page.priceWords(page.estimate(session.prices, { seconds: 60, shapes: 1, quality: 'best', pictures })));""")
    want = [by_the_formula(studio, 60, n)[0] for n in (10, 30)]
    assert [ten, thirty] == ["about $%s" % w for w in want] and want[1] > want[0]
    seen = {}
    for people in (1, 4):
        studio.world.write_text(json.dumps(dict(json.loads(studio.world.read_text()), r2={})), encoding="utf-8")
        line = studio.browse("await start(); await goTo('length', { characters: '%d' }); return look();" % people)
        seen[people] = line["choices"][0]["price"]
        assert seen[people] == "about $%s" % by_the_formula(studio, 60, pictures_for(60, people))[0]
    assert seen[1] != seen[4]


def test_a_30_picture_plan_costs_more_than_a_10_picture_plan(studio):
    fake_prices(studio)
    check_more_pictures_cost_more(studio)


# ---------------------------------------------------------------------------
# Planted faults: each one breaks the copy, and its check must go red
# ---------------------------------------------------------------------------
def no_why(studio):
    path = studio.skill / "mini-app/ui/questions.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["questions"][10]["why"] = ""
    path.write_text(json.dumps(doc), encoding="utf-8")


def code(rel, old, new):
    return lambda studio: studio.break_code(rel, old, new)


def whys_hold(studio):
    assert why_problems(studio) == []


FAULTS = {
    "a question has no why": (no_why, whys_hold),
    "the page does not draw the why": (
        code("ui/studio.js", "`Why we ask: ${q.why}`", "q.title"), whys_hold),
    "Back forgets the answers": (
        code("ui/studio.js", "secondary(\"Back\", () => { state.note = \"\"; state.qIndex = i - 1; render(); })\n"
                             "        : secondary(\"Home\", () => setPage(\"start\")),\n    ].filter(Boolean)),\n",
             "secondary(\"Back\", () => { delete state.given[q.id]; delete state.edits[q.id]; state.qIndex = i - 1; render(); })\n"
             "        : secondary(\"Home\", () => setPage(\"start\")),\n    ].filter(Boolean)),\n"),
        check_back_and_forward),
    "an answer is not saved": (
        code("ui/studio.js", "  state.uploadIds = cardFiles();\n  await saveDraft();\n", "  state.uploadIds = cardFiles();\n"),
        check_come_back),
    "the link opens on the home screen": (
        code("ui/studio.js", "if (!fromHash.page && state.replies.some(Boolean)) state.page = \"questions\";", ""),
        check_come_back),
    "a sample file is ignored": (
        code("service/src/index.js", "/^\\/samples\\/[a-z_]+\\/", "/^\\/sample\\/[a-z_]+\\/"), check_samples),
    "a missing sample still shows a player": (
        code("ui/studio.js", "    if (!there) return;\n", ""), check_samples),
    "the 15 percent for remakes is dropped": (
        code("ui/studio.js", "const REMAKES = 0.15;", "const REMAKES = 0;"), check_the_price_line),
    "a missing price counts as nothing and is not named": (
        code("ui/studio.js", "    else left.push(name);\n", ""), check_the_price_line),
    "the picture count does not reach the price": (
        code("ui/studio.js", "add(list.picture, plan.pictures, \"pictures\");", "add(list.picture, 8, \"pictures\");"),
        check_more_pictures_cost_more),
}
NEEDS_FAKE_PRICES = (check_more_pictures_cost_more,)


@pytest.mark.parametrize("name", FAULTS)
def test_a_planted_fault_turns_its_check_red(studio, name):
    plant, check = FAULTS[name]
    if check in NEEDS_FAKE_PRICES:
        fake_prices(studio)
    plant(studio)
    with pytest.raises(AssertionError):
        check(studio)


def test_a_filled_answer_that_never_reaches_the_page_turns_the_link_check_red(linked):
    linked.break_code("service/src/page-read.js", "{ link: address, audience, action, has_price: hasPrice }",
                      "{ link: address, audience: '', action, has_price: hasPrice }")
    with pytest.raises(AssertionError):
        check_a_good_link(linked)


def test_a_dead_link_said_nothing_about_turns_the_link_check_red(linked):
    linked.break_code("ui/studio.js", "state.pages[link] === \"failed\" ? el(\"p\"", "false ? el(\"p\"")
    with pytest.raises(AssertionError):
        check_a_dead_link(linked, "https://closed.example.com/")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))

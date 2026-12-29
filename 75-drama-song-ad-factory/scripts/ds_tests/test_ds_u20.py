#!/usr/bin/env python3
"""U20: the plan screen and Lock it in.

Covers R-UI-1, T04-12 and T04-13, and that the mini app draws U22's one progress
block from progress.py's own data.

Every check runs on a clean install: a fresh scratch folder holding a copy of the
mini app, the three model lists and the quality modes. A "browser" is one Node
process that loads the real page (ui/studio.js) with a small stand-in for the
screen and sends its calls to the real service (service/src/index.js). Nothing
is made before "Lock it in": the test checks the service's own records. The
planted faults at the end break the copy and must turn it red.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u20.py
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
import itertools
import json
import shutil
import subprocess
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
LISTS = ("66-kie-image/models.json", "67-kie-video/models.json", "68-kie-audio/models.json")
ADMIN = "admin-value-for-tests"
CLIENT = "c-" + "a1" * 16
OFFER = "The cookie class, learn to decorate"
MOMS = "Moms who want a fun day out."
PLAN_TITLE = "Read this back, then lock it in"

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

const realFetch = globalThis.fetch;
const sent = [];
const refused = [];
let busy = 0;
globalThis.fetch = async (input, init = {}) => {
  const url = String(input);
  if (url.startsWith('/')) {
    sent.push(`${init.method || 'GET'} ${url}`);
    busy += 1;
    try { return await service(url, init); } finally { busy -= 1; }
  }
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

const questions = JSON.parse(readFileSync(`${job.skill}/mini-app/ui/questions.json`, 'utf8')).questions;
const settle = async () => { for (let quiet = 0; quiet < 4;) { await new Promise((r) => setTimeout(r, 1)); quiet = busy ? 0 : quiet + 1; } };
const waitService = async (ms = 150) => { await new Promise((r) => setTimeout(r, ms)); await settle(); };
const nodes = (tag) => walk(frame.main).filter((n) => n.tagName === tag);
const labelOf = (input) => walk(nodes('LABEL').find((n) => n.attrs.for === input.attrs.id));
const raw = (n) => (n.textContent || '') + (n.children || []).map(raw).join('');
const words = (n) => raw(n).replace(/\s+/g, ' ').trim();

/** What the client sees now. */
function look() {
  const h1 = (nodes('H1')[0] || {}).textContent;
  const question = questions.find((q) => q.title === h1);
  const plan = nodes('BUTTON').filter((n) => n.attrs['data-change']).map((n) => ({ q: n.attrs['data-change'], text: n.textContent }));
  return {
    h1, h2: (nodes('H2')[0] || {}).textContent || '', id: question ? question.id : h1, step: frame['step-label'].textContent, status: frame.status.textContent,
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
    actionButtons: nodes('DIV').filter((n) => (n.attrs.class || '').split(' ').includes('actions'))
      .flatMap((n) => walk(n).filter((x) => x.tagName === 'BUTTON' && !x.disabled).map((x) => x.textContent)),
    plan,
    planLines: nodes('P').filter((n) => (n.attrs.class || '').split(' ').includes('plan-line')).map((n) => ({
      text: words(n),
      qids: walk(n).filter((x) => x.tagName === 'BUTTON').map((x) => x.attrs['data-change'] || ''),
    })),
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

/** Tap a plan line by the question it changes (optionally the line holding `part`). */
async function tapPlan(qid, part = null) {
  const all = walk(frame.main).filter((n) => n.tagName === 'BUTTON' && n.attrs['data-change'] === qid);
  const b = part == null ? all[0] : all.find((n) => n.textContent.includes(part));
  if (!b) throw new Error(`no plan line for ${qid} on: ${look().text}`);
  if (b.disabled) throw new Error(`plan line for ${qid} is not lit on: ${look().text}`);
  await b.fire('click');
  await settle();
  return look();
}

const GREEN = 'Use the recommended answer';
const next = () => tap(look().buttons.includes('Next') || !look().buttons.includes('Read the recap') ? 'Next' : 'Read the recap');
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
const PLAN = 'Read this back, then lock it in';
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
            (skills / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(SKILL.parent / rel, skills / rel)
        (self.skill / "references").mkdir(parents=True, exist_ok=True)
        for card in ("quality-modes.json", "quality-modes-legacy.json"):
            shutil.copy(SKILL / "references" / card, self.skill / "references")
        self.skills, self.runs = skills, itertools.count()
        self.env = {"DS_ADMIN_KEY": ADMIN}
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

    def start(self, steps):
        name = "browser-%d" % next(self.runs)
        script, job, out = (self.folder / (name + end) for end in (".mjs", ".job.json", ".out.json"))
        script.write_text(BROWSER.replace("/*STEPS*/", steps), encoding="utf-8")
        job.write_text(json.dumps({
            "skill": str(self.skill), "world": str(self.world), "out": str(out), "link": self.link,
            "env": self.env, "offer": OFFER, "moms": MOMS,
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

    def browse(self, steps):
        return self.finish(self.start(steps))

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


# ---------------------------------------------------------------------------
# Fake prices, worked out from this install's own model lists (same as U19)
# ---------------------------------------------------------------------------
def cents(amount):
    return Decimal(amount).quantize(Decimal("0.01"), ROUND_HALF_UP)


def row(doc, name):
    rows = doc.get("models") or doc.get("entries")
    return next(r for r in rows if r["canonical_model_id"] == name)


PICTURE = "gpt-image-2-6/sunburst-image-to-image"


def fake_prices(studio):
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


def by_the_formula(studio, seconds, pictures, mode="best", shapes=1):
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


def pictures_for(seconds, people=2):
    return 2 * people + -(-seconds // 45) + 1 + 1


# ---------------------------------------------------------------------------
# R-UI-1, T04-12 - the plan screen is the whole order in plain words
# ---------------------------------------------------------------------------
def check_plan_screen(studio):
    seen = studio.browse("""
      await start(); await goTo(PLAN);
      return { at: look(), visible: page.state.visible.map((q) => q.id) };""")
    at, visible = seen["at"], seen["visible"]
    assert at["id"] == PLAN_TITLE and at["h1"] == PLAN_TITLE
    assert at["h2"] == "Here is your video."
    for text in ("music-video drama", "1 minute", OFFER, MOMS, "2 characters", "Lifelike 3D look",
                 "Tall, for phones", "Where it will run: Facebook or Instagram ad",
                 "Soul Ballad, a woman sings.", "Best quality",
                 "You will see the script, the song choices and the pictures first.",
                 "You get: The video, a copy with captions, 3 short clips for social, a cover picture, post text.",
                 "It should cost ", "Never over $", "without asking you."):
        assert text in at["text"], text
    assert at["actionButtons"] == ["Lock it in"]
    assert "Change an answer" not in at["buttons"]
    lines = at["planLines"]
    assert len(lines) >= 8
    for line in lines:
        assert line["text"] and line["qids"] and all(line["qids"]), line
    assert {b["q"] for b in at["plan"]} == set(visible)
    return seen


def test_the_plan_screen_shows_the_whole_order_in_plain_words(studio):
    check_plan_screen(studio)


# Each visible question has a line that opens it; the new answer shows on return.
# (action snippet, words the plan must now show, words that must be gone)
ALT = {
    "video_kind": ("await choose('TV-style drama. People talk. Music plays under it. No singing.');",
                   "TV-style drama", "Soul Ballad"),
    "offer": ("await type('q-answer', 'Hand made candles, small shop');", "Hand made candles, small shop", None),
    "link": ("await type('q-answer', '555 0100');", "555 0100", None),
    "audience": ("await type('q-answer', 'Night shift nurses in town');", "Night shift nurses in town", None),
    "action": ("await choose('Book a call');", "At the end they should book a call", None),
    "story_source": ("await choose('It is a lesson I want to teach.');", "It is a lesson I want to teach", None),
    "who_stars": ("await choose('Me. I will upload 1 to 3 photos.');", "Me. I will upload 1 to 3 photos", None),
    "characters": ("await choose('3');", "3 characters", None),
    "look": ("await choose('2D Hand-Painted');", "2D Hand-Painted look", None),
    "length": ("await choose('90 seconds');", "90 seconds", None),
    "shape": ("await choose('Wide, for YouTube and TV');", "Wide, for YouTube and TV", "Where it will run"),
    "where": ("await choose('TikTok ad');", "Where it will run: TikTok ad", None),
    "sound": ("await choose('R&B Flow');", "R&B Flow", None),
    "voice": ("await choose('A man');", "a man sings", None),
    "quality": ("await choose('Lower cost');", "Lower cost quality", None),
    "checkpoints": ("await choose('Only the script.');", "You will see only the script first", None),
    "deliverables": ("await type('spend', '$45');", "Never over $45.00 without asking you.", None),
}


def round_trip(studio, qid, action, expected):
    seen = studio.browse("""
      await start(); await goTo(PLAN);
      const before = look();
      await tapPlan(%s);
      const opened = look();
      %s
      await next();
      const after = look();
      return { before: before.text, opened, after };""" % (
        json.dumps(qid), action))
    title = next(q["title"] for q in json.loads(
        (studio.skill / "mini-app/ui/questions.json").read_text(encoding="utf-8"))["questions"] if q["id"] == qid)
    assert seen["opened"]["id"] == qid and seen["opened"]["h1"] == title, seen["opened"]["h1"]
    assert seen["after"]["id"] == PLAN_TITLE and seen["after"]["h1"] == PLAN_TITLE
    assert expected in seen["after"]["text"], seen["after"]["text"]
    assert any(expected in ln["text"] for ln in seen["after"]["planLines"] if qid in ln["qids"]), seen["after"]["planLines"]
    assert seen["after"]["text"] != seen["before"]
    return seen


@pytest.mark.parametrize("qid", list(ALT))
def test_tapping_each_plan_line_opens_its_question_and_comes_back_with_the_new_answer(tmp_path, qid):
    studio = Studio(tmp_path / qid)
    action, expected, absent = ALT[qid]
    seen = round_trip(studio, qid, action, expected)
    if absent:
        assert absent not in seen["after"]["text"]


def check_missing_blocks_lock(studio):
    seen = studio.browse("""
      await start(); await goTo(PLAN);
      await tapPlan('who_stars');
      await choose('Someone else. I will upload their photos.');
      await next();
      const missing = look();
      await tapPlan('permission');
      const opened = look();
      await choose('Yes');
      await next();
      const after = look();
      return { missing, opened, after };""")
    assert "Permission: not answered yet" in seen["missing"]["text"]
    assert "One line is still empty. Tap it to answer before locking in." in seen["missing"]["text"]
    assert seen["missing"]["actionButtons"] == [] and "Lock it in" not in seen["missing"]["buttons"]
    assert seen["opened"]["id"] == "permission"
    assert seen["after"]["id"] == PLAN_TITLE
    assert "Permission: Yes" in seen["after"]["text"]
    assert seen["after"]["actionButtons"] == ["Lock it in"]


def test_a_line_that_is_still_empty_stops_lock_it_in_until_it_is_answered(studio):
    check_missing_blocks_lock(studio)


# ---------------------------------------------------------------------------
# R-UI-1, T04-12 - nothing is made before Lock it in
# ---------------------------------------------------------------------------
def check_nothing_before_lock(studio):
    seen = studio.browse("""
      await start(); await goTo(PLAN);
      const locked = look();
      const key = new URLSearchParams(location.hash.slice(1)).get('k');
      const before = {
        orders: Object.keys(world.kv).filter((k) => k.startsWith('order:')).length,
        inbox: Object.keys(world.r2).filter((k) => k.includes('inbox')).length,
        orderCalls: sent.filter((s) => s.includes('/api/studio/orders')).length,
        sessionOrders: (await (await fetch('/api/studio/session', { headers: { 'x-ds-key': key } })).json()).orders.length,
        draftReplies: ((draft() || {}).replies || []).length,
      };
      await tap('Lock it in'); await settle();
      const after = look();
      const orders = Object.keys(world.kv).filter((k) => k.startsWith('order:')).map((k) => JSON.parse(world.kv[k]));
      return { locked, before, after, orders,
               orderCalls: sent.filter((s) => s.includes('/api/studio/orders')),
               inbox: Object.keys(world.r2).filter((k) => k.includes('inbox')) };""")
    assert seen["locked"]["id"] == PLAN_TITLE and seen["locked"]["actionButtons"] == ["Lock it in"]
    assert seen["before"]["orders"] == 0 and seen["before"]["inbox"] == 0
    assert seen["before"]["orderCalls"] == 0 and seen["before"]["sessionOrders"] == 0
    assert seen["before"]["draftReplies"] >= 16            # answers saved, no order yet
    assert seen["orderCalls"] == ["POST /api/studio/orders"]
    assert len(seen["orders"]) == 1 and seen["inbox"]
    order = seen["orders"][0]
    assert order["state"] == "waiting" and order["paid_started"] is False
    assert seen["after"]["h1"] == "Order received"


def test_nothing_is_made_before_lock_it_in(studio):
    check_nothing_before_lock(studio)


# ---------------------------------------------------------------------------
# T04-13 - the spending limit is the estimate plus 25 percent, and can change
# ---------------------------------------------------------------------------
def check_t04_13(studio):
    total1 = by_the_formula(studio, 60, pictures_for(60))[0]
    total4 = by_the_formula(studio, 60, pictures_for(60, 4))[0]
    limit1, limit4 = cents(total1 * Decimal("1.25")), cents(total4 * Decimal("1.25"))
    seen = studio.browse("""
      await start(); await goTo(PLAN);
      const plan1 = look();
      await tapPlan('characters'); await choose('4'); await next();
      const plan4 = look();
      await tapPlan('deliverables', 'You get:');
      const q = look(); const box = byIdNow('spend').value;
      await type('spend', '$45'); await next();
      const plan45 = look();
      const reply = draft().replies.find((r) => r.includes('"spend"'));
      const draftSpend = JSON.parse(reply.split('\\n')[1]).spend;
      await tap('Lock it in'); await settle();
      const order = JSON.parse(world.kv[Object.keys(world.kv).find((k) => k.startsWith('order:'))]);
      const dr = order.replies[order.reply_ids.indexOf('deliverables')];
      return { plan1: plan1.text, plan4: plan4.text, q: { id: q.id, h1: q.h1, box },
               plan45: plan45.text, draftSpend, orderSpend: JSON.parse(dr.split('\\n')[1]).spend };""")
    assert "It should cost about $%s." % total1 in seen["plan1"]
    assert "Never over $%s without asking you." % limit1 in seen["plan1"]
    assert total4 > total1
    assert "It should cost about $%s." % total4 in seen["plan4"]
    assert "Never over $%s without asking you." % limit4 in seen["plan4"]
    assert seen["q"]["id"] == "deliverables" and seen["q"]["box"] == "$%s" % limit4
    assert "Never over $45.00 without asking you." in seen["plan45"]
    assert seen["draftSpend"] == 45 and seen["orderSpend"] == 45


def test_t04_13_the_spending_limit_shows_the_estimate_plus_25_percent_and_can_be_changed(studio):
    fake_prices(studio)
    check_t04_13(studio)


# ---------------------------------------------------------------------------
# U22 carry - the mini app draws the one progress block from progress.py's data
# ---------------------------------------------------------------------------
STEPS = [
    {"name": "Story and words", "says": "done"},
    {"name": "Song", "says": "done - you picked song 2"},
    {"name": "Pictures", "says": "8 of 8"},
    {"name": "Video", "says": "1 of 2 being made"},
    {"name": "Lip sync check", "says": "waiting on video"},
    {"name": "Putting it together", "says": "waiting"},
]
BLOCK_1 = {
    "run": "run", "done": 15, "total": 44, "bar": "[#######-------------]", "steps": STEPS,
    "next": "Nothing is needed from you right now.", "why": None,
}
BLOCK_2 = dict(BLOCK_1, done=27, bar="[############--------]", why={
    "what_went_wrong": "The video maker is busy, so 2 clips are taking longer.",
    "what_to_do": "You do not need to do anything.",
    "back_on_track": "We keep checking, and your video carries on by itself.",
})


def check_progress(studio):
    seen = studio.browse("""
      await start(); await goTo(PLAN); await tap('Lock it in'); await settle();
      const received = look();
      const order = JSON.parse(world.kv[Object.keys(world.kv).find((k) => k.startsWith('order:'))]);
      const cRes = await service('/api/studio/admin/pairing-code', { method: 'POST',
        body: JSON.stringify({ admin_key: env.DS_ADMIN_KEY, client_id: order.client_id }) });
      const { code } = await cRes.json();
      const pRes = await service('/api/studio/pair', { method: 'POST',
        body: JSON.stringify({ code, computer_name: 'test-box' }) });
      const { key: machine } = await pRes.json();
      const push = async (block) => (await service('/api/studio/checkin', { method: 'POST',
        headers: { 'x-ds-key': machine },
        body: JSON.stringify({ agnes_progress: { [order.order_id]: block } }) })).status;
      const s1 = await push(%s);
      await tap('See my project'); await waitService();
      const shown = look();
      const s2 = await push(%s);
      await tap('Check for updates'); await waitService();
      const stalled = look();
      return { received, s1, s2, shown, stalled };""" % (json.dumps(BLOCK_1), json.dumps(BLOCK_2)))
    assert seen["received"]["h1"] == "Order received"
    assert "We have started. You can close this page. We will message you when we need you." in seen["received"]["text"]
    assert seen["s1"] == 200 and seen["s2"] == 200
    shown = seen["shown"]["text"]
    for part in ("Your video: 15 of 44 parts done", "[#######-------------]",
                 "Story and words: done", "Song: done - you picked song 2", "Pictures: 8 of 8",
                 "Video: 1 of 2 being made", "Lip sync check: waiting on video",
                 "Putting it together: waiting", "Nothing is needed from you right now."):
        assert part in shown, part
    stalled = seen["stalled"]["text"]
    for part in ("Your video: 27 of 44 parts done", "[############--------]",
                 "What went wrong: The video maker is busy, so 2 clips are taking longer.",
                 "What to do: You do not need to do anything.",
                 "Getting back on track: We keep checking, and your video carries on by itself."):
        assert part in stalled, part


def test_the_mini_app_draws_the_u22_progress_block(studio):
    check_progress(studio)


# ---------------------------------------------------------------------------
# The quick test line on the plan (R-VID-8 price shown when it is on)
# ---------------------------------------------------------------------------
def test_the_plan_shows_the_quick_test_when_it_is_on(studio):
    fake_prices(studio)
    seen = studio.browse("""
      await start();
      await goTo(PLAN, { quality: async () => { await choose('quick-test'); await choose('30 seconds'); await next(); } });
      const at = look();
      await tapPlan('quality', 'First we make');
      return { at, opened: look() };""")
    assert "First we make a 30-second test for about $" in seen["at"]["text"]
    assert seen["opened"]["id"] == "quality"


# ---------------------------------------------------------------------------
# Planted faults: each one breaks the copy, and its check must go red
# ---------------------------------------------------------------------------
def code(rel, old, new):
    return lambda studio: studio.break_code(rel, old, new)


def needs_fake(studio):
    fake_prices(studio)
    check_t04_13(studio)


FAULTS = {
    "a question opened from a plan line does not come back to the plan": (
        code("ui/studio.js", '  if (state.editingFromPlan) { setPage("recap"); return; }\n', ""),
        lambda studio: round_trip(studio, "look", "await choose('2D Hand-Painted');", "2D Hand-Painted look")),
    "Lock it in is shown while a line is still empty": (
        code("ui/studio.js", '    missing ? null : el("div", { class: "actions" }, [lockInButton()]),',
             '    el("div", { class: "actions" }, [lockInButton()]),'),
        check_missing_blocks_lock),
    "the spending limit is not the estimate plus 25 percent": (
        code("ui/studio.js", "  return usd == null ? null : cents(usd * part.recommended_multiplier);",
             "  return usd == null ? null : cents(usd);"),
        needs_fake),
    "the plan screen does not draw the U22 progress block": (
        code("ui/studio.js", "  if (!isProgressBlock(p)) {", "  if (true) {"),
        check_progress),
}


@pytest.mark.parametrize("name", FAULTS)
def test_a_planted_fault_turns_its_check_red(studio, name):
    plant, check = FAULTS[name]
    plant(studio)
    with pytest.raises(AssertionError):
        check(studio)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))

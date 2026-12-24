// The material box (extracted_substance, order 7.1, a box on source_kind):
// shown with its per-pick prompt and required whenever the person picks
// Upload a file, Paste a link or Talk it out, for EVERY kind of deck, and
// also for a content deck that picks start_fresh. Never otherwise. Page door
// against the real deployed-r2 worker (U22 harness). The chat door twin of
// this test is in U46 (test_u46_chat_intake.py).
//   node --test material_box.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { bootPage, loadWorker, until, findIn, QUESTIONS_JSON } from "../U22/page_harness.mjs";

const { R2Shim, WorkerHarness, worker } = await loadWorker();

const BOX_PROMPTS = QUESTIONS_JSON.questions.find((q) => q.id === "extracted_substance").box_prompts;

function makeHarness() {
  const h = new WorkerHarness(worker, { STORE: new R2Shim(), INTAKE_ADMIN_TOKEN: "admin-tok" });
  return h;
}

async function mint(h, runId) {
  const res = await h.handle("POST", "/api/sessions", { token: "admin-tok", body: {
    run_id: runId, box_id: "box1", questions_payload: QUESTIONS_JSON,
    company_id: "acme", installation_id: "install-test", presentation_id: "presentation-test" } });
  assert.equal(res.status, 201, JSON.stringify(res.body));
  return res.body;
}

async function answersAt(h, token) {
  const res = await h.handle("GET", "/api/sessions/" + token + "/answers?since=0");
  return Object.fromEntries(res.body.answers.map((a) => [a.question_id, a.value]));
}

/** Walk screens until `stop` is on screen (not answered), applying steps. */
async function walkTo(p, steps, stop) {
  for (let i = 0; i < 60; i++) {
    await until(() => p.isPlan() || p.curQ(), "a screen");
    if (p.isPlan()) return;
    const q = p.curQ();
    if (q.id === stop) return;
    const s = steps[q.id] || {};
    if (s.pick) p.optBtn(s.pick).click();
    if (s.type) p.typeInto(s.type);
    const btn = p.primaryBtn();
    assert.equal(btn.disabled, false, "no one-tap answer on " + q.id + ": " + p.txt().slice(0, 300));
    btn.click();
    await until(() => p.isPlan() || (p.curQ() && p.curQ() !== q), "the screen after " + q.id);
  }
  throw new Error("never reached " + stop);
}

const boxInput = (p) => findIn(p.stage, (e) => e.tagName === "INPUT" && e.getAttribute("type") === "text");

async function atSourceKind(p, steps) {
  await walkTo(p, steps, "source_kind");
  assert.equal(p.curQ().id, "source_kind", p.txt().slice(0, 300));
}

test("page: a Signature talk-it-out shows the box, blocks Continue without it, and saves the words", async () => {
  const h = makeHarness();
  const { token } = await mint(h, "u45-material-sig-talk");
  const p = bootPage({ token, h, helpers: null });
  await atSourceKind(p, {
    presentation_type: { pick: "My Signature talk" },
    topic: { type: "A calm home for busy families" },
    audience: { type: "busy parents, 30 to 50" },
    goal: { pick: "Just learn" },
  });
  p.optBtn("Talk it out").click();
  assert.ok(p.txt().includes(BOX_PROMPTS.talk_it_out), "box prompt on screen: " + p.txt().slice(0, 400));
  assert.equal(p.primaryBtn().disabled, true, "Continue must stay blocked while the box is empty");
  const inp = boxInput(p);
  assert.ok(inp, "the material box input is on the source_kind screen");
  inp.value = "calm mornings; the two-hour reset; asking for help";
  inp.oninput();
  assert.equal(p.primaryBtn().disabled, false, "Continue frees once the box holds words");
  p.primaryBtn().click();
  await until(() => p.curQ() && p.curQ().id === "people_in_pictures", "people_in_pictures after source_kind");
  assert.equal((await answersAt(h, token)).extracted_substance,
    "calm mornings; the two-hour reset; asking for help");
});

test("page: a selling paste-link shows its box prompt and saves the link", async () => {
  const h = makeHarness();
  const { token } = await mint(h, "u45-material-sell-paste");
  const p = bootPage({ token, h, helpers: null });
  await atSourceKind(p, {
    presentation_type: { pick: "A brand-new talk" },
    topic: { type: "Why small shops lose good workers" },
    audience: { type: "gym owners" },
    goal: { pick: "Buy my offer" },
  });
  p.optBtn("Paste a link").click();
  assert.ok(p.txt().includes(BOX_PROMPTS.paste_link), "box prompt on screen: " + p.txt().slice(0, 400));
  assert.equal(p.primaryBtn().disabled, true, "Continue must stay blocked while the box is empty");
  const inp = boxInput(p);
  assert.ok(inp, "the material box input is on the source_kind screen");
  inp.value = "https://example.com/workshop.pdf";
  inp.oninput();
  assert.equal(p.primaryBtn().disabled, false);
  p.primaryBtn().click();
  await until(() => p.curQ() && p.curQ().id === "people_in_pictures", "people_in_pictures after source_kind");
  assert.equal((await answersAt(h, token)).extracted_substance, "https://example.com/workshop.pdf");
});

test("page: a Signature start-fresh shows no material box and Continue is free", async () => {
  const h = makeHarness();
  const { token } = await mint(h, "u45-material-sig-fresh");
  const p = bootPage({ token, h, helpers: null });
  await atSourceKind(p, {
    presentation_type: { pick: "My Signature talk" },
    topic: { type: "A calm home for busy families" },
    audience: { type: "busy parents, 30 to 50" },
    goal: { pick: "Just learn" },
  });
  p.optBtn("No, start fresh").click();
  assert.ok(!p.txt().includes(BOX_PROMPTS.start_fresh), "no material box for start fresh: " + p.txt().slice(0, 400));
  assert.equal(boxInput(p), null, "no material box input for start fresh");
  assert.equal(p.primaryBtn().disabled, false, "Continue is free without a box");
  p.primaryBtn().click();
  await until(() => p.curQ() && p.curQ().id === "people_in_pictures", "people_in_pictures after source_kind");
  assert.equal((await answersAt(h, token)).extracted_substance, undefined);
});

// U45: the helpers end to end. The real page script (U22's DOM stub), the real deployed-r2 worker
// over this computer's own loopback, and the real interview_helpers.py with a fake writing service.
// Rows: U45-AT62 (a) (b) (c) and the plan-screen part of U45-AT7. No browser, no network, nothing paid.
//   node --test interview_flow.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFile, execFileSync } from "node:child_process";
import { promisify } from "node:util";
import { createServer } from "node:http";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { APP, QUESTIONS_JSON, bootPage, loadWorker, until, findIn, hasClass } from "../U22/page_harness.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const { R2Shim, WorkerHarness, worker } = await loadWorker();
const sha = (text) => createHash("sha256").update(text).digest("hex");
const BOX = "box-token-a", OTHER_BOX = "box-token-b", OTHER_COMPANY = "box-token-c";

function makeEnv() {
  return { STORE: new R2Shim(), INTAKE_ADMIN_TOKEN: "admin-tok",
    INTAKE_BOX_TOKENS: JSON.stringify({
      "install-test": { sha256: sha(BOX), company_id: "acme" }, "install-other": sha(OTHER_BOX) }) };
}

async function mint(h, runId, extra = {}) {
  const res = await h.handle("POST", "/api/sessions", { token: "admin-tok", body: {
    run_id: runId, box_id: "box1", questions_payload: QUESTIONS_JSON,
    company_id: "acme", installation_id: "install-test", presentation_id: "presentation-test", ...extra } });
  assert.equal(res.status, 201, JSON.stringify(res.body));
  return res.body;
}

/** The worker on loopback, so the box side goes through the bridge's real HTTP call. */
async function serve(env) {
  const server = createServer(async (req, res) => {
    const chunks = [];
    for await (const c of req) chunks.push(c);
    const out = await worker.fetch(new Request("http://127.0.0.1" + req.url, {
      method: req.method, headers: req.headers, body: chunks.length ? Buffer.concat(chunks) : undefined }), env, {});
    res.writeHead(out.status, Object.fromEntries(out.headers));
    res.end(await out.text());
  });
  await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
  return { url: "http://127.0.0.1:" + server.address().port, close: () => new Promise((ok) => server.close(ok)) };
}

async function box(ask) {
  const { stdout } = await promisify(execFile)("python3", [path.join(HERE, "fake_box.py"),
    JSON.stringify({ box_token: BOX, today: "2026-12-24", ...ask })], { encoding: "utf8" });
  return JSON.parse(stdout);
}

const helpersAt = (h, token) => h.handle("GET", "/api/sessions/" + token + "/helpers");
const answersAt = async (h, token) => {
  const res = await h.handle("GET", "/api/sessions/" + token + "/answers?since=0");
  return Object.fromEntries(res.body.answers.map((a) => [a.question_id, a.value]));
};

/** Open the link (again): the page gets what the worker's own route gives it. */
async function open(h, token) {
  const helpers = await helpersAt(h, token);
  assert.equal(helpers.status, 200, JSON.stringify(helpers.body));
  return bootPage({ token, h, helpers: helpers.body });
}

/** One tap per screen until the plan, or until the question named in `stop` is on the screen. */
async function walk(p, steps, stop) {
  const taps = {};
  for (let i = 0; i < 60; i++) {
    await until(() => p.isPlan() || p.curQ(), "a screen");
    if (p.isPlan()) return taps;
    const q = p.curQ();
    if (q.id === stop) return taps;
    const s = steps[q.id] || {};
    if (s.pick) p.optBtn(s.pick).click();
    if (s.box) {
      const inp = findIn(p.stage, (e) => e.tagName === "INPUT" && e.getAttribute("type") === "text");
      inp.value = s.box; inp.oninput();
    }
    if (s.type) p.typeInto(s.type);
    const btn = p.primaryBtn();
    assert.equal(btn.disabled, false, "no one-tap answer on " + q.id + ": " + p.txt().slice(0, 300));
    taps[q.id] = { button: btn.textContent, screen: p.txt(), typed: !!s.type };
    btn.click();
    await until(() => p.isPlan() || (p.curQ() && p.curQ() !== q), "the screen after " + q.id);
  }
  throw new Error("the plan never came");
}

async function tapIdea(p, line, prompt, idea) {
  findIn(p.stage, (e) => hasClass(e, "plan-row") && e.textContent.includes(line)).click();
  await until(() => p.promptEl() && p.promptEl().innerHTML.includes(prompt), "the ideas for " + line);
  p.optBtn(idea).click();
  p.primaryBtn().click();
  await until(() => p.isPlan(), "the plan again");
}

async function buildIt(p) {
  findIn(p.stage, (e) => e.tagName === "BUTTON" && e.textContent.includes("BUILD IT")).click();
  await until(() => p.sandbox.document.getElementById("sessionStatus"), "the done screen");
}

async function intakeOf(h, minted) {
  const res = await h.handle("GET", "/api/intake?id=" + encodeURIComponent(minted.intake_session_id)
    + "&company_id=acme&installation_id=install-test&presentation_id=presentation-test&run_id="
    + encodeURIComponent(minted.run_id), { token: "admin-tok" });
  assert.equal(res.status, 200, JSON.stringify(res.body));
  return res.body.intake;
}

/** The bridge writes the record, then Skill 51's own prover reads it (U22's sp_record.py). */
function prove(record, drop = "") {
  const dir = mkdtempSync(path.join(tmpdir(), "u45-sp-"));
  writeFileSync(path.join(dir, "rec.json"), JSON.stringify(record));
  return JSON.parse(execFileSync("python3", [path.join(HERE, "../U22/sp_record.py"), path.join(dir, "rec.json"),
    path.join(dir, "run"), drop], { encoding: "utf8" }));
}

test("AT62(a) every one of today's 28 ids is in the map exactly once", async () => {
  const { INTAKE_CONTRACT } = await import(path.join(APP, "schema/intake_fields.js"));
  const map = JSON.parse(readFileSync(path.join(APP, "schema/intake_fields.json"), "utf8")).field_map;
  const today = INTAKE_CONTRACT.fields.map((f) => f.id);
  assert.equal(today.length, 28);
  assert.equal(new Set(today).size, 28);
  assert.deepEqual(map.map((row) => row.id).sort(), [...today].sort());
});

test("AT62(b)(c) + AT7: the box drafts, the person taps once each, the prover passes; no tap, no pass", async () => {
  const env = makeEnv(), h = new WorkerHarness(worker, env), site = await serve(env);
  const notes = mkdtempSync(path.join(tmpdir(), "u45-notes-"));
  writeFileSync(path.join(notes, "last-price.json"), JSON.stringify({ dollars_per_picture: 0.1, seen_on: "2026-12-22" }));
  try {
    const minted = await mint(h, "u45-signature"), token = minted.token;
    const ask = { worker_url: site.url, token, notes_dir: notes, price: null }; // the price reader fails
    // first sitting: the person tells the box enough to draft from, then leaves
    await walk(await open(h, token), {
      presentation_type: { pick: "My Signature talk" },
      topic: { type: "A calm home for busy families" }, audience: { type: "busy parents, 30 to 50" },
      goal: { pick: "Just learn" },
      source_kind: { pick: "Talk it out", box: "Calm homes start with a clear surface, a weekly plan, and a nightly reset." },
    }, "people_in_pictures");
    const first = await box(ask);
    assert.deepEqual(first.made.sort(), ["pain_points", "teaching_steps", "title"]);
    assert.equal(first.shown, true);
    // 02 R49 and R10: which writer, and thinking always on
    const by = (words) => first.calls.find((c) => c.task.includes(words));
    assert.equal(first.calls.length, 3);
    assert.equal(by("worries").model, by("steps or secrets").model, "both on the bulk writer");
    assert.notEqual(by("titles").model, by("worries").model, "titles on the strong writer");
    assert.ok(first.calls.every((c) => c.thinking && c.thinking.type === "enabled"), JSON.stringify(first.calls));

    // (c) a draft is shown, never saved until it is tapped
    const shown = (await helpersAt(h, token)).body;
    assert.equal(shown.drafts.title.length, 3);
    const before = await answersAt(h, token);
    assert.equal(before.extracted_substance,
      "Calm homes start with a clear surface, a weekly plan, and a nightly reset.");
    for (const id of Object.keys(shown.drafts)) assert.equal(before[id], undefined, id + " was saved without a tap");
    const early = await h.handle("POST", "/api/sessions/" + token + "/complete", { body: {} });
    assert.equal(early.status, 409);
    assert.ok(early.body.missing.includes("pain_points") && early.body.missing.includes("teaching_steps"));

    // the same look again makes nothing and pays for nothing
    const again = await box(ask);
    assert.deepEqual([again.made, again.calls, again.shown], [[], [], true]);

    // second sitting: one tap on every draft and every on-file answer; only the story is typed
    const taps = await walk(await open(h, token), {
      story: { type: "I was broke and scared. I learned to plan. Now my house is calm." },
      time_to_result: { type: "about 2 weeks" } }, "signature_frame");  // M8, after offer_stack
    // Typed in this sitting: the M8 time answer and the story. Every draft
    // and on-file answer was tapped, not typed.
    assert.deepEqual(Object.keys(taps).filter((id) => taps[id].typed), ["time_to_result", "story"]);
    assert.ok(taps.pain_points.button.includes("Yes, use these") && taps.teaching_steps.button.includes("Yes, use these"));
    assert.ok(taps.offer_name.screen.includes("The Momentum Method") && taps.brand_primary.screen.includes("On file: navy and gold"));
    const second = await box(ask);
    assert.deepEqual(second.made, ["named_methodology"]);
    assert.equal(second.calls.length, 1);
    assert.equal(second.calls[0].model, by("titles").model, "names on the strong writer too");

    // the plan screen: 3 titles, 3 names, and the guess with the line that says the price is old
    const p = await open(h, token);
    await walk(p, {});
    assert.ok(p.txt().includes("I could not read today's price. My guess uses the last price I saw on 2026-12-22."), p.txt());
    assert.match(p.txt(), /about \d+ dollars/);
    const now = (await helpersAt(h, token)).body.drafts;
    assert.equal(now.named_methodology.length, 3);
    await tapIdea(p, "Title:", "title of your talk", now.title[0]);
    await tapIdea(p, "What you teach:", "call the way you teach", now.named_methodology[0]);
    await buildIt(p); // a price that could not be read does not stop the build

    // (b) the whole tapped interview passes prove_sp_intake.py
    const rec = await intakeOf(h, minted);
    assert.equal(rec.answers.pain_points, now.pain_points);
    assert.equal(rec.answers.teaching_steps, now.teaching_steps);
    for (const id of ["pain_points", "teaching_steps", "title", "named_methodology", "offer_name"]) {
      const tap = JSON.parse(rec.answers[id + "_tap"]);
      assert.equal(tap.origin, "client_confirmed", id);
      assert.ok(tap.shown && tap.at, id + " keeps what was on the screen and when it was tapped");
    }
    const passed = prove(rec);
    assert.deepEqual([passed.passed, passed.prover_exit], [true, 0], JSON.stringify(passed));

    // (c) the same drafts with one answer nobody saw or tapped: the prover says no
    const untapped = structuredClone(rec);
    delete untapped.answers.pain_points_tap;
    const c1 = prove(untapped);
    assert.equal(c1.passed, false, JSON.stringify(c1));
    assert.ok(c1.problems.some((m) => m.includes("q3")), JSON.stringify(c1.problems));
    const unseen = structuredClone(rec);
    unseen.answers.teaching_steps_tap = JSON.stringify({ ...JSON.parse(rec.answers.teaching_steps_tap), shown: "", at: "" });
    const c2 = prove(unseen);
    assert.equal(c2.passed, false, JSON.stringify(c2));
    assert.ok(c2.problems.some((m) => m.includes("q5")), JSON.stringify(c2.problems));

    // after Submit nothing more is shown or made
    const late = await box(ask);
    assert.deepEqual([late.state, late.calls], ["closed", []]);
  } finally { await site.close(); }
});

test("the helpers route: only this business's box may show, only known fields, and the page reads them back", async () => {
  const env = makeEnv(), h = new WorkerHarness(worker, env);
  const { token } = await mint(h, "u45-scope");
  const at = "/api/sessions/" + token + "/helpers";
  const post = (tok, body) => h.handle("POST", at, { token: tok, body });
  assert.deepEqual([(await helpersAt(h, token)).status, (await helpersAt(h, token)).body], [200, {}]);
  const good = { on_file: { offer_name: "The Momentum Method" }, drafts: { title: ["One", "Two", "Three"] } };
  assert.equal((await post(null, good)).status, 401);
  assert.equal((await post("wrong", good)).status, 401);
  assert.equal((await post(OTHER_BOX, good)).status, 403, "a box of another installation");
  env.INTAKE_BOX_TOKENS = JSON.stringify({ "install-test": { sha256: sha(OTHER_COMPANY), company_id: "someone-else" } });
  assert.equal((await post(OTHER_COMPANY, good)).status, 403, "a box of another company");
  assert.deepEqual((await helpersAt(h, token)).body, {}, "nothing refused was stored");
  env.INTAKE_BOX_TOKENS = JSON.stringify({ "install-test": sha(BOX) });
  for (const bad of [[], "x", { extra: {} }, { drafts: { story: "made up" } }, { on_file: { audience: "" } },
    { on_file: { audience: ["a"] } }, { drafts: { title: ["a", "b", "c", "d"] } }, { drafts: { title: [1] } },
    { plan: { cost_guess: "x".repeat(4001) } }, { drafts: [] }, { __proto__x: {} }, { toString: {} }]) {
    assert.equal((await post(BOX, bad)).status, 400, JSON.stringify(bad).slice(0, 80));
  }
  assert.equal((await post(BOX, good)).status, 200);
  assert.equal((await post(BOX, { plan: { cost_guess: "about 12 dollars" } })).status, 200);
  assert.deepEqual((await helpersAt(h, token)).body, { ...good, plan: { cost_guess: "about 12 dollars" } }, "a part not sent stays");
  // another interview of the same business has its own record
  const other = await mint(h, "u45-other", { presentation_id: "presentation-two" });
  assert.deepEqual((await helpersAt(h, other.token)).body, {});
  // a renewed link keeps its drafts, and the old link stops
  const renewed = await h.handle("POST", "/api/sessions/renew", { token: "admin-tok",
    body: { session_id: (await h.handle("GET", "/api/sessions/" + token + "/answers")).body.session_id, company_id: "acme" } });
  assert.equal(renewed.status, 201, JSON.stringify(renewed.body));
  assert.equal((await helpersAt(h, renewed.body.token)).body.drafts.title.length, 3);
  assert.equal((await helpersAt(h, token)).status, 410);
});

test("ready flags from the box travel the real helpers route to the page read (walk-W3 D3)", async () => {
  const env = makeEnv(), h = new WorkerHarness(worker, env), site = await serve(env);
  const notes = mkdtempSync(path.join(tmpdir(), "u45-ready-notes-"));
  try {
    const { token } = await mint(h, "u45-ready-wire");
    const first = await box({ worker_url: site.url, token, notes_dir: notes, price: null });
    assert.equal(first.shown, true, JSON.stringify(first));
    assert.deepEqual((await helpersAt(h, token)).body.ready, ["signature_pages"],
      "signature_ready_flags() reached the route the page reads");
    const at = "/api/sessions/" + token + "/helpers";
    const post = (body) => h.handle("POST", at, { token: BOX, body });
    for (const bad of [{ ready: "signature_pages" }, { ready: ["nope"] }, { ready: [1] },
      { ready: ["signature_pages", "signature_pages"] }, { ready: { signature_pages: true } }]) {
      assert.equal((await post(bad)).status, 400, JSON.stringify(bad));
    }
    assert.deepEqual((await helpersAt(h, token)).body.ready, ["signature_pages"], "bad ready posts stored nothing");
    assert.equal((await post({ plan: { cost_guess: "about 9 dollars" } })).status, 200);
    assert.deepEqual((await helpersAt(h, token)).body.ready, ["signature_pages"],
      "an older box that sends no ready part leaves the stored flags");
    assert.equal((await post({ ready: [] })).status, 200);
    assert.deepEqual((await helpersAt(h, token)).body.ready, []);
  } finally { await site.close(); }
});

test("a link with a confirmation code guards what is on file, and the page still works", async () => {
  const env = makeEnv(), h = new WorkerHarness(worker, env);
  const minted = await mint(h, "u45-code", { want_confirm_code: true });
  const at = "/api/sessions/" + minted.token + "/helpers";
  assert.equal((await h.handle("POST", at, { token: BOX, body: { on_file: { final_price: "497" } } })).status, 200);
  assert.equal((await helpersAt(h, minted.token)).status, 401, "no code, no business data");
  const res = await worker.fetch(new Request("https://pres024.test" + at,
    { headers: { "x-confirm-code": minted.confirm_code } }), env, {});
  assert.deepEqual([res.status, await res.json()], [200, { on_file: { final_price: "497" } }]);
});

test("helpers reload after the confirm code: on-file answers show without a reopen", async () => {
  const env = makeEnv(), h = new WorkerHarness(worker, env);
  const minted = await mint(h, "u45-code-reload", { want_confirm_code: true });
  const opts = { token: minted.token, h, helpers: null }; // no code yet: the helpers read fails, as the worker's 401 does
  const p = bootPage(opts);
  await until(() => findIn(p.stage, (e) => e.tagName === "INPUT"), "the confirm code box");
  opts.helpers = { on_file: { audience: "Busy parents, 30 to 50" } };
  const input = findIn(p.stage, (e) => e.tagName === "INPUT");
  input.value = minted.confirm_code;
  p.primaryBtn().click();
  await walk(p, {
    presentation_type: { pick: "My Signature talk" },
    topic: { type: "A calm home for busy families" },
  }, "audience");
  assert.ok(p.txt().includes("Busy parents, 30 to 50"), "the on-file audience shows after the code, without a reopen: " + p.txt());
  assert.equal(p.primaryBtn().disabled, false, "the on-file answer is already picked: " + p.txt());
});

const SIG_STEPS = {
  presentation_type: { pick: "My Signature talk" },
  topic: { type: "A calm home for busy families" },
  audience: { type: "busy parents, 30 to 50" },
  goal: { pick: "Just learn" },
  // Talk it out shows the material box for every deck kind; the box drafts
  // teaching_steps from these words (AT62).
  source_kind: { pick: "Talk it out", box: "Calm homes start with a clear surface, a weekly plan, and a nightly reset." },
  offer_name: { type: "The Momentum Method" },
  final_price: { type: "497" },
  offer_stack: { type: "The course and weekly calls" },
  time_to_result: { type: "about 2 weeks" },  // M8: Signature offer, no stated time
};

test("helpers reload before drafted questions, the look screen and the plan screen", async () => {
  const env = makeEnv(), h = new WorkerHarness(worker, env);
  const minted = await mint(h, "u45-late-draft");
  const opts = { token: minted.token, h, helpers: {} }; // the box has made nothing yet
  const p = bootPage(opts);
  await walk(p, SIG_STEPS, "offer_stack");
  // the box drafts while the person is still answering: pain points, steps, the look, the cost guess
  opts.helpers = {
    drafts: { pain_points: "1. Late worry one\n2. Late worry two\n3. Late worry three",
      teaching_steps: "1. Late step one\n2. Late step two" },
    look: { state: "ready", seconds: 30, samples: [
      { key: "a", label: "Warm calm" }, { key: "b", label: "Bright bold" }, { key: "c", label: "Dark moody" }] },
    plan: { cost_guess: "about 42 dollars" },
  };
  await walk(p, { offer_stack: { type: "The course and weekly calls" },
    time_to_result: { type: "about 2 weeks" } }, "pain_points");  // M8, after offer_stack
  assert.ok(p.txt().includes("Late worry one"), "the late pain-points draft shows when its question is drawn: " + p.txt());
  assert.ok(p.primaryBtn().textContent.includes("Yes, use these"), p.primaryBtn().textContent);
  await walk(p, { story: { type: "I was broke and scared. I learned to plan." } }, "teaching_steps");
  assert.ok(p.txt().includes("Late step one"), "the late teaching-steps draft shows: " + p.txt());
  await walk(p, {}, "look");
  assert.ok(p.txt().includes("Warm calm"), "the made look samples show on the look screen: " + p.txt());
  assert.equal(p.txt().includes("(example)"), false, "the look is not the offline example: " + p.txt());
  await walk(p, {});
  assert.ok(p.isPlan(), p.txt());
  assert.ok(p.txt().includes("about 42 dollars"), "the late cost guess shows on the plan screen: " + p.txt());
});

test("a failed or late helpers answer never overwrites typed words or counts an unseen draft as shown", async () => {
  const env = makeEnv(), h = new WorkerHarness(worker, env);
  const minted = await mint(h, "u45-late-typed");
  const opts = { token: minted.token, h, helpers: null }; // helpers fail outright
  const p = bootPage(opts);
  await walk(p, SIG_STEPS, "pain_points");
  const typed = "My own worries, typed by me";
  const ta = p.typeInto(typed);
  // a draft arrives while the person is sitting on the question, typed words in the box
  opts.helpers = { drafts: { pain_points: "SHOULD NOT BE SAVED" } };
  assert.equal(ta.value, typed, "the late answer does not overwrite what was typed");
  assert.equal(p.txt().includes("SHOULD NOT BE SAVED"), false, "the unseen draft is not put on the screen under the typed words");
  p.primaryBtn().click();
  await until(() => p.curQ() && p.curQ().id === "story", "the story screen");
  const saved = await answersAt(h, minted.token);
  assert.equal(saved.pain_points, typed);
  const tap = JSON.parse(saved.pain_points_tap);
  assert.equal(tap.origin, "client", "the typed answer is the person's own, not a confirmed draft");
  assert.equal(tap.shown, typed);
  // finish the interview with typed steps and tapped plan ideas, then put the unseen draft in its place
  await walk(p, {
    story: { type: "I was broke and scared. I learned to plan. Now my house is calm." },
    teaching_steps: { type: "1. My own step one\n2. My own step two" },
  }, "look");
  opts.helpers = { drafts: { pain_points: "SHOULD NOT BE SAVED",
    title: ["Title One", "Title Two", "Title Three"], named_methodology: ["Name One", "Name Two", "Name Three"] } };
  await walk(p, {});
  assert.ok(p.isPlan(), p.txt());
  await tapIdea(p, "Title:", "title of your talk", "Title One");
  await tapIdea(p, "What you teach:", "call the way you teach", "Name One");
  await buildIt(p);
  const rec = await intakeOf(h, minted);
  assert.equal(rec.answers.pain_points, typed);
  const unseen = structuredClone(rec);
  unseen.answers.pain_points = "SHOULD NOT BE SAVED";
  assert.equal(prove(unseen).passed, false, "a draft nobody saw or tapped still fails the prover");
  const blankTap = structuredClone(rec);
  const t = JSON.parse(blankTap.answers.title_tap);
  blankTap.answers.title_tap = JSON.stringify({ ...t, shown: "", at: "" });
  assert.equal(prove(blankTap).passed, false, "a confirmed tap with nothing shown still fails the prover");
});

test("a helpers call that never answers cannot stall the next question, the look screen or the plan screen", async () => {
  const env = makeEnv(), h = new WorkerHarness(worker, env);
  const minted = await mint(h, "u45-never-helpers");
  const opts = { token: minted.token, h, helpers: {} }; // fast at boot, so the walk below reaches pain_points
  const p = bootPage(opts);
  await walk(p, SIG_STEPS, "pain_points");
  opts.helpers = new Promise(() => {}); // from here the helpers call never answers
  const tapWithin2s = async (label, ready) => {
    const btn = p.primaryBtn();
    assert.equal(btn.disabled, false, "no one-tap answer before " + label + ": " + p.txt().slice(0, 300));
    const t0 = Date.now();
    btn.click();
    await until(ready, label);
    const ms = Date.now() - t0;
    assert.ok(ms < 2000, label + " took " + ms + "ms with a helpers call that never answers: " + p.txt().slice(0, 200));
  };
  p.typeInto("My own worries, typed by me");
  await tapWithin2s("the next question", () => p.curQ() && p.curQ().id === "story");
  p.typeInto("I was broke and scared. I learned to plan. Now my house is calm.");
  await tapWithin2s("the question after that", () => p.curQ() && p.curQ().id === "teaching_steps");
  p.typeInto("1. My own step one\n2. My own step two");
  await tapWithin2s("the frame question", () => p.curQ() && p.curQ().id === "signature_frame");
  await tapWithin2s("the look screen", () => p.curQ() && p.curQ().id === "look");
  await tapWithin2s("the plan screen", () => p.isPlan());
});

test("a helpers answer landing after the draw changes nothing on that screen and shows on the next draw", async () => {
  const env = makeEnv(), h = new WorkerHarness(worker, env);
  const minted = await mint(h, "u45-late-after-draw");
  const opts = { token: minted.token, h, helpers: {} }; // fast at boot, so the walk below reaches pain_points
  const p = bootPage(opts);
  await walk(p, SIG_STEPS, "pain_points");
  let resolveHelpers;
  opts.helpers = new Promise((res) => { resolveHelpers = res; }); // the next helpers call hangs until we say so
  const typedWorries = "My own worries, typed by me";
  p.typeInto(typedWorries);
  p.primaryBtn().click();
  await until(() => p.curQ() && p.curQ().id === "story", "the story screen drawn without the helpers answer");
  // the person types on the story screen, then the late helpers answer lands
  const storyWords = "I was broke and scared. I learned to plan. Now my house is calm.";
  const ta = p.typeInto(storyWords);
  resolveHelpers({ drafts: { pain_points: "SHOULD NOT BE SAVED",
    teaching_steps: "1. Late step one\n2. Late step two" } });
  await new Promise((res) => setTimeout(res, 300));
  assert.equal(p.curQ().id, "story", "the late answer does not redraw the screen the person is on");
  assert.equal(ta.value, storyWords, "the late answer does not overwrite typed words");
  assert.equal(p.txt().includes("SHOULD NOT BE SAVED"), false, "the unseen draft is not put on the screen under the typed words");
  p.primaryBtn().click();
  await until(() => p.curQ() && p.curQ().id === "teaching_steps", "the teaching steps screen");
  assert.ok(p.txt().includes("Late step one"), "the late draft shows on the next draw: " + p.txt());
  const saved = await answersAt(h, minted.token);
  assert.equal(saved.pain_points, typedWorries, "the unseen draft was never saved as the answer");
  const tap = JSON.parse(saved.pain_points_tap);
  assert.equal(tap.origin, "client", "the typed answer is the person's own, not a confirmed draft");
  assert.equal(tap.shown, typedWorries, "no unseen draft is marked as shown");
});

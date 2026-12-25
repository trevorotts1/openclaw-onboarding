// U22: the mini app page, driven with Node against the real worker (AT25 count,
// AT26 Signature inside the app, AT30 pick-for-me timer, old-set sessions).
//   node --test page_flow.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, writeFileSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  APP, QUESTIONS_JSON, bootPage, loadWorker, until, findIn, findAllIn, hasClass, sleep,
} from "./page_harness.mjs";

const { R2Shim, WorkerHarness, worker } = await loadWorker();

async function mint(h, runId) {
  const res = await h.handle("POST", "/api/sessions", {
    token: "admin-tok",
    body: {
      run_id: runId, box_id: "box1", questions_payload: QUESTIONS_JSON,
      company_id: "acme", installation_id: "install-test", presentation_id: "presentation-test",
    },
  });
  assert.equal(res.status, 201, JSON.stringify(res.body));
  return res.body;
}

async function fetchIntake(h, minted) {
  const res = await h.handle("GET",
    "/api/intake?id=" + encodeURIComponent(minted.intake_session_id)
    + "&company_id=acme&installation_id=install-test&presentation_id=presentation-test"
    + "&run_id=" + encodeURIComponent(minted.run_id), { token: "admin-tok" });
  assert.equal(res.status, 200, JSON.stringify(res.body));
  return res.body.intake;
}

function helperDefaults() {
  return {
    on_file: {
      audience: "women entrepreneurs, 35-55, tired of inconsistent clients",
      offer_name: "The Momentum Method",
      final_price: "497",
      offer_stack: "The Momentum Method course, weekly calls, and the template pack. See results in 8 weeks",
      brand_primary: "navy and gold",
    },
    drafts: {
      pain_points: "1. Stuck at the same income\n2. No time to plan\n3. Guilt about resting",
      teaching_steps: "1. Set one clear goal\n2. Build one simple habit\n3. Check it each week",
      transformation_promise: "Stuck and overwhelmed to clear, confident, and closing.",
      title: ["A Calm Home in 12 Weeks", "The Tidy House Turnaround", "Calm by Sunday"],
      named_methodology: ["The Calm Home Method", "The Quiet House Plan", "The Tidy Turnaround"],
    },
    ready: [],
    look: { samples: [{ key: "a", label: "Warm ivory" }, { key: "b", label: "Bold crimson" }, { key: "c", label: "Clean gold" }], price_line: "These samples use about 3 of your picture credits." },
    plan: { cost_guess: "about 42 dollars" },
    decisions: [],
  };
}

function progressLabel(p) {
  const el = findIn(p.stage, (e) => hasClass(e, "progress-label"));
  return el ? el.textContent : "";
}

/* One screen at a time: accept the recommended answer unless the plan says
   to pick another option, type text, or fill a box. Returns the prompts seen. */
async function walkToPlan(p, steps) {
  const seen = [];
  for (let i = 0; i < 60; i++) {
    await until(() => p.isPlan() || p.promptEl() || p.sandbox.document.getElementById("sessionStatus"), "a screen");
    if (p.isPlan() || p.sandbox.document.getElementById("sessionStatus")) return seen;
    const q = p.curQ();
    assert.ok(q, "unrecognized prompt: " + p.promptEl().innerHTML);
    assert.equal(progressLabel(p), "Question " + (seen.length + 1) + " of " + progressLabel(p).split(" of ")[1], "progress count at " + q.id);
    seen.push({ id: q.id, label: progressLabel(p) });
    const s = steps[q.id] || {};
    if (s.pick) {
      for (const pick of [].concat(s.pick)) {
        const b = p.optBtn(pick);
        assert.ok(b, "option '" + pick + "' not on " + q.id + ": " + p.txt().slice(0, 400));
        b.click();
      }
    }
    for (const [aria, text] of Object.entries(s.boxes || {})) {
      const inp = findIn(p.stage, (e) => e.tagName === "INPUT" && e.getAttribute("aria-label") === aria);
      assert.ok(inp, "box '" + aria + "' not on " + q.id + ": " + p.txt().slice(0, 400));
      inp.value = text; inp.oninput();
    }
    if (s.type !== undefined) p.typeInto(s.type);
    const btn = p.primaryBtn();
    assert.ok(btn, "no primary button on " + q.id);
    assert.equal(btn.disabled, false, "primary disabled on " + q.id + ": " + p.txt().slice(0, 400));
    btn.click();
    await until(() => p.curQ() !== q || p.isPlan() || p.sandbox.document.getElementById("sessionStatus")
      || findIn(p.stage, (e) => hasClass(e, "err")), "advance past " + q.id);
    const err = findIn(p.stage, (e) => hasClass(e, "err"));
    assert.ok(!err || !err.textContent.includes("could not save"), "save failed at " + q.id + ": " + (err && err.textContent));
  }
  throw new Error("walk did not reach the plan");
}

async function buildIt(p) {
  const go = findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary") && e.textContent.includes("BUILD IT"));
  assert.ok(go, "BUILD IT button: " + p.txt().slice(0, 500));
  go.click();
  await until(() => p.sandbox.document.getElementById("sessionStatus"), "completion screen");
  return p.sandbox.document.getElementById("sessionStatus");
}

async function bootSession(helpers, runId) {
  const env = { STORE: new R2Shim(), INTAKE_ADMIN_TOKEN: "admin-tok" };
  const h = new WorkerHarness(worker, env);
  const minted = await mint(h, runId);
  const p = bootPage({ token: minted.token, h, helpers });
  return { h, minted, p };
}

test("AT25 a simple deck walks the page as 12 questions and lands canonical", async () => {
  const { h, minted, p } = await bootSession(null, "u22-simple"); // helpers 404: page still works
  const seen = await walkToPlan(p, {
    topic: { type: "Why bees matter" },
    audience: { type: "garden club" },
    goal: { pick: "Just learn" },
  });
  const ids = seen.map((s) => s.id);
  assert.deepEqual(ids, ["presentation_type", "topic", "audience", "goal", "tone", "duration_min",
    "source_kind", "people_in_pictures", "brand_primary", "deliverables", "client_notes", "look"]);
  assert.ok(seen.every((s) => s.label.endsWith("of 12")), JSON.stringify(seen.map((s) => s.label)));
  assert.equal(seen[0].label, "Question 1 of 12");
  assert.ok(p.isPlan(), "plan screen");
  assert.ok(p.txt().includes("about 45 to 60 slides") || p.txt().includes("45 minutes"), p.txt().slice(0, 400));
  assert.ok(p.txt().includes("Ultra"), "speed choices shown");
  assert.ok(p.txt().includes("pick the recommended answer for me"), "pick for me on by default");
  const status = await buildIt(p);
  assert.ok(status.textContent.includes("Saved and queued") || status.textContent.includes("Received") || status.textContent.includes("queued"), status.textContent);
  const rec = await fetchIntake(h, minted);
  assert.equal(rec.deck_brief.AUDIENCE, "garden club");
  assert.equal(rec.deck_brief.CTA_ACTION, "Just learn");
  assert.equal(rec.deck_brief.TONE, "Teacher + Storyteller");
  assert.equal(rec.deck_brief.DURATION_MIN, "45");
  assert.equal(rec.intake.topic, "Why bees matter");
  assert.equal(rec.intake.pick_for_me, "yes");
  assert.equal(rec.intake.need_offer === undefined, true);
  assert.equal(rec.answers.needs_offer, "no");
  assert.equal(rec.answers.want_sales_checkout, "no");
  assert.equal(rec.answers.want_vsl_page, "no");
  assert.equal(rec.answers.want_email_sequences, "no");
  assert.equal(rec.answers.want_motion_graphics, "no");
  assert.equal(rec.intake.look, "a");
  assert.equal(rec.pre_presentation_capture.WANT_SALES_CHECKOUT, "no");
  assert.equal(rec.answers.client_notes, "no");
  assert.equal(JSON.parse(rec.answers.client_notes_tap).origin, "client_confirmed", "the one tap on No, go is recorded");
  assert.equal(rec.deck_brief.OFFER_NAME, undefined, "no offer questions on a just-learn deck");
});

test("AT25 a selling deck walks 16 questions with the offer and proof", async () => {
  const helpers = helperDefaults();
  const { h, minted, p } = await bootSession(helpers, "u22-selling");
  const seen = await walkToPlan(p, {
    topic: { type: "Why small shops lose good workers" },
    presentation_type: { pick: "A brand-new talk" },
    goal: { pick: "Buy my offer" },
  });
  const ids = seen.map((s) => s.id);
  assert.equal(ids.length, 16, ids.join(","));
  // the count is the true count once the goal answer is in; on the goal screen itself it is not known yet.
  // M8: until the offer list is answered the planned total still carries the
  // possible time question (17); once the list states a time it drops to 16.
  assert.ok(seen.slice(14).every((s) => s.label.endsWith("of 16")), JSON.stringify(seen.map((s) => s.label)));
  assert.equal(seen[4].label, "Question 5 of 17");
  assert.equal(seen[13].label, "Question 14 of 17");
  assert.ok(ids.includes("offer_name") && ids.includes("final_price") && ids.includes("offer_stack") && ids.includes("proof"));
  assert.ok(!ids.includes("pain_points") && !ids.includes("signature_frame"));
  const status = await buildIt(p);
  assert.ok(status, "completed");
  const rec = await fetchIntake(h, minted);
  assert.equal(rec.answers.goal, "buy_offer");
  assert.equal(rec.deck_brief.CTA_ACTION, "Buy my offer");
  assert.equal(rec.deck_brief.OFFER_NAME, "The Momentum Method"); // recommended from on file, one tap
  assert.equal(rec.deck_brief.FINAL_PRICE, "497");
  assert.equal(rec.answers.want_sales_checkout, "yes");
  assert.equal(rec.answers.want_vsl_page, "yes");
  assert.equal(rec.answers.want_email_sequences, "no");
  assert.equal(rec.answers.want_motion_graphics, "no");
  assert.equal(rec.answers.proof, "None yet. Use my story instead.");
  assert.equal(JSON.parse(rec.answers.offer_name_tap).origin, "client_confirmed");
  assert.equal(JSON.parse(rec.answers.offer_name_tap).shown, "The Momentum Method");
  assert.equal(rec.pre_presentation_capture.VSL_PAGE_DECLINED_REASON, undefined);
});

test("M8 a selling deck with no time stated is asked how soon, once (17 questions)", async () => {
  const helpers = helperDefaults();
  helpers.on_file.offer_stack = "The Momentum Method course, weekly calls, and the template pack";
  const { h, minted, p } = await bootSession(helpers, "u22-selling-notime");
  const seen = await walkToPlan(p, {
    topic: { type: "Why small shops lose good workers" },
    presentation_type: { pick: "A brand-new talk" },
    goal: { pick: "Buy my offer" },
    time_to_result: { type: "about 2 weeks" },
  });
  const ids = seen.map((s) => s.id);
  assert.equal(ids.length, 17, ids.join(","));
  assert.equal(ids.filter((id) => id === "time_to_result").length, 1);
  assert.equal(ids.indexOf("time_to_result"), ids.indexOf("offer_stack") + 1);
  assert.ok(seen.slice(4).every((s) => s.label.endsWith("of 17")), JSON.stringify(seen.map((s) => s.label)));
  const status = await buildIt(p);
  assert.ok(status, "completed");
  const rec = await fetchIntake(h, minted);
  assert.equal(rec.answers.time_to_result, "about 2 weeks");
  assert.equal(rec.deck_brief.TIME_TO_RESULT, "about 2 weeks");
  assert.equal(rec.answers.named_methodology, "The Calm Home Method");
});

test("M8 tapping the no-name choice saves those exact words", async () => {
  const helpers = helperDefaults();
  const { h, minted, p } = await bootSession(helpers, "u22-noname-tap");
  await walkToPlan(p, {
    topic: { type: "Why small shops lose good workers" },
    presentation_type: { pick: "A brand-new talk" },
    goal: { pick: "Buy my offer" },
  });
  assert.ok(p.isPlan());
  const nameRow = findIn(p.stage, (e) => hasClass(e, "plan-row") && e.textContent.includes("What you teach:"));
  assert.ok(nameRow && nameRow.getAttribute("role") === "button", "name line is shown and tappable for an offer deck");
  nameRow.click();
  await until(() => p.promptEl() && p.promptEl().innerHTML.includes("call the way you teach"), "name editor");
  const noneBtn = findIn(p.stage, (e) => e.tagName === "BUTTON" && e.textContent.includes("It has no name. Go on without one."));
  assert.ok(noneBtn, "no-name choice on the editor: " + p.txt().slice(0, 400));
  noneBtn.click();
  findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary")).click();
  await until(() => p.isPlan(), "plan again");
  assert.ok(p.txt().includes("It has no name. Go on without one."), p.txt().slice(0, 600));
  await buildIt(p);
  const rec = await fetchIntake(h, minted);
  assert.equal(rec.answers.named_methodology, "It has no name. Go on without one.");
  const tap = JSON.parse(rec.answers.named_methodology_tap);
  assert.equal(tap.origin, "client");
  assert.equal(tap.value, "It has no name. Go on without one.");
  assert.equal(tap.shown, "It has no name. Go on without one.");
});

const PY_RECORD = path.join(path.dirname(fileURLToPath(import.meta.url)), "sp_record.py");

function runRecord(recordPath, runDir, tamper) {
  const env = { ...process.env };
  return execFileSync("python3", [PY_RECORD, recordPath, runDir, tamper || ""], { encoding: "utf8", env });
}

test("AT26 + AT62(b)(c) a Signature interview finishes in the app and the prover passes", async () => {
  const helpers = helperDefaults();
  const { h, minted, p } = await bootSession(helpers, "u22-signature");
  const seen = await walkToPlan(p, {
    presentation_type: { pick: "My Signature talk" },
    topic: { type: "A calm home for busy families" },
    audience: { type: "busy parents, 30 to 50" },
    goal: { pick: "Just learn" }, // not selling: 19 questions
    story: { type: "I was broke and scared. I learned to plan. Now my house is calm." },
  });
  const ids = seen.map((s) => s.id);
  assert.equal(ids.length, 19, ids.join(","));
  // M8: the planned total carries the possible time question (20) until the
  // offer list states a time; from pain_points on it is the true 19.
  assert.ok(seen.slice(14).every((s) => s.label.endsWith("of 19")), JSON.stringify(seen.map((s) => s.label)));
  assert.ok(ids.includes("offer_name") && ids.includes("pain_points") && ids.includes("signature_frame"));
  assert.ok(ids.indexOf("offer_name") < ids.indexOf("pain_points"));
  assert.ok(p.isPlan());
  // every draft accepted by one tap: open the title line, tap the first idea, save
  const titleRow = findIn(p.stage, (e) => hasClass(e, "plan-row") && e.textContent.includes("Title:"));
  assert.ok(titleRow && titleRow.getAttribute("role") === "button", "title line is tappable");
  titleRow.click();
  await until(() => p.promptEl() && p.promptEl().innerHTML.includes("title of your talk"), "title editor");
  p.optBtn("A Calm Home in 12 Weeks").click();
  findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary")).click();
  await until(() => p.isPlan(), "plan again");
  assert.ok(p.txt().includes("A Calm Home in 12 Weeks"));
  // name of what you teach: tap the first idea too
  const nameRow = findIn(p.stage, (e) => hasClass(e, "plan-row") && e.textContent.includes("What you teach:"));
  nameRow.click();
  await until(() => p.promptEl() && p.promptEl().innerHTML.includes("call the way you teach"), "name editor");
  p.optBtn("The Calm Home Method").click();
  findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary")).click();
  await until(() => p.isPlan(), "plan again");
  await buildIt(p);
  const rec = await fetchIntake(h, minted);
  assert.equal(rec.presentation_type, "signature");
  assert.equal(rec.deck_type, "signature_presentation");
  assert.equal(rec.intake.title, "A Calm Home in 12 Weeks");
  assert.deepEqual(JSON.parse(rec.answers.title_tap).ideas, helpers.drafts.title);
  assert.equal(rec.answers.named_methodology, "The Calm Home Method");
  assert.equal(JSON.parse(rec.answers.named_methodology_tap).origin, "client_confirmed");
  assert.equal(JSON.parse(rec.answers.pain_points_tap).origin, "client_confirmed");
  assert.equal(JSON.parse(rec.answers.pain_points_tap).shown, helpers.drafts.pain_points);
  assert.equal(rec.answers.signature_frame, "original");
  assert.equal(rec.answers.client_notes, "no");

  // (b) the whole accepted-draft Signature interview passes Skill 51's prover
  const dir = mkdtempSync(path.join(tmpdir(), "u22-sig-"));
  const recFile = path.join(dir, "worker-intake.json");
  writeFileSync(recFile, JSON.stringify(rec));
  const out = JSON.parse(runRecord(recFile, path.join(dir, "run"), ""));
  assert.equal(out.passed, true, JSON.stringify(out));
  assert.equal(out.prover_exit, 0, JSON.stringify(out));
  // (c) an answer the person never saw or tapped fails
  const dirC = mkdtempSync(path.join(tmpdir(), "u22-sig-c-"));
  const recFileC = path.join(dirC, "worker-intake.json");
  writeFileSync(recFileC, JSON.stringify(rec));
  const outC = JSON.parse(runRecord(recFileC, path.join(dirC, "run"), "drop-teaching-tap"));
  assert.equal(outC.passed, false, JSON.stringify(outC));
  assert.ok(outC.problems.some((m) => m.includes("q5")), JSON.stringify(outC.problems));
});

test("a selling Signature talk walks 20 questions", async () => {
  const helpers = helperDefaults();
  const { p } = await bootSession(helpers, "u22-signature-sell");
  const seen = await walkToPlan(p, {
    presentation_type: { pick: "My Signature talk" },
    topic: { type: "A calm home for busy families" },
    audience: { type: "busy parents" },
    goal: { pick: "Buy my offer" },
    story: { type: "I was broke and scared. I learned to plan. Now my house is calm." },
  });
  assert.equal(seen.length, 20);
  // M8: 21 until the offer list states its time, then the true 20.
  assert.ok(seen.slice(14).every((s) => s.label.endsWith("of 20")), JSON.stringify(seen.map((s) => s.label)));
  assert.ok(seen.some((s) => s.id === "proof"));
});

function timerDecisions() {
  return [
    { id: "picture_fix", unit: "picture/slide-014", state: "open", opened_at: "2026-12-23T10:00:00Z",
      question: "Slide 14 keeps spelling a word wrong. What should I do?",
      choices: [{ key: "A", label: "Use this one", recommended: true }, { key: "B", label: "Try again" }],
      recommended: "A", auto_pick_after_seconds: 900, person_only: false, blocks: ["picture/slide-014"] },
    { id: "key_cap", unit: "pictures/remaining", state: "open", opened_at: "2026-12-23T10:00:00Z",
      question: "Your picture key has a limit set on it. Raise the limit, or wait and I will keep trying.",
      choices: [{ key: "A", label: "I will wait", recommended: true }],
      recommended: "A", auto_pick_after_seconds: 900, person_only: true, blocks: ["pictures/remaining"] },
  ];
}
async function bootTimer(helpers, runId, t0) {
  const env = { STORE: new R2Shim(), INTAKE_ADMIN_TOKEN: "admin-tok" };
  const h = new WorkerHarness(worker, env);
  const minted = await mint(h, runId);
  const p = bootPage({ token: minted.token, h, helpers, now: t0 });
  await walkToPlan(p, { presentation_type: { pick: "A brand-new talk" }, topic: { type: "Why bees matter" }, audience: { type: "garden club" }, goal: { pick: "Just learn" } });
  assert.ok(p.isPlan());
  return p;
}
const card = (p, words) => findIn(p.stage, (e) => hasClass(e, "card") && e.textContent.includes(words));
const buildBtn = (p) => findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary") && e.textContent.includes("BUILD IT"));
const tick = (p, secs, t0) => { p.clock.setNow(t0 + secs * 1000); p.clock.intervals.forEach((fn) => fn()); };

test("AT30 with pick for me on, the recommended answer is picked at 15 minutes; a person_only decision stays open", async () => {
  const t0 = Date.parse("2026-12-23T10:00:00Z");
  const helpers = helperDefaults(); helpers.decisions = timerDecisions();
  const p = await bootTimer(helpers, "u22-timer", t0);
  assert.equal(buildBtn(p).disabled, false, "a person-only slide decision does not block BUILD IT");
  tick(p, 899, t0);
  assert.ok(!card(p, "Slide 14").textContent.includes("picked for you."), "not yet at 14:59");
  tick(p, 900, t0);
  const fx = card(p, "Slide 14");
  assert.ok(fx.textContent.includes("picked for you."), fx.textContent);
  assert.equal(findAllIn(fx, (e) => hasClass(e, "opt")).length, 0, "no choices left once picked");
  tick(p, 3600, t0);
  const kc = card(p, "picture key has a limit");
  assert.ok(kc.textContent.includes("This one waits for you."), kc.textContent);
  assert.ok(!kc.textContent.includes("picked for you."), "person_only is never picked by the timer");
  assert.ok(findAllIn(kc, (e) => hasClass(e, "opt")).length > 0, "still open for the person");
  assert.equal(buildBtn(p).disabled, false);
});

test("AT30 with pick for me turned off, nothing is picked after 60 minutes", async () => {
  const t0 = Date.parse("2026-12-23T10:00:00Z");
  const helpers = helperDefaults(); helpers.decisions = timerDecisions();
  const p = await bootTimer(helpers, "u22-timer-off", t0);
  const pickLine = findIn(p.stage, (e) => hasClass(e, "plan-row") && e.textContent.includes("If I need you"));
  pickLine.click();
  await until(() => p.optBtn("Wait for me"), "pick for me editor");
  p.optBtn("Wait for me").click();
  findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary")).click();
  await until(() => p.isPlan(), "plan again");
  assert.ok(p.txt().includes("wait for me"), p.txt().slice(0, 600));
  tick(p, 3600, t0);
  const fx = card(p, "Slide 14");
  assert.ok(!fx.textContent.includes("picked for you."), "off: never picked");
  assert.ok(findAllIn(fx, (e) => hasClass(e, "opt")).length > 0, "still open for the person");
});

test("AT30 BUILD IT waits only for a decision that blocks it", async () => {
  const t0 = Date.parse("2026-12-23T10:00:00Z");
  const helpers = helperDefaults();
  helpers.decisions = [{ id: "stop", unit: "run", state: "open", opened_at: "2026-12-23T10:00:00Z",
    question: "Stop this build? What is done is kept.",
    choices: [{ key: "A", label: "Keep going", recommended: true }, { key: "B", label: "Stop" }],
    recommended: "A", auto_pick_after_seconds: 900, person_only: true, blocks: ["everything"] }];
  const p = await bootTimer(helpers, "u22-timer-block", t0);
  assert.equal(buildBtn(p).disabled, true, "a decision blocking everything holds BUILD IT");
  p.optBtn("Keep going").click();
  await until(() => p.isPlan(), "plan again");
  assert.equal(buildBtn(p).disabled, false, "answered: BUILD IT is free");
});

/* R58: a session that started on the old 28-question set finishes on it. */
test("R58 an old-set session still finishes through the page on its own set", async () => {
  const fieldsMod = await import(path.join(APP, "schema/intake_fields.js"));
  const oldQuestions = fieldsMod.INTAKE_CONTRACT.fields.map((f) => ({ ...f.question }));
  assert.equal(oldQuestions.length, 28);
  const env = { STORE: new R2Shim(), INTAKE_ADMIN_TOKEN: "admin-tok" };
  const h = new WorkerHarness(worker, env);
  const res = await h.handle("POST", "/api/sessions", {
    token: "admin-tok",
    body: {
      run_id: "u22-old", box_id: "box1", questions_payload: { question_set: "standard", questions: oldQuestions },
      company_id: "acme", installation_id: "install-test", presentation_id: "presentation-test",
    },
  });
  assert.equal(res.status, 201, JSON.stringify(res.body));
  const p = bootPage({ token: res.body.token, h, helpers: null });
  const promptEl = () => findIn(p.stage, (e) => e.tagName === "H1" && hasClass(e, "prompt"));
  const oldQid = () => { const pr = promptEl(); const q = oldQuestions.find((x) => x.prompt === pr.innerHTML); return q ? q.id : null; };
  const PLAN = {
    presentation_type: { pick: "From scratch" }, duration_min: { text: "45" },
    offer_name: { text: "The Momentum Method" }, named_methodology: { text: "The Three-Move Pipeline System" },
    transformation_promise: { text: "stuck and overwhelmed to clear, confident, closing" }, time_to_result: { text: "8 weeks" },
    audience: { text: "women entrepreneurs, 35-55" }, cta_action: { text: "book a call" },
    brand_primary: { noLogo: true }, image_links: { skip: true }, tone: { text: "Inspirational" },
    final_price: { text: "$497" }, speech_speed_preference: { pick: "Default pace" },
    want_sales_checkout: { pick: "Yes, build the sales page" }, want_vsl_page: { pick: "No thank you" },
    vsl_page_declined_reason: { text: "we have no hosted video yet" },
    want_email_sequences: { pick: "No thank you" }, email_sequences_declined_reason: { text: "we send our own" },
    want_motion_graphics: { pick: "No thank you" }, motion_graphics_declined_reason: { text: "still slides are fine" },
    run_mode: { skip: true }, ollama_plan: { skip: true }, deepseek_variant: { skip: true },
    openrouter_model: { skip: true }, client_notes: { skip: true },
  };
  const seen = [];
  for (let i = 0; i < 60; i++) {
    await until(() => promptEl(), "an old-set screen");
    const pr = promptEl();
    if (pr.innerHTML.includes("ready to")) {
      findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary")).click();
      await until(() => p.sandbox.document.getElementById("sessionStatus"), "old completion");
      break;
    }
    const qid = oldQid();
    assert.ok(qid, "old prompt: " + pr.innerHTML);
    seen.push(qid);
    const s = PLAN[qid];
    assert.ok(s, "plan for old " + qid);
    if (s.skip) findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "ghost")).click();
    else if (s.noLogo) { findIn(p.stage, (e) => e.tagName === "BUTTON" && e.textContent.includes("No logo on file")).click(); p.primaryBtn().click(); }
    else if (s.pick) { const b = p.optBtn(s.pick); assert.ok(b, "old option " + s.pick + " for " + qid); b.click(); p.primaryBtn().click(); }
    else if (s.text) { p.typeInto(s.text); p.primaryBtn().click(); }
    await until(() => !promptEl() || oldQid() !== qid || promptEl().innerHTML.includes("ready to") || p.sandbox.document.getElementById("sessionStatus"), "advance past old " + qid);
  }
  // the box fetch of the intake flips the outbox, which stops the page's polling
  const rec = await fetchIntake(h, { intake_session_id: res.body.intake_session_id, run_id: res.body.run_id });
  await until(() => { const n = p.sandbox.document.getElementById("sessionNote"); return n && n.textContent.includes("when the build starts"); }, "received by the team");
  assert.equal(seen.length, 25, "the 28 old rows less the 3 the answers skip: " + seen.join(","));
  assert.ok(!seen.includes("sales_checkout_declined_reason") && seen.includes("vsl_page_declined_reason"));
  assert.equal(rec.deck_brief.OFFER_NAME, "The Momentum Method");
  assert.equal(rec.pre_presentation_capture.WANT_VSL_PAGE, "no");
  assert.equal(rec.pre_presentation_capture.VSL_PAGE_DECLINED_REASON, "we have no hosted video yet");
  assert.equal(rec.answers.vsl_page_declined_reason, "we have no hosted video yet");
});

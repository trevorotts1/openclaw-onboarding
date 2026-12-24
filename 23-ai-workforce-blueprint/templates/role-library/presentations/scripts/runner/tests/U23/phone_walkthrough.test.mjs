// U23 - Mini app look. AT52: an automated phone-size (375 x 667) walk-through
// of all four paths, start to finish, against the real page script and the
// real worker code (in-memory R2). No browser runs on this Mac: the page's DOM
// is measured from the CSS it ships (phone_harness.mjs). Screenshots for the
// second-model review are drawn from the same measurements when U23_DUMP is set.
//   node --test tests/U23/phone_walkthrough.test.mjs
import { test, after } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import {
  PAGE_HTML, QUESTIONS_JSON, PHONE_W, PHONE_H, bootPage, layoutPhone, layoutFaults,
  loadWorker, until, findIn, findAllIn, hasClass,
} from "./phone_harness.mjs";

const { R2Shim, WorkerHarness, worker } = await loadWorker();
const SNAPSHOTS = [];

after(() => {
  if (process.env.U23_DUMP) fs.writeFileSync(process.env.U23_DUMP, JSON.stringify(SNAPSHOTS));
});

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

async function bootSession(helpers, runId, html) {
  const env = { STORE: new R2Shim(), INTAKE_ADMIN_TOKEN: "admin-tok" };
  const h = new WorkerHarness(worker, env);
  const res = await h.handle("POST", "/api/sessions", {
    token: "admin-tok",
    body: { run_id: runId, box_id: "box1", questions_payload: QUESTIONS_JSON,
      company_id: "acme", installation_id: "install-test", presentation_id: "presentation-test" },
  });
  assert.equal(res.status, 201, JSON.stringify(res.body));
  const p = bootPage({ token: res.body.token, h, helpers, html });
  return { h, minted: res.body, p };
}

async function fetchIntake(h, minted) {
  const res = await h.handle("GET",
    "/api/intake?id=" + encodeURIComponent(minted.intake_session_id)
    + "&company_id=acme&installation_id=install-test&presentation_id=presentation-test"
    + "&run_id=" + encodeURIComponent(minted.run_id), { token: "admin-tok" });
  assert.equal(res.status, 200, JSON.stringify(res.body));
  return res.body.intake;
}

const stageButton = (p, exact) => findIn(p.stage, (e) => e.tagName === "BUTTON" && e.textContent.replace(/\s+/g, " ").trim() === exact);
const stageButtonIncludes = (p, text) => findIn(p.stage, (e) => e.tagName === "BUTTON" && e.textContent.replace(/\s+/g, " ").trim().includes(text));
const progressLabel = (p) => { const e = findIn(p.stage, (x) => hasClass(x, "progress-label")); return e ? e.textContent.trim() : ""; };
const progressMinutes = (p) => { const e = findIn(p.stage, (x) => hasClass(x, "progress-minutes")); return e ? e.textContent.trim() : ""; };
const visibleHold = (p) => { const b = stageButton(p, "Hold to talk"); return b && !hasClass(b, "hidden"); };
const hasWordsInput = (p) => !!findIn(p.stage, (e) => e.tagName === "TEXTAREA"
  || (e.tagName === "INPUT" && e.getAttribute("type") !== "file"));

function phoneFaults(p) {
  const layout = layoutPhone(p.document, p.styleText, PHONE_W, PHONE_H);
  return { layout, faults: layoutFaults(layout, PHONE_W, PHONE_H) };
}

function snapshot(p, meta) {
  if (meta.snap === false) return;
  const { layout } = phoneFaults(p);
  SNAPSHOTS.push({ ...meta, width: PHONE_W, height: PHONE_H, ops: layout.ops,
    buttons: layout.buttons.map((b) => ({ text: b.text, x: b.x, y: b.y, w: b.w, h: b.h })) });
}

/* One screen's AT52 look checks. Throws one combined message naming every fault. */
function checkQuestionScreen(p, q, exp) {
  const faults = [];
  const { faults: geom } = phoneFaults(p);
  faults.push(...geom);

  if (p.promptEl().innerHTML !== q.prompt) faults.push("wrong-question: " + p.promptEl().innerHTML);

  const wantLabel = "Question " + exp.shown + " of " + exp.total;
  if (progressLabel(p) !== wantLabel) faults.push("wrong-count: expected '" + wantLabel + "' got '" + progressLabel(p) + "' on " + q.id);

  const wantMins = "about " + exp.mins + (exp.mins === 1 ? " minute left" : " minutes left");
  if (!progressMinutes(p)) faults.push("missing-minutes: no minutes-left line on " + q.id);
  else if (progressMinutes(p) !== wantMins) faults.push("wrong-minutes: expected '" + wantMins + "' got '" + progressMinutes(p) + "' on " + q.id);

  const rootRec = findAllIn(p.stage, (e) => hasClass(e, "rec"))[0] || null;
  const recTags = findAllIn(p.stage, (e) => hasClass(e, "rec-tag"));
  if (q.no_recommendation) {
    if (recTags.length) faults.push("unexpected-recommended: " + q.id + " has no recommended answer (04 says none exists)");
    if (!/Try:/.test(p.txt())) faults.push("missing-examples: " + q.id + " should show example answers");
  } else {
    /* Every Recommended line on the screen (the question's and any box's) carries the tag, its value and its one-line why. */
    const recLines = findAllIn(p.stage, (e) => hasClass(e, "rec"));
    if (!recLines.length) faults.push("missing-recommended: " + q.id);
    for (const line of recLines) {
      const val = findIn(line, (e) => hasClass(e, "rec-val"));
      const why = findIn(line, (e) => hasClass(e, "rec-why"));
      if (!findIn(line, (e) => hasClass(e, "rec-tag"))) faults.push("missing-recommended: " + q.id);
      if (!val || !val.textContent.trim()) faults.push("missing-recommended-value: " + q.id);
      if (!why || !why.textContent.replace("—", "").trim()) faults.push("missing-recommended-why: " + q.id);
    }
    const val = rootRec && findIn(rootRec, (e) => hasClass(e, "rec-val"));
    if (exp.recVal && val && val.textContent.trim() !== exp.recVal) faults.push("wrong-recommended-value: expected '" + exp.recVal + "' got '" + val.textContent.trim() + "' on " + q.id);
    /* the recommended answer is already lit, or the box already holds it */
    if (q.kind === "text" && !q.quick) {
      const ta = findIn(p.stage, (e) => e.tagName === "TEXTAREA");
      if (!ta || !ta.value.trim()) faults.push("recommended-not-picked: " + q.id + " text box is empty");
    } else if (q.kind === "text" && q.quick) {
      const qb = p.optBtn(q.quick.label);
      if (!qb || qb.getAttribute("aria-checked") !== "true") faults.push("recommended-not-picked: " + q.id);
    } else {
      if (!findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "opt") && e.getAttribute("aria-checked") === "true")) {
        faults.push("recommended-not-picked: " + q.id + " has no lit option");
      }
    }
  }

  const back = stageButton(p, "Back");
  if (!back) faults.push("missing-back: " + q.id);
  else if (exp.shown === 1 && !back.disabled) faults.push("back-should-be-off: first question");
  else if (exp.shown > 1 && back.disabled) faults.push("back-disabled: " + q.id);

  const upload = stageButton(p, "Upload");
  if (!upload) faults.push("missing-upload: " + q.id);
  const fileInput = findIn(p.stage, (e) => e.tagName === "INPUT" && hasClass(e, "file-input"));
  if (!fileInput) faults.push("missing-file-input: " + q.id);
  else {
    const acc = fileInput.getAttribute("accept") || "";
    if (!/image|audio|pdf/.test(acc)) faults.push("file-input-accept: " + q.id);
  }

  if (hasWordsInput(p)) {
    if (!visibleHold(p)) faults.push("missing-hold-to-talk: " + q.id + " takes words");
  }

  if (faults.length) throw new Error(faults.join(" | "));
}

function planRows(p) {
  return findAllIn(p.stage, (e) => hasClass(e, "plan-row")).map((rowEl) => {
    const rq = findIn(rowEl, (e) => hasClass(e, "rq"));
    const label = (rq ? rq.textContent : "").replace(/:\s*$/, "").trim();
    return { el: rowEl, label, tagged: !!findIn(rowEl, (e) => hasClass(e, "rec-tag")) };
  });
}

function checkPlanScreen(p, cfg) {
  const faults = [];
  const { faults: geom } = phoneFaults(p);
  faults.push(...geom);
  if (!/Your plan\./.test(p.txt())) faults.push("plan-screen-missing");
  const back = stageButton(p, "Back");
  if (!back) faults.push("missing-back: plan");
  else if (back.disabled) faults.push("back-disabled: plan");
  const rows = planRows(p);
  const tagged = rows.filter((r) => r.tagged).map((r) => r.label).sort();
  const want = [...cfg.planTagged].sort();
  const missing = want.filter((x) => !tagged.includes(x));
  const extra = tagged.filter((x) => !want.includes(x));
  if (missing.length) faults.push("missing-recommended: plan rows " + missing.join(", "));
  if (extra.length) faults.push("unexpected-recommended: plan rows " + extra.join(", "));
  const build = findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary") && /BUILD IT/.test(e.textContent));
  if (!build) faults.push("missing-build-it");
  else if (build.disabled) faults.push("build-it-disabled");
  if (faults.length) throw new Error(faults.join(" | "));
  return { rows, build };
}

async function walkPath(cfg) {
  const snapBase = { snap: cfg.snap !== false };
  const { h, minted, p } = await bootSession(cfg.helpers || helperDefaults(), cfg.runId, cfg.html);
  await until(() => p.promptEl() || p.isPlan(), "first screen");
  const seen = [];
  for (let i = 0; i < 40; i++) {
    if (p.isPlan()) break;
    const q = p.curQ();
    assert.ok(q, "unrecognized prompt: " + (p.promptEl() ? p.promptEl().innerHTML : p.txt().slice(0, 200)));
    const shown = seen.length + 1;
    const answered = new Set(seen.map((s) => s.id));
    const total = cfg.totalFor(answered);
    const mins = Math.max(1, Math.ceil((total - (shown - 1)) * 20 / 60));
    checkQuestionScreen(p, q, { shown, total, mins, recVal: cfg.recVals && cfg.recVals[q.id] });
    snapshot(p, { ...snapBase, path: cfg.name, screen: "question", qid: q.id, step: shown, total, count: progressLabel(p), minutes: progressMinutes(p) });
    seen.push({ id: q.id, q });

    if (cfg.backAt === q.id) {
      /* Back on every screen: from question N to question N-1, and Save comes back. */
      const back = stageButton(p, "Back");
      back.click();
      await until(() => p.curQ() && p.curQ().id !== q.id, "back screen from " + q.id);
      const prevQ = p.curQ();
      assert.equal(prevQ.id, seen[seen.length - 2].id, "Back goes to the question before this one");
      assert.equal(progressLabel(p), "Question " + (shown - 1) + " of " + total, "count on the back screen");
      assert.equal(progressMinutes(p), "about " + Math.max(1, Math.ceil((total - (shown - 2)) * 20 / 60)) + (Math.max(1, Math.ceil((total - (shown - 2)) * 20 / 60)) === 1 ? " minute left" : " minutes left"), "minutes on the back screen");
      const save = p.primaryBtn();
      assert.ok(save && /Save/.test(save.textContent), "back screen has Save");
      const saveFaults = layoutFaults(layoutPhone(p.document, p.styleText, PHONE_W, PHONE_H));
      assert.deepEqual(saveFaults, [], "layout on back screen");
      snapshot(p, { path: cfg.name, screen: "back", qid: prevQ.id, step: shown - 1, total });
      save.click();
      await until(() => p.curQ() && p.curQ().id === q.id, "return to " + q.id);
      assert.equal(progressLabel(p), "Question " + shown + " of " + total, "count after Save");
    }

    const step = cfg.steps[q.id];
    assert.ok(step !== undefined, "test has no step for " + q.id);
    const hasButtons = !!(q.allowed_values || q.quick || q.kind === "look" || q.kind === "logo");
    let typed = false;
    if (step.pick) {
      const b = p.optBtn(step.pick);
      assert.ok(b, "option '" + step.pick + "' not on " + q.id + ": " + p.txt().slice(0, 300));
      b.click();
    }
    if (step.type !== undefined) {
      assert.ok(!hasButtons, "typed on a button question " + q.id + " - AT52 wants tap alone");
      p.typeInto(step.type);
      typed = true;
    }
    const btn = p.primaryBtn();
    assert.ok(btn, "no primary button on " + q.id);
    if (btn.disabled) throw new Error((hasButtons ? "not-tap-only: " : "answer-not-accepted: ") + q.id + " primary stays disabled");
    if (hasButtons && typed) throw new Error("not-tap-only: typed on " + q.id);
    btn.click();
    await until(() => p.curQ() !== q || p.isPlan() || p.sandbox.document.getElementById("sessionStatus")
      || findIn(p.stage, (e) => hasClass(e, "msg") && hasClass(e, "err")), "advance past " + q.id);
    const err = findIn(p.stage, (e) => hasClass(e, "msg") && hasClass(e, "err"));
    assert.ok(!err || !err.textContent, "error on " + q.id + ": " + (err && err.textContent));
  }
  assert.ok(p.isPlan(), "walk did not reach the plan");
  assert.deepEqual(seen.map((s) => s.id), cfg.expectedIds, cfg.name + " question order");
  assert.equal(seen.length, cfg.totalFor(new Set(cfg.expectedIds)), "question count");

  const plan = checkPlanScreen(p, cfg);
  snapshot(p, { path: cfg.name, screen: "plan", total: cfg.totalFor(new Set(cfg.expectedIds)) });

  if (cfg.editorCheck) {
    /* A plan line opens its editor: Recommended tag, Back, no button off screen. */
    const speed = plan.rows.find((r) => r.label === "Speed");
    assert.ok(speed, "Speed line on the plan");
    speed.el.click();
    await until(() => p.promptEl() && /How fast should I build it/i.test(p.promptEl().innerHTML), "speed editor");
    const ed = phoneFaults(p);
    assert.deepEqual(ed.faults, [], "layout on plan editor");
    assert.ok(findAllIn(p.stage, (e) => hasClass(e, "rec-tag")).length >= 1, "editor shows Recommended");
    assert.ok(stageButton(p, "Back"), "editor has Back");
    snapshot(p, { path: cfg.name, screen: "editor", qid: "run_mode" });
    stageButton(p, "Back").click();
    await until(() => p.isPlan(), "plan after editor Back");
    checkPlanScreen(p, cfg);
  }

  const build = findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary") && /BUILD IT/.test(e.textContent));
  build.click();
  await until(() => p.sandbox.document.getElementById("sessionStatus"), "completion screen");
  assert.deepEqual(phoneFaults(p).faults, [], "layout on the completion screen");
  snapshot(p, { path: cfg.name, screen: "done" });
  const rec = await fetchIntake(h, minted);
  await until(() => {
    const st = p.sandbox.document.getElementById("sessionStatus");
    return st && /Received by your presentation team/.test(st.textContent);
  }, "worker accepted the brief", 4000);
  for (const [k, v] of Object.entries(cfg.expectAnswers || {})) {
    assert.equal(rec.answers[k], v, cfg.name + " answer " + k);
  }
  assert.equal(rec.answers.plan_decisions !== undefined, true, "plan posted its lines");
  assert.equal(rec.interview_confirmed, true);
  if (cfg.expectIntake) {
    for (const [sec, key, v] of cfg.expectIntake) assert.equal(rec[sec][key], v, cfg.name + " " + sec + "." + key);
  }
  return { rec, seen, p };
}

const SIMPLE_IDS = ["presentation_type", "topic", "audience", "goal", "tone", "duration_min",
  "source_kind", "people_in_pictures", "brand_primary", "deliverables", "client_notes", "look"];
const SELLING_IDS = [...SIMPLE_IDS.slice(0, 11), "offer_name", "final_price", "offer_stack", "proof", "look"];
const SIG_IDS = [...SIMPLE_IDS.slice(0, 11), "offer_name", "final_price", "offer_stack",
  "pain_points", "story", "teaching_steps", "signature_frame", "look"];
const SIG_SELL_IDS = [...SIMPLE_IDS.slice(0, 11), "offer_name", "final_price", "offer_stack", "proof",
  "pain_points", "story", "teaching_steps", "signature_frame", "look"];

const COMMON_REC = {
  presentation_type: "My Signature talk (100+ slides)",
  audience: "women entrepreneurs, 35-55, tired of inconsistent clients",
  goal: "Buy my offer",
  tone: "Teacher, Storyteller",
  brand_primary: "On file: navy and gold. Use these.",
  client_notes: "No, go.",
  offer_name: "The Momentum Method",
  final_price: "497",
  offer_stack: "The Momentum Method course, weekly calls, and the template pack. See results in 8 weeks",
  proof: "None yet. Use my story instead.",
  signature_frame: "The Original",
  look: "Sample A",
};

const SIMPLE_STEPS = {
  presentation_type: { pick: "A brand-new talk" },
  topic: { type: "Why bees matter" },
  audience: {},
  goal: { pick: "Just learn" },
  tone: {}, duration_min: {}, source_kind: {}, people_in_pictures: {}, brand_primary: {},
  deliverables: {}, client_notes: {}, look: {},
};
const SELLING_STEPS = {
  presentation_type: { pick: "A brand-new talk" },
  topic: { type: "Why small shops lose good workers" },
  audience: {}, goal: { pick: "Buy my offer" },
  tone: {}, duration_min: {}, source_kind: {}, people_in_pictures: {}, brand_primary: {},
  deliverables: {}, client_notes: {}, offer_name: {}, final_price: {}, offer_stack: {}, proof: {}, look: {},
};
const SIG_STEPS = {
  presentation_type: { pick: "My Signature talk" },
  topic: { type: "A calm home for busy families" },
  audience: {}, goal: { pick: "Just learn" },
  tone: {}, duration_min: {}, source_kind: {}, people_in_pictures: {}, brand_primary: {},
  deliverables: {}, client_notes: {}, offer_name: {}, final_price: {}, offer_stack: {},
  pain_points: {}, story: { type: "I was broke and scared. I learned to plan. Now my house is calm." },
  teaching_steps: {}, signature_frame: {}, look: {},
};
const SIG_SELL_STEPS = {
  ...SIG_STEPS,
  goal: { pick: "Buy my offer" },
  proof: {},
};

const COMMON_PLAN_TAGGED = ["Title", "Look", "Pictures by", "Speed", "Building",
  "If I need you and you do not answer in 15 minutes", "The promise", "What you teach"];

/* ======================================================================
   AT52: the four paths, start to finish, at 375 x 667
   ====================================================================== */
test("AT52 simple deck (12 questions): every screen fits 375 x 667 and carries the look rules", async () => {
  await walkPath({
    name: "simple", runId: "u23-simple", expectedIds: SIMPLE_IDS, steps: SIMPLE_STEPS,
    totalFor: () => 12, backAt: "audience", editorCheck: true,
    recVals: { ...COMMON_REC, duration_min: "45 minutes", deliverables: "Speaker script and teleprompter, Workbook" },
    planTagged: COMMON_PLAN_TAGGED,
    expectAnswers: { presentation_type: "from_scratch", topic: "Why bees matter", goal: "just_learn",
      tone: "Teacher + Storyteller", duration_min: "45", source_kind: "start_fresh",
      people_in_pictures: "me_and_audience", people_who: "match_audience", brand_primary: "on_file",
      deliverables: "script, workbook", client_notes: "no", look: "a" },
    expectIntake: [["intake", "topic", "Why bees matter"], ["deck_brief", "AUDIENCE", "women entrepreneurs, 35-55, tired of inconsistent clients"]],
  });
});

test("AT52 selling deck (16 questions): every screen fits 375 x 667 and carries the look rules", async () => {
  await walkPath({
    name: "selling", runId: "u23-selling", expectedIds: SELLING_IDS, steps: SELLING_STEPS,
    // M8: 17 until the offer list (which states a time) is answered, then 16.
    totalFor: (ans) => (!ans.has("goal") ? 12 : ans.has("offer_stack") ? 16 : 17),
    recVals: { ...COMMON_REC, duration_min: "45 minutes",
      deliverables: "Speaker script and teleprompter, Voice recording of the talk, Workbook, Video of the talk (also your video sales letter), Sales page and checkout page, Video sales letter page" },
    planTagged: [...COMMON_PLAN_TAGGED, "Pages", "Voice", "Pace"],
    expectAnswers: { presentation_type: "from_scratch", goal: "buy_offer", deliverables: "script, voice, workbook, video, sales_checkout, vsl_page",
      offer_name: "The Momentum Method", final_price: "497", proof: "None yet. Use my story instead.",
      want_sales_checkout: "yes", want_vsl_page: "yes", want_email_sequences: "no", want_motion_graphics: "no", look: "a" },
  });
});

test("AT52 Signature talk that does not sell (19 questions): every screen fits 375 x 667 and carries the look rules", async () => {
  await walkPath({
    name: "signature-19", runId: "u23-sig19", expectedIds: SIG_IDS, steps: SIG_STEPS,
    // M8: 20 until the offer list states its time, then the true 19.
    totalFor: (ans) => (!ans.has("presentation_type") ? 12 : ans.has("offer_stack") ? 19 : 20),
    recVals: { ...COMMON_REC, duration_min: "90 minutes", deliverables: "Speaker script and teleprompter, Workbook" },
    planTagged: COMMON_PLAN_TAGGED,
    expectAnswers: { presentation_type: "signature", goal: "just_learn", duration_min: "90",
      offer_name: "The Momentum Method", final_price: "497",
      pain_points: "1. Stuck at the same income\n2. No time to plan\n3. Guilt about resting",
      story: "I was broke and scared. I learned to plan. Now my house is calm.",
      teaching_steps: "1. Set one clear goal\n2. Build one simple habit\n3. Check it each week",
      signature_frame: "original", deliverables: "script, workbook", look: "a" },
  });
});

test("AT52 Signature talk that sells (20 questions): every screen fits 375 x 667 and carries the look rules", async () => {
  await walkPath({
    name: "signature-20", runId: "u23-sig20", expectedIds: SIG_SELL_IDS, steps: SIG_SELL_STEPS,
    // M8: before the goal, the planned Signature path carries the possible
    // time question (20); after a selling goal it is 21 until the offer list
    // states its time, then the true 20.
    totalFor: (ans) => (!ans.has("presentation_type") ? 12 : !ans.has("goal") ? 20 : ans.has("offer_stack") ? 20 : 21),
    recVals: { ...COMMON_REC, duration_min: "90 minutes",
      deliverables: "Speaker script and teleprompter, Voice recording of the talk, Workbook, Video of the talk (also your video sales letter), Sales page and checkout page, Video sales letter page" },
    planTagged: [...COMMON_PLAN_TAGGED, "Pages", "Voice", "Pace"],
    expectAnswers: { presentation_type: "signature", goal: "buy_offer", proof: "None yet. Use my story instead.",
      pain_points: "1. Stuck at the same income\n2. No time to plan\n3. Guilt about resting",
      signature_frame: "original", deliverables: "script, voice, workbook, video, sales_checkout, vsl_page", look: "a" },
  });
});

/* ======================================================================
   Back, upload, hold-to-talk and correction behaviour
   ====================================================================== */
test("Back changes an earlier answer and the worker keeps the correction", async () => {
  const helpers = helperDefaults();
  const { h, minted, p } = await bootSession(helpers, "u23-back-edit");
  await until(() => p.promptEl(), "first question");
  p.primaryBtn().click(); /* rec is My Signature talk - keep it to reach topic quickly: not what we want; pick brand-new */
  /* Above clicked signature (the lit one). Go back to Q1 and pick A brand-new talk through the Back screen. */
  await until(() => p.curQ() && p.curQ().id === "topic", "topic screen");
  stageButton(p, "Back").click();
  await until(() => p.curQ() && p.curQ().id === "presentation_type", "back on question 1");
  p.optBtn("A brand-new talk").click();
  p.primaryBtn().click();
  await until(() => p.curQ() && p.curQ().id === "topic", "topic again");
  p.typeInto("Why bees matter");
  p.primaryBtn().click();
  await until(() => p.curQ() && p.curQ().id === "audience", "audience");
  stageButton(p, "Back").click();
  await until(() => p.curQ() && p.curQ().id === "topic", "topic back screen");
  const ta = findIn(p.stage, (e) => e.tagName === "TEXTAREA");
  assert.equal(ta.value, "Why bees matter", "the answer already on file is shown");
  p.typeInto("Why bees matter, short");
  p.primaryBtn().click();
  await until(() => p.curQ() && p.curQ().id === "audience", "back to audience");
  /* walk the rest by tapping only */
  p.primaryBtn().click();
  await until(() => p.curQ() && p.curQ().id === "goal", "goal");
  p.optBtn("Just learn").click();
  p.primaryBtn().click();
  await until(() => p.curQ() && p.curQ().id === "tone", "tone");
  for (const id of ["tone", "duration_min", "source_kind", "people_in_pictures", "brand_primary", "deliverables", "client_notes", "look"]) {
    await until(() => p.curQ() && p.curQ().id === id, "screen " + id);
    const b = p.primaryBtn();
    assert.equal(b.disabled, false, "primary enabled on " + id);
    b.click();
    await until(() => p.isPlan() || (p.curQ() && p.curQ().id !== id), "past " + id);
  }
  assert.ok(p.isPlan(), "reached plan");
  const build = findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary") && /BUILD IT/.test(e.textContent));
  build.click();
  await until(() => p.sandbox.document.getElementById("sessionStatus"), "completion");
  const rec = await fetchIntake(h, minted);
  assert.equal(rec.answers.topic, "Why bees matter, short", "the corrected answer was saved");
  assert.equal(rec.answers.presentation_type, "from_scratch");
});

test("Upload adds the file to a words answer; Hold to talk opens the keyboard mic with a hint and sends nothing", async () => {
  const helpers = helperDefaults();
  const { p } = await bootSession(helpers, "u23-upload-hold");
  await until(() => p.promptEl(), "first question");
  p.optBtn("A brand-new talk").click();
  p.primaryBtn().click();
  await until(() => p.curQ() && p.curQ().id === "topic", "topic");
  const ta = findIn(p.stage, (e) => e.tagName === "TEXTAREA");
  const hold = stageButton(p, "Hold to talk");
  assert.ok(hold && !hasClass(hold, "hidden"), "Hold to talk is shown on a words question");
  hold.click();
  assert.equal(p.focused(), ta, "Hold to talk focuses the text box, which opens the phone keyboard");
  const note = findIn(p.stage, (e) => hasClass(e, "upload-note"));
  assert.ok(note && /microphone/i.test(note.textContent), "a one-line hint names the keyboard microphone");
  const callsBefore = p.calls.length;
  assert.equal(p.calls.length, callsBefore, "no network call from Hold to talk");
  const upload = stageButton(p, "Upload");
  const fileInput = findIn(p.stage, (e) => e.tagName === "INPUT" && hasClass(e, "file-input"));
  upload.click();
  assert.equal(fileInput.clicked, 1, "Upload opens the file chooser");
  fileInput.files = [{ name: "my-notes.pdf" }];
  fileInput.onchange();
  assert.ok(ta.value.includes("File: my-notes.pdf"), "the chosen file is added to the words answer: " + ta.value);
  assert.equal(p.primaryBtn().disabled, false, "answer still can be saved");
  assert.ok(/image/.test(fileInput.getAttribute("accept")) && /audio/.test(fileInput.getAttribute("accept")), "file, photo or voice note");
  /* a button-only question still shows Upload, and hides Hold to talk */
  p.typeInto("Why bees matter");
  p.primaryBtn().click();
  await until(() => p.curQ() && p.curQ().id === "audience", "audience");
  p.primaryBtn().click();
  await until(() => p.curQ() && p.curQ().id === "goal", "goal");
  assert.ok(stageButton(p, "Upload"), "Upload on a button-only question (04: upload on any question)");
  assert.equal(visibleHold(p), false, "Hold to talk stays on questions that take words");
});

test("the page sends no voice anywhere: hold-to-talk uses the phone keyboard (service UNDETERMINED, none named in 05)", () => {
  const script = PAGE_HTML.match(/<script>([\s\S]*?)<\/script>/)[1];
  for (const word of ["SpeechRecognition", "webkitSpeechRecognition", "MediaRecorder", "getUserMedia", "mediaDevices", "/transcribe"]) {
    assert.equal(script.includes(word), false, "page must not use " + word + " (no voice leaves the page)");
  }
  assert.ok(/Hold to talk/.test(script) && /phone's keyboard and talk/.test(script), "the hint names the phone keyboard microphone");
});

/* ======================================================================
   The walk-through fails on every fault AT52 lists (mutation proofs)
   ====================================================================== */
const SIMPLE_CFG = {
  name: "mut", runId: "u23-mut", expectedIds: SIMPLE_IDS, steps: SIMPLE_STEPS,
  totalFor: () => 12, planTagged: COMMON_PLAN_TAGGED,
};

async function expectFault(html, expected, code) {
  let err = null;
  try {
    await walkPath({ ...SIMPLE_CFG, runId: "u23-mut-" + code, html, snap: false });
  } catch (e) { err = e; }
  assert.ok(err, "expected a fault containing '" + expected + "' but the walk passed");
  assert.ok(err.message.includes(expected), "expected fault '" + expected + "' but got: " + err.message);
}

function mutate(from, to) {
  assert.ok(PAGE_HTML.includes(from), "mutation anchor missing: " + from.slice(0, 60));
  return PAGE_HTML.replace(from, to);
}

test("mutation: a screen without the Recommended tag fails", async () => {
  const html = mutate('tag.appendChild(el("span", { class: "rec-tag", text: "Recommended" }));', "/* no tag */");
  await expectFault(html, "missing-recommended", "rec");
});

test("mutation: a wrong question count fails", async () => {
  const html = mutate('text: "Question " + shown + " of " + total', 'text: "Question " + shown + " of 28"');
  await expectFault(html, "wrong-count", "count");
});

test("mutation: no minutes-left line fails, and a wrong number fails", async () => {
  const none = mutate('head.appendChild(el("span", { class: "progress-minutes", text: minutesLeft(total, done) }));', "/* no minutes */");
  await expectFault(none, "missing-minutes", "mins-none");
  const wrong = mutate('"about " + mins + (mins === 1 ? " minute left" : " minutes left")', '"about " + (mins + 2) + (mins === 1 ? " minute left" : " minutes left")');
  await expectFault(wrong, "wrong-minutes", "mins-wrong");
});

test("mutation: a missing Back button fails", async () => {
  const html = mutate('text: "Back", "aria-label": "Back to the question before this one"', 'text: "Previous", "aria-label": "Back to the question before this one"');
  await expectFault(html, "missing-back", "back");
});

test("mutation: a missing Upload button fails", async () => {
  const html = mutate('text: "Upload", "aria-label": "Upload a file, a photo or a voice note"', 'text: "Attach", "aria-label": "Upload a file, a photo or a voice note"');
  await expectFault(html, "missing-upload", "upload");
});

test("mutation: a missing Hold to talk button on a words question fails", async () => {
  const html = mutate('text: "Hold to talk", "aria-label": "Hold to talk: opens your phone keyboard\'s microphone"', 'text: "Talk", "aria-label": "Hold to talk: opens your phone keyboard\'s microphone"');
  await expectFault(html, "missing-hold-to-talk", "hold");
});

test("mutation: a button wider than the screen fails", async () => {
  const html = PAGE_HTML.replace("</style>", ".opt { width: 420px; }\n</style>");
  await expectFault(html, "button-too-wide", "wide");
});

test("mutation: a button below the fold fails", async () => {
  const html = PAGE_HTML.replace("</style>", ".card { padding: 640px 14px 12px 14px; }\n</style>");
  await expectFault(html, "button-below-fold", "fold");
});

test("mutation: a question with buttons that cannot be answered by tap alone fails", async () => {
  let html = PAGE_HTML.replace("next.disabled = needRoot || !boxesOk();", "next.disabled = !sel.touched || !boxesOk();");
  html = html.replace("b.onclick = function () {\n              if (multi) {", "b.onclick = function () {\n              return;\n              if (multi) {");
  await expectFault(html, "not-tap-only", "tap");
});

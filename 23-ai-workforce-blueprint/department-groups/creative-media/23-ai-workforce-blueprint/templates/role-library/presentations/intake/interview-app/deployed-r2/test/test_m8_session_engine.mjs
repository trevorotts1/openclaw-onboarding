// M8: the session route hands the stored engine word to the page, and a
// "new" session never hands out the time_to_result row. Both ways the worker
// builds a question set are covered: the caller's payload (the box stamps
// `engine` on it) and the imported pages/questions.json set used while
// INTAKE_NEW_SESSION_SET=new. A session without the word behaves as before.
//   node --test deployed-r2/test/test_m8_session_engine.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { R2Shim, WorkerHarness } from "../../test/pres024_env.mjs";
import worker from "../src/index.js";

const QUESTIONS = [
  { id: "offer_name", order: 1, kind: "text", required: true, prompt: "Offer?", storeOn: "deck_brief.OFFER_NAME" },
  { id: "time_to_result", order: 2.5, kind: "text", required: false, prompt: "How soon does your buyer see the result?", storeOn: "deck_brief.TIME_TO_RESULT", conditional_on: { id: "needs_offer", equals: "yes" } },
  { id: "audience", order: 3, kind: "text", required: true, prompt: "Audience?", storeOn: "deck_brief.AUDIENCE" },
];
const BASE_KEYS = ["answered", "company_id", "expires_at", "installation_id", "intake_session_id", "presentation_id", "progress", "question_set", "questions", "requires_confirm_code", "run_id", "status"];

function makeEnv(extra = {}) {
  return { STORE: new R2Shim(), INTAKE_ADMIN_TOKEN: "admin-tok", ...extra };
}

async function mint(h, runId, payload) {
  const body = { run_id: runId, box_id: "box1", company_id: "acme", installation_id: "install-test", presentation_id: "presentation-test" };
  if (payload !== undefined) body.questions_payload = payload;
  const res = await h.handle("POST", "/api/sessions", { token: "admin-tok", body });
  assert.equal(res.status, 201, "mint: " + JSON.stringify(res.body));
  return res.body;
}

async function answer(h, token, questionId, value) {
  return h.handle("POST", `/api/sessions/${token}/answers`, { body: { question_id: questionId, value } });
}

function payloadWith(engine) {
  const p = { question_set: "standard", questions: QUESTIONS.map((q) => ({ ...q })) };
  if (engine !== undefined) p.engine = engine;
  return p;
}

test("M8 box-new caller payload: GET hands out engine=new, no time row, and the next answer still lands", async () => {
  const h = new WorkerHarness(worker, makeEnv());
  const s = await mint(h, "run-m8-new", payloadWith("new"));
  const g = await h.handle("GET", `/api/sessions/${s.token}`);
  assert.equal(g.status, 200, JSON.stringify(g.body));
  assert.equal(g.body.engine, "new");
  assert.deepEqual(g.body.questions.map((q) => q.id), ["offer_name", "audience"]);
  assert.equal(g.body.progress.total, 2);
  assert.equal(g.body.status, "open");
  assert.equal(g.body.question_set, "standard");
  assert.deepEqual(g.body.answered, []);
  assert.equal((await answer(h, s.token, "offer_name", "The Momentum Method")).status, 200);
  assert.equal((await answer(h, s.token, "audience", "garden club")).status, 200, "audience must not be stuck behind a dropped time row");
});

test("M8 imported new set: GET hands out engine=new and the imported rows minus time_to_result", async () => {
  const env = makeEnv({ INTAKE_NEW_SESSION_SET: "new" });
  const h = new WorkerHarness(worker, env);
  const s = await mint(h, "run-m8-imported", payloadWith("old"));
  const g = await h.handle("GET", `/api/sessions/${s.token}`);
  assert.equal(g.status, 200, JSON.stringify(g.body));
  assert.equal(g.body.engine, "new");
  const file = JSON.parse(readFileSync(new URL("../../pages/questions.json", import.meta.url), "utf8"));
  assert.ok(file.questions.some((q) => q.id === "time_to_result"), "the imported file itself still carries the row");
  assert.deepEqual(g.body.questions, file.questions.filter((q) => q.id !== "time_to_result"));
  assert.ok(g.body.questions.some((q) => q.id === "look"));
  const stored = JSON.parse(env.STORE.map.get(`sessions/${s.token}.json`));
  assert.equal(JSON.parse(stored.questions_json).engine, "new", "the stored session carries the word");
});

test("M8 box-old caller payload: GET hands out engine=old and exactly the stored rows", async () => {
  const h = new WorkerHarness(worker, makeEnv());
  const payload = payloadWith("old");
  const s = await mint(h, "run-m8-old", payload);
  const g = await h.handle("GET", `/api/sessions/${s.token}`);
  assert.equal(g.status, 200, JSON.stringify(g.body));
  assert.equal(g.body.engine, "old");
  assert.deepEqual(g.body.questions, payload.questions);
  assert.equal(g.body.progress.total, 3);
  assert.equal((await answer(h, s.token, "offer_name", "The Momentum Method")).status, 200);
  assert.equal((await answer(h, s.token, "time_to_result", "8 weeks")).status, 200, "the old engine still asks and takes the time");
});

test("M8 no engine word: GET is exactly the base answer with no engine key", async () => {
  const h = new WorkerHarness(worker, makeEnv());
  const payload = payloadWith(undefined);
  const s = await mint(h, "run-m8-none", payload);
  const g = await h.handle("GET", `/api/sessions/${s.token}`);
  assert.equal(g.status, 200, JSON.stringify(g.body));
  assert.ok(!("engine" in g.body), "no word stored, no word handed out");
  assert.deepEqual(Object.keys(g.body).sort(), BASE_KEYS);
  assert.deepEqual(g.body.questions, payload.questions);
  assert.equal(g.body.progress.total, 3);
  assert.equal(g.body.progress.current_id, "offer_name");
});

// The material box (extracted_substance): shown and required whenever the
// person picks upload_file / paste_link / talk_it_out for ANY deck kind, and
// for a content deck also when they pick start_fresh. Never otherwise.
const MATERIAL_QUESTIONS = [
  { id: "presentation_type", order: 1, kind: "enum", required: true, prompt: "Kind?", storeOn: "pre_presentation_capture.PRESENTATION_TYPE", allowed_values: ["from_scratch", "content_personal", "content_general", "signature"] },
  { id: "source_kind", order: 7, kind: "enum", required: true, prompt: "Build from?", storeOn: "intake.source_kind", allowed_values: ["upload_file", "paste_link", "talk_it_out", "start_fresh"] },
  { id: "extracted_substance", order: 7.1, kind: "text", required: true, prompt: "Paste the link.", storeOn: "pre_presentation_capture.EXTRACTED_SUBSTANCE",
    conditional_on: { any: [{ id: "source_kind", in: ["upload_file", "paste_link", "talk_it_out"] }, { id: "presentation_type", in: ["content_personal", "content_general"] }] } },
  { id: "people_in_pictures", order: 8, kind: "enum", required: true, prompt: "Pictures?", storeOn: "intake.people_in_pictures", allowed_values: ["me", "audience", "me_and_audience", "no_people"] },
];
const materialPayload = () => ({ question_set: "standard", questions: MATERIAL_QUESTIONS.map((q) => ({ ...q })) });
const complete = (h, token) => h.handle("POST", `/api/sessions/${token}/complete`, { body: {} });

test("material box: a Signature paste_link session must answer extracted_substance next", async () => {
  const h = new WorkerHarness(worker, makeEnv());
  const s = await mint(h, "run-material-sig-paste", materialPayload());
  assert.equal((await answer(h, s.token, "presentation_type", "signature")).status, 200);
  assert.equal((await answer(h, s.token, "source_kind", "paste_link")).status, 200);
  const early = await answer(h, s.token, "people_in_pictures", "me");
  assert.equal(early.status, 409, JSON.stringify(early.body));
  assert.ok(early.body.error.includes("extracted_substance"), JSON.stringify(early.body));
  assert.equal((await answer(h, s.token, "extracted_substance", "https://example.com/talk.pdf")).status, 200);
  assert.equal((await answer(h, s.token, "people_in_pictures", "me")).status, 200);
  assert.equal((await complete(h, s.token)).status, 200);
});

test("material box: a Signature start_fresh session is never asked for extracted_substance", async () => {
  const h = new WorkerHarness(worker, makeEnv());
  const s = await mint(h, "run-material-sig-fresh", materialPayload());
  assert.equal((await answer(h, s.token, "presentation_type", "signature")).status, 200);
  assert.equal((await answer(h, s.token, "source_kind", "start_fresh")).status, 200);
  assert.equal((await answer(h, s.token, "people_in_pictures", "me")).status, 200,
    "people_in_pictures must not be stuck behind an unasked material box");
  assert.equal((await complete(h, s.token)).status, 200);
});

test("material box: a content deck that starts fresh still owes its material", async () => {
  const h = new WorkerHarness(worker, makeEnv());
  const s = await mint(h, "run-material-content-fresh", materialPayload());
  assert.equal((await answer(h, s.token, "presentation_type", "content_general")).status, 200);
  assert.equal((await answer(h, s.token, "source_kind", "start_fresh")).status, 200);
  const blocked = await complete(h, s.token);
  assert.equal(blocked.status, 409, JSON.stringify(blocked.body));
  assert.ok(blocked.body.missing.includes("extracted_substance"), JSON.stringify(blocked.body));
  assert.equal((await answer(h, s.token, "extracted_substance", "the main things from my notes")).status, 200);
  assert.equal((await answer(h, s.token, "people_in_pictures", "me")).status, 200);
  assert.equal((await complete(h, s.token)).status, 200);
});

test("mint answer says the served page shows both sets, on either switch; an old session still finishes", async () => {
  for (const extra of [{}, { INTAKE_NEW_SESSION_SET: "new" }, { INTAKE_NEW_SESSION_SET: "old" }]) {
    const h = new WorkerHarness(worker, makeEnv(extra));
    const s = await mint(h, "run-dual-" + (extra.INTAKE_NEW_SESSION_SET || "unset"), payloadWith("old"));
    assert.equal(s.dual_set_page, true, "mint answer word for switch " + JSON.stringify(extra));
  }
  // An old-set session already open still finishes on its stored set.
  const h = new WorkerHarness(worker, makeEnv({ INTAKE_NEW_SESSION_SET: "old" }));
  const s = await mint(h, "run-dual-old-finish", payloadWith(undefined));
  assert.equal((await answer(h, s.token, "offer_name", "The Momentum Method")).status, 200);
  assert.equal((await answer(h, s.token, "time_to_result", "8 weeks")).status, 200);
  assert.equal((await answer(h, s.token, "audience", "garden club")).status, 200);
  assert.equal((await h.handle("POST", `/api/sessions/${s.token}/complete`, { body: {} })).status, 200);
});

test("M8 legacy stored session stamped new after mint: GET still drops the time row", async () => {
  const env = makeEnv();
  const h = new WorkerHarness(worker, env);
  const s = await mint(h, "run-m8-legacy", payloadWith(undefined));
  const key = `sessions/${s.token}.json`;
  const stored = JSON.parse(env.STORE.map.get(key));
  const payload = JSON.parse(stored.questions_json);
  payload.engine = "new";
  stored.questions_json = JSON.stringify(payload);
  env.STORE.map.set(key, JSON.stringify(stored));
  const g = await h.handle("GET", `/api/sessions/${s.token}`);
  assert.equal(g.status, 200, JSON.stringify(g.body));
  assert.equal(g.body.engine, "new");
  assert.deepEqual(g.body.questions.map((q) => q.id), ["offer_name", "audience"]);
});

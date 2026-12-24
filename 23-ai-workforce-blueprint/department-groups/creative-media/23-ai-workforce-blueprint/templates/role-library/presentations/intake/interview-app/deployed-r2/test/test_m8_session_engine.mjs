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

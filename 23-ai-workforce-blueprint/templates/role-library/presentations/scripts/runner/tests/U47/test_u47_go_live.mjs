// U47 (R58, AT61): the safe go-live of the interview mini app, tested on COPIES
// of the worker with a fake Wrangler command set and the in-memory R2 store.
// No live worker, no Cloudflare account, no network, no browser.
//   node --test test_u47_go_live.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, readFileSync, rmSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import {
  ADMIN, APP, REAL_APP, currentDeployment, invoke, loadWorker, makeEnv,
  makeWorkspace, newQuestionSet, oldPayload, oldQuestions, runWrangler, scratchDir, versionDeployment,
} from "./deploy_kit.mjs";
import { bootServedPage, walkNewToSubmitted, walkOldToSubmitted, until } from "./page_driver.mjs";
import { parseToml } from "./fake_wrangler.mjs";

const { R2Shim } = await import(pathToFileURL(path.join(APP, "test/pres024_env.mjs")).href);

async function mint(worker, env, { runId, presentationId, payload }) {
  const body = {
    run_id: runId, box_id: "box1", company_id: "acme", installation_id: "install-test", presentation_id: presentationId,
  };
  if (payload !== undefined) body.questions_payload = payload;
  return invoke(worker, env, "POST", "/api/sessions", { token: ADMIN, body });
}

// M8: a new-set session is handed the imported rows minus time_to_result.
const handedNew = (set) => set.questions.filter((q) => q.id !== "time_to_result");

async function readIntake(worker, env, minted) {
  const res = await invoke(worker, env, "GET",
    "/api/intake?id=" + encodeURIComponent(minted.intake_session_id)
    + "&company_id=acme&installation_id=install-test&presentation_id=" + minted.presentation_id
    + "&run_id=" + encodeURIComponent(minted.run_id), { token: ADMIN });
  assert.equal(res.status, 200, res.text);
  return res.json.intake;
}

test("U47 config: one command to go live and one to go back are carried by wrangler.toml", () => {
  const toml = readFileSync(path.join(REAL_APP, "deployed-r2/wrangler.toml"), "utf8");
  const cfg = parseToml(toml);
  assert.equal(cfg.name, "presentation-intake");
  assert.equal(cfg.main, "src/index.js");
  assert.equal(cfg.preview_urls, true, "Version URLs for trying a copy before go-live");
  // The page served at go-live is pages/index.html, which draws both question sets.
  assert.equal(cfg.assets.directory, "../pages");
  assert.equal(cfg.assets.binding, "ASSETS");
  assert.equal(cfg.assets.not_found_handling, "single-page-application");
  // The safe default: a plain deploy keeps minting new sessions exactly as the old worker did.
  assert.equal(cfg.vars.INTAKE_NEW_SESSION_SET, "old");
  // Both one-command forms are written down where the operator deploys.
  assert.ok(toml.includes("wrangler deploy --var INTAKE_NEW_SESSION_SET:new"), "go-live command");
  assert.ok(toml.includes("wrangler deploy --var INTAKE_NEW_SESSION_SET:old"), "go-back command");
  assert.ok(toml.includes("wrangler rollback"), "native rollback named");
});

test("U47-AT61: an old-set session stays on its old questions, a new session gets the new set, and the roll-back command restores the old worker with both sessions working", async () => {
  const tmp = scratchDir("u47-at61");
  const stateDir = path.join(tmp, "state");
  mkdirSync(stateDir, { recursive: true });
  const { workerCwd } = makeWorkspace(tmp);
  const store = new R2Shim();
  const oldQs = await oldQuestions();
  const newSet = newQuestionSet();
  assert.equal(oldQs.length, 28);
  assert.equal(newSet.questions.length, 52);
  assert.equal(newQuestionSet().questions.some((q) => q.id === "look"), true);
  try {
    // ---- before the change: the safe deployment (plain deploy, var "old") ----
    let r = runWrangler(stateDir, workerCwd, ["deploy"]);
    assert.equal(r.status, 0, r.stderr);
    assert.equal(r.out.vars.INTAKE_NEW_SESSION_SET, "old");
    let dep = currentDeployment(stateDir);
    let worker = await loadWorker(dep);
    let env = makeEnv(dep, store);

    // A session saved under the old set (the old bridge sends the old 28-row payload).
    const oldMint = await mint(worker, env, { runId: "u47-old", presentationId: "pres-old", payload: oldPayload(oldQs) });
    assert.equal(oldMint.status, 201, oldMint.text);
    const oldTok = oldMint.json.token;
    oldMint.json.presentation_id = "pres-old";
    let g = await invoke(worker, env, "GET", "/api/sessions/" + oldTok);
    assert.equal(g.status, 200);
    assert.deepEqual(g.json.questions, oldQs, "the old session stores the old 28 questions");
    const storedBefore = store.map.get("sessions/" + oldTok + ".json");
    assert.ok(storedBefore);

    // ---- go live: ONE command overrides the switch for this deployment ----
    r = runWrangler(stateDir, workerCwd, ["deploy", "--var", "INTAKE_NEW_SESSION_SET:new"]);
    assert.equal(r.status, 0, r.stderr);
    const liveId = r.out.deployment;
    dep = currentDeployment(stateDir);
    assert.equal(dep.id, liveId);
    assert.equal(dep.vars.INTAKE_NEW_SESSION_SET, "new");
    worker = await loadWorker(dep);
    env = makeEnv(dep, store);

    // Opening the old session after the change: its stored set is untouched, it shows the old questions.
    assert.equal(store.map.get("sessions/" + oldTok + ".json"), storedBefore, "go-live never rewrites a saved session");
    g = await invoke(worker, env, "GET", "/api/sessions/" + oldTok);
    assert.equal(g.status, 200);
    assert.deepEqual(g.json.questions, oldQs);
    let page = await invoke(worker, env, "GET", "/s/" + oldTok);
    assert.equal(page.status, 200);
    assert.equal(page.text, readFileSync(path.join(APP, "pages/index.html"), "utf8"), "the served page is the new dual-set page");
    const oldPage = bootServedPage(page.text, oldTok, (m, u, o) => invoke(worker, env, m, u, o));
    let oldWalk;
    try {
      await until(() => oldPage.promptEl(), "the old first question", 8000);
      assert.equal(oldPage.promptEl().innerHTML, oldQs[0].prompt, "an old-set session shows the old question wording");
      oldWalk = await walkOldToSubmitted(oldPage, oldQs);
    } finally { oldPage.stop(); }
    assert.equal(oldWalk.seen.length, 25, oldWalk.seen.join(","));
    assert.ok(oldWalk.status.includes("Saved and queued") || oldWalk.status.includes("Received"), oldWalk.status);
    const oldIntake = await readIntake(worker, env, oldMint.json);
    assert.equal(oldIntake.deck_brief.OFFER_NAME, "The Momentum Method");
    assert.equal(oldIntake.pre_presentation_capture.WANT_VSL_PAGE, "no");

    // A NEW session shows the new set — even though the caller sent the old payload.
    const newMint = await mint(worker, env, { runId: "u47-new", presentationId: "pres-new", payload: oldPayload(oldQs) });
    assert.equal(newMint.status, 201, newMint.text);
    const newTok = newMint.json.token;
    newMint.json.presentation_id = "pres-new";
    g = await invoke(worker, env, "GET", "/api/sessions/" + newTok);
    assert.equal(g.status, 200);
    assert.equal(g.json.questions.length, 51);
    assert.equal(g.json.engine, "new", "the new-set session hands its engine word to the page");
    assert.deepEqual(g.json.questions, handedNew(newSet), "a new session gets pages/questions.json minus the M8 time row");
    assert.ok(g.json.questions.some((q) => q.id === "look"));
    page = await invoke(worker, env, "GET", "/s/" + newTok);
    assert.equal(page.status, 200);
    assert.ok(page.text.includes("data-look-sig"), "the look script rides the new-set page");
    const newPage = bootServedPage(page.text, newTok, (m, u, o) => invoke(worker, env, m, u, o));
    try {
      await until(() => newPage.promptEl(), "the new first question", 8000);
      assert.equal(newPage.promptEl().innerHTML, "What kind of presentation do you need?");
      assert.ok(newPage.txt().includes("Question 1 of 12"), newPage.txt().slice(0, 300));
      assert.ok(newPage.txt().includes("Recommended"), "the new flow with its Recommended tag");
    } finally { newPage.stop(); }

    // ---- go back: ONE command (the roll-back command restores the old worker deployment) ----
    r = runWrangler(stateDir, workerCwd, ["rollback"]);
    assert.equal(r.status, 0, r.stderr);
    assert.equal(r.out.rolled_back_from, liveId);
    dep = currentDeployment(stateDir);
    assert.equal(dep.id, liveId - 1, "the previous (old worker) deployment is active again");
    assert.equal(dep.rolledBackFrom, liveId);
    assert.equal(dep.vars.INTAKE_NEW_SESSION_SET, "old");
    worker = await loadWorker(dep);
    env = makeEnv(dep, store);

    // Both sessions still work after roll-back.
    // (a) the old-set session: complete and reachable under its own link.
    g = await invoke(worker, env, "GET", "/api/sessions/" + oldTok);
    assert.equal(g.status, 409, "a completed old session reports complete");
    page = await invoke(worker, env, "GET", "/s/" + oldTok);
    assert.equal(page.status, 200);
    assert.ok(page.text.includes("Your presentation"), "the old session's link still renders after rollback");
    // (b) the new-set session: still shows the new set and submits through the page.
    g = await invoke(worker, env, "GET", "/api/sessions/" + newTok);
    assert.equal(g.status, 200);
    assert.deepEqual(g.json.questions, handedNew(newSet), "the new-set session keeps its new questions after rollback");
    page = await invoke(worker, env, "GET", "/s/" + newTok);
    assert.equal(page.status, 200);
    assert.ok(page.text.includes("data-look-sig"));
    const newPage2 = bootServedPage(page.text, newTok, (m, u, o) => invoke(worker, env, m, u, o));
    let newWalk;
    try { newWalk = await walkNewToSubmitted(newPage2, newSet.questions); } finally { newPage2.stop(); }
    assert.ok(newWalk.seen.includes("look"), newWalk.seen.join(","));
    assert.ok(newWalk.status.includes("Saved and queued") || newWalk.status.includes("Received"), newWalk.status);
    const newIntake = await readIntake(worker, env, newMint.json);
    assert.equal(newIntake.intake.topic, "Why bees matter");
    assert.equal(newIntake.deck_brief.AUDIENCE, "garden club");
    assert.equal(newIntake.answers.look, "a");
    assert.equal(newIntake.answers.presentation_type, "from_scratch");

    // The old worker's behaviour for NEW sessions is back: a session minted after
    // the roll-back gets the caller's old payload again.
    const postMint = await mint(worker, env, { runId: "u47-post", presentationId: "pres-post", payload: oldPayload(oldQs) });
    assert.equal(postMint.status, 201, postMint.text);
    g = await invoke(worker, env, "GET", "/api/sessions/" + postMint.json.token);
    assert.equal(g.json.questions.length, 28);
    assert.deepEqual(g.json.questions, oldQs);
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
});

test("U47 copy first: a version upload is tried as a copy without touching the live deployment; the one-command go-back deploy restores old behaviour", async () => {
  const tmp = scratchDir("u47-copy");
  const stateDir = path.join(tmp, "state");
  mkdirSync(stateDir, { recursive: true });
  const { workerCwd } = makeWorkspace(tmp);
  const store = new R2Shim();
  const oldQs = await oldQuestions();
  const newSet = newQuestionSet();
  try {
    // Live (pre-go-live) deployment.
    let r = runWrangler(stateDir, workerCwd, ["deploy"]);
    assert.equal(r.status, 0, r.stderr);
    const liveBefore = currentDeployment(stateDir);

    // Upload a copy (the new worker with the switch on) — LIVE IS UNCHANGED.
    r = runWrangler(stateDir, workerCwd, ["versions", "upload", "--var", "INTAKE_NEW_SESSION_SET:new"]);
    assert.equal(r.status, 0, r.stderr);
    assert.deepEqual(currentDeployment(stateDir).vars, liveBefore.vars, "uploading a copy does not change the live deployment");
    assert.equal(currentDeployment(stateDir).id, liveBefore.id);
    const copy = versionDeployment(stateDir, r.out.version_id);
    const copyWorker = await loadWorker(copy);
    const copyEnv = makeEnv(copy, new R2Shim()); // a copy tested on its own store
    const copyMint = await mint(copyWorker, copyEnv, { runId: "u47-copy", presentationId: "pres-copy", payload: oldPayload(oldQs) });
    assert.equal(copyMint.status, 201, copyMint.text);
    const copyG = await invoke(copyWorker, copyEnv, "GET", "/api/sessions/" + copyMint.json.token);
    assert.deepEqual(copyG.json.questions, handedNew(newSet), "the copy already behaves like go-live");

    // The live deployment was not touched by the copy test.
    const liveWorker = await loadWorker(liveBefore);
    const liveEnv = makeEnv(liveBefore, store);
    const liveMint = await mint(liveWorker, liveEnv, { runId: "u47-live-old", presentationId: "pres-live-old", payload: oldPayload(oldQs) });
    assert.equal(liveMint.status, 201);
    const liveG = await invoke(liveWorker, liveEnv, "GET", "/api/sessions/" + liveMint.json.token);
    assert.deepEqual(liveG.json.questions, oldQs, "the live worker still mints the old set before the go-live");

    // Go live by promoting the tested copy (one command).
    r = runWrangler(stateDir, workerCwd, ["versions", "deploy", r.out.version_id + "@100%", "-y"]);
    assert.equal(r.status, 0, r.stderr);
    assert.equal(currentDeployment(stateDir).vars.INTAKE_NEW_SESSION_SET, "new");
    let worker = await loadWorker(currentDeployment(stateDir));
    let env = makeEnv(currentDeployment(stateDir), store);
    const promoted = await mint(worker, env, { runId: "u47-promoted", presentationId: "pres-promoted", payload: oldPayload(oldQs) });
    assert.equal(promoted.status, 201);
    assert.deepEqual((await invoke(worker, env, "GET", "/api/sessions/" + promoted.json.token)).json.questions, handedNew(newSet));

    // The other one-command go-back (deploy with the switch old) restores old behaviour.
    r = runWrangler(stateDir, workerCwd, ["deploy", "--var", "INTAKE_NEW_SESSION_SET:old"]);
    assert.equal(r.status, 0, r.stderr);
    assert.equal(currentDeployment(stateDir).vars.INTAKE_NEW_SESSION_SET, "old");
    worker = await loadWorker(currentDeployment(stateDir));
    env = makeEnv(currentDeployment(stateDir), store);
    const backMint = await mint(worker, env, { runId: "u47-back", presentationId: "pres-back", payload: oldPayload(oldQs) });
    assert.equal(backMint.status, 201);
    assert.deepEqual((await invoke(worker, env, "GET", "/api/sessions/" + backMint.json.token)).json.questions, oldQs);
    // the already-promoted new-set session still opens on the rolled-back worker
    const still = await invoke(worker, env, "GET", "/api/sessions/" + promoted.json.token);
    assert.equal(still.status, 200);
    assert.deepEqual(still.json.questions, handedNew(newSet));
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
});

test("U47 failure paths: old mode still refuses a bad payload, new mode does not need the caller's payload, rollback with no history refuses", async () => {
  const tmp = scratchDir("u47-fail");
  const stateDir = path.join(tmp, "state");
  mkdirSync(stateDir, { recursive: true });
  const { workerCwd } = makeWorkspace(tmp);
  const oldQs = await oldQuestions();
  const newSet = newQuestionSet();
  try {
    // rollback with nothing deployed does not pretend to restore anything
    let r = runWrangler(stateDir, workerCwd, ["rollback"]);
    assert.notEqual(r.status, 0);
    assert.match(r.stderr, /no deployment/i);

    r = runWrangler(stateDir, workerCwd, ["deploy"]);
    assert.equal(r.status, 0, r.stderr);
    let dep = currentDeployment(stateDir);
    let worker = await loadWorker(dep);
    let env = makeEnv(dep, new R2Shim());

    // old mode keeps the old worker's refusal of an invalid questions_payload
    let res = await mint(worker, env, { runId: "u47-bad", presentationId: "pres-bad", payload: { question_set: "standard", questions: [] } });
    assert.equal(res.status, 400);
    assert.match(res.text, /questions_payload invalid/);
    res = await mint(worker, env, { runId: "u47-bad2", presentationId: "pres-bad2" });
    assert.equal(res.status, 400);

    // new mode ignores the caller's payload entirely (the new set comes from the worker)
    r = runWrangler(stateDir, workerCwd, ["deploy", "--var", "INTAKE_NEW_SESSION_SET:new"]);
    assert.equal(r.status, 0, r.stderr);
    dep = currentDeployment(stateDir);
    worker = await loadWorker(dep);
    env = makeEnv(dep, new R2Shim());
    res = await mint(worker, env, { runId: "u47-nopayload", presentationId: "pres-nopayload" });
    assert.equal(res.status, 201, res.text);
    const g = await invoke(worker, env, "GET", "/api/sessions/" + res.json.token);
    assert.deepEqual(g.json.questions, handedNew(newSet));
    assert.equal(g.json.questions.length, 51, "handed out minus the M8 time row");
    assert.equal(newSet.questions.length, 52);
    // and an old payload is simply replaced, not merged
    res = await mint(worker, env, { runId: "u47-old2", presentationId: "pres-old2", payload: oldPayload(oldQs) });
    assert.equal(res.status, 201);
    const g2 = await invoke(worker, env, "GET", "/api/sessions/" + res.json.token);
    assert.deepEqual(g2.json.questions, handedNew(newSet));
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
});

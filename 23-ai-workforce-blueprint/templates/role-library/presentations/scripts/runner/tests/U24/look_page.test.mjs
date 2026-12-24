// U24: the look screen end to end on the real page script and the real deployed-r2 worker,
// served by the worker's own /s/<token> route (the page file itself is not changed; the worker
// adds its small look script). No browser, no network beyond loopback, nothing paid.
// Rows: U24-AT70 (b) waiting line then pictures as they land, (c) 3 example looks with the box
// offline and the interview can be finished, (d) a fourth "Show me 3 more" is not offered,
// (e) the price line is on the screen; plus the look routes and their guards.
//   node --test look_page.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { createServer } from "node:http";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { APP, QUESTIONS_JSON, El, loadWorker, until, findIn, findAllIn, hasClass, sleep } from "../U22/page_harness.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const { R2Shim, WorkerHarness, worker, PAYLOAD } = await loadWorker();
const PAGE_HTML = readFileSync(path.join(APP, "pages/index.html"), "utf8");
const sha = (text) => createHash("sha256").update(text).digest("hex");
const BOX = "box-token-u24", ADMIN = "admin-tok";
const PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";
const PRICE = "These samples use about 48 of your picture credits.";
const LABELS = [
  ["Warm Ivory", "Bold Crimson", "Clean Gold"],
  ["Soft Sage", "Sky Paper", "Warm Clay"],
  ["Blush Light", "Cream Teal", "Paper Ink"],
];

const OTHER_BOX = "box-token-other";

function makeEnv() {
  return { STORE: new R2Shim(), INTAKE_ADMIN_TOKEN: ADMIN,
    INTAKE_BOX_TOKENS: JSON.stringify({ "install-test": { sha256: sha(BOX), company_id: "acme" },
      "install-other": sha(OTHER_BOX) }) };
}

async function mint(h, runId, extra = {}) {
  const res = await h.handle("POST", "/api/sessions", { token: ADMIN, body: {
    run_id: runId, box_id: "box1", questions_payload: QUESTIONS_JSON,
    company_id: "acme", installation_id: "install-test", presentation_id: "presentation-test", ...extra } });
  assert.equal(res.status, 201, JSON.stringify(res.body));
  return res.body;
}

/** The worker on loopback with the real page served by its own /s/<token> route. */
async function serve(env) {
  const caller = { url: "" };
  const server = createServer(async (req, res) => {
    const chunks = [];
    for await (const c of req) chunks.push(c);
    const url = new URL(req.url, "http://127.0.0.1");
    const reqHeaders = { ...req.headers };
    if (caller.token && url.pathname === "/__page") {
      // a raw page fetch for a token, used only by bootServed
    }
    const e = { ...env, ASSETS: { fetch: async () => new Response(PAGE_HTML, {
      status: 200, headers: { "content-type": "text/html; charset=utf-8" } }) } };
    const out = await worker.fetch(new Request("http://127.0.0.1" + req.url, {
      method: req.method, headers: reqHeaders, body: chunks.length ? Buffer.concat(chunks) : undefined }), e, {});
    res.writeHead(out.status, Object.fromEntries(out.headers));
    res.end(Buffer.from(await out.arrayBuffer()));
  });
  await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
  caller.url = "http://127.0.0.1:" + server.address().port;
  caller.close = () => new Promise((ok) => {
    try { if (server.closeAllConnections) server.closeAllConnections(); server.close(); if (server.unref) server.unref(); } catch { /* already closed */ }
    ok();
  });
  return caller;
}

async function boxSay(h, token, pathName, body) {
  const res = await h.handle("POST", "/api/sessions/" + token + pathName, { token: BOX, body });
  assert.equal(res.status, 200, pathName + ": " + JSON.stringify(res.body));
  return res.body;
}

async function boxPicture(h, token, set, key) {
  return boxSay(h, token, "/look/picture", { set, key, content_type: "image/png", b64: PNG_B64 });
}

/** Boot the HTML the worker serves for /s/<token>: the page script and the worker's look script. */
async function bootServed(site, token) {
  const res = await fetch(site.url + "/s/" + token);
  assert.equal(res.status, 200);
  const html = await res.text();
  const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
  const stage = new El("div"); stage.setAttribute("id", "stage");
  const app = new El("main"); app.setAttribute("id", "app");
  const intro = new El("div"); intro.className = "intro";
  const exitBtn = new El("button"); exitBtn.setAttribute("id", "exitBtn");
  const body = new El("body");
  app.appendChild(intro); app.appendChild(stage); body.appendChild(app); body.appendChild(exitBtn);
  const known = [stage, app, exitBtn, body];
  const doc = {
    getElementById: (id) => known.find((e) => e.getAttribute("id") === id) || null,
    createElement: (tag) => { const e = new El(tag); known.push(e); return e; },
    body, addEventListener: () => {},
  };
  let blobN = 0;
  const timers = new Set();
  const setT = (fn, ms) => { const id = setTimeout(() => { timers.delete(id); fn(); }, ms); timers.add(id); return id; };
  const clearT = (id) => { timers.delete(id); clearTimeout(id); };
  const sandbox = {
    console, setTimeout: setT, clearTimeout: clearT, URLSearchParams, Blob, AbortController,
    setInterval: () => 0, clearInterval: () => {},
    Date, document: doc, location: { pathname: "/s/" + token, search: "" },
    fetch: (url, o = {}) => fetch(String(url).startsWith("http") ? url : site.url + url, {
      method: o.method || "GET", headers: o.headers || {}, body: o.body }),
    URL: { createObjectURL: (b) => "blob:u24-" + (++blobN) + "-" + (b && b.size), revokeObjectURL: () => {} },
  };
  sandbox.window = sandbox;
  sandbox.window.location = sandbox.location;
  sandbox.window.confirm = () => true;
  sandbox.window.close = () => {};
  sandbox.window.scrollTo = () => {};
  vm.createContext(sandbox);
  for (const code of scripts) vm.runInContext(code, sandbox, { filename: "served-script.js" });
  const promptEl = () => findIn(stage, (e) => e.tagName === "H1" && hasClass(e, "prompt"));
  const primaryBtn = () => findIn(stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary"));
  const optBtn = (text) => findIn(stage, (e) => e.tagName === "BUTTON" && hasClass(e, "opt") && e.textContent.includes(text));
  const txt = () => stage.textContent;
  const isPlan = () => txt().includes("Your plan.");
  const curQ = () => { const pr = promptEl(); if (!pr) return null; return QUESTIONS_JSON.questions.find((x) => x.prompt === pr.innerHTML) || null; };
  const typeInto = (value) => {
    const ta = findIn(stage, (e) => e.tagName === "TEXTAREA") || findIn(stage, (e) => e.tagName === "INPUT");
    if (!ta) throw new Error("no input on screen: " + txt().slice(0, 200));
    ta.value = value; if (typeof ta.oninput === "function") ta.oninput();
    return ta;
  };
  const imgs = () => findAllIn(stage, (e) => e.tagName === "IMG");
  const stop = () => { for (const id of timers) clearTimeout(id); timers.clear(); };
  return { stage, sandbox, promptEl, primaryBtn, optBtn, txt, isPlan, curQ, typeInto, imgs, stop };
}

const STEPS = {
  topic: { type: "A calm home for busy families" },
  audience: { type: "busy parents, 30 to 50" },
  goal: { pick: "Just learn" },
  people_in_pictures: { pick: "No people, just design" },
};

async function walkTo(p, stopId, steps = STEPS) {
  for (let i = 0; i < 60; i++) {
    await until(() => p.curQ() || p.isPlan() || p.sandbox.document.getElementById("sessionStatus"), "a screen");
    if (p.isPlan()) return null;
    const q = p.curQ();
    if (!q) return null;
    if (q.id === stopId) return q;
    const s = steps[q.id] || {};
    if (s.pick) {
      const b = p.optBtn(s.pick);
      assert.ok(b, "option '" + s.pick + "' on " + q.id + ": " + p.txt().slice(0, 300));
      b.click();
    }
    if (s.type) p.typeInto(s.type);
    const btn = p.primaryBtn();
    assert.equal(btn.disabled, false, "no one-tap answer on " + q.id + ": " + p.txt().slice(0, 300));
    btn.click();
    await until(() => p.isPlan() || (p.curQ() && p.curQ() !== q) || p.sandbox.document.getElementById("sessionStatus"), "after " + q.id);
    await sleep(5);
  }
  throw new Error("walk did not reach " + stopId);
}

async function buildIt(p) {
  const go = findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary") && e.textContent.includes("BUILD IT"));
  assert.ok(go, "BUILD IT button: " + p.txt().slice(0, 500));
  go.click();
  try {
    await until(() => p.sandbox.document.getElementById("sessionStatus"), "the done screen");
  } catch (err) {
    throw new Error(err.message + " :: " + p.txt().slice(-400));
  }
}

async function intakeOf(h, minted) {
  const res = await h.handle("GET", "/api/intake?id=" + encodeURIComponent(minted.intake_session_id)
    + "&company_id=acme&installation_id=install-test&presentation_id=presentation-test&run_id="
    + encodeURIComponent(minted.run_id), { token: ADMIN });
  assert.equal(res.status, 200, JSON.stringify(res.body));
  return res.body.intake;
}

const findMore = (p) => findIn(p.stage, (e) => e.tagName === "BUTTON" && e.textContent.includes("Show me 3 more"));

test("AT70(b)(d)(e): a coded link shows the waiting line and the price, then each picture as it lands; more twice, a fourth never offered", async () => {
  const env = makeEnv(), h = new WorkerHarness(worker, env), site = await serve(env);
  let p = null;
  try {
    const minted = await mint(h, "u24-look", { want_confirm_code: true });
    const token = minted.token;
    await boxSay(h, token, "/look", { state: "making", seconds: 30, price_line: PRICE, samples: [] });
    p = await bootServed(site, token);
    // the confirmation code screen first; after the code the look script learns the header from the page's own calls
    await until(() => findIn(p.stage, (e) => e.tagName === "INPUT"), "the code screen");
    const input = findIn(p.stage, (e) => e.tagName === "INPUT");
    input.value = minted.confirm_code;
    findIn(p.stage, (e) => e.tagName === "BUTTON" && e.textContent.includes("Open my interview")).click();
    const onLook = await walkTo(p, "look");
    assert.ok(onLook, "reached the look screen");
    // (b) waiting line, then the pictures
    await until(() => p.txt().includes("Making your 3 samples. About 30 seconds."), "the waiting line");
    // (e) the price line is on the screen
    assert.ok(p.txt().includes(PRICE), p.txt().slice(0, 500));
    assert.equal(p.imgs().length, 0, "no picture before one lands");
    assert.ok(!p.txt().includes("(example)"), "live samples are not examples");
    const landed = [];
    for (let i = 0; i < 3; i++) {
      const key = "abc"[i];
      await boxPicture(h, token, 1, key);
      landed.push({ key, label: LABELS[0][i], set: 1 });
      await boxSay(h, token, "/look", { state: i === 2 ? "ready" : "making", seconds: 30, price_line: PRICE, samples: landed });
      await until(() => p.imgs().length === i + 1, "picture " + key + " lands");
      assert.ok(p.sandbox.document.createElement, "dom");
      const shown = p.stage.textContent;
      assert.ok(shown.includes("Sample " + key.toUpperCase() + " — " + LABELS[0][i]), shown.slice(0, 400));
    }
    await until(() => !p.txt().includes("Making your 3 samples"), "waiting line gone once all 3 landed");
    assert.ok(p.imgs().every((im) => String(im.getAttribute("src")).startsWith("blob:")), "the pictures are real image blobs");
    // the second set: "Show me 3 more" once
    assert.ok(findMore(p), "the button is offered");
    findMore(p).click();
    await until(() => p.txt().includes("Making your 3 samples"), "the waiting line for the next set");
    await until(() => findMore(p) && !findMore(p).disabled, "the button again after the count");
    const set2 = [];
    for (let i = 0; i < 3; i++) {
      await boxPicture(h, token, 2, "abc"[i]);
      set2.push({ key: "abc"[i], label: LABELS[1][i], set: 2 });
      await boxSay(h, token, "/look", { state: i === 2 ? "ready" : "making", seconds: 30, price_line: PRICE, samples: landed.concat(set2) });
      await until(() => p.txt().includes(LABELS[1][i]), "set 2 " + "abc"[i]);
    }
    // the third set: "Show me 3 more" the second time
    assert.ok(findMore(p), "the button is offered twice");
    findMore(p).click();
    await until(() => p.txt().includes("Making your 3 samples"), "waiting line for the third set");
    const set3 = [];
    for (let i = 0; i < 3; i++) {
      await boxPicture(h, token, 3, "abc"[i]);
      set3.push({ key: "abc"[i], label: LABELS[2][i], set: 3 });
      await boxSay(h, token, "/look", { state: i === 2 ? "ready" : "making", seconds: 30, price_line: PRICE, samples: landed.concat(set2, set3) });
      await until(() => p.txt().includes(LABELS[2][i]), "set 3 " + "abc"[i]);
    }
    // (d) after two "Show me 3 more" the button is gone and the line takes its place; a fourth is refused
    await until(() => !findMore(p), "the button is gone after two more sets");
    await until(() => p.txt().includes("Pick the closest one. You can ask for changes after the build."), "the closing line");
    const fourth = await worker.fetch(new Request("https://u24.test/api/sessions/" + token + "/look/more",
      { method: "POST", headers: { "x-confirm-code": minted.confirm_code } }), env, {});
    assert.equal(fourth.status, 409, JSON.stringify(await fourth.json()));
    const state = await h.handle("GET", "/api/sessions/" + token + "/look/state", { token: BOX });
    assert.equal(state.body.want, 9, "never more than 9 pictures");
    assert.equal(state.body.asked, 2);
    // pick Sample B and finish the interview
    p.optBtn("Sample B").click();
    assert.equal(p.primaryBtn().disabled, false);
    p.primaryBtn().click();
    await until(() => p.isPlan(), "the plan screen");
    await buildIt(p);
    const rec = await intakeOf(h, minted);
    assert.equal(rec.answers.look, "b");
    assert.equal(rec.intake.look, "b");
  } finally { if (p) p.stop(); await site.close(); }
});

test("AT70(c): with the box offline the 3 example looks show, marked example, and the interview can be finished", async () => {
  const env = makeEnv(), h = new WorkerHarness(worker, env), site = await serve(env);
  let p = null;
  try {
    const minted = await mint(h, "u24-examples");
    const token = minted.token;
    p = await bootServed(site, token);
    const onLook = await walkTo(p, "look");
    assert.ok(onLook, "reached the look screen");
    await until(() => p.imgs().length === 3, "three example pictures");
    for (let i = 0; i < 3; i++) {
      const im = p.imgs()[i];
      assert.ok(String(im.getAttribute("src")).startsWith("data:image/svg+xml"), "an example look picture");
      assert.ok(p.txt().includes("Sample " + "abc"[i].toUpperCase() + " — " + ["Warm Ivory", "Bold Crimson", "Clean Gold"][i] + " (example)"),
        p.txt().slice(0, 400));
      assert.ok(im.getAttribute("alt").includes("Example look"));
    }
    assert.ok(!p.txt().includes("Making your 3 samples"), "no waiting line with examples");
    assert.ok(!p.txt().includes("picture credits"), "no price line with examples");
    assert.equal(findMore(p), null, "no 'Show me 3 more' with examples");
    // recommended Sample A is already picked; Continue and finish
    assert.equal(p.primaryBtn().disabled, false);
    p.primaryBtn().click();
    await until(() => p.isPlan(), "the plan screen");
    await buildIt(p);
    const rec = await intakeOf(h, minted);
    assert.equal(rec.answers.look, "a");
    assert.equal(rec.intake.look, "a");
  } finally { if (p) p.stop(); await site.close(); }
});

test("the look routes: box auth and scope, the page reads, the 2-more cap, PNG only, confirmation code guards, helpers unchanged", async () => {
  const env = makeEnv(), h = new WorkerHarness(worker, env);
  const minted = await mint(h, "u24-routes", { want_confirm_code: true });
  const token = minted.token;
  const at = "/api/sessions/" + token + "/look";
  const boxCall = (p, body) => h.handle("POST", at + p, { token: BOX, body });
  // helpers are unchanged (U45's contract): no look part is merged into them
  const helpersRes = await worker.fetch(new Request("https://u24.test" + "/api/sessions/" + token + "/helpers",
    { headers: { "x-confirm-code": minted.confirm_code } }), env, {});
  assert.deepEqual([helpersRes.status, await helpersRes.json()], [200, {}]);
  assert.equal((await h.handle("GET", "/api/sessions/" + token + "/helpers")).status, 401, "code session still guards helpers");
  // box auth and scope
  assert.equal((await h.handle("POST", at, { body: { state: "making", seconds: 30 } })).status, 401);
  assert.equal((await h.handle("POST", at, { token: "wrong", body: { state: "making", seconds: 30 } })).status, 401);
  assert.equal((await h.handle("POST", at, { token: OTHER_BOX, body: { state: "making", seconds: 30 } })).status, 403, "a box of another installation");
  env.INTAKE_BOX_TOKENS = JSON.stringify({ "install-test": { sha256: sha("box-acme2"), company_id: "someone-else" } });
  assert.equal((await h.handle("POST", at, { token: "box-acme2", body: { state: "making", seconds: 30 } })).status, 403, "a box of another company");
  env.INTAKE_BOX_TOKENS = JSON.stringify({ "install-test": { sha256: sha(BOX), company_id: "acme" } });
  for (const bad of [{ state: "gone", seconds: 30 }, { state: "making", seconds: 0 }, { state: "making", seconds: 30, price_line: "" },
    { state: "making", seconds: 30, price_line: 5 }, { state: "making", seconds: 30, samples: [{ key: "z", set: 1, label: "x" }] },
    { state: "making", seconds: 30, samples: [{ key: "a", set: 4, label: "x" }] }, { state: "making", seconds: 30, samples: [{ key: "a", set: 1, label: "x" }, { key: "a", set: 1, label: "y" }] }]) {
    assert.equal((await boxCall("", bad)).status, 400, JSON.stringify(bad).slice(0, 90));
  }
  const made = (await boxCall("", { state: "making", seconds: 30, price_line: PRICE, samples: [] })).body;
  assert.deepEqual([made.want, made.show, made.asked], [3, 1, 0]);
  // the page reads: confirmation code guarded
  assert.equal((await h.handle("GET", at)).status, 401);
  assert.equal((await worker.fetch(new Request("https://u24.test" + at, { headers: { "x-confirm-code": "000000" } }), env, {})).status, 401);
  const read = async (p) => {
    const r = await worker.fetch(new Request("https://u24.test" + p, { headers: { "x-confirm-code": minted.confirm_code } }), env, {});
    return { status: r.status, headers: r.headers, bytes: Buffer.from(await r.arrayBuffer()) };
  };
  let view = JSON.parse((await read(at)).bytes.toString());
  assert.deepEqual([view.state, view.want, view.show, view.price_line, view.samples], ["making", 3, 1, PRICE, []]);
  // the box's own read of want/show (no code needed; box auth)
  assert.equal((await h.handle("GET", at + "/state")).status, 401);
  const state0 = await h.handle("GET", at + "/state", { token: BOX });
  assert.deepEqual([state0.body.want, state0.body.show, state0.body.asked], [3, 1, 0]);
  // pictures: PNG only, stored per set/key; the page reads them with the code
  for (const bad of [{ set: 1, key: "a", content_type: "image/jpeg", b64: PNG_B64 }, { set: 1, key: "d", content_type: "image/png", b64: PNG_B64 },
    { set: 1, key: "a", content_type: "image/png", b64: "not base64!!" }, { set: 1, key: "a", content_type: "image/png", b64: Buffer.from("not a png").toString("base64") }]) {
    assert.equal((await h.handle("POST", at + "/picture", { token: BOX, body: bad })).status, 400, JSON.stringify(bad).slice(0, 80));
  }
  await boxPicture(h, token, 1, "a");
  await boxPicture(h, token, 1, "b");
  await boxCall("", { state: "ready", seconds: 30, price_line: PRICE, samples: [{ key: "a", label: "Warm Ivory", set: 1 }, { key: "b", label: "Bold Crimson", set: 1 }] });
  view = JSON.parse((await read(at)).bytes.toString());
  assert.deepEqual(view.samples.map((s) => [s.key, s.label]), [["a", "Warm Ivory"], ["b", "Bold Crimson"]]);
  assert.equal(view.samples[0].picture, "/api/sessions/" + token + "/look/picture?set=1&key=a");
  const pic = await read("/api/sessions/" + token + "/look/picture?set=1&key=a");
  assert.equal(pic.status, 200);
  assert.equal(pic.headers.get("content-type"), "image/png");
  assert.deepEqual(pic.bytes, Buffer.from(PNG_B64, "base64"));
  assert.equal((await h.handle("GET", "/api/sessions/" + token + "/look/picture?set=1&key=a")).status, 401);
  assert.equal((await read("/api/sessions/" + token + "/look/picture?set=1&key=c")).status, 404);
  // "Show me 3 more": twice, then 409; the shown set moves with each tap
  const postMore = async () => {
    const r = await worker.fetch(new Request("https://u24.test" + at + "/more", { method: "POST", headers: { "x-confirm-code": minted.confirm_code } }), env, {});
    return { status: r.status, body: await r.json() };
  };
  assert.equal((await h.handle("POST", at + "/more", { body: {} })).status, 401);
  const m1 = await postMore();
  assert.deepEqual([m1.status, m1.body.want, m1.body.show], [200, 6, 2]);
  view = JSON.parse((await read(at)).bytes.toString());
  assert.deepEqual([view.want, view.show, view.samples], [6, 2, []]);
  const m2 = await postMore();
  assert.deepEqual([m2.status, m2.body.want, m2.body.show], [200, 9, 3]);
  const m3 = await postMore();
  assert.equal(m3.status, 409);
  assert.equal((await boxCall("", { state: "making", seconds: 30, price_line: PRICE, samples: [] })).body.want, 9, "the box cannot reset the count");
  // a look with no record at all reads as the shipped examples
  const minted2 = await mint(h, "u24-routes-2");
  const none = await h.handle("GET", "/api/sessions/" + minted2.token + "/look");
  assert.equal(none.status, 200);
  assert.equal(none.body.state, "examples");
  assert.equal(none.body.examples.length, 3);
  assert.deepEqual(none.body.examples.map((e) => e.key), ["a", "b", "c"]);
  assert.ok(none.body.examples.every((e) => e.picture.startsWith("data:image/svg+xml")));
});

test("/s/<token>: the look script is added only for an open session whose questions include look", async () => {
  const env = makeEnv(), h = new WorkerHarness(worker, env);
  const assets = () => ({ fetch: async () => new Response(PAGE_HTML, { status: 200, headers: { "content-type": "text/html; charset=utf-8" } }) });
  const get = async (tok, e) => { const r = await worker.fetch(new Request("https://u24.test/s/" + tok), e, {}); return { status: r.status, html: await r.text() }; };
  const look = await mint(h, "u24-page-look");
  const withScript = await get(look.token, { ...env, ASSETS: assets() });
  assert.equal(withScript.status, 200);
  assert.ok(withScript.html.includes("data-look-sig") && withScript.html.includes("/look/more"), "look script added");
  assert.ok(withScript.html.indexOf("data-look-sig") < withScript.html.lastIndexOf("</body>"));
  // the same link with ?t= also gets the script
  const q = await worker.fetch(new Request("https://u24.test/?t=" + look.token), { ...env, ASSETS: assets() }, {});
  assert.ok((await q.text()).includes("data-look-sig"));
  // an old-set session (no look question) is served untouched
  const old = await h.handle("POST", "/api/sessions", { token: ADMIN, body: { run_id: "u24-old", box_id: "box1",
    questions_payload: PAYLOAD, company_id: "acme", installation_id: "install-test", presentation_id: "presentation-old" } });
  assert.equal(old.status, 201);
  const plain = await get(old.body.token, { ...env, ASSETS: assets() });
  assert.equal(plain.html, PAGE_HTML, "no script for an old question set");
  // after Submit the progress page is still the progress page (U25), not the interview page
  for (const pair of [["offer_name", "Offer"], ["tone", "Warm"], ["speech_speed_preference", "default"], ["want_sales_checkout", "no"]]) {
    const a = await h.handle("POST", "/api/sessions/" + old.body.token + "/answers", { body: { question_id: pair[0], value: pair[1] } });
    assert.equal(a.status, 200, JSON.stringify(a.body));
  }
  const done = await h.handle("POST", "/api/sessions/" + old.body.token + "/complete", { body: {} });
  assert.equal(done.status, 200, JSON.stringify(done.body));
  const after = await get(old.body.token, { ...env, ASSETS: assets() });
  assert.equal(after.status, 200);
  assert.ok(after.html.includes("Your presentation") && !after.html.includes("data-look-sig"), "progress page after Submit");
});

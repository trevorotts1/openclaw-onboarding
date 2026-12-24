// U25 test driver: runs the real deployed-r2 worker in Node 26 against the
// in-memory R2 shim. One JSON request on stdin ({"ops": [...]}), one JSON
// answer on stdout ({"results": [...]}). No network, no keys, no browser.
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "../../../../../../../..");
const APP = path.join(ROOT, "23-ai-workforce-blueprint/templates/role-library/presentations/intake/interview-app");
const ADMIN = "admin-tok";
const PAYLOAD = {
  question_set: "standard",
  questions: [{ id: "topic", order: 1, prompt: "What is it about?", kind: "text", required: true }],
};

const { R2Shim } = await import(pathToFileURL(path.join(APP, "test/pres024_env.mjs")).href);
const { default: worker } = await import(pathToFileURL(path.join(APP, "deployed-r2/src/index.js")).href);

const store = new R2Shim();
const ctx = {};  // minted tokens, usable in later ops as {{name}}
function subst(value) {
  if (typeof value === "string") return value.replace(/\{\{(\w+)\}\}/g, (m, k) => (k in ctx ? ctx[k] : m));
  if (Array.isArray(value)) return value.map(subst);
  if (value && typeof value === "object") {
    const out = {};
    for (const [k, v] of Object.entries(value)) out[k] = subst(v);
    return out;
  }
  return value;
}
let failPutPrefix = null;
const realPut = store.put.bind(store);
store.put = async (key, value, options) => {
  if (failPutPrefix && String(key).startsWith(failPutPrefix)) {
    failPutPrefix = null;
    throw new Error("fake store is down");
  }
  return realPut(key, value, options);
};
const env = { STORE: store, INTAKE_ADMIN_TOKEN: ADMIN };

async function invoke(op) {
  const headers = {};
  if (op.auth) headers.authorization = "Bearer " + op.auth;
  let body;
  if (op.form !== undefined) {
    headers["content-type"] = "application/x-www-form-urlencoded";
    body = new URLSearchParams(op.form).toString();
  } else if (op.body !== undefined) {
    headers["content-type"] = "application/json";
    body = JSON.stringify(op.body);
  }
  let assetsCalled = false;
  const e = { ...env };
  if (op.useAssets) {
    e.ASSETS = { fetch: async () => { assetsCalled = true; return new Response("INDEX_HTML", { status: 200, headers: { "content-type": "text/html" } }); } };
  }
  const req = new Request("https://u25.test" + op.path, { method: op.method || "GET", headers, body });
  const res = await worker.fetch(req, e, {});
  const text = await res.text();
  let json = null;
  try { json = JSON.parse(text); } catch { json = null; }
  return { status: res.status, text, json, assetsCalled, location: res.headers.get("location") };
}

async function mint(complete) {
  const minted = await invoke({ method: "POST", path: "/api/sessions", auth: ADMIN,
    body: { run_id: "run-u25-test", box_id: "box1", company_id: "acme", installation_id: "install-test",
      presentation_id: "presentation-test", questions_payload: PAYLOAD } });
  if (minted.status !== 201) throw new Error("mint failed: " + minted.text);
  const token = minted.json.token;
  if (!complete) return { token, session_id: minted.json.session_id, status: minted.status };
  const answered = await invoke({ method: "POST", path: "/api/sessions/" + token + "/answers",
    body: { question_id: "topic", value: "My talk" } });
  if (answered.status !== 200) throw new Error("answer failed: " + answered.text);
  const done = await invoke({ method: "POST", path: "/api/sessions/" + token + "/complete", body: {} });
  if (done.status !== 200) throw new Error("complete failed: " + done.text);
  return { token, session_id: minted.json.session_id, status: done.status, session: done.json };
}

async function raceAnswers(op) {
  const outcomes = await Promise.all((op.choices || []).map(async (choice) => {
    const res = await invoke({ method: "POST", path: "/api/decisions/" + op.token + "/answer", body: { choice } });
    return { choice, status: res.status, json: res.json };
  }));
  return outcomes;
}

async function dumpStore(op) {
  const keys = [...store.map.keys()].sort();
  const texts = keys.map((k) => store.map.get(k));
  return { keys, texts };
}

async function run(raw) {
  const op = subst(raw);
  if (op.op === "invoke") return invoke(op);
  if (op.op === "mint_and_complete" || op.op === "mint_open") {
    const out = await mint(op.op === "mint_and_complete");
    ctx[op.as || "mint"] = out.token;
    return out;
  }
  if (op.op === "fail_decision_put_once") { failPutPrefix = "decisions/"; return { armed: true }; }
  if (op.op === "set_box_tokens") { env.INTAKE_BOX_TOKENS = op.value; return { set: true }; }
  if (op.op === "race_answers") return raceAnswers(op);
  if (op.op === "dump_store") return dumpStore(op);
  throw new Error("unknown op: " + op.op);
}

let input = "";
for await (const chunk of process.stdin) input += chunk;
try {
  const request = JSON.parse(input || "{}");
  const results = [];
  for (const op of request.ops || []) results.push(await run(op));
  process.stdout.write(JSON.stringify({ results }));
} catch (err) {
  process.stdout.write(JSON.stringify({ error: String(err && err.stack ? err.stack : err) }));
  process.exitCode = 1;
}

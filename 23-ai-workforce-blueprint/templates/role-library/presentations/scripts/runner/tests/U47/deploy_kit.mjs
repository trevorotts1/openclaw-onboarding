// U47 test kit: copies the worker and its neighbours into a scratch workspace,
// runs the fake Wrangler commands there, and boots whichever deployment is
// active against the shared in-memory R2 store (never the live worker, no
// network). Also serves the snapshot's assets directory the way the Worker's
// ASSETS binding serves ./public or ../pages.
import { cpSync, existsSync, mkdirSync, readFileSync, statSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

export const HERE = path.dirname(fileURLToPath(import.meta.url));
export const ROOT = path.resolve(HERE, "../../../../../../../..");
export const APP = path.join(ROOT, "23-ai-workforce-blueprint/templates/role-library/presentations/intake/interview-app");
export const REAL_APP = path.join(ROOT, "23-ai-workforce-blueprint/department-groups/creative-media/23-ai-workforce-blueprint/templates/role-library/presentations/intake/interview-app");
export const FAKE_WRANGLER = path.join(HERE, "fake_wrangler.mjs");
export const ADMIN = "admin-tok";

let moduleCounter = 0;

/** A scratch copy of the worker tree in the shape its relative imports expect. */
export function makeWorkspace(base) {
  const ws = path.join(base, "workspace");
  const real = path.join(ws, "23-ai-workforce-blueprint/department-groups/creative-media/23-ai-workforce-blueprint/templates/role-library/presentations/intake/interview-app");
  const worker = path.join(real, "deployed-r2");
  mkdirSync(path.join(worker, "src"), { recursive: true });
  mkdirSync(path.join(real, "pages"), { recursive: true });
  mkdirSync(path.join(real, "schema"), { recursive: true });
  for (const f of ["index.js", "lib.js", "authority.js", "tenant.js"]) cpSync(path.join(REAL_APP, "deployed-r2/src", f), path.join(worker, "src", f));
  cpSync(path.join(REAL_APP, "deployed-r2/wrangler.toml"), path.join(worker, "wrangler.toml"));
  for (const f of ["index.html", "questions.json"]) cpSync(path.join(REAL_APP, "pages", f), path.join(real, "pages", f));
  cpSync(path.join(REAL_APP, "schema/intake_fields.js"), path.join(real, "schema/intake_fields.js"));
  const messages = path.join(ROOT, "23-ai-workforce-blueprint/templates/role-library/presentations/scripts/runner/messages.json");
  const messagesDest = path.join(ws, "23-ai-workforce-blueprint/templates/role-library/presentations/scripts/runner/messages.json");
  mkdirSync(path.dirname(messagesDest), { recursive: true });
  cpSync(messages, messagesDest);
  return { ws, workerCwd: worker };
}

export function runWrangler(stateDir, cwd, args) {
  const res = spawnSync(process.execPath, [FAKE_WRANGLER, ...args], {
    cwd, encoding: "utf8", env: { ...process.env, WRANGLER_FAKE_STATE: stateDir },
  });
  let out = null;
  try { out = JSON.parse((res.stdout || "").trim().split("\n").pop()); } catch { out = null; }
  return { status: res.status, out, stderr: res.stderr || "", stdout: res.stdout || "" };
}

export function currentDeployment(stateDir) {
  const current = JSON.parse(readFileSync(path.join(stateDir, "current.json"), "utf8"));
  const dep = JSON.parse(readFileSync(path.join(stateDir, "deployments", current.deployment + ".json"), "utf8"));
  return {
    id: dep.id,
    snapshot: dep.snapshot,
    snapshotDir: path.join(stateDir, "snapshots", dep.snapshot),
    entry: path.join(stateDir, "snapshots", dep.snapshot, dep.main),
    assetsDir: path.join(stateDir, "snapshots", dep.snapshot, dep.assets_directory),
    vars: dep.vars,
    rolledBackFrom: current.rolled_back_from || null,
  };
}

export function deploymentById(stateDir, id) {
  const dep = JSON.parse(readFileSync(path.join(stateDir, "deployments", id + ".json"), "utf8"));
  return {
    id: dep.id,
    snapshot: dep.snapshot,
    snapshotDir: path.join(stateDir, "snapshots", dep.snapshot),
    entry: path.join(stateDir, "snapshots", dep.snapshot, dep.main),
    assetsDir: path.join(stateDir, "snapshots", dep.snapshot, dep.assets_directory),
    vars: dep.vars,
  };
}

export function versionDeployment(stateDir, version_id) {
  const versions = JSON.parse(readFileSync(path.join(stateDir, "versions.json"), "utf8"));
  const v = versions.find((x) => x.version_id === version_id);
  if (!v) throw new Error("unknown version " + version_id);
  return {
    id: version_id,
    snapshot: v.snapshot,
    snapshotDir: path.join(stateDir, "snapshots", v.snapshot),
    entry: path.join(stateDir, "snapshots", v.snapshot, v.main),
    assetsDir: path.join(stateDir, "snapshots", v.snapshot, v.assets_directory),
    vars: v.vars,
  };
}

/** The static-assets binding: serve a real file from the snapshot's assets folder, else index.html. */
export function serveAssets(dir) {
  const html = path.join(dir, "index.html");
  return {
    async fetch(request) {
      const url = new URL(request.url);
      let rel = decodeURIComponent(url.pathname).replace(/^\/+/, "");
      let file = path.join(dir, rel || "index.html");
      if (!file.startsWith(dir + path.sep) || !existsSync(file) || statSync(file).isDirectory()) file = html;
      if (!existsSync(file)) return new Response("not found", { status: 404 });
      const type = file.endsWith(".html") ? "text/html; charset=utf-8" : file.endsWith(".json") ? "application/json" : file.endsWith(".js") ? "text/javascript" : "application/octet-stream";
      return new Response(readFileSync(file), { status: 200, headers: { "content-type": type } });
    },
  };
}

export function makeEnv(deployment, store) {
  return {
    STORE: store,
    INTAKE_ADMIN_TOKEN: ADMIN,
    ASSETS: serveAssets(deployment.assetsDir),
    ...deployment.vars,
  };
}

export async function loadWorker(deployment) {
  const mod = await import(pathToFileURL(deployment.entry).href + "?u47=" + (++moduleCounter));
  return mod.default;
}

export async function invoke(worker, env, method, urlPath, { token = null, body = null, headers = {} } = {}) {
  const h = { ...headers };
  if (token) h.authorization = "Bearer " + token;
  if (body !== null) h["content-type"] = "application/json";
  const req = new Request("https://u47.test" + urlPath, {
    method, headers: h, body: body === null ? undefined : (typeof body === "string" ? body : JSON.stringify(body)),
  });
  const res = await worker.fetch(req, env, {});
  const text = await res.text();
  let json = null;
  try { json = JSON.parse(text); } catch { json = null; }
  return { status: res.status, ok: res.ok, text, json, headers: res.headers };
}

export function oldQuestions() {
  // The old 28-question set exactly as it is minted today: INTAKE_CONTRACT questions.
  return import(pathToFileURL(path.join(ROOT, "23-ai-workforce-blueprint/templates/role-library/presentations/intake/interview-app/schema/intake_fields.js")).href)
    .then((m) => m.INTAKE_CONTRACT.fields.map((f) => ({ ...f.question })));
}

export function newQuestionSet() {
  return JSON.parse(readFileSync(path.join(APP, "pages/questions.json"), "utf8"));
}

export function oldPayload(questions) {
  return { question_set: "standard", questions };
}

export function scratchDir(prefix) {
  mkdirSync(os.tmpdir(), { recursive: true });
  const dir = path.join(os.tmpdir(), prefix + "-" + process.pid + "-" + Date.now() + "-" + Math.floor(Math.random() * 1e6));
  mkdirSync(dir, { recursive: true });
  return dir;
}

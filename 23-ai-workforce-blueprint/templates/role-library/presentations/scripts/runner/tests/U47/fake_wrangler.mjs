// U47 offline fake of the few Wrangler commands the go-live uses, on COPIES
// only. It reads wrangler.toml, snapshots the worker + its static assets into a
// scratch folder and keeps a deployment history, so `deploy`, `versions upload`,
// `versions deploy` and `rollback` can be exercised with no network and no
// Cloudflare account. Same argv as the real CLI:
//   node fake_wrangler.mjs deploy [--var KEY:VALUE ...]
//   node fake_wrangler.mjs versions upload [--var KEY:VALUE ...]
//   node fake_wrangler.mjs versions deploy <version_id>@100% [-y]
//   node fake_wrangler.mjs rollback
// State lives under env WRANGLER_FAKE_STATE.
import { cpSync, existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

export function parseToml(text) {
  const root = {};
  let cur = root;
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    if (line.startsWith("[[") && line.endsWith("]]")) { cur = {}; continue; }
    if (line.startsWith("[") && line.endsWith("]")) { cur = root[line.slice(1, -1).trim()] = {}; continue; }
    const m = /^([A-Za-z0-9_]+)\s*=\s*(.+)$/.exec(line);
    if (!m) continue;
    let v = m[2].trim();
    if (v === "[") continue; // multi-line array of tables, unused here
    if (v === "true") cur[m[1]] = true;
    else if (v === "false") cur[m[1]] = false;
    else if (v.startsWith('"')) cur[m[1]] = JSON.parse(v);
    else cur[m[1]] = v;
  }
  return root;
}

function readJson(file, fallback) {
  return existsSync(file) ? JSON.parse(readFileSync(file, "utf8")) : fallback;
}

function writeJson(file, value) {
  writeFileSync(file, JSON.stringify(value, null, 2) + "\n");
}

function fail(message, code = 1) {
  process.stderr.write("error: " + message + "\n");
  process.exit(code);
}

function parseVarFlags(args) {
  const overrides = {};
  for (let i = 0; i < args.length; i++) {
    let raw = null;
    if (args[i] === "--var") raw = args[++i];
    else if (args[i].startsWith("--var=")) raw = args[i].slice("--var=".length);
    if (raw == null) continue;
    const at = raw.indexOf(":");
    if (at <= 0) fail("--var needs KEY:VALUE");
    overrides[raw.slice(0, at)] = raw.slice(at + 1);
  }
  return overrides;
}

function findRoot(start) {
  let dir = path.resolve(start);
  for (;;) {
    const marker = path.join(dir, "23-ai-workforce-blueprint", "templates", "role-library", "presentations", "scripts", "runner", "messages.json");
    if (existsSync(marker)) return dir;
    const parent = path.dirname(dir);
    if (parent === dir) fail("could not find the worker tree root");
    dir = parent;
  }
}

function snapshotWorker(cwd, snapshotDir) {
  const cfg = parseToml(readFileSync(path.join(cwd, "wrangler.toml"), "utf8"));
  if (!cfg.name || !cfg.main) fail("wrangler.toml needs name and main");
  if (!cfg.assets || !cfg.assets.directory) fail("wrangler.toml needs assets.directory");
  const root = findRoot(cwd);
  const assetsSrc = path.resolve(cwd, cfg.assets.directory);
  if (!existsSync(assetsSrc) || !statSync(assetsSrc).isDirectory()) fail("assets directory does not exist: " + cfg.assets.directory);
  const appDir = path.resolve(cwd, "..");
  const schemaSrc = path.join(appDir, "schema", "intake_fields.js");
  const messagesSrc = path.join(root, "23-ai-workforce-blueprint", "templates", "role-library", "presentations", "scripts", "runner", "messages.json");
  for (const [label, src] of [["assets page", path.join(assetsSrc, "index.html")], ["new question set", path.join(assetsSrc, "questions.json")], ["schema", schemaSrc], ["messages", messagesSrc]]) {
    if (!existsSync(src)) fail(label + " is missing");
  }
  const rel = (p) => path.relative(root, p);
  for (const [src, relDir] of [
    [path.join(cwd, "src"), path.join(rel(cwd), "src")],
    [assetsSrc, rel(assetsSrc)],
    [schemaSrc, rel(schemaSrc)],
    [messagesSrc, rel(messagesSrc)],
  ]) {
    const dest = path.join(snapshotDir, relDir);
    mkdirSync(path.dirname(dest), { recursive: true });
    cpSync(src, dest, { recursive: true });
  }
  cpSync(path.join(cwd, "wrangler.toml"), path.join(snapshotDir, rel(cwd), "wrangler.toml"));
  return {
    worker_name: cfg.name,
    main: path.join(rel(cwd), cfg.main),
    assets_directory: rel(assetsSrc),
    default_vars: cfg.vars || {},
  };
}

function nextNumber(dir) {
  if (!existsSync(dir)) return 1;
  let max = 0;
  for (const name of readdirSync(dir)) {
    const n = Number(name.replace(/\.json$/, "").replace(/^[dv]/, ""));
    if (Number.isInteger(n) && n > max) max = n;
  }
  return max + 1;
}

function deployFromCwd(stateDir, cwd, args) {
  const overrides = parseVarFlags(args);
  const deploymentsDir = path.join(stateDir, "deployments");
  const snapshotsDir = path.join(stateDir, "snapshots");
  mkdirSync(deploymentsDir, { recursive: true });
  mkdirSync(snapshotsDir, { recursive: true });
  const id = nextNumber(deploymentsDir);
  const snapId = "d" + id;
  const snapshotDir = path.join(snapshotsDir, snapId);
  const info = snapshotWorker(cwd, snapshotDir);
  const vars = { ...info.default_vars, ...overrides };
  const deployment = { id, snapshot: snapId, ...info, vars, overrides, command: "deploy", created: new Date().toISOString() };
  writeJson(path.join(deploymentsDir, id + ".json"), deployment);
  writeJson(path.join(stateDir, "current.json"), { deployment: id, snapshot: snapId });
  return deployment;
}

function cmdDeploy(stateDir, cwd, args) {
  const dep = deployFromCwd(stateDir, cwd, args);
  return { ok: true, command: "deploy", deployment: dep.id, snapshot: dep.snapshot, vars: dep.vars };
}

function cmdVersionsUpload(stateDir, cwd, args) {
  const overrides = parseVarFlags(args);
  const snapshotsDir = path.join(stateDir, "snapshots");
  mkdirSync(snapshotsDir, { recursive: true });
  const versionsFile = path.join(stateDir, "versions.json");
  const versions = readJson(versionsFile, []);
  const version_id = "v" + (versions.length + 1);
  const snapId = "v" + (versions.length + 1);
  const snapshotDir = path.join(snapshotsDir, snapId);
  const info = snapshotWorker(cwd, snapshotDir);
  const vars = { ...info.default_vars, ...overrides };
  versions.push({ version_id, snapshot: snapId, vars, ...info });
  writeJson(versionsFile, versions);
  return { ok: true, command: "versions upload", version_id, snapshot: snapId, url: "https://" + version_id + ".presentation-intake.workers.test", vars };
}

function cmdVersionsDeploy(stateDir, args) {
  const spec = args.find((a) => !a.startsWith("-"));
  if (!spec) fail("versions deploy needs <version_id>@<percentage>");
  const version_id = spec.split("@")[0];
  const versions = readJson(path.join(stateDir, "versions.json"), []);
  const found = versions.find((v) => v.version_id === version_id);
  if (!found) fail("unknown version: " + version_id);
  const deploymentsDir = path.join(stateDir, "deployments");
  mkdirSync(deploymentsDir, { recursive: true });
  const id = nextNumber(deploymentsDir);
  writeJson(path.join(deploymentsDir, id + ".json"), {
    id, snapshot: found.snapshot, worker_name: found.worker_name, main: found.main, assets_directory: found.assets_directory,
    default_vars: found.default_vars || {}, vars: found.vars, command: "versions deploy", created: new Date().toISOString(),
  });
  writeJson(path.join(stateDir, "current.json"), { deployment: id, snapshot: found.snapshot });
  return { ok: true, command: "versions deploy", deployment: id, snapshot: found.snapshot, version_id, vars: found.vars };
}

function cmdRollback(stateDir) {
  const current = readJson(path.join(stateDir, "current.json"), null);
  if (!current) fail("no deployment to roll back from");
  const target = Number(current.deployment) - 1;
  const file = path.join(stateDir, "deployments", target + ".json");
  if (target < 1 || !existsSync(file)) fail("no deployment to roll back to");
  const prior = JSON.parse(readFileSync(file, "utf8"));
  writeJson(path.join(stateDir, "current.json"), { deployment: prior.id, snapshot: prior.snapshot, rolled_back_from: current.deployment });
  return { ok: true, command: "rollback", deployment: prior.id, snapshot: prior.snapshot, rolled_back_from: current.deployment, vars: prior.vars };
}

function main() {
  const stateDir = process.env.WRANGLER_FAKE_STATE;
  if (!stateDir) fail("WRANGLER_FAKE_STATE is not set");
  const args = process.argv.slice(2);
  const cmd = args[0];
  const cwd = process.cwd();
  let out;
  if (cmd === "deploy") out = cmdDeploy(stateDir, cwd, args.slice(1));
  else if (cmd === "versions" && args[1] === "upload") out = cmdVersionsUpload(stateDir, cwd, args.slice(2));
  else if (cmd === "versions" && args[1] === "deploy") out = cmdVersionsDeploy(stateDir, args.slice(2));
  else if (cmd === "rollback") out = cmdRollback(stateDir);
  else fail("unknown command: " + args.join(" "));
  process.stdout.write(JSON.stringify(out) + "\n");
}

if (process.argv[1] && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url) main();

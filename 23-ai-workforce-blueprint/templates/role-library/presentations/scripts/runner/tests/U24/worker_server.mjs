// The real deployed-r2 worker on this computer's loopback, over an in-memory R2 store.
// Used by the U24 python bridge tests so the bridge talks to the real worker routes.
//   U24_ADMIN_TOKEN, U24_BOX_TOKEN, U24_COMPANY, U24_INSTALL in the environment.
// Prints one JSON line {"url": "http://127.0.0.1:<port>"} when ready.
import { createServer } from "node:http";
import { createHash } from "node:crypto";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "../../../../../../../..");
const APP = path.join(ROOT, "23-ai-workforce-blueprint/templates/role-library/presentations/intake/interview-app");
const { R2Shim } = await import(pathToFileURL(path.join(APP, "test/pres024_env.mjs")).href);
const { default: worker } = await import(pathToFileURL(path.join(APP, "deployed-r2/src/index.js")).href);

const admin = process.env.U24_ADMIN_TOKEN || "u24-admin";
const box = process.env.U24_BOX_TOKEN || "u24-box";
const company = process.env.U24_COMPANY || "acme";
const install = process.env.U24_INSTALL || "inst-u24";
const env = {
  STORE: new R2Shim(), INTAKE_ADMIN_TOKEN: admin,
  INTAKE_BOX_TOKENS: JSON.stringify({
    [install]: { sha256: createHash("sha256").update(box).digest("hex"), company_id: company } }),
};

const server = createServer(async (req, res) => {
  try {
    const chunks = [];
    for await (const c of req) chunks.push(c);
    const out = await worker.fetch(new Request("http://127.0.0.1" + req.url, {
      method: req.method, headers: req.headers,
      body: chunks.length ? Buffer.concat(chunks) : undefined }), env, {});
    res.writeHead(out.status, Object.fromEntries(out.headers));
    res.end(Buffer.from(await out.arrayBuffer()));
  } catch (err) {
    res.writeHead(500, { "content-type": "application/json" });
    res.end(JSON.stringify({ error: String(err) }));
  }
});
server.listen(0, "127.0.0.1", () => {
  process.stdout.write(JSON.stringify({ url: "http://127.0.0.1:" + server.address().port }) + "\n");
});
process.on("SIGTERM", () => server.close(() => process.exit(0)));

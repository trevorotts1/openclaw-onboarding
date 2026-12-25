// U22: run the real pages/index.html script in a minimal DOM stub against the
// real deployed-r2 worker (in-memory R2 shim). No browser is involved.
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import vm from "node:vm";

export const HERE = path.dirname(fileURLToPath(import.meta.url));
export const ROOT = path.resolve(HERE, "../../../../../../../..");
export const APP = path.join(ROOT, "23-ai-workforce-blueprint/templates/role-library/presentations/intake/interview-app");
export const PAGE_HTML = readFileSync(path.join(APP, "pages/index.html"), "utf8");
export const QUESTIONS_JSON = JSON.parse(readFileSync(path.join(APP, "pages/questions.json"), "utf8"));
export const SCRIPT = PAGE_HTML.match(/<script>([\s\S]*?)<\/script>/)[1];

export const ALL_ELEMENTS = [];

export class El {
  constructor(tag) {
    this.tagName = String(tag || "div").toUpperCase();
    this.children = [];
    this.parent = null;
    this.attributes = {};
    this.className = "";
    this._text = "";
    this._html = "";
    this.style = {};
    this.value = "";
    this.disabled = false;
    ALL_ELEMENTS.push(this);
  }
  get firstChild() { return this.children[0] || null; }
  get lastChild() { return this.children[this.children.length - 1] || null; }
  get previousElementSibling() {
    if (!this.parent) return null;
    const i = this.parent.children.indexOf(this);
    return i > 0 ? this.parent.children[i - 1] : null;
  }
  appendChild(c) { if (c) { c.parent = this; this.children.push(c); } return c; }
  removeChild(c) {
    const i = this.children.indexOf(c);
    if (i >= 0) this.children.splice(i, 1);
    if (c) c.parent = null;
    return c;
  }
  setAttribute(k, v) { this.attributes[k] = String(v); if (k === "class") this.className = String(v); }
  getAttribute(k) { return k in this.attributes ? this.attributes[k] : (k === "class" && this.className ? this.className : null); }
  set textContent(v) { this.children = []; this._text = String(v == null ? "" : v); }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  set innerHTML(v) {
    this.children = [];
    this._html = String(v == null ? "" : v);
    this._text = this._html.replace(/<[^>]*>/g, "");
    const m = this._html.match(/^\s*<(\w+)((?:\s+[\w-]+="[^"]*")*)\s*>/);
    if (m) {
      const child = new El(m[1]);
      const re = /([\w-]+)="([^"]*)"/g;
      let a;
      while ((a = re.exec(m[2])) !== null) child.setAttribute(a[1], a[2]);
      this.appendChild(child);
    }
  }
  get innerHTML() { return this._html; }
  focus() { this._focused = true; }
  click() { if (typeof this.onclick === "function") this.onclick(); }
  addEventListener() {}
  querySelector(sel) { return queryAll(this, sel)[0] || null; }
  querySelectorAll(sel) { return queryAll(this, sel); }
}

function matchesSimple(elm, simple) {
  let s = simple.trim();
  if (!s) return false;
  let notDisabled = false;
  if (s.endsWith(":not(:disabled)")) { notDisabled = true; s = s.slice(0, -":not(:disabled)".length); }
  const attrM = s.match(/\[([\w-]+)=([^\]]+)\]/);
  if (attrM) {
    if (elm.getAttribute(attrM[1]) !== attrM[2].replace(/^"|"$/g, "")) return false;
    s = s.replace(attrM[0], "");
  }
  const parts = s.split(".");
  const tag = parts[0];
  if (tag && elm.tagName !== tag.toUpperCase()) return false;
  for (const cls of parts.slice(1)) {
    if (cls && !String(elm.className || "").split(/\s+/).includes(cls)) return false;
  }
  if (notDisabled && elm.disabled) return false;
  return true;
}
function queryAll(root, sel) {
  const simples = String(sel).split(",");
  const out = [];
  const walk = (n) => {
    for (const c of n.children) {
      if (simples.some((s) => matchesSimple(c, s))) out.push(c);
      walk(c);
    }
  };
  walk(root);
  return out;
}
function* walkAll(root) { for (const c of root.children) { yield c; yield* walkAll(c); } }
export function findIn(root, pred) { for (const e of walkAll(root)) if (pred(e)) return e; return null; }
export const findAllIn = (root, pred) => [...walkAll(root)].filter(pred);
export const hasClass = (e, cls) => String(e.className || "").split(/\s+/).includes(cls);
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export async function until(fn, what, timeoutMs = 8000) {
  const t0 = Date.now();
  for (;;) {
    const v = fn();
    if (v) return v;
    if (Date.now() - t0 > timeoutMs) throw new Error("timeout waiting for: " + what);
    await sleep(10);
  }
}

export async function loadWorker() {
  const envMod = await import(pathToFileURL(path.join(APP, "test/pres024_env.mjs")).href);
  const workerMod = await import(pathToFileURL(path.join(APP, "deployed-r2/src/index.js")).href);
  return { ...envMod, worker: workerMod.default };
}

/** Boot the page. opts: { token, h, helpers, fakeClock }
 *  h = WorkerHarness (session mode); helpers = object served at /helpers or null for 404. */
export function bootPage(opts = {}) {
  ALL_ELEMENTS.length = 0;
  const stage = new El("div"); stage.setAttribute("id", "stage");
  const app = new El("main"); app.setAttribute("id", "app");
  const intro = new El("div"); intro.className = "intro";
  app.appendChild(intro); app.appendChild(stage);
  const exitBtn = new El("button"); exitBtn.setAttribute("id", "exitBtn");
  const body = new El("body");
  const intervals = [];
  const clock = { now: opts.now || Date.parse("2026-12-23T10:00:00Z"), setNow(ms) { clock.now = ms; }, intervals };
  class FakeDate extends Date {
    constructor(...a) { if (a.length === 0) super(clock.now); else super(...a); }
    static now() { return clock.now; }
  }
  const documentStub = {
    getElementById: (id) => ALL_ELEMENTS.find((e) => e.getAttribute("id") === id) || null,
    createElement: (tag) => new El(tag),
    body,
    addEventListener: () => {},
  };
  const calls = [];
  const fetchStub = async (url, o = {}) => {
    const method = o.method || "GET";
    const body = o.body ? JSON.parse(o.body) : null;
    calls.push({ method, url, body });
    if (/\/helpers$/.test(url)) {
      if (opts.helpers) return { ok: true, status: 200, json: async () => opts.helpers };
      return { ok: false, status: 404, json: async () => ({ error: "not found" }), text: async () => "{}" };
    }
    const res = await opts.h.handle(method, url, { body });
    return { ok: res.ok, status: res.status, json: async () => res.body, text: async () => JSON.stringify(res.body) };
  };
  const sandbox = {
    console, setTimeout, clearTimeout, URLSearchParams, Blob, AbortController,
    setInterval: (fn) => { intervals.push(fn); return intervals.length; },
    clearInterval: () => {},
    Date: opts.fakeClock === false ? Date : FakeDate,
    document: documentStub,
    location: { pathname: opts.token ? "/s/" + opts.token : "/", search: "" },
    fetch: opts.token ? fetchStub : async (url) => { calls.push({ method: "GET", url }); throw new Error("no fetch in standalone"); },
  };
  sandbox.window = sandbox;
  sandbox.window.location = sandbox.location;
  sandbox.window.confirm = () => true;
  sandbox.window.close = () => {};
  sandbox.window.scrollTo = () => {};
  sandbox.URL = URL;
  URL.createObjectURL = () => "blob:stub";
  URL.revokeObjectURL = () => {};
  vm.createContext(sandbox);
  vm.runInContext(SCRIPT, sandbox, { filename: "pages-index.html.js" });

  const promptEl = () => findIn(stage, (e) => e.tagName === "H1" && hasClass(e, "prompt"));
  const primaryBtn = () => findIn(stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary") && !e.disabled)
    || findIn(stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary"));
  const optBtn = (text, scope = stage) => findIn(scope, (e) => e.tagName === "BUTTON" && hasClass(e, "opt") && e.textContent.includes(text));
  const optBtns = (scope = stage) => findAllIn(scope, (e) => e.tagName === "BUTTON" && hasClass(e, "opt"));
  const txt = () => stage.textContent;
  const isPlan = () => txt().includes("Your plan.");
  const curQ = () => { const p = promptEl(); if (!p) return null; const q = QUESTIONS_JSON.questions.find((x) => x.prompt === p.innerHTML); return q || null; };
  const typeInto = (value, elm) => {
    const ta = elm || findIn(stage, (e) => e.tagName === "TEXTAREA") || findIn(stage, (e) => e.tagName === "INPUT");
    if (!ta) throw new Error("no input on screen: " + txt().slice(0, 200));
    ta.value = value; if (typeof ta.oninput === "function") ta.oninput();
    return ta;
  };
  return { stage, sandbox, clock, calls, promptEl, primaryBtn, optBtn, optBtns, txt, isPlan, curQ, typeInto };
}

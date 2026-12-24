// U23: drive the real pages/index.html script in a DOM stub against the real
// deployed-r2 worker (in-memory R2), and measure every screen at a phone size
// of 375 x 667 points from the page's own CSS rules. No browser is involved:
// this Mac runs no browser. The layout model reads the <style> block the page
// really ships and lays out the DOM it really builds.
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import vm from "node:vm";

export const PHONE_W = 375;
export const PHONE_H = 667;

export const HERE = path.dirname(fileURLToPath(import.meta.url));
export const ROOT = path.resolve(HERE, "../../../../../../../..");
export const APP = path.join(ROOT, "23-ai-workforce-blueprint/templates/role-library/presentations/intake/interview-app");
export const PAGE_HTML = readFileSync(path.join(APP, "pages/index.html"), "utf8");
export const QUESTIONS_JSON = JSON.parse(readFileSync(path.join(APP, "pages/questions.json"), "utf8"));
export const SCRIPT_OF = (html) => html.match(/<script>([\s\S]*?)<\/script>/)[1];
export const STYLE_OF = (html) => html.match(/<style>([\s\S]*?)<\/style>/)[1];

/* ======================================================================
   A small DOM stub (no browser)
   ====================================================================== */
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
    this.files = null;
    this.onclick = null;
    this.oninput = null;
    this.onchange = null;
    this.onkeydown = null;
    this.focused = false;
    this.clicked = 0;
  }
  get firstChild() { return this.children.find((c) => c instanceof El) || null; }
  get lastChild() { const k = this.children.filter((c) => c instanceof El); return k[k.length - 1] || null; }
  get previousElementSibling() {
    if (!this.parent) return null;
    const sibs = this.parent.children.filter((c) => c instanceof El);
    const i = sibs.indexOf(this);
    return i > 0 ? sibs[i - 1] : null;
  }
  get nextElementSibling() {
    if (!this.parent) return null;
    const sibs = this.parent.children.filter((c) => c instanceof El);
    const i = sibs.indexOf(this);
    return i >= 0 && i < sibs.length - 1 ? sibs[i + 1] : null;
  }
  appendChild(c) { if (c) { if (c instanceof El) c.parent = this; this.children.push(c); } return c; }
  removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); if (c instanceof El) c.parent = null; return c; }
  setAttribute(k, v) { this.attributes[k] = String(v); if (k === "class") this.className = String(v); if (k === "id") this.attributes.id = String(v); }
  getAttribute(k) {
    if (k in this.attributes) return this.attributes[k];
    if (k === "class") return this.className || null;
    if (k === "id") return null;
    return null;
  }
  get classList() {
    const self = this;
    return { contains: (c) => String(self.className || "").split(/\s+/).includes(c) };
  }
  set textContent(v) { this.children = []; this._text = String(v == null ? "" : v); this._html = ""; }
  get textContent() {
    if (this._html) return this._html.replace(/<[^>]*>/g, "");
    return this._text + this.children.map((c) => (c instanceof El ? c.textContent : String(c))).join("");
  }
  set innerHTML(v) {
    this.children = [];
    const s = String(v == null ? "" : v);
    if (!s.includes("<")) { this._html = ""; this._text = s; return; }
    this._html = s;
    this._text = "";
    // Only the simple shapes this page writes: one element, or inline spans/text.
    const parsed = parseSimpleHtml(this._html);
    parsed.forEach((n) => this.appendChild(n));
  }
  get innerHTML() {
    if (this._html) return this._html;
    return this.textContent;
  }
  focus() { this.focused = true; }
  click() {
    if (this.tagName === "INPUT") { this.clicked += 1; return; }
    this.clicked += 1;
    if (typeof this.onclick === "function") this.onclick();
  }
  addEventListener() {}
  querySelector(sel) { return queryAll(this, sel)[0] || null; }
  querySelectorAll(sel) { return queryAll(this, sel); }
}

function setAttrsFromString(e, attrText) {
  const re = /([\w-]+)(?:="([^"]*)")?/g;
  let m;
  while ((m = re.exec(attrText)) !== null) e.setAttribute(m[1], m[2] === undefined ? "" : m[2]);
}

function parseSimpleHtml(html) {
  const out = [];
  const re = /<(\/?)([\w-]+)([^>]*)>|([^<]+)/g;
  const stack = [{ kids: out }];
  let m;
  while ((m = re.exec(html)) !== null) {
    const top = stack[stack.length - 1];
    if (m[4] !== undefined) {
      if (m[4].length) top.kids.push(m[4]);
    } else if (m[1] === "/") {
      if (stack.length > 1) stack.pop();
    } else {
      const tag = m[2];
      const e = new El(tag);
      setAttrsFromString(e, m[3] || "");
      top.kids.push(e);
      if (!/\/\s*$/.test(m[3] || "")) stack.push({ el: e, kids: e.children });
    }
  }
  // Text nodes are folded into the parent element as plain text (children stay El).
  const fold = (kids, owner) => {
    const parts = kids.filter((k) => typeof k === "string");
    if (parts.length) owner._text += parts.join("");
    kids.forEach((k) => { if (k instanceof El) fold(k.children, k); });
  };
  out.forEach((k) => { if (k instanceof El) fold(k.children, k); });
  return out.filter((k) => k instanceof El);
}

function matchesSimple(elm, simple) {
  let s = String(simple).trim();
  if (!s) return false;
  if (s === "*") return true;
  if (s.includes(":")) return false; /* :hover, :focus, :disabled, :not(), ::placeholder */
  const attrs = [];
  s = s.replace(/\[([\w-]+)(?:="([^"]*)")?\]/g, (m, k, v) => { attrs.push([k, v]); return ""; });
  let id = null;
  s = s.replace(/#([\w-]+)/g, (m, k) => { id = k; return ""; });
  const parts = s.split(".");
  const tag = parts[0];
  const classes = parts.slice(1).filter(Boolean);
  if (tag && elm.tagName !== tag.toUpperCase()) return false;
  if (id && elm.getAttribute("id") !== id) return false;
  for (const c of classes) if (!String(elm.className || "").split(/\s+/).includes(c)) return false;
  for (const [k, v] of attrs) {
    const got = elm.getAttribute(k);
    if (v === undefined) { if (got === null) return false; }
    else if (got !== v) return false;
  }
  return true;
}
function matchesSelector(elm, sel) {
  const parts = String(sel).trim().split(/\s+/);
  if (!matchesSimple(elm, parts[parts.length - 1])) return false;
  let cur = elm.parent;
  for (let i = parts.length - 2; i >= 0; i--) {
    let found = false;
    while (cur) {
      if (matchesSimple(cur, parts[i])) { found = true; cur = cur.parent; break; }
      cur = cur.parent;
    }
    if (!found) return false;
  }
  return true;
}
function queryAll(root, selList) {
  const sels = String(selList).split(",").map((s) => s.trim()).filter(Boolean);
  const out = [];
  const walk = (n) => {
    for (const c of n.children) {
      if (!(c instanceof El)) continue;
      if (sels.some((s) => matchesSelector(c, s))) out.push(c);
      walk(c);
    }
  };
  walk(root);
  return out;
}
function* walkEls(root) {
  for (const c of root.children) {
    if (!(c instanceof El)) continue;
    yield c;
    yield* walkEls(c);
  }
}
export function findIn(root, pred) { for (const e of walkEls(root)) if (pred(e)) return e; return null; }
export const findAllIn = (root, pred) => [...walkEls(root)].filter(pred);
export const hasClass = (e, cls) => String(e.className || "").split(/\s+/).includes(cls);
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export async function until(fn, what, timeoutMs = 8000) {
  const t0 = Date.now();
  for (;;) {
    const v = fn();
    if (v) return v;
    if (Date.now() - t0 > timeoutMs) throw new Error("timeout waiting for: " + what);
    await sleep(5);
  }
}

export async function loadWorker() {
  const envMod = await import(pathToFileURL(path.join(APP, "test/pres024_env.mjs")).href);
  const workerMod = await import(pathToFileURL(path.join(APP, "deployed-r2/src/index.js")).href);
  return { ...envMod, worker: workerMod.default };
}

/* ======================================================================
   Boot the page in the stub: real script, real worker, fake /helpers
   ====================================================================== */
export function bootPage(opts = {}) {
  const html = opts.html || PAGE_HTML;
  const script = SCRIPT_OF(html);
  const stage = new El("div"); stage.className = "card"; stage.setAttribute("id", "stage");
  const intro = new El("div"); intro.className = "intro";
  const app = new El("main"); app.setAttribute("id", "app");
  app.appendChild(intro); app.appendChild(stage);
  const header = new El("header"); header.className = "brand";
  const brand = new El("div"); brand.className = "brandmark";
  const glyph = new El("span"); glyph.className = "glyph"; glyph.textContent = "🌿"; brand.appendChild(glyph);
  const wordmark = new El("span"); wordmark.className = "wordmark"; wordmark.textContent = "ZERO HUMAN WORKFORCE"; brand.appendChild(wordmark);
  header.appendChild(brand);
  const exitBtn = new El("button"); exitBtn.className = "exit"; exitBtn.setAttribute("id", "exitBtn"); exitBtn.textContent = "Exit";
  header.appendChild(exitBtn);
  const footer = new El("footer"); footer.className = "privacy"; footer.textContent = "Your answers are private and only used to build your presentation.";
  const body = new El("body");
  body.appendChild(header); body.appendChild(app); body.appendChild(footer);

  const intervals = [];
  const calls = [];
  let focusedEl = null;
  const origFocus = El.prototype.focus;
  El.prototype.focus = function () { focusedEl = this; origFocus.call(this); };

  const documentStub = {
    getElementById: (id) => [...walkEls(body)].find((e) => e.getAttribute("id") === id) || null,
    createElement: (tag) => new El(tag),
    body,
    addEventListener: () => {},
  };
  const fetchStub = async (url, o = {}) => {
    const method = (o.method || "GET").toUpperCase();
    const parsedBody = o.body ? JSON.parse(o.body) : null;
    calls.push({ method, url, body: parsedBody });
    if (/\/helpers$/.test(url)) {
      if (opts.helpers) return { ok: true, status: 200, json: async () => opts.helpers, text: async () => JSON.stringify(opts.helpers) };
      return { ok: false, status: 404, json: async () => ({ error: "not found" }), text: async () => "{}" };
    }
    const res = await opts.h.handle(method, url, { body: parsedBody });
    return { ok: res.ok, status: res.status, json: async () => res.body, text: async () => JSON.stringify(res.body) };
  };
  const fastTimeout = (fn, ms) => setTimeout(fn, ms >= 1000 ? 12 : ms);
  const sandbox = {
    console, clearTimeout, URLSearchParams, Blob, AbortController,
    setTimeout: fastTimeout,
    setInterval: (fn) => { intervals.push(fn); return intervals.length; },
    clearInterval: () => {},
    Date,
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
  vm.runInContext(script, sandbox, { filename: "pages-index.html.js" });

  const promptEl = () => findIn(stage, (e) => e.tagName === "H1" && hasClass(e, "prompt"));
  const primaryBtn = () => findIn(stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary") && !e.disabled)
    || findIn(stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary"));
  const optBtn = (text, scope = stage) => findIn(scope, (e) => e.tagName === "BUTTON" && hasClass(e, "opt") && e.textContent.includes(text));
  const optBtns = (scope = stage) => findAllIn(scope, (e) => e.tagName === "BUTTON" && hasClass(e, "opt"));
  const txt = () => stage.textContent;
  const isPlan = () => !!promptEl() && /Your plan\./.test(txt()) && !!findIn(stage, (e) => hasClass(e, "plan-list"));
  const btnByText = (text) => findIn(stage, (e) => e.tagName === "BUTTON" && e.textContent.trim().includes(text));
  const curQ = () => { const p = promptEl(); if (!p) return null; return QUESTIONS_JSON.questions.find((x) => x.prompt === p.innerHTML) || null; };
  const typeInto = (value, elm) => {
    const ta = elm || findIn(stage, (e) => e.tagName === "TEXTAREA") || findIn(stage, (e) => e.tagName === "INPUT" && e.getAttribute("type") !== "file");
    if (!ta) throw new Error("no input on screen: " + txt().slice(0, 200));
    ta.value = value; if (typeof ta.oninput === "function") ta.oninput();
    return ta;
  };
  return {
    html, styleText: STYLE_OF(html), stage, body, sandbox, calls, intervals,
    promptEl, primaryBtn, optBtn, optBtns, txt, isPlan, curQ, typeInto, btnByText,
    focused: () => focusedEl,
    document: documentStub,
  };
}

/* ======================================================================
   The CSS reader and the 375 x 667 layout model
   ====================================================================== */
function stripComments(css) { return css.replace(/\/\*[\s\S]*?\*\//g, ""); }
function parseCss(css) {
  let s = stripComments(css);
  s = s.replace(/@keyframes[^{]+\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}/g, "");
  s = s.replace(/@media[^{]+\{([^{}]*\{[^{}]*\})*\}/g, "");
  const rules = [];
  const rootVars = {};
  const re = /([^{}]+)\{([^{}]*)\}/g;
  let m;
  while ((m = re.exec(s)) !== null) {
    const sels = m[1].split(",").map((x) => x.trim()).filter(Boolean);
    const decls = {};
    m[2].split(";").forEach((d) => {
      const i = d.indexOf(":");
      if (i < 0) return;
      const k = d.slice(0, i).trim().toLowerCase();
      const v = d.slice(i + 1).replace(/!important/gi, "").trim();
      if (k) decls[k] = v;
    });
    for (const sel of sels) {
      if (sel === ":root") { Object.assign(rootVars, decls); continue; }
      rules.push({ sel, decls, order: rules.length });
    }
  }
  return { rules, rootVars };
}

function makeStyleEngine(css) {
  const { rules, rootVars } = parseCss(css);
  const resolveVars = (v) => {
    let out = String(v);
    for (let i = 0; i < 4 && out.includes("var("); i++) {
      out = out.replace(/var\((--[\w-]+)(?:,\s*([^)]+))?\)/g, (m, name, fb) => rootVars[name] !== undefined ? rootVars[name] : (fb || m));
    }
    return out;
  };
  const styleFor = (el) => {
    const merged = {};
    for (const r of rules) {
      if (matchesSelector(el, r.sel)) Object.assign(merged, r.decls);
    }
    const out = {};
    for (const k of Object.keys(merged)) out[k] = resolveVars(merged[k]);
    return out;
  };
  return { styleFor, rootVars, resolveVars };
}

export function num(v, fallback = 0) {
  if (v === undefined || v === null) return fallback;
  const m = String(v).match(/-?[\d.]+/);
  return m ? parseFloat(m[0]) : fallback;
}
export function boxValues(v) {
  if (!v) return [0, 0, 0, 0];
  const p = String(v).trim().split(/\s+/).map((x) => num(x, 0));
  if (p.length === 1) return [p[0], p[0], p[0], p[0]];
  if (p.length === 2) return [p[0], p[1], p[0], p[1]];
  if (p.length === 3) return [p[0], p[1], p[2], p[1]];
  return [p[0], p[1], p[2], p[3]];
}
export function measure(text, size, bold) {
  let w = 0;
  for (const ch of String(text)) {
    if (ch === " ") w += 0.28 * size;
    else if ("iljtfrI.,:;'|!".includes(ch)) w += 0.34 * size;
    else if ("mwMW".includes(ch)) w += 0.84 * size;
    else if (ch >= "A" && ch <= "Z") w += (bold ? 0.68 : 0.63) * size;
    else w += (bold ? 0.60 : 0.56) * size;
  }
  return w;
}
function colorOf(v, fallback) {
  if (!v) return fallback;
  const s = String(v);
  if (s.includes("gradient")) {
    if (s.includes("200,16,78") || s.includes("200, 16, 78")) return "#FBEEF3";
    if (s.includes("201,162,75") || s.includes("201, 162, 75")) return "#F6F0E3";
    if (s.includes("180,134,11")) return "#E9D9B0";
    return "#FFFFFF";
  }
  if (/^#[0-9a-f]{3,8}$/i.test(s) || /^rgb/i.test(s)) return s;
  if (s === "transparent" || s === "none") return null;
  return fallback;
}

/** Lay out an element tree at width 375 (phone). Returns buttons, boxes, draw ops. */
export function layoutPhone(doc, cssText, W = PHONE_W, H = PHONE_H) {
  const eng = makeStyleEngine(cssText);
  const ops = [];
  const buttons = [];
  const boxes = [];

  const textTransform = (s, st) => (st["text-transform"] === "uppercase" ? s.toUpperCase() : s);

  function wrapTokens(tokens, maxW, lineH) {
    const lines = [];
    let cur = [], curW = 0, curH = lineH;
    const push = () => { if (cur.length) { lines.push({ items: cur, h: curH }); cur = []; curW = 0; curH = lineH; } };
    for (const tok of tokens) {
      if (tok.kind === "space") { if (cur.length) { curW += tok.w; cur.push(tok); } continue; }
      if (tok.kind === "newline") { push(); continue; }
      const w = tok.w;
      if (cur.length && curW + w > maxW) push();
      cur.push(tok); curW += w; curH = Math.max(curH, tok.h || lineH);
    }
    push();
    return lines;
  }

  function layoutInline(el, st, x, y, availW) {
    const items = [];
    const kids = el.children.filter((c) => c instanceof El);
    const baseSize = num(st["font-size"], 13);
    const baseBold = num(st["font-weight"], 400) >= 600;
    const baseColor = colorOf(st.color, "#231F20");
    const addText = (text, cst, isPill) => {
      const s = textTransform(text, cst || st);
      if (!isPill) {
        const size = num((cst || st)["font-size"], baseSize);
        const bold = num((cst || st)["font-weight"], baseBold ? 700 : 400) >= 600;
        const color = colorOf((cst || st).color, baseColor);
        const toks = s.split(/(\s+)/).filter((t) => t.length);
        for (const t of toks) {
          if (/^\s+$/.test(t)) { items.push({ kind: "space", w: measure(" ", size, bold) }); continue; }
          items.push({ kind: "text", text: t, w: measure(t, size, bold), size, bold, color, h: size * 1.25 });
        }
      } else {
        const size = num((cst || st)["font-size"], 10.5);
        const bold = true;
        const padV = boxValues((cst || st).padding)[0];
        const padH = boxValues((cst || st).padding)[1];
        const pillH = size * 1.25 + padV * 2;
        items.push({ kind: "pill", text: s, w: measure(s, size, bold) + padH * 2, h: pillH, size, bold,
          color: colorOf((cst || st).color, "#FFFFFF"), fill: colorOf((cst || st)["background-color"] || (cst || st).background, "#C8104E") });
      }
    };
    if (!kids.length) addText(el.textContent, null, false);
    else {
      const seq = el._html ? [] : el.children;
      // Walk direct children in order; text is held on the parent (folded), so prepend it.
      if (st["text-transform"] !== "uppercase" || true) {
        const parentTxt = el._text || "";
        if (parentTxt) addText(parentTxt, null, false);
      }
      for (const c of seq) {
        if (!(c instanceof El)) continue;
        const cst = eng.styleFor(c);
        if (cst.display === "none") continue;
        if (hasClass(c, "rec-tag")) addText(c.textContent, cst, true);
        else addText(c.textContent, cst, false);
        const after = c._textAfter || "";
        if (after) addText(after, null, false);
      }
      // The page folds trailing text into _text in creation order; for the few
      // inline lines it builds, the child text order is enough for layout.
    }
    const lines = wrapTokens(items, availW, baseSize * 1.3);
    let yy = y;
    const cx = x;
    for (const line of lines) {
      let xx = cx;
      for (const it of line.items) {
        if (it.kind === "space") { xx += it.w; continue; }
        if (it.kind === "pill") {
          ops.push({ type: "rect", x: xx, y: yy, w: it.w, h: it.h, fill: it.fill, stroke: null, r: it.h / 2 });
          ops.push({ type: "text", x: xx + (it.w - measure(it.text, it.size, true)) / 2, y: yy + (it.h - it.size * 1.15) / 2, text: it.text, size: it.size, bold: true, color: it.color });
          xx += it.w;
        } else if (it.kind === "text") {
          ops.push({ type: "text", x: xx, y: yy + (line.h - it.size * 1.15) / 2, text: it.text, size: it.size, bold: it.bold, color: it.color });
          xx += it.w;
        }
      }
      yy += line.h;
    }
    return { height: yy - y, lines: lines.length };
  }

  function textBlockHeight(text, st, availW) {
    const size = num(st["font-size"], 13);
    const bold = num(st["font-weight"], 400) >= 600;
    const lhRaw = st["line-height"];
    const lh = lhRaw && !String(lhRaw).includes("px") ? size * num(lhRaw, 1.3) : num(lhRaw, size * 1.3);
    const toks = textTransform(text, st).split(/(\s+)/).filter((t) => t.length).map((t) => (/^\s+$/.test(t) ? { kind: "space", w: measure(" ", size, bold) } : { kind: "text", text: t, w: measure(t, size, bold), size, bold, h: size * 1.2 }));
    const lines = wrapTokens(toks, availW, lh);
    return { height: lines.length * lh, lines: lines.length, lh };
  }

  function emitTextBlock(text, st, x, y, availW) {
    const size = num(st["font-size"], 13);
    const bold = num(st["font-weight"], 400) >= 600;
    const color = colorOf(st.color, "#231F20");
    const lhRaw = st["line-height"];
    const lh = lhRaw && !String(lhRaw).includes("px") ? size * num(lhRaw, 1.3) : num(lhRaw, size * 1.3);
    const toks = textTransform(text, st).split(/(\s+)/).filter((t) => t.length).map((t) => (/^\s+$/.test(t) ? { kind: "space", w: measure(" ", size, bold) } : { kind: "text", text: t, w: measure(t, size, bold), size, bold, h: size * 1.2 }));
    const lines = wrapTokens(toks, availW, lh);
    let yy = y;
    for (const line of lines) {
      let xx = x;
      let full = "";
      for (const it of line.items) {
        if (it.kind === "space") { xx += it.w; full += " "; continue; }
        full += it.text; xx += it.w;
      }
      ops.push({ type: "text", x, y: yy + (line.h - size * 1.15) / 2, text: full, size, bold, color });
      yy += line.h;
    }
    return yy - y;
  }

  function layoutElement(el, availX, availY, availW) {
    const st = eng.styleFor(el);
    if (st.display === "none") return { x: availX, y: availY, w: 0, h: 0 };
    const tag = el.tagName;
    const isButton = tag === "BUTTON";
    const pad = boxValues(st.padding);
    const mar = boxValues(st.margin);
    const bw = st.border && st.border !== "none" ? num(st.border) : (st["border-width"] ? num(st["border-width"]) : 0);
    const radius = num(st["border-radius"], 0);
    const bg = colorOf(st["background-color"] || st.background, null);
    const borderC = colorOf(st["border-color"], "#E7DFD4");
    const disp = st.display || "block";

    // Width
    let w;
    if (st.width && String(st.width).endsWith("%")) w = availW * num(st.width) / 100;
    else if (st.width && String(st.width).trim() !== "auto") w = num(st.width);
    else if (disp === "inline-block" || disp === "inline" || st.margin && /auto/.test(st.margin)) w = Math.min(availW, measure(el.textContent, num(st["font-size"], 13), num(st["font-weight"], 400) >= 600) + pad[1] + pad[3] + bw * 2);
    else w = availW;
    if (st["max-width"]) w = Math.min(w, num(st["max-width"]));
    if (st["min-width"]) w = Math.max(w, num(st["min-width"]));
    let x = availX + mar[3];
    if (st.margin && /auto/.test(st.margin)) x = Math.max(0, (W - w) / 2);
    let y = availY + mar[0];

    const innerX = x + bw + pad[3];
    const innerW = w - pad[1] - pad[3] - bw * 2;
    const hasLooseInnerText = !!el._html && (el._html.replace(/<[^>]*>/g, "").trim() !== el.children.filter((c) => c instanceof El).map((c) => c.textContent).join("").trim());
    if (hasLooseInnerText && !isButton) {
      // innerHTML with markup and loose text (the plan prompt): draw as one text block
      const h = emitTextBlock(el.textContent, st, innerX, y + pad[0] + bw, innerW);
      return { x, y, w, h: h + pad[0] + pad[2] + bw * 2 };
    }

    // Leaf elements with fixed form heights
    if (tag === "TEXTAREA" || tag === "INPUT") {
      let h;
      if (st.height) h = num(st.height);
      else h = 20 + pad[0] + pad[2] + bw * 2;
      boxes.push({ tag, cls: el.className, x, y, w, h });
      if (el.className === "file-input") return { x, y, w: 0, h: 0 };
      ops.push({ type: "rect", x, y, w, h, fill: "#FFFFFF", stroke: borderC, r: radius || 12 });
      if (el.value) {
        const valTxt = String(el.value).split("\n")[0].slice(0, 80);
        const vs = 15;
        let vv = valTxt;
        while (vv.length > 4 && measure(vv, vs, false) > innerW) vv = vv.slice(0, -2);
        ops.push({ type: "text", x: innerX, y: y + pad[0] + bw, text: vv, size: vs, bold: false, color: "#231F20" });
      }
      return { x, y, w, h };
    }

    // Flex row
    const rowFlex = disp === "flex" && !/column/.test(st["flex-direction"] || "") && tag !== "BODY" && tag !== "MAIN" && !hasClass(el, "opts");
    if (rowFlex) {
      const gap = num(st["gap"], 0);
      const kids = el.children.filter((c) => c instanceof El && eng.styleFor(c).display !== "none");
      const isProgress = hasClass(el, "progress-head");
      const isTools = hasClass(el, "row") && hasClass(el, "tools");
      const withBack = hasClass(el, "primary-row") && hasClass(el, "with-back");
      const isBrandHeader = tag === "HEADER";
      let h = 0;
      if (isBrandHeader) {
        // brandmark (glyph + wordmark) on the left, exit on the right
        let yy = y + pad[0] + bw;
        const innerX2 = innerX;
        const glyph = el.querySelector(".glyph");
        const wm = el.querySelector(".wordmark");
        const gst = glyph ? eng.styleFor(glyph) : {};
        let xcur = innerX2;
        if (glyph) {
          const gw = num(gst.width, 24), gh = num(gst.height, 24);
          ops.push({ type: "rect", x: xcur, y: yy, w: gw, h: gh, fill: null, stroke: colorOf(gst["border-color"], "#C9A24B"), r: gw / 2 });
          xcur += gw + 8;
        }
        if (wm) {
          const ws = num(eng.styleFor(wm)["font-size"], 12);
          ops.push({ type: "text", x: xcur, y: yy + (24 - ws * 1.15) / 2, text: wm.textContent, size: ws, bold: true, color: "#231F20" });
          xcur += measure(wm.textContent, ws, true);
        }
        const exit = el.children.find((c) => c instanceof El && c.tagName === "BUTTON");
        if (exit) {
          const est = eng.styleFor(exit);
          const ep = boxValues(est.padding);
          const es = num(est["font-size"], 12);
          const ew = measure(exit.textContent, es, true) + ep[1] + ep[3] + 2;
          const eh = Math.max(num(est["min-height"], 0), es * 1.1 + ep[0] + ep[2] + 2);
          const ex = innerX + innerW - ew;
          const ey = yy + (24 - eh) / 2;
          ops.push({ type: "rect", x: ex, y: ey, w: ew, h: eh, fill: null, stroke: "#EDE6DC", r: eh / 2 });
          ops.push({ type: "text", x: ex + ep[1], y: ey + (eh - es * 1.15) / 2, text: exit.textContent, size: es, bold: true, color: "#6E6558" });
          buttons.push({ el: exit, text: exit.textContent, x: ex, y: ey, w: ew, h: eh, disabled: !!exit.disabled });
          h = Math.max(24, eh);
        }
        const total = pad[0] + pad[2] + bw * 2 + h;
        return { x, y, w, h: total };
      }
      if (isProgress) {
        const first = kids[0], second = kids[1];
        const hh = 16;
        if (first) {
          const fs = num(eng.styleFor(first)["font-size"], 12);
          ops.push({ type: "text", x: innerX, y: y + pad[0], text: first.textContent.toUpperCase(), size: fs, bold: true, color: "#231F20" });
        }
        if (second) {
          const ss = num(eng.styleFor(second)["font-size"], 12);
          const tw = measure(second.textContent, ss, false);
          ops.push({ type: "text", x: innerX + innerW - tw, y: y + pad[0], text: second.textContent, size: ss, bold: false, color: "#6E6558" });
        }
        return { x, y, w, h: pad[0] + hh + pad[2] + bw * 2 };
      }
      // generic row: tools / primary rows / rows with buttons
      const items = kids.map((c) => ({ c, st: eng.styleFor(c) }));
      const gapTotal = gap * Math.max(0, items.length - 1);
      let fixedSum = 0, flexCount = 0;
      for (const it of items) {
        const flex = String(it.st.flex || "").trim();
        if (/^1(\s|$)/.test(flex)) flexCount += 1;
        else fixedSum += num(it.st.width, 0);
      }
      if (withBack) { fixedSum = 76; flexCount = 1; }
      const eachFlex = flexCount ? (innerW - gapTotal - fixedSum) / flexCount : 0;
      let xx = innerX;
      let maxH = 0;
      let idx = 0;
      for (const it of items) {
        const flex = String(it.st.flex || "").trim();
        let cw;
        if (isTools) cw = (innerW - gapTotal) / items.length;
        else if (/^1(\s|$)/.test(flex)) cw = eachFlex;
        else if (hasClass(it.c, "primary") && items.length === 1) cw = innerW;
        else if (withBack && !hasClass(it.c, "primary")) cw = 76;
        else cw = num(it.st.width, eachFlex || innerW);
        const r = layoutElement(it.c, xx, y + pad[0] + bw, cw);
        maxH = Math.max(maxH, r.h);
        xx += cw + gap;
        idx++;
      }
      return { x, y, w, h: pad[0] + maxH + pad[2] + bw * 2 };
    }

    // Grid two columns (.opts.two)
    if (disp === "grid") {
      const gap = num(st["gap"], 6);
      const kids = el.children.filter((c) => c instanceof El && eng.styleFor(c).display !== "none");
      const colW = (innerW - gap) / 2;
      let yy = y + pad[0] + bw;
      let i = 0;
      while (i < kids.length) {
        const pair = kids.slice(i, i + 2);
        const rs = pair.map((c, j) => layoutElement(c, innerX + j * (colW + gap), yy, colW));
        const rh = Math.max(...rs.map((r) => r.h));
        yy += rh + gap;
        i += 2;
      }
      return { x, y, w, h: (yy - gap) - y + pad[2] + bw };
    }

    // Stack containers (block / flex column)
    const stackKids = el.children.filter((c) => c instanceof El && eng.styleFor(c).display !== "none");
    const gap = disp === "flex" ? num(st["gap"], 0) : 0;

    if (isButton) {
      const fs = num(st["font-size"], 14);
      const bold = num(st["font-weight"], 400) >= 600;
      const lhRaw = st["line-height"];
      const lh = lhRaw && !String(lhRaw).includes("px") ? fs * num(lhRaw, 1.25) : num(lhRaw, fs * 1.25);
      const txt = el.textContent.replace(/\s+/g, " ").trim();
      const toks = txt.split(/(\s+)/).filter((t) => t.length).map((t) => (/^\s+$/.test(t) ? { kind: "space", w: measure(" ", fs, bold) } : { kind: "text", text: t, w: measure(t, fs, bold), size: fs, bold, h: fs * 1.2 }));
      const lines = wrapTokens(toks, innerW, lh);
      const hh = Math.max(num(st["min-height"], 0), num(st.height, 0), lines.length * lh + pad[0] + pad[2] + bw * 2);
      const fill = colorOf(st["background-color"] || st.background, "#FFFFFF") || "#FFFFFF";
      const isPrimary = hasClass(el, "primary");
      const stroke = isPrimary ? null : borderC;
      ops.push({ type: "rect", x, y, w, h: hh, fill, stroke, r: Math.min(radius || 12, hh / 2) });
      let yy = y + pad[0] + bw;
      for (const line of lines) {
        let full = "";
        let tw = 0;
        for (const it of line.items) { if (it.kind === "space") { full += " "; tw += it.w; } else { full += it.text; tw += it.w; } }
        let tx = x + pad[3] + bw;
        if (isPrimary || (hasClass(el, "tool") || hasClass(el, "ghost")) && /justify-content:\s*center/.test(el.style || "")) tx = x + (w - tw) / 2;
        else if (hasClass(el, "tool") || hasClass(el, "ghost")) tx = x + (w - tw) / 2;
        ops.push({ type: "text", x: tx, y: yy + (lh - fs * 1.15) / 2, text: full, size: fs, bold, color: colorOf(st.color, isPrimary ? "#FFFFFF" : "#231F20") });
        yy += lh;
      }
      buttons.push({ el, text: txt, x, y, w, h: hh, disabled: !!el.disabled });
      return { x, y, w, h: hh };
    }

    // Inline run blocks: the Recommended line and a plan row hold spans on one line.
    if (hasClass(el, "rec") || hasClass(el, "plan-row")) {
      const h = layoutInline(el, st, innerX, y + pad[0] + bw, innerW).height;
      return { x, y, w, h: h + pad[0] + pad[2] + bw * 2 };
    }

    if (!stackKids.length) {
      // leaf text element
      if (hasClass(el, "seg")) {
        const fill = el.className.includes("done") ? "#C9A24B" : el.className.includes("active") ? "#C8104E" : "#E7DFD4";
        ops.push({ type: "rect", x: innerX, y: y + pad[0], w: innerW, h: 6, fill, stroke: null, r: 3 });
        return { x, y, w, h: num(st.height, 6) };
      }
      const fixedH = st.height ? num(st.height) : null;
      if (fixedH) return { x, y, w, h: fixedH };
      const h = emitTextBlock(el.textContent, st, innerX, y + pad[0] + bw, innerW);
      return { x, y, w, h: h + pad[0] + pad[2] + bw * 2 };
    }

    // containers with children
    const isCard = hasClass(el, "card");
    let bgFill = bg;
    if (isCard) bgFill = "#FFFFFF";
    let yy = y;
    let hh = 0;
    const childrenOut = [];
    if (stackKids.length) {
      // background box measured first: layout children to know height, then draw bg behind (ops order handled by renderer: draw rects before text? we'll push rect before children text via placeholder)
      const mark = ops.length;
      let innerY = y + pad[0] + bw;
      let cursorY = innerY;
      // For main/body: padding top only
      let first = true;
      const styledKids = stackKids.map((c) => ({ c, st: eng.styleFor(c) }));
      for (let ki = 0; ki < styledKids.length; ki++) {
        const it = styledKids[ki];
        const child = it.c;
        const cm = boxValues(it.st.margin || "");
        cursorY += cm[0];
        const r = layoutElement(child, innerX, cursorY, innerW);
        childrenOut.push({ el: child, r });
        if (process.env.U23_DEBUG) boxes.push({ tag: child.tagName, cls: String(child.className), parent: String(el.className || el.tagName), x: r.x, y: r.y, w: r.w, h: r.h, m: cm.join("/") });
        cursorY += r.h + cm[2];
        if (disp === "flex" && gap && ki < styledKids.length - 1) cursorY += gap;
      }
      hh = cursorY - y + pad[2] + bw + (st["border-bottom"] ? num(st["border-bottom"]) : 0);
      // Draw this container's own box behind children ops
      if (bgFill || (bw && borderC)) {
        ops.splice(mark, 0, { type: "rect", x, y, w, h: hh, fill: bgFill, stroke: bw ? borderC : null, r: radius });
      }
    }
    return { x, y, w, h: hh };
  }

  // Body: header, main, footer stacked
  const bodyStyle = eng.styleFor(doc.body);
  let cursorY = 0;
  const topKids = doc.body.children.filter((c) => c instanceof El && eng.styleFor(c).display !== "none");
  for (const c of topKids) {
    const r = layoutElement(c, 0, cursorY, W);
    cursorY += r.h;
  }
  return { buttons, boxes, ops, contentHeight: cursorY };
}

/** Check one laid-out screen. Returns a list of fault strings (empty = good). */
export function layoutFaults(layout, W = PHONE_W, H = PHONE_H) {
  const faults = [];
  for (const b of layout.buttons) {
    const label = (b.text || "(no text)").replace(/\s+/g, " ").trim().slice(0, 40);
    if (b.x < -0.6 || b.x + b.w > W + 0.6) faults.push("button-too-wide: " + label + " at x=" + b.x.toFixed(1) + " w=" + b.w.toFixed(1));
    if (b.y < -0.6 || b.y + b.h > H + 0.6) faults.push("button-below-fold: " + label + " bottom=" + (b.y + b.h).toFixed(1) + " > " + H);
  }
  for (const bx of layout.boxes) {
    if (bx.x + bx.w > W + 0.6) faults.push("box-wider-than-screen: " + bx.tag + "." + bx.cls);
  }
  return faults;
}

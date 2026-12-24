// U47: boot the interview page the worker serves for /s/<token> in a minimal
// DOM stub (the same El from tests/U22) and drive it against the real worker
// of a deployment snapshot. No browser, no network.
import vm from "node:vm";
import { El, findAllIn, findIn, hasClass, until, sleep } from "../U22/page_harness.mjs";

export function scriptsOf(html) {
  return [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
}

/**
 * Boot the HTML returned for /s/<token> as the page for that token.
 * callApi(method, path, options) -> { status, text } against the worker.
 */
export function bootServedPage(html, token, callApi) {
  // Track this page's elements so getElementById sees elements the page creates later.
  const created = [];
  class TrackedEl extends El {
    constructor(tag) { super(tag); created.push(this); }
  }
  const stage = new TrackedEl("div"); stage.setAttribute("id", "stage");
  const app = new TrackedEl("main"); app.setAttribute("id", "app");
  const intro = new TrackedEl("div"); intro.className = "intro";
  app.appendChild(intro); app.appendChild(stage);
  const exitBtn = new TrackedEl("button"); exitBtn.setAttribute("id", "exitBtn");
  const body = new TrackedEl("body");
  let stopped = false;
  const timers = new Set();
  const intervals = [];
  const setT = (fn, ms) => {
    const id = setTimeout(() => { timers.delete(id); if (!stopped) fn(); }, ms);
    timers.add(id); return id;
  };
  const clearT = (id) => { timers.delete(id); clearTimeout(id); };
  const documentStub = {
    getElementById: (id) => created.find((e) => e.getAttribute("id") === id) || null,
    createElement: (tag) => new TrackedEl(tag),
    body,
    addEventListener: () => {},
  };
  async function pageFetch(url, opts = {}) {
    const method = opts.method || "GET";
    const headers = opts.headers || {};
    let parsed = null;
    if (opts.body) { try { parsed = JSON.parse(opts.body); } catch { parsed = opts.body; } }
    const res = await callApi(method, String(url), { headers, body: parsed });
    return {
      ok: res.status >= 200 && res.status < 300,
      status: res.status,
      json: async () => { try { return JSON.parse(res.text); } catch { return {}; } },
      text: async () => res.text,
    };
  }
  const sandbox = {
    console, setTimeout: setT, clearTimeout: clearT, URLSearchParams, Blob, AbortController,
    setInterval: (fn) => { intervals.push(fn); return intervals.length; }, clearInterval: () => {},
    Date, document: documentStub, location: { pathname: "/s/" + token, search: "" },
    fetch: pageFetch,
    URL: { createObjectURL: () => "blob:u47", revokeObjectURL: () => {} },
  };
  sandbox.window = sandbox;
  sandbox.window.location = sandbox.location;
  sandbox.window.confirm = () => true;
  sandbox.window.close = () => {};
  sandbox.window.scrollTo = () => {};
  vm.createContext(sandbox);
  for (const code of scriptsOf(html)) vm.runInContext(code, sandbox, { filename: "served-page-script.js" });

  const promptEl = () => findIn(stage, (e) => e.tagName === "H1" && hasClass(e, "prompt"));
  const primaryBtn = () => findIn(stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary") && !e.disabled)
    || findIn(stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary"));
  const optBtn = (text) => findIn(stage, (e) => e.tagName === "BUTTON" && hasClass(e, "opt") && e.textContent.includes(text));
  const txt = () => stage.textContent;
  const isPlan = () => txt().includes("Your plan.");
  const statusEl = () => documentStub.getElementById("sessionStatus");
  const errEl = () => findIn(stage, (e) => hasClass(e, "err"));
  const curQ = (questions) => { const pr = promptEl(); return pr ? (questions.find((q) => q.prompt === pr.innerHTML) || null) : null; };
  const typeInto = (value) => {
    const input = findIn(stage, (e) => e.tagName === "TEXTAREA") || findIn(stage, (e) => e.tagName === "INPUT");
    if (!input) throw new Error("no words box on screen: " + txt().slice(0, 200));
    input.value = value;
    if (typeof input.oninput === "function") input.oninput();
    return input;
  };
  const stop = () => { stopped = true; for (const id of timers) clearTimeout(id); timers.clear(); };
  return { stage, sandbox, promptEl, primaryBtn, optBtn, txt, isPlan, statusEl, errEl, curQ, typeInto, stop, intervals };
}

export const NEW_SIMPLE_STEPS = {
  topic: { type: "Why bees matter" },
  audience: { type: "garden club" },
  goal: { pick: "Just learn" },
  people_in_pictures: { pick: "No people, just design" },
};

/** Walk the new-set interview from the first question to BUILD IT and the done screen. */
export async function walkNewToSubmitted(p, questions, steps = NEW_SIMPLE_STEPS) {
  const seen = [];
  for (let i = 0; i < 90; i++) {
    await until(() => p.isPlan() || p.promptEl() || p.statusEl() || p.errEl(), "a new-set screen", 10000);
    if (p.errEl()) throw new Error("page error: " + p.errEl().textContent);
    if (p.statusEl()) return { seen, status: p.statusEl().textContent };
    if (p.isPlan()) {
      const go = findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary") && e.textContent.includes("BUILD IT"));
      if (!go) throw new Error("no BUILD IT button: " + p.txt().slice(0, 300));
      if (go.disabled) throw new Error("BUILD IT is disabled: " + p.txt().slice(0, 600));
      go.click();
      await until(() => p.statusEl() || p.errEl(), "the done screen", 12000);
      if (p.errEl()) throw new Error("page error: " + p.errEl().textContent);
      return { seen, status: p.statusEl().textContent };
    }
    const q = p.curQ(questions);
    if (!q) throw new Error("unrecognised new-set prompt: " + p.promptEl().innerHTML);
    seen.push(q.id);
    const s = steps[q.id] || {};
    if (s.pick) {
      const b = p.optBtn(s.pick);
      if (!b) throw new Error("option '" + s.pick + "' missing on " + q.id + ": " + p.txt().slice(0, 400));
      b.click();
    }
    if (s.type !== undefined) p.typeInto(s.type);
    const btn = p.primaryBtn();
    if (!btn || btn.disabled) throw new Error("primary is disabled on " + q.id + ": " + p.txt().slice(0, 500));
    btn.click();
    await until(() => p.isPlan() || p.statusEl() || p.errEl() || (p.promptEl() && p.curQ(questions) && p.curQ(questions).id !== q.id), "advance past " + q.id, 10000);
  }
  throw new Error("new-set walk did not finish; saw " + seen.join(","));
}

export const OLD_PLAN = {
  presentation_type: { pick: "From scratch" },
  duration_min: { text: "45" },
  offer_name: { text: "The Momentum Method" },
  named_methodology: { text: "The Three-Move Pipeline System" },
  transformation_promise: { text: "stuck and overwhelmed to clear, confident, closing" },
  time_to_result: { text: "8 weeks" },
  audience: { text: "women entrepreneurs, 35-55" },
  cta_action: { text: "book a call" },
  brand_primary: { noLogo: true },
  image_links: { skip: true },
  tone: { text: "Inspirational" },
  final_price: { text: "$497" },
  speech_speed_preference: { pick: "Default pace" },
  want_sales_checkout: { pick: "Yes, build the sales page" },
  want_vsl_page: { pick: "No thank you" },
  vsl_page_declined_reason: { text: "we have no hosted video yet" },
  want_email_sequences: { pick: "No thank you" },
  email_sequences_declined_reason: { text: "we send our own" },
  want_motion_graphics: { pick: "No thank you" },
  motion_graphics_declined_reason: { text: "still slides are fine" },
  run_mode: { skip: true },
  ollama_plan: { skip: true },
  deepseek_variant: { skip: true },
  openrouter_model: { skip: true },
  client_notes: { skip: true },
};

/** Walk an old-set session on the old page flow (the new page keeps it) to Submit. */
export async function walkOldToSubmitted(p, questions, plan = OLD_PLAN) {
  const seen = [];
  for (let i = 0; i < 90; i++) {
    await until(() => p.promptEl() || p.statusEl() || p.errEl(), "an old-set screen", 10000);
    if (p.errEl()) throw new Error("page error: " + p.errEl().textContent);
    if (p.statusEl()) return { seen, status: p.statusEl().textContent };
    const pr = p.promptEl();
    if (pr.innerHTML.includes("ready to")) {
      const go = p.primaryBtn();
      if (!go) throw new Error("no Submit button");
      go.click();
      await until(() => p.statusEl() || p.errEl(), "old done screen", 12000);
      if (p.errEl()) throw new Error("page error: " + p.errEl().textContent);
      return { seen, status: p.statusEl().textContent };
    }
    const q = questions.find((x) => x.prompt === pr.innerHTML);
    if (!q) throw new Error("unrecognised old-set prompt: " + pr.innerHTML);
    seen.push(q.id);
    const s = plan[q.id];
    if (!s) throw new Error("no old-set plan for " + q.id);
    if (s.skip) {
      const skip = findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "ghost"));
      if (!skip) throw new Error("no Skip button on " + q.id);
      skip.click();
    } else if (s.noLogo) {
      const noLogo = findIn(p.stage, (e) => e.tagName === "BUTTON" && e.textContent.includes("No logo on file"));
      if (!noLogo) throw new Error("no 'No logo on file' button on " + q.id);
      noLogo.click(); p.primaryBtn().click();
    } else if (s.pick) {
      const b = p.optBtn(s.pick);
      if (!b) throw new Error("option '" + s.pick + "' missing on old " + q.id + ": " + p.txt().slice(0, 400));
      b.click(); p.primaryBtn().click();
    } else if (s.text !== undefined) {
      p.typeInto(s.text); p.primaryBtn().click();
    } else {
      throw new Error("bad old-set step for " + q.id);
    }
    await until(() => p.statusEl() || p.errEl() || !p.promptEl() || p.promptEl().innerHTML !== pr.innerHTML, "advance old " + q.id, 10000);
  }
  throw new Error("old-set walk did not finish; saw " + seen.join(","));
}

export { findAllIn, findIn, hasClass, until, sleep };

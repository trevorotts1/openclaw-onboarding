// Run one saved chooser script in a small fake browser with no network, for F43's Node tests.
// Usage: node run_chooser.js <chooser.html> <input.json>
"use strict";
const fs = require("fs");
const vm = require("vm");
const nodeCrypto = require("crypto");

function scriptBody(html) {
  const m = /^\s*<script\b[^>]*>([\s\S]*?)<\/script>\s*$/i.exec(html);
  return m ? m[1] : html;
}

function main() {
  const scriptPath = process.argv[2];
  const inputPath = process.argv[3];
  const input = JSON.parse(fs.readFileSync(inputPath, "utf8"));
  const code = scriptBody(fs.readFileSync(scriptPath, "utf8"));

  const store = new Map();
  const seeded = input.storage || {};
  Object.keys(seeded).forEach((key) => {
    if (typeof seeded[key] === "string") store.set(String(key), seeded[key]);
  });

  const disabled = { getItem() { throw new Error("storage disabled"); }, setItem() { throw new Error("storage disabled"); },
                     removeItem() { throw new Error("storage disabled"); } };
  const localStorage = input.storage_disabled ? disabled : {
    getItem(key) { key = String(key); return store.has(key) ? store.get(key) : null; },
    setItem(key, value) { store.set(String(key), String(value)); },
    removeItem(key) { store.delete(String(key)); },
    key(i) { return Array.from(store.keys())[i] || null; },
    get length() { return store.size; },
  };

  const network = [];
  function trap(name) {
    return function () { network.push(name); throw new Error("outside call blocked: " + name); };
  }

  const fixed = Date.parse(input.now || "2027-01-05T15:00:00Z");
  const RealDate = Date;
  function FakeDate(...args) {
    if (!(this instanceof FakeDate)) return new RealDate(fixed).toString();
    if (args.length === 0) return new RealDate(fixed);
    return new RealDate(...args);
  }
  FakeDate.prototype = RealDate.prototype;
  FakeDate.now = () => fixed;
  FakeDate.parse = RealDate.parse;
  FakeDate.UTC = RealDate.UTC;

  const navCalls = { replace: [], assign: [] };
  let navigatedTo = null;
  const location = {
    href: input.href,
    replace(url) { navCalls.replace.push(String(url)); navigatedTo = String(url); },
    assign(url) { navCalls.assign.push(String(url)); navigatedTo = String(url); },
  };
  const attributes = {};
  const style = {};
  const document = {
    documentElement: {
      style,
      setAttribute(key, value) { attributes[String(key)] = String(value); },
    },
  };
  const navigator = { userAgent: input.user_agent || "", sendBeacon: trap("sendBeacon") };
  const timers = [];
  const windowObj = { location, document, navigator };
  const sandbox = {
    window: windowObj,
    location,
    document,
    navigator,
    Date: FakeDate,
    setTimeout(fn, ms) { timers.push({ fn, ms }); return timers.length; },
    fetch: trap("fetch"),
    XMLHttpRequest: trap("XMLHttpRequest"),
    WebSocket: trap("WebSocket"),
    EventSource: trap("EventSource"),
  };
  if (input.crypto_disabled) {
    sandbox.crypto = undefined;
  } else {
    sandbox.crypto = nodeCrypto.webcrypto;
  }
  if (input.storage_getter_throws) {
    Object.defineProperty(sandbox, "localStorage", {
      configurable: true,
      get() { throw new Error("storage access disabled"); },
    });
  } else {
    sandbox.localStorage = localStorage;
    windowObj.localStorage = localStorage;
  }

  vm.createContext(sandbox);
  let thrown = null;
  try {
    vm.runInContext(code, sandbox, { filename: scriptPath });
  } catch (err) {
    thrown = String((err && err.stack) || err);
  }
  if (input.flush_timer) {
    timers.forEach((timer) => { try { timer.fn(); } catch (e) {} });
  }
  const result = (windowObj && windowObj.__ufaChooser) || null;
  const storageAfter = {};
  store.forEach((value, key) => { storageAfter[key] = value; });
  process.stdout.write(JSON.stringify({
    result,
    navigated_to: navigatedTo,
    replace_calls: navCalls.replace,
    assign_calls: navCalls.assign,
    timers: timers.map((timer) => timer.ms),
    visibility: typeof style.visibility === "string" ? style.visibility : null,
    attributes,
    storage: storageAfter,
    network_calls: network,
    thrown,
  }));
}

main();

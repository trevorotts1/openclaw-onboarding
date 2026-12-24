/*
 * Runs the real motion.js on a small stand-in page and prints one JSON object:
 * check name to true or false. Used by test_motion.py. No browser.
 *
 * Usage: node page_stub.js <path-to-motion.js>
 *
 * The stand-in is strict: reading a name of the window or the document that is
 * not in the lists below throws, so a script that reaches for the network, a
 * timer or a library cannot finish a scenario.
 */
"use strict";

const fs = require("fs");
const vm = require("vm");

const CODE = fs.readFileSync(process.argv[2], "utf8");
const STICKY = '[data-block="sticky-phone-button"]:not([data-appears="from_start"])';
const SCREEN = 844;

function strict(name, object) {
  const guard = (key) => {
    if (!(key in object)) throw new Error("the script used " + name + "." + String(key));
  };
  return new Proxy(object, {
    get: (t, key) => { guard(key); return t[key]; },
    has: (t, key) => key in t,
  });
}

class El {
  constructor(attrs, parent) {
    this.attrs = attrs;
    this.parentElement = parent;
    this.names = new Set();
    const names = this.names;
    this.classList = {
      add: (n) => { names.add(n); },
      remove: (n) => { names.delete(n); },
      toggle: (n, on) => { if (on) names.add(n); else names.delete(n); },
    };
  }
  getAttribute(key) { return key in this.attrs ? this.attrs[key] : null; }
  matches(selector) {
    if (selector === "[data-section]") return "data-section" in this.attrs;
    if (selector === "[data-sl-motion]") return "data-sl-motion" in this.attrs;
    if (selector === STICKY) {
      return this.attrs["data-block"] === "sticky-phone-button" &&
        this.attrs["data-appears"] !== "from_start";
    }
    throw new Error("page_stub: unknown selector " + selector);
  }
  closest(selector) {
    for (let el = this; el; el = el.parentElement) if (el.matches(selector)) return el;
    return null;
  }
  get waits() { return this.names.has("sl-motion-wait"); }
  get classes() { return [...this.names].sort().join(" "); }
}

/* One page: an opening section, a second with a nested one, a third, a phone button. */
function openPage(options) {
  const o = Object.assign({ level: "soft", observer: true, readyState: "loading", button: {} }, options);
  const page = { observers: [], listeners: [], sticky: null };
  const body = new El({}, null);
  const all = [];
  const put = (attrs, parent) => { const el = new El(attrs, parent || body); all.push(el); return el; };
  page.hero = put({ "data-section": "1" });
  page.pain = put({ "data-section": "2" });
  page.nested = put({ "data-section": "2A" }, page.pain);
  page.close = put({ "data-section": "3" });
  if (o.button) {
    page.sticky = put(Object.assign(
      { "data-section": "sticky", "data-block": "sticky-phone-button" }, o.button));
  }
  put(o.level === null ? {} : { "data-sl-motion": o.level });

  class Observer {
    constructor(callback) { this.callback = callback; this.watched = new Set(); page.observers.push(this); }
    observe(el) { this.watched.add(el); }
    unobserve(el) { this.watched.delete(el); }
  }
  /* Browsers report every change of a watched element, several in one batch at times. */
  page.sees = (...changes) => page.observers.forEach((observer) => {
    const entries = changes.filter(([el]) => observer.watched.has(el))
      .map(([el, on]) => ({ target: el, isIntersecting: on }));
    if (entries.length) observer.callback(entries);
  });

  const listen = (at) => (type, call, how) => page.listeners.push(
    { at, type, call, capture: how === true || !!(how && how.capture) });
  const documentStub = {
    readyState: o.readyState,
    addEventListener: listen("document"),
    querySelector: (s) => all.find((el) => el.matches(s)) || null,
    querySelectorAll: (s) => all.filter((el) => el.matches(s)),
  };
  const windowStub = { innerHeight: SCREEN, scrollY: 0, addEventListener: listen("window") };
  if (o.observer) windowStub.IntersectionObserver = Observer;
  windowStub.slMotion = undefined;

  /* An event sent from the document reaches window listeners that capture, or when it bubbles. */
  page.send = (type, from, bubbles) => page.listeners.slice().forEach((l) => {
    if (l.type === type && (l.at === from || (l.at === "window" && (l.capture || bubbles)))) l.call({ type });
  });
  page.scrollTo = (y) => { windowStub.scrollY = y; page.send("scroll", "document", true); };
  page.run = () => vm.runInNewContext(CODE, {
    window: strict("window", windowStub), document: strict("document", documentStub),
  });
  page.untouched = () => all.every((el) => el.names.size === 0) && page.observers.length === 0;
  page.scrollListeners = () => page.listeners.filter((l) => l.type === "scroll").length;
  page.startedOnce = () => page.observers.length === 1 && page.scrollListeners() === 1;
  page.run();
  return page;
}

const hydration = (page) => page.send("hydrationDone", "document", false);
const ready = (page) => page.send("load", "window", false);
const started = (options) => { const page = openPage(options); hydration(page); return page; };

const checks = {
  "start: nothing is touched before an event": () => openPage().untouched(),
  "start: hydrationDone alone": () => started().startedOnce(),
  "start: hydrationDone sent from the window": () => {
    const page = openPage(); page.send("hydrationDone", "window", false); return page.startedOnce();
  },
  "start: page ready alone": () => { const page = openPage(); ready(page); return page.startedOnce(); },
  "start: hydrationDone, then page ready": () => {
    const page = started(); ready(page); return page.startedOnce();
  },
  "start: page ready, then hydrationDone twice": () => {
    const page = openPage(); ready(page); hydration(page); hydration(page); return page.startedOnce();
  },
  "start: the page was ready before the script ran": () => {
    const page = openPage({ readyState: "complete" });
    const once = page.startedOnce(); hydration(page); return once && page.startedOnce();
  },
  "start: the kit is on the page twice": () => {
    const page = openPage(); page.run(); hydration(page); ready(page); return page.startedOnce();
  },

  "sections: what is on screen at the start is never hidden": () => {
    const page = started();
    const before = !page.hero.waits && !page.pain.waits;
    page.sees([page.hero, true], [page.pain, false], [page.close, false]);
    return before && !page.hero.waits && page.pain.waits && page.close.waits;
  },
  "sections: a waiting section comes in once and stays": () => {
    const page = started();
    page.sees([page.pain, false]); page.sees([page.pain, true]);
    const shown = !page.pain.waits;
    page.sees([page.pain, false]);
    return shown && !page.pain.waits && !page.observers[0].watched.has(page.pain);
  },
  "sections: one that came and went in one batch stays shown": () => {
    const page = started();
    page.sees([page.pain, false]); page.sees([page.pain, true], [page.pain, false]);
    return !page.pain.waits;
  },
  "sections: a section inside a section does not move by itself": () =>
    started().nested.classes === "",
  "sections: the level is the art direction's": () =>
    started({ level: "soft" }).pain.classes === "sl-motion-soft" &&
    started({ level: "lively" }).pain.classes === "sl-motion-lively",
  "sections: level none, an unknown level or no level moves nothing": () =>
    ["none", "wild", "soft lively", "", null].every((level) => {
      const page = started({ level });
      return page.observers.length === 0 &&
        [page.hero, page.pain, page.close].every((el) => el.classes === "");
    }),
  "sections: a browser without the observer keeps every word": () => {
    const page = started({ observer: false });
    return [page.hero, page.pain, page.close].every((el) => el.classes === "");
  },

  "button: appears after the first screen, at every level": () =>
    ["none", "soft", "lively"].every((level) => {
      const page = started({ level });
      const held = [page.sticky.waits];
      [SCREEN - 1, SCREEN, 5000, 0].forEach((y) => { page.scrollTo(y); held.push(page.sticky.waits); });
      return held.join() === "true,true,false,false,true";
    }),
  "button: moves only at a level that moves": () =>
    started({ level: "none" }).sticky.classes === "sl-motion-wait" &&
    started({ level: "lively" }).sticky.classes === "sl-motion-lively sl-motion-wait",
  "button: the section watch leaves it alone": () => {
    const page = started(); return !page.observers[0].watched.has(page.sticky);
  },
  "button: planned from the start, it is never held back": () => {
    const page = started({ button: { "data-appears": "from_start" } });
    page.sees([page.sticky, true]);
    return !page.sticky.waits && page.scrollListeners() === 0;
  },
  "button: a page without one": () => {
    const page = started({ button: null }); return page.observers.length === 1 && page.scrollListeners() === 0;
  },
};

const results = {};
Object.keys(checks).forEach((name) => {
  try { results[name] = checks[name]() === true; } catch (err) { results[name] = String(err); }
});
console.log(JSON.stringify(results));

"""The popup's delivery, run for real in Node with both page scripts: the visitor's entries reach the owner's own
Convert and Flow form, and the popup says "sent" only after that form reported a contact it has taken.

The stand-in form speaks the two messages Convert and Flow's own form page was read to use on 24 December 2026:
it says "iframeLoaded", takes "query-params", and posts "set-sticky-contacts" once a contact is taken.

The second class does it on the whole built page in a real browser; it needs Playwright and UFA_HEADLESS_SHELL.

Run: python3 -m unittest discover -s shared-utils/signature_launch/design/tests -p 'test_native_form_delivery.py'
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DESIGN = Path(__file__).resolve().parents[1]
SHELL = os.environ.get("UFA_HEADLESS_SHELL")

HARNESS = r"""
const fs = require("fs"), HOST = "https://api.leadconnectorhq.com", posted = [], events = {}, heard = [], removed = [];
const ENTRIES = { first_name: "Ada", last_name: "Example", email: "ada@example.com", phone: "+15555550100" };
function el(attrs) {
  return Object.assign({ hidden: false, style: {}, on: {}, attrs: {}, addEventListener(n, f) { this.on[n] = f; },
    getAttribute(n) { return n in this.attrs ? this.attrs[n] : null; }, setAttribute(n, v) { this.attrs[n] = v; },
    querySelectorAll() { return []; }, querySelector() { return null; }, focus() {} }, attrs);
}
const inputs = {}, frames = [];
for (const name in ENTRIES) inputs[name] = el({ value: ENTRIES[name] });
const button = el({}), parts = [el({}), button];
const form = el({
  querySelector(s) {
    if (s === "iframe") return frames[0] || null;
    const named = s.match(/^input\[name='(\w+)'\]$/);
    return named ? inputs[named[1]] : button;
  },
  querySelectorAll(s) { return s.startsWith(".sl-field") ? parts : []; }, appendChild(f) { frames.push(f); },
});
const overlay = el({ id: "sl-interest-overlay", attrs: { "data-form-id": "FORM1" }, querySelector: () => form });
const ids = { "sl-interest-overlay": overlay, "sl-interest-form": form };
for (const name of ["error", "pending", "verified"]) ids["sl-interest-" + name] = el({ hidden: true });
const trigger = el({ attrs: { "data-sl-popup-open": "sl-interest" } });
global.CustomEvent = function (type, init) { this.type = type; this.detail = init.detail; };
global.document = { referrer: "", getElementById: (id) => ids[id], addEventListener(n, f) { (events[n] = events[n] || []).push(f); },
  dispatchEvent(e) { (events[e.type] || []).forEach((f) => f(e)); }, querySelector: () => overlay, querySelectorAll: () => [trigger],
  createElement: () => el({ contentWindow: { postMessage: (data, to) => posted.push([data, to]) } }) };
global.window = { location: { search: "?visit_ref=v-1", href: "https://www.example.com/solo?visit_ref=v-1" },
  addEventListener(n, f) { heard.push(f); } };
for (const file of process.argv.slice(1)) (0, eval)(fs.readFileSync(file, "utf8"));
const state = () => overlay.getAttribute("data-state"), send = () => form.on.submit({ preventDefault() {} });
const say = (data, source, origin) => heard.forEach((f) => f({ data, source: source || frames[0].contentWindow, origin: origin || HOST }));
send(); send();
const out = { frames: frames.length, src: frames[0] && frames[0].src, afterPress: state(), hidden: parts.every((p) => p.style.display === "none") };
if (frames[0]) {
  say(["iframeLoaded"], {}); say(["iframeLoaded"], null, "https://evil.example"); out.toStrangers = posted.length;
  say(["iframeLoaded"]); out.posted = posted;
  say(["set-sticky-contacts", "_ud", "{}"], {}); out.afterStranger = state();
  say(["set-sticky-contacts", "_ud", "{}", "LOCATION1", "contact-1"]); out.afterTaken = state();
}
console.log(JSON.stringify(out));
"""


OPEN_HARNESS = r"""
const fs = require("fs"), HOST = "https://api.leadconnectorhq.com", posted = [], events = {}, heard = [], opened = [];
function el(attrs) {
  return Object.assign({ hidden: false, style: {}, listeners: {}, attrs: {}, addEventListener(n, f) {
      (this.listeners[n] = this.listeners[n] || []).push(f);
    }, getAttribute(n) { return n in this.attrs ? this.attrs[n] : null; }, setAttribute(n, v) { this.attrs[n] = v; },
    querySelectorAll() { return []; }, querySelector() { return null; }, focus() {} }, attrs);
}
const frames = [], button = el({}), parts = [el({}), button];
const form = el({
  querySelector(s) { return s === "iframe" ? frames[0] || null : button; },
  querySelectorAll(s) { return s.startsWith(".sl-field") ? parts : []; }, appendChild(f) { frames.push(f); },
});
const overlay = el({ id: "sl-interest-overlay", attrs: { "data-form-id": "FORM1" }, querySelector: () => form });
overlay.hidden = true;
const ids = { "sl-interest-overlay": overlay, "sl-interest-form": form };
for (const name of ["error", "pending", "verified"]) ids["sl-interest-" + name] = el({ hidden: true });
const trigger = el({ attrs: { "data-sl-popup-open": "sl-interest" } });
global.CustomEvent = function (type, init) { this.type = type; this.detail = init.detail; };
global.document = { referrer: "", getElementById: (id) => ids[id], addEventListener(n, f) { (events[n] = events[n] || []).push(f); },
  dispatchEvent(e) { (events[e.type] || []).forEach((f) => f(e)); }, querySelector: () => overlay, querySelectorAll: () => [trigger],
  createElement: () => el({ contentWindow: { postMessage: (data, to) => posted.push([data, to]) } }) };
global.window = { location: { search: "?visit_ref=v-1", href: "https://www.example.com/solo?visit_ref=v-1" },
  addEventListener(n, f) { heard.push(f); } };
for (const file of process.argv.slice(1)) (0, eval)(fs.readFileSync(file, "utf8"));
(trigger.listeners.click || []).forEach((f) => f({ target: trigger }));
(trigger.listeners.click || []).forEach((f) => f({ target: trigger }));
opened.push(frames.length);
const say = (data, source, origin) => heard.forEach((f) => f({ data, source: source || frames[0].contentWindow, origin: origin || HOST }));
say(["iframeLoaded"], null, "https://evil.example");
const strangers = posted.length;
say(["iframeLoaded"]);
const out = { opened: opened[0], frames: frames.length, src: frames[0] && frames[0].src, state: overlay.getAttribute("data-state"),
  hidden: parts.every((p) => p.style.display === "none"), strangers, posted };
say(["set-sticky-contacts", "_ud", "{}", "LOCATION1", "contact-1"]);
out.afterTaken = overlay.getAttribute("data-state");
console.log(JSON.stringify(out));
"""

@unittest.skipUnless(shutil.which("node"), "node executable not available")
class TheEntriesReachTheOwnersForm(unittest.TestCase):
    def test_the_entries_reach_the_form_and_sent_is_said_only_after_it_took_them(self):
        ran = subprocess.run([shutil.which("node"), "-e", HARNESS, "--", str(DESIGN / "native_form_delivery.js"),
                              str(DESIGN / "interest_popup" / "interest_popup.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        out = json.loads(ran.stdout)
        self.assertEqual(1, out["frames"], "pressing the button opens the owner's own form, once")
        self.assertEqual("https://api.leadconnectorhq.com/widget/form/FORM1?visit_ref=v-1", out["src"],
                         "the address carries the page's own labels and nothing of the visitor")
        self.assertEqual(("pending", True, 0), (out["afterPress"], out["hidden"], out["toStrangers"]))
        (message, to), = out["posted"]
        self.assertEqual("https://api.leadconnectorhq.com", to)
        self.assertEqual(["query-params", {"visit_ref": "v-1", "first_name": "Ada", "last_name": "Example",
                                           "email": "ada@example.com", "phone": "+15555550100"}], message[:2])
        self.assertEqual(("pending", "verified"), (out["afterStranger"], out["afterTaken"]))

    def test_the_page_button_opens_the_owners_form_once_before_any_popup_submit(self):
        ran = subprocess.run([shutil.which("node"), "-e", OPEN_HARNESS, "--", str(DESIGN / "native_form_delivery.js"),
                              str(DESIGN / "interest_popup" / "interest_popup.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        out = json.loads(ran.stdout)
        self.assertEqual(1, out["opened"], "opening the popup loads the owner's form immediately")
        self.assertEqual(1, out["frames"], "opening the popup twice keeps one native form")
        self.assertEqual("https://api.leadconnectorhq.com/widget/form/FORM1?visit_ref=v-1", out["src"])
        self.assertEqual(("open", True, 0), (out["state"], out["hidden"], out["strangers"]))
        (message, to), = out["posted"]
        self.assertEqual("https://api.leadconnectorhq.com", to)
        self.assertEqual(["query-params", {"visit_ref": "v-1"}], message[:2])
        self.assertEqual("verified", out["afterTaken"])


ACCOUNT_FORM = """<!doctype html><form><input name="first_name"><input name="last_name"><input name="email" required><input name="phone">
<button>Send</button></form><script>
const form = document.querySelector("form"); let known = {};
window.onmessage = (e) => { if (e.data[0] !== "query-params") return; known = e.data[1];
  for (const name in known) if (form.elements[name]) form.elements[name].value = known[name]; };
window.parent.postMessage(["iframeLoaded"], "*");
form.onsubmit = async (e) => { e.preventDefault();
  await fetch("/taken", { method: "POST", body: JSON.stringify({ ...known, ...Object.fromEntries(new FormData(form)) }) });
  window.parent.postMessage(["set-sticky-contacts", "_ud", "{}", "LOCATION1", "contact-1"], "*");
  setTimeout(() => { window.top.location.href = "https://www.example.com/thank-you"; }, 1500); };
</script>"""


@unittest.skipUnless(SHELL and importlib.util.find_spec("playwright"), "needs Playwright and UFA_HEADLESS_SHELL")
class ALeadArrivesFromTheBuiltPage(unittest.TestCase):
    def test_a_visitor_of_the_built_opt_in_page_becomes_a_contact_and_lands_on_the_next_page(self):
        from playwright.sync_api import sync_playwright
        sys.path.insert(0, str(Path(__file__).parent))
        import test_assemble as made
        contacts, form = [], "https://api.leadconnectorhq.com/widget/form/%s?visit_ref=v-1" % made.FORM_ID
        with tempfile.TemporaryDirectory() as folder, sync_playwright() as playwright:
            made.Fixture(folder, kind="opt_in", form="long-form", temperature="hot").build_and_write()
            built = (Path(folder) / "responsive-html/index.html").read_text(encoding="utf-8")

            def answer(route):
                address = route.request.url
                if address.endswith("/taken"):
                    contacts.append(json.loads(route.request.post_data))
                bodies = {"https://www.example.com/solo?visit_ref=v-1": built, "https://www.example.com/thank-you": "<h1>See you there</h1>",
                          form: ACCOUNT_FORM, "https://api.leadconnectorhq.com/taken": "{}"}
                return route.fulfill(content_type="text/html", body=bodies[address]) if address in bodies else route.abort()
            browser = playwright.chromium.launch(executable_path=SHELL)
            for width in (1280, 390):
                page = browser.new_context(viewport={"width": width, "height": 800}).new_page()
                page.route("**/*", answer)
                page.goto("https://www.example.com/solo?visit_ref=v-1")
                page.locator("[data-sl-popup-open]:visible").first.click()
                popup = page.locator(".sl-popup-overlay")
                inside = page.frame_locator("iframe[data-form-id]")
                page.wait_for_timeout(500)
                self.assertEqual("", inside.locator("[name=email]").input_value(), "opening loads the native form")
                self.assertEqual([], contacts, "nothing is claimed or made before the owner's form is sent")
                for name, value in (("first_name", "Ada"), ("last_name", "Example"), ("email", "ada@example.com"), ("phone", "+15555550100")):
                    inside.locator("[name=%s]" % name).fill(value)
                page.wait_for_timeout(500)
                self.assertEqual("ada@example.com", inside.locator("[name=email]").input_value())
                if os.environ.get("UFA_PICTURES"):
                    page.screenshot(path=os.path.join(os.environ["UFA_PICTURES"], "lead-form-%d.png" % width))
                inside.locator("button").click()
                page.wait_for_selector(".sl-popup-overlay[data-state=verified]")
                self.assertIn("Your details are in", popup.inner_text())
                page.wait_for_url("https://www.example.com/thank-you")
                self.assertEqual([{"visit_ref": "v-1", "first_name": "Ada", "last_name": "Example", "email": "ada@example.com",
                                   "phone": "+15555550100"}], contacts)
                contacts.clear()
            browser.close()


if __name__ == "__main__":
    unittest.main()

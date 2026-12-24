#!/usr/bin/env python3
"""Measured design checks of a design system 2 page (spec rows D12-A1 to D12-A5).

Every company, word and picture here is fictional and TEST-ONLY. No test opens a browser. A fixture page
is built in this file and used twice: written out as HTML for the checks that read the source, and laid
out in simple boxes for a stand-in browser, in which the real measuring script runs in Node and the page
is painted with Pillow."""
import contextlib
import copy
import html
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import validate_design as vd  # noqa: E402

FIXTURES = ROOT.parent / "shared-utils" / "signature_launch" / "design" / "tests" / "fixtures"
BRANDS = {name: json.loads((FIXTURES / f"brand_test_{name}.json").read_text(encoding="utf-8"))
          for name in ("alpha", "beta")}
TOKENS = vd.load("tokens", vd.launch_context.tokens_component_path(ROOT))
SKILL6 = vd.load("ghl_method", ROOT.parent / "06-ghl-install-pages" / "tools" / "ghl_method.py")
KB = 1024
LINE = 30  # height of a line of words in the stand-in's layout
WIDTHS = {390: "phone", 1440: "desktop"}
LETTERS = {"phone": 40, "desktop": 62}  # characters a line holds at the tokens' own measure
GOOD_LAB = {"load_seconds": 1.4, "page_jump": 0.02}
LONG = ("Plan one steady week at a time and keep the hours that matter to you. Write the three jobs that "
        "bring people in, give each one a morning, and leave the rest of the day open for the work nobody "
        "sees. On Friday you look at what moved, keep it, and drop what did not. ") * 2
FOCUS = {"a:focus-visible, button:focus-visible, input:focus-visible":
         "outline: 2px solid var(--sl-color-accent); outline-offset: 2px"}
INHERITED = ("font-size", "font-weight", "color")
SIDES = ("top", "right", "bottom", "left")


class El:
    """One element of a fixture page: its attributes, its CSS, and the size the stand-in gives it."""

    def __init__(self, tag, *kids, css=None, tall=None, wide=None, box=None, shade=None, bytes=None, **attrs):
        self.tag, self.kids, self.css = tag, list(kids), dict(css or {})
        self.tall, self.wide, self.box, self.shade, self.bytes = tall, wide, box, shade, bytes
        self.attrs = {key.rstrip("_").replace("_", "-"): value for key, value in attrs.items()}

    def html(self):
        attrs = dict(self.attrs, **({"style": "; ".join(f"{k}: {v}" for k, v in self.css.items())} if self.css else {}))
        head = "<" + self.tag + "".join(f' {k}="{html.escape(str(v))}"' for k, v in attrs.items()) + ">"
        if self.tag in vd.VOID:
            return head
        return head + "".join(kid.html() if isinstance(kid, El) else html.escape(kid) for kid in self.kids) + f"</{self.tag}>"

    def all(self):
        yield self
        for kid in self.kids:
            if isinstance(kid, El):
                yield from kid.all()


def words(tag, text, step, **extra):
    extra["css"] = {"font-size": f"var(--sl-text-{step})", **extra.get("css", {})}
    return El(tag, *([text] if isinstance(text, str) else text), **extra)


def button(label, css=None, **extra):
    css = {"display": "inline-block", "padding": "var(--sl-space-4)", "background-color": "var(--sl-color-accent)",
           "color": "var(--sl-color-on-accent)", **(css or {})}
    return words("a", label, "body", css=css, **{"href": "#sign-up", "class_": "sl-cta", "tall": 60, "wide": 280, **extra})


class Page:
    """The clean fixture page: a dark opening with a picture, a light story, a light close, a footer."""

    def __init__(self):
        dark = {"background-color": "var(--sl-color-ground-dark)", "color": "var(--sl-color-ground-light)"}
        light = {"background-color": "var(--sl-color-ground-light)", "color": "var(--sl-color-ground-dark)"}
        rhythm = {"padding-top": "var(--sl-section-rhythm)", "padding-bottom": "var(--sl-section-rhythm)"}
        self.headline = words("h1", "Plan a steady week in one hour", "opening")
        self.lead = words("p", "Bring one calendar. Leave with one plan.", "lead", css={"margin-top": "var(--sl-space-4)"})
        self.cta = button("Save my seat")
        self.hero = El("img", src="hero.jpg", alt="A woman plans the week at a kitchen table", width=1200, height=800,
                       data_image_slot="IMG-001", tall=300, bytes=200 * KB)
        self.opening = El("section", self.headline, self.lead, self.cta, self.hero, data_section="1", css={**dark, **rhythm})
        self.title = words("h2", "Your week is full and still nothing moves", "heading")
        self.story = words("p", LONG, "body", class_="story")
        self.link = words("a", "the whole letter", "body", href="#letter", css={"display": "inline"}, tall=LINE, wide=90)
        self.prose = words("p", ["Read ", self.link, " when you have five minutes."], "body")
        self.photo = El("img", src="desk.jpg", alt="A tidy desk by a window", width=800, height=600,
                        data_image_slot="IMG-002", tall=240, bytes=150 * KB)
        self.middle = El("section", self.title, self.story, self.prose, self.photo, data_section="2", css={**light, **rhythm})
        self.close_title = words("h2", "Take one hour this week", "heading")
        self.step = words("h3", "Bring your calendar", "subheading")
        self.small = words("p", "No card needed today.", "small")
        self.last_cta = button("Keep my hour")
        self.close = El("section", self.close_title, self.step, self.small, self.last_cta, data_section="3", css={**light, **rhythm})
        self.law = words("a", "Privacy policy", "small", href="https://example.test/privacy", css={
            "display": "inline-block", "padding": "var(--sl-space-3)"}, tall=48, wide=160)
        self.footer = El("footer", self.law, css=light)
        self.body = El("body", self.opening, self.middle, self.close, self.footer)
        self.focus, self.head = dict(FOCUS), ""

    def html(self, brand):
        css = TOKENS.page_css(TOKENS.resolve_tokens(brand, foundation=True)) + "h1, h2, h3, p { margin: 0; }\n" + "".join(
            f"{selector} {{ {rules} }}\n" for selector, rules in self.focus.items())
        return f"<!doctype html>\n<html lang=\"en\"><head><title>TEST-ONLY</title><style>\n{css}</style>{self.head}</head>\n" \
            + self.body.html() + "\n</html>\n"


# ---- the stand-in browser ------------------------------------------------------------------------
class Layout:
    """The page at one width: resolved CSS and simple boxes, everything in one column."""

    def __init__(self, page, brand, width):
        self.width, self.device = width, WIDTHS[width]
        found = TOKENS.resolve_tokens(brand, foundation=True)
        base, colors = found["foundation"], found["colors"]
        self.values = {"section-rhythm": f"{base['section_rhythm'][self.device]}px",
                       **{f"text-{s['name']}": f"{s[self.device + '_px']}px" for s in base["type_scale"]},
                       **{f"space-{n}": f"{px}px" for n, px in enumerate(base["spacing_px"], 1)},
                       **{f"color-{k.replace('_', '-')}": v for k, v in colors.items() if isinstance(v, str)},
                       **{f"color-on-{k.replace('_', '-')}": v for k, v in base["readable_text"].items()}}
        self.nodes, self.marked = [], []
        self.tree = self.place(page.body, None, 0, 0)
        self.height = self.tree["box"][3]
        self.rules = [[selector, self.css(rules)] for selector, rules in page.focus.items()]

    def css(self, text):
        return re.sub(r"var\(--sl-([a-z0-9-]+)\)", lambda m: self.values[m.group(1)], text)

    def style(self, el, parent):
        style = {"display": "inline" if el.tag in ("a", "span", "em", "img", "input", "button") else "block",
                 "position": "static", "opacity": "1", "background-image": "none", "border-top-width": "0px",
                 "background-color": "rgba(0, 0, 0, 0)",
                 **({k: parent["style"][k] for k in INHERITED} if parent else
                    {"font-size": "16px", "font-weight": "400", "color": self.values["color-ground-dark"]})}
        for key, value in el.css.items():
            value = self.css(value)
            if key in ("padding", "margin"):
                style.update({f"{key}-{side}": value for side in SIDES})
            elif key == "gap":
                style.update({"row-gap": value, "column-gap": value})
            else:
                style[key] = value
        return style

    def place(self, el, parent, left, top):
        node = {"tag": el.tag, "attrs": el.attrs, "style": self.style(el, parent), "kids": [], "el": el}
        self.nodes.append(node)
        wide = self.width if el.tag in ("body", "section", "footer") else el.wide or self.width - 48
        if el.box:
            left, top = left + el.box[0], top + el.box[1]  # from the corner of what holds it
            wide, tall = el.box[2], el.box[3]
        elif el.tag in ("body", "section", "footer"):
            down, inner = top, 0 if el.tag == "body" else 24
            for kid in el.kids:
                child = self.place(kid, node, *((left, top) if kid.box else (left + inner, down + inner)))
                node["kids"].append(child)
                if not kid.box:
                    down = child["box"][3]
            tall = down + inner - top
        else:
            tall = el.tall
        if el.tag not in ("body", "section", "footer"):
            text = self.wrap(el)
            tall = tall or LINE * (1 + max((line for piece in text for *_, line in piece), default=0))
            for kid, piece in zip(el.kids, text):
                node["kids"].append({"text": kid, "words": piece} if isinstance(kid, str)
                                    else self.place(kid, node, left + 60, top))
                if isinstance(kid, El):
                    node["kids"][-1]["kids"] = [{"text": kid.kids[0], "words": piece}]
        node["box"] = [left, top, left + wide, top + tall]
        return node

    def wrap(self, el):
        """For each text of the block, [start, end, line] of every word, wrapped at the tokens' measure."""
        out, column, line = [], 0, 0
        limit = el.attrs.get("data-letters", LETTERS[self.device])
        for kid in el.kids:
            out.append([])
            for word in re.finditer(r"\S+", kid if isinstance(kid, str) else kid.kids[0]):
                if column and column + 1 + len(word.group()) > limit:
                    column, line = 0, line + 1
                column += len(word.group()) + (1 if column else 0)
                out[-1].append([word.start(), word.end(), line])
        return out

    def spec(self, node):
        if "text" in node:
            return node
        return {**{k: node[k] for k in ("tag", "attrs", "style", "box")}, "kids": [self.spec(k) for k in node["kids"]]}

    def sections(self):
        return [{"rect": dict(zip(("left", "top", "right", "bottom"), node["box"]))}
                for node in self.nodes if node["tag"] == "section"]


NODE_DOM = r"""
const {tree, rules, width, height, gaps, folder} = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const marked = [];
const rect = ([left, top, right, bottom]) => ({left, top, right, bottom, width: right - left, height: bottom - top});
const matches = (el, list) => list.split(/,(?![^(]*\))/).some(one => {
  let rest = one.trim().replace(/:nth-child\(n\)/g, '');
  if (rest.includes(':focus')) return false;
  rest = rest.replace(/:not\(\[type="hidden"\]\)/, () => (el.type === 'hidden' ? '[never]' : ''));
  rest = rest.replace(/:not\(\)/, '[never]');
  const [, tag, more] = rest.match(/^([a-z0-9]*)(.*)$/);
  if (tag && tag !== el.spec.tag) return false;
  return Array.from(more.matchAll(/\[([a-z-]+)(?:="([^"]*)")?\]|\.([\w-]+)/g)).every(([, name, value, cls]) =>
    cls ? el.classList.includes(cls) : name in el.spec.attrs && (value === undefined || el.spec.attrs[name] === value));
});
class Style {
  constructor(values) {  // a browser computes "auto" to the pixels it takes up
    return new Proxy(this, {get: (_, key) => key === 'getPropertyValue'
      ? name => (values[name] === 'auto' ? '37px' : values[name] ?? 'normal')
      : values[String(key).replace(/[A-Z]/g, c => '-' + c.toLowerCase())]});
  }
}
const all = [], texts = [];
const build = (spec, parentElement) => {
  const attrs = spec.attrs, r = rect(spec.box), edge = parseFloat(spec.style['border-top-width']);
  const el = {spec, parentElement, tagName: spec.tag.toUpperCase(), id: attrs.id || '', type: attrs.type || '',
    classList: (attrs.class || '').split(' ').filter(Boolean), namespaceURI: 'http://www.w3.org/1999/xhtml',
    placeholder: attrs.placeholder || '', value: attrs.value || '', labels: [], src: attrs.src && folder + attrs.src,
    clientLeft: edge, clientTop: edge, clientWidth: r.width - 2 * edge, clientHeight: r.height - 2 * edge,
    getBoundingClientRect: () => (spec.style.display === 'contents' ? rect([0, 0, 0, 0]) : r),
    checkVisibility: () => {
      for (let n = el; n; n = n.parentElement)
        if ('hidden' in n.spec.attrs || n.spec.style.display === 'none' || n.spec.style.opacity === '0'
            || n.spec.style.visibility === 'hidden') return false;
      return spec.style.display !== 'contents';
    },
    matches: list => matches(el, list), setAttribute: () => marked.push(el),
    computedStyleMap: () => ({get: name => spec.style[name]}),
    cloneNode: () => {
      let kids = spec.kids;
      return {querySelectorAll: () => kids.filter(k => k.tag === 'a').map(a => ({remove: () => { kids = kids.filter(k => k !== a); }})),
              get textContent() { return kids.map(k => k.text ?? k.kids.map(t => t.text).join('')).join(''); }};
    }};
  all.push(el);
  for (const kid of spec.kids) if ('text' in kid) texts.push({data: kid.text, words: kid.words, parentElement: el}); else build(kid, el);
  return el;
};
const body = build(tree, null);
body.querySelectorAll = () => all.slice(1);
globalThis.NodeFilter = {SHOW_TEXT: 4};
globalThis.innerWidth = width;
globalThis.innerHeight = 844;
globalThis.matchMedia = text => ({matches: text === '(min-width: 1px)'});
globalThis.getComputedStyle = (el, part) => new Style(part ? {...el.spec.style, color: el.spec.style['--placeholder']} : el.spec.style);
globalThis.document = {
  body, documentElement: {scrollHeight: height},
  styleSheets: [{get cssRules() { throw new Error('a sheet from another host'); }},
    {cssRules: rules.map(([selectorText, cssText]) => {
      const media = selectorText.match(/^@media (\([^)]*\)) (.*)$/);
      return media ? {media: {mediaText: media[1]}, cssRules: [{selectorText: media[2], style: {cssText}}]}
        : {selectorText, style: {cssText}};
    })}],
  querySelectorAll: list => all.filter(el => el.matches(list)),
  createTreeWalker: () => { let at = -1; return {nextNode: () => ++at < texts.length, get currentNode() { return texts[at]; }}; },
  createRange: () => {
    let node, start;
    return {selectNodeContents: n => { node = n; }, setStart: (n, at) => { node = n; start = at; }, setEnd: () => {},
      getBoundingClientRect: () => rect(node.parentElement.tagName === 'TEXTAREA' ? [0, 0, 0, 0] : node.parentElement.spec.box),
      getClientRects: () => {
        const [left, top, right] = node.parentElement.spec.box, word = node.words.find(w => w[0] === start);
        return [rect([left, top + 30 * word[2], right, top + 30 * word[2] + 30])];
      }};
  },
  createElement: () => ({getContext: () => {
    let data = [0, 0, 0, 0];
    return {fillStyle: '', clearRect: () => { data = [0, 0, 0, 0]; }, getImageData: () => ({data}),
      fillRect() {
        const c = this.fillStyle, rgba = c.match(/^rgba\(([^)]+)\)$/);
        data = rgba ? rgba[1].split(',').map((v, i) => i < 3 ? Number(v) : Math.round(Number(v) * 255))
          : [1, 3, 5].map(i => parseInt(c.slice(i, i + 2), 16)).concat(255);
      }};
  }}),
};
const seen = (SCRIPT)(gaps);
console.log(JSON.stringify({seen, marked: marked.map(el => all.indexOf(el))}));
"""


class FakeTab:
    """Answers like a Playwright page, for the fixture page of one test."""

    def __init__(self, case, page, brand, lab, log):
        self.case, self.page, self.brand, self.lab, self.log = case, page, brand, lab, log
        self.context, self.styles = types.SimpleNamespace(request=None), ""

    def set_viewport_size(self, size):
        self.layout = Layout(self.page, self.brand, size["width"])

    def goto(self, url, **options):
        self.log.setdefault("urls", []).append(url)
        self.styles = ""

    def add_style_tag(self, content):
        self.styles += content

    def wait_for_function(self, script, **options):
        pass

    def emulate_media(self, **options):
        self.log["media"] = options

    def evaluate(self, script, argument=None):
        if script == vd.vp.LAYOUT_JS:
            return {"sections": self.layout.sections()}
        if script == vd.LAB_JS:
            if isinstance(self.lab, Exception):
                raise self.lab
            return self.lab
        if script != vd.MEASURE_JS:
            return True
        layout = self.layout
        done = subprocess.run(
            ["node", "-e", NODE_DOM.replace("SCRIPT", vd.MEASURE_JS)], capture_output=True, text=True, timeout=60,
            input=json.dumps({"tree": layout.spec(layout.tree), "rules": layout.rules, "width": layout.width,
                              "height": layout.height, "gaps": argument,
                              "folder": (self.case.run_dir / "responsive-html").resolve().as_uri() + "/"}))
        self.case.assertEqual(done.returncode, 0, done.stderr)
        answer = json.loads(done.stdout)
        layout.marked = answer["marked"]
        return answer["seen"]

    def screenshot(self, full_page=False, clip=None):
        """What a camera sees: grounds, pictures, and the words until a style hides them."""
        layout = self.layout
        shot = Image.new("RGB", (layout.width, max(844, int(layout.height))), "white")
        draw = ImageDraw.Draw(shot)
        for index, node in enumerate(layout.nodes):
            style, (left, top, right, bottom) = node["style"], node["box"]
            if vd.HIDE_STAYS_CSS in self.styles and index in layout.marked:
                continue
            area = [left, top, right - 1, bottom - 1]
            if style["background-color"].startswith("#"):
                draw.rectangle(area, fill=style["background-color"])
            if node["tag"] == "img":
                draw.rectangle(area, fill=node["el"].shade or "#777777")
            if float(style["border-top-width"][:-2]):
                draw.rectangle(area, outline=style["border-color"], width=int(style["border-top-width"][:-2]))
            if any("text" in kid for kid in node["kids"]) and vd.HIDE_WORDS_CSS not in self.styles:
                draw.rectangle(area, fill=style["color"][:7] if style["color"].startswith("#") else "black")
        box = (0, 0, layout.width, 844)
        if full_page:
            box = (clip["x"], clip["y"], clip["x"] + clip["width"], clip["y"] + clip["height"])
        out = io.BytesIO()
        shot.crop(box).save(out, "PNG")
        return out.getvalue()


NODE = shutil.which("node")
needs_node = unittest.skipUnless(NODE, "script not run: Node is not installed here")


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name)
        self.log = {}
        self.write("intake.json", {"design_system": 2, "brand_owner": BRANDS["alpha"]["brand_id"]})
        self.write("private/brand.json", BRANDS["alpha"])

    def write(self, name, value):
        path = self.run_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value if isinstance(value, bytes) else
                         (value if isinstance(value, str) else json.dumps(value)).encode("utf-8"))
        return path

    def browser(self, page, brand, lab):
        """A stand-in for Playwright that shows `page`, or one that cannot start when it is None."""
        def open_browser(profile, **options):
            self.log.update(options, profile=profile)
            if page is None:
                raise RuntimeError("no browser here")
            tab = FakeTab(self, page, brand, lab, self.log)
            session = types.SimpleNamespace(send=lambda name, *value: self.log.setdefault("slowed", []).append(name))
            return types.SimpleNamespace(pages=[tab], new_cdp_session=lambda tab: session,
                                         close=lambda: self.log.update(closed=True))
        chromium = types.SimpleNamespace(launch_persistent_context=open_browser)
        return mock.patch.object(vd.vp, "sync_playwright",
                                 lambda: contextlib.nullcontext(types.SimpleNamespace(chromium=chromium)))

    def command(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(out):
            try:
                code = vd.main([str(self.run_dir), *args])
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue()

    def report(self):
        path = self.run_dir / "responsive-html" / vd.REPORT
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def check(self, page, brand="alpha", lab=GOOD_LAB):
        """(exit code, what was printed, the failures) of the fixture page."""
        brand = BRANDS[brand] if isinstance(brand, str) else brand
        self.write("intake.json", {"design_system": 2, "brand_owner": brand["brand_id"]})
        self.write("private/brand.json", brand)
        self.write("responsive-html/index.html", page.html(brand))
        for el in page.body.all():
            if el.tag == "img" and el.bytes is not None:
                self.write("responsive-html/" + el.attrs["src"], b"x" * el.bytes)
        with self.browser(page, brand, lab):
            code, out = self.command()
        return code, out, self.report()["failures"]

    def assertOnly(self, page, *wanted):
        """The page fails, with one line for each of `wanted` and no other line."""
        code, out, failures = self.check(page)
        self.assertEqual(code, 1, out)
        self.assertEqual(len(failures), len(wanted), failures)
        for line, parts in zip(failures, wanted):
            for part in [parts] if isinstance(parts, str) else parts:
                self.assertIn(part, line)
            self.assertIn("FAIL: " + line, out)
        return failures


def off_scale_text(page):
    page.lead.css["font-size"] = "17px"


def off_scale_gap(page):
    page.lead.css["margin-top"] = "18px"


def low_contrast(page):
    page.story.css["color"] = "#A8A8A8"  # about 2.2 to 1 on the light ground


def small_target(page):
    page.last_cta.tall = 30


def skipped_heading(page):
    page.step.tag = "h4"


def no_alternative_text(page):
    del page.photo.attrs["alt"]


def no_focus_style(page):
    page.focus = {}


DEFECTS = [  # in the order the report names them
    (skipped_heading, ("heading level", 'h4 "Bring your calendar" comes after h2; h3 is skipped')),
    (no_alternative_text, ("alternative text", "IMG-002")),
    (off_scale_text, ("text size", "p in section 1: 17 px is not a step of the type scale (phone and desktop)")),
    (low_contrast, ("contrast", "p.story in section 2: 2.", "to 1, needs 4.5 to 1 (phone and desktop)")),
    (off_scale_gap, ("gap", "p in section 1: margin-top 18 px is not a step of the spacing scale (phone and desktop)")),
    (small_target, ("tap target", "a.sl-cta in section 3: 280 by 30 px, needs 44 by 44 px (phone)")),
    (no_focus_style, ("keyboard focus", "no visible focus style for a, a.sl-cta")),
]


@needs_node
class Measured(Case):
    def test_a1_the_seven_defects_on_one_page_give_one_named_line_each(self):
        page = Page()
        for spoil, _ in DEFECTS:
            spoil(page)
        self.assertOnly(page, *[wanted for _, wanted in DEFECTS])

    def test_a1_each_defect_by_itself_gives_its_own_line_and_no_other(self):
        for spoil, wanted in DEFECTS:
            with self.subTest(spoil.__name__):
                page = Page()
                spoil(page)
                self.assertOnly(page, wanted)

    def test_a2_the_clean_page_passes_for_two_brands(self):
        for brand in BRANDS:
            code, out, failures = self.check(Page(), brand)
            self.assertEqual((code, failures), (0, []), out)
            self.assertIn("PASS: the measured design checks", out)
            report = self.report()
            self.assertTrue(report["passed"])
            self.assertEqual((report["warnings"], report["notes"], report["not_measured"]), ([], [], None))

    def test_the_page_is_measured_on_both_widths_in_one_headless_browser_that_is_closed(self):
        self.check(Page())
        self.assertEqual((self.log["headless"], self.log["closed"], self.log["reduced_motion"]), (True, True, "reduce"))
        self.assertEqual(self.log["viewport"], {"width": 390, "height": 844})
        self.assertEqual(len(self.log["urls"]), 3)  # phone, desktop, the lab load
        self.assertFalse(Path(self.log["profile"]).exists())

    def test_the_clients_own_text_sizes_are_steps_too(self):
        page, brand = Page(), dict(BRANDS["alpha"], type_sizes={"body": 22})
        self.assertEqual(self.check(page, brand)[0], 0)
        page.lead.css["font-size"] = "18px"  # a step of the usual scale, not of this client's
        self.assertIn("18 px is not a step", self.check(page, brand)[2][0])

    def test_every_kind_of_gap_is_measured_and_auto_is_not_a_gap(self):
        page = Page()
        page.middle.css.update({"gap": "10px", "margin": "auto"})
        page.photo.css.update({"padding-left": "5px", "margin-top": "-12px"})
        self.assertOnly(page, ("gap: section in section 2: row-gap 10 px", "column-gap 10 px"),
                        "gap: img in section 2: padding-left 5 px")

    def test_line_length_too_long_and_too_short(self):
        for letters, said in ((90, "characters a line, the limits are 30 to 45 (phone)"),
                              (24, "characters a line, the limits are 45 to 75 (desktop)")):
            page = Page()
            page.story.attrs["data-letters"] = letters
            line, = self.assertOnly(page, ("line length: p.story in section 2", said))
            self.assertIn("(phone)", line)
        page = Page()  # one line of words is a line too, and short words are not running text
        page.small.kids = ["No card is needed today and nothing at all is charged until you say yes to the plan you chose"]
        page.small.attrs["data-letters"] = 200
        self.assertOnly(page, "line length: p in section 3")

    def test_large_type_needs_three_to_one(self):
        for step, color, passes in (("heading", "#8A8A8A", True), ("heading", "#A8A8A8", False), ("body", "#8A8A8A", False)):
            page = Page()
            page.title.css.update({"font-size": f"var(--sl-text-{step})", "color": color})
            code, out, failures = self.check(page)
            self.assertEqual(code == 0, passes, out)
            if not passes:
                self.assertIn("contrast: h2 in section 2", failures[0])
        for step, weight, passes in (("lead", "700", True), ("lead", "400", False), ("small", "700", False)):
            page = Page()  # 22.5 px on a phone: large type only when it is bold; 16 px never is
            page.small.css.update({"font-size": f"var(--sl-text-{step})", "font-weight": weight, "color": "#8A8A8A"})
            code, out, failures = self.check(page)
            self.assertEqual(code == 0, passes, out)
            if not passes:
                self.assertIn("needs 4.5 to 1", failures[0])

    def test_words_on_a_photo_are_read_against_the_worst_of_the_photo(self):
        for shade, passes in (("#101010", True), ("#F0F0F0", False)):
            page = Page()
            page.hero.shade = shade
            page.opening.kids.append(words("p", "Doors open at nine.", "body", class_="on-photo", box=(48, 340, 200, 30)))
            code, out, failures = self.check(page)
            self.assertEqual(code == 0, passes, out)
            if not passes:
                self.assertIn("contrast: p.on-photo in section 1", failures[0])

    def test_words_half_on_a_patch_they_cannot_be_read_on_fail(self):
        for ink, shade, patch in (("#FAF6ED", "#101010", "#F0F0F0"), ("#101828", "#F0F0F0", "#101010")):
            for patched in (False, True):
                page = Page()
                page.hero.shade = shade
                if patched:
                    page.opening.kids.append(El("div", box=(48, 340, 60, 30), css={"background-color": patch}))
                page.opening.kids.append(words("p", "Doors open at nine.", "body", class_="on-photo", css={"color": ink},
                                               box=(48, 340, 200, 30)))
                self.assertEqual(self.check(page)[0], int(patched), (ink, patched))

    def test_see_through_words_are_read_as_they_show(self):
        for css in ({"opacity": "0.4"}, {"color": "rgba(16, 24, 40, 0.4)"}):
            page = Page()
            page.small.css.update(css)
            self.assertOnly(page, "contrast: p in section 3")

    def test_a_field_is_read_inside_its_border_with_its_placeholder(self):
        def field(placeholder):
            return El("input", type="email", placeholder="Your email", id="email", tall=48, css={
                "font-size": "var(--sl-text-body)", "border-top-width": "4px", "border-color": "#101828",
                "background-color": "#FFFFFF", "--placeholder": placeholder})
        page = Page()
        page.close.kids.insert(3, field("#4A4A4A"))
        self.assertEqual(self.check(page)[0], 0)
        page.close.kids[3] = field("#C0C0C0")
        self.assertOnly(page, "contrast: input#email in section 3")
        page.close.kids[3] = El("textarea", "Tell me about your week", id="week", tall=90, css={
            "font-size": "var(--sl-text-body)", "display": "inline-block"})
        page.focus["textarea:focus"] = "outline: 2px solid var(--sl-color-accent)"
        self.assertEqual(self.check(page)[0], 0)
        page.close.kids[3].css["color"] = "#A8A8A8"
        self.assertOnly(page, "contrast: textarea#week in section 3")

    def test_tap_targets_eight_pixels_apart(self):
        for left, passes in ((8, True), (6, False), (-20, False)):
            page = Page()
            page.footer.kids.append(words("a", "Terms", "small", href="https://example.test/terms", class_="terms", css={
                "display": "inline-block"}, box=(24 + 160 + left, 24, 80, 48)))  # beside the first link of the footer
            code, out, failures = self.check(page)
            self.assertEqual(code == 0, passes, out)
            if not passes:
                self.assertEqual(failures, [f"tap target: a: {max(left, 0)} px from a.terms, needs 8 px (phone)"])

    def test_a_link_inside_a_sentence_is_not_a_tap_target_and_a_link_alone_is(self):
        page = Page()
        self.assertEqual(page.link.tall, 30)  # the clean page holds one inside a sentence
        page.prose.kids = [page.link]
        self.assertOnly(page, "tap target: a in section 2: 90 by 30 px")

    def test_a_focus_style_must_show_and_must_reach_every_control(self):
        links = "a:focus-visible"
        for rules, missing in (({links: "outline: none"}, "a, a.sl-cta"),
                               ({links: "outline: 0px"}, "a, a.sl-cta"),
                               ({links: "outline-offset: 2px"}, "a, a.sl-cta"),
                               ({"a:focus-within": "outline: 2px solid red"}, "a, a.sl-cta"),
                               ({"a.sl-cta:hover": "outline: 2px solid red"}, "a, a.sl-cta"),
                               ({"@media (min-width: 9999px) " + links: "outline: 2px solid red"}, "a, a.sl-cta"),
                               ({"a.sl-cta:focus": "box-shadow: 0 0 0 3px red"}, "a")):
            page = Page()
            page.focus = rules
            self.assertEqual(self.assertOnly(page, "keyboard focus"),
                             [f"keyboard focus: no visible focus style for {missing}"])
        page.focus = {"@media (min-width: 1px) " + links: "box-shadow: 0 0 0 3px red"}
        self.assertEqual(self.check(page)[0], 0)

    def test_the_first_phone_screen_holds_the_headline_and_a_button(self):
        page = Page()
        page.opening.kids = [page.hero, page.headline, page.lead, page.cta]
        page.hero.tall = 800
        self.assertOnly(page, "first phone screen: it does not hold the headline",
                        "first phone screen: it does not hold a button")
        page = Page()
        page.cta.css.update({"background-color": "rgba(0, 0, 0, 0)", "display": "inline", "color": "var(--sl-color-ground-light)"})
        self.assertOnly(page, "first phone screen: it does not hold a button")

    def test_picture_weights(self):
        page = Page()
        page.hero.bytes, page.photo.bytes = 250 * KB, 160 * KB
        self.assertEqual(self.check(page)[0], 0)
        page.hero.bytes, page.photo.bytes = 250 * KB + 100, 200 * KB
        self.assertOnly(page, ("picture weight: img in section 1: 250.1 KB, the limit is 250 KB", "(phone and desktop)"),
                        "picture weight: img in section 2: 200.0 KB, the limit is 160 KB")
        page = Page()  # a bar above the opening does not take the opening's limit
        page.body.kids.insert(0, El("section", words("p", "As seen in the test paper", "small"), id="bar",
                                    css={"background-color": "var(--sl-color-ground-light)"}))
        page.hero.bytes = 250 * KB
        self.assertEqual(self.check(page)[0], 0)
        page = Page()
        page.photo.bytes, page.photo.attrs["src"] = None, "never-made.jpg"
        self.assertOnly(page, "picture weight: img in section 2: the picture could not be read")

    def test_a_button_that_stays_on_the_screen(self):
        for position in ("fixed", "sticky"):
            page = Page()
            bar = button("Save my seat now", class_="bar", box=(0, 784, 390, 60), css={
                "position": position, "background-color": "var(--sl-color-ground-dark)", "color": "var(--sl-color-ground-light)"})
            under = button("Read on", class_="under", box=(24, 240, 280, 60))
            page.middle.kids.append(under)
            page.body.kids.append(bar)
            code, out, failures = self.check(page)
            self.assertEqual((code, failures), (0, []), out)  # it covers a button and dark words, and that is its place
            bar.css["color"] = "#5A5A5A"
            self.assertOnly(page, "contrast: a.bar")
            bar.css.update({"position": "static", "color": "var(--sl-color-ground-light)"})
            failures = self.check(page)[2]
            self.assertIn("tap target: a.under in section 2: 0 px from a.bar, needs 8 px (phone)", failures)
            self.assertTrue(any(line.startswith("contrast: p.story in section 2") for line in failures), failures)

    def test_what_the_page_hides_is_not_measured_and_is_said(self):
        page = Page()
        page.close.kids.append(El("p", "17px words", hidden="", css={"font-size": "17px"}))
        page.close.kids.append(button("Later", hidden=""))
        page.close.kids.append(El("iframe", src="https://forms.example.test/widget/form/1", tall=400))
        code, out, failures = self.check(page)
        self.assertEqual((code, failures), (0, []), out)
        self.assertIn("NOTE: 1 controls are hidden when the page loads", out)
        self.assertIn("NOTE: what is inside an embedded form", out)

    def test_words_in_an_element_with_no_box_of_its_own_are_measured(self):
        page = Page()
        page.prose.kids[1] = words("span", "seventeen", "body", css={"display": "contents", "font-size": "17px"})
        self.assertOnly(page, "text size: span in section 2: 17 px")

    # -- lab numbers --
    def test_a4_slow_lab_numbers_are_labelled_and_never_fail_the_page(self):
        code, out, failures = self.check(Page(), lab={"load_seconds": 6.25, "page_jump": 0.31})
        self.assertEqual((code, failures), (0, []), out)
        self.assertIn("PASS", out)
        report = self.report()
        self.assertEqual((report["lab"]["label"], report["lab"]["load_seconds"], report["lab"]["page_jump"]), ("lab", 6.25, 0.31))
        self.assertEqual(report["lab"]["good_marks"], {"load_seconds": 2.5, "page_jump": 0.1})
        self.assertEqual(len(report["warnings"]), 2)
        for line in report["warnings"]:
            self.assertTrue(line.startswith("lab: "), line)
            self.assertIn("never a promise about real visitors", line)
            self.assertIn("WARNING: " + line, out)
        self.assertIn("LAB: load time 6.25 s (good is 2.5 s or less)", out)

    def test_a4_good_lab_numbers_are_reported_with_no_warning(self):
        code, out, _ = self.check(Page(), lab={"load_seconds": 2.5, "page_jump": 0.1})
        self.assertEqual((code, self.report()["warnings"]), (0, []))
        self.assertIn("LAB: page jump 0.10", out)
        self.assertIn("Emulation.setCPUThrottlingRate", self.log["slowed"])

    def test_a4_lab_numbers_that_were_not_read_are_a_warning(self):
        for lab in (RuntimeError("no reading"), {"load_seconds": None, "page_jump": 0.0}):
            code, out, _ = self.check(Page(), lab=lab)
            self.assertEqual(code, 0, out)
            self.assertIn("not read", self.report()["warnings"][0])
            self.assertEqual(self.report()["lab"]["label"], "lab")


def part(name, kilobytes, tag="section"):
    """One section of paste-ready code, exactly `kilobytes` long."""
    head, foot = f'<{tag} data-section="{name}"><p>', f"</p></{tag}>"
    return head + "x" * (int(kilobytes * KB) - len(head) - len(foot)) + foot


class Source(Case):
    """The checks that read the source: no Node, no browser."""

    def code(self, text):
        return vd.code_report(text, SKILL6)

    def test_a3_a_section_over_180_kb_fails_by_name(self):
        failures, _, facts = self.code(part("1", 20) + part("2A", 180.5) + part("3", 180))
        self.assertEqual(failures, ["section size: section 2A is 180.5 KB of code; the limit is 180 KB"])
        self.assertEqual([s["section"] for s in facts["sections"]], ["1", "2A", "3"])

    def test_a3_a_big_page_of_small_sections_does_not_fail_and_names_its_blocks(self):
        for sizes, blocks in (([60, 60], 1), ([100, 100], 1), ([128, 128], 1), ([100, 100, 100], 3),
                              ([60] * 6, 2), ([90, 90, 90, 90], 2), ([170, 170, 170, 170], 4), ([179, 1, 90], 2)):
            text = "".join(part(str(n), size) for n, size in enumerate(sizes, 1))
            failures, warnings, facts = self.code(text)
            self.assertEqual((failures, warnings), ([], []), sizes)
            self.assertEqual((facts["bytes"], facts["code_blocks"], facts["skill6"]), (sum(sizes) * KB, blocks, "direct"), sizes)

    def test_a3_the_page_the_installer_gets_is_the_one_that_is_sized(self):
        self.write("responsive-html/index.html", Page().html(BRANDS["alpha"]))
        self.write("responsive-html/page.txt", "".join(part(str(n), 100) for n in (1, 2, 3)))
        with mock.patch.object(vd.vp, "sync_playwright", None):
            out = self.command()[1]
        self.assertIn("CODE: page.txt is 300.0 KB in 3 sections and needs 3 code blocks", out)
        self.assertEqual(self.report()["code"]["code_blocks"], 3)
        self.assertEqual(self.report()["failures"], [])
        self.write("responsive-html/page.txt", part("1", 20) + part("2", 181) + "<canvas></canvas><script>fetch('/x')</script>"
                   "<style>* { margin: 0 }</style>")
        with mock.patch.object(vd.vp, "sync_playwright", None):
            code, out = self.command()
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL: section size: section 2 is 181.0 KB of code; the limit is 180 KB", out)
        self.assertIn("FAIL: Skill 6 method: the page is called vercel_embed", out)

    def test_a3_code_with_no_sections_cannot_be_cut(self):
        failures, _, facts = self.code("<p>" + "x" * 200 * KB + "</p>")
        self.assertIn("section size: the page has no sections to cut between and is 200.0 KB", failures[0])
        self.assertEqual(facts["code_blocks"], 1)

    def test_a3_what_rides_with_a_section_can_be_too_big_for_a_block(self):
        style = "<style>" + "x" * 100 * KB + "</style>"
        failures, warnings, _ = self.code(style + part("1", 170) + part("2", 10))
        self.assertEqual(failures, [])
        self.assertIn("section 1 and what goes in with it are 270.0 KB; one code block holds 256 KB", warnings[0])

    def test_a3_a_page_skill_6_does_not_call_direct_fails_with_its_reasons(self):
        for added, reasons in (
                ('<script src="https://cdn.example.test/react.production.min.js"></script>', ["external_js_framework", "react"]),
                ('<script src="https://cdn.example.test/jquery.js"></script><script src="https://cdn.example.test/gsap.js"></script>'
                 '<style>p { color: red !important }</style>', ["multiple_third_party_js_libs", "jquery, gsap", "css_important_storm"]),
                ('<canvas></canvas><script>fetch("/x")</script><style>* { margin: 0 }</style>',
                 ["interactive_app_behavior", "fetch, canvas", "css_global_selectors"])):
            failures, _, facts = self.code(part("1", 1) + added)
            self.assertEqual(len(failures), 1, failures)
            self.assertIn("Skill 6 method: the page is called vercel_embed, not direct, because of", failures[0])
            for reason in reasons:
                self.assertIn(reason, failures[0])
            self.assertEqual(facts["skill6"], "vercel_embed")

    def test_a3_the_classifier_is_asked_with_its_size_limit_lifted(self):
        text = "".join(part(str(n), 150) for n in range(4))
        self.assertEqual(SKILL6.classify_page_from_html(text).method.value, "vercel_embed")  # for size alone
        failures, _, facts = self.code(text)
        self.assertEqual((failures, facts["skill6"]), ([], "direct"))

    def test_sections_are_read_where_they_stand(self):
        text = ('<style>/* <section> */</style>\r\n<!-- <section data-section="no"> -->\n'
                '<section data-section="1"><p>Café <p>more<section data-section="in">inner</section></section>\n<hr>'
                '<div data-section="2">two<br></div >\n<script>"<section>"</script><section id="last">end')
        found = vd.PageReader(text).sections
        self.assertEqual([s["name"] for s in found], ["1", "2", "last"])
        self.assertEqual([text[s["start"]:s["end"]] for s in found],
                         ['<section data-section="1"><p>Café <p>more<section data-section="in">inner</section></section>',
                          '<div data-section="2">two<br></div >', '<section id="last">end'])
        self.assertEqual(self.code(text)[2]["bytes"], len(text.encode("utf-8")))

    def test_the_bytes_on_disk_are_counted(self):
        path = self.write("windows.html", b"<p>one</p>\r\n<p>two</p>\r\n")
        self.assertEqual(len(vd.read_text(path)), 24)

    def test_a1_headings_and_pictures(self):
        head = '<h1>One</h1>'
        for text, wanted in (
                (head + "<h2>Two</h2><h3>Three</h3><h2>Four</h2>", []),
                (head + "<h2>Two</h2><h1>Again</h1>", ["top heading: the page has 2 h1 headings"]),
                ("<h2>Two</h2>", ["top heading: the page has 0 h1", 'heading level: h2 "Two" comes after no heading; h1 is skipped']),
                (head + "<h2>Two <em>words</em></h2><h4>Four</h4><h5>Five</h5>", ['h4 "Four" comes after h2; h3 is skipped']),
                (head + "<div hidden><h4>Popup</h4></div><template><h5>No</h5></template>", []),
                (head + '<img src="a.jpg" alt="A cup" width="10" height="20">', []),
                (head + '<img src="a.jpg" alt=" " width="10" height="20">', ["alternative text: picture 1 (a.jpg) has none"]),
                (head + '<img src="a.jpg" alt="A cup" width="100%">', ["picture size: picture 1 (a.jpg) has no width and no height"]),
                (head + '<input type="image" src="go.png" width="60" height="60">', ["alternative text: picture 1 (go.png)"])):
            failures = vd.source_failures(text)
            self.assertEqual(len(failures), len(wanted), (text, failures))
            for line, said in zip(failures, wanted):
                self.assertIn(said, line)

    # -- no browser --
    def test_a5_the_source_checks_run_with_no_browser_and_the_page_never_passes(self):
        page = Page()
        for browser in (mock.patch.object(vd.vp, "sync_playwright", None), self.browser(None, None, None)):
            with browser:
                self.write("responsive-html/index.html", page.html(BRANDS["alpha"]))
                code, out = self.command()
                self.assertEqual(code, 2, out)
                self.assertIn("CANNOT CHECK: the page was not measured", out)
                self.assertNotIn("PASS:", out)
                self.assertEqual((self.report()["passed"], self.report()["failures"]), (False, []))
                spoiled = page.html(BRANDS["alpha"]).replace("<h3", "<h4").replace(' alt="A tidy desk by a window"', "")
                self.write("responsive-html/index.html", spoiled)
                code, out = self.command()
                self.assertEqual(code, 1, out)
                self.assertEqual(len(self.report()["failures"]), 2)

    def test_a5_the_script_loads_and_runs_where_playwright_is_not_installed(self):
        self.write("responsive-html/index.html", Page().html(BRANDS["alpha"]))
        run = ("import runpy, sys; sys.modules['playwright'] = None; sys.argv = sys.argv[1:]; "
               "runpy.run_path(sys.argv[0], run_name='__main__')")
        done = subprocess.run([sys.executable, "-c", run, str(ROOT / "scripts" / "validate_design.py"), str(self.run_dir)],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("Playwright is not installed here", done.stdout)
        self.assertIn("needs 1 code block\n", done.stdout)

    def test_a5_the_measurements_are_judged_in_plain_python(self):
        rules = vd.design_rules(BRANDS["alpha"])
        self.assertEqual((rules["widths"], rules["sizes"]["phone"][1], rules["gaps"]["desktop"][-1]),
                         ({"phone": 390, "desktop": 1440}, 18, 112))
        box = {"left": 20, "top": 100, "right": 300, "bottom": 160}
        text = {"name": "p", "box": box, "size": 18, "bold": False, "ink": [16, 24, 40, 255], "opacity": 1, "stays": False,
                "behind": [(250, 246, 237), (250, 246, 237)]}
        target = {"name": "a", "box": box, "stays": False, "prose": False, "button": True, "focus": ["outline: 2px solid red"]}
        seen = {"width": 390, "height": 844, "texts": [text], "gaps": [], "blocks": [], "pictures": [], "targets": [target],
                "headline": box, "sections": [{"top": 0, "bottom": 844}]}
        screens = {"phone": seen, "desktop": copy.deepcopy(seen)}
        screens["desktop"]["texts"][0]["size"] = 20
        self.assertEqual(vd.measured_failures(screens, {}, rules, ["1"]), [])
        text["behind"] = [(16, 24, 40), (250, 246, 237)]
        self.assertEqual(vd.measured_failures(screens, {}, rules, ["5B"]),
                         ["contrast: p in section 5B: 1 to 1, needs 4.5 to 1 (phone)"])
        self.assertIn("in section 1:", vd.measured_failures(screens, {}, rules, ["5A", "5B"])[0])  # a hidden section: count

    # -- the command --
    def test_design_system_1_is_not_applicable_and_nothing_is_read_or_written(self):
        for value in ({}, {"design_system": 1}, {"design_system": "1"}):
            self.write("intake.json", value)
            before = sorted(self.run_dir.rglob("*"))
            self.assertEqual(self.command(), (0, "not applicable: this run does not use design system 2\n"))
            self.assertEqual(sorted(self.run_dir.rglob("*")), before)
        (self.run_dir / "intake.json").unlink()
        self.assertEqual(self.command()[0], 0)

    def test_what_cannot_be_read_never_passes_and_leaves_no_old_pass(self):
        brand = {"brand_id": BRANDS["alpha"]["brand_id"], "palette": {"gold": "teal"}}
        for name, spoiled, said in (("intake.json", {"design_system": 3}, "it is 1 or 2"),
                                    ("intake.json", "[2]", "not a JSON object"),
                                    ("private/brand.json", brand, "could not read brand file"),
                                    ("responsive-html/index.html", b"\xff\xfe", "cannot read index.html")):
            self.write("intake.json", {"design_system": 2, "brand_owner": BRANDS["alpha"]["brand_id"]})
            self.write("private/brand.json", BRANDS["alpha"])
            self.write("responsive-html/index.html", Page().html(BRANDS["alpha"]))
            self.write("responsive-html/" + vd.REPORT, {"passed": True})
            self.write(name, spoiled)
            code, out = self.command()
            self.assertEqual(code, 2, out)
            self.assertIn(said, out)
            self.assertNotIn("PASS:", out)
            self.assertIsNone(self.report())
        self.run_dir = self.run_dir / "nowhere"
        self.assertEqual(self.command()[0], 2)

    def test_another_page_of_the_run_can_be_named(self):
        path = self.write("quiz/screen.html", Page().html(BRANDS["alpha"]))
        with mock.patch.object(vd.vp, "sync_playwright", None):
            self.assertEqual(self.command("--page", str(path))[0], 2)
        self.assertEqual(json.loads((self.run_dir / "quiz" / vd.REPORT).read_text(encoding="utf-8"))["page"], "screen.html")


if __name__ == "__main__":
    unittest.main()

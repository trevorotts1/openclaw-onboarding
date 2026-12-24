#!/usr/bin/env python3
"""Measured design checks for a design system 2 page. No model is asked.

  python3 scripts/validate_design.py <run_dir> [--page FILE]

Reads the built page (responsive-html/index.html), the paste-ready code Skill 6 installs (page.txt
beside it, else the page's own source) and the run's brand file. The numbers it measures against are
the client's own design foundation (shared-utils/signature_launch/design: foundation.json, tokens.py).

From the source, with no browser
  one h1 and no skipped heading level; alternative text, width and height on every picture; no
  section over 180 KB of code; Skill 6's own classifier, its size limit lifted, calls the page
  "direct". The whole page's size is never a failure: it is reported with the number of code blocks
  the page needs (one up to 256 KB, else cut between sections, each block filled to 180 KB).
Measured in headless Chromium at 390 by 844 and at 1440, then judged here in plain Python
  every text size is a step of the type scale and every gap a step of the spacing scale; line length;
  contrast of all text with what is really behind it; tap targets of 44 px, 8 px apart (the 56 px
  button rule stays in validate_page.py); a visible keyboard focus style on every control; the
  headline and a button on the first phone screen; picture weights.
Lab numbers
  load time and page jump of one slowed-down phone load. They are a warning, never a failure and
  never a promise about real visitors.

What the page hides when it loads (a closed popup, a later stay-on-screen button) is not measured; a
NOTE says how many controls that is. Findings go to validate-design.json beside the page.

Exit 0 pass or not applicable (design system 1), 1 fail, 2 something could not be read or measured.
"""
import argparse
import importlib.util
import io
import json
import math
import re
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from itertools import combinations
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import brand_colors  # noqa: E402
import composition  # noqa: E402
import launch_context  # noqa: E402
import sibling_skill  # noqa: E402
import validate_page as vp  # noqa: E402

SKILL_ROOT = Path(__file__).resolve().parents[1]
REPORT = "validate-design.json"
KB = 1024
SECTION_KB = 180  # this build's working size for one part of a page; Skill 6's own limit for a block is 256
PICTURE_KB = {"hero": 250, "other": 160}  # the web picture limits; the hero is the section with the headline
PHONE_HEIGHT = 844
TAP_PX, TAP_APART_PX = 44, 8
# The public "good" marks. A warning until Trevor makes them a bar: then add the line to failures.
LAB_MARKS = (("load time", "load_seconds", 2.5, " s"), ("page jump", "page_jump", 0.1, ""))
LAB_NOTE = "a lab number from one slowed-down phone load, never a promise about real visitors"
GAPS = [f"{kind}-{side}" for kind in ("margin", "padding")
        for side in ("top", "right", "bottom", "left")] + ["row-gap", "column-gap"]
VOID = set("area base br col embed hr img input link meta source track wbr".split())

MEASURE_JS = r"""(gapNames) => {
  const TARGETS = 'a[href],button,input:not([type="hidden"]),select,textarea,summary,[role="button"]';
  const css = el => getComputedStyle(el);
  const shown = el => {
    if (el.namespaceURI === 'http://www.w3.org/2000/svg') return false;
    if (!el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) return false;
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;
  };
  const boxed = el => {
    while (css(el).display === 'contents') el = el.parentElement;
    return el;
  };
  const box = r => ({left: r.left, top: r.top, right: r.right, bottom: r.bottom});
  const name = el => el.tagName.toLowerCase() + (el.id ? '#' + el.id
    : Array.from(el.classList).slice(0, 2).map(c => '.' + c).join(''));
  const stays = el => {
    for (let n = el; n; n = n.parentElement) {
      const at = css(n).position;
      if (at === 'fixed' || (at === 'sticky' && n.getBoundingClientRect().top < innerHeight)) {
        n.setAttribute('data-design-stays', '');
        return true;
      }
    }
    return false;
  };
  const pen = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  const ink = color => {
    pen.clearRect(0, 0, 1, 1);
    pen.fillStyle = color;
    pen.fillRect(0, 0, 1, 1);
    return Array.from(pen.getImageData(0, 0, 1, 1).data);
  };
  const say = (el, where, st = css(el)) => {
    let opacity = 1;
    for (let n = el; n; n = n.parentElement) opacity *= parseFloat(css(n).opacity);
    return {name: name(el), box: where, size: parseFloat(st.fontSize),
            bold: parseInt(st.fontWeight, 10) >= 700, ink: ink(st.color), opacity: opacity, stays: stays(el)};
  };
  const blockOf = el => {
    while (/^(inline|contents)$/.test(css(el).display)) el = el.parentElement;
    return el;
  };

  const texts = [], blocks = new Map(), range = document.createRange();
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode, el = node.parentElement;
    if (!node.data.trim() || !shown(boxed(el))) continue;
    range.selectNodeContents(node);
    const place = range.getBoundingClientRect();
    if (!place.width) continue;  // a text area's own words are read with the fields below
    texts.push(say(el, box(place)));
    const block = blockOf(el);
    if (!blocks.has(block)) blocks.set(block, []);
    const lines = blocks.get(block);
    for (const word of node.data.matchAll(/\S+/g)) {
      range.setStart(node, word.index);
      range.setEnd(node, word.index + word[0].length);
      const r = range.getClientRects()[0], last = lines[lines.length - 1];
      if (!r) continue;
      const middle = (r.top + r.bottom) / 2;
      if (last && Math.abs(middle - last.middle) < Math.max(r.height, last.height) / 2) last.letters += 1 + word[0].length;
      else lines.push({middle: middle, height: r.height, letters: word[0].length});
    }
  }

  const gaps = [], pictures = [];
  for (const el of [document.body, ...document.body.querySelectorAll('*')]) {
    if (!shown(el)) continue;
    const st = css(el), written = el.computedStyleMap(), where = box(el.getBoundingClientRect());
    for (const side of gapNames) {
      const px = parseFloat(st.getPropertyValue(side));
      if (px && String(written.get(side)) !== 'auto') gaps.push({name: name(el), box: where, side: side, px: px});
    }
    const urls = el.tagName === 'IMG' ? [el.currentSrc || el.src]
      : Array.from(st.backgroundImage.matchAll(/url\("(.*?)"\)/g), m => m[1]);
    for (const url of urls) pictures.push({name: name(el), box: where, url: url});
    if (el.matches('input,select,textarea') && !/^(checkbox|radio|range|color|image)$/.test(el.type)) {
      const left = where.left + el.clientLeft, top = where.top + el.clientTop;  // inside the border
      texts.push(say(el, {left: left, top: top, right: left + el.clientWidth, bottom: top + el.clientHeight},
                     el.placeholder && !el.value ? getComputedStyle(el, '::placeholder') : css(el)));
    }
  }

  // shortcut: an "outline: none" that wins over the page's own ring is not seen; focus each control and
  // compare it before and after if a page is ever built that way.
  const focusRules = [];
  const read = rules => {
    for (const rule of rules) {
      if (rule.selectorText) {
        if (rule.selectorText.includes(':focus')) focusRules.push(rule);
      } else if (rule.cssRules && (!rule.media || matchMedia(rule.media.mediaText).matches)) read(rule.cssRules);
    }
  };
  for (const sheet of document.styleSheets) {
    try { read(sheet.cssRules); } catch (e) { /* a sheet from another host, such as the web fonts */ }
  }
  const every = Array.from(document.querySelectorAll(TARGETS));
  const targets = every.filter(shown).map(el => {
    const st = css(el), r = el.getBoundingClientRect(), where = box(r);
    if (/^(checkbox|radio)$/.test(el.type)) for (const label of el.labels || []) {
      const l = label.getBoundingClientRect();
      where.left = Math.min(where.left, l.left); where.right = Math.max(where.right, l.right);
      where.top = Math.min(where.top, l.top); where.bottom = Math.max(where.bottom, l.bottom);
    }
    let prose = false;
    if (st.display === 'inline') {
      const words = blockOf(el).cloneNode(true);
      words.querySelectorAll('a').forEach(a => a.remove());
      prose = /[\p{L}\p{N}]/u.test(words.textContent);
    }
    const painted = ink(st.backgroundColor)[3] > 0 || st.backgroundImage !== 'none' || parseFloat(st.borderTopWidth) > 0;
    // Any element matches :nth-child(n), so this asks which rules hold once the element has the focus.
    const focused = rule => el.matches(rule.selectorText.replace(/:focus(-visible)?(?!-)/g, ':nth-child(n)'));
    return {name: name(el), box: where, stays: stays(el), prose: prose,
            button: el.matches('button,[role="button"],input[type="submit"],input[type="button"]')
              || (el.tagName === 'A' && st.display !== 'inline' && painted),
            focus: focusRules.filter(focused).map(rule => rule.style.cssText)};
  });

  const h1 = Array.from(document.querySelectorAll('h1')).find(shown);
  return {width: innerWidth, height: innerHeight, page_height: Math.ceil(document.documentElement.scrollHeight),
          texts: texts, gaps: gaps, pictures: pictures, targets: targets,
          blocks: Array.from(blocks, ([el, lines]) => ({
            name: name(el), box: box(el.getBoundingClientRect()), lines: lines.map(line => line.letters)})),
          headline: h1 ? box(h1.getBoundingClientRect()) : null,
          hidden_controls: every.length - targets.length, embeds: document.querySelectorAll('iframe').length};
}"""

LAB_JS = """() => new Promise(done => {
  const seen = {'largest-contentful-paint': [], 'layout-shift': []};
  for (const type of Object.keys(seen))
    new PerformanceObserver(list => seen[type].push(...list.getEntries())).observe({type: type, buffered: true});
  setTimeout(() => {
    const paint = seen['largest-contentful-paint'].pop();
    done({load_seconds: paint ? paint.startTime / 1000 : null,
          page_jump: seen['layout-shift'].filter(s => !s.hadRecentInput).reduce((sum, s) => sum + s.value, 0)});
  }, 1000);
})"""

HIDE_WORDS_CSS = (vp.HIDE_TEXT_CSS
                  + "*,*::before,*::after{transition:none!important;text-decoration-color:transparent!important}"
                  "*::before,*::after,*::marker,*::placeholder{color:transparent!important}")
HIDE_STAYS_CSS = "[data-design-stays]{visibility:hidden!important}"


class CannotCheck(Exception):
    """Something the check needs could not be read or measured; nothing passes."""


def load(name, path):
    if path is None or not Path(path).is_file():
        raise CannotCheck(f"{name} is not installed beside this skill")
    spec = importlib.util.spec_from_file_location("skill71_design_" + name, path)
    module = sys.modules[spec.name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_text(path):
    try:
        return Path(path).read_bytes().decode("utf-8")  # as it is on disk: read_text() drops the CR of a CRLF
    except (OSError, ValueError) as exc:
        raise CannotCheck(f"cannot read {Path(path).name}: {exc}")


# ---- the source: no browser ----------------------------------------------------------------------
class PageReader(HTMLParser):
    """The headings, the pictures and the outermost sections of a page's source."""

    def __init__(self, html):
        super().__init__()
        self.html, self.headings, self.pictures, self.sections = html, [], [], []
        self._open = []  # [tag, hidden, the section it opened]
        self._line_starts = [0] + [m.end() for m in re.finditer("\n", html)]
        self.feed(html)
        self.close()
        self._shut(0, len(html), len(html))

    def _at(self):
        line, column = self.getpos()
        return self._line_starts[line - 1] + column

    def _shut(self, keep, start, end):
        """Close what is open past `keep`. The matching element ends at `end`, any left open in it at `start`."""
        for index in range(len(self._open) - 1, keep - 1, -1):
            section = self._open.pop()[2]
            if section is not None:
                section["end"] = end if index == keep else start

    def handle_starttag(self, tag, attrs):
        attrs = {key: value or "" for key, value in attrs}
        hidden = "hidden" in attrs or tag == "template" or bool(self._open and self._open[-1][1])
        if tag == "img" or (tag == "input" and attrs.get("type", "").lower() == "image"):
            self.pictures.append(attrs)
        if re.fullmatch("h[1-6]", tag) and not hidden:
            self.headings.append([int(tag[1]), ""])
        section = None
        if (tag == "section" or "data-section" in attrs) and not any(item[2] for item in self._open):
            section = {"name": attrs.get("data-section") or attrs.get("id") or str(len(self.sections) + 1),
                       "start": self._at(), "end": len(self.html)}
            self.sections.append(section)
        if tag not in VOID:
            self._open.append([tag, hidden, section])

    def handle_endtag(self, tag):
        index = next((i for i in range(len(self._open) - 1, -1, -1) if self._open[i][0] == tag), None)
        if index is not None:
            start = self._at()
            self._shut(index, start, self.html.find(">", start) + 1 or len(self.html))

    def handle_data(self, data):
        if self.headings and any(re.fullmatch("h[1-6]", tag) and not hidden for tag, hidden, _ in self._open):
            self.headings[-1][1] += data


def source_failures(html):
    """Headings, and what every picture must carry."""
    page, found = PageReader(html), []
    tops = sum(level == 1 for level, _ in page.headings)
    if tops != 1:
        found.append(f"top heading: the page has {tops} h1 headings; it needs exactly one")
    before = 0
    for level, words in page.headings:
        if level > before + 1:
            found.append(f"heading level: h{level} \"{' '.join(words.split())[:60]}\" comes after "
                         + (f"h{before}" if before else "no heading") + f"; h{before + 1} is skipped")
        before = level
    for number, picture in enumerate(page.pictures, 1):
        called = f"picture {number} ({(picture.get('data-image-slot') or picture.get('src', ''))[-60:]})"
        if not picture.get("alt", "").strip():
            found.append(f"alternative text: {called} has none")
        lacks = [side for side in ("width", "height")
                 if not re.fullmatch(r"[1-9]\d*", picture.get(side, "").strip())]
        if lacks:
            found.append(f"picture size: {called} has no {' and no '.join(lacks)}; the page jumps while it loads")
    return found


def code_report(code, skill6):
    """(failures, warnings, facts) of the code Skill 6 will put into code blocks."""
    def size(start, end):
        return len(code[start:end].encode("utf-8"))

    sections = PageReader(code).sections or [{"name": "", "start": 0, "end": len(code)}]
    failures, warnings = [], []
    facts = {"bytes": size(0, None), "sections": []}
    for section in sections:
        held = size(section["start"], section["end"])
        name = f"section {section['name']}" if section["name"] else "the page has no sections to cut between and"
        facts["sections"].append({"section": section["name"], "bytes": held})
        if held > SECTION_KB * KB:
            failures.append(f"section size: {name} is {held / KB:.1f} KB of code; the limit is {SECTION_KB} KB")

    # The installer cuts only where a section starts: the shared style rides with the first section,
    # anything between two sections with the one before it.
    cuts = [0] + [section["start"] for section in sections[1:]] + [None]
    parts = [size(start, end) for start, end in zip(cuts, cuts[1:])]
    blocks, held = 1, 0
    if facts["bytes"] > skill6.MAX_DIRECT_BYTES:
        for part in parts:
            if held and held + part > SECTION_KB * KB:
                blocks, held = blocks + 1, 0
            held += part
    facts["code_blocks"] = blocks
    for section, part in zip(sections, parts):
        if part > skill6.MAX_DIRECT_BYTES:
            warnings.append(f"code block: {'section ' + section['name'] if section['name'] else 'the page'} and what "
                            f"goes in with it are {part / KB:.1f} KB; one code block holds "
                            f"{skill6.MAX_DIRECT_BYTES // KB} KB")

    answer = skill6.classify_page(skill6.derive_page_signals(code), max_direct_bytes=sys.maxsize)
    facts["skill6"] = answer.method.value
    if answer.method is not skill6.PageMethod.DIRECT:
        failures.append(f"Skill 6 method: the page is called {answer.method.value}, not direct, because of "
                        + "; ".join(f"{s['name']} ({s.get('detail', 'no detail')})" for s in answer.signals))
    return failures, warnings, facts


# ---- what was measured: plain Python over it, no browser -----------------------------------------
def design_rules(brand):
    """The client's own scales and limits, from the design foundation."""
    tokens = load("tokens", launch_context.tokens_component_path(SKILL_ROOT))
    spec = json.loads(read_text(Path(tokens.__file__).parents[1] / "foundation.json"))
    try:
        foundation = tokens.resolve_tokens(brand, foundation=True)["foundation"]
    except ValueError as exc:
        raise CannotCheck(f"the brand file: {exc}")
    # The page is measured at the two widths where a fluid size is exactly its phone or its desktop end.
    return {"widths": spec["viewport_px"], "contrast": tokens.contrast, "contrast_limits": spec["contrast"],
            "line_length": foundation["line_length"],
            "sizes": {device: [step[device + "_px"] for step in foundation["type_scale"]]
                      for device in spec["viewport_px"]},
            "gaps": {device: foundation["spacing_px"] + [foundation["section_rhythm"][device]]
                     for device in spec["viewport_px"]}}


def section_at(box, sections):
    middle = (box["top"] + box["bottom"]) / 2
    return next((n for n, section in enumerate(sections, 1) if section["top"] <= middle < section["bottom"]), None)


def on_step(px, steps):
    return any(abs(abs(px) - step) <= 0.1 for step in steps)


def shows_focus(declarations):
    for declaration in declarations.split(";"):
        name, _, value = (part.strip().lower() for part in declaration.partition(":"))
        nothing = r"\bnone\b|^(transparent|initial|unset|inherit)\b"
        if re.match("outline|border", name):  # a width of 0 draws nothing; a shadow may start with one
            nothing += r"|^0(px)?\b"
        if (re.match("outline|border|box-shadow|background|text-decoration", name)
                and not re.search("offset|radius", name) and not re.search(nothing, value)):
            return True
    return False


def text_contrast(text, contrast):
    """The words against the darkest and the lightest of what is behind them, whichever is worse."""
    def on(ground):
        strength = text["ink"][3] / 255 * text["opacity"]
        words = [round(i * strength + g * (1 - strength)) for i, g in zip(text["ink"], ground)]
        return contrast("#%02X%02X%02X" % tuple(words), "#%02X%02X%02X" % tuple(ground))
    return min(on(ground) for ground in text["behind"])


def measured_failures(screens, weights, rules, names):
    """Every failure the measurements show: one line for each element and check, its widths together.
    `names` is what the page's source calls its sections."""
    found = {}

    def note(check, device, item, said):
        sections = screens[device]["sections"]
        number = section_at(item["box"], sections)
        section = names[number - 1] if number and len(names) == len(sections) else number
        element = item["name"] + (f" in section {section}" if section else "")
        found.setdefault((check, element), {}).setdefault(said, []).append(device)

    for device, seen in screens.items():
        for text in seen["texts"]:
            if not on_step(text["size"], rules["sizes"][device]):
                note("text size", device, text, f"{text['size']:g} px is not a step of the type scale")
            large = text["size"] >= 24 or (text["size"] >= 18.66 and text["bold"])
            need = rules["contrast_limits"]["large" if large else "body"]
            ratio = text_contrast(text, rules["contrast"])
            if ratio < need:
                note("contrast", device, text, f"{math.floor(ratio * 100) / 100:g} to 1, needs {need:g} to 1")
        for gap in seen["gaps"]:
            if not on_step(gap["px"], rules["gaps"][device]):
                note("gap", device, gap, f"{gap['side']} {gap['px']:g} px is not a step of the spacing scale")
        limits = rules["line_length"][device]
        low, high = limits["min_characters"], limits["max_characters"]
        for block in seen["blocks"]:
            full = block["lines"][:-1] or block["lines"]  # the last line stops where the words stop
            usual = sum(full) / max(1, len(full))
            # Only running text can be too narrow: words that fill three lines even at the longest measure.
            if usual > high or (usual < low and sum(block["lines"]) >= 3 * high):
                note("line length", device, block, f"{usual:.1f} characters a line, the limits are {low} to {high}")
        hero = section_at(seen["headline"], seen["sections"]) if seen["headline"] else None
        for picture in seen["pictures"]:
            limit = PICTURE_KB["hero" if hero and section_at(picture["box"], seen["sections"]) == hero else "other"]
            weight = weights.get(picture["url"])
            if weight is None:
                note("picture weight", device, picture, "the picture could not be read")
            elif weight > limit * KB:
                note("picture weight", device, picture, f"{weight / KB:.1f} KB, the limit is {limit} KB")

    phone = screens["phone"]
    taps = [target for target in phone["targets"] if not target["prose"]]
    for tap in taps:
        wide, tall = tap["box"]["right"] - tap["box"]["left"], tap["box"]["bottom"] - tap["box"]["top"]
        if min(wide, tall) < TAP_PX - 0.5:
            note("tap target", "phone", tap, f"{wide:.0f} by {tall:.0f} px, needs {TAP_PX} by {TAP_PX} px")
    for one, two in combinations(taps, 2):
        a, b = one["box"], two["box"]
        overlap = {"left": max(a["left"], b["left"]), "top": max(a["top"], b["top"]),
                   "right": min(a["right"], b["right"]), "bottom": min(a["bottom"], b["bottom"])}
        apart = max(overlap["left"] - overlap["right"], overlap["top"] - overlap["bottom"])
        # One inside the other is one place to tap; a stay-on-screen button moves over everything.
        if apart < TAP_APART_PX - 0.5 and overlap not in (a, b) and one["stays"] == two["stays"]:
            note("tap target", "phone", one, f"{max(apart, 0):.0f} px from {two['name']}, needs {TAP_APART_PX} px")

    lines = [f"{check}: {element}: " + "; ".join(f"{said} ({' and '.join(sorted(set(devices), reverse=True))})"
                                                 for said, devices in said_on.items())
             for (check, element), said_on in found.items()]

    bare = sorted({target["name"] for seen in screens.values() for target in seen["targets"]
                   if not any(map(shows_focus, target["focus"]))})
    if bare:
        lines.append("keyboard focus: no visible focus style for " + ", ".join(bare))

    def on_screen(box):
        return (box["top"] >= -0.5 and box["left"] >= -0.5 and box["bottom"] <= phone["height"] + 0.5
                and box["right"] <= phone["width"] + 0.5)
    if not phone["headline"] or not on_screen(phone["headline"]):
        lines.append("first phone screen: it does not hold the headline")
    if not any(target["button"] and on_screen(target["box"]) for target in phone["targets"]):
        lines.append("first phone screen: it does not hold a button")
    return lines


# ---- the browser ---------------------------------------------------------------------------------
def whole_page(page, width, height):
    """The whole page as one picture, taken in bands: Chromium repeats a band taller than 16384 px."""
    whole = Image.new("RGB", (width, height))
    for top in range(0, height, 4000):
        clip = {"x": 0, "y": top, "width": width, "height": min(4000, height - top)}
        whole.paste(Image.open(io.BytesIO(page.screenshot(full_page=True, clip=clip))).convert("RGB"), (0, top))
    return whole


def behind(picture, box):
    """The darkest and the lightest twentieth of what a text box covers."""
    left = min(max(0, int(box["left"])), picture.width - 1)
    top = min(max(0, int(box["top"])), picture.height - 1)
    crop = picture.crop((left, top, max(left + 1, min(picture.width, math.ceil(box["right"]))),
                         max(top + 1, min(picture.height, math.ceil(box["bottom"])))))
    crop = crop.resize((min(crop.width, 64), min(crop.height, 64)), Image.NEAREST)  # takes pixels, mixes none
    counted = sorted(crop.getcolors(64 * 64), key=lambda item: composition.luminance(item[1]))
    colors = [color for count, color in counted for _ in range(count)]
    return [colors[len(colors) // 20], colors[-1 - len(colors) // 20]]


def measure_screen(page, url, width):
    page.set_viewport_size({"width": width, "height": PHONE_HEIGHT})
    page.goto(url, wait_until="load", timeout=vp.LOAD_TIMEOUT_MS)
    page.evaluate(vp.EAGER_JS)
    page.evaluate(vp.SCROLL_JS)
    page.evaluate("() => window.scrollTo({top: 0, behavior: 'instant'})")
    page.evaluate("() => document.fonts.ready.then(() => true)")
    try:
        page.wait_for_function(vp.ALL_IMAGES_LOADED_JS, timeout=vp.LOAD_TIMEOUT_MS)
    except vp.PWTimeout:
        pass  # a picture that never loads has no weight, and that fails by name
    seen = page.evaluate(MEASURE_JS, GAPS)
    seen["sections"] = [section["rect"] for section in page.evaluate(vp.LAYOUT_JS)["sections"]]
    page.add_style_tag(content=HIDE_WORDS_CSS)
    first_screen = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
    page.add_style_tag(content=HIDE_STAYS_CSS)
    whole = whole_page(page, width, max(PHONE_HEIGHT, seen["page_height"]))
    for text in seen["texts"]:
        text["behind"] = behind(first_screen if text["stays"] else whole, text["box"])
    return seen


def lab_reading(context, page, url, width):
    """One load on a phone profile: a slow phone network, a processor four times slower, an empty cache."""
    slow = context.new_cdp_session(page)
    slow.send("Network.enable")
    slow.send("Network.setCacheDisabled", {"cacheDisabled": True})
    slow.send("Network.emulateNetworkConditions", {"offline": False, "latency": 150,
                                                   "downloadThroughput": 1.6e6 / 8, "uploadThroughput": 750e3 / 8})
    slow.send("Emulation.setCPUThrottlingRate", {"rate": 4})
    page.emulate_media(reduced_motion="no-preference")
    page.set_viewport_size({"width": width, "height": PHONE_HEIGHT})
    page.goto(url, wait_until="load", timeout=2 * vp.LOAD_TIMEOUT_MS)
    return page.evaluate(LAB_JS)


def measure(page_path, widths):
    """(screens by device, picture weights by address, lab numbers) of the page in headless Chromium."""
    if vp.sync_playwright is None:
        raise CannotCheck("the page was not measured: Playwright is not installed here")
    url, screens, weights = page_path.resolve().as_uri(), {}, {}
    profile = tempfile.mkdtemp(prefix="skill71-design-")
    try:
        with vp.sync_playwright() as pw:
            # launch_persistent_context, headless: the skill's one way to open a page. Less motion, so
            # nothing is measured while it is still fading in.
            context = pw.chromium.launch_persistent_context(
                profile, headless=True, reduced_motion="reduce",
                viewport={"width": widths["phone"], "height": PHONE_HEIGHT})
            try:
                page = context.pages[0] if context.pages else context.new_page()
                for device, width in widths.items():
                    screens[device] = measure_screen(page, url, width)
                for address in {p["url"] for seen in screens.values() for p in seen["pictures"]}:
                    try:
                        weights[address] = len(vp.resolve_image_bytes(page, address, page_path.resolve().parent))
                    except Exception:  # measured_failures names a picture with no weight
                        pass
                try:
                    lab = lab_reading(context, page, url, widths["phone"])
                except Exception as exc:  # a lab number never fails a page
                    lab = {"not_read": f"{type(exc).__name__}: {exc}"}
            finally:
                context.close()
    except Exception as exc:  # no browser, or one that failed: an unmeasured page never passes
        raise CannotCheck(f"the page was not measured ({type(exc).__name__}: {exc})")
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    return screens, weights, lab


# ---- the check -----------------------------------------------------------------------------------
def lab_report(lab):
    """(the lab part of the report, its warnings)."""
    if "not_read" in lab:
        return {"label": "lab", "note": LAB_NOTE, **lab}, [f"lab: load time and page jump were not read ({lab['not_read']})"]
    warnings = []
    for name, key, mark, unit in LAB_MARKS:
        if lab[key] is None:
            warnings.append(f"lab: {name} was not read")
        elif lab[key] > mark:
            warnings.append(f"lab: {name} {lab[key]:.2f}{unit} is over the public good mark of {mark}{unit}; {LAB_NOTE}")
    return {"label": "lab", "note": LAB_NOTE, "good_marks": {key: mark for _, key, mark, _ in LAB_MARKS}, **lab}, warnings


def check(page_path, brand):
    """The whole report of one built page. It passes only when it was measured and nothing failed."""
    page_path = Path(page_path)
    html = read_text(page_path)
    paste_ready = page_path.with_name("page.txt")
    code_path = paste_ready if page_path.name == "index.html" and paste_ready.is_file() else page_path
    skill6 = load("ghl_method", sibling_skill.skill_file("ghl-install-pages", "tools", "ghl_method.py",
                                                         skill_root=SKILL_ROOT))
    failures, warnings, code = code_report(read_text(code_path), skill6)
    report = {"tool": "validate_design.py", "page": page_path.name, "code_file": code_path.name, "code": code,
              "failures": source_failures(html) + failures, "warnings": warnings, "notes": [], "lab": None,
              "not_measured": None, "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    try:
        rules = design_rules(brand)
        screens, weights, lab = measure(page_path, rules["widths"])
    except CannotCheck as exc:
        report["not_measured"] = str(exc)
    else:
        report["failures"] += measured_failures(screens, weights, rules,
                                                [section["name"] for section in PageReader(html).sections])
        report["lab"], slow = lab_report(lab)
        report["warnings"] += slow
        unseen = screens["phone"]["hidden_controls"]
        if unseen:
            report["notes"].append(f"{unseen} controls are hidden when the page loads (a closed popup, a later "
                                   "stay-on-screen button) and were not measured")
        if screens["phone"]["embeds"]:
            report["notes"].append("what is inside an embedded form or calendar cannot be read from the page")
    report["passed"] = not report["failures"] and not report["not_measured"]
    return report


def print_report(report):
    code = report["code"]
    print(f"CODE: {report['code_file']} is {code['bytes'] / KB:.1f} KB in {len(code['sections'])} sections and "
          f"needs {code['code_blocks']} code block" + ("" if code["code_blocks"] == 1 else "s"))
    lab = report["lab"] or {}
    for name, key, mark, unit in LAB_MARKS:
        if lab.get(key) is not None:
            print(f"LAB: {name} {lab[key]:.2f}{unit} (good is {mark}{unit} or less); {LAB_NOTE}")
    for word, lines in (("NOTE", report["notes"]), ("WARNING", report["warnings"]), ("FAIL", report["failures"])):
        for line in lines:
            print(f"{word}: {line}")
    if report["not_measured"]:
        print(f"CANNOT CHECK: {report['not_measured']}; text sizes, gaps, line length, contrast, tap targets, "
              "focus, the first phone screen and picture weights are unknown")
    print("PASS: the measured design checks" if report["passed"] else
          f"FAIL ({len(report['failures'])} reasons)" if report["failures"] else "NOT PASSED: the page was not measured")


def design_system(run_dir):
    path = run_dir / "intake.json"
    try:
        intake = json.loads(read_text(path)) if path.exists() else {}
        value = intake.get("design_system")
    except (ValueError, AttributeError) as exc:
        raise CannotCheck(f"intake.json is not a JSON object: {exc}")
    if value not in (None, 1, "1", 2, "2"):
        raise CannotCheck(f"intake.json design_system is {value!r}; it is 1 or 2")
    return int(value or 1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--page", type=Path, help="another built page of the run (default responsive-html/index.html)")
    args = parser.parse_args(argv)
    page_path = args.page or args.run_dir / "responsive-html" / "index.html"
    try:
        if not args.run_dir.is_dir():
            raise CannotCheck(f"there is no run folder {args.run_dir}")
        report_path = page_path.with_name(REPORT)
        report_path.unlink(missing_ok=True)  # a check that stops must not leave an old pass behind
        if design_system(args.run_dir) != 2:
            print("not applicable: this run does not use design system 2")
            return 0
        report = check(page_path, vp.load_brand(brand_colors.brand_path(args.run_dir)))
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except (CannotCheck, OSError) as exc:
        print(f"CANNOT CHECK: {exc}")
        return 2
    print_report(report)
    return 0 if report["passed"] else 1 if report["failures"] else 2


if __name__ == "__main__":
    sys.exit(main())

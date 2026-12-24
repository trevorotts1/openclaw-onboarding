#!/usr/bin/env python3
"""Check a built design system 2 page against its conversion plan.

  python3 conversion_check.py <run_dir> [--page FILE]

Reads <run_dir>/conversion-plan.json (conversion_plan.py) and responsive-html/index.html, and fails
the page by name when

- the plan no longer matches the run (page kind, copy form, sections, temperature, ad promise,
  approved copy);
- a numbered section is missing, moved, merged or extra (`data-section`);
- the first section does not hold the ad's promise word for word;
- a menu, a second form, an outside link or any other button competes with the one main action;
  legal links in the footer or the form, and a plain text link to a place on the same page, do not;
- a main button has no approved reassurance line straight under it, sits where the plan has none, or
  a section the plan gives one does not hold exactly one (the stay-on-screen button repeats the main
  button and needs no line of its own);
- a strip or the stay-on-screen button (`data-block`, rules.json) is there without being planned, is
  missing or misplaced, has lost its button, or reads other than its approved lines;
- the form asks for a field the offer does not need, or its button does not say what happens next;
- the first phone screen (390 by 844) does not hold the headline and a button, or the main buttons do
  not share one treatment.

The phone screen is measured in headless Chromium; a page that cannot be measured does not pass. A
form inside an embed cannot be read from the page: that is printed as a NOTE, and the look judges it
from the picture of the open form.

shortcut: words are read from the page's source, so words hidden only by a stylesheet still count;
read them in the browser too if a page is ever built that way.

Exit 0 pass or not applicable (design system 1), 1 fail, 2 something could not be read or measured.
"""
import argparse
import json
import re
import shutil
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conversion_plan as cp  # noqa: E402

RULES = cp.RULES
VOID = set("area base br col embed hr img input link meta source track wbr".split())
SILENT = set("head script style template noscript svg title textarea select".split())
INLINE = set("a abbr b bdi bdo cite code del dfn em font i ins kbd label mark q s small span strong "
             "sub sup time u var wbr".split())
BUTTON_INPUTS = ("submit", "button", "image")

PHONE_JS = r"""() => {
  const ACTIONS = 'a,button,input,[role="button"],[onclick]';
  const seen = el => {
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
      const st = getComputedStyle(n);
      if (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
    }
    return true;
  };
  const stays = el => {
    for (let n = el; n && n.nodeType === 1; n = n.parentElement)
      if (['fixed', 'sticky'].includes(getComputedStyle(n).position)) return true;
    return false;
  };
  const text = el => {
    if (el.tagName === 'INPUT') return el.value;
    const copy = el.cloneNode(true);
    copy.querySelectorAll('[aria-hidden="true"],[hidden],svg,script,style').forEach(n => n.remove());
    return copy.textContent;
  };
  return Array.from(document.querySelectorAll(
      'h1,h2,h3,h4,h5,h6,[data-block],' + ACTIONS)).filter(seen).map(el => {
    const r = el.getBoundingClientRect(), st = getComputedStyle(el);
    return {tag: el.tagName.toLowerCase(), action: el.matches(ACTIONS),
            block: el.getAttribute('data-block'), text: text(el),
            top: r.top, bottom: r.bottom, left: r.left, right: r.right, stays: stays(el),
            look: [st.backgroundColor, st.color, st.borderTopLeftRadius].join(' ')};
  }).filter(i => i.bottom > i.top && i.right > i.left);
}"""


# ---- reading the page ----------------------------------------------------------------------------
class Node:
    def __init__(self, tag, attrs=(), parent=None):
        self.tag, self.parent, self.kids = tag, parent, []
        self.attrs = {name: value or "" for name, value in attrs}

    def up(self):
        node = self
        while node is not None:
            yield node
            node = node.parent

    def down(self):
        """This node and everything in it, in page order."""
        yield self
        for kid in self.kids:
            if isinstance(kid, Node):
                yield from kid.down()

    def hidden(self):
        style = self.attrs.get("style", "").replace(" ", "").lower()
        return "hidden" in self.attrs or "display:none" in style or "visibility:hidden" in style

    def names(self, wanted):
        """True when an attribute of this node or of anything in it names `wanted`."""
        return any(wanted in value for node in self.down() for value in node.attrs.values())


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = self.at = Node("page")

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.at)
        self.at.kids.append(node)
        if tag not in VOID:
            self.at = node

    def handle_startendtag(self, tag, attrs):
        self.at.kids.append(Node(tag, attrs, self.at))

    def handle_endtag(self, tag):
        opened = next((n for n in self.at.up() if n.tag == tag), None)
        if opened is not None and opened.parent is not None:
            self.at = opened.parent

    def handle_data(self, data):
        self.at.kids.append(data)


def read_page(html):
    reader = _Reader()
    reader.feed(html)
    reader.close()
    return reader.root


def flow(node, stops=()):
    """The visible text of `node`, one string per block, with each node of `stops` in its place."""
    out, line = [], []

    def flush():
        text = cp.norm("".join(line))
        line.clear()
        if text:
            out.append(text)

    def read(parent):
        for kid in parent.kids:
            if isinstance(kid, str):
                line.append(kid)
            elif kid.tag in SILENT or kid.hidden() or kid.attrs.get("aria-hidden") == "true":
                continue
            elif kid in stops:
                flush()
                out.append(kid)
            elif kid.tag in INLINE:
                read(kid)
            else:  # a block, or <br>
                line.append(" ") if kid.tag == "br" else flush()
                read(kid)
                kid.tag == "br" or flush()

    read(node)
    flush()
    return out


def label(node):
    if node.tag == "input":
        return cp.norm(node.attrs.get("value") or node.attrs.get("alt") or "")
    return " ".join(flow(node)) or cp.norm(node.attrs.get("aria-label") or node.attrs.get("title") or "")


def key(text):
    """One spelling for a text read from the source and the same text read from the browser."""
    return re.sub(r"\s+", "", cp.norm(text)).casefold()


def is_action(node):
    if node.tag in ("a", "area"):
        return bool(set(node.attrs) - {"id", "name", "class"} or flow(node))
    return (node.tag == "button" or "onclick" in node.attrs
            or node.attrs.get("role") in ("button", "link", "menuitem")
            or (node.tag == "input" and node.attrs.get("type", "").lower() in BUTTON_INPUTS))


# ---- the check -----------------------------------------------------------------------------------
class PageCheck:
    def __init__(self, html, plan, approved):
        self.plan, self.approved, self.failures, self.notes = plan, approved, [], []
        self.root = read_page(html)
        self.nodes = list(self.root.down())
        self.by_id = {n.attrs["id"]: n for n in self.nodes if n.attrs.get("id")}
        self.labels = {key(b["label"]) for b in plan["buttons"]}
        self.place, self.sections = {}, []  # the numbered section each node sits in or after
        self.read_sections()
        self.forms = [n for n in self.nodes if n.tag == "form"
                      or (n.tag == "iframe" and "/widget/" in n.attrs.get("src", ""))]
        self.main_forms = [f for f in self.forms if self.is_main_form(f)]
        self.find_buttons()

    def fail(self, text):
        self.failures.append(text)

    def read_sections(self):
        parents = {child: parent for parent, ids in self.plan["section_children"].items()
                   for child in ids}
        at = None
        for node in self.nodes:
            mark = node.attrs.get("data-section", "").strip()
            if re.search(r"\d", mark) and node.attrs.get("data-block") not in RULES["unnumbered_blocks"]:
                at = parents.get(mark, mark)
                if not self.sections or self.sections[-1][0] != at:
                    self.sections.append((at, node))
            self.place[node] = at

    def part_of(self, node):
        blocks = {block: part for part, block in RULES["part_blocks"].items()}
        return next((blocks[n.attrs["data-block"]] for n in node.up()
                     if n.attrs.get("data-block") in blocks), None)

    # -- the one main action --
    def is_main_form(self, form):
        if self.plan["action"]["type"] != "form":
            return False
        target = self.plan["action"]["target"]
        opened = {n.attrs["data-sl-popup-open"] + "-overlay" for n in self.nodes
                  if "data-sl-popup-open" in n.attrs}
        return (bool(target and form.names(target))
                or any(n.attrs.get("id") in opened for n in form.up())
                or (len(self.forms) == 1 and not (target and form.tag == "iframe")))

    def does_main_action(self, node):
        target, href = self.plan["action"]["target"], node.attrs.get("href", "").strip()
        if target is None:  # recorded as missing, or one checkout per folded level
            return key(label(node)) in self.labels
        if self.plan["action"]["type"] == "checkout":
            same = cp.validate_handoff.norm_url
            return same(href) == same(target)
        if re.match(r"[a-z][a-z0-9+.-]*:|//", href, re.I):
            return target in href
        popup = node.attrs.get("data-sl-popup-open")
        spot = self.by_id.get(popup + "-overlay" if popup else href[1:] if href[:1] == "#" else "")
        return any(target in value for value in node.attrs.values()) or (
            spot is not None and any(form in spot.down() for form in self.main_forms))

    def find_buttons(self):
        shells = {n for form in self.main_forms for n in form.up()
                  if n is form or n.attrs.get("role") == "dialog"}
        page_lines = set(flow(self.root))
        self.main_buttons, self.others = [], []
        for node in self.nodes:
            if not is_action(node) or any(is_action(n) for n in node.parent.up()):
                continue
            text = label(node)
            looks_like_one = (node.tag != "a" or node.attrs.get("role") == "button"
                              or text in page_lines or key(text) in self.labels
                              or re.search(r"(?:^|[\s_-])(?:cta|btn|button)(?=$|[\s_-])",
                                           node.attrs.get("class", ""), re.I) is not None)
            if node.tag != "a" and shells.intersection(node.up()):
                continue  # the form's own send and close controls
            if node.tag == "a" and any(n.attrs.get("data-block") == RULES["question_block"] for n in node.up()):
                continue  # the visitor question's own choices, each a link to the same offer's page for that audience
            if self.does_main_action(node):
                if looks_like_one and not any(n.hidden() for n in node.up()):
                    self.main_buttons.append(node)
            elif not self.is_legal(node, text) and (looks_like_one or not self.stays_here(node)):
                self.others.append((node, text))

    def is_legal(self, node, text):
        spots = [n for n in node.up() if n.tag == "footer" or n.attrs.get("data-block") == "footer"
                 or n in self.main_forms]
        said = " " + " ".join(cp.words(text)) + " "
        return bool(node.tag == "a" and spots and len(said.split()) <= 6
                    and any(f" {word} " in said for word in RULES["legal_words"]))

    def stays_here(self, node):
        href = node.attrs.get("href", "")
        return href.startswith("#") and href[1:] in self.by_id

    def check_actions(self):
        for node, text in self.others:
            self.fail(f"a second action competes with the main one: {text or node.tag!r} "
                      f"({node.attrs.get('href') or 'no link'}) in section {self.place[node]}")
        for form in self.forms:
            if form not in self.main_forms:
                self.fail("a second action competes with the main one: a form that is not the "
                          f"page's own ({form.attrs.get('src') or form.attrs.get('id') or 'no id'})")
        for node in self.nodes:
            if (node.tag in ("nav", "menu")
                    or node.attrs.get("role") in ("navigation", "menu", "menubar")) and any(
                        is_action(n) and not self.is_legal(n, label(n)) for n in node.down()):
                self.fail("the page carries a menu; nothing may compete with the main action")

    # -- buttons and their lines --
    def check_buttons(self):
        lines = {cp.norm(b["reassurance"]) for b in self.plan["buttons"] if b["reassurance"]}
        items = flow(self.root, self.main_buttons)
        for at, item in enumerate(items):
            if not isinstance(item, Node) or self.part_of(item) == "sticky_button":
                continue
            under = items[at + 1:at + 3]
            if not under or under[0] not in lines:
                self.fail(f"the main button {label(item)!r} in section {self.place[item]} has no "
                          "approved reassurance line under it")
            elif len(under) > 1 and under[1] in lines:
                self.fail(f"the main button {label(item)!r} in section {self.place[item]} has more "
                          "than one reassurance line")
        # the last section is left out: its closing band repeats the button, once per folded level
        found = [self.place[n] for n in self.main_buttons if self.part_of(n) is None]
        for section in self.plan["sections"][:-1]:
            has, wants = found.count(section), [b["section"] for b in self.plan["buttons"]].count(section)
            if has != wants:
                self.fail(f"section {section} has {has} main buttons; the plan has {wants}")
        if None in found:
            self.fail("a main button stands before the first section")

    # -- sections, promise and added parts --
    def check_sections(self):
        found = [name for name, _ in self.sections]
        if found != self.plan["sections"]:
            self.fail(f"the page's sections are {found}; the plan's order is {self.plan['sections']}")

    def check_promise(self):
        promise, later = self.plan["ad_promise"], [node for _, node in self.sections[1:]]
        opening = flow(self.sections[0][1], later) if self.sections else []
        if promise and not cp.holds_promise(promise, [i for i in opening if isinstance(i, str)]):
            self.fail(f"the first section does not hold the ad's promise word for word: {promise!r}")

    def check_parts(self):
        for part, block in RULES["part_blocks"].items():
            planned, name = self.plan[part], part.replace("_", " ")
            found = [n for n in self.nodes if n.attrs.get("data-block") == block and not (
                part == "registration_strip" and self.place[n] == self.plan["sections"][-1])]
            if not planned:
                if found:
                    self.fail(f"the page carries a {name} the plan does not have")
                continue
            if len(found) != 1:
                self.fail(f"the plan has one {name}; the page has {len(found)}")
            for node in found:
                after = planned.get("after_section")
                if after and self.place[node] != after:
                    self.fail(f"the {name} comes after section {self.place[node]}, not {after}")
                if part in ("offer_strip", "proof_strip"):
                    lines = planned.get("lines") or flow(read_page(
                        cp.trust_block.render_trust_block(planned["proof"])["html"]))
                    shown = " ".join(i for i in flow(node) if i)
                    if shown != " ".join(lines):
                        self.fail(f"the {name} reads {shown!r}, not its approved words "
                                  f"{' '.join(lines)!r}")
                elif not any(self.part_of(n) == part for n in self.main_buttons):
                    self.fail(f"the {name} holds no main button")

    def check_approved(self):
        used = {b["reassurance"] for b in self.plan["buttons"] if b["reassurance"]}
        try:
            cp.refuse_unapproved("reassurance line", used, self.approved)
            cp.refuse_unapproved("offer strip", (self.plan["offer_strip"] or {}).get("lines", []),
                                 self.approved)
        except cp.PlanError as exc:
            self.fail(str(exc))

    # -- the form --
    def check_form(self):
        for form in self.main_forms:
            if form.tag == "iframe":
                self.notes.append("the form is an embed: its fields and its button are judged from "
                                  "the picture of the open form")
            for node in form.down():
                kind = node.attrs.get("type", "").lower()
                if node.tag == "button" and kind in ("", "submit") or (
                        node.tag == "input" and kind in ("submit", "image")):
                    said = label(node)
                    if " ".join(cp.words(said)) in RULES["form"]["vague_buttons"] + [""]:
                        self.fail(f"the form's button says {said!r}, not what happens next")
                elif node.tag in ("select", "textarea") or (node.tag == "input" and kind not in (
                        "hidden", "checkbox", "button", "reset")):
                    name = cp.field_name(node.attrs.get("name") or node.attrs.get("id") or "?")
                    if name not in self.plan["form"]["fields"]:
                        self.fail(f"the form asks for {name!r}, which the offer does not need")

    # -- the first phone screen --
    def check_phone(self, phone):
        size = RULES["phone_screen"]
        if (phone["width"], phone["height"]) != (size["width"], size["height"]):
            self.fail(f"the phone screen was measured at {phone['width']} by {phone['height']}, "
                      f"not {size['width']} by {size['height']}")
            return

        def on_screen(item):
            return (item["top"] >= -0.5 and item["left"] >= -0.5
                    and item["bottom"] <= size["height"] + 0.5
                    and item["right"] <= size["width"] + 0.5)
        opening = self.sections[0][1] if self.sections else self.root
        headline = next((key(label(n)) for tag in ("h1", "h2") for n in opening.down()
                         if n.tag == tag and flow(n)), None)
        names = {key(label(n)) for n in self.main_buttons}
        buttons = [i for i in phone["items"] if i["action"] and key(i["text"]) in names]
        holds = {
            "headline": headline is not None and any(
                re.fullmatch(r"h\d", i["tag"]) and key(i["text"]) == headline and on_screen(i)
                for i in phone["items"]),
            "button": any(on_screen(i) and not i["stays"] for i in buttons),
            "offer_strip": any(i["block"] == RULES["part_blocks"]["offer_strip"] and on_screen(i)
                               for i in phone["items"])}
        for part in self.plan["first_phone_screen"]:
            if not holds[part]:
                self.fail(f"the first phone screen does not hold the {part.replace('_', ' ')}")
        sticky = self.plan["sticky_button"]
        if not sticky and any(i["stays"] for i in buttons):
            self.fail("a button stays on the screen and the plan has none")
        if sticky and sticky["appears"] == "from_start" and not any(
                i["stays"] and on_screen(i) for i in buttons):
            self.fail("the stay-on-screen button is not there from the start")
        looks = sorted({i["look"] for i in buttons})
        if len(looks) > 1:
            self.fail(f"the main buttons have {len(looks)} treatments, not one: {'; '.join(looks)}")

    def run(self, phone):
        self.check_approved()
        self.check_sections()
        self.check_promise()
        self.check_actions()
        self.check_buttons()
        self.check_parts()
        self.check_form()
        self.check_phone(phone)


def stale(plan, intake):
    """What changed in the run since the plan was written."""
    kind, form = cp.page_kinds.normalize(intake.get("page_kind")), intake.get("copy_version")
    now = {"page_kind": kind, "copy_version": form, "sections": cp.canonical_sections(kind, form),
           "temperature": cp.temperature_of(intake)}
    return [f"the plan is out of date: its {name} is {plan.get(name)!r}, the run's is {value!r}"
            for name, value in now.items() if plan.get(name) != value]


def read_phone(page):
    size = RULES["phone_screen"]
    return {"width": size["width"], "height": size["height"], "items": page.evaluate(PHONE_JS)}


def measure_phone(page_path):
    profile = tempfile.mkdtemp(prefix="skill71-conversion-")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            # launch_persistent_context, headless: the skill's one way to open a page. Less motion,
            # so that nothing is measured while it is still fading in.
            context = pw.chromium.launch_persistent_context(
                profile, headless=True, viewport=dict(RULES["phone_screen"]), reduced_motion="reduce")
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(Path(page_path).resolve().as_uri(), wait_until="load")
                page.evaluate("() => document.fonts.ready.then(() => true)")
                return read_phone(page)
            finally:
                context.close()
    except Exception as exc:  # no browser, or one that failed: an unmeasured page never passes
        raise cp.PlanError(f"the first phone screen was not measured ({type(exc).__name__}: {exc})")
    finally:
        shutil.rmtree(profile, ignore_errors=True)


def check_page(run_dir, html, phone):
    """(every failure of the built page, by name; notes). No failure is a pass."""
    intake = cp.read_json(Path(run_dir) / "intake.json")
    plan = cp.read_json(Path(run_dir) / cp.PLAN_FILE)
    # an ad matched to the page after the plan was written: the page is held to that ad's promise
    plan["ad_promise"] = cp.ad_promise(run_dir, intake)
    check = PageCheck(html, plan, cp.approved_text(run_dir))
    check.run(phone)
    return stale(plan, intake) + check.failures, check.notes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--page", type=Path)
    args = parser.parse_args(argv)
    page_path = args.page or args.run_dir / "responsive-html" / "index.html"
    try:
        if not cp.is_design_system_2(cp.read_json(args.run_dir / "intake.json")):
            print(cp.NOT_APPLICABLE)
            return 0
        html = cp.read_text(page_path)
        failures, notes = check_page(args.run_dir, html, measure_phone(page_path))
    except cp.PlanError as exc:
        print(f"CANNOT CHECK: {exc}")
        return 2
    for line in notes:
        print(f"NOTE: {line}")
    for line in failures:
        print(f"FAIL: {line}")
    print(f"FAIL ({len(failures)} reasons)" if failures else "PASS: the page follows its conversion plan")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

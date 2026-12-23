"""Measured checks of the F63 quiz page: plain Python, no browser and no model.

A quiz is offered to the owner only when it passes these checks and the look-only look (D11):
every screen is drawn with the client's tokens and the shared section styles, every style value is
a token, the text colours contrast, the headings do not skip a level, one result screen and one
clean result link exist for every approved audience tag and the default, no contact form or outside
host or script is present, the answer table beside the script is the one built, and the adding-up
script stays after the screens it reads.
"""
from __future__ import annotations

import html as html_lib
import json
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from ufa.core.contracts import records

from . import rules

HEX_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b")
COLOUR_FN_RE = re.compile(r"\b(?:rgb|rgba|hsl|hsla)\s*\(", re.I)
LENGTH_RE = re.compile(r"(?<![\w-])\d+(?:\.\d+)?(?:px|rem|em|pt|pc|cm|mm|in|vw|vh|vmin|vmax)\b", re.I)
GLOBAL_SELECTOR_RE = re.compile(r"(?:^|[}\s])(?:html|\*)\s*\{", re.I)
REQUIRED_TOKENS = (
    "--sl-color-accent", "--sl-color-ground-light", "--sl-color-ground-dark",
    "--sl-color-on-ground-light", "--sl-color-on-ground-dark", "--sl-font-body", "--sl-font-display",
    "--sl-text-body", "--sl-text-opening", "--sl-leading-body", "--sl-leading-opening",
    "--sl-space-1", "--sl-space-3",
)
FORBIDDEN_HOST_WORDS = ("vercel", "netlify", "cloudflare", "heroku", "github pages", "install_embed",
                        "vercel_embed", "iframe")
SCRIPT_FORBIDDEN = ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket(", "localStorage", "sessionStorage",
                    "document.cookie", "history.pushState(", "javascript:")
SCRIPT_TOOL_WORDS = ("ghl", "skill6", "skill 6", "gohighlevel")
VOID = frozenset(("area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
                  "source", "track", "wbr"))
UNSAFE_TAGS = ("form", "input", "textarea", "select", "iframe", "object", "embed", "img", "video", "audio", "link")


def style_blocks(page_html):
    return "\n".join(re.findall(r"<style\b[^>]*>(.*?)</style>", page_html, re.I | re.S))


def _no_comments(css):
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _no_root(css):
    return re.sub(r":root\s*\{[^}]*\}", "", css, flags=re.S)


def token_definitions(css):
    return {m.group(1): m.group(2).strip() for m in re.finditer(r"(--sl-[a-z0-9-]+)\s*:\s*([^;]+);", css)}


def _hex(value):
    match = re.fullmatch(r"#([0-9A-Fa-f]{6})", str(value or "").strip())
    return "#" + match.group(1).upper() if match else None


def _luminance(code):
    channels = [int(code[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    red, green, blue = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(one, other):
    low, high = sorted((_luminance(one), _luminance(other)))
    return (high + 0.05) / (low + 0.05)


def token_problems(page_html, token_css):
    """Every style value is a token the client's brand defines, and the text colours contrast."""
    problems = []
    style = _no_comments(style_blocks(page_html))
    defs = token_definitions(token_css)
    if not defs:
        return ["the page carries no client tokens (:root variables are missing)"]
    for name in REQUIRED_TOKENS:
        if name not in defs:
            problems.append(f"the client tokens have no {name}")
    used = sorted(set(re.findall(r"var\(\s*(--sl-[a-z0-9-]+)", style)))
    for name in used:
        if name not in defs:
            problems.append(f"the page uses the token {name}, which the client brand does not define")
    no_root = _no_root(style)
    if "!important" in no_root:
        problems.append("the page style carries !important")
    if "@font-face" in no_root:
        problems.append("the page style carries @font-face")
    if GLOBAL_SELECTOR_RE.search(no_root):
        problems.append("the page style carries a global html or * selector")
    for match in re.finditer(r"([^{}]*)\{([^{}]*)\}", no_root):
        for declaration in match.group(2).split(";"):
            if ":" not in declaration:
                continue
            prop, _, value = declaration.partition(":")
            prop, value = prop.strip().lower(), value.strip()
            if not prop or prop.startswith("--"):
                continue
            if HEX_RE.search(value) or COLOUR_FN_RE.search(value):
                problems.append(f"the page style sets {prop} with a raw colour ({value[:60]})")
            if LENGTH_RE.search(value):
                problems.append(f"the page style sets {prop} with a raw size ({value[:60]})")
    for on, ground, what in (("--sl-color-on-ground-light", "--sl-color-ground-light", "text on the light ground"),
                             ("--sl-color-on-ground-dark", "--sl-color-ground-dark", "text on the dark ground")):
        if on in defs and ground in defs:
            one, two = _hex(defs[on]), _hex(defs[ground])
            if one and two:
                ratio = contrast(one, two)
                if ratio < 4.5:
                    problems.append(f"{what} has contrast {ratio:.2f} to 1; 4.5 to 1 is needed")
            else:
                problems.append(f"{what} uses colours that are not plain hex brand values")
    cta = re.search(r"\.sl-cta[^{]*\{([^}]*)\}", no_root)
    accent = _hex(defs.get("--sl-color-accent"))
    if cta and accent:
        label = re.search(r"(?<![-a-z])color\s*:\s*var\(\s*(--sl-[a-z0-9-]+)\s*\)", cta.group(1))
        if not label:
            problems.append("the .sl-cta rule sets no token colour for its label")
        else:
            label_hex = _hex(defs.get(label.group(1)))
            if label_hex:
                ratio = contrast(accent, label_hex)
                if ratio < 4.5:
                    problems.append(f"the button label on the accent colour has contrast {ratio:.2f} to 1; 4.5 to 1 is needed")
            else:
                problems.append("the button label token is not a plain hex brand colour")
    return problems


class _Headings(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.levels, self._stack, self._hidden = [], [], 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        names = {key.lower(): (value or "") for key, value in attrs}
        hidden = "hidden" in names or tag in ("script", "style", "template", "noscript")
        if re.fullmatch(r"h[1-6]", tag) and self._hidden == 0 and "hidden" not in names:
            self.levels.append(int(tag[1]))
        if tag not in VOID:
            self._stack.append((tag, hidden))
            if hidden:
                self._hidden += 1

    def handle_startendtag(self, tag, attrs):
        return

    def handle_endtag(self, tag):
        tag = tag.lower()
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index][0] == tag:
                for name, hidden in self._stack[index:]:
                    if hidden:
                        self._hidden -= 1
                del self._stack[index:]
                break


def heading_problems(page_html):
    reader = _Headings()
    reader.feed(page_html)
    reader.close()
    levels = reader.levels
    problems = []
    tops = levels.count(1)
    if tops != 1:
        problems.append(f"the page has {tops} top headings (h1); it needs exactly one")
    before = 0
    for level in levels:
        if level > before + 1:
            problems.append(f"the page skips a heading level: h{level} comes after "
                            + (f"h{before}" if before else "no heading"))
            break
        before = level
    return problems


def _attrs(text):
    found = {}
    for match in re.finditer(r'([A-Za-z_:][-A-Za-z0-9_:.]*)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', text):
        found[match.group(1).lower()] = html_lib.unescape(match.group(2) if match.group(2) is not None else match.group(3))
    return found


def _script_positions(code, label):
    problems = []
    last_close = code.rfind("</section>")
    starts = [m.start() for m in re.finditer(r"<script\b", code, re.I)]
    if last_close < 0:
        return [f"{label} has no screens"]
    if not starts:
        return [f"{label} carries no adding-up script"]
    if starts[0] < last_close:
        problems.append(f"{label}: the adding-up script stands before the screens it reads; it must stay after the last screen")
    return problems


def link_problems(links_info):
    problems = []
    links = links_info["links"]
    for tag in links_info["order"]:
        link = links.get(tag)
        if not isinstance(link, str):
            problems.append(f"the result for {tag} has no link")
            continue
        parts = urlsplit(link)
        if parts.scheme != "https" or not parts.netloc or "@" in parts.netloc or parts.username is not None:
            problems.append(f"the result link for {tag} is not a plain https page address")
        if parts.query != f"aud={tag}&pick=1" or parts.fragment:
            problems.append(f"the result link for {tag} carries more than the tag and the own-answer mark")
    default = links.get(rules.DEFAULT_KEY)
    parts = urlsplit(default if isinstance(default, str) else "")
    if (parts.scheme != "https" or not parts.netloc or "@" in parts.netloc or parts.username is not None
            or parts.query or parts.fragment):
        problems.append("the default result link is not the default page's plain https address")
    for key, link in links.items():
        if not isinstance(link, str):
            continue
        if re.search(r"@|\b(?:email|phone|first name|last name)\b", link, re.I):
            problems.append(f"the result link for {key} looks like it carries a personal detail")
        if re.search(r"\b\d{7,}\b", link):
            problems.append(f"the result link for {key} carries a personal detail")
        for word in FORBIDDEN_HOST_WORDS:
            if word in link.lower():
                problems.append(f"the result link for {key} names an outside host ({word})")
    return problems


def structure_problems(page_html, paste_ready, questions, links_info, data_table):
    problems = []
    lower = page_html.lower()
    for word in FORBIDDEN_HOST_WORDS:
        if word in lower:
            problems.append(f"the quiz page mentions {word!r}, which is not inside Convert & Flow")
    allowed = set(links_info["links"].values())
    for url in sorted(set(re.findall(r"https?://[^\s\"'<>]+", page_html))):
        if not any(url.startswith(address) for address in allowed):
            problems.append(f"the quiz page carries an address that is not an approved result link ({url[:80]})")
    if "http://" in lower:
        problems.append("the quiz page uses an insecure http address")
    if not isinstance(paste_ready, str) or not paste_ready.strip():
        problems.append("the paste-ready code is empty")
    else:
        if paste_ready.lstrip().lower().startswith(("<!doctype", "<html")):
            problems.append("the paste-ready code is a whole document, not a fragment for a code block")
        if paste_ready not in page_html:
            problems.append("the saved page does not carry the paste-ready code Skill 6 installs")
        problems += _script_positions(paste_ready, "the paste-ready code")
    problems += _script_positions(page_html, "the quiz page")
    for tag in UNSAFE_TAGS:
        if re.search(rf"<\s*{tag}\b", page_html, re.I):
            problems.append(f"the quiz page carries a <{tag}> element; the quiz asks no contact details and shows no outside page")
    if re.search(r"<script\b[^>]*\bsrc\s*=", page_html, re.I):
        problems.append("the quiz page loads an outside script")
    ids = [m.group(1) for m in re.finditer(r'\bid\s*=\s*"([^"]*)"', page_html)]
    twice = sorted({value for value in ids if value and ids.count(value) > 1})
    if twice:
        problems.append("an id is used more than once on the quiz page: " + ", ".join(twice))

    sections = [_attrs(match) for match in re.findall(r"<section\b([^>]*)>", page_html, re.I)]
    if not sections:
        return problems + ["the quiz page has no screens"]
    screen_names, result_keys, question_ids = [], [], []
    for attrs in sections:
        classes = attrs.get("class", "").split()
        name = attrs.get("data-screen")
        if "sl-opening" not in classes:
            problems.append(f"a quiz screen ({name or 'unnamed'}) is not drawn with the sl-opening section styles")
        if not attrs.get("data-block") or not attrs.get("data-section"):
            problems.append(f"a quiz screen ({name or 'unnamed'}) carries no data-block or data-section mark")
        if not name:
            problems.append("a quiz screen names no data-screen")
            continue
        screen_names.append(name)
        if attrs.get("data-result") is not None:
            result_keys.append(attrs["data-result"])
        else:
            question_ids.append(name)
    if len(screen_names) != len(set(screen_names)):
        problems.append("two quiz screens share one name")
    expected_questions = [question["id"] for question in questions]
    if sorted(question_ids) != sorted(expected_questions):
        problems.append(f"the quiz screens {sorted(question_ids)} are not the questions {sorted(expected_questions)}")
    expected_results = [*links_info["order"], rules.DEFAULT_KEY]
    if sorted(result_keys) != sorted(expected_results):
        problems.append(f"the result screens {sorted(result_keys)} are not one for each approved tag and the default")

    anchors = [_attrs(match) for match in re.findall(r"<a\b([^>]*)>", page_html, re.I)]
    result_links = {}
    for attrs in anchors:
        href = attrs.get("href", "")
        if href not in allowed:
            problems.append(f"the quiz page carries a link that is not an approved result link ({href[:80]})")
        key = attrs.get("data-result-link")
        if key:
            result_links.setdefault(key, []).append(href)
    for key in expected_results:
        hrefs = result_links.get(key, [])
        wanted = links_info["links"].get(key)
        if len(hrefs) != 1:
            problems.append(f"the result screen for {key} has {len(hrefs)} result links; it needs exactly one")
        elif hrefs[0] != wanted:
            problems.append(f"the result link for {key} is not its page address")
    if len(anchors) != len(expected_results):
        problems.append(f"the quiz page carries {len(anchors)} links; it needs one for each result screen and no other")

    options, skips = {}, []
    for match in re.findall(r"<button\b([^>]*)>", page_html, re.I):
        attrs = _attrs(match)
        if attrs.get("data-question") and attrs.get("data-option"):
            options.setdefault(attrs["data-question"], []).append(attrs["data-option"])
        elif attrs.get("data-skip"):
            skips.append(attrs["data-skip"])
    for question in questions:
        got = sorted(options.get(question["id"], []))
        wanted = sorted(option["id"] for option in question["options"])
        if got != wanted:
            problems.append(f"question {question['id']} offers {got}, not its answers {wanted}")
        if question["required"] and question["id"] in skips:
            problems.append(f"question {question['id']} is required and carries a skip button")
        if not question["required"] and question["id"] not in skips:
            problems.append(f"question {question['id']} is optional and carries no skip button")

    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", page_html, re.I | re.S)
    data_scripts = [(attrs, body) for attrs, body in scripts if 'type="application/json"' in attrs.lower()]
    logic = [(attrs, body) for attrs, body in scripts if (attrs, body) not in data_scripts]
    if len(data_scripts) != 1:
        problems.append("the quiz page carries no single plain-data answer table")
    else:
        table_attrs, table_body = data_scripts[0]
        if 'id="ufa-quiz-data"' not in table_attrs.replace("'", '"'):
            problems.append("the answer table script carries no ufa-quiz-data id")
        try:
            parsed = json.loads(table_body.strip())
        except ValueError:
            problems.append("the answer table is not readable JSON")
        else:
            if records.canonical(parsed) != records.canonical(data_table):
                problems.append("the answer table on the page is not the table built from the questions and links")
    if len(logic) != 1:
        problems.append(f"the quiz page carries {len(logic)} adding-up scripts; it needs exactly one")
    else:
        attrs, body = logic[0]
        if "src=" in attrs.lower():
            problems.append("the adding-up script loads an outside file")
        low = body.lower()
        for word in SCRIPT_FORBIDDEN:
            if word.lower() in low:
                problems.append(f"the adding-up script uses {word!r}; the choice is made inside the page with no outside call")
        for word in SCRIPT_TOOL_WORDS:
            if word in low:
                problems.append(f"the adding-up script mentions {word!r}; the choice never depends on a Skill 6 tool")
        if "function resolve" not in body:
            problems.append("the adding-up script carries no resolve function")
    return problems


def measured_problems(rendered, questions, links_info, data_table):
    """Every measured check on one rendered quiz: [] when the page passes all of them."""
    page_html = rendered.get("html") if isinstance(rendered, dict) else ""
    paste_ready = rendered.get("paste_ready") if isinstance(rendered, dict) else ""
    token_css = rendered.get("token_css") if isinstance(rendered, dict) else ""
    if not isinstance(page_html, str) or not page_html:
        return ["the quiz page is empty"]
    found = (token_problems(page_html, token_css) + heading_problems(page_html)
             + link_problems(links_info) + structure_problems(page_html, paste_ready, questions, links_info, data_table))
    seen, out = set(), []
    for problem in found:
        text = rules.line(problem, 300)
        if text not in seen:
            seen.add(text)
            out.append(text)
    return out

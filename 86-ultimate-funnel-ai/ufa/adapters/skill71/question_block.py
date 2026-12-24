"""The one question block F61 supplies, added under the page's first section (F22-A5, F22-A9).

The block is plain links with no script, drawn with the page's own tokens and section styles: it
uses only the --sl-* custom properties the page already defines, the section library's own class
names (sl-opening ...), and carries no raw colour and no raw size. The choice links deliberately
carry no `sl-cta`/`button` class: they are not the page's one main action.
"""
from __future__ import annotations

import html as html_lib
import re

QUESTION_CLASSES = ("sl-opening", "sl-opening-inner", "sl-opening-hero", "sl-opening-words", "sl-opening-headline")
ALLOWED_TAGS = ("section", "div", "h2", "p", "a", "style")

_STYLE_RULES = (
    ".sl-question-choices { display: grid; gap: var(--sl-space-3); }",
    ".sl-question-choice { display: inline-block; padding: var(--sl-space-3) var(--sl-space-4); "
    "border-radius: var(--sl-radius-md); background: var(--sl-color-accent); "
    "color: var(--sl-color-on-accent); font-family: var(--sl-font-accent); "
    "font-size: var(--sl-text-lead); line-height: var(--sl-leading-lead); text-align: center; "
    "text-decoration: none; }",
    ".sl-question-choice:focus-visible { outline: var(--sl-space-1) solid var(--sl-color-accent); "
    "outline-offset: var(--sl-space-1); }",
)

RAW_PATTERNS = (
    (re.compile(r"#[0-9a-fA-F]{3,8}\b"), "a raw hex colour"),
    (re.compile(r"\b(?:rgb|rgba|hsl|hsla)\s*\("), "a raw colour function"),
    (re.compile(r"\b\d+(?:\.\d+)?(?:px|rem|em|pt|pc|cm|mm|in|vw|vh|vmin|vmax)\b"), "a raw size"),
    (re.compile(r"!important"), "!important"),
    (re.compile(r"@font-face"), "@font-face"),
)
COLOUR_PROPERTIES = ("color", "background", "background-color", "border", "border-color",
                     "outline", "outline-color", "box-shadow", "fill", "stroke")
SAFE_VALUES = ("none", "inherit", "transparent", "currentcolor", "auto", "0")


def render(question, choices):
    """The block as HTML: the question, one plain link per choice, and token-only styles."""
    links = "\n        ".join(
        '<a class="sl-question-choice" href="%s">%s</a>'
        % (html_lib.escape(str(choice["address"]), quote=True), html_lib.escape(str(choice["label"])))
        for choice in choices)
    return (
        '<section class="sl-opening sl-question" data-block="question-block" data-section="question" '
        'data-ground="ground_light">\n'
        '  <div class="sl-opening-inner sl-opening-hero">\n'
        '    <div class="sl-opening-words">\n'
        '      <h2 class="sl-opening-headline">%s</h2>\n'
        '      <p class="sl-question-choices">\n        %s\n      </p>\n'
        '    </div>\n'
        '  </div>\n'
        '</section>\n'
        '<style>\n%s\n</style>'
    ) % (html_lib.escape(str(question)), links, "\n".join(_STYLE_RULES))


def _style_chunks(block):
    yield from re.findall(r"<style\b[^>]*>(.*?)</style>", block, re.I | re.S)
    for value in re.findall(r'\bstyle\s*=\s*"([^"]*)"', block, re.I):
        yield value


def raw_style_problems(block):
    """Raw colours, raw sizes, !important or a font name: anything not drawn from the page's tokens."""
    problems = []
    for chunk in _style_chunks(block):
        for pattern, what in RAW_PATTERNS:
            if pattern.search(chunk):
                problems.append(f"the block's style carries {what}")
        for prop, value in re.findall(r"([a-zA-Z-]+)\s*:\s*([^;{}]+)", chunk):
            prop, value = prop.lower(), value.strip()
            if prop in COLOUR_PROPERTIES and "var(" not in value and value.lower() not in SAFE_VALUES:
                problems.append(f"the block's style sets {prop} to {value!r}, not one of the page's tokens")
            if prop == "font-family" and "var(--sl-font-" not in value:
                problems.append(f"the block's style names a font ({value!r}), not one of the page's tokens")
    return sorted(set(problems))


def script_problems(block):
    """The block is plain links with no script and no attribute a click could run."""
    problems = []
    if re.search(r"<\s*script\b", block, re.I):
        problems.append("the block carries a <script>")
    if re.search(r"\son[a-z]+\s*=", block, re.I):
        problems.append("the block carries an event handler attribute")
    if re.search(r"javascript\s*:", block, re.I):
        problems.append("the block carries a javascript: address")
    tags = {name.lower() for _, name in re.findall(r"<(/?)([a-zA-Z0-9]+)", block)}
    extra = sorted(tags - set(ALLOWED_TAGS))
    if extra:
        problems.append("the block carries tags other than a section, div, heading, paragraph and link: " + ", ".join(extra))
    for href in re.findall(r'<a\b[^>]*\bhref\s*=\s*"([^"]*)"', block, re.I):
        if not href.startswith("https://"):
            problems.append(f"the block carries a link that is not an https address: {href!r}")
    return problems


def block_problems(block):
    """>=[] when the rendered block is drawn only with tokens and holds no script."""
    return raw_style_problems(block) + script_problems(block)


def tokens_used(block):
    return sorted(set(re.findall(r"var\(\s*(--sl-[a-zA-Z0-9-]+)", block)))


def missing_page_style(page_html, block):
    """What the page does not already carry that the block draws with: tokens and section classes."""
    missing = []
    for token in tokens_used(block):
        if not re.search(re.escape(token) + r"\s*:", page_html):
            missing.append(token)
    for name in QUESTION_CLASSES:
        if name not in page_html:
            missing.append("." + name)
    return missing


def insert_after_first_section(page_html, block):
    """(new html, None) with the block directly under the page's first section, or (None, why not)."""
    first = re.search(r"<section\b[^>]*\bdata-section\s*=\s*[\"'][^\"']+[\"'][^>]*>", page_html, re.I)
    if first is None:
        return None, "the page has no <section> carrying a data-section mark"
    depth = 1
    for tag in re.finditer(r"<(/?)section\b[^>]*>", page_html[first.end():], re.I):
        depth += -1 if tag.group(1) else 1
        if depth == 0:
            at = first.end() + tag.end()
            return page_html[:at] + "\n" + block.strip("\n") + "\n" + page_html[at:], None
    return None, "the first section's closing </section> was not found"

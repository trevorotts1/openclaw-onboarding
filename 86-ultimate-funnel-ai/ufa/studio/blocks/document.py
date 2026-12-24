"""Read a stored page's blocks and edit whole sections without a model (F67).

One scanner over the HTML source, standard library only, keeps exact character
offsets: every block's start and end cut the stored file exactly. An edit changes
only the named block (for a move, the section and the one it swaps with); every
other byte of the stored file is left as it was.
"""
from __future__ import annotations

import re

from ufa.core.contracts.interfaces import Refusal

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
RAWTEXT = {"script", "style", "textarea", "title"}
SKIP_TAGS = {"script", "style", "textarea", "title", "template", "noscript", "svg", "math", "head"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BUTTON_INPUT_TYPES = {"submit", "button", "reset", "image"}
TAG_START = re.compile(r"<(/?)\s*([A-Za-z][A-Za-z0-9:-]*)")
ATTR = re.compile(r"""([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?""")

# Attributes whose value names an element id in the same document.
ID_ATTRS = {"for", "form", "list", "itemref"}
ID_LIST_ATTRS = {"headers", "aria-labelledby", "aria-describedby", "aria-controls", "aria-owns"}


def _tag_end(html, start):
    quote, i = "", start
    while i < len(html):
        ch = html[i]
        if quote:
            if ch == quote:
                quote = ""
        elif ch in ("'", '"'):
            quote = ch
        elif ch == ">":
            return i + 1
        i += 1
    return len(html)


def _attributes(html, start, end):
    """Every attribute of one opening tag with its exact span in `html`."""
    found = []
    for match in ATTR.finditer(html[start:end]):
        name = match.group(1)
        if match.group(2) is not None:
            value, quote, vs, ve = match.group(2), '"', start + match.start(2), start + match.end(2)
        elif match.group(3) is not None:
            value, quote, vs, ve = match.group(3), "'", start + match.start(3), start + match.end(3)
        elif match.group(4) is not None:
            value, quote, vs, ve = match.group(4), None, start + match.start(4), start + match.end(4)
        else:
            value, quote, vs, ve = "", None, None, None
        found.append({"name": name.lower(), "value": value, "quote": quote,
                      "start": start + match.start(1), "end": start + match.end(),
                      "value_start": vs, "value_end": ve})
    return found


def _scan(html):
    """Every element in the source, with exact offsets; well-formed HTML is assumed."""
    elements, stack, pos, number = [], [], 0, 0
    lower = html.lower()
    while pos < len(html):
        if html[pos] != "<":
            nxt = html.find("<", pos)
            pos = len(html) if nxt < 0 else nxt
            continue
        if html.startswith("<!--", pos):
            end = html.find("-->", pos + 4)
            pos = len(html) if end < 0 else end + 3
            continue
        if html.startswith("<![CDATA[", pos):
            end = html.find("]]>", pos + 9)
            pos = len(html) if end < 0 else end + 3
            continue
        if html.startswith("<!", pos) or html.startswith("<?", pos):
            end = html.find(">", pos + 2)
            pos = len(html) if end < 0 else end + 1
            continue
        match = TAG_START.match(html, pos)
        if not match:
            nxt = html.find("<", pos + 1)
            pos = len(html) if nxt < 0 else nxt
            continue
        closing, tag = match.group(1) == "/", match.group(2).lower()
        end = _tag_end(html, match.end())
        if closing:
            index = next((n for n in range(len(stack) - 1, -1, -1) if stack[n]["tag"] == tag), None)
            if index is not None:
                while len(stack) > index + 1:
                    popped = stack.pop()
                    popped["close_start"], popped["end"] = pos, pos
                entry = stack.pop()
                entry["close_start"], entry["end"] = pos, end
            pos = end
            continue
        raw = html[match.end():max(match.end(), end - 1)]
        stripped = raw.rstrip()
        self_closing = stripped.endswith("/")
        attr_end = match.end() + len(stripped) - 1 if self_closing else end - 1
        attrs_list = _attributes(html, match.end(), max(match.end(), attr_end))
        attrs = {}
        for attr in attrs_list:
            attrs[attr["name"]] = attr["value"]
        element = {"n": number, "tag": tag, "attrs": attrs, "attrs_list": attrs_list, "start": pos,
                   "name_end": match.end(), "open_end": end, "close_start": None, "end": None,
                   "depth": len(stack), "parent": stack[-1] if stack else None}
        number += 1
        elements.append(element)
        void = tag in VOID or self_closing
        if void:
            element["end"] = end
        else:
            stack.append(element)
        pos = end
        if tag in RAWTEXT and not void:
            close = lower.find("</" + tag, pos)
            pos = len(html) if close < 0 else close
    while stack:
        entry = stack.pop()
        entry["close_start"], entry["end"] = len(html), len(html)
    return elements


def _ancestors(element):
    parent = element["parent"]
    while parent is not None:
        yield parent
        parent = parent["parent"]


def _looks_like_button(element):
    attrs = element["attrs"]
    if attrs.get("role", "").strip().lower() == "button":
        return True
    for token in attrs.get("class", "").lower().split():
        if token in ("btn", "cta") or "button" in token or token.endswith("-btn") or token.endswith("-cta"):
            return True
    return False


class Document:
    """One parsed page source: its block map and the elements behind each block."""

    def __init__(self, html):
        self.html = html
        self.elements = _scan(html)
        self.body = next((e for e in self.elements if e["tag"] == "body"), None)
        self.blocks, self.by_id, self._element_by_id = [], {}, {}
        self._build_blocks()

    def _in_body(self, element):
        if self.body is None:
            return True
        start = self.body["open_end"]
        end = self.body["close_start"] if self.body["close_start"] is not None else len(self.html)
        return element["start"] >= start and element["end"] <= end

    def _excluded(self, element):
        return element["tag"] in SKIP_TAGS or any(a["tag"] in SKIP_TAGS for a in _ancestors(element))

    @staticmethod
    def _kind(element):
        tag = element["tag"]
        if tag == "section":
            return None if any(a["tag"] == "section" for a in _ancestors(element)) else "section"
        if tag in HEADINGS:
            return "heading"
        if tag == "p":
            return "text"
        if tag == "li":
            return "list_item"
        if tag == "img":
            return "picture"
        if tag == "form":
            return "form"
        if tag == "button":
            return "button"
        if tag == "input" and element["attrs"].get("type", "").strip().lower() in BUTTON_INPUT_TYPES:
            return "button"
        if tag == "a" and _looks_like_button(element):
            return "button"
        return None

    def _build_blocks(self):
        candidates = []
        for element in self.elements:
            if not self._in_body(element) or self._excluded(element):
                continue
            kind = self._kind(element)
            if kind:
                candidates.append((element, kind))
        candidates.sort(key=lambda pair: (pair[0]["start"], pair[0]["depth"]))
        counts = {}
        for element, kind in candidates:
            counts[kind] = counts.get(kind, 0) + 1
            block_id = f"block_{kind}_{counts[kind]}"
            element["_block_id"] = block_id
            self._element_by_id[block_id] = element
        for element, kind in candidates:
            parent_id, parent = None, element["parent"]
            while parent is not None:
                if parent.get("_block_id"):
                    parent_id = parent["_block_id"]
                    break
                parent = parent["parent"]
            block = {"block_id": element["_block_id"], "kind": kind, "parent_id": parent_id,
                     "start": element["start"], "end": element["end"]}
            self.blocks.append(block)
            self.by_id[block["block_id"]] = block

    def block_map(self, page, revision):
        return {"page": page, "revision": revision, "blocks": [dict(block) for block in self.blocks]}

    def block(self, block_id):
        return self.by_id.get(block_id)

    def element_for(self, block_id):
        return self._element_by_id.get(block_id)

    def sections(self):
        return [block for block in self.blocks if block["kind"] == "section" and block["parent_id"] is None]

    def section_label(self, element):
        for number, block in enumerate(self.sections(), 1):
            if block["start"] <= element["start"] < block["end"]:
                section = self._element_by_id[block["block_id"]]
                label = section["attrs"].get("data-section") or section["attrs"].get("id")
                if isinstance(label, str) and label.strip():
                    return label.strip()
                return f"section {number}"
        if element["tag"] == "section":
            label = element["attrs"].get("data-section") or element["attrs"].get("id")
            if isinstance(label, str) and label.strip():
                return label.strip()
        return None

    def _require_section(self, block_id, verb):
        block = self.block(block_id)
        if block is None:
            raise Refusal("There is no block with that block id on this page.")
        if block["kind"] != "section" or block["parent_id"] is not None:
            raise Refusal(f"Only a top-level section can be {verb}.")
        return block


def block_map(html, page, revision):
    """The F64 block map of one stored HTML file."""
    return Document(html).block_map(page, revision)


def _fresh_ids(fragment, taken):
    """The copied fragment with its element ids (and references to them) made unique."""
    element_ids = []
    for element in _scan(fragment):
        for attr in element["attrs_list"]:
            if attr["name"] == "id" and attr["value"] and attr["value"] not in element_ids:
                element_ids.append(attr["value"])
    if not element_ids:
        return fragment
    mapping = {}
    for old in element_ids:
        number = 2
        while f"{old}-{number}" in taken:
            number += 1
        mapping[old] = f"{old}-{number}"
        taken.add(mapping[old])
    replacements = []

    def replace_tokens(value):
        return re.sub(r"\S+", lambda m: mapping.get(m.group(0), m.group(0)), value)

    for element in _scan(fragment):
        for attr in element["attrs_list"]:
            if attr["value_start"] is None:
                continue
            name, value = attr["name"], attr["value"]
            new = value
            if name == "id" and value in mapping:
                new = mapping[value]
            elif name in ID_ATTRS and value in mapping:
                new = mapping[value]
            elif name in ID_LIST_ATTRS:
                new = replace_tokens(value)
            elif name in ("href", "xlink:href") and value.startswith("#") and value[1:] in mapping:
                new = "#" + mapping[value[1:]]
            if new != value:
                replacements.append((attr["value_start"], attr["value_end"], new))
    for start, end, new in sorted(replacements, key=lambda item: item[0], reverse=True):
        fragment = fragment[:start] + new + fragment[end:]
    return fragment


def move_section(html, block_id, direction):
    """Swap a top-level section with the section above or below it."""
    doc = Document(html)
    target = doc._require_section(block_id, "moved")
    element = doc.element_for(block_id)
    sections = doc.sections()
    index = next(n for n, block in enumerate(sections) if block["block_id"] == block_id)
    label = doc.section_label(element) or block_id
    if direction == "up":
        if index == 0:
            raise Refusal("The first section cannot be moved up.")
        left, right = sections[index - 1], sections[index]
        line = f"Moved section {label} up."
    elif direction == "down":
        if index == len(sections) - 1:
            raise Refusal("The last section cannot be moved down.")
        left, right = sections[index], sections[index + 1]
        line = f"Moved section {label} down."
    else:
        raise ValueError(f"unknown direction {direction!r}")
    new_html = (html[:left["start"]] + html[right["start"]:right["end"]] + html[left["end"]:right["start"]]
                + html[left["start"]:left["end"]] + html[right["end"]:])
    return {"html": new_html, "line": line, "component": doc.section_label(element)}


def copy_section(html, block_id):
    """Insert a copy of a top-level section straight after it, with fresh ids."""
    doc = Document(html)
    block = doc._require_section(block_id, "copied")
    element = doc.element_for(block_id)
    taken = {attr["value"] for item in doc.elements for attr in item["attrs_list"]
             if attr["name"] == "id" and attr["value"]}
    fragment = _fresh_ids(html[block["start"]:block["end"]], taken)
    new_html = html[:block["end"]] + fragment + html[block["end"]:]
    label = doc.section_label(element) or block_id
    return {"html": new_html, "line": f"Copied section {label}.", "component": doc.section_label(element)}


def set_hidden(html, block_id, hidden):
    """Mark a section or picture hidden, or show it again, without deleting it."""
    doc = Document(html)
    block = doc.block(block_id)
    if block is None:
        raise Refusal("There is no block with that block id on this page.")
    if block["kind"] not in ("section", "picture"):
        raise Refusal("Only a section or a picture can be hidden or shown.")
    element = doc.element_for(block_id)
    word = block["kind"]
    is_hidden = any(attr["name"] == "hidden" for attr in element["attrs_list"])
    if hidden and is_hidden:
        raise Refusal(f"That {word} is already hidden.")
    if not hidden and not is_hidden:
        raise Refusal(f"That {word} is already shown.")
    opening = html[element["start"]:element["open_end"]]
    if hidden:
        cut = element["name_end"] - element["start"]
        opening = opening[:cut] + " hidden" + opening[cut:]
    else:
        cuts = []
        for attr in element["attrs_list"]:
            if attr["name"] != "hidden":
                continue
            start, end = attr["start"] - element["start"], attr["end"] - element["start"]
            while start > 0 and opening[start - 1] in " \t\r\n":
                start -= 1
            cuts.append((start, end))
        for start, end in sorted(cuts, reverse=True):
            opening = opening[:start] + opening[end:]
    new_html = html[:element["start"]] + opening + html[element["open_end"]:]
    label = doc.section_label(element) or block_id
    name = label if word == "section" else block_id
    line = f"{'Hid' if hidden else 'Showed'} {word} {name}."
    return {"html": new_html, "line": line, "component": doc.section_label(element)}


def _inside_form(element):
    return element["tag"] == "form" or any(a["tag"] == "form" for a in _ancestors(element))


def _way_forward(element):
    """A link or button that moves the visitor on, not a form's own submit or reset."""
    tag, attrs = element["tag"], element["attrs"]
    if tag == "a":
        return bool(attrs.get("href", "").strip()) and _looks_like_button(element)
    if tag == "button":
        kind = (attrs.get("type") or "submit").strip().lower()
        if kind == "reset":
            return False
        return not (_inside_form(element) and kind == "submit")
    if tag == "input":
        kind = (attrs.get("type") or "text").strip().lower()
        if kind in ("submit", "image"):
            return not _inside_form(element)
        return kind == "button"
    return False


def _off_page_link(element):
    href = element["attrs"].get("href", "").strip()
    return element["tag"] == "a" and bool(href) and not href.startswith("#")


def delete_section(html, block_id):
    """Remove a top-level section unless it holds the page's only form or only way forward."""
    doc = Document(html)
    block = doc._require_section(block_id, "deleted")
    element = doc.element_for(block_id)
    forms_total = forms_inside = ways_total = ways_left = 0
    onward, plain = [], []  # links off the page, by button or plain: is each one inside this section?
    ids = [(item["attrs"].get("id"), block["start"] <= item["start"] < block["end"]) for item in doc.elements]
    gone = {name for name, inside in ids if name and inside} - {name for name, inside in ids if not inside}
    for item in doc.elements:
        if not doc._in_body(item) or doc._excluded(item):
            continue
        inside = item["start"] >= block["start"] and item["end"] <= block["end"] and item is not element
        if item["tag"] == "form":
            forms_total += 1
            forms_inside += inside
        elif _way_forward(item):
            href = item["attrs"].get("href", "").strip() if item["tag"] == "a" else ""
            ways_total += 1
            ways_left += not inside and not (href.startswith("#") and href[1:] in gone)
            if not href.startswith("#"):
                onward.append(inside)
        elif _off_page_link(item):
            plain.append(inside)
    if forms_inside and forms_inside == forms_total:
        raise Refusal("This section holds the page's only form; deleting it would leave no way to sign up.")
    # With no form on the page, a jump inside it is no next step; plain links count when no button leads off it.
    links = onward or plain
    if (ways_total and not ways_left) or (not forms_total and links and all(links)):
        raise Refusal("This section holds the page's only way forward; deleting it would leave no next step.")
    new_html = html[:block["start"]] + html[block["end"]:]
    label = doc.section_label(element) or block_id
    return {"html": new_html, "line": f"Deleted section {label}.", "component": doc.section_label(element)}

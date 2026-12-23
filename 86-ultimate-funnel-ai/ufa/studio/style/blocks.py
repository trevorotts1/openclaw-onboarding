"""F68 — a stored page's block map, and the small HTML edits restyle needs.

The block map follows F64's `block-map` shape and F67's rules (top-level sections, headings, text,
list_item, picture, button, form; ids `block_<kind>_<n>`; offsets cutting the stored file exactly).
When F67's `ufa.studio.blocks.document` is present beside this module it is used as it stands; the
same reader here keeps this piece working on its own branch. An edit touches only bytes inside the
named block's opening tag or its inner text, never a byte before `start` or after `end`. Standard
library only; no browser and no DOM.
"""
from __future__ import annotations

import re

try:  # F67's block map when it is in the build branch beside this module.
    from ufa.studio.blocks.document import Document as _F67Document
except ImportError:  # F68's own branch: the same rules below.
    _F67Document = None

ID_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$"
ID_RE = re.compile(ID_PATTERN)
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
        "source", "track", "wbr"}
RAW = {"script", "style", "textarea", "title", "template"}
SKIP_TAGS = {"script", "style", "textarea", "title", "template", "noscript", "svg", "math", "head"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BUTTON_INPUT_TYPES = {"submit", "button", "reset", "image"}
TAG_START = re.compile(r"</?\s*([A-Za-z][A-Za-z0-9:-]*)")
ATTR = re.compile(r"""([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?""")


def _attributes(raw):
    found = {}
    for match in ATTR.finditer(raw):
        value = match.group(2)
        if value is None:
            value = match.group(3) if match.group(3) is not None else match.group(4)
        found[match.group(1).lower()] = value if value is not None else ""
    return found


def tag_end(html, start):
    """Index just past the `>` that closes the tag starting at `start`."""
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


def _looks_like_button(attrs):
    if attrs.get("role", "").strip().lower() == "button":
        return True
    for token in attrs.get("class", "").lower().split():
        if token in ("btn", "cta") or "button" in token or token.endswith("-btn") or token.endswith("-cta"):
            return True
    return False


def _kind(tag, attrs, has_section):
    if tag == "section":
        return None if has_section else "section"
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
    if tag == "input" and attrs.get("type", "").strip().lower() in BUTTON_INPUT_TYPES:
        return "button"
    if tag == "a" and _looks_like_button(attrs):
        return "button"
    return None


def scan(html):
    """Every block of one HTML source in document order, with exact offsets and tag details."""
    lower = html.lower()
    has_body = re.search(r"<body\b", lower) is not None
    in_body, skip_depth = not has_body, 0
    blocks, stack, counters, seen = [], [], {}, set()
    pos = 0
    while pos < len(html):
        lt = html.find("<", pos)
        if lt < 0:
            break
        pos = lt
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
            pos += 1
            continue
        tag = match.group(1).lower()
        closing = html[pos + 1:pos + 2] == "/"
        open_end = tag_end(html, match.end())
        raw = html[match.end():max(match.end(), open_end - 1)]
        if closing:
            index = next((n for n in range(len(stack) - 1, -1, -1) if stack[n]["tag"] == tag), None)
            if index is not None:
                for entry in reversed(stack[index:]):
                    if entry["skip"]:
                        skip_depth -= 1
                    if entry["block"] is not None and blocks[entry["block"]]["end"] is None:
                        blocks[entry["block"]]["end"] = open_end
                del stack[index:]
            if tag == "body" and has_body:
                in_body = False
            pos = open_end
            continue
        self_closing = raw.rstrip().endswith("/")
        attrs = _attributes(raw.rstrip().rstrip("/"))
        if tag == "body" and has_body:
            in_body = True
        skip = skip_depth > 0 or tag in SKIP_TAGS
        has_section = any(entry["tag"] == "section" for entry in stack)
        kind = _kind(tag, attrs, has_section) if in_body and not skip else None
        parent = next((entry["block_id"] for entry in reversed(stack) if entry["block_id"]), None)
        block_index, block_id = None, None
        if kind:
            counters[kind] = counters.get(kind, 0) + 1
            block_id = f"block_{kind}_{counters[kind]}"
            if block_id in seen:
                raise ValueError(f"the block id {block_id!r} appears twice in the page")
            seen.add(block_id)
            blocks.append({"block_id": block_id, "kind": kind, "parent_id": parent, "start": pos,
                           "end": None, "tag": tag, "open_end": open_end, "attrs": attrs})
            block_index = len(blocks) - 1
        is_void = tag in VOID or self_closing
        if kind and is_void:
            blocks[block_index]["end"] = open_end
        if not is_void:
            stack.append({"tag": tag, "block_id": block_id, "block": block_index, "skip": skip})
            if skip:
                skip_depth += 1
        pos = open_end
        if tag in RAW and not self_closing:
            close = lower.find("</" + tag, pos)
            pos = len(html) if close < 0 else close
    for entry in stack:
        if entry["block"] is not None and blocks[entry["block"]]["end"] is None:
            blocks[entry["block"]]["end"] = len(html)
    return blocks


def check_map(blocks):
    """Raise ValueError unless `blocks` is a valid F64 block list."""
    seen, previous = set(), -1
    for block in blocks:
        if set(block) != {"block_id", "kind", "parent_id", "start", "end"}:
            raise ValueError("a block carries only block_id, kind, parent_id, start and end")
        if not ID_RE.fullmatch(str(block["block_id"])) or block["block_id"] in seen:
            raise ValueError(f"block id {block['block_id']!r} is not unique and opaque")
        if block["kind"] not in ("section", "heading", "text", "list_item", "picture", "button", "form"):
            raise ValueError(f"block {block['block_id']!r} has an unknown kind")
        if block["start"] < previous or block["end"] < block["start"]:
            raise ValueError("blocks are ordered by start offset and end at or after start")
        seen.add(block["block_id"])
        previous = block["start"]
    for block in blocks:
        if block["parent_id"] is not None and block["parent_id"] not in seen:
            raise ValueError(f"parent {block['parent_id']!r} is not a block of this map")
    return blocks


def block_map(html, page, revision):
    """The F64 `block-map` shape for one stored HTML source."""
    if _F67Document is not None:
        mapping = _F67Document(html).block_map(page, revision)
        return {"page": page, "revision": revision,
                "blocks": check_map([dict(block) for block in mapping["blocks"]])}
    blocks = [{"block_id": b["block_id"], "kind": b["kind"], "parent_id": b["parent_id"],
               "start": b["start"], "end": b["end"]} for b in scan(html)]
    return {"page": page, "revision": revision, "blocks": check_map(blocks)}


def locate(html, block_id):
    """The one block named by `block_id`, or None when it is not there."""
    if _F67Document is not None:
        doc = _F67Document(html)
        block = doc.block(block_id)
        if block is None:
            return None
        element = doc.element_for(block_id)
        return {**dict(block), "tag": element["tag"], "open_end": element["open_end"],
                "attrs": dict(element["attrs"])}
    exact = [block for block in scan(html) if block["block_id"] == block_id]
    return exact[0] if len(exact) == 1 else None


# ---- opening tag attributes, kept byte for byte where untouched ------------------------------------
def _attr_spans(tag_text):
    match = TAG_START.match(tag_text)
    if not match:
        return []
    close = len(tag_text) - 1
    while close > 0 and tag_text[close] != ">":
        close -= 1
    end = close
    if tag_text[:end].rstrip().endswith("/"):
        end = tag_text.rfind("/", match.end(), end)
    found, i = [], match.end()
    while i < end:
        while i < end and tag_text[i].isspace():
            i += 1
        if i >= end:
            break
        name_start = i
        while i < end and not tag_text[i].isspace() and tag_text[i] not in "=/>":
            i += 1
        name = tag_text[name_start:i]
        if not name:
            i += 1
            continue
        name_end = i
        while i < end and tag_text[i].isspace():
            i += 1
        value, value_start, value_end, quote = None, None, None, None
        if i < end and tag_text[i] == "=":
            i += 1
            while i < end and tag_text[i].isspace():
                i += 1
            if i < end and tag_text[i] in ("'", '"'):
                quote = tag_text[i]
                value_start = i
                i += 1
                inner_start = i
                while i < end and tag_text[i] != quote:
                    i += 1
                value = tag_text[inner_start:i]
                if i < end:
                    i += 1
                value_end = i
            else:
                value_start = i
                while i < end and not tag_text[i].isspace() and tag_text[i] != ">":
                    i += 1
                value = tag_text[value_start:i]
                value_end = i
        found.append({"name": name.lower(), "name_start": name_start, "name_end": name_end,
                      "value": value, "value_start": value_start, "value_end": value_end, "quote": quote})
    return found


def attrs_of(tag_text):
    """{lower-case name: value} of one opening tag."""
    return {item["name"]: (item["value"] if item["value"] is not None else "")
            for item in _attr_spans(tag_text)}


def get_attr(tag_text, name):
    for item in _attr_spans(tag_text):
        if item["name"] == name.lower():
            return item["value"] if item["value"] is not None else ""
    return None


def _escape(value):
    return str(value).replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")


def set_attr(tag_text, name, value):
    name = name.lower()
    item = next((one for one in _attr_spans(tag_text) if one["name"] == name), None)
    if item is not None:
        if item["value_start"] is not None:
            return tag_text[:item["value_start"]] + '"' + _escape(value) + '"' + tag_text[item["value_end"]:]
        return tag_text[:item["name_end"]] + '="' + _escape(value) + '"' + tag_text[item["name_end"]:]
    close = len(tag_text) - 1
    while close > 0 and tag_text[close] != ">":
        close -= 1
    insert = close
    if tag_text[:insert].rstrip().endswith("/"):
        insert = tag_text.rfind("/", 0, insert)
    return tag_text[:insert] + f' {name}="{_escape(value)}"' + tag_text[insert:]


def remove_attr(tag_text, name):
    while True:
        item = next((one for one in _attr_spans(tag_text) if one["name"] == name.lower()), None)
        if item is None:
            return tag_text
        start = item["name_start"]
        while start > 0 and tag_text[start - 1].isspace():
            start -= 1
        end = item["value_end"] if item["value_end"] is not None else item["name_end"]
        tag_text = tag_text[:start] + tag_text[end:]


def _declarations(style):
    declarations = []
    for part in (style or "").split(";"):
        part = part.strip()
        if not part:
            continue
        name, sep, value = part.partition(":")
        if sep and name.strip():
            declarations.append([name.strip().lower(), value.strip()])
    return declarations


def _style_text(declarations):
    return "; ".join(f"{name}: {value}" for name, value in declarations)


def get_style_decl(tag_text, name):
    for key, value in _declarations(get_attr(tag_text, "style") or ""):
        if key == name.lower():
            return value
    return None


def set_style_decl(tag_text, name, value):
    declarations = _declarations(get_attr(tag_text, "style") or "")
    name = name.lower()
    for item in declarations:
        if item[0] == name:
            item[1] = value
            break
    else:
        declarations.append([name, value])
    return set_attr(tag_text, "style", _style_text(declarations))


def remove_style_decl(tag_text, name):
    declarations = [item for item in _declarations(get_attr(tag_text, "style") or "")
                    if item[0] != name.lower()]
    if declarations:
        return set_attr(tag_text, "style", _style_text(declarations))
    return remove_attr(tag_text, "style")


def replace_open_tag(html, block, new_tag):
    return html[:block["start"]] + new_tag + html[block["open_end"]:]


def inner_range(html, block):
    """(start, end) of the bytes between the opening and closing tag, or None for a void tag."""
    opening = html[block["start"]:block["open_end"]]
    if block["open_end"] >= block["end"] or opening.rstrip().endswith("/>"):
        return None
    close = html.rfind("</", block["open_end"], block["end"])
    if close < block["open_end"]:
        return None
    return block["open_end"], close


def find_anchor(html, start, end):
    """(tag_start, open_end) of the first `<a ...>` between start and end, or None."""
    match = re.search(r"<a\b", html[start:end], re.I)
    if not match:
        return None
    tag_start = start + match.start()
    return tag_start, tag_end(html, start + match.end())

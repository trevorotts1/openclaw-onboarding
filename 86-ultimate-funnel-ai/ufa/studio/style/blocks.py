"""F68 — a stored page's block map, and the small HTML edits restyle needs.

The block map follows F64's `block-map` shape and F67's rules (top-level sections, headings, text,
list_item, picture, button, form; ids `block_<kind>_<n>`; offsets cutting the stored file exactly).
It reads the stored page through F67's one reader in `ufa.studio.blocks.document`. An edit touches
only bytes inside the named block's opening tag or its inner text, never a byte before `start` or
after `end`. Standard library only; no browser and no DOM.
"""
from __future__ import annotations

import re

from ufa.studio.blocks.document import Document

ID_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$"
ID_RE = re.compile(ID_PATTERN)
TAG_START = re.compile(r"</?\s*([A-Za-z][A-Za-z0-9:-]*)")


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
    mapping = Document(html).block_map(page, revision)
    return {"page": page, "revision": revision,
            "blocks": check_map([dict(block) for block in mapping["blocks"]])}


def locate(html, block_id):
    """The one block named by `block_id`, or None when it is not there."""
    doc = Document(html)
    block = doc.block(block_id)
    if block is None:
        return None
    element = doc.element_for(block_id)
    return {**dict(block), "tag": element["tag"], "open_end": element["open_end"],
            "attrs": dict(element["attrs"])}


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

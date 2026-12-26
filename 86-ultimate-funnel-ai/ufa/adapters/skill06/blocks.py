"""The code block rule (F25): cut one stored revision's paste-ready code into named code blocks.

One pure function, no model, no I/O. It cuts only between the top-level parts of the code and moves
nothing: the blocks joined in order give back the exact bytes they were planned from.
"""
from __future__ import annotations

import hashlib
import re
from html import unescape

from ufa.core.contracts.interfaces import Refusal

TARGET_BYTES = 180 * 1024  # the cut aims at 180 KB a block
MAX_BLOCK_BYTES = 256 * 1024  # Skill 6's own MAX_DIRECT_BYTES
RAW_TAGS = frozenset(("script", "style", "textarea", "title"))
VOID_TAGS = frozenset(("area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
                       "param", "source", "track", "wbr"))
NON_VISIBLE = frozenset(("style", "script", "asset", "comment", "space"))


class BlockPlanError(Refusal):
    """The code cannot be cut into code blocks; nothing was installed."""
    code = "invalid_input"


def _sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _tag_end(code, pos):
    """Index just after the '>' of a tag whose name ends at `pos`, honouring quoted attributes."""
    quote = None
    i = pos
    n = len(code)
    while i < n:
        ch = code[i]
        if quote:
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == ">":
            return i + 1
        i += 1
    raise BlockPlanError("a top-level tag is not closed")


def _open_tag(code, j):
    """(closing, tag, self_closing, name_end) for a '<' at j, or None when it is not a tag."""
    m = re.match(r"<\s*(/?)\s*([A-Za-z][A-Za-z0-9:-]*)", code[j:])
    if not m:
        return None
    closing = m.group(1) == "/"
    tag = m.group(2).lower()
    end = _tag_end(code, j + m.end())
    self_closing = (not closing) and (code[end - 2:end - 1] == "/" or tag in VOID_TAGS)
    return closing, tag, self_closing, end


def _find_close(code, tag, pos):
    """End index of the matching close tag for `tag`, honouring nesting of the same tag."""
    close_re = re.compile(r"</\s*" + re.escape(tag) + r"\s*>", re.I)
    depth = 1
    i = pos
    n = len(code)
    while i < n:
        j = code.find("<", i)
        if j < 0:
            break
        if code.startswith("<!--", j):
            k = code.find("-->", j + 4)
            if k < 0:
                raise BlockPlanError(f"a comment inside <{tag}> is not closed")
            i = k + 3
            continue
        parsed = _open_tag(code, j)
        if parsed is None:
            i = j + 1
            continue
        closing, t, self_closing, end = parsed
        if not closing and not self_closing and t in RAW_TAGS:
            if t == tag:
                depth += 1
            m = close_re.search(code, end) if t == tag else re.search(r"</\s*" + re.escape(t) + r"\s*>", code[end:], re.I)
            if not m:
                raise BlockPlanError(f"a top-level <{t}> is not closed")
            i = m.end() if t == tag else end + m.end()
            continue
        if closing and t == tag:
            depth -= 1
            if depth == 0:
                return end
        elif not closing and t == tag:
            depth += 1
        i = end
    raise BlockPlanError(f"a top-level <{tag}> is not closed")


def _top_level_parts(code):
    """Split `code` into top-level slices whose concatenation is `code` exactly."""
    parts = []
    n = len(code)
    i = 0

    def add(start, end, kind, tag=None, ident=None):
        parts.append({"start": start, "end": end, "kind": kind, "tag": tag, "id": ident, "text": code[start:end]})

    while i < n:
        j = code.find("<", i)
        if j < 0:
            add(i, n, "text")
            break
        if j > i:
            add(i, j, "text")
        if code.startswith("<!--", j):
            k = code.find("-->", j + 4)
            if k < 0:
                raise BlockPlanError("a top-level comment is not closed")
            add(j, k + 3, "comment")
            i = k + 3
            continue
        if code.startswith("<![CDATA[", j):
            k = code.find("]]>", j + 9)
            if k < 0:
                raise BlockPlanError("a top-level CDATA part is not closed")
            add(j, k + 3, "asset")
            i = k + 3
            continue
        if code.startswith("<!", j) or code.startswith("<?", j):
            k = code.find(">", j + 2)
            if k < 0:
                raise BlockPlanError("a top-level declaration is not closed")
            add(j, k + 1, "asset")
            i = k + 1
            continue
        parsed = _open_tag(code, j)
        if parsed is None:
            add(j, j + 1, "text")
            i = j + 1
            continue
        closing, tag, self_closing, end = parsed
        if closing:
            raise BlockPlanError(f"a closing </{tag}> stands with no opening tag")
        if self_closing:
            add(j, end, _kind_of(tag, code[j:end]))
            i = end
            continue
        if tag in RAW_TAGS:
            m = re.compile(r"</\s*" + re.escape(tag) + r"\s*>", re.I).search(code, end)
            if not m:
                raise BlockPlanError(f"a top-level <{tag}> is not closed")
            add(j, m.end(), _kind_of(tag, code[j:end]))
            i = m.end()
            continue
        close_at = _find_close(code, tag, end)
        add(j, close_at, _kind_of(tag, code[j:end]))
        i = close_at

    # classify text and attach the id of the part for clear refusals
    for part in parts:
        if part["kind"] == "text":
            part["kind"] = "visible" if unescape(part["text"]).strip() else "space"
        if part["kind"] not in ("space", "comment", "asset"):
            m = re.search(r"(?<![-\w:])id\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", part["text"], re.I)
            if m:
                part["id"] = next((g for g in m.groups() if g), None)
    assert "".join(p["text"] for p in parts) == code
    return parts


def _kind_of(tag, opening):
    if tag == "style":
        return "style"
    if tag == "link":
        rel = re.search(r"\brel\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", opening, re.I)
        value = " ".join(g for g in rel.groups() if g).lower() if rel else ""
        return "style" if "stylesheet" in value else "asset"
    if tag == "script":
        return "script"
    if tag in ("meta", "base"):
        return "asset"
    return "visible"


def _masked_markup(code):
    """`code` with the inside of script/style parts blanked, so attribute scans see markup only."""
    out = []
    i = 0
    n = len(code)
    while i < n:
        j = code.find("<", i)
        if j < 0:
            out.append(code[i:])
            break
        out.append(code[i:j])
        if code.startswith("<!--", j):
            k = code.find("-->", j + 4)
            k = n if k < 0 else k + 3
            out.append(" " * (k - j))
            i = k
            continue
        parsed = _open_tag(code, j)
        if parsed is None:
            out.append(code[j])
            i = j + 1
            continue
        closing, tag, self_closing, end = parsed
        if not closing and not self_closing and tag in RAW_TAGS:
            m = re.compile(r"</\s*" + re.escape(tag) + r"\s*>", re.I).search(code, end)
            stop = m.end() if m else n
            out.append(code[j:end])
            out.append(" " * max(0, stop - end))
            i = stop
            continue
        out.append(code[j:end])
        i = end
    return "".join(out)


def _duplicate_ids(code):
    ids = re.findall(r"(?<![-\w:])id\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", _masked_markup(code), re.I)
    seen, twice = set(), []
    for groups in ids:
        value = next((g for g in groups if g), "")
        if not value:
            continue
        if value in seen and value not in twice:
            twice.append(value)
        seen.add(value)
    return twice


def _raw_text_chunks(code):
    """The raw text between tags outside script/style/comment contents, in order."""
    i = 0
    n = len(code)
    while i < n:
        j = code.find("<", i)
        if j < 0:
            yield code[i:]
            break
        if j > i:
            yield code[i:j]
        if code.startswith("<!--", j):
            k = code.find("-->", j + 4)
            i = n if k < 0 else k + 3
            continue
        parsed = _open_tag(code, j)
        if parsed is None:
            yield code[j]
            i = j + 1
            continue
        closing, tag, self_closing, end = parsed
        if not closing and not self_closing and tag in RAW_TAGS:
            m = re.compile(r"</\s*" + re.escape(tag) + r"\s*>", re.I).search(code, end)
            i = m.end() if m else n
            continue
        i = end


def visible_text(code):
    """The words a visitor sees in `code`: tags and script/style contents stripped, entities decoded."""
    pieces = [unescape(chunk) for chunk in _raw_text_chunks(code)]
    return re.sub(r"\s+", " ", " ".join(pieces)).strip()


def _marker_for(block_code, page_text, earlier=None):
    """Words that stand literally in `block_code` and are seen only once on the whole page, or None.
    When the page's earlier code is given, words a visitor already saw in it are picked only after new ones."""
    own_text = visible_text(block_code)
    earlier_text = visible_text(earlier) if earlier else ""

    def only_here(words):
        return words in own_text and page_text.find(words) == page_text.rfind(words)

    def choice(fresh):
        for chunk in _raw_text_chunks(block_code):
            raw = chunk.strip()
            if not raw or not re.search(r"[A-Za-z0-9]{2,}", raw):
                continue
            collapsed = re.sub(r"\s+", " ", raw)
            marker = collapsed[:120].rstrip()
            if (not (fresh and marker in earlier_text) and unescape(collapsed) == collapsed
                    and collapsed in block_code and only_here(marker)):
                return marker
            for word in re.findall(r"[A-Za-z0-9][A-Za-z0-9'’_-]{2,}", raw):
                if (not (fresh and word in earlier_text) and word in block_code
                        and unescape(word) == word and only_here(word)):
                    return word
        return None

    if earlier_text:
        return choice(True) or choice(False)
    return choice(False)


def _part_label(part, number):
    if part["id"]:
        return f"{part['tag'] or 'text'} part {number} (id {part['id']!r})"
    return f"{part['tag'] or 'text'} part {number}"


def plan_blocks(code, page_key, existing_blocks=0, *, earlier=None):
    """Return the code block plan for one stored revision's paste-ready code.

    `existing_blocks` is how many code blocks the page already holds. A plan with fewer blocks is
    refused: no Skill 6 operation removes a code block. `earlier` is the code the page holds now:
    each block's marker prefers words that were not in it, so a stale draft cannot show the marker.
    Each block dict carries name, place, bytes, sha256, marker and code.
    """
    if not isinstance(code, str) or not code.strip():
        raise BlockPlanError("the paste-ready code is empty")
    if not isinstance(page_key, str) or not re.match(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$", page_key):
        raise BlockPlanError(f"{page_key!r} is not a page key")
    if not isinstance(existing_blocks, int) or isinstance(existing_blocks, bool) or existing_blocks < 0:
        raise BlockPlanError("the number of blocks the page already holds must be a whole number")

    parts = _top_level_parts(code)
    for duplicate in _duplicate_ids(code):
        raise BlockPlanError(f"the id {duplicate!r} is used more than once on the page")

    first_visible = next((n for n, p in enumerate(parts) if p["kind"] == "visible"), None)
    if first_visible is None:
        raise BlockPlanError("the page holds no words a visitor can see")
    for n, part in enumerate(parts):
        if part["kind"] == "style" and n > first_visible:
            raise BlockPlanError(f"style part {n + 1} stands after the first section; every style part must come before it")
    for n, part in enumerate(parts):
        size = len(part["text"].encode("utf-8"))
        if size > MAX_BLOCK_BYTES:
            raise BlockPlanError(
                f"{_part_label(part, n + 1)} is {size} bytes, over 256 KB; one part cannot be placed in a code block")

    leading, units = [], []
    for part in parts:
        if part["kind"] in NON_VISIBLE:
            if units:
                units[-1].append(part)
            else:
                leading.append(part)
        else:
            units.append([part])

    def bytes_of(items):
        return sum(len(p["text"].encode("utf-8")) for p in items)

    if not units:
        raise BlockPlanError("the page holds no section with words a visitor can see")

    raw_blocks, current = [], []
    for unit in units:
        if not current:
            current = list(leading) + unit
            continue
        unit_bytes, visible_bytes = bytes_of(unit), len(unit[0]["text"].encode("utf-8"))
        if visible_bytes > TARGET_BYTES:
            raw_blocks.append(current)
            current = list(unit)
        elif bytes_of(current) + unit_bytes <= TARGET_BYTES:
            current.extend(unit)
        else:
            raw_blocks.append(current)
            current = list(unit)
    if current:
        raw_blocks.append(current)

    # parts that trail the last section stay with it; leading parts cannot be left without a block
    blocks, page_text = [], visible_text(code)
    for place, items in enumerate(raw_blocks, 1):
        text = "".join(p["text"] for p in items)
        size = len(text.encode("utf-8"))
        if size > MAX_BLOCK_BYTES:
            where = ", ".join(_part_label(p, i + 1) for i, p in enumerate(items) if len(p["text"].encode("utf-8")) > TARGET_BYTES) or "the block together"
            raise BlockPlanError(f"block {place} would be {size} bytes, over 256 KB ({where}); a section cannot be split")
        marker = _marker_for(text, page_text, earlier)
        if marker is None:
            raise BlockPlanError(f"block {place} has no words that appear only once on the page")
        blocks.append({"name": f"{page_key}-b{place:02d}", "place": place, "bytes": size,
                       "sha256": _sha256(text), "marker": marker, "code": text})

    if len(blocks) < existing_blocks:
        raise BlockPlanError(
            f"the page already holds {existing_blocks} code blocks and this revision plans {len(blocks)}; "
            "no operation removes a code block, so the change stops")
    assert "".join(b["code"] for b in blocks) == code
    return {"page_key": page_key, "blocks": blocks, "existing_blocks": existing_blocks}


def public_blocks(plan):
    """The plan as it is stored with the revision: name, place, bytes and hash of each block."""
    return [{k: b[k] for k in ("name", "place", "bytes", "sha256")} for b in plan["blocks"]]

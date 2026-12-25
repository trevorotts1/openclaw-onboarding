"""Where the words a visitor can see sit in a stored page, and how a words-only change is planned.

One pass over the HTML source, standard library only, keeping exact character offsets. No browser and
no DOM: a tag, an attribute, a comment, a script, a style block, a template, a hidden element and a
form control's own text are never visible text. A run is one text node a visitor can see. Neighbouring
runs separated only by inline markup belong to one group, such as the runs of a headline with one word
in another colour.
"""
from __future__ import annotations

import json
import re

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
INLINE = {"a", "abbr", "b", "bdi", "bdo", "cite", "code", "data", "del", "dfn", "em", "font", "i", "ins", "kbd",
          "mark", "q", "rp", "rt", "ruby", "s", "samp", "small", "span", "strong", "sub", "sup", "time", "u", "var"}
EXCLUDED_TAGS = {"script", "style", "textarea", "title", "template", "noscript", "head", "option", "select", "svg"}
RAWTEXT = {"script", "style", "textarea", "title"}
TAG_START = re.compile(r"</?\s*([A-Za-z][A-Za-z0-9:-]*)")
ATTR = re.compile(r"""([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?""")
TOKENS = re.compile(r"\s+|\S+")
WORDS = re.compile(r"\S+")


def _attributes(raw):
    found = {}
    for match in ATTR.finditer(raw):
        value = match.group(2)
        if value is None:
            value = match.group(3) if match.group(3) is not None else match.group(4)
        found[match.group(1).lower()] = value if value is not None else ""
    return found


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


def _hidden(attrs):
    if "hidden" in attrs or "inert" in attrs:
        return True
    if attrs.get("aria-hidden", "").strip().lower() == "true":
        return True
    style = attrs.get("style", "").replace(" ", "").lower()
    return "display:none" in style or "visibility:hidden" in style


class Page:
    """The visible runs and the sections of one HTML source."""

    def __init__(self, html):
        self.html = html
        self.runs, self.sections = [], []
        self._scan()

    def _scan(self):
        html, pos = self.html, 0
        stack, excluded_depth, group_open = [], 0, False
        group_number, section_number = 0, 0
        while pos < len(html):
            if html[pos] != "<":
                nxt = html.find("<", pos)
                nxt = len(html) if nxt < 0 else nxt
                chunk = html[pos:nxt]
                if excluded_depth == 0 and chunk:
                    if not group_open:
                        group_number += 1
                        group_open = True
                    self.runs.append({"start": pos, "end": nxt, "text": chunk, "group": group_number,
                                      "section": next((e["section"] for e in reversed(stack) if e.get("section")), None)})
                pos = nxt
                continue
            if html.startswith("<!--", pos):
                end = html.find("-->", pos + 4)
                pos = len(html) if end < 0 else end + 3
                group_open = False
                continue
            if html.startswith("<![CDATA[", pos):
                end = html.find("]]>", pos + 9)
                pos = len(html) if end < 0 else end + 3
                group_open = False
                continue
            if html.startswith("<!", pos) or html.startswith("<?", pos):
                end = html.find(">", pos + 2)
                pos = len(html) if end < 0 else end + 1
                group_open = False
                continue
            match = TAG_START.match(html, pos)
            if not match:
                nxt = html.find("<", pos + 1)
                nxt = len(html) if nxt < 0 else nxt
                chunk = html[pos:nxt]
                if excluded_depth == 0 and chunk:
                    if not group_open:
                        group_number += 1
                        group_open = True
                    self.runs.append({"start": pos, "end": nxt, "text": chunk, "group": group_number,
                                      "section": next((e["section"] for e in reversed(stack) if e.get("section")), None)})
                pos = nxt
                continue
            end = _tag_end(html, match.end())
            tag = match.group(1).lower()
            closing = html[pos + 1:pos + 2] == "/"
            raw = html[match.end():max(match.end(), end - 1)]
            self_closing = raw.rstrip().endswith("/")
            attrs = {} if closing else _attributes(raw.rstrip().rstrip("/"))
            if closing:
                if tag not in INLINE:
                    group_open = False
                index = next((n for n in range(len(stack) - 1, -1, -1) if stack[n]["tag"] == tag), None)
                if index is not None:
                    while len(stack) > index:
                        entry = stack.pop()
                        if entry["excluded"]:
                            excluded_depth -= 1
                            group_open = False
                        if entry.get("section") is not None:
                            self.sections.append({"name": entry["section"], "start": entry["start"], "end": pos})
                pos = end
                continue
            if tag not in INLINE:
                group_open = False
            excluded = tag in EXCLUDED_TAGS or _hidden(attrs)
            entry = {"tag": tag, "excluded": excluded, "section": None}
            if tag == "section" or "data-section" in attrs:
                section_number += 1
                entry["section"] = attrs.get("data-section") or attrs.get("id") or f"section {section_number}"
                entry["start"] = pos
            if tag not in VOID and not self_closing:
                stack.append(entry)
            if excluded and tag not in VOID and not self_closing:
                excluded_depth += 1
                group_open = False
            pos = end
            if tag in RAWTEXT and not closing and not self_closing:
                close = html.lower().find("</" + tag, pos)
                pos = len(html) if close < 0 else close
        for entry in stack:
            if entry.get("section") is not None:
                self.sections.append({"name": entry["section"], "start": entry["start"], "end": len(html)})

    def visible_text(self):
        return " ".join(run["text"].strip() for run in self.runs if run["text"].strip())

    def text_at(self, offset):
        for run in self.runs:
            if run["start"] <= offset <= run["end"] and run["text"]:
                return run["text"]
        return self.visible_text()

    def section_at(self, offset):
        found = [s for s in self.sections if s["start"] <= offset < s["end"]]
        return max(found, key=lambda s: s["start"])["name"] if found else None

    def groups(self):
        grouped = {}
        for run in self.runs:
            grouped.setdefault(run["group"], []).append(run)
        return [grouped[key] for key in sorted(grouped)]


def _refused(reason, message, **details):
    return {"ok": False, "reason": reason, "message": message, "details": details}


def _spaced(text):
    """The last two words of a line are kept together by a space that does not break; whoever quotes them types a plain one."""
    return text.replace("\u00a0", " ")


def _match_parts(runs, start, end):
    parts, pos = [], 0
    for run in runs:
        run_start, run_end = pos, pos + len(run["text"])
        low, high = max(start, run_start), min(end, run_end)
        if low < high:
            local = low - run_start
            parts.append({"run": run, "local": local, "part": run["text"][local:high - run_start]})
        pos = run_end
    return parts


def _run_slices(parts):
    return [{"offset": p["run"]["start"] + p["local"], "text": p["part"]} for p in parts]


def _split_new(parts, new_text):
    """One contiguous piece of new_text per run; None when the new words cannot be matched to the runs."""
    tokens = TOKENS.findall(new_text)
    word_runs = [n for n, part in enumerate(parts) if part["part"].strip()]
    word_total = sum(1 for token in tokens if not token.isspace())
    if not word_runs or word_total < len(word_runs):
        return None
    weights = [max(1, len(WORDS.findall(parts[n]["part"]))) for n in word_runs]
    extra = word_total - len(word_runs)
    shares = [extra * weight / sum(weights) for weight in weights]
    floors = [int(share) for share in shares]
    counts = [1 + floor for floor in floors]
    left = extra - sum(floors)
    for n in sorted(range(len(weights)), key=lambda i: (-(shares[i] - floors[i]), i))[:left]:
        counts[n] += 1
    counts_by_run = {word_runs[n]: counts[n] for n in range(len(word_runs))}
    pieces, at = [], 0
    for n, part in enumerate(parts):
        begin = at
        if n in counts_by_run:
            if at < len(tokens) and tokens[at].isspace():
                at += 1
            for word in range(counts_by_run[n]):
                if at >= len(tokens) or tokens[at].isspace():
                    return None
                at += 1
                if word < counts_by_run[n] - 1 and at < len(tokens) and tokens[at].isspace():
                    at += 1
            if n == len(parts) - 1:
                while at < len(tokens) and tokens[at].isspace():
                    at += 1
            piece = "".join(tokens[begin:at])
            if not piece.strip():
                return None
        else:
            if at >= len(tokens) or not tokens[at].isspace():
                return None
            at += 1
            piece = "".join(tokens[begin:at])
        pieces.append(piece)
    if at != len(tokens) or "".join(pieces) != new_text or not all(pieces):
        return None
    return pieces


def find_changes(html, old_text, new_text, offset=None):
    """Plan the text-only edits of one command on `html`.

    The answer is {"ok": True, "changes": [{"offset", "old_text", "new_text"}]} or
    {"ok": False, "reason", "message", "details"}; nothing is written by this function.
    """
    page = Page(html)
    if offset is not None:
        end = offset + len(old_text)
        run = next((r for r in page.runs if r["start"] <= offset and end <= r["end"]), None)
        if run is not None and html[offset:end] == old_text:
            return {"ok": True, "changes": [{"offset": offset, "old_text": old_text, "new_text": new_text}]}
        current = page.text_at(offset)
        if 0 <= offset <= len(html) and html[offset:end] == old_text:
            return _refused("not_visible", "The old words there are not visible page text.", current_text=current, offset=offset)
        return _refused("mismatch", "The old words no longer match the page at that position.",
                        current_text=current, offset=offset)

    matches = []
    for runs in page.groups():
        joined, wanted = _spaced("".join(r["text"] for r in runs)), _spaced(old_text)
        at = joined.find(wanted)
        while at >= 0:
            matches.append(_match_parts(runs, at, at + len(old_text)))
            at = joined.find(wanted, at + 1)
    if len(matches) > 1:
        offsets = sorted({_run_slices(m)[0]["offset"] for m in matches if m})
        return _refused("ambiguous", "The old words appear more than once; give the position to change.",
                        offsets=offsets, current_text=page.visible_text())
    if not matches:
        words = set(WORDS.findall(old_text))
        nearby = [r for r in page.runs if r["text"].strip() and words & set(WORDS.findall(r["text"]))]
        if len(nearby) >= 2:
            return _refused("cannot_split", "The old words cross runs that cannot be matched; nothing was changed.",
                            runs=[{"offset": r["start"], "text": r["text"]} for r in nearby], current_text=page.visible_text())
        return _refused("mismatch", "The old words no longer match the page.", current_text=page.visible_text())

    parts = matches[0]
    if len(parts) == 1:
        piece = parts[0]
        return {"ok": True, "changes": [{"offset": piece["run"]["start"] + piece["local"],
                                         "old_text": piece["part"], "new_text": new_text}]}
    pieces = _split_new(parts, new_text)
    if pieces is None:
        return _refused("cannot_split", "The old words cross runs that cannot be matched to the new words; nothing was changed.",
                        runs=_run_slices(parts), current_text=page.visible_text())
    return {"ok": True, "changes": [{"offset": p["run"]["start"] + p["local"], "old_text": p["part"], "new_text": piece}
                                    for p, piece in zip(parts, pieces)]}


CODE_DIFFERS = "The code that goes into Convert & Flow does not hold the same page."
BUILD_AGAIN = "Build the page again, then make the change."


def changed_code(before, after, code):
    """The paste-ready code Skill 6 installs, with the page's own change in it. Every builder writes the page as that
    code between a head and a foot, so the changed code is what now stands there. None when the page does not hold it."""
    if not code or code not in before:
        return None
    head, _code, foot = before.partition(code)
    if not after.startswith(head) or not after[len(head):].endswith(foot):
        return None
    return after[len(head):len(after) - len(foot)]


def apply_changes(html, changes):
    """The HTML with every change spliced in, from the right so earlier offsets stay true."""
    result = html
    for change in sorted(changes, key=lambda c: c["offset"], reverse=True):
        offset, old = change["offset"], change["old_text"]
        if result[offset:offset + len(old)] != old:
            raise ValueError("a change does not match the HTML it was planned on")
        result = result[:offset] + change["new_text"] + result[offset + len(old):]
    return result


def same_changes(html, changes, paste):
    """The same changes at their places in the page's paste-ready code, or None when it does not show the same words."""
    def places(source, words):
        return [run["start"] + found.start() for run in Page(source).runs for found in re.finditer(f"(?={re.escape(words)})", run["text"])]
    moved = []
    for change in changes:
        there, here = places(html, change["old_text"]), places(paste, change["old_text"])
        if len(there) != len(here) or change["offset"] not in there:
            return None
        moved.append({**change, "offset": here[there.index(change["offset"])]})
    return moved


def reworded(name, raw, old, new, *, still_shown):
    """One words file of the page with a changed block of words in it. `still_shown`: the page says the old words elsewhere too."""
    old = _spaced(old)
    if name == "copy/public-copy.md":
        text = raw.decode("utf-8")
        if still_shown:
            return f"{text.rstrip()}\n\n{new}\n".encode("utf-8")
        lines = text.split("\n")
        mine = [n for n, line in enumerate(lines) if line.strip() == old or f"[{old}](" in line] or [n for n, line in enumerate(lines) if old in line][:1]
        for n in mine:
            lines[n] = lines[n].replace(old, new)
        return "\n".join(lines).encode("utf-8")
    if still_shown or name not in ("copy/copy-manifest.json", "conversion-plan.json"):
        return raw

    def walk(value):
        if isinstance(value, dict):
            return {key: walk(item) for key, item in value.items()}
        return [walk(item) for item in value] if isinstance(value, list) else new if isinstance(value, str) and _spaced(value) == old else value
    return (json.dumps(walk(json.loads(raw)), indent=2, ensure_ascii=False) + "\n").encode("utf-8")

"""F72 — rendering for the quiz step view: preview files, block maps, payload checks and small helpers.

The preview files reuse the saved quiz page's own `<style>` shell (Skill 71's page shell, the client's
tokens and F63's quiz styles), and each step's section is drawn with F63's own markup so the preview
of a step says exactly what the saved quiz draft says it asks. No model, no brand resolution, no I/O.
"""
from __future__ import annotations

import hashlib
import html
import re

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NoClient
from ufa.journeys.quiz import rules
from ufa.studio.blocks import document

LINE = 300
ID_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$"
ID_RE = re.compile(ID_PATTERN)
PLACEHOLDER_MARKER = re.compile(r"\bto\s+be\s+written\b", re.I)
STYLE_RE = re.compile(r"<style\b[^>]*>.*?</style>", re.I | re.S)
PLACEHOLDER_REASON = ("The quiz draft carries placeholder words marked 'to be written'; "
                      "replace them before it can be offered for publishing.")


def one_line(text, limit=LINE):
    return " ".join(str(text).split())[:limit] or "No details."


def digest(*parts):
    return hashlib.sha256(":".join(map(str, parts)).encode("utf-8")).hexdigest()[:24]


def escape_html(text):
    return html.escape(str(text), quote=True)


def named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def maker(command):
    """Who made the change, in the history list's words (the same rule as F39)."""
    if (command.get("principal") or {}).get("kind") in ("agent", "engine"):
        return "agent"
    if (command.get("origin") or {}).get("door") == "app":
        return "owner_app"
    return "owner_chat"


def safe_part(text):
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(text))[:60]
    return safe or "quiz"


def preview_file_path(quiz_id, key, revision):
    """The stored preview file of the frame (`key` 'frame') or one step, inside the run's folder."""
    return f"quiz-view/{safe_part(quiz_id)}/{safe_part(key)}/r{revision}.html"


class Parts:
    """One HTML fragment under construction, with the exact offsets of its changeable words."""

    def __init__(self):
        self.parts, self.length, self.slots = [], 0, []

    def add(self, text):
        self.parts.append(text)
        self.length += len(text)

    def words(self, raw, **meta):
        source = escape_html(raw)
        start = self.length
        self.add(source)
        self.slots.append({**meta, "raw": raw, "source": source, "start": start, "end": self.length})

    def text(self):
        return "".join(self.parts)


def frame_section(title, intro, total):
    """The frame around every step: heading, progress line and colours (the stored style)."""
    parts = Parts()
    parts.add('<section class="sl-opening sl-opening-type ufa-quiz-frame" data-block="quiz-frame" '
              'data-section="frame" data-screen="frame" data-ground="ground_light">\n')
    parts.add('  <div class="sl-opening-inner sl-opening-hero">\n')
    parts.add('    <div class="sl-opening-words">\n')
    parts.add(f'      <p class="sl-opening-eyebrow">Question 1 of {total}</p>\n')
    parts.add('      <h1 class="sl-opening-headline">')
    parts.words(title, field="title", step_id=None, option_id=None)
    parts.add('</h1>\n')
    if intro:
        parts.add('      <p class="sl-opening-support">')
        parts.words(intro, field="intro", step_id=None, option_id=None)
        parts.add('</p>\n')
    parts.add('    </div>\n  </div>\n</section>')
    return parts.text(), parts.slots


def step_section(number, total, question, first, title, intro, skip_label, *, hidden=False):
    """One step, drawn with F63's question screen markup so the preview equals the saved draft."""
    parts = Parts()
    qid = question["id"]
    hidden_attr = " hidden" if hidden else ""
    parts.add('<section class="sl-opening sl-opening-type ufa-quiz-screen" data-block="quiz-question" '
              f'data-section="{escape_html(qid)}" data-screen="{escape_html(qid)}" '
              f'data-ground="ground_light"{hidden_attr}>\n')
    parts.add('  <div class="sl-opening-inner sl-opening-hero">\n')
    parts.add('    <div class="sl-opening-words">\n')
    parts.add(f'      <p class="sl-opening-eyebrow">Question {number} of {total}</p>\n')
    if first:
        parts.add('      <h1 class="sl-opening-headline">')
        parts.words(title, field="title", step_id=None, option_id=None)
        parts.add('</h1>\n')
        if intro:
            parts.add('      <p class="sl-opening-support">')
            parts.words(intro, field="intro", step_id=None, option_id=None)
            parts.add('</p>\n')
    parts.add('      <h2 class="sl-opening-support ufa-quiz-question">')
    parts.words(question["question"], field="question", step_id=qid, option_id=None)
    parts.add('</h2>\n')
    parts.add('      <div class="ufa-quiz-options">\n')
    for option in question["options"]:
        parts.add('        <button type="button" class="sl-cta sl-opening-button ufa-quiz-option" '
                  f'data-question="{escape_html(qid)}" data-option="{escape_html(option["id"])}">')
        parts.words(option["label"], field="answer", step_id=qid, option_id=option["id"])
        parts.add('</button>\n')
    if not question["required"]:
        parts.add('        <button type="button" class="ufa-quiz-skip" data-skip="'
                  f'{escape_html(qid)}">')
        parts.words(skip_label, field="skip_label", step_id=qid, option_id=None)
        parts.add('</button>\n')
    parts.add('      </div>\n    </div>\n  </div>\n</section>')
    return parts.text(), parts.slots


def result_section(key, name, link):
    """One result screen, drawn with F63's `_result_screen` markup."""
    default = key == rules.DEFAULT_KEY
    eyebrow = f"Result: {key}"
    heading = rules.line("Start here" if default else name)
    support = rules.line("Continue to the main page." if default else f"Continue to the page for {name}.")
    return "\n".join([
        '<section class="sl-opening sl-opening-type ufa-quiz-screen" data-block="quiz-result" '
        f'data-section="result-{escape_html(key)}" data-screen="result-{escape_html(key)}" '
        f'data-result="{escape_html(key)}" data-ground="ground_dark" hidden>',
        '  <div class="sl-opening-inner sl-opening-hero">',
        '    <div class="sl-opening-words">',
        f'      <p class="sl-opening-eyebrow">{escape_html(eyebrow)}</p>',
        f'      <h2 class="sl-opening-headline">{escape_html(heading)}</h2>',
        f'      <p class="sl-opening-support">{escape_html(support)}</p>',
        '      <a class="sl-cta sl-opening-button ufa-quiz-result-link" '
        f'data-result-link="{escape_html(key)}" href="{escape_html(link)}">{escape_html(rules.RESULT_BUTTON)}</a>',
        "    </div>",
        "  </div>",
        "</section>",
    ])


def preview_document(style_block, doc_title, section_html):
    prefix = ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
              '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
              f'<title>{escape_html(doc_title)}</title>\n</head>\n<body>\n{style_block}\n')
    return prefix + section_html + "\n</body>\n</html>\n", len(prefix)


def preview_block_map(preview_html, preview_page, revision, prefix_key):
    """F64's block map of one stored preview file, with ids unique across the quiz's previews."""
    raw = document.Document(preview_html).block_map(preview_page, revision)["blocks"]
    counts = {}
    for block in raw:
        counts[block["kind"]] = counts.get(block["kind"], 0) + 1
    seen, remap, out = {}, {}, []
    for block in raw:
        kind = block["kind"]
        seen[kind] = seen.get(kind, 0) + 1
        new_id = f"{prefix_key}_{kind}" if counts[kind] == 1 else f"{prefix_key}_{kind}_{seen[kind]}"
        remap[block["block_id"]] = new_id
        out.append({"block_id": new_id, "kind": kind, "parent_id": block["parent_id"],
                    "start": block["start"], "end": block["end"]})
    for block in out:
        if block["parent_id"] is not None:
            block["parent_id"] = remap.get(block["parent_id"], block["parent_id"])
    return {"page": preview_page, "revision": revision, "blocks": out}


def check_block_map(mapping, preview_page, revision, problems):
    page = mapping.get("page") if isinstance(mapping, dict) else None
    if page != preview_page:
        problems.append(validate.Problem("block_map", "not_allowed", "the block map names another preview page"))
    if not isinstance(mapping, dict) or mapping.get("revision") != revision:
        problems.append(validate.Problem("block_map", "not_allowed", "the block map names another revision"))
    blocks = mapping.get("blocks") if isinstance(mapping, dict) else []
    ids, previous = set(), -1
    for block in blocks if isinstance(blocks, list) else []:
        if not isinstance(block, dict):
            continue
        block_id = block.get("block_id")
        if block_id in ids:
            problems.append(validate.Problem("block_map", "repeated", f"block id {block_id!r} appears twice"))
        ids.add(block_id)
        start = block.get("start")
        if isinstance(start, int) and start < previous:
            problems.append(validate.Problem("block_map", "not_allowed", "blocks are not ordered by start offset"))
        if isinstance(start, int):
            previous = start
        if isinstance(start, int) and isinstance(block.get("end"), int) and block["end"] < start:
            problems.append(validate.Problem("block_map", "not_allowed", "end offset is before the start offset"))
    for block in blocks if isinstance(blocks, list) else []:
        if isinstance(block, dict) and block.get("parent_id") is not None and block.get("parent_id") not in ids:
            problems.append(validate.Problem("block_map", "not_allowed",
                                             f"parent {block.get('parent_id')!r} is not a block of this map"))


def check_quiz_steps(payload):
    """The F64 `quiz-steps` shape, with the ordering and uniqueness rules of cards.ts."""
    schema, name = validate.resolve("#/$defs/quiz_steps_payload", "card_event.json")
    problems = validate.problems(payload, schema, name, "content")
    steps = payload.get("steps") if isinstance(payload, dict) and isinstance(payload.get("steps"), list) else []
    ids = [step.get("step_id") for step in steps if isinstance(step, dict)]
    if len(set(ids)) != len(ids):
        problems.append(validate.Problem("steps", "repeated", "step ids are unique"))
    for index, step in enumerate(steps, 1):
        if isinstance(step, dict) and step.get("step_number") != index:
            problems.append(validate.Problem("steps", "not_allowed", "steps are numbered 1 to n in order"))
    frame = payload.get("frame") if isinstance(payload, dict) else None
    if isinstance(frame, dict):
        check_block_map(frame.get("block_map") or {}, frame.get("frame_page"), payload.get("revision"), problems)
    for step in steps:
        if isinstance(step, dict):
            check_block_map(step.get("block_map") or {}, step.get("preview_page"), payload.get("revision"), problems)
    if problems:
        raise records.ContractError("quiz-steps", problems)
    return payload


def links_info(body):
    audiences = body.get("audiences") if isinstance(body.get("audiences"), list) else []
    order = [row["tag"] for row in audiences if isinstance(row, dict) and isinstance(row.get("tag"), str)]
    links = body.get("result_links") if isinstance(body.get("result_links"), dict) else {}
    default = body.get("default") if isinstance(body.get("default"), dict) else {}
    return {"audiences": audiences, "default": default, "links": links, "order": order}


def release_refs(body, component):
    scripts = body.get("scripts") if isinstance(body.get("scripts"), list) else []
    return {"page": body["html_file"], "component": component or None, "form": body.get("form_id"),
            "script": ", ".join(str(s) for s in scripts) if scripts else None,
            "destination": body.get("destination_id")}

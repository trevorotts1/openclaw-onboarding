"""F72 — engine: quiz steps for the step view.

The six app commands of F64's contract (docs/CONTRACT.md section 2) over F63's saved quiz draft
(stored kind `quiz`) and its page revision:

    quiz.step_pages    every step and the frame as stored preview files, each with its block map
    quiz.change_text   a word change on a question, answer, button or frame word: a new quiz
                       revision with an undo point and one `quiz_steps` card, no model call
    quiz.add_step      a neighbour-shaped step inserted after it, its words marked "to be written"
    quiz.remove_step   a step removed
    quiz.move_step_up / quiz.move_step_down

`page` names the quiz draft (its stored `quiz` record id) and `revision` the draft revision made
against; a stale revision is refused and nothing is written. `block_id` for a change names a step
(`<step id>`, or a block of its preview, `<step id>:<block id>`) or the frame (`frame:<block id>`),
as the `quiz.step_pages` payload lists them. For `quiz.change_text`, `offset` is the character
offset in that step's (or the frame's) preview file where `old_words` starts — the block map's
offset, read the way F39's text change reads its offset.

Publishing a quiz stays F63's: the draft is offered only when it carries no placeholder words
(see `publishing_problems`); a draft with placeholders is stored with `offered: false`.
"""
from __future__ import annotations

import copy
import hashlib
import html
import re

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal
from ufa.journeys.quiz import page as quiz_page
from ufa.journeys.quiz import rules
from ufa.studio.blocks.document import Document

PLACEHOLDER = "to be written"
PLACEHOLDER_QUESTION = "Question to be written"
PLACEHOLDER_ANSWER = "Answer to be written"
PLACEHOLDER_SKIP = "Skip to be written"
FRAME_NAME = "Frame"
STYLE_BLOCK = re.compile(r"<style\b[^>]*>(.*?)</style>", re.I | re.S)
ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")
_ID = {"type": "string", "pattern": ID.pattern}
_REV = {"type": "integer", "minimum": 1}
_PAGE_REV = {"page": _ID, "revision": _REV}
_STEP_INPUTS = {"type": "object", "additionalProperties": False, "required": ["page", "revision"],
                "properties": _PAGE_REV}
_BLOCK_INPUTS = {"type": "object", "additionalProperties": False,
                 "required": ["page", "revision", "block_id"],
                 "properties": {**_PAGE_REV, "block_id": _ID}}
INPUT_SCHEMAS = {
    "quiz.step_pages": _STEP_INPUTS,
    "quiz.change_text": {"type": "object", "additionalProperties": False,
                         "required": ["page", "revision", "block_id", "offset", "old_words", "new_words"],
                         "properties": {**_PAGE_REV, "block_id": _ID,
                                        "offset": {"type": "integer", "minimum": 0},
                                        "old_words": {"type": "string", "minLength": 1, "maxLength": 5000},
                                        "new_words": {"type": "string", "maxLength": 5000}}},
    "quiz.add_step": _BLOCK_INPUTS,
    "quiz.remove_step": _BLOCK_INPUTS,
    "quiz.move_step_up": _BLOCK_INPUTS,
    "quiz.move_step_down": _BLOCK_INPUTS,
}
CHANGE_INPUTS = {
    "quiz.change_text": ("page", "revision", "block_id", "offset", "old_words", "new_words"),
    "quiz.add_step": ("page", "revision", "block_id"),
    "quiz.remove_step": ("page", "revision", "block_id"),
    "quiz.move_step_up": ("page", "revision", "block_id"),
    "quiz.move_step_down": ("page", "revision", "block_id"),
}


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _one_line(text, limit=300):
    return " ".join(str(text).split())[:limit] or "No details."


def _digest(*parts):
    return hashlib.sha256(":".join(map(str, parts)).encode("utf-8")).hexdigest()[:24]


def _esc(text):
    return html.escape(str(text), quote=True)


def _approved_tags(body):
    order = [row.get("tag") for row in body.get("audiences") or [] if isinstance(row, dict)]
    return [tag for tag in order if isinstance(tag, str)]


def _links_info(body):
    return {"audiences": body.get("audiences") or [], "default": body.get("default") or {},
            "links": body.get("result_links") or {}, "order": _approved_tags(body)}


def placeholder_problems(body):
    """Why this draft cannot be offered: placeholder words still standing in it, or []."""
    problems = []

    def marked(value, what):
        if isinstance(value, str) and PLACEHOLDER in value.lower():
            problems.append(f"{what} still carries placeholder words marked {PLACEHOLDER!r}")

    marked(body.get("title"), "the frame heading")
    marked(body.get("intro"), "the frame words")
    for number, question in enumerate(body.get("questions") or [], 1):
        if not isinstance(question, dict):
            continue
        marked(question.get("question"), f"question {number}")
        marked(question.get("skip_label"), f"the skip button of question {number}")
        for place, option in enumerate(question.get("options") or [], 1):
            if isinstance(option, dict):
                marked(option.get("label"), f"answer {place} of question {number}")
    return problems


def draft_problems(body):
    """Every reason this draft's steps cannot stand: unmapped answers, paths with no end, a
    question about a protected trait or asking for contact details. [] when the draft is sound."""
    if not isinstance(body, dict):
        return ["the quiz draft is not readable"]
    questions = body.get("questions")
    if not isinstance(questions, list) or not questions:
        return ["the quiz draft has no steps; a quiz needs at least one step"]
    if len(questions) > rules.MAX_QUESTIONS:
        return [f"the quiz carries {len(questions)} steps; at most {rules.MAX_QUESTIONS} are taken"]
    approved = _approved_tags(body)
    if not approved:
        return ["the quiz draft names no approved audience for its answers to map to"]
    links = body.get("result_links") or {}
    problems = [f"the result for {tag!r} has no reachable link" for tag in approved
                if not (isinstance(links.get(tag), str) and links.get(tag))]
    if not (isinstance(links.get(rules.DEFAULT_KEY), str) and links.get(rules.DEFAULT_KEY)):
        problems.append("the default result has no reachable link; a path would end nowhere")
    seen_questions, seen_options = set(), set()
    for number, question in enumerate(questions, 1):
        if not isinstance(question, dict):
            problems.append(f"step {number} must be an object")
            continue
        qid = question.get("id")
        if not isinstance(qid, str) or not ID.match(qid):
            problems.append(f"step {number} carries no usable step id")
            qid = f"step {number}"
        elif qid in seen_questions:
            problems.append(f"two steps carry the id {qid!r}")
        seen_questions.add(qid)
        text = question.get("question")
        bad = rules.line_problem(text)
        if bad:
            problems.append(f"step {number} text: {bad}")
        trait = rules.protected_trait_hit(text)
        if trait:
            problems.append(f"step {number} asks about a protected trait ({trait}); a quiz never asks about one")
        if rules.contact_ask_hit(text):
            problems.append(f"step {number} asks for contact details; contact details are asked once, in the form step")
        if not isinstance(question.get("required", True), bool):
            problems.append(f"step {number}: required must be true or false")
        skip = question.get("skip_label")
        if skip is not None:
            bad = rules.line_problem(skip)
            if bad:
                problems.append(f"step {number} skip button words: {bad}")
            trait = rules.protected_trait_hit(skip)
            if trait:
                problems.append(f"step {number} skip button asks about a protected trait ({trait})")
        options = question.get("options")
        if not isinstance(options, list) or not options:
            problems.append(f"step {number} has no answers; a path through it would end nowhere")
            continue
        if len(options) > rules.MAX_OPTIONS:
            problems.append(f"step {number} offers {len(options)} answers; at most {rules.MAX_OPTIONS} are taken")
        for place, option in enumerate(options, 1):
            if not isinstance(option, dict):
                problems.append(f"answer {place} of step {number} must be an object")
                continue
            oid = option.get("id")
            if not isinstance(oid, str) or not ID.match(oid):
                problems.append(f"answer {place} of step {number} carries no usable answer id")
            elif oid in seen_options:
                problems.append(f"two answers carry the id {oid!r}")
            seen_options.add(oid)
            label = option.get("label")
            bad = rules.line_problem(label)
            if bad:
                problems.append(f"answer {place} of step {number} label: {bad}")
            trait = rules.protected_trait_hit(label)
            if trait:
                problems.append(f"answer {place} of step {number} is about a protected trait ({trait})")
            if rules.contact_ask_hit(label):
                problems.append(f"answer {place} of step {number} carries contact details")
            tag = option.get("tag")
            if tag not in approved:
                problems.append(f"answer {place} of step {number} is not mapped to an approved audience "
                                f"(it names {tag!r})")
    if problems:
        return problems
    try:
        count = rules.path_count(questions)
    except (KeyError, TypeError):
        return ["the quiz draft's steps are not readable"]
    if count > rules.MAX_PATHS:
        return [f"the quiz would have {count} answer paths; at most {rules.MAX_PATHS} are taken"]
    try:
        rows = rules.path_table(questions, rules.data_table(questions, _links_info(body)))
    except Refusal as exc:
        return [f"an answer path ends nowhere: {exc}"]
    ends = {row["result"] for row in rows}
    return [f"the result {key!r} is reached by no answer path"
            for key in [*approved, rules.DEFAULT_KEY] if key not in ends and key not in links] or \
        [f"an answer path ends at {key!r}, which has no reachable link" for key in ends if key not in links]


def publishing_problems(body):
    """Why this draft cannot be offered for publishing: unsound steps, placeholder words."""
    return placeholder_problems(body) or draft_problems(body)


def _finish_body(body):
    """The answer table, every answer path and the offered mark, recomputed from the steps."""
    table = rules.data_table(body["questions"], _links_info(body))
    body["answer_table"] = table
    body["answer_paths"] = rules.path_table(body["questions"], table)
    body["path_count"] = len(body["answer_paths"])
    body["offered"] = not placeholder_problems(body)
    return body


# ---- rendering: the step and frame screens, in F63 page's own shape ---------------------------------

def _question_screen(number, total, question, first, title, intro):
    hidden = "" if first else " hidden"
    lines = [
        f'<section class="sl-opening sl-opening-type ufa-quiz-screen" data-block="quiz-question" '
        f'data-section="{_esc(question["id"])}" data-screen="{_esc(question["id"])}" '
        f'data-ground="ground_light"{hidden}>',
        '  <div class="sl-opening-inner sl-opening-hero">',
        '    <div class="sl-opening-words">',
        f'      <p class="sl-opening-eyebrow">Question {number} of {total}</p>',
    ]
    if first:
        lines.append(f'      <h1 class="sl-opening-headline">{_esc(title)}</h1>')
        if intro:
            lines.append(f'      <p class="sl-opening-support">{_esc(intro)}</p>')
    lines.append(f'      <h2 class="sl-opening-support ufa-quiz-question">{_esc(question["question"])}</h2>')
    lines.append('      <div class="ufa-quiz-options">')
    for option in question["options"]:
        lines.append(
            '        <button type="button" class="sl-cta sl-opening-button ufa-quiz-option" '
            f'data-question="{_esc(question["id"])}" data-option="{_esc(option["id"])}">'
            f'{_esc(option["label"])}</button>')
    if not question.get("required", True):
        label = question.get("skip_label") or rules.OPTIONAL_SKIP_LABEL
        lines.append('        <button type="button" class="ufa-quiz-skip" '
                     f'data-skip="{_esc(question["id"])}">{_esc(label)}</button>')
    lines += ["      </div>", "    </div>", "  </div>", "</section>"]
    return "\n".join(lines)


def _result_screen(key, name, link):
    default = key == rules.DEFAULT_KEY
    heading = rules.line("Start here" if default else name)
    support = rules.line("Continue to the main page." if default else f"Continue to the page for {name}.")
    return "\n".join([
        f'<section class="sl-opening sl-opening-type ufa-quiz-screen" data-block="quiz-result" '
        f'data-section="result-{_esc(key)}" data-screen="result-{_esc(key)}" '
        f'data-result="{_esc(key)}" data-ground="ground_dark" hidden>',
        '  <div class="sl-opening-inner sl-opening-hero">',
        '    <div class="sl-opening-words">',
        f'      <p class="sl-opening-eyebrow">Result: {_esc(key)}</p>',
        f'      <h2 class="sl-opening-headline">{_esc(heading)}</h2>',
        f'      <p class="sl-opening-support">{_esc(support)}</p>',
        f'      <a class="sl-cta sl-opening-button ufa-quiz-result-link" data-result-link="{_esc(key)}" '
        f'href="{_esc(link)}">{_esc(rules.RESULT_BUTTON)}</a>',
        "    </div>",
        "  </div>",
        "</section>",
    ])


def _frame_screen(body):
    """The part around every step: the frame heading and words, in the stored style."""
    lines = [
        '<section class="sl-opening sl-opening-type ufa-quiz-screen" data-block="quiz-frame" '
        'data-section="frame" data-screen="frame" data-ground="ground_light">',
        '  <div class="sl-opening-inner sl-opening-hero">',
        '    <div class="sl-opening-words">',
        f'      <h1 class="sl-opening-headline">{_esc(body.get("title") or rules.DEFAULT_TITLE)}</h1>',
    ]
    if body.get("intro"):
        lines.append(f'      <p class="sl-opening-support">{_esc(body["intro"])}</p>')
    lines += ["    </div>", "  </div>", "</section>"]
    return "\n".join(lines)


def _document(title, style, screens):
    body = f"<style>\n{style}\n</style>\n" + "\n".join(screens) + "\n"
    return ("<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            f"<title>{_esc(title)}</title>\n</head>\n<body>\n{body}</body>\n</html>\n")


def _page_and_paste(body, style):
    """The whole quiz page and its paste-ready fragment, rebuilt from the draft in F63's shape."""
    info = _links_info(body)
    questions = body["questions"]
    title = body.get("title") or rules.DEFAULT_TITLE
    screens = [_question_screen(n, len(questions), q, n == 1, title, body.get("intro"))
               for n, q in enumerate(questions, 1)]
    for row in info["audiences"]:
        screens.append(_result_screen(row["tag"], row.get("name") or row["tag"], info["links"][row["tag"]]))
    screens.append(_result_screen(rules.DEFAULT_KEY, "Start here", info["links"][rules.DEFAULT_KEY]))
    data_json = records.canonical(body["answer_table"]).replace("</", "<\\/")
    paste = (f"<style>\n{style}\n</style>\n" + "\n".join(screens)
             + f'\n<script type="application/json" id="ufa-quiz-data">{data_json}</script>'
             + f"\n<script>\n{quiz_page.QUIZ_SCRIPT}\n</script>\n")
    page_html = ("<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
                 "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
                 f"<title>{_esc(title)}</title>\n</head>\n<body>\n{paste}</body>\n</html>\n")
    return page_html, paste


def _preview_page(quiz_id, suffix):
    page = f"{quiz_id}:{suffix}"
    return page if len(page) <= 128 else f"quiz-{_digest(quiz_id, suffix)}:{suffix}"


def _prefixed_map(preview_html, page, revision, prefix):
    mapping = Document(preview_html).block_map(page, revision)
    for block in mapping["blocks"]:
        block["block_id"] = f"{prefix}:{block['block_id']}"
        if block["parent_id"] is not None:
            block["parent_id"] = f"{prefix}:{block['parent_id']}"
    return mapping


class QuizView:
    """F72: viewable quiz steps and their word and order changes, over F63's draft and F39's rules."""

    module = "quizview"
    ACTIONS = ("quiz.step_pages", "quiz.change_text", "quiz.add_step", "quiz.remove_step",
               "quiz.move_step_up", "quiz.move_step_down")
    INPUTS = INPUT_SCHEMAS

    def __init__(self, store, host, now):
        self.store, self.host, self.now = store, host, now

    def register(self, dispatcher):
        """Declare the six commands to F66's registry; none of them needs a model."""
        for action in self.ACTIONS:
            dispatcher.register(action, self.INPUTS[action], self.handle, no_model=True)

    def _at(self):
        return records.time_text(self.now())

    # ---- the one door for commands ---------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        action = command["action"]
        if action not in self.ACTIONS:
            return records.result_for(command, "refused", "This is not something this part can do.", self._at(),
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        try:
            if action == "quiz.step_pages":
                return self._step_pages(command)
            return self._change(command, action)
        except Refusal as exc:
            code = exc.code if exc.code in ("invalid_input", "stale_revision", "conflict",
                                            "not_authorized", "unavailable") else "invalid_input"
            return self._refused(command, code, _one_line(exc),
                                 recovery="Look at the present quiz draft and ask again.")
        except (NoClient, NotAvailable) as exc:
            return self._refused(command, "invalid_input", _one_line(exc),
                                 recovery="Look at the present quiz draft and ask again.")

    def _refused(self, command, code, message, *, retry="after_fresh_diff", recovery=None, **more):
        return records.result_for(command, "refused", _one_line(message), self._at(), failure_code=code,
                                  retry=retry,
                                  recovery_action=recovery or "Look at the present quiz draft and ask again.",
                                  **more)

    @staticmethod
    def _inputs(command, allowed):
        args = command.get("inputs")
        if not isinstance(args, dict) or set(args) != set(allowed):
            raise Refusal("The command's input does not match this action.")
        if not isinstance(args["page"], str) or not ID.match(args["page"]):
            raise Refusal("The quiz draft is not an id.")
        if not isinstance(args["revision"], int) or isinstance(args["revision"], bool) \
                or args["revision"] < 1:
            raise Refusal("The revision must be a positive whole number.")
        return args

    # ---- reading the draft and its page revision --------------------------------------------------------
    def _current(self, command, quiz_id, wanted):
        """(current draft, its page revision record) or (None, a refusal Result)."""
        target = command["target"]
        if target.get("kind") != "quiz" or target.get("id") != quiz_id:
            return None, self._refused(command, "invalid_input", "The command's target is not this quiz draft.",
                                       retry="never", recovery="Name this quiz draft as the target.")
        current = self.store.get(command["client_id"], "quiz", quiz_id)
        if current is None or current.get("run_id") != command["run_id"] \
                or current.get("record_id") != quiz_id:
            return None, self._refused(command, "missing_prerequisite", "This quiz draft is not stored yet.",
                                       retry="never", recovery="Build or save the quiz draft first.")
        expected = command["expected_revision"]
        if expected not in (0, current["revision"]):
            return None, self._refused(command, "stale_revision", "It has changed since you last saw it.",
                                       prior_version=expected, observed_version=current["revision"],
                                       recovery="Look at the present draft first.")
        if wanted != current["revision"]:
            message = "A newer revision of this quiz draft is stored." if wanted < current["revision"] \
                else "That revision is not there."
            return None, self._refused(command, "stale_revision", message,
                                       prior_version=wanted, observed_version=current["revision"],
                                       recovery="Look at the present draft first.")
        body = current.get("body") or {}
        ref = body.get("page_revision") or {}
        page_record = None
        if isinstance(ref.get("record_id"), str):
            page_record = self.store.get(command["client_id"], "page_revision", ref["record_id"],
                                         revision=ref.get("revision"))
            if page_record is None:
                page_record = self.store.get(command["client_id"], "page_revision", ref["record_id"])
        if page_record is None or not isinstance(body.get("questions"), list) or not body["questions"]:
            return None, self._refused(command, "missing_prerequisite",
                                       "This quiz draft's stored page cannot be read.",
                                       retry="never", recovery="Store the quiz draft and its page again.")
        return current, page_record

    def _page_html(self, command, page_record):
        try:
            return self.host.fetch_file(command["client_id"], command["run_id"],
                                        page_record["body"]["html_file"]).decode("utf-8")
        except (NotAvailable, KeyError, TypeError, UnicodeDecodeError):
            return None

    @staticmethod
    def _style_of(page_html):
        match = STYLE_BLOCK.search(page_html or "")
        return match.group(1).strip("\n") if match else ""

    def _store_file(self, client_id, run_id, path, content):
        kept = self.host.keep_file(client_id, run_id, path, content)
        if self.host.fetch_file(client_id, run_id, kept) != content:
            raise NotAvailable("the stored file did not read back as it was written")
        return kept

    # ---- previews and the quiz-steps payload --------------------------------------------------------------
    def _previews(self, body, style):
        """(frame preview html, [step preview html]) rendered from the draft as it stands."""
        title = body.get("title") or rules.DEFAULT_TITLE
        frame = _document(title, style, [_frame_screen(body)])
        total = len(body["questions"])
        steps = [_document(title, style,
                           [_question_screen(n, total, q, n == 1, title, body.get("intro"))])
                 for n, q in enumerate(body["questions"], 1)]
        return frame, steps

    def _payload(self, quiz_id, body, revision, style):
        frame_html, step_htmls = self._previews(body, style)
        payload = {
            "quiz_id": quiz_id, "revision": revision,
            "frame": {"frame_page": _preview_page(quiz_id, "frame"), "frame_name": FRAME_NAME,
                      "preview_picture_ref": None,
                      "block_map": _prefixed_map(frame_html, _preview_page(quiz_id, "frame"),
                                                  revision, "frame")},
            "steps": [],
        }
        for number, (question, preview) in enumerate(zip(body["questions"], step_htmls), 1):
            payload["steps"].append({
                "step_id": question["id"], "step_number": number,
                "step_name": _one_line(f"Question {number}"),
                "preview_page": _preview_page(quiz_id, question["id"]),
                "preview_picture_ref": None,
                "block_map": _prefixed_map(preview, _preview_page(quiz_id, question["id"]),
                                           revision, question["id"]),
            })
        problems = validate.problems(payload, {"$ref": "#/$defs/quiz_steps_payload"}, "card_event.json")
        if problems:
            raise Refusal("The step previews do not keep the contract: "
                          + "; ".join(map(str, problems))[:200])
        return payload

    def _store_previews(self, command, quiz_id, body, revision, style):
        frame_html, step_htmls = self._previews(body, style)
        folder = f"quizview/{_digest(quiz_id)}/r{revision}"
        self.host.keep_file(command["client_id"], command["run_id"], f"{folder}/frame.html",
                            frame_html.encode("utf-8"))
        for question, preview in zip(body["questions"], step_htmls):
            self.host.keep_file(command["client_id"], command["run_id"],
                                f"{folder}/step-{question['id']}.html", preview.encode("utf-8"))

    def _emit_card(self, command, quiz_id, revision, payload, state, title):
        event = records.new("card_event", **{k: command[k] for k in records.SCOPE},
                            event_id=f"card:{_digest(command['client_id'], quiz_id, revision, command['action'], command['command_id'])}",
                            occurred_at=self._at(), event_type="card", card_kind="quiz_steps",
                            record={"kind": "quiz", "id": quiz_id, "revision": revision},
                            title=_one_line(title), state=state, pictures=[],
                            content=copy.deepcopy(payload), next_actions=[],
                            **({"origin": copy.deepcopy(command["origin"])} if "origin" in command else {}))
        return self.store.emit(event)

    # ---- quiz.step_pages --------------------------------------------------------------------------------------
    def _step_pages(self, command):
        _named(command["client_id"])
        args = self._inputs(command, ("page", "revision"))
        quiz_id, wanted = args["page"], args["revision"]
        current, page_record = self._current(command, quiz_id, wanted)
        if current is None:
            return page_record
        body = current["body"]
        style = self._style_of(self._page_html(command, page_record))
        payload = self._payload(quiz_id, body, wanted, style)
        self._store_previews(command, quiz_id, body, wanted, style)
        self._emit_card(command, quiz_id, wanted, payload, "done",
                        f"Quiz steps: {body.get('title') or rules.DEFAULT_TITLE}")
        return records.result_for(command, "done",
                                  _one_line(f"The quiz draft has {len(payload['steps'])} step(s) "
                                            f"and its frame, revision {wanted}."),
                                  self._at(), details=payload,
                                  object_refs=[{"kind": "quiz", "id": quiz_id, "revision": wanted}],
                                  observed_version=wanted,
                                  evidence=page_record["body"]["html_file"])

    # ---- the changing commands -------------------------------------------------------------------------------
    def _step_index(self, body, block_id, what="step"):
        """The index of the step a block_id names: the step id itself, or a block of its preview."""
        questions = body["questions"]
        if not isinstance(block_id, str):
            raise Refusal(f"The {what} is not a step of this quiz draft.")
        wanted = block_id.split(":", 1)[0]
        for index, question in enumerate(questions):
            if question.get("id") == wanted:
                return index
        raise Refusal(f"The {what} is not a step of this quiz draft.")

    def _change_text_target(self, body, style, args):
        """(apply the splice to `body`, plain words) for one change_text command, or a Refusal."""
        block_id = args["block_id"]
        if not isinstance(block_id, str) or ":" not in block_id:
            raise Refusal("Name a block of a step preview or of the frame preview, "
                          "as the step pages list them.")
        owner, original = block_id.split(":", 1)
        frame_html, step_htmls = self._previews(body, style)
        if owner == "frame":
            preview, index = frame_html, None
        else:
            index = self._step_index(body, block_id)
            preview = step_htmls[index]
        doc = Document(preview)
        block = doc.block(original)
        if block is None:
            raise Refusal("There is no block with that block id on this step or frame.")
        offset, old_words, new_words = args["offset"], args["old_words"], args["new_words"]
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0 \
                or not isinstance(old_words, str) or not old_words \
                or not isinstance(new_words, str) or len(old_words) > 5000 or len(new_words) > 5000:
            raise Refusal("The offset and the words are not in the form this command takes.")
        if "<" in new_words or ">" in new_words:
            raise Refusal("The new words carry markup; a word change never alters a tag.")
        if old_words == new_words:
            raise Refusal("The new words are the same as the old words.")
        if not (block["start"] <= offset and offset + len(old_words) <= block["end"]):
            raise Refusal("The old words are not inside that block at that offset.")
        found = preview[offset:offset + len(old_words)]
        if found not in (old_words, _esc(old_words)):
            raise Refusal("The old words no longer match the preview at that offset.")

        def field(item):
            """(kind, holder, value) for one candidate element at the offset, or None."""
            if index is None:
                if item["tag"] == "h1":
                    return ("title", None, body.get("title") or "")
                if "sl-opening-support" in item["attrs"].get("class", ""):
                    return ("intro", None, body.get("intro") or "")
                return None
            question = body["questions"][index]
            if item["attrs"].get("data-option"):
                option = next((o for o in question["options"] if o["id"] == item["attrs"]["data-option"]),
                              None)
                if option is None:
                    raise Refusal("That answer is not on this step.")
                return ("option", option, option["label"])
            if item["attrs"].get("data-skip"):
                return ("skip_label", question,
                        question.get("skip_label") or rules.OPTIONAL_SKIP_LABEL)
            if item["tag"] == "h2":
                return ("question", question, question["question"])
            if item["tag"] == "h1":
                return ("title", None, body.get("title") or "")
            if "sl-opening-support" in item["attrs"].get("class", ""):
                return ("intro", None, body.get("intro") or "")
            return None

        # The named block may be the whole step section; the words sit in the smallest
        # text-bearing element inside it that holds the offset.
        inside = [item for item in doc.elements
                  if item["tag"] in ("h1", "h2", "p", "button", "a") and item["close_start"] is not None
                  and item["open_end"] <= offset < item["close_start"]
                  and block["start"] <= item["start"] and item["end"] <= block["end"]]
        inside.sort(key=lambda item: (item["close_start"] - item["open_end"], item["start"]))
        found_field, element = None, None
        for item in inside:
            found_field = field(item)
            if found_field is not None:
                element = item
                break
        if found_field is None:
            raise Refusal("That block carries no question, answer, button or frame words to change.")
        kind, holder, value = found_field
        rel = offset - element["open_end"]
        plain = old_words if value.find(old_words) >= 0 else html.unescape(old_words)
        spots = [m.start() for m in re.finditer(re.escape(plain), value)] if plain else []
        if not spots:
            raise Refusal("The old words are not in that step's words.")
        at = rel if rel in spots else spots[0]
        spliced = value[:at] + new_words + value[at + len(plain):]

        def apply():
            if kind == "option":
                holder["label"] = rules.line(spliced)
            elif kind == "skip_label":
                holder["skip_label"] = rules.line(spliced)
            elif kind == "question":
                holder["question"] = rules.line(spliced)
            elif kind == "title":
                body["title"] = rules.line(spliced)
            else:
                body["intro"] = rules.line(spliced) or None
        return apply, spliced

    def _apply_change(self, command, action, quiz_id):
        args = self._inputs(command, CHANGE_INPUTS[action])
        current, page_record = self._current(command, quiz_id, args["revision"])
        if current is None:
            return page_record
        prior_body, prior_page_body = current["body"], page_record["body"]
        prior_html = self._page_html(command, page_record)
        if prior_html is None:
            return self._refused(command, "missing_prerequisite",
                                 "The stored HTML of this quiz draft's page cannot be read.",
                                 retry="never", recovery="Store the quiz page's HTML file again.")
        style = self._style_of(prior_html)
        body = copy.deepcopy(prior_body)
        if action == "quiz.change_text":
            apply, _spliced = self._change_text_target(body, style, args)
            apply()
            line = "Changed the words of the quiz draft."
        elif action == "quiz.add_step":
            index = self._step_index(body, args["block_id"], "step to copy")
            neighbour = body["questions"][index]
            used = {q["id"] for q in body["questions"]}
            number = 1
            while f"q{number}" in used:
                number += 1
            new_id = f"q{number}"
            used_options = {o["id"] for q in body["questions"] for o in q["options"]}
            options = []
            for place, option in enumerate(neighbour["options"], 1):
                letter = "abcdefgh"[place - 1] if place <= 8 else str(place)
                oid = f"{new_id}{letter}"
                while oid in used_options:
                    oid += "x"
                used_options.add(oid)
                options.append({"id": oid, "label": PLACEHOLDER_ANSWER, "tag": option["tag"]})
            fresh = {"id": new_id, "question": PLACEHOLDER_QUESTION,
                     "required": neighbour.get("required", True), "options": options}
            if fresh["required"] is False:
                fresh["skip_label"] = PLACEHOLDER_SKIP
            body["questions"].insert(index + 1, fresh)
            line = f"Added a step after question {index + 1}; its words are marked {PLACEHOLDER!r}."
        elif action == "quiz.remove_step":
            index = self._step_index(body, args["block_id"], "step to remove")
            if len(body["questions"]) <= 1:
                raise Refusal("The quiz needs at least one step; its only step cannot be removed.")
            removed = body["questions"].pop(index)
            line = f"Removed step {removed['id']}."
        elif action in ("quiz.move_step_up", "quiz.move_step_down"):
            index = self._step_index(body, args["block_id"], "step to move")
            if action == "quiz.move_step_up":
                if index == 0:
                    raise Refusal("The first step cannot be moved up.")
                other = index - 1
                line = f"Moved step {index + 1} up."
            else:
                if index == len(body["questions"]) - 1:
                    raise Refusal("The last step cannot be moved down.")
                other = index + 1
                line = f"Moved step {index + 1} down."
            body["questions"][index], body["questions"][other] = \
                body["questions"][other], body["questions"][index]
        else:  # pragma: no cover - handle() has already refused every other action
            raise Refusal("This is not something this part can do.")

        problems = draft_problems(body)
        if problems:
            raise Refusal("The quiz draft cannot stand like that: " + problems[0])

        _finish_body(body)
        new_quiz_revision = current["revision"] + 1
        new_page_revision = page_record["revision"] + 1
        page_key, version = prior_page_body["page_key"], prior_page_body["version"]
        page_html, paste = _page_and_paste(body, style)
        new_file = self._store_file(command["client_id"], command["run_id"],
                                    f"{page_key}/{version}/r{new_page_revision}.html",
                                    page_html.encode("utf-8"))
        paste_file = self._store_file(command["client_id"], command["run_id"],
                                      f"{page_key}/{version}/r{new_page_revision}-paste.html",
                                      paste.encode("utf-8"))
        self._store_previews(command, quiz_id, body, new_quiz_revision, style)
        body["undo_point"] = current["revision"]
        body["page_revision"] = {"record_id": page_record["record_id"], "revision": new_page_revision,
                                 "html_file": new_file, "paste_ready_file": paste_file,
                                 "look_receipt": copy.deepcopy(prior_page_body.get("look_receipt")),
                                 "needs_look": prior_page_body.get("needs_look", False)}
        new_page_body = copy.deepcopy(prior_page_body)
        new_page_body.update(html_file=new_file, paste_ready_file=paste_file,
                             undo_point=page_record["revision"])
        scope = {k: command[k] for k in records.SCOPE}
        page_record_new = records.new("stored_record", **scope, kind="page_revision",
                                      record_id=page_record["record_id"],
                                      revision=new_page_revision, body=new_page_body)
        quiz_record_new = records.new("stored_record", **scope, kind="quiz", record_id=quiz_id,
                                      revision=new_quiz_revision, body=body)
        payload = self._payload(quiz_id, body, new_quiz_revision, style)
        state = "draft" if body["offered"] else "blocked"
        with self.store.transaction(command["client_id"]):
            self.store.put("page_revision", page_record_new)
            self.store.put("quiz", quiz_record_new)
            self._emit_card(command, quiz_id, new_quiz_revision, payload, state,
                            f"Quiz draft revision {new_quiz_revision}: {line}")
        details = {"quiz_id": quiz_id, "revision": new_quiz_revision,
                   "page_revision": {"record_id": page_record["record_id"],
                                     "revision": new_page_revision, "html_file": new_file},
                   "undo_point": current["revision"], "page_undo_point": page_record["revision"],
                   "offered": body["offered"], "placeholder_words": placeholder_problems(body),
                   "description": _one_line(line)}
        return records.result_for(command, "done",
                                  _one_line(f"{line} Quiz draft revision {current['revision']} is now "
                                            f"revision {new_quiz_revision}."),
                                  self._at(), details=details,
                                  object_refs=[{"kind": "quiz", "id": quiz_id,
                                                "revision": new_quiz_revision}],
                                  prior_version=current["revision"],
                                  observed_version=new_quiz_revision, evidence=new_file)

    def _change(self, command, action):
        _named(command["client_id"])
        args = command.get("inputs") or {}
        quiz_id = args.get("page")
        if not isinstance(quiz_id, str) or not ID.match(quiz_id):
            raise Refusal("The quiz draft is not an id.")
        return self._apply_change(command, action, quiz_id)

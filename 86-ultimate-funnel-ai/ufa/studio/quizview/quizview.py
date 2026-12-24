"""F72 — engine: quiz steps for the step view (the `quizview` module).

The six app commands of F64's contract (docs/CONTRACT.md section 2, "Quiz step commands"):

    quiz.step_pages      render the frame and every step of a saved quiz draft to stored preview files
                         with block maps (the `quiz-steps` payload and card)
    quiz.change_text     change the words of a question, an answer, a button or the frame at the
                         offset from the block map, by F39's text-change rule
    quiz.add_step        add a step after a neighbour, copying the look, with placeholder words
                         marked "to be written"
    quiz.remove_step     remove a step and re-check every path
    quiz.move_step_up    move a step up and re-check every path
    quiz.move_step_down  move a step down and re-check every path

The quiz draft is F63's `quiz` stored record (`ufa/journeys/quiz`). A change follows F39's revision
rules: it writes one new immutable revision of the quiz draft and of the quiz page it points at,
with an undo point, a page_history note F69 can list, one Release record and exactly one card, and
makes no model call. F63's rules are re-checked every time: every answer mapped to an approved
audience, every path ending at a reachable link, no question about a protected trait, no contact
details. Placeholder words marked "to be written" are marked in the draft and block it from being
offered for publishing until they are replaced.
"""
from __future__ import annotations

import copy
import re
from datetime import datetime, timezone

from ufa.adapters.skill06 import blocks
from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal
from ufa.journeys.quiz import checks as quiz_checks
from ufa.journeys.quiz import page as quiz_page
from ufa.journeys.quiz import rules
from ufa.releases.history import markup
from ufa.releases.history.history import NOTE_KIND

from . import render as R

_ID = {"type": "string", "pattern": R.ID_PATTERN}
_REV = {"type": "integer", "minimum": 1}
_PAGE_STEP = {"page": _ID, "revision": _REV, "block_id": _ID}

INPUT_SCHEMAS = {
    "quiz.step_pages": {"type": "object", "additionalProperties": False, "required": ["page", "revision"],
                        "properties": {"page": _ID, "revision": _REV}},
    "quiz.change_text": {"type": "object", "additionalProperties": False,
                         "required": ["page", "revision", "block_id", "offset", "old_words", "new_words"],
                         "properties": {**_PAGE_STEP, "offset": {"type": "integer", "minimum": 0},
                                        "old_words": {"type": "string", "minLength": 1},
                                        "new_words": {"type": "string"}}},
    "quiz.add_step": {"type": "object", "additionalProperties": False,
                      "required": ["page", "revision", "block_id"], "properties": dict(_PAGE_STEP)},
    "quiz.remove_step": {"type": "object", "additionalProperties": False,
                         "required": ["page", "revision", "block_id"], "properties": dict(_PAGE_STEP)},
    "quiz.move_step_up": {"type": "object", "additionalProperties": False,
                          "required": ["page", "revision", "block_id"], "properties": dict(_PAGE_STEP)},
    "quiz.move_step_down": {"type": "object", "additionalProperties": False,
                            "required": ["page", "revision", "block_id"], "properties": dict(_PAGE_STEP)},
}


class _Stop(Refusal):
    """A refusal carrying the Result fields this module returns."""

    def __init__(self, message, *, code="invalid_input", retry="never",
                 recovery="Look at the present version and ask again.", **extra):
        super().__init__(message)
        self.code = code
        self.retry = retry
        self.recovery = recovery
        self.extra = extra


class QuizView:
    """F72: quiz step previews and the no-model quiz draft changes over F63's quiz draft."""

    module = "quizview"
    ACTIONS = ("quiz.step_pages", "quiz.change_text", "quiz.add_step", "quiz.remove_step",
               "quiz.move_step_up", "quiz.move_step_down")
    INPUTS = INPUT_SCHEMAS

    def __init__(self, store, host, now=None):
        self.store, self.host = store, host
        self.now = now or (lambda: datetime.now(timezone.utc))

    def register(self, dispatcher):
        """Declare the six commands to F66's registry; none of them needs a model."""
        for action in self.ACTIONS:
            dispatcher.register(action, self.INPUTS[action], self.handle, no_model=True)

    def _at(self):
        moment = self.now() if callable(self.now) else self.now
        if isinstance(moment, str):
            moment = datetime.strptime(moment, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if getattr(moment, "tzinfo", None) is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return records.time_text(moment)

    # ---- the one door for commands ------------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        action = command["action"]
        if action not in self.ACTIONS:
            return records.result_for(command, "refused", "This is not something this part can do.", self._at(),
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        broken = validate.problems(command["inputs"], self.INPUTS[action], "F72", "inputs")
        if broken:
            raise records.ContractError("command", broken)
        try:
            if action == "quiz.step_pages":
                return self._step_pages(command)
            if action == "quiz.change_text":
                return self._change_text(command)
            if action == "quiz.add_step":
                return self._add_step(command)
            if action == "quiz.remove_step":
                return self._remove_step(command)
            return self._move_step(command, "up" if action == "quiz.move_step_up" else "down")
        except _Stop as stop:
            return self._refused(command, stop.code, str(stop), retry=stop.retry,
                                 recovery=stop.recovery, **stop.extra)
        except (NoClient, NotAvailable, Refusal) as exc:
            code = getattr(exc, "code", "invalid_input")
            if code not in ("invalid_input", "stale_revision", "conflict", "not_authorized", "unavailable",
                            "missing_prerequisite", "check_failed"):
                code = "invalid_input"
            return self._refused(command, code, str(exc),
                                 retry="after_fresh_diff" if code == "stale_revision" else "never",
                                 recovery="Look at the present version and ask again.")

    def _refused(self, command, code, message, *, retry="never",
                 recovery="Look at the present version and ask again.", **more):
        return records.result_for(command, "refused", R.one_line(message), self._at(), failure_code=code,
                                  retry=retry, recovery_action=R.one_line(recovery), **more)

    # ---- reading the saved quiz draft ---------------------------------------------------------------------
    def _load(self, command):
        R.named(command["client_id"])
        args = command["inputs"]
        page_id, wanted = args["page"], args["revision"]
        target = command.get("target") or {}
        if target.get("id") != page_id or target.get("kind") not in ("quiz", "page"):
            raise _Stop("The command's target is not this quiz draft.", code="invalid_input", retry="never",
                        recovery="Name the quiz draft as the target.")
        latest = self.store.get(command["client_id"], "quiz", page_id)
        if latest is None or latest.get("kind") != "quiz":
            raise _Stop("This quiz draft is not stored yet.", code="missing_prerequisite", retry="never",
                        recovery="Build and store the quiz draft first.")
        if (latest.get("run_id") != command["run_id"] or latest.get("record_id") != page_id
                or latest.get("location_id") != command["location_id"]
                or latest.get("workspace_id") != command["workspace_id"]):
            raise _Stop("The quiz draft is not part of this campaign.", code="invalid_input", retry="never",
                        recovery="Name a quiz draft of this campaign.")
        expected = command["expected_revision"]
        if expected not in (0, latest["revision"]):
            raise _Stop("It has changed since you last saw it.", code="stale_revision", retry="after_fresh_diff",
                        prior_version=expected, observed_version=latest["revision"],
                        recovery="Look at the present version first.")
        if wanted != latest["revision"]:
            message = ("A newer revision of this quiz draft is stored." if wanted < latest["revision"]
                       else "That revision is not there.")
            raise _Stop(message, code="stale_revision", retry="after_fresh_diff",
                        prior_version=wanted, observed_version=latest["revision"],
                        recovery="Look at the present version first.")
        if not isinstance(latest.get("body"), dict):
            raise _Stop("The stored quiz draft cannot be read.", code="missing_prerequisite", retry="never",
                        recovery="Build the quiz again.")
        return latest

    def _questions(self, record):
        body = record["body"]
        questions = body.get("questions")
        if not isinstance(questions, list) or not questions:
            raise _Stop("The stored quiz draft carries no step.", code="missing_prerequisite", retry="never",
                        recovery="Build the quiz again.")
        seen, out = set(), []
        for index, raw in enumerate(questions, 1):
            if not isinstance(raw, dict) or not isinstance(raw.get("id"), str) or not R.ID_RE.fullmatch(raw["id"]):
                raise _Stop(f"Step {index} of the quiz draft cannot be read.", code="missing_prerequisite",
                            retry="never", recovery="Build the quiz again.")
            if raw["id"] in seen:
                raise _Stop(f"Step {index} of the quiz draft repeats the id {raw['id']!r}.",
                            code="missing_prerequisite", retry="never", recovery="Build the quiz again.")
            seen.add(raw["id"])
            if not isinstance(raw.get("question"), str):
                raise _Stop(f"Step {index} of the quiz draft carries no question words.",
                            code="missing_prerequisite", retry="never", recovery="Build the quiz again.")
            options = raw.get("options")
            if not isinstance(options, list):
                raise _Stop(f"Step {index} of the quiz draft carries no answers.", code="missing_prerequisite",
                            retry="never", recovery="Build the quiz again.")
            clean, seen_options = [], set()
            for place, option in enumerate(options, 1):
                if (not isinstance(option, dict) or not isinstance(option.get("id"), str)
                        or not R.ID_RE.fullmatch(option["id"]) or not isinstance(option.get("label"), str)):
                    raise _Stop(f"Answer {place} of step {index} of the quiz draft cannot be read.",
                                code="missing_prerequisite", retry="never", recovery="Build the quiz again.")
                if option["id"] in seen_options:
                    raise _Stop(f"Step {index} repeats the answer id {option['id']!r}.",
                                code="missing_prerequisite", retry="never", recovery="Build the quiz again.")
                seen_options.add(option["id"])
                clean.append(copy.deepcopy(option))
            out.append({"id": raw["id"], "question": raw["question"], "required": raw.get("required", True),
                        "options": clean})
        return copy.deepcopy(out)

    def _page_shell(self, command, body):
        """The stored quiz page and its own <style> shell (Skill 71's page shell and the client's tokens)."""
        ref = body.get("page_revision")
        if not isinstance(ref, dict) or not isinstance(ref.get("record_id"), str):
            raise _Stop("The quiz draft has no stored page.", code="missing_prerequisite", retry="never",
                        recovery="Build the quiz again.")
        stored = self.store.get(command["client_id"], "page_revision", ref["record_id"])
        if stored is None or stored.get("kind") != "page_revision" or stored.get("run_id") != command["run_id"]:
            raise _Stop("The saved quiz page cannot be read.", code="missing_prerequisite", retry="never",
                        recovery="Build the quiz again.")
        if stored.get("revision") != ref.get("revision"):
            raise _Stop("The saved quiz page has moved on; read the quiz draft again.", code="conflict",
                        retry="after_fresh_diff", recovery="Read the quiz draft's present revision first.")
        try:
            raw = self.host.fetch_file(command["client_id"], command["run_id"],
                                       stored["body"]["html_file"]).decode("utf-8")
        except (NotAvailable, KeyError, TypeError, UnicodeDecodeError):
            raise _Stop("The saved quiz page cannot be read.", code="missing_prerequisite", retry="never",
                        recovery="Build the quiz again.") from None
        match = R.STYLE_RE.search(raw)
        if not match:
            raise _Stop("The saved quiz page carries no style shell.", code="missing_prerequisite", retry="never",
                        recovery="Build the quiz again.")
        return match.group(0), stored

    def _fields(self, record):
        body = record["body"]
        title = body.get("title")
        if not isinstance(title, str):
            raise _Stop("The stored quiz draft carries no title.", code="missing_prerequisite", retry="never",
                        recovery="Build the quiz again.")
        intro = body.get("intro")
        if intro is not None and not isinstance(intro, str):
            raise _Stop("The stored quiz draft's intro cannot be read.", code="missing_prerequisite", retry="never",
                        recovery="Build the quiz again.")
        skip_label = body.get("skip_label", rules.OPTIONAL_SKIP_LABEL)
        if not isinstance(skip_label, str) or not skip_label.strip():
            skip_label = rules.OPTIONAL_SKIP_LABEL
        return {"title": title, "intro": intro, "skip_label": skip_label,
                "questions": self._questions(record)}

    # ---- previews and the step pages ----------------------------------------------------------------------
    def _step_name(self, question, number):
        return rules.line(question.get("question") or "") or f"Step {number}"

    def _render_previews(self, record, style_block):
        body = record["body"]
        questions = self._questions(record)
        title, intro = body.get("title"), body.get("intro")
        if not isinstance(title, str) or (intro is not None and not isinstance(intro, str)):
            raise _Stop("The stored quiz draft cannot be read.", code="missing_prerequisite", retry="never",
                        recovery="Build the quiz again.")
        skip_label = body.get("skip_label", rules.OPTIONAL_SKIP_LABEL)
        if not isinstance(skip_label, str) or not skip_label.strip():
            skip_label = rules.OPTIONAL_SKIP_LABEL
        quiz_id, revision, total = record["record_id"], record["revision"], len(questions)
        previews = []

        section, slots = R.frame_section(title, intro, total)
        frame_page = f"{quiz_id}:frame"
        frame_html, shift = R.preview_document(style_block, title, section)
        previews.append({
            "key": "frame", "kind": "frame", "step_id": None, "question": None,
            "preview_page": frame_page, "file": R.preview_file_path(quiz_id, "frame", revision),
            "html": frame_html, "slots": [{**s, "start": s["start"] + shift, "end": s["end"] + shift}
                                          for s in slots],
            "block_map": R.preview_block_map(frame_html, frame_page, revision, "frame"),
        })
        for number, question in enumerate(questions, 1):
            qid = question["id"]
            section, slots = R.step_section(number, total, question, number == 1, title, intro, skip_label)
            preview_page = f"{quiz_id}:{qid}"
            step_title = f"{title} - {self._step_name(question, number)}"
            preview_html, shift = R.preview_document(style_block, step_title, section)
            previews.append({
                "key": qid, "kind": "step", "step_id": qid, "question": question, "number": number,
                "preview_page": preview_page, "file": R.preview_file_path(quiz_id, qid, revision),
                "html": preview_html, "slots": [{**s, "start": s["start"] + shift, "end": s["end"] + shift}
                                                for s in slots],
                "block_map": R.preview_block_map(preview_html, preview_page, revision, qid),
            })
        return previews

    def _payload(self, record, previews):
        frame, steps = previews[0], previews[1:]
        payload = {
            "quiz_id": record["record_id"], "revision": record["revision"],
            "frame": {"frame_page": frame["preview_page"], "frame_name": "Frame",
                      "preview_picture_ref": None, "block_map": frame["block_map"]},
            "steps": [{"step_id": p["step_id"], "step_number": index,
                       "step_name": self._step_name(p["question"], index),
                       "preview_page": p["preview_page"], "preview_picture_ref": None,
                       "block_map": p["block_map"]}
                      for index, p in enumerate(steps, 1)],
        }
        return R.check_quiz_steps(payload)

    def _store_file(self, client_id, run_id, path, content):
        kept = self.host.keep_file(client_id, run_id, path, content)
        if self.host.fetch_file(client_id, run_id, kept) != content:
            raise NotAvailable("the stored preview file did not read back as it was written")
        return kept

    def _store_previews(self, command, previews):
        for preview in previews:
            preview["file"] = self._store_file(command["client_id"], command["run_id"], preview["file"],
                                               preview["html"].encode("utf-8"))
        return previews

    def _step_pages(self, command):
        current = self._load(command)
        style_block, page_stored = self._page_shell(command, current["body"])
        previews = self._render_previews(current, style_block)
        payload = self._payload(current, previews)
        self._store_previews(command, previews)
        self._emit_steps_card(command, current, payload)
        message = (f"Quiz draft {current['record_id']} revision {current['revision']}: "
                   f"{len(payload['steps'])} step(s) and its frame.")
        return records.result_for(
            command, "done", R.one_line(message), self._at(), details=copy.deepcopy(payload),
            object_refs=[{"kind": "page", "id": page_stored["record_id"], "revision": page_stored["revision"]}],
            observed_version=current["revision"], evidence=previews[0]["file"])

    def _emit_steps_card(self, command, record, payload):
        origin_key = records.canonical(command["origin"]) if "origin" in command else ""
        at = self._at()
        event = records.new(
            "card_event", **{key: command[key] for key in records.SCOPE},
            event_id=f"card:{R.digest(command['client_id'], command['run_id'], 'quiz_steps', records.canonical(payload), origin_key, at)}",
            occurred_at=at, event_type="card", card_kind="quiz_steps",
            record={"kind": "quiz", "id": record["record_id"], "revision": record["revision"]},
            title=R.one_line(f"Quiz steps: {record['body'].get('title') or record['record_id']}"),
            state="done", pictures=[], content=copy.deepcopy(payload), next_actions=[])
        if "origin" in command:
            event["origin"] = copy.deepcopy(command["origin"])
        return self.store.emit(event)

    # ---- locating blocks and steps ------------------------------------------------------------------------
    def _locate_block(self, record, style_block, block_id, at_offset):
        previews = self._render_previews(record, style_block)
        matches = [(preview, block) for preview in previews for block in preview["block_map"]["blocks"]
                   if block["block_id"] == block_id]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise _Stop("That block id is not unique on this quiz draft.", code="conflict",
                        recovery="Read the step pages again and name one block.")
        qids = [question["id"] for question in self._questions(record)]
        if block_id in qids:
            preview = next(p for p in previews if p["kind"] == "step" and p["step_id"] == block_id)
            candidates = [b for b in preview["block_map"]["blocks"]
                          if b["kind"] in ("heading", "text", "button")
                          and b["start"] <= at_offset < b["end"]]
            if len(candidates) == 1:
                return preview, candidates[0]
            raise _Stop("The offset is not inside a word block of that step.",
                        details={"step_id": block_id, "offset": at_offset},
                        recovery="Use an offset inside a heading, text or button block from the block map.")
        raise _Stop("There is no block with that block id on this quiz draft.", retry="never",
                    recovery="Read the step pages first and name a block of a step or the frame.")

    def _step_id_for(self, record, style_block, block_id):
        qids = [question["id"] for question in self._questions(record)]
        if block_id in qids:
            return block_id
        for preview in self._render_previews(record, style_block):
            if preview["kind"] == "step" and any(b["block_id"] == block_id for b in preview["block_map"]["blocks"]):
                return preview["step_id"]
        raise _Stop("There is no step with that block id on this quiz draft.", retry="never",
                    recovery="Name a step or a block of a step from the step pages.")

    # ---- F63's rules and path re-check --------------------------------------------------------------------
    def _validate_fields(self, fields, body):
        bad = rules.line_problem(fields["title"])
        if bad:
            raise _Stop("title: " + bad, recovery="Give the title as one plain line of 1 to 300 characters.")
        if fields["intro"] is not None:
            bad = rules.line_problem(fields["intro"])
            if bad:
                raise _Stop("intro: " + bad, recovery="Give the intro as one plain line of 1 to 300 characters.")
        bad = rules.line_problem(fields["skip_label"])
        if bad:
            raise _Stop("button label: " + bad, recovery="Give the button words as one plain line of 1 to 300 characters.")

        questions = fields["questions"]
        if not isinstance(questions, list) or not questions:
            raise _Stop("A quiz needs at least one step.", recovery="Add or keep at least one step.")
        approved = [row["tag"] for row in (body.get("audiences") or [])
                    if isinstance(row, dict) and isinstance(row.get("tag"), str)]
        links = body.get("result_links") if isinstance(body.get("result_links"), dict) else {}
        default_key = body.get("default_key") or rules.DEFAULT_KEY

        seen_questions, seen_options, raw = set(), set(), []
        for number, question in enumerate(questions, 1):
            if (not isinstance(question, dict) or not isinstance(question.get("id"), str)
                    or not R.ID_RE.fullmatch(question["id"])):
                raise _Stop(f"question {number} has no valid id.", recovery="Read the step pages again.")
            if question["id"] in seen_questions:
                raise _Stop(f"question {number} repeats the id {question['id']!r}.",
                            recovery="Read the step pages again.")
            seen_questions.add(question["id"])
            options = question.get("options")
            if not isinstance(options, list):
                raise _Stop(f"question {number} carries no answers.", recovery="Read the step pages again.")
            clean = []
            for place, option in enumerate(options, 1):
                if (not isinstance(option, dict) or not isinstance(option.get("id"), str)
                        or not R.ID_RE.fullmatch(option["id"])):
                    raise _Stop(f"answer {place} of question {number} has no valid id.",
                                recovery="Read the step pages again.")
                if option["id"] in seen_options:
                    raise _Stop(f"answer {place} of question {number} repeats the id {option['id']!r}.",
                                recovery="Read the step pages again.")
                seen_options.add(option["id"])
                clean.append({"label": option.get("label"), "tag": option.get("tag")})
            raw.append({"question": question.get("question"), "required": question.get("required"),
                        "options": clean})
        _, problems = rules.question_problems(raw, approved)
        if problems:
            raise _Stop("The quiz is refused: " + "; ".join(problems[:8]),
                        recovery="Correct what is named and ask again.")

        for tag in approved:
            if not isinstance(links.get(tag), str) or not links[tag].strip():
                raise _Stop(f"the result for {tag!r} has no reachable link, so a path would end nowhere.",
                            recovery="Restore that result link before changing the steps.")
        if not isinstance(links.get(default_key), str) or not links[default_key].strip():
            raise _Stop("the default result has no reachable link, so a path would end nowhere.",
                        recovery="Restore the default result link before changing the steps.")
        count = rules.path_count(questions)
        if count > rules.MAX_PATHS:
            raise _Stop(f"the quiz has {count} answer paths; a quiz of at most {rules.MAX_PATHS} paths is "
                        "built so every path can be played.",
                        recovery="Remove a step or an answer so the quiz has fewer paths.")
        try:
            table = rules.data_table(questions, R.links_info(body))
        except (Refusal, KeyError, TypeError) as exc:
            raise _Stop(f"the quiz's answer table cannot be built: {exc}",
                        recovery="Restore the quiz's results before changing the steps.") from None
        for path in rules.answer_paths(questions):
            try:
                key, _link = rules.resolve_link(table, path)
            except Refusal as exc:
                raise _Stop(str(exc),
                            recovery="Map every answer and give every result a link before changing the steps.") from None
            if key not in links or not isinstance(links.get(key), str) or not links[key].strip():
                raise _Stop(f"a path ends at {key!r}, which has no reachable link.",
                            recovery="Give that result a link before changing the steps.")
        return table, rules.path_table(questions, table)

    @staticmethod
    def _placeholder_entries(fields):
        entries = []

        def add(step_id, field, option_id, words):
            if isinstance(words, str) and R.PLACEHOLDER_MARKER.search(words):
                entries.append({"step_id": step_id, "field": field, "option_id": option_id, "words": words})

        add(None, "title", None, fields.get("title"))
        add(None, "intro", None, fields.get("intro"))
        add(None, "skip_label", None, fields.get("skip_label"))
        for question in fields.get("questions") or []:
            if not isinstance(question, dict):
                continue
            add(question.get("id"), "question", None, question.get("question"))
            for option in question.get("options") or []:
                if isinstance(option, dict):
                    add(question.get("id"), "answer", option.get("id"), option.get("label"))
        return entries

    # ---- rendering the quiz page from the draft -----------------------------------------------------------
    def _render_full_page(self, body, style_block):
        questions, title, intro = body["questions"], body["title"], body["intro"]
        skip_label = body.get("skip_label", rules.OPTIONAL_SKIP_LABEL)
        links = R.links_info(body)
        total = len(questions)
        screens = [R.step_section(number, total, question, number == 1, title, intro, skip_label,
                                  hidden=number != 1)[0]
                   for number, question in enumerate(questions, 1)]
        for row in links["audiences"]:
            screens.append(R.result_section(row["tag"], row.get("name") or row.get("tag"), row["link"]))
        default_key = body.get("default_key") or rules.DEFAULT_KEY
        screens.append(R.result_section(default_key, "Start here", links["links"][default_key]))
        data_json = records.canonical(body["answer_table"]).replace("</", "<\\/")
        table_script = f'<script type="application/json" id="ufa-quiz-data">{data_json}</script>'
        logic_script = f"<script>\n{quiz_page.QUIZ_SCRIPT}\n</script>"
        paste_ready = style_block + "\n" + "\n".join(screens) + "\n" + table_script + "\n" + logic_script + "\n"
        page_html = ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
                     '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
                     f'<title>{R.escape_html(title)}</title>\n</head>\n<body>\n{paste_ready}</body>\n</html>\n')
        return page_html, paste_ready, links

    # ---- one committed change -----------------------------------------------------------------------------
    def _commit(self, command, current, style_block, page_stored, fields, description, change):
        body = current["body"]
        table, paths = self._validate_fields(fields, body)
        placeholders = self._placeholder_entries(fields)
        publish_blocked = bool(placeholders)
        new_quiz_rev = current["revision"] + 1
        page_record_id = page_stored["record_id"]
        new_page_rev = page_stored["revision"] + 1

        new_body = copy.deepcopy(body)
        new_body.update(title=fields["title"], intro=fields["intro"], skip_label=fields["skip_label"],
                        questions=copy.deepcopy(fields["questions"]), answer_table=table,
                        answer_paths=paths, path_count=len(paths), placeholder_words=placeholders,
                        publish_blocked=publish_blocked,
                        publish_blocked_reason=R.PLACEHOLDER_REASON if publish_blocked else None,
                        undo_point=current["revision"])

        preview_record = {"record_id": current["record_id"], "revision": new_quiz_rev, "body": new_body}
        previews = self._render_previews(preview_record, style_block)
        payload = self._payload(preview_record, previews)

        page_html, paste_ready, links = self._render_full_page(new_body, style_block)
        measured = quiz_checks.measured_problems(
            {"html": page_html, "paste_ready": paste_ready, "token_css": style_block},
            new_body["questions"], links, table)
        if measured:
            raise _Stop("the quiz page would not pass F63's measured checks: " + "; ".join(measured[:8]),
                        recovery="Correct the words or steps so F63's checks pass.")
        try:
            block_plan = blocks.plan_blocks(paste_ready, rules.QUIZ_PAGE_KEY, 0)
        except blocks.BlockPlanError as exc:
            raise _Stop("the quiz page cannot be cut into code blocks: " + str(exc),
                        recovery="Correct the words or steps so the page can be cut into code blocks.") from None

        # Everything is checked. Store the files, then write the revisions and their records in one transaction.
        self._store_previews(command, previews)
        page_html_file = self._store_file(
            command["client_id"], command["run_id"],
            f"{new_body['page_key']}/{new_body['version']}/r{new_page_rev}.html", page_html.encode("utf-8"))
        page_paste_file = self._store_file(
            command["client_id"], command["run_id"],
            f"{new_body['page_key']}/{new_body['version']}/r{new_page_rev}-paste.html",
            paste_ready.encode("utf-8"))
        page_body = copy.deepcopy(page_stored["body"])
        page_body.update(html_file=page_html_file, paste_ready_file=page_paste_file,
                         undo_point=page_stored["revision"],
                         needs_look=page_stored["body"].get("needs_look", False),
                         look_receipt=copy.deepcopy(page_stored["body"].get("look_receipt")))
        new_body["page_revision"] = {
            "record_id": page_record_id, "revision": new_page_rev, "html_file": page_html_file,
            "paste_ready_file": page_paste_file,
            "look_receipt": copy.deepcopy(page_stored["body"].get("look_receipt")),
            "needs_look": page_stored["body"].get("needs_look", False),
        }
        new_body["blocks"] = blocks.public_blocks(block_plan)
        new_body["previews"] = {
            "frame": {"preview_page": previews[0]["preview_page"], "file": previews[0]["file"]},
            "steps": [{"step_id": p["step_id"], "preview_page": p["preview_page"], "file": p["file"]}
                      for p in previews[1:]],
        }
        scope = {key: command[key] for key in records.SCOPE}
        quiz_record = records.new("stored_record", **scope, kind="quiz", record_id=current["record_id"],
                                  revision=new_quiz_rev, body=new_body)
        page_record = records.new("stored_record", **scope, kind="page_revision", record_id=page_record_id,
                                  revision=new_page_rev, body=page_body)
        at = self._at()
        note = records.new("stored_record", **scope, kind=NOTE_KIND,
                           record_id=f"{page_record_id}:r{new_page_rev}", revision=1,
                           body={"page_key": new_body["page_key"], "version": new_body["version"],
                                 "revision": new_page_rev, "at": at, "by": R.maker(command),
                                 "change_kind": "change", "description": R.one_line(description)})
        component = change.get("component")
        release = records.new(
            "release", **scope,
            release_id=f"release:{R.digest(command['client_id'], command['run_id'], command['command_id'], new_page_rev)}",
            revision=1, before=R.release_refs(page_stored["body"], component),
            after=R.release_refs(page_body, component), expected_version=page_stored["revision"],
            observed_version=new_page_rev, restore_ref=page_stored["body"]["html_file"], state="applied")
        lines = [description]
        if placeholders:
            lines.append(f"{len(placeholders)} placeholder word(s) marked 'to be written' remain; "
                         "this quiz draft cannot be offered for publishing.")
        lines.append(f"Quiz draft revision {new_quiz_rev}; undo point is revision {current['revision']}.")
        card = records.new(
            "card_event", **scope,
            event_id=f"card:{R.digest(command['client_id'], current['record_id'], new_quiz_rev)}",
            occurred_at=at, event_type="card", card_kind="quiz",
            record={"kind": "quiz", "id": current["record_id"], "revision": new_quiz_rev},
            title=R.one_line(f"Quiz draft: {new_body['title']}"),
            state="blocked" if placeholders else "draft", pictures=[],
            content={"lines": [R.one_line(line) for line in lines if str(line).strip()],
                     "choices": [R.one_line(row.get("name") or row.get("tag") or "audience")
                                 for row in body.get("audiences") or [] if isinstance(row, dict)]},
            next_actions=[])
        if "origin" in command:
            card["origin"] = copy.deepcopy(command["origin"])

        with self.store.transaction(command["client_id"]):
            self.store.put("quiz", quiz_record)
            self.store.put("page_revision", page_record)
            self.store.put(NOTE_KIND, note)
            self.store.put("release", release)
            self.store.emit(card)

        message = (f"{description} Revision {current['revision']} is now revision {new_quiz_rev} "
                   f"of quiz draft {current['record_id']}.")
        if publish_blocked:
            message += " It carries placeholder words marked 'to be written' and cannot be offered for publishing."
        details = {"quiz": current["record_id"], "revision": new_quiz_rev, "page_revision": new_page_rev,
                   "undo_point": current["revision"], "description": R.one_line(description),
                   "publish_blocked": publish_blocked, "placeholder_words": placeholders,
                   "changed": change.get("changed") or []}
        return records.result_for(
            command, "done", R.one_line(message), at, details=details,
            object_refs=[{"kind": "page", "id": page_record_id, "revision": new_page_rev}],
            prior_version=current["revision"], observed_version=new_quiz_rev, evidence=page_html_file)

    # ---- quiz.change_text ---------------------------------------------------------------------------------
    @staticmethod
    def _splice_slot(slot, offset, old_words, new_words):
        source, raw = slot["source"], slot["raw"]
        rel = offset - slot["start"]
        if rel < 0 or rel + len(old_words) > len(source) or source[rel:rel + len(old_words)] != old_words:
            raise _Stop("The old words do not match the words of this block at that position.",
                        details={"current_text": raw, "offset": offset},
                        recovery="Read the present words from the step pages and ask again.")
        boundaries, at = {0: 0}, 0
        for index, ch in enumerate(raw):
            at += len(R.escape_html(ch))
            boundaries[at] = index + 1
        if rel not in boundaries or rel + len(old_words) not in boundaries:
            raise _Stop("The change falls inside an HTML symbol; change whole words instead.",
                        recovery="Choose whole words of the block.")
        return raw[:boundaries[rel]] + new_words + raw[boundaries[rel + len(old_words)]:]

    def _change_text(self, command):
        current = self._load(command)
        args = command["inputs"]
        block_id, offset = args["block_id"], args["offset"]
        old_words, new_words = args["old_words"], args["new_words"]
        body = current["body"]
        style_block, page_stored = self._page_shell(command, body)
        if "<" in new_words or ">" in new_words:
            raise _Stop("The new words carry markup; a text change never alters a tag.",
                        recovery="Give plain words without angle brackets.")
        if old_words == new_words:
            raise _Stop("The new words are the same as the old words.", recovery="Give different words.")
        preview, block = self._locate_block(current, style_block, block_id, offset)
        if block["kind"] not in ("heading", "text", "button"):
            raise _Stop("Only the words of a question, an answer, a button or the frame can be changed.",
                        recovery="Choose a heading, text or button block from the step pages.")
        end = offset + len(old_words)
        if not (block["start"] <= offset and end <= block["end"]):
            raise _Stop("The offset is not inside the block named.",
                        details={"block_id": block_id, "block_start": block["start"],
                                 "block_end": block["end"], "offset": offset},
                        recovery="Use an offset from the block map of this preview.")
        slot, effective, whole_slot = None, offset, False
        plan = markup.find_changes(preview["html"], old_words, new_words, offset)
        if plan["ok"]:
            slot = next((item for item in preview["slots"]
                         if item["start"] <= offset and end <= item["end"]
                         and block["start"] <= item["start"] and item["end"] <= block["end"]), None)
            if slot is None:
                raise _Stop("Those words are not a word of a question, an answer, a button or the frame.",
                            details={"current_text": markup.Page(preview["html"]).visible_text()},
                            recovery="Choose words of a question, an answer, a button or the frame.")
        elif offset == block["start"]:
            candidates = [item for item in preview["slots"]
                          if block["start"] <= item["start"] and item["end"] <= block["end"]
                          and (item["source"] == old_words or item["raw"] == old_words)]
            if len(candidates) == 1:
                slot, effective, whole_slot = candidates[0], candidates[0]["start"], True
        if slot is None:
            raise _Stop(plan["message"], details=plan.get("details") or {},
                        recovery="Read the present words from the step pages and ask again.")

        new_text = new_words if whole_slot else self._splice_slot(slot, effective, old_words, new_words)
        if new_text == slot["raw"]:
            raise _Stop("The new words are the same as the old words.", recovery="Give different words.")

        fields = self._fields(current)
        target = slot["field"]
        if target == "title":
            fields["title"] = new_text
        elif target == "intro":
            fields["intro"] = new_text
        elif target == "skip_label":
            fields["skip_label"] = new_text
        elif target in ("question", "answer"):
            question = next((item for item in fields["questions"] if item["id"] == slot["step_id"]), None)
            if question is None:
                raise _Stop("The step this word belongs to is no longer in the quiz draft.",
                            code="stale_revision", retry="after_fresh_diff",
                            recovery="Read the quiz draft's present revision first.")
            if target == "question":
                question["question"] = new_text
            else:
                option = next((item for item in question["options"] if item["id"] == slot["option_id"]), None)
                if option is None:
                    raise _Stop("The answer this word belongs to is no longer in the quiz draft.",
                                code="stale_revision", retry="after_fresh_diff",
                                recovery="Read the quiz draft's present revision first.")
                option["label"] = new_text
        else:
            raise _Stop("Those words cannot be changed.",
                        recovery="Choose words of a question, an answer, a button or the frame.")

        changed = [{"field": target, "step_id": slot.get("step_id"), "option_id": slot.get("option_id"),
                    "offset": effective, "old_words": old_words, "new_words": new_words}]
        description = R.one_line(f"Changed words from {old_words.strip()} to {new_words.strip()}")
        return self._commit(command, current, style_block, page_stored, fields, description,
                            {"component": slot.get("step_id") or "frame", "changed": changed})

    # ---- quiz.add_step, quiz.remove_step and quiz.move_step_up / down -------------------------------------
    @staticmethod
    def _next_step_number(questions):
        numbers = []
        for question in questions:
            match = re.match(r"^q(\d+)$", str(question.get("id") or ""))
            if match:
                numbers.append(int(match.group(1)))
        number = (max(numbers) if numbers else 0) + 1
        taken = {str(q.get("id")) for q in questions}
        taken |= {str(o.get("id")) for q in questions for o in q.get("options") or [] if isinstance(o, dict)}
        while f"q{number}" in taken or any(f"q{number}{letter}" in taken for letter in rules._LETTERS):
            number += 1
        return number

    def _add_step(self, command):
        current = self._load(command)
        body = current["body"]
        style_block, page_stored = self._page_shell(command, body)
        neighbour_id = self._step_id_for(current, style_block, command["inputs"]["block_id"])
        fields = self._fields(current)
        questions = fields["questions"]
        index = next((i for i, q in enumerate(questions) if q["id"] == neighbour_id), None)
        if index is None:
            raise _Stop("There is no step with that block id on this quiz draft.", recovery="Read the step pages again.")
        neighbour = questions[index]
        number = self._next_step_number(questions)
        new_id = f"q{number}"
        options = []
        for place, option in enumerate(neighbour.get("options") or [], 1):
            letter = (rules._LETTERS[place - 1] if 1 <= place <= len(rules._LETTERS) else str(place))
            options.append({"id": f"q{number}{letter}", "label": f"To be written: answer {letter}",
                            "tag": option.get("tag")})
        if not options:
            raise _Stop("The neighbour step has no answer to copy the look from.",
                        recovery="Choose a step that has at least one answer.")
        new_question = {"id": new_id, "question": "To be written: new question",
                        "required": bool(neighbour.get("required", True)), "options": options}
        questions.insert(index + 1, new_question)
        description = R.one_line(f"Added step {new_id} after step {neighbour_id} with placeholder words marked 'to be written'.")
        return self._commit(command, current, style_block, page_stored, fields, description,
                            {"component": new_id,
                             "changed": [{"field": "step", "step_id": new_id, "after": neighbour_id}]})

    def _remove_step(self, command):
        current = self._load(command)
        body = current["body"]
        style_block, page_stored = self._page_shell(command, body)
        step_id = self._step_id_for(current, style_block, command["inputs"]["block_id"])
        fields = self._fields(current)
        questions = fields["questions"]
        if len(questions) <= 1:
            raise _Stop("A quiz needs at least one step; the last step cannot be removed.", retry="never",
                        recovery="Keep at least one step in the quiz.")
        index = next((i for i, q in enumerate(questions) if q["id"] == step_id), None)
        if index is None:
            raise _Stop("There is no step with that block id on this quiz draft.", recovery="Read the step pages again.")
        questions.pop(index)
        description = R.one_line(f"Removed step {step_id}.")
        return self._commit(command, current, style_block, page_stored, fields, description,
                            {"component": step_id,
                             "changed": [{"field": "step", "step_id": step_id, "action": "removed"}]})

    def _move_step(self, command, direction):
        current = self._load(command)
        body = current["body"]
        style_block, page_stored = self._page_shell(command, body)
        step_id = self._step_id_for(current, style_block, command["inputs"]["block_id"])
        fields = self._fields(current)
        questions = fields["questions"]
        index = next((i for i, q in enumerate(questions) if q["id"] == step_id), None)
        if index is None:
            raise _Stop("There is no step with that block id on this quiz draft.", recovery="Read the step pages again.")
        if direction == "up":
            if index == 0:
                raise _Stop("The first step cannot be moved up.", recovery="Choose a step that has one above it.")
            other = index - 1
        else:
            if index == len(questions) - 1:
                raise _Stop("The last step cannot be moved down.", recovery="Choose a step that has one below it.")
            other = index + 1
        questions[index], questions[other] = questions[other], questions[index]
        description = R.one_line(f"Moved step {step_id} {direction}.")
        return self._commit(command, current, style_block, page_stored, fields, description,
                            {"component": step_id,
                             "changed": [{"field": "step", "step_id": step_id, "action": direction}]})

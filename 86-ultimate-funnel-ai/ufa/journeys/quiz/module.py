"""F63 - Quiz that picks the page: build the quiz page, check it, look at it, install and publish.

Entry points:
  Quiz(store, host=host, skill06=..., skill71=..., now=None, design_root=None)
    .build(client_id, run_id, questions=..., brand=..., brand_file=..., title=..., intro=...,
           binding_id=None, principal=None, origin=None)
        -> the offered `quiz` stored record; raises Refusal or Conflict when the quiz is refused
           or has not passed the measured checks and the look
    .quiz(client_id, run_id)
        -> the offered `quiz` stored record, or None
    .install(client_id, run_id, ...)
        -> the Result of Skill 6's `page.install`: the page inside Convert & Flow, not published
    .publish(client_id, run_id, page_id=..., approval_refs=...)
        -> the Result of Skill 6's `page.publish`; the owner's decided publish yes is required

The build prepares the page revision and the owner's own record of every answer path and installs
nothing. The page's code goes into Convert & Flow only through F25's adapter, as one code block or
several in the page's own order, never to an outside host. Nothing here asks a visitor for contact
details: the chosen tag travels in the result link (aud=<tag>&pick=1) to the landing page's form.
"""
from __future__ import annotations

import hashlib
import json
import textwrap
from datetime import datetime, timezone
from urllib.parse import urlsplit

from ufa.adapters.skill06 import blocks
from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import Conflict, NoClient, NotAvailable, Refusal
from ufa.releases.history.history import write_note

from . import checks, page, rules

QUIZ_KIND = "quiz"
PAGE_REVISION_KIND = "page_revision"
CREATED_BY = {"kind": "engine", "id": "ufa.quiz"}


class Quiz:
    """F63 - the quiz that picks the page. `store` is F04's Records and Emitter, `host` F01's host."""

    module = "quiz"

    def __init__(self, store, *, host, skill06=None, skill71=None, design_root=None, now=None):
        self.store, self.host, self.skill06, self.skill71 = store, host, skill06, skill71
        self.design_root = design_root
        self.now = now or (lambda: datetime.now(timezone.utc))

    # ---- small helpers ----------------------------------------------------------------------------
    def _at(self):
        return records.time_text(self.now())

    def _named(self, client_id):
        if not isinstance(client_id, str) or not client_id.strip():
            raise NoClient("no client is named")
        return client_id

    def _bounded_id(self, *parts, prefix="q"):
        raw = ":".join(str(part) for part in parts)
        if len(raw) <= 128 and not validate.problems(raw, {"$ref": "#/$defs/id"}, "common.json"):
            return raw
        return f"{prefix}:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]

    def _quiz_id(self, run_id):
        return self._bounded_id(run_id, "quiz", prefix="quiz")

    def _event_id(self, *parts):
        return "ev:" + hashlib.sha256("|".join(str(part) for part in parts).encode("utf-8")).hexdigest()[:40]

    def _key(self, *parts):
        return "q63:" + hashlib.sha256("|".join(str(part) for part in parts).encode("utf-8")).hexdigest()[:40]

    def _need(self, module, name):
        if module is None:
            raise Refusal(f"the {name} adapter is not connected to this feature")
        return module

    def _plan(self, client_id, run_id):
        found = [record for record in (self.store.find(client_id, "page_plan", run_id=run_id) or [])
                 if record.get("kind") == "page_plan"]
        if not found:
            raise Refusal("there is no page plan for this campaign; build the page plan first (F61)")
        return found[-1]

    def _next_revision(self, client_id, record_id):
        number = 1
        while self.store.get(client_id, PAGE_REVISION_KIND, record_id, revision=number) is not None:
            number += 1
        return number

    def _binding_id(self, client_id, binding_id):
        if binding_id is not None:
            if validate.problems(binding_id, {"$ref": "#/$defs/id"}, "common.json"):
                raise Refusal(f"{binding_id!r} is not a binding id")
            return binding_id
        found = self.store.find(client_id, "binding") or []
        if len(found) == 1:
            return found[0]["binding_id"]
        if not found:
            raise Refusal("the client's binding is not stored; the look and the install need the binding_id")
        raise Refusal("name the binding_id: this client has more than one binding stored")

    def _brand_doc(self, client_id, run_id, brand, brand_file):
        if brand is not None:
            if not isinstance(brand, dict):
                raise Refusal("brand must be the client's brand record (an object)")
            return brand
        if brand_file is not None:
            try:
                raw = self.host.fetch_file(client_id, run_id, brand_file)
            except (NotAvailable, Refusal, OSError) as exc:
                raise Refusal(f"the brand file {brand_file!r} cannot be read: {exc}") from None
            try:
                doc = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise Refusal("the brand file is not readable JSON") from None
            if not isinstance(doc, dict):
                raise Refusal("the brand file is not an object")
            return doc
        raise Refusal("the client's brand is needed so the quiz page is drawn with the client's tokens; "
                      "pass brand or brand_file")

    def _look_answer(self, result):
        """(passed, receipt, failing lines, why) from Skill 71's page.check look-only Result."""
        if not isinstance(result, dict):
            return False, None, [], "the look gave no answer"
        state = result.get("state")
        details = result.get("details") if isinstance(result.get("details"), dict) else {}
        receipt = details.get("look_receipt")
        if receipt is not None:
            try:
                receipt = records.check_shape("look_receipt", receipt)
            except records.ContractError as exc:
                return False, None, [], f"the look receipt is not valid: {exc}"
        failing = [str(item) for item in (details.get("failing_lines") or [])]
        if isinstance(receipt, dict):
            failing += [str(item) for item in (receipt.get("failing_lines") or []) + (receipt.get("automatic_fails") or [])]
        failing = [item for item in failing if item.strip()]
        passed = (state == "done" and details.get("passed") is True and isinstance(receipt, dict)
                  and receipt.get("status") == "passed" and not failing)
        if passed:
            return True, receipt, [], None
        if state == "unknown":
            return False, receipt, failing, ("the look did not finish (unknown): "
                                             + str(result.get("message") or "no answer came back"))
        if state != "done":
            return False, receipt, failing, (f"the look did not finish ({state}): "
                                             + str(result.get("message") or "no answer came back"))
        status = receipt.get("status") if isinstance(receipt, dict) else "missing"
        lines = [rules.line(item) for item in failing[:6]]
        why = f"the look is {status}" + (": " + "; ".join(lines) if lines else "")
        return False, receipt, failing, why

    # ---- readers ----------------------------------------------------------------------------------
    def quiz(self, client_id, run_id):
        """The offered quiz record for this campaign, or None."""
        client = self._named(client_id)
        return self.store.get(client, QUIZ_KIND, self._quiz_id(run_id))

    # ---- 1. build: questions and audience links -> checked page -> look-only look -> offered record ---
    def build(self, client_id, run_id, *, questions, brand=None, brand_file=None, title=None, intro=None,
              binding_id=None, principal=None, origin=None):
        """Build the quiz and offer it only when its measured checks and the look have passed.

        Raises Refusal when the plan, the questions, a result link, the brand or the page checks
        refuse it, and Conflict when this campaign already has a quiz for another request. The same
        request returns the record already built.
        """
        client = self._named(client_id)
        plan_record = self._plan(client, run_id)
        plan = plan_record["body"]
        title = rules.DEFAULT_TITLE if title is None else title
        bad = rules.line_problem(title)
        if bad:
            raise Refusal("title: " + bad)
        if intro is not None:
            bad = rules.line_problem(intro)
            if bad:
                raise Refusal("intro: " + bad)
        links_info = rules.build_links(plan)
        normalized, problems = rules.question_problems(questions, links_info["order"])
        if problems:
            raise Refusal("the quiz is refused: " + "; ".join(problems[:8]))
        count = rules.path_count(normalized)
        if count > rules.MAX_PATHS:
            raise Refusal(f"the quiz has {count} answer paths; a quiz of at most {rules.MAX_PATHS} paths is "
                          "built so every path can be played")
        brand_doc = self._brand_doc(client, run_id, brand, brand_file)
        table = rules.data_table(normalized, links_info)
        digest = rules.request_digest(client, run_id, plan_record, table, normalized, title, intro, brand_doc)
        existing = self.store.get(client, QUIZ_KIND, self._quiz_id(run_id))
        if existing is not None:
            if existing["body"].get("request_digest") == digest:
                return existing
            raise Conflict("this campaign already has a quiz for another request; nothing was changed")

        rendered = page.build_page(brand_doc, table, normalized, links_info, title, intro,
                                   design_root=self.design_root)
        problems = checks.measured_problems(rendered, normalized, links_info, table)
        if problems:
            raise Refusal("the quiz page did not pass the measured checks: " + "; ".join(problems[:8]))

        scope = {key: plan_record[key] for key in records.SCOPE}
        record_id = f"{run_id}:{rules.QUIZ_PAGE_KEY}:{rules.VERSION}"
        revision = self._next_revision(client, record_id)
        html_file = self.host.keep_file(client, run_id, f"{rules.QUIZ_PAGE_KEY}/{rules.VERSION}/r{revision}.html",
                                        rendered["html"].encode("utf-8"))
        paste_file = self.host.keep_file(
            client, run_id, f"{rules.QUIZ_PAGE_KEY}/{rules.VERSION}/r{revision}-paste.html",
            rendered["paste_ready"].encode("utf-8"))
        design_doc = rendered["design_record"]
        design_raw = records.canonical(design_doc).encode("utf-8")
        design_file = self.host.keep_file(
            client, run_id, f"{rules.QUIZ_PAGE_KEY}/{rules.VERSION}/r{revision}-design-record.json", design_raw)
        # the quiz's own words, where page.check looks for them: without these it is held to the landing page's words
        words = [title, intro] + [text for one in normalized for text in (one["question"], *(o["label"] for o in one["options"]))]
        self.host.keep_file(client, run_id, f"{rules.QUIZ_PAGE_KEY}/{rules.VERSION}/r{revision}-words/copy/public-copy.md",
                            ("\n\n".join(filter(None, words)) + "\n").encode("utf-8"))
        design_record = records.check_shape("design_record", {
            "layout": design_doc["layout"], "direction": design_doc["direction"],
            "token_version": design_doc["token_version"], "sections": list(design_doc["sections"]),
            "file": design_file, "sha256": hashlib.sha256(design_raw).hexdigest()})
        try:
            block_plan = blocks.plan_blocks(rendered["paste_ready"], rules.QUIZ_PAGE_KEY, 0)
        except blocks.BlockPlanError as exc:
            raise Refusal("the quiz page cannot be cut into code blocks: " + str(exc)) from None
        body = records.check_shape("page_revision", {
            "page_key": rules.QUIZ_PAGE_KEY, "version": rules.VERSION, "page_kind": "quiz",
            "visitor_temperature": plan.get("visitor_temperature") or "cold",
            "promise_id": plan.get("promise_id"), "html_file": html_file, "paste_ready_file": paste_file,
            "pictures": [], "copy_revision": plan.get("offer_revision") or 1, "creative_ids": [],
            "form_id": None, "scripts": [], "destination_id": None, "design_system": 2,
            "design_record": design_record, "look_receipt": None, "version_b": None,
            "undo_point": None, "needs_look": True})
        principal = dict(principal) if principal is not None else dict(CREATED_BY)
        made_by = {**scope, "principal": principal, "origin": origin}
        with self.store.transaction(client):
            self.store.put(PAGE_REVISION_KIND, records.new(
                "stored_record", **scope, kind=PAGE_REVISION_KIND, record_id=record_id, revision=revision, body=body))
            write_note(self.store, made_by, record_id, body, revision, self._at(), "Built the quiz page")

        binding = self._binding_id(client, binding_id)
        skill71 = self._need(self.skill71, "skill71")
        look_key = self._key("look", run_id, record_id, revision)
        look_command = records.new(
            "command", **scope, command_id=f"cmd:{look_key}", request_key=look_key, source_channel="chat",
            principal=principal, binding_id=binding, action="page.check", target={"kind": "page", "id": record_id},
            expected_revision=revision,
            inputs={"page_key": rules.QUIZ_PAGE_KEY, "version": rules.VERSION, "revision": revision,
                    "with_look": True, "look_only": True}, approval_refs=[])
        result = skill71.handle(look_command)
        passed, receipt, _failing, why = self._look_answer(result)
        if receipt is not None:
            newer = self._next_revision(client, record_id)
            body = records.check_shape("page_revision", dict(body, look_receipt=receipt, needs_look=not passed))
            with self.store.transaction(client):
                self.store.put(PAGE_REVISION_KIND, records.new(
                    "stored_record", **scope, kind=PAGE_REVISION_KIND, record_id=record_id, revision=newer, body=body))
                write_note(self.store, made_by, record_id, body, newer, self._at(),
                           f"The look {'passed' if passed else 'did not pass'} on revision {revision}")
            revision = newer
        if not passed:
            raise Refusal("the quiz is not offered: " + str(why))

        at = self._at()
        path_rows = rules.path_table(normalized, table)
        quiz_id = self._quiz_id(run_id)
        quiz_body = {
            "schema_version": records.SCHEMA_VERSION,
            "page_key": rules.QUIZ_PAGE_KEY, "version": rules.VERSION, "title": title, "intro": intro,
            "questions": normalized, "tie_rule": rules.TIE_RULE, "default_key": rules.DEFAULT_KEY,
            "audiences": links_info["audiences"], "default": links_info["default"],
            "result_links": links_info["links"], "answer_table": table,
            "answer_paths": path_rows, "path_count": len(path_rows),
            "contact_step": rules.contact_step(),
            "page_revision": {"record_id": record_id, "revision": revision, "html_file": html_file,
                              "paste_ready_file": paste_file, "look_receipt": receipt, "needs_look": False},
            "blocks": blocks.public_blocks(block_plan),
            "design": {"token_version": design_record["token_version"], "sections": design_record["sections"],
                       "design_record": design_record},
            "look_receipt": receipt, "request_digest": digest, "built_at": at, "offered": True,
        }
        quiz_record = records.new("stored_record", **scope, kind=QUIZ_KIND, record_id=quiz_id, revision=1,
                                  body=quiz_body)
        card = records.new(
            "card_event", **scope, event_id=self._event_id("quiz-card", run_id, record_id, revision),
            occurred_at=at, event_type="card", card_kind="quiz",
            record={"kind": "quiz", "id": quiz_id, "revision": 1},
            title=rules.line(f"Quiz ready: {title}"), state="draft", pictures=[],
            content={
                "lines": [rules.line(f"{len(normalized)} question(s), {count} answer path(s)"),
                          "Every answer path ends at one approved audience tag or at the default page.",
                          "The quiz page passed the measured checks and the look."],
                "choices": [row["name"] for row in links_info["audiences"]],
            },
            next_actions=[{"action": "approval.ask", "label": "Ask me to publish the quiz page"}])
        with self.store.transaction(client):
            saved = self.store.put(QUIZ_KIND, quiz_record)
            self.store.emit(card)
        return saved

    # ---- 2. install and publish: through Skill 6, one code block or several in plan order --------
    def _run(self, skill06, scope, principal, binding, action, target, expected_revision, inputs, approval_refs, seed):
        client = scope["client_id"]
        attempt, known = 1, None
        while True:
            key = f"q63:{seed[:40]}:{attempt}"
            known = self.store.result_of(client, key)
            if known is None or known["state"] not in ("failed", "refused", "cancelled"):
                break
            attempt += 1
        if known is None:
            command = records.new(
                "command", **scope, command_id=f"cmd:{key}", request_key=key, source_channel="chat",
                principal=dict(principal), binding_id=binding, action=action, target=target,
                expected_revision=expected_revision, inputs=inputs, approval_refs=list(approval_refs))
            begun = self.store.begin_command(command)
            known = begun if begun is not None else self.store.finish_command(skill06.handle(command))
        return known

    def _default_seo(self, client_id, binding_id, body, path):
        parts = urlsplit(body["default"]["link"])
        binding = self.store.get(client_id, "binding", binding_id) or {}
        canonical = f"{parts.scheme}://{parts.netloc}{path}"
        # Skill 6 takes a title of 70 and a description of 155 characters, and three keywords, each to be read on the page.
        words = [body["title"], *(q["question"] for q in body["questions"]), *(o["label"] for q in body["questions"] for o in q["options"])]
        return {"title": textwrap.shorten(body["title"], 70, placeholder=""),
                "description": textwrap.shorten(body.get("intro") or body["questions"][0]["question"], 155, placeholder=""),
                "keywords": list({text.casefold(): text for text in map(rules.line, words)}.values())[:3],
                "author": rules.line(binding.get("location_name") or "Example Company"),
                "canonical": canonical}

    def install(self, client_id, run_id, *, binding_id=None, principal=None, funnel_id=None, funnel_name=None,
                page_name=None, path="/quiz", seo=None, approval_refs=()):
        """Install the offered quiz page into Convert & Flow, not published, through Skill 6 (F25)."""
        client = self._named(client_id)
        record = self.quiz(client, run_id)
        if record is None:
            raise Refusal("no quiz has passed the checks and the look for this campaign; build the quiz first")
        skill06 = self._need(self.skill06, "skill06")
        body = record["body"]
        page_ref = body["page_revision"]
        record_id, revision = page_ref["record_id"], page_ref["revision"]
        scope = {key: record[key] for key in records.SCOPE}
        binding = self._binding_id(client, binding_id)
        principal = dict(principal) if principal is not None else dict(CREATED_BY)
        if not isinstance(path, str) or not path.startswith("/") or len(path) > 200 or any(ch.isspace() for ch in path):
            raise Refusal("path must be a plain path starting with /, such as /quiz")
        seo = seo if seo is not None else self._default_seo(client, binding, body, path)
        inputs = {"page_key": body["page_key"], "version": body["version"], "revision": revision,
                  "funnel_id": funnel_id, "funnel_name": funnel_name, "page_id": None,
                  "page_name": rules.line(page_name or f"Quiz: {body['title']}"), "path": path,
                  "seo": seo, "chooser_file": None}
        seed = hashlib.sha256(records.canonical([run_id, "page.install", record_id, revision, inputs]).encode("utf-8")).hexdigest()
        return self._run(skill06, scope, principal, binding, "page.install", {"kind": "page", "id": record_id},
                         revision, inputs, [str(item) for item in approval_refs], seed)

    def publish(self, client_id, run_id, *, page_id, approval_refs=(), binding_id=None, principal=None):
        """Publish the installed quiz page; Skill 6 asks for the owner's decided publish yes."""
        client = self._named(client_id)
        record = self.quiz(client, run_id)
        if record is None:
            raise Refusal("no quiz has passed the checks and the look for this campaign; build the quiz first")
        skill06 = self._need(self.skill06, "skill06")
        body = record["body"]
        page_ref = body["page_revision"]
        record_id, revision = page_ref["record_id"], page_ref["revision"]
        scope = {key: record[key] for key in records.SCOPE}
        binding = self._binding_id(client, binding_id)
        principal = dict(principal) if principal is not None else dict(CREATED_BY)
        refs = [str(item) for item in approval_refs]
        inputs = {"page_key": body["page_key"], "version": body["version"], "revision": revision, "page_id": page_id}
        seed = hashlib.sha256(records.canonical(
            [run_id, "page.publish", record_id, revision, inputs, refs]).encode("utf-8")).hexdigest()
        return self._run(skill06, scope, principal, binding, "page.publish", {"kind": "page", "id": record_id},
                         revision, inputs, refs, seed)

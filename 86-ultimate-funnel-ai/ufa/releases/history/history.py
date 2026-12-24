"""F39 — versioned changes and undo points.

The `history` module: one history of every page's revisions, a words-only text change (page.change_text)
and an undo (page.undo). Both run with no model call: a text change is spliced into the stored HTML
without touching any tag, attribute, link, form field or script, then Skill 71's own page check (through
F22's adapter, whose page.check includes D12's measured design checks for a design system 2 page) runs on
the new revision. A revision that does not pass is stored marked "needs the look" and cannot be offered
or published until it passes.

Every applied change is one new immutable revision (the store keeps the earlier ones), one undo point,
one card event naming the stored HTML file, and one Release record holding the prior and proposed page,
component, form, script and destination references. The paste-ready code, which is what Skill 6 installs, gets
the same change, and the revision keeps its own copy of the approved words, which Skill 71's page check reads. Version A and version B are separate records, so
editing B never touches A. An expected-version mismatch is refused stale and writes nothing.
"""
from __future__ import annotations

import copy
import hashlib
import html as html_lib

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal

from . import markup

LINE = 300
# Stored_record kind of the time, maker and one-line description kept beside each revision (F69 reads it).
NOTE_KIND = "page_history"


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _one_line(text, limit=LINE):
    return " ".join(str(text).split())[:limit] or "No details."


def _digest(*parts):
    return hashlib.sha256(":".join(map(str, parts)).encode("utf-8")).hexdigest()[:24]


def _scripts_text(scripts):
    return ", ".join(scripts) if scripts else None


def _maker(command):
    """Who made the change, in the history list's words: the agent, the owner in the app, the owner in chat."""
    if (command.get("principal") or {}).get("kind") in ("agent", "engine"):
        return "agent"
    if (command.get("origin") or {}).get("door") == "app":
        return "owner_app"
    return "owner_chat"


def write_note(store, command, record_id, body, revision, at, description, change_kind="change"):
    """Keep the time, maker and one-line description of a revision beside it (F69's history list reads it).
    Whatever stores a page revision calls this in the same transaction."""
    return store.put(NOTE_KIND, records.new(
        "stored_record", **{k: command[k] for k in records.SCOPE}, kind=NOTE_KIND,
        record_id=f"{record_id}:r{revision}", revision=1,
        body={"page_key": body["page_key"], "version": body["version"], "revision": revision,
              "at": at, "by": _maker(command), "change_kind": change_kind, "description": _one_line(description)}))


class _NeedsLook(Exception):
    """Raised inside a transaction to roll the unchecked candidate back."""

    def __init__(self, answer):
        super().__init__("the page check did not pass")
        self.answer = answer


class History:
    """Versioned page changes and undo points (the `history` interface, F39)."""

    module = "history"
    ACTIONS = ("page.change_text", "page.undo")

    def __init__(self, store, host, now, *, skill71=None):
        self.store, self.host, self.now, self.skill71 = store, host, now, skill71

    def _at(self):
        return records.time_text(self.now())

    # ---- the History interface: questions about stored facts -------------------------------------------
    def page_revision(self, client_id, run_id, record_id, *, revision=None):
        """The stored_record of kind `page_revision` for this run, or None."""
        _named(client_id)
        found = self.store.get(client_id, "page_revision", record_id, revision=revision)
        if found is None or found.get("run_id") != run_id or found.get("record_id") != record_id:
            return None
        return found

    def undo_points(self, client_id, run_id, record_id):
        """The earlier revisions this page can go back to, newest first; None when the page is not known."""
        latest = self.page_revision(client_id, run_id, record_id)
        if latest is None:
            return None
        return [self.store.get(client_id, "page_revision", record_id, revision=number)
                for number in range(latest["revision"] - 1, 0, -1)]

    # ---- the one door for commands ----------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        action = command["action"]
        if action not in self.ACTIONS:
            return records.result_for(command, "refused", "This is not something this part can do.", self._at(),
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        try:
            return self._change_text(command) if action == "page.change_text" else self._undo(command)
        except Refusal as exc:
            code = exc.code if exc.code in ("invalid_input", "stale_revision", "conflict", "not_authorized", "unavailable") else "invalid_input"
            return records.result_for(command, "refused", _one_line(exc), self._at(), failure_code=code,
                                      recovery_action="Look at the present version and ask again.")

    # ---- shared helpers ---------------------------------------------------------------------------------
    def _refused(self, command, code, message, *, retry="after_fresh_diff", recovery=None, **more):
        return records.result_for(command, "refused", _one_line(message), self._at(), failure_code=code, retry=retry,
                                  recovery_action=recovery or "Look at the present version and ask again.", **more)

    def _current(self, command, record_id, wanted):
        """(current, prior_for_the_edit) or (None, a refusal Result)."""
        target = command["target"]
        if target.get("kind") != "page" or target.get("id") != record_id:
            return None, self._refused(command, "invalid_input", "The command's target is not this page revision.",
                                       retry="never", recovery="Name this page revision as the target.")
        current = self.store.get(command["client_id"], "page_revision", record_id)
        if current is None:
            return None, self._refused(command, "missing_prerequisite", "This page revision is not stored yet.",
                                       retry="never", recovery="Build or store the page revision first.")
        expected = command["expected_revision"]
        if expected not in (0, current["revision"]):
            return None, self._refused(command, "stale_revision", "It has changed since you last saw it.",
                                       prior_version=expected, observed_version=current["revision"],
                                       recovery="Look at the present version first.")
        if wanted < 1 or wanted > current["revision"]:
            return None, self._refused(command, "stale_revision", "That revision is not there.",
                                       prior_version=wanted, observed_version=current["revision"],
                                       recovery="Look at the present version first.")
        if wanted != current["revision"] and expected != 0:
            return None, self._refused(command, "stale_revision", "A newer revision of this page is stored.",
                                       prior_version=wanted, observed_version=current["revision"],
                                       recovery="Look at the present version first.")
        prior = self.store.get(command["client_id"], "page_revision", record_id, revision=wanted)
        if prior is None:
            return None, self._refused(command, "missing_prerequisite", "That earlier revision is not stored.",
                                       retry="never", recovery="Look at the stored revisions first.")
        return current, prior

    def _page_check(self, command, record_id, body, revision):
        """Skill 71's own page check, through F22's adapter, with no look (so no model call)."""
        if self.skill71 is None:
            return {"passed": False, "failing_lines": ["Skill 71's page check is not connected."], "look_receipt": None}
        sub = dict(command)
        sub.update(command_id=f"{command['command_id'][:120]}:chk", request_key=f"{command['request_key'][:120]}:chk",
                   action="page.check", target={"kind": "page", "id": record_id}, expected_revision=revision,
                   inputs={"page_key": body["page_key"], "version": body["version"], "revision": revision,
                           "with_look": False, "look_only": False})
        answer = self.skill71.handle(sub)
        details = answer.get("details") or {}
        passed = answer.get("state") == "done" and bool(details.get("passed"))
        lines = list(details.get("failing_lines") or []) if answer.get("state") == "done" else [answer.get("message") or "The page check gave no answer."]
        return {"passed": passed, "failing_lines": lines, "look_receipt": details.get("look_receipt")}

    def _store_file(self, client_id, run_id, inner, content):
        kept = self.host.keep_file(client_id, run_id, inner, content)
        if self.host.fetch_file(client_id, run_id, kept) != content:
            raise NotAvailable("the stored page file did not read back as it was written")
        return kept

    def _emit_card(self, command, body, record_id, revision, state, lines):
        origin = {"origin": copy.deepcopy(command["origin"])} if "origin" in command else {}
        event = records.new("card_event", **{k: command[k] for k in records.SCOPE},
                            event_id=f"card:{_digest(command['client_id'], record_id, revision)}", occurred_at=self._at(), event_type="card",
                            card_kind="page", record={"kind": "page", "id": record_id, "revision": revision},
                            title=_one_line(f"Page {body['page_key']}, version {body['version']}, revision {revision}"),
                            state=state, html_file=body["html_file"], pictures=copy.deepcopy(body["pictures"]),
                            content={"lines": [_one_line(line) for line in lines if str(line).strip()][:12]},
                            next_actions=[], **origin)
        return self.store.emit(event)

    def _write_note(self, command, record_id, body, revision, description, change_kind):
        return write_note(self.store, command, record_id, body, revision, self._at(), description, change_kind)

    def _write_release(self, command, before_body, after_body, component, prior_revision, new_revision, state):
        def refs(body, html_file):
            return {"page": html_file, "component": component, "form": body["form_id"],
                    "script": _scripts_text(body["scripts"]), "destination": body["destination_id"]}
        release = records.new("release", **{k: command[k] for k in records.SCOPE},
                              release_id=f"release:{_digest(command['client_id'], command['run_id'], command['command_id'], new_revision)}",
                              revision=1, before=refs(before_body, before_body["html_file"]),
                              after=refs(after_body, after_body["html_file"]), expected_version=prior_revision,
                              observed_version=new_revision, restore_ref=before_body["html_file"], state=state)
        return self.store.put("release", release)

    def _words_too(self, command, body, revision, before, after):
        """The approved words of the changed revision, kept beside its design record, where F22 finds a revision's
        own words for every later check and build of it. Empty for a page that has none (Skill 49's steps, a quiz)."""
        from ufa.adapters.skill71.adapter import WORDS_FILES  # not at the top: that adapter imports write_note from here

        def fetch(path):
            try:
                return self.host.fetch_file(command["client_id"], command["run_id"], path)
            except (Refusal, KeyError):
                return None
        design = body.get("design_record")
        kept = fetch(design["file"]) if design else None
        if kept is None:
            return {}
        own = design["file"].removesuffix("design-record.json") + "words/"
        words = {name: raw for name in WORDS_FILES if (raw := fetch(own + name) or fetch(name)) is not None}
        if "copy/public-copy.md" not in words:
            return {}
        old, new = (["".join(run["text"] for run in group) for group in markup.Page(html).groups()] for html in (before, after))
        old, new = ([" ".join(html_lib.unescape(text).split()) for text in texts] for texts in (old, new))
        for was, now in ((was, now) for was, now in zip(old, new) if was != now):
            words = {name: markup.reworded(name, raw, was, now, still_shown=was in new) for name, raw in words.items()}
        place = f"{body['page_key']}/{body['version']}/r{revision}-"
        for name, raw in words.items():
            self._store_file(command["client_id"], command["run_id"], f"{place}words/{name}", raw)
        return {"design_record": {**design, "file": self._store_file(
            command["client_id"], command["run_id"], f"{place}design-record.json", kept)}}

    # ---- page.change_text -------------------------------------------------------------------------------
    def _change_text(self, command):
        args = command["inputs"]
        page_key, version, wanted = args["page_key"], args["version"], args["revision"]
        record_id = f"{command['run_id']}:{page_key}:{version}"
        if "<" in args["new_text"] or ">" in args["new_text"]:
            return self._refused(command, "invalid_input", "The new words carry markup; a text change never alters a tag.",
                                 recovery="Give plain words without angle brackets.")
        if args["new_text"] == args["old_text"]:
            return self._refused(command, "invalid_input", "The new words are the same as the old words.",
                                 recovery="Give different words.")
        current, prior = self._current(command, record_id, wanted)
        if current is None:
            return prior
        prior_body, new_revision = prior["body"], current["revision"] + 1
        try:
            raw = self.host.fetch_file(command["client_id"], command["run_id"], prior_body["html_file"])
            html = raw.decode("utf-8")
            paste = self.host.fetch_file(command["client_id"], command["run_id"], prior_body["paste_ready_file"]).decode("utf-8")
        except (NotAvailable, KeyError, UnicodeDecodeError):
            return self._refused(command, "missing_prerequisite", "The stored HTML of this revision cannot be read.",
                                 retry="never", recovery="Store the page revision's HTML file again.")
        plan = markup.find_changes(html, args["old_text"], args["new_text"], args["offset"])
        if not plan["ok"]:
            return self._refused(command, "check_failed", plan["message"], details=plan["details"],
                                 recovery="Look at the present words and ask again.")
        changes = plan["changes"]
        paste_changes = markup.same_changes(html, changes, paste)
        if paste_changes is None:
            return self._refused(command, "check_failed", "The code that goes into Convert & Flow does not hold the same words as the page.",
                                 retry="never", recovery="Build the page again, then change its words.")
        new_html = markup.apply_changes(html, changes)
        new_file = self._store_file(command["client_id"], command["run_id"], f"{page_key}/{version}/r{new_revision}.html",
                                    new_html.encode("utf-8"))
        new_paste = self._store_file(command["client_id"], command["run_id"], f"{page_key}/{version}/r{new_revision}-paste.html",
                                     markup.apply_changes(paste, paste_changes).encode("utf-8"))
        candidate = copy.deepcopy(prior_body)
        candidate.update(self._words_too(command, prior_body, new_revision, html, new_html))
        candidate.update(html_file=new_file, paste_ready_file=new_paste, undo_point=wanted, needs_look=prior_body["needs_look"],
                         look_receipt=copy.deepcopy(prior_body["look_receipt"]))
        record = records.new("stored_record", **{k: command[k] for k in records.SCOPE}, kind="page_revision",
                             record_id=record_id, revision=new_revision, body=candidate)
        component = markup.Page(html).section_at(changes[0]["offset"])
        lines = [f"Words changed from {c['old_text'].strip()} to {c['new_text'].strip()}" for c in changes]
        description = _one_line("; ".join(lines))
        try:
            with self.store.transaction(command["client_id"]):
                self.store.put("page_revision", record)
                self._write_note(command, record_id, candidate, new_revision, description, "change")
                check = self._page_check(command, record_id, candidate, new_revision)
                if not check["passed"]:
                    raise _NeedsLook(check)
                state = "blocked" if candidate["needs_look"] else "draft"
                self._emit_card(command, candidate, record_id, new_revision, state, lines)
                release = self._write_release(command, prior_body, candidate, component, wanted, new_revision, "applied")
                return self._applied(command, release, record_id, candidate, wanted, new_revision, changes)
        except _NeedsLook as need:
            body = copy.deepcopy(candidate)
            body.update(needs_look=True, look_receipt=None)
            record = records.new("stored_record", **{k: command[k] for k in records.SCOPE}, kind="page_revision",
                                 record_id=record_id, revision=new_revision, body=body)
            with self.store.transaction(command["client_id"]):
                self.store.put("page_revision", record)
                self._write_note(command, record_id, body, new_revision, description, "change")
                failing = ["Needs the look: " + _one_line(line) for line in need.answer["failing_lines"][:10]] or \
                          ["Needs the look: Skill 71's check did not pass."]
                self._emit_card(command, body, record_id, new_revision, "blocked", lines + failing)
                release = self._write_release(command, prior_body, body, component, wanted, new_revision, "applied")
                return self._applied(command, release, record_id, body, wanted, new_revision, changes)

    def _applied(self, command, release, record_id, body, prior_revision, new_revision, changes):
        needs_look = body["needs_look"]
        message = (f"Changed the words on {body['page_key']} version {body['version']}: revision {prior_revision} "
                   f"is now revision {new_revision}.")
        if needs_look:
            message += " It needs the look before it can be offered or published."
        details = {"page_key": body["page_key"], "version": body["version"], "revision": new_revision,
                   "html_file": body["html_file"], "undo_point": prior_revision, "needs_look": needs_look,
                   "changes": changes}
        return records.result_for(command, "done", _one_line(message), self._at(), details=details,
                                  object_refs=[{"kind": "page", "id": record_id, "revision": new_revision},
                                               {"kind": "release", "id": release["release_id"], "revision": release["revision"]}],
                                  prior_version=prior_revision, observed_version=new_revision, evidence=body["html_file"])

    # ---- page.undo ----------------------------------------------------------------------------------------
    def _undo(self, command):
        args = command["inputs"]
        page_key, version, wanted, undo_point = args["page_key"], args["version"], args["revision"], args["undo_point"]
        record_id = f"{command['run_id']}:{page_key}:{version}"
        current, refusal = self._current(command, record_id, wanted)
        if current is None:
            return refusal
        current_body, new_revision = current["body"], current["revision"] + 1
        if undo_point >= wanted or undo_point >= current["revision"]:
            return self._refused(command, "invalid_input", "The undo point must be an earlier revision.",
                                 retry="never", recovery="Name an earlier revision stored for this page.")
        target = self.store.get(command["client_id"], "page_revision", record_id, revision=undo_point)
        if target is None:
            return self._refused(command, "missing_prerequisite", "That undo point is not stored.",
                                 retry="never", recovery="Look at the stored revisions first.")
        target_body = target["body"]
        try:
            current_raw = self.host.fetch_file(command["client_id"], command["run_id"], current_body["html_file"])
            current_html = current_raw.decode("utf-8")
            raw = self.host.fetch_file(command["client_id"], command["run_id"], target_body["html_file"])
            html = raw.decode("utf-8")
        except (NotAvailable, KeyError, UnicodeDecodeError):
            return self._refused(command, "missing_prerequisite", "A stored HTML file this undo needs cannot be read.",
                                 retry="never", recovery="Store the page revision's HTML file again.")
        new_file = self._store_file(command["client_id"], command["run_id"], f"{page_key}/{version}/r{new_revision}.html", raw)
        candidate = copy.deepcopy(target_body)
        candidate.update(html_file=new_file, undo_point=current["revision"], needs_look=target_body["needs_look"],
                         look_receipt=copy.deepcopy(target_body["look_receipt"]))
        record = records.new("stored_record", **{k: command[k] for k in records.SCOPE}, kind="page_revision",
                             record_id=record_id, revision=new_revision, body=candidate)
        component = markup.Page(html).section_at(_first_difference(current_html, html))
        lines = [f"Revision {undo_point} was put back as revision {new_revision}"]
        description = _one_line("; ".join(lines))
        try:
            with self.store.transaction(command["client_id"]):
                self.store.put("page_revision", record)
                self._write_note(command, record_id, candidate, new_revision, description, "restore")
                check = self._page_check(command, record_id, candidate, new_revision)
                if not check["passed"]:
                    raise _NeedsLook(check)
                state = "blocked" if candidate["needs_look"] else "draft"
                self._emit_card(command, candidate, record_id, new_revision, state, lines)
                self._write_release(command, current_body, candidate, component, current["revision"], new_revision, "restored")
                return self._undo_done(command, record_id, candidate, current["revision"], new_revision, undo_point)
        except _NeedsLook as need:
            body = copy.deepcopy(candidate)
            body.update(needs_look=True, look_receipt=None)
            record = records.new("stored_record", **{k: command[k] for k in records.SCOPE}, kind="page_revision",
                                 record_id=record_id, revision=new_revision, body=body)
            with self.store.transaction(command["client_id"]):
                self.store.put("page_revision", record)
                self._write_note(command, record_id, body, new_revision, description, "restore")
                failing = ["Needs the look: " + _one_line(line) for line in need.answer["failing_lines"][:10]] or \
                          ["Needs the look: Skill 71's check did not pass."]
                self._emit_card(command, body, record_id, new_revision, "blocked", lines + failing)
                self._write_release(command, current_body, body, component, current["revision"], new_revision, "restored")
                return self._undo_done(command, record_id, body, current["revision"], new_revision, undo_point)

    def _undo_done(self, command, record_id, body, previous_revision, new_revision, restored_revision):
        message = (f"Put revision {restored_revision} back on {body['page_key']} version {body['version']}: "
                   f"revision {previous_revision} is now revision {new_revision}.")
        if body["needs_look"]:
            message += " It needs the look before it can be offered or published."
        details = {"page_key": body["page_key"], "version": body["version"], "revision": new_revision,
                   "html_file": body["html_file"], "undo_point": body["undo_point"]}
        return records.result_for(command, "done", _one_line(message), self._at(), details=details,
                                  object_refs=[{"kind": "page", "id": record_id, "revision": new_revision}],
                                  prior_version=previous_revision, observed_version=new_revision, evidence=body["html_file"])


def _first_difference(before, after):
    for n, (old, new) in enumerate(zip(before, after)):
        if old != new:
            return n
    return min(len(before), len(after))

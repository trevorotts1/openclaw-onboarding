"""F67 — engine: move, copy, hide and delete sections.

The `blocks` module: one read command (page.block_map) and six changing commands
(page.move_section_up, page.move_section_down, page.copy_section,
page.hide_section, page.show_section, page.delete_section) from F64's app
contract. Every changing command needs no model, refuses a stale revision without
writing, edits only the named block, writes one new immutable page revision with
its undo point, one Release record and one page card event, and runs Skill 71's
page checks through F22's adapter before the draft is offered. A revision that
fails those checks is stored marked needs_look and its card is blocked.
"""
from __future__ import annotations

import copy
import hashlib
import re

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal
from ufa.releases.history import markup
from ufa.releases.history.history import NOTE_KIND, _maker

from . import document

LINE = 300
ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")
BLOCK_MAP_INPUTS = ("page", "revision")
CHANGE_INPUTS = ("page", "revision", "block_id")
CHANGE_ACTIONS = {
    "page.move_section_up": lambda html, block_id: document.move_section(html, block_id, "up"),
    "page.move_section_down": lambda html, block_id: document.move_section(html, block_id, "down"),
    "page.copy_section": document.copy_section,
    "page.hide_section": lambda html, block_id: document.set_hidden(html, block_id, True),
    "page.show_section": lambda html, block_id: document.set_hidden(html, block_id, False),
    "page.delete_section": document.delete_section,
}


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


class _FailedCheck(Exception):
    """Raised inside a transaction to roll the unchecked candidate back."""

    def __init__(self, answer):
        super().__init__("Skill 71's page check did not pass")
        self.answer = answer


class Blocks:
    """Section commands and the block map (the F67 module over F39's revision rules)."""

    module = "blocks"
    ACTIONS = ("page.block_map", *CHANGE_ACTIONS)

    def __init__(self, store, host, now, *, skill71=None):
        self.store, self.host, self.now, self.skill71 = store, host, now, skill71

    def _at(self):
        return records.time_text(self.now())

    # ---- the one door for commands ----------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        action = command["action"]
        if action not in self.ACTIONS:
            return records.result_for(command, "refused", "This is not something this part can do.", self._at(),
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        try:
            if action == "page.block_map":
                return self._block_map(command)
            return self._change(command, action)
        except Refusal as exc:
            code = exc.code if exc.code in ("invalid_input", "stale_revision", "conflict", "not_authorized", "unavailable") else "invalid_input"
            return records.result_for(command, "refused", _one_line(exc), self._at(), failure_code=code,
                                      recovery_action="Look at the present version and ask again.")

    # ---- shared helpers ---------------------------------------------------------------------------------
    def _refused(self, command, code, message, *, retry="after_fresh_diff", recovery=None, **more):
        return records.result_for(command, "refused", _one_line(message), self._at(), failure_code=code, retry=retry,
                                  recovery_action=recovery or "Look at the present version and ask again.", **more)

    def _inputs(self, command, allowed):
        args = command.get("inputs")
        if not isinstance(args, dict) or set(args) != set(allowed):
            raise Refusal("The command's input does not match this action.")
        return args

    @staticmethod
    def _id(value, what):
        if not isinstance(value, str) or not ID.match(value):
            raise Refusal(f"The {what} is not an id.")
        return value

    @staticmethod
    def _revision(value):
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise Refusal("The revision must be a positive whole number.")
        return value

    def _current(self, command, record_id, wanted):
        """(current, prior) or (None, a refusal Result); an older revision is always refused."""
        target = command["target"]
        if target.get("kind") != "page" or target.get("id") != record_id:
            return None, self._refused(command, "invalid_input", "The command's target is not this page revision.",
                                       retry="never", recovery="Name this page revision as the target.")
        if not record_id.startswith(command["run_id"] + ":"):
            return None, self._refused(command, "invalid_input", "The page is not part of this campaign.",
                                       retry="never", recovery="Name a page revision of this campaign.")
        current = self.store.get(command["client_id"], "page_revision", record_id)
        if current is None or current.get("run_id") != command["run_id"] or current.get("record_id") != record_id:
            return None, self._refused(command, "missing_prerequisite", "This page revision is not stored yet.",
                                       retry="never", recovery="Build or store the page revision first.")
        expected = command["expected_revision"]
        if expected not in (0, current["revision"]):
            return None, self._refused(command, "stale_revision", "It has changed since you last saw it.",
                                       prior_version=expected, observed_version=current["revision"],
                                       recovery="Look at the present version first.")
        if wanted != current["revision"]:
            message = "A newer revision of this page is stored." if wanted < current["revision"] else "That revision is not there."
            return None, self._refused(command, "stale_revision", message,
                                       prior_version=wanted, observed_version=current["revision"],
                                       recovery="Look at the present version first.")
        prior = self.store.get(command["client_id"], "page_revision", record_id, revision=wanted)
        if prior is None:
            return None, self._refused(command, "missing_prerequisite", "That revision is not stored.",
                                       retry="never", recovery="Look at the stored revisions first.")
        return current, prior

    def _read_html(self, command, body, name="html_file"):
        try:
            return self.host.fetch_file(command["client_id"], command["run_id"], body[name]).decode("utf-8")
        except (NotAvailable, KeyError, UnicodeDecodeError):
            return None

    def _store_file(self, client_id, run_id, path, content):
        kept = self.host.keep_file(client_id, run_id, path, content)
        if self.host.fetch_file(client_id, run_id, kept) != content:
            raise NotAvailable("the stored page file did not read back as it was written")
        return kept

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
        lines = list(details.get("failing_lines") or []) if answer.get("state") == "done" else [
            answer.get("message") or "The page check gave no answer."]
        return {"passed": passed, "failing_lines": lines, "look_receipt": details.get("look_receipt")}

    def _emit_card(self, command, body, record_id, revision, state, lines, *, title=None, event_id=None):
        origin = {"origin": copy.deepcopy(command["origin"])} if "origin" in command else {}
        event = records.new("card_event", **{k: command[k] for k in records.SCOPE},
                            event_id=event_id or f"card:{_digest(command['client_id'], record_id, revision)}",
                            occurred_at=self._at(), event_type="card",
                            card_kind="page", record={"kind": "page", "id": record_id, "revision": revision},
                            title=_one_line(title or f"Page {body['page_key']}, version {body['version']}, revision {revision}"),
                            state=state, html_file=body["html_file"], pictures=copy.deepcopy(body["pictures"]),
                            content={"lines": [_one_line(line) for line in lines if str(line).strip()]},
                            next_actions=[], **origin)
        return self.store.emit(event)

    def _write_note(self, command, record_id, body, revision, description):
        note = records.new("stored_record", **{k: command[k] for k in records.SCOPE}, kind=NOTE_KIND,
                           record_id=f"{record_id}:r{revision}", revision=1,
                           body={"page_key": body["page_key"], "version": body["version"], "revision": revision,
                                 "at": self._at(), "by": _maker(command), "change_kind": "change",
                                 "description": _one_line(description)})
        return self.store.put(NOTE_KIND, note)

    def _write_release(self, command, before_body, after_body, component, prior_revision, new_revision, state):
        def refs(body):
            return {"page": body["html_file"], "component": component, "form": body["form_id"],
                    "script": _scripts_text(body["scripts"]), "destination": body["destination_id"]}
        release = records.new("release", **{k: command[k] for k in records.SCOPE},
                              release_id=f"release:{_digest(command['client_id'], command['run_id'], command['command_id'], new_revision)}",
                              revision=1, before=refs(before_body), after=refs(after_body),
                              expected_version=prior_revision, observed_version=new_revision,
                              restore_ref=before_body["html_file"], state=state)
        return self.store.put("release", release)

    # ---- page.block_map ---------------------------------------------------------------------------------
    def _block_map(self, command):
        _named(command["client_id"])
        args = self._inputs(command, BLOCK_MAP_INPUTS)
        record_id, wanted = self._id(args["page"], "page"), self._revision(args["revision"])
        current, prior = self._current(command, record_id, wanted)
        if current is None:
            return prior
        body = current["body"]
        html = self._read_html(command, body)
        if html is None:
            return self._refused(command, "missing_prerequisite", "The stored HTML of this revision cannot be read.",
                                 retry="never", recovery="Store the page revision's HTML file again.")
        mapping = document.block_map(html, record_id, wanted)
        lines = []
        for block in mapping["blocks"]:
            parent = "" if block["parent_id"] is None else f" in {block['parent_id']}"
            lines.append(f"{block['block_id']} {block['kind']}{parent} {block['start']}-{block['end']}")
        self._emit_card(command, body, record_id, wanted, "blocked" if body["needs_look"] else "draft", lines,
                        title=f"Block map of page {body['page_key']}, version {body['version']}, revision {wanted}",
                        event_id=f"card:{_digest(command['client_id'], record_id, 'block_map', wanted, command['command_id'])}")
        message = (f"Page {body['page_key']}, version {body['version']}, revision {wanted} has "
                   f"{len(mapping['blocks'])} blocks.")
        return records.result_for(command, "done", _one_line(message), self._at(), details=mapping,
                                  object_refs=[{"kind": "page", "id": record_id, "revision": wanted}],
                                  observed_version=wanted, evidence=body["html_file"])

    # ---- the six section changes ------------------------------------------------------------------------
    def _change(self, command, action):
        _named(command["client_id"])
        args = self._inputs(command, CHANGE_INPUTS)
        record_id, wanted = self._id(args["page"], "page"), self._revision(args["revision"])
        block_id = self._id(args["block_id"], "block id")
        current, prior = self._current(command, record_id, wanted)
        if current is None:
            return prior
        body, prior_body = current["body"], prior["body"]
        html = self._read_html(command, body)
        if html is None:
            return self._refused(command, "missing_prerequisite", "The stored HTML of this revision cannot be read.",
                                 retry="never", recovery="Store the page revision's HTML file again.")
        change = CHANGE_ACTIONS[action](html, block_id)
        new_html = change["html"]
        if new_html == html:
            return self._refused(command, "invalid_input", "That command would not change the page.",
                                 retry="never", recovery="Look at the block map and ask for a different change.")
        code = self._read_html(command, body, "paste_ready_file")
        new_code = None if code is None else markup.changed_code(html, new_html, code)
        if new_code is None:
            return self._refused(command, "check_failed", markup.CODE_DIFFERS, retry="never",
                                 recovery=markup.BUILD_AGAIN)
        new_revision = current["revision"] + 1
        place = f"{body['page_key']}/{body['version']}/r{new_revision}"
        new_file = self._store_file(command["client_id"], command["run_id"], f"{place}.html", new_html.encode("utf-8"))
        new_paste = self._store_file(command["client_id"], command["run_id"], f"{place}-paste.html", new_code.encode("utf-8"))
        candidate = copy.deepcopy(prior_body)
        candidate.update(html_file=new_file, paste_ready_file=new_paste, undo_point=wanted, needs_look=prior_body["needs_look"],
                         look_receipt=copy.deepcopy(prior_body["look_receipt"]))
        record = records.new("stored_record", **{k: command[k] for k in records.SCOPE}, kind="page_revision",
                             record_id=record_id, revision=new_revision, body=candidate)
        lines = [change["line"]]
        try:
            with self.store.transaction(command["client_id"]):
                self.store.put("page_revision", record)
                self._write_note(command, record_id, candidate, new_revision, change["line"])
                check = self._page_check(command, record_id, candidate, new_revision)
                if not check["passed"]:
                    raise _FailedCheck(check)
                state = "blocked" if candidate["needs_look"] else "draft"
                self._emit_card(command, candidate, record_id, new_revision, state, lines)
                self._write_release(command, prior_body, candidate, change["component"], wanted, new_revision, "applied")
                return self._applied(command, record_id, candidate, wanted, new_revision, block_id, change)
        except _FailedCheck as failed:
            failed_body = copy.deepcopy(candidate)
            failed_body.update(needs_look=True, look_receipt=None)
            failed_record = records.new("stored_record", **{k: command[k] for k in records.SCOPE}, kind="page_revision",
                                        record_id=record_id, revision=new_revision, body=failed_body)
            failing = ["Page check failed: " + _one_line(line) for line in failed.answer["failing_lines"][:10]] or \
                      ["Page check failed: Skill 71's page check did not pass."]
            with self.store.transaction(command["client_id"]):
                self.store.put("page_revision", failed_record)
                self._write_note(command, record_id, failed_body, new_revision, change["line"])
                self._emit_card(command, failed_body, record_id, new_revision, "blocked", lines + failing)
                self._write_release(command, prior_body, failed_body, change["component"], wanted, new_revision, "applied")
                return self._applied(command, record_id, failed_body, wanted, new_revision, block_id, change, failed=True)

    def _applied(self, command, record_id, body, prior_revision, new_revision, block_id, change, *, failed=False):
        message = f"{change['line']} Revision {prior_revision} is now revision {new_revision} of page {body['page_key']} version {body['version']}."
        if failed:
            message += " It failed Skill 71's page checks and is kept here as a draft; it cannot be offered or published."
        elif body["needs_look"]:
            message += " It cannot be offered or published until it passes."
        details = {"page_key": body["page_key"], "version": body["version"], "revision": new_revision,
                   "html_file": body["html_file"], "undo_point": prior_revision, "needs_look": body["needs_look"],
                   "block_id": block_id, "description": change["line"]}
        return records.result_for(command, "done", _one_line(message), self._at(), details=details,
                                  object_refs=[{"kind": "page", "id": record_id, "revision": new_revision}],
                                  prior_version=prior_revision, observed_version=new_revision, evidence=body["html_file"])

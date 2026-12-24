"""F69 — page history, undo and redo (the app's five history commands over F39's revision chain).

Phase one's history (F39) keeps every revision of a page and one command, page.undo, that goes back to a
named undo point. This module adds the five app commands of F64 (docs/CONTRACT.md section 2):

    page.history           every revision, newest first, with its time, maker and one-line description
    page.versions          the page's versions, each with one tag, from experiment and approval records
    page.undo_revision     the previous revision, kept as the current draft in a new revision
    page.redo_revision     forward again along the line an undo opened
    page.restore_revision  any stored revision, kept as the current draft in a new revision

Every move is a new revision written beside the earlier ones: nothing is deleted, no page check or model
is called, and nothing live is touched (a page stays as it is until a publish approval is decided).
A revision's time, maker and description are kept in a stored record of kind page_history beside it; a
revision made before F69 falls back to its page card event, then to the nearest stored time.
"""
from __future__ import annotations

import copy

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal
from ufa.releases.history import markup
from ufa.releases.history.history import (NOTE_KIND, History, _digest, _first_difference, _one_line)

# F25's stored kind for a published revision (ufa/adapters/skill06/guards.py); read here, never written.
PUBLISH_KIND = "skill06_publish"
PAGE_BLOCK_ID = "page"
MAKERS = ("owner_app", "owner_chat", "agent")
CHANGE_KINDS = ("change", "undo", "redo", "restore")
APP_CARD_KINDS = ("history_list", "versions_list")

ID_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$"
TIME_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]Z$"
LINE_PATTERN = r"^[^\r\n]{1,300}$"

_ID = {"type": "string", "pattern": ID_PATTERN}
_REV = {"type": "integer", "minimum": 1}
_TIME = {"type": "string", "pattern": TIME_PATTERN}
_LINE = {"type": "string", "pattern": LINE_PATTERN}
_ORIGIN = {"type": "object", "additionalProperties": False, "required": ["door"],
           "properties": {"door": {"enum": ["chat", "app", "claude-nine", "schedule"]},
                          "ref": {"type": "string", "pattern": r"^[^\s]{1,200}$"}}}
_PAGE_LEVEL = {"page": _ID, "revision": _REV, "block_id": {"enum": [PAGE_BLOCK_ID]}}

INPUT_SCHEMAS = {
    "page.history": {"type": "object", "additionalProperties": False, "required": ["page"],
                     "properties": {"page": _ID}},
    "page.versions": {"type": "object", "additionalProperties": False, "required": ["page"],
                      "properties": {"page": _ID}},
    "page.undo_revision": {"type": "object", "additionalProperties": False,
                           "required": ["page", "revision", "block_id"], "properties": _PAGE_LEVEL},
    "page.redo_revision": {"type": "object", "additionalProperties": False,
                           "required": ["page", "revision", "block_id"], "properties": _PAGE_LEVEL},
    "page.restore_revision": {"type": "object", "additionalProperties": False,
                              "required": ["page", "revision", "block_id", "target_revision"],
                              "properties": {**_PAGE_LEVEL, "target_revision": _REV}},
}

_HISTORY_LIST = {
    "type": "object", "additionalProperties": False, "required": ["page", "entries"],
    "properties": {"page": _ID, "entries": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["revision", "at", "by", "description"],
        "properties": {"revision": _REV, "at": _TIME, "by": {"enum": list(MAKERS)}, "description": _LINE}}}},
}
_VERSIONS_LIST = {
    "type": "object", "additionalProperties": False, "required": ["page", "versions"],
    "properties": {"page": _ID, "versions": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["version_id", "version_name", "tag", "revision", "live"],
        "properties": {"version_id": _ID, "version_name": _LINE,
                       "tag": {"enum": ["original", "test", "waiting_for_yes"]}, "revision": _REV,
                       "live": {"type": "boolean"}}}}},
}
_APP_CARD = {
    "type": "object", "additionalProperties": False,
    "required": ["schema_version", "client_id", "workspace_id", "location_id", "run_id", "event_id",
                 "occurred_at", "event_type", "card_kind", "record", "title", "state", "pictures", "content",
                 "next_actions"],
    "properties": {"schema_version": {"enum": [records.SCHEMA_VERSION]}, "client_id": _ID, "workspace_id": _ID,
                   "location_id": _ID, "run_id": _ID, "event_id": _ID, "occurred_at": _TIME,
                   "event_type": {"enum": ["card"]}, "card_kind": {"enum": list(APP_CARD_KINDS)},
                   "record": {"type": "object", "additionalProperties": False, "required": ["kind", "id"],
                              "properties": {"kind": {"enum": ["page"]}, "id": _ID}},
                   "title": _LINE, "state": {"enum": ["done"]},
                   "pictures": {"type": "array", "items": {"type": "object"}},
                   "content": {"type": "object"}, "next_actions": {"type": "array", "items": {"type": "object"}},
                   "origin": _ORIGIN},
}


def _is_id(value):
    return isinstance(value, str) and not validate.problems(value, _ID, "F64")


def _is_time(value):
    return isinstance(value, str) and not validate.problems(value, _TIME, "F64")


def _checked_history_list(payload):
    problems = validate.problems(payload, _HISTORY_LIST, "F64")
    revs = [entry["revision"] for entry in payload.get("entries", [])]
    if any(newer <= older for newer, older in zip(revs, revs[1:])):
        problems.append(validate.Problem("entries", "not_allowed", "history entries are newest first"))
    if problems:
        raise ValueError("history-list: " + "; ".join(map(str, problems)))
    return payload


def _checked_versions_list(payload):
    problems = validate.problems(payload, _VERSIONS_LIST, "F64")
    ids = [version["version_id"] for version in payload.get("versions", [])]
    if len(set(ids)) != len(ids):
        problems.append(validate.Problem("versions", "repeated", "version ids are unique"))
    if problems:
        raise ValueError("versions-list: " + "; ".join(map(str, problems)))
    return payload


def _split_page(page):
    """(run_id, page_key, version letter) of '<run_id>:<page_key>:<version>', or None."""
    if not isinstance(page, str):
        return None
    parts = page.rsplit(":", 2)
    if len(parts) != 3 or not _is_id(parts[1]) or not _is_id(parts[2]):
        return None
    return parts[0], parts[1], parts[2]


def _public_page(record_id, run_id):
    parsed = _split_page(record_id)
    if parsed is None or parsed[0] != run_id or parsed[2] not in ("A", "B"):
        return None
    return parsed


class PageHistory(History):
    """F69: the app's history list, versions list, undo, redo and restore over F39's revision chain."""

    module = "history"
    ACTIONS = ("page.history", "page.versions", "page.undo_revision", "page.redo_revision", "page.restore_revision")
    INPUTS = INPUT_SCHEMAS

    def register(self, dispatcher):
        """Declare the five commands to F66's registry; none of them needs a model."""
        for action in self.ACTIONS:
            dispatcher.register(action, self.INPUTS[action], self.handle, no_model=True)

    # ---- the one door for commands ------------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        action = command["action"]
        if action not in self.ACTIONS:
            return records.result_for(command, "refused", "This is not something this part can do.", self._at(),
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        broken = validate.problems(command["inputs"], self.INPUTS[action], "F69", "inputs")
        if broken:
            raise records.ContractError("command", broken)
        try:
            return self._run(command, action)
        except (NoClient, NotAvailable, Refusal) as exc:
            code = getattr(exc, "code", "invalid_input")
            if code not in ("invalid_input", "stale_revision", "conflict", "not_authorized", "unavailable"):
                code = "invalid_input"
            return self._refused(command, code, str(exc), recovery="Look at the present version and ask again.")

    def _run(self, command, action):
        page_id = command["inputs"]["page"]
        parsed = _public_page(page_id, command["run_id"])
        target = command.get("target") or {}
        if parsed is None or target.get("kind") != "page" or target.get("id") != page_id:
            return self._refused(command, "invalid_input", "The page is not this campaign's page id.",
                                 retry="never", recovery="Name the page as <campaign>:<page>:<version>.")
        _run_id, page_key, version = parsed
        if action == "page.history":
            return self._history(command, page_id, page_key, version)
        if action == "page.versions":
            return self._versions(command, page_id, page_key, version)
        current, refusal = self._current_page(command, page_id, page_key, version)
        if current is None:
            return refusal
        if action == "page.restore_revision":
            return self._restore(command, current, page_key, version)
        return self._undo_or_redo(command, current, page_key, version, action == "page.redo_revision")

    # ---- stored facts about one page's revisions ------------------------------------------------------------
    def _revisions(self, client_id, run_id, record_id):
        """({revision number: stored record}, latest) oldest first, or (None, None) when the page is not stored."""
        latest = self.store.get(client_id, "page_revision", record_id)
        if latest is None or latest.get("run_id") != run_id or latest.get("record_id") != record_id:
            return None, None
        found = {}
        for number in range(1, latest["revision"] + 1):
            record = self.store.get(client_id, "page_revision", record_id, revision=number)
            if record is not None:
                found[number] = record
        return found, latest

    def _notes(self, client_id, record_id, revisions):
        notes = {}
        for number in revisions:
            record = self.store.get(client_id, NOTE_KIND, f"{record_id}:r{number}")
            if record is not None and isinstance(record.get("body"), dict):
                notes[number] = record["body"]
        return notes

    @staticmethod
    def _note(body, number, page_key, version):
        if not isinstance(body, dict) or body.get("revision") != number:
            return None
        if body.get("page_key") != page_key or body.get("version") != version:
            return None
        if not _is_time(body.get("at")) or body.get("by") not in MAKERS:
            return None
        change_kind = body.get("change_kind") if body.get("change_kind") in CHANGE_KINDS else "change"
        return {"at": body["at"], "by": body["by"], "change_kind": change_kind,
                "description": _one_line(body.get("description") or "")}

    def _cards(self, client_id, run_id, record_id):
        """{revision number: its latest page card event} for this page version."""
        found = {}
        for event in self.store.events(client_id, run_id):
            if event.get("event_type") != "card":
                continue
            ref = event.get("record") or {}
            if ref.get("kind") == "page" and ref.get("id") == record_id and isinstance(ref.get("revision"), int):
                found[ref["revision"]] = event
        return found

    @staticmethod
    def _card_meta(event):
        origin = event.get("origin") or {}
        content = event.get("content") or {}
        lines = content.get("lines") if isinstance(content.get("lines"), list) else []
        description = next((str(line) for line in lines if str(line).strip()), None) or event.get("title") or ""
        at = event.get("occurred_at") if _is_time(event.get("occurred_at")) else None
        by = "owner_app" if origin.get("door") == "app" else "owner_chat"
        return at, by, _one_line(description)

    def _line(self, revisions, notes, page_key, version):
        """(entries, cursor): the logical line of revisions an undo or redo moves along.

        `entries` is the line of content positions an undo walks back through and a redo walks forward
        along; a new change after an undo starts a fresh line from the cursor and ends the redo line.
        """
        entries, cursor = [], -1
        for number in sorted(revisions):
            note = self._note(notes.get(number), number, page_key, version)
            change_kind = note["change_kind"] if note else "change"
            if change_kind == "undo" and cursor > 0:
                cursor -= 1
            elif change_kind == "redo" and cursor + 1 < len(entries):
                cursor += 1
            else:
                entries = entries[:cursor + 1] + [number]
                cursor = len(entries) - 1
        return entries, cursor

    def _current_page(self, command, record_id, page_key, version):
        latest = self.store.get(command["client_id"], "page_revision", record_id)
        if latest is None or latest.get("run_id") != command["run_id"] or latest.get("record_id") != record_id:
            return None, self._refused(command, "missing_prerequisite", "This page is not stored yet.", retry="never",
                                       recovery="Build or save the page first.")
        body = latest.get("body") or {}
        if body.get("page_key") != page_key or body.get("version") != version:
            return None, self._refused(command, "missing_prerequisite", "The stored revision is not this page's.",
                                       retry="never", recovery="Look at the page's stored revisions first.")
        wanted, expected = command["inputs"]["revision"], command["expected_revision"]
        if expected not in (0, latest["revision"]) or wanted != latest["revision"]:
            prior = wanted if wanted != latest["revision"] else expected
            return None, self._refused(command, "stale_revision", "It has changed since you last saw it.",
                                       prior_version=prior, observed_version=latest["revision"],
                                       recovery="Look at the present version first.")
        return latest, None

    # ---- page.history ---------------------------------------------------------------------------------------
    def _history(self, command, record_id, page_key, version):
        client_id, run_id = command["client_id"], command["run_id"]
        revisions, latest = self._revisions(client_id, run_id, record_id)
        if revisions is None:
            return self._refused(command, "missing_prerequisite", "This page is not stored yet.", retry="never",
                                 recovery="Build or save the page first.")
        notes, cards = self._notes(client_id, record_id, revisions), self._cards(client_id, run_id, record_id)
        rows = {}
        for number in sorted(revisions):
            note = self._note(notes.get(number), number, page_key, version)
            if note is not None:
                rows[number] = {"at": note["at"], "by": note["by"], "description": note["description"]}
                continue
            at, by, description = None, None, None
            if number in cards:
                at, by, description = self._card_meta(cards[number])
            if number == 1:
                description = "Started the page"
            rows[number] = {"at": at, "by": by,
                            "description": _one_line(description or f"Saved revision {number} of page {page_key}, version {version}.")}
        known = sorted(number for number, row in rows.items() if row["at"] and row["by"])
        if not known:
            return self._refused(command, "missing_prerequisite", "The stored revisions carry no time or maker yet.",
                                 retry="never", recovery="Save a change on the page first so its history is recorded.")
        for number in sorted(rows):
            if rows[number]["at"] and rows[number]["by"]:
                continue
            missing = not rows[number]["at"] or not rows[number]["by"]
            older = [other for other in known if other < number]
            newer = [other for other in known if other > number]
            nearest = older[-1] if older else newer[0]
            rows[number]["at"] = rows[number]["at"] or rows[nearest]["at"]
            rows[number]["by"] = rows[number]["by"] or rows[nearest]["by"]
            if missing:
                rows[number]["description"] = _one_line("time not recorded: " + rows[number]["description"])
        entries = [{"revision": number, **rows[number]} for number in sorted(rows, reverse=True)]
        payload = _checked_history_list({"page": record_id, "entries": entries})
        self._emit_app_card(command, "history_list", payload, f"History of page {page_key}, version {version}")
        message = f"Page {page_key}, version {version}: {len(entries)} revisions, newest first."
        return records.result_for(command, "done", _one_line(message), self._at(), details=payload,
                                  object_refs=[{"kind": "page", "id": record_id}],
                                  observed_version=latest["revision"])

    # ---- page.versions --------------------------------------------------------------------------------------
    def _versions(self, command, page_id, page_key, version):
        client_id, run_id = command["client_id"], command["run_id"]
        latest = {}
        for letter in ("A", "B"):
            record_id = f"{run_id}:{page_key}:{letter}"
            record = self.store.get(client_id, "page_revision", record_id)
            if record is not None and record.get("run_id") == run_id and record.get("record_id") == record_id:
                latest[letter] = record
        experiments = [item for item in (self.store.find(client_id, "experiment", run_id=run_id) or [])
                       if isinstance(item.get("route"), dict) and item["route"].get("page_key") == page_key]
        pending = self._pending_publish(client_id, run_id, page_key)
        if not latest and not pending:
            return self._refused(command, "missing_prerequisite", "This page is not stored yet.", retry="never",
                                 recovery="Build or save the page first.")
        pending_revs = {}
        for item in pending:
            pending_revs.setdefault(item["letter"], set()).add(item["revision"])
        live = self._live_revisions(client_id, run_id, page_key)
        entries = []
        if "A" in latest:
            entries.append(self._version_entry("version_a", "Version A", "original", latest["A"]["revision"],
                                               "A", pending_revs.get("A", set()), live))
        if "B" in latest or any((item.get("challenger") or {}).get("version") == "B" for item in experiments):
            base = latest["B"]["revision"] if "B" in latest else max(
                int(item["challenger"]["revision"]) for item in experiments
                if (item.get("challenger") or {}).get("version") == "B")
            entries.append(self._version_entry("version_b", "Version B", "test", base,
                                               "B", pending_revs.get("B", set()), live))
        taken = {entry["version_id"] for entry in entries}
        seen = set()
        for item in pending:
            key = (item["letter"], item["revision"])
            if key in seen:
                continue
            seen.add(key)
            version_id = item["approval_id"] if item["approval_id"] not in taken else f"draft:{item['approval_id']}"
            taken.add(version_id)
            entries.append({"version_id": version_id, "version_name": item["name"],
                            "tag": "waiting_for_yes", "revision": item["revision"], "live": False})
        payload = _checked_versions_list({"page": page_id, "versions": entries})
        self._emit_app_card(command, "versions_list", payload, f"Versions of page {page_key}")
        message = f"Page {page_key}: {len(entries)} versions, each with one tag."
        return records.result_for(command, "done", _one_line(message), self._at(), details=payload,
                                  object_refs=[{"kind": "page", "id": page_id}],
                                  observed_version=max((latest[letter]["revision"] for letter in latest), default=None))

    def _version_entry(self, version_id, name, tag, latest_revision, letter, pending_revs, live):
        revision = latest_revision
        while revision > 1 and revision in pending_revs:
            revision -= 1
        return {"version_id": version_id, "version_name": _one_line(name), "tag": tag,
                "revision": revision, "live": letter in live}

    def _pending_publish(self, client_id, run_id, page_key):
        """Each pending publish approval that names a revision of this page, as (letter, revision, name)."""
        found = []
        for record in self.store.find(client_id, "approval", run_id=run_id) or []:
            body = record.get("body") if isinstance(record, dict) and record.get("kind") == "approval" else None
            if not isinstance(body, dict) or body.get("status") != "pending":
                continue
            request = body.get("request") if isinstance(body.get("request"), dict) else {}
            if request.get("kind") != "publish":
                continue
            target = request.get("object") if isinstance(request.get("object"), dict) else {}
            if target.get("kind") != "page":
                continue
            parsed = _split_page(target.get("id"))
            if parsed is None or parsed[0] != run_id or parsed[1] != page_key:
                continue
            revision = target.get("revision")
            if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
                continue
            approval_id = body.get("approval_id") if _is_id(body.get("approval_id")) else record.get("record_id")
            if not _is_id(approval_id):
                continue
            audience = request.get("audience")
            name = (f"Draft for {audience}" if isinstance(audience, str) and audience.strip()
                    else f"Draft of version {parsed[2]} revision {revision}")
            found.append({"approval_id": approval_id, "letter": parsed[2], "revision": revision,
                          "name": _one_line(name)})
        return sorted(found, key=lambda item: (item["revision"], item["approval_id"]))

    def _live_revisions(self, client_id, run_id, page_key):
        """{letter: published revision} from F25's publish records and F21's Destination; read only."""
        live = {}

        def keep(letter, revision):
            if letter in ("A", "B") and isinstance(revision, int) and not isinstance(revision, bool) and revision >= 1:
                live[letter] = max(live.get(letter, 0), revision)

        for record in self.store.find(client_id, PUBLISH_KIND, run_id=run_id) or []:
            body = record.get("body") if isinstance(record, dict) else None
            if isinstance(body, dict) and body.get("published") is True and body.get("page_key") == page_key:
                keep(body.get("version"), body.get("revision"))
        for destination in self.store.find(client_id, "destination", run_id=run_id) or []:
            for page in destination.get("pages") or []:
                if not isinstance(page, dict) or page.get("page_key") != page_key or page.get("state") != "published":
                    continue
                for slot in page.get("versions") or []:
                    if isinstance(slot, dict) and slot.get("page_id") is not None:
                        keep(slot.get("version"), slot.get("revision"))
        return live

    # ---- page.undo_revision, page.redo_revision and page.restore_revision -----------------------------------
    def _undo_or_redo(self, command, current, page_key, version, redo):
        client_id, run_id = command["client_id"], command["run_id"]
        record_id = current["record_id"]
        revisions, _latest = self._revisions(client_id, run_id, record_id)
        notes = self._notes(client_id, record_id, revisions)
        entries, cursor = self._line(revisions, notes, page_key, version)
        if redo:
            target_rev = entries[cursor + 1] if cursor + 1 < len(entries) else None
            if target_rev is None:
                return self._refused(command, "invalid_input", "There is nothing to redo.", retry="never",
                                     recovery="Make a change or undo first, then redo.")
        else:
            target_rev = entries[cursor - 1] if cursor >= 1 else None
            if target_rev is None:
                return self._refused(command, "invalid_input", "There is nothing to undo.", retry="never",
                                     recovery="There is no earlier revision to go back to.")
        target = revisions.get(target_rev)
        if target is None:
            return self._refused(command, "missing_prerequisite", "The revision this move needs is not stored.",
                                 retry="never", recovery="Look at the stored revisions first.")
        new_revision = current["revision"] + 1
        if redo:
            description = f"Redid to revision {target_rev}; saved as revision {new_revision}"
            return self._put_back(command, current, target, page_key, version, description, "redo")
        description = f"Undid revision {current['revision']}; revision {target_rev} is back as revision {new_revision}"
        return self._put_back(command, current, target, page_key, version, description, "undo")

    def _restore(self, command, current, page_key, version):
        client_id, run_id = command["client_id"], command["run_id"]
        record_id = current["record_id"]
        target_rev = command["inputs"]["target_revision"]
        if target_rev < 1 or target_rev > current["revision"]:
            return self._refused(command, "invalid_input", "That revision is not on this page.", retry="never",
                                 recovery="Choose a revision from the history list.")
        revisions, _latest = self._revisions(client_id, run_id, record_id)
        target = revisions.get(target_rev)
        if target is None:
            return self._refused(command, "missing_prerequisite", "That revision is not stored.", retry="never",
                                 recovery="Look at the stored revisions first.")
        description = f"Restored revision {target_rev} as revision {current['revision'] + 1}"
        return self._put_back(command, current, target, page_key, version, description, "restore")

    def _put_back(self, command, current, target, page_key, version, description, change_kind):
        """Write a new revision carrying the target revision's stored bytes and body; delete nothing."""
        client_id, run_id, record_id = command["client_id"], command["run_id"], current["record_id"]
        current_body, target_body, new_revision = current["body"], target["body"], current["revision"] + 1
        try:
            raw = self.host.fetch_file(client_id, run_id, target_body["html_file"])
        except (NotAvailable, Refusal, KeyError, TypeError):
            return self._refused(command, "missing_prerequisite",
                                 "The stored HTML file of that revision cannot be read.", retry="never",
                                 recovery="Store the page revision's HTML file again.")
        try:
            current_raw = self.host.fetch_file(client_id, run_id, current_body["html_file"])
        except (NotAvailable, Refusal, KeyError, TypeError):
            current_raw = b""
        new_file = self._store_file(client_id, run_id, f"{page_key}/{version}/r{new_revision}.html", raw)
        candidate = copy.deepcopy(target_body)
        candidate.update(html_file=new_file, undo_point=current["revision"],
                         needs_look=target_body.get("needs_look", False),
                         look_receipt=copy.deepcopy(target_body.get("look_receipt")))
        record = records.new("stored_record", **{k: command[k] for k in records.SCOPE}, kind="page_revision",
                             record_id=record_id, revision=new_revision, body=candidate)
        component = None
        try:
            target_html = raw.decode("utf-8")
            component = markup.Page(target_html).section_at(_first_difference(current_raw.decode("utf-8"), target_html))
        except UnicodeDecodeError:
            component = None
        checks = self.store.get(client_id, "page_checks", f"{record_id}:r{target['revision']}")
        with self.store.transaction(client_id):
            self.store.put("page_revision", record)
            if checks is not None:  # the same page, so the same checks and pictures
                self.store.put("page_checks", records.new(
                    "stored_record", **{k: command[k] for k in records.SCOPE}, kind="page_checks",
                    record_id=f"{record_id}:r{new_revision}", revision=1, body={**checks["body"], "revision": new_revision}))
            self._write_note(command, record_id, candidate, new_revision, description, change_kind)
            self._emit_card(command, candidate, record_id, new_revision,
                            "blocked" if candidate["needs_look"] else "draft", [description])
            self._write_release(command, current_body, candidate, component, current["revision"], new_revision,
                                "restored")
        message = f"{description} on page {page_key}, version {version}."
        details = {"page": record_id, "page_key": page_key, "version": version, "revision": new_revision,
                   "html_file": new_file, "undo_point": current["revision"], "restored_from": target["revision"]}
        return records.result_for(command, "done", _one_line(message), self._at(), details=details,
                                  object_refs=[{"kind": "page", "id": record_id, "revision": new_revision}],
                                  prior_version=current["revision"], observed_version=new_revision, evidence=new_file)

    # ---- the app's read cards (docs/CONTRACT.md section 4) ---------------------------------------------------
    def _emit_app_card(self, command, card_kind, payload, title):
        event = {
            "schema_version": records.SCHEMA_VERSION, **{k: command[k] for k in records.SCOPE},
            "event_id": f"card:{_digest(command['client_id'], payload['page'], card_kind, records.canonical(payload))}",
            "occurred_at": self._at(), "event_type": "card", "card_kind": card_kind,
            "record": {"kind": "page", "id": payload["page"]}, "title": _one_line(title), "state": "done",
            "pictures": [], "content": copy.deepcopy(payload), "next_actions": [],
        }
        if "origin" in command:
            event["origin"] = copy.deepcopy(command["origin"])
        problems = validate.problems(event, _APP_CARD, "F64")
        if problems:
            raise ValueError(f"{card_kind}: " + "; ".join(map(str, problems)))
        return self.store.emit(event)

"""F28 conversation entry: the Skill 38 adapter (`skill38`) and its action `conversation.assign`.

One real inbound Messenger or Instagram message is accepted, its referral confidence and
thread id are stored, and exactly one responder is assigned: a person, or the approved AI
responder when Skill 38's own conversation playbook parses through its entry point
(`38-conversational-ai-system/tools/playbook_engine.py`).

The journey rules:
* bot echoes, delivery notices, read receipts and simple opens are ignored; a conversation
  open alone is no lead;
* an opt-out stops all messaging for that conversation, and the 24 hour reply window is
  honoured from the person's last message;
* one conversation has one responder; a competing responder never starts;
* a manual takeover or handoff stops the AI and gives the conversation to a person;
* the next action comes only from the approved Skill 38 playbook, never invented.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from ufa.core.contracts import records, tables
from ufa.core.contracts.interfaces import Conflict, NoClient, NotAvailable, Refusal, StaleRevision

from . import inbound, referral, rules, workflows

MODULE = "skill38"
ACTION = "conversation.assign"
THREAD_KIND = "conversation_thread"
CONVERSATIONS_JOB = "conversations"
PLAYBOOK_PATH = Path(__file__).resolve().parents[3] / "workflows" / workflows.FOLDER / "playbook.md"
REFUSAL_CODES = ("conflict", "invalid_input", "implicit_default_account", "missing_prerequisite", "unavailable",
                 "stale_revision")


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _approved_ai(parsed):
    """An AI responder is approved only when Skill 38 parsed a playbook with phases, granted tools and exit rules."""
    declares = parsed.get("declares") if isinstance(parsed.get("declares"), dict) else {}
    tools = declares.get("tools-used") if isinstance(declares.get("tools-used"), list) else []
    exits = parsed.get("exit_rules") if isinstance(parsed.get("exit_rules"), list) else []
    return bool(parsed.get("phases")) and bool(tools) and bool(exits)


def _next_action(parsed):
    """The one authorized next action the approved playbook names, or None."""
    win = parsed.get("win_action")
    return rules.plain(win) if isinstance(win, str) and win.strip() else None


def _body(*, thread_id, channel, referral_confidence, first_message_id, last_message_id, message_ids,
          last_inbound_at, window_expires_at, is_lead, responder, state, next_action, channel_only,
          resolved_source=None, opted_out=False, taken_over_by=None, handoff_reason=None):
    return {
        "thread_id": thread_id,
        "channel": channel,
        "referral_confidence": referral_confidence,
        "first_inbound_message_id": first_message_id,
        "last_inbound_message_id": last_message_id,
        "message_ids": list(message_ids),
        "last_inbound_at": last_inbound_at,
        "window_expires_at": window_expires_at,
        "is_lead": bool(is_lead),
        "responder": responder,
        "state": state,
        "bot_stopped": responder == "person" or state in ("taken_over", "handed_off", "opted_out"),
        "next_action": next_action,
        "channel_only": bool(channel_only),
        "resolved_source": resolved_source,
        "opted_out": bool(opted_out),
        "taken_over_by": taken_over_by,
        "handoff_reason": handoff_reason,
    }


def _revise(body, **changes):
    out = dict(body)
    out.update(changes)
    out["bot_stopped"] = (out.get("responder") == "person"
                          or out.get("state") in ("taken_over", "handed_off", "opted_out"))
    return out


class Skill38:
    """The `skill38` module: `handle(command)` carries out `conversation.assign`."""

    module = MODULE

    def __init__(self, *, host, store, routes=None, conversation_rules=None, now=None):
        self.host, self.store, self.routes = host, store, routes
        self.configured_rules = dict(conversation_rules or {})
        self.now = now or (lambda: datetime.now(timezone.utc))

    # ---- thread state ----------------------------------------------------------------------------
    def _thread(self, client_id, conversation_id):
        return self.store.get(client_id, THREAD_KIND, conversation_id)

    def thread(self, client_id, conversation_id):
        """The stored conversation thread, or None."""
        return self._thread(_named(client_id), conversation_id)

    def _save(self, existing, body, scope, conversation_id):
        record = records.new(
            "stored_record", **{key: scope[key] for key in records.SCOPE},
            kind=THREAD_KIND, record_id=conversation_id,
            revision=(existing["revision"] + 1 if existing else 1), body=body)
        with self.store.transaction(scope["client_id"]):
            return self.store.put(THREAD_KIND, record)

    def _update(self, client_id, conversation_id, changes):
        client_id = _named(client_id)
        thread = self._thread(client_id, conversation_id)
        if thread is None:
            raise Refusal(f"there is no conversation {conversation_id!r} for this client")
        scope = {key: thread[key] for key in records.SCOPE}
        return self._save(thread, _revise(thread["body"], **changes), scope, conversation_id)

    # ---- inbound entry ---------------------------------------------------------------------------
    def accept_webhook(self, payload, *, client_id, workspace_id, location_id, run_id, own_ids=()):
        """Accept one Messenger or Instagram webhook body and return one summary per item.

        Echoes, delivery notices, read receipts and simple opens are ignored and stored nowhere.
        A conversation open alone stores the thread with is_lead False and no responder. A real
        inbound message stores the thread id, the first inbound message id, referral confidence and
        any F21 resolved source; an opt-out message marks the thread opted out. Nothing here
        assigns a responder or writes a lead outcome.
        """
        _named(client_id)
        scope = {"client_id": client_id, "workspace_id": workspace_id, "location_id": location_id, "run_id": run_id}
        at = records.time_text(self.now())
        results = []
        for event in inbound.read_payload(payload, own_ids=own_ids):
            summary = {key: event.get(key) for key in ("kind", "accepted", "lead", "channel", "thread_id",
                                                       "message_id", "occurred_at", "reason")}
            summary["source_precision"] = None
            summary["stored"] = False
            if event["kind"] not in ("message", "open"):
                results.append(summary)
                continue
            thread_id = event.get("thread_id")
            if not thread_id:
                summary["reason"] = "The item carries no thread id, so it is ignored."
                results.append(summary)
                continue
            block = event.get("referral")
            if block:
                resolved, precision, reliable, why = referral.resolve(self.routes, client_id, run_id, block)
            else:
                precision, reliable, why = referral.confidence(None)
                resolved = None
            channel_only = not reliable or resolved is None or resolved.get("source_precision") == "unknown"
            summary.update(source_precision=precision, resolved_source=resolved)
            existing = self._thread(client_id, thread_id)
            occurred = event.get("occurred_at") or at
            if event["kind"] == "open":
                if existing is not None and existing["body"].get("is_lead"):
                    summary["stored"] = False
                    results.append(summary)
                    continue
                body = _body(thread_id=thread_id, channel=event["channel"], referral_confidence=precision,
                             first_message_id=None, last_message_id=None, message_ids=[],
                             last_inbound_at=None, window_expires_at=None, is_lead=False, responder=None,
                             state="open", next_action=None, channel_only=channel_only, resolved_source=resolved)
                if existing is not None and existing["body"] == body:
                    summary.update(stored=True, revision=existing["revision"])
                else:
                    saved = self._save(existing, body, scope, thread_id)
                    summary.update(stored=True, revision=saved["revision"])
                results.append(summary)
                continue
            message_id = event.get("message_id")
            if not message_id:
                summary.update(accepted=False, lead=False, reason="A message without its id is ignored.")
                results.append(summary)
                continue
            old = existing["body"] if existing else {}
            ids = list(old.get("message_ids") or [])
            if message_id not in ids:
                ids.append(message_id)
            opted = rules.opt_out_requested(event.get("text")) or bool(old.get("opted_out"))
            keep_state = old.get("state")
            if opted:
                state, responder, next_action = "opted_out", "none", None
                summary["reason"] = "The person opted out, so no responder is assigned and nothing is sent."
            elif keep_state in ("taken_over", "handed_off", "assigned"):
                state, responder, next_action = keep_state, old.get("responder"), old.get("next_action")
                summary["reason"] = "A real inbound message for a conversation that already has its responder."
            else:
                state, responder, next_action = "entered", None, None
                summary["reason"] = "A real inbound message is accepted for the conversation entry."
            body = _body(thread_id=thread_id, channel=event["channel"], referral_confidence=precision,
                         first_message_id=old.get("first_inbound_message_id") or message_id,
                         last_message_id=message_id, message_ids=ids, last_inbound_at=occurred,
                         window_expires_at=rules.window_expires_at(occurred), is_lead=True, responder=responder,
                         state=state, next_action=next_action, channel_only=channel_only,
                         resolved_source=resolved if resolved is not None else old.get("resolved_source"),
                         opted_out=opted, taken_over_by=old.get("taken_over_by"),
                         handoff_reason=old.get("handoff_reason"))
            summary.update(lead=True, accepted=True, opt_out=opted)
            if existing is not None and existing["body"] == body:
                summary.update(stored=True, revision=existing["revision"])
            else:
                saved = self._save(existing, body, scope, thread_id)
                summary.update(stored=True, revision=saved["revision"])
            results.append(summary)
        return results

    def is_lead(self, client_id, conversation_id):
        """True only when a real inbound message opened this conversation; an open alone is no lead."""
        thread = self.thread(client_id, conversation_id)
        return bool(thread and thread["body"].get("is_lead"))

    def window_open(self, client_id, conversation_id, at=None):
        """True while the 24 hour reply window is open; None when there is no thread or no message."""
        thread = self.thread(client_id, conversation_id)
        if not thread or not thread["body"].get("last_inbound_at"):
            return None
        return rules.window_open(thread["body"]["last_inbound_at"], at or records.time_text(self.now()))

    # ---- one responder, takeover, handoff, opt-out ----------------------------------------------
    def claim(self, client_id, conversation_id, responder):
        """Give a conversation its one responder. The first responder wins; a competing one is Conflict."""
        client_id = _named(client_id)
        if responder not in rules.ACTIVE_RESPONDERS:
            raise Refusal("a responder is a person or an approved agent")
        thread = self._thread(client_id, conversation_id)
        if thread is None:
            raise Refusal(f"there is no conversation {conversation_id!r} for this client")
        current = thread["body"].get("responder")
        if current == responder:
            return thread
        if current in rules.ACTIVE_RESPONDERS:
            raise Conflict(f"a second responder cannot start: {current} already owns this conversation")
        scope = {key: thread[key] for key in records.SCOPE}
        body = _revise(thread["body"], responder=responder, state="assigned")
        return self._save(thread, body, scope, conversation_id)

    def takeover(self, client_id, conversation_id, *, by="person-1"):
        """Manual takeover: a person owns the conversation and the AI stops."""
        return self._update(client_id, conversation_id, {"responder": "person", "state": "taken_over",
                                                          "taken_over_by": by, "next_action": None})

    def handoff(self, client_id, conversation_id, *, reason="talk-to-human"):
        """Handoff: the AI stops and a person answers."""
        return self._update(client_id, conversation_id, {"responder": "person", "state": "handed_off",
                                                          "handoff_reason": reason, "next_action": None})

    def opt_out(self, client_id, conversation_id, *, reason="opt-out"):
        """Honour an opt-out: no responder is assigned and nothing is sent."""
        return self._update(client_id, conversation_id, {"responder": "none", "state": "opted_out",
                                                          "opted_out": True, "next_action": None})

    # ---- Skill 38 playbook ------------------------------------------------------------------------
    def _playbook(self, command, at):
        """Parse the approved W03 conversation playbook through Skill 38's own entry point."""
        try:
            row = tables.skill_for(CONVERSATIONS_JOB)
            folder = self.host.skill_folder(row["skill"])
        except tables.UnknownJob:
            row, folder = None, None
        if not folder or not row:
            return None, records.result_for(
                command, "failed", "Skill 38 is not on this machine, so the conversation rules cannot be read.", at,
                failure_code="unavailable", recovery_action="Install Skill 38 on this machine.")
        script = os.path.join(folder, row["entry_point"].split(":", 1)[0])
        try:
            answer = self.host.run_child([script, "parse", str(PLAYBOOK_PATH)], timeout_seconds=60)
        except NotAvailable as exc:
            return None, records.result_for(
                command, "failed", rules.plain("Skill 38 cannot run on this machine: " + str(exc)), at,
                failure_code="unavailable", recovery_action="Check Skill 38 is installed with its settings.")
        except Refusal as exc:
            return None, records.result_for(
                command, "refused", "The host refused to start Skill 38.", at,
                failure_code=getattr(exc, "code", "invalid_input"), recovery_action="Check the host and try again.")
        if answer.get("timed_out"):
            return None, records.result_for(
                command, "unknown", "Skill 38 did not answer in time; read the conversation before assigning again.", at)
        if answer.get("exit_code") != 0:
            detail = rules.plain(answer.get("error_output") or answer.get("output") or "")
            return None, records.result_for(
                command, "failed", rules.plain("Skill 38 refused the conversation playbook. " + detail), at,
                failure_code="provider_refused", recovery_action="Read what Skill 38 reported and correct the playbook.")
        try:
            parsed = json.loads(answer.get("output") or "")
        except ValueError:
            return None, records.result_for(
                command, "failed", "Skill 38's answer was not readable.", at,
                failure_code="check_failed", recovery_action="Read the conversation playbook with Skill 38 by hand.")
        if not isinstance(parsed, dict) or not isinstance(parsed.get("phases"), list) or not parsed["phases"]:
            return None, records.result_for(
                command, "failed", "Skill 38's playbook names no phase to follow.", at,
                failure_code="check_failed", recovery_action="Fix the W03 conversation playbook and read it again.")
        return parsed, None

    # ---- the action -------------------------------------------------------------------------------
    def _refused(self, command, at, code, message, recovery, *, retry="never"):
        return records.result_for(command, "refused", rules.plain(message), at, failure_code=code, retry=retry,
                                  recovery_action=rules.plain(recovery))

    def _record_message(self, command, existing, at, *, responder, state, next_action, keep=False):
        """Save the thread with this message recorded; returns (saved, None) or (None, failure Result)."""
        message_id = command["inputs"]["message_id"]
        conversation_id = command["inputs"]["conversation_id"]
        old = existing["body"] if existing else {}
        ids = list(old.get("message_ids") or [])
        if message_id not in ids:
            ids.append(message_id)
        if keep:
            responder, state, next_action = old.get("responder"), old.get("state"), old.get("next_action")
        last_at = old.get("last_inbound_at") if message_id in (old.get("message_ids") or []) and old.get("last_inbound_at") else at
        body = _body(thread_id=conversation_id, channel=command["inputs"]["channel"],
                     referral_confidence=command["inputs"]["source_precision"],
                     first_message_id=old.get("first_inbound_message_id") or message_id,
                     last_message_id=message_id, message_ids=ids, last_inbound_at=last_at,
                     window_expires_at=rules.window_expires_at(last_at), is_lead=True, responder=responder,
                     state=state, next_action=next_action,
                     channel_only=command["inputs"]["source_precision"] not in referral.RELIABLE_PRECISIONS,
                     resolved_source=old.get("resolved_source"), opted_out=bool(old.get("opted_out")),
                     taken_over_by=old.get("taken_over_by"), handoff_reason=old.get("handoff_reason"))
        scope = {key: command[key] for key in records.SCOPE}
        try:
            return self._save(existing, body, scope, conversation_id), None
        except StaleRevision as exc:
            return None, records.result_for(
                command, "refused", rules.plain(str(exc) or "The conversation changed since it was read."), at,
                failure_code="stale_revision", retry="after_fresh_diff",
                recovery_action="Read the conversation thread again before assigning.")
        except Refusal as exc:
            code = exc.code if exc.code in REFUSAL_CODES else "conflict"
            return None, records.result_for(
                command, "refused", rules.plain(str(exc) or "The conversation thread could not be saved."), at,
                failure_code=code, recovery_action="Read the conversation thread and try again.")
        except records.ContractError as exc:
            return None, records.result_for(
                command, "refused", rules.plain(str(exc)), at, failure_code="invalid_input",
                recovery_action="Check the conversation, message and client ids and try again.")

    def handle(self, command):
        """The checked Result of one checked Command."""
        command = records.check("command", command)
        at = records.time_text(self.now())
        action = tables.actions().get(command["action"])
        if action is None or action["module"] != self.module or command["action"] != ACTION:
            return records.result_for(command, "refused", "This is not something this part can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        inputs = command["inputs"]
        client_id, conversation_id, message_id = command["client_id"], inputs["conversation_id"], inputs["message_id"]
        channel, source_precision = inputs["channel"], inputs["source_precision"]
        existing = self._thread(client_id, conversation_id)
        old = existing["body"] if existing else None
        ref = [{"kind": "contact_record", "id": conversation_id}]

        if old and old.get("opted_out"):
            return records.result_for(
                command, "done", "This contact opted out; no responder is assigned and nothing is sent.", at,
                details={"responder": "none", "next_action": None}, object_refs=ref)
        seen = bool(old and message_id in (old.get("message_ids") or []))
        expiry = old.get("window_expires_at") if old and seen else None
        if expiry and at >= expiry:
            return records.result_for(
                command, "done", "The 24 hour reply window has closed; nothing is sent until the person writes again.",
                at, details={"responder": "none", "next_action": None}, object_refs=ref)
        if old and old.get("state") in ("taken_over", "handed_off"):
            saved = existing
            if not seen:
                saved, failure = self._record_message(command, existing, at, responder="person", state=old["state"],
                                                      next_action=None, keep=True)
                if failure is not None:
                    return failure
            return records.result_for(
                command, "done", "A person owns this conversation; the AI stops and takes no action.", at,
                details={"responder": "person", "next_action": None},
                object_refs=[{"kind": "contact_record", "id": conversation_id, "revision": saved["revision"]}],
                observed_version=saved["revision"])
        if seen and old.get("state") == "assigned" and old.get("responder") in rules.ACTIVE_RESPONDERS:
            return records.result_for(
                command, "done", "Already assigned.", at,
                details={"responder": old["responder"], "next_action": old.get("next_action")},
                object_refs=[{"kind": "contact_record", "id": conversation_id, "revision": existing["revision"]}],
                observed_version=existing["revision"])

        configured = self.configured_rules.get("responders")
        chosen = None
        if configured is not None:
            if not isinstance(configured, (list, tuple)) or not configured:
                return self._refused(command, at, "invalid_input", "The conversation rules name no responder.",
                                     "Configure one responder: a person or the approved AI agent.")
            distinct = list(dict.fromkeys(configured))
            if len(distinct) > 1:
                return self._refused(
                    command, at, "conflict",
                    "Two responders are configured for this conversation; a competing responder never starts.",
                    "Leave exactly one responder configured.")
            if distinct[0] not in rules.ACTIVE_RESPONDERS:
                return self._refused(command, at, "invalid_input", "A responder is a person or the approved AI agent.",
                                     "Configure one responder: a person or the approved AI agent.")
            chosen = distinct[0]

        parsed, failure = self._playbook(command, at)
        if failure is not None:
            return failure
        approved = _approved_ai(parsed)
        if chosen == "person":
            preferred = "person"
        elif chosen == "agent":
            preferred = "agent" if approved else "person"
        else:
            flag = self.configured_rules.get("approved_ai")
            preferred = "agent" if (approved if flag is None else (bool(flag) and approved)) else "person"
        current = old.get("responder") if old else None
        if current in rules.ACTIVE_RESPONDERS and current != preferred:
            return self._refused(
                command, at, "conflict",
                f"A competing responder is refused: {current} already owns this conversation.",
                "Keep the responder already assigned; a takeover or handoff changes it for a person.")
        next_action = _next_action(parsed)
        saved, failure = self._record_message(command, existing, at, responder=preferred, state="assigned",
                                              next_action=next_action)
        if failure is not None:
            return failure
        channel_only = source_precision not in referral.RELIABLE_PRECISIONS
        note = ("No reliable ad reference arrived, so the channel is reported only." if channel_only
                else f"Referral confidence is {source_precision}.")
        who = "the approved AI responder" if preferred == "agent" else "a person"
        return records.result_for(
            command, "done", rules.plain(f"Assigned {who} for {channel} conversation {conversation_id}. {note}"), at,
            details={"responder": preferred, "next_action": next_action},
            object_refs=[{"kind": "contact_record", "id": conversation_id, "revision": saved["revision"]}],
            observed_version=saved["revision"])

"""F115 - the cloud door for Skill 86.

`commands/run.py`, `commands/pending.py` and the timed job's `scheduler/tick.py` all come
through here. The app is on for this box when the box's campaigns moved to it (F116's own
stamp, which stands on the box, so it holds with Command Center down; no company is switched
on before that move) or when Command Center reports it. Then every campaign command
from chat or Telegram is handed to Command Center's local forwarder (F120) and the
app's answer is read back. The box's engine runs nothing, writes nothing in its
store and never becomes a second writer. With the app off, the door hands the
command to phase one's dispatcher exactly as F09 does.

F120 takes one of the six interface calls of F64's `interface-call` shape (version
1) and returns the app's answer as a JSON object:

* a campaign command is handed over as `start_chat`, with the owner's words (or a
  canonical rendering of the command when no words were given) and the command's
  original `request_key` unchanged. The command must be a name F66's registry
  knows; an unknown name is refused and never forwarded;
* after a lost connection the door reads status with `read_events` for the
  command's campaign, under a request key of its own, and never sends the command
  again;
* the default forwarder posts to Command Center's local door route
  (`POST /api/funnel-studio/door`) through the host's `cc_request`, which carries
  the box's own token;
* with the app unreachable the exact sentence is returned and no local job starts;
* a decision on an approval (`approval.act`) is never forwarded: the owner decides
  it in the app.

For a company with the app on, the box's timed job (`tick`) runs nothing in the
box's store, makes no forwarded call, and answers "run by the app".

These are phase one F56's paired rules, pointed at the cloud: the original request
key, a status read after a lost connection, no resend, no second writer. The door
sends no message to any person.
"""
from __future__ import annotations

import hashlib
import http.client
import socket
import urllib.error
from datetime import datetime, timezone

from ufa.campaign.commands import events
from ufa.campaign.commands.doors import PHRASES
from ufa.campaign.move.move import COMPANY_MARK
from ufa.core.contracts import records, tables, validate
from ufa.core.contracts.interfaces import NoClient, Refusal

DOOR_PATH = "/api/funnel-studio/door"
UNREACHABLE = "The app cannot be reached right now. Your work is saved there. Try again in a few minutes."
RUN_BY_APP = "run by the app"
APPROVAL_DECISION = "approval.act"
INTERFACE_CALLS = ("start_chat", "read_chat", "answer_question", "owner_link", "read_events", "transfer_campaign")
DOORS = ("chat", "app", "claude-nine", "schedule")
_START_CHAT_KEYS = {"version", "call", "request_key", "door", "chat_id", "words", "page_ref"}
_READ_EVENTS_KEYS = {"version", "call", "request_key", "door", "after", "run_id"}
# The last two: the answer began and was cut off or garbled, so the call did arrive.
_LOST_KINDS = (TimeoutError, socket.timeout, ConnectionResetError, BrokenPipeError, ConnectionAbortedError,
               http.client.IncompleteRead, http.client.BadStatusLine)


class ConnectionLost(Exception):
    """The call was sent and the connection dropped before an answer came back."""


class ServiceUnavailable(Exception):
    """The app or the local forwarder cannot be reached; nothing was sent."""


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _is_id(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/id"}, "common.json")


def _lost_error(exc):
    if isinstance(exc, _LOST_KINDS):
        return True
    return isinstance(exc, urllib.error.URLError) and isinstance(getattr(exc, "reason", None), _LOST_KINDS)


def default_words(command):
    """The words for the app's chat when the caller gave none: F09's fixed phrase, or the command itself."""
    action, inputs = command["action"], command["inputs"]
    for phrase, (fixed_action, fixed_inputs) in PHRASES.items():
        if action == fixed_action and inputs == fixed_inputs:
            return phrase
    payload = {"action": action, "target": command["target"], "inputs": inputs,
               "expected_revision": command["expected_revision"], "approval_refs": command["approval_refs"]}
    return "Campaign command for the app: " + records.canonical(payload)


def check_call(call):
    """The checked `interface-call` shape of F64 for the two calls this door builds; Refusal otherwise."""
    if not isinstance(call, dict):
        raise Refusal("an interface call is an object")
    name = call.get("call")
    if name not in INTERFACE_CALLS:
        raise Refusal(f"{name!r} is not one of the six interface calls")
    version = call.get("version")
    if isinstance(version, bool) or version != 1:
        raise Refusal("an interface call is version 1")
    if not _is_id(call.get("request_key")):
        raise Refusal("request_key must be an opaque id")
    if call.get("door") not in DOORS:
        raise Refusal("door must be chat, app, claude-nine or schedule")
    if name == "start_chat":
        if set(call) != _START_CHAT_KEYS:
            raise Refusal("a start_chat call has exactly chat_id, words and page_ref")
        if call["chat_id"] is not None and not _is_id(call["chat_id"]):
            raise Refusal("chat_id must be an id or null")
        if call["page_ref"] is not None and not _is_id(call["page_ref"]):
            raise Refusal("page_ref must be an id or null")
        if not isinstance(call["words"], str) or not 1 <= len(call["words"]) <= 20000:
            raise Refusal("words must be plain text of 1 to 20000 characters")
    elif name == "read_events":
        if set(call) != _READ_EVENTS_KEYS:
            raise Refusal("a read_events call has exactly after and run_id")
        if call["after"] is not None and not _is_id(call["after"]):
            raise Refusal("after must be an id or null")
        if call["run_id"] is not None and not _is_id(call["run_id"]):
            raise Refusal("run_id must be an id or null")
    return call


class F120Forwarder:
    """Calls Command Center's local door route (F120) with the box's own token through the host."""

    def __init__(self, host=None, *, path=DOOR_PATH):
        self.host, self.path = host, path

    def forward(self, call):
        if self.host is None or not callable(getattr(self.host, "cc_request", None)):
            raise ServiceUnavailable("Command Center's door route is not set on this machine")
        try:
            status, body = self.host.cc_request("POST", self.path, call)
        except (ConnectionLost, ServiceUnavailable):
            raise
        except Exception as exc:  # noqa: BLE001 - a transport failure is an answer, never a crash
            if _lost_error(exc):
                raise ConnectionLost("the connection was lost while the door forwarder was called") from None
            raise ServiceUnavailable("the door forwarder could not be reached") from None
        if not isinstance(status, int) or isinstance(status, bool):
            raise ServiceUnavailable("the door forwarder gave no answer")
        if status == 504:  # Command Center or the app's own host: it was sent, and no answer to it came back
            raise ConnectionLost("the app's answer was lost on the way")
        if status >= 500:
            raise ServiceUnavailable(f"the door forwarder answered {status}")
        if not isinstance(body, dict):
            if 200 <= status < 300:
                raise ConnectionLost("the door forwarder's answer could not be read")
            return {"state": "refused", "failure_code": "invalid_input",
                    "message": "The door forwarder refused the call."}
        return body


class CloudDoor:
    """F115: Skill 86's one door for a company whose app is on."""

    def __init__(self, *, dispatcher, access=None, forwarder=None, host=None, scheduler=None, now=None,
                 command_names=None, move=None):
        self.dispatcher, self.access, self.scheduler, self.host = dispatcher, access, scheduler, host
        self.move = move
        if forwarder is None:
            forwarder = F120Forwarder(host)
        self._forward = forwarder.forward if callable(getattr(forwarder, "forward", None)) else forwarder
        if not callable(self._forward):
            raise TypeError("a forwarder is a callable or an object with forward(call)")
        self.now = now or (lambda: datetime.now(timezone.utc))
        self._names = None if command_names is None else tuple(sorted(command_names))

    def _at(self):
        return records.time_text(self.now())

    # ---- what Command Center says and which names are forwarded ---------------------------------------
    def command_names(self):
        """The command names the door forwards: F66's registry, read at call time."""
        if self._names is not None:
            return self._names
        names = set(tables.actions())
        handlers = getattr(self.dispatcher, "_handlers", None)
        if isinstance(handlers, dict):
            names.update(handlers)
        return tuple(sorted(names))

    def _report(self, client_id, binding_id, run_id):
        if self.access is None or not binding_id:
            return None
        report = getattr(self.access, "report", None)
        if not callable(report):
            return None
        if run_id is not None:
            try:
                return report(client_id, binding_id, run_id=run_id)
            except TypeError:
                pass
            except Exception:  # noqa: BLE001 - an unanswered report is no report
                return None
        try:
            return report(client_id, binding_id)
        except Exception:  # noqa: BLE001
            return None

    def _moved(self, client_id, run_id=None):
        """True when this box's own stamp says the campaign, or the whole company, moved to the app."""
        if self.move is None:
            return False
        stamp = (run_id and self.move.stamp(client_id, run_id)) or self.move.stamp(client_id, COMPANY_MARK) or {}
        return stamp.get("state") == "moved" and stamp.get("to") == "app"

    def app_on(self, client_id, *, run_id=None, binding_id=None):
        """True when the box's campaigns moved to the app, or Command Center reports that the app is on."""
        _named(client_id)
        if self.move is not None and self.move.side != "box":
            return False  # the app's own engine: it is the writer and hands nothing to itself
        return self._moved(client_id, run_id) or self._reported_on(client_id, run_id, binding_id)

    def _reported_on(self, client_id, run_id, binding_id):
        view = getattr(self.access, "run_view", None)
        if callable(view):  # the full report reads the same route and starts child programs besides
            try:
                answer = view(client_id, run_id) if run_id is not None else None
            except Exception:  # noqa: BLE001
                answer = None
            return isinstance(answer, dict) and answer.get("app") is True
        report = self._report(client_id, binding_id, run_id)
        if isinstance(report, dict) and report.get("command_center") == "available":
            app = report.get("app")
            if isinstance(app, dict) and app.get("turned_on") is True:
                return True
        return False

    def _store_of(self):
        store = getattr(self.dispatcher, "store", None)
        if store is None and self.scheduler is not None:
            store = getattr(self.scheduler, "store", None)
        return store

    def _binding_id(self, client_id, store):
        if self.scheduler is not None and callable(getattr(self.scheduler, "schedule", None)):
            try:
                record = self.scheduler.schedule(client_id)
                if isinstance(record, dict):
                    binding = (record.get("body") or {}).get("binding_id")
                    if isinstance(binding, str) and binding:
                        return binding
            except Exception:  # noqa: BLE001
                pass
        if store is not None:
            try:
                bindings = store.find(client_id, "binding")
                if len(bindings) == 1:
                    return bindings[0]["binding_id"]
            except Exception:  # noqa: BLE001
                pass
        return None

    def _app_on_for_tick(self, client_id):
        store = self._store_of()
        run_ids = []
        if store is not None:
            try:
                run_ids = [campaign["run_id"] for campaign in store.find(client_id, "campaign")]
            except Exception:  # noqa: BLE001
                run_ids = []
        if self.move is not None and self.move.side != "box":
            return False
        if all(self._moved(client_id, run_id) for run_id in run_ids or [None]):
            return True  # one that stayed is still the box's to run; F50 passes over those that left
        binding_id = self._binding_id(client_id, store)
        return any(self._reported_on(client_id, run_id, binding_id) for run_id in run_ids or [None])

    # ---- the one door for a campaign command -----------------------------------------------------------
    def submit(self, command, *, words=None, chat_id=None, page_ref=None):
        """Run one campaign command: locally with the app off, forwarded through F120 with the app on."""
        records.check("command", command)
        client_id, action = command["client_id"], command["action"]
        if not self.app_on(client_id, run_id=command["run_id"], binding_id=command["binding_id"]):
            return self.dispatcher.submit(command)
        if action not in self.command_names():
            return self._refused(command, "unsupported", "I do not know how to do that.", "Ask for it in another way.")
        if action == APPROVAL_DECISION:
            return self._refused(command, "unsupported",
                                 "A decision on an approval is never forwarded. The owner decides it in the app.",
                                 "Ask the owner to decide it in the app.")
        try:
            call = self._start_chat_call(command, words=words, chat_id=chat_id, page_ref=page_ref)
        except Refusal as exc:
            return self._refused(command, "invalid_input", " ".join(str(exc).split())[:300],
                                 "Send the campaign command with its words again.")
        try:
            answer = self._send(call)
        except ConnectionLost:
            return self._after_lost(command, call)
        except ServiceUnavailable:
            return self._unreachable(command)
        if self._unreachable_answer(answer):
            return self._unreachable(command)
        return answer

    def as_result(self, command, answer):
        """What `submit` gave back as a Result: the app's own answer has none of a Result's fields."""
        if "command_id" in answer:
            return answer
        if answer.get("ok") is True:
            return records.result_for(command, "running", "The app has this request and does it there.", self._at(),
                                      details={"app": answer})
        return self._refused(command, "provider_refused", events.line(str(answer.get("message") or "The app did not take this request.")),
                             "Put right what is named here, then ask again.")

    def submit_queued(self, client_id, run_id):
        """Hand each command Command Center holds for this run to the app. Command Center, never the box's store, is
        told what came of it, so it lists the command no longer; one the app could not be reached for stays listed."""
        results = []
        for command in self.dispatcher._queued(client_id, run_id):
            result = self.as_result(command, self.submit(command))
            results.append(result)
            if result["failure_code"] != "unavailable":
                state = "done" if result["state"] in ("running", "done") else "failed"
                self.host.send_event(events.build(
                    "step_event", command, self._at(), command.get("origin"), command["command_id"], event_type="step",
                    step=events.INSTRUCTION, state=state, line=events.line(result["message"]), command_id=command["command_id"],
                    command_outcome="done" if state == "done" else "refused"))
        return results

    def _send(self, call):
        check_call(call)
        try:
            answer = self._forward(call)
        except (ConnectionLost, ServiceUnavailable):
            raise
        except Exception as exc:  # noqa: BLE001 - a refusal from the forwarder is an answer
            if isinstance(exc, Refusal) and getattr(exc, "code", None) == "unavailable":
                raise ServiceUnavailable(str(exc)) from None
            raise
        if not isinstance(answer, dict):
            raise ConnectionLost("the app's answer could not be read")
        return answer

    def _start_chat_call(self, command, *, words=None, chat_id=None, page_ref=None):
        if words is None:
            words = default_words(command)
        if not isinstance(words, str) or not words.strip():
            raise Refusal("the words of a campaign command must be plain text")
        if len(words) > 20000:
            raise Refusal("the words of a campaign command are longer than the app's limit")
        origin = command.get("origin") if isinstance(command.get("origin"), dict) else {}
        door = origin.get("door") if origin.get("door") in DOORS else "chat"
        if page_ref is None and command["target"].get("kind") == "page":
            page_ref = command["target"]["id"]
        return check_call({"version": 1, "call": "start_chat", "request_key": command["request_key"],
                           "door": door, "chat_id": chat_id, "words": words, "page_ref": page_ref})

    # ---- a lost connection: read status, never send again ------------------------------------------------
    def _status_call(self, command, door):
        digest = hashlib.sha256(records.canonical([command["client_id"], command["run_id"],
                                                    command["request_key"]]).encode("utf-8")).hexdigest()[:24]
        return check_call({"version": 1, "call": "read_events", "request_key": f"status-{digest}", "door": door,
                           "after": None, "run_id": command["run_id"]})

    def read_status(self, client_id, run_id, *, request_key, door="chat"):
        """Read one campaign's status through F120 with a read_events call (no send)."""
        _named(client_id)
        return self._send(check_call({"version": 1, "call": "read_events", "request_key": request_key,
                                      "door": door, "after": None, "run_id": run_id}))

    def _after_lost(self, command, sent_call):
        status_call = self._status_call(command, sent_call["door"])
        details = {"request_key": command["request_key"], "next_supported_action": "status",
                   "local_fallback": False, "writer": "app-only",
                   "status_request_key": status_call["request_key"]}
        try:
            status_answer = self._send(status_call)
        except (ConnectionLost, ServiceUnavailable):
            details["status_read"] = "unavailable"
            message = ("The connection was lost after the request was sent, and the status could not be read. "
                       "It has not been sent again.")
        else:
            details["status"] = status_answer
            if self._unreachable_answer(status_answer):
                details["status_read"] = "unavailable"
            message = ("The connection was lost after the request was sent. The campaign's status was read; "
                       "it was not sent again.")
        return records.result_for(command, "unknown", message, self._at(), failure_code="unknown_outcome",
                                  retry="after_reconcile",
                                  recovery_action="Read the campaign's status before asking again; it is never sent again.",
                                  details=details)

    # ---- answers the door gives without a local write ---------------------------------------------------
    def _refused(self, command, code, message, recovery):
        return records.result_for(command, "refused", message, self._at(), failure_code=code, retry="never",
                                  recovery_action=recovery)

    def _unreachable(self, command):
        return records.result_for(command, "failed", UNREACHABLE, self._at(), failure_code="unavailable",
                                  retry="same_request", recovery_action="Try again in a few minutes.",
                                  details={"request_key": command["request_key"], "local_fallback": False,
                                           "writer": "app-only"})

    @staticmethod
    def _unreachable_answer(answer):
        if not isinstance(answer, dict):
            return False
        if answer.get("state") in ("unavailable", "unreachable"):
            return True
        if answer.get("failure_code") == "unavailable":
            return True
        return answer.get("error") in ("app_unreachable", "unavailable", "upstream_unavailable") or \
            answer.get("refusal") in ("app_unreachable", "unavailable")

    # ---- the box's timed job -------------------------------------------------------------------------------
    def tick(self, client_id):
        """One tick: with the app on, run nothing, forward nothing and say the app runs it."""
        _named(client_id)
        if self._app_on_for_tick(client_id):
            return records.check_shape("tick_summary", {"ran": [RUN_BY_APP], "missed": [], "next_due_at": None})
        if self.scheduler is None:
            return None
        return self.scheduler.tick(client_id)

"""F115 — the cloud door for Skill 86: with the app on, the box writes nothing.

When Command Center reports that this company's app is on, every campaign command
from chat or Telegram is handed to Command Center's local forwarder (F120) and the
app's answer is read back. The box's engine does not run the job, and this door
never becomes a second writer. With the app off it hands the command to the local
dispatcher exactly as before (phase one's F09 rows are untouched by this piece).

    door = CloudDoor(local=dispatcher.submit, forwarder=forwarder, access=access, store=store, now=now)
    result = door.submit(command)   # the same Command in, the same Result out, whichever side ran it

`forwarder` is F120's door in miniature (its wire shape is F120's own piece):

    forwarder.forward(command)        -> the app's checked Result; called once per command
    forwarder.status(request_key)     -> that Result, or None when the app has no answer yet

It raises `Unreachable` when nothing could be sent, and `LostConnection` when the
call may have arrived but its answer was lost. After a lost connection the door
reads status once and never sends a second time. It sends no message to anyone:
the answer goes back to the caller, and the caller says it.

The box's timed work is the app's keeper's job for an app-on company, so
`timed_work` answers "run by the app" and makes no call at all.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NotAvailable

UNREACHABLE = "The app cannot be reached right now. Your work is saved there. Try again in a few minutes."
RUN_BY_APP = "This timed work is run by the app."
LOST = "The app may have the work, but its answer was lost. Read its status before anything is sent again."


class Unreachable(Exception):
    """The forwarder could not be reached, so nothing was sent."""


class LostConnection(Exception):
    """The call may have reached the app, but its answer never came back."""


def _utcnow():
    return datetime.now(timezone.utc)


class CloudDoor:
    """One way in for a campaign command: the app when it is on, the box when it is off."""

    def __init__(self, *, local: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None, forwarder=None,
                 access=None, store=None, app_on=None, now=None):
        self.local, self.forwarder, self.access, self.store = local, forwarder, access, store
        # app_on: None (ask the access report), a bool, or callable(client_id, run_id) -> bool.
        self.app_on, self.now = app_on, now or _utcnow

    def _at(self):
        return records.time_text(self.now())

    # ---- is the app on for this company? ---------------------------------------------------------------
    def _reported_on(self, client_id, run_id, binding_id):
        """True only on a positive report; unknown, absent and unreachable all read as off."""
        if callable(self.app_on):
            return bool(self.app_on(client_id, run_id))
        if self.app_on is not None:
            return bool(self.app_on)
        if self.access is None:
            return False
        try:
            try:
                report = self.access.report(client_id, binding_id, run_id=run_id)
            except TypeError:
                report = self.access.report(client_id, binding_id)
        except (NotAvailable, records.ContractError):
            return False
        app = (report or {}).get("app") or {}
        return bool(app.get("turned_on"))

    def is_app_on(self, client_id, run_id, binding_id=None):
        """The move stamp, when there is one, is the authority; otherwise the report decides."""
        if self.store is not None:
            try:
                stamp = self.store.get(client_id, "campaign_move", run_id)
            except Exception:  # noqa: BLE001 - a store that cannot say leaves the report in charge
                stamp = None
            if stamp is not None:
                body = stamp.get("body") or {}
                if body.get("state") == "moved":
                    return body.get("to") == "app"
        return self._reported_on(client_id, run_id, binding_id)

    # ---- one campaign command --------------------------------------------------------------------------
    def submit(self, command):
        checked = records.check("command", command)
        if not self.is_app_on(checked["client_id"], checked["run_id"], checked["binding_id"]):
            return self._local(checked)
        if self.forwarder is None:
            return self._unreachable(checked)
        try:
            answer = self.forwarder.forward(copy.deepcopy(checked))
        except Unreachable:
            return self._after_loss(checked, sent=False)
        except (LostConnection, TimeoutError):
            return self._after_loss(checked, sent=True)
        except (ConnectionError, OSError):
            return self._after_loss(checked, sent=False)
        if answer is None:
            return self._after_loss(checked, sent=True)
        return self._answer(checked, answer)

    handle = submit

    def _local(self, command):
        if self.local is None:
            return records.result_for(command, "refused", "The part that does this is not set up on this machine.",
                                      self._at(), failure_code="unavailable",
                                      recovery_action="Ask for it in another way.")
        return self.local(command)

    def _answer(self, command, answer):
        """The app's Result, checked and carrying this request; never a second send to fix it."""
        try:
            checked = records.check("result", answer)
        except records.ContractError:
            return records.result_for(command, "unknown", LOST, self._at())
        if checked["request_key"] != command["request_key"] or checked["client_id"] != command["client_id"] \
                or checked["run_id"] != command["run_id"] or checked["action"] != command["action"]:
            return records.result_for(command, "unknown", LOST, self._at())
        return checked

    def _after_loss(self, command, *, sent):
        """Nothing sent: the exact sentence. Something may have been sent: read the status once,
        and never send a second time from here."""
        if not sent:
            return self._unreachable(command)
        try:
            found = self.forwarder.status(command["request_key"])
        except Exception:  # noqa: BLE001 - no answer either way; the caller reconciles, nobody resends
            found = None
        if found is not None:
            return self._answer(command, found)
        return records.result_for(command, "unknown", LOST, self._at())

    def _unreachable(self, command):
        return records.result_for(command, "refused", UNREACHABLE, self._at(), failure_code="unavailable",
                                  retry="same_request", recovery_action="Try again in a few minutes.")

    # ---- the box's timed work --------------------------------------------------------------------------
    def timed_work(self, client_id, run_id=None, *, binding_id=None, local_timed=None):
        """With the app on: nothing runs here and no call is made; the app's keeper runs it.

        With the app off: the local timed work runs exactly as before, when one is given.
        """
        if self.is_app_on(client_id, run_id, binding_id):
            return {"state": "run_by_app", "app_turned_on": True, "ran": [], "message": RUN_BY_APP}
        if local_timed is not None:
            return local_timed(client_id, run_id)
        return None

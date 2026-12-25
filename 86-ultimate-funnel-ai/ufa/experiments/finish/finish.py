"""F45 — Finish, promote and verify.

Finishing a test has three typed paths, kept separate on purpose:

* `finish.end` — freezes the analysis cohort at its cutoff. The experiment moves to
  `closed_to_analysis` while Convert & Flow's split is still running, so public traffic is
  untouched: the cohort cutoff and the public route are different facts.
* `finish.promote` — stops Convert & Flow's own split through Skill 6's capture-gated
  `funnels.split_finish`, keeps the winner, reads the page back and verifies it, makes the winner
  the new Version A, writes the Decision once to the client's own learning ledger and offers the
  next idea the ledger picks. It never starts a new test: the offer waits for the owner's yes.
  When Skill 6 returns the by-hand step, or auto mode has no independently verified method, the
  Result is the typed operator-required path instead.
* `finish.operator_required` — the by-hand step with exact instructions for the owner.

Only supported operations are sent: one `convert_flow.split_step` call for `funnels.split_finish`.
No share is moved to 99/1 and no percentage is reset: a split whose stored share is not the
approved even 50/50 is refused before anything is sent, and no browser selector is written or
guessed. The owner's `traffic_routing` yes for `split.finish` is checked again at the moment of
action, and this module never calls `page.publish`. An unknown outcome is stored with its release
marked `unknown`; a retry first reads the live page to reconcile and never sends the finish again
until that read settles it.
"""
from __future__ import annotations

import copy
import hashlib
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import (Conflict, NoClient, NotAuthorized, NotAvailable, Refusal,
                                           StaleRevision)
from ufa.adapters.skill06 import blocks
from ufa.adapters.skill06.bridge import Skill6CallError
from ufa.adapters.skill06.guards import ask_what_the_owner_saw, seen_there
from ufa.campaign.intake import website
from ufa.core.authority import said
from ufa.experiments.native_split import capture_file, step_facts
from ufa.releases.history.history import write_note

MODULE = "finish"
ACTION_END = "finish.end"
ACTION_PROMOTE = "finish.promote"
ACTION_OPERATOR = "finish.operator_required"
ACTIONS = (ACTION_END, ACTION_PROMOTE, ACTION_OPERATOR)

PATHS = ("end", "promote", "operator_required")
PATH_END, PATH_PROMOTE, PATH_OPERATOR_REQUIRED = PATHS

KIND_COHORT = "test_cohort"
KIND_FINISH = "test_finish"
KIND_SPLIT_RUN = "split_run"          # F42's stored run record
KIND_METHOD_PROOF = "finish_method_proof"
RETRIES = ("never", "same_request", "after_fresh_diff", "after_reconcile", "after_owner")
FAILURE_CODES = ("invalid_input", "unsupported", "unsupported_version", "implicit_default_account",
                 "not_authorized", "stale_revision", "conflict", "missing_prerequisite", "unavailable",
                 "provider_refused", "unknown_outcome", "check_failed")
ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")
HTTP_TIMEOUT_SECONDS = 10

_ID = {"$ref": "common.json#/$defs/id"}
_TIME = {"$ref": "common.json#/$defs/time"}
_VERSION = {"$ref": "common.json#/$defs/version"}
_REVISION = {"type": "integer", "minimum": 1}

INPUT_SCHEMAS: Dict[str, Dict[str, Any]] = {
    ACTION_END: {
        "type": "object", "additionalProperties": False,
        "required": ["experiment_id", "cohort_cutoff"],
        "properties": {"experiment_id": _ID, "cohort_cutoff": _TIME},
    },
    ACTION_PROMOTE: {
        "type": "object", "additionalProperties": False,
        "required": ["experiment_id", "keep", "decision_id", "release_id",
                     "baseline_revision", "challenger_revision"],
        "properties": {
            "experiment_id": _ID, "keep": _VERSION, "decision_id": _ID, "release_id": _ID,
            "baseline_revision": _REVISION, "challenger_revision": _REVISION,
            "mode": {"enum": ["ask_owner", "auto"]},
            "operator_confirmed": {"type": "boolean"},
        },
    },
    ACTION_OPERATOR: {
        "type": "object", "additionalProperties": False,
        "required": ["experiment_id", "keep"],
        "properties": {"experiment_id": _ID, "keep": _VERSION},
    },
}


class _Refuse(Exception):
    """A refusal that becomes a checked refused Result; nothing is written."""

    def __init__(self, code: str, message: str, *, retry: str = "never", recovery: Optional[str] = None,
                 details: Optional[Dict[str, Any]] = None, prior_version: Any = None,
                 observed_version: Any = None) -> None:
        super().__init__(message)
        self.code, self.message, self.retry, self.recovery, self.details = code, message, retry, recovery, details
        self.prior_version, self.observed_version = prior_version, observed_version


def _named(client_id: Any) -> str:
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _line(text: Any) -> str:
    """One plain line a person can read: no line breaks, at most 300 characters."""
    return " ".join(str(text).split())[:300] or "No details."


def _with_suffix(value: str, suffix: str, limit: int = 128) -> str:
    return value[:limit - len(suffix)] + suffix


def _safe_name(value: Any) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", str(value))[:80] or "finish"


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _scripts_text(scripts: Any) -> Optional[str]:
    items = [str(item) for item in (scripts or [])]
    return ", ".join(items) if items else None


def _parse_time(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _is_time(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        _parse_time(value)
    except ValueError:
        return False
    return True


def _valid_code(code: Any, fallback: str) -> str:
    return code if code in FAILURE_CODES else fallback


def _http_get(url: str, timeout: int = HTTP_TIMEOUT_SECONDS) -> Dict[str, Any]:
    """One plain web request for the read-back. Never raises."""
    started = time.monotonic()
    try:
        # A front door such as Convert & Flow's refuses the name of Python itself (403, error code 1010).
        with urllib.request.urlopen(urllib.request.Request(url, headers={
                "User-Agent": f"{website.AGENT}/1.0 (plain HTTPS request; no browser)"}), timeout=timeout) as answer:
            body = answer.read().decode("utf-8", "replace")
            return {"ok": True, "status": int(answer.status), "seconds": time.monotonic() - started,
                    "body": body, "error": None, "address": url}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": int(exc.code), "seconds": time.monotonic() - started,
                "body": "", "error": f"HTTP {exc.code}", "address": url, "bot_check": website.bot_check(exc.headers)}
    except Exception as exc:  # a load failure is an observation, not a crash
        return {"ok": False, "status": None, "seconds": time.monotonic() - started,
                "body": "", "error": type(exc).__name__, "address": url}


class Finish:
    """Finish, promote and verify (the `finish` module, F45)."""

    module = MODULE
    ACTIONS = ACTIONS

    def __init__(self, store: Any, host: Any, now: Any = None, *, authority: Any = None, history: Any = None,
                 skill06: Any = None, recovery: Any = None, learning_ledger: Any = None,
                 http_get: Optional[Any] = None, fetch: Optional[Any] = None) -> None:
        self.store, self.host = store, host
        self.now = now if now is not None else (lambda: datetime.now(timezone.utc))
        self.authority, self.history, self.skill06 = authority, history, skill06
        self.recovery, self.learning_ledger = recovery, learning_ledger
        self.http_get = fetch or http_get or _http_get  # fetch: the host's, from the composition root (F60)

    # ---- time ---------------------------------------------------------------------------------------
    def _now(self) -> datetime:
        moment = self.now() if callable(self.now) else self.now
        if not isinstance(moment, datetime) or moment.tzinfo is None:
            raise Refusal("now must give a time that names its zone")
        return moment.astimezone(timezone.utc)

    def _at(self) -> str:
        return records.time_text(self._now())

    # ---- the one door for commands ------------------------------------------------------------------
    def handle(self, command: Dict[str, Any]) -> Dict[str, Any]:
        command = records.check("command", command)
        action = command["action"]
        if action not in INPUT_SCHEMAS:
            return records.result_for(command, "refused", "This is not something this part can do.", self._at(),
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        broken = validate.problems(command["inputs"], INPUT_SCHEMAS[action], "actions.json", "inputs")
        if broken:
            raise records.ContractError("command", broken)
        try:
            if action == ACTION_END:
                return self._end(command)
            if action == ACTION_OPERATOR:
                return self._operator_required(command)
            return self._promote(command)
        except records.ContractError:
            raise
        except _Refuse as exc:
            return records.result_for(command, "refused", _line(exc.message), self._at(),
                                      failure_code=_valid_code(exc.code, "invalid_input"), retry=exc.retry,
                                      recovery_action=_line(exc.recovery or "Correct the request and send it again."),
                                      details=exc.details or {}, prior_version=exc.prior_version,
                                      observed_version=exc.observed_version)
        except NotAuthorized as exc:
            return records.result_for(command, "refused", _line(str(exc)), self._at(),
                                      failure_code="not_authorized", retry="after_owner",
                                      recovery_action="Ask with approval.ask: kind traffic_routing, action split.finish, this test at its present revision, and in the plan "
                                                      "which version is kept. Then send this again.")
        except Refusal as exc:
            code = _valid_code(getattr(exc, "code", "invalid_input"), "invalid_input")
            return records.result_for(command, "refused", _line(str(exc)), self._at(), failure_code=code,
                                      recovery_action=_line(str(exc)))

    def register_with(self, dispatcher: Any) -> None:
        """Register the three actions with F09's dispatcher (frozen `actions.json` is never edited)."""
        for action, schema in INPUT_SCHEMAS.items():
            dispatcher.register(action, schema, self.handle, no_model=False)

    # ---- shared reads -------------------------------------------------------------------------------
    def _experiment(self, command: Dict[str, Any], experiment_id: str) -> Dict[str, Any]:
        target = command["target"]
        if target.get("kind") != "experiment" or target.get("id") != experiment_id:
            raise _Refuse("invalid_input", "The command's target must be the experiment it names.",
                          recovery="Name the experiment as the target.")
        experiment = self.store.get(_named(command["client_id"]), "experiment", experiment_id)
        if experiment is None:
            raise _Refuse("missing_prerequisite", "This test is not known for this campaign.",
                          retry="after_fresh_diff", recovery="Register the test for this campaign first.")
        experiment = records.check("experiment", experiment)
        for field in records.SCOPE:
            if experiment[field] != command[field]:
                raise _Refuse("invalid_input", "The test belongs to another client, location or campaign.",
                              recovery="Finish a test of this campaign only.")
        return experiment

    def _page_revision(self, client_id: str, run_id: str, record_id: str,
                       *, revision: Optional[int] = None) -> Optional[Dict[str, Any]]:
        if self.history is not None:
            return self.history.page_revision(client_id, run_id, record_id, revision=revision)
        return self.store.get(client_id, "page_revision", record_id, revision=revision)

    def _split_run(self, client_id: str, run_id: str, experiment_id: str) -> Optional[Dict[str, Any]]:
        found = self.store.get(client_id, KIND_SPLIT_RUN, f"{run_id}:{experiment_id}")
        return found if isinstance(found, dict) else None

    def _page_ids(self, client_id: str, run_id: str, experiment: Dict[str, Any]) -> Dict[str, Optional[str]]:
        ids: Dict[str, Optional[str]] = {"A": None, "B": None}
        split_run = self._split_run(client_id, run_id, experiment["experiment_id"])
        body = split_run.get("body") if isinstance(split_run, dict) else None
        if isinstance(body, dict) and isinstance(body.get("page_ids"), dict):
            for version in ("A", "B"):
                value = body["page_ids"].get(version)
                if isinstance(value, str) and ID.fullmatch(value):
                    ids[version] = value
        destination_id = (experiment.get("route") or {}).get("destination_id")
        destination = self.store.get(client_id, "destination", destination_id) if isinstance(destination_id, str) else None
        if isinstance(destination, dict):
            page = next((item for item in destination.get("pages", [])
                         if item.get("page_key") == experiment["route"]["page_key"]), None)
            if isinstance(page, dict):
                for slot in page.get("versions") or []:
                    version, value = slot.get("version"), slot.get("page_id")
                    if version in ids and isinstance(value, str) and ID.fullmatch(value) and ids[version] is None:
                        ids[version] = value
        return ids

    # ---- by-hand instructions -----------------------------------------------------------------------
    def _by_hand_steps(self, experiment: Dict[str, Any], keep: str,
                       page_ids: Dict[str, Optional[str]]) -> List[str]:
        page_key = experiment["route"]["page_key"]
        kept = page_ids.get(keep)
        kept_text = f" ({kept})" if kept else ""
        steps = [
            f"Open Convert & Flow, open Funnels, and open the funnel that holds page {page_key}.",
            f"Open the split step for page {page_key} and open its overview.",
            f"The control that ends the split test is 'Declare this as Winner'. Hold the pointer on version {keep}'s picture "
            f"(the {'CONTROL' if keep == 'A' else 'VARIATION'} card) and press it there.",
            f"Convert & Flow asks once more and calls it deleting. If you press OK, version {'B' if keep == 'A' else 'A'}'s page leaves this step at once. Press Cancel to keep both.",
            "After OK that page stands under 'Archived pages' on the step with a Restore button; nobody has tried that button, so do not count on it.",
            "Use only the end-split and keep-version controls: never set the share to 99/1 and never reset the percentages during the test.",
            f"Reload the split step and check that its Edit page id is version {keep}'s page id{kept_text}.",
            "Send the result and today's date to the agent so it can read the page back, verify it and promote the winner.",
        ]
        return [_line(step) for step in steps]

    def _waiting_operator_required(self, command: Dict[str, Any], experiment: Dict[str, Any], keep: str,
                                   page_ids: Dict[str, Optional[str]], *, by_hand: Optional[List[str]] = None,
                                   reason: Optional[str] = None, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        page_key = experiment["route"]["page_key"]
        steps = [_line(item) for item in (by_hand or []) if isinstance(item, str) and item.strip()][:12]
        if not steps:
            steps = self._by_hand_steps(experiment, keep, page_ids)
        details: Dict[str, Any] = {
            "path": PATH_OPERATOR_REQUIRED, "experiment_id": experiment["experiment_id"], "page_key": page_key,
            "keep": keep, "steps": steps, "by_hand": steps, "traffic_changed": False,
        }
        if reason:
            details["reason"] = _line(reason)
        if extra:
            details.update(extra)
        text = reason or f"Stopping the split and keeping version {keep} needs the by-hand step until Skill 6's split_finish capture is approved and proven."
        return records.result_for(
            command, "waiting_on_owner", _line(text), self._at(), retry="after_owner",
            recovery_action=_line(f"Follow the exact by-hand steps for page {page_key}, then send the result with today's date."),
            details=details)

    # ---- typed path: finish.end (cohort cutoff only) ------------------------------------------------
    def _end(self, command: Dict[str, Any]) -> Dict[str, Any]:
        args = command["inputs"]
        experiment_id, cutoff = args["experiment_id"], args["cohort_cutoff"]
        experiment = self._experiment(command, experiment_id)
        client_id, run_id = command["client_id"], command["run_id"]
        record_id = f"{run_id}:{experiment_id}"

        existing = self.store.get(client_id, KIND_COHORT, record_id)
        if existing is not None:
            frozen = existing["body"].get("cohort_cutoff")
            if frozen == cutoff:
                return records.result_for(
                    command, "done", _line(f"The analysis cohort for test {experiment_id} is already frozen at {cutoff}; public traffic was untouched."),
                    self._at(), details={"path": PATH_END, "experiment_id": experiment_id, "page_key": experiment["route"]["page_key"],
                                         "cohort_cutoff": cutoff, "experiment_state": experiment["state"],
                                         "traffic_changed": False, "already": True},
                    object_refs=[{"kind": "experiment", "id": experiment_id, "revision": experiment["revision"]}],
                    prior_version=experiment["revision"], observed_version=experiment["revision"])
            raise _Refuse("conflict", f"The analysis cohort is already frozen at {frozen}; a mid-test cutoff reset is refused.",
                          retry="after_fresh_diff", recovery="Keep the frozen cohort cutoff; use it for the decision.")

        state = experiment["state"]
        if state not in ("collecting", "holding", "closed_to_analysis", "awaiting_outcome_maturity", "awaiting_decision"):
            if state == "planned":
                message = "The test has not started yet, so there is no analysis cohort to cut off."
            elif state in ("verified", "restored"):
                message = "The test is already finished; its cohort cutoff is already recorded."
            else:
                message = f"The test cannot be cut off from the state {state}."
            raise _Refuse("conflict", message, retry="after_fresh_diff", recovery="Read the test's present state before cutting off its cohort.")

        cutoff_time, now = _parse_time(cutoff), self._now()
        if cutoff_time > now:
            raise _Refuse("invalid_input", "The cohort cutoff cannot be in the future.",
                          recovery="Give a cohort cutoff at or before the present time.")
        split_run = self._split_run(client_id, run_id, experiment_id)
        started_at = ((split_run or {}).get("body") or {}).get("started_at") if isinstance(split_run, dict) else None
        if _is_time(started_at) and cutoff_time < _parse_time(started_at):
            raise _Refuse("invalid_input", f"The cohort cutoff is before the test started at {started_at}.",
                          recovery="Give a cohort cutoff from the test's start onward.")

        updated = copy.deepcopy(experiment)
        updated.update(revision=experiment["revision"] + 1, state="closed_to_analysis")
        updated = records.check("experiment", updated)
        cohort = records.new(
            "stored_record", **{key: command[key] for key in records.SCOPE}, kind=KIND_COHORT,
            record_id=record_id, revision=1,
            body={"experiment_id": experiment_id, "page_key": experiment["route"]["page_key"],
                  "cohort_cutoff": cutoff, "frozen_at": self._at(), "source": "schedule",
                  "traffic_unchanged": True, "public_traffic": "unchanged"})
        try:
            with self.store.transaction(client_id):
                self.store.put("experiment", updated)
                self.store.put(KIND_COHORT, cohort)
        except StaleRevision as exc:
            raise _Refuse("stale_revision", str(exc) or "The test changed while its cohort was being cut off.",
                          retry="after_fresh_diff", recovery="Read the test's present revision first.") from None
        except Conflict as exc:
            raise _Refuse("conflict", str(exc) or "The cohort cutoff was recorded by another request.",
                          retry="after_fresh_diff", recovery="Read the test's cohort cutoff first.") from None
        return records.result_for(
            command, "done",
            _line(f"Froze the analysis cohort for test {experiment_id} at {cutoff}; the split and public traffic are untouched."),
            self._at(),
            details={"path": PATH_END, "experiment_id": experiment_id, "page_key": experiment["route"]["page_key"],
                     "cohort_cutoff": cutoff, "experiment_state": "closed_to_analysis", "traffic_changed": False,
                     "already": False},
            object_refs=[{"kind": "experiment", "id": experiment_id, "revision": updated["revision"]}],
            prior_version=experiment["revision"], observed_version=updated["revision"])

    # ---- typed path: finish.operator_required -------------------------------------------------------
    def _operator_required(self, command: Dict[str, Any]) -> Dict[str, Any]:
        args = command["inputs"]
        experiment = self._experiment(command, args["experiment_id"])
        page_ids = self._page_ids(command["client_id"], command["run_id"], experiment)
        return self._waiting_operator_required(command, experiment, args["keep"], page_ids)

    # ---- decision and method proof reads ------------------------------------------------------------
    def _load_decision(self, command: Dict[str, Any], experiment: Dict[str, Any], decision_id: str) -> Dict[str, Any]:
        client_id = command["client_id"]
        decision = self.store.get(client_id, "decision", decision_id)
        if decision is None and isinstance(experiment.get("decision"), dict) \
                and experiment["decision"].get("decision_id") == decision_id:
            decision = experiment["decision"]
        if decision is None:
            raise _Refuse("missing_prerequisite", f"The decision {decision_id} is not stored for this test.",
                          retry="after_fresh_diff", recovery="Calculate and store the test's decision before finishing it.")
        try:
            decision = records.check("decision", decision)
        except records.ContractError as exc:
            raise _Refuse("invalid_input", f"The stored decision is not valid: {exc}",
                          recovery="Recalculate the decision in F44's frozen shape.") from None
        expected = {"client_id": command["client_id"], "workspace_id": command["workspace_id"],
                    "location_id": command["location_id"], "run_id": command["run_id"],
                    "experiment_id": experiment["experiment_id"], "page_key": experiment["route"]["page_key"],
                    "idea": experiment["version_b"]["idea"], "page_kind": experiment["page_kind"],
                    "visitor_temperature": experiment["visitor_temperature"]}
        wrong = [field for field, value in expected.items() if decision.get(field) != value]
        if wrong:
            raise _Refuse("invalid_input", "The decision is not this test's decision (" + ", ".join(wrong) + " differ).",
                          recovery="Use the decision F44 calculated for this test.")
        return decision

    def _expected_keep(self, decision: Dict[str, Any]) -> str:
        verdict = decision["verdict"]
        if verdict in ("wait", "repair"):
            raise _Refuse("conflict", f"The test has no finished decision yet (verdict {verdict}); nothing was finished or promoted.",
                          retry="after_fresh_diff" if verdict == "wait" else "after_reconcile",
                          recovery="Wait for a finished decision or repair the data, then finish the test.")
        if verdict == "recommend_b":
            return "B"
        if verdict in ("keep_a", "inconclusive"):
            return "A"
        raise _Refuse("conflict", f"The decision verdict {verdict} cannot finish a test.",
                      recovery="Use a finished decision from F44.")

    def _auto_method_verified(self, client_id: str, run_id: str) -> bool:
        """True only with an independently verified stop-and-restore method recorded for this run."""
        now = self._at()
        for record in self.store.find(_named(client_id), KIND_METHOD_PROOF, run_id=run_id):
            body = record.get("body") if isinstance(record.get("body"), dict) else {}
            if not (body.get("verified") is True and body.get("proven_live") is True
                    and body.get("restore_verified") is True):
                continue
            expires = body.get("expires_at")
            if not (_is_time(expires) and expires > now):
                continue
            return True
        return False

    # ---- authority and Skill 6 child ----------------------------------------------------------------
    def _grant(self, command: Dict[str, Any], experiment: Dict[str, Any], keep: str) -> Dict[str, Any]:
        if self.authority is None:
            raise NotAuthorized("no authority is connected")
        return self.authority.check(*self._the_finish(command, experiment, keep))

    @staticmethod
    def _the_finish(command: Dict[str, Any], experiment: Dict[str, Any], keep: str) -> Any:
        """What the owner's yes to a finish is checked against: the split's own command, the kind and the test."""
        experiment_id = experiment["experiment_id"]
        split_command = records.check("command", {
            **{key: command[key] for key in records.SCOPE}, "schema_version": records.SCHEMA_VERSION,
            "command_id": command["command_id"], "request_key": command["request_key"],
            "source_channel": command["source_channel"], "principal": copy.deepcopy(command["principal"]),
            "binding_id": command["binding_id"], "action": "split.finish",
            "target": {"kind": "experiment", "id": experiment_id},
            "expected_revision": experiment["revision"],
            "inputs": {"experiment_id": experiment_id, "keep": keep},
            "approval_refs": list(command["approval_refs"]),
        })
        return split_command, "traffic_routing", {"kind": "experiment", "id": experiment_id, "revision": experiment["revision"]}

    def _child_command(self, command: Dict[str, Any], experiment: Dict[str, Any],
                       context: Dict[str, Any], capture: str) -> Dict[str, Any]:
        facts, missing = step_facts(self.store, command, experiment, context["destination"])
        if missing:
            raise _Refuse("missing_prerequisite", "This page's own funnel step is not fully known, so nothing was changed.",
                          retry="after_reconcile", recovery="Install version A through Skill 6 again; missing: " + ", ".join(missing) + ".")
        suffix = ":finish"
        child = {
            "schema_version": records.SCHEMA_VERSION,
            **{key: command[key] for key in records.SCOPE},
            "command_id": _with_suffix(command["command_id"], suffix),
            "request_key": _with_suffix(command["request_key"], suffix),
            "source_channel": command["source_channel"],
            "principal": copy.deepcopy(command["principal"]),
            "binding_id": command["binding_id"],
            "action": "convert_flow.split_step",
            "target": {"kind": "experiment", "id": experiment["experiment_id"]},
            "expected_revision": experiment["revision"],
            "inputs": {"operation": "funnels.split_finish", "operation_inputs": {
                **facts, "control_page_id": context["control_page_id"], "variant_page_id": context["variant_page_id"],
                "keep": context["keep"], "loser_stored_sha256": context["loser_sha256"], "capture_file": capture,
            }},
            "approval_refs": list(command["approval_refs"]),
        }
        return records.check("command", child)

    # ---- context: destination, revisions, reversible route, release ids -----------------------------
    def _context(self, command: Dict[str, Any], experiment: Dict[str, Any], args: Dict[str, Any],
                 keep: str) -> Dict[str, Any]:
        client_id, run_id = command["client_id"], command["run_id"]
        page_key = experiment["route"]["page_key"]
        destination_id = experiment["route"].get("destination_id")
        destination = self.store.get(client_id, "destination", destination_id) if isinstance(destination_id, str) else None
        if destination is None:
            raise _Refuse("missing_prerequisite", "The destination for this page is not known.",
                          retry="after_fresh_diff", recovery="Save the campaign's destination before finishing the test.")
        destination = records.check("destination", destination)
        for field in records.SCOPE:
            if destination[field] != command[field]:
                raise _Refuse("invalid_input", "The destination belongs to another client, location or campaign.",
                              recovery="Finish a page of this campaign only.")
        pages = [item for item in destination["pages"] if item.get("page_key") == page_key]
        if len(pages) != 1:
            raise _Refuse("missing_prerequisite", f"Page {page_key} is not in the campaign's destination.",
                          retry="after_fresh_diff", recovery="Save the page in the campaign's destination first.")
        page = pages[0]
        if page.get("state") != "published" or not page.get("address"):
            raise _Refuse("missing_prerequisite", f"Page {page_key} is not published at its own address, so it cannot be finished.",
                          retry="after_fresh_diff", recovery="Publish the page at its own Convert & Flow address before finishing the test.")
        versions = page.get("versions") or []
        slots = {slot.get("version"): slot for slot in versions}
        if len(versions) != 2 or set(slots) != {"A", "B"}:
            raise _Refuse("missing_prerequisite", f"Page {page_key} needs both stored versions A and B before a test can be finished.",
                          retry="after_fresh_diff", recovery="Keep both versions stored before finishing the test.")
        baseline_revision, challenger_revision = args["baseline_revision"], args["challenger_revision"]
        if (experiment["baseline"] != {"version": "A", "revision": baseline_revision}
                or experiment["challenger"] != {"version": "B", "revision": challenger_revision}):
            raise _Refuse("stale_revision",
                          f"The test names version A revision {experiment['baseline']['revision']} and version B revision "
                          f"{experiment['challenger']['revision']}; the request asks for revisions {baseline_revision} and "
                          f"{challenger_revision}.",
                          retry="after_fresh_diff", recovery="Read the test's baseline and challenger revisions, then finish those exact revisions.")
        if slots["A"].get("revision") != baseline_revision or slots["B"].get("revision") != challenger_revision:
            raise _Refuse("stale_revision",
                          f"The destination names version A revision {slots['A'].get('revision')} and version B revision "
                          f"{slots['B'].get('revision')}; finishing needs the exact tested revisions.",
                          retry="after_fresh_diff", recovery="Read the destination's versions and finish the revisions the test used.")

        baseline = self._page_revision(client_id, run_id, f"{run_id}:{page_key}:A", revision=baseline_revision)
        challenger = self._page_revision(client_id, run_id, f"{run_id}:{page_key}:B", revision=challenger_revision)
        for label, record, version, wanted in (("A", baseline, "A", baseline_revision), ("B", challenger, "B", challenger_revision)):
            if record is None or record.get("kind") != "page_revision" or record["body"].get("page_key") != page_key \
                    or record["body"].get("version") != version:
                raise _Refuse("missing_prerequisite",
                              f"Version {label} revision {wanted} is not stored for page {page_key}; both versions must stay stored so the other can be put back.",
                              retry="after_fresh_diff", recovery="Store both versions of the page before finishing the test.")
        baseline_body, challenger_body = copy.deepcopy(baseline["body"]), copy.deepcopy(challenger["body"])
        winner_body, loser_body = (challenger_body, baseline_body) if keep == "B" else (baseline_body, challenger_body)
        winner_version, loser_version = (keep, "A" if keep == "B" else "B")

        look_problem = self._look_problem(winner_body)
        if look_problem:
            raise _Refuse("missing_prerequisite", look_problem, retry="after_fresh_diff",
                          recovery="Have the look pass on the winning revision before promoting it.")

        try:
            winner_bytes = self.host.fetch_file(client_id, run_id, winner_body["html_file"])
        except (Refusal, OSError, KeyError):
            raise _Refuse("missing_prerequisite", "The winning revision's stored HTML file is missing, so it cannot be promoted.",
                          retry="after_reconcile", recovery="Restore the stored HTML file of the winning revision first.") from None
        try:
            loser_bytes = self.host.fetch_file(client_id, run_id, loser_body["html_file"])
        except (Refusal, OSError, KeyError):
            raise _Refuse("missing_prerequisite", "The other version's stored HTML file is missing, so it could not be put back first; nothing was changed.",
                          retry="after_reconcile", recovery="Restore the stored HTML file of the other version first.")
        try:
            winner_paste = self.host.fetch_file(client_id, run_id, winner_body["paste_ready_file"])
        except (Refusal, OSError, KeyError):
            winner_paste = winner_bytes
        loser_sha = hashlib.sha256(loser_bytes).hexdigest()

        split_run = self._split_run(client_id, run_id, experiment["experiment_id"])
        allocation_problem = self._split_allocation_problem(split_run)
        if allocation_problem:
            raise _Refuse("conflict", allocation_problem, retry="after_reconcile",
                          recovery="Repair the split share in Convert & Flow and read the split again; a 99/1 share or a changed percentage is not an ending.")

        page_ids = self._page_ids(client_id, run_id, experiment)
        control_page_id, variant_page_id = page_ids.get("A"), page_ids.get("B")
        if not control_page_id or not variant_page_id or control_page_id == variant_page_id:
            raise _Refuse("missing_prerequisite", "The split's two page ids are not known, so the winner cannot be confirmed.",
                          retry="after_reconcile", recovery="Read the split in Convert & Flow and reconcile both page ids first.")
        kept_page_id = control_page_id if keep == "A" else variant_page_id
        loser_page_id = variant_page_id if keep == "A" else control_page_id

        if self.recovery is None:
            raise _Refuse("unavailable", "Recovery (F46) is not connected, so the other version could not be put back first; nothing was changed.",
                          retry="after_owner", recovery="Connect F46 recovery before finishing a test.")
        frozen = getattr(self.recovery, "winner_decisions_frozen", None)
        if callable(frozen) and frozen(client_id, run_id, page_key):
            raise _Refuse("conflict", "Winner decisions on this page are frozen by an open alert; settle it before promoting.",
                          retry="after_reconcile", recovery="Recover the open alert on this page, then finish the test.")
        locked = getattr(self.recovery, "switches_locked", None)
        if callable(locked) and locked(client_id, run_id, page_key):
            raise _Refuse("conflict", "Further switches on this page are locked after a failed restore; read the live page and settle it first.",
                          retry="after_reconcile", recovery="Read the live page and settle the failed restore, then send page.unlock and finish the test.")

        if keep == "B":
            latest_a = self._page_revision(client_id, run_id, f"{run_id}:{page_key}:A")
            if latest_a is None:
                raise _Refuse("missing_prerequisite", "Version A has no stored revision to promote onto.",
                              retry="after_fresh_diff", recovery="Store version A before promoting the winner.")
            if latest_a["revision"] != baseline_revision:
                raise _Refuse("stale_revision",
                              f"Version A has revision {latest_a['revision']} stored, not the tested baseline revision {baseline_revision}.",
                              retry="after_fresh_diff", recovery="Read version A's present revision before promoting the winner.")
            new_a_revision = baseline_revision + 1
        else:
            new_a_revision = baseline_revision

        release_id = args["release_id"]
        existing_release = self.store.get(client_id, "release", release_id)
        if existing_release is not None:
            if existing_release.get("run_id") != run_id:
                raise _Refuse("invalid_input", f"The release id {release_id} belongs to another campaign.",
                              recovery="Use a release id of this campaign.")
            if existing_release.get("state") != "unknown":
                raise _Refuse("conflict", f"The release id {release_id} is already used by another release.",
                              retry="after_fresh_diff", recovery="Use the stored release, or a new release id once the live page is settled.")

        release_before = {"page": kept_page_id, "component": None, "form": baseline_body.get("form_id"),
                          "script": _scripts_text(baseline_body.get("scripts")),
                          "destination": baseline_body.get("destination_id")}
        release_after = {"page": kept_page_id, "component": None, "form": winner_body.get("form_id"),
                         "script": _scripts_text(winner_body.get("scripts")),
                         "destination": winner_body.get("destination_id")}

        return {
            "experiment_id": experiment["experiment_id"], "page_key": page_key, "keep": keep,
            "destination_id": destination_id, "destination": destination, "page_entry": page,
            "baseline_revision": baseline_revision, "challenger_revision": challenger_revision,
            "baseline": baseline_body, "challenger": challenger_body,
            "winner": winner_body, "loser": loser_body, "winner_version": winner_version,
            "loser_version": loser_version, "winner_bytes": winner_bytes, "winner_paste_bytes": winner_paste,
            "loser_bytes": loser_bytes, "loser_sha256": loser_sha,
            "control_page_id": control_page_id, "variant_page_id": variant_page_id,
            "kept_page_id": kept_page_id, "loser_page_id": loser_page_id,
            "address": page["address"], "new_a_revision": new_a_revision,
            "release_id": release_id, "decision_id": args["decision_id"],
            "release_existing": existing_release, "release_before": release_before, "release_after": release_after,
        }

    @staticmethod
    def _look_problem(body: Dict[str, Any]) -> Optional[str]:
        if body.get("needs_look"):
            return "The winning revision still needs the look; it cannot be promoted until the look passes."
        if body.get("design_system") == 2:
            look = body.get("look_receipt")
            lines: List[str] = []
            if isinstance(look, dict):
                lines = [str(item) for item in (look.get("failing_lines") or []) + (look.get("automatic_fails") or [])]
            if not isinstance(look, dict) or look.get("status") != "passed" or lines:
                return "The winning revision has no passing look receipt; it cannot be promoted."
        return None

    @staticmethod
    def _split_allocation_problem(split_run: Optional[Dict[str, Any]]) -> Optional[str]:
        if split_run is None:
            return None
        body = split_run.get("body") if isinstance(split_run.get("body"), dict) else {}
        share = body.get("share")
        share_wrong = share is not None and share not in ("50/50", "50-50", "even", [50, 50])
        if (body.get("allocation") != "even" or body.get("control_traffic") != 50
                or body.get("variant_traffic") != 50 or share_wrong):
            return "The stored split share is not the approved even 50/50 split; a 99/1 share or a changed percentage is refused as an ending."
        return None

    # ---- stored records helpers ---------------------------------------------------------------------
    def _put_finish(self, command: Dict[str, Any], previous: Optional[Dict[str, Any]],
                    body: Dict[str, Any]) -> Dict[str, Any]:
        record = records.new(
            "stored_record", **{key: command[key] for key in records.SCOPE}, kind=KIND_FINISH,
            record_id=f"{command['run_id']}:{body['experiment_id']}",
            revision=(previous["revision"] + 1) if previous is not None else 1,
            body=body)
        return self.store.put(KIND_FINISH, record)

    def _finish_body(self, command: Dict[str, Any], experiment: Dict[str, Any], context: Dict[str, Any],
                     state: str, **more: Any) -> Dict[str, Any]:
        body = {
            "experiment_id": experiment["experiment_id"], "page_key": context["page_key"],
            "keep": context["keep"], "decision_id": context["decision_id"], "release_id": context["release_id"],
            "baseline_revision": context["baseline_revision"], "challenger_revision": context["challenger_revision"],
            "control_page_id": context["control_page_id"], "variant_page_id": context["variant_page_id"],
            "kept_page_id": context["kept_page_id"], "loser_page_id": context["loser_page_id"],
            "loser_sha256": context["loser_sha256"], "state": state, "ledger_written": False,
            "next_idea": None, "started_at": self._at(),
        }
        body.update(more)
        return body

    def _release_record(self, command: Dict[str, Any], context: Dict[str, Any], state: str) -> Dict[str, Any]:
        existing = context.get("release_existing")
        revision = (existing["revision"] + 1) if existing is not None else 1
        return records.new(
            "release", **{key: command[key] for key in records.SCOPE}, release_id=context["release_id"],
            revision=revision, before=copy.deepcopy(context["release_before"]),
            after=copy.deepcopy(context["release_after"]), expected_version=context["baseline_revision"],
            observed_version=context["new_a_revision"], restore_ref=context["loser"]["html_file"], state=state)

    def _keep_evidence(self, command: Dict[str, Any], payload: Dict[str, Any], tag: str) -> Optional[str]:
        path = (f"tests/{_safe_name(payload.get('experiment_id', 'test'))}/"
                f"finish-{_safe_name(payload.get('release_id', 'release'))}-{tag}.json")
        try:
            return self.host.keep_file(command["client_id"], command["run_id"], path,
                                       records.canonical(payload).encode("utf-8"))
        except (Refusal, OSError, AttributeError):
            return None

    # ---- live read-back verification ----------------------------------------------------------------
    def _read(self, address: str) -> Dict[str, Any]:
        try:
            got = self.http_get(address)
        except Exception as exc:  # a read failure is an observation
            return {"ok": False, "status": None, "body": "", "error": type(exc).__name__, "address": address, "bot_check": False}
        if not isinstance(got, dict):
            return {"ok": False, "status": None, "body": "", "error": "bad reading", "address": address, "bot_check": False}
        return {"ok": bool(got.get("ok")), "status": got.get("status"), "body": got.get("body") or "",
                "error": got.get("error"), "address": got.get("address") or address, "bot_check": got.get("bot_check") is True}

    def _verify_readback(self, context: Dict[str, Any], winner_body: Dict[str, Any],
                         winner_code: bytes) -> Dict[str, Any]:
        read = self._read(context["address"])
        status = read.get("status")
        served = read.get("body") or ""
        problems: List[str] = []
        traffic = bool(read.get("ok")) and isinstance(status, int) and 200 <= status < 400
        if not traffic:
            detail = read.get("error") or (f"status {status}" if status is not None else "no answer")
            problems.append(f"The page did not answer at its own address ({detail}).")
        # The page holds the paste-ready code in the code blocks F25 cut it into, with the builder's own markup between them.
        try:
            parts = [block["code"] for block in blocks.plan_blocks(winner_code.decode("utf-8", "replace"), context["page_key"])["blocks"]]
        except Refusal:
            parts = []
        served_text = _squash(served)
        content = bool(parts) and all(_squash(part) in served_text for part in parts)
        if not content:
            problems.append("The page that answered does not carry the promoted revision's code.")
        form_id = winner_body.get("form_id")
        form_ok = form_id is None or str(form_id) in served
        if not form_ok:
            problems.append("The promoted revision's form is not on the page that answered.")
        scripts = [str(script) for script in (winner_body.get("scripts") or [])]
        missing = [script for script in scripts if script not in served]
        events_ok = not missing
        if missing:
            problems.append("The promoted revision's tracking script is not on the page that answered.")
        verified = traffic and content and form_ok and events_ok
        return {"verified": verified, "read_at": self._at(), "http_status": status, "address": context["address"],
                "checks": {"traffic": traffic, "content": content, "form": form_ok, "events": events_ok},
                "problems": problems, "bot_check": read["bot_check"]}

    def _look(self, command: Dict[str, Any], experiment: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        """The read-back of the kept page. Behind a bot check nobody can read it, so the owner looks; until then nothing is decided."""
        found = self._verify_readback(context, context["winner"], context["winner_paste_bytes"])
        if not found["bot_check"]:
            return found
        keep, page_key = context["keep"], context["page_key"]
        says = f"The split test on {page_key} is ended. " + seen_there(context["address"], page_key, keep)
        seen_at = said(self.authority, *self._the_finish(command, experiment, keep), says)
        if not seen_at:
            raise _Refuse("unavailable", f"The kept page's domain shows a bot check, so the engine cannot read it. Nothing is promoted until the owner has seen "
                          f"version {keep} there.", retry="after_owner", details={"plan": says, "kept": keep, "address": context["address"]},
                          recovery=ask_what_the_owner_saw("traffic_routing", "split.finish", "this test and revision").replace(
                              "send split.finish", "send finish.promote"))
        try:
            held = self.skill06 is not None and self.skill06.holds(command, page_key, keep, context["kept_page_id"])
        except Skill6CallError as exc:
            raise _Refuse(exc.failure_code, exc.message, retry=exc.retry, recovery=exc.recovery) from None
        if not held:
            raise _Refuse("conflict", f"The account does not hold version {keep}'s page in a funnel with a domain, so it cannot be what the owner saw.",
                          retry="after_reconcile", recovery="Read the split step in Convert & Flow and settle which page is kept, then finish again.")
        return {**found, "verified": True, "read_at": None, "seen_by_owner_at": seen_at, "problems": []}

    # ---- typed path: finish.promote ----------------------------------------------------------------
    def _promote(self, command: Dict[str, Any]) -> Dict[str, Any]:
        args = command["inputs"]
        experiment_id, keep = args["experiment_id"], args["keep"]
        client_id, run_id = command["client_id"], command["run_id"]
        experiment = self._experiment(command, experiment_id)
        finish_id = f"{run_id}:{experiment_id}"
        finish = self.store.get(client_id, KIND_FINISH, finish_id)
        identity = {key: args[key] for key in ("keep", "decision_id", "release_id",
                                               "baseline_revision", "challenger_revision")}
        if finish is not None:
            previous = finish["body"]
            changed = [key for key, value in identity.items() if previous.get(key) != value]
            if changed:
                raise _Refuse("conflict", "This test was already finished with another winner, release or decision.",
                              retry="after_fresh_diff",
                              recovery="Use the stored finish record, or restore the other version through F46 with a fresh yes.")
            if previous.get("state") == "verified":
                if previous.get("ledger_written"):
                    return self._promote_done(command, experiment, finish, already=True)
                return self._resume_ledger(command, experiment, finish, args["decision_id"])

        mode = args.get("mode", "ask_owner")
        page_ids = self._page_ids(client_id, run_id, experiment)
        if mode == "auto" and not self._auto_method_verified(client_id, run_id):
            return self._waiting_operator_required(
                command, experiment, keep, page_ids,
                reason="Auto mode is disabled until the stop-and-keep operation and its restore are independently verified; use the operator-required by-hand path.",
                extra={"auto_disabled": True, "mode": "auto"})

        if self.learning_ledger is None:
            raise _Refuse("unavailable",
                          "The client's learning ledger is not connected, so the result could not be written once; nothing was changed.",
                          retry="after_owner", recovery="Connect the client's own learning ledger (D15) before finishing the test.")

        state = experiment["state"]
        if state == "collecting":
            raise _Refuse("missing_prerequisite",
                          "The analysis cohort is not frozen yet; the cohort cutoff is separate from public traffic and is set first.",
                          retry="after_fresh_diff", recovery="Run finish.end for this test first, then promote once the decision is finished.")
        if state == "planned":
            raise _Refuse("conflict", "The test has not started yet.", retry="after_fresh_diff",
                          recovery="Start the test before finishing it.")
        if state in ("verified", "restored"):
            raise _Refuse("conflict", "The test is already finished.", retry="after_fresh_diff",
                          recovery="Read the test's finish record and decision.")
        # an unresolved test is settled by the owner ending it by hand: that path reads the live page back before anything is promoted
        if state == "unresolved" and not args.get("operator_confirmed"):
            raise _Refuse("conflict", "The test is unresolved from an earlier finish; read the live page and settle it first.",
                          retry="after_reconcile", recovery="Have the split ended by hand in Convert & Flow, then send finish.promote again with "
                                                            "operator_confirmed and a fresh yes; the live page is read back then.")
        if state not in ("closed_to_analysis", "awaiting_outcome_maturity", "awaiting_decision", "unresolved"):
            raise _Refuse("conflict", f"The test cannot be finished from the state {state}.",
                          retry="after_fresh_diff", recovery="Read the test's present state first.")

        cohort = self.store.get(client_id, KIND_COHORT, finish_id)
        if cohort is None:
            raise _Refuse("missing_prerequisite",
                          "The analysis cohort is not frozen yet; the cohort cutoff is separate from public traffic and is set first.",
                          retry="after_fresh_diff", recovery="Run finish.end for this test first.")

        self._grant(command, experiment, keep)

        decision = self._load_decision(command, experiment, args["decision_id"])
        expected_keep = self._expected_keep(decision)
        if keep != expected_keep:
            raise _Refuse("invalid_input",
                          f"The decision says to keep version {expected_keep} ({decision['verdict']}), not version {keep}.",
                          recovery=f"Finish the test with keep {expected_keep}.")

        context = self._context(command, experiment, args, keep)

        # An answer that never came is reconciled by reading the live page before anything is sent again.
        if finish is not None and finish["body"].get("state") in ("stopping", "unknown"):
            verification = self._look(command, experiment, context)
            if not verification["verified"]:
                raise _Refuse("conflict",
                              "The earlier finish outcome is still unknown and the live page does not show the kept version yet; nothing was sent again.",
                              retry="after_reconcile",
                              recovery="Read the live page and the split step in Convert & Flow, settle what happened, then finish again.")
            payload = {"kind": "finish_evidence", "experiment_id": experiment_id, "page_key": context["page_key"],
                       "keep": keep, "release_id": args["release_id"], "reconciled": True,
                       "reconciliation": verification, "at": self._at()}
            kept = self._keep_evidence(command, payload, "reconciled")
            if kept is None:
                raise _Refuse("check_failed", "The live page reconciled the earlier finish, but its evidence could not be kept.",
                              retry="after_reconcile", recovery="Keep the finish evidence under the run folder before promoting.")
            return self._apply_promotion(command, experiment, context, decision, finish,
                                         read_back_at=verification["read_at"], seen_by_owner_at=verification.get("seen_by_owner_at"),
                                         evidence_kept=kept)

        if args.get("operator_confirmed"):
            verification = self._look(command, experiment, context)
            payload = {"kind": "finish_evidence", "experiment_id": experiment_id, "page_key": context["page_key"],
                       "keep": keep, "release_id": args["release_id"], "operator_confirmed": True,
                       "verification": verification, "at": self._at()}
            if not verification["verified"]:
                return self._unresolved_outcome(
                    command, experiment, context, finish, decision, verification["problems"],
                    "The by-hand finish did not read back as the kept version; nothing was promoted.",
                    "Check the by-hand step in Convert & Flow, verify the kept page, then finish again.", payload=payload)
            kept = self._keep_evidence(command, payload, "verified")
            if kept is None:
                return self._unresolved_outcome(
                    command, experiment, context, finish, decision,
                    ["The finish evidence could not be kept under the run folder."],
                    "The by-hand read-back passed but its evidence could not be kept; nothing was promoted.",
                    "Keep the finish evidence under the run folder, then finish again.", payload=payload)
            return self._apply_promotion(command, experiment, context, decision, finish,
                                         read_back_at=verification["read_at"], seen_by_owner_at=verification.get("seen_by_owner_at"),
                                         evidence_kept=kept,
                                         via_operator=True)

        if self.skill06 is None:
            return self._waiting_operator_required(
                command, experiment, keep, page_ids,
                reason="Skill 6's adapter is not connected, so the split cannot be stopped here; follow the by-hand steps.")

        capture = capture_file(self.host, client_id, run_id, experiment_id)
        if capture is None:
            return self._waiting_operator_required(command, experiment, keep, page_ids)
        child = self._child_command(command, experiment, context, capture)
        stopping = self._put_finish(command, finish, self._finish_body(command, experiment, context, "stopping"))
        try:
            answer = self.skill06.handle(child)
        except Refusal as exc:
            answer = records.result_for(child, "refused", _line(str(exc)), self._at(),
                                        failure_code=_valid_code(getattr(exc, "code", "invalid_input"), "invalid_input"),
                                        recovery_action="Read what Skill 6 recorded and reconcile before trying again.")
        answer = records.check("result", answer)
        answer_state = answer["state"]

        if answer_state == "unknown":
            payload = {"kind": "finish_evidence", "experiment_id": experiment_id, "page_key": context["page_key"],
                       "keep": keep, "release_id": args["release_id"], "child_state": "unknown",
                       "child_message": answer["message"], "at": self._at()}
            kept = self._keep_evidence(command, payload, "unknown")
            return self._store_unknown(command, experiment, context, stopping, payload, kept)

        if answer_state == "done":
            details = answer.get("details") if isinstance(answer.get("details"), dict) else {}
            by_hand = [item for item in (details.get("by_hand") or []) if isinstance(item, str) and item.strip()]
            if by_hand:
                body = self._finish_body(command, experiment, context, "operator_required",
                                         steps=[_line(item) for item in by_hand[:12]])
                self._put_finish(command, stopping, body)
                return self._waiting_operator_required(command, experiment, keep, page_ids, by_hand=by_hand)
            objects = details.get("objects")
            confirmed = isinstance(objects, list) and any(
                isinstance(row, dict) and row.get("kind") == "page" and row.get("id") == context["kept_page_id"]
                for row in objects)
            if not confirmed:
                problems = [f"Skill 6 did not confirm the kept page id {context['kept_page_id']} after stopping the split."]
                payload = {"kind": "finish_evidence", "experiment_id": experiment_id, "page_key": context["page_key"],
                           "keep": keep, "release_id": args["release_id"], "child_state": "unconfirmed_kept_page",
                           "child_message": answer["message"], "at": self._at()}
                return self._unresolved_outcome(
                    command, experiment, context, stopping, decision, problems,
                    "Skill 6 did not confirm the kept page id, so the winner was not promoted.",
                    "Read the split step in Convert & Flow and reconcile the kept page id before finishing again.",
                    payload=payload)
            verification = self._look(command, experiment, context)
            payload = {"kind": "finish_evidence", "experiment_id": experiment_id, "page_key": context["page_key"],
                       "keep": keep, "release_id": args["release_id"], "child_state": "done",
                       "verification": verification, "at": self._at()}
            if not verification["verified"]:
                return self._unresolved_outcome(
                    command, experiment, context, stopping, decision, verification["problems"],
                    "The split was stopped but the kept page did not read back correctly; the winner was not promoted.",
                    "Read the live page and settle the winner; restore the last working version through F46 with a fresh publish yes before anything else.",
                    payload=payload)
            kept = self._keep_evidence(command, payload, "verified")
            if kept is None:
                return self._unresolved_outcome(
                    command, experiment, context, stopping, decision,
                    ["The finish evidence could not be kept under the run folder."],
                    "The read-back passed but its evidence could not be kept; the winner was not promoted.",
                    "Keep the finish evidence under the run folder, then finish again.", payload=payload)
            return self._apply_promotion(command, experiment, context, decision, stopping,
                                         read_back_at=verification["read_at"], seen_by_owner_at=verification.get("seen_by_owner_at"),
                                         evidence_kept=kept)

        # refused, failed or any other non-final state: nothing is promoted, and the failure is named.
        fallback_state = "refused" if answer_state == "refused" else "failed"
        code = _valid_code(answer.get("failure_code"),
                           "invalid_input" if fallback_state == "refused" else "provider_refused")
        retry = answer.get("retry") if answer.get("retry") in RETRIES else "after_reconcile"
        recovery = answer.get("recovery_action") or "Read what Skill 6 recorded, fix the reason it gave and try again."
        details = answer.get("details") if isinstance(answer.get("details"), dict) else {}
        body = self._finish_body(command, experiment, context, "failed", child_state=answer_state,
                                 child_message=answer["message"], failure_code=code)
        self._put_finish(command, stopping, body)
        return records.result_for(
            command, fallback_state,
            _line(f"Stopping the split and keeping version {keep} did not finish: {answer['message']}"),
            self._at(), failure_code=code, retry=retry, recovery_action=_line(recovery),
            details={"path": PATH_PROMOTE, "experiment_id": experiment_id, "page_key": context["page_key"],
                     "kept": keep, "release_id": args["release_id"], "state": "failed",
                     "child_state": answer_state,
                     "by_hand": details.get("by_hand") if isinstance(details.get("by_hand"), list) else []},
            observed_version=experiment["revision"])

    # ---- stored outcomes ----------------------------------------------------------------------------
    def _store_unknown(self, command: Dict[str, Any], experiment: Dict[str, Any], context: Dict[str, Any],
                       previous_finish: Dict[str, Any], payload: Dict[str, Any],
                       kept: Optional[str]) -> Dict[str, Any]:
        release = self._release_record(command, context, "unknown")
        body = self._finish_body(command, experiment, context, "unknown", child_state="unknown", evidence=kept)
        finish_record = records.new(
            "stored_record", **{key: command[key] for key in records.SCOPE}, kind=KIND_FINISH,
            record_id=f"{command['run_id']}:{body['experiment_id']}",
            revision=previous_finish["revision"] + 1, body=body)
        try:
            with self.store.transaction(command["client_id"]):
                self.store.put("release", release)
                self.store.put(KIND_FINISH, finish_record)
        except Refusal as exc:
            raise _Refuse(_valid_code(getattr(exc, "code", "conflict"), "conflict"),
                          str(exc) or "The unknown outcome could not be recorded.",
                          retry="after_reconcile", recovery="Read the live page and settle what happened.") from None
        return records.result_for(
            command, "unknown",
            _line("Skill 6's split finish was sent and no answer came back; read the live page and reconcile before trying again."),
            self._at(), retry="after_reconcile", failure_code="unknown_outcome",
            recovery_action="Read the live page and the split step in Convert & Flow and settle what happened; the request is not sent again until then.",
            evidence=kept,
            details={"path": PATH_PROMOTE, "experiment_id": experiment["experiment_id"], "kept": context["keep"],
                     "release_id": context["release_id"], "state": "unknown", "child_state": "unknown",
                     "ledger_written": False},
            observed_version=experiment["revision"])

    def _unresolved_outcome(self, command: Dict[str, Any], experiment: Dict[str, Any], context: Dict[str, Any],
                            previous_finish: Optional[Dict[str, Any]], decision: Dict[str, Any],
                            problems: List[str], message: str, recovery: str, *,
                            payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        client_id, run_id = command["client_id"], command["run_id"]
        evidence_payload = dict(payload or {"kind": "finish_evidence"})
        evidence_payload.update(experiment_id=experiment["experiment_id"], page_key=context["page_key"],
                                keep=context["keep"], release_id=context["release_id"],
                                problems=list(problems), at=self._at())
        kept_evidence = self._keep_evidence(command, evidence_payload, "failed")
        evidence_payload["evidence"] = kept_evidence
        release = self._release_record(command, context, "unknown")
        updated_exp = copy.deepcopy(experiment)
        updated_exp.update(revision=experiment["revision"] + 1, state="unresolved", recovery_status="unresolved",
                           decision=copy.deepcopy(decision))
        updated_exp = records.check("experiment", updated_exp)
        if previous_finish is not None:
            finish_body = {**previous_finish["body"], "state": "failed", "verified": False,
                           "ledger_written": False, "next_idea": None, "problems": list(problems),
                           "read_back_at": self._at(), "evidence": kept_evidence}
            finish_revision = previous_finish["revision"] + 1
        else:
            finish_body = self._finish_body(command, experiment, context, "failed", verified=False,
                                            problems=list(problems), read_back_at=self._at(),
                                            evidence=kept_evidence)
            finish_revision = 1
        finish_record = records.new("stored_record", **{key: command[key] for key in records.SCOPE},
                                    kind=KIND_FINISH, record_id=f"{run_id}:{experiment['experiment_id']}",
                                    revision=finish_revision, body=finish_body)
        try:
            with self.store.transaction(client_id):
                self.store.put("release", release)
                self.store.put("experiment", updated_exp)
                self.store.put(KIND_FINISH, finish_record)
        except Refusal as exc:
            raise _Refuse(_valid_code(getattr(exc, "code", "conflict"), "conflict"),
                          str(exc) or "The unresolved finish could not be recorded.",
                          retry="after_reconcile", recovery="Read the live page and settle what happened.") from None
        text = _line(f"Finishing test {experiment['experiment_id']} did not verify: {'; '.join(problems[:2]) or message} "
                     "The live page is unresolved; no further switch is made until it is read and settled.")
        try:
            answer = self.host.message_owner(
                client_id, text,
                message_key=f"finish-unresolved:{run_id}:{experiment['experiment_id']}:{context['release_id']}")
            records.check_shape("owner_message", answer)
        except Refusal:
            pass  # the stored evidence and unresolved state stand; the messenger never hides them
        return records.result_for(
            command, "failed", _line(message), self._at(), failure_code="check_failed", retry="after_reconcile",
            recovery_action=_line(recovery), evidence=kept_evidence,
            details={"path": PATH_PROMOTE, "experiment_id": experiment["experiment_id"], "kept": context["keep"],
                     "release_id": context["release_id"], "state": "unresolved", "problems": list(problems)},
            observed_version=updated_exp["revision"])

    # ---- the promotion itself -----------------------------------------------------------------------
    def _apply_promotion(self, command: Dict[str, Any], experiment: Dict[str, Any], context: Dict[str, Any],
                         decision: Dict[str, Any], previous_finish: Optional[Dict[str, Any]], *,
                         read_back_at: Optional[str], evidence_kept: Optional[str], seen_by_owner_at: Optional[str] = None,
                         via_operator: bool = False) -> Dict[str, Any]:
        client_id, run_id = command["client_id"], command["run_id"]
        keep, page_key, new_rev = context["keep"], context["page_key"], context["new_a_revision"]
        scope = {key: command[key] for key in records.SCOPE}
        new_a_record = None
        if keep == "B":
            try:
                html_path = self.host.keep_file(client_id, run_id, f"{page_key}/A/r{new_rev}.html", context["winner_bytes"])
                paste_path = self.host.keep_file(client_id, run_id, f"{page_key}/A/r{new_rev}-paste.html",
                                                 context["winner_paste_bytes"])
            except (Refusal, OSError) as exc:
                return self._unresolved_outcome(
                    command, experiment, context, previous_finish, decision,
                    [f"The winning revision's files could not be stored for the new Version A: {exc}"],
                    "The kept page was not promoted because its new Version A files could not be stored.",
                    "Keep the run folder writable, read the live page, settle the winner, then finish again.")
            new_body = copy.deepcopy(context["winner"])
            new_body.update(version="A", html_file=html_path, paste_ready_file=paste_path, version_b=None,
                            undo_point=context["baseline_revision"], needs_look=False,
                            look_receipt=copy.deepcopy(context["winner"].get("look_receipt")))
            new_body = records.check_shape("page_revision", new_body)
            new_a_record = records.new("stored_record", **scope, kind="page_revision",
                                       record_id=f"{run_id}:{page_key}:A", revision=new_rev, body=new_body)

        destination = copy.deepcopy(context["destination"])
        destination["revision"] = context["destination"]["revision"] + 1
        page = next(item for item in destination["pages"] if item.get("page_key") == page_key)
        page["versions"] = [{"version": "A", "revision": new_rev, "page_id": context["kept_page_id"]}]
        destination = records.check("destination", destination)

        updated_exp = copy.deepcopy(experiment)
        updated_exp.update(revision=experiment["revision"] + 1, state="verified", recovery_status="ready",
                           decision=copy.deepcopy(decision))
        updated_exp = records.check("experiment", updated_exp)

        release = self._release_record(command, context, "verified")
        if previous_finish is not None:
            finish_body = {**previous_finish["body"], "state": "verified", "verified": True,
                           "ledger_written": False, "next_idea": None, "new_a_revision": new_rev,
                           "read_back_at": read_back_at, "evidence": evidence_kept, "problems": [],
                           "operator_confirmed": bool(via_operator or previous_finish["body"].get("operator_confirmed"))}
            finish_revision = previous_finish["revision"] + 1
        else:
            finish_body = self._finish_body(command, experiment, context, "verified", ledger_written=False,
                                            next_idea=None, new_a_revision=new_rev, read_back_at=read_back_at,
                                            evidence=evidence_kept, problems=[], verified=True,
                                            operator_confirmed=bool(via_operator))
            finish_revision = 1
        if seen_by_owner_at:
            finish_body["seen_by_owner_at"] = seen_by_owner_at
        finish_record = records.new("stored_record", **scope, kind=KIND_FINISH,
                                    record_id=f"{run_id}:{context['experiment_id']}", revision=finish_revision,
                                    body=finish_body)

        try:
            with self.store.transaction(client_id):
                if new_a_record is not None:
                    self.store.put("page_revision", new_a_record)
                    write_note(self.store, command, new_a_record["record_id"], new_body, new_rev, self._at(),
                               "Version B won its test and became version A")
                self.store.put("destination", destination)
                self.store.put("experiment", updated_exp)
                self.store.put("release", release)
                stored_finish = self.store.put(KIND_FINISH, finish_record)
        except StaleRevision as exc:
            raise _Refuse("stale_revision", str(exc) or "The page or campaign changed while it was being promoted; nothing was promoted.",
                          retry="after_fresh_diff", recovery="Read the present records and finish again.") from None
        except Conflict as exc:
            raise _Refuse("conflict", str(exc) or "The promotion conflicted with a record written by another request.",
                          retry="after_fresh_diff", recovery="Read the present records and finish again.") from None

        try:
            self._ledger_add(decision)
        except (Refusal, OSError) as exc:
            return self._ledger_failure(command, updated_exp, stored_finish, decision, exc, evidence_kept)

        next_idea = self._next_idea(client_id, updated_exp)
        final_finish = self._put_finish(command, stored_finish,
                                        {**stored_finish["body"], "ledger_written": True, "next_idea": next_idea})
        return self._promote_done(command, updated_exp, final_finish, already=False,
                                  via_operator=bool(via_operator or finish_body.get("operator_confirmed")),
                                  prior_version=experiment["revision"])

    def _ledger_add(self, decision: Dict[str, Any]) -> bool:
        """Write the Decision to the client's own ledger once. True when added now, False when already there."""
        if self.learning_ledger is None:
            raise NotAvailable("the client's own learning ledger is not connected")
        # shortcut: a ledger without a readable `lines` list cannot be checked for an earlier line; the
        # finish record's ledger_written guards a normal repeat, so add a read when the real D15 ledger offers one.
        lines = getattr(self.learning_ledger, "lines", None)
        if isinstance(lines, list) and any(
                isinstance(item, dict) and item.get("decision_id") == decision["decision_id"]
                and item.get("client_id") == decision["client_id"] for item in lines):
            return False
        self.learning_ledger.add(decision)
        return True

    def _next_idea(self, client_id: str, experiment: Dict[str, Any]) -> Optional[str]:
        if self.learning_ledger is None:
            return None
        try:
            idea = self.learning_ledger.next_idea(client_id, experiment["page_kind"], experiment["visitor_temperature"])
        except (Refusal, OSError):
            return None
        return idea if isinstance(idea, str) and idea else None

    def _ledger_failure(self, command: Dict[str, Any], experiment: Dict[str, Any], finish_record: Dict[str, Any],
                        decision: Dict[str, Any], exc: Exception, evidence: Optional[str]) -> Dict[str, Any]:
        return records.result_for(
            command, "failed",
            _line(f"The page promotion is recorded, but the client's own learning ledger was not written: {exc}"),
            self._at(), failure_code="unavailable", retry="after_reconcile",
            recovery_action="Make the client's learning ledger available and run finish.promote again; the page promotion and release are already recorded.",
            details={"path": PATH_PROMOTE, "experiment_id": experiment["experiment_id"],
                     "kept": finish_record["body"].get("keep"), "release_id": finish_record["body"].get("release_id"),
                     "ledger_written": False, "next_idea": None},
            evidence=evidence, observed_version=experiment["revision"])

    def _resume_ledger(self, command: Dict[str, Any], experiment: Dict[str, Any], finish_record: Dict[str, Any],
                       decision_id: str) -> Dict[str, Any]:
        body = finish_record["body"]
        decision = self._load_decision(command, experiment, decision_id)
        expected_keep = self._expected_keep(decision)
        if body.get("keep") != expected_keep:
            raise _Refuse("conflict", "The stored finish names another winner than the decision.",
                          retry="after_fresh_diff", recovery="Read the stored finish record and the decision.")
        try:
            self._ledger_add(decision)
        except (Refusal, OSError) as exc:
            return self._ledger_failure(command, experiment, finish_record, decision, exc, body.get("evidence"))
        next_idea = self._next_idea(command["client_id"], experiment)
        updated = self._put_finish(command, finish_record, {**body, "ledger_written": True, "next_idea": next_idea})
        return self._promote_done(command, experiment, updated, already=False, prior_version=experiment["revision"])

    def _promote_done(self, command: Dict[str, Any], experiment: Dict[str, Any], finish_record: Dict[str, Any],
                      *, already: bool = False, via_operator: bool = False,
                      prior_version: Optional[int] = None) -> Dict[str, Any]:
        body = finish_record["body"]
        keep = body["keep"]
        release = self.store.get(command["client_id"], "release", body["release_id"])
        details: Dict[str, Any] = {
            "path": PATH_PROMOTE, "experiment_id": body["experiment_id"], "page_key": body["page_key"],
            "kept": keep, "winner_version": keep,
            "new_version_a": {"revision": body["new_a_revision"], "page_id": body["kept_page_id"]},
            "release_id": body["release_id"], "verified": True, "read_back_at": body.get("read_back_at"),
            "ledger_written": True, "next_idea": body.get("next_idea"),
            "next_test": {"idea": body.get("next_idea"), "started": False, "requires_owner_yes": True},
        }
        if via_operator or body.get("operator_confirmed"):
            details["operator_confirmed"] = True
            details["by_hand_verified"] = True
        read = "the page read back correctly"
        if body.get("seen_by_owner_at"):
            details["seen_by_owner_at"] = body["seen_by_owner_at"]
            read = "the owner saw the page at its address, which a bot check keeps the engine from reading"
        idea = body.get("next_idea")
        tail = (f", and the next idea offered is {idea}." if idea
                else ", and no untested idea is left in the learning ledger.")
        if already:
            message = (f"This test is already finished: version {keep} is the new Version A, the result is written once "
                       f"to the client's learning ledger, and no new test has started.")
        elif keep == "B":
            message = (f"Finished the test: version B became the new Version A, {read}, the result was written once "
                       "to the client's learning ledger" + tail)
        else:
            message = (f"Finished the test: version A stays as Version A, {read}, the result was written once "
                       "to the client's learning ledger" + tail)
        refs = [{"kind": "experiment", "id": body["experiment_id"], "revision": experiment["revision"]}]
        if isinstance(release, dict):
            refs.append({"kind": "release", "id": release["release_id"], "revision": release["revision"]})
        refs.append({"kind": "page", "id": f"{command['run_id']}:{body['page_key']}:A",
                     "revision": body["new_a_revision"]})
        return records.result_for(
            command, "done", _line(message), self._at(), details=details, object_refs=refs,
            prior_version=(experiment["revision"] if prior_version is None else prior_version),
            observed_version=experiment["revision"], evidence=body.get("evidence"))


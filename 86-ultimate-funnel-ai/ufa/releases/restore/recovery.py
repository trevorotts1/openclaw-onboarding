"""F46: Recovery and incident handling.

Two things live here, both behind the frozen `Recovery` interface and the `recovery` module:

* `page.restore`: put an earlier stored page revision back live through Skill 6 (F25), using the
  owner's publish yes checked again at the moment of action. The release being undone is first
  checked for ownership and scope (client, workspace, location, campaign, destination, page id and
  stored revision). Success is never taken from a command answer alone: the live page is read back
  with a plain web request, its served code, form and tracking scripts are compared with the stored
  revision, and the prior release identity is confirmed before the release is called restored.
  Failures leave evidence under the run's folder, lock further switches for the page and are
  escalated to the owner once.

* The checks: the four named alerts (page error spike, tracking stopped, slow page and a
  disconnected ad account or integration), each with one measure whose starting values are in
  `alerts.json`, fired once per episode and recorded open, acknowledged and recovered; and the
  30-minute check that reports a work order nobody started ("No one picked this up") once and, when
  the stage is repaired, sends one working event ("Fixed: <what>").

The checks are plain web requests and store reads. No browser, no model, no SQL.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ufa.adapters.skill06.guards import ask_what_the_owner_saw, seen_there
from ufa.campaign.intake import website
from ufa.core.authority import said
from ufa.core.contracts import records, tables, validate
from ufa.core.contracts.interfaces import Conflict, NoClient, NotAuthorized, Refusal

SETTINGS_FILE = Path(__file__).with_name("alerts.json")
PAGE_ALERT_KINDS = ("page_error_spike", "slow_page")
KIND_PAGE_CHECK = "recovery_page_check"
KIND_CAPABILITY_CHECK = "recovery_capability_check"
KIND_STAGE_WATCH = "recovery_stage_watch"
KIND_RESTORE_LOCK = "recovery_restore_lock"
BLOCKING_STATES = ("running", "waiting", "failed")
HTTP_TIMEOUT_SECONDS = 10


def _load_settings(settings: Any = None) -> Dict[str, Any]:
    """`alerts.json` unless a dict (or a path) is handed in. A starting value is never guessed."""
    if isinstance(settings, dict):
        loaded = json.loads(json.dumps(settings))
    else:
        path = SETTINGS_FILE if settings is None else Path(settings)
        loaded = json.loads(path.read_text(encoding="utf-8"))
    for name in ("page_error_spike", "tracking_stopped", "slow_page", "disconnected", "stuck_stage"):
        if not isinstance(loaded.get(name), dict):
            raise ValueError(f"alerts settings has no section {name!r}")
    return loaded


def _named(client_id: Any) -> str:
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _parse_time(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _line(text: str) -> str:
    """One plain line a person can read: no newlines, at most 300 characters."""
    return " ".join(str(text).split())[:300]


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", str(value))


def _http_get(url: str, timeout: int = HTTP_TIMEOUT_SECONDS) -> Dict[str, Any]:
    """One plain web request. Never raises: the answer says whether the page loaded and how long it took."""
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


class Recovery:
    """The engine's recovery module: `page.restore`, the named alerts and the stuck-stage check."""

    module = "recovery"

    def __init__(self, store: Any, host: Any, *, authority: Any = None, skill06: Any = None, history: Any = None,
                 access: Any = None, stage_reporter: Any = None, now: Optional[Callable[[], datetime]] = None,
                 settings: Any = None, http_get: Optional[Callable[[str], Dict[str, Any]]] = None,
                 tracking_reader: Optional[Callable[[str, str, datetime], Dict[str, Any]]] = None,
                 fetch: Optional[Callable[[str], Dict[str, Any]]] = None) -> None:
        self.store, self.host = store, host
        self.authority, self.skill06, self.history, self.access = authority, skill06, history, access
        self.stage_reporter = stage_reporter if stage_reporter is not None else getattr(store, "stage_reporter", None)
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.settings = _load_settings(settings)
        self.http_get = fetch or http_get or _http_get  # fetch: the host's, from the composition root (F60)
        self.tracking_reader = tracking_reader

    # ---- Module interface ---------------------------------------------------------------------------
    def handle(self, command: Dict[str, Any]) -> Dict[str, Any]:
        command = records.check("command", command)
        action = tables.actions().get(command["action"])
        at = records.time_text(self.now())
        if not action or action["module"] != self.module:
            return records.result_for(command, "refused", "This is not something this part can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        broken = validate.problems(command["inputs"], action["inputs"], "actions.json", "inputs")
        if broken:
            raise records.ContractError("command", broken)
        return self._page_restore(command, at)

    # ---- Recovery interface -------------------------------------------------------------------------
    def open_alerts(self, client_id: str, run_id: str) -> Optional[List[Dict[str, Any]]]:
        client_id = _named(client_id)
        found = self.store.find(client_id, "alert", run_id=run_id)
        open_now = [record for record in found if record["body"]["state"] in ("open", "acknowledged")]
        return sorted(open_now, key=lambda record: record["record_id"])

    def run_checks(self, client_id: str, run_id: str) -> Optional[List[Dict[str, Any]]]:
        client_id = _named(client_id)
        campaign = self.store.get(client_id, "campaign", run_id)
        if campaign is None:
            return None
        campaign = records.check("campaign", campaign)
        now = self.now()
        at = records.time_text(now)
        changed: List[Dict[str, Any]] = []

        pages = self._live_pages(client_id, run_id)
        checked = set()
        for page_key, address in pages:
            checked.add(page_key)
            sample = self._page_sample(address, at)
            if sample is None:
                continue
            samples = self._save_samples(campaign, KIND_PAGE_CHECK, f"{run_id}:{page_key}",
                                         {"page_key": page_key, "address": address}, sample, 5)
            firing, line = self._page_error_spike(samples)
            record = self._apply_alert(campaign, "page_error_spike", page_key, firing, line, at)
            if record:
                changed.append(record)
            firing, line = self._slow_page(samples)
            record = self._apply_alert(campaign, "slow_page", page_key, firing, line, at)
            if record:
                changed.append(record)
        # A page alert whose page is no longer live is recovered rather than left open for ever.
        for previous in self.store.find(client_id, "alert", run_id=run_id):
            body = previous["body"]
            if (body["state"] in ("open", "acknowledged") and body["alert_kind"] in PAGE_ALERT_KINDS
                    and body["page_key"] not in checked):
                record = self._apply_alert(campaign, body["alert_kind"], body["page_key"], False, body["line"], at)
                if record:
                    changed.append(record)

        firing, line = self._tracking_measure(client_id, run_id, now)
        record = self._apply_alert(campaign, "tracking_stopped", None, firing, line, at)
        if record:
            changed.append(record)

        sample = self._capability_sample(client_id, run_id, campaign, at)
        samples = self._save_samples(campaign, KIND_CAPABILITY_CHECK, f"{run_id}:capability", {}, sample, 5)
        firing, line = self._capability_blocked(samples)
        record = self._apply_alert(campaign, "ad_account_disconnected", None, firing[0], line[0], at)
        if record:
            changed.append(record)
        record = self._apply_alert(campaign, "integration_disconnected", None, firing[1], line[1], at)
        if record:
            changed.append(record)

        self._check_stuck_stages(campaign, now)
        return changed

    # ---- More questions the other features ask ------------------------------------------------------
    def acknowledge(self, client_id: str, run_id: str, repeat_key: str) -> Optional[Dict[str, Any]]:
        """Record the owner or agent seeing an open alert once. Nothing new is sent to the owner."""
        client_id = _named(client_id)
        record_id = f"{run_id}:{repeat_key}"
        previous = self.store.get(client_id, "alert", record_id)
        if previous is None or previous["body"]["state"] == "recovered":
            return None
        if previous["body"]["state"] == "acknowledged":
            return records.check_shape("alert", previous["body"])
        at = records.time_text(self.now())
        body = dict(previous["body"], state="acknowledged")
        stored = self._put_alert(previous, records.check_shape("alert", body))
        states = self._alert_states(client_id, record_id)
        episode = max(1, self._episodes_opened(states))
        self._emit_alert_event(self._scope_of(previous), repeat_key, episode, "acknowledged", stored["body"], at)
        return records.check_shape("alert", stored["body"])

    def winner_decisions_frozen(self, client_id: str, run_id: str, page_key: Optional[str] = None) -> bool:
        """True while an alert is unresolved for the page (or for the whole campaign) or a restore is locked."""
        client_id = _named(client_id)
        for alert in self.store.find(client_id, "alert", run_id=run_id):
            if alert["body"]["state"] not in ("open", "acknowledged"):
                continue
            affected = alert["body"]["page_key"]
            if page_key is None or affected is None or affected == page_key:
                return True
        for lock in self.store.find(client_id, KIND_RESTORE_LOCK, run_id=run_id):
            body = lock["body"]
            if body.get("locked") and (page_key is None or body.get("page_key") == page_key):
                return True
        return False

    def switches_locked(self, client_id: str, run_id: str, page_key: str) -> bool:
        """True while a failed restore has locked further switches on this page."""
        client_id = _named(client_id)
        lock = self.store.get(client_id, KIND_RESTORE_LOCK, f"{run_id}:{page_key}")
        return bool(lock and lock["body"].get("locked"))

    def clear_restore_lock(self, client_id: str, run_id: str, page_key: str) -> bool:
        """Lift the lock after the owner or agent has read the live page and settled the failed restore."""
        client_id = _named(client_id)
        record_id = f"{run_id}:{page_key}"
        previous = self.store.get(client_id, KIND_RESTORE_LOCK, record_id)
        if not previous or not previous["body"].get("locked"):
            return False
        body = dict(previous["body"], locked=False, released_at=records.time_text(self.now()))
        record = records.new("stored_record", client_id=previous["client_id"], workspace_id=previous["workspace_id"],
                             location_id=previous["location_id"], run_id=previous["run_id"], kind=KIND_RESTORE_LOCK,
                             record_id=record_id, revision=previous["revision"] + 1, body=body)
        self.store.put(KIND_RESTORE_LOCK, record)
        return True

    # ---- page.restore ------------------------------------------------------------------------------
    def _page_restore(self, command: Dict[str, Any], at: str) -> Dict[str, Any]:
        inputs = command["inputs"]
        client_id, run_id = command["client_id"], command["run_id"]
        page_key, version, revision, release_id = (inputs["page_key"], inputs["version"], inputs["revision"],
                                                    inputs["release_id"])
        page_record_id = f"{run_id}:{page_key}:{version}"
        page_object = {"kind": "page", "id": page_record_id, "revision": revision}

        # The owner's yes is checked again here, at the moment of action.
        try:
            if self.authority is None:
                raise NotAuthorized("no authority is available")
            records.check_shape("grant", self.authority.check(command, "publish", page_object))
        except NotAuthorized:
            return records.result_for(command, "refused", "Putting a page back needs the owner's yes for this page and revision.",
                                      at, failure_code="not_authorized", retry="after_owner",
                                      recovery_action="Ask the owner for a yes to put this page back.")

        if command["target"].get("kind") != "release" or command["target"].get("id") != release_id:
            return self._refuse(command, at, "invalid_input", "never", "The request names another thing than the release it puts back.",
                                "Name the release this restore belongs to.")

        # F46-A1: before-state ownership and scope.
        release = self.store.get(client_id, "release", release_id)
        if release is None:
            return self._refuse(command, at, "missing_prerequisite", "never", "There is no release record for this restore.",
                                "Choose the release that was applied to this campaign.")
        release = records.check("release", release)
        for field in records.SCOPE:
            if release[field] != command[field]:
                return self._refuse(command, at, "invalid_input", "never", "The release belongs to another client, location or campaign.",
                                    "Restore a release of this campaign only.")
        if release["state"] in ("prepared",):
            return self._refuse(command, at, "missing_prerequisite", "never", "This release was never applied, so there is nothing to put back.",
                                "Read the release that is live now.")
        if release["state"] == "restored":
            return self._refuse(command, at, "conflict", "after_fresh_diff", "This release is already restored.",
                                "Read the present release before changing anything.")
        if release["state"] == "unknown":
            return self._refuse(command, at, "conflict", "after_reconcile", "This release is unresolved; read the live page before anything else.",
                                "Read the live page and settle the failed restore first.")
        if release["state"] not in ("verified", "applied"):
            return self._refuse(command, at, "conflict", "after_fresh_diff", "Only a release that was applied can be put back.",
                                "Read the present release first.")
        if self.switches_locked(client_id, run_id, page_key):
            return self._refuse(command, at, "conflict", "after_reconcile", "Further switches on this page are locked until the failed restore is checked.",
                                "Read the live page and settle the failed restore, then send page.unlock.")

        stored_revision = self._get_page_revision(client_id, run_id, page_record_id, revision)
        if stored_revision is None:
            return self._refuse(command, at, "missing_prerequisite", "never", "There is no stored page revision to put back.",
                                "Choose a stored revision of this page.")
        stored_revision = records.check("stored_record", stored_revision)
        body = stored_revision["body"]
        if (stored_revision["client_id"] != client_id or stored_revision["run_id"] != run_id
                or stored_revision["kind"] != "page_revision" or stored_revision["record_id"] != page_record_id
                or stored_revision["revision"] != revision or body["page_key"] != page_key
                or body["version"] != version):
            return self._refuse(command, at, "invalid_input", "never", "The stored page revision does not match this page, version and revision.",
                                "Choose the stored revision this page and version actually have.")
        if body.get("needs_look"):
            return self._refuse(command, at, "conflict", "after_fresh_diff", "This revision still needs the look before it can go live.",
                                "Restore a revision whose look passed.")

        destination = self._destination_for(command, body, page_key)
        if destination is None:
            return self._refuse(command, at, "missing_prerequisite", "never", "The page's stored route is missing for this client and campaign.",
                                "Store the page's route before putting it back.")
        destination = records.check("destination", destination)
        for field in records.SCOPE:
            if destination[field] != command[field]:
                return self._refuse(command, at, "invalid_input", "never", "The page's stored route belongs to another client, location or campaign.",
                                    "Restore a page of this campaign only.")
        pages = [page for page in destination["pages"] if page["page_key"] == page_key]
        if len(pages) != 1:
            return self._refuse(command, at, "missing_prerequisite", "never", "The page is not in the stored route for this campaign.",
                                "Store the page's route before putting it back.")
        page = pages[0]
        versions = [item for item in page["versions"] if item["version"] == version]
        if len(versions) != 1 or versions[0]["page_id"] is None:
            return self._refuse(command, at, "missing_prerequisite", "never", "The page is not installed in Convert & Flow for this version, so there is nothing to put back.",
                                "Install the page before trying to put it back.")
        page_id = versions[0]["page_id"]
        address = page.get("address")
        if not address:
            return self._refuse(command, at, "missing_prerequisite", "never", "The page has no address of its own to read back.",
                                "Install the page and read its address first.")
        if release["before"]["page"] is None:
            return self._refuse(command, at, "missing_prerequisite", "never", "The release had no page before it; there is nothing to put back.",
                                "Read the release that is live now.")
        # A finished test names the page in Convert & Flow; a change of words (F39) names the stored file it changed.
        by_words = release["before"]["page"] == body["html_file"]
        if release["before"]["page"] != page_id and not by_words:
            return self._refuse(command, at, "conflict", "after_fresh_diff", "The release's before-state names another page.",
                                "Read the present release and its before-state first.")

        if self.skill06 is None:
            return self._refuse(command, at, "unavailable", "after_reconcile", "The page installer is not available on this machine.",
                                "Put the earlier revision back through Skill 6 first.")
        prior_release = dict(release)
        sent = {"put_back": "already", "publish": "already"}
        if release["state"] == "verified" or by_words:
            for step, action_name in (("put_back", "page.put_back"), ("publish", "page.publish")):  # one yes to page.restore covers both
                asked = self._skill06_command(command, action_name, page_key, version, revision, page_record_id,
                                              page_id)
                answer = records.check("result", self.skill06.handle(asked))
                sent[step] = answer["state"]
                if (answer.get("details") or {}).get("by_hand"):
                    # The earlier code is back on the page and only the owner's click is missing, so nothing is locked.
                    mine = {**answer["details"], "by_hand": [line.replace("page.publish", "page.restore") for line in answer["details"]["by_hand"]]}
                    return self._refuse(command, at, "unavailable", "after_owner", answer["message"],
                                        answer["recovery_action"].replace("page.publish", "page.restore"), details=mine)
                if answer["state"] != "done":
                    return self._fail_restore(command, prior_release, body, page_id, address, at, answer, step)
            release = self._put_release(release, "applied", release.get("restore_ref"))

        # F46-A3: the live page is read back; a command answer alone never makes the restore a success.
        verification = self._verify_restore(command, prior_release, body, page_id, address)
        if verification.get("ask"):  # nobody knows yet: the owner looks, and the same request with that yes goes on from here
            return self._refuse(command, at, "unavailable", "after_owner", "The earlier page was put back, but its domain shows a bot check, so only the owner "
                                "can see whether it is there.", ask_what_the_owner_saw("publish", "page.restore", "this page and revision"),
                                details={"plan": verification["ask"]})
        seen = {"seen_by_owner_at": verification["seen_by_owner_at"]} if verification.get("seen_by_owner_at") else {}
        evidence = {
            "schema_version": records.SCHEMA_VERSION, "kind": "restore_evidence",
            "client_id": client_id, "workspace_id": command["workspace_id"], "location_id": command["location_id"],
            "run_id": run_id, "release_id": release_id, "release_revision_before": prior_release["revision"],
            "release_state_before": prior_release["state"], "page_key": page_key, "version": version,
            "revision": revision, "page_record_id": page_record_id, "page_id": page_id, "address": address,
            "skill6_answers": sent, "verified": verification["verified"], "checks": verification["checks"],
            "problems": verification["problems"], "read_back_at": verification["read_at"], **seen,
            "prior_release": {"release_id": prior_release["release_id"], "revision": prior_release["revision"],
                              "before": prior_release["before"], "after": prior_release["after"]},
            "restored_revision": {"record_id": page_record_id, "revision": revision},
        }
        kept = self._keep_evidence(command, evidence, "verified" if verification["verified"] else "failed")
        if not verification["verified"]:
            return self._unresolved(command, release, evidence, kept, "failed", "check_failed", "after_reconcile",
                                    "The page did not read back as the earlier revision; further switches on this page are locked.",
                                    "Read the live page before trying again; nothing else may switch on this page.")
        if kept is None:
            return self._unresolved(command, release, evidence, None, "failed", "check_failed", "after_reconcile",
                                    "The restore read back correctly but its evidence could not be kept; the restore is not declared done.",
                                    "Keep the evidence under the run folder before trying again.")
        release = self._put_release(release, "restored", kept)
        read_back_at = verification["read_at"]
        return records.result_for(
            command, "done", "The earlier page revision is back live. The owner saw it at its address; its domain shows a bot check, so the engine has "
            "not read it there." if seen else "The earlier page revision is back live and reads back correctly.", at,
            details={"page_key": page_key, "version": version, "revision": revision, "release_id": release_id,
                     "verified": True, "read_back_at": read_back_at, **seen},
            object_refs=[{"kind": "page", "id": page_record_id, "revision": revision},
                         {"kind": "release", "id": release_id, "revision": release["revision"]}],
            prior_version=prior_release["revision"], observed_version=release["revision"], evidence=kept)

    def _refuse(self, command: Dict[str, Any], at: str, code: str, retry: str, message: str,
                recovery: str, **more: Any) -> Dict[str, Any]:
        return records.result_for(command, "refused", message, at, failure_code=code, retry=retry, recovery_action=recovery, **more)

    def _fail_restore(self, command: Dict[str, Any], prior_release: Dict[str, Any], body: Dict[str, Any], page_id: str,
                      address: str, at: str, answer: Dict[str, Any], step: str) -> Dict[str, Any]:
        label = "put the page back" if step == "put_back" else "publish the page"
        unknown = answer["state"] == "unknown"
        state = "unknown" if unknown else "failed"
        code = "unknown_outcome" if unknown else "provider_refused"
        retry = "after_reconcile"
        if unknown:
            message = f"The installer sent the request to {label} and no answer came back; read the live page before anything else."
            recovery = "Read what the live page serves before anything is sent again."
        else:
            message = f"The installer could not {label}: {answer['message']}"
            recovery = "Read what the provider says and the live page before trying again."
        evidence = {
            "schema_version": records.SCHEMA_VERSION, "kind": "restore_evidence", "client_id": command["client_id"],
            "workspace_id": command["workspace_id"], "location_id": command["location_id"], "run_id": command["run_id"],
            "release_id": command["inputs"]["release_id"], "release_revision_before": prior_release["revision"],
            "release_state_before": prior_release["state"], "page_key": command["inputs"]["page_key"],
            "version": command["inputs"]["version"], "revision": command["inputs"]["revision"], "page_id": page_id,
            "address": address, "stage": step, "installer_answer": answer, "verified": False,
            "read_back_at": at,
        }
        kept = self._keep_evidence(command, evidence, "failed")
        return self._unresolved(command, prior_release, evidence, kept, state, code, retry, message, recovery)

    def _unresolved(self, command: Dict[str, Any], release: Optional[Dict[str, Any]], evidence: Dict[str, Any],
                    kept: Optional[str], state: str, code: str, retry: str, message: str,
                    recovery: str) -> Dict[str, Any]:
        """Record an unresolved restore once: release revision, evidence, lock and one escalation."""
        inputs = command["inputs"]
        at = records.time_text(self.now())
        if release is not None and release.get("state") in ("verified", "applied"):
            release = self._put_release(release, "unknown", kept)
        self._lock_restore(command, message, at)
        self._escalate(command, _line(message), at)
        more: Dict[str, Any] = {}
        if release is not None:
            more = {"observed_version": release["revision"]}
        return records.result_for(command, state, message, at, failure_code=code, retry=retry,
                                  recovery_action=recovery, evidence=kept, **more)

    def _lock_restore(self, command: Dict[str, Any], reason: str, at: str) -> None:
        client_id, run_id, page_key = command["client_id"], command["run_id"], command["inputs"]["page_key"]
        record_id = f"{run_id}:{page_key}"
        previous = self.store.get(client_id, KIND_RESTORE_LOCK, record_id)
        body = {"page_key": page_key, "locked": True, "release_id": command["inputs"]["release_id"],
                "reason": _line(reason), "locked_at": at}
        record = records.new("stored_record", client_id=command["client_id"], workspace_id=command["workspace_id"],
                             location_id=command["location_id"], run_id=run_id, kind=KIND_RESTORE_LOCK,
                             record_id=record_id, revision=(previous["revision"] + 1) if previous else 1, body=body)
        self.store.put(KIND_RESTORE_LOCK, record)

    def _escalate(self, command: Dict[str, Any], why: str, at: str) -> None:
        inputs = command["inputs"]
        text = _line(f"Putting {inputs['page_key']} back to revision {inputs['revision']} did not verify: {why} "
                     f"Switches on this page are locked. The campaign agent is fixing it.")
        key = f"restore-unresolved:{inputs['release_id']}:{inputs['page_key']}:{inputs['version']}:{inputs['revision']}"
        try:
            answer = self.host.message_owner(command["client_id"], text, message_key=key)
            records.check_shape("owner_message", answer)
        except Refusal:
            pass  # the owner message being unavailable never hides the stored evidence or the lock

    def _skill06_command(self, command: Dict[str, Any], action_name: str, page_key: str, version: str, revision: int,
                         page_record_id: str, page_id: str) -> Dict[str, Any]:
        suffix = action_name.replace(".", "-")
        inputs = {"page_key": page_key, "version": version, "revision": revision, "page_id": page_id}
        return records.new(
            "command", client_id=command["client_id"], workspace_id=command["workspace_id"],
            location_id=command["location_id"], run_id=command["run_id"],
            command_id=f"{command['command_id']}:restore:{suffix}",
            request_key=f"{command['request_key']}:restore:{suffix}",
            source_channel=command["source_channel"], principal=dict(command["principal"]),
            binding_id=command["binding_id"], action=action_name,
            target={"kind": "page", "id": page_record_id}, expected_revision=revision,
            inputs=inputs, approval_refs=list(command["approval_refs"]))

    def _get_page_revision(self, client_id: str, run_id: str, record_id: str, revision: int) -> Optional[Dict[str, Any]]:
        if self.history is not None:
            return self.history.page_revision(client_id, run_id, record_id, revision=revision)
        return self.store.get(client_id, "page_revision", record_id, revision=revision)

    def _destination_for(self, command: Dict[str, Any], body: Dict[str, Any], page_key: str) -> Optional[Dict[str, Any]]:
        destination_id = body.get("destination_id")
        if destination_id:
            return self.store.get(command["client_id"], "destination", destination_id)
        found = self.store.find(command["client_id"], "destination", run_id=command["run_id"])
        holding = [dest for dest in found if any(page["page_key"] == page_key for page in dest["pages"])]
        return holding[0] if len(holding) == 1 else None

    def _verify_restore(self, command: Dict[str, Any], release: Dict[str, Any], body: Dict[str, Any], page_id: str,
                        address: str) -> Dict[str, Any]:
        read = self._read(address)
        status = read.get("status")
        served = read.get("body") or ""
        problems: List[str] = []
        says = seen_there(address, body["page_key"], body["version"])
        seen_at = read["bot_check"] and said(self.authority, command, "publish", {
            "kind": "page", "id": f"{command['run_id']}:{body['page_key']}:{body['version']}", "revision": command["inputs"]["revision"]}, says)
        traffic = bool(read.get("ok")) and isinstance(status, int) and 200 <= status < 400
        if not traffic:
            detail = read.get("error") or (f"status {status}" if status is not None else "no answer")
            problems.append(f"The page did not answer at its own address ({detail}).")

        code_file = body.get("paste_ready_file") or body.get("html_file")
        code_text = None
        try:
            code_text = self.host.fetch_file(command["client_id"], command["run_id"], code_file).decode("utf-8", "replace")
        except (Refusal, OSError, UnicodeError, AttributeError):
            problems.append("The stored page revision's code could not be read.")
        content = code_text is not None and bool(_squash(code_text)) and _squash(code_text) in _squash(served)
        if code_text is not None and not content:
            problems.append("The page that answered does not carry the restored revision's code.")

        form_id = body.get("form_id")
        form_ok = form_id is None or str(form_id) in served
        if not form_ok:
            problems.append("The restored revision's form is not on the page that answered.")

        scripts = [str(script) for script in body.get("scripts") or []]
        missing_scripts = [script for script in scripts if script not in served]
        events_ok = not missing_scripts
        if missing_scripts:
            problems.append("The restored revision's tracking script is not on the page that answered.")

        checks = (release["release_id"] == command["inputs"]["release_id"]
                  and release["before"]["page"] in (page_id, body["html_file"])
                  and all(release[field] == command[field] for field in records.SCOPE))
        release_ok = bool(checks)
        if not release_ok:
            problems.append("The prior release identity does not match the page and scope of this restore.")

        if read["bot_check"] and release_ok and code_text is not None:
            if not seen_at:
                return {"ask": says}
            # Nothing was read there: the checks stay false, and the owner's word stands beside them.
            return {"verified": True, "read_at": None, "seen_by_owner_at": seen_at,
                    "checks": {"traffic": False, "content": False, "form": False, "events": False, "release": True},
                    "problems": [], "http_status": status, "address": address}
        read_at = records.time_text(self.now())
        verified = traffic and content and form_ok and events_ok and release_ok and not problems
        return {"verified": verified, "read_at": read_at,
                "checks": {"traffic": traffic, "content": content, "form": form_ok, "events": events_ok,
                           "release": release_ok},
                "problems": problems, "http_status": status, "address": address}

    def _put_release(self, release: Dict[str, Any], state: str, restore_ref: Optional[str]) -> Dict[str, Any]:
        updated = dict(release, revision=release["revision"] + 1, state=state, restore_ref=restore_ref)
        return self.store.put("release", records.check("release", updated))

    def _keep_evidence(self, command: Dict[str, Any], evidence: Dict[str, Any], tag: str) -> Optional[str]:
        inputs = command["inputs"]
        path = (f"restores/{_safe_name(inputs['page_key'])}/{_safe_name(inputs['version'])}/"
                f"{_safe_name(inputs['release_id'])}-r{inputs['revision']}-{tag}.json")
        try:
            return self.host.keep_file(command["client_id"], command["run_id"], path,
                                       records.canonical(evidence).encode("utf-8"))
        except (Refusal, OSError):
            return None

    def _read(self, address: str) -> Dict[str, Any]:
        try:
            got = self.http_get(address)
        except Exception as exc:  # a read failure is an observation
            return {"ok": False, "status": None, "seconds": None, "body": "",
                    "error": type(exc).__name__, "address": address, "bot_check": False}
        if not isinstance(got, dict):
            return {"ok": False, "status": None, "seconds": None, "body": "", "error": "bad reading", "address": address, "bot_check": False}
        return {"ok": bool(got.get("ok")), "status": got.get("status"), "seconds": got.get("seconds"),
                "body": got.get("body") or "", "error": got.get("error"), "address": got.get("address") or address,
                "bot_check": got.get("bot_check") is True}

    # ---- alerts ------------------------------------------------------------------------------------
    def _put_alert(self, previous: Dict[str, Any], body: Dict[str, Any]) -> Dict[str, Any]:
        body = records.check_shape("alert", body)
        record = records.new("stored_record", client_id=previous["client_id"], workspace_id=previous["workspace_id"],
                             location_id=previous["location_id"], run_id=previous["run_id"], kind="alert",
                             record_id=previous["record_id"], revision=previous["revision"] + 1, body=body)
        return self.store.put("alert", record)

    def _alert_states(self, client_id: str, record_id: str) -> List[str]:
        states, number = [], 1
        while True:
            found = self.store.get(client_id, "alert", record_id, revision=number)
            if found is None:
                return states
            states.append(found["body"]["state"])
            number += 1

    @staticmethod
    def _episodes_opened(states: List[str]) -> int:
        return sum(1 for index, state in enumerate(states)
                   if state == "open" and (index == 0 or states[index - 1] != "open"))

    @staticmethod
    def _scope_of(stored: Dict[str, Any]) -> Dict[str, Any]:
        return {field: stored[field] for field in records.SCOPE}

    def _apply_alert(self, campaign: Dict[str, Any], alert_kind: str, page_key: Optional[str], firing: bool,
                     line: str, at: str) -> Optional[Dict[str, Any]]:
        repeat_key = f"{alert_kind}:{page_key}" if page_key else alert_kind
        record_id = f"{campaign['run_id']}:{repeat_key}"
        line = _line(line)
        previous = self.store.get(campaign["client_id"], "alert", record_id)
        previous_state = previous["body"]["state"] if previous else None

        if previous is None or previous_state == "recovered":
            if not firing:
                return None
            episode = (self._episodes_opened(self._alert_states(campaign["client_id"], record_id)) + 1
                       if previous is not None else 1)
            revision = (previous["revision"] + 1) if previous else 1
            body = records.check_shape("alert", {"alert_kind": alert_kind, "page_key": page_key, "state": "open",
                                                 "repeat_key": repeat_key, "first_seen_at": at, "last_seen_at": at,
                                                 "line": line})
            record = records.new("stored_record", **{field: campaign[field] for field in records.SCOPE}, kind="alert",
                                 record_id=record_id, revision=revision, body=body)
            stored = self.store.put("alert", record)
            self._emit_alert_event(campaign, repeat_key, episode, "open", stored["body"], at)
            self._say_alert(campaign, repeat_key, episode, stored["body"], "open")
            return stored

        if firing:
            if previous["body"]["last_seen_at"] == at and previous["body"]["line"] == line:
                return None
            body = dict(previous["body"], last_seen_at=at, line=line)
            self._put_alert(previous, body)
            return None

        states = self._alert_states(campaign["client_id"], record_id)
        episode = max(1, self._episodes_opened(states))
        body = dict(previous["body"], state="recovered", last_seen_at=at)
        stored = self._put_alert(previous, body)
        self._emit_alert_event(campaign, repeat_key, episode, "recovered", stored["body"], at)
        self._say_alert(campaign, repeat_key, episode, stored["body"], "recovered")
        return stored

    def _emit_alert_event(self, campaign: Dict[str, Any], repeat_key: str, episode: int, state: str,
                          alert_body: Dict[str, Any], at: str) -> Dict[str, Any]:
        event = records.new("named_event", **{field: campaign[field] for field in records.SCOPE},
                            event_id=f"alert:{campaign['run_id']}:{repeat_key}:{episode}:{state}", occurred_at=at,
                            event_type="alert", body={"alert": dict(alert_body)})
        return self._emit_once(event)

    def _say_alert(self, campaign: Dict[str, Any], repeat_key: str, episode: int, alert_body: Dict[str, Any],
                   state: str) -> None:
        target = f"page {alert_body['page_key']}" if alert_body["page_key"] else "this campaign"
        if state == "open":
            text = (f"Alert: {alert_body['line']} Stopped: winner decisions on {target} are frozen. "
                    f"The campaign agent is fixing it.")
        else:
            text = (f"Recovery confirmed: {alert_body['line']} Winner decisions on {target} are no longer "
                    f"frozen by this alert.")
        key = f"alert:{campaign['run_id']}:{repeat_key}:{episode}:{state}"
        try:
            answer = self.host.message_owner(campaign["client_id"], _line(text), message_key=key)
            records.check_shape("owner_message", answer)
        except Refusal:
            pass  # the alert itself is stored; an unreachable messenger never unhides or refires it

    def _live_pages(self, client_id: str, run_id: str) -> List[Any]:
        found = self.store.find(client_id, "destination", run_id=run_id)
        pages: Dict[str, str] = {}
        for destination in found:
            for page in destination["pages"]:
                if page["state"] == "published" and page.get("address"):
                    pages.setdefault(page["page_key"], page["address"])
        return sorted(pages.items())

    def _page_sample(self, address: str, at: str) -> Optional[Dict[str, Any]]:
        """How the page answered; None behind a bot check, which says nothing of the page: neither well nor failed."""
        read = self._read(address)
        if read["bot_check"]:
            return None
        status = read.get("status")
        failed = (not read.get("ok")) or status is None or (isinstance(status, int) and status >= 400)
        seconds = None
        if status is not None:
            try:
                seconds = round(float(read.get("seconds") or 0.0), 3)
            except (TypeError, ValueError):
                seconds = 0.0
        return {"at": at, "failed": bool(failed), "status": status, "seconds": seconds}

    def _save_samples(self, campaign: Dict[str, Any], kind: str, record_id: str, base: Dict[str, Any],
                      sample: Dict[str, Any], keep: int) -> List[Dict[str, Any]]:
        previous = self.store.get(campaign["client_id"], kind, record_id)
        samples = list(previous["body"].get("samples", [])) if previous else []
        samples.append(sample)
        samples = samples[-keep:]
        body = {**(previous["body"] if previous else {}), **base, "samples": samples}
        record = records.new("stored_record", **{field: campaign[field] for field in records.SCOPE}, kind=kind,
                             record_id=record_id, revision=(previous["revision"] + 1) if previous else 1, body=body)
        self.store.put(kind, record)
        return samples

    def _page_error_spike(self, samples: List[Dict[str, Any]]) -> Any:
        setting = self.settings["page_error_spike"]
        failures, of_last = int(setting["failures"]), int(setting["of_last"])
        window = samples[-of_last:]
        firing = len(window) >= failures and sum(1 for item in window if item["failed"]) >= failures
        line = f"The page failed to load or answered with an error on {failures} of the last {of_last} checks."
        return firing, line

    def _slow_page(self, samples: List[Dict[str, Any]]) -> Any:
        setting = self.settings["slow_page"]
        limit, run = float(setting["seconds"]), int(setting["checks_in_a_row"])
        tail = samples[-run:]
        firing = len(tail) >= run and all(item["seconds"] is not None and item["seconds"] > limit for item in tail)
        line = f"The page took more than {setting['seconds']} seconds to answer on {run} checks in a row."
        return firing, line

    def _store_tracking_reading(self, client_id: str, run_id: str) -> Dict[str, Any]:
        """Reads the outcome ledger: an assignment or outcome line is an arrival; an exposure line is the
        engine's record that a tracking event was recorded."""
        arrivals, tracking = [], []
        for line in self.store.find(client_id, "assignment_outcome", run_id=run_id):
            if line.get("environment") != "live":
                continue
            if line["record_type"] in ("assignment", "outcome"):
                arrivals.append(line["arrived_at"])
            elif line["record_type"] == "exposure":
                tracking.append(line["arrived_at"])
        return {"arrivals": arrivals, "tracking_events": tracking}

    def _tracking_measure(self, client_id: str, run_id: str, now: datetime) -> Any:
        setting = self.settings["tracking_stopped"]
        minutes = float(setting["minutes_without_tracking_event"])
        cutoff = now - timedelta(minutes=minutes)
        if self.tracking_reader is not None:
            reading = self.tracking_reader(client_id, run_id, now) or {}
        else:
            reading = self._store_tracking_reading(client_id, run_id)
        arrivals = [_parse_time(text) for text in reading.get("arrivals", []) if text]
        tracking = [_parse_time(text) for text in reading.get("tracking_events", []) if text]
        arriving = any(cutoff < moment <= now for moment in arrivals)
        recorded = any(cutoff < moment <= now for moment in tracking)
        line = (f"Visits or sign-ups are still arriving, but no tracking event has been recorded for "
                f"{setting['minutes_without_tracking_event']} minutes.")
        return arriving and not recorded, line

    def _capability_sample(self, client_id: str, run_id: str, campaign: Dict[str, Any], at: str) -> Dict[str, Any]:
        unknown = {"at": at, "ad_blocked": None, "integration_blocked": None}
        if self.access is None:
            return unknown
        bindings = [item for item in self.store.find(client_id, "binding")
                    if item.get("client_id") == client_id and item.get("location_id") == campaign["location_id"]
                    and item.get("workspace_id") == campaign["workspace_id"]]
        if not bindings:
            return unknown
        bindings.sort(key=lambda item: item["binding_id"])
        try:
            report = self.access.report(client_id, bindings[0]["binding_id"])
        except Refusal:
            return unknown
        if report is None:
            return unknown
        report = records.check_shape("access_report", report)
        blocked = [op["operation"] for op in report["operations"] if op["state"] in ("blocked", "stale")]
        return {"at": at, "ad_blocked": any(name.startswith("ads.") for name in blocked),
                "integration_blocked": any(not name.startswith("ads.") for name in blocked)}

    def _capability_blocked(self, samples: List[Dict[str, Any]]) -> Any:
        run = int(self.settings["disconnected"]["checks_in_a_row"])

        def blocked(field: str) -> bool:
            tail = [item.get(field) for item in samples[-run:]]
            return len(tail) >= run and all(value is True for value in tail)
        lines = (f"The capability report shows the ad account blocked or stale on {run} checks in a row.",
                 f"The capability report shows a required integration blocked or stale on {run} checks in a row.")
        return (blocked("ad_blocked"), blocked("integration_blocked")), lines

    # ---- the 30-minute stuck-stage check -----------------------------------------------------------
    def _check_stuck_stages(self, campaign: Dict[str, Any], now: datetime) -> None:
        jobs = self.store.jobs(campaign["client_id"], campaign["run_id"])
        if not jobs:
            return
        reporter = self.stage_reporter or getattr(self.store, "stage_reporter", None)
        if reporter is None:
            raise Refusal("a stage reporter (K03) is needed for the 30-minute stuck-stage check")
        client_id, run_id = campaign["client_id"], campaign["run_id"]
        at = records.time_text(now)
        cutoff = records.time_text(now - timedelta(minutes=float(self.settings["stuck_stage"]["minutes"])))
        by_stage: Dict[str, List[Dict[str, Any]]] = {}
        for job in jobs:
            stage = reporter.stage_of(job["step"])
            if stage is not None:
                by_stage.setdefault(stage, []).append(job)
        watches = {item["body"]["stage"]: item for item in self.store.find(client_id, KIND_STAGE_WATCH, run_id=run_id)}
        for stage in sorted(set(by_stage) | set(watches)):
            stage_jobs = by_stage.get(stage, [])
            watch = watches.get(stage)

            # 1. A stuck episode ends when its work order is picked up (or is closed by another ending).
            if watch and watch["body"]["state"] == "stuck":
                watching = watch["body"]
                job = next((item for item in stage_jobs if item["job_id"] == watching["job_id"]), None)
                state_now = job["state"] if job else "missing"
                if state_now in ("running", "waiting", "done"):
                    what = self._fixed_what(job)
                    event = self._step_event(campaign, f"fixed:{run_id}:{stage}:{watching['episode']}", job["step"],
                                             "now", f"Fixed: {what}", at)
                    stored = self._emit_once(event)
                    watch = self._put_watch(campaign, watch, stage, {
                        "stage": stage, "state": "fixed", "episode": watching["episode"], "job_id": watching["job_id"],
                        "step": watching["step"], "stuck_event_id": watching["stuck_event_id"],
                        "stuck_at": watching["stuck_at"], "fixed_event_id": stored["event_id"], "fixed_at": at,
                        "reason": what})
                    watches[stage] = watch
                elif state_now in ("failed", "stopped", "missing"):
                    watch = self._put_watch(campaign, watch, stage, {
                        "stage": stage, "state": "closed", "episode": watching["episode"], "job_id": watching["job_id"],
                        "step": watching["step"], "stuck_event_id": watching["stuck_event_id"],
                        "stuck_at": watching["stuck_at"], "fixed_event_id": None, "fixed_at": None,
                        "reason": state_now})
                    watches[stage] = watch

            # 2. A work order nobody has started for 30 minutes is reported once for this episode.
            if campaign["working_mode"] != "do_it_for_me":
                continue
            candidates = [job for job in stage_jobs
                          if job["doer"] == "agent" and job.get("department") and job["state"] == "queued"
                          and job["created_at"] <= cutoff
                          and reporter.work_order_allowed(campaign, job["doer"], job.get("origin"))]
            blocked = any(job["state"] in BLOCKING_STATES for job in stage_jobs)
            if not candidates or blocked:
                continue
            job = candidates[0]
            current = watches.get(stage)
            body = current["body"] if current else None
            if body and body["state"] == "stuck" and body["job_id"] == job["job_id"]:
                continue
            episode = (body["episode"] + 1) if body else 1
            event = self._step_event(campaign, f"stuck:{run_id}:{stage}:{episode}", job["step"], "failed",
                                     "No one picked this up", at)
            stored = self._emit_once(event)
            self._say_stuck(campaign, stage, episode, job)
            watch = self._put_watch(campaign, current, stage, {
                "stage": stage, "state": "stuck", "episode": episode, "job_id": job["job_id"], "step": job["step"],
                "stuck_event_id": stored["event_id"], "stuck_at": at, "fixed_event_id": None, "fixed_at": None,
                "reason": None})
            watches[stage] = watch

    def _say_stuck(self, campaign: Dict[str, Any], stage: str, episode: int, job: Dict[str, Any]) -> None:
        minutes = self.settings["stuck_stage"]["minutes"]
        text = _line(f"No one picked this up: the work order for {job['step']} in the {stage} stage has not "
                     f"started after {minutes} minutes. The campaign agent is fixing it.")
        key = f"stuck:{campaign['run_id']}:{stage}:{episode}:failed"
        try:
            answer = self.host.message_owner(campaign["client_id"], text, message_key=key)
            records.check_shape("owner_message", answer)
        except Refusal:
            pass  # the step event and the watch record stand; the messenger never hides the stuck stage

    @staticmethod
    def _fixed_what(job: Dict[str, Any]) -> str:
        if job["state"] == "done":
            return f"the work order for {job['step']} finished."
        return f"the work order for {job['step']} was picked up."

    def _step_event(self, campaign: Dict[str, Any], event_id: str, step: str, state: str, line: str,
                    at: str) -> Dict[str, Any]:
        return records.new("step_event", **{field: campaign[field] for field in records.SCOPE}, event_id=event_id,
                           occurred_at=at, event_type="step", step=step, state=state, line=_line(line))

    def _put_watch(self, campaign: Dict[str, Any], previous: Optional[Dict[str, Any]], stage: str,
                   body: Dict[str, Any]) -> Dict[str, Any]:
        record_id = f"{campaign['run_id']}:{stage}"
        record = records.new("stored_record", **{field: campaign[field] for field in records.SCOPE},
                             kind=KIND_STAGE_WATCH, record_id=record_id,
                             revision=(previous["revision"] + 1) if previous else 1, body=body)
        return self.store.put(KIND_STAGE_WATCH, record)

    def _emit_once(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """Emit one event once. An earlier write of the same event id (a repeat after a crash) is reused."""
        try:
            return self.store.emit(event)
        except Conflict:
            for stored in self.store.events(event["client_id"], event["run_id"]):
                if stored.get("event_id") == event["event_id"]:
                    return stored
            raise

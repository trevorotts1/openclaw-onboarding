"""One action, its simple reason and up to three choices for the owner; side-by-side previews,
counts on demand, change history, accessible large-text and voice controls, and automatic routing
only under a verified current grant.

The module only reads and shapes stored facts. It never starts a split, spends or publishes by
itself: a choice that carries an action is carried out through F09's dispatcher once the owner
picks it. The recommendation comes from F41's `next_change`, alerts from F46's `open_alerts`, the
counts from the Decision record F44 writes, and the grant from F03's Authority.
"""
from __future__ import annotations

import re
from typing import Optional

from ufa.core.contracts import interfaces, records

MAX_CHOICES = 3
OWNER_KINDS = ("first_time", "returning")
STATES = ("planned", "waiting", "verified", "broken", "reverted")
PROMISES = ("completion", "spend_change", "automatic_action")
STATE_WORDS = {"planned": "Planned", "waiting": "Waiting on you", "verified": "Verified",
               "broken": "Broken", "reverted": "Reverted"}
# The steps whose done result is a change the owner can see in the history.
CHANGE_STEPS = ("page.change", "page.install", "page.publish", "page.undo", "page.restore", "split.finish",
                "follow_up.turn_on", "ads.launch")


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise interfaces.NoClient("no client is named")
    return client_id


def accessible_controls(text_size_px: int = 18, voice: bool = True) -> dict:
    """Phone-first controls: text adjustable from 18 px, strong contrast, keyboard and a voice path.
    Every choice can be said aloud or typed; a spoken correction replaces the pending instruction;
    "stop" cancels what is pending; nothing counts down."""
    if isinstance(text_size_px, bool) or not isinstance(text_size_px, int) or not 18 <= text_size_px <= 96:
        raise ValueError("text_size_px must be a whole number from 18 to 96")
    if not isinstance(voice, bool):
        raise ValueError("voice is true or false")
    return {"text_size_px": text_size_px, "adjustable_text": True, "contrast": "strong", "phone_first": True,
            "keyboard": True, "captions": True, "voice_input": voice, "voice_output": voice,
            "commands": ["say a choice or type it", "say 'show me why' for the counts",
                         "say 'back' to go back", "say 'stop' to cancel what is pending"],
            "stop_command": "stop", "back_command": "back", "countdown": False,
            "preserve_drafts": True, "spoken_correction_replaces_pending": True}


def spoken(text: str) -> str:
    """A line as a voice reads it: no tags, script or style, plain words only."""
    plain = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1>", " ", str(text))
    plain = re.sub(r"<[^>]*>", " ", plain)
    plain = re.sub(r"\s+([.,;:!?])", r"\1", plain)
    return " ".join(plain.split())


def _promise(kind, promised, because, evidence):
    """A promise is held only when evidence is named; a promise with no evidence is refused."""
    if promised and not evidence:
        raise interfaces.Refusal(f"no {kind} is promised without evidence")
    return {"kind": kind, "promised": bool(promised), "because": because,
            "evidence": evidence if promised else None}


def _line(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 300 or "\n" in value or "\r" in value:
        raise interfaces.Refusal(f"{name} must be one plain line")
    return value


class OwnerExperience:
    """The owner-facing answer for one run, built only from stored facts.

    `recommendations` is F41's Recommendations, `recovery` F46's Recovery, `dispatcher` F09's
    Dispatcher and `authority` F03's Authority (all F01 interfaces). `store` is F04's store:
    `events`, `jobs`, `get` and `find`. `now` returns the present UTC time.
    """

    def __init__(self, *, store=None, recommendations=None, recovery=None, dispatcher=None, authority=None, now):
        self.store, self.now = store, now
        self.recommendations, self.recovery = recommendations, recovery
        self.dispatcher, self.authority = dispatcher, authority

    # ---- the whole answer -----------------------------------------------------------------------------------
    def view(self, client_id: str, run_id: str, *, owner: str = "first_time", waiting: Optional[str] = None,
             text_size_px: int = 18, voice: bool = True, approval_refs=(), binding_id: Optional[str] = None,
             after: Optional[str] = None, with_counts: bool = False) -> dict:
        """One action, one simple reason, at most three choices, and every stored fact behind them.

        `owner` is first_time or returning. `waiting` names what the run waits on when the caller
        knows it (one plain line); the state also comes from stored events, jobs and F46 alerts.
        `with_counts` includes the on-demand counts in the same answer.
        """
        _named(client_id)
        if owner not in OWNER_KINDS:
            raise interfaces.Refusal("owner is first_time or returning")
        if waiting is not None:
            _line(waiting, "waiting")
        recommendation = self._recommendation(client_id, run_id)
        campaign = self._campaign(client_id, run_id)
        events = self._events(client_id, run_id)
        alerts = self._alerts(client_id, run_id)
        releases = self._find(client_id, "release", run_id)
        jobs = self.store.jobs(client_id, run_id) if self.store is not None and hasattr(self.store, "jobs") else []
        state, what_happened = self._state(campaign, events, alerts, releases, jobs, waiting)
        automatic = self.automatic(client_id, run_id, approval_refs=approval_refs, binding_id=binding_id)
        history = self.history(client_id, run_id, after=after)
        decision = self._decision(client_id, run_id)
        action, reason, evidence = ((recommendation["action"], recommendation["reason"], recommendation["evidence"])
                                    if recommendation else
                                    ("Nothing to change yet", "No recommendation has been stored yet.", None))
        promises = [
            _promise("completion", bool(decision and decision.get("number_verdict")),
                     "The stored decision record holds the counts." if decision else "No verified result is stored yet.",
                     decision["evidence"] if decision else None),
            _promise("spend_change", False,
                     "A change of spend needs its own current approval; this view never promises one.", None),
            _promise("automatic_action", automatic["available"], automatic["reason"], automatic["grant_id"]),
        ]
        return {
            "client_id": client_id, "run_id": run_id,
            "owner_state": self._owner_state(owner, state, history, after),
            "state": state, "state_word": STATE_WORDS[state], "what_happened": what_happened,
            "action": action, "reason": reason, "evidence": evidence,
            "recommendation": ({key: recommendation[key] for key in ("affected_group", "kept_the_same", "made_at")}
                               if recommendation else None),
            "choices": self._choices(owner, state, recommendation, automatic, history),
            "previews": self.previews(client_id, run_id),
            "change_history": history,
            "counts": self.counts(client_id, run_id) if with_counts else None,
            "automatic": automatic,
            "promises": promises,
            "accessible": accessible_controls(text_size_px, voice),
            "spoken": spoken(f"{action}. {reason}"),
            "alerts": [{"alert_kind": a["body"]["alert_kind"], "state": a["body"]["state"], "line": a["body"]["line"]}
                       for a in alerts],
        }

    # ---- facts from the dependencies and the store -------------------------------------------------------------
    def _campaign(self, client_id, run_id):
        if self.store is None or not hasattr(self.store, "get"):
            return None
        return self.store.get(client_id, "campaign", run_id)

    def _find(self, client_id, kind, run_id=None):
        if self.store is None or not hasattr(self.store, "find"):
            return []
        return self.store.find(client_id, kind, run_id=run_id)

    def _events(self, client_id, run_id, after=None):
        if self.store is None or not hasattr(self.store, "events"):
            return []
        return self.store.events(client_id, run_id, after=after)

    def _recommendation(self, client_id, run_id):
        """F41's stored recommendation: a stored_record of kind recommendation, or None."""
        if self.recommendations is None:
            return None
        found = self.recommendations.next_change(client_id, run_id)
        if found is None:
            return None
        records.check("stored_record", found)
        if found["kind"] != "recommendation":
            raise records.ContractError("recommendation", [("kind", "not_allowed", "not a recommendation record")])
        return records.check_shape("recommendation", found["body"])

    def _alerts(self, client_id, run_id):
        """F46's open alerts, every one a checked stored_record of kind alert."""
        if self.recovery is None:
            return []
        found = self.recovery.open_alerts(client_id, run_id) or []
        for alert in found:
            records.check("stored_record", alert)
            if alert["kind"] != "alert":
                raise records.ContractError("alert", [("kind", "not_allowed", "not an alert record")])
            records.check_shape("alert", alert["body"])
        return found

    def _decision(self, client_id, run_id):
        """The latest Decision record F44 stored for this run, or None."""
        found = sorted(self._find(client_id, "decision", run_id), key=lambda item: item["decided_at"])
        return found[-1] if found else None

    # ---- the five states (F47-A2) -------------------------------------------------------------------------------
    def _state(self, campaign, events, alerts, releases, jobs, waiting):
        """Tells planned, waiting, verified, broken and reverted apart from stored facts only."""
        broken = [a["body"] for a in alerts if a["body"]["state"] in ("open", "acknowledged")]
        if broken:
            return "broken", "Something is broken: " + broken[0]["line"]
        latest = {}
        for event in events:
            if event["event_type"] == "step" and event.get("stage"):
                latest[event["stage"]] = event
        for event in latest.values():
            if event.get("stage_state") == "failed" or event.get("state") == "failed":
                return "broken", "Something is broken: " + event["line"]
        if waiting:
            return "waiting", "Waiting on you: " + waiting
        for event in latest.values():
            if event.get("stage_state") == "waiting_on_owner":
                return "waiting", "Waiting on you: " + event["line"]
        if any(job["state"] == "waiting" for job in jobs):
            return "waiting", "Waiting on you: a job is waiting for an answer."
        if releases:
            last = sorted(releases, key=lambda item: item["revision"])[-1]
            if last["state"] == "restored":
                return "reverted", "Reverted: the earlier version was put back."
            if last["state"] == "verified":
                return "verified", "Verified by stored evidence."
        pages = latest.get("pages")
        if pages is not None:
            if pages["step"] == "page.undo" and pages["state"] == "done" and pages.get("result_ref"):
                return "reverted", "Reverted: the earlier version was put back."
            if pages.get("stage_state") == "done" and pages.get("result_ref"):
                return "verified", "Verified by stored evidence."
        if any(event.get("stage_state") == "cancelled" for event in latest.values()):
            return "reverted", "Reverted: the work was cancelled."
        for event in events:
            if event["event_type"] == "step" and event["state"] == "done" and event.get("result_ref"):
                return "verified", "Verified by stored evidence."
        if campaign is None and not (events or alerts or releases or jobs):
            return "planned", "Nothing has started for this campaign yet."
        return "planned", "Planned, and nothing is done or verified yet."

    def _owner_state(self, owner, state, history, after):
        """First-time and returning owner states (F47-A1)."""
        if owner == "first_time":
            return {"owner": "first_time", "greeting": "Welcome. Here is where things stand.",
                    "since_last_visit": None, "quiet": False,
                    "note": "One recommendation, one reason and at most three choices."}
        changes = history["steps"] + history["releases"]
        since = changes if after else changes[-1:]
        quiet = state not in ("broken", "waiting")
        return {"owner": "returning", "greeting": "Welcome back. Here is what changed since your last visit.",
                "since_last_visit": since[-3:], "quiet": quiet,
                "note": "Nothing needs your attention right now." if quiet else "Something needs your attention."}

    # ---- up to three choices ------------------------------------------------------------------------------------
    def _choices(self, owner, state, recommendation, automatic, history):
        """At most three choices, in plain words. An automatic choice appears only under a verified
        current grant; evidence choices carry the evidence they come from; a returning owner is
        offered the way back when an earlier version exists."""
        primary = None
        if recommendation is not None:
            primary = {"id": "accept", "label": "Go ahead", "standing": "ask", "detail": recommendation["action"],
                       "needs": "your yes before anything changes", "action": None}
        elif state == "broken":
            primary = {"id": "repair", "label": "Fix what broke", "standing": "ask", "needs": "your yes", "action": None}
        elif state == "waiting":
            primary = {"id": "answer", "label": "Answer what is waiting", "standing": "waiting",
                       "needs": "your answer", "action": None}
        auto = None
        if automatic["available"]:
            auto = {"id": "automatic", "label": automatic["label"], "standing": "verified_grant",
                    "grant_id": automatic["grant_id"], "approval_id": automatic["approval_id"],
                    "action": automatic["action"], "inputs": dict(automatic["inputs"]),
                    "target": dict(automatic["target"]), "needs": "the current grant " + str(automatic["grant_id"])}
        why = None
        if recommendation is not None and recommendation.get("evidence"):
            why = {"id": "why", "label": "Show me why", "standing": "evidence",
                   "evidence": recommendation["evidence"], "action": None}
        undo = (owner == "returning" and state in ("verified", "broken")
                and (any(r.get("undo_point") is not None for r in history["page_revisions"])
                     or any(r.get("restore_ref") for r in history["releases"])))
        if state == "reverted":
            secondary = {"id": "keep", "label": "Keep the earlier version", "standing": "ask",
                         "needs": "nothing else changes", "action": None}
        elif undo:
            secondary = {"id": "undo", "label": "Put the earlier version back", "standing": "ask",
                         "needs": "your yes before anything goes live", "action": None}
        elif recommendation is not None:
            secondary = {"id": "keep", "label": "Keep mine", "standing": "ask", "needs": "nothing changes",
                         "action": None}
        else:
            secondary = None
        return [choice for choice in (primary, auto, why, secondary) if choice][:MAX_CHOICES]

    # ---- side-by-side previews -----------------------------------------------------------------------------------
    def previews(self, client_id: str, run_id: str) -> list:
        """Side by side: each page of the stored Destination with version A beside version B, drawn
        only from stored records. The one difference Version B names is shown with it; a page with no
        stored revision shows no version, never a made-up preview."""
        _named(client_id)
        destinations = self._find(client_id, "destination", run_id)
        if not destinations or self.store is None or not hasattr(self.store, "get"):
            return []
        rows = []
        for page in destinations[-1]["pages"]:
            versions, difference = {}, None
            for entry in page["versions"]:
                record_id = f"{run_id}:{page['page_key']}:{entry['version']}"
                record = self.store.get(client_id, "page_revision", record_id, revision=entry["revision"])
                if record is None:
                    continue
                body = records.check_shape("page_revision", record["body"])
                receipt = body.get("look_receipt") or {}
                versions[entry["version"]] = {"revision": entry["revision"], "page_id": entry["page_id"],
                                              "html_file": body["html_file"], "pictures": body["pictures"],
                                              "look_status": receipt.get("status"), "look_average": receipt.get("average"),
                                              "needs_look": body["needs_look"]}
                if entry["version"] == "B" and body.get("version_b"):
                    vb = body["version_b"]
                    difference = {"idea": vb["idea"], "reason": vb["reason"], "unchanged": vb["unchanged"]}
            rows.append({"page_key": page["page_key"], "state": page["state"], "address": page["address"],
                         "side_by_side": [version for version in ("A", "B") if version in versions],
                         "versions": versions, "difference": difference})
        return rows

    # ---- counts on demand ---------------------------------------------------------------------------------------
    def counts(self, client_id: str, run_id: str) -> dict:
        """Counts on demand, each with what it was divided by and where it came from (the Decision
        record F44 stored). Nothing stored reads 'not counted', never zero."""
        _named(client_id)
        decision = self._decision(client_id, run_id)
        if decision is None:
            return {"decision_id": None, "verdict": None, "figures": [], "evidence": None,
                    "note": "No verified counts yet. Nothing is shown as zero."}
        figures, numbers = [], decision.get("number_verdict")
        if numbers:
            source = f"decision:{decision['decision_id']}"
            for side in ("a", "b"):
                arm = numbers[side]
                figures.append(records.check_shape("figure", {
                    "name": f"version_{side}_rate", "value": arm["rate"], "count": arm["outcomes"],
                    "denominator": arm["visitors"], "currency": None, "source": source,
                    "note": f"version {side.upper()} rate"}))
            figures.append(records.check_shape("figure", {
                "name": "difference_points", "value": numbers["difference_points"], "count": None, "denominator": None,
                "currency": None, "source": source, "note": "percentage points"}))
            figures.append(records.check_shape("figure", {
                "name": "z", "value": numbers["z"], "count": None, "denominator": None,
                "currency": None, "source": source, "note": None}))
            low, high = numbers["interval_points"]
            for name, value in (("interval_low", low), ("interval_high", high)):
                figures.append(records.check_shape("figure", {
                    "name": name, "value": value, "count": None, "denominator": None, "currency": None,
                    "source": source, "note": "95% interval, percentage points"}))
        return {"decision_id": decision["decision_id"], "verdict": decision["verdict"], "figures": figures,
                "evidence": decision["evidence"],
                "note": None if numbers else "The decision says to wait or repair; its counts are not final yet."}

    # ---- change history -----------------------------------------------------------------------------------------
    def history(self, client_id: str, run_id: str, *, after: Optional[str] = None) -> dict:
        """Change history from stored records and events only: the stored steps that carry a result,
        the Release records and the stored page revisions. `after` limits the steps to those stored
        after the event id given."""
        _named(client_id)
        result = {"steps": [], "releases": [], "page_revisions": []}
        for event in self._events(client_id, run_id, after=after):
            if event["event_type"] == "step" and (event.get("result_ref") or event["step"] in CHANGE_STEPS):
                result["steps"].append({"at": event["occurred_at"], "step": event["step"], "state": event["state"],
                                        "line": event["line"], "result_ref": event.get("result_ref")})
        for release in self._find(client_id, "release", run_id):
            result["releases"].append({"release_id": release["release_id"], "revision": release["revision"],
                                       "state": release["state"], "before": release["before"]["page"],
                                       "after": release["after"]["page"], "restore_ref": release["restore_ref"]})
        for record in self._find(client_id, "page_revision", run_id):
            body = record["body"]
            result["page_revisions"].append({"record_id": record["record_id"], "page_key": body["page_key"],
                                             "version": body["version"], "revision": record["revision"],
                                             "html_file": body["html_file"], "undo_point": body["undo_point"],
                                             "needs_look": body["needs_look"]})
        return result

    # ---- automatic routing only under a verified current grant ---------------------------------------------------
    def automatic(self, client_id: str, run_id: str, *, approval_refs=(), binding_id: Optional[str] = None) -> dict:
        """Automatic routing is exposed only when F03's Authority returns a verified, current grant
        for `traffic_routing` on this run's test. Otherwise it is not available and no action is named."""
        _named(client_id)
        hidden = {"available": False, "grant_id": None, "approval_id": None, "action": None, "kind": "traffic_routing",
                  "object": None, "inputs": None, "target": None, "expires_at": None, "label": "Automatic routing"}
        campaign = self._campaign(client_id, run_id)
        if campaign is None:
            return {**hidden, "reason": "This campaign is not started yet, so there is nothing to route automatically."}
        if self.authority is None:
            return {**hidden, "reason": "No grant check is connected; nothing switches by itself."}
        experiments = self._find(client_id, "experiment", run_id)
        experiment = next((e for e in reversed(experiments) if e["state"] in ("planned", "collecting")), None)
        if experiment is None:
            return {**hidden, "reason": "No test is registered, so no automatic routing is offered."}
        binding = binding_id
        if binding is None:
            bindings = self._find(client_id, "binding")
            binding = bindings[-1]["binding_id"] if bindings else None
        if binding is None:
            return {**hidden, "reason": "No binding is named, so no grant can be checked."}
        now = records.time_text(self.now())
        object_ref = {"kind": "experiment", "id": experiment["experiment_id"], "revision": experiment["revision"]}
        command = records.check("command", {
            "schema_version": records.SCHEMA_VERSION, **{key: campaign[key] for key in records.SCOPE},
            "command_id": f"explain:{run_id}:automatic", "request_key": f"explain:{run_id}:automatic",
            "source_channel": "chat", "principal": {"kind": "owner", "id": "owner-1"}, "binding_id": binding,
            "action": "split.start", "target": {"kind": "experiment", "id": experiment["experiment_id"]},
            "expected_revision": experiment["revision"], "inputs": {"experiment_id": experiment["experiment_id"]},
            "approval_refs": list(approval_refs)})
        try:
            grant = records.check_shape("grant", self.authority.check(command, "traffic_routing", object_ref))
        except (interfaces.NotAuthorized, interfaces.NotAvailable, records.ContractError) as exc:
            return {**hidden, "reason": f"No verified current grant: {exc}"}
        if (grant["client_id"], grant["kind"], grant["object"]) != (client_id, "traffic_routing", object_ref):
            return {**hidden, "reason": "The grant does not cover this campaign's routing."}
        if grant["expires_at"] <= now:
            return {**hidden, "reason": "The grant has run out."}
        return {"available": True, "grant_id": grant["grant_id"], "approval_id": grant["approval_id"],
                "action": grant["action"], "kind": "traffic_routing", "object": object_ref,
                "inputs": {"experiment_id": experiment["experiment_id"]}, "target": object_ref,
                "expires_at": grant["expires_at"], "label": "Use my approved routing",
                "reason": f"Under your current grant {grant['approval_id']}, only the action you approved runs, until {grant['expires_at']}."}

    # ---- carrying out the choice the owner picked (F09) ----------------------------------------------------------
    def submit_choice(self, command: dict, choice_id: str, **view_kwargs) -> dict:
        """Carry out the owner's chosen option through F09's dispatcher and return its checked Result.
        Only a choice that names an action (the automatic routing under a verified grant) is
        submitted. Any other choice is a question for the owner: nothing runs from it, and the
        Result says so."""
        records.check("command", command)
        if self.dispatcher is None:
            raise interfaces.NotAvailable("no dispatcher is connected")
        at = records.time_text(self.now())
        found = self.view(command["client_id"], command["run_id"], **view_kwargs)
        choice = next((item for item in found["choices"] if item["id"] == choice_id), None)
        if choice is None:
            return records.result_for(command, "refused", "There is no such choice.", at, failure_code="invalid_input",
                                      recovery_action="Pick one of the choices shown.")
        if not choice.get("action"):
            return records.result_for(command, "refused", "This choice needs your answer; nothing runs from it by itself.",
                                      at, failure_code="not_authorized", retry="after_owner",
                                      recovery_action="Give the action you want done, or answer what is waiting.")
        asked = records.check("command", {
            **command, "action": choice["action"], "inputs": dict(choice["inputs"]),
            "approval_refs": [choice["approval_id"]],
            "target": {"kind": choice["target"]["kind"], "id": choice["target"]["id"]},
            "expected_revision": choice["target"]["revision"]})
        return self.dispatcher.submit(asked)

"""Fixtures for the F45 tests: F01 stand-ins, real F39 History and F46 Recovery, a fake Skill 6.

Standard library only. No network (the page reader is a fake), no browser, no model, no credential.
"""
from __future__ import annotations

import copy
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parents[1]
for folder in (str(SKILL), str(HERE)):
    if folder not in sys.path:
        sys.path.insert(0, folder)

from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.interfaces import NotAvailable, Refusal  # noqa: E402
from ufa.experiments.finish import Finish  # noqa: E402
from ufa.releases.history.history import History  # noqa: E402
from ufa.releases.restore import recovery as f46  # noqa: E402

NOW = datetime(2026, 12, 22, 14, 30, tzinfo=timezone.utc)
CUTOFF = "2026-12-22T14:00:00Z"
STARTED_AT = "2026-12-08T00:00:00Z"
CODE = {"A": "<section data-v='a'>Start the class with version A</section>",
        "B": "<section data-v='b'>Start the class with version B</section>"}
FORM_ID = "form-1"
SCRIPTS = ["ua-track-1"]
VERSION_B = {
    "idea": "B0",
    "reason": "The second angle speaks to time, not money.",
    "number_to_move": "registration",
    "unchanged": ["the look", "the form", "every picture"],
    "file": "runs/run-a/solo/version-b.json",
    "sha256": "0" * 64,
}
PAGE_IDS = {"A": "page-1", "B": "page-2"}


def ex(name, **changes):
    return contract_tests.example(name, **changes)


def shape(name, **changes):
    return contract_tests.shape(name, **changes)


def page_body(version, *, html_file, paste_ready_file, page_key="solo", form_id=FORM_ID,
              scripts=SCRIPTS, **changes):
    body = copy.deepcopy(shape("page_revision"))
    body.update(page_key=page_key, version=version, html_file=html_file, paste_ready_file=paste_ready_file,
                form_id=form_id, scripts=list(scripts), destination_id="destination-1",
                version_b=copy.deepcopy(VERSION_B) if version == "B" else None, needs_look=False)
    body.update(changes)
    return records.check_shape("page_revision", body)


def decision_record(experiment, verdict="recommend_b", *, decision_id="decision-1", winner=None, **changes):
    base = copy.deepcopy(ex("decision"))
    numbers = copy.deepcopy(base["number_verdict"])
    if verdict == "recommend_b":
        numbers.update(winner="B", difference_points=6.0, z=3.34)
    elif verdict == "keep_a":
        numbers.update(winner="A", difference_points=-6.0, z=-3.34)
    elif verdict == "inconclusive":
        numbers.update(winner=None, difference_points=1.0, z=0.5)
    else:
        numbers = None
    if winner is not None:
        if numbers is None:
            numbers = copy.deepcopy(base["number_verdict"])
        numbers["winner"] = winner
    base.update(
        **{key: experiment[key] for key in records.SCOPE},
        decision_id=decision_id, experiment_id=experiment["experiment_id"],
        page_key=experiment["route"]["page_key"], idea=experiment["version_b"]["idea"],
        page_kind=experiment["page_kind"], visitor_temperature=experiment["visitor_temperature"],
        metric=experiment["outcome"]["metric"], verdict=verdict, number_verdict=numbers,
        reason=f"The recorded verdict is {verdict}.", cutoff=CUTOFF, decided_at=records.time_text(NOW))
    base.update(changes)
    return records.check("decision", base)


def split_run_record(experiment, *, page_ids=None, **changes):
    body = {"experiment_id": experiment["experiment_id"], "page_key": experiment["route"]["page_key"],
            "page_ids": dict(page_ids or PAGE_IDS), "allocation": "even",
            "control_traffic": 50, "variant_traffic": 50, "route": copy.deepcopy(experiment["route"]),
            "started_at": STARTED_AT, "source": "convert_and_flow"}
    body.update(changes)
    return records.new("stored_record", **{key: experiment[key] for key in records.SCOPE},
                       kind="split_run", record_id=f"{experiment['run_id']}:{experiment['experiment_id']}",
                       revision=1, body=body)


def method_proof(experiment, **changes):
    body = {"verified": True, "proven_live": True, "restore_verified": True,
            "method": "independent stop-and-restore proof", "verified_by": "independent-checker",
            "expires_at": "2027-01-01T00:00:00Z"}
    body.update(changes)
    return records.new("stored_record", **{key: experiment[key] for key in records.SCOPE},
                       kind="finish_method_proof", record_id=f"{experiment['run_id']}:{experiment['experiment_id']}",
                       revision=1, body=body)


UNSET = object()


class RecordingLedger(stand_ins.LearningLedgerStandIn):
    """F01's learning ledger, also recording every add and next_idea request."""

    def __init__(self, *, next_idea_answer=UNSET, fail_add=False):
        super().__init__()
        self.added, self.next_requests = [], []
        self.next_idea_answer, self.fail_add = next_idea_answer, fail_add

    def add(self, decision):
        if self.fail_add:
            raise NotAvailable("the client's learning ledger file cannot be written")
        super().add(decision)
        self.added.append(copy.deepcopy(decision))

    def next_idea(self, client_id, page_kind, visitor_temperature, *, not_possible=()):
        self.next_requests.append((client_id, page_kind, visitor_temperature, tuple(not_possible)))
        if self.next_idea_answer is not UNSET:
            return self.next_idea_answer
        return super().next_idea(client_id, page_kind, visitor_temperature, not_possible=not_possible)


class FakeSkill06:
    """The Skill 6 adapter stand-in for the split finish, put-back and publish calls."""

    def __init__(self, world, *, behavior="done"):
        self.world, self.behavior, self.calls, self.held = world, behavior, [], True

    def holds(self, command, page_key, version, page_id):
        return self.held

    def handle(self, command):
        records.check("command", command)
        self.calls.append(copy.deepcopy(command))
        at = records.time_text(self.world.now())
        action = command["action"]
        if action == "convert_flow.split_step":
            inputs = command["inputs"]
            if inputs["operation"] != "funnels.split_finish":
                return records.result_for(command, "refused", "Unsupported split operation.", at,
                                          failure_code="invalid_input", recovery_action="Use funnels.split_finish only.")
            op_inputs = inputs["operation_inputs"]
            if self.behavior == "refuses":
                return records.result_for(command, "failed", "Skill 6 refused the split finish.", at,
                                          failure_code="provider_refused", retry="after_reconcile",
                                          recovery_action="Read what Skill 6 recorded.")
            if self.behavior == "unknown":
                return records.result_for(command, "unknown", "Skill 6 did not answer.", at)
            if self.behavior == "by_hand":
                steps = op_inputs.get("by_hand") or [
                    "Skill 6 needs the approved capture: open the split step overview, end the split keeping the chosen version, confirm, reload and send the result."
                ]
                return records.result_for(command, "done", "Skill 6 needs the by-hand step.", at,
                                          details={"objects": [], "receipt": None, "by_hand": list(steps)})
            if self.behavior == "done_no_kept":
                objects = [{"kind": "page", "id": "page-9"}]
            elif self.behavior == "done_no_objects":
                objects = []
            else:
                kept = op_inputs["variant_page_id" if op_inputs["keep"] == "B" else "control_page_id"]
                objects = [{"kind": "page", "id": kept},
                           {"kind": "experiment", "id": command["target"]["id"]}]
            return records.result_for(command, "done", "Skill 6 stopped the split and kept the version.", at,
                                      details={"objects": objects, "receipt": "runs/run-a/skill06/receipts/finish.json",
                                               "by_hand": []})
        if action == "page.put_back":
            inputs = command["inputs"]
            return records.result_for(command, "done", "Put the earlier revision's blocks back.", at,
                                      details={"page_key": inputs["page_key"], "version": inputs["version"],
                                               "revision": inputs["revision"], "page_id": inputs["page_id"],
                                               "blocks": [{"name": "solo-b01", "place": 1, "bytes": 9000,
                                                           "sha256": "0" * 64,
                                                           "receipt": "runs/run-a/solo/b01-receipt.json"}]})
        if action == "page.publish":
            inputs = command["inputs"]
            return records.result_for(command, "done", "Published the page.", at,
                                      details={"page_key": inputs["page_key"], "version": inputs["version"],
                                               "revision": inputs["revision"], "page_id": inputs["page_id"],
                                               "address": "https://www.example.com/solo", "read_back_at": at})
        return records.result_for(command, "refused", "This is not something this part can do.", at,
                                  failure_code="unsupported", recovery_action="Ask for it in another way.")


class FakePage:
    """The live page read-back a test answers; never a network call."""

    def __init__(self):
        self.served, self.ok, self.status, self.calls, self.bot_check = "", True, 200, [], False

    def __call__(self, url):
        self.calls.append(url)
        if not self.ok:
            return {"ok": False, "status": self.status, "seconds": 0.1, "body": "",
                    "error": f"HTTP {self.status}", "address": url, "bot_check": self.bot_check}
        return {"ok": True, "status": self.status, "seconds": 0.1, "body": self.served,
                "error": None, "address": url}


class World:
    """One client's engine store, host, approvals, real F39 History and F46 Recovery, fake Skill 6 and Finish."""

    def __init__(self, test, *, client_id="client-a", run_id="run-a", decision_verdict="recommend_b",
                 decision_id="decision-1", store_decision=False, split_run=True, split_changes=None, capture=True,
                 ledger=None, skill06_behavior="done", serve="B", destination_changes=None,
                 solo_page_changes=None, experiment_changes=None, page_ids=None, with_pages=True,
                 base_pages=None, page_body_changes=None):
        self.test = test
        self.client_id, self.run_id = client_id, run_id
        self.tmp = tempfile.TemporaryDirectory(prefix="f45-")
        test.addCleanup(self.tmp.cleanup)
        self.now = stand_ins.Clock(NOW)
        self.host = stand_ins.OpenClawHostStandIn(self.tmp.name, view="up")
        self.reporter = stand_ins.StageReporterStandIn()
        self.store = stand_ins.StoreStandIn(host=self.host, now=self.now, stage_reporter=self.reporter)
        self.store.put("campaign", ex("campaign", client_id=client_id, run_id=run_id))

        ids = dict(PAGE_IDS)
        ids.update(page_ids or {})
        self.page_ids = ids
        destination = ex("destination", client_id=client_id, run_id=run_id)
        for page in destination["pages"]:
            if page["page_key"] == "solo":
                for slot in page["versions"]:
                    slot["page_id"] = ids[slot["version"]]
                if solo_page_changes:
                    page.update(copy.deepcopy(solo_page_changes))
        if destination_changes:
            destination.update(destination_changes)
        self.destination = records.check("destination", destination)
        self.store.put("destination", self.destination)

        self.codes = dict(CODE)
        html = {
            "A": self.host.keep_file(client_id, run_id, "solo/A/r1.html", CODE["A"].encode("utf-8")),
            "B": self.host.keep_file(client_id, run_id, "solo/B/r1.html", CODE["B"].encode("utf-8")),
        }
        paste = {
            "A": self.host.keep_file(client_id, run_id, "solo/A/r1-paste.html", CODE["A"].encode("utf-8")),
            "B": self.host.keep_file(client_id, run_id, "solo/B/r1-paste.html", CODE["B"].encode("utf-8")),
        }
        self.bodies = {}
        if with_pages:
            bodies = copy.deepcopy(base_pages) if base_pages else {
                "A": page_body("A", html_file=html["A"], paste_ready_file=paste["A"]),
                "B": page_body("B", html_file=html["B"], paste_ready_file=paste["B"]),
            }
            if page_body_changes:
                for version, changes in page_body_changes.items():
                    bodies[version].update(copy.deepcopy(changes))
            for version in ("A", "B"):
                bodies[version] = records.check_shape("page_revision", bodies[version])
                body = copy.deepcopy(bodies[version])
                self.bodies[version] = body
                self.store.put("page_revision", stand_ins.stored(
                    "page_revision", body, record_id=f"{run_id}:solo:{version}", revision=1,
                    client_id=client_id, run_id=run_id))

        experiment = ex("experiment", client_id=client_id, run_id=run_id, state="collecting",
                        old_route=ids["A"], new_route=ids["B"])
        if experiment_changes:
            experiment.update(experiment_changes)
        self.experiment = records.check("experiment", experiment)
        self.store.put("experiment", self.experiment)

        if split_run:
            changes = {"page_ids": dict(ids)}
            changes.update(split_changes or {})
            self.store.put("split_run", split_run_record(self.experiment, **changes))

        self.keep_step(self.experiment, capture)

        self.approvals = stand_ins.ApprovalsStandIn(now=self.now)
        self.authority = stand_ins.AuthorityStandIn(self.approvals, store=self.store, now=self.now)
        self.ledger = ledger if ledger is not None else RecordingLedger()
        self.skill06 = FakeSkill06(self, behavior=skill06_behavior)
        self.history = History(self.store, self.host, self.now)
        self.page = FakePage()
        if serve is not None:
            self.serve(serve)
        self.recovery = f46.Recovery(
            self.store, self.host, authority=self.authority, skill06=self.skill06, history=self.history,
            stage_reporter=self.reporter, now=self.now, http_get=self.page)
        self.finish = Finish(
            self.store, self.host, self.now, authority=self.authority, history=self.history,
            skill06=self.skill06, recovery=self.recovery, learning_ledger=self.ledger, http_get=self.page)
        self.decision = None
        if store_decision:
            self.give_decision(decision_verdict, decision_id)

    # ---- page serving and read-back -----------------------------------------------------------------
    def served(self, version):
        code = self.codes[version]
        return (f"<html><body>{code}<form id='{FORM_ID}'></form>"
                f"<script>{SCRIPTS[0]}</script></body></html>")

    def serve(self, version):
        self.page.served = self.served(version)
        return self.page.served

    # ---- approvals and commands ---------------------------------------------------------------------
    def approve(self, *, approval_id="approval-1", action="split.finish", kind="traffic_routing",
                status="approved", object_ref=None, expires_at="2027-01-01T00:00:00Z",
                client_id=None, location_id="location-a", run_id=None, plan="Stop the split and keep the winner."):
        experiment = self.store.get(client_id or self.client_id, "experiment", "experiment-1")
        object_ref = object_ref or {"kind": "experiment", "id": "experiment-1",
                                    "revision": experiment["revision"]}
        request = {"kind": kind, "action": action, "object": object_ref,
                   "plan": plan,
                   "audience": "Solo owners who clicked the ad", "amount": None,
                   "expires_at": expires_at,
                   "undo": "The losing version's stored revision goes back in through F46."}
        decided = status == "approved"
        approval = records.check_shape("approval", {
            "approval_id": approval_id, "client_id": client_id or self.client_id,
            "location_id": location_id, "run_id": run_id or self.run_id, "request": request,
            "status": status,
            "decided_by": {"kind": "owner", "id": "owner-1"} if decided else None,
            "decided_at": records.time_text(self.now()) if decided else None,
            "decided_in": "chat" if decided else None})
        self.approvals.plant(approval)
        return approval

    def command(self, action, inputs, *, expected_revision=None, approval_refs=None,
                command_id="command-1", request_key="request-1", client_id=None, run_id=None):
        who = client_id or self.client_id
        experiment = self.store.get(who, "experiment", inputs.get("experiment_id", "experiment-1"))
        base = ex("command")
        base.update(
            client_id=who, workspace_id="workspace-a", location_id="location-a",
            run_id=run_id or self.run_id, command_id=command_id, request_key=request_key,
            action=action, target={"kind": "experiment", "id": inputs.get("experiment_id", "experiment-1")},
            expected_revision=(experiment["revision"] if experiment else 0) if expected_revision is None else expected_revision,
            inputs=copy.deepcopy(inputs), approval_refs=list(approval_refs or []))
        return records.check("command", base)

    def give_decision(self, verdict="recommend_b", decision_id="decision-1"):
        record = decision_record(self.experiment, verdict, decision_id=decision_id)
        self.store.put("decision", record)
        self.decision = record
        return record

    def end_inputs(self, cutoff=CUTOFF, experiment_id="experiment-1"):
        return {"experiment_id": experiment_id, "cohort_cutoff": cutoff}

    def end(self, cutoff=CUTOFF, experiment_id="experiment-1", **command_more):
        return self.finish.handle(self.command("finish.end", self.end_inputs(cutoff, experiment_id), **command_more))

    def operator_required(self, keep="B", experiment_id="experiment-1", **command_more):
        return self.finish.handle(self.command(
            "finish.operator_required", {"experiment_id": experiment_id, "keep": keep}, **command_more))

    def promote_inputs(self, **more):
        base = {"experiment_id": "experiment-1",
                "keep": "B" if (self.decision and self.decision["verdict"] == "recommend_b") else "A",
                "decision_id": self.decision["decision_id"] if self.decision else "decision-1",
                "release_id": "release-1", "baseline_revision": 1, "challenger_revision": 1}
        base.update(more)
        return base

    def ready(self, *, cutoff=CUTOFF, verdict="recommend_b", decision_id=None, keep=None, decide=True,
              **promote_more):
        """Freeze the cohort, give the traffic yes for the new revision, store the decision and serve the kept version."""
        result = self.end(cutoff)
        self.approve()
        if decide:
            self.give_decision(verdict, decision_id or "decision-1")
        chosen = keep if keep is not None else ("B" if (self.decision and self.decision["verdict"] == "recommend_b") else "A")
        self.serve(chosen)
        self._promote_more = promote_more
        self._keep = chosen
        return result

    def promote(self, *, approved=True, command_id="command-2", request_key="request-2", **more):
        args = dict(getattr(self, "_promote_more", {}))
        args.update({k: v for k, v in more.items() if k not in ("client_id", "run_id")})
        if "keep" not in args:
            args["keep"] = getattr(self, "_keep", "B")
        inputs = self.promote_inputs(**args)
        command = self.command("finish.promote", inputs,
                               approval_refs=["approval-1"] if approved else [],
                               command_id=command_id, request_key=request_key,
                               client_id=more.get("client_id"), run_id=more.get("run_id"))
        return self.finish.handle(command)

    def keep_step(self, experiment, capture=True):
        """What the installs and an approved capture session leave in the store before a finish."""
        run_id = experiment["run_id"]
        kept = {"skill06_current": (f"{run_id}:solo:A", {"funnel_id": "funnel-1", "funnel_name": "Evening class"}),
                "funnel_step": (f"{run_id}:solo", {"step_id": "step-1", "page_name": "Solo owners"})}
        if capture:
            self.host.keep_file(experiment["client_id"], run_id, f"split/{experiment['experiment_id']}/split-finish-capture.json", b"{}")
        for kind, (record_id, body) in kept.items():
            self.store.put(kind, records.new("stored_record", **{key: experiment[key] for key in records.SCOPE}, kind=kind,
                                             record_id=record_id, revision=1, body=body))

    def add_client(self, client_id="client-b", run_id="run-a", *, decision_verdict="recommend_b",
                   decision_id="decision-1"):
        """Add a second client's own records to the same store, for the two-client tests."""
        self.store.put("campaign", ex("campaign", client_id=client_id, run_id=run_id))
        self.store.put("destination", records.check("destination",
                                                   ex("destination", client_id=client_id, run_id=run_id)))
        for version in ("A", "B"):
            code = CODE[version]
            html = self.host.keep_file(client_id, run_id, f"solo/{version}/r1.html", code.encode("utf-8"))
            paste = self.host.keep_file(client_id, run_id, f"solo/{version}/r1-paste.html", code.encode("utf-8"))
            body = page_body(version, html_file=html, paste_ready_file=paste)
            self.store.put("page_revision", stand_ins.stored(
                "page_revision", body, record_id=f"{run_id}:solo:{version}", revision=1,
                client_id=client_id, run_id=run_id))
        experiment = records.check("experiment", ex(
            "experiment", client_id=client_id, run_id=run_id, state="collecting",
            old_route="page-1", new_route="page-2"))
        self.store.put("experiment", experiment)
        self.store.put("split_run", split_run_record(experiment))
        decision = decision_record(experiment, decision_verdict, decision_id=decision_id)
        self.store.put("decision", decision)
        self.keep_step(experiment)
        return experiment

    # ---- inspection helpers -------------------------------------------------------------------------
    def latest(self, kind, record_id, client_id=None):
        return self.store.get(client_id or self.client_id, kind, record_id)

    def raw_state(self):
        return copy.deepcopy(self.store._state)

    def skill_split_calls(self):
        return [call for call in self.skill06.calls if call["action"] == "convert_flow.split_step"]

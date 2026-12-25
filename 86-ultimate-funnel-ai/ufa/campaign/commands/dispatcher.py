"""The one dispatcher: chat, the command line and a queued Command Center action all end here.

    dispatcher = Dispatcher(store, now, host=..., access=..., authority=..., work_orders=...,
                            modules=[history, approvals, ...], next_step=plan)
    result = dispatcher.submit(command)

`next_step(command, result, campaign)` says what comes after a finished command: None, or the arguments
of `hand_over` (step, action, inputs, doer, department). It is asked in do_it_for_me only.
"""
from __future__ import annotations

import re
from datetime import timedelta
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from ufa.campaign.handoffs.sop07 import finished_by
from ufa.core.contracts import records, tables, validate
from ufa.core.contracts.interfaces import Conflict, LostLease, NotAvailable, Refusal
from ufa.studio import registry as studio_registry

from . import events, ideas, recall
from .own_actions import OwnActions

FINAL = ("done", "refused", "failed", "cancelled")
LEASE_SECONDS = 1800
STUCK_AFTER = timedelta(minutes=30)
SAY_GO = "Say go and I will do the next step."
TASK_ID_LINE = re.compile(r"(?im)^\W*task id:")
RETRY = {"not_authorized": "after_owner", "stale_revision": "after_fresh_diff"}
# After which command comes which, for an owner who drives. Only what is registered is listed.
AFTER = {
    "offer.read_profile": ("offer.scan_page", "ads.propose"), "offer.scan_page": ("ads.propose", "page.build"),
    "ads.propose": ("ads.choose",), "ads.choose": ("ads.write",), "ads.write": ("picture.make", "page.build"),
    "picture.make": ("picture.collect",), "picture.collect": ("picture.store",), "picture.store": ("page.build", "ads.draft"),
    "page.build": ("page.change_by_asking", "page.install"), "page.build_version_b": ("page.install", "test.register"),
    "page.change_text": ("page.undo", "page.install"), "page.undo": ("page.change_text", "page.install"),
    "page.change_by_asking": ("page.change_text",), "page.install": ("form.build", "approval.ask"),
    "form.build": ("follow_up.write",), "follow_up.write": ("follow_up.draft",), "follow_up.draft": ("approval.ask",),
    "test.register": ("split.start",), "split.start": ("split.read_numbers",), "split.read_numbers": ("split.finish",),
}
START = ("page.build", "ads.propose")


def present_revision(store, client_id, target):
    """The revision a target stands at now: 0 when it is not in the store or lives with its provider."""
    kind = records.TARGET_RECORDS.get(target["kind"])
    current = store.get(client_id, kind, target["id"]) if kind else None
    return current["revision"] if current else 0


def target_of(action, run_id, inputs):
    """What a stored step changes, worked out again from its inputs."""
    if "request" in inputs:
        return {name: inputs["request"]["object"][name] for name in ("kind", "id")}
    kind = tables.actions().get(action, {"example": {"target": {"kind": "campaign"}}})["example"]["target"]["kind"]
    if kind == "page":
        version = inputs.get("version") or ("B" if action == "page.build_version_b" else "A")
        return {"kind": kind, "id": f"{run_id}:{inputs['page_key']}:{version}"}
    return {"kind": kind, "id": inputs.get(f"{kind}_id") or (f"{run_id}:{inputs['page_key']}" if "page_key" in inputs else run_id)}


class Dispatcher(OwnActions):
    module = "dispatcher"

    def __init__(self, store, now, *, host=None, access=None, authority=None, work_orders=None, modules: Iterable[Any] = (),
                 next_step: Optional[Callable[[Dict, Dict, Dict], Optional[Dict]]] = None, move=None):
        self.store, self.now, self.host, self.access = store, now, host, access
        self.authority, self.work_orders, self.next_step, self.move = authority, work_orders, next_step, move
        modules = list(modules)
        # A studio module that declares its own commands answers those, not the table's actions; F39's history
        # keeps the name "history" even when F69's PageHistory is passed beside it.
        self.modules = {module.module: module for module in modules if not callable(getattr(module, "register", None))}
        self._handlers: Dict[str, Callable] = {}
        self._inputs: Dict[str, Dict] = {}
        self._no_model: List[str] = []
        own = self.own_actions()
        for name, action in tables.actions().items():
            handler = own.pop(name, None) or getattr(self.modules.get(action["module"]), "handle", None)
            if handler or action["no_model"]:
                self.register(name, action["inputs"], handler or self._not_here, no_model=action["no_model"])
        for name, (schema, handler) in own.items():
            self.register(name, schema, handler)
        studio_registry.register_all(self, modules)

    # ---- the registry ----------------------------------------------------------------------------------
    def register(self, action, input_schema, handler, *, no_model=False):
        if action in self._handlers:
            raise Conflict(f"the action {action!r} is already registered")
        validate._known(input_schema, action)  # a rule this engine cannot check is refused, not skipped
        self._handlers[action], self._inputs[action] = handler, input_schema
        if no_model:
            self._no_model.append(action)

    def no_model_commands(self) -> Tuple[str, ...]:
        return tuple(self._no_model)

    def _not_here(self, command):
        raise NotAvailable("The part that does this is not set up on this machine.")

    # ---- one command -------------------------------------------------------------------------------------
    def at(self):
        return records.time_text(self.now())

    def refuse(self, command, code, message, recovery="Ask for it in another way."):
        return records.result_for(command, "refused", events.line(message), self.at(), failure_code=code,
                                  retry=RETRY.get(code, "never"), recovery_action=recovery)

    def submit(self, command):
        records.check("command", command)
        client_id, action = command["client_id"], command["action"]
        campaign = self.store.get(client_id, "campaign", command["run_id"])
        if campaign and any(command[name] != campaign[name] for name in records.SCOPE):
            return self.refuse(command, "conflict", "This campaign belongs to another account, so nothing was done.")
        if self.move is not None:
            try:
                self.move.require_writable(client_id, command["run_id"])
            except Refusal as exc:
                return self._refused_at_the_door(command, self.refuse(command, "conflict", str(exc), "Open this campaign on the side it moved to."))
        if action not in self._handlers:
            return self._refused_at_the_door(command, self.refuse(command, "unsupported", "I do not know how to do that."))
        broken = validate.problems(command["inputs"], self._inputs[action], "actions.json", "inputs")
        if broken:
            raise records.ContractError("command", broken)
        earlier = self.store.begin_command(command)
        if earlier:
            new = earlier["state"] == "refused" and earlier != self.store.result_of(client_id, command["request_key"])
            return self._refused_at_the_door(command, earlier) if new else earlier
        self._step(command, "now", f"{self.words(action)}: started.")
        result = self._carry_out(command)
        campaign = self.store.get(client_id, "campaign", command["run_id"])
        saved = recall.step(action, command["inputs"], self._inputs[action]) if self._may_be_recalled(command, result) else None
        result = self._with_next(command, result, campaign, saved)
        self.store.finish_command(result)
        with self.store.transaction(client_id):
            self._ended(command, result)
            for card in events.cards(self.store, command, result, self.at(), self._origin(command)) if campaign else ():
                self.store.emit(card)
            if saved:
                recall.remember(self.store, command, saved)
        if result["state"] == "done" and campaign:
            self._end_its_job(command, result)
            self._go_on(command, result, campaign)
        self.store.deliver(client_id)
        return result

    handle = submit

    def words(self, action):
        return tables.actions().get(action, {}).get("words", action)

    def _carry_out(self, command):
        # A module's own events do not name the command's origin, so the emitter is told it while the command runs.
        outer = self.store.origin
        self.store.origin = command.get("origin") or outer
        try:
            ideas.check(command, self.modules.get("approvals"), self.store)
            return records.check("result", self._handlers[command["action"]](command))
        except Refusal as why:
            return self.refuse(command, why.code, why, "Put right what is named here, then ask again.")
        except Exception:  # noqa: BLE001  it may already have sent something, so nobody may just try again
            return records.result_for(command, "unknown", "It stopped half way and I do not know how far it came.", self.at())
        finally:
            self.store.origin = outer

    def _may_report(self, command):
        """False when this side no longer writes the campaign, so no event is written for it either."""
        try:
            if self.move is not None:
                self.move.require_writable(command["client_id"], command["run_id"])
        except Refusal:
            return False
        return True

    def _refused_at_the_door(self, command, result):
        if self._may_report(command):
            self._step(command, "now", f"{self.words(command['action'])}: asked for.", step=events.INSTRUCTION)
            self._ended(command, result, step=events.INSTRUCTION)
        self.store.deliver(command["client_id"])
        return result

    # ---- what is reported -----------------------------------------------------------------------------------
    def _origin(self, scope):
        campaign = self.store.get(scope["client_id"], "campaign", scope["run_id"]) or {}
        return scope.get("origin") or campaign.get("origin")

    def _step(self, command, state, text, *, step=None, **more):
        if not self.store.get(command["client_id"], "campaign", command["run_id"]):
            return None  # no view can take an event of a campaign that does not exist, and it would hold up the queue
        step = step or events.STEP_OF.get(command["action"], events.INSTRUCTION)
        return self.store.emit(events.build("step_event", command, self.at(), self._origin(command), command["command_id"],
                                            event_type="step", step=step, state=state, line=events.line(text), **more))

    def _ended(self, command, result, *, step=None, queued=None):
        """The one step event at a command's end. A queued command is named in it once its outcome is final."""
        more, state = {}, {"done": "done", "refused": "failed", "failed": "failed", "cancelled": "failed"}.get(result["state"], "waiting")
        if (command["source_channel"] == "command_center" if queued is None else queued) and result["state"] in FINAL:
            more.update(command_id=command["command_id"], command_outcome="done" if state == "done" else "refused")
        if result["state"] == "done" and result["evidence"]:
            more["result_ref"] = result["evidence"]
        if command["action"] == "approval.ask" and result["details"].get("status") == "pending":
            request = command["inputs"]["request"]
            step = "page.approve" if request["object"]["kind"] == "page" else events.STEP_OF.get(request["action"], events.INSTRUCTION)
            state, more["approval_id"] = "waiting", result["details"]["approval_id"]
        elif result["state"] == "refused" and result["details"].get("by_hand"):
            state = "waiting"  # nothing broke: the next click is the owner's
        return self._step(command, state, result["message"], step=step, **more)

    def report(self, command, result):
        """Tell Command Center what came of a queued command, once. An unknown outcome stays pending."""
        if result["state"] in FINAL and not self.reported(command) and self._may_report(command):
            self._ended(command, result, step=events.INSTRUCTION, queued=True)

    def reported(self, command):
        return any(e.get("command_id") == command["command_id"] for e in self.store.events(command["client_id"], command["run_id"]))

    # ---- what can be done next -------------------------------------------------------------------------------
    def _may_be_recalled(self, command, result):
        action = command["action"]
        return (action in tables.actions() and action not in self._no_model and recall.verified(result)
                and bool(recall.step(action, command["inputs"], self._inputs[action])["inputs"]))

    def _with_next(self, command, result, campaign, saved):
        if result["state"] != "done":
            return result
        offers = list(result.get("next_actions", []))
        if not offers and campaign and campaign["working_mode"] == "drive_it_myself":
            names = [n for n in AFTER.get(command["action"], START) if n in self._handlers][:2]
            offers = [{"action": n, "label": self.words(n)} for n in names] + [{"action": "campaign.set_mode", "label": "You do it for me"}]
        if saved and len(recall.successes(self.store, command["client_id"], recall.recipe_id(saved))) == 1:
            offers.append({"action": "recipe.keep", "label": "Keep this way of doing it for next time"})
        return records.check("result", {**result, "next_actions": offers}) if offers else result

    def _go_on(self, command, result, campaign):
        """do_it_for_me: write the step after this one as due. It stops where the owner's yes is needed."""
        if (not self.next_step or campaign["working_mode"] != "do_it_for_me" or result["details"].get("status") == "pending"
                or command["action"] in ("approval.act", "campaign.go", "campaign.stop")):
            return
        try:
            after = self.next_step(command, result, campaign)
            if after:
                self.hand_over(command["client_id"], command["run_id"], origin=self._origin(command), **after)
        except Exception as why:  # noqa: BLE001  the command itself is done; its Result stands
            reason = why if isinstance(why, (Refusal, records.ContractError)) else "the plan for it broke"
            self._step(command, "failed", f"The next step could not be set up: {reason}", step=events.INSTRUCTION)

    # ---- due steps --------------------------------------------------------------------------------------------
    def hand_over(self, client_id, run_id, step, action, inputs, *, doer, department=None, origin=None):
        """Write one due step through K06, which also posts the one card. None: the owner is driving.
        A step carries no yes, and its account, target and revision are looked up when it runs."""
        campaign = self.store.get(client_id, "campaign", run_id)
        if not campaign or action not in self._handlers:
            raise Refusal(f"there is no campaign for this step, or nothing here does {action!r}")
        if campaign["working_mode"] != "do_it_for_me":
            return None
        broken = validate.problems(inputs, self._inputs[action], "actions.json", "inputs")
        if broken:
            raise records.ContractError("job", broken)
        if list(records._secrets(inputs)):
            raise Refusal("a saved step never carries a credential or a private answer")
        if TASK_ID_LINE.search("\n".join(_texts(inputs))):
            raise Refusal("a hand-over is written fresh; this one carries the Task ID line of an earlier card")
        if not self.work_orders:
            raise NotAvailable("nothing on this machine keeps the due steps")
        origin = origin or campaign.get("origin")
        job = self._not_stopped(self.work_orders.queue_step(campaign, step, action, inputs, doer=doer, department=department, origin=origin))
        if job["state"] != "queued":
            return records.check_shape("work_order", {"posted": False, "card_ref": None, "job_id": job["job_id"], "reason": f"This step is already {job['state']}."})
        order = self.work_orders.post_work_order(campaign, job)
        if doer == "agent" and not order["posted"]:
            self._once("go", job, "waiting", SAY_GO, SAY_GO)
        return order

    def _not_stopped(self, job):
        """A step stopped when the owner took over gets a new row when it is due again; K06 only knows the old one."""
        same = [j for j in self.store.jobs(job["client_id"], job["run_id"])
                if j["request_key"] == job["request_key"] or j["request_key"].startswith(f"{job['request_key']}:again-")]
        if not same or same[-1]["state"] != "stopped":
            return same[-1] if same else job
        key = f"{job['request_key']}:again-{len(same)}"
        return self.store.add_job({**job, "job_id": f"job:{events.digest(key)}", "request_key": key, "state": "queued", "created_at": self.at(),
                                   "runner": None, "claimed_until": None, "result_ref": None})

    def run_due(self, client_id, run_id, *, doer, runner, source_channel="schedule", limit=None, allowed=None):
        """Claim due steps one by one and carry each out once. Returns their Results."""
        results: List[Dict] = []
        while limit is None or len(results) < limit:
            job = self.store.claim_job(client_id, runner, LEASE_SECONDS, run_id=run_id, doer=doer)
            if not job:
                break
            result = self._run_job(job, runner, source_channel, allowed)
            state = {"done": "done", "refused": "failed", "failed": "failed", "cancelled": "failed"}.get(result["state"], "waiting")
            try:
                self.store.finish_job(client_id, job["job_id"], runner, state, result_ref=result["evidence"])
            except LostLease:
                pass  # another runner has it now and gets this same Result from the command log
            results.append(result)
        return results

    def _run_job(self, job, runner, source_channel, allowed=None):
        stage = finished_by(job)
        action, inputs = ("campaign.go", {}) if stage else (job["action"], job["inputs"])
        target = target_of(action, job["run_id"], inputs)
        bindings = [b for b in self.store.find(job["client_id"], "binding") if b["location_id"] == job["location_id"]]
        command = records.new(
            "command", **{name: job[name] for name in records.SCOPE}, command_id=f"command:{events.digest(job['job_id'])}",
            request_key=job["request_key"], source_channel=source_channel, principal={"kind": "agent" if job["doer"] == "agent" else "engine", "id": runner},
            binding_id=bindings[0]["binding_id"] if len(bindings) == 1 else "not-found", action=action, target=target,
            expected_revision=present_revision(self.store, job["client_id"], target), inputs=inputs, approval_refs=[],
            **({"origin": job["origin"]} if "origin" in job else {}))
        if len(bindings) != 1:
            return self._refused_at_the_door(command, self.refuse(command, "missing_prerequisite", "This campaign's account is not named clearly, so nothing was done.",
                                                                  "Connect this client's one account first."))
        if stage:  # a department's own work: the queue says what is due, and full_funnel.mark says when it is done
            return records.result_for(command, "done", events.line(
                f"Stage {stage['inputs']['stage']} of the full funnel is due: the {job['department']} department makes {stage['inputs']['result_ref']}. "
                f"When it is saved in the run folder, send full_funnel.mark with status {stage['inputs']['status']} and that file."), self.at(), details=stage)
        if allowed is not None and job["action"] not in allowed:
            return self._refused_at_the_door(command, self.refuse(command, "unsupported", "This is work for the agent, so it is not done from the queue."))
        try:
            return self.submit(command)
        except records.ContractError as why:
            return self._refused_at_the_door(command, self.refuse(command, "invalid_input", why))

    def _end_its_job(self, command, result):
        """An agent that does a due step from its work order sends its own command: the step's job ends with it."""
        client_id, run_id = command["client_id"], command["run_id"]
        for job in self.store.jobs(client_id, run_id):
            made = finished_by(job)
            same = made["inputs"]["stage"] == command["inputs"].get("stage") if made else job["inputs"] == command["inputs"]
            if (job["state"], (made or job)["action"]) == ("queued", command["action"]) and same \
                    and self.store.claim_job(client_id, command["command_id"], LEASE_SECONDS, run_id=run_id, job_id=job["job_id"]):
                self.store.finish_job(client_id, job["job_id"], command["command_id"], "done", result_ref=result["evidence"])

    def report_stuck(self, client_id, run_id):
        """Say once, in the campaign and to the owner, that a due step was left for 30 minutes."""
        limit = records.time_text(self.now() - STUCK_AFTER)
        for job in self.store.jobs(client_id, run_id):
            if job["state"] == "queued" and job["created_at"] <= limit:
                text = f"{tables.steps()[job['step']]['words']} is stuck: nobody has started it in 30 minutes."
                self._once("stuck", job, "failed", text, f"{text} {SAY_GO}" if job["doer"] == "agent" else text)

    def _once(self, what, job, state, text, to_owner):
        event_id = f"{what}:{events.digest(job['job_id'])}"
        if any(e["event_id"] == event_id for e in self.store.events(job["client_id"], job["run_id"])):
            return
        event = events.build("step_event", job, self.at(), self._origin(job), what, event_type="step", step=job["step"], state=state, line=text)
        self.store.emit({**event, "event_id": event_id})
        if self.host:
            self.host.message_owner(job["client_id"], to_owner, message_key=event_id)


def _texts(value):
    if isinstance(value, str):
        yield value
    for item in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        yield from _texts(item)

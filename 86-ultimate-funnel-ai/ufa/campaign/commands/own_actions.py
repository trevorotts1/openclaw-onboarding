"""What this feature carries out itself: the mode, the workspace, stop, go, a decided yes and recipes."""
from __future__ import annotations

import json
import posixpath
from datetime import timedelta

from ufa.core.contracts import records, tables
from ufa.core.contracts.interfaces import NotAuthorized, NotAvailable, Refusal, StaleRevision

from . import events, recall

NO_APP = "The app is not turned on for you yet. I can do it here."
NOTHING = {"type": "object", "additionalProperties": False, "required": [], "properties": {}}


def _one(name):
    return {"type": "object", "additionalProperties": False, "required": [name], "properties": {name: {"$ref": "common.json#/$defs/id"}}}


def quoted(text):
    """These words exactly, on one line: a line break or a character nobody can see is written out as its code."""
    return "".join(c if c.isprintable() else f"\\u{ord(c):04x}" for c in json.dumps(text, ensure_ascii=False))


class OwnActions:
    """Part of the Dispatcher. Every method takes one checked Command and returns its Result."""

    def own_actions(self):
        """The three actions of actions.json by their handler, and this feature's own with their input schema."""
        return {"campaign.set_mode": self._set_mode, "campaign.open_workspace": self._open_workspace, "approval.act": self._act_on_a_yes,
                "campaign.send_link": (NOTHING, self._send_link), "campaign.stop": (NOTHING, self._stop), "campaign.go": (NOTHING, self._go),
                "recipe.keep": (_one("request_key"), self._keep_recipe), "recipe.use": (_one("recipe_id"), self._use_recipe)}

    def _done(self, command, message, details, **more):
        return records.result_for(command, "done", events.line(message), self.at(), details=details, **more)

    def _campaign_of(self, command):
        campaign = self.store.get(command["client_id"], "campaign", command["run_id"])
        if not campaign or command["target"] != {"kind": "campaign", "id": command["run_id"]}:
            raise Refusal("That is not a campaign I know.")
        return campaign

    def _set_mode(self, command):
        campaign, mode = self._campaign_of(command), command["inputs"]["working_mode"]
        revision = campaign["revision"]
        if mode != campaign["working_mode"]:
            with self.store.transaction(command["client_id"]):
                self.store.put("campaign", {**campaign, "revision": revision + 1, "working_mode": mode})
                if mode == "drive_it_myself":
                    self.store.stop_jobs(command["client_id"], command["run_id"], doer="agent")
                self.store.emit(events.build("named_event", command, self.at(), self._origin(command), command["command_id"],
                                             event_type="mode", body={"working_mode": mode}))
            revision += 1
        return self._done(command, "You are driving now." if mode == "drive_it_myself" else "I will go on step by step until I need your yes.",
                          {"working_mode": mode}, prior_version=campaign["revision"], observed_version=revision,
                          object_refs=[{"kind": "campaign", "id": command["run_id"], "revision": revision}])

    def _open_workspace(self, command):
        try:
            report = self.access.report(command["client_id"], command["binding_id"], run_id=command["run_id"]) if self.access else None
        except NotAvailable:
            report = None
        app = report["app"] if report and report["command_center"] == "available" else {"turned_on": False, "open_path": None}
        say = "Your campaign is open here." if app["turned_on"] else NO_APP
        return self._done(command, say, {"app_turned_on": app["turned_on"], "open_path": app["open_path"], "say": say})

    def _send_link(self, command):
        """The sender of Skill 23 as it ships: it finds the owner's own chat and sends one sign-in link there."""
        folder = self.host.skill_folder(23) if self.host else None
        if not folder:
            raise NotAvailable("The sign-in link sender is not on this machine.")
        answer = self.host.run_child(["bash", posixpath.join(folder, "scripts/send-dashboard-link.sh")], timeout_seconds=180,
                                     optional_settings=("OPENCLAW_OWNER_CHAT_ID", "CC_APP_DIR"))
        code = 9 if answer["timed_out"] else answer["exit_code"]
        if code in (0, 7, 10):
            return self._done(command, "A link was sent to you a short while ago. Please use that one." if code == 7 else
                              "I sent you a private link. It signs you in on the home screen, where the menu leads to your campaign.",
                              {"sent": code != 7})
        if code in (2, 4, 5, 6, 8):  # the sender's own words for each of these: nothing was sent
            raise NotAvailable("The sign-in link could not be made, and nothing was sent.")
        return records.result_for(command, "unknown", "I could not see whether the link reached you.", self.at())

    def _stop(self, command):
        """Stop at once: nothing that has not started will start, and what was sent unanswered stays listed."""
        client_id, run_id = command["client_id"], command["run_id"]
        campaign = self._campaign_of(command)
        if not self.authority:
            raise NotAvailable("Nothing on this machine can stop a campaign safely.")
        with self.store.transaction(client_id):
            jobs_before = self.store.jobs(client_id, run_id)
            finished_jobs = [job["job_id"] for job in jobs_before if job["state"] in ("done", "failed")]
            running_jobs = [job["job_id"] for job in jobs_before if job["state"] == "running"]
            queued = self._queued(client_id, run_id)
            finished_commands = [item["command_id"] for item in queued
                                 if item["request_key"] != command["request_key"] and self.reported(item)]
            cancelled = []
            for queued_command in queued:
                if queued_command["request_key"] == command["request_key"] or self.reported(queued_command):
                    continue
                earlier = self.store.begin_command(queued_command)
                if earlier is None:
                    self.report(queued_command, self.store.finish_command(records.result_for(queued_command, "cancelled", "Stopped before it was started.", self.at())))
                    cancelled.append(queued_command["command_id"])
                elif earlier["state"] in ("done", "refused", "failed", "cancelled") and queued_command["command_id"] not in finished_commands:
                    finished_commands.append(queued_command["command_id"])
            found = self.authority.interrupt(client_id, run_id)
        stopped_jobs = list(found["stopped_jobs"])
        waiting = [i for i in found["to_reconcile"] if i != command["command_id"]]
        details = {"stopped_jobs": stopped_jobs, "cancelled_commands": cancelled, "to_reconcile": waiting}
        if finished_jobs:
            details["finished_jobs"] = finished_jobs
        if finished_commands:
            details["finished_commands"] = finished_commands
        origin = command.get("origin") or (campaign or {}).get("origin")
        if origin or finished_jobs or finished_commands:
            details["running_jobs"] = running_jobs
        if origin:
            jobs = {job["job_id"]: job for job in jobs_before}
            actions = {item["command_id"]: item["action"] for item in (*queued, *self.store.open_commands(client_id, run_id))}

            def step_words(job_id):
                step = (jobs.get(job_id) or {}).get("step")
                return tables.steps().get(step, {}).get("words", step or "work")

            def action_words(command_id):
                action = actions.get(command_id)
                return tables.actions().get(action, {}).get("words", action or "work")

            def lines(before, words):  # the owner's card: no id, and the same work said once; the ids stand in the lists above
                return [events.line(f"{before} {one}") for one in dict.fromkeys(words)]

            # Work that was sent and has not answered is told to stop, and nothing sends it again: that is stopped, and not a stop that failed.
            details["stopped"] = (lines("Stopped:", [*map(step_words, stopped_jobs), *map(action_words, cancelled)])
                                  + lines("Told to stop while it was at work, and not started again:", map(action_words, waiting)))
            details["finished"] = lines("Finished:", [*map(step_words, finished_jobs), *map(action_words, finished_commands)])
            details["could_not_stop"] = lines("Could not stop, it is still running:", map(step_words, running_jobs))
        message = (f"Stopped. {len(stopped_jobs) + len(cancelled)} not started and cancelled, "
                   f"{len(finished_jobs) + len(finished_commands)} already finished, {len(waiting)} told to stop while at work"
                   + (f", {len(running_jobs)} could not be stopped." if running_jobs else ".") if origin else
                   f"Stopped. {len(stopped_jobs) + len(cancelled)} not started and cancelled, "
                   f"{len(waiting)} already sent and still being checked.")
        return self._done(command, message, details)

    def _queued(self, client_id, run_id):
        """The commands Command Center holds for this run and no other."""
        try:
            view = self.access.run_view(client_id, run_id) if self.access else None
        except NotAvailable:
            view = None
        return [c for c in (view or {"pending_actions": []})["pending_actions"] if (c.get("client_id"), c.get("run_id")) == (client_id, run_id)]

    def _go(self, command):
        ran = self.run_due(command["client_id"], command["run_id"], doer="agent", runner=f"go:{events.digest(command['command_id'])}",
                           source_channel=command["source_channel"], limit=1)
        return self._answer_of(command, ran[0], ran[0]["message"], {"action": ran[0]["action"]}) if ran else \
            self._done(command, "Nothing is waiting for me right now.", {"action": None})

    def _answer_of(self, command, inner, message, details):
        """The outer command ends as the inner one did. It names no made thing, so nothing gets a second card."""
        if inner["state"] == "done":
            return self._done(command, message, details)
        return records.result_for(command, inner["state"], inner["message"], self.at(), failure_code=inner["failure_code"],
                                  retry=inner["retry"], recovery_action=inner["recovery_action"])

    # ---- a yes the owner already gave ------------------------------------------------------------------------
    def _act_on_a_yes(self, command):
        client_id, approval_id = command["client_id"], command["inputs"]["approval_id"]
        approvals = self.modules.get("approvals")
        if not approvals or not self.authority:
            raise NotAvailable("The part that reads the owner's yes is not set up on this machine.")
        approval = approvals.read(client_id, approval_id)
        if not approval:
            raise NotAuthorized("There is no such yes for this client.")
        request = approval["request"]
        if request["action"] not in self._handlers or request["action"] == command["action"]:
            raise Refusal("What this yes is for cannot be done here.")
        inputs, missing = self._inputs_of_a_yes(client_id, command["run_id"], request)
        if missing:
            return self.refuse(command, "missing_prerequisite", f"The yes does not say: {', '.join(missing)}. This one is work for the agent.",
                               "Ask the agent to do it with this yes.")
        target = {name: request["object"][name] for name in ("kind", "id")}
        kind = records.TARGET_RECORDS.get(target["kind"])  # a yes that names no version is for the one that stands now
        now = kind and "revision" not in request["object"] and self.store.get(client_id, kind, target["id"])
        attempt, result = (approval_id,), self.store.result_of(client_id, f"yes:{events.digest(approval_id)}")
        while result and result["failure_code"] == "unavailable":  # it was not carried out, so the same yes may be tried again
            attempt = (approval_id, result["command_id"])
            result = self.store.result_of(client_id, f"yes:{events.digest(*attempt)}")
        inner = records.new("command", **{name: command[name] for name in records.SCOPE}, command_id=f"command:{events.digest('yes', *attempt)}",
                            request_key=f"yes:{events.digest(*attempt)}", source_channel="schedule" if command["source_channel"] == "command_center" else command["source_channel"],
                            principal=command["principal"],
                            binding_id=command["binding_id"], action=request["action"], target=target,
                            expected_revision=now["revision"] if now else request["object"].get("revision", 0), inputs=inputs, approval_refs=[approval_id],
                            **({"origin": command["origin"]} if "origin" in command else {}))
        if not result:
            self.authority.check(inner, request["kind"], request["object"], amount=request["amount"])
            result = self.submit(inner)  # the owning feature's own gate checks the yes once more as it acts
        return self._answer_of(command, result, result["message"],
                               {"approval_id": approval_id, "action": request["action"], "command_id": result["command_id"]})

    def _inputs_of_a_yes(self, client_id, run_id, request):
        """The inputs the yes itself settles, and the names of those it does not. Nothing is guessed."""
        thing, action = request["object"], tables.actions().get(request["action"])
        found = {"budget": request["amount"], "cost_limit": request["amount"]} if request["amount"] else {}
        name = f"{thing['kind']}_id"
        if action and action["example"]["inputs"].get(name) == action["example"]["target"]["id"]:
            found[name] = thing["id"]
        if thing["kind"] == "page" and thing["id"].count(":") >= 2 and "revision" in thing:
            _, page_key, version = thing["id"].rsplit(":", 2)
            found.update(page_key=page_key, version=version, revision=thing["revision"])
            ids = {v["page_id"] for d in self.store.find(client_id, "destination", run_id=run_id) for p in d["pages"] if p["page_key"] == page_key
                   for v in p["versions"] if v["version"] == version and v["page_id"]}
            if len(ids) == 1:
                found["page_id"] = ids.pop()
            installed = self.store.get(client_id, "skill06_current", thing["id"])  # Skill 6 names the page it made; no command writes it to the destination
            if installed and installed["body"].get("page_revision") == thing["revision"]:
                found["page_id"] = installed["body"]["page_id"]
        schema = self._inputs[request["action"]]
        inputs = {key: value for key, value in found.items() if key in schema.get("properties", {})}
        needed = schema["properties"] if request["action"] == "offer.answer" else schema.get("required", ())  # it takes one of two shapes
        return inputs, [key for key in needed if key not in inputs]

    # ---- what only the owner may decide ----------------------------------------------------------------------
    def on_the_owners_word(self, command, read, act):
        """`act(owner)` for the owner's own command. From anyone else the same command is first a request for the owner's yes
        to its exact words, and is carried out when it comes back with that yes: for these words, this version, once.

        `read()` gives the object as it stands now and the words of the decision, or refuses what cannot be decided."""
        if command["principal"]["kind"] == "owner":
            return act(command["principal"])
        thing, words = now = read()
        if len(words) > 2500:  # what the plan of an approval holds, so Command Center shows the owner every word
            raise Refusal("These words are too long to be shown to the owner whole, so no yes can be asked. Say it shorter.")
        ends = (self.now() + timedelta(days=7)).replace(hour=0, minute=0, second=0, microsecond=0)  # a whole day: asked twice is one request
        request = {"kind": "plan_build", "action": command["action"], "object": thing, "plan": words, "audience": "Only the owner of this campaign",
                   "amount": None, "expires_at": records.time_text(ends), "undo": "Nothing is saved without this yes, and it is used once."}
        if not command["approval_refs"]:
            return self._ask_for_the_word(command, request)
        client_id, approvals = command["client_id"], self.modules.get("approvals")
        if not approvals or not self.authority:
            raise NotAvailable("The part that reads the owner's yes is not set up on this machine.")
        grant = self.authority.check(command, request["kind"], thing)
        given = approvals.read(client_id, grant["approval_id"])
        if not given or {**given["request"], "expires_at": request["expires_at"]} != request:
            raise NotAuthorized("The owner's yes was for other words, so nothing was saved.")
        with self.store.transaction(client_id):
            if read() != now:
                raise StaleRevision("It changed while the owner's yes was being read, so nothing was saved.")
            if self.store.get(client_id, "owner_word", grant["approval_id"]):
                raise NotAuthorized("This yes was used already. One yes is used once.")
            owner = {"kind": "owner", "id": grant["actor"]}
            self.store.put("owner_word", records.new(
                "stored_record", **{name: command[name] for name in records.SCOPE}, kind="owner_word", record_id=grant["approval_id"], revision=1,
                body={"action": command["action"], "object": thing, "words": words, "given_by": owner, "command_id": command["command_id"], "used_at": self.at()}))
            answer = act(owner)
            for asked in self.store.open_commands(client_id, command["run_id"]):  # the question is answered: a stop must not list it as still open
                said = self.store.result_of(client_id, asked["request_key"])
                if said and said["state"] == "waiting_on_owner" and said["details"].get("approval_id") == grant["approval_id"]:
                    self.store.finish_command(records.result_for(asked, "done", "The owner said yes.", self.at(), details=answer["details"]))
            return answer

    def _ask_for_the_word(self, command, request):
        campaign = self.store.get(command["client_id"], "campaign", command["run_id"])
        if not campaign:
            raise Refusal("That is not a campaign I know.")
        asked = self.submit(records.new(
            "command", **{name: command[name] for name in records.SCOPE}, command_id=f"command:{events.digest('ask', command['command_id'])}",
            request_key=f"ask:{events.digest(command['request_key'])}", principal=command["principal"], binding_id=command["binding_id"],
            source_channel="schedule" if command["source_channel"] == "command_center" else command["source_channel"], action="approval.ask",
            target={"kind": "campaign", "id": command["run_id"]}, expected_revision=campaign["revision"], inputs={"request": request}, approval_refs=[],
            **({"origin": command["origin"]} if "origin" in command else {})))
        if asked["state"] != "done":
            return self._answer_of(command, asked, asked["message"], {})
        whole = f"I need the owner's yes first. {request['plan']}"  # never cut: half of the words would be other words
        return records.result_for(
            command, "waiting_on_owner", whole if len(whole) <= 300 else "I need the owner's yes first, to the exact words in details.plan.", self.at(), retry="after_owner",
            recovery_action="Show the owner the words in details.plan. After the owner's yes, send the same inputs again with this approval_id.",
            details={**asked["details"], "plan": request["plan"], "expires_at": request["expires_at"]})

    # ---- recipes -----------------------------------------------------------------------------------------------
    def _keep_recipe(self, command):
        def read():
            done = recall.proven(self.store, command)
            if not done:
                raise Refusal("That has not been done the same way twice yet.")
            return ({"kind": "campaign", "id": command["run_id"]},
                    f"Keep this way of doing {done['body']['action']} for next time: {records.canonical(done['body']['inputs'])}")
        return self.on_the_owners_word(command, read, lambda owner: self._recipe_kept(command))

    def _recipe_kept(self, command):
        kept = recall.keep(self.store, command)
        if not kept:
            raise Refusal("That has not been done the same way twice yet.")
        return self._done(command, "Kept. I will ask for the names and numbers again each time.", {"recipe_id": kept})

    def _use_recipe(self, command):
        found = recall.reuse(self.store, command, self._inputs)
        if not found:
            raise Refusal("There is no such recipe for this client.")
        return self._done(command, "Here is how we did it before." + (" I still need a few things from you." if found["ask"] else ""), found)

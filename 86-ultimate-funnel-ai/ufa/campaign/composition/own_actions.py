"""The actions that belong to no single feature, added to the one dispatcher the way F09 asks for it.

Each hands one released module's own method to every door, so chat, claude-nine and a queued command
get the same Result and the same request is done once. None publishes, spends or switches anything on.
"""
from __future__ import annotations

from datetime import timedelta

from ufa.adapters.skill06 import placed
from ufa.adapters.skill48.selection import Skill48Selection
from ufa.adapters.skill71 import writing
from ufa.campaign.admatch import build_brief
from ufa.campaign.commands import events
from ufa.campaign.commands.connect import CONNECT_COMMAND
from ufa.campaign.commands.own_actions import quoted
from ufa.campaign.handoffs import sop07
from ufa.core.contracts import records
from ufa.core.contracts.interfaces import Refusal
from ufa.experiments.evaluate.decision import evidence_file

from .joins import quality_cutoff, split_reading


def _ref(name, file="common.json"):
    return {"$ref": f"{file}#/$defs/{name}"}


def _object(required=(), **properties):
    return {"type": "object", "additionalProperties": False, "required": list(required), "properties": properties}


ID, LINE, TAG, FILE = _ref("id"), _ref("line"), _ref("tag"), _ref("workspace_path")
OBJECTS, OBJECT = {"type": "array", "items": {"type": "object"}, "minItems": 1}, {"type": "object"}
INPUTS = {
    "campaign.start": _object(["goal"], goal=LINE, offer_name=LINE, visitor_temperature=_ref("visitor_temperature"), working_mode=_ref("working_mode")),
    "offer.answer": {"description": "When the owner says what the sign-up form asks for, send that too, under the name form_fields: any of first name, last "
                                    "name, email, phone, like 'name, email'. Without it the form asks for all four. Say none to clear an optional answer.",
                     **_object(name=ID, value={"type": "string", "minLength": 1}, answers={"type": "array", "minItems": 1, "items": _object(
                         ["name", "value"], name=ID, value={"type": "string", "minLength": 1})})},
    "audiences.propose": _object(request=LINE),
    "audiences.decide": _object(["decisions"], decisions={"type": "array", "minItems": 1, "items": _object(
        ["tag", "decision"], tag=TAG, decision={"enum": ["keep", "change", "drop"]}, new_tag=TAG, name=LINE, angle=LINE, button=LINE)}),
    "ads.match_page": _object(creative_id=ID, supplied_ad=OBJECT, reference_address=_ref("https_url"), intent=LINE),
    "ads.plan_search": _object(["ad_set_id", "objective", "locations", "ad", "intent_groups", "keyword_fallback"], ad_set_id=ID, objective=LINE,
                               locations={"type": "array", "items": LINE, "minItems": 1}, ad=OBJECT, intent_groups=OBJECTS, keyword_fallback=OBJECT,
                               tracking_labels=OBJECT),
    "pages.plan": {"description": "Builds the pages of every confirmed group of people, each in two versions, and one main page, and plans a test for "
                                  "each group: 7 pages for 3 groups. Only when the owner asked for the pages of all groups. One page the owner asked for "
                                  "is page.build, never this. The plan in approval.ask must say how many pages are built.",
                   **_object(["promise_id"], promise_id=_ref("promise_id"), page_kind=_ref("landing_kind"), picture_approval_id=ID, form_id=ID,
                             ad_match_brief=_ref("ad_match_brief", "shapes.json"))},
    "pages.check_set": _object(),
    "chooser.build": _object(["destination_id"], destination_id=ID),
    "quiz.build": _object(["questions", "brand_file"], questions=OBJECTS, brand_file=FILE, title=LINE, intro=LINE),
    "quiz.install": _object(funnel_id=ID, funnel_name=LINE, page_name=LINE, path=LINE, seo=OBJECT),
    "quiz.publish": _object(["page_id"], page_id=ID),
    "test.give_numbers": _object(["experiment_id", "numbers"], experiment_id=ID, numbers={
        "type": "array", "minItems": 2, "maxItems": 2, "items": _ref("test_numbers", "shapes.json")}),
    "test.decide": _object(["experiment_id"], experiment_id=ID),
    "page.unlock": _object(["page_key"], page_key=ID),
    "page.picture": _object(["destination_id"], destination_id=ID),
    "follow_up.review": _object(["page_key", "review"], page_key=ID, review=OBJECT),
    "full_funnel.mark": _object(["stage", "status"], stage={"enum": list(sop07.STAGES)}, status={"enum": [*sop07.DONE_STATES, "failed"]},
                                result_ref=_ref("result_ref"), reason=LINE),
}


def _answer_refusal(name, value):
    """What is wrong with one offer.answer value, in plain words, or None when it can be saved or clears an optional answer."""
    if writing.refuses_clear(name, value):
        return f"The {name.replace('_', ' ')} answer is needed and cannot be cleared. Give it a value, or change it."
    if name == "form_fields" and not writing.clears(name, value):
        try:
            writing.form_fields(value)
        except ValueError as why:
            return str(why)
    return None


def page_set_problems(store, client_id, run_id):
    """What is still missing before this campaign's pages may be shown as done, each by the page's name:
    a passing look for every version, and for every audience page a version B with its record."""
    destinations = store.find(client_id, "destination", run_id=run_id)
    found = [] if any(d["pages"] for d in destinations) else ["The campaign has no planned page yet."]
    for page in (page for destination in destinations for page in destination["pages"]):
        versions = {v["version"]: v["revision"] for v in page["versions"]}
        if (page["rules"] or {}).get("audience_tag") and "B" not in versions:
            found.append(f"Page {page['page_key']} has no version B.")
        for version, revision in versions.items():
            kept = store.get(client_id, "page_revision", f"{run_id}:{page['page_key']}:{version}", revision=revision)
            body = kept["body"] if kept else {}
            if (body.get("look_receipt") or {}).get("status") != "passed" or body.get("needs_look"):
                found.append(f"Page {page['page_key']} version {version} has no passing look receipt.")
            if version == "B" and not body.get("version_b"):
                found.append(f"Page {page['page_key']} version B has no Version B record.")
    return found


class OwnersPicks(Skill48Selection):
    """F11's module, with ads.choose carried out on the owner's word, as offer.answer and audiences.decide are."""

    def __init__(self, engine, **given):
        super().__init__(**given)
        self.engine = engine

    def handle(self, command):
        if command["action"] != "ads.choose" or command["principal"]["kind"] == "owner":
            return super().handle(command)
        looked = self._look(command)
        if looked["state"] != "done":  # what could not be kept is told before the owner is asked
            return looked

        def read():
            looked = self._look(command)
            if looked["state"] != "done":
                raise Refusal(looked["message"])
            [ad_set] = looked["object_refs"]
            return ad_set, f"Make the ads of ad set {ad_set['id']} from these ideas: {', '.join(command['inputs']['creative_ids'])}"
        # the yes is read there, before the store is held, so the module does not read it again
        return self.engine.dispatcher.on_the_owners_word(command, read, lambda owner: self._choose({**command, "principal": owner, "approval_refs": []}))

    def _look(self, command):
        """What keeping this choice would answer now. The yes itself is read by `on_the_owners_word`."""
        return self._choose({**command, "principal": {"kind": "owner", "id": "owner"}, "approval_refs": []}, keep=False)


class OwnActions:
    def __init__(self, engine):
        self.engine, self.store = engine, engine.store

    def register(self, dispatcher):
        for action, schema in INPUTS.items():
            dispatcher.register(action, schema, getattr(self, "_" + action.replace(".", "_")))

    # ---- small helpers -----------------------------------------------------------------------------------------
    def _at(self):
        return records.time_text(self.engine.now())

    def _done(self, command, message, details, **more):
        return records.result_for(command, "done", events.line(message), self._at(), details=details, **more)

    def _refused(self, command, code, message, recovery):
        return records.result_for(command, "refused", events.line(message), self._at(), failure_code=code, recovery_action=events.line(recovery))

    def _step(self, command, step, line, **more):
        """The step on the board. The dispatcher itself reports these commands as one instruction only."""
        campaign = self.store.get(command["client_id"], "campaign", command["run_id"])
        self.store.emit(events.build("step_event", command, self._at(), command.get("origin") or campaign.get("origin"), f"{command['command_id']}:{step}",
                                     event_type="step", step=step, state="done", line=events.line(line), **more))

    @staticmethod
    def _who(command):
        return {"binding_id": command["binding_id"], "principal": command["principal"]}

    def _as(self, command, inner):
        """The outer Result of a step another module carried out under its own command."""
        return records.check("result", {**inner, **{name: command[name] for name in ("command_id", "request_key", "action")}})

    # ---- the campaign and its audiences ---------------------------------------------------------------------------
    def _campaign_start(self, command):
        """One sentence from the owner makes the one campaign record every door then works on."""
        client_id, inputs = command["client_id"], command["inputs"]
        if command["target"] != {"kind": "campaign", "id": command["run_id"]}:
            raise Refusal("a new campaign is named by its own run")
        binding = self.engine.access.binding(client_id, command["binding_id"])
        if not binding or any(binding[name] != command[name] for name in ("workspace_id", "location_id")):
            return self._refused(command, "missing_prerequisite", "This client's one account is not connected yet, so nothing was started.",
                                 f"Connect this client's account first: {CONNECT_COMMAND}")
        with self.store.transaction(client_id):
            self.store.put("campaign", records.new(
                "campaign", **{name: command[name] for name in records.SCOPE}, revision=1, offer_revision=1, build_state="draft",
                provider_delivery_state="absent", experiment_state="none", **{"working_mode": "do_it_for_me", **inputs},
                **({"origin": command["origin"]} if "origin" in command else {})))
            self._step(command, "campaign.start", "Your campaign has started.")
        return self._done(command, "Your campaign has started. I will read what I know about your offer first.", {"run_id": command["run_id"]},
                          object_refs=[{"kind": "campaign", "id": command["run_id"], "revision": 1}], observed_version=1)

    def _offer_answer(self, command):
        """The owner's answer to one question about the offer (with no value, yes to what was found), or to several with one yes."""
        if ("answers" in command["inputs"]) == ("name" in command["inputs"]) or {"answers", "value"} <= set(command["inputs"]):
            raise Refusal("give either one name with its value, or answers: a list of names and values")
        return self.engine.dispatcher.on_the_owners_word(command, lambda: self._offer_words(command), lambda owner: self._offer_answered(command))

    def _offer_words(self, command):
        """The offer as it stands, and what the owner would be saying about it."""
        offer, asked = self.engine.intake.offer(command["client_id"], command["run_id"]), command["inputs"]
        thing = {"kind": "offer", "id": command["run_id"], **({"revision": offer["revision"]} if offer else {})}

        def said(one):
            name, value = one["name"], one["value"]
            wrong = _answer_refusal(name, value)
            if wrong:
                raise Refusal(wrong)
            if writing.clears(name, value):
                what = ("clears your answer to form fields: your sign-up form in Convert & Flow is left as it is, and its own fields are used, "
                        "or all four fields when no form is named" if name == "form_fields" else
                        f"clears your answer to {name.replace('_', ' ')}; the page goes on without it")
                return quoted(value) + f" ({what})"
            what = writing.with_kept_pictures(offer and offer["body"], value)[1] if name == "page_pictures" else ""
            if name == "form_fields":
                fields = writing.form_fields(value)
                what = f"the form asks for {writing.in_words(fields)}, nothing else, and says: {writing.consent_line(fields)}"
            return quoted(value) + (f" ({what})" if what else "")
        if "answers" in asked:
            return thing, "What the offer's page may say: " + "; ".join(f"{one['name'].replace('_', ' ')}: {said(one)}" for one in asked["answers"])
        if "value" in asked:
            return thing, f"The offer's {asked['name']} is {said(asked)}"
        found = [f for f in (offer["body"]["facts"] if offer else ()) if f["name"] == asked["name"] and f["state"] != "not_found"]
        if not found:
            raise Refusal(f"nothing was found for {asked['name']}, so there is nothing to say yes to; ask the owner for its value")
        return thing, f"The offer's {asked['name']} is " + " and ".join(f"{quoted(f['value'])} (from {quoted(f['source'])})" for f in found)

    def _offer_answered(self, command):
        intake, client_id, run_id, asked = self.engine.intake, command["client_id"], command["run_id"], command["inputs"]
        ones = asked.get("answers") or ([asked] if "value" in asked else [])
        for one in ones:  # every value is checked before any is saved
            wrong = _answer_refusal(one["name"], one["value"])
            if wrong:
                raise Refusal(wrong)
        for one in ones:
            name, value = one["name"], one["value"]
            if writing.clears(name, value):
                intake.clear(client_id, run_id, name, command=command)
                continue
            offer = intake.offer(client_id, run_id)
            if name == "page_pictures":
                value = writing.with_kept_pictures(offer and offer["body"], value)[0]
            intake.answer(client_id, run_id, name, value, command=command)
        if "name" in asked and "value" not in asked:
            intake.confirm(client_id, run_id, asked["name"], command=command)
        after, offer = intake.next_question(client_id, run_id), intake.offer(client_id, run_id)
        if offer["body"]["confirmed"]:
            self._step(command, "offer.confirm", "Your offer is confirmed.")
        return self._done(command, after["question"] if after else "That is all I need to know about your offer.",
                          {"next_question": after, "confirmed": offer["body"]["confirmed"]}, observed_version=offer["revision"])

    def _audiences_propose(self, command):
        kept = self.engine.personas.propose(command["client_id"], command["run_id"], command["inputs"].get("request"))
        return self._audiences(command, kept, "audiences.propose", "These are the groups I would speak to. Keep, change or drop each one.")

    def _audiences_decide(self, command):
        def act(owner):
            kept = self.engine.personas.decide(command["client_id"], command["run_id"], command["inputs"]["decisions"], principal=owner)
            return self._audiences(command, kept, "audiences.confirm", "Your groups are confirmed.")
        return self.engine.dispatcher.on_the_owners_word(command, lambda: self._audience_words(command), act)

    def _audience_words(self, command):
        """The proposed groups as they stand, and what the owner would be deciding about each one."""
        kept, said = self.engine.personas.audience_set(command["client_id"], command["run_id"]), []
        if not kept or kept["body"]["status"] != "proposed":
            raise Refusal("there are no proposed audiences waiting for the owner; propose audiences first")
        decisions = sorted(command["inputs"]["decisions"], key=lambda one: one["tag"])
        if [one["tag"] for one in decisions] != sorted(a["tag"] for a in kept["body"]["audiences"]):
            raise Refusal("give one keep, change or drop decision for each proposed audience, and for no other")
        for one in decisions:
            new = [f"{name.replace('_', ' ')} {quoted(one[name])}" for name in ("new_tag", "name", "angle", "button") if name in one]
            said.append(f"{one['decision']} {one['tag']}" + (f" ({', '.join(new)})" if new else ""))
        return {"kind": "audience_plan", "id": kept["record_id"], "revision": kept["revision"]}, "Audiences: " + "; ".join(said)

    def _audiences(self, command, kept, step, message):
        self._step(command, step, message)
        shown = [{"name": a["name"], "tag": a["tag"], "reason": events.line(a["reason"])} for a in kept["body"]["audiences"]]
        return self._done(command, message, {"audiences": shown, "status": kept["body"]["status"]}, observed_version=kept["revision"],
                          object_refs=[{"kind": "audience_plan", "id": kept["record_id"], "revision": kept["revision"]}])

    # ---- the ad and the pages ----------------------------------------------------------------------------------------
    def _ads_match_page(self, command):
        engine = self.engine
        found = build_brief(command["client_id"], command["run_id"], intake=engine.intake, binding_id=command["binding_id"], host=engine.host,
                            store=self.store, access=engine.access, **command["inputs"])
        if found["brief"] is None:
            return self._refused(command, "missing_prerequisite", "The page cannot be matched to the ad yet: " + "; ".join(found["needs"]) + ".",
                                 "Settle what is named here first.")
        return self._done(command, "The page brief repeats the ad's own promise and offer.", {"ad_match_brief": found["brief"], "notes": found["notes"]},
                          evidence=found["file"])

    def _ads_plan_search(self, command):
        spec = dict(command["inputs"])
        kept = self.engine.ads.plan_search(command["client_id"], command["run_id"], spec.pop("ad_set_id"), spec)
        return self._done(command, "The Google Search campaign is planned. Nothing was sent.", {"plan": kept["body"]["plan"]}, observed_version=kept["revision"])

    def _pages_plan(self, command):
        client_id, run_id = command["client_id"], command["run_id"]
        kept = self.engine.personas.build_plan(client_id, run_id, **self._who(command), **command["inputs"])
        plan = kept["body"]
        file = self.engine.host.keep_file(client_id, run_id, "plan/page-plan.json", records.canonical(plan).encode("utf-8"))
        self._step(command, "pages.plan", "Every group has its page, in two versions, and one test planned.", result_ref=file)
        return self._done(command, f"{len(plan['audiences'])} pages are planned, each in two versions with one test that has not started.", {
            "links": plan["links"], "tests": [a["test"]["experiment_id"] for a in plan["audiences"]], "set_up_steps": plan["set_up_steps"],
            "question_added": plan["question"]["added"]}, evidence=file, observed_version=kept["revision"])

    def _pages_check_set(self, command):
        problems = page_set_problems(self.store, command["client_id"], command["run_id"])
        if problems:
            return self._refused(command, "check_failed", " ".join(problems), "Look at the page named here again, or build its version B, then ask again.")
        return self._done(command, "Every page has passed its look, and every group's page has its version B.", {})

    def _chooser_build(self, command):
        """The main address's one script, written and not installed. `page.install` takes the file."""
        destination = self.store.get(command["client_id"], "destination", command["inputs"]["destination_id"])
        if not destination or destination["run_id"] != command["run_id"]:
            raise Refusal("there is no such destination in this campaign")
        kept = self.engine.chooser.write(self.engine.host, command["client_id"], command["run_id"], destination)
        return self._done(command, "The script that sends a visitor on is ready. It is not installed.",
                          {"chooser_file": kept, "destination_revision": destination["revision"]}, evidence=kept)

    # ---- the quiz ------------------------------------------------------------------------------------------------------
    def _quiz_build(self, command):
        kept = self.engine.quiz.build(command["client_id"], command["run_id"], origin=command.get("origin"),
                                      **self._who(command), **command["inputs"])
        return self._done(command, "The quiz is built and has passed its look. It is not installed.",
                          {"quiz_ref": kept["record_id"], "path_count": kept["body"]["path_count"]}, observed_version=kept["revision"])

    def _quiz_install(self, command):
        return self._as(command, self.engine.quiz.install(command["client_id"], command["run_id"], approval_refs=command["approval_refs"],
                                                          **self._who(command), **command["inputs"]))

    def _quiz_publish(self, command):
        return self._as(command, self.engine.quiz.publish(command["client_id"], command["run_id"], approval_refs=command["approval_refs"],
                                                          **self._who(command), **command["inputs"]))

    # ---- one decision on one test ----------------------------------------------------------------------------------------
    def _test_of(self, command):
        experiment = self.store.get(command["client_id"], "experiment", command["inputs"]["experiment_id"])
        if not experiment or experiment["run_id"] != command["run_id"]:
            raise Refusal("there is no such test in this campaign")
        return experiment

    def _test_give_numbers(self, command):
        """The two lines the owner read in Convert & Flow's Stats tab, kept by F42 with their date once the owner says they are right."""
        lines = {line["version"]: line for line in command["inputs"]["numbers"]}

        def read():
            experiment = self._test_of(command)
            if set(lines) != {"A", "B"} or any(None in line.values() for line in lines.values()):
                raise Refusal("give the visits and the sign-ups of version A and of version B")
            return ({"kind": "experiment", "id": experiment["experiment_id"], "revision": experiment["revision"]},
                    f"Convert & Flow's Stats tab for the page {experiment['route']['page_key']} shows " + " and ".join(
                        f"version {v}: {lines[v]['visits']} visits and {lines[v]['sign_ups']} sign-ups" for v in "AB"))

        def act(owner):
            experiment = read()[0]
            kept = self.engine.split.owner_given_numbers(command["client_id"], command["run_id"], experiment["id"],
                                                         [lines["A"], lines["B"]], given_at=self._at())
            return self._done(command, "The two lines are kept, as given by the owner today.", {
                "numbers": kept["body"]["numbers"], "given_at": kept["body"]["given_at"]}, observed_version=kept["revision"])
        return self.engine.dispatcher.on_the_owners_word(command, read, act)

    def _test_decide(self, command):
        """F42's numbers and F37's check go to F44. A finished decision is kept once; `finish.promote` reads it."""
        engine, client_id = self.engine, command["client_id"]
        experiment = self._test_of(command)
        cohort = self.store.get(client_id, "test_cohort", f"{command['run_id']}:{experiment['experiment_id']}")
        cutoff = cohort["body"].get("cohort_cutoff") if cohort else None
        read = engine.split.handle(records.check("command", {
            **command, "command_id": f"command:{events.digest(command['command_id'], 'read')}", "request_key": f"decide:{events.digest(command['request_key'])}",
            "action": "split.read_numbers", "target": {"kind": "experiment", "id": experiment["experiment_id"]}, "expected_revision": experiment["revision"],
            "inputs": {"experiment_id": experiment["experiment_id"]}, "approval_refs": []}))
        numbers = read["details"].get("numbers") if read["state"] == "done" else None
        a, b = engine.counting.arms(experiment, numbers or [{"version": v, "visits": None, "sign_ups": None} for v in "AB"],
                                    mature_before=quality_cutoff(experiment, engine.now()))
        started = engine.started_at_of(experiment)
        now = self._at()
        # With no recorded start F44 answers `wait` before it reads a number, so any one day will do.
        period = {"start": started if started and started < now else records.time_text(engine.now() - timedelta(days=1)), "end": now}
        reconciliation = engine.reconciliation.reconcile(client_id, command["run_id"], period, convert_and_flow=split_reading(read))
        decision = engine.decisions.decide(experiment, a, b, reconciliation, cutoff=cutoff, **({"started_at": started, "enrollment_ended_at": cutoff} if started and cutoff else {}))
        if decision["verdict"] in ("wait", "repair"):  # kept nowhere: a decision is written once, and this is not one yet
            return self._done(command, decision["reason"], {"verdict": decision["verdict"], "decision_id": None})
        known = self.store.get(client_id, "decision", decision["decision_id"])
        if known:
            return self._done(command, known["reason"], {"verdict": known["verdict"], "decision_id": known["decision_id"]}, evidence=known["evidence"])
        evidence = engine.host.keep_file(client_id, command["run_id"], evidence_file(experiment), records.canonical(
            {"experiment_id": experiment["experiment_id"], "a": a, "b": b, "reconciliation": reconciliation, "split_read": read["details"]}).encode("utf-8"))
        kept = self.store.put("decision", {**decision, "evidence": evidence})
        return self._done(command, kept["reason"], {"verdict": kept["verdict"], "decision_id": kept["decision_id"]}, evidence=evidence)

    # ---- a page that was placed, not made ------------------------------------------------------------------------------
    def _page_picture(self, command):
        """The pictures of the pages this destination names and nobody made here. It only reads, so it needs no yes."""
        return placed.take(self.engine.skill06, command, self._at())

    # ---- after a restore that did not verify ---------------------------------------------------------------------------
    def _page_unlock(self, command):
        """The live page was read and settled, so the lock the failed page.restore left is lifted."""
        page_key = command["inputs"]["page_key"]
        lifted = self.engine.recovery.clear_restore_lock(command["client_id"], command["run_id"], page_key)
        return self._done(command, f"The page {page_key} may be switched again." if lifted else f"The page {page_key} was not locked.", {"page_key": page_key})

    # ---- work an agent did, put on record ----------------------------------------------------------------------------------
    def _follow_up_review(self, command):
        """The independent review of a drafted follow-up. F26 judges it when the follow-up is to be switched on."""
        kept = self.engine.skill44.record_review(command["client_id"], command["run_id"], **command["inputs"])
        return self._done(command, "The review of the follow-up is on record.",
                          {"workflow_id": kept["body"]["workflow_id"], "passed": kept["body"]["passed"], "independent": kept["body"]["independent"]},
                          observed_version=kept["revision"])

    def _full_funnel_mark(self, command):
        """How one stage of the whole funnel ended; the stages that waited for it are then written as due."""
        client_id, run_id, asked, funnel = command["client_id"], command["run_id"], command["inputs"], self.engine.full_funnel
        stage, status, file = asked["stage"], asked["status"], asked.get("result_ref")
        if file and not file.startswith("https://"):
            self.engine.host.fetch_file(client_id, run_id, file)  # a stage is not finished by a file nobody made
        funnel.mark_stage(client_id, run_id, stage, status, result_ref=file, failure={"reason": asked.get("reason")})
        due = [one["stage"] for one in funnel.advance(client_id, run_id) if one["queued"]]
        if status != "failed":
            self._step(command, sop07.row(stage)["step"], f"Stage {stage} is {status}.")
        epic = funnel.epic(client_id, run_id)
        return self._done(command, f"Stage {stage} is {status}. " + (f"Now due: {', '.join(due)}." if due else "No other stage became due."),
                          {"stage": stage, "status": status, "due": due, "funnel": epic["body"]["status"]}, evidence=file, observed_version=epic["revision"])

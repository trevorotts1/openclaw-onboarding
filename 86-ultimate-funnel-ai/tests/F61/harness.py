"""Test harness for F61: fixtures and contract-faithful in-memory doubles.

The frozen stand-ins of F01 are used where they fit (intake, playbooks, learning ledger and the access
report). F61's rows are proven on the records the neighbouring modules leave in F04's store: the stored
page revisions of F22/F39, the Destination of F21 and the Experiment of F40. The doubles below write
those same checked records into `stand_ins.StoreStandIn`, validate every command and answer from the
frozen `actions.json`, and never touch a provider, a browser, a credential or a real home folder.
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SKILL_ROOT))

from ufa.campaign.personas import Personas  # noqa: E402
from ufa.core.contracts import records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, NotAvailable  # noqa: E402

CLIENT, RUN, WORKSPACE, LOCATION = "client-a", "run-a", "workspace-a", "location-a"
BINDING, PROMISE = "binding-a", "promise-1"
OWNER = {"kind": "owner", "id": "owner-a"}
HOSTED = "www.example.com"
NOW = "2026-12-22T14:30:00Z"
ACTIVE_STATES = ("planned", "collecting", "holding", "closed_to_analysis", "awaiting_outcome_maturity",
                 "awaiting_decision", "switching", "unresolved")


def shape(kind, **changes):
    return {**copy.deepcopy(tables.examples()["shapes"][kind]), **changes}


def example(kind, **changes):
    return {**copy.deepcopy(tables.examples()["contracts"][kind]), **changes}


def campaign_record(client_id=CLIENT, run_id=RUN, **changes):
    record = example("campaign", client_id=client_id, run_id=run_id)
    record.update(changes)
    return record


def binding_record(client_id=CLIENT, binding_id=BINDING, domain=HOSTED, **changes):
    return {**example("binding", client_id=client_id, binding_id=binding_id, domain=domain), **changes}


def access_report(client_id=CLIENT, binding_id=BINDING, connected="yes"):
    report = shape("access_report", client_id=client_id, binding_id=binding_id)
    report["domain"] = {"connected": connected,
                        "how_read": {"yes": "Read from the funnel record for this location.",
                                     "no": "The funnel record for this location shows no domain.",
                                     "unknown": "The funnel record for this location could not be read."}[connected],
                        "next_step": None if connected == "yes" else
                        ("Set-up step: connect a domain in Convert & Flow's settings. No program here can connect "
                         "one; add the domain and its DNS record yourself. "
                         "Then choose it in the funnel itself: Sites, Funnels, your funnel, Settings, Domain, Save.")}
    return report


def fact(name, value, source="workforce interview", state="confirmed"):
    return {"name": name, "value": value, "source": source, "state": state}


DEFAULT_FACTS = (
    fact("offer_name", "Evening class", "https://www.example.com/class"),
    fact("primary_action", "Register", "https://www.example.com/class"),
    fact("quality_outcome", "Attended", "https://www.example.com/class"),
    fact("audience_solo", "Solo founders — Stop being the whole company."),
    fact("audience_contracts", "People chasing contracts — Stop bidding. Start winning."),
    fact("audience_creators", "Creators — Turn your followers into revenue."),
)


def offer_record(client_id=CLIENT, run_id=RUN, facts=None, confirmed=True, restricted_category=None,
                 name="Evening class", revision=1):
    body = shape("offer", name=name, facts=[dict(f) for f in (facts if facts is not None else DEFAULT_FACTS)],
                 restricted_category=restricted_category, confirmed=confirmed)
    return records.new("stored_record", client_id=client_id, workspace_id=WORKSPACE, location_id=LOCATION,
                       run_id=run_id, kind="offer", record_id=f"{run_id}:offer", revision=revision, body=body)


LABEL_SOURCES = {
    "meta": "https://developers.facebook.com/docs/instagram/ads-api/guides/url-tags-for-tracking",
    "google_search": "https://support.google.com/google-ads/answer/6305348",
    "youtube": "https://support.google.com/google-ads/answer/6305348",
    "tiktok": "https://ads.tiktok.com/help/article/track-offsite-web-events-with-utm-parameters",
}


def label_row(platform="meta", rule_section="campaign", confirmed=False, label=None, value=None,
              confirmed_on=None, source=None):
    """One row of the label table; unconfirmed rows keep label, value and date null."""
    return {"platform": platform, "rule_section": rule_section, "label": label, "value": value,
            "source": source or LABEL_SOURCES[platform], "confirmed_on": confirmed_on, "confirmed": confirmed}


class HostDouble:
    """The host's file part only, in memory: where page revisions keep their stored HTML."""

    def __init__(self):
        self.files = {}

    def keep_file(self, client_id, run_id, path, content):
        self.files[(client_id, run_id, path)] = bytes(content)
        return path

    def fetch_file(self, client_id, run_id, path):
        try:
            return self.files[(client_id, run_id, path)]
        except KeyError:
            raise NotAvailable(f"{path!r} is not a file of this run") from None


PAGE_PARTS = {
    "eyebrow": "Free evening class",
    "headline": "Outline your book in one evening.",
    "support": "Start today",
    "button": "Register",
    "offer": "Free class on Thursday.",
    "phone_button": "Register now",
    "why": "Writing a book is hard.",
    "solution": "Plan one chapter at a time.",
    "form_headline": "Save your seat",
    "form_label": "First name",
    "form_button": "Save my seat",
    "proof": "Trusted by careful writers.",
    "footer": "Evening class. All rights reserved.",
}
B0_CHANGES = {"headline": "Outline your book tonight.", "support": "Begin today",
              "why": "Writing a first draft is easier.", "form_headline": "Reserve your seat"}
B_CHANGES = {
    "B0": B0_CHANGES,
    "B1": {},
    "B2": {},
    "B3": {"headline": "Outline your whole book tonight."},
    "B4": {"button": "Join tonight", "form_button": "Reserve my seat"},
    "B5": {"offer": "Free class on Friday."},
    "B6": {"phone_button": "Save my seat now"},
    "B7": {},
    "B8": {"proof": "Trusted by 200 careful writers."},
}
WORD_SCOPE_BREAKS = {
    "footer": {"footer": "Copyright somebody else."},
    "second_band": {"solution": "A second section changed out of turn."},
    "form_body": {"form_label": "Your email address"},
    "hero": {"headline": "A hero headline no later idea names."},
}


def page_html(**changes):
    """One stored design system 2 page with named sections; `changes` swaps visible words only."""
    p = {**PAGE_PARTS, **changes}
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Evening class</title>'
        '<style>.sl-cta{color:#112233}</style></head><body>'
        f'<section class="sl-opening" data-block="hero-type-led" data-section="1">'
        f'<p class="sl-opening-eyebrow">{p["eyebrow"]}</p>'
        f'<h1 class="sl-opening-headline">{p["headline"]}</h1>'
        f'<p class="sl-opening-support">{p["support"]}</p>'
        f'<a class="sl-cta sl-opening-button" href="#signup">{p["button"]}</a></section>'
        f'<section class="sl-offer" data-block="offer-strip" data-section="2"><p>{p["offer"]}</p></section>'
        f'<section class="sl-phone" data-block="sticky-phone-button" data-section="3">'
        f'<a class="sl-cta">{p["phone_button"]}</a></section>'
        f'<section class="sl-story" data-block="why-texture-band" data-section="4"><h2>{p["why"]}</h2></section>'
        f'<section class="sl-offer" data-block="solution-light-field" data-section="5"><p>{p["solution"]}</p></section>'
        f'<section class="sl-opening" data-block="closing-registration-strip" data-section="6">'
        f'<h2 class="sl-opening-headline">{p["form_headline"]}</h2>'
        f'<form id="signup" action="#"><label>{p["form_label"]}</label>'
        f'<input type="text" name="first_name">'
        f'<button class="sl-cta" type="submit">{p["form_button"]}</button></form></section>'
        f'<section class="sl-proof" data-block="proof-strip" data-section="7"><p>{p["proof"]}</p></section>'
        f'<section class="sl-footer" data-block="footer" data-section="8"><p>{p["footer"]}</p></section>'
        '</body></html>')


class Skill71Double:
    """F22's three actions F61 sends, storing checked page_revision records in the store.

    look_status: {"A": "passed"|"blocked"|..., "B": ...}; store_a/store_b: whether the revision is
    really stored (False plays a builder that answers done and stores nothing); question_added False
    plays F22 leaving the question block out. b_differs is written over version B's stored record, to play
    a builder that changed more than its one idea allows."""

    module = "skill71"

    def __init__(self, store, *, now=None, world="works", look_status=None, store_a=True, store_b=True,
                 question_added=True, question_why=None, lie_about_look=False, b_differs=None, host=None,
                 word_scope_break=None):
        self.store, self.now = store, now or stand_ins.Clock()
        self.world = world
        self.look_status = dict(look_status or {})
        self.store_a, self.store_b = store_a, store_b
        self.question_added, self.question_why = question_added, question_why
        self.lie_about_look, self.b_differs = lie_about_look, dict(b_differs or {})
        self.host, self.word_scope_break = host, word_scope_break
        self.calls = []

    def _at(self):
        return records.time_text(self.now())

    def _look(self, run_id, page_key, version, rev):
        status = self.look_status.get(version, "passed")
        file = f"runs/{run_id}/{page_key}/{version}/r{rev}-look.json"
        if status == "passed":
            return records.check_shape("look_receipt", {"status": "passed", "round": 1, "average": 8.8,
                                                        "failing_lines": [], "automatic_fails": [],
                                                        "file": file, "sha256": "0" * 64})
        return records.check_shape("look_receipt", {"status": status, "round": 3 if status == "blocked" else 1,
                                                    "average": None, "failing_lines": ["section 1 hero: not ready"],
                                                    "automatic_fails": [], "file": file, "sha256": "0" * 64})

    def _design(self, run_id, page_key, version, rev):
        return records.check_shape("design_record", {
            "layout": "cover-story", "direction": "bold-stage", "token_version": "1", "sections": ["hero", "close"],
            "file": f"runs/{run_id}/{page_key}/{version}/r{rev}-design-record.json", "sha256": "0" * 64})

    def _destination_id(self, client_id, run_id, page_key):
        found = [d for d in (self.store.find(client_id, "destination", run_id=run_id) or [])
                 if any(p["page_key"] == page_key for p in d["pages"])]
        return found[-1]["destination_id"] if found else None

    def _put(self, command, page_key, version, version_b, *, store_it, page_kind=None, temperature=None,
             promise_id=None, offer_revision=1, form_id=None):
        client_id, run_id = command["client_id"], command["run_id"]
        record_id = f"{run_id}:{page_key}:{version}"
        rev = 1
        while self.store.get(client_id, "page_revision", record_id, revision=rev) is not None:
            rev += 1
        look = self._look(run_id, page_key, version, rev)
        design = self._design(run_id, page_key, version, rev)
        pictures = [{"view": "phone", "file": f"runs/{run_id}/{page_key}/{version}/r{rev}-390.png"},
                    {"view": "desktop", "file": f"runs/{run_id}/{page_key}/{version}/r{rev}-1440.png"}]
        html_file = f"runs/{run_id}/{page_key}/{version}/r{rev}.html"
        if self.host is not None:
            changes = dict(B_CHANGES.get((version_b or {}).get("idea"), {})) if version == "B" else {}
            changes.update(WORD_SCOPE_BREAKS.get(self.word_scope_break, {}) if version == "B" else {})
            self.host.keep_file(client_id, run_id, html_file, page_html(**changes).encode("utf-8"))
        body = records.check_shape("page_revision", {
            "page_key": page_key, "version": version, "page_kind": page_kind or "opt_in",
            "visitor_temperature": temperature or "cold", "promise_id": promise_id,
            "html_file": html_file, "paste_ready_file": f"runs/{run_id}/{page_key}/{version}/r{rev}-paste.html",
            "pictures": pictures, "copy_revision": offer_revision, "creative_ids": [], "form_id": form_id,
            "scripts": [], "destination_id": self._destination_id(client_id, run_id, page_key),
            "design_system": 2, "design_record": design, "look_receipt": look, "version_b": version_b,
            "undo_point": None, "needs_look": look["status"] != "passed",
            **(self.b_differs if version == "B" else {})})
        record = records.new("stored_record", client_id=client_id, workspace_id=command["workspace_id"],
                             location_id=command["location_id"], run_id=run_id, kind="page_revision",
                             record_id=record_id, revision=rev, body=body)
        if store_it:
            self.store.put("page_revision", record)
        details = {"page_key": page_key, "version": version, "revision": rev, "html_file": html_file,
                   "pictures": pictures, "design_record": design, "look_receipt": look, "version_b": version_b}
        return rev, look, details

    def handle(self, command):
        records.check("command", command)
        self.calls.append(copy.deepcopy(command))
        at, action = self._at(), command["action"]
        if action not in ("page.build", "page.build_version_b", "page.add_question"):
            return records.result_for(command, "refused", "This is not something this part can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        if self.world == "refuses":
            return records.result_for(command, "refused", "Skill 71 refused the step.", at,
                                      failure_code="provider_refused", recovery_action="Read what Skill 71 says, then ask again.")
        if self.world == "no_answer":
            return records.result_for(command, "unknown", "Skill 71 did not answer.", at)
        inputs, run_id = command["inputs"], command["run_id"]
        if action == "page.build":
            page_key = inputs["page_key"]
            rev, look, details = self._put(
                command, page_key, "A", None, store_it=self.store_a, page_kind=inputs["page_kind"],
                temperature=inputs["visitor_temperature"], promise_id=inputs["promise_id"],
                offer_revision=inputs["offer_revision"], form_id=inputs["form_id"])
            ref = [{"kind": "page", "id": f"{run_id}:{page_key}:A", "revision": rev}]
            if look["status"] != "passed" and not self.lie_about_look:
                return records.result_for(command, "failed", f"The page for {page_key} is not offered: the look is {look['status']}.", at,
                                          failure_code="check_failed", recovery_action="Fix the lines still failing, then build the page again.",
                                          details={"look_receipt": look, "failing_lines": look["failing_lines"]},
                                          object_refs=ref, observed_version=rev, evidence=look["file"])
            return records.result_for(command, "done", f"Built page {page_key}, version A, revision {rev}; the look passed.", at,
                                      details=details, object_refs=ref, observed_version=rev, evidence=look["file"])
        if action == "page.build_version_b":
            page_key, idea = inputs["page_key"], inputs["idea"]
            base = self.store.get(command["client_id"], "page_revision", f"{run_id}:{page_key}:A",
                                  revision=inputs["from_revision"])
            if base is None:
                return records.result_for(command, "refused", f"There is no stored page revision for {page_key} at revision {inputs['from_revision']}.", at,
                                          failure_code="missing_prerequisite", recovery_action="Build version A of the page first.")
            if idea == "B2" and not inputs["picture_approval_id"]:
                return records.result_for(command, "refused", "Idea B2 makes one paid picture, which needs its own owner approval first.", at,
                                          failure_code="not_authorized", retry="after_owner",
                                          recovery_action="Ask the owner to approve the paid picture for idea B2, then ask again.")
            base_body = base["body"]
            version_b = records.check_shape("version_b_record", {
                "idea": idea, "reason": inputs["reason"], "number_to_move": inputs["number_to_move"],
                "unchanged": ["the look", "the form", "every picture"],
                "file": f"runs/{run_id}/{page_key}/B/version-b.json", "sha256": "0" * 64})
            rev, look, details = self._put(
                command, page_key, "B", version_b, store_it=self.store_b, page_kind=base_body.get("page_kind"),
                temperature=base_body.get("visitor_temperature"), promise_id=base_body.get("promise_id"),
                offer_revision=base_body.get("copy_revision") or 1, form_id=base_body.get("form_id"))
            ref = [{"kind": "page", "id": f"{run_id}:{page_key}:B", "revision": rev}]
            if look["status"] != "passed" and not self.lie_about_look:
                return records.result_for(command, "failed", f"The page for {page_key} version B is not offered: the look is {look['status']}.", at,
                                          failure_code="check_failed", recovery_action="Fix the lines still failing, then build version B again.",
                                          details={"look_receipt": look, "failing_lines": look["failing_lines"]},
                                          object_refs=ref, observed_version=rev, evidence=look["file"])
            return records.result_for(command, "done", f"Built page {page_key}, version B, revision {rev}; the look passed.", at,
                                      details=details, object_refs=ref, observed_version=rev, evidence=look["file"])
        # page.add_question
        page_key, version, revision = inputs["page_key"], inputs["version"], inputs["revision"]
        client_id, record_id = command["client_id"], f"{run_id}:{page_key}:{version}"
        record = self.store.get(client_id, "page_revision", record_id, revision=revision)
        if record is None:
            return records.result_for(command, "refused", f"There is no stored page revision for {page_key} at revision {revision}.", at,
                                      failure_code="missing_prerequisite", recovery_action="Build the page first.")
        destinations = [d for d in (self.store.find(client_id, "destination", run_id=run_id) or [])
                        if any(p["page_key"] == page_key for p in d["pages"])]
        if not destinations or destinations[-1].get("default_page_key") != page_key:
            return records.result_for(command, "refused", "The question block is added to the default page only.", at,
                                      failure_code="invalid_input", recovery_action="Add the block to the default page.")
        body = record["body"]
        if not self.question_added:
            why = self.question_why or "the page does not carry the tokens and section styles the block draws with (--sl-color-accent)"
            return records.result_for(command, "done",
                                      f"The question block was left out: {why}. The plan offers the quiz link (F63) instead.", at,
                                      details={"page_key": page_key, "version": version, "revision": revision, "added": False,
                                               "why_not": why, "html_file": body["html_file"]},
                                      object_refs=[{"kind": "page", "id": record_id, "revision": revision}], observed_version=revision)
        new_rev = revision + 1
        while self.store.get(client_id, "page_revision", record_id, revision=new_rev) is not None:
            new_rev += 1
        new_body = copy.deepcopy(body)
        new_body.update(html_file=f"runs/{run_id}/{page_key}/{version}/r{new_rev}.html", undo_point=revision,
                        look_receipt=None, needs_look=True)  # F22 does not look at the page again by itself
        new_record = records.new("stored_record", client_id=client_id, workspace_id=command["workspace_id"],
                                 location_id=command["location_id"], run_id=run_id, kind="page_revision",
                                 record_id=record_id, revision=new_rev, body=new_body)
        self.store.put("page_revision", new_record)
        return records.result_for(command, "done",
                                  f"Added the question block under the first section as revision {new_rev} of page {page_key}.", at,
                                  details={"page_key": page_key, "version": version, "revision": new_rev, "added": True,
                                           "why_not": None, "html_file": new_body["html_file"]},
                                  object_refs=[{"kind": "page", "id": record_id, "revision": new_rev}], observed_version=new_rev)


class ExperimentsDouble:
    """F40's `test.register` and `active_test`: stores the Experiment record the frozen contract defines."""

    module = "experiments"

    def __init__(self, store, *, now=None, world="works", strict_revisions=True):
        self.store, self.now, self.world, self.strict_revisions = store, now or stand_ins.Clock(), world, strict_revisions
        self.calls = []

    def _at(self):
        return records.time_text(self.now())

    def active_test(self, client_id, run_id, page_key):
        if not client_id:
            raise NoClient("no client is named")
        found = [e for e in (self.store.find(client_id, "experiment", run_id=run_id) or [])
                 if e["route"]["page_key"] == page_key and e["state"] in ACTIVE_STATES]
        return found[-1] if found else None

    def handle(self, command):
        records.check("command", command)
        self.calls.append(copy.deepcopy(command))
        at = self._at()
        if command["action"] != "test.register":
            return records.result_for(command, "refused", "This is not something this part can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        if self.world == "refuses":
            return records.result_for(command, "refused", "Experiment registration refused it.", at,
                                      failure_code="provider_refused", recovery_action="Read what it says, then ask again.")
        if self.world == "no_answer":
            return records.result_for(command, "unknown", "Experiment registration did not answer.", at)
        args, target = command["inputs"], command["target"]
        client_id, run_id = command["client_id"], command["run_id"]
        if target.get("kind") != "experiment":
            return records.result_for(command, "refused", "A registered test names an experiment as its target.", at,
                                      failure_code="invalid_input", recovery_action="Send the command with an experiment target.")
        experiment_id, page_key = target["id"], args["page_key"]
        destinations = [d for d in (self.store.find(client_id, "destination", run_id=run_id) or [])
                        if any(p["page_key"] == page_key for p in d["pages"])]
        if not destinations:
            return records.result_for(command, "refused", f"Page {page_key} is not in this campaign's destination.", at,
                                      failure_code="missing_prerequisite", recovery_action="Save the page in the destination first.")
        destination = destinations[-1]
        slots = {v["version"]: v for v in next(p for p in destination["pages"] if p["page_key"] == page_key)["versions"]}
        if sorted(slots) != ["A", "B"]:
            return records.result_for(command, "refused", f"Page {page_key} needs two stored versions, A and B.", at,
                                      failure_code="missing_prerequisite", recovery_action="Build both versions of the page first.")
        if slots["A"]["revision"] != args["baseline_revision"] or slots["B"]["revision"] != args["challenger_revision"]:
            return records.result_for(command, "refused", "The destination names other revisions than the test asks for.", at,
                                      failure_code="stale_revision", retry="after_fresh_diff",
                                      recovery_action="Read the destination's two versions, then register those revisions.")
        a_ref = self.store.get(client_id, "page_revision", f"{run_id}:{page_key}:A", revision=args["baseline_revision"])
        b_ref = self.store.get(client_id, "page_revision", f"{run_id}:{page_key}:B", revision=args["challenger_revision"])
        if self.strict_revisions and a_ref is None:
            return records.result_for(command, "refused", "Version A is not stored for this page.", at,
                                      failure_code="missing_prerequisite", recovery_action="Store version A first.")
        if self.strict_revisions and b_ref is None:
            return records.result_for(command, "refused", "Version B is not stored for this page.", at,
                                      failure_code="missing_prerequisite", recovery_action="Store version B first.")
        if b_ref is not None and b_ref["body"].get("version_b") != args["version_b"]:
            return records.result_for(command, "refused", "The Version B record given is not the one stored with version B.", at,
                                      failure_code="invalid_input", recovery_action="Register from the stored Version B record.")
        if self.strict_revisions and b_ref is not None and not b_ref["body"].get("version_b"):
            return records.result_for(command, "refused", "Version B carries no Version B record.", at,
                                      failure_code="missing_prerequisite", recovery_action="Build version B as one named idea first.")
        existing = self.store.get(client_id, "experiment", experiment_id)
        if existing is not None:
            return records.result_for(command, "done", f"Test {experiment_id} is already registered on page {page_key}.", at,
                                      details={"experiment_id": experiment_id, "page_key": page_key},
                                      object_refs=[{"kind": "experiment", "id": experiment_id, "revision": existing["revision"]}],
                                      prior_version=existing["revision"], observed_version=existing["revision"])
        active = self.active_test(client_id, run_id, page_key)
        if active is not None:
            return records.result_for(command, "refused", f"Another test is already active on page {page_key}.", at,
                                      failure_code="conflict", retry="after_fresh_diff",
                                      recovery_action="Wait for the active test to finish or pick another page.")
        a_body = a_ref["body"] if a_ref is not None else {}
        experiment = records.new("experiment", **{k: command[k] for k in records.SCOPE},
                                 experiment_id=experiment_id, revision=1, state="planned",
                                 route={"destination_id": destination["destination_id"], "page_key": page_key},
                                 page_kind=a_body.get("page_kind") or "opt_in",
                                 visitor_temperature=a_body.get("visitor_temperature") or "cold",
                                 owner=command["principal"]["id"],
                                 hypothesis=" ".join(str(f"{args['version_b']['idea']} should move {args['version_b']['number_to_move']}: {args['version_b']['reason']}").split())[:300],
                                 unit="visitor", eligible=f"Visitors of page {page_key} only; other pages are not enrolled.",
                                 baseline_rate=args["baseline_rate"], spend_limit=copy.deepcopy(args["spend_limit"]),
                                 undo=f"Version A revision {args['baseline_revision']} stays stored and goes back in.",
                                 baseline={"version": "A", "revision": args["baseline_revision"]},
                                 challenger={"version": "B", "revision": args["challenger_revision"]},
                                 version_b=copy.deepcopy(args["version_b"]),
                                 stopping_rule={"min_days": args["min_days"], "max_enrollment_days": args["max_enrollment_days"],
                                                "target_total": args["target_total"]},
                                 outcome={"metric": args["metric"], "window_days": args["outcome_window_days"],
                                          "min_gain_points": args["min_gain_points"]},
                                 quality=copy.deepcopy(args["quality"]), decision=None, frozen_evidence=None,
                                 authority="ask_owner", old_route=None, new_route=None, recovery_status="ready")
        self.store.put("experiment", experiment)
        return records.result_for(command, "done",
                                  f"Registered test {experiment_id} on page {page_key}: version A revision {args['baseline_revision']} against version B revision {args['challenger_revision']}.", at,
                                  details={"experiment_id": experiment_id, "page_key": page_key},
                                  object_refs=[{"kind": "experiment", "id": experiment_id, "revision": 1}],
                                  prior_version=0, observed_version=1)


class RoutesDouble:
    """F21's `destination.save`: stores the checked Destination record (its only writer)."""

    module = "routes"

    def __init__(self, store, *, now=None, world="works"):
        self.store, self.now, self.world = store, now or stand_ins.Clock(), world
        self.calls = []

    def handle(self, command):
        records.check("command", command)
        self.calls.append(copy.deepcopy(command))
        at = self._at()
        if command["action"] != "destination.save":
            return records.result_for(command, "refused", "This is not something this part can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        if self.world == "refuses":
            return records.result_for(command, "refused", "The destination was refused.", at,
                                      failure_code="provider_refused", recovery_action="Read what it says, then ask again.")
        inputs, target = command["inputs"], command["target"]
        if target.get("kind") != "destination":
            return records.result_for(command, "refused", "A new destination is named by the command's target.", at,
                                      failure_code="invalid_input", recovery_action="Send a destination target.")
        destination_id = inputs["destination_id"] or target["id"]
        client_id, run_id = command["client_id"], command["run_id"]
        existing = self.store.get(client_id, "destination", destination_id)
        current = existing["revision"] if existing else 0
        if command["expected_revision"] != current:
            return records.result_for(command, "refused", "It has changed since you last saw it.", at,
                                      failure_code="stale_revision", retry="after_fresh_diff",
                                      recovery_action="Look at the present version first.", prior_version=command["expected_revision"],
                                      observed_version=current)
        revision = current + 1
        record = {
            "schema_version": records.SCHEMA_VERSION, **{k: command[k] for k in records.SCOPE},
            "destination_id": destination_id, "revision": revision, "promise_id": inputs["promise_id"],
            "target": copy.deepcopy(inputs["target"]), "link_version": revision,
            "source_precision": "ad_set" if any(p["rules"] for p in inputs["pages"]) else "default",
            "approved_default": {"target": copy.deepcopy(inputs["target"]), "approval_id": inputs["default_approval_id"]},
            "approved_tags": list(inputs["approved_tags"]), "default_page_key": inputs["default_page_key"],
            "pages": copy.deepcopy(inputs["pages"]),
        }
        records.check("destination", record)
        saved = self.store.put("destination", record)
        links = []
        for page in saved["pages"]:
            tag = page["rules"].get("audience_tag")
            if page["address"] and tag:
                links.append(records.check_shape("link", {"page_key": page["page_key"], "audience_tag": tag,
                                                          "place": "meta", "address": page["address"] + "?aud=" + tag}))
        return records.result_for(command, "done", f"Saved destination {destination_id} at revision {revision}.", at,
                                  details={"destination_id": destination_id, "revision": revision, "links": links},
                                  object_refs=[{"kind": "destination", "id": destination_id, "revision": revision}],
                                  prior_version=existing["revision"] if existing else None, observed_version=revision)

    def _at(self):
        return records.time_text(self.now())


class HistoryDouble:
    """F39's two reading questions (page_revision, undo_points) over F04's records."""

    module = "history"

    def __init__(self, store):
        self.store, self.calls = store, []
        self.host = getattr(store, "host", None)

    def page_revision(self, client_id, run_id, record_id, *, revision=None):
        if not isinstance(client_id, str) or not client_id.strip():
            raise NoClient("no client is named")
        self.calls.append(("page_revision", client_id, run_id, record_id, revision))
        found = self.store.get(client_id, "page_revision", record_id, revision=revision)
        if found is None or found.get("run_id") != run_id:
            return None
        return found

    def undo_points(self, client_id, run_id, record_id):
        found = self.page_revision(client_id, run_id, record_id)
        if found is None:
            return None
        return [self.store.get(client_id, "page_revision", record_id, revision=n)
                for n in range(found["revision"] - 1, 0, -1)]


class World:
    """One campaign run wired with the frozen stand-ins and the in-memory doubles above."""

    def __init__(self, *, client_id=CLIENT, run_id=RUN, facts=None, offer_confirmed=True, restricted_category=None,
                 connected="yes", domain=HOSTED, labels=None, look_status=None, store_b=True, store_a=True,
                 experiment_strict=True, ledger=None, playbook_rules=None, question_added=True,
                 question_why=None, skill_world="works", experiments_world="works", routes_world="works",
                 lie_about_look=False, b_differs=None, word_scope_break=None):
        self.client_id, self.run_id = client_id, run_id
        self.binding_id = BINDING if client_id == CLIENT else f"binding-{client_id}"
        self.clock = stand_ins.Clock()
        self.host = HostDouble()
        self.store = stand_ins.StoreStandIn(host=self.host, now=self.clock)
        self.store.put("campaign", campaign_record(client_id=client_id, run_id=run_id))
        self.offer = offer_record(client_id=client_id, run_id=run_id, facts=facts, confirmed=offer_confirmed,
                                  restricted_category=restricted_category)
        self.store.put("offer", self.offer)
        self.binding = binding_record(client_id=client_id, binding_id=self.binding_id, domain=domain)
        self.report = access_report(client_id=client_id, binding_id=self.binding_id, connected=connected)
        self.access = stand_ins.ModuleStandIn("access", answers={
            "binding": lambda c, b: copy.deepcopy(self.binding) if (c, b) == (client_id, self.binding_id) else None,
            "report": lambda c, b: copy.deepcopy(self.report) if (c, b) == (client_id, self.binding_id) else None})
        self.intake = stand_ins.ModuleStandIn("intake", answers={
            "offer": lambda c, r: copy.deepcopy(self.store.get(c, "offer", f"{r}:offer")) if c == client_id else None})
        self.playbook_rules = copy.deepcopy(playbook_rules) if playbook_rules is not None else shape("playbook_rules")
        self.playbooks = stand_ins.ModuleStandIn("playbooks", answers={
            "rules": lambda c, r: copy.deepcopy(self.playbook_rules) if c == client_id else None})
        self.ledger = ledger if ledger is not None else stand_ins.LearningLedgerStandIn()
        self.skill71 = Skill71Double(self.store, now=self.clock, world=skill_world, look_status=look_status,
                                     store_a=store_a, store_b=store_b, question_added=question_added,
                                     question_why=question_why, lie_about_look=lie_about_look,
                                     b_differs=b_differs, host=self.host, word_scope_break=word_scope_break)
        self.experiments = ExperimentsDouble(self.store, now=self.clock, world=experiments_world,
                                             strict_revisions=experiment_strict)
        self.routes = RoutesDouble(self.store, now=self.clock, world=routes_world)
        self.history = HistoryDouble(self.store)
        self.personas = Personas(self.store, intake=self.intake, playbooks=self.playbooks, routes=self.routes,
                                 skill71=self.skill71, history=self.history, experiments=self.experiments,
                                 learning_ledger=self.ledger, access=self.access, now=self.clock, labels=labels)

    def propose_and_confirm(self, decisions=None, request="three pages, different angles and audiences, two versions each"):
        proposal = self.personas.propose(self.client_id, self.run_id, request=request)
        if decisions is None:
            decisions = [{"tag": a["tag"], "decision": "keep"} for a in proposal["body"]["audiences"]]
        confirmed = self.personas.decide(self.client_id, self.run_id, decisions, principal=OWNER)
        return proposal, confirmed

    def build(self, **more):
        args = {"promise_id": PROMISE, "binding_id": self.binding_id}
        args.update(more)
        return self.personas.build_plan(self.client_id, self.run_id, **args)

    def commands(self, double, action=None):
        return [c for c in double.calls if action in (None, c.get("action"))]

    def revisions(self):
        return self.store.find(self.client_id, "page_revision", run_id=self.run_id) or []

    def experiments_stored(self):
        return self.store.find(self.client_id, "experiment", run_id=self.run_id) or []

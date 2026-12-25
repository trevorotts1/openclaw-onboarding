"""SPLITREAL: one client walked from the owner's first yes to a promoted winner, by the run script alone.

Two audiences, a page for each in two versions, and one split between the two versions of a page, all the way to its end:
every step is a process of its own, and this test writes no record. What the store holds, the engine's own commands put there.

Played, and nothing else: the client's Convert & Flow account (its browser steps, its two public lists, its custom fields and
the page a visitor sees), Command Center's inbox, the browser measurements of Skill 71 as in test_real_entry.py, and the days
that pass. Each job for the account goes through Skill 6's own check of its inputs first, and each answer has the shape of Skill 6's
own receipt: a split job always ends as NEEDS_VERIFICATION, because only the owner's proof run can prove a split.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from test_real_entry import ACCOUNT, B_WORDS, CLIENT, LOCATION, REPO, RUN, SKILL6, Walk

from ufa.adapters.skill06.blocks import visible_text  # noqa: E402

SKILL44 = "44-convert-and-flow-operator"
TEST = f"{RUN}:solo:test"
PAGES = {"solo": "Solo owners", "teams": "Small teams"}
ZONE = "America/New_York"

# The account gives every new page and form an id of its own, and its public lists show the pages it holds.
OWN_IDS = ACCOUNT.replace("    return FakeSkill6()._recipe(", '''    fake, before = FakeSkill6(), asked()[:-1]
    made = [one for one in before if one["operation"] in ("funnels.create", "funnels.add_page")]
    fake.page_ids = [f"page-{len(made) + 1}"]
    fake.split_receipts["funnels.split_variant"].update(
        control_page_id=inputs.get("control_page_id"), variant_page_id=inputs.get("expected_variant_id") or "page-b",
        active=inputs.get("active"), created=inputs.get("expected_variant_id") is None, control_traffic=inputs.get("control_traffic"))
    if operation.startswith("forms."):
        form = f"form-{len([one for one in before if one['operation'] == 'forms.create']) + (operation == 'forms.create')}"
        url = f"https://app.gohighlevel.com/v2/location/{inputs['location_id']}/form-builder-v2/{form}"
        return {"status": "EDITOR_STEPS_COMPLETE", "route": {"lane": "playwright"}, "result": {
            "status": "EDITOR_STEPS_COMPLETE", "results": [{"id": "form1", "action": "form", "result": {"status": "SAVED_AND_REOPENED", "form_url": url}}]}}
    return fake._recipe(''')
CHECKED = '''from pathlib import Path
from account import answer
from recipe_cli import compile_recipe
from skill6_playwright import validate_job
def run_recipe(operation, inputs, probes, evidence_root, input_dir=None):
    validate_job(compile_recipe(operation, inputs), Path(input_dir))  # Skill 6's own check, as its host.py makes it
    return answer(operation, inputs, input_dir)
'''
LISTS = f'''import importlib.util, json
from functools import partial
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
DOMAIN = Path(__file__).with_name("domain")  # there once the owner has chosen the funnel's domain
spec = importlib.util.spec_from_file_location("real_ghl_funnels_read", {str(REPO / SKILL6 / "tools/ghl_funnels_read.py")!r})
real = importlib.util.module_from_spec(spec)
spec.loader.exec_module(real)
def account(request, timeout):
    from account import asked
    location = parse_qs(urlsplit(request.full_url).query)["locationId"][0]
    made = [one["inputs"] for one in asked() if one["operation"] in ("funnels.create", "funnels.add_page")]
    pages = [{{"_id": f"page-{{n}}", "locationId": location, "funnelId": "funnel-1", "name": one["page_name"], "stepId": f"step-{{n}}"}}
             for n, one in enumerate(made, 1)]
    # each version B stands on its page's own step
    copied = ["page-b", "page-c", "page-d"][:len([one for one in asked() if one["operation"] == "funnels.split_variant" and one["inputs"].get("expected_variant_id") is None])]
    rows = {{"funnels": [{{"_id": "funnel-1", "name": made[0]["container_name"], "locationId": location, "domainId": "domain-1" if DOMAIN.is_file() else "", "steps": [{{"pages": [one["_id"], *(copied if one["_id"] == "page-1" else [])]}} for one in pages]}}] if made else [], "count": min(len(made), 1)}}
    class Answer:
        getcode = staticmethod(lambda: 200)
        read = staticmethod(lambda: json.dumps(rows if "/funnel/list" in request.full_url else {{"pages": pages}}).encode())
    return Answer
list_funnels = real.list_funnels = partial(real.list_funnels, pit="played", opener=account)
funnel_domain = real.funnel_domain
list_pages = partial(real.list_pages, pit="played", opener=account)
'''
# Skill 6's own verifier, and so its own publish gate; only the browser session it opens is played.
VERIFIER = f'''import contextlib
from pathlib import Path
exec(compile(Path({str(REPO / SKILL6 / "tools/ghl_verify.py")!r}).read_text(encoding="utf-8"), "ghl_verify.py", "exec"))
_live_browser_session = contextlib.nullcontext
'''
CAF = '''#!/usr/bin/env bash
exec python3 - "$0.json" "$@" <<'PY'
import json, sys
from pathlib import Path
book, words = Path(sys.argv[1]), sys.argv[2:]
fields = json.loads(book.read_text()) if book.is_file() else []
if words[3:5] == ["custom-fields", "create"]:
    said = {"id": f"field-{len(fields) + 1}", "name": words[words.index("--name") + 1], "dataType": words[words.index("--data-type") + 1]}
    book.write_text(json.dumps([*fields, said]))
else:
    said = {"customFields": fields} if words[-1] == "custom-fields" else {"tags": []}
print(json.dumps(said))
PY
'''
# The days that pass, and the client's public page as a visitor's browser gets it: both reach the run script's own process only.
DAYS = '''import datetime, io, os, urllib.request
class Later(datetime.datetime):
    @classmethod
    def now(cls, tz=None):
        return super().now(tz) + datetime.timedelta(days=int(os.environ["WALK_DAYS"]))
datetime.datetime = Later
real = urllib.request.urlopen
def visit(url, *more, **named):
    if not str(getattr(url, "full_url", url)).startswith("https://www.example.com/"):
        return real(url, *more, **named)
    with open(os.environ["WALK_LIVE_PAGE"], "rb") as page:
        said = io.BytesIO(page.read())
    said.status = 200
    return said
urllib.request.urlopen = visit
'''


class TestFromTheOwnersYesToAPromotedWinner(Walk):
    def setUp(self):
        self.days = 0
        super().setUp()
        tools = self.box / "skills" / SKILL6 / "tools"
        for name, text in {"account.py": OWN_IDS, "ghl_funnels_read.py": LISTS, "ghl_verify.py": VERIFIER, "playwright_recipes/host.py": CHECKED}.items():
            (tools / name).unlink()
            (tools / name).write_text(text, encoding="utf-8")
        self.lay(f"{SKILL44}/tools/engine", {"caf": CAF})
        (self.box / "skills" / SKILL44 / "tools/engine/caf").chmod(0o755)
        self.asked_of_the_account = tools / "asked.jsonl"
        (self.folder / "clock").mkdir()
        (self.folder / "clock/sitecustomize.py").write_text(DAYS, encoding="utf-8")
        self.live = self.folder / "live.html"
        self.env.update(PYTHONPATH=str(self.folder / "clock"), WALK_LIVE_PAGE=str(self.live),
                        GOHIGHLEVEL_API_KEY="made-up-access-value", GOHIGHLEVEL_LOCATION_ID=LOCATION)
        self.pass_days(0)

    # ---- the days, the owner and the client's account ------------------------------------------------------------
    def now(self):
        return datetime.now(timezone.utc) + timedelta(days=self.days)

    def pass_days(self, days):
        self.days += days
        self.env["WALK_DAYS"] = str(self.days)

    def at(self, **after):
        return (self.now() + timedelta(**after)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def agreed(self, inbox, kind, action, thing, plan):
        """A yes of the kind an action needs: asked by the agent, given by the owner."""
        asked = self.ask("approval.ask", {"request": {"kind": kind, "action": action, "object": thing, "plan": plan, "audience": "Solo owners",
                                                      "amount": None, "expires_at": self.at(days=7), "undo": "The page goes back to one version."}})
        inbox.owner_decides(asked["approval_id"], via="chat")
        return "--approval", asked["approval_id"]

    def orders(self):
        return [json.loads(line) for line in self.asked_of_the_account.read_text(encoding="utf-8").splitlines()]

    def show_visitors(self, page_id):
        """What Convert & Flow serves once this page is the one a visitor gets: its code blocks, with the builder's own markup around each."""
        codes = [one["code"] for one in self.orders() if one["operation"] == "pages.install_code" and f"/page-builder/{page_id}" in one["inputs"]["start_url"]]
        self.assertTrue(codes, page_id)
        self.live.write_text("<html><body>" + "".join(f"<div class='c-custom-code'>{code}</div>" for code in codes) + "</body></html>", encoding="utf-8")

    def counted(self, kind, handed_over):
        said = self.typed("count", "--client", CLIENT, "--run", RUN, "--kind", kind, "--file", self.file(f"{kind}.json", handed_over))
        self.assertEqual(("done", len(handed_over)), (said["state"], said["counted"]), said)

    def test_two_versions_are_split_and_the_winner_becomes_the_page(self):
        fixture, inbox = self.answered_intake(), self.owners_inbox()
        inbox.clock = self.now
        for page_key in PAGES:
            words = self.run_dir / "page" / page_key  # the approved words each version B changes
            words.mkdir(parents=True)
            (words / "version-b-changes.json").write_text(json.dumps(B_WORDS), encoding="utf-8")
            (words / "version-b-approved-copy.md").write_text(B_WORDS["form_headline"] + "\n", encoding="utf-8")
        self.typed("connect", "--client", CLIENT, "--location", LOCATION, "--domain", "www.example.com", "--timezone", ZONE, "--currency", "USD")

        # the owner's yes: the offer, and two audiences
        self.ask("campaign.start", {"goal": "Fill the steady week."})
        self.ask("offer.read_profile", {})
        answers = {"audience_profile": "Solo; Teams", "offer_name": "The steady week", "primary_action": "Register for the live class", "quality_outcome": "Attended",
                   "terms": "No card needed today.", "start_date": self.at(days=60)[:10]}
        name = "audience_profile"
        while name:
            value = answers.pop(name)
            after = self.decided(inbox, "offer.answer", {"name": name, "value": value}, f'The offer\'s {name} is "{value}"', "offer")
            name = (after["next_question"] or {}).get("name")
        self.assertEqual(({}, True), (answers, after["confirmed"]))
        self.assertEqual(list(PAGES), [one["tag"] for one in self.ask("audiences.propose", {"request": "A page for each group."})["audiences"]])
        self.decided(inbox, "audiences.decide", {"decisions": [{"tag": tag, "decision": "keep"} for tag in PAGES]},
                     "Audiences: keep solo; keep teams", "audience_set")

        # both pages are planned, each in two versions with one test
        ad = {"promise": fixture.copy_map["1"]["headline"], "offer": "The steady week"}
        brief = self.ask("ads.match_page", {"supplied_ad": ad, "intent": "one product"})["ad_match_brief"]
        planned = self.ask("pages.plan", {"promise_id": "promise-1", "page_kind": "sales", "ad_match_brief": brief})
        self.assertEqual([TEST, f"{RUN}:teams:test"], planned["tests"])

        # version A of each page goes into the account, and its own funnel step is kept as the account names it
        revisions = {one["record_id"]: one for one in self.kept("page_revision")}
        shown = [set(re.findall(r"[A-Za-z]{6,}", visible_text(self.workspace(revisions[f"{RUN}:{page_key}:{version}"]["body"]["paste_ready_file"]).decode("utf-8"))))
                 for page_key in PAGES for version in "AB"]
        keywords = sorted(set.intersection(*shown))[:3]  # Skill 6 takes three, each to be read on the page
        pages, funnel = {}, None
        for page_key, page_name in PAGES.items():
            draft = self.ask("page.install", {
                "page_key": page_key, "version": "A", "revision": 1, "funnel_id": funnel, "funnel_name": None if funnel else "Steady week",
                "page_id": None, "page_name": page_name, "path": f"/{page_key}", "chooser_file": None,
                "seo": {"title": "The steady week", "description": "Own your week.", "keywords": keywords, "author": "Example Company",
                        "canonical": f"https://www.example.com/{page_key}"}})
            pages[page_key], funnel = draft["page_id"], draft["funnel_id"]
        self.assertEqual({"solo": "page-1", "teams": "page-2"}, pages)
        self.assertEqual({f"{RUN}:solo": {"step_id": "step-1", "page_name": "Solo owners"}, f"{RUN}:teams": {"step_id": "step-2", "page_name": "Small teams"}},
                         {one["record_id"]: one["body"] for one in self.kept("funnel_step")})

        # each version's own copy of the form, so a sign-up names the version it came from
        form = {"kind": "form", "id": f"{RUN}:solo"}
        fields = self.ask("form.prerequisites", {"page_key": "solo", "tags": ["ufa-solo-a", "ufa-solo-b"], "fields": [
            {"key": "visit_ref", "label": "Visit", "type": "hidden"}, {"key": "aud", "label": "Group", "type": "hidden"}]},
            *self.agreed(inbox, "automation_write", "form.prerequisites", form, "Make the two hidden fields of the form."))
        forms = {version: self.ask("form.build", {"page_key": "solo", "version": version, "plan_file": fields["plan_file"]})["form_id"] for version in "AB"}

        # publishing: no program here makes a first page live, so with the yes in hand the owner gets the clicks, and the page is recorded once it reads back live
        yes = self.agreed(inbox, "publish", "page.publish", {"kind": "page", "id": f"{RUN}:solo:A", "revision": 1}, "Publish the page for solo owners.")
        solo = {"page_key": "solo", "version": "A", "revision": 1, "page_id": pages["solo"]}
        self.live.write_text("<html><body>Nothing is here yet.</body></html>", encoding="utf-8")
        publish = ("--client", CLIENT, "--run", RUN, "--action", "page.publish", "--inputs-file")
        told = self.typed(*publish, self.file("publish.json", solo), *yes, code=3)
        self.assertIn("These have no publish yes yet: teams version A.", told["message"], "the domain opens both pages of the funnel")
        teams_yes = self.agreed(inbox, "publish", "page.publish", {"kind": "page", "id": f"{RUN}:teams:A", "revision": 1}, "Publish the page for small teams.")
        self.typed(*publish, self.file("teams.json", {**solo, "page_key": "teams", "page_id": pages["teams"]}), *teams_yes, code=3)
        told = self.typed(*publish, self.file("publish.json", solo), *yes, code=3)
        self.assertIn(f"/page-builder/{pages['solo']} and click Publish at the top right", told["recovery_action"])
        self.assertEqual(6, len(told["details"]["by_hand"]))
        self.assertEqual([False, False], [one["body"]["published"] for one in self.kept("skill06_publish")])
        (self.asked_of_the_account.parent / "domain").touch()  # the owner chooses the domain and presses Publish
        self.show_visitors(pages["solo"])
        self.assertEqual("https://www.example.com/solo", self.ask("page.publish", solo, *yes)["address"])
        [destination] = self.kept("destination")
        self.ask("destination.save", {
            **{field: destination[field] for field in ("destination_id", "promise_id", "target", "approved_tags", "default_page_key")},
            "default_approval_id": None, "pages": [
                {**page, "state": "published", "versions": [{**one, "page_id": pages[page["page_key"]] if one["version"] == "A" else None} for one in page["versions"]]}
                if page["page_key"] in pages else page for page in destination["pages"]]})

        # the split: version B is installed on its own page, then the even split starts, on the owner's yes
        def experiment():
            return next(one for one in self.kept("experiment") if one["experiment_id"] == TEST)

        def test_yes(action, plan):
            return self.agreed(inbox, "traffic_routing", action, {"kind": "experiment", "id": TEST, "revision": experiment()["revision"]}, plan)
        started = self.ask("split.start", {"experiment_id": TEST}, *test_yes("split.start", "Split the visitors of the solo page evenly."))
        self.assertEqual({"A": "page-1", "B": "page-b"}, started["page_ids"])
        self.assertEqual("collecting", experiment()["state"])
        split = [one["inputs"] for one in self.orders() if one["operation"] == "funnels.split_variant"]
        self.assertEqual([("step-1", 100, False), ("step-1", 50, True)], [(one["step_id"], one["control_traffic"], one["active"]) for one in split])

        # numbers come in: sign-ups and who came from the account, and the two lines of the Stats tab from the owner
        self.pass_days(1)
        people = [(version, f"{version.lower()}-{n}") for version in "AB" for n in range(60)]
        class_at = self.at(days=2)
        self.counted("sign_up", [{"source_record_id": f"signup-{who}", "form_id": forms[version], "channel": "web_form", "state": "completed",
                                  "environment": "live", "occurred_at": self.at(hours=-1), "contact_id": f"contact-{who}", "consent": "granted"}
                                 for version, who in people])
        self.counted("booking", [{"booking_record_id": f"booking-{who}", "event_id": "class-1", "contact_id": f"contact-{who}", "calendar_id": "calendar-1",
                                  "booking_source": "convert_and_flow", "consent": "granted", "event": {
                                      "title": "The steady week", "starts_at": class_at, "zone": ZONE, "owner_id": "owner-1"}} for _, who in people])
        self.pass_days(3)
        self.counted("attendance", [{"source_record_id": f"came-{who}", "booking_record_id": f"booking-{who}", "attendance_source": "room",
                                     "status": "attended"} for _, who in people])
        self.pass_days(11)
        self.ask("finish.end", {"experiment_id": TEST, "cohort_cutoff": self.at(minutes=-1)}, "--target-file", self.file("test.json", {"kind": "experiment", "id": TEST}))
        self.assertEqual("wait", self.ask("test.decide", {"experiment_id": TEST})["verdict"], "too early to judge")
        self.pass_days(8)
        self.assertEqual("repair", self.ask("test.decide", {"experiment_id": TEST})["verdict"], "no count is not a count of zero")
        lines = [{"version": "A", "visits": 1000, "sign_ups": 100}, {"version": "B", "visits": 1000, "sign_ups": 170}]
        self.decided(inbox, "test.give_numbers", {"experiment_id": TEST, "numbers": lines},
                     "Convert & Flow's Stats tab for the page solo shows version A: 1000 visits and 100 sign-ups and version B: 1000 visits and 170 sign-ups",
                     "split_numbers")

        # the decision, kept once with its evidence
        decided = self.ask("test.decide", {"experiment_id": TEST})
        self.assertEqual("recommend_b", decided["verdict"])
        [decision] = self.kept("decision")
        evidence = json.loads(self.workspace(decision["evidence"]))
        self.assertEqual((True, {"registration": 60, "booking": 60, "attendance": 60}),
                         (evidence["reconciliation"]["trusted"], evidence["b"]["mature_by_kind"]))

        # the winner: the owner ends the split by hand while no capture of that screen is approved, and the page is then read back
        inputs = {"experiment_id": TEST, "keep": "B", "decision_id": decided["decision_id"], "release_id": "release-1", "baseline_revision": 1, "challenger_revision": 1}
        more = (*test_yes("split.finish", "End the split and keep version B."), "--target-file", str(self.folder / "test.json"))
        by_hand = self.ask("finish.promote", inputs, *more, state="waiting_on_owner")
        self.assertTrue(any("page-b" in step for step in by_hand["steps"]))
        self.assertEqual("closed_to_analysis", experiment()["state"])
        self.show_visitors("page-b")
        self.ask("finish.promote", {**inputs, "operator_confirmed": True}, *more)

        # finished: version B is the new version A, version A before it is still there, and the result is in the client's own ledger
        self.assertEqual("verified", experiment()["state"])
        revisions = {one["record_id"]: one for one in self.kept("page_revision")}
        winner, page = revisions[f"{RUN}:solo:B"], revisions[f"{RUN}:solo:A"]
        self.assertEqual((2, self.workspace(winner["body"]["html_file"])), (page["revision"], self.workspace(page["body"]["html_file"])))
        checked = self.ask("page.check", {"page_key": "solo", "version": "A", "revision": 2, "with_look": False, "look_only": False})
        self.assertEqual((True, []), (checked["passed"], checked["failing_lines"]), "the new version A is held to the words it was built from")
        [release] = self.kept("release")
        self.assertEqual("verified", release["state"])
        learned = [line for path in (self.box / "workspace").rglob("*.jsonl") for line in path.read_text(encoding="utf-8").splitlines() if re.search(r'"winner"|"result"', line)]
        self.assertEqual(1, len(learned), "one result in the client's own learning ledger")
        self.assertEqual("planned", next(one for one in self.kept("experiment") if one["experiment_id"] == f"{RUN}:teams:test")["state"],
                         "the other group's test was never touched")


if __name__ == "__main__":
    __import__("unittest").main()

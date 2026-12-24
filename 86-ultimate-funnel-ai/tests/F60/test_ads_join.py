"""F60-J2 and F60-W4: a Google Search ad is drafted where F16 looks, and launched once, with F18's checks first."""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from world import BINDING, CLIENT, RUN, World, neighbour  # noqa: E402

from ufa.adapters.plai.draft.adapter import DRAFT_KIND, LAUNCH_KIND, _launch_id  # noqa: E402
from ufa.adapters.plai.search import route_request  # noqa: E402
from ufa.core.contracts import contract_tests, records  # noqa: E402

f16 = neighbour("F16", "fixtures")
f18 = neighbour("F18", "test_google_search")
BUDGET = {"amount_minor": 5000, "currency": "USD"}


class WatchingMcp(f16.FakeMcp):
    """F16's scripted PLAi connection, noting the launch record as it stands when `launch` is called."""

    def __init__(self, **more):
        super().__init__(**more)
        self.store, self.seen, self.tries, self.launch_fails = None, [], 0, False

    def _recorded_launch(self, payload):
        ref = payload["draft_ref"]
        held = self.store.get(CLIENT, LAUNCH_KIND, _launch_id(ref))
        self.seen.append(copy.deepcopy(held))
        self.tries += 1
        if self.launch_fails:
            raise TimeoutError("the PLAi connection did not answer the launch")
        return super()._launch_call(payload)

    launch = _recorded_launch


class TestTheSearchJoin(World):
    def setUp(self):
        binding = {**f18.binding_fixture(), "binding_id": BINDING,
                   "ad_workspace_id": f16.WORKSPACE["workspace_id"], "ad_account_id": f16.WORKSPACE["ad_account_id"]}
        self.mcp = WatchingMcp()
        self.new_box(binding=binding, plai=self.mcp)
        self.mcp.store = self.store
        self.store.put("creative", f16.creative())
        destination = f18.destination_fixture()
        for page in destination["pages"]:
            for version in page["versions"]:
                version["page_id"] = version["page_id"] or f"page-{page['page_key']}"
        self.store.put("destination", destination)
        self.ask("campaign.start", {"goal": "One sentence."})

    def plan_search(self, ad_set_id):
        spec = f18.base_spec()
        inputs = {key: spec[key] for key in ("objective", "locations", "ad", "intent_groups", "keyword_fallback")}
        done = self.ask("ads.plan_search", {"ad_set_id": ad_set_id, **inputs}, target={"kind": "ad_set", "id": ad_set_id})
        return done["details"]["plan"]

    def draft(self, ad_set_id):
        links = [l for l in self.engine.routes.links(CLIENT, RUN) if l["place"] == "google_search"]
        done = self.ask("ads.draft", {"channel": "google_search", "ad_set_id": ad_set_id, "creative_ids": ["creative-1"],
                                      "links": links}, target={"kind": "ad_set", "id": ad_set_id})
        return done["details"]["draft_ref"]

    def owner_yes(self, ad_set_id):
        asked = self.ask("approval.ask", {"request": {
            "kind": "paid_launch", "action": "ads.launch", "object": {"kind": "ad_set", "id": ad_set_id},
            "plan": "Launch the Google Search campaign for this ad set.", "audience": "Solo owners who searched",
            "amount": dict(BUDGET), "expires_at": "2027-01-10T00:00:00Z", "undo": "Pause the search campaign in PLAi."}},
            target={"kind": "ad_set", "id": ad_set_id})
        self.host.inbox.owner_decides(asked["details"]["approval_id"])
        return asked["details"]["approval_id"]

    def launch_command(self, ad_set_id, draft_ref, approval_refs):
        return self.command("ads.launch", {"draft_ref": draft_ref, "budget": dict(BUDGET)},
                            target={"kind": "ad_set", "id": ad_set_id}, approval_refs=approval_refs)

    def test_w4_and_j2_the_search_draft_and_its_one_launch(self):
        self.plan_search("ads-1")
        draft_ref = self.draft("ads-1")
        self.assertEqual("draft-saved-1", draft_ref)
        draft = self.store.get(CLIENT, DRAFT_KIND, draft_ref)
        self.assertEqual(("saved_draft", "google_search"),
                         (draft["body"]["mode"], draft["body"]["channel"]))  # F16's own plai_draft record
        plan = self.engine.ads.plan_of(CLIENT, RUN, "ads-1")["body"]["plan"]
        binding = self.engine.access.binding(CLIENT, BINDING)
        report = self.engine.access.report(CLIENT, BINDING)

        # without the owner's grant nothing is sent and nothing is handed to F16
        refused = self.engine.ads.handle(self.launch_command("ads-1", draft_ref, []))
        self.assertEqual(("refused", "not_authorized"), (refused["state"], refused["failure_code"]))
        self.assertEqual([], [c for c in self.mcp.calls if c == "launch"])

        approval_id = self.owner_yes("ads-1")
        command = self.launch_command("ads-1", draft_ref, [approval_id])
        # F18's handoff: the same command is ready to launch and has sent nothing
        checked = route_request("ads.launch", plan, binding=binding, access_report=report, transport=self.mcp,
                                authority=self.engine.authority, command=command,
                                object_ref={"kind": "ad_set", "id": "ads-1"}, amount=BUDGET, now=self.now())
        self.assertEqual(("ready_for_launch", False, "google_search"),
                         (checked["state"], checked["sent"], checked["request"]["channel"]))
        self.assertEqual([], [c for c in self.mcp.calls if c == "launch"])
        # F16 sends it once on the one PLAi connection; its launch record was already kept when the send went out
        sent = self.engine.ads.plai.handle(command)
        self.assertEqual("done", sent["state"], sent["message"])
        self.assertEqual(["launch"], [c for c in self.mcp.calls if c == "launch"])
        self.assertEqual(["unknown"], [held["body"]["platform_status"] for held in self.mcp.seen])
        self.assertEqual(1, self.mcp.seen[0]["revision"])
        kept = self.store.get(CLIENT, LAUNCH_KIND, _launch_id(draft_ref))
        self.assertEqual(("submitted", "campaign-1", command["request_key"]),
                         (kept["body"]["platform_status"], kept["body"]["provider_ref"], kept["body"]["request_key"]))
        # the same launch asked twice is not sent again
        again = self.engine.ads.plai.handle(command)
        self.assertEqual(("done", "submitted"), (again["state"], again["details"]["platform_status"]))
        self.assertIn("not sent again", again["message"])
        self.assertEqual(1, len([c for c in self.mcp.calls if c == "launch"]))

    def test_j2_an_unknown_answer_is_never_sent_twice(self):
        self.plan_search("ads-2")
        draft_ref = self.draft("ads-2")
        approval_id = self.owner_yes("ads-2")
        self.mcp.launch_fails = True
        first = self.engine.ads.plai.handle(self.launch_command("ads-2", draft_ref, [approval_id]))
        self.assertEqual("unknown", first["state"], first["message"])
        self.assertEqual("unknown", self.mcp.seen[-1]["body"]["platform_status"])  # recorded first, as unknown
        self.assertEqual("unknown", self.store.get(CLIENT, LAUNCH_KIND, _launch_id(draft_ref))["body"]["platform_status"])
        self.assertEqual(1, self.mcp.tries)
        self.mcp.launch_fails = False
        second = self.engine.ads.plai.handle(self.launch_command("ads-2", draft_ref, [approval_id]))
        self.assertEqual("unknown", second["state"])
        self.assertIn("never send this launch again", second["recovery_action"])
        self.assertEqual(1, self.mcp.tries)


if __name__ == "__main__":
    unittest.main()

"""F11-A1: no self-approval, duplicate selections, invented IDs, stale approvals or
generation charge before the selection and budget conditions.

Run from 86-ultimate-funnel-ai:  python3 -m unittest discover -s tests/F11 -p 'test_*.py'
"""
import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import f11_kit  # noqa: E402
from ufa.core.contracts import contract_tests, records  # noqa: E402

BASE = f11_kit.BASE_OVERLAYS


def ad_set_of(world):
    return f11_kit.read_json(world.run_dir, "ads/ad-set.json")


def selection_of(world):
    return f11_kit.read_json(world.run_dir, "working/s1-selection.json")


def owner_choice_path(world):
    return world.run_dir / "ads" / "s1-selection.json"


class TestPropose(unittest.TestCase):
    """ads.propose ranks the existing S1 overlay lines by fit, offers ten and keeps the full set."""

    def test_ranks_by_fit_presents_ten_and_keeps_the_full_set(self):
        world = f11_kit.build_world(propose=True, seed_choice=False, test_case=self)
        result = records.check("result", world.proposed)
        self.assertEqual("done", result["state"], result["message"])
        ideas = result["details"]["ideas"]
        self.assertEqual(10, len(ideas))
        self.assertEqual("ads-1", result["details"]["ad_set_id"])
        self.assertEqual(BASE[0], ideas[0]["overlay"], "the line sharing the goal and offer ranks first")
        ids = [idea["creative_id"] for idea in ideas]
        self.assertEqual(len(ids), len(set(ids)))
        for idea in ideas:
            self.assertRegex(idea["fit"], r"^[^\r\n]{1,300}$")
            self.assertIn(idea["overlay"], f11_kit.OVERLAYS)
        full = ad_set_of(world)
        self.assertEqual(70, full["overlay_count"])
        self.assertEqual(70, len(full["ideas"]))
        self.assertEqual([idea["creative_id"] for idea in ideas][:10],
                         [idea["creative_id"] for idea in full["ideas"][:10]])
        self.assertEqual("creative-70", full["ideas"][-1]["creative_id"])
        self.assertFalse((world.run_dir / "working" / "s1-selection.json").exists(),
                         "a recommendation never writes the owner's selection")

    def test_a_repeat_offers_the_same_and_a_changed_offer_moves_the_revision_on(self):
        world = f11_kit.build_world(propose=True, seed_choice=False, test_case=self)
        again = records.check("result", world.adapter.handle(f11_kit.propose_command(
            command_id="command-2", request_key="request-2")))
        self.assertEqual(world.proposed["details"], again["details"])
        self.assertEqual(1, again["observed_version"])
        changed = world.adapter.handle(f11_kit.propose_command(
            command_id="command-3", request_key="request-3",
            inputs={"promise_ids": ["promise-2"], "goal": "Book sales"}))
        self.assertEqual("done", changed["state"], changed["message"])
        self.assertEqual(2, changed["observed_version"])
        self.assertEqual(1, changed["prior_version"])
        self.assertEqual(2, ad_set_of(world)["revision"])

    def test_propose_needs_the_confirmed_offer_and_clean_playbook_rules(self):
        cases = (("offer", "missing", "refused", "missing_prerequisite"),
                 ("offer", "unconfirmed", "refused", "missing_prerequisite"),
                 ("offer", "unavailable", "failed", "unavailable"),
                 ("rules", "missing", "refused", "missing_prerequisite"),
                 ("rules", "needs_review", "refused", "check_failed"),
                 ("rules", "restricted", "refused", "check_failed"),
                 ("rules", "unavailable", "failed", "unavailable"))
        for which, kind, state, code in cases:
            world = f11_kit.build_world(offer=kind if which == "offer" else "available",
                                        rules=kind if which == "rules" else "allow",
                                        propose=True, seed_choice=False, test_case=self)
            self.assertEqual((state, code), (world.proposed["state"], world.proposed["failure_code"]),
                             f"{which}:{kind}")
            self.assertTrue(world.proposed["recovery_action"])
            self.assertFalse((world.run_dir / "ads" / "ad-set.json").exists(), f"{which}:{kind}")

    def test_propose_needs_the_existing_s1_overlays_and_a_matching_receipt(self):
        world = f11_kit.build_world(with_s1_receipt=False, propose=True, seed_choice=False, test_case=self)
        self.assertEqual(("refused", "missing_prerequisite"),
                         (world.proposed["state"], world.proposed["failure_code"]))
        world = f11_kit.build_world(overlay_count=69, propose=True, seed_choice=False, test_case=self)
        self.assertEqual(("failed", "check_failed"),
                         (world.proposed["state"], world.proposed["failure_code"]))
        world = f11_kit.build_world(overlay_lines=BASE, propose=True, seed_choice=False, test_case=self)
        self.assertEqual(("refused", "missing_prerequisite"),
                         (world.proposed["state"], world.proposed["failure_code"]))
        world = f11_kit.build_world(propose=False, seed_choice=False, test_case=self)
        (world.run_dir / "working" / "s1-overlays.md").unlink()
        result = world.adapter.handle(f11_kit.propose_command())
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))

    def test_propose_refuses_a_target_that_is_not_an_ad_set(self):
        world = f11_kit.build_world(propose=False, seed_choice=False, test_case=self)
        result = world.adapter.handle(f11_kit.propose_command(target={"kind": "campaign", "id": "run-a"}))
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertFalse((world.run_dir / "ads" / "ad-set.json").exists())


class TestChoose(unittest.TestCase):
    """ads.choose keeps the owner's picks and binds them to the current human PICK-10 receipt."""

    def test_choose_binds_ids_and_revision_to_the_human_receipt(self):
        world = f11_kit.build_world(test_case=self)
        receipt = selection_of(world)
        result = records.check("result", world.adapter.handle(
            f11_kit.choose_command(["creative-1", "creative-2"])))
        self.assertEqual("done", result["state"], result["message"])
        details = result["details"]
        self.assertEqual("ads-1", details["ad_set_id"])
        self.assertEqual(["creative-1", "creative-2"], details["creative_ids"])
        self.assertEqual([{"kind": "ad_set", "id": "ads-1", "revision": 1}], result["object_refs"])
        self.assertEqual(1, result["observed_version"])
        kept = f11_kit.read_json(world.folder, details["owner_choice"])
        self.assertEqual(details["owner_choice"], result["evidence"])
        self.assertEqual(["creative-1", "creative-2"], kept["creative_ids"])
        self.assertEqual(receipt["revision"], kept["selection_revision"])
        self.assertEqual(1, kept["ad_set_revision"])
        self.assertEqual(receipt["overlays_sha256"], kept["overlays_sha256"])
        self.assertEqual(hashlib.sha256(receipt["human_reply"].encode()).hexdigest(),
                         kept["human_reply_sha256"])
        self.assertEqual(["creative-1", "creative-2"],
                         [row["creative_id"] for row in kept["selected_overlays"]])
        self.assertEqual(BASE[0], kept["selected_overlays"][0]["overlay"])
        text = owner_choice_path(world).read_text(encoding="utf-8")
        for marker in ("/" + "Volumes/", "/" + "Users/"):
            self.assertNotIn(marker, text)

    def test_a_swap_from_the_full_set_is_accepted(self):
        world = f11_kit.build_world(propose=True, seed_choice=False, test_case=self)
        top_ten = {idea["creative_id"] for idea in world.proposed["details"]["ideas"]}
        self.assertNotIn("creative-70", top_ten)
        ok, message, picks = f11_kit.ad_selection.capture(
            world.run_dir, "PICK: 1,2,3,4,5,6,7,8,9,70", ad_set_id="ads-1", ad_set_revision=1)
        self.assertTrue(ok, message)
        self.assertEqual(70, picks[-1])
        result = records.check("result", world.adapter.handle(
            f11_kit.choose_command(["creative-70"])))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual(["creative-70"], result["details"]["creative_ids"])
        swapped = next(idea for idea in ad_set_of(world)["ideas"] if idea["creative_id"] == "creative-70")
        self.assertEqual(70, swapped["overlay_index"])

    def test_no_self_approval_a_recommendation_or_a_missing_receipt_is_not_the_owners_yes(self):
        world = f11_kit.build_world(propose=True, seed_choice=False, test_case=self)
        result = world.adapter.handle(f11_kit.choose_command(["creative-1"]))
        self.assertEqual(("refused", "not_authorized", "after_owner"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertFalse(owner_choice_path(world).exists())
        self.assertFalse((world.run_dir / "working" / "s1-selection.json").exists())

        bad = f11_kit.build_world(test_case=self)
        good = selection_of(bad)
        for change in ({"source": "recommendation"}, {"human_reply": ""}, {"human_reply": None}):
            (bad.run_dir / "working" / "s1-selection.json").write_text(
                json.dumps({**good, **change}), encoding="utf-8")
            result = bad.adapter.handle(f11_kit.choose_command(["creative-1"]))
            self.assertEqual(("refused", "not_authorized"),
                             (result["state"], result["failure_code"]), change)
            self.assertFalse(owner_choice_path(bad).exists())

        for principal in ({"kind": "agent", "id": "worker-1"}, {"kind": "engine", "id": "engine-1"}):
            world = f11_kit.build_world(test_case=self)
            result = world.adapter.handle(f11_kit.choose_command(["creative-1"], principal=principal))
            self.assertEqual(("refused", "not_authorized"),
                             (result["state"], result["failure_code"]), principal)
            self.assertFalse(owner_choice_path(world).exists())

    def test_a_human_reply_that_disagrees_with_the_recorded_selection_is_refused(self):
        world = f11_kit.build_world(test_case=self)
        receipt_path = world.run_dir / "working" / "s1-selection.json"
        receipt = selection_of(world)
        self.assertEqual(list(range(1, 11)), receipt["selection"])
        for reply in ("PICK: 70,69,68,67,66,65,64,63,62,61",
                      "PICK: 1,2,3,4,5,6,7,8,9,9"):
            receipt_path.write_text(json.dumps({**receipt, "human_reply": reply}), encoding="utf-8")
            result = world.adapter.handle(f11_kit.choose_command(["creative-1"]))
            self.assertEqual(("refused", "not_authorized", "after_owner"),
                             (result["state"], result["failure_code"], result["retry"]), reply)
            self.assertTrue(result["recovery_action"])
            self.assertFalse(owner_choice_path(world).exists(), reply)

    def test_duplicate_and_invented_ids_are_refused_and_nothing_is_kept(self):
        world = f11_kit.build_world(test_case=self)
        with self.assertRaises(records.ContractError):
            world.adapter.handle(f11_kit.choose_command(["creative-1", "creative-1"]))
        self.assertFalse(owner_choice_path(world).exists())
        for ids, state, code in ((["creative-999"], "refused", "invalid_input"),
                                 (["creative-11"], "refused", "not_authorized")):
            result = world.adapter.handle(f11_kit.choose_command(ids))
            self.assertEqual((state, code), (result["state"], result["failure_code"]), ids)
            self.assertTrue(result["recovery_action"])
            self.assertFalse(owner_choice_path(world).exists())
        result = world.adapter.handle(f11_kit.choose_command(
            ["creative-1"], target={"kind": "ad_set", "id": "ads-2"}))
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        result = world.adapter.handle(f11_kit.choose_command(
            ["creative-1"], target={"kind": "ad_set", "id": "ads-9"}, inputs={"ad_set_id": "ads-9",
                                                                              "creative_ids": ["creative-1"]}))
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        world = f11_kit.build_world(propose=False, seed_choice=False, test_case=self)
        result = world.adapter.handle(f11_kit.choose_command(["creative-1"]))
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))

    def test_a_stale_pick_after_the_overlays_or_the_ad_set_changed_is_refused(self):
        world = f11_kit.build_world(test_case=self)
        f11_kit.write_overlays(world.run_dir, [BASE[0].replace("Register", "Save")] + BASE[1:] + f11_kit.OVERLAYS[5:])
        result = world.adapter.handle(f11_kit.choose_command(["creative-1"]))
        self.assertEqual(("refused", "stale_revision", "after_fresh_diff"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertFalse(owner_choice_path(world).exists())

        world = f11_kit.build_world(test_case=self)
        changed = world.adapter.handle(f11_kit.propose_command(
            command_id="command-2", request_key="request-2",
            inputs={"promise_ids": ["promise-1"], "goal": "Book sales"}))
        self.assertEqual("done", changed["state"], changed["message"])
        result = world.adapter.handle(f11_kit.choose_command(["creative-1"]))
        self.assertEqual(("refused", "stale_revision"),
                         (result["state"], result["failure_code"]))

        world = f11_kit.build_world(test_case=self)
        receipt_path = world.run_dir / "working" / "checkpoints" / "s1-receipt.json"
        receipt = json.loads(receipt_path.read_text())
        receipt_path.write_text(json.dumps({**receipt, "top_line_present": False}), encoding="utf-8")
        result = world.adapter.handle(f11_kit.choose_command(["creative-1"]))
        self.assertEqual(("refused", "stale_revision"),
                         (result["state"], result["failure_code"]))

    def test_a_tampered_offered_overlay_is_refused_and_nothing_is_kept(self):
        for field, value in (("overlay", "TAMPERED WORDS"), ("overlay_index", 2)):
            world = f11_kit.build_world(test_case=self)
            ad_set_path = world.run_dir / "ads" / "ad-set.json"
            ad_set = json.loads(ad_set_path.read_text(encoding="utf-8"))
            for idea in ad_set["ideas"]:
                if idea["creative_id"] == "creative-1":
                    idea[field] = value
            ad_set_path.write_text(json.dumps(ad_set), encoding="utf-8")
            result = world.adapter.handle(f11_kit.choose_command(["creative-1"]))
            self.assertEqual(("refused", "stale_revision", "after_fresh_diff"),
                             (result["state"], result["failure_code"], result["retry"]), field)
            self.assertTrue(result["recovery_action"])
            self.assertFalse(owner_choice_path(world).exists(), field)

    def test_an_owner_approval_named_on_the_command_is_checked_again_through_f03(self):
        good = f11_kit.approval_for()
        world = f11_kit.build_world(approvals=[good], test_case=self)
        result = world.adapter.handle(f11_kit.choose_command(["creative-1"], approval_refs=["approval-1"]))
        self.assertEqual("done", result["state"], result["message"])

        stale = [
            f11_kit.approval_for(status="revoked"),
            f11_kit.approval_for(status="expired"),
            f11_kit.approval_for(status="pending"),
            f11_kit.approval_for(expires_at="2026-12-01T00:00:00Z"),
            f11_kit.approval_for(obj={"kind": "ad_set", "id": "ads-1", "revision": 2}),
            f11_kit.approval_for(action="ads.write"),
            {**good, "decided_by": {"kind": "agent", "id": "worker-1"}},
        ]
        for approval in stale:
            world = f11_kit.build_world(approvals=[approval], test_case=self)
            result = world.adapter.handle(
                f11_kit.choose_command(["creative-1"], approval_refs=["approval-1"]))
            self.assertEqual(("refused", "not_authorized", "after_owner"),
                             (result["state"], result["failure_code"], result["retry"]),
                             approval.get("status"))
            self.assertFalse(owner_choice_path(world).exists())
        world = f11_kit.build_world(test_case=self)
        result = world.adapter.handle(f11_kit.choose_command(["creative-1"], approval_refs=["approval-1"]))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertTrue(result["recovery_action"])

    def test_one_client_cannot_choose_from_another_clients_offer(self):
        world = f11_kit.build_world(test_case=self)
        result = world.adapter.handle(f11_kit.choose_command(
            ["creative-1"], client_id="client-b", run_id="run-b", expected_revision=0))
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertFalse((world.folder / "runs" / "client-b").exists()
                         and (world.folder / "runs" / "client-b" / "run-b" / "ads" / "s1-selection.json").exists())

    def test_a_repeated_choose_writes_the_same_binding_once_and_never_charges(self):
        world = f11_kit.build_world(test_case=self)
        first = world.adapter.handle(f11_kit.choose_command(["creative-1", "creative-2"]))
        self.assertEqual("done", first["state"], first["message"])
        before = owner_choice_path(world).read_bytes()
        again = world.adapter.handle(f11_kit.choose_command(
            ["creative-1", "creative-2"], command_id="command-2", request_key="request-2"))
        self.assertEqual("done", again["state"], again["message"])
        self.assertEqual(first["details"], again["details"])
        self.assertEqual(before, owner_choice_path(world).read_bytes())
        self.assertEqual(1, selection_of(world)["revision"], "choosing never moves the owner's revision")

    def test_nothing_is_sent_started_or_charged(self):
        world = f11_kit.build_world(propose=True, seed_choice=True, test_case=self)
        result = world.adapter.handle(f11_kit.choose_command(["creative-1"]))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual([], world.host.sent)
        self.assertEqual([], world.host.children)
        self.assertEqual({}, world.host.messages)
        files = sorted(str(p.relative_to(world.run_dir)) for p in world.run_dir.rglob("*") if p.is_file())
        self.assertEqual(["ads/ad-set.json", "ads/s1-selection.json",
                          "working/checkpoints/s1-receipt.json", "working/s1-overlays.md",
                          "working/s1-selection.json"], files)
        self.assertEqual([], world.host.sent, "no event was emitted")


if __name__ == "__main__":
    unittest.main()

"""F15: repair the PLAi transfer.

F15-A1 rejects body 1, headline 1, invented targeting, default traffic and shuffled
associations. F15-A2 inspects the comparison against the canonical Creative records
(F12) and the external delivery proof. F15-A3 proves count-only validation fails.
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _fixtures as H  # noqa: E402

abc = H.abc
S2 = "working/checkpoints/s2-receipt.json"
S3 = "working/checkpoints/s3-receipt.json"
S6 = "working/checkpoints/s6-targeting.json"
S7 = "working/checkpoints/s7-deliver-receipt.json"
BRIEF = "working/s7-plai-brief.json"
HANDOFF = "working/s7-plai-handoff.json"
APPROVAL = "working/checkpoints/approval-receipt.json"


def _brief_of(run):
    return run.load(BRIEF)


def _doc_text(run):
    return run.path(run.load(S7)["adtext_doc_path"]).read_text(encoding="utf-8")


def _delivered(receipt, idx):
    return next(entry for entry in receipt["delivered"] if entry["idx"] == idx)


def _cli(script, *args):
    return subprocess.run([sys.executable, str(H.SCRIPTS / script), *args],
                          capture_output=True, text=True, encoding="utf-8", cwd=str(H.ROOT))


class TestF15A1RejectsPlaceholdersDefaultsAndShuffles(unittest.TestCase):
    """F15-A1"""

    def test_body_1_is_rejected_in_both_outputs(self):
        run = H.make_ready(self)
        s2 = run.load(S2)
        s2["bodies"][2]["text"] = "body 1"
        run.write(S2, s2)
        brief, doc = run.build()
        self.assertFalse(doc["written"])
        self.assertTrue(any("S2 body 3" in p for p in doc["problems"]), doc["problems"])
        self.assertTrue(brief["_problems"])
        self.assertFalse(run.path(BRIEF).exists())
        self.assertFalse(run.path("working/s7-ad-text-doc.txt").exists())
        self.assertIn("AF-FBAD-PLAI-FIELDS", abc._chk_plai_fields(run.rd))
        self.assertIn("AF-FBAD-ADTEXT-DOC", abc._chk_adtext_doc(run.rd))

    def test_headline_1_or_a_missing_headline_is_rejected(self):
        for label, value in (("placeholder", "headline 1"), ("missing", None)):
            with self.subTest(label):
                run = H.make_run(self)
                s3 = run.load(S3)
                if value is None:
                    s3["headlines"][1].pop("text", None)
                else:
                    s3["headlines"][1]["text"] = value
                run.write(S3, s3)
                brief, doc = run.build()
                self.assertTrue(brief["_problems"])
                self.assertFalse(doc["written"])
                self.assertFalse(run.path(BRIEF).exists())
                problems = " ".join(brief["_problems"])
                self.assertIn("S3 headline 2", problems)
                self.assertNotIn("headline 1", json.dumps(brief))

    def test_invented_or_missing_targeting_is_rejected_without_a_placeholder_sentence(self):
        run = H.make_run(self)
        targeting = run.load(S6)
        targeting["groups"][0]["layer1"][0] = {"name": "Invented Interest", "resolved": False}
        run.write(S6, targeting)
        brief, doc = run.build()
        self.assertFalse(doc["written"])
        self.assertFalse(run.path(BRIEF).exists())
        problems = " ".join(brief["_problems"])
        self.assertTrue("AF-FBAD-TARGETING-REAL" in problems or "neither resolved" in problems, problems)

        run = H.make_run(self)
        run.path(S6).unlink()
        brief, doc = run.build()
        self.assertFalse(doc["written"])
        self.assertFalse(run.path(BRIEF).exists())
        self.assertTrue(any("placeholder sentence" in p for p in brief["_problems"]), brief["_problems"])
        self.assertNotIn("(derive in PLAI", json.dumps(brief))

        run = H.make_run(self)
        target = run.load(S6)
        target["groups"][0]["name"] = "group 1"
        run.write(S6, target)
        brief, _ = run.build()
        self.assertFalse(run.path(BRIEF).exists())
        self.assertTrue(any("group 1" in p or "real name" in p for p in brief["_problems"]), brief["_problems"])

    def test_default_traffic_and_a_missing_objective_are_rejected(self):
        run = H.make_run(self, objective="OUTCOME_TRAFFIC")
        brief, doc = run.build()
        self.assertFalse(doc["written"])
        self.assertFalse(run.path(BRIEF).exists())
        self.assertTrue(any("generic traffic" in p for p in brief["_problems"]), brief["_problems"])

        run = H.make_run(self)
        s7 = run.load(S7)
        s7.pop("objective")
        run.write(S7, s7)
        brief, _ = run.build()
        self.assertFalse(run.path(BRIEF).exists())
        self.assertTrue(any("traffic is never assumed" in p for p in brief["_problems"]), brief["_problems"])
        proc = _cli("build_plai_brief.py", "--run-dir", str(run.rd), "--campaign-name", H.CAMPAIGN)
        self.assertNotEqual(0, proc.returncode)
        self.assertFalse(run.path(BRIEF).exists())

    def test_placements_and_destination_are_never_defaulted(self):
        run = H.make_run(self, placements=[])
        brief, doc = run.build()
        self.assertFalse(doc["written"])
        self.assertFalse(run.path(BRIEF).exists())
        self.assertTrue(any("placements" in p for p in brief["_problems"]), brief["_problems"])
        self.assertNotIn("facebook_feed", json.dumps(brief))

        run = H.make_run(self, placements=["reels"])
        brief, _ = run.build()
        self.assertFalse(run.path(BRIEF).exists())
        self.assertTrue(any("not a known Meta placement" in p for p in brief["_problems"]), brief["_problems"])

        run = H.make_run(self)
        s7 = run.load(S7)
        s7.pop("destination_url")
        run.write(S7, s7)
        brief, _ = run.build()
        self.assertFalse(run.path(BRIEF).exists())
        self.assertTrue(any("destination_url" in p for p in brief["_problems"]), brief["_problems"])

    def test_shuffled_associations_are_rejected(self):
        run = H.make_ready(self)
        self.assertEqual("", abc._chk_plai_fields(run.rd))
        self.assertEqual("", abc._chk_adtext_doc(run.rd))

        brief = _brief_of(run)
        for swap in (("headlines", 0, 1), ("primary_texts", 0, 1), ("image_links", 0, 1)):
            field, a, b = swap
            with self.subTest(field=field):
                shuffled = json.loads(json.dumps(brief))
                shuffled[field][a], shuffled[field][b] = shuffled[field][b], shuffled[field][a]
                run.write(BRIEF, shuffled)
                self.assertIn("AF-FBAD-PLAI-FIELDS", abc._chk_plai_fields(run.rd))
                self.assertFalse(abc.inspect_plai_handoff(run.rd)["comparisons"][0]["match"])
                run.write(BRIEF, brief)

        text = _doc_text(run)
        swapped = text.replace(brief["primary_texts"][0], brief["primary_texts"][1], 1)
        run.path(run.load(S7)["adtext_doc_path"]).write_text(swapped, encoding="utf-8")
        self.assertIn("AF-FBAD-ADTEXT-DOC", abc._chk_adtext_doc(run.rd))
        run.path(run.load(S7)["adtext_doc_path"]).write_text(
            text.replace(brief["headlines"][0], brief["headlines"][1], 1), encoding="utf-8")
        self.assertIn("AF-FBAD-ADTEXT-DOC", abc._chk_adtext_doc(run.rd))

        # A delivery entry indexed twice cannot be paired with the ten selected ads.
        run = H.make_run(self)
        s7 = run.load(S7)
        s7["delivered"][1]["idx"] = s7["delivered"][0]["idx"]
        run.write(S7, s7)
        brief, _ = run.build()
        self.assertFalse(run.path(BRIEF).exists())
        self.assertTrue(any("resolves" in p or "idx" in p for p in brief["_problems"]), brief["_problems"])

    def test_rows_join_by_id_when_file_order_changes(self):
        # S2 rows are written in reverse file order but each carries its overlay_index.
        picks = list(H.PICKS)
        reversed_bodies = []
        for i in reversed(range(10)):
            pick = picks[i]
            reversed_bodies.append({"overlay_index": pick, "hook_chars": 110, "cta_count": 3,
                                    "emoji_count": 3, "text": H.body_text(i + 1, pick)})
        run = H.make_run(self)
        s2 = run.load(S2)
        s2["bodies"] = reversed_bodies
        run.write(S2, s2)
        # The owner's chosen order also differs from PICK-10 order.
        data = H.run_data(chosen_ids=list(reversed([f"creative-{p}" for p in picks])))
        for rel, value in data["files"].items():
            if rel == "ads/s1-selection.json":
                run.write(rel, value)
        brief, doc = run.build()
        self.assertTrue(doc["written"], doc)
        self.assertTrue(not brief["_problems"], brief["_problems"])
        self.assertEqual([H.body_text(i + 1, p) for i, p in enumerate(picks)],
                         _brief_of(run)["primary_texts"])
        for i, pick in enumerate(picks):
            creative = run.creatives[f"{H.RUN}:creative-{pick}"]
            record = _brief_of(run)["creative_records"][i]
            self.assertEqual(creative["creative_id"], record["creative_id"])
            self.assertEqual(creative["approved_text"], record["primary_text"])
            self.assertEqual(creative["headline"], record["headline"])
            self.assertEqual(creative["overlay"], record["overlay"])

    def test_a_repeated_creative_id_in_the_owner_choice_is_refused(self):
        run = H.make_run(self)
        choice = run.load("ads/s1-selection.json")
        choice["creative_ids"][1] = choice["creative_ids"][0]
        run.write("ads/s1-selection.json", choice)
        brief, _ = run.build()
        self.assertFalse(run.path(BRIEF).exists())
        self.assertTrue(any("repeats a creative id" in p for p in brief["_problems"]), brief["_problems"])


class TestF15A2InspectionAndDeliveryProof(unittest.TestCase):
    """F15-A2"""

    def test_inspection_compares_canonical_records_brief_document_and_delivery_proof(self):
        run = H.make_ready(self)
        inspection = abc.inspect_plai_handoff(run.rd)
        self.assertTrue(inspection["can_submit"], inspection["problems"])
        self.assertTrue(inspection["external_delivery"]["proved"])
        self.assertTrue(inspection["publish"]["signed"])
        self.assertTrue(inspection["publish"]["bound_to_content"])
        self.assertEqual(10, len(inspection["comparisons"]))
        for index, comparison in enumerate(inspection["comparisons"]):
            self.assertTrue(comparison["match"], comparison["differences"])
            canonical = comparison["canonical"]
            stored = run.creatives[canonical["creative_id"]]
            self.assertEqual(stored["creative_id"], canonical["creative_id"])
            self.assertEqual(stored["headline"], canonical["headline"])
            self.assertEqual(stored["approved_text"], canonical["primary_text"])
            self.assertEqual(stored["overlay"], canonical["overlay"])
            self.assertEqual(stored["job_id"], canonical["ad_job_id"])
            self.assertEqual(stored["promise_id"], canonical["promise_id"])
            self.assertEqual(stored["goal"], canonical["goal"])
            self.assertEqual(H.CLIENT, canonical["client_id"])
            self.assertEqual(H.LOCATION, canonical["location_id"])
            delivery = comparison["delivery"]
            self.assertEqual(200, delivery["http_status"])
            self.assertTrue(delivery["media_id"])
            self.assertRegex(delivery["media_digest"], r"^[0-9a-f]{64}$")
            self.assertEqual(H.LOCATION, delivery["location_id"])
            self.assertEqual(canonical["media_address"], delivery["image_url"])
            self.assertEqual(canonical["primary_text"], comparison["brief"]["primary_text"])
            self.assertEqual(canonical["primary_text"], comparison["document"]["body"])
        brief = _brief_of(run)
        self.assertEqual(inspection["records"], brief["creative_records"])
        self.assertEqual([r["media_address"] for r in inspection["records"]], brief["image_links"])
        doc = _doc_text(run)
        for record in inspection["records"]:
            self.assertIn(record["headline"], doc)
            self.assertIn(record["primary_text"], doc)
        proc = _cli("build_plai_brief.py", "--run-dir", str(run.rd), "--inspect")
        self.assertEqual(0, proc.returncode, proc.stderr)
        printed = json.loads(proc.stdout)
        self.assertTrue(printed["can_submit"])
        self.assertEqual(10, len(printed["comparisons"]))
        self.assertTrue(printed["external_delivery"]["proved"])

    def test_handoff_requires_signed_publish_bound_to_the_exact_approved_content(self):
        run = H.make_ready(self)
        ok = H.bpb.handoff(run.rd)
        self.assertTrue(ok["handoff"], ok)
        self.assertTrue(run.path(HANDOFF).is_file())
        payload = run.load(HANDOFF)
        inspection_records = abc.inspect_plai_handoff(run.rd)["records"]
        self.assertEqual(inspection_records, payload["creative_records"])
        self.assertEqual("Owner Name", payload["signed_publish"]["approved_by"])
        self.assertTrue(payload["signed_publish"]["owner_confirmed"])
        self.assertTrue(payload["external_delivery"]["proved"])

        # No approval at all: handoff is refused and no handoff receipt is left behind.
        run = H.make_run(self)
        run.build()
        refused = H.bpb.handoff(run.rd)
        self.assertFalse(refused["handoff"])
        self.assertFalse(run.path(HANDOFF).exists())
        self.assertFalse(abc.inspect_plai_handoff(run.rd)["can_submit"])

        # Approval not confirmed: refused.
        run = H.make_ready(self)
        approval = run.load(APPROVAL)
        approval["owner_confirmed"] = False
        run.write(APPROVAL, approval)
        self.assertFalse(H.bpb.handoff(run.rd)["handoff"])
        self.assertFalse(run.path(HANDOFF).exists())

        # Approval not bound to this exact approved content: refused.
        run = H.make_ready(self)
        approval = run.load(APPROVAL)
        approval[abc.APPROVAL_CONTENT_FIELD] = "0" * 64
        run.write(APPROVAL, approval)
        refused = H.bpb.handoff(run.rd)
        self.assertFalse(refused["handoff"])
        self.assertTrue(any("does not bind" in p for p in refused["problems"]), refused["problems"])

        # Editing the approved copy after approval invalidates the approval.
        run = H.make_ready(self)
        s3 = run.load(S3)
        s3["headlines"][0]["text"] = "Headline 1: edited after approval"
        run.write(S3, s3)
        run.build()
        self.assertEqual("", abc._chk_approve(run.rd))
        refused = H.bpb.handoff(run.rd)
        self.assertFalse(refused["handoff"])
        self.assertFalse(run.path(HANDOFF).exists())
        self.assertTrue(any("does not bind" in p for p in refused["problems"]), refused["problems"])

        # The CLI exits non-zero without approval and zero with it.
        run = H.make_ready(self)
        proc = _cli("build_plai_brief.py", "--run-dir", str(run.rd), "--handoff")
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertTrue(run.path(HANDOFF).is_file())
        run.path(APPROVAL).unlink()
        proc = _cli("build_plai_brief.py", "--run-dir", str(run.rd), "--handoff")
        self.assertNotEqual(0, proc.returncode)
        self.assertFalse(run.path(HANDOFF).exists())

    def test_a_local_file_or_success_flag_is_never_external_delivery_proof(self):
        run = H.make_ready(self)
        run.write("working/s5-images/ad0.png", b"\x89PNG\r\n\x1a\nlocal-only")
        s7 = run.load(S7)
        s7["success"] = True
        _delivered(s7, 0)["http_status"] = 0
        run.write(S7, s7)
        inspection = abc.inspect_plai_handoff(run.rd)
        self.assertFalse(inspection["external_delivery"]["proved"])
        self.assertFalse(inspection["can_submit"])
        self.assertTrue(any("HTTP 200" in d for d in inspection["external_delivery"]["images"][0]["differences"]))
        self.assertIn("AF-FBAD-PLAI-FIELDS", abc._chk_plai_fields(run.rd))
        self.assertFalse(H.bpb.handoff(run.rd)["handoff"])

        # A hosted image in another location is not this client's verified location.
        run = H.make_ready(self)
        s7 = run.load(S7)
        _delivered(s7, 2)["image_url"] = "https://storage.googleapis.com/msgsndr/other-location/ad-x.png"
        run.write(S7, s7)
        inspection = abc.inspect_plai_handoff(run.rd)
        self.assertFalse(inspection["external_delivery"]["proved"])
        self.assertTrue(any("hosted in location" in d
                            for d in inspection["external_delivery"]["images"][2]["differences"]))

        # A wrong digest is refused against the image receipt.
        run = H.make_ready(self)
        s7 = run.load(S7)
        _delivered(s7, 1)["sha256"] = "0" * 64
        run.write(S7, s7)
        inspection = abc.inspect_plai_handoff(run.rd)
        self.assertFalse(inspection["external_delivery"]["proved"])
        self.assertTrue(any("digest" in d for d in inspection["external_delivery"]["images"][1]["differences"]))

        # A delivered entry with no digest never borrows the local image receipt's digest.
        run = H.make_ready(self)
        s7 = run.load(S7)
        _delivered(s7, 1).pop("sha256")
        run.write(S7, s7)
        inspection = abc.inspect_plai_handoff(run.rd)
        self.assertFalse(inspection["external_delivery"]["proved"])
        self.assertTrue(any("no media digest" in d
                            for d in inspection["external_delivery"]["images"][1]["differences"]))

        # No delivered proof at all: the local files cannot stand in for it.
        run = H.make_run(self)
        s7 = run.load(S7)
        s7["delivered"] = []
        s7["success"] = True
        run.write(S7, s7)
        brief, doc = run.build()
        self.assertTrue(brief["_problems"])
        self.assertFalse(doc["written"])
        self.assertIn("AF-FBAD-PLAI-FIELDS", abc._chk_plai_fields(run.rd))

    def test_ids_promise_and_verified_location_are_validated(self):
        run = H.make_run(self)
        job = run.load("working/job-manifest.json")
        job["location_id"] = "other-location"
        run.write("working/job-manifest.json", job)
        brief, _ = run.build()
        self.assertFalse(run.path(BRIEF).exists())
        self.assertTrue(any("hosted in location" in p or "location" in p for p in brief["_problems"]),
                        brief["_problems"])

        run = H.make_run(self)
        job = run.load("working/job-manifest.json")
        job.pop("client_id")
        run.write("working/job-manifest.json", job)
        s7 = run.load(S7)
        s7.pop("client_id")
        run.write(S7, s7)
        brief, _ = run.build()
        self.assertFalse(run.path(BRIEF).exists())
        self.assertTrue(any("client_id" in p for p in brief["_problems"]), brief["_problems"])

        run = H.make_run(self)
        s7 = run.load(S7)
        s7["promise_id"] = "promise-2"
        run.write(S7, s7)
        brief, _ = run.build()
        self.assertFalse(run.path(BRIEF).exists())
        self.assertTrue(any("promise_id" in p for p in brief["_problems"]), brief["_problems"])

        run = H.make_run(self)
        s7 = run.load(S7)
        _delivered(s7, 0)["file_id"] = "not a valid id"
        run.write(S7, s7)
        brief, _ = run.build()
        self.assertFalse(run.path(BRIEF).exists())
        self.assertTrue(any("media id" in p for p in brief["_problems"]), brief["_problems"])


class TestF15A3CountOnlyValidationFails(unittest.TestCase):
    """F15-A3"""

    def test_counts_and_flags_cannot_replace_the_stored_document(self):
        run = H.make_ready(self)
        receipt = run.load(S7)
        self.assertEqual(10, receipt["adtext_block_pairs"])
        self.assertIs(True, receipt["adtext_matches_copy"])
        run.path(receipt["adtext_doc_path"]).unlink()
        self.assertIn("AF-FBAD-ADTEXT-DOC", abc._chk_adtext_doc(run.rd))

        run = H.make_ready(self)
        run.path(run.load(S7)["adtext_doc_path"]).write_text(
            "# Copy-paste ad text\n\n_Each ad is two separate blocks._\n", encoding="utf-8")
        reason = abc._chk_adtext_doc(run.rd)
        self.assertIn("AF-FBAD-ADTEXT-DOC", reason)
        self.assertIn("0 Ad block", reason)

    def test_wrong_or_swapped_copy_fails_even_when_the_receipt_says_10_and_true(self):
        run = H.make_ready(self)
        brief = _brief_of(run)
        path = run.path(run.load(S7)["adtext_doc_path"])
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace(brief["primary_texts"][0], brief["primary_texts"][1], 1),
                        encoding="utf-8")
        reason = abc._chk_adtext_doc(run.rd)
        self.assertIn("AF-FBAD-ADTEXT-DOC", reason)
        self.assertIn("Main Body", reason)

        run = H.make_ready(self)
        brief = _brief_of(run)
        path = run.path(run.load(S7)["adtext_doc_path"])
        path.write_text(path.read_text(encoding="utf-8").replace(brief["primary_texts"][0],
                                                                 "body 1", 1), encoding="utf-8")
        self.assertIn("AF-FBAD-ADTEXT-DOC", abc._chk_adtext_doc(run.rd))

        run = H.make_ready(self)
        s7 = run.load(S7)
        s7["adtext_matches_copy"] = False
        run.write(S7, s7)
        self.assertIn("AF-FBAD-ADTEXT-DOC", abc._chk_adtext_doc(run.rd))

    def test_counts_only_s2_and_s3_receipts_cannot_stand_in_for_words(self):
        run = H.make_run(self)
        s2 = run.load(S2)
        s2["bodies"] = [{"hook_chars": 110, "cta_count": 3, "emoji_count": 3} for _ in range(10)]
        run.write(S2, s2)
        brief, doc = run.build()
        self.assertFalse(doc["written"])
        self.assertFalse(run.path(BRIEF).exists())
        self.assertTrue(any("no real words" in p for p in brief["_problems"]), brief["_problems"])
        self.assertIn("AF-FBAD-PLAI-FIELDS", abc._chk_plai_fields(run.rd))

        run = H.make_run(self)
        s3 = run.load(S3)
        s3["headlines"] = [{"shape": H.SHAPES[i % 4]} for i in range(10)]
        run.write(S3, s3)
        brief, doc = run.build()
        self.assertFalse(doc["written"])
        self.assertFalse(run.path(BRIEF).exists())
        self.assertTrue(any("no real words" in p for p in brief["_problems"]), brief["_problems"])
        self.assertIn("AF-FBAD-PLAI-FIELDS", abc._chk_plai_fields(run.rd))

    def test_a_brief_with_right_counts_but_placeholder_or_changed_values_fails(self):
        run = H.make_ready(self)
        brief = _brief_of(run)
        self.assertEqual(10, len(brief["headlines"]))
        self.assertEqual(10, len(brief["primary_texts"]))
        changed = json.loads(json.dumps(brief))
        changed["headlines"][0] = "headline 1"
        changed["primary_texts"][1] = "body 2"
        run.write(BRIEF, changed)
        self.assertIn("AF-FBAD-PLAI-FIELDS", abc._chk_plai_fields(run.rd))
        inspection = abc.inspect_plai_handoff(run.rd)
        self.assertFalse(inspection["comparisons"][0]["match"])
        self.assertIn("brief headline", inspection["comparisons"][0]["differences"])
        self.assertFalse(inspection["comparisons"][1]["match"])


if __name__ == "__main__":
    unittest.main()

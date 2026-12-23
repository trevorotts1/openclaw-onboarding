"""F31: the Ultimate Funnel Snapshot v1.0 specification.

A1: inspect included and excluded classes, trigger suppression, absence of active senders, paid ads and
real IDs. A2: no live import and no claim of an agency capture during this build.
"""
import ast
import copy
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2]
if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))

from ufa.installation import snapshot  # noqa: E402
from ufa.installation.snapshot import rules as snapshot_rules  # noqa: E402

ABS_PATH = "/" + "Users" + "/someone/work"


def allowlist():
    return snapshot.default_allowlist()


def codes(problems):
    return {p.code for p in problems}


def findings_codes(report):
    return {f["code"] for f in report["findings"]}


def workflow_copy():
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name) / "workflows"
    shutil.copytree(snapshot_rules.workflow_root(), root)
    return tmp, root


class TestShippedSnapshot(unittest.TestCase):
    def test_the_shipped_allowlist_manifest_and_inventory_are_clean(self):
        a = allowlist()
        self.assertEqual([], snapshot.validate_allowlist(a))
        self.assertIs(a, snapshot.require_valid_allowlist(a))
        report = snapshot.inspect_allowlist(a)
        self.assertEqual({"included": 10, "excluded": 17, "workflows": 8, "findings": 0}, report["summary"])
        self.assertEqual([], report["findings"])
        self.assertEqual({
            "trigger_suppression": True, "active_senders": [], "paid_ads": [], "real_ids": [],
        }, report["checks"])
        self.assertEqual("Ultimate Funnel Snapshot v1.0", report["snapshot"])
        self.assertEqual(snapshot.SNAPSHOT_NAME, a["snapshot"])
        self.assertEqual("ufa.snapshot_allowlist", a["format"])
        self.assertEqual("1.0", a["schema_version"])

    def test_included_classes_are_all_listed_disabled_and_neutral(self):
        report = snapshot.inspect_allowlist(allowlist())
        self.assertEqual(list(snapshot_rules.REQUIRED_INCLUDED), [row["class"] for row in report["included"]])
        for row in report["included"]:
            with self.subTest(cls=row["class"]):
                self.assertEqual("disabled", row["state"])
                self.assertTrue(row["items"])
                self.assertTrue(row["what"])
                self.assertEqual([], row["findings"])
        a = allowlist()
        rows = {row["class"]: row for row in a["included_classes"]}
        self.assertEqual(list(snapshot_rules.WORKFLOW_IDS), rows["workflow_skeleton"]["items"])
        self.assertEqual(["New", "Registered", "Qualified", "Booked", "Attended", "Won", "Lost"],
                         rows["crm_pipeline"]["stages"])
        self.assertTrue(rows["crm_pipeline"]["allows_skipped_stages"])
        for name in ("funnel_layout", "form_template", "crm_pipeline", "crm_field", "crm_tag", "custom_value",
                     "workflow_skeleton", "tracking_dictionary", "report_layout", "event_hook"):
            self.assertIn(name, rows)

    def test_excluded_classes_are_all_listed_with_a_reason(self):
        report = snapshot.inspect_allowlist(allowlist())
        self.assertEqual(list(snapshot_rules.REQUIRED_EXCLUDED), [row["class"] for row in report["excluded"]])
        for row in report["excluded"]:
            with self.subTest(cls=row["class"]):
                self.assertTrue(row["reason"])
                self.assertEqual([], row["findings"])
        names = [row["class"] for row in report["excluded"]]
        for name in ("ad_campaign", "purchase", "lead", "contact", "appointment", "conversation", "integration",
                     "client_media", "claim", "url", "account_token", "client_data", "approval", "previous_result",
                     "live_audience", "sender", "client_code_or_id"):
            self.assertIn(name, names)

    def test_every_workflow_definition_is_checked_suppressed_and_digested(self):
        report = snapshot.inspect_allowlist(allowlist())
        self.assertEqual(list(snapshot_rules.WORKFLOW_IDS), [row["workflow_id"] for row in report["workflows"]])
        for row in report["workflows"]:
            with self.subTest(workflow=row["workflow_id"]):
                self.assertEqual("disabled", row["state"])
                self.assertIs(False, row["armed"])
                self.assertIs(True, row["trigger_suppressed"])
                self.assertTrue(row["sha256"])
                self.assertEqual(64, len(row["sha256"]))
                source = SKILL_ROOT / row["source"]
                self.assertTrue(source.is_file())
                self.assertEqual(snapshot.file_digest(source), row["sha256"])
                self.assertEqual(f"workflows/{row['folder']}/workflow.json", row["source"])
                self.assertGreater(row["steps"], 0)
                self.assertGreater(row["stops"], 0)
                self.assertEqual([], row["findings"])
                definition = snapshot.load_workflow(row["workflow_id"])
                self.assertEqual(row["workflow_id"], definition["id"])
                self.assertEqual(row["name"], definition["name"])
        with self.assertRaises(ValueError):
            snapshot.load_workflow("W09")
        with self.assertRaises(ValueError):
            snapshot.workflow_source("W09")

    def test_the_shipped_manifest_and_inventory_match_the_generator(self):
        a = allowlist()
        manifest = json.loads(snapshot.MANIFEST_FILE.read_text(encoding="utf-8"))
        self.assertEqual(snapshot.build_manifest(a), manifest)
        self.assertEqual(json.dumps(snapshot.build_manifest(a), indent=2, ensure_ascii=False) + "\n",
                         snapshot.MANIFEST_FILE.read_text(encoding="utf-8"))
        self.assertEqual(snapshot.render_inventory(a, manifest), snapshot.INVENTORY_FILE.read_text(encoding="utf-8"))
        self.assertEqual([], snapshot.validate_manifest(manifest, a))
        self.assertEqual([], snapshot.validate_inventory(snapshot.INVENTORY_FILE.read_text(encoding="utf-8"), manifest))
        self.assertEqual("ufa.snapshot_manifest", manifest["format"])
        self.assertEqual("planned_not_captured", manifest["status"])
        self.assertEqual(snapshot.digest(a), manifest["allowlist_sha256"])
        self.assertEqual(list(snapshot_rules.REQUIRED_EXCLUDED), manifest["excluded_classes"])
        self.assertEqual(10, len(manifest["entries"]))
        self.assertEqual(8, len(manifest["workflows"]))
        for row in manifest["workflows"]:
            self.assertIn(row["sha256"], snapshot.INVENTORY_FILE.read_text(encoding="utf-8"))
        for text in (snapshot.ALLOWLIST_FILE.read_text(encoding="utf-8"),
                     snapshot.MANIFEST_FILE.read_text(encoding="utf-8"),
                     snapshot.INVENTORY_FILE.read_text(encoding="utf-8")):
            self.assertNotIn("/Volumes", text)
            self.assertNotIn("/Users", text)

    def test_workflow_definitions_carry_placeholders_only(self):
        for workflow_id in snapshot_rules.WORKFLOW_IDS:
            definition = snapshot.load_workflow(workflow_id)
            text = json.dumps(definition)
            with self.subTest(workflow=workflow_id):
                self.assertNotIn("http://", text)
                self.assertNotIn("https://", text)
                self.assertNotIn("client-", text)
                self.assertNotIn("/Volumes", text)
                self.assertNotIn("/Users", text)
                for step in definition["steps"]:
                    if step.get("type") == "webhook":
                        self.assertRegex(step["attributes"]["url"], r"^\{[a-z][a-z0-9_]*\}$")
                        self.assertEqual("POST", step["attributes"]["method"])


class TestInspectAndRefuse(unittest.TestCase):
    def test_inspect_lists_unknown_and_broken_rows_with_their_own_findings(self):
        a = allowlist()
        a["included_classes"].append({"class": "mystery_class", "what": "Not allowed.", "state": "disabled",
                                      "items": ["x"]})
        a["excluded_classes"][0].pop("reason")
        report = snapshot.inspect_allowlist(a)
        self.assertEqual(11, report["summary"]["included"])
        self.assertEqual(17, report["summary"]["excluded"])
        mystery = report["included"][-1]
        self.assertEqual("mystery_class", mystery["class"])
        self.assertIn("unknown_class", {f["code"] for f in mystery["findings"]})
        first = report["excluded"][0]
        self.assertIn("bad_form", {f["code"] for f in first["findings"]})
        self.assertEqual([], report["excluded"][1]["findings"])
        problems = snapshot.validate_allowlist(a)
        self.assertIn("unknown_class", codes(problems))
        with self.assertRaises(snapshot.SnapshotRefusal) as caught:
            snapshot.require_valid_allowlist(a)
        self.assertIn("unknown_class", {p.code for p in caught.exception.problems})

    def test_an_included_class_that_is_active_or_armed_is_refused(self):
        for state, expected in (("active", "active"), ("enabled", "active"), ("live", "active"), ("draft", "not_disabled")):
            a = allowlist()
            a["included_classes"][0]["state"] = state
            with self.subTest(state=state):
                self.assertIn(expected, codes(snapshot.validate_allowlist(a)))
                self.assertIn(expected, findings_codes(snapshot.inspect_allowlist(a)))
        a = allowlist()
        a["included_classes"][0]["enabled"] = True
        report = snapshot.inspect_allowlist(a)
        self.assertIn("active", findings_codes(report))
        self.assertIn("active", codes(snapshot.validate_allowlist(a)))
        with self.assertRaises(snapshot.SnapshotRefusal):
            snapshot.require_valid_allowlist(a)
        self.assertEqual([], snapshot.validate_allowlist(allowlist()), "the original stays clean")

    def test_trigger_suppression_refuses_an_armed_or_unsuppressed_workflow(self):
        for change, expected in (
            ({"armed": True}, "trigger_not_suppressed"),
            ({"trigger_suppressed": False}, "trigger_not_suppressed"),
            ({"state": "active"}, "active"),
            ({"folder": "W09-wrong-folder"}, "wrong_workflow"),
            ({"workflow_id": "W09"}, "unknown_workflow"),
        ):
            a = allowlist()
            a["workflows"][1].update(change)
            with self.subTest(change=change):
                problems = snapshot.validate_allowlist(a)
                self.assertIn(expected, codes(problems))
                report = snapshot.inspect_allowlist(a)
                self.assertIs(False, report["checks"]["trigger_suppression"])
                self.assertTrue(report["workflows"][1]["findings"])
        a = allowlist()
        a["included_classes"][6]["state"] = "active"
        report = snapshot.inspect_allowlist(a)
        self.assertIs(False, report["checks"]["trigger_suppression"])
        self.assertIn("active", findings_codes(report))

    def test_trigger_suppression_refuses_a_missing_or_duplicate_workflow(self):
        a = allowlist()
        a["workflows"].pop(4)
        a["included_classes"][6]["items"].remove("W05")
        report = snapshot.inspect_allowlist(a)
        self.assertIs(False, report["checks"]["trigger_suppression"])
        self.assertIn("missing_workflow", findings_codes(report))
        self.assertIn("workflow_items", findings_codes(report))
        a = allowlist()
        a["workflows"][3] = copy.deepcopy(a["workflows"][2])
        report = snapshot.inspect_allowlist(a)
        self.assertIs(False, report["checks"]["trigger_suppression"])
        self.assertIn("duplicate_workflow", findings_codes(report))

    def test_a_mutated_workflow_file_is_caught(self):
        tmp, root = workflow_copy()
        try:
            w03 = root / "W03-conversation" / "workflow.json"
            definition = json.loads(w03.read_text(encoding="utf-8"))
            definition.pop("trigger")
            w03.write_text(json.dumps(definition), encoding="utf-8")
            report = snapshot.inspect_allowlist(allowlist(), workflows_dir=root)
            self.assertIs(False, report["checks"]["trigger_suppression"])
            self.assertIn("missing_trigger", findings_codes(report))
            self.assertIn("missing_trigger", codes(snapshot.validate_allowlist(allowlist(), workflows_dir=root)))
            with self.assertRaises(snapshot.SnapshotRefusal):
                snapshot.build_manifest(workflows_dir=root)

            w08 = root / "W08-results-errors" / "workflow.json"
            w08.unlink()
            report = snapshot.inspect_allowlist(allowlist(), workflows_dir=root)
            self.assertIs(False, report["checks"]["trigger_suppression"])
            self.assertIn("missing_workflow", findings_codes(report))
            with self.assertRaises(snapshot.SnapshotRefusal):
                snapshot.load_workflow("W08", workflows_dir=root)
        finally:
            tmp.cleanup()

    def test_a_real_webhook_or_sender_in_a_workflow_definition_is_refused(self):
        tmp, root = workflow_copy()
        try:
            w01 = root / "W01-web-capture" / "workflow.json"
            definition = json.loads(w01.read_text(encoding="utf-8"))
            definition["steps"][0]["attributes"]["url"] = "https://hooks.example.com/intake"
            w01.write_text(json.dumps(definition), encoding="utf-8")
            report = snapshot.inspect_allowlist(allowlist(), workflows_dir=root)
            self.assertTrue(report["checks"]["active_senders"])
            self.assertTrue(report["checks"]["real_ids"])
            found = findings_codes(report)
            self.assertIn("active_sender", found)
            self.assertIn("real_url", found)
            self.assertIn("https://hooks.example.com/intake", json.dumps(definition))
        finally:
            tmp.cleanup()
        tmp, root = workflow_copy()
        try:
            w04 = root / "W04-registration" / "workflow.json"
            definition = json.loads(w04.read_text(encoding="utf-8"))
            definition["steps"][3]["attributes"]["sender"] = "no-reply"
            w04.write_text(json.dumps(definition), encoding="utf-8")
            report = snapshot.inspect_allowlist(allowlist(), workflows_dir=root)
            self.assertTrue(report["checks"]["active_senders"])
            self.assertIn("active_sender", findings_codes(report))
        finally:
            tmp.cleanup()

    def test_active_senders_are_absent_and_refused(self):
        self.assertEqual([], snapshot.inspect_allowlist(allowlist())["checks"]["active_senders"])
        a = allowlist()
        a["included_classes"][0]["sender"] = "sends-from-us"
        report = snapshot.inspect_allowlist(a)
        self.assertTrue(report["checks"]["active_senders"])
        self.assertIn("active_sender", findings_codes(report))
        self.assertIn("active_sender", codes(snapshot.validate_allowlist(a)))
        with self.assertRaises(snapshot.SnapshotRefusal):
            snapshot.require_valid_allowlist(a)

    def test_paid_ads_are_absent_and_refused(self):
        self.assertEqual([], snapshot.inspect_allowlist(allowlist())["checks"]["paid_ads"])
        a = allowlist()
        a["excluded_classes"] = [row for row in a["excluded_classes"] if row["class"] != "ad_campaign"]
        report = snapshot.inspect_allowlist(a)
        self.assertTrue(report["checks"]["paid_ads"])
        self.assertIn("paid_ad", findings_codes(report))
        a = allowlist()
        a["included_classes"].append({"class": "ad_campaign", "what": "Paid ads.", "state": "disabled",
                                      "items": ["campaign-one"]})
        report = snapshot.inspect_allowlist(a)
        self.assertTrue(report["checks"]["paid_ads"])
        self.assertIn("paid_ad", findings_codes(report))
        a = allowlist()
        a["included_classes"][0]["items"].append("paid-ad")
        report = snapshot.inspect_allowlist(a)
        self.assertTrue(report["checks"]["paid_ads"])
        self.assertIn("paid_ad", findings_codes(report))
        with self.assertRaises(snapshot.SnapshotRefusal):
            snapshot.require_valid_allowlist(a)

    def test_real_ids_urls_pii_secrets_and_client_values_are_absent_and_refused(self):
        self.assertEqual([], snapshot.inspect_allowlist(allowlist())["checks"]["real_ids"])
        cases = (
            ("provider id", lambda a: a["included_classes"][5]["items"].append("GTM-AB12CD"), "real_id"),
            ("long number", lambda a: a["included_classes"][5]["items"].append("1234567890"), "real_id"),
            ("sample id", lambda a: a["included_classes"][4]["items"].__setitem__(0, "client-a"), "real_id"),
            ("url", lambda a: a["bind_in_destination"].__setitem__(0, "https://example.com/page"), "real_url"),
            ("email", lambda a: a["bind_in_destination"].__setitem__(0, "Contact owner@example.com"), "pii"),
            ("phone", lambda a: a["bind_in_destination"].__setitem__(0, "+1 555 123 4567"), "pii"),
            ("secret", lambda a: a["included_classes"][5]["items"].append("sk-abcdefghijklmnopqrstuvwxyz"), "secret"),
            ("absolute path", lambda a: a["bind_in_destination"].__setitem__(0, ABS_PATH), "absolute_path"),
        )
        for label, mutate, expected in cases:
            a = allowlist()
            mutate(a)
            with self.subTest(label=label):
                problems = snapshot.validate_allowlist(a)
                self.assertIn(expected, codes(problems))
                report = snapshot.inspect_allowlist(a)
                self.assertTrue(report["checks"]["real_ids"], report["checks"])
                self.assertIn(expected, findings_codes(report))
                with self.assertRaises(snapshot.SnapshotRefusal):
                    snapshot.require_valid_allowlist(a)
        a = allowlist()
        a["description"] = "Prepared for Acme Client."
        self.assertEqual([], snapshot.validate_allowlist(a))
        report = snapshot.inspect_allowlist(a, forbidden_values=("Acme Client",))
        self.assertIn("client_data", findings_codes(report))
        self.assertTrue(report["checks"]["real_ids"])
        with self.assertRaises(snapshot.SnapshotRefusal):
            snapshot.require_valid_allowlist(a, forbidden_values=("Acme Client",))

    def test_structural_edits_are_refused(self):
        a = allowlist()
        a["schema_version"] = "2.0"
        self.assertIn("unsupported_version", codes(snapshot.validate_allowlist(a)))
        a = allowlist()
        a["format"] = "something_else"
        self.assertIn("not_allowed", codes(snapshot.validate_allowlist(a)))
        a = allowlist()
        a["included_classes"] = [row for row in a["included_classes"] if row["class"] != "event_hook"]
        self.assertIn("missing", codes(snapshot.validate_allowlist(a)))
        a = allowlist()
        a["excluded_classes"].append({"class": "mystery", "reason": "No such class."})
        self.assertIn("unknown_class", codes(snapshot.validate_allowlist(a)))
        a = allowlist()
        a["included_classes"][0]["class"] = "ad_campaign"
        self.assertIn("overlap", codes(snapshot.validate_allowlist(a)))
        a = allowlist()
        a["included_classes"][2]["stages"] = ["New", "Won"]
        self.assertIn("pipeline_stages", codes(snapshot.validate_allowlist(a)))
        a = allowlist()
        a["bind_in_destination"] = []
        self.assertIn("bad_form", codes(snapshot.validate_allowlist(a)))
        a = allowlist()
        self.assertEqual([], snapshot.validate_allowlist(a))
        self.assertNotIsInstance(a, str)

    def test_manifest_drift_is_refused(self):
        a = allowlist()
        manifest = snapshot.build_manifest(a)
        self.assertEqual([], snapshot.validate_manifest(manifest, a))
        changed = copy.deepcopy(manifest)
        changed["workflows"][0]["sha256"] = "0" * 64
        self.assertIn("manifest_mismatch", codes(snapshot.validate_manifest(changed, a)))
        changed = copy.deepcopy(manifest)
        changed["entries"][0]["state"] = "active"
        self.assertIn("manifest_mismatch", codes(snapshot.validate_manifest(changed, a)))
        changed = copy.deepcopy(manifest)
        changed["allowlist_sha256"] = "f" * 64
        self.assertIn("manifest_mismatch", codes(snapshot.validate_manifest(changed, a)))
        changed = copy.deepcopy(manifest)
        changed["checks"]["active_senders"] = ["included_classes[0]"]
        self.assertIn("active_sender", codes(snapshot.validate_manifest(changed, a)))
        changed = copy.deepcopy(manifest)
        changed["checks"]["paid_ads"] = ["included_classes[0]"]
        self.assertIn("paid_ad", codes(snapshot.validate_manifest(changed, a)))
        changed = copy.deepcopy(manifest)
        changed["checks"]["real_ids"] = ["included_classes[0]"]
        self.assertIn("real_id", codes(snapshot.validate_manifest(changed, a)))
        changed = copy.deepcopy(manifest)
        changed["checks"]["trigger_suppression"] = False
        self.assertIn("trigger_not_suppressed", codes(snapshot.validate_manifest(changed, a)))
        changed = copy.deepcopy(manifest)
        changed["entries"][5]["items"].append("GTM-AB12CD")
        found = codes(snapshot.validate_manifest(changed, a))
        self.assertIn("real_id", found)
        with self.assertRaises(snapshot.SnapshotRefusal):
            snapshot.build_manifest({"bad": "allowlist"})

    def test_a_changed_workflow_file_makes_the_shipped_manifest_stale(self):
        tmp, root = workflow_copy()
        try:
            w02 = root / "W02-native-lead" / "workflow.json"
            definition = json.loads(w02.read_text(encoding="utf-8"))
            definition["stops"].append("An extra stop.")
            w02.write_text(json.dumps(definition), encoding="utf-8")
            self.assertEqual([], snapshot.validate_allowlist(allowlist(), workflows_dir=root))
            manifest = json.loads(snapshot.MANIFEST_FILE.read_text(encoding="utf-8"))
            self.assertIn("manifest_mismatch",
                          codes(snapshot.validate_manifest(manifest, allowlist(), workflows_dir=root)))
            fresh = snapshot.build_manifest(allowlist(), workflows_dir=root)
            self.assertEqual([], snapshot.validate_manifest(fresh, allowlist(), workflows_dir=root))
            self.assertNotEqual(manifest["workflows"][1]["sha256"], fresh["workflows"][1]["sha256"])
        finally:
            tmp.cleanup()


class TestNoLiveImportOrAgencyCapture(unittest.TestCase):
    def test_the_manifest_claims_no_capture_and_no_live_import(self):
        manifest = snapshot.build_manifest(allowlist())
        self.assertEqual("planned_not_captured", manifest["status"])
        self.assertEqual({
            "mode": "export_only",
            "captured": False,
            "imported": False,
            "agency_capture": False,
            "isolated_location": True,
            "source": "clean_convert_and_flow_template_location",
        }, {key: manifest["capture"][key] for key in snapshot_rules.CAPTURE_KEYS if key != "next_step"})
        self.assertTrue(manifest["capture"]["next_step"])
        for field in ("captured", "imported", "agency_capture"):
            changed = copy.deepcopy(manifest)
            changed["capture"][field] = True
            with self.subTest(field=field):
                found = codes(snapshot.validate_manifest(changed, allowlist()))
                self.assertIn("live_claim", found)
        changed = copy.deepcopy(manifest)
        changed["status"] = "captured"
        self.assertIn("live_claim", codes(snapshot.validate_manifest(changed, allowlist())))
        changed = copy.deepcopy(manifest)
        changed["capture"]["mode"] = "live_import"
        self.assertIn("manifest_mismatch", codes(snapshot.validate_manifest(changed, allowlist())))

    def test_the_allowlist_refuses_a_live_or_agency_capture_claim(self):
        for field in ("captured", "imported", "agency_capture"):
            a = allowlist()
            a["capture"][field] = True
            with self.subTest(field=field):
                found = codes(snapshot.validate_allowlist(a))
                self.assertIn("live_claim", found)
                with self.assertRaises(snapshot.SnapshotRefusal):
                    snapshot.require_valid_allowlist(a)
                with self.assertRaises(snapshot.SnapshotRefusal):
                    snapshot.build_manifest(a)
        a = allowlist()
        a["capture"]["mode"] = "live_import"
        self.assertIn("not_allowed", codes(snapshot.validate_allowlist(a)))
        a = allowlist()
        a["capture"]["isolated_location"] = False
        self.assertIn("not_allowed", codes(snapshot.validate_allowlist(a)))
        a = allowlist()
        a["capture"]["source"] = "live_client_account"
        self.assertIn("not_allowed", codes(snapshot.validate_allowlist(a)))

    def test_the_inventory_says_plainly_that_nothing_was_created_or_captured(self):
        text = snapshot.INVENTORY_FILE.read_text(encoding="utf-8")
        self.assertIn("Design only. No snapshot or container has been created or loaded, "
                      "and no agency capture was run during this build.", text)
        self.assertIn("Status: planned_not_captured", text)
        self.assertIn("captured: no; imported: no; agency capture: no", text)
        self.assertIn("Trigger suppression: yes", text)
        self.assertIn("Active senders: none", text)
        self.assertIn("Paid ads: none", text)
        self.assertIn("Real IDs: none", text)
        manifest = snapshot.build_manifest(allowlist())
        self.assertEqual([], snapshot.validate_inventory(text, manifest))
        missing = text.replace("no agency capture was run during this build", "a capture was run")
        self.assertIn("missing", codes(snapshot.validate_inventory(missing, manifest)))
        missing = text.replace("Trigger suppression: yes", "Trigger suppression: no")
        self.assertIn("missing", codes(snapshot.validate_inventory(missing, manifest)))
        for bad, wanted in (("GTM-AB12CD", "real_id"), ("https://example.com", "real_url"),
                            ("owner@example.com", "pii"), ("sk-abcdefghijklmnopqrstuvwxyz", "secret"),
                            (ABS_PATH, "absolute_path")):
            with self.subTest(bad=bad):
                self.assertIn(wanted, codes(snapshot.validate_inventory(text + "\n" + bad + "\n", manifest)))
        self.assertIn("client_data", codes(snapshot.validate_inventory(text + "\nPrepared for Acme Client.\n",
                                                                      manifest, forbidden_values=("Acme Client",))))

    def test_the_module_is_offline_and_offers_no_capture_or_import(self):
        package = Path(snapshot.__file__).resolve().parent
        allowed_stdlib = {"__future__", "hashlib", "json", "re", "pathlib", "typing"}
        for name in ("rules.py", "build.py", "__init__.py"):
            tree = ast.parse((package / name).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertIn(alias.name.split(".")[0], allowed_stdlib, (name, alias.name))
                elif isinstance(node, ast.ImportFrom):
                    if node.level:
                        self.assertIn(node.module or "", ("", "rules", "build"), name)
                    else:
                        allowed = node.module == "ufa.core.contracts" or node.module.split(".")[0] in allowed_stdlib
                        self.assertTrue(allowed, (name, node.module))
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, {"eval", "exec", "__import__", "open"}, name)
        self.assertEqual(set(), {"capture", "import_snapshot", "publish", "push", "upload", "install",
                                 "apply", "sync"} & set(snapshot.__all__))
        self.assertTrue(callable(snapshot.write_docs))
        self.assertTrue(callable(snapshot.inspect_allowlist))

    def test_write_docs_writes_only_the_two_documents_and_is_deterministic(self):
        a = allowlist()
        before = copy.deepcopy(a)
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "isolated" / "capture"
            paths = snapshot.write_docs(target, a)
            self.assertEqual(a, before, "the allowlist is never changed in place")
            self.assertEqual({"manifest", "inventory"}, set(paths))
            self.assertEqual(["inventory.md", "manifest.json"], sorted(p.name for p in target.iterdir()))
            self.assertEqual(snapshot.MANIFEST_FILE.read_text(encoding="utf-8"), Path(paths["manifest"]).read_text(encoding="utf-8"))
            self.assertEqual(snapshot.INVENTORY_FILE.read_text(encoding="utf-8"), Path(paths["inventory"]).read_text(encoding="utf-8"))
            first = (Path(paths["manifest"]).read_bytes(), Path(paths["inventory"]).read_bytes())
            again = snapshot.write_docs(target, a)
            self.assertEqual(first, (Path(again["manifest"]).read_bytes(), Path(again["inventory"]).read_bytes()))
        bad = allowlist()
        bad["capture"]["captured"] = True
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(snapshot.SnapshotRefusal):
                snapshot.write_docs(Path(tmp) / "out", bad)
            self.assertFalse((Path(tmp) / "out").exists())


if __name__ == "__main__":
    unittest.main()

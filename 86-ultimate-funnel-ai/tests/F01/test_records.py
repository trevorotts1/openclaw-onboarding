"""F01-A1, A2, A3, A5, A7, A8: what a record must hold, and that it is checked on the way in and out."""
import itertools
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import records, tables, validate  # noqa: E402
from ufa.core.contracts.contract_tests import command, example, shape  # noqa: E402

IDENTITY = ("client_id", "workspace_id", "location_id")
ORIGINS = [{"door": door} for door in ("chat", "app", "claude-nine", "schedule")] + [{"door": "app", "ref": "tab-7"}]


class RecordCase(unittest.TestCase):
    def refused(self, kind, record, code=None, where=None):
        with self.assertRaises(records.ContractError) as caught:
            records.encode(kind, record)
        found = caught.exception
        if code:
            self.assertIn(code, [found.code] + [p.code for p in found.problems], str(found))
        if where:
            self.assertIn(where, [p.where for p in found.problems], str(found))
        return found


class TestWriteAndRead(RecordCase):
    """F01-A1"""

    def test_every_contract_and_event_reads_back_as_it_was_written(self):
        self.assertEqual(10, len(records.CONTRACTS))
        for kind in records.KINDS:
            record = example(kind)
            text = records.encode(kind, record)
            self.assertEqual(record, records.decode(kind, text), kind)
            self.assertEqual(text, records.encode(kind, records.decode(kind, text)))

    def test_an_invalid_record_never_becomes_text(self):
        for kind in records.KINDS:
            self.refused(kind, example(kind, surprise=1), "unknown_field", "surprise")
        self.refused("campaign", example("campaign", revision=0))
        self.refused("campaign", example("campaign", revision=1.0))
        self.refused("campaign", example("campaign", revision=True))
        self.refused("campaign", "a text")
        self.refused("nothing_like_it", {})

    def test_what_was_stored_is_checked_again_and_never_repaired(self):
        text = records.encode("campaign", example("campaign"))
        for broken in (text[:-1], "[]", "", text.replace('"do_it_for_me"', '"sometimes"'), text.replace('"revision":1', '"revision":NaN')):
            with self.assertRaises(records.ContractError):
                records.decode("campaign", broken)

    def test_checking_changes_nothing(self):
        record = example("campaign")
        self.assertIs(record, records.check("campaign", record))
        self.assertEqual(example("campaign"), record)

    def test_the_example_of_every_shape_is_valid(self):
        shapes = tables.examples()["shapes"]
        self.assertEqual(set(validate.load("shapes.json")["$defs"]), set(shapes))
        for name in shapes:
            records.check_shape(name, shapes[name])
        with self.assertRaises(records.ContractError):
            records.check_shape("click", shape("click", surprise=1))

    def test_no_schema_rule_goes_unchecked(self):
        for file in validate.SCHEMAS.glob("*.json"):
            validate.load(file.name)
        with self.assertRaises(validate.SchemaError):
            validate._known({"properties": {"x": {"format": "email"}}}, "x.json")


class TestIdentityStatesAndVersions(RecordCase):
    """F01-A2"""

    def test_every_identity_field_is_required(self):
        for kind, about in records.KINDS.items():
            fields = {"schema_version", *IDENTITY, about.id_field}
            schema = validate.load(about.schema)
            if "run_id" in schema["properties"]:
                fields.add("run_id")
            if "request_key" in schema["properties"]:
                fields.add("request_key")
            self.assertLessEqual(fields, set(schema["required"]), kind)
            for field in fields:
                record = example(kind)
                del record[field]
                self.refused(kind, record, where=field)

    def test_ids_are_opaque(self):
        for bad in ("Jane Doe", "jane@example.com", "", "a" * 129, "../x", None, 7):
            self.refused("campaign", example("campaign", run_id=bad), where="run_id")

    def test_the_three_states_are_separate(self):
        states = {name: validate.load("common.json")["$defs"][name]["enum"]
                  for name in ("build_state", "provider_delivery_state", "experiment_state")}
        for values in itertools.product(*states.values()):
            records.check("campaign", example("campaign", **dict(zip(states, values))))
        for name in states:
            self.refused("campaign", example("campaign", **{name: "sort of"}), "not_allowed", name)
            record = example("campaign")
            del record[name]
            self.refused("campaign", record, "missing", name)

    def test_an_unknown_version_is_refused_both_ways_and_says_which(self):
        for kind in records.KINDS:
            for version in ("2.0", "1.1", "", None, 1.0, "missing"):
                record = example(kind, schema_version=version)
                if version == "missing":
                    del record["schema_version"]
                for refuse in (lambda: records.encode(kind, record), lambda: records.decode(kind, json.dumps(record))):
                    with self.assertRaises(records.UnsupportedVersion) as caught:
                        refuse()
                    self.assertEqual("unsupported_version", caught.exception.code)
                    self.assertIn("1.0", str(caught.exception))


class TestDefaultAccounts(RecordCase):
    """F01-A3"""

    def flagged(self, kind, record):
        return [field for field, _ in records.default_account_flags(kind, record)]

    def test_a_named_account_is_not_flagged(self):
        for kind in records.KINDS:
            self.assertEqual([], self.flagged(kind, example(kind)), kind)

    def test_an_account_left_out_or_left_to_a_default_is_flagged_and_refused(self):
        for value in ("default", "Primary", "auto", "*", "", None):
            for kind in ("campaign", "command", "binding"):
                record = example(kind, location_id=value)
                self.assertEqual(["location_id"], self.flagged(kind, record))
                with self.assertRaises(records.ImplicitDefaultAccount) as caught:
                    records.encode(kind, record)
                self.assertEqual("implicit_default_account", caught.exception.code)
        record = example("binding")
        del record["ad_account_id"]
        self.assertEqual(["ad_account_id"], self.flagged("binding", record))
        with self.assertRaises(records.ImplicitDefaultAccount):
            records.check("binding", record)

    def test_no_ad_account_is_said_and_is_not_a_default(self):
        records.check("binding", example("binding", ad_account_id=None))
        self.refused("binding", example("binding", ad_account_id="default"), "implicit_default_account", "ad_account_id")

    def test_a_company_really_called_default_is_flagged_for_the_owner_to_see(self):
        for name in ("Default", "default"):
            record = example("campaign", client_id=name)
            self.assertEqual(["client_id"], self.flagged("campaign", record))
            self.assertEqual(record, records.decode("campaign", records.encode("campaign", record)))
        found = self.refused("campaign", dict(record, workspace_id="default"), "implicit_default_account")
        self.assertEqual(["workspace_id"], [p.where for p in found.problems])

    def test_no_other_default_stands_as_a_client_and_none_as_a_workspace(self):
        others = ("auto", "primary", "any", "none", "global", "main", "current", "all", "null", "undefined", "unknown", "Auto", "*", "", None)
        for kind in records.KINDS:
            for field, values in (("client_id", others), ("workspace_id", ("default", "Default", *others))):
                left_out = example(kind)
                del left_out[field]
                for record in (left_out, *(example(kind, **{field: value}) for value in values)):
                    self.assertEqual([field], self.flagged(kind, record), record)
                    for refuse in (lambda: records.encode(kind, record), lambda: records.check(kind, record), lambda: records.decode(kind, json.dumps(record))):
                        with self.assertRaises(records.ImplicitDefaultAccount, msg=f"{kind}.{field} {record.get(field)!r}") as caught:
                            refuse()
                        self.assertEqual("implicit_default_account", caught.exception.code)

    def test_a_new_record_gets_no_account_by_itself(self):
        with self.assertRaises(records.ImplicitDefaultAccount):
            records.new("campaign", run_id="run-a", offer_revision=1)


class TestWorkingMode(RecordCase):
    """F01-A5"""

    def test_a_new_campaign_does_it_for_me_and_an_unknown_mode_is_refused(self):
        made = records.new("campaign", client_id="client-a", workspace_id="workspace-a", location_id="location-a", run_id="run-a", offer_revision=1)
        self.assertEqual(example("campaign"), made)
        records.check("campaign", example("campaign", working_mode="drive_it_myself"))
        for mode in ("autopilot", "", None, "Do it for me"):
            self.refused("campaign", example("campaign", working_mode=mode), where="working_mode")
        record = example("campaign")
        del record["working_mode"]
        self.refused("campaign", record, "missing", "working_mode")
        self.refused("named_event", example("named_event", body={"working_mode": "autopilot"}), where="body.working_mode")

    def test_a_step_event_names_a_step_of_the_fixed_list(self):
        for step in tables.steps():
            records.check("step_event", example("step_event", step=step))
        self.refused("step_event", example("step_event", step="page.dream"), "not_allowed", "step")
        for state in ("waiting", "now", "done", "failed"):
            records.check("step_event", example("step_event", state=state))
        self.refused("step_event", example("step_event", state="paused"), where="state")
        self.refused("step_event", example("step_event", line="two\nlines"), where="line")

    def test_a_step_that_reports_a_command_says_done_or_refused(self):
        for outcome in ("done", "refused"):
            records.check("step_event", example("step_event", command_id="command-1", command_outcome=outcome))
        self.refused("step_event", example("step_event", command_id="command-1"), where="command_outcome")
        self.refused("step_event", example("step_event", command_outcome="done"))

    def test_a_card_event_holds_what_a_screen_needs(self):
        for kind in ("ad", "audience_plan", "quiz", "report", "question"):
            card = example("card_event", card_kind=kind)
            del card["html_file"]
            records.check("card_event", card)
        page = example("card_event")
        del page["html_file"]
        self.refused("card_event", page, "missing", "html_file")
        self.refused("card_event", example("card_event", record={"kind": "page", "id": "run-a:solo:A"}), "missing", "record.revision")
        self.refused("card_event", example("card_event", card_kind="poster"), where="card_kind")

    def test_a_named_event_is_not_a_step_or_a_card_in_disguise(self):
        for event_type in ("step", "card"):
            self.refused("named_event", example("named_event", event_type=event_type, body={}), where="event_type")
        for event_type, body in (("run", {"campaign": example("campaign")}), ("alert", {"alert": shape("alert")}), ("something_later", {"any": 1})):
            records.check("named_event", example("named_event", event_type=event_type, body=body))
        self.refused("named_event", example("named_event", event_type="alert", body={"alert": {}}))


class TestPlanAnswersField(RecordCase):
    """F26FU4-A1, A2: one optional field on approval_request; records without it read exactly as before."""

    WITHOUT = ('{"action":"page.publish","amount":null,"audience":"Solo owners who clicked the ad",'
               '"expires_at":"2027-01-01T00:00:00Z","kind":"publish",'
               '"object":{"id":"run-a:solo:A","kind":"page","revision":1},'
               '"plan":"Publish the page for solo owners.","undo":"Empty the Domain field of the funnel, and the page has no public address."}')

    def test_absent_or_both_answers_read(self):
        base = shape("approval_request")
        self.assertNotIn("plan_answers", base)
        self.assertEqual(self.WITHOUT, records.canonical(base), "the frozen example is byte for byte as before")
        self.assertEqual(base, records.check_shape("approval_request", dict(base)))
        for reentry in ("ONCE", "ALLOW-MULTIPLE"):
            carried = {**base, "plan_answers": {"publish": "DRAFT", "reentry": reentry}}
            self.assertEqual(carried, records.check_shape("approval_request", carried))
            nested = {**shape("approval"), "request": carried}
            self.assertEqual(nested, records.check_shape("approval", nested))

    def test_any_other_form_is_refused(self):
        base = shape("approval_request")
        for answers in ({"publish": "LIVE", "reentry": "ONCE"}, {"publish": "DRAFT"},
                        {"reentry": "ONCE"}, {"publish": "DRAFT", "reentry": "ONCE", "extra": 1},
                        {"publish": "draft", "reentry": "once"}, None, [], "publish:DRAFT"):
            with self.assertRaises(records.ContractError, msg=repr(answers)):
                records.check_shape("approval_request", {**base, "plan_answers": answers})


class TestPlanLength(RecordCase):
    """F60FU4: a plan holds the owner's whole words, still on one line; the lines around it stay short."""

    def test_a_plan_is_one_line_of_up_to_2500_characters(self):
        base = shape("approval_request")
        for plan in ("a" * 301, "a" * 2500):
            self.assertEqual(plan, records.check_shape("approval_request", {**base, "plan": plan})["plan"])
        for wrong in ({"plan": "a" * 2501}, {"plan": "two\nlines"}, {"plan": ""}, {"audience": "a" * 301}, {"undo": "a" * 301}):
            with self.assertRaises(records.ContractError, msg=str(wrong)[:40]):
                records.check_shape("approval_request", {**base, **wrong})


class TestBoardFields(RecordCase):
    """F01-A7"""
    FIVE = {"stage": "pages", "stage_state": "working", "approval_id": "approval-1", "result_ref": "runs/run-a/solo/r1.html", "origin": {"door": "chat"}}

    def test_none_any_or_all_of_the_five(self):
        self.assertFalse(set(self.FIVE) & set(example("step_event")))
        records.check("step_event", example("step_event"))
        for field, value in self.FIVE.items():
            records.check("step_event", example("step_event", **{field: value}))
        records.check("step_event", example("step_event", **self.FIVE))

    def test_the_six_stage_states_and_no_other(self):
        for state in ("working", "checking", "waiting_on_owner", "failed", "done", "cancelled"):
            records.check("step_event", example("step_event", stage="ads", stage_state=state))
        for state in ("in_progress", "blocked", "Working", "", None):
            self.refused("step_event", example("step_event", stage="ads", stage_state=state), where="stage_state")
        for stage in ("plan", "ads", "pictures", "pages", "follow-up"):
            records.check("step_event", example("step_event", stage=stage))
        self.refused("step_event", example("step_event", stage="follow_up"), where="stage")

    def test_a_result_is_a_path_inside_the_workspace_or_an_https_address(self):
        for good in ("runs/run-a/report.html", "a..b/c.html", "https://www.example.com/solo?x=1"):
            records.check("step_event", example("step_event", result_ref=good))
        for bad in ("/etc/hosts", "~/x", "../x", "runs/../../x", "runs/..", "http://www.example.com", "file:x", "C:\\x", "", "a\n"):
            self.refused("step_event", example("step_event", result_ref=bad), where="result_ref")


class TestOriginAndPictures(RecordCase):
    """F01-A8"""

    def test_a_command_a_step_and_a_card_take_one_origin(self):
        for kind in ("command", "step_event", "card_event"):
            for origin in ORIGINS:
                records.check(kind, example(kind, origin=origin))
            for bad in ({"door": "window"}, {"ref": "tab-7"}, {}, "chat", {"door": "app", "ref": "two words"}, {"door": "app", "user": "x"}, [{"door": "app"}]):
                self.refused(kind, example(kind, origin=bad))

    def test_the_origin_never_changes_what_a_request_is(self):
        digests = {records.payload_digest(example("command", origin=origin, source_channel=channel))
                   for origin in ORIGINS for channel in ("chat", "command_line", "command_center")}
        self.assertEqual({records.payload_digest(example("command"))}, digests)
        self.assertNotIn(records.payload_digest(example("command", inputs={"working_mode": "do_it_for_me"})), digests)

    def test_a_result_names_pictures_by_their_library_reference(self):
        picture = example("creative")["image"]
        records.check("result", example("result", pictures=[picture, picture]))
        records.check("result", example("result", pictures=[]))
        for bad in ("ad-1.png", {"file": "runs/run-a/ad-1.png"}, dict(picture, file="/tmp/ad-1.png"), dict(picture, sha256="abc"), dict(picture, address="http://x")):
            self.refused("result", example("result", pictures=[bad]))

    def test_every_earlier_record_still_reads_back_unchanged(self):
        kept = json.loads((Path(__file__).parent / "records-1.0.json").read_text(encoding="utf-8"))["records"]
        self.assertLessEqual({"command", "step_event", "card_event", "result", *records.CONTRACTS}, {row["kind"] for row in kept})
        for row in kept:
            self.assertEqual(row["text"], records.encode(row["kind"], records.decode(row["kind"], row["text"])), row["kind"])


class TestRulesASchemaCannotSay(RecordCase):
    def test_a_result_that_did_not_work_says_why_and_what_next(self):
        asked = command("page.publish")
        unknown = records.result_for(asked, "unknown", "No answer came back.", "2026-12-22T14:30:00Z")
        self.assertEqual(("unknown_outcome", "after_reconcile"), (unknown["failure_code"], unknown["retry"]))
        self.refused("result", dict(unknown, retry="same_request"), where="retry")
        for state in ("refused", "failed"):
            self.refused("result", example("result", state=state, details={}), where="failure_code")
        self.refused("result", example("result", failure_code="conflict"), where="failure_code")
        self.refused("result", example("result", details={}), "missing", "details.working_mode")

    def test_a_commands_inputs_are_checked_against_its_action(self):
        self.refused("command", example("command", inputs={"working_mode": "sometimes"}), where="inputs.working_mode")
        records.check("command", example("command", action="later.added", inputs={"anything": 1}))

    def test_the_default_page_has_no_rules_and_every_tag_is_approved(self):
        good = example("destination")
        records.check("destination", dict(good, pages=[], default_page_key=None))
        for changes in ({"default_page_key": None}, {"default_page_key": "nowhere"}, {"default_page_key": "solo"}, {"approved_tags": ["creators"]},
                        {"pages": [], "default_page_key": "main"}, {"pages": good["pages"] + good["pages"][:1]}):
            self.refused("destination", dict(good, **changes))
        place = example("destination")
        place["pages"][1]["rules"]["place"] = ["Atlanta"]
        self.refused("destination", place, "unknown_field", "pages[1].rules.place")

    def test_words_alone_never_decide(self):
        for verdict in ("keep_a", "inconclusive", "recommend_b"):
            self.refused("decision", example("decision", verdict=verdict, number_verdict=None), where="number_verdict")
        records.check("decision", example("decision", verdict="wait", number_verdict=None))
        self.refused("decision", example("decision", verdict="repair"))

    def test_a_look_that_passed_has_nothing_failing(self):
        for changes in ({"average": 8.4}, {"average": None}, {"failing_lines": ["line 2"]}, {"automatic_fails": ["no button"]}):
            self.assertTrue(records.shape_problems("look_receipt", shape("look_receipt", **changes)))

    def test_a_stored_record_keeps_shared_bodies_whole(self):
        page = example("stored_record", kind="page_revision", record_id="run-a:solo:A", body=shape("page_revision"))
        records.check("stored_record", page)
        self.refused("stored_record", dict(page, record_id="solo"), where="record_id")
        self.refused("stored_record", dict(page, body={}))
        self.refused("stored_record", dict(page, kind="campaign"), where="kind")

    def test_no_record_carries_a_secret(self):
        # Put together here so that no scanner takes this file for a leak.
        made_up = ("sk" + "-" + "a1b2" * 8, "pit" + "-" + "0a1b2c3d-0000-0000", "Bearer" + " " + "abc", "ghp" + "_" + "a1b2" * 8)
        for value in made_up:
            self.refused("stored_record", example("stored_record", body={"note": [value]}), "secret_value", "body.note[0]")
        for name in ("password", "api_key", "token", "refresh_token", "client_secret", "Authorization"):
            found = self.refused("stored_record", example("stored_record", body={name: "hidden-7"}), "secret_value", f"body.{name}")
            self.assertNotIn("hidden-7", str(found))
        records.check("stored_record", example("stored_record", body={"key_name": "MODEL_API_KEY", "token_version": "1", "pages": ["risk-taking-is-a-long-page-name-here"]}))

    def test_a_refusal_does_not_repeat_a_secret(self):
        value = "sk" + "-" + "a1b2" * 8
        self.assertNotIn(value, str(self.refused("binding", example("binding", identity_ref=value + "!"))))


if __name__ == "__main__":
    unittest.main()

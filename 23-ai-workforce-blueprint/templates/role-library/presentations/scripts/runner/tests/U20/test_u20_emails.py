"""U20-AT55 (emails row): the count Skill 50's own sequences ask for; each has a subject and a body.

A file that exists is not done: an empty subject or body fails the unit so it is rebuilt, and the
bundle step catches a missing email, an empty email, or the wrong count.
"""
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from runner.lanes import extras  # noqa: E402
from runner import unit_api  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.runner import Runner  # noqa: E402


def run_unit(unit, run_dir, writer, **changes):
    fields = dict(unit=unit, run_dir=Path(run_dir), inputs={}, writer=writer,
                  write_line=lambda line: None, run_program=lambda argv: None,
                  alive=lambda: None, overdue=lambda: False)
    fields.update(changes)
    return unit_api.run_once(unit_api.Given(**fields))


def unit_named(name, run_dir, asked=("emails",)):
    for unit in extras.units(Path(run_dir), list(asked)):
        if unit.name == name:
            return unit
    raise KeyError(name)


def write_good_emails(run_dir, asked=("emails",)):
    for item in extras.email_plan(run_dir, list(asked)):
        saved = {"subject": "Subject %d" % item["number"], "body": "Body text for email %d." % item["number"],
                 "sequence": item["sequence_id"], "slot": item["slot"], "number": item["number"],
                 "framework": item["framework"]}
        path = run_dir / "extras" / ("email-%03d.json" % item["number"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(saved), encoding="utf-8")


def test_email_plan_count_comes_from_skill50_sequences(tmp_path):
    run_dir = H.make_run(tmp_path)
    follow_up = extras.email_plan(run_dir, ["emails"])
    assert len(follow_up) == 12, "the high-ticket appointment sequence asks for 12 emails"
    assert [e["number"] for e in follow_up] == list(range(1, 13))
    assert follow_up[0]["sequence_id"] == "high-ticket-appointment"
    assert follow_up[0]["framework"] and follow_up[0]["word_band"]

    with_page = extras.email_plan(run_dir, ["emails", "sales_page"])
    assert len(with_page) == 22, "the landing-page promo sequence adds its 10 emails when a page is chosen"
    assert [e["number"] for e in with_page] == list(range(1, 23))
    assert with_page[12]["sequence_id"] == "landing-page-10-promo"
    assert with_page[12]["slot"] == 1


def test_email_lane_units_follow_the_plan_and_asked_lanes(tmp_path):
    run_dir = H.make_run(tmp_path)
    units = extras.units(run_dir, ["emails"])
    assert len(units) == 12
    assert [u.name for u in units[:2]] == ["email/email-001", "email/email-002"]
    assert units[0].lane == "emails" and units[0].kind == "bulk"
    assert units[0].makes == "extras/email-001.json"
    assert units[0].needs == ("plan/outline", "plan/offer")
    assert len(extras.units(run_dir, [])) == 0
    assert len(extras.units(run_dir, ["emails", "checkout_page"])) == 22


def test_empty_subject_email_fails_and_is_rebuilt(tmp_path):
    run_dir = H.make_run(tmp_path)
    writer = H.FakeWriter([
        json.dumps({"subject": "", "body": "Hello there."}),
        json.dumps({"subject": "One small step", "body": "Hello there, here is the next step."}),
    ])
    unit = unit_named("email/email-001", run_dir)
    first = run_unit(unit, run_dir, writer)
    assert isinstance(first, unit_api.Failed)
    assert H.plain(first.reason), first.reason
    assert "subject" in first.reason.lower()
    assert not (run_dir / "extras" / "email-001.json").exists()
    assert extras.verify(run_dir, ["emails"]), "lane is not done"

    second = run_unit(unit, run_dir, writer, last_reason=first.reason)
    assert isinstance(second, unit_api.Done), getattr(second, "reason", second)
    saved = json.loads((run_dir / "extras" / "email-001.json").read_text(encoding="utf-8"))
    assert saved["subject"] == "One small step" and saved["body"]
    assert len(writer.calls) == 2 and first.reason in writer.calls[1]["own"]


def test_empty_body_email_fails_and_is_rebuilt(tmp_path):
    run_dir = H.make_run(tmp_path)
    writer = H.FakeWriter([
        json.dumps({"subject": "Hi", "body": "   "}),
        json.dumps({"subject": "Hi", "body": "A real body in plain words."}),
    ])
    unit = unit_named("email/email-002", run_dir)
    first = run_unit(unit, run_dir, writer)
    assert isinstance(first, unit_api.Failed)
    assert H.plain(first.reason) and "body" in first.reason.lower()
    assert not (run_dir / "extras" / "email-002.json").exists()
    second = run_unit(unit, run_dir, writer, last_reason=first.reason)
    assert isinstance(second, unit_api.Done)
    assert json.loads((run_dir / "extras" / "email-002.json").read_text(encoding="utf-8"))["body"]


def test_unreadable_email_answer_fails_plainly(tmp_path):
    run_dir = H.make_run(tmp_path)
    writer = H.FakeWriter(["I forgot to write JSON today"])
    result = run_unit(unit_named("email/email-003", run_dir), run_dir, writer)
    assert isinstance(result, unit_api.Failed)
    assert H.plain(result.reason), result.reason
    assert not (run_dir / "extras" / "email-003.json").exists()


def test_bundle_step_catches_empty_email_and_wrong_count(tmp_path):
    run_dir = H.make_run(tmp_path)
    write_good_emails(run_dir)
    assert extras.verify(run_dir, ["emails"]) == []

    # An email that exists but has an empty body.
    bad = {"subject": "Hi", "body": "  ", "sequence": "high-ticket-appointment", "slot": 7}
    (run_dir / "extras" / "email-007.json").write_text(json.dumps(bad), encoding="utf-8")
    problems = extras.verify(run_dir, ["emails"])
    assert [p["unit"] for p in problems] == ["email/email-007"]
    assert "body" in problems[0]["reason"]

    # An email with an empty subject.
    bad["subject"] = ""
    bad["body"] = "A body."
    (run_dir / "extras" / "email-007.json").write_text(json.dumps(bad), encoding="utf-8")
    problems = extras.verify(run_dir, ["emails"])
    assert [p["unit"] for p in problems] == ["email/email-007"]
    assert "subject" in problems[0]["reason"]

    # The count is wrong: 10 emails for a 12-email sequence.
    write_good_emails(run_dir)
    (run_dir / "extras" / "email-011.json").unlink()
    (run_dir / "extras" / "email-012.json").unlink()
    problems = extras.verify(run_dir, ["emails"])
    assert {p["unit"] for p in problems} == {"email/email-011", "email/email-012"}

    # Too many: a 13th email breaks the count the SOP asks for.
    write_good_emails(run_dir)
    (run_dir / "extras" / "email-013.json").write_text(
        json.dumps({"subject": "Extra", "body": "One too many."}), encoding="utf-8")
    problems = extras.verify(run_dir, ["emails"])
    assert [p["unit"] for p in problems] == ["email/email-013"]
    assert "more emails" in problems[0]["reason"]


def test_runner_writes_the_emails_and_rebuilds_the_empty_one(tmp_path):
    run_dir = H.make_run(tmp_path, asked=("emails",))
    good = json.dumps({"subject": "A small step", "body": "Start with one small step today."})
    empty = json.dumps({"subject": "A small step", "body": ""})
    # The writer answers 12 good emails; whichever unit runs first gets one empty body, then
    # is rebuilt with a good one. The retry carries the plain reason.
    answers = [empty] + [good] * 20
    writer = H.FakeWriter(answers)
    runner = Runner(run_dir, modules=[H.plan_module(), extras], writer=writer, provider_limit=20,
                    safe_width=H.FakeRoom(), money=MoneyGuard(50.0))
    summary = runner.run()
    assert summary["state"] == "done", summary
    assert len(extras.email_plan(run_dir, ["emails"])) == 12
    assert extras.verify(run_dir, ["emails"]) == []
    files = sorted((run_dir / "extras").glob("email-*.json"))
    assert len(files) == 12, "one file per email the SOP asks for"
    assert all(json.loads(f.read_text(encoding="utf-8")).get("subject") for f in files)

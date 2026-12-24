"""U12: the copy lane. One unit per slide, small pack, thinking on, a different family checks, repair of one slide."""
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from harness import copy_lane  # noqa: E402
from runner import unit_api  # noqa: E402
from runner import writer_client as wc  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.runner import Runner, discover_lanes  # noqa: E402


def copy_doc(run_dir, number):
    return json.loads((Path(run_dir) / ("copy/slide-%03d.json" % number)).read_text(encoding="utf-8"))


def check_doc(run_dir, number):
    return json.loads((Path(run_dir) / ("checks/copy-slide-%03d.json" % number)).read_text(encoding="utf-8"))


_DEFAULT = object()


def build_copy(run_dir, number, writer=_DEFAULT, **changes):
    writer = H.FakeWriter() if writer is _DEFAULT else writer
    unit = H.unit_named("copy/slide-%03d" % number, run_dir)
    result = H.run_unit(unit, run_dir, writer, **changes)
    return result, writer


# The lane contract.

def test_lane_declares_units_and_follows_asked(tmp_path):
    run_dir = H.make_run(tmp_path, count=3)
    assert tuple(copy_lane.AFTER) == ("plan/outline", "plan/offer")
    units = copy_lane.units(run_dir, ["deck"])
    assert [u.name for u in units] == [
        "copy/slide-001", "copy/slide-002", "copy/slide-003",
        "copy_check/slide-001", "copy_check/slide-002", "copy_check/slide-003"]
    by_name = {u.name: u for u in units}
    for number in (1, 2, 3):
        copy_unit = by_name["copy/slide-%03d" % number]
        assert (copy_unit.lane, copy_unit.kind, copy_unit.makes, copy_unit.needs) == (
            "deck", "bulk", "copy/slide-%03d.json" % number, ("plan/outline", "plan/offer"))
        check_unit = by_name["copy_check/slide-%03d" % number]
        assert (check_unit.lane, check_unit.kind, check_unit.makes, check_unit.needs) == (
            "deck", "check", "checks/copy-slide-%03d.json" % number, ("copy/slide-%03d" % number,))
    assert copy_lane.units(run_dir, []) == []
    assert copy_lane.units(run_dir, ["speech", "video"]) == []
    hundred = copy_lane.units(H.make_run(tmp_path / "hundred", count=100), ["deck"])
    names = [u.name for u in hundred]
    assert "copy/slide-100" in names and "copy_check/slide-100" in names
    assert "copy/slide-1" not in names and "copy/slide-01" not in names
    assert len(hundred) == 200

    lanes = tmp_path / "lanes"
    lanes.mkdir()
    shutil.copy(SCRIPTS / "runner/lanes/copy.py", lanes / "copy.py")
    modules = discover_lanes(lanes)
    assert len(modules) == 1
    assert [u.name for u in modules[0].units(run_dir, ["deck"])][:2] == ["copy/slide-001", "copy/slide-002"]


# U12-AT11: the largest request in a 100-slide run is under 15,000 characters of input.

def test_at11_largest_request_in_a_100_slide_run_is_under_15000(tmp_path):
    run_dir = H.make_run(tmp_path, count=100, write_plan=False)
    writer = H.FakeWriter()
    plan = H.fake_plan_lane(outline=H.make_outline(100), offer=H.make_offer())
    runner = Runner(run_dir, modules=[plan, copy_lane], writer=writer, provider_limit=500,
                    safe_width=H.FakeRoom(), money=MoneyGuard(50.0))
    summary = runner.run()
    assert summary["state"] == "done", summary
    copy_calls = [c for c in writer.calls if "Write the words for slide" in c["own"]]
    check_calls = [c for c in writer.calls if "Check the words for slide" in c["own"]]
    assert len(copy_calls) == 100 and len(check_calls) == 100
    totals = [len(c["shared"]) + len(c["own"]) for c in copy_calls]
    assert 8000 <= max(totals) < 15000, "largest pack was %d characters" % max(totals)
    assert all(len(c["shared"]) + len(c["own"]) < 15000 for c in check_calls)
    assert len({c["shared"] for c in copy_calls}) == 1, "every slide in a run gets the same shared style block"
    assert copy_calls[0]["shared"].startswith("You write the words for ONE slide")
    assert all(c["own"].startswith("Write the words for slide") for c in copy_calls)

    own_50 = next(c["own"] for c in copy_calls if "Write the words for slide 50 of 100." in c["own"])
    assert "Topic 049" in own_50 and "Topic 050" in own_50 and "Topic 051" in own_50
    assert "Topic 001" not in own_50 and "Topic 100" not in own_50, "never the whole deck"


def test_at11_a_very_long_plan_is_still_clipped_under_15000(tmp_path):
    run_dir = H.make_run(tmp_path, count=5, huge=True)
    writer = H.FakeWriter()
    unit = H.unit_named("copy/slide-002", run_dir)
    result = H.run_unit(unit, run_dir, writer, last_reason="A check said " + "r" * 4000)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    call = writer.calls[0]
    assert len(call["shared"]) + len(call["own"]) < 15000, len(call["shared"]) + len(call["own"])
    assert "A check sent this slide back" in call["own"]


# One unit per slide; the words, the two neighbours and the hook line.

def test_copy_writes_one_slide_from_its_own_plan_and_two_neighbours(tmp_path):
    run_dir = H.make_run(tmp_path, count=8)
    result, writer = build_copy(run_dir, 3)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert len(writer.calls) == 1
    shared, own = writer.calls[0]["shared"], writer.calls[0]["own"]
    assert H.TITLE in shared and H.CENTRAL_HOOK in shared and "Keep it plain and warm." in shared
    assert "Write the words for slide 3 of 8." in own
    assert "Topic 003" in own and "Topic 002" in own and "Topic 004" in own
    assert "Topic 001" not in own and "Topic 008" not in own
    assert H.CENTRAL_HOOK not in own

    doc = copy_doc(run_dir, 3)
    assert doc["slide"] == 3 and doc["phase"] == "story"
    assert doc["headline"] == "Clear Steps For Slide 3"
    assert doc["subhead"] == "One small step you can take today."
    assert doc["supporting"] == []
    assert doc["presenter_note"] == "Say why slide 3 matters and what to do next."
    assert doc["on_slide_words"] == [doc["headline"], doc["subhead"]]
    assert doc["revision"] == 0


def test_hook_slides_get_the_exact_hook_line(tmp_path):
    run_dir = H.make_run(tmp_path, count=8)
    outline = json.loads((run_dir / "plan/outline.json").read_text(encoding="utf-8"))
    result, writer = build_copy(run_dir, 2)
    assert isinstance(result, unit_api.Done)
    assert H.CENTRAL_HOOK in writer.calls[0]["own"]
    section_hook = outline["hook_package"]["section_hooks"][1]
    result, writer = build_copy(run_dir, 4)
    assert isinstance(result, unit_api.Done)
    assert section_hook in writer.calls[0]["own"]
    assert "Hook line for this slide" in writer.calls[0]["own"]


def test_running_copy_twice_gives_the_same_files(tmp_path):
    def build(folder):
        run_dir = H.make_run(folder, count=8)
        writer = H.FakeWriter()
        for number in (3, 4):
            result, _ = build_copy(run_dir, number, writer)
            assert isinstance(result, unit_api.Done)
        return [(run_dir / ("copy/slide-%03d.json" % n)).read_bytes() for n in (3, 4)]

    assert build(tmp_path / "a") == build(tmp_path / "b")


# Copy failures are plain and the retry carries the reason.

@pytest.mark.parametrize("answer, word", [
    ("this is not JSON", "shape"),
    ({"subhead": "No headline here.", "presenter_note": "A note."}, "headline"),
    ({"headline": "A Headline", "subhead": ""}, "presenter note"),
])
def test_bad_copy_answer_fails_plainly_and_the_retry_carries_the_reason(tmp_path, answer, word):
    run_dir = H.make_run(tmp_path, count=8)
    bad = H.FakeWriter(answers=[answer])
    result, _ = build_copy(run_dir, 3, bad)
    assert isinstance(result, unit_api.Failed)
    H.plain(result.reason)
    assert word in result.reason.lower()
    assert not (run_dir / "copy/slide-003.json").exists()

    good = H.FakeWriter()
    second, _ = build_copy(run_dir, 3, good, last_reason=result.reason)
    assert isinstance(second, unit_api.Done), getattr(second, "reason", second)
    assert result.reason in good.calls[0]["own"]
    assert copy_doc(run_dir, 3)["revision"] == 1


def test_copy_without_a_writer_fails_plainly(tmp_path):
    run_dir = H.make_run(tmp_path, count=8)
    result, _ = build_copy(run_dir, 3, None)
    assert isinstance(result, unit_api.Failed)
    H.plain(result.reason)


# The check unit and the receipt.

def test_check_passes_and_writes_the_receipt(tmp_path):
    run_dir = H.make_run(tmp_path, count=8)
    result, _ = build_copy(run_dir, 3)
    assert isinstance(result, unit_api.Done)
    checker = H.FakeWriter()
    unit = H.unit_named("copy_check/slide-003", run_dir)
    result = H.run_unit(unit, run_dir, checker)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    shared, own = checker.calls[0]["shared"], checker.calls[0]["own"]
    assert shared.startswith("You check the words of ONE slide")
    assert "Check the words for slide 3 of 8." in own
    assert "Clear Steps For Slide 3" in own and "Topic 003" in own
    doc = check_doc(run_dir, 3)
    assert doc["slide"] == 3 and doc["passed"] is True and doc["problems"] == []
    assert doc["receipt_line"] == ""


def test_check_without_a_writer_fails_plainly(tmp_path):
    run_dir = H.make_run(tmp_path, count=8)
    assert isinstance(build_copy(run_dir, 3)[0], unit_api.Done)
    unit = H.unit_named("copy_check/slide-003", run_dir)
    result = H.run_unit(unit, run_dir, None)
    assert isinstance(result, unit_api.Failed)
    H.plain(result.reason)


# Repair of single slides: only the one slide the check sends back is written again.

def test_check_sends_back_only_the_one_slide_then_passes(tmp_path):
    run_dir = H.make_run(tmp_path, count=8, write_plan=False)
    plan = H.fake_plan_lane(outline=H.make_outline(8), offer=H.make_offer())
    writer = H.FakeWriter(fail_checks={3: 1})
    runner = Runner(run_dir, modules=[plan, copy_lane], writer=writer, provider_limit=500,
                    safe_width=H.FakeRoom(), money=MoneyGuard(50.0))
    summary = runner.run()
    assert summary["state"] == "done", summary

    def calls(kind, number):
        marker = "Write the words for slide %d of 8." % number if kind == "copy" else \
                 "Check the words for slide %d of 8." % number
        return [c for c in writer.calls if marker in c["own"]]

    assert len(calls("copy", 3)) == 2
    for number in (1, 2, 4, 5, 6, 7, 8):
        assert len(calls("copy", number)) == 1, number
    assert len(calls("check", 3)) == 2
    for number in (1, 2, 4, 5, 6, 7, 8):
        assert len(calls("check", number)) == 1, number
    assert copy_doc(run_dir, 3)["revision"] == 1
    assert copy_doc(run_dir, 3)["headline"] == "Fixed Steps For Slide 3"
    assert copy_doc(run_dir, 4)["revision"] == 0
    assert "sent this slide back" in calls("copy", 3)[1]["own"]
    assert "two ideas at once" in calls("copy", 3)[1]["own"]

    failed = [line for line in read_lines(run_dir / "ledger.jsonl") if line["event"] == "failed"]
    redo = [line for line in failed if line.get("redo") == "copy/slide-003"]
    assert len(redo) == 1 and redo[0]["unit"] == "copy_check/slide-003"
    H.plain(redo[0]["reason"])
    units = json.loads((run_dir / "units.json").read_text(encoding="utf-8"))["units"]
    assert all(rec["state"] == "done" for rec in units.values())
    assert len(units) == 18


def test_checker_words_with_codes_or_paths_are_cleaned_for_the_person(tmp_path):
    run_dir = H.make_run(tmp_path, count=8)
    assert isinstance(build_copy(run_dir, 3)[0], unit_api.Done)
    unit = H.unit_named("copy_check/slide-003", run_dir)
    writer = H.FakeWriter(answers=[{
        "passed": False,
        "problems": ["AF-OBI-2 broke /secret/path/copy-slide-003.json on slide 3"],
    }])
    result = H.run_unit(unit, run_dir, writer)
    assert isinstance(result, unit_api.Failed)
    H.plain(result.reason)
    assert "AF-" not in result.reason and "secret" not in result.reason and ".json" not in result.reason


def test_check_stops_rewriting_after_two_revisions_and_a_person_can_keep_the_version(tmp_path):
    run_dir = H.make_run(tmp_path, count=8)
    doc = {
        "slide": 3, "phase": "story", "title": "Topic 003", "headline": "Clear Steps For Slide 3",
        "subhead": "One small step you can take today.", "supporting": [],
        "presenter_note": "Say why slide 3 matters.", "on_slide_words": ["Clear Steps For Slide 3"],
        "revision": 2,
    }
    (run_dir / "copy" / "slide-003.json").write_text(json.dumps(doc), encoding="utf-8")
    unit = H.unit_named("copy_check/slide-003", run_dir)
    failing = H.FakeWriter(answers=[{"passed": False, "problems": ["The headline needs a plainer word."]}])
    result = H.run_unit(unit, run_dir, failing)
    assert isinstance(result, unit_api.Failed)
    assert result.redo is None, "after two rewrites the check climbs the ladder instead of looping"
    H.plain(result.reason)
    assert "plainer word" in result.reason
    assert len(failing.calls) == 1

    answer = {"answer": "A", "choices": [{"key": "A", "label": "Use this version"},
                                          {"key": "B", "label": "Try again"}]}
    keeper = H.FakeWriter(answers=[{"passed": False, "problems": ["Should not be called."]}])
    result = H.run_unit(unit, run_dir, keeper, answer=answer)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert keeper.calls == [], "a person's yes to keep the version makes no paid call"
    saved = check_doc(run_dir, 3)
    assert saved["passed"] is True and saved["accepted_by_person"] is True

    retry = {"answer": "B", "choices": [{"key": "A", "label": "Use this version"},
                                        {"key": "B", "label": "Try again"}]}
    again = H.FakeWriter(answers=[{"passed": False, "problems": ["Still wrong."]}])
    result = H.run_unit(unit, run_dir, again, answer=retry)
    assert isinstance(result, unit_api.Failed)
    assert result.redo is None
    assert len(again.calls) == 1


# U12-AT24: a different model family checks than wrote; only the one-key box carries the exception line.

def test_at24_every_normal_box_checks_with_a_different_family_and_thinking_on(tmp_path):
    for index, (label, box, live) in enumerate(H.normal_boxes()):
        case = tmp_path / ("box-%d" % index)
        case.mkdir()
        run_dir = H.make_run(case, count=8)
        transport = H.RoutingTransport()
        client = H.make_client(box, live, transport, case)
        picks = client.picks()
        checker = picks["checker"]
        for role in ("bulk", "next", "strong"):
            assert checker.family != picks[role].family, (label, role, checker, picks[role])
        for declared in copy_lane.units(run_dir, ["deck"]):
            picked = client.pick(declared, 1)
            if declared.kind == "check":
                assert picked.family != picks["bulk"].family, (label, declared.name)
            else:
                assert picked.family == picks["bulk"].family, (label, declared.name)

        copy_unit = H.unit_named("copy/slide-003", run_dir)
        first = H.run_unit(copy_unit, run_dir, client.writer_for(copy_unit, 1))
        assert isinstance(first, unit_api.Done), (label, getattr(first, "reason", first))
        check_unit = H.unit_named("copy_check/slide-003", run_dir)
        second = H.run_unit(check_unit, run_dir, client.writer_for(check_unit, 1))
        assert isinstance(second, unit_api.Done), (label, getattr(second, "reason", second))

        assert len(transport.requests) == 2
        copy_model = transport.requests[0]["body"]["model"]
        check_model = transport.requests[1]["body"]["model"]
        assert wc.family_of(copy_model) != wc.family_of(check_model), (label, copy_model, check_model)
        for request in transport.requests:
            body = request["body"]
            blob = json.dumps(body).lower()
            assert "disabled" not in blob, (label, body)
            assert '"effort": "none"' not in blob and '"effort":"none"' not in blob, (label, body)
            assert '"think": false' not in blob and '"think":false' not in blob, (label, body)
            if "thinking" in body:
                assert body["thinking"] == {"type": "enabled"}, (label, body)
            elif "reasoning" in body:
                assert body["reasoning"]["effort"] in ("low", "high", "max"), (label, body)
            elif "think" in body:
                assert body["think"] not in (False, "off", "none"), (label, body)
            else:
                raise AssertionError("%s: no thinking-on field in %r" % (label, body))
        saved = check_doc(run_dir, 3)
        assert saved["passed"] is True and saved["receipt_line"] == ""
        assert saved["checker_family"] == checker.family
        assert saved["writer_family"] == picks["bulk"].family


def test_at24_deepseek_key_only_box_carries_the_named_exception_line_on_the_receipt(tmp_path):
    run_dir = H.make_run(tmp_path, count=8)
    transport = H.RoutingTransport()
    client = H.make_client(H.deepseek_only_box(), {"deepseek": list(H.DEEPSEEK_LIVE)}, transport, tmp_path)
    picks = client.picks()
    assert picks["bulk"].family == picks["checker"].family == "deepseek"
    exception = client.checker_exception()
    assert exception is not None and exception["same_family"] is True
    line = exception["receipt_line"]
    assert line == "Add an OpenRouter key so a different model can check the work."
    assert line == wc.DEEPSEEK_ONLY_EXCEPTION_LINE
    for declared in copy_lane.units(run_dir, ["deck"]):
        if declared.kind == "check":
            assert client.pick(declared, 1).family == picks["bulk"].family, declared.name

    copy_unit = H.unit_named("copy/slide-003", run_dir)
    assert isinstance(H.run_unit(copy_unit, run_dir, client.writer_for(copy_unit, 1)), unit_api.Done)
    check_unit = H.unit_named("copy_check/slide-003", run_dir)
    assert isinstance(H.run_unit(check_unit, run_dir, client.writer_for(check_unit, 1)), unit_api.Done)
    assert wc.family_of(transport.requests[0]["body"]["model"]) == wc.family_of(transport.requests[1]["body"]["model"])
    saved = check_doc(run_dir, 3)
    assert saved["passed"] is True
    assert saved["receipt_line"] == line
    assert line in (run_dir / "checks" / "copy-slide-003.json").read_text(encoding="utf-8")


def test_a_same_family_check_without_the_exception_is_refused_before_a_paid_call(tmp_path):
    run_dir = H.make_run(tmp_path, count=8)
    transport = H.RoutingTransport()
    box = wc.Box(kind="claude-nine", router_base="http://127.0.0.1:20128/v1")
    client = H.make_client(box, {"router": ["ds/deepseek-flash"]}, transport, tmp_path)
    picks = client.picks()
    assert picks["checker"].family == picks["bulk"].family
    assert client.checker_exception() is None

    copy_unit = H.unit_named("copy/slide-003", run_dir)
    assert isinstance(H.run_unit(copy_unit, run_dir, client.writer_for(copy_unit, 1)), unit_api.Done)
    before = len(transport.requests)
    check_unit = H.unit_named("copy_check/slide-003", run_dir)
    result = H.run_unit(check_unit, run_dir, client.writer_for(check_unit, 1))
    assert isinstance(result, unit_api.Failed)
    H.plain(result.reason)
    assert len(transport.requests) == before, "no paid check call when the checker shares the writer's family"
    assert not (run_dir / "checks" / "copy-slide-003.json").exists()


# Q11 and Q8: no model id, limit, price, operator path or client name in the lane's source.

def test_copy_source_carries_no_model_id_limit_price_or_operator_path():
    source = (SCRIPTS / "runner/lanes/copy.py").read_text(encoding="utf-8")
    low = source.lower()
    for token in ("deepseek", "openrouter", "opus-chain", "nano-banana", "gpt-image", "happywan",
                  "sunburst", "flare", "2,500", "64,000", "standard_cap", "/volumes/", "/users/",
                  "trevor", "blackceo"):
        assert token not in low, token
    assert not re.search(r"\$\d", source)

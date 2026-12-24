"""U11: the plan lane. Research, arc, offer, slide list; Signature outline from the structure file;
slide count from minutes, never under the Signature floor; the three provers pass on that outline."""
import copy
import hashlib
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
from harness import plan_lane  # noqa: E402
from runner import unit_api  # noqa: E402
from runner import writer_client as wc  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.runner import Runner, discover_lanes  # noqa: E402


def outline_count(minutes=90):
    return plan_lane.slide_count_from_minutes(minutes, H.structure(), signature=True)


def built_outline(tmp_path, minutes=90):
    run_dir = H.make_run(tmp_path, minutes=minutes)
    count = outline_count(minutes)
    result = H.run_unit(H.unit_named("plan/outline", run_dir), run_dir,
                        H.FakeWriter(outline=H.outline_answer(count)))
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    return run_dir, json.loads((run_dir / "plan/outline.json").read_text(encoding="utf-8"))


def plain(reason):
    """A reason a person reads: plain words, no codes, no paths, ends on a next step."""
    assert reason.strip().endswith(".")
    assert not re.search(r"AF-[A-Z]", reason), reason
    assert "/" not in reason and "\\" not in reason, reason
    assert not re.search(r"https?://", reason), reason
    assert "try" in reason.lower() or "fix" in reason.lower(), reason


# U11-AT46: the fingerprints still match, and the three provers pass on an outline built by U11.

EXPECTED_SACRED = {
    "MASTERDOC.md",
    "frame-templates/the-original.md",
    "frame-templates/the-quest.md",
    "frame-templates/the-rulebook.md",
    "frame-templates/the-vault.md",
    "intake/sp-8-questions.json",
    "structure/sp_structure.json",
}


def test_sacred_fingerprints_still_match():
    hashes = json.loads((H.S51 / "scripts/sacred-structure-hashes.json").read_text(encoding="utf-8"))
    expected = {key: value for key, value in hashes.items() if not key.startswith("_")}
    assert set(expected) == EXPECTED_SACRED
    for rel, want in expected.items():
        got = hashlib.sha256((H.S51 / rel).read_bytes()).hexdigest()
        assert got == want, rel


def test_three_provers_pass_on_an_outline_built_by_u11(tmp_path):
    run_dir, outline = built_outline(tmp_path, minutes=90)
    floor = plan_lane._signature_floor(H.structure())
    assert outline["slide_count"] == len(outline["slides"]) >= floor
    assert str(run_dir) not in (run_dir / "plan/outline.json").read_text(encoding="utf-8")

    sp_doc, env = H.signed_sp_intake(tmp_path)
    stage = H.stage_for_provers(tmp_path, outline, sp_doc)
    checks = [
        ("prove_sp_intake.py", [stage / "working/copy/sp_intake.json"], env),
        ("prove_sp_structure.py", ["--deck", stage / "working/copy/sp_structure.json",
                                   "--structure", H.STRUCTURE], None),
        ("prove_sp_no_pitch.py", ["--run-dir", stage, "--contract", H.STRUCTURE], None),
        ("prove_sp_routing.py", ["--run-dir", stage], None),
    ]
    for script, args, extra in checks:
        result = H.run_prover(script, args, env=extra)
        assert result.returncode == 0, "%s: %s%s" % (script, result.stdout, result.stderr)


def test_the_provers_bite_when_the_outline_breaks(tmp_path):
    _, outline = built_outline(tmp_path / "base")
    sp_doc, env = H.signed_sp_intake(tmp_path)

    no_label = copy.deepcopy(outline)
    no_label["slides"][0]["label_slide"] = False
    stage = H.stage_for_provers(tmp_path / "label", no_label, sp_doc)
    result = H.run_prover("prove_sp_structure.py",
                          ["--deck", stage / "working/copy/sp_structure.json", "--structure", H.STRUCTURE])
    assert result.returncode != 0
    assert "AF-SP-PHASE-LABEL" in result.stdout + result.stderr

    offer_in_teach = copy.deepcopy(outline)
    teaching = next(s for s in offer_in_teach["slides"] if s["phase"] == "teaching")
    teaching["title"] = H.OFFER
    stage = H.stage_for_provers(tmp_path / "pitch", offer_in_teach, sp_doc)
    result = H.run_prover("prove_sp_no_pitch.py", ["--run-dir", stage, "--contract", H.STRUCTURE])
    assert result.returncode != 0
    assert "AF-SP-PITCH-IN-TEACH" in result.stdout + result.stderr

    stage = H.stage_for_provers(tmp_path / "claim", outline, sp_doc,
                                intake={"presentation_type": "signature"})
    result = H.run_prover("prove_sp_routing.py", ["--run-dir", stage])
    assert result.returncode != 0
    assert "AF-SP-TYPE-UNDECLARED" in result.stdout + result.stderr

    unproven = copy.deepcopy(sp_doc)
    unproven["answers"]["q3"] = "Words the client never said."
    (tmp_path / "unproven.json").write_text(json.dumps(unproven), encoding="utf-8")
    result = H.run_prover("prove_sp_intake.py", [tmp_path / "unproven.json"], env=env)
    assert result.returncode != 0
    assert "AF-SP-PROVENANCE" in result.stdout + result.stderr


# The lane contract.

def test_plan_lane_declares_contract_units_and_follows_asked(tmp_path):
    run_dir = H.make_run(tmp_path)
    assert tuple(getattr(plan_lane, "AFTER", ())) == ()
    units = plan_lane.units(run_dir, ["deck"])
    assert [u.name for u in units] == ["plan/outline", "plan/offer"]
    by_name = {u.name: u for u in units}
    for name, makes in (("plan/outline", "plan/outline.json"), ("plan/offer", "plan/offer.json")):
        unit = by_name[name]
        assert (unit.lane, unit.kind, unit.makes, unit.needs) == ("plan", "strong", makes, ())
    assert plan_lane.units(run_dir, []) == []

    one = tmp_path / "lanes"
    one.mkdir()
    shutil.copy(SCRIPTS / "runner/lanes/plan.py", one / "plan.py")
    modules = discover_lanes(one)
    assert len(modules) == 1
    assert [u.name for u in modules[0].units(run_dir, ["deck"])] == ["plan/outline", "plan/offer"]


# Slide count from minutes, never under the Signature floor.

@pytest.mark.parametrize("minutes, low, high", [(10, 10, 15), (20, 20, 28), (45, 45, 60),
                                                (60, 60, 80), (90, 100, None)])
def test_slide_count_from_minutes_inside_the_table(minutes, low, high):
    count = plan_lane.slide_count_from_minutes(minutes, None, signature=False)
    assert count >= low
    if high is not None:
        assert count <= high


@pytest.mark.parametrize("minutes", [5, 10, 20, 45, 60, 90])
def test_signature_slide_count_is_never_under_the_floor(minutes):
    floor = plan_lane._signature_floor(H.structure())
    assert floor == H.structure()["slide_floor"]["default_minimum"]
    assert plan_lane.slide_count_from_minutes(minutes, H.structure(), signature=True) >= floor


def test_a_short_talk_still_gets_a_full_signature_outline(tmp_path):
    run_dir = H.make_run(tmp_path, minutes=10)
    floor = plan_lane._signature_floor(H.structure())
    result = H.run_unit(H.unit_named("plan/outline", run_dir), run_dir,
                        H.FakeWriter(outline=H.outline_answer(floor)))
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    outline = json.loads((run_dir / "plan/outline.json").read_text(encoding="utf-8"))
    assert outline["minutes"] == 10 and outline["slide_count"] >= floor
    sp_doc, _ = H.signed_sp_intake(tmp_path)
    stage = H.stage_for_provers(tmp_path, outline, sp_doc)
    result = H.run_prover("prove_sp_structure.py",
                          ["--deck", stage / "working/copy/sp_structure.json", "--structure", H.STRUCTURE])
    assert result.returncode == 0, result.stdout + result.stderr


# Research, arc, slide list, built from the structure file, by the strong writer.

def test_outline_has_research_arc_and_slide_list_from_the_strong_writer(tmp_path):
    run_dir = H.make_run(tmp_path, minutes=45)
    count = outline_count(45)
    writer = H.FakeWriter(outline=H.outline_answer(count))
    unit = H.unit_named("plan/outline", run_dir)
    assert unit.kind == "strong"
    result = H.run_unit(unit, run_dir, writer)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert len(writer.calls) == 1 and writer.calls[0]["shared"].strip()
    own = writer.calls[0]["own"]
    assert H.TITLE in own and H.OFFER in own and "45 minutes" in own and str(count) in own

    structure = H.structure()
    outline = json.loads((run_dir / "plan/outline.json").read_text(encoding="utf-8"))
    assert outline["research"]["key_points"] and outline["arc"]["promise"]
    assert outline["deck_type"] == "signature_presentation" and outline["signature_frame"] == H.FRAME
    assert len(outline["slides"]) == count
    phases = [s["phase"] for s in outline["slides"]]
    order = [p for i, p in enumerate(phases) if i == 0 or p != phases[i - 1]]
    assert order == structure["phase_ordering"]["must_be_in_order"]
    labels = [s for s in outline["slides"] if s["label_slide"]]
    assert [s["phase"] for s in labels] == order
    for phase in structure["neeit_quadrant"]["required_in_phases"]:
        tags = {t for s in outline["slides"] if s["phase"] == phase for t in s["tags"]}
        assert {"N.E.E.I.T.", "4-Quadrant"} <= tags
    all_tags = {t for s in outline["slides"] for t in s["tags"]}
    for marker in structure["movement_message_methodology"]["required_markers"]:
        assert marker in all_tags
    assert sum(1 for s in outline["slides"] if "CASE_STUDY" in s["tags"]) == 1
    assert all(s["suggested_image"].strip() and s["title"].strip() for s in outline["slides"])
    hooks = outline["hook_package"]
    assert hooks["central_hook"].strip() and len(hooks["section_hooks"]) == 4
    assert len({h.strip().lower() for h in hooks["section_hooks"]}) == 4
    assert hooks["central_hook"].strip().lower() not in {h.strip().lower() for h in hooks["section_hooks"]}
    assert 3 <= outline["teaching_steps"] <= 7


class OneShotStream(wc.Stream):
    def __init__(self, chunks):
        self.chunks = list(chunks)

    def read(self, timeout):
        return self.chunks.pop(0) if self.chunks else wc._END

    def close(self):
        pass


class OneShotTransport:
    def __init__(self, text):
        self.text = text
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        return OneShotStream([
            {"choices": [{"delta": {"reasoning_content": "thinking about the slides"}}]},
            {"choices": [{"delta": {"content": self.text}, "finish_reason": "stop"}]},
        ])


def test_outline_goes_through_the_strong_writer_with_thinking_on(tmp_path):
    run_dir = H.make_run(tmp_path, minutes=90)
    count = outline_count(90)
    transport = OneShotTransport(json.dumps(H.outline_answer(count)))
    box = wc.Box(kind="openclaw", deepseek_key="fake-deepseek-value",
                 openrouter_key="fake-openrouter-value",
                 deepseek_base="http://fake.deepseek/v1", openrouter_base="http://fake.openrouter/v1")
    client = wc.WriterClient(
        box=box, transport=transport,
        live_models={"deepseek": ["deepseek-flash", "deepseek-v4.1-flash"],
                     "openrouter": ["deepseek/deepseek-v4.1-flash-1214", "anthropic/claude-sonnet-4",
                                    "openai/gpt-4o", "google/gemini-2.5-pro", "google/gemini-2.5-flash"]},
        counter_dir=tmp_path / "counter", u2_results_path=tmp_path / "no-u2.json")
    unit = H.unit_named("plan/outline", run_dir)
    result = H.run_unit(unit, run_dir, client.writer_for(unit, 1))
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert len(transport.requests) == 1
    body = transport.requests[0]["body"]
    assert body["model"] == client.picks()["strong"].model
    assert body["thinking"] == {"type": "enabled"}
    assert body["reasoning_effort"] in ("low", "high", "max")
    assert "disabled" not in json.dumps(body).lower()


# The provers run as checks with the repair ladder; failures are plain words.

def test_offer_name_in_a_teaching_slide_fails_the_check_and_the_retry_repairs(tmp_path):
    run_dir = H.make_run(tmp_path, minutes=90)
    count = outline_count(90)
    bad = H.outline_answer(count)
    teaching_slide = next(s for s in bad["slides"] if s["slide"] == 25)
    teaching_slide["title"] = H.OFFER
    writer = H.FakeWriter(outline=[bad, H.outline_answer(count)])
    unit = H.unit_named("plan/outline", run_dir)

    first = H.run_unit(unit, run_dir, writer)
    assert isinstance(first, unit_api.Failed)
    plain(first.reason)
    assert "AF-SP-PITCH-IN-TEACH" in first.detail
    assert not (run_dir / "plan/outline.json").exists()

    second = H.run_unit(unit, run_dir, writer, last_reason=first.reason)
    assert isinstance(second, unit_api.Done), getattr(second, "reason", second)
    assert len(writer.calls) == 2
    assert first.reason in writer.calls[1]["own"]


def test_unreadable_answer_fails_plainly_and_the_retry_carries_the_reason(tmp_path):
    run_dir = H.make_run(tmp_path, minutes=90)
    count = outline_count(90)
    writer = H.FakeWriter(outline=["I cannot make JSON today", H.outline_answer(count)])
    unit = H.unit_named("plan/outline", run_dir)
    first = H.run_unit(unit, run_dir, writer)
    assert isinstance(first, unit_api.Failed)
    plain(first.reason)
    assert "shape" in first.reason.lower()
    second = H.run_unit(unit, run_dir, writer, last_reason=first.reason)
    assert isinstance(second, unit_api.Done)
    assert first.reason in writer.calls[1]["own"]


def test_plan_answer_without_research_is_failed_plainly(tmp_path):
    run_dir = H.make_run(tmp_path)
    bad = H.outline_answer(100)
    bad.pop("research")
    result = H.run_unit(H.unit_named("plan/outline", run_dir), run_dir, H.FakeWriter(outline=bad))
    assert isinstance(result, unit_api.Failed)
    plain(result.reason)
    assert "research" in result.reason.lower()


def test_signature_outline_without_an_offer_name_fails_plainly(tmp_path):
    run_dir = H.make_run(tmp_path)
    intake = json.loads((run_dir / "plan/intake.json").read_text(encoding="utf-8"))
    for key in ("offer_name", "signature_frame"):
        intake.pop(key, None)
    (run_dir / "plan/intake.json").write_text(json.dumps(intake), encoding="utf-8")
    (run_dir / "plan/sp_intake.json").unlink()
    writer = H.FakeWriter(outline=H.outline_answer(100))
    result = H.run_unit(H.unit_named("plan/outline", run_dir), run_dir, writer)
    assert isinstance(result, unit_api.Failed)
    plain(result.reason)
    assert "offer" in result.reason.lower()
    assert not (run_dir / "plan/outline.json").exists()


def test_claim_gate_failure_is_repaired_plainly(tmp_path):
    run_dir = H.make_run(tmp_path)
    intake = json.loads((run_dir / "plan/intake.json").read_text(encoding="utf-8"))
    intake["deck_type"] = "presentation"
    (run_dir / "plan/intake.json").write_text(json.dumps(intake), encoding="utf-8")
    result = H.run_unit(H.unit_named("plan/outline", run_dir), run_dir, H.FakeWriter())
    assert isinstance(result, unit_api.Failed)
    plain(result.reason)
    assert "AF-SP-TYPE-UNDECLARED" in result.detail


def test_structure_hash_mismatch_fails_before_any_writer_call(tmp_path):
    run_dir = H.make_run(tmp_path, pin_structure=False)
    changed = H.structure()
    changed["description"] = changed.get("description", "") + " changed"
    (run_dir / "plan/sp_structure.json").write_text(json.dumps(changed), encoding="utf-8")
    writer = H.FakeWriter()
    result = H.run_unit(H.unit_named("plan/outline", run_dir), run_dir, writer)
    assert isinstance(result, unit_api.Failed)
    plain(result.reason)
    assert "Signature rules" in result.reason
    assert writer.calls == []
    assert not (run_dir / "plan/outline.json").exists()


# The offer unit.

def test_offer_unit_writes_the_offer_with_the_strong_writer(tmp_path):
    run_dir = H.make_run(tmp_path)
    writer = H.FakeWriter()
    unit = H.unit_named("plan/offer", run_dir)
    assert unit.kind == "strong" and unit.makes == "plan/offer.json"
    result = H.run_unit(unit, run_dir, writer)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert len(writer.calls) == 1
    assert H.OFFER in writer.calls[0]["own"] and "$497" in writer.calls[0]["own"]
    data = json.loads((run_dir / "plan/offer.json").read_text(encoding="utf-8"))
    offer = data["offer"]
    assert offer["name"] == H.OFFER and offer["price"] == "$497"
    assert offer["promise"] and offer["what_you_get"] and offer["guarantee"] and offer["close"]
    assert data["title"] == H.TITLE and data["offer_tokens"] == [H.OFFER]


def test_offer_without_a_promise_is_failed_plainly(tmp_path):
    run_dir = H.make_run(tmp_path)
    bad = H.offer_answer()
    bad["offer"].pop("promise")
    result = H.run_unit(H.unit_named("plan/offer", run_dir), run_dir, H.FakeWriter(offer=bad))
    assert isinstance(result, unit_api.Failed)
    plain(result.reason)
    assert "promise" in result.reason.lower()


# The real runner loads the lane, runs both units and reaches done.

def test_runner_runs_the_plan_lane_to_done(tmp_path):
    run_dir = H.make_run(tmp_path, minutes=90)
    count = outline_count(90)
    writer = H.FakeWriter(outline=H.outline_answer(count), offer=H.offer_answer())
    runner = Runner(run_dir, modules=[plan_lane], writer=writer, provider_limit=10,
                    safe_width=H.FakeRoom(), money=MoneyGuard(50.0))
    summary = runner.run()
    assert summary["state"] == "done", summary
    units = json.loads((run_dir / "units.json").read_text(encoding="utf-8"))["units"]
    assert units["plan/outline"]["state"] == "done" and units["plan/outline"]["file"] == "plan/outline.json"
    assert units["plan/offer"]["state"] == "done" and units["plan/offer"]["file"] == "plan/offer.json"
    done = [line for line in read_lines(run_dir / "ledger.jsonl") if line["event"] == "done"]
    assert {line["unit"] for line in done} == {"plan/outline", "plan/offer"}


def test_running_the_plan_twice_gives_the_same_files(tmp_path):
    count = outline_count(90)

    def build(folder):
        run_dir = H.make_run(folder, minutes=90)
        writer = H.FakeWriter(outline=H.outline_answer(count), offer=H.offer_answer())
        for name in ("plan/outline", "plan/offer"):
            result = H.run_unit(H.unit_named(name, run_dir), run_dir, writer)
            assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
        return [(run_dir / "plan" / name).read_bytes() for name in ("outline.json", "offer.json")]

    assert build(tmp_path / "a") == build(tmp_path / "b")


# Q11 and Q8: no model id, limit, price, operator path or client name in the runner code.

def test_plan_source_carries_no_model_id_limit_price_or_operator_path():
    source = (SCRIPTS / "runner/lanes/plan.py").read_text(encoding="utf-8")
    low = source.lower()
    for token in ("deepseek", "openrouter", "opus-chain", "nano-banana", "gpt-image", "happywan",
                  "sunburst", "flare", "2,500", "64,000", "standard_cap", "/volumes/", "/users/",
                  "trevor", "blackceo"):
        assert token not in low, token
    assert not re.search(r"\$\d", source)

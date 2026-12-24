"""U43: the lane contract. A lane written only from CONTRACT.md runs to `done`, and the page and the code agree."""
import ast
import dataclasses
import json
import re
import sys
import types
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import fake_lane  # noqa: E402
from runner import unit_api as api  # noqa: E402

PAGE = (SCRIPTS / "runner" / "CONTRACT.md").read_text(encoding="utf-8")
CODE = re.findall(r"```python\n(.*?)```", PAGE, re.S)
JSON = [json.loads(block) for block in re.findall(r"```json\n(.*?)```", PAGE, re.S)]
PROSE = re.sub(r"```.*?```", "", PAGE, flags=re.S)

# Every event of the spec, Part 2 section 6, in its order.
SPEC_EVENTS = ["ready", "submitting", "started", "submitted", "found_by_tag", "possible_double_pay", "resent", "done",
               "failed", "lost", "rung_up", "thinking_used_all_room", "width_changed", "computer_busy",
               "provider_slow_down", "decision_opened", "decision_answered", "picked_for_you", "reminder_sent",
               "runner_restarted", "skipped_done"]


def table(first_heading):
    """The rows of the one table on the page whose first column has this heading."""
    rows = PROSE.split(f"| {first_heading} |", 1)[1].split("\n\n", 1)[0].splitlines()[2:]
    return [[cell.strip() for cell in row.strip("|").split("|")] for row in rows]


def names(text):
    return re.findall(r"`([^`]+)`", text)


def line_starting(start):
    return next(line for line in PROSE.splitlines() if line.startswith(start))


class FakeWriter:
    def write(self, shared, own, pictures=()):
        return api.Answer(f"{shared} {own}")


def make_given(unit, run_dir, lines, **changes):
    fields = dict(unit=unit, run_dir=run_dir, inputs={}, writer=FakeWriter(), write_line=lines.append,
                  run_program=lambda argv: None, alive=lambda: None, overdue=lambda: False)
    return api.Given(**{**fields, **changes})


def run_lane(lane, run_dir, ready_made=()):
    """The smallest runner that keeps the page's promises: start what is ready, try again, end when all are done."""
    lines, files = [], {name: run_dir / file for name, file in ready_made}
    assert set(getattr(lane, "AFTER", ())) <= set(files)
    todo = {unit.name: unit for unit in lane.units(run_dir, api.LANES)}
    state = {name: "waiting" for name in todo}
    reason = dict.fromkeys(todo, "")
    for _ in range(10):
        for name, unit in todo.items():
            if state[name] == "done" or not set(unit.needs) <= set(files):
                continue
            state[name] = "started"
            given = make_given(unit, run_dir, lines, inputs={need: files[need] for need in unit.needs},
                               last_reason=reason[name])
            result = api.run_once(given)
            if isinstance(result, api.Done):
                state[name], files[name] = "done", run_dir / result.file
            else:
                state[name], reason[name] = "ready", result.reason
            lines.append({"lane": unit.lane, "unit": name,
                          "event": "done" if state[name] == "done" else "failed"})
    return state, lines


# U43-OWN

def test_a_ten_line_fake_lane_runs_to_done(tmp_path):
    state, lines = run_lane(fake_lane, tmp_path)
    assert state == {"powerpoint/deck": "done", "copy/slide-001": "done"}
    assert [(line["unit"], line["event"]) for line in lines] == [
        ("copy/slide-001", "failed"), ("copy/slide-001", "done"), ("powerpoint/deck", "done")]
    assert (tmp_path / "delivery/deck.pptx").read_text() == "You write one slide. the words were too short"
    assert fake_lane.units(tmp_path, api.LANES)[0].heavy == "powerpoint"


def test_the_fake_lane_is_ten_lines_and_uses_only_what_the_page_says():
    source = (HERE / "fake_lane.py").read_text(encoding="utf-8")
    assert len([line for line in source.splitlines() if line.strip()]) == 10
    tree = list(ast.walk(ast.parse(source)))
    used = {alias.name for node in tree if isinstance(node, ast.ImportFrom) for alias in node.names}
    used |= {node.attr for node in tree if isinstance(node, ast.Attribute)
             and isinstance(node.value, ast.Name) and node.value.id == "given"}
    used |= {word.arg for node in tree if isinstance(node, ast.Call) for word in node.keywords}
    assert {"Failed", "Unit", "save", "needs", "heavy"} <= used
    on_the_page = {re.split(r"\W", name)[0] for name in names(PROSE)} | set(re.findall(r"\w+", CODE[0]))
    assert used <= on_the_page


def test_the_lane_printed_on_the_page_runs_to_done(tmp_path):
    lane = types.ModuleType("page_lane")
    exec(CODE[0], lane.__dict__)
    (tmp_path / "plan").mkdir()
    (tmp_path / "plan/outline.json").write_text("the outline")
    state, _ = run_lane(lane, tmp_path, [("plan/outline", "plan/outline.json")])
    assert state == {"copy/slide-001": "done"}
    assert (tmp_path / "copy/slide-001.json").read_text() == "You write one slide. the outline"


# The page and the code say the same thing.

def test_the_page_lists_every_field_of_a_unit():
    fields = [(f.name, "yes" if f.default is dataclasses.MISSING else "no") for f in dataclasses.fields(api.Unit)]
    assert [(names(row[0])[0], row[1]) for row in table("Field")] == fields


def test_the_page_lists_everything_on_given():
    on_given = {f.name for f in dataclasses.fields(api.Given)} | {n for n in vars(api.Given)
                                                                 if callable(getattr(api.Given, n)) and n[0] != "_"}
    assert {names(row[0])[0].split("(")[0] for row in table("On `given`")} == on_given


def test_the_page_lists_every_field_of_failed():
    assert [names(row[0])[0] for row in table("Field of `Failed`")] == [f.name for f in dataclasses.fields(api.Failed)]


def test_the_page_lists_the_lanes_kinds_folders_and_states():
    assert tuple(names(line_starting("Lanes:").split(". ")[0])) == api.LANES
    kinds = table("Kind")
    assert tuple(names(row[0])[0] for row in kinds) == api.KINDS
    assert tuple(names(row[0])[0] for row in kinds if row[3] == "yes") == api.PAID_KINDS
    makes = next(row[2] for row in table("Field") if row[0] == "`makes`")
    assert tuple(names(makes)) == api.FOLDERS
    assert api.STATES == ("waiting", "ready", "started", "done", "asking")
    assert tuple(names(line_starting("A unit is always in one of five states:").split(". ")[0])) == api.STATES


def test_the_page_lists_every_event_of_the_spec_once():
    rows = {names(row[0])[0]: (tuple(names(row[2])), tuple(names(row[3]))) for row in table("Event")}
    assert rows == api.EVENTS
    runner = names(re.sub(r"\(.*?\)", "", line_starting("The runner and the decision module write the rest:")))
    assert sorted([*rows, *runner]) == sorted(SPEC_EVENTS)


def test_every_name_other_lanes_count_on_is_a_legal_unit_with_the_right_bar():
    rows, bars, lane = table("Unit"), {}, ""
    for unit_cell, lane_cell, file_cell, bar in rows:
        lane = names(lane_cell)[0] if names(lane_cell) else lane
        unit = api.Unit(names(unit_cell)[0], lane, "local", names(file_cell)[0], work=None)
        step = unit.name.split("/")[0]
        assert api.BARS.get(step, "") == bar
        if bar:
            bars[step] = bar
    assert list(bars.items()) == list(api.BARS.items())


def test_the_card_example_gives_the_bars_the_page_says():
    units = next(block for block in JSON if "units" in block)["units"]
    assert [f"{bar['label']} {bar['done']}/{bar['total']}" for bar in api.bars(units)] == ["Copy 2/2", "Pictures 1/2"]
    assert {unit["state"] for unit in units.values()} <= set(api.STATES)
    assert "`Copy 2/2` and `Pictures 1/2`" in PAGE


def test_the_ledger_line_on_the_page_is_what_send_writes(tmp_path):
    lines = []
    picture = api.Unit("picture/slide-014", "deck", "picture", "renders/slide-014.png", work=None)
    make_given(picture, tmp_path, lines).send("submitted", tag="9f2c", task_id="abc")
    assert {"t": "2026-12-22T21:15:04-05:00", **lines[0]} == JSON[0]


# Only the listed events, with their fields, and never a paid call that was not written down first.

PICTURE = api.Unit("picture/slide-001", "deck", "picture", "renders/slide-001.png", work=None)


@pytest.mark.parametrize("event, fields", [
    ("done", {}), ("failed", {}), ("rung_up", {}), ("blocked", {}),
    ("submitted", {"tag": "t"}), ("submitted", {"tag": "t", "task_id": ""}), ("submitting", {"tag": "t", "cost": 1})])
def test_send_refuses_what_the_page_does_not_allow(tmp_path, event, fields):
    lines = []
    with pytest.raises(ValueError):
        make_given(PICTURE, tmp_path, lines).send(event, **fields)
    assert lines == []


@pytest.mark.parametrize("kind", api.KINDS)
def test_only_a_paid_kind_may_start_paid_work(tmp_path, kind):
    lines, unit = [], dataclasses.replace(PICTURE, kind=kind)
    given = make_given(unit, tmp_path, lines)
    if kind in api.PAID_KINDS:
        given.send("submitting", tag="t")
        assert len(lines) == 1
    else:
        with pytest.raises(ValueError):
            given.send("submitting", tag="t")
        assert lines == []


class FakeKie:
    """Finishes a job once `looks` looks were made. Notes what the ledger held at each start."""

    def __init__(self, lines, looks=1, refuse=None):
        self.lines, self.looks, self.refuse, self.starts, self.asked = lines, looks, refuse, [], []

    def start(self, tag):
        assert self.lines[-1]["event"] == "submitting" and self.lines[-1]["tag"] == tag
        self.starts.append(tag)
        return types.SimpleNamespace(refused=bool(self.refuse), reason="the picture service is busy",
                                     slow_down=self.refuse, task_id=f"job-{len(self.starts)}")

    def look(self, task_id):
        self.asked.append(task_id)
        return b"picture" if len(self.asked) >= self.looks else None

    def wait(self):
        pass


def make_picture(tmp_path, looks=1, refuse=None, broken_ledger=False, **handed):
    lines = []
    kie = FakeKie(lines, looks, refuse)
    space = {"kie": kie}
    exec(CODE[1], space)
    if broken_ledger:
        def write_line(line):
            raise OSError("disk is full")
        handed["write_line"] = write_line
    result = api.run_once(make_given(dataclasses.replace(PICTURE, work=space["make_picture"]), tmp_path, lines,
                                     writer=None, **handed))
    return result, [line["event"] for line in lines], kie


def test_paid_example_writes_first_and_starts_once(tmp_path):
    result, events, kie = make_picture(tmp_path)
    assert result == api.Done("renders/slide-001.png")
    assert events == ["submitting", "submitted"] and len(kie.starts) == 1


def test_paid_example_asks_about_a_saved_job_and_never_starts_another(tmp_path):
    result, events, kie = make_picture(tmp_path, task_ids=("old-1", "old-2"), looks=2)
    assert isinstance(result, api.Done)
    assert events == [] and kie.starts == [] and kie.asked == ["old-1", "old-2"]


def test_paid_example_counts_a_start_nobody_answered(tmp_path):
    result, events, kie = make_picture(tmp_path, open_tag="lost-tag")
    assert isinstance(result, api.Done)
    assert events == ["possible_double_pay", "submitting", "submitted"] and len(kie.starts) == 1


def test_paid_example_starts_a_silent_job_once_more_and_asks_about_both(tmp_path):
    overdue = iter([True, False, False])
    result, events, kie = make_picture(tmp_path, looks=4, overdue=lambda: next(overdue))
    assert isinstance(result, api.Done)
    assert events == ["submitting", "submitted", "submitting", "resent"] and len(kie.starts) == 2
    assert kie.asked == ["job-1", "job-1", "job-2", "job-1"]


def test_paid_example_hands_back_a_refused_start_with_its_tag(tmp_path):
    result, events, kie = make_picture(tmp_path, refuse="kie")
    assert result == api.Failed("the picture service is busy", tag=kie.starts[0], hold="kie")
    assert events == ["submitting"]


def test_no_paid_call_when_the_ledger_cannot_be_written(tmp_path):
    result, _, kie = make_picture(tmp_path, broken_ledger=True)
    assert isinstance(result, api.Failed) and "disk is full" in result.detail
    assert kie.starts == []


# Every try ends in Done or Failed, and Done means the file is there.

def no_file(given):
    return api.Done(given.unit.makes)


def empty_file(given):
    return given.save("")


def other_file(given):
    given.save("x")
    return api.Done("renders/other.png")


def nothing(given):
    given.save("x")


def crash(given):
    raise KeyError("secret detail")


def old_script_exit(given):
    sys.exit(2)


def redo_a_stranger(given):
    return api.Failed("bad", redo="picture/slide-999")


@pytest.mark.parametrize("work", [no_file, empty_file, other_file, nothing, crash, old_script_exit, redo_a_stranger])
def test_a_bad_try_is_failed_with_a_plain_reason(tmp_path, work):
    result = api.run_once(make_given(dataclasses.replace(PICTURE, work=work), tmp_path, []))
    assert isinstance(result, api.Failed)
    assert result.reason == "something went wrong that I did not expect"
    assert "Traceback" in result.detail


def test_what_a_bad_try_cost_is_not_lost(tmp_path):
    unit = dataclasses.replace(PICTURE, work=lambda given: given.save("", credits=8, dollars=0.04))
    result = api.run_once(make_given(unit, tmp_path, []))
    assert (type(result), result.credits, result.dollars) == (api.Failed, 8, 0.04)


def test_a_check_may_send_back_the_unit_it_checked(tmp_path):
    back = api.Failed("a word is spelled wrong", redo="picture/slide-001")
    unit = api.Unit("picture_check/slide-001", "deck", "check", "checks/picture-slide-001.json", lambda given: back,
                    needs=("picture/slide-001",))
    assert api.run_once(make_given(unit, tmp_path, [])) is back


def test_unit_failed_means_the_same_as_failed(tmp_path):
    failed = api.Failed("the voice service is not answering", hold="fish")

    def work(given):
        raise api.UnitFailed(failed)
    assert api.run_once(make_given(dataclasses.replace(PICTURE, work=work), tmp_path, [])) is failed


def test_failed_needs_a_reason():
    with pytest.raises(ValueError):
        api.Failed("  ")


def test_a_try_the_runner_gave_up_on_cannot_replace_newer_work(tmp_path):
    make_given(PICTURE, tmp_path, []).save("new")

    def given_up():
        raise RuntimeError("this try is over")
    with pytest.raises(RuntimeError):
        make_given(PICTURE, tmp_path, [], alive=given_up).save("old")
    assert (tmp_path / "renders/slide-001.png").read_text() == "new"


def test_save_takes_a_finished_part_and_leaves_no_other_file(tmp_path):
    given = make_given(PICTURE, tmp_path, [])
    part = given.new_part()
    assert part != given.new_part() and part.suffix == ".png"
    part.write_bytes(b"made by a program")
    assert given.save(part, credits=8) == api.Done("renders/slide-001.png", credits=8)
    given.save("made again")
    assert [(f.name, f.read_text()) for f in (tmp_path / "renders").iterdir()] == [("slide-001.png", "made again")]


@pytest.mark.parametrize("change", [
    {"name": "Picture/slide-001"}, {"name": "picture"}, {"name": "picture/../x"}, {"lane": "pages"}, {"kind": "llm"},
    {"makes": "slide.png"}, {"makes": "/renders/slide.png"}, {"makes": "renders/../RUN.json"}, {"makes": "other/a.png"},
    {"needs": "plan/outline"}, {"needs": ("outline",)}])
def test_a_wrong_unit_is_refused_when_it_is_declared(change):
    with pytest.raises(ValueError):
        dataclasses.replace(PICTURE, **change)


def test_the_interface_parses_on_the_oldest_python_boxes_ship():
    ast.parse((SCRIPTS / "runner" / "unit_api.py").read_text(encoding="utf-8"), feature_version=(3, 9))

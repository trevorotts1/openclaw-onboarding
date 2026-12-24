"""U5-AT23: every rule is filed once, and a failed rule never stops a run (spec R23)."""
import importlib.util
import inspect
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
ROOT = next(p for p in HERE.parents if (p / "universal-sops").is_dir())
MANIFEST = json.loads((ROOT / "universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json").read_text())
STRUCTURE = json.loads((ROOT / "51-signature-presentation/structure/sp_structure.json").read_text())


def from_file(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rules = from_file("u5_runner_rules", HERE.parents[1] / "rules.py")
fake = from_file("u5_fake_deck", HERE / "u5_fake_deck.py")
TABLE = rules.load()
IDS = {group: [i for i, row in TABLE.items() if row["group"] == group] for group in rules.WORDS}

UNITS = [f"slide/{n}" for n in range(1, 6)]
BAD = UNITS[2]


def play(rule_id, fails=1):
    """A fake run of five slides. The third one fails one rule `fails` times. Returns what the run did."""
    made, decisions, held = Counter(), [], set()
    tries = 0
    while tries < fails:
        step = rules.next_step(TABLE, rule_id, BAD, tries)
        if step["step"] == "ask":
            decisions.append(step["decision"])
            held.update(step["decision"]["blocks"])
            break
        if step["step"] == "ladder":
            held.add(step["unit"])
            break
        made[step["step"], step["unit"]] += 1
        tries += 1
    return made, decisions, set(UNITS) - held


def test_every_manifest_rule_is_filed_exactly_once():
    wanted = [row["code"] for row in MANIFEST["autofails"]]
    filed = [row["id"] for row in json.loads(rules.RULES_FILE.read_text())["rules"]]
    assert len(filed) == len(wanted) > 0
    assert Counter(filed) == Counter(wanted) and set(Counter(filed).values()) == {1}


@pytest.mark.parametrize("rule_id", IDS["repair"])
def test_a_repair_rule_rewrites_only_the_piece_that_failed(rule_id):
    made, decisions, finished = play(rule_id)
    assert made == {("rewrite", BAD): 1}
    assert decisions == [] and finished == set(UNITS)
    assert rules.next_step(TABLE, rule_id, BAD)["problem"] == TABLE[rule_id]["problem"]


@pytest.mark.parametrize("rule_id", IDS["ask"])
def test_an_ask_rule_opens_one_decision_and_no_other_piece_waits(rule_id):
    made, decisions, finished = play(rule_id, fails=3)
    assert not made and len(decisions) == 1
    assert decisions[0]["unit"] == BAD and decisions[0]["blocks"] == [BAD]
    assert finished == set(UNITS) - {BAD}
    # The ids come from the closed list of 17 decisions in the screen inventory, Part 4.
    assert decisions[0]["id"] in {"unit_fix", "missing_tool", "credits_out", "key_refused", "connect_pages"}


@pytest.mark.parametrize("group,first", [("repair", "rewrite"), ("built-in", "rebuild")])
def test_a_piece_that_keeps_failing_gets_one_try_then_the_ladder(group, first):
    for rule_id in IDS[group]:
        made, decisions, finished = play(rule_id, fails=50)
        assert made == {(first, BAD): 1} and decisions == []
        assert finished == set(UNITS) - {BAD}


def test_a_rule_that_is_not_on_the_list_does_not_stop_the_run():
    made, decisions, finished = play("AF-NOT-ON-THE-LIST")
    assert made == {("rewrite", BAD): 1} and finished == set(UNITS)


@pytest.mark.parametrize("rows,why", [
    ([{"id": "A", "group": "built-in", "reason": "x"}] * 2, "twice"),
    ([{"group": "built-in", "reason": "x"}], "blank"),
    ([{"id": "A", "group": "park", "reason": "x"}], "group"),
    ([{"id": "A", "group": "built-in", "reason": " "}], "reason"),
    ([{"id": "A", "group": "repair", "reason": "x"}], "problem"),
    ([{"id": "A", "group": "ask", "reason": "x", "problem": "x", "to_do": "x"}], "decision"),
])
def test_a_broken_list_is_refused(tmp_path, rows, why):
    (tmp_path / "rules.json").write_text(json.dumps({"rules": rows}))
    with pytest.raises(ValueError, match=why):
        rules.load(tmp_path / "rules.json")


# --- built-in rules: the old check scripts are run on prompts that code put together ---

@pytest.fixture(scope="module")
def old():
    """The old check scripts, read only."""
    sys.path.insert(0, str(SCRIPTS))
    import build_deck
    import intelligence_engines_check
    import phase_verifiers
    limits = build_deck.KPE
    with pytest.MonkeyPatch.context() as patch:
        # The old lookup may ask the live price list for the prompt limit. A test never goes online.
        patch.setattr(limits, "_resolve", lambda model, fallback_max=None: {
            "ok": True, "max": limits.last_known(model), "source": "last known"})
        yield build_deck, intelligence_engines_check, phase_verifiers


# This old check reads the record of the interview, not a prompt. It also wants a quick or in-depth choice, which the
# new interview drops (open question N10), and a question file that U46 removes. So it is not run here.
READS_THE_INTERVIEW = "AF-INTAKE-BATCH"


def check(old, run):
    """(rule ids the old scripts report on this run folder, rule ids they were able to judge)."""
    build_deck, engines, verifiers = old
    found = []
    engines.check_prompts(run / "working", found)
    codes = {p["code"] for p in found + build_deck.check_prompt_qc_deterministic(run)["deficiencies"]}
    if codes & {"AF-P1", "AF-P2"}:
        codes.add("AF-PROMPT-FLOOR")  # the same length check under a third name
    lines = build_deck._canonical_prompt_dir_problems(run) + verifiers._verify_representation_casting(run)[1]
    codes |= {line.split(":")[0] for line in lines}
    judged = set(CONTROLS)
    for row in MANIFEST["autofails"]:
        test = getattr(build_deck, row["py_symbol"] or "", None)
        if row["code"] == READS_THE_INTERVIEW:
            continue
        if inspect.isfunction(test) and [*inspect.signature(test).parameters][:2] in (
                ["run_dir"], ["run_dir", "slides_path"]):
            judged.add(row["code"])
            if f"{row['code']}:" in test(run):
                codes.add(row["code"])
    return codes, judged


def without(*names):
    return {"parts": {name: lambda words: "" for name in names}}


# What code pastes or measures for each rule that reads a prompt, and how to break it.
CONTROLS = {
    "AF-P1": {"writer": lambda room: "scene"},
    "AF-P2": {"writer": lambda room: "scene " * room},
    "AF-PROMPT-FLOOR": {"writer": lambda room: "scene"},
    "AF-PROMPT-NAME": {"name": "slide-{}.txt"},
    "AF-FACE-PROMPT-MISSING": without("face"),
    "AF-LIGHT-PROMPT-MISSING": without("light"),
    "AF-HAIR-INAUTHENTIC": without("cast"),
    "AF-WORLD-SCALE": without("place"),
    "AF-INTELLIGENCE-ENGINES": without("light"),
    "AF-P13": without("avoid"),
    "AF-P14": without("lock"),
    "AF-P24": without("avoid_skin_hair"),
    "AF-P-DENSITY": without("style"),
    "AF-P-VERBATIM": without("words"),
    "AF-P-STRUCT": without("layout"),
    "AF-EXCELLENCE": without("avoid", "lock", "place"),
    "AF-HOOK": {"parts": {"words": lambda w: f"In the footer: {fake.quoted(w)}"}},
    "AF-HOOK-IMG-MISSING": without("words"),
    "AF-CASTING-MIX-PARITY": without("cast"),
}


def test_built_in_rules_do_not_fail_on_100_assembled_prompts(old, tmp_path):
    fake.assemble(tmp_path, old[0].length_budget(), STRUCTURE)
    assert len(list((tmp_path / "working/prompts").iterdir())) == 100
    codes, judged = check(old, tmp_path)
    print("judged by an old script:", len(judged & set(IDS["built-in"])), "of", len(IDS["built-in"]))
    print("no old script reads a run folder for:", *sorted(set(IDS["built-in"]) - judged))
    assert codes & set(IDS["built-in"]) == set()


@pytest.mark.parametrize("rule_id", CONTROLS)
def test_a_built_in_rule_fails_when_its_part_is_not_pasted(old, tmp_path, rule_id):
    assert TABLE[rule_id]["group"] == "built-in"
    fake.assemble(tmp_path, old[0].length_budget(), STRUCTURE, count=8, broken=CONTROLS[rule_id])
    assert rule_id in check(old, tmp_path)[0]


# --- the words a person reads (spec R48) ---

def grade(text):
    """Flesch-Kincaid grade with a rough syllable count. The real package is not in the offline kit."""
    words = re.findall(r"[a-z']+", text.lower())
    beats = sum(max(1, len(re.findall(r"[aeiouy]+", re.sub(r"(?<=[^l])e$", "", w)))) for w in words)
    return 0.39 * len(words) / len(re.findall(r"[.?!]", text)) + 11.8 * beats / len(words) - 15.59


NOT_FOR_PEOPLE = re.compile(r"AF-|[/\\_{}<>]|\.(py|json|md)\b|\d{3}|gpt|sunburst|nano|deepseek|claude", re.I)


def test_every_word_a_person_reads_is_plain():
    lines = [row[key] for row in [*TABLE.values(), rules.UNLISTED] for key in ("reason", "problem", "to_do") if key in row]
    for line in lines + [rules.BACK_ON_TRACK]:
        assert not NOT_FOR_PEOPLE.search(line), line
        assert line[-1] in ".?", line
    for rule_id in IDS["ask"]:
        ask = rules.next_step(TABLE, rule_id, BAD)["decision"]
        assert ask["question"].endswith(TABLE[rule_id]["to_do"])  # it never ends on the problem
        assert grade(f"{ask['question']} {ask['back_on_track']}") <= 5.9, ask["question"]
    for rule_id in IDS["repair"]:
        assert grade(f"{TABLE[rule_id]['problem']} {rules.BACK_ON_TRACK}") <= 5.9, rule_id

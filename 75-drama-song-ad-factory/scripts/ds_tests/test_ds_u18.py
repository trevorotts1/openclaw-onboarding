#!/usr/bin/env python3
"""U18: the answer command and help on a reply that does not fit.

Covers R-INT-7 and R-INT-8. Every check runs on a clean install: a fresh scratch
folder holding a copy of the skill taken from the branch under test, a scratch
home folder, and a fresh run folder. No old run folder, no timer, no network,
no key, no model call and no spend.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u18.py
"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
SKILLS = SKILL.parent
REGISTRY = SKILLS / "74-kie-live-adapter" / "references" / "kie-model-registry.json"

FACTORY = Path("scripts/core/intake_preflight/factory.py")
HELP_LINE = "I did not catch that. Tap one, or say recommended."
RECAP_HELP = "I did not catch that. Say yes to start, or send the number of a line to change it."
DONE = "Locked in. I am starting now."
RECAP_START = "Here is what you picked:"

#: Purpose 3 (a lesson) asks the typed, choice and no-recommended questions in
#: this order. The offer reply carries the web address, so OFFER LINK is skipped
#: the same way one merged reply skips it on a real chat.
WALK = [
    ("PURPOSE", "3"),
    ("OFFER", "Sweet Details Cookie-Decorating Class, https://example.com/class"),
    ("AUDIENCE", "Moms who want to start a small business from home."),
    ("CHARACTER", "Tasha, 34, a braider in a denim apron."),
    ("LENGTH", "recommended"),
    ("MUSIC STYLE", "recommended"),
    ("VIDEO STYLE", "recommended"),
    ("AGNES", "1"),                      # a choice with nothing recommended
    ("CHECKPOINTS", "recommended"),
    ("BUDGET", "$25"),
]
QUESTION_IDS = ["purpose", "offer", "audience", "character", "length",
                "music", "look", "agnes", "checkpoints", "spend"]


@pytest.fixture(scope="module")
def clean_install(tmp_path_factory):
    """The skill freshly copied from the branch under test, and nothing else."""
    root = tmp_path_factory.mktemp("u18-clean-install")
    skills = root / "skills"
    shutil.copytree(SKILL, skills / SKILL.name,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    reg = skills / "74-kie-live-adapter" / "references"
    reg.mkdir(parents=True)
    shutil.copy(REGISTRY, reg / "kie-model-registry.json")
    (skills / SKILL.name / "references" / "engine-settings.json").write_text(
        '{"engine_enabled": false}\n', encoding="utf-8")  # walk legacy purpose-flow card
    return skills / SKILL.name


def _call(skill, home, args, timeout=180):
    """One fresh factory.py process with a scratch home; never the real one."""
    env = dict(os.environ)
    env.update(HOME=str(home), TMPDIR=str(home), PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run(
        [sys.executable, str(skill / FACTORY)] + [str(x) for x in args],
        capture_output=True, text=True, timeout=timeout,
        cwd=str(skill.parent), env=env)


def _answer(skill, home, run, reply, message_id):
    """The one command under test: only --run-dir, --reply and --from."""
    return _call(skill, home,
                 ["answer", "--run-dir", run, "--reply", reply, "--from", message_id])


def _present(skill, home, run):
    """The chat shows the first question of a fresh run."""
    proc = _call(skill, home, ["card", "--step", "--run-dir", run, "--format", "text"])
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    return proc.stdout.strip()


def _state(run):
    return json.loads((Path(run) / "control" / "intake-session.json").read_text(encoding="utf-8"))


def _label(message):
    first = message.splitlines()[0]
    match = re.match(r"^Question \d+ of \d+ - (.+)$", first)
    return match.group(1).strip() if match else None


def reply_help_problems(first_ask, text, exit_code):
    """R-INT-8: what is wrong with the reply to a reply that did not fit ([] = pass).

    It must be a help text, never a repeat: exit code 2 (never 0), the help line,
    and every offered choice of the first ask."""
    options = [ln for ln in first_ask.splitlines() if re.match(r"^\d+\.\s", ln)]
    bad = []
    if exit_code != 2:
        bad.append("exit code %r, want 2 (never 0)" % (exit_code,))
    if not text or text.strip() == first_ask.strip():
        bad.append("the reply repeats the first ask")
    if HELP_LINE not in text:
        bad.append("the help line %r is missing" % HELP_LINE)
    if not options:
        bad.append("no offered choices were found to list")
    missing = [line for line in options if line not in text]
    if missing:
        bad.append("choices not listed: %s" % "; ".join(missing))
    return bad


# -- R-INT-7: answer every question with only --reply and --from -------------
def test_u18_a1_r_int_7_answer_all_questions_with_only_reply_and_from(clean_install, tmp_path):
    skill = clean_install
    home = tmp_path / "home"
    home.mkdir()
    run = tmp_path / "run"
    ask = _present(skill, home, run)
    assert _label(ask) == "PURPOSE"

    # the command has no hidden values: its own help names only these three
    help_out = _call(skill, home, ["answer", "--help"]).stdout
    for shown in ("--run-dir", "--reply", "--from"):
        assert shown in help_out, shown
    for hidden in ("--question-id", "--question-digest", "--reply-source",
                   "--answer-source-ref", "--seed-answers-file", "--format"):
        assert hidden not in help_out, hidden

    seen, sent_from, refused = [], [], []
    for n, (label, reply) in enumerate(WALK, 1):
        assert _label(ask) == label, (seen, ask.splitlines()[:2])
        msg_from = "u18-message-%02d" % n
        proc = _answer(skill, home, run, reply, msg_from)
        assert proc.returncode == 0, (label, proc.returncode, proc.stdout, proc.stderr)
        seen.append(label)
        sent_from.append(msg_from)
        ask = proc.stdout.strip()

    # every question answered: the recap is the next message
    assert seen == [label for label, _ in WALK]
    assert ask.startswith(RECAP_START), ask.splitlines()[:2]
    assert _state(run)["answered_count"] == len(WALK)

    # a reply that does not fit at the recap gets help, not the same recap
    refused_from = "u18-message-refused-1"
    bad = _answer(skill, home, run, "banana", refused_from)
    assert bad.returncode == 2, (bad.returncode, bad.stdout)
    assert bad.stdout.strip() != ask
    assert bad.stdout.startswith(RECAP_HELP), bad.stdout.splitlines()[:1]
    assert RECAP_START in bad.stdout
    assert _state(run)["done"] is False

    confirm_from = "u18-message-confirm"
    done = _answer(skill, home, run, "yes", confirm_from)
    assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
    assert done.stdout.strip() == DONE

    state = _state(run)
    assert state["done"] is True
    assert state["pending"]["id"] == "recap"
    assert state["confirmation"]["source_ref"] == confirm_from
    assert state["confirmation"]["raw_answer"] == "yes"
    # --from is the recorded provenance of every client answer, in order
    assert state["active_question_ids"] == QUESTION_IDS
    assert [state["answer_records"][qid]["source_ref"] for qid in QUESTION_IDS] == sent_from
    assert all(state["answer_records"][qid]["source"] == "client" for qid in QUESTION_IDS)
    # the confirmed run hands out its first governed stage
    method = json.loads((run / "control" / "method.json").read_text(encoding="utf-8"))
    assert method["purpose"] == "lesson"
    nxt = _call(skill, home, ["next", "--run-dir", run])
    assert nxt.returncode == 0, (nxt.returncode, nxt.stdout, nxt.stderr)
    assert json.loads(nxt.stdout)["reason_code"] == "next-stage"

    # planted checks, on fresh run folders: the command is not silently "fine"
    # before a question was shown, and does not work without --from.
    early = tmp_path / "early"
    first = _answer(skill, home, early, "3", "u18-early-1")
    assert first.returncode == 2, (first.returncode, first.stdout)
    assert _label(first.stdout.strip()) == "PURPOSE"
    assert _state(early)["answered_count"] == 0
    assert _state(early)["answer_records"] == {}
    no_from = tmp_path / "no-from"
    missing = _call(skill, home, ["answer", "--run-dir", no_from, "--reply", "3"])
    assert missing.returncode == 1
    assert not (no_from / "control" / "intake-session.json").exists()
    hidden_flag = _call(skill, home, ["answer", "--run-dir", no_from, "--reply", "3",
                                      "--from", "m1", "--question-digest", "d"])
    assert hidden_flag.returncode == 1
    assert not (no_from / "control" / "intake-session.json").exists()


# -- R-INT-8: a reply that does not fit gets help, not a repeat --------------
def test_u18_a2_r_int_8_reply_that_does_not_fit_gets_help_not_a_repeat(clean_install, tmp_path):
    skill = clean_install
    home = tmp_path / "home"
    home.mkdir()
    run = tmp_path / "run"
    first_ask = _present(skill, home, run)
    assert _label(first_ask) == "PURPOSE"          # a choice question: 4 options

    proc = _answer(skill, home, run, "banana", "u18-banana-1")
    help_text = proc.stdout.strip()
    assert reply_help_problems(first_ask, help_text, proc.returncode) == []
    assert proc.returncode == 2 and proc.returncode != 0
    assert help_text.startswith(HELP_LINE + "\n")
    # the four offered choices are listed, exactly as the first ask numbered them
    listed = [ln for ln in help_text.splitlines() if re.match(r"^\d+\.\s", ln)]
    asked_lines = [ln for ln in first_ask.splitlines() if re.match(r"^\d+\.\s", ln)]
    assert listed == asked_lines and len(listed) == 4
    # nothing was saved and no question was consumed
    state = _state(run)
    assert state["answered_count"] == 0
    assert state["answer_records"] == {}
    assert state["pending"]["id"] == "purpose"

    # planted negative controls: the check goes red on a repeat, on exit 0,
    # on the missing help line, and on a list with a choice left out
    assert reply_help_problems(first_ask, first_ask, proc.returncode)
    assert reply_help_problems(first_ask, help_text, 0)
    missing_line = "\n".join(listed)
    assert any("help line" in p for p in reply_help_problems(first_ask, missing_line, 2))
    assert any("not listed" in p for p in reply_help_problems(
        first_ask, HELP_LINE + "\n\n" + "\n".join(listed[:-1]), 2))

    # a reply that does fit is still saved with its --from, and moves on
    good = _answer(skill, home, run, "3", "u18-message-good-1")
    assert good.returncode == 0, (good.returncode, good.stdout, good.stderr)
    assert _label(good.stdout) == "OFFER"
    state = _state(run)
    assert state["answered_count"] == 1
    assert state["answer_records"]["purpose"]["source_ref"] == "u18-message-good-1"

    # the same help, not a repeat, on a later choice question (MUSIC STYLE)
    for reply, msg_from in (("Sweet Details Cookie-Decorating Class, https://example.com/class", "u18-m2"),
                            ("Moms who want to start a small business from home.", "u18-m3"),
                            ("Tasha, 34, a braider in a denim apron.", "u18-m4"),
                            ("recommended", "u18-m5")):
        step = _answer(skill, home, run, reply, msg_from)
        assert step.returncode == 0, (step.returncode, step.stdout, step.stderr)
        ask = step.stdout.strip()
    assert _label(ask) == "MUSIC STYLE"
    before = _state(run)["answered_count"]
    refused = _answer(skill, home, run, "banana", "u18-banana-2")
    assert reply_help_problems(ask, refused.stdout.strip(), refused.returncode) == []
    assert refused.returncode == 2
    assert _state(run)["answered_count"] == before
    assert "music" not in _state(run)["answer_records"]

    # a choice with no recommended answer never tells the client to say
    # "recommended": it says how to answer and lists the choices
    for reply, msg_from in (("recommended", "u18-m6"), ("recommended", "u18-m7")):
        step = _answer(skill, home, run, reply, msg_from)
        assert step.returncode == 0, (step.returncode, step.stdout, step.stderr)
        ask = step.stdout.strip()
    assert _label(ask) == "AGNES"
    plain = _answer(skill, home, run, "banana", "u18-banana-3")
    assert plain.returncode == 2
    assert plain.stdout.startswith("I did not catch that. Tap one.")
    assert "say recommended" not in plain.stdout
    listed = [ln for ln in plain.stdout.splitlines() if re.match(r"^\d+\.\s", ln)]
    asked_lines = [ln for ln in ask.splitlines() if re.match(r"^\d+\.\s", ln)]
    assert listed == asked_lines and len(listed) == 2
    assert plain.stdout.strip() != ask


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))

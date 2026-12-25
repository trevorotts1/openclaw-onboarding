"""U1a-AT39: with no run bound, the session-start hook is silent and writes one log line.

The hook runs from a throwaway copy of the skill, through the exact command hooks.json
registers. The other half of AT39 (one plugin copy per host) is U1b, in the 999 repository.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[8]
SKILL = REPO / "51-signature-presentation"
EVENT = json.dumps(
    {"session_id": "s1", "hook_event_name": "SessionStart", "cwd": "/", "source": "startup"}
)


@pytest.fixture()
def skill(tmp_path):
    root = tmp_path / "skill copy"
    for part in ("hooks", "scripts/hooks"):
        shutil.copytree(SKILL / part, root / part, ignore=shutil.ignore_patterns("__pycache__"))
    return root


def start_session(skill, stdin, env):
    registered = json.loads((skill / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    command = registered["SessionStart"][0]["hooks"][0]["command"]
    return subprocess.run(
        ["/bin/bash", "-c", command.replace("${CLAUDE_PLUGIN_ROOT}", str(skill))],
        input=stdin, env=env, cwd=skill.parent, capture_output=True, text=True, timeout=60,
    )


def log_rows(folder):
    return [
        json.loads(line)
        for log in folder.rglob("sp-session-start.jsonl")
        for line in log.read_text(encoding="utf-8").splitlines()
    ]


def shipped_files(skill):
    return {p for p in skill.rglob("*") if p.is_file() and "__pycache__" not in p.parts}


@pytest.mark.parametrize(
    "stdin, env, reason",
    [
        (EVENT, {}, "UNBOUND: no explicit"),
        (EVENT, {"PRESENTATION_COMPANY_ID": "acme"}, "UNBOUND: partial"),
        ("", {}, "STDIN_EMPTY"),
        ("{not json", {}, "STDIN_MALFORMED_JSON"),
        (EVENT.replace("SessionStart", "Stop"), {}, "WRONG_EVENT"),
    ],
    ids=["empty-environment", "half-bound", "no-input", "malformed-input", "wrong-event"],
)
def test_unbound_start_is_silent_and_logs_one_line(skill, stdin, env, reason):
    before = shipped_files(skill)
    for starts in (1, 2):
        done = start_session(skill, stdin, env)
        assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
        assert len(log_rows(skill)) == starts
    assert log_rows(skill)[-1]["reason"].startswith(reason)
    # The log must not make an installed skill look changed to git, the 999 digest or the sync.
    assert shipped_files(skill) == before


def test_unwritable_log_stays_silent(skill):
    (skill / "scripts" / "hooks" / "__pycache__").write_text("a file where the folder should be")
    done = start_session(skill, EVENT, {})
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


@pytest.mark.parametrize(
    "stdin, says, run_log_lines",
    [(EVENT, "acme/deck1", 1), ("{not json", "no readiness claimed", 0)],
    ids=["good-input", "malformed-input"],
)
def test_bound_run_still_speaks_and_logs_in_its_own_run_folder(
    skill, tmp_path, stdin, says, run_log_lines
):
    run, no_engine = tmp_path / "run", tmp_path / "no engine"
    run.mkdir()
    no_engine.mkdir()
    env = {
        "PRESENTATION_COMPANY_ID": "acme",
        "PRESENTATION_ID": "deck1",
        "PRESENTATION_RUN_DIR": str(run),
        "SCRIPTS_DIR": str(no_engine),
    }
    done = start_session(skill, stdin, env)
    assert done.returncode == 0
    assert says in json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"]
    assert len(log_rows(run)) == run_log_lines
    assert log_rows(skill) == []


def test_only_session_start_is_registered():
    hooks = json.loads((SKILL / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    assert list(hooks) == ["SessionStart"]
    assert len(hooks["SessionStart"]) == 1 and len(hooks["SessionStart"][0]["hooks"]) == 1


def test_this_repository_ships_one_plugin_file_for_the_skill():
    plugins = [
        p for p in REPO.rglob(".claude-plugin/plugin.json")
        if json.loads(p.read_text(encoding="utf-8")).get("name") == "signature-presentation"
    ]
    assert plugins == [SKILL / ".claude-plugin" / "plugin.json"]

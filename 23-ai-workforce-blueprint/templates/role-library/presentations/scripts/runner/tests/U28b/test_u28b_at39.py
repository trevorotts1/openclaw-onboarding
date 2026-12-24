"""U28b-AT39: the start-up hook is silent with an empty environment (exit 0, one new log line),
one skill folder per host carries the plugin file, and the skill text says so."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
REPO = HERE.parents[7]
SKILL = REPO / "51-signature-presentation"
EVENT = json.dumps(
    {"session_id": "s1", "hook_event_name": "SessionStart", "cwd": "/", "source": "startup"})


def _hook_copy(tmp_path):
    root = tmp_path / "skill copy"
    for part in ("hooks", "scripts/hooks"):
        shutil.copytree(SKILL / part, root / part, ignore=shutil.ignore_patterns("__pycache__"))
    return root


def _start_session(skill, stdin, env):
    registered = json.loads((skill / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    command = registered["SessionStart"][0]["hooks"][0]["command"]
    return subprocess.run(
        ["/bin/bash", "-c", command.replace("${CLAUDE_PLUGIN_ROOT}", str(skill))],
        input=stdin, env=env, cwd=skill.parent, capture_output=True, text=True, timeout=60)


def _log_rows(folder):
    return [json.loads(line)
            for log in Path(folder).rglob("sp-session-start.jsonl")
            for line in log.read_text(encoding="utf-8").splitlines()]


def test_at39_hook_with_empty_environment_prints_nothing_exits_0_and_logs_one_line(tmp_path):
    skill = _hook_copy(tmp_path)
    for starts in (1, 2):
        done = _start_session(skill, EVENT, {})
        assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
        assert len(_log_rows(skill)) == starts
        assert _log_rows(skill)[-1]["reason"].startswith("UNBOUND: no explicit")


def test_at39_only_session_start_is_registered_and_one_plugin_file_per_host_source():
    hooks = json.loads((SKILL / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    assert list(hooks) == ["SessionStart"]
    assert len(hooks["SessionStart"]) == 1 and len(hooks["SessionStart"][0]["hooks"]) == 1
    plugins = [p for p in REPO.rglob(".claude-plugin/plugin.json")
               if json.loads(p.read_text(encoding="utf-8")).get("name") == "signature-presentation"]
    assert plugins == [SKILL / ".claude-plugin" / "plugin.json"], \
        "the onboarding source ships one plugin file for this skill, in one skill folder"


def test_at39_root_skill_host_hooks_text_matches_the_one_registered_hook():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    section = text.split("## Host hooks", 1)[1].split("\n## ", 1)[0]
    flat = " ".join(section.split())
    assert "`hooks.json` registers **only SessionStart**" in flat
    assert "SessionStart / PreToolUse / PostToolUse / Stop" not in flat
    assert "silent when no run is bound" in flat and "prints nothing" in flat
    assert "One skill folder per host carries the plugin file" in flat
    assert "prints a line" not in flat and "four hooks" not in flat.lower()


def test_at39_claude_nine_adapter_uses_the_surviving_skill_folder_and_the_door_rules():
    text = (SKILL / "adapters" / "claude-nine" / "SKILL.md").read_text(encoding="utf-8")
    flat = " ".join(text.split())
    assert "skills/signature-presentation/bin/presentation" in flat
    assert "skills/51-signature-presentation" not in flat, "the link U1b removes is not sent to"
    assert "One skill folder per host carries the plugin file" in flat
    assert "Never use helper agents for bulk writing" in flat
    assert "question box" in flat and "AskUserQuestion" in flat
    assert "Your deck needs you. Tap to answer." in flat
    assert "Already answered: B." in flat

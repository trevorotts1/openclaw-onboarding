"""A deck the older slide maker started, on a box where that slide maker is gone.

It can only be started again. The canonical entry, the poller, the interview bridge, the board and
the chat reply all say so in engine_switch's one sentence, with a result a watcher can see, and
leave the deck as it was. No provider, no network.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest

from test_xmt001_old_engine_removed import BRIDGE, SCRIPTS, _poll, box  # noqa: F401 -- box is a fixture
from test_xmt001_switch_new_starts import ENTRY, _fake_scripts, _run_dir, _run_entry

sys.path.insert(0, str(SCRIPTS))
import cc_board  # noqa: E402
import conversation_layer  # noqa: E402
from runner import engine_switch  # noqa: E402

WORDS = engine_switch.OLD_DECK_WORDS


def _files(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _old_deck(run, terminal="BLOCKED", phase="P-STYLE-PICK"):
    (run / "RUN.json").unlink(missing_ok=True)
    (run / "state.json").write_text(json.dumps(
        {"job_id": "pj_old", "terminal": terminal, "blocked": {"phase": phase, "reason": "x"}}))
    return run


def test_the_sentence_says_what_happened_and_what_to_do(tmp_path):
    assert WORDS == ("This deck was started by the older slide maker, which is no longer installed, "
                     "so it must be started again as a new deck.")
    old, new, both = (tmp_path / n for n in ("old", "new", "both"))
    for folder in (old, new, both):
        folder.mkdir()
    for folder in (old, both):
        (folder / "state.json").write_text("{}")
    (both / "RUN.json").write_text("{}")
    assert [engine_switch.old_deck_words(f) for f in (old, new, both)] == [WORDS, "", ""]


@pytest.mark.parametrize("extra", [[], ["--resume"], ["--plan"]], ids=["start", "resume", "plan"])
def test_canonical_entry_says_it_and_changes_nothing(tmp_path, extra):
    scripts, run = _fake_scripts(tmp_path), _run_dir(tmp_path, old_started=True)
    (scripts / "presentation_job.py").unlink()
    before = _files(run)
    env = {**os.environ, "PRESENTATION_ENGINE": "new", "QC_SKIP_PRESENTATION_DEPS": "1",
           "OPENCLAW_WORKSPACE": str(tmp_path / "none")}
    done = subprocess.run(["bash", str(ENTRY), "--run-dir", str(run), "--scripts-dir", str(scripts), *extra],
                          env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 9, done.stdout + done.stderr
    assert WORDS in done.stderr and "Nothing was changed and nothing was spent" in done.stderr
    assert _files(run) == before


def test_canonical_entry_starts_a_run_the_new_maker_already_has(tmp_path):
    scripts, run = _fake_scripts(tmp_path), _run_dir(tmp_path, old_started=True)
    (scripts / "presentation_job.py").unlink()
    (run / "RUN.json").write_text("{}")
    done = _run_entry(run, scripts, "new")
    assert done.returncode == 0, done.stdout + done.stderr
    assert (run / "new-runner-note.json").is_file()


@pytest.mark.parametrize("terminal", ["BLOCKED", ""], ids=["parked", "crashed"])
def test_poller_says_it_ends_with_9_and_still_starts_the_other_run(tmp_path, box, terminal):  # noqa: F811
    scripts, run = box
    old = shutil.copytree(run, run.parent / "pres-old")
    before = _files(_old_deck(old, terminal))
    code, log = _poll(tmp_path, scripts, run, "new")
    assert code == 9, log
    assert f"NOT RESUMED: {old}: {WORDS} Nothing was changed and nothing was spent." in log, log
    assert "scan complete: 1 launched, 1 refused" in log, log
    assert (run / "new-runner-note.json").is_file(), log
    assert _files(old) == before
    event = json.loads((run.parent / "telemetry" / "events.jsonl").read_text().splitlines()[-1])
    assert (event["refused"], event["new_launches"], event["run_dirs_seen"]) == (1, 1, 2)


def test_poller_leaves_a_finished_older_deck_alone(tmp_path, box):  # noqa: F811
    scripts, run = box
    _old_deck(run, "DONE")
    code, log = _poll(tmp_path, scripts, run, "new")
    assert code == 0 and WORDS not in log, log


def test_poller_starts_a_run_the_new_maker_already_has(tmp_path, box):  # noqa: F811
    scripts, run = box
    (run / "state.json").write_text(json.dumps({"job_id": "pj_old", "terminal": "BLOCKED"}))
    code, log = _poll(tmp_path, scripts, run, "new")
    assert code == 0 and "scan complete: 1 launched, 0 refused" in log, log


BRIDGE_DRIVE = """import json, pathlib, sys
sys.path[:0] = [sys.argv[1]]
import intake_bridge as ib
run, told = pathlib.Path(sys.argv[2]), []
def never(*a, **k): raise AssertionError("a record or a board card was made")
ib._record_run_dir_files = ib._ensure_board_card = never
ib._make_notifier = lambda: (lambda *a, **k: told.append(a))
policy = {"claim_ttl_s": 120.0, "backoff_base_s": 1, "backoff_cap_s": 1, "max_attempts": 9, "notify_thresholds": []}
intake = {"presentation_type": "from_scratch", "requester_chat_id": "1"}
first = ib._drive_submission(run, intake, "s1", policy, False)
again = ib._drive_submission(run, intake, "s1", policy, False)
doc = ib._ll.load(run, "s1")
direct = ib._dispatch_launch(run, intake, "s1", dict(doc), policy, False)
print("ANSWER " + json.dumps([first, again, direct, len(told), doc], default=str))
"""


def test_bridge_blocks_it_once_and_never_tries_again(tmp_path, box):  # noqa: F811
    scripts, run = box
    _old_deck(run)
    before = _files(run)
    env = {"HOME": str(tmp_path / "home"), "PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1",
           "PRESENTATIONS_SCRIPTS": str(scripts), "PRESENTATION_ENGINE": "new"}
    done = subprocess.run([sys.executable, "-c", BRIDGE_DRIVE, str(BRIDGE), str(run)], env=env,
                          cwd=tmp_path, capture_output=True, text=True, timeout=120)
    answer = [l for l in done.stdout.splitlines() if l.startswith("ANSWER ")]
    assert answer, done.stdout + done.stderr
    first, again, direct, told, doc = json.loads(answer[0][7:])
    assert (first["_rc"], first["verdict"], first["detail"]) == (8, "blocked", WORDS)
    assert (again["_rc"], again["verdict"]) == (8, "blocked")
    assert direct == ["refused_permanent", WORDS]
    assert doc["state"] == "blocked_actionable" and WORDS in doc["blocked"]["reason"]
    assert not doc.get("next_retry_at") and told
    after = _files(run)
    assert {k: after.get(k) for k in before} == before


@pytest.mark.parametrize("terminal", ["BLOCKED", ""], ids=["parked", "crashed"])
def test_board_says_it_in_the_log_and_on_the_card(tmp_path, monkeypatch, capsys, terminal):
    run, sent = _old_deck(tmp_path, terminal), []

    def request(method, url, payload, cfg):
        sent.append((url, payload))
        return 201, {"task_id": "task-1"}

    monkeypatch.setattr(cc_board, "_request", request)
    env = {"COMMAND_CENTER_URL": "https://board.example.test", "MC_API_TOKEN": "t"}
    before = (run / "state.json").read_bytes()
    assert cc_board.ingest_deck_task(run, "deck-1", "My deck", "words", env=env) == "task-1"
    assert WORDS in capsys.readouterr().err
    assert [p["message"] for u, p in sent if u.endswith("/activities")] == [f"[NOT STARTED] {WORDS}"]
    assert (run / "state.json").read_bytes() == before


@pytest.mark.parametrize("terminal", ["DONE", "ABANDONED"])
def test_board_is_quiet_about_a_finished_older_deck(tmp_path, capsys, terminal):
    assert cc_board._dispatch_engine_if_idle(_old_deck(tmp_path, terminal)) is None
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("kind, value", [("style_pick", "B"), ("resource_plan", "$100/month")])
def test_chat_reply_is_refused_and_nothing_is_picked(tmp_path, kind, value):
    (tmp_path / "run").mkdir()
    run = _old_deck(tmp_path / "run")
    before = _files(run)
    done = subprocess.run([sys.executable, str(SCRIPTS / "conversation_layer.py"), "reply", "--run-dir", str(run),
                           "--message-id", "m-1", "--kind", kind, "--value", value],
                          env={**os.environ, "HOME": str(tmp_path / "home")}, capture_output=True, text=True, timeout=60)
    assert done.returncode == 3, done.stdout + done.stderr
    result = json.loads(done.stdout)
    assert result["status"] == "refused" and result["record"]["detail"] == WORDS
    assert result["record"]["reply_text"] == value and result["record"]["resume_signal"] is None
    receipt = json.loads((run / "conversation-receipt.json").read_text())["records"][-1]
    assert (receipt["outcome"], receipt["detail"]) == ("refused", WORDS)
    assert not (run / "working" / "copy" / "style_preview_choice.json").exists()
    assert {k: _files(run).get(k) for k in before} == before


def test_chat_never_says_routed_when_the_restart_failed(tmp_path):
    run = _old_deck(tmp_path)
    samples = run / "working" / "style-preview"
    samples.mkdir(parents=True)
    (samples / "style_samples_manifest.json").write_text(json.dumps({"variants": ["A", "B", "C"]}))
    result = conversation_layer.route_reply(run, message_id="m-1", kind="style_pick", value="B",
                                            resume_dispatch=lambda _run: {"returncode": 1})
    assert result["status"] == "refused" and "did not start again (exit 1)" in result["record"]["detail"]

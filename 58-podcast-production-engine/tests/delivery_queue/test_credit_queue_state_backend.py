"""Tests for the credit-out queue's podcast_state.py backend contract.

The state writer accepts only its own subcommands and options. These tests run
a fake state command that records its argv, so no real job database is written.
"""

from __future__ import annotations

import json
import os
import shlex
import sqlite3
import sys
from pathlib import Path

import pytest

import credit_queue as cq


def _fake_state(tmp_path, body):
    script = tmp_path / "fake_state.py"
    script.write_text(
        "import json, os, sys\n" + body + "\n", encoding="utf-8")
    return [sys.executable, str(script)]


def _reading_fake(tmp_path):
    log = tmp_path / "argv.jsonl"
    state = _fake_state(tmp_path, (
        "argv = sys.argv[1:]\n"
        "entry = {'argv': argv}\n"
        "if '--partial-state-file' in argv:\n"
        "    path = argv[argv.index('--partial-state-file') + 1]\n"
        "    entry['partial'] = open(path, encoding='utf-8').read()\n"
        "    entry['exists_after_call'] = os.path.exists(path)\n"
        "open(os.environ['ARGV_LOG'], 'a', encoding='utf-8').write(json.dumps(entry) + '\\n')\n"
        "print(json.dumps({'job_id': 'job1', 'held': True}))\n"
    ))
    return state, log


def test_hold_uses_only_options_the_state_writer_accepts(tmp_path, monkeypatch):
    state, log = _reading_fake(tmp_path)
    monkeypatch.setenv("ARGV_LOG", str(log))
    backend = cq.PodcastStateBackend(state)
    backend.hold("job1", "client1", "fish_audio", "producing_audio",
                 "2027-01-01T00:00:00+00:00", {"contact_id": "c"},
                 {"draft": "partial"})
    entry = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    argv = entry["argv"]
    assert argv[0] == "hold"
    assert argv[argv.index("--job-id") + 1] == "job1"
    assert argv[argv.index("--service") + 1] == "fish_audio"
    assert "--resume-stage" not in argv
    assert "--payload-stdin" not in argv
    assert "--reason" not in argv
    assert "--partial-state-file" in argv
    partial = json.loads(entry["partial"])
    assert partial["payload_json"] == {"contact_id": "c"}
    assert partial["partial_state_json"] == {"draft": "partial"}
    # the partial-state temp file is removed after the writer returns.
    assert not Path(argv[argv.index("--partial-state-file") + 1]).exists()


def test_hold_without_state_sends_no_partial_state_option(tmp_path, monkeypatch):
    state, log = _reading_fake(tmp_path)
    monkeypatch.setenv("ARGV_LOG", str(log))
    cq.PodcastStateBackend(state).hold(
        "job1", "client1", "kie_ai", "generating_art",
        "2027-01-01T00:00:00+00:00", None, None)
    argv = json.loads(log.read_text(encoding="utf-8").splitlines()[0])["argv"]
    assert "--partial-state-file" not in argv


def test_a_refused_hold_is_reported(tmp_path, capsys):
    state = _fake_state(tmp_path, (
        "sys.stderr.write('illegal transition: job is not in a holdable state\\n')\n"
        "sys.exit(3)\n"
    ))
    rc = cq.main([
        "--state-cmd", " ".join(shlex.quote(part) for part in state),
        "hold", "--job-id", "job1", "--client-id", "client1",
        "--service", "fish_audio", "--resume-stage", "writing", "--json",
    ])
    err = capsys.readouterr().err
    assert rc == 1
    assert "refused rc=3" in err and "not in a holdable state" in err


def test_hold_refusal_raises_with_the_writer_message(tmp_path):
    state = _fake_state(tmp_path, (
        "sys.stderr.write('error: hold needs --service\\n')\n"
        "sys.exit(2)\n"
    ))
    backend = cq.PodcastStateBackend(state)
    with pytest.raises(RuntimeError) as excinfo:
        backend.hold("job1", "client1", "fish_audio", "writing",
                     "2027-01-01T00:00:00+00:00", None, None)
    assert "refused rc=2" in str(excinfo.value)


def test_age_out_uses_the_writer_sweep_without_a_job_id(tmp_path, monkeypatch):
    state, log = _reading_fake(tmp_path)
    monkeypatch.setenv("ARGV_LOG", str(log))
    cq.PodcastStateBackend(state).age_out("job1")
    argv = json.loads(log.read_text(encoding="utf-8").splitlines()[0])["argv"]
    assert argv == ["sweep-aged-out"]


def test_list_held_reads_the_job_database_read_only(tmp_path, monkeypatch):
    db = tmp_path / "engine.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(
        "CREATE TABLE podcast_jobs (job_id TEXT, client_id TEXT, status TEXT, "
        "queue_state TEXT, queued_service TEXT, queued_at TEXT, resume_stage TEXT);"
        "INSERT INTO podcast_jobs VALUES ('h1','c1','queued_credit_out','held',"
        "'fish_audio','2027-01-01T00:00:00+00:00','producing_audio');"
        "INSERT INTO podcast_jobs VALUES ('h2','c2','queued_credit_out','held',"
        "'kie_ai','2027-01-02T00:00:00+00:00','generating_art');"
        "INSERT INTO podcast_jobs VALUES ('r1','c1','writing','none',NULL,NULL,NULL);"
    )
    conn.commit()
    conn.close()
    monkeypatch.setenv("PODCAST_DB_PATH", str(db))
    backend = cq.PodcastStateBackend([sys.executable, "podcast_state.py"])
    held = backend.list_held(client_id="c1")
    assert [job.job_id for job in held] == ["h1"]
    assert held[0].queued_service == "fish_audio"
    assert len(backend.list_held()) == 2


def test_default_state_command_points_at_the_sibling_writer():
    import argparse
    args = argparse.Namespace(backend="state", state_cmd="")
    backend = cq._build_backend(args)
    assert Path(backend.state_cmd[-1]).name == "podcast_state.py"
    assert Path(backend.state_cmd[-1]).is_file()

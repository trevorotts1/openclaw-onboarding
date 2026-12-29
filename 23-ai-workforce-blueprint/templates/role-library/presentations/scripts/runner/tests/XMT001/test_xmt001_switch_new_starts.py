"""U42 follow-up: the old starters that start a NEW run follow the box switch.

With PRESENTATION_ENGINE=new, a new run started from the canonical entry door starts the new
builder (runner.runner), and an old-started run (state.json) still finishes on the old engine.
With the switch off, the door does exactly what it did before. The new builder runs a stand-in
runner that leaves a note; the old engine leaves its own note. No provider, no network.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
ENTRY = SCRIPTS / "presentation-canonical-entry.sh"

SYNC_OK = json.dumps({
    "in_sync": True, "manifest_version": 39, "drift": [],
    "drift_summary": {"total": 0, "render_path": 0, "library_only": 0},
})

OLD_ENGINE = """import json, pathlib, sys
run = pathlib.Path(sys.argv[sys.argv.index("--run-dir") + 1])
run.mkdir(parents=True, exist_ok=True)
(run / "old-engine-note.json").write_text(json.dumps(sys.argv[1:]))
"""

NEW_RUNNER = """import json, os, pathlib, sys
run = pathlib.Path(sys.argv[sys.argv.index("--run-dir") + 1])
(run / "new-runner-note.json").write_text(json.dumps(
    {"arguments": sys.argv[1:], "folder": os.getcwd()}))
"""


def _fake_scripts(tmp_path: Path) -> Path:
    d = tmp_path / "fake-scripts"
    d.mkdir()
    (d / "build_deck.py").write_text("# stub build_deck\n")
    (d / "ghl_media.py").write_text(
        "def upload_media(*a, **k): pass\n"
        "def list_media(*a, **k): return {'data': []}\n"
        "def create_media_folder(*a, **k): pass\n"
    )
    (d / "_payload.json").write_text(SYNC_OK)
    (d / "sync_check.py").write_text(
        "import json, sys\n"
        "_P = json.load(open(%r))\n"
        "print(json.dumps(_P))\n"
        "sys.exit(0 if _P['in_sync'] else 4)\n" % str(d / "_payload.json")
    )
    (d / "run_signature_deck.py").write_text("import sys\nsys.exit(0)\n")
    (d / "presentation_job.py").write_text(OLD_ENGINE)
    (d / "presentation_job").mkdir()
    (d / "presentation_job" / "__init__.py").write_text("")
    (d / "presentation_job" / "resolve_intake.py").write_text(
        "import json, sys\n"
        "a = sys.argv[1:]\n"
        "out = a[a.index('--out') + 1]\n"
        "json.dump({'presentation_type': 'from_scratch'}, open(out, 'w'))\n"
        "print('resolved intake')\n"
        "sys.exit(0)\n"
    )
    (d / "runner").mkdir()
    shutil.copy(SCRIPTS / "runner" / "engine_switch.py", d / "runner")
    (d / "runner" / "runner.py").write_text(NEW_RUNNER)
    return d


def _run_dir(tmp_path: Path, *, old_started: bool = False) -> Path:
    run = tmp_path / "run"
    ckpt = run / "working" / "checkpoints"
    ckpt.mkdir(parents=True)
    (run / "working" / "copy").mkdir(parents=True)
    (run / "working" / "copy" / "intake.json").write_text(
        json.dumps({"client_name": "Test", "requester_chat_id": "123", "presentation_type": "from_scratch"}),
        encoding="utf-8")
    (run / "working" / "interview").mkdir(parents=True)
    (run / "working" / "interview" / "intake_ledger.json").write_text(json.dumps({
        "status": "complete", "complete": True, "turns": 6,
        "entries": {
            "presentation_type": {"validated": True, "answer": "from_scratch"},
            "representation_mix": {"validated": True, "answer": "no people at all"},
            "grounded_content": {"validated": True, "answer": "the Momentum Method"},
        },
    }))
    (run / "working" / "interview" / "intake_transcript.json").write_text(json.dumps({
        "format": "sp-intake-transcript-v1",
        "driver_signature": "fixture-signed",
        "qid_sequence": ["q1", "q2"],
        "turns": [{"q": "What topic?", "a": "A long enough answer " * 40}] * 10,
    }))
    if old_started:
        (run / "state.json").write_text(json.dumps({"job_id": "pj_old", "terminal": ""}))
    return run


def _run_entry(run: Path, scripts: Path, setting):
    env = dict(os.environ)
    env["QC_SKIP_PRESENTATION_DEPS"] = "1"
    env["PRESENTATION_ALLOW_DEGRADED_VERIFIERS"] = "1"
    env["OPENCLAW_WORKSPACE"] = str(run.parent / "no-such-workspace")
    env.pop("PRESENTATION_ENGINE", None)
    if setting is not None:
        env["PRESENTATION_ENGINE"] = setting
    return subprocess.run(
        ["bash", str(ENTRY), "--run-dir", str(run), "--scripts-dir", str(scripts)],
        env=env, capture_output=True, text=True, timeout=120)


def test_switch_new_starts_the_new_builder_for_a_new_run(tmp_path):
    scripts = _fake_scripts(tmp_path)
    run = _run_dir(tmp_path)
    r = _run_entry(run, scripts, "new")
    assert r.returncode == 0, f"rc={r.returncode}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}"
    note = run / "new-runner-note.json"
    assert note.is_file(), "the new builder (runner.runner) was not started"
    started = json.loads(note.read_text())
    assert started["arguments"] == ["--run-dir", str(run)], started
    assert Path(started["folder"]).resolve() == scripts.resolve()
    assert not (run / "old-engine-note.json").exists(), "the old engine ran on a new switch"


def test_switch_old_starts_the_old_engine_as_before(tmp_path):
    scripts = _fake_scripts(tmp_path)
    run = _run_dir(tmp_path)
    r = _run_entry(run, scripts, "old")
    assert r.returncode == 0, f"rc={r.returncode}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}"
    assert (run / "old-engine-note.json").is_file(), "the old engine did not run with the switch set to old"
    assert not (run / "new-runner-note.json").exists(), "the new builder ran with the switch set to old"


def test_switch_new_leaves_an_old_started_run_on_the_old_engine(tmp_path):
    scripts = _fake_scripts(tmp_path)
    run = _run_dir(tmp_path, old_started=True)
    r = _run_entry(run, scripts, "new")
    assert r.returncode == 0, f"rc={r.returncode}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}"
    assert (run / "old-engine-note.json").is_file(), "an old-started run must finish on the old engine"
    assert not (run / "new-runner-note.json").exists()

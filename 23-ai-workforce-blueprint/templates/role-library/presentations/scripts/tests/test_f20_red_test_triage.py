"""F20 regression pins -- the two PRODUCTION defects the 48-red-test triage found.

Both were invisible because the failure was swallowed:

  1. `presentation_job/workingset.py::measure_workingset` called `_read_bytes(path)`
     -- a name that exists nowhere in the module or its imports. It is reached
     ONLY on the phase-completion branch (`hash_on_completion=True`), and
     `Engine._checkpoint` wraps the whole working-set call in a bare
     `except Exception: pass`. So every phase-completion checkpoint raised
     NameError, silently, on every run: FIX-20's compaction guarantee was dead
     and a finished phase reloaded as "running". The same rewrite also built an
     `entry` dict per file and appended none of them, so the record's documented
     "files" list shipped permanently empty.

  2. `presentation_job/supervisor.py::supervise` called `_restart(...)` with no
     `apply` guard. Its own docstring promises "Report-only unless `apply` is
     True" and "with `apply=False` this pass writes NOTHING to the scanned tree",
     and its summary line counts `reported_only` withheld -- a counter that was
     initialised and never incremented. A dry run spawned `--resume` engines and
     wrote restart logs into the scanned tree.

Every test here carries its own known-good control, so a version of the code that
simply does nothing cannot make them pass.
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from presentation_job import workingset  # noqa: E402


# ===========================================================================
# 1. workingset.measure_workingset -- the completion branch
# ===========================================================================

BODY = "hello working set"

# A phase whose working set is declared in the shipped table, so these tests
# measure the real code path rather than an invented one.
_MEASURED_PHASE = "P0A-INTAKE"          # -> working/copy/intake.json, working/interview/*.json


def _one_file_run(tmp_path: Path, body: str = BODY) -> Path:
    rd = tmp_path / "run"
    (rd / "working" / "copy").mkdir(parents=True)
    (rd / "working" / "copy" / "intake.json").write_text(body)
    return rd


def test_completion_measurement_reads_bytes_instead_of_raising(tmp_path):
    """`hash_on_completion=True` must MEASURE the file, not raise NameError.

    Control: the stat-only branch (`hash_on_completion=False`) on the same run
    dir, which never took the broken path -- if the control were also empty the
    fixture, not the code, would be at fault.
    """
    rd = _one_file_run(tmp_path)

    control = workingset.measure_workingset(
        rd, _MEASURED_PHASE, hash_on_completion=False)
    assert control["total_bytes"] == len(BODY), control

    measured = workingset.measure_workingset(
        rd, _MEASURED_PHASE, hash_on_completion=True)
    assert measured["total_bytes"] == len(BODY), measured
    # `chars` is populated ONLY by the completion read -- it stays None on the
    # stat-only path, so this is the assertion the missing helper broke.
    assert measured["files"], "the completion measurement recorded no files"
    assert measured["files"][0]["chars"] == len(BODY), measured
    assert measured["total_chars"] == len(BODY), measured


def test_measurement_records_every_file_it_counted(tmp_path):
    """The documented "files" list must actually carry one row per file.

    Control: total_bytes proves all three files WERE walked, so an empty
    `files` list is a reporting loss, never an empty run dir.
    """
    rd = tmp_path / "run"
    (rd / "working" / "interview").mkdir(parents=True)
    (rd / "working" / "copy").mkdir(parents=True)
    (rd / "working" / "copy" / "intake.json").write_text("z" * 10)
    for i in (1, 2):
        (rd / "working" / "interview" / f"turn-{i}.json").write_text("z" * 10)

    m = workingset.measure_workingset(rd, _MEASURED_PHASE, hash_on_completion=True)

    assert m["total_bytes"] == 30, m          # control: all three were walked
    assert len(m["files"]) == 3, m["files"]   # the pin
    assert sorted(f["path"] for f in m["files"]) == [
        "working/copy/intake.json",
        "working/interview/turn-1.json",
        "working/interview/turn-2.json",
    ]

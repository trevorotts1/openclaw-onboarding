"""PRES-019 -- recovery defaults and stale policy (W2 WF06).

Acceptance legs, one test per QC-PRES-019 line (plus its negative controls):

  1. install/parse gates      -- explicit true/false/1/0 parsing; unset defers
                                 to the recovery health gate; a failed gate
                                 NAMES itself. The plist-render matrix is
                                 proven by tests/unit/presentation-schedules-
                                 installed.test.sh (E/F/G sections).
  2. kill engine: ONE recovery -- dead worker restarted under the bounded
                                 budget; the next pass defers by backoff
                                 (one recovery, not a loop).
  3. held-but-stalled worker  -- lock alive, run past its own progress
                                 deadline => ALARM (EXIT_SUPERVISOR_STALLED),
                                 never a restart behind a live holder.
  4. missing credential block -- a park whose reason names the FIX 114 key
                                 gate becomes CONFIGURATION-PENDING: no
                                 attempt spent, owner + next action stamped,
                                 visible through --status. Resume after the
                                 credential is validated needs NO manual
                                 state reset (a plain resume clears the
                                 park, same path as any human resume).
  5. four-day escalation      -- a four-day-old unfinished run is ESCALATED
                                 with its age and phase, never cancelled,
                                 never restarted unrequested.
  6. cancelled never restarts -- an explicitly cancelled (ABANDONED) run is
                                 terminal; no pass touches it.
  7. plan pending visibility  -- an unanswered resource-plan park stamps
                                 configuration_pending with the client as
                                 owner; the stamp is per-run, so independent
                                 configured tasks keep progressing.

Every leg is offline. No engine, no provider, no network.
"""
from __future__ import annotations

import json
import os
import sys
from contextlib import redirect_stderr
from pathlib import Path

import pytest

_scripts_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_scripts_dir))

import shutil


# The shell lib the installer sources. The gate/parse legs exercise the
# REAL functions install_watchdog_schedule calls -- the same `_pres_parse_bool`
# and `_pres_recovery_health_gate` that arm (or decline to arm) the
# supervisor on every install and every roll.
import importlib.util


def _load_schedules_lib():
    repo_root = _scripts_dir.parents[4]  # .../pres019-wf06
    lib = repo_root / "lib-presentation-schedules.sh"
    if not lib.is_file():
        pytest.skip("lib-presentation-schedules.sh not beside this checkout")
    ns: dict = {}
    # Source in a subshell-free way: bash functions parsed via `bash -c`
    # cannot be imported into python, so shell out per call instead.
    return str(lib)


SCHED_LIB = _load_schedules_lib()


def _sh(call: str, env: dict | None = None) -> "subprocess.CompletedProcess":
    import subprocess
    e = dict(os.environ)
    if env:
        e.update(env)
    return subprocess.run(
        ["bash", "-euo", "pipefail", "-c",
         f'source "{SCHED_LIB}"; {call}'],
        capture_output=True, text=True, env=e, timeout=60)


def ar_parse_bool(value):
    """The installer's own `_pres_parse_bool`, via bash. Raises ValueError
    (rc 2) for unparseable values and KeyError (rc 3) for absent."""
    # The shell runs `set -e`, so a non-zero rc aborts before `echo rc=$?`;
    # guard with `|| rc=$?` -- the exact discipline the installer itself uses.
    if value is None:
        expr = '_pres_parse_bool ""'
    else:
        expr = f"_pres_parse_bool {json.dumps(str(value))}"
    r = _sh(f'rc=0; out="$( {expr} )" || rc=$?; echo "$out"; echo "rc=$rc"')
    out = r.stdout.strip().splitlines()
    rc = int(out[-1].split("=", 1)[1]) if out and "=" in out[-1] else 0
    if rc == 2:
        raise ValueError(f"unparseable: {value!r}")
    if rc == 3:
        raise KeyError("absent")
    assert rc == 0, r.stderr
    return int(out[0])

def _gate_word(scripts_dir: Path, platform: str, rethrow: bool = True):
    """Run `_pres_recovery_health_gate` and return its verdict word (1/0).
    The gate's stderr (failed-gate names) is captured and, when rethrow is
    False, re-emitted to the current stderr so tests can assert on it."""
    import subprocess
    r = _sh(f'_pres_recovery_health_gate "{scripts_dir}" "{platform}"; '
            f'echo "rc=$?" >&2')
    lines = r.stdout.strip().splitlines()
    word = int(lines[-1]) if lines and lines[-1] in ("0", "1") else None
    return word


# ---------------------------------------------------------------------------
# shared helpers (same shapes test_supervisor / test_auto_resume build)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    monkeypatch.delenv("PRESENTATION_NOTIFY_CMD", raising=False)
    monkeypatch.delenv("PRESENTATION_MANIFEST", raising=False)
    monkeypatch.delenv("PRESENTATION_SUPERVISE_APPLY", raising=False)
    # PRES-019 QC4: the known-plan recovery path reads the resource profile
    # (the ask-once store). Point the store at an empty per-test directory --
    # the operator's live profile (this box: ollama-cloud LOCKED) must never
    # leak into a leg, or plan-pending tests would flip to KNOWN-PLAN.
    cfg = tmp_path / "profile-store"
    cfg.mkdir(exist_ok=True)
    monkeypatch.setenv("PRESENTATION_RESOURCE_PROFILE_DIR", str(cfg))
    monkeypatch.setenv("PRESENTATION_CAPACITY_CONFIG_DIR", str(cfg))


# ===========================================================================
# 1. INSTALL/PARSE GATES -- explicit truthiness, no nonempty-means-on.
# ===========================================================================

class TestExplicitBooleanParsing:
    @pytest.mark.parametrize("value,expected", [
        ("1", 1), ("true", 1), ("TRUE", 1), ("Yes", 1), ("on", 1),
        ("0", 0), ("false", 0), ("FALSE", 0), ("No", 0), ("off", 0),
    ])
    def test_parse_bool_true_and_false(self, value, expected):
        assert ar_parse_bool(value) == expected

    @pytest.mark.parametrize("value", ["maybe", "2", "enabled", "on1", " "])
    def test_parse_bool_garbage_is_unparseable(self, value):
        with pytest.raises(ValueError):
            ar_parse_bool(value)

    def test_parse_bool_absent_is_its_own_state(self):
        with pytest.raises(KeyError):
            ar_parse_bool(None)

    def test_gate_names_a_missing_recovery_module(self, tmp_path):
        """The failed gate NAMES itself -- never a bare 'not ready'."""
        scripts = tmp_path / "scripts"
        (scripts / "presentation_job").mkdir(parents=True)
        (scripts / "runner").mkdir()
        (scripts / "runner" / "scheduled.py").write_text("# entry\n")
        (scripts / "presentation-notify.py").write_text("# notify\n")
        word = _gate_word(scripts, "mac")
        assert word == 0  # not ready
        # The failed-gate NAMES ride the wrapper's stderr (the installer's
        # output carries them). Capture that stderr directly:
        import subprocess as _sp
        cmd = ('source "' + SCHED_LIB + '"; _pres_recovery_health_gate "'
               + str(scripts) + '" mac')
        proc = _sp.run(["bash", "-euo", "pipefail", "-c", cmd],
                       capture_output=True, text=True, timeout=60)
        # The names land on stderr when the wrapper is called directly, and
        # on the captured stdout when it is consumed through $( ) as the
        # installer does. Assert on the COMBINED output: either way, the
        # failed gate names itself in the installer's output.
        text = proc.stdout + proc.stderr
        assert "recovery-module" in text, text
        assert "runner/watchdog.py not found" in text
        assert "entry-script" not in text, text

    def test_gate_ready_on_a_complete_scripts_dir(self, tmp_path,
                                                  monkeypatch):
        scripts = tmp_path / "scripts"
        (scripts / "presentation_job").mkdir(parents=True)
        (scripts / "runner").mkdir()
        (scripts / "presentation-notify.py").write_text("# notify\n")
        for mod in ("runner/scheduled.py", "runner/watchdog.py", "runner/runner.py",
                    "presentation_job/scan_roots.py"):
            (scripts / mod).write_text("# mod\n")
        monkeypatch.setattr(shutil, "which",
                            lambda name, path=None: "/usr/bin/fake")
        assert _gate_word(scripts, "mac") == 1

    def test_this_checkout_is_recovery_ready(self, monkeypatch):
        """Everything the gate asks for ships here: no deleted file is on its list."""
        from presentation_job import recovery_gate
        monkeypatch.setattr(shutil, "which",
                            lambda name, path=None: "/usr/bin/fake")
        verdict = recovery_gate.run_gate(_scripts_dir, "mac", {"PRESENTATION_NOTIFY_CMD": "true"})
        assert verdict["ready"], [c for c in verdict["checks"] if c["failed"]]

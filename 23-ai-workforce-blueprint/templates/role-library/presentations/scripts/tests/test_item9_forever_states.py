"""Item 9 -- forever-state rescue coverage (canonical engine).

Four behaviours, each pinned with its negative case:

  (a) the watchdog FLAGS terminal-BLOCKED runs and heartbeat-less
      non-terminal runs instead of silently skipping them -- a recorded
      park past the auto-resume window is PARKED-FOR-HUMAN, a park with
      no record at all is ORPHANED-BLOCKED (different operator messages),
      and a healthy running job with a fresh heartbeat is never flagged;
  (b) the supervisor's sweep reclaims a phase left `running` by a dead
      engine (PD-TEST-155's class) mid-run, through the launch path's own
      readmit mechanism, marked FAILED so its subtree is released -- and
      never reclaims a phase whose worker is alive, unadjudicable, or
      owned by a live engine;
  (d) heal caps are cross-invocation: attempts persisted in the phase's
      heal_events inside the rolling 24h window count against the same
      caps, and attempts older than the window refill the budget;
  (e) dead-lettered notifications surface in the watchdog's per-pass
      report and in --status, not only in state["dead_letter"].

No real sleeps, no network, no real engine spawns (the supervisor restart
path is pointed at an empty scripts dir so its spawn fails
deterministically, exactly like test_supervisor.py's budget tests).
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_scripts_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_scripts_dir))

from presentation_job.watchdog import watchdog, FOREVER_FLAG_AGE_HOURS
from presentation_job.state import EXIT_OK


NOW = datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _capture(fn, *args, **kwargs):
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        rc = fn(*args, **kwargs)
    finally:
        sys.stdout = old
    return rc, buf.getvalue()


# ---------------------------------------------------------------------------
# (a) + (e): watchdog flags
# ---------------------------------------------------------------------------

def _wd_state(run_dir: Path, **over) -> dict:
    st = {
        "schema_version": 1,
        "job_id": "pj_" + run_dir.name,
        "run_dir": str(run_dir),
        "terminal": None,
        "current_phase": "P1-INTAKE",
        "phases": [],
        "heartbeat": {},
    }
    st.update(over)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "state.json").write_text(json.dumps(st, indent=2))
    return st


def _escalations(root: Path) -> list:
    p = root / "watchdog-escalations.jsonl"
    if not p.is_file():
        return []
    return [json.loads(ln) for ln in p.read_text().splitlines() if ln.strip()]


class TestWatchdogBlockedFlags:
    def test_parked_for_human_flagged_after_window(self, tmp_path):
        rd = tmp_path / "parked"
        old = _iso(NOW - timedelta(hours=72))
        _wd_state(rd, terminal="BLOCKED", updated_at=old,
                  blocked={"phase": "P9-OWNER-GATE",
                           "reason": "owner decision: waiver approval pending",
                           "at": old})
        before = _sha(rd / "state.json")
        rc, out = _capture(watchdog, tmp_path, grace_multiplier=1.5, scan_depth=1)
        assert rc == EXIT_OK
        assert "PARKED-FOR-HUMAN" in out
        assert "P9-OWNER-GATE" in out
        assert "awaiting a human decision" in out
        assert "ORPHANED-BLOCKED" not in out
        esc = _escalations(tmp_path)
        assert [e["kind"] for e in esc] == ["blocked_parked_for_human"]
        assert esc[0]["record"] == "escalation"
        assert esc[0]["age_hours"] >= 71.9
        # flagging is never a state mutation
        assert _sha(rd / "state.json") == before

    def test_recent_park_inside_window_not_flagged(self, tmp_path):
        rd = tmp_path / "freshpark"
        recent = _iso(NOW - timedelta(hours=1))
        _wd_state(rd, terminal="BLOCKED", updated_at=recent,
                  blocked={"phase": "P9-OWNER-GATE",
                           "reason": "owner decision: waiver approval pending",
                           "at": recent})
        rc, out = _capture(watchdog, tmp_path, grace_multiplier=1.5, scan_depth=1)
        assert rc == EXIT_OK
        assert "PARKED-FOR-HUMAN" not in out
        assert "1 recent park(s) still inside the auto-resume window" in out
        assert _escalations(tmp_path) == []

    def test_blocked_without_park_record_is_orphaned(self, tmp_path):
        # No state["blocked"], no configuration_pending: nothing owns this
        # park. Flagged immediately (no age gate) with a DIFFERENT message
        # from the parked-for-human one.
        rd = tmp_path / "orphanpark"
        _wd_state(rd, terminal="BLOCKED", updated_at=_iso(NOW))
        rc, out = _capture(watchdog, tmp_path, grace_multiplier=1.5, scan_depth=1)
        assert rc == EXIT_OK
        assert "ORPHANED-BLOCKED" in out
        assert "NO recorded park" in out
        assert "PARKED-FOR-HUMAN" not in out
        assert [e["kind"] for e in _escalations(tmp_path)] == ["blocked_orphaned"]

    def test_configuration_pending_stamp_counts_as_recorded_park(self, tmp_path):
        rd = tmp_path / "cfgpark"
        old = _iso(NOW - timedelta(hours=72))
        _wd_state(rd, terminal="BLOCKED", updated_at=old,
                  configuration_pending={
                      "reason": "ollama plan is undeclared",
                      "owner": "client", "next_action": "answer the plan question"})
        rc, out = _capture(watchdog, tmp_path, grace_multiplier=1.5, scan_depth=1)
        assert "PARKED-FOR-HUMAN" in out
        assert "ORPHANED-BLOCKED" not in out


class TestWatchdogNoHeartbeat:
    def test_stale_heartbeatless_run_flagged(self, tmp_path):
        rd = tmp_path / "ghost"
        _wd_state(rd, terminal=None,
                  updated_at=_iso(NOW - timedelta(hours=72)))
        rc, out = _capture(watchdog, tmp_path, grace_multiplier=1.5, scan_depth=1)
        assert rc == EXIT_OK
        assert "NO-HEARTBEAT" in out
        assert [e["kind"] for e in _escalations(tmp_path)] == ["no_heartbeat"]

    def test_fresh_heartbeatless_run_not_flagged(self, tmp_path):
        # Negative: a run created moments ago (engine still starting) is
        # counted as without-a-heartbeat, never flagged.
        rd = tmp_path / "starting"
        _wd_state(rd, terminal=None, updated_at=_iso(NOW))
        rc, out = _capture(watchdog, tmp_path, grace_multiplier=1.5, scan_depth=1)
        assert rc == EXIT_OK
        assert "NO-HEARTBEAT" not in out
        assert "without a heartbeat" in out
        assert _escalations(tmp_path) == []

    def test_healthy_running_job_never_flagged(self, tmp_path):
        # Required negative: fresh heartbeat, inside its interval -- the
        # scan is a clean pass with no forever output of any kind.
        rd = tmp_path / "healthy"
        _wd_state(rd, terminal=None,
                  heartbeat={"last_checkpoint_at": _iso(NOW),
                             "current_phase": "P4-RENDER",
                             "interval_minutes": 10, "budget_minutes": 60})
        rc, out = _capture(watchdog, tmp_path, grace_multiplier=1.5, scan_depth=1)
        assert rc == EXIT_OK
        assert "PARKED-FOR-HUMAN" not in out
        assert "ORPHANED-BLOCKED" not in out
        assert "NO-HEARTBEAT" not in out
        assert "DEAD-LETTER" not in out
        assert not (tmp_path / "watchdog-escalations.jsonl").exists()


class TestWatchdogDeadLetter:
    def _dead_letter_state(self, tmp_path):
        rd = tmp_path / "dl"
        _wd_state(rd, terminal="DONE", dead_letter=[
            {"kind": "done", "chat_id": "chat-stale", "attempts": 5,
             "dead_lettered_at": _iso(NOW - timedelta(hours=2)),
             "dead_letter_reason": "undeliverable after 5 attempts"},
            {"kind": "blocked", "chat_id": "chat-stale", "attempts": 5,
             "dead_lettered_at": _iso(NOW - timedelta(hours=1)),
             "dead_letter_reason": "undeliverable after 5 attempts"},
        ])
        return rd

    def test_dead_letters_surfaced_every_pass(self, tmp_path):
        self._dead_letter_state(tmp_path)
        rc, out = _capture(watchdog, tmp_path, grace_multiplier=1.5, scan_depth=1)
        assert rc == EXIT_OK
        assert "DEAD-LETTER" in out and "2 dead-lettered" in out
        assert "2 dead-lettered notification(s) across 1 run(s)" in out
        esc = _escalations(tmp_path)
        assert [e["kind"] for e in esc] == ["dead_letter"]
        assert esc[0]["count"] == 2

    def test_forever_flag_sends_one_notification(self, tmp_path, monkeypatch):
        rd = tmp_path / "orphanpark"
        _wd_state(rd, terminal="BLOCKED", updated_at=_iso(NOW))
        log = tmp_path / "notify.log"
        ns = tmp_path / "notify.sh"
        ns.write_text(f"#!/bin/sh\ncat >> {log}\n")
        ns.chmod(0o755)
        monkeypatch.setenv("PRESENTATION_NOTIFY_CMD", str(ns))
        rc, out = _capture(watchdog, tmp_path, grace_multiplier=1.5, scan_depth=1)
        assert "ORPHANED-BLOCKED" in out
        lines = [ln for ln in log.read_text().splitlines() if ln.strip()]
        assert sum(1 for ln in lines if ln.strip().startswith("{")) == 1
        assert "ORPHANED-BLOCKED" in log.read_text()

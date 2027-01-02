#!/usr/bin/env python3
"""board_sync.py -- reconcile the Command Center Kanban cards with podcast jobs.

For every job that is not finished (status not complete or failed) this script
compares the job with the card map (board-map.json) and the card's current CC
status:

  * no card mapped for the job -> restore it with run-begin (the same
    cc_board.create_board_card call that backs `cc_board.py run-begin`), then
    bring it to the job's current stage;
  * card in the map whose status is not the job's current stage -> correct it
    with a phase/status patch (or the blocked triad for a held job), matching
    the mirror podcast_state.py performs on state transitions.

A finished job (complete, lane done) or a failed job (failed, lane blocked)
that already has a card mapped is also corrected when its card shows another
lane, so a missed final mirror is repaired on the next pass. A finished job
with no card mapped is left alone: no late card is ever created for it.

It prints one JSON object with `synced`, `restored`, `corrected` and `behind`
and writes the same to board-sync.json beside the job database:

  synced     cards already at the job's stage, no card write needed
  restored   missing cards recreated (run-begin) and brought to stage
  corrected  existing cards whose old stage was updated to the job's stage
  behind     true when any job's card could not be confirmed at its stage after
             this pass (board unreachable, card unreadable, correction refused).
             When CC_BASE_URL is unset the board is disabled: cc_board's clean
             no-op, so the counts are zero and behind is false.

The board is a convenience, never a gate. One card per episode: the job id links
the podcast page and the card. Moving a card on the board never starts, advances
or publishes anything -- this script only reads job rows (read-only) and tells
the board what the job already is; it has no code that reads card moves and it
never writes the job database. FAIL-SOFT on board problems: a board outage never
fails the run and never blocks a job. Only an unreadable job database or a
failed board-sync.json write exits non-zero.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cc_board  # noqa: E402
import podcast_state  # noqa: E402

STATUS_FILENAME = "board-sync.json"


def _job_deliverable_url(row) -> str:
    """The job's real script or package link for the review move (http(s) only,
    the form the CC PATCH deliverable_url accepts). Empty when none is saved."""
    keys = row.keys() if hasattr(row, "keys") else ()
    for column in ("speech_script_url", "episode_package_url"):
        value = (row[column] or "").strip() if column in keys else ""
        if value.lower().startswith(("http://", "https://")):
            return value
    return ""


def _expected_lane(status: str, has_link: bool = True):
    """The CC status a card should show for this job status. Mirrors the
    phase-to-lane table in command-center/WIRING.md and the writer's
    _board_mirror_advance / _board_patch_phase (in_qc is review once the job
    has a script or package link, else it stays in_progress because the CC
    review gate refuses a review move with no registered deliverable; holds
    are blocked, every other forward stage is in_progress)."""
    if status == "complete":
        return "done"
    if status == "failed" or status in podcast_state.HOLDING_STATES:
        return "blocked"
    if status == "in_qc":
        return "review" if has_link else "in_progress"
    if status in podcast_state.FORWARD_ORDER:
        return "in_progress"
    return None


def _read_jobs(db_path: str):
    """Read the jobs from the job database, read-only.

    Finished jobs are included so a card left on an old lane is corrected; the
    caller never creates a card for a finished job that has none. A database
    file that does not exist yet means there are no jobs (empty list). A read
    error is raised so the caller can report the board as behind and fail the
    pass; it is never reported as zero jobs."""
    if not os.path.exists(db_path):
        return []
    uri = "file:%s?mode=ro" % urllib.request.pathname2url(db_path)
    conn = sqlite3.connect(uri, uri=True, timeout=30.0)
    try:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            "SELECT * FROM podcast_jobs ORDER BY created_at, job_id"
        ).fetchall()
    finally:
        conn.close()


def _card_episode_title(row) -> str:
    """The real episode title when already saved, else the show-and-format
    placeholder from the state writer's single placeholder helper."""
    saved = (row["episode_title"] or "").strip()
    return saved or podcast_state._board_placeholder_title(row)


def _restore_card(row):
    """Make a missing card with the same call that backs `cc_board.py run-begin`.
    Returns the task id on success, else None (FAIL-SOFT)."""
    return cc_board.create_board_card(
        row["job_id"],
        row["client_id"] or "",
        _card_episode_title(row),
        department="podcast",
        show_name=row["show_name"] or "",
    )


def _lane_matches(current: str, expected: str) -> bool:
    """True when the card already shows the job's stage. The CC review column
    buckets review and testing, so a card in testing is still at the in_qc
    stage, not an old one."""
    return current == expected or (expected == "review" and current == "testing")


def _blocked_triad(row):
    """Reason, owner and ask for the CC blocked-column gate. Mirrors the two
    hold mirrors in podcast_state.py so a corrected card reads like the one the
    writer sends."""
    if row["status"] == "queued_credit_out":
        reason, ask = podcast_state.BOARD_BLOCKED_REASONS["hold"]
        return reason, "owner", ask
    if row["status"] == "failed":
        reason, ask = podcast_state.BOARD_BLOCKED_REASONS["fail"]
        return reason, "operator", ask
    hold_reason = ""
    if "hold_reason" in row.keys():
        hold_reason = (row["hold_reason"] or "").strip()
    reason = "approval"
    ask = "Podcast episode run held before publishing (%s) - operator reconciliation needed" % (
        hold_reason or "hold")
    return reason, "operator", ask


def _correct_card(row, current: str, expected: str) -> bool:
    """Bring a card that shows an old stage to the job's current stage.

    Uses the same cc_board PATCH as the writer: patch-phase for the forward
    pipeline, the blocked triad for a held job. FAIL-SOFT: returns False on any
    board refusal; never raises."""
    job_id = row["job_id"]
    status = row["status"]
    # A done card cannot move straight back to a working lane (CC lifecycle:
    # done re-opens only to backlog); a done card for an unfinished job is
    # stale, so reopen it first.
    if current == "done":
        if not cc_board.patch_board_card(job_id, status="backlog"):
            return False
        current = "backlog"
    if expected == "blocked":
        reason, on_human, ask = _blocked_triad(row)
        return cc_board.patch_board_card(
            job_id,
            status="blocked",
            blocked_reason=reason,
            blocked_on_human=on_human,
            ask=ask,
        )
    # Some card statuses (blocked, assigned, ...) have no direct edge to
    # review in the CC state machine; step through in_progress.
    if expected == "review" and current not in ("backlog", "in_progress", "review", "testing"):
        if not cc_board.patch_board_card(job_id, phase=status, status="in_progress"):
            return False
    if expected == "done":
        # Mirror cc_board close done: register the Podbean permalink as
        # completion evidence before the done patch so the CC completion
        # evidence gate can pass.
        permalink = ""
        if "podbean_permalink" in row.keys():
            permalink = (row["podbean_permalink"] or "").strip()
        if permalink.lower().startswith(("http://", "https://")):
            cc_board.register_deliverable(job_id, permalink=permalink)
    deliverable_url = _job_deliverable_url(row) if expected == "review" else None
    return cc_board.patch_board_card(job_id, phase=status, status=expected,
                                     deliverable_url=deliverable_url)


def sync(db_path: str) -> dict:
    """One reconciliation pass. Returns the result object. Never raises on
    board problems; an unreadable job database raises sqlite3.Error."""
    result = {"synced": 0, "restored": 0, "corrected": 0, "behind": False}
    if cc_board.board_config() is None:
        # Board disabled (CC_BASE_URL unset): cc_board is a clean no-op.
        return result
    rows = _read_jobs(db_path)
    card_map = cc_board._load_map()
    for row in rows:
        job_id = row["job_id"]
        terminal = row["status"] in podcast_state.TERMINAL_STATES
        task_id = card_map.get(job_id)
        if terminal and not task_id:
            # A finished or failed job with no card is left alone: never
            # create a late card for it.
            continue
        expected = _expected_lane(row["status"], bool(_job_deliverable_url(row)))
        if expected is None:
            result["behind"] = True
            continue
        restored_now = False
        if not task_id:
            task_id = _restore_card(row)
            if not task_id:
                result["behind"] = True
                continue
            restored_now = True
        current = cc_board.get_card_status(task_id)
        if current is None:
            if restored_now:
                result["restored"] += 1
            result["behind"] = True
            continue
        if _lane_matches(current, expected):
            if terminal:
                continue
            if restored_now:
                result["restored"] += 1
            else:
                result["synced"] += 1
            continue
        ok = _correct_card(row, current, expected)
        if ok:
            if restored_now:
                result["restored"] += 1
            else:
                result["corrected"] += 1
        else:
            if restored_now:
                result["restored"] += 1
            result["behind"] = True
    return result


def _write_status(db_path: str, text: str) -> str:
    """Write board-sync.json beside the job database atomically (0600)."""
    status_path = os.path.join(os.path.dirname(os.path.abspath(db_path)), STATUS_FILENAME)
    podcast_state._atomic_write(status_path, text + "\n")
    return status_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="board_sync.py",
        description="Reconcile Command Center Kanban cards with podcast jobs (FAIL-SOFT).",
    )
    parser.add_argument("--db-path", default=None, help="override PODCAST_DB_PATH")
    args = parser.parse_args(argv)
    db_path = podcast_state.resolve_db_path(args.db_path)
    rc = 0
    try:
        result = sync(db_path)
    except sqlite3.Error as exc:
        print("board_sync: job database unreadable: %s" % exc, file=sys.stderr, flush=True)
        result = {"synced": 0, "restored": 0, "corrected": 0, "behind": True}
        rc = 1
    text = json.dumps(result, ensure_ascii=False)
    try:
        _write_status(db_path, text)
    except OSError as exc:
        print("board_sync: board-sync.json write failed: %s" % exc, file=sys.stderr, flush=True)
        rc = 1
    print(text, flush=True)
    return rc


if __name__ == "__main__":
    sys.exit(main())

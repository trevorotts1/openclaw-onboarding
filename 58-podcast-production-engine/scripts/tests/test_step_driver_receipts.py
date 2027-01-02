#!/usr/bin/env python3
"""Hermetic worker-checkpoint regression for the Podcast step driver.

This is deliberately a controlled local dispatch test, not a production E2E
claim.  Its "provider" is a text file representing an already-returned model
response.  It proves the source contracts around a queued credit interruption:
the registered worker sees Step 12.5, claims it once, resumes the same claim,
persists the notes, and a conflicting duplicate cannot change its key.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "podcast_state.py"
DRIVER = ROOT / "podcast_step_driver.py"


def run(*parts, ok=True):
    completed = subprocess.run(
        [sys.executable, *map(str, parts)], text=True, capture_output=True,
        check=False,
    )
    if ok and completed.returncode:
        raise AssertionError("command failed (%s): %s" %
                             (completed.returncode, completed.stderr))
    return completed


def state(db, *parts, ok=True):
    return run(STATE, "--db-path", db, "--json", *parts, ok=ok)


def driver(db, *parts, ok=True):
    return run(DRIVER, "--db-path", db, "--json", *parts, ok=ok)


def output(db, job, field, value):
    state(db, "output", "--job-id", job, "--field", field, "--value", value)


def main():
    with tempfile.TemporaryDirectory(prefix="podcast-step-receipt-") as temp:
        temp = Path(temp)
        db = str(temp / "podcast.db")
        payload = temp / "payload.json"
        payload.write_text(json.dumps({"preset": "interview"}), encoding="utf-8")
        created = json.loads(state(
            db, "create", "--client-id", "client-test", "--location-id", "loc-test",
            "--contact-id", "contact-test", "--mode", "interview_style_podcast",
            "--style", "vulnerable", "--payload-file", payload,
        ).stdout)
        job = created["job_id"]

        # A passing Step 9 quality verdict is required before any later step is
        # emitted; record one local verdict artifact for this walk.
        qc_file = temp / "qc-verdict.json"
        qc_file.write_text(json.dumps({
            "step": 9, "pass": True, "mechanical_pass": True,
            "judge_pass": True, "tier1_failures": [], "rubric_failures": [],
            "fabrication_failed": False,
            "rubric": {key: 9 for key in (
                "authorial_voice_fidelity", "arc_execution",
                "persuasion_mechanics", "opening_power", "closing_power",
                "captivation_throughout", "fidelity_to_respondent",
                "research_integration_quality", "delivery_craft",
                "audio_direction_quality")},
        }), encoding="utf-8")
        state(db, "artifact", "--job-id", job, "--step", "9", "--kind", "qc-verdict",
              "--file", str(qc_file))

        # Walk to publishing with local stand-in artifacts. No provider is called.
        for target in ("researching", "writing", "in_qc", "generating_art"):
            state(db, "advance", "--job-id", job, "--to", target)
        output(db, job, "cover_image_url", "artifact:cover")
        state(db, "advance", "--job-id", job, "--to", "producing_audio")
        output(db, job, "mp3_media_url", "artifact:audio")
        state(db, "advance", "--job-id", job, "--to", "publishing")
        output(db, job, "episode_package_url", "artifact:package")

        work = json.loads(driver(db, "next", "--job-id", job).stdout)
        assert work["step"] == "12.5", work
        checkpoint = work["checkpoint"]
        key = checkpoint["idempotency_key"]

        # Two wakeups may race. SQLite BEGIN IMMEDIATE allows exactly one
        # acquisition; the other is explicitly non-runnable while it is live.
        receipt_cmd = [sys.executable, str(STATE), "--db-path", db, "--json", "receipt",
                       "begin", "--job-id", job, "--step", "12.5", "--action",
                       "show-notes", "--idempotency-key", key]
        first = subprocess.Popen(receipt_cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        second = subprocess.Popen(receipt_cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        claims = []
        for proc in (first, second):
            stdout, stderr = proc.communicate(timeout=10)
            assert proc.returncode == 0, stderr
            claims.append(json.loads(stdout))
        assert sorted(c["disposition"] for c in claims) == ["acquired", "in_progress"], claims
        state(db, "hold", "--job-id", job, "--service", "fish_audio")
        state(db, "resume", "--job-id", job)
        interrupted = json.loads(state(
            db, "receipt", "begin", "--job-id", job, "--step", "12.5",
            "--action", "show-notes", "--idempotency-key", key,
        ).stdout)
        assert interrupted["disposition"] == "in_progress", interrupted

        # The fake provider result is local evidence only. record-show-notes
        # validates/persists it and closes the durable receipt.
        notes = temp / "show-notes.txt"
        notes.write_text("A" * 800, encoding="utf-8")
        recorded = json.loads(driver(
            db, "record-show-notes", "--job-id", job, "--file", notes,
        ).stdout)
        assert recorded["receipt"]["disposition"] == "completed", recorded
        after = json.loads(driver(db, "next", "--job-id", job).stdout)
        assert after["step"] == 13, after
        repeated = json.loads(state(
            db, "receipt", "begin", "--job-id", job, "--step", "12.5",
            "--action", "show-notes", "--idempotency-key", key,
        ).stdout)
        assert repeated["disposition"] == "already_complete", repeated

        # A second worker with a different key cannot re-dispatch or overwrite.
        duplicate = state(
            db, "receipt", "begin", "--job-id", job, "--step", "12.5",
            "--action", "show-notes", "--idempotency-key", "podcast:wrong:key",
            ok=False,
        )
        assert duplicate.returncode == 3, duplicate.stderr
        assert "duplicate dispatch refused" in duplicate.stderr, duplicate.stderr

    print("step-driver receipt regression: PASS")


if __name__ == "__main__":
    main()

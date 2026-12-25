"""U46 (new): --brief-status shows each row's label and answer.

review_summary iterated the old bank's `subfields`; pages rows have none, so
the review was always empty. It must show one row per pages row with its
label and the captured answer (or missing).
"""
import json
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[7]
PRES = ROOT / "23-ai-workforce-blueprint" / "templates" / "role-library" / "presentations"
DRIVER = PRES / "scripts" / "deck-intake-driver.py"


def test_brief_status_shows_label_and_answer_per_row(tmp_path):
    run_dir = tmp_path / "run"
    ledger_dir = run_dir / "working" / "interview"
    ledger_dir.mkdir(parents=True)
    answers = {
        "presentation_type": "from_scratch",
        "topic": "Why bees matter",
        "audience": "garden club",
        "goal": "just_learn",
    }
    ledger = {"status": "in_progress",
              "entries": {qid: {"value": value, "validated": True,
                                "source": "presentation-interview-app"}
                          for qid, value in answers.items()}}
    (ledger_dir / "intake_ledger.json").write_text(json.dumps(ledger), encoding="utf-8")

    env = os.environ.copy()
    env["PRESENTATION_INTAKE_PROVENANCE"] = "warn"
    proc = subprocess.run([sys.executable, str(DRIVER), "--run-dir", str(run_dir),
                           "--brief-status"],
                          capture_output=True, text=True, env=env, timeout=90)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    review = json.loads(proc.stdout)["review"]
    fields = review["fields"]
    assert fields, "brief-status review is empty"
    by_field = {row["field"]: row for row in fields}
    assert by_field["topic"]["label"] == "Topic"
    assert by_field["topic"]["value"] == "Why bees matter"
    assert by_field["topic"]["state"] == "captured"
    assert by_field["audience"]["label"] == "Audience"
    assert by_field["audience"]["value"] == "garden club"
    assert by_field["tone"]["state"] == "missing"
    assert "tone" in review["missing"]

"""U22 (new): payload builder --questions works with pages rows.

An explicit hand-made --questions list crashed because the default curated
list names ids the one question file dropped. --questions must select rows
from pages/questions.json and refuse an unknown id in plain words.
"""
import json
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[7]
APP = (ROOT / "23-ai-workforce-blueprint" / "templates" / "role-library"
       / "presentations" / "intake" / "interview-app")
BUILDER = APP / "payload" / "build_questions_payload.py"
QUESTIONS = APP / "pages" / "questions.json"


def _run(*args):
    return subprocess.run([sys.executable, str(BUILDER), "--run-id", "RUN-TEST", *args],
                          capture_output=True, text=True, timeout=60)


def test_questions_option_selects_pages_rows():
    proc = _run("--questions", "topic,audience")
    assert proc.returncode == 0, proc.stderr + proc.stdout
    payload = json.loads(proc.stdout)
    assert [q["id"] for q in payload["questions"]] == ["topic", "audience"]
    rows = {q["id"]: q for q in json.loads(QUESTIONS.read_text(encoding="utf-8"))["questions"]}
    assert payload["questions"][0] == rows["topic"]


def test_questions_option_refuses_unknown_id_in_plain_words():
    proc = _run("--questions", "topic,no_such_question")
    assert proc.returncode != 0
    assert "no_such_question" in proc.stderr
    assert "Traceback" not in proc.stderr

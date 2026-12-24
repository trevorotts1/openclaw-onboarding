"""U40: errors in plain words. Every one of the 25 rows of 04 Part 6, forced one by one.

No network, no keys, no client box. The run folder is the only place written.
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
RUNNER = SCRIPTS / "runner"
sys.path[:0] = [str(SCRIPTS), str(HERE)]

from runner import errors as e  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402

MESSAGES_PATH = RUNNER / "messages.json"
ROWS = json.loads(MESSAGES_PATH.read_text(encoding="utf-8"))["messages"]

# The Python package textstat is not in the offline helper's Python 3.11 today. Use it the moment it is there; until
# then use the same Flesch-Kincaid formula with a simple English syllable count. Both can fail a too-hard sentence.
try:
    import textstat as _textstat
except ImportError:
    _textstat = None

KEYS = [
    "picture_credits_out", "writing_credits_low", "picture_key_refused", "picture_key_cap",
    "writer_key_refused", "voice_key_or_credits", "internet_down", "disk_full", "writing_service_trouble",
    "voice_service_down", "pictures_slow", "slide_words_wrong", "pages_install_failed", "picture_model_missing",
    "computer_low_memory", "builder_restarted", "builder_restart_loop", "over_budget", "chat_unreachable",
    "media_library_failed", "answer_not_saved", "upload_problem", "microphone_blocked",
    "computer_offline_at_submit", "unexpected",
]
NAMES = [
    "Picture credits ran out", "Writing credits ran low", "Picture key refused", "Picture key has a cap",
    "Writer key refused", "Voice key refused or voice credits out", "Internet is down", "Disk is full",
    "Writing service is down or slow", "Voice service is down", "Pictures are slow", "A slide's words came out wrong",
    "Pages could not be installed", "The picked model is missing", "Computer is low on memory",
    "The builder crashed and restarted", "The builder keeps restarting", "It is costing more than the guess",
    "Could not reach the person in chat", "Could not save to the Convert and Flow media library",
    "An answer would not save (mini app)", "An upload is too big or the wrong kind", "The microphone is blocked",
    "The interview page cannot reach its server, or the person's computer is off at Submit",
    "Anything nobody planned for",
]

LABELS = ["What happened: ", "What to do: ", "Back on track: ", "Next step: "]
RULE_CODE = re.compile(r"\b(?:AF|P4)-[A-Za-z0-9-]+", re.I)
NUMBER_CODE = re.compile(r"(?<![A-Za-z0-9])(?:401|402|403|429)(?![A-Za-z0-9])")
FILE_PATH = re.compile(r"[/\\]|[A-Za-z]:\\|\.(?:py|json|jsonl|md|txt|log|html|js|ts|png|jpg|mp3|mp4|pptx|pdf)\b", re.I)
MODEL_ID = re.compile(r"\b(?:deepseek|openrouter|ollama|gpt-?\d*|claude|gemini|haiku|sonnet|opus|sunburst|flare|"
                      r"nano\s*banana)\b", re.I)


def _cases():
    """Every base row and every named variant, so alternate wording is checked the same way."""
    for row in ROWS:
        yield row, None
        for variant in sorted((row.get("variants") or {}).keys()):
            yield row, variant


def _syllables(word):
    word = re.sub(r"[^a-z]", "", word.lower())
    if not word:
        return 0
    if len(word) <= 3:
        return 1
    word = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", word)
    word = re.sub(r"^y", "", word)
    groups = re.findall(r"[aeiouy]{1,2}", word)
    return max(1, len(groups))


def _fallback_flesch_kincaid_grade(text):
    sentences = [part for part in re.split(r"[.!?]+", text) if re.search(r"[A-Za-z0-9]", part)]
    words = re.findall(r"[A-Za-z0-9]+", text)
    if not sentences or not words:
        return 0.0
    syllables = sum(_syllables(word) for word in words)
    return 0.39 * (len(words) / len(sentences)) + 11.8 * (syllables / len(words)) - 15.59


def grade(text):
    if _textstat is not None:
        return _textstat.flesch_kincaid_grade(text)
    return _fallback_flesch_kincaid_grade(text)


# ---- the message file holds the 25 rows ---------------------------------------------------------------


def test_messages_file_holds_the_25_rows_in_04_part_6():
    raw = json.loads(MESSAGES_PATH.read_text(encoding="utf-8"))
    assert set(raw) == {"about", "messages"}
    assert len(ROWS) == 25
    assert [row["code"] for row in ROWS] == [f"E{i:02d}" for i in range(1, 26)]
    assert [row["key"] for row in ROWS] == KEYS
    assert [row["name"] for row in ROWS] == NAMES
    assert [row["key"] for row in ROWS if row.get("fallback")] == ["unexpected"]
    for row in ROWS:
        assert all(str(row.get(part) or "").strip() for part in e.PARTS)
        assert row["next_step"].strip().lower() not in {"nothing", "nothing."}


# ---- U40-AT48 (a) three parts and a next step -----------------------------------------------------------


def test_u40_at48a_messages_have_all_three_parts_and_end_with_a_next_step(tmp_path):
    for row, variant in _cases():
        shown = e.show_error(row["code"], run_dir=tmp_path, variant=variant)
        lines = shown.text.splitlines()
        assert len(lines) == 4, f"{row['code']} {variant} must have three parts and a next step"
        assert lines[0] == f"{LABELS[0]}{shown.what_happened}"
        assert lines[1] == f"{LABELS[1]}{shown.what_to_do}"
        assert lines[2] == f"{LABELS[2]}{shown.back_on_track}"
        assert lines[3] == f"{LABELS[3]}{shown.next_step}"
        assert all(part.strip() for part in (shown.what_happened, shown.what_to_do,
                                             shown.back_on_track, shown.next_step))
        assert shown.text.endswith(shown.next_step)
        assert shown.next_step.strip().lower() not in {"nothing", "nothing.", "done", "ok"}
        assert "{" not in shown.text and "}" not in shown.text


def test_variants_change_the_words_they_name(tmp_path):
    chat = next(row for row in ROWS if row["key"] == "chat_unreachable")
    mac = e.show_error(chat["code"], run_dir=tmp_path)
    server = e.show_error(chat["code"], run_dir=tmp_path, variant="server")
    assert mac.what_to_do == "Open your Downloads folder. Your files are there."
    assert server.what_to_do == "Tap this link to get your files."
    assert server.next_step == "Tap the link."
    assert server.what_happened == mac.what_happened == "I could not send to your chat."
    assert server.back_on_track == mac.back_on_track
    upload = next(row for row in ROWS if row["key"] == "upload_problem")
    big = e.show_error(upload["code"], run_dir=tmp_path)
    wrong = e.show_error(upload["code"], run_dir=tmp_path, variant="wrong_kind")
    assert big.what_happened == "That file is too big for me."
    assert wrong.what_happened == "I cannot read that kind of file."
    assert wrong.what_to_do == big.what_to_do and wrong.back_on_track == big.back_on_track
    assert e.show_error(chat["code"], run_dir=tmp_path, variant="unknown").text == mac.text


# ---- U40-AT48 (b) fifth grade reading level -------------------------------------------------------------


def test_u40_at48b_every_message_scores_grade_5_9_or_lower(tmp_path):
    # grade() calls textstat.flesch_kincaid_grade when the package is installed. The offline helper's Python 3.11
    # does not ship textstat today, so it uses the same formula with a conservative syllable count instead.
    last = None
    for row, variant in _cases():
        shown = e.show_error(row["code"], run_dir=tmp_path, variant=variant)
        last = shown
        score = grade(shown.text)
        assert score <= 5.9, f"{row['code']} {variant} scored grade {score:.2f}"
    if _textstat is not None:
        assert _textstat.flesch_kincaid_grade(last.text) == grade(last.text) <= 5.9
    # The measure can fail: a hard sentence is well above the line.
    assert grade("The aforementioned methodological framework demonstrates considerable interdisciplinary "
                 "complexity throughout organizational infrastructures and necessitates rigorous systematic "
                 "evaluation.") > 5.9


# ---- U40-AT48 (c) no codes, no bare number codes, no paths or model ids ---------------------------------


def test_u40_at48c_visible_lines_have_no_codes_paths_or_model_ids(tmp_path):
    for row, variant in _cases():
        shown = e.show_error(row["code"], run_dir=tmp_path, variant=variant)
        for line in shown.text.splitlines():
            assert not RULE_CODE.search(line), line
            assert not NUMBER_CODE.search(line), line
            assert not FILE_PATH.search(line), line
            assert not MODEL_ID.search(line), line
            assert row["code"] not in line and row["key"] not in line
            assert row["name"] not in line  # the builder's name is a label for the file, not for the person


# ---- U40-AT48 (d) force each of the 25 errors; message shows and the run is not dead --------------------


def test_u40_at48d_forcing_each_of_the_25_errors_shows_the_message_and_run_goes_on(tmp_path):
    root = tmp_path / "run"
    RunFolder.create(root, run="run-u40", title="Plain words")
    names = [f"copy/slide-{i:03d}" for i in range(1, 26)]
    with RunFolder(root) as folder:
        folder.resume([("deck", name) for name in names])
        folder.update(state="working")
        for i, (row, name) in enumerate(zip(ROWS, names), 1):
            detail = f"forced failure {row['key']}: raw provider reply and stack detail"
            shown = e.show_error(row["code"], detail=detail, run_dir=root, place="chat")
            assert shown.logged
            lines = shown.text.splitlines()
            assert [line.split(": ", 1)[0] + ": " for line in lines] == LABELS
            assert all(line.split(": ", 1)[1].strip() for line in lines)
            assert detail not in shown.text
            assert row["code"] not in shown.text and row["key"] not in shown.text
            assert json.loads((root / "RUN.json").read_text(encoding="utf-8"))["state"] == "working"
            # The run keeps working right after the error: a unit starts, writes its file and is done.
            file = f"copy/slide-{i:03d}.json"
            folder.ledger.send("started", "deck", name)
            folder.write(file, json.dumps({"slide": i}))
            folder.ledger.send("done", "deck", name, file=file)
            folder.tick()
            assert folder.ledger.is_done(name)
        assert folder.ledger.units.keys() == set(names)
        folder.update(state="done")
        assert json.loads((root / "RUN.json").read_text(encoding="utf-8"))["state"] == "done"
        assert all((root / f"copy/slide-{i:03d}.json").is_file() for i in range(1, 26))


def test_unknown_or_missing_error_uses_the_catch_all_and_never_raises(tmp_path):
    fallback = next(row for row in ROWS if row.get("fallback"))
    base = e.show_error(fallback["code"], run_dir=tmp_path)
    for raw in (None, "", "not-a-known-error", "AF-UNPLANNED-99", "P4-X", "some-unknown-code"):
        shown = e.show_error(raw, detail="unplanned detail", run_dir=tmp_path)
        assert shown.text == base.text
        assert shown.logged
        line = json.loads((tmp_path / e.LOG_FILE).read_text(encoding="utf-8").splitlines()[-1])
        assert line["code"] == fallback["code"]
        assert line["called_with"] == ("" if raw is None else str(raw))
        assert line["detail"] == "unplanned detail"
        assert line["message"] == shown.text


# ---- U40-AT48 (e) the log has the code and full detail beside the message -------------------------------


def test_u40_at48e_each_forced_failure_logs_code_and_full_detail_beside_message(tmp_path):
    log = tmp_path / e.LOG_FILE
    for row in ROWS:
        detail = f"full detail for {row['key']}\ngiven by the fake service for code {row['code']}"
        shown = e.show_error(row["code"], detail=detail, run_dir=tmp_path, place="page")
        assert shown.logged
        raw_lines = log.read_text(encoding="utf-8").splitlines()
        line = json.loads(raw_lines[-1])
        assert line["code"] == row["code"]
        assert line["key"] == row["key"]
        assert line["called_with"] == row["code"]
        assert line["detail"] == detail
        assert line["message"] == shown.text
        assert line["place"] == "page"
        assert row["code"] in raw_lines[-1] and "full detail for" in raw_lines[-1]
        assert line["message"].startswith("What happened: ")
    assert len(log.read_text(encoding="utf-8").splitlines()) == len(ROWS) == 25


# ---- every door, safe on every call ---------------------------------------------------------------------


def test_a_bad_log_place_still_shows_the_plain_message(tmp_path):
    for run_dir in (None, tmp_path / "missing" / "run", 12345):
        shown = e.show_error("E01", detail="raw detail only for the log", run_dir=run_dir)
        assert shown.logged is False
        assert shown.text.startswith("What happened: You are out of picture credits.")
        assert "raw detail only for the log" not in shown.text and "E01" not in shown.text


def test_shown_carries_no_code_key_or_detail_in_its_text_or_repr(tmp_path):
    shown = e.show_error("E01", detail="raw provider detail that stays hidden", run_dir=tmp_path, place="terminal")
    assert str(shown) == shown.text
    for hidden in ("E01", "picture_credits_out", "raw provider detail that stays hidden"):
        assert hidden not in shown.text and hidden not in repr(shown)


def test_two_runs_keep_their_error_logs_apart(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    e.show_error("E01", detail="only in the first run", run_dir=first)
    e.show_error("E02", detail="only in the second run", run_dir=second)
    first_log = (first / e.LOG_FILE).read_text(encoding="utf-8")
    second_log = (second / e.LOG_FILE).read_text(encoding="utf-8")
    assert "only in the first run" in first_log and "only in the second run" not in first_log
    assert "only in the second run" in second_log and "only in the first run" not in second_log
    assert len(first_log.splitlines()) == 1 and len(second_log.splitlines()) == 1


def test_placeholders_are_filled_in_plain_words(tmp_path):
    disk = e.show_error("E08", run_dir=tmp_path, fields={"amount": "two big files"})
    assert disk.what_to_do == "Free up some space. I need about two big files. Then tap Continue."
    model = e.show_error("E14", run_dir=tmp_path, fields={"name": "another maker"})
    assert model.what_to_do == "Nothing. I am using another maker instead. Tap Change if you want a different one."
    budget = e.show_error("E18", run_dir=tmp_path, fields={"amount": "the number on your screen"})
    assert "It is now about the number on your screen." in budget.what_happened


def test_the_module_parses_on_the_oldest_python_boxes_ship():
    source = (RUNNER / "errors.py").read_text(encoding="utf-8")
    tree = ast.parse(source, feature_version=(3, 9))
    assert tree is not None and "match " not in source
    json.loads(MESSAGES_PATH.read_text(encoding="utf-8"))

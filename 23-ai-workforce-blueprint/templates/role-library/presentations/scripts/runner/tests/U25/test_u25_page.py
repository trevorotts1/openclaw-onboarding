"""U25: the decision page (/d/<token>) and the progress page (the same link after Submit).

Fake providers only: Node 26 runs the real deployed-r2 worker against an in-memory
R2 shim (u25_driver.mjs), and the run folder is a throwaway tmp_path. No network,
no keys, no browser, no client box, no message sent, no page published.

Rows: U25-AT29, U25-AT48, U25-AT53, plus the 04 Part 4 token rules.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
RUNNER = HERE.parents[1]
ROOT = HERE.parents[7]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

from runner import decisions as d  # noqa: E402
from runner import errors as e  # noqa: E402
from runner import ledger as ledger_module  # noqa: E402
from runner import run_folder as rf  # noqa: E402
from runner import unit_api  # noqa: E402

ADMIN = "admin-tok"
BLOCKED = "picture/slide-014"
PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
MESSAGES = json.loads((RUNNER / "messages.json").read_text(encoding="utf-8"))["messages"]

RULE_CODE = re.compile(r"\b(?:AF|P4)-[A-Za-z0-9-]+", re.I)
NUMBER_CODE = re.compile(r"(?<![A-Za-z0-9])(?:401|402|403|429)(?![A-Za-z0-9])")
# A step id or unit name (picture/slide-014), a run-folder path, a file name
# with an extension, or an absolute path. "Copy 100/100" is a count, not a path.
FILE_PATH = re.compile(
    r"[A-Za-z]:\\|\\\\|(?:^|\s)~?/|(?:^|\s)\.{1,2}/|"
    r"\b[a-zA-Z_][a-zA-Z0-9_]*/[a-zA-Z][a-zA-Z0-9_-]*\b|"
    r"\b[\w.-]+\.(?:py|json|jsonl|md|txt|log|html|js|mjs|ts|tsx|png|jpg|jpeg|mp3|mp4|pptx|pdf|css)\b",
    re.I,
)
MODEL_ID = re.compile(
    r"\b(?:deepseek|openrouter|ollama|gpt-?\d*|claude|gemini|haiku|sonnet|opus|sunburst|flare|nano\s*banana)\b", re.I
)
LABELS = ["What happened: ", "What to do: ", "Back on track: ", "Next step: "]


# ---- running the real worker through the Node driver ---------------------------------------------

def run_ops(ops):
    proc = subprocess.run(
        ["node", str(HERE / "u25_driver.mjs")],
        input=json.dumps({"ops": ops}), text=True, capture_output=True, cwd=str(ROOT),
    )
    if proc.returncode != 0:
        raise AssertionError(f"node driver failed (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
    payload = json.loads(proc.stdout)
    if payload.get("error"):
        raise AssertionError("node driver error: " + payload["error"])
    return payload["results"]


def call(method, path, *, auth=None, body=None, form=None, assets=False):
    op = {"op": "invoke", "method": method, "path": path}
    if auth:
        op["auth"] = auth
    if body is not None:
        op["body"] = body
    if form is not None:
        op["form"] = form
    if assets:
        op["useAssets"] = True
    return op


def publish(token, decision, expires_at, pictures=None, retired=False, auth=ADMIN):
    body = {"token": token, "decision": decision, "expires_at": expires_at}
    if pictures:
        body["pictures"] = pictures
    if retired:
        body["retired"] = True
    return call("POST", "/api/decisions", auth=auth, body=body)


def push_progress(token, **snapshot):
    return call("POST", "/api/progress", auth=ADMIN, body={"token": token, **snapshot})


# ---- reading pages ------------------------------------------------------------------------------

def visible_lines(page):
    text = re.sub(r"<(style|script)[^>]*>.*?</\1>", " ", page, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", "\n", text)
    text = html.unescape(text)
    return [line.strip() for line in text.splitlines() if line.strip()]


def message_lines(page):
    block = re.search(r'<div class="message" role="alert">(.*?)</div>', page, flags=re.S)
    if not block:
        return []
    return [html.unescape(re.sub(r"<[^>]+>", "", part)).strip()
            for part in re.findall(r"<p>(.*?)</p>", block.group(1), flags=re.S)]


def line_of(page):
    found = re.search(r'<p class="line" id="line">(.*?)</p>', page, flags=re.S)
    return html.unescape(found.group(1)).strip() if found else ""


def titled(page, tag):
    found = re.search(rf'<{tag}[^>]*>(.*?)</{tag}>', page, flags=re.S)
    return html.unescape(re.sub(r"<[^>]+>", "", found.group(1))).strip() if found else ""


def assert_clean_visible(page, where=""):
    for line in visible_lines(page):
        assert not RULE_CODE.search(line), f"{where}: rule code in {line!r}"
        assert not NUMBER_CODE.search(line), f"{where}: number code in {line!r}"
        assert not FILE_PATH.search(line), f"{where}: path or step id in {line!r}"
        assert not MODEL_ID.search(line), f"{where}: model id in {line!r}"


# ---- run folder fixtures ------------------------------------------------------------------------

def make_run(root):
    rf.RunFolder.create(root, run="run-1", title="Signature talk (100 slides)")
    return root


def token_expires(root, token):
    kept = json.loads((root / d.TOKENS_FILE).read_text(encoding="utf-8"))
    return kept[hashlib.sha256(token.encode("utf-8")).hexdigest()]["expires_at"]


PICTURE_FIX = {
    "question": "Slide 14 keeps spelling 'Blueprint' wrong. What should I do?",
    "choices": [
        {"key": "A", "label": "Use this one, it is close enough", "image": "renders/slide-014-try3.png"},
        {"key": "B", "label": "Try again"},
        {"key": "C", "label": "Let me change the words on this slide"},
    ],
    "recommended": "A",
}


def open_picture_fix(book, blocked=BLOCKED, **kw):
    return book.open("picture_fix", blocked, PICTURE_FIX["question"], PICTURE_FIX["choices"],
                     recommended="A", blocks=[blocked], **kw)


# =================================================================================================
# U25-AT29  One decision everywhere; first answer wins; page works with no session
# =================================================================================================


def test_u25_at29_open_answer_once_and_every_place_shows_already_answered(tmp_path):
    """Session open and idle: nothing in the session is touched. The page and the
    box share one decision shape; one answer wins; every other place says
    'Already answered: B.'; the blocked unit goes on to done."""
    root = make_run(tmp_path / "run")
    with rf.RunFolder(root) as folder:
        folder.resume([("deck", BLOCKED)])
        folder.update(state="working")
        book = d.Decisions(folder.path, folder.ledger)
        opened = open_picture_fix(book)
        expires = token_expires(root, opened.token)
        assert folder.ledger.units[BLOCKED]["state"] == "asking"

        # Connected places off the run folder: chat, terminal and card read decisions.jsonl.
        places = {place: d.Decisions(root).current(open_only=True) for place in ("chat", "terminal", "card")}
        assert all(seen == [opened.decision] for seen in places.values())

        # Every worker call below is page/box only: no session endpoint is touched
        # (the claude-nine session is open and idle; no keystroke in it is needed).
        results = run_ops([
            publish(opened.token, opened.decision, expires, pictures={"renders/slide-014-try3.png": PNG}),
            call("GET", f"/d/{opened.token}"),                         # 2 the decision page
            call("GET", f"/api/decisions/{opened.token}", auth=ADMIN),  # 3 the box reads the one shape
            call("POST", f"/d/{opened.token}", form={"choice": "B"}),   # 4 one tap answers
            call("GET", f"/d/{opened.token}"),                         # 5 the page again
            call("GET", f"/api/decisions/{opened.token}", auth=ADMIN),  # 6 the box reads the answer back
            call("POST", f"/api/decisions/{opened.token}/answer", body={"choice": "A"}),  # 7 late answer refused
            publish(opened.token, opened.decision, expires),           # 8 stale re-publish: first answer stays
            call("GET", f"/api/decisions/{opened.token}", auth=ADMIN),  # 9 still B
            {"op": "dump_store"},
        ])
        published, page, box_open, answered_page, page_after, box_answered, late, _, box_after, dumped = results

        # Publish accepted; the one shape is identical in the run folder and in the worker.
        assert published["status"] == 200 and published["json"]["state"] == "open"
        assert box_open["status"] == 200 and box_open["json"]["decision"] == opened.decision
        assert published["json"]["id"] == "picture_fix"

        # The decision page: big choice buttons, one Recommended, picture as a
        # picture (data url, never the run-folder path), typed answer allowed.
        assert page["status"] == 200
        text = page["text"]
        lines = visible_lines(text)
        assert PICTURE_FIX["question"] in lines
        assert all(c["label"] in lines for c in PICTURE_FIX["choices"])
        assert text.count('class="tag">Recommended</span>') == 1
        choice_a = re.search(r'<button[^>]*value="A"[^>]*>.*?</button>', text, flags=re.S).group(0)
        assert "Recommended" in choice_a and PNG in choice_a and 'alt=""' in choice_a
        assert "renders/slide-014-try3.png" not in text, "the run-folder path is never shown to the person"
        assert f'action="/d/{opened.token}"' in text and 'name="choice"' in text and 'name="typed"' in text
        assert "15 minutes" in text, "the pick-for-me time comes from auto_pick_after_seconds"
        assert page["assetsCalled"] is False
        assert_clean_visible(text, "decision page open")

        # Answer in one place: one tap on B. The page now says Already answered: B.
        assert answered_page["status"] == 200
        assert "Already answered: B." in answered_page["text"]
        assert 'name="choice"' not in answered_page["text"], "no live buttons once answered"
        assert "Already answered: B." in visible_lines(page_after["text"])
        assert_clean_visible(answered_page["text"], "decision page answered")

        # The box reads the answer back with where it came from.
        rec = box_answered["json"]["decision"]
        assert rec["state"] == "answered" and rec["answer"] == "B"
        assert rec["answered_by"] == "person" and rec["answered_from"] == "page"
        assert rec["answered_at"] and rec["answered_at"].endswith("Z")
        assert box_after["json"]["decision"]["answer"] == "B", "a stale publish never replaces the first answer"

        # A later answer from the page's JSON API is refused with the same line.
        assert late["status"] == 409
        assert late["json"]["status"] == "already_answered"
        assert late["json"]["text"] == "Already answered: B."

        # The token is 32 random bytes (43 url-safe chars) and only its SHA-256 is kept.
        assert len(opened.token) == 43 and len(base64.urlsafe_b64decode(opened.token + "=")) == 32
        digest = hashlib.sha256(opened.token.encode("utf-8")).hexdigest()
        assert f"decisions/{digest}.json" in dumped["keys"]
        assert all(opened.token not in key for key in dumped["keys"])
        assert all(opened.token not in value for value in dumped["texts"])

        # The box applies the page's answer to the run folder (same call the runner uses).
        applied = d.Decisions(root).answer_by_token(opened.token, rec["answer"], answered_from=rec["answered_from"])
        assert applied["state"] == "answered" and applied["answer"] == "B" and applied["answered_from"] == "page"

        # Every other connected place now shows the same line; the first answer wins.
        for place in ("chat", "terminal", "card"):
            with pytest.raises(d.AlreadyAnswered) as blocked_answer:
                d.Decisions(root).answer("picture_fix", BLOCKED, "A", answered_from=place)
            assert str(blocked_answer.value) == "Already answered: B."
            assert blocked_answer.value.decision["answer"] == "B"
        assert sum(1 for line in (root / d.DECISIONS_FILE).read_bytes().splitlines()
                   if json.loads(line)["state"] == "answered") == 1

        # The blocked unit goes on: tick logs the answer, the unit is ready, then done.
        book.tick()
        lines = ledger_module.read_lines(root / "ledger.jsonl")
        answered_events = [line for line in lines if line["event"] == "decision_answered"]
        assert len(answered_events) == 1 and answered_events[0]["answer"] == "B"
        assert folder.ledger.units[BLOCKED]["state"] == "ready"
        assert d.waiting_units(book.current()) == set()
        folder.write("renders/slide-014.png", "picture")
        folder.ledger.send("done", "deck", BLOCKED, file="renders/slide-014.png")
        folder.tick()
        assert folder.ledger.is_done(BLOCKED)
        assert json.loads((root / "units.json").read_text())["units"][BLOCKED]["state"] == "done"


def test_u25_at29_session_closed_page_still_answers_and_blocked_unit_goes_on(tmp_path):
    """With the session and runner closed, the decision page alone takes the
    answer; when the runner comes back the blocked unit goes on to done."""
    root = make_run(tmp_path / "run")
    with rf.RunFolder(root) as folder:
        folder.resume([("deck", BLOCKED)])
        folder.update(state="working")
        opened = d.Decisions(folder.path, folder.ledger).open(
            "copy_fix", BLOCKED, "Which words should slide 14 use?",
            [{"key": "A", "label": "Use this version"}, {"key": "B", "label": "Try again"}],
            recommended="A", blocks=[BLOCKED])
        expires = token_expires(root, opened.token)
    # Runner closed: only the worker and its token are in play.
    results = run_ops([
        publish(opened.token, opened.decision, expires),
        call("POST", f"/d/{opened.token}", form={"choice": "B"}),
        call("GET", f"/api/decisions/{opened.token}", auth=ADMIN),
    ])
    assert results[0]["status"] == 200
    assert results[1]["status"] == 200 and "Already answered: B." in results[1]["text"]
    rec = results[2]["json"]["decision"]
    assert rec["answer"] == "B" and rec["answered_from"] == "page"
    # The runner starts again: it applies the page answer and the unit finishes.
    with rf.RunFolder(root) as folder:
        book = d.Decisions(root, folder.ledger)
        assert book.answer_by_token(opened.token, rec["answer"], answered_from="page")["answer"] == "B"
        book.tick()
        assert folder.ledger.units[BLOCKED]["state"] == "ready"
        folder.write("copy/slide-014.json", "{}")
        folder.ledger.send("done", "deck", BLOCKED, file="copy/slide-014.json")
        folder.tick()
        assert folder.ledger.is_done(BLOCKED)
        assert json.loads((root / "units.json").read_text())["units"][BLOCKED]["state"] == "done"


def test_u25_at29_answered_elsewhere_page_shows_already_answered(tmp_path):
    """Answered in chat first: the box publishes the answered record; the page
    shows 'Already answered: B.' and offers no buttons."""
    root = make_run(tmp_path / "run")
    with rf.RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        opened = book.open("copy_fix", "copy/slide-003", "Which words should slide 3 use?",
                           [{"key": "A", "label": "Use this version"}, {"key": "B", "label": "Try again"}],
                           recommended="A", blocks=["copy/slide-003"])
        expires = token_expires(root, opened.token)
        answered = book.answer("copy_fix", "copy/slide-003", "B", answered_from="chat")
        results = run_ops([
            publish(opened.token, answered, expires),
            call("GET", f"/d/{opened.token}"),
            publish(opened.token, opened.decision, expires),  # stale open record must not reopen it
            call("GET", f"/d/{opened.token}"),
        ])
        assert results[0]["status"] == 200
        for page in (results[1], results[3]):
            assert page["status"] == 200
            assert "Already answered: B." in page["text"]
            assert 'name="choice"' not in page["text"], "answered elsewhere: no live buttons"
            assert_clean_visible(page["text"], "decision page answered elsewhere")


def test_u25_at29_progress_page_shows_the_same_open_decision(tmp_path):
    """The progress page at /s/<token> is a connected place too: it shows the
    open decision in the same shape, answers through the same link, and then
    shows the same one line."""
    root = make_run(tmp_path / "run")
    with rf.RunFolder(root) as folder:
        opened = d.Decisions(folder.path, folder.ledger).open(
            "picture_fix", BLOCKED, PICTURE_FIX["question"], PICTURE_FIX["choices"],
            recommended="A", blocks=[BLOCKED])
        expires = token_expires(root, opened.token)
    snapshot = {
        "run": "run-1", "title": "Signature talk (100 slides)", "state": "working_and_waiting_on_you",
        "units": {BLOCKED: {"state": "asking"}},
        "decisions": [{"token": opened.token, "decision": opened.decision}],
    }
    results = run_ops([
        {"op": "mint_and_complete", "as": "s"},
        publish(opened.token, opened.decision, expires),
        push_progress("{{s}}", **snapshot),
        call("GET", "/s/{{s}}"),
        call("POST", f"/d/{opened.token}", form={"choice": "B"}),
        call("GET", "/s/{{s}}"),  # snapshot still says open: the page answer is the truth
        call("GET", "/api/sessions/{{s}}/progress"),
    ])
    assert results[0]["status"] == 200 and results[1]["status"] == 200 and results[2]["status"] == 200
    page = results[3]
    assert page["status"] == 200 and page["assetsCalled"] is False
    assert PICTURE_FIX["question"] in visible_lines(page["text"])
    assert 'class="tag">Recommended</span>' in page["text"]
    assert f'action="/d/{opened.token}"' in page["text"]
    assert "I am building it, and I need one answer from you." in visible_lines(page["text"])
    assert_clean_visible(page["text"], "progress page with open decision")
    assert results[4]["status"] == 200 and "Already answered: B." in results[4]["text"]
    after = results[5]["text"]
    assert "Already answered: B." in visible_lines(after)
    assert f'action="/d/{opened.token}"' not in after, "no live choice form after the answer"
    progress = results[6]["json"]
    assert progress["status"] == "ok"
    assert progress["decisions"][0]["decision"]["state"] == "answered"
    assert progress["decisions"][0]["decision"]["answer"] == "B"


# =================================================================================================
# 04 Part 4 token rules on the worker side
# =================================================================================================


def test_u25_tokens_shape_expiry_retire_and_first_answer_race(tmp_path):
    root = make_run(tmp_path / "run")
    now = datetime.now().astimezone()
    old = now - timedelta(days=8)
    with rf.RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        live = open_picture_fix(book)
        live_expires = token_expires(root, live.token)
        stale = book.open("copy_fix", "copy/slide-001", "Which words?",
                          [{"key": "A", "label": "Use this"}, {"key": "B", "label": "Try again"}], "A",
                          blocks=["copy/slide-001"], now=old)
        stale_expires = token_expires(root, stale.token)
        retire = book.open("copy_fix", "copy/slide-002", "Which words?",
                           [{"key": "A", "label": "Use this"}, {"key": "B", "label": "Try again"}], "A",
                           blocks=["copy/slide-002"])
        retire_expires = token_expires(root, retire.token)
    results = run_ops([
        publish(live.token, live.decision, live_expires),
        publish(stale.token, stale.decision, stale_expires),
        publish(retire.token, retire.decision, retire_expires),
        publish(retire.token, retire.decision, retire_expires, retired=True),
        # bad token shapes are refused and the page never shows raw errors
        call("GET", "/d/not-a-token"),
        call("GET", "/d/" + "a" * 43),
        call("GET", "/d/" + "0" * 32),
        call("POST", f"/d/{live.token}", form={"typed": ""}),  # empty answer -> one answer not saved
        # the stale link is over seven days old
        call("GET", f"/d/{stale.token}"),
        call("POST", f"/d/{stale.token}", form={"choice": "A"}),
        call("GET", f"/api/decisions/{stale.token}", auth=ADMIN),
        # the retired link is stopped
        call("GET", f"/d/{retire.token}"),
        call("POST", f"/d/{retire.token}", form={"choice": "A"}),
        # publish needs box auth; a missing bearer cannot open or overwrite
        publish(live.token, live.decision, live_expires, auth=None),
        # six answers at once: one wins, the rest say Already answered: <winner>.
        {"op": "race_answers", "token": live.token, "choices": ["A", "B", "C", "A", "B", "C"]},
        call("GET", f"/api/decisions/{live.token}", auth=ADMIN),
        call("GET", f"/d/{live.token}"),
    ])
    assert results[0]["status"] == 200 and results[1]["status"] == 200 and results[2]["status"] == 200
    assert results[3]["status"] == 200  # retired accepted
    assert results[4]["status"] == 404 and "This link has stopped working." in results[4]["text"]
    assert results[5]["status"] == 404 and results[6]["status"] == 404
    assert 'name="choice"' not in results[5]["text"] and "What happened:" in results[5]["text"]
    # empty answer: one answer not saved, in the U40 words, and the question is still there to answer
    assert results[7]["status"] == 400
    assert message_lines(results[7]["text"]) == e.show_error("E21").text.splitlines()
    assert 'name="choice"' in results[7]["text"]
    # over 7 days: stopped, cannot be answered, and the record never flips
    assert results[8]["status"] == 410 and "This link has stopped working." in results[8]["text"]
    assert results[9]["status"] == 410 and "This link has stopped working." in results[9]["text"]
    assert results[10]["status"] == 200 and results[10]["json"]["decision"]["state"] == "open"
    # retired (the question was opened again): stopped too
    assert results[11]["status"] == 410 and "This link has stopped working." in results[11]["text"]
    assert results[12]["status"] == 410
    assert results[13]["status"] == 401
    # the race: exactly one answer, everyone else told the same answer
    race = results[14]
    winners = [r for r in race if r["status"] == 200]
    assert len(winners) == 1 and winners[0]["json"]["status"] == "answered"
    winner = winners[0]["choice"]
    for row in race:
        if row is winners[0]:
            continue
        assert row["status"] == 409 and row["json"]["status"] == "already_answered"
        assert row["json"]["text"] == f"Already answered: {winner}."
        assert row["json"]["answer"] == winner
    final = results[15]["json"]["decision"]
    assert final["state"] == "answered" and final["answer"] == winner and final["answered_from"] == "page"
    assert f"Already answered: {winner}." in visible_lines(results[16]["text"])
    for page in (results[4], results[7], results[8], results[11], results[16]):
        assert_clean_visible(page["text"], "token rules page")
        assert "E21" not in page["text"] and "answer_not_saved" not in page["text"]


def test_u25_typing_an_answer_is_allowed_only_when_the_decision_allows_it(tmp_path):
    root = make_run(tmp_path / "run")
    with rf.RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        typed_ok = book.open("copy_fix", "copy/slide-001", "Which words?",
                             [{"key": "A", "label": "Use this"}, {"key": "B", "label": "Try again"}], "A",
                             blocks=["copy/slide-001"])
        typed_no = book.open("picture_fix", "copy/slide-002", "Which one?",
                             [{"key": "A", "label": "Use this one"}], "A", allow_typed_answer=False,
                             blocks=["copy/slide-002"])
        exp_ok = token_expires(root, typed_ok.token)
        exp_no = token_expires(root, typed_no.token)
    results = run_ops([
        publish(typed_ok.token, typed_ok.decision, exp_ok),
        publish(typed_no.token, typed_no.decision, exp_no),
        call("POST", f"/d/{typed_no.token}", form={"typed": "let me explain"}),
        call("GET", f"/d/{typed_no.token}"),
        call("POST", f"/d/{typed_ok.token}", form={"typed": "Use these exact words"}),
        call("GET", f"/d/{typed_ok.token}"),
    ])
    # typed answer refused where allow_typed_answer is false; no typed box was even shown
    assert 'name="typed"' not in results[1]["text"]
    assert results[2]["status"] == 400
    assert message_lines(results[2]["text"]) == e.show_error("E21").text.splitlines()
    assert results[3]["status"] == 200 and "Already answered" not in results[3]["text"]
    # typed answer taken where allowed, and it is the recorded answer
    assert results[4]["status"] == 200
    assert "Already answered: Use these exact words." in visible_lines(results[5]["text"])


# =================================================================================================
# U25-AT48  errors in plain words, from the one message file
# =================================================================================================

def _grade(text):
    try:
        import textstat
        return textstat.flesch_kincaid_grade(text)
    except ImportError:
        return _fallback_grade(text)


def _syllables(word):
    word = re.sub(r"[^a-z]", "", word.lower())
    if not word:
        return 0
    if len(word) <= 3:
        return 1
    word = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", word)
    word = re.sub(r"^y", "", word)
    return max(1, len(re.findall(r"[aeiouy]{1,2}", word)))


def _fallback_grade(text):
    sentences = [p for p in re.split(r"[.!?]+", text) if re.search(r"[A-Za-z0-9]", p)]
    words = re.findall(r"[A-Za-z0-9]+", text)
    if not sentences or not words:
        return 0.0
    syllables = sum(_syllables(word) for word in words)
    return 0.39 * (len(words) / len(sentences)) + 11.8 * (syllables / len(words)) - 15.59


def _cases():
    for row in MESSAGES:
        yield row, None
        for variant in sorted((row.get("variants") or {}).keys()):
            yield row, variant


def test_u25_at48a_every_message_has_three_parts_and_ends_with_a_next_step(tmp_path):
    assert len(MESSAGES) == 25
    for row, variant in _cases():
        shown = e.show_error(row["code"], run_dir=tmp_path, variant=variant)
        lines = shown.text.splitlines()
        assert len(lines) == 4 and lines[3].startswith(LABELS[3])
        assert [line.split(": ", 1)[0] + ": " for line in lines] == LABELS
        assert shown.text.endswith(shown.next_step)
        assert shown.next_step.strip().lower() not in {"nothing", "nothing.", "done", "ok"}
        assert "{" not in shown.text and "}" not in shown.text


def test_u25_at48b_every_message_scores_grade_5_9_or_lower(tmp_path):
    for row, variant in _cases():
        shown = e.show_error(row["code"], run_dir=tmp_path, variant=variant)
        score = _grade(shown.text)
        assert score <= 5.9, f"{row['code']} {variant} scored grade {score:.2f}"
    assert _grade("The aforementioned methodological framework demonstrates considerable interdisciplinary "
                  "complexity throughout organizational infrastructures and necessitates rigorous systematic "
                  "evaluation.") > 5.9


def test_u25_at48c_worker_pages_and_messages_carry_no_codes_paths_or_model_ids(tmp_path):
    assert len(MESSAGES) == 25
    for row, variant in _cases():
        shown = e.show_error(row["code"], run_dir=tmp_path, variant=variant)
        for line in shown.text.splitlines():
            assert not RULE_CODE.search(line), line
            assert not NUMBER_CODE.search(line), line
            assert not FILE_PATH.search(line), line
            assert not MODEL_ID.search(line), line
            assert row["code"] not in line and row["key"] not in line and row["name"] not in line

    root = make_run(tmp_path / "run")
    with rf.RunFolder(root) as folder:
        opened = open_picture_fix(d.Decisions(folder.path, folder.ledger))
        expires = token_expires(root, opened.token)
    results = run_ops([
        {"op": "mint_and_complete", "as": "s"},
        publish(opened.token, opened.decision, expires, pictures={"renders/slide-014-try3.png": PNG}),
        call("GET", f"/d/{opened.token}"),                       # open page
        call("POST", f"/d/{opened.token}", form={"choice": "B"}),
        call("GET", f"/d/{opened.token}"),                       # answered page
        call("GET", "/d/not-a-token"),                           # stopped link page
        # progress page carrying bars, files, an open decision and one error
        push_progress("{{s}}", title="Signature talk (100 slides)", state="working",
                      units={"copy/slide-001": {"state": "done"}, "picture/slide-014": {"state": "asking"}},
                      files=[{"what": "PowerPoint"}, {"what": "Sales page"}],
                      decisions=[{"token": opened.token, "decision": opened.decision}],
                      error={"code": "E01"}),
        call("GET", "/s/{{s}}"),
        push_progress("{{s}}", title="Signature talk (100 slides)", state="done",
                      units={"copy/slide-001": {"state": "done"}},
                      files=[{"what": "PowerPoint"}], decisions=[]),
        call("GET", "/s/{{s}}"),
    ])
    for page in (results[2], results[4], results[5], results[7], results[9]):
        assert_clean_visible(page["text"], "person-visible page")
    for page in (results[2], results[4], results[5]):
        assert "renders/slide-014-try3.png" not in page["text"]
    assert "Copy 1/1" in results[7]["text"] and "Pictures 0/1" in results[7]["text"]


def test_u25_at48de_forcing_each_of_the_25_errors_shows_the_message_logs_it_and_run_goes_on(tmp_path):
    root = make_run(tmp_path / "run")
    names = [f"copy/slide-{i:03d}" for i in range(1, 26)]
    ops = [{"op": "mint_and_complete", "as": "s"}]
    for row in MESSAGES:
        ops.append(push_progress("{{s}}", title="A small talk", state="working",
                                 units={}, files=[], decisions=[], error={"code": row["code"]}))
        ops.append(call("GET", "/s/{{s}}"))
    results = run_ops(ops)

    log_path = root / e.LOG_FILE
    with rf.RunFolder(root) as folder:
        folder.resume([("deck", name) for name in names])
        folder.update(state="working")
        for i, row in enumerate(MESSAGES, 1):
            page = results[2 * i]
            assert page["status"] == 200, row["code"]
            detail = f"forced failure for {row['key']}: raw provider reply and stack detail"
            shown = e.show_error(row["code"], detail=detail, run_dir=root, place="page")
            assert shown.logged
            assert message_lines(page["text"]) == shown.text.splitlines(), row["code"]
            visible = "\n".join(visible_lines(page["text"]))
            assert detail not in visible and row["code"] not in visible and row["key"] not in visible
            assert row["name"] not in visible
            assert_clean_visible(page["text"], f"forced error {row['code']}")
            # the log line carries the code and the full detail beside the message shown
            line = json.loads(log_path.read_text(encoding="utf-8").splitlines()[-1])
            assert line["code"] == row["code"] and line["key"] == row["key"]
            assert line["detail"] == detail and line["message"] == shown.text and line["place"] == "page"
            assert row["code"] in log_path.read_text(encoding="utf-8").splitlines()[-1]
            # the run is not dead: the next unit starts, writes its file and is done
            assert json.loads((root / "RUN.json").read_text(encoding="utf-8"))["state"] == "working"
            name = names[i - 1]
            file = f"copy/slide-{i:03d}.json"
            folder.ledger.send("started", "deck", name)
            folder.write(file, json.dumps({"slide": i}))
            folder.ledger.send("done", "deck", name, file=file)
            folder.tick()
            assert folder.ledger.is_done(name)
        folder.update(state="done")
    assert len((root / e.LOG_FILE).read_text(encoding="utf-8").splitlines()) == 25
    assert json.loads((root / "RUN.json").read_text(encoding="utf-8"))["state"] == "done"


def test_u25_worker_renders_every_variant_and_placeholder_like_errors_py(tmp_path):
    cases = []
    for row in MESSAGES:
        for variant in sorted((row.get("variants") or {}).keys()):
            cases.append((row["code"], variant, None))
    cases.append(("E08", None, {"amount": "two big files"}))
    cases.append(("E14", None, {"name": "another maker"}))
    cases.append(("E18", None, {"amount": "forty dollars"}))
    cases.append(("not-a-known-error", None, None))
    cases.append((None, None, None))
    ops = [{"op": "mint_and_complete", "as": "s"}]
    for code, variant, fields in cases:
        err = {"code": code}
        if variant:
            err["variant"] = variant
        if fields:
            err["fields"] = fields
        ops.append(push_progress("{{s}}", title="A small talk", state="working", error=err))
        ops.append(call("GET", "/s/{{s}}"))
    results = run_ops(ops)
    for i, (code, variant, fields) in enumerate(cases, 1):
        page = results[2 * i]
        shown = e.show_error(code, fields=fields, run_dir=tmp_path, variant=variant)
        assert message_lines(page["text"]) == shown.text.splitlines(), (code, variant, fields)
        assert_clean_visible(page["text"], f"variant {code} {variant}")


def test_u25_decision_page_save_failure_shows_e21_and_retry_succeeds(tmp_path):
    root = make_run(tmp_path / "run")
    with rf.RunFolder(root) as folder:
        opened = open_picture_fix(d.Decisions(folder.path, folder.ledger))
        expires = token_expires(root, opened.token)
    results = run_ops([
        publish(opened.token, opened.decision, expires),
        {"op": "fail_decision_put_once"},
        call("POST", f"/d/{opened.token}", form={"choice": "B"}),
        call("POST", f"/d/{opened.token}", form={"choice": "B"}),
        call("GET", f"/api/decisions/{opened.token}", auth=ADMIN),
    ])
    failed = results[2]
    assert failed["status"] == 503
    assert message_lines(failed["text"]) == e.show_error("E21").text.splitlines()
    assert 'name="choice"' in failed["text"], "the question stays up so the person can tap Save again"
    assert_clean_visible(failed["text"], "save failure page")
    assert results[3]["status"] == 200 and "Already answered: B." in results[3]["text"]
    assert results[4]["json"]["decision"]["answer"] == "B" and results[4]["json"]["decision"]["answered_from"] == "page"


# =================================================================================================
# U25-AT53  A fake 100-slide run: card, progress page and terminal line agree with the ledger
# =================================================================================================


def _hundred_slide_units():
    units, done = [], []
    for i in range(1, 101):
        n = f"{i:03d}"
        units += [("deck", f"copy/slide-{n}"), ("deck", f"prompt/slide-{n}"), ("deck", f"picture/slide-{n}"),
                  ("speech", f"script/slide-{n}"), ("video", f"clip/slide-{n}")]
        if i <= 62:
            done.append(("deck", f"picture/slide-{n}", f"renders/slide-{n}.png"))
        done += [("deck", f"copy/slide-{n}", f"copy/slide-{n}.json"),
                 ("deck", f"prompt/slide-{n}", f"prompts/slide-{n}.txt"),
                 ("speech", f"script/slide-{n}", f"speech/slide-{n}.txt")]
    for unit, lane, file, finished in (
        ("install/sales", "sales_page", "pages/sales-install.json", True),
        ("install/checkout", "checkout_page", "pages/checkout-install.json", True),
        ("install/vsl", "vsl_page", "pages/vsl-install.json", False),
    ):
        units.append((lane, unit))
        if finished:
            done.append((lane, unit, file))
    return units, done


def _ledger_bars(ledger_units, is_done):
    """The ledger's own numbers, independent of units.json."""
    counts = {label: [0, 0] for label in unit_api.BARS.values()}
    for name, rec in ledger_units.items():
        label = unit_api.BARS.get(name.split("/")[0])
        if not label:
            continue
        counts[label][1] += 1
        if rec["state"] == "done" and is_done(name):
            counts[label][0] += 1
    return [{"label": label, "done": done, "total": total}
            for label, (done, total) in counts.items() if total]


def _terminal_line(title, bars):
    return "   ".join([title] + [f"{bar['label']} {bar['done']}/{bar['total']}" for bar in bars])


def _parse_line(line):
    parts = [part.strip() for part in line.split("   ")]
    title = parts[0]
    bars = []
    for part in parts[1:]:
        label, counts = part.rsplit(" ", 1)
        done, total = counts.split("/")
        bars.append({"label": label, "done": int(done), "total": int(total)})
    return title, bars


def test_u25_at53_fake_100_slide_run_numbers_agree_at_the_same_moment(tmp_path):
    """One fake 100-slide run, two moments. At each moment the progress page at
    /s/<token>, the card numbers (unit_api.bars over units.json) and the
    terminal line (03 section 7) equal the ledger's numbers, and no line a
    person can see carries a step id, rule code or path."""
    root = make_run(tmp_path / "run-100")
    units, done = _hundred_slide_units()
    with rf.RunFolder(root) as folder:
        folder.resume(units)
        folder.update(state="working")
        for lane, unit, file in done:
            folder.write(file, json.dumps({"unit": unit}))
            folder.ledger.send("done", lane, unit, file=file)
        folder.tick()
        run = json.loads((root / "RUN.json").read_text(encoding="utf-8"))
        title = run["title"]
        assert title == "Signature talk (100 slides)"

        moments = []
        # moment 1: 62 pictures done; moment 2: a 63rd picture lands
        for moment in (1, 2):
            if moment == 2:
                unit = "picture/slide-063"
                folder.write("renders/slide-063.png", "{}")
                folder.ledger.send("done", "deck", unit, file="renders/slide-063.png")
                folder.tick()
            units_now = json.loads((root / "units.json").read_text(encoding="utf-8"))["units"]
            ledger_bars = _ledger_bars(folder.ledger.units, folder.ledger.is_done)
            card_bars = unit_api.bars(units_now)
            assert card_bars == ledger_bars
            out = run_ops([
                {"op": "mint_and_complete", "as": "s"},
                {"op": "mint_open", "as": "o"},
                push_progress("{{s}}", run=run["run"], title=title, state="working",
                              units=units_now, files=[{"what": "PowerPoint"}, {"what": "Sales page"}],
                              decisions=[]),
                call("GET", "/s/{{s}}", assets=True),
                call("GET", "/api/sessions/{{s}}/progress"),
                call("GET", "/s/{{o}}", assets=True),  # before Submit: still the interview page
                {"op": "dump_store"},
            ])
            assert out[0]["status"] == 200 and out[1]["status"] == 201 and out[2]["status"] == 200
            page = out[3]
            assert page["status"] == 200 and page["assetsCalled"] is False, "after Submit the same link is the progress page"
            assert out[5]["assetsCalled"] is True and out[5]["text"] == "INDEX_HTML"
            session_digest = hashlib.sha256(out[0]["token"].encode("utf-8")).hexdigest()
            assert f"progress/{session_digest}.json" in out[6]["keys"]
            assert all(out[0]["token"] not in key for key in out[6]["keys"] if key.startswith("progress/"))
            moments.append((moment, units_now, ledger_bars, card_bars, page, out[4]["json"], title))

        # After Submit with no snapshot yet: the same link shows 'Building now.', not the interview page.
        fresh = run_ops([
            {"op": "mint_and_complete", "as": "c"},
            call("GET", "/s/{{c}}", assets=True),
        ])
        assert fresh[1]["status"] == 200 and fresh[1]["assetsCalled"] is False
        assert "Building now." in visible_lines(fresh[1]["text"])

    # Before Submit the same link is still the interview page (ASSETS): checked in the ops above.

    def expected_bar(ledger_bars, label):
        return next(bar for bar in ledger_bars if bar["label"] == label)

    for moment, units_now, ledger_bars, card_bars, page, progress, title in moments:
        text = page["text"]
        shown_line = line_of(text)
        shown_title, shown_bars = _parse_line(shown_line)
        assert shown_title == title
        # card == progress page == ledger's numbers at this moment
        assert shown_bars == card_bars == ledger_bars == progress["bars"]
        # terminal line (03 section 7 format) equals the page line and the ledger
        terminal = _terminal_line(title, ledger_bars)
        assert shown_line == terminal
        # the exact numbers of the fake run
        pictures = expected_bar(ledger_bars, "Pictures")
        assert (pictures["done"], pictures["total"]) == (61 + moment, 100), pictures
        assert expected_bar(ledger_bars, "Copy") == {"label": "Copy", "done": 100, "total": 100}
        assert expected_bar(ledger_bars, "Prompts") == {"label": "Prompts", "done": 100, "total": 100}
        assert expected_bar(ledger_bars, "Speech") == {"label": "Speech", "done": 100, "total": 100}
        assert expected_bar(ledger_bars, "Video") == {"label": "Video", "done": 0, "total": 100}
        assert expected_bar(ledger_bars, "Pages") == {"label": "Pages", "done": 2, "total": 3}
        assert [bar["label"] for bar in shown_bars] == ["Copy", "Prompts", "Pictures", "Speech", "Video", "Pages"]
        # same numbers through the JSON refresh and the visible page
        assert progress["title"] == title and progress["state"] == "working"
        assert "I am building it." in visible_lines(text)
        assert "PowerPoint" in visible_lines(text) and "Sales page" in visible_lines(text)
        # nothing a person sees names a unit, a rule code, a number code or a path
        assert_clean_visible(text, f"progress page moment {moment}")
        for name in units_now:
            assert name not in text and name.split("/")[1] not in visible_lines(text)
        for visible in (text, json.dumps(progress)):
            for needle in ("picture/slide-", "copy/slide-", "renders", "delivery/", "AF-", "P4-"):
                assert needle not in visible, f"{needle!r} leaked"


def test_u25_progress_second_company_box_refused_nothing_written_right_box_ok():
    """Walk-W3 D5 / QC Q2: a valid box of another company that knows a session
    token cannot write that session's progress; its own box still can."""
    def sha(text):
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    tokens = json.dumps({
        "install-test": {"sha256": sha("right-box-tok"), "company_id": "acme"},
        "install-other": {"sha256": sha("other-box-tok"), "company_id": "someone-else"},
    })
    results = run_ops([
        {"op": "mint_and_complete", "as": "s"},
        {"op": "set_box_tokens", "value": tokens},
        call("POST", "/api/progress", auth="other-box-tok",
             body={"token": "{{s}}", "title": "Foreign title", "state": "working", "units": {}}),
        call("GET", "/api/sessions/{{s}}/progress"),
        {"op": "dump_store"},
        call("POST", "/api/progress", auth="right-box-tok",
             body={"token": "{{s}}", "title": "My title", "state": "working", "units": {}}),
        call("GET", "/api/sessions/{{s}}/progress"),
    ])
    assert results[2]["status"] == 403, results[2]
    assert results[3]["json"]["title"] == "Your presentation", "the refused post wrote nothing"
    assert not [key for key in results[4]["keys"] if key.startswith("progress/")]
    assert results[5]["status"] == 200, results[5]
    assert results[6]["json"]["title"] == "My title"


def _decision_record(dumped):
    rows = [(key, json.loads(text)) for key, text in zip(dumped["keys"], dumped["texts"])
            if key.startswith("decisions/")]
    assert len(rows) == 1
    return rows[0][1]


def test_u25_decision_second_company_box_refused_overwrite_and_read_right_box_ok(tmp_path):
    """QC Q2 for decisions: the publishing box's company/installation, taken from
    its verified token (never the body), scope later box publishes and box reads.
    The person's page keeps answering with its page token and no id is shown."""
    def sha(text):
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    root = make_run(tmp_path / "run")
    with rf.RunFolder(root) as folder:
        opened = open_picture_fix(d.Decisions(folder.path, folder.ledger))
        expires = token_expires(root, opened.token)
    tokens = json.dumps({
        "install-dec-a": {"sha256": sha("box-a-tok"), "company_id": "co-dec-a"},
        "install-dec-b": {"sha256": sha("box-b-tok"), "company_id": "co-dec-b"},
    })
    updated = dict(opened.decision, question="Updated question from my box?")
    foreign = dict(opened.decision, question="Foreign overwrite?")
    results = run_ops([
        {"op": "set_box_tokens", "value": tokens},                                  # 0
        call("POST", "/api/decisions", auth="box-a-tok", body={                      # 1 spoofed ids in body
            "token": opened.token, "decision": opened.decision, "expires_at": expires,
            "company_id": "co-dec-b", "installation_id": "install-dec-b"}),
        {"op": "dump_store"},                                                        # 2
        publish(opened.token, foreign, expires, auth="box-b-tok"),                   # 3 foreign overwrite
        call("GET", f"/api/decisions/{opened.token}", auth="box-b-tok"),             # 4 foreign read
        call("GET", f"/api/decisions/{opened.token}", auth="box-a-tok"),             # 5 right box read
        {"op": "dump_store"},                                                        # 6
        publish(opened.token, updated, expires, auth="box-a-tok"),                   # 7 right box re-publish
        call("GET", f"/api/decisions/{opened.token}", auth="box-a-tok"),             # 8
        call("GET", f"/d/{opened.token}"),                                           # 9 person page
        call("POST", f"/d/{opened.token}", form={"choice": "B"}),                    # 10 person answers
        call("GET", f"/d/{opened.token}"),                                           # 11
        call("POST", f"/d/{opened.token}", form={"choice": "A"}),                    # 12 second answer, page
        call("POST", f"/api/decisions/{opened.token}/answer", body={"choice": "A"}),  # 13 second answer, JSON
        call("GET", f"/api/decisions/{opened.token}", auth="box-a-tok"),             # 14
    ])
    refused = {"status": "error", "error": "box token not valid for this installation"}
    assert results[1]["status"] == 200, results[1]
    stored = _decision_record(results[2])
    assert stored["company_id"] == "co-dec-a" and stored["installation_id"] == "install-dec-a", \
        "the stamp comes from the verified token, not the spoofed body fields"
    assert stored["decision"]["question"] == opened.decision["question"]
    assert results[3]["status"] == 403 and results[3]["json"] == refused, results[3]
    assert results[4]["status"] == 403 and results[4]["json"] == refused, results[4]
    assert results[5]["status"] == 200 and results[5]["json"]["decision"]["question"] == opened.decision["question"]
    assert _decision_record(results[6]) == stored, "a refused foreign publish wrote nothing"
    assert results[7]["status"] == 200, results[7]
    assert results[8]["status"] == 200 and results[8]["json"]["decision"]["question"] == updated["question"]
    for needle in ("co-dec-a", "install-dec-a", "co-dec-b", "install-dec-b"):
        assert needle not in results[8]["text"], "box read never shows the stamp"
    assert results[9]["status"] == 200 and updated["question"] in visible_lines(results[9]["text"])
    assert results[10]["status"] == 200 and "Already answered: B." in results[10]["text"]
    assert "Already answered: B." in visible_lines(results[11]["text"])
    assert results[12]["status"] == 200 and "Already answered: B." in results[12]["text"]
    assert results[13]["status"] == 409 and results[13]["json"]["status"] == "already_answered"
    assert results[13]["json"]["answer"] == "B" and results[13]["json"]["text"] == "Already answered: B."
    final = results[14]["json"]["decision"]
    assert final["state"] == "answered" and final["answer"] == "B"
    for page in (results[9], results[10], results[11], results[12]):
        for needle in ("co-dec-a", "install-dec-a", "co-dec-b", "install-dec-b"):
            assert needle not in page["text"], "the person's page never shows the stamp"
        assert_clean_visible(page["text"], "decision page scoped")
    for needle in ("co-dec-a", "install-dec-a", "co-dec-b", "install-dec-b"):
        assert needle not in results[13]["text"], "the page's JSON answer never shows the stamp"


def test_u25_decision_unstamped_record_refused_to_boxes_person_page_still_answers(tmp_path):
    """A record with no box stamp (admin-published here; the shape of a legacy
    record) matches no box: box reads and publishes are refused, admin still
    works, and the person's page answers exactly as before."""
    def sha(text):
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    root = make_run(tmp_path / "run")
    with rf.RunFolder(root) as folder:
        opened = open_picture_fix(d.Decisions(folder.path, folder.ledger))
        expires = token_expires(root, opened.token)
    tokens = json.dumps({
        "install-dec-a": {"sha256": sha("box-a-tok"), "company_id": "co-dec-a"},
    })
    results = run_ops([
        {"op": "set_box_tokens", "value": tokens},                                  # 0
        publish(opened.token, opened.decision, expires),                            # 1 admin publish
        {"op": "dump_store"},                                                        # 2
        call("GET", f"/api/decisions/{opened.token}", auth="box-a-tok"),             # 3 box read
        publish(opened.token, opened.decision, expires, auth="box-a-tok"),          # 4 box publish
        call("GET", f"/api/decisions/{opened.token}", auth=ADMIN),                   # 5 admin read
        call("POST", f"/d/{opened.token}", form={"choice": "B"}),                    # 6 person answers
        call("POST", f"/d/{opened.token}", form={"choice": "A"}),                    # 7 second answer
    ])
    assert results[1]["status"] == 200, results[1]
    stored = _decision_record(results[2])
    assert stored.get("company_id") is None and stored.get("installation_id") is None
    refused = {"status": "error", "error": "box token not valid for this installation"}
    assert results[3]["status"] == 403 and results[3]["json"] == refused, results[3]
    assert results[4]["status"] == 403 and results[4]["json"] == refused, results[4]
    assert results[5]["status"] == 200 and results[5]["json"]["decision"]["state"] == "open"
    assert results[6]["status"] == 200 and "Already answered: B." in results[6]["text"]
    assert results[7]["status"] == 200 and "Already answered: B." in results[7]["text"]

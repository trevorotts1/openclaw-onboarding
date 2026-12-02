"""U1: the script approval is bound to the lyric WORDS, not their bytes.

Re-rendering the same words with section tags, an [End] line or another style
never asks the client again. Changing one word asks exactly once. A client who
wrote their own script can approve it. One "approve" covers script and lyrics,
and the script goes with the ask as a file.

Run: python3 -m pytest -q scripts/core/script_approval/test_word_digest_u1.py
"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
sys.path.insert(0, CORE)
sys.path.insert(0, os.path.join(CORE, "suno_recipe"))
from script_approval import script_approval as SA  # noqa: E402
import suno_recipe as R       # noqa: E402

TITLE = "The Climb"
STORY = [("The world", ["She runs a small shop."]), ("The turn", ["One seed changes it."])]
HOOK = ["I am not sma-a-all", "I ne-ever wa-a-as"]
SHEET = [{"tag": "Intro", "delivery": "spoken", "lines": ["One closed door."]},
         {"tag": "Hook 1", "delivery": "sung", "lines": HOOK},
         {"tag": "Outro", "delivery": "spoken", "lines": ["Get the book. Link below."]},
         {"tag": "End", "delivery": None, "lines": []}]
LYRICS = "\n".join(l for s in SHEET for l in s["lines"])
CLIENT_CHAT = "777000111"


def _ask(run, maker=None):
    SA.request_approval(run, TITLE, STORY, SHEET, LYRICS, maker=maker,
                        context={"conversation_id": CLIENT_CHAT, "channel": "telegram"})


def _approve(run, who=None):
    return SA.handle_reply(run, "approve", TITLE, STORY, SHEET, LYRICS,
                           lambda r, s, h: (s, h, LYRICS), lambda s, h: [], approved_by=who,
                           context={"conversation_id": CLIENT_CHAT, "channel": "telegram"})


def test_the_digest_ignores_tags_end_line_case_punctuation_and_spacing():
    base = SA.lyrics_sha(LYRICS)
    assert SA.lyrics_sha("[Verse]\nONE closed  door!\n\n[Hook]\nI am not sma-a-all\nI ne-ever wa-a-as\n"
                         "[Outro]\nGet the book.   Link below\n[End]") == base
    assert SA.lyrics_sha(LYRICS + " extra") != base
    assert SA.lyric_word_digest is SA.lyrics_sha


def test_a_rerender_with_another_style_id_stays_approved():
    run = tempfile.mkdtemp()
    _ask(run)
    _approve(run)
    rec = SA.record_for(run)
    sha = SA.script_sha(TITLE, STORY, SHEET)
    assert SA.check_script_approval(rec, LYRICS, sha) is None
    seen = 0
    for style in ("soul-ballad", "rnb-flow", "pop-anthem", None):
        try:
            rendered = R.render_lyrics(SHEET, style)
        except Exception:                      # a style this build does not carry
            continue
        seen += 1
        assert "[End]" in rendered and rendered != LYRICS
        assert SA.check_script_approval(rec, rendered, sha) is None, style
    assert seen >= 2


def test_changing_one_word_asks_exactly_once():
    run = tempfile.mkdtemp()
    _ask(run)
    _approve(run)
    rec = SA.record_for(run)
    sha = SA.script_sha(TITLE, STORY, SHEET)
    changed = LYRICS.replace("closed", "open")
    refusal = SA.check_script_approval(rec, changed, sha)
    assert refusal and refusal["reason_code"] == SA.REASON
    # the skill shows the new words ONCE (one ask), the client says approve, done
    edited = [dict(s, lines=[l.replace("closed", "open") for l in s["lines"]]) for s in SHEET]
    r = SA.handle_reply(run, "make it open door", TITLE, STORY, SHEET, LYRICS,
                        lambda rp, st, sh: (st, edited, changed), lambda s, h: [],
                        context={"conversation_id": CLIENT_CHAT, "channel": "telegram"})
    assert r["status"] == "pending" and r["messages"]
    asks = [a for a in SA.AE.open_asks(SA.record_for(run))]
    assert len(asks) == 1
    ok = SA.handle_reply(run, "approve", TITLE, STORY, edited, changed,
                         lambda rp, st, sh: (st, sh, changed), lambda s, h: [],
                         context={"conversation_id": CLIENT_CHAT, "channel": "telegram"})
    assert ok["status"] == "approved"
    assert SA.check_script_approval(SA.record_for(run), changed,
                                    SA.script_sha(TITLE, STORY, edited)) is None


def test_a_script_the_client_wrote_and_approved_is_approved():
    run = tempfile.mkdtemp()
    _ask(run, maker=CLIENT_CHAT)                 # the client is the maker
    _approve(run, who=CLIENT_CHAT)               # and the one approving
    rec = SA.record_for(run)
    assert rec["status"] == "approved"
    assert SA.check_script_approval(rec, LYRICS, SA.script_sha(TITLE, STORY, SHEET)) is None


def test_the_agent_still_cannot_approve_its_own_script():
    run = tempfile.mkdtemp()
    _ask(run, maker="script-agent")
    _approve(run, who="script-agent")
    rec = SA.record_for(run)
    got = SA.check_script_approval(dict(rec, status="approved"), LYRICS,
                                   SA.script_sha(TITLE, STORY, SHEET))
    assert got and got["reason_code"] == SA.SELF_APPROVAL


def test_client_identity_rules():
    rec = {"conversation": {"conversation_id": "abc-chat"}}
    assert SA._is_client_identity(rec, "abc-chat")
    assert SA._is_client_identity({}, "123456789")
    assert SA._is_client_identity({}, "client-7")
    assert not SA._is_client_identity({}, "script-agent")
    assert not SA._is_client_identity({}, "deepseek-v4")


def test_the_ask_carries_the_script_as_a_file_and_one_plain_instruction():
    run = tempfile.mkdtemp()
    msgs = SA.request_approval(run, TITLE, STORY, SHEET, LYRICS)
    path = SA.approval_file_path(run)
    assert path and os.path.getsize(path) > 0
    head = open(path, "rb").read(5)
    assert head == b"%PDF-" or path.endswith(".txt")
    text = "\n".join(msgs)
    assert 'Say "approve"' in text and "file attached" in text
    assert SA.INSTRUCTION == ('Here is your script and song words (file attached). Say "approve" '
                              'if you like it, or tell me what to change.')


def test_an_approval_saved_under_the_old_raw_text_digest_still_counts():
    """A run approved before this update holds the old raw-text digest. When no
    word changed, the client is NOT asked again; when one word changed, once."""
    run = tempfile.mkdtemp()
    _ask(run)
    _approve(run)
    rec = SA.record_for(run)
    sha = SA.script_sha(TITLE, STORY, SHEET)
    new, old = SA.lyrics_sha(LYRICS), SA.legacy_lyrics_sha(LYRICS)
    assert new != old
    # rewrite the record the way the previous version saved it
    import json
    rec["lyrics_sha"] = old
    rec["artifacts"]["lyrics"]["sha256"] = old
    for ev in rec["approvals"]:
        if ev.get("kind") == "lyrics":
            ev["sha256"] = old
    assert SA.check_script_approval(rec, LYRICS, sha) is None
    assert SA.check_script_approval(rec, LYRICS.replace("small", "tiny").replace("sma-a-all", "ti-i-iny"),
                                    sha) is not None
    assert json.dumps(rec)             # the record itself was not mutated by the check
    assert rec["artifacts"]["lyrics"]["sha256"] == old


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))

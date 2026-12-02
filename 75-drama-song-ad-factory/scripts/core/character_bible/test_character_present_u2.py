"""U2: character pictures reach the client's chat inline, in plain words."""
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
import shutil
import sys
import tempfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
for _p in (CORE, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import approval_test_support as ATS                      # noqa: E402
from character_bible import character_approval as CA     # noqa: E402
from choice_card.intake_card import delivery_outbox as DO  # noqa: E402
from test_character_approval_w06 import _entries         # noqa: E402


@pytest.fixture()
def run(tmp_path):
    run_dir = str(tmp_path / "run-1")
    imgs = str(tmp_path / "imgs")
    os.makedirs(run_dir)
    os.makedirs(imgs)
    DO.save_origin(run_dir, DO.origin_record(
        tenant_id="t", account_id="a", channel="whatsapp",
        conversation_id="conv-9", thread_id=""))
    CA.save_bible(run_dir, CA.bible_from_entries(_entries(imgs)))
    return run_dir


def test_present_cli_has_a_target_and_sends_every_view_inline(run, monkeypatch, capsys):
    sent = ATS.capture(monkeypatch)
    rc = CA.main(["present", "--run-dir", run, "--target", "conv-9"])
    assert rc == 0
    assert len(sent) == 2                                    # one message per character
    for argv in sent:
        assert len(ATS.media(argv)) == 4                    # --media for every view
        assert ATS.val(argv, "--channel") == "whatsapp"     # the client's own channel
        assert ATS.val(argv, "--target") == "conv-9"
        assert run not in ATS.text(argv)                    # never a path in the text
    assert 'Say "approve" if they look right' in ATS.text(sent[-1])


def test_card_text_is_plain(run, monkeypatch):
    sent = ATS.capture(monkeypatch)
    CA.main(["present", "--run-dir", run])
    text = ATS.text(sent[0])
    assert text.startswith("Meet Sample Character (pictures attached)")
    for jargon in ("CHARACTER BIBLE", "revision", "lock these", "Reference images attached"):
        assert jargon not in text


def test_present_uses_the_runs_own_origin_when_no_target_is_given(run, monkeypatch):
    sent = ATS.capture(monkeypatch)
    assert CA.main(["present", "--run-dir", run]) == 0
    assert len(sent) == 2 and ATS.val(sent[0], "--target") == "conv-9"


def test_client_run_with_no_sink_is_refused(tmp_path, monkeypatch, capsys):
    run_dir = str(tmp_path / "run-2")
    imgs = str(tmp_path / "imgs")
    os.makedirs(run_dir)
    os.makedirs(imgs)
    CA.save_bible(run_dir, CA.bible_from_entries(_entries(imgs)))   # no origin, no target
    sent = ATS.capture(monkeypatch)
    rc = CA.main(["present", "--run-dir", run_dir])
    out = capsys.readouterr().out
    assert sent == [] and "NO_CHAT_SINK" in out
    assert rc == 0                                           # envelope carries the error


def test_present_refuses_a_character_with_no_pictures(tmp_path, monkeypatch):
    run_dir = str(tmp_path / "run-3")
    imgs = str(tmp_path / "imgs")
    os.makedirs(run_dir)
    os.makedirs(imgs)
    entries = _entries(imgs)
    entries[1]["images"] = {}                                # no pictures at all
    CA.save_bible(run_dir, CA.bible_from_entries(entries))
    sent = ATS.capture(monkeypatch)
    with pytest.raises(CA.ApprovalError):
        CA.present(run_dir, send=CA.chat_sink(run_dir, target="c"))
    assert sent == []                                        # nothing went out


def test_the_chat_sink_refuses_a_card_handed_no_picture(run, monkeypatch):
    import approval_ask as AA
    ATS.capture(monkeypatch)
    with pytest.raises(AA.ApprovalAskRefused) as e:
        CA.chat_sink(run)("Meet nobody", [])
    assert e.value.code == "APPROVAL_MEDIA_MISSING"


def test_a_failed_chat_send_is_an_envelope_not_a_traceback_and_not_marked_sent(
        run, monkeypatch, capsys):
    ATS.capture(monkeypatch, fail=RuntimeError("chat is down"))
    assert CA.main(["present", "--run-dir", run]) == 0
    out = capsys.readouterr().out
    assert "SEND_FAILED" in out and "Traceback" not in out
    pres = CA._presentation_state(run)
    assert not pres or pres.get("sent") is not True


def test_a_refused_send_is_an_envelope_with_the_refusal_code(run, monkeypatch, capsys):
    sent = ATS.capture(monkeypatch)
    # an approval that points the client at a page is refused before anything is sent
    monkeypatch.setattr(CA, "card_text", lambda *a, **k: "Look at the studio page", raising=True)
    assert CA.main(["present", "--run-dir", run]) == 0
    out = capsys.readouterr().out
    assert "APPROVAL_POINTS_ELSEWHERE" in out and "Traceback" not in out
    assert sent == []


def test_a_directly_sent_present_leaves_nothing_pending_for_an_outbox_resume(run, monkeypatch):
    """The cards went out directly, so a later outbox resume must not send them
    a second time."""
    ATS.capture(monkeypatch)
    CA.main(["present", "--run-dir", run])
    box = DO.Outbox(run)
    assert box.pieces(), "the presentation is still on record"
    assert box.pending() == []
    again = []
    box.resume(lambda piece: again.append(piece) or {"ok": True})
    assert again == []


def test_a_failed_direct_send_leaves_the_outbox_pieces_pending(run, monkeypatch):
    ATS.capture(monkeypatch, fail=RuntimeError("chat is down"))
    CA.main(["present", "--run-dir", run])
    assert DO.Outbox(run).pending()

if __name__ == "__main__":
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))

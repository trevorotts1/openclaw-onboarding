"""U2: character pictures reach the client's chat inline, in plain words."""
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
    calls = ATS.install_fake(monkeypatch)
    rc = CA.main(["present", "--run-dir", run, "--target", "conv-9"])
    assert rc == 0
    assert len(calls) == 2                                   # one ask per character
    for c in calls:
        assert c["kind"] == "character"
        assert len(c["media"]) == 4                         # --media for every view
        assert all(os.path.isfile(m) for m in c["media"])
        assert c["extra"].get("target") == "conv-9"
        assert run not in c["text"]                         # never a path in the text
    assert 'Say "approve" if they look right' in calls[-1]["text"]


def test_card_text_is_plain(run, monkeypatch):
    calls = ATS.install_fake(monkeypatch)
    CA.main(["present", "--run-dir", run])
    text = calls[0]["text"]
    assert text.startswith("Meet Sample Character (pictures attached)")
    for jargon in ("CHARACTER BIBLE", "revision", "lock these", "Reference images attached"):
        assert jargon not in text


def test_present_uses_the_runs_own_origin_when_no_target_is_given(run, monkeypatch):
    calls = ATS.install_fake(monkeypatch)
    assert CA.main(["present", "--run-dir", run]) == 0
    assert len(calls) == 2 and calls[0]["run_dir"] == run


def test_client_run_with_no_sink_is_refused(tmp_path, monkeypatch, capsys):
    run_dir = str(tmp_path / "run-2")
    imgs = str(tmp_path / "imgs")
    os.makedirs(run_dir)
    os.makedirs(imgs)
    CA.save_bible(run_dir, CA.bible_from_entries(_entries(imgs)))   # no origin, no target
    calls = ATS.install_fake(monkeypatch)
    rc = CA.main(["present", "--run-dir", run_dir])
    out = capsys.readouterr().out
    assert calls == [] and "NO_CHAT_SINK" in out
    assert rc == 0                                           # envelope carries the error


def test_present_refuses_a_character_with_no_pictures(tmp_path, monkeypatch):
    run_dir = str(tmp_path / "run-3")
    imgs = str(tmp_path / "imgs")
    os.makedirs(run_dir)
    os.makedirs(imgs)
    entries = _entries(imgs)
    entries[1]["images"] = {}                                # no pictures at all
    CA.save_bible(run_dir, CA.bible_from_entries(entries))
    calls = ATS.install_fake(monkeypatch)
    with pytest.raises(CA.ApprovalError):
        CA.present(run_dir, send=CA.chat_sink(run_dir, target="c"))
    assert calls == []                                       # nothing went out


def test_the_chat_sink_refuses_a_card_handed_no_picture(run, monkeypatch):
    import approval_ask as AA
    ATS.install_fake(monkeypatch)
    with pytest.raises(AA.ApprovalAskRefused) as e:
        CA.chat_sink(run)("Meet nobody", [])
    assert e.value.code == "APPROVAL_MEDIA_MISSING"

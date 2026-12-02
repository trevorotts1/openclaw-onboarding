#!/usr/bin/env python3
"""FU-SONG-APPROVAL wiring: the card's answer reaches the run, the gate follows it,
and the 3-song message + files reach the client sink before any video stage.

Run: python3 core/song_choices/test_song_wire_fu_song2.py   (needs ffmpeg + ffprobe)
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
import io
import json
import os
import shutil
import sys
import tempfile
from contextlib import redirect_stdout, redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_song_choices_fu_song as T                           # noqa: E402  (fixtures)
from choice_card.intake_card import intake_card as IC           # noqa: E402
from song_choices import song_choices as SC                     # noqa: E402
import factory as F                                             # noqa: E402
from test_production_process import complete_stage, approve_script  # noqa: E402
from pathlib import Path

YES = T.ANS("1") + ["yes"]                # all recommended; SONG APPROVAL = Yes
NO = T.ANS("2") + ["yes"]                 # SONG APPROVAL = No
SN = str(T.SONG_N)


def _governed_stage_run(tmp):
    """Supported legacy protocol with real intake, stage and artifact history.

    The retained modern ledger is a test snapshot, not migrated or rewritten.
    This suite exercises the pre-existing legacy recap/replay preference APIs.
    """
    run = os.path.join(tmp, "run")
    _confirm_cli_card(run, NO)
    for stage in F._stages()[:4]:
        complete_stage(Path(run), stage)
    approve_script(Path(run))
    ledger = Path(run) / "control" / "intake-session.json"
    ledger.rename(ledger.with_name("retained-legacy-test-ledger.json"))
    # A legacy No preference does not need an elected song-choice artifact.
    Path(run, "song-choices", "state.json").unlink()
    return run


def _gate(run):
    env = F.cmd_next(T._A(run))
    return env["reason_code"] if env["outcome"] == "error" else "open"


def _offer(tmp, run, target=None, send=None):
    res, _, _ = T._pipeline(tmp)
    return SC.deliver_choices(res, os.path.join(tmp, "D"), run, target=target, send=send)


def test_yes_card_to_gate_closed_until_pick_then_open():
    with tempfile.TemporaryDirectory() as tmp:
        run = _governed_stage_run(tmp)
        assert _gate(run) == "open"                                  # nothing recorded yet
        IC.conversation(T.ANS("1"), run_dir=run)                      # recap shown, not confirmed
        assert SC._state(run) is None and _gate(run) == "open"
        st = IC.conversation(YES, run_dir=run)
        assert st["done"] and SC._state(run)["required"] is True
        assert _gate(run) == "SONG_PICK_MISSING"                     # closed before any song is even offered
        _offer(tmp, run)
        assert _gate(run) == "SONG_PICK_MISSING"
        SC.record_pick(run, "3")
        assert _gate(run) == "open" and SC.refusal(run) is None


def test_no_card_records_no_and_no_gate():
    with tempfile.TemporaryDirectory() as tmp:
        run = _governed_stage_run(tmp)
        IC.conversation(NO, run_dir=run)
        assert SC._state(run)["required"] is False and _gate(run) == "open"


def test_recap_change_updates_the_recorded_answer():
    with tempfile.TemporaryDirectory() as tmp:
        run = _governed_stage_run(tmp)
        IC.conversation(NO, run_dir=run)
        assert _gate(run) == "open"
        IC.conversation(T.ANS("2") + [SN, "1", "yes"], run_dir=run)   # changed the song line to Yes
        assert SC._state(run)["required"] is True and _gate(run) == "SONG_PICK_MISSING"
        IC.conversation(T.ANS("1") + [SN, "2", "yes"], run_dir=run)         # and back to No
        assert SC._state(run)["required"] is False and _gate(run) == "open"


def test_resume_keeps_the_answer_offered_songs_and_pick():
    with tempfile.TemporaryDirectory() as tmp:
        run = _governed_stage_run(tmp)
        IC.conversation(YES, run_dir=run)
        _offer(tmp, run)
        before = SC._state(run)
        assert before["offered"]
        IC.conversation(YES, run_dir=run)                            # resume replays the card
        IC.conversation(NO, run_dir=run)                             # even a stray replay cannot wipe it
        assert SC._state(run) == before and _gate(run) == "SONG_PICK_MISSING"
        SC.record_pick(run, "1")
        IC.conversation(YES, run_dir=run)
        assert _gate(run) == "open"


def _cli_stage_run(tmp):
    return os.path.join(tmp, "run")


def _confirm_cli_card(run, replies, target=None):
    """Present each renderer receipt before its one client reply, then confirm."""
    args = ["card", "--step", "--run-dir", run, "--no-purpose-flow", "--format", "session-json"]
    if target is not None:
        args += ["--target", target]

    def turn(extra=()):
        out = io.StringIO()
        with redirect_stdout(out):
            assert F.main(args + list(extra)) == 0
        return json.loads(out.getvalue())

    state = turn()
    for reply in replies:
        assert state["done"] is False
        state = turn(["--question-id", state["question_id"],
                      "--question-digest", state["question_digest"], "--reply", reply])
    assert state["done"] is True


def test_cli_card_step_with_run_dir_records_the_answer():
    with tempfile.TemporaryDirectory() as tmp:
        run = _cli_stage_run(tmp)
        _confirm_cli_card(run, YES)
        assert SC._state(run)["required"] is True


def _origin(run, chat):
    from choice_card.intake_card import delivery_outbox as DO
    DO.save_origin(run, DO.origin_record(channel="telegram", conversation_id=chat))


def test_message_and_three_files_reach_the_sink_in_order_before_any_video_stage():
    with tempfile.TemporaryDirectory() as tmp:
        run = _governed_stage_run(tmp)
        IC.conversation(YES, run_dir=run)
        _origin(run, "555")
        sent = []

        def sink(argv):
            sent.append((argv, _gate(run)))                          # gate state AT delivery time

        msg = _offer(tmp, run, target="555", send=sink)
        assert len(sent) == 1
        argv, gate = sent[0]
        assert gate == "SONG_PICK_MISSING"                           # no video stage can have started
        assert argv[:7] == ["openclaw", "message", "send", "--channel", "telegram", "--target", "555"]
        assert argv[argv.index("--message") + 1] == msg and msg.count("Tell me 1, 2 or 3 to pick your song") == 1
        media = [argv[i + 1] for i, a in enumerate(argv) if a == "--media"]
        assert [os.path.basename(m)[:4] for m in media] == ["1 - ", "2 - ", "3 - "]
        assert all(os.path.isfile(m) for m in media)
        assert SC.send_choices(run, "555", lambda a: None) == argv   # the CLI/resend path builds the same argv
        try:
            SC.send_choices(_governed_stage_run(tempfile.mkdtemp()), "555", lambda a: None)
        except SC.ChoiceError:
            pass
        else:
            raise AssertionError("sending with nothing offered must fail loud")


def test_card_target_is_used_with_no_target_passed_by_the_caller():
    with tempfile.TemporaryDirectory() as tmp:
        run = _cli_stage_run(tmp)
        _confirm_cli_card(run, YES, target="777")
        _origin(run, "777")
        sent = []
        msg = _offer(tmp, run, send=sent.append)                     # caller passes NO target=
        assert len(sent) == 1
        argv = sent[0]
        assert argv[argv.index("--target") + 1] == "777"
        media = [argv[i + 1] for i, a in enumerate(argv) if a == "--media"]
        assert [os.path.basename(m)[:4] for m in media] == ["1 - ", "2 - ", "3 - "]
        assert argv[argv.index("--message") + 1] == msg


def test_no_target_anywhere_is_loud_never_silent_and_prints_no_paths():
    with tempfile.TemporaryDirectory() as tmp:
        run = _governed_stage_run(tmp)
        IC.conversation(YES, run_dir=run)                            # CLI-only: no target
        sent, out, err = [], io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            _offer(tmp, run, send=sent.append)
        # U1: loud NO_CHAT_TARGET, nothing sent, and no file paths or folder names printed
        assert sent == [] and "NO_CHAT_TARGET" in err.getvalue()
        assert "SONG-CHOICES" not in out.getvalue() and ".mp3" not in out.getvalue()


if __name__ == "__main__":
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        sys.exit("ffmpeg and ffprobe are required for this suite")
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except Exception as e:  # noqa: BLE001
                fails += 1
                print("FAIL", name, repr(e))
    print("ALL PASS" if not fails else "%d FAILED" % fails)
    sys.exit(1 if fails else 0)

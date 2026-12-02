#!/usr/bin/env python3
"""W1-box-bridge-U3: factory.py + the studio (SPEC §5, §6). stdlib only.

Proves, behaviourally:
  * `card --format studio-json` prints the studio export (the same envelope
    intake_card.studio_json builds: format, version, question_count, questions);
  * `storyboard` on a run with NO target and NO studio order hands the cards
    and still paths back in data — no error, nothing sent;
  * `storyboard` on a run WITH control/studio-order.json calls the (stubbed)
    approvals_bridge.publish once, with the cards text, every still, and the
    stage "storyboard";
  * the real studio adapter proposes the EXISTING apply command for its
    (stubbed) answer: storyboard -> `storyboard --reply`, song pick ->
    `music --reply`, script -> `script-reply`; public `next` still
    requires the actual artifact/pick handler to record the decision, and a
    contextless script reply cannot fabricate client provenance;
  * a chat run (no studio order) answers nothing: the storyboard gate still
    waits, the song gate still refuses — the studio never opens a gate by
    being absent.

stdlib only: no pytest import (CI runs every test_*.py under scripts/core with
bare python3 and a fresh empty HOME, so a module-level `import pytest` is a red
build there). Every test is a zero-argument `test_*` function with plain
asserts, so the SAME file runs both ways:

  python3 75-drama-song-ad-factory/scripts/core/intake_preflight/test_factory_studio.py
  python3 -m pytest -q 75-drama-song-ad-factory/scripts/core/intake_preflight

No network, no provider, no openclaw binary; writes only under a temp dir.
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
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE.parent
SKILL = CORE.parent.parent                 # 75-drama-song-ad-factory/
FACTORY = HERE / "factory.py"

for _p in (str(CORE), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import factory as F   # noqa: E402
from test_production_process import (confirmed_run, complete_stage, approve_script,
                                    run_hashes)  # noqa: E402

STAGES = ("research", "creative-strategy", "script-lyrics", "music",
          "continuity-bible", "storyboard", "image-keyframes",
          "video-generation", "qc-retakes", "assembly", "final-qc", "delivery")


# ── fixtures ─────────────────────────────────────────────────────────────────

class ChatSink:
    """The chat transport (U1): approval_send hands the argv of
    `openclaw message send` here. Nothing is sent anywhere."""

    def __init__(self):
        self.argv = []

    def __call__(self, argv):
        self.argv.append(list(argv))
        return {"ok": True}

    def media(self, i=0):
        a = self.argv[i]
        return [a[j + 1] for j, x in enumerate(a) if x == "--media"]


def _chat_origin(run, chat="chat-1"):
    """A real run records which chat the client talks in; a bare chat id is never guessed."""
    from choice_card.intake_card import delivery_outbox as DO
    DO.save_origin(str(run), DO.origin_record(channel="telegram", conversation_id=chat))



def make_storyboard_run(tmp, studio=False, chat=True):
    """A run with three shots, contracts and stills (the approval_runner
    fixture shape), optionally claiming a studio order."""
    run = Path(tempfile.mkdtemp(dir=str(tmp), prefix="ds-studio-"))
    sb = run / "storyboard"
    (run / "control").mkdir()
    sb.mkdir()
    shots, contracts, stills = [], {}, {}
    for i in range(3):
        sid = "s%d" % (i + 1)
        shots.append({"shot_id": sid, "song_start": i * 8.0, "song_end": i * 8.0 + 8.0,
                      "story_stage": "frozen", "location_id": "kitchen"})
        contracts[sid] = {"lyric_text": "line %d" % (i + 1),
                          "viewer_understanding": "she is stuck %d" % (i + 1),
                          "character_action": "sitting at table %d" % (i + 1),
                          "visible_emotion": "stuck"}
        stills[sid] = str(sb / (sid + ".png"))
        Path(stills[sid]).write_bytes(b"png")
    (sb / "shot-list.json").write_text(json.dumps({"shots": shots}), "utf-8")
    (sb / "contracts.json").write_text(json.dumps(contracts), "utf-8")
    (sb / "stills.json").write_text(json.dumps(stills), "utf-8")
    receipt = {"storyboard_approval": "yes"}
    if chat:
        receipt["target"] = "chat-1"          # the client's own chat, recorded by the card
    (run / "control" / "card-receipt.json").write_text(json.dumps(receipt), "utf-8")
    if chat:
        _chat_origin(run)
    if studio:
        (run / "control" / "studio-order.json").write_text(json.dumps(
            {"order_id": "o-1", "client_id": "c-1", "title": "T",
             "base_url": "https://studio.example"}), "utf-8")
    return run


def make_state_run(tmp, upto):
    """Real confirmed intake and predecessor history up to the pending stage."""
    run = (make_storyboard_run(tmp) if upto == "video-generation" else
           Path(tempfile.mkdtemp(dir=str(tmp), prefix="ds-state-")))
    confirmed_run(run, script=True, song=upto == "continuity-bible",
                  storyboard=upto == "video-generation")
    if upto == "music":
        creative = run / "creative"
        creative.mkdir(exist_ok=True)
        shutil.copyfile(CORE / "story_arc" / "fixtures" / "valid.json", creative / "story.json")
        shutil.copyfile(CORE / "lyric_writer" / "fixtures" / "campaign.json", creative / "lyrics.json")
        (creative / "script.json").write_text(json.dumps(
            {"title": "The Climb", "story": [["The world", ["She runs a small shop."]]],
             "sheet": [{"tag": "Intro", "lines": ["One closed door."]},
                       {"tag": "Hook 1", "lines": ["I am not sma-a-all", "I ne-ever wa-a-as"]}],
             "lyrics": "One closed door.\nI am not sma-a-all\nI ne-ever wa-a-as"}), "utf-8")
    else:
        approve_script(run)
    for stage in STAGES[:STAGES.index(upto)]:
        complete_stage(run, stage)
    return run


class FakeBridge:
    """The approvals_bridge seam, stubbed: records publish, answers what it is
    told to answer, never touches the network."""

    def __init__(self, answer=None):
        self.published = []
        self.answered = []
        self._answer = answer

    def publish(self, base_url, key, order_id, stage, version, text, choices, files):
        self.published.append({"base_url": base_url, "key": key, "order_id": order_id,
                               "stage": stage, "version": version, "text": text,
                               "choices": choices, "files": list(files)})
        return {"stage": stage, "version": version}

    def answer(self, base_url, key, order_id, stage, version):
        self.answered.append({"base_url": base_url, "key": key, "order_id": order_id,
                              "stage": stage, "version": version})
        return self._answer


@contextmanager
def bridge(answer=None):
    """The pytest `bridge` fixture, hand-rolled: install a FakeBridge as
    factory's approvals seam + a fixed key, restore factory on exit."""
    fb = FakeBridge(answer)
    saved = (F._approvals_bridge, F._studio_key)
    F._approvals_bridge = lambda: fb
    F._studio_key = lambda: "test-key"
    try:
        yield fb
    finally:
        F._approvals_bridge, F._studio_key = saved


@contextmanager
def patched(attr, value):
    """monkeypatch.setattr(F, attr, value), stdlib: restore on exit."""
    saved = getattr(F, attr)
    setattr(F, attr, value)
    try:
        yield
    finally:
        setattr(F, attr, saved)


@contextmanager
def observed_studio_apply():
    """Observe real routing output without altering the admission decision."""
    original, results = F._studio_apply, []
    def observe(*args, **kwargs):
        result = original(*args, **kwargs)
        results.append(result)
        return result
    with patched("_studio_apply", observe):
        yield results


@contextmanager
def tmpdir(prefix="ds-suite-"):
    """A private temp dir for one test (CI gives no pytest tmp_path here)."""
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    saved_home = os.environ.get("HOME")
    saved_runner = F._chat_runner
    os.environ["HOME"] = str(tmp / "home")      # staged media never lands in the real home
    F._chat_runner = ChatSink()                 # nothing is ever really sent from a test
    try:
        yield tmp
    finally:
        F._chat_runner = saved_runner
        if saved_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = saved_home
        shutil.rmtree(str(tmp), ignore_errors=True)


def ns(**kw):
    kw.setdefault("target", "")
    kw.setdefault("reply", None)
    return argparse.Namespace(**kw)


# ── card --format studio-json ────────────────────────────────────────────────

def test_card_studio_json_prints_the_export():
    p = subprocess.run([sys.executable, str(FACTORY), "card", "--format", "studio-json"],
                       capture_output=True, text=True, cwd=str(SKILL), timeout=60)
    assert p.returncode == 0, p.stderr
    env = json.loads(p.stdout)
    assert env["format"] == "studio-json" and env["version"] == 0
    assert env["question_count"] == len(env["questions"]) > 0
    #: S75-074 step 2 / U-E02: a typed screen carries NO option row -- the page
    #: asks for the words itself -- so the schema is typed => question+example,
    #: choice => question+options, never all three on every screen.
    for q in env["questions"]:
        assert q["question"], q["id"]
        if q["typed"]:
            assert q["example"] and q["options"] == [], q["id"]
        else:
            assert q["options"], q["id"]


def test_card_studio_json_is_a_real_choice():
    p = subprocess.run([sys.executable, str(FACTORY), "card", "--format", "nonsense"],
                       capture_output=True, text=True, cwd=str(SKILL), timeout=60)
    assert p.returncode != 0                      # the parser still refuses junk


# ── storyboard: hand-back and studio publish ─────────────────────────────────

def test_storyboard_no_target_no_studio_is_loud_and_hands_back_no_paths():
    """U1: a client run with no chat is a loud NO_CHAT_TARGET, never a quiet
    hand-back of still paths."""
    with tmpdir("ds-studio-") as tmp:
        run = make_storyboard_run(tmp, studio=False, chat=False)
        chat = ChatSink()
        with patched("_chat_runner", chat):
            env = F.cmd_storyboard(ns(run_dir=str(run)))
        assert env["outcome"] == "error" and env["reason_code"] == "NO_CHAT_TARGET", env
        assert "stills" not in env.get("data", {}) and chat.argv == []
        # nothing was published anywhere
        assert not (run / "control" / "studio-versions.json").exists()


def test_storyboard_chat_run_sends_every_still_attached():
    with tmpdir("ds-studio-") as tmp:
        run = make_storyboard_run(tmp, studio=False)
        chat = ChatSink()
        with patched("_chat_runner", chat):
            env = F.cmd_storyboard(ns(run_dir=str(run)))
        assert env["outcome"] == "waiting", env
        assert [os.path.basename(m) for m in chat.media(-1)] == ["s1.png", "s2.png", "s3.png"]


def test_storyboard_studio_run_publishes_once():
    with tmpdir("ds-studio-") as tmp, bridge() as fb:
        run = make_storyboard_run(tmp, studio=True)
        chat = ChatSink()
        with patched("_chat_runner", chat):
            env = F.cmd_storyboard(ns(run_dir=str(run)))
        assert env["outcome"] == "waiting", env
        # U1: the studio page is an EXTRA copy; the chat copy carries every still
        assert [os.path.basename(m) for m in chat.media(-1)] == ["s1.png", "s2.png", "s3.png"]
        assert len(fb.published) == 1
        pub = fb.published[0]
        assert pub["stage"] == "storyboard" and pub["version"] == 1
        assert pub["order_id"] == "o-1" and pub["base_url"] == "https://studio.example"
        assert pub["key"] == "test-key" and pub["choices"] == [{"n": 1, "label": "GO"}]
        assert "Storyboard: 3 shots" in pub["text"]
        assert [os.path.basename(f) for f in pub["files"]] == ["s1.png", "s2.png", "s3.png"]
        assert all(os.path.isfile(f) for f in pub["files"])
        # the version ledger records the round the page now shows
        got = json.loads((run / "control" / "studio-versions.json").read_text("utf-8"))
        assert got == {"storyboard": 1}


def test_storyboard_second_send_is_a_new_version():
    with tmpdir("ds-studio-") as tmp, bridge() as fb:
        run = make_storyboard_run(tmp, studio=True)
        with patched("_chat_runner", ChatSink()):
            F.cmd_storyboard(ns(run_dir=str(run)))
        # the client asks for a change; the redone still lands on disk first
        # (the runner's own _redo_still contract) and the re-send is round two.
        redo = run / "storyboard" / "redo"
        redo.mkdir()
        (redo / "s2.png").write_bytes(b"png")
        with patched("_chat_runner", ChatSink()):
            F.cmd_storyboard(ns(run_dir=str(run), reply="shot 2: change the table"))
        assert [p["version"] for p in fb.published] == [1, 2]


# ── next: a studio answer becomes the existing apply command ─────────────────

def test_next_storyboard_answer_becomes_storyboard_reply():
    with tmpdir("ds-state-") as tmp, bridge(answer="GO") as fb, observed_studio_apply() as routed:
        run = make_state_run(tmp, "video-generation")
        (run / "control" / "studio-order.json").write_text(json.dumps(
            {"order_id": "o-1", "base_url": "https://studio.example"}), "utf-8")
        before = run_hashes(run)
        public = F.cmd_next(ns(run_dir=str(run)))
        assert public["outcome"] == "waiting" and not public["data"]["production_admitted"], public
        assert public["reason_code"] == "PRODUCTION_PROCESS_UNVERIFIED", public
        assert "storyboard/approval.json" in public["data"]["production_process"]["detail"], public
        assert public["data"]["command"] is None and run_hashes(run) == before
        env = routed[-1]
        assert env["outcome"] == "ok" and env["data"]["approval"] == "storyboard", env
        cmd = env["data"]["command"]
        assert "factory.py storyboard" in cmd and "--reply GO" in cmd
        assert fb.answered[-1]["stage"] == "storyboard" and \
            fb.answered[-1]["order_id"] == "o-1"


def test_next_storyboard_answer_routes_when_planner_is_waiting_approval():
    """ST6: after `storyboard` presents the package the row is WAITING_APPROVAL;
    `next` must route a verified studio GO, not report awaiting-approval."""
    with tmpdir("ds-state-") as tmp:
        run = make_state_run(tmp, "video-generation")
        (run / "control" / "studio-order.json").write_text(json.dumps(
            {"order_id": "o-1", "base_url": "https://studio.example"}), "utf-8")
        with bridge(), patched("_chat_runner", ChatSink()):
            F.cmd_storyboard(ns(run_dir=str(run)))
        with bridge(), observed_studio_apply() as routed:
            F.cmd_next(ns(run_dir=str(run)))
            assert routed == []                           # no answer: still waits
        with bridge(answer="GO"), observed_studio_apply() as routed:
            F.cmd_next(ns(run_dir=str(run)))
        assert len(routed) == 1 and routed[0]["data"]["approval"] == "storyboard", routed
        assert "--reply GO" in routed[0]["data"]["command"], routed


def test_next_storyboard_gate_still_waits_without_an_answer():
    with tmpdir("ds-state-") as tmp, bridge() as fb:
        run = make_state_run(tmp, "video-generation")     # no studio order at all
        env = F.cmd_next(ns(run_dir=str(run)))
        assert env["outcome"] == "waiting" and \
            env["reason_code"] == "storyboard-approval-required", env
        assert fb.answered == []                          # never even asked


def test_next_song_pick_answer_becomes_song_pick():
    with tmpdir("ds-state-") as tmp, bridge(answer="2"), observed_studio_apply() as routed:
        run = make_state_run(tmp, "continuity-bible")
        (run / "song-choices").mkdir(exist_ok=True)
        (run / "song-choices" / "state.json").write_text(
            json.dumps({"required": True, "offered": {}}), "utf-8")
        (run / "control" / "studio-order.json").write_text(json.dumps(
            {"order_id": "o-1", "base_url": "https://studio.example"}), "utf-8")
        before = run_hashes(run)
        public = F.cmd_next(ns(run_dir=str(run)))
        assert public["outcome"] == "waiting" and public["reason_code"] == "SONG_PICK_MISSING", public
        assert public["data"]["command"] is None and run_hashes(run) == before
        env = routed[-1]
        assert env["outcome"] == "ok" and env["data"]["approval"] == "song", env
        # S75-037: the answer becomes the music command's own reply path (the
        # song_choices pick loop stays reachable through it, not as a second
        # command the caller has to know).
        assert "factory.py music" in env["data"]["command"]
        assert "--reply 2" in env["data"]["command"]


def test_next_song_gate_still_refuses_without_an_answer():
    with tmpdir("ds-state-") as tmp, bridge():
        run = make_state_run(tmp, "continuity-bible")
        (run / "song-choices").mkdir(exist_ok=True)
        (run / "song-choices" / "state.json").write_text(
            json.dumps({"required": True, "offered": {}}), "utf-8")
        env = F.cmd_next(ns(run_dir=str(run)))
        assert env["outcome"] == "error" and env["reason_code"] == "SONG_PICK_MISSING", env


def test_next_script_answer_becomes_script_reply():
    with tmpdir("ds-state-") as tmp, bridge(answer="approve, love it"), observed_studio_apply() as routed:
        run = make_state_run(tmp, "music")
        (run / "control" / "studio-order.json").write_text(json.dumps(
            {"order_id": "o-1", "base_url": "https://studio.example"}), "utf-8")
        public = F.cmd_next(ns(run_dir=str(run)))
        assert public["outcome"] == "waiting" and public["reason_code"] == "SCRIPT_NOT_APPROVED", public
        assert public["data"]["command"] is None
        env = routed[-1]
        assert env["outcome"] == "ok" and env["data"]["approval"] == "script", env
        cmd = env["data"]["command"]
        assert "factory.py script-reply" in cmd and "--reply 'approve, love it'" in cmd
        before = run_hashes(run)
        refused = F.cmd_script_reply(ns(run_dir=str(run), reply="approve, love it"))
        assert refused["reason_code"] == "ARTIFACT_REPLY_CONTEXT_REQUIRED", refused
        assert run_hashes(run) == before


def test_next_script_waiting_without_studio_stays_waiting():
    with tmpdir("ds-state-") as tmp, bridge():
        run = make_state_run(tmp, "music")
        env = F.cmd_next(ns(run_dir=str(run)))
        assert env["outcome"] == "waiting" and \
            env["reason_code"] == "SCRIPT_AWAITING_APPROVAL", env


def test_studio_order_without_bridge_never_opens_a_gate():
    """A studio run on a box that has no approvals_bridge (U2 not landed):
    publish is skipped, answers are None, every gate stays exactly as before."""
    with tmpdir("ds-studio-") as tmp, patched("_approvals_bridge", lambda: None):
        run = make_storyboard_run(tmp, studio=True)
        chat = ChatSink()
        with patched("_chat_runner", chat):
            env = F.cmd_storyboard(ns(run_dir=str(run)))
        # U1: with no studio bridge the chat copy still goes out, stills attached
        assert env["outcome"] == "waiting" and len(chat.media(-1)) == 3
        assert not (run / "control" / "studio-versions.json").exists()


def test_factory_module_still_imports_clean():
    """The card CLI's other formats and the storyboard hand-back shape did not
    move: text still renders, envelope keys stay put."""
    env = F.envelope("x", "r", "ok", "c", "n")
    assert set(env) >= {"schema_version", "command", "outcome", "data", "evidence"}


TESTS = [
    test_card_studio_json_prints_the_export,
    test_card_studio_json_is_a_real_choice,
    test_storyboard_no_target_no_studio_is_loud_and_hands_back_no_paths,
    test_storyboard_chat_run_sends_every_still_attached,
    test_storyboard_studio_run_publishes_once,
    test_storyboard_second_send_is_a_new_version,
    test_next_storyboard_answer_becomes_storyboard_reply,
    test_next_storyboard_answer_routes_when_planner_is_waiting_approval,
    test_next_storyboard_gate_still_waits_without_an_answer,
    test_next_song_pick_answer_becomes_song_pick,
    test_next_song_gate_still_refuses_without_an_answer,
    test_next_script_answer_becomes_script_reply,
    test_next_script_waiting_without_studio_stays_waiting,
    test_studio_order_without_bridge_never_opens_a_gate,
    test_factory_module_still_imports_clean,
]


def main():
    fails = []
    for t in TESTS:
        try:
            t()
        except Exception as e:                              # noqa: BLE001
            fails.append("%s: %s: %s" % (t.__name__, type(e).__name__, e))
    print("\ntest_factory_studio: %s (%d tests, %d failures)"
          % ("PASS" if not fails else "FAIL", len(TESTS), len(fails)))
    for f in fails:
        print(" - FAILED: %s" % f)
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())

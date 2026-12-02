#!/usr/bin/env python3
"""S75X-W3-U2: a NEW run enters the Drama-to-Demand strategy through every
supported launcher, and a resumed run is untouched.

Before this unit the purpose card was a `--purpose-flow` flag no launcher ever
passed, so `_method_record` answered None for every new run and the method
guard was inert. What is proved here, behaviourally:

  * a NEW run through `factory.py card --step --run-dir` (Claude Code chat) is
    asked the purpose card and ends with control/method.json on disk;
  * the same run through `--format telegram-json` (the Telegram launcher),
    `--format openclaw-json` (the OpenClaw send launcher INSTRUCTIONS.md names)
    and `--format session-json` (the durable session launcher factory.py's own
    resume line runs) -- every supported launch path, not one per family;
  * a NEW Studio order replayed through `studio_bridge._replay` ends with
    control/method.json (one card turn per answer), and a reply the card
    refuses still fails closed with no record claimed;
  * a RESUMED run (stage work recorded, answers saved) keeps the card it
    started on: the legacy list, byte-identical answers, no method.json;
  * `--no-purpose-flow` still asks the pre-method card on a new run;
  * the method record is derived from the run's own saved answers when the file
    is missing, and never invented for a run with no PURPOSE answer.

Run from the skill root:
    python3 scripts/core/intake_preflight/test_factory_card_purpose_w3u2.py
Stdlib only, no network, no provider, no paid call.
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
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE.parent
SKILL = CORE.parent.parent
for p in (str(CORE), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import factory as F                                             # noqa: E402
from state_store import Store                                  # noqa: E402
from choice_card.intake_card import intake_card as IC           # noqa: E402

STAGES = ("research", "creative-strategy", "script-lyrics", "music",
          "continuity-bible", "storyboard", "image-keyframes",
          "video-generation", "qc-retakes", "assembly", "final-qc", "delivery")

FAILS = []
CHECKS = 0


def check(name, got, want):
    global CHECKS
    CHECKS += 1
    ok = (got == want)
    if not ok:
        FAILS.append("%s: got %r want %r" % (name, got, want))
    print("  %s %s" % ("ok" if ok else "FAIL", name))


def check_true(name, got):
    check(name, bool(got), True)


def make_run(tmp, advanced=0):
    """A run folder: `advanced` stages past NOT_STARTED (0 = a NEW run)."""
    run = Path(tmp) / "run"
    (run / "control").mkdir(parents=True, exist_ok=True)
    with Store(run / "control" / "state.sqlite3") as store:
        store.init_run(run.name, STAGES)
        for stage in STAGES[:advanced]:
            store.transition(run.name, stage, "READY", "fixture")
            store.claim(run.name, stage, "fixture")
            store.transition(run.name, stage, "COMPLETE", "fixture")
    return run


def purpose_replies():
    """Every reply the purpose card asks for, in its own order, then yes.

    Walked through the card's OWN `_shaped`, so the list follows the question
    order the run is actually asked (a campaign's EPISODE LENGTH takes LENGTH's
    slot; a testimonial gains PERMISSION) instead of a hard-coded count."""
    answers, replies = [], []
    for _ in range(60):
        qs = IC._shaped(IC.QUESTIONS, answers)
        #: S75-006: the defaulted recap tail (video model, shape, photos) is never
        #: asked one by one, so the walk ends at the first one -- counting it as a
        #: reply put three answers on a card that asks none of them.
        if len(answers) >= len(qs) or qs[len(answers)].get("defaulted"):
            return replies + ["yes"]
        q = qs[len(answers)]
        if q["id"] == "spend":
            reply = "$25"
        elif q.get("free_text"):
            reply = "Sweet Details Cookie-Decorating Class"
        elif q.get("recommended") is None:
            reply = "1"
        else:
            reply = "recommended"
        a = IC._parse(reply, q)
        assert a and "error" not in a, (q["id"], reply, a)
        replies.append(reply)
        answers.append(a)
    raise AssertionError("the card never reached its recap")


def legacy_replies():
    """The pre-method card's replies (one per question of IC.QUESTIONS)."""
    return IC.example_replies(IC.LEGACY_QUESTIONS)[:-1] + ["1", "yes"]


def drive(run, replies, fmt="text", extra=()):
    """Render before each explicit reply through the supported CLI launcher."""
    argv = ["card", "--step", "--run-dir", str(run), "--format", fmt]
    argv.extend(extra)
    out = io.StringIO()
    with redirect_stdout(out):
        code = F.main(argv)
    for reply in replies:
        out = io.StringIO()
        with redirect_stdout(out):
            code = F.main(argv + ["--reply", reply])
    return code, out.getvalue()


def main():
    replies = purpose_replies()
    with tempfile.TemporaryDirectory(prefix="w3u2-card-") as tmp:
        # -- 1: Claude Code chat launcher, a NEW run --------------------------
        print("[1] a NEW run through the Claude Code chat launcher")
        run = make_run(tmp)
        check("launcher chooses the purpose card for a new run",
              F._purpose_flow_for(str(run), None), True)
        code, text = drive(run, replies)
        check("exit 0", code, 0)
        check_true("the recap locked in", "Locked in" in text)
        method_path = run / "control" / "method.json"
        check_true("control/method.json written", method_path.exists())
        record = json.loads(method_path.read_text(encoding="utf-8"))
        check("purpose recorded", record.get("purpose"), "campaign")
        check("gates A-F planned", record.get("gates"),
              {g: "planned" for g in "ABCDEF"})
        check("factory reads it back", F._method_record(str(run)).get("purpose"),
              "campaign")
        # ...and the run ENTERS the upgraded strategy: `next` now answers with
        # the purpose block and the gate levels instead of the bare command.
        out = io.StringIO()
        with redirect_stdout(out):
            next_code = F.main(["next", "--run-dir", str(run)])
        nxt = json.loads(out.getvalue())
        check("next exits 0", next_code, 0)
        check("next hands out the purpose block",
              (nxt.get("data", {}).get("method") or {}).get("purpose"), "campaign")
        check("the gates were synced into the record",
              sorted(json.loads(method_path.read_text(encoding="utf-8"))["gates"]),
              list("ABCDEF"))

        # -- 2: the Telegram launcher, a NEW run ------------------------------
        print("[2] a NEW run through the Telegram launcher")
        run = make_run(Path(tmp) / "tg")
        code, payload = drive(run, replies, fmt="telegram-json")
        check("exit 0", code, 0)
        sent = json.loads(payload)
        check_true("the one message was built", isinstance(sent, dict) and "send" in sent)
        check_true("control/method.json written",
                   (run / "control" / "method.json").exists())

        # -- 2b: the OpenClaw send launcher (INSTRUCTIONS.md's own Telegram
        # argv names openclaw-json, not telegram-json): the same new run.
        print("[2b] a NEW run through the OpenClaw send launcher")
        run = make_run(Path(tmp) / "oc")
        code, payload = drive(run, replies, fmt="openclaw-json")
        check("exit 0", code, 0)
        sent = json.loads(payload)
        check_true("the one message was built", isinstance(sent, dict) and "send" in sent)
        check_true("control/method.json written",
                   (run / "control" / "method.json").exists())

        # -- 2c: the durable session launcher -- the resume line factory.py
        # itself hands the operator (`card --step --run-dir ... --format
        # session-json`): a NEW run there must enter the strategy too.
        print("[2c] a NEW run through the durable session launcher")
        run = make_run(Path(tmp) / "sess")
        code, payload = drive(run, replies, fmt="session-json")
        check("exit 0", code, 0)
        state = json.loads(payload)
        check_true("the session recorded the lock-in", state.get("done") is True)
        method_path = run / "control" / "method.json"
        check_true("control/method.json written", method_path.exists())
        check("purpose recorded",
              json.loads(method_path.read_text(encoding="utf-8")).get("purpose"),
              "campaign")

        # -- 3: the Studio launcher (what `studio_bridge.py poll` runs) -------
        print("[3] a NEW Studio order through studio_bridge._replay")
        bridge_dir = SKILL / "shared-bridge"
        if str(bridge_dir) not in sys.path:
            sys.path.insert(0, str(bridge_dir))
        import studio_bridge as SB                               # noqa: PLC0415
        run = make_run(Path(tmp) / "studio")
        # poll writes the order marker BEFORE it replays the answers.
        (run / "control" / "studio-order.json").write_text(
            json.dumps({"order_id": "ord-w3u2", "client_id": "c1", "title": "t"}),
            encoding="utf-8")
        capture = io.StringIO()
        with redirect_stdout(capture):
            code, factory_path = SB._replay(str(SKILL), run, replies)
        check("a new Studio order replays without refusal", code, SB.EXIT["ok"])
        check("the launcher it shelled out to is factory.py",
              Path(factory_path).resolve(), Path(F.__file__).resolve())
        check_true("control/method.json written",
                   (run / "control" / "method.json").exists())
        stored = json.loads((run / "control" / "intake-session.json").read_text())
        check("every answer was consumed by its own turn",
              stored["answered_count"], len(replies) - 1)
        check("no turn was silently skipped",
              len(stored.get("events") or []), len(replies))
        # ...and a reply the card refuses still fails closed: a studio marker
        # does not authorize an answer the card would not take one turn at a
        # time, and no method record is claimed without accepted replies.
        bad = make_run(Path(tmp) / "studio-bad")
        (bad / "control" / "studio-order.json").write_text(
            json.dumps({"order_id": "ord-w3u2-bad", "client_id": "c1",
                        "title": "t"}),
            encoding="utf-8")
        capture = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(capture), redirect_stderr(stderr):
            code, factory_path = SB._replay(str(SKILL), bad, ["purple banana"])
        check("a refused Studio reply fails the replay closed",
              code, SB.EXIT["halted"])
        # The refusal is a durable halt, not a stdout line: the named code
        # lives in control/replay-halted.json and on stderr.
        halted_path = bad / "control" / "replay-halted.json"
        halted = (json.loads(halted_path.read_text(encoding="utf-8"))
                  if halted_path.is_file() else {})
        check("bridge exposes a named replay refusal",
              halted.get("reason_code"), "INVALID_OPTION")
        check("the halt names the turn the card refused", halted.get("turn"), 1)
        check_true("the refusal is on stderr, not the stdout wake line",
                   "replay halted at turn 1 (INVALID_OPTION)"
                   in stderr.getvalue())
        check("a halted replay writes no stdout wake line",
              capture.getvalue(), "")
        check("no method record claimed without accepted replies",
              (bad / "control" / "method.json").exists(), False)
        stored = json.loads((bad / "control" / "intake-session.json").read_text())
        check("no answer was silently consumed", stored["answered_count"], 0)

        # -- 4: a RESUMED run is untouched -----------------------------------
        print("[4] a RESUMED run keeps the card it started on")
        run = make_run(Path(tmp) / "resumed", advanced=3)
        # The approved artifacts a resumed run already carries.
        (run / "storyboard").mkdir()
        approved = json.dumps({"state": "approved", "shots": ["s1", "s2"]},
                              indent=2, sort_keys=True)
        (run / "storyboard" / "approval.json").write_text(approved, encoding="utf-8")
        (run / "storyboard" / "gate.json").write_text(approved, encoding="utf-8")
        saved = json.dumps([{"id": "song", "n": 1, "text": "Yes"}], indent=2)
        (run / "card-answers.json").write_text(saved, encoding="utf-8")
        check("launcher keeps the legacy card for a resumed run",
              F._purpose_flow_for(str(run), None), False)
        code, text = drive(run, legacy_replies())
        check("exit 0", code, 0)
        check_true("the legacy recap locked in", "Locked in" in text)
        check("no method.json invented",
              (run / "control" / "method.json").exists(), False)
        check("the approved storyboard artifacts are byte-identical",
              [(run / "storyboard" / n).read_text(encoding="utf-8")
               for n in ("approval.json", "gate.json")], [approved, approved])
        rows = json.loads((run / "card-answers.json").read_text(encoding="utf-8"))
        rows = rows.get("answers") if isinstance(rows, dict) else rows
        check("the resumed run stayed on the legacy list",
              [r["id"] for r in rows], [q["id"] for q in IC.LEGACY_QUESTIONS])

        # -- 5: the explicit switches still win ------------------------------
        print("[5] the explicit switches still win")
        run = make_run(Path(tmp) / "forced-off")
        code, text = drive(run, legacy_replies(), extra=["--no-purpose-flow"])
        check("exit 0", code, 0)
        check("--no-purpose-flow keeps the legacy card",
              (run / "control" / "method.json").exists(), False)
        run = make_run(Path(tmp) / "forced-on", advanced=3)
        code, text = drive(run, replies, extra=["--purpose-flow"])
        check("exit 0", code, 0)
        check_true("--purpose-flow asks the purpose card on a resumed run",
                   (run / "control" / "method.json").exists())
        # A run that already ANSWERED the purpose card stays on it, even when
        # the record itself has not landed yet (its answers carry the id).
        run = make_run(Path(tmp) / "answered", advanced=2)
        (run / "card-answers.json").write_text(json.dumps({"schema_version": 2, "answers": [
            {"id": "purpose", "n": 1, "text": "Grow my business"}]}), encoding="utf-8")
        check("a purpose-answered run resumes on the purpose card",
              F._purpose_flow_for(str(run), None), True)

        # -- 6: the record is derived from the run's OWN answers -------------
        print("[6] derived once from the run's own answers, never invented")
        run = make_run(Path(tmp) / "derived")
        drive(run, replies)
        (run / "control" / "method.json").unlink()
        check("a missing record is rebuilt from card-answers.json",
              F._method_record(str(run)).get("purpose"), "campaign")
        check_true("and written back", (run / "control" / "method.json").exists())
        legacy = make_run(Path(tmp) / "legacy-answers", advanced=1)
        (legacy / "card-answers.json").write_text(json.dumps(
            {"schema_version": 2,
             "answers": [{"id": "length", "n": 1, "text": "60 seconds"}]}),
            encoding="utf-8")
        check("no PURPOSE answer -> no record",
              F._method_record(str(legacy)), None)
        check("and nothing is written",
              (legacy / "control" / "method.json").exists(), False)
        bare = make_run(Path(tmp) / "bare")
        check("a run with no answers has no record",
              F._method_record(str(bare)), None)
        check("and nothing is written",
              (bare / "control" / "method.json").exists(), False)

    print("\ntest_factory_card_purpose_w3u2: %d checks, %d failures"
          % (CHECKS, len(FAILS)))
    for f in FAILS:
        print("  FAIL %s" % f)
    if FAILS:
        return 1
    print("PASS")
    return 0


def test_factory_card_purpose_w3u2():
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())

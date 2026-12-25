#!/usr/bin/env python3
"""S75-W06-U2: continuity-bible advancement through the registry's
executable path, real advancement of the seven downstream stages, and
automatic continuation after storyboard approval.

Proves (findings D08, D33; Skill 75 sections 5.1 item 9, 8.6):
  * the registry runbook row for continuity-bible is a REAL executable (the
    stage runner), not an instruction string with a placeholder, and it runs
    end to end from the command the registry hands out;
  * once the reconciler is wired into the registry (one register() call),
    factory's registry executable path advances continuity-bible from its
    proven artifacts with NO separate manual action;
  * after continuity-bible completes, all seven downstream stages
    (storyboard, image-keyframes, video-generation, qc-retakes, assembly,
    final-qc, delivery) really advance to COMPLETE and `next` traverses to
    run-complete — not merely storyboard eligibility;
  * storyboard approval resumes the pipeline automatically: the decision and
    its continuation enqueue land together, and `next` hands out the video
    command with no further "shall I continue?" prompt.

Run: python3 scripts/core/storyboard_director/test_registry_advancement.py
(stdlib, no spend)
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
import json
import os
import sqlite3
import subprocess
import sys
import tempfile

CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CORE not in sys.path:
    sys.path.insert(0, CORE)

import character_continuity.stage as ST                   # noqa: E402
import kie_dispatch.model_lock as ML                      # noqa: E402
import storyboard_director.approval_package as AP         # noqa: E402
import storyboard_director.approval_runner as AR          # noqa: E402
import state_store as SS                                  # noqa: E402
from batch_mode import batch as BATCH                     # noqa: E402

sys.path.insert(0, os.path.join(CORE, "intake_preflight"))
import factory as FACTORY                                 # noqa: E402
from test_factory_method_agnes import confirmed_fixture, complete_fixture_stage, storyboard_fixture
from test_production_process import approve_script, seal_stage

STAGES = [s for s, _ in BATCH.STAGES]
VIDEO_MODEL_ROW = "video-generation"
VIDEO_MODEL = "kling-3.0/video"
#: The card's first length option, and the master length it plans to
#: (master_length.END_EARLY_S: a 60 s ad ends at 58 s).
CHOSEN_LENGTH_S = 60
MASTER_S = 58
FAILS = []


def check(name, cond, detail=""):
    print("%s: %s%s" % ("ok" if cond else "FAIL", name, "" if cond else " (%s)" % (detail,)))
    if not cond:
        FAILS.append(name)


def qc_record(run_id="run1"):
    return {"schema_version": "1.0.0", "check_id": "continuity-dna-1",
            "run_id": run_id, "stage": "continuity-bible", "check": "continuity",
            "verdict": "PASS",
            "evidence": {"summary": "Character DNA, product DNA and style "
                                    "bible records agree across every shot."},
            "checker_version": "1.0.0",
            "reviewer": {"identity": "qc-reviewer-1", "session": "s1",
                         "authority": "qc"}}


def _write_research(run):
    """The research stage's own runner writes the artifacts its contract names.

    ``research.render`` writes ``research/evidence.json`` and
    ``research/manifest.json`` (the manifest carries the contract's ``files``
    and ``digest`` keys). The brief is the repository's own research fixture and
    ``gather=False`` keeps the run offline, like every other fixture here.
    """
    import research_engine.research as R
    with open(os.path.join(CORE, "research_engine", "fixtures",
                           "research_claims.json"), encoding="utf-8") as fh:
        brief = json.load(fh)["accept"]
    with open(os.path.join(run, "brief.json"), "w", encoding="utf-8") as fh:
        json.dump(brief, fh)
    env, code = R.run_stage(brief, run, run_id="run1", gather=False)
    assert code == R.EXIT["ok"], env


def _write_story(run):
    """``creative/story.json`` in the twelve-beat shape ``story_arc`` validates,
    checked by that validator before it is written."""
    import story_arc.story_arc as SARC
    doc = {"story_id": "registry-fixture", "beats": list(SARC.BEATS),
           "product_reveal": 8}
    result = SARC.validate_story(doc)
    assert result["outcome"] == "ok", result
    os.makedirs(os.path.join(run, "creative"), exist_ok=True)
    with open(os.path.join(run, "creative", "story.json"), "w",
              encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)


def _write_blueprint(run):
    """``creative/blueprint.json`` as the shipped ``method_plan`` fixture
    carries it: ``story_beats[]`` with song windows and ``music_cues[]``.

    The creative-strategy contract names this record beside ``story.json``, and
    the step gate measures it. The repository's own blueprint fixture is used
    rather than an invented stub, so the storyboard review and the shot planner
    read the same shape their own tests already prove.
    """
    src = os.path.join(CORE, "method_plan", "fixtures", "blueprint-90s.json")
    with open(src, encoding="utf-8") as fh:
        doc = json.load(fh)
    os.makedirs(os.path.join(run, "creative"), exist_ok=True)
    with open(os.path.join(run, "creative", "blueprint.json"), "w",
              encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)


#: The sung sheet the script-lyrics stage carries: first-person, one idea per
#: line, no product or claim wording, so ``lyric_writer.validate_lyrics``
#: accepts it with no brief at all.
LYRIC_LINES = (
    {"line_id": "l1", "text": "I woke before the sun again"},
    {"line_id": "l2", "text": "I carried every hour alone"},
    {"line_id": "l3", "text": "I found a way to start again"},
    {"line_id": "l4", "text": "I am ready for my new chapter"},
    {"line_id": "l5", "text": "I will not wait another year"},
)


def _write_lyrics(run):
    """``creative/lyrics.json`` as ``lyric_writer`` reads it, validated by its
    own ``validate_lyrics`` (the same call the step gate's validator makes)."""
    import lyric_writer.lyric_writer as LW
    doc = {"lines": [dict(line) for line in LYRIC_LINES]}
    result = LW.validate_lyrics(doc["lines"], None)
    assert result["outcome"] == "ok", result
    os.makedirs(os.path.join(run, "creative"), exist_ok=True)
    with open(os.path.join(run, "creative", "lyrics.json"), "w",
              encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)


def _write_method(run):
    """``control/method.json`` by the card's OWN writer, the function
    ``intake_session`` calls at recap confirmation.

    The music stage's seal validator judges the picked song against the chosen
    length it reads from this record, so the record must exist before the song
    is sealed. The purpose is a lesson: the card's own supported purpose, and
    the one that adds no campaign trailer stage to ``next``.
    """
    from choice_card.intake_card import intake_card as CARD
    qs = [CARD._purpose_q(),
          next(q for q in CARD.QUESTIONS if q["id"] == "length")]
    record = CARD._method_record([{"id": "purpose", "n": 3},
                                  {"id": "length", "n": 1}], qs)
    assert record and record.get("chosen_length_s") == CHOSEN_LENGTH_S, record
    with open(os.path.join(run, "control", "method.json"), "w",
              encoding="utf-8") as fh:
        json.dump(record, fh)


def _write_picked_song(run):
    """A real, measurable master at the path ``song_choices.picked_song`` names,
    at the length ``master_length`` plans for the chosen ad length.

    The music contract asks for a media file over 100 kB that ffprobe can
    measure; stdlib ``wave`` makes exactly that offline, and its measured
    duration is the 58 seconds a 60-second ad is planned to (END_EARLY_S).
    """
    import wave
    path = os.path.join(run, "music", "picked-song.mp3")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(1)
        w.setframerate(8000)
        w.writeframes(b"\x80" * (MASTER_S * 8000))
    return path


def _write_finished_bible(run):
    """The finished continuity bible, written the way ``character_approval``
    writes it: ``save_bible`` then the versioned ``approve`` event.

    The stage contract names ``character/bible.json`` (schema, revision,
    characters) and ``character/approval.json`` with status ``approved``.
    ``approve`` refuses an unseen artifact, so the cards are presented first,
    exactly as the stage does.
    """
    import character_bible.character_approval as CA
    refs = os.path.join(run, "character", "refs")
    os.makedirs(refs, exist_ok=True)
    image = os.path.join(refs, "mia-close-up.png")
    with open(image, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    CA.save_bible(run, CA.bible_from_entries([{
        "name": "Mia", "role": "protagonist",
        "background": "raised in the same town she now works in",
        "appearance": "brown eyes and short dark hair",
        "voice_notes": "warm, low and unhurried",
        "images": {"close-up": image},
    }]))
    CA.present(run)
    result = CA.approve(run, "approve the character bible",
                        approved_by="fixture-client", run_id="run1")
    assert result["status"] == CA.APPROVED, result


def _step_gate():
    """The shipped step gate module, or None when this tree carries none.

    Read the same way ``character_continuity.stage`` reads it, so the fixture
    seals through the production gate itself and never re-implements one.
    """
    getter = getattr(ST, "step_gate_module", None)
    if getter is not None:
        try:
            return getter()
        except Exception:                           # noqa: BLE001
            return None
    path = os.path.join(CORE, "step_gate", "step_gate.py")
    if not os.path.exists(path):
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location("step_gate_fixture", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _seal_through_music(run):
    """Seal every stage the shipped chain requires before continuity-bible.

    The gate refuses a stage whose predecessor has no seal, so a real run
    carries one seal per earlier stage. Each is made by the gate's own writer —
    ``cmd_init`` once, then ``cmd_open`` and ``cmd_seal`` over the artifacts the
    shipped contract declares for that stage — never by writing a file the gate
    happens to accept. Two distinct fixture identities are the maker/checker
    pair, because the gate refuses self-review.
    """
    SG = _step_gate()
    if SG is None:
        return                  # no step gate on this tree: the stage gate alone
    doc = SG.load_contract()
    order = doc["order"]
    if not os.path.exists(SG.key_path(run)):
        SG.cmd_init(run)
    for stage in order[:order.index(ST.STAGE)]:
        SG.cmd_open(run, stage, doc)
        SG.cmd_seal(run, stage, "fixture-builder", "fixture-checker", doc)


def make_run(up_to=None, storyboard_files=True):
    """Run dir: state store with the 12 stages, continuity records, and the
    storyboard plan. ``up_to`` completes every row before that stage."""
    run = os.path.join(tempfile.mkdtemp(prefix="sbreg-"), "run1")
    os.makedirs(os.path.join(run, "control"))
    confirmed_fixture(run)
    # This fixture explicitly represents a historical Kling 3 run. That
    # provider is absent from today's four-option card: do not invent a new
    # offered option, reuse its H3 ordinal, or replace the prior choice.
    control = os.path.join(run, "control")
    os.replace(os.path.join(control, "intake-session.json"),
               os.path.join(control, "fixture-current-menu-seed.json"))
    answers_path = os.path.join(run, "card-answers.json")
    with open(answers_path, encoding="utf-8") as fh:
        answers = json.load(fh)
    model_row = next(row for row in answers["answers"] if row["id"] == "model")
    model_row.update(n=None, text="Kling 3.0", value=VIDEO_MODEL,
                     legacy_explicit_provider=VIDEO_MODEL)
    with open(answers_path, "w", encoding="utf-8") as fh:
        json.dump(answers, fh)
    # Written directly, not via lock_run_model: a new Kling lock is refused
    # now; this row is a run from before that.
    with sqlite3.connect(os.path.join(control, "state.sqlite3")) as con:
        con.execute(ML._LOCK_DDL)
        con.execute("INSERT OR REPLACE INTO video_model_lock"
                    " VALUES('run1', ?, 'then', 1)", (VIDEO_MODEL,))
    os.makedirs(os.path.join(run, "continuity"))
    json.dump({"schema_version": "1.0.0", "characters": {"mia": {"wardrobe_ids": ["w1"]}},
               "product": {"visible_in_storyboard": True}, "style": "Lifelike 3D", "fixture": True},
              open(os.path.join(run, "continuity", "bible.json"), "w"))
    json.dump([qc_record()], open(os.path.join(run, "continuity",
                                               "qc-records.json"), "w"))
    json.dump({"continuity-dna-1": "agent-writer-1"},
              open(os.path.join(run, "continuity", "makers.json"), "w"))
    # The stages before continuity-bible, written by their own writers: the
    # shipped step gate seals each one from these files, and the continuity
    # stage cannot open until its predecessor is sealed.
    _write_research(run)
    _write_story(run)
    _write_blueprint(run)
    _write_lyrics(run)
    _write_method(run)
    _write_picked_song(run)
    _write_finished_bible(run)
    if storyboard_files:
        sb = os.path.join(run, "storyboard")
        os.makedirs(sb)
        shots, contracts, stills = [], {}, {}
        for i in range(1, 4):
            sid = "s%d" % i
            shots.append({"shot_id": sid, "song_start": (i - 1) * 8.0,
                          "song_end": (i - 1) * 8.0 + 8.0,
                          "story_stage": "frozen", "location_id": "kitchen",
                          "character_ids": ["mia"], "wardrobe_ids": ["w1"],
                          "continuity_constraints": [], "lyric_line_ids": ["l%d" % i],
                          "visual_objective": "beat %d" % i,
                          "product_visibility": "none",
                          "camera_direction": "close-up %d" % (i % 3),
                          "reference_assets": [],
                          "image_model_capability_request": {},
                          "video_model_capability_request": {},
                          "negative_constraints": [], "cost_estimate": 10,
                          "qc_requirements": ["speaker-visibility"],
                          "status": "planned"})
            contracts[sid] = {"lyric_text": "line %d" % i,
                              "viewer_understanding": "she is stuck %d" % i,
                              "character_action": "sitting at table %d" % i,
                              "visible_emotion": "stuck"}
            stills[sid] = os.path.join(sb, sid + ".png")
            open(stills[sid], "wb").write(b"png-%d" % i)
        json.dump({"shots": shots}, open(os.path.join(sb, "shot-list.json"), "w"))
        json.dump(contracts, open(os.path.join(sb, "contracts.json"), "w"))
        json.dump(stills, open(os.path.join(sb, "stills.json"), "w"))
        storyboard_fixture(run, shots=shots, contracts=contracts, stills=stills)
    if up_to:
        for stage in STAGES[:STAGES.index(up_to)]:
            complete_fixture_stage(run, stage)
            if stage == "script-lyrics":
                approve_script(run)
    _seed_gate4(run)
    _seal_through_music(run)
    # S75-002: a stage that already completed carries its seal too. The
    # reconciler only moves a lagging row to COMPLETE when the gate proves the
    # stage, and `next` only opens the following stage on the sealed chain.
    # Sealing here is the crash window the reconciler serves: the seal landed,
    # the row write did not.
    seal_after = ["continuity-bible"]
    if up_to and STAGES.index(up_to) > STAGES.index("continuity-bible"):
        seal_after += STAGES[STAGES.index("continuity-bible") + 1:STAGES.index(up_to)]
    for stage in seal_after:
        seal_stage(run, stage)
    return run


def _seed_gate4(run):
    """The Gate 4 sources a real run carries, then ONE recap and the operator's
    Go bound to its digest. `factory.py next` reads exactly these before it may
    hand out the paid video stage: picked song + its digest, the locked video
    model and the spend ledger. Without them the stage correctly refuses with
    FINAL_RECAP_MISSING.

    The master is the measurable file the music contract seals (see
    ``_write_picked_song``), never a marker string: the step gate re-measures it.
    """
    import hashlib
    import final_recap as FR
    import spend_ledger as L
    master = _write_picked_song(run)
    os.makedirs(os.path.join(run, "song-choices"), exist_ok=True)
    with open(master, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    json.dump({"pick": 1, "label": "warm-live-band", "sha256": digest},
              open(os.path.join(run, "song-choices", "pick.json"), "w"))
    assert ML.read_locked_model(os.path.join(run, "control", "state.sqlite3"), "run1") == VIDEO_MODEL
    L.init_run(os.path.join(run, "spend.sqlite3"), "run1", 10_000_000)
    doc = FR.build(run)
    FR.record_go(run, {"schema": FR.GO_SCHEMA, "decision": "GO",
                       "operator": "Test Operator",
                       "at_utc": "2026-10-22T00:00:00Z",
                       "recap_digest": doc["recap_digest"]})


class A:
    def __init__(self, run):
        self.run_dir = run


def nxt(run):
    return FACTORY.cmd_next(A(run))


def _final_qc_fixture(run):
    """Run the real independent QC gate over explicitly synthetic fixture input."""
    import qc_gate
    from choice_card.intake_card import delivery_outbox as outbox
    record = qc_record()
    record.update(stage="final-qc", check_id="registry-final-continuity",
                  evidence={"summary": "Offline registry fixture: continuity input agrees with its declared cast and style."},
                  reviewer={"identity": "final-qc-reviewer", "session": "fixture-final-session", "authority": "qc"})
    result = qc_gate.evaluate("run1", "final-qc", [record],
                              {record["check_id"]: "registry-assembly-maker"}, ["continuity"])
    assert result["gate"] == "PASS", result
    result.update(producer=FACTORY.STAGE_REGISTRY["final-qc"]["qc_producer"],
                  records=[record], fixture=True)
    # S75-011: the declared final-qc artifact is qc/final-qc-verdict.json (the
    # file qc_gate.py writes). final-qc/record.json was written by nothing and
    # is read by nothing, so the verdict goes where the collector reads it.
    outbox._write_json(os.path.join(run, "qc", "final-qc-verdict.json"), result)


def _delivery_fixture(run):
    """The existing durable outbox with a named local fake transport, never a remote send."""
    from choice_card.intake_card import delivery_outbox as delivery
    origin = delivery.load_origin(run) or delivery.save_origin(run, delivery.origin_record(
        tenant_id="registry-fixture", account_id="fixture-client", channel="terminal",
        conversation_id="offline-registry-fixture"))
    envelope = delivery.build_envelope("run1", origin["tenant_id"], "registry-final-package", "delivery", 1,
                                        origin, text="Synthetic local registry fixture delivery.",
                                        approval_state="not-required", allowed_actions=())
    box = delivery.Outbox(run)
    queued = box.enqueue(envelope)
    def local_fake_transport(piece):
        return {"destination": "terminal/offline-registry-fixture", "status": "delivered",
                "message_id": "fixture-ack/" + piece["piece_id"], "transport": "local-fixture"}
    result = box.resume(local_fake_transport)
    assert result["sent"] and not result["failed"] and not result["uncertain"], result
    # Only THIS delivery package's pieces are journalled. Earlier stages leave
    # their own pieces in the shared outbox; folding those receipts in here
    # claimed one destination for work this stage never sent, which the
    # collector rightly reads as a duplicate send.
    ours = set(piece["piece_id"] for piece in queued)
    pieces = [piece for piece in box.pieces() if piece["piece_id"] in ours]
    assert all(piece["state"] == delivery.SENT and piece.get("receipt") for piece in pieces)
    delivery._write_json(os.path.join(run, "delivery", "receipts.json"),
                         [piece["receipt"] for piece in pieces])


def complete_row(run, stage):
    """The runbook loop's real output writers followed by legal Store transitions."""
    if stage == "final-qc":
        _final_qc_fixture(run)
    elif stage == "delivery":
        _delivery_fixture(run)
    complete_fixture_stage(run, stage)
    # S75-002: the row and its seal travel together; without the seal the next
    # stage cannot open. Nothing downstream is sealed yet, so the seal records
    # exactly the files this stage just wrote.
    seal_stage(run, stage)


def test_registry_row_is_a_real_executable():
    rows, path = FACTORY._runbook_rows()
    row = rows.get("continuity-bible") or {}
    check("runbook carries the continuity-bible row", bool(row.get("command")), row)
    check("registry entrypoint is the stage runner, not a placeholder",
          "character_continuity/stage.py advance" in row.get("command", "")
          and "<required-checks>" not in row.get("command", ""), row)
    # and the command actually runs: the registry's executable path end to end
    import shlex
    run = make_run()
    # The registry publishes placeholders for the caller to substitute:
    # stage_commands.json declares `{RUN}` / `{RUN_ID}`, the Markdown runbook
    # spells the same two `$RUN` / `$RUN_ID`. Both are filled, so the row is
    # really walked against this run's folder.
    fills = {"$RUN_ID": "run1", "$RUN": run, "{RUN_ID}": "run1", "{RUN}": run}
    argv = []
    for tok in shlex.split(row["command"]):
        for placeholder, value in fills.items():
            tok = tok.replace(placeholder, value)
        argv.append(tok)
    res = subprocess.run([sys.executable] + argv[1:], capture_output=True,
                         text=True, cwd=os.path.dirname(os.path.dirname(CORE)))
    out = json.loads(res.stdout)
    check("registry entrypoint runs end to end",
          res.returncode == 0 and out.get("outcome") == "advanced"
          and out["row"]["state"] == "COMPLETE", (res.returncode, res.stderr[-200:], out))


def test_continuity_advances_through_the_registry():
    run = make_run(up_to="continuity-bible")
    ST.register(FACTORY._RECONCILIERS)      # one call: the registry wiring
    try:
        env = nxt(run)                      # the registry's executable path
        got = [r for r in (env.get("data", {}).get("reconciled") or [])
               if r.get("stage") == "continuity-bible"]
        check("registry reconciled continuity-bible from its proven artifacts",
              got and got[-1]["to_state"] == "COMPLETE", env.get("data"))
        with SS.Store(os.path.join(run, "control", "state.sqlite3")) as st:
            check("continuity-bible row COMPLETE, no manual action",
                  st.get("run1", "continuity-bible")["state"] == "COMPLETE")
        check("next moves past continuity-bible to storyboard",
              env["data"]["stage"] == "storyboard", env["data"])
    finally:
        FACTORY._RECONCILIERS.pop("continuity-bible", None)


def test_seven_downstream_stages_really_advance():
    run = make_run(up_to="continuity-bible", storyboard_files=True)
    ST.register(FACTORY._RECONCILIERS)
    try:
        # continuity first, through the registry
        env = nxt(run)
        check("continuity-bible reconciled before the walk",
              env["data"].get("reconciled")
              and env["data"]["stage"] == "storyboard", env["data"])
        # storyboard: the real approval gate, then the registry's own
        # storyboard reconciler proves it from the approval artifacts
        w_events = []
        AR.run(run, lambda m, imgs: w_events.append(("m", m, imgs)))
        r = AR.run(run, lambda m, imgs: w_events.append(("m", m, imgs)), reply="GO")
        check("storyboard approved through the in-chat gate",
              r["action"] == "approved" and AR.gate_open(run), r)
        # S75-002: the approval writes the artifacts the storyboard contract
        # names; seal them so the reconciler can prove the row and the next
        # stage can open.
        seal_stage(run, "storyboard")
        env = nxt(run)
        rec = [x for x in (env["data"].get("reconciled") or [])
               if x.get("stage") == "storyboard"]
        check("storyboard row reconciled from its approval artifacts",
              rec and rec[-1]["to_state"] == "COMPLETE", env["data"])
        walked = ["storyboard"]
        # the remaining six: each `next` hands out its registry row, each
        # row advances to COMPLETE — real advancement, one stage at a time
        for stage in ST.DOWNSTREAM_STAGES[1:]:
            env = nxt(run)
            check("next hands out %s" % stage,
                  env["data"].get("stage") == stage, env.get("data"))
            complete_row(run, stage)
            walked.append(stage)
        check("all seven downstream stages walked in order",
              walked == list(ST.DOWNSTREAM_STAGES), walked)
        with SS.Store(os.path.join(run, "control", "state.sqlite3")) as st:
            states = {s: st.get("run1", s)["state"] for s in ST.DOWNSTREAM_STAGES}
        check("all seven rows COMPLETE",
              all(v == "COMPLETE" for v in states.values()), states)
        env = nxt(run)
        check("registry traverses to run-complete",
              env["reason_code"] == "run-complete", env)
        check("no approval cache was fabricated",
              not os.path.exists(os.path.join(run, "control", "approvals.json")))
        check("current decisions, independent QC and actual receipts prove delivery",
              env["data"].get("completion", {}).get("delivered") is True,
              env["data"].get("completion"))
    finally:
        FACTORY._RECONCILIERS.pop("continuity-bible", None)


def test_approval_resumes_the_pipeline_automatically():
    run = make_run(up_to=VIDEO_MODEL_ROW, storyboard_files=True)
    sent = []
    AR.run(run, lambda m, imgs: sent.append((m, imgs)))
    r = AR.run(run, lambda m, imgs: sent.append((m, imgs)), reply="GO")
    check("approval returns the continuation it enqueued",
          r["action"] == "approved"
          and r["continuation"]["stage"] == "video-generation", r)
    q = json.load(open(os.path.join(run, "control", "continuation-queue.json")))
    check("continuation queued beside the decision",
          len(q) == 1 and q[0]["status"] == "queued"
          and q[0]["event"] == "storyboard-approved", q)
    check("continuation carries the registry's own next action",
          "kie_dispatch" in (q[0].get("next_action") or ""), q[0])
    env = nxt(run)
    check("pipeline resumes with the video command, no prompt needed",
          env["outcome"] == "ok" and env["data"]["stage"] == "video-generation"
          and env["data"].get("command"), env)
    check("no waiting state after a valid approval",
          env["reason_code"] != "storyboard-approval-required", env["reason_code"])


if __name__ == "__main__":
    test_registry_row_is_a_real_executable()
    test_continuity_advances_through_the_registry()
    test_seven_downstream_stages_really_advance()
    test_approval_resumes_the_pipeline_automatically()
    print("FAIL (%d): %s" % (len(FAILS), ", ".join(FAILS)) if FAILS else "ALL PASS")
    sys.exit(1 if FAILS else 0)

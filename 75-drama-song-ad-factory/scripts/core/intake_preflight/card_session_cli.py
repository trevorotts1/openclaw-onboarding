"""Shared durable card adapter for the factory and direct intake-card CLI.

A chat is asked from one of two cards, and ``_asks_from_file`` is the one place
that picks:

  * ``mini-app/ui/questions.json``, the file the mini app reads, through
    ``questionnaire.py``: every new chat once ``engine_enabled`` is on;
  * today's card (``intake_card``, ``intake_session``) while it is off. Today's
    flow reads that card's answers (purpose, episode length, budget, photos).

A chat keeps the card it began with, whatever the switch says later. When it is
locked in, the answers of the file go to the engine (``factory.engine_order``),
and only there: the flow of today cannot read them. Apart from that the adapter
changes transport and persistence only.
"""
import contextlib
import importlib
import json
import os
import sys
import tempfile
from pathlib import Path

EXIT = {"ok": 0, "waiting": 2, "parked": 3, "rejected": 4, "error": 1}
SCHEMA = "blackceo.intake-session/cli/v1"
#: The saved chat of a client who is asked from questions.json.
FILE_CARD = "blackceo.intake-session/questions-file/v1"
SETTINGS = Path(__file__).resolve().parents[3] / "references" / "engine-settings.json"


def engine_enabled():
    """The one switch (U40): off unless the settings file says true. Only a new chat and a new
    mini app order ask it; what has begun stays where it began."""
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))["engine_enabled"] is True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _asks_from_file(a, card, purpose_flow):
    """True when this chat is asked from questions.json (see the top of this file)."""
    def saved(path):
        try:
            doc = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = None                   # today's card reports an unreadable file
        return doc if isinstance(doc, dict) else {}
    if _session_path(a).exists():
        return saved(_session_path(a)).get("schema") == FILE_CARD
    launch = getattr(a, "run_state_file", "")
    launch = saved(launch) if launch else {}
    if launch.get("intro_shown"):
        return launch.get("intake_card") == FILE_CARD
    run_dir = getattr(a, "run_dir", "")  # without one (SKILL.md), only the run state says new
    return ((bool(purpose_flow) or not run_dir) and getattr(a, "purpose_flow", None) is None
            and card._run_history(run_dir) is None and engine_enabled())


def _error(code, detail):
    return {"done": False, "answers": [], "outcome": "error",
            "reason_code": code, "message": code + ": " + detail,
            "question_id": None, "question_digest": None,
            "answered_count": 0, "total_count": None}


def _session_path(a):
    if getattr(a, "run_dir", ""):
        return Path(a.run_dir) / "control" / "intake-session.json"
    return Path(a.run_state_file).resolve().with_name("intake-session.json")


def _intro(a, purpose_flow, session, from_file=False):
    """Return (intro message or None, frozen flow).

    No pending question is recorded behind the intro: the first question is
    presented by the following no-reply invocation. The existing run-state
    document is preserved, including unrelated owner fields.
    """
    path_text = getattr(a, "run_state_file", "")
    if not path_text:
        return None, purpose_flow
    path = Path(path_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    with session.session_lock(path.with_name(path.name + ".intake-launch.lock")):
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if not isinstance(state, dict):
            raise ValueError("run state must be a JSON object")
        saved_flow = state.get("intake_purpose_flow")
        if saved_flow is not None:
            if not isinstance(saved_flow, bool):
                raise ValueError("saved intake flow must be boolean")
            if getattr(a, "purpose_flow", None) is None:
                purpose_flow = saved_flow
        if (getattr(a, "reply", []) or getattr(a, "seed_answers_file", None)
                or state.get("intro_shown") or _session_path(a).exists()):
            return None, purpose_flow
        from choice_card.intake_card import intro, questionnaire
        if from_file:
            words = intro.build(questionnaire.load_questions()["main_question_count"])
            state["intake_card"] = FILE_CARD
        else:
            words = intro.INTRO
        state["intro_shown"] = True
        state["intake_purpose_flow"] = bool(purpose_flow)
        fd, tmp = tempfile.mkstemp(prefix=".intake-intro-", suffix=".json", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(state, out, indent=2, sort_keys=True)
                out.write("\n")
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return words, purpose_flow


def _to_the_engine(a, path, locked_in):
    """What the run needs of a chat: where the client is (a question of the engine goes to that chat),
    and at the end the locked-in answers. ``questionnaire`` saved the order beside the chat.

    Nothing that goes wrong here costs the client a message: a run whose start did not work is on the
    engine's list, and the next ``factory.py resume`` starts it or says what is wrong."""
    run = path.parent.parent if path.parent.name == "control" else path.parent
    try:
        if getattr(a, "target", ""):
            from choice_card.intake_card import delivery_outbox
            with contextlib.suppress(delivery_outbox.OriginConflict):       # it knows its chat already
                delivery_outbox.save_origin(str(run), {"channel": "telegram", "conversation_id": a.target})
        if locked_in:
            order = run / "control" / "order.json"
            if not order.exists():           # a chat without a run folder keeps its files in one place
                order.parent.mkdir(exist_ok=True)
                os.replace(path.with_name("order.json"), order)
            from intake_preflight import factory
            factory.start_engine_run(run)
    except Exception as why:                 # noqa: BLE001 - see above
        print("engine: %s: %r" % (run, why), file=sys.stderr)


def _read_photos(paths):
    """[(picture file, upload id)] for the chat pictures on this turn, or [].
    A file that is not a JPG, PNG or WEBP picture is refused before anything is
    kept: nothing is copied and no answer changes."""
    shots = []
    if not paths:
        return shots
    from engine import decisions                   # the one 12-byte picture reading
    for raw in paths:
        src = Path(str(raw)).expanduser()
        if not src.is_file() or not decisions._is_picture(src):
            raise ValueError("%s is not a JPG, PNG or WEBP picture; ask the client to send it "
                             "again as a JPG or PNG." % src.name)
        shots.append((src, "u_" + os.urandom(12).hex()))
    return shots


def _place_photos(run_root, shots):
    """Put the chat pictures where the run's order looks for them
    (intake/uploads/<upload id>.jpg, as engine_order reads them)."""
    from engine import decisions
    for src, upload_id in shots:
        decisions._put_picture(src, run_root, "intake/uploads/%s.jpg" % upload_id)


def _file_turn(a, session):
    """One turn of a chat asked from questions.json: at most one reply, saved
    before the next message goes out.

    The file is kept with the chat, so an update cannot change the choices under
    a question the client is looking at. Only the client's own plan is looked at
    again on every turn: when it came or went, what the client sees because of it
    is shown again before a reply counts. A picture the client sent in chat rides
    on the same turn (--photo) and goes into the answer's photo box, as the page
    keeps it."""
    from choice_card.intake_card import questionnaire
    if getattr(a, "seed_answers_file", None):
        raise ValueError("earlier answers cannot be loaded into this card; ask the client")
    path = _session_path(a)
    path.parent.mkdir(parents=True, exist_ok=True)
    replies = list(getattr(a, "reply", None) or [])
    photo_box = getattr(a, "photo_box", None)
    shots = _read_photos(getattr(a, "photo", None))
    photo_ids = [upload_id for _, upload_id in shots]
    run_root = path.parent.parent if path.parent.name == "control" else path.parent
    with session.session_lock(str(path) + ".lock"):
        new = not path.exists()
        state = ({"schema": FILE_CARD, "created_at": session._now(), "events": [], "answers": {},
                  "done": False, "questions": questionnaire.load_questions(),
                  "profile": _profile(a, questionnaire)}
                 if new else json.loads(path.read_text(encoding="utf-8")))
        if photo_ids and state["done"]:
            raise ValueError("The interview is already locked in; send the photo to the run.")

        def talk(said, photos=()):
            return questionnaire.conversation(
                said, questions=state["questions"], profile=state["profile"],
                answers=state["answers"], save_dir=str(path.parent),
                photos=photos, photo_box=photo_box)

        def show(turn):
            pending = {"id": turn["next"] or "recap", "message": turn["message"]}
            state["pending"] = dict(pending, digest=session._digest(pending))

        before = None
        if not (new or state["done"]):
            state["profile"].setdefault("own_plan_ready", False)      # begun before the chat had it
            before = talk([])["message"]
            state["profile"].update(_own_plan())
        turn = talk([])
        changed = before not in (None, turn["message"])
        if new or changed:
            state["answers"] = turn["answers_by_id"]
            show(turn)
        shown, reason = state["pending"], None
        if replies:
            given = (getattr(a, "question_id", None), getattr(a, "question_digest", None))
            reason = ("INTAKE_ALREADY_CONFIRMED" if state["done"] else
                      "QUESTION_NOT_PRESENTED" if new else
                      "ONE_REPLY_AT_A_TIME" if len(replies) > 1 else
                      "ANSWER_SOURCE_REQUIRED" if getattr(a, "reply_source", "client") != "client" else
                      "QUESTION_ID_MISMATCH" if changed or given[0] not in (None, shown["id"])
                      or given[1] not in (None, shown["digest"]) else None)
        message = questionnaire.LOCKED_IN if state["done"] else shown["message"]
        if reason == "QUESTION_ID_MISMATCH":
            message = session.QUESTION_CHANGED_TEXT + "\n\n" + message
        if replies and reason is None:
            turn = talk(replies, photos=photo_ids)
            fits = turn["exit_code"] == 0
            state["events"].append({
                "sequence": len(state["events"]) + 1, "raw_answer": replies[0], "source": "client",
                "source_ref": getattr(a, "answer_source_ref", None), "at_utc": session._now(),
                "question_id": shown["id"], "question_digest": shown["digest"], "accepted": fits})
            if fits:
                state["answers"], state["done"] = turn["answers_by_id"], turn["done"]
                _place_photos(run_root, shots)
                message = turn["message"]
                # after "Not yet" the Permission question is still the one waiting
                show(talk([]) if turn["outcome"] == "waiting_permission" else turn)
            else:                        # R-INT-8: how to answer, then the same question
                reason, message = "INVALID_OPTION", turn["message"] + "\n\n" + shown["message"]
        elif photo_ids:                  # the picture alone, with no reply to answer
            turn = talk([], photos=photo_ids)
            state["answers"] = turn["answers_by_id"]
            _place_photos(run_root, shots)
            show(turn)
            message = turn["message"]
        if new or changed or replies or photo_ids:
            session._write(path, state)
    _to_the_engine(a, path, state["done"])
    return {"done": state["done"], "answers": turn["answers"], "message": message,
            "outcome": "waiting" if reason else "ok",
            "reason_code": reason or ("INTAKE_CONFIRMED" if state["done"] else "INTAKE_WAITING"),
            "question_id": None if state["done"] else state["pending"]["id"],
            "question_digest": None if state["done"] else state["pending"]["digest"],
            "answered_count": len(turn["answers"]), "total_count": turn["total"],
            "session_path": str(path), "pending": state["pending"]}


def _profile(a, questionnaire):
    """What this computer has, for the choices and the one tip (R-INT-10). No key is read,
    only whether one is set."""
    from engine import roads
    key = roads.load()["roads"]["openrouter"]["key_env"]
    return {"runtime": getattr(a, "runtime", None) or roads.profile_for(),
            "openrouter": bool(os.environ.get(key)),
            "ultra_priced": questionnaire.ultra_priced({}), **_own_plan()}


def _own_plan():
    """May the client's own plan be picked here, and the one line about it (T04-23, R-VID-9).

    The engine's `video_generic` is the one judge, as for the mini app
    (studio_bridge.own_plan_line). Any fault in it is a no: the chat goes on. Only the yes
    or no and that line are kept: never the plan's key, its name or an address."""
    try:
        from engine import video_generic
        line = video_generic.plan_line(video_generic.OWN)
    except Exception:  # noqa: BLE001 - never stop a chat on this
        line = None
    return {"own_plan_ready": bool(line), "own_plan_line": line}


def _emit(a, state, stdout):
    fmt = getattr(a, "format", "text")
    if fmt == "session-json":
        payload = dict(state, format="session-json", version=1, schema=SCHEMA)
        json.dump(payload, stdout, indent=2, sort_keys=True)
        stdout.write("\n")
    elif fmt == "text":
        message = state["message"]
        if state.get("outcome") == "error" and not message:
            message = state.get("reason_code", "INTAKE_SESSION_FAILED") + ": " + state.get("detail", "the intake state could not be read")
        stdout.write(message + "\n")
    elif fmt in ("openclaw-json", "telegram-json"):
        from choice_card.intake_card import intake_card as card
        send = card.openclaw_send_argv if fmt == "openclaw-json" else card.telegram_payload
        metadata = {key: state.get(key) for key in (
            "schema", "outcome", "reason_code", "question_id", "question_digest",
            "answered_count", "total_count", "session_path", "pending")}
        metadata["schema"] = SCHEMA
        json.dump({"done": state["done"],
                   "send": send(getattr(a, "target", ""), state["message"]),
                   "session": metadata}, stdout, indent=2, sort_keys=True)
        stdout.write("\n")
    else:
        raise ValueError("durable intake requires text or a session/send JSON format")
    return EXIT.get(state.get("outcome", "ok"), 1)


def run(a, questions=None, purpose_flow=None, stdout=None):
    """Render/process one durable CLI turn; never fall back to stateless replay."""
    stdout = sys.stdout if stdout is None else stdout
    if not (getattr(a, "run_dir", "") or getattr(a, "run_state_file", "")):
        return _emit(a, _error("INTAKE_RUN_REQUIRED", "provide --run-dir or --run-state-file"), stdout)
    try:
        session = importlib.import_module("choice_card.intake_card.intake_session")
    except (ImportError, AttributeError) as exc:
        return _emit(a, _error("INTAKE_SESSION_UNAVAILABLE", str(exc)), stdout)
    try:
        from choice_card.intake_card import intake_card as card
        from_file = _asks_from_file(a, card, purpose_flow)
        intro, purpose_flow = _intro(a, purpose_flow, session, from_file)
        if questions is None and not from_file:
            #: S75-006 / S75X-W1-U1: a run that keeps the frozen pre-S75-006 card
            #: must be presented with THAT list -- defaulting to the new card here
            #: printed a ten-screen preview under a run about to be asked
            #: fourteen. An unresolved flow (None) keeps the session's own
            #: decision, so the caller never overrides it.
            base = (card._base_card(getattr(a, "run_dir", "") or None, purpose_flow)
                    if purpose_flow is not None else None)
            questions = [card.spend_question(
                getattr(a, "price", None), getattr(a, "limit", None),
                getattr(a, "limit_from_brief", False)) if q["id"] == "spend" else q
                for q in card._with_saved_character(getattr(a, "client_dir", ""), base)]
        if intro is not None:
            state = {"done": False, "answers": [], "outcome": "ok",
                     "reason_code": "INTAKE_INTRO", "message": intro,
                     "question_id": None, "question_digest": None,
                     "answered_count": 0, "total_count": None,
                     "session_path": str(_session_path(a)), "pending": None}
        elif from_file:
            state = _file_turn(a, session)
        else:
            # A default recomputed from the intro marker or other progress is
            # not an instruction to switch a session that already chose its flow.
            if _session_path(a).exists() and getattr(a, "purpose_flow", None) is None:
                purpose_flow = None
            common = dict(run_dir=getattr(a, "run_dir", "") or None,
                run_state_file=getattr(a, "run_state_file", "") or None,
                target=getattr(a, "target", "") or None,
                client_dir=getattr(a, "client_dir", "") or None,
                purpose_flow=purpose_flow, runtime=getattr(a, "runtime", None))
            seed_file = getattr(a, "seed_answers_file", None)
            if seed_file:
                if getattr(a, "reply", []) or getattr(a, "reply_source", "client") != "client":
                    raise ValueError("seeded owner facts require their own explicit provenance and no simultaneous reply")
                records = json.loads(Path(seed_file).read_text(encoding="utf-8"))
                state = session.seed_answers(records, questions, **common)
            else:
                state = session.process(
                    getattr(a, "reply", []), questions, **common,
                    question_id=getattr(a, "question_id", None),
                    question_digest=getattr(a, "question_digest", None),
                    source=getattr(a, "reply_source", "client"),
                    source_ref=getattr(a, "answer_source_ref", None))
            if not isinstance(state, dict) or not isinstance(state.get("message"), str):
                raise ValueError("session returned no usable message")
            if not isinstance(state.get("done"), bool):
                raise ValueError("session returned no completion state")
            if state["done"] and (not isinstance(state.get("total_count"), int)
                    or state.get("answered_count") != state["total_count"]):
                raise ValueError("session completion count does not match the rendered card")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        state = _error("INTAKE_SESSION_FAILED", str(exc))
    return _emit(a, state, stdout)

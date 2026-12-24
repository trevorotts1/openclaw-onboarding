"""Durable, renderer-bound intake turns. Question text belongs to intake_card.

A call consumes at most one new client reply to a previously emitted question.
An exact cumulative history may be replayed, with at most one appended turn.
Every raw reply is journalled before advancing. A changed menu never reinterprets
an earlier numeric selection. Existing asset-approval machinery is untouched.
"""
import copy
from contextlib import contextmanager, closing
from datetime import datetime, timezone
try:
    import fcntl
except ImportError:  # native Windows
    fcntl = None
    import msvcrt
import hashlib
import json
import os
import sqlite3
from pathlib import Path
import sys
import tempfile

from . import intake_card as card

SCHEMA = "blackceo.intake-session/v1"

#: S75-035: a "yes" that cannot start the run still answers the client. Each
#: reason code a blocked confirmation can carry gets one plain sentence; the
#: code itself is an operator detail and never appears in the client message.
_AI_PAIR_REFUSED = ("I can't start yet - the setup on this machine isn't ready for the "
                    "option you picked. I've told the team. You don't need to do anything.")
_VIDEO_MODEL_REFUSED = ("I can't start yet - I couldn't load the list of video options. "
                        "I've told the team. Your answers are saved.")
REFUSAL_OTHER_TEXT = "I can't start yet. Your answers are saved and I've told the team."
REFUSAL_TEXT = {
    "testimonial-permission-pending":
        "Paused, and your answers are saved. I need the signed OK from the person "
        "in the testimonial before I can start. Send it here and I will pick up "
        "where we stopped.",
    "AI_MODEL_ANSWER_REQUIRED": _AI_PAIR_REFUSED,
    "AI_MODEL_BINDING_REFUSED": _AI_PAIR_REFUSED,
    "AI_MODEL_BINDINGS_UNREADABLE": _AI_PAIR_REFUSED,
    "AI_MODEL_BINDING_CONFLICT": _AI_PAIR_REFUSED,
    "MODEL_UNKNOWN": _AI_PAIR_REFUSED,
    "MODEL_UNAVAILABLE": _AI_PAIR_REFUSED,
    "SAME_MODEL_ROLES": _AI_PAIR_REFUSED,
    "ROLE_BINDING_CONFLICT": _AI_PAIR_REFUSED,
    "VIDEO_MODEL_STATE_UNAVAILABLE": _VIDEO_MODEL_REFUSED,
    "VIDEO_MODEL_IDENTITY_CHANGED": _VIDEO_MODEL_REFUSED,
    "VIDEO_MODEL_RUN_ID_AMBIGUOUS": _VIDEO_MODEL_REFUSED,
    "VIDEO_MODEL_RUN_ID_CONFLICT": _VIDEO_MODEL_REFUSED,
    "VIDEO_MODEL_LOCK_CONFLICT": _VIDEO_MODEL_REFUSED,
    "VIDEO_MODEL_LOCK_NOT_PERSISTED": _VIDEO_MODEL_REFUSED,
}
#: R-INT-8: a reply that does not fit gets the way to answer, then the question.
INVALID_REPLY_PREFIX = "I did not catch that. Tap one, or say recommended."
NEEDS_WORDS_TEXT = "This one needs your words. One sentence is enough."
INVALID_RECAP_TEXT = ("I did not catch that. Say yes to start, or send the number of "
                      "a line to change it.")
QUESTION_CHANGED_TEXT = ("I did not save that, because the question changed. Please "
                         "answer this one.")
SEED_MISSED_TEXT = "An earlier answer did not fit, so I will ask again."


def _refusal_text(code):
    """The client's sentence for a blocked confirmation.

    An unmapped code still answers the client in plain words; the code goes to
    the operator on stderr so the refusal can be traced."""
    if code in REFUSAL_TEXT:
        return REFUSAL_TEXT[code]
    print("intake refusal reason code: %s" % code, file=sys.stderr)
    return REFUSAL_OTHER_TEXT


def _how_to_answer(q):
    """R-INT-8: the one line that says how to answer this question.

    It never offers "recommended" on a question that has no recommended answer."""
    if q.get("free_text"):
        return NEEDS_WORDS_TEXT
    if q["id"] == "spend":              # "A different maximum" alone is no amount
        return "I did not catch that. Type a dollar amount, like $25%s." % (
            "" if q.get("recommended") is None else ", or say recommended")
    if q.get("recommended") is None:
        return "I did not catch that. Tap one."
    return INVALID_REPLY_PREFIX


@contextmanager
def session_lock(lock_path):
    """One cross-process lock on POSIX and native Windows; no optional package."""
    with open(lock_path, "a+b") as lock:
        if fcntl is not None:
            fcntl.flock(lock, fcntl.LOCK_EX)
        else:
            lock.seek(0, os.SEEK_END)
            if lock.tell() == 0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(lock, fcntl.LOCK_UN)
            else:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def _dump(value):
    # Round-tripping also normalises integer JSON object keys in option values.
    value = json.loads(json.dumps(value, ensure_ascii=False))
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value):
    return hashlib.sha256(_dump(value).encode("utf-8")).hexdigest()


def _now():
    return datetime.now(timezone.utc).isoformat()


def _write(path, state):
    fd, tmp = tempfile.mkstemp(prefix=".intake-session-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, sort_keys=True, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        if os.name != "nt":
            dfd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _session_path(run_dir, run_state_file):
    if run_dir:
        return Path(run_dir) / "control" / "intake-session.json"
    if run_state_file:
        return Path(run_state_file).parent / "intake-session.json"
    return None


def _int_keys(value):
    """JSON turned option numbers into strings; the card looks them up as numbers."""
    if isinstance(value, dict):
        return {int(k) if k.isdigit() else k: _int_keys(v) for k, v in value.items()}
    return [_int_keys(v) for v in value] if isinstance(value, list) else value


def asked_with(run_dir):
    """What a plain reply to this run needs, read from the run (R-INT-7).

    The card, client folder and chat target of the last call, and the identity
    of the question it showed. {} when nothing was shown yet or the session
    cannot be read; ``process`` then answers for that itself."""
    try:
        state = json.loads(_session_path(run_dir, None).read_text(encoding="utf-8"))
        return dict(_int_keys(state.get("asked_with") or {}),
                    question_id=state["pending"]["id"],
                    question_digest=state["pending"]["digest"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


def _shape(base, answers, flow, client_dir):
    return (card._shaped(base, answers, client_dir) if flow
            else card._priced(base, answers))


def _active(state, base, client_dir):
    """Reattach surviving facts BY ID, verifying each original question.

    A changed conditional branch retains all records, including business facts
    occurring after the new branch's unanswered follow-up. Nothing is shifted
    into a newly inserted slot. Screens the card never asks one by one (the
    defaulted tail, S75-006) stop the walk; their answers live on the recap.
    """
    answers = []
    records = state["answer_records"]
    for _ in range(len(base) + 20):
        qs = _shape(base, answers, state["purpose_flow"], client_dir)
        at = len(answers)
        if at >= len(qs) or qs[at].get("defaulted"):
            return answers, qs, None
        q = qs[at]
        rec = records.get(q["id"])
        if rec is None:
            return answers, qs, None
        if rec["definition_digest"] != _digest(q):
            return answers, qs, q["id"]
        answers.append(_checked_parsed(rec, q))
    raise ValueError("question flow did not converge")


def _confirmed(state):
    """A confirmed card as the client confirmed it: (answers, questions, None).

    It is never shaped again. Confirming saves the client's Agnes answer, and a
    card shaped from that new memory is not the one that was confirmed."""
    asked = [state["answer_records"][qid] for qid in state["active_question_ids"]]
    qs = [_int_keys(rec["question"]) for rec in asked]
    return ([_checked_parsed(rec, q) for rec, q in zip(asked, qs)], qs, None)


def _default_rows(state, qs, answers, client_dir):
    """The recap's defaulted lines: the default, or the client's own change."""
    given = {}
    for q in qs:
        if q.get("defaulted"):
            rec = state["answer_records"].get(q["id"])
            if rec:
                given[q["id"]] = _checked_parsed(rec, q)
    return card._defaults(qs, answers, client_dir, given)


def _checked_parsed(rec, q):
    parsed = copy.deepcopy(rec["parsed"])
    if parsed.get("id") != q["id"] or rec.get("question_id") != q["id"]:
        raise ValueError("stored answer has a mismatched question id")
    if rec.get("source") != "client" or not rec.get("accepted") or not rec.get("at_utc"):
        raise ValueError("stored answer has no client provenance")
    original_q = rec.get("question")
    if (_digest(original_q) != rec["definition_digest"] or
            _digest({"id": q["id"], "definition": original_q,
                     "message": rec.get("rendered_question")}) != rec.get("question_digest")):
        raise ValueError("stored answer is not bound to its rendered question")
    verified = _parse(rec["raw_answer"], q)
    if not verified or verified.get("error"):
        raise ValueError("saved raw answer is not an offered option")
    verified["id"] = q["id"]
    if _dump(verified) != _dump(parsed) or _dump(_option(q, verified)) != _dump(rec.get("option")):
        raise ValueError("stored answer differs from its raw client reply or option identity")
    if q["id"] == "model":
        if rec.get("provider_identity") != _provider_identity(parsed):
            raise ValueError("saved video model route identity is missing or changed")
    return parsed


def _provider_identity(parsed):
    from choice_card.video_models import video_models as models
    row = models.model_for(parsed["n"])
    models.assert_resolvable(row)
    return {k: copy.deepcopy(row.get(k)) for k in
            ("name", "kie_model", "lock", "resolution", "shape", "shot_s", "kie_tier", "clip_s")}


def _persist_model_lock(state, answers, run_dir, *, prepare_only=False):
    import state_store
    try:
        return _persist_model_lock_impl(state, answers, run_dir, prepare_only=prepare_only)
    except (state_store.StoreError, sqlite3.Error):
        # A malformed or recovery-required existing store is preserved, never
        # recreated, rebound to another run, or treated as completed intake.
        return "VIDEO_MODEL_STATE_UNAVAILABLE"


def _persist_model_lock_impl(state, answers, run_dir, *, prepare_only=False):
    selected = next((a for a in answers if a.get("id") == "model"), None)
    if selected is None or not run_dir:
        return None
    from choice_card.video_models import video_models as models
    from kie_dispatch import model_lock
    import state_store
    rec = state["answer_records"].get("model")
    provider = _provider_identity(selected)
    if rec is not None and rec.get("provider_identity") != provider:
        return "VIDEO_MODEL_IDENTITY_CHANGED"
    db = Path(run_dir) / "control" / "state.sqlite3"
    ids, bindings = set(), []
    if state.get("run_id"):
        bindings.append((state["run_id"], "intake-session"))
    run_state = Path(run_dir) / "control" / "run-state.json"
    if run_state.exists():
        saved = json.loads(run_state.read_text(encoding="utf-8"))
        if saved.get("run_id"):
            bindings.append((saved["run_id"], "control/run-state.json"))
    if db.exists():
        # Read identity before opening a writer; a foreign/multi-run store is
        # never repaired or overwritten by intake.
        from urllib.parse import quote
        uri = "file:" + quote(str(db.resolve())) + "?mode=ro" + ("&immutable=1" if prepare_only else "")
        with closing(sqlite3.connect(uri, uri=True)) as con:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in ("stages", "video_model_lock"):
                if table in tables:
                    ids.update(r[0] for r in con.execute("SELECT DISTINCT run_id FROM " + table) if r[0])
        if len(ids) > 1:
            return "VIDEO_MODEL_RUN_ID_AMBIGUOUS"
        if ids:
            bindings.append((next(iter(ids)), "existing-state-store"))
    if any(not isinstance(rid, str) or not rid for rid, _ in bindings):
        return "VIDEO_MODEL_RUN_ID_AMBIGUOUS"
    if len({rid for rid, _ in bindings}) > 1:
        return "VIDEO_MODEL_RUN_ID_CONFLICT"
    rid, identity_source = (bindings[0] if bindings else
                            (Path(run_dir).resolve().name, "run_folder_basename"))
    chosen = models.model_for(selected["n"])
    expected = chosen.get("lock", chosen["kie_model"])
    existing = ((_inspect_model_lock(db, rid) if prepare_only else model_lock.read_locked_model(db, rid))
                if db.exists() else None)
    if existing is not None and existing != expected:
        return "VIDEO_MODEL_LOCK_CONFLICT"
    if prepare_only:
        return None if _existing_store_verified(db) else "VIDEO_MODEL_STATE_UNAVAILABLE"
    # Initialise only missing canonical stages. Existing states, leases and
    # evidence stay intact; no stage is claimed, started or marked COMPLETE.
    from batch_mode.batch import STAGES
    required = [stage for stage, _ in STAGES]
    with state_store.Store(db) as store:
        present = {r[0] for r in store.con.execute(
            "SELECT stage FROM stages WHERE run_id=?", (rid,))}
        missing = [stage for stage in required if stage not in present]
        if missing:
            store.init_run(rid, missing)
    receipt = (models.lock_choice(db, rid, selected["n"]) if existing is None else
               {"run_id": rid, "model": existing, "reused": True})
    if model_lock.read_locked_model(db, rid) != expected:
        return "VIDEO_MODEL_LOCK_NOT_PERSISTED"
    state["run_id"] = rid
    state["model_lock"] = dict(receipt, provider_identity=provider,
        identity_source=identity_source, question_digest=(rec or {}).get("question_digest"),
        source=(rec or {}).get("source") or "card-default", source_ref=(rec or {}).get("source_ref"))
    return None


def _asking(answers, qs):
    """True while a question is still waiting for an answer.

    A defaulted screen (S75-006) is never asked one by one: the recap shows it,
    so the flow moves on when only the defaulted tail is left."""
    at = len(answers)
    return at < len(qs) and not qs[at].get("defaulted")


def _pending(answers, qs, editing=None, defaults=None, client_dir=None):
    if editing:
        matches = [i for i, q in enumerate(qs) if q["id"] == editing]
        if not matches:
            raise ValueError("the question selected for editing is no longer present")
        at = matches[0]
    else:
        at = len(answers)
        if at < len(qs) and qs[at].get("defaulted"):
            at = len(qs)                 # the defaulted tail rides on the recap
    if at < len(qs):
        q = qs[at]
        #: S75-006: the live counter reads only the screens a run asks; a
        #: defaulted screen changed from the recap is shown without a counter.
        message = (card.render_change(qs, at) if editing
                   else card.render_step(at + 1, card.askable(qs)))
        if at == 0 and q.get("preface"):
            message = q["preface"] + "\n\n" + message
        return {"id": q["id"], "definition": copy.deepcopy(q),
                "definition_digest": _digest(q), "position": at + 1,
                "message": message, "digest": _digest({"id": q["id"],
                    "definition": q, "message": message})}
    message = card.render_recap(answers, qs, defaults, client_dir)
    return {"id": "recap", "definition_digest": _digest(answers),
            "message": message, "digest": _digest({"id": "recap", "message": message})}


def _parse(raw, q):
    text = raw.strip()
    low = text.casefold()
    if q.get("free_text"):
        return card._parse(raw, q)
    # "yes" never means a recommendation on an unrelated question. Recognise
    # it only when the menu actually names an affirmative option.
    if low in card._YES:
        def starts_word(label, word):
            label = label.casefold()
            return label == word or (label.startswith(word) and
                                     len(label) > len(word) and not label[len(word)].isalnum())
        has_no = any(starts_word(o[0], "no") for o in q["options"])
        affirmative = [i for i, o in enumerate(q["options"], 1)
                       if o[0].casefold() == low or
                       (low in ("yes", "y", "yep") and has_no and starts_word(o[0], "yes"))]
        if len(affirmative) != 1:
            return None
        return card._parse(str(affirmative[0]), q)
    # Exact option labels are safe and useful when a previously invented menu
    # is being repaired. No fuzzy matching, durations/ages/budgets inferred
    # from sentences, or label aliases are introduced here.
    exact = [i for i, o in enumerate(q["options"], 1)
             if o[0].casefold() == low]
    if len(exact) == 1:
        return card._parse(str(exact[0]), q)
    return card._parse(raw, q)


def _option(q, parsed):
    if q.get("free_text") or q["id"] == "spend":
        return None
    n = parsed.get("n")
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= len(q["options"]):
        raise ValueError("parsed answer does not identify an offered option")
    label, description = q["options"][n - 1]
    # Option identity follows its text/value, never its changing menu number.
    identity = {"question_id": q["id"], "label": label,
                "description": description, "value": parsed.get("value")}
    return {"id": _digest(identity), "label": label,
            "description": description, "value": parsed.get("value"), "number_shown": n}


def _answer_record(question, raw, *, source, source_ref, rendered, at_utc=None,
                   sequence=None, provenance_kind=None):
    """One accepted answer record: the one shape every answer writer stores.

    Seeded prior answers and reused saved answers are built here, so neither
    invents a second record shape; a fresh client answer stores the same keys.
    """
    parsed = _parse(raw, question)
    if not parsed or parsed.get("error"):
        raise ValueError("saved raw answer is not an offered option")
    parsed["id"] = question["id"]
    receipt = {"id": question["id"], "definition": question, "message": rendered}
    record = {"sequence": sequence, "raw_answer": raw, "source": source,
              "source_ref": source_ref, "at_utc": at_utc or _now(),
              "question_id": question["id"], "question_digest": _digest(receipt),
              "rendered_question": rendered, "accepted": True,
              "option": _option(question, parsed), "parsed": parsed,
              "definition_digest": _digest(question),
              "question": copy.deepcopy(question)}
    if provenance_kind:
        record["provenance_kind"] = provenance_kind
    if question["id"] == "model":
        record["provider_identity"] = _provider_identity(parsed)
    return record


def _store_reused(state, qs, verdict):
    """Write every reusable saved answer through the one answer writer.

    ``apply_reuse`` only decides. A question whose definition changed is never
    listed as applied, so its saved record is preserved byte for byte; there is
    no best-effort fallback.
    """
    by_id = {q["id"]: q for q in qs}
    applied, refused, wrote = [], list(verdict["refused"]), False
    for qid in verdict["applied"]:
        saved, q = verdict["records"].get(qid), by_id.get(qid)
        if (not saved or q is None or saved.get("definition_digest") != _digest(q)
                or not isinstance(saved.get("raw_answer"), str)
                or not isinstance(saved.get("rendered_question"), str)):
            continue
        rebuilt = _answer_record(q, saved["raw_answer"],
                                 source=saved.get("source", "client"),
                                 source_ref=saved.get("source_ref"),
                                 rendered=saved["rendered_question"],
                                 at_utc=saved.get("at_utc"), sequence=saved.get("sequence"),
                                 provenance_kind=saved.get("provenance_kind"))
        prior = dict(saved)
        prior.pop("reused_at_utc", None)
        if _dump(rebuilt) != _dump(prior):
            # The saved answer does not re-derive from its own raw reply. It is
            # not applied and it is not overwritten: the record stays as saved.
            refused.append({"question_id": qid,
                            "reason": "the saved answer no longer matches its own question"})
            continue
        applied.append(qid)
        stamp = saved.get("reused_at_utc") or _now()
        if saved.get("reused_at_utc") != stamp:
            state["answer_records"][qid] = dict(rebuilt, reused_at_utc=stamp)
            wrote = True
    return {"applied": applied, "refused": refused, "wrote": wrote}


def _persist_ai_roles(state, answers, run_dir, *, prepare_only=False):
    selected = next((a for a in answers if a.get("id") == "models"), None)
    if selected is None or not run_dir:
        return None
    from choice_card.intake_card import ai_models
    pair = selected.get("value")
    if not isinstance(pair, dict) or not pair.get("build") or not pair.get("check"):
        return "AI_MODEL_ANSWER_REQUIRED"
    checked = ai_models.check_result(pair["build"], pair["check"])
    if not checked.get("ok"):
        return checked.get("error_code") or "AI_MODEL_BINDING_REFUSED"
    # Binding runtime follows the distribution adapter; it never selects an AI
    # model. The exact pair still comes only from this run's client answer.
    runtime = state.get("requested_runtime") or ("openclaw" if any(p.name == "75-drama-song-ad-factory"
                                for p in Path(__file__).resolve().parents)
               else "claude-nine")
    existing = ai_models.load_bindings(run_dir)
    if existing is not None:
        if not isinstance(existing, dict) or not isinstance(existing.get("bindings"), dict):
            return "AI_MODEL_BINDINGS_UNREADABLE"
        if state.get("requested_runtime") and existing.get("runtime") != state["requested_runtime"]:
            return "AI_MODEL_BINDING_CONFLICT"
        held = existing["bindings"]
        if any(not isinstance(held.get(role), dict) or
               held[role].get("model_id") != checked[role] for role in ("build", "check")):
            return "AI_MODEL_BINDING_CONFLICT"
        # Preserve an existing identical binding and every worker attempt byte
        # for byte, including its already-established adapter runtime.
        result = {"ok": True, "binding_id": existing.get("binding_id"),
                  "bindings": held, "runtime": existing.get("runtime"), "reused": True}
    else:
        if prepare_only:
            return None
        result = ai_models.bind_roles(run_dir, pair["build"], pair["check"],
                                     runtime=runtime, bound_by="confirmed-intake")
    if not result.get("ok"):
        return result.get("error_code") or "AI_MODEL_BINDING_REFUSED"
    if prepare_only:
        return None
    rec = state["answer_records"].get("models") or {}
    state["ai_model_binding"] = {"binding_id": result.get("binding_id"),
        "bindings": copy.deepcopy(result["bindings"]), "runtime": result.get("runtime"),
        "reused": bool(result.get("reused")), "question_digest": rec.get("question_digest"),
        "source": rec.get("source") or "card-default", "source_ref": rec.get("source_ref")}
    return None


def _finish(state, answers, qs, run_dir, target, client_dir):
    if state["purpose_flow"]:
        blocked = card._wait_reason(answers, qs)
        if blocked:
            return blocked
    #: S75-006: the shapes the run has always recorded -- every asked answer,
    #: the three approvals CHECKPOINTS stands for, and every defaulted screen.
    given = _default_rows(state, qs, answers, client_dir)
    rec_qs, rec_ans = card._record_lists(answers, qs, client_dir, given)
    binding_problem = _persist_ai_roles(state, rec_ans, run_dir)
    if binding_problem:
        return binding_problem
    model_problem = _persist_model_lock(state, rec_ans, run_dir)
    if model_problem:
        return model_problem
    # These record PREFERENCES from intake. They do not approve a script,
    # storyboard or a selected song artifact; those existing gates still wait.
    if run_dir:
        from storyboard_director import approval_runner
        from song_choices import song_choices
        from script_approval import card_answers
        approval_runner.record_card_answer(run_dir, rec_ans, rec_qs, target)
        song_choices.record_card_answer(run_dir, rec_ans, target)
        card_answers.write(run_dir, rec_ans, rec_qs)
        if state["purpose_flow"]:
            method = card._method_record(answers, qs)
            if method:
                card._write_json(os.path.join(run_dir, "control", "method.json"), method)
            card._record_agnes_receipt(run_dir, answers, qs)
    if state["purpose_flow"] and client_dir:
        card._remember_agnes(client_dir, answers, qs)
        card._remember_ai_setup(client_dir, answers, qs)
    return None


def _result(state, path, answers, qs, code="INTAKE_WAITING", outcome="ok", detail=None,
            message=None):
    pending = state.get("pending") or {}
    result = {"answers": answers, "done": bool(state.get("done")),
              "message": (message if message is not None else
                          "Locked in. I am starting now." if state.get("done")
                          else pending.get("message", "")),
              "outcome": outcome, "reason_code": code,
              "question_id": None if state.get("done") else pending.get("id"),
              "question_digest": None if state.get("done") else pending.get("digest"),
              "answered_count": len(answers),
              "total_count": len([q for q in qs if not q.get("defaulted")]),
              "saved_answer_count": len(state.get("answer_records", {})),
              "session_path": str(path), "pending": copy.deepcopy(pending),
              "run_id": state.get("run_id"), "model_lock": copy.deepcopy(state.get("model_lock")),
              "ai_model_binding": copy.deepcopy(state.get("ai_model_binding")),
              "video_model": next((a.get("n") for a in answers if a.get("id") == "model"), None)}
    if state.get("legacy_answers"):
        result["legacy_answers"] = copy.deepcopy(state["legacy_answers"])
    if state.get("reuse"):
        result["reuse"] = copy.deepcopy(state["reuse"])
    if detail:
        result["detail"] = detail
    return result


def process(replies, questions=None, *, run_dir=None, run_state_file=None,
            target=None, client_dir=None, purpose_flow=None, question_id=None,
            question_digest=None, source="client", source_ref=None, runtime=None):
    """One persistent intake turn; a reply needs a previously emitted question.

    ``source`` must name the client. Identity arguments, when supplied, must
    match the exact pending renderer receipt. A caller must send ``message``
    verbatim and carry the receipt with replies whenever its transport permits.
    ``questions`` is the current renderer's base list, never agent-written text.
    """
    path = _session_path(run_dir, run_state_file)
    if path is None:
        return {"done": False, "answers": [], "message": "",
                "outcome": "error", "reason_code": "INTAKE_SESSION_PATH_REQUIRED",
                "question_id": None, "question_digest": None,
                "answered_count": 0, "total_count": 0}
    path.parent.mkdir(parents=True, exist_ok=True)
    with session_lock(str(path) + ".lock"):
        try:
            return _process_locked(path, replies, questions, run_dir, run_state_file,
                                   target, client_dir, purpose_flow, question_id,
                                   question_digest, source, source_ref, runtime)
        except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            return {"done": False, "answers": [], "message": "",
                    "outcome": "error", "reason_code": "INTAKE_SESSION_UNREADABLE",
                    "detail": str(exc), "session_path": str(path),
                    "question_id": None, "question_digest": None,
                    "answered_count": 0, "total_count": 0}


def _process_locked(path, replies, questions, run_dir, run_state_file, target,
                    client_dir, purpose_flow, question_id, question_digest, source, source_ref, runtime):
    if not isinstance(replies, (list, tuple)) or any(not isinstance(r, str) for r in replies):
        raise ValueError("replies must be strings")
    existed = path.exists()
    base = questions
    if existed:
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.get("schema") != SCHEMA or not isinstance(state.get("answer_records"), dict):
            raise ValueError("unrecognised intake session schema")
        # Preserve the flow originally shown, even if an intro or receipt made
        # the legacy new-run heuristic change since the last CLI invocation.
        if purpose_flow is not None and bool(purpose_flow) != state["purpose_flow"]:
            answers, qs, _ = _active(state, base or card.QUESTIONS, client_dir)
            return _result(state, path, answers, qs, "INTAKE_FLOW_MISMATCH", "waiting")
        #: S75-006: a run keeps the card it was asked with. A session that
        #: records the old flow re-attaches against the FROZEN old list.
        if base is None:
            base = card.QUESTIONS if state["purpose_flow"] else card.LEGACY_QUESTIONS
    else:
        flow = (card.new_run_flow(run_dir, run_state_file) if purpose_flow is None
                else bool(purpose_flow))
        if base is None:
            base = card.QUESTIONS if flow else card.LEGACY_QUESTIONS
        state = {"schema": SCHEMA, "created_at": _now(), "purpose_flow": flow,
                 "answer_records": {}, "events": [], "done": False,
                 "editing_question_id": None, "confirmation": None, "requested_runtime": runtime,
                 "base_definition_digest": _digest(base)}
        if run_dir:
            legacy = Path(run_dir) / "card-answers.json"
            if legacy.exists():
                try:
                    old = json.loads(legacy.read_text(encoding="utf-8"))
                    state["legacy_answers"] = {"status": "unverified_preserved",
                        "path": str(legacy), "data": old,
                        "reason": "Prior answers need explicit raw client provenance; no numeric menu mapping was imported."}
                except (OSError, ValueError):
                    state["legacy_answers"] = {"status": "unreadable_preserved", "path": str(legacy)}
    #: R-INT-7: a plain ``answer`` carries no card options, so the run keeps the
    #: ones it was last shown with (a BUDGET price, a saved character, a chat).
    shown = {"questions": base, "client_dir": client_dir, "target": target}
    if not state["done"] and _dump(state.get("asked_with")) != _dump(shown):
        state["asked_with"] = shown
        if existed:
            _write(path, state)
    settled = state["done"] and (state.get("pending") or {}).get("id") == "recap"
    answers, qs, drift = (_confirmed(state) if settled
                          else _active(state, base, client_dir))
    if existed:
        # S75-018 C05: a resumed run applies the answers it already holds. Every
        # reusable saved answer is written back through the one answer writer; a
        # question whose definition changed stays refused and is never
        # overwritten. apply_reuse only decides -- this caller does the writing.
        from . import answer_reuse as reuse
        records = state.get("answer_records") or {}
        held = [q["id"] for q in qs if q["id"] in records]
        held += [qid for qid in records if qid not in held]
        stored = _store_reused(state, qs, reuse.apply_reuse(state, held, qs))
        state["reuse"] = dict(stored, at_utc=_now())
        if stored["wrote"]:
            _write(path, state)
    if runtime is not None:
        if runtime not in ("openclaw", "claude-nine", "openrouter-direct"):
            return _result(state, path, answers, qs, "AI_MODEL_RUNTIME_UNKNOWN", "waiting")
        bound_runtime = (state.get("ai_model_binding") or {}).get("runtime")
        requested = state.get("requested_runtime")
        if (bound_runtime and runtime != bound_runtime) or (requested and runtime != requested):
            return _result(state, path, answers, qs, "AI_MODEL_BINDING_CONFLICT", "waiting")
        state["requested_runtime"] = runtime
    current = (state["pending"] if settled else
               _pending(answers, qs, state.get("editing_question_id"),
                        _default_rows(state, qs, answers, client_dir), client_dir))
    _progress(state, answers, qs)
    old_pending = state.get("pending")
    changed = bool(old_pending and old_pending.get("digest") != current["digest"])
    if not old_pending or changed:
        if old_pending:
            state.setdefault("superseded_questions", []).append(old_pending)
        state["pending"] = current
        if changed:
            state["pending"]["requires_identity"] = True
        state["done"] = False
        state["confirmation"] = None
        _write(path, state)
    if not existed and replies:
        return _result(state, path, answers, qs, "QUESTION_NOT_PRESENTED", "waiting")
    other_question = QUESTION_CHANGED_TEXT + "\n\n" + current["message"]
    if changed:
        return _result(state, path, answers, qs, "CARD_REVISION_CHANGED", "waiting",
                       "The saved answers remain intact. The changed question must be answered against this exact menu.",
                       message=other_question if replies else None)
    if not replies:
        return _result(state, path, answers, qs,
                       "INTAKE_CONFIRMED" if state["done"] else "INTAKE_WAITING")
    if source != "client":
        return _result(state, path, answers, qs, "ANSWER_SOURCE_REQUIRED", "waiting")
    if question_id is not None and question_id != current["id"]:
        return _result(state, path, answers, qs, "QUESTION_ID_MISMATCH", "waiting",
                       message=other_question)
    if question_digest is not None and question_digest != current["digest"]:
        return _result(state, path, answers, qs, "QUESTION_DIGEST_MISMATCH", "waiting",
                       message=other_question)
    history = [e["raw_answer"] for e in state["events"]]
    new = list(replies)
    if len(new) > 1:
        prefix = min(len(new), len(history))
        if new[:prefix] != history[:prefix]:
            return _result(state, path, answers, qs, "INTAKE_REPLAY_MISMATCH", "waiting")
        new = new[len(history):]
    if len(new) > 1:
        return _result(state, path, answers, qs, "ONE_REPLY_AT_A_TIME", "waiting")
    if not new:
        return _result(state, path, answers, qs, "INTAKE_REPLAYED")
    raw = new[0]
    if not state["done"] and current.get("definition"):
        # S75-T23: "help me choose" and "reuse my answers" are guidance, not
        # answers. They never advance the flow, never touch an answer record or
        # an approval, and are journalled so an exact replay stays coherent.
        from . import answer_reuse as reuse
        guided = reuse.guided_reply(raw, current["definition"], state, qs)
        if guided:
            state["events"].append({
                "sequence": len(state["events"]) + 1, "raw_answer": raw,
                "source": source, "source_ref": source_ref, "at_utc": _now(),
                "question_id": current["id"], "question_digest": current["digest"],
                "rendered_question": current["message"], "accepted": False,
                "guidance": guided["kind"]})
            state["updated_at"] = _now()
            _write(path, state)
            return _result(state, path, answers, qs, guided["reason_code"],
                           "waiting", message=guided["message"])
    if (raw.strip().isdigit() and state["pending"].get("requires_identity") and
            (question_id != current["id"] or question_digest != current["digest"])):
        return _result(state, path, answers, qs, "QUESTION_IDENTITY_REQUIRED", "waiting",
                       message=other_question)
    if state["done"]:
        return _result(state, path, answers, qs, "INTAKE_ALREADY_CONFIRMED", "waiting")
    event = {"sequence": len(state["events"]) + 1, "raw_answer": raw,
             "source": source, "source_ref": source_ref, "at_utc": _now(), "question_id": current["id"],
             "question_digest": current["digest"], "rendered_question": current["message"],
             "accepted": False}
    state["events"].append(event)
    code, outcome = "INTAKE_ANSWER_SAVED", "ok"
    refusal = None          # plain sentence when a "yes" could not start the run
    missed = None           # how to answer, when the reply did not fit
    if current["id"] == "recap":
        low = raw.strip().lower()
        #: S75-006: the recap is reached once no question is left to ASK; the
        #: defaulted tail never blocks the confirmation.
        if low in card._YES and not _asking(answers, qs):
            event["accepted"] = True
            state["confirmation"] = copy.deepcopy(event)
            # Durably record the explicit recap confirmation before the
            # existing preference writers execute. Recovery retries no paid job.
            _write(path, state)
            blocked = _finish(state, answers, qs, run_dir, target, client_dir)
            if blocked:
                code, outcome = blocked, "waiting"
                refusal = _refusal_text(blocked)
            else:
                state["done"] = True
                code = "INTAKE_CONFIRMED"
        else:
            rows = card._recap_rows(answers, qs, _default_rows(state, qs, answers, client_dir),
                                    client_dir)
            if low.isdigit() and 1 <= int(low) <= len(rows):
                # The recap numbers its own lines. The web address has a line but
                # no question: it was answered with the offer, so that one opens.
                kind, at = rows[int(low) - 1]["target"]
                state["editing_question_id"] = "offer" if kind == "link" else qs[at]["id"]
                event["accepted"] = True
            else:
                code, outcome = "INVALID_RECAP_REPLY", "waiting"
                missed = INVALID_RECAP_TEXT
    else:
        q = current["definition"]
        parsed = _parse(raw, q)
        if not parsed or parsed.get("error"):
            code, outcome = "INVALID_OPTION", "waiting"
            missed = (parsed or {}).get("error") or _how_to_answer(q)
        else:
            parsed["id"] = q["id"]
            option = _option(q, parsed)
            event.update(accepted=True, option=option, parsed=copy.deepcopy(parsed))
            record = dict(event, definition_digest=current["definition_digest"],
                          question=copy.deepcopy(q))
            if q["id"] == "model":
                record["provider_identity"] = _provider_identity(parsed)
            state["answer_records"][q["id"]] = record
            state["editing_question_id"] = None
    # Persist the raw event/accepted answer before constructing the next turn.
    state["updated_at"] = _now()
    _write(path, state)
    if not state["done"]:       # a confirmed card keeps the recap it was confirmed on
        answers, qs, drift = _active(state, base, client_dir)
        next_pending = _pending(answers, qs, state.get("editing_question_id"),
                                _default_rows(state, qs, answers, client_dir), client_dir)
        if state["pending"].get("requires_identity") and next_pending["digest"] == state["pending"]["digest"]:
            next_pending["requires_identity"] = True
        state["pending"] = next_pending
    _progress(state, answers, qs)
    _write(path, state)
    message = None
    if refusal is not None:
        # The reason comes first, then the recap the client can still change.
        message = refusal + "\n\n" + state["pending"]["message"]
    elif missed:
        message = missed + "\n\n" + state["pending"]["message"]
    return _result(state, path, answers, qs, code, outcome, message=message)


def _progress(state, answers, qs):
    #: S75-006: a defaulted screen is never asked one by one, so it is not part
    #: of the required set the completion check counts.
    state["required_question_ids"] = [q["id"] for q in qs if not q.get("defaulted")]
    state["active_question_ids"] = [a["id"] for a in answers]
    state["answered_count"] = len(answers)
    state["total_count"] = len(state["required_question_ids"])


def _inspect_model_lock(db, run_id):
    """Strictly read-only projection: never creates a DB, journal or sidecar.

    A not-yet-checkpointed concurrent WAL writer can make this projection
    unavailable; completion remains fail-closed until the writer publishes it.
    """
    if not db.is_file():
        return None
    from urllib.parse import quote
    try:
        uri = "file:" + quote(str(db.resolve())) + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as con:
            row = con.execute("SELECT model FROM video_model_lock WHERE run_id=?", (run_id,)).fetchone()
            return row[0] if row else None
    except sqlite3.Error:
        return None


def completion_status(run_dir, *, require_handoff=True):
    """Inspect persisted intake completion without changing any run artifact.

    Only this session's complete question IDs and its explicit client recap
    confirmation permit ``done``. A summary string or asset preference cannot.
    ``require_handoff=False`` is for the narrow prior-version handoff repair:
    it still verifies all raw answer provenance, confirmation and existing
    video-model DB lock, while omitting only the newer AI/stage bootstrap.
    """
    path = _session_path(run_dir, None)
    out = {"exists": bool(path and path.exists()), "valid": True, "done": False,
           "reason_code": "INTAKE_SESSION_MISSING", "question_id": None,
           "question_digest": None, "message": "", "answered_count": 0,
           "total_count": 0, "pending": {}}
    if not out["exists"]:
        return out
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.get("schema") != SCHEMA:
            raise ValueError("unrecognised intake session schema")
        required = state["required_question_ids"]
        active = state["active_question_ids"]
        if (not isinstance(required, list) or not required or
                any(not isinstance(q, str) or not q for q in required) or
                len(set(required)) != len(required) or not isinstance(active, list) or
                active != required[:len(active)] or len(active) > len(required) or
                type(state["answered_count"]) is not int or
                type(state["total_count"]) is not int or
                state["answered_count"] != len(active) or state["total_count"] != len(required)):
            raise ValueError("stored completion counts or question identities do not agree")
        for qid in active:
            rec = state["answer_records"][qid]
            question = copy.deepcopy(rec["question"])
            if isinstance(question.get("values"), dict):
                question["values"] = {int(k) if str(k).isdigit() else k: v
                                      for k, v in question["values"].items()}
            _checked_parsed(rec, question)
        pending = state["pending"]
        if not isinstance(pending.get("id"), str) or not pending.get("message") or not pending.get("digest"):
            raise ValueError("no exact pending renderer receipt")
        if pending["id"] == "recap":
            expected = _digest({"id": "recap", "message": pending["message"]})
        else:
            if pending["id"] not in required:
                raise ValueError("pending question is not in the required question list")
            expected = _digest({"id": pending["id"], "definition": pending["definition"],
                                "message": pending["message"]})
        if pending["digest"] != expected:
            raise ValueError("pending renderer receipt does not match its exact text")
        if type(state.get("done")) is not bool:
            raise ValueError("completion state is not boolean")
        if state["done"]:
            conf = state["confirmation"]
            if (len(active) != len(required) or pending["id"] != "recap" or
                    conf.get("source") != "client" or conf.get("accepted") is not True or
                    conf.get("question_id") != "recap" or
                    conf.get("raw_answer", "").strip().lower() not in card._YES or
                    conf.get("question_digest") != pending["digest"] or
                    conf.get("rendered_question") != pending["message"] or not conf.get("at_utc") or
                    not any(e == conf for e in state["events"])):
                raise ValueError("completion has no matching explicit client recap confirmation")
            #: S75-006: a saved AI setup is recorded without a models record,
            #: so the persisted pair is checked from the binding itself.
            if require_handoff and ("models" in required or state.get("ai_model_binding")):
                from choice_card.intake_card import ai_models
                rec = state["answer_records"].get("models") or {}
                selected_pair = (rec.get("parsed") or {}).get("value") or {}
                binding = state.get("ai_model_binding") or {}
                held = ai_models.load_bindings(run_dir)
                want = selected_pair or {r: (binding.get("bindings") or {}).get(r, {}).get("model_id")
                                         for r in ("build", "check")}
                if (not held or binding.get("binding_id") != held.get("binding_id") or
                        binding.get("runtime") != held.get("runtime") or
                        (rec and binding.get("question_digest") != rec.get("question_digest")) or
                        any(held.get("bindings", {}).get(role, {}).get("model_id") != want.get(role)
                            for role in ("build", "check"))):
                    raise ValueError("completion has no matching persisted AI model pair")
            #: The video model is a recap line since S75-006, so its lock is
            #: checked from the lock receipt when no screen was answered.
            if "model" in required or state.get("model_lock"):
                selected = state["answer_records"].get("model") or {}
                binding = state.get("model_lock") or {}
                provider = selected.get("provider_identity") or binding.get("provider_identity")
                if not provider:
                    raise ValueError("completion has no matching persisted video-model choice")
                expected_model = provider.get("lock") or provider["kie_model"]
                if (not state.get("run_id") or binding.get("run_id") != state["run_id"] or
                        binding.get("provider_identity") != provider or
                        (selected and binding.get("question_digest") != selected.get("question_digest")) or
                        binding.get("source") not in ("client", "card-default") or
                        binding.get("model") != expected_model or
                        _inspect_model_lock(Path(run_dir) / "control" / "state.sqlite3",
                                            state["run_id"]) != expected_model):
                    raise ValueError("completion has no matching persisted video-model choice")
                if require_handoff:
                    from batch_mode.batch import STAGES
                    existing_stages = _inspect_stage_ids(Path(run_dir) / "control" / "state.sqlite3", state["run_id"])
                    if existing_stages is None or any(stage not in existing_stages for stage, _ in STAGES):
                        raise ValueError("confirmed intake still needs canonical stage handoff")
        out.update(valid=True, done=state["done"],
                   reason_code="INTAKE_CONFIRMED" if state["done"] else "INTAKE_WAITING",
                   question_id=None if state["done"] else pending["id"],
                   question_digest=None if state["done"] else pending["digest"],
                   message=pending["message"], answered_count=len(active),
                   total_count=len(required), pending=copy.deepcopy(pending))
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        out.update(valid=False, done=False, reason_code="INTAKE_SESSION_UNREADABLE", detail=str(exc))
    return out


def seed_answers(records, questions=None, *, run_dir=None, run_state_file=None,
                 target=None, client_dir=None, purpose_flow=None, runtime=None):
    """Import explicit prior client raw answers, never an assistant recap.

    Each row requires question_id, raw_answer and source_ref. Typed business
    facts (and an explicit dollar amount) can be preserved before PURPOSE is
    known. Menu choices require the exact pending renderer digest and cannot
    be old numeric selections. Unprovenanced legacy files are never imported.
    """
    first = process([], questions, run_dir=run_dir, run_state_file=run_state_file,
                    target=target, client_dir=client_dir, purpose_flow=purpose_flow, runtime=runtime)
    if first.get("outcome") == "error":
        return first
    path = _session_path(run_dir, run_state_file)
    with session_lock(str(path) + ".lock"):
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            #: S75-006: the session's own recorded flow decides which card the
            #: run was asked with; a resumed run never sees the other list.
            base = questions or (card.QUESTIONS if state["purpose_flow"]
                                 else card.LEGACY_QUESTIONS)
            answers, qs, _ = _active(state, base, client_dir)
            if not isinstance(records, list) or not records:
                return _result(state, path, answers, qs, "SEED_ANSWERS_REQUIRED", "waiting")
            if state.get("done"):
                return _result(state, path, answers, qs, "INTAKE_ALREADY_CONFIRMED", "waiting")
            candidates, seen = [], set()
            for row in records:
                if (not isinstance(row, dict) or row.get("source", "client") != "client" or
                        not isinstance(row.get("raw_answer"), str) or
                        not isinstance(row.get("source_ref"), str) or not row["source_ref"].strip()):
                    return _result(state, path, answers, qs, "SEED_PROVENANCE_REQUIRED", "waiting")
                qid, raw = row.get("question_id"), row["raw_answer"]
                if not isinstance(qid, str) or qid in seen:
                    return _result(state, path, answers, qs, "SEED_DUPLICATE_OR_UNKNOWN_QUESTION", "waiting")
                seen.add(qid)
                possible = [q for q in qs if q["id"] == qid]
                if len(possible) != 1:
                    return _result(state, path, answers, qs, "SEED_QUESTION_UNKNOWN", "waiting")
                q = possible[0]
                is_fact = q.get("free_text") or (qid == "spend" and raw.strip().startswith("$"))
                current = state["pending"]
                if not is_fact and (raw.strip().isdigit() or qid != current["id"] or
                                    row.get("question_digest") != current["digest"]):
                    return _result(state, path, answers, qs, "SEED_MENU_IDENTITY_REQUIRED", "waiting")
                parsed = _parse(raw, q)
                if not parsed or parsed.get("error"):
                    return _result(state, path, answers, qs, "INVALID_OPTION", "waiting",
                                   "the earlier answer for %s is not an offered option" % qid,
                                   SEED_MISSED_TEXT + "\n\n" + current["message"])
                at = next(i for i, entry in enumerate(qs) if entry["id"] == qid)
                rendered = card.render_step(at + 1, qs)
                record = _answer_record(q, raw, source="client",
                                        source_ref=row["source_ref"], rendered=rendered,
                                        sequence=len(state["events"]) + len(candidates) + 1,
                                        provenance_kind="explicit_prior_client_answer")
                prior = state["answer_records"].get(qid)
                if prior is not None and prior.get("raw_answer") != raw:
                    return _result(state, path, answers, qs, "SEED_CONFLICTS_WITH_SAVED_ANSWER", "waiting")
                if prior is None:
                    candidates.append(record)
            for record in candidates:
                state["events"].append({k: v for k, v in record.items()
                                        if k not in ("question", "definition_digest")})
                state["answer_records"][record["question_id"]] = record
            # Save imported facts before deriving a new pending question.
            _write(path, state)
            answers, qs, _ = _active(state, base, client_dir)
            _progress(state, answers, qs)
            state["pending"] = _pending(answers, qs, state.get("editing_question_id"))
            state["updated_at"] = _now()
            _write(path, state)
            return _result(state, path, answers, qs, "INTAKE_ANSWERS_SEEDED")
        except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            return {"done": False, "answers": [], "message": "", "outcome": "error",
                    "reason_code": "INTAKE_SESSION_UNREADABLE", "detail": str(exc),
                    "session_path": str(path), "question_id": None, "question_digest": None,
                    "answered_count": 0, "total_count": 0}


def _inspect_stage_ids(db, run_id):
    if not db.is_file():
        return None
    from urllib.parse import quote
    try:
        uri = "file:" + quote(str(db.resolve())) + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as con:
            return {r[0] for r in con.execute("SELECT stage FROM stages WHERE run_id=?", (run_id,))}
    except sqlite3.Error:
        return None


def _existing_store_verified(db):
    """Validate an existing standard store without creating it or sidecars."""
    if not db.is_file():
        return False
    from urllib.parse import quote
    import state_store
    try:
        uri = "file:" + quote(str(db.resolve())) + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as con:
            if con.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                return False
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"meta", "stages", "events", "video_model_lock"} <= tables:
                return False
            version = con.execute("SELECT v FROM meta WHERE k='db_version'").fetchone()
            return bool(version and version[0] == str(state_store.DB_SCHEMA_VERSION))
    except sqlite3.Error:
        return False


def ensure_handoff(run_dir, *, runtime=None):
    """Finish only the free handoff of an already-provenanced confirmed run.

    This is not legacy-answer migration. It never asks/replays questions,
    rewrites an approval or invokes a preference writer/provider. The original
    confirmed answer/model lock must still be valid in an existing DB.
    """
    def refusal(status, reason, outcome="error"):
        return dict(status, handoff_ready=False, changed=False,
                    reason_code=reason, outcome=outcome)

    current = completion_status(run_dir)
    if current.get("valid") and current.get("done"):
        return dict(current, handoff_ready=True, changed=False,
                    outcome="ok", reason_code="INTAKE_HANDOFF_READY")
    proven = completion_status(run_dir, require_handoff=False)
    if not proven.get("valid"):
        return refusal(proven, proven.get("reason_code") or "INTAKE_HANDOFF_UNVERIFIED")
    if not proven.get("exists"):
        return refusal(proven, "INTAKE_HANDOFF_UNVERIFIED")
    if not proven.get("done"):
        return refusal(proven, "INTAKE_NOT_CONFIRMED", "waiting")
    db = Path(run_dir) / "control" / "state.sqlite3"
    if not _existing_store_verified(db):
        return refusal(proven, "VIDEO_MODEL_STATE_UNAVAILABLE")
    path = _session_path(run_dir, None)
    with session_lock(str(path) + ".lock"):
        try:
            # Revalidate under the same lock used by intake before writing.
            current = completion_status(run_dir)
            if current.get("valid") and current.get("done"):
                return dict(current, handoff_ready=True, changed=False,
                            outcome="ok", reason_code="INTAKE_HANDOFF_READY")
            proven = completion_status(run_dir, require_handoff=False)
            if not proven.get("valid") or not proven.get("done") or not _existing_store_verified(db):
                return refusal(proven, "INTAKE_HANDOFF_UNVERIFIED")
            state = json.loads(path.read_text(encoding="utf-8"))
            if runtime is not None:
                if runtime not in ("openclaw", "claude-nine", "openrouter-direct"):
                    return refusal(proven, "AI_MODEL_RUNTIME_UNKNOWN", "waiting")
                state["requested_runtime"] = runtime
            answers = [copy.deepcopy(state["answer_records"][qid]["parsed"])
                       for qid in state["active_question_ids"]]
            #: S75-006: the video model rides on the recap, so it has no asked
            #: answer record. The handoff still needs the model the run will
            #: dispatch with: the client's recorded change, else the
            #: recommended row priced for the length the run chose.
            model_rec = state["answer_records"].get("model")
            if not any(a.get("id") == "model" for a in answers):
                if model_rec is not None:
                    answers.append(copy.deepcopy(model_rec["parsed"]))
                else:
                    length = next((a.get("text") for a in answers
                                   if a.get("id") in ("length", "episode_length")), None)
                    model_q = card._model_question(length or "60 seconds", defaulted=True)
                    answers.append(card._default_row(model_q))
            # Both halves must pass read-only admission before either mutates.
            for check in (_persist_ai_roles, _persist_model_lock):
                blocked = check(state, answers, run_dir, prepare_only=True)
                if blocked:
                    return refusal(proven, blocked, "waiting")
            if not db.is_file():
                return refusal(proven, "VIDEO_MODEL_STATE_UNAVAILABLE")
            for apply in (_persist_ai_roles, _persist_model_lock):
                blocked = apply(state, answers, run_dir)
                if blocked:
                    return refusal(proven, blocked, "waiting")
            # Preserve original answers, confirmation, target and approval data.
            # Only the handoff receipts/runtime/run identity were added above.
            _write(path, state)
            verified = completion_status(run_dir)
            if not verified.get("valid") or not verified.get("done"):
                return dict(verified, handoff_ready=False, changed=True,
                            outcome="error", reason_code="INTAKE_HANDOFF_NOT_VERIFIED")
            return dict(verified, handoff_ready=True, changed=True,
                        outcome="ok", reason_code="INTAKE_HANDOFF_READY")
        except (OSError, ValueError, TypeError, KeyError, IndexError, sqlite3.Error) as exc:
            return dict(refusal(proven, "INTAKE_HANDOFF_UNVERIFIED"), detail=str(exc))

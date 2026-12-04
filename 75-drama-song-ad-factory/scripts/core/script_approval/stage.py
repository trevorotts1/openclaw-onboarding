#!/usr/bin/env python3
"""script_approval.stage: the automatic wiring. `factory.py next` calls run_stage
when the `music` stage is next; `factory.py script-reply` calls it with the client's reply.

run_stage(run_dir, deliver, reply=None, apply_edit=None, checks=None, context=None)
  -> {"outcome", ...}
  outcome "go"      : recorded card answer No, or approved for these lyrics.
  outcome "waiting" : presentation sent (once) and the run is paused; no song
                      generation may start. A question or an acknowledgement for
                      the conversation rides in "messages".
  outcome "blocked" : story or lyric checks failed (nothing sent), the client
                      edit did not re-check, or the saved approval data is
                      missing/corrupt -- an explicit recoverable UNKNOWN
                      (approval_state "unknown", reason APPROVAL_STATE_UNKNOWN),
                      never permission. Its "problems" carry the one concrete
                      question that recovers it; a reply to that question records
                      the missing decision by stable id and the run continues.
The card answers live in `$RUN/card-answers.json`, read by STABLE QUESTION ID
with a schema version (D17): reordering the questions can never turn a saved
Yes into a No, and missing/corrupt data is unknown, never "not asked".
The story check reads the run's recorded purpose from `$RUN/control/method.json`
(the intake card writes it) and hands it to the story validator, so a lesson,
testimonial or sales run is judged by its own purpose's rules. The purpose is
never inferred from the script's text, and a run with no readable purpose is
judged exactly as before.
The script lives in `$RUN/creative/script.json`: {"title", "story": [[act, [lines]]],
"sheet": [{"tag", "lines"}], "lyrics": "<exact text sent to the music request>"}.
`deliver(text)` is the client-delivery sink; it raises if the message did not go out.
Stdlib only; no network here (the sink does the sending).
"""
from __future__ import annotations

import json
import os

try:
    from . import approval_events as AE
    from . import card_answers
    from . import script_approval as SA
except ImportError:  # loaded as a plain module
    import approval_events as AE  # type: ignore
    import card_answers  # type: ignore
    import script_approval as SA  # type: ignore

ANSWERS = card_answers.ANSWERS
SCRIPT = os.path.join("creative", "script.json")
METHOD = os.path.join("control", "method.json")     # the run's recorded purpose


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _purpose(run_dir, SARC):
    """The ONE purpose this run recorded in ``control/method.json``, validated
    against the story validator's own accepted set; None otherwise.

    Only a recorded purpose is ever used. A run with no method record, an
    unreadable one, or a value the validator does not know carries no purpose
    and is judged exactly as before -- the purpose is never guessed from the
    script's text, so a lesson, testimonial or sales variant gets its rules
    solely because the card recorded what the run is for.
    """
    method = _load(os.path.join(run_dir, METHOD))
    value = method.get("purpose") if isinstance(method, dict) else None
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    return value if value in SARC.METHOD_PURPOSES else None


def _problems(run_dir):
    """The story and lyric checks the runbook runs (story_arc, lyric_writer); [] = both pass."""
    import sys
    core = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if core not in sys.path:
        sys.path.insert(0, core)
    out = []
    story = _load(os.path.join(run_dir, "creative", "story.json"))
    lyr = _load(os.path.join(run_dir, "creative", "lyrics.json"))
    if story is None or lyr is None:
        return ["creative/story.json and creative/lyrics.json must exist and be readable"]
    from story_arc import story_arc as SARC  # noqa: PLC0415
    from lyric_writer import lyric_writer as LW  # noqa: PLC0415
    r = SARC.validate_story(story, purpose=_purpose(run_dir, SARC))
    if r["outcome"] != "ok":
        out.append("story: %s" % r["reason_code"])
    g = SARC.grounding_for_run(run_dir)
    if g["outcome"] != "ok":
        out.append("story: %s (%s)" % (g["reason_code"], "; ".join(
            "%s %s" % (e.get("beat"), e.get("detail")) for e in g["errors"][:3])))
    brief = _load(os.path.join(run_dir, "brief.json"))
    if isinstance(lyr, dict) and isinstance(lyr.get("brief"), dict) and "lines" not in lyr \
            and isinstance(lyr.get("lyrics"), list):
        r = LW.validate_campaign(lyr)
    elif isinstance(lyr, dict) and "lines" in lyr:
        r = LW.validate_lyrics(lyr.get("lines"), lyr.get("brief") or brief)
    else:
        r = LW.validate_lyrics(lyr if isinstance(lyr, list) else None, brief)
    if r["outcome"] != "ok":
        out.append("lyrics: %s" % r["reason_code"])
    return out


def _doc(run_dir):
    d = _load(os.path.join(run_dir, SCRIPT))
    if not isinstance(d, dict) or not d.get("sheet"):
        return None
    lyr = d.get("lyrics") or "\n".join(l for s in d["sheet"] for l in s.get("lines") or [])
    return d.get("title") or "Your song", [tuple(a) for a in d.get("story") or []], \
        d["sheet"], lyr, d.get("elements") or {
            k: d.get(k) for k in ("opening_spoken_hook", "earned_song_hook", "song_hook",
                                  "hook_true_at", "becomes_true_at", "true_at_beat",
                                  "erm_drop", "hero_shift", "cta") if d.get(k)}


def _studio_order(run_dir):
    """The studio order this run came from, or None (a chat/manual run)."""
    d = _load(os.path.join(run_dir, "control", "studio-order.json"))
    return d if isinstance(d, dict) and d.get("order_id") else None


def script_media(run_dir, msgs):
    """The script as a FILE the client can open in the chat. A real script PDF
    wins; otherwise the words are written to a plain text file. The text also
    stays in the message, so the client can read it without opening anything."""
    for name in ("script.pdf", "script-for-approval.pdf"):
        pdf = os.path.join(run_dir, "creative", name)
        if os.path.isfile(pdf):
            return [pdf]
    path = os.path.join(run_dir, "creative", "script-for-approval.txt")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n\n".join(str(m) for m in msgs) + "\n")
    os.replace(tmp, path)
    return [path]


def _has_origin(run_dir):
    """True when the run knows the client's own chat (so the file can ride
    in the same chat message). The studio page does not count as a chat."""
    try:
        from choice_card.intake_card import delivery_outbox as DO  # noqa: PLC0415
        origin = DO.resolve_origin(run_dir)
        # A studio order's "channel" is the optional studio page, not a chat.
        return bool(origin) and str(origin.get("channel") or "") != "studio"
    except Exception:  # noqa: BLE001 - no outbox on this box: plain delivery
        return False


def _default_media_sender(run_dir, kind, text, media):
    import sys as _sys
    core = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if core not in _sys.path:
        _sys.path.insert(0, core)
    import approval_ask  # noqa: PLC0415
    return approval_ask.send_ask(run_dir, kind, text, media)


def _send(run_dir, deliver, msgs, studio_publish=None, media_sender=None):
    """Chat first. The script goes to the client's own chat with the script
    file attached (``approval_send`` through ``approval_ask``). The studio page
    is an OPTIONAL mirror: it is tried after the chat send and its failure
    never stops, undoes or hides the chat copy. ``sent`` is marked only when
    the chat send itself worked; a chat failure raises and leaves it unsent."""
    msgs = list(msgs)
    sender = media_sender
    # A deliverer that already goes through the approval sender (it carries the
    # ``no_chat_target`` flag the factory sets) attaches the script itself; any
    # other plain-text sink would send the script with nothing attached, so on a
    # run with a recorded chat the stage attaches the file itself.
    aware = getattr(deliver, "no_chat_target", None) is not None
    if sender is None and msgs and not aware and _has_origin(run_dir):
        sender = _default_media_sender
    if sender is not None and msgs:
        # Same chat message: the first part of the script and the file.
        sender(run_dir, "script", msgs[0], script_media(run_dir, msgs))
        rest = msgs[1:]
    else:
        rest = msgs
    for m in rest:
        deliver(m)
    SA.mark_sent(run_dir)
    receipt = None
    if _studio_order(run_dir) is not None:
        try:
            publish = studio_publish or _default_studio_publish
            receipt = publish(run_dir, msgs)
            if receipt is None:
                raise RuntimeError("studio publication returned nothing")
        except Exception as e:  # noqa: BLE001 - the mirror never blocks the chat copy
            receipt = None
            _note_mirror_failure(run_dir, e)
    if receipt is not None:
        os.makedirs(os.path.join(run_dir, "control"), exist_ok=True)
        with open(os.path.join(run_dir, "control", "studio-script-receipt.json"),
                  "w", encoding="utf-8") as f:
            json.dump(receipt, f, indent=2, sort_keys=True)
    return receipt


def _note_mirror_failure(run_dir, exc):
    """Record that the optional studio mirror did not take the script. The
    client is never told to go to the studio page."""
    try:
        os.makedirs(os.path.join(run_dir, "control"), exist_ok=True)
        with open(os.path.join(run_dir, "control", "studio-mirror-error.json"),
                  "w", encoding="utf-8") as f:
            json.dump({"code": "studio-publish-failed",
                       "detail": str(exc)[:300]}, f, indent=2)
    except OSError:
        pass


def _default_studio_publish(run_dir, msgs):
    """No studio sink wired for this caller: the mirror is simply skipped."""
    raise RuntimeError("studio sink not wired for script presentation")


def _blocked(problems):
    """A blocked script stage carries the four-part client explanation beside
    its problems. The problems name files for the operator; the explanation
    never does, so a client reading it sees plain words."""
    out = {"outcome": "blocked", "problems": list(problems)}
    try:
        import sys as _sys
        import os as _os
        _d = _os.path.dirname(_os.path.abspath(__file__))
        while _d != _os.path.dirname(_d) and not _os.path.exists(
                _os.path.join(_d, "loud_failure.py")):
            _d = _os.path.dirname(_d)
        if _d != _os.path.dirname(_d) and _d not in _sys.path:
            _sys.path.insert(0, _d)
        import loud_failure
        out["client_explanation"] = loud_failure.explain_stop(
            "script-checks-failed", None,
            {"reason_code": "script-checks-failed",
             "detail": "your story or lyrics did not pass their checks",
             "next_action": "fix what the check named and show it again"})
    except Exception:  # noqa: BLE001 - an explanation never breaks a stop
        pass
    return out

def _unknown(state_detail):
    out = {"outcome": "blocked", "reason": "approval-state-unknown",
           "reason_code": AE.UNKNOWN_REASON, "approval_state": "unknown",
           "unknown": {"detail": state_detail}, "recoverable": True,
           "problems": [SA.UNKNOWN_QUESTION], "messages": []}
    # Owner order 2026-11-20: the client meets this stop (the approval record
    # is unreadable), so it carries the four-part message beside the code.
    try:
        import sys as _sys
        import os as _os
        _d = _os.path.dirname(_os.path.abspath(__file__))
        while _d != _os.path.dirname(_d) and not _os.path.exists(
                _os.path.join(_d, "loud_failure.py")):
            _d = _os.path.dirname(_d)
        if _d != _os.path.dirname(_d) and _d not in _sys.path:
            _sys.path.insert(0, _d)
        import loud_failure
        out["client_explanation"] = loud_failure.explain_stop(
            "APPROVAL_STATE_UNKNOWN", None,
            {"reason_code": "APPROVAL_STATE_UNKNOWN",
             "detail": "the saved script-approval record is missing or "
                       "unreadable: %s" % (state_detail or "no detail"),
             "next_action": "answer the one approval question again"})
    except Exception:  # noqa: BLE001 - an explanation never breaks a stop
        pass
    return out


def _recover_answer(reply):
    """The reply to the one recovery question: option 1 (approve first) or
    option 2 (just make it). Only the client's own words can record it."""
    if AE.is_affirmative(reply):
        return 1
    import re
    if re.search(r"\b(no|nope|dont|don't|skip|make it|just make)\b", str(reply or "").lower()):
        return 2
    return None


def run_stage(run_dir, deliver, reply=None, apply_edit=None, checks=None,
              context=None, studio_publish=None, media_sender=None):
    st = card_answers.load(run_dir)
    dec = card_answers.decision(st, SA.QUESTION_ID)
    if dec["state"] == card_answers.UNKNOWN:
        if reply is None:
            return _unknown(dec.get("detail"))
        n = _recover_answer(reply)          # the client answered the one question
        if n is None:
            return _unknown(dec.get("detail"))
        st = card_answers.repair_decision(run_dir, SA.QUESTION_ID, n, text=str(reply))
        dec = card_answers.decision(st, SA.QUESTION_ID)
        if dec["state"] == card_answers.UNKNOWN:
            return _unknown(dec.get("detail"))
    if dec["state"] != card_answers.YES:
        return {"outcome": "go", "reason": "script-approval-not-asked", "messages": []}

    rec = SA.record_for(run_dir)
    if AE.is_unknown_record(rec):
        return _unknown(rec.get("unknown_detail"))
    doc = _doc(run_dir)
    if doc is None:
        return _blocked(["creative/script.json is missing or has no sheet"])
    title, story, sheet, lyrics, elements = doc
    check = checks or (lambda s, h: _problems(run_dir))
    if rec and rec.get("status") == "approved" and \
            SA.check_script_approval(rec, lyrics, SA.script_sha(title, story, sheet)) is None:
        return {"outcome": "go", "reason": "approved", "messages": []}
    if rec is None:                                       # first time: checks, record, send, pause
        problems = list(check(story, sheet))
        if problems:
            return _blocked(problems)
        msgs = SA.request_approval(run_dir, title, story, sheet, lyrics,
                                   context=context, elements=elements)
        _send(run_dir, deliver, msgs, studio_publish, media_sender)
        return {"outcome": "waiting", "reason": "script-sent", "messages": msgs}
    if reply is None:                                     # resume: stay paused; re-send only if never delivered
        if not rec.get("sent"):
            msgs = SA.request_approval(run_dir, title, story, sheet, lyrics,
                                       maker=rec.get("maker"), context=context,
                                       elements=elements)
            _send(run_dir, deliver, msgs, studio_publish, media_sender)
            return {"outcome": "waiting", "reason": "script-sent", "messages": msgs}
        return {"outcome": "waiting", "reason": "awaiting-client-reply", "messages": []}
    r = SA.handle_reply(run_dir, reply, title, story, sheet, lyrics,
                        apply_edit or (lambda rp, s, h: _no_edit(run_dir, rp, s, h)),
                        check, context=context)
    if r.get("approval_state") == "unknown":
        return _unknown("the approval record is missing or corrupt")
    if r["status"] == "approved":
        return {"outcome": "go", "reason": "approved", "messages": r["messages"]}
    if r["problems"]:
        return _blocked(r["problems"])
    if r.get("edited"):                    # edit applied: keep it on disk, re-send
        d = _load(os.path.join(run_dir, SCRIPT))
        d.update(story=[list(a) for a in r["story"]], sheet=r["sheet"], lyrics=r["lyrics"])
        with open(os.path.join(run_dir, SCRIPT), "w", encoding="utf-8") as f:
            json.dump(d, f, indent=2)
        _send(run_dir, deliver, r["messages"], studio_publish, media_sender)
        return {"outcome": "waiting", "reason": "edit-resent", "messages": r["messages"]}
    msgs = r["messages"]                   # one concrete question, or an acknowledgement
    for m in msgs:
        deliver(m)
    return {"outcome": "waiting",
            "reason": "awaiting-client-reply" if not r.get("asked") else "question-asked",
            "messages": msgs}


def _no_edit(run_dir, reply, story, sheet):
    """CLI default: the agent applies the client's edit to creative/script.json, then re-runs."""
    d = _doc(run_dir)
    return d[1], d[2], d[3]

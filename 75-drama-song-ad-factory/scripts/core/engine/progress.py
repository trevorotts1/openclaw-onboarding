"""progress.py - the one progress block a client sees, the same in every place.

    read(run_dir)              the block: counts, bar, a line per step, what is next
    for_place(place, block)    what one place shows: "mini_app" and "command_center" draw the
                               block's own fields, "telegram" and "terminal" show text(block)
    work(run)                  the engine's turn: keeps the run's one Telegram message and its one
                               card on the Command Center true
    card(run)                  that card: where the run is, this block, the questions with their
                               buttons and the money; what was pressed on it goes to decisions.py
    python3 progress.py --run-dir R [--if-changed]     Claude Code and claude-nine print this

The counts come from STATE.json and nowhere else. A part is an item that counts (planner.py).
When nothing has moved for 5 minutes the last lines say why, in the three plain parts of R-ERR-1.
When a part of the engine itself broke (`trouble` in STATE.json) they say that instead, from the start.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

if __package__:
    from . import decisions, ledger
else:                                              # run by its path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from engine import decisions, ledger

PLACES = ("mini_app", "telegram", "terminal", "command_center")
BAR = 20
STALL_S = 300              # this long with nothing moved, and the block says why
EDIT_EVERY_S = 60          # the Telegram message changes at most this often
LOOK_EVERY_S = 5           # how often the engine's turn reads the run again
COMMAND_S = 60             # one openclaw command may take this long
SEND_TRIES = 3             # tries at the first message; a client never gets a row of them

#: What the client would call a move. A send KIE turned away goes round ready, sending and retry
#: for as long as KIE is busy, and that is standing still.
MOVED_TO = ("sent", "landed", "checked", "done")

PRINTED = os.path.join("control", "progress-printed.json")
TELEGRAM = os.path.join("control", "progress-telegram.json")
CARD = os.path.join("control", "progress-card.json")

#: The columns the run's one card goes through: RUN_COLUMNS in the Command Center's run-columns.ts.
COLUMNS = ("questions", "story", "sound", "pictures", "video", "editing", "delivered")
CARD_MAX = 4000            # characters of summary the board takes in one post
LATE_S = 10                # a finished run whose card is not settled gets another turn after this


# ── the block ───────────────────────────────────────────────────────────────

def read(run_dir, now=None):
    """The block for one run, as plain data."""
    folder = Path(run_dir)
    state = json.loads((folder / ledger.STATE).read_text(encoding="utf-8"))
    done, total, items = state["done"], state["total"], state["items"]
    full = round(BAR * done / total) if total else 0
    if done < total:
        full = min(full, BAR - 1)                  # a full bar means finished
    finished = bool(items) and all(i["status"] == "done" for i in items)
    quiet = (time.time() if now is None else now) - _moved_at(folder)
    stalled = not finished and quiet >= STALL_S
    why = _why(items, state["decisions"]) if stalled else None
    trouble = state.get("trouble")
    if trouble and not finished:                   # as in ledger.next_line(): finished says finished
        why = {"what_went_wrong": trouble["what_went_wrong"], "what_to_do": trouble["what_to_do"],
               "back_on_track": trouble["getting_back_on_track"]}
    return {"run": state["run"], "done": done, "total": total,
            "bar": "[%s]" % ("#" * full + "-" * (BAR - full)),
            "steps": _steps(items, state["decisions"]),
            "decisions": _questions(state["decisions"]),
            # the ledger's own words; the counts in front of them are the block's first line
            "next": state["next"].replace("%d of %d parts done. " % (done, total), "", 1),
            "why": why}


def _moved_at(folder):
    """When the run last moved. A reminder or a memory reading is not a move."""
    at = 0
    for raw in (folder / ledger.LEDGER).read_bytes().split(b"\n"):
        try:
            line = json.loads(raw)
        except ValueError:                         # half a line from a power cut
            continue
        if (line["event"] in ("plan", "add") or line.get("to") in MOVED_TO
                or line["event"] == "decision" and "status" in line):
            at = line["at"]
    return at


def _groups(items):
    """[(the line under the bar, the column of the board's card, its items)], in the order the work
    is done. The words for a picture or a clip and the looks at them are parts, and count in the
    first line, but have no line of their own."""
    tv = any(i["id"] == "voice-track" for i in items)
    return (
        ("Story and words", "story", [i for i in items if i["kind"] == "text"
                                      and not i["id"].startswith("prompt-")]),
        ("Voices and music" if tv else "Song", "sound",
         [i for i in items if i["kind"] in ("sound", "timing", "split")
          or i["id"] in ("voice-track", "mix")]),
        ("Pictures", "pictures", [i for i in items if i["kind"] == "picture"]),
        ("Video", "video", [i for i in items if i["kind"] == "clip"]),
        ("Lip sync check", "video", [i for i in items if i["kind"] == "repair"]),
        ("Putting it together", "editing", [i for i in items if i["kind"] == "join"]))


def _questions(decisions):
    """The questions, for a place that draws its own buttons. Not the ones the client chose not to
    see (question 15), nor one with nothing to press; and no file path leaves this computer."""
    return [dict({k: d.get(k) for k in (
        "id", "kind", "ask", "recommended", "parts", "status", "answer")}, options=[
            {"label": o["label"], "note": o.get("note")} for o in d["options"]])
            for d in decisions if d.get("options") and d.get("answered_by") != "question 15"]


def _steps(items, decisions):
    """The lines under the bar."""
    asked, groups = {d["id"]: d for d in decisions}, _groups(items)
    clips_left = any(i["status"] != "done" for i in groups[3][2])
    lines = []
    for name, _, rows in groups:
        done = sum(i["status"] == "done" for i in rows)
        making = sum(i["status"] not in ("todo", "done") for i in rows)
        if name == "Lip sync check":               # the mouths are looked at clip by clip
            if not groups[3][2]:
                continue
            says = "being fixed" if done < len(rows) else (
                "waiting on video" if clips_left else "done")
        elif not rows:
            continue
        elif name in ("Pictures", "Video"):
            says = "%d of %d" % (done, len(rows))
            if making:
                says = ("%s done, %d being made" % (says, making) if done
                        else "%d of %d being made" % (making, len(rows)))
            elif not done:
                says = "waiting"
        elif done == len(rows):
            pick = str(asked.get("song-choice", {}).get("answer") or "")
            says = "done" + (" - you picked %s" % ("song " + pick if pick.isdigit() else pick)
                             if name == "Song" and pick else "")
        else:
            says = "being made" if done or making else "waiting"
        lines.append({"name": name, "says": says})
    return lines


def _why(items, decisions):
    """Why nothing has moved: what went wrong, what to do, how we get back on track."""
    from intake_preflight import factory

    def parts3(code, **facts):
        told = factory.client_message(code, facts)
        return told["what_went_wrong"], told["what_to_do"], told["getting_back_on_track"]

    asks = sorted((d for d in decisions if d.get("status") == "open"), key=lambda d: (
        ("problem", "money").index(d["kind"]) if d.get("kind") in ("problem", "money") else 2))
    at_kie = [i["kind"] for i in items if i["kind"] in ledger.KIE_KINDS
              and i["status"] in ("ready", "sending", "sent", "retry")]
    if asks and asks[0].get("kind") == "problem":
        parts = (asks[0]["ask"], factory.client_message("progress-follow-card")["what_went_wrong"],
                 factory.client_message("progress-fixed")["what_went_wrong"])
    elif asks:
        parts = parts3("waiting-for-answer", ask=asks[0]["ask"])
    elif at_kie:
        one = at_kie[0] if len(set(at_kie)) == 1 and at_kie[0] in ("clip", "picture") else "part"
        # shortcut: {1} holds the count, so the template in the file grades like the filled line.
        parts = parts3("progress-busy", **{"1": len(at_kie),
                                           "kind": one + (" is" if len(at_kie) == 1 else "s are")})
    elif any(i["status"] == "check_failed" for i in items):
        parts = parts3("progress-check-failed")
    elif any(i["kind"] == "text" and i["status"] in ("writing", "retry") for i in items):
        parts = parts3("progress-writing")
    else:
        parts = parts3("progress-taking")
    return dict(zip(("what_went_wrong", "what_to_do", "back_on_track"), parts))


def text(block):
    """The block in words. Every place that shows words shows exactly these."""
    lines = ["Your video: %d of %d parts done   %s" % (block["done"], block["total"], block["bar"])]
    lines += ["%-19s %s" % (step["name"], step["says"]) for step in block["steps"]]
    why = block["why"]
    lines += [block["next"]] if why is None else [
        "What went wrong: " + why["what_went_wrong"], "What to do: " + why["what_to_do"],
        "Getting back on track: " + why["back_on_track"]]
    return "\n".join(lines)


def for_place(place, block):
    """What this place is given to show."""
    if place not in PLACES:
        raise ValueError("no such place: %s" % place)
    return text(block) if place in ("telegram", "terminal") else block


# ── Claude Code and claude-nine ─────────────────────────────────────────────

def printed(run_dir, if_changed=False, now=None):
    """The words to print; empty when `if_changed` and they are the ones printed last time."""
    words, kept = for_place("terminal", read(run_dir, now)), Path(run_dir) / PRINTED
    if if_changed and _kept(kept).get("text") == words:
        return ""
    _keep(kept, {"text": words})
    return words


# ── Telegram: one message, edited in place ──────────────────────────────────

_turns = {}                # run folder: (when to look again, the thread of the last look)


def work(run):
    """Every few seconds, see if the run's Telegram message is still true, and change it on a
    thread of its own. True while a command is open. Trouble with it never stops the run."""
    _keep_card(run)
    look_at, last = _turns.get(str(run.folder), (0, None))
    now, over = run.clock(), run.finished()        # a finished run gets no turn after this one
    if last and last.is_alive() and not over:
        return True
    if now < look_at and not over:
        return False
    _turns[str(run.folder)] = (now + LOOK_EVERY_S, last)
    try:
        left_alone = _look(run.folder, now)[0]
    except Exception as why:                       # noqa: BLE001 - looked at again on a later turn
        return _trouble(run, why)
    if left_alone and not (over and left_alone != "no chat"):
        return False

    def change():
        try:
            if last:
                last.join()
            telegram(run.folder, now, wait=over)
        except Exception as why:                   # noqa: BLE001 - tried again in a minute
            _trouble(run, why)

    thread = threading.Thread(target=change)       # not a daemon: it may outlast the engine
    _turns[str(run.folder)] = (now + LOOK_EVERY_S, thread)
    thread.start()
    return True


def _trouble(run, why):
    print("progress: %s: %r" % (run.folder.name, why), file=sys.stderr)
    return False


def _chat(folder):
    """The run's Telegram chat, or None. Another channel is never guessed at."""
    from choice_card.intake_card import delivery_outbox   # noqa: PLC0415
    chat = delivery_outbox.load_origin(str(folder)) or {}
    return chat if chat.get("channel") == "telegram" and chat.get("conversation_id") else None


def _look(folder, now):
    """(why the message is left alone, or None; the words it should say; what is kept of it)."""
    if not _chat(folder):
        return "no chat", None, None
    words, kept = for_place("telegram", read(folder, now)), _kept(folder / TELEGRAM)
    if kept.get("text") == words:
        return "same words", words, kept
    if not kept.get("message_id") and kept.get("sends", 0) >= SEND_TRIES:
        return "gave up", words, kept
    return "too soon" if "at" in kept and now < kept["at"] + EDIT_EVERY_S else None, words, kept


def telegram(run_dir, now, wait=False):
    """Send the run's one message, or edit it, and say what was done. Never twice in a minute:
    too soon is left for the next look, or waited out when there will be none."""
    from choice_card.intake_card import intake_card   # noqa: PLC0415
    folder = Path(run_dir)
    left_alone, words, kept = _look(folder, now)
    early = 0
    if left_alone == "too soon" and wait:
        early = kept["at"] + EDIT_EVERY_S - now
        time.sleep(early)
    elif left_alone:
        return left_alone
    chat, path, message_id = _chat(folder), folder / TELEGRAM, kept.get("message_id")
    argv = intake_card.channel_send_argv("telegram", chat["conversation_id"], words,
                                         account=chat.get("account_id"),
                                         thread_id=chat.get("thread_id"))
    if message_id:
        argv[argv.index("send")] = "edit"
        argv += ["--message-id", message_id]
    else:
        kept["sends"] = kept.get("sends", 0) + 1
    kept["at"] = now + early
    _keep(path, kept)                              # noted first: a try that fails counts too
    answer = _openclaw(argv)
    kept["text"] = words
    if not message_id:
        kept["message_id"] = _message_id(answer)
        if not kept["message_id"]:                 # it went out and cannot be edited: no second one
            kept["sends"] = SEND_TRIES
    _keep(path, kept)
    return "edited" if message_id else "sent"


def _openclaw(argv):
    ran = subprocess.run(argv + ["--json"], check=True, capture_output=True, text=True,
                         timeout=COMMAND_S)
    try:
        return json.loads(ran.stdout)
    except ValueError:                             # it was sent all the same
        return {}


def _message_id(answer):
    """The message id, wherever OpenClaw put it in its answer."""
    if isinstance(answer, dict):
        found = answer.get("messageId") or answer.get("message_id")
        if found:
            return str(found)
        answer = list(answer.values())
    return next(filter(None, map(_message_id, answer)), None) if isinstance(answer, list) else None


# ── the Command Center: one card, from the first step to the finished video ─

_cards = {}                # run folder: when to look again, the last look, what went wrong in it


def _keep_card(run):
    """See to the card on a thread of its own: the engine never waits for the board and is not kept
    awake by it. A board that is away, slow or says no is asked again at the next look."""
    mine = _cards.setdefault(str(run.folder), {"due": 0, "last": None, "error": None})
    last, now, over = mine["last"], run.clock(), run.finished()    # over: there is no turn after this
    if not over and (now < mine["due"] or last and last.is_alive()):
        return
    mine["due"] = now + decisions.LOOK_EVERY_S

    def look():
        if last:
            last.join()
        settled = False
        try:
            settled = card(run)
            mine["error"] = None
        except Exception as why:                   # noqa: BLE001 - the board never stops a run
            if mine["error"] != repr(why):
                mine["error"] = repr(why)
                _trouble(run, why)
        if settled is None:
            mine["due"] = now + decisions.AWAY_S
        elif over and not settled and run.clock() - _moved_at(run.folder) < decisions.AWAKE_S:
            time.sleep(LATE_S)                     # by now the engine has taken it off its list
            ledger.open_run(run.folder)            # "Your video is ready" can still be answered there

    thread = threading.Thread(target=look)         # not a daemon: it may outlast the engine
    try:
        thread.start()
    except RuntimeError:                           # no thread left to give: the next look
        return
    mine["last"] = thread


def card(run):
    """Bring the run's one card up to date. True: there is nothing more to do; False: a question on
    it is open; None: this computer has no Command Center. Raises when the board did not take it.
    The board knows the card by the run's id and it is looked for before it is made, so whatever a
    kill cut off is simply done again and there is never a second card."""
    import approval_send                           # noqa: PLC0415
    out, job = approval_send._card_outbox(str(run.folder))
    if out is None:
        return None
    try:
        return None if out.binding_refusal() else _card(run, out, job)
    finally:
        out.db.close()


def _card(run, out, job):
    """Straight through cc_sync's sender and not its queue: only the newest summary is worth sending,
    and the queue would send every old one first."""
    import approval_send                           # noqa: PLC0415
    from . import ladder                           # noqa: PLC0415
    here, path = "/api/ad-campaigns/" + job, run.folder / CARD
    block, kept = read(run.folder, run.clock()), _kept(path)

    def tell(method, where, body=None, fine=(200, 201)):
        try:
            status, told = out.sender(method, where, body)
        except ValueError:                         # its own words would print the address
            raise OSError("the board's address does not work") from None
        if status not in fine:
            if status == 404:                      # the card is gone: the next look makes it again
                path.unlink(missing_ok=True)
            raise OSError("the board said %s to a %s (%s)" % (
                status, method, (told or {}).get("code")))
        return status, told or {}

    waiting = [d["id"] for d in block["decisions"] if d["status"] == "open"]
    if waiting or not kept:
        status, seen = tell("GET", here, fine=(200, 404))
        if status == 404:                          # no requester: the board would write to the chat too
            tell("POST", "/api/ad-campaigns", {
                "job_id": job, "title_prefix": "Your video",
                "show_name": approval_send._run_title(str(run.folder))[:500],
                "workspace": out.workspace, "department": "video",
                "stages": [{"slug": c, "title": c.capitalize()} for c in COLUMNS]})
            kept.pop("sent", None)                 # a new card has not been told anything
        for row in seen.get("card_questions") or ():
            if row.get("decision_id") in waiting and row.get("answered_at") and row.get("answer"):
                decisions.answer(run.folder, row["decision_id"], row["answer"], "Command Center",
                                 run.clock)

    # a post from further back is an old one to the board, so the card never goes back either
    column, spent = max(_column(run), kept.get("column", 0)), ladder.spent_usd(run)
    body = {"stage_slug": COLUMNS[column], "status": "in_progress", "actor": "drama-studio",
            "evidence": _summary(dict(block, spent_usd=None if spent is None else round(spent, 2),
                                      spend_limit_usd=ladder.spend_limit_usd(run)))}
    over = run.finished() and not waiting
    wanted = dict(body, status="done") if over else body
    if kept.get("sent") != wanted:
        _, told = tell("PATCH", here, body)
        if over:
            _end(run, out, here, body, told["task"]["id"])
        _keep(path, {"column": column, "sent": wanted})
    return not waiting


def _column(run):
    """The furthest column that has started."""
    if run.finished() or any(d.get("kind") == "delivery" for d in list(run.decisions.values())):
        return len(COLUMNS) - 1
    return max([0] + [COLUMNS.index(column) for _, column, rows in _groups(list(run.items.values()))
                      if any(i["status"] != "todo" for i in rows)])


def _summary(block):
    """The block as the board takes it: no more than CARD_MAX characters, counted the way JavaScript
    does. The oldest question that is over goes first; every other place still has them all."""
    while True:
        words = json.dumps(block, ensure_ascii=False, separators=(",", ":"))
        asked = block["decisions"]
        if len(words.encode("utf-16-le")) <= 2 * CARD_MAX or not asked:
            return words
        gone = next((d for d in asked if d["status"] != "open"), asked[-1])
        block = dict(block, decisions=[d for d in asked if d is not gone])


def _end(run, out, here, body, card_id):
    """The run is over. The board calls a card done only from "review", and only with something to
    show for it, so the finished video goes on it first. Without one it just stays in Delivered."""
    files = "/api/tasks/%s/deliverables" % card_id
    video = next((i["file"] for i in reversed(list(run.items.values()))
                  if i["kind"] == "join" and i["file"]), None)
    if video and video not in [f["path"] for f in out.sender("GET", files, None)[1]]:
        out.sender("POST", files, {"deliverable_type": "file", "title": "Your video", "path": video})
    for status in ("review", "done"):
        if out.sender("PATCH", here, dict(body, status=status))[0] != 200:
            break


def _kept(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _keep(path, what):
    path.parent.mkdir(parents=True, exist_ok=True)
    ledger._replace(path, json.dumps(what, ensure_ascii=False) + "\n")


def main(argv=None):
    ask = argparse.ArgumentParser(description="Print a run's progress block.")
    ask.add_argument("--run-dir", required=True)
    ask.add_argument("--if-changed", action="store_true", help="print nothing when it is the same")
    asked = ask.parse_args(argv)
    words = printed(asked.run_dir, asked.if_changed)
    if words:
        print(words)


if __name__ == "__main__":
    main()

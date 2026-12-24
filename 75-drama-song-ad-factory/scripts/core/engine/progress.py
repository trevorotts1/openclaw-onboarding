"""progress.py - the one progress block a client sees, the same in every place.

    read(run_dir)              the block: counts, bar, a line per step, what is next
    for_place(place, block)    what one place shows: "mini_app" and "command_center" draw the
                               block's own fields, "telegram" and "terminal" show text(block)
    work(run)                  the engine's turn: keeps the run's one Telegram message true
    python3 progress.py --run-dir R [--if-changed]     Claude Code and claude-nine print this

The counts come from STATE.json and nowhere else. A part is an item that counts (planner.py).
When nothing has moved for 5 minutes the last lines say why, in the three plain parts of R-ERR-1.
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
    from . import ledger
else:                                              # run by its path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from engine import ledger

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
    return {"run": state["run"], "done": done, "total": total,
            "bar": "[%s]" % ("#" * full + "-" * (BAR - full)),
            "steps": _steps(items, state["decisions"]),
            # the ledger's own words; the counts in front of them are the block's first line
            "next": state["next"].replace("%d of %d parts done. " % (done, total), "", 1),
            "why": _why(items, state["decisions"]) if stalled else None}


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


def _steps(items, decisions):
    """The lines under the bar, in the order the work is done. The words for a picture or a clip
    and the looks at them are parts, and count in the first line, but have no line of their own."""
    asked = {d["id"]: d for d in decisions}
    tv = any(i["id"] == "voice-track" for i in items)
    groups = (
        ("Story and words", [i for i in items if i["kind"] == "text"
                             and not i["id"].startswith("prompt-")]),
        ("Voices and music" if tv else "Song",
         [i for i in items if i["kind"] in ("sound", "timing", "split")
          or i["id"] in ("voice-track", "mix")]),
        ("Pictures", [i for i in items if i["kind"] == "picture"]),
        ("Video", [i for i in items if i["kind"] == "clip"]),
        ("Lip sync check", [i for i in items if i["kind"] == "repair"]),
        ("Putting it together", [i for i in items if i["kind"] == "join"]))
    clips_left = any(i["status"] != "done" for i in groups[3][1])
    lines = []
    for name, rows in groups:
        done = sum(i["status"] == "done" for i in rows)
        making = sum(i["status"] not in ("todo", "done") for i in rows)
        if name == "Lip sync check":               # the mouths are looked at clip by clip
            if not groups[3][1]:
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
    nothing = "You do not need to do anything."
    carry_on = "We keep checking, and your video carries on by itself."
    asks = sorted((d for d in decisions if d.get("status") == "open"), key=lambda d: (
        ("problem", "money").index(d["kind"]) if d.get("kind") in ("problem", "money") else 2))
    at_kie = [i["kind"] for i in items if i["kind"] in ledger.KIE_KINDS
              and i["status"] in ("ready", "sending", "sent", "retry")]
    if asks and asks[0].get("kind") == "problem":
        parts = (asks[0]["ask"], "Follow the steps on the card we sent you.",
                 "When that is fixed, your video picks up right where it stopped.")
    elif asks:
        parts = ("We are waiting for your answer: %s" % asks[0]["ask"],
                 "Pick an answer on the card we sent you.",
                 "Your video carries on as soon as you answer. The work so far is safe.")
    elif at_kie:
        one = at_kie[0] if len(set(at_kie)) == 1 and at_kie[0] in ("clip", "picture") else "part"
        parts = ("The video maker is busy, so %d %s taking longer." % (
            len(at_kie), one + (" is" if len(at_kie) == 1 else "s are")), nothing, carry_on)
    elif any(i["status"] == "check_failed" for i in items):
        parts = ("One part of your video did not come out right.", nothing,
                 "We are making that part again a different way. The rest of your video is safe.")
    elif any(i["kind"] == "text" and i["status"] in ("writing", "retry") for i in items):
        parts = ("The writing is taking longer.", nothing, carry_on)
    else:
        parts = ("Part of your video is taking longer.", nothing, carry_on)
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

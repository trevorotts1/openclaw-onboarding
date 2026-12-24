"""progress.py - the one progress block a client sees, the same in every place.

    read(run_dir)                 the block, built from STATE.json
    for_place(place, block)       mini app and Command Center: the block as data;
                                  Telegram, Claude Code and claude-nine: its text
    text(block)                   the block in plain lines
    telegram_update(run_dir)      one message, edited in place, at most once a minute
    terminal_update(run_dir)      printed when it changed, or always for "status"

The block is a bar and "9 of 23 parts done" (parts are the counted items in the ledger),
one line per step, and what happens next (STATE.json's own `next` line). If nothing has
moved for 5 minutes (R-PROG-2) it ends with the three plain parts of R-ERR-1: what went
wrong, what to do, and how we get back on track.

CLI (Claude Code and claude-nine): python3 -m engine.progress --run-dir R [--if-changed]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from pathlib import Path

try:
    from . import ledger
except ImportError:                                # run as a plain script from engine/
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from engine import ledger

STALL_S = 300                                      # 5 minutes with nothing moved
EDIT_EVERY_S = 60                                  # Telegram: at most one edit a minute
BAR_WIDTH = 20
PLACES = ("mini_app", "telegram", "terminal", "command_center")
STEPS = ("Story and words", "Song", "Pictures", "Video", "Lip sync check",
         "Putting it together")
MOVING = ("plan", "add", "move", "decision")       # ledger lines that mean work moved
TG_STATE = os.path.join("control", "progress-telegram.json")
TERMINAL_STATE = os.path.join("control", "progress-terminal.json")
DO_NOTHING = "You do not need to do anything."
CARRY_ON = "We keep checking, and your video carries on by itself."
_KIND_WORDS = {"clip": ("clip", "clips"), "picture": ("picture", "pictures"),
               "sound": ("song", "songs"), "timing": ("word timing", "word timings"),
               "split": ("voice split", "voice splits"),
               "repair": ("lip-sync repair", "lip-sync repairs")}
_ALIASES = {"mini_app": "mini_app", "mini-app": "mini_app", "mini app": "mini_app",
            "app": "mini_app",
            "telegram": "telegram", "terminal": "terminal", "claude_code": "terminal",
            "claude-code": "terminal", "claude code": "terminal",
            "claude-nine": "terminal", "claude_code_and_claude_nine": "terminal",
            "command_center": "command_center", "command-center": "command_center",
            "command center": "command_center", "board": "command_center"}


# ── the block, from STATE.json ──────────────────────────────────────────────

def _step_of(item, by_id):
    kind = item["kind"]
    if kind == "text":
        return "Story and words"
    if kind in ("sound", "timing", "split"):
        return "Song"
    if kind == "picture":
        return "Pictures"
    if kind == "clip":
        return "Video"
    if kind == "repair":
        return "Lip sync check"
    if kind == "check":
        target = by_id.get(item.get("checks") or "", {})
        return {"picture": "Pictures", "clip": "Video", "text": "Story and words",
                "sound": "Song", "repair": "Lip sync check"}.get(
                    target.get("kind"), "Putting it together")
    if kind == "cut":
        return "Song" if item["id"] in ("voice-track", "mix") else "Putting it together"
    return "Putting it together"


def _song_pick(decisions):
    for d in decisions:
        if d.get("id") == "song-choice" and d.get("status") == "answered":
            answer = str(d.get("answer") or "").strip()
            if answer:
                return " - you picked %s" % (("song " + answer) if answer.isdigit() else answer)
    return ""


def _step_line(step, rows, made, song):
    done, total = sum(r["status"] == "done" for r in rows), len(rows)
    making = sum(r["status"] in ("writing", "sending", "sent") for r in rows)
    if step == "Lip sync check" and not rows:
        return "waiting on video" if made < 1 else "done"
    if not rows:
        return "waiting"
    if step in ("Pictures", "Video"):
        if done == 0 and not making:
            return "waiting"
        return "%d of %d%s" % (done, total, " being made" if making else "")
    if done == total:
        return "done" + (song if step == "Song" else "")
    if making:
        return "%d of %d being made" % (done, total)
    return "%d of %d" % (done, total) if done else "waiting"


def _moved_at(state, ledger_path=None):
    """When work last moved: the newest move in the ledger (or item `since` without one)."""
    times = []
    for item in state.get("items") or []:
        if isinstance(item.get("since"), (int, float)):
            times.append(float(item["since"]))
    for d in state.get("decisions") or []:
        for key in ("opened_at", "answered_at"):
            if isinstance(d.get(key), (int, float)):
                times.append(float(d[key]))
    if ledger_path:
        try:
            for raw in Path(ledger_path).read_text(encoding="utf-8").splitlines():
                try:
                    line = json.loads(raw)
                except ValueError:                 # torn last line: it never happened
                    continue
                if isinstance(line, dict) and line.get("event") in MOVING \
                        and isinstance(line.get("at"), (int, float)):
                    times.append(float(line["at"]))
        except OSError:
            pass
    return max(times) if times else None


def _busy_wrong(state):
    items = state.get("items") or []
    open_asks = [d for d in state.get("decisions") or [] if d.get("status") == "open"]
    if open_asks:
        ask = str(open_asks[0].get("ask") or "").strip()
        wrong = ask if ask.lower().startswith("we ") else (
            "We are waiting for your answer: %s" % ask if ask
            else "We are waiting for your answer.")
        return (wrong, "Answer the question in your chat.",
                "As soon as you answer, your video picks up right where it stopped.")
    flying = [i for i in items if i.get("kind") in ledger.KIE_KINDS
              and i.get("status") in ("sending", "sent")]
    if flying:
        kinds = {}
        for item in flying:
            kinds[item["kind"]] = kinds.get(item["kind"], 0) + 1
        if len(kinds) == 1:
            kind, n = next(iter(kinds.items()))
            word = _KIND_WORDS.get(kind, (kind.replace("_", " "), kind.replace("_", " ") + "s"))[n != 1]
            what = "%d %s %s taking longer" % (n, word, "is" if n == 1 else "are")
        else:
            what = "%d parts are taking longer" % len(flying)
        return ("The video maker is busy, so %s." % what, DO_NOTHING, CARRY_ON)
    if any(i.get("status") in ("check_failed", "retry") for i in items):
        return ("One part of your video did not come out right.", DO_NOTHING,
                "We are making that part again a different way. The rest of your video is safe.")
    if any(i.get("status") == "writing" for i in items):
        return ("The writing is taking longer.", DO_NOTHING, CARRY_ON)
    return ("Some parts are taking longer.", DO_NOTHING, CARRY_ON)


def from_state(state, now=None, ledger_path=None):
    """Build the one progress block from STATE.json's contents (pure; no files read)."""
    now = time.time() if now is None else float(now)
    items = state.get("items") or []
    done, total = int(state.get("done") or 0), int(state.get("total") or 0)
    filled = int(done * BAR_WIDTH / total + 0.5) if total else 0
    bar = "#" * filled + "-" * (BAR_WIDTH - filled)
    by_id = {i["id"]: i for i in items}
    decisions = state.get("decisions") or []
    groups = {name: [] for name in STEPS}
    for item in items:
        groups[_step_of(item, by_id)].append(item)
    video_rows = groups["Video"]
    video_done = sum(r["status"] == "done" for r in video_rows)
    song = _song_pick(decisions)
    steps = [{"name": name, "done": sum(r["status"] == "done" for r in groups[name]),
              "total": len(groups[name]),
              "text": _step_line(name, groups[name], video_done, song)} for name in STEPS]
    nxt = str(state.get("next") or "").strip()
    m = re.match(r"^\d+ of \d+ parts done\.\s*", nxt)
    if m:
        nxt = nxt[m.end():]
    moved = _moved_at(state, ledger_path)
    idle = max(0.0, now - moved) if moved is not None else 0.0
    finished = bool(items) and all(i.get("status") == "done" for i in items)
    stalled = moved is not None and not finished and idle >= STALL_S
    stall = None
    if stalled:
        wrong, todo, track = _busy_wrong(state)
        stall = {"what_went_wrong": wrong, "what_to_do": todo,
                 "getting_back_on_track": track}
    return {"run": state.get("run", ""), "done": done, "total": total,
            "bar": "[%s]" % bar,
            "title": "Your video: %d of %d parts done   [%s]" % (done, total, bar),
            "steps": steps, "next": nxt, "moved_at": moved,
            "idle_s": round(idle, 3), "stalled": stalled, "stall": stall}


def read(run_dir, now=None):
    """The block for one run, read from its STATE.json (and ledger.jsonl for the last move)."""
    folder = Path(run_dir).resolve()
    state = json.loads((folder / ledger.STATE).read_text(encoding="utf-8"))
    return from_state(state, now=now, ledger_path=folder / ledger.LEDGER)


def text(block):
    """The block in plain lines: the same words in every place."""
    steps = block.get("steps") or []
    width = max((len(s["name"]) for s in steps), default=0) + 1
    lines = [block["title"]] + [s["name"].ljust(width) + s["text"] for s in steps]
    if block.get("next"):
        lines.append(block["next"])
    stall = block.get("stall")
    if block.get("stalled") and stall:
        lines += ["What went wrong: " + stall["what_went_wrong"],
                  "What to do: " + stall["what_to_do"],
                  "Getting back on track: " + stall["getting_back_on_track"]]
    return "\n".join(lines)


def for_place(place, block):
    """The same block for one place: mini app and Command Center get the data;
    Telegram, Claude Code and claude-nine get its text."""
    name = _ALIASES.get(str(place or "").strip().lower())
    if name is None:
        raise ValueError("unknown place %r (use one of %s)" % (place, ", ".join(PLACES)))
    return dict(block) if name in ("mini_app", "command_center") else text(block)


# ── files for the places that remember what they showed ─────────────────────

def _load(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-%d" % os.getpid())
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def terminal_update(run_dir, block=None, *, now=None, if_changed=True):
    """Text for Claude Code or claude-nine. Changed-only prints nothing when the block
    is the same as last time; a client asking "status" passes if_changed=False."""
    folder = Path(run_dir).resolve()
    body = text(block if block is not None else read(folder, now=now))
    path = folder / TERMINAL_STATE
    if if_changed and _load(path).get("text") == body:
        return ""
    _save(path, {"text": body})
    return body


def _message_id(receipt):
    if isinstance(receipt, dict):
        for key in ("message_id", "messageId", "id"):
            if receipt.get(key) is not None:
                return receipt[key]
        if "result" in receipt:
            return _message_id(receipt["result"])
    return None


def _send_argv(dest, body, account, thread):
    from choice_card.intake_card import intake_card as IC   # noqa: PLC0415
    return IC.channel_send_argv("telegram", dest, body, account=account, thread_id=thread)


def _edit_argv(dest, message_id, body, account, thread):
    return (["openclaw", "message", "edit", "--channel", "telegram",
             "--target", str(dest), "--message-id", str(message_id), "--message", body]
            + (["--account", str(account)] if account else [])
            + (["--thread-id", str(thread)] if thread else []))


def _default_runner():
    from choice_card.intake_card import channel_send as CS   # noqa: PLC0415
    return CS._run_send


def telegram_update(run_dir, block=None, *, now=None, runner=None, channel=None,
                    target=None, account=None, thread_id=None, interval=EDIT_EVERY_S):
    """One Telegram message, edited in place, at most once a minute.

    Sends it the first time; after that edits the same message id only when the block
    changed and `interval` seconds passed since the last send or edit. Returns
    {"action": sent | edited | throttled | unchanged | skipped | sent-no-id, ...}.
    """
    folder = Path(run_dir).resolve()
    now = time.time() if now is None else float(now)
    block = block if block is not None else read(folder, now=now)
    body = text(block)
    from choice_card.intake_card import delivery_outbox as DO   # noqa: PLC0415
    origin = DO.resolve_origin(str(folder)) or {}
    chan = str(channel or origin.get("channel") or "").strip().lower()
    dest = str(target or origin.get("conversation_id") or "").strip()
    if chan != "telegram" or not dest:
        return {"action": "skipped", "reason": "no-telegram-chat"}
    acct = account or origin.get("account_id") or None
    thr = thread_id or origin.get("thread_id") or None
    path = folder / TG_STATE
    seen = _load(path)
    mid = seen.get("message_id")
    run = runner or _default_runner()
    if not mid:
        mid = _message_id(run(_send_argv(dest, body, acct, thr)))
        if mid is None:
            return {"action": "sent-no-id", "chars": len(body)}
        _save(path, {"message_id": str(mid), "text": body, "at": now})
        return {"action": "sent", "message_id": str(mid), "chars": len(body)}
    if seen.get("text") == body:
        return {"action": "unchanged", "message_id": str(mid)}
    last = float(seen.get("at") or 0)
    if now - last < interval:
        return {"action": "throttled", "message_id": str(mid), "due_at": last + interval}
    run(_edit_argv(dest, mid, body, acct, thr))
    _save(path, {"message_id": str(mid), "text": body, "at": now})
    return {"action": "edited", "message_id": str(mid), "chars": len(body)}


def main(argv=None):
    ap = argparse.ArgumentParser(description="The one progress block, for any place.")
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--place", default="terminal",
                    choices=("terminal", "mini-app", "telegram", "command-center"))
    ap.add_argument("--if-changed", action="store_true",
                    help="terminal only: print only when the block changed")
    a = ap.parse_args(argv)
    if a.place == "terminal":
        out = terminal_update(a.run_dir, if_changed=a.if_changed)
        if out:
            print(out)
    elif a.place == "telegram":
        print(json.dumps(telegram_update(a.run_dir), ensure_ascii=False))
    else:
        print(json.dumps(for_place(a.place, read(a.run_dir)), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

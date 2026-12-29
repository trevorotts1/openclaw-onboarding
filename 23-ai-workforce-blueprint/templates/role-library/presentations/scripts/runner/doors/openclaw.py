"""The OpenClaw door: start a run, and send its progress, decisions and errors through the gateway.

OpenClaw chat is one of the three doors to the same runner (R36). Everything here works on a run
folder. It never starts the old engine, never calls a chat service directly, and never types a model
id, limit or price. The only way out is the OpenClaw gateway's own send command, read at run time:

    openclaw message send --target <dest> --channel <channel> --message <text> --json

That command's own help was read on 24 December 2026 (OpenClaw 2026.12.16, 012a457): `--media` may
be repeated and `--presentation` takes JSON with buttons among its fields. The help does NOT say
whether a channel groups several pictures as one album or hands back which button was tapped, so
that stays UNDETERMINED until the one live test to the operator's own chat (owner decision B5; NOT
DONE in this build). Until a source names it, a decision goes out as text with "Reply A, B or C"
and the decision page link. The page shows the pictures and takes the answer.

    # Target, channel and account are read at run time from PRESENTATION_CHAT_TARGET,
    # PRESENTATION_CHAT_CHANNEL and PRESENTATION_CHAT_ACCOUNT; the page address from
    # PRESENTATION_PAGE_BASE. None of them is typed into this file.

    from runner.doors import openclaw
    openclaw.start(run_dir)                                  # same runner, started for OpenClaw
    openclaw.progress_tick(run_dir, gateway)                 # 3 minute rule, plus lane finishes
    openclaw.announce_decision(gateway, opened.decision, opened.token, base_url=page_base)
    openclaw.handle_reply(run_dir, "B", decision_id="picture_fix", unit="picture/slide-014")
    openclaw.send_error(run_dir, "E01", gateway, detail="raw service reply for the log")

Run it as a program too:
    python -m runner.doors.openclaw start|progress|decision|answer|error ...
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .. import decisions as decisions_module
from .. import engine_switch
from .. import errors as errors_module
from .. import ledger as ledger_module
from .. import unit_api
from ..run_folder import ensure_run_from_interview
from ..run_folder import save as save_file

RUN_FILE = "RUN.json"
UNITS_FILE = "units.json"
OUTLINE_FILE = "plan/outline.json"
STATE_FILE = "openclaw-door.json"       # inside the run folder only, one per run
UPDATE_EVERY_SECONDS = 180              # R51 and 03 section 7: at most one update every 3 minutes
SEND_ARGS = ("message", "send")         # the OpenClaw gateway's own send path
GATEWAY_HELP_SOURCE = "openclaw message send --help (OpenClaw 2026.12.16, 012a457)"
ALBUM_WITH_BUTTONS = None               # UNDETERMINED; fallback text below until a source names it
ENV_TARGET = "PRESENTATION_CHAT_TARGET"
ENV_CHANNEL = "PRESENTATION_CHAT_CHANNEL"
ENV_ACCOUNT = "PRESENTATION_CHAT_ACCOUNT"
ENV_PAGE_BASE = "PRESENTATION_PAGE_BASE"

# Plain words for a finished lane. No step ids, no codes, no paths.
LANE_WORDS = {
    "plan": "plan",
    "deck": "deck",
    "speech": "speech",
    "video": "video",
    "sales_page": "sales page",
    "checkout_page": "checkout page",
    "vsl_page": "video sales letter page",
    "workbook": "workbook",
    "infographic": "infographic",
    "emails": "follow-up emails",
    "motion": "moving graphics",
    "bundle": "bundle",
}


# ---- the gateway -----------------------------------------------------------------------------------


class GatewayError(RuntimeError):
    """The OpenClaw gateway did not send the message. The text is for the log, not for the person."""


@dataclass(frozen=True)
class Sent:
    text: str
    message_id: Optional[str] = None
    raw: str = ""


def _message_id(stdout: str) -> Optional[str]:
    lines = [line.strip() for line in (stdout or "").splitlines() if line.strip()]
    for line in reversed(lines):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        for key in ("id", "messageId", "message_id"):
            if isinstance(data.get(key), str) and data[key]:
                return data[key]
        for value in data.values():
            if isinstance(value, dict):
                for key in ("id", "messageId", "message_id"):
                    if isinstance(value.get(key), str) and value[key]:
                        return value[key]
    return None


class CommandGateway:
    """The gateway's own send command as a small client. Target and channel are read at run time."""

    def __init__(self, target: Optional[str] = None, channel: Optional[str] = None,
                 account: Optional[str] = None, *, command: str = "openclaw",
                 timeout: float = 120.0) -> None:
        self.target, self.channel, self.account = target, channel, account
        self.command, self.timeout = command, timeout

    @classmethod
    def from_env(cls, **more: Any) -> "CommandGateway":
        """Target, channel and account come from the environment, never from code."""
        return cls(os.environ.get(ENV_TARGET) or None, os.environ.get(ENV_CHANNEL) or None,
                   os.environ.get(ENV_ACCOUNT) or None, **more)

    def send(self, text: str, *, target: Optional[str] = None, channel: Optional[str] = None) -> Sent:
        text = str(text)
        argv = [self.command, *SEND_ARGS, "--message", text, "--json"]
        chosen_target = target or self.target
        chosen_channel = channel or self.channel
        if chosen_target:
            argv += ["--target", chosen_target]
        if chosen_channel:
            argv += ["--channel", chosen_channel]
        if self.account:
            argv += ["--account", self.account]
        try:
            done = subprocess.run(argv, capture_output=True, text=True, timeout=self.timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise GatewayError(f"the gateway did not run: {exc}") from exc
        if done.returncode != 0:
            detail = (done.stderr or done.stdout or "").strip().replace("\n", " ")[:300]
            raise GatewayError(f"the gateway refused the message (exit {done.returncode}): {detail}")
        return Sent(text=text, message_id=_message_id(done.stdout), raw=done.stdout)


def _send(gateway: Any, text: str) -> Any:
    """Send through a gateway object (real CommandGateway or a test double)."""
    return gateway.send(text)


# ---- start (R36) -----------------------------------------------------------------------------------


def start(run_dir: Any, *, python: Optional[str] = None, mode: Optional[str] = None,
          background: bool = True) -> int:
    """Start the new runner on this run folder from the OpenClaw door. Gives back its process id or -1.

    The runner starts as its own program (engine_switch.start_new_runner), so the same run folder
    carries on from any door and through a restart. A live runner on the folder is not started twice.
    -1 always comes with the plain reason on stderr.
    """
    root = Path(run_dir).resolve()
    try:
        ensure_run_from_interview(root)  # a finished interview becomes the run here; an existing run is left alone
    except ValueError as exc:
        print(f"{str(exc).strip().rstrip('.')}. Nothing was started and nothing was spent.",
              file=sys.stderr, flush=True)
        return -1
    if background and engine_switch.running(root):
        try:
            return int((root / engine_switch.PID_FILE).read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            pass
    return engine_switch.start_new_runner(root, python or sys.executable, background=background, mode=mode)


# ---- the progress line (R51, 03 section 7) ---------------------------------------------------------


def _read_run(root: Path) -> Dict[str, Any]:
    try:
        data = json.loads((root / RUN_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _units_now(root: Path) -> Dict[str, Dict[str, Any]]:
    """Every unit as it is right now. The ledger is the truth; units.json adds names still waiting."""
    known: Dict[str, Dict[str, Any]] = {}
    try:
        data = json.loads((root / UNITS_FILE).read_text(encoding="utf-8"))
        rows = data.get("units") if isinstance(data, dict) else None
        if isinstance(rows, dict):
            for name, rec in rows.items():
                if isinstance(rec, dict):
                    known[str(name)] = {"lane": rec.get("lane"), "state": "waiting"}
    except (OSError, ValueError, AttributeError):
        pass
    try:
        lines = ledger_module.read_lines(root / ledger_module.LEDGER_FILE)
    except OSError:
        lines = []
    for line in lines:
        name = line.get("unit")
        if not name:
            continue
        rec = known.setdefault(name, {"lane": line.get("lane"), "state": "waiting"})
        if line.get("lane"):
            rec["lane"] = line["lane"]
        rec["state"] = ledger_module.state_after(rec["state"], line["event"])
    return known


def _slide_count(root: Path, units: Mapping[str, Any]) -> Optional[int]:
    try:
        outline = json.loads((root / OUTLINE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        outline = {}
    if isinstance(outline, dict):
        for key in ("slides", "slide_count", "count"):
            value = outline.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                return value
    copies = sum(1 for name in units if name.startswith("copy/"))
    return copies or None


def progress_line(run_dir: Any) -> str:
    """The one progress line, the same on the card, the progress page, the terminal and in chat.

    Example: Signature talk (100 slides)   Copy 100/100   Prompts 100/100   Pictures 62/100
    Reads the ledger for every state, so its numbers equal the ledger's at the same moment.
    """
    root = Path(run_dir).resolve()
    run = _read_run(root)
    title = str(run.get("title") or "Your presentation").strip() or "Your presentation"
    units = _units_now(root)
    bars = unit_api.bars(units)
    slides = _slide_count(root, units)
    head = f"{title} ({slides} slides)" if slides else title
    if not bars:
        return head
    return head + "   " + "   ".join(f"{bar['label']} {bar['done']}/{bar['total']}" for bar in bars)


def _as_datetime(value: Any) -> datetime:
    if value is None:
        return ledger_module.now()
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime):
        raise TypeError("now must be a date and time")
    return value if value.tzinfo is not None else value.astimezone()


def _parse_optional(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return _as_datetime(value)
    except (TypeError, ValueError):
        return None


def _load_state(root: Path) -> Dict[str, Any]:
    try:
        data = json.loads((root / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    lanes = data.get("sent_lanes")
    last = data.get("last_update_at")
    return {"last_update_at": last if isinstance(last, str) else None,
            "sent_lanes": [lane for lane in lanes if isinstance(lane, str)] if isinstance(lanes, list) else []}


def _save_state(root: Path, state: Mapping[str, Any]) -> None:
    save_file(root, STATE_FILE, json.dumps(dict(state), indent=1))


def _finished_lanes(units: Mapping[str, Mapping[str, Any]]) -> List[str]:
    states: Dict[str, List[str]] = {}
    for rec in units.values():
        lane = rec.get("lane")
        if isinstance(lane, str) and lane:
            states.setdefault(lane, []).append(str(rec.get("state")))
    return [lane for lane, seen in states.items() if seen and all(state == "done" for state in seen)]


def lane_finished_message(lane: str, line: Optional[str] = None) -> str:
    """The one message sent when a whole lane is done. Plain words, plus the same progress line."""
    words = LANE_WORDS.get(lane, lane.replace("_", " "))
    text = f"Your {words} is finished."
    return f"{text}\n{line}" if line else text


@dataclass(frozen=True)
class ProgressSent:
    kind: str                    # "lane_finished" or "update"
    text: str
    at: str
    lane: Optional[str] = None
    message_id: Optional[str] = None


def progress_tick(run_dir: Any, gateway: Any, *, now: Any = None) -> List[ProgressSent]:
    """One turn of the chat door: send into chat only what R51 allows.

    One message when a lane finishes (always, even inside 3 minutes), plus at most one update every
    3 minutes. The last update time and the lanes already announced are kept in the run folder, so a
    restart does not repeat a message. A failed send leaves the state unchanged for the next turn.
    """
    root = Path(run_dir).resolve()
    when = _as_datetime(now)
    stamp = when.isoformat(timespec="seconds")
    line = progress_line(root)
    units = _units_now(root)
    state = _load_state(root)
    sent: List[ProgressSent] = []
    for lane in _finished_lanes(units):
        if lane in state["sent_lanes"]:
            continue
        text = lane_finished_message(lane, line)
        result = _send(gateway, text)
        state["sent_lanes"].append(lane)
        _save_state(root, state)
        sent.append(ProgressSent("lane_finished", text, stamp, lane, getattr(result, "message_id", None)))
    last = _parse_optional(state["last_update_at"])
    if last is None or (when - last).total_seconds() >= UPDATE_EVERY_SECONDS:
        result = _send(gateway, line)
        state["last_update_at"] = stamp
        _save_state(root, state)
        sent.append(ProgressSent("update", line, stamp, None, getattr(result, "message_id", None)))
    return sent


# ---- decisions (R29, 04 Part 4) --------------------------------------------------------------------


def decision_link(token: str, base_url: Optional[str] = None) -> str:
    """The decision page link: /d/<token> under the page address given at run time."""
    base = (base_url or os.environ.get(ENV_PAGE_BASE) or "").rstrip("/")
    path = decisions_module.page_path(token)
    return f"{base}{path}" if base else path


def _reply_words(keys: Sequence[str]) -> str:
    shown = [str(key) for key in keys if str(key).strip()]
    if not shown:
        return "Open the link to answer."
    if len(shown) == 1:
        return f"Reply {shown[0]}."
    if len(shown) == 2:
        return f"Reply {shown[0]} or {shown[1]}."
    return "Reply " + ", ".join(shown[:-1]) + " or " + shown[-1] + "."


def format_decision(decision: Mapping[str, Any], token: str, *, base_url: Optional[str] = None) -> str:
    """The chat message for one decision. Fallback wording: choices, "Reply A, B or C", page link.

    Pictures stay on the decision page until the gateway's album-and-buttons answer is known (B5).
    """
    question = str(decision.get("question") or "").strip()
    choices = [item for item in (decision.get("choices") or []) if isinstance(item, Mapping)]
    recommended = decision.get("recommended")
    lines = [question, ""]
    for item in choices:
        mark = " (recommended)" if item.get("key") == recommended else ""
        lines.append(f"{item.get('key')}. {str(item.get('label') or '').strip()}{mark}")
    lines += ["", _reply_words([str(item.get("key") or "") for item in choices]),
              "See the pictures and answer here: " + decision_link(token, base_url)]
    return "\n".join(lines)


def announce_decision(gateway: Any, decision: Mapping[str, Any], token: str, *,
                      base_url: Optional[str] = None) -> Sent:
    """Send one open decision to chat. Returns what the gateway gave back."""
    text = format_decision(decision, token, base_url=base_url)
    return _send(gateway, text)


def open_decisions(run_dir: Any) -> List[Dict[str, Any]]:
    """Every decision still open in this run folder, oldest first."""
    return decisions_module.Decisions(Path(run_dir).resolve()).current(open_only=True)


def _choice_from_text(question: Mapping[str, Any], text: Any) -> Optional[str]:
    if not isinstance(text, str) or not text.strip():
        return None
    raw = text.strip()
    cleaned = raw.rstrip(".!? ").strip()
    lower = cleaned.lower()
    choices = [item for item in (question.get("choices") or []) if isinstance(item, Mapping)]
    for item in choices:
        if str(item.get("key") or "").strip().lower() == lower:
            return str(item.get("key"))
    for item in choices:
        if str(item.get("label") or "").strip().lower() in (lower, raw.lower()):
            return str(item.get("key"))
    if question.get("allow_typed_answer"):
        return raw
    return None


def handle_reply(run_dir: Any, text: Any, *, decision_id: Optional[str] = None,
                 unit: Optional[str] = None, now: Any = None) -> str:
    """Take the person's chat reply as the answer. First answer wins; a late one says so.

    Returns the plain words for chat: a thank-you, a nudge to reply A/B/C, or exactly
    "Already answered: <key>." when another place answered first. Writes only through Decisions.
    """
    root = Path(run_dir).resolve()
    book = decisions_module.Decisions(root)
    question: Optional[Dict[str, Any]] = None
    if decision_id and unit:
        question = book.get(str(decision_id), str(unit))
    else:
        open_now = book.current(open_only=True)
        if decision_id:
            open_now = [item for item in open_now if item.get("id") == decision_id]
        if unit:
            open_now = [item for item in open_now if item.get("unit") == unit]
        if len(open_now) == 1:
            question = open_now[0]
        elif not open_now:
            return "There is no question waiting for an answer right now. Reply to a newer question if you got one."
        else:
            return "More than one question is waiting. Reply to the question I asked you last, or open your decision link."
    if question is None:
        return "I could not find that question. Open your decision link, or reply to the newest question I sent you."
    if question.get("state") != "open":
        return decisions_module.already_answered_text(question)
    choice = _choice_from_text(question, text)
    keys = [str(item.get("key") or "") for item in (question.get("choices") or []) if isinstance(item, Mapping)]
    if choice is None:
        return "I did not catch that. " + _reply_words(keys)
    try:
        saved = book.answer(str(question["id"]), str(question["unit"]), choice,
                            answered_from="chat", answered_by="person", now=now)
    except decisions_module.AlreadyAnswered as late:
        return str(late)
    except ValueError:
        return "I did not catch that. " + _reply_words(keys)
    return f"Saved your answer: {saved['answer']}. Thank you."


# ---- errors (R48, 04 Part 6) -----------------------------------------------------------------------


@dataclass(frozen=True)
class ErrorSent:
    """What the door showed in chat and whether the gateway took it."""
    shown: Any
    sent: bool
    message_id: Optional[str] = None
    send_error: str = ""

    @property
    def text(self) -> str:
        return self.shown.text


def send_error(run_dir: Any, code: Any, gateway: Any, *, detail: Any = "",
               fields: Optional[Mapping[str, Any]] = None, variant: Optional[str] = None,
               place: str = "chat") -> ErrorSent:
    """Show one error in chat in the three-part plain words; code and full detail go to errors.log.

    The message and log line come from errors.show_error. If the gateway is down, the error is
    still logged, the chat-unreachable error is logged for the progress page and card, and this
    never raises, so the run keeps working.
    """
    root = Path(run_dir).resolve()
    shown = errors_module.show_error(code, detail=detail, run_dir=root, fields=fields,
                                     variant=variant, place=place)
    try:
        result = _send(gateway, shown.text)
    except Exception as exc:  # noqa: BLE001 -- a chat failure must never stop the run
        send_detail = f"{type(exc).__name__}: {exc}"
        errors_module.show_error("chat_unreachable", detail=send_detail, run_dir=root, place="page")
        return ErrorSent(shown=shown, sent=False, send_error=send_detail)
    return ErrorSent(shown=shown, sent=True, message_id=getattr(result, "message_id", None))


# ---- run as a program ------------------------------------------------------------------------------


def _gateway_for_cli() -> CommandGateway:
    return CommandGateway.from_env()


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run one presentation job from OpenClaw chat.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("start", help="start the runner on a run folder")
    p.add_argument("--run-dir", required=True)
    p.add_argument("--mode")

    p = sub.add_parser("progress", help="send the progress update chat allows now")
    p.add_argument("--run-dir", required=True)

    p = sub.add_parser("decision", help="send one open decision to chat")
    p.add_argument("--run-dir", required=True)
    p.add_argument("--id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--token", required=True)
    p.add_argument("--base-url")

    p = sub.add_parser("answer", help="take the person's chat reply as an answer")
    p.add_argument("--run-dir", required=True)
    p.add_argument("--text", required=True)
    p.add_argument("--id")
    p.add_argument("--unit")

    p = sub.add_parser("error", help="show one known error in chat")
    p.add_argument("--run-dir", required=True)
    p.add_argument("--code", required=True)
    p.add_argument("--detail", default="")

    args = parser.parse_args(argv)
    if args.command == "start":
        try:
            pid = start(args.run_dir, mode=args.mode)
        except FileNotFoundError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        if pid < 0:
            return 1  # start() already said why, and starting again does not help every reason
        print(f"Started the run (process {pid}).")
        return 0
    if args.command == "answer":
        print(handle_reply(args.run_dir, args.text, decision_id=args.id, unit=args.unit))
        return 0
    gateway = _gateway_for_cli()
    try:
        if args.command == "progress":
            for item in progress_tick(args.run_dir, gateway):
                print(item.text)
        elif args.command == "decision":
            decision = decisions_module.Decisions(Path(args.run_dir).resolve()).get(args.id, args.unit)
            if decision is None:
                print("I could not find that question. Open your decision link, or reply to the newest question I sent you.",
                      file=sys.stderr)
                return 1
            result = announce_decision(gateway, decision, args.token, base_url=args.base_url)
            print(getattr(result, "text", format_decision(decision, args.token, base_url=args.base_url)))
        else:
            result = send_error(args.run_dir, args.code, gateway, detail=args.detail)
            print(result.text)
            if not result.sent:
                print("The chat message was not sent. The run keeps going.", file=sys.stderr)
                return 1
    except GatewayError:
        print("The chat message was not sent. The run keeps going.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

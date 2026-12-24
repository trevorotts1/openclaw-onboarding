"""Errors in plain words (spec R48, screen inventory 04 Part 6).

Every door calls one function to show an error:

    shown = show_error("E01", detail="the picture service said the credits are out", run_dir=run_dir, place="chat")
    print(shown.text)

The person sees the three parts from messages.json and a next step. The code and the full
detail go to one line of errors.log in the run folder, beside the exact message shown. An
unknown, missing or bad code gets the catch-all (row 25); showing an error never raises and
never changes the run. The words a person reads contain no codes, rule ids or file paths.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

MESSAGES_FILE = Path(__file__).with_name("messages.json")
LOG_FILE = "errors.log"
LABELS = (("what_happened", "What happened"), ("what_to_do", "What to do"),
          ("back_on_track", "Back on track"), ("next_step", "Next step"))
PARTS = tuple(name for name, _ in LABELS)
_DEFAULT_FIELDS = {"amount": "some space", "name": "another picture maker"}


@dataclass(frozen=True)
class Shown:
    """What a person reads. It holds no code, no rule id and no file path."""
    what_happened: str
    what_to_do: str
    back_on_track: str
    next_step: str
    text: str
    logged: bool

    def __str__(self) -> str:
        return self.text


def load_messages(path: Path = MESSAGES_FILE) -> List[Dict[str, Any]]:
    """Read and check the message file. ValueError when a row is not whole."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = data.get("messages") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError("messages.json needs a non-empty messages list")
    codes, keys, fallbacks = set(), set(), 0
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("each message must be an object")
        missing = [name for name in ("code", "key", *PARTS) if not str(row.get(name) or "").strip()]
        if missing:
            raise ValueError(f"message {row.get('key') or row.get('code')}: missing {', '.join(missing)}")
        if row["code"] in codes or row["key"] in keys:
            raise ValueError(f"message {row['code']} / {row['key']} is listed twice")
        codes.add(row["code"])
        keys.add(row["key"])
        if row.get("fallback"):
            fallbacks += 1
    if fallbacks != 1:
        raise ValueError("messages.json needs exactly one fallback message")
    return rows


MESSAGES = load_messages()


def show_error(code: Any, detail: Any = "", run_dir: Optional[Path] = None, *,
               fields: Optional[Mapping[str, Any]] = None, variant: Optional[str] = None,
               place: Optional[str] = None) -> Shown:
    """The one way a door shows an error: plain three-part message, code and detail in the log.

    `code` may be an entry's code or key. Anything else uses the catch-all. Pass `run_dir` to write
    the log line (errors.log in the run folder); without it the message still shows and `logged` is
    False. `fields` fills placeholders such as amount and name. `variant` picks an entry's other
    wording (server, wrong_kind). Showing an error never raises and never changes the run.
    """
    entry, called_with = _entry_for(code)
    part_values = _parts(entry, fields, variant)
    text = "\n".join(f"{label}: {part_values[name]}" for name, label in LABELS)
    logged = _log(run_dir, entry, called_with, _text(detail), variant, place, text)
    return Shown(part_values["what_happened"], part_values["what_to_do"], part_values["back_on_track"],
                 part_values["next_step"], text, logged)


def _entry_for(code: Any) -> Tuple[Mapping[str, Any], str]:
    called_with = "" if code is None else str(code).strip()
    if called_with:
        for entry in MESSAGES:
            if called_with in (entry["code"], entry["key"]):
                return entry, called_with
        for entry in MESSAGES:
            if called_with.lower() == str(entry.get("name", "")).lower():
                return entry, called_with
    return next(entry for entry in MESSAGES if entry.get("fallback")), called_with


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, BaseException):
        return f"{type(value).__name__}: {value}"
    return str(value)


def _parts(entry: Mapping[str, Any], fields: Optional[Mapping[str, Any]],
           variant: Optional[str]) -> Dict[str, str]:
    values: Dict[str, Any] = dict(_DEFAULT_FIELDS)
    values.update(entry.get("defaults") or {})
    if isinstance(fields, Mapping):
        values.update({str(key): value for key, value in fields.items() if value is not None})
    changes = {}
    if variant:
        changes = (entry.get("variants") or {}).get(str(variant)) or {}
    return {name: _fill(changes.get(name, entry[name]), values) for name in PARTS}


def _fill(template: Any, values: Mapping[str, Any]) -> str:
    text = str(template)
    for key, value in values.items():
        text = text.replace("{" + key + "}", str(value))
    return text


def _log(run_dir: Optional[Path], entry: Mapping[str, Any], called_with: str, detail: str,
         variant: Optional[str], place: Optional[str], message: str) -> bool:
    if run_dir is None:
        return False
    line = {"t": datetime.now().astimezone().isoformat(timespec="seconds"), "code": entry["code"],
            "key": entry["key"], "called_with": called_with, "place": place, "variant": variant,
            "detail": detail, "message": message}
    data = json.dumps(line, ensure_ascii=False).encode("utf-8") + b"\n"
    try:
        fd = os.open(Path(run_dir) / LOG_FILE, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            if os.write(fd, data) != len(data):
                raise OSError("the error log kept only part of the line")
            os.fsync(fd)
        finally:
            os.close(fd)
        return True
    except (OSError, TypeError, ValueError):
        return False

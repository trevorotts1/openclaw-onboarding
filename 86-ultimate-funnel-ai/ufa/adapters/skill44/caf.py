"""Skill 44 (and Skill 50) driven only through the host, by their own entry points.

No process is started here, no socket is opened, no credential value is read and no home folder is
named: the host gives the skill folder (F01 `Host.skill_folder`) and the named settings each child
needs (F01 `Host.run_child`), and every answer comes back as a checked `child_result`. A child that
never answers is `unknown`, never done.

The command lines below are read from the repository's own Skill 44 CLI (`gohighlevel_cli.py`) and
Skill 50 entry (`email-engine-entry.sh`).
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, NamedTuple, Optional

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NotAvailable, Refusal

SKILL44_NUMBER = 44
SKILL50_NUMBER = 50
CAF_ENTRY = ("tools", "engine", "caf")
EMAIL_ENTRY = "email-engine-entry.sh"

# The NAMED settings each child needs; the host resolves the values and blanks them in the answer.
READ_SETTINGS = ("GOHIGHLEVEL_API_KEY", "GOHIGHLEVEL_LOCATION_ID")
GATE_SETTINGS = ("MISSION_CONTROL_URL", "MC_API_TOKEN")
WORKFLOW_SETTINGS = ("GOHIGHLEVEL_API_KEY", "GOHIGHLEVEL_LOCATION_ID",
                     "GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN", "MISSION_CONTROL_URL", "MC_API_TOKEN")
# A build also meets PLAN MODE, which binds the owner's yes to this company.
BUILD_SETTINGS = (*WORKFLOW_SETTINGS, "COMPANY_SLUG")
WRITE_SETTINGS = ("GOHIGHLEVEL_API_KEY", "GOHIGHLEVEL_LOCATION_ID", "MISSION_CONTROL_URL", "MC_API_TOKEN")
EMAIL_SETTINGS = ("MISSION_CONTROL_URL", "MC_API_TOKEN")

MAX_READ_ROWS = 100

_TAG_RE = re.compile(r"<[^>]+>")


class ChildOutcome(NamedTuple):
    """What one child process answered. `ok` is exit 0; `timed_out` is the unknown outcome."""
    ok: bool
    timed_out: bool
    exit_code: int
    data: Any
    error: str
    unavailable: bool = False


def safe_line(text: Any, limit: int = 300) -> str:
    """One plain line for a Result message or recovery action: no newline, no secret-looking value."""
    line = " ".join(str(text or "").split())
    if not line:
        return ""
    if records.SECRET_VALUE.search(line):
        return "Skill 44 answered with a message that may hold a credential; read it in Skill 44's own output."
    return line[:limit]


def visible_words(text: Any) -> str:
    """The words a visitor could read in an HTML or plain-text body."""
    return " ".join(_TAG_RE.sub(" ", str(text or "")).replace("&nbsp;", " ").split())


def parse_json(output: Any) -> Any:
    text = (output or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _first_line(*sources: Any) -> str:
    for source in sources:
        for raw in str(source or "").splitlines():
            line = raw.strip()
            if line and not line.startswith("[caf]"):  # caf's own notice about its settings, printed before every answer
                return line
    return ""


class Caf:
    """The `caf` command line of Skill 44, and Skill 50's sanctioned entry, through the host."""

    def __init__(self, host: Any, *, timeout_seconds: int = 600):
        self.host = host
        self.timeout_seconds = int(timeout_seconds)

    def _folder(self, number: int) -> Optional[str]:
        folder = self.host.skill_folder(number)
        return folder if isinstance(folder, str) and folder.strip() else None

    def run_email_engine(self, run_dir: str, *, folder: Optional[str] = None,
                         timeout_seconds: Optional[int] = None) -> ChildOutcome:
        """Run Skill 50's one sanctioned command for a run directory inside this run's folder, through its own checks of
        the words. Its last phase asks for the owner's yes to a send, and here nothing is sent."""
        base = self._folder(SKILL50_NUMBER)
        if base is None:
            return ChildOutcome(False, False, -1, None, "Skill 50 (50-email-engine) is not on this machine",
                                unavailable=True)
        argv = ["bash", os.path.join(base, EMAIL_ENTRY), "--run-dir", str(run_dir), "--upto", "P3-QC"]
        return self._child(argv, settings=EMAIL_SETTINGS, environment=None, folder=folder,
                           timeout_seconds=timeout_seconds)

    def run_caf(self, args, *, settings=(), environment=None, folder: Optional[str] = None,
                timeout_seconds: Optional[int] = None) -> ChildOutcome:
        """Run one `caf --json ...` command."""
        base = self._folder(SKILL44_NUMBER)
        if base is None:
            return ChildOutcome(False, False, -1, None, "Skill 44 (44-convert-and-flow-operator) is not on this machine",
                                unavailable=True)
        argv = ["bash", os.path.join(base, *CAF_ENTRY), "--json", *list(args)]
        return self._child(argv, settings=settings, environment=environment, folder=folder,
                           timeout_seconds=timeout_seconds)

    def _child(self, argv, *, settings, environment, folder, timeout_seconds) -> ChildOutcome:
        try:
            answer = records.check_shape("child_result", self.host.run_child(
                argv, settings=tuple(settings), environment=dict(environment or {}), folder=folder,
                timeout_seconds=int(timeout_seconds or self.timeout_seconds)))
        except NotAvailable as exc:
            return ChildOutcome(False, False, -1, None, safe_line(str(exc)), unavailable=True)
        except Refusal as exc:
            return ChildOutcome(False, False, -1, None, safe_line(str(exc)), unavailable=True)
        if answer["timed_out"]:
            return ChildOutcome(False, True, answer["exit_code"], None, "")
        # Skill 50 says which of its checks failed, and why, in its output; its error output opens with other notices
        failing = "\n".join(line for line in answer["output"].splitlines() if line.strip().startswith("[FAIL]"))
        err = _first_line(failing, answer["error_output"], answer["output"])
        if answer["exit_code"] != 0:
            return ChildOutcome(False, False, answer["exit_code"], None, safe_line(err))
        return ChildOutcome(True, False, 0, parse_json(answer["output"]), safe_line(err))


def contact_record(data: Any) -> dict:
    """The contact dict inside a `caf contacts get` answer."""
    if not isinstance(data, dict):
        return {}
    for key in ("contact", "data"):
        if isinstance(data.get(key), dict):
            return data[key]
    return data


def rows_of(data: Any, what: str) -> list:
    """The list of records inside one `caf --json` answer for a read."""
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if not isinstance(data, dict):
        return []
    list_keys = ("contacts", "submissions", "customFields", "tags", "forms", "workflows", "data", "items")
    for key in list_keys:
        if isinstance(data.get(key), list):
            return [row for row in data[key] if isinstance(row, dict)]
    for key in ("contact", "workflow", "form"):
        if isinstance(data.get(key), dict):
            return [data[key]]
    if what == "workflow":
        return [data]
    if what in ("contacts", "custom_fields", "tags", "forms", "form_submissions", "workflows"):
        return []
    return [data]

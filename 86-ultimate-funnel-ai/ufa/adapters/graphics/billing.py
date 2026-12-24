"""The one billing path of graphics production (F13-A1, F13-A2).

The older helpers stay where they are and keep their own work:
  * Skill 45 (`diu_validator.py prompt-band`) gives the visual direction's band gate and the
    independent prompt check. It never submits anything.
  * Skill 66 (`select_image_model.py`) chooses the model from the request. It never submits.
  * Skill 74 (`kie_live_adapter.py`) owns prompt limits, price, the one paid `submit`, polling
    (`wait`) and the download (`save`). `submit` is the only command that calls createTask; its
    sibling `run` would submit underneath, so this operator forbids it.
Everything reaches Skill 74 through `skill74`, so there is one place to read the billing path.
`reserve_cost` records the owner's approved cost limit once under the job key before `submit_once`
is called; a repeated or late request finds that record and never submits again. `trace_billing_path`
reads the installed helper files and reports which of them reaches the provider's createTask and
which commands this operator called, so the single billing path can be traced and asserted.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys

SKILL45, SKILL66, SKILL74 = 45, 66, 74
KIE_SCRIPT = "scripts/kie_live_adapter.py"
ONE_CHARGE_COMMAND = "submit"
READ_ONLY_COMMANDS = ("price", "prompt-budget", "wait", "save", "validate", "latest-family", "schema")
FORBIDDEN_COMMANDS = ("run",)

# The older helpers this operator puts in front of, for the billing trace.
TRACE_HELPERS = (
    (SKILL45, "scripts/diu_validator.py", "visual direction band and the independent prompt check"),
    (SKILL66, "scripts/select_image_model.py", "model selection"),
    (SKILL74, KIE_SCRIPT, "prompt limits, price, submit, wait and save"),
)

_CREATE_TASK = re.compile(r"jobs/createTask")
_SUBMIT_CALL = re.compile(r"ad\.cmd_(submit|run)\(")
_SUBCOMMAND_LINE = re.compile(r'a\.cmd == "([a-z][a-z-]*)"')


class SkillError(RuntimeError):
    """A helper could not answer. `code` names whether it was missing, silent or refused."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def skill_script(host, skill, relative):
    """The absolute entry point of a helper inside the skill folder the host names."""
    folder = host.skill_folder(skill)
    if not folder or not os.path.isdir(folder):
        raise SkillError("skill_missing", f"Skill {skill} is not on this machine")
    return os.path.join(folder, *relative.split("/"))


def run_skill(host, skill, relative, args, *, folder=None, input_text=None, timeout=600,
              optional_settings=()):
    """One child process of an older helper. Nothing here retries it."""
    script = skill_script(host, skill, relative)
    return host.run_child([sys.executable, script, *args], optional_settings=optional_settings,
                          folder=folder, input_text=input_text, timeout_seconds=timeout)


def skill74(host, command, args=(), **more):
    """The only door to Skill 74. `submit` is the one charging command; `run` is refused."""
    if command in FORBIDDEN_COMMANDS:
        raise SkillError("command_forbidden",
                         f"the KIE adapter command {command!r} would submit underneath; use submit")
    if command != ONE_CHARGE_COMMAND and command not in READ_ONLY_COMMANDS:
        raise SkillError("command_forbidden", f"the KIE adapter command {command!r} is not on the one billing path")
    more.setdefault("optional_settings", ("KIE_API_KEY",))  # the adapter resolves its own key
    return run_skill(host, SKILL74, KIE_SCRIPT, [command, "--json", *args], **more)


def child_envelope(answer):
    """The JSON object a child printed, or None when it timed out, failed to start or printed none."""
    if not isinstance(answer, dict) or answer.get("timed_out"):
        return None
    text = answer.get("output")
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def error_line(envelope):
    """The provider's or helper's own error sentence, trimmed, or None."""
    err = envelope.get("error") if isinstance(envelope, dict) else None
    if isinstance(err, dict):
        for key in ("msg", "code"):
            value = err.get(key)
            if isinstance(value, str) and value.strip():
                return " ".join(value.split())[:240]
    return None


# ---- the read-only older helpers ---------------------------------------------------------------
def select_model(host, request, folder):
    """Skill 66 chooses the model for the request; it is never overridden here."""
    answer = run_skill(host, SKILL66, "scripts/select_image_model.py", [request, "--json"], folder=folder)
    found = child_envelope(answer)
    if found is None:
        raise SkillError("no_answer", "the model selector gave no readable answer")
    model_id = found.get("selected_model_id")
    if found.get("valid") is not True or not isinstance(model_id, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", model_id):
        reason = found.get("reason")
        message = " ".join(reason.split())[:240] if isinstance(reason, str) and reason.strip() else "no model can serve this request"
        raise SkillError("no_model", message)
    return model_id, found


def prompt_limits(host, model_id, prompt, folder):
    """Skill 74 prompt-budget on the exact prompt: the one prompt-limit authority."""
    answer = skill74(host, "prompt-budget",
                     ["--model", model_id, "--check", "--prompt-file", "-"], folder=folder, input_text=prompt)
    found = child_envelope(answer)
    if found is None:
        raise SkillError("no_answer", "the prompt limit check gave no readable answer")
    return found


def render_price(host, model_id, folder):
    """Skill 74 price: the conservative credit estimate and its preflight requirement."""
    answer = skill74(host, "price", ["--model", model_id], folder=folder)
    found = child_envelope(answer)
    if found is None:
        raise SkillError("no_answer", "the render price check gave no readable answer")
    if found.get("state") == "fail":
        raise SkillError("no_price", error_line(found) or "the render price could not be determined")
    return found


def usd_per_credit(host):
    """Dollars for one KIE credit, read from Skill 74's own price evidence, or None."""
    try:
        folder = host.skill_folder(SKILL74)
        if not folder:
            return None
        with open(os.path.join(folder, "references", "kie-default-price-evidence.json"), encoding="utf-8") as fh:
            data = json.load(fh)
        rate = data.get("usd_per_credit") if isinstance(data, dict) else None
        return float(rate) if isinstance(rate, (int, float)) and not isinstance(rate, bool) and rate > 0 else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def money_from_credits(credits, rate):
    """Whole cents for a known credit count, or None when it is not known (never nought)."""
    if isinstance(credits, bool) or not isinstance(credits, (int, float)) or credits < 0 or rate is None:
        return None
    return {"amount_minor": int(math.ceil(round(credits * rate * 100, 6))), "currency": "USD"}


# ---- the one paid submit and its read-only follow-up ---------------------------------------------
def submit_once(host, request_path, folder, timeout=300):
    """THE one paid call: Skill 74 submit in active mode on the frozen request file.

    Never retried. Returns one of:
      {"outcome": "queued", "task_id": ..., "model_id": ...}   provider accepted the order once
      {"outcome": "failed", "message": ...}                    provider refused; no charge to replay
      {"outcome": "skipped", "message": ...}                   adapter off/shadow; nothing was sent
      {"outcome": "no_answer"}                                 sent and no answer: unknown, never resend
    """
    answer = skill74(host, ONE_CHARGE_COMMAND, ["--request", request_path, "--mode", "active"],
                     folder=folder, timeout=timeout)
    envelope = child_envelope(answer)
    if envelope is None:
        return {"outcome": "no_answer"}
    state, task_id = envelope.get("state"), envelope.get("task_id")
    if state == "queued" or (state == "success" and isinstance(task_id, str) and task_id.strip()):
        if isinstance(task_id, str) and task_id.strip():
            return {"outcome": "queued", "task_id": task_id, "model_id": envelope.get("model_id")}
        return {"outcome": "no_answer"}
    if state == "fail":
        return {"outcome": "failed", "message": error_line(envelope) or "the provider refused the order"}
    if state == "skipped":
        return {"outcome": "skipped", "message": error_line(envelope) or "the adapter skipped the order"}
    return {"outcome": "no_answer"}


def wait_once(host, task_id, folder, seconds):
    """One read of the provider's task status through Skill 74 wait. It never submits."""
    answer = skill74(host, "wait", ["--task-id", task_id, "--timeout", str(seconds)],
                     folder=folder, timeout=max(60, seconds + 30))
    return child_envelope(answer)


def save_file(host, task_id, save_dir, folder):
    """Download a finished task's file through Skill 74 save. It never submits."""
    answer = skill74(host, "save", ["--task-id", task_id, "--save-dir", save_dir],
                     folder=folder, timeout=300)
    return child_envelope(answer)


# ---- tracing the single billing path through the older helpers ------------------------------------
def _submitting_commands(text):
    """The CLI subcommands of Skill 74 whose dispatch calls cmd_submit or cmd_run (read from the file)."""
    found, current = [], None
    for line in text.splitlines():
        match = _SUBCOMMAND_LINE.search(line)
        if match:
            current = match.group(1)
            continue
        if current and _SUBMIT_CALL.search(line):
            found.append(current)
            current = None
    return sorted(set(found))


def trace_billing_path(host, called=()):
    """Read the installed helpers and report the single billing path through them.

    `called` is the list of (skill number, command) pairs this operator invoked, for example
    [(45, "prompt-band"), (66, "select"), (74, "price"), (74, "submit"), (74, "wait"), (74, "save")].
    Returns {"helpers": [...], "charging_helpers": [...], "commands_called": [...],
             "billing_commands_called": [...], "forbidden_commands_called": [...]}.
    """
    rows = []
    for skill, relative, role in TRACE_HELPERS:
        row = {"skill": skill, "helper": relative, "role": role, "installed": False,
               "reaches_create_task": False, "submitting_commands": [],
               "commands_called": sorted({str(c) for s, c in called if s == skill and c})}
        try:
            with open(skill_script(host, skill, relative), encoding="utf-8") as fh:
                text = fh.read()
        except (SkillError, OSError):
            rows.append(row)
            continue
        row["installed"] = True
        row["reaches_create_task"] = bool(_CREATE_TASK.search(text))
        if row["reaches_create_task"]:
            row["submitting_commands"] = _submitting_commands(text)
        rows.append(row)
    commands = sorted({str(c) for s, c in called if s == SKILL74 and c})
    return {
        "helpers": rows,
        "charging_helpers": [r["helper"] for r in rows if r["reaches_create_task"]],
        "commands_called": commands,
        "billing_commands_called": [c for c in commands if c == ONE_CHARGE_COMMAND],
        "forbidden_commands_called": [c for c in commands if c in FORBIDDEN_COMMANDS],
    }

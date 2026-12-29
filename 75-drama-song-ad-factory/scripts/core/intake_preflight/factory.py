#!/usr/bin/env python3
"""factory.py: one CLI entrypoint, subcommands intake/preflight/next.

Envelope (directive 24.4/line 2215): schema_version, tool_version, command,
run_id, outcome, reason_code, next_action, evidence, data, state_version.
Exit codes: ok 0, waiting 2, parked 3, rejected 4, error 1. stdlib only.

`next` (manual 02 B1) reads the run's control/state.sqlite3 through
state_store.py and answers one question: which stage is next and what exact
command runs it. It prints the same envelope as intake/preflight (any of ok,
waiting, rejected, error; exit code per the EXIT map).

Stage IDs come from batch_mode.batch.STAGES verbatim (never a second list).
Command lines come from the ONE source, scripts/core/intake_preflight/
stage_commands.json (S75-010); references/stage-runbook.md is a human copy and
test_stage_commands_s75_010.py fails when the two disagree. Lane counts come
from scripts/core/lane_size.py
when that module is importable; otherwise the Part D fallback defaults below
are used (agents >= 1, kie_inflight <= 8, one machine-sized ffmpeg pool).

No automatic runner: the agent loops next -> run the command -> register ->
next (manual B1 step 5).

SCRIPT APPROVAL (the card question labelled SCRIPT APPROVAL -- never a position
number, which drifts when the card grows): when `next` would hand out the `music`
stage
and the client answered Yes, it first runs script_approval.stage.run_stage: sends
the script through the client-delivery path (`openclaw message send` to --target,
or, with no --target, the messages come back in data.messages for the chat),
records the run as waiting and answers outcome "waiting" (exit 2) with no music
command. `script-reply --run-dir D --reply TEXT --reply-source client
--answer-source-ref REF --presentation-ask-id ASK --run-id RUN` carries the actual
new client answer for a modern run. ASK and RUN are exposed in approval_context;
the caller must supply them from the reply's presentation, never from a default.
Approval -> `next` hands out music; an edit is re-checked and re-sent.
"""
import argparse
import contextlib
import fcntl
import hashlib
import importlib
import json
import math
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import time
import uuid
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

try:
    from . import EXIT, SCHEMA_VERSION, TOOL_VERSION
    from . import intake as _intake
    from . import preflight as _preflight
except ImportError:  # direct script run: python3 factory.py ...
    import intake as _intake  # type: ignore
    import preflight as _preflight  # type: ignore
    _eval = _intake.evaluate
    _check = _preflight.check
    SCHEMA_VERSION = "blackceo.intake-preflight/envelope/v1"
    TOOL_VERSION = "0.2.0"
    EXIT = {"ok": 0, "waiting": 2, "parked": 3, "rejected": 4, "error": 1}
else:
    _eval = _intake.evaluate
    _check = _preflight.check

try:  # W2-A-U1's module, when the box has it; else Part D fallback below.
    from .. import lane_size as _lane_size
except Exception:  # noqa: BLE001 - package-or-module missing: try sibling
    try:
        _core = Path(__file__).resolve().parent.parent
        if str(_core) not in sys.path:
            sys.path.insert(0, str(_core))
        import lane_size as _lane_size_mod  # type: ignore
        _lane_size = _lane_size_mod
    except Exception:  # noqa: BLE001 - module missing: fallback stays
        _lane_size = None

#: S75-041: one meaning per exit code, by tool. The tools never agreed on a
#: single numbering (2 is "waiting" here but "waiting" is 3 for the ledger and
#: the lip-sync modules), so a raw number is never passed upward as-is: every
#: child code is named by the tool that produced it.
_CHILD_EXIT_PREFLIGHT = {0: "ok", 1: "error", 2: "waiting",
                         3: "parked", 4: "rejected"}
#: spend_ledger.py and qc_gate.py share this one (no 2; waiting is 3).
_CHILD_EXIT_LEDGER = {0: "ok", 1: "error", 3: "waiting",
                      4: "parked", 5: "rejected"}
#: video_router.py and narrator_rule.py use this (no 2; waiting is 3).
_CHILD_EXIT_LIPSYNC = dict(_CHILD_EXIT_LEDGER)

CHILD_EXIT_CODES = {
    "factory.py": _CHILD_EXIT_PREFLIGHT,
    "spend_ledger.py": _CHILD_EXIT_LEDGER,
    "qc_gate.py": _CHILD_EXIT_LEDGER,
    "run_watch.py": {0: "ok", 10: "stop"},
    "prompt-budget": {0: "ok", 3: "waiting", 4: "parked", 5: "rejected"},
    "video_router.py": _CHILD_EXIT_LIPSYNC,
    "narrator_rule.py": _CHILD_EXIT_LIPSYNC,
    #: ceiling_cli.py declares no EXIT map and uses its own numbering: its
    #: docstring and main() answer only 0 (ceiling not reached), 1 (history
    #: unreadable) and 4 (the ceiling says STOP). 4 is a stop, never "parked".
    "ceiling_cli.py": {0: "ok", 1: "error", 4: "stop"},
    "delivery_checklist.py": {0: "ok", 1: "error", 5: "rejected"},
}


def child_exit(tool, code):
    """S75-041: the outcome a child tool's raw exit code means, by tool name.

    ``tool`` is a name or a path (only its basename is used). A tool or code
    the table does not know answers ``"error"`` -- never the raw number, so a
    caller can never read one tool's ``2`` as another tool's meaning.
    """
    table = CHILD_EXIT_CODES.get(Path(str(tool or "")).name)
    if not table:
        return "error"
    try:
        code = int(code)
    except (TypeError, ValueError):
        return "error"
    return table.get(code, "error")


class _ExitOneParser(argparse.ArgumentParser):
    """S75-041: a mistyped command is an ERROR (exit 1), never 2 (waiting)."""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(EXIT["error"], "%s: error: %s\n\n%s\n" % (
            self.prog, message, client_message("bad-request")["text"]))


#: Part D fallback when lane_size.py is not importable (W2-A-U1 not landed).
#: Same constants a live lane_size exposes; agents floor 1, never 0.
PART_D_DEFAULTS = {"agents": 1, "kie_inflight": 8, "ffmpeg_jobs": 1,
                   "ffmpeg_threads": 1, "source": "part_d_defaults"}


def _loud(kind, code, detail):
    """Named, visible failure/warning that reaches the receipt (loud_failure.py)."""
    import os as _os, sys as _sys
    d = _os.path.dirname(_os.path.abspath(__file__))
    while d != _os.path.dirname(d) and not _os.path.exists(_os.path.join(d, "loud_failure.py")):
        d = _os.path.dirname(d)
    if d not in _sys.path:
        _sys.path.insert(0, d)
    import loud_failure
    getattr(loud_failure, kind)(code, detail)


def envelope(command, run_id, outcome, reason_code, next_action,
             data=None, evidence=None, state_version=None):
    env = {"schema_version": SCHEMA_VERSION.replace(
                "intake-preflight", "intake-preflight", 1),
            "tool_version": TOOL_VERSION, "command": command,
            "run_id": run_id, "outcome": outcome, "reason_code": reason_code,
            "next_action": next_action, "evidence": evidence or [],
            "data": data or {},
            "state_version": state_version
            or {"expected": None, "current": run_id}}
    if outcome != "ok":
        env["client_explanation"] = _client_explanation(reason_code, env, data)
        env["client_message"] = client_message(reason_code,
                                               (data or {}).get("explain_facts"))
    return env


# ── U24a: client errors in three plain parts (references/client-messages.json) ─
CLIENT_MESSAGES_FILE = (Path(__file__).resolve().parents[3] / "references"
                        / "client-messages.json")
CLIENT_MESSAGE_PARTS = ("what_went_wrong", "what_to_do", "getting_back_on_track")
CLIENT_MESSAGE_LABELS = {"what_went_wrong": "What went wrong",
                         "what_to_do": "What to do",
                         "getting_back_on_track": "Getting back on track"}
CLIENT_PLACES = ("mini_app", "telegram", "question_box", "command_center", "factory")
_SAFE_MESSAGE = {
    "what_went_wrong": "Something went wrong that we have not seen before.",
    "what_to_do": "You do not need to do anything.",
    "getting_back_on_track": ("Your work is saved and we are trying another way. "
                              "If it is still stuck in 15 minutes, we will tell you what we need."),
}


def client_messages_doc(path=None):
    """The ONE client message list; {} when the file is absent or unreadable."""
    try:
        with open(path or CLIENT_MESSAGES_FILE, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) and isinstance(doc.get("messages"), dict) else {}


def _fill_client_text(text, facts):
    out = str(text)
    for name, value in (facts or {}).items():
        out = out.replace("{%s}" % name, str(value))
    return out


def client_message(code, facts=None, settings=None, doc=None):
    """R-ERR-1 / R-ERR-3: three plain parts for any code, or the safe message.

    The code name never appears in the words the client reads; it stays beside
    them in the envelope, the ledger and the operator report. ``settings`` may
    be a dict or a settings-file path; ``kie_key_owner`` picks the credits
    wording (client by default, or operator). An unknown code gets the safe
    message, never a blank or a code."""
    doc = client_messages_doc() if doc is None else doc
    if isinstance(settings, (str, Path)):
        settings = _read_json(settings, None) or {}
    settings = settings if isinstance(settings, dict) else {}
    default_owner = (((doc.get("settings") or {}).get("kie_key_owner") or {})
                     .get("default") or "client")
    owner = settings.get("kie_key_owner")
    if owner not in ("client", "operator"):
        owner = default_owner
    entry = (doc.get("messages") or {}).get(str(code))
    if isinstance(entry, dict) and isinstance(entry.get("variants"), dict):
        entry = entry["variants"].get(owner)
    used_safe = not (isinstance(entry, dict) and all(
        isinstance(entry.get(k), str) and entry[k].strip() for k in CLIENT_MESSAGE_PARTS))
    if used_safe:
        entry = _SAFE_MESSAGE
    parts = {k: _fill_client_text(entry[k], facts) for k in CLIENT_MESSAGE_PARTS}
    text = "\n\n".join("%s: %s" % (CLIENT_MESSAGE_LABELS[k], parts[k])
                       for k in CLIENT_MESSAGE_PARTS)
    out = {k: parts[k] for k in CLIENT_MESSAGE_PARTS}
    out.update(text=text, used_safe_message=used_safe)
    return out


def client_message_for_place(place, code, facts=None, settings=None):
    """R-ERR-4: the same three plain parts in every place a client reads them."""
    if place not in CLIENT_PLACES:
        raise ValueError("unknown client message place: %r" % (place,))
    return client_message(code, facts=facts, settings=settings)


def _card_label(name):
    """One card label from the message list's own labels, never typed here."""
    return str((client_messages_doc().get("labels") or {}).get(name) or "")


def _client_explanation(code, env, data=None):
    """Owner order 2026-11-20: a stop the client sees always carries four
    plain parts (loud_failure.explain_stop). Read-only; never changes the stop."""
    d = os.path.dirname(os.path.abspath(__file__))
    while d != os.path.dirname(d) and not os.path.exists(os.path.join(d, "loud_failure.py")):
        d = os.path.dirname(d)
    if d not in sys.path:
        sys.path.insert(0, d)
    import loud_failure
    facts = dict((data or {}).get("explain_facts") or {})
    return loud_failure.explain_stop(code, facts, {
        "reason_code": code, "detail": env.get("detail", ""),
        "next_action": env.get("next_action", "")})


def _ro_connect(db, timeout=5):
    """Read-only connection that survives a WAL db whose -wal/-shm are gone.

    The state store and the spend ledger are both WAL mode. With the sidecars
    absent, opening the file ``mode=ro`` raises "unable to open database file"
    and every caller reported the run as unreadable -- a healthy run looked
    dead until a writer happened to recreate them. Retry on a private temp
    copy; the run's own file is never written.
    """
    import atexit
    import shutil
    import tempfile

    path = os.path.abspath(str(db))
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True,
                              timeout=timeout)
        # connect() is lazy: a WAL db with missing sidecars only fails when a
        # statement touches the file. Force the real open here.
        con.execute("PRAGMA schema_version").fetchone()
        return con
    except sqlite3.Error:
        try:
            con.close()                       # noqa: F821  (may be unbound)
        except Exception:                     # noqa: BLE001
            pass
    tmp = tempfile.mkdtemp(prefix="factory-ro-")
    atexit.register(shutil.rmtree, tmp, True)
    base = os.path.basename(path)
    for name in (base, base + "-wal", base + "-shm"):
        src = os.path.join(os.path.dirname(path), name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(tmp, name))
    con = sqlite3.connect(os.path.join(tmp, base), timeout=timeout)
    con.execute("PRAGMA query_only=ON")
    return con


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def limit_from(doc):
    """Dollars (str) from a brief or intake summary/envelope, or None. Minor units,
    USD only (or no currency named); anything else is left for the client to type."""
    if not isinstance(doc, dict):
        return None
    doc = ((doc.get("data") or {}).get("summary") or doc.get("summary") or doc)
    ceil = doc.get("generation_ceiling") or {}
    minor = doc.get("budget_minor", doc.get("budget_amount_minor", ceil.get("amount_minor")))
    cur = str(doc.get("budget_currency") or doc.get("currency") or ceil.get("currency") or "usd").lower()
    if not isinstance(minor, int) or isinstance(minor, bool) or minor <= 0 or cur != "usd":
        return None
    return "%d.%02d" % divmod(minor, 100)


def cmd_intake(a):
    brief = _load(a.brief_file) if a.brief_file else json.loads(a.brief or "{}")
    settings = _load(a.settings_file) if a.settings_file else {}
    resume = _load(a.resume_file) if a.resume_file else None
    run_id = a.run_id or uuid.uuid4().hex[:12]
    try:
        r = _eval(brief, settings, resume, run_id)
    except Exception as e:
        return envelope("intake", run_id, "error", "intake-failed", str(e)[:200])
    return envelope("intake", run_id, r["outcome"], r["reason_code"], r["next_action"],
                    data={k: r.get(k) for k in ("questions", "question_message", "summary",
                                                "digest", "provenance", "auth_status",
                                                "approval_invalidated", "changes",
                                                "untrusted_fields", "next_stage", "mode", "notices",
                                                "warnings")},
                    state_version={"expected": (resume or {}).get("digest") if resume else None,
                                   "current": r.get("digest")})


def cmd_preflight(a):
    run_id = a.run_id or uuid.uuid4().hex[:12]
    payload = {"tools": a.require_tool or [], "modules": a.require_module or [],
               "storage_dir": a.storage_dir, "min_free_bytes": a.min_free_bytes,
               "approved_root": a.root, "references": a.ref or [],
               "profile": a.profile, "allowed_profiles": json.loads(a.allowed_profiles or "[]") or None,
               "schema_version": a.schema_version,
               "allowed_schemas": json.loads(a.allowed_schemas or "[]") or None,
               "credentials": a.credential or [], "auth": _load(a.auth_file) if a.auth_file else None,
               "summary_digest": a.summary_digest,
               "run_state": _load(a.run_state_file) if a.run_state_file else None,
               "card_receipt": _load(a.card_receipt_file) if a.card_receipt_file else None,
               "run_dir": getattr(a, "run_dir", None), "run_id": a.run_id,
               "stage": getattr(a, "stage", None), "mode": getattr(a, "mode", "production")}
    try:
        r = _check(payload)
    except Exception as e:
        return envelope("preflight", run_id, "error", "preflight-failed", str(e)[:200])
    admission = (r.get("checks") or {}).get("production_process") or {}
    run_id = admission.get("run_id") or run_id
    return envelope("preflight", run_id, r["outcome"], r["reason_code"], r["next_action"],
                    data={k: r.get(k) for k in ("checks", "missing", "outside", "mode", "generating",
                                                "readiness", "production_admitted", "repair_plan")},
                    state_version={"expected": a.summary_digest, "current": run_id})


def _admit_stage(run_dir, stage, run_id=None, got=None):
    """C01: governed authority AND the required production order. Both paths --
    ``next`` and the continuation controller -- admit through this one call, so
    a run can never reach a later stage with an earlier required stage missing
    and the two paths can never disagree about it.

    Ordering option B: governed authority is still consulted first. The shadow
    is narrowed only for the exact overlap -- governed refuses because a
    COMPLETE predecessor has no current evidence -- where the order gate names
    the same contradiction. In that one case VIOLATION wins; every other
    governed refusal keeps its precedence."""
    result = _production_admission(run_dir, stage, run_id=run_id)
    ok, code, detail, missing = production_order_gate(run_dir, stage, got=got)
    if not result.get("ok"):
        if (result.get("reason_code") ==
                "PRODUCTION_PREDECESSOR_EVIDENCE_MISSING"
                and not ok and code == "PRODUCTION_ORDER_VIOLATION"):
            return {"ok": False, "reason_code": code, "detail": detail,
                    "next_action": "Produce the named predecessor artifacts first: %s."
                                   % (", ".join(missing) or detail),
                    "run_dir": str(run_dir), "run_id": run_id, "stage": stage,
                    "missing_artifacts": list(missing),
                    "governed_admission": result}
        return result
    if ok:
        return result
    return {"ok": False, "reason_code": code, "detail": detail,
            "next_action": "Produce the named predecessor artifacts first: %s."
                           % (", ".join(missing) or detail),
            "run_dir": str(run_dir), "run_id": run_id, "stage": stage,
            "missing_artifacts": list(missing),
            "governed_admission": result}


def _production_admission(run_dir, stage=None, run_id=None):
    """Read governed authority; operator JSON and dependency checks cannot grant it."""
    try:
        import production_process
        result = (production_process.admit_production(run_dir, stage, run_id=run_id)
                  if stage else production_process.inspect_intake(run_dir, run_id=run_id))
        if not isinstance(result, dict) or type(result.get("ok")) is not bool:
            raise ValueError("production admission returned no typed decision")
        return result
    except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return {"ok": False, "reason_code": "PRODUCTION_PROCESS_UNAVAILABLE",
                "detail": str(exc), "next_action": "Restore the governed production-process helper.",
                "run_dir": str(run_dir), "run_id": run_id, "stage": stage}


def _production_refusal(command, run_dir, admission):
    return envelope(command, admission.get("run_id") or Path(run_dir).name or "run",
                    "waiting", admission.get("reason_code") or "PRODUCTION_PROCESS_UNVERIFIED",
                    admission.get("detail") or admission.get("next_action") or "Resume the governed production stage.",
                    data={"stage": None, "command": None, "production_admitted": False,
                          "blocked_stage": admission.get("stage"), "production_process": admission})


# ── B1: the "what next" command ──────────────────────────────────────────────

#: Stage order, read from batch_mode/batch.py (never a second copy).
def _stages():
    try:
        from .batch_mode import batch as batch_mod   # package import
    except ImportError:
        core = None
        try:
            core = Path2 = __import__("pathlib").Path(__file__).resolve().parent.parent
            if str(core) not in sys.path:
                sys.path.insert(0, str(core))
            from batch_mode import batch as batch_mod  # type: ignore  # noqa: PLC0415
        except Exception:                              # noqa: BLE001
            return None
    return tuple(sid for sid, _title in batch_mod.STAGES)


#: S75-010: the ONE source for stage commands. The Markdown runbook is a human
#: copy; test_stage_commands_s75_010.py fails when the two disagree.
_STAGE_COMMANDS_FILE = Path(__file__).resolve().parent / "stage_commands.json"


def _stage_commands():
    """{stage_id: {"argv": [...], "produces": str, "placeholders": [...]}}.

    One object per stage id, read from ``stage_commands.json`` beside this
    file -- never from the Markdown table (S75-010). An unreadable or malformed
    file returns ``{}`` so the caller can refuse by name rather than guess.
    """
    try:
        doc = json.loads(_STAGE_COMMANDS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict):
        return {}
    return {sid: row for sid, row in doc.items() if isinstance(row, dict)}


def _stage_command(stage):
    """The published command string for one stage, ``shlex.join`` of its argv.

    Every consumer (the ``next`` row, the published descriptor and the registry
    built from it) reads this same string, so the three copies cannot drift.
    """
    row = _stage_commands().get(stage) or {}
    argv = [str(x) for x in (row.get("argv") or [])]
    return shlex.join(argv) if argv else ""


def _runbook_rows():
    """{stage_id: {"command":…, "produces":…, "argv": […]}} from the ONE source.

    ``stage_commands.json`` replaces the Markdown table that used to be parsed
    at run time (S75-010). The returned shape is unchanged, plus the raw
    ``argv``; ``references/stage-runbook.md`` stays as the human copy.
    """
    rows = {}
    for sid, row in _stage_commands().items():
        argv = [str(x) for x in (row.get("argv") or [])]
        if not argv:
            continue
        rows[sid] = {"command": shlex.join(argv),
                     "produces": str(row.get("produces") or ""),
                     "argv": argv}
    return rows, str(_STAGE_COMMANDS_FILE)


#: The runtime and provider names ``lane_size.size`` sizes with (lane_size.py:
#: runtime "openclaw"|"claude-code"; provider "ollama-cloud", "openrouter",
#: "deepseek-direct", or any other id, which sizes machine-only). A run's
#: ``model-bindings.json`` names them in ai_models terms; these maps translate.
_LANE_SIZE_RUNTIMES = {"claude-nine": "claude-code", "claude-code": "claude-code",
                       "openclaw": "openclaw"}
_LANE_SIZE_ROUTES = {"ollama": "ollama-cloud", "openrouter": "openrouter",
                     "deepseek-direct": "deepseek-direct", "router-alias": "router-alias",
                     "anthropic": "anthropic"}


def _lane_size_binding(run_dir):
    """Translate the run's own model bindings into lane_size's names.

    ``(runtime, route, status)``: "bound" when both names translate, "none"
    when the run has no valid builder binding, "unknown" when the binding
    names a runtime or route that neither side lists (S75-024).
    """
    if run_dir is None:
        return None, None, "none"
    try:
        from choice_card.intake_card import ai_models as models
        doc = models.load_bindings(run_dir)
    except Exception:  # noqa: BLE001 - no bindings module on this box: Part D
        return None, None, "none"
    if not isinstance(doc, dict) or doc.get("schema") != models.STORE_SCHEMA:
        return None, None, "none"
    row = (doc.get("bindings") or {}).get(models.ROLE_BUILD)
    if not isinstance(row, dict):
        return None, None, "none"
    raw_runtime = doc.get("runtime") or ((row.get("dispatch") or {}).get("runtime")) or ""
    runtime = _LANE_SIZE_RUNTIMES.get(str(raw_runtime).strip().lower())
    route = _LANE_SIZE_ROUTES.get(str(row.get("route") or "").strip().lower())
    if runtime is None or route is None:
        return runtime, route, "unknown"
    return runtime, route, "bound"


def lane_size_payload(run_dir=None):
    """One sizing payload, from the run's own model choice where it can be read.

    S75-024: the sizing follows the runtime and builder route the run's
    ``model-bindings.json`` names. No bindings, no lane_size module, or a pair
    lane_size does not size with -> the Part D defaults, and ``source`` says
    which one ran and why.
    """
    runtime, route, status = _lane_size_binding(run_dir)
    if _lane_size is not None and status == "bound":
        try:
            line = _lane_size.size(runtime, route)
            return {"agents": line["agents"],
                    "kie_inflight": line["kie_inflight"],
                    "ffmpeg_jobs": line["ffmpeg_jobs"],
                    "ffmpeg_threads": line["ffmpeg_threads"],
                    "source": "lane_size.module (%s/%s)" % (runtime, route)}
        except Exception as exc:  # noqa: BLE001 - broken module: fall through
            _loud("warn", "LANE_SIZE_BROKEN",
                  "using Part D default lane sizes: %r" % (exc,))
    if status == "unknown":
        _loud("warn", "LANE_SIZE_UNKNOWN_PAIR",
              "model bindings name runtime %r and route %r; lane_size sizes "
              "claude-code/openclaw only, so Part D defaults apply"
              % (runtime, route))
    out = dict(PART_D_DEFAULTS)
    if status == "none":
        out["source"] = "part_d_defaults (no model bindings on this run)"
    elif status == "unknown":
        out["source"] = "part_d_defaults (unknown model binding pair)"
    else:
        out["source"] = "part_d_defaults"
    return out


def _approval_runner():
    core = str(Path(__file__).resolve().parent.parent)
    if core not in sys.path:
        sys.path.insert(0, core)
    try:
        from storyboard_director import approval_runner  # noqa: PLC0415
        return approval_runner
    except ImportError:
        return None


# ── STUDIO (SPEC §6): the studio page as an approval channel ─────────────────
#
# A run that came from the studio page carries `control/studio-order.json`
# ({order_id, client_id, title, base_url} — no key; the key comes from the
# bridge's own lookup). Two seams only, both through shared-bridge/
# approvals_bridge.py (W1-box-bridge-U2): PUBLISH an approval item to the page,
# READ the client's answer back. The approval rules themselves (first answer
# wins, same version = same item) live in the service; nothing here re-derives
# them.

def _bridge_dir():
    return Path(__file__).resolve().parents[3] / "shared-bridge"


def _studio_order(run_dir):
    """The studio order this run came from, or None (a chat/manual run)."""
    try:
        d = json.loads((Path(run_dir) / "control" / "studio-order.json")
                       .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("order_id") else None


def _approvals_bridge():
    """shared-bridge/approvals_bridge.py when the box has it; else None (fail closed)."""
    br = str(_bridge_dir())
    if br not in sys.path:
        sys.path.insert(0, br)
    try:
        import approvals_bridge   # noqa: PLC0415
        return approvals_bridge
    except ImportError:
        return None


def _studio_key():
    """The presented key, via the bridge's own lookup. Never printed."""
    br = str(_bridge_dir())
    if br not in sys.path:
        sys.path.insert(0, br)
    try:
        import studio_bridge      # noqa: PLC0415
        return studio_bridge.load_key()
    except ImportError:
        import os
        return os.environ.get("DS_KEY") or ""


def _studio_versions(run_dir):
    """{stage: current approval version} — the version key the service scopes
    items by (same version = same item, first answer wins)."""
    try:
        return json.loads((Path(run_dir) / "control" / "studio-versions.json")
                          .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _studio_bump_version(run_dir, stage):
    """One more approval round for this stage; returns the new version."""
    v = _studio_versions(run_dir)
    v[stage] = int(v.get(stage) or 0) + 1
    p = Path(run_dir) / "control" / "studio-versions.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(v, indent=2, sort_keys=True), encoding="utf-8")
    return v[stage]


# The approvals service stores choices as {n: whole number, label: string}.
def _studio_song_choices(st):
    """S75-037: the choices the studio page shows for the song stage -- one per
    OFFERED number, built from the numbers the run really offered, never from a
    fixed list (a failed take is presented for listening, never offered)."""
    offered = (st or {}).get("offered") if isinstance(st, dict) else None
    if not isinstance(offered, dict) or not offered:
        return ()
    rows = []
    try:
        numbers = sorted(offered, key=lambda k: int(k))
    except (TypeError, ValueError):
        return ()
    for n in numbers:
        entry = offered.get(n) if isinstance(offered.get(n), dict) else {}
        rows.append({"n": int(n), "label": str(entry.get("label") or n)})
    return tuple(rows)


STUDIO_CHOICES = {"storyboard": ({"n": 1, "label": "GO"},),
                  # built per run from the offered numbers (never a fixed list)
                  "song": _studio_song_choices}


def _studio_item_digest(ab, item):
    """The presentation digest of one published item (S75-036): the bridge's
    own digest when it has one, so the value is the SAME bytes its answer_item
    binds, else the same canonical form the bridge uses."""
    fn = getattr(ab, "_item_digest", None)
    if callable(fn):
        return fn(item)
    canonical = {"stage": item.get("stage"), "version": item.get("version"),
                 "text": item.get("text"), "choices": item.get("choices") or []}
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _studio_publish(run_dir, order, stage, text, files, choices=()):
    """One approval item on the studio page (approvals_bridge.publish). Returns
    the item dict, or None when the bridge module is not on this box. S75-036:
    the digest the page confirmed for this version is kept, so a later answer
    can be proved against the presentation it names."""
    ab = _approvals_bridge()
    if ab is None:
        return None
    version = _studio_bump_version(run_dir, stage)
    item = ab.publish(order.get("base_url") or "", _studio_key(),
                      order.get("order_id"), stage, version,
                      text, list(choices), list(files))
    if isinstance(item, dict) and item:
        _studio_record_publish(run_dir, stage, version, _studio_item_digest(ab, item))
    return item


def _studio_publish_record(run_dir):
    """{stage: {version: digest}} this run published, or {} when unreadable."""
    try:
        doc = json.loads((Path(run_dir) / "control" / "studio-publish.json")
                         .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _studio_record_publish(run_dir, stage, version, digest):
    """Remember the presentation digest the page confirmed for this version, so
    an answer that names a different presentation is refused (S75-036)."""
    if not digest:
        return
    path = Path(run_dir) / "control" / "studio-publish.json"
    doc = _studio_publish_record(run_dir)
    entry = doc.get(stage) if isinstance(doc.get(stage), dict) else {}
    entry = dict(entry)
    entry[str(version)] = digest
    doc[stage] = entry
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2, sort_keys=True), encoding="utf-8")


def _studio_published_digest(run_dir, stage, version):
    """The digest this run published for one stage+version, or None."""
    entry = _studio_publish_record(run_dir).get(stage)
    value = (entry or {}).get(str(version)) if isinstance(entry, dict) else None
    return value if isinstance(value, str) else None


def _studio_answer(run_dir, stage):
    """The client's answer for one approval stage, or None — never opens a gate
    on a studio error, a missing bridge, or a never-published stage.

    F11: when the Studio page holds no answer, the CAMPAIGN CARD is read. The
    card and the chat are two places to answer the same question, so a client
    who answered on the card is handed back here and takes the identical reply
    path a chat answer takes. A card answer carries no presentation digest, so
    it can never open the script gate in-process.

    S75-036: returns the bridge's WHOLE verified record (value, who, when,
    version and the presentation digest), never a bare scalar, so an approval
    can be bound to the exact bytes the page showed. A bridge that only offers
    the legacy scalar read yields a record with no digest: it may inform a
    command, but it can never approve the script in-process.
    """
    order = _studio_order(run_dir)
    ab = _approvals_bridge() if order else None
    if not order or ab is None:
        return _card_answer(run_dir, stage)
    version = int(_studio_versions(run_dir).get(stage) or 1)
    try:
        read_item = getattr(ab, "answer_item", None)
        if callable(read_item):
            record = read_item(order.get("base_url") or "", _studio_key(),
                               order.get("order_id"), stage, version)
            if isinstance(record, dict) and record.get("value") is not None:
                return record
            return _card_answer(run_dir, stage)
        value = ab.answer(order.get("base_url") or "", _studio_key(),
                          order.get("order_id"), stage, version)
        if value is None:
            return _card_answer(run_dir, stage)
        return {"stage": stage, "version": version, "value": value, "digest": None}
    except Exception:   # noqa: BLE001 - a studio outage keeps the gate waiting
        return _card_answer(run_dir, stage)


def _card_answer(run_dir, stage):
    """F11: the client's answer left on the campaign card for this stage, or
    None. Best effort in every direction: no Command Center configured, no
    campaign card, a board that cannot answer or a question still open all
    answer None and the gate keeps waiting exactly as it does today."""
    try:
        core = str(Path(__file__).resolve().parent.parent)
        if core not in sys.path:
            sys.path.insert(0, core)
        import approval_send as _AS                       # noqa: PLC0415
        return _AS.card_answer(str(run_dir), stage)
    except Exception:   # noqa: BLE001 - a broken board never opens a gate
        return None


def _clear_card(run_dir, stage, evidence=None):
    """F11: the client answered in chat, so the stage card leaves blocked.

    Called AFTER the chat answer is recorded exactly as it is today; best
    effort, never raises, and never delays the reply path."""
    try:
        core = str(Path(__file__).resolve().parent.parent)
        if core not in sys.path:
            sys.path.insert(0, core)
        import approval_send as _AS                       # noqa: PLC0415
        return _AS.clear_card(str(run_dir), stage, evidence=evidence)
    except Exception:   # noqa: BLE001 - a board that is down changes nothing
        return "skipped"


#: S75-072: the page sends every storyboard note in ONE answer, one line per
#: shot ("shot 2: text" newline "shot 5: text"). A line of that shape is one
#: shot's note; each one takes the apply path on its own, so a second note is
#: never folded into the first shot's change text.
_STUDIO_SHOT_NOTE = re.compile(r"^shots?\s+[A-Za-z0-9_,.&\s#-]+?\s*[:\-]\s*\S", re.I)


def _studio_shot_notes(value):
    """The non-empty ``shot N: text`` lines of one studio storyboard answer."""
    lines = [ln.strip() for ln in str(value or "").splitlines() if ln.strip()]
    return [ln for ln in lines if _STUDIO_SHOT_NOTE.match(ln)]


#: S75-072: the notes of one answer that a still regeneration interrupted. The
#: runner's redo record holds the change, so they are kept on the run and the
#: next `next` after the still lands applies them -- never dropped.
_STUDIO_NOTES_FILE = ("control", "studio-shot-notes.json")


def _studio_notes_path(run_dir):
    return Path(run_dir).joinpath(*_STUDIO_NOTES_FILE)


def _studio_notes_queue(run_dir):
    """The shot notes still owed to the client (empty when none are)."""
    try:
        doc = json.loads(_studio_notes_path(run_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [str(n) for n in doc] if isinstance(doc, list) else []


def _studio_notes_save(run_dir, notes):
    p = _studio_notes_path(run_dir)
    if not notes:
        try:
            p.unlink()
        except OSError:
            pass
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(list(notes), indent=2), encoding="utf-8")


def _studio_notes_drain(cmd, sid, run_dir, stage):
    """Apply the notes a still regeneration interrupted; None when none owed."""
    if _approval_runner() is None:
        return None
    notes = _studio_notes_queue(run_dir)
    if not notes:
        return None
    return _studio_apply_shot_notes(cmd, sid, run_dir, stage, notes,
                                    "\n".join(notes))


def _studio_apply_shot_notes(cmd, sid, run_dir, stage, notes, answer):
    """S75-072: one studio answer carrying notes for several shots.

    Applying the whole answer as ONE reply let the runner read only the first
    shot and fold every later line into that shot's change. Each note takes the
    EXISTING apply path (``storyboard --reply <line>``) once, in the order the
    client wrote them, so every named shot gets its own revision record.

    The first note whose still has to be made again stops the pass: the
    runner's redo record already holds that change, and it and every note after
    it stay on the run (``control/studio-shot-notes.json``) so the next `next`
    after the still is on disk applies them. A note is never folded into
    another shot and never silently dropped.
    """
    applied, shot_ids, rest = [], [], list(notes)
    while rest:
        note = rest[0]
        env = cmd_storyboard(argparse.Namespace(run_dir=str(run_dir),
                                                target="", reply=note))
        data = env.get("data") or {}
        action = data.get("action") or env.get("reason_code")
        row = {"note": note, "action": action,
               "shot_ids": data.get("shot_ids") or (
                   [data["shot_id"]] if data.get("shot_id") else []),
               "reason_code": env.get("reason_code"),
               "pictures": data.get("pictures")}
        applied.append(row)
        shot_ids.extend(s for s in row["shot_ids"] if s not in shot_ids)
        rest.pop(0)
        if action in ("revised", "approved"):
            continue
        if action == "regenerate_still":     # transient: the still is not there yet
            _studio_notes_save(run_dir, [note] + rest)
            return envelope(
                cmd, sid, "waiting", "regenerate_still",
                "The client's storyboard answer names several shots. Shot %s "
                "needs its %s picture made again before that change is recorded; "
                "%d note(s) stay queued and apply on the next `next` once the "
                "picture is on disk."
                % (", ".join(row["shot_ids"]) or "?",
                   data.get("picture") or "start", len(rest) + 1),
                data={"stage": stage, "approval": "storyboard",
                      "answer": answer, "notes": [note] + rest,
                      "applied": applied, "shot_ids": shot_ids,
                      "picture": data.get("picture"),
                      "pictures": data.get("pictures"),
                      "command": None})
        # A note that can never apply (unknown shot, unusable text): its row
        # carries the refusal and the remaining notes still get their turn.
    _studio_notes_save(run_dir, [])
    done = [r for r in applied if r["action"] in ("revised", "approved")]
    if len(done) == len(applied):
        return envelope(cmd, sid, "ok", "next-stage",
                        "The client answered the storyboard approval with %d shot "
                        "note(s) on the studio page; each note took the apply path "
                        "on its own shot. Run `next` again." % len(applied),
                        data={"stage": stage, "approval": "storyboard",
                              "answer": answer, "notes": notes,
                              "applied": applied, "shot_ids": shot_ids,
                              "command": None})
    return envelope(cmd, sid, "waiting", "shot-note-not-applied",
                    "%d of %d storyboard note(s) were applied; the refused ones "
                    "are named in the applied rows and no shot was changed for "
                    "them." % (len(done), len(applied)),
                    data={"stage": stage, "approval": "storyboard",
                          "answer": answer, "notes": notes,
                          "applied": applied, "shot_ids": shot_ids,
                          "command": None})


def _script_ask_context(run_dir):
    """The run id and the open presentation ask a studio script answer binds to.

    The ask comes from the run's own approval record (the same ask the chat
    reply must name), never from the page or a default. An unreadable record
    answers {} and the gate refuses for want of context -- fail closed.
    """
    try:
        core = Path(__file__).resolve().parent.parent
        if str(core) not in sys.path:
            sys.path.insert(0, str(core))
        from script_approval import script_approval as _appr  # noqa: PLC0415
        from script_approval import approval_events as _ev    # noqa: PLC0415
        rec = _appr.record_for(str(run_dir))
        if not isinstance(rec, dict):
            return {}
        asks = _ev.open_asks(rec)
        run_id = ((rec.get("run") or {}).get("run_id")
                  or (rec.get("reply_contract") or {}).get("run_id"))
        return {"ask_id": (asks[-1] or {}).get("ask_id") if asks else None,
                "run_id": run_id}
    except (ImportError, OSError, ValueError, TypeError, KeyError):
        return {}


def _studio_source_ref(run_dir, answer):
    """<order>/<stage>/<version>/<presentation digest> -- the distinct studio
    reply reference a script approval is recorded under (S75-036)."""
    order = _studio_order(run_dir) or {}
    return "%s/%s/%s/%s" % (order.get("order_id"), answer.get("stage") or "script",
                            answer.get("version"), answer.get("digest"))


def _studio_script_command(run_dir, value, answer):
    """The script-reply command carrying the provenance the studio answer did.

    Used only as the fallback; a legacy answer with no digest gets the plain
    command, which the gate then refuses for want of provenance."""
    q = shlex.quote
    command = ("python3 scripts/core/intake_preflight/factory.py script-reply "
               "--run-dir %s --reply %s" % (q(str(run_dir)), q(str(value))))
    if not isinstance(answer, dict) or not answer.get("digest"):
        return command
    context = _script_ask_context(run_dir)
    for flag, val in (("--reply-source", "studio"),
                      ("--answer-source-ref", _studio_source_ref(run_dir, answer)),
                      ("--presentation-ask-id", context.get("ask_id")),
                      ("--run-id", context.get("run_id"))):
        if val:
            command += " %s %s" % (flag, q(str(val)))
    return command


def _studio_apply_script(cmd, sid, run_dir, stage, answer):
    """Apply a verified studio script answer in-process (S75-036).

    None means the answer carries no presentation digest, so the caller keeps
    the command form. Otherwise the answer is proved against the digest this
    run published for that version, then handed to the SAME function
    `script-reply` calls. A mismatch leaves the stage waiting: it never opens.
    """
    if not isinstance(answer, dict) or not answer.get("digest"):
        return None
    published = _studio_published_digest(run_dir, "script", answer.get("version"))
    detail = {"stage": stage, "approval": "script", "version": answer.get("version"),
              "presentation_digest": answer.get("digest")}
    if not published:
        return envelope(cmd, sid, "waiting", "studio-presentation-unverified",
                        "The studio answer names a script presentation this run has "
                        "no publish record for; nothing was approved. Present the "
                        "script again, then answer the new version.",
                        data=detail)
    if published != answer.get("digest"):
        return envelope(cmd, sid, "waiting", "studio-presentation-mismatch",
                        "The studio answer names a different presentation than the "
                        "script this run published; it is refused and the script "
                        "stage stays waiting for an answer to the current version.",
                        data=dict(detail, published_digest=published))
    context = _script_ask_context(run_dir)
    # The same attribute names `script-reply --reply-source / --answer-source-ref`
    # produce, so the in-process call and the CLI carry one contract.
    ns = argparse.Namespace(run_dir=str(run_dir), reply=answer.get("value"),
                            reply_source="studio", target="",
                            answer_source_ref=_studio_source_ref(run_dir, answer),
                            presentation_ask_id=context.get("ask_id"),
                            run_id=context.get("run_id"))
    try:
        return cmd_script_reply(ns)
    except Exception:   # noqa: BLE001 - the command form stays the fallback
        return None


def _song_choices_state(run_dir):
    """The run's song-choices record (offered numbers, presented files), or {}
    when it is absent or unreadable -- no record means no numbers to check."""
    try:
        _c = str(Path(__file__).resolve().parent.parent)
        if _c not in sys.path:
            sys.path.insert(0, _c)
        from song_choices import song_choices as _sc   # noqa: PLC0415
        return _sc._state(str(run_dir)) or {}
    except Exception:   # noqa: BLE001 - a broken record never invents an offer
        return {}


def _studio_apply(cmd, sid, run_dir, stage, approval, answer):
    """A studio ANSWER becomes the EXISTING apply path (script-reply in-process
    when it carries verified provenance / song pick / storyboard --reply). No
    new approval logic here."""
    q = shlex.quote
    run = q(str(run_dir))
    value = answer.get("value") if isinstance(answer, dict) else answer
    notes = _studio_shot_notes(value) if approval == "storyboard" else []
    if len(notes) > 1 and _approval_runner() is not None:
        return _studio_apply_shot_notes(cmd, sid, run_dir, stage, notes, value)
    if approval == "script":
        applied = _studio_apply_script(cmd, sid, run_dir, stage, answer)
        if applied is not None:
            return applied
        command = _studio_script_command(run_dir, value, answer)
    elif approval == "song":
        # S75-037: a studio song answer becomes the music command's own reply
        # path, using the SAME choices the page published (the offered numbers).
        numbers = [str(c["n"]) for c in STUDIO_CHOICES["song"](_song_choices_state(run_dir))]
        picked = str(value if value is not None else "").strip()
        if numbers and picked not in numbers:
            return envelope(cmd, sid, "rejected", "studio-song-choice-unknown",
                            "The studio answer %r is not one of the songs offered (%s); "
                            "nothing was picked."
                            % (picked, ", ".join(numbers)),
                            data={"stage": stage, "approval": "song",
                                  "offered": numbers, "answer": value})
        command = ("python3 scripts/core/intake_preflight/factory.py music "
                   "--run-dir %s --reply %s" % (run, q(picked)))
    else:
        command = ("python3 scripts/core/intake_preflight/factory.py storyboard "
                   "--run-dir %s --reply %s" % (run, q(str(value))))
    return envelope(cmd, sid, "ok", "next-stage",
                    "The client answered the %s approval on the studio page; "
                    "run this command, then `next` again." % approval,
                    data={"stage": stage, "command": command,
                          "approval": approval, "answer": value})


def cmd_storyboard(a):
    """storyboard --run-dir D [--target CHAT] [--reply TEXT]: one approval step.

    Delivery, in order (SPEC §6): the studio page when the run came from one
    (approvals_bridge.publish), the client chat when a target exists (both when
    the run has both — first answer wins), and with neither the cards and stills
    come back in data for whoever called."""
    ar = _approval_runner()
    run_dir = str(Path(a.run_dir).expanduser().resolve())
    sid = Path(run_dir).name or "run"
    if ar is None:
        return envelope("storyboard", sid, "error", "approval-runner-missing",
                        "storyboard_director/approval_runner.py not importable.")
    studio = _studio_order(run_dir)
    core = str(Path(__file__).resolve().parent.parent)
    if core not in sys.path:
        sys.path.insert(0, core)
    import approval_send as _AS                               # noqa: PLC0415
    # The client's own chat: the explicit target, the card's recorded target,
    # else the run's origin. A studio page is only ever an EXTRA copy.
    target = a.target or ar.receipt_target(run_dir) or _AS.chat_target(run_dir)
    sent, stills = [], []
    studio_failure = {}

    def send(message, images):
        # M11/A4: every approval that shows pictures goes to the chat WITH the
        # pictures attached; the studio page is a best-effort extra copy. A
        # two-picture shot carries a role in item[2]; the path is item[1] in
        # both the anchor tuple and the older single-picture tuple.
        pictures = [item[1] for item in images]
        if studio:
            try:
                _studio_publish(run_dir, studio, "storyboard", message,
                                pictures,
                                choices=list(STUDIO_CHOICES["storyboard"]))
            except Exception as e:   # S75-037: a studio outage must not silence the chat
                studio_failure["detail"] = str(e)[:300]
        if not target:
            raise _AS.ApprovalSendError(
                _AS.NO_CHAT_TARGET, "no chat is recorded for this run, so the storyboard "
                "was NOT sent. Record the client's chat for this run, then send it again.")
        message = _AS.scrub_paths(message)      # the picture is attached, never a path
        if images:
            _AS.send_approval_request(run_dir, "storyboard", message,
                                      media=pictures, target=target,
                                      runner=_chat_runner)
        else:
            _AS.send_text_part(run_dir, message, target=target, runner=_chat_runner)

    try:
        r = ar.run(run_dir, send, reply=a.reply)
    except Exception as e:   # ApprovalError, missing files, send failure: loud, no video
        return envelope("storyboard", sid, "error", getattr(e, "code", "storyboard-failed"),
                        str(e)[:300])
    out = "ok" if r["action"] in ("approved", "revised") else "waiting"
    data = dict(r)
    if r["action"] in ("approved", "revised"):
        # F11: the client answered in chat, so the stage card leaves blocked.
        data["card_released"] = _clear_card(
            run_dir, "storyboard",
            "the client %s the storyboard in chat" % r["action"])
    if sent:
        data["messages"], data["stills"] = sent, stills
    if studio_failure:
        # S75-037: the chat copy went out; the studio page is the thing that
        # failed, so the stage waits on the chat instead of aborting both.
        data.update(reason="studio-publish-failed",
                    studio_publish={"outcome": "failed",
                                    "detail": studio_failure["detail"]})
        return envelope("storyboard", sid, "waiting", "studio-publish-failed",
                        "The studio page did not take the storyboard (%s); the client "
                        "chat copy was sent and the stage waits for the client's reply."
                        % studio_failure["detail"], data=data)
    return envelope("storyboard", sid, out, r["action"],
                    "Run `next` for the video stage." if r["action"] == "approved"
                    else "Waiting for the client's reply (GO, or 'shot N: change ...').",
                    data=data)


#: The chat transport for approval asks: None = the real `openclaw message send`
#: (channel_send._run_send). Tests inject a capture here; nothing else sets it.
_chat_runner = None


def _deliverer(a, out):
    """The client-delivery sink for the script ask: the ONE approval sender
    (approval_send). The first message carries the script file attached, in the
    client's own channel; later parts of the same text follow as plain parts.
    With no chat recorded for the run the ask is NOT sent and the error says
    so loudly (NO_CHAT_TARGET); it is never silently handed back."""
    target = getattr(a, "target", "") or ""
    run_dir = str(Path(getattr(a, "run_dir", "") or ".").expanduser().resolve())
    first = {"yes": True}

    def deliver(text):
        out.append(text)
        core = Path(__file__).resolve().parent.parent
        if str(core) not in sys.path:
            sys.path.insert(0, str(core))
        import approval_send as _AS                       # noqa: PLC0415
        from script_approval import script_approval as _SA  # noqa: PLC0415
        if not _AS.chat_target(run_dir, target or None):
            # No chat is recorded for this run: nothing can be sent. The text
            # is handed back to the caller, and the envelope says so LOUDLY.
            deliver.no_chat_target = True
            return
        try:
            if first["yes"]:
                first["yes"] = False
                pdf = _SA.approval_file_path(run_dir)
                _AS.send_approval_request(run_dir, "script", text,
                                          media=[pdf] if pdf else [],
                                          target=target or None, runner=_chat_runner)
            else:
                _AS.send_text_part(run_dir, text, target=target or None,
                                   runner=_chat_runner)
        except _AS.ApprovalSendError as exc:
            raise RuntimeError("client delivery failed: %s" % exc)
        except Exception as exc:                          # noqa: BLE001
            raise RuntimeError("client delivery failed: %s" % str(exc)[:200])
    deliver.no_chat_target = False
    return deliver


def _script_reply_context(a):
    """Only the caller can identify an incoming client artifact reply."""
    fields = (("source", "reply_source"), ("source_ref", "answer_source_ref"),
              ("presentation_ask_id", "presentation_ask_id"), ("run_id", "run_id"))
    return {field: getattr(a, flag) for field, flag in fields
            if getattr(a, flag, None) not in (None, "")}


def _autofill_reply_context(run_dir, ctx, reply, approval, events):
    """A11: the client's plain "approve" in their own chat is enough. When the
    caller carries no reply identity and the run has EXACTLY ONE open ask that
    was sent to the client's recorded chat, the source, run and ask are filled
    in from the record. Anything else (zero or several open asks, no recorded
    chat) is left exactly as given so the existing provenance gate decides."""
    ctx = dict(ctx or {})
    if all(ctx.get(k) for k in ("source", "source_ref", "presentation_ask_id", "run_id")):
        return ctx
    try:
        core = str(Path(__file__).resolve().parent.parent)
        if core not in sys.path:
            sys.path.insert(0, core)
        import approval_send as _AS                          # noqa: PLC0415
        rec = approval.record_for(run_dir)
        origin = _AS.origin_id(run_dir)
        if not isinstance(rec, dict) or not rec.get("sent") or not origin:
            return ctx
        asks = events.open_asks(rec)
        if len(asks) != 1:
            return ctx
        run_id = ((rec.get("run") or {}).get("run_id")
                  or (rec.get("reply_contract") or {}).get("run_id"))
        if not run_id:
            return ctx
        ask_id = asks[0].get("ask_id")
        digest = hashlib.sha256(("%s|%s|%s" % (origin, ask_id, str(reply).strip().lower()))
                                .encode("utf-8")).hexdigest()[:20]
        ctx.setdefault("source", "client")
        ctx.setdefault("source_ref", "chat:%s:%s" % (origin, digest))
        ctx.setdefault("presentation_ask_id", ask_id)
        ctx.setdefault("run_id", run_id)
    except Exception:                                        # noqa: BLE001 - never invent identity
        return dict(ctx)
    return ctx


def _script_presentation_context(run_dir, approval, events):
    """Expose saved presentation identity; never fill an incoming reply from it."""
    record = approval.record_for(str(run_dir))
    if not isinstance(record, dict):
        return {"run_id": None, "sent": False, "asks": [], "artifacts": {}}
    return {"run_id": (record.get("run") or {}).get("run_id") or
                       (record.get("reply_contract") or {}).get("run_id"),
            "sent": record.get("sent") is True,
            "asks": events.open_asks(record),
            "artifacts": record.get("artifacts") or {}}


def _script_gate(run_dir, a, reply):
    core = Path(__file__).resolve().parent.parent
    if str(core) not in sys.path:
        sys.path.insert(0, str(core))
    from script_approval import stage as _stage  # noqa: PLC0415
    from script_approval import script_approval as _approval  # noqa: PLC0415
    from script_approval import approval_events as _events  # noqa: PLC0415
    out = []
    publisher = None
    order = _studio_order(str(run_dir))
    if order is not None:
        # ST11A: a studio-configured run publishes the script presentation
        # through the same approvals seam the storyboard step uses, with the
        # same protections (fail closed, no gate opened on outage).
        def publisher(run_d, msgs, _order=order):
            text = "\n\n".join(str(m) for m in msgs)
            try:
                return _studio_publish(str(run_d), _order, "script", text,
                                       [], choices=[{"n": 1,
                                                     "label": "Approve both"}])
            except Exception:  # noqa: BLE001 - outage keeps waiting, no false sent
                return None
    context = _script_reply_context(a) if reply is not None else {}
    if reply is not None:
        context = _autofill_reply_context(str(run_dir), context, reply, _approval, _events)
        try:
            admitted = _approval.reply_provenance(str(run_dir), context=context, reply=reply)
            if not isinstance(admitted, dict) or type(admitted.get("ok")) is not bool:
                raise ValueError("artifact reply admission returned no typed decision")
        except (AttributeError, OSError, ValueError, TypeError, KeyError) as exc:
            admitted = {"ok": False, "reason_code": "ARTIFACT_REPLY_PROVENANCE_UNAVAILABLE",
                        "detail": str(exc)}
        if not admitted["ok"]:
            return {"outcome": "waiting", "reason_code": admitted.get("reason_code"),
                    "detail": admitted.get("detail"), "messages": [], "delivered": [],
                    "approval_context": _script_presentation_context(run_dir, _approval, _events)}
    else:
        # An outgoing presentation may carry the verified Store identity. It
        # supplies no incoming client source or approval evidence.
        admission = _production_admission(run_dir)
        if admission.get("ok") and admission.get("run_id"):
            context["run_id"] = admission["run_id"]
    deliverer = _deliverer(a, out)
    try:
        r = _stage.run_stage(str(run_dir), deliverer, reply=reply,
                             context=context, studio_publish=publisher)
    except Exception as e:  # noqa: BLE001 - delivery failed: stay paused, resume re-sends
        return {"outcome": "error", "problems": [str(e)[:200]], "messages": out}
    if deliverer.no_chat_target:
        r["warning"] = ("NO_CHAT_TARGET: no chat is recorded for this run, so the script was "
                        "NOT sent. Record the client's chat for this run, then send it.")
    r["delivered"] = out
    r["approval_context"] = _script_presentation_context(run_dir, _approval, _events)
    if reply is not None and r.get("outcome") == "ok":
        # F11: the client answered in chat, so the stage card leaves blocked.
        # After the answer is recorded exactly as it is today; best effort.
        r["card_released"] = _clear_card(
            run_dir, "script", "the client approved the script in chat")
    return r


def _sa_envelope(cmd, sid, r):
    oc = r["outcome"]
    if oc == "error":
        return envelope(cmd, sid, "error", "script-delivery-failed",
                        "The script was not delivered; nothing was lost. Run it again.",
                        data=r)
    if oc == "blocked":
        return envelope(cmd, sid, "rejected", "script-checks-failed",
                        "Fix: %s" % "; ".join(r["problems"]), data=r)
    if oc == "waiting":
        if str(r.get("reason_code") or "").startswith("ARTIFACT_REPLY_"):
            return envelope(cmd, sid, "waiting", r["reason_code"],
                            r.get("detail") or "Carry the actual client reply and presentation identity.", data=r)
        return envelope(cmd, sid, "waiting", "SCRIPT_AWAITING_APPROVAL",
                        "The client has the script in their chat. No song until they reply. "
                        "Record their words with script-reply (the chat, run and open ask are "
                        "filled in for you when exactly one ask is open). Their word is final.",
                        data=dict(r, client_explanation={"message": (
                            "I sent you your script and song words. Say approve if you "
                            "like it, or tell me what to change.")}))
    return envelope(cmd, sid, "ok", "script-approved",
                    "Script approved (or not asked for). Run `next` for the music stage.", data=r)

def cmd_script_reply(a):
    run_dir = Path(a.run_dir).expanduser().resolve()
    return _sa_envelope("script-reply", run_dir.name or "run",
                        _script_gate(run_dir, a, reply=a.reply))


def _studio_publish_song(run_dir):
    """S75-037: put the delivered songs on a Studio order's page as stage `song`.

    Published ONCE per run: the client's answer binds the version the page
    showed, so a repeated `next` must not move that version out from under them.
    The text is the SAME client message the chat delivery built, the files are
    the audio files the run presented, and the choices are the offered numbers.
    A run with no studio order, no bridge, or nothing offered publishes nothing;
    a studio outage never blocks the music stage.
    """
    if not _studio_order(run_dir):
        return None
    if _studio_publish_record(run_dir).get("song"):
        return None
    st = _song_choices_state(run_dir)
    choices = list(STUDIO_CHOICES["song"](st))
    if not choices:
        return None
    concerns = st.get("concerns") or {}
    try:
        _c = str(Path(__file__).resolve().parent.parent)
        if _c not in sys.path:
            sys.path.insert(0, _c)
        from song_choices import song_choices as _sc   # noqa: PLC0415
        text = _sc._state_message(st)
    except Exception:   # noqa: BLE001 - no message, no publish; the page keeps waiting
        return None
    files = [str(p) for p in (st.get("presented") or [])]
    try:
        return _studio_publish(run_dir, _studio_order(run_dir), "song", text, files,
                               choices=choices)
    except Exception:   # noqa: BLE001 - a studio outage never blocks the music stage
        return None


def _song_choices_next(run_dir, orchestrated=False):
    """SONG APPROVAL = Yes -> the three-version music runner descriptors.

    Exposes the canonical umbrella command AND the three owned unit
    descriptors, with an EXPLICIT orchestrated-mode selection: exactly ONE of
    them is ``selected`` and goes in ``command``; the other is listed only, so
    the two are never emitted or executed together (an unqualified umbrella in
    every unit prompt would fan out three each and pay for NINE generations).
    ``None`` when this run did not answer Yes."""
    try:
        _c = str(Path(__file__).resolve().parent.parent)
        if _c not in sys.path:
            sys.path.insert(0, _c)
        from song_choices import song_choices as _sc   # noqa: PLC0415
        st = _sc._state(str(run_dir))
    except Exception:  # noqa: BLE001 - a broken gate never silently opens the single row
        return None
    if not st or not st.get("required"):
        return None
    rd = str(run_dir)
    # S75-037: a Studio order sees the three songs on its page, not only in chat.
    _studio_publish_song(run_dir)
    units = _sc.plan_units(rd)["units"]
    base = ("python3 scripts/core/song_choices/song_choices.py generate "
            "--run-dir \"$RUN\" --request \"$RUN/music/req.json\" "
            "--ledger \"$RUN/spend.sqlite3\" --run-id \"$RUN_ID\"")
    umbrella = base
    for u in units:
        u["command"] = base + " --unit-id %s" % u["unit_id"]
        u["selected"] = bool(orchestrated)
    mode = "orchestrated" if orchestrated else "umbrella"
    why = _sc.mode_refusal(rd, "unit:" if orchestrated else "umbrella")
    if why:
        # X07: the run already chose the OTHER mode family (or its record is
        # unreadable): emit no command at all. Read-only; the executor persists.
        return {"mode": mode, "orchestrated": bool(orchestrated),
                "umbrella_command": "", "command": "", "units": units,
                "selected_command": "", "refused": True,
                "reason_code": "MODE_CONFLICT", "note": why}
    return {
        "mode": mode,
        "orchestrated": bool(orchestrated),
        "umbrella_command": umbrella,
        "command": "" if orchestrated else umbrella,
        "units": units,
        "selected_command": ((units[0]["command"] if units else umbrella)
                             if orchestrated else umbrella),
        "provider_slots": _sc.PROVIDER_SLOTS, "reserve": _sc.RESERVE,
        "builder_agent_units": len(units), "media_concurrency": len(units),
        "note": "Choose ONE: umbrella (3 provider jobs in 3 threads, ONE agent "
                "unit) OR orchestrated (3 units, ONE variant each, 1 job per "
                "unit). Never both: that pays for nine generations.",
        "overlap_min_s": _sc.OVERLAP_MIN_S,
    }


# ── Music stage lifecycle: the ONE owner of the music row ───────────────────
#
# `next` only reads the store, and nothing ever claimed or completed the music
# row, so a run that had bought and reconciled every song still read music =
# NOT_STARTED and continuity-bible was never eligible. `music` is the parent
# owner of that row (INSTRUCTIONS step 8: claim, work, register, independent
# QC, guarded transition): start = claim or resume, the two waiting states,
# and complete = song gate + audio on disk + independent qc_gate PASS, then
# QC -> COMPLETE. Variant workers own their take folders, never a second claim
# on music. This command never buys, never regenerates, never invents a pick.

MUSIC = "music"
_MUSIC_TO = {"wait-provider": "WAITING_PROVIDER", "wait-approval": "WAITING_APPROVAL",
             "resume": "RUNNING", "park": "PARKED", "reopen": "READY"}
_MUSIC_ACTIONS = ("start", "complete", "fail") + tuple(_MUSIC_TO)
_AUDIO_EXT = (".mp3", ".wav", ".flac", ".m4a", ".aac")
# ponytail: a client's song pick can take a day; same lease the storyboard
# approval wait uses. Make it a flag when a client needs longer.
_APPROVAL_LEASE_S = 86400


def _mres(outcome, code, detail, row=None):
    res = {"outcome": outcome, "reason_code": code, "detail": detail, "row": row}
    if outcome != "ok":   # the music block never ends on a dead stop
        res["client_explanation"] = _client_explanation(code, {"detail": detail})
    return res


def _music_audio(run_dir):
    """Non-empty audio files in $RUN/music (single-song master or picked-song.mp3)."""
    try:
        return sorted(p.name for p in (Path(run_dir) / "music").iterdir()
                      if p.suffix.lower() in _AUDIO_EXT and p.stat().st_size > 0)
    except OSError:
        return []


def _song_hold(run_dir):
    """The existing song-pick / acceptance / constituent gate; fail closed.
    L2 (WW-21): a recorded, well-formed OPERATOR DECISION does not open the
    WW-21 acceptance hold by ITSELF — the decision is recorded at complete
    time (before the hold), and the hold is still evaluated on the take
    records; only a relabel-shaped MANUAL_RELABEL refusal stays absolute."""
    try:
        sc = _core_mod("song_choices")
        ref = sc.refusal(str(run_dir))
        if ref is not None and ref.get("reason_code") == "ACCEPTANCE_NOT_PROVEN":
            sd = _core_mod("song_dispatch")
            dec = sd.read_operator_decision(str(run_dir))
            if dec is not None:
                dec, rs = sd.decision_applies(str(run_dir), dec=dec)
                if dec is not None and not rs:
                    return None            # recorded decision + honest record; the hold opens
        return ref or sc.constituent_hold(str(run_dir))
    except Exception as exc:  # noqa: BLE001 - a broken gate never opens
        return {"reason_code": "SONG_GATE_BROKEN", "detail": repr(exc)[:200]}


def _recap_hold(run_dir, storyboard_off=False):
    """Gate 4 (v3.0 B7/B8): the ONE final scene/music/cost recap plus the
    operator's production Go, read as a HOLD on the video paid stage.

    ONE implementation (``final_recap.hold``) reads the run's own measured
    sources -- shot list, picked song and its file digest, locked video model,
    duration, spend ledger projection -- and refuses with a typed code naming
    whichever measurement is missing. No flag opens this; the Go approves the
    digest of the recap it was shown, never a different one.

    DEC6 F5: with ``storyboard_off`` (the client asked to just make it) or with
    the client's GO to the pictures on the run, ``final_recap.hold_auto``
    records the production go itself when the projected video cost is inside
    the spending limit on the confirmed card, and answers the ONE line the
    client hears instead of a stop. Over the limit, or with no limit on the
    card, the stop that remains is BUDGET_EXCEEDED."""
    fr = _core_mod("final_recap")
    if fr is None:
        return {"reason_code": "FINAL_RECAP_BROKEN",
                "detail": "final_recap is not on this box",
                "next_action": "install scripts/core/final_recap.py; the video "
                               "stage stays closed without the recap gate."}
    return _recap_read(fr, run_dir, storyboard_off)[0]


def _recap_read(fr, run_dir, storyboard_off=False):
    """(refusal_or_None, one_line_notice_or_None) from the recap gate.

    The notice is set only when the production go was recorded automatically
    (DEC6 F5): the client asked to just make it, or already said GO to the
    pictures, and the cost fits the limit on their card. It is what they hear
    INSTEAD of a stop."""
    hold_fn = getattr(fr, "hold_auto", None)
    if callable(hold_fn):
        return hold_fn(str(run_dir), storyboard_off=bool(storyboard_off))
    return fr.hold(str(run_dir)), None

_PLAIN_MUSIC_WAIT = ("Your song is not finished yet. If you already told me which one "
                     "you like, I am saving your choice now. If not, tell me the "
                     "number of the song you like.")
_PLAIN_SONG_WAIT = {
    "SONG_PICK_MISSING": ("Your songs are in the chat. Tell me the number you like, "
                          "or tell me what to change."),
    "ACCEPTANCE_NOT_PROVEN": ("I could not finish checking one of your songs. You can "
                              "still pick the one you like - your choice is final."),
    "SONG_CONSTITUENT_EVIDENCE_MISSING": ("I could not finish checking one of your songs. "
                                          "You can still pick the one you like - your "
                                          "choice is final."),
}


def _apply_client_keep(run_dir):
    """F01: the client's recorded keep is HONOURED. Returns (kind, info):
    ("applied", n) when the pick was recorded (pick.json carries client_kept),
    ("ask", question) when the client said keep without naming a version while
    several were sent, ("none", None) when there is no keep to apply, or
    ("error", text). Never blocks the music row and never buys anything."""
    sc = _core_mod("song_choices")
    if sc is None:
        return "none", None
    try:
        dec = sc.fork_decision(str(run_dir))
    except Exception as exc:                          # noqa: BLE001
        return "error", repr(exc)[:200]
    if not isinstance(dec, dict) or dec.get("answer") != "keep_one":
        return "none", None
    st = sc._state(str(run_dir)) or {}
    n = ""
    kept_vid = str(dec.get("client_kept") or "")
    if kept_vid:
        inv = {str(v): str(k) for k, v in (st.get("variants") or {}).items()}
        n = inv.get(kept_vid, kept_vid if kept_vid in ("1", "2", "3") else "")
    n = n or sc._named_version(dec.get("reply")) or sc._sole_presented_version(str(run_dir))
    if not n:
        return "ask", sc.WHICH_ONE
    try:
        sc.record_pick(str(run_dir), n, who=dec.get("who"))
    except Exception as exc:                          # noqa: BLE001
        return "error", str(exc)[:200]
    return "applied", n


def music_stage(run_dir, owner, action, run_id=None, reason=None,
                retryable=False, qc=None, lease_s=3600, operator_decision=None):
    """One guarded lifecycle step on the music row. Returns _mres(...).

    Idempotent: COMPLETE answers with the existing row; the live owner calling
    start again heartbeats and resumes (no second claim); another live owner is
    refused; an expired RUNNING lease is reclaimed by state_store.claim. Every
    write is a version-predicated state_store call, so TRANSITIONS is the law.
    qc = {"records": [...], "makers": {...}, "required": [...]} for complete.
    operator_decision = the L2 (WW-21) recorded operator-decision doc for
    complete: NEVER a PASS for a measured gate -- the WW-21 boundary still
    applies and the stage holds at ACCEPTANCE_NOT_PROVEN until every gate is
    proven OR the operator has explicitly accepted the named gates as NOT
    proven (a decision is not a relabel; `_MANUAL_SOURCES` refusals stand).
    """
    core = str(Path(__file__).resolve().parent.parent)
    if core not in sys.path:
        sys.path.insert(0, core)
    import state_store as ss  # noqa: PLC0415
    db = Path(run_dir) / "control" / "state.sqlite3"
    if not db.exists():
        return _mres("error", "state-file-missing", str(db))
    try:
        st = ss.Store(db)
    except ss.StoreError as e:
        return _mres("error", e.code, str(e))
    row = None
    try:
        rid = run_id
        if not rid:
            ids = [r[0] for r in st.con.execute(
                "SELECT DISTINCT run_id FROM stages WHERE stage=?", (MUSIC,))]
            if len(ids) != 1:
                return _mres("error", "music-run-id-ambiguous",
                             "store holds %d music rows %r; pass --run-id" % (len(ids), ids))
            rid = ids[0]
        row = st.get(rid, MUSIC)
        state = row["state"]
        live = bool(row["owner"]) and (row["lease_expires"] or 0) > time.time()
        if state == "COMPLETE" and action in ("start", "complete"):
            return _mres("ok", "music-complete", "music is already COMPLETE; no new work", row)

        if action == "start":
            waiting = ("WAITING_PROVIDER", "WAITING_APPROVAL")
            if state in ("RUNNING", "QC") + waiting and live and row["owner"] == owner:
                row = st.heartbeat(rid, MUSIC, owner, lease_s=lease_s)
                return _mres("ok", "music-resumed",
                             "%s already holds music (%s); lease extended, resume the "
                             "existing work, never resubmit a ledger-known job" % (owner, state), row)
            if state in waiting:
                if live:
                    return _mres("rejected", "NOT_OWNER", "lease held by %s" % row["owner"], row)
                return _mres("rejected", "LEASE_EXPIRED_WAITING",
                             "the %s lease expired: reconcile the spend ledger's acknowledged "
                             "jobs first, then `music --action resume` under the recovering "
                             "worker id; never resubmit a paid job to recover" % state, row)
            if state == "NOT_STARTED":
                row = st.transition(rid, MUSIC, "READY", owner, expected_version=row["version"])
            row = st.claim(rid, MUSIC, owner, lease_s=lease_s, expected_version=row["version"])
            return _mres("ok", "music-claimed", "%s owns music (RUNNING)" % owner, row)

        if action != "complete":
            to = _MUSIC_TO.get(action) or ("FAILED_RETRYABLE" if retryable else "FAILED_BLOCKED")
            if to == "RUNNING":
                # D04: resume into RUNNING is fenced. An EXPIRED RUNNING lease
                # must RECLAIM through the existing claim API (version-CAS
                # fenced), never attempt the illegal RUNNING->RUNNING transition
                # that used to raise ILLEGAL_TRANSITION before claim could take
                # over. A legal edge (WAITING_PROVIDER/WAITING_APPROVAL ->
                # RUNNING) still transitions; a live same-owner RUNNING lease
                # heartbeats. Provider tasks are reconciled by the recovering
                # worker -- never resubmitted to recover a lease.
                if state == "RUNNING":
                    if live and row["owner"] == owner:
                        row = st.heartbeat(rid, MUSIC, owner, lease_s=lease_s)
                    else:
                        try:
                            row = st.claim(rid, MUSIC, owner, lease_s=lease_s,
                                           expected_version=row["version"])
                        except ss.StoreError as e:
                            return _mres("rejected", e.code, str(e), row)
                else:
                    row = st.transition(rid, MUSIC, "RUNNING", owner,
                                        expected_version=row["version"],
                                        reason=reason)
                    if row["owner"] == owner:
                        row = st.heartbeat(rid, MUSIC, owner, lease_s=lease_s)
                return _mres("ok", "music-resumed",
                             "%s resumed the music lease (fenced; an expired "
                             "lease is reclaimed through the claim API and the "
                             "old owner can no longer write); reconcile the "
                             "spend ledger's acknowledged provider tasks first, "
                             "never resubmit a paid job to recover" % owner, row)
            row = st.transition(rid, MUSIC, to, owner, expected_version=row["version"],
                                reason=reason)
            if row["owner"] == owner and to in ("WAITING_PROVIDER", "WAITING_APPROVAL"):
                row = st.heartbeat(rid, MUSIC, owner, lease_s=max(
                    lease_s, _APPROVAL_LEASE_S if to == "WAITING_APPROVAL" else 0))
            out = {"PARKED": "parked", "FAILED_BLOCKED": "rejected"}.get(to, "ok")
            return _mres(out, "music-" + to.lower().replace("_", "-"),
                         "music %s -> %s" % (state, to), row)

        # complete
        if row["owner"] != owner or not live:
            return _mres("rejected", "NOT_OWNER",
                         "complete needs the live music lease (run `music --action start` "
                         "first); row owner %r state %s" % (row["owner"], state), row)
        if state not in ("RUNNING", "WAITING_APPROVAL", "QC"):
            return _mres("rejected", "ILLEGAL_TRANSITION",
                         "complete from %s: reconcile and `--action resume` first" % state, row)

        def block(code, why):
            r = st.transition(rid, MUSIC, "FAILED_BLOCKED", owner,
                              expected_version=row["version"], reason="%s: %s" % (code, why)[:500])
            return _mres("rejected", code, why, r)

        # L2 (WW-21): the operator decision, when supplied, is validated and
        # recorded BEFORE the hold, so `_song_hold` can honour it. It never
        # opens the WW-21 boundary by itself (a measured gate is never
        # re-labelled PASS) and never rewrites a take record; it says the run
        # may advance with the named gates NOT PROVEN -- and a relabel-shaped
        # MANUAL_RELABEL refusal is never decided around.
        if operator_decision is not None:
            sd = _core_mod("song_dispatch")
            try:
                sd.record_operator_decision(str(run_dir), operator_decision,
                                            required=None)
            except Exception as e:  # noqa: BLE001 - a bad decision writes nothing
                why = str(e)
                return block("OPERATOR_DECISION_REJECTED",
                             why[why.find("OPERATOR_DECISION_REJECTED:"):]
                             if "OPERATOR_DECISION_REJECTED:" in why else why[:500])
        hold = _song_hold(run_dir)
        if hold and operator_decision is None and hold.get("reason_code") in (
                "SONG_CONSTITUENT_EVIDENCE_MISSING", "ACCEPTANCE_NOT_PROVEN",
                "SONG_PICK_MISSING"):
            # F01: a recorded "keep" from the client records the pick and the
            # stage goes on. The meters stay as measured; they never overrule.
            _kind, _info = _apply_client_keep(run_dir)
            if _kind == "applied":
                hold = _song_hold(run_dir)
            elif _kind == "ask":
                hold = {"reason_code": "SONG_PICK_MISSING", "detail": _info}
        if hold:
            code, why = hold["reason_code"], hold.get("detail") or hold.get("next_action", "")
            if code == "SONG_GATE_BROKEN":
                return _mres("error", code, why, row)
            # SONG-FAILURE VERDICT BELONGS TO THE CLIENT (order 2026-10-21).
            # When the song judge failed a take this command NEVER regenerates
            # and never loops: the stage waits on the client's ONE answer,
            # recorded in song-choices/fork-decision.json. That answer is
            # authoritative -- redo_all / new_three send the run back to READY
            # for a fresh round the CLIENT asked for; keep_one is recorded but
            # the measured gates below still decide (a decision never writes a
            # PASS for a measured gate).
            if code in ("SONG_CONSTITUENT_EVIDENCE_MISSING",
                        "ACCEPTANCE_NOT_PROVEN") and operator_decision is None:
                sc = _core_mod("song_choices")
                try:
                    dec = sc.fork_decision(str(run_dir))
                except Exception as e:  # noqa: BLE001 - unreadable fork is no answer
                    return _mres("error", "SONG_FORK_UNREADABLE", repr(e)[:200], row)
                if dec is None:
                    if state != "WAITING_APPROVAL":
                        row = st.transition(rid, MUSIC, "WAITING_APPROVAL", owner,
                                            expected_version=row["version"],
                                            reason="song judge failed: client fork")
                    row = st.heartbeat(rid, MUSIC, owner,
                                       lease_s=max(lease_s, _APPROVAL_LEASE_S))
                    return _mres("waiting", "SONG_FAILURE_AWAITING_CLIENT",
                                 "%s (Agent: the client's choice is final. When they approve "
                                 "or pick any song, record it with `song_choices.py pick "
                                 "--reply \"<their words>\"`; a redo they ask for is recorded "
                                 "with `song_choices.py fork --reply \"<their words>\"`.)"
                                 % sc.FAILURE_FORK, row)
                if dec.get("answer") in ("redo_all", "new_three", "redo_one"):
                    # The client ASKED for a fresh round. The row goes back to
                    # RUNNING under the live owner (the one transition
                    # state_store allows from a waiting state) and the worker
                    # may buy the next round -- a client-authorized retry,
                    # never an automatic one.
                    row = st.transition(rid, MUSIC, "RUNNING", owner,
                                        expected_version=row["version"],
                                        reason="client chose %s" % dec.get("answer"))
                    row = st.heartbeat(rid, MUSIC, owner, lease_s=lease_s)
                    return _mres("ok", "music-client-redo",
                                 "client chose %r; run the next round with "
                                 "`music --action start` (same owner)" % dec.get("answer"), row)
                # The client kept a take: that is final. Whatever hold is left
                # is not a measured gate; wait and say what it is, never block.
                code = "SONG_PICK_MISSING"
                why = ("The client kept a song, but recording the pick did not "
                       "finish: %s. Run `song_choices.py pick --reply \"<their "
                       "words>\"` again." % why)
            if code != "SONG_PICK_MISSING":
                return block(code, why)
            if state == "QC":
                row = st.transition(rid, MUSIC, "RUNNING", owner, expected_version=row["version"])
            if row["state"] == "RUNNING":
                row = st.transition(rid, MUSIC, "WAITING_APPROVAL", owner,
                                    expected_version=row["version"])
            row = st.heartbeat(rid, MUSIC, owner, lease_s=max(lease_s, _APPROVAL_LEASE_S))
            return _mres("waiting", code, why, row)
        audio = _music_audio(run_dir)
        if not audio:
            return block("MUSIC_AUDIO_MISSING",
                         "no non-empty audio in %s" % (Path(run_dir) / "music"))
        qc = qc or {}
        qg = _core_mod("qc_gate")
        try:
            res = qg.evaluate(rid, MUSIC, qc.get("records"), qc.get("makers"),
                              qc.get("required"))
        except Exception as e:  # noqa: BLE001 - bad QC input: nothing written
            return _mres("error", getattr(e, "code", "qc-input-invalid"), str(e)[:300], row)
        if state != "QC":
            row = st.transition(rid, MUSIC, "QC", owner, expected_version=row["version"])
        if res["gate"] != "PASS":
            return block("QC_" + res["gate"], res["reason_code"])
        # S75-002: seal this stage before its row can claim COMPLETE. A refused
        # seal leaves the row where it is (QC) so a fixed artifact can retry;
        # nothing is written to the row on a refusal.
        sealed, gate_code, gate_detail = _seal_music_before_complete(run_dir, qc)
        if gate_code:
            return _mres("rejected", gate_code, gate_detail, row)
        if sealed:
            with _complete_guard_for(run_dir):
                row = st.transition(rid, MUSIC, "COMPLETE", owner,
                                    expected_version=row["version"],
                                    reason="qc %s; audio %s"
                                           % (res["reason_code"], ",".join(audio)))
        else:
            row = st.transition(rid, MUSIC, "COMPLETE", owner,
                                expected_version=row["version"],
                                reason="qc %s; audio %s"
                                       % (res["reason_code"], ",".join(audio)))
        return _mres("ok", "music-complete", "music COMPLETE: %s" % ",".join(audio), row)
    except ss.StoreError as e:
        return _mres("rejected", e.code, str(e), row)
    finally:
        st.close()


def _music_song_pick(a, run_dir):
    """S75-037: `music --run-dir D --reply N` is the command form a studio song
    answer becomes. Routes to the SAME pick the song_choices `pick` CLI records
    (never a second pick path); a worded answer to the song-failure fork is
    recorded the same way that CLI records it."""
    sid = run_dir.name or "run"
    try:
        _c = str(Path(__file__).resolve().parent.parent)
        if _c not in sys.path:
            sys.path.insert(0, _c)
        from song_choices import song_choices as _sc   # noqa: PLC0415
        try:
            label = _sc.record_pick(str(run_dir), a.reply)
        except _sc.ChoiceError as ce:
            if str(ce).startswith("ASK: "):
                # approved with no version named while several were sent:
                # ONE short question, nothing recorded
                return envelope("music", sid, "waiting", "SONG_WHICH_VERSION",
                                "Ask the client this one question: %s" % str(ce)[5:],
                                data={"stage": MUSIC, "ask": str(ce)[5:]})
            if _sc.parse_fork_answer(a.reply) is None or \
                    not (_sc._state(str(run_dir)) or {}).get("required"):
                raise
            rec = _sc.record_fork_decision(str(run_dir), a.reply)
            return envelope("music", sid, "ok", "song-fork-recorded",
                            "The client's answer is recorded as %r. Their choice is "
                            "final." % rec["answer"],
                            data={"stage": MUSIC, "fork": rec})
        return envelope("music", sid, "ok", "song-picked",
                        "Picked: %s. Run `next` for the next stage." % label,
                        data={"stage": MUSIC, "pick": label,
                              "card_released": _clear_card(run_dir, "song",
                                                           "the client picked song %s in chat" % label)})
    except Exception as e:   # noqa: BLE001 - a refused pick never becomes a pick
        return envelope("music", sid, "error", "SONG_PICK_REFUSED", str(e)[:300])


def cmd_music(a):
    run_dir = Path(a.run_dir).expanduser().resolve()
    if getattr(a, "reply", None) is not None and not a.action:
        return _music_song_pick(a, run_dir)
    if not a.action:
        return envelope("music", run_dir.name or "run", "error", "MUSIC_ACTION_REQUIRED",
                        "Name the music action (start, resume, complete, ...), or give "
                        "the client's song pick with --reply.")
    if not a.owner:
        return envelope("music", run_dir.name or "run", "error", "MUSIC_OWNER_REQUIRED",
                        "Name the worker id that holds the music lease with --owner.")
    guarded = a.action in ("start", "resume", "complete")
    admission = (_production_admission(run_dir, MUSIC if a.action == "start" else None,
                                        run_id=getattr(a, "run_id", None)) if guarded else
                 {"ok": False, "reason_code": "LIFECYCLE_CONTROL_ONLY", "stage": None,
                  "run_id": getattr(a, "run_id", None), "authority": None})
    if (guarded and not admission["ok"] and a.action == "start"
            and admission.get("reason_code") == "PRODUCTION_STAGE_NOT_RUNNABLE"
            and admission.get("current_state") in ("WAITING_PROVIDER", "WAITING_APPROVAL", "QC", "COMPLETE")):
        # start is an existing-job heartbeat/idempotent read in these states;
        # the lifecycle's owner/lease checks still decide whether it may resume.
        admission = _production_admission(run_dir, run_id=getattr(a, "run_id", None))
    if guarded and not admission["ok"]:
        return _production_refusal("music", run_dir, admission)
    qc = None
    od = None
    if a.action == "complete":
        try:
            qc = {"records": _load(a.records) if a.records else [],
                  "makers": _load(a.makers) if a.makers else {},
                  "required": [c.strip() for c in (a.required or "").split(",") if c.strip()]}
        except (OSError, ValueError) as e:
            return envelope("music", run_dir.name or "run", "error", "qc-input-unreadable", str(e)[:200])
        # L2 (WW-21): the documented operator decision rides `complete`. Missing
        # file = None; unreadable file = a loud refusal (never a silent pass).
        if a.operator_decision:
            try:
                od = _load(a.operator_decision)
            except (OSError, ValueError) as e:
                return envelope("music", run_dir.name or "run", "error",
                                "OPERATOR_DECISION_UNREADABLE",
                                "%s: %s" % (a.operator_decision, str(e)[:200]))
    r = music_stage(run_dir, a.owner, a.action, run_id=a.run_id, reason=a.reason,
                    retryable=a.retryable, qc=qc, lease_s=a.lease_s,
                    operator_decision=od)
    return envelope("music", admission.get("run_id") or run_dir.name or "run", r["outcome"], r["reason_code"],
                    r["detail"], data={"stage": MUSIC, "row": r["row"], "production_process": admission,
                                      "production_admitted": admission.get("stage") == MUSIC})


def _music_lifecycle():
    """The commands `next` hands out with the music stage (descriptor only)."""
    base = ("python3 scripts/core/intake_preflight/factory.py music "
            "--run-dir \"$RUN\" --owner <worker id> --action ")
    return {"start": base + "start",
            "wait_provider": base + "wait-provider",
            "resume": base + "resume",
            "complete": base + "complete --records \"$RUN/music/qc-records.json\" "
                        "--makers \"$RUN/music/makers.json\" --required <required-checks>",
            "note": "Claim music BEFORE any generation, complete it after the pick and "
                    "independent QC; continuity-bible is never eligible until then. "
                    "When the WW-21 gates fail on MEASURED evidence and the run owner "
                    "accepts them unproven, complete with --operator-decision <path> "
                    "(music/acceptance/operator-decision.json: decision ACCEPTED_RISK, "
                    "operator, at_utc, gates_not_proven, measured_evidence_digest, "
                    "reason) -- it never writes a PASS for a measured gate."}


def cmd_final_recap(a):
    """final-recap --run-dir D: build and show the ONE Gate 4 recap."""
    run_dir = Path(a.run_dir).expanduser().resolve()
    sid = run_dir.name or "run"
    fr = _core_mod("final_recap")
    if fr is None:
        return envelope("final-recap", str(sid), "error", "FINAL_RECAP_BROKEN",
                        "final_recap is not on this box; the video stage stays closed.")
    try:
        doc = fr.build(str(run_dir))
    except Exception as e:  # noqa: BLE001 - a failed measurement writes nothing
        return envelope("final-recap", str(sid), "error",
                        getattr(e, "code", "FINAL_RECAP_BROKEN"),
                        str(getattr(e, "detail", str(e)))[:500])
    # A7: the recap goes to the client's own chat with the picked song and the
    # storyboard sheet attached. "go" in that chat records the Go.
    sent = None
    try:
        sent = fr.send_recap(str(run_dir), target=getattr(a, "target", "") or None,
                             runner=_chat_runner)
    except Exception as e:  # noqa: BLE001 - loud, and the built recap is kept
        return envelope("final-recap", str(sid), "error",
                        getattr(e, "code", "FINAL_RECAP_NOT_SENT"),
                        "The recap was built but NOT sent to the client: %s" % str(e)[:300],
                        data={"path": fr.recap_path(str(run_dir)), "recap": doc})
    return envelope("final-recap", str(sid), "ok", "FINAL_RECAP_BUILT",
                    "The recap is in the client's chat with the song and the pictures "
                    "attached. When they say go, run `factory.py production-go --run-dir "
                    "<dir> --reply \"<their words>\"`. Their word is final.",
                    data={"path": fr.recap_path(str(run_dir)), "recap": doc,
                          "sent": {"channel": sent.get("channel"), "media": len(sent.get("media") or [])}})

def cmd_production_go(a):
    """production-go --run-dir D --go P: record the operator's Go.

    The Go document carries {decision: GO, operator, at_utc, recap_digest};
    a digest that does not match the recap on disk is refused."""
    run_dir = Path(a.run_dir).expanduser().resolve()
    sid = run_dir.name or "run"
    fr = _core_mod("final_recap")
    if fr is None:
        return envelope("production-go", str(sid), "error", "FINAL_RECAP_BROKEN",
                        "final_recap is not on this box; the video stage stays closed.")
    reply = getattr(a, "reply", None)
    if reply is not None and not getattr(a, "go", None):
        # A7: the client's "go" in their own chat IS the Go (operator = their
        # chat id, digest = the recap they were just shown).
        try:
            out = fr.record_chat_go(str(run_dir), reply, who=getattr(a, "who", None))
        except Exception as e:  # noqa: BLE001
            return envelope("production-go", str(sid), "rejected",
                            getattr(e, "code", "PRODUCTION_GO_INVALID"),
                            str(getattr(e, "detail", str(e)))[:500])
        if out is None:
            return envelope("production-go", str(sid), "waiting", "PRODUCTION_GO_NOT_A_GO",
                            "That reply does not say go. Ask the client one short question: "
                            "Should I start making your video now?")
        return envelope("production-go", str(sid), "ok", "PRODUCTION_GO_RECORDED",
                        "The client said go. Run `next` for the video stage.",
                        data={"path": fr.go_path(str(run_dir)), "go": out,
                              "card_released": _clear_card(
                                  run_dir, "recap", "the client said go in chat")})
    if not getattr(a, "go", None):
        return envelope("production-go", str(sid), "error", "PRODUCTION_GO_INVALID",
                        "Give the client's own words with --reply, or a Go file with --go.")
    try:
        go = _load(a.go)
    except (OSError, ValueError) as e:
        return envelope("production-go", str(sid), "error", "PRODUCTION_GO_INVALID",
                        "%s: %s" % (a.go, str(e)[:200]))
    try:
        out = fr.record_go(str(run_dir), go)
    except Exception as e:  # noqa: BLE001 - nothing is written when it cannot verify
        return envelope("production-go", str(sid), "rejected",
                        getattr(e, "code", "PRODUCTION_GO_INVALID"),
                        str(getattr(e, "detail", str(e)))[:500])
    return envelope("production-go", str(sid), "ok", "PRODUCTION_GO_RECORDED",
                    "The operator Go is recorded for recap %s; `next` may hand out "
                    "the video stage." % out["recap_digest"][:12],
                    data={"path": fr.go_path(str(run_dir)), "go": out})

def cmd_owner(a):
    """owner: resolve THIS INSTALL's emergency owner (S75-T13 / S75-A13).

    Per-install, never a hard-coded name (D-9/D-10): a value recorded as
    ``onCallOperator`` in the install's own config wins; an operator-box install
    with no value defaults to ``Trevor``; a client install with no value REFUSES
    (EMERGENCY_OWNER_UNCONFIGURED) and, when ``--run-dir`` is named, records the
    refusal in ``control/emergency-owner-refusal.json``. The full wiring this
    unit's deliverable gates on stays closed until this command answers ok.
    """
    mod = _core_mod("emergency_owner")
    if mod is None:
        return envelope("owner", "install", "error",
                        "EMERGENCY_OWNER_MODULE_MISSING",
                        "emergency_owner.py is not on this box; the owner gate "
                        "stays closed.")
    run_dir = None
    if getattr(a, "run_dir", None):
        run_dir = Path(a.run_dir).expanduser().resolve()
    sid = run_dir.name if run_dir is not None else "install"
    res = mod.resolve(getattr(a, "install_home", None),
                      getattr(a, "config", None))
    data = dict(res)
    if res["outcome"] != "ok":
        if run_dir is not None:
            record = mod.refusal_record(res)
            path = run_dir / "control" / "emergency-owner-refusal.json"
            _write_json(str(path), record)
            data["refusal_record"] = str(path)
        return envelope("owner", str(sid), "rejected", res["reason_code"],
                        "Refusing to proceed: %s. Record the client's own "
                        "on-call operator as %s in %s; never default to Trevor "
                        "and never invent a name." % (
                            res["detail"], mod.CONFIG_KEY, res["config_path"]),
                        data=data)
    return envelope("owner", str(sid), "ok", res["reason_code"],
                    "Emergency owner for this install: %s (source: %s)." % (
                        res["owner"], res["source"]),
                    data=data)

# ── W2-wiring-U1: purpose routing, method gates, Agnes routing ──────────────
#
# Inert until the run carries control/method.json (purpose routing) or the
# receipt's agnes.answer == "yes" (the Agnes path): a run with neither answers
# exactly what it answered before this unit landed (SPEC "inert-until-wired").
# The modules these routes read (length_formula, method_plan, agnes_plan,
# agnes_quota, onscreen_text) belong to other units of this program, so every
# import below is guarded the way factory.py already guards lane_size and the
# approval runner: a module this box does not carry yet degrades that one line
# of data, never the command.

_PAID_STAGES = ("music", "image-keyframes", "video-generation")
#: Method gate -> the stop whose completion records it (METHOD-INTEGRATION 5).
_GATE_STAGE = (("A", "creative-strategy"), ("B", "script-lyrics"),
               ("C", "music"), ("D", "storyboard"),
               ("E", "final-qc"), ("F", "delivery"))
#: Method 11.3's four levels, verbatim. This unit writes only the first three:
#: an approval is a recorded human answer, which the factory never has (C6).
_GATE_LEVELS = ("planned", "generated", "inspected", "approved")
#: The social/paid purposes that run platform_fit.check before delivery (F13).
_PLATFORM_PURPOSES = ("paid_ad", "short_post")

def _core_mod(name):
    """`<core>/<name>/<name>.py`, then a plain module of that name; None when
    the box carries neither (the W1 units land on their own branches)."""
    core = str(Path(__file__).resolve().parent.parent)
    if core not in sys.path:
        sys.path.insert(0, core)
    try:
        return __import__("%s.%s" % (name, name), fromlist=[name])
    except Exception:                               # noqa: BLE001
        try:
            return __import__(name)
        except Exception:                           # noqa: BLE001
            return None

def _read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return default
    return doc if isinstance(doc, dict) else default


# ── S75-002: the signed step gate, wired into this tool ────────────────────
#
# step_gate (scripts/core/step_gate) seals each stage's REAL artifacts with an
# HMAC chain, so a later stage cannot start on work nobody proved. This tool was
# the path that could still write a COMPLETE row without it, so four points are
# wired here: the run key at run start, `open` before a stage is handed out, a
# `seal` subcommand, and the completion guard the state store already calls
# (state_store.COMPLETE_GUARD). A run created BEFORE this change has no key; it
# keeps its old behaviour and is named as legacy wherever the gate is asked.


def _step_gate():
    """(module, contract); (None, None) when the box has no step gate."""
    sg = _core_mod("step_gate")
    if sg is None:
        return None, None
    try:
        return sg, sg.load_contract()
    except Exception:                                # noqa: BLE001
        return None, None


def _gate_keyed(run_dir):
    """True when this run has a gate key (created on or after the gate)."""
    sg, _contract = _step_gate()
    return sg is not None and os.path.exists(sg.key_path(str(run_dir)))


def _gate_init(run_dir, got=None):
    """Create the per-run gate key for a NEW run; never for a legacy one.

    A run that already holds a COMPLETE row was produced before the gate:
    creating a key for it would seal work nobody verified, so it stays legacy.
    """
    sg, _contract = _step_gate()
    if sg is None:
        return "step-gate-missing"
    run_dir = str(run_dir)
    if os.path.exists(sg.key_path(run_dir)):
        return "step-gate-active"
    if any(state == "COMPLETE" for state in (got or {}).values()):
        return "legacy-run-no-gate"
    try:
        sg.cmd_init(run_dir)
    except sg.Refused:
        return "step-gate-active" if os.path.exists(sg.key_path(run_dir)) \
            else "legacy-run-no-gate"
    return "step-gate-active"


def _gate_verify(run_dir, through, contract=None):
    """None when the sealed chain through ``through`` verifies, else the text."""
    sg, own = _step_gate()
    if sg is None:
        return "step-gate-missing: scripts/core/step_gate is not installed"
    try:
        sg.cmd_verify(str(run_dir), contract or own, through=through)
    except sg.Refused as exc:
        return "%s: %s" % (exc.code, exc.detail)
    except Exception as exc:                         # noqa: BLE001
        return "GATE_TOOL_ERROR: %s" % (exc,)
    return None


def _install_complete_guard(run_dir):
    """Point state_store.COMPLETE_GUARD at this run's sealed chain.

    Amendment 1: a run with NO gate key was created before this change; its
    transitions are not guarded, and no key is ever added to it later. Returns
    the installed callable, or None when the gate is not installed here.
    """
    import state_store
    sg, contract = _step_gate()
    if sg is None:
        # No gate on this box: no guard at all, so a guard installed for an
        # earlier run in this process can never answer for a different run.
        state_store.COMPLETE_GUARD = None
        return None
    run_dir = str(run_dir)

    def guard(run_id, stage, proof):
        if not os.path.exists(sg.key_path(run_dir)):
            return None                              # a run from before the gate
        return _gate_verify(run_dir, stage, contract)

    state_store.COMPLETE_GUARD = guard
    return guard

@contextlib.contextmanager
def _complete_guard_for(run_dir):
    """Install this run's guard for ONE block, then restore the previous one.

    ``state_store.COMPLETE_GUARD`` is process-global, and one process can drive
    more than one run (whole-tree pytest does, and so can a long-lived control
    process). Leaving a run's guard installed after the block let it answer for
    a different run's COMPLETE transition — refusing that run with this run's
    chain. The guard bites inside the control tool's own transitions only.
    """
    import state_store
    previous = state_store.COMPLETE_GUARD
    try:
        yield _install_complete_guard(run_dir)
    finally:
        state_store.COMPLETE_GUARD = previous


def _gate_open(run_dir, stage):
    """(True, None) when ``stage`` may start; (False, Refused) when it may not.

    `open` re-reads the stage before this one — its seal AND the files that seal
    names — so a deleted or edited predecessor artifact stops the next stage.
    """
    sg, contract = _step_gate()
    if sg is None:
        return False, "step-gate-missing"
    try:
        sg.cmd_open(str(run_dir), stage, contract)
    except sg.Refused as exc:
        return False, exc
    return True, None


def _music_seal_pair(qc):
    """(maker, checker) named by the independent QC PASS the music stage read."""
    qc = qc or {}
    makers = qc.get("makers") or {}
    for rec in qc.get("records") or []:
        maker = makers.get(rec.get("check_id"))
        checker = (rec.get("reviewer") or {}).get("identity")
        if maker and checker:
            return str(maker), str(checker)
    return None, None


def _seal_music_before_complete(run_dir, qc):
    """(sealed, code, detail) for the music row's own COMPLETE transition.

    S75-002: the music stage has its own song gate and QC and completes through
    `music --action complete`, not `factory.py seal`. A run that carries the
    signed gate must seal this stage too, BEFORE the row claims COMPLETE (the
    order `seal` uses) — without it `next` refused every later stage with
    PREVIOUS_STAGE_NOT_PROVEN while `seal` refused the already-COMPLETE row, so
    a real run could never reach continuity-bible.

    A run with no gate key keeps its old behaviour (amendment 1). So does a run
    with no pick receipt: `song-choices/pick.json` is the contract's evidence
    that the master was chosen, and the single-song path writes no pick.
    """
    if not _gate_keyed(run_dir):
        return False, None, None
    if not (Path(run_dir) / "song-choices" / "pick.json").is_file():
        return False, None, None
    maker, checker = _music_seal_pair(qc)
    if not maker or not checker:
        return False, "STEP_GATE_IDENTITY_MISSING", (
            "the QC PASS names no maker/checker pair to seal with")
    sg, contract = _step_gate()
    if sg is None:
        return False, None, None
    try:
        sg.cmd_open(str(run_dir), MUSIC, contract)
        sg.cmd_seal(str(run_dir), MUSIC, maker, checker, contract)
    except sg.Refused as exc:
        return False, exc.code, exc.detail
    except Exception as exc:                          # noqa: BLE001
        return False, "GATE_TOOL_ERROR", str(exc)
    return True, None, None


class ShapeError(ValueError):
    """A typed saved-state object/list had the wrong shape (SPEC 8.5).

    Never silently coerced: a dict-only reader must not be asked to read a
    list of QC records, and a list reader must not swallow a dict. Raised at
    the boundary so a wrong shape is a loud, named error, never a quiet
    default."""


def _read_json_list(path, required=True):
    """Typed LIST reader (SPEC 8.5 / D33): a JSON array of objects.

    `_read_json` is dict-only and returns its default for a list, which is
    exactly the D33 defect (a dict-only reader asked to read a list of QC
    records). This reader is list-shaped and raises ``ShapeError`` on a wrong
    shape instead of coercing. Missing + ``required`` -> ShapeError; missing +
    not required -> []."""
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except FileNotFoundError:
        if required:
            raise ShapeError("list-missing: %s" % path) from None
        return []
    except (OSError, ValueError) as e:
        raise ShapeError("list-unreadable: %s (%s)" % (path, e)) from e
    if not isinstance(doc, list):
        raise ShapeError("list-shape: %s holds %s, need a JSON array"
                         % (path, type(doc).__name__))
    for i, rec in enumerate(doc):
        if not isinstance(rec, dict):
            raise ShapeError("list-record-shape: %s[%d] is %s, need an object"
                             % (path, i, type(rec).__name__))
    return doc


#: Independent required-check declaration (SPEC 8.6 / D33). The required set
#: for a stage is declared HERE, from the stage's own gate contract -- never
#: derived from whatever QC records happen to arrive. A missing/empty evidence
#: set can therefore never shrink the required set to nothing and read as
#: "all checks passed". For music the independent gate is the song gate
#: (check_id "song", the composite WW-21 song judge); the reconciler requires
#: that one PASS record regardless of what else shows up. ``_required_checks``
#: refuses (returns None) when the independent declaration itself is empty: a
#: required-check set may not become empty because evidence is missing.
_REQUIRED_CHECKS = {
    "music": ("song",),
}


def _required_checks(stage):
    """The independently declared required check IDs for ``stage``.

    None when the declaration is empty/absent -- the caller must then refuse
    rather than treat an empty set as all-passed (D33). Never derived from the
    received records: an arbitrary or empty record list cannot change it."""
    req = _REQUIRED_CHECKS.get(stage)
    if not req:
        return None
    return sorted(set(req))

# ── L4-RL4 (v2.9.73 reliability): reconcile / stale-session / forks ─────────
#
# Live proof (Voyage To Virtue, 2026-10-20/21): storyboard gate.json was
# approved with shots and stills on disk while the stages row read
# NOT_STARTED, so `next` kept handing back the music command; a money
# question sat for hours with no safe default; long-lived sessions ran code
# older than the installed skill, so three merged fixes could not reach
# them; and 65 identical lip-sync failures had no early abort.

#: L4.2: the skill version this PROCESS started on, read once at import.
#: `next` (and every other subcommand's run) compares it with the version
#: installed on disk and refuses to continue a run when the installed one is
#: newer — the process would otherwise silently keep running stale code.
def _skill_version_at_boot():
    # an explicit launcher override wins (documented: the process records
    # what it booted on when the file layout makes a plain read ambiguous)
    env = os.environ.get("DSAF_BOOT_SKILL_VERSION")
    if env:
        return env.strip()
    try:
        return (Path(__file__).resolve().parents[3] / "skill-version.txt") \
            .read_text(encoding="utf-8").strip()
    except OSError:
        return ""

_BOOT_SKILL_VERSION = _skill_version_at_boot()

def _skill_version_on_disk():
    try:
        return (Path(__file__).resolve().parents[3] / "skill-version.txt") \
            .read_text(encoding="utf-8").strip()
    except OSError:
        return ""

def _stale_session():
    """(stale, boot_version, disk_version): L4.2 — the installed skill is
    NEWER than the version this process recorded at start. An equal or older
    disk version, or a version this process could not read at boot (a run
    inside a bare install where skill-version.txt sits elsewhere), is never
    stale. Restart is the remedy; no stage command is ever handed out by a
    process on obsolete code."""
    boot, disk = _BOOT_SKILL_VERSION, _skill_version_on_disk()
    if not boot or not disk or disk == boot:
        return False, boot, disk

    def parts(v):
        try:
            return tuple(int(x) for x in v.lstrip("v").split(".")[:4])
        except ValueError:
            return ()
    try:
        pb, pd = parts(boot), parts(disk)
    except Exception:                                # noqa: BLE001
        return False, boot, disk
    if not pb or not pd:
        return False, boot, disk
    return pd > pb, boot, disk

_MUSIC = "music"
_RECON_OWNER = "reconcile"

def _proven_storyboard(run_dir, run_id=""):
    """(proven, evidence): the storyboard's OWN approval artifacts, all on
    disk — gate.json's approved shots, approval.json state "approved", and
    every stills.json path a non-empty file. No shot is approved that is not
    in the approved set."""
    sb = Path(run_dir) / "storyboard"
    gate = _read_json(sb / "gate.json")
    appr = _read_json(sb / "approval.json")
    shots = gate.get("shots") if isinstance(gate, dict) else None
    if not (isinstance(shots, list) and shots
            and isinstance(appr, dict) and appr.get("state") == "approved"):
        return False, {"missing": "gate.json shots or approval.json approved"}
    stills = _read_json(sb / "stills.json")
    paths = [v for v in (stills or {}).values() if isinstance(v, (str, Path))]
    # Trevor 2026-12-01: a clip's approved END picture is part of the proof too.
    end_stills = _read_json(sb / "end-stills.json")
    end_paths = [v for v in (end_stills or {}).values() if isinstance(v, (str, Path))]
    n_stills = len(paths)
    paths += end_paths
    missing = []
    for p in paths:
        try:
            q = Path(p) if Path(p).is_absolute() else Path(run_dir, p)
            if not (q.is_file() and q.stat().st_size > 0):
                missing.append(str(p))
        except OSError:
            missing.append(str(p))
    ev = {"artifacts": ["storyboard/gate.json", "storyboard/approval.json",
                        "storyboard/stills.json"],
          "approved_shots": len(shots), "stills": n_stills,
          "stills_missing": missing}
    if end_paths:
        ev["end_stills"] = len(end_paths)
    return (not missing), ev

def _proven_music(run_dir, run_id=""):
    """(proven, evidence): the music stage's OWN documented complete
    condition, all on disk — the picked file matches pick.json's sha256, the
    pick is the recorded pick (the gate's own refusal is None), and the
    independent QC records written beside it evaluate to PASS via qc_gate.
    Without the QC records the row is never reconciled: no gate is invented."""
    pick = _read_json(Path(run_dir) / "song-choices" / "pick.json")
    picked = Path(run_dir) / "music" / "picked-song.mp3"
    if not (isinstance(pick, dict) and pick.get("sha256")
            and picked.is_file() and picked.stat().st_size > 0):
        return False, {"missing": ["song-choices/pick.json",
                                   "music/picked-song.mp3"]}
    try:
        import hashlib
        h = hashlib.sha256(picked.read_bytes()).hexdigest()
    except OSError:
        return False, {"pick": "unreadable"}
    if h != pick["sha256"]:
        return False, {"sha_mismatch": True}
    ev = {"artifacts": ["song-choices/pick.json", "music/picked-song.mp3"],
          "picked_sha256": h[:12], "qc": None}
    rec_path = Path(run_dir) / "music" / "qc-records.json"
    if not rec_path.is_file():
        ev["qc"] = "records-missing"
        return False, ev
    qg = _core_mod("qc_gate")
    if qg is None:
        ev["qc"] = "qc_gate-unavailable"
        return False, ev
    # D33: read the QC records through the LIST reader (the dict-only reader
    # returns its default for a list, which is the very defect). A wrong shape
    # is a loud ShapeError, never a quiet empty list that reads as passed.
    try:
        recs = _read_json_list(rec_path, required=True)
    except ShapeError as e:
        ev["qc"] = "records-shape: %s" % e
        return False, ev
    if not recs:
        ev["qc"] = "records-empty"
        return False, ev
    makers = _read_json(Path(run_dir) / "music" / "makers.json", {}) or {}
    # D33: the required checks come from the INDEPENDENT declaration, never
    # from whatever records arrived. An empty declaration is a refusal, so a
    # missing/empty evidence set can never shrink the required set to nothing.
    required = _required_checks(_MUSIC)
    if not required:
        ev["qc"] = "required-checks-undeclared"
        return False, ev
    try:
        res = qg.evaluate(run_id or "reconcile", _MUSIC, recs, makers,
                          required)
    except Exception:                                # noqa: BLE001
        ev["qc"] = "records-unreadable"
        return False, ev
    ev["qc"] = {"gate": res.get("gate"), "reason_code": res.get("reason_code")}
    return res.get("gate") == "PASS", ev

#: stage -> proven-artifact predicate. The ONLY reconciled stages: each
#: predicate reads exactly the artifacts its OWN stage gate writes.
_RECONCILIERS = {"storyboard": _proven_storyboard, "music": _proven_music}
try:  # the continuity stage owns its predicate; wire it, never copy it
    from character_continuity import stage as _cc_stage  # noqa: PLC0415
    _cc_stage.register(_RECONCILIERS)
except Exception:  # noqa: BLE001 - no module means no reconciler, never a pass
    pass

def _reconcile_stages(run_dir, got):
    """L4.1: reconcile stage rows from proven artifacts through state_store.

    Returns (reconciled_rows, fresh_states). Proven: the runbook's own
    artifact set for a stage exists and its own gate evaluates PASS. Only
    non-terminal rows move, every write is a guarded state_store transition /
    claim under owner "reconcile" (version CAS + event trail) — never a
    hand-written sqlite UPDATE — and a live foreign lease is never seized.
    A stage whose artifacts do not prove completion is untouched.
    """
    out = []
    db = Path(run_dir) / "control" / "state.sqlite3"
    if not db.exists():
        return out, got
    try:
        import state_store as ss  # noqa: PLC0415
        st = ss.Store(db)
    except Exception:                                # noqa: BLE001
        return out, got
    try:
        ids = [r[0] for r in st.con.execute("SELECT DISTINCT run_id FROM stages")]
        if len(ids) == 1:
            rid = ids[0]
        else:
            rid = run_dir.name or "run"
            if rid not in ids:
                return out, got
        for stage, probe in _RECONCILIERS.items():
            try:
                row = st.get(rid, stage)
            except ss.StoreError:
                continue
            if row["state"] not in ("NOT_STARTED", "WAITING_APPROVAL",
                                    "WAITING_PROVIDER", "READY", "RUNNING",
                                    "PARKED"):
                continue
            proven, ev = probe(run_dir, run_id=rid)
            if not proven:
                continue
            from_state = row["state"]
            now = time.time()
            if row["owner"] and now < (row["lease_expires"] or 0) \
                    and row["owner"] != _RECON_OWNER:
                out.append({"stage": stage, "from_state": from_state,
                            "to_state": from_state,
                            "skipped": "live lease held by %s" % row["owner"]})
                continue
            try:
                if from_state == "NOT_STARTED":
                    row = st.transition(rid, stage, "READY", _RECON_OWNER,
                                        expected_version=row["version"])
                if row["state"] in ("READY", "PARKED", "FAILED_RETRYABLE",
                                    "WAITING_APPROVAL", "WAITING_PROVIDER"):
                    row = st.claim(rid, stage, _RECON_OWNER, lease_s=60,
                                   expected_version=row["version"])
                targets = ("QC", "COMPLETE") if stage == _MUSIC else ("COMPLETE",)
                for to in targets:
                    if row["state"] == to:
                        break
                    row = st.transition(rid, stage, to, _RECON_OWNER,
                                        expected_version=row["version"],
                                        reason="reconciled from proven "
                                               "artifacts on disk")
            except ss.StoreError as e:
                out.append({"stage": stage, "from_state": from_state,
                            "to_state": from_state, "error": e.code,
                            "detail": str(e)[:160]})
                continue
            out.append({"stage": stage, "from_state": from_state,
                        "to_state": row["state"], "evidence": ev})
        fresh = {r[0]: r[1] for r in st.con.execute(
            "SELECT stage, state FROM stages WHERE run_id=?", (rid,))}
        got.update(fresh)
        return out, got
    finally:
        st.close()

# ── L4.5: the cost/approval fork and its safe default ──────────────────────
#
# A run must not sit for hours on a small money question. When `next` meets a
# fork whose paid branch is bigger than the remaining ledger balance, the
# recorded decision is the FREE branch — never a spend above the balance or
# above the run's declared budget. A fork whose paid branch fits is recorded
# as "proceed" and the paid command stays in the envelope; the decision, the
# remaining balance and the fork's two costs are written to
# control/fork-decisions.json (append, never clobber) and returned on the
# envelope. No balance readable -> WAIT (the only safe default), never spend.

_FORK_DECISIONS = "fork-decisions.json"

def _remaining_ledger_balance(run_dir):
    """Minor units left on this run's own spend ledger, or None (never a
    guess: a ledger that is unreachable or holds no such run is None — and
    None means WAIT below, the safe default)."""
    db = Path(run_dir) / "spend.sqlite3"
    if not db.exists():
        return None
    rid = (run_dir.name or "run")
    try:
        import spend_ledger as sl  # noqa: PLC0415
    except Exception:                                # noqa: BLE001
        return None
    # the run's id: exactly one on the ledger answers for it; anything else
    # must be the run dir's own name (a run folder named for its run id).
    try:
        import sqlite3
        con = _ro_connect(db, timeout=5)
        try:
            ids = [r[0] for r in con.execute("SELECT run_id FROM runs")]
        finally:
            con.close()
    except Exception:                                # noqa: BLE001
        return None
    if len(ids) == 1:
        rid = ids[0]
    elif rid not in ids:
        return None
    s = sl.summary(str(db), rid)
    if s.get("outcome") != "ok" \
            or (s.get("evidence") or {}).get("run_status") != "active":
        return None
    try:
        rem = int(s["evidence"]["remaining_budget"])
    except (KeyError, TypeError, ValueError):
        return None
    return rem

def cost_fork(run_dir, fork_id, paid_cost_minor, label="",
              budget_minor=None, now=None):
    """One cost fork, decided. Returns the decision dict.

    paid_cost_minor: what the paid branch costs (None = unknown — unknown
    is never auto-spent; the decision is WAIT). budget_minor: the run's
    declared ceiling (optional; a fork is never auto-passed above it even
    when the ledger could). The recorded decision is "proceed" ONLY when the
    cost is a number > 0 and it fits BOTH the remaining ledger balance and
    the declared budget; every other case records the safe default "wait",
    which spends nothing and leaves the client question standing.
    Writes/merges $RUN/control/fork-decisions.json (one line appended inside
    the JSON doc) and never answers above budget.
    """
    now = now or time.time()
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    rem = _remaining_ledger_balance(run_dir)
    cost = paid_cost_minor
    fits_balance = (isinstance(cost, int) and not isinstance(cost, bool)
                    and cost > 0 and rem is not None and cost <= rem)
    fits_budget = (not isinstance(budget_minor, int) or isinstance(budget_minor, bool)
                   or budget_minor < 0 or
                   (isinstance(cost, int) and not isinstance(cost, bool)
                    and cost <= budget_minor))
    cost_known = (isinstance(cost, int) and not isinstance(cost, bool)
                  and cost > 0)
    if cost_known and fits_balance and fits_budget:
        decision, why = "proceed", "cost fits the remaining ledger balance"
    else:
        decision = "wait"
        if not cost_known:
            why = "unknown cost: never auto-spent"
        elif rem is None:
            why = "no readable ledger balance: the safe default is wait"
        elif not fits_balance:
            why = ("cost %d over the remaining ledger balance %s"
                   % (cost, rem))
        else:
            why = ("cost %d over the run's declared budget %s"
                   % (cost, budget_minor))
    rec = {"fork_id": str(fork_id), "decision": decision, "label": str(label),
           "cost_minor": cost, "remaining_balance_minor": rem,
           "budget_minor": budget_minor, "at_utc": at, "reason": why}
    p = Path(run_dir) / "control" / _FORK_DECISIONS
    doc = _read_json(p, {}) or {}
    log = doc.get("forks")
    log = log if isinstance(log, list) else []
    log.append(rec)
    out = dict(doc, forks=log)
    try:
        _write_json(p, out)
        rec["recorded"] = True
        rec["path"] = str(p)
    except OSError:
        rec["recorded"] = False          # the decision still rides the envelope
    return rec

def _write_json(path, doc):
    """Atomic write beside the target (never a copy anywhere else)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("%s.%d.tmp" % (path.name, os.getpid()))
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, ensure_ascii=False, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)

def _read_json_any(path):
    """Any JSON shape (a list is a real answer here); None when unreadable."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _card_answers(run_dir):
    """The run's own saved card answers (the v2 envelope or the v1 list), or []."""
    run = Path(run_dir)
    for rel in ("card-answers.json", "control/card-answers.json"):
        doc = _read_json_any(run / rel)
        if isinstance(doc, dict):
            doc = doc.get("answers")
        if isinstance(doc, list) and all(isinstance(r, dict) for r in doc):
            return doc
    return []


def _method_record_from_answers(run_dir):
    """Rebuild the method record from the run's OWN saved card answers.

    W3-U2: the record's one producer is the card's `_method_record`, which needs
    the PURPOSE answer. A run answered through the purpose card but written by
    an older launcher, or one whose write was interrupted, still holds that
    answer in card-answers.json; it is rebuilt here through the card's own
    function (never a second copy of the mapping) and written once. A run with
    no PURPOSE answer yields None: nothing is ever invented for it.
    """
    try:
        core = str(Path(__file__).resolve().parent.parent)
        if core not in sys.path:
            sys.path.insert(0, core)
        from choice_card.intake_card import intake_card as _card  # noqa: PLC0415
    except Exception:                                # noqa: BLE001
        return None
    rows = _card_answers(run_dir)
    # D17: saved answers are read by their STORED id, never by position. Only a
    # run whose answers carry the PURPOSE id was asked the purpose card; a
    # legacy list has no such row, and rebuilding a shaped list over it would
    # read its first answer as a purpose. Never guessed.
    if not rows or not any(r.get("id") == "purpose" for r in rows):
        return None
    try:
        qs = _card._shaped(_card.QUESTIONS, rows)
        return _card._method_record(rows, qs)
    except Exception:                                # noqa: BLE001
        return None


def _method_record(run_dir):
    """control/method.json (SPEC B1); None until the card's recap confirmed.

    W3-U2: the record is also derived from the run's own answers once, when the
    launcher did capture PURPOSE but the file is not on disk -- so the method
    guard is never inert for a run that did enter the strategy. Written
    atomically, and only when the derivation returns a record.
    """
    path = Path(run_dir) / "control" / "method.json"
    rec = _read_json(path)
    if isinstance(rec, dict):
        return rec
    rec = _method_record_from_answers(run_dir)
    if not isinstance(rec, dict):
        return None
    try:
        _write_json(path, rec)
    except OSError:      # the envelope still reports what the run's answers say
        pass
    return rec

def _agnes_answer(run_dir):
    """The receipt's agnes.answer, or None when this run never answered."""
    rec = _read_json(Path(run_dir) / "control" / "card-receipt.json", {}) or {}
    block = rec.get("agnes")
    if isinstance(block, dict) and block.get("answer") in ("yes", "no"):
        return block["answer"]
    return None

def _agnes_progress(run_dir):
    """control/agnes-progress.json (SPEC A11); None before the job starts."""
    return _read_json(Path(run_dir) / "control" / "agnes-progress.json")

def _sync_gates(run_dir, method, got):
    """Record gates A-F in control/method.json (F17).

    Every gate is present and ``planned`` (the card writes that), and is raised
    to ``inspected`` once its own stop is COMPLETE in this run's own state
    store: a stage that finished has been through its gate record, which is
    inspection. ``approved`` is never written here -- it needs a recorded client
    or Trevor answer (SPEC C6). Only a change is written, atomically, and no
    level ever moves back.
    """
    if not isinstance(method, dict):
        return method
    gates = method.get("gates")
    gates = dict(gates) if isinstance(gates, dict) else {}
    changed = False
    for key in "ABCDEF":
        if gates.get(key) not in _GATE_LEVELS:
            gates[key] = "planned"
            changed = True
    for key, stage in _GATE_STAGE:
        if got.get(stage) == "COMPLETE" and gates.get(key) == "planned":
            gates[key] = "inspected"
            changed = True
    if not changed:
        return method
    out = dict(method)
    out["gates"] = gates
    try:
        _write_json(Path(run_dir) / "control" / "method.json", out)
    except OSError:        # the envelope still reports the levels it would set
        pass
    return out

def _method_block(method):
    """What `next` says about this run's purpose routing (F17, F13, METHOD 4)."""
    if not isinstance(method, dict) or not method.get("purpose"):
        return None
    purpose = method["purpose"]
    out = {"purpose": purpose,
           "platform": method.get("platform"),
           "output_types": method.get("output_types"),
           "gates": method.get("gates") or {},
           #: METHOD-INTEGRATION 4: a lesson's product checks read as lesson
           #: checks -- the connection target measures the point, no offer.
           "product_checks": "lesson" if purpose == "lesson" else "product"}
    if purpose == "testimonial":
        out["testimonial_permission"] = method.get("testimonial_permission")
    if purpose == "campaign":
        out["derivatives"] = ["trailer-60", "trailer-90", "ad-60", "ad-90"]
    if purpose in _PLATFORM_PURPOSES:
        out["platform_fit"] = "required-before-delivery"
    return out

def _method_plan_block(run_dir, method):
    """The method length plan and the blueprint check, built before script-lyrics.

    `length_formula.plan` is the ONE length function; one that predates the
    method row takes no flag and falls back to the same plan without it. The
    blueprint is this run's own creative/blueprint.json: absent means not
    written yet (nothing to refuse), rejected refuses before any script-lyrics
    spend, and method_plan not being on this box reports UNDETERMINED -- never
    a pass.
    """
    out = {"length_plan": None, "blueprint_check": None}
    chosen = method.get("chosen_length_s") if isinstance(method, dict) else None
    lf = _core_mod("length_formula")
    if lf is not None and isinstance(chosen, int):
        try:
            try:
                out["length_plan"] = lf.plan(chosen, method=True)
            except TypeError:      # before the method row landed in that function
                out["length_plan"] = lf.plan(chosen)
        except Exception:                         # noqa: BLE001 - never blocks the stage
            out["length_plan"] = None
    blueprint = _read_json(Path(run_dir) / "creative" / "blueprint.json")
    mp = _core_mod("method_plan")
    if mp is None:
        out["blueprint_check"] = {
            "status": "UNDETERMINED",
            "detail": "method_plan is not on this box; the blueprint was not checked"}
    elif blueprint is None:
        out["blueprint_check"] = {
            "status": "pending",
            "detail": "creative/blueprint.json is written at this stage"}
    else:
        try:
            out["blueprint_check"] = mp.validate(blueprint, method)
        except Exception as exc:                  # noqa: BLE001
            out["blueprint_check"] = {"status": "UNDETERMINED",
                                      "detail": str(exc)[:200]}
        # The blueprint's own projections ride the stage record with it: the
        # shot seeds and storyboard cards the storyboard stages consume and
        # the production receipt. One try each -- a projection that cannot
        # run reports UNDETERMINED beside the check, never hides it.
        try:
            out["shot_seeds"] = mp.shot_seeds(blueprint, method)
        except Exception as exc:                  # noqa: BLE001
            out["shot_seeds"] = {"status": "UNDETERMINED", "detail": str(exc)[:200]}
        try:
            out["storyboard_input"] = mp.storyboard_input(blueprint, method)
        except Exception as exc:                  # noqa: BLE001
            out["storyboard_input"] = {"status": "UNDETERMINED", "detail": str(exc)[:200]}
        try:
            out["production_map"] = mp.production_map(blueprint, method)
        except Exception as exc:                  # noqa: BLE001
            out["production_map"] = {"status": "UNDETERMINED", "detail": str(exc)[:200]}
    return out

def _pace_into_music(run_dir, method):
    """method_plan.music_request_input into the music request (F17).

    pace_order + true_at_beat AND the four turns with their recorded reason
    and audible change are written into $RUN/music/req.json when that file
    already exists and are always returned for whoever builds it. No blueprint
    means no seam is ever invented (the rule pace_order itself keeps), so the
    request is left alone.

    S75X-W2-U2 QC: the music command (song_choices._load_request) reads the
    order ONLY as ``pace_plan`` and the hook plan ONLY as ``hook_plan``, so the
    blueprint order and hook seed are also filled under those two keys --
    fill-only: a pace_plan / hook_plan the request already carries is kept.
    """
    blueprint = _read_json(Path(run_dir) / "creative" / "blueprint.json")
    mp = _core_mod("method_plan")
    if mp is None or not isinstance(method, dict) or not blueprint:
        return {"available": False}
    try:
        mi = mp.music_request_input(blueprint, method) or {}
    except Exception as exc:                      # noqa: BLE001
        return {"available": False, "detail": str(exc)[:200]}
    order = mi.get("pace_order") or {}
    if not order:
        return {"available": False}
    out = {"available": True, "pace_order": order,
           "true_at_beat": order.get("true_at_beat"),
           "turns": mi.get("turns")}
    req = Path(run_dir) / "music" / "req.json"
    doc = _read_json(req)
    if isinstance(doc, dict):
        merged = dict(doc)
        merged["pace_order"] = order
        if out["true_at_beat"]:
            merged["true_at_beat"] = out["true_at_beat"]
        if out["turns"]:
            merged["turns"] = out["turns"]
        if not (merged.get("pace_plan") or merged.get("_pace_plan")):
            merged["pace_plan"] = order
        seed = mi.get("hook_plan_seed")
        if seed and not (merged.get("hook_plan") or merged.get("_hook_plan")):
            merged["hook_plan"] = seed
        try:
            _write_json(req, merged)
            out["written_into_request"] = True
        except OSError:
            out["written_into_request"] = False
    return out

def _seeds_into_storyboard(run_dir, method):
    """method_plan.shot_seeds into the storyboard stage's planner input.

    One seed per story beat, in shot_planner's own field names, is written to
    $RUN/storyboard/shot-seeds.json beside shot-list.json -- the storyboard
    artist authors the shot list FROM the blueprint's resolved fields, and
    each seed's ``unresolved`` list names exactly what is still added by hand.
    No blueprint means nothing is written and nothing is invented.
    """
    blueprint = _read_json(Path(run_dir) / "creative" / "blueprint.json")
    mp = _core_mod("method_plan")
    if mp is None or not isinstance(method, dict) or not blueprint:
        return {"available": False}
    try:
        seeds = mp.shot_seeds(blueprint, method)
    except Exception as exc:                      # noqa: BLE001
        return {"available": False, "detail": str(exc)[:200]}
    path = Path(run_dir) / "storyboard" / "shot-seeds.json"
    out = {"available": True, "seeds": len(seeds)}
    try:
        _write_json(path, {"seeds": seeds,
                           "source": "method_plan.shot_seeds"})
        out["written"] = True
    except OSError:
        out["written"] = False
    return out

def _agnes_segment_total(run_dir, method, prog):
    """How many fixed 10-second segments the delivered timeline is cut into."""
    if isinstance(prog, dict):
        try:
            total = int(prog.get("clips_total"))
        except (TypeError, ValueError):
            total = 0
        if total > 0:
            return total
    chosen = method.get("chosen_length_s") if isinstance(method, dict) else None
    if not isinstance(chosen, int) or chosen <= 0:
        return None
    delivered = max(1, chosen - 2)   # delivered length = chosen - 2 (SKILL 613)
    ap = _core_mod("agnes_plan")
    if ap is not None:
        try:
            return int(len(ap.segments(delivered)))
        except Exception:                         # noqa: BLE001
            pass
    return -(-delivered // 10)                    # ceil(delivered / 10), A5.1

#: Trevor 2026-12-01: every Agnes clip uses TWO approved pictures, a START
#: (first_frame) and an END (last_frame): 10 clips = 20 pictures.
AGNES_FRAME_ROLES = ("start", "end")
AGNES_FRAME_URLS = "agnes-frame-urls.json"


AGNES_FRAME_EXTS = (".png", ".jpg")   # the still door saves what Agnes sent


def _agnes_frame_path(run_dir, n, role):
    """Where segment ``n``'s ``role`` picture lives (the keyframe job saves it).

    One finder for every reader (``frame_support.frame_paths``): the plain
    .png or .jpg first, else a picture saved under a ``-rN`` retry name for
    this segment and role (the highest ``rN``); when none exists, the .png
    path.
    """
    core = str(Path(__file__).resolve().parent.parent)
    if core not in sys.path:
        sys.path.insert(0, core)
    from frame_support import frame_paths as FP
    return Path(FP.picture_path(str(run_dir), int(n), role))


def _agnes_keyframe_jobs(run_dir, total, command, delivered_s=None):
    """Two jobs per segment, start and end, skipping a picture already made."""
    jobs = []
    prepared = {}
    af = _approved_frames()
    for n in range(1, int(total) + 1):
        if af is not None:
            af.adopt(run_dir, n)      # the approved pictures ARE the clip's pictures
        for role in AGNES_FRAME_ROLES:
            path = _agnes_frame_path(run_dir, n, role)
            try:
                made = path.is_file() and path.stat().st_size > 0
            except OSError:
                made = False
            if made:
                continue
            job = {"segment": n, "role": role,
                   "command": command.replace("{SEGMENT}", str(n))
                                     .replace("{ROLE}", role),
                   "prepare": ("python3 scripts/core/agnes_plan/agnes_plan.py "
                               "still-files --run-dir \"$RUN\" --segment %d "
                               "--clips %d" % (n, int(total)))}
            # The prompt and request files this job reads are written from the
            # prompt templates, never by hand. A thin spec refuses by name and
            # the job is held rather than handed out with a hand-written prompt.
            if n not in prepared:
                prepared[n] = _agnes_prepare_still_files(run_dir, n, total, delivered_s)
            err = prepared[n]
            if err:
                job["held"] = err      # do not run: the prompt files are not on disk
            if af is None:             # no binding module: refuse by name, never skip
                job["held"] = AGNES_FRAME_BINDING_UNAVAILABLE
            jobs.append(job)
    return jobs


def _agnes_prepare_still_files(run_dir, n, total, delivered_s=None):
    """Write segment ``n``'s two prompt and request files; None or a reason code."""
    ap = _core_mod("agnes_plan")
    if ap is None:
        return "AGNES_PLAN_MISSING"
    try:
        ap.write_still_files(run_dir, n, total_clips=total, delivered_s=delivered_s)
    except Exception as exc:                          # noqa: BLE001
        return str(getattr(exc, "code", None) or "AGNES_STILL_FILES_FAILED")
    return None


AGNES_FRAME_BINDING_UNAVAILABLE = "AGNES_FRAME_BINDING_UNAVAILABLE"


def _approved_frames():
    """frame_support.approved_frames, or None when it cannot be imported.

    None is never a pass: callers refuse with AGNES_FRAME_BINDING_UNAVAILABLE."""
    core = str(Path(__file__).resolve().parent.parent)
    if core not in sys.path:
        sys.path.insert(0, core)
    try:
        from frame_support import approved_frames
        return approved_frames
    except Exception:                               # noqa: BLE001
        return None


def _agnes_frame_status(run_dir, n):
    """``(ready, reason, urls)`` for segment ``n``'s two pictures.

    ``agnes-keyframes-missing`` (no start picture), ``agnes-end-still-missing``
    (a start picture but no end picture) or ``AGNES_FRAME_URL_MISSING`` (a
    picture with no web link: Agnes takes links only, never a local path) hold
    the segment back; a segment is never handed out with one picture.
    """
    af = _approved_frames()
    if af is None:
        return False, AGNES_FRAME_BINDING_UNAVAILABLE, {}
    af.adopt(run_dir, n)              # an empty slot takes the picture the client approved
    made = {}
    for role in AGNES_FRAME_ROLES:
        path = _agnes_frame_path(run_dir, n, role)
        try:
            made[role] = path.is_file() and path.stat().st_size > 0
        except OSError:
            made[role] = False
    if not made["start"]:
        return False, "agnes-keyframes-missing", {}
    if not made["end"]:
        return False, "agnes-end-still-missing", {}
    bound = af.refusal(run_dir, n)
    if bound:
        return False, bound["reason_code"], {}
    book = _read_json(Path(run_dir) / "control" / AGNES_FRAME_URLS, {}) or {}
    urls = {}
    for role in AGNES_FRAME_ROLES:
        url = book.get("keyframe-seg-%d-%s" % (n, role)) if isinstance(book, dict) else None
        if not (isinstance(url, str) and url.startswith("https://")):
            return False, "AGNES_FRAME_URL_MISSING", {}
        urls[role] = url
    return True, None, urls


def _agnes_run_card(run_dir):
    """The run's card record, the four picks filled in from the run folder."""
    rec = _read_json(Path(run_dir) / "control" / "card-receipt.json", {}) or {}
    try:
        core = str(Path(__file__).resolve().parent.parent)
        if core not in sys.path:
            sys.path.insert(0, core)
        from style_defaults import card_gate as CG
        return CG.fill_from_run(rec, run_dir)
    except Exception:  # noqa: BLE001 - keep the plain receipt; the gate stays shut
        return rec


def _agnes_write_segment_request(run_dir, n, urls):
    """Write ``generation/segments/segment-N-req.json`` with BOTH frames.

    ``first_frame`` is the approved start picture's link and ``last_frame`` the
    approved end picture's link; ``frame_bindings`` records each picture's file
    and bytes so the request names exactly what was approved.
    """
    import hashlib
    bindings = {}
    for field, role in (("first_frame", "start"), ("last_frame", "end")):
        path = _agnes_frame_path(run_dir, n, role)
        bindings[field] = {"role": role, "path": str(path),
                           "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                           "url": urls[role]}
    gate = _read_json(Path(run_dir) / "storyboard" / "gate.json", {}) or {}
    request = {"first_frame": urls["start"], "last_frame": urls["end"],
               "segment": n, "frame_bindings": bindings,
               "card_receipt": _agnes_run_card(run_dir),
               "storyboard": {"shots": gate.get("shots") or [],
                              "review": gate.get("review")}}
    target = Path(run_dir) / "generation" / "segments" / ("segment-%d-req.json" % n)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(request, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(str(tmp), str(target))
    return str(target)


def _agnes_wait_reason(prog):
    """Why `next` answers waiting instead of a segment job (SPEC A11)."""
    if not isinstance(prog, dict):
        return None
    reason = str(prog.get("waiting_reason") or "").strip()
    if reason:
        return reason
    try:
        inflight = int(prog.get("in_flight") or 0)
        done = int(prog.get("clips_done") or 0)
        total = int(prog.get("clips_total") or 0)
    except (TypeError, ValueError):
        return None
    if inflight > 0 and total > done:
        return "agnes-video-running"
    return None

def _clips_cut(run_dir):
    """True once $RUN/edit/clips holds a cut file.

    That directory is where the `clips` runbook row writes, so it is what says
    the campaign's trailer/ad step has run and `next` may move on to `delivery`.
    """
    d = Path(run_dir) / "edit" / "clips"
    try:
        return any(p.suffix == ".mp4" and p.stat().st_size > 0
                   for p in d.iterdir())
    except OSError:
        return False

def _agnes_admission(remaining):
    """Whole-run quota admission: run now, or wait for the 00:00 UTC reset.

    Never a partial start, never a run split across days (SPEC A5.3).
    agnes_quota is another unit's module; without it there is no admission
    number to read, so this reports None rather than guessing a pass.
    """
    aq = _core_mod("agnes_quota")
    if aq is None or remaining is None:
        return None
    try:
        # fits_today(clips, now): `now` is a required positional, and the
        # ledger reads os.environ by default. Calling it with one argument
        # raised TypeError, which this bare except swallowed -- so whole-run
        # admission silently reported None on every box and SPEC A5.3 never
        # fired.
        return dict(aq.fits_today(int(remaining), None)) or None
    except Exception:                             # noqa: BLE001
        return None

# ═══════════════════════════════════════════════════════════════════════════
# S75-W02-U1: stage registry, lifecycle taxonomy, strict completion selector,
# and the event-driven continuation controller (SPEC 8.1/8.2/8.6; D02, D03,
# D04, D33). All logic here is pure over a state dict / evidence dict so it is
# unit-testable with controlled fixtures; the disk layer is a thin collector.
# ═══════════════════════════════════════════════════════════════════════════

#: The canonical 12-stage production order (must match batch_mode.STAGES).
CANONICAL_STAGES = (
    "research", "creative-strategy", "script-lyrics", "music",
    "continuity-bible", "storyboard", "image-keyframes", "video-generation",
    "qc-retakes", "assembly", "final-qc", "delivery",
)

#: Every field a published stage entry must carry (SPEC 8.6). ``validate_registry``
#: refuses any required stage missing one of these.
REQUIRED_REGISTRY_FIELDS = (
    "prerequisites", "worker_role", "entrypoint", "idempotency",
    "output_producer", "qc_producer", "required_evidence", "approval_policy",
    "completion_proof", "recovery_entrypoint", "next_action_event",
)


def _stage(prereqs, worker, entrypoint, idem, out_prod, qc_prod, evidence,
           approval, completion, recovery, wake, required=True,
           artifacts=()):
    return {
        "prerequisites": list(prereqs),
        "worker_role": worker,
        "entrypoint": entrypoint,
        "idempotency": idem,
        "output_producer": out_prod,
        "qc_producer": qc_prod,
        "required_evidence": list(evidence),
        "approval_policy": approval,
        "completion_proof": completion,
        "recovery_entrypoint": recovery,
        "next_action_event": wake,
        "required": bool(required),
        "required_artifacts": list(artifacts),
    }


#: C01/F4: a published descriptor is a CONTRACT, not prose. These tokens mean
#: "someone must invent this at run time" and are refused by name.
PLACEHOLDER_TOKENS = ("…", "...", "<", ">")

#: C01/F4: the real, executable contracts behind each stage. ``script`` is
#: skill-root-relative and must resolve on disk; ``verbs`` are the tokens the
#: parser actually accepts ("" = option-only CLI, which is a real contract);
#: ``artifacts`` is the emitted output inventory the successor depends on and
#: the SAME tuple the registry publishes (no second copy to drift).
#: ``alt_scripts`` are additional real executables the runbook row may name.
STAGE_DESCRIPTORS = {
    "research": {
        "script": "scripts/core/research_engine/research.py",
        "verbs": ("",),
        "command": _stage_command("research"),
        # S75-005: the recovery command is the command that really runs.
        # research.py defines no --governed option, so naming it here made the
        # published recovery row unrunnable.
        "recovery": 'scripts/core/research_engine/research.py '
                    '--brief "$RUN/brief.json" --outdir "$RUN"',
        # S75-005: exactly the files research.render() writes unconditionally
        # (research.py 292, 305-319). receipt/claims/captures were written by
        # nothing.
        "artifacts": ("research/evidence.json", "research/manifest.json",
                      "research/bundle.json"),
    },
    "creative-strategy": {
        "script": "scripts/core/story_arc/story_arc.py",
        "verbs": ("",),
        "command": _stage_command("creative-strategy"),
        "recovery": 'scripts/core/story_arc/story_arc.py '
                    '--story "$RUN/creative/story.json"',
        "artifacts": ("creative/story.json", "creative/blueprint.json"),
    },
    "script-lyrics": {
        "script": "scripts/core/lyric_writer/lyric_writer.py",
        "verbs": ("",),
        "command": _stage_command("script-lyrics"),
        "recovery": 'scripts/core/lyric_writer/lyric_writer.py '
                    '--lyrics "$RUN/creative/lyrics.json" '
                    '--brief "$RUN/brief.json"',
        # S75-011: the lyric sheet lives at creative/lyrics.json -- the file
        # lyric_writer reads and script_approval/stage.py 83-86 requires.
        # script/lyrics.json was named by nothing that ran.
        "artifacts": ("creative/lyrics.json",),
    },
    "music": {
        "script": "scripts/core/intake_preflight/factory.py",
        "verbs": ("music", "generate"),
        "command": _stage_command("music"),
        "recovery": 'scripts/core/intake_preflight/factory.py music '
                    '--run-dir "$RUN" --owner "$OWNER" --action resume',
        "artifacts": ("music/picked-song.mp3", "song-choices/pick.json"),
        "alt_scripts": ("scripts/core/song_choices/song_choices.py",),
    },
    "continuity-bible": {
        "script": "scripts/core/character_continuity/stage.py",
        "verbs": ("check", "advance", "proven", "downstream"),
        "command": _stage_command("continuity-bible"),
        "recovery": 'scripts/core/character_continuity/stage.py advance '
                    '--run-dir "$RUN" --run-id "$RUN_ID"',
        "artifacts": ("continuity/qc-records.json", "continuity/makers.json"),
    },
    "storyboard": {
        "script": "scripts/core/intake_preflight/factory.py",
        "verbs": ("storyboard", "check"),
        "command": _stage_command("storyboard"),
        "recovery": 'scripts/core/intake_preflight/factory.py storyboard '
                    '--run-dir "$RUN" --reply "$REPLY"',
        "artifacts": ("storyboard/shot-list.json", "storyboard/contracts.json"),
        "alt_scripts": ("scripts/core/shot_planner/speaker_check/speaker_check.py",),
    },
    "image-keyframes": {
        "script": "scripts/core/kie_dispatch/kie_dispatch.py",
        "verbs": ("dispatch",),
        "command": _stage_command("image-keyframes"),
        "recovery": 'scripts/core/kie_dispatch/kie_dispatch.py dispatch '
                    '--model <image-model-id> --request "$RUN/generation/req.json" '
                    '--prompt-file "$RUN/generation/req.prompt.txt" '
                    '--save-dir "$RUN/generation" --ledger "$RUN/spend.sqlite3" '
                    '--run-id "$RUN_ID" --logical-key keyframes '
                    '--attempt-id "$ATTEMPT" --cost "$COST"',
        "artifacts": ("keyframes/manifest.json",),
    },
    "video-generation": {
        "script": "scripts/core/kie_dispatch/kie_dispatch.py",
        "verbs": ("dispatch",),
        "command": _stage_command("video-generation"),
        "recovery": 'scripts/core/kie_dispatch/kie_dispatch.py dispatch '
                    '--model <video-model-id> --request "$RUN/generation/req.json" '
                    '--prompt-file "$RUN/generation/req.prompt.txt" '
                    '--save-dir "$RUN/generation" --ledger "$RUN/spend.sqlite3" '
                    '--run-id "$RUN_ID" --logical-key video-<shot> '
                    '--attempt-id "$ATTEMPT" --cost "$COST"',
        # S75-011: video-generation wrote no file of its own (video/clips.json
        # was written by nothing). The stage's own dispatcher writes this
        # manifest for every produced clip with its sha256; the writer is
        # kie_dispatch.py, a lane-B file -- reported, not edited here.
        "artifacts": ("generation/clips-manifest.json",),
    },
    "qc-retakes": {
        "script": "scripts/core/retake_manager/retake_manager.py",
        "verbs": ("",),
        "command": _stage_command("qc-retakes"),
        "recovery": 'scripts/core/retake_manager/retake_manager.py '
                    '--request "$RUN/qc/retake-request.json"',
        # S75-011: retake_manager.py writes no file today (qc/retakes.json was
        # written by nothing). The stage's own script writes this plan listing
        # every retake with its sha256; retake_manager.py is owned by no lane
        # in this build -- reported, not edited here.
        "artifacts": ("qc/retakes-plan.json",),
    },
    "assembly": {
        "script": "scripts/core/final_assembler/assembler.py",
        "verbs": ("",),
        "command": _stage_command("assembly"),
        "recovery": 'scripts/core/final_assembler/assembler.py '
                    '"$RUN/edit/timeline.json" "$RUN/edit/ad.mp4"',
        # S75-011: the assembled master is the file this stage writes (plus its
        # own <master>.receipt.json, assembler.py 1682). edit/timeline.json is
        # an INPUT to the render, never an output of it -- the timeline is
        # written by the assembler's planning step (lane V, U-V03).
        "artifacts": ("edit/ad.mp4",),
    },
    "final-qc": {
        "script": "scripts/core/qc_gate.py",
        "verbs": ("evaluate",),
        "command": _stage_command("final-qc"),
        "recovery": 'scripts/core/qc_gate.py evaluate --run "$RUN_ID" '
                    '--stage final-qc --records "$RUN/qc/records.json" '
                    '--makers "$RUN/qc/makers.json" --required "$REQUIRED_CHECKS"',
        # S75-011: qc_gate.py writes this verdict (S75-002 part B). The old
        # final-qc/record.json was written by nothing; qc_gate.py is a lane-C
        # file -- reported, not edited here.
        "artifacts": ("qc/final-qc-verdict.json",),
    },
    "delivery": {
        # U-A13 (S75-055): the stage command is the packaging module
        # (`python3 -m delivery_package package`, U-T05). The script named here
        # stays the delivery gate's, which the recovery row and the QC record
        # still run.
        "script": "scripts/core/qc_gate.py",
        "verbs": ("package", "evaluate"),
        "command": _stage_command("delivery"),
        "recovery": 'scripts/core/qc_gate.py evaluate --run "$RUN_ID" '
                    '--stage delivery --records "$RUN/qc/records.json" '
                    '--makers "$RUN/qc/makers.json" --required "$REQUIRED_CHECKS"',
        # U-A13 (S75-055): the twelve numbered package slots -- the exact file
        # names `delivery_package.contract.PACKAGE_ITEMS` verifies (U-T05's
        # list). delivery/receipts.json was written by nothing; the hand-written
        # receipt is no longer declared.
        "artifacts": (
            "delivery/01 - Full Song.mp3",
            "delivery/01 - Instrumental.mp3",
            "delivery/01 - Voice Only.mp3",
            "delivery/01 - About These Audio Files.txt",
            "delivery/02 - Character Bible.pdf",
            "delivery/02 - Character Bible Images",
            "delivery/03 - SCRIPT.pdf",
            "delivery/04 - Storyboard.pdf",
            "delivery/05 - Video Captioned.mp4",
            "delivery/05 - Video Clean.mp4",
            "delivery/06 - Clip 60s.mp4",
            "delivery/06 - Clip 90s.mp4",
            "delivery/07 - Ready-to-Post Kit.pdf",
            "delivery/08 - Cover Thumbnail.png",
            "delivery/09 - Lyric Sheet.pdf",
            "delivery/10 - Captions.srt",
            "delivery/11 - Character Images",
            "delivery/12 - Welcome Sheet.pdf",
        ),
    },
}


def _skill_root():
    """This file's skill root: core/intake_preflight/factory.py -> skill/."""
    return Path(__file__).resolve().parents[3]


#: Command prefixes that are an interpreter, not the script under contract.
_INTERPRETERS = ("python3", "python", "/opt/homebrew/bin/python3")


def _command_verb(command):
    """The declared verb token of a descriptor command: the first token after
    the script, and only when it really is a bare verb (never an option, never
    a path). ``""`` means the CLI is option/positional-only -- a real contract,
    not a missing one. One leading interpreter token (``python3``) is skipped,
    because a published command now reads ``python3 <script> <verb> ...``."""
    tokens = str(command or "").split()
    if tokens and tokens[0] in _INTERPRETERS:
        tokens = tokens[1:]
    if len(tokens) >= 2 and tokens[0] == "-m":
        # U-A13: a module invocation is ``python3 -m <module> <verb> ...`` --
        # the module plays the script's part, so the verb follows it.
        tokens = tokens[1:]
    if len(tokens) < 2:
        return ""
    tok = tokens[1]
    return tok if re.fullmatch(r"[a-z][a-z0-9-]*", tok) else ""


def _command_script(command):
    """The script path a published command actually runs. Strips one leading
    interpreter token; a command that runs no script (``python3 -c``) returns
    ``""`` -- which the runbook checks report as unresolvable, never as valid."""
    tokens = str(command or "").split()
    if not tokens:
        return ""
    if tokens[0] in _INTERPRETERS:
        if len(tokens) < 2 or tokens[1].startswith("-"):
            return ""
        return tokens[1]
    return tokens[0]


def _command_module(command):
    """The module a ``python3 -m <module>`` command runs, else ``""``.

    U-A13 (S75-055): the delivery and lip-sync rows are module invocations, so
    there is no script path for ``_command_script`` to return; the module is
    the thing that must resolve under ``scripts/core``.
    """
    tokens = str(command or "").split()
    if len(tokens) >= 3 and tokens[0] in _INTERPRETERS and tokens[1] == "-m":
        return tokens[2]
    return ""


#: S75-005: how long one stage script's ``--help`` probe may take before the
#: script is reported by name rather than left unproven.
HELP_PROBE_TIMEOUT_S = 30


def _help_problems(stage, d, root):
    """S75-005: the script a descriptor hands out must answer ``--help``.

    ``python3 -B <script> --help`` exiting 0 is the minimum proof that the
    published command runs a real argument parser -- the check S75-005 asks
    for. An unknown-option check would need a ``build_parser()`` inside the
    script itself, and only the lane that owns that script may add one.
    Nothing else runs: no run dir is created, no network, no provider. The
    proof is the parser's own usage text on stdout: a script that merely
    exits 0 (an empty file, a JSON document, any module with no parser)
    answers nothing and is refused. A script that does not resolve on disk
    is already named by the caller, so it is skipped here rather than
    reported twice.
    """
    script = str((d or {}).get("script") or "")
    if not script:
        return []
    path = root / script
    if not path.is_file():
        return []
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(path), "--help"],
            cwd=str(root), capture_output=True, text=True,
            timeout=HELP_PROBE_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        return ["stage %r script %r could not be probed with --help: %s"
                % (stage, script, str(exc)[:200])]
    detail = (proc.stderr or proc.stdout or "").strip().splitlines()
    if proc.returncode != 0:
        return ["stage %r script %r does not answer --help (exit %d)%s"
                % (stage, script, proc.returncode,
                   ": %s" % detail[-1][:200] if detail else "")]
    if not any(line.lstrip().lower().startswith("usage:") for line in detail):
        return ["stage %r script %r does not answer --help (exit 0 with no usage text)"
                % (stage, script)]
    return []


def _descriptor_problems(skill_root=None, help_probe=False):
    """F4 named checks over the descriptors themselves. Each problem names the
    stage, the field and the reason -- never a bare False.

    ``help_probe`` adds the S75-005 check: every stage's script is asked for
    its own ``--help``. It is off by default because ``next`` validates the
    registry on every call and a probe is a real subprocess; the contract test
    turns it on for all twelve stages, which is where it belongs.
    """
    root = _skill_root() if skill_root is None else Path(skill_root)
    problems = []
    for stage in CANONICAL_STAGES:
        d = STAGE_DESCRIPTORS.get(stage)
        if not isinstance(d, dict):
            problems.append("stage %r has no descriptor contract" % stage)
            continue
        for field in ("script", "command", "recovery", "artifacts"):
            if not d.get(field):
                problems.append("stage %r descriptor missing %r" % (stage, field))
        for field in ("command", "recovery"):
            text = str(d.get(field) or "")
            # ``<...>`` is only allowed as a RUNTIME INPUT slot (ids, costs);
            # the script path itself never carries one.
            head = text.split()[0] if text.split() else ""
            if any(t in head for t in PLACEHOLDER_TOKENS):
                problems.append("stage %r %s script is a placeholder: %r"
                                % (stage, field, head))
        for field in ("script",):
            head = str(d.get(field) or "")
            if any(t in head for t in PLACEHOLDER_TOKENS):
                problems.append("stage %r script is a placeholder: %r"
                                % (stage, head))
            elif not (root / head).is_file():
                problems.append("stage %r script does not resolve on disk: %r"
                                % (stage, head))
        for field in ("command", "recovery"):
            verb = _command_verb(d.get(field))
            if verb not in tuple(d.get("verbs") or ()):
                problems.append("stage %r %s verb %r is not declared (supported: %s)"
                                % (stage, field, verb,
                                   ", ".join(repr(v) for v in (d.get("verbs") or ()))
                                   or "none"))
        arts = tuple(d.get("artifacts") or ())
        if not arts:
            problems.append("stage %r declares no emitted output inventory" % stage)
        elif len(set(arts)) != len(arts):
            problems.append("stage %r output inventory has duplicates" % stage)
        if help_probe:
            problems.extend(_help_problems(stage, d, root))
    return problems


def _evidence_contract_problems(stage, entry, descriptor):
    """C01F4-evidence: the published evidence fields are one contract with
    the descriptor artifacts -- a row naming evidence the descriptors do
    not emit is refused by name, never left to drift silently."""
    problems = []
    want = tuple((descriptor or {}).get("artifacts") or ())
    if entry.get("output_producer") and entry.get("output_producer") not in want:
        problems.append("stage %r output_producer %r is not a declared "
                        "artifact (descriptor: %s)"
                        % (stage, entry.get("output_producer"),
                           ", ".join(want)))
    for ev in (entry.get("required_evidence") or []):
        if ev not in want:
            problems.append("stage %r required_evidence %r is not a declared "
                            "artifact (descriptor: %s)"
                            % (stage, ev, ", ".join(want)))
    idem = str(entry.get("idempotency") or "")
    if idem and "/" in idem:
        idem_dir = idem.split("/")[0]
        want_dirs = {a.split("/")[0] for a in want if "/" in a}
        if want_dirs and idem_dir not in want_dirs:
            problems.append("stage %r idempotency %r names a directory the "
                            "descriptor never emits (descriptor: %s)"
                            % (stage, idem, ", ".join(want)))
    return problems


def _stage_contract_problems(stage, entry):
    """F4: named reasons ONE published stage entry cannot be executed. Empty
    list == executable. Never a bare False."""
    d = STAGE_DESCRIPTORS.get(stage)
    if not isinstance(d, dict):
        return ["stage %r has no descriptor contract" % stage]
    if not isinstance(entry, dict):
        return ["stage %r has no registry entry" % stage]
    problems = []
    for field in ("entrypoint", "recovery_entrypoint"):
        text = str(entry.get(field) or "")
        head = text.split()[0] if text.split() else ""
        if not head:
            problems.append("stage %r field %r is empty" % (stage, field))
        elif any(t in head for t in PLACEHOLDER_TOKENS):
            problems.append("stage %r field %r names a placeholder script: %r"
                            % (stage, field, head))
    if entry.get("entrypoint") and \
            str(entry.get("entrypoint")) != str(d.get("command") or ""):
        problems.append("stage %r entrypoint drifted from its descriptor"
                        % stage)
    if entry.get("recovery_entrypoint") and \
            str(entry.get("recovery_entrypoint")) != str(d.get("recovery") or ""):
        problems.append("stage %r recovery_entrypoint drifted from its "
                        "descriptor" % stage)
    problems.extend(_evidence_contract_problems(stage, entry, d))
    if not tuple(entry.get("required_artifacts") or ()):
        problems.append("stage %r declares no emitted output inventory" % stage)
    return problems


#: C01: the required production order, over the EXISTING stage identities. A
#: stage is admitted only when every required predecessor ahead of it has its
#: declared artifacts on disk -- deleting a predecessor fails by name.
PRODUCTION_ORDER = CANONICAL_STAGES


def production_order_gate(run_dir, stage, registry=None, got=None):
    """(ok, reason_code, detail, missing) for C01's required production order.

    Names the FIRST predecessor whose declared artifacts are absent. An unknown
    stage is refused, never assumed. When ``got`` (stage -> raw state) is
    supplied, only predecessors the store already reports COMPLETE are checked
    -- a COMPLETE row whose artifacts are gone is the contradiction this
    refuses; a predecessor that has not run yet is already blocking upstream."""
    reg = STAGE_REGISTRY if registry is None else registry
    if stage not in PRODUCTION_ORDER:
        return (False, "PRODUCTION_ORDER_UNKNOWN_STAGE",
                "stage %r is not in the required production order" % (stage,),
                [])
    rd = Path(run_dir)
    for pred in PRODUCTION_ORDER[:PRODUCTION_ORDER.index(stage)]:
        entry = reg.get(pred) or {}
        if not entry.get("required", True):
            continue
        if got is not None and str((got or {}).get(pred)) != "COMPLETE":
            continue
        missing = [a for a in (entry.get("required_artifacts") or [])
                   if not (rd / a).exists()]
        if missing:
            return (False, "PRODUCTION_ORDER_VIOLATION",
                    "stage %r requires predecessor %r first; missing: %s"
                    % (stage, pred, ", ".join(missing)), missing)
    return True, "PRODUCTION_ORDER_OK", "", []


#: The full 12-stage registry (SPEC 8.6). Published + validated by
#: ``validate_registry``. Specialized runners are preserved (an entrypoint may
#: name a dedicated script); no stage is forced into a reconciler just to fill
#: the table. Every entrypoint/recovery command and every artifact tuple is
#: DERIVED from ``STAGE_DESCRIPTORS`` -- one contract, no second copy.
STAGE_REGISTRY = {
    # C01/F4: every entrypoint, recovery command and artifact tuple below is
    # DERIVED from STAGE_DESCRIPTORS -- one contract, nothing to drift.
    "research": _stage(
        [], "research-analyst",
        STAGE_DESCRIPTORS["research"]["command"],
        "research/<request-digest>", "research/evidence.json",
        "research/receipt.json",
        ["research/evidence.json", "research/manifest.json",
         "research/bundle.json"],
        "none", "research brief + sources on disk + independent semantic review",
        STAGE_DESCRIPTORS["research"]["recovery"],
        "research-complete",
        artifacts=STAGE_DESCRIPTORS["research"]["artifacts"]),
    "creative-strategy": _stage(
        ["research"], "creative-strategist",
        STAGE_DESCRIPTORS["creative-strategy"]["command"],
        "creative/<plan-revision>", "creative/blueprint.json",
        "creative/qc-record.json",
        ["creative/story.json", "creative/blueprint.json"],
        "operator", "approved Story Beat Blueprint",
        STAGE_DESCRIPTORS["creative-strategy"]["recovery"],
        "creative-approved",
        artifacts=STAGE_DESCRIPTORS["creative-strategy"]["artifacts"]),
    "script-lyrics": _stage(
        ["creative-strategy"], "lyricist",
        STAGE_DESCRIPTORS["script-lyrics"]["command"], "creative/<plan-revision>",
        "creative/lyrics.json", "script/qc-record.json", ["creative/lyrics.json"],
        "delivered-approval", "approved lyric sheet",
        STAGE_DESCRIPTORS["script-lyrics"]["recovery"], "script-approved",
        artifacts=STAGE_DESCRIPTORS["script-lyrics"]["artifacts"]),
    "music": _stage(
        ["script-lyrics"], "music-producer",
        STAGE_DESCRIPTORS["music"]["command"],
        "music/<run-id>/<attempt-id>", "music/picked-song.mp3",
        "music/qc-records.json", ["music/picked-song.mp3", "song-choices/pick.json"],
        "delivered-approval", "picked song + independent QC PASS",
        STAGE_DESCRIPTORS["music"]["recovery"],
        "provider-completion",
        artifacts=STAGE_DESCRIPTORS["music"]["artifacts"]),
    "continuity-bible": _stage(
        ["music"], "continuity-editor",
        STAGE_DESCRIPTORS["continuity-bible"]["command"],
        "continuity/<plan-revision>", "continuity/qc-records.json",
        "continuity/qc-records.json",
        ["continuity/qc-records.json", "continuity/makers.json"],
        "none", "continuity gate PASS on declared required evidence",
        STAGE_DESCRIPTORS["continuity-bible"]["recovery"],
        "continuity-complete",
        artifacts=STAGE_DESCRIPTORS["continuity-bible"]["artifacts"]),
    "storyboard": _stage(
        ["continuity-bible"], "storyboard-artist",
        STAGE_DESCRIPTORS["storyboard"]["command"],
        "storyboard/<plan-revision>", "storyboard/shot-list.json",
        "storyboard/qc-record.json",
        ["storyboard/shot-list.json", "storyboard/contracts.json"],
        "delivered-approval", "approved shots + stills present",
        STAGE_DESCRIPTORS["storyboard"]["recovery"],
        "approval", artifacts=STAGE_DESCRIPTORS["storyboard"]["artifacts"]),
    "image-keyframes": _stage(
        ["storyboard"], "keyframe-artist",
        STAGE_DESCRIPTORS["image-keyframes"]["command"],
        "keyframes/<shot-set-digest>", "keyframes/manifest.json",
        "keyframes/qc-record.json", ["keyframes/manifest.json"],
        "none", "keyframes per approved shot",
        STAGE_DESCRIPTORS["image-keyframes"]["recovery"], "provider-completion",
        artifacts=STAGE_DESCRIPTORS["image-keyframes"]["artifacts"]),
    "video-generation": _stage(
        ["image-keyframes"], "video-generator",
        STAGE_DESCRIPTORS["video-generation"]["command"],
        "generation/<segment-set-digest>", "generation/clips-manifest.json",
        "video/qc-record.json", ["generation/clips-manifest.json"],
        "none", "all clips materialized",
        STAGE_DESCRIPTORS["video-generation"]["recovery"], "provider-completion",
        artifacts=STAGE_DESCRIPTORS["video-generation"]["artifacts"]),
    "qc-retakes": _stage(
        ["video-generation"], "qc-reviewer",
        STAGE_DESCRIPTORS["qc-retakes"]["command"], "qc/<clip-set-digest>",
        "qc/retakes-plan.json", "qc/qc-record.json", ["qc/retakes-plan.json"],
        "operator", "QC verdict recorded (retakes or accept)",
        STAGE_DESCRIPTORS["qc-retakes"]["recovery"], "qc-complete",
        required=False, artifacts=STAGE_DESCRIPTORS["qc-retakes"]["artifacts"]),
    "assembly": _stage(
        ["qc-retakes"], "editor",
        STAGE_DESCRIPTORS["assembly"]["command"],
        "edit/<timeline-digest>", "edit/ad.mp4",
        "assembly/qc-record.json", ["edit/ad.mp4"],
        "none", "assembled master on disk",
        STAGE_DESCRIPTORS["assembly"]["recovery"], "assembly-complete",
        artifacts=STAGE_DESCRIPTORS["assembly"]["artifacts"]),
    "final-qc": _stage(
        ["assembly"], "final-qc-reviewer",
        STAGE_DESCRIPTORS["final-qc"]["command"],
        "qc/<assembly-digest>", "qc/final-qc-verdict.json",
        "qc/final-qc-verdict.json", ["qc/final-qc-verdict.json"],
        "operator", "independent final QC PASS",
        STAGE_DESCRIPTORS["final-qc"]["recovery"], "final-qc-complete",
        artifacts=STAGE_DESCRIPTORS["final-qc"]["artifacts"]),
    # U-A13 (S75-055): the produced artifact and the required evidence are the
    # package items the descriptor declares -- the twelve numbered slots have
    # no single receipt any more, so the first item is the primary output and
    # every owed file is the evidence.
    "delivery": _stage(
        ["final-qc"], "delivery-agent",
        STAGE_DESCRIPTORS["delivery"]["command"],
        "delivery/<run-id>", STAGE_DESCRIPTORS["delivery"]["artifacts"][0],
        "delivery/qc-record.json",
        list(STAGE_DESCRIPTORS["delivery"]["artifacts"]),
        "none", "successful destination delivery receipts",
        STAGE_DESCRIPTORS["delivery"]["recovery"], "delivery-complete",
        artifacts=STAGE_DESCRIPTORS["delivery"]["artifacts"]),
}


def validate_registry(registry=None, skill_root=None, runbook_rows=None,
                      help_probe=False):
    """Validate the published 12-stage registry (SPEC 8.6). Returns a list of
    problems; empty list == valid. Checks: all 12 canonical stages present,
    no extras, every required stage carries every required field non-empty,
    and -- C01/F4 -- every stage's descriptor names a REAL script on disk with
    a DECLARED verb and a non-empty output inventory that matches the entry it
    publishes. When ``runbook_rows`` is supplied, the normal ``next`` row and
    the continuation registry must name the same executable, so the two paths
    cannot disagree. Every problem names the stage and the field."""
    reg = STAGE_REGISTRY if registry is None else registry
    root = _skill_root() if skill_root is None else Path(skill_root)
    problems = []
    for s in CANONICAL_STAGES:
        if s not in reg:
            problems.append("missing stage %r" % s)
    for s in reg:
        if s not in CANONICAL_STAGES:
            problems.append("unexpected stage %r" % s)
    for s in CANONICAL_STAGES:
        entry = reg.get(s)
        if not isinstance(entry, dict):
            continue
        for field in REQUIRED_REGISTRY_FIELDS:
            if field not in entry:
                problems.append("stage %r missing field %r" % (s, field))
                continue
            # prerequisites may be an empty list (the root stage has none); it
            # must still be RECORDED as a list. Every other contract field must
            # be non-empty. required_evidence is a list and must be non-empty.
            if field == "prerequisites":
                if not isinstance(entry[field], list):
                    problems.append("stage %r field %r must be a list"
                                    % (s, field))
                continue
            if not entry[field]:
                problems.append("stage %r empty field %r" % (s, field))
        # F4: the descriptor contract -- a placeholder verb or a missing
        # contract fails HERE, by name, never silently at run time.
        d = STAGE_DESCRIPTORS.get(s) or {}
        if not d:
            problems.append("stage %r has no descriptor contract" % s)
            continue
        for field in ("entrypoint", "recovery_entrypoint"):
            text = str(entry.get(field) or "")
            head = text.split()[0] if text.split() else ""
            if any(t in head for t in PLACEHOLDER_TOKENS):
                problems.append("stage %r field %r names a placeholder "
                                "script: %r" % (s, field, head))
        if entry.get("entrypoint") and \
                str(entry.get("entrypoint")) != str(d.get("command") or ""):
            problems.append("stage %r entrypoint drifted from its descriptor"
                            % s)
        if entry.get("recovery_entrypoint") and \
                str(entry.get("recovery_entrypoint")) != str(d.get("recovery") or ""):
            problems.append("stage %r recovery_entrypoint drifted from its "
                            "descriptor" % s)
        arts = tuple(entry.get("required_artifacts") or ())
        want = tuple(d.get("artifacts") or ())
        if not arts:
            problems.append("stage %r declares no emitted output inventory" % s)
        elif arts != want:
            problems.append("stage %r output inventory %r != descriptor %r"
                            % (s, arts, want))
        problems.extend(_evidence_contract_problems(s, entry, d))
    problems.extend(_descriptor_problems(root, help_probe=help_probe))
    if runbook_rows:
        for s, row in sorted(runbook_rows.items()):
            cmd = str((row or {}).get("command") or "")
            head = _command_script(cmd)
            module = _command_module(cmd)
            if not head and not module:
                # An addition row may legitimately be an inline `python3 -c`
                # probe; a CANONICAL stage row never may.
                if s not in STAGE_DESCRIPTORS:
                    continue
                problems.append("runbook row %r has no resolvable script" % s)
                continue
            if module:
                # U-A13: a module row (python3 -m <module>) has no script path;
                # the module it runs must still resolve under scripts/core.
                mod_path = root / "scripts" / "core" / module.replace(".", "/")
                if not (mod_path.is_dir()
                        or mod_path.with_suffix(".py").is_file()):
                    problems.append("runbook row %r module %r does not resolve "
                                    "on disk" % (s, module))
                continue
            if any(t in head for t in PLACEHOLDER_TOKENS):
                problems.append("runbook row %r names a placeholder script: %r"
                                % (s, head))
                continue
            if not (root / head).is_file():
                problems.append("runbook row %r script does not resolve on "
                                "disk: %r" % (s, head))
            d = STAGE_DESCRIPTORS.get(s)
            if not d:
                continue      # clips/trailers/platform-fit/agnes rows: additions
            allowed = {str(d.get("script") or "")} | set(d.get("alt_scripts") or ())
            if head not in allowed:
                problems.append("runbook row %r names %r, not the registry "
                                "contract %r" % (s, head, d.get("script")))
    return problems


# ── Lifecycle taxonomy (SPEC 8.1): 9 distinct conditions ───────────────────
#: Canonical lifecycle states a run/stage can be in. Distinct, never conflated.
LIFECYCLE_STATES = (
    "ready", "running", "waiting-for-provider", "waiting-for-delivered-approval",
    "retryable-failure", "actionable-external-blocked", "parked-by-policy",
    "canceled", "complete",
)

#: Migration map: stable raw store state name -> canonical lifecycle. Existing
#: stable names are preserved; nothing here renames a persisted state.
STATE_MIGRATION = {
    "NOT_STARTED": "ready",
    "READY": "ready",
    "RUNNING": "running",
    "QC": "running",
    "WAITING_PROVIDER": "waiting-for-provider",
    "WAITING_APPROVAL": "waiting-for-delivered-approval",
    "FAILED_RETRYABLE": "retryable-failure",
    "FAILED_BLOCKED": "actionable-external-blocked",
    "PARKED": "parked-by-policy",
    "CANCELED": "canceled",
    "COMPLETE": "complete",
    "STALE": "ready",
}

#: For a non-runnable lifecycle, the event that wakes it. ``None`` means only a
#: human/policy action can wake it (never an automatic continuation).
WAKE_EVENT = {
    "ready": "dispatch",
    "running": "worker-progress",
    "waiting-for-provider": "provider-completion",
    "waiting-for-delivered-approval": "approval",
    "retryable-failure": "retry-authorized",
    "actionable-external-blocked": None,
    "parked-by-policy": None,
    "canceled": None,
    "complete": None,
}

#: Terminal lifecycle states: a stage in one of these never auto-continues.
TERMINAL_LIFECYCLE = frozenset({"complete", "canceled", "parked-by-policy"})


def classify(raw_state):
    """Canonical lifecycle for a raw stored state name. Unknown -> None."""
    if raw_state is None:
        return "ready"
    return STATE_MIGRATION.get(str(raw_state))


def why_not_runnable(lifecycle):
    """(reason, wake_event): why a stage is not runnable now and what wakes it."""
    wake = WAKE_EVENT.get(lifecycle)
    if lifecycle == "ready":
        return ("ready to dispatch", "dispatch")
    if lifecycle == "running":
        return ("a worker holds it", "worker-progress")
    if lifecycle == "waiting-for-provider":
        return ("waiting on a provider job", "provider-completion")
    if lifecycle == "waiting-for-delivered-approval":
        return ("waiting on a delivered approval", "approval")
    if lifecycle == "retryable-failure":
        return ("retryable failure awaiting authorization", "retry-authorized")
    if lifecycle == "actionable-external-blocked":
        return ("blocked on an external cause a human must clear", None)
    if lifecycle == "parked-by-policy":
        return ("parked by explicit policy/user action", None)
    if lifecycle == "canceled":
        return ("canceled", None)
    if lifecycle == "complete":
        return ("complete", None)
    return ("unknown state", None)


def select_next_action(got, stages=None, registry=None):
    """Select the next eligible action over a state dict (SPEC 8.1 / D02/D03).

    ``got`` maps stage -> raw state. Returns a decision dict. CRUCIALLY it
    distinguishes ``exhausted`` (no runnable action -- e.g. all parked, all
    failed, empty, mixed terminal) from true completion. ``all_complete`` is
    only True when every stage's lifecycle is ``complete``; the caller must
    still pass the strict ``evaluate_completion`` gate before reporting
    delivered. An empty run is never ``all_complete``."""
    order = list(stages) if stages is not None else list(CANONICAL_STAGES)
    states = {s: classify(got.get(s)) for s in order}
    not_runnable = []
    next_stage = None
    verdict = "exhausted"
    wake = None
    for s in order:
        lc = states[s]
        if lc == "complete":
            continue
        reason, w = why_not_runnable(lc)
        if lc in ("ready", "retryable-failure", "running"):
            next_stage = s
            verdict = "runnable"
            wake = "dispatch"
            break
        if lc in ("waiting-for-provider", "waiting-for-delivered-approval"):
            next_stage = s
            verdict = "waiting"
            wake = w
            break
        # parked / canceled / actionable-blocked: fail closed, do NOT skip to a
        # later stage (a blocked required stage is never permission downstream).
        not_runnable.append({"stage": s, "state": lc, "reason": reason,
                             "wake_event": w})
        verdict = "exhausted"
        break
    else:
        # loop completed without break: every stage is complete (or order empty)
        verdict = "exhausted"
    all_complete = bool(order) and all(states[s] == "complete" for s in order)
    # collect remaining stuck reasons for the report (mixed terminal states)
    if verdict == "exhausted":
        for s in order:
            lc = states[s]
            if lc != "complete":
                reason, w = why_not_runnable(lc)
                if not any(n["stage"] == s for n in not_runnable):
                    not_runnable.append({"stage": s, "state": lc,
                                         "reason": reason, "wake_event": w})
    return {
        "verdict": verdict,
        "next_stage": next_stage,
        "wake_event": wake,
        "all_complete": all_complete,
        "stage_states": states,
        "not_runnable": not_runnable,
        "required": [s for s in order
                     if (registry or STAGE_REGISTRY).get(s, {}).get("required", True)],
        "optional": [s for s in order
                     if not (registry or STAGE_REGISTRY).get(s, {}).get("required", True)],
    }


def _decide_completion(ev):
    """Pure strict-completion decision (SPEC 8.1). ``(delivered, report)``.

    True delivery requires: every required stage complete, a skipped optional
    stage carries a documented scope reason, current approvals, an INDEPENDENT
    final QC PASS, all required artifacts present/reachable, and successful
    destination delivery receipts. all-parked / all-failed / empty / mixed
    terminal runs never satisfy this. Reasons are preserved per stage."""
    reasons = []
    required = list(ev.get("required") or [])
    states = ev.get("stage_states") or {}
    if not required:
        reasons.append("empty-run: no required stages declared")
    for s in required:
        if states.get(s) != "complete":
            reasons.append("required stage %s is %s, not complete"
                           % (s, states.get(s)))
    for s in (ev.get("optional") or []):
        if states.get(s) != "complete":
            if not (ev.get("skipped_optional_reasons") or {}).get(s):
                reasons.append("optional stage %s skipped without a documented "
                               "scope reason" % s)
    if not ev.get("approvals_current"):
        reasons.append("approvals not current")
    if not ev.get("final_qc_independent_pass"):
        reasons.append("independent final QC not PASS")
    if not ev.get("artifacts_present"):
        reasons.append("required artifacts missing or unreachable")
    if not ev.get("delivery_receipts_ok"):
        reasons.append("destination delivery receipts not all successful")
    delivered = not reasons
    return delivered, {"delivered": delivered, "reasons": reasons,
                       "stage_states": states,
                       "required": required, "optional": ev.get("optional") or []}


def _destination_key(value):
    """Total, type-safe identity for one delivery-receipt destination.

    Destinations are normally strings, but a receipt read off disk can carry
    None (or any other type) and that must be reported as a malformed receipt,
    never raised as a comparison error. The key is always a comparable,
    hashable ``(rank, text)`` pair; the original value is what gets reported.
    """
    try:
        return (0, json.dumps(value, sort_keys=True))
    except (TypeError, ValueError):
        return (1, repr(value))


def _collect_completion_evidence(run_dir, got, stages=None, registry=None):
    """Gather the strict-completion facts from a run dir (controlled fixtures).

    Reads concrete files so tests can build fixture runs: approvals, an
    independent final-QC record, per-stage required artifacts, and delivery
    receipts."""
    order = list(stages) if stages is not None else list(CANONICAL_STAGES)
    reg = STAGE_REGISTRY if registry is None else registry
    rd = Path(run_dir)
    states = {s: classify(got.get(s)) for s in order}
    required = [s for s in order if reg.get(s, {}).get("required", True)]
    optional = [s for s in order if not reg.get(s, {}).get("required", True)]

    # Existing artifact decisions and legal stage history are the source of
    # authority. The unwritten legacy cache can restrict them, never grant it.
    try:
        import production_process
        approval_projection = production_process.inspect_completion_approvals(rd)
        approvals_current = approval_projection.get("ok") is True
    except (ImportError, OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        approval_projection = {"ok": False, "reason_code": "PRODUCTION_COMPLETION_APPROVALS_UNAVAILABLE",
                               "detail": str(exc)}
        approvals_current = False

    # independent final QC: with a gate key the proof is the SEALED CHAIN
    # through delivery (S75-002) — a hand-written verdict file cannot make it
    # pass. A run created before the gate keeps the record test, unchanged.
    final_qc_ok = None
    if _gate_keyed(rd):
        final_qc_ok = _gate_verify(rd, "delivery") is None
    if final_qc_ok is None:
        # a record whose producer is a dedicated final-QC reviewer, gate PASS.
        # A stage's own output never counts as final QC.
        # S75-011: the declared final-qc artifact is qc/final-qc-verdict.json
        # (the file qc_gate.py writes); final-qc/record.json was written by
        # nothing.
        fq = _read_json(rd / "qc" / "final-qc-verdict.json", {}) or {}
        fq_producer = str(fq.get("producer") or "")
        final_qc_ok = (fq.get("gate") == "PASS"
                       and fq_producer == reg.get("final-qc", {}).get("qc_producer",
                                                                     "final-qc-reviewer"))

    # required artifacts present and reachable (non-empty files).
    missing = []
    for s in required:
        for rel in reg.get(s, {}).get("required_artifacts", []):
            p = rd / rel
            try:
                present = p.is_file() and p.stat().st_size > 0
                if not present and p.is_dir():
                    # U-A13: two delivery slots are image SETS (directories of
                    # separate files), so a non-empty directory is present.
                    present = any(q.is_file() and q.stat().st_size > 0
                                  for q in p.iterdir())
                if not present:
                    missing.append(rel)
            except OSError:
                missing.append(rel)
    artifacts_present = not missing

    # destination delivery receipts: all destinations delivered successfully.
    # S75-011: the declared delivery artifact is delivery/delivery-receipt.json
    # (the delivery modules' merged receipt); U-A13 settles the destination-list
    # reader against that file's real shape, so it keeps its current path here.
    receipts = _read_json_list(rd / "delivery" / "receipts.json", required=False)
    rows = [r for r in receipts if isinstance(r, dict)]
    dests = [r.get("destination") for r in rows]
    # The same destination twice is not a successful delivery set: it means a
    # receipt was written more than once, which is the duplicate-send defect
    # this evidence check exists to catch. Recurrence alone is not enough —
    # two DIFFERENT destinations delivered once each is the healthy shape.
    # Counting is over the normalised key so any mix of destination types
    # (str, None, int, dict) is reported without a comparison error; the
    # values reported are the originals, in key order, and stay JSON-safe.
    keys = [_destination_key(d) for d in dests]
    duplicate_destinations = []
    seen = set()
    for value, key in sorted(zip(dests, keys), key=lambda pair: pair[1]):
        if key in seen:
            continue
        seen.add(key)
        if keys.count(key) > 1:
            duplicate_destinations.append(value)
    delivery_ok = (bool(rows)
                   and all(r.get("status") == "delivered" for r in rows)
                   and not duplicate_destinations)

    return {
        "required": required,
        "optional": optional,
        "stage_states": states,
        "skipped_optional_reasons": (_read_json(rd / "control" / "skip-reasons.json", {}) or {}),
        "approvals_current": approvals_current,
        "approval_projection": approval_projection,
        "final_qc_independent_pass": final_qc_ok,
        "artifacts_present": artifacts_present,
        "missing_artifacts": missing,
        "delivery_receipts_ok": delivery_ok,
        "duplicate_destinations": duplicate_destinations,
    }


def evaluate_completion(run_dir, got, stages=None, registry=None, evidence=None):
    """(delivered, report): the strict delivered verdict (SPEC 8.1 / D03).

    Never reports delivered for all-parked, all-failed, empty, or mixed
    terminal runs. ``evidence`` overrides the disk collector (for pure tests)."""
    if evidence is None:
        evidence = _collect_completion_evidence(run_dir, got, stages, registry)
    return _decide_completion(evidence)


# ── Event-driven continuation controller (SPEC 8.1 / D02) ─────────────────
#: The durable continuation queue lives beside the state store. Every accepted
#: event enqueues the next eligible action here so the run advances without an
#: agent remembering to call ``next``.
_CONTINUATION_QUEUE = "continuation-queue.json"

#: Event kinds the controller accepts (approval, provider completion, QC,
#: recovery, restart/user revision). Each maps to the lifecycle it wakes.
EVENT_KINDS = ("approval", "provider-completion", "qc", "recovery",
               "restart", "user-revision")


def resolved_run_id(run_dir, run_id=None):
    """(run_id, problem): the store's recorded identity wins over the folder name.

    A directory is a LOCATOR, never an identity (F14): a renamed run folder must
    still target the run the store recorded, and a folder name that matches a
    different run must never retarget it. An explicit id must be one the store
    knows. Returns ``(None, reason)`` when identity cannot be resolved
    unambiguously; the caller refuses rather than inventing a name.
    """
    ids = []
    db = Path(run_dir) / "control" / "state.sqlite3"
    if db.exists():
        try:
            con = _ro_connect(db, timeout=10)
            try:
                ids = sorted({str(r[0]) for r in con.execute(
                    "SELECT DISTINCT run_id FROM stages")})
            finally:
                con.close()
        except sqlite3.DatabaseError:
            return None, "state-unreadable"
    if run_id is not None and str(run_id):
        if ids and str(run_id) not in ids:
            return None, "run-id-unknown"
        return str(run_id), None
    if len(ids) == 1:
        return ids[0], None
    if not ids:
        return None, "run-id-empty"
    return None, "run-id-ambiguous"


def continuation_enqueue(run_dir, event, run_id=None, stages=None,
                         registry=None, evidence=None, got=None):
    """Event-driven continuation (SPEC 8.1 / D02): compute THIS run's next
    eligible action and enqueue it to ``control/continuation-queue.json``.

    Called on approval / provider-completion / QC / recovery / restart, it
    records the next action durably so a successful event auto-continues the
    correct run. The run id comes from the store, never the folder name; an
    unresolved identity RAISES instead of targeting an arbitrary run. Returns
    the enqueued action record (never a bare instruction string for a runnable
    stage)."""
    rd = Path(run_dir)
    run_id, problem = resolved_run_id(rd, run_id)
    if problem is not None:
        raise ValueError("%s: %s" % (problem, rd))
    if got is None:
        got = {}
        db = rd / "control" / "state.sqlite3"
        if db.exists():
            try:
                con = _ro_connect(db, timeout=10)
                try:
                    got = dict(con.execute(
                        "SELECT stage, state FROM stages WHERE run_id=?",
                        (run_id,)).fetchall())
                finally:
                    con.close()
            except sqlite3.DatabaseError:
                got = {}
    decision = select_next_action(got, stages, registry)
    action = {
        "event": event,
        "run_id": run_id,
        "verdict": decision["verdict"],
        "next_stage": decision["next_stage"],
        "wake_event": decision["wake_event"],
        "all_complete": decision["all_complete"],
        "not_runnable": decision["not_runnable"],
        "at": time.time(),
    }
    if decision["verdict"] == "runnable" and decision["next_stage"]:
        admission = _admit_stage(rd, decision["next_stage"], run_id=run_id,
                                 got=got)
        action["production_process"] = admission
        action["production_admitted"] = admission["ok"]
        if admission["ok"]:
            entry = (registry or STAGE_REGISTRY).get(decision["next_stage"], {})
            contract = _stage_contract_problems(decision["next_stage"], entry)
            if contract:
                # F4: a descriptor that is not executable is not an entrypoint.
                # The continuation path refuses by name instead of handing out
                # a command no parser accepts.
                action["verdict"] = "waiting"
                action["reason_code"] = "REGISTRY_CONTRACT_INVALID"
                action["contract_problems"] = contract
                action["entrypoint"] = None
                action["wake_event"] = "governed-stage-ready"
            else:
                action["entrypoint"] = entry.get("entrypoint")
                action["idempotency"] = entry.get("idempotency")
        else:
            action["verdict"] = "waiting"
            action["reason_code"] = admission["reason_code"]
            action["entrypoint"] = None
            action["wake_event"] = "governed-stage-ready"
    if decision["verdict"] == "exhausted" and decision["all_complete"]:
        delivered, report = evaluate_completion(rd, got, stages, registry,
                                                evidence=evidence)
        action["delivered"] = delivered
        action["completion_report"] = report
    # Durable append to the continuation queue, under an exclusive lock so two
    # events landing at once never lose each other's write (S75-023). A queue
    # that exists but does not parse is preserved under a corrupt-<epoch> name,
    # never silently replaced; a write that fails is loud and says so on the
    # returned action instead of pretending the write happened.
    qdir = rd / "control"
    qpath = qdir / _CONTINUATION_QUEUE
    try:
        qdir.mkdir(parents=True, exist_ok=True)
        with open(qdir / "continuation-queue.lock", "a") as lock_f:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
            queue = []
            if qpath.is_file():
                try:
                    with open(qpath, encoding="utf-8") as f:
                        prev = json.load(f)
                    queue = prev if isinstance(prev, list) else []
                except (OSError, ValueError) as exc:
                    corrupt = qdir / ("continuation-queue.corrupt-%d.json"
                                      % int(time.time()))
                    os.replace(qpath, corrupt)
                    _loud("fail", "CONTINUATION_QUEUE_CORRUPT",
                          "%s: %s" % (corrupt, exc))
                    queue = []
            queue.append(action)
            queue = queue[-500:]
            tmp_path = qdir / ("." + _CONTINUATION_QUEUE + ".tmp")
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(queue, f, indent=2)
            os.replace(tmp_path, qpath)
        action["queue_persisted"] = True
    except OSError as exc:
        _loud("fail", "CONTINUATION_QUEUE_WRITE_FAILED", str(exc))
        action["queue_persisted"] = False
    return action


def drain_continuation(run_dir):
    """Read the durable continuation queue for a run (replay-safe)."""
    qpath = Path(run_dir) / "control" / _CONTINUATION_QUEUE
    try:
        with open(qpath, encoding="utf-8") as f:
            q = json.load(f)
        return q if isinstance(q, list) else []
    except (OSError, ValueError):
        return []


def _board_completion(run_dir, run_id):
    """The epic's move to done, carrying the run's completion evidence (S75-033).

    Issued at the one place a run is proven delivered (cmd_event's delivered
    branch). A chat or manual run carries no studio order, and a box with no
    workspace bound has no board: neither enqueues a move and neither says
    anything. Every field the move carries is read from the run's own records -
    cc_completion.build raises CompletionEvidenceMissing before anything is
    queued, and cc_sync refuses a done move with no registered deliverable or a
    reviewer equal to the actor. Nothing here fills a blank in.

    The board is reached, not trusted: a board that cannot be opened or that
    refuses the move locally is reported back as ``{"ok": False, ...}`` instead
    of raising, because the delivery this move describes has already happened.
    Missing completion evidence still raises -- that is a fact about the run,
    checked before the board is touched, not a fact about the board.
    """
    order = _studio_order(run_dir)
    if not order:
        return {"ok": True, "skipped": "no-studio-order"}
    workspace = (os.environ.get("CC_WORKSPACE") or "").strip()
    if not workspace:
        return {"ok": True, "skipped": "no-workspace"}
    core = Path(__file__).resolve().parents[1]
    if str(core) not in sys.path:
        sys.path.insert(0, str(core))
    import cc_completion  # noqa: PLC0415
    import cc_sync  # noqa: PLC0415
    import media_campaign_adapter  # noqa: PLC0415

    completion = cc_completion.build(str(run_dir))
    review = completion["review"]
    # ponytail: the row stays pending; flush() is the operator's switch, so a
    # down board never blocks a delivery that already happened. Wire the flush
    # into the delivery path when the board projection stops being optional.
    try:
        outbox = media_campaign_adapter.open_outbox(workspace, str(run_id))
        move = media_campaign_adapter.complete(
            outbox, str(order["order_id"]), "epic", "skill75:%s" % (run_id,),
            review["reviewer"],
            "delivered run %s: final approval revision %s over the delivered "
            "package (sha256 %s), independently reviewed by %s"
            % (run_id, completion["approval"]["revision"],
               completion["approval"].get("sha256"), review["reviewer"]),
            approval=completion["approval"], review=review)
    except (OSError, sqlite3.Error, cc_sync.BoardSyncError) as exc:
        # An unopenable outbox (a dropped mount, a full disk, a path replaced
        # by a file) and a board that refuses the move locally are both "the
        # board did not take it". Nothing was queued, so a retry cannot
        # double-queue the done move.
        return {"ok": False, "reason_code": "board-unreachable",
                "detail": "%s: %s" % (type(exc).__name__, exc)}
    return {"ok": True, "move": move}


# ── U24a: the status command, unknown errors and the 15-minute follow-up ─────

def _status_waiting(state):
    """R-ERR-5: one plain line saying what the run is waiting for, no codes."""
    asks = [d for d in (state.get("decisions") or []) if d.get("status") == "open"]
    for ask in asks:
        if ask.get("kind") == "problem":
            return str(ask.get("ask") or "A problem needs a fix.")
    for ask in sorted(asks, key=lambda d: d.get("kind") != "money"):
        return str(ask.get("ask") or "Your answer.")
    items = state.get("items") or []
    if items and all(i.get("status") == "done" for i in items):
        return "Nothing. The run is finished."
    if any(i.get("status") in ("check_failed", "retry") for i in items):
        return "Nothing. The engine is trying that part again."
    return "Nothing. The engine is working by itself."


def _status_state(run_dir):
    """STATE.json, or the same state rebuilt from ledger.jsonl; None for no run."""
    state = _read_json(Path(run_dir) / "STATE.json", None)
    if not isinstance(state, dict) or not isinstance(state.get("items"), list):
        if not (Path(run_dir) / "ledger.jsonl").exists():
            return None
        try:
            core = str(Path(__file__).resolve().parent.parent)
            if core not in sys.path:
                sys.path.insert(0, core)
            from engine import ledger  # noqa: PLC0415
            state = ledger.Ledger(run_dir).state()
        except Exception:                            # noqa: BLE001
            return None
    if not state.get("next"):
        try:
            core = str(Path(__file__).resolve().parent.parent)
            if core not in sys.path:
                sys.path.insert(0, core)
            from engine import ledger as _ld  # noqa: PLC0415
            state["next"] = _ld.next_line(state)
        except Exception:                            # noqa: BLE001
            state["next"] = ("%s of %s parts done. Nothing is needed from you right now."
                             % (state.get("done", 0), state.get("total", 0)))
    return state


def cmd_status(a):
    """status --run-dir R (R-ERR-5): where the run is, what it waits for, what comes next.

    Plain words only: no code name and no file path. Exit 0 when the run can be
    read; a missing run answers in the three plain parts and exits 1."""
    run_dir = Path(a.run_dir).expanduser().resolve()
    state = _status_state(run_dir)
    if state is None:
        sys.stdout.write(client_message("problem-run-not-found")["text"] + "\n")
        return EXIT["error"]
    lines = ["Your video: %s of %s parts done." % (state.get("done", 0), state.get("total", 0)),
             "What it is waiting for: %s" % _status_waiting(state),
             "What the engine will do next: %s" % state.get("next", "")]
    sys.stdout.write("\n".join(lines) + "\n")
    return EXIT["ok"]


TROUBLE_WAIT_S = 15 * 60
TROUBLE_FILE = ("control", "client-trouble.json")
OPERATOR_REPORT = "operator-report.jsonl"
CLIENT_NOTICES = ("control", "client-notices.jsonl")
_LADDER_ROADS = ("send the same request again", "a different writer rewrites it",
                 "the other maker", "split it in two", "the other video model",
                 "wait 15 minutes, then start again from step 2")
STUCK_STATUSES = ("todo", "writing", "ready", "sending", "sent", "landed",
                  "check_failed", "retry", "waiting_client")


def _jsonl_append(path, row):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def _trouble_path(run_dir):
    return Path(run_dir).joinpath(*TROUBLE_FILE)


def _trouble_load(run_dir):
    doc = _read_json(_trouble_path(run_dir), {})
    rows = doc.get("troubles") if isinstance(doc, dict) else None
    return rows if isinstance(rows, list) else []


def _trouble_save(run_dir, troubles):
    _write_json(_trouble_path(run_dir), {"troubles": troubles})


def _run_ledger(run_dir, clock=time.time):
    core = str(Path(__file__).resolve().parent.parent)
    if core not in sys.path:
        sys.path.insert(0, core)
    from engine import ledger  # noqa: PLC0415
    return ledger, ledger.Ledger(run_dir, clock)


def _ladder_step(run, item_id):
    """R-KIE-6: the next way to make this item, recorded on its ledger line."""
    item = run.items[item_id]
    kind = item.get("kind") or "clip"
    step = int(item.get("ladder_step") or 0) + 1
    if step > len(_LADDER_ROADS):          # last rung: wait, then back to step 2
        step = 2
    road = _LADDER_ROADS[step - 1]
    status = item.get("status")
    if status in ("check_failed", "sending", "sent"):
        run.move(item_id, "retry")
        status = "retry"
    if status == "retry":
        run.move(item_id, "writing" if kind == "text" else "ready")
    run.note(item_id, ladder_step=step, ladder_road=road)
    return {"step": step, "road": road, "status": run.items[item_id]["status"]}


def unknown_error(run_dir, item_id, detail, code=None, clock=time.time, settings=None):
    """R-ERR-3: one error the list does not know, thrown in a run.

    The client sees the safe message with its three parts; the operator report
    and the ledger hold the raw detail and the code beside those same parts,
    and the item goes down the ladder (R-KIE-6). At minute 15, if it is still
    stuck, trouble_tick sends the follow-up message and tells the operator."""
    _ledger_mod, run = _run_ledger(run_dir, clock)
    now = float(clock())
    ladder = _ladder_step(run, item_id) if item_id in run.items else None
    plain = client_message("problem-unknown", settings=settings)
    operator = {
        "at": now, "kind": "unknown-error", "code": str(code or "problem-unknown"),
        "raw_detail": str(detail)[:2000], "item": item_id,
        "ladder_step": (ladder or {}).get("step"),
        "ladder_road": (ladder or {}).get("road"),
        "what_went_wrong": plain["what_went_wrong"],
        "what_to_do": plain["what_to_do"],
        "getting_back_on_track": plain["getting_back_on_track"],
    }
    _jsonl_append(Path(run_dir) / OPERATOR_REPORT, operator)
    if ladder is not None:
        run.log("ladder", item=item_id, step=ladder["step"], road=ladder["road"],
                code=operator["code"], detail=str(detail)[:500],
                what_went_wrong=plain["what_went_wrong"],
                what_to_do=plain["what_to_do"],
                getting_back_on_track=plain["getting_back_on_track"])
    tid = "trouble-%s" % item_id
    troubles = [t for t in _trouble_load(run_dir) if t.get("id") != tid]
    troubles.append({"id": tid, "item": item_id, "detail": str(detail)[:2000],
                     "code": operator["code"], "first_seen": now,
                     "status": "stuck", "follow_up_sent": False,
                     "operator_notified": False})
    _trouble_save(run_dir, troubles)
    return {"client_message": plain, "operator_report": operator, "ladder": ladder,
            "follow_up_at": now + TROUBLE_WAIT_S}


def trouble_tick(run_dir, clock=time.time):
    """R-ERR-3 / T04-29: minute-15 follow-up for unknown errors still stuck.

    An item that finished before minute 15 is marked fixed and sends nothing.
    One still stuck at minute 15 sends the follow-up message to the client and
    the operator notice, once each, never twice."""
    if not _trouble_path(run_dir).exists():
        return []
    now = float(clock())
    _ledger_mod, run = _run_ledger(run_dir, clock)
    follow = client_message("problem-still-stuck")
    events, troubles = [], _trouble_load(run_dir)
    for row in troubles:
        if row.get("status") != "stuck":
            continue
        item = run.items.get(row.get("item"))
        if item is None or item.get("status") not in STUCK_STATUSES:
            row["status"] = "fixed"
            continue
        if now - float(row.get("first_seen") or now) < TROUBLE_WAIT_S:
            continue
        if not row.get("follow_up_sent"):
            row["follow_up_sent"] = True
            _jsonl_append(Path(run_dir).joinpath(*CLIENT_NOTICES), {
                "at": now, "to": "client", "item": row.get("item"),
                "what_went_wrong": follow["what_went_wrong"],
                "what_to_do": follow["what_to_do"],
                "getting_back_on_track": follow["getting_back_on_track"],
                "text": follow["text"]})
            events.append({"to": "client", "message": follow, "item": row.get("item")})
        if not row.get("operator_notified"):
            row["operator_notified"] = True
            notice = {"at": now, "kind": "still-stuck", "code": "problem-still-stuck",
                      "raw_detail": row.get("detail", ""), "item": row.get("item"),
                      "what_went_wrong": follow["what_went_wrong"],
                      "what_to_do": follow["what_to_do"],
                      "getting_back_on_track": follow["getting_back_on_track"]}
            _jsonl_append(Path(run_dir) / OPERATOR_REPORT, notice)
            run.log("operator-notice", item=row.get("item"), code="problem-still-stuck")
            events.append({"to": "operator", "notice": notice, "item": row.get("item")})
    _trouble_save(run_dir, troubles)
    return events


# ── THE ENGINE (U40): the client's answers become the engine's order ─────────
#
# `control/order.json` with status "started" is the choice for the engine. It is written when
# the run starts: by questionnaire._save_order() for a chat, by studio_bridge.py for the mini
# app. From then on nobody looks at the switch for this run: with that file it finishes on the
# engine, without it on the old flow, also after a crash and when the switch moves.

ORDER_FILE = ("control", "order.json")
SHAPES = ("9:16", "16:9", "both")              # question 11, in the words the video makers read
FIRST_LOOKS = ("script", "sound", "pictures")  # what question 15 can show, as studio.js names it
PLACE_EVERY_S = 45     # a start value: one place for this much video, as in the price on the page
SINGERS = {1: ("female lead vocal", "f"), 2: ("male lead vocal", "m"),
           3: ("female and male duet vocals", None)}      # Suno has a field for one singer only
UPLOAD_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class OrderRefused(ValueError):
    """An answer that is no choice of its card. Only the client can put it right."""


def _engine_part(name):
    """One module of the engine, loaded when it is needed: a status or a chat never pays for it."""
    core = str(Path(__file__).resolve().parent.parent)
    if core not in sys.path:
        sys.path.insert(0, core)
    return importlib.import_module("engine." + name)


def _order_answers(saved, card):
    """{question: {"n", "text", "option", ... its details}} of a saved order. Every answer is held
    against the card it was given on, so none can land on another question."""
    replies, ids, said = saved.get("replies"), saved.get("reply_ids"), {}
    if not (isinstance(replies, list) and isinstance(ids, list) and len(ids) == len(replies)
            and all(isinstance(x, str) for x in ids + replies)):
        raise OrderRefused("the answers and their questions do not belong together")
    given = {qid: reply for qid, reply in zip(ids, replies) if qid and reply.strip()}
    for q in card.questions:                       # the kind of video comes first: it changes others
        if q["id"] not in given:
            continue
        head, _, more = given[q["id"]].partition("\n")
        if q["kind"] == "text":
            said[q["id"]] = {"text": given[q["id"]].strip()}
            continue
        try:
            more = json.loads(more) if more.strip() else {}
        except (ValueError, RecursionError):
            more = None
        if not isinstance(more, dict):
            raise OrderRefused("%s: its details can not be read" % q["id"])
        if q["kind"] == "two-part":
            said[q["id"]] = more
            continue
        found, options = re.fullmatch(r"\s*(\d+)\.\s+(.+?)\s*", head), card.options_for(q, said)
        n = int(found[1]) if found else 0
        if not 0 < n <= len(options) or options[n - 1]["text"] != found[2]:
            raise OrderRefused("%s: %r is no choice of this card" % (q["id"], head[:80]))
        said[q["id"]] = dict(more, n=n, text=found[2], option=options[n - 1])
    missing = [q["id"] for q in card.path(said) if q["id"] not in said]
    if missing or said.get("permission", {}).get("n") == 2:
        raise OrderRefused("still open: %s" % (", ".join(missing) or "the permission"))
    return said


def _sound_words(style, singer):
    """(the style box, what to keep out) for a song: the sound words of this style's own sheet, as
    many as the box holds beside the words song.py adds for a spoken part (R-SONG-1)."""
    song = _engine_part("song")
    sheet = next(doc for doc in (_load(at) for at in sorted(
        (song.SHEET_PATH.parents[1] / "music").glob("*.json"))) if doc["label"] == style)
    rules, words = song.sheet()["style_rules"], [style, singer]
    room = rules["max_chars"] - 2 - max(map(len, rules["spoken_phrases"].values()))
    for piece in re.split(r"[,;]\s+", sheet["style_parts"][0].rstrip(".")):
        if (len(", ".join(words + [piece])) <= room and not re.search(r"[()]|^no ", piece)
                and piece.lower() != style.lower() and not song.check_style(piece + ", " + style)):
            words.append(piece)
    return ", ".join(words), sheet["negative_tags"]


def _title(offer):
    """The name in front of the offer, the same way the end card finds it (polish.py); with only a
    link there, the name of the page."""
    from urllib.parse import urlsplit                            # noqa: PLC0415
    name = re.split(r"[.,:;!?\n](?:\s|$)|\s-\s", offer)[0].strip()
    if re.match(r"(?i)https?://|www\.", name):
        name = re.sub(r"(?i)^www\.", "", urlsplit(
            name if "://" in name else "https://" + name).hostname or name)
    return name if len(name) <= 60 else name[:60].rsplit(" ", 1)[0]


def _character_voices(said, rows):
    """{name: voice id} for a TV drama. "Voice 2" is the voice of the model list whose label has the
    most of that choice's own words in it. Two people never share one (R-SCORE-2), so of a voice that
    was picked twice only the first counts, and tv_drama.py finds the other person one."""
    voice, tv, out = said["voice"], _engine_part("tv_drama"), {}
    listed, taken = tv.voice_model(), set()
    options = said["voice"]["options"]
    for row, n in zip(rows, voice.get("voices") or [voice["n"]]):
        if not (type(n) is int and 0 < n <= len(options)):
            raise OrderRefused("voice: %r is no choice of this card" % (n,))
        wanted = set(re.findall(r"[a-z]{4,}", options[n - 1]["detail"].lower())) - {"voice"}
        best = max(listed["voices"], key=lambda one: len(wanted & set(re.findall(
            r"[a-z]+", listed["labels"].get(one, "").lower()))))
        if row.get("name") and best not in taken:
            taken.add(best)
            out.update({row["name"]: best, row["name"].upper(): best})
    return out


def _spend_limit(order, asked, multiplier):
    """The most this run may cost without a question (question 16). "Leave as shown" is the estimate
    of R-PRICE-1 with the card's own share on top, which is the number the page has shown. With no
    amount from the client, or no price to work one out from, the card has said that we ask before
    we spend: a limit of nothing does that."""
    if type(asked) in (int, float) and 0 < asked < 10 ** 6:
        return float(asked)
    if asked == "recommended":
        from types import SimpleNamespace                        # noqa: PLC0415
        items = {i["id"]: i for i in _engine_part("planner").items(order)
                 if not (order.get("episode_after") and i["kind"] == "picture")}     # it has them
        usd = _engine_part("timings").price(
            SimpleNamespace(order=order, items=items),
            order["length_s"] * (2 if order["shape"] == "both" else 1))["usd"]
        if usd:
            # half a cent goes up, as on the page: the limit is the number the client was shown
            return float((Decimal(str(usd)) * Decimal(str(multiplier))).quantize(Decimal("0.01"), ROUND_HALF_UP))
    return 0.0


def engine_order(run_dir, saved=None, studio=None):
    """The engine's order (engine/planner.py) from the answers the client locked in: the one place
    where that is done, for a chat and for the mini app. Nothing is written here.

    question              in the order                            who reads it
    video_kind            video                                   planner.py and every part after it
    offer, link, action   answers; title                          story.py, polish.py, deliver.py,
                                                                  song.py, tv_drama.py
    audience, look        answers                                 story.py
    story_source          answers with the client's own words;    story.py; planner.py
                          episode_after
    who_stars             star_photos, product_photos, answers    reference_planner.py, pauses.py
    characters            characters, people, answers             planner.py, reference_planner.py
    length                length_s, places                        planner.py, song.py, tv_drama.py
    shape                 shape                                   the video parts
    sound                 song.style, song.negative_tags;         song.py; tv_drama.py
                          a TV drama: music, score_style
    voice                 song.vocal_gender; a TV drama: voices   song.py; tv_drama.py
    quality               quality, takes_per_clip, quick_test,    ladder.py, reference_planner.py,
                          longest_clip_s, picture_maker, for      planner.py, quick_test.py,
                          another maker video_model, resolution   pictures.py, the video parts
    checkpoints           see                                     planner.py, decisions.py
    deliverables          deliverables, spend_limit_usd           deliver.py, ladder.py, pauses.py
    permission            nothing: "Not yet" is no order
    where                 answers: no part places captions by it
    Not asked: takes_per_request (the model list), products, profile (roads.py).

    `saved` is what control/order.json holds and `studio` what control/studio-order.json holds;
    without them both are read from the run. OrderRefused: only the client can put it right."""
    from types import SimpleNamespace                            # noqa: PLC0415
    planner = _engine_part("planner")                            # puts scripts/core on the path
    from choice_card.intake_card import questionnaire            # noqa: PLC0415
    run = Path(run_dir)
    saved = saved or _read_json(run.joinpath(*ORDER_FILE), {})
    studio = studio or _studio_order(run) or {}
    chat = next(filter(None, (_read_json(run / at, {}) for at in (      # a chat keeps its own words
        "control/intake-session.json", "intake-session.json"))), {})
    card = questionnaire.Questionnaire(chat.get("questions") or questionnaire.load_questions(),
                                       {"ultra_priced": True, "own_plan_ready": True})
    said = _order_answers(saved, card)
    said["voice"]["options"] = card.options_for(card.by_id["voice"], said)

    def texts(rows):
        return [str(one).strip() for one in rows or () if str(one).strip()]

    def photos(rows):
        """Where the bridge has put them. One that never came, or that the client only spoke of (a chat
        takes no photo), keeps the place it should have, with the ending an upload needs: then pauses.py
        asks the client for it, and no face is made up in silence."""
        here = {one["upload_id"]: one["path"] for one in studio.get("uploads") or ()}
        ids = [one for one in texts(rows) if UPLOAD_ID.fullmatch(one)]
        return [here.get(one) or "intake/uploads/%s.jpg" % one for one in ids]

    tv, seconds = said["video_kind"]["n"] == 2, said["length"]["option"]["seconds"]
    ladder = _engine_part("ladder")
    version, level = next((version, m) for version in (ladder.CARD_VERSION, ladder.LEGACY_CARD_VERSION)
                          for m in ladder.quality_rows({"quality_card_version": version})     # a saved Ultra: the old card
                          if m["label"] == said["quality"]["text"])
    order = {"video": "tv" if tv else "music", "length_s": seconds, "quality": level["id"],
             "quality_card_version": version,
             "takes_per_clip": level.get("takes_per_piece", 1), "characters": said["characters"]["n"],
             "places": math.ceil(seconds / PLACE_EVERY_S), "products": 1,
             "shape": SHAPES[said["shape"]["n"] - 1], "title": _title(said["offer"]["text"]),
             "profile": _engine_part("roads").profile_for()}

    tools = said["quality"].get("tools") or {}
    if tools.get("video_maker") not in (None, level["id"]):
        facts = _engine_part("video_generic").order_facts(tools["video_maker"])
        if facts is None:
            raise OrderRefused("quality: %r can not be used here" % (tools["video_maker"],))
        order.update(facts, takes_per_clip=1)
    if tools.get("picture_maker") in [c["id"] for c in card.by_id["quality"]["which_tools"][
            "picture_maker"]["choices"]]:
        order["picture_maker"] = tools["picture_maker"]
    order["longest_clip_s"] = _engine_part("cut_plan").longest_piece(SimpleNamespace(order=order))
    test = said["quality"].get("quick_test") or {}
    if test.get("on") is True:
        order["quick_test"] = {"on": True, "seconds": test.get("seconds")}

    picked, ticked = said["checkpoints"]["n"], said["checkpoints"].get("show", FIRST_LOOKS)
    order["see"] = [one for one in FIRST_LOOKS if picked == 1 or picked == 2 and one == "script"
                    or picked == 4 and one in ticked]

    rows = [{k: " ".join(str(row.get(k) or "").split()) for k in ("name", "about", "photo")}
            if isinstance(row, dict) else {} for row in (said["characters"].get("rows") or [])[
                :order["characters"]]]
    order["people"] = [{"name": row.get("name", ""), **(
        {"photo": photos([row["photo"]])[0]} if photos([row.get("photo")]) else {})} for row in rows]
    order["product_photos"] = photos(said["who_stars"].get("product_photos"))
    if said["who_stars"]["n"] > 1:
        order["star_photos"] = photos(said["who_stars"].get("star_photos")) or [
            "intake/uploads/star-photo.jpg"]

    if tv:
        order.update(music=not said["sound"]["text"].lower().startswith("no music"),
                     voices=_character_voices(said, rows), score_style="cinematic film score, %s, %s" % (
                         said["sound"]["text"].lower(), said["sound"]["option"]["detail"].lower().rstrip(".")))
    else:
        singer, gender = SINGERS[said["voice"]["n"]]
        style, keep_out = _sound_words(said["sound"]["text"], singer)
        order.update(takes_per_request=_engine_part("song").takes_per_request(), song={
            "style": style, "negative_tags": keep_out, "vocal_gender": gender})

    order["answers"] = told = {qid: said[qid]["text"] for qid in (
        "offer", "link", "audience", "action", "story_source", "who_stars", "characters", "look",
        "where", "sound", "voice") if qid in said}
    for qid in ("look", "sound"):
        told[qid] += " - " + said[qid]["option"]["detail"]
    if said["story_source"].get("story"):
        told["story_source"] += "\n" + str(said["story_source"]["story"]).strip()
    people = ["%s%s" % (row["name"].upper() or "person %d" % n, ": " + row["about"] if row["about"] else "")
              for n, row in enumerate(rows, 1) if row.get("name") or row.get("about")]
    if people:
        told["characters"] += ". Use their names just as they stand here: " + "; ".join(people)

    before = said["story_source"].get("episode_after")
    if before:                                                   # planner.py does not look whose it is
        theirs = _studio_order(run.parent / before) if UPLOAD_ID.fullmatch(str(before)) else None
        if not theirs or not studio.get("client_id") or theirs.get("client_id") != studio["client_id"]:
            raise ValueError("the episode before this one is not this client's")
        order["episode_after"] = before
    order["deliverables"] = texts(said["deliverables"].get("items"))
    order["spend_limit_usd"] = _spend_limit(order, said["deliverables"].get("spend"), next(
        part["recommended_multiplier"] for part in card.by_id["deliverables"]["parts"]
        if part["type"] == "money"))
    planner.items(order)                                         # it says so when a number is missing
    return order


def on_engine(run_dir):
    """Was this order locked in for the engine? Then it finishes there, whatever the switch says."""
    return _read_json(Path(run_dir).joinpath(*ORDER_FILE), {}).get("status") == "started"


def start_engine_run(run_dir, clock=time.time):
    """Plan the run of an order that was locked in for the engine. True when the run is the engine's.
    It may be called any number of times: a run that is planned stays as it is."""
    ledger, run = _engine_part("ledger"), Path(run_dir).expanduser().resolve()
    if not on_engine(run):
        return False
    if not (run / ledger.LEDGER).exists():
        ledger.open_run(run)       # first, so a start that dies here is finished by the next `resume`
        _engine_part("planner").plan(run, engine_order(run), clock)
    return True


# ── what the client asked to see first (question 15) ────────────────────────
#
# planner.py lets the songs, the voices and the video pieces wait for "script-ok", "sound-ok"
# and "pictures-ok", and decisions.py has the three cards. No part of the engine opens them, so
# such a run would wait for ever. first_looks() opens them: `resume` gives it a turn in front of
# every part of the engine.

MOST_SHOWN = 40        # files on one card: MAX_APPROVAL_FILES of the mini app's service
SCRIPT_TRIES = 3       # a script nobody can read is written again this often
SCRIPT_RERUNS = 2      # further writer rounds after the trouble is told, with a rest before each:
                       # a writer call costs the client's limit, so the rounds are a small fixed
                       # number, and then the item waits visibly with the trouble told
SCRIPT_REST_S = 60     # the rest between those rounds, as the engine's own rest after a break
LINE_GAP_S = 0.4       # the quiet after a spoken line, as in tv_drama.py's own example

#: shortcut: tv_drama.py asks for its script as JSON, and writers.py sends back every text with
#: curly brackets as "an empty slot". So the writer gets plain lines to fill in and they are turned
#: into that JSON here. Drop this once writers.py lets the JSON of a script through.
SCRIPT_LAYOUT = """
Answer in these plain lines and nothing else. No JSON and no curly brackets:
ACT 1
SCENE: the place, day or night
NAME (how it is said): the words that are said
Every line that is said has the name in capitals. Start a new ACT when the story turns, about every
two minutes, and a new SCENE when the place changes."""
SCRIPT_LINE = re.compile(r"([^\W\d_][\w .'’&-]{0,39}?)\s*(?:\(([^()]*)\))?\s*:\s*(\S.*)")


def _script_doc(text):
    """The writer's plain lines as the script tv_drama.py reads, or None when they are no script."""
    lines = [raw.replace("*", "").strip(" #\t") for raw in str(text).splitlines()]
    people = {said[1] for said in map(SCRIPT_LINE.fullmatch, lines)     # "TITLE: ..." is nobody's line
              if said and said[2] and said[1].isupper()}
    scenes, act = [], 1
    for line in lines:
        turn, place = re.match(r"(?i)act\s+(\w+)", line), re.match(r"(?i)scene\b[\s\d]*:\s*(.*)", line)
        said = SCRIPT_LINE.fullmatch(line)
        if turn:
            act = max(1, int(turn[1])) if turn[1].isdecimal() else act + bool(scenes)
        elif place:
            scenes.append({"heading": place[1], "act": act, "lines": []})
        elif said and said[1].isupper() and (not people or said[1] in people):
            if not scenes or scenes[-1]["lines"] and scenes[-1]["act"] != act:
                scenes.append({"heading": "", "act": act, "lines": []})
            scenes[-1]["lines"].append({"speaker": said[1], "feeling": said[2] or "naturally",
                                        "words": said[3], "gap_s": LINE_GAP_S})
    scenes = [scene for scene in scenes if scene["lines"]]
    return {"title": "", "scenes": scenes} if scenes else None


def _script_text(item):
    """The script of this item as a person reads it."""
    text = _engine_part("story")._item_text(item) or ""
    tv = _engine_part("tv_drama")
    try:
        script = tv.parse_script(text)
    except tv.ScriptError:
        return text
    return "\n\n".join("\n".join(filter(None, [scene["heading"]] + [
        "%s (%s): %s" % (line["speaker"], line["feeling"], line["words"])
        for line in scene["lines"]])) for scene in script["scenes"])


def _write_script(run, item):
    """The brief of one script, or of one that is made to fit or changed, in the plain layout."""
    tv = _engine_part("tv_drama")
    brief = item.get("brief")
    if brief:                                      # tv_drama.py has said what to cut or to add
        brief = "%s\n\nThe script now:\n%s" % (brief.partition(" Answer with the script JSON")[0], _script_text(
            {"file": run.items["voice-track"]["tv_script_file"]}))
    else:
        was = run.items[item["remakes"]] if item.get("remakes") else item.get("change_words") and {
            "file": run.items["voice-track"]["tv_script_file"]}
        brief = "Write the script of a TV-style drama of %g seconds. People talk, nobody sings. %d to %d spoken words." % (
            (run.order["length_s"],) + tv.word_bounds(run.order["length_s"]))
        if was:
            brief += ("\nThe client has read or heard the script below and wants this changed: %s\nKeep every "
                      "other line word for word.\n\n%s" % (item["change_words"], _script_text(was)))
    run.note(item["id"], brief=brief + "\n" + SCRIPT_LAYOUT, max_chars=tv.TRIM_MAX_CHARS, plain_lines=True)


def _script_alt(run, item):
    """Is there a readable script this run can go on with instead of this item?"""
    if re.fullmatch(r"script-\d+", item["id"]):
        for other in run.items.values():
            if other["id"] == item["id"] or not re.fullmatch(r"script-\d+", other["id"]):
                continue
            if other["status"] == "done" and str(other.get("file") or "").endswith(".json"):
                return True
            if other["status"] in ("landed", "checked") and str(other.get("file") or "").endswith(".txt"):
                if _script_doc(_engine_part("story")._item_text(other) or ""):
                    return True
        return False
    file = (run.items.get("voice-track") or {}).get("tv_script_file") or ""
    return str(file).endswith(".json") and Path(file).is_file()


def _script_settle(run, item):
    """An unreadable script that a readable one replaces is over: settled done, so the run can finish."""
    status = item["status"]
    if status == "landed":
        run.move(item["id"], "checked", "done")
    elif status == "check_failed":
        run.move(item["id"], "waiting_client", "done")
    elif status == "waiting_client":
        run.move(item["id"], "done")
    else:
        return False
    run.note(item["id"], error=None, script_settled=True)
    if not re.fullmatch(r"script-\d+", item["id"]):
        track = run.items.get("voice-track") or {}
        if track.get("tv_trim_item") == item["id"]:
            run.note("voice-track", tv_trim_item=None, tv_trim_invalid=True)
    return True


def _script_episode(run):
    """The moment this script trouble was first told, or None while no such trouble stands."""
    first = (getattr(run, "trouble", None) or {}).get("first")
    if first is None:
        return None
    return float(first) if any(i.get("script_trouble_first") == first for i in run.items.values()) else None


def _script_tell(run, item):
    """R-ERR-3 on the live run: the safe message in STATE.json at once, one operator line with the raw
    detail. No second Ledger (the engine holding this run would go on with its older picture, and a
    paid job could be sent twice). A kill between the lines loses nothing: the moment stands in the ledger, and
    the operator line is written unless that moment is already there."""
    ledger, now = _engine_part("ledger"), round(float(run.clock()), 3)
    first = (getattr(run, "trouble", None) or {}).get("first")
    if first is None:
        plain = client_message("problem-unknown")
        run.log("trouble", at=now, first=now,
                parts={part: plain[part] for part in CLIENT_MESSAGE_PARTS})
        first = now
    report = Path(run.folder) / OPERATOR_REPORT
    if not ledger._told(report, first, "unknown-error"):
        plain = client_message("problem-unknown")
        _jsonl_append(report, {
            "at": float(first), "kind": "unknown-error", "code": "problem-unknown",
            "raw_detail": "%s: writer answer is not a readable script after %d tries: %s" % (
                item["id"], int(item.get("tries") or 0),
                (_engine_part("story")._item_text(item) or "")[:500]),
            "item": item["id"], "ladder_step": None, "ladder_road": None,
            **{part: plain[part] for part in CLIENT_MESSAGE_PARTS}})
    return float(first)


def _script_clear(run):
    """A readable script is here: the trouble this telling opened is over."""
    if _script_episode(run) is not None:
        run.log("trouble", parts=None)


def _script_follow_up(run):
    """Minute 15, if still stuck: the follow-up to the client and the operator notice, once each,
    stamped with the moment the still-stuck line goes in the ledger, so a kill loses nothing."""
    first = _script_episode(run)
    if first is None:
        return
    now = round(float(run.clock()), 3)
    if now - first < TROUBLE_WAIT_S:
        return
    ledger = _engine_part("ledger")
    still = client_message("problem-still-stuck")
    parts = {part: still[part] for part in CLIENT_MESSAGE_PARTS}
    if (run.trouble or {}).get("parts") != parts:
        run.log("trouble", at=now, first=first, parts=parts)
    at = float((run.trouble or {}).get("at") or now)
    item = next((i["id"] for i in run.items.values() if i.get("script_trouble_first") == first), "engine")
    notices = Path(run.folder).joinpath(*CLIENT_NOTICES)
    if not ledger._told(notices, at, "client"):
        _jsonl_append(notices, {"at": at, "to": "client", "item": item, **parts, "text": still["text"]})
    report = Path(run.folder) / OPERATOR_REPORT
    if not ledger._told(report, at, "still-stuck"):
        detail = "%s: readable script still not here" % item
        if report.exists():
            for line in report.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("at") == first and row.get("kind") == "unknown-error":
                    detail = row.get("raw_detail") or detail
                    break
        _jsonl_append(report, {"at": at, "kind": "still-stuck", "code": "problem-still-stuck",
                               "raw_detail": detail, "item": item, **parts})


def _script_failed(run, item):
    """One landed script nobody can read. Settled when another readable script carries the run;
    otherwise told, parked past a rest, and asked for again a small fixed number of rounds, then
    left waiting visibly in waiting_client, with the trouble standing."""
    name, now = item["id"], float(run.clock())
    reruns = int(item.get("reruns") or 0)
    initial = bool(re.fullmatch(r"script-\d+", name))
    if initial and _script_alt(run, item):
        _script_settle(run, item)
        return
    if not initial and reruns >= SCRIPT_RERUNS and _script_alt(run, item):
        if _script_settle(run, item):
            _script_clear(run)
        return
    if int(item.get("tries") or 0) < SCRIPT_TRIES and not reruns:
        run.move(name, "check_failed", "retry", error="it is not in the lines that were asked for")
        return
    first = _script_tell(run, item)
    if reruns >= SCRIPT_RERUNS:
        run.move(name, "check_failed", "waiting_client",
                 error="it is not in the lines that were asked for", retry_at=None,
                 script_trouble_first=first)
    else:
        run.move(name, "check_failed", error="it is not in the lines that were asked for",
                 retry_at=round(now + SCRIPT_REST_S, 3), script_trouble_first=first)


def _script_rerun(run, item):
    """A parked script whose rest is over is asked for again, a small fixed number of rounds."""
    name = item["id"]
    if re.fullmatch(r"script-\d+", name) and _script_alt(run, item):
        _script_settle(run, item)
        return
    if float(run.clock()) >= float(item.get("retry_at") or 0) \
            and int(item.get("reruns") or 0) < SCRIPT_RERUNS:
        run.move(name, "retry", reruns=int(item.get("reruns") or 0) + 1, retry_at=None)


def _script_raise(run):
    """The last turn of a beat (cmd_resume puts it there): while a script trouble stands, raise, so
    the engine rests this run and tells it once more by its own road, and the trouble in STATE.json
    is not cleared after the beat. Every part has had its turn by then: the writers were asked again
    after their rest and the pictures went on meanwhile, which a raise in first_looks would hold back."""
    if _script_episode(run) is None:
        return False
    item = next((i["id"] for i in run.items.values()
                 if i.get("script_trouble_first") == _script_episode(run)), "script")
    raise RuntimeError("%s: readable script still not here" % item)


def _tv_scripts(run):
    """Every script of a TV drama is asked for in plain lines and kept as the JSON tv_drama.py reads.
    One nobody can read after SCRIPT_TRIES is told (R-ERR-3), asked for again after a rest a small
    fixed number of rounds, and never holds up a run that has another readable version."""
    for item in list(run.items.values()):
        if item["kind"] != "text" or not re.fullmatch(r"script-(\d+(-v\d+)?|(trim|change)-\d+)", item["id"]):
            continue
        if item["status"] == "todo" and not item.get("plain_lines"):
            _write_script(run, item)
        elif item["status"] in ("landed", "checked", "done") and str(item["file"]).endswith(".txt"):
            doc = _script_doc(_engine_part("story")._item_text(item) or "")
            if doc:
                file = Path(item["file"]).with_suffix(".json")
                _write_json(file, doc)
                run.note(item["id"], file=str(file), error=None)
            elif item["status"] == "landed":
                _script_failed(run, item)
        elif item["status"] == "check_failed" and item.get("retry_at") is not None:
            _script_rerun(run, item)
    versions = [i for i in run.items.values() if re.fullmatch(r"script-\d+", i["id"])]
    readable = [i for i in versions if i["status"] == "done" and str(i["file"]).endswith(".json")]
    if readable and not run.order.get("script_item"):
        _use_script(run, readable[0]["id"])
    if readable:
        _script_clear(run)
        for other in versions:
            if other["status"] in ("landed", "check_failed", "waiting_client") \
                    and str(other.get("file") or "").endswith(".txt") \
                    and (int(other.get("tries") or 0) >= SCRIPT_TRIES or other.get("reruns")
                         or other["status"] == "waiting_client"):
                _script_settle(run, run.items[other["id"]])
    _script_follow_up(run)


def _use_script(run, name):
    """The script the voices say from now on. An "add" line holds an order, as in timings.replan()."""
    run._write([{"event": "add", "items": [], "order": dict(run.order, script_item=name)}])


def _this_round(run, card, item):
    """The item this card has to show now, or None while its last round is not over."""
    name = card
    while name in run.decisions:
        remade = run.decisions[name].get("remade") or {}
        if name not in remade:
            return None
        name, item = remade[name], remade.get(item, item)
    return item


def _show_script(run, tv, decisions):
    """The script page. With "Change it" the client's words go to the writer (decisions.py),
    and the next round is opened here too, so that it is a page to read again and not a raw file."""
    if "script-ok" not in run.decisions and any(i["status"] != "done" for i in run.items.values()
                                                if re.fullmatch(r"(script|lyrics)-\d+", i["id"])):
        return
    name = _this_round(run, "script-ok", run.order.get("script_item") if tv else "lyrics-01")
    if not name or run.items.get(name, {}).get("status") != "done":
        return
    story = _engine_part("story")
    if tv:
        text = _script_text(run.items[name])
    else:
        song = _engine_part("song")
        text = "\n\n".join(["\n".join(story.parse(story._item_text(run.items[story.BIBLE]) or "")["story"]),
                            song.strip_mark(song.Song._lyrics_from_item(run, run.items[name]) or "")])
    page = run.folder / "words" / ("first-look-%s.txt" % name)
    _engine_part("ledger")._replace(page, text.strip() + "\n")
    if tv and run.order.get("script_item") != name:
        _use_script(run, name)
    decisions.ask(run, "script-ok", show=[{"item": name, "file": str(page), "label": _card_label("story-and-words")}])


def _show_pictures(run, decisions):
    """Every picture that was made for this video, once. What the client sent, and what an episode
    before this one has shown already, is not asked about again."""
    planned = _engine_part("reference_planner")
    if "pictures-ok" in run.decisions or run.items.get(planned.LIBRARY, {}).get("status") != "done":
        return
    kept = [p["id"] for p in (run.order.get("kept") or {}).get("pictures") or ()]
    rows = [row for row in planned._pictures(run) if not row["photo"] and row["id"] not in kept]
    made = [run.items[planned._now(run, row["id"])] for row in rows]
    if any(item["status"] != "done" for item in made):
        return
    if not made:
        run.decision("pictures-ok", status="closed")
        return
    decisions.ask(run, "pictures-ok", show=[
        {"item": item["id"], "file": str(run.folder / item["file"]), "label": row["label"]}
        for item, row in zip(made, rows)][:MOST_SHOWN])


def _show_sound(run, decisions):
    """The sound page of a TV drama. "Change it" has the lines written again with the
    client's words: what stays word for word keeps its voice file, and the music is made anew.
    shortcut: a wish about the sound of a voice, or how loud the music is, does nothing yet."""
    last = run.items.get("mix") or run.items["voice-track"]
    rec, waits = run.decisions.get("sound-ok"), run.items["cut-plan"]
    while rec and (rec.get("remade") or {}).get(rec["id"]) in run.decisions:
        rec = run.decisions[rec["remade"][rec["id"]]]
    if rec is None and last["status"] == "done":
        decisions.ask(run, "sound-ok", show=[{
            "file": str(run.folder / "sound" / "master.wav"), "label": _card_label("voices-and-music")}])
    if not rec or not rec.get("change_words") or rec.get("remade"):
        return
    name, after = "script-change-%d" % rec["round"], "%s-%d" % (rec["card"], rec["round"] + 1)
    track = run.items["voice-track"]

    def anew(item, **facts):                       # what was paid for it stays paid
        return dict({k: item[k] for k in ("id", "kind", "counted", "note", "waits_for", "jobs", "cost")}, **facts)

    # one line of the ledger, as in deliver.py, so a kill can not part it; decisions.py brings the
    # card back when `last` is done again
    run._write([{"event": "add", "items": [
        {"id": name, "kind": "text", "counted": False, "waits_for": [], "note": "The script with your change",
         "change_words": rec["change_words"]},
        dict(track, status="ready", tv_trim_item=name, tv_trim_invalid=None),
        *[anew(i) for i in run.items.values() if i["id"].startswith("score-") or i["id"] == "mix"],
        anew(waits, waits_for=[after if w == rec["id"] else w for w in waits["waits_for"]])]},
        {"event": "decision", "id": rec["id"], "remade": {rec["id"]: after, last["id"]: last["id"]}}])


def first_looks(run):
    """The engine's turn (ledger.py) for the cards of question 15, and for the scripts of a TV drama."""
    see, tv = run.order.get("see") or (), run.order.get("video") == "tv"
    if not (see or tv) or run.finished():
        return False
    try:
        decisions = _engine_part("decisions")
    except ImportError:                            # an engine without these parts asks nobody anything
        return False
    if tv:
        _tv_scripts(run)
    if "script" in see:
        _show_script(run, tv, decisions)
    if "pictures" in see:
        _show_pictures(run, decisions)
    if tv and "sound" in see:
        _show_sound(run, decisions)
    return False


def cmd_resume(a):
    """resume (--run-dir R | --all): carry on from the ledger. Safe to run any number of times.

    One engine per computer: a second `resume` that cannot get engine.lock returns at once,
    having changed nothing. With --run-dir, R is put on open-runs.json first, so an engine
    started another way picks up what this one began."""
    core = str(Path(__file__).resolve().parent.parent)
    if core not in sys.path:
        sys.path.insert(0, core)
    from engine import ledger  # noqa: PLC0415
    target = getattr(a, "run_dir", None)
    if bool(target) == bool(getattr(a, "all", False)):
        return envelope("resume", "engine", "rejected", "resume-needs-one-run-or-all",
                        "Give one run with --run-dir, or --all for every open run.")
    sid = "engine"
    if target:
        run = Path(target).expanduser().resolve()
        sid = run.name or "run"
    failed = {}
    for folder in [str(run)] if target else ledger.open_runs():
        try:
            start_engine_run(folder)               # a start that died half way is finished here
        except Exception as why:                   # noqa: BLE001 - one bad run never stops the others
            failed[folder] = {"run": Path(folder).name, "error": repr(why)}
            print("engine: %s: %r" % (folder, why), file=sys.stderr)
    if target and not failed:
        if not (run / ledger.LEDGER).exists():
            return envelope("resume", sid, "rejected", "no-ledger",
                            "There is no ledger in that folder, so there is nothing to resume.")
        ledger.open_run(run)
    parts = ledger._workers                        # each part of the engine, with first_looks() before it,
    # and _script_raise() last, so a script trouble stands in STATE.json while every part had its turn
    ledger._workers = lambda: [turn for part in parts() for turn in (first_looks, part)] + [_script_raise]
    try:
        told = ledger.engine()
    finally:
        ledger._workers = parts
    if told is None:
        return envelope("resume", sid, "ok", "engine-already-running",
                        "Another engine is already working the open runs. Nothing was changed.",
                        data={"ran": False})
    told.update(failed)
    states = [told[str(run)]] if target else list(told.values())
    errors = [s for s in states if "error" in s]
    if errors:
        return envelope("resume", sid, "error", "engine-run-failed",
                        "An open run could not be worked: %s" % errors[0]["error"][:200],
                        data={"runs": states})
    if not states:
        return envelope("resume", sid, "ok", "no-open-runs",
                        "There are no open runs.", data={"ran": True, "runs": []})
    return envelope("resume", sid, "ok", "resumed",
                    states[0].get("next") or "Nothing moved yet. Run resume again shortly.",
                    data={"ran": True, "runs": states})


def cmd_event(a):
    """event --run-dir <dir> --event <kind>: the continuation controller.

    The event-driven entrypoint (SPEC 8.1 / D02). An approval, provider
    completion, QC, recovery, restart or user-revision event is recorded and
    the next eligible action is enqueued for THIS run -- so the run advances
    without an agent remembering to call ``next`` again. Returns an envelope
    carrying the enqueued action."""
    run_dir = Path(a.run_dir).expanduser().resolve()
    db = run_dir / "control" / "state.sqlite3"
    if not db.exists():
        return envelope("event", str(getattr(a, "run_id", "") or ""),
                        "error", "state-file-missing",
                        "Create the run first; missing state file: %s" % db)
    # Admission first: a store that holds no governed authority is refused
    # before it is opened to resolve identity (opening a WAL store read-only
    # creates a -shm sidecar, which would mutate a refused run).
    authority = _production_admission(run_dir, run_id=getattr(a, "run_id", None))
    if not authority["ok"]:
        return _production_refusal("event", run_dir, authority)
    run_id, problem = resolved_run_id(run_dir, getattr(a, "run_id", None))
    if problem is not None:
        return envelope("event", "", "rejected", problem,
                        "Refuse to continue: the run identity is %s. Pass "
                        "--run-id when the store holds more than one run."
                        % problem)
    event = str(a.event)
    if event not in EVENT_KINDS:
        return envelope("event", run_id,
                        "rejected", "unknown-event",
                        "event must be one of %s" % (", ".join(EVENT_KINDS),))
    action = continuation_enqueue(run_dir, event, run_id=run_id)
    sid = action["run_id"]
    if action["verdict"] == "runnable":
        return envelope("event", sid, "ok", "continuation-enqueued",
                        "Event %r enqueued the next action: run %r."
                        % (event, action.get("entrypoint") or action["next_stage"]),
                        data=action)
    admission = action.get("production_process") or {}
    if admission.get("ok") is False:
        return _production_refusal("event", run_dir, admission)
    if action.get("delivered"):
        # Proven delivered: the epic's final move carries the completion
        # evidence (S75-033). Nothing is enqueued for a run without a studio
        # order, and a run whose evidence is missing raises before it queues.
        # A board that cannot be reached or that refuses the move locally is
        # reported, never raised: the delivery already happened and a down
        # board must not unwind it.
        board = _board_completion(run_dir, sid)
        action["board"] = board
        if not board["ok"]:
            sys.stderr.write(
                "board completion failed (%s): %s -- the run stays delivered\n"
                % (board["reason_code"], board["detail"]))
        return envelope("event", sid, "ok", "run-complete",
                        "Event %r: the run is delivered (strict completion)."
                        % event, data=action)
    return envelope("event", sid, "waiting", "continuation-waiting",
                    "Event %r recorded; stage %r advances on the %r event."
                    % (event, action.get("next_stage"), action.get("wake_event")),
                    data=action)


def _intake_session_gate(run_dir, sid):
    """A new durable intake must be explicitly confirmed before any stage.

    Runs without this session artifact keep their existing grandfathered path.
    The core validates every saved answer and explicit confirmation before
    preparing a missing handoff. It never replays preference/approval writers;
    an already prepared run and incomplete intake require no handoff mutation.
    """
    path = run_dir / "control" / "intake-session.json"
    if not path.exists():
        return None
    resume = "python3 %s card --step --run-dir %s --format session-json" % (
        shlex.quote(str(Path(__file__).resolve())), shlex.quote(str(run_dir)))
    try:
        from choice_card.intake_card import intake_session
        status = intake_session.ensure_handoff(run_dir)
        if not isinstance(status, dict) or not status.get("valid"):
            return envelope("next", str(sid), "error",
                            (status.get("reason_code") if isinstance(status, dict) else None)
                            or "INTAKE_SESSION_UNREADABLE",
                            (status.get("message") if isinstance(status, dict) else None)
                            or "The saved intake cannot be validated; preserve it and resume intake.",
                            data={"stage": None, "command": None, "intake": status,
                                  "resume_command": resume}, evidence=[str(path)])
    except (ImportError, OSError, ValueError, TypeError, AttributeError) as exc:
        return envelope("next", str(sid), "error", "INTAKE_SESSION_UNREADABLE",
                        "The saved intake cannot be validated; preserve it and resume intake.",
                        data={"stage": None, "command": None, "detail": str(exc),
                              "resume_command": resume}, evidence=[str(path)])
    if status.get("done") and status.get("handoff_ready"):
        return None
    return envelope("next", str(sid), status.get("outcome") or "waiting",
                    status.get("reason_code") or "INTAKE_NOT_CONFIRMED",
                    status.get("message") or "Finish the pending intake question and explicitly confirm its recap.",
                    data={"stage": None, "command": None, "intake": status,
                          "resume_command": resume}, evidence=[str(path)])


def cmd_seal(a):
    """seal --run-dir D --stage S --maker M --checker C (S75-002).

    The seal comes FIRST and only on success does the row move to COMPLETE, so
    the two can never disagree. The row move goes through state_store with the
    completion guard installed, which is this same sealed chain.
    """
    run_dir = Path(a.run_dir or ".").expanduser().resolve()
    sid = run_dir.name or "run"
    sg, contract = _step_gate()
    if sg is None:
        return envelope("seal", str(sid), "error", "STEP_GATE_MISSING",
                        "scripts/core/step_gate is not installed on this box, so "
                        "no stage can be sealed.", data={"stage": a.stage})
    # S75-002: `seal` may be the FIRST gate command a caller reaches on a new
    # run, and both open and seal need the key, so create it here with `next`'s
    # own semantics: never for a run that already holds a COMPLETE row.
    _gate_init(run_dir, _stage_states(run_dir))
    try:
        # An open record is the gate's own precondition. Opening here keeps
        # `seal` usable on a resumed run (and still refuses a stage whose
        # predecessor does not verify), never as a second, weaker path.
        sg.cmd_open(str(run_dir), a.stage, contract)
        sealed = sg.cmd_seal(str(run_dir), a.stage, a.maker, a.checker, contract)
    except sg.Refused as exc:
        return envelope("seal", str(sid), "rejected", exc.code, exc.detail,
                        data={"stage": a.stage})
    except Exception as exc:                         # noqa: BLE001
        return envelope("seal", str(sid), "error", "GATE_TOOL_ERROR", str(exc),
                        data={"stage": a.stage})
    import state_store
    db = run_dir / "control" / "state.sqlite3"
    rid, problem = resolved_run_id(run_dir, getattr(a, "run_id", None))
    if problem or not db.exists():
        return envelope("seal", str(sid), "rejected",
                        str(problem or "state-file-missing").upper().replace("-", "_"),
                        "The stage is sealed, but the run's state store cannot be "
                        "resolved (%s), so no row was moved." % (problem or db),
                        data={"stage": a.stage, "sealed": sealed})
    try:
        with _complete_guard_for(run_dir), state_store.Store(db) as store:
            row = store.get(rid, a.stage)
            if row["state"] not in ("NOT_STARTED", "READY", "STALE",
                                    "FAILED_RETRYABLE", "RUNNING"):
                return envelope("seal", str(sid), "rejected", "STAGE_NOT_CLAIMABLE",
                                "Stage %r is %s; only an unfinished stage is "
                                "sealed." % (a.stage, row["state"]),
                                data={"stage": a.stage, "sealed": sealed})
            if row["state"] != "RUNNING":
                if row["state"] != "READY":
                    store.transition(rid, a.stage, "READY", a.maker)
                store.claim(rid, a.stage, a.maker)
            fresh = store.transition(rid, a.stage, "COMPLETE", a.maker,
                                     proof={"stage": a.stage,
                                            "artifacts": sealed.get("artifacts", [])})
    except state_store.StoreError as exc:
        return envelope("seal", str(sid), "rejected", exc.code, str(exc),
                        data={"stage": a.stage, "sealed": sealed})
    return envelope("seal", str(sid), "ok", "stage-sealed",
                    "Stage %r is sealed and COMPLETE." % a.stage,
                    data={"stage": a.stage,
                          "state": (fresh or {}).get("state", "COMPLETE"),
                          "sealed": sealed}, evidence=["%s" % db])


def _next_ai_roles(run_dir):
    """Admit the run's persisted AI bindings without calling any model.

    Existing runs without either a durable session or model bindings retain
    their legacy path. New confirmed intake cannot acquire a default pair by
    skipping its recorded answer. Media-provider selection remains independent.
    """
    session_path = run_dir / "control" / "intake-session.json"
    binding_path = run_dir / "model-bindings.json"
    if not session_path.exists() and not binding_path.exists():
        return None, None
    try:
        from choice_card.intake_card import ai_models as models
        doc = models.load_bindings(run_dir)
        if not isinstance(doc, dict) or doc.get("schema") != models.STORE_SCHEMA:
            return None, {"error_code": "AI_ROLE_BINDINGS_MISSING",
                          "reason": "No validated AI role bindings were saved by confirmed intake."}
        runtime = doc.get("runtime")
        if not isinstance(runtime, str) or not runtime or not doc.get("binding_id"):
            raise ValueError("AI role bindings have no runtime or binding identity")
        plans = {}
        for role in (models.ROLE_BUILD, models.ROLE_CHECK, models.ROLE_REPAIR):
            binding_role = models.ROLE_CHECK if role == models.ROLE_REPAIR else role
            binding = doc.get("bindings", {}).get(binding_role)
            if not isinstance(binding, dict) or binding.get("model_id") not in models.MODELS:
                raise ValueError("No known persisted AI binding for role " + role)
            mid = binding["model_id"]
            route = models.MODELS[mid]["route"]
            admission = models.admit_dispatch(run_dir, role, requested_model=mid,
                                               route=route, runtime=runtime)
            if not admission.get("ok"):
                return None, admission
            dispatch = admission.get("dispatch") or {}
            call_id = models.dispatch_id(mid, runtime)
            if (dispatch.get("call_id") != call_id or dispatch.get("runtime") != runtime
                    or admission.get("binding_id") != doc["binding_id"]
                    or admission.get("binding", {}).get("model_id") != mid
                    or admission.get("binding", {}).get("route") != route):
                raise ValueError("Persisted dispatch identity does not match its exact admitted binding for " + role)
            plans[role] = {"role": role, "binding_role": binding_role,
                           "model_id": mid, "call_id": call_id, "route": route,
                           "admission": admission}
        return {"binding_id": doc["binding_id"], "runtime": runtime,
                "store": str(binding_path), "execution": "admitted_not_called",
                "roles": plans}, None
    except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return None, {"error_code": "AI_ROLE_BINDINGS_UNREADABLE", "reason": str(exc)}


def cmd_next(a):
    """Expose the admitted role dispatch alongside the existing stage plan."""
    # Restart an outdated process before intake handoff, authority inspection
    # or reconciliation can inspect or change any run state.
    boot_snapshot = _stale_session()
    if boot_snapshot[0]:
        return _next_stage(a, boot_snapshot=boot_snapshot)
    run_dir = Path(a.run_dir or ".").expanduser().resolve()
    if on_engine(run_dir):               # today's stages never touch it, whoever still asks for one
        carry_on = "python3 %s resume --run-dir %s" % (
            shlex.quote(str(Path(__file__).resolve())), shlex.quote(str(run_dir)))
        return envelope("next", run_dir.name, "error", "continuation-waiting",
                        "The engine works this run and there is no stage to run: %s" % carry_on,
                        data={"stage": None, "command": None, "resume_command": carry_on})
    # An incomplete intake remains the primary gate; it has not bound its AI
    # answer yet and must not be told to replace it with a default model pair.
    if _intake_session_gate(run_dir, run_dir.name or "run") is not None:
        return _next_stage(a)
    if (run_dir / "control" / "state.sqlite3").exists():
        authority = _production_admission(run_dir)
        if not authority["ok"]:
            return _production_refusal("next", run_dir, authority)
    roles, refused = _next_ai_roles(run_dir)
    if refused is not None:
        return envelope("next", run_dir.name or "run", "error",
                        refused.get("error_code") or "AI_ROLE_BINDINGS_REFUSED",
                        refused.get("reason") or refused.get("message") or "The recorded AI role binding was refused.",
                        data={"stage": None, "command": None, "admission": refused},
                        evidence=[str(run_dir / "model-bindings.json")])
    result = _next_stage(a)
    data = result.setdefault("data", {})
    if result.get("outcome") == "ok" and data.get("command"):
        stage = data.get("production_stage") or data.get("stage")
        admission = _production_admission(run_dir, stage)
        if not admission["ok"]:
            return _production_refusal("next", run_dir, admission)
        data["production_process"] = admission
        data["production_admitted"] = True
        result["run_id"] = admission.get("run_id") or result["run_id"]
    if roles is not None:
        data = result.setdefault("data", {})
        data["ai_role_bindings"] = roles
        stage = data.get("method_stage") or data.get("stage")
        # These stages delegate their text/planning/QC work to an AI worker.
        # A provider request or a local assembly command never receives an LLM
        # alias in place of its own chosen provider model or deterministic tool.
        role = ("build" if stage in {"research", "creative-strategy", "script-lyrics",
                                     "continuity-bible", "storyboard"} else
                "check" if stage in {"qc-retakes", "final-qc"} else None)
        if role and data.get("command") and result.get("outcome") == "ok":
            plan = roles["roles"][role]
            data["llm_dispatch"] = {"stage": stage, "role": role,
                "worker_role": (STAGE_REGISTRY.get(stage) or {}).get("worker_role"),
                "binding_id": roles["binding_id"], "model_id": plan["model_id"],
                "call_id": plan["call_id"], "route": plan["route"],
                "admission": plan["admission"], "execution": "admitted_not_called"}
    return result


#: S75-010 step 4: where an unfilled stage-command placeholder comes from. A
#: placeholder the run cannot answer is a NAMED need, never an invented value.
_PLACEHOLDER_WHERE = {
    "RUN": "the run directory (`--run-dir`)",
    "RUN_ID": "the run id (the run directory's own name)",
    "OWNER": "the live worker id that owns the music lease (`factory.py music --owner`)",
    "MODEL": "the model locked for this stage in the run's model-lock record (`kie_dispatch.model_lock`)",
    "COST_MINOR": "the request's estimated cost in minor units, reserved on the spend ledger",
    "REQUIRED_CHECKS": "qc_gate.STAGE_REQUIRED for this stage",
    "SEGMENT": "the segment number this job makes (one job per segment, 1-based)",
    "SHOT": "the shot id this video job makes (one job per shot; the logical key is video-<shot>)",
    "ROLE": "which of the clip's two pictures this job makes: start (first_frame) or end (last_frame)",
    "LENGTH_S": "the chosen ad length in seconds (`control/method.json` chosen_length_s)",
}


def _placeholder_where(name, stage):
    """One sentence naming where this stage's placeholder value comes from.

    ``MODEL`` is the video model only for the video stage; the image stage's
    model is a different model, so its need must not point at the video lock.
    """
    if name == "MODEL" and stage == "image-keyframes":
        return ("the image model this run's keyframe plan buys (the card's "
                "image plan in `catalog_calculator`; `kie_dispatch.model_lock` "
                "holds the video model and cannot answer it)")
    return _PLACEHOLDER_WHERE.get(name, "the runner supplies it")


def _stage_command_values(run_dir, sid, stage, extra=None):
    """The placeholder values this run can answer, and nothing it cannot.

    ``next`` substitutes what the run already knows (the run dir, the run id,
    the locked video model for the video stage, the QC gate's own
    required-check list) and leaves the rest to named needs.
    ``extra`` carries a value only ``next`` can compute (``COST_MINOR``, for a
    paid stage whose price was read off the card): it never comes from a guess.
    """
    values = {"RUN": str(run_dir), "RUN_ID": str(sid)}
    if isinstance(extra, dict):
        values.update({k: v for k, v in extra.items() if v is not None})
    core = str(Path(__file__).resolve().parent.parent)
    if core not in sys.path:
        sys.path.insert(0, core)
    if stage == "video-generation":
        # S75-010 step 4: {MODEL} is the locked MODEL OF THE VIDEO STAGE. The
        # lock holds a video model only, so the image stage must never take it
        # (its image model comes from the card's image plan). An import failure
        # is the one thing swallowed: the need below stays named. A store error
        # is already fail-closed inside read_locked_model, and `next` refuses an
        # unreadable store before it ever reaches this function.
        try:
            from kie_dispatch import model_lock  # noqa: PLC0415
        except ImportError:
            pass
        else:
            locked = model_lock.read_locked_model(
                str(Path(run_dir) / "control" / "state.sqlite3"), str(sid))
            if locked:
                values["MODEL"] = str(locked)
    try:
        import qc_gate  # noqa: PLC0415
        required = getattr(qc_gate, "STAGE_REQUIRED", None)
        if isinstance(required, dict) and required.get(stage):
            values["REQUIRED_CHECKS"] = ",".join(str(x) for x in required[stage])
    except Exception:                                    # noqa: BLE001
        pass
    return values


def _stage_needs(argv, run_dir, sid, stage, extra=None):
    """(filled argv, needs) for one stage-command row.

    Every ``{PLACEHOLDER}`` the run can answer is filled from the run; each one
    it cannot is a named need with one sentence saying where its value comes
    from. The published ``command`` stays the canonical template, which is what
    the runbook documents for the agent loop.
    """
    tokens = [str(t) for t in (argv or [])]
    if not tokens:
        return [], []
    values = _stage_command_values(run_dir, sid, stage, extra=extra)
    filled, missing = [], set()
    for tok in tokens:
        out = tok
        for name in re.findall(r"\{([A-Z_]+)\}", tok):
            if name in values:
                out = out.replace("{%s}" % name, str(values[name]))
            else:
                missing.add(name)
        filled.append(out)
    needs = [{"placeholder": name,
              "where": _placeholder_where(name, stage)}
             for name in sorted(missing)]
    return filled, needs


#: S75-001: which priced card line each paid stage buys. One source for the
#: mapping; a stage absent here has no card line and therefore no price.
_PAID_STAGE_LINE = {"music": "music", "image-keyframes": "image",
                    "video-generation": "video"}


def price_for_stage(run_dir, stage):
    """Estimated cost in ledger minor units for this stage's paid work, or None.

    Read from the same price function the choice card uses
    (``catalog_calculator.card_render.price_envelope``), through the run's own
    recorded four-pick card receipt and its video-model lock. ``None`` means no
    price could be computed -- never a zero and never a made-up number, because
    a zero cost on a paid job is the defect this function removes (S75-001).
    """
    component = _PAID_STAGE_LINE.get(stage)
    if component is None:
        return None
    receipt = _agnes_run_card(run_dir)
    answers = receipt.get("answers")
    if not isinstance(answers, dict):
        answers = receipt
    if not isinstance(answers, dict):
        return None
    card = {"length": answers.get("length"),
            "style": answers.get("video_style"),
            "music": answers.get("audio_style"),
            "main_characters": 1}
    core = str(Path(__file__).resolve().parent.parent)
    if core not in sys.path:
        sys.path.insert(0, core)
    try:
        from catalog_calculator import card_render          # noqa: PLC0415
    except Exception:                                        # noqa: BLE001
        return None
    # ponytail: price_fn None prices every line from the shipped rate table
    # (no adapter subprocess). Give it price_fn_default() when the live Skill
    # 74 adapter must override a table rate.
    try:
        env, _model = card_render.price_envelope(
            card, None,
            state_store=str(Path(run_dir) / "control" / "state.sqlite3"),
            run_id=Path(run_dir).name or "run")
    except Exception:                                        # noqa: BLE001
        return None
    priced = env.get("card") if isinstance(env, dict) and env.get("state") == "ok" else None
    if not isinstance(priced, dict):
        return None
    for line in (priced.get("line_items") or []):
        if not isinstance(line, dict) or line.get("component") != component:
            continue
        usd = line.get("usd")
        if isinstance(usd, (int, float)) and not isinstance(usd, bool) and usd >= 0:
            return int(round(float(usd) * 100))
        return None
    return None


def _price_refusal(sid, stage):
    """S75-001: a paid stage whose price cannot be computed hands out nothing."""
    return envelope("next", str(sid), "rejected", "UNKNOWN_PRICE",
                    "No price could be computed for stage %s; nothing was "
                    "handed out." % stage,
                    data={"stage": stage})


def _next_stage(a, *, boot_snapshot=None):
    """next --run-dir <dir>: which stage, which command, how many lanes."""
    # L4.2: a process whose skill was updated since it started refuses to
    # continue ANY run — silently running stale code is how merged fixes
    # missed 17-20 h sessions. Both versions are named; restart is the remedy.
    stale, boot_v, disk_v = boot_snapshot if boot_snapshot is not None else _stale_session()
    if stale:
        env = envelope("next", "",
                       "error", "SKILL_UPDATED",
                       "The installed skill (%s) is newer than the version "
                       "this process started on (%s). Restart the run "
                       "process so the fixes apply; this process answers no "
                       "stage command." % (disk_v, boot_v),
                       data={"installed_version": disk_v,
                             "boot_version": boot_v})
        env["run_id"] = ""
        return env
    run_dir = Path(a.run_dir or ".").expanduser().resolve()
    db = run_dir / "control" / "state.sqlite3"
    sid = run_dir.name or "run"
    intake_gate = _intake_session_gate(run_dir, sid)
    if intake_gate is not None:
        return intake_gate
    if not db.exists():
        env = envelope("next", str(sid), "error", "state-file-missing",
                       "Create the run first (factory.py intake, then "
                       "preflight); missing state file: %s" % db)
        env["data"] = {"missing_path": str(db)}
        evidence = None
        return env
    stages = _stages()
    if not stages:
        return envelope("next", str(sid), "error", "stage-list-unavailable",
                        "Could not read stage IDs from batch_mode/batch.py.")
    stages_source = "batch_mode STAGES (batch_mode/batch.py:112-125)"
    rows, runbook_path = _runbook_rows()
    # Read-only projection of the store: states already say what is eligible.
    try:
        import sqlite3
        con = _ro_connect(db, timeout=10)
        try:
            got = dict(con.execute(
                "SELECT stage, state FROM stages ORDER BY rowid").fetchall())
        finally:
            con.close()
    except sqlite3.DatabaseError as e:
        return envelope("next", str(sid), "error", "state-unreadable",
                        "state file unreadable (%s): %s" % (db, str(e)[:120]))
    # S75-002: a NEW run gets its gate key here (never a run that already holds
    # a COMPLETE row), and every COMPLETE transition this command makes — the
    # reconcile moves below included — is guarded by the sealed chain.
    gate_state = _gate_init(run_dir, got)
    # L4.1: reconcile the rows from proven artifacts on disk BEFORE the
    # answer — through state_store's guarded transitions only; rows the
    # artifacts do not prove are never touched, and every move it made is
    # carried on the envelope under data.reconciled.
    with _complete_guard_for(run_dir):
        reconciled, got = _reconcile_stages(run_dir, got)
    # S75-W02-U1 / D03: distinguish "no runnable action" from true completion.
    # The old selector skipped COMPLETE/FAILED_BLOCKED/PARKED and reported
    # "Every stage is COMPLETE; delivered" whenever the search was exhausted --
    # so an all-parked or all-failed run read as delivered. The strict selector
    # + completion gate never report delivered unless every required stage is
    # complete AND approvals/final-QC/artifacts/delivery-receipts all hold.
    decision = select_next_action(got, stages)
    next_stage = decision["next_stage"]
    if decision["verdict"] == "exhausted":
        # D03 fail-closed: a blocked/parked music row is never permission for a
        # later stage. If music is PARKED/FAILED_BLOCKED and eligible work
        # remains beyond it, refuse with MUSIC_NOT_COMPLETE (never skip).
        music_state = got.get(MUSIC)
        if music_state in ("FAILED_BLOCKED", "PARKED"):
            _blocked = ("COMPLETE", "FAILED_BLOCKED", "PARKED")
            first_eligible = None
            for _s in stages:
                if got.get(_s) not in _blocked:
                    first_eligible = _s
                    break
            if (first_eligible is not None
                    and stages.index(first_eligible) > stages.index(MUSIC)):
                return envelope("next", str(sid), "rejected", "MUSIC_NOT_COMPLETE",
                                "music is %s, so %r never runs. If the client already "
                                "picked or approved a song, record it first with "
                                "`song_choices.py pick --reply \"<their words>\"` "
                                "(their choice is final), then `factory.py music "
                                "--action reopen` and `--action start`."
                                % (music_state, first_eligible),
                                data={"stage": MUSIC, "blocked_stage": first_eligible,
                                      "lifecycle": _music_lifecycle(),
                                      "client_explanation": {"message": _PLAIN_MUSIC_WAIT}})
        delivered, report = evaluate_completion(run_dir, got, stages)
        data = {"reconciled": reconciled} if reconciled else {}
        data["completion"] = report
        data["stage_states"] = decision["stage_states"]
        if decision["all_complete"]:
            # Every stage row is COMPLETE: the stage machine has no more work
            # (exit 0, run-complete). Delivery is only CLAIMED when the strict
            # gate (approvals + independent final QC + artifacts + delivery
            # receipts) passes; otherwise it is explicitly NOT proven -- never
            # a bare "delivered".
            if delivered:
                return envelope("next", str(sid), "ok", "run-complete",
                                "Every required stage is COMPLETE with current "
                                "approvals, independent final QC, artifacts "
                                "present and delivery receipts; the run is "
                                "delivered. Nothing left to run.", data=data)
            return envelope("next", str(sid), "ok", "run-complete",
                            "Every stage is COMPLETE (no more stage work), but "
                            "delivery is NOT yet proven: %s. The completion "
                            "controller (`factory.py event`) proves delivery "
                            "before the run is reported delivered."
                            % ("; ".join(report["reasons"]) or "unverified"),
                            data=data)
        # exhausted but NOT all complete: all parked / all failed / empty /
        # mixed terminal. Preserve each stuck stage's reason; never claim
        # completion or delivery.
        stuck = ", ".join("%s=%s(%s)" % (n["stage"], n["state"], n["reason"])
                          for n in decision["not_runnable"]) or "no stages"
        return envelope("next", str(sid), "waiting", "no-runnable-action",
                        "No stage can run now and the run is NOT delivered: "
                        "%s. Wake events: %s."
                        % (stuck, ", ".join(sorted({n["wake_event"] or "human"
                                                     for n in decision["not_runnable"]}))),
                        data=data)
    if decision["verdict"] == "waiting":
        # ST6: a verified studio answer is a decision to APPLY, not a stage to
        # wait for. Route it before reporting the wait, or a WAITING_APPROVAL
        # video-generation row never sees the client's reply (the storyboard
        # branch below is unreachable from this return).
        if decision["next_stage"] == "video-generation":
            _ar = _approval_runner()
            if _ar is not None and not _ar.gate_open(str(run_dir)):
                _owed = _studio_notes_drain("next", str(sid), run_dir,
                                            decision["next_stage"])
                if _owed:
                    return _owed
                _ans = _studio_answer(run_dir, "storyboard")
                if _ans:
                    return _studio_apply("next", str(sid), run_dir,
                                         decision["next_stage"], "storyboard", _ans)
        return envelope("next", str(sid), "waiting", "awaiting-" + str(decision["wake_event"]),
                        "Stage %r is %s; it advances on the %r event, not by "
                        "calling next again."
                        % (decision["next_stage"],
                           decision["stage_states"][decision["next_stage"]],
                           decision["wake_event"]),
                        data={"stage": decision["next_stage"],
                              "stage_states": decision["stage_states"],
                              "reconciled": reconciled} if reconciled else
                             {"stage": decision["next_stage"],
                              "stage_states": decision["stage_states"]})
    # W2-wiring-U1: what this run is for, and whether Agnes makes its media.
    method = _method_record(run_dir)
    if isinstance(method, dict):
        method = _sync_gates(run_dir, method, got)
    else:
        method = None
    method_block = _method_block(method)
    agnes_answer = _agnes_answer(run_dir)
    if (method_block is not None
            and method.get("purpose") == "testimonial"
            and method.get("testimonial_permission") != "yes"
            and next_stage in _PAID_STAGES):
        # F17 / SPEC B2: PERMISSION = Yes comes before ANY paid job, so the
        # refusal lands before the music stop even opens, not at generation.
        return envelope(
            "next", str(sid), "rejected", "TESTIMONIAL_PERMISSION_MISSING",
            "This is a client success story and the card holds no recorded "
            "PERMISSION = Yes, so stage %r never runs: get the permission and "
            "confirm the card's recap again." % next_stage,
            data={"stage": next_stage, "method": method_block})
    recap_notice = None
    if next_stage == "video-generation":      # storyboard approval point
        ar = _approval_runner()
        if ar is not None and not ar.gate_open(str(run_dir)):
            owed = _studio_notes_drain("next", str(sid), run_dir, next_stage)
            if owed:
                return owed
            ans = _studio_answer(run_dir, "storyboard")
            if ans:
                return _studio_apply("next", str(sid), run_dir, next_stage,
                                     "storyboard", ans)
            return envelope("next", str(sid), "waiting", "storyboard-approval-required",
                            "Video is blocked until the storyboard is approved. Run "
                            "`factory.py storyboard --run-dir %s` (sends the shot cards "
                            "and the pictures to the client's own chat once; the client "
                            "says GO, or 'shot N: change ...', and you record it via "
                            "--reply)." % run_dir,
                            data={"stage": next_stage,
                                  "client_explanation": {"message": (
                                      "I need your OK on the pictures before I make "
                                      "the video. I will send them to this chat. Say "
                                      "go if you like them, or tell me what to change.")}})
        # B7/B8 Gate 4: the LAST thing before any video spend is the ONE final
        # recap and the operator's Go bound to its digest. Read once, here, the
        # same way the song hold is read -- a flag never satisfies it.
        off = False
        if ar is not None:
            try:
                off = not ar.wants_approval(str(run_dir))   # DEC6 F5: they asked to just make it
            except Exception:                               # noqa: BLE001 - a broken reader never opens the ask switch
                off = False
        _fr = _core_mod("final_recap")
        if _fr is None:
            recap, recap_notice = _recap_hold(run_dir, storyboard_off=off), None
        else:
            recap, recap_notice = _recap_read(_fr, run_dir, storyboard_off=off)
        if recap:
            return envelope("next", str(sid), "rejected",
                            str(recap.get("reason_code") or "FINAL_RECAP_BROKEN"),
                            "%s %s" % (recap.get("detail", ""),
                                       recap.get("next_action", "")),
                            data={"stage": next_stage,
                                  "recap": {"path": "control/final-recap.json",
                                            "go": "control/production-go.json"},
                                  "detail": recap.get("detail", "")})
    if (stages.index(next_stage) > stages.index(MUSIC)
            and got.get(MUSIC) in ("FAILED_BLOCKED", "PARKED")):
        # A blocked or parked music row is skipped by the loop above; it must
        # never read as permission for a later stage (fail closed).
        return envelope("next", str(sid), "rejected", "MUSIC_NOT_COMPLETE",
                        "music is %s, so %r never runs. If the client already "
                        "picked or approved a song, record it first with "
                        "`song_choices.py pick --reply \"<their words>\"` "
                        "(their choice is final), then `factory.py music "
                        "--action reopen` and `--action start`."
                        % (got[MUSIC], next_stage),
                        data={"stage": MUSIC, "blocked_stage": next_stage,
                              "lifecycle": _music_lifecycle(),
                              "client_explanation": {"message": _PLAIN_MUSIC_WAIT}})
    if stages.index(next_stage) > stages.index("music"):    # SONG APPROVAL gate (fail closed)
        try:
            _c = str(Path(__file__).resolve().parent.parent)
            if _c not in sys.path:
                sys.path.insert(0, _c)
            # WW-08 item 3: the pick must be in AND every offered song's
            # constituent-evidence receipt current before a later stage runs.
            # One hold implementation: the same _song_hold the music stage
            # uses, so a recorded operator-decision.json that opens the
            # acceptance hold for `music --action complete` also opens it
            # here -- measured gates stay FAIL and MANUAL_RELABEL stays
            # absolute either way.
            hold = _song_hold(run_dir)
        except Exception as exc:  # noqa: BLE001 - a broken gate never opens
            hold = {"reason_code": "SONG_GATE_BROKEN", "next_action": "song gate failed: %r" % (exc,)}
        if hold:
            if hold["reason_code"] == "SONG_PICK_MISSING":   # the client's pick, via the studio
                # S75-037: the songs are delivered and the pick is what waits --
                # put them on the Studio page before reading its answer.
                _studio_publish_song(run_dir)
                ans = _studio_answer(run_dir, "song")
                if ans:
                    return _studio_apply("next", str(sid), run_dir, next_stage, "song", ans)
            return envelope("next", str(sid), "error", hold["reason_code"], hold["next_action"],
                            data={"stage": next_stage, "detail": hold.get("detail", ""),
                                  "client_explanation": {"message": _PLAIN_SONG_WAIT.get(
                                      hold["reason_code"], _PLAIN_MUSIC_WAIT)}})
    plan_block = None
    if method is not None and next_stage == "script-lyrics":
        # F17: the length plan and the blueprint check happen BEFORE the model
        # call this stage makes, not after it has been paid for.
        plan_block = _method_plan_block(run_dir, method)
        bc = plan_block.get("blueprint_check") or {}
        if bc.get("outcome") == "rejected":
            codes = ", ".join(str(e.get("error"))
                              for e in (bc.get("errors") or [])[:3])
            return envelope(
                "next", str(sid), "rejected",
                str(bc.get("reason_code") or "BLUEPRINT_INVALID"),
                "The Story Beat Blueprint does not pass method_plan.validate "
                "(%s). Fix creative/blueprint.json before any script-lyrics "
                "spend." % codes,
                data={"stage": next_stage, "method_plan": plan_block,
                      "method": method_block})
    if agnes_answer == "yes" and next_stage == "image-keyframes":
        arow = rows.get("agnes-keyframes") or {"command": "", "produces": ""}
        if arow["command"]:
            agnes = {"answer": "yes", "keyframes": arow["command"], "in_flight": 2}
            kf_total = _agnes_segment_total(run_dir, method, _agnes_progress(run_dir))
            if kf_total:
                agnes["frames_per_clip"] = 2
                agnes["clips_total"] = kf_total
                agnes["images_total"] = kf_total * 2
                agnes["keyframe_jobs"] = _agnes_keyframe_jobs(
                    run_dir, kf_total, arow["command"])
            ot = _core_mod("onscreen_text")
            if ot is not None:
                try:
                    agnes["no_text_block"] = ot.no_text_block()
                except Exception:                          # noqa: BLE001
                    pass
            return envelope(
                "next", str(sid), "ok", "next-stage",
                "Agnes path: every clip has a START and an END picture from Agnes "
                "Image (2 per clip, so 10 clips = 20 pictures) with no words in "
                "the picture; onscreen_text decides bake or overlay per shot.",
                data={"stage": next_stage, "command": arow["command"],
                      "produces": arow["produces"], "lane_size": lane_size_payload(run_dir),
                      "stages_source": stages_source, "agnes": agnes,
                      "method": method_block},
                evidence=["%s" % db, runbook_path])
    if agnes_answer == "yes" and next_stage == "video-generation":
        prog = _agnes_progress(run_dir)
        total = _agnes_segment_total(run_dir, method, prog)
        done = 0
        if isinstance(prog, dict):
            try:
                done = max(0, int(prog.get("clips_done") or 0))
            except (TypeError, ValueError):
                done = 0
        if total is None or total < done:
            total = done
        wait = _agnes_wait_reason(prog)
        agnes = {"answer": "yes", "background": True, "in_flight_max": 2,
                 "clips_total": total, "clips_done": done, "waiting_reason": wait}
        if isinstance(prog, dict) and prog.get("next_continue_utc"):
            agnes["next_continue_utc"] = prog["next_continue_utc"]
        admission = _agnes_admission(max(0, total - done))
        if admission is not None:         # whole-run admission, never partial
            agnes["quota"] = admission
            agnes["quota_source"] = "agnes_quota.fits_today"
            if admission.get("fits") is False:
                wait = admission.get("waiting_reason") or "agnes-quota-next-day"
                agnes["next_continue_utc"] = admission.get("next_continue_utc")
        if wait:
            return envelope(
                "next", str(sid), "waiting", str(wait),
                ("Agnes video is running: %d of %d segments made, at most 2 in "
                 "flight. `next` never resubmits a job the ledger already knows."
                 % (done, total)) if wait == "agnes-video-running"
                else ("The whole run will not fit today's Agnes quota, so it "
                      "waits for the next 00:00 UTC reset (%s) and is never "
                      "split across days."
                      % (agnes.get("next_continue_utc") or "next UTC day")),
                data={"stage": next_stage, "agnes": agnes, "method": method_block})
        kie = (rows.get("video-generation") or {}).get("command", "")
        vrow = rows.get("agnes-video-segment") or {"command": "", "produces": ""}
        jobs, held = [], []
        for n in (range(done + 1, total + 1) if vrow["command"] else ()):
            # A segment is handed out only with BOTH approved pictures and
            # their links; the request file carries first_frame + last_frame.
            ready, why, urls = _agnes_frame_status(run_dir, n)
            if not ready:
                held.append({"segment": n, "reason_code": why,
                             "publish_links": ("python3 scripts/core/agnes_dispatch/"
                                               "agnes_dispatch.py frame-urls "
                                               "--run-dir \"$RUN\" --segment %d" % n)
                             if why == "AGNES_FRAME_URL_MISSING" else None})
                continue
            jobs.append({"segment": n,
                         "request": _agnes_write_segment_request(run_dir, n, urls),
                         "command": vrow["command"].replace("{SEGMENT}", str(n))})
        agnes["frames_per_clip"] = 2
        if held:
            agnes["segments_held"] = held
        if held and not jobs:
            first = held[0]["reason_code"]
            return envelope(
                "next", str(sid), "waiting", first,
                "Agnes clips need an approved START picture and an approved END "
                "picture (2 per clip): segment %d has %s. Nothing is sent with "
                "one picture; make the pictures (`agnes-keyframes`, one job per "
                "segment and role), then run `agnes_dispatch.py frame-urls "
                "--run-dir $RUN --segment N`, which uploads both and records "
                "their links in control/%s."
                % (held[0]["segment"], first, AGNES_FRAME_URLS),
                data={"stage": next_stage, "agnes": agnes, "method": method_block})
        agnes["segment_jobs"] = jobs
        agnes["segment_produces"] = vrow.get("produces", "")
        #: The lip-sync windows keep the KIE Kling row, verbatim and unchanged.
        agnes["kie_lipsync_command"] = kie
        if not jobs:
            if total:
                why = ("Agnes made all %d segments. The lip-sync windows keep "
                       "the KIE Kling row exactly as it is." % total)
            else:
                why = ("No Agnes segment count is known yet (no method length "
                       "and no progress record), so the lip-sync windows keep "
                       "the KIE Kling row exactly as it is.")
            return envelope(
                "next", str(sid), "ok", "next-stage", why,
                data={"stage": next_stage, "command": kie,
                      "produces": (rows.get("video-generation") or {}).get("produces", ""),
                      "lane_size": lane_size_payload(run_dir),
                      "stages_source": stages_source, "agnes": agnes,
                      "method": method_block},
                evidence=["%s" % db, runbook_path])
        return envelope(
            "next", str(sid), "ok", "next-stage",
            "Agnes path: run the segment jobs as a background job, 2 in flight, "
            "polling no faster than every 15 seconds; `next` answers waiting "
            "while they run.",
            data={"stage": next_stage, "command": jobs[0]["command"],
                  "produces": agnes["segment_produces"],
                  "lane_size": lane_size_payload(run_dir),
                  "stages_source": stages_source, "agnes": agnes,
                  "method": method_block},
            evidence=["%s" % db, runbook_path])
    # W2-wiring-U1 (F17 / SPEC C5): a campaign run gets the trailer stage, and
    # the two rows are one clip_cutdown command read two ways (F10 / F19).
    # `clips` is a runbook stage, not a batch state row, so it is presented in
    # front of `delivery` and lasts until it has cut its files.
    row_id = next_stage
    if (method is not None and method.get("purpose") == "campaign"
            and next_stage == "delivery" and not _clips_cut(run_dir)
            and (rows.get("trailers") or {}).get("command")):
        row_id = "trailers"
    present_id = "clips" if row_id == "trailers" else next_stage
    row = rows.get(row_id) or rows.get(next_stage) or {"command": "", "produces": ""}
    if not row["command"]:
        return envelope("next", str(sid), "error", "runbook-row-missing",
                        "No runbook row for stage %r in %s"
                        % (next_stage, runbook_path))
    platform_fit = None
    if (method is not None and next_stage == "delivery"
            and method.get("purpose") in _PLATFORM_PURPOSES
            and (rows.get("platform-fit") or {}).get("command")):
        pfrow = rows["platform-fit"]
        platform_fit = {
            "required": True,
            "command": pfrow["command"],
            "placement": method.get("platform") or (
                "organic" if method.get("purpose") == "short_post" else "meta"),
            "produces": pfrow["produces"]}
    music_request = (_pace_into_music(run_dir, method)
                     if method is not None and next_stage == "music" else None)
    shot_seeds = (_seeds_into_storyboard(run_dir, method)
                  if method is not None and next_stage == "storyboard" else None)
    # S75-001: a paid stage never hands out a made-up price. The estimate is
    # read from the run's own card receipt through the card's price function;
    # when it cannot be computed, NOTHING is handed out (a `--cost 0` and a
    # fixed `--attempt-id a1` were the defect: a zero that read as a real
    # reservation and a ledger attempt id shared by every job).
    needs_price = (next_stage in _PAID_STAGES
                   and not (agnes_answer == "yes"
                            and next_stage in ("image-keyframes",
                                               "video-generation")))
    stage_price = price_for_stage(run_dir, next_stage) if needs_price else None
    sa = None
    if next_stage == "music":
        sa = _script_gate(run_dir, a, reply=None)
        if sa["outcome"] != "go":
            if sa["outcome"] == "waiting":      # the client's answer, via the studio
                ans = _studio_answer(run_dir, "script")
                if ans:
                    return _studio_apply("next", str(sid), run_dir, next_stage,
                                         "script", ans)
            return _sa_envelope("next", str(sid), sa)
        # D2 item 1: SONG APPROVAL = Yes routes HERE, to the three-version
        # music runner, not the single dispatch runbook row.
        sc = _song_choices_next(run_dir, orchestrated=bool(getattr(a, "orchestrated", False)))
        if sc is not None and sc.get("refused"):
            return envelope("next", str(sid), "rejected", sc["reason_code"],
                            sc["note"], data={"stage": next_stage, "song_choices": sc})
        if sc is not None:
            if stage_price is None:
                return _price_refusal(sid, next_stage)
            lane = lane_size_payload(run_dir)
            data = {"stage": next_stage, "command": sc["command"],
                    "produces": row.get("produces", ""), "lane_size": lane,
                    "stages_source": stages_source, "song_choices": sc,
                    "cost_minor": stage_price,
                    "lifecycle": _music_lifecycle()}
            if method_block is not None:
                data["method"] = method_block
            if music_request is not None:
                data["music_request"] = music_request
            return envelope(
                "next", str(sid), "ok", "next-stage",
                "SONG APPROVAL = Yes: run the three-version music runner (%s mode); "
                "one submission pass, overlap receipt, no paid redo for a missing overlap."
                % sc["mode"],
                data=data, evidence=["%s" % db, runbook_path])
    if needs_price and stage_price is None:
        return _price_refusal(sid, next_stage)
    # F4: the normal `next` path and the continuation controller must hand out
    # the SAME executable contract. A placeholder descriptor, a drifted entry
    # or a runbook row naming a different script is refused here, by name --
    # neither path may invent a command the parser does not accept.
    contract = _stage_contract_problems(next_stage, STAGE_REGISTRY.get(next_stage) or {})
    contract.extend(p for p in validate_registry(runbook_rows=rows)
                    if p.startswith("runbook row %r" % next_stage)
                    or p.startswith("stage %r" % next_stage))
    if contract:
        return envelope("next", str(sid), "error", "REGISTRY_CONTRACT_INVALID",
                        "Stage %r cannot be handed out: %s"
                        % (next_stage, "; ".join(contract)),
                        data={"stage": next_stage,
                              "contract_problems": contract})
    # C01: required production order -- a later stage never runs on a
    # predecessor whose declared artifacts are gone.
    order = _admit_stage(run_dir, next_stage, run_id=str(sid), got=got)
    if not order.get("ok"):
        # Same refusal shape as every other admission refusal on main
        # (production_admitted False, blocked_stage, production_process),
        # plus the C01 fields that name the stage and the missing artifacts.
        refusal = _production_refusal("next", run_dir, dict(order, run_id=str(sid)))
        refusal["reason_code"] = order.get("reason_code") or "PRODUCTION_ORDER_VIOLATION"
        refusal["data"].update(stage=next_stage,
                               missing_artifacts=order.get("missing_artifacts", []))
        return refusal
    lane = lane_size_payload(run_dir)
    # S75-001: the paid number rides in cost_minor, never as a made-up flag.
    # The published command stays the canonical template ({COST_MINOR} named
    # in needs/argv), per S75-010 step 4 -- substituting the number into
    # the command string drifted the row the runbook and the registry share.
    # S75-041 step 3 below still reads the child tool's name off that same
    # canonical string, so `published` names the template, not a substituted
    # copy -- one string, both invariants.
    published = row["command"]
    nxt = {"stage": present_id, "production_stage": next_stage, "command": published,
           "produces": row.get("produces", ""), "lane_size": lane,
           "stages_source": stages_source}
    # S75-041 step 3: the child tool's code is read through ITS table, by
    # name -- `next` never hands a bare number upward for the caller to guess.
    _tool = Path(_command_script(published)).name
    if _tool in CHILD_EXIT_CODES:
        nxt["exit_codes"] = {str(code): outcome
                             for code, outcome in
                             sorted(CHILD_EXIT_CODES[_tool].items())}
    if stage_price is not None:
        nxt["cost_minor"] = stage_price
    if recap_notice:
        # DEC6 F5: the go was recorded for them; they hear one line, not a stop.
        nxt["client_notice"] = {"message": recap_notice}
    if row_id != present_id:
        nxt["method_stage"] = row_id
    if method_block is not None:
        nxt["method"] = method_block
    if plan_block is not None:
        nxt["method_plan"] = plan_block
    if platform_fit is not None:
        nxt["platform_fit"] = platform_fit
    if music_request is not None:
        nxt["music_request"] = music_request
    if shot_seeds is not None:
        nxt["shot_seeds"] = shot_seeds
    # S75-010 step 4: fill every placeholder the run can answer and name the
    # rest -- the published command stays the canonical template.
    _filled, _needs = _stage_needs(
        row.get("argv"), run_dir, sid, next_stage,
        extra={"COST_MINOR": stage_price} if stage_price is not None else None)
    if _filled:
        nxt["argv"] = _filled
    if _needs:
        nxt["needs"] = _needs
    if next_stage == "music":
        nxt["lifecycle"] = _music_lifecycle()
        # L4.5: the SONG PICK / next paid step is a cost fork. Record the
        # decision with the safe default BEFORE the run can sit on it: a
        # three-version pick whose paid redo exceeds the remaining ledger
        # balance records "wait", never a spend above the balance. The
        # umbrella's cost is read off the run's own request when one exists.
        try:
            reqdoc = _read_json(Path(run_dir) / "music" / "req.json", {}) or {}
            est = reqdoc.get("estimated_cost")
            est_int = int(est) if isinstance(est, int) and not isinstance(est, bool) else None
            method_doc = _read_json(Path(run_dir) / "control" / "method.json",
                                    {}) or {}
            ceiling = method_doc.get("budget_minor")
            ceiling_int = (int(ceiling) if isinstance(ceiling, int)
                           and not isinstance(ceiling, bool) else None)
            nxt["cost_fork"] = cost_fork(
                run_dir, "music-umbrella-%s" % sid, est_int,
                label="music stage next paid step",
                budget_minor=ceiling_int)
        except Exception:                                # noqa: BLE001
            pass
    if reconciled:
        nxt["reconciled"] = reconciled
    # S75-002: the sealed chain is what lets this stage start. A refusal is
    # named here, before the command is handed out; a run created before the
    # gate keeps its old behaviour and says so on the envelope.
    if gate_state == "step-gate-active":
        opened, refusal = _gate_open(run_dir, next_stage)
        if not opened:
            return envelope("next", str(sid), "rejected",
                            getattr(refusal, "code", "STEP_GATE_REFUSED"),
                            getattr(refusal, "detail", str(refusal)),
                            data={"stage": next_stage, "step_gate": gate_state})
    nxt["step_gate"] = gate_state
    return envelope("next", str(sid), "ok", "next-stage",
                    "Run this command for stage %r; after it passes its QC "
                    "gate, run `next` again." % present_id,
                    data=nxt, evidence=["%s" % db, runbook_path])


# ── S75X-W3-U2: the purpose card is the launcher's DEFAULT for a new run ────
#
# `_method_record` can only answer once control/method.json exists, and only
# the purpose card writes it. The flag shipped, but no launcher passed it, so
# every NEW Drama-to-Demand run came out purpose-less and the method guard was
# inert. The decision lives here, in the ONE launcher every documented path
# goes through (`factory.py card`: Claude Code chat, Telegram, the Studio
# bridge), and is read off the RUN -- never off prose the runtime skips.

#: Files that mean the intake already happened: a run holding any of them is a
#: RESUMED run and keeps the card it started on (never reshaped under a client).
_CARD_PROGRESS = ("control/method.json", "control/card-receipt.json",
                  "control/card-receipt-block.json", "control/run-state.json",
                  "card-answers.json", "control/card-answers.json")


def _stage_states(run_dir):
    """{stage: state} from the run's own store; {} when there is none yet and
    None when it cannot be read (a broken store is never read as "new")."""
    db = Path(run_dir) / "control" / "state.sqlite3"
    if not db.exists():
        return {}
    try:
        con = _ro_connect(db, timeout=5)
        try:
            return dict(con.execute("SELECT stage, state FROM stages").fetchall())
        finally:
            con.close()
    except Exception:                                # noqa: BLE001
        return None


def _run_is_new(run_dir):
    """True when this run has recorded nothing yet: no intake answers and no
    stage past NOT_STARTED. That is the run the purpose card is written for;
    every resumed run keeps the list it started on."""
    run = Path(run_dir)
    if any((run / rel).exists() for rel in _CARD_PROGRESS):
        return False
    got = _stage_states(run)
    if got is None:
        return False                     # unreadable: preserve, never reshape
    return not any(state and state != "NOT_STARTED" for state in got.values())


def _recorded_session_flow(run_dir):
    """The flow a durable intake session already recorded, or None.

    A session keeps the card it was asked with (S75-006 step 5). Re-deciding the
    flow here from the run's other files made a resumed invocation of the SAME
    session disagree with it -- the next plain `card --step` either switched the
    list or refused with INTAKE_FLOW_MISMATCH. The session is the record."""
    path = Path(run_dir) / "control" / "intake-session.json"
    if not path.exists():
        return None
    try:
        flow = json.loads(path.read_text(encoding="utf-8")).get("purpose_flow")
    except (OSError, ValueError, AttributeError):
        return None                        # unreadable: preserve, never reshape
    return flow if isinstance(flow, bool) else None


def _purpose_flow_for(run_dir, forced):
    """The purpose-flow answer for the launcher (SPEC B1 / W3-U2). An explicit
    flag always wins. Otherwise a run that already carries the method record,
    or a Studio order (a new Drama-to-Demand run by definition), or one that
    has recorded nothing yet, gets the purpose card; a run with no run folder,
    and a resumed run, keep the list they have today. Only used when
    card_session_cli is NOT asking from questions.json: with engine_enabled on
    (as shipped) a new chat is asked the questions.json card."""
    if forced is not None:
        return forced
    if not run_dir:
        return False                     # nothing to enter the strategy for
    run = Path(run_dir)
    recorded = _recorded_session_flow(run)
    if recorded is not None:
        return recorded                  # the session keeps the card it was asked
    if (run / "control" / "method.json").exists():
        return True
    if (run / "control" / "studio-order.json").exists():
        return True
    if any(r.get("id") == "purpose" for r in _card_answers(run)):
        return True                      # resumed on the purpose card: stay on it
    return _run_is_new(run)


def cmd_answer(a):
    """answer --run-dir R --reply "<words>" --from <message id> (R-INT-7).

    Saves one client reply to the question this run last showed and prints the
    next message for the client. Everything else the card needs is read from the
    run. Exit 0: saved. Exit 2: not saved, and the message says how to answer."""
    core = str(Path(__file__).resolve().parent.parent)
    if core not in sys.path:
        sys.path.insert(0, core)
    from choice_card.intake_card import intake_session  # noqa: PLC0415
    try:
        from .card_session_cli import run as _card_session
    except ImportError:                 # direct factory.py invocation
        from card_session_cli import run as _card_session
    shown = intake_session.asked_with(a.run_dir)
    questions = shown.pop("questions", None)
    return _card_session(
        argparse.Namespace(run_dir=a.run_dir, reply=[a.reply],
                           answer_source_ref=a.message_id,
                           photo=a.photo, photo_box=a.photo_box, **shown),
        questions, _purpose_flow_for(a.run_dir, None))


def _card_help():
    """`card` subcommand help carrying the card's LIVE total.

    SWI-002: the total is read off QUESTIONS at parser-build time, so this file
    holds no literal question count for the card and cannot repeat the stale
    literal one it used to carry. When the card module is not importable here
    the help claims no total at all rather than guessing one.
    """
    total = ""
    try:
        core = str(Path(__file__).resolve().parent.parent)
        if core not in sys.path:
            sys.path.insert(0, core)
        from choice_card.intake_card import intake_card as _card  # noqa: PLC0415
        total = " (%d questions, the same total with a saved character)" % len(_card.QUESTIONS)
    except Exception:  # noqa: BLE001 - card module absent: claim no total
        total = ""
    return "Print the intake card%s as raw text (not JSON), or as send payloads (H9)." % total


def main(argv=None):
    ap = _ExitOneParser(prog="factory.py",
                        description="Drama-song factory control CLI (intake/preflight/next).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("intake", help="Normalize brief, ask ONE missing essential per turn.")
    i.add_argument("--brief", default=None, help="Brief as JSON string.")
    i.add_argument("--brief-file", default=None)
    i.add_argument("--settings-file", default=None)
    i.add_argument("--resume-file", default=None)
    i.add_argument("--run-id", default=None)
    p = sub.add_parser("preflight", help="NAMES-only dependency/auth checks; never generates.")
    p.add_argument("--run-id", default=None)
    p.add_argument("--run-dir", default=None, help="Existing governed run; omitted for dependency diagnostics.")
    p.add_argument("--stage", default=None, choices=tuple(STAGE_REGISTRY),
                   help="Canonical stage whose current predecessors and artifact gates must admit production.")
    p.add_argument("--mode", default="production", choices=("production", "diagnostic"),
                   help="Diagnostic checks are non-generating and never confer production admission.")
    p.add_argument("--root", default=None, help="Approved storage root.")
    p.add_argument("--storage-dir", default=None)
    p.add_argument("--ref", action="append", default=None)
    p.add_argument("--require-tool", action="append", default=None)
    p.add_argument("--require-module", action="append", default=None)
    p.add_argument("--profile", default=_preflight.DEFAULT_PROFILES[0],
                   help="Delivery profile; default is the version-2 "
                        "drama-9x16-60s (see preflight.DEFAULT_PROFILES).")
    p.add_argument("--allowed-profiles", default=None)
    p.add_argument("--schema-version", default="blackceo.campaign/v1")
    p.add_argument("--allowed-schemas", default=None)
    p.add_argument("--credential", action="append", default=None)
    p.add_argument("--auth-file", default=None)
    p.add_argument("--summary-digest", default=None)
    p.add_argument("--min-free-bytes", type=int, default=0)
    p.add_argument("--run-state-file", default=None,
                   help="Run-state JSON; must carry the recorded F15 choice-"
                        "card receipt before any paid job.")
    p.add_argument("--card-receipt-file", default=None,
                   help="The recorded choice-card receipt (answers, who, at); "
                        "overrides the run-state record.")
    n = sub.add_parser("next", help="Which stage is next, its exact command, and "
                                    "how many lanes may run (manual 02 B1).")
    n.add_argument("--run-dir", required=True,
                   help="Run dir that holds control/state.sqlite3.")
    n.add_argument("--orchestrated", action="store_true",
                   help="With SONG APPROVAL = Yes, select the ORCHESTRATED mode "
                        "(three units, one variant each) instead of the umbrella "
                        "three-up runner. Exactly one mode is ever emitted.")
    sl = sub.add_parser("seal", help="S75-002: seal one stage's real artifacts "
                        "with the signed step gate, then move its row to COMPLETE.")
    sl.add_argument("--run-dir", required=True,
                    help="Run dir that holds control/state.sqlite3.")
    sl.add_argument("--stage", required=True, choices=tuple(CANONICAL_STAGES))
    sl.add_argument("--maker", required=True,
                    help="Who made the stage's work; never the checker.")
    sl.add_argument("--checker", required=True,
                    help="Who checked it; a stage never checks itself.")
    sl.add_argument("--run-id", default=None,
                    help="Store run id; default: the only one.")
    rs = sub.add_parser("resume", help="Carry on from the ledger: one run (--run-dir) "
                                     "or every open run (--all). Safe to run any number of times.")
    rs.add_argument("--run-dir", default=None)
    rs.add_argument("--all", action="store_true", dest="all")
    ev = sub.add_parser("event", help="Continuation controller: record an "
                        "approval/provider/QC/recovery/restart event and "
                        "enqueue this run's next eligible action.")
    ev.add_argument("--run-dir", required=True,
                    help="Run dir that holds control/state.sqlite3.")
    ev.add_argument("--event", required=True,
                    help="One of: %s." % ", ".join(EVENT_KINDS))
    ev.add_argument("--run-id", default=None,
                    help="Run id when the store holds more than one.")
    sb = sub.add_parser("storyboard", help="Storyboard approval step: send cards + "
                        "stills, or apply the client's reply.")
    sb.add_argument("--run-dir", required=True)
    sb.add_argument("--target", default="", help="Telegram chat id")
    sb.add_argument("--reply", default=None, help="The client's reply, if any.")
    n.add_argument("--target", default="",
                   help="Client Telegram chat id for the SCRIPT APPROVAL message; "
                        "empty = hand the message back for the chat.")
    m = sub.add_parser("music", help="Own the music stage row: start (claim/resume), "
                       "wait-provider, wait-approval, resume, complete (song gate + audio "
                       "+ independent qc_gate PASS), fail, park, reopen.")
    m.add_argument("--run-dir", required=True)
    m.add_argument("--owner", default="",
                   help="Worker id that holds the music lease; required for every action.")
    m.add_argument("--action", default=None, choices=_MUSIC_ACTIONS,
                   help="The lifecycle move. Omitted with --reply: that is the client's pick.")
    m.add_argument("--reply", default=None,
                   help="The client's song pick (or the song-failure fork answer) from the "
                        "studio page or the chat; records the same pick the song_choices "
                        "pick CLI writes.")
    m.add_argument("--run-id", default=None, help="Store run id; default: the only one.")
    m.add_argument("--reason", default=None, help="Required for fail and park.")
    m.add_argument("--retryable", action="store_true", help="fail -> FAILED_RETRYABLE.")
    m.add_argument("--lease-s", type=int, default=3600)
    m.add_argument("--records", default=None, help="complete: qc-schema records JSON.")
    m.add_argument("--makers", default=None, help="complete: check_id -> maker JSON.")
    m.add_argument("--required", default=None, help="complete: required checks, comma list.")
    m.add_argument("--operator-decision", default=None,
                   help="complete (L2/WW-21): operator-decision JSON -- {decision, operator, "
                        "at_utc, gates_not_proven, measured_evidence_digest, reason}; never a "
                        "PASS for a measured gate, never a relabel.")
    sr = sub.add_parser("script-reply", help="The client's reply to the script message "
                                             "(SCRIPT APPROVAL): approve, or an edit.")
    sr.add_argument("--run-dir", required=True)
    sr.add_argument("--reply", required=True)
    sr.add_argument("--reply-source", default=None,
                    help="Actual origin of this artifact reply; client is required for modern runs.")
    sr.add_argument("--answer-source-ref", default=None,
                    help="Distinct originating client message/event reference; never an intake answer reference.")
    sr.add_argument("--presentation-ask-id", default=None,
                    help="Exact current presented whole-script/lyrics ask ID from approval_context.asks.")
    sr.add_argument("--run-id", default=None,
                    help="Actual run ID carried by this client reply; never inferred from the folder.")
    sr.add_argument("--target", default="")
    fr = sub.add_parser("final-recap", help="Gate 4: build the ONE final "
                        "scene/music/cost recap by MEASURING the run (scenes, "
                        "soundtrack, model, duration, spend). Refuses, naming the "
                        "missing measurement, when any of them cannot be read.")
    fr.add_argument("--run-dir", required=True)
    fr.add_argument("--target", default="",
                    help="optional: the client's chat id (the run's recorded chat is "
                         "used when omitted)")
    pg = sub.add_parser("production-go", help="Gate 4: record the Go bound to the "
                        "digest of the recap that was shown. The client's own 'go' in "
                        "chat counts: pass their words with --reply.")
    pg.add_argument("--run-dir", required=True)
    pg.add_argument("--reply", default=None,
                    help="the client's own words in chat (e.g. 'go'); records the Go "
                         "with the client's chat id as operator")
    pg.add_argument("--who", default=None)
    pg.add_argument("--go", default=None,
                    help="Go JSON: {schema, decision: GO, operator, at_utc, "
                         "recap_digest}. A digest that does not match the recap on "
                         "disk is refused and nothing is written.")
    ow = sub.add_parser("owner", help="Resolve this INSTALL's emergency owner "
                        "(S75-T13): install config, operator-box default, or a "
                        "fail-closed refusal on a client install with none.")
    ow.add_argument("--run-dir", default=None,
                    help="Run dir; a refusal is recorded in "
                         "control/emergency-owner-refusal.json when named.")
    ow.add_argument("--install-home", default=None,
                    help="Install config root; default $OPENCLAW_HOME or ~/.openclaw.")
    ow.add_argument("--config", default=None,
                    help="Exact install config JSON (default "
                         "<install-home>/onboarding-identity.json).")
    an = sub.add_parser("answer", help="Save the client's reply to the question now "
                        "waiting and print the next message to send. Exit 0: saved. "
                        "Exit 2: not saved; the message says how to answer.")
    an.add_argument("--run-dir", required=True)
    an.add_argument("--reply", required=True, help="The client's own words.")
    an.add_argument("--from", dest="message_id", required=True, metavar="MESSAGE_ID",
                    help="Id of the client's message the words came from.")
    an.add_argument("--photo", action="append", default=[],
                    help="A picture file the client sent in chat with this reply "
                         "(repeat for more than one); it goes into the photo box.")
    an.add_argument("--photo-box", default=None,
                    help="Which photo box a chat picture goes to: star, product, "
                         "or person-N. Default: the box the card has open.")
    st = sub.add_parser("status", help="Where the run is, what it is waiting for, "
                        "and what the engine will do next, in plain words.")
    st.add_argument("--run-dir", required=True, help="Run dir whose STATE.json is read.")
    c = sub.add_parser("card", help=_card_help())
    c.add_argument("--format", default="text",
                   choices=("text", "openclaw-json", "telegram-json", "studio-json", "session-json"),
                   help="text: raw card for the chat. openclaw-json / telegram-json: "
                        "send payloads. studio-json: the studio question/price/example "
                        "export (SPEC §5).")
    c.add_argument("--target", default="", help="Telegram chat id")
    c.add_argument("--client-dir", default="",
                   help="Client data folder; swaps in the saved-character question when it has saved characters (I6).")
    c.add_argument("--run-state-file", default="",
                   help="with --step and no replies: first call sends the one-time intro, next call question 1")
    c.add_argument("--price", default=None, help="card total in dollars, shown in the spend question")
    c.add_argument("--limit", default=None, help="spend limit in dollars; overrides the one found in the brief or summary")
    c.add_argument("--brief", default=None, help="Brief as JSON string; its budget_minor becomes spend option 1.")
    c.add_argument("--brief-file", default=None, help="Brief JSON file (or the planner's); same.")
    c.add_argument("--summary-file", default=None,
                   help="intake output (envelope or summary) JSON; its generation_ceiling becomes spend option 1.")
    c.add_argument("--run-dir", default="",
                   help="Run dir; the confirmed card writes control/card-receipt.json (storyboard), the SONG APPROVAL answer and card-answers.json (SCRIPT APPROVAL) there.")
    c.add_argument("--step", action="store_true",
                   help="one question per message (I7): print only the next message")
    c.add_argument("--reply", action="append", default=[],
                   help="a client reply so far, in order (repeat the flag)")
    c.add_argument("--photo", action="append", default=[],
                   help="A picture file the client sent in chat with this turn "
                        "(repeat for more than one); it goes into the photo box.")
    c.add_argument("--photo-box", default=None,
                   help="Which photo box a chat picture goes to: star, product, "
                        "or person-N. Default: the box the card has open.")
    c.add_argument("--question-id", default=None,
                   help="Identity of the renderer-produced question being answered.")
    c.add_argument("--question-digest", default=None,
                   help="Digest of the exact renderer-produced question and options.")
    c.add_argument("--reply-source", default="client",
                   help="Answer provenance; only explicit client replies are accepted.")
    c.add_argument("--answer-source-ref", default=None,
                   help="Message/transcript reference for this exact raw client reply.")
    c.add_argument("--runtime", default=None,
                   choices=("openclaw", "claude-nine", "openrouter-direct"),
                   help="Operator runtime for the exact selected AI role bindings; preserves an existing binding when omitted.")
    c.add_argument("--seed-answers-file", default=None,
                   help="Explicit raw owner facts with stable question IDs and source references; never a recap or old menu numbers.")
    c.add_argument("--fit", action="store_true",
                   help="FU-U4: the fit STOP card for the client's own lines "
                        "(--brief-file, --packet-file); exit 2 when they do not fit")
    c.add_argument("--packet-file", default=None,
                   help="JSON list of client lines {id, speaker, text, scene}")
    c.add_argument("--purpose-flow", dest="purpose_flow", action="store_true",
                   default=None,
                   help="Force the purpose card on (SPEC B1): PURPOSE is asked "
                        "first and a confirmed recap writes control/method.json "
                        "to --run-dir. Default: when engine_enabled is off, on "
                        "for a NEW run and off for a resumed one (W3-U2); when "
                        "engine_enabled is on (as shipped) a new chat asks the "
                        "questions.json card instead.")
    c.add_argument("--no-purpose-flow", dest="purpose_flow", action="store_false",
                   help="Keep the pre-method card (a run that started on it).")
    ch = sub.add_parser("character", help="Per-client character library: ask / save / "
                                          "list / use / card (Part I, I6). Extra args pass through.")
    args = sys.argv[1:] if argv is None else list(argv)
    if args[:1] == ["character"]:      # own parser; passes --client-dir etc. through
        a = argparse.Namespace(cmd="character", rest=args[1:])
    else:
        a = ap.parse_args(argv)
    if a.cmd == "character":
        import os
        core = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if core not in sys.path:
            sys.path.insert(0, core)
        from character_library import character_library as _cl  # noqa: PLC0415
        return _cl.main(a.rest)
    if a.cmd == "answer":
        if not a.message_id.strip():
            ap.error("--from needs the id of the client's message")
        return cmd_answer(a)
    if a.cmd == "status":
        return cmd_status(a)
    if a.cmd == "card":
        import os
        core = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if core not in sys.path:
            sys.path.insert(0, core)
        from choice_card.intake_card import intake_card as _card  # noqa: PLC0415
        if a.fit:
            brief = _load(a.brief_file) if a.brief_file else {}
            packet = _load(a.packet_file) if a.packet_file else brief.get("packet_lines")
            card = _card.fit_card(brief, packet)
            sys.stdout.write(card["text"] + "\n")
            return EXIT[card["outcome"]]
        limit, from_brief = a.limit, False
        for doc in ((_load(a.summary_file) if a.summary_file else None),
                    (_load(a.brief_file) if a.brief_file else json.loads(a.brief) if a.brief else None)):
            if not limit:
                limit = limit_from(doc)
                from_brief = bool(limit)
        if a.format != "studio-json" and (a.format == "session-json" or a.seed_answers_file
                                             or a.run_dir or a.run_state_file):
            try:
                from .card_session_cli import run as _card_session
            except ImportError:                 # direct factory.py invocation
                from card_session_cli import run as _card_session
            a.limit = limit
            a.limit_from_brief = bool(limit and from_brief)
            return _card_session(a, purpose_flow=_purpose_flow_for(a.run_dir, a.purpose_flow))
        return _card.main(["--format", a.format, "--target", a.target]
                          + (["--client-dir", a.client_dir] if a.client_dir else [])
                          + (["--price", a.price] if a.price else [])
                          + (["--limit", limit] if limit else [])
                          + (["--limit-from-brief"] if limit and from_brief else [])
                          + (["--run-dir", a.run_dir] if a.run_dir else [])
                          + (["--step"] if a.step else [])
                          + (["--purpose-flow"]
                             if _purpose_flow_for(a.run_dir, a.purpose_flow) else [])
                          + (["--run-state-file", a.run_state_file] if a.run_state_file else [])
                          + [x for r in a.reply for x in ("--reply", r)])
    if a.cmd == "intake":
        env = cmd_intake(a)
    elif a.cmd == "preflight":
        env = cmd_preflight(a)
    elif a.cmd == "storyboard":
        env = cmd_storyboard(a)
    elif a.cmd == "script-reply":
        env = cmd_script_reply(a)
    elif a.cmd == "music":
        env = cmd_music(a)
    elif a.cmd == "final-recap":
        env = cmd_final_recap(a)
    elif a.cmd == "production-go":
        env = cmd_production_go(a)
    elif a.cmd == "owner":
        env = cmd_owner(a)
    elif a.cmd == "event":
        env = cmd_event(a)
    elif a.cmd == "resume":
        env = cmd_resume(a)
    elif a.cmd == "seal":
        env = cmd_seal(a)
    else:
        env = cmd_next(a)
    json.dump(env, sys.stdout, indent=2, sort_keys=True, default=str)
    sys.stdout.write("\n")
    return EXIT[env["outcome"]]


if __name__ == "__main__":
    sys.exit(main())
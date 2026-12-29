"""The claude-nine and Claude Code door (runner side): start the runner, show the way, send the notice.

Spec 02 R36, R37, R39 and R49; the 999 distribution guide; RUN/CONTRACT.md.

A person in claude-nine or plain Claude Code gets the same runner as OpenClaw. Only the writer
address and the way decisions are shown differ (R36):

  * the runner goes into the background on one run folder, carrying the local router address the
    host already uses (`ANTHROPIC_BASE_URL` in the claude-nine settings file) - `start_runner`;
  * in claude-nine every writing call goes straight to that router: a `ds/` DeepSeek Direct id
    first, an OpenRouter id second (owner decision P7, R49) - `claude_nine_client`, `build_runner`;
  * the id rule and the strong-writer id are confirmed on the router's live model list -
    `router_report`, `read_live_router_ids`;
  * a decision is shown where the person is: printed choices for the host's question box and
    the decision page link (`decision_text`), a system notification when the session is idle or
    closed (`notify_open_decisions`, `watch_decisions`), and the page link itself (`page_url`,
    `answer_from_page`) which works with no session at all;
  * progress is the one line the card and the page also show (`progress_line`), and every error
    goes through the one error shower (`errors.show_error`).

Entry point (the background service):

    python -m runner.doors.claude --run-dir <run folder>

It reads the router address, builds the claude-nine writer client, opens the `slow_provider`
question when the box has no writer key at all, watches for open decisions while it runs, and
runs the runner. Its output is the run folder the runner writes (`ledger.jsonl`, `units.json`,
`decisions.jsonl`, `decision-tokens.json`), `runner.log` beside it, and a system notification
when a decision opens. Failure path: `DoorError` in plain words when the router address cannot
be found, the folder is missing or the background program cannot start; `main` shows the
three-part message and returns non-zero. No key is read from the router's own store: the router
already holds them.

Written down for the live step (not proven on this offline build): the host's question box tool
is expected to be `AskUserQuestion`; until the installed build's tool list is read, the printed
choices ("Type A, B or C.") plus the decision page link are the fallback. Where plain Claude
Code keeps a writer key is UNDETERMINED; until the installed build is read, `claude_code_client`
honours the keys the environment already carries (the same as the matching OpenClaw row).
Never a helper agent for prompt writing: every prompt is one direct call to the writer.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from .. import decisions as decisions_module
from .. import errors as errors_module
from .. import unit_api
from .. import writer_client
from ..ledger import now as _ledger_now
from ..run_folder import ensure_run_from_interview
from ..run_folder import save as _save_file
from ..runner import Runner, _recorded_mode
from ..writer_client import Box, WriterClient

# The host's question box tool, as named in the installed Claude Code builds; confirmed on the
# installed build by the live step (until then the printed choices and the link are the fallback).
QUESTION_BOX_TOOL = "AskUserQuestion"
NOTICE = "Your deck needs you. Tap to answer."
NOTIFICATION_TITLE = "Signature Presentation"
DECISION_URL_ENV = "PRESENTATION_DECISION_BASE_URL"
WATCH_SECONDS = 2.0


class DoorError(RuntimeError):
    """Something a person can fix, said in plain words: no codes, no paths."""


# --------------------------------------------------------------------------------------------------
# the router address and starting the runner in the background
# --------------------------------------------------------------------------------------------------

def scripts_dir() -> Path:
    """The presentations scripts folder, where the `runner` package is imported from."""
    return Path(__file__).resolve().parents[2]


def router_address(*, settings_path: Optional[Path] = None, env: Optional[Mapping[str, str]] = None) -> str:
    """The local router address this host already uses (R37): ANTHROPIC_BASE_URL from the
    environment, else from the claude-nine settings file (its env block or top level)."""
    environ = os.environ if env is None else env
    raw = str(environ.get("ANTHROPIC_BASE_URL") or "").strip()
    if not raw:
        path = (Path(settings_path) if settings_path is not None
                else Path.home() / ".claude-nine" / "settings.json")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if isinstance(data, Mapping):
            block = data.get("env") if isinstance(data.get("env"), Mapping) else {}
            raw = str(block.get("ANTHROPIC_BASE_URL") or data.get("ANTHROPIC_BASE_URL") or "").strip()
    return raw.rstrip("/")


def runner_env(router_base: str = "", *, host: str = "claude-nine",
               base: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """The runner's environment: the router address the writer client reads, and who the host is."""
    environ = dict(os.environ if base is None else base)
    environ["PRESENTATION_HOST"] = host
    if router_base:
        environ["ANTHROPIC_BASE_URL"] = str(router_base).rstrip("/")
    return environ


def runner_argv(run_dir: Any, *, router_base: str = "", python: Optional[str] = None) -> List[str]:
    argv = [python or sys.executable, "-m", "runner.doors.claude", "--run-dir", str(Path(run_dir))]
    if router_base:
        argv += ["--router", str(router_base).rstrip("/")]
    return argv


def start_runner(run_dir: Any, *, router_base: str = "", host: str = "claude-nine",
                 settings_path: Optional[Path] = None, env: Optional[Mapping[str, str]] = None,
                 python: Optional[str] = None, spawn: Optional[Callable[..., Any]] = None,
                 log_name: str = "runner.log") -> Any:
    """Start the runner in the background on one run folder, with the local router address.

    Returns the started process (a `Popen` by default; tests inject `spawn`). Raises `DoorError`
    with plain words when the address is missing, the folder is not there, the older slide maker
    started the deck, the switch is set to old, or it cannot start.
    """
    run_path = Path(run_dir)
    base = str(router_base or "").rstrip("/")
    if host == "claude-nine":
        base = base or router_address(settings_path=settings_path, env=env)
        if not base:
            raise DoorError("I could not find the address of the local writing router. "
                            "Start this from claude-nine, or add the address to its settings.")
    if not run_path.is_dir():
        raise DoorError("I could not find this build folder, so the builder did not start.")
    from .. import engine_switch

    refused = engine_switch.may_start(run_path)
    if refused is not None:
        raise DoorError(f"{refused} Nothing was started and nothing was spent.")
    child_env = runner_env(base, host=host, base=env)
    argv = runner_argv(run_path, router_base=base, python=python)
    try:
        log = open(run_path / log_name, "ab")
    except OSError as exc:
        raise DoorError("I could not open the builder's log file, so the builder did not start.") from exc
    launcher = spawn or subprocess.Popen
    try:
        return launcher(argv, cwd=str(scripts_dir()), env=child_env, stdin=subprocess.DEVNULL,
                        stdout=log, stderr=log, start_new_session=True)
    except OSError as exc:
        raise DoorError("I could not start the builder. Start it again from this folder.") from exc
    finally:
        log.close()


# --------------------------------------------------------------------------------------------------
# the writer client and the runner for this door
# --------------------------------------------------------------------------------------------------

def claude_nine_client(router_base: str, **options: Any) -> WriterClient:
    """The writer client for a claude-nine box: the local router holds every key (R49)."""
    base = str(router_base or "").rstrip("/")
    if not base:
        raise DoorError("I do not know where the local writing router is.")
    return WriterClient(box=Box(kind="claude-nine", router_base=base), **options)


def claude_code_client(*, env: Optional[Mapping[str, str]] = None, openclaw_path: Optional[Path] = None,
                       claude_settings_path: Optional[Path] = None, **options: Any) -> WriterClient:
    """The writer client for plain Claude Code: the same rows as OpenClaw (R49).

    Where plain Claude Code keeps a writer key is UNDETERMINED until the installed build is read,
    so the keys the environment already carries are honoured, exactly as writer_client does.
    """
    environ = dict(os.environ if env is None else env)
    box = writer_client.detect_box(host="claude-code", env=environ, openclaw_path=openclaw_path,
                                   claude_settings_path=claude_settings_path)
    return WriterClient(box=box, **options)


def build_runner(run_dir: Any, client: WriterClient, *, modules: Optional[Sequence[Any]] = None,
                 lanes_dir: Any = None, safe_width: Any = None, money: Any = None,
                 clock: Callable[[], float] = time.monotonic, runner_argv: Optional[Sequence[str]] = None,
                 **options: Any) -> Runner:
    """The runner for one run folder with this writer client: width and bulk calls come from it.

    `runner_argv` is the exact command that started this door's runner; the twin restarts it
    with that command, so a restart keeps the router address, host and decision link.
    """
    if runner_argv is not None:
        options["runner_argv"] = [str(part) for part in runner_argv]
    return Runner(run_dir, modules=modules, lanes_dir=lanes_dir, writers=client, provider_limit=client,
                  safe_width=safe_width, money=money, clock=clock, **options)


# --------------------------------------------------------------------------------------------------
# the router's live model list: the id rule and the strong-writer id (R49)
# --------------------------------------------------------------------------------------------------

def _ids_from(raw: Any) -> List[str]:
    if isinstance(raw, Mapping):
        raw = raw.get("data") or raw.get("models") or raw.get("ids") or []
    out: List[str] = []
    for item in raw if isinstance(raw, (list, tuple)) else []:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        elif isinstance(item, Mapping):
            name = item.get("id") or item.get("name") or item.get("model")
            if isinstance(name, str) and name.strip():
                out.append(name.strip())
    return out


def _router_read_timeout(providers_path: Optional[Path] = None) -> float:
    path = Path(providers_path) if providers_path is not None else None
    settings = writer_client.WriterSettings.from_providers(writer_client.load_providers(path))
    return float(settings.unreachable_wait_seconds)


def read_live_router_ids(router_base: str, *, fetch: Optional[Callable[[str], Any]] = None,
                         providers_path: Optional[Path] = None) -> List[str]:
    """The local router's live model list (GET <router>/models). `fetch(url)` is for tests."""
    base = str(router_base or "").rstrip("/")
    if not base:
        raise DoorError("I do not know where the local writing router is.")
    url = f"{base}/models"
    if fetch is not None:
        raw = fetch(url)
    else:
        try:
            request = urllib.request.Request(url, headers={}, method="GET")
            with urllib.request.urlopen(request, timeout=_router_read_timeout(providers_path)) as response:
                raw = json.loads(response.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 -- every read failure is the same plain trouble
            raise DoorError("I could not read the list of writing models from the local router.") from exc
    return _ids_from(raw)


def router_report(router_base: str, *, live_models: Optional[Sequence[str]] = None,
                  fetch: Optional[Callable[[str], Any]] = None, providers_path: Optional[Path] = None,
                  transport: Any = None, mode: str = "ultra") -> Dict[str, Any]:
    """Confirm the id rule and the strong-writer id on the router's live list (R49).

    Returns the picks and the checks: `ds_rule_holds` is True when a `ds/` id is on the list and
    the bulk pick is one of them; `strong_on_list` says the strong pick is a listed id and
    `strong_rule_holds` says that when a strong chain id is listed the pick is that id.
    """
    ids = ([str(item) for item in live_models] if live_models is not None
           else read_live_router_ids(router_base, fetch=fetch, providers_path=providers_path))
    if not ids:
        raise DoorError("The local router listed no writing models.")
    client = WriterClient(box=Box(kind="claude-nine", router_base=str(router_base or "").rstrip("/")),
                          live_models={"router": ids}, providers_path=providers_path,
                          transport=transport, mode=mode)
    try:
        picks = client.picks()
    except Exception as exc:  # noqa: BLE001 -- writer_client reports a missing pick the same way
        raise DoorError("I could not pick a writing model from the list the local router gave me.") from exc
    bulk, strong = picks.get("bulk"), picks.get("strong")
    ds_ids = [mid for mid in ids if mid.lower().startswith("ds/")]
    chain_ids = [mid for mid in ids if "opus" in mid.lower() and "chain" in mid.lower()]
    strong_id = strong.model if strong is not None else ""
    return {
        "live_count": len(ids),
        "bulk_id": bulk.model if bulk is not None else "",
        "next_id": picks["next"].model if picks.get("next") is not None else "",
        "strong_id": strong_id,
        "checker_id": picks["checker"].model if picks.get("checker") is not None else "",
        "ds_ids_on_list": bool(ds_ids),
        "ds_rule_holds": bool(ds_ids) and bulk is not None and bulk.model in ds_ids,
        "strong_chain_on_list": bool(chain_ids),
        "strong_on_list": strong is not None and strong_id in ids,
        "strong_rule_holds": bool(strong is not None and strong_id in ids
                                  and (not chain_ids or strong_id in chain_ids)),
    }


# --------------------------------------------------------------------------------------------------
# decisions: printed choices, the page link and the system notice
# --------------------------------------------------------------------------------------------------

def page_url(token: str, *, base_url: str = "") -> str:
    """The decision page link: <base>/d/<token>, or the path alone when no base is set."""
    path = decisions_module.page_path(token)
    base = str(base_url or "").rstrip("/")
    return f"{base}{path}" if base else path


def _type_line(keys: Sequence[str]) -> str:
    keys = [str(key) for key in keys if str(key)]
    if not keys:
        return "Pick one of the choices."
    if len(keys) == 1:
        return f"Type {keys[0]}."
    return "Type " + ", ".join(keys[:-1]) + f" or {keys[-1]}."


def decision_text(decision: Mapping[str, Any], link: str = "") -> str:
    """One decision in words for the session and the terminal (the fallback until the host's
    question box is used): the question, the choices with the recommended one marked, how to
    type an answer, and the decision page link. An answered question reads 'Already answered: B.'
    Pictures stay on the decision page; no file path is printed."""
    if decision.get("state") != "open":
        return decisions_module.already_answered_text(decision)
    lines = [str(decision.get("question") or ""), ""]
    choices = [choice for choice in (decision.get("choices") or []) if isinstance(choice, Mapping)]
    for choice in choices:
        recommended = choice.get("recommended") or choice.get("key") == decision.get("recommended")
        mark = " (recommended)" if recommended else ""
        lines.append(f"{choice.get('key', '?')}. {choice.get('label', '')}{mark}")
    lines.append("")
    lines.append(_type_line([str(choice.get("key", "")) for choice in choices]))
    if link:
        lines.append(f"Open this link to answer: {link}")
    return "\n".join(lines)


def notify_message(link: str = "") -> str:
    return f"{NOTICE} {link}".strip()


def _osa_quote(text: str) -> str:
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def notification_command(text: str, *, title: str = NOTIFICATION_TITLE,
                         platform: Optional[str] = None,
                         which: Optional[Callable[[str], Optional[str]]] = None) -> Optional[List[str]]:
    """How a system notification is sent on this kind of computer, or None when there is no
    desktop: Mac uses osascript; a Linux desktop uses notify-send when it is installed; any
    other box has none (the chat message and the card are the notice)."""
    plat = str(platform or sys.platform).lower()
    finder = which if which is not None else shutil.which
    if plat.startswith("darwin"):
        script = f"display notification {_osa_quote(text)} with title {_osa_quote(title)}"
        return ["osascript", "-e", script]
    if plat.startswith("linux") and finder("notify-send"):
        return ["notify-send", title, text]
    return None


def send_notification(text: str, *, title: str = NOTIFICATION_TITLE, platform: Optional[str] = None,
                      which: Optional[Callable[[str], Optional[str]]] = None,
                      run: Optional[Callable[..., Any]] = None) -> bool:
    """Send one system notification. Never raises: on a box with no desktop, or when the notice
    program fails, it returns False and the chat message and the card are the notice."""
    command = notification_command(text, title=title, platform=platform, which=which)
    if not command:
        return False
    runner = run or subprocess.run
    try:
        done = runner(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return getattr(done, "returncode", 1) == 0


def _send(sender: Callable[[str], Any], text: str) -> bool:
    try:
        sent = sender(text)
    except Exception:  # noqa: BLE001 -- a failed notice never stops a run
        return False
    return True if sent is None else bool(sent)


def notify_decision(token: str, *, base_url: str = "", notify: Optional[Callable[[str], Any]] = None,
                    platform: Optional[str] = None, which=None,
                    title: str = NOTIFICATION_TITLE) -> Dict[str, Any]:
    """Send the one notice for a decision link: the words 'Your deck needs you. Tap to answer.'
    and the decision page link. Returns the link and whether it went out."""
    link = page_url(token, base_url=base_url)
    text = notify_message(link)
    sender = notify or (lambda message: send_notification(message, title=title, platform=platform, which=which))
    return {"link": link, "sent": _send(sender, text)}


def _aware(stamp: Any, fallback: datetime) -> datetime:
    if isinstance(stamp, str) and stamp.strip():
        try:
            parsed = datetime.fromisoformat(stamp.strip())
            return parsed if parsed.tzinfo is not None else parsed.astimezone()
        except ValueError:
            pass
    return fallback


def _page_token_for_open(run_dir: Path, decision_id: Any, unit: Any, *,
                         now: Optional[datetime] = None) -> Optional[str]:
    """Mint one page link token for an open decision that has none yet (the runner writes some
    decisions straight into decisions.jsonl). None when the question is not open, or a link for
    this open already exists."""
    when = now or _ledger_now()
    if when.tzinfo is None:
        when = when.astimezone()
    root = Path(run_dir).resolve()
    with decisions_module._locked(root):
        found = decisions_module._load(root).get((str(decision_id), str(unit)))
        if not found:
            return None
        record, offset = found
        if record.get("state") != "open":
            return None
        tokens = decisions_module._load_tokens(root)
        for entry in tokens.values():
            if (isinstance(entry, Mapping) and entry.get("offset") == offset
                    and entry.get("id") == decision_id and entry.get("unit") == unit):
                return None
        opened = _aware(record.get("opened_at"), when)
        token = decisions_module.new_token()
        expires = opened + timedelta(seconds=decisions_module.TOKEN_TTL_SECONDS)
        tokens[decisions_module._hash(token)] = {
            "id": decision_id, "unit": unit, "run": record.get("run", ""),
            "opened_at": opened.isoformat(timespec="seconds"),
            "expires_at": expires.isoformat(timespec="seconds"), "offset": offset,
        }
        _save_file(root, decisions_module.TOKENS_FILE, json.dumps(tokens, indent=1))
        return token


def notify_open_decisions(run_dir: Any, *, base_url: str = "",
                          notify: Optional[Callable[[str], Any]] = None,
                          platform: Optional[str] = None, which=None,
                          now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Send one system notification for every open decision that has no page link yet. The link
    goes into the notice, so it works with the session idle or closed. Calling it again sends
    nothing for a question already noticed."""
    root = Path(run_dir).resolve()
    book = decisions_module.Decisions(root)
    notices: List[Dict[str, Any]] = []
    for decision in book.current(open_only=True):
        decision_id, unit = decision.get("id"), decision.get("unit")
        token = _page_token_for_open(root, decision_id, unit, now=now)
        if not token:
            continue
        answer = notify_decision(token, base_url=base_url, notify=notify, platform=platform, which=which)
        notices.append({"id": decision_id, "unit": unit, "link": answer["link"], "sent": answer["sent"]})
    return notices


def watch_decisions(run_dir: Any, *, base_url: str = "", notify: Optional[Callable[[str], Any]] = None,
                    platform: Optional[str] = None, which=None, interval: float = WATCH_SECONDS,
                    stop: Optional[threading.Event] = None, rounds: Optional[int] = None) -> None:
    """Watch the run folder for open decisions and notify once for each, until `stop` is set."""
    end = stop or threading.Event()
    done = 0
    while not end.is_set():
        try:  # the 15 minute picks run even while only this door is watching, except other programs' questions
            decisions_module.Decisions(Path(run_dir)).tick(leave_alone=decisions_module.others_question)
        except OSError:
            pass
        notify_open_decisions(run_dir, base_url=base_url, notify=notify, platform=platform, which=which)
        done += 1
        if rounds is not None and done >= rounds:
            return
        end.wait(interval)


def answer_from_page(run_dir: Any, token: str, choice: str, *, now: Optional[datetime] = None,
                     answered_by: str = "person") -> Dict[str, Any]:
    """Answer a decision through its page link. Needs no session and no runner."""
    return decisions_module.Decisions(Path(run_dir)).answer_by_token(
        token, choice, answered_from="page", answered_by=answered_by, now=now)


def answer_from_terminal(run_dir: Any, decision_id: str, unit: str, choice: str, *, ledger: Any = None,
                         now: Optional[datetime] = None, answered_by: str = "person") -> Dict[str, Any]:
    """Answer a decision from the session's question box. A later answer raises AlreadyAnswered."""
    return decisions_module.Decisions(Path(run_dir), ledger).answer(
        decision_id, unit, choice, answered_from="terminal", answered_by=answered_by, now=now)


def open_slow_provider(run_dir: Any, client: WriterClient, *, base_url: str = "",
                       notify: Optional[Callable[[str], Any]] = None, platform: Optional[str] = None,
                       which=None, ledger: Any = None, opened_at: Optional[str] = None) -> Any:
    """Open the 04 `slow_provider` question when the box has no writer key at all (R49): the run
    never refuses to start. Returns the opened decision, or None when it is not needed or is
    already open."""
    if writer_client.box_row(client.box, client.mode) != "none":
        return None
    root = Path(run_dir).resolve()
    try:
        run_id = str(json.loads((root / "RUN.json").read_text(encoding="utf-8")).get("run") or "")
    except (OSError, ValueError):
        run_id = ""
    template = client.slow_provider_decision(run=run_id, opened_at=opened_at)
    choices = [{"key": str(choice["key"]), "label": str(choice["label"])}
               for choice in template["choices"]]
    try:
        opened = decisions_module.Decisions(root, ledger).open(
            "slow_provider", "run", template["question"], choices, template["recommended"], blocks=[])
    except ValueError:
        return None  # already open for this run
    notify_decision(opened.token, base_url=base_url, notify=notify, platform=platform, which=which)
    return opened


def progress_line(run_dir: Any) -> str:
    """The terminal progress line, read from the same units.json the card and the page show."""
    root = Path(run_dir)
    try:
        data = json.loads((root / "units.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    units = data.get("units") if isinstance(data, Mapping) else {}
    bars = unit_api.bars(units) if isinstance(units, Mapping) else []
    parts = [f"{bar['label']} {bar['done']}/{bar['total']}" for bar in bars]
    if not parts:
        return ""
    try:
        state = json.loads((root / "RUN.json").read_text(encoding="utf-8")).get("state") or ""
    except (OSError, ValueError):
        state = ""
    lead = "It is finished." if state == "done" else "Building now."
    return f"{lead} " + ", ".join(parts) + "."


# --------------------------------------------------------------------------------------------------
# the background service
# --------------------------------------------------------------------------------------------------

def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point: `python -m runner.doors.claude --run-dir <run folder>`."""
    parser = argparse.ArgumentParser(
        prog="runner.doors.claude",
        description="Run the presentation builder on one run folder from claude-nine or Claude Code.")
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--host", choices=("claude-nine", "claude-code"), default="claude-nine")
    parser.add_argument("--router", default="", help="the local router address this host already uses")
    parser.add_argument("--settings", default="", help="the claude-nine settings file to read the address from")
    parser.add_argument("--decision-url", default=os.environ.get(DECISION_URL_ENV, ""),
                        help="base address the person uses for the decision page link")
    args = parser.parse_args(list(argv) if argv is not None else None)
    run_dir = Path(args.run_dir)
    # A finished interview folder is not a run yet: make the run before anything reads
    # RUN.json (the recorded mode below included). Every spawn of this door passes here.
    try:
        ensure_run_from_interview(run_dir)
    except (FileNotFoundError, ValueError) as exc:
        words = str(exc).strip()
        print(f"{words if words.endswith('.') else words + '.'} Nothing was started and nothing was spent.",
              file=sys.stderr, flush=True)
        return 2
    settings_path = Path(args.settings) if args.settings else None
    # The person's recorded mode, found exactly as runner.main() finds it
    # (RUN.json first, else PRESENTATION_MODE) and mapped in the one place
    # (writer_client.writer_mode). An unknown value is refused here, before
    # any writer exists, so a run started from this door can never be
    # charged as ultra whatever the person chose.
    try:
        mode = writer_client.writer_mode(_recorded_mode(run_dir))
    except ValueError as exc:
        print(f"{exc} Nothing was started and nothing was spent. "
              "Choose Ultra, Standard or Saver, then start again.", file=sys.stderr, flush=True)
        return 2
    try:
        base = ""
        if args.host == "claude-nine":
            base = str(args.router or "").rstrip("/") or router_address(settings_path=settings_path)
            if not base:
                raise DoorError("I could not find the address of the local writing router. "
                                "Start this from claude-nine, or add the address to its settings.")
            client = claude_nine_client(base, mode=mode)
        else:
            client = claude_code_client(mode=mode)
        # The twin restarts this door with this same command, so every flag above survives a restart.
        twin_argv = [sys.executable, "-m", "runner.doors.claude", "--run-dir", str(run_dir),
                     "--host", args.host]
        if base:
            twin_argv += ["--router", base]
        if settings_path is not None:
            twin_argv += ["--settings", str(settings_path)]
        if args.decision_url:
            twin_argv += ["--decision-url", str(args.decision_url)]
        runner = build_runner(run_dir, client, runner_argv=twin_argv)
        open_slow_provider(run_dir, client, base_url=str(args.decision_url or ""))
    except DoorError as exc:
        shown = errors_module.show_error(
            "unexpected", detail=str(exc), run_dir=run_dir if run_dir.is_dir() else None, place="terminal")
        print(shown.text, file=sys.stderr)
        return 2
    stop = threading.Event()
    threading.Thread(target=watch_decisions, args=(run_dir,),
                     kwargs={"base_url": str(args.decision_url or ""), "stop": stop},
                     daemon=True, name="decision-notices").start()
    try:
        summary = runner.run()
    except Exception as exc:  # noqa: BLE001 -- one plain message, never a traceback for the person
        shown = errors_module.show_error("unexpected", detail=repr(exc), run_dir=run_dir, place="terminal")
        print(shown.text, file=sys.stderr)
        return 1
    finally:
        stop.set()
    return 0 if summary.get("state") in ("done", "stopped_by_you") else 1


if __name__ == "__main__":
    sys.exit(main())

"""The OpenClaw box's implementation of the host interface frozen in F01.

This is the one place in the engine that names the box's home folder, its OpenClaw
folders, its settings file and Command Center's address. Every other engine file
asks the host through the eight questions of `Host`.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal

# On a box with a register of tenants, a call to Command Center on this machine must carry its public Host.
sys.path.append(str(Path(__file__).resolve().parents[4] / "shared-utils"))
try:
    from cc_loopback_host import host_header_for
except ImportError:  # a box whose shared tools are older
    def host_header_for(_url):
        return {}

_COMMON = "common.json"
WORKER_SECONDS = 900  # what Skill 71 gives its own reviewer
SKILL71_OPENCLAW_EXEC = "/usr/bin/env OPENCLAW_SESSION_ID={session_uuid} openclaw agent exec --message-file {brief}"  # openclaw_worker.EXEC
_SECRET_SETTING = re.compile(r"(?i)(token|secret|password|passwd|api_?key|private_key|authorization|cookie)")


class OpenClawHost:
    """The OpenClaw box. `folder` is the workspace folder; `home` is the box's OpenClaw
    folder (empty in tests). `settings` is the process's own settings: a value already
    there wins, and no file is scanned for a name the caller did not ask for."""

    name = "openclaw"

    def __init__(self, folder=None, *, home=None, settings=None, view=None, connector=None, http=None,
                 message_sender=None, worker_starter=None, models=None, command_center_url=None,
                 store_path=None, fresh_router=None):
        if home is not None:
            self._home = Path(home)
        else:
            self._home = _openclaw_root(dict(os.environ if settings is None else settings))
        self._settings = dict(os.environ) if settings is None else dict(settings)
        if settings is None:
            self._settings = _box_settings(self._home, self._settings)
        self._folder = Path(folder) if folder is not None else None
        self.view = view
        self._connector = connector
        self._http = http or _urllib_request
        # `openclaw` is asked only on a box OpenClaw is set up on: a scratch folder reaches nobody.
        ready = (self._home / "openclaw.json").is_file() and shutil.which("openclaw")
        self._message_sender = message_sender or (self._tell_the_owner if ready else None)
        self._worker_starter = worker_starter or (self._run_a_worker if ready else None)
        self.writes_pages = self._worker_starter is not None
        self._models = dict(models or {})
        self._cc_url = command_center_url
        self._store_path = Path(store_path) if store_path else None
        self._fresh_router = fresh_router
        self.owner_messages = []
        self._said = {}
        self._worker_sessions = set()
        self._secret_values = sorted((str(v) for k, v in self._settings.items()
                                      if isinstance(v, str) and v and _SECRET_SETTING.search(str(k))),
                                     key=len, reverse=True)

    def __repr__(self):
        return f"OpenClawHost(folder={self._folder!r})"

    # ---- helpers -----------------------------------------------------------------------------------
    def setting(self, name, default=None):
        """One named setting of this box, never printed by the host."""
        value = self._settings.get(name)
        return default if value in (None, "") else value

    def settings_for_resolver(self):
        """A copy of the process's settings, for a named resolver only. Never put in a result."""
        return dict(self._settings)

    def redact(self, text):
        """The text with every setting value of this box's secret names, and every token shape, hidden."""
        if not isinstance(text, str):
            return text
        for value in self._secret_values:
            text = text.replace(value, "[hidden]")
        text = re.sub(r"(?i)\bbearer\s+\S+", "Bearer [hidden]", text)
        return records.SECRET_VALUE.sub("[hidden]", text)

    def _blank(self, answer, given):
        values = sorted((v for v in given.values() if isinstance(v, str) and v), key=len, reverse=True)
        out = {}
        for key, item in answer.items():
            if isinstance(item, str):
                for value in values:
                    item = item.replace(value, "[hidden]")
                item = self.redact(item)
            out[key] = item
        return out

    def _home_dir(self):
        return self._home

    def _workspace(self):
        if self._folder is not None:
            return self._folder
        return Path(self.setting("WORKSPACE_BASE_PATH") or (self._home / "workspace"))

    def _run_path(self, client_id, run_id):
        names = []
        for value in (_named(client_id), run_id):
            if validate.problems(value, {"$ref": "#/$defs/id"}, _COMMON):
                raise Refusal(f"{value!r} is not an id")
            names.append(value.replace(":", "+"))  # a path carries no colon
        return "runs/" + "/".join(names)

    def _inside(self, client_id, run_id, path):
        base = self._run_path(client_id, run_id)
        if not isinstance(path, str):
            raise NotAvailable(f"{path!r} is not a file of this run")
        inner = path[len(base) + 1:] if path.startswith(base + "/") else path
        if Path(inner).is_absolute() or ".." in Path(inner).parts or inner.startswith(("~", "runs/")) or not Path(inner).parts:
            raise NotAvailable(f"{path!r} is not a file of this run")
        return f"{base}/{Path(inner).as_posix()}"

    def _cc_base(self):
        return (self._cc_url or self._settings.get("MISSION_CONTROL_URL") or "").strip().rstrip("/")

    # ---- the eight questions -------------------------------------------------------------------------
    def model_connection(self, role):
        found = self._models.get(role)
        if found is None and self._settings.get("UFA_MODEL_ROLES"):
            try:
                routes = json.loads(self._settings["UFA_MODEL_ROLES"])
            except (TypeError, ValueError):
                routes = None
            if isinstance(routes, dict):
                found = routes.get(role)
        if not isinstance(found, dict):
            return None
        try:
            return records.check_shape("model_connection", {**found, "role": role})
        except records.ContractError:
            return None

    def skill_folder(self, skill):
        try:
            number = int(skill)
        except (TypeError, ValueError):
            return None
        root = self._home_dir() / "skills"
        try:
            names = sorted(os.listdir(root))
        except OSError:
            return None
        for entry in names:
            match = re.match(r"^(\d+)(?:-|$)", entry)
            if match and int(match.group(1)) == number and (root / entry).is_dir():
                return str(root / entry)
        return None

    def run_child(self, argv, *, settings=(), optional_settings=(), environment=None, folder=None,
                  input_text=None, timeout_seconds=600):
        argv = list(argv)
        if not argv:
            raise Refusal("no program was named")
        missing = [name for name in settings if not self._settings.get(name)]
        if missing:
            raise NotAvailable("these settings are missing on this machine: " + ", ".join(missing))
        given = {name: self._settings[name] for name in (*settings, *optional_settings) if self._settings.get(name)}
        env = {"PATH": os.environ.get("PATH", os.defpath)}
        if self._settings.get("HOME"):  # the skills' own scripts find their tools and settings under it
            env["HOME"] = self._settings["HOME"]
        env.update(environment or {})
        env.update(given)
        if len(argv) > 1:  # Skill 71's runner and its look start their workers through Skill 71's own OpenClaw command
            name = Path(str(argv[1])).name
            if name == "swarm_runner.py":
                env["SKILL71_RUNTIME"] = "generic-shell"
                env["SKILL71_WORKER_CMD"] = SKILL71_OPENCLAW_EXEC
            elif name == "visual_repair.py":
                env["SKILL71_REVIEWER_CMD"] = SKILL71_OPENCLAW_EXEC
        try:
            done = subprocess.run(argv, env=env, cwd=folder, input=input_text, capture_output=True,
                                  text=True, timeout=timeout_seconds)
            answer = {"exit_code": done.returncode, "output": done.stdout or "",
                      "error_output": done.stderr or "", "timed_out": False}
        except subprocess.TimeoutExpired as exc:
            out = exc.stdout if isinstance(exc.stdout, str) else ""
            err = exc.stderr if isinstance(exc.stderr, str) else ""
            answer = {"exit_code": -1, "output": out, "error_output": err, "timed_out": True}
        except OSError as exc:
            raise NotAvailable(f"could not start {argv[0]}: {exc}") from None
        return records.check_shape("child_result", self._blank(answer, given))

    def store_connection(self):
        path = self._store_path or (self._home / "ufa" / "store.sqlite3")
        connector = self._connector
        if connector is None:
            try:
                from ufa.core.store import dialect  # F04's one connector
            except ImportError:
                raise NotAvailable("the store connector (ufa.core.store.dialect) is not installed on this machine") from None
            connector = dialect
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        return connector.connect(str(path))

    def run_folder(self, client_id, run_id):
        path = self._workspace() / self._run_path(client_id, run_id)
        path.mkdir(parents=True, exist_ok=True)
        return str(path)

    def keep_file(self, client_id, run_id, path, content):
        kept = self._inside(client_id, run_id, path)
        if validate.problems(kept, {"$ref": "#/$defs/workspace_path"}, _COMMON):
            raise Refusal(f"{path!r} is not a workspace path")
        self.run_folder(client_id, run_id)
        target = self._workspace() / kept
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return kept

    def fetch_file(self, client_id, run_id, path):
        try:
            return (self._workspace() / self._inside(client_id, run_id, path)).read_bytes()
        except OSError:
            raise NotAvailable(f"{path!r} is not a file of this run") from None

    def start_skill71_worker(self, client_id, run_id, role, instructions):
        _named(client_id)
        if role not in ("builder", "reviewer"):
            raise Refusal(f"a Skill 71 worker is a builder or a reviewer, not {role!r}")
        self._run_path(client_id, run_id)
        if self._worker_starter is None:
            return records.check_shape("worker", {
                "session_id": None, "state": "unavailable",
                "line": "No Skill 71 worker session runner is configured on this machine."})
        try:
            started = self._worker_starter(client_id, run_id, role, instructions)
        except Exception as exc:  # noqa: BLE001 - an unstarted worker is an answer, not a crash
            return records.check_shape("worker", {
                "session_id": None, "state": "unavailable",
                "line": self.redact(f"The worker session could not be started: {type(exc).__name__}.")})
        if isinstance(started, str):
            started = {"session_id": started, "state": "started", "line": f"The page {role} has started."}
        if not isinstance(started, dict):
            started = {"session_id": None, "state": "unavailable", "line": "The worker session did not start."}
        if started.get("state") == "started":
            session_id = started.get("session_id")
            if not session_id or session_id in self._worker_sessions:
                return records.check_shape("worker", {
                    "session_id": None, "state": "unavailable",
                    "line": "The worker runner gave no new session; two workers never share one."})
            self._worker_sessions.add(session_id)
        return records.check_shape("worker", started)

    def _openclaw(self, argv, *, folder=None, timeout_seconds=120, **environment):
        """One `openclaw` command, with the box's own OpenClaw settings: it reads its keys itself."""
        own = {name: value for name, value in self._settings.items() if name.startswith("OPENCLAW_") and isinstance(value, str)}
        return self.run_child(["openclaw", *argv], environment={**own, **environment}, folder=folder, timeout_seconds=timeout_seconds)

    def _worker_start(self, session, folder):
        """From OpenClaw 2026.8.1 `agent --local` refuses while the box's Gateway runs, and `agent exec`, new in that
        version, runs beside it in a session of its own. An older one answers with the help of plain `agent`."""
        asked = self._openclaw(["agent", "exec", "--help"])
        if asked["timed_out"] or asked["exit_code"] or "agent exec" in asked["output"]:
            return ["agent", "exec", "--cwd", folder]  # no answer: the start itself then says what is wrong
        if "--local" in asked["output"] and "--message-file" in asked["output"]:
            return ["agent", "--local", "--session-id", session]
        return None

    def _run_a_worker(self, client_id, run_id, role, instructions):
        """One Skill 71 worker session, the way Skill 71 starts its own reviewer. It has ended when this returns."""
        session, folder = f"ufa-{role}-{uuid.uuid4().hex}", self.run_folder(client_id, run_id)
        kept = self.keep_file(client_id, run_id, f"workers/{session}.md", f"The run folder is {folder}\nSend no message to anyone.\n\n{instructions}\n".encode("utf-8"))
        named = {"SKILL71_REVIEWER_SESSION": session} if role == "reviewer" else {}
        start = self._worker_start(session, folder)
        if start is None:
            return {"session_id": None, "state": "unavailable",
                    "line": "This box's OpenClaw is too old to start a page worker; update OpenClaw to 2026.8.1 or newer."}
        done = self._openclaw([*start, "--message-file", str(self._workspace() / kept)],
                              folder=folder, timeout_seconds=WORKER_SECONDS, OPENCLAW_SESSION_ID=session, **named)
        if done["timed_out"] or done["exit_code"]:
            return {"session_id": None, "state": "unavailable",
                    "line": "The worker session did not end in time." if done["timed_out"] else f"The worker session ended with code {done['exit_code']}."}
        return session

    def _tell_the_owner(self, client_id, text, message_key):
        """The owner's own chat, found by the box's one resolver, which never answers with an operator's."""
        resolver = Path(__file__).resolve().parents[4] / "shared-utils/resolve-owner-chat.sh"
        found = self.run_child(["bash", "-c", 'source "$1" && resolve_owner_chat_id', "ufa", str(resolver)],
                               optional_settings=("OPENCLAW_OWNER_CHAT_ID",), timeout_seconds=30)
        chat = found["output"].strip()
        if found["exit_code"] or not chat:
            return {"state": "unavailable", "line": "This box names no chat of the owner."}
        # Every command and tick is a process of its own, so what was said is kept on disk: one key is sent once.
        said = self._home / "ufa/owner-messages" / hashlib.sha256(f"{client_id}\n{message_key}".encode("utf-8")).hexdigest()
        said.parent.mkdir(parents=True, exist_ok=True)
        try:
            with said.open("x", encoding="utf-8") as mark:
                mark.write("unknown")
        except FileExistsError:
            return said.read_text(encoding="utf-8") or "unknown"
        done = self._openclaw(["message", "send", "--channel", "telegram", "--target", chat, "--message", text])
        if done["timed_out"] or done["exit_code"]:
            return "unknown"
        said.write_text("sent", encoding="utf-8")
        return "sent"

    def message_owner(self, client_id, text, *, message_key):
        _named(client_id)
        key = (client_id, message_key)
        if key in self._said:
            return self._said[key]
        if self._message_sender is None:
            answer = records.check_shape("owner_message", {
                "message_key": message_key, "state": "unavailable",
                "line": "No way to message the owner is configured on this machine."})
        else:
            try:
                told = self._message_sender(client_id, text, message_key)
            except Exception:  # noqa: BLE001 - an owner message never crashes the run
                told = {"state": "unknown", "line": "The message may or may not have been sent."}
            if told is True or told == "sent":
                told = {"state": "sent", "line": "Said to the owner."}
            elif isinstance(told, str) and told in ("unavailable", "unknown"):
                told = {"state": told, "line": told.replace("_", " ").capitalize() + "."}
            if not isinstance(told, dict):
                told = {"state": "unknown", "line": "The message may or may not have been sent."}
            answer = records.check_shape("owner_message", {"message_key": message_key, **told})
        if answer["state"] == "sent":
            self._said[key] = answer
            self.owner_messages.append(text)
        return answer

    def send_event(self, event):
        kind = records.event_kind(event)
        records.check(kind, event)
        if self.view == "absent":
            return _answer("absent", "Command Center is not set up on this machine.")
        if self.view == "down":
            return _answer("unreachable", "Command Center could not be reached.")
        if self.view is None and not self._cc_base():
            return _answer("absent", "Command Center is not set up on this machine.")
        if event["event_type"] == "run":
            path, body = "/api/funnel-runs", {"event_id": event["event_id"], "campaign": event["body"]["campaign"]}
        else:
            path = "/api/funnel-runs/" + urllib.parse.quote(event["run_id"], safe="") + "/events"
            body = event
        try:
            status, _parsed = self.cc_request("POST", path, body)
        except Exception:  # noqa: BLE001 - a view that is down loses nothing
            return _answer("unreachable", "Command Center could not be reached.")
        if 200 <= status < 300:
            return _answer("sent", "Stored.")
        if status in (404, 405, 501):
            if event["event_type"] == "run":
                return _answer("absent", "Command Center does not have the funnel-runs routes.")
            return _answer("unknown_run", "Command Center does not know this run yet.")
        if status in (400, 401, 403, 409, 422):
            return _answer("refused", "Command Center refused this event.")
        return _answer("unreachable", "Command Center could not be reached.")

    # ---- Command Center HTTP (the way 48-facebook-ad-generator/scripts/cc_board.py does) -------------
    def cc_request(self, method, path, body=None):
        """One signed JSON request to Command Center; (status, parsed JSON or None)."""
        base = self._cc_base()
        if not base:
            raise NotAvailable("Command Center's address (MISSION_CONTROL_URL) is not set on this machine")
        raw = json.dumps(body, separators=(",", ":")).encode("utf-8") if body is not None else b""
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        token = self.setting("MC_API_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        secret = self.setting("WEBHOOK_SECRET") or self.setting("CC_WEBHOOK_SECRET")
        if secret:
            headers["x-webhook-signature"] = hmac.new(str(secret).encode("utf-8"), raw, hashlib.sha256).hexdigest()
        return self._http(method, base + path, headers, raw if body is not None else None)


def _answer(state, line):
    return records.check_shape("event_answer", {"state": state, "line": line})


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _box_settings(home, environ):
    """The process's settings first, then the box's own settings file for a name it does not hold."""
    values = dict(environ)
    try:
        data = json.loads((Path(home) / "openclaw.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return values
    section = data.get("env") if isinstance(data, dict) else None
    env_vars = section.get("vars") if isinstance(section, dict) else None
    if isinstance(env_vars, dict):
        for key, value in env_vars.items():
            if key not in values and isinstance(value, str):
                values[key] = value
    return values


def _openclaw_root(settings):
    for name in ("OPENCLAW_ROOT", "OC_ROOT"):
        value = (settings.get(name) or "").strip()
        if value:
            return Path(value)
    home = Path(settings.get("HOME") or os.path.expanduser("~"))
    server = Path("/data/.openclaw")
    if server.is_dir() and not (home / ".openclaw").is_dir():
        return server
    return home / ".openclaw"


class _SameAddress(urllib.request.HTTPRedirectHandler):
    """Command Center's token goes to Command Center only: a redirect is an answer here, and is never followed."""

    def redirect_request(self, *_):
        return None


def _urllib_request(method, url, headers, body, timeout=15):
    req = urllib.request.Request(url, data=body if body is not None else None, headers={**headers, **host_header_for(url)}, method=method)
    try:
        with urllib.request.build_opener(_SameAddress).open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            status = resp.getcode()
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace") if exc.fp else ""
        status = exc.code
    try:
        parsed = json.loads(raw) if raw else None
    except ValueError:
        parsed = None
    return status, parsed

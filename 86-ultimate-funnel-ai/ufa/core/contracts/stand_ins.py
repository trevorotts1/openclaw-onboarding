"""A small stand-in for every interface, for tests only. Nothing here reaches a provider.

Each behaves like the real module where another feature can tell the difference, keeps everything in
memory and passes the same contract tests (contract_tests.py). Their ready answers are examples.json,
for the client `client-a`; any other client gets None, as an unknown client does.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import itertools
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import records, tables, validate
from .interfaces import (INTERFACES, QUESTIONS, Conflict, LostLease, NoClient, NotAuthorized, NotAvailable, Refusal,
                         StaleRevision)
from .records import time_text

EXAMPLE_CLIENT = "client-a"


class Clock:
    """A `now` that moves only when it is told to."""

    def __init__(self, start=datetime(2026, 12, 22, 14, 30, tzinfo=timezone.utc)):
        self.time = start

    def __call__(self):
        return self.time

    def forward(self, seconds):
        self.time += timedelta(seconds=seconds)


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


# ---- the two hosts -----------------------------------------------------------------------------------
def _real_child(argv, environment, folder, input_text, timeout_seconds):
    try:
        done = subprocess.run(argv, env={"PATH": os.environ.get("PATH", os.defpath), **environment}, cwd=folder,
                              input=input_text, capture_output=True, text=True, timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        return {"exit_code": -1, "output": "", "error_output": "", "timed_out": True}
    return {"exit_code": done.returncode, "output": done.stdout, "error_output": done.stderr, "timed_out": False}


class OpenClawHostStandIn:
    """`folder` is an empty folder the test owns: the workspace. `connect` returns a database connection.
    `child(argv, environment, folder, input_text, timeout_seconds)` answers in place of a real process.
    `view` is up, down, absent, or new (it has not heard of the campaign yet)."""
    name = "openclaw"
    view = "up"
    models = {"writer": {"address": "http://127.0.0.1:9001/v1", "wire_format": "openai_chat", "key_name": "MODEL_API_KEY",
                         "model": "writer-model", "local": False},
              "reviewer": {"address": "http://127.0.0.1:9001/v1", "wire_format": "openai_chat", "key_name": "MODEL_API_KEY",
                           "model": "reviewer-model", "local": False},
              "checker": {"address": "http://127.0.0.1:9002/v1", "wire_format": "openai_chat", "key_name": None,
                          "model": "small-local-model", "local": True}}

    def __init__(self, folder, *, connect=None, settings=None, skills=None, child=None, view=None):
        self.folder, self.connect = Path(folder), connect
        self._settings, self.skills = dict(settings or {}), dict(skills or {})
        self.child = child or _real_child
        self.view = view or self.view
        self.children, self.workers, self.messages, self.sent, self.known_runs = [], [], {}, [], set()

    def model_connection(self, role):
        found = self.models.get(role)
        return records.check_shape("model_connection", {"role": role, **found}) if found else None

    def skill_folder(self, skill):
        return self.skills.get(skill)

    def run_child(self, argv, *, settings=(), optional_settings=(), environment=None, folder=None, input_text=None,
                  timeout_seconds=600):
        missing = [name for name in settings if not self._settings.get(name)]
        if missing:
            raise NotAvailable("these settings are missing on this machine: " + ", ".join(missing))
        given = {name: self._settings[name] for name in (*settings, *optional_settings) if self._settings.get(name)}
        self.children.append({"argv": list(argv), "settings": sorted(given)})
        answer = self.child(list(argv), {**(environment or {}), **given}, folder, input_text, timeout_seconds)
        for value in sorted(given.values(), key=len, reverse=True):
            answer = {key: item.replace(value, "[hidden]") if isinstance(item, str) else item for key, item in answer.items()}
        return records.check_shape("child_result", answer)

    def store_connection(self):
        if self.connect is None:
            raise NotAvailable("this stand-in was given no `connect` function")
        return self.connect()

    def _run_path(self, client_id, run_id):
        names = []
        for value in (_named(client_id), run_id):
            if validate.problems(value, {"$ref": "#/$defs/id"}, "common.json"):
                raise Refusal(f"{value!r} is not an id")
            names.append(value.replace(":", "+"))  # a path carries no colon and an id no plus sign
        return "runs/" + "/".join(names)

    def run_folder(self, client_id, run_id):
        path = self.folder / self._run_path(client_id, run_id)
        path.mkdir(parents=True, exist_ok=True)
        return str(path)

    def _inside(self, client_id, run_id, path):
        base = self._run_path(client_id, run_id)
        inner = path[len(base) + 1:] if path.startswith(base + "/") else path
        if Path(inner).is_absolute() or ".." in Path(inner).parts or inner.startswith(("~", "runs/")) or not Path(inner).parts:
            raise NotAvailable(f"{path!r} is not a file of this run")
        return f"{base}/{Path(inner).as_posix()}"

    def keep_file(self, client_id, run_id, path, content):
        kept = self._inside(client_id, run_id, path)
        self.run_folder(client_id, run_id)
        (self.folder / kept).parent.mkdir(parents=True, exist_ok=True)
        (self.folder / kept).write_bytes(content)
        return kept

    def fetch_file(self, client_id, run_id, path):
        try:
            return (self.folder / self._inside(client_id, run_id, path)).read_bytes()
        except OSError:
            raise NotAvailable(f"{path!r} is not a file of this run") from None

    def start_skill71_worker(self, client_id, run_id, role, instructions):
        _named(client_id)
        if role not in ("builder", "reviewer"):
            raise Refusal(f"a Skill 71 worker is a builder or a reviewer, not {role!r}")
        self.workers.append({"client_id": client_id, "run_id": run_id, "role": role, "instructions": instructions})
        return records.check_shape("worker", {"session_id": f"{self.name}-{role}-{len(self.workers)}", "state": "started",
                                              "line": f"The page {role} has started."})

    def message_owner(self, client_id, text, *, message_key):
        self.messages.setdefault((_named(client_id), message_key), text)
        return records.check_shape("owner_message", {"message_key": message_key, "state": "sent", "line": "Said to the owner."})

    def send_event(self, event):
        records.check(records.event_kind(event), event)
        run = (event["client_id"], event["run_id"])
        state = {"down": "unreachable", "absent": "absent"}.get(self.view, "sent")
        if state == "sent" and event["event_type"] == "run":
            self.known_runs.add(run)
        elif self.view == "new" and run not in self.known_runs:
            state = "unknown_run"
        if state == "sent" and event["event_id"] not in [e["event_id"] for e in self.sent]:
            self.sent.append(copy.deepcopy(event))
        return records.check_shape("event_answer", {"state": state, "line": state.replace("_", " ")})


class ClaudeNineHostStandIn(OpenClawHostStandIn):
    """The same answers from a machine that has only claude-nine: one router for every role, no view."""
    name = "claude-nine"
    view = "absent"
    models = {role: {**found, "address": "http://127.0.0.1:9128/v1", "key_name": "ROUTER_API_KEY"} if not found["local"] else found
              for role, found in OpenClawHostStandIn.models.items()}


# ---- the store -------------------------------------------------------------------------------------------
class ConnectionStandIn:
    """A connection that holds nothing: enough to see that a host opened one, and where."""

    def __init__(self, path):
        self.path = path

    def cursor(self):
        return self

    def commit(self):
        """Nothing to keep."""

    rollback = close = commit


class StoreConnectorStandIn:
    def __init__(self):
        self.opened = []

    def connect(self, path):
        self.opened.append(path)
        return ConnectionStandIn(path)


class StoreStandIn:
    """Records, commands, events, jobs and leases in one object, like the real store (F04). Everything is
    held as the encoded text, so a record is checked on the way in and again on the way out."""
    FINAL = ("done", "refused", "failed", "cancelled")
    origin = None  # of the command being carried out; a step or card event that names none is stored with it

    def __init__(self, *, host=None, now=None, stage_reporter=None):
        self.host, self.now, self.stage_reporter = host, now or Clock(), stage_reporter
        self._state = {"records": {}, "commands": {}, "events": [], "queue": [], "jobs": [], "leases": {}}
        self._open = None

    @contextlib.contextmanager
    def transaction(self, client_id, *, lease=None):
        if self._open not in (None, _named(client_id)):
            raise Refusal("another client's transaction is open")
        if lease is not None and not self._holds(lease):
            raise LostLease("another holder has taken over")
        outer, self._open, before = self._open, client_id, copy.deepcopy(self._state)
        try:
            yield self
        except BaseException:
            self._state = before
            raise
        finally:
            self._open = outer

    def _client(self, client_id):
        if self._open not in (None, _named(client_id)):
            raise Refusal("this transaction is for another client")
        return client_id

    # records
    def put(self, kind, record):
        schema = records.kind_of(kind)
        if schema in ("command", "result", "job") or schema in records.EVENTS or kind == "stored_record":
            raise Refusal(f"a {kind} is not written with put")
        text = records.encode(schema, record)
        if schema == "stored_record" and record["kind"] != kind:
            raise Refusal(f"the record says it is a {record['kind']}, not a {kind}")
        kept = self._state["records"].setdefault((self._client(record["client_id"]), kind, records.record_id(kind, record)), [])
        if kept and kept[-1] == text:
            return copy.deepcopy(record)
        if records.KINDS[schema].revisioned:
            if record["revision"] != len(kept) + 1:
                raise StaleRevision(f"the stored {kind} is at revision {len(kept)}; this one says {record['revision']}")
        elif kept:
            raise Conflict(f"this {kind} is already stored with other content")
        kept.append(text)
        return copy.deepcopy(record)

    def get(self, client_id, kind, record_id, *, revision=None):
        kept = self._state["records"].get((self._client(client_id), kind, record_id), [])
        if not kept or (revision is not None and not 1 <= revision <= len(kept)):
            return None
        return records.decode(records.kind_of(kind), kept[-1 if revision is None else revision - 1])

    def find(self, client_id, kind, *, run_id=None):
        found = [self.get(client_id, k, i) for c, k, i in self._state["records"] if (c, k) == (self._client(client_id), kind)]
        return [r for r in found if r and run_id in (None, r.get("run_id"))]

    # commands
    def begin_command(self, command):
        records.check("command", command)
        at, digest = time_text(self.now()), records.payload_digest(command)
        known = self._state["commands"].get((self._client(command["client_id"]), command["request_key"]))
        if known:
            if known["digest"] != digest:
                return records.result_for(command, "refused", "This request came before with other content.", at,
                                          failure_code="conflict", recovery_action="Send the new request with a key of its own.")
            if known["result"]:
                return records.decode("result", known["result"])
            return records.result_for(records.decode("command", known["command"]), "unknown",
                                      "This was begun and its answer is not known.", at)
        kind = records.TARGET_RECORDS.get(command["target"]["kind"])
        if kind:
            current = self.get(command["client_id"], kind, command["target"]["id"])
            revision = current["revision"] if current else 0
            if revision != command["expected_revision"]:
                return records.result_for(command, "refused", "It has changed since you last saw it.", at, failure_code="stale_revision",
                                          retry="after_fresh_diff", recovery_action="Look at the present version first.",
                                          prior_version=command["expected_revision"], observed_version=revision)
        self._state["commands"][(command["client_id"], command["request_key"])] = {
            "digest": digest, "command": records.encode("command", command), "result": None}
        return None

    def finish_command(self, result):
        text = records.encode("result", result)
        known = self._state["commands"].get((self._client(result["client_id"]), result["request_key"]))
        if not known:
            raise Refusal("this command was never begun")
        if known["result"] and known["result"] != text and records.decode("result", known["result"])["state"] in self.FINAL:
            raise Conflict("this command already has its final result")
        known["result"] = text
        return copy.deepcopy(result)

    def result_of(self, client_id, request_key):
        known = self._state["commands"].get((self._client(client_id), request_key))
        return records.decode("result", known["result"]) if known and known["result"] else None

    def open_commands(self, client_id, run_id):
        self._client(client_id)
        found = [(records.decode("command", k["command"]), k["result"] and records.decode("result", k["result"]))
                 for (c, _), k in self._state["commands"].items() if c == client_id]
        return [command for command, result in found
                if command["run_id"] == run_id and (not result or result["state"] not in self.FINAL)]

    # events
    def emit(self, event):
        kind = records.event_kind(event)
        given = records.encode(kind, event)
        client_id = self._client(event["client_id"])
        for stored in self._state["events"]:
            if (stored["client_id"], stored["event_id"]) == (client_id, event["event_id"]):
                if stored["given"] != given:
                    raise Conflict("this event id is already used for another event")
                return records.decode(kind, stored["text"])
        if self.origin and kind in ("step_event", "card_event") and "origin" not in event:
            event = {**event, "origin": copy.deepcopy(self.origin)}
        if kind == "step_event" and self.stage_reporter:
            event = self.stage_reporter.add_stage(event, self.get(client_id, "campaign", event["run_id"]),
                                                  self.events(client_id, event["run_id"]))
        text = records.encode(kind, event)
        self._state["events"].append({"client_id": client_id, "event_id": event["event_id"], "run_id": event["run_id"],
                                      "kind": kind, "given": given, "text": text})
        self._state["queue"].append((client_id, kind, text))
        return records.decode(kind, text)

    def events(self, client_id, run_id, *, after=None):
        self._client(client_id)
        found = [e for e in self._state["events"] if (e["client_id"], e["run_id"]) == (client_id, run_id)]
        ids = [e["event_id"] for e in found]
        if after is not None:
            found = found[ids.index(after) + 1:] if after in ids else found
        return [records.decode(e["kind"], e["text"]) for e in found]

    def deliver(self, client_id):
        mine, sent, answer = [q for q in self._state["queue"] if q[0] == self._client(client_id)], 0, None
        for item in mine if self.host else ():
            event = records.decode(item[1], item[2])
            answer = self.host.send_event(event)["state"]
            campaign = self.get(client_id, "campaign", event["run_id"]) if answer == "unknown_run" else None
            if campaign:
                run_event = records.new("named_event", **{k: campaign[k] for k in records.SCOPE}, event_id=f"run:{event['run_id']}",
                                        occurred_at=event["occurred_at"], event_type="run", body={"campaign": campaign})
                if self.host.send_event(run_event)["state"] == "sent":
                    answer = self.host.send_event(event)["state"]
            if answer != "sent":
                break
            self._state["queue"].remove(item)
            sent += 1
        return records.check_shape("delivery", {"sent": sent, "left": len(mine) - sent, "last_answer": answer})

    # jobs
    def _job(self, client_id, job_id):
        for job in self._state["jobs"]:
            if (job["client_id"], job["job_id"]) == (self._client(client_id), job_id):
                return job
        raise Refusal(f"there is no job {job_id!r}")

    def _expire(self):
        for job in self._state["jobs"]:
            if job["state"] == "running" and job["claimed_until"] <= time_text(self.now()):
                job.update(state="queued", runner=None, claimed_until=None)

    def add_job(self, job):
        records.check("job", job)
        for known in self._state["jobs"]:
            if (known["client_id"], known["request_key"]) == (self._client(job["client_id"]), job["request_key"]):
                if any(known[k] != job[k] for k in ("run_id", "step", "action", "inputs")):
                    raise Conflict("this job key is already used for another step")
                return copy.deepcopy(known)
        if any(j["client_id"] == job["client_id"] and j["job_id"] == job["job_id"] for j in self._state["jobs"]):
            raise Conflict("this job id is already used")
        self._state["jobs"].append(copy.deepcopy(job))
        return copy.deepcopy(job)

    def claim_job(self, client_id, runner, seconds, *, run_id=None, doer=None, job_id=None):
        self._client(client_id)
        self._expire()
        for job in self._state["jobs"]:
            if job["client_id"] == client_id and job["state"] == "queued" and run_id in (None, job["run_id"]) and doer in (None, job["doer"]) and job_id in (None, job["job_id"]):
                job.update(state="running", runner=runner, claimed_until=time_text(self.now() + timedelta(seconds=seconds)))
                return copy.deepcopy(records.check("job", job))
        return None

    def finish_job(self, client_id, job_id, runner, state, *, result_ref=None):
        if state not in ("done", "failed", "waiting"):
            raise Refusal(f"a job is finished as done, failed or waiting, not {state!r}")
        self._expire()
        job = self._job(client_id, job_id)
        if (job["state"], job["runner"]) != ("running", runner):
            raise LostLease("this runner no longer holds the job")
        job.update(state=state, claimed_until=None, result_ref=result_ref)
        return copy.deepcopy(records.check("job", job))

    def wake_job(self, client_id, job_id):
        job = self._job(client_id, job_id)
        if job["state"] != "waiting":
            raise Refusal("only a waiting job can be woken")
        job.update(state="queued", runner=None)
        return copy.deepcopy(job)

    def stop_jobs(self, client_id, run_id, *, doer=None):
        self._client(client_id)
        self._expire()
        stopped = [j for j in self._state["jobs"] if (j["client_id"], j["run_id"]) == (client_id, run_id)
                   and j["state"] in ("queued", "waiting") and doer in (None, j["doer"])]
        for job in stopped:
            job.update(state="stopped")
        return [job["job_id"] for job in stopped]

    def jobs(self, client_id, run_id):
        self._client(client_id)
        self._expire()
        return [copy.deepcopy(j) for j in self._state["jobs"] if (j["client_id"], j["run_id"]) == (client_id, run_id)]

    # leases
    def _holds(self, lease):
        held = self._state["leases"].get((lease["client_id"], lease["name"]))
        return bool(held) and (held["holder"], held["epoch"]) == (lease["holder"], lease["epoch"]) and held["until"] > time_text(self.now())

    def take_lease(self, client_id, name, holder, seconds):
        held = self._state["leases"].get((self._client(client_id), name))
        now, epoch = time_text(self.now()), 1
        if held:
            if held["holder"] != holder and held["until"] > now:
                return None
            epoch = held["epoch"] + (held["holder"] != holder or held["until"] <= now)
        lease = {"client_id": client_id, "name": name, "holder": holder, "epoch": epoch,
                 "until": time_text(self.now() + timedelta(seconds=seconds))}
        self._state["leases"][(client_id, name)] = lease
        return dict(records.check_shape("lease", lease))

    def give_back(self, lease):
        if self._holds(lease):
            self._state["leases"][(lease["client_id"], lease["name"])]["until"] = time_text(self.now())


# ---- any module that carries out actions, and any that answers questions ------------------------------------
class ModuleStandIn:
    """Stands in for the module `name`. `world` is works, refuses (the provider says no) or no_answer
    (something was sent and nothing came back). `outputs` holds {action: details, or a function of the
    command}; without it the frozen example answers. `answers` does the same for the questions."""

    def __init__(self, name, *, now=None, world="works", outputs=None, answers=None):
        if name not in INTERFACES:
            raise LookupError(f"there is no interface named {name!r}")
        self.module, self.now, self.world = name, now or Clock(), world
        self.outputs, self.answers, self.handled = dict(outputs or {}), dict(answers or {}), []

    def handle(self, command):
        records.check("command", command)
        action, at = tables.actions().get(command["action"]), time_text(self.now())
        if not action or action["module"] != self.module:
            return records.result_for(command, "refused", "This is not something this part can do.", at, failure_code="unsupported",
                                      recovery_action="Ask for it in another way.")
        if action["approval"] and not command["approval_refs"]:
            return records.result_for(command, "refused", "This needs the owner's yes first.", at, failure_code="not_authorized",
                                      retry="after_owner", recovery_action="Ask the owner.")
        self.handled.append(copy.deepcopy(command))
        if self.world == "refuses":
            return records.result_for(command, "failed", "The provider refused it.", at, failure_code="provider_refused",
                                      recovery_action="Read what the provider says.")
        if self.world == "no_answer":
            return records.result_for(command, "unknown", "It was sent and no answer came back.", at)
        outputs = self.outputs.get(command["action"], action["example"]["outputs"])
        outputs = outputs(command) if callable(outputs) else copy.deepcopy(outputs)
        return records.result_for(command, "done", f"{action['words']}: done.", at, details=outputs,
                                  object_refs=[dict(command["target"])])

    def __getattr__(self, method):
        question = QUESTIONS.get(self.__dict__.get("module"), {}).get(method)
        if question is None:
            raise AttributeError(method)

        def ask(client_id, *args, **more):
            _named(client_id)
            if method in self.answers:
                answer = self.answers[method]
                return answer(client_id, *args, **more) if callable(answer) else copy.deepcopy(answer)
            return example_answer(question) if client_id == EXAMPLE_CLIENT else None
        return ask


def stored(kind, body, *, record_id="record-1", revision=1, client_id=EXAMPLE_CLIENT, run_id="run-a"):
    """A stored_record of a kind a feature chose, for a test."""
    return records.new("stored_record", client_id=client_id, workspace_id="workspace-a", location_id="location-a", run_id=run_id,
                       kind=kind, record_id=record_id, revision=revision, body=body)


def example_answer(question):
    examples = tables.examples()
    if question.returns.startswith("kind:"):
        kind = question.returns[5:]
        value = stored(kind, copy.deepcopy(examples["shapes"][kind]), record_id=question.args[-1])
    else:
        value = copy.deepcopy(examples["contracts"].get(question.returns) or examples["shapes"][question.returns])
    return [value] if question.many else value


# ---- permission -----------------------------------------------------------------------------------------------
class ApprovalsStandIn(ModuleStandIn):
    """`owner_decides` is the owner, for a test. The engine has no such call and must never look for one."""

    def __init__(self, *, now=None, world="works"):
        super().__init__("approvals", now=now, world=world)
        self._approvals = {}
        self.outputs["approval.ask"] = self._ask

    def _ask(self, command):
        for known in self._approvals.values():
            if (known["client_id"], known["run_id"], known["request"]) == (command["client_id"], command["run_id"], command["inputs"]["request"]):
                return {"approval_id": known["approval_id"], "status": "approved" if known["status"] == "approved" else "pending"}
        approval_id = f"approval-{len(self._approvals) + 1}"
        self.plant({"approval_id": approval_id, **{k: command[k] for k in ("client_id", "location_id", "run_id")},
                    "request": copy.deepcopy(command["inputs"]["request"]), "status": "pending", "decided_by": None,
                    "decided_at": None, "decided_in": None})
        return {"approval_id": approval_id, "status": "pending"}

    def plant(self, approval):
        """Put any approval there as it is, a wrong one too, so a test can see it refused."""
        self._approvals[(approval["client_id"], approval["approval_id"])] = copy.deepcopy(approval)

    def owner_decides(self, client_id, approval_id, status, *, decided_in="chat"):
        """The first decision stands; a second one gets it back."""
        approval = self._approvals[(client_id, approval_id)]
        if approval["status"] == "pending":
            approval.update(status=status, decided_by={"kind": "owner", "id": "owner-1"}, decided_at=time_text(self.now()), decided_in=decided_in)
        return copy.deepcopy(approval)

    def read(self, client_id, approval_id):
        return copy.deepcopy(self._approvals.get((_named(client_id), approval_id)))

    def copy_for_publish_gate(self, client_id, run_id, approval_id, page_ids):
        approval = self.read(client_id, approval_id)
        if not approval or approval["status"] != "approved" or approval["request"]["kind"] != "publish" or approval["run_id"] != run_id:
            raise NotAuthorized("this is not an owner's decided yes to publish")
        return records.check_shape("publish_gate", {"approval_ref": approval_id, "store_folder": f"runs/{client_id}/{run_id}/publish-approvals"})


class AuthorityStandIn:
    def __init__(self, approvals, *, store=None, now=None):
        self.approvals, self.store, self.now = approvals, store or StoreStandIn(now=now), now or Clock()

    def check(self, command, kind, object_ref, *, amount=None):
        reasons = ["the command names no approval"]
        for approval_id in command["approval_refs"]:
            approval = self.approvals.read(command["client_id"], approval_id)
            reasons = self._against(approval, command, kind, object_ref, amount)
            if not reasons:
                request = approval["request"]
                return records.check_shape("grant", {
                    "grant_id": f"grant:{approval_id}", "approval_id": approval_id, "client_id": command["client_id"],
                    "location_id": command["location_id"], "kind": kind, "actor": approval["decided_by"]["id"], "action": command["action"],
                    "object": dict(object_ref), "amount": amount, "expires_at": request["expires_at"], "recovery": request["undo"]})
        raise NotAuthorized("; ".join(reasons))

    def _against(self, approval, command, kind, object_ref, amount):
        if not approval:
            return ["there is no such approval for this client"]
        request, reasons = approval["request"], []
        if approval["status"] != "approved":
            reasons.append(f"the approval is {approval['status']}")
        if (approval["decided_by"] or {}).get("kind") != "owner":
            reasons.append("the owner did not decide it")
        if (approval["location_id"], approval["run_id"]) != (command["location_id"], command["run_id"]):
            reasons.append("it is for another location or campaign")
        if request["kind"] != kind or request["action"] not in tables.approved_as(command["action"]):
            reasons.append("it is for another action")
        if request["object"] != object_ref:
            reasons.append("it is for another version or another thing")
        if request["expires_at"] <= time_text(self.now()):
            reasons.append("it has run out")
        limit = request["amount"]
        if (amount is None) != (limit is None) or (amount and (amount["currency"] != limit["currency"] or amount["amount_minor"] > limit["amount_minor"])):
            reasons.append("it does not cover this amount")
        return reasons

    def interrupt(self, client_id, run_id):
        return records.check_shape("interruption", {
            "stopped_jobs": self.store.stop_jobs(client_id, run_id),
            "to_reconcile": [command["command_id"] for command in self.store.open_commands(client_id, run_id)]})


class ModelsStandIn:
    def __init__(self, host, *, local_only=False):
        self.host, self.local_only = host, local_only

    def connection(self, role, *, avoid_model=None):
        found = self.host.model_connection(role)
        if not found:
            raise NotAvailable(f"no model is set for the role {role!r}")
        if avoid_model is not None and found["model"] == avoid_model:
            raise NotAvailable(f"the only model for the role {role!r} is the one to avoid")
        if self.local_only and not found["local"]:
            raise NotAvailable("only local models may be used, and this role has none")
        return found


# ---- steps and hand-overs ----------------------------------------------------------------------------------------
class StageReporterStandIn:
    """K03 owns the real table of steps and stages; this one goes by the first word of the step's name."""
    BY_WORD = {"campaign": "plan", "access": "plan", "site": "plan", "offer": "plan", "audiences": "plan", "pages": "plan", "ads": "ads",
               "pictures": "pictures", "page": "pages", "form": "follow-up", "follow_up": "follow-up", "tracking": "follow-up", "journey": "follow-up"}
    LAST = ("pages.plan", "ads.launch", "pictures.store", "page.publish", "follow_up.turn_on")
    CHECKS = ("pictures.check", "page.check", "page.look")

    def stage_of(self, step):
        return self.BY_WORD[step.split(".")[0]] if tables.steps().get(step, {}).get("on_board") else None

    def add_stage(self, event, campaign, earlier_events):
        event, stage = dict(event), self.stage_of(event["step"])
        if "origin" not in event and campaign and "origin" in campaign:
            event["origin"] = dict(campaign["origin"])
        if stage:
            state = "checking" if event["step"] in self.CHECKS else "working"
            if event["state"] == "failed":
                state = "failed"
            elif event["state"] == "waiting" and "approval_id" in event:
                state = "waiting_on_owner"
            elif event["state"] == "done" and event["step"] == "campaign.cancel":
                state = "cancelled"
            elif event["state"] == "done" and event["step"] in self.LAST and "result_ref" in event:
                state = "done"
            event.update(stage=stage, stage_state=state)
        return records.check("step_event", event)

    def work_order_allowed(self, campaign, doer, origin):
        door = (origin or campaign.get("origin") or {"door": "chat"})["door"]
        return doer == "agent" and campaign["working_mode"] == "do_it_for_me" and door in ("chat", "schedule")


class WorkOrdersStandIn:
    """`board` is up or down."""

    def __init__(self, store, *, stage_reporter=None, now=None, board="up"):
        self.store, self.reporter, self.now, self.board = store, stage_reporter or StageReporterStandIn(), now or Clock(), board
        self.cards = {}

    def queue_step(self, campaign, step, action, inputs, *, doer, department=None, origin=None):
        key = hashlib.sha256(records.canonical([campaign["client_id"], campaign["run_id"], step, action, inputs]).encode()).hexdigest()[:24]
        return self.store.add_job(records.new(
            "job", **{k: campaign[k] for k in records.SCOPE}, job_id=f"job:{key}", request_key=f"step:{key}", step=step, action=action, inputs=inputs,
            doer=doer, department=department, state="queued", created_at=time_text(self.now()), runner=None, claimed_until=None,
            result_ref=None, **({"origin": origin} if origin else {})))

    def post_work_order(self, campaign, job):
        stage, card, reason = self.reporter.stage_of(job["step"]), None, None
        if not stage or not job["department"] or not self.reporter.work_order_allowed(campaign, job["doer"], job.get("origin")):
            reason = "No agent of a department does this step."
        elif self.board != "up":
            reason = "The board cannot be reached. Say go and I will do the next step."
        else:
            card = self.cards.setdefault((campaign["client_id"], campaign["run_id"], stage), f"card-{len(self.cards) + 1}")
        return records.check_shape("work_order", {"posted": card is not None, "card_ref": card, "job_id": job["job_id"], "reason": reason})


class DispatcherStandIn:
    """Its own three actions and the no-model ones of other modules answer with their frozen examples
    until a test registers something else in `handlers`."""
    module = "dispatcher"

    def __init__(self, store, *, now=None):
        self.store, self.now, self.handlers, self._inputs, self._no_model = store, now or Clock(), {}, {}, []
        for name, action in tables.actions().items():
            if action["no_model"] or action["module"] == self.module:
                self.register(name, action["inputs"], ModuleStandIn(action["module"], now=self.now).handle, no_model=action["no_model"])

    def register(self, action, input_schema, handler, *, no_model=False):
        if action in self.handlers:
            raise Conflict(f"the action {action!r} is already registered")
        self.handlers[action], self._inputs[action] = handler, input_schema
        if no_model:
            self._no_model.append(action)

    def no_model_commands(self):
        return tuple(self._no_model)

    def submit(self, command):
        records.check("command", command)
        if command["action"] not in self.handlers:
            return records.result_for(command, "refused", "I do not know how to do that.", time_text(self.now()), failure_code="unsupported",
                                      recovery_action="Ask for it in another way.")
        broken = validate.problems(command["inputs"], self._inputs[command["action"]], "actions.json", "inputs")
        if broken:
            raise records.ContractError("command", broken)
        return self.store.begin_command(command) or self.store.finish_command(self.handlers[command["action"]](command))

    handle = submit


# ---- pages and routes ------------------------------------------------------------------------------------------------
class RoutesStandIn(ModuleStandIn):
    """The tag rule, the default and what takes traffic. F21 has all seven rules; here a page that sets
    any other rule section is never chosen."""

    def __init__(self, destinations=None, *, now=None, world="works"):
        super().__init__("routes", now=now, world=world)
        self.destinations = destinations if destinations is not None else [tables.examples()["contracts"]["destination"]]

    def _of(self, client_id, run_id):
        return [d for d in self.destinations if (d["client_id"], d["run_id"]) == (_named(client_id), run_id)]

    def resolve(self, client_id, run_id, labels):
        mine = self._of(client_id, run_id)
        fits = [d for d in mine if labels.get("aud") in [p["rules"].get("audience_tag") for p in d["pages"] if p["rules"]]]
        found, precision = (fits[0], "own_answer" if labels.get("pick") == "1" else "ad_set") if len(fits) == 1 else (mine[0] if mine else None, "default")
        return records.check_shape("resolved_source", {
            "promise_id": found and found["promise_id"], "destination_id": found and found["destination_id"],
            "source_precision": precision if found else "unknown", "link_version": found and found["link_version"]})

    def choose_page(self, destination, click):
        live = {p["page_key"]: p for p in destination["pages"] if p["state"] == "published"}
        tag, own = click["labels"].get("aud"), click["labels"].get("pick") == "1"
        key, precision, reason = None, "default", "Nothing fits better, so this is the main page."
        if tag in destination["approved_tags"]:
            key = next((k for k, p in live.items() if p["rules"] == {"audience_tag": tag}), None)
        if not own and click["remembered_page"] in live:
            key, precision, reason = click["remembered_page"], "visit", "The page this visitor saw before."
        elif key:
            precision = "own_answer" if own else {"message": "known_contact_link"}.get(click["link_from"], "ad_set")
            reason = f"The link carries the tag {tag}."
        else:
            key = destination["default_page_key"]
        return records.check_shape("page_choice", {"page_key": key, "source_precision": precision, "reason": reason})

    def page_versions(self, destination, page_key, test):
        page = next((p for p in destination["pages"] if p["page_key"] == page_key), None)
        live = bool(page) and page["state"] == "published"
        split = live and bool(test) and test["route"] == {"destination_id": destination["destination_id"], "page_key": page_key} \
            and test["state"] == "collecting" and len(page["versions"]) == 2
        return records.check_shape("page_versions", {"takes_traffic": live, "versions": ["A", "B"] if split else ["A"] if live else []})

    def links(self, client_id, run_id):
        found = [records.check_shape("link", {"page_key": p["page_key"], "audience_tag": p["rules"].get("audience_tag"), "place": place,
                                              "address": p["address"] + (f"?aud={p['rules']['audience_tag']}" if p["rules"].get("audience_tag") else "")})
                 for d in self._of(client_id, run_id) for p in d["pages"] if p["address"] for place in ("meta", "email")]
        return found or None


class ChooserStandIn:
    MARK = "<script>/* ufa chooser stand-in */"

    def script(self, destination):
        return f"{self.MARK} var pages = {records.canonical({p['page_key']: p['address'] for p in destination['pages'] if p['address']})};</script>"

    def carried_by(self, html):
        return html.lstrip().startswith(self.MARK)


# ---- numbers and tests ----------------------------------------------------------------------------------------------------
def _within(period, moment):
    return period is None or (moment is not None and period["start"] <= moment < period["end"])


class OutcomesStandIn:
    def __init__(self):
        self._lines = []

    def record(self, line):
        records.check("assignment_outcome", line)

        def same(old, *fields):
            return all(line[f] is not None and old[f] == line[f] for f in fields)
        for old in self._lines:
            if (old["client_id"], old["location_id"]) != (line["client_id"], line["location_id"]):
                continue
            if (same(old, "record_id") or same(old, "event_source", "provider_key")
                    or (line["record_type"] == old["record_type"] == "outcome" and same(old, "outcome_kind", "outcome_key"))
                    or (line["record_type"] == old["record_type"] == "assignment" and same(old, "experiment_id", "unit_id"))):
                return False
        self._lines.append(copy.deepcopy(line))
        return True

    def lines(self, client_id, location_id, run_id, *, period=None):
        mine = [x for x in self._lines if (x["client_id"], x["location_id"], x["run_id"]) == (_named(client_id), location_id, run_id)]
        return [copy.deepcopy(x) for x in mine if _within(period, x["event_at"])] if mine else None

    def counts(self, client_id, location_id, run_id, *, experiment_id=None, arm=None, period=None, mature_before=None):
        mine = [x for x in self.lines(client_id, location_id, run_id) or [] if x["environment"] == "live"
                and experiment_id in (None, x["experiment_id"]) and arm in (None, x["arm"])]
        if not mine:
            return None
        mine = [x for x in mine if _within(period, x["assigned_at"] if experiment_id else x["event_at"])]
        # The last word on a business result is its latest status.
        last = {x["outcome_key"]: x for x in sorted((x for x in mine if x["outcome_key"]), key=lambda x: x["event_at"])}
        confirmed = [x for x in last.values() if x["status"] in ("confirmed", "attended")]
        assigned = {x["unit_id"] for x in mine if x["record_type"] == "assignment"}
        old_enough = {x["unit_id"] for x in mine if x["record_type"] == "outcome" and mature_before and x["event_at"] < mature_before}

        def by_kind(lines):
            return {kind: sum(x["outcome_kind"] == kind for x in lines) for kind in sorted({x["outcome_kind"] for x in lines})}
        return records.check_shape("outcome_counts", {
            "assigned": len(assigned) or None, "by_kind": by_kind(confirmed), "unattributed": sum(x["page_key"] is None for x in confirmed),
            "mature_by_kind": by_kind([x for x in confirmed if x["unit_id"] in old_enough]) if mature_before else None})


class ReconciliationStandIn:
    def __init__(self):
        self.sources = {}

    def register_source(self, name, read):
        if name in self.sources:
            raise Conflict(f"the source {name!r} is already registered")
        self.sources[name] = read

    def reconcile(self, client_id, run_id, period):
        _named(client_id)
        rows = []
        for name, read in self.sources.items():
            reading = read(client_id, run_id, period)
            rows.append({"name": name, "state": "fresh" if reading else "missing", "read_at": reading and reading["read_at"],
                         "total": reading and reading["total"], "spend": reading and reading["spend"],
                         "given_by_owner": bool(reading) and reading["given_by_owner"]})
        gaps = [f"{row['name']}: not counted" for row in rows if row["total"] is None]
        return records.check_shape("reconciliation", {"period": period, "sources": rows, "gaps": gaps, "unmatched": [], "corrections": [],
                                                      "trusted": bool(rows) and not gaps})


class DecisionsStandIn:
    """It does no statistics: with trusted numbers it gives the `verdict` the test chose. F44 has the
    arithmetic."""

    def __init__(self, *, verdict="inconclusive", now=None):
        self.verdict, self.now = verdict, now or Clock()

    def decide(self, experiment, a, b, reconciliation):
        def arm(counts):
            visitors, outcomes = counts["assigned"], counts["by_kind"].get(experiment["outcome"]["metric"], 0)
            return {"visitors": visitors, "outcomes": outcomes, "rate": outcomes / visitors}
        verdict = self.verdict if reconciliation["trusted"] and a["assigned"] and b["assigned"] else "repair"
        numbers = None
        if verdict not in ("repair", "wait"):
            left, right = arm(a), arm(b)
            difference = round((right["rate"] - left["rate"]) * 100, 6)
            numbers = {"a": left, "b": right, "difference_points": difference, "z": 0.0, "interval_points": [difference, difference],
                       "winner": {"recommend_b": "B", "keep_a": "A"}.get(verdict), "quality_ok": None}
        return records.new("decision", **{k: experiment[k] for k in records.SCOPE}, decision_id=f"decision:{experiment['experiment_id']}",
                           experiment_id=experiment["experiment_id"], page_key=experiment["route"]["page_key"], idea=experiment["version_b"]["idea"],
                           page_kind=experiment["page_kind"], visitor_temperature=experiment["visitor_temperature"], metric=experiment["outcome"]["metric"], verdict=verdict, number_verdict=numbers,
                           reason=f"The stand-in answers {verdict}.", cutoff=time_text(self.now()), decided_at=time_text(self.now()),
                           evidence=f"runs/{experiment['run_id']}/tests/{experiment['experiment_id']}.json")


class LearningLedgerStandIn:
    IDEAS = ("B0", "B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8")

    def __init__(self):
        self.lines = []

    def next_idea(self, client_id, page_kind, visitor_temperature, *, not_possible=()):
        tried = {d["idea"] for d in self.lines if (d["client_id"], d["page_kind"], d["visitor_temperature"]) == (_named(client_id), page_kind, visitor_temperature)}
        return next((idea for idea in self.IDEAS if idea not in tried and idea not in not_possible), None)

    def add(self, decision):
        records.check("decision", decision)
        if not decision["number_verdict"]:
            raise Refusal("a decision with no number verdict teaches nothing")
        self.lines.append(copy.deepcopy(decision))


EXPLICIT = {
    "host": (OpenClawHostStandIn, ClaudeNineHostStandIn),
    "store_connector": (StoreConnectorStandIn,),
    **dict(zip(("records", "command_log", "emitter", "job_queue", "leases"), itertools.repeat((StoreStandIn,)))),
    "authority": (AuthorityStandIn,), "approvals": (ApprovalsStandIn,), "models": (ModelsStandIn,), "stage_reporter": (StageReporterStandIn,),
    "work_orders": (WorkOrdersStandIn,), "dispatcher": (DispatcherStandIn,), "routes": (RoutesStandIn,), "chooser": (ChooserStandIn,),
    "outcomes": (OutcomesStandIn,), "reconciliation": (ReconciliationStandIn,), "decisions": (DecisionsStandIn,),
    "learning_ledger": (LearningLedgerStandIn,),
}
STAND_INS = {name: EXPLICIT.get(name, (ModuleStandIn,)) for name in INTERFACES}

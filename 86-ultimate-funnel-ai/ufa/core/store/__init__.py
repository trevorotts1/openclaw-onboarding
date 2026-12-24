"""F04: durable commands and receipts. One transactional store behind the five interfaces of F04
(records, command_log, emitter, job_queue, leases), and the one connector a host opens its database with.

    from ufa.core.store import Store, StoreConnector

The store gets its database connection from the host (`host.store_connection`) and never opens a file or
builds a path itself. Every statement is a plain string in queries.py, checked by SQL-RULES.md; the few
lines that differ by database live in dialect.py alone.
"""
from __future__ import annotations

import contextlib
import copy
from datetime import timedelta

from ..contracts import records
from ..contracts.interfaces import Conflict, LostLease, NoClient, Refusal, StaleRevision
from ..contracts.records import time_text
from . import dialect, queries
from .dialect import StoreConnector

# The engine version stamped on a store. A store written by another major version refuses to be written.
ENGINE_VERSION = "1.0"
FINAL_STATES = ("done", "refused", "failed", "cancelled")
TABLES = ("store_meta",)


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _major(version):
    return str(version).split(".", 1)[0]


class StoreVersionMismatch(Refusal):
    """The store was written by an engine of another major version. Nothing is written."""
    code = "unsupported_version"


class Store:
    """Records, the command log, the emitter, the job queue and leases, in one store (F04)."""

    origin = None  # of the command being carried out; a step or card event that names none is stored with it

    def __init__(self, *, host, now, stage_reporter=None):
        self.host, self.now, self.stage_reporter = host, now, stage_reporter
        self._conn = host.store_connection()
        self._client = None
        self._depth = 0
        self._ready = False
        self._stored_version = None

    # ---- connection, stamp and the writing boundary ---------------------------------------------------
    def _execute(self, sql, values=()):
        sql, args = dialect.adapt(sql, values)
        return self._conn.execute(sql, args)

    def _version_of(self):
        sql, args = dialect.adapt(queries.GET_META, ("engine_version",))
        row = self._conn.execute(sql, args).fetchone()
        return row[0] if row else None

    def _ready_once(self):
        if self._ready:
            return
        if not dialect.has_table(self._conn, "store_meta"):
            dialect.begin_write(self._conn)
            try:
                dialect.create_tables(self._conn)
                self._execute(queries.PUT_META_FIRST, ("engine_version", ENGINE_VERSION))
                dialect.commit(self._conn)
            except BaseException:
                dialect.rollback(self._conn)
                raise
        stored = self._version_of()
        if stored is None:
            dialect.begin_write(self._conn)
            try:
                self._execute(queries.PUT_META_FIRST, ("engine_version", ENGINE_VERSION))
                dialect.commit(self._conn)
            except BaseException:
                dialect.rollback(self._conn)
                raise
            stored = ENGINE_VERSION
        self._stored_version = stored
        self._ready = True
        if _major(stored) == _major(ENGINE_VERSION) and stored != ENGINE_VERSION:
            # Same major version: the store moves its stamp on to this engine.
            dialect.begin_write(self._conn)
            try:
                self._execute(queries.PUT_META, ("engine_version", ENGINE_VERSION))
                dialect.commit(self._conn)
            except BaseException:
                dialect.rollback(self._conn)
                raise
            self._stored_version = ENGINE_VERSION

    def _can_write(self):
        self._ready_once()
        return _major(self._stored_version) == _major(ENGINE_VERSION)

    def _writable(self):
        self._ready_once()
        if not self._can_write():
            raise StoreVersionMismatch(
                f"this store needs engine version {self._stored_version}: it was written by engine "
                f"{self._stored_version}, and this engine is {ENGINE_VERSION}, which refuses to write it")

    def _client_of(self, client_id):
        client_id = _named(client_id)
        if self._client is not None and self._client != client_id:
            raise Refusal("this transaction is for another client")
        return client_id

    def _run_write(self, client_id, fn):
        """Run `fn` in one writing transaction, or inside the transaction already open."""
        self._writable()
        if self._depth:
            return fn()
        dialect.begin_write(self._conn)
        dialect.lock_client(self._conn, client_id)
        self._depth = 1
        try:
            answer = fn()
        except BaseException:
            self._depth = 0
            dialect.rollback(self._conn)
            raise
        self._depth = 0
        dialect.commit(self._conn)
        return answer

    def _next_seq(self, sql, client_id):
        return self._execute(sql, (client_id,)).fetchone()[0]

    @contextlib.contextmanager
    def transaction(self, client_id, *, lease=None):
        client_id = self._client_of(client_id)
        self._writable()
        if lease is not None:
            lease = records.check_shape("lease", lease)
            if lease["client_id"] != client_id:
                raise LostLease("this lease is for another client")
            if not self._holds(lease):
                raise LostLease("another holder has taken over")
        outer = self._client
        self._client = client_id
        started = self._depth == 0
        if started:
            dialect.begin_write(self._conn)
            dialect.lock_client(self._conn, client_id)
        self._depth += 1
        try:
            yield self
        except BaseException:
            self._depth -= 1
            self._client = outer
            if started:
                dialect.rollback(self._conn)
            raise
        self._depth -= 1
        self._client = outer
        if started:
            dialect.commit(self._conn)

    # ---- records ---------------------------------------------------------------------------------
    def put(self, kind, record):
        schema = records.kind_of(kind)
        if schema in ("command", "result", "job") or schema in records.EVENTS or kind == "stored_record":
            raise Refusal(f"a {kind} is not written with put")
        text = records.encode(schema, record)
        if schema == "stored_record" and record["kind"] != kind:
            raise Refusal(f"the record says it is a {record['kind']}, not a {kind}")
        client_id = self._client_of(record["client_id"])
        record_id = records.record_id(kind, record)

        def write():
            rows = self._execute(queries.RECORD_REVS, (client_id, kind, record_id)).fetchall()
            kept = [row["text"] for row in rows]
            if kept and kept[-1] == text:
                return copy.deepcopy(record)
            if records.KINDS[schema].revisioned:
                if record["revision"] != len(kept) + 1:
                    raise StaleRevision(f"the stored {kind} is at revision {len(kept)}; this one says {record['revision']}")
                seq = rows[0]["seq"] if rows else self._next_seq(queries.NEXT_RECORD_SEQ, client_id)
                revision = record["revision"]
            else:
                if kept:
                    raise Conflict(f"this {kind} is already stored with other content")
                seq = self._next_seq(queries.NEXT_RECORD_SEQ, client_id)
                revision = 1
            self._execute(queries.INSERT_RECORD, (client_id, kind, record_id, revision, seq, record.get("run_id"), text))
            return copy.deepcopy(record)

        return self._run_write(client_id, write)

    def get(self, client_id, kind, record_id, *, revision=None):
        client_id = self._client_of(client_id)
        self._ready_once()
        if revision is not None:
            row = self._execute(queries.RECORD_AT, (client_id, kind, record_id, revision)).fetchone()
        else:
            row = self._execute(queries.RECORD_LATEST, (client_id, kind, record_id)).fetchone()
        return records.decode(records.kind_of(kind), row["text"]) if row else None

    def find(self, client_id, kind, *, run_id=None):
        client_id = self._client_of(client_id)
        self._ready_once()
        rows = self._execute(queries.RECORD_LATEST_ALL, (client_id, kind)).fetchall()
        found = [records.decode(records.kind_of(kind), row["text"]) for row in rows]
        return [record for record in found if run_id in (None, record.get("run_id"))]

    # ---- the command log ---------------------------------------------------------------------------
    def begin_command(self, command):
        records.check("command", command)
        client_id = self._client_of(command["client_id"])
        at, digest = time_text(self.now()), records.payload_digest(command)

        def write():
            known = self._execute(queries.COMMAND_BY_KEY, (client_id, command["request_key"])).fetchone()
            if known:
                if known["digest"] != digest:
                    return records.result_for(command, "refused", "This request came before with other content.", at,
                                              failure_code="conflict", recovery_action="Send the new request with a key of its own.")
                if known["result_text"]:
                    return records.decode("result", known["result_text"])
                return records.result_for(records.decode("command", known["command_text"]), "unknown",
                                          "This was begun and its answer is not known.", at)
            kind = records.TARGET_RECORDS.get(command["target"]["kind"])
            if kind:
                row = self._execute(queries.RECORD_LATEST, (client_id, kind, command["target"]["id"])).fetchone()
                revision = records.decode(records.kind_of(kind), row["text"])["revision"] if row else 0
                if revision != command["expected_revision"]:
                    return records.result_for(command, "refused", "It has changed since you last saw it.", at,
                                              failure_code="stale_revision", retry="after_fresh_diff",
                                              recovery_action="Look at the present version first.",
                                              prior_version=command["expected_revision"], observed_version=revision)
            seq = self._next_seq(queries.NEXT_COMMAND_SEQ, client_id)
            self._execute(queries.INSERT_COMMAND, (client_id, command["request_key"], seq, command["run_id"], digest,
                                                   records.encode("command", command)))
            return None

        return self._run_write(client_id, write)

    def finish_command(self, result):
        text = records.encode("result", result)
        client_id = self._client_of(result["client_id"])

        def write():
            known = self._execute(queries.COMMAND_BY_KEY, (client_id, result["request_key"])).fetchone()
            if not known:
                raise Refusal("this command was never begun")
            if known["result_text"] and known["result_text"] != text and known["result_state"] in FINAL_STATES:
                raise Conflict("this command already has its final result")
            self._execute(queries.SET_COMMAND_RESULT, (result["state"], text, client_id, result["request_key"]))
            return copy.deepcopy(result)

        return self._run_write(client_id, write)

    def result_of(self, client_id, request_key):
        client_id = self._client_of(client_id)
        self._ready_once()
        row = self._execute(queries.COMMAND_RESULT, (client_id, request_key)).fetchone()
        return records.decode("result", row["result_text"]) if row and row["result_text"] else None

    def open_commands(self, client_id, run_id):
        client_id = self._client_of(client_id)
        self._ready_once()
        rows = self._execute(queries.OPEN_COMMANDS, (client_id, run_id)).fetchall()
        return [records.decode("command", row["command_text"]) for row in rows if row["result_state"] not in FINAL_STATES]

    # ---- events and the outbound queue -------------------------------------------------------------
    def emit(self, event):
        kind = records.event_kind(event)
        given = records.encode(kind, event)
        client_id = self._client_of(event["client_id"])

        def write():
            known = self._execute(queries.EVENT_BY_ID, (client_id, event["event_id"])).fetchone()
            if known:
                if known["given_text"] != given:
                    raise Conflict("this event id is already used for another event")
                return records.decode(known["kind"], known["text"])
            stored = event
            if self.origin and kind in ("step_event", "card_event") and "origin" not in event:
                stored = {**event, "origin": copy.deepcopy(self.origin)}
            if kind == "step_event" and self.stage_reporter:
                row = self._execute(queries.RECORD_LATEST, (client_id, "campaign", event["run_id"])).fetchone()
                campaign = records.decode("campaign", row["text"]) if row else None
                stored = self.stage_reporter.add_stage(stored, campaign, self.events(client_id, event["run_id"]))
            text = records.encode(kind, stored)
            seq = self._next_seq(queries.NEXT_EVENT_SEQ, client_id)
            self._execute(queries.INSERT_EVENT, (client_id, event["event_id"], event["run_id"], kind, seq, given, text))
            self._execute(queries.INSERT_OUTBOX, (client_id, seq, event["event_id"], event["run_id"]))
            return records.decode(kind, text)

        return self._run_write(client_id, write)

    def events(self, client_id, run_id, *, after=None):
        client_id = self._client_of(client_id)
        self._ready_once()
        rows = self._execute(queries.EVENTS_FOR_RUN, (client_id, run_id)).fetchall()
        found = [records.decode(row["kind"], row["text"]) for row in rows]
        if after is not None:
            ids = [row["event_id"] for row in rows]
            found = found[ids.index(after) + 1:] if after in ids else found
        return found

    def _register_run(self, client_id, event):
        """Tell the view of a run it does not know yet, then the event itself again."""
        row = self._execute(queries.RECORD_LATEST, (client_id, "campaign", event["run_id"])).fetchone()
        if row is None:
            return "unknown_run"
        campaign = records.decode("campaign", row["text"])
        run_event = records.new("named_event", **{key: campaign[key] for key in records.SCOPE},
                                event_id=f"run:{event['run_id']}", occurred_at=event["occurred_at"],
                                event_type="run", body={"campaign": campaign})
        answer = self.host.send_event(run_event)["state"]
        if answer != "sent":
            return answer
        return self.host.send_event(copy.deepcopy(event))["state"]

    def deliver(self, client_id):
        client_id = self._client_of(client_id)
        self._writable()
        pending = self._execute(queries.UNSENT_OUTBOX, (client_id,)).fetchall()
        sent, answer = 0, None
        for row in pending if self.host else ():
            event = records.decode(row["kind"], row["text"])
            answer = self.host.send_event(copy.deepcopy(event))["state"]
            if answer == "unknown_run":
                answer = self._register_run(client_id, event)
            if answer != "sent":
                break

            def mark():
                self._execute(queries.MARK_SENT, (time_text(self.now()), client_id, row["seq"]))

            self._run_write(client_id, mark)
            sent += 1
        left = self._execute(queries.COUNT_UNSENT, (client_id,)).fetchone()[0]
        return records.check_shape("delivery", {"sent": sent, "left": left, "last_answer": answer})

    # ---- the job queue -----------------------------------------------------------------------------
    def _save_job(self, job):
        self._execute(queries.UPDATE_JOB, (job["state"], job["runner"], job["claimed_until"], records.encode("job", job),
                                           job["client_id"], job["job_id"]))

    def _expire_jobs(self, client_id):
        def write():
            rows = self._execute(queries.EXPIRED_JOBS, (client_id, time_text(self.now()))).fetchall()
            for row in rows:
                job = records.decode("job", row["text"])
                job.update(state="queued", runner=None, claimed_until=None)
                self._save_job(job)

        self._run_write(client_id, write)

    def add_job(self, job):
        records.check("job", job)
        client_id = self._client_of(job["client_id"])

        def write():
            known = self._execute(queries.JOB_BY_KEY, (client_id, job["request_key"])).fetchone()
            if known:
                stored = records.decode("job", known["text"])
                if any(stored[key] != job[key] for key in ("run_id", "step", "action", "inputs")):
                    raise Conflict("this job key is already used for another step")
                return stored
            if self._execute(queries.JOB_BY_ID, (client_id, job["job_id"])).fetchone():
                raise Conflict("this job id is already used")
            seq = self._next_seq(queries.NEXT_JOB_SEQ, client_id)
            self._execute(queries.INSERT_JOB, (client_id, job["job_id"], job["request_key"], job["run_id"], job["doer"],
                                               job["state"], job["runner"], job["claimed_until"], seq, records.encode("job", job)))
            return copy.deepcopy(job)

        return self._run_write(client_id, write)

    def claim_job(self, client_id, runner, seconds, *, run_id=None, doer=None, job_id=None):
        client_id = self._client_of(client_id)

        def write():
            self._expire_jobs(client_id)
            row = self._execute(queries.CLAIMABLE_JOB, (client_id, run_id, run_id, doer, doer, job_id, job_id)).fetchone()
            if row is None:
                return None
            job = records.decode("job", row["text"])
            job.update(state="running", runner=runner, claimed_until=time_text(self.now() + timedelta(seconds=seconds)))
            self._save_job(job)
            return records.check("job", job)

        return self._run_write(client_id, write)

    def finish_job(self, client_id, job_id, runner, state, *, result_ref=None):
        client_id = self._client_of(client_id)
        if state not in ("done", "failed", "waiting"):
            raise Refusal(f"a job is finished as done, failed or waiting, not {state!r}")

        def write():
            self._expire_jobs(client_id)
            row = self._execute(queries.JOB_BY_ID, (client_id, job_id)).fetchone()
            if row is None:
                raise Refusal(f"there is no job {job_id!r}")
            job = records.decode("job", row["text"])
            if (job["state"], job["runner"]) != ("running", runner):
                raise LostLease("this runner no longer holds the job")
            job.update(state=state, claimed_until=None, result_ref=result_ref)
            self._save_job(job)
            return copy.deepcopy(records.check("job", job))

        return self._run_write(client_id, write)

    def wake_job(self, client_id, job_id):
        client_id = self._client_of(client_id)

        def write():
            row = self._execute(queries.JOB_BY_ID, (client_id, job_id)).fetchone()
            if row is None:
                raise Refusal(f"there is no job {job_id!r}")
            job = records.decode("job", row["text"])
            if job["state"] != "waiting":
                raise Refusal("only a waiting job can be woken")
            job.update(state="queued", runner=None)
            self._save_job(job)
            return copy.deepcopy(job)

        return self._run_write(client_id, write)

    def stop_jobs(self, client_id, run_id, *, doer=None):
        client_id = self._client_of(client_id)

        def write():
            self._expire_jobs(client_id)
            rows = self._execute(queries.STOPPABLE_JOBS, (client_id, run_id, doer, doer)).fetchall()
            stopped = []
            for row in rows:
                job = records.decode("job", row["text"])
                job.update(state="stopped")
                self._save_job(job)
                stopped.append(job["job_id"])
            return stopped

        return self._run_write(client_id, write)

    def jobs(self, client_id, run_id):
        client_id = self._client_of(client_id)
        self._ready_once()
        if self._can_write():
            self._expire_jobs(client_id)
        rows = self._execute(queries.JOBS_FOR_RUN, (client_id, run_id)).fetchall()
        return [records.decode("job", row["text"]) for row in rows]

    # ---- leases ------------------------------------------------------------------------------------
    def _holds(self, lease):
        self._ready_once()
        row = self._execute(queries.LEASE_GET, (lease["client_id"], lease["name"])).fetchone()
        return (row is not None and (row["holder"], row["epoch"]) == (lease["holder"], lease["epoch"])
                and row["until"] > time_text(self.now()))

    def take_lease(self, client_id, name, holder, seconds):
        client_id = self._client_of(client_id)

        def write():
            row = self._execute(queries.LEASE_GET, (client_id, name)).fetchone()
            now, epoch = time_text(self.now()), 1
            if row is not None:
                if row["holder"] != holder and row["until"] > now:
                    return None
                epoch = row["epoch"] + int(row["holder"] != holder or row["until"] <= now)
            until = time_text(self.now() + timedelta(seconds=seconds))
            self._execute(queries.LEASE_PUT, (client_id, name, holder, epoch, until))
            return records.check_shape("lease", {"client_id": client_id, "name": name, "holder": holder,
                                                 "epoch": epoch, "until": until})

        return self._run_write(client_id, write)

    def give_back(self, lease):
        lease = records.check_shape("lease", lease)
        client_id = self._client_of(lease["client_id"])

        def write():
            if self._holds(lease):
                self._execute(queries.LEASE_EXPIRE, (time_text(self.now()), lease["client_id"], lease["name"]))

        self._run_write(client_id, write)

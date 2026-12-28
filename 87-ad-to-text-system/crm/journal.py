"""Persist intent and reconcile exact readback before reusing an operation."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile


class InstallationBlocked(RuntimeError):
    """An operation could not be proven safe or its outcome needs reconciliation."""


def digest(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def write_json(path, data):
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".ats-")
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(data, stream, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temp).unlink(missing_ok=True)


@contextmanager
def open_journal(path, scope, *, reconcile_only=False):
    from isolation import ensure_state_directory
    path = Path(path)
    if reconcile_only and not path.is_file():
        raise InstallationBlocked("Previous media journal is unavailable")
    try:
        ensure_state_directory(path.parent)
    except (OSError, KeyError, ValueError):
        raise InstallationBlocked("Private journal storage is unavailable") from None
    with path.with_name(path.name + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stored = json.loads(path.read_text()) if path.exists() else {
            "schema": "ad-to-text.crm-journal.v1", "scope": scope, "operations": {}
        }
        if stored.get("schema") != "ad-to-text.crm-journal.v1" or stored.get("scope") != scope:
            raise InstallationBlocked("CRM journal belongs to a different installation")
        yield Journal(path, stored, reconcile_only=reconcile_only)


class WriteRefused(InstallationBlocked):
    """A write refused before anything was sent, so there is nothing to reconcile."""


class NoRecipe(InstallationBlocked):
    """No shipped click recipe for a screen operation, so a person has to do it."""


class Journal:
    def __init__(self, path, state, *, reconcile_only=False):
        self.reconcile_only = reconcile_only
        self.path = path
        self.state = state

    def pin_routes(self, routes):
        fingerprint = digest(routes)
        old = self.state.get("providerRoutes")
        if old and old != fingerprint:
            raise InstallationBlocked("Provider method changed. Reconcile earlier writes before switching routes.")
        if not old:
            if self.state["operations"]:
                raise InstallationBlocked("A legacy journal needs scoped provider reconciliation")
            self.state["providerRoutes"] = fingerprint
            write_json(self.path, self.state)

    def apply(self, name, intent, write, observe, receipt_fields, known_id=None):
        operations = self.state["operations"]
        fingerprint = digest(intent)
        entry = operations.get(name)
        operation_key = digest([self.state["scope"], name, fingerprint])
        if self.reconcile_only and not entry:
            raise InstallationBlocked("Previous media operation is missing from the journal")
        if entry and entry["fingerprint"] != fingerprint:
            raise InstallationBlocked(f"{name}: saved intent conflicts with this revision")
        if entry:
            expected_id = entry.get("id") or known_id
            found = observe(expected_id, operation_key)
            if found is None:
                raise InstallationBlocked(f"{name}: earlier write still needs reconciliation")
        else:
            found = observe(known_id, operation_key)
            if found is None:
                operations[name] = {"state": "intent", "fingerprint": fingerprint}
                write_json(self.path, self.state)
                try:
                    candidate_id = write(operation_key)
                except WriteRefused:
                    del operations[name]  # nothing was sent: a corrected rerun may try the write
                    write_json(self.path, self.state)
                    raise
                if not isinstance(candidate_id, str) or not candidate_id:
                    raise InstallationBlocked(f"{name}: mutation did not return a resource ID")
                operations[name]["id"] = candidate_id
                write_json(self.path, self.state)
                known_id = candidate_id
                found = observe(known_id, operation_key)
                if found is None:
                    raise InstallationBlocked(f"{name}: mutation lacks matching readback")
            expected_id = known_id
        resource_id = found.get("id")
        if not isinstance(resource_id, str) or not resource_id or (expected_id and resource_id != expected_id):
            raise InstallationBlocked(f"{name}: operation readback identifies another resource")
        result = {"id": resource_id, **{key: found[key] for key in receipt_fields}}
        operations[name] = {"state": "observed", "fingerprint": fingerprint, **result}
        write_json(self.path, self.state)
        return result

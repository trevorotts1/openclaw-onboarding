"""Client binding and capability report (F02).

Implements the frozen `Access` interface: `binding`, `report` and `run_view`. Every
lookup names its client first; nothing is ever looked up by a brand, location or
funnel name. Reads, the proof write and every cache key pass through `scope_key`.

The reads the report stands on are supplied by the caller (stand-ins in tests):
  probe(client_id, location_id, binding) -> {operation: {allowed, last_proof_at, next_step}}
  domain_reader(client_id, location_id, binding) -> {connected: yes|no|unknown, how_read}
  view_reader(client_id, run_id, *, after=None, location_id=None) -> run_view dict, None, or RouteMissing
  prereq_reader(client_id, location_id, binding) -> [plain lines]
With none supplied, `providers.py` answers: Skill 6's own probe says which of its operations this
machine has a route for, Skill 6's read-only funnel list says whether a domain is connected, and Command
Center is asked directly for the run view. Every line the report carries is redacted of secret values.
"""
from __future__ import annotations

import copy
import re
from datetime import datetime, timezone

from ufa.core.contracts import records, tables, validate
from ufa.core.contracts.interfaces import NoClient, Refusal
from ufa.core.contracts.records import time_text

from . import providers
from .providers import RouteMissing

_COMMON = "common.json"
DEFAULT_PROOF_MAX_AGE_SECONDS = 7 * 24 * 60 * 60
PROOF_KIND = "operation_proof"  # a stored_record "<binding_id>:<operation>", body {"operation", "proof_at"}
CONNECT_DOMAIN_STEP = ("Set-up step: connect a domain in Convert & Flow's settings. "
                       "No program here can connect one; add the domain and its DNS record yourself. "
                       "A new funnel starts without a domain: choose it in the funnel itself, Sites, Funnels, your funnel, Settings, Domain, Save.")


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _id(value, what):
    if not isinstance(value, str) or validate.problems(value, {"$ref": "#/$defs/id"}, _COMMON):
        raise Refusal(f"{value!r} is not a valid {what} id")
    return value


def scope_key(client_id, location_id):
    """The one scope every read, write and cache key of this module uses."""
    return f"{_named(client_id)}/{_id(location_id, 'location')}"


def cache_key(client_id, location_id, *parts):
    """A cache key under the same client and location scope as every read and write."""
    tail = "/".join(str(part) for part in parts if part is not None)
    return f"{scope_key(client_id, location_id)}|{tail}"


def _parse_time(value):
    if not isinstance(value, str) or validate.problems(value, {"$ref": "#/$defs/time"}, _COMMON):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


class Access:
    """The client's binding and what its accounts allow today."""

    def __init__(self, store, *, host=None, now=None, probe=None, domain_reader=None, view_reader=None,
                 prereq_reader=None, max_proof_age_seconds=DEFAULT_PROOF_MAX_AGE_SECONDS):
        self.store, self.host = store, host
        self.now = now or (lambda: datetime.now(timezone.utc))
        self._probe = probe if probe is not None else providers.operations_around(host)
        self._domain_reader = domain_reader if domain_reader is not None else providers.domain_around(host)
        self._view_reader = view_reader if view_reader is not None else providers.view_around(host)
        self._prereq_reader = prereq_reader if prereq_reader is not None else providers.prerequisites_around(host)
        self._max_age = max_proof_age_seconds
        self._proofs = {}  # a cache of what remember_proof stored
        self._cache = {}

    # ---- text safety ------------------------------------------------------------------------------
    def _clean(self, value, limit=280):
        """One plain line, with every secret value this box knows hidden."""
        if not isinstance(value, str):
            return None
        text = " ".join(value.split())
        redact = getattr(self.host, "redact", None)
        if callable(redact):
            text = redact(text)
        else:
            text = re.sub(r"(?i)\bbearer\s+\S+", "Bearer [hidden]", text)
            text = records.SECRET_VALUE.sub("[hidden]", text)
        text = " ".join(text.split())
        return text[:limit] if text else None

    def _line(self, value, fallback, limit=280):
        return self._clean(value, limit) or fallback

    # ---- binding ------------------------------------------------------------------------------------
    def binding(self, client_id, binding_id):
        """The Binding of this client, by the client's own id and the binding's id only."""
        _named(client_id)
        _id(binding_id, "binding")
        record = self.store.get(client_id, "binding", binding_id)
        return copy.deepcopy(record) if record else None

    def add_binding(self, record):
        """Store one checked Binding under its own client scope. A default account is refused."""
        records.check("binding", record)
        stored = self.store.put("binding", record)
        self._cache.pop(cache_key(record["client_id"], record["location_id"], record["binding_id"]), None)
        return copy.deepcopy(stored)

    def remember_proof(self, client_id, binding_id, operation, proof_at):
        """Store when one operation was last proven, in the binding's own scope."""
        _named(client_id)
        record = self.binding(client_id, binding_id)
        if record is None:
            raise Refusal(f"there is no binding {binding_id!r} for this client")
        if operation not in tables.actions():
            raise Refusal(f"{operation!r} is not an action of this product")
        if _parse_time(proof_at) is None:
            raise Refusal(f"{proof_at!r} is not a UTC time in the records' one format")
        scope, proof_id = scope_key(client_id, record["location_id"]), f"{binding_id}:{operation}"
        with self.store.transaction(client_id):
            kept = self.store.get(client_id, PROOF_KIND, proof_id)
            self.store.put(PROOF_KIND, records.new(
                "stored_record", client_id=client_id, workspace_id=record["workspace_id"],
                location_id=record["location_id"], run_id=None, kind=PROOF_KIND, record_id=proof_id,
                revision=kept["revision"] + 1 if kept else 1, body={"operation": operation, "proof_at": proof_at}))
        self._proofs[(scope, proof_id)] = proof_at
        self._cache = {key: value for key, value in self._cache.items() if not key.startswith(scope + "|")}
        return proof_at

    def cached_report(self, client_id, location_id, binding_id):
        """The report last made for exactly this client, location and binding, or None."""
        return copy.deepcopy(self._cache.get(cache_key(client_id, location_id, binding_id)))

    def probe_answers(self, client_id, binding_id):
        """What this Access's own probe reader answers for the binding's operations; {} when it cannot answer.
        An operation the answer does not name is unknown, never a proof."""
        _named(client_id)
        record = self.binding(client_id, binding_id)
        if record is None:
            raise Refusal(f"there is no binding {binding_id!r} for this client")
        try:
            found = self._probe(client_id, record["location_id"], records.check("binding", record))
        except Exception:  # noqa: BLE001 - an unanswered probe leaves every operation unknown
            return {}
        return copy.deepcopy(found) if isinstance(found, dict) else {}

    # ---- run view (Command Center's read route) -------------------------------------------------------
    def _read_view(self, client_id, run_id, after=None, location_id=None):
        try:
            raw = self._view_reader(client_id, run_id, after=after, location_id=location_id)
        except (RouteMissing, records.ContractError):
            raise
        except Exception:  # noqa: BLE001 - an answer that never came is no answer, never an error
            return None
        if raw is None:
            return None
        return records.check_shape("run_view", raw)

    def run_view(self, client_id, run_id, *, after=None):
        """What Command Center's read route returns for this client's run; None when it cannot say."""
        _named(client_id)
        _id(run_id, "run")
        try:
            return copy.deepcopy(self._read_view(client_id, run_id, after=after))
        except RouteMissing:
            return None
        except records.ContractError:
            return None

    # ---- the capability report --------------------------------------------------------------------------
    def _proof(self, binding, scope, operation):
        """When this binding last proved the operation at its present location, or None."""
        proof_id = f"{binding['binding_id']}:{operation}"
        if (scope, proof_id) in self._proofs:
            return self._proofs[(scope, proof_id)]
        kept = self.store.get(binding["client_id"], PROOF_KIND, proof_id)
        return kept["body"].get("proof_at") if kept and kept["location_id"] == binding["location_id"] else None

    def _operations(self, binding, scope, probe_answers, at):
        permitted = set(binding["permitted_operations"])
        found = []
        for operation in sorted(tables.actions()):
            info = probe_answers.get(operation) if isinstance(probe_answers, dict) else None
            info = info if isinstance(info, dict) else {}
            if operation not in permitted:
                found.append({"operation": operation, "state": "blocked", "last_proof_at": None,
                              "next_step": f"{operation} is not permitted for this client. Ask the owner to add it to the binding."})
                continue
            allowed = info.get("allowed")
            last_at = self._proof(binding, scope, operation) or info.get("last_proof_at")
            last_time = _parse_time(last_at)
            last_text = last_at if last_time is not None else None
            if allowed is False:
                step = self._line(info.get("next_step"),
                                  "The client's account refused this operation. Read its own reason and fix it first.")
                found.append({"operation": operation, "state": "blocked", "last_proof_at": last_text, "next_step": step})
            elif allowed is True:
                if last_time is None:
                    found.append({"operation": operation, "state": "unknown", "last_proof_at": None,
                                  "next_step": "No proof yet. Ask the owner for the first proof run."})
                elif (at - last_time).total_seconds() <= self._max_age:
                    found.append({"operation": operation, "state": "available", "last_proof_at": last_text, "next_step": None})
                else:
                    days = max(1, int((at - last_time).total_seconds() // 86400))
                    found.append({"operation": operation, "state": "stale", "last_proof_at": last_text,
                                  "next_step": f"Last proof was {days} days ago. Re-check this operation before using it."})
            else:
                step = self._line(info.get("next_step"), "Ask the owner for the first proof run.")
                found.append({"operation": operation, "state": "unknown", "last_proof_at": last_text, "next_step": step})
        return found

    def _domain_section(self, client_id, location_id, binding):
        try:
            raw = self._domain_reader(client_id, location_id, binding)
        except Exception:  # noqa: BLE001 - a read that failed is unknown, never "no test"
            raw = None
        raw = raw if isinstance(raw, dict) else {}
        connected = raw.get("connected") if raw.get("connected") in ("yes", "no", "unknown") else "unknown"
        how_read = self._line(raw.get("how_read"), {
            "yes": "Read from the funnel record for this location.",
            "no": "The funnel record for this location shows no domain.",
            "unknown": "The funnel record for this location could not be read, so the domain is not known."}[connected])
        return {"connected": connected, "how_read": how_read,
                "next_step": None if connected == "yes" else CONNECT_DOMAIN_STEP}

    def _app_section(self, client_id, location_id, run_id):
        raw, missing = None, False
        try:
            raw = self._read_view(client_id, run_id, location_id=location_id)
        except RouteMissing:
            missing = True
        except records.ContractError:
            raw = None
        if isinstance(raw, dict) and isinstance(raw.get("app"), bool):
            opened = raw.get("open_path")
            return ({"turned_on": raw["app"], "open_path": opened if isinstance(opened, str) and opened else None},
                    "available", False)
        return {"turned_on": False, "open_path": None}, "unavailable", True

    def report(self, client_id, binding_id, *, run_id=None):
        """The capability report of this client's binding, or None when this client has no such binding."""
        _named(client_id)
        record = self.binding(client_id, binding_id)
        if record is None:
            return None
        binding = records.check("binding", record)
        location_id, scope = binding["location_id"], scope_key(client_id, binding["location_id"])
        at = self.now()
        operations = self._operations(binding, scope, self.probe_answers(client_id, binding_id), at)
        domain = self._domain_section(client_id, location_id, binding)
        app, command_center, view_missing = self._app_section(client_id, location_id, run_id)
        try:
            raw_prereqs = self._prereq_reader(client_id, location_id, binding) or []
        except Exception:  # noqa: BLE001
            raw_prereqs = []
        missing_prerequisites = [line for line in (self._clean(item) for item in raw_prereqs) if line]
        flags = [self._clean(f"{field}: {why}") for field, why in records.default_account_flags("binding", binding)]
        flags = [line for line in flags if line]
        if command_center != "available" or view_missing:
            flags.append("Command Center view unavailable")
        report = records.check_shape("access_report", {
            "client_id": client_id, "location_id": location_id, "binding_id": binding_id,
            "checked_at": time_text(at), "operations": operations, "domain": domain,
            "app": app, "command_center": command_center,
            "missing_prerequisites": missing_prerequisites, "flags": flags})
        self._cache[cache_key(client_id, location_id, binding_id)] = copy.deepcopy(report)
        return copy.deepcopy(report)

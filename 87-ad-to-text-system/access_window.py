"""Generic single-window Access orchestration for a reviewed Skill 87 pilot.

This module is the missing adapter around the stock owner_service_access gates.
It does not decide access policy and it does not add a gate: the stock
--readiness (all seven service tokens disabled) and --verify-enabled (same
seven token ids enabled) reports remain the sole gate evidence.

The operator supplies a token-state provider:

    provider.snapshot() -> list[dict]
        each row has id, name, client_id, enabled (and optional duration);
        extra fields are kept only for identity/drift checks.
    provider.set_enabled(token_id, name, enabled) -> None
        same-ID, same-name provider update for exactly one bound token.

A window is one ordered operation:
  stage     stock verify-enabled baseline + snapshot of the seven enabled tokens
  readiness disable the seven same-ID tokens -> stock readiness must pass
  activate  re-enable the same seven tokens
  verify    stock verify-enabled must pass with the same plan digest

Every forward change re-runs the stock plan/grant validation.  If the grant is
stale or expired (or the plan digest moves), the window stops; if any token
was changed it restores the recorded baseline and reads the provider back.
No token/client secret is ever returned in the report.  This module never
runs a live transaction when imported or called with a synthetic provider.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
from typing import Any

import owner_service_access as stock

SCHEMA = "ats.access-window.v1"
MODE = "offline-orchestration"


class WindowStop(Exception):
    """A deliberate fail-closed stop carrying a stable kind for the report."""

    def __init__(self, kind: str, detail: str):
        super().__init__(detail)
        self.kind = kind
        self.detail = detail


class Refusal(WindowStop):
    pass


def _now(clock):
    return float(clock())


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _snapshot(provider, old) -> list[dict]:
    """Normalised snapshot without ever retaining a client secret."""
    try:
        raw = provider.snapshot()
    except Exception:  # never serialize provider errors
        raise WindowStop("provider-error", "token snapshot refused") from None
    if not isinstance(raw, list):
        raise WindowStop("provider-error", "provider snapshot is not a list")
    rows = []
    for item in raw:
        if not isinstance(item, dict):
            raise WindowStop("provider-error", "provider snapshot row is not an object")
        tid = item.get("id", item.get("tokenId"))
        name = item.get("name")
        client = item.get("client_id", item.get("clientId"))
        enabled = item.get("enabled")
        if not (isinstance(tid, str) and tid and isinstance(name, str) and name
                and isinstance(client, str) and client and isinstance(enabled, bool)):
            raise WindowStop("provider-error", "snapshot row lacks id/name/client_id/enabled")
        safe = {"id": tid, "name": name, "client_id": client, "enabled": enabled}
        # Include non-secret identity attributes (e.g. duration) in the drift readback.
        for key, value in item.items():
            if key in safe or key in ("clientSecret", "client_secret", "token", "secret"):
                continue
            if isinstance(value, (str, int, float, bool)) or value is None:
                safe[key] = value
        rows.append(safe)
    return rows


def _identity(rows) -> str:
    masked = [{k: v for k, v in row.items() if k != "enabled"} for row in rows]
    payload = json.dumps(masked, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def _state(rows) -> str:
    payload = json.dumps(rows, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def _select(rows, names):
    """Return lane -> snapshot row for the exactly expected seven names."""
    if len(names) != 7 or len(set(names.values())) != 7:
        raise WindowStop("precondition", "stock service_names did not produce seven unique names")
    by_name = {}
    for row in rows:
        by_name.setdefault(row["name"], []).append(row)
    out = {}
    for lane, name in names.items():
        hits = by_name.get(name, [])
        if len(hits) != 1:
            raise WindowStop("precondition", "expected one service token named " + name)
        out[lane] = hits[0]
    if len({row["id"] for row in out.values()}) != 7:
        raise WindowStop("precondition", "the seven bound token ids are not unique")
    return out


def _summary(rows, names):
    lane_for = {name: lane for lane, name in names.items()}
    return [{"lane": lane_for.get(row["name"]), "tokenId": row["id"], "name": row["name"],
             "enabled": row["enabled"]} for row in sorted(rows, key=lambda r: r["name"])]


def _write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp." + str(__import__("os").getpid()))
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


def run_access_window(folder, target, operator, provider, *, gate=None, revalidate=None,
                      window_id=None, out=None, clock=time.time):
    """Run one guarded staged access window and return (and optionally write) its report.

    gate defaults to the real stock owner_service_access module. revalidate
    defaults to the stock strict plan validation; tests may inject a callback
    that changes its answer after a phase to prove the stale-grant stop.
    """
    gate = gate or stock
    folder, target, operator = Path(folder), Path(target), Path(operator)
    started = _now(clock)
    report = {"schema": SCHEMA, "mode": MODE, "windowId": window_id,
              "outcome": None, "planDigest": None, "startedAt": _iso(started),
              "finishedAt": None, "phases": [], "attempts": [], "tokens": None,
              "stop": None, "rollback": None, "acceptanceEvidence": False}
    digest = None
    baseline = None
    baseline_identity = None
    baseline_state = None
    names = None
    selected = None
    changed = set()
    pending_restore = set()

    def plan_now(initial=False):
        nonlocal digest
        try:
            inputs = gate.plan_inputs(folder, target, operator, True)
        except Exception:
            kind = "stale-grant" if not initial else "precondition"
            raise WindowStop(kind, "stock plan/grant validation refused") from None
        new_digest = inputs[-1]
        if digest is not None and new_digest != digest:
            raise WindowStop("stale-grant", "stock plan digest changed during window")
        if digest is None:
            digest = new_digest
            report["planDigest"] = digest
        return inputs

    def freshness():
        # Stop on stale grant or changed plan BEFORE the next forward action.
        if revalidate is not None:
            try:
                new_digest = revalidate()
            except Exception:
                raise WindowStop("stale-grant", "revalidation refused") from None
            if new_digest != digest:
                raise WindowStop("stale-grant", "revalidation supplied a changed plan digest")
        else:
            plan_now(initial=False)

    def readback():
        return _snapshot(provider, old=baseline)

    def verify_shape(rows):
        if baseline_identity is not None and _identity(rows) != baseline_identity:
            raise WindowStop("identity-drift", "provider readback shows a non-state identity change")

    def set_one(lane, want):
        tok = selected[lane]
        # A write can succeed even if the immediate readback fails. Never
        # lose a pending restore when an enable request is refused.
        if not want:
            changed.add(tok["id"])
            pending_restore.add(tok["id"])
        error = None
        try:
            provider.set_enabled(tok["id"], tok["name"], want)
        except Exception:
            error = "provider update failed"
        rows = readback()
        row2 = [r for r in rows if r["id"] == tok["id"]]
        if len(row2) != 1:
            raise WindowStop("provider-error", "token disappeared from readback after update")
        confirmed = row2[0]["enabled"] is want
        report["attempts"].append({"lane": lane, "tokenId": tok["id"], "wanted": want,
                                   "confirmed": confirmed, "providerError": error})
        verify_shape(rows)
        if row2[0]["enabled"]:
            pending_restore.discard(tok["id"])
            if not want:
                changed.discard(tok["id"])
        if not confirmed:
            raise WindowStop("provider-error", "token state was not confirmed after update")
        selected[lane] = row2[0]
        return confirmed

    try:
        inputs = plan_now(initial=True)
        plan = inputs[0]
        names = gate.service_names(plan) if hasattr(gate, "service_names") else stock.service_names(plan)
        base = gate.verify_enabled(folder, target, operator)
        if not isinstance(base, dict) or not base.get("ready"):
            raise WindowStop("precondition", "stock verify-enabled baseline is not ready")
        if base.get("planDigest") != digest:
            raise WindowStop("precondition", "stock baseline plan digest mismatch")
        rows = readback()
        baseline = rows
        baseline_identity = _identity(rows)
        baseline_state = _state(rows)
        selected = _select(rows, names)
        if not all(selected[lane]["enabled"] is True for lane in names):
            raise WindowStop("precondition", "baseline is not all seven tokens enabled")
        report["tokens"] = _summary([selected[lane] for lane in names], names)
        report["phases"].append({"name": "stage", "ok": True, "gate": "verify_enabled",
                                 "planDigest": digest, "enabled": 7,
                                 "evidence": base})
        freshness()

        # readiness: pause the seven same-identity tokens, then the stock gate.
        for lane in names:
            freshness()
            set_one(lane, False)
        s_disabled = readback(); verify_shape(s_disabled)
        if any(selected[lane]["enabled"] is not False for lane in names):
            raise WindowStop("precondition", "not all seven tokens read back disabled after pause")
        if any(row["enabled"] is not False for row in s_disabled if row["name"] in set(names.values())):
            raise WindowStop("precondition", "disabled readback did not match all seven")
        freshness()
        pre = gate.readiness(folder, target, operator)
        if not isinstance(pre, dict) or not pre.get("ready"):
            raise WindowStop("readiness-gate", "stock readiness is not ready")
        if pre.get("planDigest") != digest:
            raise WindowStop("readiness-gate", "stock readiness returned a different plan digest")
        report["phases"].append({"name": "readiness", "ok": True, "gate": "readiness",
                                 "planDigest": digest, "evidence": pre})
        freshness()

        # activate: the same token ids, names and bindings, now enabled.
        for lane in names:
            freshness()
            set_one(lane, True)
        s_enabled = readback(); verify_shape(s_enabled)
        if any(selected[lane]["enabled"] is not True for lane in names):
            raise WindowStop("precondition", "not all seven tokens read back enabled after activation")
        report["phases"].append({"name": "activate", "ok": True, "enabled": 7})
        freshness()
        post = gate.verify_enabled(folder, target, operator)
        if not isinstance(post, dict) or not post.get("ready"):
            raise WindowStop("verify-gate", "stock verify-enabled is not ready")
        if post.get("planDigest") != digest:
            raise WindowStop("verify-gate", "stock verify-enabled returned a different plan digest")
        report["phases"].append({"name": "verify", "ok": True, "gate": "verify_enabled",
                                 "planDigest": digest, "evidence": post})
        freshness()
        if _state(readback()) != baseline_state:
            raise WindowStop("identity-drift", "final token state differs from the recorded baseline")
        report["outcome"] = "passed"
        return report

    except Exception as exc:
        stop = exc if isinstance(exc, WindowStop) else WindowStop("exception", "access check failed")
        report["stop"] = {"kind": stop.kind, "detail": stop.detail}
        # Restore only attempted pauses that have not been confirmed reversed.
        if changed and baseline is not None:
            rb = {"attempted": True, "restored": [], "errors": [], "verified": False}
            # Re-enable in lane order.  A restore failure leaves the true state recorded.
            for lane in names:
                tok = selected[lane]
                if tok["id"] not in pending_restore:
                    continue
                try:
                    rows = readback(); verify_shape(rows)
                    cur = [r for r in rows if r["id"] == tok["id"]][0]["enabled"]
                    if cur is True:
                        continue
                    try:
                        provider.set_enabled(tok["id"], tok["name"], True)
                    except Exception:
                        rb["errors"].append({"lane": lane, "providerError": "provider operation failed"})
                    rows = readback(); verify_shape(rows)
                    cur = [r for r in rows if r["id"] == tok["id"]][0]["enabled"]
                    rb["restored"].append({"lane": lane, "enabled": cur})
                except Exception:
                    rb["errors"].append({"lane": lane, "error": "provider operation failed"})
            try:
                final_rows = readback()
                rb["stateMatchesBaseline"] = (_state(final_rows) == baseline_state and _identity(final_rows) == baseline_identity)
                rb["finalEnabled"] = sum(1 for r in final_rows if r.get("enabled") is True and r.get("name") in set(names.values()))
            except Exception:
                rb["stateMatchesBaseline"] = False
                rb["errors"].append({"readback": "provider operation failed"})
            rb["verified"] = bool(rb.get("stateMatchesBaseline"))
            report["rollback"] = rb
            report["outcome"] = "rolled-back" if rb["verified"] else "rollback-unverified"
        elif baseline is not None:
            try:
                same = baseline_state == _state(readback())
            except Exception:
                same = False
                report["rollback"] = {"attempted": False, "restored": [],
                                      "errors": [{"readback": "baseline unavailable"}], "verified": False}
            report["outcome"] = "blocked-before-change" if same else "rollback-unverified"
        else:
            report["outcome"] = "blocked-before-change" if changed == set() else "rollback-unverified"
        return report
    finally:
        report["finishedAt"] = _iso(_now(clock))
        report["durationMs"] = int(max(0.0, float(clock()) - started) * 1000)
        if out is not None:
            _write_json(out, report)

"""Convert and Flow CLI — pre-write snapshot manager.

HARD RULE (PRD Section 0 / Acceptance Criterion 20):
  Before EVERY workflows update/patch-email/patch-trigger the CLI must:
  1. GET the current workflow from the internal API.
  2. Save a timestamped snapshot to:
       ~/.openclaw/tools/convert-and-flow-cli/data/snapshots/<location>/<workflow-id>/<timestamp>.json
  3. Return the snapshot path so callers can print it.

  No live workflow is ever mutated without a captured rollback artifact on disk.

`restore(client, snapshot_path)` replays a snapshot's CONTENT via the internal
PUT.  The revision is never replayed: a fresh read supplies the current
system-owned `version`, so a stale snapshot cannot overwrite a newer revision
(GU-003 disposition 13).  There is no public V4 restore operation — the freeze
records it as the `B-RESTORE-NONE` capability gap — so restore stays on the
Skill 44 private rail as a fresh-revision update, never a stale-wire replay.

Accepts either an InternalAdapter (preferred) or a legacy InternalGHLClient
(backward-compat) — both expose .location_id and the GET/PUT paths needed.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Optional

from cli_anything.gohighlevel.internal.contract import SNAPSHOT_MARKER

# ── Default data root (overridable via env for tests) ─────────────────────────

def _data_root() -> Path:
    """Base directory for snapshots.

    Overridable: set CAF_DATA_DIR=<path> in env (used by tests to avoid
    writing to the real ~/.openclaw tree).
    """
    override = os.environ.get("CAF_DATA_DIR", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".openclaw" / "tools" / "convert-and-flow-cli" / "data"


# ── secrets ───────────────────────────────────────────────────────────────────

_SECRET_HEADER = re.compile(r"auth|api[-_]?key|secret|password|token|cookie", re.I)


def _redact_headers(headers):
    if isinstance(headers, dict):
        return {k: SNAPSHOT_MARKER if v and _SECRET_HEADER.search(k) else v
                for k, v in headers.items()}
    if isinstance(headers, list):
        return [dict(h, value=SNAPSHOT_MARKER)
                if isinstance(h, dict) and h.get("value")
                and _SECRET_HEADER.search(str(h.get("key") or h.get("name")))
                else h for h in headers]
    return headers


def redact_secrets(node):
    """A copy of *node* with each bound webhook security value replaced.

    shortcut: covers ``authorization`` and secret-named headers only; a secret
    typed into a URL or a request body is not recognised.
    """
    if isinstance(node, list):
        return [redact_secrets(v) for v in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        if key.lower() == "authorization" and isinstance(value, dict):
            out[key] = dict(value, data=SNAPSHOT_MARKER) if value.get("data") else value
        elif key.lower() == "authorization" and value:
            out[key] = SNAPSHOT_MARKER
        elif key == "headers":
            out[key] = _redact_headers(value)
        else:
            out[key] = redact_secrets(value)
    return out


def _dicts(node):
    if isinstance(node, dict):
        yield node
    for child in (node.values() if isinstance(node, dict)
                  else node if isinstance(node, list) else []):
        yield from _dicts(child)


def _url(step):
    attributes = step.get("attributes")
    return (attributes if isinstance(attributes, dict) else step).get("url")


def _holds_marker(node) -> bool:
    return SNAPSHOT_MARKER in json.dumps(node, default=str)


def _merge(saved, live):
    """*saved* with each marker replaced by the value at the same place in *live*."""
    if saved == SNAPSHOT_MARKER:
        return saved if live in (None, "", {}) else live
    if isinstance(saved, dict) and isinstance(live, dict):
        if saved.get("data") == SNAPSHOT_MARKER and saved.get("type") != live.get("type"):
            return saved
        return {k: _merge(v, live.get(k)) for k, v in saved.items()}
    if isinstance(saved, list) and isinstance(live, list):
        named = {h.get("key") or h.get("name"): h for h in live if isinstance(h, dict)}
        return [_merge(v, named.get(v.get("key") or v.get("name")))
                if isinstance(v, dict) else v for v in saved]
    return saved


def fill_from_live(saved, live):
    """Put live security values back, only for the same step id AND the same URL.

    Raises ValueError, naming the steps, when any value cannot be carried over:
    restoring without it would silently unbind the webhook.
    """
    steps = {d["id"]: d for d in _dicts(live) if isinstance(d.get("id"), str) and _url(d)}

    def walk(node):
        if isinstance(node, list):
            return [walk(v) for v in node]
        if not isinstance(node, dict):
            return node
        current = steps.get(node.get("id")) if isinstance(node.get("id"), str) else None
        if current is not None and _url(node) == _url(current):
            node = _merge(node, current)
        return {k: walk(v) for k, v in node.items()}

    filled = walk(saved)
    if _holds_marker(filled):
        raise ValueError(_reenter(filled))
    return filled


def _reenter(node) -> str:
    names = sorted({str(d.get("name") or d.get("id")) for d in _dicts(node)
                    if _url(d) and _holds_marker(d)})
    return ("Not restored: the snapshot does not keep webhook security values, and no "
            "live step with the same id and URL supplies them. Re-enter them in the "
            "CRM by hand for: %s. Nothing was written." % (", ".join(names) or "(unnamed step)"))


# Empty, only stars/dots, a masked run inside a value ("abc**", "••1234", "XXXX1234"), or "[REDACTED]".
_MASKED = re.compile(r"^[\s*.\u2022\u25cf\u00b7\u2026]*$|\*{2}|[xX]{4}|\.{3}|[\u2022\u25cf\u2026]"
                     r"|(?i:\[(redacted|masked|hidden|filtered)\]|^(redacted|masked|hidden)$)")


def _masked(value) -> bool:
    if isinstance(value, (dict, list)):
        return not value or any(map(_masked, value.values() if isinstance(value, dict) else value))
    return value is None or (isinstance(value, str) and
                             bool(SNAPSHOT_MARKER in value or _MASKED.search(value)))


def masked_logins(node, name: str = "(unnamed step)") -> set:
    """Names of the steps whose login a CRM read returned masked or empty.

    Looks where redact_secrets looks. A bare ``authorization`` string that is
    empty means no login, since it carries no type to say one is expected.
    """
    if isinstance(node, list):
        return set().union(set(), *(masked_logins(v, name) for v in node))
    if not isinstance(node, dict):
        return set()
    name = str(node.get("name") or name)
    found = set()
    for key, value in node.items():
        if key.lower() == "authorization" and isinstance(value, dict):
            kind, data = str(value.get("type") or "").upper(), value.get("data")
            if kind != "NONE" and _masked(data):
                found.add(name)
        elif key.lower() == "authorization":
            if value and _masked(value):
                found.add(name)
        elif key == "headers" and isinstance(value, (dict, list)):
            pairs = value.items() if isinstance(value, dict) else [
                (h.get("key") or h.get("name"), h.get("value")) for h in value if isinstance(h, dict)]
            if any(_SECRET_HEADER.search(str(k)) and _masked(v) for k, v in pairs):
                found.add(name)
        else:
            found |= masked_logins(value, name)
    return found


def refuse_masked_login(body) -> None:
    """The one gate for a workflow write: never replace a real login with a masked one."""
    names = masked_logins(body)
    if names:
        raise ValueError(
            f"masked, empty or missing login value for: {', '.join(sorted(names))}. Writing it "
            "would replace the real one, so nothing was written. Change this in the CRM by hand.")


def snapshot_dir(location_id: str, workflow_id: str) -> Path:
    """Return (and create) the snapshot directory for a given location+workflow."""
    d = _data_root() / "snapshots" / location_id / workflow_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _timestamp_str() -> str:
    """ISO-8601-ish timestamp safe for filenames."""
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())


def _client_get(client, workflow_id: str) -> Optional[dict]:
    """GET a workflow using either InternalAdapter or legacy client."""
    from cli_anything.gohighlevel.internal.adapter import InternalAdapter
    if isinstance(client, InternalAdapter):
        result = client.get_workflow(workflow_id)
        if result.ok:
            return result.data
        return None
    # Legacy InternalGHLClient — use endpoints.py as sole path source
    from cli_anything.gohighlevel.internal.endpoints import workflow_get
    loc = client.location_id
    raw = client.request("GET", workflow_get(loc, workflow_id))
    if raw is None or (isinstance(raw, dict) and raw.get("_error")):
        return None
    return raw


def _client_put(client, workflow_id: str, put_body: dict, workflow_name: str = "") -> dict:
    """PUT a workflow using either InternalAdapter or legacy client."""
    from cli_anything.gohighlevel.internal.adapter import InternalAdapter
    if isinstance(client, InternalAdapter):
        result = client.put_workflow(workflow_id, put_body)
        if result.ok:
            return result.data or {}
        return {"_error": True, "code": result.http_code, "message": result.error}
    # Legacy InternalGHLClient — use endpoints.py as sole path source
    from cli_anything.gohighlevel.internal.endpoints import workflow_put
    loc = client.location_id
    refuse_masked_login(put_body)
    result = client.request(
        "PUT", workflow_put(loc, workflow_id), put_body,
        workflow_name=workflow_name,
    )
    return result or {}


# ── Public API ────────────────────────────────────────────────────────────────

def capture(
    client,
    workflow_id: str,
    label: str = "",
) -> Optional[Path]:
    """GET the workflow and write a snapshot to disk.

    Returns the Path of the written snapshot file, or None if the GET failed
    (caller should treat None as a hard error and abort the write).

    Args:
        client:       InternalAdapter or legacy InternalGHLClient.
        workflow_id:  GHL workflow ID.
        label:        Optional suffix for human readability (e.g. "pre-update").
    """
    loc = client.location_id
    raw = _client_get(client, workflow_id)
    if raw is None:
        return None
    return capture_payload(loc, workflow_id, raw, label)


def capture_payload(
    location_id: str,
    workflow_id: str,
    payload: dict,
    label: str = "",
) -> Path:
    """Write an already-read workflow/definition payload as a snapshot.

    Used by the public V4 update surface, whose current state is read through
    the public adapter instead of the private client.  The pre-write snapshot
    rule (AC 20) is transport-independent: it is about the captured bytes, not
    which rail produced them.
    """
    ts = _timestamp_str()
    safe_label = "".join(c for c in label if c.isalnum() or c in "-_")
    filename = f"{ts}-{safe_label}.json" if safe_label else f"{ts}.json"

    snap_dir = snapshot_dir(location_id, workflow_id)
    snap_path = snap_dir / filename
    snap_path.write_text(json.dumps(redact_secrets(payload), indent=2, default=str), encoding="utf-8")
    return snap_path


def restore(
    client,
    workflow_id: str,
    snapshot_path: Path | str,
) -> dict:
    """Restore a workflow's CONTENT to its snapshot state via the internal PUT.

    The snapshot is a content record, not a wire replay: the current revision
    is read fresh and substituted into the body, so restoring never overwrites
    a newer revision with the snapshot's historical one (GU-003 disposition 13).
    Server-managed keys (STRIP_KEYS) are stripped as before.  Returns the API
    response dict.

    Args:
        client:        InternalAdapter or legacy InternalGHLClient.
        workflow_id:   GHL workflow ID.
        snapshot_path: Path to the previously captured snapshot JSON.

    Raises:
        FileNotFoundError:       if snapshot_path does not exist.
        ValueError:              if the snapshot JSON carries neither the
                                 private {'name', 'workflowData'} shape nor
                                 the V4 {'status', 'definition'} envelope whose
                                 definition has a 'name'.
        RuntimeError:            if the fresh read fails — a restore never
                                 proceeds on a blind replay.
    """
    from cli_anything.gohighlevel.internal.contract import STRIP_KEYS

    snap = Path(snapshot_path)
    if not snap.exists():
        raise FileNotFoundError(f"Snapshot not found: {snap}")

    data: dict = json.loads(snap.read_text(encoding="utf-8"))

    # Two documented snapshot shapes.  The public V4 rail captures the
    # {status, definition} envelope (capture_payload of read_definition_document),
    # which previously failed the 'name'/'workflowData' gate below and made every
    # V4 snapshot unrestorable.  Flatten the definition so it restores; a V4
    # definition carries no workflowData, so only the private shape keeps that
    # gate.
    is_v4_envelope = False
    if "workflowData" not in data and isinstance(data.get("definition"), dict):
        envelope = data
        data = dict(envelope["definition"])
        is_v4_envelope = True

    if "name" not in data:
        raise ValueError("Snapshot is missing required 'name' field.")
    if not is_v4_envelope and "workflowData" not in data:
        raise ValueError("Snapshot is missing required 'workflowData' field.")

    # Fresh read — the revision is system-owned.  The snapshot's historical
    # version is NEVER replayed.
    current = _client_get(client, workflow_id)
    if current is None:
        raise RuntimeError(
            f"Fresh read of workflow {workflow_id} failed — refusing to restore "
            "from a stale snapshot."
            + (" " + _reenter(data) if _holds_marker(data) else "")
        )
    current_version = current.get("version")

    # Build a clean PUT body — strip server-managed fields, then bind the
    # CURRENT revision.  When the fresh read carries no usable revision, the
    # snapshot's historical one is DROPPED, never replayed: omitting the field
    # is the only non-guess option.
    put_body: dict = {k: v for k, v in data.items() if k not in STRIP_KEYS}
    if _holds_marker(put_body):
        put_body = fill_from_live(put_body, current)
    if current_version is None:
        put_body.pop("version", None)
    else:
        put_body["version"] = current_version

    return _client_put(client, workflow_id, put_body, workflow_name=data.get("name", ""))


def list_snapshots(location_id: str, workflow_id: str) -> list[Path]:
    """Return all snapshot files for a workflow, newest first."""
    d = _data_root() / "snapshots" / location_id / workflow_id
    if not d.exists():
        return []
    files = sorted(d.glob("*.json"), key=lambda p: p.name, reverse=True)
    return files

#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: n8n deployment drift detector (onb-4)
# -----------------------------------------------------------------------------
# READ-ONLY reconciliation against the live n8n instance. For each workflow
# exported under config/n8n/*.workflow.json, find the live counterpart by
# webhook path or name, compare node count, connection count, active state,
# webhook paths, every node's settings (type, typeVersion, parameters and
# execution options) by node name, and every connection edge by source name;
# print a per-workflow MATCH/DRIFT report.
#
# Exit codes:
#   0 = all checked workflows MATCH
#   1 = one or more DRIFT
#   2 = n8n instance unreachable (non-fatal)
#
# Secrets by label only -- the API key is read from N8N_API_KEY env and NEVER
# printed. Deterministic; no model calls.
#
# Usage:
#   N8N_API_URL=https://main.blackceoautomations.com/api/v1 \
#   N8N_API_KEY=... \
#   python3 scripts/verify-n8n-deploy.py [--config-dir config/n8n]
# =============================================================================
"""n8n deployment drift detector -- read-only reconciliation (onb-4)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path
from typing import Any

def _safe_http():
    """shared-utils/safe_http.py: a key never follows a redirect. A box whose shared-utils is older gets the same in short."""
    import importlib.util, os, pathlib, types
    roots = [*pathlib.Path(globals().get("__file__") or "/").resolve().parents,
             pathlib.Path(os.path.expanduser("~/.openclaw/skills")), pathlib.Path("/data/.openclaw/skills")]
    for helper in (r / "shared-utils" / "safe_http.py" for r in roots):
        if helper.is_file():
            spec = importlib.util.spec_from_file_location("safe_http", helper)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

    class Refuse(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    def open_keyed(request, *args, context=None, **kwargs):
        https = urllib.request.HTTPSHandler(context=context)
        return urllib.request.build_opener(Refuse, https).open(request, *args, **kwargs)

    def open_download(request, *args, **kwargs):
        for name in set(request.headers) - {"User-agent", "Accept", "Range"}:
            request.add_unredirected_header(name, request.headers.pop(name))
        return urllib.request.urlopen(request, *args, **kwargs)
    return types.SimpleNamespace(open_keyed=open_keyed, open_download=open_download)

_open_keyed = _safe_http().open_keyed


def _redacted(val: str) -> str:
    """Return a safe label for a secret -- never the value."""
    if not val:
        return "(not set)"
    return f"[{len(val)} chars, set]"


def _call_n8n_api(
    api_url: str,
    api_key: str,
    path: str,
    *,
    timeout: int = 15,
) -> tuple[int, Any]:
    """Call the n8n REST API and return (status, parsed JSON or error dict).

    Returns (0, data) on success, (status, {"error": msg}) on failure.
    """
    url = f"{api_url.rstrip('/')}/{path.lstrip('/')}"
    req = urllib.request.Request(url)
    req.add_header("X-N8N-API-KEY", api_key)
    req.add_header("Accept", "application/json")
    try:
        with _open_keyed(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
            return (0, json.loads(body) if body.strip() else {})
    except urllib.error.HTTPError as exc:
        return (exc.code, {"error": f"HTTP {exc.code}: {exc.reason}"})
    except urllib.error.URLError as exc:
        return (-1, {"error": f"connection failed: {exc.reason}"})
    except OSError as exc:
        return (-1, {"error": f"network error: {exc}"})


def _fetch_all_workflows(
    api_url: str,
    api_key: str,
    *,
    timeout: int = 15,
    page_size: int = 100,
) -> tuple[int, list[dict]]:
    """Fetch every workflow from the live n8n instance, paging until exhausted.

    The n8n REST API defaults to 100 workflows per page and returns an opaque
    `nextCursor` when more pages remain. A live instance with 295 workflows
    therefore needs three pages; fetching only the first silently truncates and
    can hide the publish workflow. We request `limit=<page_size>` and loop on
    `nextCursor` until it comes back null/absent, accumulating every page's
    `data` array into one flat list.

    Returns (0, all_workflows) on success, (status, []) on failure. The status
    is 0 on success, an HTTP code on HTTPError, or -1 on a connection/network
    error -- mirroring _call_n8n_api's contract so the caller's UNREACHABLE
    branch is unchanged.
    """
    all_workflows: list[dict] = []
    cursor: str | None = None
    while True:
        path = f"/workflows?limit={page_size}"
        if cursor:
            path += f"&cursor={urllib.parse.quote(cursor, safe='')}"
        code, data = _call_n8n_api(api_url, api_key, path, timeout=timeout)
        if code != 0:
            return (code, [])
        page = data.get("data", []) if isinstance(data, dict) else []
        if not isinstance(page, list):
            page = []
        all_workflows.extend(page)
        cursor = data.get("nextCursor") if isinstance(data, dict) else None
        if not cursor:
            break
    return (0, all_workflows)


def _extract_webhook_paths(workflow: dict) -> list[str]:
    """Extract webhook paths from a workflow dict (nodes array)."""
    paths: list[str] = []
    for node in workflow.get("nodes", []):
        if node.get("type") == "n8n-nodes-base.webhook":
            p = node.get("parameters", {}).get("path", "").strip()
            if p:
                paths.append(p)
    return sorted(paths)


def _count_connections(workflow: dict) -> int:
    """Count connection keys in a workflow dict."""
    conns = workflow.get("connections", {})
    if isinstance(conns, dict):
        return len(conns)
    return 0


def _canonical(value: Any) -> str:
    """Stable canonical JSON for structural comparison."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), default=str)


def _node_settings(node: dict) -> dict:
    """Behavior-bearing settings of one node. Layout and notes are excluded."""
    sig: dict[str, Any] = {
        "type": node.get("type"),
        "typeVersion": node.get("typeVersion"),
        "parameters": node.get("parameters") or {},
    }
    for key in ("onError", "alwaysOutputData", "disabled", "retryOnFail",
                "maxTries", "waitBetweenTries", "continueOnFail"):
        value = node.get(key)
        if value not in (None, False):
            sig[key] = value
    return sig


def _nodes_by_name(workflow: dict) -> dict[str, dict]:
    """Index nodes by name; duplicate names get a #2, #3 suffix."""
    indexed: dict[str, dict] = {}
    seen: dict[str, int] = {}
    nodes = workflow.get("nodes", [])
    for node in (nodes if isinstance(nodes, list) else []):
        if not isinstance(node, dict):
            continue
        name = str(node.get("name") or "")
        seen[name] = seen.get(name, 0) + 1
        key = name if seen[name] == 1 else f"{name}#{seen[name]}"
        indexed[key] = node
    return indexed


def _connections_signature(workflow: dict) -> dict[str, Any]:
    """Normalized connections: source -> type -> outputs -> sorted edges."""
    conns = workflow.get("connections", {})
    sig: dict[str, Any] = {}
    if not isinstance(conns, dict):
        return sig
    for source, entry in conns.items():
        if not isinstance(entry, dict):
            continue
        norm_entry: dict[str, Any] = {}
        for conn_type, outputs in entry.items():
            if not isinstance(outputs, list):
                continue
            norm_entry[conn_type] = [
                sorted(_canonical(edge) for edge in out) if isinstance(out, list) else out
                for out in outputs
            ]
        sig[str(source)] = norm_entry
    return sig


def _graph_diffs(exported: dict, live: dict) -> list[str]:
    """Compare every node's settings and every connection edge by name."""
    diffs: list[str] = []
    exp_nodes = _nodes_by_name(exported)
    live_nodes = _nodes_by_name(live)
    missing = sorted(set(exp_nodes) - set(live_nodes))
    extra = sorted(set(live_nodes) - set(exp_nodes))
    if missing:
        diffs.append("nodes missing on live: " + ", ".join(missing[:5]) +
                     (" ..." if len(missing) > 5 else ""))
    if extra:
        diffs.append("nodes not in export: " + ", ".join(extra[:5]) +
                     (" ..." if len(extra) > 5 else ""))
    changed: list[str] = []
    for name in sorted(set(exp_nodes) & set(live_nodes)):
        exp_sig = _node_settings(exp_nodes[name])
        live_sig = _node_settings(live_nodes[name])
        if _canonical(exp_sig) == _canonical(live_sig):
            continue
        fields = [key for key in sorted(set(exp_sig) | set(live_sig))
                  if _canonical(exp_sig.get(key)) != _canonical(live_sig.get(key))]
        changed.append("%s (%s)" % (name, ", ".join(fields)))
    if changed:
        diffs.append("node settings differ: " + "; ".join(changed[:5]) +
                     (" ... and %d more" % (len(changed) - 5) if len(changed) > 5 else ""))
    exp_conn = _connections_signature(exported)
    live_conn = _connections_signature(live)
    if _canonical(exp_conn) != _canonical(live_conn):
        changed_sources = sorted(
            source for source in set(exp_conn) | set(live_conn)
            if _canonical(exp_conn.get(source)) != _canonical(live_conn.get(source))
        )
        diffs.append("connections differ at: " +
                     ", ".join(changed_sources[:5]) +
                     (" ..." if len(changed_sources) > 5 else ""))
    return diffs


def _find_live_workflow(
    live_workflows: list[dict],
    exported_workflow: dict,
) -> dict | None:
    """Find the live workflow that matches an exported one.

    Matches in priority order:
      1. By webhook path (any exported webhook path === any live webhook path),
         preferring the ACTIVE live workflow when several share the path (the
         deploy cutover keeps superseded workflows as INACTIVE rollback
         artifacts, so a naive first-match can report DRIFT against a stale
         twin).
      2. By name (case-insensitive), also preferring the ACTIVE twin.
    """
    exported_paths = set(_extract_webhook_paths(exported_workflow))
    exported_name = (exported_workflow.get("name") or "").strip().lower()

    # Priority 1: webhook path match (active preferred)
    if exported_paths:
        by_path = [
            live for live in live_workflows
            if exported_paths & set(_extract_webhook_paths(live))
        ]
        if by_path:
            return next((w for w in by_path if w.get("active")), by_path[0])

    # Priority 2: name match (active preferred)
    if exported_name:
        by_name = [
            live for live in live_workflows
            if (live.get("name") or "").strip().lower() == exported_name
        ]
        if by_name:
            return next((w for w in by_name if w.get("active")), by_name[0])

    return None


def _load_workflow_file(filepath: Path) -> dict | None:
    """Load a workflow JSON file, returning None on parse failure."""
    try:
        with open(filepath, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (ValueError, OSError) as exc:
        print(f"  SKIP -- cannot parse {filepath.name}: {exc}", file=sys.stderr)
        return None


def _report(label: str, status: str, details: str) -> int:
    """Print a per-workflow line and return the exit-significant code.

    status is one of MATCH, DRIFT, SKIP.
    Returns 0 for MATCH/SKIP, 1 for DRIFT, 2 for unreachable.
    """
    marker = {"MATCH": "\033[32mMATCH\033[0m",
              "DRIFT": "\033[31mDRIFT\033[0m",
              "SKIP": "\033[33mSKIP\033[0m",
              "UNREACHABLE": "\033[33mUNREACHABLE\033[0m"}.get(status, status)
    print(f"  [{marker}] {label} -- {details}")
    if status == "DRIFT":
        return 1
    if status == "UNREACHABLE":
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="n8n deployment drift detector -- read-only reconciliation (onb-4)"
    )
    p.add_argument(
        "--config-dir",
        default=None,
        help="directory containing *.workflow.json files (default: <script_dir>/../config/n8n)",
    )
    p.add_argument(
        "--timeout",
        type=int,
        default=15,
        help="API request timeout in seconds (default: 15)",
    )
    args = p.parse_args(argv)

    # Resolve config directory
    if args.config_dir:
        config_dir = Path(args.config_dir)
    else:
        script_dir = Path(__file__).resolve().parent
        config_dir = script_dir.parent / "config" / "n8n"

    # Environment
    api_url = os.environ.get("N8N_API_URL", "").strip()
    api_key = os.environ.get("N8N_API_KEY", "").strip()

    # Bare-host URLs silently 404 on every n8n endpoint; auto-append the API root.
    if api_url and not api_url.rstrip("/").endswith("/api/v1"):
        api_url = api_url.rstrip("/") + "/api/v1"

    if not api_url or not api_key:
        print(
            f"N8N_API_URL={_redacted(api_url)} N8N_API_KEY={_redacted(api_key)} "
            f"-- both must be set; cannot verify n8n deployment",
            file=sys.stderr,
        )
        return 2

    # Discover exported workflows
    workflow_files = sorted(config_dir.glob("*.workflow.json"))
    if not workflow_files:
        print(f"No *.workflow.json files found in {config_dir}", file=sys.stderr)
        return 2

    # Fetch live workflow list from n8n (paginated: limit=100 + nextCursor loop)
    print(f"n8n deployment drift check -- {api_url} (API key {_redacted(api_key)})")
    print(f"Comparing {len(workflow_files)} exported workflow(s) against live instance\n")

    code, live_workflows = _fetch_all_workflows(
        api_url, api_key, timeout=args.timeout,
    )
    if code != 0:
        print("UNREACHABLE -- cannot fetch live workflows (paginated fetch failed)")
        return 2

    print(f"Live instance has {len(live_workflows)} workflow(s)\n")

    # Deliberately un-imported fallbacks (see config/n8n/README.md): their absence
    # from the live instance is the intended state, not drift.
    DOCUMENTED_UNUSED = {"podbean-broker.workflow.json"}

    exit_code = 0

    for wf_file in workflow_files:
        label = wf_file.name

        if label in DOCUMENTED_UNUSED:
            print(f"  [SKIP] {label} -- documented-unimported fallback "
                  f"(config/n8n/README.md); absence from live is expected")
            continue

        exported = _load_workflow_file(wf_file)
        if exported is None:
            exit_code = max(exit_code, 1)
            continue

        live = _find_live_workflow(live_workflows, exported)

        if live is None:
            exported_name = exported.get("name", "(unnamed)")
            exported_paths = _extract_webhook_paths(exported)
            exported_webhook = f"webhook(s): {', '.join(exported_paths)}" if exported_paths else "no webhook"
            exit_code = max(
                exit_code,
                _report(label, "DRIFT",
                        f"not found on live instance (exported name='{exported_name}', {exported_webhook})"),
            )
            continue

        # Compare structural properties
        exported_nodes = len(exported.get("nodes", []))
        exported_conns = _count_connections(exported)
        exported_active = bool(exported.get("active", False))
        exported_paths = _extract_webhook_paths(exported)

        live_nodes = len(live.get("nodes", []))
        live_conns = _count_connections(live)
        live_active = bool(live.get("active", False))
        live_paths = _extract_webhook_paths(live)

        diffs: list[str] = []
        if exported_nodes != live_nodes:
            diffs.append(f"nodes: exported={exported_nodes} live={live_nodes}")
        if exported_conns != live_conns:
            diffs.append(f"connections: exported={exported_conns} live={live_conns}")
        if exported_active != live_active:
            diffs.append(f"active: exported={exported_active} live={live_active}")
        if exported_paths != live_paths:
            diffs.append(f"webhooks: exported={exported_paths} live={live_paths}")
        diffs.extend(_graph_diffs(exported, live))

        if diffs:
            exit_code = max(exit_code, _report(label, "DRIFT", "; ".join(diffs)))
        else:
            exit_code = max(
                exit_code,
                _report(label, "MATCH",
                        f"nodes={exported_nodes} connections={exported_conns} "
                        f"active={exported_active} webhooks={exported_paths}"),
            )

    print(f"\nResult: exit {exit_code} "
          f"({'MATCH' if exit_code == 0 else 'DRIFT' if exit_code == 1 else 'UNREACHABLE'})")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

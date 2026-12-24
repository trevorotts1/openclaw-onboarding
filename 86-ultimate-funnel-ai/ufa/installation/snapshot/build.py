"""Generate the snapshot manifest and the human-readable inventory for later capture.

Offline only: this reads the allowlist and the W01 to W08 definitions and writes the two documents.
It never imports into Convert & Flow, creates a snapshot or claims an agency capture.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import rules

SHA_TOKEN_RE = re.compile(r"\b[0-9a-f]{64}\b")
INVENTORY_PHRASES = (
    "# Ultimate Funnel Snapshot v1.0",
    "No snapshot or container has been created or loaded",
    "no agency capture was run during this build",
    "Status: planned_not_captured",
    "## Included classes",
    "## Excluded classes",
    "## Workflow definitions",
    "## Checks",
    "Trigger suppression: yes",
    "Active senders: none",
    "Paid ads: none",
    "Real IDs: none",
    "## Bind only in the destination",
    "## Capture rules for later use",
)


def _entries(allowlist: Dict[str, Any]) -> List[Dict[str, Any]]:
    entries = []
    for row in allowlist["included_classes"]:
        entry = {"class": row["class"], "state": row["state"], "what": row["what"], "items": list(row["items"])}
        if "stages" in row:
            entry["stages"] = list(row["stages"])
            entry["allows_skipped_stages"] = row["allows_skipped_stages"]
        entries.append(entry)
    return entries


def build_manifest(allowlist: Optional[Dict[str, Any]] = None, *,
                   workflows_dir: Optional[Any] = None) -> Dict[str, Any]:
    """The deterministic manifest of every allowlisted class and workflow, for later isolated capture."""
    allowlist = rules.default_allowlist() if allowlist is None else allowlist
    rules.require_valid_allowlist(allowlist, workflows_dir=workflows_dir)
    workflows = []
    for index, row in enumerate(allowlist["workflows"]):
        details, problems = rules._workflow_file(row, index, workflows_dir)
        if problems or details is None:
            raise rules.SnapshotRefusal(f"workflow {row['workflow_id']} cannot be read", problems=problems)
        workflows.append({
            "workflow_id": row["workflow_id"],
            "name": details["name"],
            "folder": row["folder"],
            "source": details["source"],
            "sha256": details["sha256"],
            "state": row["state"],
            "armed": row["armed"],
            "trigger_suppressed": row["trigger_suppressed"],
            "steps": details["steps"],
            "stops": details["stops"],
        })
    return {
        "schema_version": rules.SCHEMA_VERSION,
        "format": rules.MANIFEST_FORMAT,
        "snapshot": allowlist["snapshot"],
        "status": rules.MANIFEST_STATUS,
        "allowlist_sha256": rules.digest(allowlist),
        "capture": {name: allowlist["capture"][name] for name in rules.CAPTURE_KEYS},
        "entries": _entries(allowlist),
        "workflows": workflows,
        "excluded_classes": [row["class"] for row in allowlist["excluded_classes"]],
        "checks": {"trigger_suppression": True, "active_senders": [], "paid_ads": [], "real_ids": []},
        "bind_in_destination": list(allowlist["bind_in_destination"]),
        "capture_rules": list(allowlist["capture_rules"]),
    }


def _cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_inventory(allowlist: Optional[Dict[str, Any]] = None, manifest: Optional[Dict[str, Any]] = None, *,
                     workflows_dir: Optional[Any] = None) -> str:
    """The human-readable inventory of the snapshot allowlist, its workflows and its checks."""
    allowlist = rules.default_allowlist() if allowlist is None else allowlist
    manifest = build_manifest(allowlist, workflows_dir=workflows_dir) if manifest is None else manifest
    capture = manifest["capture"]
    checks = manifest["checks"]
    lines = [
        "# Ultimate Funnel Snapshot v1.0",
        "",
        "Design only. No snapshot or container has been created or loaded, and no agency capture was run during this build.",
        "This inventory and its manifest (`manifest.json`) describe the versioned allowlist for later capture in an isolated location.",
        "",
        f"- Snapshot: {manifest['snapshot']}",
        f"- Status: {manifest['status']}",
        "- Capture mode: export only; isolated location required; captured: "
        + ("yes" if capture["captured"] else "no") + "; imported: " + ("yes" if capture["imported"] else "no")
        + "; agency capture: " + ("yes" if capture["agency_capture"] else "no"),
        f"- Allowlist SHA-256: `{manifest['allowlist_sha256']}`",
        "",
        "## Included classes",
        "",
        "| Class | State | Items | What |",
        "| --- | --- | --- | --- |",
    ]
    for entry in manifest["entries"]:
        what = entry["what"]
        if entry.get("stages"):
            what = what + " Stages: " + ", ".join(entry["stages"]) + "."
        items = ", ".join(f"`{item}`" for item in entry["items"])
        lines.append(f"| `{_cell(entry['class'])}` | {_cell(entry['state'])} | {_cell(items)} | {_cell(what)} |")
    lines += [
        "",
        "## Excluded classes",
        "",
        "| Class | Why it is excluded |",
        "| --- | --- |",
    ]
    reasons = {row["class"]: row["reason"] for row in allowlist["excluded_classes"]}
    for name in manifest["excluded_classes"]:
        lines.append(f"| `{_cell(name)}` | {_cell(reasons.get(name, ''))} |")
    lines += [
        "",
        "## Workflow definitions",
        "",
        "| ID | Name | Source | SHA-256 | State | Armed | Trigger suppressed | Steps | Stops |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in manifest["workflows"]:
        lines.append(
            f"| {_cell(row['workflow_id'])} | {_cell(row['name'])} | `{_cell(row['source'])}` | `{row['sha256']}` | "
            f"{_cell(row['state'])} | {'yes' if row['armed'] else 'no'} | "
            f"{'yes' if row['trigger_suppressed'] else 'no'} | {row['steps']} | {row['stops']} |")
    lines += [
        "",
        "## Checks",
        "",
        f"- Trigger suppression: {'yes' if checks['trigger_suppression'] else 'no'}",
        f"- Active senders: {', '.join(checks['active_senders']) or 'none'}",
        f"- Paid ads: {', '.join(checks['paid_ads']) or 'none'}",
        f"- Real IDs: {', '.join(checks['real_ids']) or 'none'}",
        "",
        "## Bind only in the destination",
        "",
    ]
    lines += [f"- {rule}" for rule in manifest["bind_in_destination"]]
    lines += ["", "## Capture rules for later use", ""]
    lines += [f"- {rule}" for rule in manifest["capture_rules"]]
    return "\n".join(lines) + "\n"


def validate_manifest(manifest: Any, allowlist: Optional[Dict[str, Any]] = None, *,
                      workflows_dir: Optional[Any] = None,
                      forbidden_values: Sequence[str] = ()) -> List[rules.Problem]:
    """Every problem with a generated manifest against its allowlist and the workflow definitions."""
    allowlist = rules.default_allowlist() if allowlist is None else allowlist
    try:
        expected = build_manifest(allowlist, workflows_dir=workflows_dir)
    except rules.SnapshotRefusal as exc:
        return list(exc.problems)
    if not isinstance(manifest, dict):
        return [rules.Problem("manifest", "wrong_type", "the manifest is an object")]
    found: List[rules.Problem] = []
    for field in ("schema_version", "format", "snapshot"):
        if manifest.get(field) != expected[field]:
            found.append(rules.Problem(field, "manifest_mismatch", f"must be {expected[field]!r}"))
    status = manifest.get("status")
    if status != rules.MANIFEST_STATUS:
        code = "live_claim" if status in ("captured", "imported", "live", "done") else "not_allowed"
        found.append(rules.Problem("status", code, f"status must be {rules.MANIFEST_STATUS!r}"))
    capture = manifest.get("capture")
    if not isinstance(capture, dict):
        found.append(rules.Problem("capture", "missing", "the capture status block is required"))
    else:
        for name in ("captured", "imported", "agency_capture"):
            if capture.get(name) is True:
                found.append(rules.Problem(f"capture.{name}", "live_claim",
                                           "this build makes no live import and claims no agency capture"))
            elif capture.get(name) != expected["capture"][name]:
                found.append(rules.Problem(f"capture.{name}", "manifest_mismatch", "must be false"))
        for name in rules.CAPTURE_KEYS:
            if name in ("captured", "imported", "agency_capture"):
                continue
            if capture.get(name) != expected["capture"][name]:
                found.append(rules.Problem(f"capture.{name}", "manifest_mismatch", "does not match the allowlist"))
    for field in ("allowlist_sha256", "entries", "workflows", "excluded_classes", "bind_in_destination",
                  "capture_rules"):
        if manifest.get(field) != expected[field]:
            found.append(rules.Problem(field, "manifest_mismatch",
                                       f"{field} does not match the allowlist and the workflows"))
    checks = manifest.get("checks")
    if checks != expected["checks"]:
        if not isinstance(checks, dict):
            found.append(rules.Problem("checks", "missing", "the manifest lists its four checks"))
        else:
            if checks.get("trigger_suppression") is not True:
                found.append(rules.Problem("checks.trigger_suppression", "trigger_not_suppressed",
                                           "every workflow trigger is suppressed"))
            for name, code in (("active_senders", "active_sender"), ("paid_ads", "paid_ad"), ("real_ids", "real_id")):
                if checks.get(name) != []:
                    found.append(rules.Problem(f"checks.{name}", code, f"{name} must be empty"))
            for name in ("trigger_suppression", "active_senders", "paid_ads", "real_ids"):
                if checks.get(name) != expected["checks"][name] and not any(p.where == f"checks.{name}" for p in found):
                    found.append(rules.Problem(f"checks.{name}", "manifest_mismatch", "does not match the checks"))
    found += rules._content_problems(manifest, "manifest", forbidden_values=forbidden_values)
    return found


def validate_inventory(text: Any, manifest: Optional[Dict[str, Any]] = None, *,
                       forbidden_values: Sequence[str] = ()) -> List[rules.Problem]:
    """Every problem with the human-readable inventory: missing facts or any client-specific value."""
    if not isinstance(text, str):
        return [rules.Problem("inventory", "wrong_type", "the inventory is text")]
    found: List[rules.Problem] = []
    for phrase in INVENTORY_PHRASES:
        if phrase not in text:
            found.append(rules.Problem("inventory", "missing", f"the inventory lacks {phrase!r}"))
    if manifest is not None:
        if manifest.get("allowlist_sha256") and manifest["allowlist_sha256"] not in text:
            found.append(rules.Problem("inventory", "missing", "the inventory lacks the allowlist digest"))
        for row in manifest.get("workflows", []):
            for field in ("workflow_id", "source", "sha256"):
                if row.get(field) and row[field] not in text:
                    found.append(rules.Problem("inventory", "missing",
                                               f"the inventory lacks {field} for {row.get('workflow_id')}"))
    cleaned = SHA_TOKEN_RE.sub("", text)
    found += rules._scan_text(cleaned, "inventory")
    for forbidden in forbidden_values:
        if forbidden and forbidden in text:
            found.append(rules.Problem("inventory", "client_data",
                                       "carries a value named as this client's own identifier"))
    return found


def write_docs(target_dir: Any, allowlist: Optional[Dict[str, Any]] = None, *,
               workflows_dir: Optional[Any] = None) -> Dict[str, str]:
    """Write manifest.json and inventory.md into target_dir after checking both; returns their paths."""
    allowlist = rules.default_allowlist() if allowlist is None else allowlist
    manifest = build_manifest(allowlist, workflows_dir=workflows_dir)
    inventory = render_inventory(allowlist, manifest, workflows_dir=workflows_dir)
    problems = validate_manifest(manifest, allowlist, workflows_dir=workflows_dir)
    problems += validate_inventory(inventory, manifest)
    if problems:
        raise rules.SnapshotRefusal("the generated snapshot documents are not valid: "
                                    + "; ".join(str(p) for p in problems[:5]), problems=problems)
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    manifest_path = target / "manifest.json"
    inventory_path = target / "inventory.md"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    inventory_path.write_text(inventory, encoding="utf-8")
    return {"manifest": str(manifest_path), "inventory": str(inventory_path)}

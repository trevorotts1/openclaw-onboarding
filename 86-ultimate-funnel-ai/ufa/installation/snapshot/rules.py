"""The rules of Ultimate Funnel Snapshot v1.0: what may be captured and what never may.

Offline only. The allowlist names disabled, neutral classes and workflow definitions W01 to W08.
`inspect_allowlist` lists every included class, excluded class and workflow with its own findings;
`validate_allowlist` returns every problem; `require_valid_allowlist` raises SnapshotRefusal. Nothing
here imports into Convert & Flow, creates a snapshot, calls a provider or writes a file outside the
target directory it is given. The snapshot is a design: no agency capture ran during this build.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from ufa.core.contracts import interfaces

PACKAGE_DIR = Path(__file__).resolve().parent
ALLOWLIST_FILE = PACKAGE_DIR / "allowlist.json"
MANIFEST_FILE = PACKAGE_DIR / "manifest.json"
INVENTORY_FILE = PACKAGE_DIR / "inventory.md"

SCHEMA_VERSION = "1.0"
ALLOWLIST_FORMAT = "ufa.snapshot_allowlist"
MANIFEST_FORMAT = "ufa.snapshot_manifest"
SNAPSHOT_NAME = "Ultimate Funnel Snapshot v1.0"
MANIFEST_STATUS = "planned_not_captured"

REQUIRED_INCLUDED = (
    "funnel_layout", "form_template", "crm_pipeline", "crm_field", "crm_tag", "custom_value",
    "workflow_skeleton", "tracking_dictionary", "report_layout", "event_hook",
)
REQUIRED_EXCLUDED = (
    "ad_campaign", "purchase", "lead", "contact", "appointment", "conversation", "integration",
    "client_media", "claim", "url", "account_token", "client_data", "approval", "previous_result",
    "live_audience", "sender", "client_code_or_id",
)
PIPELINE_STAGES = ("New", "Registered", "Qualified", "Booked", "Attended", "Won", "Lost")
WORKFLOW_FOLDERS = {
    "W01": "W01-web-capture",
    "W02": "W02-native-lead",
    "W03": "W03-conversation",
    "W04": "W04-registration",
    "W05": "W05-booking-attendance",
    "W06": "W06-payment-refund",
    "W07": "W07-recovery-suppression",
    "W08": "W08-results-errors",
}
WORKFLOW_IDS = tuple(WORKFLOW_FOLDERS)
CAPTURE_KEYS = ("mode", "captured", "imported", "agency_capture", "isolated_location", "source", "next_step")
CAPTURE_REQUIRED = {
    "mode": "export_only",
    "captured": False,
    "imported": False,
    "agency_capture": False,
    "isolated_location": True,
    "source": "clean_convert_and_flow_template_location",
}
PAID_AD_NAMES = {"ad-campaign", "ad_campaign", "paid-ad", "paid_ad", "paid-ads", "paid_ads", "ads"}

ITEM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
PLACEHOLDER_RE = re.compile(r"^\{[a-z][a-z0-9_]*\}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
PROVIDER_ID_RE = re.compile(
    r"\b(?:GTM-[A-Z0-9]{3,}|G-[A-Z0-9]{4,}|AW-[0-9]{4,}|UA-[0-9]+-[0-9]+|DC-[0-9]+|GT-[A-Z0-9]{4,}|"
    r"act_[0-9]{4,}|em_[0-9]{4,})\b")
LONG_NUMBER_RE = re.compile(r"\b[0-9]{8,}\b")
URL_RE = re.compile(r"(?i)\bhttps?://|\bwww\.[a-z0-9-]+|\b[a-z0-9-]+\.(?:com|net|org|io|co|app|ai)\b")
EMAIL_RE = re.compile(r"\b[^@\s]+@[^@\s]+\.[^@\s]+\b")
PHONE_RE = re.compile(r"^\+?[0-9][0-9 ().-]{8,}[0-9]$")
SAMPLE_ID_RE = re.compile(
    r"\b(?:client|workspace|location|run|binding|contact|experiment|approval|form|page|media|creative|"
    r"destination|offer|report|decision|release|job|command)-(?:a|b|1|2)\b")
ABSOLUTE_PATH_RE = re.compile(r"(?:^|[\s\"'(])/(?:Users|Volumes|home|data|private|tmp|var)/|^[A-Za-z]:\\\\|^~[\\/]")
SECRET_KEY_RE = re.compile(
    r"(?i)^(token|bearer|(.*_)?(password|passwd|secret|api_?key|access_token|refresh_token|auth_token|"
    r"bearer_token|private_key|authorization|cookie))$")
SECRET_VALUE_RE = re.compile(
    r"(?i)^\s*bearer\s+\S|\b(sk|pk|rk)[-_][A-Za-z0-9_-]{20,}|\bpit-[0-9a-f]{8}-|\bgh[opsur]_[A-Za-z0-9]{20,}|"
    r"\bxox[abprs]-\S{8,}|\beyJ[\w-]{10,}\.[\w-]{10,}\.|\b-----BEGIN [A-Z ]*KEY")
PII_KEYS = {
    "email", "e_mail", "phone", "phone_number", "mobile", "first_name", "last_name", "full_name",
    "contact_name", "customer_name", "home_address", "message_text", "chat_content", "answers",
}
CLIENT_ID_KEYS = {"client_id", "workspace_id", "location_id", "run_id", "binding_id", "contact_id"}
SHA_KEYS = {"sha256", "allowlist_sha256"}
ACTIVE_KEYS = {"active", "enabled", "armed", "live", "published", "publish"}
SENDER_KEYS = {"sender", "senders", "active_sender", "from_number", "email_sender"}


class SnapshotRefusal(interfaces.Refusal):
    """The snapshot allowlist, manifest or inventory was refused and nothing was changed."""

    def __init__(self, message: str, *, code: str = "invalid_input", problems: Sequence["Problem"] = ()):
        self.problems = list(problems)
        self.code = code
        super().__init__(message)


class Problem(NamedTuple):
    where: str
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.where or 'the snapshot'}: {self.message}"


def default_allowlist() -> Dict[str, Any]:
    """A fresh copy of the versioned allowlist in this package folder."""
    return json.loads(ALLOWLIST_FILE.read_text(encoding="utf-8"))


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def file_digest(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def workflow_root(workflows_dir: Optional[Any] = None) -> Path:
    """The skill's workflows folder, beside ufa/; never an absolute path stored in a file."""
    return Path(workflows_dir) if workflows_dir is not None else Path(__file__).resolve().parents[3] / "workflows"


def workflow_source(workflow_id: str) -> str:
    if workflow_id not in WORKFLOW_FOLDERS:
        raise ValueError(f"there is no snapshot workflow {workflow_id!r}")
    return f"workflows/{WORKFLOW_FOLDERS[workflow_id]}/workflow.json"


def _plain_line(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and "\n" not in value and "\r" not in value and len(value) <= 300


def _is_paid_ad(name: Any) -> bool:
    return isinstance(name, str) and name.lower().replace(" ", "-") in PAID_AD_NAMES


def _scan_text(text: str, where: str) -> List[Problem]:
    found: List[Problem] = []
    if not isinstance(text, str):
        return found
    if SECRET_VALUE_RE.search(text):
        found.append(Problem(where, "secret", "looks like a token or secret; a secret never goes into the snapshot"))
    if EMAIL_RE.search(text) or PHONE_RE.match(text.strip()):
        found.append(Problem(where, "pii", "looks like a raw personal detail"))
    if PROVIDER_ID_RE.search(text) or LONG_NUMBER_RE.search(text):
        found.append(Problem(where, "real_id", "carries a concrete account or provider ID"))
    if URL_RE.search(text):
        found.append(Problem(where, "real_url", "carries a concrete URL or domain; bind it in the destination only"))
    if SAMPLE_ID_RE.search(text):
        found.append(Problem(where, "real_id", "carries a client, workspace, location or run identifier"))
    if ABSOLUTE_PATH_RE.search(text):
        found.append(Problem(where, "absolute_path", "carries an absolute path; use a repository-relative path"))
    return found


def _content_problems(value: Any, where: str = "", *, forbidden_values: Sequence[str] = ()) -> List[Problem]:
    found: List[Problem] = []

    def check_text(text: str, place: str) -> None:
        found.extend(_scan_text(text, place))
        for forbidden in forbidden_values:
            if forbidden and forbidden in text:
                found.append(Problem(place, "client_data", "carries a value named as this client's own identifier"))
                break

    def walk(item: Any, path: str) -> None:
        if isinstance(item, dict):
            for key, child in item.items():
                name = str(key)
                inside = f"{path}.{name}" if path else name
                low = name.lower()
                if SECRET_KEY_RE.match(name) and child is not None:
                    found.append(Problem(inside, "secret", "a secret field never goes into the snapshot"))
                if low in PII_KEYS:
                    found.append(Problem(inside, "pii", "a raw personal detail field never goes into the snapshot"))
                if low in CLIENT_ID_KEYS:
                    found.append(Problem(inside, "client_id", "a client identity field never goes into the snapshot"))
                if name in SHA_KEYS and isinstance(child, str) and SHA256_RE.match(child):
                    continue
                check_text(name, inside)
                walk(child, inside)
        elif isinstance(item, list):
            for i, child in enumerate(item):
                walk(child, f"{path}[{i}]")
        elif isinstance(item, str):
            check_text(item, path)

    walk(value, where)
    return found


def _active_flags(value: Any, where: str = "", *, skip_keys: Sequence[str] = ()) -> List[Problem]:
    found: List[Problem] = []
    if isinstance(value, dict):
        for key, item in value.items():
            name = str(key)
            inside = f"{where}.{name}" if where else name
            low = name.lower()
            if name in skip_keys:
                continue
            if low in ACTIVE_KEYS and item is True:
                found.append(Problem(inside, "active", "every included object stays disabled; nothing is armed or active"))
            if low in SENDER_KEYS and item not in (None, False, [], ""):
                found.append(Problem(inside, "active_sender", "no active sender may be part of the snapshot"))
            found += _active_flags(item, inside, skip_keys=skip_keys)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            found += _active_flags(item, f"{where}[{i}]", skip_keys=skip_keys)
    return found


def _header_problems(allowlist: Dict[str, Any]) -> List[Problem]:
    found: List[Problem] = []
    if allowlist.get("schema_version") != SCHEMA_VERSION:
        found.append(Problem("schema_version", "unsupported_version", "must be 1.0"))
    if allowlist.get("format") != ALLOWLIST_FORMAT:
        found.append(Problem("format", "not_allowed", f"must be {ALLOWLIST_FORMAT}"))
    if allowlist.get("snapshot") != SNAPSHOT_NAME:
        found.append(Problem("snapshot", "not_allowed", f"must be {SNAPSHOT_NAME!r}"))
    if not _plain_line(allowlist.get("description")):
        found.append(Problem("description", "bad_form", "description is one plain line"))
    return found


def _capture_problems(capture: Any) -> List[Problem]:
    found: List[Problem] = []
    if not isinstance(capture, dict):
        return [Problem("capture", "missing", "the capture status block is required")]
    if set(capture) != set(CAPTURE_KEYS):
        found.append(Problem("capture", "unknown_field", "capture carries exactly its named fields"))
    for name in ("captured", "imported", "agency_capture"):
        value = capture.get(name)
        if not isinstance(value, bool):
            found.append(Problem(f"capture.{name}", "wrong_type", "must be true or false"))
        elif value:
            found.append(Problem(f"capture.{name}", "live_claim",
                                 "this build makes no live import and claims no agency capture"))
    if capture.get("mode") != CAPTURE_REQUIRED["mode"]:
        found.append(Problem("capture.mode", "not_allowed", "capture is export only"))
    if capture.get("isolated_location") is not True:
        found.append(Problem("capture.isolated_location", "not_allowed", "capture needs an isolated location"))
    if capture.get("source") != CAPTURE_REQUIRED["source"]:
        found.append(Problem("capture.source", "not_allowed", "capture starts from a clean Convert & Flow template location"))
    if not _plain_line(capture.get("next_step")):
        found.append(Problem("capture.next_step", "bad_form", "next_step is one plain line"))
    return found


def _included_row_problems(row: Any, index: int) -> List[Problem]:
    where = f"included_classes[{index}]"
    if not isinstance(row, dict):
        return [Problem(where, "wrong_type", "an included class is an object")]
    found: List[Problem] = []
    name = row.get("class")
    cls = name if isinstance(name, str) else None
    if not isinstance(name, str) or not name.strip():
        found.append(Problem(f"{where}.class", "missing", "an included class needs its class name"))
    elif name not in REQUIRED_INCLUDED:
        found.append(Problem(where, "unknown_class", f"{name} is not an included snapshot class"))
    allowed = {"class", "what", "state", "items"}
    if cls == "crm_pipeline":
        allowed |= {"stages", "allows_skipped_stages"}
    extra = set(row) - allowed
    if extra:
        found.append(Problem(where, "unknown_field", "unknown fields: " + ", ".join(sorted(extra))))
    if _is_paid_ad(name):
        found.append(Problem(where, "paid_ad", "paid ads are excluded and never included"))
    if not _plain_line(row.get("what")):
        found.append(Problem(f"{where}.what", "bad_form", "what is one plain line"))
    state = row.get("state")
    if state != "disabled":
        found.append(Problem(f"{where}.state", "active" if state in ("active", "enabled", "live", "armed") else "not_disabled",
                             "an included class stays disabled"))
    items = row.get("items")
    if not isinstance(items, list) or not items:
        found.append(Problem(f"{where}.items", "missing", "an included class lists its neutral items"))
    else:
        seen = set()
        for i, item in enumerate(items):
            if not isinstance(item, str) or not ITEM_RE.match(item):
                found.append(Problem(f"{where}.items[{i}]", "bad_form", "an item is a short neutral name"))
                continue
            if item in seen:
                found.append(Problem(f"{where}.items[{i}]", "duplicate", f"the item {item!r} is listed twice"))
            seen.add(item)
            if _is_paid_ad(item):
                found.append(Problem(f"{where}.items[{i}]", "paid_ad", "paid ads are excluded and never included"))
    if cls == "crm_pipeline":
        if row.get("stages") != list(PIPELINE_STAGES):
            found.append(Problem(f"{where}.stages", "pipeline_stages",
                                 f"the pipeline stages must be {list(PIPELINE_STAGES)}"))
        if row.get("allows_skipped_stages") is not True:
            found.append(Problem(f"{where}.allows_skipped_stages", "pipeline_stages", "a skipped stage is supported"))
    if cls == "workflow_skeleton":
        if items != list(WORKFLOW_IDS):
            found.append(Problem(f"{where}.items", "workflow_items", "the workflow skeletons are W01 to W08"))
    found += _active_flags({k: v for k, v in row.items() if k not in ("state", "allows_skipped_stages")}, where)
    return found


def _excluded_row_problems(row: Any, index: int) -> List[Problem]:
    where = f"excluded_classes[{index}]"
    if not isinstance(row, dict):
        return [Problem(where, "wrong_type", "an excluded class is an object")]
    found: List[Problem] = []
    if set(row) != {"class", "reason"}:
        found.append(Problem(where, "unknown_field", "an excluded class carries class and reason"))
    if not isinstance(row.get("class"), str) or not row["class"].strip():
        found.append(Problem(f"{where}.class", "missing", "an excluded class needs its class name"))
    elif row["class"] not in REQUIRED_EXCLUDED:
        found.append(Problem(where, "unknown_class", f"{row['class']} is not an excluded snapshot class"))
    if not _plain_line(row.get("reason")):
        found.append(Problem(f"{where}.reason", "bad_form", "reason is one plain line"))
    return found


def _workflow_row_problems(row: Any, index: int) -> List[Problem]:
    where = f"workflows[{index}]"
    if not isinstance(row, dict):
        return [Problem(where, "wrong_type", "a workflow row is an object")]
    found: List[Problem] = []
    if set(row) != {"workflow_id", "folder", "state", "trigger_suppressed", "armed"}:
        found.append(Problem(where, "unknown_field", "a workflow row carries workflow_id, folder, state, "
                                                     "trigger_suppressed and armed"))
    wid = row.get("workflow_id")
    if not isinstance(wid, str) or not wid.strip():
        found.append(Problem(f"{where}.workflow_id", "missing", "a workflow row names its workflow id"))
    elif wid in WORKFLOW_FOLDERS and row.get("folder") != WORKFLOW_FOLDERS[wid]:
        found.append(Problem(f"{where}.folder", "wrong_workflow", f"{wid} lives in {WORKFLOW_FOLDERS[wid]}"))
    state = row.get("state")
    if state != "disabled":
        found.append(Problem(f"{where}.state", "active" if state in ("active", "enabled", "live", "armed") else "not_disabled",
                             "a workflow skeleton stays disabled"))
    if row.get("trigger_suppressed") is not True:
        found.append(Problem(f"{where}.trigger_suppressed", "trigger_not_suppressed",
                             "every workflow trigger is suppressed"))
    if row.get("armed") is not False:
        found.append(Problem(f"{where}.armed", "trigger_not_suppressed", "no workflow skeleton is armed"))
    return found


def _workflow_file(row: Any, index: int, workflows_dir: Optional[Any] = None) -> Tuple[Optional[Dict[str, Any]], List[Problem]]:
    """Read one W01 to W08 definition and check it is a neutral, inactive skeleton."""
    if (not isinstance(row, dict) or row.get("workflow_id") not in WORKFLOW_FOLDERS
            or row.get("folder") != WORKFLOW_FOLDERS[row["workflow_id"]]):
        return None, []
    wid = row["workflow_id"]
    folder = WORKFLOW_FOLDERS[wid]
    source = workflow_source(wid)
    path = workflow_root(workflows_dir) / folder / "workflow.json"
    where = f"workflows[{index}].source"
    if not path.is_file():
        return None, [Problem(where, "missing_workflow", f"{source} is missing")]
    try:
        raw = path.read_bytes()
        definition = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, [Problem(where, "bad_json", f"{source} does not parse: {exc}")]
    found: List[Problem] = []
    if not isinstance(definition, dict):
        return None, [Problem(where, "wrong_type", f"{source} is not an object")]
    name = definition.get("name")
    steps = definition.get("steps")
    stops = definition.get("stops")
    details = {
        "workflow_id": wid, "folder": folder, "source": source, "sha256": hashlib.sha256(raw).hexdigest(),
        "name": name if isinstance(name, str) else None,
        "steps": len(steps) if isinstance(steps, list) else None,
        "stops": len(stops) if isinstance(stops, list) else None,
    }
    if definition.get("schema_version") != SCHEMA_VERSION:
        found.append(Problem(where, "unsupported_version", "schema_version must be 1.0"))
    if definition.get("id") != wid:
        found.append(Problem(where, "wrong_workflow", f"the definition is not {wid}"))
    if not _plain_line(name):
        found.append(Problem(where, "bad_form", "the definition needs a name"))
    trigger = definition.get("trigger")
    triggers = definition.get("triggers")
    has_trigger = (isinstance(trigger, dict) and bool(trigger)) or (
        isinstance(triggers, list) and bool(triggers) and all(isinstance(t, dict) and t for t in triggers))
    if not has_trigger:
        found.append(Problem(where, "missing_trigger", "the skeleton names its trigger"))
    if not isinstance(steps, list) or not steps:
        found.append(Problem(where, "missing_steps", "the skeleton needs its steps"))
        steps = []
    if not isinstance(stops, list) or not stops or not all(isinstance(line, str) and line.strip() for line in stops):
        found.append(Problem(where, "no_stops", "the skeleton needs its stop branches"))
    for i, step in enumerate(steps):
        if not isinstance(step, dict):
            found.append(Problem(f"{where}.steps[{i}]", "wrong_type", "a step is an object"))
            continue
        if step.get("type") == "webhook":
            attributes = step.get("attributes") if isinstance(step.get("attributes"), dict) else {}
            url = attributes.get("url")
            if attributes.get("method") != "POST":
                found.append(Problem(f"{where}.steps[{i}]", "wrong_webhook", "a webhook step posts"))
            if not (isinstance(url, str) and PLACEHOLDER_RE.match(url)):
                found.append(Problem(f"{where}.steps[{i}].url", "real_url",
                                     "a webhook step carries only a placeholder, never an address"))
                found.append(Problem(f"{where}.steps[{i}].url", "active_sender",
                                     "a concrete webhook address would be an active sender"))
    found += _active_flags(definition, where)
    found += _content_problems(definition, where)
    return details, found


def inspect_allowlist(allowlist: Any, *, workflows_dir: Optional[Any] = None,
                      forbidden_values: Sequence[str] = ()) -> Dict[str, Any]:
    """Every included class, excluded class and workflow definition with its own findings, plus the
    four checks: trigger suppression, active senders, paid ads and real IDs."""
    findings = validate_allowlist(allowlist, workflows_dir=workflows_dir, forbidden_values=forbidden_values)
    included_rows: List[Dict[str, Any]] = []
    excluded_rows: List[Dict[str, Any]] = []
    workflow_rows: List[Dict[str, Any]] = []

    def own(prefix: str) -> List[Dict[str, Any]]:
        return [dict(p._asdict()) for p in findings if p.where == prefix or p.where.startswith(prefix + ".")]

    if isinstance(allowlist, dict):
        included = allowlist.get("included_classes")
        if isinstance(included, list):
            for i, row in enumerate(included):
                included_rows.append({
                    "class": row.get("class") if isinstance(row, dict) else None,
                    "state": row.get("state") if isinstance(row, dict) else None,
                    "items": list(row.get("items")) if isinstance(row, dict) and isinstance(row.get("items"), list) else [],
                    "what": row.get("what") if isinstance(row, dict) else None,
                    "findings": own(f"included_classes[{i}]"),
                })
        excluded = allowlist.get("excluded_classes")
        if isinstance(excluded, list):
            for i, row in enumerate(excluded):
                excluded_rows.append({
                    "class": row.get("class") if isinstance(row, dict) else None,
                    "reason": row.get("reason") if isinstance(row, dict) else None,
                    "findings": own(f"excluded_classes[{i}]"),
                })
        workflows = allowlist.get("workflows")
        if isinstance(workflows, list):
            for i, row in enumerate(workflows):
                details, _ = _workflow_file(row, i, workflows_dir)
                details = details or {}
                workflow_rows.append({
                    "workflow_id": row.get("workflow_id") if isinstance(row, dict) else None,
                    "folder": row.get("folder") if isinstance(row, dict) else None,
                    "source": details.get("source"),
                    "name": details.get("name"),
                    "sha256": details.get("sha256"),
                    "steps": details.get("steps"),
                    "stops": details.get("stops"),
                    "state": row.get("state") if isinstance(row, dict) else None,
                    "armed": row.get("armed") if isinstance(row, dict) else None,
                    "trigger_suppressed": row.get("trigger_suppressed") if isinstance(row, dict) else None,
                    "findings": own(f"workflows[{i}]"),
                })

    def locations(codes: Sequence[str]) -> List[str]:
        return sorted({p.where for p in findings if p.code in codes})

    workflow_codes = {"trigger_not_suppressed", "not_disabled", "active", "missing_workflow", "duplicate_workflow",
                      "unknown_workflow", "wrong_workflow", "missing_trigger", "missing_steps", "no_stops",
                      "workflow_items", "missing", "wrong_type"}
    trigger_ok = (
        len(workflow_rows) == len(WORKFLOW_IDS)
        and all(r["state"] == "disabled" and r["trigger_suppressed"] is True and r["armed"] is False
                and not any(f["code"] in workflow_codes for f in r["findings"]) for r in workflow_rows)
        and not any(p.code in workflow_codes and (p.where == "workflows" or p.where.startswith("workflows"))
                    for p in findings)
        and all(r["state"] == "disabled"
                and not any(f["code"] in ("active", "not_disabled", "workflow_items") for f in r["findings"])
                for r in included_rows if r["class"] == "workflow_skeleton")
    )
    checks = {
        "trigger_suppression": trigger_ok,
        "active_senders": locations(("active_sender",)),
        "paid_ads": locations(("paid_ad",)),
        "real_ids": locations(("real_id", "client_id", "real_url", "pii", "secret", "absolute_path", "client_data")),
    }
    return {
        "snapshot": allowlist.get("snapshot") if isinstance(allowlist, dict) else None,
        "included": included_rows,
        "excluded": excluded_rows,
        "workflows": workflow_rows,
        "checks": checks,
        "findings": [dict(p._asdict()) for p in findings],
        "summary": {"included": len(included_rows), "excluded": len(excluded_rows),
                    "workflows": len(workflow_rows), "findings": len(findings)},
    }


def validate_allowlist(allowlist: Any, *, workflows_dir: Optional[Any] = None,
                       forbidden_values: Sequence[str] = ()) -> List[Problem]:
    """Every problem with the versioned allowlist. Empty: it is the snapshot specification."""
    if not isinstance(allowlist, dict):
        return [Problem("allowlist", "wrong_type", "the allowlist is an object")]
    found: List[Problem] = []
    found += _header_problems(allowlist)
    found += _capture_problems(allowlist.get("capture"))

    included = allowlist.get("included_classes")
    included_names: List[Any] = []
    if not isinstance(included, list) or not included:
        found.append(Problem("included_classes", "missing", "the allowlist needs its included classes"))
        included = []
    for i, row in enumerate(included):
        found += _included_row_problems(row, i)
        if isinstance(row, dict) and isinstance(row.get("class"), str):
            name = row["class"]
            if name in included_names:
                found.append(Problem(f"included_classes[{i}]", "duplicate", f"{name} is listed twice"))
            included_names.append(name)
    for name in REQUIRED_INCLUDED:
        if name not in included_names:
            found.append(Problem("included_classes", "missing", f"the included class {name} is missing"))

    excluded = allowlist.get("excluded_classes")
    excluded_names: List[Any] = []
    if not isinstance(excluded, list) or not excluded:
        found.append(Problem("excluded_classes", "missing", "the allowlist needs its excluded classes"))
        excluded = []
    for i, row in enumerate(excluded):
        found += _excluded_row_problems(row, i)
        if isinstance(row, dict) and isinstance(row.get("class"), str):
            name = row["class"]
            if name in excluded_names:
                found.append(Problem(f"excluded_classes[{i}]", "duplicate", f"{name} is listed twice"))
            excluded_names.append(name)
    for name in REQUIRED_EXCLUDED:
        if name not in excluded_names:
            found.append(Problem("excluded_classes", "missing", f"the excluded class {name} is missing"))
    if "ad_campaign" not in excluded_names:
        found.append(Problem("excluded_classes", "paid_ad", "ad campaigns are excluded even when Convert & Flow offers them"))
    for name in included_names:
        if name in excluded_names:
            found.append(Problem("excluded_classes", "overlap", f"{name} is both included and excluded"))

    workflows = allowlist.get("workflows")
    seen_ids: List[Any] = []
    if not isinstance(workflows, list) or not workflows:
        found.append(Problem("workflows", "missing_workflow", "the allowlist includes workflow definitions W01 to W08"))
        workflows = []
    for i, row in enumerate(workflows):
        found += _workflow_row_problems(row, i)
        if isinstance(row, dict):
            wid = row.get("workflow_id")
            if isinstance(wid, str):
                if wid in seen_ids:
                    found.append(Problem(f"workflows[{i}]", "duplicate_workflow", f"{wid} is listed twice"))
                seen_ids.append(wid)
                if wid not in WORKFLOW_FOLDERS:
                    found.append(Problem(f"workflows[{i}]", "unknown_workflow", f"{wid!r} is not W01 to W08"))
        _, file_problems = _workflow_file(row, i, workflows_dir)
        found += file_problems
    for wid in WORKFLOW_IDS:
        if wid not in seen_ids:
            found.append(Problem("workflows", "missing_workflow", f"the workflow definition {wid} is missing"))

    for field in ("bind_in_destination", "capture_rules"):
        rows = allowlist.get(field)
        if not isinstance(rows, list) or not rows or not all(_plain_line(row) for row in rows):
            found.append(Problem(field, "bad_form", f"{field} lists one plain line per row"))

    found += _content_problems(allowlist, "", forbidden_values=forbidden_values)
    return found


def require_valid_allowlist(allowlist: Any, *, workflows_dir: Optional[Any] = None,
                            forbidden_values: Sequence[str] = ()) -> Dict[str, Any]:
    problems = validate_allowlist(allowlist, workflows_dir=workflows_dir, forbidden_values=forbidden_values)
    if problems:
        raise SnapshotRefusal("the snapshot allowlist is not valid: " + "; ".join(str(p) for p in problems[:5]),
                              problems=problems)
    return allowlist


def load_workflow(workflow_id: str, *, workflows_dir: Optional[Any] = None) -> Dict[str, Any]:
    """One checked W01 to W08 definition from the skill's workflows folder."""
    if workflow_id not in WORKFLOW_FOLDERS:
        raise ValueError(f"there is no snapshot workflow {workflow_id!r}")
    path = workflow_root(workflows_dir) / WORKFLOW_FOLDERS[workflow_id] / "workflow.json"
    if not path.is_file():
        raise SnapshotRefusal(f"{workflow_source(workflow_id)} is missing",
                              problems=[Problem("workflow", "missing_workflow", f"{workflow_source(workflow_id)} is missing")])
    definition = json.loads(path.read_text(encoding="utf-8"))
    problems = _workflow_file({"workflow_id": workflow_id, "folder": WORKFLOW_FOLDERS[workflow_id]}, 0, workflows_dir)[1]
    if problems:
        raise SnapshotRefusal(f"{workflow_id}: " + "; ".join(str(p) for p in problems[:5]), problems=problems)
    return definition

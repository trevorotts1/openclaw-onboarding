#!/usr/bin/env python3
# =============================================================================
# 58-PODCAST-PRODUCTION-ENGINE :: CLIENT ROLLOUT RECORD (F58)
# -----------------------------------------------------------------------------
# Writes rollout-record.json beside the job database: one place that says what
# this client box is running and when it last updated.
#
# The record holds:
#   client_label            the client or owner name saved on the box
#                           (onboarding-identity.json ownerName, else the box
#                           env FLEET_STANDING_CLIENT_LABEL)
#   business_name           the company name saved on the box
#                           (onboarding-identity.json companyName)
#   snapshot_version        the podcast snapshot registry current version
#                           (config/podcast-snapshot-registry.json)
#   snapshot_id             the current snapshot id (may be empty)
#   survey_version          the intake questionnaires manifest version
#                           (config/questionnaires/index.json)
#   workflows               each podcast engine workflow (a name carrying
#                           "podcast" plus the known podcast workflow names,
#                           never the retired 2026 07 workflow), with status
#                           Published or Draft
#   show_channel            the show's channel: channel_id and show_name from
#                           the newest job destination.json, else the channel
#                           setting (PODBEAN_PODCAST_ID)
#   last_successful_update  the box update stamp (.last-update-check, UTC)
#   recorded_at             time this record was written (UTC)
#   errors                  list of read problems (empty on a clean run)
#
# CONVERT AND FLOW IS READ ONLY HERE: the only calls are GET workflow list
# reads through the same internal rail verify-podcast-ghl-workflows.py uses.
# Nothing is created, changed or sent there. Refuses to run as root.
#
# Stdlib only. Python 3.9+ compatible (stock Mac python3).
# =============================================================================
"""Client rollout record for the Podcast Production Engine (SPEC F58)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 3

OUT_FILENAME = "rollout-record.json"

_HERE = Path(__file__).resolve()
_SCRIPTS_DIR = _HERE.parent
_ENGINE_ROOT = _SCRIPTS_DIR.parent

# Same resolution order as verify-podcast-ghl-workflows.py's --token-env.
REFRESH_TOKEN_KEYS = (
    "PODCAST_ENGINE_GHL_FIREBASE_REFRESH_TOKEN",
    "GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN",
)

# Same alias order as ghl_credential_gate.py LOCATION_ALIASES (first hit wins).
LOCATION_ALIASES = (
    "PODCAST_CLIENT_LOCATION_ID",
    "PODCAST_ENGINE_GHL_LOCATION_ID",
    "GHL_LOCATION_ID",
    "GOHIGHLEVEL_LOCATION_ID",
    "LOCATION_ID",
    "CONVERTANDFLOW_LOCATION_ID",
    "CONVERTFLOW_LOCATION_ID",
)

# The default show channel variable (podcast_channel.DEFAULT_CHANNEL_ENV).
CHANNEL_SETTING_KEY = "PODBEAN_PODCAST_ID"

# Same env-file order as ghl_credential_gate.py ENV_FILE_PATHS, without the
# retired ~/clawd legacy store (AF3 local-candidate-loop guard).
ENV_FILE_PATHS = (
    os.path.expanduser("~/.openclaw/secrets/.env"),
    os.path.expanduser("~/.openclaw/secrets.env"),
    "/data/.openclaw/secrets/.env",
    os.path.expanduser("~/.openclaw/.env"),
    "/data/.openclaw/.env",
    os.path.expanduser("~/.env"),
    os.path.expanduser("~/.clawdbot/.env"),
)

OPENCLAW_JSON_PATHS = (
    os.path.expanduser("~/.openclaw/openclaw.json"),
    "/data/.openclaw/openclaw.json",
)


def _is_root():
    try:
        return hasattr(os, "geteuid") and os.geteuid() == 0
    except Exception:
        return False


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _config_root():
    for env in ("OPENCLAW_ROOT", "OC_CONFIG"):
        value = os.environ.get(env, "").strip()
        if value:
            return os.path.expanduser(value)
    if os.path.isdir("/data/.openclaw"):
        return "/data/.openclaw"
    return os.path.expanduser("~/.openclaw")


def _parse_env_file(path):
    values = {}
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                if "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key, value = key.strip(), value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                values.setdefault(key, value)
    except OSError:
        pass
    return values


def _openclaw_json_maps(path):
    """Return env.vars and root env maps from openclaw.json; values stay in memory."""
    env_vars, root_env = {}, {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return env_vars, root_env
    env = data.get("env") if isinstance(data, dict) else None
    if isinstance(env, dict):
        vars_map = env.get("vars")
        if isinstance(vars_map, dict):
            for key, value in vars_map.items():
                if isinstance(value, str):
                    env_vars[key] = value
        for key, value in env.items():
            if key != "vars" and isinstance(value, str):
                root_env[key] = value
    return env_vars, root_env


def _box_env(keys):
    """Resolve the first key found, alias-major across the box env stores:
    live process env, then env files, then openclaw.json. Names only, never printed."""
    stores = [dict(os.environ)]
    for path in ENV_FILE_PATHS:
        if os.path.isfile(path):
            parsed = _parse_env_file(path)
            if parsed:
                stores.append(parsed)
    for path in OPENCLAW_JSON_PATHS:
        if os.path.isfile(path):
            env_vars, root_env = _openclaw_json_maps(path)
            if env_vars:
                stores.append(env_vars)
            if root_env:
                stores.append(root_env)
    for key in keys:
        for store in stores:
            value = store.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _load_sibling(filename, module_name):
    path = _SCRIPTS_DIR / filename
    spec = importlib.util.spec_from_file_location(module_name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read_identity():
    """Return (client label, business name) saved on the box at onboarding."""
    path = os.path.join(_config_root(), "onboarding-identity.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    owner = data.get("ownerName")
    company = data.get("companyName")
    client_label = owner.strip() if isinstance(owner, str) else ""
    business_name = company.strip() if isinstance(company, str) else ""
    return client_label, business_name


def _snapshot_version():
    """(version, snapshot_id) from the snapshot registry, read the way
    confirm-podcast-snapshot.py reads it."""
    try:
        module = _load_sibling("confirm-podcast-snapshot.py", "confirm_podcast_snapshot")
        data = module.load_registry()
    except Exception:  # noqa: BLE001 - a missing registry is recorded as empty
        return "", ""
    current = str(data.get("current") or "").strip()
    row = data.get("snapshots", {}).get(current, {})
    snapshot_id = row.get("snapshot_id") if isinstance(row, dict) else None
    return current, str(snapshot_id or "").strip()


def _survey_version():
    path = _ENGINE_ROOT / "config" / "questionnaires" / "index.json"
    try:
        with open(str(path), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return ""
    version = data.get("version") if isinstance(data, dict) else None
    return str(version or "").strip()


def _display_status(raw):
    status = str(raw or "").strip().lower()
    if status == "published":
        return "Published"
    if status == "draft":
        return "Draft"
    return str(raw or "").strip() or "Unknown"


# Podcast workflows whose names do not carry the word "podcast", matched by
# lowercase name prefix so trailing copy variants still match.
PODCAST_WORKFLOW_PREFIXES = (
    "01a - update facebook audience",
    "07-guest interview invite",
    "09-roundtable invite",
    "10-roundtable reminder",
    "11-roundtable all done",
)
# The 2026 legacy 07 workflow stays out of the rollout record.
LEGACY_WORKFLOW_PREFIXES = (
    "07-2nd podcast interview",
)


def _is_podcast_workflow(name):
    """True for a podcast engine workflow: a name carrying "podcast" or one of
    the known podcast workflow names, never the retired 2026 07 workflow."""
    lower = str(name or "").strip().lower()
    if not lower:
        return False
    if lower.startswith(LEGACY_WORKFLOW_PREFIXES):
        return False
    return "podcast" in lower or lower.startswith(PODCAST_WORKFLOW_PREFIXES)


def _read_podcast_workflows(location):
    """GET only: list Convert and Flow workflows for the client location and keep
    the podcast ones. Uses the verify-podcast-ghl-workflows.py rail."""
    module = _load_sibling("verify-podcast-ghl-workflows.py", "verify_podcast_ghl_workflows")
    refresh = _box_env(REFRESH_TOKEN_KEYS)
    if not refresh:
        raise RuntimeError("no Firebase refresh token in the box env")
    token = module._mint(refresh)
    if not token:
        raise RuntimeError("minted empty id_token")
    code, rows = module._list_workflows(token, location)
    if code != 200:
        raise RuntimeError("workflow list http=%s" % code)
    workflows = []
    for row in rows:
        name = str(row.get("name") or "").strip()
        if not _is_podcast_workflow(name):
            continue
        workflows.append({"name": name, "status": _display_status(row.get("status"))})
    workflows.sort(key=lambda item: (item["name"].lower(), item["status"]))
    return workflows


def _default_state_dir():
    env = os.environ.get("PODCAST_ENGINE_STATE_DIR")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.expanduser("~/.openclaw/podcast-engine/state")


def _newest_destination(state_dir):
    """The newest destination.json written by publish_destination.py (F41)."""
    jobs_dir = os.path.join(state_dir, "jobs")
    try:
        names = os.listdir(jobs_dir)
    except OSError:
        return None
    best, best_key = None, None
    for name in names:
        path = os.path.join(jobs_dir, name, "destination.json")
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            mtime = 0.0
        key = (str(data.get("checked_at") or ""), mtime)
        if best_key is None or key > best_key:
            best, best_key = data, key
    return best


def _show_channel(state_dir):
    """Channel from the newest job destination.json, else the channel setting."""
    destination = _newest_destination(state_dir)
    if destination:
        channel_id = str(destination.get("channel_id") or "").strip()
        if channel_id:
            return {
                "channel_id": channel_id,
                "show_name": str(destination.get("show_name") or "").strip(),
                "source": "destination.json",
            }
    channel_id = _box_env((CHANNEL_SETTING_KEY,))
    if channel_id:
        return {"channel_id": channel_id, "show_name": "", "source": "channel_setting"}
    return {"channel_id": "", "show_name": "", "source": ""}


def _skills_dirs():
    dirs = []
    env = os.environ.get("OC_SKILLS_DIR")
    if env:
        dirs.append(os.path.expanduser(env))
    dirs.append(os.path.join(_config_root(), "skills"))
    dirs.append("/data/.openclaw/skills")
    dirs.append(os.path.expanduser("~/.openclaw/skills"))
    seen, out = set(), []
    for path in dirs:
        if path not in seen:
            seen.add(path)
            out.append(path)
    return out


def _last_successful_update():
    """The update-skills.sh end-of-run stamp beside the installed skills."""
    # shortcut: reads the .last-update-check stamp update-skills.sh writes after
    # a passing update; extend when a dedicated rollout update stamp exists.
    for directory in _skills_dirs():
        path = os.path.join(directory, ".last-update-check")
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                text = fh.read().strip()
        except OSError:
            continue
        if text:
            return text.splitlines()[0].strip()
    return ""


def build_record(args):
    errors = []
    client_label, business_name = _read_identity()
    if not client_label:
        client_label = _box_env(("FLEET_STANDING_CLIENT_LABEL",))
    snapshot_version, snapshot_id = _snapshot_version()
    survey_version = _survey_version()

    location = (args.location or _box_env(LOCATION_ALIASES)).strip()
    workflows = []
    if location:
        try:
            workflows = _read_podcast_workflows(location)
        except Exception as exc:  # noqa: BLE001 - recorded, record still written
            errors.append("workflow read failed: %s" % exc)
    else:
        errors.append("no Convert and Flow location id in the box env")

    state_dir = (
        os.path.abspath(os.path.expanduser(args.state_dir))
        if args.state_dir
        else _default_state_dir()
    )
    record = {
        "client_label": client_label,
        "business_name": business_name,
        "snapshot_version": snapshot_version,
        "snapshot_id": snapshot_id,
        "survey_version": survey_version,
        "workflows": workflows,
        "show_channel": _show_channel(state_dir),
        "last_successful_update": _last_successful_update(),
        "recorded_at": _now_iso(),
        "errors": errors,
    }
    return record


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="rollout_record.py",
        description=(
            "Write rollout-record.json beside the job database: what this "
            "client box is running and when it last updated. Reads Convert "
            "and Flow only and changes nothing there. Refuses to run as root."
        ),
    )
    parser.add_argument(
        "--db-path",
        default=None,
        help="override PODCAST_DB_PATH (default: $PODCAST_DB_PATH or "
             "~/.openclaw/podcast-engine/podcast-engine.db)",
    )
    parser.add_argument(
        "--location",
        default=None,
        help="override the Convert and Flow client location id "
             "(default: the box location alias, read only)",
    )
    parser.add_argument(
        "--state-dir",
        default=None,
        help="override PODCAST_ENGINE_STATE_DIR for destination.json lookup "
             "(default: $PODCAST_ENGINE_STATE_DIR or "
             "~/.openclaw/podcast-engine/state)",
    )
    return parser


def main(argv=None):
    if _is_root():
        sys.stderr.write(
            "rollout_record: refusing to run as root (euid 0). Run as the node "
            "user so the gateway user owns podcast state.\n"
        )
        return EXIT_USAGE
    args = _build_parser().parse_args(argv)
    if str(_SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS_DIR))
    try:
        import podcast_state
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(
            "rollout_record: podcast_state.py could not be imported (%s)\n" % exc
        )
        return EXIT_ERROR

    db_path = podcast_state.resolve_db_path(args.db_path)
    out_path = os.path.join(
        os.path.dirname(os.path.abspath(db_path)), OUT_FILENAME
    )
    record = build_record(args)
    text = json.dumps(record, indent=2, ensure_ascii=False)
    try:
        podcast_state._atomic_write(out_path, text + "\n")
    except OSError as exc:
        sys.stderr.write(
            "rollout_record: could not write %s (%s)\n" % (out_path, exc)
        )
        return EXIT_ERROR
    sys.stdout.write(text + "\n")
    return EXIT_OK if not record["errors"] else EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())

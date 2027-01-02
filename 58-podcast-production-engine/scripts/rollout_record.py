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
#   engine_version          the Podcast Production Engine version
#                           (skill-version.txt beside this script)
#   onboarding_version      the box skills release stamp (.onboarding-version)
#   cc_version              the installed Command Center version (version file
#                           in the Command Center checkout, else package.json)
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
#   show_channels           per-show channels: one entry per show seen in any
#                           job destination.json plus every box channel setting
#                           (PODBEAN_PODCAST_ID and PODBEAN_PODCAST_ID_<SHOW>),
#                           each with show_name, channel_id, env_key, source and
#                           missing (true when the show has no channel binding)
#   cc_update               last update run's Command Center outcome from
#                           .onboarding-last-run.json: state (the command-center
#                           step word), exit_code and finished_at; empty fields
#                           when no run record exists
#   last_successful_update  the skills content update stamp (.last-update-check,
#                           UTC); the Command Center outcome is in cc_update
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


def _env_stores():
    """The box env stores in precedence order: live process env, then env files,
    then openclaw.json."""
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
    return stores


def _box_env(keys):
    """Resolve the first key found, alias-major across the box env stores:
    live process env, then env files, then openclaw.json. Names only, never printed."""
    stores = _env_stores()
    for key in keys:
        for store in stores:
            value = store.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _channel_settings():
    """All show channel settings on the box: PODBEAN_PODCAST_ID and every
    PODBEAN_PODCAST_ID_<SHOW_SLUG>, first store wins per key. Values are channel
    ids (never secrets); key names are env labels."""
    found = {}
    for store in _env_stores():
        for key, value in store.items():
            if key != CHANNEL_SETTING_KEY and not key.startswith(CHANNEL_SETTING_KEY + "_"):
                continue
            if isinstance(value, str) and value.strip():
                found.setdefault(key, value.strip())
    return found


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


def _engine_version():
    """Version of the installed Podcast Production Engine (skill-version.txt)."""
    try:
        with open(str(_ENGINE_ROOT / "skill-version.txt"), "r", encoding="utf-8") as fh:
            text = fh.read().strip()
    except OSError:
        return ""
    return text.splitlines()[0].strip() if text else ""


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


def _all_destinations(state_dir):
    """Every jobs/<id>/destination.json written by publish_destination.py,
    newest first (checked_at then mtime)."""
    jobs_dir = os.path.join(state_dir, "jobs")
    try:
        names = os.listdir(jobs_dir)
    except OSError:
        return []
    found = []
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
        found.append(((str(data.get("checked_at") or ""), mtime), data))
    found.sort(key=lambda item: item[0], reverse=True)
    return [data for _key, data in found]


def _newest_destination(state_dir):
    """The newest destination.json written by publish_destination.py (F41)."""
    destinations = _all_destinations(state_dir)
    return destinations[0] if destinations else None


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


def _show_channels(state_dir):
    """Per-show channels from every destination.json plus every channel setting
    on the box. A show with no channel in its destination and no matching
    setting is marked missing."""
    settings = _channel_settings()
    try:
        show_slug = _load_sibling("podcast_channel.py", "podcast_channel").show_slug
    except Exception:  # noqa: BLE001 - slug matching is best effort
        show_slug = None
    entries = {}
    for data in _all_destinations(state_dir):
        name = str(data.get("show_name") or "").strip()
        if not name:
            continue
        channel_id = str(data.get("channel_id") or "").strip()
        entry = entries.get(name)
        if entry is None:
            entries[name] = {
                "show_name": name,
                "channel_id": channel_id,
                "env_key": "",
                "source": "destination.json" if channel_id else "",
                "missing": not channel_id,
            }
        elif channel_id and not entry["channel_id"]:
            entry["channel_id"] = channel_id
            entry["source"] = "destination.json"
            entry["missing"] = False
    used = set()
    if show_slug is not None:
        for name, entry in entries.items():
            key = CHANNEL_SETTING_KEY + "_" + show_slug(name)
            if key not in settings:
                continue
            used.add(key)
            entry["env_key"] = key
            if not entry["channel_id"]:
                entry["channel_id"] = settings[key]
                entry["source"] = "channel_setting"
                entry["missing"] = False
    for entry in entries.values():
        if entry["env_key"] or not entry["channel_id"]:
            continue
        for key in sorted(settings):
            if key not in used and settings[key] == entry["channel_id"]:
                entry["env_key"] = key
                used.add(key)
                break
    for key in sorted(settings):
        if key in used:
            continue
        entries["setting:" + key] = {
            "show_name": "",
            "channel_id": settings[key],
            "env_key": key,
            "source": "channel_setting",
            "missing": False,
        }
    return sorted(entries.values(),
                  key=lambda item: (item["show_name"].lower(), item["env_key"]))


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


CC_APP_DIR_ENV_KEYS = ("CC_APP_DIR", "BLACKCEO_COMMAND_CENTER_ROOT")
CC_APP_DIR_PATHS = (
    "~/projects/command-center",
    "/data/projects/command-center",
    "~/projects/blackceo-command-center",
    "/data/projects/blackceo-command-center",
    "~/projects/mission-control",
    "~/blackceo-command-center",
)


def _read_json_dict(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _stamp_file_first_line(filename):
    for directory in _skills_dirs():
        path = os.path.join(directory, filename)
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                text = fh.read().strip()
        except OSError:
            continue
        if text:
            return text.splitlines()[0].strip()
    return ""


def _onboarding_version():
    """The box skills release stamp (.onboarding-version), when present."""
    return _stamp_file_first_line(".onboarding-version")


def _cc_app_dirs():
    """Candidate Command Center checkout dirs: the updater marker dir first,
    then the standard box install paths."""
    seen, dirs = set(), []

    def add(path):
        path = os.path.expanduser(str(path or "").strip())
        if path and path not in seen:
            seen.add(path)
            dirs.append(path)

    for directory in _skills_dirs():
        marker = os.path.join(directory, ".command-center-state")
        try:
            with open(marker, "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if line.startswith("dir="):
                        add(line.split("=", 1)[1])
                        break
        except OSError:
            pass
    for key in CC_APP_DIR_ENV_KEYS:
        add(os.environ.get(key, ""))
    for path in CC_APP_DIR_PATHS:
        add(path)
    add(os.path.join(_config_root(), "command-center"))
    add("/opt/mission-control")
    add("/app")
    return dirs


def _is_cc_checkout(directory):
    pkg = _read_json_dict(os.path.join(directory, "package.json"))
    if pkg.get("name") == "mission-control":
        return True
    try:
        with open(os.path.join(directory, ".git", "config"), "r",
                  encoding="utf-8", errors="ignore") as fh:
            return "command-center" in fh.read().lower()
    except OSError:
        return False


def _cc_version_at(directory):
    if not os.path.isdir(directory) or not _is_cc_checkout(directory):
        return ""
    try:
        with open(os.path.join(directory, "version"), "r", encoding="utf-8") as fh:
            text = fh.read().strip()
    except OSError:
        text = ""
    if text:
        return text.splitlines()[0].strip()
    version = str(
        _read_json_dict(os.path.join(directory, "package.json")).get("version") or ""
    ).strip()
    if version and not version.lower().startswith("v"):
        version = "v" + version
    return version


def _cc_version():
    """Installed Command Center version from the checkout on the box."""
    for directory in _cc_app_dirs():
        version = _cc_version_at(directory)
        if version:
            return version
    return ""


def _cc_update():
    """Last update run's Command Center outcome from .onboarding-last-run.json."""
    record = {}
    for directory in _skills_dirs():
        record = _read_json_dict(os.path.join(directory, ".onboarding-last-run.json"))
        if record:
            break
    steps = record.get("steps") if isinstance(record.get("steps"), dict) else {}
    state = steps.get("command-center") if isinstance(steps, dict) else ""
    exit_code = record.get("exit_code")
    if isinstance(exit_code, bool) or not isinstance(exit_code, int):
        exit_code = None
    return {
        "state": str(state or "").strip(),
        "exit_code": exit_code,
        "finished_at": str(record.get("finished_at") or "").strip(),
    }


def _last_successful_update():
    """The update-skills.sh end-of-run stamp beside the installed skills."""
    # shortcut: reads the .last-update-check stamp update-skills.sh writes after
    # a passing update; extend when a dedicated rollout update stamp exists.
    return _stamp_file_first_line(".last-update-check")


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
        "engine_version": _engine_version(),
        "onboarding_version": _onboarding_version(),
        "cc_version": _cc_version(),
        "snapshot_version": snapshot_version,
        "snapshot_id": snapshot_id,
        "survey_version": survey_version,
        "workflows": workflows,
        "show_channel": _show_channel(state_dir),
        "show_channels": _show_channels(state_dir),
        "cc_update": _cc_update(),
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

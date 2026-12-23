"""Reads the capability report stands on, and the defaults used when a caller names none.

Every read here goes through the host (its settings, its Command Center request, its
child runner) or through the repository's own prerequisite files. No credential value
is ever returned: only whether a name resolves.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import urllib.parse
from functools import lru_cache
from pathlib import Path

from ufa.adapters.skill06.bridge import Skill6Bridge
from ufa.core.contracts import tables

NO_BROWSER_STEP = ("Skill 6 found no browser it can drive on this machine. Run its capability probe here and "
                   "set up the browser it asks for.")


class RouteMissing(LookupError):
    """Command Center answered "not found": an older Command Center, without the funnel-runs routes."""


def operations_around(host):
    """What Skill 6's own capability probe, run through the host, says of the actions Skill 6 carries out.
    The probe measures its browser routes only: a route is never a proof, and every other action is left out
    (unknown). No Skill 6 on the machine, or a probe that fails or runs out of time, is {}."""
    def read(client_id, location_id, binding):
        try:
            report = Skill6Bridge(host)._call(client_id, None, "probe", {}, timeout=180)
            routes = report["operationCapabilities"]["transports"]["browser"]["routes"]
        except Exception:  # noqa: BLE001 - an unanswered probe leaves every operation unknown
            return {}
        if not isinstance(routes, list):
            return {}
        answer = {"allowed": True, "next_step": None} if routes else {"allowed": False, "next_step": NO_BROWSER_STEP}
        return {name: dict(answer) for name, action in tables.actions().items() if action["module"] == "skill06"}
    return read


def domain_around(host):
    """Whether a domain is connected, and how that was read. A caller that reads the funnel
    record (Skill 29's reference, caf, or Skill 6's split refusal) supplies its own reader."""
    def read(client_id, location_id, binding):
        return {"connected": "unknown", "how_read": "No funnel record read is available for this location."}
    return read


def view_around(host):
    """Command Center's read route GET /api/funnel-runs/{id}; None when it cannot answer."""
    def read(client_id, run_id, *, after=None, location_id=None):
        if host is None or not run_id:
            return None
        path = "/api/funnel-runs/" + urllib.parse.quote(str(run_id), safe="")
        if after:
            path += "?after=" + urllib.parse.quote(str(after), safe="")
        try:
            status, body = host.cc_request("GET", path, None)
        except Exception:  # noqa: BLE001 - an absent or unreachable view is None
            return None
        if status in (404, 405, 501):
            raise RouteMissing("Command Center has no funnel-runs read route for this run")
        if 200 <= status < 300 and isinstance(body, dict):
            return body
        return None
    return read


@lru_cache(maxsize=4)
def _load_ghl_creds(root):
    path = Path(root) / "shared-utils" / "ghl_creds.py"
    if not path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("ufa_shared_ghl_creds", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:  # noqa: BLE001
        return None


def credential_present(name, host=None, root=None):
    """Whether the named credential resolves: the process's own settings first, then the
    shared resolver (asked by NAME). A boolean only; no value is returned."""
    settings = host.settings_for_resolver() if host is not None and hasattr(host, "settings_for_resolver") else dict(os.environ)
    if (settings.get(name) or "").strip():
        return True
    creds = _load_ghl_creds(str(root or Path(__file__).resolve().parents[4]))
    if creds is None:
        return False
    upper = name.upper()
    try:
        if upper in {n.upper() for n in creds.LOCATION_NAMES}:
            return bool(creds.resolve_tenant_id(environ=settings)[0])
        if upper in {n.upper() for n in creds.PIT_NAMES}:
            return creds.resolve_credential(creds.Kind.location_pit, environ=settings) is not None
        if upper in {n.upper() for n in creds.FIREBASE_REFRESH_NAMES}:
            return creds.resolve_credential(creds.Kind.firebase, environ=settings) is not None
    except Exception:  # noqa: BLE001 - an unreadable credential is missing, never a crash
        return False
    return False


def missing_prerequisites(host, *, root=None, credential_present_fn=None):
    """Every required prerequisite of the skills this report reads, in plain words.
    `credential_present_fn(name)` is asked only whether a name resolves."""
    root = Path(root or Path(__file__).resolve().parents[4])
    asked = credential_present_fn or (lambda name: credential_present(name, host=host, root=root))
    files = (root / "86-ultimate-funnel-ai" / "PREREQS.json",
             root / "44-convert-and-flow-operator" / "PREREQS.json",
             root / "06-ghl-install-pages" / "PREREQS.json")
    found, seen = [], set()
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for row in data.get("prerequisites", []) if isinstance(data, dict) else []:
            if not isinstance(row, dict) or row.get("severity") != "required":
                continue
            check = row.get("check") if isinstance(row.get("check"), dict) else {}
            label = str(row.get("label") or row.get("id") or "a prerequisite").strip()
            check_ok, line = True, None
            if "envVar" in check:
                name = str(check["envVar"])
                check_ok = bool(asked(name))
                line = f"Missing prerequisite: {label} ({name} is not set)."
            elif "skill" in check:
                folder = str(check["skill"])
                number = folder.split("-", 1)[0]
                check_ok = bool(host is not None and host.skill_folder(number))
                line = f"Missing prerequisite: {label}."
            elif "binary" in check:
                binary = str(check["binary"])
                check_ok = shutil.which(binary) is not None
                line = f"Missing prerequisite: {label} ({binary} is not installed)."
            if not check_ok and line and line not in seen:
                seen.add(line)
                found.append(line)
    return found


def prerequisites_around(host):
    return lambda client_id, location_id, binding: missing_prerequisites(host)

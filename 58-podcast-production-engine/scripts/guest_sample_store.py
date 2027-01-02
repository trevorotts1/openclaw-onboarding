#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: GUEST SAMPLE CLOUD STORAGE (F53)
# -----------------------------------------------------------------------------
# Guest recordings do not sit on the client's OpenClaw disk between jobs. One
# checked copy lives in the client's own private cloud folder (Google Drive,
# the SPEC suggestion, through the Skill 14 Google Workspace path), and the
# engine keeps only the file reference and the permission record.
#
# Modes:
#   put --invitation-id <id>   take the clip from guest-voice-tmp/<id>/ beside
#                              the job database, run voice_sound_check.py on
#                              it, upload it to the client's private folder,
#                              read it back and compare size and sha256; only
#                              then save the sample as stored, set the speaker
#                              ready and delete the temp folder
#   fetch --sample-id <id>     write the clip's bytes to stdout, in memory
#   delete --sample-id <id>    delete that one file for good (never Trash),
#                              confirm the file reference no longer opens,
#                              and save the result and the time
#   sweep-temp                 empty leftover temp upload folders
#   status                     write storage-status.json beside the job database
#
# Cloud path (14-google-workspace-integration): Skill 14's service account plus
# Domain-Wide Delegation speaks the Drive REST API directly. The gws binary is
# never invoked: a bare gws call in a headless shell cannot unlock its keyring
# and its failure mode wipes the credential store. Credential names are Skill
# 14's own: the key file from GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE or
# GOOGLE_APPLICATION_CREDENTIALS (default ~/clawd/secrets/gcp-service-account.json)
# and the impersonated Workspace user from GCP_IMPERSONATE_USER or GWS_ACCOUNT.
#
# The folder and the account are settings, never typed here. Gate G13 names the
# client's private Drive folder for guest recordings and the account the box
# uses to reach it. The script reads them from the process environment, then
# from the box openclaw.json env.vars: PODCAST_GUEST_SAMPLE_FOLDER_ID for the
# folder and PODCAST_GUEST_SAMPLE_ACCOUNT (or the Skill 14 account names above)
# for the account. When either is not set it refuses clearly and touches no
# file. The folder is private: no permission is ever created on an uploaded
# file, no sharing link is ever requested or printed, and a folder carrying an
# anyone permission or any permission whose role is not owner is refused
# before any upload. Desktop syncing of the cloud
# folder stays off; this script speaks the REST API only. Audio never goes into
# Convert and Flow, the media library or any automation log.
#
# If the cloud folder cannot be reached or is full: the guest's answers stay,
# the speaker stays at sample_state uploaded, a case is opened through
# journey.py, and the outcome carries upload_failed true so job_events.py saves
# the upload_failed state the guest page shows with Retry upload. The 200 MB limit on the
# temp folder (voice-rules.json local_upload_temp_max_bytes) stops an outage
# from growing into an endless local archive. A returning guest's sample is
# one file: a new episode links to the same sample row and no second copy is
# uploaded.
#
# Numbers about time, limits and counts come from config/voice-rules.json (F22).
# Every state write goes through podcast_state.py, the sole state writer. A
# clip voice_sound_check.py (F25) refuses is relayed as-is so job_events.py
# finds its guest_message. Stdlib only. Refuses to run as root.
# =============================================================================
"""Guest sample cloud storage for the Podcast Production Engine (SPEC F53)."""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import uuid
from datetime import datetime, timezone

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_ROOT = 3
EXIT_CONFIG = 4
EXIT_REFUSED = 5

DEFAULT_DB_REL = os.path.join(".openclaw", "podcast-engine", "podcast-engine.db")

# Fixed names from the wave 4 table in the SPEC.
TEMP_DIR_NAME = "guest-voice-tmp"
STORAGE_STATUS_FILE = "storage-status.json"
STORE_NAME = "google_drive"

SAMPLE_STATE_STORED = "stored"
SAMPLE_STATE_DELETED = "deleted"
SPEAKER_SAMPLE_UPLOADED = "uploaded"
SPEAKER_SAMPLE_READY = "ready"
PERMISSION_ACTIVE = "active"

# Skill 14 Google Workspace credential contract (14-google-workspace-integration).
SA_KEY_ENVS = ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE")
SA_DEFAULT_PATH = "~/clawd/secrets/gcp-service-account.json"
ACCOUNT_ENVS = ("PODCAST_GUEST_SAMPLE_ACCOUNT", "GCP_IMPERSONATE_USER", "GWS_ACCOUNT")
# The client's private Drive folder for guest recordings (gate G13). A setting, never typed here.
FOLDER_ENV = "PODCAST_GUEST_SAMPLE_FOLDER_ID"
BOX_CONFIG_PATHS = ("~/.openclaw/openclaw.json", "/data/.openclaw/openclaw.json")

DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"
GOOGLE_API_HOST = "www.googleapis.com"
OAUTH_HOST = "oauth2.googleapis.com"

_HTTP_TIMEOUT = 60
_HTTP_RETRIES = 3
_HTTP_BACKOFF = 1.5

# Local safety margin, not a timing-table rule: keeps a just-recorded clip while
# its event file is on its way to the events folder.
SWEEP_GRACE_MINUTES = 15

INVITATION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
SAFE_FILE_RE = re.compile(r"^[A-Za-z0-9._-]{1,200}$")

VOICE_RULES_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "voice-rules.json")

MIME_BY_SUFFIX = {
    ".webm": "audio/webm",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".mp4": "audio/mp4",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
}


class ConfigError(Exception):
    """A setting or config file is missing or wrong. Refuse clearly."""


class StateReadError(Exception):
    """The job database or podcast_state.py could not answer."""


class DriveError(Exception):
    """The cloud folder or the Drive API could not be reached or said no."""


class Refused(Exception):
    """A plain policy refusal with one clear reason."""


class UsageError(Exception):
    """Bad command line."""


# ---------------------------------------------------------------------------
# paths, time and voice rules
# ---------------------------------------------------------------------------

def _script_dir():
    return os.path.dirname(os.path.abspath(__file__))


def _resolve_db_path(explicit=None):
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    env = os.environ.get("PODCAST_DB_PATH")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(os.path.expanduser("~"), DEFAULT_DB_REL)


def _db_dir(db_path):
    return os.path.dirname(os.path.abspath(db_path))


def _temp_root(db_path):
    return os.path.join(_db_dir(db_path), TEMP_DIR_NAME)


def _invitation_temp_dir(db_path, invitation_id):
    return os.path.join(_temp_root(db_path), invitation_id)


def _now_dt():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_ts(value):
    """Parse a UTC timestamp written either by podcast_state.py (space form) or
    by this engine's scripts (T form with Z)."""
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S.%f",
                "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _parse_upload_time(value):
    """Parse the true upload time the Command Center wrote in meta.json (ISO
    with Z and milliseconds) or a stored UTC timestamp. Aware UTC or None."""
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _load_voice_rules():
    """Read the numbers from config/voice-rules.json, the single source in SPEC
    section 3. Never a typed copy."""
    try:
        with open(VOICE_RULES_FILE, "r", encoding="utf-8") as fh:
            rules = json.load(fh)["podcast_engine"]["voice_rules"]
        return {
            "max_sample_bytes": int(rules["voice_sample_max_bytes"]),
            "max_temp_bytes": int(rules["local_upload_temp_max_bytes"]),
            "permission_max_episodes": int(rules["permission_max_episodes"]),
        }
    except FileNotFoundError:
        raise ConfigError("voice rules config is missing: %s" % VOICE_RULES_FILE)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ConfigError("voice rules config cannot be read: %s" % exc)


def _read_json_file(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _write_json_atomic(path, payload):
    tmp = "%s.tmp.%d" % (path, os.getpid())
    data = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# settings: folder and account are settings, never typed in this file
# ---------------------------------------------------------------------------

def _box_env_vars():
    """The box settings: env.vars of the FIRST existing openclaw.json. A
    missing or malformed file simply yields no settings."""
    for cand in BOX_CONFIG_PATHS:
        path = os.path.expanduser(cand)
        if not os.path.isfile(path):
            continue
        cfg = _read_json_file(path)
        if not isinstance(cfg, dict):
            return {}
        env = cfg.get("env")
        variables = env.get("vars") if isinstance(env, dict) else None
        return variables if isinstance(variables, dict) else {}
    return {}


def _setting(names):
    """(value, source name) for the first setting name that is set: process
    environment first, then the box openclaw.json env.vars. Never a printed value."""
    for name in names:
        value = os.environ.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip(), name
    box = _box_env_vars()
    for name in names:
        value = box.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip(), name
    return "", ""


def resolve_storage_settings():
    """Resolve the folder, the account and the key file without ever printing a
    value. Both the folder and the account must come from settings."""
    folder, folder_source = _setting((FOLDER_ENV,))
    account, account_source = _setting(ACCOUNT_ENVS)
    key_value, key_source = _setting(SA_KEY_ENVS)
    if key_value:
        key_path = os.path.expanduser(key_value)
    else:
        key_path = os.path.expanduser(SA_DEFAULT_PATH)
        key_source = "Skill 14 default path"
    return {
        "folder": folder,
        "folder_source": folder_source,
        "account": account,
        "account_source": account_source,
        "key_path": key_path,
        "key_source": key_source,
        "configured": bool(folder and account),
    }


def _load_service_account(key_path, key_source):
    if not os.path.isfile(key_path):
        raise ConfigError(
            "guest sample cloud storage is not configured: no readable service-account key "
            "file at the Skill 14 setting (%s); see 14-google-workspace-integration/INSTALL.md. "
            "Nothing was uploaded." % key_source)
    try:
        with open(key_path, "r", encoding="utf-8") as fh:
            sa = json.load(fh)
    except Exception as exc:  # noqa: BLE001 - surface the class, never the contents
        raise ConfigError("service-account key file is not valid JSON (%s, %s)"
                          % (key_source, type(exc).__name__))
    if not isinstance(sa, dict) or not sa.get("client_email") or not sa.get("private_key"):
        raise ConfigError("service-account key file is missing client_email or private_key (%s)"
                          % key_source)
    return sa


def require_storage_settings():
    """The folder and the account come from settings. Refuse clearly when either
    is not set or the key file cannot be read."""
    settings = resolve_storage_settings()
    missing = []
    if not settings["folder"]:
        missing.append(FOLDER_ENV)
    if not settings["account"]:
        missing.append(" or ".join(ACCOUNT_ENVS))
    if missing:
        raise ConfigError(
            "guest sample cloud storage is not configured: set %s. The client's private "
            "Google Drive folder and the Workspace account that reaches it come from gate "
            "G13 and settings (14-google-workspace-integration). Nothing was uploaded or "
            "deleted." % " and ".join(missing))
    settings["sa"] = _load_service_account(settings["key_path"], settings["key_source"])
    return settings


# ---------------------------------------------------------------------------
# Drive REST on the Skill 14 service account and Domain-Wide Delegation
# ---------------------------------------------------------------------------

def _b64u(raw):
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _rsa_sign_sha256(signing_input, private_key_pem):
    """RS256-sign the JWT input. Prefers the cryptography library, else openssl.
    The private key never lands in argv; the openssl fallback writes it to a
    0600 temp file that is unlinked immediately."""
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding
        key = serialization.load_pem_private_key(
            private_key_pem.encode("utf-8"), password=None)
        return key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    except ImportError:
        pass
    import tempfile
    tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".pem", delete=False)
    try:
        os.chmod(tmp.name, 0o600)
        tmp.write(private_key_pem)
        tmp.close()
        proc = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", tmp.name, "-binary"],
            input=signing_input, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if proc.returncode != 0:
            raise DriveError("RS256 signing failed: neither the cryptography library nor the "
                             "openssl CLI could sign the request")
        return proc.stdout
    except FileNotFoundError:
        raise DriveError("RS256 signing failed: neither the cryptography library nor the "
                         "openssl CLI is available")
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def _https(method, host, path, headers, body=None):
    """One HTTPS round trip with a bounded retry on genuinely transient states."""
    last = None
    for attempt in range(_HTTP_RETRIES):
        try:
            conn = http.client.HTTPSConnection(host, timeout=_HTTP_TIMEOUT)
            try:
                conn.request(method, path, body=body, headers=headers)
                resp = conn.getresponse()
                raw = resp.read()
                status = resp.status
            finally:
                conn.close()
        except (socket.gaierror, socket.timeout, ConnectionError, OSError) as exc:
            last = exc
            time.sleep(_HTTP_BACKOFF ** attempt)
            continue
        if status in (429, 500, 502, 503, 504) and attempt < _HTTP_RETRIES - 1:
            time.sleep(_HTTP_BACKOFF ** attempt)
            last = None
            continue
        return status, raw
    raise DriveError(
        "Google API host %s unreachable after %d attempts (%s)"
        % (host, _HTTP_RETRIES, type(last).__name__ if last else "transient"))


def _api_error_detail(raw):
    try:
        parsed = json.loads(raw)
    except Exception:
        return ""
    if not isinstance(parsed, dict):
        return ""
    err = parsed.get("error")
    if isinstance(err, dict):
        reasons = [str(d.get("reason", "")) for d in err.get("errors", [])
                   if isinstance(d, dict)]
        message = str(err.get("message", ""))
        joined = " ".join([r for r in reasons if r] + ([message] if message else []))
        return joined[:180]
    return str(err)[:180] if err else ""


class DriveClient:
    """Minimal Drive v3 REST client on the Skill 14 service account and the
    impersonated Workspace account. It never creates a permission and never
    asks for a sharing link."""

    def __init__(self, sa, account, folder_id):
        self._sa = sa
        self._account = account
        self._folder_id = folder_id
        self._token = None
        self._token_expiry = 0

    def _access_token(self):
        now = int(time.time())
        if self._token and self._token_expiry - 60 > now:
            return self._token
        header = _b64u(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")))
        payload = _b64u(json.dumps({
            "iss": self._sa["client_email"],
            "sub": self._account,
            "aud": "https://%s/token" % OAUTH_HOST,
            "iat": now,
            "exp": now + 3600,
            "scope": DRIVE_SCOPE,
        }, separators=(",", ":")))
        signing_input = ("%s.%s" % (header, payload)).encode("ascii")
        signature = _b64u(_rsa_sign_sha256(signing_input, self._sa["private_key"]))
        assertion = "%s.%s.%s" % (header, payload, signature)
        body = ("grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer"
                "&assertion=" + assertion).encode("ascii")
        status, raw = _https(
            "POST", OAUTH_HOST, "/token",
            {"Content-Type": "application/x-www-form-urlencoded"}, body)
        if status != 200:
            raise DriveError(
                "token endpoint returned HTTP %s; confirm Domain-Wide Delegation "
                "authorizes the full Drive scope" % status)
        try:
            token = json.loads(raw)["access_token"]
        except Exception:
            raise DriveError("token endpoint response carried no access_token")
        self._token = token
        self._token_expiry = now + 3600
        return token

    def _auth(self, extra=None):
        headers = {"Authorization": "Bearer %s" % self._access_token()}
        if extra:
            headers.update(extra)
        return headers

    def _drive(self, method, path, headers=None, body=None):
        return _https(method, GOOGLE_API_HOST, path, headers or self._auth(), body)

    def folder_meta(self):
        quoted = urllib.parse.quote(self._folder_id, safe="")
        path = ("/drive/v3/files/%s?supportsAllDrives=true"
                "&fields=id,name,mimeType,trashed" % quoted)
        status, raw = self._drive("GET", path)
        if status == 404:
            raise DriveError("the configured guest sample folder was not found in Google Drive")
        if status != 200:
            raise DriveError("Drive folder check returned HTTP %s. %s"
                             % (status, _api_error_detail(raw)))
        try:
            meta = json.loads(raw)
        except Exception:
            raise DriveError("Drive folder check response was not JSON")
        if not isinstance(meta, dict):
            raise DriveError("Drive folder check response carried no folder")
        if meta.get("trashed"):
            raise DriveError("the configured guest sample folder is in the trash")
        return meta

    def folder_permissions(self):
        quoted = urllib.parse.quote(self._folder_id, safe="")
        path = ("/drive/v3/files/%s/permissions?supportsAllDrives=true"
                "&fields=permissions(id,type,role)" % quoted)
        status, raw = self._drive("GET", path)
        if status != 200:
            raise DriveError("Drive folder permissions check returned HTTP %s. %s"
                             % (status, _api_error_detail(raw)))
        try:
            perms = json.loads(raw).get("permissions") or []
        except Exception:
            raise DriveError("Drive folder permissions response was not JSON")
        return [p for p in perms if isinstance(p, dict)]

    def ensure_folder_private(self):
        """The folder is private. Refuse before any upload when it carries a
        public link permission or any permission whose role is not owner."""
        for perm in self.folder_permissions():
            ptype = str(perm.get("type") or "").strip().lower()
            role = str(perm.get("role") or "").strip().lower()
            if ptype == "anyone":
                raise ConfigError(
                    "the configured guest sample folder is not private: it carries a public "
                    "(anyone) permission; remove that sharing link before guest recordings "
                    "are stored. Nothing was uploaded.")
            if role != "owner":
                raise ConfigError(
                    "the configured guest sample folder is not private: it carries a %s "
                    "permission (%s); remove every share except the owner before guest "
                    "recordings are stored. Nothing was uploaded."
                    % (role or "non-owner", ptype or "unknown"))

    def storage_quota(self):
        status, raw = self._drive("GET", "/drive/v3/about?fields=storageQuota")
        if status != 200:
            return {}
        try:
            quota = json.loads(raw).get("storageQuota") or {}
        except Exception:
            return {}
        out = {}
        for key in ("limit", "usage"):
            try:
                out[key] = int(quota[key])
            except (KeyError, TypeError, ValueError):
                out[key] = None
        return out

    def list_by_name(self, name):
        escaped = name.replace("\\", "\\\\").replace("'", "\\'")
        query = "name = '%s' and '%s' in parents and trashed = false" % (
            escaped, self._folder_id)
        params = {
            "q": query,
            "fields": "files(id,name,size)",
            "pageSize": "10",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        status, raw = self._drive("GET", "/drive/v3/files?" + urllib.parse.urlencode(params))
        if status != 200:
            raise DriveError("Drive file search returned HTTP %s. %s"
                             % (status, _api_error_detail(raw)))
        try:
            files = json.loads(raw).get("files") or []
        except Exception:
            raise DriveError("Drive file search response was not JSON")
        return [f for f in files if isinstance(f, dict) and f.get("id")]

    def download(self, file_id):
        quoted = urllib.parse.quote(str(file_id), safe="")
        path = "/drive/v3/files/%s?alt=media&supportsAllDrives=true" % quoted
        status, raw = self._drive("GET", path)
        if status == 404:
            raise DriveError("guest sample file is not in the cloud folder (HTTP 404)")
        if status != 200:
            raise DriveError("Drive download returned HTTP %s. %s"
                             % (status, _api_error_detail(raw)))
        return raw

    def upload(self, name, mime, data):
        boundary = "podcast-guest-sample-%s" % uuid.uuid4().hex
        metadata = {"name": name, "mimeType": mime, "parents": [self._folder_id]}
        pre = ("--%s\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n%s\r\n"
               "--%s\r\nContent-Type: %s\r\n\r\n"
               % (boundary, json.dumps(metadata), boundary, mime)).encode("utf-8")
        post = ("\r\n--%s--" % boundary).encode("utf-8")
        headers = self._auth(
            {"Content-Type": "multipart/related; boundary=%s" % boundary})
        path = ("/upload/drive/v3/files?uploadType=multipart&supportsAllDrives=true"
                "&fields=id,name,size")
        status, raw = _https("POST", GOOGLE_API_HOST, path, headers, pre + data + post)
        if status not in (200, 201):
            raise DriveError("Drive upload returned HTTP %s. %s"
                             % (status, _api_error_detail(raw)))
        try:
            parsed = json.loads(raw)
        except Exception:
            raise DriveError("Drive upload response was not JSON")
        if not isinstance(parsed, dict) or not parsed.get("id"):
            raise DriveError("Drive upload response carried no file id")
        return parsed

    def get_meta(self, file_id):
        quoted = urllib.parse.quote(str(file_id), safe="")
        path = ("/drive/v3/files/%s?supportsAllDrives=true"
                "&fields=id,name,size,trashed" % quoted)
        status, raw = self._drive("GET", path)
        if status == 404:
            return None
        if status != 200:
            raise DriveError("Drive file check returned HTTP %s. %s"
                             % (status, _api_error_detail(raw)))
        try:
            meta = json.loads(raw)
        except Exception:
            raise DriveError("Drive file check response was not JSON")
        return meta if isinstance(meta, dict) else None

    def delete_file(self, file_id):
        """Permanently delete one file. Drive's files.delete removes the file
        for good; this client never calls a Trash endpoint."""
        quoted = urllib.parse.quote(str(file_id), safe="")
        path = "/drive/v3/files/%s?supportsAllDrives=true" % quoted
        status, raw = _https("DELETE", GOOGLE_API_HOST, path, self._auth())
        if status in (200, 204):
            return True
        if status == 404:
            return False
        raise DriveError("Drive delete returned HTTP %s. %s"
                         % (status, _api_error_detail(raw)))

    def folder_usage(self):
        total_bytes = 0
        total_files = 0
        token = None
        while True:
            params = {
                "q": "'%s' in parents and trashed = false" % self._folder_id,
                "fields": "nextPageToken,files(id,size)",
                "pageSize": "1000",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if token:
                params["pageToken"] = token
            status, raw = self._drive("GET", "/drive/v3/files?" + urllib.parse.urlencode(params))
            if status != 200:
                raise DriveError("Drive folder scan returned HTTP %s. %s"
                                 % (status, _api_error_detail(raw)))
            try:
                data = json.loads(raw)
            except Exception:
                raise DriveError("Drive folder scan response was not JSON")
            for filedoc in data.get("files") or []:
                if not isinstance(filedoc, dict):
                    continue
                total_files += 1
                try:
                    total_bytes += int(filedoc.get("size") or 0)
                except (TypeError, ValueError):
                    pass
            token = data.get("nextPageToken")
            if not token:
                break
        return {"files": total_files, "bytes": total_bytes}


def _make_client(settings):
    return DriveClient(settings["sa"], settings["account"], settings["folder"])


# ---------------------------------------------------------------------------
# sibling scripts (podcast_state.py, journey.py) and read-only state reads
# ---------------------------------------------------------------------------

def _run_script(script_name, args, timeout=180):
    path = os.path.join(_script_dir(), script_name)
    if not os.path.isfile(path):
        return 127, None, "%s is missing" % script_name
    try:
        proc = subprocess.run([sys.executable or "python3", path] + list(args),
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, None, "%s timed out" % script_name
    except OSError as exc:
        return 126, None, "%s could not start: %s" % (script_name, exc)
    payload = None
    text = (proc.stdout or "").strip()
    if text:
        try:
            payload = json.loads(text.splitlines()[-1])
        except ValueError:
            payload = None
    detail = ""
    if proc.returncode != 0:
        lines = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()]
        detail = lines[-1] if lines else "exit %d" % proc.returncode
    return proc.returncode, payload, detail


def _state_call(args, db_path):
    return _run_script("podcast_state.py",
                       ["--db-path", db_path, "--json"] + list(args))


def _journey_call(args, db_path):
    return _run_script("journey.py", ["--db-path", db_path] + list(args))


def _query(db_path, sql, params=()):
    """Read-only query on the job database."""
    if not os.path.isfile(db_path):
        raise StateReadError("job database not found: %s" % db_path)
    uri = "file:%s?mode=ro" % urllib.parse.quote(os.path.abspath(db_path), safe="/:")
    conn = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    except sqlite3.Error as exc:
        raise StateReadError("state database unreadable: %s" % exc)
    finally:
        if conn is not None:
            conn.close()


def _job_row(db_path, job_id):
    rows = _query(db_path, "SELECT * FROM podcast_jobs WHERE job_id = ?", (job_id,))
    return rows[0] if rows else None


def _job_show_name(db_path, job, contact_id):
    """The job's show name from podcast_state.py's one lookup: stored payload,
    then job row, then this guest's own invitation."""
    if not os.path.isfile(db_path):
        raise StateReadError("job database not found: %s" % db_path)
    if _script_dir() not in sys.path:
        sys.path.insert(0, _script_dir())
    import podcast_state
    uri = "file:%s?mode=ro" % urllib.parse.quote(os.path.abspath(db_path), safe="/:")
    conn = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        return podcast_state._job_show_name(conn, job, contact_id)
    except sqlite3.Error as exc:
        raise StateReadError("state database unreadable: %s" % exc)
    finally:
        if conn is not None:
            conn.close()


def _guest_speaker(db_path, job_id, contact_id):
    rows = _query(
        db_path,
        "SELECT * FROM podcast_speakers WHERE job_id = ? AND contact_id = ? "
        "AND role = 'guest' ORDER BY speaker_index ASC, speaker_id ASC LIMIT 1",
        (job_id, contact_id))
    return rows[0] if rows else None


def _permission_row(db_path, client_id, show_name, contact_id):
    rows = _query(
        db_path,
        "SELECT * FROM podcast_voice_permissions "
        "WHERE client_id = ? AND show_name = ? AND contact_id = ? "
        "ORDER BY granted_at DESC, permission_id DESC LIMIT 1",
        (client_id, show_name, contact_id))
    return rows[0] if rows else None


def _sample_row(db_path, sample_id):
    rows = _query(db_path, "SELECT * FROM podcast_voice_samples WHERE sample_id = ?",
                  (sample_id,))
    return rows[0] if rows else None


def _live_stored_samples(db_path, permission_id, now):
    rows = _query(
        db_path,
        "SELECT * FROM podcast_voice_samples WHERE permission_id = ? AND state = ? "
        "ORDER BY uploaded_at DESC, sample_id DESC",
        (permission_id, SAMPLE_STATE_STORED))
    live = []
    for sample in rows:
        expires = _parse_ts(sample.get("expires_at"))
        due = _parse_ts(sample.get("delete_due_at"))
        if expires is not None and expires <= now:
            continue
        if due is not None and due <= now:
            continue
        live.append(sample)
    return live


def _latest_invitation(db_path, job_id, contact_id):
    rows = _query(
        db_path,
        "SELECT * FROM podcast_invitations WHERE job_id = ? AND contact_id = ? "
        "ORDER BY created_at DESC, invitation_id DESC LIMIT 1",
        (job_id, contact_id))
    return rows[0] if rows else None


# ---------------------------------------------------------------------------
# temp upload folder helpers (guest-voice-tmp/<invitation_id>/)
# ---------------------------------------------------------------------------

def _safe_invitation_id(value):
    return isinstance(value, str) and INVITATION_ID_RE.fullmatch(value) is not None


def _path_under(path, root):
    """Lexical containment check. No symlink following."""
    try:
        p = os.path.normpath(os.path.abspath(path))
        r = os.path.normpath(os.path.abspath(root))
        return os.path.commonpath([p, r]) == r
    except ValueError:
        return False


def _remove_contained(path, root):
    """Remove one file or folder strictly inside root. Never a loose path,
    never a root itself, never through a symlinked folder."""
    if not _path_under(path, root):
        return False
    if os.path.normpath(os.path.abspath(path)) == os.path.normpath(os.path.abspath(root)):
        return False
    try:
        if os.path.islink(path):
            os.unlink(path)
            return True
        if os.path.isdir(path):
            if not _path_under(os.path.realpath(path), os.path.realpath(root)):
                return False
            shutil.rmtree(path)
            return True
        os.unlink(path)
        return True
    except OSError:
        return False


def _remove_temp_invitation(db_path, invitation_id):
    root = _temp_root(db_path)
    path = os.path.join(root, invitation_id)
    return _remove_contained(path, root)


def _read_temp_meta(inv_dir):
    meta = _read_json_file(os.path.join(inv_dir, "meta.json"))
    return meta if isinstance(meta, dict) else None


def _find_clip(inv_dir, meta):
    """The uploaded clip inside one invitation temp folder, never a symlink escape."""
    candidates = []
    if meta:
        name = meta.get("file")
        if isinstance(name, str) and SAFE_FILE_RE.fullmatch(name) and name != "meta.json":
            candidates.append(name)
    try:
        entries = sorted(os.listdir(inv_dir))
    except OSError:
        entries = []
    for name in entries:
        if name == "meta.json":
            continue
        if SAFE_FILE_RE.fullmatch(name) and name not in candidates:
            candidates.append(name)
    for name in candidates:
        path = os.path.join(inv_dir, name)
        if os.path.isfile(path) and not os.path.islink(path) and _path_under(path, inv_dir):
            return path
    return None


def _dir_size_bytes(path):
    total = 0
    for base, _dirs, files in os.walk(path):
        for name in files:
            full = os.path.join(base, name)
            try:
                if not os.path.islink(full):
                    total += os.path.getsize(full)
            except OSError:
                pass
    return total


def _newest_age_seconds(path, now_dt):
    try:
        newest = os.path.getmtime(path)
    except OSError:
        return 0.0
    for base, dirs, files in os.walk(path):
        for name in list(dirs) + list(files):
            try:
                newest = max(newest, os.path.getmtime(os.path.join(base, name)))
            except OSError:
                pass
    return max(0.0, now_dt.timestamp() - newest)


# ---------------------------------------------------------------------------
# sound check (voice_sound_check.py, F25)
# ---------------------------------------------------------------------------

def _guest_first_name(job, speaker):
    """The speaker's own first name, falling back to the job submitter only
    when the guest has no display name (a shared job names the submitter)."""
    display = str((speaker or {}).get("display_name") or "").strip()
    if display:
        return display.split()[0]
    first = str((job or {}).get("submitter_first_name") or "").strip()
    if first:
        return first.split()[0]
    return ""


def _run_sound_check(clip_path, first_name, show_name):
    script = os.path.join(_script_dir(), "voice_sound_check.py")
    if not os.path.isfile(script):
        return None, "voice_sound_check.py is missing from the build"
    argv = [sys.executable or "python3", script, "--sample", clip_path,
            "--first-name", first_name, "--show-name", show_name]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=420)
    except subprocess.TimeoutExpired:
        return None, "voice_sound_check.py timed out"
    except OSError as exc:
        return None, "voice_sound_check.py could not start: %s" % exc
    payload = None
    text = (proc.stdout or "").strip()
    for line in reversed(text.splitlines()):
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            payload = obj
            break
    return payload, None


# ---------------------------------------------------------------------------
# put: check, upload, read back, then count the sample as stored
# ---------------------------------------------------------------------------

def _clip_suffix(clip_path, mime):
    suffix = os.path.splitext(clip_path)[1].lower()
    if suffix in MIME_BY_SUFFIX:
        return suffix
    for ext, known in MIME_BY_SUFFIX.items():
        if known == mime:
            return ext
    return ".bin"


def _clip_mime(clip_path, meta):
    mime = str((meta or {}).get("mime") or "").strip().lower()
    if mime.startswith("audio/"):
        return mime
    suffix = os.path.splitext(clip_path)[1].lower()
    return MIME_BY_SUFFIX.get(suffix, "application/octet-stream")


def _upload_clip(client, invitation_id, clip_path, meta, clip_bytes, sha):
    """Upload one clip to the private folder and prove the stored bytes match.

    A retry after an interrupted run reuses a same-name file whose bytes match,
    so a crash between upload and state write never leaves a second copy.
    """
    client.folder_meta()
    client.ensure_folder_private()
    quota = client.storage_quota()
    if quota.get("limit") and quota.get("usage") is not None \
            and quota["usage"] >= quota["limit"]:
        raise DriveError("Google Drive storage is full for the account")
    mime = _clip_mime(clip_path, meta)
    name = "guest-sample-%s%s" % (invitation_id, _clip_suffix(clip_path, mime))
    file_id = None
    for found in client.list_by_name(name):
        try:
            back = client.download(found["id"])
        except DriveError:
            continue
        if len(back) == len(clip_bytes) and hashlib.sha256(back).hexdigest() == sha:
            file_id = found["id"]
            break
        try:
            client.delete_file(found["id"])
        except DriveError:
            pass
    if file_id is None:
        uploaded = client.upload(name, mime, clip_bytes)
        file_id = uploaded["id"]
    # Read the file back and compare size and sha256 before anything counts as stored.
    back = client.download(file_id)
    if len(back) != len(clip_bytes) or hashlib.sha256(back).hexdigest() != sha:
        try:
            client.delete_file(file_id)
        except DriveError:
            pass
        raise DriveError("read-back mismatch: the uploaded file does not match the clip "
                         "size and sha256")
    meta_back = client.get_meta(file_id)
    if not isinstance(meta_back, dict):
        raise DriveError("the uploaded file could not be read back from Drive")
    size_text = meta_back.get("size")
    if size_text is not None and str(size_text) != str(len(clip_bytes)):
        try:
            client.delete_file(file_id)
        except DriveError:
            pass
        raise DriveError("read-back size mismatch: Drive reports %s bytes for %s bytes "
                         "uploaded" % (size_text, len(clip_bytes)))
    return file_id, name


def _open_upload_case(db_path, invitation_id, job_id, contact_id, client_id,
                      show_name, reason, at):
    evidence = json.dumps({
        "kind": "voice_upload_failed",
        "invitation_id": invitation_id,
        "sample_state": SPEAKER_SAMPLE_UPLOADED,
        "reason": reason,
        "retry": "guest page offers Retry upload",
        "at": at,
    }, ensure_ascii=False, sort_keys=True)
    args = ["case", "open", "--kind", "voice_upload_failed", "--owner", "operator",
            "--evidence", evidence]
    if job_id:
        args += ["--job-id", job_id]
    if contact_id:
        args += ["--contact-id", contact_id]
    if client_id:
        args += ["--client-id", client_id]
    if show_name:
        args += ["--show-name", show_name]
    rc, payload, detail = _journey_call(args, db_path)
    out = {"case_opened": rc == 0}
    if rc == 0 and isinstance(payload, dict):
        out["case_id"] = payload.get("case_id")
        out["case_created"] = payload.get("created")
    else:
        out["detail"] = (detail or "journey.py case open failed")[:200]
    return out


def cmd_put(args, db_path, rules):
    invitation_id = str(args.invitation_id or "").strip()
    if not _safe_invitation_id(invitation_id):
        raise UsageError("put needs --invitation-id with a safe invitation id")
    rc, inv, detail = _state_call(
        ["invitation", "get", "--invitation-id", invitation_id], db_path)
    if rc != 0 or not isinstance(inv, dict):
        raise StateReadError(detail or "invitation %s not found" % invitation_id)
    job_id = str(inv.get("job_id") or "")
    contact_id = str(inv.get("contact_id") or "")
    job = _job_row(db_path, job_id)
    if job is None:
        raise StateReadError("no job row for invitation %s" % invitation_id)
    client_id = str(job.get("client_id") or "")
    show_name = _job_show_name(db_path, job, contact_id)
    speaker = _guest_speaker(db_path, job_id, contact_id)
    if speaker is None:
        raise StateReadError("no guest speaker row for the invitation's job and guest")
    speaker_id = speaker["speaker_id"]
    now = _now_dt()
    now_iso = _iso(now)

    perm = None
    if client_id and show_name and contact_id:
        perm = _permission_row(db_path, client_id, show_name, contact_id)

    # A returning guest's sample is one file. A new episode links to the same
    # sample row and never makes a second copy.
    if perm is not None:
        perm_state = str(perm.get("state") or "").strip().lower()
        if perm_state != PERMISSION_ACTIVE:
            raise Refused("guest voice permission %s is %s; refusing to store a new sample"
                          % (perm.get("permission_id"), perm_state or "unknown"))
        live = _live_stored_samples(db_path, perm["permission_id"], now)
        if live:
            existing = live[0]
            rc_set, _spk, detail_set = _state_call(
                ["speaker", "set", "--speaker-id", speaker_id,
                 "--sample-id", existing["sample_id"],
                 "--sample-state", SPEAKER_SAMPLE_READY], db_path)
            if rc_set != 0:
                raise StateReadError(detail_set or "speaker set failed")
            removed = _remove_temp_invitation(db_path, invitation_id)
            return EXIT_OK, {
                "ok": True,
                "invitation_id": invitation_id,
                "sample_id": existing["sample_id"],
                "reused": True,
                "state": SAMPLE_STATE_STORED,
                "speaker_id": speaker_id,
                "speaker_state": SPEAKER_SAMPLE_READY,
                "sha256": existing.get("sha256"),
                "size_bytes": existing.get("size_bytes"),
                "temp_removed": removed,
            }

    inv_dir = _invitation_temp_dir(db_path, invitation_id)
    if not os.path.isdir(inv_dir):
        raise Refused("no uploaded clip for invitation %s in %s/%s"
                      % (invitation_id, TEMP_DIR_NAME, invitation_id))
    meta = _read_temp_meta(inv_dir)
    if meta is None:
        raise Refused("the temp folder for invitation %s has no meta.json; the guest voice "
                      "route writes it" % invitation_id)
    meta_inv = str(meta.get("invitation_id") or "").strip()
    if meta_inv and meta_inv != invitation_id:
        raise Refused("meta.json belongs to another invitation; refusing the clip")
    if meta.get("consented") is False:
        raise Refused("the guest voice consent was not given for invitation %s" % invitation_id)
    clip_path = _find_clip(inv_dir, meta)
    if clip_path is None:
        raise Refused("the temp folder for invitation %s holds no clip" % invitation_id)
    try:
        with open(clip_path, "rb") as fh:
            clip_bytes = fh.read()
    except OSError as exc:
        raise Refused("the temp clip cannot be read: %s" % type(exc).__name__)
    if not clip_bytes:
        raise Refused("the temp clip for invitation %s is empty" % invitation_id)
    if len(clip_bytes) > rules["max_sample_bytes"]:
        raise Refused("the temp clip is %d bytes, over the %d byte limit"
                      % (len(clip_bytes), rules["max_sample_bytes"]))
    sha = hashlib.sha256(clip_bytes).hexdigest()
    meta_sha = str(meta.get("sha256") or "").strip().lower()
    if meta_sha and meta_sha != sha:
        raise Refused("the temp clip does not match the sha256 recorded in meta.json")
    first_name = _guest_first_name(job, speaker)
    if not first_name or not show_name:
        raise Refused("the guest first name and show name are needed for the sound check")

    # Settings first: when the folder or the account is not set, refuse clearly
    # before any check or state change.
    settings = require_storage_settings()

    check, check_err = _run_sound_check(clip_path, first_name, show_name)
    if check_err:
        raise ConfigError("sound check could not run: %s" % check_err)
    if not isinstance(check, dict) or check.get("ok") is not True:
        # Relay the sound check object as-is so job_events.py finds guest_message.
        return EXIT_ERROR, check if isinstance(check, dict) else {
            "ok": False, "reason": "the sound check failed"}
    transcript = str(check.get("transcript") or "")
    seconds = check.get("seconds")
    if not transcript.strip():
        return EXIT_ERROR, check
    if not isinstance(seconds, (int, float)):
        seconds = None

    permission_id = str(perm.get("permission_id")) if perm else ""
    if not permission_id:
        wording_version = str(meta.get("wording_version") or "").strip()
        if not wording_version:
            raise Refused("meta.json holds no wording_version; cannot record the permission")
        scope = "guest voice, up to %d episodes of this show" % rules["permission_max_episodes"]
        rc_g, granted, detail_g = _state_call(
            ["permission", "grant", "--client-id", client_id, "--show-name", show_name,
             "--contact-id", contact_id, "--wording-version", wording_version,
             "--scope", scope], db_path)
        if rc_g != 0 or not isinstance(granted, dict) or not granted.get("permission_id"):
            raise StateReadError(detail_g or "permission grant failed")
        permission_id = str(granted["permission_id"])
        granted_state = str(granted.get("state") or "").strip().lower()
        if granted_state != PERMISSION_ACTIVE:
            raise Refused("guest voice permission %s is %s; refusing to store a new sample"
                          % (permission_id, granted_state or "unknown"))

    # The clip is received and sound-checked: the speaker waits at uploaded. A
    # cloud outage leaves it there for Retry upload.
    rc_up, _spk, detail_up = _state_call(
        ["speaker", "set", "--speaker-id", speaker_id,
         "--sample-state", SPEAKER_SAMPLE_UPLOADED], db_path)
    if rc_up != 0:
        raise StateReadError(detail_up or "speaker set failed")

    client = _make_client(settings)
    try:
        file_id, drive_name = _upload_clip(
            client, invitation_id, clip_path, meta, clip_bytes, sha)
    except ConfigError:
        raise
    except DriveError as exc:
        reason = str(exc)[:240]
        case = _open_upload_case(db_path, invitation_id, job_id, contact_id,
                                 client_id, show_name, reason, now_iso)
        return EXIT_ERROR, {
            "ok": False,
            "invitation_id": invitation_id,
            "state": SPEAKER_SAMPLE_UPLOADED,
            "speaker_state": SPEAKER_SAMPLE_UPLOADED,
            "upload_failed": True,
            "reason": reason,
            "case_opened": case.get("case_opened"),
            "case_id": case.get("case_id"),
        }

    # Only now, with size and sha256 read back and equal, does the sample count as stored.
    add_args = ["sample", "add", "--permission-id", permission_id,
                "--contact-id", contact_id, "--store", STORE_NAME,
                "--file-ref", file_id, "--transcript=" + transcript,
                "--sha256", sha, "--size-bytes", str(len(clip_bytes)),
                "--state", SAMPLE_STATE_STORED]
    if seconds is not None:
        add_args += ["--seconds", repr(float(seconds))]
    # The true upload time from meta.json: a delayed upload never moves the
    # never-published keep window later than the spoken promise.
    uploaded_at = _parse_upload_time(meta.get("uploaded_at"))
    if uploaded_at is not None:
        add_args += ["--uploaded-at", uploaded_at.strftime("%Y-%m-%d %H:%M:%S")]
    rc_add, sample, detail_add = _state_call(add_args, db_path)
    if rc_add != 0 or not isinstance(sample, dict) or not sample.get("sample_id"):
        raise StateReadError(detail_add or "sample add failed")
    sample_id = str(sample["sample_id"])
    rc_spk, _spk, detail_spk = _state_call(
        ["speaker", "set", "--speaker-id", speaker_id,
         "--sample-id", sample_id, "--sample-state", SPEAKER_SAMPLE_READY], db_path)
    if rc_spk != 0:
        raise StateReadError(detail_spk or "speaker set failed")
    removed = _remove_temp_invitation(db_path, invitation_id)
    return EXIT_OK, {
        "ok": True,
        "invitation_id": invitation_id,
        "sample_id": sample_id,
        "reused": False,
        "state": SAMPLE_STATE_STORED,
        "speaker_id": speaker_id,
        "speaker_state": SPEAKER_SAMPLE_READY,
        "sha256": sha,
        "size_bytes": len(clip_bytes),
        "seconds": seconds,
        "file_ref": file_id,
        "drive_name": drive_name,
        "temp_removed": removed,
    }


# ---------------------------------------------------------------------------
# fetch: the clip's bytes to the caller in memory (stdout)
# ---------------------------------------------------------------------------

def cmd_fetch(args, db_path, rules):
    sample_id = str(args.sample_id or "").strip()
    if not sample_id:
        raise UsageError("fetch needs --sample-id")
    sample = _sample_row(db_path, sample_id)
    if sample is None:
        raise Refused("no such sample_id: %s" % sample_id)
    state = str(sample.get("state") or "").strip().lower()
    if state != SAMPLE_STATE_STORED:
        raise Refused("sample %s is %s, not stored; refusing to fetch"
                      % (sample_id, state or "unknown"))
    now = _now_dt()
    for field in ("expires_at", "delete_due_at"):
        due = _parse_ts(sample.get(field))
        if due is not None and due <= now:
            raise Refused("sample %s is past %s; refusing to fetch" % (sample_id, field))
    store = str(sample.get("store") or "").strip()
    file_ref = str(sample.get("file_ref") or "").strip()
    if store != STORE_NAME or not file_ref:
        raise Refused("sample %s holds no Google Drive file reference" % sample_id)
    settings = require_storage_settings()
    client = _make_client(settings)
    data = client.download(file_ref)
    want_sha = str(sample.get("sha256") or "").strip().lower()
    if want_sha and hashlib.sha256(data).hexdigest() != want_sha:
        raise DriveError("fetched clip sha256 does not match the stored sample")
    want_size = sample.get("size_bytes")
    if want_size is not None:
        try:
            if int(want_size) != len(data):
                raise DriveError("fetched clip size does not match the stored sample")
        except (TypeError, ValueError):
            pass
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
    return EXIT_OK, None


# ---------------------------------------------------------------------------
# delete: permanent, confirmed, result and time saved
# ---------------------------------------------------------------------------

def _save_delete_proof(db_path, sample_id, ok, at, detail, deleted):
    proof = {"source_clip": {"ok": ok, "at": at, "detail": detail}}
    proof_text = json.dumps(proof, ensure_ascii=False, sort_keys=True)
    args = ["sample", "set", "--sample-id", sample_id, "--delete-proof", proof_text]
    if deleted:
        args = ["sample", "set", "--sample-id", sample_id,
                "--state", SAMPLE_STATE_DELETED, "--deleted-at", at,
                "--delete-proof", proof_text]
    return _state_call(args, db_path)


def cmd_delete(args, db_path, rules):
    sample_id = str(args.sample_id or "").strip()
    if not sample_id:
        raise UsageError("delete needs --sample-id")
    sample = _sample_row(db_path, sample_id)
    if sample is None:
        raise Refused("no such sample_id: %s" % sample_id)
    now = _now_dt()
    at = _iso(now)
    store = str(sample.get("store") or "").strip()
    file_ref = str(sample.get("file_ref") or "").strip()
    if not file_ref:
        detail = "no stored clip"
        rc, _payload, err = _save_delete_proof(db_path, sample_id, True, at, detail, True)
        if rc != 0:
            return EXIT_ERROR, {"ok": False, "deleted": False, "sample_id": sample_id,
                                "reason": (err or "sample set failed")[:240]}
        return EXIT_OK, {"ok": True, "deleted": True, "sample_id": sample_id,
                         "deleted_at": at, "file_ref_state": "none", "detail": detail,
                         "state": SAMPLE_STATE_DELETED}
    if store != STORE_NAME:
        raise Refused("sample %s store %s is not supported for deletion"
                      % (sample_id, store or "unknown"))
    settings = require_storage_settings()
    client = _make_client(settings)
    try:
        before = client.get_meta(file_ref)
        if before is None:
            outcome = "already_gone"
        else:
            client.delete_file(file_ref)
            outcome = "deleted"
        # Confirm the file reference no longer opens.
        if client.get_meta(file_ref) is not None:
            raise DriveError("the file reference still opens after delete")
    except DriveError as exc:
        reason = str(exc)[:240]
        _save_delete_proof(db_path, sample_id, False, at, reason, False)
        return EXIT_ERROR, {"ok": False, "deleted": False, "sample_id": sample_id,
                            "at": at, "reason": reason}
    if outcome == "deleted":
        detail = "deleted for good from Google Drive; file reference no longer opens"
    else:
        detail = "file was already gone; file reference no longer opens"
    rc, _payload, err = _save_delete_proof(db_path, sample_id, True, at, detail, True)
    if rc != 0:
        return EXIT_ERROR, {"ok": False, "deleted": True, "saved": False,
                            "sample_id": sample_id, "deleted_at": at,
                            "reason": (err or "sample set failed")[:240]}
    return EXIT_OK, {"ok": True, "deleted": True, "sample_id": sample_id,
                     "deleted_at": at, "file_ref_state": "not_found", "detail": detail,
                     "state": SAMPLE_STATE_DELETED}


# ---------------------------------------------------------------------------
# sweep-temp: empty leftover temp upload folders
# ---------------------------------------------------------------------------

def _pending_voice_uploads(db_path):
    """Invitation ids with a voice_uploaded event file still waiting in the
    events folder beside the job database."""
    events_dir = os.path.join(_db_dir(db_path), "events")
    pending = set()
    try:
        names = os.listdir(events_dir)
    except OSError:
        return pending
    for name in names:
        if not name.endswith(".json"):
            continue
        obj = _read_json_file(os.path.join(events_dir, name))
        if not isinstance(obj, dict):
            continue
        if str(obj.get("event") or "") != "voice_uploaded":
            continue
        inv = obj.get("invitation_id")
        if not isinstance(inv, str) and isinstance(obj.get("data"), dict):
            inv = obj["data"].get("invitation_id")
        if isinstance(inv, str) and inv.strip():
            pending.add(inv.strip())
    return pending


def _sweep_remove_reason(name, path, invitations, speakers, stored_shas,
                         pending, db_error, now):
    if db_error:
        return None
    inv = invitations.get(name)
    if inv is None:
        return "no invitation row"
    meta = _read_temp_meta(path)
    if _find_clip(path, meta) is None:
        return "no clip in folder"
    job_id = str(inv.get("job_id") or "")
    contact_id = str(inv.get("contact_id") or "")
    for spk in speakers:
        if (spk.get("job_id") == job_id and spk.get("contact_id") == contact_id
                and str(spk.get("role") or "") == "guest"
                and str(spk.get("sample_state") or "") == SPEAKER_SAMPLE_READY):
            return "sample already stored"
    meta_sha = str((meta or {}).get("sha256") or "").strip().lower()
    if meta_sha and (contact_id, meta_sha) in stored_shas:
        return "clip already stored"
    if name in pending:
        return None
    if _newest_age_seconds(path, now) >= SWEEP_GRACE_MINUTES * 60:
        return "leftover after restart: no pending event"
    return None


def cmd_sweep_temp(args, db_path, rules):
    root = _temp_root(db_path)
    now = _now_dt()
    report = {"ok": True, "at": _iso(now), "temp_root": TEMP_DIR_NAME,
              "removed": [], "kept": []}
    if not os.path.isdir(root):
        report["temp_bytes"] = 0
        report["limit_bytes"] = rules["max_temp_bytes"]
        return EXIT_OK, report
    invitations = {}
    speakers = []
    stored_shas = {}
    db_error = None
    try:
        invitations = {r["invitation_id"]: r
                       for r in _query(db_path, "SELECT * FROM podcast_invitations")}
        speakers = _query(db_path, "SELECT * FROM podcast_speakers")
        for sample in _query(db_path, "SELECT * FROM podcast_voice_samples"):
            sha = str(sample.get("sha256") or "").strip().lower()
            if str(sample.get("state") or "") == SAMPLE_STATE_STORED and sha:
                stored_shas[(str(sample.get("contact_id") or ""), sha)] = sample["sample_id"]
    except StateReadError as exc:
        db_error = str(exc)[:200]
    pending = _pending_voice_uploads(db_path)
    try:
        entries = sorted(os.listdir(root))
    except OSError:
        entries = []
    for name in entries:
        path = os.path.join(root, name)
        if os.path.islink(path) or not os.path.isdir(path):
            if _remove_contained(path, root):
                report["removed"].append({"name": name, "reason": "stray file"})
            continue
        if not _safe_invitation_id(name):
            if _remove_contained(path, root):
                report["removed"].append({"name": name, "reason": "not an invitation folder"})
            else:
                report["kept"].append({"name": name, "reason": "remove failed"})
            continue
        reason = _sweep_remove_reason(name, path, invitations, speakers,
                                      stored_shas, pending, db_error, now)
        if reason is None:
            if db_error:
                kept = "state unreadable"
            elif name in pending:
                kept = "pending voice_uploaded event"
            else:
                kept = "waiting for upload"
            report["kept"].append({"name": name, "reason": kept})
        elif _remove_contained(path, root):
            report["removed"].append({"name": name, "reason": reason})
        else:
            report["kept"].append({"name": name, "reason": "remove failed"})
    report["temp_bytes"] = _dir_size_bytes(root)
    report["limit_bytes"] = rules["max_temp_bytes"]
    return EXIT_OK, report


# ---------------------------------------------------------------------------
# status: write storage-status.json beside the job database
# ---------------------------------------------------------------------------

def _status_cloud(db_path):
    block = {"provider": STORE_NAME, "configured": False, "reachable": None}
    try:
        settings = require_storage_settings()
    except ConfigError as exc:
        block["reason"] = str(exc)[:240]
        return block, None
    block["configured"] = True
    block["folder_setting"] = FOLDER_ENV
    block["account_setting"] = resolve_storage_settings()["account_source"]
    client = _make_client(settings)
    try:
        usage = client.folder_usage()
    except DriveError as exc:
        block["reachable"] = False
        block["reason"] = str(exc)[:240]
        return block, None
    block["reachable"] = True
    block["folder_files"] = usage["files"]
    block["folder_bytes"] = usage["bytes"]
    return block, usage["bytes"]


def _sample_deadlines(db_path, now):
    overdue = []
    upcoming = []
    for sample in _query(db_path, "SELECT * FROM podcast_voice_samples"):
        if str(sample.get("state") or "") == SAMPLE_STATE_DELETED:
            continue
        candidates = []
        for field, kind in (("delete_due_at", "delete_due"), ("expires_at", "expires")):
            due = _parse_ts(sample.get(field))
            if due is not None:
                candidates.append((due, kind))
        if not candidates:
            continue
        due, kind = min(candidates, key=lambda item: item[0])
        if due <= now:
            overdue.append({
                "sample_id": sample.get("sample_id"),
                "due_at": _iso(due),
                "kind": kind,
                "state": sample.get("state"),
                "overdue_seconds": int((now - due).total_seconds()),
            })
        else:
            upcoming.append((due, kind, sample.get("sample_id")))
    overdue.sort(key=lambda item: item["overdue_seconds"], reverse=True)
    upcoming.sort(key=lambda item: item[0])
    next_del = None
    if upcoming:
        due, kind, sample_id = upcoming[0]
        next_del = {"at": _iso(due), "kind": kind, "sample_id": sample_id}
    return next_del, overdue


def _oldest_upload_waiting(db_path, now):
    rows = _query(
        db_path,
        "SELECT * FROM podcast_speakers WHERE role = 'guest' AND sample_state = ? "
        "ORDER BY updated_at ASC, speaker_id ASC", (SPEAKER_SAMPLE_UPLOADED,))
    if not rows:
        return None
    oldest = rows[0]
    at_dt = _parse_ts(oldest.get("updated_at")) or now
    invitation = None
    try:
        invitation = _latest_invitation(db_path, oldest.get("job_id"), oldest.get("contact_id"))
    except StateReadError:
        invitation = None
    return {
        "at": _iso(at_dt),
        "invitation_id": (invitation or {}).get("invitation_id"),
        "job_id": oldest.get("job_id"),
        "speaker_id": oldest.get("speaker_id"),
        "age_seconds": max(0, int((now - at_dt).total_seconds())),
        "waiting_count": len(rows),
    }


def cmd_status(args, db_path, rules):
    now = _now_dt()
    cloud_block, cloud_bytes = _status_cloud(db_path)
    temp_root = _temp_root(db_path)
    folders = 0
    if os.path.isdir(temp_root):
        try:
            folders = sum(1 for n in os.listdir(temp_root)
                          if os.path.isdir(os.path.join(temp_root, n)))
        except OSError:
            folders = 0
    temp_bytes = _dir_size_bytes(temp_root) if os.path.isdir(temp_root) else 0
    limit = rules["max_temp_bytes"]
    next_del, overdue = _sample_deadlines(db_path, now)
    oldest = _oldest_upload_waiting(db_path, now)
    payload = {
        "generated_at": _iso(now),
        "provider": STORE_NAME,
        "cloud_space_used": ({"bytes": cloud_bytes} if cloud_bytes is not None else None),
        "local_temp_space": {
            "bytes": temp_bytes,
            "limit_bytes": limit,
            "over_limit": temp_bytes > limit,
            "folders": folders,
        },
        "oldest_upload_waiting": oldest,
        "next_deletion": next_del,
        "overdue_cleanup": overdue,
        "overdue_cleanup_count": len(overdue),
        "cloud": cloud_block,
    }
    path = os.path.join(_db_dir(db_path), STORAGE_STATUS_FILE)
    try:
        _write_json_atomic(path, payload)
    except OSError as exc:
        raise StateReadError("cannot write %s: %s" % (STORAGE_STATUS_FILE, exc))
    return EXIT_OK, payload


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        prog="guest_sample_store.py",
        description="Guest sample cloud storage for the Podcast Production Engine (SPEC F53).")
    parser.add_argument("--db-path", default=None, help="override PODCAST_DB_PATH")
    sub = parser.add_subparsers(dest="command", required=True)

    put = sub.add_parser("put", help="check, upload, read back and store one guest sample")
    put.add_argument("--invitation-id", dest="invitation_id", default=None)
    put.set_defaults(func=cmd_put)

    fetch = sub.add_parser("fetch", help="write one stored clip's bytes to stdout")
    fetch.add_argument("--sample-id", dest="sample_id", default=None)
    fetch.set_defaults(func=cmd_fetch)

    delete = sub.add_parser("delete", help="delete one stored clip for good and confirm")
    delete.add_argument("--sample-id", dest="sample_id", default=None)
    delete.set_defaults(func=cmd_delete)

    sweep = sub.add_parser("sweep-temp", help="empty leftover temp upload folders")
    sweep.set_defaults(func=cmd_sweep_temp)

    status = sub.add_parser("status", help="write storage-status.json beside the job database")
    status.set_defaults(func=cmd_status)
    return parser


def main(argv=None):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        sys.stderr.write("refused: guest_sample_store.py never runs as root\n")
        return EXIT_ROOT
    parser = build_parser()
    args = parser.parse_args(argv)
    db_path = _resolve_db_path(args.db_path)
    try:
        rules = _load_voice_rules()
        code, payload = args.func(args, db_path, rules)
    except UsageError as exc:
        sys.stderr.write("usage error: %s\n" % exc)
        return EXIT_USAGE
    except ConfigError as exc:
        sys.stderr.write("config error: %s\n" % exc)
        return EXIT_CONFIG
    except Refused as exc:
        sys.stderr.write("refused: %s\n" % exc)
        return EXIT_REFUSED
    except StateReadError as exc:
        sys.stderr.write("state error: %s\n" % exc)
        return EXIT_ERROR
    except DriveError as exc:
        sys.stderr.write("cloud error: %s\n" % exc)
        return EXIT_ERROR
    if payload is not None:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""intake_reconcile.py: compare finished podcast surveys with episode jobs.

Read-only Convert and Flow check. It lists submitted surveys for the client's
location in the last --days days, keeps only the intake surveys the client
setup recorded in intake-surveys.json beside the job database (by survey id,
else by name) and knows which show each one belongs to, leaves out partial
submissions, and matches each one to a job of that same show. A submission is
never paired with a job another submission in the window could also claim.
When the check cannot finish it reports checked false and status unknown,
carries last_success and last_confirmed_missing_count forward from the last
result file, and writes no zero count. The tenant capability record is read
from GHL_PUBLIC_CAPABILITIES_FILE when set, else the box record the client
setup kit writes beside the job database.

Run by the smoke test and the monitor with --json. It refuses to run as root.
No token, location id or client name is printed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import sqlite3
import sys
import time
import urllib.request

SURVEY_PREFIX = "ZHC Podcast Intake"
# F13 keeps dated backups named "<survey> - backup <date>"; a submission to a
# backup copy is never an intake.
BACKUP_NAME_RE = re.compile(r"back[\s._-]?up", re.IGNORECASE)
SUBMISSIONS_OP = "surveys.submissions.list"
SURVEYS_OP = "surveys.list"
SUBMISSION_LIST_KEYS = ("submissions", "surveySubmissions", "survey_submissions")
SURVEY_LIST_KEYS = ("surveys",)
RESULT_NAME = "intake-reconcile.json"
CASES_NAME = "intake-open-cases.json"
CAPABILITY_RECORD_NAME = "ghl-public-capabilities.json"
SURVEYS_RECORD_NAME = "intake-surveys.json"
DEFAULT_DAYS = 3
DEFAULT_STALE_MINUTES = 1560
MAX_RUNTIME_SECONDS = 90.0
MAX_PAGES = 50

BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
LOCATION_ALIASES = ("PODCAST_CLIENT_LOCATION_ID",)
REF_KEYS = (
    "invitation_id",
    "invitationId",
    "submission_id",
    "submissionId",
    "submission_ref",
    "submissionRef",
    "survey_submission_id",
    "surveySubmissionId",
)
PARTIAL_BOOL_KEYS = (
    "isPartial",
    "is_partial",
    "partial",
    "isPartialSubmission",
    "is_partial_submission",
    "incomplete",
    "isIncomplete",
    "is_incomplete",
)
COMPLETE_BOOL_KEYS = (
    "completed",
    "isCompleted",
    "is_completed",
    "submitted",
    "isSubmitted",
    "is_submitted",
    "finished",
    "isFinished",
)
STATUS_KEYS = (
    "status",
    "state",
    "submissionStatus",
    "submission_status",
    "completionStatus",
    "completion_status",
    "stage",
)
ONE_HOUR = dt.timedelta(hours=1)
HOURS_24 = dt.timedelta(hours=24)
_LEDGER_CACHE = {}


def _now_utc():
    return dt.datetime.now(dt.timezone.utc)


def _fmt(value):
    return value.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_time(value):
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = float(value)
        if seconds > 1e11:
            seconds = seconds / 1000.0
        try:
            return dt.datetime.fromtimestamp(seconds, dt.timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    probe = text[:-1] + "+00:00" if text[-1:] in ("Z", "z") else text
    try:
        parsed = dt.datetime.fromisoformat(probe)
    except ValueError:
        parsed = None
    if parsed is not None:
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S.%f",
                "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(text, fmt).replace(tzinfo=dt.timezone.utc)
        except ValueError:
            continue
    return None


def _text(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value).strip()
    return ""


def _as_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            return int(text)
    return None


def _as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "yes", "1", "y"):
            return True
        if text in ("false", "no", "0", "n", ""):
            return False
    return None


def _flag(value):
    return _as_bool(value)


def _safe_http():
    import importlib.util
    import pathlib
    import types
    roots = [
        *pathlib.Path(__file__).resolve().parents,
        pathlib.Path(os.path.expanduser("~/.openclaw/skills")),
        pathlib.Path("/data/.openclaw/skills"),
    ]
    for helper in (r / "shared-utils" / "safe_http.py" for r in roots):
        if helper.is_file():
            try:
                spec = importlib.util.spec_from_file_location("safe_http", helper)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
            except Exception:
                pass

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


def _source_env_names(names):
    missing = [n for n in names if not os.environ.get(n, "").strip()]
    if not missing:
        return
    path = os.environ.get("SECRETS_ENV") or os.path.expanduser("~/.openclaw/secrets/.env")
    if not os.path.isfile(path):
        return
    wanted = set(missing)
    loaded = {}
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                if key in wanted and key not in loaded:
                    loaded[key] = value.strip().strip('"').strip("'")
    except OSError:
        return
    for key, value in loaded.items():
        if value and not os.environ.get(key, "").strip():
            os.environ[key] = value


def _db_path():
    env = os.environ.get("PODCAST_DB_PATH", "").strip()
    if env:
        return os.path.abspath(os.path.expanduser(env))
    home = os.environ.get("HOME", "").strip() or os.path.expanduser("~")
    return os.path.join(home, ".openclaw", "podcast-engine", "podcast-engine.db")


def _capability_record_path():
    """GHL_PUBLIC_CAPABILITIES_FILE when set, else the box record beside the
    job database when it exists (None keeps Skill 44's engine default)."""
    env = os.environ.get("GHL_PUBLIC_CAPABILITIES_FILE", "").strip()
    if env:
        return os.path.abspath(os.path.expanduser(env))
    box = os.path.join(os.path.dirname(os.path.abspath(_db_path())), CAPABILITY_RECORD_NAME)
    return box if os.path.isfile(box) else None


def _intake_surveys_path():
    """The client setup kit's intake survey record beside the job database."""
    return os.path.join(os.path.dirname(os.path.abspath(_db_path())), SURVEYS_RECORD_NAME)


def _load_intake_surveys(path):
    """The client's intake surveys named in setup as a list of entries, or
    (None, why) when the record is absent or unreadable."""
    if not os.path.isfile(path):
        return None, "client setup has not recorded the intake surveys"
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return None, "intake survey record unreadable"
    rows = data.get("surveys") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        return None, "intake survey record holds no surveys"
    entries = []
    for row in rows:
        if not isinstance(row, dict):
            return None, "intake survey record is malformed"
        mode = _text(row.get("mode"))
        name = _text(row.get("name"))
        survey_id = _text(row.get("survey_id"))
        if not mode or not name or not survey_id:
            return None, "intake survey record is malformed"
        entries.append({
            "mode": mode,
            "show_slug": _text(row.get("show_slug")),
            "name": name,
            "survey_id": survey_id,
        })
    return entries, ""


def _jobindex_dir():
    env = os.environ.get("PODCAST_JOBINDEX_DIR", "").strip()
    if env:
        return os.path.abspath(os.path.expanduser(env))
    home = os.environ.get("HOME", "").strip() or os.path.expanduser("~")
    return os.path.join(home, ".openclaw", "state", "podcast-engine", "job-index")


def _default_ledger_dir():
    env = os.environ.get("PODCAST_LEDGER_DIR", "").strip()
    if env:
        return os.path.abspath(os.path.expanduser(env))
    home = os.environ.get("HOME", "").strip() or os.path.expanduser("~")
    return os.path.join(home, ".openclaw", "state", "podcast-engine", "intake-ledger")


def _read_db(db_path):
    if not os.path.isfile(db_path):
        return None, "database not readable"
    conn = None
    try:
        uri = os.path.abspath(db_path)
        uri = "file://" + urllib.request.pathname2url(uri) + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        found = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='podcast_jobs'"
        ).fetchone()
        if not found:
            return None, "database has no podcast_jobs table"
        cols = [row[1] for row in conn.execute("PRAGMA table_info(podcast_jobs)").fetchall()]
        if "contact_id" not in cols or "created_at" not in cols:
            return None, "podcast_jobs lacks required columns"
        wanted = [
            c for c in (
                "job_id", "contact_id", "created_at", "location_id",
                "invitation_id", "submission_fingerprint", "mode", "show_name",
            ) if c in cols
        ]
        rows = conn.execute("SELECT %s FROM podcast_jobs" % ", ".join(wanted)).fetchall()
    except Exception:
        return None, "database query failed"
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    jobs = []
    for row in rows:
        item = dict(row)
        created = _parse_time(item.get("created_at"))
        if created is None:
            return None, "job timestamp unreadable"
        jobs.append({
            "job_id": _text(item.get("job_id")),
            "contact_id": _text(item.get("contact_id")),
            "created_at": created,
            "location_id": _text(item.get("location_id")),
            "invitation_id": _text(item.get("invitation_id")),
            "submission_fingerprint": _text(item.get("submission_fingerprint")),
            "mode": _text(item.get("mode")),
            "show_name": _text(item.get("show_name")),
        })
    return jobs, ""


def _collect_refs(obj, out=None, depth=0):
    out = set() if out is None else out
    if depth > 3:
        return out
    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key) in REF_KEYS and isinstance(value, (str, int)) and str(value).strip():
                out.add(str(value).strip())
        for key in (
            "customData", "custom_data", "data", "payload", "fields",
            "submissionData", "submission_data", "answers", "formData", "form_data",
        ):
            value = obj.get(key)
            if isinstance(value, (dict, list)):
                _collect_refs(value, out, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict):
                name = item.get("key") or item.get("fieldKey") or item.get("name") or item.get("id")
                value = item.get("value")
                if name and str(name) in REF_KEYS and isinstance(value, (str, int)) and str(value).strip():
                    out.add(str(value).strip())
                _collect_refs(item, out, depth + 1)
    return out


def _ledger_refs_for_job(job):
    cache_key = (job.get("job_id"), job.get("submission_fingerprint"))
    if cache_key in _LEDGER_CACHE:
        return set(_LEDGER_CACHE[cache_key])
    refs = set()
    if job.get("invitation_id"):
        refs.add(job["invitation_id"])
    job_key = ""
    ledger_dir = ""
    job_id = job.get("job_id") or ""
    if job_id:
        index_path = os.path.join(_jobindex_dir(), job_id + ".jobkey")
        if os.path.isfile(index_path):
            try:
                with open(index_path, encoding="utf-8") as fh:
                    data = json.load(fh)
                if isinstance(data, dict):
                    job_key = _text(data.get("job_key"))
                    ledger_dir = _text(data.get("ledger_dir"))
            except Exception:
                pass
    fingerprint = job.get("submission_fingerprint") or ""
    if not job_key and fingerprint.startswith("pd-"):
        job_key = fingerprint
    if job_key:
        if not ledger_dir:
            ledger_dir = _default_ledger_dir()
        for name in (job_key + ".json", job_key + ".payload.json"):
            path = os.path.join(ledger_dir, name)
            if not os.path.isfile(path):
                continue
            try:
                with open(path, encoding="utf-8") as fh:
                    data = json.load(fh)
                _collect_refs(data, refs)
            except Exception:
                pass
    _LEDGER_CACHE[cache_key] = frozenset(refs)
    return refs


def _public_engine_root():
    from pathlib import Path
    here = Path(__file__).resolve()
    candidates = []
    env = os.environ.get("GHL_PUBLIC_ENGINE_PATH", "").strip()
    if env:
        candidates.append(Path(env).expanduser())
    candidates.append(here.parents[2] / "44-convert-and-flow-operator" / "tools" / "engine")
    candidates.append(Path.home() / ".openclaw" / "skills" / "44-convert-and-flow-operator" / "tools" / "engine")
    for root in candidates:
        if (root / "cli_anything" / "gohighlevel" / "public" / "__init__.py").is_file():
            return root
    return None


def _browser_opener():
    def opener(request, timeout=None):
        request.add_header("User-Agent", BROWSER_UA)
        return _open_keyed(request, timeout=timeout)
    return opener


def _make_ctx(location, deadline):
    # surveys.submissions.list is a public PIT_OR_OAUTH row, so it reads through
    # the frozen public adapter and tenant-bound capability gate; the internal
    # Firebase token-id rail cannot call it.
    root = _public_engine_root()
    if root is None:
        return None, "public adapter package not found"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        from cli_anything.gohighlevel.public import PublicGhlAdapter
        from cli_anything.gohighlevel.public.auth import (
            AuthKind, LOCATION_PIT_ALIASES, TenantBinding, resolve_auth,
        )
        from cli_anything.gohighlevel.public.capability import load_capability_record
        from cli_anything.gohighlevel.public.transport import RequestsTransport
        from cli_anything.gohighlevel.public.workflow_v4 import RecordingTransport
    except Exception:
        return None, "public adapter import failed"
    _source_env_names(list(LOCATION_PIT_ALIASES) + ["GHL_LOCATION_PIT_FILE"])
    try:
        auth = resolve_auth(
            kind=AuthKind.location_pit, location_id=location, prefer_engine_tenant=True,
        )
    except Exception as exc:
        rule = getattr(exc, "rule", "")
        if rule == "credential_missing":
            return None, "location credential missing"
        return None, "credential resolution failed"
    try:
        gate = load_capability_record(tenant=location, path=_capability_record_path())
        recorder = RecordingTransport(RequestsTransport(opener=_browser_opener()))
        adapter = PublicGhlAdapter(
            auth=auth, transport=recorder, capability=gate, default_timeout_s=15.0,
        )
        tenant = TenantBinding(location_id=location, source="cli:intake_reconcile")
    except Exception:
        return None, "public adapter setup failed"
    return (adapter, recorder, tenant, deadline), ""


def _call_op(ctx, operation_id, query):
    adapter, recorder, tenant, deadline = ctx
    remaining = deadline - time.monotonic()
    if remaining <= 0.5:
        return None, "time budget exceeded"
    mark = len(recorder.records)
    try:
        result = adapter.call(
            operation_id=operation_id,
            tenant=tenant,
            query=query or None,
            timeout_s=min(20.0, remaining),
        )
    except Exception as exc:
        rule = getattr(exc, "rule", "")
        if rule:
            return None, "%s refused: %s" % (operation_id, rule)
        return None, "%s call failed" % operation_id
    status = getattr(result.status, "value", str(result.status))
    if status != "ok":
        error = dict(result.error or {})
        http_status = getattr(result, "http_status", None)
        if http_status:
            return None, "%s http %s" % (operation_id, http_status)
        return None, "%s refused: %s" % (operation_id, error.get("rule") or status)
    if mark >= len(recorder.records):
        return None, "%s returned no response" % operation_id
    record = recorder.records[mark]
    if record.error_kind != "none" or record.status != 200 or not record.body:
        return None, "%s response unreadable" % operation_id
    try:
        return json.loads(record.body.decode("utf-8")), ""
    except Exception:
        return None, "%s response was not JSON" % operation_id


def _extract_rows(payload, list_keys):
    def dict_list(value):
        if not isinstance(value, list):
            return None
        if all(isinstance(item, dict) for item in value):
            return value
        return None

    if isinstance(payload, list):
        rows = dict_list(payload)
        return (rows, {}) if rows is not None else (None, {})
    if not isinstance(payload, dict):
        return None, {}
    for key in list_keys:
        if key in payload:
            rows = dict_list(payload.get(key))
            if rows is not None:
                return rows, payload
    for wrapper in ("data", "result", "results", "response"):
        value = payload.get(wrapper)
        rows = dict_list(value)
        if rows is not None:
            return rows, payload
        if isinstance(value, dict):
            for key in list_keys:
                if key in value:
                    rows = dict_list(value.get(key))
                    if rows is not None:
                        return rows, payload
    return None, payload


def _meta_of(payload):
    if not isinstance(payload, dict):
        return {}
    meta = {}
    for key in ("meta", "pagination", "pageInfo", "page_info", "paging"):
        value = payload.get(key)
        if isinstance(value, dict):
            meta.update(value)
    for key in (
        "total", "totalCount", "total_count", "nextPage", "next_page",
        "currentPage", "current_page", "hasMore", "has_more", "hasNext",
        "has_next", "hasNextPage", "has_next_page", "nextCursor", "next_cursor",
        "totalPages", "total_pages",
    ):
        if key in payload and key not in meta:
            meta[key] = payload[key]
    return meta


def _meta_first(meta, names):
    for name in names:
        if name in meta:
            return meta[name]
    return None


def _fingerprint(row):
    for key in ("id", "_id", "submissionId", "submission_id", "surveyId", "survey_id"):
        value = row.get(key)
        if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value).strip():
            return "id:%s:%s" % (key, str(value).strip())
    raw = json.dumps(row, sort_keys=True, default=str)
    return "raw:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _fetch_rows(ctx, operation_id, list_keys):
    # Paging follows only fields the response proves; an unprovable enumeration
    # stays unknown instead of looking like a complete page.
    payload, why = _call_op(ctx, operation_id, {})
    if payload is None:
        return None, why
    rows, envelope = _extract_rows(payload, list_keys)
    if rows is None:
        return None, "%s payload unrecognized" % operation_id
    all_rows = list(rows)
    seen = set(_fingerprint(row) for row in all_rows)
    meta = _meta_of(envelope)
    expected_total = None
    page_no = 1
    cursor = None
    style = None
    probe_styles = ("page", "skip", "offset")
    probe_index = 0
    pages = 1
    while pages <= MAX_PAGES:
        total_now = _as_int(_meta_first(meta, ("total", "totalCount", "total_count")))
        if total_now is not None:
            expected_total = total_now
        if expected_total is not None and len(all_rows) >= expected_total:
            return all_rows, ""
        next_page_raw = _meta_first(meta, ("nextPage", "next_page"))
        next_cursor_raw = _meta_first(meta, ("nextCursor", "next_cursor"))
        has_more_raw = _meta_first(
            meta, ("hasMore", "has_more", "hasNext", "has_next", "hasNextPage", "has_next_page"),
        )
        page_key_present = ("nextPage" in meta) or ("next_page" in meta)
        cursor_key_present = ("nextCursor" in meta) or ("next_cursor" in meta)
        explicit = False
        if next_page_raw is not None:
            explicit = True
            number = _as_int(next_page_raw)
            if number is None:
                if isinstance(next_page_raw, str) and next_page_raw.strip():
                    cursor = next_page_raw.strip()
                else:
                    return None, "pagination value unreadable"
            else:
                page_no = number
                cursor = None
        elif isinstance(next_cursor_raw, str) and next_cursor_raw.strip():
            explicit = True
            cursor = next_cursor_raw.strip()
        elif has_more_raw is not None:
            explicit = True
            more = _as_bool(has_more_raw)
            if more is False:
                if expected_total is not None and len(all_rows) < expected_total:
                    return None, "pagination ended before total"
                return all_rows, ""
            if more is True and cursor is None:
                page_no += 1
        elif page_key_present or cursor_key_present:
            if expected_total is not None and len(all_rows) < expected_total:
                return None, "pagination ended before total"
            return all_rows, ""
        if not explicit:
            if not all_rows:
                return all_rows, ""
        query = {}
        if explicit:
            if cursor is not None:
                query = {"cursor": cursor}
            else:
                query = {"page": page_no}
        elif style is None:
            if probe_index >= len(probe_styles):
                return None, "pagination repeated or unsupported"
            style_try = probe_styles[probe_index]
            if style_try == "page":
                query = {"page": 2}
            elif style_try == "skip":
                query = {"skip": len(all_rows)}
            else:
                query = {"offset": len(all_rows)}
        else:
            if style == "page":
                query = {"page": page_no + 1}
            elif style == "skip":
                query = {"skip": len(all_rows)}
            else:
                query = {"offset": len(all_rows)}
        nxt, why = _call_op(ctx, operation_id, query)
        pages += 1
        if nxt is None:
            if explicit or style is not None:
                return None, why
            probe_index += 1
            continue
        next_rows, next_env = _extract_rows(nxt, list_keys)
        if next_rows is None:
            if explicit or style is not None:
                return None, "%s page payload unrecognized" % operation_id
            probe_index += 1
            continue
        if not next_rows:
            if expected_total is not None and len(all_rows) < expected_total:
                return None, "pagination ended before total"
            return all_rows, ""
        next_seen = set(_fingerprint(row) for row in next_rows)
        if next_seen <= seen:
            if explicit or style is not None:
                return None, "pagination repeated or unsupported"
            probe_index += 1
            if probe_index >= len(probe_styles):
                return None, "pagination repeated or unsupported"
            continue
        if not explicit:
            if style is None:
                style = probe_styles[probe_index]
            if style == "page":
                page_no = 2 if pages == 2 else page_no + 1
        seen |= next_seen
        all_rows.extend(next_rows)
        meta = _meta_of(next_env)
    return None, "pagination limit reached"


def _row_contact_id(row):
    for key in ("contactId", "contact_id"):
        value = _text(row.get(key))
        if value:
            return value
    contact = row.get("contact")
    if isinstance(contact, dict):
        return _text(contact.get("id"))
    return ""


def _row_survey_id(row):
    for key in ("surveyId", "survey_id"):
        value = _text(row.get(key))
        if value:
            return value
    survey = row.get("survey")
    if isinstance(survey, dict):
        return _text(survey.get("id"))
    return ""


def _row_survey_name(row):
    for key in ("surveyName", "survey_name", "surveyTitle"):
        value = _text(row.get(key))
        if value:
            return value
    survey = row.get("survey")
    if isinstance(survey, dict):
        for key in ("name", "title"):
            value = _text(survey.get(key))
            if value:
                return value
    return ""


def _row_submission_id(row):
    for key in ("id", "_id", "submissionId", "submission_id"):
        value = _text(row.get(key))
        if value:
            return value
    return ""


def _row_submitted_time(row):
    for key in (
        "submittedAt", "submitted_at", "submittedDate", "submitted_date",
        "completedAt", "completed_at", "completedDate", "completed_date",
        "finishedAt", "finished_at", "dateSubmitted", "submissionDate",
        "submissionTime", "submission_time", "createdAt", "created_at",
        "dateCreated", "date_created", "createdDate", "created_date",
        "updatedAt", "updated_at",
    ):
        if key in row:
            parsed = _parse_time(row.get(key))
            if parsed is not None:
                return parsed
    return None


def _row_partial_state(row):
    """True when partial, False when clearly submitted, None when no marker tells us.

    No pinned contract names the partial marker, so an unmarked row stays unknown
    and is never counted as a missing episode.
    """
    clean = False
    for key in PARTIAL_BOOL_KEYS:
        if key in row:
            flag = _flag(row.get(key))
            if flag is True:
                return True
            if flag is False:
                clean = True
    for key in COMPLETE_BOOL_KEYS:
        if key in row:
            flag = _flag(row.get(key))
            if flag is False:
                return True
            if flag is True:
                clean = True
    for key in STATUS_KEYS:
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            lowered = value.strip().lower()
            if any(token in lowered for token in (
                "partial", "incomplete", "in_progress", "inprogress", "draft",
                "started", "abandon", "unfinished", "progress",
            )):
                return True
            if any(token in lowered for token in ("complete", "submitted", "finished", "done")):
                clean = True
    return False if clean else None


def _backup_survey_name(name):
    """True when the survey name marks it as a backup copy."""
    return bool(BACKUP_NAME_RE.search(str(name or "")))


def _survey_map(rows):
    mapping = {}
    for row in rows:
        survey_id = _row_survey_id(row) or _text(row.get("id")) or _text(row.get("_id"))
        name = _row_survey_name(row) or _text(row.get("name")) or _text(row.get("title"))
        if survey_id and name:
            mapping[survey_id] = name
    return mapping


def _setup_survey_for(surveys, survey_id, name):
    """The client setup entry for a submission, by survey id first then name."""
    if surveys is None:
        return None
    if survey_id:
        for entry in surveys:
            if entry["survey_id"] == survey_id:
                return entry
    if name:
        lowered = name.strip().lower()
        for entry in surveys:
            if entry["name"].strip().lower() == lowered:
                return entry
    return None


def _select_submissions(ctx, rows, window_start, now, now_s, surveys=None):
    prepared = []
    needs_map = False
    for row in rows:
        state = _row_partial_state(row)
        if state is True:
            continue
        direct_name = _row_survey_name(row)
        survey_id = _row_survey_id(row)
        if not direct_name:
            if not (surveys is not None and _setup_survey_for(surveys, survey_id, "")):
                if not survey_id:
                    if state is None:
                        return None, "survey name and status unreadable"
                    return None, "survey name unreadable"
                needs_map = True
        prepared.append((row, state))
    survey_map = {}
    if needs_map:
        survey_rows, why = _fetch_rows(ctx, SURVEYS_OP, SURVEY_LIST_KEYS)
        if survey_rows is None:
            return None, why
        survey_map = _survey_map(survey_rows)
    selected = []
    for row, state in prepared:
        survey_id = _row_survey_id(row)
        name = survey_map.get(survey_id) if survey_id and survey_id in survey_map else _row_survey_name(row)
        if surveys is not None:
            entry = _setup_survey_for(surveys, survey_id, name)
            if entry is None:
                continue
            if not name:
                name = entry["name"]
            mode = entry["mode"]
        else:
            # Legacy selection when no setup survey record was supplied.
            if not name:
                return None, "survey name unreadable"
            if not name.strip().startswith(SURVEY_PREFIX):
                continue
            if _backup_survey_name(name):
                continue
            mode = ""
        submitted = _row_submitted_time(row)
        if submitted is None:
            return None, "submission timestamp unreadable"
        if submitted < window_start or submitted > now:
            continue
        if state is None:
            return None, "submission status unreadable"
        contact_id = _row_contact_id(row)
        if not contact_id:
            return None, "submission contact unreadable"
        submission_id = _row_submission_id(row)
        invitation_id = ""
        for key in ("invitationId", "invitation_id"):
            invitation_id = _text(row.get(key))
            if invitation_id:
                break
        refs = _collect_refs(row)
        if submission_id:
            refs.add(submission_id)
        if invitation_id:
            refs.add(invitation_id)
        key_src = "submission:" + submission_id if submission_id else (
            "invitation:" + invitation_id + "|" + contact_id if invitation_id else
            "|".join([contact_id, survey_id, _fmt(submitted)])
        )
        key = hashlib.sha256(key_src.encode("utf-8")).hexdigest()[:32]
        selected.append({
            "key": key,
            "contact_id": contact_id,
            "survey_id": survey_id,
            "survey_name": name.strip(),
            "submission_id": submission_id,
            "invitation_id": invitation_id,
            "mode": mode,
            "time": submitted,
            "refs": refs,
        })
    selected.sort(key=lambda item: (item["time"], item["key"]))
    return selected, ""


def _job_identity(job):
    if job.get("job_id"):
        return job["job_id"]
    return "%s|%s" % (job.get("contact_id", ""), job["created_at"].isoformat())


def _prepare_jobs(jobs):
    for index, job in enumerate(jobs):
        job["_idx"] = index
        job["_jid"] = _job_identity(job)
        job["_refs"] = set(job.get("_refs") or ())
    return jobs


def _mode_compatible(sub, job):
    """A submission pairs only with a job of its own show when both name one."""
    sub_mode = sub.get("mode") or ""
    job_mode = job.get("mode") or ""
    return not sub_mode or not job_mode or sub_mode == job_mode


def _window_candidates(sub, by_contact, used):
    """Jobs of the same contact in the -1h/+24h window that belong to this show."""
    found = []
    if not sub.get("contact_id"):
        return found
    low = sub["time"] - ONE_HOUR
    high = sub["time"] + HOURS_24
    for job in by_contact.get(sub["contact_id"], ()):
        if job["_idx"] in used:
            continue
        if not (low <= job["created_at"] <= high):
            continue
        if not _mode_compatible(sub, job):
            continue
        found.append(job)
    return found


def _match_subs(subs, jobs, exclude=None, allow_window=True):
    excluded = set(exclude or ())
    contacts = set(item["contact_id"] for item in subs if item.get("contact_id"))
    usable = []
    for job in jobs:
        if job["_idx"] in excluded:
            continue
        refs = set(job.get("_refs") or ())
        if job.get("invitation_id"):
            refs.add(job["invitation_id"])
        if job.get("contact_id") in contacts:
            refs |= _ledger_refs_for_job(job)
        job["_refs"] = refs
        usable.append(job)
    ref_index = {}
    by_contact = {}
    for job in usable:
        for ref in job["_refs"]:
            ref_index.setdefault(ref, []).append(job)
        if job["contact_id"]:
            by_contact.setdefault(job["contact_id"], []).append(job)
    used = set()
    matched = []
    forced = set()
    order = sorted(range(len(subs)), key=lambda i: (subs[i]["time"], subs[i]["key"]))
    # First choice: an exact invitation or submission reference match.
    for index in order:
        sub = subs[index]
        exact = []
        for ref in sub.get("refs") or ():
            for job in ref_index.get(ref, ()):
                if job["_idx"] not in used and job not in exact:
                    exact.append(job)
        if len(exact) == 1:
            used.add(exact[0]["_idx"])
            matched.append((index, exact[0]))
        elif len(exact) > 1:
            forced.add(index)
    # Second choice: same contact, same show, within the window. Only a pair
    # that is each other's single candidate is matched, so one submission never
    # uses up the job another submission could also claim; anything competitive
    # stays ambiguous for a person to review.
    pending = [i for i in order if i not in forced and i not in {m[0] for m in matched}]
    if not allow_window:
        pending = []
    while pending:
        candidates = {}
        for index in pending:
            found = _window_candidates(subs[index], by_contact, used)
            if found:
                candidates[index] = found
        claimed = {}
        for index, found in candidates.items():
            for job in found:
                claimed.setdefault(job["_idx"], []).append(index)
        unique = [
            (index, found[0])
            for index, found in candidates.items()
            if len(found) == 1 and len(claimed.get(found[0]["_idx"], ())) == 1
        ]
        if not unique:
            break
        for index, job in unique:
            used.add(job["_idx"])
            matched.append((index, job))
            pending.remove(index)
    matched_index = set(index for index, _job in matched)
    missing = []
    ambiguous = []
    for index, sub in enumerate(subs):
        if index in matched_index:
            continue
        if index in forced:
            ambiguous.append(sub)
            continue
        had_candidate = False
        for ref in sub.get("refs") or ():
            if ref_index.get(ref):
                had_candidate = True
                break
        if not had_candidate and allow_window and _window_candidates(sub, by_contact, set()):
            had_candidate = True
        if had_candidate:
            ambiguous.append(sub)
        else:
            missing.append(sub)
    return matched, missing, ambiguous, used


def _observed_job_ids(sub, jobs):
    observed = set()
    for job in jobs:
        if job.get("contact_id") and job.get("contact_id") == sub.get("contact_id"):
            observed.add(job["_jid"])
        elif job.get("_refs") and (job["_refs"] & set(sub.get("refs") or ())):
            observed.add(job["_jid"])
    return sorted(observed)


def _make_case(sub, kind, now_s, prior_first_seen, observed_ids):
    return {
        "case_id": sub["key"],
        "kind": kind,
        "contact_id": sub.get("contact_id") or None,
        "survey_id": sub.get("survey_id") or None,
        "survey_name": sub.get("survey_name") or None,
        "mode": sub.get("mode") or None,
        "submission_id": sub.get("submission_id") or None,
        "invitation_id": sub.get("invitation_id") or None,
        "submitted_at": _fmt(sub["time"]) if sub.get("time") else None,
        "refs": sorted(sub.get("refs") or ()),
        "first_seen_at": prior_first_seen or now_s,
        "last_seen_at": now_s,
        "observed_job_ids": list(observed_ids),
    }


def _load_cases(path):
    if not os.path.isfile(path):
        return [], ""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return None, "open cases unreadable"
    if isinstance(data, dict) and isinstance(data.get("cases"), list):
        data = data["cases"]
    if not isinstance(data, list):
        return None, "open cases unreadable"
    return [item for item in data if isinstance(item, dict)], ""


def _old_case_sub(case):
    contact_id = _text(case.get("contact_id"))
    submitted = _parse_time(case.get("submitted_at"))
    refs = set()
    for item in case.get("refs") or []:
        if isinstance(item, str) and item.strip():
            refs.add(item.strip())
    for key in ("submission_id", "invitation_id"):
        value = _text(case.get(key))
        if value:
            refs.add(value)
    if not contact_id or submitted is None and not refs:
        return None
    if submitted is None:
        return None
    return {
        "key": _text(case.get("case_id")),
        "contact_id": contact_id,
        "survey_id": _text(case.get("survey_id")),
        "survey_name": _text(case.get("survey_name")),
        "mode": _text(case.get("mode")),
        "submission_id": _text(case.get("submission_id")),
        "invitation_id": _text(case.get("invitation_id")),
        "time": submitted,
        "refs": refs,
    }


def _prior_file_data(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _carry_forward(prior):
    last_success = prior.get("last_success") if isinstance(prior.get("last_success"), str) else None
    count = prior.get("last_confirmed_missing_count")
    if isinstance(count, bool):
        count = None
    elif isinstance(count, float) and count.is_integer():
        count = int(count)
    elif not isinstance(count, int):
        count = None
    return last_success, count


def _unknown_result(args, now_s, prior, reason):
    last_success, last_count = _carry_forward(prior)
    return {
        "checked": False,
        "status": "unknown",
        "window_days": args.days,
        "surveys": None,
        "jobs": None,
        "missing": [],
        "ambiguous": [],
        "last_attempt": now_s,
        "last_success": last_success,
        "coverage": "partial",
        "last_confirmed_missing_count": last_count,
        "stale_after_minutes": args.stale_after_minutes,
        "reason": str(reason or "check could not finish")[:160],
    }


def _success_result(args, now_s, survey_count, job_count, missing, ambiguous, open_case_count):
    missing_contacts = [item["contact_id"] for item in missing]
    ambiguous_contacts = [item["contact_id"] for item in ambiguous]
    problems = []
    if missing_contacts:
        problems.append("%d missing" % len(missing_contacts))
    if ambiguous_contacts:
        problems.append("%d ambiguous" % len(ambiguous_contacts))
    if open_case_count:
        problems.append("%d open cases" % open_case_count)
    if problems:
        status = "needs_attention"
        reason = "; ".join(problems)
    else:
        status = "healthy"
        reason = "checked %d survey(s); no missing jobs" % survey_count
    return {
        "checked": True,
        "status": status,
        "window_days": args.days,
        "surveys": survey_count,
        "jobs": job_count,
        "missing": missing_contacts,
        "ambiguous": ambiguous_contacts,
        "last_attempt": now_s,
        "last_success": now_s,
        "coverage": "full",
        "last_confirmed_missing_count": len(missing_contacts),
        "stale_after_minutes": args.stale_after_minutes,
        "reason": reason[:160],
    }


def _env_location():
    value = os.environ.get(LOCATION_ALIASES[0], "").strip().strip('"').strip("'")
    if value and value.lower() not in ("changeme", "change-me", "change_me", "none", "null"):
        return value
    return None


def _choose_location(env_location, db_locations):
    if not env_location:
        return None, "client location could not be determined"
    if db_locations and env_location not in db_locations:
        return None, "client location conflicts with job records"
    return env_location, ""


def _atomic_json(path, obj):
    directory = os.path.dirname(os.path.abspath(path))
    if directory and not os.path.isdir(directory):
        os.makedirs(directory, mode=0o700, exist_ok=True)
    tmp = path + ".tmp." + secrets.token_hex(6)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dir_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def _emit(result, as_json):
    if as_json:
        sys.stdout.write(json.dumps(result, separators=(",", ":")) + "\n")
    else:
        sys.stdout.write(
            "intake reconcile: checked=%s status=%s surveys=%s jobs=%s missing=%d ambiguous=%d reason=%s\n"
            % (
                result.get("checked"), result.get("status"), result.get("surveys"),
                result.get("jobs"), len(result.get("missing") or []),
                len(result.get("ambiguous") or []), result.get("reason"),
            )
        )


def _run(args, db_path, now, now_s, prior, cases_path, deadline):
    jobs, why = _read_db(db_path)
    if jobs is None:
        return _unknown_result(args, now_s, prior, why), None
    _source_env_names(LOCATION_ALIASES)
    env_location = _env_location()
    db_locations = sorted(set(job["location_id"] for job in jobs if job["location_id"]))
    location, why = _choose_location(env_location, db_locations)
    if location is None:
        return _unknown_result(args, now_s, prior, why), None
    prior_raw_cases, why = _load_cases(cases_path)
    if prior_raw_cases is None:
        return _unknown_result(args, now_s, prior, why), None
    surveys, why = _load_intake_surveys(_intake_surveys_path())
    if surveys is None:
        return _unknown_result(args, now_s, prior, why), None
    ctx, why = _make_ctx(location, deadline)
    if ctx is None:
        return _unknown_result(args, now_s, prior, why), None
    sub_rows, why = _fetch_rows(ctx, SUBMISSIONS_OP, SUBMISSION_LIST_KEYS)
    if sub_rows is None:
        return _unknown_result(args, now_s, prior, why), None
    window_start = now - dt.timedelta(days=args.days)
    submissions, why = _select_submissions(
        ctx, sub_rows, window_start, now, now_s, surveys=surveys
    )
    if submissions is None:
        return _unknown_result(args, now_s, prior, why), None
    _prepare_jobs(jobs)
    _matched, missing, ambiguous, used_jobs = _match_subs(submissions, jobs)
    current_keys = set(item["key"] for item in submissions)
    prior_by_key = {}
    malformed_prior = []
    for case in prior_raw_cases:
        key = case.get("case_id")
        if isinstance(key, str) and key:
            prior_by_key[key] = case
        else:
            malformed_prior.append(case)
    open_cases = []
    for item in missing:
        prior_case = prior_by_key.get(item["key"]) or {}
        first_seen = prior_case.get("first_seen_at") if isinstance(prior_case.get("first_seen_at"), str) else None
        open_cases.append(_make_case(
            item, "missing", now_s, first_seen, _observed_job_ids(item, jobs),
        ))
    for item in ambiguous:
        prior_case = prior_by_key.get(item["key"]) or {}
        first_seen = prior_case.get("first_seen_at") if isinstance(prior_case.get("first_seen_at"), str) else None
        observed_ids = _observed_job_ids(item, jobs)
        known = prior_case.get("observed_job_ids")
        if isinstance(known, list):
            observed_ids = sorted(set(observed_ids) | set(str(x) for x in known if x is not None))
        open_cases.append(_make_case(
            item, "ambiguous", now_s, first_seen, observed_ids,
        ))
    kept_old = []
    used_by_resolved_old = set()
    for case in prior_raw_cases:
        key = case.get("case_id")
        if isinstance(key, str) and key and key in current_keys:
            continue
        old_sub = _old_case_sub(case)
        if old_sub is not None and not old_sub["mode"]:
            # Cases saved before show binding carry no mode; derive it from the
            # client's setup record, and without one close on an exact reference only.
            entry = _setup_survey_for(surveys, old_sub["survey_id"], old_sub["survey_name"])
            if entry is not None:
                old_sub["mode"] = entry["mode"]
        resolved = False
        if old_sub is not None:
            observed = set(str(x) for x in (case.get("observed_job_ids") or []) if x is not None)
            excluded = set(used_jobs) | set(used_by_resolved_old)
            excluded |= set(job["_idx"] for job in jobs if job["_jid"] in observed)
            old_matched, _m, _a, old_used = _match_subs(
                [old_sub], jobs, exclude=excluded, allow_window=bool(old_sub["mode"]),
            )
            if old_matched:
                resolved = True
                used_by_resolved_old |= old_used
        if not resolved:
            kept_old.append(case)
    for case in malformed_prior:
        kept_old.append(case)
    combined_cases = open_cases + kept_old
    combined_cases.sort(key=lambda c: (
        str(c.get("first_seen_at") or ""), str(c.get("case_id") or ""),
    ))
    open_count = len(combined_cases)
    surveys_count = len(submissions)
    job_count = sum(
        1 for job in jobs
        if window_start - ONE_HOUR <= job["created_at"] <= now + HOURS_24
    )
    result = _success_result(
        args, now_s, surveys_count, job_count, missing, ambiguous, open_count,
    )
    return result, combined_cases


def main(argv=None):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("REFUSED: run as the node user, never root.", file=sys.stderr)
        return 3
    parser = argparse.ArgumentParser(description="Compare finished podcast surveys with episode jobs.")
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS)
    parser.add_argument("--stale-after-minutes", type=int, default=DEFAULT_STALE_MINUTES)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.days < 0 or args.stale_after_minutes < 0:
        parser.error("--days and --stale-after-minutes must be zero or more")
    db_path = _db_path()
    db_dir = os.path.dirname(os.path.abspath(db_path))
    result_path = os.path.join(db_dir, RESULT_NAME)
    cases_path = os.path.join(db_dir, CASES_NAME)
    now = _now_utc()
    now_s = _fmt(now)
    prior = _prior_file_data(result_path)
    deadline = time.monotonic() + MAX_RUNTIME_SECONDS
    result = None
    cases = None
    try:
        result, cases = _run(args, db_path, now, now_s, prior, cases_path, deadline)
    except Exception:
        result = _unknown_result(args, now_s, prior, "check failed")
        cases = None
    if cases is not None:
        try:
            _atomic_json(cases_path, cases)
        except Exception:
            print("warning: could not write open cases file", file=sys.stderr)
    try:
        _atomic_json(result_path, result)
    except Exception:
        print("warning: could not write result file", file=sys.stderr)
    _emit(result, args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())

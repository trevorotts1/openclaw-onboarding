"""F106's Figma link reader and HTTP client.

Source: ufa/studio/design_import/figma.py. Reads the paste link (one frame, or a whole
file to list its top frames) and speaks to Figma's REST API with the client's own
read-only token (`file_content:read`), kept in the host's secret store under
TOKEN_SETTING. The token is sent in the X-Figma-Token header to api.figma.com only:
API calls refuse redirects so it is never carried to another address, and it is never
put in a URL, a picture download, a record, a log or an error message.
The calls are the three of F106: the frame's layer tree (strict group), one rendered
PNG of the frame and its inside picture nodes (strict group) and the download links
for the pictures used inside the frame (next group). A 429 refusal is reported with
the time to try again and is never retried by this client. Picture bodies are read
up to 40 MB.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from ufa.core.contracts import records

TOKEN_SETTING = "FIGMA_ACCESS_TOKEN"
API_BASE = "https://api.figma.com/v1"
TIMEOUT_SECONDS = 30
RATE_LIMIT_DEFAULT_SECONDS = 60
MAX_BODY_BYTES = 40 * 1024 * 1024
FILE_KEY_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")
NODE_COLON_RE = re.compile(r"^[0-9]+:[0-9]+$")
NODE_DASH_RE = re.compile(r"^[0-9]+-[0-9]+$")


class LinkError(ValueError):
    """The pasted link is not a Figma frame link or a Figma file link."""


class FigmaError(Exception):
    """Figma refused the request or could not be reached; `code` maps to a Result failure."""

    def __init__(self, code, message, *, retry_at=None):
        super().__init__(message)
        self.code, self.message, self.retry_at = code, message, retry_at


def parse_figma_link(link):
    """One frame link or one file link; anything else raises LinkError with a plain reason."""
    if not isinstance(link, str) or not link.strip():
        raise LinkError("Paste a link to one Figma frame, or to a Figma file to see its top frames.")
    text = link.strip()
    if len(text) > 2048 or any(ch.isspace() for ch in text):
        raise LinkError("A Figma link is one address of at most 2048 characters with no spaces.")
    try:
        parts = urllib.parse.urlsplit(text)
        port = parts.port
    except ValueError:
        raise LinkError("That is not a link I can read.") from None
    if parts.scheme != "https":
        raise LinkError("A Figma link starts with https://.")
    if parts.username is not None or parts.password is not None:
        raise LinkError("A Figma link carries no user name or password.")
    host = (parts.hostname or "").lower()
    if host not in ("figma.com", "www.figma.com") or port not in (None, 443):
        raise LinkError("That is not a Figma link; paste one from figma.com.")
    segments = [segment for segment in parts.path.split("/") if segment]
    if len(segments) < 2 or len(segments) > 3:
        raise LinkError("That Figma link does not point to one design file.")
    kind, file_key = segments[0].lower(), segments[1]
    if kind not in ("design", "file"):
        raise LinkError("That Figma link is not a design file; paste a link to one frame or to a whole file.")
    if not FILE_KEY_RE.fullmatch(file_key):
        raise LinkError("That Figma link has no usable file key.")
    query = urllib.parse.parse_qs(parts.query, keep_blank_values=True)
    values = query.get("node-id")
    if not values:
        return {"kind": "file", "file_key": file_key}
    if len(values) != 1:
        raise LinkError("That Figma link names more than one frame; use a link to one frame.")
    raw = values[0].strip()
    if not raw:
        return {"kind": "file", "file_key": file_key}
    if NODE_COLON_RE.fullmatch(raw):
        node_id = raw
    elif NODE_DASH_RE.fullmatch(raw):
        node_id = raw.replace("-", ":", 1)
    else:
        raise LinkError("That Figma link's node-id is not a frame id such as 1-2.")
    return {"kind": "frame", "file_key": file_key, "node_id": node_id}


def token_from_host(host, name=TOKEN_SETTING):
    """The named setting's value, or None. The value is only ever handed back to the client."""
    try:
        getter = getattr(host, "setting", None)
        if callable(getter):
            value = getter(name)
        else:
            resolver = getattr(host, "settings_for_resolver", None)
            value = (resolver() or {}).get(name) if callable(resolver) else None
    except Exception:  # noqa: BLE001 - a host that cannot answer names no token
        return None
    return value.strip() if isinstance(value, str) and value.strip() else None


def _retry_at(headers, now):
    raw = ""
    for key, value in (headers or {}).items():
        if str(key).lower() == "retry-after":
            raw = str(value).strip()
            break
    if raw:
        if raw.isdigit():
            return records.time_text(now() + timedelta(seconds=int(raw)))
        try:
            moment = parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            moment = None
        if moment is not None:
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            return records.time_text(moment.astimezone(timezone.utc))
    return records.time_text(now() + timedelta(seconds=RATE_LIMIT_DEFAULT_SECONDS))


class FigmaClient:
    """Figma's REST API over one token lookup. `http` is injectable so tests never reach the service."""

    def __init__(self, token_lookup, *, base=API_BASE, http=None, now=None, timeout_seconds=TIMEOUT_SECONDS):
        self._token_lookup = token_lookup
        self.base = base.rstrip("/")
        self._http = http or _urllib_http
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.timeout_seconds = timeout_seconds
        self.api_calls = 0
        self.downloads = 0

    def linked(self):
        try:
            token = self._token_lookup() if callable(self._token_lookup) else self._token_lookup
        except Exception:  # noqa: BLE001 - a lookup that fails is not linked
            return False
        return isinstance(token, str) and bool(token.strip())

    def get_file_tree(self, file_key, node_id):
        return self._api(f"/files/{urllib.parse.quote(file_key, safe='')}/nodes", {"ids": node_id})

    def list_top_frames(self, file_key):
        return self._api(f"/files/{urllib.parse.quote(file_key, safe='')}", {"depth": "2"})

    def get_frame_image(self, file_key, node_ids):
        ids = node_ids if isinstance(node_ids, str) else ",".join(str(item) for item in node_ids)
        return self._api(f"/images/{urllib.parse.quote(file_key, safe='')}", {"ids": ids, "format": "png"})

    def get_image_fills(self, file_key):
        return self._api(f"/files/{urllib.parse.quote(file_key, safe='')}/images")

    def download(self, url):
        if not isinstance(url, str) or not url.lower().startswith("https://"):
            raise FigmaError("check_failed", "Figma returned a picture link that is not https.")
        self.downloads += 1
        status, headers, body = self._request(url, {"Accept": "image/*"})
        self._raise_for_status(status, headers, "Figma's picture link")
        if not body:
            raise FigmaError("check_failed", "Figma returned an empty picture.")
        return body

    def _api(self, path, query=None):
        token = self._token_lookup() if callable(self._token_lookup) else self._token_lookup
        if not isinstance(token, str) or not token.strip():
            raise FigmaError("not_linked", "Figma is not linked.")
        url = self.base + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        self.api_calls += 1
        status, headers, body = self._request(url, {"X-Figma-Token": token.strip(), "Accept": "application/json"})
        self._raise_for_status(status, headers, "Figma")
        try:
            answer = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise FigmaError("check_failed", "Figma's answer could not be read.") from None
        if not isinstance(answer, dict):
            raise FigmaError("check_failed", "Figma's answer was not an object.")
        return answer

    def _request(self, url, headers):
        try:
            return self._http("GET", url, dict(headers), self.timeout_seconds)
        except FigmaError:
            raise
        except Exception:  # noqa: BLE001 - a transport failure carries no header and no token
            raise FigmaError("unavailable", "Figma could not be reached.") from None

    def _raise_for_status(self, status, headers, what):
        code = int(status or 0)
        if 200 <= code < 300:
            return
        if code == 429:
            at = _retry_at(headers, self.now)
            raise FigmaError("rate_limited", f"{what} refused more calls for now; try again at {at}.", retry_at=at)
        if code in (401, 403):
            raise FigmaError("not_authorized", "Figma refused the token or this file's access.")
        if code == 404:
            raise FigmaError("not_found", "Figma did not find that file or frame.")
        if code >= 500:
            raise FigmaError("unavailable", "Figma is unavailable now.")
        raise FigmaError("provider_refused", f"{what} answered with status {code}.")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """An API call never follows a redirect, so the token never leaves api.figma.com."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _urllib_http(method, url, headers, timeout_seconds):
    request = urllib.request.Request(url, headers=dict(headers), method=method)
    opener = _OPENER.open if "X-Figma-Token" in headers else urllib.request.urlopen
    try:
        with opener(request, timeout=timeout_seconds) as response:
            body = response.read(MAX_BODY_BYTES + 1) or b""
            if len(body) > MAX_BODY_BYTES:
                raise FigmaError("check_failed", "Figma returned a picture that is too large to keep.")
            return response.getcode(), dict(response.headers.items()), body
    except urllib.error.HTTPError as exc:
        body = exc.read() if exc.fp is not None else b""
        return exc.code, dict(exc.headers.items()) if exc.headers is not None else {}, body or b""

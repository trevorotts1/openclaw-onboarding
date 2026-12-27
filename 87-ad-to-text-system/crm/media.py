"""Publish approved images in the verified campaign media folder."""
from __future__ import annotations

import hashlib
from pathlib import Path
import uuid

from .fence import fenced
from .highlevel import HighLevel, native_id
from .journal import InstallationBlocked, digest, open_journal
from .plan import FOLDER, https, identity

LIMIT = 25 * 1024 * 1024


def _unique(api, kind, name, parent=None):
    query = {
        "type": kind, "query": name, "fetchAll": "true", "sortBy": "name", "sortOrder": "asc",
        "altType": "location", "altId": api.location,
    }
    if parent:
        query["parentId"] = native_id(parent)
    rows = api.request("GET", "/medias/files", query=query).get("files")
    if not isinstance(rows, list):
        raise InstallationBlocked("Media list did not return an independently comparable inventory")
    matches = [row for row in rows if row.get("name") == name and not row.get("deleted")
               and row.get("parentId") in (("", None) if parent is None else (parent,))]
    if len(matches) > 1:
        raise InstallationBlocked("Media folder contains duplicate exact names")
    if not matches:
        return None
    row = matches[0]
    if row.get("altId") != api.location or row.get("altType") != "location":
        raise InstallationBlocked("Media object belongs to a different location")
    identifier = native_id(row.get("id") or row.get("_id") or row.get("fileId"))
    return {**row, "id": identifier}


def _folder(api, journal, name, parent=None):
    body = {"altId": api.location, "altType": "location", "name": name}
    if parent:
        body["parentId"] = parent

    def write(_key):
        created = api.request("POST", "/medias/folder", body=body)
        found = _unique(api, "folder", name, parent)
        if not found or created.get("altId") != api.location or created.get("name") != name:
            raise InstallationBlocked("Media folder create needs exact parent and location readback")
        return found["id"]

    return journal.apply("folder:" + name, body, write,
                         lambda _id, _key: _unique(api, "folder", name, parent), ())["id"]


def _image(file):
    with file.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise InstallationBlocked("Approved image exceeds the provider upload limit")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return data, "image/png", "png"
    if data.startswith(b"\xff\xd8\xff"):
        return data, "image/jpeg", "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return data, "image/webp", "webp"
    raise InstallationBlocked("Approved file is not a supported image")


@fenced
def upload_media(job, file: Path, journal: Path, *, recover_digest=None) -> str:
    scope = identity(job)
    if job.get("approvals", {}).get("crmWrites") is not True:
        raise InstallationBlocked("Media upload needs the frozen CRM write approval")
    data, mime, extension = _image(Path(file))
    checksum = hashlib.sha256(data).hexdigest()
    if recover_digest is not None and checksum != recover_digest:
        raise InstallationBlocked("Recover the exact original creative before resuming")
    api = HighLevel(scope["locationId"])
    campaign_scope = {key: value for key, value in scope.items() if key != "revision"}
    # One journal and lock for the location's shared media parent.
    location_state = Path(os_enforced_media_root(journal)) / digest({
        "company": scope["companyId"], "location": scope["locationId"]
    }) / "media.json"
    # After a lost response, read back the original journaled folders and file.
    # A missing operation is never permission to repeat a provider write.
    with open_journal(location_state, {"companyId": scope["companyId"], "locationId": scope["locationId"]},
                      reconcile_only=recover_digest is not None) as state:
        parent = ensure_media_folder(api, state, campaign_scope)
        name = "ats-" + checksum + "." + extension
        body = {"name": name, "parentId": parent, "sha256": checksum}

        def find(_id, _key):
            observed = _unique(api, "file", name, parent)
            if observed:
                if https(observed.get("url")).query:
                    raise InstallationBlocked("Media readback did not supply a reusable hosted image URL")
            return observed

        def write(_key):
            boundary = "ats" + uuid.uuid4().hex
            parts = [f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode()
                     for key, value in (("name", name), ("parentId", parent))]
            parts.extend((
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
                f"Content-Type: {mime}\r\n\r\n".encode(), data,
                f"\r\n--{boundary}--\r\n".encode(),
            ))
            result = api.request("POST", "/medias/upload-file",
                                 multipart=(b"".join(parts), "multipart/form-data; boundary=" + boundary))
            return native_id(result.get("fileId"))

        return state.apply("image:" + parent + ":" + checksum, body, write, find, ("url",))["url"]


def ensure_media_folder(api, state, scope):
    root = _folder(api, state, FOLDER)
    return _folder(api, state, "ZHC Campaign " + digest(scope)[:16], root)


def campaign_media_folder(job, journal, api):
    scope = identity(job)
    campaign_scope = {key: value for key, value in scope.items() if key != "revision"}
    location_scope = {key: scope[key] for key in ("companyId", "locationId")}
    location_state = Path(os_enforced_media_root(journal)) / digest({
        "company": scope["companyId"], "location": scope["locationId"]
    }) / "media.json"
    with open_journal(location_state, location_scope) as state:
        return ensure_media_folder(api, state, campaign_scope)


def os_enforced_media_root(journal):
    import os

    location_root = os.environ.get("AD_TO_TEXT_CRM_STATE_DIR")
    if location_root:
        root = Path(location_root)
        if not root.is_absolute():
            raise InstallationBlocked("CRM state directory must be an absolute path")
        return root
    raise InstallationBlocked(f"Set AD_TO_TEXT_CRM_STATE_DIR for shared media reconciliation ({Path(journal).name})")

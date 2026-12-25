#!/usr/bin/env python3
"""Child helper for F14: store one PNG in the client's Convert & Flow media library by API only.

Run by `library.py` through `Host.run_child` with the settings named `GOHIGHLEVEL_API_KEY` and
`GOHIGHLEVEL_LOCATION_ID`. Reads one JSON request on stdin and writes one JSON answer on stdout.
It borrows the canonical `06-ghl-install-pages/tools/ghl_media.py` folder-create, upload and
public-address check; it never drives a browser and never prints a setting value.
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def fail(code, message):
    print(json.dumps({"ok": False, "error_code": code, "error": str(message)[:240]}))
    return 1


def png_problem(data):
    if not data.startswith(PNG_MAGIC):
        return "is not a PNG picture"
    if len(data) < 24 or data[12:16] != b"IHDR":
        return "is not a complete PNG picture"
    if int.from_bytes(data[16:20], "big") < 1 or int.from_bytes(data[20:24], "big") < 1:
        return "is not a complete PNG picture"
    return None


def _load_ghl_media(tools_dir):
    tools = Path(tools_dir)
    module_path = tools / "ghl_media.py"
    if not module_path.is_file():
        raise RuntimeError("the shared ghl_media.py is not on this machine")
    if str(tools) not in sys.path:
        sys.path.insert(0, str(tools))
    spec = importlib.util.spec_from_file_location("_ufa_ghl_media", str(module_path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _image_evidence(data):
    if data[:8] != PNG_MAGIC or len(data) < 24 or data[12:16] != b"IHDR":
        return {"format": None, "decodes": False, "width": None, "height": None}
    width, height = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    return {"format": "png", "decodes": width > 0 and height > 0, "width": width, "height": height}


def check_link(url, timeout=30):
    """GET the returned public address and prove it serves a decodable PNG picture."""
    answer = {"live": False, "http": None, "bytes": 0, "content_type": None, "format": None,
              "decodes": False, "width": None, "height": None, "sha256": None}
    try:
        response = urllib.request.urlopen(urllib.request.Request(
            url, method="GET", headers={"User-Agent": "Mozilla/5.0"}), timeout=timeout)
    except urllib.error.HTTPError as exc:
        answer["http"] = int(getattr(exc, "code", 0) or 0)
        return answer
    except (urllib.error.URLError, OSError, ValueError):
        return answer
    try:
        code = int(response.getcode())
        headers = getattr(response, "headers", None)
        content_type = headers.get("Content-Type") if headers is not None else None
        body = response.read() or b""
    except (OSError, ValueError):
        return answer
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            close()
    evidence = _image_evidence(body)
    content_type = str(content_type).strip() if content_type else None
    answer.update(http=code, bytes=len(body), content_type=content_type,
                  format=evidence["format"], decodes=evidence["decodes"],
                  width=evidence["width"], height=evidence["height"],
                  sha256=hashlib.sha256(body).hexdigest() if body else None)
    answer["live"] = (200 <= code < 300 and len(body) > 0
                      and str(content_type or "").lower().startswith("image/") and evidence["decodes"] is True)
    return answer


def main():
    try:
        request = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return fail("invalid_input", "the media request is not JSON")
    if not isinstance(request, dict) or request.get("operation") != "store":
        return fail("invalid_input", "this helper only stores pictures")
    location_id = str(request.get("location_id") or "").strip()
    if not location_id:
        return fail("invalid_input", "location_id is required")
    pit = os.environ.get("GOHIGHLEVEL_API_KEY", "").strip()
    location = os.environ.get("GOHIGHLEVEL_LOCATION_ID", "").strip()
    if not pit:
        return fail("missing_setting", "GOHIGHLEVEL_API_KEY")
    if not location:
        return fail("missing_setting", "GOHIGHLEVEL_LOCATION_ID")
    if location != location_id:
        return fail("location_mismatch", "the media setting belongs to another location")
    try:
        data = base64.b64decode(str(request.get("image_b64") or ""), validate=True)
    except ValueError:
        return fail("invalid_input", "the picture bytes are not valid base64")
    actual = hashlib.sha256(data).hexdigest()
    if actual != request.get("sha256"):
        return fail("invalid_input", "the picture bytes do not match sha256")
    problem = png_problem(data)
    if problem:
        return fail("invalid_input", problem)
    try:
        ghl_media = _load_ghl_media(request.get("ghl_tools") or "")
    except Exception as exc:  # noqa: BLE001 - the reason is returned, never a secret
        return fail("unavailable", f"the shared media module could not load: {type(exc).__name__}")

    filename = Path(str(request.get("filename") or "picture.png")).name or "picture.png"
    suffix = Path(filename).suffix or ".png"
    temp_path = None
    try:
        fd, temp_path = tempfile.mkstemp(prefix=".ufa-media-", suffix=suffix, dir=os.getcwd())
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        folder_name = str(request.get("folder_name") or "UFA pictures")[:120]
        upload_name = str(request.get("name") or f"{actual[:12]}{suffix}")[:240]
        folder_id, folder_mode = None, "root"
        try:
            folder = ghl_media.create_media_folder(folder_name, location_id, pit)
            if isinstance(folder, dict) and folder.get("folderId"):
                folder_id, folder_mode = folder["folderId"], "folders"
        except Exception:  # noqa: BLE001 - an older plan keeps the documented root fallback
            folder_id, folder_mode = None, "root"
        if folder_mode == "root":
            try:
                upload_name = f"{ghl_media.media_folder_name_prefix(folder_name)}{upload_name}"[:300]
            except ValueError:
                pass
        try:
            result = ghl_media.upload_media(temp_path, location_id, upload_name, pit, parent_id=folder_id)
        except Exception as exc:  # noqa: BLE001 - provider errors are reported, never fabricated
            detail = str(exc).replace(str(temp_path), filename).replace(str(os.getcwd()), ".")
            return fail("provider_refused", detail[:240])
        file_id = str(result.get("fileId") or "")
        url = str(result.get("url") or "")
        if not file_id or not url:
            return fail("provider_refused", "Convert & Flow returned no media id or public address")
        print(json.dumps({
            "ok": True, "fileId": file_id, "url": url, "http": result.get("http"),
            "name": upload_name,
            "folder": {"id": folder_id, "name": folder_name, "mode": folder_mode},
            "liveness": check_link(url),
        }))
        return 0
    except OSError:
        return fail("unavailable", "a working file could not be written for the upload")
    finally:
        if temp_path:
            try:
                os.unlink(temp_path)
            except OSError:
                pass


if __name__ == "__main__":
    try:
        code = main()
    except Exception as exc:  # noqa: BLE001 - always answer with JSON, never a traceback or a value
        code = fail("unavailable", f"the media helper failed: {type(exc).__name__}")
    sys.exit(code)

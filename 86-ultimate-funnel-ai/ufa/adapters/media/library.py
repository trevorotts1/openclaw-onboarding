"""F14: quality and media library. The `media` module for the `picture.store` action.

Entry point: `Media.handle(command)`. Source: `ufa/adapters/media/library.py`.
Output: a checked Result whose `details.picture` and `pictures` carry the same media-library
reference (stored file, its digest, the Convert & Flow media id and public address), plus one
`stored_record` of kind `media_upload` holding the image QC decision, digest, usage rights and
placement. The creative the picture was made for carries the same reference as its `image`.
Failure paths: a binding or media account of another client, invalid usage rights or placement, a missing or non-independent review, an automatic failure, a misspelled overlay, a
stale digest, a broken returned link, a provider refusal, and an unknown upload answer.

Uploads go by API only, through the canonical `06-ghl-install-pages/tools/ghl_media.py` run by
`media_upload.py`; no browser path exists here. `media_review.py` commissions the independent
vision review through the host's reviewer model connection (never the picture's own model).
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NotAvailable, Refusal

from . import quality

RECORD_KIND = "media_upload"
ORDER_KIND = "picture_job"  # F13's record of one ordered picture
REVIEW_SCRIPT = "media_review.py"
UPLOAD_SCRIPT = "media_upload.py"
UPLOAD_SETTINGS = ("GOHIGHLEVEL_API_KEY", "GOHIGHLEVEL_LOCATION_ID")
REVIEW_TIMEOUT_SECONDS = 240
UPLOAD_TIMEOUT_SECONDS = 300
DEFAULT_RECOVERY = {
    "invalid_input": "Correct the picture's details and send a new request.",
    "not_authorized": "Use the binding and media location that belong to this client.",
    "missing_prerequisite": "Provide what is missing and send the request again.",
    "check_failed": "Fix what the check found and send a new request.",
    "unavailable": "Make the named setting or skill available and send the request again.",
    "provider_refused": "Read what Convert & Flow says and send a new request.",
    "conflict": "Read the present record before changing it.",
    "unknown_outcome": "Read the provider before anything is sent again.",
}


def _line(text) -> str:
    clean = " ".join(str(text or "").split())
    if not clean:
        return "No details."
    return clean if len(clean) <= 300 else clean[:297].rstrip() + "..."


class _Stop(Exception):
    def __init__(self, state, failure_code, retry, recovery_action, message):
        super().__init__(message)
        self.state, self.failure_code, self.retry = state, failure_code, retry
        self.recovery_action, self.message = recovery_action, message


def _stop(failure_code, message, *, state="refused", retry="never", recovery=None):
    if state == "unknown":
        failure_code = failure_code or "unknown_outcome"
        retry = retry or "after_reconcile"
    recovery = recovery or DEFAULT_RECOVERY.get(failure_code, "Read the result and send a new request.")
    return _Stop(state, failure_code, retry, recovery, message)


def _payload(child):
    text = (child.get("output") or "").strip() if isinstance(child, dict) else ""
    try:
        return json.loads(text) if text else None
    except ValueError:
        return None


def _id_ok(value) -> bool:
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/id"}, "common.json")


def _https_ok(value) -> bool:
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/https_url"}, "common.json")


def _picture_ref_problems(ref):
    schema, file = validate.resolve("#/$defs/picture_ref", "common.json")
    return [str(problem) for problem in validate.problems(ref, schema, file, "picture")]


class Media:
    """The media-library module behind the frozen `media` interface."""

    module = "media"

    def __init__(self, *, host, store, access, models, now=None, producer_session=None):
        self.host, self.store, self.access, self.models = host, store, access, models
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.producer_session = producer_session

    def handle(self, command):
        records.check("command", command)
        at = records.time_text(self.now())
        if command["action"] != "picture.store":
            return records.result_for(command, "refused", "This is not something the media library can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        try:
            return self._store_picture(command, at)
        except _Stop as stop:
            return records.result_for(command, stop.state, _line(stop.message), at, failure_code=stop.failure_code,
                                      retry=stop.retry, recovery_action=_line(stop.recovery_action))

    # ---- the one flow -----------------------------------------------------------------------------
    def _store_picture(self, command, at):
        client_id, run_id, location_id = command["client_id"], command["run_id"], command["location_id"]
        inputs = command["inputs"]
        self._require_binding(command)
        rights_problem = quality.rights_problem(inputs["usage_rights"], inputs["placement"])
        if rights_problem:
            raise _stop("invalid_input", f"Usage rights refused: {rights_problem}.")
        try:
            data = self.host.fetch_file(client_id, run_id, inputs["file"])
        except (NotAvailable, Refusal) as exc:
            raise _stop("invalid_input", f"The picture file is not in this client's own campaign folder: {exc}")
        if not isinstance(data, (bytes, bytearray)):
            raise _stop("invalid_input", "The picture file could not be read as bytes.")
        data = bytes(data)
        image_problem = quality.png_problem(data)
        if image_problem:
            raise _stop("invalid_input", f"The picture file {inputs['file']!r} {image_problem}.")
        actual = quality.digest(data)
        digest_problem = quality.digest_problem(inputs["sha256"], actual)
        if digest_problem:
            raise _stop("check_failed", f"File digest refused: {digest_problem}.",
                        retry="after_fresh_diff", recovery="Hash the picture again and send its real digest.")
        orders = [job["body"] for job in self.store.find(client_id, ORDER_KIND, run_id=run_id) if job["body"].get("sha256") == actual]
        creative_id = command["target"]["id"] if command["target"]["kind"] == "creative" else orders[0]["creative_id"] if orders else None
        expected_overlay = self._expected_overlay(command, actual, creative_id, orders)

        existing = self._existing_upload(client_id, location_id, actual, inputs["placement"], inputs["usage_rights"])
        if existing is not None:
            return self._from_existing(command, existing, expected_overlay, creative_id, at)

        skill = self.host.skill_folder(6)
        if not skill:
            raise _stop("missing_prerequisite", "Skill 6, which holds the Convert & Flow media API, is not on this machine.")
        folder = self._run_folder(client_id, run_id)
        reviewer_conn, producer_model = self._reviewer_connection()
        image_qc = self._review(command, inputs, data, actual, expected_overlay, reviewer_conn, producer_model, folder)

        run_slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(run_id)).strip("-") or "run"
        folder_name = _line(f"UFA {run_slug}")[:120]
        upload_name = f"{run_slug}__{actual[:12]}{Path(inputs['file']).suffix or '.png'}"[:240]
        request = {
            "operation": "store",
            "file": inputs["file"],
            "filename": Path(inputs["file"]).name,
            "sha256": actual,
            "image_b64": base64.b64encode(data).decode("ascii"),
            "mime": "image/png",
            "location_id": location_id,
            "folder_name": folder_name,
            "name": upload_name,
            "ghl_tools": str(Path(skill) / "tools"),
        }
        child = self._run_child(UPLOAD_SCRIPT, UPLOAD_SETTINGS, folder, request, UPLOAD_TIMEOUT_SECONDS)
        result = self._read_upload(child, command, inputs, actual, image_qc, at)
        picture, folder_info, media_info, liveness = result["picture"], result["folder"], result["media"], result["liveness"]
        checked_by = image_qc["reviewer_session"]
        body = self._body(command, inputs, actual, "complete", picture, checked_by, folder_info, media_info, liveness, image_qc, at)
        try:
            with self.store.transaction(client_id):
                self._put_record(command, body)
                creative = self._put_on_creative(command, creative_id, picture)
        except (records.ContractError, Refusal, ValueError) as exc:
            raise _stop("unknown_outcome", f"The picture was uploaded but its media record could not be kept: {exc}",
                        state="unknown", retry="after_reconcile",
                        recovery="Read the client's media library before anything is sent again.")
        return self._done(command, picture, checked_by, at, "Stored the picture in this client's media library.", creative)

    # ---- checks -------------------------------------------------------------------------------------
    def _require_binding(self, command):
        try:
            binding = self.access.binding(command["client_id"], command["binding_id"])
        except (NotAvailable, Refusal) as exc:
            raise _stop("not_authorized", f"The client's binding could not be read: {exc}")
        if not binding:
            raise _stop("not_authorized", "No binding exists for this client and binding id.")
        if (binding.get("client_id"), binding.get("workspace_id"), binding.get("location_id"), binding.get("binding_id")) != (
                command["client_id"], command["workspace_id"], command["location_id"], command["binding_id"]):
            raise _stop("not_authorized", "The binding belongs to another client, workspace or location.")
        return binding

    def _expected_overlay(self, command, actual, creative_id, orders):
        """Exact words the picture must carry, from its Creative record when one owns it."""
        client_id, run_id = command["client_id"], command["run_id"]
        if creative_id:
            creative = self.store.get(client_id, "creative", creative_id)
            if not creative or creative["run_id"] != run_id:
                raise _stop("missing_prerequisite", "The creative this picture belongs to is not stored for this client's campaign.")
            image = creative.get("image")
            made_for_it = any(order["creative_id"] == creative_id for order in orders)  # a newer picture may take the old one's place
            if isinstance(image, dict) and image.get("sha256") != actual and not made_for_it:
                raise _stop("check_failed", "This picture does not match the digest stored on the creative.",
                            retry="after_fresh_diff", recovery="Use the picture made for this creative.")
            return creative["overlay"]
        matches = [creative for creative in self.store.find(client_id, "creative", run_id=run_id)
                   if creative.get("overlay") and (creative.get("image") is None
                                                   or (isinstance(creative.get("image"), dict)
                                                       and creative["image"].get("sha256") == actual))]
        overlays = {creative["overlay"] for creative in matches}
        if len(overlays) > 1:
            raise _stop("conflict", "More than one creative in this campaign has different overlay words, so the overlay cannot be checked.",
                        recovery="Name the creative as the command's target.")
        return next(iter(overlays)) if overlays else None

    def _existing_upload(self, client_id, location_id, sha256, placement, usage_rights):
        for record in self.store.find(client_id, RECORD_KIND):
            body = record.get("body") or {}
            if (body.get("location_id") == location_id and body.get("sha256") == sha256
                    and body.get("placement") == placement and body.get("usage_rights") == usage_rights):
                return record
        return None

    def _from_existing(self, command, record, expected_overlay, creative_id, at):
        body, qc = record.get("body") or {}, (record.get("body") or {}).get("image_qc") or {}
        if body.get("state") != "complete":
            raise _stop("unknown_outcome", "This picture was sent to the media library before and its answer is not confirmed.",
                        state="unknown", retry="after_reconcile",
                        recovery="Read the client's media library before anything is sent again.")
        picture = body.get("picture")
        if expected_overlay is not None and qc.get("overlay_seen") != expected_overlay:
            raise _stop("check_failed", "The stored picture does not carry the creative's exact overlay words.",
                        retry="after_fresh_diff", recovery="Render the picture with the exact overlay words and send it again.")
        if not isinstance(picture, dict) or picture.get("sha256") != body.get("sha256"):
            raise _stop("conflict", "The stored media record does not hold a usable picture reference.")
        problems = _picture_ref_problems(picture)
        if problems:
            raise _stop("conflict", "The stored picture reference is not valid: " + "; ".join(problems[:2]))
        checked_by = body.get("checked_by") or qc.get("reviewer_session")
        if not _id_ok(checked_by):
            raise _stop("conflict", "The stored media record names no valid reviewer.")
        creative = self._put_on_creative(command, creative_id, picture)
        return self._done(command, picture, checked_by, at, "The picture is already in this client's media library.", creative)

    # ---- the independent vision review ----------------------------------------------------------------
    def _reviewer_connection(self):
        producer_model = None
        try:
            producer = self.models.connection("writer")
            if isinstance(producer, dict) and isinstance(producer.get("model"), str):
                producer_model = producer["model"]
        except (NotAvailable, Refusal, records.ContractError):
            producer_model = None
        try:
            conn = records.check_shape("model_connection", self.models.connection("reviewer", avoid_model=producer_model))
        except NotAvailable as exc:
            raise _stop("missing_prerequisite", f"No independent vision reviewer is available: {exc}",
                        retry="same_request", recovery="Set a reviewer model that is not the picture's model and send the request again.")
        except records.ContractError as exc:
            raise _stop("missing_prerequisite", f"No usable reviewer connection: {exc}", retry="same_request")
        if conn["wire_format"] != "openai_chat":
            raise _stop("unavailable", f"The reviewer uses wire format {conn['wire_format']!r}, which this adapter cannot call.",
                        retry="same_request", recovery="Use a reviewer connection with the openai_chat wire format.")
        if producer_model is not None and conn["model"] == producer_model:
            raise _stop("missing_prerequisite", "The only reviewer model is the picture's own model.", retry="same_request")
        return conn, producer_model

    def _review(self, command, inputs, data, actual, expected_overlay, conn, producer_model, folder):
        settings = [conn["key_name"]] if conn.get("key_name") else []
        request = {
            "operation": "review",
            "file": inputs["file"],
            "sha256": actual,
            "image_b64": base64.b64encode(data).decode("ascii"),
            "mime": "image/png",
            "placement": inputs["placement"],
            "usage_rights": inputs["usage_rights"],
            "expected_overlay": expected_overlay,
            "address": conn["address"],
            "model": conn["model"],
            "wire_format": conn["wire_format"],
            "key_env": conn.get("key_name"),
            "author_model": producer_model,
            "author_session": self.producer_session,
        }
        child = self._run_child(REVIEW_SCRIPT, settings, folder, request, REVIEW_TIMEOUT_SECONDS)
        if child.get("timed_out"):
            raise _stop("unknown_outcome", "The vision reviewer did not answer; nothing was uploaded.",
                        state="unknown", retry="after_reconcile")
        payload = _payload(child)
        if child.get("exit_code") != 0:
            code = str(payload.get("error_code") or "") if isinstance(payload, dict) else ""
            detail = _line((payload or {}).get("error") if isinstance(payload, dict) else (child.get("error_output") or "no reason given"))
            if code in ("review_unavailable", "invalid_response", "no_review"):
                raise _stop("missing_prerequisite", f"Missing independent vision review: {detail}.",
                            retry="same_request", recovery="Run the independent vision review with a reviewer model that can see pictures, then send the request again.")
            if code in ("missing_setting", "unavailable"):
                raise _stop("unavailable", f"The vision reviewer is not available: {detail}", retry="same_request")
            raise _stop("provider_refused", f"The vision reviewer refused the picture: {detail}.",
                        state="failed", retry="same_request", recovery="Read what the reviewer says and send a new request.")
        missing, failed = quality.review_problems(
            payload, sha256=actual, expected_overlay=expected_overlay,
            reviewer_model=conn["model"], producer_model=producer_model)
        if missing:
            raise _stop("missing_prerequisite", "Missing independent vision review: " + "; ".join(missing) + ".",
                        retry="same_request", recovery="Run the independent vision review for these exact bytes first.")
        if failed:
            raise _stop("check_failed", "Image review refused: " + "; ".join(failed[:3]) + ".",
                        retry="after_fresh_diff", recovery="Fix what the review found and render or review the picture again.")
        scores = payload.get("scores") if isinstance(payload.get("scores"), dict) else {}
        try:
            json.dumps(scores, allow_nan=False)
        except (TypeError, ValueError):
            scores = {}
        return {
            "decision": "pass",
            "pass": True,
            "average": payload["average"],
            "triggered_autofails": list(payload["triggered_autofails"]),
            "overlay_expected": expected_overlay,
            "overlay_seen": payload["overlay_seen"],
            "review_id": payload["review_id"],
            "reviewer_session": payload["reviewer_session"],
            "reviewer_model": payload["reviewer_model"],
            "author_model": payload.get("author_model", producer_model),
            "author_session": payload.get("author_session", self.producer_session),
            "independent_review": True,
            "reviewed_sha256": payload["reviewed_sha256"],
            "scores": scores,
        }

    # ---- the API-only upload and its link check -------------------------------------------------------
    def _read_upload(self, child, command, inputs, actual, image_qc, at):
        if child.get("timed_out"):
            self._remember_unverified(command, inputs, actual, image_qc, {}, {}, {"live": False, "reason": "timed_out"}, at)
            raise _stop("unknown_outcome", "The upload was sent and no answer came back; read the media library before sending it again.",
                        state="unknown", retry="after_reconcile",
                        recovery="Read the client's media library before anything is sent again.")
        payload = _payload(child)
        if child.get("exit_code") != 0 or not isinstance(payload, dict) or payload.get("ok") is not True:
            code = str(payload.get("error_code") or "") if isinstance(payload, dict) else ""
            detail = _line((payload or {}).get("error") if isinstance(payload, dict)
                           else (child.get("error_output") or child.get("output") or "no reason given"))
            if code == "location_mismatch":
                raise _stop("not_authorized", "The media account on this machine belongs to another location, not this client's.",
                            recovery="Use the client's own Convert & Flow location.")
            if code == "missing_setting":
                raise _stop("unavailable", f"A named media setting is missing: {detail}", retry="same_request")
            if code == "unavailable":
                raise _stop("unavailable", f"The media upload is not available: {detail}", retry="same_request")
            if child.get("exit_code") == 0:
                self._remember_unverified(command, inputs, actual, image_qc, {}, {}, {"live": False, "reason": "unreadable_answer"}, at)
                raise _stop("unknown_outcome", "The upload returned an answer that could not be read; read the media library before sending it again.",
                            state="unknown", retry="after_reconcile",
                            recovery="Read the client's media library before anything is sent again.")
            raise _stop("provider_refused", f"Convert & Flow refused the picture: {detail}.",
                        state="failed", retry="same_request", recovery="Read what Convert & Flow says and send a new request.")

        folder_info = payload.get("folder") if isinstance(payload.get("folder"), dict) else {}
        media_info = {"file_id": str(payload.get("fileId") or ""), "url": str(payload.get("url") or ""),
                      "http": payload.get("http"), "name": str(payload.get("name") or "")}
        liveness = payload.get("liveness") if isinstance(payload.get("liveness"), dict) else {}
        problems = []
        if not _id_ok(media_info["file_id"]):
            problems.append("the media id is not usable")
        if not _https_ok(media_info["url"]):
            problems.append("the media address is not an https address")
        mode = folder_info.get("mode")
        if mode not in ("folders", "root"):
            problems.append("the media folder mode is not known")
        elif mode == "folders" and not _id_ok(folder_info.get("id")):
            problems.append("the media folder id is not usable")
        elif mode == "root" and folder_info.get("id") not in (None, "root") and not _id_ok(folder_info.get("id")):
            problems.append("the media folder id is not usable")
        live_ok = (liveness.get("live") is True and isinstance(liveness.get("http"), int)
                   and 200 <= liveness["http"] < 300 and liveness.get("decodes") is True
                   and str(liveness.get("content_type") or "").lower().startswith("image/")
                   and liveness.get("sha256") == actual)
        if not live_ok:
            problems.append("the media address did not return a live picture")
        if problems:
            self._remember_unverified(command, inputs, actual, image_qc, folder_info, media_info, liveness, at)
            raise _stop("check_failed", "Convert & Flow returned a media reference that could not be verified: " + "; ".join(problems[:2]) + ".",
                        state="failed", retry="after_reconcile",
                        recovery="Read the client's media library before sending the picture again.")
        picture = {"media_id": media_info["file_id"], "file": inputs["file"], "sha256": actual, "address": media_info["url"]}
        ref_problems = _picture_ref_problems(picture)
        if ref_problems:
            self._remember_unverified(command, inputs, actual, image_qc, folder_info, media_info, liveness, at)
            raise _stop("check_failed", "The picture reference is not valid: " + "; ".join(ref_problems[:2]) + ".",
                        state="failed", retry="after_reconcile",
                        recovery="Read the client's media library before sending the picture again.")
        return {"picture": picture, "folder": folder_info, "media": media_info, "liveness": liveness}

    def _run_folder(self, client_id, run_id):
        try:
            return self.host.run_folder(client_id, run_id)
        except (NotAvailable, Refusal, OSError) as exc:
            raise _stop("unavailable", f"This campaign's folder could not be opened: {exc}", retry="same_request")

    def _run_child(self, script_name, settings, folder, request, timeout_seconds):
        script = str(Path(__file__).resolve().with_name(script_name))
        try:
            return self.host.run_child([sys.executable, script], settings=list(settings), folder=folder,
                                       input_text=json.dumps(request), timeout_seconds=timeout_seconds)
        except NotAvailable as exc:
            raise _stop("unavailable", f"A named setting is missing for {script_name}: {exc}", retry="same_request")
        except Refusal as exc:
            raise _stop("unavailable", f"The media helper could not start: {exc}", retry="same_request")

    # ---- the one stored record ------------------------------------------------------------------------
    def _body(self, command, inputs, actual, state, picture, checked_by, folder, media, liveness, image_qc, at):
        return {
            "schema": "ufa-media-upload/v1",
            "state": state,
            "location_id": command["location_id"],
            "sha256": actual,
            "file": inputs["file"],
            "usage_rights": inputs["usage_rights"],
            "placement": inputs["placement"],
            "transport": "api",
            "picture": picture,
            "checked_by": checked_by,
            "folder": {"mode": folder.get("mode"), "id": folder.get("id"), "name": folder.get("name")},
            "media": media,
            "liveness": liveness,
            "image_qc": image_qc,
            "stored_at": at,
        }

    def _put_record(self, command, body):
        key = records.canonical([command["client_id"], command["location_id"], body["sha256"],
                                 body["placement"], body["usage_rights"]])
        record_id = "media-upload-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
        record = records.new("stored_record", client_id=command["client_id"], workspace_id=command["workspace_id"],
                             location_id=command["location_id"], run_id=command["run_id"], kind=RECORD_KIND,
                             record_id=record_id, revision=1, body=body)
        with self.store.transaction(command["client_id"]):
            return self.store.put(RECORD_KIND, record)

    def _put_on_creative(self, command, creative_id, picture):
        """The creative carries its stored picture from here on: the ad drafts, the ad mix and the page brief read it there."""
        if not creative_id:
            return None
        with self.store.transaction(command["client_id"]):
            creative = self.store.get(command["client_id"], "creative", creative_id)
            if creative["image"] and creative["image"]["sha256"] == picture["sha256"]:
                return creative
            return self.store.put("creative", {**creative, "revision": creative["revision"] + 1, "image": picture})

    def _remember_unverified(self, command, inputs, actual, image_qc, folder, media, liveness, at):
        body = self._body(command, inputs, actual, "unverified", None, image_qc["reviewer_session"],
                          folder, media, liveness, image_qc, at)
        try:
            self._put_record(command, body)
        except (records.ContractError, Refusal, ValueError):
            pass  # best effort: the unknown Result still stops a resend

    def _done(self, command, picture, checked_by, at, message, creative):
        return records.result_for(command, "done", _line(message), at,
                                  details={"picture": picture, "checked_by": checked_by},
                                  pictures=[picture], object_refs=[{"kind": "picture", "id": picture["media_id"]}, *(
                                      [{"kind": "creative", "id": creative["creative_id"], "revision": creative["revision"]}] if creative else [])])

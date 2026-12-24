"""Resolve an approved public photo locally. Only Command Center requests a template."""
import base64
import json

from connection import post
from crm.plan import https
from crm.journal import digest, write_json


def approved_photo(job, folder, upload):
    answers = job["answers"]
    design = answers["style"]
    if design not in ("3", "6", "7"):
        # In particular, never open or upload a private design reference.
        return ""
    if not job.get("asset"):
        if design == "7" and not answers.get("assetId"):
            return ""
        raise RuntimeError("Missing approved page photo")
    if not answers.get("assetId"):
        raise RuntimeError("Unbound page photo")
    asset = folder / "approved.webp"
    asset.write_bytes(base64.b64decode(job["asset"], validate=True))
    url = upload(job, asset, folder / "crm.json")
    if https(url).query:
        raise RuntimeError("The page needs a reusable public media URL")
    return url


def render(job, folder, upload):
    if job["command"] != "install" or job.get("adoptionOnly") or job["bindings"].get("imported"):
        raise RuntimeError("A reviewed installation must use its saved page")
    photo_url = approved_photo(job, folder, upload)
    # The writer signs this small request for its own Command Center. Never send
    # a job, source image, custom mockup or provider credentials to the renderer.
    # Reconcile the existing upload through its journal on each attempt.
    # A replacement URL requires review even for the same CRM file identity.
    receipt = folder / "page-photo.json"
    expected = {"runId": job["runId"], "planDigest": job["planDigest"],
                "photoDigest": digest([job["answers"].get("assetId"), photo_url])}
    if receipt.exists():
        if json.loads(receipt.read_text()) != expected:
            raise RuntimeError("The hosted photo changed during the approved run")
    else:
        write_json(receipt, expected)
    response = post("render", {"runId": job["runId"], "fence": job["fence"], "photoUrl": photo_url})
    fragment = response.get("fragment") if isinstance(response, dict) else None
    if not isinstance(fragment, str) or not fragment.strip() or len(fragment.encode("utf-8")) > 1024 * 1024:
        raise RuntimeError("The central template service did not return a usable page")
    return fragment

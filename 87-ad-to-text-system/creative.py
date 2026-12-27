"""Skill 48's four-ad profile for an approved Ad to Text revision."""

from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from connection import post

MODEL = "gpt-image-2-6/sunburst-text-to-image"
ART_LIMIT = 10 * 1024 * 1024
VARIANTS = {
    "A": (1920, "Have a question?", "Show the real decision the customer is facing. Frame a close view of hands comparing two unlabeled options and leave the upper third clear."),
    "B": (1920, "See how it works", "Use a documentary scene showing the customer preparing to take the first step. Place the main subject on the lower right with strong separation from the background."),
    "C": (1080, "Ask before you decide", "Use an editorial still life of a real object associated with the offer. Give the left side visual weight and reserve a quiet column on the right."),
    "D": (1080, "Start with a text", "Use a close, warm invitation. Favor a simple foreground detail with room across the top, distinct from the other three scenes."),
}


class CreativeBlocked(RuntimeError):
    """A recoverable campaign hold with no provider payload in the message."""


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _write(path: Path, value: dict | list) -> None:
    staging = path.with_suffix(".tmp")
    with staging.open("w", encoding="utf-8") as output:
        json.dump(value, output, ensure_ascii=False, indent=2)
        output.flush()
        os.fsync(output.fileno())
    os.replace(staging, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _https(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise CreativeBlocked("The creative requires a verified HTTPS destination.")
    return value


def _page_url(job: dict, variant: str) -> str:
    page = job.get("url")
    if not page:
        a = job["answers"]
        page = f"https://{a['domain']}{a['path']}"
    url = urlsplit(_https(page))
    query = [(k, v) for k, v in parse_qsl(url.query) if k not in {"creative", "revision"}]
    query.extend([("creative", variant), ("revision", str(job["revision"]))])
    return urlunsplit((url.scheme, url.netloc, url.path, urlencode(query), ""))


def creative_plan(job: dict) -> list[dict]:
    """Deterministic concepts and copy from the approved plan facts."""
    answers = job["answers"]
    offer, facts, audience = (answers.get(key, "").strip() for key in ("offer", "facts", "audience"))
    if not offer or not facts or not audience:
        raise CreativeBlocked("Approve the offer, audience and supporting facts before making ads.")

    openings = {
        "A": f"Have a question about {offer}? Start by asking the team what you need to know.",
        "B": f"Considering {offer}? Here is what the team can tell you before you choose your next step.",
        "C": f"Still deciding on {offer}? Bring the question you want answered.",
        "D": f"Ready to ask about {offer}? A text is an easy place to start.",
    }
    return [
        {
            "variant": variant,
            "width": 1080,
            "height": height,
            "headline": headline,
            "body": f"{openings[variant]}\n\n{facts}\n\nOpen the link and tap Text Me Now to ask your question.",
            "prompt": (
                f"Create one original ad photograph for {audience} considering {offer}. "
                f"Approved context, for visual reference only: {facts}. {direction} "
                f"Compose for a {1080}:{height} canvas. Keep a quiet centered safe area, readable "
                "on a phone, with deliberate color and an uncluttered silhouette. Use credible "
                "lighting, anatomically natural people when shown, and quiet backgrounds. Avoid "
                "celebrity likeness, private photos, trademarks, simulated interface controls, "
                "stock watermarks, fabricated customer results, prices, logos or any printed copy."
            ),
        }
        for variant, (height, headline, direction) in VARIANTS.items()
    ]


def _owner_manifest(job: dict) -> tuple[Path | None, dict]:
    configured = os.environ.get("AD_TO_TEXT_CREATIVE_APPROVALS")
    if not configured:
        return None, {}
    root = Path(configured).resolve(strict=True)
    if not root.is_file() or root.stat().st_size > 2_000_000:
        raise CreativeBlocked("The installed creative approval manifest is unavailable.")
    choices = _read(root).get("campaigns", [])
    match = [row for row in choices if all(row.get(key) == job.get(key) for key in (
        "companyId", "locationId", "campaignId", "revision", "planDigest",
    ))]
    if len(match) > 1:
        raise CreativeBlocked("The revision has conflicting owner creative approvals.")
    return root.parent, match[0] if match else {}


def _approved_assets(job: dict, approval: dict) -> dict[str, dict]:
    if not approval or approval.get("scope") != "ad-assets" or not job.get("planDigest"):
        return {}
    return {row["variant"]: row for row in approval.get("assets", []) if row.get("variant") in VARIANTS}



def _supplied_assets(job: dict, workspace: Path, selected: dict[str, str]) -> dict[str, dict]:
    """Cache revision-bound private files before creative publication."""
    result = {}
    for variant, asset_id in selected.items():
        name = f"supplied-{variant}.webp"
        source = workspace / name
        record = workspace / f"supplied-{variant}.json"
        cached = _read(record)
        identity = {
            "runId": job["runId"], "planDigest": job["planDigest"],
            "variant": variant, "assetId": asset_id,
        }
        if cached:
            if any(cached.get(key) != value for key, value in identity.items()):
                raise CreativeBlocked(f"Creative {variant} has a conflicting private image receipt.")
            expected = cached.get("sha256", "")
            if (source.is_symlink() or not source.is_file() or not 0 < source.stat().st_size <= ART_LIMIT
                    or _digest(source.read_bytes()) != expected):
                raise CreativeBlocked(f"Creative {variant} has a damaged private image receipt.")
        else:
            try:
                response = post("art", {"variant": variant, "runId": job["runId"], "fence": job["fence"]}, True)
                expected, encoded = response.get("sha256"), response.get("data")
                if (not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected)
                        or not isinstance(encoded, str) or len(encoded) > ((ART_LIMIT + 2) // 3) * 4):
                    raise ValueError("Invalid image receipt")
                raw = base64.b64decode(encoded, validate=True)
                if not 0 < len(raw) <= ART_LIMIT or _digest(raw) != expected:
                    raise ValueError("Invalid image content")
            except (OSError, TypeError, ValueError, AttributeError) as error:
                raise CreativeBlocked(f"Creative {variant} could not be read from the approved private asset store.") from error
            staging = source.with_suffix(".part")
            with staging.open("wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(staging, source)
            _write(record, {**identity, "sha256": expected})
        result[variant] = {"variant": variant, "file": name, "sha256": expected}
    return result


def _normalize_image(source: Path, target: Path, height: int, *, may_resize: bool) -> str:
    from PIL import Image, ImageOps

    if source.is_symlink() or not source.is_file() or source.stat().st_size > 25_000_000:
        raise CreativeBlocked("The creative raster is missing or too large.")
    with Image.open(source) as image:
        if image.format not in {"PNG", "JPEG", "WEBP"} or getattr(image, "n_frames", 1) != 1:
            raise CreativeBlocked("Supply an approved PNG, JPEG or WebP image for this creative.")
        if image.width * image.height > 24_000_000:
            raise CreativeBlocked("The creative raster exceeds the pixel limit.")
        image = ImageOps.exif_transpose(image).convert("RGB")
        if image.size != (1080, height):
            if not may_resize or abs(image.width / image.height - 1080 / height) > 0.025:
                raise CreativeBlocked("The returned creative does not match its approved aspect ratio.")
            image = ImageOps.fit(image, (1080, height), method=Image.Resampling.LANCZOS)
        staged = target.with_suffix(".tmp")
        image.save(staged, format="PNG")
        with staged.open("rb") as saved:
            os.fsync(saved.fileno())
        os.replace(staged, target)
    return _digest(target.read_bytes())


def _adapter_path() -> Path:
    configured = os.environ.get("KIE_LIVE_ADAPTER_PATH")
    repo = Path(__file__).resolve().parents[1]
    if configured:
        path = Path(configured)
    else:
        regular = repo / "74-kie-live-adapter" / "scripts" / "kie_live_adapter.py"
        installed = repo / "kie-live-adapter" / "scripts" / "kie_live_adapter.py"
        path = regular if regular.is_file() else installed
    if not path.is_file():
        raise CreativeBlocked("Install the authorized Skill 74 image adapter before generating creatives.")
    return path.resolve()


def _adapter(path: Path, *args: str, timeout: int = 65) -> dict:
    try:
        result = subprocess.run(
            [sys.executable, "-B", str(path), *args, "--json"],
            cwd=path.parent.parent,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise CreativeBlocked("The image adapter did not return a usable receipt. Reconcile the saved intent.") from exc


def _decimal(value, message: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise CreativeBlocked(message) from exc
    if not result.is_finite() or result < 0:
        raise CreativeBlocked(message)
    return result


def _cents(credits: Decimal) -> int:
    rate = _decimal(os.environ.get("AD_TO_TEXT_USD_CENTS_PER_CREDIT"), "Pin the approved USD conversion for this provider.")
    if not rate:
        raise CreativeBlocked("An approved positive credit conversion is required.")
    return int((credits * rate).to_integral_value(rounding=ROUND_CEILING))


def _quote(adapter: Path, model: str, count: int, approval: dict) -> Decimal:
    price = _adapter(adapter, "price", "--model", model)
    quote = price.get("data") or {}
    credits = quote.get("credits_max")
    if price.get("state") not in {"fail", "skipped"} and quote.get("unit") in {"per-job", "per-image"} and credits is not None:
        bound = _decimal(credits, "The image provider did not report a valid spend bound.")
    else:
        ceiling = approval.get("providerCeiling", {})
        if ceiling.get("model") != model or ceiling.get("resolution") != "2K" or ceiling.get("quality") != "medium":
            raise CreativeBlocked("The provider uses variable pricing. Supply the owner-approved per-image credit ceiling for this exact model and profile.")
        bound = _decimal(ceiling.get("creditsPerImage"), "The provider credit ceiling is missing.")
    balance = _adapter(adapter, "credits")
    credit_data = balance.get("data") or {}
    available = next((credit_data[key] for key in ("credits", "available_credits", "balance", "credit_balance")
                      if isinstance(credit_data, dict) and credit_data.get(key) is not None), None)
    if isinstance(credit_data, (int, float)) and not isinstance(credit_data, bool):
        available = credit_data
    if balance.get("state") not in {"success", "validated"} or available is None:
        raise CreativeBlocked("The image provider balance is unavailable.")
    if _decimal(available, "The provider balance was invalid.") < bound * count * Decimal("1.30"):
        raise CreativeBlocked("The image provider balance cannot cover this approved batch and its reserve.")
    return bound


def produce(job: dict, journal: Path, emit, upload_media) -> list[dict]:
    """Return one four-ad kit. upload_media(job, image_path, journal) returns a hosted URL."""
    if job.get("approvals", {}).get("plan") is not True or not job.get("planDigest"):
        raise CreativeBlocked("The creative plan needs a frozen owner approval.")
    approval_scopes = job["approvals"]
    answers = job["answers"]
    selected = {variant: answers["art" + variant] for variant in VARIANTS if answers.get("art" + variant)}
    if selected or approval_scopes.get("suppliedArt"):
        if set(selected) != set(VARIANTS) or len(set(selected.values())) != 4 or approval_scopes.get("suppliedArt") is not True:
            raise CreativeBlocked("Approve all four distinct supplied ad images before building.")
        if approval_scopes.get("paidGeneration") or job.get("capCents") != 0:
            raise CreativeBlocked("A supplied image set requires a zero generation cap.")
    supplied = job.get("creativePlan") or creative_plan(job)
    plan = {row["variant"]: dict(row) for row in supplied}
    if len(supplied) != 4 or set(plan) != set(VARIANTS):
        raise CreativeBlocked("The campaign needs one creative for each of A, B, C and D.")
    if any(not row.get("headline") or not row.get("body") for row in plan.values()):
        raise CreativeBlocked("Every creative needs its own approved headline and body.")
    if len({row["headline"] for row in plan.values()}) != 4 or len({row["body"] for row in plan.values()}) != 4:
        raise CreativeBlocked("The four variants need distinct headline and body copy.")
    for variant, (height, _, _) in VARIANTS.items():
        if (plan[variant].get("width"), plan[variant].get("height")) != (1080, height):
            raise CreativeBlocked(f"Creative {variant} has the wrong planned dimensions.")

    workspace = journal / "creative"
    from isolation import ensure_state_directory
    try:
        ensure_state_directory(workspace)
    except (OSError, KeyError, ValueError):
        raise CreativeBlocked("Private creative storage is unavailable.") from None
    with (workspace / "receipt.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if selected:
            root, approval = workspace.resolve(), {}
            assets = _supplied_assets(job, workspace, selected)
        else:
            root, approval = _owner_manifest(job)
            assets = _approved_assets(job, approval)
        if assets and (set(assets) != set(VARIANTS) or approval_scopes.get("paidGeneration") or job.get("capCents") != 0):
            raise CreativeBlocked("Use a complete four-image set with no paid generation.")
        return _produce_locked(job, journal, workspace, plan, root, approval, assets, emit, upload_media)


def _produce_locked(job, journal, workspace, plan, root, approval, assets, emit, upload_media):
    receipts = workspace / "receipts.json"
    state = _read(receipts)
    scope = {key: job[key] for key in ("companyId", "locationId", "campaignId", "revision", "planDigest")}
    if state and state.get("scope") != scope:
        raise CreativeBlocked("The creative journal belongs to another revision.")
    state.setdefault("scope", scope)
    items = state.setdefault("items", {})
    missing = [variant for variant in VARIANTS if variant not in assets and not items.get(variant, {}).get("taskId")
               and not items.get(variant, {}).get("uploadedUrl")]
    model = job.get("imageModel") or os.environ.get("AD_TO_TEXT_KIE_IMAGE_MODEL") or MODEL
    adapter = None
    bound = Decimal(0)
    paid = job.get("approvals", {}).get("paidGeneration") is True
    cap = job.get("capCents")
    if missing and (not paid or type(cap) is not int or cap <= 0):
        raise CreativeBlocked("Supply four pre-approved assets or authorize an image generation cap.")
    if any(items.get(variant, {}).get("submitIntent") and not items[variant].get("taskId") for variant in missing):
        raise CreativeBlocked("An image request has an unconfirmed charge. Recover its provider job ID before resuming.")
    if missing:
        if os.environ.get("AD_TO_TEXT_KIE_ACTIVE") != "1":
            raise CreativeBlocked("The installed image adapter is in shadow mode. Activate the approved paid lane before generation.")
        if approval.get("scope")!="ad-assets" or approval.get("approvedModel")!=model:
            raise CreativeBlocked("Confirm the model in the revision-bound ad approval.")
        if str(approval.get("usdCentsPerCredit",""))!=os.environ.get("AD_TO_TEXT_USD_CENTS_PER_CREDIT"):
            raise CreativeBlocked("Confirm the provider conversion rate before any paid request.")
        adapter = _adapter_path()
        bound = _quote(adapter, model, len(missing), approval)
        reserved = sum(max(row.get("reservedCents", 0), row.get("chargedCents", 0)) for row in items.values())
        if reserved + _cents(bound) * len(missing) > cap:
            raise CreativeBlocked("The batch would exceed the owner-approved image generation cap.")

    reviewed_images = {}
    if assets:
        if any(item.get("taskId") or item.get("submitIntent") for item in items.values()):
            raise CreativeBlocked("Reconcile previous generation attempts before using supplied images.")
        for variant, approved in assets.items():
            source = root / approved["file"]
            if source.is_symlink():
                raise CreativeBlocked(f"Creative {variant} must come from the approved private file.")
            source = source.resolve(strict=True)
            if (not source.is_relative_to(root) or source.stat().st_size > 25_000_000
                    or _digest(source.read_bytes()) != approved.get("sha256")):
                raise CreativeBlocked(f"Creative {variant} does not match the approved file receipt.")
            reviewed_images[variant] = _normalize_image(source, workspace / f"creative-{variant}.png", VARIANTS[variant][0], may_resize=False)
        if len(set(reviewed_images.values())) != len(VARIANTS):
            raise CreativeBlocked("The supplied set contains repeated artwork.")
    provider_prompts = approval.get("prompts", {})
    output = []
    seen_images = set()
    for variant, row in plan.items():
        receipt = items.setdefault(variant, {})
        height = VARIANTS[variant][0]
        target = workspace / f"creative-{variant}.png"
        if receipt.get("taskId") and receipt.get("usdCentsPerCredit")!=os.environ.get("AD_TO_TEXT_USD_CENTS_PER_CREDIT"):
            raise CreativeBlocked("Reconcile the original credit conversion before resuming.")
        paid_model = receipt.get("model", "approved-file" if variant in assets else model)
        prompt = provider_prompts.get(variant) or row.get("prompt", "")
        fingerprint = _digest(json.dumps([row, assets.get(variant), paid_model, prompt], sort_keys=True).encode())
        if receipt.get("inputDigest", fingerprint) != fingerprint:
            raise CreativeBlocked(f"Creative {variant} changed after its original approval or spend.")
        receipt["inputDigest"] = fingerprint
        if not receipt.get("uploadedUrl"):
            recovery = {}
            if receipt.get("uploadIntent"):
                previous = receipt.get("imageDigest")
                if not isinstance(previous, str) or not re.fullmatch(r"[a-f0-9]{64}", previous):
                    raise CreativeBlocked("Recover the original creative receipt before resuming.")
                recovery["recover_digest"] = previous
            emit("creative", "running", {"variant": variant})
            if variant in assets and not receipt.get("taskId"):
                receipt["imageDigest"] = reviewed_images[variant]
            else:
                adapter = adapter or _adapter_path()
                if not receipt.get("taskId"):
                    committed = sum(max(item.get("reservedCents", 0), item.get("chargedCents", 0)) for item in items.values())
                    pending = [other for other in plan if other not in assets and not items.get(other, {}).get("taskId")]
                    if committed + _cents(bound) * len(pending) > cap:
                        raise CreativeBlocked("The batch would exceed the owner-approved image generation cap.")
                    request = workspace / f"request-{variant}.json"
                    image_input = {
                        "prompt": prompt, "aspect_ratio": "9:16" if height == 1920 else "1:1",
                        "quality": "medium", "resolution": "2K",
                    }
                    payload = workspace / f"input-{variant}.json"
                    prompt_file = workspace / f"prompt-{variant}.txt"
                    prompt_file.write_text(prompt, encoding="utf-8")
                    prompt_check = _adapter(adapter, "prompt-budget", "--model", model, "--check",
                                            "--prompt-file", str(prompt_file))
                    if prompt_check.get("state") not in {"validated", "success"}:
                        raise CreativeBlocked(f"Supply a complete approved production prompt for creative {variant} within this model's validated prompt band.")
                    _write(payload, image_input)
                    checked = _adapter(adapter, "validate", "--model", model, "--payload", str(payload))
                    if checked.get("state") not in {"validated", "success"}:
                        raise CreativeBlocked(f"Creative {variant} does not pass the installed model's request or prompt requirements.")
                    _write(request, {"model": model, "input": image_input, "timeout": 300})
                    receipt.update({"usdCentsPerCredit":os.environ["AD_TO_TEXT_USD_CENTS_PER_CREDIT"],"submitIntent": True, "reservedCents": _cents(bound), "model": model})
                    _write(receipts, state)
                    emit("creative", "running", {"variant": variant, "operation": "submit"})
                    submitted = _adapter(adapter, "submit", "--mode", "active", "--request", str(request))
                    task_id = submitted.get("task_id")
                    if not task_id:
                        raise CreativeBlocked(f"Creative {variant} has no returned image job ID. Reconcile the intent before repeating.")
                    receipt["taskId"] = task_id
                    _write(receipts, state)
                if not target.is_file() or not receipt.get("imageDigest"):
                    task_id = receipt["taskId"]
                    completed = _adapter(adapter, "wait", "--task-id", task_id, "--timeout", "240", timeout=260)
                    if completed.get("state") != "success":
                        raise CreativeBlocked(f"Creative {variant} is incomplete. Resume using its recorded provider job.")
                    credits = completed.get("credits_consumed")
                    if credits is not None:
                        receipt["chargedCents"] = _cents(_decimal(credits, "The recorded charge could not be read."))
                        _write(receipts, state)
                        if sum(max(item.get("reservedCents", 0), item.get("chargedCents", 0)) for item in items.values()) > cap:
                            raise CreativeBlocked("Actual spend exceeded the approved reserve. The remaining paid work is held.")
                    saved = _adapter(adapter, "save", "--task-id", task_id, "--save-dir", str(workspace), timeout=180)
                    paths = saved.get("saved_paths") or []
                    if saved.get("state") != "success" or len(paths) != 1:
                        raise CreativeBlocked(f"Creative {variant} could not be recovered from its provider job.")
                    source = Path(paths[0]).resolve(strict=True)
                    if not source.is_relative_to(workspace.resolve()):
                        raise CreativeBlocked("The adapter returned an image outside the campaign journal.")
                    receipt["imageDigest"] = _normalize_image(source, target, height, may_resize=True)
            if recovery and receipt["imageDigest"] != recovery["recover_digest"]:
                raise CreativeBlocked("The creative changed after its original upload attempt.")
            if receipt["imageDigest"] in seen_images:
                raise CreativeBlocked("Two creative variants share the same raster. Supply distinct artwork.")
            if job["approvals"].get("crmWrites") is not True:
                raise CreativeBlocked("The owner must authorize hosting ads in the campaign media folder.")
            receipt["uploadIntent"] = True
            _write(receipts, state)
            emit("creative", "running", {"variant": variant, "operation": "upload"})
            receipt["uploadedUrl"] = _https(upload_media(job, target, journal, **recovery))
            _write(receipts, state)
        if receipt["imageDigest"] in seen_images:
            raise CreativeBlocked("Two creative variants share the same raster.")
        seen_images.add(receipt["imageDigest"])
        output.append({
            "variant": variant, "width": 1080, "height": height,
            "headline": row["headline"], "body": row["body"], "imageUrl": receipt["uploadedUrl"],
            "assetId": receipt["imageDigest"], "url": _page_url(job, variant),
            "revision": job["revision"], "receiptId": receipt.get("taskId", receipt["imageDigest"]),
        })
    _write(workspace / "kit.json", output)
    emit("creative", "done", {"count": len(output)})
    return output

"""KIE.ai image generation adapter for OpenMontage (Skill 47).

Provides capability "image_generation" via the KIE.ai API using the
gpt-image-2-6/sunburst-image-to-image model (for edit/reference jobs) or the
gpt-image-2-6/sunburst-text-to-image model (for text-to-image jobs when no source
image is supplied).

ONE KIE PATH: this file is a thin BaseTool wrapper. Every KIE call (upload,
live-schema validate, prompt-budget, credit preflight, createTask, wait, save)
runs through Skill 74 (74-kie-live-adapter), called per call in ``active`` mode.
The Skill 74 client is taken from the installed sibling skill folder when it is
present; otherwise from the EMBEDDED COPY at the bottom of this file, which is
generated verbatim from Skill 74's source by scripts/embed_kie_client.py and
hash-locked to it by scripts/test_kie_embedded_client_hashlock.py (the
OpenMontage clone and the Docker image carry only this one file, so the copy has
to travel inside it). Each run prints which path ran: ``path=skill74`` or
``path=embedded``. There is no other KIE HTTP code in this file.

INSTALL NOTE (Skill 47 INSTALL.md):
  This file is NOT part of OpenMontage source (AGPLv3).  It is an adapter
  authored by the fleet operator and shipped inside 47-movie-producer/
  kie-adapters/tools/graphics/.  The Skill 47 installer drops it into the
  client's cloned OpenMontage tree at:

      <openmontage_dir>/tools/graphics/kie_image.py

  OpenMontage's tool_registry auto-discovers every BaseTool subclass in
  tools/graphics/ at startup, so no registry edits are needed.

API references (do NOT modify without verifying against fleet receipts):
  - Model ids:       46-kie-callback-relay/kie-slide-submitter.js
                       MODEL_TIMEOUTS gpt-image-2-6/sunburst-image-to-image /
                       gpt-image-2-6/sunburst-text-to-image
  - createTask body: model, input.prompt, input.input_urls (image-to-image only),
                       input.aspect_ratio, input.resolution (plus optional
                       background); no output_format
  - Reference field: the documented sunburst image-to-image schema field is
                       `input_urls` (required, array, maxItems 16; docs.kie.ai
                       /market/gpt/gpt-image-2-6/sunburst-image-to-image, read
                       2026-10-05; AGENTS.md N43), not the Nano Banana
                       `image_input`.
  - Transport:       74-kie-live-adapter/references/adapter-contract.md

SAFETY RULES (enforced here, never relax):
  - KIE_API_KEY value is NEVER committed; only the env-var NAME appears.
  - No FAL_KEY, RUNWAY_API_KEY, HEYGEN_API_KEY, OPENAI_API_KEY, etc. are
    read here; the native paid providers stay UNAVAILABLE on the client box.
  - No OpenMontage source is copied or modified.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import types
from pathlib import Path
from typing import Any

from tools.base_tool import (
    BaseTool,
    Determinism,
    ExecutionMode,
    ResourceProfile,
    RetryPolicy,
    ToolResult,
    ToolRuntime,
    ToolStability,
    ToolStatus,
    ToolTier,
)

# Model ids verified in 46-kie-callback-relay/kie-slide-submitter.js MODEL_TIMEOUTS.
_MODEL_EDIT = "gpt-image-2-6/sunburst-image-to-image"   # when source image(s) provided
_MODEL_TEXT = "gpt-image-2-6/sunburst-text-to-image"    # when no source image

# Input fields each model's live schema DECLARES (docs.kie.ai/market/gpt/gpt-image-2-6-
# sunburst-text-to-image and ...-image-to-image, read 2026-10-05). The createTask input is
# built ONLY from these; undeclared fields (for example `output_format`, which neither
# schema documents) are never sent.
_DECLARED_INPUT_FIELDS = {
    _MODEL_TEXT: ("prompt", "aspect_ratio", "resolution", "background"),
    _MODEL_EDIT: ("prompt", "input_urls", "aspect_ratio", "resolution", "background"),
}

_RUN_TIMEOUT_SECONDS = 300   # 5 min; matches kie-slide-submitter MODEL_TIMEOUTS
_USD_PER_CREDIT = 0.005      # kie.ai/pricing: 1 credit ~= $0.005 (vendor example: 160 credits = 0.80 USD)


def _real_kie_key(raw):
    """Return the key only when the secret canon accepts it as a real KIE key.

    Uses shared-utils/secret_helper.py when this file sits in a repo checkout or an installed skills
    tree; the OpenMontage clone and the Docker image have no shared-utils, so the same gate then comes
    from the EMBEDDED copy of that helper at the bottom of this file (generated verbatim, hash-locked).
    A placeholder such as the installer's YOUR_CLIENT_KIE_API_KEY_HERE is NOT-SET. Fail closed: a key
    the gate cannot approve counts as NOT-SET.
    """
    if not raw or not str(raw).strip():
        return None
    # Nearest copy first (a repo checkout or the installed skills dir that holds this
    # file), then the explicit override, then the standard install roots.
    cands = [str(p / "shared-utils") for p in Path(__file__).resolve().parents]
    cands += [os.environ.get("OPENCLAW_SHARED_UTILS", ""),
              os.path.expanduser("~/.openclaw/skills/shared-utils"),
              "/data/.openclaw/skills/shared-utils"]
    for c in cands:
        if c and (Path(c) / "secret_helper.py").is_file():
            if c not in sys.path:
                sys.path.insert(0, c)
            try:
                from secret_helper import looks_like_real_key as shared_gate
            except Exception:
                break  # the shared copy is unusable: use the embedded one below
            return raw if shared_gate(raw, "KIE_API_KEY") else None
    return raw if globals()["looks_like_real_key"](raw, "KIE_API_KEY") else None


# ---------------------------------------------------------------------------
# Skill 74 client: installed sibling skill first, embedded generated copy second.
# ---------------------------------------------------------------------------
_SKILL74_DIRNAME = "74-kie-live-adapter"
_CLIENT: Any = None  # (client namespace, "skill74" | "embedded")


def _skill74_candidates() -> list[Path]:
    override = os.environ.get("KIE_SKILL74_DIR")
    if override is not None:  # test hook: look only here ("" = Skill 74 not installed)
        return [Path(override)] if override else []
    roots = [p for p in Path(__file__).resolve().parents]  # repo checkout: the skills tree is an ancestor
    roots += [Path(os.environ["OPENCLAW_SKILLS_DIR"])] if os.environ.get("OPENCLAW_SKILLS_DIR") else []
    roots += [Path.home() / ".openclaw" / "skills", Path("/data/.openclaw/skills")]
    return [r / _SKILL74_DIRNAME for r in roots]


def _kie_client() -> Any:
    """-> (namespace with Adapter / KieError, path label). Printed once per process."""
    global _CLIENT
    if _CLIENT is None:
        for d in _skill74_candidates():
            f = d / "scripts" / "kie_live_adapter.py"
            if f.is_file():
                mod = types.ModuleType("kie_live_adapter_skill74")
                mod.__file__ = str(f)
                exec(compile(f.read_text(encoding="utf-8"), str(f), "exec"), mod.__dict__)  # in memory: no bytecode in the skill folder
                _CLIENT = (mod, "skill74")
                print(f"[kie-47] path=skill74 mode=active ({f})", file=sys.stderr)
                break
        else:
            g = globals()
            _CLIENT = (types.SimpleNamespace(Adapter=g["Adapter"], KieError=g["KieError"]), "embedded")
            print(
                "[kie-47] path=embedded mode=active (Skill 74 not installed; generated copy "
                f"sha256={g['_EMBEDDED_CLIENT_SHA256'][:12]})",
                file=sys.stderr,
            )
    return _CLIENT


def _new_adapter(api_key: str, transport: Any = None, sleep: Any = None, now: Any = None) -> Any:
    """A Skill 74 Adapter pinned to ``active`` mode for this call (owner order: live)."""
    client, _label = _kie_client()
    env = {"KIE_API_KEY": api_key, "KIE_LIVE_ADAPTER_MODE": "active", "HOME": os.environ.get("HOME") or str(Path.home())}
    for name in ("KIE_LIVE_CACHE_DIR", "KIE_LIVE_RECEIPT_DIR", "KIE_LIVE_MIN_SPACING", "OC_CONFIG",
                 "KIE_LIVE_API_BASE", "KIE_LIVE_UPLOAD_BASE"):
        if os.environ.get(name):
            env[name] = os.environ[name]
    kwargs: dict[str, Any] = {}
    if transport is not None:
        kwargs["transport"] = transport
    if sleep is not None:
        kwargs["sleep"] = sleep
    if now is not None:
        kwargs["now"] = now
    adapter = client.Adapter(env=env, **kwargs)
    adapter.mode = "active"
    return adapter


def _err_text(result: dict[str, Any]) -> str:
    err = result.get("error") or {}
    return f"{err.get('code')}: {err.get('msg')}" if err else f"state={result.get('state')}"



class KieImage(BaseTool):
    """KIE.ai image generation — fleet-standard provider for all client boxes.

    Routes through KIE.ai so that no FAL/Runway/HeyGen/OpenAI/Google image
    keys are needed on the client box.  The image_selector auto-discovers
    this tool and prefers it when KIE_API_KEY is set and other paid providers
    are UNAVAILABLE (their keys are absent).

    Supports both text-to-image (gpt-image-2-6/sunburst-text-to-image) and
    image-edit/reference jobs (gpt-image-2-6/sunburst-image-to-image) with up to 8
    source images at 2K resolution, 16:9 aspect ratio.
    """

    name = "kie_image"
    version = "1.0.0"
    tier = ToolTier.GENERATE
    capability = "image_generation"
    provider = "kie"
    stability = ToolStability.PRODUCTION
    execution_mode = ExecutionMode.SYNC
    determinism = Determinism.STOCHASTIC
    runtime = ToolRuntime.API

    dependencies = ["env:KIE_API_KEY"]
    install_instructions = (
        "Set KIE_API_KEY to your KIE.ai API key in the .env file at the "
        "root of the OpenMontage clone.  Obtain a key at https://kie.ai — "
        "this is the ONLY image-generation API key needed on the client box."
    )
    agent_skills = ["kie-setup"]

    capabilities = [
        "text_to_image",
        "image_edit",
        "image_to_image",
        "reference_image_generation",
    ]
    supports = {
        "image_edit": True,          # the image_selector uses this to route edit jobs here
        "text_to_image": True,
        "image_to_image": True,
        "custom_aspect_ratio": True,
        "resolution_2k": True,
    }
    best_for = [
        "fleet-standard image generation at 2K resolution",
        "brand-consistent image editing with up to 8 reference images",
        "16:9 aspect ratio output for video and presentation assets",
        "high success rate on client production pipelines (~$0.05/image)",
    ]
    not_good_for = [
        "free/zero-key generation (requires KIE_API_KEY)",
        "offline generation",
        "very large batches (respect 20-per-10s creation rate limit)",
    ]

    # Bias the scoring engine toward this provider: 0.90 > flux (0.85),
    # so Kie wins when both are available — but the client box only sets
    # KIE_API_KEY, so native paid providers are UNAVAILABLE in practice.
    quality_score: float = 0.90
    latency_p50_seconds: float = 30.0

    input_schema = {
        "type": "object",
        "required": ["prompt"],
        "properties": {
            "prompt": {
                "type": "string",
                "description": "Image generation or editing prompt.",
            },
            "image_urls": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Up to 8 reference image URLs.  When provided, the adapter "
                    "uses gpt-image-2-6/sunburst-image-to-image (edit/reference mode).  "
                    "Each URL must be publicly reachable by KIE servers; "
                    "upload local files first via the KIE base64-upload API."
                ),
            },
            "image_paths": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Local file paths to source images.  The adapter reads "
                    "and encodes them, then uploads via the KIE base64-upload "
                    "API to obtain public URLs before the createTask call."
                ),
            },
            "image_url": {
                "type": "string",
                "description": "Single source image URL (convenience alias for image_urls with one item).",
            },
            "image_path": {
                "type": "string",
                "description": "Single local source image path (convenience alias for image_paths with one item).",
            },
            "aspect_ratio": {
                "type": "string",
                "enum": ["16:9", "9:16", "1:1", "4:3", "3:4"],
                "default": "16:9",
                "description": "Output aspect ratio.  KIE default is 16:9.",
            },
            "resolution": {
                "type": "string",
                "enum": ["2K", "1080p", "720p"],
                "default": "2K",
                "description": "Output resolution tier.",
            },
            "output_format": {
                "type": "string",
                "enum": ["png", "jpg", "webp"],
                "default": "png",
            },
            "output_path": {
                "type": "string",
                "description": "Local path to save the downloaded image.",
            },
            # Pass-through keys forwarded by image_selector — accepted silently
            "generation_mode": {"type": "string"},
            "negative_prompt": {"type": "string"},
            "width": {"type": "integer"},
            "height": {"type": "integer"},
            "seed": {"type": "integer"},
            "n": {"type": "integer"},
        },
    }

    output_schema = {
        "type": "object",
        "properties": {
            "provider": {"type": "string", "const": "kie"},
            "model": {"type": "string"},
            "prompt": {"type": "string"},
            "output": {"type": "string", "description": "Local path to downloaded image"},
            "kie_task_id": {"type": "string", "description": "KIE task ID (render proof receipt)"},
            "kie_result_url": {"type": "string", "description": "Remote KIE result URL (render proof receipt)"},
        },
    }

    resource_profile = ResourceProfile(
        cpu_cores=1, ram_mb=256, vram_mb=0, disk_mb=50, network_required=True
    )
    retry_policy = RetryPolicy(
        max_retries=2,
        backoff_seconds=5.0,
        retryable_errors=["rate_limit", "timeout", "500"],
    )
    idempotency_key_fields = ["prompt", "aspect_ratio", "resolution"]
    side_effects = [
        "calls api.kie.ai createTask API",
        "downloads generated image to output_path",
    ]
    user_visible_verification = [
        "Inspect the downloaded image for prompt adherence and quality",
        "Confirm kie_task_id and kie_result_url are present in result.data (render proof)",
    ]

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------

    def _get_api_key(self) -> str | None:
        return _real_kie_key(os.environ.get("KIE_API_KEY"))

    def get_status(self) -> ToolStatus:
        """AVAILABLE only when KIE_API_KEY is set to a real key (a placeholder is NOT-SET)."""
        if self._get_api_key():
            return ToolStatus.AVAILABLE
        return ToolStatus.UNAVAILABLE

    # ------------------------------------------------------------------
    # Cost estimation
    # ------------------------------------------------------------------

    def estimate_cost(self, inputs: dict[str, Any]) -> float:
        """Runtime FALLBACK constants only, not a price authority.

        Price authority: ``python3 74-kie-live-adapter/scripts/kie_live_adapter.py
        price --model <id>`` (live pricingDesc, snapshot fallback
        74-kie-live-adapter/references/kie-model-registry.json). These constants are
        used only when no live price was read; the same two values (2K, other) are
        mirrored in Skill 58 config/cost-model.json. Canonical rules:
        07-kie-setup/references/kie-common-rules.md.
        """
        resolution = inputs.get("resolution", "2K")
        if resolution == "2K":
            return 0.05
        return 0.04

    def estimate_runtime(self, inputs: dict[str, Any]) -> float:
        return 30.0

    # ------------------------------------------------------------------
    # Reference-image upload (Skill 74 upload)
    # ------------------------------------------------------------------

    def _resolve_image_inputs(self, inputs: dict[str, Any], adapter: Any) -> list[str]:
        """Collect and normalise all source image references into public URLs.

        Merges image_url / image_path / image_urls / image_paths, uploads any
        local files through Skill 74 (authenticated KIE upload), and returns a
        de-duplicated list of public https URLs, capped at 8. Returns an empty
        list when no source images are provided (text-to-image).
        """
        urls: list[str] = []
        if inputs.get("image_url"):
            urls.append(inputs["image_url"])
        urls.extend(inputs.get("image_urls") or [])

        paths: list[str] = []
        if inputs.get("image_path"):
            paths.append(inputs["image_path"])
        paths.extend(inputs.get("image_paths") or [])
        for local_path in paths:
            up = adapter.cmd_upload(file=str(local_path), upload_path="images/openmontage")
            url = (up.get("data") or {}).get("download_url")
            if up["state"] != "success" or not url:
                raise RuntimeError(f"upload of {Path(local_path).name} failed ({_err_text(up)})")
            urls.append(url)

        seen: set[str] = set()
        result: list[str] = []
        for u in urls:
            if u not in seen:
                seen.add(u)
                result.append(u)
        return result[:8]

    @staticmethod
    def _check_prompt(adapter: Any, model: str, prompt: str) -> tuple[str | None, list[str]]:
        """Prompt length comes from Skill 74 prompt-budget (no band is hard-coded here).
        -> (refusal text or None, warnings). Owner rule 12: a descriptive prompt over the model maximum
        or under 80 percent of it is a HARD REJECT, and the refusal names the exact characters to cut or add."""
        r = adapter.cmd_prompt_budget(model, check=True, prompt_text=prompt)
        err = r.get("error") or {}
        if err.get("code") == "prompt_above_max":
            return f"kie_image: prompt exceeds the model limit: {err.get('msg')}", []
        if err.get("code") == "prompt_below_floor":
            return f"kie_image: prompt is below the 80 percent floor: {err.get('msg')}", []
        if err.get("code") == "prompt_out_of_band":
            # Any other band refusal (above the target ceiling, a separate documented limit, an
            # unverifiable unit) is a refusal here, before any spend -- never a run that fails later.
            return f"kie_image: prompt is outside the prompt band: {err.get('msg')}", []
        return None, []

    # ------------------------------------------------------------------
    # Execute
    # ------------------------------------------------------------------

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        """Generate or edit an image via KIE.ai (through Skill 74) and save the result.

        Request body shape handed to Skill 74 submit:

          {
            "model": "gpt-image-2-6/sunburst-image-to-image" | "gpt-image-2-6/sunburst-text-to-image",
            "input": {
              "prompt": <str>,
              "input_urls": [<url>, ...],    # only when source images provided (documented field)
              "aspect_ratio": "16:9",
              "resolution": "2K"            # plus optional "background"; no output_format
            }
          }

        Returns a ToolResult with data keys:
          provider, model, prompt, output,
          kie_task_id   (render proof receipt),
          kie_result_url (render proof receipt),
          kie_client_path ("skill74" or "embedded"), warnings.
        """
        api_key = self._get_api_key()
        if not api_key:
            return ToolResult(success=False, error="KIE_API_KEY is not set. " + self.install_instructions)

        start = time.time()
        prompt = inputs.get("prompt", "")
        # gpt-image-2-6 has no dedicated negative-prompt field, so forward it in-prompt
        # (the documented way to steer it away from unwanted content).
        negative_prompt = str(inputs.get("negative_prompt", "") or "").strip()
        if negative_prompt:
            prompt = f"{prompt} Do not include: {negative_prompt}"
        aspect_ratio = inputs.get("aspect_ratio", "16:9")
        resolution = inputs.get("resolution", "2K")
        output_format = inputs.get("output_format", "png")
        output_path = Path(inputs.get("output_path", f"kie_generated.{output_format}"))

        adapter = _new_adapter(api_key, getattr(self, "_transport", None), getattr(self, "_sleep", None), getattr(self, "_now", None))
        label = _kie_client()[1]

        try:
            source_urls = self._resolve_image_inputs(inputs, adapter)
        except Exception as exc:
            return ToolResult(success=False, error=f"kie_image: reference upload failed: {exc}")

        model = _MODEL_EDIT if source_urls else _MODEL_TEXT
        candidate: dict[str, Any] = {"prompt": prompt, "aspect_ratio": aspect_ratio, "resolution": resolution}
        if inputs.get("background"):
            candidate["background"] = inputs["background"]   # transparent | opaque | auto
        if source_urls:
            candidate["input_urls"] = source_urls   # documented sunburst i2i field; not Nano Banana `image_input`
        # Only fields the model's schema declares are sent (output_format is not one).
        task_input = {k: v for k, v in candidate.items() if k in _DECLARED_INPUT_FIELDS[model]}

        try:  # a transport fault here happens BEFORE any spend: fail closed with a result, do not raise
            refusal, warnings = self._check_prompt(adapter, model, prompt)
            if refusal:
                return ToolResult(success=False, error=refusal)
            # Credit preflight (price x 1.30 against the live balance). Only a real shortfall blocks;
            # an unpriced model or an unreadable balance is reported and the run proceeds.
            # A model priced per 1M tokens (or any other non-picture unit) has no per-picture price:
            # report price unavailable, quote no number, never block on a token-derived demand.
            # PICTURE_PRICE_UNITS is Skill 74's own pair (per-image, per-job), in the embedded client below.
            price = adapter.cmd_price(model)
            unit = (price.get("data") or {}).get("unit")
            price_unavailable = price.get("state") != "fail" and unit not in PICTURE_PRICE_UNITS
            if price_unavailable:
                pre = {"state": "fail", "data": {"credits_estimate": None, "unit": unit},
                       "error": {"code": "price_unavailable",
                                 "msg": f"price unavailable: {model} is priced {unit}, not per picture"}}
            else:
                pre = adapter.cmd_preflight(model, price=price)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(success=False, error=f"kie_image: pre-flight check failed before any spend: {getattr(exc, 'msg', exc)}")
        if (pre.get("error") or {}).get("code") == "insufficient_credits":
            return ToolResult(success=False, error=f"kie_image: {_err_text(pre)}")
        credits = (pre.get("data") or {}).get("credits_estimate")
        if price_unavailable:
            warnings.append(f"price unavailable: {model} is priced {unit}, not per picture")
        elif pre["state"] == "fail":
            warnings.append(f"credit preflight not enforced ({_err_text(pre)})")

        save_dir = tempfile.mkdtemp(prefix="kie_image_")
        try:
            run = adapter.cmd_run({"model": model, "input": task_input}, save_dir, timeout=_RUN_TIMEOUT_SECONDS)
            if run["state"] != "success" or not run["saved_paths"]:
                tid = run.get("task_id")
                where = f" (task {tid} may still finish)" if tid else ""
                failed_for_real = run["state"] == "fail" and "state_raw" in (run.get("data") or {})  # KIE itself said the task failed
                data = {"provider": "kie", "model": model, "kie_task_id": tid, "kie_task_state": "unresolved",
                        "needs_repoll": True, "kie_client_path": label} if tid and not failed_for_real else None
                return ToolResult(success=False, data=data or {},
                                  error=f"kie_image: Skill 74 run did not complete: {_err_text(run)}{where}")
            output_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(run["saved_paths"][0], str(output_path))
        finally:
            shutil.rmtree(save_dir, ignore_errors=True)

        return ToolResult(
            success=True,
            data={
                "provider": "kie",
                "model": model,
                "prompt": prompt,
                "output": str(output_path),
                "kie_task_id": run["task_id"],                    # render proof receipt
                "kie_result_url": (run["result_urls"] or [""])[0],  # render proof receipt
                "aspect_ratio": aspect_ratio,
                "resolution": resolution,
                "kie_client_path": label,
                "warnings": warnings + list(run.get("warnings") or []),
            },
            artifacts=[str(output_path)],
            cost_usd=(None if price_unavailable else
                      round(credits * _USD_PER_CREDIT, 4) if isinstance(credits, (int, float))
                      else self.estimate_cost(inputs)),
            duration_seconds=round(time.time() - start, 2),
            model=model,
        )


# >>> BEGIN EMBEDDED SKILL-74 CLIENT (generated by 47-movie-producer/scripts/embed_kie_client.py; do not edit by hand)
# source: 74-kie-live-adapter/scripts/kie_live_adapter.py (skill version v1.1.42); the section between the markers
# below is that file from its `import argparse` line to the line before its CLI banner, byte for byte.
_EMBEDDED_CLIENT_SHA256 = "5275dbe367e8a9f5b31732bb34e19be5096ff2e6f5ccc99f42b9404cc03dab6f"
import argparse
import base64
import hashlib
import importlib
import json
import math
import mimetypes
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ADAPTER = "74-kie-live-adapter"
API = "https://api.kie.ai"
UPLOAD = "https://kieai.redpandaai.co"
# F21 item 11: the durable data root is NOT computed here. It comes from the ONE
# shared resolver below, which Skill 46's data-root.js executes too, so both
# modules of the callback route see the same root.
DURABLE_ROOT_SCRIPT = "durable-data-root.sh"
DURABLE_SCOPE = "kie-live-adapter"
CATALOG_TTL = 6 * 3600
SCHEMA_TTL = 24 * 3600
B64_LIMIT = 10 * 1024 * 1024
MAX_UPLOAD = 512 * 1024 * 1024  # ponytail: hard ceiling; raise only with a vendor-confirmed larger limit
JOB_PATH = "/api/v1/jobs/createTask"
# Result CDNs answer urllib's default agent with 403/1010; a plain product agent is sent on result downloads.
DOWNLOAD_UA = "Mozilla/5.0 (compatible; OpenClaw-KIE-Live-Adapter/1.1)"
UPLOAD_MIMES = ("image/", "video/", "audio/", "application/pdf")
# K2 single live catalog: one normalized record per model, a dated saved copy with a TTL, a lock file
# with coalescing, bounded backoff, and last good copy with its age. A failed read, 429, missing schema
# or short list NEVER retires a model: removal is confirmed by more than one good read.
CATALOG_SCHEMA_VERSION = "2.0.0"
RETIRE_AFTER_GOOD_READS = 2       # more than one good read; anything else (error, 429, short list) changes nothing
SHORT_LIST_NUM, SHORT_LIST_DEN = 4, 5   # a live list under 4/5 of the last good count is short, never a catalog
REFRESH_LOCK_TIMEOUT = 120        # seconds before a lock left behind by a dead refresher is stale
REFRESH_WAIT = 20                 # seconds a coalesced caller waits for the in-flight refresh
BACKOFF_BASE, BACKOFF_CAP = 30, 900   # bounded refresh backoff: 30s, 60s, ... capped at 15 minutes


class KieError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code
        self.msg = msg


# ---------------------------------------------------------------- transport
def _safe_http():
    """shared-utils/safe_http.py: a key never follows a redirect. A box whose shared-utils is older gets the same in short."""
    import importlib.util, os, pathlib, types
    roots = [*pathlib.Path(globals().get("__file__") or "/").resolve().parents,
             pathlib.Path(os.path.expanduser("~/.openclaw/skills")), pathlib.Path("/data/.openclaw/skills")]
    for helper in (r / "shared-utils" / "safe_http.py" for r in roots):
        if helper.is_file():
            spec = importlib.util.spec_from_file_location("safe_http", helper)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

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

class _GuardRedirect(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only when guard(new_url) is true (the --allow-host list); else the 3xx is the answer."""

    def __init__(self, guard):
        self.guard = guard

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self.guard(urllib.parse.urljoin(req.full_url, newurl)):
            raise urllib.error.HTTPError(req.full_url, code, "redirect off the allow-list refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class UrllibTransport:
    """request(method, url, headers, body, timeout, guard=None) -> (http_status, bytes)."""

    def request(self, method, url, headers=None, body=None, timeout=60, guard=None):
        req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
        if req.has_header("Authorization"):
            send = _open_keyed
        else:  # a result download carries no key: its redirect is followed
            send = urllib.request.build_opener(*([_GuardRedirect(guard)] if guard else [])).open
        try:
            with send(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
        except (urllib.error.URLError, OSError) as e:
            raise KieError("network", "network error: %s" % getattr(e, "reason", e))


# ------------------------------------------------------------ schema helpers
def deref(doc, ref):
    if not isinstance(ref, str) or not ref.startswith("#/"):
        raise KieError("bad_ref", "unsupported $ref: %r" % (ref,))
    node = doc
    for seg in ref[2:].split("/"):
        # percent-decode, then JSON-pointer unescape; never trim (keys may end in a space)
        seg = urllib.parse.unquote(seg).replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or seg not in node:
            raise KieError("bad_ref", "unresolvable $ref: %s" % ref)
        node = node[seg]
    return node


def resolve(doc, node, seen=()):
    if isinstance(node, list):
        return [resolve(doc, x, seen) for x in node]
    if not isinstance(node, dict):
        return node
    if isinstance(node.get("$ref"), str):
        ref = node["$ref"]
        if ref in seen:
            return {}  # ponytail: recursive schemas collapse to {} (accept anything) at the cycle
        out = resolve(doc, deref(doc, ref), seen + (ref,))
        extra = {k: v for k, v in node.items() if k != "$ref"}
        if extra and isinstance(out, dict):
            out = dict(out, **resolve(doc, extra, seen))
        return out
    return {k: resolve(doc, v, seen) for k, v in node.items()}


def pick_submit(doc):
    """Return (path, method, resolved request-body schema) declared by the schema."""
    paths = doc.get("paths") or {}
    order = sorted(paths, key=lambda p: p != JOB_PATH)  # job path first, else first declared
    for p in order:
        item = resolve(doc, paths[p])
        for m in ("post", "put"):
            op = item.get(m) if isinstance(item, dict) else None
            if isinstance(op, dict):
                body = ((op.get("requestBody") or {}).get("content") or {})
                js = body.get("application/json") or next(iter(body.values()), {})
                return p, m, js.get("schema") or {}
    raise KieError("schema_no_paths", "schema declares no submit path")


def _uri_ok(v):
    p = urllib.parse.urlparse(v)
    return p.scheme.lower() in ("http", "https") and bool(p.netloc and p.hostname)


def _type_ok(t, v):
    if t == "string":
        return isinstance(v, str)
    if t == "boolean":
        return isinstance(v, bool)
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if t == "array":
        return isinstance(v, list)
    if t == "object":
        return isinstance(v, dict)
    if t == "null":
        return v is None
    if t in ("url", "uri"):
        return isinstance(v, str) and _uri_ok(v)
    if t == "file":
        return isinstance(v, str) and bool(v.strip())
    return True


def check(s, v, p="input"):
    """Minimal OpenAPI/JSON-schema subset. Returns a list of error strings."""
    errs = []
    if not isinstance(s, dict):
        return errs
    for b in s.get("allOf") or []:
        errs += check(b, v, p)
    for kw in ("oneOf", "anyOf"):
        if kw in s:
            res = [check(b, v, p) for b in s[kw]]
            ok = [i for i, r in enumerate(res) if not r]
            if not ok:
                errs.append("%s: matches none of %d %s branches (%s)" % (
                    p, len(res), kw, " | ".join("branch %d: %s" % (i, "; ".join(r[:2])) for i, r in enumerate(res))))
            elif kw == "oneOf" and isinstance(v, dict):
                allp = set()
                for b in s[kw]:
                    allp |= set((b.get("properties") or {}) if isinstance(b, dict) else {})
                if not any(set(v) & allp <= set((s[kw][i].get("properties") or {})) for i in ok):
                    errs.append("%s: mixes fields across oneOf branches" % p)
    t = s.get("type")
    types = t if isinstance(t, list) else ([t] if t else [])
    if v is None and (s.get("nullable") or "null" in types):
        return errs
    if types and not any(_type_ok(x, v) for x in types):
        errs.append("%s: expected %s, got %s" % (p, "/".join(types), type(v).__name__))
        return errs
    if "enum" in s and v not in s["enum"]:
        errs.append("%s: %r not in enum %s" % (p, v, s["enum"]))
    if isinstance(v, str):
        if str(s.get("format") or "").lower() in ("uri", "url") and not _uri_ok(v):
            errs.append("%s: expected a URL (format %s), got %r" % (p, s.get("format"), v[:80]))
        if "minLength" in s and len(v) < s["minLength"]:
            errs.append("%s: shorter than minLength %s" % (p, s["minLength"]))
        if "maxLength" in s and len(v) > s["maxLength"]:
            errs.append("%s: longer than maxLength %s" % (p, s["maxLength"]))
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if "minimum" in s and v < s["minimum"]:
            errs.append("%s: below minimum %s" % (p, s["minimum"]))
        if "maximum" in s and v > s["maximum"]:
            errs.append("%s: above maximum %s" % (p, s["maximum"]))
        if s.get("multipleOf"):
            q = v / s["multipleOf"]
            if abs(q - round(q)) > 1e-9:
                errs.append("%s: not a multiple of %s" % (p, s["multipleOf"]))
    if isinstance(v, dict):
        props = s.get("properties") or {}
        for r in s.get("required") or []:
            if r not in v:
                errs.append("%s: missing required field %r" % (p, r))
        for k, sub in props.items():
            if k in v:
                errs += check(sub, v[k], "%s.%s" % (p, k))
        if s.get("additionalProperties") is False:
            for k in v:
                if k not in props:
                    errs.append("%s: unexpected field %r" % (p, k))
    if isinstance(v, list):
        if "minItems" in s and len(v) < s["minItems"]:
            errs.append("%s: fewer than minItems %s" % (p, s["minItems"]))
        if "maxItems" in s and len(v) > s["maxItems"]:
            errs.append("%s: more than maxItems %s" % (p, s["maxItems"]))
        if isinstance(s.get("items"), dict):
            for i, x in enumerate(v):
                errs += check(s["items"], x, "%s[%d]" % (p, i))
    return errs


def canon_resolution(schema, payload):
    """Match the model's enum case for K-suffixed resolutions, in place."""
    enum = ((schema.get("properties") or {}).get("resolution") or {}).get("enum") or []
    v = payload.get("resolution") if isinstance(payload, dict) else None
    if isinstance(v, str) and re.fullmatch(r"[0-9]+[Kk]", v) and v not in enum and v.swapcase() in enum:
        payload["resolution"] = v.swapcase()


def modality_of(task_types):
    """Output modality from catalog taskType strings such as 'Text to Image'."""
    # ponytail: vocabulary inferred from KIE's examples ('Text to Video'); unknown labels map to 'other'
    for tt in task_types or []:
        out = str(tt).lower().split(" to ")[-1]
        if "image" in out:
            return "image"
        if "video" in out:
            return "video"
        if any(w in out for w in ("music", "audio", "speech", "sound", "song", "voice", "lyrics")):
            return "audio"
    return "other"


def extract_results(resp):
    """-> (urls, result_object). Handles resultUrls and Suno response.data[].audio_url."""
    urls, obj = [], None
    if not isinstance(resp, dict):
        return urls, obj
    ru = resp.get("resultUrls")
    if isinstance(ru, list):
        urls += [u for u in ru if isinstance(u, str)]
    d = resp.get("data")
    if isinstance(d, list):
        urls += [x["audio_url"] for x in d if isinstance(x, dict) and isinstance(x.get("audio_url"), str)]
    if "resultObject" in resp:
        obj = resp["resultObject"]
    return urls, obj


# ------------------------------------------------- registry / limits helpers
FLOOR_PCT, TARGET_PCT, PREFLIGHT_MULT = 95, 95, 1.30
# Owner order 2026-10-05, section 12 of 07-kie-setup/references/kie-common-rules.md: 95 to 100
# percent of a model's verified max passes; 80 to below 95 percent warns and expands (it PASSES
# and names the characters to add); below 80 percent is the hard reject; above the max is the
# ceiling reject. The arithmetic itself lives in shared-utils/prompt_policy.py only.
# X-97 (owner order 2026-11-10): the GPT Image default is KIE.ai GPT Image 2.6 SUNBURST (repo rule N43; never flare,
# slash not hyphen), future-proofed to the newest Sunburst generation in the live catalog that has a per-picture
# price; the pin below is the fallback. 2.6 is billed by tokens, so its per-picture price is KIE's published
# reference table in references/kie-default-price-evidence.json (an estimate; actual billed by tokens).
# check_default_image_model.py enforces the unit; Skill 83's image plan reads cmd_default_price.
PINNED_DEFAULTS = {"Text to Image": "gpt-image-2-6/sunburst-text-to-image",
                   "Image to Image": "gpt-image-2-6/sunburst-image-to-image"}  # edit / source-image route
PINNED_DEFAULT = PINNED_DEFAULTS["Text to Image"]
KNOWN_DEFAULTS = {"gpt-image": PINNED_DEFAULT}  # last-resort default (N43)
DEFAULT_VARIANT = "sunburst"
DEFAULT_QUALITY = "medium"  # the KIE request field is `quality`; this is its default when the caller names none
QUALITY_ENUM = ("low", "medium", "high", "xhigh", "max", "auto")
PICTURE_PRICE_UNITS = ("per-image", "per-job")  # a picture price; same pair Skill 83 image_plan accepts
PRICE_EVIDENCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "references", "kie-default-price-evidence.json")
DEFAULT_CAPS = {"gpt-image": ["Text to Image", "Image to Image"]}
LATEST_TTL = CATALOG_TTL
REGISTRY_STALE_DAYS = 30

_FAMILY_RULES = [  # ordered; first match wins. ponytail: new vendors fall to the generic first-word rule below
    (r"^(gpt-image|4o-image)", "gpt-image"), (r"^bytedance/(v\d|seedance)", "seedance"),
    (r"^(bytedance/)?seedream", "seedream"), (r"^(ai-music-api|suno)", "suno"), (r"^veo", "veo"),
    (r"^google/imagen", "imagen"), (r"^(google/)?nano-banana", "nano-banana"),
    (r"^google/gemini-.*tts", "gemini-tts"), (r"^(google/)?gemini-omni", "gemini-omni"),
    (r"^gemini", "gemini"), (r"^gpt-\d", "gpt-chat"), (r"^claude", "claude"),
    (r"^grok-imagine", "grok-imagine"), (r"^grok", "grok"), (r"^qwen", "qwen"), (r"^kling", "kling"),
    (r"^wan/", "wan"), (r"^(hailuo|minimax)", "hailuo"), (r"^happyhorse", "happyhorse"),
    (r"^pixverse", "pixverse"), (r"^ideogram", "ideogram"), (r"^flux", "flux"), (r"^z-image", "z-image"),
    (r"^elevenlabs", "elevenlabs"), (r"^topaz", "topaz"), (r"^recraft", "recraft"), (r"^runway", "runway"),
    (r"^omnihuman", "omnihuman"), (r"^kimi", "kimi"), (r"^deepseek", "deepseek"),
]

# Gemini Omni video is no longer used (owner order 2026-12-29): a request that names any video id of it is
# made with HappyWan, 480P by default and 720P at most. Its voice and character endpoints are not video.
HAPPYWAN = "happywan/video"
_OMNI_VIDEO_RE = re.compile(r"gemini[-_ ]?omni(?![-_ ]?(?:audio|character))", re.I)
_HAPPYWAN_SIZES = {"": "480P", "360P": "480P", "480P": "480P", "720P": "720P", "1080P": "720P", "2K": "720P", "4K": "720P"}
_OMNI_RENAMED = {"image_urls": "reference_image_urls", "generate_audio": "audio"}
_HAPPYWAN_FIELDS = ("prompt", "first_frame_url", "last_frame_url", "reference_image_urls", "reference_video_urls",
                    "reference_audio_urls", "reference_task_type", "resolution", "aspect_ratio", "duration", "audio",
                    "output_format", "return_last_frame", "nsfw_checker")

def is_omni_video(model):
    return isinstance(model, str) and bool(_OMNI_VIDEO_RE.search(model))

def happywan_size(asked):
    """480P, or 720P for anything larger; None for a size word nobody sells."""
    return _HAPPYWAN_SIZES.get("" if asked is None else _norm_size(asked))

def happywan_input(model, inp):
    """-> (happywan/video input, one-line notice) for an old Gemini Omni video input; KieError when HappyWan can not do it."""
    def refuse(why):
        raise KieError("not_on_happywan", "%s is no longer used and its replacement %s %s. Nothing was sent." % (
            model, HAPPYWAN, why))
    out, dropped = {}, []
    for k, v in inp.items():
        name = _OMNI_RENAMED.get(k, k)
        if k in ("seed", "seeds"):
            dropped.append(k)
        elif name in out:
            refuse("takes %s only once" % name)
        elif name in _HAPPYWAN_FIELDS:
            out[name] = v
        elif v not in (None, "", [], {}):
            refuse("can not use %s" % k)
    size = happywan_size(out.get("resolution"))
    if size is None:
        refuse("is not made at %r; ask for 480P or 720P" % (out["resolution"],))
    secs = str(out.get("duration")).strip()
    secs = int(float(secs)) if re.fullmatch(r"\d+(\.0+)?", secs) else 0  # Gemini Omni took "8"; HappyWan takes 8
    if not 2 <= secs <= 45:
        refuse("needs a length in whole seconds from 2 to 45 (got %r)" % (out.get("duration"),))
    if (out.get("first_frame_url") or out.get("last_frame_url")) and any(
            out.get("reference_%s_urls" % kind) for kind in ("image", "video", "audio")):
        refuse("does not take a first or last picture together with reference pictures, videos or sounds")
    if out.get("reference_video_urls"):
        refuse("bills the seconds of the videos you send too, so this price is not known; ask for %s by name" % HAPPYWAN)
    asked, out["resolution"], out["duration"] = out.get("resolution"), size, secs
    if out.get("aspect_ratio") == "auto":
        out["aspect_ratio"] = "adaptive"
    capped = "" if not asked or _norm_size(asked) in ("360P", "480P", "720P") else " (asked for %s; 720P is the most)" % asked
    return out, "%s is no longer used; this run uses %s at %s instead%s%s." % (
        model, HAPPYWAN, size, capped, "; %s is not sent" % " and ".join(dropped) if dropped else "")

_STOP = {"text", "to", "image", "video", "edit", "editing", "i2i", "t2i", "v2v", "api", "images"}
_VERSION_RE = re.compile(r"(?:^|[/_-]|(?<=[a-z]))v?(\d+(?:[._-]\d+)*)(?=$|[/_-])")


def family_of(model_id):
    mid = (model_id or "").lower()
    for pat, fam in _FAMILY_RULES:
        if re.match(pat, mid):
            return fam
    m = re.match(r"[a-z]+", mid.split("/")[0])
    return m.group(0) if m else "other"


def version_of(model_id):
    """Numeric generation encoded in the id ('2-5' -> [2, 5]), else None."""
    m = _VERSION_RE.search((model_id or "").lower())
    return [int(x) for x in re.split(r"[._-]", m.group(1))] if m else None


def variant_of(model_id):
    """Variant word(s) left after dropping family, version and task words ('sunburst'), else None."""
    mid = (model_id or "").lower()
    fam = family_of(mid)
    m = _VERSION_RE.search(mid)
    rest = mid[:m.start()] + "/" + mid[m.end():] if m else mid
    drop = _STOP | set(re.split(r"[^a-z0-9]+", fam))
    head, _, tail = rest.partition("/")
    if tail and not re.search(r"\d", head) and not set(re.split(r"[^a-z0-9]+", head)) <= drop:
        rest = tail  # provider namespace ('google/', 'bytedance/'), not a variant
    toks = [t for t in re.split(r"[^a-z0-9]+", rest) if t and not t.isdigit() and t not in drop]
    return "-".join(toks) or None


def _vkey(v):
    v = list(v or [])
    while v and v[-1] == 0:
        v.pop()
    return tuple(v)


_PER_SECOND_RE = re.compile(
    r"(?i)credits?\b[^\n]{0,40}?(?:/|\uff0f|\bper\s+(?:video[\s-])?)\s*(?:s|sec|second)s?\b|\b1[\s-]second\b")
_PER_TOKENS_RE = re.compile(r"(?i)tokens?\b|/\s*1?\s*m\b|per\s+m\b")
_PER_KCHARS_RE = re.compile(r"(?i)per\s+1,?000\s+characters|per\s+1\s*k\s+characters")
_PER_CHAR_RE = re.compile(r"(?i)\bper\s+character\b")
_PER_IMAGE_RE = re.compile(r"(?i)credits?\b[^\n]{0,30}?(?:per|/)\s*image\b")
# Units that scale with --units: seconds of output, thousands of characters, images, millions of tokens.
SCALING_UNITS = ("per-second", "per-1k-chars", "per-image", "per-1m-tokens")


def parse_pricing(raw):
    """Prose pricingDesc -> {credits_min, credits_max, unit, all}. Numbers are credits only (never USD).
    unit: per-1m-tokens, per-second ('credits/s', 'credits / sec', 'credits per video second', '1 second of
    video costs'), per-1k-chars (TTS), per-image, free-as-per-job, else per-job. A duration price such as
    'A 5-second video costs 160 credits' or '5s at 720p costs 12 credits per video' is per-job (that clip)."""
    text = raw if isinstance(raw, str) else ""
    nums = [float(x.replace(",", "")) for x in
            re.findall(r"(?i)(\d[\d,]*(?:\.\d+)?)\s*(?:kie\s+)?credits?\b", text)]
    if not nums and re.search(r"(?i)\bfree\b", text):
        nums = [0.0]
    unit = ("per-1m-tokens" if _PER_TOKENS_RE.search(text) else
            "per-second" if _PER_SECOND_RE.search(text) else
            "per-1k-chars" if _PER_KCHARS_RE.search(text) else
            "per-character" if _PER_CHAR_RE.search(text) else
            "per-image" if _PER_IMAGE_RE.search(text) else "per-job")
    if unit == "per-1m-tokens":
        # Token-billed prose states the rate once and follows with bare figures: "cached text input 225 ($1.125)".
        nums += [float(x.replace(",", "")) for x in _TOKEN_BARE_FIG_RE.findall(text)]
    return {"credits_min": min(nums) if nums else None, "credits_max": max(nums) if nums else None,
            "unit": unit, "all": nums}


def is_picture_priced(raw):
    """True when a pricingDesc is a per-picture price (see PICTURE_PRICE_UNITS), false for tokens, seconds, characters."""
    return parse_pricing(raw)["unit"] in PICTURE_PRICE_UNITS


def load_price_evidence(path=None, strict=False):
    """KIE's published per-picture reference table for token-billed GPT Image models.

    A missing, unreadable or non-object file gives {} (callers then refuse: no row means no picture price);
    strict=True raises ValueError naming the file instead (the check script treats that as "could not run")."""
    p = path or PRICE_EVIDENCE
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            raise ValueError("not a JSON object")
    except (OSError, ValueError) as exc:
        if strict:
            raise ValueError("price evidence %s is unusable: %s" % (os.path.basename(p), exc)) from exc
        return {}
    return d


def reference_table(evidence, model):
    """{quality: {tier: credits}} published for this exact model id, else None (no row means no picture price)."""
    for t in (evidence or {}).get("tables") or []:
        if model in (t.get("models") or []):
            return t.get("credits_per_picture")
    return None


def estimate_credits(parsed, units=1):
    """Conservative estimate: the highest listed tier. Scaling units (seconds, thousand characters, images,
    million tokens) multiply it by `units`; per-job prices do not."""
    top = parsed.get("credits_max")
    if top is None:
        return None
    return round(top * (units if parsed.get("unit") in SCALING_UNITS else 1), 4)


def preflight_amount(credits):
    """price x 1.30, rounded up to 0.01 credit."""
    return None if credits is None else math.ceil(round(credits * PREFLIGHT_MULT * 100, 6)) / 100.0


# ------------------------------------------------------------- price engine (K3)
# One exact request (model id, task kind, quality/mode, length/seconds, size, quantity,
# input/output length, characters, tokens) against one catalog price text -> the HIGHEST SAFE cost,
# or a refusal (no paid request). Every unit the live catalog shows: per-job, per-image, per-second
# (input + output length), per-1k-chars / per-character, per-1m-tokens; tiers by quality/mode,
# length, size and quantity. Unknown unit/tier, missing price, stale saved copy or an incomplete
# request refuses; nothing is ever guessed and no default price is used.
PRICE_UNITS = ("per-job", "per-image", "per-second", "per-1k-chars", "per-character", "per-1m-tokens")
_UNKNOWN_PRICE_UNITS = ("per-megapixel", "per-minute", "per-model")
_NUM = r"\d[\d,]*(?:\.\d+)?"

_UNIT_PATTERNS = (
    ("per-1m-tokens", re.compile(r"(?i)tokens?\b|/\s*1\s*m\b|\bper\s+m\b|\bper\s+million\s+tokens?\b")),
    ("per-second", re.compile(r"(?i)(?:/|／)\s*(?:s|sec|second)s?\b|\bper\s+(?:video[\s-])?seconds?\b"
                              r"|\bper\s+sec\b|\b1[\s-]second\b")),
    ("per-1k-chars", re.compile(r"(?i)\bper\s+1,?000\s+characters?\b|\bper\s+1\s*k\s+characters?\b")),
    ("per-character", re.compile(r"(?i)\bper\s+character\b")),
    ("per-image", re.compile(r"(?i)(?:per|/)\s*(?:output\s+|(?:≤|<=)?\s*\d+(?:\.\d+)?\s*[kK]\s+)?images?"
                             r"\b(?![\w-]|\s+(?:to|into|editing)\b)")),
    ("per-megapixel", re.compile(r"(?i)\bper\s+(?:mega)?pixels?\b|\bper\s+mp\b|/megapixel")),
    ("per-minute", re.compile(r"(?i)\bper\s+minute\b")),
    ("per-model", re.compile(r"(?i)\bper\s+model\b")),
)
_FREE_WORD_RE = re.compile(r"(?i)\bfree\b")
_CREDIT_FIG_RE = re.compile(r"(?i)(%s)\s*(?:kie\s+)?credits?\b" % _NUM)
# Token-billed texts state the rate once and follow with bare figures: "cached text input 225 ($1.125)".
_TOKEN_BARE_FIG_RE = re.compile(r"(?<![$\d.,])(\d[\d,]*(?:\.\d+)?)\s*(?=\(\s*[≈~]?\s*\$)" )
_BILLS_IO_RE = re.compile(
    r"(?is)generated\s+video\s+duration\s*\+\s*input\s+video\s+duration"
    r"|input\s+video\s+duration\s*\+\s*(?:output|generated)\s+video\s+duration"
    r"|price\s*[×x*]\s*\(\s*input\s*\+\s*output\s*\)"
    r"|input\s+video\s+seconds\s+are\s+billed\s+at\s+the\s+same\s+rate"
    r"|video\s+input\s+is\s+charged\s+at\s+the\s+corresponding\s+resolution\s+rate")
_VALUE_LIST_RE = re.compile(
    r"(?i)((?:≤|<=)?%s(?:\s*/\s*(?:≤|<=)?%s)+)\s*(?:kie\s+)?credits?[^;\n]{0,160}?"
    r"\bfor\s+((?:%s(?:\s*/\s*%s)+))\s*s\b[^;\n]{0,60}?\bat\s+(\d+)\s*p\b"
    % (_NUM, _NUM, _NUM, _NUM))
_SECTION_RE = re.compile(r"(?i)^\s*(without|with)\s+video\s+input\s*:?\s*$")
_SENT_RE = re.compile(r"(?<!\d)\.(?!\d)")
_ADDON_RE = re.compile(r"(?i)\b(?:input\s+images?|additional\s+image\s+input|additional\s+images?|extra\s+images?)\b")
_SIZE_TOKEN_RE = re.compile(r"(?i)(?:(≤|<=)\s*)?(\d+(?:\.\d+)?)\s*([kp])(?![a-z0-9])")
_UP_TO_RE = re.compile(r"(?i)(?:up\s+to|upto|max(?:imum)?|at\s+most|can\s+be\s+up\s+to)\s*$")
_DUR_RE = re.compile(r"(?i)(\d+(?:\.\d+)?)\s*-?\s*(?:seconds?|secs?|s)\b")
_DUR_FOLLOW_RE = re.compile(r"(?i)\b(?:for|per)\s+(?:a\s+)?(\d+(?:\.\d+)?)\s*-?\s*(?:seconds?|secs?|s)\b")
_DUR_ONE_VIDEO_RE = re.compile(r"(?i)^\s*of\s+(?:the\s+)?video\b")
_COMBO_RE = re.compile(r"(?i)(\d+(?:\.\d+)?)\s*s\s+(?:at\s+)?(\d+)\s*p\b")
_QTY_RE = re.compile(r"(?i)(\d+)\s*\+\s*(?:images?|videos?|pictures?|outputs?|items?)\b"
                     r"|(\d+)\s*[-–]\s*(\d+)\s*(?:images?|videos?|pictures?|outputs?|items?)\b")
_LABEL_PATTERNS = (
    re.compile(r"(?i)\b(lite|fast|quality|standard|pro|max)\s+mode\b"),
    re.compile(r"(?i)\b(low|medium|high|xhigh|max|turbo|balanced)\s+quality\b"),
    re.compile(r"(?i)\bfor\s+(turbo|balanced|quality)\b"),
    re.compile(r"(?i)\b(lite|fast|standard|pro)\s+(?=\d+(?:\.\d+)?\s*s\b)"),
    re.compile(r"(?i)\(\s*(standard|pro|lite|fast)\s*\)"),
    re.compile(r"(?im)^\s*(standard|pro|lite|fast|quality)\s*[:：]"),
    re.compile(r"\b(Turbo|Balanced|Quality)\b(?!\s+v?\d)"),
)
_ROLE_PRE_RE = re.compile(
    r"(?i)(cache\s+writes?|cached\s+(?:text\s+|image\s+|audio\s+)?input|cached\s+input|audio\s+output"
    r"|image\s+output|text\s+output|output|image\s+input|text\s+input|audio\s+input|input)\b")
_ROLE_FOLLOW_RE = re.compile(
    r"(?i)(?:per\s+(?:million|m|1\s*m)|/\s*1?\s*m)\s+"
    r"(input|output|audio\s+output|cached\s+input|cache\s+writes?)\b")
_LINE_LEAD_SIZE_RE = re.compile(
    r"(?i)^\s*(?:[•\-•]\s*)?((?:≤|<=)?\d+(?:\.\d+)?\s*[kKpP]"
    r"(?:\s*/\s*(?:≤|<=)?\d+(?:\.\d+)?\s*[kKpP])*)\s*(?::|：|—|–|-)")


def _unit_in(text):
    t = text or ""
    for unit, rx in _UNIT_PATTERNS:
        if rx.search(t):
            return unit
    return None


def _doc_unit(text):
    return _unit_in(text) or "per-job"


def _norm_size(val):
    v = str(val).strip().replace(" ", "").upper()
    if v.startswith("<="):
        v = "≤" + v[2:]
    return v


def _size_parts(v):
    v = _norm_size(v)
    le = v.startswith("≤")
    if le:
        v = v[1:]
    m = re.match(r"^(\d+(?:\.\d+)?)([KP])$", v)
    return (le, float(m.group(1)), m.group(2)) if m else (False, None, None)


def _size_ok(spec_sizes, req_size):
    """A request size matches an untagged tier, an exact tier, a list (1K/2K) or a ceiling (≤2K)."""
    r = _norm_size(req_size)
    rl, rn, ru = _size_parts(r)
    for s in spec_sizes or []:
        sl, sn, su = _size_parts(s)
        if sn is None or rn is None:
            if _norm_size(s) == r:
                return True
            continue
        if su != ru:
            continue
        if (sl and rn <= sn) or (not sl and rn == sn):
            return True
    return False


def _sizes_in(text):
    out = []
    t = text or ""
    for m in _SIZE_TOKEN_RE.finditer(t):
        if _UP_TO_RE.search(t[max(0, m.start() - 16):m.start()]):
            continue  # "up to 3 K resolution" is a capability limit, not a price tier
        if re.match(r"(?i)\s*(?:characters?|seconds?|credits?)\b", t[m.end():m.end() + 12]):
            continue  # "1 K characters" / "1 K seconds" is a rate basis, not a resolution tier
        val = ("≤" if m.group(1) else "") + m.group(2) + m.group(3).upper()
        if val not in out:
            out.append(val)
    return out


def _top_comma_cut(text, keep):
    """Cut a figure's neighbour text at the last top-level comma (outside parentheses):
    keep='before' -> this tier's own description; keep='after' -> the next/previous tier's prefix.
    '8 credits for 1K, 16 credits for 4K' and '($0.015), Standard 10s 768P' separate tiers at that comma."""
    depth, idx = 0, -1
    for i, ch in enumerate(text or ""):
        if ch == "(":
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
        elif ch == "," and depth == 0:
            idx = i
    t = text or ""
    if idx < 0:
        return t
    return t[:idx] if keep == "before" else t[idx + 1:]


def _durations_in(text, following=False):
    out = []
    rx = _DUR_FOLLOW_RE if following else _DUR_RE
    t = text or ""
    for m in rx.finditer(t):
        if not following:
            pre = t[max(0, m.start() - 20):m.start()]
            if _UP_TO_RE.search(pre):
                continue
            if float(m.group(1)) == 1.0 and _DUR_ONE_VIDEO_RE.match(t[m.end():m.end() + 24]):
                continue  # "generating 1 second of video" is the rate basis, not a duration tier
        val = float(m.group(1))
        if val not in out:
            out.append(val)
    return out


def _combos_in(text):
    out = []
    for m in _COMBO_RE.finditer(text or ""):
        t = (float(m.group(1)), m.group(2) + "P")
        if t not in out:
            out.append(t)
    return out


def _label_in(text):
    t = text or ""
    for rx in _LABEL_PATTERNS:
        m = rx.search(t)
        if m:
            return m.group(1).lower()
    return None


def _audio_in(text):
    t = text or ""
    if re.search(r"(?i)\bno\s*/\s*with\s+audio\b", t):
        return None  # "no/with audio" = one price for both
    no = bool(re.search(r"(?i)\bno[-\s]+(?:native\s+)?audio\b", t))
    yes = bool(re.search(r"(?i)\bwith\s+(?:native\s+)?audio\b", t))
    return None if no == yes else yes


def _video_input_in(text):
    t = text or ""
    no = bool(re.search(r"(?i)\bno\s+video(?:\s+input)?\b|\bwithout\s+video\s+input\b", t))
    yes = bool(re.search(r"(?i)\bwith\s+video\s+input\b|\bwith\s+video\b(?!\s*=)|"
                         r"\bvideo\s+input\s+required\b|\bwith\s+input\s+videos?\b", t))
    return None if no == yes else yes


def _qty_tier_in(text):
    m = _QTY_RE.search(text or "")
    if not m:
        return None
    if m.group(1):
        return {"min": int(m.group(1)), "max": None}
    return {"min": int(m.group(2)), "max": int(m.group(3))}


def _canon_role(word):
    w = re.sub(r"\s+", " ", (word or "").lower())
    if w.startswith("cached"):
        return "cached_input"
    if w.startswith("cache"):
        return "cache_write"
    if w.endswith("output"):
        return "output"
    if w.endswith("input"):
        return "input"
    return "any"


def _role_in(following, preceding, fallback):
    m = _ROLE_FOLLOW_RE.search(following or "")
    if m:
        return _canon_role(m.group(1))
    for t in (preceding, fallback):
        ms = list(_ROLE_PRE_RE.finditer(t or ""))
        if ms:
            return _canon_role(ms[-1].group(1))
    return "any"


def _extract_fields(text):
    t = text or ""
    return {"sizes": _sizes_in(t), "durations": _durations_in(t, False),
            "dur_follow": _durations_in(t, True), "label": _label_in(t),
            "audio": _audio_in(t), "video_input": _video_input_in(t), "qty": _qty_tier_in(t)}


def _line_fields(line):
    m = _LINE_LEAD_SIZE_RE.match(line or "")
    return {"sizes": _sizes_in(m.group(1)) if m else [], "durations": [], "dur_follow": [],
            "label": _label_in(line), "audio": None, "video_input": None, "qty": None}


def parse_price_entries(raw):
    """Pricing prose -> {unit, entries, addons, bills_input_plus_output, doc_unit, has_credits}.

    Each entry: {credits, unit, tiers: {size, seconds, label, audio, video_input, qty, combos, role}}.
    Unit resolution: local phrase after the figure, then before it, clause, sentence, else the
    document unit. Optional add-ons ("input images cost ...") are kept apart from the base price."""
    text = raw if isinstance(raw, str) else ""
    doc_unit = _doc_unit(text)
    entries, addons = [], []
    bills = bool(_BILLS_IO_RE.search(text))
    section_vi = None
    bare_tokens = doc_unit == "per-1m-tokens"

    def figs_in(s):
        ms = list(_CREDIT_FIG_RE.finditer(s))
        if bare_tokens:
            spans = [(m.start(), m.end()) for m in ms]
            for bm in _TOKEN_BARE_FIG_RE.finditer(s):
                if not any(a <= bm.start() < b for a, b in spans):
                    ms.append(bm)
            ms.sort(key=lambda m: m.start())
        return ms

    def has_fig(s):
        return bool(_CREDIT_FIG_RE.search(s) or (bare_tokens and _TOKEN_BARE_FIG_RE.search(s)))

    def push(bucket, credits, unit, tiers):
        bucket.append({"credits": credits, "unit": unit,
                       "tiers": {k: v for k, v in tiers.items() if v not in (None, [], {})}})

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        sec = _SECTION_RE.match(line)
        if sec:
            section_vi = sec.group(1).lower() == "with"
            continue
        if not has_fig(line):
            continue
        line_fields = _line_fields(line)
        for sent in _SENT_RE.split(line):
            sent = sent.strip()
            if not sent or not has_fig(sent):
                continue
            for m in list(_VALUE_LIST_RE.finditer(sent)):
                vals = [float(x.replace(",", "")) for x in re.split(r"\s*/\s*", m.group(1))]
                lens = [float(x) for x in re.split(r"\s*/\s*", m.group(2))]
                size = m.group(3).upper() + "P"
                if len(vals) == len(lens):
                    for v, d in zip(vals, lens):
                        push(entries, v, doc_unit, {"size": [size], "seconds": [d]})
                    sent = sent[:m.start()] + " " * (m.end() - m.start()) + sent[m.end():]
            for seg in [s.strip() for s in sent.split(";")]:
                if not seg or not has_fig(seg):
                    continue
                fseg = _extract_fields(seg)
                for sub in [s.strip() for s in re.split(r"[|•]", seg)]:
                    if not sub or not has_fig(sub):
                        continue
                    fsub = _extract_fields(sub)
                    figs = figs_in(sub)
                    for i, fm in enumerate(figs):
                        preceding_raw = sub[(figs[i - 1].end() if i else 0):fm.start()]
                        following_raw = sub[fm.end():(figs[i + 1].start() if i + 1 < len(figs) else len(sub))]
                        # a comma between tiers separates this tier's own text from its neighbour's prefix
                        preceding = _top_comma_cut(preceding_raw, "after")
                        following = _top_comma_cut(following_raw, "before")
                        fpre, ffollow = _extract_fields(preceding), _extract_fields(following)
                        cred = float(fm.group(1).replace(",", ""))

                        def pick(key):
                            for src in (ffollow, fpre, fsub, fseg, line_fields):
                                v = src.get(key)
                                if v not in (None, [], {}):
                                    return v
                            return None

                        # a following duration counts only as "for/per N s"; "/ 10 s" belongs to the next tier
                        durations = next((v for v in (ffollow["dur_follow"], fpre["durations"],
                                                      fsub["durations"], fseg["durations"]) if v), None)
                        sizes = pick("sizes")
                        label = pick("label")
                        audio = pick("audio")
                        vi = pick("video_input")
                        if vi is None:
                            vi = section_vi
                        qty = fpre["qty"] or fsub["qty"] or fseg["qty"] or ffollow["qty"]
                        unit = (_unit_in(following) or _unit_in(preceding) or _unit_in(sub)
                                or _unit_in(seg) or doc_unit)
                        combos = _combos_in(preceding) or _combos_in(following)
                        addon = bool(_ADDON_RE.search(preceding) or _ADDON_RE.search(sub))
                        role = _role_in(following, preceding, sub) if unit == "per-1m-tokens" else None
                        tiers = {"size": sizes, "seconds": durations, "label": label, "audio": audio,
                                 "video_input": vi, "qty": qty, "combos": combos, "role": role}
                        push(addons if addon else entries, cred, unit, tiers)
    if not entries and not addons and _FREE_WORD_RE.search(text) and not _CREDIT_FIG_RE.search(text):
        entries.append({"credits": 0.0, "unit": "per-job", "tiers": {}})
    return {"unit": parse_pricing(text)["unit"], "doc_unit": doc_unit, "entries": entries,
            "addons": addons, "bills_input_plus_output": bills,
            "has_credits": bool(_CREDIT_FIG_RE.search(text) or _FREE_WORD_RE.search(text) or entries)}


def _norm_request(req):
    r = req if isinstance(req, dict) else {}

    def first(*keys):
        for k in keys:
            if r.get(k) is not None:
                return r.get(k)
        return None

    return {"task_kind": r.get("task_kind"), "quality": r.get("quality"), "mode": r.get("mode"),
            "size": first("size", "resolution"),
            "output_length": first("output_length", "output_seconds", "length", "seconds", "duration"),
            "input_length": first("input_length", "input_seconds", "input_duration"),
            "quantity": first("quantity", "n", "count"),
            "characters": first("characters", "chars", "text_length"),
            "tokens": r.get("tokens"), "input_tokens": r.get("input_tokens"),
            "output_tokens": r.get("output_tokens"), "cached_tokens": r.get("cached_tokens"),
            "audio": r.get("audio"), "video_input": r.get("video_input"),
            "max_mode": r.get("max_mode")}


def _positive_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0


def _combos_match(combos, req):
    rd, rs = req.get("output_length"), req.get("size")
    for sec, sz in combos:
        if rd is not None and float(rd) != float(sec):
            continue
        if rs is not None and not _size_ok([sz], rs):
            continue
        return True
    return False


def _entry_matches(e, req):
    t = e.get("tiers") or {}
    if t.get("combos"):
        if not _combos_match(t["combos"], req):
            return False
    else:
        if t.get("size") and req.get("size") is not None and not _size_ok(t["size"], req["size"]):
            return False
        if t.get("seconds") and req.get("output_length") is not None:
            if float(req["output_length"]) not in t["seconds"]:
                return False
    label = t.get("label")
    if label:
        if label == "max" and req.get("max_mode") is False:
            return False
        want = [str(x).strip().lower() for x in (req.get("quality"), req.get("mode")) if x]
        if want and label not in want:
            return False
    if t.get("audio") is not None and req.get("audio") is not None and bool(t["audio"]) != bool(req["audio"]):
        return False
    if t.get("video_input") is not None and req.get("video_input") is not None:
        if bool(t["video_input"]) != bool(req["video_input"]):
            return False
    q = t.get("qty")
    if q:
        qty = float(req.get("quantity") or 1)
        if qty < q["min"] or (q.get("max") is not None and qty > q["max"]):
            return False
    return True


def _entry_cost(e, req, spec):
    """-> (cost, code, reason). None cost = cannot bound this matched tier (no paid request)."""
    u, rate = e.get("unit"), float(e.get("credits") or 0.0)
    qty = float(req.get("quantity") or 1)
    t = e.get("tiers") or {}
    if u in ("per-job", "per-image"):
        return round(rate * qty, 4), None, None
    if u == "per-1k-chars":
        ch = req.get("characters")
        if ch is None:
            return None, "price_request_incomplete", "characters required for a per-1,000-characters price"
        return round(rate * math.ceil(float(ch) / 1000.0) * qty, 4), None, None
    if u == "per-character":
        ch = req.get("characters")
        if ch is None:
            return None, "price_request_incomplete", "characters required for a per-character price"
        return round(rate * float(ch) * qty, 4), None, None
    if u == "per-second":
        out, inp = req.get("output_length"), req.get("input_length")
        if out is None:
            return None, "price_request_incomplete", "length/seconds (output) required for a per-second price"
        out = float(out)
        inp = float(inp) if inp is not None else 0.0
        vi = t.get("video_input")
        if vi is True:
            if req.get("video_input") is True and req.get("input_length") is None:
                return None, "price_request_incomplete", "input_length required when video input is billed"
            secs = out + inp
        elif vi is False:
            secs = out
        else:
            secs = out + inp if spec.get("bills_input_plus_output") else out
        return round(rate * secs * qty, 4), None, None
    return None, "price_unit_unknown", "pricing unit %r has no bounded cost" % (u,)


def _token_cost(entries, req, qty):
    rates = {}
    for e in entries:
        role = (e.get("tiers") or {}).get("role") or "any"
        rates[role] = max(rates.get(role, 0.0), float(e["credits"]))
    any_rate = rates.get("any")
    if any(req.get(k) is not None for k in ("input_tokens", "output_tokens", "cached_tokens")):
        it, ot, ct = (float(req.get("input_tokens") or 0), float(req.get("output_tokens") or 0),
                      float(req.get("cached_tokens") or 0))
        if it <= 0 and ot <= 0 and ct <= 0:
            return None, "price_request_incomplete", "a positive token count is required for a per-million-tokens price"
        total = 0.0
        for role, tok in (("cached_input", ct), ("input", it), ("output", ot)):
            if tok <= 0:
                continue
            rate = rates.get(role)
            if rate is None and role == "cached_input":
                rate = rates.get("input", any_rate) or (max(rates.values()) if rates else None)
            if rate is None:
                rate = any_rate
            if rate is None:
                return None, "price_tier_unknown", "no %s token rate in the price text" % role.replace("_", " ")
            total += rate * tok / 1e6
        return round(total * qty, 4), None, None
    if req.get("tokens") is not None:
        allr = [v for v in rates.values() if v is not None]
        if not allr:
            return None, "price_unavailable", "no token rate in the price text"
        return round(max(allr) * float(req["tokens"]) / 1e6 * qty, 4), None, None
    return None, "price_request_incomplete", "tokens (or input_tokens/output_tokens) required for a per-million-tokens price"


def _req_text(req):
    return ", ".join("%s=%r" % (k, v) for k, v in req.items() if v not in (None, ""))


def _matched_view(matched):
    out = []
    for e in sorted(matched, key=lambda x: (-float(x.get("cost") if x.get("cost") is not None else x["credits"]),
                                            float(x["credits"]))):
        t = e.get("tiers") or {}
        out.append({"credits": e["credits"], "unit": e["unit"], "cost": e.get("cost"),
                    "tiers": {k: t[k] for k in ("role", "label", "size", "seconds", "audio",
                                                "video_input", "qty", "combos") if t.get(k) not in (None, [], {})}})
    return out[:20]


def _tier_inventory(spec):
    out = {}
    for k in ("label", "size", "seconds", "audio", "video_input", "qty", "combos", "role"):
        vals = []
        for e in spec.get("entries") or []:
            v = (e.get("tiers") or {}).get(k)
            if v not in (None, [], {}):
                s = repr(v) if isinstance(v, (list, dict)) else str(v)
                if s not in vals:
                    vals.append(s)
        if vals:
            out[k] = vals
    return out


def quote_price(raw, request):
    """Highest safe cost for one exact request against one catalog price text; or a refusal."""
    req = _norm_request(request)

    def refuse(code, msg):
        return {"ok": False, "credits": None, "unit": None, "code": code, "reason": msg, "request": req,
                "matched": [], "bills_input_plus_output": False, "warnings": []}

    for k in ("output_length", "input_length", "quantity", "characters", "tokens",
              "input_tokens", "output_tokens", "cached_tokens"):
        if req.get(k) is not None and not _positive_number(req.get(k)):
            return refuse("price_request_invalid", "%s must be a positive number (got %r); no paid request" % (k, req.get(k)))
    for k in ("audio", "video_input", "max_mode"):
        if req.get(k) is not None and not isinstance(req.get(k), bool):
            return refuse("price_request_invalid", "%s must be true or false; no paid request" % k)
    for k in ("quality", "mode", "size"):
        if req.get(k) is not None and not isinstance(req.get(k), str):
            return refuse("price_request_invalid", "%s must be a string; no paid request" % k)

    text = raw if isinstance(raw, str) else ""
    spec = parse_price_entries(text)
    if not spec["entries"]:
        u = _unit_in(text)
        if u in _UNKNOWN_PRICE_UNITS:
            return refuse("price_unit_unknown", "pricing text prices in %s, which has no bounded cost; no paid request" % u)
        return refuse("price_unavailable", "pricing text has no credit figure (%r); no paid request"
                      % (text.strip()[:120] or "empty"))
    if any(e["unit"] in _UNKNOWN_PRICE_UNITS for e in spec["entries"]):
        u = next(e["unit"] for e in spec["entries"] if e["unit"] in _UNKNOWN_PRICE_UNITS)
        return refuse("price_unit_unknown", "pricing text prices in %s, which has no bounded cost; no paid request" % u)

    matched, incomplete = [], []
    for e in spec["entries"]:
        if not _entry_matches(e, req):
            continue
        if e["unit"] == "per-1m-tokens":
            matched.append(e)
            continue
        cost, code, why = _entry_cost(e, req, spec)
        if cost is None:
            incomplete.append((code, why))
        else:
            matched.append(dict(e, cost=cost))
    if incomplete:
        return refuse(incomplete[0][0], incomplete[0][1] + "; no paid request")
    if not matched:
        return refuse("price_tier_unknown", "no price tier matches this request (%s); tiers listed: %s; no paid request"
                      % (_req_text(req), json.dumps(_tier_inventory(spec), sort_keys=True)))
    costs = [e["cost"] for e in matched if e.get("cost") is not None]
    tks = [e for e in matched if e["unit"] == "per-1m-tokens"]
    if tks:
        tcost, tcode, twhy = _token_cost(tks, req, float(req.get("quantity") or 1))
        if tcost is None:
            return refuse(tcode, twhy + "; no paid request")
        costs.append(tcost)
    units = sorted({e["unit"] for e in matched})
    unit = units[0] if len(units) == 1 else (spec["doc_unit"] if spec["doc_unit"] in units else "mixed")
    return {"ok": True, "credits": round(max(costs), 4), "unit": unit, "code": None, "reason": None,
            "request": req, "matched": _matched_view(matched), "warnings": [],
            "bills_input_plus_output": spec["bills_input_plus_output"], "entries_matched": len(matched)}


def catalog_record_price(record, request):
    """Exact-request price for one normalized catalog record (K2 shape or raw KIE row)."""
    raw = None
    if isinstance(record, dict):
        pu = record.get("price_units") if isinstance(record.get("price_units"), dict) else {}
        pr = record.get("pricing") if isinstance(record.get("pricing"), dict) else {}
        raw = (pu.get("raw") if pu.get("raw") is not None else
               (pr.get("raw") if pr.get("raw") is not None else
                (record.get("pricingDesc") if record.get("pricingDesc") is not None else record.get("raw"))))
    elif isinstance(record, str):
        raw = record
    return quote_price(raw, request)


# ------------------------------------------------------ single live catalog
def iso_utc(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def catalog_good(models, last_count=0):
    """A catalog read is GOOD only when it is a real, non-short list of usable model rows.
    Anything else keeps the last good copy. -> (good, why, code); a broken list is told apart
    from a short list and never retires a model."""
    if not isinstance(models, list):
        return False, "broken list: model list is not a list", "broken_list"
    if not models:
        return False, "empty model list", "short_list"
    bad = [m for m in models if not (isinstance(m, dict) and isinstance(m.get("model"), str) and m["model"].strip())]
    if bad:
        return False, "broken list: %d of %d rows have no usable model id" % (len(bad), len(models)), "broken_list"
    ids = [m["model"].strip() for m in models]
    if len(set(ids)) != len(ids):
        return False, "broken list: duplicate model ids in %d rows" % len(ids), "broken_list"
    if last_count and last_count >= 5:
        floor = (int(last_count) * SHORT_LIST_NUM + SHORT_LIST_DEN - 1) // SHORT_LIST_DEN
        if len(ids) < floor:
            return False, "short list: %d models, last good had %d (floor %d)" % (len(ids), last_count, floor), "short_list"
    return True, None, None


_LIMIT_KEYS = ("type", "minLength", "maxLength", "minimum", "maximum", "multipleOf", "minItems", "maxItems",
               "maxLength_described")


def _limits_from_fields(fields):
    out = {}
    for k, v in sorted((fields or {}).items()):
        if isinstance(v, dict):
            lim = {kk: v[kk] for kk in _LIMIT_KEYS if kk in v}
            if lim:
                out[k] = lim
    return out


def _enums_from_fields(fields):
    return {k: v["enum"] for k, v in sorted((fields or {}).items())
            if isinstance(v, dict) and isinstance(v.get("enum"), list)}


def schema_from_fields(fields, required, branches, path, method, source, fetched_at, prompt_field=None,
                       additional_properties=None):
    """Endpoint + envelope + required inputs + allowed values + limits, from one schema body or registry row."""
    env = "createTask" if path == JOB_PATH else ("sync" if path else None)
    fields = fields or {}
    out = {"endpoint": {"path": path, "method": method or "post", "envelope": env} if path else None,
           "envelope": env, "required_inputs": list(required or []),
           "allowed_values": _enums_from_fields(fields),
           "limits": _limits_from_fields(fields),
           "input_fields": fields, "branches": branches or [],
           "prompt_field": prompt_field, "schema_source": source, "schema_fetched_at": fetched_at}
    if additional_properties is not None:
        out["additionalProperties"] = additional_properties  # the spec's own closed-object rule, kept
    return out


def normalize_model(row, fetched_at_iso, schema=None, availability="listed", absent_good_reads=0):
    """One normalized catalog record: exact id, capabilities, endpoint/envelope, inputs, allowed values,
    limits, price units, availability and fetched_at. Additive to the raw catalog row."""
    s = schema or {}
    tt = list(row.get("taskType") or [])
    raw = row.get("pricingDesc")
    p = parse_pricing(raw)
    out = {"id": row.get("model"), "title": row.get("title"), "provider": row.get("provider"),
            "capability": tt, "modality": modality_of(tt),
            "endpoint": s.get("endpoint"), "envelope": s.get("envelope"),
            "required_inputs": s.get("required_inputs") or [],
            "allowed_values": s.get("allowed_values") or {},
            "limits": s.get("limits") or {},
            "input_fields": s.get("input_fields") or {},
            "branches": s.get("branches") or [],
            "prompt_field": s.get("prompt_field"),
            "schema_source": s.get("schema_source") or "none",
            "schema_fetched_at": s.get("schema_fetched_at"),
            "price_units": {"raw": raw, "unit": p["unit"], "credits_min": p["credits_min"],
                            "credits_max": p["credits_max"], "credits_estimate": estimate_credits(p)},
            "pricing": {"raw": raw, "status": "ok" if p["all"] else "no-credit-figure",
                        "credits_min": p["credits_min"], "credits_max": p["credits_max"],
                        "unit": p["unit"], "credits_estimate": estimate_credits(p)},
            "availability": availability, "absent_good_reads": int(absent_good_reads or 0),
            "fetched_at": fetched_at_iso}
    if s.get("additionalProperties") is not None:
        out["additionalProperties"] = s["additionalProperties"]
    return out


def record_input_schema(record):
    """Checkable request schema from ONE K2 catalog record: the spec's required inputs, input fields
    (allowed values, type, range, length) and oneOf branches exactly as KIE's live spec stated them."""
    fields = record.get("input_fields") or {}
    allowed = record.get("allowed_values") or {}
    limits = record.get("limits") or {}
    props = {}
    for k in sorted(set(fields) | set(allowed) | set(limits)):
        p = dict(fields.get(k) or {})
        for kk, vv in (limits.get(k) or {}).items():
            p.setdefault(kk, vv)
        if k in allowed:
            p.setdefault("enum", allowed[k])
        props[k] = p
    s = {"type": "object", "required": list(record.get("required_inputs") or []), "properties": props}
    if record.get("additionalProperties") is False:
        s["additionalProperties"] = False  # only when the live spec itself closes the object
    branches = record.get("branches") or []
    if branches:
        s["oneOf"] = []
        for b in branches:
            bs = {"type": "object", "required": list(b.get("required") or []),
                  "properties": {k: dict(v) for k, v in (b.get("fields") or {}).items()}}
            if b.get("additionalProperties") is False:
                bs["additionalProperties"] = False
            s["oneOf"].append(bs)
    return s


def record_spec_gaps(record, payload, label="input"):
    """Name every payload field KIE's live spec gives no rule for; never invents a field or a rule."""
    if not isinstance(payload, dict):
        return []
    fields = record.get("input_fields") or {}
    branch = {}
    for b in record.get("branches") or []:
        branch.update(b.get("fields") or {})
    limits = record.get("limits") or {}
    allowed = record.get("allowed_values") or {}
    closed = record.get("additionalProperties") is False
    gaps = []
    for k in sorted(payload):
        if k not in fields and k not in branch and k not in limits and k not in allowed:
            gaps.append("%s.%s: not declared in KIE's live spec; %s (no rule invented)" % (
                label, k, "additionalProperties=false refuses it" if closed else "accepted with no rule"))
            continue
        info = dict(fields.get(k) or branch.get(k) or {})
        for kk, vv in (limits.get(k) or {}).items():
            info.setdefault(kk, vv)
        if k in allowed:
            info.setdefault("enum", allowed[k])
        if not any(kk in info for kk in _RULE_KEYS):
            gaps.append("%s.%s: KIE's live spec states no type, allowed values, range or length; "
                        "accepted with no rule (none invented)" % (label, k))
        elif (isinstance(payload.get(k), str) and "minLength" not in info and "maxLength" not in info
              and "enum" not in info and "maxLength_described" in info):
            gaps.append("%s.%s: KIE states its length limit (%s) only in the field description, not as a "
                        "schema maxLength; not enforced here (none invented)" % (label, k, info["maxLength_described"]))
    return gaps


def write_dated_snapshot(doc, directory, prefix):
    """Deterministic dated snapshot (<prefix>-YYYY-MM-DD.json) from the one catalog source."""
    os.makedirs(directory, exist_ok=True)
    date = (doc.get("generated_at") or "")[:10] or "undated"
    path = os.path.join(directory, "%s-%s.json" % (prefix, date))
    tmp = "%s.%s.tmp" % (path, uuid.uuid4().hex[:8])
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)
    return path


def _diff_price_view(row):
    u = row.get("price_units") if isinstance(row.get("price_units"), dict) else {}
    p = row.get("pricing") if isinstance(row.get("pricing"), dict) else {}
    raw = u["raw"] if "raw" in u else p.get("raw")
    parsed = parse_pricing(raw)
    cmin = u["credits_min"] if "credits_min" in u else p.get("credits_min")
    cmax = u["credits_max"] if "credits_max" in u else p.get("credits_max")
    if raw is not None:
        cmin = parsed["credits_min"] if cmin is None else cmin
        cmax = parsed["credits_max"] if cmax is None else cmax
    return {"raw": raw,
            "unit": u.get("unit") or p.get("unit") or (parsed["unit"] if raw is not None else None),
            "credits_min": cmin, "credits_max": cmax}


def _diff_cap_view(row):
    return sorted(row["capability"] if row.get("capability") is not None else (row.get("taskType") or []))


def _diff_schema_view(row):
    ep = row.get("endpoint") if isinstance(row.get("endpoint"), dict) else {}
    sps = row.get("schema_paths") if isinstance(row.get("schema_paths"), list) else []
    sp = sps[0] if sps and isinstance(sps[0], dict) else {}
    sch = row.get("schema") if isinstance(row.get("schema"), dict) else {}
    path = ep.get("path") or sch.get("submit_path") or sp.get("path")
    fields = row.get("input_fields") or {}
    return {"endpoint_path": path,
            "envelope": ep.get("envelope") or row.get("envelope") or ("createTask" if path == JOB_PATH else ("sync" if path else None)),
            "required_inputs": sorted(row["required_inputs"] if row.get("required_inputs") is not None else (row.get("required") or [])),
            "input_fields": fields,
            "allowed_values": row["allowed_values"] if row.get("allowed_values") is not None else _enums_from_fields(fields),
            "limits": row["limits"] if row.get("limits") is not None else _limits_from_fields(fields)}


def _field_diff(a, b):
    a, b = a or {}, b or {}
    return {"added": sorted(set(b) - set(a)), "removed": sorted(set(a) - set(b)),
            "changed": sorted(k for k in set(a) & set(b) if a[k] != b[k])}


def catalog_diff(old_doc, new_doc):
    """No-spend what-changed report between two saved catalog snapshots (raw registry or normalized rows)."""
    def rows(doc):
        out = {}
        for r in (doc or {}).get("models") or []:
            if isinstance(r, dict) and r.get("id"):
                out[r["id"]] = r
        return out
    old, new = rows(old_doc), rows(new_doc)
    added, removed = sorted(set(new) - set(old)), sorted(set(old) - set(new))
    prices, caps, schemas, avails = [], [], [], []
    for mid in sorted(set(old) & set(new)):
        o, n = old[mid], new[mid]
        op, np = _diff_price_view(o), _diff_price_view(n)
        if op != np:
            prices.append({"id": mid, "old": op, "new": np})
        oc, nc = _diff_cap_view(o), _diff_cap_view(n)
        if oc != nc:
            caps.append({"id": mid, "old": oc, "new": nc})
        os_, ns = _diff_schema_view(o), _diff_schema_view(n)
        changed = sorted(k for k in os_ if os_[k] != ns[k])
        if changed:
            ent = {"id": mid, "changed": changed,
                   "old": {k: os_[k] for k in changed if k != "input_fields"},
                   "new": {k: ns[k] for k in changed if k != "input_fields"}}
            if "input_fields" in changed:
                ent["fields"] = _field_diff(os_["input_fields"], ns["input_fields"])
            schemas.append(ent)
        ao, an = o.get("availability"), n.get("availability")
        if ao is not None and an is not None and ao != an:
            avails.append({"id": mid, "old": ao, "new": an})
    return {"old_generated_at": (old_doc or {}).get("generated_at"),
            "new_generated_at": (new_doc or {}).get("generated_at"),
            "old_count": len(old), "new_count": len(new), "added": added, "removed": removed,
            "price_changes": prices, "capability_changes": caps, "schema_changes": schemas,
            "availability_changes": avails,
            "changed": bool(added or removed or prices or caps or schemas or avails),
            "spend_credits": 0, "network_used": False}


def _shared_module(name):
    """Import shared-utils/<name>.py (repo checkout or installed skills tree); None when it is not installed."""
    roots = [str(p / "shared-utils") for p in Path(__file__).resolve().parents]
    envd = os.environ.get("OPENCLAW_SKILLS_DIR")
    if envd:
        roots.append(os.path.join(envd, "shared-utils"))
    roots += [os.path.join(os.path.expanduser("~"), ".openclaw", "skills", "shared-utils"),
              "/data/.openclaw/skills/shared-utils"]
    for d in roots:
        if os.path.isfile(os.path.join(d, name + ".py")):
            if os.path.abspath(d) not in sys.path:
                sys.path.insert(0, os.path.abspath(d))
            return importlib.import_module(name)
    return None


def _policy():
    """The ONE canonical prompt policy (shared-utils/prompt_policy.py).

    Never a second band: when the module is missing this returns None and every prompt
    verdict fails closed instead of inventing numbers.
    """
    global _POLICY
    try:
        return _POLICY
    except NameError:
        pass
    _POLICY = _shared_module("prompt_policy")
    return _POLICY


def budget(max_chars):
    """Prompt budget from a verified model max. The policy owns the arithmetic."""
    p = _policy()
    if p is None:
        raise KieError("policy_unavailable",
                       "shared-utils/prompt_policy.py is missing; refusing to invent a prompt band")
    return p.band_numbers(max_chars)


_LIMIT_RE = re.compile(
    r"(?i)(?:maximum|max\.?|up to|limit(?:ed to)?|exceed|not more than)\b[^0-9.\n]{0,30}?(\d[\d,]*)\s*(?:characters?|chars)\b"
    r"|\b0\s*-\s*(\d[\d,]*)\s*characters")


def described_limits(desc):
    """Character limits stated in a field description ('Maximum 20,000 characters'). Lower confidence than maxLength."""
    out = []
    for m in _LIMIT_RE.finditer(desc if isinstance(desc, str) else ""):
        out.append(int((m.group(1) or m.group(2)).replace(",", "")))
    return out


_RULE_KEYS = ("type", "format", "enum", "const", "minLength", "maxLength", "minimum", "maximum",
              "multipleOf", "minItems", "maxItems", "items", "properties", "oneOf", "anyOf", "allOf", "required")


def _finfo(sub):
    keys = ("type", "format", "description", "minLength", "maxLength", "enum", "minimum", "maximum", "multipleOf", "default",
            "minItems", "maxItems", "nullable", "additionalProperties")
    d = {k: sub[k] for k in keys if k in sub}
    if "maxLength" not in d:
        lims = described_limits(sub.get("description"))
        if lims:  # several distinct figures (per-version tables): record all, pick the most common, flag it
            top = max(set(lims), key=lambda v: (lims.count(v), -v))
            d["maxLength_described"] = top
            if len(set(lims)) > 1:
                d["described_limits"] = sorted(set(lims))
    if isinstance(sub.get("items"), dict):
        d["items"] = _finfo(sub["items"])
    if isinstance(sub.get("properties"), dict):
        d["properties"] = {k: _finfo(v) for k, v in sub["properties"].items() if isinstance(v, dict)}
        if sub.get("required"):
            d["required"] = list(sub["required"])
    for kw in ("oneOf", "anyOf", "allOf"):
        if isinstance(sub.get(kw), list):
            d[kw] = [_finfo(b) for b in sub[kw] if isinstance(b, dict)]
    return d


def flatten_input(s):
    """Resolved input schema -> (fields{name: info}, required[], branches[{required, fields}]).
    allOf is merged; oneOf/anyOf branches are kept whole (each carries its own limits)."""
    fields, req, branches = {}, set(s.get("required") or []) if isinstance(s, dict) else set(), []
    if not isinstance(s, dict):
        return fields, [], branches
    for k, sub in (s.get("properties") or {}).items():
        if isinstance(sub, dict):
            fields[k] = _finfo(sub)
    for b in s.get("allOf") or []:
        f, r, br = flatten_input(b)
        fields.update(f), req.update(r), branches.extend(br)
    for kw in ("oneOf", "anyOf"):
        for b in s.get(kw) or []:
            f, r, _ = flatten_input(b)
            br = {"required": sorted(r), "fields": f}
            if b.get("additionalProperties") is False:
                br["additionalProperties"] = False  # branch keeps its own closed-object rule
            branches.append(br)
            for k, v in f.items():
                fields.setdefault(k, v)  # first-seen; the branch keeps its own copy
    return fields, sorted(req), branches


_VERBATIM_ALWAYS = {"lyrics", "lyric", "dialogue", "dialogue_turns", "script", "speech_text"}
_SPEECH_RE = re.compile(r"(?:tts|text-to-speech|dialogue)")


def verbatim_fields(model_id, fields, task_types=()):
    """Fields spoken or sung exactly (TTS text, lyrics). Suno: with a style field, prompt is the lyrics."""
    mid = (model_id or "").lower()
    speech = bool(_SPEECH_RE.search(mid)) or any("speech" in str(t).lower() for t in task_types or [])
    out = [k for k in fields if k.lower() in _VERBATIM_ALWAYS or (speech and k.lower() == "text")]
    if family_of(mid) == "suno" and "prompt" in fields and "style" in fields:
        out.append("prompt")
    return sorted(set(out))


def _field_max(info):
    """-> (max, how, listed): schema maxLength, else per-turn text maxLength of an array of turns, else the described figure."""
    if "maxLength" in info:
        return info["maxLength"], "schema", []
    turn = ((info.get("items") or {}).get("properties") or {}).get("text") or {}
    if "maxLength" in turn:
        return turn["maxLength"], "schema-per-turn", []
    if "maxLength_described" in info:
        return info["maxLength_described"], "description", info.get("described_limits") or []
    return None, None, []


def prompt_field_of(model_id, fields, task_types=()):
    """-> {name, maxLength, verbatim, max_source, limits_listed}. The descriptive prompt field wins; a
    verbatim field is returned (verbatim=True, no floor) only when the model has no descriptive one."""
    verb = verbatim_fields(model_id, fields, task_types)
    pick = None
    if family_of(model_id) == "suno" and "style" in fields:
        pick = "style"
    else:
        pick = next((n for n in ("prompt", "text_prompt", "description", "content", "instruction")
                     if n in fields and n not in verb), None)
    v = False
    if pick is None and verb:
        pick, v = verb[0], True
    if pick is None:
        return {"name": None, "maxLength": None, "verbatim": False, "max_source": None, "limits_listed": []}
    mx, how, listed = _field_max(fields[pick])
    return {"name": pick, "maxLength": mx, "verbatim": v, "max_source": how, "limits_listed": listed}


def registry_input_schema(entry):
    """Rebuild a checkable schema from a registry entry (used when the live schema is unreachable)."""
    s = {"type": "object", "required": list(entry.get("required") or []),
         "properties": dict(entry.get("input_fields") or {})}
    if entry.get("branches"):
        s["oneOf"] = [{"type": "object", "required": b.get("required") or [], "properties": b.get("fields") or {}}
                      for b in entry["branches"]]
    return s


def _policy_rows(model_id, here=None, prefix=False):
    """Yield (owner, entry) for model_id from the policy-owner catalogs 66/67/68.

    Owner order first, then roots; per root the first existing file of the pair
    (owner, alt) wins. One walker so the limit and the band never disagree
    about which row they read (U15c). With ``prefix`` the walker yields every row
    whose canonical id is model_id or sits under it (``<model_id>/...``), which is
    how a family-level owner ruling reaches its individual routes.
    """
    here = here or os.path.dirname(os.path.abspath(__file__))
    roots = [str(par) for par in Path(here).resolve().parents]
    if os.environ.get("OPENCLAW_SKILLS_DIR"):
        roots.append(os.environ["OPENCLAW_SKILLS_DIR"])
    roots += [os.path.join(os.path.expanduser("~"), ".openclaw", "skills"), "/data/.openclaw/skills"]
    if os.environ.get("KIE_POLICY_ROOT") is not None:  # test hook: look only here (empty = no policy owners)
        roots = [os.environ["KIE_POLICY_ROOT"]]
    for owner, alt in (("66-kie-image", "kie-image"), ("67-kie-video", "kie-video"), ("68-kie-audio", "kie-audio")):
        for r in roots:
            for name in (owner, alt):
                p = os.path.join(r, name, "models.json")
                if not (r and os.path.isfile(p)):
                    continue
                try:
                    with open(p) as f:
                        d = json.load(f)
                except (OSError, ValueError):
                    continue
                for e in d.get("models") or d.get("entries") or []:
                    cid = e.get("canonical_model_id") or ""
                    if (cid.startswith(model_id + "/") if prefix else cid == model_id):
                        yield owner, e
                break

def policy_limit(model_id, here=None):
    """Policy-owner prompt limit from sibling skills 66/67/68. -> (max|None, owner|None, owner_confirmed, n43_recorded|None)."""
    for owner, e in _policy_rows(model_id, here):
        if isinstance(e.get("live_schema_cap_chars"), int):  # KIE's live schema supersedes N43's 25,000 (2026-10-05)
            return e["live_schema_cap_chars"], owner, False, e.get("owner_observed_cap_chars")
        if isinstance(e.get("owner_observed_cap_chars"), int):  # N43: owner-confirmed beats stale docs
            return e["owner_observed_cap_chars"], owner, True, e["owner_observed_cap_chars"]
        if isinstance(e.get("vendor_hard_cap_chars"), int):
            return e["vendor_hard_cap_chars"], owner, False, None
        caps = e.get("caps") or {}
        for k in ("text_max_chars", "per_turn_text_max_chars", "combined_text_max_chars", "prompt_max_chars"):
            if isinstance(caps.get(k), int):
                return caps[k], owner, False, None
        return None, None, False, None
    return None, None, False, None

def policy_owner_cap(model_id, here=None):
    """Owner-declared prompt cap from the policy rows -> (cap|None, owner|None).

    Owner ruling 2026-11-08: a declared ``owner_prompt_cap_chars`` is the HIGHEST precedence
    for a prompt-length limit. The vendor's published schema figure is a fact and stays on
    record, but it never grants permission the owner withheld.
    """
    for owner, e in _policy_rows(model_id, here):
        cap = e.get("owner_prompt_cap_chars")
        if isinstance(cap, int) and not isinstance(cap, bool) and cap > 0:
            return cap, owner
        return None, None
    return None, None

def policy_owner_cap_family(model_id, here=None):
    """Owner-declared cap for a route: its exact row first, then its family prefix.

    The owner ruling is recorded once (Skill 66, 2026-11-08): 20,000 for the
    gpt-image-2-6 family. A route id that has no row of its own still inherits
    the family cap, so a sibling route can never quietly fall back to the
    vendor figure merely because it was added after the ruling.
    """
    # The market id veo-3-1 is the dedicated veo3_lite tier (KIE retired veo3_fast/veo3 on 2026-12-09;
    # Skill 75 prompt_limits.MARKET_ALIASES points the same way).
    cap, owner = policy_owner_cap({"veo-3-1": "veo3_lite"}.get(model_id, model_id), here)
    if cap is not None:
        return cap, owner
    family = model_id.rsplit("/", 1)[0]
    for owner, e in _policy_rows(family, here, prefix=True):
        cap = e.get("owner_prompt_cap_chars")
        if isinstance(cap, int) and not isinstance(cap, bool) and cap > 0:
            return cap, owner
    return None, None

def policy_band(model_id, here=None):
    """Owner prompt band from the policy rows (U15c) -> (band|None, owner|None).

    A ``prompt_band_chars`` block is the owner's own floor and target for one
    model, and it is honored OVER the 80/95 house rule (Trevor 2026-10-08 on
    minimax-h3/*: floor 5,000, target 5,000-6,800, hard max 7,000). The block
    needs int floor, target_min, target_max and hard_max or it is ignored -
    a half-written band never silently becomes a policy.
    """
    for owner, e in _policy_rows(model_id, here):
        b = e.get("prompt_band_chars")
        if isinstance(b, dict) and all(isinstance(b.get(k), int)
                                       for k in ("floor", "target_min", "target_max", "hard_max")):
            return b, owner
        return None, None
    return None, None

def ceiling_only_field(model_id, field):
    """True when this field is prose with a ceiling and NO floor (U15c, design 8).

    The Suno ``style`` field (the best researched take used 286 characters;
    padding it is wrong) and the Kling avatar ``prompt`` (three short sentences
    by design) are ceiling-only: the 80/95 floor never applies to them.
    """
    f = (field or "").lower()
    mid = (model_id or "").lower()
    return (family_of(mid) == "suno" and f == "style") or \
           (mid.startswith("kling/ai-avatar") and f == "prompt")


# ------------------------------------------------------------------ adapter
def _locate_durable_root_script(env):
    """Locate shared-utils/durable-data-root.sh (repo checkout or installed skills tree).

    Same lookup shape as _repo_resolver(): a skill may be read from the repository
    checkout or from an installed skills tree, so both are tried by name.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    home = env.get("HOME") or os.path.expanduser("~")
    cands = [os.path.join(par, "shared-utils", DURABLE_ROOT_SCRIPT) for par in Path(here).resolve().parents]
    skills = env.get("OPENCLAW_SKILLS_DIR")
    if skills:
        cands.append(os.path.join(skills, "shared-utils", DURABLE_ROOT_SCRIPT))
    cands.append(os.path.join(home, ".openclaw", "skills", "shared-utils", DURABLE_ROOT_SCRIPT))
    cands.append(os.path.join("/data/.openclaw/skills/shared-utils", DURABLE_ROOT_SCRIPT))
    for c in cands:
        if os.path.isfile(c):
            return os.path.abspath(c)
    return None

def resolve_durable_layout(env=None, scope=DURABLE_SCOPE):
    """The ONE durable layout for run data, resolved by shared-utils/durable-data-root.sh.

    Returns {root, scope, state_dir, registry, index, done, receipts, cache, resolver}.
    Raises KieError("data_root_unresolved") when the resolver cannot answer: a guessed
    path is how evidence lands in a transient directory, so there is no silent default.
    """
    env = dict(os.environ if env is None else env)
    script = _locate_durable_root_script(env)
    if not script:
        raise KieError("data_root_unresolved",
                       "%s was not found (looked in the repo checkout, $OPENCLAW_SKILLS_DIR, "
                       "~/.openclaw/skills/shared-utils and /data/.openclaw/skills/shared-utils)"
                       % DURABLE_ROOT_SCRIPT)
    try:
        out = subprocess.run(["bash", script, "--json", "--scope", scope],
                             env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             universal_newlines=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise KieError("data_root_unresolved", "%s could not run: %s" % (DURABLE_ROOT_SCRIPT, e))
    if out.returncode != 0:
        raise KieError("data_root_unresolved", "%s: %s"
                       % (DURABLE_ROOT_SCRIPT, (out.stderr or "").strip()[:300]))
    try:
        layout = json.loads((out.stdout or "").strip())
    except ValueError:
        raise KieError("data_root_unresolved", "%s printed no JSON layout" % DURABLE_ROOT_SCRIPT)
    for key in ("root", "state_dir", "registry", "index", "done", "receipts", "cache"):
        if not isinstance(layout.get(key), str) or not layout[key]:
            raise KieError("data_root_unresolved", "resolver layout is missing %r" % key)
    layout["resolver"] = script
    return layout

def _repo_resolver():
    """Locate shared-utils/key_resolver.py (repo checkout or installed skills tree)."""
    roots = [str(p / "shared-utils") for p in Path(__file__).resolve().parents]
    envd = os.environ.get("OPENCLAW_SKILLS_DIR")
    if envd:
        roots.append(os.path.join(envd, "shared-utils"))
    roots.append(os.path.join(os.path.expanduser("~"), ".openclaw", "skills", "shared-utils"))
    for d in roots:
        if os.path.isfile(os.path.join(d, "key_resolver.py")):
            sys.path.insert(0, os.path.abspath(d))
            try:
                from key_resolver import resolve_key
                return resolve_key
            except Exception:  # ponytail: any resolver failure falls back to env-only
                return None
    return None


class Adapter:
    def __init__(self, env=None, transport=None, sleep=time.sleep, now=time.time, resolver=None):
        live = env is None
        self.env = dict(os.environ if live else env)
        self.t = transport or UrllibTransport()
        self.sleep, self.now = sleep, now
        self.warnings = []
        home = self.env.get("HOME") or os.path.expanduser("~")
        # F21 item 11 -- ONE durable root, resolved once here, before anything else needs a
        # durable path (the mode file is looked up in it too). Before this, the cache and
        # receipts were built from `$HOME/.openclaw` while a separate DATA_OC_ROOT constant
        # named /data/.openclaw: two computations that disagree on a Docker/VPS box, where
        # HOME is the image's temporary layer and the real root is /data/.openclaw.
        self.layout, self.layout_error, self.data_root_warning = None, None, None
        try:
            self.layout = resolve_durable_layout(self.env)
        except KieError as e:
            self.layout_error = e
        if self.layout:
            self.data_root = self.layout["root"]
        else:
            # No resolvable root: a hermetic test HOME, or a box without the shared resolver.
            # Named once on the instance and reported by `health`; NOT injected into every
            # result's warnings, which would make an unrelated command's answer look wrong.
            self.data_root = None
            self.data_root_warning = (
                "durable data root unresolved (%s); receipts fall back to %s"
                % (getattr(self.layout_error, "code", "unknown"),
                   os.path.join(home, ".openclaw", "cache", "kie-live-adapter", "receipts")))
        # Key: the live environment first, then the repo's shared resolver (secret_names.json canon,
        # placeholder rejection). Aliases are never restated here. Injected env dicts (tests) skip it.
        self.key = self.env.get("KIE_API_KEY", "")
        if not self.key:
            res = resolver if resolver else (_repo_resolver() if live else None)
            self.key = (res("kie") if res else None) or ""
        # Mode precedence: env, then the first kie-live-adapter-mode.conf that exists, then
        # shadow. One word per file, same store convention as decision-engine-mode.conf;
        # read-only here. Lookup order (H7 + M8): $OC_CONFIG, then the Docker/VPS OpenClaw
        # home /data/.openclaw when it exists, then ${CLAUDE_CONFIG_DIR:-~/.claude} so a
        # Claude Code machine can switch the adapter on without an OpenClaw folder.
        m = self.env.get("KIE_LIVE_ADAPTER_MODE", "").strip().lower()
        if not m:
            for cand in self._mode_conf_dirs(home):
                try:
                    with open(os.path.join(cand, "kie-live-adapter-mode.conf")) as f:
                        m = (f.readline().strip().lower())
                except OSError:
                    m = ""
                if m:
                    break
        m = m or "shadow"
        if m not in ("off", "shadow", "active"):
            self.warnings.append("unknown adapter mode %r; using shadow" % m)
            m = "shadow"
        self.mode = m
        # F21 item 11: the cache (re-fetchable) and receipts (evidence) both derive from the
        # ONE resolved root. With no resolvable root, each keeps its previous default and the
        # condition is named by `health`, not silently absorbed.
        default_cache = (self.layout["cache"] if self.layout
                         else os.path.join(home, ".openclaw", "cache", "kie-live-adapter"))
        self.cache = self.env.get("KIE_LIVE_CACHE_DIR") or default_cache
        self.rdir = (self.env.get("KIE_LIVE_RECEIPT_DIR")
                     or (self.layout["receipts"] if self.layout else os.path.join(self.cache, "receipts")))
        if self.layout and self._legacy_receipts_present(home):
            # A migration is OWNED BY F24 and is NOT performed here: existing receipts
            # stay exactly where they are, and this line is the only trace of it.
            self.migration_note = (
                "legacy receipts remain at %s; new receipts go to %s. Existing data was "
                "NOT moved (preserving migration is F24's)"
                % (self._legacy_receipts_dir(home), self.rdir))
        self.spacing = float(self.env.get("KIE_LIVE_MIN_SPACING", "1.1"))
        self.poll0 = float(self.env.get("KIE_LIVE_POLL_INITIAL", "3"))
        self.api = self._base("KIE_LIVE_API_BASE", API)
        self.upl = self._base("KIE_LIVE_UPLOAD_BASE", UPLOAD)
        self._reg = None
        # Result-download options (never sent to the API host, never carry the key): a caller that needs a
        # browser User-Agent (Skill 59: the result CDN 403s urllib's default) or a host allowlist sets these.
        self.dl_headers, self.dl_hosts = {"User-Agent": DOWNLOAD_UA}, ()

    def _mode_conf_dirs(self, home):
        """Ordered candidate directories for kie-live-adapter-mode.conf (first existing file wins).

        1. $OC_CONFIG when set (its parent when it names openclaw.json).
        2. the resolved durable root when it exists -- Docker/VPS boxes keep OpenClaw
           at /data/.openclaw while the agent process's HOME is elsewhere (M8). The
           root comes from shared-utils/durable-data-root.sh, never a second constant.
        3. ${CLAUDE_CONFIG_DIR:-~/.claude} -- the Claude Code place to switch the adapter on (H7).
        4. ~/.openclaw, the plain OpenClaw default.
        """
        dirs = []
        oc = self.env.get("OC_CONFIG")
        if oc:
            dirs.append(os.path.dirname(oc) if oc.endswith(".json") else oc)
        if self.layout and os.path.isdir(self.layout["root"]):
            dirs.append(self.layout["root"])
        dirs.append(self.env.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude"))
        dirs.append(os.path.join(home, ".openclaw"))
        seen, out = set(), []
        for d in dirs:
            if d and d not in seen:
                seen.add(d)
                out.append(d)
        return out

    def _base(self, name, default):
        v = self.env.get(name)
        if not v:
            return default
        host = urllib.parse.urlparse(v).hostname
        if host not in ("127.0.0.1", "localhost"):  # test hook only: never send the key to another host
            raise KieError("bad_base", "%s may only point at localhost" % name)
        return v.rstrip("/")

    # -- redaction / results
    def _legacy_receipts_dir(self, home):
        """Where receipts were written before F21 item 11 (a cache dir under $HOME)."""
        return os.path.join(home, ".openclaw", "cache", "kie-live-adapter", "receipts")

    def _legacy_receipts_present(self, home):
        """True when earlier receipts exist at the old path. Never moved, never read twice."""
        legacy = self._legacy_receipts_dir(home)
        return legacy != self.rdir and os.path.isdir(legacy)

    def redact(self, s):
        s = s if isinstance(s, str) else str(s)
        if self.key:
            s = s.replace(self.key, "[REDACTED]")
        return re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1[REDACTED]", s)

    def result(self, **kw):
        r = {"provider": "kie", "adapter": ADAPTER, "adapter_mode": self.mode, "backend": "native-live",
             "model_id": None, "capability": None, "schema_source": None, "schema_fetched_at": None,
             "task_id": None, "state": "success", "result_urls": [], "saved_paths": [],
             "credits_consumed": None, "warnings": [], "fallback_used": False, "raw_family": "other",
             "error": None, "data": {}}
        r.update(kw)
        r["warnings"] = list(self.warnings) + list(r["warnings"])
        return r

    def fail(self, e, **kw):
        return self.result(state="fail", error={"code": e.code, "msg": self.redact(e.msg)}, **kw)

    # -- cache files
    def _cpath(self, *p):
        return os.path.join(self.cache, *p)

    def _read(self, path):
        try:
            with open(path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _write(self, path, obj):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = "%s.%s.tmp" % (path, uuid.uuid4().hex[:8])
        with open(tmp, "w") as f:
            json.dump(obj, f)
        os.replace(tmp, path)

    def receipt(self, event, **fields):
        rec = dict(fields, ts=int(self.now()), event=event)
        day = time.strftime("%Y%m%d", time.gmtime(self.now()))
        os.makedirs(self.rdir, exist_ok=True)
        with open(os.path.join(self.rdir, day + ".jsonl"), "a") as f:
            f.write(self.redact(json.dumps(rec, sort_keys=True)) + "\n")

    def _drift(self, kind, name, digest):
        """Compare against the last digest seen; returns True/False/None(first sight)."""
        sp = self._cpath("state.json")
        st = self._read(sp) or {}
        old = st.get(kind, {}).get(name)
        st.setdefault(kind, {})[name] = digest
        self._write(sp, st)
        return None if old is None else old != digest

    # -- HTTP
    def call(self, method, url, body=None, headers=None, discovery=False, retry=True, timeout=60, job=False):
        if not self.key:
            raise KieError("no_key", "KIE_API_KEY is not set")
        h = {"Authorization": "Bearer " + self.key}  # Bearer only; a header named apikey gets 401
        h.update(headers or {})
        data = None
        if body is not None:
            if isinstance(body, (bytes, bytearray)):
                data = bytes(body)
            else:
                data = json.dumps(body).encode()
                h.setdefault("Content-Type", "application/json")
        for attempt in range(3):
            if discovery:
                self._pace()
            if job:
                self._take_slot()  # before every send, a re-send after a 429 included
            status, raw = self.t.request(method, url, h, data, timeout)
            try:
                j = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                raise KieError("bad_response", "HTTP %s with non-JSON body" % status)
            code = j.get("code", status) if isinstance(j, dict) else status
            if code == 429 and retry and attempt < 2:  # rejected requests never enter the queue, safe to retry
                self.sleep(1.2 * (attempt + 1))
                continue
            if code != 200:  # HTTP 200 can carry 401/402/404/422/429/433/455
                raise KieError(code, self.redact(str(j.get("msg") if isinstance(j, dict) else raw[:200])))
            return j
        raise KieError(429, "rate limited")

    def _take_slot(self):
        """One slot from the account's shared KIE counter for one new job. No counter, no job."""
        counter = _shared_module("kie_counter")
        if counter is None:
            raise KieError("kie_counter_missing", "shared-utils/kie_counter.py was not found, so this job cannot be "
                           "counted. No KIE job was sent. Install or update the onboarding skills, then send it again.")
        try:
            counter.kie_acquire(dict(self.env, KIE_API_KEY=self.key), sleep=self.sleep, clock=self.now)
        except (counter.KieCounterError, OSError) as e:
            raise KieError("kie_counter_unusable", "no slot from the shared KIE counter, so no KIE job was sent: %s" % e)

    def _pace(self):
        p = self._cpath("last_discovery")
        try:
            with open(p) as f:
                last = float(f.read())
        except (OSError, ValueError):
            last = 0.0
        wait = last + self.spacing - self.now()
        if wait > 0:
            self.sleep(wait)
        os.makedirs(self.cache, exist_ok=True)
        with open(p, "w") as f:
            f.write(repr(self.now()))

    # -- single live catalog: saved copy with date/TTL, locked coalesced refresh, backoff, last good age
    def _catalog_path(self):
        return self._cpath("catalog.json")

    def _lock_path(self):
        return self._cpath("refresh.lock")

    def _backoff_path(self):
        return self._cpath("catalog-backoff.json")

    def _warn_once(self, msg):
        if msg not in self.warnings:
            self.warnings.append(msg)

    def _backoff_state(self):
        b = self._read(self._backoff_path())
        return b if isinstance(b, dict) else {}

    def _clear_backoff(self):
        try:
            os.unlink(self._backoff_path())
        except OSError:
            pass

    def _record_failure(self, e):
        bo = self._backoff_state()
        fails = int(bo.get("failures", 0)) + 1
        delay = min(BACKOFF_BASE * (2 ** (fails - 1)), BACKOFF_CAP)
        self._write(self._backoff_path(), {
            "failures": fails,
            "last_error": {"code": getattr(e, "code", "error"), "msg": self.redact(getattr(e, "msg", str(e)))[:300]},
            "last_failed_at": self.now(), "next_try_at": self.now() + delay})

    def _acquire_lock(self, now, token):
        """Atomic lock file; a lock older than REFRESH_LOCK_TIMEOUT is stale and broken once."""
        os.makedirs(self.cache, exist_ok=True)
        lp = self._lock_path()
        for _ in range(2):
            try:
                fd = os.open(lp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.write(fd, json.dumps({"pid": os.getpid(), "token": token, "started_at": now}).encode())
                os.close(fd)
                return True
            except FileExistsError:
                info = self._read(lp) or {}
                started = info.get("started_at") if isinstance(info, dict) else None
                if isinstance(started, (int, float)) and now - started > REFRESH_LOCK_TIMEOUT:
                    try:
                        os.unlink(lp)
                    except OSError:
                        pass
                    continue
                return False
        return False

    def _release_lock(self, token):
        info = self._read(self._lock_path()) or {}
        if isinstance(info, dict) and info.get("token") == token:
            try:
                os.unlink(self._lock_path())
            except OSError:
                pass

    def _schema_view(self, model, task_types=()):
        """Endpoint, inputs, enums and limits for one model from its cached schema, else the registry row."""
        safe = hashlib.sha256(model.encode()).hexdigest()[:24]
        c = self._read(self._cpath("schema", safe + ".json"))
        if isinstance(c, dict) and c.get("openapi"):
            try:
                path, method, body = pick_submit(c["openapi"])
                isch = self.input_schema(path, body)
                fields, required, branches = flatten_input(isch)
                return schema_from_fields(fields, required, branches, path, method, "cache",
                                          iso_utc(c.get("fetched_at") or 0), prompt_field_of(model, fields, task_types),
                                          additional_properties=isch.get("additionalProperties"))
            except KieError:
                pass
        ent = self.reg_entry(model)
        if isinstance(ent, dict):
            ep = ent.get("endpoint") if isinstance(ent.get("endpoint"), dict) else {}
            sps = ent.get("schema_paths") if isinstance(ent.get("schema_paths"), list) else []
            sp = sps[0] if sps and isinstance(sps[0], dict) else {}
            sch = ent.get("schema") if isinstance(ent.get("schema"), dict) else {}
            path = ep.get("path") or sch.get("submit_path") or sp.get("path")
            method = ep.get("method") or sp.get("method") or "post"
            fields = ent.get("input_fields") or {}
            required = ent["required_inputs"] if ent.get("required_inputs") is not None else (ent.get("required") or [])
            if path or fields or ent.get("allowed_values") or ent.get("limits"):
                v = schema_from_fields(fields, required, ent.get("branches") or [], path, method,
                                       ent.get("schema_source") or "registry", ent.get("fetched_at"), ent.get("prompt_field"),
                                       additional_properties=ent.get("additionalProperties"))
                if ent.get("allowed_values"):
                    v["allowed_values"] = ent["allowed_values"]
                if ent.get("limits"):
                    v["limits"] = ent["limits"]
                return v
        return {"endpoint": None, "envelope": None, "required_inputs": [], "allowed_values": {}, "limits": {},
                "input_fields": {}, "branches": [], "prompt_field": None, "schema_source": "none", "schema_fetched_at": None}

    def _normalize_rows(self, rows, fetched_at, absent=None, retired=None):
        absent, retired = absent or {}, retired or {}
        out = []
        for m in rows:
            if not isinstance(m, dict) or not m.get("model"):
                continue
            mid = m["model"]
            out.append(normalize_model(
                m, iso_utc(fetched_at), self._schema_view(mid, m.get("taskType") or []),
                availability="unconfirmed_absent" if mid in absent else "listed",
                absent_good_reads=int(absent.get(mid, 0))))
        for mid, info in (retired or {}).items():
            last = (info or {}).get("last_known")
            if not isinstance(last, dict) or not last:
                continue
            rec = normalize_model(last, iso_utc(fetched_at), self._schema_view(mid, last.get("taskType") or []),
                                  availability="retired",
                                  absent_good_reads=int(info.get("absent_good_reads", RETIRE_AFTER_GOOD_READS)))
            rec["retired_at"] = info.get("retired_at")
            rec["last_seen_at"] = info.get("last_seen_at")
            out.append(rec)
        out.sort(key=lambda r: r["id"] or "")
        return out

    def _catalog_state(self, doc=None):
        """Saved catalog copy (old two-key format is normalized on read, never dropped)."""
        d = doc if doc is not None else self._read(self._catalog_path())
        if not isinstance(d, dict) or not isinstance(d.get("models"), list):
            return None
        if "normalized" not in d:
            d = dict(d)
            fetched = float(d.get("fetched_at") or 0)
            d["generated_at"] = d.get("generated_at") or iso_utc(fetched)
            d["ttl_seconds"] = d.get("ttl_seconds") or CATALOG_TTL
            d["good_reads"] = d.get("good_reads", 1)
            d["absent"] = d.get("absent") or {}
            d["retired"] = d.get("retired") or {}
            d["live_count"] = d.get("live_count", len(d["models"]))
            d["normalized"] = self._normalize_rows(d["models"], fetched, d["absent"], d["retired"])
        return d

    def _stale(self, st, now):
        return now - float(st.get("fetched_at") or 0) >= float(st.get("ttl_seconds") or CATALOG_TTL)

    def _age_warning(self, st, why):
        age = max(0, int(self.now() - float(st.get("fetched_at") or 0)))
        ttl = int(st.get("ttl_seconds") or CATALOG_TTL)
        return "showing last good copy generated_at=%s age %ds (age limit %ds): %s" % (
            st.get("generated_at"), age, ttl, why)

    def _wait_for_fresh(self, st):
        """Coalesce: another caller holds the refresh lock; wait (bounded) for its fresh copy."""
        old_f = float((st or {}).get("fetched_at") or 0)
        old_g = int((st or {}).get("good_reads", 0))
        deadline = self.now() + REFRESH_WAIT
        while self.now() < deadline:
            self.sleep(0.5)
            cur = self._catalog_state()
            if cur and (float(cur.get("fetched_at") or 0) > old_f or int(cur.get("good_reads", 0)) > old_g):
                return cur
            if not os.path.exists(self._lock_path()):
                break
        return None

    def _merge_catalog(self, old, live_models, now):
        """One good read: update rows, count missing models, retire only at RETIRE_AFTER_GOOD_READS."""
        old = old or {}
        prev = {m.get("model"): m for m in old.get("models") or [] if isinstance(m, dict) and m.get("model")}
        seen = {m.get("model") for m in live_models if isinstance(m, dict)}
        absent = {k: int(v) for k, v in (old.get("absent") or {}).items()}
        retired = {k: dict(v) for k, v in (old.get("retired") or {}).items() if isinstance(v, dict)}
        for mid in list(absent):
            if mid in seen:
                absent.pop(mid)
        for mid in seen:
            retired.pop(mid, None)  # reappeared in a good read: not retired
        for mid in prev:
            if mid not in seen:
                absent[mid] = absent.get(mid, 0) + 1
                if absent[mid] >= RETIRE_AFTER_GOOD_READS:
                    retired[mid] = {"retired_at": iso_utc(now), "last_seen_at": iso_utc(old.get("fetched_at") or now),
                                    "absent_good_reads": absent[mid], "last_known": prev[mid]}
                    absent.pop(mid)
        rows = list(live_models) + [prev[mid] for mid in sorted(absent) if mid in prev]
        state = {"schema_version": CATALOG_SCHEMA_VERSION, "fetched_at": now, "generated_at": iso_utc(now),
                 "ttl_seconds": CATALOG_TTL, "source": "live", "live_count": len(live_models),
                 "good_reads": int(old.get("good_reads", 0)) + 1, "models": rows, "absent": absent,
                 "retired": retired, "last_good_at": iso_utc(now)}
        state["normalized"] = self._normalize_rows(rows, now, absent, retired)
        return state

    def _snapshot_doc(self, st):
        recs = st.get("normalized") or []
        return {"schema_version": CATALOG_SCHEMA_VERSION, "generated_at": st.get("generated_at"),
                "fetched_at": st.get("fetched_at"), "ttl_seconds": st.get("ttl_seconds") or CATALOG_TTL,
                "source": st.get("source") or "live",
                "counts": {"models": len(recs),
                           "listed": sum(r.get("availability") == "listed" for r in recs),
                           "unconfirmed_absent": sum(r.get("availability") == "unconfirmed_absent" for r in recs),
                           "retired": sum(r.get("availability") == "retired" for r in recs)},
                "models": recs}

    def write_catalog_snapshot(self, st, directory=None):
        """Deterministic dated snapshot (<dir>/catalog-kie-YYYY-MM-DD.json) from the saved catalog copy."""
        return write_dated_snapshot(self._snapshot_doc(st), directory or self._cpath("snapshots"), "catalog-kie")

    def refresh_catalog(self, force=False):
        """Saved copy with date/TTL -> locked coalesced refresh -> bounded backoff -> last good with its age."""
        st = self._catalog_state()
        now = self.now()
        if st and not force and not self._stale(st, now):
            return {"models": st["models"], "fetched_at": st["fetched_at"], "source": "cache", "state": st, "error": None}
        bo = self._backoff_state()
        if not force and bo and now < float(bo.get("next_try_at", 0)):
            why = "refresh in backoff after %s failure(s), next try in %ds (%s)" % (
                bo.get("failures"), max(0, int(float(bo.get("next_try_at", 0)) - now)),
                (bo.get("last_error") or {}).get("code"))
            if st:
                self._warn_once(self._age_warning(st, why))
                return {"models": st["models"], "fetched_at": st["fetched_at"], "source": "last-good",
                        "state": st, "error": bo.get("last_error") or {"code": "backoff", "msg": why}}
            raise KieError("catalog_backoff", "catalog unavailable; %s" % why)
        token = uuid.uuid4().hex
        locked = self._acquire_lock(now, token)
        if not locked:
            fresh = self._wait_for_fresh(st)
            if fresh:
                return {"models": fresh["models"], "fetched_at": fresh["fetched_at"], "source": "cache",
                        "state": fresh, "error": None}
            if not os.path.exists(self._lock_path()):
                locked = self._acquire_lock(self.now(), token)  # holder finished without a fresh copy; try once
        if not locked:
            if st:
                self._warn_once(self._age_warning(st, "another refresh is still in progress"))
                return {"models": st["models"], "fetched_at": st["fetched_at"], "source": "last-good", "state": st,
                        "error": {"code": "refresh_in_progress", "msg": "another refresh holds the catalog lock"}}
            raise KieError("refresh_in_progress", "another refresh holds the catalog lock and no saved copy exists")
        try:
            st2 = self._catalog_state()
            if st2 and not force and not self._stale(st2, self.now()):
                return {"models": st2["models"], "fetched_at": st2["fetched_at"], "source": "cache",
                        "state": st2, "error": None}
            try:
                j = self.call("GET", self.api + "/api/v1/models", discovery=True)
                models = ((j.get("data") or {}).get("models")) or []
                good, why, code = catalog_good(models, (st2 or {}).get("live_count") or len((st2 or {}).get("models") or []))
                if not good:
                    raise KieError(code or "short_list", why or "short list")
            except KieError as e:
                self._record_failure(e)
                if st2:
                    self._warn_once(self._age_warning(st2, "refresh failed (%s: %s)" % (e.code, self.redact(e.msg)[:200])))
                    return {"models": st2["models"], "fetched_at": st2["fetched_at"], "source": "last-good",
                            "state": st2, "error": {"code": e.code, "msg": self.redact(e.msg)}}
                raise
            new = self._merge_catalog(st2, models, self.now())
            self._write(self._catalog_path(), new)
            self._clear_backoff()
            try:
                self.write_catalog_snapshot(new)
            except OSError:
                pass  # the saved copy above is the authority; a dated copy is derived evidence
            self.receipt("catalog_refresh", total=len(models), live_count=new["live_count"],
                         good_reads=new["good_reads"], absent=sorted(new["absent"]), retired=sorted(new["retired"]))
            return {"models": new["models"], "fetched_at": new["fetched_at"], "source": "live", "state": new, "error": None}
        finally:
            self._release_lock(token)

    def catalog(self):
        r = self.refresh_catalog()
        return r["models"], r["fetched_at"], r["source"]

    def cmd_discover(self, modality="any", query=None, provider=None, task_type=None, limit=50):
        models, fetched, src = self.catalog()
        out = []
        for m in models:  # one unfiltered fetch, filter locally (shared 1 req/s budget)
            tt = m.get("taskType") or []
            if modality != "any" and modality_of(tt) != modality:
                continue
            if provider and (m.get("provider") or "").lower() != provider.lower():
                continue
            if task_type and not any(task_type.lower() == str(x).lower() for x in tt):
                continue
            if query:
                hay = " ".join(str(m.get(k) or "") for k in ("model", "title", "provider", "description")).lower()
                if query.lower() not in hay:
                    continue
            out.append({k: m.get(k) for k in ("model", "title", "provider", "taskType", "pricingDesc")})
        digest = hashlib.sha256(json.dumps(sorted(x.get("model", "") for x in models)).encode()).hexdigest()
        drift = self._drift("catalog", "all", digest)
        self.receipt("catalog", total=len(models), digest=digest, drift=drift, source=src)
        w = ["catalog model list changed since last receipt"] if drift else []
        return self.result(capability=modality, schema_source="catalog:" + src, schema_fetched_at=fetched,
                           warnings=w, data={"total": len(models), "matched": len(out), "models": out[:limit]})

    def schema(self, model):
        safe = hashlib.sha256(model.encode()).hexdigest()[:24]
        p = self._cpath("schema", safe + ".json")
        c = self._read(p)
        if c and self.now() - c.get("fetched_at", 0) < SCHEMA_TTL:
            return c["openapi"], c["fetched_at"], "cache"
        # slash in the model name is NOT encoded (vendor rule 4)
        j = self.call("GET", "%s/api/v1/models/%s/schema" % (self.api, urllib.parse.quote(model, safe="/")), discovery=True)
        oa = (j.get("data") or {}).get("openapi")
        if not oa:
            raise KieError("schema_not_synced", "KIE live spec is missing for %s: schema not synced (openapi is null); "
                                                "no fields or call path invented" % model)
        fetched = self.now()
        self._write(p, {"fetched_at": fetched, "openapi": oa})
        return oa, fetched, "live"

    def _capability(self, model):
        c = self._read(self._cpath("catalog.json")) or {}
        for m in c.get("models", []):
            if m.get("model") == model:
                return ", ".join(m.get("taskType") or []) or None
        return None

    def _family(self, path):
        return "market" if path == JOB_PATH else "sync" if path else "other"

    def _load(self, model):
        oa, fetched, src = self.schema(model)
        path, method, body = pick_submit(oa)
        digest = hashlib.sha256(json.dumps(oa, sort_keys=True).encode()).hexdigest()
        drift = self._drift("schema", model, digest)
        base = dict(model_id=model, capability=self._capability(model), schema_source="schema:" + src,
                    schema_fetched_at=fetched, raw_family=self._family(path))
        return oa, path, method, body, digest, drift, base

    def input_schema(self, path, body):
        if path == JOB_PATH:
            return ((body.get("properties") or {}).get("input")) or {}
        return body

    def cmd_schema(self, model):
        try:
            oa, path, method, body, digest, drift, base = self._load(model)
        except KieError as e:
            return self.fail(e, model_id=model)
        self.receipt("schema", model=model, digest=digest, drift=drift, path=path)
        w = ["schema changed since last receipt"] if drift else []
        return self.result(warnings=w, data={"path": path, "method": method, "digest": digest,
                                             "input_schema": self.input_schema(path, body)}, **base)

    def _raw_model_row(self, model):
        """Raw catalog row behind the K2 record: saved catalog row, else registry row, else the id alone."""
        st = self._catalog_state()
        for m in (st or {}).get("models") or []:
            if isinstance(m, dict) and m.get("model") == model:
                return m
        ent = self.reg_entry(model)
        if isinstance(ent, dict):
            return {"model": model, "title": ent.get("title"), "provider": ent.get("provider"),
                    "taskType": ent.get("taskType") or [],
                    "pricingDesc": (ent.get("pricing") or {}).get("raw")}
        return {"model": model, "taskType": self._task_types(model)}

    def _request_record(self, model, fetched=None):
        """The K2 catalog record of the chosen model; its spec comes from KIE's live schema (cached
        by schema()) else the registry row. Request validation reads only this record."""
        tt = self._task_types(model)
        view = self._schema_view(model, tt)
        row = self._raw_model_row(model)
        if fetched:
            return normalize_model(row, iso_utc(float(fetched)), view)
        return normalize_model(row, view.get("schema_fetched_at") or iso_utc(self.now()), view)

    def validate(self, model, payload):
        oa, path, method, body, digest, drift, base = self._load(model)
        rec = self._request_record(model, base.get("schema_fetched_at"))
        ep = rec.get("endpoint") or {}
        path, method = ep.get("path") or path, ep.get("method") or method  # special endpoints as the catalog names them
        canon_resolution(record_input_schema(rec), payload)
        if path != JOB_PATH and isinstance(payload, dict):
            payload = dict(payload, **{"model": payload.get("model", model)})  # sync bodies carry model inside
        label = "input" if path == JOB_PATH else "body"
        errs = check(record_input_schema(rec), payload, label)
        gaps = record_spec_gaps(rec, payload, label)
        self.receipt("validate", model=model, digest=digest, drift=drift, errors=errs, spec_gaps=len(gaps))
        return errs, path, method, digest, drift, base, gaps

    # -- registry snapshot (references/kie-model-registry.json; generated by scripts/build_model_registry.py)
    def registry(self):
        if self._reg is None:
            p = self.env.get("KIE_LIVE_REGISTRY") or os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "..", "references", "kie-model-registry.json")
            d = self._read(p) or {}
            self._reg = (d, {m.get("id"): m for m in d.get("models", []) if isinstance(m, dict)})
        return self._reg

    def reg_entry(self, model):
        return self.registry()[1].get(model)

    def _reg_note(self):
        d = self.registry()[0]
        gen = d.get("generated_at")
        w = ["using registry snapshot generated_at=%s source=%s" % (gen, d.get("source"))]
        try:
            age = (self.now() - time.mktime(time.strptime(gen[:19], "%Y-%m-%dT%H:%M:%S"))) / 86400
            if age > REGISTRY_STALE_DAYS:
                w.append("registry snapshot is %d days old; rebuild with scripts/build_model_registry.py" % age)
        except (TypeError, ValueError):
            pass
        return w

    def _validate_registry(self, model, payload, live_err):
        rec = self._request_record(model)  # same K2 catalog record builder; spec from the registry row here
        if not (rec.get("input_fields") or rec.get("required_inputs") or rec.get("branches")
                or rec.get("allowed_values") or rec.get("limits")):
            return self.fail(live_err, model_id=model)
        ep = rec.get("endpoint") or {}
        is_sync = ep.get("envelope") == "sync" or (ep.get("path") not in (None, JOB_PATH))
        canon_resolution(record_input_schema(rec), payload)
        if is_sync and isinstance(payload, dict):
            payload = dict(payload, **{"model": payload.get("model", model)})
        label = "body" if is_sync else "input"
        errs = check(record_input_schema(rec), payload, label)
        gaps = record_spec_gaps(rec, payload, label)
        self.receipt("validate", model=model, source="registry", errors=errs, spec_gaps=len(gaps))
        w = ["live schema unavailable (%s: %s); validated against the registry snapshot" % (
            live_err.code, self.redact(live_err.msg))] + self._reg_note()
        w += ["KIE spec gap: " + g for g in gaps]
        base = dict(model_id=model, capability=", ".join(rec.get("capability") or []) or None,
                    schema_source="registry", raw_family="sync" if is_sync else "market")
        d = {"valid": not errs, "errors": errs, "source": "registry", "spec_gaps": gaps}
        if errs:
            return self.result(state="fail", error={"code": "validation_failed", "msg": "; ".join(errs)[:500]},
                               warnings=w, data=d, **base)
        return self.result(state="validated", warnings=w, data=d, **base)

    def cmd_validate(self, model, payload):
        if is_omni_video(model) and isinstance(payload, dict):
            try:
                payload, notice = happywan_input(model, payload)
            except KieError as e:
                return self.fail(e, model_id=HAPPYWAN, data={"valid": False, "errors": [e.msg]})
            r = self.cmd_validate(HAPPYWAN, payload)
            r["warnings"].append(notice)
            return r
        try:
            errs, path, method, digest, drift, base, gaps = self.validate(model, payload)
        except KieError as e:
            return self._validate_registry(model, payload, e)
        d = {"valid": not errs, "errors": errs, "path": path, "method": method, "spec_gaps": gaps}
        w = (["schema changed since last receipt"] if drift else []) + ["KIE spec gap: " + g for g in gaps]
        if errs:
            return self.result(state="fail", error={"code": "validation_failed", "msg": "; ".join(errs)[:500]},
                               warnings=w, data=d, **base)
        return self.result(state="validated", warnings=w, data=d, **base)

    # -- submit
    def _cb_check(self, req):
        cb = req.get("callBackUrl") if isinstance(req, dict) else None
        if cb is not None and (not isinstance(cb, str) or urllib.parse.urlparse(cb).scheme not in ("http", "https")):
            raise KieError("bad_request", "callBackUrl must be an http(s) URL (Skill 46 relay)")
        return cb

    def _no_omni(self, req):
        """-> (request, notice). A Gemini Omni video request leaves as happywan/video, or is refused before any spend."""
        model = req.get("model") if isinstance(req, dict) else None
        if not is_omni_video(model) or not isinstance(req.get("input"), dict):
            return req, None
        inp, notice = happywan_input(model, req["input"])
        if self.mode == "active":
            p = self.cmd_price(HAPPYWAN, request={"size": inp["resolution"], "output_length": inp["duration"]})
            if p["state"] == "fail":
                raise KieError(p["error"]["code"], "%s is no longer used and its replacement %s has no listed price at %s, "
                               "so nothing was sent: %s" % (model, HAPPYWAN, inp["resolution"], p["error"]["msg"]))
        return dict(req, model=HAPPYWAN, input=inp), notice

    def _record_cb(self, r, cb, notice=None):
        if notice:
            r["warnings"].append(notice)
        if cb:  # callBackUrl passthrough (Skill 46): sent on createTask only; sync endpoints have no callback
            r["data"]["callback_url"] = cb
            r["data"]["callback_sent"] = bool(r.get("task_id")) and r.get("raw_family") == "market"
            if r.get("raw_family") == "sync":
                r["warnings"].append("callBackUrl is not supported on synchronous endpoints; not sent")
        return r

    def cmd_submit(self, req, dry_run=False):
        try:
            cb = self._cb_check(req)
            req, notice = self._no_omni(req)
        except KieError as e:
            return self.fail(e)
        return self._record_cb(self._submit(req, dry_run), cb, notice)

    def _submit(self, req, dry_run=False):
        model, inp = req.get("model"), req.get("input")
        if not isinstance(model, str) or not model or not isinstance(inp, dict):
            return self.fail(KieError("bad_request", "request needs string 'model' and object 'input'"))
        if not dry_run and self.mode == "off":
            return self.result(state="skipped", model_id=model, fallback_used=False,
                               warnings=["adapter off: use static path"])
        try:
            errs, path, method, digest, drift, base, gaps = self.validate(model, inp)
        except KieError as e:
            if not dry_run and self.mode == "shadow":  # diagnostics only; never block the static path
                return self.result(state="skipped", model_id=model, fallback_used=True,
                                   warnings=["shadow: dispatch via existing static path",
                                             "shadow validation unavailable: %s" % self.redact(e.msg)])
            return self.fail(e, model_id=model)
        w = (["schema changed since last receipt"] if drift else []) + ["KIE spec gap: " + g for g in gaps]
        if errs:
            return self.result(state="fail", error={"code": "validation_failed", "msg": "; ".join(errs)[:500]},
                               warnings=w, data={"valid": False, "errors": errs, "path": path, "spec_gaps": gaps},
                               **base)
        if dry_run:
            return self.result(state="validated", warnings=w,
                               data={"valid": True, "errors": [], "dry_run": True,
                                     "path": path, "method": method, "spec_gaps": gaps}, **base)
        if self.mode == "shadow":
            return self.result(state="skipped", fallback_used=True,
                               warnings=w + ["shadow: dispatch via existing static path"],
                               data={"valid": True, "path": path, "spec_gaps": gaps}, **base)
        try:
            return self._dispatch(req, model, inp, path, method, base)
        except KieError as e:
            return self.fail(e, **base)

    def _prompt_gate(self, model, inp):
        """THE LAST PAID-SUBMIT BOUNDARY: house minimum AND provider maximum, on the
        exact prompt this call will send. A separate `prompt-budget` command is not the
        run path; a run that omits it is gated here instead.

        -> a result envelope, or None when the model exposes no prompt field, the payload
        does not carry it (schema validation owns a missing required field), or a
        hermetic TRANSPORT TEST set KIE_PROMPT_POLICY_TEST_OFF=1 (test hook only; a real
        run never sets it, so the band is enforced by default).
        """
        if self.env.get("KIE_PROMPT_POLICY_TEST_OFF") == "1":
            return None
        lim = self._limits(model)
        name = lim.get("field")
        if name is None or name not in inp:
            return None
        text = inp.get(name)
        if not isinstance(text, str):
            return self.result(state="fail", model_id=model, error={
                "code": "prompt_missing", "msg": "input.%s must be a string" % name},
                data={"prompt_policy": {"ok": False, "status": "PROMPT_MISSING", "field": name}})
        gate = self.cmd_prompt_budget(model, check=True, prompt_text=text)
        data = dict(gate.get("data") or {}, ok=gate["state"] != "fail")
        if data["ok"]:
            # FREEZE: the counted, hashed string is the string that is sent. Without this the
            # provider received the raw text (fence, surrounding whitespace, NFD) while the
            # receipt named a hash of the normalized text.
            pol = _policy()
            if pol is None:
                return self.result(state="fail", model_id=model, error={
                    "code": "policy_unavailable",
                    "msg": "the canonical prompt policy is unavailable; refusing to send an "
                           "unmeasured prompt"},
                    data={"prompt_policy": {"ok": False, "status": "POLICY_UNAVAILABLE",
                                            "field": name}})
            inp[name] = pol.normalize_text(text)
            data["prompt_sha256"] = pol.text_sha256(inp[name])
        self.receipt("prompt_policy", model=model, status=data.get("status"),
                     chars=data.get("chars"), max=data.get("max"),
                     ratio=data.get("ratio"), prompt_sha256=data.get("prompt_sha256"),
                     policy_version=data.get("policy_version"))
        return self.result(state="validated" if data["ok"] else "fail", model_id=model,
                           warnings=gate.get("warnings") or [], error=gate.get("error"),
                           data={"prompt_policy": data})

    def _dispatch(self, req, model, inp, path, method, base):
        if is_omni_video(model):  # the last door before a paid call; cmd_submit and cmd_run have switched it already
            raise KieError("not_on_happywan", "%s is no longer used; ask for %s. Nothing was sent." % (model, HAPPYWAN))
        gate = self._prompt_gate(model, inp)
        if gate is not None and gate["state"] == "fail":
            return self.result(
                state="fail",
                error=gate.get("error") or {"code": "prompt_out_of_band",
                                            "msg": "prompt is outside the strict band"},
                warnings=gate.get("warnings") or [], data=gate.get("data"), **base)
        policy = ((gate or {}).get("data") or {}).get("prompt_policy")
        if path == JOB_PATH:
            body = {"model": model, "input": inp}
            if req.get("callBackUrl"):
                body["callBackUrl"] = req["callBackUrl"]
            # createTask: retried only on body code 429 (never queued); a network error is NOT retried (double-charge risk)
            j = self.call("POST", self.api + path, body, job=True)
            data = j.get("data") if isinstance(j.get("data"), dict) else {}
            tid = data.get("taskId")
            if not tid:
                # Some createTask-routed models answer SYNCHRONOUSLY: the payload
                # is already in data (there is no task to poll). Observed on
                # ai-music-api/timeStamped-lyrics, whose data.data carries
                # alignedWords. That is a finished job, not a bad response --
                # reporting it as bad_response made those models undispatchable.
                inner = data.get("data")
                if data and (inner is not None or data.get("code") is not None
                             or data.get("msg") is not None):
                    self.receipt("prompt_policy_submit", model=model, task_id="sync",
                                 prompt_sha256=(policy or {}).get("prompt_sha256"),
                                 status=(policy or {}).get("status"))
                    return self.result(state="success",
                                       data={"response": data, "sync": True,
                                             "prompt_policy": policy},
                                       warnings=["sync response on createTask: "
                                                 "payload in data.response; no job to poll"],
                                       **base)
                raise KieError("bad_response", "createTask returned no taskId")
            self.receipt("prompt_policy_submit", model=model, task_id=tid,
                         prompt_sha256=(policy or {}).get("prompt_sha256"),
                         status=(policy or {}).get("status"))
            return self.result(state="queued", task_id=tid,
                               data={"prompt_policy": policy}, **base)
        body = dict(inp)  # sync path: schema-declared path and body; model added only if absent
        body.setdefault("model", model)
        j = self.call("POST", self.api + path, body, timeout=300, job=True)
        resp = j.get("data", j)
        urls, _ = extract_results(resp)  # dedicated endpoints (Runway, Veo) can return the result link directly
        if not urls and isinstance(resp, dict):
            urls, _ = extract_results(resp.get("response"))
        self.receipt("prompt_policy_submit", model=model, task_id="sync",
                     prompt_sha256=(policy or {}).get("prompt_sha256"),
                     status=(policy or {}).get("status"))
        return self.result(state="success", result_urls=urls,
                           data={"response": resp, "prompt_policy": policy},
                           warnings=["sync endpoint: result is in data.response; no task to poll"], **base)

    # -- polling
    def _info(self, task_id):
        j = self.call("GET", "%s/api/v1/jobs/recordInfo?taskId=%s" % (self.api, urllib.parse.quote(task_id)))
        return j.get("data") or {}

    def _norm(self, d, task_id):
        st = d.get("state")
        resp = d.get("response")
        if not isinstance(resp, dict) and isinstance(d.get("resultJson"), str):
            try:
                resp = json.loads(d["resultJson"])
            except ValueError:
                resp = None
        urls, obj = extract_results(resp)
        state = {"success": "success", "fail": "fail", "generating": "running"}.get(st, "queued")
        kw = dict(task_id=task_id, state=state, result_urls=urls, raw_family="market",
                  model_id=d.get("model"), credits_consumed=d.get("creditsConsumed"),
                  data={"result_object": obj, "state_raw": st, "cost_time": d.get("costTime")})
        if state == "fail":
            kw["error"] = {"code": d.get("failCode"), "msg": self.redact(str(d.get("failMsg")))}
        if state == "success" and not urls and obj is None:
            kw["warnings"] = ["success but no recognized result URLs; inspect data"]
        return kw

    def cmd_wait(self, task_id, timeout=300, initial=0.0):
        deadline = self.now() + timeout
        delay, bad = self.poll0, 0
        if initial:
            self.sleep(initial)
        while True:
            try:
                kw = self._norm(self._info(task_id), task_id)
                bad = 0
            except KieError as e:
                bad += 1
                if e.code not in ("network", 429) or bad > 3:
                    return self.fail(e, task_id=task_id)
                kw = None
            if kw and kw["state"] in ("success", "fail"):
                return self.result(**kw)
            if self.now() + delay >= deadline:
                kw = kw or {"task_id": task_id, "state": "running"}
                kw["error"] = {"code": "timeout", "msg": "deadline %ss reached; task may still finish, call wait again" % timeout}
                return self.result(**kw)
            self.sleep(delay)
            delay = min(delay * 1.5, 15.0)  # ponytail: simple geometric backoff, capped at 15s

    # -- download
    def _allowed(self, url):
        """Host check for result downloads: a hostname is required; with --allow-host the host must match
        (exact or subdomain) and the scheme must be https (http only on the localhost test base)."""
        p = urllib.parse.urlparse(url)
        host = (p.hostname or "").lower()
        if not host:
            return False
        if not self.dl_hosts:
            return True
        if p.scheme != "https" and self.api == API:
            return False
        return any(host == h or host.endswith("." + h) for h in self.dl_hosts)

    def _download(self, url, dest_dir, task_id, i):
        if urllib.parse.urlparse(url).scheme != "https" and self.api == API:  # http only when the localhost test base is set
            raise KieError("bad_url", "refusing non-https result URL")
        if not urllib.parse.urlparse(url).hostname:
            raise KieError("bad_url", "refusing result URL with no host")
        guard = self._allowed if self.dl_hosts else None  # redirects are re-checked against the allow-list
        status, raw = self.t.request("GET", url, dict(self.dl_headers), None, 120, guard=guard)  # no Authorization: result hosts are not the API
        if status in (403, 404, 410):  # expired: refresh once through download-url
            j = self.call("POST", self.api + "/api/v1/common/download-url", {"url": url})
            fresh = j.get("data")
            if not isinstance(fresh, str):
                raise KieError("bad_response", "download-url returned no link")
            if not self._allowed(fresh):
                raise KieError("host_not_allowed", "refreshed download link is not on the --allow-host list (or has no host)")
            status, raw = self.t.request("GET", fresh, dict(self.dl_headers), None, 120, guard=guard)
        if status != 200 or not raw:
            raise KieError("download_failed", "download failed with HTTP %s" % status)
        ext = os.path.splitext(urllib.parse.urlparse(url).path)[1]
        ext = ext if re.fullmatch(r"\.[A-Za-z0-9]{1,5}", ext or "") else ".bin"
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, "%s_%d%s" % (re.sub(r"[^A-Za-z0-9_-]", "", task_id)[:40], i, ext))
        tmp = dest + ".part"
        with open(tmp, "wb") as f:
            f.write(raw)  # ponytail: whole file in memory; stream to disk if clips exceed a few hundred MB
        os.replace(tmp, dest)
        return os.path.realpath(dest)

    def cmd_save(self, task_id, save_dir, info=None):
        try:
            kw = self._norm(self._info(task_id), task_id) if info is None else info
            if kw["state"] != "success":
                return self.result(**dict(kw, warnings=["task not successful; nothing to save"]))
            urls = kw["result_urls"]
            if not urls:
                # A SYNC createTask payload (no URLs, no job to poll) is the
                # result itself: persist it as a document so the caller can read
                # it. ai-music-api/timeStamped-lyrics returns alignedWords this
                # way, and with nothing saved the words were unreadable. A
                # market task carries no data.response, so this never fires for
                # one, and an answer with no payload at all is handled upstream
                # as bad_response -- nothing is fabricated here.
                resp = (kw.get("data") or {}).get("response")
                if resp is not None:
                    os.makedirs(save_dir, exist_ok=True)
                    dest = os.path.join(save_dir, "%s_0.json"
                                        % re.sub(r"[^A-Za-z0-9_-]", "", str(task_id))[:40])
                    with open(dest, "w", encoding="utf-8") as f:
                        json.dump(resp, f, indent=1, sort_keys=True)
                    kw["saved_paths"] = [dest]
                    kw["warnings"] = list(kw.get("warnings") or []) + [
                        "sync payload saved as a document; there was no file URL"]
                    return self.result(**kw)
            if self.dl_hosts:  # caller allowlist: exact host or subdomain; others are skipped, never fetched
                keep = [u for u in urls if self._allowed(u)]
                if len(keep) != len(urls):
                    kw["warnings"] = list(kw.get("warnings") or []) + ["%d result URL(s) skipped: host not in --allow-host" % (len(urls) - len(keep))]
                if not keep:
                    raise KieError("host_not_allowed", "no result URL host is in the --allow-host list")
                urls = keep
            kw["saved_paths"] = [self._download(u, save_dir, task_id, i) for i, u in enumerate(urls)]
            return self.result(**kw)
        except KieError as e:
            return self.fail(e, task_id=task_id)

    def cmd_run(self, req, save_dir, timeout=None):
        try:
            cb = self._cb_check(req)
            req, notice = self._no_omni(req)
        except KieError as e:
            return self.fail(e)
        r = self._record_cb(self._run(req, save_dir, timeout), cb, notice)
        return r

    def _run(self, req, save_dir, timeout=None):
        r = self._submit(req)
        if r["state"] == "success" and r["result_urls"] and r["raw_family"] == "sync":  # direct result: save it
            kw = {k: r[k] for k in ("state", "result_urls", "credits_consumed", "raw_family", "model_id",
                                    "capability", "schema_source", "schema_fetched_at", "data", "warnings")}
            kw["task_id"] = r["task_id"] or "sync-" + uuid.uuid4().hex[:12]
            kw["warnings"] = [x for x in kw["warnings"] if x not in self.warnings]
            return self.cmd_save(kw["task_id"], save_dir, info=kw)
        if r["state"] != "queued":
            return r
        t = req.get("timeout") or timeout or 300
        w = self.cmd_wait(r["task_id"], t, initial=self.poll0)
        w["capability"], w["schema_source"], w["schema_fetched_at"] = r["capability"], r["schema_source"], r["schema_fetched_at"]
        w["model_id"] = r["model_id"]
        if w["state"] != "success":
            return w
        kw = {k: w[k] for k in ("task_id", "state", "result_urls", "credits_consumed", "raw_family", "model_id",
                                "capability", "schema_source", "schema_fetched_at", "data", "warnings")}
        kw["warnings"] = [x for x in kw["warnings"] if x not in self.warnings]
        return self.cmd_save(w["task_id"], save_dir, info=kw)

    # -- upload
    def cmd_upload(self, file=None, url=None, upload_path="openclaw/uploads"):
        up = (upload_path or "").strip("/")
        if not up:
            return self.fail(KieError("bad_request", "uploadPath required"))
        try:
            if url:
                if urllib.parse.urlparse(url).scheme not in ("http", "https"):
                    raise KieError("bad_request", "--url must be http(s)")
                j = self.call("POST", self.upl + "/api/file-url-upload", {"fileUrl": url, "uploadPath": up}, timeout=60)
                method = "url"
            else:
                real = os.path.realpath(file or "")
                if not (os.path.isfile(real) and os.access(real, os.R_OK)):
                    raise KieError("bad_file", "not a readable regular file")
                size = os.path.getsize(real)
                mime = mimetypes.guess_type(real)[0]
                if size == 0 or size > MAX_UPLOAD:
                    raise KieError("bad_file", "file size %d outside 1..%d bytes" % (size, MAX_UPLOAD))
                if not mime or not mime.startswith(UPLOAD_MIMES):
                    raise KieError("bad_file", "unsupported mime %r" % mime)
                name = os.path.basename(real)
                with open(real, "rb") as f:
                    blob = f.read()
                if size <= B64_LIMIT:
                    method = "base64"
                    j = self.call("POST", self.upl + "/api/file-base64-upload", {
                        "base64Data": "data:%s;base64,%s" % (mime, base64.b64encode(blob).decode()),
                        "uploadPath": up, "fileName": name})
                else:
                    method = "stream"
                    b = uuid.uuid4().hex
                    parts = b"".join(
                        ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (b, k, v)).encode()
                        for k, v in (("uploadPath", up), ("fileName", name)))
                    parts += ("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\n"
                              "Content-Type: %s\r\n\r\n" % (b, name.replace('"', ""), mime)).encode() + blob + \
                        ("\r\n--%s--\r\n" % b).encode()
                    j = self.call("POST", self.upl + "/api/file-stream-upload", parts,
                                  headers={"Content-Type": "multipart/form-data; boundary=" + b}, timeout=600)
            d = j.get("data") or {}
            if not d.get("downloadUrl"):
                raise KieError("bad_response", "upload returned no downloadUrl")
            w = []
            if "expiresAt" not in d:
                w.append("no expiresAt returned; assume 24h (docs say 24h in one place, 3 days in another)")
            return self.result(warnings=w, data={"download_url": d["downloadUrl"], "upload_method": method,
                                                 "expires_at": d.get("expiresAt"), "file_name": d.get("fileName"),
                                                 "file_size": d.get("fileSize")})
        except KieError as e:
            return self.fail(e)

    # -- price / preflight (one price authority: live catalog pricingDesc, registry snapshot as fallback)
    def _price_source(self, model):
        """-> {raw, source, stale, age_seconds, age_limit_seconds, warnings}. Catalog copy first, then registry.
        A saved copy older than its age limit (catalog TTL 6 h; registry 30 days) is stale: no paid request."""
        live_note = []
        try:
            models, fetched, src = self.catalog()
            st = self._catalog_state() or {}
            fetched = float(fetched or st.get("fetched_at") or 0)
            ttl = int(st.get("ttl_seconds") or CATALOG_TTL)
            age = max(0, int(self.now() - fetched))
            raw = None
            found = False
            for m in models or []:
                if isinstance(m, dict) and m.get("model") == model:
                    raw, found = m.get("pricingDesc"), True
                    break
            if not found:
                for n in st.get("normalized") or []:
                    if isinstance(n, dict) and n.get("id") == model:
                        raw = (n.get("price_units") or {}).get("raw")
                        found = True
                        break
            if found:
                return {"raw": raw, "source": "catalog:" + str(src or "cache"),
                        "stale": age >= ttl, "age_seconds": age, "age_limit_seconds": ttl, "warnings": []}
            live_note = ["model not in the live catalog"]
        except KieError as e:
            live_note = ["live catalog unavailable (%s: %s)" % (e.code, self.redact(e.msg))]
        ent = self.reg_entry(model)
        if ent:
            pr = ent.get("pricing") or {}
            gen = self.registry()[0].get("generated_at")
            age_s, stale = None, True
            try:
                ts = time.mktime(time.strptime(gen[:19], "%Y-%m-%dT%H:%M:%S"))
                age_d = (self.now() - ts) / 86400.0
                age_s = max(0, int(age_d * 86400))
                stale = age_d > REGISTRY_STALE_DAYS
            except (TypeError, ValueError):
                pass  # an undated registry copy cannot be shown fresh
            return {"raw": pr.get("raw"), "source": "registry", "stale": stale, "age_seconds": age_s,
                    "age_limit_seconds": REGISTRY_STALE_DAYS * 86400,
                    "warnings": live_note + self._reg_note()}
        return {"raw": None, "source": "none", "stale": False, "age_seconds": None,
                "age_limit_seconds": None, "warnings": live_note}

    def _price_text(self, model):
        """-> (pricing_desc|None, source, warnings)."""
        s = self._price_source(model)
        return s["raw"], s["source"], s["warnings"]

    @staticmethod
    def _age_text(seconds):
        if seconds is None:
            return "unknown"
        if seconds >= 2 * 86400:
            return "%d days" % (seconds // 86400)
        if seconds >= 3600:
            return "%dh %dm" % (seconds // 3600, (seconds % 3600) // 60)
        return "%dm" % max(1, seconds // 60)

    def cmd_price(self, model, units=1, request=None):
        if is_omni_video(model):  # the price of what a run would really be made with
            if isinstance(request, dict):
                asked = _norm_request(request)["size"]
                request = dict(request, size=happywan_size(asked) or asked)
            r = self.cmd_price(HAPPYWAN, units, request)
            r["warnings"].append("%s is no longer used; this is the price of %s." % (model, HAPPYWAN))
            return r
        src = self._price_source(model)
        w = list(src["warnings"])
        sid = src["source"]
        if sid == "none":
            return self.fail(KieError("price_unavailable", "no live catalog entry and no registry entry for %s" % model),
                             model_id=model, warnings=w,
                             data={"pricing_desc": None, "credits_estimate": None, "preflight_required": None,
                                   "price_source": sid})
        age_kw = {"price_age_seconds": src["age_seconds"], "price_age_limit_seconds": src["age_limit_seconds"]}
        if src["stale"]:
            why = ("price is stale: %s copy is %s old (age limit %s); no paid request — refresh the catalog or "
                   "rebuild the registry first" % (sid, self._age_text(src["age_seconds"]),
                                                   self._age_text(src["age_limit_seconds"])))
            return self.fail(KieError("price_stale", why), model_id=model, warnings=w,
                             data={"pricing_desc": src["raw"], "credits_estimate": None, "price_source": sid,
                                   "price_stale": True, **age_kw})
        raw = src["raw"]
        if request is not None:
            q = quote_price(raw, request)
            if not q["ok"]:
                return self.fail(KieError(q["code"], q["reason"]), model_id=model, warnings=w,
                                 data={"pricing_desc": raw, "credits_estimate": None, "price_source": sid,
                                       "price_basis": "exact_request", "price_stale": False,
                                       "request": q["request"], **age_kw})
            parsed = parse_pricing(raw)
            d = {"pricing_desc": raw, "credits_min": parsed["credits_min"], "credits_max": parsed["credits_max"],
                 "unit": q["unit"], "units": units, "credits_estimate": q["credits"],
                 "preflight_required": preflight_amount(q["credits"]), "preflight_multiplier": PREFLIGHT_MULT,
                 "price_source": sid, "price_basis": "exact_request", "price_stale": False,
                 "request": q["request"], "matched": q["matched"],
                 "billing_rule": {"input_plus_output": q["bills_input_plus_output"]}, **age_kw}
            return self.result(model_id=model, schema_source=sid, warnings=w, data=d)
        spec = parse_price_entries(raw)
        if any(e["unit"] in _UNKNOWN_PRICE_UNITS for e in spec["entries"]):
            bad = next(e["unit"] for e in spec["entries"] if e["unit"] in _UNKNOWN_PRICE_UNITS)
            return self.fail(KieError("price_unit_unknown",
                                      "pricing text prices in %s, which has no bounded cost; no paid request" % bad),
                             model_id=model, warnings=w,
                             data={"pricing_desc": raw, "credits_min": None, "credits_max": None, "unit": None,
                                   "units": units, "credits_estimate": None, "preflight_required": None,
                                   "preflight_multiplier": PREFLIGHT_MULT, "price_source": sid, **age_kw})
        parsed = parse_pricing(raw)
        if parsed["credits_max"] is None:
            u = _unit_in(raw)
            if u in _UNKNOWN_PRICE_UNITS:
                code, msg = "price_unit_unknown", "pricing text prices in %s, which has no bounded cost; no paid request" % u
            else:
                code, msg = "price_unavailable", ("pricing text has no credit figure (price source: %s); no paid request" % sid)
            return self.fail(KieError(code, msg), model_id=model, warnings=w,
                             data={"pricing_desc": raw, "credits_min": parsed["credits_min"],
                                   "credits_max": parsed["credits_max"], "unit": parsed["unit"], "units": units,
                                   "credits_estimate": None, "preflight_required": None,
                                   "preflight_multiplier": PREFLIGHT_MULT, "price_source": sid, **age_kw})
        est = (round(parsed["credits_max"] * units, 4) if parsed["unit"] == "per-character"
               else estimate_credits(parsed, units))
        if parsed["unit"] in SCALING_UNITS or parsed["unit"] == "per-character":
            w = w + ["price is %s; estimate = highest listed tier x units (%s)" % (parsed["unit"], units)]
        if raw and re.search(r"(?i)input video duration", raw):
            w = w + ["billing counts input plus output video duration: pass --units as the total seconds"]
        d = {"pricing_desc": raw, "credits_min": parsed["credits_min"], "credits_max": parsed["credits_max"],
             "unit": parsed["unit"], "units": units, "credits_estimate": est,
             "preflight_required": preflight_amount(est), "preflight_multiplier": PREFLIGHT_MULT,
             "price_source": sid, "price_basis": "highest_tier", "price_stale": False, **age_kw}
        return self.result(model_id=model, schema_source=sid, warnings=w, data=d)

    def cmd_quote(self, model, request=None):
        """Exact-request price: the highest safe cost for model + request, or a refusal (no paid request)."""
        return self.cmd_price(model, 1, request=request if request is not None else {})

    def cmd_preflight(self, model, units=1, price=None, request=None):
        p = price or self.cmd_price(model, units, request=request)  # `price`: a cmd_default_price answer
        model = HAPPYWAN if is_omni_video(model) else model
        if p["state"] == "fail":
            return p
        need = p["data"]["preflight_required"]
        if need is None:
            return self.fail(KieError("price_unestimable", "no numeric price for %s; cannot preflight" % model),
                             model_id=model, warnings=p["warnings"], data=p["data"])
        try:
            bal = self.call("GET", self.api + "/api/v1/chat/credit").get("data")
        except KieError as e:
            return self.fail(e, model_id=model, warnings=p["warnings"], data=p["data"])
        if not isinstance(bal, (int, float)) or isinstance(bal, bool):
            return self.fail(KieError("bad_response", "credit balance is not a number"), model_id=model, data=p["data"])
        short = max(0.0, round(need - bal, 2))
        d = dict(p["data"], balance=bal, required=need, ok=short == 0, shortfall=short)
        if short:
            return self.result(state="fail", model_id=model, warnings=p["warnings"], data=d,
                               error={"code": "insufficient_credits",
                                      "msg": "balance %s is short by %s credits (required %s = price x %s)" % (
                                          bal, short, need, PREFLIGHT_MULT)})
        return self.result(state="validated", model_id=model, warnings=p["warnings"], data=d)

    # -- success rate (shared 1 req/s discovery budget)
    def success_rate(self, model):
        j = self.call("GET", "%s/api/v1/models/%s/success-rate" % (self.api, urllib.parse.quote(model, safe="/")),
                      discovery=True)
        d = j.get("data") or {}
        pts = d.get("points") if isinstance(d, dict) else None
        pts = pts if isinstance(pts, list) else []
        rates = [p["successRate"] for p in pts if isinstance(p, dict) and isinstance(p.get("successRate"), (int, float))]
        return {"points": len(pts), "samples": len(rates),
                "avg_success_rate": round(sum(rates) / len(rates), 2) if rates else None,
                "last_success_rate": rates[-1] if rates else None,
                "all_normal": all(p.get("isNormal") is not False for p in pts if isinstance(p, dict)) if pts else None}

    def cmd_success_rate(self, model):
        try:
            d = self.success_rate(model)
        except KieError as e:
            return self.fail(e, model_id=model)
        w = [] if d["samples"] else ["no monitoring data in the last 24 hours (not the same as 0 percent)"]
        return self.result(model_id=model, warnings=w, data=d)

    # -- prompt budget (owner order 2026-10-05: 95-100 percent of max, never below 80 percent)
    def _limits(self, model):
        """Limit resolution order: (1) an owner-declared cap, (2) the live schema, (3) the registry
        snapshot, (4) the policy owner's vendor-confirmed figure. The owner cap outranks the
        vendor schema; the vendor number remains recorded and is named in the warning."""
        notes, pf = [], {"name": None, "maxLength": None, "verbatim": False, "max_source": None, "limits_listed": []}
        src = "none"
        try:
            oa, fetched, ssrc = self.schema(model)
            path, method, body = pick_submit(oa)
            fields, _, _ = flatten_input(self.input_schema(path, body))
            pf, src = prompt_field_of(model, fields, self._task_types(model)), "live-schema:" + ssrc
        except KieError as e:
            notes.append("live schema unavailable (%s: %s)" % (e.code, self.redact(e.msg)))
            ent = self.reg_entry(model)
            if ent and isinstance(ent.get("prompt_field"), dict):
                pf, src = dict(pf, **ent["prompt_field"]), "registry"
                notes += self._reg_note()
        mx, how = pf.get("maxLength"), pf.get("max_source")
        pol, owner, confirmed, n43 = policy_limit(model)
        # OWNER CAP PRECEDENCE (Trevor 2026-11-08): an owner-declared cap outranks the live
        # vendor schema for prompt length. The vendor figure is kept in the note for provenance
        # and in models.json; it is never rewritten or deleted. The family fallback is what makes
        # a sibling route (flare vs sunburst) inherit the one family ruling instead of falling
        # back to the vendor figure.
        ocap, oowner = policy_owner_cap_family(model)
        if ocap is not None:
            if mx is not None and mx != ocap:
                notes.append("OWNER RULING (2026-11-08): %s declares owner_prompt_cap_chars %d; %s publishes %d; "
                             "the owner cap governs and the vendor figure is retained for provenance" % (
                                 oowner, ocap, src, mx))
            mx, src = ocap, "owner-ruling:%s" % oowner
        elif pf.get("name") is not None and pol:
            if confirmed and how != "schema":
                notes.append("owner-confirmed limit %s from %s used over %s" % (pol, owner, how or "no stated limit"))
                mx, src = pol, "policy-owner:%s (owner-confirmed)" % owner
            elif mx is None:
                mx, src = pol, "policy-owner:%s" % owner
            elif pol != mx:
                notes.append("policy owner %s records %s; %s says %s; using %s" % (owner, pol, src, mx, mx))
        if ocap is None and n43 and mx is not None and n43 != mx:
            notes.append("N43's recorded %s (owner-confirmed 2026-08-27) is superseded by KIE's live schema as of 2026-10-05: "
                         "%s is the hard limit (KIE rejects longer prompts)" % (n43, mx))
        if how == "description" and src.startswith(("live", "registry")):
            src += " (stated in the field description, not a schema maxLength)"
        if pf.get("limits_listed"):
            notes.append("description lists several limits %s (per-version table); using the most common %s" % (
                pf["limits_listed"], pf.get("maxLength")))
        band, band_owner = policy_band(model)
        ceiling = ceiling_only_field(model, pf.get("name"))
        if ceiling:
            notes.append("%s is a ceiling-only field for %s (no floor: short text by design)" % (
                pf.get("name"), model))
        return {"field": pf.get("name"), "max": mx, "verbatim": bool(pf.get("verbatim")), "source": src,
                "notes": notes, "band": band, "band_owner": band_owner, "ceiling_only": ceiling}

    def _task_types(self, model):
        c = self._read(self._cpath("catalog.json")) or {}
        for m in c.get("models", []):
            if m.get("model") == model:
                return m.get("taskType") or []
        ent = self.reg_entry(model)
        return (ent or {}).get("taskType") or []

    def cmd_prompt_budget(self, model, check=False, prompt_text=None):
        """Prompt band for one model. The policy owns the band, the count and the hash.

        Exit codes (CLI): 0 pass; 3 below the 80 percent hard floor (ADD named); 4 above the
        documented maximum (CUT named); 5 in the 80-to-below-95 percent band, which PASSES with
        a warn-and-expand ADD, or out of band otherwise (above the target ceiling, or an UNKNOWN
        maximum, which never passes).
        """
        lim = self._limits(model)
        p = _policy()
        d = {"field": lim["field"], "max": lim["max"], "verbatim": lim["verbatim"],
             "limit_source": lim["source"], "floor": None, "target_min": None,
             "target_max": lim["max"], "status": "OK", "exit_code": 0,
             "max_known": lim["max"] is not None, "provider": "kie",
             "policy_version": getattr(p, "POLICY_VERSION", None), "schema_version": None}
        w = list(lim["notes"])
        if p is None:
            d.update(status="POLICY_UNAVAILABLE", exit_code=5, max_known=False)
            w.append("shared-utils/prompt_policy.py is missing: refusing (fail closed)")
            return self.result(state="fail", model_id=model, warnings=w, data=d, error={
                "code": "policy_unavailable",
                "msg": "the canonical prompt policy is unavailable; no band was invented"})
        if lim["field"] is None:
            d["status"] = "NO_PROMPT_FIELD"
            w.append("no prompt field found for %s; nothing to budget" % model)
            return self.result(state="validated", model_id=model, warnings=w, data=d)

        mx, band = lim["max"], lim["band"]
        ceiling = lim["ceiling_only"] or lim["verbatim"]
        override = None
        if band and mx is not None:
            # Owner band (U15c): an explicit, recorded per-model band still governs.
            if band["hard_max"] != mx:
                w.append("owner band %s raises the max to %d from %s" % (
                    lim["band_owner"], band["hard_max"], mx))
            mx = band["hard_max"]
            override = band
            d.update(max=mx, floor=band["floor"], target_min=band["target_min"],
                     target_max=band["target_max"], band_owner=band["owner"],
                     below_floor_action=band.get("below_floor"),
                     above_target_action=band.get("above_target"))
            w.append("owner band from %s: floor %d, target %d-%d, hard max %d (%s) - the house "
                     "band does not apply here" % (lim["band_owner"], band["floor"],
                                                   band["target_min"], band["target_max"], mx,
                                                   band["owner"]))
        elif mx is None:
            d.update(status="UNKNOWN_MAX", exit_code=5)
            w.append("prompt maximum UNKNOWN for %s: no schema maxLength and no policy-owner limit; "
                     "an unknown maximum cannot pass" % model)
            return self.result(state="fail", model_id=model, warnings=w, data=d, error={
                "code": "prompt_max_unknown",
                "msg": "prompt maximum UNKNOWN for %s; refusing to pass a prompt with no verified maximum"
                       % model})
        elif ceiling:
            d.update(floor=None, target_min=None, target_max=mx)
            d["status"] = "VERBATIM" if lim["verbatim"] else "CEILING_ONLY"
            w.append("%s is %s: no floor, ceiling %d applies" % (
                lim["field"], "verbatim content (spoken or sung exactly)" if lim["verbatim"]
                else "ceiling-only (no floor)", mx))
        else:
            b = p.band_numbers(mx)
            d.update(floor=b["floor"], target_min=b["target_min"], target_max=b["target_max"])

        if not check:
            return self.result(state="validated", model_id=model, warnings=w, data=d)

        verdict = p.evaluate(
            prompt_text or "", model=model, max_chars=mx, max_source=lim["source"],
            kind="verbatim" if lim["verbatim"] else "descriptive",
            ceiling_only=bool(lim["ceiling_only"]), band_override=override,
            limit={"max": mx})
        d.update(chars=verdict["count"], percent_of_max=verdict["ratio"], ratio=verdict["ratio"],
                 floor=verdict["floor"], target_min=verdict["target_min"],
                 target_max=verdict["target_max"], status=verdict["status"],
                 prompt_sha256=verdict["prompt_sha256"],
                 policy_version=verdict["policy_version"],
                 schema_version=verdict["schema_version"])
        w = w + list(verdict["warnings"])
        code = {"PASS": 0, "VERBATIM_EXEMPT": 0, "CEILING_ONLY": 0, "TRIM": 0,
                "BELOW_FLOOR": 3, "ABOVE_MAX": 4}.get(verdict["status"], 5)
        d["exit_code"] = code
        if verdict["ok"]:
            return self.result(state="validated", model_id=model, warnings=w, data=d)
        if verdict["status"] == "ABOVE_MAX":
            d["cut"] = verdict["cut"]
            err = {"code": "prompt_above_max",
                   "msg": "prompt is %d chars; max is %d; CUT exactly %d chars" % (
                       verdict["count"], mx, verdict["cut"])}
        elif verdict["status"] == "BELOW_FLOOR":
            d.update(add_to_floor=verdict["add"],
                     add_to_target=(verdict["target_min"] - verdict["count"])
                     if verdict["target_min"] is not None else verdict["add"])
            err = {"code": "prompt_below_floor", "msg": verdict["message"]}
        else:
            err = {"code": "prompt_out_of_band", "msg": verdict["message"]}
        return self.result(state="fail", model_id=model, warnings=w, data=d, error=err)

    # -- latest generation of a family (owner order 2026-10-05: GPT Image follows the newest generation)
    def _promo_state(self):
        return self._read(self._cpath("promotion-state.json")) or {}

    def _groups(self, entries, caps):
        """entries: [{id, taskType}] -> {(version key, variant): {version, variant, routes{cap: [ids]}}}."""
        groups = {}
        for e in entries:
            v = version_of(e["id"])
            if v is None:
                continue
            g = groups.setdefault((_vkey(v), variant_of(e["id"])),
                                  {"version": v, "variant": variant_of(e["id"]), "routes": {}})
            for tt in e.get("taskType") or []:
                g["routes"].setdefault(tt, []).append(e["id"])
        want = {c.lower() for c in caps}
        out = {}
        for k, g in groups.items():
            have = {t.lower(): t for t in g["routes"]}
            if want and not want <= set(have):
                continue
            order = [c.lower() for c in caps] if caps else sorted(have)  # caller's capability order is stable
            g["routes"] = {have[c]: sorted(g["routes"][have[c]])[0] for c in order}
            out[k] = g
        return out

    def _resolve_latest(self, entries, caps, cur, readable, rank):
        """Newest generation with every capability route readable; variant preference per owner order."""
        notes, groups = [], self._groups(entries, caps)
        cur_var = variant_of(cur) if cur else None
        for vk in sorted({k[0] for k in groups}, reverse=True):
            viable = []
            for k, g in sorted((k, g) for k, g in groups.items() if k[0] == vk):
                bad = [i for i in g["routes"].values() if not readable(i)]
                if bad:
                    notes.append("skipped %s: schema not readable for %s" % ("-".join(map(str, vk)) + (g["variant"] and "/" + g["variant"] or ""), ", ".join(bad)))
                else:
                    viable.append(g)
            if not viable:
                continue
            same = [g for g in viable if g["variant"] == cur_var]
            if same:
                return same[0], "variant-match", notes, viable
            if len(viable) == 1:
                return viable[0], "only-candidate", notes, viable
            rk = {id(g): rank(g) for g in viable}  # one live success-rate read per candidate
            ranked = sorted(viable, key=lambda g: (-rk[id(g)][0], rk[id(g)][1], g["variant"] or ""))
            return ranked[0], ("success-rate" if rk[id(ranked[0])][0] != rk[id(ranked[-1])][0] else "price"), notes, viable
        return None, "none", notes, []

    def cmd_latest_family(self, family, capabilities=None, current=None, refresh=False):
        caps = capabilities or DEFAULT_CAPS.get(family) or []
        st = self._promo_state().get(family) or {}
        cur = current or (st.get("routes") or {}).get(caps[0] if caps else "") or KNOWN_DEFAULTS.get(family)
        key = hashlib.sha256(json.dumps([family, sorted(caps), variant_of(cur) if cur else None]).encode()).hexdigest()[:20]
        cp = self._cpath("latest", key + ".json")
        c = self._read(cp)
        if c and not refresh and self.now() - c.get("fetched_at", 0) < LATEST_TTL:
            return self.result(capability=family, schema_source="latest:cache", schema_fetched_at=c["fetched_at"],
                               warnings=list(c.get("warnings") or []), data=dict(c["data"], source="cache"))
        w, source = [], "live"
        try:
            models, fetched, csrc = self.catalog()
            entries = [{"id": m.get("model"), "taskType": m.get("taskType") or [], "price": m.get("pricingDesc")}
                       for m in models if family_of(m.get("model")) == family]
            readable = lambda i: self._readable(i)
            by_id = {e["id"]: e for e in entries}

            def rank(g):  # live 24h success rate (higher first), then lower price
                i = next(iter(g["routes"].values()))
                try:
                    sr = self.success_rate(i)["avg_success_rate"]
                except KieError:
                    sr = None
                est = estimate_credits(parse_pricing(by_id.get(i, {}).get("price")))
                return (sr if sr is not None else -1.0, est if est is not None else float("inf"))
        except KieError as e:
            w.append("live catalog unavailable (%s: %s); using the registry snapshot" % (e.code, self.redact(e.msg)))
            reg = self.registry()[1]
            if not reg:
                return self.fail(KieError("latest_unavailable", "no live catalog and no registry; caller falls back to its own default"),
                                 warnings=w)
            source, fetched = "registry", None
            w += self._reg_note()
            entries = [{"id": i, "taskType": m.get("taskType") or [], "ok": (m.get("schema") or {}).get("readable")}
                       for i, m in reg.items() if family_of(i) == family]
            ok = {e["id"]: e["ok"] for e in entries}
            readable = lambda i: bool(ok.get(i))

            def rank(g):  # registry has no live success rate: price decides
                raw = ((reg.get(next(iter(g["routes"].values()))) or {}).get("pricing") or {}).get("raw")
                return (-1.0, estimate_credits(parse_pricing(raw)) or float("inf"))
        g, by, notes, viable = self._resolve_latest(entries, caps, cur, readable, rank)
        if g is None:
            return self.fail(KieError("latest_unavailable", "no %s generation has all of %s with a readable schema" % (family, caps or "any")),
                             warnings=w + notes)
        routes = g["routes"]
        first = routes[caps[0]] if caps and caps[0] in routes else next(iter(routes.values()))
        prev = (st.get("routes") or {}).get(caps[0] if caps else "") or KNOWN_DEFAULTS.get(family)
        changed = bool(prev) and first != prev
        d = {"family": family, "version": g["version"], "variant": g["variant"], "routes": routes, "default": first,
             "chosen_by": by, "previous_default": prev, "changed": changed, "source": source,
             "candidates": [{"version": x["version"], "variant": x["variant"], "routes": x["routes"]} for x in viable]}
        if source == "live":
            if changed or not st:
                self._write(self._cpath("promotion-state.json"), dict(self._promo_state(), **{family: {
                    "routes": routes, "at": int(self.now())}}))
            if changed:
                self.receipt("default_promotion", family=family, previous=prev, current=first, routes=routes, chosen_by=by)
                self._write(os.path.join(self.rdir, "promotions", "%s-%d.json" % (family, int(self.now()))),
                            {"family": family, "previous": prev, "current": first, "routes": routes, "chosen_by": by,
                             "ts": int(self.now())})
                w.append("DEFAULT CHANGED for %s: %s -> %s (receipt written; report to the operator)" % (family, prev, first))
            self._write(cp, {"fetched_at": self.now(), "data": d, "warnings": w + notes})
        return self.result(capability=family, schema_source="latest:" + source, schema_fetched_at=fetched,
                           warnings=w + notes, data=d)

    def default_model(self, family="gpt-image", edit=False):
        """The fleet default model id: the newest Sunburst generation in the live catalog that has a per-picture
        price (a per-picture catalog price, or a row in the reference evidence), else the 2.6 Sunburst pin.
        edit=True gives the image-to-image route (a source image is given). Never raises; never picks a
        generation that has no picture price, and never a variant other than Sunburst."""
        cap = "Image to Image" if edit else "Text to Image"
        pin = PINNED_DEFAULTS[cap]
        try:
            ev = load_price_evidence()
            entries = [{"id": m.get("model"), "taskType": m.get("taskType") or []} for m in self.catalog()[0]
                       if family_of(m.get("model")) == family and variant_of(m.get("model")) == DEFAULT_VARIANT
                       and (is_picture_priced(m.get("pricingDesc")) or reference_table(ev, m.get("model")))]
            g = self._resolve_latest(entries, DEFAULT_CAPS[family], pin, self._readable, lambda g: (0.0, 0.0))[0]
            if g and g["routes"].get(cap):
                return g["routes"][cap]
        except Exception:  # noqa: BLE001  (an unresolvable default is the pin, not a crash)
            pass
        return pin

    def cmd_default_price(self, family="gpt-image", quality=None, edit=False, units=1):
        """cmd_price-shaped answer for the default model at a quality (default medium): a per-picture price.

        The text lists every size tier (1K, 2K, 4K); the caller picks its size from it.

        The catalog's own text when it is already per picture; else KIE's published per-picture reference row
        for that quality (an estimate; actual billed by tokens). No row for the model or quality: a failure,
        never a token price (a token-priced model without a picture row stays refused)."""
        if isinstance(quality, str) and not quality.strip():
            quality = None  # a blank quality is not a named quality: medium applies
        q = DEFAULT_QUALITY if quality is None else quality  # a caller-named quality is never replaced
        model = self.default_model(family, edit)
        if q not in QUALITY_ENUM:
            return self.fail(KieError("bad_quality", "quality %r is not one of %s" % (q, ", ".join(QUALITY_ENUM))), model_id=model)
        p = self.cmd_price(model, units)
        if p["state"] != "fail" and p["data"]["unit"] in PICTURE_PRICE_UNITS:
            return dict(p, data=dict(p["data"], model=model, quality=q))
        ev = load_price_evidence()
        rows = (reference_table(ev, model) or {}).get(q)
        if not rows:
            return self.fail(KieError("no_picture_price", "no per-picture price for %s at quality %s" % (model, q)), model_id=model)
        per = ev.get("usd_per_credit") or 0.005
        desc = "; ".join("%s credits ($%s) for %s K" % (rows[t], round(rows[t] * per, 6), t[:-1])
                         for t in sorted(rows, key=lambda t: int(t[:-1]))) + " (reference price per picture, quality %s)" % q
        nums = sorted(rows.values())
        d = {"pricing_desc": desc, "credits_min": nums[0], "credits_max": nums[-1], "unit": "per-image", "units": units,
             "credits_estimate": round(nums[-1] * units, 4), "price_source": "reference-evidence", "model": model,
             "quality": q, "price_note": ev.get("label"), "adders": ev.get("adders")}
        d["preflight_required"] = preflight_amount(d["credits_estimate"])
        d["preflight_multiplier"] = PREFLIGHT_MULT
        return self.result(model_id=model, schema_source="reference-evidence", warnings=[ev.get("label") or ""], data=d)

    def _readable(self, model):
        try:
            self.schema(model)
            return True
        except KieError:
            return False

    # -- catalog views (no paid call; the refresh is a read)
    def cmd_catalog(self, model=None, refresh=False, snapshot_dir=None):
        """One normalized catalog: exact id, capability, endpoint/envelope, inputs, allowed values, limits,
        price units, availability, fetched_at; saved copy age; optional deterministic dated snapshot."""
        try:
            r = self.refresh_catalog(force=refresh)
        except KieError as e:
            return self.fail(e, model_id=model)
        st = r["state"] or {}
        recs = list(st.get("normalized") or self._normalize_rows(
            st.get("models") or [], st.get("fetched_at") or 0, st.get("absent"), st.get("retired")))
        age = max(0, int(self.now() - float(st.get("fetched_at") or 0)))
        ttl = int(st.get("ttl_seconds") or CATALOG_TTL)
        if model:
            recs = [x for x in recs if x["id"] == model]
            if not recs:
                return self.fail(KieError("model_not_found", "no catalog record for %s" % model),
                                 model_id=model, data={"generated_at": st.get("generated_at"), "age_seconds": age})
        d = {"generated_at": st.get("generated_at"), "fetched_at": st.get("fetched_at"), "age_seconds": age,
             "ttl_seconds": ttl, "stale": age >= ttl, "source": r["source"], "good_reads": st.get("good_reads"),
             "count": len(recs), "retired_ids": sorted((st.get("retired") or {}).keys()),
             "absent_ids": sorted((st.get("absent") or {}).keys()),
             "last_refresh_error": r.get("error"), "models": recs}
        if snapshot_dir:
            try:
                d["snapshot_path"] = self.write_catalog_snapshot(st, snapshot_dir)
            except OSError as e:
                return self.fail(KieError("snapshot_failed", "snapshot not written: %s" % e),
                                 model_id=model, data=d)
        return self.result(model_id=model, schema_source="catalog:" + r["source"],
                           schema_fetched_at=st.get("fetched_at"), data=d)

    def cmd_what_changed(self, old_path, new_path):
        """No-spend report comparing two saved catalog snapshots; never touches the network."""
        try:
            old, new = _load_json(old_path), _load_json(new_path)
        except (OSError, ValueError) as e:
            return self.fail(KieError("bad_snapshot", "cannot read snapshot: %s" % e))
        for label, doc in (("old", old), ("new", new)):
            if not isinstance(doc, dict) or not isinstance(doc.get("models"), list):
                return self.fail(KieError("bad_snapshot", "%s snapshot needs a models list" % label))
        return self.result(data=catalog_diff(old, new))

    # -- account
    def cmd_credits(self):
        try:
            j = self.call("GET", self.api + "/api/v1/chat/credit")
        except KieError as e:
            return self.fail(e)
        return self.result(data={"credits": j.get("data")})

    def cmd_health(self):
        d = {"key": "SET" if self.key else "NOT-SET", "mode": self.mode, "cache_dir": self.cache,
             # F21 item 11: the durable root and the evidence directory this adapter writes,
             # printed so an operator can see WHICH root answered (path only, never a secret).
             "data_root": self.data_root, "receipts_dir": self.rdir,
             "data_root_resolver": (self.layout or {}).get("resolver"),
             "data_root_warning": self.data_root_warning,
             "data_migration_note": getattr(self, "migration_note", None)}
        st = self._catalog_state()
        if st:  # saved catalog copy age (local file only; no network)
            age = max(0, int(self.now() - float(st.get("fetched_at") or 0)))
            ttl = int(st.get("ttl_seconds") or CATALOG_TTL)
            d.update({"catalog_generated_at": st.get("generated_at"), "catalog_age_seconds": age,
                      "catalog_ttl_seconds": ttl, "catalog_stale": age >= ttl})
        bo = self._backoff_state()
        if bo:
            d["catalog_last_refresh_error"] = bo.get("last_error")
            d["catalog_next_try_at"] = bo.get("next_try_at")
        if not self.key:
            return self.result(state="fail", error={"code": "no_key", "msg": "KIE_API_KEY is not set"}, data=d)
        try:
            d["credits"] = self.call("GET", self.api + "/api/v1/chat/credit").get("data")
        except KieError as e:
            return self.fail(e, data=d)
        return self.result(data=d)
# <<< END EMBEDDED SKILL-74 CLIENT


# >>> BEGIN EMBEDDED SECRET-HELPER (generated by 47-movie-producer/scripts/embed_kie_client.py; do not edit by hand)
# source: shared-utils/secret_helper.py; the section after the imports is that file from `_REALISH_RE` through
# `looks_like_real_key`, byte for byte (placeholder, provider-shape and entropy gate).
_EMBEDDED_SECRET_HELPER_SHA256 = "87ea184676d72155fe437d16b3605f77a49363187ca46974fd84da15f239dad6"
import math
import re
from typing import Dict, Optional
# Value shapes that read as real keys: mixed-case alphanumerics with
# punctuation like -_:. in provider-typical prefixes, long enough to be real.
_REALISH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-:.+/=]{9,}$")

_LOW_WORDS = {
    "true", "false", "yes", "no", "null", "none", "undefined", "n/a", "na",
}
# Placeholder WORDS (2026-10 whole-token rule). A word only counts when it is a whole
# token: preceded by the start of the value or a non-alphanumeric delimiter, and not
# followed by a letter or digit (it must end at the end or at a delimiter). It never matches inside a
# random alphanumeric run, so genuine keys that happen to contain "demo", "todo",
# "sample" and so on are no longer falsely rejected. Kept in step with install.sh
# looks_like_real_key (same token list, same boundary rule).
_PLACEHOLDER_TOKENS = (
    "your_key", "your-key", "your_api", "your-api", "yourkey", "your_token",
    "replace_me", "replace-me", "replaceme", "changeme", "change_me", "change-me",
    "here", "placeholder", "example", "sample", "dummy", "demo",
    "test_key", "test-key", "fake_key", "fake-key",
    "todo", "tbd", "fill_in", "fill-in", "fillin", "paste-your", "paste_your",
    "paste-real", "paste_real", "pastereal", "insert_your", "insert-your",
    "enter_your", "enter-your", "set_your", "set-your", "no_key", "nokey",
    "none_yet", "not_set", "not-set", "unset", "missing",
    "your_client", "key_here", "token_here",
)
# A run of five or more x (xxxxx) is filler wherever it appears (a random key never has one).
_PLACEHOLDER_TOKEN_RE = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(
        re.escape(t) for t in sorted(_PLACEHOLDER_TOKENS, key=len, reverse=True))
    + r")(?![a-z0-9])|x{5,}")
# Documented placeholder PREFIXES (sk-test..., sk-xxx..., sk-example..., sk-replace...).
_PLACEHOLDER_PREFIX_RE = re.compile(r"^sk-(?:test|xxx|example|replace)")

# Provider shape regexes (canonical var name -> anchored regex). Mirrors the
# stage-1 table in install.sh looks_like_real_key; extend both together.
_PROVIDER_SHAPE = {
    "OPENAI_API_KEY": re.compile(r"^sk-(proj-|svcacct-|admin-)?[A-Za-z0-9_-]{32,}$"),
    "ANTHROPIC_API_KEY": re.compile(r"^sk-ant-(api03-)?[A-Za-z0-9_-]{80,}$"),
    "GEMINI_API_KEY": re.compile(r"^AIza[A-Za-z0-9_-]{35}$"),
    "GOOGLE_API_KEY": re.compile(r"^AIza[A-Za-z0-9_-]{35}$"),
    "OPENROUTER_API_KEY": re.compile(r"^sk-or-(v1-)?[A-Za-z0-9_-]{32,}$"),
    "GITHUB_TOKEN": re.compile(r"^(gh[poursr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{82}|[a-f0-9]{40})$"),
    "BRAVE_SEARCH_API_KEY": re.compile(r"^BSA[A-Za-z][A-Za-z0-9_-]{20,}$"),
    "BRAVE_API_KEY": re.compile(r"^BSA[A-Za-z][A-Za-z0-9_-]{20,}$"),
    "TAVILY_API_KEY": re.compile(r"^tvly-[A-Za-z0-9_-]{20,}$"),
    "DEEPSEEK_API_KEY": re.compile(r"^sk-[a-f0-9]{32,}$"),
    "OLLAMA_API_KEY": re.compile(r"^(sk-ollama-)?[A-Za-z0-9_-]{32,}$"),
    "OLLAMA_CLOUD_API_KEY": re.compile(r"^(sk-ollama-)?[A-Za-z0-9_-]{32,}$"),
    "KIE_API_KEY": re.compile(r"^[A-Za-z0-9_-]{24,}$"),
    "TELEGRAM_BOT_TOKEN": re.compile(r"^[0-9]{8,12}:[A-Za-z0-9_-]{30,40}$"),
    "SUPABASE_SERVICE_ROLE_KEY": re.compile(
        r"^(eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|sb_secret_[A-Za-z0-9_-]{20,})$"),
    "GOHIGHLEVEL_API_KEY": re.compile(
        r"^(eyJ[A-Za-z0-9_.-]{30,}|pit-[A-Za-z0-9_-]{20,}|[A-Za-z0-9_-]{40,})$"),
    "GOHIGHLEVEL_LOCATION_ID": re.compile(r"^[A-Za-z0-9]{20,28}$"),
    "ELEVENLABS_API_KEY": re.compile(r"^[a-f0-9]{32}$|^sk_[A-Za-z0-9_-]{32,}$"),
    "CONTEXT7_API_KEY": re.compile(r"^ctx7sk-[A-Za-z0-9_-]{20,}$"),
    "CLOUDFLARE_ZHW_APPS_API_TOKEN": re.compile(r"^[A-Za-z0-9_-]{30,}$"),
}


def is_placeholder(value: str) -> bool:
    """True when the value is obviously a placeholder, empty, or trivially
    low-information. Pure predicate; no filesystem, no provider regexes."""
    if value is None:
        return True
    value = str(value).strip()
    if len(value) < 10:
        return True
    low = value.lower()
    if low in _LOW_WORDS:
        return True
    if _PLACEHOLDER_PREFIX_RE.search(low) or _PLACEHOLDER_TOKEN_RE.search(low):
        return True
    if low.endswith("example"):  # the gitleaks documentation suffix (AKIAIOSFODNN7EXAMPLE)
        return True
    # Template shapes: <TODO>, [REPLACE], {{var}}
    if value.startswith("<") and value.endswith(">"):
        return True
    if value.startswith("[") and value.endswith("]"):
        return True
    if "{{" in value and "}}" in value:
        return True
    return False


def _entropy(value: str) -> float:
    if not value:
        return 0.0
    freq: Dict[str, int] = {}
    for ch in value:
        freq[ch] = freq.get(ch, 0) + 1
    n = len(value)
    return -sum((c / n) * math.log2(c / n) for c in freq.values())


def looks_like_real_key(value: str, canonical: Optional[str] = None) -> bool:
    """Placeholder rejection gate. True only when the value plausibly is a
    real key for `canonical`. Keep byte-compatible with install.sh's bash
    implementation of the same name — extend both together."""
    if value is None:
        return False
    value = str(value).strip()
    if is_placeholder(value):
        return False
    low = value.lower()

    # Stage 1: provider shape. A known provider whose documented shape does
    # NOT match is rejected outright (it is not this provider's credential).
    shape = _PROVIDER_SHAPE.get(canonical or "")
    if shape is not None and not shape.match(value):
        return False

    # Stage 2 (shape gate passed or unknown provider): must look like a key.
    if not _REALISH_RE.match(value):
        return False

    # Stage 3: Shannon entropy floor, 3.0 bits/char (gitleaks band).
    if _entropy(value) < 3.0:
        return False
    return True
# <<< END EMBEDDED SECRET-HELPER


# >>> BEGIN EMBEDDED SHARED-UTILS (generated by 47-movie-producer/scripts/embed_kie_client.py; do not edit by hand)
# source: the files named below, each carried byte for byte; used only on a box that has none of them
_EMBEDDED_SHARED_SHA256 = {
    "shared-utils/prompt_policy.py": "c37dc5e23fac00a2cd04a59a96a59e78497398b558b58b60c59d6598d884e54d",
    "shared-utils/kie_counter.py": "10264a6dde801ef7f662e4bdd4ae396f98c5be69bfd58255569a03f6fb0af22d",
    "75-drama-song-ad-factory/references/speed-limits.json": "3d85031a637c42b52e08e5312f72c4aa5b655163b81b4c5c4612bc6b3132001d",
}
_EMBEDDED_SHARED_FILES = {
    "shared-utils/prompt_policy.py": (
        "#!/usr/bin/env python3\n"
        "# -*- coding: utf-8 -*-\n"
        "\"\"\"prompt_policy.py - THE canonical prompt-policy service (owner rule 12, 2026-10-05;\n"
        "Decision 1, 2026-10-15; Q1, 2026-10-17).\n"
        "\n"
        "Every gate that measures a prompt, freezes a provider payload, or enforces a copy\n"
        "profile calls THIS module. No gate keeps a second band, a second counter or a second\n"
        "freeze. The band is owner rule 12:\n"
        "\n"
        "    ratio = counted_code_points / verified_provider_max\n"
        "    95 <= ratio*100 <= 100      PASS\n"
        "    80 <= ratio*100 < 95        PASS with a WARN: warn and expand (BELOW_TARGET names the ADD)\n"
        "    below 80 percent            FAIL, particularly clear hard failure (BELOW_FLOOR)\n"
        "    above the documented max    FAIL (ABOVE_MAX)\n"
        "    maximum UNKNOWN             FAIL, never a silent PASS (UNKNOWN_MAX)\n"
        "\n"
        "The 80-to-below-95 band is the OWNER RULE's warn-and-expand middle band, restored from the\n"
        "owner order of 2026-10-05 (07-kie-setup/references/kie-common-rules.md section 12): \"Hard floor:\n"
        "80 percent (below it, reject and rewrite). Hard ceiling: 100 percent (above it, reject).\n"
        "80 to 95 percent: warn and expand.\" The order outranks the later code that made 94 percent fail,\n"
        "and that code never amended the order.\n"
        "\n"
        "COUNTING (Image Guide v5 convention, one implementation)\n"
        "  * strip a surrounding document fence (```lang ... ```) and leading YAML front matter\n"
        "    (metadata that is not part of the request);\n"
        "  * NFC-normalize, then trim ONCE;\n"
        "  * count Unicode code points, including internal whitespace, newlines and punctuation;\n"
        "  * JSON escaping is never applied to the counted string;\n"
        "  * the returned `counted_text` is the exact string that is submitted and hashed.\n"
        "  `text_sha256()` hashes the UTF-8 bytes of that same string.\n"
        "\n"
        "LIMIT RESOLUTION\n"
        "  The maximum is never hard-coded here. `resolve_limit()` asks the existing Skill 74\n"
        "  adapter (`kie_live_adapter.py prompt-budget --model ID --json`), which resolves the\n"
        "  live provider schema first, then its registry snapshot, then the policy owner. A\n"
        "  caller may pass a pre-resolved `limit` (the shared enforcer caches one per model) or\n"
        "  a `fallback_max` recorded by a policy owner, and the source is always recorded.\n"
        "\n"
        "FREEZE / BIND\n"
        "  `freeze()` measures, hashes and returns the receipt for the FINAL prompt plus the\n"
        "  canonical payload hash. `assert_payload()` re-derives the prompt from the payload\n"
        "  that will actually be sent, refuses drift, re-runs the band, and re-hashes the\n"
        "  payload. A review reference is bound to the same hash, so a review of an earlier\n"
        "  authored prompt never authorizes a different request. `apply_input_extra()` rejects\n"
        "  a late prompt override unless the caller asks for full revalidation.\n"
        "\n"
        "COPY PROFILES ARE SEPARATE\n"
        "  `evaluate_copy()` enforces a copy profile's own character/word limits on normalized\n"
        "  visible text. It never touches the image-prompt band and never computes a percentage\n"
        "  of a model maximum. `cta_requirement()` resolves CTA precedence explicitly: a\n"
        "  section contract's own prohibition wins over a profile-wide \"CTA every section\"\n"
        "  requirement; the profile requirement applies only where the section is silent.\n"
        "\n"
        "STDLIB ONLY. No secrets read, no network except the adapter subprocess it is asked for.\n"
        "\"\"\"\n"
        "import hashlib\n"
        "import json\n"
        "import math\n"
        "import os\n"
        "import re\n"
        "import subprocess\n"
        "import sys\n"
        "import unicodedata\n"
        "\n"
        "POLICY_VERSION = \"prompt-policy/2.0.0\"\n"
        "\n"
        "# Owner rule 12 band. Percentages only: never a model maximum.\n"
        "FLOOR_PERCENT = 95          # integral lower bound: ceil(0.95 * verified maximum)\n"
        "TARGET_PERCENT = 95         # the target range starts at the same bound\n"
        "CEILING_PERCENT = 100\n"
        "HARD_FLOOR_PERCENT = 80     # below this is a particularly clear hard failure\n"
        "\n"
        "UNITS = (\"chars\", \"bytes\", \"tokens\")\n"
        "\n"
        "_FENCE_OPEN = re.compile(r\"\\A\\s*```[^\\n]*\\n\")\n"
        "_FENCE_CLOSE = re.compile(r\"\\n```\\s*\\Z\")\n"
        "_FRONT_MATTER = re.compile(r\"\\A---[ \\t]*\\n.*?\\n---[ \\t]*(?:\\n|\\Z)\", re.S)\n"
        "\n"
        "\n"
        "class PromptPolicyError(ValueError):\n"
        "    \"\"\"The prompt is outside the owner rule 12 band.\"\"\"\n"
        "\n"
        "    def __init__(self, verdict):\n"
        "        self.verdict = verdict\n"
        "        super().__init__(verdict.get(\"message\") or verdict.get(\"status\") or \"prompt policy failed\")\n"
        "\n"
        "\n"
        "class PromptOverrideRejected(PromptPolicyError):\n"
        "    \"\"\"A later prompt override changed the request after measurement and was refused.\"\"\"\n"
        "\n"
        "\n"
        "# --------------------------------------------------------------------------- counting\n"
        "def strip_document_fence(text):\n"
        "    \"\"\"Remove a byte-order mark, a surrounding Markdown fence, and leading front matter.\n"
        "\n"
        "    Two passes: front matter may precede a fence, or sit INSIDE one. Stripping only in one\n"
        "    order left fenced metadata in the counted string and inflated the count.\n"
        "    \"\"\"\n"
        "    s = str(text).lstrip(\"\ufeff\")\n"
        "    for _ in range(2):\n"
        "        s = _FRONT_MATTER.sub(\"\", s)\n"
        "        s = _FENCE_OPEN.sub(\"\", s, count=1)\n"
        "        s = _FENCE_CLOSE.sub(\"\", s, count=1)\n"
        "    return s\n"
        "\n"
        "\n"
        "def normalize_text(text):\n"
        "    \"\"\"THE counted string: fence/metadata removed, NFC-normalized, trimmed ONCE.\"\"\"\n"
        "    return unicodedata.normalize(\"NFC\", strip_document_fence(text)).strip()\n"
        "\n"
        "\n"
        "def count_text(text):\n"
        "    \"\"\"Unicode code points of the counted string (internal whitespace included).\"\"\"\n"
        "    return len(normalize_text(text))\n"
        "\n"
        "\n"
        "def count_in_unit(text, unit):\n"
        "    \"\"\"Count in the provider's own unit. Tokens are never guessed.\"\"\"\n"
        "    if unit == \"chars\":\n"
        "        return count_text(text)\n"
        "    if unit == \"bytes\":\n"
        "        return len(normalize_text(text).encode(\"utf-8\"))\n"
        "    return None  # tokens need a provider tokenizer; an estimate is never a verdict\n"
        "\n"
        "\n"
        "def text_sha256(text):\n"
        "    \"\"\"SHA-256 of the exact counted string that is submitted.\"\"\"\n"
        "    return hashlib.sha256(normalize_text(text).encode(\"utf-8\")).hexdigest()\n"
        "\n"
        "\n"
        "def payload_sha256(payload):\n"
        "    \"\"\"Canonical identity of the frozen provider payload.\"\"\"\n"
        "    blob = json.dumps(payload, sort_keys=True, separators=(\",\", \":\"), ensure_ascii=False)\n"
        "    return hashlib.sha256(blob.encode(\"utf-8\")).hexdigest()\n"
        "\n"
        "\n"
        "# --------------------------------------------------------------------------- band math\n"
        "def band_numbers(max_chars, *, floor_percent=None, target_min=None, target_max=None):\n"
        "    \"\"\"The band for one verified maximum. Integer math: ceiling, never floor rounding.\"\"\"\n"
        "    m = int(max_chars)\n"
        "    pct = FLOOR_PERCENT if floor_percent is None else int(floor_percent)\n"
        "    floor = -(-m * pct // 100)\n"
        "    tmin = floor if target_min is None else int(target_min)\n"
        "    tmax = m if target_max is None else int(target_max)\n"
        "    return {\"max\": m, \"floor\": floor, \"target_min\": tmin, \"target_max\": tmax,\n"
        "            \"hard_floor\": -(-m * HARD_FLOOR_PERCENT // 100),\n"
        "            \"floor_pct\": pct, \"ceiling_pct\": CEILING_PERCENT}\n"
        "\n"
        "\n"
        "def _ratio(n, m):\n"
        "    return round(100.0 * n / m, 4) if m else None\n"
        "\n"
        "\n"
        "def _verdict(status, ok, n, unit=\"chars\", **kw):\n"
        "    v = {\"ok\": ok, \"status\": status, \"count\": n, \"chars\": n if unit == \"chars\" else kw.pop(\"chars\", None),\n"
        "         \"unit\": unit, \"max\": None, \"floor\": None, \"target_min\": None, \"target_max\": None,\n"
        "         \"hard_floor\": None, \"add\": None, \"cut\": None, \"ratio\": None,\n"
        "         \"source\": None, \"model\": None, \"provider\": None, \"schema_version\": None,\n"
        "         \"policy_version\": POLICY_VERSION, \"kind\": None, \"counted_text\": None,\n"
        "         \"prompt_sha256\": None, \"anatomy\": None, \"review_ref\": None,\n"
        "         \"separate_limit\": None, \"band_status\": None, \"warnings\": [], \"problems\": [],\n"
        "         \"message\": \"\"}\n"
        "    v.update(kw)\n"
        "    return v\n"
        "\n"
        "\n"
        "# --------------------------------------------------------------------------- resolver\n"
        "def find_adapter():\n"
        "    \"\"\"Skill 74's live adapter, if installed.\"\"\"\n"
        "    env = os.environ.get(\"KIE_LIVE_ADAPTER_PATH\")\n"
        "    if env is not None:\n"
        "        return env if env and os.path.isfile(env) else None\n"
        "    here = os.path.dirname(os.path.abspath(__file__))\n"
        "    roots = [os.path.abspath(os.path.join(here, \"..\")), os.environ.get(\"OPENCLAW_SKILLS_DIR\") or \"\",\n"
        "             os.path.join(os.path.expanduser(\"~\"), \".openclaw\", \"skills\"), \"/data/.openclaw/skills\"]\n"
        "    cc = os.environ.get(\"CLAUDE_CONFIG_DIR\") or \"\"\n"
        "    roots += [os.path.join(os.path.expanduser(cc), \"skills\") if cc else \"\",\n"
        "              os.path.join(os.path.expanduser(\"~\"), \".claude-nine\", \"skills\"),\n"
        "              os.path.join(os.path.expanduser(\"~\"), \".claude\", \"skills\")]\n"
        "    for r in roots:\n"
        "        if not r:\n"
        "            continue\n"
        "        for name in (\"74-kie-live-adapter\", \"kie-live-adapter\"):\n"
        "            p = os.path.join(r, name, \"scripts\", \"kie_live_adapter.py\")\n"
        "            if os.path.isfile(p):\n"
        "                return p\n"
        "    return None\n"
        "\n"
        "\n"
        "def resolve_limit(model, *, adapter_path=None, fallback_max=None, timeout=90):\n"
        "    \"\"\"Resolve the EXACT model's prompt maximum through the existing adapter.\n"
        "\n"
        "    -> {\"max\", \"unit\", \"source\", \"schema_version\", \"model\", \"provider\", \"verbatim\",\n"
        "        \"ceiling_only\", \"band_override\", \"notes\", \"ok\"}\n"
        "    A fallback_max is the policy owner's recorded limit and is used only when the\n"
        "    adapter cannot answer. An unresolvable limit returns ok False with max None.\n"
        "    \"\"\"\n"
        "    out = {\"model\": model, \"max\": None, \"unit\": \"chars\", \"source\": None, \"schema_version\": None,\n"
        "           \"provider\": None, \"verbatim\": False, \"ceiling_only\": False, \"band_override\": None,\n"
        "           \"notes\": [], \"ok\": False}\n"
        "    path = adapter_path if adapter_path is not None else find_adapter()\n"
        "    if path:\n"
        "        try:\n"
        "            p = subprocess.run([sys.executable, path, \"prompt-budget\", \"--model\", model, \"--json\"],\n"
        "                               capture_output=True, text=True, timeout=timeout,\n"
        "                               env=dict(os.environ, PYTHONDONTWRITEBYTECODE=\"1\"))\n"
        "            got = json.loads(p.stdout or \"{}\")\n"
        "            d = got.get(\"data\") if isinstance(got, dict) else None\n"
        "            if isinstance(d, dict) and d.get(\"status\"):\n"
        "                out.update(max=d.get(\"max\"), source=d.get(\"limit_source\"),\n"
        "                           verbatim=bool(d.get(\"verbatim\")),\n"
        "                           ceiling_only=d.get(\"status\") == \"CEILING_ONLY\",\n"
        "                           schema_version=d.get(\"schema_version\"),\n"
        "                           provider=d.get(\"provider\") or \"kie\",\n"
        "                           band_override=d.get(\"band_override\"),\n"
        "                           notes=list(got.get(\"warnings\") or []))\n"
        "                if d.get(\"max\") is None and isinstance(fallback_max, int) and fallback_max > 0:\n"
        "                    out.update(max=fallback_max, source=\"policy-owner limit (adapter has none)\")\n"
        "                out[\"ok\"] = isinstance(out[\"max\"], int) and out[\"max\"] > 0\n"
        "                return out\n"
        "        except (OSError, ValueError, subprocess.SubprocessError) as exc:\n"
        "            out[\"notes\"].append(\"Skill 74 prompt-budget unavailable: %s\" % exc)\n"
        "    if isinstance(fallback_max, int) and not isinstance(fallback_max, bool) and fallback_max > 0:\n"
        "        out.update(max=fallback_max, source=out[\"source\"] or \"policy-owner fallback\",\n"
        "                   ok=True,\n"
        "                   notes=out[\"notes\"] + [\"Skill 74 adapter unavailable; limit taken from the policy owner\"])\n"
        "    return out\n"
        "\n"
        "\n"
        "# --------------------------------------------------------------------------- evaluate\n"
        "def evaluate(text, *, model=None, provider=None, max_chars=None, max_source=None,\n"
        "             unit=\"chars\", kind=\"descriptive\", ceiling_only=False, verbatim=False,\n"
        "             limit=None, fallback_max=None, adapter_path=None, band_override=None,\n"
        "             separate_limit=None, token_count=None, anatomy=None, review_ref=None,\n"
        "             schema_version=None):\n"
        "    \"\"\"Judge one prompt against the owner rule 12 band.\n"
        "\n"
        "    kind: \"descriptive\" (band) or \"verbatim\"/ceiling_only (ceiling only).\n"
        "    limit: a pre-resolved dict from resolve_limit(); else one is resolved.\n"
        "    separate_limit: {\"unit\": \"tokens\"|\"bytes\", \"max\": N} enforced in its own units.\n"
        "    anatomy: callable(counted_text) -> list of problems (or {\"problems\": [...]}).\n"
        "    review_ref: {\"prompt_sha256\": \"...\"} bound to the same counted string.\n"
        "    \"\"\"\n"
        "    counted = normalize_text(text)\n"
        "    if unit not in UNITS:\n"
        "        raise ValueError(\"unit must be one of %s, got %r\" % (UNITS, unit))\n"
        "    verbatim = verbatim or kind == \"verbatim\"\n"
        "    n = count_in_unit(counted, unit)\n"
        "    sha = text_sha256(counted)\n"
        "\n"
        "    resolved = None\n"
        "    if isinstance(limit, dict) and max_chars is None:\n"
        "        # A caller's pre-resolved limit (the shared enforcer caches one per model). Honoured\n"
        "        # only when no explicit maximum was passed, so it can never override the caller.\n"
        "        max_chars = limit.get(\"max\")\n"
        "        if max_source is None:\n"
        "            max_source = limit.get(\"source\")\n"
        "        if schema_version is None:\n"
        "            schema_version = limit.get(\"schema_version\")\n"
        "        if provider is None:\n"
        "            provider = limit.get(\"provider\")\n"
        "    elif limit is None and (max_chars is None or band_override is not None):\n"
        "        resolved = resolve_limit(model, adapter_path=adapter_path, fallback_max=fallback_max)\n"
        "        if max_chars is None:\n"
        "            max_chars = resolved.get(\"max\")\n"
        "        if max_source is None:\n"
        "            max_source = resolved.get(\"source\")\n"
        "        if schema_version is None:\n"
        "            schema_version = resolved.get(\"schema_version\")\n"
        "        if provider is None:\n"
        "            provider = resolved.get(\"provider\")\n"
        "        if band_override is None:\n"
        "            band_override = resolved.get(\"band_override\")\n"
        "        if resolved.get(\"verbatim\"):\n"
        "            verbatim = True\n"
        "        if resolved.get(\"ceiling_only\"):\n"
        "            ceiling_only = True\n"
        "\n"
        "    problems, warnings = [], list((resolved or {}).get(\"notes\") or [])\n"
        "    base = dict(model=model, provider=provider or \"kie\", schema_version=schema_version,\n"
        "                source=max_source, kind=kind, counted_text=counted, prompt_sha256=sha,\n"
        "                review_ref=review_ref)\n"
        "    chars = len(counted)\n"
        "\n"
        "    # -- the provider's separate documented limit, in its own units -------------\n"
        "    sep = None\n"
        "    if separate_limit is not None:\n"
        "        sep = _separate_limit(counted, separate_limit, token_count)\n"
        "        if not sep[\"ok\"]:\n"
        "            problems.append(sep[\"message\"])\n"
        "\n"
        "    # -- token/byte unit that cannot be measured ---------------------------------\n"
        "    if n is None:\n"
        "        msg = (\"the provider limit for %s is denominated in tokens and no provider-measured \"\n"
        "               \"token count was supplied; an estimate is never a verdict (refusing)\" % model)\n"
        "        problems.append(msg)\n"
        "        v = _verdict(\"UNITS_UNVERIFIABLE\", False, 0, unit, message=msg, problems=problems,\n"
        "                     warnings=warnings, separate_limit=sep, **base)\n"
        "        return _finish_anatomy(v, counted, anatomy)\n"
        "\n"
        "    # -- unknown maximum can never pass ------------------------------------------\n"
        "    if not isinstance(max_chars, int) or isinstance(max_chars, bool) or max_chars <= 0:\n"
        "        msg = (\"prompt maximum UNKNOWN for %s: no schema maxLength and no policy-owner limit; \"\n"
        "               \"an unknown maximum cannot PASS\" % (model,))\n"
        "        problems.append(msg)\n"
        "        v = _verdict(\"UNKNOWN_MAX\", False, n, unit, message=msg, problems=problems,\n"
        "                     warnings=warnings, separate_limit=sep, **base)\n"
        "        return _finish_anatomy(v, counted, anatomy)\n"
        "\n"
        "    m = int(max_chars)\n"
        "    if band_override and all(isinstance(band_override.get(k), int)\n"
        "                             for k in (\"floor\", \"target_min\", \"target_max\", \"hard_max\")):\n"
        "        band = {\"max\": int(band_override[\"hard_max\"]), \"floor\": int(band_override[\"floor\"]),\n"
        "                \"target_min\": int(band_override[\"target_min\"]),\n"
        "                \"target_max\": int(band_override[\"target_max\"]),\n"
        "                \"hard_floor\": int(band_override[\"floor\"]),\n"
        "                \"floor_pct\": None, \"ceiling_pct\": CEILING_PERCENT}\n"
        "    else:\n"
        "        band = band_numbers(m)\n"
        "    if band[\"target_max\"] > band[\"max\"]:\n"
        "        band[\"target_max\"] = band[\"max\"]\n"
        "    ratio = _ratio(n, band[\"max\"])\n"
        "\n"
        "    kw = dict(base, max=band[\"max\"],\n"
        "              floor=None if (verbatim or ceiling_only) else band[\"floor\"],\n"
        "              target_min=None if (verbatim or ceiling_only) else band[\"target_min\"],\n"
        "              target_max=band[\"target_max\"], hard_floor=band[\"hard_floor\"], ratio=ratio,\n"
        "              chars=chars, problems=problems, warnings=warnings, separate_limit=sep,\n"
        "              source=base[\"source\"] or (\"owner-band\" if band_override else None))\n"
        "\n"
        "    if n > band[\"max\"]:\n"
        "        kw[\"cut\"] = n - band[\"max\"]\n"
        "        msg = (\"prompt is %d %s (%.1f%% of max %d); ABOVE the documented maximum: CUT exactly %d%s\"\n"
        "               % (n, unit, ratio, band[\"max\"], kw[\"cut\"], \" chars\" if unit == \"chars\" else \" \" + unit))\n"
        "        if band_override and band_override.get(\"above_hard_max\"):\n"
        "            msg += \" (%s)\" % band_override[\"above_hard_max\"]\n"
        "        problems.append(msg)\n"
        "        return _finish_anatomy(_verdict(\"ABOVE_MAX\", False, n, unit, message=msg, **kw), counted, anatomy)\n"
        "\n"
        "    if not verbatim and not ceiling_only and n < band[\"floor\"]:\n"
        "        kw[\"add\"] = band[\"floor\"] - n   # characters to add to reach the 95 percent target\n"
        "        action = band_override.get(\"below_floor\") if isinstance(band_override, dict) else None\n"
        "        if action:\n"
        "            # An owner band's own recorded below-floor action is still a rejection, never a warning.\n"
        "            msg = (\"prompt is %d %s (%.1f%% of max %d), below the owner band floor %d: ADD at least %d \"\n"
        "                   \"%s of genuine specification (%s); a warning is not a pass\" % (\n"
        "                       n, unit, ratio, band[\"max\"], band[\"floor\"], kw[\"add\"], unit, action))\n"
        "            problems.append(msg)\n"
        "            return _finish_anatomy(_verdict(\"BELOW_FLOOR\", False, n, unit, message=msg, **kw),\n"
        "                                   counted, anatomy)\n"
        "        if n < band[\"hard_floor\"]:\n"
        "            # Owner rule section 12: below 80 percent is the hard reject. Name the clearance of the\n"
        "            # 80 percent floor AND the 95 percent target, so the rewrite has one destination.\n"
        "            floor_gap = band[\"hard_floor\"] - n\n"
        "            msg = (\"prompt is %d %s (%.1f%% of max %d), below the %d percent floor: ADD at least %d %s \"\n"
        "                   \"of genuine specification to reach %d, and ADD at least %d %s to reach the %d \"\n"
        "                   \"target (reject and rewrite, never pad)\" % (\n"
        "                       n, unit, ratio, band[\"max\"], HARD_FLOOR_PERCENT, floor_gap, unit,\n"
        "                       band[\"hard_floor\"], kw[\"add\"], unit, band[\"floor\"]))\n"
        "            problems.append(msg)\n"
        "            return _finish_anatomy(_verdict(\"BELOW_FLOOR\", False, n, unit, message=msg, **kw),\n"
        "                                   counted, anatomy)\n"
        "        # 80 <= n < 95: the owner rule's warn-and-expand band. It PASSES with the warning and the\n"
        "        # characters to add; only below 80 and above the documented maximum are rejections.\n"
        "        msg = (\"prompt is %d %s (%.1f%% of max %d), in the %d to %d percent band: ADD %d %s of genuine \"\n"
        "               \"specification to reach the %d target (warn and expand)\" % (\n"
        "                   n, unit, ratio, band[\"max\"], HARD_FLOOR_PERCENT, FLOOR_PERCENT, kw[\"add\"], unit,\n"
        "                   band[\"floor\"]))\n"
        "        warnings.append(msg)\n"
        "\n"
        "    if not verbatim and not ceiling_only and n > band[\"target_max\"]:\n"
        "        kw[\"cut\"] = n - band[\"target_max\"]\n"
        "        msg = (\"prompt is %d %s (%.1f%% of max %d), above the target ceiling %d: TRIM %d; the \"\n"
        "               \"target range is %d-%d\" % (n, unit, ratio, band[\"max\"], band[\"target_max\"],\n"
        "                                          kw[\"cut\"], band[\"target_min\"], band[\"target_max\"]))\n"
        "        if band_override:\n"
        "            # An owner band's own recorded action above target is TRIM, never REFUSE; it is\n"
        "            # reported as TRIM with a warning and never as at-target.\n"
        "            warnings.append(msg)\n"
        "            return _finish_anatomy(_verdict(\"TRIM\", True, n, unit, message=\"\",\n"
        "                                            **dict(kw, warnings=warnings)), counted, anatomy)\n"
        "        problems.append(msg)\n"
        "        return _finish_anatomy(_verdict(\"ABOVE_TARGET\", False, n, unit, message=msg, **kw), counted, anatomy)\n"
        "\n"
        "    if problems:\n"
        "        msg = \"; \".join(problems)\n"
        "        return _finish_anatomy(_verdict(\"SEPARATE_LIMIT_FAIL\", False, n, unit, message=msg, **kw),\n"
        "                               counted, anatomy)\n"
        "\n"
        "    status = (\"VERBATIM_EXEMPT\" if verbatim else \"CEILING_ONLY\" if ceiling_only\n"
        "              else \"BELOW_TARGET\" if n < band[\"floor\"] else \"PASS\")\n"
        "    v = _verdict(status, True, n, unit, message=\"\", **kw)\n"
        "    if review_ref is not None:\n"
        "        v = _bind_review(v, sha)\n"
        "    return _finish_anatomy(v, counted, anatomy)\n"
        "\n"
        "\n"
        "def _separate_limit(counted, spec, token_count):\n"
        "    unit = str((spec or {}).get(\"unit\") or \"\").lower()\n"
        "    mx = (spec or {}).get(\"max\")\n"
        "    if not isinstance(mx, int) or isinstance(mx, bool) or mx <= 0:\n"
        "        return {\"unit\": unit, \"max\": None, \"count\": None, \"ok\": False,\n"
        "                \"message\": \"a separate %s limit is documented but its maximum is UNKNOWN; refusing\" % (unit or \"provider\")}\n"
        "    if unit == \"bytes\":\n"
        "        n = len(counted.encode(\"utf-8\"))\n"
        "    elif unit == \"tokens\":\n"
        "        n = token_count if isinstance(token_count, int) and not isinstance(token_count, bool) else None\n"
        "        if n is None:\n"
        "            return {\"unit\": unit, \"max\": mx, \"count\": None, \"ok\": False,\n"
        "                    \"message\": (\"a separate %d-token limit applies and no provider-measured token count \"\n"
        "                                \"was supplied; refusing rather than guessing tokens\" % mx)}\n"
        "    elif unit == \"chars\":\n"
        "        n = len(counted)\n"
        "    else:\n"
        "        return {\"unit\": unit, \"max\": mx, \"count\": None, \"ok\": False,\n"
        "                \"message\": \"separate limit unit %r is not measurable; refusing\" % (unit,)}\n"
        "    ok = n <= mx\n"
        "    return {\"unit\": unit, \"max\": mx, \"count\": n, \"ok\": ok,\n"
        "            \"message\": \"\" if ok else \"prompt is %d %s, over the separate documented %d-%s limit (CUT %d)\" % (\n"
        "                n, unit, mx, unit, n - mx)}\n"
        "\n"
        "\n"
        "def _bind_review(verdict, sha):\n"
        "    ref = verdict.get(\"review_ref\")\n"
        "    bound = None\n"
        "    if isinstance(ref, dict):\n"
        "        bound = ref.get(\"prompt_sha256\")\n"
        "    elif isinstance(ref, str):\n"
        "        bound = ref\n"
        "    if bound is None:\n"
        "        return verdict\n"
        "    if bound != sha:\n"
        "        verdict[\"ok\"] = False\n"
        "        verdict[\"status\"] = \"REVIEW_STALE\"\n"
        "        verdict[\"problems\"] = verdict[\"problems\"] + [\n"
        "            \"the review was performed on prompt sha256 %s but the request carries %s; re-review the \"\n"
        "            \"frozen prompt before sending\" % (bound, sha)]\n"
        "        verdict[\"message\"] = \"; \".join(verdict[\"problems\"])\n"
        "    return verdict\n"
        "\n"
        "\n"
        "def _finish_anatomy(verdict, counted, anatomy):\n"
        "    \"\"\"Run the anatomy/quality rules against the SAME counted string, then bind.\"\"\"\n"
        "    if anatomy is None:\n"
        "        return verdict\n"
        "    try:\n"
        "        got = anatomy(counted)\n"
        "    except Exception as exc:  # an anatomy rule that cannot run is a failure, never a pass\n"
        "        got = [\"anatomy check raised %s\" % exc]\n"
        "    if isinstance(got, dict):\n"
        "        got = got.get(\"problems\") or []\n"
        "    anatomy_problems = [str(x) for x in (got or [])]\n"
        "    verdict[\"anatomy\"] = {\"ok\": not anatomy_problems, \"problems\": anatomy_problems}\n"
        "    if anatomy_problems:\n"
        "        verdict[\"band_status\"] = verdict[\"status\"]   # the length band's own verdict\n"
        "        verdict[\"ok\"] = False\n"
        "        if verdict[\"status\"] == \"PASS\":\n"
        "            verdict[\"status\"] = \"ANATOMY_FAIL\"\n"
        "        verdict[\"problems\"] = verdict[\"problems\"] + anatomy_problems\n"
        "        verdict[\"message\"] = \"; \".join(verdict[\"problems\"])\n"
        "    return verdict\n"
        "\n"
        "\n"
        "def require(text, **kw):\n"
        "    \"\"\"evaluate() that raises PromptPolicyError unless the verdict passes.\"\"\"\n"
        "    v = evaluate(text, **kw)\n"
        "    if not v[\"ok\"]:\n"
        "        raise PromptPolicyError(v)\n"
        "    return v\n"
        "\n"
        "\n"
        "def problems(text, **kw):\n"
        "    \"\"\"Gate form: [] when the prompt passes, else one message naming the exact fix.\"\"\"\n"
        "    v = evaluate(text, **kw)\n"
        "    return [] if v[\"ok\"] else [v[\"message\"] or v[\"status\"]]\n"
        "\n"
        "\n"
        "def rewrite_to_band(text, rewriter, *, tries=3, **kw):\n"
        "    \"\"\"Check; call rewriter(text, verdict) for a new text and check again, up to `tries`.\"\"\"\n"
        "    v = evaluate(text, **kw)\n"
        "    for _ in range(int(tries)):\n"
        "        if v[\"ok\"]:\n"
        "            return v[\"counted_text\"], v\n"
        "        text = rewriter(v[\"counted_text\"], v)\n"
        "        v = evaluate(text, **kw)\n"
        "    if v[\"ok\"]:\n"
        "        return v[\"counted_text\"], v\n"
        "    raise PromptPolicyError(dict(v, message=\"%d rewrites did not fix the prompt; escalate. Last: %s\"\n"
        "                                         % (tries, v[\"message\"])))\n"
        "\n"
        "\n"
        "# --------------------------------------------------------------------------- freeze/bind\n"
        "def freeze(text, *, model=None, provider=None, max_chars=None, max_source=None, unit=\"chars\",\n"
        "           kind=\"descriptive\", limit=None, fallback_max=None, adapter_path=None,\n"
        "           band_override=None, separate_limit=None, token_count=None, anatomy=None,\n"
        "           review_ref=None, schema_version=None, authored_text=None, job_id=None):\n"
        "    \"\"\"Freeze the FINAL prompt and payload identity. Returns the receipt.\n"
        "\n"
        "    The receipt's \"prompt\" key is the exact string that must be submitted; its\n"
        "    \"final_prompt_sha256\" is the hash of that same string. A review reference is bound\n"
        "    to it. `authored_text` is optional provenance only and never overrides the final.\n"
        "    \"\"\"\n"
        "    v = evaluate(text, model=model, provider=provider, max_chars=max_chars,\n"
        "                 max_source=max_source, unit=unit, kind=kind, limit=limit,\n"
        "                 fallback_max=fallback_max, adapter_path=adapter_path,\n"
        "                 band_override=band_override, separate_limit=separate_limit,\n"
        "                 token_count=token_count, anatomy=anatomy, review_ref=review_ref,\n"
        "                 schema_version=schema_version)\n"
        "    receipt = {\n"
        "        \"policy_version\": POLICY_VERSION,\n"
        "        \"model\": model,\n"
        "        \"provider\": provider or \"kie\",\n"
        "        \"schema_version\": schema_version,\n"
        "        \"unit\": unit,\n"
        "        \"kind\": kind,\n"
        "        \"prompt\": v[\"counted_text\"],\n"
        "        \"authored_prompt_sha256\": text_sha256(authored_text) if authored_text is not None else None,\n"
        "        \"final_prompt_sha256\": v[\"prompt_sha256\"],\n"
        "        \"count\": v[\"count\"],\n"
        "        \"min\": v[\"floor\"],\n"
        "        \"max\": v[\"max\"],\n"
        "        \"target_min\": v[\"target_min\"],\n"
        "        \"target_max\": v[\"target_max\"],\n"
        "        \"ratio\": v[\"ratio\"],\n"
        "        \"limit_source\": v[\"source\"],\n"
        "        \"anatomy\": v[\"anatomy\"],\n"
        "        \"review_ref\": review_ref,\n"
        "        \"job_id\": job_id,\n"
        "        \"verdict\": {k: v[k] for k in (\"ok\", \"status\", \"band_status\", \"message\", \"problems\",\n"
        "                                      \"warnings\", \"separate_limit\")},\n"
        "    }\n"
        "    receipt[\"payload_fingerprint_inputs\"] = {\n"
        "        \"model\": model, \"final_prompt_sha256\": v[\"prompt_sha256\"], \"unit\": unit}\n"
        "    return receipt\n"
        "\n"
        "\n"
        "def assert_payload(payload, *, frozen=None, input_key=\"input\", prompt_key=\"prompt\",\n"
        "                   model=None, max_chars=None, max_source=None, unit=\"chars\", kind=\"descriptive\",\n"
        "                   anatomy=None, review_ref=None, adapter_path=None, fallback_max=None,\n"
        "                   band_override=None, schema_version=None):\n"
        "    \"\"\"Gate the payload that will ACTUALLY be sent. Never trust a self-reported count.\n"
        "\n"
        "    -> {\"ok\", \"status\", \"prompt\", \"prompt_sha256\", \"payload_sha256\", \"verdict\", \"problems\"}\n"
        "    A payload prompt that differs from the frozen prompt is PROMPT_OVERRIDE_REJECTED.\n"
        "    \"\"\"\n"
        "    actual = _payload_prompt(payload, input_key, prompt_key)\n"
        "    if actual is None:\n"
        "        return {\"ok\": False, \"status\": \"NO_PROMPT_IN_PAYLOAD\",\n"
        "                \"prompt\": None, \"prompt_sha256\": None,\n"
        "                \"payload_sha256\": payload_sha256(payload),\n"
        "                \"problems\": [\"the frozen payload carries no %s.%s prompt\" % (input_key, prompt_key)],\n"
        "                \"verdict\": None}\n"
        "    counted = normalize_text(actual)\n"
        "    sha = text_sha256(counted)\n"
        "    probs = []\n"
        "    if frozen is not None:\n"
        "        want = frozen.get(\"final_prompt_sha256\")\n"
        "        if want and want != sha:\n"
        "            probs.append(\"payload prompt sha256 %s is not the frozen prompt %s; the request changed \"\n"
        "                         \"after measurement and is refused\" % (sha, want))\n"
        "    verdict = evaluate(counted, model=model or (frozen or {}).get(\"model\"),\n"
        "                       max_chars=max_chars if max_chars is not None else (frozen or {}).get(\"max\"),\n"
        "                       max_source=max_source or (frozen or {}).get(\"limit_source\"),\n"
        "                       unit=unit, kind=kind, anatomy=anatomy,\n"
        "                       review_ref=review_ref if review_ref is not None else (frozen or {}).get(\"review_ref\"),\n"
        "                       adapter_path=adapter_path, fallback_max=fallback_max,\n"
        "                       band_override=band_override, schema_version=schema_version)\n"
        "    ok = not probs and verdict[\"ok\"]\n"
        "    status = verdict[\"status\"] if not probs else \"PROMPT_OVERRIDE_REJECTED\"\n"
        "    return {\"ok\": ok, \"status\": status, \"prompt\": counted, \"prompt_sha256\": sha,\n"
        "            \"payload_sha256\": payload_sha256(payload), \"verdict\": verdict,\n"
        "            \"problems\": probs + list(verdict.get(\"problems\") or [])}\n"
        "\n"
        "\n"
        "def _payload_prompt(payload, input_key, prompt_key):\n"
        "    if isinstance(payload, dict):\n"
        "        inner = payload.get(input_key)\n"
        "        if isinstance(inner, dict) and prompt_key in inner:\n"
        "            return inner[prompt_key]\n"
        "        if prompt_key in payload:\n"
        "            return payload[prompt_key]\n"
        "    return None\n"
        "\n"
        "\n"
        "def apply_input_extra(params, extra, *, prompt_key=\"prompt\", model=None, max_chars=None,\n"
        "                      max_source=None, unit=\"chars\", kind=\"descriptive\", revalidate=False,\n"
        "                      adapter_path=None, fallback_max=None, band_override=None,\n"
        "                      schema_version=None):\n"
        "    \"\"\"Resolve a late `input_extra` block against the measured prompt.\n"
        "\n"
        "    A differing prompt is REJECTED by default (status PROMPT_OVERRIDE_REJECTED). With\n"
        "    revalidate=True it is fully re-measured and only accepted when it passes the band;\n"
        "    the returned params then carry the counted string and the new verdict.\n"
        "    \"\"\"\n"
        "    merged = dict(params or {})\n"
        "    if not isinstance(extra, dict) or not extra:\n"
        "        return {\"ok\": True, \"status\": \"NO_OVERRIDE\", \"params\": merged, \"verdict\": None,\n"
        "                \"revalidated\": False, \"problems\": []}\n"
        "    if prompt_key not in extra:\n"
        "        merged.update(extra)\n"
        "        return {\"ok\": True, \"status\": \"NO_PROMPT_OVERRIDE\", \"params\": merged, \"verdict\": None,\n"
        "                \"revalidated\": False, \"problems\": []}\n"
        "    proposed = extra[prompt_key]\n"
        "    base = merged.get(prompt_key)\n"
        "    if base is not None and normalize_text(proposed) == normalize_text(base):\n"
        "        rest = {k: v for k, v in extra.items() if k != prompt_key}\n"
        "        merged.update(rest)\n"
        "        return {\"ok\": True, \"status\": \"OVERRIDE_NOOP\", \"params\": merged, \"verdict\": None,\n"
        "                \"revalidated\": False, \"problems\": []}\n"
        "    if not revalidate:\n"
        "        msg = (\"input_extra replaces the prompt after composition and measurement; the request that \"\n"
        "               \"would be sent is not the request that was reviewed or counted. Rejected.\")\n"
        "        return {\"ok\": False, \"status\": \"PROMPT_OVERRIDE_REJECTED\", \"params\": params,\n"
        "                \"verdict\": None, \"revalidated\": False, \"problems\": [msg]}\n"
        "    verdict = evaluate(proposed, model=model, max_chars=max_chars, max_source=max_source,\n"
        "                       unit=unit, kind=kind, adapter_path=adapter_path,\n"
        "                       fallback_max=fallback_max, band_override=band_override,\n"
        "                       schema_version=schema_version)\n"
        "    if not verdict[\"ok\"]:\n"
        "        return {\"ok\": False, \"status\": \"PROMPT_OVERRIDE_REJECTED\", \"params\": params,\n"
        "                \"verdict\": verdict, \"revalidated\": True,\n"
        "                \"problems\": [\"the overriding prompt does not pass the band: \" + verdict[\"message\"]]}\n"
        "    merged[prompt_key] = verdict[\"counted_text\"]\n"
        "    rest = {k: v for k, v in extra.items() if k != prompt_key}\n"
        "    merged.update(rest)\n"
        "    return {\"ok\": True, \"status\": \"OVERRIDE_REVALIDATED\", \"params\": merged, \"verdict\": verdict,\n"
        "            \"revalidated\": True, \"problems\": []}\n"
        "\n"
        "\n"
        "# --------------------------------------------------------------------------- copy profiles\n"
        "_SCRIPT_BLOCK = re.compile(r\"<script\\b.*?</script>\", re.I | re.S)\n"
        "_STYLE_BLOCK = re.compile(r\"<style\\b.*?</style>\", re.I | re.S)\n"
        "_COMMENT_BLOCK = re.compile(r\"<!--.*?-->\", re.S)\n"
        "_TAG = re.compile(r\"<[^>]+>\")\n"
        "\n"
        "\n"
        "def visible_text(text):\n"
        "    \"\"\"Normalized visible copy: scripts, styles, comments and tags removed.\"\"\"\n"
        "    s = _COMMENT_BLOCK.sub(\" \", str(text))\n"
        "    s = _SCRIPT_BLOCK.sub(\" \", s)\n"
        "    s = _STYLE_BLOCK.sub(\" \", s)\n"
        "    s = _TAG.sub(\" \", s)\n"
        "    return normalize_text(s)\n"
        "\n"
        "\n"
        "def _copy_limits(profile):\n"
        "    if isinstance(profile, dict):\n"
        "        if isinstance(profile.get(\"limits\"), list):\n"
        "            return profile[\"limits\"]\n"
        "        if any(k in profile for k in (\"min\", \"max\", \"word_min\", \"word_max\", \"char_min\", \"char_max\")):\n"
        "            return [profile]\n"
        "    if isinstance(profile, list):\n"
        "        return profile\n"
        "    return []\n"
        "\n"
        "\n"
        "def evaluate_copy(text, profile, *, profile_name=None):\n"
        "    \"\"\"Enforce ONE copy profile's own limits on normalized visible text.\n"
        "\n"
        "    Copy bands are character/word bands only. They are never compared with, or derived\n"
        "    from, an image model's prompt maximum. -> {\"ok\", \"status\", \"count\", \"unit\", ...}\n"
        "    \"\"\"\n"
        "    visible = visible_text(text)\n"
        "    limits = _copy_limits(profile)\n"
        "    if not limits:\n"
        "        return {\"ok\": False, \"status\": \"COPY_PROFILE_UNKNOWN\", \"kind\": \"copy\",\n"
        "                \"profile\": profile_name, \"count\": len(visible), \"unit\": \"chars\",\n"
        "                \"prompt_sha256\": text_sha256(visible), \"failures\": [],\n"
        "                \"message\": \"copy profile %r carries no min/max limits; refusing to pass it\" % (profile_name,)}\n"
        "    failures, seen = [], []\n"
        "    for spec in limits:\n"
        "        if not isinstance(spec, dict):\n"
        "            continue\n"
        "        unit = \"words\" if str(spec.get(\"unit\", \"chars\")).lower().startswith(\"word\") else \"chars\"\n"
        "        lo = spec.get(\"min\", spec.get(\"char_min\" if unit == \"chars\" else \"word_min\"))\n"
        "        hi = spec.get(\"max\", spec.get(\"char_max\" if unit == \"chars\" else \"word_max\"))\n"
        "        n = len(visible.split()) if unit == \"words\" else len(visible)\n"
        "        seen.append({\"unit\": unit, \"count\": n, \"min\": lo, \"max\": hi})\n"
        "        if isinstance(lo, int) and n < lo:\n"
        "            failures.append(\"visible copy is %d %s, under the profile minimum %d\" % (n, unit, lo))\n"
        "        if isinstance(hi, int) and n > hi:\n"
        "            failures.append(\"visible copy is %d %s, over the profile maximum %d\" % (n, unit, hi))\n"
        "    status = \"PASS\" if not failures else (\"ABOVE_COPY_MAX\" if any(\"over\" in f for f in failures)\n"
        "                                          else \"BELOW_COPY_MIN\")\n"
        "    return {\"ok\": not failures, \"status\": status, \"kind\": \"copy\", \"profile\": profile_name,\n"
        "            \"count\": seen[0][\"count\"] if seen else len(visible),\n"
        "            \"unit\": seen[0][\"unit\"] if seen else \"chars\", \"limits\": seen,\n"
        "            \"prompt_sha256\": text_sha256(visible),\n"
        "            \"failures\": failures, \"message\": \"; \".join(failures)}\n"
        "\n"
        "\n"
        "def cta_requirement(section_spec, profile):\n"
        "    \"\"\"Explicit CTA precedence for one section.\n"
        "\n"
        "    1. The section contract's own prohibition ALWAYS wins (a prover is never deleted).\n"
        "    2. A profile-wide `cta_every_section` then requires a CTA where the section is silent.\n"
        "    3. Otherwise the section contract's require/forbid flags govern.\n"
        "    \"\"\"\n"
        "    spec = section_spec or {}\n"
        "    prof = profile or {}\n"
        "    if spec.get(\"forbid_cta\") or spec.get(\"forbid_cta_button\"):\n"
        "        return {\"cta\": \"forbidden\", \"cta_button\": \"forbidden\",\n"
        "                \"source\": \"section-contract:forbid\", \"precedence\": \"section-over-profile\"}\n"
        "    if prof.get(\"cta_every_section\") is True:\n"
        "        return {\"cta\": \"required\", \"cta_button\": \"optional\",\n"
        "                \"source\": \"profile:cta_every_section\", \"precedence\": \"profile-where-silent\"}\n"
        "    return {\"cta\": \"required\" if spec.get(\"requires_cta\") else \"optional\",\n"
        "            \"cta_button\": \"required\" if spec.get(\"requires_cta_button\") else \"optional\",\n"
        "            \"source\": \"section-contract\", \"precedence\": \"default\"}\n"
        "\n"
        "\n"
        "# --------------------------------------------------------------------------- templates\n"
        "_SURFACE_LABELS = {\n"
        "    \"production\": {\"section_labels\": False, \"part_labels\": False, \"cta_markers\": False,\n"
        "                   \"prompt_markers\": False},\n"
        "    \"review\": {\"section_labels\": True, \"part_labels\": True, \"cta_markers\": True,\n"
        "               \"prompt_markers\": True},\n"
        "    \"internal\": {\"section_labels\": True, \"part_labels\": True, \"cta_markers\": True,\n"
        "                 \"prompt_markers\": True},\n"
        "}\n"
        "\n"
        "_ROLE_TEMPLATES = {\n"
        "    \"image_prompt\": {\n"
        "        \"author\": (\"role=image_prompt phase=author: author the ten-element image prompt to the \"\n"
        "                   \"strict band; no section labels, no production markers\"),\n"
        "        \"review\": (\"role=image_prompt phase=review: the review artifact MAY carry section labels and \"\n"
        "                   \"the frozen prompt hash; production surfaces may not\"),\n"
        "        \"submit\": (\"role=image_prompt phase=submit: submit the frozen counted string only; a late \"\n"
        "                   \"override is rejected unless fully revalidated\"),\n"
        "    },\n"
        "    \"copy\": {\n"
        "        \"author\": \"role=copy phase=author: enforce the copy profile's own character/word limits on visible text\",\n"
        "        \"review\": \"role=copy phase=review: labels allowed; cite the profile name and its limits\",\n"
        "        \"submit\": \"role=copy phase=submit: image prompt bands never apply to copy\",\n"
        "    },\n"
        "    \"review\": {\n"
        "        \"author\": \"role=review phase=author: bind every finding to the frozen prompt/payload hash\",\n"
        "        \"review\": \"role=review phase=review: labels allowed in the artifact\",\n"
        "        \"submit\": \"role=review phase=submit: an earlier authored prompt never authorizes a different request\",\n"
        "    },\n"
        "}\n"
        "\n"
        "\n"
        "def label_policy(surface=\"production\"):\n"
        "    \"\"\"Resolve the label conflict: review artifacts carry labels, production surfaces do not.\"\"\"\n"
        "    key = str(surface or \"production\").lower()\n"
        "    if key not in _SURFACE_LABELS:\n"
        "        raise ValueError(\"surface must be production, review or internal; got %r\" % (surface,))\n"
        "    return dict(_SURFACE_LABELS[key], surface=key)\n"
        "\n"
        "\n"
        "def template(role, phase=\"author\"):\n"
        "    \"\"\"Role- and phase-specific authoring template text.\"\"\"\n"
        "    if role not in _ROLE_TEMPLATES:\n"
        "        raise ValueError(\"role must be one of %s; got %r\" % (sorted(_ROLE_TEMPLATES), role))\n"
        "    phases = _ROLE_TEMPLATES[role]\n"
        "    if phase not in phases:\n"
        "        raise ValueError(\"phase must be one of %s; got %r\" % (sorted(phases), phase))\n"
        "    return phases[phase]\n"
        "\n"
        "\n"
        "# --------------------------------------------------------------------------- self-check\n"
        "def _self_check():\n"
        "    \"\"\"Runnable assert-based check of the four band cases and the counting rule.\"\"\"\n"
        "    m = 20000\n"
        "    b = band_numbers(m)\n"
        "    assert b[\"floor\"] == 19000, b\n"
        "    assert b[\"hard_floor\"] == 16000, b\n"
        "    cases = [\n"
        "        (\"94%\", \"x\" * 18800, True, \"BELOW_TARGET\"),\n"
        "        (\"80%\", \"x\" * 16000, True, \"BELOW_TARGET\"),\n"
        "        (\"96%\", \"x\" * 19200, True, \"PASS\"),\n"
        "        (\"100%\", \"x\" * 20000, True, \"PASS\"),\n"
        "        (\"101%\", \"x\" * 20001, False, \"ABOVE_MAX\"),\n"
        "        (\"79%\", \"x\" * 15800, False, \"BELOW_FLOOR\"),\n"
        "    ]\n"
        "    for name, text, ok, status in cases:\n"
        "        v = evaluate(text, model=\"self-check\", max_chars=m, max_source=\"self-check\")\n"
        "        assert v[\"ok\"] is ok and v[\"status\"] == status, (name, v)\n"
        "    warn = evaluate(\"x\" * 18800, model=\"self-check\", max_chars=m, max_source=\"self-check\")\n"
        "    assert warn[\"ok\"] and warn[\"add\"] == 200 and \"ADD 200 chars\" in warn[\"warnings\"][0], warn\n"
        "    assert evaluate(\"x\" * 19000, model=\"x\", max_chars=None, max_source=None,\n"
        "                    adapter_path=\"\")[\"status\"] == \"UNKNOWN_MAX\"\n"
        "    counted = normalize_text(\"\ufeff  caf\u00e9\\n interior  \")\n"
        "    assert counted == \"caf\u00e9\\n interior\", repr(counted)\n"
        "    assert count_text(\"```json\\nabc\\n```\") == 3\n"
        "    # metadata INSIDE a fence is still metadata: one pass in the wrong order counted it\n"
        "    assert normalize_text(\"```markdown\\n---\\ntitle: x\\n---\\nbody\\n```\") == \"body\"\n"
        "    assert normalize_text(\"---\\ntitle: x\\n---\\n```\\nabc\\n```\") == \"abc\"\n"
        "    # a caller's pre-resolved limit is honoured, not ignored\n"
        "    assert evaluate(\"x\" * 19200, model=\"x\",\n"
        "                    limit={\"max\": m, \"source\": \"adapter\"})[\"status\"] == \"PASS\"\n"
        "    override = apply_input_extra({\"prompt\": \"x\" * 19200}, {\"prompt\": \"y\" * 19200},\n"
        "                                 model=\"self-check\", max_chars=m)\n"
        "    assert override[\"ok\"] is False and override[\"status\"] == \"PROMPT_OVERRIDE_REJECTED\", override\n"
        "    print(\"prompt_policy self-check: PASS (80-94% warns and expands, 96% passes, over-max fails, \"\n"
        "          \"unknown refuses, override rejected)\")\n"
        "    return 0\n"
        "\n"
        "\n"
        "if __name__ == \"__main__\":\n"
        "    sys.exit(_self_check())\n"
    ),
    "shared-utils/kie_counter.py": (
        "#!/usr/bin/env python3\n"
        "\"\"\"The one KIE pace counter for the whole account. stdlib only.\n"
        "\n"
        "KIE limits NEW jobs per account, so every program on this computer that starts a KIE\n"
        "job calls kie_acquire() first. No skill keeps its own count.\n"
        "\n"
        "* The pace is one number in one file: references/speed-limits.json of Skill 75.\n"
        "* The count is one file per KIE key (a hash of the key; the key itself is never written):\n"
        "  ~/.cache/drama-song-ad-factory/kie-rate/<key tag>/stamps.json\n"
        "  DSAF_GOVERNOR_DIR moves the folder for tests.\n"
        "* Fair turns: each waiting program writes one ticket (time asked, program id) into that\n"
        "  file, and a slot goes to the oldest ticket.\n"
        "* No pace file, no slot: the caller gets a refusal, never an unpaced send.\n"
        "\n"
        "stamps.json is a list. A number is one send. {\"program\", \"asked\", \"seen\"} is a ticket.\n"
        "{\"program\", \"slot\"} is a slot a program took for the KIE program it is starting.\n"
        "\n"
        "shortcut: it counts one computer. A second computer on the same key cannot see this file;\n"
        "its extra sends come back as 429 and must be waited out and sent again.\n"
        "\"\"\"\n"
        "from __future__ import annotations\n"
        "\n"
        "import contextlib\n"
        "import hashlib\n"
        "import json\n"
        "import os\n"
        "import threading\n"
        "import time\n"
        "import uuid\n"
        "from pathlib import Path\n"
        "\n"
        "try:\n"
        "    import fcntl\n"
        "except ImportError:      # Windows\n"
        "    fcntl = None\n"
        "    import msvcrt\n"
        "\n"
        "DIR_ENV = \"DSAF_GOVERNOR_DIR\"\n"
        "TICKET_DEAD_S = 60.0   # a ticket nobody has refreshed for this long belongs to a program that died\n"
        "LEAVE_S = 0.40         # a job leaves a moment after its slot is taken; the extra allowance covers that send delay, so two jobs stay a full window apart at the receiver too\n"
        "LINE_UP_S = 0.01       # lets a program blocked at the lock write its ticket before the slot is given\n"
        "\n"
        "\n"
        "class KieCounterError(RuntimeError):\n"
        "    \"\"\"No slot was given, so no KIE job may be sent.\"\"\"\n"
        "\n"
        "\n"
        "_TURN = threading.Lock()\n"
        "_LINE_UP = threading.Event()   # the first-pass pause is real synchronisation, never simulated time\n"
        "\n"
        "\n"
        "def pace():\n"
        "    \"\"\"(new jobs, seconds), read from the one pace file.\"\"\"\n"
        "    skills = os.environ.get(\"OPENCLAW_SKILLS_DIR\")\n"
        "    roots = [Path(__file__).resolve().parent.parent] + ([Path(skills)] if skills else []) + [\n"
        "        Path.home() / \".openclaw\" / \"skills\", Path(\"/data/.openclaw/skills\")]\n"
        "    for root in roots:\n"
        "        for skill in (\"75-drama-song-ad-factory\", \"drama-song-ad-factory\"):\n"
        "            f = root / skill / \"references\" / \"speed-limits.json\"\n"
        "            if not f.is_file():\n"
        "                continue\n"
        "            try:\n"
        "                p = json.loads(f.read_text(encoding=\"utf-8\"))[\"pacing\"]\n"
        "                jobs, seconds = int(p[\"requests_per_window\"]), float(p[\"window_seconds\"])\n"
        "            except (OSError, ValueError, KeyError, TypeError) as e:\n"
        "                raise KieCounterError(\"the KIE pace file %s cannot be read (%s). No KIE job was sent.\"\n"
        "                                      % (f, e)) from e\n"
        "            if not (jobs >= 1 and seconds > 0):\n"
        "                raise KieCounterError(\"the KIE pace file %s holds no usable pace. No KIE job was sent.\" % f)\n"
        "            return jobs, seconds\n"
        "    raise KieCounterError(\"the KIE pace file references/speed-limits.json (Skill 75) was not found. No KIE \"\n"
        "                          \"job was sent. Install or update the onboarding skills, then send it again.\")\n"
        "\n"
        "\n"
        "def key_tag(env=None, key=None):\n"
        "    \"\"\"Counter folder name for one KIE key (hash only; the key itself is never written).\n"
        "\n"
        "    env may be a mapping holding KIE_API_KEY, or the key text itself; key= names the key directly.\"\"\"\n"
        "    if key is not None:\n"
        "        k = key\n"
        "    elif isinstance(env, str):\n"
        "        k = env\n"
        "    elif env is None:\n"
        "        k = os.environ.get(\"KIE_API_KEY\", \"\")\n"
        "    else:\n"
        "        k = env.get(\"KIE_API_KEY\", \"\")\n"
        "    k = str(k or \"\").strip().strip(\"'\\\"\")\n"
        "    return hashlib.sha256(k.encode()).hexdigest()[:12] if k else \"nokey\"\n"
        "\n"
        "\n"
        "def counter_file(env=None, key=None):\n"
        "    if key is not None:\n"
        "        e = dict(os.environ if env is None else env)\n"
        "        e[\"KIE_API_KEY\"] = key\n"
        "    elif isinstance(env, str):\n"
        "        e = {\"KIE_API_KEY\": env}\n"
        "    else:\n"
        "        e = os.environ if env is None else env\n"
        "    base = e.get(DIR_ENV) or os.path.join(e.get(\"HOME\") or os.path.expanduser(\"~\"),\n"
        "                                          \".cache\", \"drama-song-ad-factory\")\n"
        "    return Path(base) / \"kie-rate\" / key_tag(e) / \"stamps.json\"\n"
        "\n"
        "\n"
        "def _lock(fd):\n"
        "    \"\"\"Wait until this program alone holds the lock file.\"\"\"\n"
        "    if fcntl:\n"
        "        fcntl.flock(fd, fcntl.LOCK_EX)\n"
        "        return\n"
        "    while True:      # not LK_LOCK: it tries once a second and gives up after ten\n"
        "        try:\n"
        "            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)\n"
        "            return\n"
        "        except PermissionError:      # another program holds it\n"
        "            time.sleep(LINE_UP_S / 10)\n"
        "\n"
        "\n"
        "def _unlock(fd):\n"
        "    if fcntl:\n"
        "        fcntl.flock(fd, fcntl.LOCK_UN)\n"
        "    else:\n"
        "        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)\n"
        "\n"
        "\n"
        "@contextlib.contextmanager\n"
        "def _locked(path):\n"
        "    \"\"\"The rows of the counter file, under the lock every program shares; written back whole.\"\"\"\n"
        "    path.parent.mkdir(parents=True, exist_ok=True)\n"
        "    fd = os.open(str(path.with_name(\"bucket.lock\")), os.O_RDWR | os.O_CREAT, 0o600)\n"
        "    try:\n"
        "        _lock(fd)\n"
        "        try:\n"
        "            try:\n"
        "                rows = json.loads(path.read_text(encoding=\"utf-8\"))\n"
        "            except (OSError, ValueError):\n"
        "                rows = []\n"
        "            rows = rows if isinstance(rows, list) else []\n"
        "            yield rows\n"
        "            new = path.with_name(\"stamps.json.new\")\n"
        "            new.write_text(json.dumps(rows), encoding=\"utf-8\")\n"
        "            os.replace(new, path)          # a program killed here never leaves half a file\n"
        "        finally:\n"
        "            _unlock(fd)\n"
        "    finally:\n"
        "        os.close(fd)\n"
        "\n"
        "\n"
        "def kie_acquire(env=None, sleep=None, clock=None, *, key=None, line=None,\n"
        "                rank=0, front=False, timeout_s=None, max_req=None, window_s=None):\n"
        "    \"\"\"Wait for this program's turn, take the slot for ONE new KIE job, return the slot's time.\n"
        "\n"
        "    env: the environment that holds the KIE key and HOME, when it is not this process's own.\n"
        "    key: the KIE key the job will use, when the caller holds it outside the environment.\n"
        "    line, rank, front: callers that queue inside one program (the presentation governor's\n"
        "    five kinds) pass a shared line name; their tickets then order by front first, then\n"
        "    rank, then time asked, and threads of one line do not serialise behind _TURN.\n"
        "    timeout_s: raise TimeoutError once the wait passes it, leaving no ticket behind.\n"
        "    max_req, window_s: explicit pace overrides; the pace file is the default.\"\"\"\n"
        "    sleep = time.sleep if sleep is None else sleep    # resolved at call time, so a patched clock still drives waits\n"
        "    clock = time.time if clock is None else clock\n"
        "    jobs, seconds = pace()\n"
        "    if max_req is not None:\n"
        "        jobs = int(max_req)\n"
        "    if window_s is not None:\n"
        "        seconds = float(window_s)\n"
        "    keep = seconds + LEAVE_S\n"
        "    path = counter_file(env, key=key)\n"
        "    deadline = None if timeout_s is None else clock() + timeout_s\n"
        "    lined = line is not None\n"
        "    me = (\"%s:%s\" % (line, uuid.uuid4().hex)) if lined else os.getpid()\n"
        "\n"
        "    def _order(r):\n"
        "        return (0 if r.get(\"front\") else 1, r.get(\"rank\") or 0, r[\"asked\"], str(r[\"program\"]))\n"
        "\n"
        "    _turn = contextlib.nullcontext() if lined else _TURN\n"
        "    with _turn:                  # one ticket per program: its next job lines up behind the other programs\n"
        "        asked = None\n"
        "        while True:\n"
        "            timed_out = False\n"
        "            with _locked(path) as rows:\n"
        "                now = clock()\n"
        "                sent = sorted(r for r in rows if isinstance(r, (int, float)) and abs(now - r) < keep)\n"
        "                handed = [r for r in rows if isinstance(r, dict) and r.get(\"slot\") in sent]\n"
        "                tickets = [r for r in rows if isinstance(r, dict) and \"asked\" in r and r[\"program\"] != me\n"
        "                           and abs(now - r[\"seen\"]) <= TICKET_DEAD_S]\n"
        "                mine = next((r for r in handed if r[\"program\"] == os.getppid()), None)\n"
        "                lined_up = asked is not None\n"
        "                asked = asked if lined_up else now\n"
        "                my_ticket = {\"program\": me, \"asked\": asked, \"seen\": now}\n"
        "                if lined:\n"
        "                    my_ticket.update({\"line\": line, \"rank\": rank, \"front\": bool(front)})\n"
        "                elif front:\n"
        "                    my_ticket[\"front\"] = True\n"
        "                ahead = sum(_order(r) < _order(my_ticket) for r in tickets)\n"
        "                if mine:                   # the program that started this one already took the slot:\n"
        "                    handed.remove(mine)    # same slot, moved to the moment the job really leaves\n"
        "                    sent.remove(mine[\"slot\"])\n"
        "                fits = mine or (lined_up and not ahead and len(sent) < jobs)\n"
        "                if front and not mine:\n"
        "                    # a job KIE just turned away goes again only once the window it filled has\n"
        "                    # rolled: one front start per window, at its roll (the department governor's rule)\n"
        "                    fits = fits and not any(now - t < seconds for t in sent)\n"
        "                if deadline is not None and lined_up and now >= deadline and not fits:\n"
        "                    rows[:] = sent + handed + tickets\n"
        "                    timed_out = True\n"
        "                elif fits:\n"
        "                    rows[:] = sent + [now] + handed + tickets\n"
        "                    return now\n"
        "                else:\n"
        "                    rows[:] = sent + handed + tickets + [my_ticket]\n"
        "                    over = len(sent) - jobs + ahead    # how many sends must age out before the one that frees my slot\n"
        "                    wait = sent[min(over, len(sent) - 1)] + keep - now if sent and over >= 0 else 0.0\n"
        "            if timed_out:\n"
        "                raise TimeoutError(\"no KIE turn came up in %s seconds\" % timeout_s)\n"
        "            if lined_up:\n"
        "                sleep(max(0.05, wait))\n"
        "            else:\n"
        "                _LINE_UP.wait(LINE_UP_S)   # real time on purpose: other programs need it to reach the lock\n"
        "\n"
        "\n"
        "@contextlib.contextmanager\n"
        "def handed_over(slot, env=None):\n"
        "    \"\"\"While open, one KIE program this process starts may use `slot` instead of taking a second one.\n"
        "    Without it a job sent through Skill 74's command counts twice and the account runs at half pace.\n"
        "    Open it only around starting such a program, never around a job this process sends itself.\"\"\"\n"
        "    path, note = counter_file(env), {\"program\": os.getpid(), \"slot\": slot}\n"
        "    with _locked(path) as rows:\n"
        "        rows.append(note)\n"
        "    try:\n"
        "        yield\n"
        "    finally:\n"
        "        with contextlib.suppress(OSError):     # the job is already out; an unused note ages out with its slot\n"
        "            with _locked(path) as rows:\n"
        "                if note in rows:\n"
        "                    rows.remove(note)\n"
        "\n"
        "\n"
        "def kie_room(key=None, clock=None, env=None):\n"
        "    \"\"\"How many starts the counter would allow for this key right now.\"\"\"\n"
        "    if isinstance(key, dict) and env is None:\n"
        "        env, key = key, None\n"
        "    jobs, seconds = pace()\n"
        "    now = (clock or time.time)()\n"
        "    with _locked(counter_file(env, key=key)) as rows:\n"
        "        used = sum(1 for r in rows\n"
        "                   if isinstance(r, (int, float)) and abs(now - r) < seconds + LEAVE_S)\n"
        "    return max(0, jobs - used)\n"
        "\n"
        "\n"
        "def __getattr__(name):\n"
        "    \"\"\"KIE_MAX / KIE_WINDOW_S / shared_dir for older callers, read from the one pace file\n"
        "    and the one counter file -- never a second copy of the number or the folder rule.\"\"\"\n"
        "    if name == \"KIE_MAX\":\n"
        "        value = pace()[0]\n"
        "    elif name == \"KIE_WINDOW_S\":\n"
        "        value = pace()[1]\n"
        "    elif name == \"shared_dir\":\n"
        "        def _shared_dir():\n"
        "            return counter_file().parent.parent.parent\n"
        "        value = _shared_dir\n"
        "    else:\n"
        "        raise AttributeError(\"module %r has no attribute %r\" % (__name__, name))\n"
        "    globals()[name] = value\n"
        "    return value\n"
    ),
    "75-drama-song-ad-factory/references/speed-limits.json": (
        "{\n"
        "  \"schema\": \"blackceo.speed-limits/v1\",\n"
        "  \"note\": \"Plan 10B/10C/10D. The pacing block is the one KIE pace for the whole account, written only here. shared-utils/kie_counter.py reads it for every skill.\",\n"
        "  \"pacing\": {\n"
        "    \"requests_per_window\": 20,\n"
        "    \"window_seconds\": 10.0\n"
        "  },\n"
        "  \"poll_tiers_seconds\": [2.0, 5.0, 10.0],\n"
        "  \"poll_early_window_seconds\": 30.0,\n"
        "  \"poll_tier_mid_seconds\": 180.0,\n"
        "  \"outlier\": {\n"
        "    \"limits_seconds\": {\n"
        "      \"picture\": 120,\n"
        "      \"h3_image_to_video\": 600,\n"
        "      \"nine_picture\": 1320,\n"
        "      \"lipsync\": 420,\n"
        "      \"lipsync_long\": 600\n"
        "    },\n"
        "    \"resends\": 1\n"
        "  },\n"
        "  \"resubmit\": {\n"
        "    \"max_tries\": 2,\n"
        "    \"overloaded_max_sends\": 5,\n"
        "    \"overloaded_interval_seconds\": 30\n"
        "  },\n"
        "  \"spend_guard\": {\n"
        "    \"ceiling_multiple\": 1.5,\n"
        "    \"warn_fraction\": 0.8,\n"
        "    \"stop_fraction\": 1.0,\n"
        "    \"remake_rounds\": 1\n"
        "  },\n"
        "  \"chain_child\": {\n"
        "    \"max_seconds_after_parent\": 60\n"
        "  },\n"
        "  \"upload_freshness_hours\": 23,\n"
        "  \"clip_length\": {\n"
        "    \"shot_plus_seconds\": 1,\n"
        "    \"camera_move_extra_seconds\": 2\n"
        "  },\n"
        "  \"slow_route_head_start\": {\n"
        "    \"routes\": [\"nine-picture\", \"long-take\"],\n"
        "    \"requires_owner_choice\": \"go ahead if every check passes\"\n"
        "  }\n"
        "}\n"
    ),
}
import types

_installed_shared_module = _shared_module
_EMBEDDED_SHARED_MODULES = {}


def _shared_module(name):
    """The installed shared-utils module when this box has one, else the copy carried above."""
    mod = _installed_shared_module(name) or _EMBEDDED_SHARED_MODULES.get(name)
    source = _EMBEDDED_SHARED_FILES.get("shared-utils/%s.py" % name)
    if mod is not None or source is None:
        return mod
    mod = types.ModuleType(name)
    mod.__file__ = __file__
    exec(compile(source, "%s#%s" % (__file__, name), "exec"), mod.__dict__)
    if name == "kie_counter":
        installed_pace = mod.pace

        def pace():
            try:
                return installed_pace()
            except mod.KieCounterError as e:
                if "was not found" not in str(e):  # an installed pace file that is broken still refuses
                    raise
            p = json.loads(_EMBEDDED_SHARED_FILES["75-drama-song-ad-factory/references/speed-limits.json"])["pacing"]
            return int(p["requests_per_window"]), float(p["window_seconds"])

        mod.pace = pace
    _EMBEDDED_SHARED_MODULES[name] = mod
    return mod
# <<< END EMBEDDED SHARED-UTILS

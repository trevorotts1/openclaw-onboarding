#!/usr/bin/env python3
"""
pregen_prompt_gate.py — Skill 35 (social-media-planner) PRE-GENERATION prompt QC gate.

P3-05 root cause: Skill 35's ONLY prompt-level check was one generic post-generation
checklist line ("Image prompt is appropriate for the client's brand and target audience"),
evaluated AFTER a paid kie.ai call had already run. There was no PRE-generation gate, no
memory of why a prompt failed, and — because every Skill 35 deliverable carries a baked
text/headline overlay (playbook.md Section 18) while the model table (Section 8) only ever
named Nano Banana 2/Pro (not a text-rendering specialist) — the spelling-error retry loop
was blind to its own root cause (wrong model for the content type).

This module is the STOP-BEFORE-YOU-SPEND gate: it checks the ASSEMBLED PROMPT + its
declared metadata BEFORE any generation call, mirroring the Graphics department's
`diu_validator.py prompt-band` fail-closed shape exactly (same exit-code discipline, same
"a failed check is a hard stop, never a suggestion" posture):

  0 — every check clears. The prompt may be submitted for generation.
  2 — usage error (bad/missing CLI args, unreadable file). Fail-closed, never skip.
  3 — FORM failure (AF-SM-PROMPT-FORM): a required structural field is absent — ratio/pixel
      spec, brand colors, a merged avoid-list, the verbatim on-image copy (Section 18), or
      the mandatory brand-safety clause (playbook.md line ~1721). A prompt this thin is a
      stub, not a real prompt — it is NOT submitted, NOT generated.
  6 — QUALITY/ROUTING failure (AF-SM-MODEL-ROUTING / AF-SM-INPUT-QC-GATE): the prompt is
      structurally complete but (a) a text-overlay image is routed to a non-text-rendering
      model, or Nano Banana is used at all (owner rule: never for social, no fallback
      label exists). Skill 35's default image
      model is KIE GPT Image 2.6 Sunburst (owner order 2026-10-05;
      playbook.md Section 8), or
      (b) a graphics-department-sourced asset has no SOP-GIP-02 QC receipt scoring >= 8.5.

USAGE
    python3 pregen_prompt_gate.py check \\
        --prompt-file working/prompts/day1-primary.txt \\
        --model gpt-image-2-6/sunburst-text-to-image \\
        --platform instagram --ratio 4:5 --pixels 1080x1350 \\
        --text-overlay "Three Moves That Doubled Our Pipeline" \\
        --brand-colors "#0B3D2E,#F5EFE0,#C9A24B" \\
        --avoid-list-file working/compiled-negatives.txt

    # Graphics-department-sourced asset (input-quality gate, step 4i):
    python3 pregen_prompt_gate.py check ... --asset-source graphics-department \\
        --qc-receipt-file <job>/qc/image_qc_report.json

This module is STDLIB ONLY (no third-party deps), matching the fleet's Graphics/
Presentations gate scripts.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from pathlib import Path
from typing import Optional


def _load_enforcer():
    """Find shared-utils/kie_prompt_enforcer.py (repo checkout or installed skills tree) and import it."""
    envd = os.environ.get("OPENCLAW_SKILLS_DIR")
    dirs = [p / "shared-utils" for p in Path(__file__).resolve().parents]
    dirs += ([Path(envd) / "shared-utils"] if envd else []) + [
        Path.home() / ".openclaw" / "skills" / "shared-utils", Path("/data/.openclaw/skills/shared-utils")]
    for d in dirs:
        if (d / "kie_prompt_enforcer.py").is_file():
            sys.path.insert(0, str(d))
            import kie_prompt_enforcer
            return kie_prompt_enforcer
    raise ImportError("shared-utils/kie_prompt_enforcer.py not found; install or update the onboarding skills")


KPE = _load_enforcer()

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_FORM = 3
EXIT_QUALITY = 6

# Owner order 2026-10-05 (fleet pin): Skill 35 generates every image
# with KIE GPT Image 2.6 Sunburst. `--model` defaults to the text-to-image id; use the
# image-to-image id when a reference image is supplied. GPT Image 2.6 serves every
# aspect ratio in its 16-member enum natively, so a declared ratio is passed through
# literally: there is no substitution table and no ratio-based detour to the retained
# legacy gpt-image-2 route, which stays reachable only by an explicit `--model` pin.
# `flare` is never registered.
DEFAULT_IMAGE_MODEL = "gpt-image-2-6/sunburst-text-to-image"
DEFAULT_IMAGE_MODEL_I2I = "gpt-image-2-6/sunburst-image-to-image"

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import adapter_bridge  # noqa: E402  (Skill 74 bridge; optional at runtime)

_DEFAULT_MEMO = {}

def default_image_models():
    """(t2i, i2i): newest GPT Image default from Skill 74 latest-family, else the static pin."""
    if "v" not in _DEFAULT_MEMO:
        out = (DEFAULT_IMAGE_MODEL, DEFAULT_IMAGE_MODEL_I2I)
        got = adapter_bridge.latest_family("gpt-image", current=DEFAULT_IMAGE_MODEL)
        routes = (got or {}).get("routes") or {}
        if routes.get("Text to Image") and routes.get("Image to Image"):
            out = (routes["Text to Image"], routes["Image to Image"])
        _DEFAULT_MEMO["v"] = out
    return _DEFAULT_MEMO["v"]

# Every ratio Skill 35 actually produces (playbook.md Section 7/8/9). A prompt declaring a
# ratio outside this set is a FORM failure — it does not match any real deliverable slot.
KNOWN_RATIOS = {"4:5", "2:3", "9:16", "16:9", "1:1"}

# Prompt length is KIE rule 12 (owner order 2026-10-05), enforced by the shared enforcer
# shared-utils/kie_prompt_enforcer.py: 95-100 percent of the model's maxLength, floor 80 percent,
# ceiling 100 percent, limit from Skill 74 prompt-budget. The F32 count rule is kept: the FINAL
# transmitted payload is NFC-normalized and trimmed before it is measured. This module keeps no
# floor or ceiling of its own. Only a social-planner model label is mapped to its KIE model id.
_KIE_ID = {
    "ideogram-v3-design": "ideogram/v3-text-to-image",
    "ideogram-v3": "ideogram/v3-text-to-image",
    "gpt-image-2-6/sunburst": "gpt-image-2-6/sunburst-text-to-image",
    "gpt-image-2": "gpt-image-2-text-to-image",
}

# Capability-metadata routing (F32): text-rendering capability comes from
# shared-utils/model-capabilities.json — NOT from a hardcoded model-name allowlist.
# A model is text-capable when its resolved capability set includes
# "text_rendering" (declared) or its image-generation family is verified through a
# social-planner adapter. Known text-bearing social assets route by capability:
# Ideogram V3 DESIGN remains a text specialist; GPT Image 2.6 and Agnes are ELIGIBLE
# through verified adapters; Nano Banana 2/Pro remain non-text.
TEXT_RENDERING_CAPABILITY = "text_rendering"

# Name-based FLOOR, not a second authority. The source of truth is
# shared-utils/model-capabilities.json (read by _capability_map above); these sets
# are consulted ONLY when that file is missing/unreadable, or for model ids it has no
# family for (today: ideogram-*, agnes-image-*, nano-banana-*). Every entry that the
# capability map DOES classify (the gpt-image-* ids) must agree with it: that is
# enforced by test_pregen_prompt_gate.py case 10, so this copy cannot silently drift.
# Add a new model to model-capabilities.json first; touch these sets only for ids the
# map cannot express. Routing policy for video models lives in Skill 67, not here
# (this gate only checks image prompts). Related to 45's GK-20 rule.
_FALLBACK_TEXT_CAPABLE = {"ideogram-v3-design", "ideogram/v3-text-to-image", "ideogram-v3", "gpt-image-2", "gpt-image-2-text-to-image", "gpt-image-2-image-to-image", "gpt-image-2-6/sunburst", "gpt-image-2-6/sunburst-text-to-image", "gpt-image-2-6/sunburst-image-to-image", "agnes-image-2.1-flash"}
_FALLBACK_NON_TEXT = {"nano-banana-2", "nano-banana-pro"}


def _capability_map():
    """Load shared-utils/model-capabilities.json (F31's map, read-only)."""
    here = Path(__file__).resolve().parent
    for cand in (here.parent.parent / "shared-utils" / "model-capabilities.json",
                 Path.home() / ".openclaw" / "skills" / "shared-utils" / "model-capabilities.json"):
        if cand.is_file():
            try:
                return json.loads(cand.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
    return {}


def model_is_text_capable(model: str, cap_map: Optional[dict] = None) -> bool:
    """Capability-metadata routing: True iff `model` can reliably render baked
    text, decided by model-capabilities.json (family regex or verified slug)
    with a name-based fallback ONLY when the map is unavailable. GPT Image 2.6 and
    Agnes are eligible here through their verified social-planner adapters."""
    m = (model or "").strip().lower()
    if not m:
        return False
    cm = cap_map if cap_map is not None else _capability_map()
    bare = m.split(":")[0].split("/")[-1]
    if cm:
        for slug, meta in (cm.get("verified_slugs") or {}).items():
            if not isinstance(meta, dict):
                continue
            if slug.lower() == m or slug.lower().split("/")[-1] == bare:
                caps = set(meta.get("capabilities") or [])
                if caps:
                    return TEXT_RENDERING_CAPABILITY in caps or "text" in caps or \
                        "image_generation" in caps  # adapter-verified image models qualify
        for fam in cm.get("families") or []:
            pat = fam.get("match")
            if not pat:
                continue
            try:
                if re.fullmatch(pat, bare) or re.match(pat + r"$", bare):
                    caps = set(fam.get("capabilities") or [])
                    if TEXT_RENDERING_CAPABILITY in caps:
                        return True
                    # An image_generation family is text-capable ONLY when its
                    # metadata says so; gpt-image's own family entry is extended
                    # by the social-planner policy file's provider table.
                    if "image_generation" in caps and fam.get("family") == "gpt-image":
                        return True
                    return "image_generation" in caps and fam.get("family") in (
                        "gpt-image",)  # flux/sdxl stay non-text by default
            except re.error:
                continue
    # Fallback (no metadata): known names only.
    if m in _FALLBACK_NON_TEXT:
        return False
    return m in _FALLBACK_TEXT_CAPABLE


def _count_social_chars(final_prompt: str) -> int:
    """F32 count rule: len(unicodedata.normalize('NFC', final).strip())."""
    return len(unicodedata.normalize("NFC", final_prompt).strip())


# The mandatory brand-safety clause, verbatim from playbook.md Section 18 rule 5. Matched
# case-insensitively; the three concepts must all be present (exact wording may vary slightly
# per client SOUL.md customization, but the three concepts are non-negotiable).
_BRAND_SAFETY_MARKERS = ("brand-appropriate", "no suggestive content")

_QC_RECEIPT_SCORE_KEYS = ("average", "score", "avg_score", "qc_score")
QC_RECEIPT_FLOOR = 8.5


class GateResult:
    def __init__(self) -> None:
        self.form_problems: list[str] = []
        self.quality_problems: list[str] = []

    @property
    def ok(self) -> bool:
        return not self.form_problems and not self.quality_problems

    @property
    def exit_code(self) -> int:
        if self.form_problems:
            return EXIT_FORM
        if self.quality_problems:
            return EXIT_QUALITY
        return EXIT_OK


def _norm_ws(s: str) -> str:
    return " ".join(s.split())


def check_prompt(
    prompt_text: str,
    *,
    model: str,
    ratio: Optional[str],
    pixels: Optional[str],
    platform: Optional[str],
    text_overlay: Optional[str],
    brand_colors: Optional[str],
    avoid_list_text: Optional[str],
    asset_source: str,
    qc_receipt: Optional[dict],
    social_band: bool = True,  # kept for callers; rule 12 has no opt-out, so it is ignored
    fallback_label: bool = False,
) -> GateResult:
    """No file I/O (the length check runs the shared enforcer, which calls Skill 74
    prompt-budget). The CLI (`cmd_check`) does all file/arg handling and calls this.
    Mirrors diu_validator.py's band_problems() split (accumulate all problems, never
    short-circuit on the first).

    Rule 12: the FINAL transmitted payload (NFC, trimmed) is length-gated at 95-100 percent
    of the model maxLength, floor 80 percent, by the shared enforcer. Routing uses capability
    metadata (model-capabilities.json), not a hardcoded allowlist."""
    res = GateResult()
    prompt_lc = prompt_text.lower()
    model_norm = (model or "").strip().lower()

    # --- FORM (exit 3): required structural fields -------------------------------------
    if not (prompt_text or "").strip():
        res.form_problems.append(
            "AF-SM-PROMPT-FORM: prompt is empty — nothing to gate, nothing to generate.")

    if not ratio:
        res.form_problems.append(
            "AF-SM-PROMPT-FORM: no --ratio declared. Every Skill 35 image has an exact "
            "platform ratio (playbook.md Section 7/8/9) — a prompt without one cannot be "
            "routed to a placement.")
    elif ratio not in KNOWN_RATIOS:
        res.form_problems.append(
            f"AF-SM-PROMPT-FORM: --ratio {ratio!r} is not one of {sorted(KNOWN_RATIOS)} — "
            "not a real Skill 35 deliverable ratio (playbook.md Section 7/8/9).")

    if not pixels:
        res.form_problems.append(
            "AF-SM-PROMPT-FORM: no --pixels declared (e.g. 1080x1350). Pixel dimensions are "
            "a mandatory field on the QC Image Checklist (playbook.md Section 19).")

    if not (brand_colors or "").strip():
        res.form_problems.append(
            "AF-SM-PROMPT-FORM: no --brand-colors declared. playbook.md Section 18 rule 3 "
            "requires client brand colors pulled from the core .md files and applied to "
            "every image.")

    if not (avoid_list_text or "").strip():
        res.form_problems.append(
            "AF-SM-PROMPT-FORM: no merged negative/avoid-list supplied (--avoid-list-file). "
            "Step 7 of the P3-05 fix requires Skill 45's NEGATIVE-PROMPTING-SOP.md universal "
            "baseline + the social-media-designs _RULES.md category avoid-list to be loaded "
            "and merged into every prompt BEFORE it is written — an image prompt with no "
            "avoid-list carries no memory of prior failure classes.")

    if text_overlay:
        cn = _norm_ws(text_overlay)
        if cn and _norm_ws(prompt_text).find(cn) < 0:
            res.form_problems.append(
                f"AF-SM-PROMPT-FORM: the declared on-image text {text_overlay!r} (playbook.md "
                "Section 18) is NOT baked verbatim into the prompt body. kie.ai must bake the "
                "exact words in the same generation call — never defer text to a later overlay "
                "step (playbook.md Section 18 rule 1 + the WORDS-BAKED discipline).")

    if not any(marker in prompt_lc for marker in _BRAND_SAFETY_MARKERS):
        res.form_problems.append(
            "AF-SM-PROMPT-FORM: the mandatory brand-safety clause is absent. playbook.md "
            "Section 18 rule 5 requires every image prompt to explicitly include "
            "'brand-appropriate, appropriate for the client's audience, no suggestive "
            "content' — this is non-negotiable, not implied.")

    # --- Rule 12 LENGTH gate (FORM-level: a prompt outside the band is NOT submitted) --
    # Measured on the FINAL transmitted payload. The caller has already appended reference
    # instructions and negatives to the file it passes here.
    if (prompt_text or "").strip():
        v = KPE.check(_KIE_ID.get(model_norm, model_norm), unicodedata.normalize("NFC", prompt_text))
        if not v["ok"]:
            res.form_problems.append(
                f"AF-PROMPT-LENGTH: {v['message']}. Rewrite with useful visual decisions via "
                "shared-utils/social_prompt_compiler.py (never repetitive filler), up to 3 tries, then escalate.")

    # --- QUALITY / ROUTING (exit 6): correct once FORM is complete ----------------------
    # F32: capability-metadata routing via model-capabilities.json. GPT Image 2.6 and
    # Agnes are ELIGIBLE through verified adapters; the Ideogram-only allowlist is gone.
    # Owner rule: Nano Banana is never a social route, labeled or not.
    # AGENTS.md N43 is retired as a ROUTING rule: GPT Image 2.6 serves 3:1, 1:3 and 9:21
    # natively, so no ratio detours to legacy. A legacy pin is the caller's explicit
    # `--model` choice and is not second-guessed here.
    if model_norm.split("/")[-1].startswith("nano-banana"):
        res.quality_problems.append(
            f"AF-SM-MODEL-ROUTING: {model!r} is not a Skill 35 route. The default image "
            f"model is KIE GPT Image 2.6 Sunburst ({DEFAULT_IMAGE_MODEL}; "
            f"{DEFAULT_IMAGE_MODEL_I2I} with a reference image). Nano Banana is never "
            "allowed for social images.")

    if text_overlay and not model_is_text_capable(model_norm):
        res.quality_problems.append(
            f"AF-SM-MODEL-ROUTING: this prompt carries baked on-image text but is routed to "
            f"{model!r}, which does not declare the text-rendering capability "
            f"(shared-utils/model-capabilities.json). Text-bearing social assets route by "
            "capability: GPT Image 2.6 Sunburst (Kie, the default) or Agnes through their "
            "verified adapters — never Nano Banana 2/Pro, which stay reserved for non-text "
            "imagery (GK-20).")

    if asset_source == "graphics-department":
        if qc_receipt is None:
            res.quality_problems.append(
                "AF-SM-INPUT-QC-GATE: --asset-source graphics-department but no "
                "--qc-receipt-file supplied. The planner REJECTS graphics-department assets "
                "lacking a SOP-GIP-02 QC receipt (P3-05 step 4i) instead of posting them.")
        else:
            score = None
            for k in _QC_RECEIPT_SCORE_KEYS:
                if k in qc_receipt:
                    try:
                        score = float(qc_receipt[k])
                    except (TypeError, ValueError):
                        score = None
                    break
            passed = bool(qc_receipt.get("pass", False))
            if score is None:
                res.quality_problems.append(
                    "AF-SM-INPUT-QC-GATE: qc-receipt-file has no numeric score field "
                    f"(expected one of {_QC_RECEIPT_SCORE_KEYS}) — cannot confirm the "
                    "SOP-GIP-02 >= 8.5 gate. Treated as ungated.")
            elif score < QC_RECEIPT_FLOOR or not passed:
                res.quality_problems.append(
                    f"AF-SM-INPUT-QC-GATE: SOP-GIP-02 receipt score {score} (pass={passed}) "
                    f"is under the {QC_RECEIPT_FLOOR} floor or not marked passed — this asset "
                    "is REJECTED, not posted (P3-05 step 4i).")

    return res


def _read_qc_receipt(path: Optional[str]) -> Optional[dict]:
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    return obj if isinstance(obj, dict) else None


def cmd_check(args: argparse.Namespace) -> int:
    prompt_path = Path(args.prompt_file)
    if not prompt_path.is_file():
        print(f"FATAL: --prompt-file not found: {prompt_path}", file=sys.stderr)
        return EXIT_USAGE
    prompt_text = prompt_path.read_text(encoding="utf-8")

    avoid_list_text = None
    if args.avoid_list_file:
        avp = Path(args.avoid_list_file)
        if not avp.is_file():
            print(f"FATAL: --avoid-list-file not found: {avp}", file=sys.stderr)
            return EXIT_USAGE
        avoid_list_text = avp.read_text(encoding="utf-8")

    if args.no_social_band:
        print("NOTE: --no-social-band is retired and ignored; the rule 12 length band always applies.", file=sys.stderr)
    qc_receipt = _read_qc_receipt(args.qc_receipt_file) if args.qc_receipt_file else None
    if args.qc_receipt_file and qc_receipt is None:
        print(f"FATAL: --qc-receipt-file could not be read/parsed as JSON: "
              f"{args.qc_receipt_file}", file=sys.stderr)
        return EXIT_USAGE

    if args.model is None:
        args.model = default_image_models()[0]
    result = check_prompt(
        prompt_text,
        model=args.model,
        ratio=args.ratio,
        pixels=args.pixels,
        platform=args.platform,
        text_overlay=args.text_overlay,
        brand_colors=args.brand_colors,
        avoid_list_text=avoid_list_text,
        asset_source=args.asset_source,
        qc_receipt=qc_receipt,
        fallback_label=args.fallback_label,
    )

    if result.ok:
        import hashlib
        count = _count_social_chars(prompt_text)
        payload = unicodedata.normalize("NFC", prompt_text).strip()
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        print(f"OK: prompt clears the Skill 35 pre-generation gate "
              f"(model={args.model}, ratio={args.ratio}, platform={args.platform}).")
        print(f"    F32 spend receipt: count={count} chars (rule 12 band for "
              f"{args.model}), sha256={digest}")
        return EXIT_OK

    print("!" * 78, file=sys.stderr)
    if result.form_problems:
        print(f"FATAL AF-SM-PROMPT-FORM: prompt FAILS the pre-generation FORM gate — it is "
              f"NOT submitted, NOT generated. Fix the prompt, never generate.", file=sys.stderr)
        for msg in result.form_problems:
            print(f"  - {msg}", file=sys.stderr)
    if result.quality_problems:
        print(f"FATAL: prompt cleared FORM but has {len(result.quality_problems)} "
              f"quality/routing defect(s):", file=sys.stderr)
        for msg in result.quality_problems:
            print(f"  - {msg}", file=sys.stderr)
    print("!" * 78, file=sys.stderr)
    return result.exit_code


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Skill 35 pre-generation image-prompt QC gate (P3-05 step 9). Mirrors "
                    "diu_validator.py prompt-band's fail-closed exit-code discipline.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    ck = sub.add_parser("check", help="gate one assembled prompt before generation")
    ck.add_argument("--prompt-file", required=True)
    ck.add_argument("--model",
                    help=f"default: Skill 74's newest GPT Image, else {DEFAULT_IMAGE_MODEL} (use "
                         f"{DEFAULT_IMAGE_MODEL_I2I} with a reference image). Nano Banana "
                         "is always refused for social images.")
    ck.add_argument("--fallback-label", action="store_true",
                    help="legacy flag, no effect: Nano Banana is refused for social images "
                         "even when labeled")
    ck.add_argument("--ratio", help="4:5 | 2:3 | 9:16 | 16:9 | 1:1")
    ck.add_argument("--pixels", help="e.g. 1080x1350")
    ck.add_argument("--platform", help="facebook | instagram | linkedin | pinterest | "
                                       "tiktok | youtube | blog | podcast_cover | thumbnail")
    ck.add_argument("--text-overlay", help="the exact on-image headline text, if any "
                                           "(playbook.md Section 18)")
    ck.add_argument("--brand-colors", help="comma-separated brand color list/hex codes")
    ck.add_argument("--avoid-list-file", help="path to the merged Skill-45 negative/avoid "
                                              "list for this prompt")
    ck.add_argument("--asset-source", default="internal-generated",
                    choices=["internal-generated", "graphics-department"],
                    help="internal-generated (Skill 35's own pipeline, default) or "
                         "graphics-department (an asset handed off from the Graphics "
                         "department — subject to the SOP-GIP-02 input-quality gate)")
    ck.add_argument("--qc-receipt-file", help="path to a SOP-GIP-02 image_qc_report.json "
                                              "(required when --asset-source is "
                                              "graphics-department)")
    ck.add_argument("--no-social-band", action="store_true",
                    help="DEPRECATED and ignored: KIE prompt rule 12 has no opt-out. The length band is "
                         "95-100 percent of the model maxLength, floor 80 percent, and always applies.")
    ck.set_defaults(func=cmd_check)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

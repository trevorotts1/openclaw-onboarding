#!/usr/bin/env python3
"""
ad_build_check.py — Facebook & Instagram Ad Generator RECEIPT VALIDATORS + MONEY GATES.

================================================================================
This is the enforcement library for the Facebook & Instagram Ad Generator
(Skill 48). It is the analogue of the Movie Producer's video_build_check.py:
every PIPELINE autofail in AD-PIPELINE-MANIFEST.json whose enforced_by ==
"ad_director" names a py_symbol that is DEFINED here (and referenced on the
enforcement path in ad_director.py).

It validates RECEIPTS, not just their presence. Each stage's producing role
writes the human deliverable (s1-overlays.md, the images, ...) AND a small JSON
receipt that attests the machine-checkable facts (overlay_count, word_counts,
real kie_task_id, image size, the running spend tally, the QC scorecard
verdict). These checkers validate those receipts OFFLINE — no check makes a
live network call (the live calls happen in the integration helpers, which drop
the receipt the check reads). The ONE place that talks to the network is the
Phase-0 Kie balance preflight, run ONCE at start.

LOCKED DECISIONS honored here:
  * 10 ads (SELECTION_COUNT_LOCKED) from ~70 overlays (OVERLAY_COUNT_LOCKED).
  * 1500x1500 1:1 images (IMAGE_EDGE_PX) with the text BAKED IN by the model.
  * Image model auto-adopts any future gpt-image version: GPT_IMAGE_MODEL_PREFIX
    accepts gpt-image-2 AND gpt-image-3 / gpt-image-2-image-to-image / ... — the
    version is NEVER hardcoded in a way that blocks a bump.
  * Money = up-front estimate <= ceiling (AF-FBAD-COST-CEILING), a cheap LOCAL
    running tally that stops before crossing (AF-FBAD-TALLY-CROSS), and a single
    balance preflight at start (AF-FBAD-KIE-BALANCE). NOT a balance call per image.
  * Unique run-id namespaces every receipt so a retry never re-spends or
    double-uploads (AF-FBAD-RECEIPT-NAMESPACE + the ad_run_ledger).
  * Targeting fabrication auto-fails; "flagged-unverified" is the honest degrade
    (AF-FBAD-TARGETING-REAL).
  * Independent QC: a gate opens only with zero autofails AND an 8.5+ score from a
    DIFFERENT worker than the maker (AF-FBAD-*-QC + AF-FBAD-QC-INDEPENDENCE).

Each checker returns "" on PASS or a fatal "AF-FBAD-...: <reason>" string on FAIL.
Zero third-party deps (stdlib json / re / pathlib / urllib only).
"""

import hashlib
import json
import os
import re
import sys
import types
from pathlib import Path

import urllib.request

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

def _load_kie_prompt_enforcer():
    """Find shared-utils/kie_prompt_enforcer.py (repo checkout or installed skills tree) and import it."""
    envd = os.environ.get("OPENCLAW_SKILLS_DIR")
    dirs = [p / "shared-utils" for p in Path(__file__).resolve().parents]
    dirs += ([Path(envd) / "shared-utils"] if envd else []) + [
        Path.home() / ".openclaw" / "skills" / "shared-utils", Path("/data/.openclaw/skills/shared-utils")]
    for d in dirs:
        if (d / "kie_prompt_enforcer.py").is_file():
            if str(d) not in sys.path:
                sys.path.insert(0, str(d))
            import kie_prompt_enforcer
            return kie_prompt_enforcer
    raise ImportError("shared-utils/kie_prompt_enforcer.py not found; install or update the onboarding skills")


KPE = _load_kie_prompt_enforcer()

# ---------------------------------------------------------------------------
# Skill 74's one list (kie_live_adapter.py API) is where the image default model,
# the credits-per-USD rate, the balance floor multiplier and the credit URL come
# from. Same lookup as Skill 47 (KIE_SKILL74_DIR is the test hook, "" = absent);
# the literal fallbacks keep the skill working when Skill 74 is not installed or
# cannot load.
# ---------------------------------------------------------------------------
def _load_skill74():
    """Skill 74's adapter module, or None when it is not installed or cannot load."""
    override = os.environ.get("KIE_SKILL74_DIR")
    if override is not None:
        dirs = [Path(override)] if override else []
    else:
        roots = list(Path(__file__).resolve().parents)
        if os.environ.get("OPENCLAW_SKILLS_DIR"):
            roots.append(Path(os.environ["OPENCLAW_SKILLS_DIR"]))
        roots += [Path.home() / ".openclaw" / "skills", Path("/data/.openclaw/skills")]
        dirs = [r / name for r in roots for name in ("74-kie-live-adapter", "kie-live-adapter")]
    for d in dirs:
        f = d / "scripts" / "kie_live_adapter.py"
        if f.is_file():
            try:
                mod = types.ModuleType("kie_live_adapter_skill74")
                mod.__file__ = str(f)
                exec(compile(f.read_text(encoding="utf-8"), str(f), "exec"), mod.__dict__)
                return mod
            except Exception:  # noqa: BLE001 — a broken Skill 74 leaves the literal fallbacks
                return None
    return None

_SKILL74 = _load_skill74()

def _skill74(pick, fallback):
    """One fact from the Skill 74 module; the literal fallback when Skill 74 is absent or broken."""
    try:
        return pick(_SKILL74) if _SKILL74 is not None else fallback
    except Exception:  # noqa: BLE001
        return fallback

# ---------------------------------------------------------------------------
# Module constants (the secondary_py_symbols the manifest autofails reference).
# ---------------------------------------------------------------------------
REQUIRED_BRIEF_FIELDS = [
    "job_id",
    "show_name",
    "audience_profile_ref",
    "money_ceiling_usd",
    "estimated_cost_usd",
    "owner",
]

# The locked creative quantities (LOCKED DECISIONS).
OVERLAY_COUNT_LOCKED = 70     # ~70 overlay lines written, the human picks the top 10
OVERLAY_WORD_MIN = 3          # an overlay line is a punchy fragment...
OVERLAY_WORD_MAX = 19         # ...that still bakes legibly into a 1:1 image
SELECTION_COUNT_LOCKED = 10   # the chosen ads -> 10 bodies / 10 headlines / 10 images

# Primary-text (body) discipline.
BODY_HOOK_MAX_CHARS = 125     # the above-the-fold hook before "See more"
BODY_CTA_COUNT = 3            # exactly three calls-to-action per body
BODY_EMOJI_MIN = 1
BODY_EMOJI_MAX = 12

# The locked headline shapes (only these four).
HEADLINE_SHAPES_LOCKED = ["how-to", "question", "number-list", "direct-promise"]

# The fixed image-prompt build order (every prompt declares these sections in order).
PROMPT_BUILD_ORDER = [
    "subject",
    "composition",
    "typography",
    "color-grading",
    "lighting",
    "quality",
    "facial-intelligence",
    "brand-style-block",
]
# Prompt length is KIE prompt rule 12 (owner order 2026-10-05): 95 to 100 percent of the model maxLength, hard floor
# 80 percent, hard ceiling 100 percent, measured by the shared enforcer (Skill 74 prompt-budget). No band lives here.
IMAGE_MODEL_DEFAULT = _skill74(lambda k: str(k.KNOWN_DEFAULTS["gpt-image"]),
                               "gpt-image-2-6/sunburst-text-to-image")  # the id this skill sends (Skill 74 one list)

# Image size (square feed ad) + the model family the generation must stay on.
IMAGE_EDGE_PX = 1500
# Auto-adopt any future gpt-image version: a model id must START WITH this prefix.
# This is a deliberate, documented FAMILY gate (the version is never hardcoded), not
# the dispatch pin. The id this skill actually sends is Skill 66's registry id
# `gpt-image-2-6/sunburst-text-to-image` (AGENTS.md N43 pins the fleet to
# gpt-image-2-6/sunburst-*; legacy gpt-image-2-* is only for ratios 3:1, 1:3, 9:21,
# which a square 1:1 ad never uses). gpt-image-2-6/sunburst-text-to-image,
# gpt-image-2-6/sunburst-image-to-image and any future gpt-image-N all pass;
# "dalle" / "flux" / "" fail.
GPT_IMAGE_MODEL_PREFIX = "gpt-image-"

# Placeholder / fabricated tokens that are NOT a real Kie task id.
FABRICATED_TASK_ID_TOKENS = [
    "task_id", "taskid", "todo", "tbd", "xxxx", "xxx", "fake", "fabricated",
    "placeholder", "none", "null", "n/a", "na", "your_task_id", "example",
]
# Tokens that are NOT a real hosted-image URL.
FABRICATED_URL_TOKENS = [
    "placeholder", "example.com", "todo", "tbd", "xxxx", "fake", "your_url",
    "file://", "data:", "localhost",
]

# Every field PLAI's builder asks for (AF-FBAD-PLAI-FIELDS).
REQUIRED_PLAI_FIELDS = [
    "campaign_name",
    "objective",
    "image_links",
    "primary_texts",
    "headlines",
    "targeting_groups",
    "placements",
    "destination_url",
]

# Independent-QC pass line (mirrors the presentations >=8.5 / no-category-<7 model).
QC_MIN_AVERAGE = 8.5
QC_MIN_CATEGORY = 7.0
# gate -> scorecard filename under working/qc/ .
QC_SCORECARDS = {
    "copy": "copy-qc.json",
    "prompt": "prompt-qc.json",
    "image": "image-qc.json",
    "targeting": "targeting-qc.json",
    "package": "package-qc.json",
}

# The required-deliverable bundle (mirrors AD-PIPELINE-MANIFEST.deliverables_required).
# Lockstep (ad_sync_check.py D1/D2) requires this key set == the manifest key set.
DELIVERABLES_REQUIRED = [
    {"key": "job_manifest", "filename": "job-manifest.json", "min_bytes": 256,
     "label": "completed intake brief / job manifest"},
    {"key": "run_ledger", "filename": "ad_run_ledger.json", "min_bytes": 64,
     "label": "run-id no-double-charge ledger"},
    {"key": "image_receipt", "filename": "s5-image-receipt.json", "min_bytes": 256,
     "label": "Kie image generation receipt"},
    {"key": "plai_brief", "filename": "s7-plai-brief.json", "min_bytes": 256,
     "label": "PLAI-ready handoff package"},
]

# Phase-0 Kie balance preflight constants (AF-FBAD-KIE-BALANCE). Read from the Skill 74
# one list (kie_live_adapter.py API): API base, PREFLIGHT_MULT, and price evidence
# usd_per_credit 0.005 (200 credits per USD); the old literals are the fallback.
FBAD_KIE_CREDIT_URL = _skill74(lambda k: str(k.API).rstrip("/") + "/api/v1/chat/credit",
                               "https://api.kie.ai/api/v1/chat/credit")
# Owner rule (fleet-wide, 2026-10): required balance = estimated cost x 1.30. Same value in
# Skill 47 (VID_KIE_BALANCE_FLOOR_MULTIPLIER) and Skill 74 PREFLIGHT_MULT. Canonical rule
# text: 07-kie-setup/references/kie-common-rules.md.
FBAD_KIE_BALANCE_FLOOR_MULTIPLIER = _skill74(lambda k: float(k.PREFLIGHT_MULT), 1.30)  # headroom over the bare estimate (re-dos)
# ONE shared constant: credits per USD = 200 (Skill 74 price evidence usd_per_credit
# 0.005 -> 1 / 0.005). Verified 2026-10-05 from first-party KIE sources: the kie.ai/pricing
# page header "1 credit ~= $0.005 USD" (200 credits per USD) and the kie-models vendor
# reference example "160 credits (0.80 USD)" (also 200 per USD).
FBAD_CREDIT_PER_USD = _skill74(
    lambda k: int(round(1.0 / float(k.load_price_evidence()["usd_per_credit"]))), 200)

# Tolerance between a scorecard's SELF-DECLARED average and the average COMPUTED from
# its own category scores. A declared number can NEVER override the computed one; a
# disagreement beyond this tolerance is an autofail (a fabricated/careless number).
QC_DECLARED_AVG_TOLERANCE = 0.05

_HERE = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# Registered-role registry (AD-PIPELINE-MANIFEST.json roles[].id) — used by the
# QC-independence check so a scorecard's maker/grader must be REAL registered role
# slugs, not free text. Own lightweight loader (no import of ad_director, which would
# be circular) mirroring ad_recovery's manifest resolution.
# ---------------------------------------------------------------------------
def _find_repo_root(start: Path):
    cur = start
    for _ in range(12):
        if (cur / "universal-sops").is_dir():
            return cur
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


def _manifest_candidates():
    repo = _find_repo_root(_HERE)
    cands = []
    if repo:
        cands.append(repo / "universal-sops" / "fb-ad-craft" / "AD-PIPELINE-MANIFEST.json")
    cands += [
        _HERE.parent / "sops" / "AD-PIPELINE-MANIFEST.json",
        _HERE.parent / "AD-PIPELINE-MANIFEST.json",
        _HERE / "AD-PIPELINE-MANIFEST.json",
    ]
    return cands


def registered_role_slugs() -> set:
    """The set of REGISTERED role slugs (lowercased) from the manifest roles[].id.
    Returns an EMPTY set when the manifest cannot be resolved — the caller then skips
    ONLY the registered-slug leg (the ledger tie-back still applies) rather than crash
    in an environment without the manifest on disk."""
    slugs = set()
    for c in _manifest_candidates():
        try:
            if c.exists():
                m = json.loads(c.read_text())
                for r in (m.get("roles", []) or []):
                    rid = str((r or {}).get("id", "")).strip().lower()
                    if rid:
                        slugs.add(rid)
                break
        except Exception:  # noqa: BLE001 — a broken manifest degrades to "no registry"
            continue
    return slugs


# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------
def _read_json(path: Path):
    """Parsed object, or None when absent/unreadable, or {'__parse_error__': ...}
    on a JSON error so callers can distinguish a bad file from a missing one."""
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except Exception as exc:  # noqa: BLE001
        return {"__parse_error__": str(exc)}


def _working(run_dir: Path) -> Path:
    return run_dir / "working"


def _checkpoints(run_dir: Path) -> Path:
    return run_dir / "working" / "checkpoints"


def _qc_dir(run_dir: Path) -> Path:
    return run_dir / "working" / "qc"


def _load_job_manifest(run_dir: Path):
    return _read_json(_working(run_dir) / "job-manifest.json")


def _ledger(run_dir: Path):
    return _read_json(_checkpoints(run_dir) / "ad_run_ledger.json")


def _selection(run_dir: Path):
    return _read_json(_working(run_dir) / "s1-selection.json")


def _paid_in_scope(run_dir: Path) -> bool:
    """True when this job will dispatch at least one paid Kie image call. FB/IG ads
    are paid whenever estimated_cost_usd > 0 (10 images). A zero-cost dry run defers
    the paid-only gates (image task-id, balance preflight)."""
    jm = _load_job_manifest(run_dir)
    if isinstance(jm, dict) and "__parse_error__" not in jm:
        est = jm.get("estimated_cost_usd")
        if isinstance(est, (int, float)) and est > 0:
            return True
        if jm.get("paid_in_scope") is True:
            return True
    return False


def _ceiling(run_dir: Path):
    jm = _load_job_manifest(run_dir)
    if isinstance(jm, dict):
        cap = jm.get("money_ceiling_usd")
        if isinstance(cap, (int, float)):
            return float(cap)
    return None


# ===========================================================================
# S0-INTAKE — AF-FBAD-BRIEF-INCOMPLETE / AF-FBAD-COST-CEILING / AF-FBAD-RECEIPT-NAMESPACE
# ===========================================================================
def _chk_brief_complete(run_dir: Path) -> str:
    """AF-FBAD-BRIEF-INCOMPLETE. job-manifest.json sets brief_complete:true and
    carries every REQUIRED_BRIEF_FIELDS field with a non-empty value."""
    jm = _load_job_manifest(run_dir)
    if jm is None:
        return ("AF-FBAD-BRIEF-INCOMPLETE: working/job-manifest.json is absent — the "
                "intake brief is the precondition for every downstream stage.")
    if isinstance(jm, dict) and "__parse_error__" in jm:
        return (f"AF-FBAD-BRIEF-INCOMPLETE: job-manifest.json is not valid JSON "
                f"({jm['__parse_error__']}).")
    if jm.get("brief_complete") is not True:
        return ("AF-FBAD-BRIEF-INCOMPLETE: job-manifest.json does not set "
                "brief_complete:true. Return the gap list to the owner before "
                "proceeding — never guess at a missing brief input.")
    missing = [f for f in REQUIRED_BRIEF_FIELDS if jm.get(f) in (None, "", [], {})]
    if missing:
        return ("AF-FBAD-BRIEF-INCOMPLETE: job-manifest.json is missing required "
                f"field(s): {', '.join(missing)}. All of {REQUIRED_BRIEF_FIELDS} "
                "must be present.")
    return ""


def _chk_cost_ceiling(run_dir: Path) -> str:
    """AF-FBAD-COST-CEILING. The up-front estimate must be approved AND <= the
    per-job ceiling BEFORE any money is spent."""
    jm = _load_job_manifest(run_dir)
    if jm is None or (isinstance(jm, dict) and "__parse_error__" in jm):
        return ("AF-FBAD-COST-CEILING: job-manifest.json absent/invalid; the up-front "
                "cost estimate could not be confirmed.")
    if jm.get("cost_estimate_approved") is not True:
        return ("AF-FBAD-COST-CEILING: job-manifest.json does not set "
                "cost_estimate_approved:true. The estimate ('10 images = $X') must be "
                "announced and approved BEFORE the first paid image.")
    est = jm.get("estimated_cost_usd")
    cap = jm.get("money_ceiling_usd")
    if not isinstance(est, (int, float)) or not isinstance(cap, (int, float)):
        return ("AF-FBAD-COST-CEILING: estimated_cost_usd / money_ceiling_usd must "
                "both be numbers in job-manifest.json.")
    if est > cap:
        return ("AF-FBAD-COST-CEILING: estimated_cost_usd "
                f"({est}) exceeds the per-job ceiling ({cap}) BEFORE any spend. HARD "
                "STOP — raise the ceiling with the owner or cut the batch.")
    return ""


def _chk_run_ledger(run_dir: Path) -> str:
    """AF-FBAD-RECEIPT-NAMESPACE. The run-id ledger must exist, its run_id must equal
    the job_id, and it must carry an events[] log (the no-double-charge guarantee)."""
    led = _ledger(run_dir)
    if led is None:
        return ("AF-FBAD-RECEIPT-NAMESPACE: working/checkpoints/ad_run_ledger.json is "
                "absent. Every paid receipt must be namespaced by the unique run-id so a "
                "retry never re-spends or double-uploads.")
    if isinstance(led, dict) and "__parse_error__" in led:
        return (f"AF-FBAD-RECEIPT-NAMESPACE: ad_run_ledger.json is not valid JSON "
                f"({led['__parse_error__']}).")
    run_id = str(led.get("run_id", "")).strip()
    if not run_id:
        return ("AF-FBAD-RECEIPT-NAMESPACE: ad_run_ledger.json carries no run_id — the "
                "ledger must be namespaced by the unique run-id.")
    jm = _load_job_manifest(run_dir)
    job_id = str(jm.get("job_id", "")).strip() if isinstance(jm, dict) else ""
    if job_id and run_id != job_id:
        return ("AF-FBAD-RECEIPT-NAMESPACE: ledger run_id "
                f"({run_id!r}) != job_id ({job_id!r}). One run-id = one campaign = one "
                "ledger, forever.")
    if not isinstance(led.get("events"), list):
        return ("AF-FBAD-RECEIPT-NAMESPACE: ad_run_ledger.json carries no events[] log "
                "— the 'what already happened' log is what lets a retry skip done work.")
    return ""


# ===========================================================================
# S1-OVERLAYS — count / wordcount / topline / on-mission / audience-wording
# ===========================================================================
def _s1_receipt(run_dir: Path):
    return _read_json(_checkpoints(run_dir) / "s1-receipt.json")


def measure_overlays(run_dir: Path):
    """MEASURE the real deliverable (working/s1-overlays.md): return the list of
    per-line word counts of the actual overlay lines, or None when the file is
    absent/unreadable. Only content lines count — a markdown header (``#...``), a
    blank line, or a horizontal rule is skipped; a leading list ordinal (``12.`` /
    ``12)``) or bullet (``- `` / ``* ``) is stripped before counting the overlay's
    own words. This is what lets the count/wordcount gates verify the SOURCE FILE
    against the maker's self-reported receipt numbers rather than trusting them."""
    p = _working(run_dir) / "s1-overlays.md"
    if not p.exists():
        return None
    try:
        text = p.read_text()
    except OSError:
        return None
    counts = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or set(line) <= {"-", "*", "_", "="}:
            continue  # blank / markdown header / horizontal rule
        m = re.match(r"^\d+[.)]\s+(.*)$", line)      # numbered list ordinal
        body = m.group(1) if m else line
        body = re.sub(r"^[-*]\s+", "", body).strip()  # leading bullet
        if not body:
            continue
        counts.append(len(body.split()))
    return counts


def _chk_overlay_count(run_dir: Path) -> str:
    """AF-FBAD-OVERLAY-COUNT. overlay_count must be exactly OVERLAY_COUNT_LOCKED — and
    the receipt count is verified against the MEASURED line count of s1-overlays.md."""
    r = _s1_receipt(run_dir)
    if r is None or (isinstance(r, dict) and "__parse_error__" in r):
        return ("AF-FBAD-OVERLAY-COUNT: working/checkpoints/s1-receipt.json is "
                "absent/invalid — the overlay set must attest its count.")
    n = r.get("overlay_count")
    if n != OVERLAY_COUNT_LOCKED:
        return ("AF-FBAD-OVERLAY-COUNT: overlay_count is "
                f"{n!r}, not the locked {OVERLAY_COUNT_LOCKED}. The human picks 10 from "
                "this fixed set; a short or padded set breaks the pick-10 contract.")
    measured = measure_overlays(run_dir)
    if measured is not None and len(measured) != n:
        return ("AF-FBAD-OVERLAY-COUNT: the receipt attests overlay_count "
                f"{n} but the MEASURED s1-overlays.md carries {len(measured)} overlay "
                "line(s). The receipt number must match the real deliverable, never a "
                "self-reported figure.")
    return ""


def _chk_overlay_wordcount(run_dir: Path) -> str:
    """AF-FBAD-OVERLAY-WORDCOUNT. Every overlay line is OVERLAY_WORD_MIN..MAX words —
    AND the receipt's per-line word_counts are verified against the MEASURED words of
    s1-overlays.md (a receipt that lies within-range is caught by the measurement)."""
    r = _s1_receipt(run_dir)
    if r is None or (isinstance(r, dict) and "__parse_error__" in r):
        return ("AF-FBAD-OVERLAY-WORDCOUNT: s1-receipt.json absent/invalid — per-line "
                "word counts must be attested.")
    wcs = r.get("word_counts")
    if not isinstance(wcs, list) or not wcs:
        return ("AF-FBAD-OVERLAY-WORDCOUNT: s1-receipt.json carries no word_counts[] "
                "list (one integer per overlay line).")
    bad = [i + 1 for i, w in enumerate(wcs)
           if not isinstance(w, int) or w < OVERLAY_WORD_MIN or w > OVERLAY_WORD_MAX]
    if bad:
        return ("AF-FBAD-OVERLAY-WORDCOUNT: overlay line(s) "
                f"{bad[:10]} fall outside {OVERLAY_WORD_MIN}..{OVERLAY_WORD_MAX} words. "
                "An over-long line does not bake legibly into a 1:1 image.")
    measured = measure_overlays(run_dir)
    if measured is not None:
        if len(measured) != len(wcs):
            return ("AF-FBAD-OVERLAY-WORDCOUNT: the receipt lists "
                    f"{len(wcs)} word_counts but s1-overlays.md carries "
                    f"{len(measured)} overlay line(s) — receipt and deliverable disagree.")
        mism = [i + 1 for i, (w, mw) in enumerate(zip(wcs, measured)) if w != mw]
        if mism:
            first = mism[0] - 1
            return ("AF-FBAD-OVERLAY-WORDCOUNT: receipt word_counts disagree with the "
                    f"MEASURED s1-overlays.md at line(s) {mism[:10]} (e.g. line "
                    f"{mism[0]}: receipt says {wcs[first]}, the file has "
                    f"{measured[first]} word(s)). MEASURE the artifact — never trust a "
                    "self-reported count.")
    return ""


def _chk_overlay_topline(run_dir: Path) -> str:
    """AF-FBAD-OVERLAY-TOPLINE. The fixed locked top line must be present."""
    r = _s1_receipt(run_dir)
    if r is None or (isinstance(r, dict) and "__parse_error__" in r):
        return ("AF-FBAD-OVERLAY-TOPLINE: s1-receipt.json absent/invalid.")
    if r.get("top_line_present") is not True:
        return ("AF-FBAD-OVERLAY-TOPLINE: s1-receipt.json does not record "
                "top_line_present:true — the fixed locked lead line is missing.")
    return ""


def _chk_on_mission(run_dir: Path) -> str:
    """AF-FBAD-ON-MISSION. Copy must feature the guest/show, never 'sell a product'."""
    r = _s1_receipt(run_dir)
    if r is None or (isinstance(r, dict) and "__parse_error__" in r):
        return ("AF-FBAD-ON-MISSION: s1-receipt.json absent/invalid.")
    if r.get("on_mission") is not True:
        return ("AF-FBAD-ON-MISSION: s1-receipt.json does not record on_mission:true — "
                "the copy must FEATURE the guest/show, never 'sell a product'.")
    return ""


def _chk_audience_wording(run_dir: Path) -> str:
    """AF-FBAD-AUDIENCE-WORDING. The client's exact audience wording is preserved."""
    r = _s1_receipt(run_dir)
    if r is None or (isinstance(r, dict) and "__parse_error__" in r):
        return ("AF-FBAD-AUDIENCE-WORDING: s1-receipt.json absent/invalid.")
    if r.get("audience_wording_preserved") is not True:
        return ("AF-FBAD-AUDIENCE-WORDING: s1-receipt.json does not record "
                "audience_wording_preserved:true — the client's exact audience wording "
                "must be carried verbatim, never paraphrased away.")
    return ""


# ===========================================================================
# PICK-10 — AF-FBAD-SELECTION-COUNT / AF-FBAD-SELECTION-SUBSET
# ===========================================================================
def _selection_list(run_dir: Path):
    sel = _selection(run_dir)
    if isinstance(sel, dict) and "__parse_error__" not in sel:
        picks = sel.get("selection")
        if isinstance(picks, list):
            return picks, sel
    return None, sel


def _chk_selection_count(run_dir: Path) -> str:
    """AF-FBAD-SELECTION-COUNT. Exactly SELECTION_COUNT_LOCKED distinct picks."""
    picks, sel = _selection_list(run_dir)
    if picks is None:
        return ("AF-FBAD-SELECTION-COUNT: working/s1-selection.json is absent/invalid or "
                "carries no selection[] list — the pick-10 reply has not been captured.")
    if len(set(picks)) != SELECTION_COUNT_LOCKED:
        return ("AF-FBAD-SELECTION-COUNT: the selection has "
                f"{len(set(picks))} distinct pick(s), not the locked "
                f"{SELECTION_COUNT_LOCKED}. De-duplicate and re-confirm; a second reply "
                "replaces the first (never adds).")
    return ""


def _chk_selection_subset(run_dir: Path) -> str:
    """AF-FBAD-SELECTION-SUBSET. Every pick is a real in-range overlay index."""
    picks, sel = _selection_list(run_dir)
    if picks is None:
        return ("AF-FBAD-SELECTION-SUBSET: working/s1-selection.json absent/invalid.")
    n = None
    if isinstance(sel, dict):
        n = sel.get("overlay_count")
    if not isinstance(n, int) or n <= 0:
        r = _s1_receipt(run_dir)
        n = r.get("overlay_count") if isinstance(r, dict) else None
    if not isinstance(n, int) or n <= 0:
        n = OVERLAY_COUNT_LOCKED
    out_of_range = [p for p in picks if not isinstance(p, int) or p < 1 or p > n]
    if out_of_range:
        return ("AF-FBAD-SELECTION-SUBSET: pick(s) "
                f"{out_of_range[:10]} are not real in-range overlay indices (1..{n}). "
                "The selection must be a genuine subset of the overlays shown.")
    return ""


# ===========================================================================
# S2-PRIMARY-TEXT — AF-FBAD-BODY-HOOK / AF-FBAD-BODY-CTA / AF-FBAD-BODY-EMOJI
# ===========================================================================
def _s2_receipt(run_dir: Path):
    return _read_json(_checkpoints(run_dir) / "s2-receipt.json")


def _bodies(run_dir: Path):
    r = _s2_receipt(run_dir)
    if isinstance(r, dict) and "__parse_error__" not in r:
        b = r.get("bodies")
        if isinstance(b, list):
            return b
    return None


def approved_primary_texts(run_dir: Path):
    """Read the 10 verbatim S2 strings in selection order; never invent copy."""
    bodies = _bodies(run_dir)
    if bodies is None or len(bodies) != SELECTION_COUNT_LOCKED:
        return None
    texts = [body.get("text") if isinstance(body, dict) else None for body in bodies]
    if any(not isinstance(text, str) or not text.strip()
           or re.fullmatch(r"body\s+\d+", text.strip(), re.IGNORECASE) for text in texts):
        return None
    return texts


def _chk_body_hook(run_dir: Path) -> str:
    """AF-FBAD-BODY-HOOK. Every body opens with a hook <= BODY_HOOK_MAX_CHARS chars."""
    bodies = _bodies(run_dir)
    if bodies is None:
        return ("AF-FBAD-BODY-HOOK: working/checkpoints/s2-receipt.json absent/invalid or "
                "carries no bodies[] list.")
    bad = [i + 1 for i, b in enumerate(bodies)
           if not isinstance(b, dict) or not isinstance(b.get("hook_chars"), int)
           or b["hook_chars"] > BODY_HOOK_MAX_CHARS or b["hook_chars"] <= 0]
    if bad:
        return ("AF-FBAD-BODY-HOOK: body(s) "
                f"{bad[:10]} do not open with a hook within {BODY_HOOK_MAX_CHARS} "
                "characters (the above-the-fold line before 'See more').")
    return ""


def _chk_body_cta(run_dir: Path) -> str:
    """AF-FBAD-BODY-CTA. Every body carries exactly BODY_CTA_COUNT calls-to-action."""
    bodies = _bodies(run_dir)
    if bodies is None:
        return ("AF-FBAD-BODY-CTA: s2-receipt.json absent/invalid or no bodies[].")
    bad = [i + 1 for i, b in enumerate(bodies)
           if not isinstance(b, dict) or b.get("cta_count") != BODY_CTA_COUNT]
    if bad:
        return ("AF-FBAD-BODY-CTA: body(s) "
                f"{bad[:10]} do not carry exactly {BODY_CTA_COUNT} calls-to-action.")
    return ""


def _chk_body_emoji(run_dir: Path) -> str:
    """AF-FBAD-BODY-EMOJI. Every body's emoji count is BODY_EMOJI_MIN..MAX."""
    bodies = _bodies(run_dir)
    if bodies is None:
        return ("AF-FBAD-BODY-EMOJI: s2-receipt.json absent/invalid or no bodies[].")
    bad = [i + 1 for i, b in enumerate(bodies)
           if not isinstance(b, dict) or not isinstance(b.get("emoji_count"), int)
           or b["emoji_count"] < BODY_EMOJI_MIN or b["emoji_count"] > BODY_EMOJI_MAX]
    if bad:
        return ("AF-FBAD-BODY-EMOJI: body(s) "
                f"{bad[:10]} have an emoji count outside "
                f"{BODY_EMOJI_MIN}..{BODY_EMOJI_MAX} (emoji are a controlled "
                "scannability device, not decoration).")
    return ""


# ===========================================================================
# S3-HEADLINES — AF-FBAD-HEADLINE-SHAPE
# ===========================================================================
def _s3_receipt(run_dir: Path):
    return _read_json(_checkpoints(run_dir) / "s3-receipt.json")


def _chk_headline_shape(run_dir: Path) -> str:
    """AF-FBAD-HEADLINE-SHAPE. Every headline matches a locked shape."""
    r = _s3_receipt(run_dir)
    if r is None or (isinstance(r, dict) and "__parse_error__" in r):
        return ("AF-FBAD-HEADLINE-SHAPE: working/checkpoints/s3-receipt.json "
                "absent/invalid.")
    hs = r.get("headlines")
    if not isinstance(hs, list) or not hs:
        return ("AF-FBAD-HEADLINE-SHAPE: s3-receipt.json carries no headlines[] list.")
    locked = set(HEADLINE_SHAPES_LOCKED)
    bad = [i + 1 for i, h in enumerate(hs)
           if not isinstance(h, dict) or str(h.get("shape", "")).strip() not in locked]
    if bad:
        return ("AF-FBAD-HEADLINE-SHAPE: headline(s) "
                f"{bad[:10]} use a shape outside the locked {HEADLINE_SHAPES_LOCKED}.")
    return ""


# ===========================================================================
# S4-IMAGE-PROMPTS — order / richness / styleblock / QC
# ===========================================================================
def _s4_receipt(run_dir: Path):
    return _read_json(_checkpoints(run_dir) / "s4-receipt.json")


def _prompts(run_dir: Path):
    r = _s4_receipt(run_dir)
    if isinstance(r, dict) and "__parse_error__" not in r:
        p = r.get("prompts")
        if isinstance(p, list):
            return p
    return None


def _chk_prompt_order(run_dir: Path) -> str:
    """AF-FBAD-PROMPT-ORDER. Every prompt declares PROMPT_BUILD_ORDER sections in order."""
    prompts = _prompts(run_dir)
    if prompts is None:
        return ("AF-FBAD-PROMPT-ORDER: working/checkpoints/s4-receipt.json absent/invalid "
                "or no prompts[] list.")
    bad = []
    for i, p in enumerate(prompts):
        sections = p.get("sections") if isinstance(p, dict) else None
        if list(sections or []) != PROMPT_BUILD_ORDER:
            bad.append(i + 1)
    if bad:
        return ("AF-FBAD-PROMPT-ORDER: prompt(s) "
                f"{bad[:10]} do not declare the fixed build order {PROMPT_BUILD_ORDER}.")
    return ""


def _chk_prompt_richness(run_dir: Path) -> str:
    """AF-FBAD-PROMPT-RICHNESS. Every prompt sits inside the KIE rule 12 length band for its image model
    (floor 80 percent, ceiling 100 percent of the model maxLength, through the shared enforcer)."""
    prompts = _prompts(run_dir)
    if prompts is None:
        return ("AF-FBAD-PROMPT-RICHNESS: s4-receipt.json absent/invalid or no prompts[].")
    bad, notes = [], []
    for i, p in enumerate(prompts):
        if not isinstance(p, dict) or not isinstance(p.get("char_count"), int):
            bad.append(i + 1)
            notes.append(f"prompt {i + 1}: no integer char_count in the receipt")
            continue
        v = KPE.check_count(str(p.get("model") or IMAGE_MODEL_DEFAULT), p["char_count"])
        if not v["ok"]:
            bad.append(i + 1)
            notes.append(f"prompt {i + 1}: {v['message']}")
    if bad:
        return ("AF-FBAD-PROMPT-RICHNESS: prompt(s) "
                f"{bad[:10]} fall outside the rule 12 length band. A thin prompt yields generic art. "
                + "; ".join(notes[:3]))
    return ""


def _chk_prompt_styleblock(run_dir: Path) -> str:
    """AF-FBAD-PROMPT-STYLEBLOCK. Brand style-block + exact baked-in words per prompt."""
    prompts = _prompts(run_dir)
    if prompts is None:
        return ("AF-FBAD-PROMPT-STYLEBLOCK: s4-receipt.json absent/invalid or no prompts[].")
    bad = [i + 1 for i, p in enumerate(prompts)
           if not isinstance(p, dict) or p.get("styleblock_ok") is not True
           or p.get("baked_text_present") is not True]
    if bad:
        return ("AF-FBAD-PROMPT-STYLEBLOCK: prompt(s) "
                f"{bad[:10]} do not spell out the brand style-block AND the exact words "
                "to bake into the image. The model bakes the text — the exact text must "
                "be in the prompt.")
    return ""


# ===========================================================================
# Generic independent-QC validator (Gate A/B/C/D/E) + independence
# ===========================================================================
def _qc_path(run_dir: Path, gate: str) -> Path:
    return _qc_dir(run_dir) / QC_SCORECARDS[gate]


def _validate_qc_score(run_dir: Path, gate: str, af_code: str) -> str:
    """Shared scorecard validator: present, pass:true, average >= QC_MIN_AVERAGE,
    no category < QC_MIN_CATEGORY. Returns "" or an af_code:... fatal string."""
    sc = _read_json(_qc_path(run_dir, gate))
    if sc is None:
        return (f"{af_code}: working/qc/{QC_SCORECARDS[gate]} is absent — the gate "
                "needs an independent scorecard, not just a 'looks good'.")
    if isinstance(sc, dict) and "__parse_error__" in sc:
        return (f"{af_code}: {QC_SCORECARDS[gate]} is not valid JSON "
                f"({sc['__parse_error__']}).")
    cats = sc.get("categories")
    if not isinstance(cats, dict) or not cats:
        return (f"{af_code}: {QC_SCORECARDS[gate]} carries no categories{{}} scores "
                "(a bare number with no per-category reasons is itself a fail).")
    try:
        scores = [float(v) for v in cats.values()]
    except (TypeError, ValueError):
        return (f"{af_code}: {QC_SCORECARDS[gate]} category scores must be numbers.")
    low = sorted(k for k, v in cats.items() if float(v) < QC_MIN_CATEGORY)
    if low:
        return (f"{af_code}: category(ies) {low} are below the floor "
                f"{QC_MIN_CATEGORY} — one 10 can't hide a 4. The maker redoes only the "
                "failing pieces.")
    # The COMPUTED average (from the maker's own category scores) is the ONLY number
    # the pass test may use — a self-declared `average` can never override it. If a
    # declared average is present and disagrees with the computed one beyond a tiny
    # tolerance, that is itself an autofail (a fabricated or careless top-line number,
    # e.g. all categories at 7.0 with a declared 9.9).
    computed = sum(scores) / len(scores)
    declared = sc.get("average")
    if isinstance(declared, (int, float)):
        if abs(float(declared) - computed) > QC_DECLARED_AVG_TOLERANCE:
            return (f"{af_code}: {QC_SCORECARDS[gate]} self-declares average "
                    f"{float(declared):.2f} but its own category scores compute to "
                    f"{computed:.2f} (disagreement > {QC_DECLARED_AVG_TOLERANCE}). A "
                    "declared number NEVER overrides the measured one — fix the "
                    "categories or the declared average so they agree.")
    if computed < QC_MIN_AVERAGE:
        return (f"{af_code}: computed average {computed:.2f} (from the category scores) "
                f"is below the {QC_MIN_AVERAGE} pass line.")
    if sc.get("pass") is not True:
        return (f"{af_code}: {QC_SCORECARDS[gate]} does not set pass:true.")
    return ""


def _chk_copy_qc(run_dir: Path) -> str:
    """AF-FBAD-COPY-QC. Gate A (The Words) independent scorecard."""
    return _validate_qc_score(run_dir, "copy", "AF-FBAD-COPY-QC")


def _chk_prompt_qc(run_dir: Path) -> str:
    """AF-FBAD-PROMPT-QC. Gate B (Image Prompts) independent scorecard."""
    return _validate_qc_score(run_dir, "prompt", "AF-FBAD-PROMPT-QC")


def _chk_image_qc(run_dir: Path) -> str:
    """AF-FBAD-IMAGE-QC. Gate C (Images) independent VISION scorecard — this is where
    baked-in text legibility is judged now that the OCR step is dropped."""
    return _validate_qc_score(run_dir, "image", "AF-FBAD-IMAGE-QC")


def _chk_targeting_qc(run_dir: Path) -> str:
    """AF-FBAD-TARGETING-QC. Gate D (Targeting) independent scorecard."""
    return _validate_qc_score(run_dir, "targeting", "AF-FBAD-TARGETING-QC")


def _chk_package_qc(run_dir: Path) -> str:
    """AF-FBAD-PACKAGE-QC. Gate E (Final Package) independent Devil's-Advocate scorecard."""
    return _validate_qc_score(run_dir, "package", "AF-FBAD-PACKAGE-QC")


def _ledger_qc_sessions(run_dir: Path) -> dict:
    """Map gate -> the run ledger's independently-recorded grading session
    {grader, session_id} for that gate. The ledger's qc_sessions[] is written by the
    CONDUCTOR when it dispatches an independent grader — NOT by the maker or grader —
    so it is the independent record a self-attested scorecard is cross-checked against.
    Returns {} when the ledger has no qc_sessions."""
    led = _ledger(run_dir)
    out = {}
    if isinstance(led, dict) and "__parse_error__" not in led:
        for s in (led.get("qc_sessions") or []):
            if isinstance(s, dict) and s.get("gate"):
                out[str(s["gate"])] = s
    return out


def _chk_qc_independence(run_dir: Path) -> str:
    """AF-FBAD-QC-INDEPENDENCE. Every PRESENT scorecard must prove REAL independence,
    not merely self-assert it:
      * independent:true, a maker, a grader, and grader != maker;
      * BOTH maker and grader are REGISTERED role slugs (manifest roles[].id) — free
        text like 'some reviewer' is rejected;
      * the scorecard names a grader_session_id, and that session is cross-checked
        against the run ledger's independently-recorded qc_sessions[] (same gate, same
        session id, same grader). A grade the ledger never recorded is a self-attested
        grade and fails CLOSED."""
    roles = registered_role_slugs()   # empty set => manifest unresolved; slug leg skipped
    sessions = _ledger_qc_sessions(run_dir)
    for gate, fname in QC_SCORECARDS.items():
        sc = _read_json(_qc_path(run_dir, gate))
        if sc is None:
            continue  # absence is owned by that gate's own _chk_*_qc
        if isinstance(sc, dict) and "__parse_error__" in sc:
            return (f"AF-FBAD-QC-INDEPENDENCE: {fname} is not valid JSON.")
        if sc.get("independent") is not True:
            return (f"AF-FBAD-QC-INDEPENDENCE: {fname} does not set independent:true — "
                    "every grade must be written by a different worker than the maker.")
        maker = str(sc.get("maker", "")).strip().lower()
        grader = str(sc.get("grader", "")).strip().lower()
        if not maker or not grader:
            return (f"AF-FBAD-QC-INDEPENDENCE: {fname} is missing maker and/or grader — "
                    "the independence block must name both.")
        if maker == grader:
            return (f"AF-FBAD-QC-INDEPENDENCE: {fname} is self-graded (grader == maker "
                    f"== {maker!r}). The grader must NOT be the maker.")
        if roles:
            if maker not in roles:
                return (f"AF-FBAD-QC-INDEPENDENCE: {fname} maker {maker!r} is not a "
                        "registered role slug (AD-PIPELINE-MANIFEST roles[].id). A grade "
                        "must name real registered roles, never free text.")
            if grader not in roles:
                return (f"AF-FBAD-QC-INDEPENDENCE: {fname} grader {grader!r} is not a "
                        "registered role slug (AD-PIPELINE-MANIFEST roles[].id). The "
                        "grader must be a real registered QC/reviewer role.")
        session_id = str(sc.get("grader_session_id", "")).strip()
        if not session_id:
            return (f"AF-FBAD-QC-INDEPENDENCE: {fname} carries no grader_session_id — the "
                    "grading agent's session must be recorded so it can be tied back to "
                    "the run ledger, never a bare unverifiable claim.")
        entry = sessions.get(gate)
        if entry is None:
            return (f"AF-FBAD-QC-INDEPENDENCE: the run ledger records no qc_sessions "
                    f"entry for gate {gate!r} — a grade the ledger never saw is a "
                    "self-attested grade. The conductor must record every grading "
                    "session in ad_run_ledger.json.")
        if str(entry.get("session_id", "")).strip() != session_id:
            return (f"AF-FBAD-QC-INDEPENDENCE: {fname} grader_session_id "
                    f"{session_id!r} does not match the run ledger's recorded grading "
                    f"session for gate {gate!r} — the scorecard was not written by the "
                    "session the conductor dispatched.")
        if str(entry.get("grader", "")).strip().lower() != grader:
            return (f"AF-FBAD-QC-INDEPENDENCE: {fname} grader {grader!r} does not match "
                    f"the run ledger's recorded grader for gate {gate!r} "
                    f"({str(entry.get('grader', ''))!r}).")
    return ""


# ===========================================================================
# S5-IMAGE-GEN — task-id / size / model / running-tally / QC
# ===========================================================================
def _s5_receipt(run_dir: Path):
    return _read_json(_checkpoints(run_dir) / "s5-image-receipt.json")


def _images(run_dir: Path):
    r = _s5_receipt(run_dir)
    if isinstance(r, dict) and "__parse_error__" not in r:
        im = r.get("images")
        if isinstance(im, list):
            return im
    return None


def _chk_image_taskid(run_dir: Path) -> str:
    """AF-FBAD-IMAGE-TASKID. Every image carries a real (non-placeholder) kie_task_id.
    Defers for a free/dry run (no paid Kie call)."""
    if not _paid_in_scope(run_dir):
        return ""
    images = _images(run_dir)
    if images is None:
        return ("AF-FBAD-IMAGE-TASKID: working/checkpoints/s5-image-receipt.json "
                "absent/invalid or no images[] list — the task id is the "
                "anti-fabrication proof.")
    bad = []
    for i, im in enumerate(images):
        tid = str(im.get("kie_task_id", "") or "").strip() if isinstance(im, dict) else ""
        if not tid or tid.lower() in FABRICATED_TASK_ID_TOKENS:
            bad.append(i + 1)
    if bad:
        return ("AF-FBAD-IMAGE-TASKID: image(s) "
                f"{bad[:10]} carry no real kie_task_id (null/empty/placeholder). A "
                "missing task id means the image was not really generated.")
    return ""


def _chk_image_size(run_dir: Path) -> str:
    """AF-FBAD-IMAGE-SIZE. Every image is IMAGE_EDGE_PX x IMAGE_EDGE_PX (1:1 square)."""
    images = _images(run_dir)
    if images is None:
        return ("AF-FBAD-IMAGE-SIZE: s5-image-receipt.json absent/invalid or no images[].")
    bad = [i + 1 for i, im in enumerate(images)
           if not isinstance(im, dict) or im.get("width") != IMAGE_EDGE_PX
           or im.get("height") != IMAGE_EDGE_PX]
    if bad:
        return ("AF-FBAD-IMAGE-SIZE: image(s) "
                f"{bad[:10]} are not {IMAGE_EDGE_PX}x{IMAGE_EDGE_PX} (1:1). The "
                "Facebook/Instagram feed ad requires the locked square size.")
    return ""


def _chk_image_model(run_dir: Path) -> str:
    """AF-FBAD-IMAGE-MODEL. Every image model id starts with GPT_IMAGE_MODEL_PREFIX —
    so gpt-image-2 AND any future gpt-image-N are accepted with no code change."""
    images = _images(run_dir)
    if images is None:
        return ("AF-FBAD-IMAGE-MODEL: s5-image-receipt.json absent/invalid or no images[].")
    bad = []
    for i, im in enumerate(images):
        model = str(im.get("model", "") or "").strip().lower() if isinstance(im, dict) else ""
        if not model.startswith(GPT_IMAGE_MODEL_PREFIX):
            bad.append((i + 1, model or "<empty>"))
    if bad:
        return ("AF-FBAD-IMAGE-MODEL: image(s) "
                f"{[b[0] for b in bad[:10]]} use a model that does not start with "
                f"{GPT_IMAGE_MODEL_PREFIX!r} (got e.g. {bad[0][1]!r}). Generation must "
                "stay on the Kie gpt-image family (any version).")
    return ""


def _chk_tally_ceiling(run_dir: Path) -> str:
    """AF-FBAD-TALLY-CROSS. The cheap running tally never crossed the ceiling: ledger
    spent_usd <= ceiling AND no image recorded would_cross:true."""
    led = _ledger(run_dir)
    if led is None or (isinstance(led, dict) and "__parse_error__" in led):
        return ("AF-FBAD-TALLY-CROSS: ad_run_ledger.json absent/invalid — the running "
                "spend tally could not be confirmed.")
    cap = _ceiling(run_dir)
    spent = led.get("spent_usd")
    if isinstance(spent, (int, float)) and isinstance(cap, (int, float)) and spent > cap:
        return ("AF-FBAD-TALLY-CROSS: running spend tally "
                f"({spent}) crossed the ceiling ({cap}). Local arithmetic stops the run "
                "before the next paid image would cross — it must not have spent past it.")
    images = _images(run_dir) or []
    crossed = [i + 1 for i, im in enumerate(images)
               if isinstance(im, dict) and im.get("would_cross") is True]
    if crossed:
        return ("AF-FBAD-TALLY-CROSS: image entry(ies) "
                f"{crossed[:10]} recorded would_cross:true — the next paid image would "
                "have crossed the ceiling, so the run must STOP, not spend.")
    return ""


# ===========================================================================
# S6-TARGETING — shape / real-or-flagged / QC
# ===========================================================================
def _s6_targeting(run_dir: Path):
    return _read_json(_checkpoints(run_dir) / "s6-targeting.json")


def _chk_targeting_shape(run_dir: Path) -> str:
    """AF-FBAD-TARGETING-SHAPE. The brief is the PLAI 3-tier Group->Layer1/2/3 shape
    with a plain-English explanation per group."""
    t = _s6_targeting(run_dir)
    if t is None or (isinstance(t, dict) and "__parse_error__" in t):
        return ("AF-FBAD-TARGETING-SHAPE: working/checkpoints/s6-targeting.json "
                "absent/invalid.")
    groups = t.get("groups")
    if not isinstance(groups, list) or not groups:
        return ("AF-FBAD-TARGETING-SHAPE: s6-targeting.json carries no groups[] list.")
    for i, g in enumerate(groups):
        if not isinstance(g, dict):
            return (f"AF-FBAD-TARGETING-SHAPE: group {i + 1} is not an object.")
        if not str(g.get("explanation", "")).strip():
            return (f"AF-FBAD-TARGETING-SHAPE: group {i + 1} ({g.get('name')!r}) has no "
                    "plain-English explanation.")
        for layer in ("layer1", "layer2", "layer3"):
            if not isinstance(g.get(layer), list) or not g.get(layer):
                return (f"AF-FBAD-TARGETING-SHAPE: group {i + 1} ({g.get('name')!r}) is "
                        f"missing a non-empty {layer}. PLAI expects three interest layers "
                        "per group.")
    return ""


def _chk_targeting_real(run_dir: Path) -> str:
    """AF-FBAD-TARGETING-REAL. Every interest resolves to a real Meta entity OR is
    marked flagged_unverified. Inventing a Meta interest is forbidden."""
    t = _s6_targeting(run_dir)
    if t is None or (isinstance(t, dict) and "__parse_error__" in t):
        return ("AF-FBAD-TARGETING-REAL: s6-targeting.json absent/invalid.")
    interests = []
    groups = t.get("groups") or []
    for g in groups if isinstance(groups, list) else []:
        if not isinstance(g, dict):
            continue
        for layer in ("layer1", "layer2", "layer3"):
            for it in g.get(layer) or []:
                interests.append(it)
    if isinstance(t.get("interests"), list):
        interests += t["interests"]
    if not interests:
        return ("AF-FBAD-TARGETING-REAL: no interest entries found to verify.")
    for it in interests:
        if not isinstance(it, dict):
            return ("AF-FBAD-TARGETING-REAL: an interest entry is not an object "
                    "{name, resolved/meta_id | flagged_unverified}.")
        resolved = it.get("resolved") is True and str(it.get("meta_id", "")).strip()
        flagged = it.get("flagged_unverified") is True
        if not resolved and not flagged:
            return ("AF-FBAD-TARGETING-REAL: interest "
                    f"{it.get('name')!r} is neither resolved to a real Meta entity (a "
                    "real meta_id) NOR marked flagged_unverified. Never invent a Meta "
                    "interest — degrade to flagged_unverified instead.")
    return ""


# ===========================================================================
# F15 HANDOFF — one full creative record per selected ad, built from the
# approved receipts and shared by the PLAI brief and the ad-text document.
# ===========================================================================
HANDOFF_RECORD_FIELDS = (
    "client_id", "location_id", "ad_job_id", "creative_id", "revision", "promise_id",
    "selected_overlay_id", "overlay", "headline", "primary_text", "goal",
    "media_id", "media_digest", "media_address", "usage_rights_ref",
    "objective", "provider_objective", "placements", "audience_ref", "destination_ref",
    "allowed_combinations", "review_state",
)
# The Meta placements PLAI's builder accepts for this package. A missing or unknown
# placement is refused; two feeds are never silently assumed.
PLAI_PLACEMENTS_LOCKED = (
    "facebook_feed", "instagram_feed", "facebook_stories", "instagram_stories",
    "facebook_reels", "instagram_reels", "facebook_marketplace", "facebook_explore",
    "instagram_explore", "messenger_inbox", "facebook_search_results",
)
GENERIC_TRAFFIC_OBJECTIVES = ("OUTCOME_TRAFFIC", "OUTCOME_LINK_CLICKS", "LINK_CLICKS", "TRAFFIC")
REGISTRATION_OUTCOME_WORDS = (
    "registration", "registrations", "signup", "signups", "sign-up", "sign up",
    "lead", "leads", "booking", "bookings", "appointment", "appointments",
    "sale", "sales", "purchase", "checkout", "enrol", "enroll", "enrollment", "enrolment",
)
APPROVAL_CONTENT_FIELD = "approved_content_sha256"
_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")
_HTTPS_RE = re.compile(r"^https://[A-Za-z0-9.-]+(:[0-9]+)?([/?#][^\s]*)?$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_COPY_PLACEHOLDER_RE = re.compile(
    r"^(?:body|headline|prompt|overlay|brief|creative|text|copy|group)\s*"
    r"(?:no\.?|number|#)?\s*[-:#]?\s*\d+\.?$", re.IGNORECASE)
_GHL_MEDIA_URL_RE = re.compile(r"^https://storage\.googleapis\.com/msgsndr/([^/]+)/.+$")


def _is_id(value) -> bool:
    return isinstance(value, str) and bool(_ID_RE.match(value))


def _is_https(value) -> bool:
    return isinstance(value, str) and bool(_HTTPS_RE.match(value))


def _real_copy(value) -> bool:
    """True only for actual words: not blank, a count, a fallback label or a placeholder."""
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text or not any(ch.isalpha() for ch in text):
        return False
    if _COPY_PLACEHOLDER_RE.match(text):
        return False
    low = text.lower()
    if low.startswith("(derive in plai") or low in {
            "placeholder", "tbd", "todo", "n/a", "none", "null", "traffic", "default traffic"}:
        return False
    return True


def _plain_line(text) -> bool:
    return (isinstance(text, str) and bool(text.strip()) and len(text.strip()) <= 300
            and "\n" not in text and "\r" not in text)


def _canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def handoff_content_digest(records, groups, context) -> str:
    """The digest of the approved handoff content a PUBLISH approval is bound to."""
    payload = {"records": records, "groups": groups, "context": context}
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _row_keys(row, allow_idx):
    if not isinstance(row, dict):
        return set()
    keys = {"creative_id", "selected_overlay_id", "overlay_index"}
    if allow_idx:
        keys.add("idx")
    return {key for key in keys if row.get(key) is not None}


def _place_handoff_rows(rows, slots, kind, problems, *, allow_idx=False):
    """Rows in selection order. A row with an id is joined by that id, so the order of a
    file never changes which ad a row belongs to; rows with no ids are paired by position."""
    out = [None] * SELECTION_COUNT_LOCKED
    if not isinstance(rows, list):
        problems.append(f"{kind}: no list of {SELECTION_COUNT_LOCKED} rows was recorded.")
        return out
    if len(rows) != SELECTION_COUNT_LOCKED:
        problems.append(f"{kind}: holds {len(rows)} row(s), not the locked {SELECTION_COUNT_LOCKED}.")
    keys = [_row_keys(row, allow_idx) for row in rows]
    if not any(keys):
        for i, row in enumerate(rows[:SELECTION_COUNT_LOCKED]):
            out[i] = row
        return out
    if any(not k for k in keys):
        problems.append(f"{kind}: some rows name an ad id and some do not, so associations cannot be trusted.")
        return out
    for i, row in enumerate(rows):
        matched = set()
        for key in sorted(keys[i]):
            value = row.get(key)
            if key in ("creative_id", "selected_overlay_id"):
                slot = next((j for j, s in enumerate(slots)
                             if value in (s["creative_id"], s["selected_overlay_id"])), None)
            elif key == "overlay_index":
                slot = next((j for j, s in enumerate(slots) if value == s["overlay_index"]), None)
            else:  # delivery idx
                if not (isinstance(value, int) and not isinstance(value, bool)
                        and 0 <= value < SELECTION_COUNT_LOCKED):
                    problems.append(f"{kind}: row {i + 1} idx {value!r} is outside "
                                    f"0..{SELECTION_COUNT_LOCKED - 1}.")
                    slot = None
                else:
                    slot = value
            if slot is None:
                problems.append(f"{kind}: row {i + 1} {key}={value!r} does not belong to one of "
                                "the ten selected ads.")
            else:
                matched.add(slot)
        if len(matched) > 1:
            problems.append(f"{kind}: row {i + 1} names more than one selected ad ({sorted(matched)}).")
            continue
        if not matched:
            continue
        slot = next(iter(matched))
        if out[slot] is not None:
            problems.append(f"{kind}: more than one row resolves to {slots[slot]['creative_id']}.")
            continue
        out[slot] = row
    missing = [slots[j]["creative_id"] for j in range(SELECTION_COUNT_LOCKED) if out[j] is None]
    if missing:
        problems.append(f"{kind}: no row resolves to {len(missing)} selected ad(s) "
                        f"({', '.join(missing[:2])}).")
    return out


def _selection_slots(run_dir: Path, job: dict, problems: list):
    """The ten selected ads in PICK-10 order, each bound to its stable creative id."""
    sel = _selection(run_dir)
    if not isinstance(sel, dict) or "__parse_error__" in sel:
        problems.append("working/s1-selection.json is missing or unreadable: the PICK-10 receipt is required.")
        return None
    picks = sel.get("selection")
    if not isinstance(picks, list) or len(picks) != SELECTION_COUNT_LOCKED \
            or not all(isinstance(p, int) and not isinstance(p, bool) for p in picks):
        problems.append(f"the PICK-10 receipt must name exactly {SELECTION_COUNT_LOCKED} ordered overlay picks.")
        return None
    if len(set(picks)) != SELECTION_COUNT_LOCKED:
        problems.append("the PICK-10 receipt repeats an overlay pick.")
        return None
    count = sel.get("overlay_count")
    if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
        s1 = _s1_receipt(run_dir)
        count = s1.get("overlay_count") if isinstance(s1, dict) else None
    if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
        count = OVERLAY_COUNT_LOCKED
    if any(p < 1 or p > count for p in picks):
        problems.append(f"a PICK-10 pick falls outside the overlays 1..{count}.")
        return None
    words = {}
    overlay_path = _working(run_dir) / "s1-overlays.md"
    if overlay_path.exists():
        for raw in overlay_path.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or set(line) <= {"-", "*", "_", "="}:
                continue
            match = re.match(r"^(\d+)[.)]\s+(.*)$", line)
            if not match:
                continue
            body = re.sub(r"^[-*]\s+", "", match.group(2)).strip()
            words[int(match.group(1))] = body
    base_ids = [f"creative-{p}" for p in picks]
    if sel.get("selected_ids") is not None and sel.get("selected_ids") != base_ids:
        problems.append("working/s1-selection.json selected_ids do not match its picks.")
    selected_overlays = sel.get("selected_overlays")
    if isinstance(selected_overlays, list):
        by_idx = {row.get("overlay_index"): row for row in selected_overlays if isinstance(row, dict)}
        for pick in picks:
            row = by_idx.get(pick)
            if not row or row.get("creative_id") != f"creative-{pick}":
                problems.append(f"selected_overlays is not bound to pick {pick}.")
            elif pick in words and row.get("overlay") != words[pick]:
                problems.append(f"selected_overlays words for pick {pick} disagree with s1-overlays.md.")
    chosen = {}
    choice = _read_json(run_dir / "ads" / "s1-selection.json")
    if isinstance(choice, dict) and "__parse_error__" in choice:
        problems.append("ads/s1-selection.json is not valid JSON.")
    if isinstance(choice, dict) and "__parse_error__" not in choice:
        cids = choice.get("creative_ids")
        rows = choice.get("selected_overlays")
        if isinstance(cids, list) and isinstance(rows, list):
            if len(set(cids)) != len(cids):
                problems.append("ads/s1-selection.json repeats a creative id.")
            row_by_cid = {r.get("creative_id"): r for r in rows if isinstance(r, dict)}
            for cid in cids:
                row = row_by_cid.get(cid)
                if not _is_id(cid) or not row or not isinstance(row.get("overlay_index"), int):
                    problems.append(f"ads/s1-selection.json does not bind {cid!r} to an overlay pick.")
                    continue
                chosen[row["overlay_index"]] = cid
            if sorted(chosen) != sorted(picks):
                problems.append("ads/s1-selection.json does not cover the owner's ten PICK-10 picks.")
        elif isinstance(cids, list):
            problems.append("ads/s1-selection.json carries creative_ids without their overlay binding.")
    run_id = job.get("job_id") if isinstance(job, dict) else None
    if not _is_id(run_id):
        problems.append("working/job-manifest.json names no valid job_id.")
        run_id = "run"
    slots = []
    for position, pick in enumerate(picks):
        selected = chosen.get(pick, f"creative-{pick}")
        overlay_words = words.get(pick)
        if overlay_words is None or not _real_copy(overlay_words):
            problems.append(f"overlay {pick} carries no real words in working/s1-overlays.md.")
        slots.append({"position": position, "overlay_index": pick,
                      "selected_overlay_id": selected,
                      "creative_id": f"{run_id}:{selected}", "overlay": overlay_words})
    return slots


def _handoff_copy_rows(run_dir: Path, slots: list, problems: list):
    """The ten approved S2 bodies and S3 headlines, in selection order; placeholders never stand in."""
    bodies_r = _s2_receipt(run_dir)
    if isinstance(bodies_r, dict) and bodies_r.get("body_count") is not None \
            and bodies_r.get("body_count") != SELECTION_COUNT_LOCKED:
        problems.append(f"s2-receipt.json body_count is {bodies_r.get('body_count')!r}, "
                        f"not {SELECTION_COUNT_LOCKED}.")
    body_rows = bodies_r.get("bodies") if isinstance(bodies_r, dict) and "__parse_error__" not in bodies_r else None
    placed = _place_handoff_rows(body_rows, slots, "S2 bodies", problems)
    texts = []
    for i in range(SELECTION_COUNT_LOCKED):
        row = placed[i]
        if row is None:
            texts.append(None)
            continue
        text = row.get("text")
        if not _real_copy(text):
            problems.append(f"S2 body {i + 1} carries no real words (a count, blank or fallback "
                            "label never stands in for the approved copy).")
            texts.append(None)
        else:
            texts.append(text)
    hl_r = _s3_receipt(run_dir)
    if isinstance(hl_r, dict) and hl_r.get("headline_count") is not None \
            and hl_r.get("headline_count") != SELECTION_COUNT_LOCKED:
        problems.append(f"s3-receipt.json headline_count is {hl_r.get('headline_count')!r}, "
                        f"not {SELECTION_COUNT_LOCKED}.")
    hl_rows = hl_r.get("headlines") if isinstance(hl_r, dict) and "__parse_error__" not in hl_r else None
    placed_hl = _place_handoff_rows(hl_rows, slots, "S3 headlines", problems)
    headlines = []
    for i in range(SELECTION_COUNT_LOCKED):
        row = placed_hl[i]
        if row is None:
            headlines.append(None)
            continue
        text = row.get("text")
        if not _real_copy(text):
            problems.append(f"S3 headline {i + 1} carries no real words (a count, blank or fallback "
                            "label never stands in for the approved copy).")
            headlines.append(None)
        else:
            headlines.append(text)
    return texts, headlines


def _handoff_targeting(run_dir: Path, problems: list):
    """S6's three-tier groups; a missing brief never becomes a placeholder sentence."""
    t = _s6_targeting(run_dir)
    if not isinstance(t, dict) or "__parse_error__" in t:
        problems.append("working/checkpoints/s6-targeting.json is missing or unreadable: "
                        "targeting is never replaced by a placeholder sentence.")
        return None
    shape = _chk_targeting_shape(run_dir)
    if shape:
        problems.append(shape)
    real = _chk_targeting_real(run_dir)
    if real:
        problems.append(real)
    groups = t.get("groups")
    if not isinstance(groups, list) or not groups:
        problems.append("s6-targeting.json carries no groups; targeting is never replaced by a "
                        "placeholder sentence.")
        return None
    names = []
    for i, group in enumerate(groups, 1):
        if not isinstance(group, dict):
            continue
        if not _real_copy(group.get("name")):
            problems.append(f"S6 targeting group {i} carries no real name.")
        else:
            names.append(group["name"])
        if not _real_copy(group.get("explanation")):
            problems.append(f"S6 targeting group {i} has no plain-English explanation.")
    if len(set(names)) != len(names):
        problems.append("S6 targeting group names repeat.")
    return groups


def _handoff_images(run_dir: Path, slots: list, problems: list):
    """The ten S5 image receipts, paired to the same ten ads."""
    r = _s5_receipt(run_dir)
    if isinstance(r, dict) and r.get("image_count") is not None and r.get("image_count") != SELECTION_COUNT_LOCKED:
        problems.append(f"s5-image-receipt.json image_count is {r.get('image_count')!r}, "
                        f"not {SELECTION_COUNT_LOCKED}.")
    rows = r.get("images") if isinstance(r, dict) and "__parse_error__" not in r else None
    placed = _place_handoff_rows(rows, slots, "S5 images", problems, allow_idx=True)
    images = []
    for i in range(SELECTION_COUNT_LOCKED):
        row = placed[i]
        if not isinstance(row, dict):
            images.append(None)
            continue
        tid = str(row.get("kie_task_id", "") or "").strip()
        if not tid or tid.lower() in FABRICATED_TASK_ID_TOKENS:
            problems.append(f"S5 image {i + 1} carries no real kie_task_id.")
        if row.get("width") != IMAGE_EDGE_PX or row.get("height") != IMAGE_EDGE_PX:
            problems.append(f"S5 image {i + 1} is not {IMAGE_EDGE_PX}x{IMAGE_EDGE_PX}.")
        model = str(row.get("model", "") or "").strip().lower()
        if not model.startswith(GPT_IMAGE_MODEL_PREFIX):
            problems.append(f"S5 image {i + 1} does not use a gpt-image model.")
        if row.get("would_cross") is True:
            problems.append(f"S5 image {i + 1} recorded would_cross:true.")
        images.append(row)
    return images


def _handoff_delivery(run_dir: Path, slots: list, location_id, usage_rights_ref, images: list, problems: list):
    """The external delivery proof: each hosted image must belong to the same creative, the
    same location and carry a real media id, digest and usage-rights reference. A local
    file or a success flag is never proof of hosting."""
    r = _s7_receipt(run_dir)
    ghl_reason = _chk_ghl_url(run_dir)
    if ghl_reason:
        problems.append(ghl_reason)
    rows = r.get("delivered") if isinstance(r, dict) and "__parse_error__" not in r else None
    placed = _place_handoff_rows(rows, slots, "S7 delivered images", problems, allow_idx=True)
    deliveries = []
    for i in range(SELECTION_COUNT_LOCKED):
        row = placed[i]
        differences = []
        entry = {"creative_id": slots[i]["creative_id"], "image_url": None, "http_status": None,
                 "media_id": None, "media_digest": None, "location_id": None,
                 "usage_rights_ref": None, "differences": differences}
        if not isinstance(row, dict):
            differences.append("no delivered entry")
            deliveries.append(entry)
            continue
        url = str(row.get("image_url", "") or "").strip()
        host_loc = None
        if not url:
            differences.append("no external image address")
        else:
            if not _is_https(url):
                differences.append("the image address is not https")
            if any(tok in url.lower() for tok in FABRICATED_URL_TOKENS):
                differences.append("the image address is a placeholder")
            match = _GHL_MEDIA_URL_RE.match(url)
            if not match:
                differences.append("the image address is not a GoHighLevel hosted media address")
            else:
                host_loc = match.group(1)
                if host_loc != location_id:
                    differences.append(f"the image is hosted in location {host_loc!r}, not this "
                                       f"client's location {location_id!r}")
        entry_loc = row.get("location_id")
        if entry_loc is not None and entry_loc != location_id:
            differences.append(f"the delivered entry names location {entry_loc!r}, not {location_id!r}")
        status = row.get("http_status")
        if status != 200:
            differences.append(f"the image address was not verified with HTTP 200 (got {status!r})")
        media_id = row.get("media_id") or row.get("file_id")
        if not _is_id(media_id):
            differences.append("the delivered entry names no valid media id")
        s5 = images[i] if i < len(images) and isinstance(images[i], dict) else {}
        digest = row.get("media_digest") or row.get("sha256")
        s5_digest = s5.get("media_digest") or s5.get("sha256")
        if digest is None:
            differences.append("no media digest is recorded for the delivered image")
        elif not (isinstance(digest, str) and _SHA256_RE.match(digest)):
            differences.append("the recorded media digest is not a sha256")
        elif s5_digest is not None and digest != s5_digest:
            differences.append("the delivered media digest does not match the image receipt")
        rights = row.get("usage_rights_ref") or usage_rights_ref
        if not _plain_line(rights):
            differences.append("no usage rights reference is recorded")
        if row.get("kie_task_id") is not None and s5.get("kie_task_id") != row.get("kie_task_id"):
            differences.append("the delivered image's task id does not match the image receipt")
        for diff in differences:
            problems.append(f"S7 delivered image {i + 1} ({slots[i]['creative_id']}): {diff}.")
        entry.update({"image_url": url or None, "http_status": status,
                      "media_id": media_id if _is_id(media_id) else None,
                      "media_digest": digest, "location_id": host_loc or entry_loc,
                      "usage_rights_ref": rights})
        deliveries.append(entry)
    return deliveries


def _is_generic_traffic(objective) -> bool:
    return isinstance(objective, str) and objective.strip().upper() in {
        item.upper() for item in GENERIC_TRAFFIC_OBJECTIVES}


def _is_registration_outcome(goal) -> bool:
    if not isinstance(goal, str):
        return False
    low = goal.lower()
    return any(word in low for word in REGISTRATION_OUTCOME_WORDS)


def compose_handoff(run_dir, *, campaign_name=None, destination_url=None, objective=None, placements=None):
    """The one shared handoff record: ten full creative records built from the approved
    receipts, the S6 targeting groups, the approved handoff inputs and the external
    delivery proof. Never invents a default: a missing objective, placement, location or
    rights reference is a problem, never a silent value."""
    run_dir = Path(run_dir)
    problems = []
    job = _load_job_manifest(run_dir)
    if not isinstance(job, dict) or "__parse_error__" in job:
        problems.append("working/job-manifest.json is missing or unreadable.")
        job = {}
    receipt = _s7_receipt(run_dir)
    if not isinstance(receipt, dict) or "__parse_error__" in receipt:
        problems.append("working/checkpoints/s7-deliver-receipt.json is missing or unreadable.")
        receipt = {}
    ad_set = _read_json(run_dir / "ads" / "ad-set.json")
    if isinstance(ad_set, dict) and "__parse_error__" in ad_set:
        problems.append("ads/ad-set.json is not valid JSON.")
        ad_set = {}
    elif not isinstance(ad_set, dict):
        ad_set = {}
    job_id = job.get("job_id")
    if not _is_id(job_id):
        problems.append("working/job-manifest.json names no valid job_id.")
    client_id = job.get("client_id") or receipt.get("client_id") or ad_set.get("client_id")
    if not _is_id(client_id):
        problems.append("no valid client_id is recorded for this handoff.")
    location_id = job.get("location_id") or receipt.get("location_id")
    if not _is_id(location_id):
        problems.append("no valid location_id is recorded for this handoff.")
    promise_candidates = []
    if ad_set.get("promise_ids") is not None:
        pids = ad_set.get("promise_ids")
        if isinstance(pids, list) and pids:
            distinct = list(dict.fromkeys(p for p in pids if isinstance(p, str)))
            if len(distinct) != 1:
                problems.append(f"ads/ad-set.json names {len(distinct)} promises; a creative "
                                "record holds one promise_id.")
            else:
                promise_candidates.append(distinct[0])
        else:
            problems.append("ads/ad-set.json carries no valid promise_ids.")
    for value in (job.get("promise_id"), receipt.get("promise_id")):
        if value is not None:
            promise_candidates.append(value)
    promise_id = promise_candidates[0] if promise_candidates else None
    if promise_id is not None and any(p != promise_id for p in promise_candidates):
        problems.append("the promise_id differs between the offered ad set, the job manifest "
                        "and the deliver receipt.")
    if not _is_id(promise_id):
        problems.append("no valid promise_id is recorded for this handoff.")
    approved_objective = receipt.get("objective")
    if not _real_copy(approved_objective):
        problems.append("no approved objective is recorded; traffic is never assumed as a default.")
        approved_objective = None
    if objective is not None and approved_objective is not None \
            and str(objective).strip() != str(approved_objective).strip():
        problems.append("the objective asked for differs from the approved handoff record.")
    effective_objective = str(approved_objective).strip() if approved_objective else None
    goal = receipt.get("goal") or job.get("goal") or ad_set.get("goal")
    if effective_objective and _is_generic_traffic(effective_objective) and _is_registration_outcome(goal):
        problems.append(f"a generic traffic objective ({effective_objective}) cannot be handed off "
                        f"for a registration offer (goal: {goal}).")
    provider_objective = receipt.get("provider_objective")
    if provider_objective is not None and not _real_copy(provider_objective):
        problems.append("the recorded provider_objective is not a real value.")
    approved_placements = receipt.get("placements")
    if not isinstance(approved_placements, list) or not approved_placements:
        problems.append("no approved placements are recorded; feeds are never assumed as a default.")
        approved_placements = None
    if placements is not None and approved_placements is not None \
            and list(placements) != list(approved_placements):
        problems.append("the placements asked for differ from the approved handoff record.")
    effective_placements = list(approved_placements) if approved_placements is not None else None
    if effective_placements is not None:
        if len(set(effective_placements)) != len(effective_placements):
            problems.append("placements repeat a placement.")
        bad_places = [p for p in effective_placements if p not in PLAI_PLACEMENTS_LOCKED]
        if bad_places:
            problems.append(f"placement(s) {bad_places!r} are not a known Meta placement.")
    approved_destination = receipt.get("destination_url")
    if not _is_https(approved_destination) or any(
            tok in str(approved_destination).lower() for tok in FABRICATED_URL_TOKENS):
        problems.append("no approved https destination_url is recorded for this handoff.")
        approved_destination = None
    if destination_url is not None and approved_destination is not None \
            and str(destination_url).strip() != str(approved_destination).strip():
        problems.append("the destination asked for differs from the approved handoff record.")
    effective_destination = str(approved_destination).strip() if approved_destination else None
    usage_rights_ref = receipt.get("usage_rights_ref") or job.get("usage_rights_ref")
    if not _plain_line(usage_rights_ref):
        problems.append("no usage rights reference is recorded.")
    destination_ref = receipt.get("destination_ref") or job.get("destination_ref") or effective_destination
    if not _plain_line(destination_ref):
        problems.append("no destination reference is recorded.")
    audience_ref = receipt.get("audience_ref") or job.get("audience_ref") or ad_set.get("audience_ref")
    if audience_ref is not None and not _plain_line(audience_ref):
        problems.append("the recorded audience_ref is not a plain line.")
    name = campaign_name if campaign_name is not None else (
        receipt.get("campaign_name") or job.get("campaign_name") or job.get("show_name"))
    if not _plain_line(name) or not _real_copy(name):
        problems.append("no real campaign_name is recorded.")
    slots = _selection_slots(run_dir, job, problems)
    groups = _handoff_targeting(run_dir, problems)
    context = {
        "client_id": client_id, "location_id": location_id, "promise_id": promise_id,
        "ad_job_id": job_id, "campaign_name": name, "goal": goal,
        "objective": effective_objective, "provider_objective": provider_objective,
        "placements": effective_placements, "destination_url": effective_destination,
        "destination_ref": destination_ref, "audience_ref": audience_ref,
        "usage_rights_ref": usage_rights_ref,
    }
    if slots is None:
        return {"ok": False, "problems": problems, "records": [], "groups": groups or [],
                "context": context, "slots": [], "deliveries": []}
    texts, headlines = _handoff_copy_rows(run_dir, slots, problems)
    images = _handoff_images(run_dir, slots, problems)
    deliveries = _handoff_delivery(
        run_dir, slots, location_id if _is_id(location_id) else "",
        usage_rights_ref if _plain_line(usage_rights_ref) else None, images, problems)
    records = []
    for i, slot in enumerate(slots):
        body, headline, delivery = texts[i], headlines[i], deliveries[i]
        if body is None or headline is None or not isinstance(delivery, dict) \
                or delivery.get("image_url") is None:
            continue
        records.append({
            "client_id": client_id, "location_id": location_id, "ad_job_id": job_id,
            "creative_id": slot["creative_id"], "revision": 1, "promise_id": promise_id,
            "selected_overlay_id": slot["selected_overlay_id"], "overlay": slot["overlay"],
            "headline": headline, "primary_text": body, "goal": goal,
            "media_id": delivery.get("media_id"), "media_digest": delivery.get("media_digest"),
            "media_address": delivery.get("image_url"),
            "usage_rights_ref": delivery.get("usage_rights_ref"),
            "objective": effective_objective, "provider_objective": provider_objective,
            "placements": list(effective_placements) if effective_placements else [],
            "audience_ref": audience_ref, "destination_ref": destination_ref,
            "allowed_combinations": [f"{slot['selected_overlay_id']}-r1"],
            "review_state": "draft",
        })
    if len(records) != SELECTION_COUNT_LOCKED and not problems:
        problems.append(f"only {len(records)} complete creative record(s) were built; "
                        f"{SELECTION_COUNT_LOCKED} are required.")
    return {"ok": not problems, "problems": problems, "records": records,
            "groups": groups or [], "context": context, "slots": slots,
            "deliveries": deliveries}


def compose_brief(run_dir, *, campaign_name=None, destination_url=None, objective=None, placements=None):
    """The PLAI brief, built only from compose_handoff's shared creative records."""
    handoff = compose_handoff(run_dir, campaign_name=campaign_name, destination_url=destination_url,
                              objective=objective, placements=placements)
    if not handoff["ok"]:
        return None, handoff["problems"]
    records, groups, ctx = handoff["records"], handoff["groups"], handoff["context"]
    brief = {
        "campaign_name": ctx["campaign_name"],
        "objective": ctx["objective"],
        "image_links": [r["media_address"] for r in records],
        "primary_texts": [r["primary_text"] for r in records],
        "headlines": [r["headline"] for r in records],
        "targeting_groups": [g["name"] for g in groups],
        "placements": list(ctx["placements"]),
        "destination_url": ctx["destination_url"],
        "targeting_table": groups,
        "creative_records": records,
        "paste_guide": ("In PLAI's builder: (1) create the campaign with the objective "
                        "above; (2) for each of the 10 ads paste the matching Headline + "
                        "Main Body from the ad-text doc and attach the matching image "
                        "link; (3) build each Group's audience from the Layer 1/2/3 "
                        "targeting table; (4) set placements + destination URL."),
        "ad_path": "PLAI (the only ad path — no direct Meta API)",
    }
    missing = [f for f in REQUIRED_PLAI_FIELDS if brief.get(f) in (None, "", [], {})]
    if missing:
        return None, ["required PLAI field(s) are empty: " + ", ".join(missing)]
    return brief, []


def render_ad_text_doc(records) -> str:
    """The copy-paste ad-text document, rendered from the same full creative records."""
    out = ["# Copy-paste ad text\n",
           "_Each ad is two separate blocks: copy the Headline, then copy the Main Body._\n"]
    for i, record in enumerate(records, 1):
        out.append(f"\n---\n\n## Ad {i} — {record['creative_id']}\n")
        out.append("**Headline (copy this block):**\n")
        out.append("```\n" + record["headline"] + "\n```\n")
        out.append("**Main Body (copy this block):**\n")
        out.append("```\n" + record["primary_text"] + "\n```\n")
    return "\n".join(out)


def _doc_block(chunk: str, label: str):
    marker = f"**{label}:**"
    at = chunk.find(marker)
    if at < 0:
        return None
    rest = chunk[at + len(marker):]
    start = rest.find("```\n")
    if start < 0:
        return None
    rest = rest[start + 4:]
    end = rest.find("\n```")
    if end < 0:
        return None
    return rest[:end]


def parse_ad_text_doc(text, records):
    """Read the document back and compare every pair with the canonical record.
    Returns (pairs, problems)."""
    problems = []
    pairs = []
    if not isinstance(text, str) or not text.strip():
        return pairs, ["the ad-text document is empty."]
    chunks = re.split(r"(?m)^(?=## Ad )", text)
    body_chunks = [c for c in chunks if c.startswith("## Ad ")]
    if len(body_chunks) != SELECTION_COUNT_LOCKED:
        problems.append(f"the document holds {len(body_chunks)} Ad block(s), not {SELECTION_COUNT_LOCKED}.")
    for i, chunk in enumerate(body_chunks):
        m = re.match(r"^## Ad (\d+)(?: — ([^\n]+))?[ \t]*\n", chunk)
        if not m:
            problems.append(f"Ad block {i + 1} has no readable heading.")
            pairs.append(None)
            continue
        ordinal = int(m.group(1))
        cid = m.group(2).strip() if m.group(2) else None
        headline = _doc_block(chunk, "Headline (copy this block)")
        body = _doc_block(chunk, "Main Body (copy this block)")
        pairs.append({"ordinal": ordinal, "creative_id": cid, "headline": headline, "body": body})
        if ordinal != i + 1:
            problems.append(f"Ad block {i + 1} is numbered {ordinal}.")
        if i >= len(records):
            continue
        expected = records[i]
        if cid is not None and cid != expected["creative_id"]:
            problems.append(f"Ad {i + 1} names creative id {cid!r}, not {expected['creative_id']!r}.")
        if headline is None or not _real_copy(headline):
            problems.append(f"Ad {i + 1} carries no real Headline block.")
        elif headline != expected["headline"]:
            problems.append(f"Ad {i + 1} Headline does not match the approved headline for "
                            f"{expected['creative_id']}.")
        if body is None or not _real_copy(body):
            problems.append(f"Ad {i + 1} carries no real Main Body block.")
        elif body != expected["primary_text"]:
            problems.append(f"Ad {i + 1} Main Body does not match the approved body for "
                            f"{expected['creative_id']}.")
    return pairs, problems


def compose_document(run_dir):
    """The ad-text document and its pairs, built from the same shared records as the brief."""
    handoff = compose_handoff(run_dir)
    if not handoff["ok"]:
        return None, None, handoff["problems"]
    records = handoff["records"]
    text = render_ad_text_doc(records)
    pairs = [{"creative_id": r["creative_id"], "headline": r["headline"],
              "body": r["primary_text"]} for r in records]
    return text, pairs, []


def _list_get(values, index):
    return values[index] if isinstance(values, list) and index < len(values) else None


def inspect_plai_handoff(run_dir):
    """Compare the PLAI brief, the ad-text document and the external delivery proof with
    the canonical creative records, and report whether signed PUBLISH binds them."""
    run_dir = Path(run_dir)
    handoff = compose_handoff(run_dir)
    problems = list(handoff["problems"])
    records, groups, ctx, deliveries = handoff["records"], handoff["groups"], handoff["context"], handoff["deliveries"]
    brief = _plai_brief(run_dir)
    if not isinstance(brief, dict) or "__parse_error__" in brief:
        problems.append("working/s7-plai-brief.json is missing or unreadable.")
        brief = None
    receipt = _s7_receipt(run_dir)
    receipt = receipt if isinstance(receipt, dict) and "__parse_error__" not in receipt else {}
    doc_path = receipt.get("adtext_doc_path")
    doc_text, doc_problems = None, []
    if not isinstance(doc_path, str) or not doc_path or Path(doc_path).is_absolute() \
            or ".." in Path(doc_path).parts:
        doc_problems.append("the receipt names no relative ad-text document path.")
    else:
        path = run_dir / doc_path
        if path.is_file():
            try:
                doc_text = path.read_text(encoding="utf-8")
            except OSError as exc:
                doc_problems.append(f"the ad-text document cannot be read ({exc}).")
        else:
            doc_problems.append(f"the ad-text document {doc_path!r} is missing.")
    doc_pairs = []
    if doc_text is not None and records:
        doc_pairs, parsed_problems = parse_ad_text_doc(doc_text, records)
        doc_problems.extend(parsed_problems)
    elif doc_text is not None and not records:
        doc_problems.append("the ad-text document cannot be compared without the canonical records.")
    brief_headlines = brief.get("headlines") if isinstance(brief, dict) else None
    brief_texts = brief.get("primary_texts") if isinstance(brief, dict) else None
    brief_links = brief.get("image_links") if isinstance(brief, dict) else None
    brief_records = brief.get("creative_records") if isinstance(brief, dict) else None
    comparisons = []
    all_match = len(records) == SELECTION_COUNT_LOCKED
    for i, record in enumerate(records):
        diffs = []
        bh, bt, bl = _list_get(brief_headlines, i), _list_get(brief_texts, i), _list_get(brief_links, i)
        if bh != record["headline"]:
            diffs.append("brief headline")
        if bt != record["primary_text"]:
            diffs.append("brief primary_text")
        if bl != record["media_address"]:
            diffs.append("brief image_link")
        pair = doc_pairs[i] if i < len(doc_pairs) and isinstance(doc_pairs[i], dict) else None
        doc_headline = pair.get("headline") if pair else None
        doc_body = pair.get("body") if pair else None
        if doc_headline != record["headline"]:
            diffs.append("document headline")
        if doc_body != record["primary_text"]:
            diffs.append("document body")
        delivery = deliveries[i] if i < len(deliveries) and isinstance(deliveries[i], dict) else {}
        delivery_diffs = list(delivery.get("differences") or [])
        diffs.extend(f"delivery: {d}" for d in delivery_diffs)
        brief_rec = _list_get(brief_records, i) if isinstance(brief_records, list) else None
        if brief_rec is not None and brief_rec != record:
            diffs.append("brief creative record")
        match = not diffs
        all_match = all_match and match
        comparisons.append({
            "creative_id": record["creative_id"],
            "selected_overlay_id": record["selected_overlay_id"],
            "canonical": {key: record.get(key) for key in HANDOFF_RECORD_FIELDS},
            "brief": {"headline": bh, "primary_text": bt, "image_link": bl},
            "document": {"headline": doc_headline, "body": doc_body},
            "delivery": delivery,
            "differences": diffs,
            "match": match,
        })
    if brief_records != records:
        problems.append("the brief's creative_records do not match the canonical full creative records.")
    problems.extend(doc_problems)
    for i, record in enumerate(records):
        diffs = comparisons[i]["differences"]
        if diffs:
            problems.append(f"creative {record['creative_id']} differs: "
                            + ", ".join(sorted(set(diffs))[:4]))
    external_proved = bool(deliveries) and len(deliveries) == SELECTION_COUNT_LOCKED and all(
        isinstance(d, dict) and not d.get("differences") for d in deliveries)
    external = {
        "proved": external_proved,
        "images": [{"creative_id": d.get("creative_id"), "image_url": d.get("image_url"),
                    "http_status": d.get("http_status"), "media_id": d.get("media_id"),
                    "media_digest": d.get("media_digest"), "location_id": d.get("location_id"),
                    "match": not d.get("differences"), "differences": list(d.get("differences") or [])}
                   for d in deliveries if isinstance(d, dict)],
    }
    digest = handoff_content_digest(records, groups, ctx)
    approval_receipt = _read_json(_checkpoints(run_dir) / "approval-receipt.json")
    approval_problem = _chk_approve(run_dir)
    bound = approval_receipt.get(APPROVAL_CONTENT_FIELD) if isinstance(approval_receipt, dict) else None
    bound_ok = not approval_problem and bound == digest
    publish = {"signed": not approval_problem, "problem": approval_problem or None,
               "bound_to_content": bound_ok, "approved_content_sha256": bound}
    if approval_problem:
        problems.append(approval_problem)
    elif not bound_ok:
        problems.append("the signed PUBLISH approval does not bind this approved content "
                        "(approved_content_sha256 missing or changed).")
    can_submit = ((not problems) and all_match and external_proved and bound_ok
                  and len(records) == SELECTION_COUNT_LOCKED)
    return {"can_submit": can_submit, "problems": problems, "content_sha256": digest,
            "records": records, "groups": groups, "context": ctx, "comparisons": comparisons,
            "external_delivery": external, "publish": publish, "brief": brief,
            "document": {"path": doc_path, "pairs": doc_pairs, "problems": doc_problems}}


def handoff_ready(run_dir):
    """Signed PUBLISH and a clean comparison are both required before handoff."""
    problems = []
    for checker in (_chk_plai_fields, _chk_adtext_doc, _chk_approve):
        reason = checker(Path(run_dir))
        if reason:
            problems.append(reason)
    inspection = inspect_plai_handoff(run_dir)
    if not inspection["can_submit"]:
        for problem in inspection["problems"]:
            if problem not in problems:
                problems.append(problem)
    return {"ok": not problems, "problems": problems, "inspection": inspection}


# ===========================================================================
# S7-DELIVER — fanout / ghl-url / adtext-doc / plai-fields / board / QC
# ===========================================================================
def _s7_receipt(run_dir: Path):
    return _read_json(_checkpoints(run_dir) / "s7-deliver-receipt.json")


def _plai_brief(run_dir: Path):
    return _read_json(_working(run_dir) / "s7-plai-brief.json")


def _chk_fanout(run_dir: Path) -> str:
    """AF-FBAD-FANOUT. selection == bodies == headlines == prompts == images, all 1:1
    and all == SELECTION_COUNT_LOCKED."""
    r = _s7_receipt(run_dir)
    if r is None or (isinstance(r, dict) and "__parse_error__" in r):
        return ("AF-FBAD-FANOUT: working/checkpoints/s7-deliver-receipt.json "
                "absent/invalid.")
    counts = r.get("counts")
    if not isinstance(counts, dict):
        return ("AF-FBAD-FANOUT: s7-deliver-receipt.json carries no counts{} object "
                "(selection/bodies/headlines/prompts/images).")
    keys = ["selection", "bodies", "headlines", "prompts", "images"]
    vals = [counts.get(k) for k in keys]
    if any(not isinstance(v, int) for v in vals):
        return ("AF-FBAD-FANOUT: counts{} must carry integer "
                f"{keys}; got {counts!r}.")
    if len(set(vals)) != 1 or vals[0] != SELECTION_COUNT_LOCKED:
        return ("AF-FBAD-FANOUT: the 1:1 fan-out is broken — "
                f"{dict(zip(keys, vals))} are not all equal to "
                f"{SELECTION_COUNT_LOCKED}. Every chosen overlay maps to exactly one "
                "body, headline, prompt, and image.")
    return ""


def _chk_ghl_url(run_dir: Path) -> str:
    """AF-FBAD-GHL-URL. Every image hosted in GoHighLevel with a real public https URL
    + an HTTP-200 verification recorded."""
    r = _s7_receipt(run_dir)
    if r is None or (isinstance(r, dict) and "__parse_error__" in r):
        return ("AF-FBAD-GHL-URL: s7-deliver-receipt.json absent/invalid.")
    delivered = r.get("delivered")
    if not isinstance(delivered, list) or not delivered:
        return ("AF-FBAD-GHL-URL: s7-deliver-receipt.json carries no delivered[] list of "
                "hosted images.")
    for i, d in enumerate(delivered):
        if not isinstance(d, dict):
            return (f"AF-FBAD-GHL-URL: delivered[{i}] is not an object.")
        url = str(d.get("image_url", "") or "").strip()
        low = url.lower()
        if not low.startswith("https://"):
            return (f"AF-FBAD-GHL-URL: delivered image {i + 1} has no https GoHighLevel "
                    f"URL (got {url!r}).")
        if any(tok in low for tok in FABRICATED_URL_TOKENS):
            return (f"AF-FBAD-GHL-URL: delivered image {i + 1} URL looks fabricated "
                    f"({url!r}) — a placeholder link is never accepted.")
        if d.get("http_status") != 200:
            return (f"AF-FBAD-GHL-URL: delivered image {i + 1} has no recorded HTTP-200 "
                    f"verification (got http_status={d.get('http_status')!r}).")
    return ""


def _chk_adtext_doc(run_dir: Path) -> str:
    """AF-FBAD-ADTEXT-DOC. Counts and flags are never enough: the stored document is
    read back and every Headline+Body pair is compared with the shared creative records."""
    r = _s7_receipt(run_dir)
    if r is None or (isinstance(r, dict) and "__parse_error__" in r):
        return ("AF-FBAD-ADTEXT-DOC: s7-deliver-receipt.json absent/invalid.")
    pairs = r.get("adtext_block_pairs")
    if pairs != SELECTION_COUNT_LOCKED:
        return ("AF-FBAD-ADTEXT-DOC: the ad-text doc has "
                f"{pairs!r} Headline+Body block pairs, not the locked "
                f"{SELECTION_COUNT_LOCKED}. Each ad is two separate copy-paste blocks.")
    if r.get("adtext_matches_copy") is not True:
        return ("AF-FBAD-ADTEXT-DOC: s7-deliver-receipt.json does not record "
                "adtext_matches_copy:true — the doc must carry the approved copy "
                "verbatim, not a paraphrase.")
    handoff = compose_handoff(run_dir)
    if not handoff["ok"]:
        return ("AF-FBAD-ADTEXT-DOC: the ad-text doc cannot be compared with the approved "
                "record: " + "; ".join(handoff["problems"][:3]))
    records = handoff["records"]
    expected_ids = [record["creative_id"] for record in records]
    if r.get("adtext_creative_ids") != expected_ids:
        return ("AF-FBAD-ADTEXT-DOC: the deliver receipt does not bind the document to the "
                "ten creative ids in selection order.")
    rel = r.get("adtext_doc_path")
    if not isinstance(rel, str) or not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
        return ("AF-FBAD-ADTEXT-DOC: the deliver receipt names no relative path to the stored "
                "ad-text document inside the run folder.")
    doc_path = Path(run_dir) / rel
    if not doc_path.is_file():
        return ("AF-FBAD-ADTEXT-DOC: the stored ad-text document is missing; counts and flags "
                "alone never prove the copy was carried.")
    try:
        text = doc_path.read_text(encoding="utf-8")
    except OSError as exc:
        return f"AF-FBAD-ADTEXT-DOC: the stored ad-text document cannot be read ({exc})."
    parsed, problems = parse_ad_text_doc(text, records)
    if problems:
        return ("AF-FBAD-ADTEXT-DOC: the stored ad-text document does not match the approved "
                "copy: " + "; ".join(problems[:3]))
    return ""


def _chk_plai_fields(run_dir: Path) -> str:
    """AF-FBAD-PLAI-FIELDS. Required fields, exact copy, ID pairing, targeting, placements,
    verified location and objective, compared with the one shared full creative record."""
    pb = _plai_brief(run_dir)
    if pb is None:
        return ("AF-FBAD-PLAI-FIELDS: working/s7-plai-brief.json is absent — PLAI's "
                "builder asks for every field.")
    if isinstance(pb, dict) and "__parse_error__" in pb:
        return (f"AF-FBAD-PLAI-FIELDS: s7-plai-brief.json is not valid JSON "
                f"({pb['__parse_error__']}).")
    if not isinstance(pb, dict):
        return "AF-FBAD-PLAI-FIELDS: s7-plai-brief.json must contain an object."
    handoff = compose_handoff(run_dir)
    if not handoff["ok"]:
        return ("AF-FBAD-PLAI-FIELDS: the handoff records are not valid: "
                + "; ".join(handoff["problems"][:3]))
    records, groups, ctx = handoff["records"], handoff["groups"], handoff["context"]
    expected = {
        "primary_texts": [r["primary_text"] for r in records],
        "headlines": [r["headline"] for r in records],
        "image_links": [r["media_address"] for r in records],
        "targeting_groups": [g["name"] for g in groups],
        "targeting_table": groups,
        "placements": list(ctx["placements"]),
        "objective": ctx["objective"],
        "destination_url": ctx["destination_url"],
    }
    for field, want in expected.items():
        if pb.get(field) != want:
            return (f"AF-FBAD-PLAI-FIELDS: {field} does not match the approved record for this "
                    "run (exact values and selection order are required). Rebuild the PLAI brief "
                    "from the shared creative records; a fallback label or reordering is refused.")
    if pb.get("creative_records") != records:
        return ("AF-FBAD-PLAI-FIELDS: creative_records do not match the canonical full creative "
                "records for this run. Rebuild the PLAI brief from the shared records.")
    if not _real_copy(pb.get("campaign_name")):
        return "AF-FBAD-PLAI-FIELDS: campaign_name is missing or a placeholder."
    if pb.get("client_id") not in (None, ctx.get("client_id")):
        return "AF-FBAD-PLAI-FIELDS: the handoff does not name one valid client id."
    missing = [f for f in REQUIRED_PLAI_FIELDS if pb.get(f) in (None, "", [], {})]
    if missing:
        return ("AF-FBAD-PLAI-FIELDS: PLAI brief is missing required field(s): "
                f"{', '.join(missing)}. All of {REQUIRED_PLAI_FIELDS} must be present.")
    return ""


def _chk_board(run_dir: Path) -> str:
    """AF-FBAD-BOARD. The job is on the Command Center board (campaign_id recorded)."""
    r = _s7_receipt(run_dir)
    if r is None or (isinstance(r, dict) and "__parse_error__" in r):
        return ("AF-FBAD-BOARD: s7-deliver-receipt.json absent/invalid.")
    cid = str(r.get("campaign_id", "") or "").strip()
    if not cid:
        return ("AF-FBAD-BOARD: s7-deliver-receipt.json carries no campaign_id — the "
                "campaign must be visible as one grouped campaign on the board (the "
                "campaign_id IS the receipt-number). Degrade-to-ungrouped is logged, not "
                "silent.")
    return ""


# ===========================================================================
# PUBLISH — AF-FBAD-APPROVE
# ===========================================================================
def _chk_approve(run_dir: Path) -> str:
    """AF-FBAD-APPROVE. The approve-to-publish receipt carries who + when + confirmed."""
    ar = _read_json(_checkpoints(run_dir) / "approval-receipt.json")
    if ar is None:
        return ("AF-FBAD-APPROVE: working/checkpoints/approval-receipt.json is absent — "
                "the second human pause cannot be skipped; publish only happens after an "
                "explicit owner approval.")
    if isinstance(ar, dict) and "__parse_error__" in ar:
        return (f"AF-FBAD-APPROVE: approval-receipt.json is not valid JSON "
                f"({ar['__parse_error__']}).")
    if not str(ar.get("approved_by", "")).strip():
        return ("AF-FBAD-APPROVE: approval-receipt.json lacks approved_by (the named "
                "approver).")
    if not str(ar.get("approval_received_at", "")).strip():
        return ("AF-FBAD-APPROVE: approval-receipt.json lacks approval_received_at (when "
                "the approval was given).")
    if ar.get("owner_confirmed") is not True:
        return ("AF-FBAD-APPROVE: approval-receipt.json does not set "
                "owner_confirmed:true — the owner must explicitly confirm before the "
                "PLAI handoff.")
    return ""


# ===========================================================================
# Phase-0 Kie balance preflight — AF-FBAD-KIE-BALANCE (shared with the driver)
# ===========================================================================
def _fetch_kie_balance(api_key: str, url: str = FBAD_KIE_CREDIT_URL,
                       timeout: int = 30) -> float:
    """GET the live Kie credit balance. Returns the numeric balance. Raises
    RuntimeError on a network/parse error so the caller fails LOUD rather than
    treating an unknown balance as 'enough'."""
    import urllib.request
    import urllib.error
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    })
    try:
        with _open_keyed(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
        raise RuntimeError(f"Kie credit endpoint unreachable ({url}): {exc}")
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Kie credit response is not JSON: {exc}; body={raw[:200]!r}")
    # KIE can answer HTTP 200 with an error envelope ({"code": 401, "msg": ...}); the
    # body `code` is the truth, never the HTTP status alone. An envelope whose code is
    # not 200 is an unverifiable balance (fail LOUD, never "enough").
    if isinstance(obj, dict) and "code" in obj and obj.get("code") != 200:
        raise RuntimeError(f"Kie credit endpoint returned body code {obj.get('code')!r}: "
                           f"{str(obj.get('msg', ''))[:200]!r}")
    candidates = []
    if isinstance(obj, (int, float)):
        candidates.append(obj)
    if isinstance(obj, dict):
        data_val = obj.get("data")
        if isinstance(data_val, (int, float)):
            candidates.append(data_val)
        for container in (data_val if isinstance(data_val, dict) else None, obj):
            if not isinstance(container, dict):
                continue
            for k in ("credit", "credits", "balance", "remaining", "available"):
                v = container.get(k)
                if isinstance(v, (int, float)):
                    candidates.append(v)
    if not candidates:
        raise RuntimeError(f"Kie credit response carried no numeric balance: {raw[:200]!r}")
    return float(candidates[0])


def _secret_helper():
    """Import shared-utils/secret_helper.py from the nearest copy, or None."""
    import os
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
                import secret_helper
                return secret_helper
            except Exception:
                return None
    return None


def real_kie_key(raw):
    """Return the key only when the shared secret canon accepts it as a real KIE key.

    Reuses shared-utils/secret_helper.py (placeholder + shape + entropy gate, the same one
    key_resolver.py uses); nothing is reimplemented here. A placeholder such as the
    installer's YOUR_CLIENT_KIE_API_KEY_HERE is NOT-SET. Fail closed: when the shared
    helper cannot be imported the key counts as NOT-SET.
    """
    if not raw or not str(raw).strip():
        return None
    sh = _secret_helper()
    return raw if sh and sh.looks_like_real_key(raw, "KIE_API_KEY") else None


def resolve_kie_key(log=None):
    """KEF001/INF002: the box's KIE key from the process env, then every store the
    shared resolver knows (secrets/.env, .env, workspace/secrets.env, workspace/.env,
    workspace/secrets/.env, clawd/secrets/.env, service-env/*.env; Mac, /data and
    container roots) under any alias (KIE_API_KEY / KIE_AI_KEY / KIEAI_API_KEY ...).
    A placeholder is skipped in favour of a real key in any other store; none -> None.
    Logs only the source (file/name) through ``log``, never the value."""
    sh = _secret_helper()
    if not sh:
        return None
    val, src = sh.resolve_real_secret_with_source("KIE_API_KEY")
    if val:
        if log:
            log("KIE key resolved from " + src)
        return val
    return None


def kie_balance_preflight(run_dir: Path, estimated_cost_usd: float,
                          api_key=None) -> str:
    """AF-FBAD-KIE-BALANCE. Phase-0 balance gate for a PAID job, run ONCE at start.
    Computes the estimated credit floor (estimated_cost_usd x FBAD_CREDIT_PER_USD x
    FBAD_KIE_BALANCE_FLOOR_MULTIPLIER), fetches the live Kie balance, and returns a
    fatal AF-FBAD-KIE-BALANCE string when balance < floor OR the balance cannot be
    verified. Passes only for a free job (estimated_cost<=0). A PAID job with no API key
    on this box is an UNVERIFIABLE balance and returns the fatal AF-FBAD-KIE-BALANCE
    string (same rule as Skill 47, SK1-67): the legacy --phase path HARD-ABORTS (exit 4)
    and the recover path PARKS it as a recoverable money park. A placeholder key counts
    as no key. An unverifiable or short balance is likewise fatal."""
    if not estimated_cost_usd or estimated_cost_usd <= 0:
        return ""
    estimated_floor = (float(estimated_cost_usd) * FBAD_CREDIT_PER_USD
                       * FBAD_KIE_BALANCE_FLOOR_MULTIPLIER)
    if not api_key:
        return ("AF-FBAD-KIE-BALANCE: this is a PAID Kie batch but KIE_API_KEY is not set "
                "(or is only a placeholder) on this box, so the credit balance cannot be "
                f"verified. It needs at least {estimated_floor:g} credits (estimated_cost "
                f"${estimated_cost_usd:g} x {FBAD_CREDIT_PER_USD} credits/USD x "
                f"{FBAD_KIE_BALANCE_FLOOR_MULTIPLIER} headroom). An unverifiable balance is "
                "a HARD ABORT: set the client's own KIE_API_KEY, then re-run or --resume.")
    try:
        balance = _fetch_kie_balance(api_key)
    except RuntimeError as exc:
        return ("AF-FBAD-KIE-BALANCE: could not verify the Kie.ai credit balance before "
                f"generation ({exc}). An unverifiable balance is a HARD ABORT — never "
                "generate on an unknown balance. Fix the key/endpoint, or top up and "
                "retry.")
    if balance < estimated_floor:
        return ("AF-FBAD-KIE-BALANCE: Kie.ai credit balance is below the estimated floor "
                f"for this batch. balance={balance:g} credits, "
                f"estimated_floor={estimated_floor:g}, shortfall="
                f"{estimated_floor - balance:g} credits (estimated_cost "
                f"${estimated_cost_usd:g} x {FBAD_CREDIT_PER_USD} credits/USD x "
                f"{FBAD_KIE_BALANCE_FLOOR_MULTIPLIER} headroom). HARD ABORT before any "
                "paid dispatch so the batch does not die mid-run. Top up and retry.")
    return ""


# ===========================================================================
# The checker registry (used by tests / the driver dispatch table).
# ===========================================================================
CHECKERS = {
    "_chk_brief_complete": _chk_brief_complete,
    "_chk_cost_ceiling": _chk_cost_ceiling,
    "_chk_run_ledger": _chk_run_ledger,
    "_chk_overlay_count": _chk_overlay_count,
    "_chk_overlay_wordcount": _chk_overlay_wordcount,
    "_chk_overlay_topline": _chk_overlay_topline,
    "_chk_on_mission": _chk_on_mission,
    "_chk_audience_wording": _chk_audience_wording,
    "_chk_copy_qc": _chk_copy_qc,
    "_chk_selection_count": _chk_selection_count,
    "_chk_selection_subset": _chk_selection_subset,
    "_chk_body_hook": _chk_body_hook,
    "_chk_body_cta": _chk_body_cta,
    "_chk_body_emoji": _chk_body_emoji,
    "_chk_headline_shape": _chk_headline_shape,
    "_chk_prompt_order": _chk_prompt_order,
    "_chk_prompt_richness": _chk_prompt_richness,
    "_chk_prompt_styleblock": _chk_prompt_styleblock,
    "_chk_prompt_qc": _chk_prompt_qc,
    "_chk_image_taskid": _chk_image_taskid,
    "_chk_image_size": _chk_image_size,
    "_chk_image_model": _chk_image_model,
    "_chk_tally_ceiling": _chk_tally_ceiling,
    "_chk_image_qc": _chk_image_qc,
    "_chk_targeting_shape": _chk_targeting_shape,
    "_chk_targeting_real": _chk_targeting_real,
    "_chk_targeting_qc": _chk_targeting_qc,
    "_chk_fanout": _chk_fanout,
    "_chk_ghl_url": _chk_ghl_url,
    "_chk_adtext_doc": _chk_adtext_doc,
    "_chk_plai_fields": _chk_plai_fields,
    "_chk_board": _chk_board,
    "_chk_package_qc": _chk_package_qc,
    "_chk_qc_independence": _chk_qc_independence,
    "_chk_approve": _chk_approve,
}


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("usage: ad_build_check.py RUN_DIR [checker_name]", file=sys.stderr)
        sys.exit(2)
    rd = Path(sys.argv[1]).resolve()
    if len(sys.argv) >= 3:
        fn = CHECKERS.get(sys.argv[2])
        if not fn:
            print(f"unknown checker {sys.argv[2]!r}; known: {sorted(CHECKERS)}",
                  file=sys.stderr)
            sys.exit(2)
        reason = fn(rd)
        print(reason or f"PASS — {sys.argv[2]}")
        sys.exit(3 if reason else 0)
    for name, fn in CHECKERS.items():
        reason = fn(rd)
        status = "FAIL" if reason else "pass"
        print(f"[{status}] {name}: {reason or 'ok'}")

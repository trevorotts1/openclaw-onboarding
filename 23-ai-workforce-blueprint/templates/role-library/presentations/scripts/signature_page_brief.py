from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional


class BriefError(RuntimeError):
    """A fail-closed brief failure (message names the refusing gate)."""


SIGNATURE_SKILLS = (
    ("71-blackceo-signature-page", "sales", "pages/sales.html"),
    ("79-signature-order-form", "checkout", "pages/checkout.html"),
    ("82-signature-thank-you", "thank_you", "pages/thank-you.html"),
)
SIGNATURE_SKILL_PAGES = {skill: page for skill, page, _out in SIGNATURE_SKILLS}
SIGNATURE_SKILL_OUTPUTS = {skill: out for skill, _page, out in SIGNATURE_SKILLS}
SIGNATURE_BRIEF_SCHEMA = "signature-page-brief"
SIGNATURE_BRIEF_VERSION = "1.0"
SIGNATURE_WORK_REL = Path("working") / "skills"
SIGNATURE_BRIEF_NAME = "page-brief.json"


def _read_json(p: Path) -> dict:
    try:
        data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except Exception:  # noqa: BLE001
        return {}
    return data if isinstance(data, dict) else {}


def _is_sha256(v: Any) -> bool:
    return isinstance(v, str) and len(v) == 64 and \
        all(c in "0123456789abcdef" for c in v.lower())


def validate_signature_page_brief(brief: Any, skill: Optional[str] = None) -> List[str]:
    """Return validation errors (empty == valid). A brief that fails is never handed over."""
    errs: List[str] = []
    if not isinstance(brief, dict):
        return ["the page brief is not a JSON object"]
    if brief.get("schema") != SIGNATURE_BRIEF_SCHEMA:
        errs.append("the page brief schema is not the one I know")
    if brief.get("schema_version") != SIGNATURE_BRIEF_VERSION:
        errs.append("the page brief version is not the one I know")
    named = brief.get("skill")
    if named not in SIGNATURE_SKILL_PAGES:
        errs.append("the page brief names no Signature skill I know")
    else:
        if skill is not None and named != skill:
            errs.append("this page brief was written for a different skill")
        if brief.get("page") != SIGNATURE_SKILL_PAGES[named]:
            errs.append("the page brief names the wrong page for this skill")
        if brief.get("output") != SIGNATURE_SKILL_OUTPUTS[named]:
            errs.append("the page brief names the wrong output for this skill")
    for key in ("run_id", "deck_slug", "title"):
        if not str(brief.get(key) or "").strip():
            errs.append("the page brief is missing %s" % key)
    offer = brief.get("offer") if isinstance(brief.get("offer"), dict) else {}
    if not str(offer.get("name") or "").strip():
        errs.append("the page brief is missing the offer name")
    audience_topic = brief.get("audience_topic")
    if not isinstance(audience_topic, dict):
        errs.append("the page brief is missing who it is for and what it is about")
    if not isinstance(brief.get("brand"), dict):
        errs.append("the page brief brand block is not in the shape I know")
    page_set = brief.get("page_set") if isinstance(brief.get("page_set"), dict) else {}
    if page_set.get("shared_funnel") is not True:
        errs.append("the page brief must keep one funnel for the run")
    if not isinstance(page_set.get("pages_elected"), list) or not page_set.get("pages_elected"):
        errs.append("the page brief names no pages")
    publish = brief.get("publish") if isinstance(brief.get("publish"), dict) else {}
    if publish.get("draft_first") is not True or publish.get("may_publish") is not False:
        errs.append("the page brief must install as drafts and never publish")
    prov = brief.get("provenance") if isinstance(brief.get("provenance"), dict) else {}
    if prov.get("run_id") != brief.get("run_id"):
        errs.append("the page brief provenance names a different run")
    arts = prov.get("source_artifacts")
    if not isinstance(arts, list) or not arts:
        errs.append("the page brief names no source files")
    else:
        for item in arts:
            if (not isinstance(item, dict) or not str(item.get("path") or "").strip()
                    or str(item.get("path")).startswith("/") or not _is_sha256(item.get("sha256"))):
                errs.append("the page brief carries a source file I cannot trust")
                break
    return errs


def read_skill_page_brief(work_dir, skill: Optional[str] = None) -> Dict[str, Any]:
    """Read the run's page brief from a skill work folder (or the run folder that holds it)."""
    if skill is not None and skill not in SIGNATURE_SKILL_PAGES:
        raise BriefError("that page brief belongs to a different skill")
    base = Path(work_dir)
    candidates = [base / SIGNATURE_BRIEF_NAME]
    if skill is not None:
        candidates.append(base / SIGNATURE_WORK_REL / skill / SIGNATURE_BRIEF_NAME)
    else:
        candidates.extend(base / SIGNATURE_WORK_REL / s / SIGNATURE_BRIEF_NAME for s in SIGNATURE_SKILL_PAGES)
    path = next((item for item in candidates if item.is_file()), None)
    if path is None:
        raise BriefError("the run's page brief is not in this work folder yet")
    data = _read_json(path)
    if not data:
        raise BriefError("the run's page brief could not be read")
    errors = validate_signature_page_brief(data, skill=skill)
    if errors:
        raise BriefError("the run's page brief is not in the shape I know")
    return data

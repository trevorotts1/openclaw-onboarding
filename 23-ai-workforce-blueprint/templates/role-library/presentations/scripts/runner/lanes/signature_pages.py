"""The Signature brief hand-off lane (M16, R35): one local unit, once offer and outline exist.

When this run asked for pages and Signature pages is the picked kind, the brief goes into the
work folders of Skills 71, 79 and 82 by itself. With simple pages picked, or the hand-off not
live, no brief is written. This costs nothing and publishes nothing, and a failed hand-off is
saved in plain words: it never keeps the run from ending done. No program in those skills makes
a finished page from the brief alone, so the run keeps making its simple pages.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict

try:
    from runner.unit_api import Unit
except ImportError:  # loaded as a bare file with the scripts folder on the path
    from unit_api import Unit  # type: ignore

_SCRIPTS = Path(__file__).resolve().parents[2]
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import page_brief  # noqa: E402

PAGE_LANES = ("sales_page", "checkout_page", "vsl_page")
FAILED_WORDS = "I could not get your Signature page brief ready. Your simple pages are still being made."


def units(run_dir, asked):
    """The one hand-off unit, on the first page lane this run asked for."""
    wanted = [lane for lane in PAGE_LANES if lane in (asked or ())]
    if not wanted:
        return []
    return [Unit("signature_brief/handoff", wanted[0], "local", "pages/signature-brief.json",
                 _handoff, needs=("plan/outline", "plan/offer"))]


def _handoff(given):
    try:
        result = page_brief.hand_off_signature_pages(given.run_dir)
        payload: Dict[str, Any] = {"status": result["status"], "written": result["written"],
                                   "briefs": result["briefs"], "notes": []}
    except Exception:  # noqa: BLE001 -- a failed hand-off is told plainly and never fails the run
        try:
            explicit = page_brief.signature_pages_choice(given.run_dir).get("explicit", True)
        except Exception:  # noqa: BLE001 -- an unreadable choice keeps the old plain telling
            explicit = True
        # Never tell a person a Signature brief failed when Signature was only the
        # recommended default: they never picked that kind, so it stays simple pages.
        payload = ({"status": "failed", "written": [], "briefs": [], "notes": [FAILED_WORDS]}
                   if explicit else
                   {"status": "simple_pages", "written": [], "briefs": [], "notes": []})
    return given.save(json.dumps(payload, indent=1, ensure_ascii=False) + "\n")

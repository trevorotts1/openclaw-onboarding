#!/usr/bin/env python3
"""
build_plai_brief.py — assemble the PLAI-ready handoff package (net-new).

PLAI is the ONLY ad path (no direct Meta API). This builds `working/s7-plai-brief.json`
from the same full creative records the ad-text document uses (ad_build_check's
compose_handoff): the ten reviewed primary texts, headlines, exact overlay words,
hosted image links, S6 targeting groups, approved objective, placements and
destination. Nothing is defaulted or filled with a placeholder: a missing headline,
body, targeting group, objective, placement, location or external delivery proof
refuses the build. `_chk_plai_fields` compares every value back with those records.

`--handoff` is the separate PLAI handoff: it refuses unless signed PUBLISH binds the
exact approved content, then writes `working/s7-plai-handoff.json`. `--inspect` prints
the comparison of the brief, the ad-text document and the external delivery proof
against the canonical full creative records.

CLI:
    python3 build_plai_brief.py --run-dir DIR [--campaign-name "..."]
        [--destination-url "https://..."] [--objective OUTCOME] [--placements P ...]
        [--handoff] [--inspect]
"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ad_build_check as abc  # for compose_brief / handoff_ready / receipt readers


def _write_atomic(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=f".{path.name}-", delete=False) as tmp:
        tmp_path = Path(tmp.name)
        try:
            json.dump(payload, tmp, indent=2, ensure_ascii=False)
            tmp.close()
            os.replace(tmp_path, path)
        finally:
            tmp_path.unlink(missing_ok=True)


def build(run_dir: Path, campaign_name=None, destination_url=None, objective=None,
          placements=None):
    """Build the brief from the shared full creative records. A failed rebuild removes a
    previous ready-looking brief so stale copy can never pass the gate."""
    run_dir = Path(run_dir)
    brief, problems = abc.compose_brief(
        run_dir, campaign_name=campaign_name, destination_url=destination_url,
        objective=objective, placements=placements)
    p = run_dir / "working" / "s7-plai-brief.json"
    if problems or brief is None:
        p.unlink(missing_ok=True)
        return {"_problems": list(problems or ["no brief could be built"]),
                "_missing_required_fields": [], "image_links": []}
    missing = [f for f in abc.REQUIRED_PLAI_FIELDS if brief.get(f) in (None, "", [], {})]
    if missing:
        p.unlink(missing_ok=True)
        return {"_problems": ["required PLAI field(s) are empty: " + ", ".join(missing)],
                "_missing_required_fields": missing, "image_links": []}
    _write_atomic(p, brief)
    return {**brief, "_problems": [], "_missing_required_fields": []}


def handoff(run_dir: Path):
    """Hand the approved package to PLAI. Requires signed PUBLISH bound to this exact
    approved content, a clean comparison with the canonical records and external
    delivery proof, and both the brief and the ad-text document."""
    run_dir = Path(run_dir)
    out_path = run_dir / "working" / "s7-plai-handoff.json"
    ready = abc.handoff_ready(run_dir)
    if not ready["ok"]:
        out_path.unlink(missing_ok=True)
        return {"handoff": False, "problems": ready["problems"]}
    inspection = ready["inspection"]
    approval = abc._read_json(abc._checkpoints(run_dir) / "approval-receipt.json") or {}
    payload = {
        "handoff": "plai",
        "content_sha256": inspection["content_sha256"],
        "signed_publish": {
            "approved_by": approval.get("approved_by"),
            "approval_received_at": approval.get("approval_received_at"),
            "owner_confirmed": approval.get("owner_confirmed"),
            "approved_content_sha256": approval.get(abc.APPROVAL_CONTENT_FIELD),
        },
        "creative_records": inspection["records"],
        "targeting_groups": inspection["groups"],
        "objective": inspection["context"]["objective"],
        "placements": inspection["context"]["placements"],
        "destination_url": inspection["context"]["destination_url"],
        "external_delivery": inspection["external_delivery"],
        "brief_file": "working/s7-plai-brief.json",
    }
    _write_atomic(out_path, payload)
    return {"handoff": True, "path": "working/s7-plai-handoff.json",
            "content_sha256": inspection["content_sha256"]}


def main():
    ap = argparse.ArgumentParser(description="Assemble the PLAI-ready brief from the shared creative records.")
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--campaign-name", default=None)
    ap.add_argument("--destination-url", default=None)
    ap.add_argument("--objective", default=None)
    ap.add_argument("--placements", nargs="*", default=None)
    ap.add_argument("--handoff", action="store_true",
                    help="hand the approved package to PLAI (needs signed PUBLISH)")
    ap.add_argument("--inspect", action="store_true",
                    help="print the comparison with the canonical records and delivery proof")
    args = ap.parse_args()
    run_dir = Path(args.run_dir).resolve()
    if args.inspect:
        print(json.dumps(abc.inspect_plai_handoff(run_dir), indent=2, ensure_ascii=False))
        return 0
    if args.handoff:
        out = handoff(run_dir)
        print(json.dumps(out, indent=2))
        if not out.get("handoff"):
            for problem in out.get("problems") or []:
                print(f"AF-FBAD-PLAI-FIELDS: {problem}", file=sys.stderr)
            return 1
        return 0
    brief = build(run_dir, args.campaign_name, args.destination_url, args.objective,
                  args.placements)
    problems = brief.get("_problems") or []
    missing = brief.get("_missing_required_fields") or []
    print(json.dumps({"required_present": not problems and not missing,
                      "missing": missing, "problems": problems,
                      "image_links": len(brief.get("image_links") or [])}, indent=2))
    if problems or missing:
        for problem in problems or ["missing required PLAI field(s): " + ", ".join(missing)]:
            print(f"AF-FBAD-PLAI-FIELDS: {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

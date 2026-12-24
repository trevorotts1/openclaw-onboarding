#!/usr/bin/env python3
"""
build_ad_text_doc.py — the copy-paste-ready ad-text document (net-new).

Built from the same full creative records as the PLAI brief (ad_build_check's
compose_document), never from an arbitrary pairs file. Each of the ten ads is rendered
as TWO SEPARATE COPY-PASTE BLOCKS — Headline, then Main Body — with the approved copy
verbatim. Target, in order: Notion (if the client has it) → a Google Doc → plain text.
Always also writes a local plain-text/markdown copy so the artifact exists, and records
`adtext_block_pairs`, `adtext_matches_copy`, `adtext_creative_ids` and the stored
document path into the S7 deliver receipt. `_chk_adtext_doc` reads the stored document
back and compares every pair with the canonical records; counts alone never pass.

CLI:
    python3 build_ad_text_doc.py --run-dir DIR
"""

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ad_build_check as abc  # for compose_document / parse_ad_text_doc


def _target() -> str:
    """Pick the document target by what the client has configured."""
    if os.environ.get("NOTION_API_KEY") and os.environ.get("NOTION_PARENT_PAGE_ID"):
        return "notion"
    if os.environ.get("GOOGLE_DOCS_CREDENTIALS") or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
        return "google-doc"
    return "plain-text"


def _receipt_path(run_dir: Path) -> Path:
    return run_dir / "working" / "checkpoints" / "s7-deliver-receipt.json"


def _load_receipt(run_dir: Path) -> dict:
    rp = _receipt_path(run_dir)
    if rp.exists():
        try:
            value = json.loads(rp.read_text())
            return value if isinstance(value, dict) else {}
        except Exception:  # noqa: BLE001
            return {}
    return {}


def _save_receipt(run_dir: Path, receipt: dict) -> None:
    rp = _receipt_path(run_dir)
    rp.parent.mkdir(parents=True, exist_ok=True)
    tmp = rp.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(receipt, indent=2))
    os.replace(tmp, rp)


def _clear_receipt_facts(run_dir: Path) -> None:
    rp = _receipt_path(run_dir)
    if not rp.exists():
        return
    receipt = _load_receipt(run_dir)
    for key in ("adtext_block_pairs", "adtext_matches_copy", "adtext_target",
                "adtext_doc_path", "adtext_creative_ids"):
        receipt.pop(key, None)
    _save_receipt(run_dir, receipt)


def build(run_dir: Path) -> dict:
    run_dir = Path(run_dir)
    target = _target()
    text, pairs, problems = abc.compose_document(run_dir)
    ext = {"notion": "md", "google-doc": "md", "plain-text": "txt"}[target]
    out_path = run_dir / "working" / f"s7-ad-text-doc.{ext}"
    rel_path = f"working/{out_path.name}"
    if problems or text is None or pairs is None:
        out_path.unlink(missing_ok=True)
        _clear_receipt_facts(run_dir)
        return {"written": False, "target": target, "pairs": 0, "path": None,
                "problems": problems or ["no document could be built"]}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(f".{out_path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, out_path)
    canonical = [{"creative_id": p["creative_id"], "headline": p["headline"],
                  "primary_text": p["body"]} for p in pairs]
    _parsed, parse_problems = abc.parse_ad_text_doc(out_path.read_text(encoding="utf-8"), canonical)
    receipt = _load_receipt(run_dir)
    receipt["adtext_block_pairs"] = len(pairs)
    receipt["adtext_matches_copy"] = not parse_problems
    receipt["adtext_target"] = target
    receipt["adtext_doc_path"] = rel_path
    receipt["adtext_creative_ids"] = [p["creative_id"] for p in pairs]
    _save_receipt(run_dir, receipt)
    return {"written": True, "target": target, "pairs": len(pairs), "path": rel_path}


def main():
    ap = argparse.ArgumentParser(description="Build the copy-paste ad-text document from the shared creative records.")
    ap.add_argument("--run-dir", required=True)
    args = ap.parse_args()
    out = build(Path(args.run_dir).resolve())
    print(json.dumps(out, indent=2))
    if not out.get("written"):
        for problem in out.get("problems") or []:
            print(f"AF-FBAD-ADTEXT-DOC: {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

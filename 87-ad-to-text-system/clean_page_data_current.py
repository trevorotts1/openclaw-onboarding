#!/usr/bin/env python3
"""Clean one live page-data answer into Skill 87's recorded baseline (field names, masked ids only).

Usage: python3 clean_page_data_current.py <page-data.json> <page-data-current.json>

Keeps the eight page keys, takes the Custom CSS box text out of the page stylesheet once, masks the
page's own ids with crm.native._own_ids_masked, then blanks every other leaf except inside pageStyles,
popups and popupsList.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from crm.native import _PAGE_DATA, _check_page_styles, _own_ids_masked


def _blank(value):
    if isinstance(value, dict):
        return {key: _blank(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_blank(item) for item in value]
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return 0
    if isinstance(value, str):
        return ""
    return value


def clean(raw):
    if not isinstance(raw, dict) or not _PAGE_DATA <= set(raw):
        raise SystemExit("Not a live page-data answer: the eight page keys are missing")
    box = _check_page_styles(raw)
    page = {key: raw[key] for key in raw if key in _PAGE_DATA}
    if box:
        page["pageStyles"] = page["pageStyles"].replace(box, "", 1)
    inner = page["general"].get("general") if isinstance(page.get("general"), dict) else None
    if isinstance(inner, dict) and "pageStyles" in inner:
        inner["pageStyles"] = ""
    masked = _own_ids_masked(page)
    keep = ("pageStyles", "popups", "popupsList")
    return {key: value if key in keep else _blank(value) for key, value in masked.items()}


if __name__ == "__main__":
    source, target = Path(sys.argv[1]), Path(sys.argv[2])
    target.write_text(json.dumps(clean(json.loads(source.read_text())), indent=2))

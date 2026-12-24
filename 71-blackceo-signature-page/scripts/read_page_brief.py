#!/usr/bin/env python3
"""Read the run's page brief for Skill 71 from the run's work folder.

The presentation runner hands one page brief to each Signature skill under
<run>/working/skills/<skill>/page-brief.json. The shared reader and the shape
check live in the presentations scripts' signature_page_brief.py.

Usage:
  python3 scripts/read_page_brief.py <run_dir or work_dir>
Exit 0 printed the brief as JSON; 2 no usable brief in this work folder.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SKILL = "71-blackceo-signature-page"


def _shared():
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "23-ai-workforce-blueprint/templates/role-library/presentations/scripts"
        if (candidate / "signature_page_brief.py").is_file():
            if str(candidate) not in sys.path:
                sys.path.insert(0, str(candidate))
            break
    import signature_page_brief
    return signature_page_brief


def read_page_brief(work_dir):
    """The run's page brief from this skill's work folder, or the run folder holding it."""
    return _shared().read_skill_page_brief(work_dir, skill=SKILL)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read the run's page brief for Skill 71.")
    parser.add_argument("work_dir", help="the run folder or this skill's work folder")
    args = parser.parse_args(argv)
    shared = _shared()
    try:
        brief = read_page_brief(Path(args.work_dir))
    except (shared.BriefError, ImportError):
        print("The run's page brief is not in this work folder yet.", file=sys.stderr)
        return 2
    print(json.dumps(brief, indent=2, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Assemble one design system 2 page from its run: a thin caller of the shared assembler (D13).

  python3 scripts/assemble_page.py <run_dir> [--answers FILE]

Writes, all from one build (shared-utils/signature_launch/design/assemble.py):

  responsive-html/index.html          the responsive page
  responsive-html/page.txt            the paste-ready text Skill 6 installs, in code blocks
  final-mockups/mockup.html           the mockup page (the same build's page)
  responsive-html/design-record.json  layout, direction, token version, section list and hashes

It runs only for design system 2. With design system 1 (or no design_system in intake.json) it
prints REFUSED and exits 1, writing nothing and changing nothing. A missing copy block, picture
slot or other input refuses the same way, naming what is missing; no file is written.

Exit codes: 0 wrote the page, 1 refused (nothing written), 2 the shared assembler is not beside
this skill or the run folder could not be written.
"""
import argparse
import importlib.util
import sys
from pathlib import Path


def assembler_path():
    """The shared assembler in this repository tree (onboarding, or the 999 copy)."""
    for base in Path(__file__).resolve().parents:
        candidate = base / "shared-utils" / "signature_launch" / "design" / "assemble.py"
        if candidate.is_file():
            return candidate
    return None


def load_assembler(path):
    spec = importlib.util.spec_from_file_location("sl_assemble_page_assembler", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv=None):
    parser = argparse.ArgumentParser(description="Assemble a design system 2 page from one run.")
    parser.add_argument("run_dir", type=Path)
    # Accepted, not offered: the client's last layout belongs in intake.json, and a flag may only repeat it.
    parser.add_argument("--last-layout", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--answers", type=Path, default=None,
                        help="the client's answers file, when intake.json does not name it")
    args = parser.parse_args(argv)
    path = assembler_path()
    if path is None:
        print("ERROR: the shared page assembler (shared-utils/signature_launch/design/assemble.py) "
              "was not found beside this skill", file=sys.stderr)
        return 2
    try:
        assemble = load_assembler(path)
    except Exception as exc:
        print("ERROR: the shared page assembler could not be loaded: %s" % exc, file=sys.stderr)
        return 2
    try:
        built = assemble.assemble(args.run_dir, last_layout=args.last_layout, answers=args.answers)
    except assemble.BuildError as exc:
        print("REFUSED: %s" % exc)
        return 1
    try:
        assemble.write(args.run_dir, built)
    except OSError as exc:
        print("FAILED: could not write the page: %s" % exc)
        return 2
    record = built["design_record"]
    print("wrote %s: layout %s, direction %s, %d sections, %d bytes"
          % (record["file"], record["layout"], record["direction"], len(record["sections"]),
             len(built["files"][record["file"]].encode("utf-8"))))
    return 0


if __name__ == "__main__":
    sys.exit(main())

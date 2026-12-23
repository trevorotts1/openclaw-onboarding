#!/usr/bin/env python3
"""Build Version B of a page as one named idea (D15), a thin caller of the shared builder.

  python3 scripts/build_version_b.py <run_dir> --idea B0 --reason "..." \
      --number-to-move registration [options]

A request names exactly one idea (B0 to B8): `--idea` may be given once only. It is refused
with no idea or two ideas. The second page is built from the run folder by
shared-utils/signature_launch/design/version_b/version_b.py; answers come from the page's own
approved copy, conversion plan, layout and image map, never from a model.

Idea inputs:
  --copy FILE                 JSON {section: {block: approved words}} (B0)
  --form-headline TEXT        the form headline (B0)
  --approved-copy FILE        the second-angle approved copy, one approved line per file line
  --hero-block ID             another hero section from the library (B1)
  --picture ID / --picture-entry FILE / --picture-approval-id ID / --allow-paid   (B2)
  --claim TEXT                the second opening claim (B3)
  --button-label TEXT         a second approved button label (B4)
  --offer-line TEXT ...       approved offer strip lines when the strip turns on (B5)
  --layout ID                 another layout of the ten (B7)
  --proof FILE / --proof-allowed [--after-section ID]   (B8)
  --changes FILE              a JSON request fragment or changes object
  --checks FILE               JSON {"a": ..., "b": ...} measured reports and look receipts
  --design-system 2           the design system; 1 is refused
  --page-key ID / --from-revision N   recorded on the result

Writes into the run folder: responsive-html/index.html, responsive-html/page.txt,
responsive-html/paste-ready.html, responsive-html/design-record.json, final-mockups/mockup.html,
version-b.json, version-b-diff.json, and Version B's copy manifest, public copy, conversion
plan and image map.

Exit codes: 0 built, 1 refused (nothing written), 2 the shared builder or a file could not be read.
"""
import argparse
import importlib.util
import json
import sys
from pathlib import Path

CHANGE_FLAGS = ("copy", "form_headline", "hero_block", "picture", "picture_entry", "picture_approval_id",
                "claim", "opening_claim", "button_label", "button_labels", "offer_lines", "layout",
                "proof", "proof_allowed", "after_section")
REQUEST_WORDS = ("idea", "ideas", "reason", "number_to_move", "changes", "approved_copy", "checks",
                 "design_system", "page_key", "from_revision", "allow_paid")


def builder_path():
    """The shared Version B builder in this repository tree (onboarding, or the 999 copy)."""
    for base in Path(__file__).resolve().parents:
        candidate = base / "shared-utils" / "signature_launch" / "design" / "version_b" / "version_b.py"
        if candidate.is_file():
            return candidate
    return None


def load_builder(path):
    spec = importlib.util.spec_from_file_location("sl_build_version_b_shared", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_json(path, what):
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read {what} ({Path(path).name}): {exc}")
    if not isinstance(doc, dict):
        raise ValueError(f"{what} is not a JSON object")
    return doc


def _approved_lines(path):
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read approved copy ({Path(path).name}): {exc}")
    return [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def request_from_args(args):
    request = {}
    if args.idea:
        request["ideas"] = list(args.idea)
    for flag, key in (("reason", "reason"), ("number_to_move", "number_to_move"),
                      ("page_key", "page_key"), ("from_revision", "from_revision"),
                      ("design_system", "design_system"), ("picture_approval_id", "picture_approval_id")):
        value = getattr(args, flag)
        if value is not None:
            request[key] = value
    if args.allow_paid:
        request["allow_paid"] = True
    if args.changes:
        doc = _load_json(args.changes, "changes file")
        if any(key in doc for key in REQUEST_WORDS) or not (set(doc) & set(CHANGE_FLAGS)):
            merged = dict(doc)
            merged.update(request)
            request = merged
        else:
            request["changes"] = doc
    changes = dict(request.get("changes") or {})
    if args.copy:
        changes["copy"] = _load_json(args.copy, "copy file")
    for flag, key in (("form_headline", "form_headline"), ("hero_block", "hero_block"),
                      ("claim", "claim"), ("button_label", "button_label"), ("layout", "layout"),
                      ("picture", "picture"), ("after_section", "after_section")):
        value = getattr(args, flag)
        if value is not None:
            changes[key] = value
    if args.offer_line:
        changes["offer_lines"] = list(args.offer_line)
    if args.picture_entry:
        changes["picture_entry"] = _load_json(args.picture_entry, "picture entry")
    if args.proof:
        changes["proof"] = _load_json(args.proof, "proof record")
    if args.proof_allowed:
        changes["proof_allowed"] = True
    if args.approved_copy:
        request["approved_copy"] = _approved_lines(args.approved_copy)
    if args.checks:
        request["checks"] = _load_json(args.checks, "checks file")
    if changes:
        request["changes"] = changes
    return request


def parser():
    p = argparse.ArgumentParser(description="Build Version B of a design system 2 page as one named idea.")
    p.add_argument("run_dir", type=Path)
    p.add_argument("--idea", action="append", default=[], help="one idea B0 to B8; a second is refused")
    p.add_argument("--reason", default=None, help="one sentence saying why this idea is tested")
    p.add_argument("--number-to-move", dest="number_to_move", default=None, help="the one number it should move")
    p.add_argument("--page-key", dest="page_key", default=None)
    p.add_argument("--from-revision", dest="from_revision", type=int, default=None)
    p.add_argument("--design-system", dest="design_system", default=None)
    p.add_argument("--allow-paid", dest="allow_paid", action="store_true")
    p.add_argument("--picture-approval-id", dest="picture_approval_id", default=None)
    p.add_argument("--changes", default=None)
    p.add_argument("--approved-copy", dest="approved_copy", default=None)
    p.add_argument("--copy", default=None)
    p.add_argument("--form-headline", dest="form_headline", default=None)
    p.add_argument("--hero-block", dest="hero_block", default=None)
    p.add_argument("--claim", default=None)
    p.add_argument("--button-label", dest="button_label", default=None)
    p.add_argument("--offer-line", dest="offer_line", action="append", default=[])
    p.add_argument("--layout", default=None)
    p.add_argument("--picture", default=None)
    p.add_argument("--picture-entry", dest="picture_entry", default=None)
    p.add_argument("--proof", default=None)
    p.add_argument("--proof-allowed", dest="proof_allowed", action="store_true")
    p.add_argument("--after-section", dest="after_section", default=None)
    p.add_argument("--checks", default=None)
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    path = builder_path()
    if path is None:
        print("ERROR: the shared Version B builder (shared-utils/signature_launch/design/version_b/version_b.py) "
              "was not found beside this skill", file=sys.stderr)
        return 2
    if args.design_system is not None and str(args.design_system) != "2":
        print("REFUSED: design system 1: the Version B builder runs only for design system 2")
        return 1
    try:
        request = request_from_args(args)
    except ValueError as exc:
        print(f"REFUSED: {exc}")
        return 1
    try:
        builder = load_builder(path)
    except Exception as exc:
        print("ERROR: the shared Version B builder could not be loaded: %s" % exc, file=sys.stderr)
        return 2
    try:
        result = builder.build_version_b(args.run_dir, request)
    except builder.VersionBError as exc:
        print(f"REFUSED: {exc}")
        return 1
    except OSError as exc:
        print(f"FAILED: could not write the page: {exc}")
        return 2
    print("wrote %s: idea %s, %d files written, changed: %s"
          % (builder.VERSION_B_FILE, result["idea"], len(result["files"]),
             ", ".join(result["diff"]["changed"])))
    if result["offered"]:
        print("OFFERED: version A and version B passed the same measured checks and the same look")
    else:
        print("NOT OFFERED: " + "; ".join(result["offer"]["reasons"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())

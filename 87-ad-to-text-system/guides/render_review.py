#!/usr/bin/env python3
"""Make a self-contained local review page beside the staged guide files."""
import argparse
import json
import os
from pathlib import Path

from guide_pipeline import EXPECTED, file_digest, read_json, scripts
from guide_readiness import Invalid, validate_pre_release


def media_root(root, configured=None):
    """Resolve private guide media inside the portable project's private tree."""
    raw = Path(configured) if configured else root / "private/guide-media"
    if not raw.is_absolute() or raw.is_symlink():
        raise ValueError("Use an absolute private media directory")
    resolved = raw.resolve(strict=True)
    if not resolved.is_dir() or not resolved.is_relative_to(root / "private"):
        raise ValueError("Use media under the private portable project")
    return resolved


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pre_release", type=Path)
    args = parser.parse_args()
    root = Path(os.environ["ROOT"]).resolve(strict=True)
    folder = args.pre_release.resolve(strict=True)
    media = media_root(root, os.environ.get("ATS_GUIDE_MEDIA_ROOT"))
    if root.stat().st_dev == Path("/").stat().st_dev or args.pre_release.is_symlink() or not folder.is_relative_to(media):
        parser.exit(1, "Use the pre-release directory under private media on the portable drive.\n")
    manifest_path = folder / "pre-release.json"
    manifest = read_json(manifest_path)
    review = read_json(folder / "review.json")
    if manifest["schema"] != "ad-to-text.guide-pre-release.v1" or set(review["clips"]) != set(EXPECTED):
        parser.exit(1, "Use the complete pending guide assembly.\n")
    try:
        validate_pre_release(folder)
    except Invalid as exc:
        parser.exit(1, "Use the complete pending guide assembly. " + str(exc) + "\n")
    library = scripts()
    clips = [dict(id=clip, title=library[clip]["title"], transcript=(folder / f"{clip}.txt").read_text(encoding="utf-8"),
                  presenterSeconds=manifest["clips"][clip]["production"]["presenterSeconds"])
             for clip in EXPECTED]
    data = json.dumps(dict(review=review, clips=clips, preReleaseSha256=file_digest(manifest_path)),
                      ensure_ascii=False).replace("<", "\\u003c")
    template = Path(__file__).with_name("review_page.html").read_text(encoding="utf-8")
    with (folder / "review.html").open("x", encoding="utf-8") as output:
        output.write(template.replace("__PRIVATE_REVIEW_DATA__", data))


if __name__ == "__main__":
    main()

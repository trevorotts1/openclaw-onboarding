#!/usr/bin/env python3
"""Presentation engine pin parity: the generated copies must hold the bytes
their PARITY-MANIFEST.json records, and the manifest's pin must be the one
Onboarding main currently carries for the files it lists.

DEC8 WS13-a (SPEC-DEC8-ADDENDUM Part B, row D4). The audit proved the
Command Center's `presentation_job/PARITY-MANIFEST.json` still records
`generated_at 2026-11-16` and pins Onboarding `5263f7967` (2026-11-09), so
its `persona-selector-v2.py` (163,897 bytes) is not the file Onboarding main
carries (184,996 bytes). Measured at build time: 999's vendored copy under
`.claude/skills/signature-presentation/` ALREADY holds main's bytes, so only
the Command Center is behind; the 999 comparison is here so that stays true.
The fix is to re-run the existing sync tool from current Onboarding main,
never to hand-edit the copy.

This script is the check the ticket asks for: it FAILS when a copy's hash
differs from the hash the manifest records, and it FAILS when the manifest's
pin no longer matches Onboarding main for the files the manifest lists (the
"stale pin" case that let the drift survive). It never writes anything.

Usage:
  check-presentation-engine-pin-parity.py --command-center DIR
                                          --onboarding DIR
                                          [--nine DIR]
                                          [--json PATH]

  DIR points at a checkout root:
    --command-center  the blackceo-command-center checkout
    --onboarding      the openclaw-onboarding checkout
    --nine            a 999-setup checkout (optional; adds the 999 copy)

Exit codes: 0 every copy matches its manifest and the pin is main's,
1 a copy differs or the pin is stale, 2 usage or config error (a manifest
that cannot be read is a gate that has not run, never a pass).

No network: every comparison is between bytes on disk and git objects in
the named checkout.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

MANIFEST_REL = "presentation_job/PARITY-MANIFEST.json"
# 999 vendors the presentation tree under this root; the engine package
# sits at scripts/presentation_job/ inside it.
NINE_ENGINE_REL = ".claude/skills/signature-presentation/scripts/presentation_job"
EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2


def die(msg: str) -> "NoReturn":  # type: ignore[name-defined]
    print(f"presentation-engine-pin-parity: {msg}", file=sys.stderr)
    raise SystemExit(EXIT_USAGE)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args],
                          capture_output=True, text=True)


def load_manifest(cc: Path) -> dict:
    path = cc / MANIFEST_REL
    if not path.is_file():
        die(f"{path} does not exist (nothing to check; run the sync first)")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        die(f"{path} is unreadable: {exc}")
    if not isinstance(manifest, dict):
        die(f"{path} is not a manifest (top-level {type(manifest).__name__})")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        die(f"{path} is not a manifest (files: {type(files).__name__}, want a non-empty list)")
    for i, rec in enumerate(files):
        if not isinstance(rec, dict):
            die(f"{path} is not a manifest (files[{i}] is {type(rec).__name__})")
        missing = [k for k in ("path", "git_blob_sha", "sha256", "bytes")
                   if k not in rec]
        if missing:
            die(f"{path} is not a manifest (files[{i}] missing {', '.join(missing)})")
    pin = manifest.get("canonical_commit")
    if not isinstance(pin, str) or not re.fullmatch(r"[0-9a-f]{40}", pin):
        die(f"{path}: canonical_commit {pin!r} is not a full 40-hex commit SHA")
    return manifest


def check_copy(manifest: dict, root: Path, label: str) -> "list[str]":
    """Every file the manifest lists must be present with its recorded sha256."""
    problems: list[str] = []
    for rec in manifest["files"]:
        p = root / rec["path"]
        if not p.is_file():
            problems.append(f"MISSING {label}:{rec['path']} (listed in PARITY-MANIFEST)")
            continue
        data = p.read_bytes()
        if len(data) != rec["bytes"]:
            problems.append(f"SIZE {label}:{rec['path']}: {len(data)} != {rec['bytes']}")
        got = sha256_bytes(data)
        if got != rec["sha256"]:
            problems.append(f"HASH {label}:{rec['path']}: {got[:16]} != "
                            f"{rec['sha256'][:16]} (manifest, pin {manifest['canonical_commit'][:9]})")
    return problems


def manifest_commit_present(onb: Path, pin: str) -> bool:
    r = git(onb, "cat-file", "-e", f"{pin}^{{commit}}")
    return r.returncode == 0


def main_sha256_map(onb: Path, pkg: str, paths: "list[str]") -> "dict[str, str | None]":
    """sha256 of each package file as Onboarding main holds it (None = absent).

    One `git cat-file --batch` for the whole list. The map is what the 999
    copy and the pin are both judged against: 999 vendors the package from
    Onboarding main, so main -- never the Command Center's pin -- is the
    reference for 999.
    """
    query = "".join(f"origin/main:{pkg}/{p}\n" for p in paths).encode("utf-8")
    r = subprocess.run(["git", "-C", str(onb), "cat-file", "--batch"],
                       input=query, capture_output=True)
    if r.returncode != 0:
        die(f"git cat-file --batch failed in {onb}: "
            f"{(r.stderr or b'').decode('utf-8', 'replace').strip()[:200]}")
    out = r.stdout
    result: dict[str, str | None] = {}
    pos = 0
    for p in paths:
        nl = out.find(b"\n", pos)
        if nl < 0:
            die(f"git cat-file --batch ended early at {p}")
        header = out[pos:nl].decode("utf-8", "replace")
        pos = nl + 1
        parts = header.split()
        if len(parts) == 2 and parts[1] == "missing":
            result[p] = None
            continue
        if len(parts) != 3 or parts[1] != "blob":
            die(f"git cat-file --batch answered {header!r} for {p}")
        size = int(parts[2])
        result[p] = sha256_bytes(out[pos:pos + size])
        pos += size + 1  # content, then the batch's trailing newline
    return result


def check_copy_vs_main(main_sha: "dict[str, str | None]", root: Path,
                       label: str) -> "list[str]":
    """Every package file must equal Onboarding main's bytes."""
    problems: list[str] = []
    for rel, want in sorted(main_sha.items()):
        p = root / rel
        if want is None:
            problems.append(f"MISSING {label}:{rel}: not on Onboarding main")
            continue
        if not p.is_file():
            problems.append(f"MISSING {label}:{rel} (present on Onboarding main)")
            continue
        got = sha256_file(p)
        if got != want:
            problems.append(f"HASH {label}:{rel}: {got[:16]} != "
                            f"{want[:16]} (Onboarding main)")
    return problems


def blob_map(onb: Path, rev: str, pkg: str,
             paths: "list[str]") -> "dict[str, str | None]":
    """git blob SHA of each package file at `rev` (None = absent at that rev)."""
    query = "".join(f"{rev}:{pkg}/{p}\n" for p in paths)
    r = subprocess.run(["git", "-C", str(onb), "cat-file",
                        "--batch-check=%(objectname)"],
                       input=query, capture_output=True, text=True)
    if r.returncode != 0:
        die(f"git cat-file failed in {onb}: {r.stderr.strip()[:200]}")
    lines = r.stdout.splitlines()
    if len(lines) != len(paths):
        die(f"git cat-file in {onb} answered {len(lines)} of {len(paths)} paths")
    return {p: (line.split()[0] if line and not line.endswith(" missing") else None)
            for p, line in zip(paths, lines)}


def pin_vs_onboarding_main(manifest: dict, onb: Path) -> "list[str]":
    """The manifest's recorded blobs must be the pin's blobs AND main's blobs.

    Two separate defects get two separate names. A manifest whose recorded
    blob is not the blob at its own pin commit was hand-edited (or written
    by a tool that did not copy the pin); a pin whose files no longer match
    Onboarding main is stale -- the case that let the Command Center's
    selector sit at the 2026-11-09 bytes while main moved on.
    """
    pin = manifest["canonical_commit"]
    pkg = manifest.get("canonical_package_path")
    if not isinstance(pkg, str) or not pkg:
        return [f"MANIFEST: canonical_package_path {pkg!r} is not a path"]
    if not manifest_commit_present(onb, pin):
        return [f"STALE PIN: {pin} is not a commit in {onb} "
                f"(fetch the checkout, or the pin predates this clone)"]
    paths = [rec["path"] for rec in manifest["files"]]
    at_pin = blob_map(onb, pin, pkg, paths)
    at_main = blob_map(onb, "origin/main", pkg, paths)
    problems: list[str] = []
    for rec in manifest["files"]:
        rel = rec["path"]
        held = rec["git_blob_sha"]
        if at_pin[rel] != held:
            problems.append(f"MANIFEST NOT THE PIN: {rel}: manifest holds "
                            f"{held[:9]}, commit {pin[:9]} holds "
                            f"{(at_pin[rel] or 'ABSENT')[:9]}")
        if at_main[rel] != held:
            problems.append(f"STALE PIN: {rel}: manifest holds {held[:9]} "
                            f"(pin {pin[:9]}), Onboarding main holds "
                            f"{(at_main[rel] or 'ABSENT')[:9]}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="check-presentation-engine-pin-parity.py",
        description="Fail when a generated presentation-engine copy differs "
                    "from its PARITY-MANIFEST, or when the manifest's pin is "
                    "not what Onboarding main carries.")
    ap.add_argument("--command-center", required=True,
                    help="blackceo-command-center checkout root")
    ap.add_argument("--onboarding", required=True,
                    help="openclaw-onboarding checkout root")
    ap.add_argument("--nine", default=None,
                    help="999-setup checkout root (optional)")
    ap.add_argument("--json", dest="json_path", default=None,
                    help="write the report as JSON to this path")
    args = ap.parse_args()

    cc = Path(args.command_center).resolve()
    onb = Path(args.onboarding).resolve()
    if not (cc / ".git").exists():
        die(f"{cc} is not a git checkout")
    if not (onb / ".git").exists():
        die(f"{onb} is not a git checkout")

    manifest = load_manifest(cc)
    pin = manifest["canonical_commit"]
    pkg = manifest["canonical_package_path"]

    problems: list[str] = []
    # 1) the Command Center copy against its own manifest (the pin it carries)
    problems += check_copy(manifest, cc / "presentation_job", "cc")
    # 2) the 999 copy against ONBOARDING MAIN -- 999 vendors this package
    #    straight from main, so the Command Center's pin is not its reference
    #    (judging 999 by that pin reports 999's correct currency as drift).
    main_sha = main_sha256_map(onb, pkg, [rec["path"] for rec in manifest["files"]])
    nine = Path(args.nine).resolve() if args.nine else None
    if nine is not None:
        if not (nine / ".git").exists():
            die(f"{nine} is not a git checkout")
        problems += check_copy_vs_main(main_sha, nine / NINE_ENGINE_REL, "999")
    # 3) the pin itself against Onboarding main (the stale-pin case)
    problems += pin_vs_onboarding_main(manifest, onb)

    digest = None
    for rec in manifest["files"]:
        if rec["path"].endswith("persona-selector-v2.py"):
            digest = rec["sha256"]
    main_selector = next((v for k, v in main_sha.items()
                          if k.endswith("persona-selector-v2.py")), None)

    report = {
        "manifest": str(cc / MANIFEST_REL),
        "canonical_commit": pin,
        "generated_at": manifest.get("generated_at"),
        "file_count": len(manifest["files"]),
        "checked": ["cc-vs-manifest"] + (["999-vs-onboarding-main"] if nine else [])
                   + ["pin-vs-onboarding-main"],
        "selector_sha256_manifest": digest,
        "selector_sha256_onboarding_main": main_selector,
        "selector_identical_across": {"onboarding_main": main_selector,
                                      "cc_manifest": digest},
        "problems": problems,
        "verdict": "PASS" if not problems else "FAIL",
    }
    if args.json_path:
        Path(args.json_path).write_text(json.dumps(report, indent=2) + "\n",
                                        encoding="utf-8")

    for prob in problems:
        print(f"PARITY FAIL: {prob}")
    selector = f", selector(manifest) {digest[:16]}" if digest else ""
    if main_selector:
        selector += f" selector(main) {main_selector[:16]}"
        selector += ", IDENTICAL" if main_selector == digest else ", DIFFERS"
    print(f"presentation-engine pin {pin} ({manifest.get('generated_at')}), "
          f"{len(manifest['files'])} files{selector}")
    print(f"presentation-engine-pin-parity: {report['verdict']} "
          f"({len(problems)} problem(s), checked {', '.join(report['checked'])})")
    return EXIT_OK if not problems else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())

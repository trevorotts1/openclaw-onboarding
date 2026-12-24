#!/usr/bin/env python3
"""Build the Ultimate Funnel AI engine pack from 86-ultimate-funnel-ai/pack/manifest.json.

The archive is deterministic: file order, modes, timestamps, owners and the gzip header are
fixed from the manifest and the file contents, so building twice from one commit gives the
same archive digest.

Writes into --out:
  ultimate-funnel-pack-<version>.tar.gz        the archive (relative paths only)
  ultimate-funnel-pack-<version>.sha256        "<archive digest>  <archive name>"
  ultimate-funnel-pack-<version>.files.json    every archive file with its digest, plus the archive digest
The archive also carries pack-manifest.json at its root: every file (except that manifest)
with its digest, the pack version and the source commit. That lets the cloud app check every
file's digest after unpacking, against the archive digest it pins.

Usage:
  python3 86-ultimate-funnel-ai/scripts/build_pack.py --out <folder> [--commit <sha>]
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
DEFAULT_REPO = HERE.parents[1]
DEFAULT_MANIFEST = "86-ultimate-funnel-ai/pack/manifest.json"
CHUNK = 1024 * 1024


class PackError(Exception):
    """A manifest or input problem: the build stops before writing an archive."""


def glob_regex(pattern: str) -> re.Pattern:
    """Translate a posix glob with ** into a regular expression matching repo-relative paths."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile("^" + out + "$")


def safe_rel(root: Path, rel: object, field: str) -> str:
    if not isinstance(rel, str) or not rel.strip():
        raise PackError(f"{field}: path must be a non-empty string")
    p = PurePosixPath(rel)
    if p.is_absolute() or ".." in p.parts or "\\" in rel or "\x00" in rel:
        raise PackError(f"{field}: path must be relative and stay inside the repository: {rel!r}")
    normalized = p.as_posix()
    if normalized in (".", ""):
        raise PackError(f"{field}: invalid path {rel!r}")
    return normalized


def file_mode(path: Path) -> str:
    mode = path.stat().st_mode
    return "100755" if mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH) else "100644"


def sha256_path(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(CHUNK)
            if not chunk:
                break
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def source_commit(repo: Path, explicit: str | None, mode: object) -> str:
    if explicit:
        return explicit.strip()
    if mode != "git":
        raise PackError(f"source_commit must be 'git': {mode!r}")
    try:
        out = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                             capture_output=True, text=True, check=True)
        commit = out.stdout.strip()
        if commit:
            return commit
    except (OSError, subprocess.CalledProcessError):
        pass
    return "unknown"


def collect(repo: Path, manifest: dict) -> dict[str, Path]:
    """Map every repo-relative POSIX path in the pack to its file, applying excludes."""
    if not isinstance(manifest.get("entries"), list) or not manifest["entries"]:
        raise PackError("manifest.entries must be a non-empty list")
    global_excludes = manifest.get("exclude") or []
    if not isinstance(global_excludes, list):
        raise PackError("manifest.exclude must be a list of patterns")
    rx_global = [glob_regex(safe_rel(repo, p, "exclude") if not p.startswith("**") else p) for p in global_excludes]

    def is_excluded(rel: str, rx_extra: list[re.Pattern]) -> bool:
        return any(rx.match(rel) for rx in rx_extra) or any(rx.match(rel) for rx in rx_global)

    files: dict[str, Path] = {}
    for index, entry in enumerate(manifest["entries"]):
        if not isinstance(entry, dict):
            raise PackError(f"entries[{index}] must be an object")
        raw_paths = entry.get("paths")
        if raw_paths is None:
            raw_paths = [entry["path"]] if "path" in entry else None
        if not isinstance(raw_paths, list) or not raw_paths:
            raise PackError(f"entries[{index}] needs a path or a non-empty paths list")
        excludes = entry.get("exclude") or []
        if not isinstance(excludes, list):
            raise PackError(f"entries[{index}].exclude must be a list")
        rx_extra = [glob_regex(p) for p in excludes]

        for raw in raw_paths:
            rel = safe_rel(repo, raw, f"entries[{index}]")
            target = repo / rel
            if not target.exists():
                raise PackError(f"manifest path does not exist: {rel}")
            # A link to a file of this repository is packed as that file's bytes, under the link's own path.
            if target.is_symlink() and not (target.is_file() and repo in target.resolve().parents):
                raise PackError(f"manifest path is a symlink, not packed: {rel}")
            if target.is_file():
                if is_excluded(rel, rx_extra):
                    raise PackError(f"manifest file is excluded by its own exclude rule: {rel}")
                files[rel] = target
                continue
            if not target.is_dir():
                raise PackError(f"manifest path is neither a file nor a folder: {rel}")
            found = 0
            children = sorted(target.rglob("*"), key=lambda p: p.relative_to(repo).as_posix())
            for child in children:
                child_rel = child.relative_to(repo).as_posix()
                if child.is_symlink():
                    raise PackError(f"pack folder holds a symlink, not packed: {child_rel}")
                if not child.is_file():
                    continue
                if child_rel in files:
                    continue
                if is_excluded(child_rel, rx_extra):
                    continue
                files[child_rel] = child
                found += 1
            if not found:
                raise PackError(f"manifest folder has no files after excludes: {rel}")

    # The manifest commits to the files of every entry point; a missing one is a manifest bug.
    for ep in manifest.get("entry_points") or []:
        raw_cwd = ep.get("cwd") or ""
        cwd = "" if raw_cwd in ("", ".") else safe_rel(repo, raw_cwd, "entry_points.cwd")
        argv = ep.get("argv") or []
        script = None
        for token in argv:
            if isinstance(token, str) and token.endswith((".py", ".sh")):
                script = token
                break
        if not script:
            raise PackError(f"entry_points entry has no script: {ep!r}")
        rel = safe_rel(repo, (cwd + "/" if cwd and cwd != "." else "") + script, "entry_points.argv")
        if rel not in files:
            raise PackError(f"entry point script is not in the pack: {rel}")
        for extra in ep.get("support") or []:
            extra_rel = safe_rel(repo, extra, "entry_points.support")
            if extra_rel not in files:
                raise PackError(f"entry point support file is not in the pack: {extra_rel}")
    return files


def json_bytes(obj: object) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def write_archive(out: Path, archive_name: str, files: dict[str, Path],
                  manifest_bytes: bytes) -> None:
    """Write the deterministic .tar.gz: fixed owner, mode, mtime and gzip header."""
    members = sorted([("pack-manifest.json", None)] + [(rel, path) for rel, path in files.items()])
    tmp = out / (archive_name + ".tmp")
    try:
        with tmp.open("wb") as raw:
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=6, mtime=0) as gz:
                with tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as tar:
                    for name, path in members:
                        if path is None:
                            data = manifest_bytes
                            info = tarfile.TarInfo(name=name)
                            info.size = len(data)
                            info.mode = 0o644
                            tar.addfile(info, io.BytesIO(data))
                            continue
                        info = tarfile.TarInfo(name=name)
                        info.size = path.stat().st_size
                        info.mode = 0o755 if file_mode(path) == "100755" else 0o644
                        info.uid = info.gid = 0
                        info.uname = info.gname = ""
                        info.mtime = 0
                        info.pax_headers = {}
                        with path.open("rb") as fh:
                            tar.addfile(info, fh)
        os.replace(tmp, out / archive_name)
    finally:
        if tmp.exists():
            tmp.unlink()


def build(repo: Path, manifest_path: Path, out: Path, explicit_commit: str | None) -> dict:
    repo = repo.resolve()
    manifest_path = manifest_path.resolve()
    if not manifest_path.is_file():
        raise PackError(f"manifest not found: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PackError(f"manifest is not readable JSON: {exc}")
    if not isinstance(manifest, dict):
        raise PackError("manifest must be a JSON object")
    if manifest.get("pack") != "ultimate-funnel-ai" or manifest.get("format") != 1:
        raise PackError("manifest is not pack ultimate-funnel-ai format 1")

    version_rel = safe_rel(repo, manifest.get("version_file"), "version_file")
    version_path = repo / version_rel
    if not version_path.is_file():
        raise PackError(f"version file not found: {version_rel}")
    version = version_path.read_text(encoding="utf-8").strip()
    if not version:
        raise PackError(f"version file is empty: {version_rel}")

    commit = source_commit(repo, explicit_commit, manifest.get("source_commit", "git"))
    files = collect(repo, manifest)

    file_rows = []
    for rel in sorted(files):
        path = files[rel]
        digest, size = sha256_path(path)
        file_rows.append({"path": rel, "sha256": digest, "size": size, "mode": file_mode(path)})

    inner = {
        "pack": manifest["pack"],
        "format": manifest["format"],
        "version": version,
        "source_commit": commit,
        "files": file_rows,
    }
    manifest_bytes = json_bytes(inner)
    manifest_row = {
        "path": "pack-manifest.json",
        "sha256": sha256_bytes(manifest_bytes),
        "size": len(manifest_bytes),
        "mode": "100644",
    }

    archive_name = manifest["archive_file"].format(version=version)
    list_name = manifest["file_list_file"].format(version=version)
    digest_name = manifest["archive_digest_file"].format(version=version)
    for name in (archive_name, list_name, digest_name):
        if "/" in name or "\\" in name or name in (".", ".."):
            raise PackError(f"output file name must be a bare file name: {name!r}")

    out.mkdir(parents=True, exist_ok=True)
    write_archive(out, archive_name, files, manifest_bytes)
    archive_digest, archive_size = sha256_path(out / archive_name)

    sidecar = dict(inner)
    sidecar.update({
        "archive": archive_name,
        "archive_sha256": archive_digest,
        "archive_size": archive_size,
        "files": sorted(file_rows + [manifest_row], key=lambda row: row["path"]),
    })
    (out / list_name).write_bytes(json_bytes(sidecar))
    (out / digest_name).write_text(f"{archive_digest}  {archive_name}\n", encoding="utf-8")
    return {
        "archive": str(out / archive_name),
        "archive_sha256": archive_digest,
        "file_list": str(out / list_name),
        "digest_file": str(out / digest_name),
        "version": version,
        "source_commit": commit,
        "files": len(file_rows) + 1,
        "bytes": archive_size,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the deterministic Ultimate Funnel AI engine pack.")
    parser.add_argument("--repo-root", default=str(DEFAULT_REPO), help="repository root (default: this clone)")
    parser.add_argument("--manifest", default=None, help=f"manifest path (default: <repo>/{DEFAULT_MANIFEST})")
    parser.add_argument("--out", required=True, help="output folder for the archive and its digest files")
    parser.add_argument("--commit", default=None, help="source commit recorded in the pack (default: git HEAD)")
    args = parser.parse_args(argv)
    repo = Path(args.repo_root)
    manifest_path = Path(args.manifest) if args.manifest else repo / DEFAULT_MANIFEST
    try:
        result = build(repo, manifest_path, Path(args.out), args.commit)
    except PackError as exc:
        print(f"build_pack: error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

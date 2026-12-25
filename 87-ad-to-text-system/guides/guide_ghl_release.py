#!/usr/bin/env python3
"""Sign a reviewed library offline or register its approved catalog in PostgreSQL."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import parse_qsl, urlsplit

from guide_pipeline import file_digest, file_in, read_json


def require(condition, message):
    if not condition:
        raise ValueError(message)


def owner_file(path, limit):
    file_in(path.parent, path.name, limit)
    stat = path.stat()
    require(stat.st_uid == os.getuid() and not (stat.st_mode & 0o077),
            "Use a private file owned by the current operator.")
    return path.read_text(encoding="utf-8").strip()


def neon_owner(path, expected_host, expected_database):
    """Keep admin credentials out of argv and let the central client configure verified TLS."""
    require(expected_host and expected_database and re.fullmatch(
        r"ep-[a-z0-9-]+(?:\.[a-z0-9-]+)+\.neon\.tech", expected_host)
        and not expected_host.split(".", 1)[0].endswith("-pooler")
        and re.fullmatch(r"[a-z_][a-z0-9_-]{0,62}", expected_database),
        "Specify the dedicated direct Neon host and database.")
    raw = owner_file(path, 8192)
    url = urlsplit(raw)
    allowed = {"sslmode": {"require", "verify-full"}, "channel_binding": {"prefer", "require"}}
    options = parse_qsl(url.query, keep_blank_values=True, strict_parsing=True)
    require(url.scheme in ("postgres", "postgresql") and url.username and url.password and
            url.hostname == expected_host and url.port in (None, 5432) and url.path == "/" + expected_database and
            not url.fragment and not any(ch.isspace() for ch in raw) and
            len(dict(options)) == len(options) and all(v in allowed.get(k, set()) for k, v in options),
            "The private owner URL differs from the intended direct Neon target.")
    return url._replace(query="").geturl()


def central_root(root, configured=None):
    """Resolve the paired central app inside the same portable project."""
    raw = Path(configured) if configured else root / "worktrees/cc/central"
    require(raw.is_absolute() and not raw.is_symlink(), "Use an absolute central application directory.")
    resolved = raw.resolve(strict=True)
    require(resolved.is_relative_to(root) and resolved.is_dir()
            and (resolved / "tools/publish-media.ts").is_file(),
            "Use the paired central application under the portable project.")
    return resolved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    sign = actions.add_parser("sign")
    register = actions.add_parser("register")
    verify = actions.add_parser("verify")
    for action in (sign, register, verify):
        action.add_argument("library", type=Path)
        action.add_argument("signing_receipt", type=Path)
    sign.add_argument("signing_key", type=Path)
    register.add_argument("ghl_receipt", type=Path)
    register.add_argument("media_key", type=Path)
    register.add_argument("--neon-owner-file", type=Path)
    register.add_argument("--direct-host")
    register.add_argument("--database")
    register.add_argument("--pins-file", type=Path, help="Write only the four verified pins after registration")
    verify.add_argument("ghl_receipt", type=Path)
    verify.add_argument("media_key", type=Path)
    args = parser.parse_args()
    root = Path(os.environ["ROOT"]).resolve(strict=True)
    private = root / "private"
    central = central_root(root, os.environ.get("ATS_CENTRAL_ROOT"))
    paths = [path for path in vars(args).values() if isinstance(path, Path)]
    require(root.stat().st_dev != Path("/").stat().st_dev and not private.is_symlink() and
            all(not path.is_symlink() and path.resolve().is_relative_to(private) for path in paths),
            "Source portable.sh and use private paths on the portable project.")
    manifest = file_in(args.library, "manifest.json", 256 * 1024)
    pins = {k: os.environ.get(k, "") for k in ("ATS_MEDIA_MANIFEST_SHA256", "ATS_MEDIA_PUBLIC_KEY")}
    require(pins["ATS_MEDIA_MANIFEST_SHA256"] == file_digest(manifest) and pins["ATS_MEDIA_PUBLIC_KEY"],
            "Supply the independent manifest digest and pinned public key.")
    # Use the project's tsx loader directly. The tsx CLI may exceed the macOS
    # IPC socket path limit under a long portable project directory.
    command = ["node", "--import", "tsx", "tools/publish-media.ts"]
    env = {k: os.environ[k] for k in ("PATH", "TMPDIR", "TEMP", "TMP", "LANG", "XDG_CACHE_HOME")
           if k in os.environ}
    env.update(pins)
    if args.action == "sign":
        owner_file(args.signing_key, 16384)
        command += ["sign", str(args.library.resolve()), str(args.signing_key.resolve()), str(args.signing_receipt.resolve())]
    elif args.action == "verify":
        # Non-mutating registration preflight. It verifies the signed index and
        # the existing protected uploads, then exits without opening a database.
        location = os.environ.get("ATS_GHL_MEDIA_LOCATION_ID")
        require(location, "Supply the verified Convert and Flow Go High Level media owner location.")
        receipt = file_in(args.ghl_receipt.parent, args.ghl_receipt.name, 256 * 1024)
        expected = read_json(manifest).get("protectedGhlReceiptSha256")
        require(expected == file_digest(receipt), "Use the exact protected inventory bound to the review.")
        key = owner_file(args.media_key, 65)
        require(re.fullmatch(r"[a-f0-9]{64}", key), "The protected media key file has the wrong format.")
        signed = json.loads(owner_file(args.signing_receipt, 4096))
        pins.update(ATS_MEDIA_INDEX_SHA256=signed["ATS_MEDIA_INDEX_SHA256"], ATS_MEDIA_SIGNATURE=signed["ATS_MEDIA_SIGNATURE"])
        env.update(pins, ATS_MEDIA_BACKEND="ghl", ATS_GHL_MEDIA_KEY=key, ATS_GHL_MEDIA_LOCATION_ID=location)
        command += ["verify", str(args.library.resolve()), str(args.signing_receipt.resolve()), str(receipt.resolve())]
    else:
        location = os.environ.get("ATS_GHL_MEDIA_LOCATION_ID")
        require(location, "Supply the verified Convert and Flow Go High Level media owner location.")
        if args.neon_owner_file:
            url = neon_owner(args.neon_owner_file, args.direct_host, args.database)
        else:
            url = os.environ.get("DATABASE_URL")
            require(url and not args.direct_host and not args.database, "Supply the intended provisioning database.")
            if os.environ.get("ATS_DATABASE_CA"):
                env["ATS_DATABASE_CA"] = os.environ["ATS_DATABASE_CA"]
        receipt = file_in(args.ghl_receipt.parent, args.ghl_receipt.name, 256 * 1024)
        expected = read_json(manifest).get("protectedGhlReceiptSha256")
        require(expected == file_digest(receipt), "Use the exact protected inventory bound to the review.")
        key = owner_file(args.media_key, 65)
        require(re.fullmatch(r"[a-f0-9]{64}", key), "The protected media key file has the wrong format.")
        signed = json.loads(owner_file(args.signing_receipt, 4096))
        pins.update(ATS_MEDIA_INDEX_SHA256=signed["ATS_MEDIA_INDEX_SHA256"], ATS_MEDIA_SIGNATURE=signed["ATS_MEDIA_SIGNATURE"])
        env.update(pins, ATS_MEDIA_BACKEND="ghl", ATS_GHL_MEDIA_KEY=key, ATS_GHL_MEDIA_LOCATION_ID=location,
                   DATABASE_URL=url)
        command += ["register-ghl", str(args.library.resolve()), str(receipt.resolve())]
        if args.pins_file:
            require(not args.pins_file.exists() and args.pins_file.parent.is_dir(),
                    "Choose a new file for the registered pins.")
    subprocess.run(command, cwd=central, env=env, check=True)
    if args.action == "register" and args.pins_file:
        with args.pins_file.open("x", encoding="utf-8") as handle:
            json.dump(pins, handle, indent=2)
            handle.write("\n")
        print("Private media pins saved. Runtime settings unchanged.")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        # Parsing errors and command arguments may contain private information.
        raise SystemExit("Guide operation stopped. Check release inputs, owner permissions and target. "
                         "If registration succeeded, retry only with identical inputs. " + type(error).__name__) from None

#!/usr/bin/env python3
"""D-02: does the role library match the role vectors we publish?

The published embeddings asset (sop-embeddings-v1.2.0) carries one row per
box role slug under ``role_library_embeddings``. ``ROLE-SLUGS.txt`` is that
exact key list, committed from the published file. This test asks the only
question that matters:

    every role in templates/role-library/_index.json is covered by a
    published role vector, OR the manifest says so.

Pass condition (manifest tells the truth):

  * missing == 0 and the manifest does NOT claim a rebuild is required; or
  * missing > 0 and the manifest says ``asset_rebuild_required: true`` with
    ``role_vectors_missing`` equal to the real gap.

A role is covered when any of its box-used aliases (the same alias set
``role_library_vectors.role_slug_aliases`` publishes) is in ROLE-SLUGS.txt.
Also asserts ROLE-SLUGS.txt holds exactly ``role_library_count`` keys, so the
committed list and the manifest cannot drift apart silently.

Exit 0 = honest + complete; exit 1 = a real gap the manifest denies, or the
manifest and the committed key list disagree.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
INDEX = REPO / "23-ai-workforce-blueprint" / "templates" / "role-library" / "_index.json"
SLUGS = REPO / "shared-utils" / "sop-embed-once" / "ROLE-SLUGS.txt"
MANIFEST = REPO / "shared-utils" / "sop-embed-once" / "SOP-EMBEDDINGS-MANIFEST.json"
PREFIX = "role-library:"


def slugify(name: str) -> str:
    # byte-for-byte mirror of create_role_workspaces.slugify
    s = name.lower().strip()
    out, prev_dash = [], False
    for ch in s:
        if ch.isalnum():
            out.append(ch)
            prev_dash = False
        elif not prev_dash:
            out.append("-")
            prev_dash = True
    return "".join(out).strip("-")


def role_aliases(entry: dict) -> set[str]:
    # mirror of role_library_vectors.role_slug_aliases
    slug, dept = entry["slug"], entry["dept"]
    collapsed = re.sub(r"-+", "-", slug)
    out = {slug, collapsed, slugify(entry["title"])}
    if collapsed.endswith("-" + dept):
        out.add(collapsed[: -len(dept) - 1])
    return {a for a in out if a}


def fail(msg: str) -> None:
    print("FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def main() -> None:
    index = json.loads(INDEX.read_text(encoding="utf-8"))
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    published = {
        line.strip() for line in SLUGS.read_text(encoding="utf-8").splitlines() if line.strip()
    }

    roles = index["roles"]
    covered = 0
    missing_roles = []
    for entry in roles:
        keys = {f"{PREFIX}{entry['dept']}/{a}" for a in role_aliases(entry)}
        if keys & published:
            covered += 1
        else:
            missing_roles.append(entry)
    missing = len(missing_roles)

    # The committed key list must equal what the manifest says was published.
    declared = manifest.get("role_library_count")
    if declared != len(published):
        fail(
            f"ROLE-SLUGS.txt has {len(published)} keys but manifest "
            f"role_library_count={declared!r}"
        )

    rebuild = manifest.get("asset_rebuild_required") is True
    declared_gap = manifest.get("role_vectors_missing")

    if missing == 0:
        honest = not rebuild
        reason = "every role covered but manifest still claims a rebuild is required"
    else:
        honest = rebuild and declared_gap == missing
        reason = (
            f"{missing} role(s) have no published vector and manifest is not honest "
            f"(asset_rebuild_required={rebuild!r}, role_vectors_missing={declared_gap!r})"
        )

    line = (
        f"roles={len(roles)} covered={covered} missing={missing} "
        f"manifest={'honest' if honest else 'LIAR'}"
    )
    print(line)
    if not honest:
        sample = ", ".join(f"{e['dept']}/{e['slug']}" for e in missing_roles[:10])
        fail(f"{reason}; sample missing: {sample}")


if __name__ == "__main__":
    main()

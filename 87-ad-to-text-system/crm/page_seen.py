"""The owner's word that the live page is on screen, for the one case no machine could read it.

When Cloudflare's browser check never clears for the build's browser, and only then, the by-hand publish
may finish on this record. It is what the owner said, never a machine read, and it holds for 60 minutes for
one account, page, address, draft and page version. Only write it after the owner has said it.

The known limit in crm/page_evidence.py applies here too: nothing outside this box confirms the file, so
anyone who can write the evidence folder can write a statement by hand. That is the same user who could
change this code.

  python3 -m crm.page_seen record --review <review.json> --page-version N --stated-by NAME --approval-ref TEXT
  python3 -m crm.page_seen show --review <review.json>
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path

from provider_feed import private_file

from .journal import InstallationBlocked
from .native import _load_skill6
from .page_evidence import FRESH, _binding, _moment

SCHEMA = "ats.page-owner-seen.v1"
STATEMENT = "I see the page and the Text Me Now button at this address."
NAME = "owner-seen.json"


def record(state_root, location, page_id, url, content_digest, page_version, stated_by, approval_ref):
    facts, fingerprint, _, root = _binding(state_root, location, page_id, url, content_digest)
    stated_by, approval_ref = str(stated_by).strip(), str(approval_ref).strip()
    if type(page_version) is not int or page_version < 1 or not stated_by or not approval_ref:
        raise InstallationBlocked("A page version, who said it and the ledger reference are all required")
    document = {"schema": SCHEMA, **facts, "fingerprint": fingerprint, "pageVersion": page_version,
                "statedBy": stated_by, "approvalRef": approval_ref,
                "statedAt": datetime.now(timezone.utc).isoformat(), "statement": STATEMENT,
                "publicRead": "blocked by Cloudflare browser check", "machineRead": False}
    _load_skill6()
    import ghl_evidence
    (root / NAME).unlink(missing_ok=True)  # never write through a link
    ghl_evidence.write_json_private(str(root / NAME), document)
    return document


def seen(state_root, location, page_id, url, content_digest, page_version):
    try:
        _, fingerprint, _, root = _binding(state_root, location, page_id, url, content_digest)
        document = private_file(root / NAME)  # refuses a link, another user's file or group and other access
        age = datetime.now(timezone.utc) - _moment(document["statedAt"])
        return (document["schema"] == SCHEMA and document["statement"] == STATEMENT
                and document["fingerprint"] == fingerprint
                and type(document["pageVersion"]) is int and document["pageVersion"] == page_version
                and all(isinstance(document[key], str) and bool(document[key].strip())
                        for key in ("statedBy", "approvalRef"))
                and timedelta(0) <= age <= FRESH)
    except Exception:  # missing, unreadable or malformed is never a yes
        return False


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m crm.page_seen", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("record", "show"))
    parser.add_argument("--review", required=True, help="review.json in the page's evidence folder")
    parser.add_argument("--page-version", type=int)
    parser.add_argument("--stated-by", default="")
    parser.add_argument("--approval-ref", default="")
    args = parser.parse_args(argv)
    os.umask(0o077)
    review = Path(args.review).resolve()
    saved, root = json.loads(review.read_text(encoding="utf-8")), review.parent
    page = (root.parent.parent, saved.get("locationId"), saved.get("pageId"), saved.get("url"),
            saved.get("pageContentDigest"))
    if _binding(*page)[3] != root:
        raise InstallationBlocked("This review file was changed or moved; Retry the install to write a new one")
    if args.command == "record":
        document = record(*page, args.page_version, args.stated_by, args.approval_ref)
    else:
        document = private_file(root / NAME)
    print(f"OWNER STATEMENT (what the owner said, not a machine read)\n{document['url']}\n"
          f"fingerprint {document['fingerprint'][:12]}, page version {document['pageVersion']}\n"
          f"counts now: {'yes' if seen(*page, document['pageVersion']) else 'no'}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit(f"Owner statement blocked: {exc}") from None

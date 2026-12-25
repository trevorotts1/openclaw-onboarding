#!/usr/bin/env python3
"""K1 — owner_approval_selftest: every approval kind, through the REAL helper, dry.

Each kind goes through `owner_approval.request_approval` (the same function the
live path uses) with `dry_run=True`. The body travels to the box's own Command
Center with `dry_run: true`: Command Center runs every check it runs for a real
request (field allow-list, kind, location, action, object key, plan hash, title,
summary, preview, cap rules, expiry) and answers the verdict WITHOUT writing an
approval row, minting anything or messaging anybody. No state file is written on
this box either. A kind is reported "accepted" or with the refusal word Command
Center answered.

FAILS on `unknown_field` or `invalid_kind` — the two December 2 drift faults (the
helper sent eight fields and nine kinds; Command Center accepted four fields and
three kinds).

    python3 shared-utils/owner_approval_selftest.py --dry
    python3 shared-utils/owner_approval_selftest.py --dry --json

Exit codes: 0 every kind accepted; 1 at least one kind refused; 2 usage or no
Command Center configured.

Stdlib only. Prints no token, no URL, no secret.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "owner_approval"))
import owner_approval as oa  # noqa: E402

#: The two refusal words this check exists to catch, named so the report is literal.
REFUSAL_WORDS = ("unknown_field", "invalid_kind")


def ask_one_kind(kind: str) -> dict:
    """Walk one kind through the real helper in dry mode. Returns {kind, verdict, ...}."""
    summary = f"Selftest for the {kind} approval kind. Nothing is built, spent or sent."
    # A copy request is bound to the words it shows, so its hash is the hash of those words.
    is_copy = kind == "copy"
    try:
        out = oa.request_approval(
            kind=kind,
            location_id="selftest-loc",
            action=f"selftest_{kind}",
            object_key=f"selftest-{kind}",
            plan_sha256=hashlib.sha256(summary.encode()).hexdigest() if is_copy else "a" * 64,
            summary=summary,
            preview_text=summary if is_copy else "",
            title=f"Selftest {kind}",
            requested_by="selftest",
            dry_run=True,
            **({"cap_minor": 100, "currency": "USD"} if kind == "paid_asset_budget" else {}),  # BOX-HOTFIX 20261211
        )
    except oa.ApprovalHTTPError as exc:
        word = (exc.reason or "").split(":")[0].strip() or f"http_{exc.code}"
        return {"kind": kind, "verdict": word, "refusal": exc.reason or "", "drift": word in REFUSAL_WORDS}
    except oa.ApprovalError as exc:
        return {"kind": kind, "verdict": "helper_refused", "refusal": str(exc), "drift": False}
    return {"kind": kind, "verdict": "accepted" if out.get("accepted") else "refused", "drift": False}


def run() -> list[dict]:
    return [ask_one_kind(kind) for kind in oa.KINDS]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Every approval kind, through the real helper, dry.")
    ap.add_argument("--dry", action="store_true",
                    help="ask the box's own Command Center to check each kind; writes nothing")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    a = ap.parse_args(argv)
    if not a.dry:
        print("owner_approval_selftest: pass --dry (this tool never writes an approval)", file=sys.stderr)
        return 2
    try:
        oa._config()
    except oa.ApprovalError as exc:
        print(f"owner_approval_selftest: {exc}", file=sys.stderr)
        return 2
    rows = run()
    bad = [r for r in rows if r["verdict"] != "accepted"]
    if a.json:
        print(json.dumps({"mode": "dry", "kinds": len(rows), "failed": len(bad), "rows": rows}, indent=2))
    else:
        for r in rows:
            line = f"{r['kind']:<20} {r['verdict']}"
            if r.get("refusal"):
                line += f"  ({r['refusal']})"
            print(line)
        print(f"owner-approval-selftest: kinds={len(rows)} accepted={len(rows) - len(bad)} failed={len(bad)} mode=dry")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())

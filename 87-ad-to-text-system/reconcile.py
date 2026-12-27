"""Replay confirmed evidence without enrollment. Advance only after durable server receipts."""
from __future__ import annotations

import importlib
import os
import sys
import time

from connection import post
from provider_feed import DAY, allowed_contact, check_page, history_event, parse, pilot_contacts, require, scope_of, scopes


def source_module():
    return importlib.import_module(os.environ.get("AD_TO_TEXT_READBACK_MODULE", "provider_feed"))


def import_history(event):
    # Leave the whole live claim window, including registration grace, to
    # the real-time transaction. Never consume those provider IDs early.
    require(allowed_contact(event) and event["atMs"] <= int(time.time() * 1000) - 180000)
    data = {**history_event(event), "historical": True, "recordOnly": True}
    if event["stream"] == "inbound":
        reply = post("events/inbound", {**data, "replyPermitted": False}, True)
        require(reply["decision"] in ("ignore", "review", "record-only"))
    else:
        reply = post("events/outcomes", data, True)
        require(any(reply.get(flag) is True for flag in ("accepted", "review", "duplicate")))


def reconcile(source, scope):
    require(scope_of(scope) == scope and scope in scopes())
    cursor = post("sync", {**scope, "action": "read"}, True)["cursor"]

    def advance(state, evidence, next_cursor=None):
        expected = next_cursor if state == "ok" else cursor
        receipt = post("sync", {**scope, "action": "advance", "previous": cursor, "cursor": expected,
                                "evidenceRef": evidence, "state": state, "acknowledged": True}, True)
        require(receipt["cursor"] == expected)
        return expected

    seen = {cursor}
    incomplete = True
    acknowledge = getattr(source, "acknowledge", None)
    try:
        if acknowledge:
            acknowledge(scope, cursor)
        filters = {"contact_ids": pilot_contacts()} if scope["pilot"] else {}
        for page in source.read_changes(scope, cursor=cursor, overlap_seconds=DAY, **filters):
            check_page(scope, page, cursor)
            require(page["next"] not in seen and len(seen) <= 10000)
            seen.add(page["next"])
            # Within the same instant process inbound before outcomes and
            # settled payments before refunds. Keep provider identities intact.
            for event in sorted(page["events"], key=lambda e: (
                    e["atMs"], e["stream"] == "outcome", e.get("kind") == "refunded")):
                import_history(event)
            cursor = advance("ok", page["evidenceRef"], page["next"])
            if acknowledge:
                acknowledge(scope, cursor)
            incomplete = page.get("hasMore", False) or page.get("stale", False)
        if incomplete:
            advance("stale", "missing-source-readback")
            return "stale"
        return "ok"
    except Exception:
        # Keep the optimistic previous cursor. A lost ACK or concurrent
        # advance must never cause a later checkpoint to be overwritten.
        try:
            advance("blocked", "unconfirmed-source-readback")
        except Exception:
            pass
        raise


if __name__ == "__main__":
    try:
        state = reconcile(source_module(), parse(sys.stdin.buffer.read(4097)))
        print(state)
        sys.exit(0 if state == "ok" else 1)
    except Exception:
        sys.exit("Source replay blocked. Preserve the current cursor.")

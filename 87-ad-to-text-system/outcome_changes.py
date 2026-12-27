"""Wake-up and bounded provider-change hook for the existing receiver worker tick."""
from __future__ import annotations

import threading

RELEASES = frozenset(("released", "closed", "opted-in"))
MAX_PAGE_EVENTS = 250
_WAKE = threading.Event()


def wake():
    """Signal the single worker without queuing additional jobs."""
    _WAKE.set()


def wait(timeout=1.0):
    """Wait up to timeout seconds on the existing loop sleep; consume any wake."""
    woken = _WAKE.wait(timeout)
    _WAKE.clear()
    return bool(woken)


def tick(*, now=None, limit=1):
    """Purge expired pending rows, then drain a bounded number of due rows."""
    import outcome_invoke
    import outcome_pending

    purged = outcome_pending.purge(now=now)
    summary = outcome_invoke.drain(limit=limit, now=now)
    return {"purged": purged, **(summary if isinstance(summary, dict) else {})}


def run_worker():
    """One serial reader. Wake signals coalesce while a network request is in flight."""
    while True:
        wait(None)
        try:
            tick(limit=1)
        except Exception:
            # Leased work is retried on a later receiver tick.
            continue


def on_source_record(data, *, now=None):
    """One transaction per verified batch, without provider I/O on the intake path."""
    if data.get("provider") != "ghl":
        return
    kind = data["kind"]
    if kind in ("policy", "snapshot"):
        records = [data["lookup"]]
    elif kind == "page":
        records = data["events"][:MAX_PAGE_EVENTS]
    elif kind == "outcome":
        records = [data["event"]]
    else:
        return
    import outcome_pending
    if outcome_pending.changed(data["campaignId"], records, RELEASES, now=now):
        wake()

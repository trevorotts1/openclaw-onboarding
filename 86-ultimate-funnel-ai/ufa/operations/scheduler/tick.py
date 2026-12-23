"""The tick script: one run of the product schedule, with no model.

    python3 86-ultimate-funnel-ai/ufa/operations/scheduler/tick.py --client CLIENT_ID [--client CLIENT_ID ...]

Command Center's `ufa-tick` job (F52) starts it, and so does the schedule of claude-nine by itself (N03).
Whoever starts it names the clients, because the store answers no question that names none. Exit 0: every
client was ticked. 1: at least one tick failed; the others still ran. 2: nothing could be run, and why.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in (None, ""):  # started as a file: the skill folder is not on the path yet
    sys.path[0] = str(Path(__file__).resolve().parents[3])

from ufa.core.contracts.interfaces import NotAvailable, Refusal  # noqa: E402


def engine_scheduler():
    """The scheduler with the real modules in it. F60 wires those in one place, `ufa.campaign.composition`."""
    try:
        from ufa.campaign.composition import scheduler
    except ImportError as exc:
        raise NotAvailable(f"the engine is not wired on this machine ({exc})") from None
    return scheduler()


def main(argv=None, scheduler=None):
    parser = argparse.ArgumentParser(prog="ufa-tick", description="Run what is due on the product schedule, with no model.")
    parser.add_argument("--client", action="append", required=True, dest="clients", metavar="CLIENT_ID")
    clients = parser.parse_args(argv).clients
    try:
        scheduler = scheduler or engine_scheduler()
    except Refusal as exc:
        print(f"Nothing was run: {exc}.", file=sys.stderr)
        return 2
    failed = False
    for client_id in clients:
        try:
            summary = scheduler.tick(client_id)
        except Exception as exc:  # one client's trouble never stops the next; a foreign text may hold a key
            failed = True
            print(f"{client_id}: failed ({exc if isinstance(exc, Refusal) else type(exc).__name__})", file=sys.stderr)
            continue
        for line in (summary["ran"] + summary["missed"] + [f"next due {summary['next_due_at']}"]) if summary else ["no schedule"]:
            print(f"{client_id}: {line}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())

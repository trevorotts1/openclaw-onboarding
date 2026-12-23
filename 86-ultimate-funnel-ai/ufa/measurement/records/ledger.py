"""Outcome ledger and identity: every assignment, exposure, outcome and status change of a client.

Each line is one checked `assignment_outcome` record (the frozen F01 contract). The four record
types stay apart: a status change is its own line and never rewrites what came before it.

Deduplication is scoped to (client_id, location_id), so two clients, or two locations of one
client, may use the same record id, provider key, outcome key or visit ref freely. Within one
client and location a line is a repeat, and `record` answers False without counting anything
again, when it repeats:
  * a record id;
  * a provider delivery (the same event source and provider key);
  * a business result (an outcome with the same outcome kind and outcome key);
  * an assignment (the same experiment and unit): a past assignment is never moved.
"""
from __future__ import annotations

from typing import List, Optional

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NoClient

Record = dict


def _named(client_id):
    """Every read names its client; a blank one is refused."""
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _within(period, moment):
    return period is None or (moment is not None and period["start"] <= moment < period["end"])


class OutcomeLedger:
    """The outcome ledger of one engine, kept in the engine's store (F04), so it outlives the process."""

    def __init__(self, store) -> None:
        self.store = store

    # ---- writes -----------------------------------------------------------------------------------
    def record(self, line: Record) -> bool:
        """Store one assignment_outcome line. False: it is already there and nothing changes."""
        records.check("assignment_outcome", line)
        # One transaction holds the look and the write, so two processes cannot both find nothing and both write.
        # shortcut: every write reads all the client's lines; ask F04 for a lookup by key when a ledger grows large.
        with self.store.transaction(line["client_id"]):
            existing = [x for x in self.store.find(line["client_id"], "assignment_outcome") if x["location_id"] == line["location_id"]]
            if any(self._same_fact(old, line) for old in existing):
                return False
            self.store.put("assignment_outcome", line)
        return True

    @staticmethod
    def _same_fact(old: Record, line: Record) -> bool:
        def same(*fields):
            return all(line[field] is not None and old[field] == line[field] for field in fields)

        kind, old_kind = line["record_type"], old["record_type"]
        return (
            same("record_id")
            or same("event_source", "provider_key")
            or (kind == old_kind == "outcome" and same("outcome_kind", "outcome_key"))
            or (kind == old_kind == "assignment" and same("experiment_id", "unit_id"))
        )

    # ---- reads ------------------------------------------------------------------------------------
    def lines(self, client_id: str, location_id: str, run_id: str, *, period: Optional[Record] = None) -> Optional[List[Record]]:
        """The run's lines, oldest first (event_at, then record_id), or None when nothing was ever recorded for it.

        `period` narrows to what happened in it (event_at). Every record type is returned.
        """
        _named(client_id)
        mine = [x for x in self.store.find(client_id, "assignment_outcome", run_id=run_id)
                if (x["location_id"], x["run_id"]) == (location_id, run_id)]
        mine.sort(key=lambda x: (x["event_at"], x["record_id"]))
        return [x for x in mine if _within(period, x["event_at"])] if mine else None

    def counts(self, client_id: str, location_id: str, run_id: str, *, experiment_id: Optional[str] = None,
               arm: Optional[str] = None, period: Optional[Record] = None, mature_before: Optional[str] = None) -> Optional[Record]:
        """An `outcome_counts` shape of live lines only, or None when nothing was ever recorded.

        With an experiment: `period` selects the visitors assigned in it and all they did since.
        Without one: what happened in it. `mature_before`: an outcome event earlier than this makes
        that visitor old enough to judge. A business result is counted by its latest status: the
        line with the latest event_at for its outcome key, never a total or a derived bucket.
        """
        mine = [x for x in self.lines(client_id, location_id, run_id) or []
                if x["environment"] == "live" and experiment_id in (None, x["experiment_id"]) and arm in (None, x["arm"])]
        if not mine:
            return None
        mine = [x for x in mine if _within(period, x["assigned_at"] if experiment_id else x["event_at"])]
        last = {x["outcome_key"]: x for x in sorted((x for x in mine if x["outcome_key"]), key=lambda x: x["event_at"])}
        confirmed = [x for x in last.values() if x["status"] in ("confirmed", "attended")]
        assigned = {x["unit_id"] for x in mine if x["record_type"] == "assignment"}
        old_enough = {x["unit_id"] for x in mine
                      if x["record_type"] == "outcome" and mature_before and x["event_at"] < mature_before}

        def by_kind(found):
            kinds = sorted({x["outcome_kind"] for x in found})
            return {kind: sum(x["outcome_kind"] == kind for x in found) for kind in kinds}

        return records.check_shape("outcome_counts", {
            "assigned": len(assigned) or None,
            "by_kind": by_kind(confirmed),
            "unattributed": sum(x["page_key"] is None for x in confirmed),
            "mature_by_kind": by_kind([x for x in confirmed if x["unit_id"] in old_enough]) if mature_before else None,
        })

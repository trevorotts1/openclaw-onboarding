"""F33's answer to the frozen TrackingPlan interface: what must be on a page and who sends each event."""
from __future__ import annotations

from typing import Any, Dict, Optional

from ufa.core.contracts import interfaces, records


def _named(client_id: Any) -> str:
    if not isinstance(client_id, str) or not client_id.strip():
        raise interfaces.NoClient("no client is named")
    return client_id


class TrackingPlan:
    """Reads the latest stored_record of kind tracking_plan for one page of a run.

    record_id is '<run_id>:<page_key>' and its body is a tracking_tags shape. An unknown run or page
    gets None; a blank client is refused with NoClient; another client's record is never returned."""

    def __init__(self, store: Any):
        self.store = store

    def tags(self, client_id: str, run_id: str, page_key: str) -> Optional[Dict[str, Any]]:
        client_id = _named(client_id)
        if not isinstance(run_id, str) or not run_id.strip() or not isinstance(page_key, str) or not page_key.strip():
            raise interfaces.Refusal("a tracking plan is asked for by run and page key")
        plan = self.store.get(client_id, "tracking_plan", f"{run_id}:{page_key}")
        if plan is None:
            return None
        return records.check_shape("tracking_tags", plan["body"])

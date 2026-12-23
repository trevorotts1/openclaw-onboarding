"""Model routes and the local-only switch (F05).

The host picks the model and knows where its key is kept. For one role this module asks the host
for the connection and returns it after the frozen shape check: an address, a wire format, the
model the host chose and the NAME of the key, never the key's value. It reads no settings file,
opens no path, imports nothing that could reach a network or start a process, and sends no request.
There is no second choice, no retry and no fallback table: a role the host has no route for, the
one model the caller asked to avoid, and any remote route while local-only is on are refused with
NotAvailable. A rate limit or a provider failure can therefore never move a request to another
model from inside the engine; the caller gets the one connection the host gave for that role.
"""
from __future__ import annotations

from typing import Optional

from ufa.core.contracts import interfaces, records, validate

_PART = "model_connection"


class ModelRoutes:
    """The `Models` interface frozen in F01: one connection per role from the host, or NotAvailable."""

    def __init__(self, host, *, local_only: bool = False):
        self.host = host
        self.local_only = bool(local_only)

    def connection(self, role: str, *, avoid_model: Optional[str] = None) -> interfaces.Record:
        """The host's route for `role`, checked. Never another role's route and never a fallback."""
        found = self.host.model_connection(role)
        if not found:
            raise interfaces.NotAvailable(f"no model is set for the role {role!r}")
        checked = records.check_shape(_PART, found)
        if checked["role"] != role:
            raise records.ContractError(_PART, [validate.Problem(
                "role", "not_allowed", f"the host answered for the role {checked['role']!r}, not {role!r}")])
        if avoid_model is not None and checked["model"] == avoid_model:
            raise interfaces.NotAvailable(f"the only model for the role {role!r} is the one to avoid")
        if self.local_only and not checked["local"]:
            raise interfaces.NotAvailable(f"local-only mode blocks the remote route for the role {role!r}")
        return checked

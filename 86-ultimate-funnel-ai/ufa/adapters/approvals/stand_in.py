"""F53-A8: the stand-in approval adapter engine tests use in place of Command Center.

It is F01's frozen `ApprovalsStandIn`, found beside the real adapter it replaces. It passes the
same `ApprovalsContract`, and the engine's Authority, dispatcher and publish bridge run against it
with no network, no Command Center and no credential."""
import hashlib

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NotAuthorized
from ufa.core.contracts.stand_ins import ApprovalsStandIn


class Skill44GateStandIn:
    """The offline stand-in for `Skill44Gate`: maps an engine grant to a distinct minted id and a
    deterministic plan hash, so engine tests prove the mapping is used without any Command Center.
    It invents no approval: it only resolves a grant the caller's Authority already gave."""

    def __init__(self, *, now=None):
        self.now = now

    def resolve(self, command, grant, *, kind, scope=()):
        if not isinstance(grant, dict) or not grant.get("approval_id"):
            raise NotAuthorized("there is no owner approval for this Skill 44 write; nothing was started")
        if grant.get("kind") not in (None, kind):
            raise NotAuthorized(
                f"the owner's yes is a {grant.get('kind')} yes, not the {kind} yes Skill 44's write gate "
                "compares; nothing was started")
        expires = grant.get("expires_at") or "2027-01-01T00:00:00Z"
        if self.now is not None and expires <= records.time_text(self.now()):
            raise NotAuthorized("the owner's yes has run out; nothing was started")
        request_id = grant["approval_id"]
        bound = {"approval_id": request_id, "kind": kind,
                 "action": grant.get("action") or command["action"], "object": command["target"]}
        return {"approval_id": "minted-" + str(request_id), "kind": kind,
                "location_id": command["location_id"],
                "action": grant.get("action") or command["action"],
                "object_key": command["target"]["id"],
                "plan_sha256": hashlib.sha256(records.canonical(bound).encode("utf-8")).hexdigest(),
                "expires_at": expires, "scope": " ".join(str(s) for s in (scope or ()))}


__all__ = ["ApprovalsStandIn", "Skill44GateStandIn"]

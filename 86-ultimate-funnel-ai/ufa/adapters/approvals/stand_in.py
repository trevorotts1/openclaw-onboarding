"""F53-A8: the stand-in approval adapter engine tests use in place of Command Center.

It is F01's frozen `ApprovalsStandIn`, found beside the real adapter it replaces. It passes the
same `ApprovalsContract`, and the engine's Authority, dispatcher and publish bridge run against it
with no network, no Command Center and no credential."""
from ufa.core.contracts.stand_ins import ApprovalsStandIn

__all__ = ["ApprovalsStandIn"]

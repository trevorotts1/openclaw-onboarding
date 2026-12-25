"""F03: authority and interruption. The Authority module implements the frozen `authority` interface."""
from .authority import APPROVAL_KINDS, Authority, said

__all__ = ["APPROVAL_KINDS", "Authority", "said"]

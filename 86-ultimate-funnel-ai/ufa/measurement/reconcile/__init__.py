"""Daily reconciliation (F37): the real module behind the frozen `Reconciliation` interface."""
from .reconciler import DEFAULT_STALE_AFTER, Reconciler

__all__ = ["DEFAULT_STALE_AFTER", "Reconciler"]

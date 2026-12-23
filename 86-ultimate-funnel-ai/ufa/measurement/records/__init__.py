"""The outcome ledger and identity (F36).

    from ufa.measurement.records import OutcomeLedger

`OutcomeLedger` is the real module behind the `outcomes` interface of ufa.core.contracts.interfaces.
"""
from .ledger import OutcomeLedger

__all__ = ["OutcomeLedger"]

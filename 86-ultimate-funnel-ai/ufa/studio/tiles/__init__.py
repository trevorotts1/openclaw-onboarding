"""F71 — engine dashboard numbers and tile requests. The `studio.tiles` module over F36, F37 and F38.

    from ufa.studio.tiles import CATALOGUE, DashboardTiles
"""
from .tiles import (
    CATALOGUE,
    FILTERS,
    GROUPINGS,
    INPUT_SCHEMAS,
    MEASURES,
    NOT_COUNTED,
    DashboardTiles,
)

__all__ = ["CATALOGUE", "FILTERS", "GROUPINGS", "INPUT_SCHEMAS", "MEASURES", "NOT_COUNTED", "DashboardTiles"]

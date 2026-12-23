"""F70 — engine funnel map data (the app's `map.read` command over F63, F23 and F61/F21 records).

    from ufa.studio.map import FunnelMap
"""
from .map import INPUT_SCHEMAS, EngineMap, FunnelMap, MapData

__all__ = ["INPUT_SCHEMAS", "EngineMap", "FunnelMap", "MapData"]

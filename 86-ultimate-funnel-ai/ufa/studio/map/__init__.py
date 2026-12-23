"""F70 — engine: funnel map data (the app's `map.read` command).

    from ufa.studio.map import FunnelMap

`FunnelMap(store, now=...)` reads phase one's stored records and returns the checked `map` payload
(docs/CONTRACT.md section 2): one box per step or page with its number, name, picture reference and
state, and labelled connections. It calls no model, decides nothing and writes nothing but its cards.
A campaign map given an origin also emits the one `links` card.
"""
from .map import FunnelMap

__all__ = ["FunnelMap"]

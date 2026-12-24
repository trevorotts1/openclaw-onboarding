"""F68 — restyle text, sections and pictures. The `studio.style` module beside F39's revision chain.

    from ufa.studio.style import INPUT_SCHEMAS, STYLE_PROPERTIES, PageStyler
"""
from .blocks import block_map
from .style import INPUT_SCHEMAS, STYLE_PROPERTIES, PageStyler

__all__ = ["INPUT_SCHEMAS", "STYLE_PROPERTIES", "PageStyler", "block_map"]

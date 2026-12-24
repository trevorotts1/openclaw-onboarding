"""F92 — engine integration for the app: the composition that wires F67 to F72 and F106 behind F66's registry.

    from ufa.studio.composition import compose, dispatcher_for, parse_header_line, origin_from_header

`compose(host)` builds the real store and the real handlers and registers every app command as needing no
model; `parse_header_line` reads the fixed first line the app puts in front of a turn. STUDIO.md lists every
app command, its input, its refusals and its no-model list. See F92's spec entry.
"""
from .engine import (START_INPUTS, STOP_INPUTS, StudioEngine, attach_studio, compose, dispatcher_for)
from .header import (FIXED_WORDS, NO_CAMPAIGN, WORKING_MODES, origin_from_header, parse_header_line,
                     render_header_line)

__all__ = ["FIXED_WORDS", "NO_CAMPAIGN", "START_INPUTS", "STOP_INPUTS", "WORKING_MODES", "StudioEngine",
           "attach_studio", "compose", "dispatcher_for", "origin_from_header", "parse_header_line",
           "render_header_line"]

"""The saved picture itself: its exact size, its square render and the placements it fits (F13).

A render is ordered for one placement size and is never stretched into another one. The saved
bytes are read here (PNG, JPEG or WebP header) and must be exactly the ordered width x height;
the square feed render is 1:1, and a story/reel render is 9:16. No resize or crop exists in the
engine, so a picture that came back at another size is refused, never adapted by force.
"""
from __future__ import annotations

# The aspects the graphics operator renders for. An ad picture is ordered for its placements.
PLACEMENT_RATIOS = {
    "facebook_feed": (1, 1),
    "instagram_feed": (1, 1),
    "facebook_story": (9, 16),
    "instagram_story": (9, 16),
    "facebook_reels": (9, 16),
    "instagram_reels": (9, 16),
}

_SOF_MARKERS = frozenset({0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF})


def placements_problem(placements, width, height):
    """None when the ordered rectangle fits every placement; else the reason it is refused."""
    if not isinstance(placements, (list, tuple)) or not placements:
        return "no placement was named for this render"
    for name in placements:
        ratio = PLACEMENT_RATIOS.get(name)
        if ratio is None:
            return f"{name!r} is not a placement this operator renders for"
        rw, rh = ratio
        if width * rh != height * rw:
            return (f"the ordered {width}x{height} render does not fit the {name} placement "
                    f"({rw}:{rh}); order that placement's own size instead of stretching or cropping")
    return None


def placement_aspect(placements):
    """The aspect string sent to the provider (all placements in one order share one aspect)."""
    rw, rh = PLACEMENT_RATIOS[placements[0]]
    return f"{rw}:{rh}"


def resolution_for(width, height):
    """The provider's nearest supported resolution tier for the ordered rectangle."""
    edge = max(width, height)
    return "1K" if edge <= 1024 else "2K" if edge <= 2048 else "4K"


def image_size(content):
    """(width, height) from a PNG, JPEG or WebP header, or None when it is not a readable picture."""
    if not isinstance(content, (bytes, bytearray)):
        return None
    data = bytes(content)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        if len(data) >= 24 and data[12:16] == b"IHDR":
            return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        return None
    if data.startswith(b"\xff\xd8\xff"):
        return _jpeg_size(data)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return _webp_size(data)
    return None


def render_problem(content, width, height, placements):
    """None when the saved bytes are exactly the ordered render for every named placement."""
    size = image_size(content)
    if size is None:
        return "the saved file is not a readable PNG, JPEG or WebP picture"
    got_w, got_h = size
    if (got_w, got_h) != (width, height):
        return f"the render is {got_w}x{got_h}, not the ordered {width}x{height}"
    return placements_problem(placements, got_w, got_h)


def _jpeg_size(data):
    pos, end = 2, len(data)
    while pos + 4 <= end:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker in (0xFF, 0x01, 0xD8) or 0xD0 <= marker <= 0xD7:
            pos += 1 if marker == 0xFF else 2
            continue
        length = int.from_bytes(data[pos + 2:pos + 4], "big")
        if marker in _SOF_MARKERS:
            if pos + 9 > end:
                return None
            return (int.from_bytes(data[pos + 7:pos + 9], "big"),
                    int.from_bytes(data[pos + 5:pos + 7], "big"))
        pos += 2 + length
    return None


def _webp_size(data):
    if len(data) < 30:
        return None
    chunk = data[12:16]
    if chunk == b"VP8X":
        return (1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little"))
    if chunk == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
        return (int.from_bytes(data[26:28], "little") & 0x3FFF,
                int.from_bytes(data[28:30], "little") & 0x3FFF)
    if chunk == b"VP8L" and data[20] == 0x2F:
        bits = int.from_bytes(data[21:25], "little")
        return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
    return None

"""lyric_map: story beats built from the approved lyrics, never from draft cues."""
from .lyric_map import (  # noqa: F401
    LyricMapError, RELPATH, build_lyric_map, check_lyric_fidelity, load_lyric_map, lyric_moment,
    read_lyrics, write_lyric_map,
)

"""Skill 75 load governor: machine-wide heavy-job gate, bounded ffmpeg, stage cleanup, KIE pacing."""
from .load_governor import (  # noqa: F401
    HeavyJobTimeout, KieRateLimitError, LoadGovernorError, StageRegistry, bounded,
    ffmpeg_argv, free_pct, heavy, heavy_slot, is_deliverable, is_rate_limited, kie_poll_acquire,
    kie_request, receipt, run_ffmpeg, run_heavy, slot_cap)


def __getattr__(name):
    """kie_acquire and key_tag stay lazy (the shared counter loads on first KIE use)."""
    if name in ("kie_acquire", "key_tag"):
        from . import load_governor as _lg
        return getattr(_lg, name)
    raise AttributeError("module %r has no attribute %r" % (__name__, name))

"""agnes_plan: the fixed 10-second Agnes segments and the prompts for them."""
from .agnes_plan import (  # noqa: F401
    AGNES_MAX_DELIVERED_S, ALLOWANCE, CHANNELS, NO_TEXT_BLOCK, SEGMENT_S,
    END_STEP_S, FRAMES_PER_CLIP, TOOL_NAME, TOOL_VERSION, PlanError,
    closeup_prompt, dominant_place, lipsync_cutaways, need, segments, still_plan,
    still_prompts, video_prompt, write_still_files, main,
)

__all__ = ["AGNES_MAX_DELIVERED_S", "ALLOWANCE", "CHANNELS", "NO_TEXT_BLOCK",
           "SEGMENT_S", "TOOL_NAME", "TOOL_VERSION", "PlanError",
           "closeup_prompt", "lipsync_cutaways", "need", "segments",
           "video_prompt", "still_plan", "still_prompts", "dominant_place", "FRAMES_PER_CLIP",
           "END_STEP_S", "write_still_files", "main"]

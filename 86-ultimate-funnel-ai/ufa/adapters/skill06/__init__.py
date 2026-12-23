"""F25: Skill 6 page installation; the one owner of the code block rule."""
from .blocks import MAX_BLOCK_BYTES, TARGET_BYTES, BlockPlanError, plan_blocks, public_blocks, visible_text
from .bridge import Skill6Bridge, Skill6CallError
from .guards import classify_with_skill6
from .module import Skill06

__all__ = ["BlockPlanError", "MAX_BLOCK_BYTES", "Skill06", "Skill6Bridge", "Skill6CallError", "TARGET_BYTES",
           "classify_with_skill6", "plan_blocks", "public_blocks", "visible_text"]

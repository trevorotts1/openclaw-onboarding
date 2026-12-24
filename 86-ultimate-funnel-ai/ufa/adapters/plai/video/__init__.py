"""YouTube and TikTok video creative: placement specs, asset requests, checks and acceptance (F19)."""
from .placement import (ACCEPTED_STATUS, ASSET_NAMES, CHANNELS, GOALS, PLATFORM_STATUSES, PROVIDER_MODE,
                        PROVIDER_NOTE, asset_request, check_creative, objective_for, placement_spec,
                        platform_acceptance)

__all__ = ["ACCEPTED_STATUS", "ASSET_NAMES", "CHANNELS", "GOALS", "PLATFORM_STATUSES", "PROVIDER_MODE",
           "PROVIDER_NOTE", "asset_request", "check_creative", "objective_for", "placement_spec",
           "platform_acceptance"]

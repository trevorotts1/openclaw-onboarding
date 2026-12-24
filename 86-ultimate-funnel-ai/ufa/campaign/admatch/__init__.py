"""F62: the ad match brief, page matched to an ad or a reference page.

    from ufa.campaign.admatch import build_brief, choose_destination, offer_style, is_own_site
"""
from .brief import (AD_READ_OPERATION, BRIEF_FILE, DESTINATION_KINDS, INTENT_RULE, MODULE, SCAN_ACTION,
                    brand_colours, build_brief, choose_destination, is_own_site, offer_style)

__all__ = ["AD_READ_OPERATION", "BRIEF_FILE", "DESTINATION_KINDS", "INTENT_RULE", "MODULE", "SCAN_ACTION",
           "brand_colours", "build_brief", "choose_destination", "is_own_site", "offer_style"]

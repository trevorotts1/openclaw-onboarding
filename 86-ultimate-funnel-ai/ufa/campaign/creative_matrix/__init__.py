"""F17: dynamic combinations and ad tests. Allowed headline, text and picture mixes within a promise,
frozen rotation, delivered results at the level actually reported, and honest ad-test claims.

    from ufa.campaign.creative_matrix import CreativeMix, allowed_combinations, split_incompatible
    from ufa.campaign.creative_matrix import freeze_rotation, rotation_changes, delivery_report
    from ufa.campaign.creative_matrix import controlled_plan, assess_ad_results, log_optimize_for_me
"""
from .ad_tests import (CONTROLLED_SUPPORT, DELIVERY_METRICS, EXCLUDED_OPTIMIZE_CHANNELS, MIN_DAYS_OF_DATA,
                       OPTIMIZE_CHANNELS, OPTIMIZE_KIND, OPTIMIZE_STATES, REQUIRED_ARM_SETTINGS, assess_ad_results,
                       controlled_plan, controlled_support, delivery_report, log_optimize_for_me, rotation_balance)
from .combinations import (COMBINATION_FIELDS, PLAN_FIELDS, ROTATION_KIND, CreativeMix, allowed_combinations,
                           combination_problems, compatible, freeze_rotation, rotation_changes, split_incompatible)

__all__ = ["CONTROLLED_SUPPORT", "COMBINATION_FIELDS", "DELIVERY_METRICS", "EXCLUDED_OPTIMIZE_CHANNELS",
           "MIN_DAYS_OF_DATA", "OPTIMIZE_CHANNELS", "OPTIMIZE_KIND", "OPTIMIZE_STATES", "PLAN_FIELDS",
           "REQUIRED_ARM_SETTINGS", "ROTATION_KIND", "CreativeMix", "allowed_combinations", "assess_ad_results",
           "combination_problems", "compatible", "controlled_plan", "controlled_support", "delivery_report",
           "freeze_rotation", "log_optimize_for_me", "rotation_balance", "rotation_changes", "split_incompatible"]

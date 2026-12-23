"""F10: industry and goal rules. `playbook_rules` paths, their primary record and quality event.

    from ufa.campaign.playbooks import Playbooks, rules, classify, age_mentions, audience_filter_problems
"""
from .rules import (AGE_WORDS, CATEGORY_WORDS, FILTER_KEYS, PATHS, PLAYBOOKS, Playbooks, age_mentions,
                    audience_filter_problems, classify, rules)

__all__ = ["AGE_WORDS", "CATEGORY_WORDS", "FILTER_KEYS", "PATHS", "PLAYBOOKS", "Playbooks", "age_mentions",
           "audience_filter_problems", "classify", "rules"]

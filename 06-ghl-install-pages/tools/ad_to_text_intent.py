"""Keep free-text Skill 6 engine and template selection aligned for Skill 87."""
import re


def ad_to_text_candidate(text: str, phrases) -> bool:
    # Separate "ad" and "text" words also occur in image and copy briefs.
    # Require a registered phrase with whole words, never a substring of e.g. Skill 870.
    if re.search(r"""\b(?:not|never|no|without|maybe|explain|quote|copy that says|don't|don’t|instead of|rather than|exclude|unless)\b|["“”]""", text):
        return False
    if re.search(r"\b(?:and|or|plus) (?:also )?(?:(?:build|make|create) )?"
                 r"(?:(?:an?|the) )?(?:[\w-]+ ){0,3}(?:funnel|page|ads?)\b", text):
        return False
    return any(p and re.search(r"(?<!\w)" + re.escape(p.lower()) + r"(?!\w)", text)
               for p in phrases)

"""Resolve {a|b|c} word-choice groups in SMS / email text before it is sent.

A raw group must never reach a person: some phones show its ASCII braces
0x7B/0x7C/0x7D as "ä"/"ö"/"ñ" (the GSM-7 default alphabet's letters at those
code points). `resolve` picks one option from every group and leaves every
other character, including a lone `{name}` or a `{{contact.first_name}}`
merge field, untouched. Stdlib only.
"""
from __future__ import annotations

import re

# One innermost choice group: two or more non-empty options, no nested braces.
_GROUP = re.compile(r"\{([^{}|]+(?:\|[^{}|]+)+)\}")

def resolve(text):
    """Return ``text`` with each ``{a|b|c}`` group replaced by its first option.

    Runs innermost-first until no group remains. Anything that is not a
    well-formed group is returned unchanged.
    """
    if not isinstance(text, str) or "{" not in text or "|" not in text:
        return text
    while True:
        resolved = _GROUP.sub(lambda m: m.group(1).split("|", 1)[0], text)
        if resolved == text:
            return text
        text = resolved

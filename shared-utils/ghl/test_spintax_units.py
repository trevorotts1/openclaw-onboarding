"""Unit tests for shared-utils/ghl/spintax.py (the {a|b|c} word-choice resolver).

Offline, stdlib only. Run: python3 -m pytest shared-utils/ghl/test_spintax_units.py -q
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import spintax  # noqa: E402


def test_each_word_choice_group_becomes_one_option():
    assert spintax.resolve("{Hey|Hi|Hello} Sam, {it's|this is} ready.") == "Hey Sam, it's ready."


def test_nested_groups_resolve_innermost_first():
    assert spintax.resolve("{Hello {there|friend}|Hi}") == "Hello there"


def test_text_without_a_word_choice_is_untouched():
    for text in (
        "Hello Sam, your link is ready.",
        "Hi {first_name}, your order is ready.",
        "Hi {{contact.first_name}}, your order is ready.",
        "{not a choice}",
        "a | b",
        "",
    ):
        assert spintax.resolve(text) == text


def test_non_string_values_pass_through():
    assert spintax.resolve(None) is None
    assert spintax.resolve(42) == 42

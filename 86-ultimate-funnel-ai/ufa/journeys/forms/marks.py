"""Version marks and hidden fields of the form a page version carries (F27).

The visit reference and the audience tag travel in hidden fields filled from query keys in the address.
The version mark is the value of a hidden Tags field: each of the two versions of a page places its own
copy of the form, the same fields with a different hidden Tags value. Every version mark is derived
here and nowhere else.
"""
from __future__ import annotations

import re

PAGE_KEY = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")
TAG = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
VERSIONS = ("A", "B")
VISIT_REF_KEY = "visit_ref"
AUDIENCE_TAG_KEY = "aud"
TAGS_FIELD = "Tags"
QUERY_KEY = re.compile(r"^[A-Za-z0-9_.-]{1,256}$")


def _check_page(page_key):
    if not isinstance(page_key, str) or not PAGE_KEY.match(page_key):
        raise ValueError(f"{page_key!r} is not a page key")


def _check_version(version):
    if version not in VERSIONS:
        raise ValueError(f"{version!r} is not a page version")


def version_tag(page_key, version):
    """The hidden Tags value that marks one version of one page: ufa-<page_key>-<a|b>."""
    _check_page(page_key)
    _check_version(version)
    tag = f"ufa-{page_key.lower()}-{version.lower()}"
    if not TAG.match(tag):
        raise ValueError(f"the page key {page_key!r} cannot make a tag ({tag!r})")
    return tag


def form_name(page_key, version):
    """The name of one version's own copy of the form."""
    return f"ufa-{page_key}-{version.lower()}-form"


def hidden_fields(page_key, version):
    """The hidden fields every form copy configures, in order.

    The first two are filled from the query keys of the address; their `preset` is None. The Tags
    field carries the version mark as a preset value.
    """
    _check_version(version)
    tag = version_tag(page_key, version)
    return (
        {"key": VISIT_REF_KEY, "query_key": VISIT_REF_KEY, "hidden": True, "preset": None},
        {"key": AUDIENCE_TAG_KEY, "query_key": AUDIENCE_TAG_KEY, "hidden": True, "preset": None},
        {"key": TAGS_FIELD, "query_key": None, "hidden": True, "preset": tag},
    )

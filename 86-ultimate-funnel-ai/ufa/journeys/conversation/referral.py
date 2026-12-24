"""Referral confidence for an inbound Messenger or Instagram message (F28).

A click-to-Messenger or click-to-Instagram ad arrives with a referral: Meta's own ad id and
context, or the business's own `ref` label. Confidence is one of the frozen `source_precision`
values. When no reliable ad reference arrived, the channel is reported only and no promise or
destination is claimed.
"""
from __future__ import annotations

from ufa.core.contracts import records

# source_precision values that name a real ad reference; anything else is channel-only.
RELIABLE_PRECISIONS = ("own_answer", "known_contact_link", "ad_set", "ad", "keyword", "campaign")


def _text(value):
    return str(value).strip() if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""


def confidence(referral):
    """(precision, reliable, reason) for one Meta referral block, or no referral at all."""
    if not isinstance(referral, dict) or not referral:
        return "unknown", False, "No referral arrived with the message, so only the channel is reported."
    context = referral.get("ads_context_data")
    if _text(referral.get("ad_id")) or (isinstance(context, dict) and any(_text(value) for value in context.values())):
        return "ad", True, "The referral names the ad that was clicked."
    if _text(referral.get("ad_group_id")) or _text(referral.get("adgroup_id")):
        return "ad_set", True, "The referral names the ad set that was clicked."
    if _text(referral.get("ref")):
        return "campaign", True, "The referral carries the business's own ref label."
    return "unknown", False, "The referral carries no ad or campaign reference, so only the channel is reported."


def labels_for(referral):
    """The F21 route labels a referral carries: the ad, its ad set and the business's ref label."""
    labels = {}
    if not isinstance(referral, dict):
        return labels
    ad_id = _text(referral.get("ad_id"))
    if ad_id:
        labels["ad"] = ad_id
    group = _text(referral.get("ad_group_id")) or _text(referral.get("adgroup_id"))
    if group:
        labels["ad_group"] = group
    ref = _text(referral.get("ref"))
    if ref:
        labels["campaign"] = ref
    return labels


def resolve(routes, client_id, run_id, referral):
    """(resolved_source or None, precision, reliable, reason).

    F21's Routes.resolve is asked with the labels the referral carries only when the referral
    names a real ad. A missing or unreadable referral never fabricates a promise or destination.
    """
    precision, reliable, reason = confidence(referral)
    labels = labels_for(referral)
    if not reliable or routes is None or not labels:
        return None, precision, reliable, reason
    resolved = records.check_shape("resolved_source", routes.resolve(client_id, run_id, labels))
    return resolved, resolved["source_precision"], True, reason

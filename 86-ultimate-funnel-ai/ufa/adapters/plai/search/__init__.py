"""Google Search campaigns for Ultimate Funnel AI (F18).

Entry points:
  limits       Google Search limits (headlines 3-15 by 30, descriptions 2-4 by 90, paths, keywords),
               objective, location and tracking-label checks, with no Meta format reused.
  campaign     build_campaign, build_final_url, validate_plan, resolve_keyword and fallback_choice:
               keyword and intent groups, a separate keyword fallback, headlines, descriptions,
               negatives and each group's matching final URL from F21's link list.
  handoff      action_statuses, handoff, route_request, apply_live_rewrite: capability at handoff,
               disabled unsupported actions, drafts and delivery reads through F16's PLAi connection,
               review-only export without one, a launch checked and returned `ready_for_launch` for
               F16 to send, and live rewrites checked under a current owner grant but never sent.
"""
from __future__ import annotations

from .campaign import (
    GOOGLE_PLACE,
    build_campaign,
    build_final_url,
    fallback_choice,
    resolve_keyword,
    validate_plan,
)
from .handoff import (
    LIVE_REWRITE_ACTION,
    SUPPORTED_PROVIDER_ACTIONS,
    UNSUPPORTED_PROVIDER_ACTIONS,
    AuthorizedPLAiTransport,
    action_statuses,
    apply_live_rewrite,
    disabled_actions,
    handoff,
    review_only_export,
    route_request,
)
from .limits import (
    DEFAULT_TRACKING_LABELS,
    GOOGLE_SEARCH_LIMITS,
    META_ONLY_FIELDS,
    META_OBJECTIVES,
    SUPPORTED_OBJECTIVES,
    SearchRefusal,
    check_descriptions,
    check_headlines,
    check_keywords,
    check_locations,
    check_objective,
    check_paths,
    check_tracking_labels,
    tracking_labels,
    validate_google_search,
)

__all__ = [
    "GOOGLE_PLACE",
    "GOOGLE_SEARCH_LIMITS",
    "DEFAULT_TRACKING_LABELS",
    "META_ONLY_FIELDS",
    "META_OBJECTIVES",
    "SUPPORTED_OBJECTIVES",
    "SUPPORTED_PROVIDER_ACTIONS",
    "UNSUPPORTED_PROVIDER_ACTIONS",
    "LIVE_REWRITE_ACTION",
    "AuthorizedPLAiTransport",
    "SearchRefusal",
    "action_statuses",
    "apply_live_rewrite",
    "build_campaign",
    "build_final_url",
    "check_descriptions",
    "check_headlines",
    "check_keywords",
    "check_locations",
    "check_objective",
    "check_paths",
    "check_tracking_labels",
    "disabled_actions",
    "fallback_choice",
    "handoff",
    "resolve_keyword",
    "review_only_export",
    "route_request",
    "tracking_labels",
    "validate_google_search",
    "validate_plan",
]

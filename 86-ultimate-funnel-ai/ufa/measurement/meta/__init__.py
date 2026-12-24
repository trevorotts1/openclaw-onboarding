"""F34: Meta Pixel and Conversions API.

    from ufa.measurement.meta import MetaCapi, matrix, plan_senders, trace_action

`matrix()` is the sender matrix for PageView, ViewContent, checkout, Lead, registration, bookings
and paid_outcomes across the Pixel, GTM, native Events and the Conversions API. `trace_action`
traces one action through all four senders; `plan_senders` elects one owner (or a permitted dual
pair) and blocks overlapping owners and mismatched identifiers. `MetaCapi` plans and records
Conversions API workflow sends, keeps delivery distinct from attribution, and registers Meta with
F37 as a claims source.
"""
from .capi import DELIVERY_KIND, CLAIM_KIND, SEND_ACTION, SEND_KIND, SEND_KIND_NAME, SOURCE_NAME, MetaCapi
from .matrix import (
    ACTIONS, BROWSER_SENDERS, CONSENT_KEYS, COVERAGE, DECLARATION_KEYS, ENVIRONMENTS, EVENT_ID_SOURCES,
    META_EVENT, PREFERENCE, PROOF, SENDERS, SITES, UFA_EVENTS, VERIFIED_OUTCOME, MetaRefusal, Problem,
    binding_problems, checked_binding, forms_plan_problems, matrix, meta_event_for, plan_senders, trace_action,
)

__all__ = [
    "ACTIONS", "BROWSER_SENDERS", "CONSENT_KEYS", "COVERAGE", "DECLARATION_KEYS", "ENVIRONMENTS",
    "EVENT_ID_SOURCES", "META_EVENT", "PREFERENCE", "PROOF", "SENDERS", "SITES", "UFA_EVENTS",
    "VERIFIED_OUTCOME", "MetaRefusal", "Problem", "binding_problems", "checked_binding",
    "forms_plan_problems", "matrix", "meta_event_for", "plan_senders", "trace_action",
    "DELIVERY_KIND", "CLAIM_KIND", "SEND_ACTION", "SEND_KIND", "SEND_KIND_NAME", "SOURCE_NAME", "MetaCapi",
]

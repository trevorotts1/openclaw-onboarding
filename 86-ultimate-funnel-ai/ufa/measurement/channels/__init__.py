"""F35: Google (GA4 and Ads) and TikTok tracking. Offline, per client and review-first."""
from .bindings import (
    GOOGLE_ALLOWED_EVENTS, GOOGLE_NATIVE_EXCEPTIONS, TIKTOK_ALLOWED_EVENTS, TIKTOK_NATIVE_EXCEPTIONS,
    bind_all, bind_google, bind_tiktok, binding_problems,
)
from .events import (
    block_duplicate_primary, channel_reading, data_layer_for_event, destination_isolation, event_id_for,
    native_form_lead, register_channel, safe_click_reference, sender_matrix, tiktok_pixel_and_events_api,
)
from .rules import (
    BOUND_AT, GOOGLE_EVENTS, NATIVE_EVENTS, PLATFORMS, TIKTOK_EVENTS, ChannelRefusal, Problem, list_ids,
    plain_id, plain_money, plain_time,
)

__all__ = [
    "BOUND_AT", "ChannelRefusal", "GOOGLE_ALLOWED_EVENTS", "GOOGLE_EVENTS", "GOOGLE_NATIVE_EXCEPTIONS",
    "NATIVE_EVENTS", "PLATFORMS", "Problem", "TIKTOK_ALLOWED_EVENTS", "TIKTOK_EVENTS",
    "TIKTOK_NATIVE_EXCEPTIONS", "bind_all", "bind_google", "bind_tiktok", "binding_problems",
    "block_duplicate_primary", "channel_reading", "data_layer_for_event", "destination_isolation",
    "event_id_for", "list_ids", "native_form_lead", "plain_id", "plain_money", "plain_time",
    "register_channel", "safe_click_reference", "sender_matrix", "tiktok_pixel_and_events_api",
]

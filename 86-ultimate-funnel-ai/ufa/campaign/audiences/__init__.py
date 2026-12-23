"""F20: retargeting and exclusions. The `suppression` interface, eligible audiences and the upload gate.

    from ufa.campaign.audiences import Suppression, exclusion_for, may_send, retry_delay
"""
from .suppression import (CONSENT_STATES, EXCLUSION_PRECEDENCE, MAX_RETRY_SECONDS, RESTRICTED_CATEGORIES,
                          UPLOAD_ACTION, UPLOAD_APPROVAL_KIND, Suppression, exclusion_for, may_send, retry_delay)

__all__ = ["CONSENT_STATES", "EXCLUSION_PRECEDENCE", "MAX_RETRY_SECONDS", "RESTRICTED_CATEGORIES",
           "UPLOAD_ACTION", "UPLOAD_APPROVAL_KIND", "Suppression", "exclusion_for", "may_send", "retry_delay"]

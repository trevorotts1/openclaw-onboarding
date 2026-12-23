#!/usr/bin/env python3
"""Does a failed ``agents.delete`` reply mean the delete is still being processed?

One list for every caller that retires an agent through the gateway: the
converter's ``gateway_delete`` (U25) and ``scripts/retire-agent.py`` (U28).
A reply on this list means the request was dispatched and its outcome is
unknown, or this operation lost cleanup ownership to the one that still owns it
(journal / lease / tombstone replies). Such a delete may land later, so a caller
waits its full budget, never undoes, and never issues it again in the same run.
Anything else is a real refusal.
"""

IN_FLIGHT = (
    "took too long to respond", "timed out after", "timeout after",
    "may have completed",
    "may have been applied even though no response arrived",
    "no longer owns", "deletion already completed",
    "tombstone changed before fresh deletion",
    "deletion cleanup is still pending", "deletion is still draining",
    "deletion drain has ended", "lost its live lease admission",
    "requires its original target lease", "deletion journal for agent",
    "failed to fence cleanup paths for agent",
    "belongs to an active deletion cleanup",
    "database cleanup is no longer active",
    "database target changed before cleanup")


def delete_in_flight(out):
    """Pass the FULL output: a draining reply lists sessions and can push its
    phrase out of the 300-character tail the callers print."""
    low = (out or "").lower()
    return any(phrase in low for phrase in IN_FLIGHT)

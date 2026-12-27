"""Classify an already-configured inbound CRM Sender Pro agent, without sending or changing tags.
Input must come from authenticated operator reads. Only non-actionable decisions leave this module.
"""
from dataclasses import dataclass
from typing import Literal

@dataclass(frozen=True)
class ContactScope:
    installation: str
    location: str
    subaccount: str
    contact: str
    message: str
    destination: str

@dataclass(frozen=True)
class Agent:
    subaccount: str
    agent_id: str
    tag: str
    status: str

@dataclass(frozen=True)
class Snapshot:
    scope: ContactScope
    observed_ms: int
    complete: bool
    agents: tuple[Agent, ...]
    tags: tuple[str, ...]
    default_id: str | None
    contact_ai_enabled: bool
    suppressed: bool
    human_takeover: bool
    competing_responder: bool

@dataclass(frozen=True)
class Observation:
    state: Literal["already_managed", "hold", "suppressed"]
    reason: str
    agent_id: str | None = None

def inspect_contact(expected: ContactScope, snapshot: Snapshot, *, now_ms: int) -> Observation:
    """Conservative read-only classification for an inbound reply, never an outbound initial message."""
    def hold(reason): return Observation('hold', reason)
    def valid(value): return type(value) is str and bool(value) and value.strip() == value
    if not isinstance(expected, ContactScope) or not isinstance(snapshot, Snapshot) or snapshot.scope != expected:
        return hold('scope')
    if not all(valid(x) for x in vars(expected).values()): return hold('incomplete-scope')
    if not (type(now_ms) is int and type(snapshot.observed_ms) is int and
            0 < snapshot.observed_ms <= now_ms <= snapshot.observed_ms + 120000 and snapshot.complete is True):
        return hold('incomplete-or-stale')
    if snapshot.suppressed is not False or snapshot.contact_ai_enabled is not True:
        return Observation('suppressed', 'no-permission')
    if snapshot.human_takeover is not False or snapshot.competing_responder is not False:
        return hold('ownership-conflict')
    if type(snapshot.tags) is not tuple or not all(valid(t) for t in snapshot.tags):
        return hold('tag-data')
    if type(snapshot.agents) is not tuple: return hold('agent-data')
    tags = {t.casefold() for t in snapshot.tags}
    by_id = {}
    matches = []
    for a in snapshot.agents:
        # An agent without a contact tag (for example the existing default AI)
        # has an empty tag. Only agent_id identifies a row; a tag is required
        # to be a trimmed string when present.
        if (not isinstance(a,Agent) or a.subaccount != expected.subaccount or not valid(a.agent_id)
                or not (type(a.tag) is str and a.tag.strip() == a.tag)
                or a.agent_id in by_id or a.status not in ('active','paused','draft')):
            return hold('agent-data')
        by_id[a.agent_id] = a
        if a.tag.casefold() in tags: matches.append(a)
    if len(matches)>1: return hold('ambiguous-tags')
    if matches:
        agent, reason = matches[0], 'tag'
    else:
        if not valid(snapshot.default_id) or snapshot.default_id not in by_id: return hold('no-default')
        agent, reason = by_id[snapshot.default_id], 'default'
    if agent.status != 'active': return hold('inactive')
    return Observation('already_managed', reason, agent.agent_id)

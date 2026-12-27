"""Private offline Skill 87 -> Skill 38 preparation. No network client, agent or sender."""
from hashlib import sha256
from crm.responder import valid_openclaw_entry
from dataclasses import dataclass, field
import json
import re
import time


class Refused(ValueError):
    """The caller must preserve the existing owner and must not fall back to another bot."""


@dataclass(frozen=True)
class Handoff:
    event_key: str
    hook_path: str
    playbook_path: str
    playbook_sha256: str
    body: dict = field(repr=False)  # ephemeral contact data, never a log or a receipt


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def text(obj, key, optional=False):
    value = obj.get(key, '' if optional else None)
    require(isinstance(value, str) and (optional or value.strip())
            and '\x00' not in value, 'missing or invalid ' + key)
    return value


def prepare_handoff(db, proof, *, verify_claim, resolve_route):
    """Use trusted server callbacks. Caller owns the transaction and encrypted queue.

    verify_claim must authenticate and check the live lease, body and scope. resolve_route
    returns the current installation's trusted projection, never customer-supplied data.
    None means a duplicate. Exceptions require rollback. This does not admit a Skill 38 turn.
    """
    require(db.in_transaction, 'begin the local outbox transaction first')
    e = verify_claim(proof)
    require(isinstance(e, dict) and e.get('decision') == 'handoff'
            and e.get('conversationResponder') == 'openclaw'
            and e.get('direction') == 'inbound' and e.get('channel') == 'sms'
            and valid_openclaw_entry(e)
            and all(e.get(k) is True for k in ('activeClaim', 'permissionVerified',
                'receivingNumberVerified', 'ownershipVerified')),
            'no authorized exclusive OpenClaw handoff')
    for key in ('tenantId', 'installationId', 'locationId', 'campaignId', 'contactId',
                'conversationId', 'messageId', 'claimId', 'releaseDigest'):
        require(re.fullmatch('[A-Za-z0-9_.:-]{1,256}', text(e,key)), 'invalid identity')
    require(re.fullmatch('[a-f0-9]{64}', e['releaseDigest']), 'invalid release digest')
    require(type(e.get('revision')) is int and e['revision'] > 0
            and type(e.get('expiresAtUnix')) is int and time.time() < e['expiresAtUnix'],
            'stale or missing claim')
    phone = text(e,'phone')
    require(all(re.fullmatch(r'\+[1-9][0-9]{7,14}', v) for v in (phone,text(e,'receivingNumber')))
            and phone != e['receivingNumber'], 'invalid inbound SMS direction')
    route = resolve_route(e['installationId'], e['locationId'], e['campaignId'], e['revision'],
                          e['contactId'], e['conversationId'])
    require(isinstance(route,dict) and all(route.get(k) == e[k] for k in
            ('tenantId','installationId','locationId','campaignId','revision','releaseDigest',
             'receivingNumber','contactId','conversationId','phone'))
            and type(route.get('revision')) is int, 'route scope differs')
    require(route.get('conversationResponder') == 'openclaw'
            and route.get('exclusiveOwner') == 'openclaw_inbound'
            and route.get('humanTakeover') is False and route.get('suppressed') is False
            and route.get('permissionGranted') is True and route.get('hookVerified') is True
            and route.get('playbookActive') is True, 'route disabled or other owner active')
    slug = text(route, 'playbookId')
    require(re.fullmatch('[a-z0-9][a-z0-9-]*', slug)
            and route.get('activeWorkflow') in (None, slug) and 'activeWorkflow' in route,
            'unresolved or conflicting active workflow')
    path = 'conversation-workflows/' + slug + '.md'
    digest = sha256(text(route,'playbookText').encode()).hexdigest()
    require(route.get('registeredPlaybookPath') == route.get('hookPlaybookPath') == path
            and route.get('approvedPlaybookSha256') == digest, 'unregistered or changed playbook')
    hook = text(route,'hookPath')
    require(re.fullmatch('[a-zA-Z0-9_-]+',hook) and route.get('mappedPath') == route.get('mappedId') == hook
            and route.get('mappedAgentId') == text(route,'agentId'), 'invalid mapped route')
    # Only use the verified contact on this fresh route. Untrusted text,
    # sender IDs, placeholders and malformed names are never name sources.
    value = route.get('firstName')
    first = value.strip() if isinstance(value, str) else ''
    if (len(first) > 80 or not first[:1].isalpha() or
            not all(c.isalpha() or c in " -'’." for c in first) or
            first.casefold() in ('null','none','unknown','undefined','n.a.')):
        first = ''
    body = dict(id=hook, match=hook, action='agent', agent_id=route['agentId'],
                model=text(route,'resolvedModel'), wakeMode='now', name=text(route,'name'),
                session_key='hook:ghl:sms:' + e['contactId'],
                messageTemplate='Respond as the Sales agent and reply to this contact via the GHL Conversations API per TOOLS.md',
                deliver=False, timeoutSeconds=300, channel='sms', to=phone, thinking='medium',
                contact_id=e['contactId'], message_id=e['messageId'], first_name=first,
                last_name=text(e,'lastName',True), email=text(e,'email',True), phone=phone,
                subject=text(e,'subject',True), message_body=text(e,'messageBody'),
                location_id=e['locationId'], location_name=text(route,'locationName'))
    # Same namespace as Skill 38's --tenant <location_id>, separate admission table.
    # Repeated code with a NEW provider message ID must be admitted.
    key = sha256(json.dumps(['ghl',e['locationId'],e['messageId']],separators=(',',':')).encode()).hexdigest()
    db.execute('CREATE TABLE IF NOT EXISTS skill87_skill38_hold (event_key TEXT PRIMARY KEY, created INTEGER NOT NULL)')
    now = int(time.time())
    require(now < e['expiresAtUnix'], 'claim expired during route resolution')
    result = db.execute('INSERT INTO skill87_skill38_hold VALUES (?,?) ON CONFLICT(event_key) DO NOTHING', (key, now))
    if result.rowcount == 0:
        return None
    return Handoff(key, hook, path, digest, body)

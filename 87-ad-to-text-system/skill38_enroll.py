"""Operator-only local enrollment. Read existing evidence, never launch or send."""
import argparse
import hmac
import os
from pathlib import Path
import re
import sys
import time

from crm.inbound import E164, STOP, _delivery, _fresh, _timestamp, sms_kind
from isolation import check_lane
from owner_binding import verify_host
from provider_feed import allowed_contact, parse, pilot_contacts, state_dir
from provision import encode, read, save, secure
from release_packet import fingerprint, verify
from skill38_handoff import require
import skill38_installation as host


def candidate(packet_path, record_path, public_key, owner_env):
    verified = verify(packet_path, public_key)
    packet, record = read(packet_path), read(record_path)
    require(fingerprint(packet_path.read_bytes().decode()) == verified['packetSha256']
            and fingerprint(encode(record)) == verified['recordHash'], 'release record mismatch')
    target = check_lane('receiver', dict(os.environ))
    p, = parse(packet['AD_TO_TEXT_LOCATIONS'])
    service, = parse(packet['AD_TO_TEXT_SERVICE_KEYS'])
    require(fingerprint(packet['AD_TO_TEXT_LOCATIONS']) == verified['profileHash']
            and fingerprint(packet['AD_TO_TEXT_SERVICE_KEYS']) == verified['serviceHash']
            and target == record['scope'] == service['scope'] == host.scope()
            and all(target[k] == p['commandOrigin' if k == 'origin' else k] for k in target)
            and hmac.compare_digest(service['keys']['EVENT'], os.environ['AD_TO_TEXT_EVENT_SECRET'])
            and record['authorized'] is True and record['ownerBindingRef'].strip()
            and record['businessName'] == p['companyName'] and p['conversationResponder'] == 'openclaw'
            and p.get('pilotContactIds', []) == pilot_contacts()
            and p['pilotOnly'] is bool(pilot_contacts()), 'owner or installation mismatch')
    verify_host(owner_env, p)
    approval = record['skill38Enrollment']
    require(set(approval) == {'schema','route','probe','readbackUrl'}
            and approval['schema'] == 'ats.skill38-enrollment.v1'
            and approval['readbackUrl'] == os.environ['AD_TO_TEXT_READBACK_URL']
            and secure(approval['readbackUrl'])
            and set(approval['route']) == host.ROUTE_KEYS - {'schema','scope','locationName','releaseDigest'},
            'missing approved readback or mapping')
    route = dict(approval['route'], schema='ats.skill38-route.v1', scope=target,
                 locationName=p['locationName'], releaseDigest=verified['releaseDigest'])
    require(route['receivingNumber'] in p['lines']
            and p.get('openclawAgentId', route['agentId']) == route['agentId'], 'different agent or line')
    return route, approval['probe'], p.get('openclawAgentId')


def check_readback(route, probe, pinned_agent):
    require(set(probe) == {'contactId','conversationId','messageId'} and allowed_contact(probe)
            and all(re.fullmatch('[a-zA-Z0-9_-]{1,160}', v) for v in probe.values()),
            'unapproved readback subject')
    identity = dict(probe, locationId=route['scope']['locationId'], to=route['receivingNumber'])
    campaign = host._campaign(route)
    current = host.snapshot(identity, campaign)
    message = current['message']['record']
    stamp = int(time.time()*1000)
    at = _timestamp(message['dateAdded'])
    for key in ('message','line','contact','conversation'):
        _fresh(current[key], key, stamp, at)
    if message['to'] != identity['to']:
        # A labeled message requires a distinct provider destination observation.
        # No callback is claimed and no message is admitted by this probe.
        require(campaign['messageRead'] == 'managed' and sms_kind(message, webhook=False) == 20,
                'missing independent destination')
        _delivery(dict(message, messageId=probe['messageId']), identity['to'], {message['to']}, current, stamp, at)
    require(message['id'] == probe['messageId'] and message['direction'] == 'inbound'
            and sms_kind(message, webhook=False) is not None
            and all(message[k] == identity[k] for k in ('locationId','contactId','conversationId'))
            and E164.fullmatch(message['from']) and message['from'] != identity['to']
            and isinstance(message.get('body'), str) and bool(message['body'].strip())
            and message.get('status') != 'opt_out' and not STOP.match(message['body']),
            'readback is not the approved inbound')
    ids = dict(locationId=identity['locationId'], receivingNumber=identity['to'],
               contactId=identity['contactId'], conversationId=identity['conversationId'])
    host._validate_policy(route, {'phone':message['from']}, ids, current)
    require((current['ownership']['owner'] == 'none' or pinned_agent == route['agentId'])
            and host._active(route, probe['contactId']) in (None, route['playbookId']),
            'conflicting agent or playbook')


def enroll(packet, record, public_key, owner_env, apply=False):
    route, probe, agent = candidate(packet, record, public_key, owner_env)
    dest = state_dir()/'skill38-route.json'
    exists = os.path.lexists(dest)
    if exists:
        require(host.binding() == route, 'different route already installed')
    if os.path.lexists(host._root()/'skill38-enrolled.json'):
        host._marker(route)
    host._validate_installation(route)
    host._mapped_hook(route)  # Validate the final target without contacting the hook.
    check_readback(route, probe, agent)
    status = 'unchanged' if exists else 'checked'
    if apply is True and not exists:
        host._validate_installation(route)
        save(dest, route)  # exclusive create, fsync, never replace an existing mapping
        require(host.binding() == route, 'installed route mismatch')
        status = 'installed'
    return {'status':status, 'releaseDigest':route['releaseDigest'], 'readbackVerified':True}


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('packet','record','public-key','owner-env','receiver-env'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--apply', action='store_true', help='Create a missing route only after checking it')
    args = parser.parse_args()
    try:
        lane = read(args.receiver_env)
        check_lane('receiver', lane)
        home = str(Path.home())
        os.environ.clear()
        os.environ.update(lane, HOME=home)
        print(encode(enroll(args.packet,args.record,args.public_key,args.owner_env,args.apply)))
    except Exception:
        print('Enrollment refused. Check signed release, owner binding, mapping and live readback.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())

"""Single-attempt Skill 38 queue for an authenticated receiver and pre-bound hook."""
import json
import re
import secrets
import time
from hashlib import sha256
from contextlib import closing
from urllib.request import ProxyHandler, Request, build_opener
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from connection import RefuseRedirect, post
from crm.inbound import blocked
from crm.journal import digest
from crm.responder import load_installation_binding, resolve, valid_openclaw_entry
from provider_feed import allowed_contact, database, installation, parse, source_key, state_dir
from skill38_handoff import prepare_handoff, require


def scope():
    current = installation()
    binding = load_installation_binding(state_dir(), current)
    require(binding.get('conversationResponder') == 'openclaw', 'OpenClaw is not configured')
    return current


def _wire(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()


def _box(target):
    secret = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                  info=b'ats.skill38.outbox.v1\0' + _wire(target)).derive(source_key())
    return AESGCM(secret)


def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS skill87_skill38_queue(
        id TEXT PRIMARY KEY, state TEXT NOT NULL, created INTEGER NOT NULL, expires INTEGER NOT NULL,
        sealed BLOB, pin TEXT NOT NULL)''')
    db.execute('CREATE TABLE IF NOT EXISTS skill87_skill38_hold (event_key TEXT PRIMARY KEY, created INTEGER NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS skill87_skill38_session (thread TEXT PRIMARY KEY, accepted TEXT NOT NULL, created INTEGER NOT NULL)')
    # Only on receiver startup under its exclusive instance lock. Never repeat a possible POST.
    db.execute("UPDATE skill87_skill38_queue SET state='uncertain',sealed=NULL WHERE state='sending'")


def maintain(db, now, retention):
    db.execute("""UPDATE skill87_skill38_queue SET state='expired',sealed=NULL
                  WHERE expires<=? AND state='queued'""", (now,))
    db.execute("""UPDATE skill87_skill38_queue SET sealed=NULL WHERE expires<=? AND sealed IS NOT NULL""",(now,))
    for table in ('skill87_skill38_queue','skill87_skill38_hold','skill87_skill38_session'):
        db.execute('DELETE FROM '+table+' WHERE created<?', (now-retention,))


def session_key(target, route, contact, thread, phone):
    return digest([target, route['campaignId'], route['revision'], route['releaseDigest'],
                   route['receivingNumber'], contact, thread, phone])


def continuation_route(event, lines):
    """Look up a prior successful hook for this exact thread. CC still decides current ownership."""
    from skill38_installation import binding, _marker
    from provider_feed import retention
    try:
        rec = binding()
        path = _marker(rec)
        if not path.is_socket() or not allowed_contact(event) or event['locationId']!=rec['scope']['locationId']:
            return None
        choices = [r for r in lines if (r['campaignId'],r['revision'],r['number'])==
                   (rec['campaignId'],rec['revision'],rec['receivingNumber'])]
        if len(choices)!=1 or event['to']!=rec['receivingNumber']:
            return None
        thread = session_key(rec['scope'],rec,event['contactId'],event['conversationId'],event['from'])
        with closing(database()) as db:
            found=db.execute("""SELECT 1 FROM skill87_skill38_session s
                 JOIN skill87_skill38_queue q ON q.id=s.accepted
                 JOIN webhook w ON w.key=s.accepted
                 WHERE s.thread=? AND s.created>=? AND q.state='hook-accepted' AND w.state='handoff'
                 AND q.pin=? AND q.id!=?""",
                 (thread,int(time.time())-retention(),rec['releaseDigest'],
                  digest(['ghl',event['locationId'],event['messageId']]))).fetchone()
        return choices[0] if found else None
    except Exception:
        return None  # Unguarded threads remain observation-only.


def _authority(request, target, operation):
    require(scope() == target and request['locationId'] == target['locationId'] and allowed_contact(request),
            'current business or contact scope changed')
    result = post('events/inbound', {'schema':'ats.responder-handoff-request.v1',
                  'operation':operation, **request}, signed=True, timeout=8)
    require(isinstance(result,dict) and result.get('schema') == 'ats.responder-handoff.v1'
            and result.get('decision') == 'handoff' and result.get('conversationResponder') == 'openclaw'
            and result.get('authenticated') is True and result.get('receivingLine')==request['receivingNumber']
            and result.get('channel') == 'sms' and result.get('direction') == 'inbound'
            and type(result.get('expiresAtUnix')) is int and time.time() < result['expiresAtUnix'] <= time.time()+90
            and valid_openclaw_entry(result)
            and all(result.get(k) is True for k in ('activeClaim','permissionVerified',
                      'receivingNumberVerified','ownershipVerified'))
            and all(type(result.get(k)) is type(v) and result[k]==v for k,v in {**target,**request}.items())
            and re.fullmatch('[a-f0-9]{64}',result.get('releaseDigest','')),
            'invalid or stale signed EVENT response')
    return result


def redeem(result, event, route, *, continuing=False):
    """Only after the normal signed webhook, delivery, route and CC inbound verification."""
    require(result.get('decision')=='handoff' and result.get('conversationResponder')=='openclaw'
            and result.get('campaignId')==route['campaignId'] and type(result.get('revision')) is int
            and result['revision']==route['revision'] and event['to']==route['number']
            and event['direction']=='inbound', 'unexpected responder handoff')
    data = {k:result[k] for k in ('claimId','conversationResponder','campaignId','revision')}
    data.update({k:event[k] for k in ('locationId','contactId','conversationId','messageId')})
    data.update(receivingNumber=event['to'],phone=event['from'],messageBody=event['body'])
    target = scope()
    proof = _authority(data, target, 'handoff')
    require(proof['priorityCodeMatched'] is (not continuing), 'handoff type changed')
    require(result['expiresAtUnix'] == proof['expiresAtUnix'], 'claim expiry changed')
    return {'decision':'handoff','continuing':continuing,'target':target,'request':data,
            'releaseDigest':proof['releaseDigest'],'expiresAtUnix':proof['expiresAtUnix']}


def enqueue(db, key, result):
    """Caller must clear the webhook in the SAME immediate transaction."""
    target, data = result['target'],result['request']
    now=int(time.time())
    require(db.in_transaction and result['decision']=='handoff' and target==scope()
            and key==digest(['ghl',target['locationId'],data['messageId']])
            and now < result['expiresAtUnix'] <= now+90, 'unbound or stale queue entry')
    nonce=secrets.token_bytes(12)
    sealed=nonce+_box(target).encrypt(nonce,_wire(result),key.encode())
    db.execute("INSERT INTO skill87_skill38_queue VALUES(?,'queued',?,?,?,?)",
               (key,now,result['expiresAtUnix'],sealed,result['releaseDigest']))


class MappedHook:
    """Only a trusted installation launcher can provide this capability. No global lookup."""
    def __init__(self, target, hostname, hook, agent, path, pin, read_route, hook_bearer):
        require(target==scope() and re.fullmatch(r'(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',hostname)
                and re.fullmatch('[a-zA-Z0-9_-]+',hook) and hook not in ('agent','wake')
                and re.fullmatch('[a-f0-9]{64}',pin) and callable(read_route) and callable(hook_bearer),
                'preverified installation-specific hook required')
        self.target=dict(target)
        self.url='https://'+hostname+'/hooks/'+hook
        self.hook,self.agent,self.path,self.pin=hook,agent,path,pin
        self.read_route,self._bearer=read_route,hook_bearer

    def resolve(self, *lookup, request=None):
        route=self.read_route(*lookup,request)
        require(isinstance(route,dict) and all(route.get(k)==v for k,v in self.target.items())
                and route.get('mappedAgentId')==self.agent and route.get('hookPath')==self.hook
                and route.get('registeredPlaybookPath')==self.path and route.get('approvedPlaybookSha256')==self.pin
                and route.get('registeredHookUrl')==self.url and route.get('parallelIngress') is False
                and type(route.get('observedAtMs')) is int and 0<=time.time()*1000-route['observedAtMs']<=15000,
                'different or unverified live mapping')
        return route

    def deliver(self, turn, expires):
        require(turn.hook_path==self.hook and turn.playbook_path==self.path
                and turn.playbook_sha256==self.pin and turn.body['agent_id']==self.agent
                and turn.body['location_id']==self.target['locationId'] and self.target==scope(),
                'destination drift')
        # The capability supplies only this exact installation hook token. No gateway token.
        bearer=self._bearer(self.url)
        require(isinstance(bearer,str) and re.fullmatch('[!-~]{16,4096}',bearer),'missing hook authorization')
        req=Request(self.url,data=_wire(turn.body),headers={'Content-Type':'application/json','User-Agent':'AdToText-Service/1.0'},method='POST')
        req.add_unredirected_header('Authorization','Bearer '+bearer)
        remaining=expires-time.time()
        require(remaining>0,'expired before dispatch')
        with build_opener(ProxyHandler({}),RefuseRedirect()).open(req,timeout=min(8,remaining)) as response:
            require(response.geturl()==self.url and response.status==200 and
                    response.headers.get_content_type()=='application/json','hook did not acknowledge')
            raw=response.read(8193)
            require(len(raw)<=8192 and parse(raw.decode()).get('ok') is True,'invalid hook acknowledgment')


def verified_route(mapped, request, target, pin, expires, continuing):
    job = {**target, **request, 'number':request['receivingNumber'], 'releaseDigest':pin}
    route = mapped.resolve(*(job[k] for k in ('installationId','locationId','campaignId','revision','contactId','conversationId')),request=request)
    evidence = route['responderEvidence']
    owner = evidence['ownership']
    require(owner.get('activeAgentId', mapped.agent) == mapped.agent and
            any(agent.get('id') == mapped.agent and agent.get('responder') == 'openclaw'
                and agent.get('status') == 'active' for agent in evidence['agents']),
            'approved agent unavailable')
    event = dict(job, to=job['number'], owner=owner['owner'], direction='inbound',channel='SMS',
                 **{k:evidence['permission'][k] for k in ('replyPermitted','suppressed','optOut')})
    if 'activeAgentId' in owner:
        event['activeAgentId'] = owner['activeAgentId']
    proof = None

    def readback():
        nonlocal proof
        require(proof is None, 'repeated handoff readback')
        proof = _authority(request,target,'handoff-check')
        require(proof['priorityCodeMatched'] is (not continuing), 'entry changed')
        require(proof['releaseDigest']==pin and proof['expiresAtUnix']==expires,'different claim')
        return proof

    result = resolve(job,event,evidence,callback=readback)
    require(0<=time.time()*1000-route['observedAtMs']<=15000,'policy expired during readback')
    require(proof is not None and result.get('decision')=='route' and
            result.get('configuredResponder')=='openclaw' and result['action']['target']=={
                'type':'openclaw_skill38_playbook','hook':mapped.hook,'playbookRef':mapped.path},
            'no exclusive matching resolver action')
    # Last, so an opt-out that arrived during the reads above still stops delivery and the agent's reply.
    with closing(database()) as db:
        require(not blocked(db,target['locationId'],request['contactId']),'contact opted out')
    return proof,route


def dispatch_one(mapped):
    """No retries after reserving a dispatch. HTTP success only means the hook accepted it."""
    with closing(database()) as db:
        with db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute("""SELECT id,sealed,expires,pin FROM skill87_skill38_queue
                              WHERE state='queued' ORDER BY created,id LIMIT 1""").fetchone()
            if not row:return None
            key,box,expires,pin=row
            db.execute("UPDATE skill87_skill38_queue SET state='sending' WHERE id=?",(key,))
        outcome='blocked'
        try:
            target=scope()
            require(mapped.target==target and time.time()<expires,'stale or wrong installation')
            data=parse(_box(target).decrypt(box[:12],box[12:],key.encode()).decode())
            require(data['target']==target and data['expiresAtUnix']==expires and
                    data['releaseDigest']==pin,'queue altered')
            proof,route=verified_route(mapped,data['request'],target,pin,expires,data['continuing'])
            with db:
                db.execute('BEGIN IMMEDIATE')
                require(db.execute('SELECT state FROM webhook WHERE key=?',(key,)).fetchone()==('handoff',),
                        'webhook conflicted before dispatch')
                turn=prepare_handoff(db,proof,verify_claim=lambda _:proof,resolve_route=lambda *_:route)
            if turn is None:
                outcome='duplicate'
            else:
                outcome='uncertain'
                mapped.deliver(turn,expires)
                outcome='hook-accepted'
        except Exception:
            pass  # Untrusted response details, URLs, tokens and contact data never enter logs.
        with db:
            db.execute("""UPDATE skill87_skill38_queue SET state=?,
                          sealed=CASE WHEN ?='hook-accepted' AND expires>? THEN sealed ELSE NULL END
                          WHERE id=? AND state='sending'""",(outcome,outcome,int(time.time()),key))
            if outcome=='hook-accepted':
                thread=session_key(target,route,proof['contactId'],proof['conversationId'],proof['phone'])
                db.execute('INSERT OR REPLACE INTO skill87_skill38_session VALUES(?,?,?)',
                           (thread,key,int(time.time())))
        return outcome


def run_worker(mapped):
    require(isinstance(mapped,MappedHook),'approved mapped dispatch capability required')
    while True:
        try:
            if dispatch_one(mapped):
                continue
        except Exception:
            # Keep receiver intake available. A crash in sending cannot authorize a retry.
            time.sleep(1)
        time.sleep(1)

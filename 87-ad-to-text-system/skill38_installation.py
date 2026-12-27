"""Receiver-owned, single-installation OpenClaw binding. No client configuration prompts."""
from contextlib import closing, contextmanager
import fcntl
import socketserver
import threading
from hashlib import sha256
import os
from pathlib import Path
import re
import sqlite3
import stat
import time

from crm.journal import digest
from ghl_ingress import live_routes
from provider_feed import allowed_contact, parse, state_dir
from skill38_dispatch import MappedHook, _box, _wire, scope, verified_route
from skill38_handoff import require
from source_reader import snapshot

ROUTE_KEYS = set('schema scope locationName campaignId revision releaseDigest receivingNumber hostname hook '
                 'agentId playbookId playbookSha256 templateSha256 masterFilesDir openclawConfig parallelIngress'.split())


def _read(path, private=False):
    p = Path(path)
    require(p.is_absolute() and p.resolve(strict=True)==p,'untrusted path')
    with os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK),'rb') as f:
        st = os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_uid==os.getuid() and st.st_nlink==1
                and not st.st_mode & (0o077 if private else 0o022),'untrusted file')
        raw = f.read(4*1024*1024+1)
        require(len(raw)<=4*1024*1024,'file too large')
        return raw.decode('utf-8')


def _one(rows):
    rows=list(rows)
    require(len(rows)==1,'missing or conflicting registry entry')
    return rows[0]


def binding():
    return _validate_record(parse(_read(state_dir()/'skill38-route.json',True)))


def _validate_record(rec):
    target = scope()
    require(set(rec)==ROUTE_KEYS and rec['schema']=='ats.skill38-route.v1' and rec['scope']==target
            and type(rec['locationName']) is str and rec['locationName'].strip() and rec['locationName']!=target['locationId']
            and rec['parallelIngress'] is False and type(rec['revision']) is int and rec['revision']>0
            and all(re.fullmatch('[a-f0-9]{64}',rec[k]) for k in ('releaseDigest','playbookSha256','templateSha256'))
            and re.fullmatch('[a-z0-9][a-z0-9-]*',rec['playbookId'])
            and re.fullmatch('[a-zA-Z0-9_-]+',rec['agentId']),'unapproved route')
    config=Path(rec['openclawConfig'])
    require(config==Path(os.environ.get('OPENCLAW_CONFIG',Path.home()/'.openclaw/openclaw.json'))
            and config.name=='openclaw.json','different installation')
    pointer = config.parent/'.skill-38-master-files-dir'
    require(_read(pointer).strip()==rec['masterFilesDir'],'master folder changed')
    return rec


def _campaign(rec):
    route=_one(r for r in live_routes() if r['campaignId']==rec['campaignId'])
    require(route['revision']==rec['revision'] and route['number']==rec['receivingNumber']
            and route['locationId']==rec['scope']['locationId'],'release scope changed')
    return route


def _tunnel(doc, rec, path):
    text=_read(doc,True)
    section=_one(re.findall(r'(?ms)^## Reusable Tunnel Values[ \t]*\r?\n(.*?)(?=^##? |\Z)',text))
    obj=parse(_one(re.findall(r'(?ms)^```(?:json)?[ \t]*\r?\n(.*?)^```[ \t]*$',section)))
    row=_one(r for r in obj['hook_path_registry'] if r['hook_path']==rec['hook'])
    require(obj['public_hostname']==rec['hostname'] and row['channel'].lower()=='sms' and
            row['playbook_path']==path,'hook registry conflict')
    return obj['tunnel_id'], row, obj.get('hooks_token')


def _installed(rec):
    require(binding()==rec,'installation changed')
    return _validate_installation(rec)


def _validate_installation(rec):
    _validate_record(rec)
    _campaign(rec)
    config=parse(_read(rec['openclawConfig'],True))
    hooks=config['hooks']
    name,agent,slug=rec['hook'],rec['agentId'],rec['playbookId']
    item=_one(x for x in hooks['mappings'] if x.get('id')==name or x.get('match',{}).get('path')==name)
    allowed=set('id match action agentId deliver messageTemplate model wakeMode name sessionKey timeoutSeconds'.split())
    template=item['messageTemplate']
    require(hooks['enabled'] is True and hooks.get('path','/hooks')=='/hooks'
            and type(hooks['allowedAgentIds']) is list and agent in hooks['allowedAgentIds']
            and set(item)<=allowed and item['id']==name and item['match']=={'path':name}
            and item['agentId']==agent and item['action']=='agent' and item['deliver'] is False
            and '{{contact_id}}' in item['sessionKey']
            and template.count('--route '+name+' ')==2 and template.count('--route')==2
            and all(flag in template for flag in ('--transport ghl','--identity-db','--outbox'))
            and sha256(template.encode()).hexdigest()==rec['templateSha256']
            and all(term in template.lower() for term in ('mandatory','send','pb_send.py','admit','reply',
                'drafting','not sending','messageid','same channel','do not hardcode sms','conversational-logs',
                'read','append','{{contact_id}}','{{message_id}}','{{location_id}}','{{message_body}}')),
            'hook not authorized or no durable admission')
    agents=config['agents']
    records=[x for x in agents.get('list',[]) if x['id']==agent]
    if not records and isinstance(agents.get('entries'),dict):
        entry=agents['entries'].get(agent)
        require(isinstance(entry,dict) and entry.get('id',agent)==agent,'agent entry mismatch')
        records=[entry]
    record=_one(records)
    defaults=agents.get('defaults',{})
    model=item.get('model',record.get('model',defaults.get('model')))
    if isinstance(model,dict):
        model=model.get('primary')
    require(record.get('enabled',True) is True and isinstance(model,str) and model.strip()
            and '{{' not in model,'unresolved agent')
    workspace=Path(record.get('workspace') or defaults['workspace']).expanduser()
    relative='conversation-workflows/'+slug+'.md'
    a=_tunnel(workspace/'AGENTS.md',rec,relative)
    b=_tunnel(workspace/'TOOLS.md',rec,relative)
    token=hooks['token']
    if token in ('${HOOKS_TOKEN}',{'source':'env','provider':'default','id':'HOOKS_TOKEN'}):
        token=os.environ.get('HOOKS_TOKEN')
    require(a==b and a[0] and isinstance(token,str) and a[2] in (None,token,'${HOOKS_TOKEN}')
            and not token.startswith(('$','{')) and token!=config.get('gateway',{}).get('auth',{}).get('token'),
            'unverified hook credentials')
    root=Path(rec['masterFilesDir'])
    lines=_read(root/'conversation-workflows/registry.md').splitlines()
    rows=[[s.strip().strip('`') for s in line.strip().strip('|').split('|')]
          for line in lines if line.strip().startswith('|')]
    row=_one(r for r in rows if r[0]==slug)
    require(len(row)>=5 and row[4] in (slug+'.md',relative,'['+slug+'.md]('+slug+'.md)'),
            'unbound playbook')
    playbook=_read(root/relative)
    require(sha256(playbook.encode()).hexdigest()==rec['playbookSha256'],'playbook changed')
    return item,model,playbook,token


def _active(rec, contact):
    require(re.fullmatch('[A-Za-z0-9_-]{1,160}',contact),'invalid contact reference')
    folder=Path(rec['masterFilesDir'])/'conversational-logs'
    require(folder.is_dir() and folder.resolve(strict=True)==folder,'conversation logs unavailable')
    logs=[p for p in folder.iterdir() if p.name.startswith(contact+'__') and p.suffix=='.md']
    if not logs:
        return None
    headers=re.findall(r'(?im)^\s*active_workflow[ \t]*:[ \t]*([^\n\r]*)$',_read(_one(logs)))
    return _one(headers).strip() if headers else None


def _validate_policy(rec,request,ids,current):
    permission,owner=current['permission'],current['ownership']
    line=rec['receivingNumber']
    now=int(time.time()*1000)
    for block in (permission,owner):
        require(all(block[k]==v for k,v in ids.items()) and block['evidenceRef']
                and type(block['observedAtMs']) is int and 0<=now-block['observedAtMs']<=15000,
                'stale or conflicting policy')
    require(permission['replyPermitted'] is True and all(permission[k] is False for k in
            ('globalDnd','smsDnd','locationSuppressed','smsOptOut')),'reply prohibited')
    require(owner['owner'] in ('none','openclaw') and
            (owner.get('activeAgentId')==rec['agentId'] if owner['owner']=='openclaw'
             else 'activeAgentId' not in owner),'conflicting ownership')
    contact,receiving=current['contact'],current['line']
    require(contact['verifiedSender']==request['phone'] and contact['contactId']==ids['contactId']
            and contact['locationId']==rec['scope']['locationId']==receiving['locationId'] and
            receiving['phoneNumber']==line and receiving['active'] is True and receiving['smsCapable'] is True,
            'sender or line changed')


def _route(rec, request):
    site={k:rec['scope'][k] for k in ('installationId','locationId')}
    thread={k:request[k] for k in ('contactId','conversationId')}
    ids={**thread,'locationId':site['locationId'],'receivingNumber':rec['receivingNumber']}
    require(allowed_contact(request) and request['campaignId']==rec['campaignId']
            and request['revision']==rec['revision'] and all(request[k]==v for k,v in ids.items()),
            'out of scope')
    line=rec['receivingNumber']
    current=snapshot(dict(thread,locationId=site['locationId'],messageId=request['messageId'],to=line),_campaign(rec),
                     include_first_name=True)
    _validate_policy(rec,request,ids,current)
    permission,owner=current['permission'],current['ownership']
    item,model,playbook,_=_installed(rec)
    ref='conversation-workflows/'+rec['playbookId']+'.md'
    hook=rec['hook']
    active=_active(rec,ids['contactId'])
    require(active in (None,rec['playbookId']),'conflicting workflow')
    agent=rec['agentId']
    name=item.get('name',agent)
    stamp=min(owner['observedAtMs'],permission['observedAtMs'])
    evidence=dict(schema='ats.responder.evidence.v1',observedAtMs=stamp,evidenceRef=permission['evidenceRef'],
        scope=dict(site,**thread,campaignId=rec['campaignId'],revision=rec['revision'],receivingLine=line),
        installation=dict(site,conversationResponder='openclaw',evidenceRef=digest(rec)),
        ownership={k:owner[k] for k in (*ids,'owner','observedAtMs','evidenceRef','activeAgentId') if k in owner},
        permission=dict(replyPermitted=True,suppressed=False,optOut=False),
        agents=[dict(site,id=agent,responder='openclaw',status='active')],
        openclaw=dict(playbookRef=ref,hook=hook,status='active'))
    return dict(rec['scope'],**thread,campaignId=rec['campaignId'],revision=rec['revision'],
        releaseDigest=rec['releaseDigest'],receivingNumber=line,phone=request['phone'],
        conversationResponder='openclaw',exclusiveOwner='openclaw_inbound',humanTakeover=False,
        suppressed=False,permissionGranted=True,hookVerified=True,playbookActive=True,playbookId=rec['playbookId'],
        activeWorkflow=active,playbookText=playbook,approvedPlaybookSha256=rec['playbookSha256'],
        registeredPlaybookPath=ref,hookPlaybookPath=ref,hookPath=hook,mappedPath=hook,mappedId=hook,
        agentId=agent,mappedAgentId=agent,resolvedModel=model,name=name,locationName=rec['locationName'],
        registeredHookUrl='https://'+rec['hostname']+'/hooks/'+hook,parallelIngress=False,
        firstName=(current['contact'].get('firstName') if current['contact'].get('evidenceRef')
                   and type(current['contact'].get('observedAtMs')) is int
                   and 0<=time.time()*1000-current['contact']['observedAtMs']<=15000 else None),
        observedAtMs=stamp,responderEvidence=evidence)


def installed_hook():
    rec=binding()
    _installed(rec)
    return _mapped_hook(rec)


def _mapped_hook(rec):
    def bearer(url):
        require(url=='https://'+rec['hostname']+'/hooks/'+rec['hook'],'hook changed')
        return _installed(rec)[3]
    return MappedHook(rec['scope'],rec['hostname'],rec['hook'],rec['agentId'],
                      'conversation-workflows/'+rec['playbookId']+'.md',rec['playbookSha256'],
                      lambda *args:_route(rec,args[-1]),bearer)


def _root():
    return Path.home()/'.openclaw/state/skill87'


def _enrollment(rec):
    return dict(schema='ats.skill38-enrolled.v1',installationId=rec['scope']['installationId'],
                locationId=rec['scope']['locationId'],agentId=rec['agentId'],hook=rec['hook'],
                playbookRef='conversation-workflows/'+rec['playbookId']+'.md',playbookSha256=rec['playbookSha256'])


def _marker(rec,create=False):
    root=_root()
    if create:
        for parent in (root.parent.parent,root.parent,root):
            require(parent.resolve()==parent,'unexpected enrollment path')
            parent.mkdir(mode=0o700,exist_ok=True)
    st=root.lstat()
    require(root.resolve(strict=True)==root and stat.S_ISDIR(st.st_mode) and
            st.st_uid==os.getuid() and stat.S_IMODE(st.st_mode)==0o700,'invalid private socket directory')
    path=root/'skill38-enrolled.json'
    expected=_enrollment(rec)
    if create and not os.path.lexists(path):
        with os.fdopen(os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600),'wb') as f:
            f.write(_wire(expected)+b'\n')
            f.flush()
            os.fsync(f.fileno())
    require(parse(_read(path,True))==expected and stat.S_IMODE(path.stat().st_mode)==0o600,
            'different enrollment')
    return root/'skill38.sock'


def read_sender_proof(location_id,contact_id,message_id,agent_id,*,refresh=True):
    """Read-only authority for the current same-user mapped hook. Never extend a claim."""
    rec=binding()
    _marker(rec)
    require(refresh is True and location_id==rec['scope']['locationId'] and agent_id==rec['agentId']
            and allowed_contact({'contactId':contact_id}),'not authorized')
    key=digest(['ghl',location_id,message_id])
    path=state_dir()/'source.sqlite'
    st=path.lstat()
    require(path.resolve(strict=True)==path and stat.S_ISREG(st.st_mode)
            and st.st_uid==os.getuid() and not st.st_mode & 0o077,'unsafe queue')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
        def current():
            row=db.execute("""SELECT q.sealed,q.expires,q.pin FROM skill87_skill38_queue q
                     JOIN webhook w ON w.key=q.id JOIN skill87_skill38_hold h ON h.event_key=q.id
                     WHERE q.id=? AND w.state='handoff' AND q.state IN ('sending','hook-accepted')
                     AND q.sealed IS NOT NULL""",(key,)).fetchone()
            require(row and time.time()<row[1] and row[2]==rec['releaseDigest'],'no active proof')
            return row
        box,expires,pin=current()
        target=rec['scope']
        data=parse(_box(target).decrypt(box[:12],box[12:],key.encode()).decode())
        request=data['request']
        require(data['target']==target and data['releaseDigest']==pin and data['expiresAtUnix']==expires
                and request['locationId']==location_id and request['contactId']==contact_id
                and request['messageId']==message_id,'proof binding differs')
        mapped=installed_hook()
        proof,route=verified_route(mapped,request,target,pin,expires,data['continuing'])
        require(current()==(box,expires,pin) and rec==binding()
                and 0<=time.time()*1000-route['observedAtMs']<=15000,'proof changed')
        return dict(proof,playbookRef=mapped.path,playbookSha256=mapped.pin,hook=mapped.hook,agentId=mapped.agent)


def _peer(socket_connection):
    import socket, struct, sys
    if sys.platform=='darwin':
        import ctypes
        libc=ctypes.CDLL(None)
        uid,gid=ctypes.c_uint(),ctypes.c_uint()
        require(libc.getpeereid(socket_connection.fileno(),ctypes.byref(uid),ctypes.byref(gid))==0,
                'cannot verify local peer')
        return uid.value
    if sys.platform.startswith('linux'):
        return struct.unpack('3i',socket_connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]
    raise ValueError('unsupported peer identity')


class _ScopedRead(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            self.connection.settimeout(4)
            require(_peer(self.connection)==os.getuid(),'different local user')
            raw=self.rfile.readline(2049)
            require(len(raw)<=2048 and raw.endswith(b'\n'),'invalid read')
            req=parse(raw.decode('utf-8'))
            fields=('locationId','contactId','messageId','agentId')
            require(set(req)=={'schema',*fields} and req['schema']=='ats.skill38-sender-check.v1'
                    and all(isinstance(req[k],str) and 0<len(req[k])<=256 for k in fields),'invalid request')
            response=read_sender_proof(*(req[k] for k in fields))
        except Exception:
            response={'error':'unavailable'}
        try:
            self.wfile.write(_wire(response)+b'\n')
        except OSError:
            pass


@contextmanager
def receiver_binding():
    """Autoload only this installation's explicit enrollment. Never switch providers."""
    server=None
    mapped=None
    lock=None
    path=None
    inode=None
    try:
        rec=binding()
        path=_marker(rec,create=True)
        lock=os.fdopen(os.open(path.parent/'skill38.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600),'r+b')
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        candidate=installed_hook()
        if os.path.lexists(path):
            st=path.lstat()
            require(stat.S_ISSOCK(st.st_mode) and st.st_uid==os.getuid(),'unexpected socket occupant')
            import socket
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as probe:
                probe.settimeout(0.5)
                try:
                    probe.connect(str(path))
                except ConnectionRefusedError:
                    require(path.lstat().st_ino==st.st_ino,'socket changed')
                    path.unlink()
                else:
                    raise ValueError('active local proof service already owns this path')
        server=socketserver.UnixStreamServer(str(path),_ScopedRead)
        path.chmod(0o600)
        inode=path.lstat().st_ino
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        original=candidate._bearer
        def guarded_bearer(url):
            require(thread.is_alive() and _marker(rec)==path and path.lstat().st_ino==inode and
                    stat.S_IMODE(path.lstat().st_mode)==0o600,'proof service unavailable')
            return original(url)
        candidate._bearer=guarded_bearer
        mapped=candidate
    except Exception:
        # Absent, stale or conflicting configuration disables only OpenClaw dispatch.
        pass
    try:
        yield mapped
    finally:
        if server:
            if mapped:
                server.shutdown()
            server.server_close()
            if path and os.path.lexists(path) and path.lstat().st_ino==inode:
                path.unlink()
        if lock:
            lock.close()

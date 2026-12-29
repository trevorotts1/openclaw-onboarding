"""Synthetic private receiver round trip with both HTTP transports intercepted."""
from contextlib import closing
from email.message import Message
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
import hashlib,hmac,json,os,tempfile,time
from crm.inbound import clear_opt_out
import receiver
import skill38_dispatch as d
import skill38_installation  # noqa: F401  bind its imports before any test patches them


class Reply:
    def __init__(self, url, payload):
        self.url, self.payload, self.status = url,payload,200
        self.headers = Message()
        self.headers['Content-Type']='application/json'
    def __enter__(self): return self
    def __exit__(self,*args): return False
    def read(self,n): return json.dumps(self.payload).encode()[:n]
    def geturl(self):return self.url


class DispatcherTests(TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        env=dict(AD_TO_TEXT_LOCATION_ID='site-test', AD_TO_TEXT_CRM_STATE_DIR=str(root),
                 AD_TO_TEXT_PILOT_ONLY='1',AD_TO_TEXT_PILOT_CONTACT_IDS='["person-test"]',
                 AD_TO_TEXT_CRM_PERMISSION_REVISION='v1',AD_TO_TEXT_PROVIDER='ghl',
                 AD_TO_TEXT_COMPANY_ID='company-test',AD_TO_TEXT_WORKSPACE_ID='workspace-test',
                 AD_TO_TEXT_INSTALLATION_ID='installation-test',AD_TO_TEXT_TENANT_ID='tenant-test',
                 CC_PUBLIC_URL='https://cc.example.invalid',AD_TO_TEXT_SOURCE_RETENTION_DAYS='7',
                 AD_TO_TEXT_EVENT_SECRET='0'*64,AD_TO_TEXT_SOURCE_SECRET='1'*64)
        p=patch.dict(os.environ,env,clear=True)
        p.start();self.addCleanup(p.stop)
        identity=d.installation()
        identity.pop('permissionRevision')
        (root/'identity.json').write_text(json.dumps(identity))
        (root/'installation-responder.json').write_text(json.dumps(
            dict(schema='ats.responder-binding.v1',scope=identity,conversationResponder='openclaw')))
        receiver.initialize()
        self.target=d.scope()
        self.request=dict(locationId='site-test',contactId='person-test',conversationId='thread-test',
                          messageId='message-test',campaignId='offer-test',revision=3,to='+12025550101',pilot=True)
        self.event={**self.request,'from':'+12025550102','body':'EXAM-A-TEST234567','direction':'inbound'}
        self.result=dict(decision='handoff',conversationResponder='openclaw',claimId='lease-test',
                         campaignId='offer-test',revision=3,expiresAtUnix=int(time.time())+65)
        self.hook='https://business.example.invalid/hooks/mock-route'
        self.path='conversation-workflows/mock.md'
        self.pin=hashlib.sha256(b'approved').hexdigest()
        self.route=dict(self.target,contactId='person-test',conversationId='thread-test',campaignId='offer-test',
              revision=3,releaseDigest='e'*64,receivingNumber=self.request['to'],phone=self.event['from'],
              conversationResponder='openclaw',exclusiveOwner='openclaw_inbound',humanTakeover=False,
              suppressed=False,permissionGranted=True,hookVerified=True,playbookActive=True,
              playbookId='mock',activeWorkflow=None,playbookText='approved',approvedPlaybookSha256=self.pin,
              registeredPlaybookPath=self.path,hookPlaybookPath=self.path,hookPath='mock-route',
              mappedPath='mock-route',mappedId='mock-route',agentId='mock',mappedAgentId='mock',
              resolvedModel='mock',name='Example',locationName='Example',registeredHookUrl=self.hook,
              parallelIngress=False,observedAtMs=int(time.time()*1000))
        site=dict(locationId='site-test',installationId='installation-test')
        thread=dict(contactId='person-test',conversationId='thread-test')
        self.route['responderEvidence']=dict(
            schema='ats.responder.evidence.v1',observedAtMs=self.route['observedAtMs'],evidenceRef='mock-ref',
            scope=dict(site,**thread,campaignId='offer-test',revision=3,receivingLine=self.request['to']),
            installation=dict(site,conversationResponder='openclaw',evidenceRef='mock-install'),
            ownership=dict(thread,locationId='site-test',receivingNumber=self.request['to'],owner='openclaw',
                           activeAgentId='mock'),
            permission=dict(replyPermitted=True,suppressed=False,optOut=False),
            agents=[dict(site,id='mock',responder='openclaw',status='active',mode='auto-pilot')],
            openclaw=dict(playbookRef=self.path,hook='mock-route',status='active'))
        self.turns=[];self.calls=[];self.nonces=set()
        self.mapped=d.MappedHook(self.target,'business.example.invalid','mock-route','mock',self.path,
                                 self.pin,lambda *args:self.route,lambda url:'mock-token-for-test')
        for name, action in [('connection.urllib.request.build_opener',self.cc),('skill38_dispatch.build_opener',self.hook_response)]:
            p=patch(name); p.start().return_value.open.side_effect=action
            self.addCleanup(p.stop)

    def cc(self,req,timeout):
        self.assertEqual(req.full_url,'https://cc.example.invalid/api/ad-to-text/events/inbound')
        signed=b'ats.v2\nevents/inbound\n'+req.get_header('X-ats-time').encode()+b'\n'+req.data
        self.assertEqual(req.get_header('X-ats-signature'),hmac.new(b'0'*64,signed,'sha256').hexdigest())
        data=json.loads(req.data)
        nonce=data.pop('requestNonce')
        self.assertNotIn(nonce,self.nonces); self.nonces.add(nonce)
        self.assertEqual(data.pop('serviceScope'),self.target)
        self.assertEqual(data.pop('schema'),'ats.responder-handoff-request.v1')
        self.calls.append(data.pop('operation'))
        self.assertEqual(len(data),11)
        return Reply(req.full_url,{**self.target,**self.result,**data,'schema':'ats.responder-handoff.v1',
            'authenticated':True,'receivingLine':data['receivingNumber'],'channel':'sms','direction':'inbound',
            'activeClaim':True,'permissionVerified':True,'priorityCodeMatched':True,'receivingNumberVerified':True,
            'ownershipVerified':True,'releaseDigest':'e'*64,
            **({'priorityCodeMatched':False,'continuationVerified':True}
               if data['messageId']=='message-next' else {})})

    def hook_response(self,req,timeout):
        self.assertEqual(req.full_url,self.hook)
        self.assertEqual(req.unredirected_hdrs.get('Authorization'),'Bearer mock-token-for-test')
        self.turns.append(json.loads(req.data))
        return Reply(req.full_url,{'ok':True})

    def queue(self,continuing=False):
        route={**self.request,'number':self.request['to']}
        claim=d.redeem(self.result,self.event,route,continuing=continuing)
        with closing(d.database()) as db,db:
            db.execute("INSERT INTO webhook VALUES(?,?,?,?,?,?,?,?,?)",
                       (receiver.event_key(self.request),'mock','continuation' if continuing else 'waiting',
                        int(time.time()),int(time.time())+75,
                        b'mock','key','sig',json.dumps(self.request)))
        with patch.object(receiver,'process',return_value=claim):
            if not continuing:
                with patch.object(receiver,'live_routes',return_value=[route]):
                    self.assertEqual(receiver.guard_response(self.request),{'decision':'record-only'})
                    receiver.process.assert_not_called()
            self.assertTrue(receiver.maintain())
            receiver.process.assert_called_once()
            self.assertEqual(receiver.dispatch(self.request)['decision'],'review')
        with closing(d.database()) as db:
            self.assertEqual(db.execute('SELECT state,raw,request FROM webhook WHERE key=?', (receiver.event_key(self.request),)).fetchone(),('handoff',None,None))
            sealed=db.execute('SELECT sealed FROM skill87_skill38_queue WHERE id=?',(receiver.event_key(self.request),)).fetchone()[0]
            for field in ('body','from','to','contactId','conversationId'):
                self.assertNotIn(self.event[field].encode(),sealed)

    def test_signed_queue_once(self):
        self.queue()
        receiver.initialize()
        self.assertEqual(d.dispatch_one(self.mapped),'hook-accepted')
        self.assertIsNone(d.dispatch_one(self.mapped))
        self.assertEqual(self.calls,['handoff','handoff-check'])
        self.assertEqual(len(self.turns),1)
        self.assertEqual(len(self.turns[0]),24)
        self.assertEqual(self.turns[0]['message_id'],'message-test')
        self.assertEqual(self.turns[0]['to'],self.event['from'])

    def test_other_scope_or_human(self):
        self.queue()
        self.route['humanTakeover']=True
        self.assertEqual(d.dispatch_one(self.mapped),'blocked')
        self.assertFalse(self.turns)

    def test_resolver_conflict(self):
        self.queue()
        self.route['responderEvidence']['openclaw']['hook']='other'
        self.assertEqual(d.dispatch_one(self.mapped),'blocked')
        self.assertFalse(self.turns)

    def test_unknown_cannot_replay(self):
        self.queue()
        with patch.object(self.mapped,'deliver',side_effect=TimeoutError):
            self.assertEqual(d.dispatch_one(self.mapped),'uncertain')
        receiver.initialize()
        self.assertIsNone(d.dispatch_one(self.mapped))
        self.assertFalse(self.turns)

    def _fixture(self):
        root=d.state_dir()
        home=root/'.openclaw'
        home.mkdir()
        os.environ['HOME']=str(root)
        def write(path,obj):
            path.write_text(json.dumps(obj) if isinstance(obj,dict) else obj)
            path.chmod(0o600)
        template=('MANDATORY SEND pb_send.py admit --route mock-route --identity-db file '
                  'pb_send.py reply --route mock-route --transport ghl --outbox file drafting NOT sending messageId SAME channel '
                  'do NOT hardcode SMS conversational-logs read append {{contact_id}} {{location_id}} '
                  '{{message_id}} {{message_body}}')
        record=dict(schema='ats.skill38-route.v1',scope=self.target,locationName='Example',campaignId='offer-test',revision=3,
                    releaseDigest='e'*64,receivingNumber=self.request['to'],hostname='business.example.invalid',
                    hook='mock-route',agentId='mock',playbookId='mock',playbookSha256=self.pin,
                    templateSha256=hashlib.sha256(template.encode()).hexdigest(),masterFilesDir=str(root),
                    openclawConfig=str(home/'openclaw.json'),parallelIngress=False)
        write(root/'skill38-route.json',record)
        write(home/'.skill-38-master-files-dir',str(root))
        playbooks=root/'conversation-workflows'
        playbooks.mkdir()
        (root/'conversational-logs').mkdir()
        write(playbooks/'registry.md','| mock | Test | test | yes | mock.md | x | x | x |')
        write(playbooks/'mock.md','approved')
        item=dict(id='mock-route',match=dict(path='mock-route'),action='agent',agentId='mock',deliver=False,
                  name='Example',messageTemplate=template,sessionKey='hook:ghl:sms:{{contact_id}}')
        oc=dict(hooks=dict(enabled=True,mappings=[item],allowedAgentIds=['mock'],token='mock-token-for-test'),
                agents=dict(list=[dict(id='mock',workspace=str(root),model='mock')]))
        write(home/'openclaw.json',oc)
        tunnel=dict(public_hostname=record['hostname'],tunnel_id='tunnel-test',
                    hook_path_registry=[dict(hook_path='mock-route',channel='SMS',playbook_path=self.path)])
        for filename in ('AGENTS.md','TOOLS.md'):
            write(root/filename,'## Reusable Tunnel Values\n```json\n'+json.dumps(tunnel)+'\n```\n')
        ids=dict(locationId='site-test',contactId='person-test',conversationId='thread-test',
                 receivingNumber=self.request['to'],observedAtMs=int(time.time()*1000),evidenceRef='mock')
        policy=dict(permission=dict(ids,replyPermitted=True,globalDnd=False,smsDnd=False,
                                    locationSuppressed=False,smsOptOut=False),
                    ownership=dict(ids,owner='openclaw',activeAgentId='mock'),
                    contact=dict(ids,verifiedSender=self.event['from']),
                    line=dict(ids,phoneNumber=self.request['to'],active=True,smsCapable=True))
        routes=[dict(self.request,number=self.request['to'],prefix='EXAM')]
        return root,home,record,write,playbooks,policy,routes

    def test_receiver_accepts_only_the_bound_keyed_agent(self):
        import skill38_installation as host
        from skill38_handoff import Refused
        _,home,record,write,_,_,routes=self._fixture()
        path=home/'openclaw.json'
        config=json.loads(path.read_text())
        entry=config['agents']['list'][0]
        with patch.object(host,'live_routes',return_value=routes):
            baseline=host._validate_installation(record)
            keyed={k:v for k,v in entry.items() if k!='id'}
            config['agents']={'entries':{'mock':keyed}}
            write(path,config)
            self.assertEqual(host._validate_installation(record),baseline)
            for entries in ({'other':keyed},{'mock':dict(keyed,id='other')},
                            {'mock':dict(keyed,enabled=False)}):
                config['agents']={'entries':entries}
                write(path,config)
                with self.assertRaises(Refused):
                    host._validate_installation(record)

    def _dispatch_contact(self, contact, *, continuing=False):
        import skill38_installation as host
        import source_reader as source
        record, policy, routes = self.contact_fixture
        self.queue(continuing=continuing)
        def policy_read(scope, operation, lookup):
            self.assertEqual(operation, 'policy')
            return dict(lookup=lookup, readback=policy)
        with patch.object(host, 'live_routes', return_value=routes), \
                patch.object(source, 'registered_number', return_value=None), \
                patch.object(source, 'message_read', return_value={}), \
                patch.object(source, 'conversation_read', return_value={}), \
                patch.object(source, 'request_read', side_effect=policy_read), \
                patch.object(source, 'HighLevel') as api:
            api.return_value.active_number.return_value = {'phoneNumber': self.request['to'], 'capabilities': {'sms': True}}
            api.return_value.request.return_value = {'contact': contact}
            result = d.dispatch_one(host._mapped_hook(record))
            api.return_value.request.assert_called_once_with('GET', '/contacts/' + self.request['contactId'])
            return result

    def _contact(self):
        _, _, record, _, _, policy, routes = self._fixture()
        routes[0]['messageRead'] = 'message'
        self.contact_fixture = record, policy, routes
        return dict(id=self.event['contactId'], locationId=self.event['locationId'], phone=self.event['from'], dnd=False)

    def test_verified_first_name_reaches_hook(self):
        self.assertEqual(self._dispatch_contact(dict(self._contact(), firstName='Renée')), 'hook-accepted')
        self.assertEqual(self.turns[0]['first_name'], 'Renée')

    def test_missing_then_declined_first_name_preserves_reply(self):
        contact = self._contact()
        self.assertEqual(self._dispatch_contact(contact), 'hook-accepted')
        self.assertEqual(self.turns[0]['first_name'], '')
        self.request['messageId'] = 'message-next'
        self.event.update(messageId='message-next', body='I prefer not to share a name. Which times are open?')
        self.result['claimId'] = 'next-lease'
        self.assertEqual(self._dispatch_contact(contact, continuing=True), 'hook-accepted')
        self.assertEqual(self.turns[1]['session_key'], self.turns[0]['session_key'])
        self.assertEqual(self.turns[1]['first_name'], '')
        self.assertEqual(self.turns[1]['message_body'], self.event['body'])

    def test_foreign_contact_name_never_reaches_hook(self):
        other = dict(self._contact(), id='other-contact', firstName='Renée')
        self.assertEqual(self._dispatch_contact(other), 'blocked')
        self.assertEqual(self.turns, [])

    def test_installed_binding_and_scoped_read(self):
        import socket, socketserver
        import skill38_installation as host
        root,home,record,write,playbooks,policy,routes=self._fixture()
        # A short relative Unix socket path works even on long mounted worktrees.
        previous=Path.cwd()
        os.chdir(root)
        self.addCleanup(os.chdir,previous)
        real_server=socketserver.UnixStreamServer
        def short_server(path,handler):
            return real_server(os.path.relpath(path),handler)
        def check(**overrides):
            req=dict(schema='ats.skill38-sender-check.v1',locationId='site-test',contactId='person-test',
                     messageId='message-test',agentId='mock')
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
                s.settimeout(3)
                s.connect('.openclaw/state/skill87/skill38.sock')
                s.sendall(json.dumps({**req,**overrides}).encode()+b'\n')
                with s.makefile('rb') as reader:
                    return json.loads(reader.readline())
        def snapshot_now(*args,**kwargs):
            # A real read is stamped when taken; one stamp from setup expires after 15 s on a slow runner.
            for block in policy.values():block['observedAtMs']=int(time.time()*1000)
            return policy
        with patch.object(host,'live_routes',return_value=routes),patch.object(host,'snapshot',side_effect=snapshot_now), \
                patch.object(socketserver,'UnixStreamServer',side_effect=short_server):
            with host.receiver_binding() as mapped:
                self.assertIsNotNone(mapped)
                following=dict(self.event,messageId='message-next',body='What time?')
                self.assertEqual(receiver.classify(following,routes)[0],'observe')
                self.queue()
                self.assertEqual(check(),{'error':'unavailable'})
                self.assertEqual(d.dispatch_one(mapped),'hook-accepted')
                result=check()
                self.assertEqual(result['playbookRef'],self.path)
                self.assertEqual(result['hook'],'mock-route')
                self.assertEqual(result['messageBody'],self.event['body'])
                with closing(d.database()) as db,db:
                    receiver.record_opt_out(db,'site-test','person-test')
                self.assertEqual(check(),{'error':'unavailable'})  # Skill 38's turn check, before admit and reply
                with closing(d.database()) as db,db:
                    clear_opt_out(db,'site-test','person-test')
                self.assertEqual(check()['messageBody'],self.event['body'])
                with closing(d.database()) as db,db:
                    receiver.record_hold(db,'site-test','person-test','unsure','can I stop by?')
                self.assertEqual(check(),{'error':'unavailable'})  # a hold stops the turn too
                with closing(d.database()) as db,db:
                    receiver.release(db,'site-test','person-test')
                self.assertEqual(check()['messageBody'],self.event['body'])
                self.assertEqual(check(agentId='other'),{'error':'unavailable'})
                self.assertEqual(check(contactId='other'),{'error':'unavailable'})
                with patch.object(host,'_peer',return_value=os.getuid()+1):
                    try:
                        self.assertEqual(check(),{'error':'unavailable'})
                    except (BrokenPipeError,ConnectionResetError):
                        pass  # The server can close untrusted peers before reading their request.
                policy['ownership']['owner']='human'
                self.assertEqual(check(),{'error':'unavailable'})
                policy['ownership']['owner']='openclaw'
                self.assertEqual(receiver.classify(following,routes)[0],'continuation')
                self.assertEqual(receiver.classify(dict(following,body='STOP'),routes)[0],'observe')
                self.assertEqual(receiver.classify(dict(following,body=self.event['body']),routes)[0],'waiting')
                for k,v in (('from','+12025550109'),('conversationId','other'),('contactId','other')):
                    self.assertEqual(receiver.classify({**following,k:v},routes)[0],'observe')
                self.event=following
                self.request['messageId']='message-next'
                self.result['claimId']='next-lease'
                self.queue(continuing=True)
                self.assertEqual(d.dispatch_one(mapped),'hook-accepted')
                follow=check(messageId='message-next')
                self.assertIs(follow['priorityCodeMatched'],False)
                self.assertIs(follow['continuationVerified'],True)
                write(playbooks/'mock.md','changed')
                self.assertEqual(check(),{'error':'unavailable'})
                self.assertEqual(len(self.turns),2)
            self.assertTrue((home/'state/skill87/skill38-enrolled.json').is_file())
            self.assertFalse((home/'state/skill87/skill38.sock').exists())
            with host.receiver_binding() as missing:
                self.assertIsNone(missing)

    # An opt-out holds the contact in our receiver. Only the provider reads and CC posts are stubbed.
    def _wire_line(self):
        import ghl_ingress as ingress
        line=dict(self.request,number=self.request['to'],prefix='EXAM')
        parsed=lambda raw,*_:(json.loads(raw),'proof')
        for target,value in (('receiver.verified_event',parsed),('ghl_ingress.verified_event',parsed),
                             ('receiver.live_routes',lambda:[line]),('ghl_ingress.live_routes',lambda:[line])):
            p=patch(target,side_effect=value);p.start();self.addCleanup(p.stop)
        observed={k:{} for k in ('message','contact','line','permission','ownership')}
        self.reads=[]
        for name,value in (('snapshot',lambda identity,route:self.reads.append(identity['messageId']) or observed),
                           ('confirm_delivery',lambda *_:observed),
                           ('receive',lambda *_,**__:{'decision':'record-only'})):
            p=patch.object(ingress,name,side_effect=value);p.start();self.addCleanup(p.stop)

    def _arrive(self,message,body):
        event=dict(self.event,messageId=message,body=body,type='InboundMessage',messageType='SMS',
                   dateAdded=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
        receiver.enqueue(json.dumps(event).encode(),'sig','kid')

    def _drain(self):
        while receiver.maintain():
            pass

    def _state(self,message):
        with closing(d.database()) as db:
            return db.execute('SELECT state FROM webhook WHERE key=?',
                              (receiver.event_key(dict(self.request,messageId=message)),)).fetchone()[0]

    def _nothing_dispatched(self):
        self.assertEqual((self.calls,self.turns),([],[]))
        with closing(d.database()) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM skill87_skill38_queue').fetchone()[0],0)

    def _native(self):
        (d.state_dir()/'installation-responder.json').unlink()

    def test_opt_out_holds_every_later_text_across_restarts_until_a_person_clears_it(self):
        import subprocess,sys
        self._wire_line()
        for native in (False,True):
            with self.subTest(native=native):
                if native:self._native()
                tag='native-' if native else 'external-'
                self._arrive(tag+'1','please stop texting me')
                self._drain()
                receiver.initialize()  # restart
                self.reads.clear()
                for message,body in ((tag+'2','EXAM-A-TEST234567'),(tag+'3','actually what time?')):
                    self._arrive(message,body)
                    receiver.initialize()
                    if native and message.endswith('2'):
                        self.assertEqual(receiver.guard_response(dict(self.request,messageId=message)),
                                         {'decision':'record-only'})
                    self._drain()
                self.assertEqual(self._state(tag+'2'),'record-only')
                self.assertNotIn(tag+'2',self.reads)  # refused before any provider read or claim
                self._nothing_dispatched()
                done=subprocess.run([sys.executable,'-B','-m','crm.inbound','person-test'],capture_output=True,
                                    text=True,cwd=Path(receiver.__file__).parent,timeout=30)
                self.assertEqual(done.stdout.strip(),'cleared',done.stderr)
                with closing(d.database()) as db:
                    self.assertFalse(receiver.opted_out(db,'site-test','person-test'))

    def test_texts_arriving_together_cannot_slip_past_the_opt_out(self):
        import threading
        self._wire_line()
        for native in (False,True):
            with self.subTest(native=native):
                if native:self._native()
                tag='native-' if native else 'external-'
                together=[threading.Thread(target=self._arrive,args=(tag+n,body))
                          for n,body in (('a','EXAM-A-TEST234567'),('b','STOP'))]
                for thread in together:thread.start()
                for thread in together:thread.join()
                if native:  # the native workflow asks the guard for its own text
                    self.assertEqual(receiver.guard_response(dict(self.request,messageId=tag+'a')),
                                     {'decision':'record-only'})
                self._drain()
                self.assertEqual(self._state(tag+'a'),'record-only')
                self._nothing_dispatched()
                with closing(d.database()) as db,db:
                    self.assertTrue(clear_opt_out(db,'site-test','person-test'))

    def _command(self,*args):
        import subprocess,sys
        done=subprocess.run([sys.executable,'-B','-m','crm.inbound',*args],capture_output=True,text=True,
                            cwd=Path(receiver.__file__).parent,timeout=30)
        self.assertEqual(done.returncode,0,done.stderr)
        return done.stdout.strip()

    def _blocked(self):
        with closing(d.database()) as db:
            return receiver.blocked(db,'site-test','person-test')

    def _claimable(self,message,body,native):
        """Deliver one text and report whether the receiver went on to claim or hand it off."""
        with patch.object(receiver,'process',return_value={'decision':'record-only'}) as process:
            self._arrive(message,body)
            receiver.initialize()  # restart
            if native and body.startswith('EXAM'):
                self.assertEqual(receiver.guard_response(dict(self.request,messageId=message)),
                                 {'decision':'record-only'})
            self._drain()
        # Only the claim path passes expected=; the observation-only pass never claims.
        return any(call.kwargs.get('expected',{}).get('messageId')==message and not call.kwargs.get('observe')
                   for call in process.call_args_list)

    def test_a_stop_or_held_text_and_the_next_three_are_only_recorded(self):
        self._wire_line()
        for native in (False,True):
            if native:self._native()
            for n,(body,kind) in enumerate((('stop texting me','stop'),('please remove me','asked'),
                                            ('can I stop by? 301-555-0188','unsure'),
                                            ('zzqx blorp','unsure'))):   # only a word off the list
                with self.subTest(native=native,kind=kind):
                    tag=f'{int(native)}-{n}-'
                    self._arrive(tag+'0',body)
                    self._drain()
                    receiver.initialize()
                    with closing(d.database()) as db:  # an unclear text from somebody the bot never had leaves the CRM switch alone
                        self.assertEqual(db.execute("SELECT state FROM stop_enforce WHERE contact='person-test'")
                                         .fetchall()[0][0],'done' if kind=='unsure' else 'pending')
                    for i,later in enumerate(('EXAM-A-TEST234567','what time?','EXAM-A-TEST234567'),1):
                        read=self._claimable(tag+str(i),later,native)
                        if later.startswith('EXAM'):
                            self.assertFalse(read)
                            self.assertEqual(self._state(tag+str(i)),'record-only')
                    self._nothing_dispatched()
                    listing=self._command('--held')
                    if kind=='stop':
                        self.assertEqual(listing,'nobody is held')
                    else:
                        self.assertIn('person-test | '+kind,listing)
                        self.assertNotIn('0188',listing)  # no phone number, even one the customer typed
                        self.assertEqual(receiver.status()['held'],1)
                    self.assertEqual(self._command('person-test'),'cleared')
                    self.assertNotIn('held',receiver.status())
                    self.assertTrue(self._claimable(tag+'back','EXAM-A-TEST234567',native))

    def _issues(self):
        with closing(d.database()) as db:
            return db.execute("SELECT campaign,revision FROM inbound_issue WHERE reason='stop-unclear'").fetchall()

    def test_the_owner_notice_lasts_as_long_as_the_hold(self):
        self._wire_line()
        self._arrive('n-1','can I stop by?')
        self.assertEqual(self._issues(),[(self.request['campaignId'],self.request['revision'])])
        with closing(d.database()) as db,db:
            db.execute("UPDATE inbound_issue SET observed=1")
            db.execute("UPDATE maybe_stop SET at=1")
        receiver.initialize()  # the sweep that ages everything else out
        self.assertEqual(len(self._issues()),1)
        self.assertTrue(self._blocked())
        self.assertEqual(self._command('person-test'),'cleared')
        self.assertEqual(self._issues(),[])

    def _source(self):
        from crm.inbound import stop_source
        with closing(d.database()) as db:
            return stop_source(db,'site-test','person-test')

    def test_each_recorded_stop_says_who_made_it_and_a_person_wins(self):
        self._wire_line()
        for body,extra,expected in (('stop texting me',{},'customer'),('hello',{'status':'opt_out'},'person')):
            with self.subTest(expected=expected):
                event=dict(self.event,messageId=expected,body=body,type='InboundMessage',messageType='SMS',
                           dateAdded=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),**extra)
                receiver.enqueue(json.dumps(event).encode(),'sig','kid')
                receiver.initialize()  # restart
                self.assertEqual(self._source(),expected)
                self.assertEqual(self._command('person-test'),'cleared')
                self.assertIsNone(self._source())
        self._arrive('both-1','STOP')
        self.assertEqual(self._command('person-test','--stop'),'recorded as opted out')
        self._arrive('both-2','STOP')
        self.assertEqual(self._source(),'person')

    def test_a_flag_on_a_later_text_never_changes_the_stored_source(self):
        self._wire_line()
        def flagged(message):
            event=dict(self.event,messageId=message,body='what time?',status='opt_out',type='InboundMessage',
                       messageType='SMS',dateAdded=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
            receiver.enqueue(json.dumps(event).encode(),'sig','kid')
        for name,first,expected in (('customer',lambda: self._arrive('c-stop','STOP'),'customer'),
                                    ('person',lambda: self._command('person-test','--stop'),'person'),
                                    ('flag',lambda: None,'person')):
            with self.subTest(first=name):
                first()
                flagged(name+'-flag')
                receiver.initialize()  # restart
                self._arrive(name+'-start','START')  # releases a hold only; lifting a stop is not this unit's
                self.assertEqual(self._source(),expected)
                self.assertTrue(self._blocked())
                self.assertEqual(self._command('person-test'),'cleared')

    def test_a_stop_table_from_before_sources_keeps_its_rows_as_a_persons(self):
        from crm.inbound import _holder,record_opt_out
        with closing(d.database()) as db,db:
            db.execute('DROP TABLE IF EXISTS opt_out')
            db.execute('CREATE TABLE opt_out(contact TEXT PRIMARY KEY, at INTEGER NOT NULL)')
            db.execute('INSERT INTO opt_out VALUES(?,1)',(_holder('site-test','person-test'),))
        self.assertEqual(self._source(),'person')
        with closing(d.database()) as db,db:
            record_opt_out(db,'site-test','person-test','customer')
            record_opt_out(db,'site-test','another','customer')
            self.assertEqual(db.execute('SELECT count(*) FROM opt_out').fetchone()[0],2)
        self.assertEqual(self._source(),'person')

    def test_a_second_reason_never_overwrites_the_first(self):
        self._wire_line()
        route=(self.request['campaignId'],self.request['revision'])
        def reasons():
            with closing(d.database()) as db:
                return sorted(r for r, in db.execute('SELECT reason FROM inbound_issue'))
        def delivery():
            with closing(d.database()) as db,db:
                db.execute('INSERT OR REPLACE INTO inbound_issue VALUES(?,?,?,?)',
                           (*route,'delivery_readback_missing',int(time.time()*1000)))
        both=['delivery_readback_missing','stop-unclear']
        delivery()
        self._arrive('r-1','can I stop by?')
        self.assertEqual(reasons(),both)
        self.assertEqual(self._command('person-test'),'cleared')
        self.assertEqual(reasons(),both[:1])
        with closing(d.database()) as db,db:
            db.execute('DELETE FROM inbound_issue')
        self._arrive('r-2','can I stop by?')
        delivery()
        self.assertEqual(reasons(),both)

    def test_only_the_contacts_own_start_releases_a_hold_and_never_an_opt_out(self):
        self._wire_line()
        self._arrive('s-1','please remove me')
        self._arrive('s-2','start monday')
        self.assertTrue(self._blocked())
        self._arrive('s-3',' Start ')
        self.assertTrue(self._blocked())  # until the CRM switch reads off
        with patch('crm.highlevel.HighLevel'),patch('crm.dnd.release',return_value='released'):
            receiver.stop_once()
        self.assertFalse(self._blocked())
        self._drain()
        self.assertEqual(self._state('s-3'),'record-only')
        self.assertNotIn('s-3',self.reads)
        self._nothing_dispatched()
        self._arrive('s-4','please remove me')
        self._arrive('s-3',' Start ')  # a redelivery must not lift the newer hold
        self.assertTrue(self._blocked())
        old=dict(self.event,messageId='s-5',body='start',type='InboundMessage',messageType='SMS',
                 dateAdded=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(time.time()-600)))
        receiver.enqueue(json.dumps(old).encode(),'sig','kid')
        self.assertTrue(self._blocked())
        self.assertEqual(self._command('person-test','--stop'),'recorded as opted out')
        self._arrive('s-6','unstop')
        self.assertTrue(self._blocked())
        self.assertEqual(self._command('--held'),'nobody is held')

    def test_the_ads_own_code_excuses_nothing(self):
        self._wire_line()
        self.assertTrue(self._claimable('c-1','EXAM-A-TEST234567 how much is it?',False))
        self.assertFalse(self._blocked())
        for n,body in enumerate(('EXAM-A-TEST234567 can I stop by?','can I stop by? (exam-a-test234567)',
                                 'EXAM-A-TEST234567. please remove me','EXAM-A-TEST234567. stop texting me')):
            with self.subTest(body=body):
                self.assertFalse(self._claimable(f'c-{n+2}',body,False))
                self.assertTrue(self._blocked())
                self.assertEqual(self._command('person-test'),'cleared')

    def test_a_hold_beats_texts_arriving_together_and_claims_in_flight(self):
        import threading
        self._wire_line()
        together=[threading.Thread(target=self._arrive,args=(n,body))
                  for n,body in (('t-a','EXAM-A-TEST234567'),('t-b','can I stop by?'))]
        for thread in together:thread.start()
        for thread in together:thread.join()
        self._drain()
        self.assertEqual(self._state('t-a'),'record-only')
        self._nothing_dispatched()
        self.assertEqual(self._command('person-test'),'cleared')
        self._native()
        self._arrive('f-a','EXAM-A-TEST234567')
        claimed=dict(decision='claimed',campaignId='offer-test',revision=3,code='EXAM-A-TEST234567',variant='A')
        def late_hold(*_,**__):
            self._arrive('f-b','please remove me')
            return claimed
        with patch.object(receiver,'process',side_effect=late_hold):
            self.assertEqual(receiver.dispatch(dict(self.request,messageId='f-a')),{'decision':'record-only'})
        self.assertEqual(self._state('f-a'),'record-only')
        self._nothing_dispatched()

    def test_opt_out_that_lands_while_a_claim_is_in_flight_wins(self):
        self._wire_line()
        handoff=d.redeem(self.result,self.event,dict(self.request,number=self.request['to']))
        self.calls.clear()
        claimed=dict(decision='claimed',campaignId='offer-test',revision=3,code='EXAM-A-TEST234567',variant='A')
        for native,outcome in ((False,handoff),(True,claimed)):
            with self.subTest(native=native):
                if native:self._native()
                message='native-a' if native else 'external-a'
                self._arrive(message,'EXAM-A-TEST234567')
                def late_stop(*_,**__):
                    self._arrive(message+'-stop','STOP')
                    return outcome
                with patch.object(receiver,'process',side_effect=late_stop):
                    self.assertEqual(receiver.dispatch(dict(self.request,messageId=message)),
                                     {'decision':'record-only'})
                self.assertEqual(self._state(message),'record-only')
                self._nothing_dispatched()
                with closing(d.database()) as db,db:
                    self.assertTrue(clear_opt_out(db,'site-test','person-test'))

    def test_opt_out_after_the_turn_is_queued_stops_delivery(self):
        self.queue()
        self._wire_line()
        self._arrive('message-stop','quit it')
        self.assertEqual(d.dispatch_one(self.mapped),'blocked')
        self.assertEqual(self.turns,[])

    def test_native_cannot_be_redeemed(self):
        with self.assertRaises(ValueError):
            d.redeem(dict(self.result,decision='claimed'),self.event,self.request)
        self.assertFalse(self.calls)

    def test_signed_enrollment_checks_live_policy_before_exclusive_install(self):
        import sqlite3
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat,PrivateFormat,NoEncryption
        from crm.registered_lines import provision_lines,RECORD
        import provider_feed as feed
        from provision import encode,ACTIONS
        from release_packet import prepare,fingerprint
        from skill38_enroll import enroll
        root,home,route,write,_,policy,routes=self._fixture()
        dest=root/'skill38-route.json'
        dest.unlink()
        target=self.target
        line=route['receivingNumber']
        probe={k:self.request[k] for k in ('contactId','conversationId','messageId')}
        source='https://source.example.invalid/read'
        os.environ.update(AD_TO_TEXT_GHL_ROUTES=str(root/'routes'),AD_TO_TEXT_SYNC_SCOPES=str(root/'sync'),
                          AD_TO_TEXT_READBACK_URL=source,GOHIGHLEVEL_LOCATION_ID=target['locationId'])
        observed=int(time.time())
        routes[0].update(messageRead='managed',enabled=True,observedAt=observed,expiresAt=observed+100,evidenceRef='mock',
            adText='Hi! I saw your ad. Can you tell me more?')
        write(root/'routes',dict(scope=target,campaigns=routes))
        scope=feed.scope_of(dict(routes[0],provider='ghl'))
        write(root/'sync',encode([scope]))
        pin,key,os.environ[RECORD]=provision_lines(os.environ,target,[line],'EVENT',True,['person-test'])
        write(pin,encode(key))
        db=root/'cc.sqlite'
        with closing(sqlite3.connect(db)) as c:
            c.executescript("""
            CREATE TABLE workspaces (id,company_id,archived_at);
            INSERT INTO workspaces VALUES ('workspace-test','company-test',NULL);
            CREATE TABLE companies (id);
            INSERT INTO companies VALUES ('company-test');
            CREATE TABLE company_ghl_bindings (company_id,ghl_location_id);
            INSERT INTO company_ghl_bindings VALUES ('company-test','site-test');
            """)
        entry=dict(target,kind='self',subjects=['owner-test'])
        env=dict(DATABASE_PATH=str(db),MC_TENANT_ID=target['tenantId'],MC_COMPANY_ID=target['companyId'],
                 MC_INSTALLATION_ID=target['installationId'],CC_PUBLIC_URL=target['origin'],
                 AD_TO_TEXT_PILOT_ONLY='1',OPENCLAW_OWNER_CHAT_ID='chat-test',
                 MC_TENANT_REGISTRY_JSON=encode({'cc.example.invalid':entry}))
        write(root/'host','\n'.join(k+'='+v for k,v in env.items()))
        profile=dict(target,ownerSubject='owner-test',ownerChatId='chat-test',companyName='Example',
                     locationName='Example',commandOrigin=target['origin'],pilotOnly=True,pilotContactIds=['person-test'],
                     lines=[line],conversationResponder='openclaw',openclawAgentId='mock',enabled=False)
        keys={k:'b'*64 for k in ACTIONS}
        keys['EVENT']=os.environ['AD_TO_TEXT_EVENT_SECRET']
        server=dict(AD_TO_TEXT_ENABLED='0',AD_TO_TEXT_STOP_BUILDS='1',AD_TO_TEXT_LOCATIONS=encode([profile]),
                    AD_TO_TEXT_SERVICE_KEYS=encode([dict(scope=target,keys=keys)]),
                    AD_TO_TEXT_CENTRAL_ORIGIN='https://central.example.invalid')
        write(root/'server.json',server)
        stage=fingerprint(encode(server))
        write(root/'staged.json',dict(schema='ats.install.v2',scope=target,sha256=stage,pilot=True))
        proposed={k:v for k,v in route.items() if k not in ('schema','releaseDigest','scope','locationName')}
        record=dict(scope=target,channel='pilot',businessName='Example',authorized=True,stageSha256=stage,
                    centralOrigin=server['AD_TO_TEXT_CENTRAL_ORIGIN'],ccRevision='a'*40,onboardingRevision='b'*40,
                    skill38Enrollment=dict(schema='ats.skill38-enrollment.v1',route=proposed,probe=probe,readbackUrl=source))
        for field in ('authorization','backup','rollback','ownerBinding','provider','retention','privateRoutes'):
            record[field+'Ref']='test'
        write(root/'record',record)
        signing=Ed25519PrivateKey.generate()
        write(root/'signer',signing.private_bytes(Encoding.PEM,PrivateFormat.PKCS8,NoEncryption()).decode())
        write(root/'key',signing.public_key().public_bytes(Encoding.PEM,PublicFormat.SubjectPublicKeyInfo).decode())
        from release_packet import validate
        def check(selected, approval):
            staged=dict(server,AD_TO_TEXT_LOCATIONS=encode([selected]))
            stamp=fingerprint(encode(staged))
            write(root/'server.json',staged)
            write(root/'staged.json',dict(schema='ats.install.v2',scope=target,sha256=stamp,pilot=True))
            validate(root,dict(approval,stageSha256=stamp),root/'signer',root/'key')
        bare={k:v for k,v in record.items() if k!='skill38Enrollment'}
        for responder in ('native_ghl','crm_sender_pro'):
            selected=dict(profile,conversationResponder=responder)
            selected.pop('openclawAgentId')
            check(selected,bare)
            with self.assertRaisesRegex(ValueError,'Only an OpenClaw'):
                check(selected,record)
        with self.assertRaisesRegex(ValueError,'OpenClaw release'):
            check(profile,bare)
        for updates in (dict(probe=dict(probe,contactId='other')),dict(readbackUrl='http://example.invalid/read'),
                        dict(route=dict(proposed,agentId='other')),dict(route=dict(proposed,parallelIngress=True)),
                        dict(route=dict(proposed,masterFilesDir='relative')),dict(route=dict(proposed,receivingNumber='+12025550199'))):
            altered=dict(record,skill38Enrollment=dict(record['skill38Enrollment'],**updates))
            with self.subTest(fields=list(updates)), self.assertRaises(ValueError):
                check(profile,altered)
        receipt=prepare(root,record,root/'signer',root/'packet',root/'key')
        args=(root/'packet',root/'record',root/'key',root/'host')
        policy['conversation']=dict(observedAtMs=observed*1000,evidenceRef='test',record=dict(
            locationId='site-test',contactId='person-test',id=probe['conversationId']))
        policy['message']=dict(record=dict(self.event,id=probe['messageId'],messageType='SMS',dateAdded=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(observed))),
                               observedAtMs=observed*1000,evidenceRef='message')
        def reply(req,timeout):
            self.assertEqual(req.full_url,source)
            data=json.loads(json.loads(req.data)['payload'])
            self.assertEqual(data['operation'],'snapshot')
            return Reply(source,feed.signed(dict(scope,kind='snapshot',requestNonce=data['nonce'],lookup=data['lookup'],
                readback=policy,sentAt=observed,verified=True,evidenceRef='probe')))
        with patch('source_reader.build_opener') as opener:
            opener.return_value.open.side_effect=reply
            self.assertEqual(enroll(*args)['status'],'checked')
            self.assertFalse(dest.exists())
            policy['ownership']['owner']='human'
            with self.assertRaises(ValueError): enroll(*args,apply=True)
            self.assertFalse(dest.exists())
            policy['ownership']['owner']='openclaw'
            labeled=policy['message']['record']
            labeled.update(to='provider label',messageType='CUSTOM_SMS',conversationProviderId='custom')
            policy['delivery']=dict(labeled,kind='inbound-sms-destination',channel='SMS',to=line,
                                     observedAtMs=observed*1000,evidenceRef='destination',recipientLabel=labeled['to'])
            self.assertEqual(enroll(*args,apply=True)['status'],'installed')
            self.assertEqual(dest.stat().st_mode&0o777,0o600)
            self.assertEqual(json.loads(dest.read_text()),dict(route,releaseDigest=receipt['releaseDigest']))
            self.assertEqual(enroll(*args,apply=True)['status'],'unchanged')
            write(root/'record',dict(record,businessName='other'))
            with self.assertRaises(ValueError): enroll(*args,apply=True)
            self.assertEqual(opener.return_value.open.call_count,4)
            write(root/'record',record)
            policy['message']['record']['status']='opt_out'
            with self.assertRaises(ValueError): enroll(*args)
            policy['message']['record']['status']=None
            policy['message']['record']['body']='STOP'
            with self.assertRaises(ValueError): enroll(*args)
            policy['message']['record']['body']=self.event['body']
        self.assertFalse(self.calls or self.turns)

#!/usr/bin/env python3
"""Client-owned launch stages. No messages, provider calls, or readiness fabrication."""
from __future__ import annotations
import argparse, hashlib, json, os, re, secrets, sqlite3, subprocess, sys, tempfile, uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '23-ai-workforce-blueprint/scripts'))
from workforce_state import read, update, atomic_write, lock
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared-utils"))
from canonical_slug import canonical_dept_slug
from service_env import read_env, encode_assignment
from company_identity_guard import check as company_identity_problems
from private_host import is_private_host


def now(): return datetime.now(timezone.utc).isoformat()
def public_origin(value):
    import ipaddress
    p = urlsplit(value)
    if p.scheme != 'https' or not p.hostname or p.username or p.password or p.query or p.fragment or p.path not in ('', '/'):
        raise ValueError('an explicit public HTTPS origin is required')
    if p.hostname == 'localhost' or p.hostname.endswith(('.localhost', '.local')):
        raise ValueError('local hostname is not a public invitation origin')
    # An IP literal is never an invitation origin, global or not: it cannot
    # present a certificate for the registered tenant hostname. Testing only
    # is_global let a public address such as 8.8.8.8 through.
    try:
        ipaddress.ip_address(p.hostname)
    except ValueError:
        pass
    else:
        raise ValueError('an invitation origin must be a hostname, not an IP address')
    return 'https://' + p.netloc.lower()


def initialize(path, slug, name, email, env):
    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', slug): raise ValueError('invalid client slug')
    # Item 06: an ABSENT owner email is a PENDING state, not an installation
    # error — identity allocation must proceed so the launch gate can classify
    # it. Never invent a sign-in identity to satisfy this check.
    if not name.strip(): raise ValueError('explicit installation owner name is required')
    # Item 59: never seed a template placeholder company; the real name/slug comes from the interview.
    bad = company_identity_problems({'companyName': name}, {}, slug) + (['placeholder company id in MC_COMPANY_ID'] if env.get('MC_COMPANY_ID') and company_identity_problems({'companyId': env['MC_COMPANY_ID']}, {}) else [])
    if bad: raise ValueError('refusing placeholder company identity: ' + '; '.join(bad))
    email = str(email or '').strip()
    # A supplied address that is not one syntactically valid email is treated
    # as not supplied (pending), never stored; the pending+ path is unchanged.
    if email and not email.startswith('pending+') and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        email = ''
    def mutate(s):
        for key in ('companySlug', 'clientSlug'):
            if s.get(key) and s[key] != slug: raise ValueError('existing company slug conflicts; refusing identity replacement')
        fresh = is_uninitialized(s)
        for key, variable in [('companyId','MC_COMPANY_ID'), ('tenantId','MC_TENANT_ID'), ('installationId','MC_INSTALLATION_ID')]:
            value = env.get(variable)
            if s.get(key) and value and s[key] != value: raise ValueError(key + ' conflicts with installation configuration')
            if not s.get(key):
                if key == 'companyId' and not fresh and not value and not s.get('launchBootstrap'):
                    raise ValueError('existing state needs explicit canonical MC_COMPANY_ID; refusing to invent legacy ownership')
                s[key] = value or str(uuid.uuid4())
            if s[key] == 'default': raise ValueError('default identity cannot provision a client')
        s.setdefault('companySlug', slug); s.setdefault('clientSlug', slug)
        s.setdefault('companyName', name)
        # Item 06: placeholder-only replacement with conflict refusal.
        #   empty  -> pending (no identity invented)
        #   existing pending+/empty + a confirmed address -> replaced
        #   existing confirmed + the same address -> idempotent
        #   existing confirmed + a pending+ placeholder -> confirmed WINS (a
        #     placeholder can never downgrade a real address)
        #   existing confirmed + a DIFFERENT confirmed address -> conflict, refuse
        _cur = str(s.get('contactEmail') or '').strip()
        _new = str(email or '').strip()
        if not _new:
            s['contactEmail'] = _cur
        elif _cur == _new:
            pass
        elif _cur.startswith('pending+') or not _cur:
            s['contactEmail'] = _new
        elif _new.startswith('pending+'):
            pass
        else:
            raise ValueError('contactEmail conflict; refusing overwrite of a confirmed owner address')
        if env.get('OPENCLAW_OWNER_NAME', '').strip(): s.setdefault('ownerName', env['OPENCLAW_OWNER_NAME'].strip())
        # DONE-4: never write an explicit false onto a state that already shows a
        # finished client. A completion receipt or a recorded buildCompletedAt is
        # that proof; the absent flag stays absent rather than re-judging them.
        if (s.get('interviewComplete') is not True and not s.get('buildCompletedAt')
                and not (Path(path).parent/'company-discovery/interview-completion-receipt.json').is_file()):
            s.setdefault('interviewComplete', False)
        s.setdefault('buildId', str(uuid.uuid4()))
        s.setdefault('launchBootstrap', {'version':1, 'createdAt':now(), 'status':'identity-allocated'})
        # A requested hostname is not proof that DNS/tunnel exists. The strict
        # authenticated verifier alone promotes it into commandCenterPublicOrigin.
        # Configured public URL wins (CC_PUBLIC_URL operator override, then the
        # tunnel-ingress canonical MC_TENANT_PUBLIC_URL); the slug default is a
        # candidate only, never a verified receipt (provision/invite enforce that).
        # Seeded on EVERY initialize, not only a fresh one: an existing box with no
        # commandCenterUrl otherwise exports an empty CC_TUNNEL_EXPECTED_HOST and
        # create-tunnel.sh aborts before its POST. setdefault never overwrites.
        s.setdefault('commandCenterUrl', public_origin((env.get('CC_PUBLIC_URL') or '').strip() or env.get('MC_TENANT_PUBLIC_URL') or 'https://'+slug+'.zerohumanworkforce.com'))
        lane = env.get('ONBOARDING_LANE') or ('standard-first' if fresh else None)
        if lane and lane not in ('standard-first', 'legacy'): raise ValueError('ONBOARDING_LANE must be standard-first or legacy')
        if lane and s.get('buildType') and s['buildType'] != lane:
            raise ValueError('existing lane requires the explicit prebuild legacy-conversion workflow')
        if lane: s.setdefault('buildType', lane)
        if fresh and lane == 'standard-first':
            # This is the operator's actual fresh-install invocation under the
            # standard-first installation policy, never owner interview consent.
            import pwd
            s['operatorConsent'] = dict(decision='prebuild',source='operator-prebuild',decidedAt=now(),decidedBy=pwd.getpwuid(os.getuid()).pw_name,sessionId=s['installationId']+':initial-install',policyVersion='interview-launch.v1',requestedAction='fresh-standard-first-install')
        s.setdefault('interviewLaunch', {})['status'] = 'provisioning-pending'
    update(path, mutate)


def env_read(path):
    return read_env(path)


def is_uninitialized(state):
    # Only known operational metadata can precede first identity allocation.
    # Preserve a historical resume-runner stub, never reset answers or IDs.
    allowed = {'stateRevision', 'commandCenterStatus', 'commandCenterFailureReason'}
    if (type(state.get('stateRevision', 0)) is not int or state.get('stateRevision', 0) < 0
            or state.get('commandCenterStatus', 'failed') != 'failed'
            or not isinstance(state.get('commandCenterFailureReason', ''), str)):
        return False
    if set(state).issubset(allowed):return True
    if not set(state).issubset(allowed | {'buildId','completionVerification'}):return False
    receipt=state.get('completionVerification')
    keys={'version','buildId','companyId','status','checkedAt','unmetRequirements','inputDigest','artifactDigest'}
    if not isinstance(receipt,dict) or set(receipt)!=keys:return False
    build_id=state.get('buildId')
    try:
        parsed=uuid.UUID(build_id)
        checked=datetime.fromisoformat(receipt['checkedAt'])
    except (ValueError,TypeError,AttributeError):return False
    if str(parsed)!=build_id or parsed.version!=4 or checked.tzinfo is None:return False
    from workforce_completion import evaluate, input_digest
    return (type(receipt['version']) is int and receipt['version']==1
            and receipt['buildId']==build_id and receipt['companyId'] is None
            and receipt['status']=='pending' and receipt['artifactDigest'] is None
            and receipt['inputDigest']==input_digest({})
            and receipt['unmetRequirements']==evaluate({}))


def inspect_installation(path, app):
    state = read(path)
    values = env_read(app / '.env.local')
    dbpath = Path(values.get('DATABASE_PATH') or app / 'mission-control.db')
    if not dbpath.is_absolute(): dbpath = app / dbpath
    dbstatus = 'missing'
    if dbpath.exists() and dbpath.stat().st_size:
        with sqlite3.connect(dbpath.resolve().as_uri() + '?mode=ro', uri=True) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            dbstatus = 'schema-ready' if {'companies','workspaces','tasks'} <= tables else 'schema-incomplete'
            if is_uninitialized(state) and 'companies' in tables:
                ids = {row[0] for row in db.execute("SELECT id FROM companies WHERE id != 'default'")}
                configured = values.get('MC_COMPANY_ID')
                if ids and (not configured or ids != {configured}):
                    raise ValueError('Existing database has company data without a matching canonical identity; refusing fresh adoption')
    fresh = is_uninitialized(state)
    needs_identity = fresh or (bool(state.get('companyId')) and dbstatus != 'schema-ready')
    status = 'initialize' if needs_identity else ('resume-launch' if state.get('launchBootstrap') and state.get('interviewComplete') is not True else 'update')
    return {'status':status, 'databaseStatus':dbstatus, 'databasePath':str(dbpath.resolve()),
            'requiresInitialization':needs_identity,
            'companyId':state.get('companyId'), 'companySlug':state.get('companySlug') or state.get('clientSlug')}


def verify_company_config(value, company_id, slug):
    """Every present alias must corroborate the same explicit owner."""
    if not isinstance(value, dict): raise ValueError('company config identity conflict: expected an object')
    identities=[value[key] for key in ('companyId','company_id','id') if key in value]
    if not identities or any(not isinstance(value,str) or not value.strip() or value!=company_id for value in identities):
        raise ValueError('company config identity conflict: canonical ownership is missing or inconsistent')
    slugs=[value[key] for key in ('companySlug','company_slug','slug') if key in value]
    if any(not isinstance(value,str) or not value.strip() or value!=slug for value in slugs):
        raise ValueError('company config slug conflict')


def provision(path, app, root, env):
    s = read(path); target = app / '.env.local'
    with lock(target):
        values = env_read(target); original_values=dict(values)
        def preserve(key, value):
            if values.get(key) and values[key] != value: raise ValueError(key + ' conflicts with this installation')
            values[key] = value
        for key, variable in [('companyId','MC_COMPANY_ID'), ('tenantId','MC_TENANT_ID'), ('installationId','MC_INSTALLATION_ID')]:
            preserve(variable, s[key])
        preserve('COMPANY_SLUG', s['companySlug'])  # Item 59: .env.local carries the same real slug; a different one is a split, reported not overwritten
        preserve('OPENCLAW_WORKSPACE_PATH', str(Path(path).resolve().parent))
        preserve('OPENCLAW_WORKSPACE_ROOT', str(Path(path).resolve().parent))
        preserve('WORKFORCE_BUILD_STATE_PATH', str(Path(path).resolve()))
        preserve('OPENCLAW_ROOT', str(root.resolve()))
        values.setdefault('OPENCLAW_SKILL23_SCRIPTS', str(Path(__file__).resolve().parents[2]/'23-ai-workforce-blueprint/scripts'))
        company = Path(env.get('ZERO_HUMAN_COMPANY_DIR') or s.get('companyRoot') or values.get('ZERO_HUMAN_COMPANY_DIR') or Path(path).resolve().parent / 'zero-human-company' / s['companySlug']).resolve()
        if s.get('companyRoot') and Path(s['companyRoot']).resolve() != company: raise ValueError('company root conflict')
        def database_path(value):
            selected = Path(value)
            return (selected if selected.is_absolute() else app / selected).resolve()
        stored_db = values.get('DATABASE_PATH')
        ambient_db = env.get('DATABASE_PATH')
        if stored_db and ambient_db and database_path(stored_db) != database_path(ambient_db):
            raise ValueError('DATABASE_PATH conflicts with this installation')
        values['DATABASE_PATH'] = str(database_path(stored_db or ambient_db or 'mission-control.db'))
        preserve('ZERO_HUMAN_COMPANY_DIR', str(company))
        company.mkdir(parents=True, exist_ok=True)
        config = company/'company-config.json'
        if config.exists():
            existing = json.loads(config.read_text())
            verify_company_config(existing,s['companyId'],s['companySlug'])
        else:
            if any(company.iterdir()): raise ValueError('nonempty company root lacks a matching identity config; refusing adoption')
            atomic_write(config, {**{k:s[k] for k in ('companyId','companySlug','companyName')},'name':s['companyName'],'slug':s['companySlug']})
        catalog = Path(__file__).resolve().parents[2]/'22-book-to-persona-coaching-leadership-system/persona-categories.json'
        canonical = json.loads(catalog.read_text())
        if not canonical.get('personas'): raise ValueError('canonical persona catalog missing')
        contexts = json.loads(values.get('MC_PERSONA_COMPANY_CONTEXTS_JSON') or '{}')
        context = dict(companyRoot=str(company),companyConfig=str(config),companySlug=s['companySlug'],personaCatalog=str(catalog))
        if s['companyId'] in contexts:
            existing_context=contexts[s['companyId']]
            if existing_context.get('companySlug')!=s['companySlug'] or Path(existing_context.get('companyRoot','')).resolve()!=company:
                raise ValueError('existing persona context belongs to a different company root/slug')
            for key in ('companyConfig','personaCatalog'):
                if not Path(existing_context.get(key,'')).is_absolute() or not Path(existing_context[key]).is_file():
                    raise ValueError('existing persona context path unavailable: '+key)
            verify_company_config(json.loads(Path(existing_context['companyConfig']).read_text()),s['companyId'],s['companySlug'])
        else: contexts[s['companyId']] = context
        values['MC_PERSONA_COMPANY_CONTEXTS_JSON'] = json.dumps(contexts,separators=(',',':'))
        values.setdefault('MC_TENANT_SESSION_SECRET', secrets.token_urlsafe(48))
        # The existing installer owns API token generation and agent mirroring.
        if not values.get('MC_API_TOKEN'): raise ValueError('client API token must be provisioned before tenant configuration')
        candidate = env.get('MC_TENANT_PUBLIC_URL') or values.get('MC_TENANT_PUBLIC_URL') or s.get('commandCenterUrl')
        if candidate:
            origin = public_origin(candidate); host = urlsplit(origin).hostname
            registry = json.loads(values.get('MC_TENANT_REGISTRY_JSON') or env.get('MC_TENANT_REGISTRY_JSON') or '{}')
            registration = dict(kind='self', **{k:s[k] for k in ('tenantId','companyId','installationId')})
            if host in registry:
                if any(registry[host].get(k) != v for k,v in registration.items()): raise ValueError('public host is registered to a different identity')
            else:
                # LINK-G: no email list. Cloudflare's list is the only list; the
                # Command Center accepts any verified token for this host, so a
                # second copy here could only drift and lock the owner out.
                registry[host] = dict(registration)
            values['MC_TENANT_REGISTRY_JSON'] = json.dumps(registry,separators=(',',':'))
            preserve('MC_TENANT_PUBLIC_URL', origin)
        replace_env(app, target, {k:v for k,v in values.items() if original_values.get(k)!=v or k.endswith('_JSON')})
    def record(current):
        if any(current.get(k)!=s.get(k) for k in ('companyId','installationId','tenantId')): raise ValueError('identity changed while provisioning')
        current['companyRoot'] = str(company)
        current['launchBootstrap']['status'] = 'service-configured'
        current['launchBootstrap']['serviceEnvPath'] = str(target.resolve())
        if candidate: current['commandCenterUrl'] = origin  # candidate only; never a verified receipt
    update(path,record)


def replace_env(app, target, updates):
    text = target.read_text() if target.exists() else ''
    lines = [line for line in text.splitlines() if line.split('=',1)[0].strip() not in updates]
    lines.extend(encode_assignment(k, v) for k,v in updates.items())
    fd, temporary = tempfile.mkstemp(dir=app, prefix='.launch-env-')
    with os.fdopen(fd,'w') as handle:
        handle.write('\n'.join(lines)+'\n'); handle.flush(); os.fsync(handle.fileno())
    os.replace(temporary,target); target.chmod(0o600)


def access_login(origin):
    """One unauthenticated, non-following request: (status, Location) of the public root.

    The root, not /interview: the interview page is the client's bypass path
    (LINK-A), so a bypass application there answers 200 with no login to read.
    The root always sits behind the Access application, so it still proves the
    login exists."""
    import urllib.request, urllib.error
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs): return None
    # Cloudflare answers the stock Python-urllib agent with 403 before Access runs.
    request=urllib.request.Request(origin+'/',headers={'User-Agent':'openclaw-onboarding/interview-launch'})
    try:
        with urllib.request.build_opener(NoRedirect()).open(request,timeout=15) as response: return response.status, None
    except urllib.error.HTTPError as exc: return exc.code, exc.headers.get('Location')


def register_access(path, app, fetch=None):
    """Fill the public host's Cloudflare Access issuer/audience from its live login redirect.
    Issuer and audience are the only requirements: the owner's email list is Cloudflare's,
    never a second copy here, and a placeholder contact address never blocks the interview.
    Present values are kept; a conflicting one is refused, never replaced. A reachable host
    with no Access login records dashboardLogin: pending-operator and succeeds (the dashboard
    link still works on the box); a registry rewrite returns True, a no-op False."""
    s = read(path); target = app / '.env.local'
    with lock(target):
        values = env_read(target)
        origin = public_origin(values.get('MC_TENANT_PUBLIC_URL') or s.get('commandCenterUrl') or '')
        host = urlsplit(origin).hostname
        registry = json.loads(values.get('MC_TENANT_REGISTRY_JSON') or '{}')
        reg = registry.get(host)
        if not isinstance(reg, dict) or any(reg.get(k) != s.get(k) for k in ('tenantId','companyId','installationId')):
            raise ValueError('public host is not registered to this installation; run provision first')
        # Loopback aliases registered to the same installation carry the same identity.
        ident = {k: reg.get(k) for k in ('kind','tenantId','companyId','installationId')}
        hosts = [host] + [h for h in registry if h != host and is_private_host(h) and isinstance(registry.get(h), dict)
                          and all(registry[h].get(k) == v for k, v in ident.items())]
        if all(registry[h].get('issuer') and registry[h].get('audience') for h in hosts): return False
        status, location = (fetch or access_login)(origin)
        login = urlsplit(location or '')
        kid = dict(parse_qsl(login.query)).get('kid', '')
        if (status not in (302, 303, 307) or login.scheme != 'https'
                or not re.fullmatch(r'[a-z0-9-]+\.cloudflareaccess\.com', login.netloc)
                or login.path != '/cdn-cgi/access/login/'+host or not re.fullmatch(r'(?:[0-9a-f]{32}){1,2}', kid)):
            if status in (301, 302, 303, 307, 308):
                # A redirect that is not THIS host's Access login is ambiguous
                # (a captive portal, a wrong app, a downgrade): refuse rather
                # than record a login the operator would wrongly trust.
                raise ValueError(origin+'/ did not answer with this host\'s Cloudflare Access login (HTTP '+str(status)+', '+(login.hostname or 'no host')+')')
            # No login at all (200 / 403 / anything else): record it for the
            # operator and succeed. The interview link is the client's key and
            # does not sign in through Cloudflare, so an absent login blocks
            # nobody's interview — it only means the dashboard has no Access
            # step yet, which the operator must know.
            update(path, lambda current: current.update(dashboardLogin='pending-operator'))
            return False
        derived = {'issuer': 'https://'+login.netloc, 'audience': kid}
        for h in hosts:
            for k, v in derived.items():
                if registry[h].get(k) and registry[h][k] != v: raise ValueError('registered Access '+k+' for '+h+' conflicts with the live login; refusing replacement')
            registry[h] = {**registry[h], **derived}
        replace_env(app, target, {'MC_TENANT_REGISTRY_JSON': json.dumps(registry, separators=(',',':'))})
    return True


def bind_database(path, app):
    s = read(path); values = env_read(app/'.env.local'); dbpath = Path(values['DATABASE_PATH'])
    if not dbpath.is_absolute(): dbpath = app/dbpath
    db = sqlite3.connect(dbpath.resolve().as_uri()+'?mode=rw', uri=True)
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT id,slug FROM companies WHERE id=? OR slug=?',(s['companyId'],s['companySlug'])).fetchall()
        if any(r!=(s['companyId'],s['companySlug']) for r in row): raise ValueError('company database identity conflict')
        db.execute('INSERT OR IGNORE INTO companies(id,name,slug) VALUES(?,?,?)',(s['companyId'],s['companyName'],s['companySlug']))
    db.close()
    # B19 (2026-12-13): branding must agree in BOTH stores. The database row
    # above carries companyName; the CC runtime config (config/company-config
    # .json) shipped with the template placeholder "Your Company" and the
    # fresh-install path never wrote the owner name into it, so cc-health-check
    # reported company_branding DEGRADED (config vs database mismatch).
    # Replace ONLY the exact shipped placeholder — never an operator-set or
    # reconciled name — and never invent a name when state carries none.
    config_path=app/'config'/'company-config.json'
    if config_path.is_file() and s.get('companyName'):
        try:
            config=json.loads(config_path.read_text(encoding='utf-8'))
        except (ValueError,OSError):
            config=None
        if isinstance(config,dict) and config.get('companyName')=='Your Company':
            config['companyName']=s['companyName']
            tmp=config_path.with_suffix('.json.tmp')
            tmp.write_text(json.dumps(config,indent=2)+'\n',encoding='utf-8')
            os.replace(tmp,config_path)
    update(path,lambda current: current['launchBootstrap'].update(status='company-bound',databasePath=str(dbpath)))


def prebuild(path, app, root):
    s=read(path)
    # A finished interview does not by itself skip the prebuild: return early only
    # when the foundation is already done. A pending, failed or absent foundation
    # is completed here (the prebuild script decides the same way).
    foundation=s.get('standardPrebuild')
    if s.get('interviewComplete') is True and isinstance(foundation,dict) and foundation.get('status')=='done': return
    if s.get('buildType') != 'standard-first':
        if s.get('buildType') == 'legacy': return
        raise ValueError('onboarding lane pending: explicitly configure ONBOARDING_LANE and operator consent')
    consentfile=os.environ.get('ONBOARDING_OPERATOR_CONSENT_FILE')
    if not consentfile:
        if not s.get('operatorConsent'): raise ValueError('standard-first requires explicit operator consent file')
        consentfile=str(Path(path).parent/'.standard-prebuild-operator-consent.json')
        atomic_write(consentfile,s['operatorConsent'])
    skills_root=Path(__file__).resolve().parents[2]
    engine=skills_root/'scripts/prebuild-standard-workforce.py'
    if not engine.is_file(): engine=root/'scripts/prebuild-standard-workforce.py'
    if not engine.is_file(): raise ValueError('delivered prebuild engine missing from selected installation scripts')
    values=env_read(app/'.env.local'); company=Path(s['companyRoot'])
    (company/'departments').mkdir(parents=True,exist_ok=True)
    child=dict(os.environ,STANDARD_FIRST_ONBOARDING='1',ONBOARDING_SKILLS_ROOT=str(skills_root),SKILL23_SCRIPTS_DIR=str(skills_root/'23-ai-workforce-blueprint/scripts'),MC_COMPANY_ID=s['companyId'],ZERO_HUMAN_COMPANY_DIR=str(company),OPENCLAW_WORKSPACE_ROOT=str(Path(path).parent))
    command=[sys.executable,str(engine),'--operator-consent-file',consentfile,'--company-dir',str(company),'--departments-dir',str(company/'departments'),'--company-slug',s['companySlug'],'--company-name',s['companyName'],'--build-state-file',str(path),'--db',values['DATABASE_PATH'],'--apply','--json']
    subprocess.run(command,env=child,check=True)
    # Verify the current materialization and same-company board after every resume.
    s=read(path); slugs=s['standardPrebuild']['prebuiltDepartments']; artifacts=[]
    chosen=company/'departments.json'
    artifacts.append({'path':'departments.json','sha256':hashlib.sha256(chosen.read_bytes()).hexdigest()})
    with sqlite3.connect(Path(values['DATABASE_PATH']).resolve().as_uri()+'?mode=rw',uri=True) as db:
        # Runtime reconciliation may project master-orchestrator as ceo. Match
        # canonical identities on both sides, after restricting board ownership.
        owned_slugs = {
            canonical_dept_slug(row[0]) for row in db.execute(
                'SELECT slug FROM workspaces WHERE company_id=? AND archived_at IS NULL',
                (s['companyId'],),
            )
        }
        for slug in slugs:
            if canonical_dept_slug(slug) not in owned_slugs: raise ValueError('prebuild workspace ownership verification failed: '+slug)
            directory=company/'departments'/slug
            dept_artifacts=sorted(directory.rglob('SOUL.md'))
            if not dept_artifacts: raise ValueError('prebuild canonical artifact missing: '+slug)
            for artifact in dept_artifacts:
                if not artifact.read_bytes(): raise ValueError('empty canonical artifact: '+slug)
                artifact.resolve().relative_to(company.resolve())
                artifacts.append({'path':artifact.relative_to(company).as_posix(),'sha256':hashlib.sha256(artifact.read_bytes()).hexdigest()})
    if not artifacts: raise ValueError('empty foundation')
    receipt=dict(version=1,status='verified',companyId=s['companyId'],buildId=s['buildId'],artifacts=artifacts,workspaceSlugs=slugs)
    def record(current):
        if any(current.get(k)!=s.get(k) for k in ('companyId','tenantId','installationId','buildId')) or current['standardPrebuild'].get('prebuiltDepartments')!=slugs:
            raise ValueError('build identity changed during foundation verification')
        current['standardPrebuild']['foundationVerification']=receipt
    update(path,record)


def invite(path, root, send=False):
    # B18: delivery is a separate, authorized act. The invite stage mints and
    # verifies; it only DELIVERS a client message when send=True (the
    # installer's --send-interview-link flag). A repair re-run with no send
    # flag must never reach the owner. A previously accepted receipt is
    # honoured without re-sending in both modes.
    state=read(path)
    if state.get('interviewComplete') is True or state.get('buildCompletedAt'): return
    expected={k:state.get(k) for k in ('companyId','tenantId','installationId')}
    origin=state.get('commandCenterPublicOrigin') or {}
    if not all(expected.values()) or origin.get('verified') is not True or origin.get('protocol')!='interview-launch.v1' or any(origin.get(k)!=v for k,v in expected.items()):
        raise ValueError('invitation requires the exact authenticated public-origin receipt')
    verification=state.get('commandCenterTenantVerification') or {}
    # LINK-E: the FORM's answer, not the runtime's. A box whose persona catalog
    # or interviewer model is not provisioned yet still hands the client the
    # interview link; `formAdmits` carries that answer forward from the probe.
    if (verification.get('formAdmits') if 'formAdmits' in verification else verification.get('ready')) is not True or any(verification.get(k)!=v for k,v in expected.items()):
        raise ValueError('invitation requires current tenant/interview prerequisites')
    receipt_path=Path(path).parent/'company-discovery/.interview-link-sends.log.receipt.json'
    def accepted():
        if not receipt_path.is_file(): return None
        receipt=json.loads(receipt_path.read_text())
        if any(receipt.get(k)!=v for k,v in dict(expected,origin=origin['origin']).items()):
            raise ValueError('invitation delivery receipt identity/origin conflict')
        return receipt if receipt.get('status')=='accepted' and receipt.get('messageId') and receipt.get('recipientHash') else None
    # B18: an already-accepted invitation needs no sender call in either mode.
    # Automatic mode never repeats an acknowledged send, sends nothing fresh,
    # and keeps the recorded acceptance honest.
    already=accepted()
    import time
    already_expiry=already.get('invitationExpiresAt','absent') if already else 'absent'
    already_usable=already_expiry is None or (type(already_expiry) is int and already_expiry>time.time())
    if already and already_usable:
        def record_already(current):
            if any(current.get(k)!=v for k,v in expected.items()): raise ValueError('identity changed during invitation check')
            current.setdefault('interviewLaunch',{}).update(status='invitation-accepted',invitation={k:already[k] for k in ('status','messageId','recipientHash','companyId','tenantId','installationId','origin','invitationExpiresAt')})
            current['interviewLaunch']['invitation']['senderExitCode']=7
        update(path,record_already)
        return
    if not send:
        # No-send mode: prove issuance without delivery (--mint-only discards
        # the ticket and writes no ledger line). Nothing reaches the owner.
        sender=Path(__file__).resolve().parents[2]/'23-ai-workforce-blueprint/scripts/send-interview-link.sh'
        env=dict(os.environ,OPENCLAW_ROOT=str(root),OPENCLAW_WORKSPACE_ROOT=str(Path(path).parent),INTERVIEW_INVITATION_AUTOMATIC='1')
        env.pop('FORCE',None)
        mint=subprocess.run(['bash',str(sender),'--mint-only'],env=env,capture_output=True,text=True)
        if mint.returncode!=0:
            update(path,lambda current: current.setdefault('interviewLaunch',{}).update(status='invitation-pending',invitation={'status':'pending','senderExitCode':mint.returncode,'checkedAt':now()}))
            raise ValueError('invitation mint-only proof failed; sender exit '+str(mint.returncode)+' (nothing sent)')
        def record_mint(current):
            if any(current.get(k)!=v for k,v in expected.items()): raise ValueError('identity changed during invitation mint')
            current.setdefault('interviewLaunch',{}).update(status='invitation-minted',invitation={'status':'minted','delivery':'not-attempted','ticket':'discarded','senderExitCode':0,'checkedAt':now()})
        update(path,record_mint)
        print(json.dumps({'stage':'invite','status':'minted','delivery':'not-attempted'}))
        return
    # The sender resolves today's owner and validates the receipt recipient even
    # on automatic resumes. Automatic mode never repeats an acknowledged send.
    sender=Path(__file__).resolve().parents[2]/'23-ai-workforce-blueprint/scripts/send-interview-link.sh'
    env=dict(os.environ,OPENCLAW_ROOT=str(root),OPENCLAW_WORKSPACE_ROOT=str(Path(path).parent),INTERVIEW_INVITATION_AUTOMATIC='1')
    env.pop('FORCE',None)
    result=subprocess.run(['bash',str(sender)],env=env,capture_output=True,text=True)
    result_code=result.returncode
    receipt=accepted() if result_code in (0,7,10) else None
    # A receipt that records no deadline came from a Command Center whose links
    # stay valid until the interview is complete: there is no clock on it and
    # nothing has run out. A stated deadline is still honoured exactly as
    # before, and anything else -- a missing field, a wrong type, a time already
    # past -- still means this client needs a fresh link.
    expiry=receipt.get('invitationExpiresAt','absent') if receipt else 'absent'
    usable=expiry is None or (type(expiry) is int and expiry>time.time())
    if receipt is None or not usable:
        reason='renewal-required' if receipt else 'pending'
        update(path,lambda current: current.setdefault('interviewLaunch',{}).update(status='invitation-pending',invitation={'status':reason,'senderExitCode':result_code,'checkedAt':now()}))
        raise ValueError('invitation '+reason+'; sender exit '+str(result_code)+' (inspect scoped delivery receipt; unknown acceptance is never retried blindly)')
    def record(current):
        if any(current.get(k)!=v for k,v in expected.items()): raise ValueError('identity changed during invitation delivery')
        current.setdefault('interviewLaunch',{}).update(status='invitation-accepted',invitation={k:receipt[k] for k in ('status','messageId','recipientHash','companyId','tenantId','installationId','origin','invitationExpiresAt')})
        current['interviewLaunch']['invitation']['senderExitCode']=result_code
    update(path,record)


def main():
    p=argparse.ArgumentParser();p.add_argument('stage',choices=['inspect','initialize','provision','register-access','bind-database','prebuild','invite']);p.add_argument('--state',type=Path,required=True);p.add_argument('--app',type=Path);p.add_argument('--root',type=Path);p.add_argument('--slug');p.add_argument('--name');p.add_argument('--email');p.add_argument('--send-interview-link',action='store_true',help='authorized delivery: send the interview link to the owner (default: mint-only, nothing sent)');a=p.parse_args()
    try:
        if a.stage=='inspect':
            print(json.dumps(inspect_installation(a.state,a.app)));return 0
        if a.stage=='initialize':
            env=dict(os.environ)
            if a.app:
                stored=env_read(a.app/'.env.local')
                for key in ('MC_COMPANY_ID','MC_TENANT_ID','MC_INSTALLATION_ID','MC_TENANT_PUBLIC_URL','CC_PUBLIC_URL'):
                    if env.get(key) and stored.get(key) and env[key]!=stored[key]: raise ValueError('service identity conflict: '+key)
                    if stored.get(key): env[key]=stored[key]
            initialize(a.state,a.slug,a.name,a.email,env)
        elif a.stage=='provision': provision(a.state,a.app,a.root,os.environ)
        elif a.stage=='register-access':
            changed=register_access(a.state,a.app)
            # Exit 3 = registry rewritten: the running Command Center still holds the old copy.
            print(json.dumps({'stage':a.stage,'status':'complete','changed':changed}));return 3 if changed else 0
        elif a.stage=='bind-database': bind_database(a.state,a.app)
        elif a.stage=='invite': invite(a.state,a.root,send=a.send_interview_link)
        else: prebuild(a.state,a.app,a.root)
        print(json.dumps({'stage':a.stage,'status':'complete'}));return 0
    except Exception as exc:
        print(json.dumps({'stage':a.stage,'status':'pending','reason':str(exc)}),file=sys.stderr);return 1
if __name__=='__main__':raise SystemExit(main())

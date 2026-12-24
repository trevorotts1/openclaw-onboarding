"""Verify a managed-session approval in the actual owner decision board, read-only."""
from contextlib import closing
from datetime import datetime,timezone
import json, re, sqlite3
from pathlib import Path
from isolation import private
from .journal import InstallationBlocked, digest

ACTION='managed-session-bind'
KIND='automation_write'
OBJECT='Convert and Flow managed session'
TITLE='Approve this account session for managed workflows'

def fields(binding):
    scope=binding['scope']; subject=binding['ownerSubject']
    expires=datetime.fromtimestamp(binding['expiresAt'],timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
    return {'kind':KIND,'location_id':scope['locationId'],'action':ACTION,'object_key':OBJECT,
            'plan_sha256':digest(binding),'title':TITLE,
            'summary':f"Allow {subject} to use the verified managed session for location {scope['locationId']} until {expires}. This does not approve workflow changes."}

def verify(board, approval_id, binding, tenant, owner):
    try:
        if not isinstance(approval_id,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{8,128}',approval_id): raise ValueError
        board=private(Path(board)); expected=fields(binding); now=datetime.now(timezone.utc)
        with closing(sqlite3.connect(board.as_uri()+'?mode=ro',uri=True,timeout=5)) as db:
            db.execute('PRAGMA query_only=ON');db.execute('PRAGMA trusted_schema=OFF');db.execute('BEGIN')
            rows=db.execute("""SELECT r.request_id,r.tenant_id,r.kind,r.location_id,r.action,r.object_key,r.plan_sha256,r.title,r.summary,r.status,r.decided_by,r.decided_at,r.expires_at,
                 a.tenant_id,a.client_identity_ref,a.kind,a.plan_hash,a.scope,a.expires_at,a.revoked,a.source_message_ref
                 FROM approval_requests r JOIN launch_approvals a ON a.approval_id=r.approval_id
                 WHERE r.approval_id=? AND r.tenant_id=?""",(approval_id,tenant)).fetchall()
        if len(rows)!=1:raise ValueError
        (rid,rt,rk,rl,ra,ro,rhash,title,summary,status,decider,decided,deadline,at,actor,ak,ahash,ascope,expiry,revoked,source)=rows[0]
        scope=json.loads(ascope);stamp=lambda x:datetime.fromisoformat(x.replace('Z','+00:00'))
        d=stamp(decided); due=stamp(deadline); end=stamp(expiry)
        if (d.tzinfo is None or due.tzinfo is None or end.tzinfo is None or not d<=now<end or d>=due
            or rt!=tenant or at!=tenant or decider!=owner or actor!=owner or owner!=binding['ownerSubject']
            or status!='approved' or revoked!=0 or rk!=KIND or ak!=KIND
            or (rl,ra,ro)!=(expected['location_id'],ACTION,OBJECT)
            or rhash.removeprefix('sha256:').lower()!=expected['plan_sha256']
            or ahash!='sha256:'+expected['plan_sha256'] or title!=expected['title'] or summary!=expected['summary']
            or scope!={'location_id':rl,'action':ACTION,'object_key':OBJECT}
            or source!='approval-request:'+rid):raise ValueError
    except (OverflowError,ValueError,TypeError,KeyError,AttributeError,OSError,sqlite3.Error):
        raise InstallationBlocked('Managed session owner approval is missing, revoked, expired or mismatched') from None

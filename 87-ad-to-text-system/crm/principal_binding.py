"""Bind managed workflow tokens to a reviewed, expiring scoped principal.

Prototype only: binding must be installed through the existing approved scoped
capture registry. Never log this record, a refresh token or an ID token.
"""
import copy
import hmac
import json
import os
import re
import time
import urllib.request
from urllib.parse import urlsplit, urlencode
from .highlevel import native_id
from .journal import InstallationBlocked, digest

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs): return None

def require(ok):
    if not ok: raise InstallationBlocked('Managed workflow principal evidence unavailable or changed')

def prepare(owner, plan, account, contact, setup, permissions, routes, decision, approved_grant):
    """Re-derive the disabled grant; emit an approved-registry input, not authority."""
    from pilot_grant import compile_grant
    from pilot_permissions import reconcile
    grant, _ = compile_grant(owner, plan, account, contact, setup, permissions, routes, decision)
    require(grant == approved_grant and grant['enabled'] is False
            and grant['permissionEvidenceSha256'] == digest(permissions))
    rec = reconcile(owner, plan, account, permissions['location'], permissions['principal'],
                    permissions['user'], permissions['independent'], contact, permissions['pilot'])
    require(rec['permissionRevision'] == grant['permissionRevision'])
    return {'schema':'ats.skill44.principal-binding.v1','scope':grant['scope'],
            'permissionRevision':grant['permissionRevision'],'ownerSubject':owner['ownerSubject'],
            'observed':rec['observed'],'observedAt':permissions['independent']['observedAt'],
            'expiresAt':grant['expiresAt'],'evidenceRef':permissions['evidenceRef'],
            'grant':grant,'permissions':permissions}

def from_reviewed(folder, board):
    """Recheck existing reviewed inputs and return a private capture value.

    This does not approve or install a registry capture. The caller must use
    the existing approved capture process and preserve the reviewed grant.
    """
    from isolation import private
    from owner_install import prepared_inputs
    from pilot_grant import reviewed_directory, validate_candidate
    from provision import read
    folder=private(folder,True); board=private(board,True)
    directory=reviewed_directory(folder)
    grant=validate_candidate(folder,directory,read(directory/'pilot-services.json'),board)
    inputs,_,_=prepared_inputs(folder,board)
    plan,owner,*_=inputs
    return prepare(owner,plan,read(folder.parent/'account.json'),read(folder.parent/'contact-ref.json'),
                   read(folder/'pilot-scope.json'),read(directory/'permissions.json'),
                   read(directory/'routes.json'),read(directory/'decision.json'),grant)

def validate_session(binding, *, scope, permission, company, tenant, installation, owner=None, anchor=None, now=None):
    """Validate an approved nonpilot independent current-user/location observation."""
    now=time.time() if now is None else now
    require(isinstance(binding,dict) and set(binding)=={'schema','scope','permissionRevision','ownerSubject','observed','observedAt','expiresAt','evidenceRef','independent'})
    observed=binding['observed'];independent=binding['independent'];subject=binding['ownerSubject']
    require(binding['schema']=='ats.skill44.session-binding.v1' and binding['scope']==scope
            and isinstance(permission,str) and permission and not permission.startswith('setup-')
            and binding['permissionRevision']==permission
            and isinstance(subject,str) and subject.strip()==subject and bool(subject)
            and (owner is None or subject.casefold()==owner.casefold())
            and isinstance(binding['evidenceRef'],str) and bool(binding['evidenceRef'].strip())
            and type(binding['observedAt']) is int and type(binding['expiresAt']) is int
            and 0<=now-binding['observedAt']<=1800 and now<binding['expiresAt']<=binding['observedAt']+1800)
    require(isinstance(observed,dict) and set(observed)=={'principalDigest','providerCompanyId','locationId','companyId','workspaceId','tenantId','installationId','pilotOnly'}
            and observed['pilotOnly'] is False and observed['providerCompanyId']==native_id(company)
            and observed['locationId']==scope.get('locationId') and observed['companyId']==scope.get('companyId')
            and observed['workspaceId']==scope.get('workspaceId') and observed['tenantId']==native_id(tenant)
            and observed['installationId']==native_id(installation))
    require(isinstance(independent,dict) and set(independent)=={'source','observedAt','matchedSessionUser','locationInRoles','user','location'}
            and independent['source']=='managed account current user' and independent['observedAt']==binding['observedAt']
            and independent['matchedSessionUser'] is True and independent['locationInRoles'] is True)
    user=independent['user'];location=independent['location']
    require(isinstance(user,dict) and set(user)=={'id','email','companyId','locationIds'}
            and isinstance(location,dict) and set(location)=={'id','companyId'}
            and native_id(user['id'])==user['id'] and isinstance(user['email'],str)
            and user['email'].casefold()==subject.casefold() and user['companyId']==observed['providerCompanyId']
            and isinstance(user['locationIds'],list) and user['locationIds'].count(observed['locationId'])==1
            and location=={'id':observed['locationId'],'companyId':observed['providerCompanyId']}
            and observed['principalDigest']==digest([user['id'],subject.casefold()]))
    if anchor is not None:
        require(isinstance(anchor,str) and re.fullmatch(r'[a-f0-9]{64}',anchor) is not None and hmac.compare_digest(digest(binding),anchor))
    return binding

def validate(binding, *, scope, permission, company, tenant, installation, now=None):
    if isinstance(binding,dict) and binding.get('schema')=='ats.skill44.session-binding.v1':
        require(os.environ.get('AD_TO_TEXT_PILOT_ONLY')=='0')
        result=validate_session(binding,scope=scope,permission=permission,company=company,tenant=tenant,installation=installation,
                                anchor=os.environ.get('AD_TO_TEXT_MANAGED_SESSION_SHA256',''),now=now)
        from .session_decision import verify
        verify(os.environ.get('AD_TO_TEXT_SESSION_BOARD_DB',''),os.environ.get('AD_TO_TEXT_SESSION_APPROVAL_ID',''),result,tenant,result['ownerSubject'])
        return result
    require(os.environ.get('AD_TO_TEXT_PILOT_ONLY')=='1')
    from pilot_permissions import PILOT_OBSERVATION_SECONDS
    now = time.time() if now is None else now
    require(isinstance(binding,dict) and set(binding)=={'schema','scope','permissionRevision','ownerSubject','observed','observedAt','expiresAt','evidenceRef','grant','permissions'})
    observed=binding['observed']; subject=binding['ownerSubject']; stamp=binding['observedAt']; expiry=binding['expiresAt']
    grant=binding['grant']; permissions=binding['permissions']
    anchor=os.environ.get('AD_TO_TEXT_PILOT_GRANT_SHA256','')
    require(isinstance(grant,dict) and isinstance(permissions,dict) and re.fullmatch(r'[a-f0-9]{64}',anchor) is not None
            and hmac.compare_digest(digest(grant),anchor) and grant.get('schema')=='ats.reviewed-pilot-grant.v1'
            and grant.get('pilotOnly') is True and grant.get('enabled') is False
            and grant.get('releaseAuthorized') is False and grant.get('messagingAuthorized') is False
            and grant.get('scope')==scope and grant.get('permissionRevision')==permission
            and grant.get('ownerSubject')==subject and grant.get('tenantId')==tenant
            and grant.get('installationId')==installation and grant.get('expiresAt')==expiry
            and grant.get('permissionEvidenceSha256')==digest(permissions)
            and isinstance(permissions.get('independent'),dict)
            and permissions['independent'].get('observedAt')==stamp
            and permissions.get('evidenceRef')==binding['evidenceRef'])
    require(binding['schema']=='ats.skill44.principal-binding.v1' and binding['scope']==scope
            and isinstance(subject,str) and subject.strip()==subject and bool(subject)
            and isinstance(binding['evidenceRef'],str) and bool(binding['evidenceRef'].strip())
            and isinstance(observed,dict) and observed.get('schema')=='ats.managed-permissions.v1'
            and observed.get('pilotOnly') is True
            and type(stamp) is int and type(expiry) is int and 0<=now-stamp<=PILOT_OBSERVATION_SECONDS
            and now<expiry<=stamp+PILOT_OBSERVATION_SECONDS)
    require(isinstance(permission,str) and re.fullmatch(r'managed-[a-f0-9]{64}',permission) is not None
            and binding['permissionRevision']==permission and 'managed-'+digest(observed)==permission
            and observed.get('locationId')==scope.get('locationId')
            and observed.get('companyId')==scope.get('companyId')
            and observed.get('workspaceId')==scope.get('workspaceId')
            and observed.get('providerCompanyId')==native_id(company)
            and observed.get('tenantId')==native_id(tenant)
            and observed.get('installationId')==native_id(installation)
            and re.fullmatch(r'[a-f0-9]{64}',str(observed.get('principalDigest',''))) is not None
            and isinstance(permissions.get('principal'),str)
            and observed['principalDigest']==digest([permissions['principal'],subject.casefold()]))
    return binding

def check_environment(binding):
    scope=binding.get('scope',{}) if isinstance(binding,dict) else {}
    require(os.environ.get('AD_TO_TEXT_PILOT_ONLY') in ('0','1') and isinstance(scope,dict) and scope.get('locationId')==os.environ.get('GOHIGHLEVEL_LOCATION_ID')
            and scope.get('companyId')==os.environ.get('AD_TO_TEXT_COMPANY_ID')
            and scope.get('workspaceId')==os.environ.get('AD_TO_TEXT_WORKSPACE_ID'))
    return validate(binding,scope=scope,permission=os.environ.get('AD_TO_TEXT_CRM_PERMISSION_REVISION'),
                    company=binding.get('observed',{}).get('providerCompanyId'),
                    tenant=os.environ.get('AD_TO_TEXT_TENANT_ID'),installation=os.environ.get('AD_TO_TEXT_INSTALLATION_ID'))

def exchange_checked(refresh, binding, transport_module):
    """Verify user_id and ID token in the same authenticated SDK refresh response."""
    try:
        check_environment(binding)
        target=transport_module.FIREBASE_TOKEN_URL;u=urlsplit(target)
        require(u.scheme=='https' and u.hostname=='securetoken.googleapis.com' and u.path=='/v1/token'
                and not u.username and not u.password and not u.port and not u.fragment)
        request=urllib.request.Request(target,data=urlencode({'grant_type':'refresh_token','refresh_token':refresh}).encode(),
                    headers={'Content-Type':'application/x-www-form-urlencoded'},method='POST')
        opener=urllib.request.build_opener(NoRedirect(),urllib.request.HTTPSHandler(context=transport_module._CTX))
        with opener.open(request,timeout=10) as response:
            raw=response.read(65537)
        require(len(raw)<=65536)
        value=json.loads(raw);require(isinstance(value,dict))
        ids=[value.get(k) for k in ('user_id','localId') if value.get(k) is not None]
        require(ids and all(isinstance(x,str) and x for x in ids) and len(set(ids))==1)
        uid=native_id(ids[0]);token=value.get('id_token')
        require(isinstance(token,str) and bool(token) and hmac.compare_digest(
            digest([uid,binding['ownerSubject'].casefold()]),binding['observed']['principalDigest']))
        check_environment(binding)
        return token
    except Exception:
        raise InstallationBlocked('Managed workflow principal could not be verified') from None

def bind_transport(transport, binding, *, scope, permission, company, tenant, installation):
    """Bind one new SDK transport, including every refresh, to current evidence."""
    frozen=copy.deepcopy(binding);validate(frozen,scope=scope,permission=permission,company=company,
                                           tenant=tenant,installation=installation)
    check_environment(frozen)
    from cli_anything.gohighlevel.internal import transport as transport_module
    original_refresh=transport_module._resolve_refresh_token()
    require(isinstance(original_refresh,str) and bool(original_refresh))
    original_get=transport.get_token
    transport._token=None;transport._token_time=0
    def refresh(value):
        require(isinstance(value,str) and hmac.compare_digest(value,original_refresh)
                and hmac.compare_digest(transport_module._resolve_refresh_token(),original_refresh))
        return exchange_checked(value,frozen,transport_module)
    def get_token():
        check_environment(frozen)
        require(hmac.compare_digest(transport_module._resolve_refresh_token(),original_refresh))
        return original_get()
    def reset_guard():
        transport._ats_write_uncertain=False
    def request_once(method, path, body=None):
        # Leave reconciliation reads available even after a failed provider write.
        mutation=method.upper() not in ('GET','HEAD','OPTIONS')
        if mutation and getattr(transport,'_ats_write_uncertain',False) is True:
            raise InstallationBlocked('Reconcile the previous workflow write before retrying')
        token=get_token()
        if mutation:
            transport._ats_write_uncertain=True
        try:
            result=transport._do_request(method,path,body,token)
        except Exception:
            raise InstallationBlocked('Managed workflow request could not be confirmed') from None
        # The installed SDK returns None for auth failures and _error for timeouts.
        if result is None or (mutation and (not isinstance(result,dict) or result.get('_error'))):
            raise InstallationBlocked('Managed workflow request could not be confirmed')
        if mutation:
            reset_guard()
        return result
    transport._ats_reset_mutation_guard=reset_guard
    transport._refresh_firebase=refresh
    transport.get_token=get_token
    transport.request=request_once
    return transport

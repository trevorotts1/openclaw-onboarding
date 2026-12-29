"""Compile reviewed evidence into a disabled single-contact pilot service input.

Offline only. This is not a release, provider mutation, consent collection, or
proof that operator-supplied observations are authentic. Preserve setup files.
"""
from __future__ import annotations
import argparse
import os
from pathlib import Path
import re
import sys
import time
from contextlib import closing

from crm.routes import ROUTES, supported_routes
from isolation import private
from owner_binding import require
from owner_install import prepared_inputs, line_receipt, read_db
from pilot_permissions import PILOT_OBSERVATION_SECONDS, reconcile
from pilot_scope import checked_edge, digest, reference
from provision import read, save

MAX_AGE = 24 * 60 * 60


def fresh(observed, expires, now):
    require(type(observed) is int and type(expires) is int and observed <= now < expires)
    require(now - observed <= MAX_AGE and expires - observed <= MAX_AGE)


def compile_grant(owner, plan, account, contact, setup, permissions, route_evidence, decision, now=None):
    now = int(time.time()) if now is None else now
    require(type(now) is int and owner['pilotOnly'] is True and len(owner['pilotContactIds']) == len(owner['lines']) == 1)
    require(setup['schema'] == 'ats.pilot-setup.v1' and setup['pilotOnly'] is True and setup['enabled'] is False)
    setup_scope = setup['scope']
    for k in ('companyId','workspaceId','locationId','ownerSubject','pilotContactIds','lines'):
        require(setup_scope[k] == owner[k])
    for k in ('tenantId','installationId'):
        require(setup_scope[k] == plan[k])
    require(contact['locationId'] == owner['locationId'] and owner['pilotContactIds'] == [contact['contactId']])
    require(permissions['schema'] == 'ats.pilot-permissions-input.v1')
    reference(permissions['evidenceRef']); fresh(permissions['observedAt'],permissions['expiresAt'],now)
    observed = reconcile(owner,plan,account,permissions['location'],permissions['principal'],permissions['user'],
                         permissions['independent'],contact,permissions['pilot'],now=now)
    revision = observed['permissionRevision']
    require(re.fullmatch(r'managed-[a-f0-9]{64}',revision) is not None and not revision.startswith('setup-'))
    require(decision['schema'] == 'ats.pilot-owner-decision.v1' and decision['approved'] is True)
    require(decision['pilotOnly'] is True and decision['ownerSubject'] == owner['ownerSubject'])
    require(decision['installationId'] == plan['installationId'] and decision['tenantId'] == plan['tenantId'])
    require(decision['companyId'] == owner['companyId'] and decision['workspaceId'] == owner['workspaceId'] and decision['locationId'] == owner['locationId'])
    require(decision['contactId'] == owner['pilotContactIds'][0] and decision['receivingNumber'] == owner['lines'][0])
    require(decision['consentConfirmed'] is True and decision['restartEveryMatchingText'] is True)
    require(decision['permissionRevision'] == revision and decision['routeEvidenceSha256'] == digest(route_evidence))
    require(isinstance(decision['campaignId'],str) and bool(re.fullmatch(r'[a-f0-9-]{36}',decision['campaignId'])))
    require(type(decision['campaignRevision']) is int and decision['campaignRevision'] > 0)
    reference(decision['decisionRef']);reference(decision['consentRef']);fresh(decision['observedAt'],decision['expiresAt'],now)
    scope={k:owner[k] for k in ('companyId','workspaceId','locationId')}
    scope.update(campaignId=decision['campaignId'],revision=decision['campaignRevision'])
    require(route_evidence['schema'] == 'ats.pilot-routes-evidence.v1' and route_evidence['reviewed'] is True)
    fresh(route_evidence['observedAt'],route_evidence['expiresAt'],now);reference(route_evidence['evidenceRef'])
    routes=route_evidence['routes'];require(routes['installationId'] == plan['installationId'])
    supported_routes(routes,scope,revision)
    for family,ops in ROUTES.items():
        for operation in ops:
            row=routes['operations'][family+'.'+operation]
            reference(row['evidenceRef']);reference(row['schemaRef'])
            fresh(row['observedAt'],row['expiresAt'],now)
    grant={'schema':'ats.reviewed-pilot-grant.v1','pilotOnly':True,'enabled':False,
           'releaseAuthorized':False,'messagingAuthorized':False,'permissionRevision':revision,
           'scope':scope,'installationId':plan['installationId'],'tenantId':plan['tenantId'],
           'ownerSubject':owner['ownerSubject'],'contactId':owner['pilotContactIds'][0],
           'receivingNumber':owner['lines'][0],'restartEveryMatchingText':True,
           'expiresAt':min(permissions['expiresAt'],permissions['independent']['observedAt']+PILOT_OBSERVATION_SECONDS,decision['expiresAt'],route_evidence['expiresAt'],
                           *(routes['operations'][f+'.'+op]['expiresAt'] for f,ops in ROUTES.items() for op in ops)),
           'permissionEvidenceSha256':digest(permissions),'routeEvidenceSha256':digest(route_evidence),
           'ownerDecisionSha256':digest(decision),'setupReceiptSha256':digest(setup),
           'crmWritesVerified':False,'nativeReadbackRequired':True}
    # A grant whose shortest expiry has already arrived cannot authorize a later step.
    require(now < grant['expiresAt'])
    services={'domain':setup_scope['domain'],'publicBase':setup_scope['publicBase'],'calendars':[],
              'permissionRevision':revision,'pilotEveryMessage':True}
    return grant,services


def stage(folder,observation_path,permissions_path,routes_path,decision_path,destination):
    folder=private(folder,True);board=private(folder/'isolated-owner',True)
    inputs,marker,database=prepared_inputs(folder,board)
    plan,owner,*_=inputs
    require(not (board/'registration').exists())
    require(read(board/'registered-line.json') == line_receipt(folder,board,inputs,marker))
    # Recheck the original disabled host, setup pair and independent domain observation.
    checked_edge(folder,observation_path)
    setup=read(folder/'pilot-scope.json');old_services=read(folder/'pilot-services.json')
    require(old_services['permissionRevision']==setup['permissionRevision'] and setup['permissionRevision'].startswith('setup-'))
    account=read(folder.parent/'account.json');contact=read(folder.parent/'contact-ref.json')
    permissions=read(permissions_path);routes=read(routes_path);decision=read(decision_path)
    grant,services=compile_grant(owner,plan,account,contact,setup,permissions,routes,decision)
    with closing(read_db(database)) as db:
        row=db.execute('SELECT revision,status FROM ats_campaign WHERE id=? AND company=? AND workspace=? AND location=?',
          (grant['scope']['campaignId'],owner['companyId'],owner['workspaceId'],owner['locationId'])).fetchone()
        require(row == (grant['scope']['revision'],'Draft'))
    parent=private(destination.parent,True)
    require(not destination.exists() and not destination.is_relative_to(folder) and not folder.is_relative_to(destination))
    destination.mkdir(mode=0o700,exist_ok=False)
    # Store the exact reviewed inputs so each consumer can recompute the
    # decision, scope and expiry instead of trusting a detached services file.
    save(destination/'permissions.json',permissions);save(destination/'routes.json',routes)
    save(destination/'decision.json',decision);save(destination/'pilot-services.json',services)
    save(destination/'grant.json',grant)
    return grant


def validate_candidate(folder, directory, services, board=None):
    """Revalidate real evidence and expiry immediately before a pilot action."""
    folder=private(folder,True);directory=private(directory,True)
    require(not directory.is_relative_to(folder) and not folder.is_relative_to(directory))
    board=private(board if board is not None else folder/'isolated-owner',True)
    inputs,marker,database=prepared_inputs(folder,board)
    plan,owner,*_=inputs
    require(read(board/'registered-line.json') == line_receipt(folder,board,inputs,marker))
    setup=read(folder/'pilot-scope.json')
    account=read(folder.parent/'account.json');contact=read(folder.parent/'contact-ref.json')
    permission=read(directory/'permissions.json');routes=read(directory/'routes.json');decision=read(directory/'decision.json')
    expected,fields=compile_grant(owner,plan,account,contact,setup,permission,routes,decision)
    require(read(directory/'grant.json') == expected and read(directory/'pilot-services.json') == fields and services == fields)
    with closing(read_db(database)) as db:
        row=db.execute('SELECT revision,status FROM ats_campaign WHERE id=? AND company=? AND workspace=? AND location=?',
          (expected['scope']['campaignId'],owner['companyId'],owner['workspaceId'],owner['locationId'])).fetchone()
        require(row == (expected['scope']['revision'],'Draft'))
    return expected


def reviewed_directory(folder):
    pointer=read(folder/'pilot-grant-path.json')
    require(set(pointer)=={'directory'} and isinstance(pointer['directory'],str))
    return private(pointer['directory'],True)



if __name__=='__main__':
    os.umask(0o077)
    ap=argparse.ArgumentParser(description=__doc__)
    for name in ('owner','domain_observation','permissions','routes','decision','destination'):
        ap.add_argument(name,type=Path)
    args=ap.parse_args()
    try:
        stage(args.owner,args.domain_observation,args.permissions,args.routes,args.decision,args.destination)
        print('Reviewed pilot inputs prepared disabled. Release, sending and native readback remain separate.')
    except Exception as exc:
        sys.exit('Pilot grant refused. Preserve the setup and input evidence. '+type(exc).__name__+': '+str(exc))

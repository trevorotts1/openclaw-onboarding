"""Trusted managed saved-graph callback for Skill 44; not an approval or writer.

Only a trusted in-process caller can provide the frozen job, bindings and its
independent Workflow.observed readback. Nothing here reads an operator file.
"""
from copy import deepcopy
import re

from .highlevel import native_id
from .journal import InstallationBlocked, digest
from .plan import identity
from .provider import workflow_digest
from .routes import verify_saved_graph


def expected_ats_trigger(plan):
    scope = identity(plan)
    if any(not scope[k].strip() for k in ('companyId', 'workspaceId', 'locationId', 'campaignId')):
        raise InstallationBlocked('Campaign scope is incomplete')
    prefix, reentry = plan.get('prefix'), plan.get('reentry')
    if (not isinstance(prefix, str) or not re.fullmatch(r'[A-Z0-9]{4}-', prefix)
            or reentry not in ('once-per-campaign', 'repeat', 'pilot-every-message')):
        raise InstallationBlocked('A valid frozen SMS trigger is required')
    return {'kind': 'ats.customer-replied.v1', 'channel': 'SMS', 'direction': 'inbound',
            'operator': 'contains', 'prefix': prefix, 'reentry': reentry,
            'scope': {k: scope[k] for k in ('companyId', 'workspaceId', 'locationId', 'campaignId')},
            'revision': scope['revision']}


def saved_graph_check(client, plan, bindings, observed):
    """Return Skill 44 callback bound to an actual, independently reread graph.

    The trusted caller passes the result of its existing scoped independent
    Workflow.observed read; this callback performs no I/O.
    """
    plan, bindings, observed = deepcopy(plan), deepcopy(bindings), deepcopy(observed)
    scope = identity(plan)
    if any(not scope[k].strip() for k in ('companyId', 'workspaceId', 'locationId', 'campaignId')):
        raise InstallationBlocked('Campaign scope is incomplete')
    workflow_id = native_id(bindings.get('workflowId'))
    folder_id = native_id(bindings.get('workflowFolderId'))
    expected_digest = bindings.get('workflowDigest')
    if (getattr(client, 'scope', None) != scope
            or getattr(client, 'routes', {}).get('workflowDriver') != 'skill44-draft'
            or bindings.get('workflowApi') != 'managed'
            or not isinstance(expected_digest, str)
            or not re.fullmatch(r'[0-9a-f]{64}', expected_digest)
            or not isinstance(observed, dict)
            or observed.get('id') != workflow_id
            or observed.get('workflowFolderId') != folder_id
            or observed.get('status') not in ('draft', 'published')
            or observed.get('warnings')
            or not isinstance(observed.get('definition'), dict)
            or workflow_digest(observed['definition']) != expected_digest):
        raise InstallationBlocked('A scoped, digest-bound managed workflow readback is required')
    saved_observation_digest = digest(observed)
    expected_trigger = expected_ats_trigger(plan)

    def check(trigger):
        if (not isinstance(trigger, dict) or trigger != expected_trigger
                or type(trigger.get('revision')) is not int
                or getattr(client, 'scope', None) != scope):
            raise InstallationBlocked('The trigger does not match the frozen workflow scope')
        # The trusted caller owns the immediate Workflow.observed read. No
        # external request or serialized caller-supplied record is accepted here.
        current = observed
        if digest(current) != saved_observation_digest:
            raise InstallationBlocked('The independent workflow readback changed')
        capture = client.workflow_capture(plan, bindings)
        guard = client._section('guard')
        if capture.get('scope') != scope or guard.get('scope') != scope:
            raise InstallationBlocked('Workflow capture or guard scope changed')
        root = verify_saved_graph(plan, bindings, capture, guard, current['definition'], managed=True)
        if not isinstance(root, str) or not root:
            raise InstallationBlocked('The native workflow guard was not proven')
        return True
    return check

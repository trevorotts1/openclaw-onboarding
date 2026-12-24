"""Build a nonpilot managed-session owner approval request offline.

Install as crm.session_request. It never submits, sends, or decides an approval.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from isolation import private
from owner_binding import verify_host
from provision import identity, read
from .journal import InstallationBlocked
from .plan import identity as campaign_identity
from .principal_binding import validate_session
from .registry import private_read
from .session_decision import fields


def prepare(registration, observation_file):
    """Return the exact seven fields expected by the existing approval helper."""
    registration = private(Path(registration), True)
    profile = read(registration / 'profile-fields.json')
    _, account = identity(profile)
    if profile['pilotOnly'] is not False:
        raise InstallationBlocked('Session request requires a registered nonpilot account')
    verify_host(registration / 'command-center.env', profile)
    binding = private_read(Path(observation_file))
    try:
        scope = binding['scope']
        if campaign_identity(scope) != scope or any(scope.get(k) != profile[k] for k in ('companyId', 'workspaceId', 'locationId')):
            raise InstallationBlocked('Session observation belongs to a different account')
        validate_session(binding, scope=scope, permission=account['permissionRevision'],
                         company=binding['observed']['providerCompanyId'],
                         tenant=account['tenantId'], installation=account['installationId'],
                         owner=profile['ownerSubject'])
        return fields(binding)
    except (KeyError, TypeError, ValueError):
        raise InstallationBlocked('Session observation is incomplete or mismatched') from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('registration', type=Path)
    parser.add_argument('observation_file', type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(prepare(args.registration, args.observation_file), separators=(',', ':')))
    except (InstallationBlocked, OSError, ValueError, KeyError):
        raise SystemExit('Session request refused. Check the registered owner and current independent observation.') from None


if __name__ == '__main__':
    main()

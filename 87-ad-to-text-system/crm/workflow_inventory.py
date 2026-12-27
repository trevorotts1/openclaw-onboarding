"""Bounded, read-only managed workflow inventory in an isolated child process."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlencode, urlsplit, parse_qs

from .highlevel import native_id
from .journal import InstallationBlocked

PAGE_SIZE = 100
MAX_ROWS = 10000
MAX_PARALLEL = 4
DEADLINE_SECONDS = 45


def _blocked(condition):
    if not condition:
        raise InstallationBlocked('Managed workflow inventory is incomplete or changed')


def scan_stable(fetch, location, company, reference, *, page_size=PAGE_SIZE, cap=MAX_ROWS, parallel=MAX_PARALLEL):
    """Require two identical, counted inventories with a known reference workflow."""
    native_id(location); native_id(company); native_id(reference)
    _blocked(type(page_size) is int and 1 <= page_size <= PAGE_SIZE and type(cap) is int and 1 <= cap <= MAX_ROWS
             and type(parallel) is int and 1 <= parallel <= MAX_PARALLEL)

    def page(offset):
        query = urlencode(dict(type='workflow', limit=page_size, offset=offset, sortBy='name', sortOrder='asc',
                               includeCustomObjects='true', includeObjectiveBuilder='true'))
        return fetch('/workflow/' + location + '/list?' + query)

    def scan():
        first = page(0)
        _blocked(isinstance(first, dict) and not first.get('_error') and type(first.get('count')) is int
                 and 0 <= first['count'] <= cap)
        total = first['count']
        offsets = list(range(page_size, total, page_size))
        with ThreadPoolExecutor(max_workers=parallel) as pool:
            others = list(pool.map(page, offsets))
        seen = {}
        for offset, result in zip([0, *offsets], [first, *others]):
            _blocked(isinstance(result, dict) and not result.get('_error') and result.get('count') == total
                     and type(result.get('count')) is int and isinstance(result.get('rows'), list)
                     and result.get('locationId', location) == location and result.get('companyId', company) == company
                     and result.get('offset', offset) == offset and len(result['rows']) == min(page_size, total - offset))
            for row in result['rows']:
                _blocked(isinstance(row, dict) and row.get('locationId') == location
                         and row.get('companyId', company) == company and row.get('type') == 'workflow'
                         and row.get('deleted') is False and isinstance(row.get('name'), str)
                         and 0 < len(row['name'].strip()) <= 512)
                identifier = native_id(row.get('id'))
                _blocked(identifier not in seen)
                seen[identifier] = row['name']
        _blocked(len(seen) == total and reference in seen)
        return seen

    first = scan()
    _blocked(first == scan())
    return [{'id': identifier, 'name': name} for identifier, name in first.items()]


def bounded_inventory(location, company, reference, binding, *, timeout=DEADLINE_SECONDS):
    """Hard-bound authentication, all GETs and decoding; kill child on timeout."""
    native_id(location); native_id(company); native_id(reference)
    _blocked(type(timeout) in (int, float) and 0 < timeout <= DEADLINE_SECONDS)
    from .principal_binding import check_environment
    check_environment(binding)
    _blocked(binding['observed']['providerCompanyId'] == company and binding['scope']['locationId'] == location)
    request = json.dumps({'location': location, 'company': company, 'reference': reference, 'binding':binding}, separators=(',', ':'))
    allowed = ('PATH', 'HOME', 'TMPDIR', 'LANG', 'LC_ALL', 'SSL_CERT_FILE', 'REQUESTS_CA_BUNDLE',
               'CURL_CA_BUNDLE', 'NO_PROXY', 'no_proxy', 'HTTPS_PROXY', 'HTTP_PROXY', 'ALL_PROXY',
               'https_proxy', 'http_proxy', 'all_proxy', 'AD_TO_TEXT_SKILL44_ROOT',
               'GOHIGHLEVEL_FIREBASE_API_KEY', 'GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN',
               'CAF_FIREBASE_REFRESH_TOKEN', 'GHL_FIREBASE_REFRESH_TOKEN',
               'GOHIGHLEVEL_LOCATION_ID', 'CAF_LOCATION_ID', 'AD_TO_TEXT_TENANT_ID', 'AD_TO_TEXT_COMPANY_ID',
               'AD_TO_TEXT_WORKSPACE_ID', 'AD_TO_TEXT_INSTALLATION_ID', 'AD_TO_TEXT_CRM_PERMISSION_REVISION',
               'AD_TO_TEXT_PILOT_GRANT_SHA256', 'AD_TO_TEXT_MANAGED_SESSION_SHA256', 'AD_TO_TEXT_PILOT_ONLY',
               'AD_TO_TEXT_SESSION_BOARD_DB', 'AD_TO_TEXT_SESSION_APPROVAL_ID')
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    try:
        done = subprocess.run([sys.executable, '-B', '-m', 'crm.workflow_inventory', '--child'], input=request,
                              cwd=str(Path(__file__).resolve().parents[1]), env=env,
                              text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False)
        _blocked(done.returncode == 0 and len(done.stdout) <= 8_000_000)
        result = json.loads(done.stdout)
        _blocked(isinstance(result, list) and 1 <= len(result) <= MAX_ROWS)
        ids = set()
        for row in result:
            _blocked(isinstance(row, dict) and set(row) == {'id', 'name'}
                     and isinstance(row['name'], str) and 0 < len(row['name'].strip()) <= 512)
            identifier = native_id(row['id'])
            _blocked(identifier not in ids)
            ids.add(identifier)
        _blocked(reference in ids)
        check_environment(binding)
        return result
    except (subprocess.TimeoutExpired, OSError, ValueError, TypeError):
        raise InstallationBlocked('Managed workflow inventory unavailable or timed out') from None


def _child():
    # Child gets existing operator environment, not command-line secrets. It can
    # only make the standard auth refresh and managed list GETs. No redirects.
    import urllib.request
    import requests
    from .skill44 import load_engine
    request = json.load(sys.stdin)
    _blocked(isinstance(request, dict) and set(request) == {'location', 'company', 'reference', 'binding'})
    location, company, reference = (native_id(request[k]) for k in ('location', 'company', 'reference'))
    _blocked(os.environ.get('GOHIGHLEVEL_LOCATION_ID', os.environ.get('CAF_LOCATION_ID')) == location)
    _, paths, *_ = load_engine()
    from cli_anything.gohighlevel.internal import transport as sdk_transport
    from types import SimpleNamespace
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    def auth_only(req, context=None, timeout=10):
        u = urlsplit(req.full_url)
        _blocked(req.get_method() == 'POST' and u.scheme == 'https' and u.hostname == 'securetoken.googleapis.com'
                 and u.path == '/v1/token' and not u.username and not u.password and not u.port)
        return urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=context)).open(req, timeout=timeout)
    urllib.request.urlopen = auth_only
    original = requests.request
    def get_only(method, url, **kwargs):
        u = urlsplit(url); query = parse_qs(u.query)
        _blocked(method == 'GET' and u.scheme == 'https' and u.hostname == 'backend.leadconnectorhq.com'
                 and u.path == paths.folder(location) + '/list' and query.get('type') == ['workflow']
                 and not u.username and not u.password and not u.port)
        kwargs['allow_redirects'] = False
        response = original(method, url, **kwargs)
        _blocked(not 300 <= response.status_code < 400)
        return response
    requests.request = get_only
    from .principal_binding import bind_transport, check_environment
    binding=request['binding']; check_environment(binding)
    _blocked(binding['scope']['locationId']==location and binding['observed']['providerCompanyId']==company)
    transport=sdk_transport.InternalTransport()
    bind_transport(transport,binding,scope=binding['scope'],permission=binding['permissionRevision'],
                   company=company,tenant=os.environ.get('AD_TO_TEXT_TENANT_ID'),
                   installation=os.environ.get('AD_TO_TEXT_INSTALLATION_ID'))
    def fetch(path):
        return transport._do_request('GET', path, None, transport.get_token())
    # Installed SDK versions use a module-local Session instead of
    # requests.request. Both paths must use the same scoped GET guard.
    session = getattr(sdk_transport, "_SESSION", None)
    if session is not None:
        sdk_transport._SESSION = SimpleNamespace(request=get_only)
    try:
        result = scan_stable(fetch, location, company, reference)
    finally:
        if session is not None:
            sdk_transport._SESSION = session
    check_environment(binding)
    print(json.dumps(result, separators=(',', ':')))


if __name__ == '__main__':
    try:
        _blocked(sys.argv[1:] == ['--child'])
        _child()
    except Exception:
        # The parent never forwards stderr or raw provider output to logs.
        sys.exit(1)

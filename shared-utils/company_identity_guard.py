#!/usr/bin/env python3
"""Refuse template placeholder company ids; report (never repair) a company split.

Item 59: Command Center installs were seeded as "default"/"my-company"/
"your-company"/"stephanie" while build-state held the client's real company.
The real name/slug is captured at the interview and is the only identity the
installer may write; a placeholder or a board owned by another company stops
the run with a report. Nothing here edits any file.
"""
import argparse, json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from service_env import read_env

PLACEHOLDER_COMPANY_IDS = frozenset({'default', 'my-company', 'your-company', 'stephanie', 'client',
                                     'your-company-name', 'company', 'example', 'template'})
PLACEHOLDER_COMPANY_NAMES = frozenset({'your company', 'my company', 'default', 'client'})


def is_placeholder_company_id(value):
    key = re.sub(r'[\s_]+', '-', str(value or '').strip().lower()).strip('-')
    return key in PLACEHOLDER_COMPANY_IDS


def is_placeholder_company_name(value):
    return re.sub(r'\s+', ' ', str(value or '').strip().lower()) in PLACEHOLDER_COMPANY_NAMES


def check(state, env, slug=''):
    """Return a list of problems; empty means the identity is real and consistent."""
    problems = []
    slugs = {k: state.get(k) for k in ('companySlug', 'clientSlug', 'slug', 'companyId')}
    slugs['argument slug'] = slug
    for key, value in slugs.items():
        if value and is_placeholder_company_id(value):
            problems.append('placeholder company id in %s: %r' % (key, value))
    if state.get('companyName') and is_placeholder_company_name(state['companyName']):
        problems.append('placeholder company name in companyName: %r' % state['companyName'])
    real = slug or state.get('companySlug') or state.get('clientSlug') or state.get('slug')
    board = env.get('COMPANY_SLUG')
    if real and board and real != board:
        problems.append('company split: install slug %r but this board (.env.local COMPANY_SLUG) belongs to %r; '
                        'not inventing a new company, an operator must pick the canonical identity' % (real, board))
    elif not real and board and state.get('companyName'):
        # Dr. Tola / Lyric: no companySlug, so seed-workspaces.py would slugify the display name (same regex).
        invented = re.sub(r'[^a-z0-9]+', '-', state['companyName'].lower()).strip('-')
        if invented != board:
            problems.append('company split: build-state has no companySlug, so the seeder would invent %r from the '
                            'display name, but this board (.env.local COMPANY_SLUG) belongs to %r; an operator must '
                            'pick the canonical identity' % (invented, board))
    return problems


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--state', type=Path, required=True)
    p.add_argument('--env-file', type=Path)
    p.add_argument('--slug', default='')
    a = p.parse_args()
    state = json.loads(a.state.read_text()) if a.state.is_file() else {}
    env = read_env(str(a.env_file)) if a.env_file and a.env_file.is_file() else {}
    problems = check(state if isinstance(state, dict) else {}, env, a.slug)
    for line in problems:
        print('[company-identity] REFUSED: ' + line, file=sys.stderr)
    return 8 if problems else 0


if __name__ == '__main__':
    sys.exit(main())

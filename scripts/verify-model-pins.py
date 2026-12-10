#!/usr/bin/env python3
"""verify-model-pins.py — catch unresolvable agent model pins BEFORE they kill an agent.

WHY THIS EXISTS
---------------
Nothing in the stack validates a model pin between the moment it is written and
the moment an agent dies on it. Not `openclaw config validate`, not `doctor`,
not any health check. A box can carry eight dead department heads and report
perfectly healthy, because a bad pin is only discovered when that specific
department is finally handed real work — which can be months later.

Live incident 2026-07-31: a client's Web Development head was pinned to
`ollama/kimi-k2.6:cloud` on a box that registers `ollama-cloud`, not `ollama`.
OpenClaw fell through to the IMPLICIT local Ollama provider (127.0.0.1:11434),
nothing was listening, and the agent died 2 ms after dispatch — twice — with
"Unknown model ... Ollama requires authentication". That auth wording sent two
escalations chasing the client's credentials, which were fine the entire time.

WHAT IT CHECKS (read-only by default)
-------------------------------------
  1. UNREGISTERED PROVIDER — pin's provider prefix is not in models.providers.
     This is the fatal one: 'ollama/x' on an ollama-cloud box silently means
     "local daemon" and cannot resolve.
  2. NOT ALLOWLISTED — pin is absent from agents.defaults.models. Treated as a
     WARNING, not an error: the allowlist behaves as a catalog on some builds
     and such pins can still resolve. Verified live across 23 boxes.
  3. NO FALLBACK CHAIN (AGENTS.md N31) — a bare-string model bypasses fallbacks
     entirely, so one provider hiccup is fatal instead of survivable. This is
     what turns a single bad pin into a company-wide outage.
  4. ALL-OLLAMA CHAIN — every rung on one provider. An Ollama Cloud cap/429 is
     ACCOUNT-level, so the whole chain fails as a single unit.
  5. SHADOWED SHARED MODEL (order Q2, Trevor 2026-12-08) — a model on the shared
     `agents.defaults.models` allow-list that an individual agent cannot select,
     because that agent carries its own narrower `models` map or a
     `modelPolicy.allow` that does not cover it. Nothing else sees this: config
     validate passes, the model appears on the box, and only the affected agent
     is short a model. Live shape that motivated it: `main` carried a private
     3-entry `models` map on a box whose shared list already held the model the
     order was about, and no check anywhere reported it.

EXIT CODES:  0 = clean (or warnings only)   1 = fatal pins found   2 = bad usage
Use --strict to also fail on warnings (shadowed shared models included).
"""
import argparse, json, os, sys

OLLAMA_FAMILY = {'ollama', 'ollama-cloud'}


def registered_agents(cfg):
    """(id, entry) for every registered agent in BOTH roster shapes:
    `agents.entries` (OpenClaw 2026.9.x, keyed by id, no "id" in the body) and
    legacy `agents.list[]`. Same union as update-skills.sh _registry_snapshot();
    entries wins when both carry an id."""
    agents = cfg.get('agents') if isinstance(cfg, dict) else None
    if not isinstance(agents, dict):
        return []
    out, seen = [], set()
    entries = agents.get('entries')
    for k, v in (entries.items() if isinstance(entries, dict) else ()):
        if isinstance(v, dict) and str(k).lower() not in seen:
            out.append((str(k), v)); seen.add(str(k).lower())
    lst = agents.get('list')
    for a in (lst if isinstance(lst, list) else ()):
        if isinstance(a, dict) and a.get('id') and str(a['id']).lower() not in seen:
            out.append((str(a['id']), a)); seen.add(str(a['id']).lower())
    return out


def provider_of(mid):
    return mid.split('/', 1)[0] if isinstance(mid, str) and '/' in mid else None


def refs_of(model):
    """Every model id referenced by an agent's model field (string or object)."""
    if isinstance(model, str):
        return [model]
    if isinstance(model, dict):
        out = []
        if model.get('primary'):
            out.append(model['primary'])
        out += [f for f in (model.get('fallbacks') or []) if isinstance(f, str)]
        return out
    return []


def effective_allow(defaults, entry, agent_id='agent'):
    """The model refs ONE agent is allowed to select, in the runtime's own order.

    Mirrors `resolveConfiguredModelPolicyAllow` in the installed runtime
    (2026.12.5, dist/model-selection-shared-*.mjs): an explicit per-agent
    `modelPolicy.allow` wins; else `agents.defaults.modelPolicy.allow`; else the
    legacy `agents.defaults.models` key list. A per-agent `models` map does NOT
    narrow anything — the runtime merges it as an additive catalog of per-model
    settings and aliases (`listConfiguredModelMaps`), so it is deliberately not
    consulted here.

    Returns (refs, source) where source names which list decided it, or
    (None, 'none') when no allow list exists at all — then every model the
    box's providers serve is selectable.
    """
    policy = entry.get('modelPolicy') if isinstance(entry, dict) else None
    if isinstance(policy, dict) and 'allow' in policy:
        return list(policy['allow'] or []), 'agents.entries.%s.modelPolicy.allow' % agent_id
    dpolicy = (defaults or {}).get('modelPolicy')
    if isinstance(dpolicy, dict) and 'allow' in dpolicy:
        return list(dpolicy['allow'] or []), 'agents.defaults.modelPolicy.allow'
    models = (defaults or {}).get('models')
    if isinstance(models, dict) and models:
        return list(models.keys()), 'agents.defaults.models'
    return None, 'none'

def allowed_by(refs, mid):
    """True when `mid` is covered by an allow list, honoring `prefix/*` wildcards."""
    for r in refs:
        if not isinstance(r, str):
            continue
        if r.endswith('*'):
            if mid.startswith(r[:-1]):
                return True
        elif r == mid:
            return True
    return False

def unreachable_for(defaults, lst, mid):
    """Agents that cannot select `mid` even though the box can serve it.

    A model is selectable when its provider is registered and either no allow
    list governs the agent, or the agent's effective allow list covers it.
    """
    out = []
    for aid, entry in lst:
        refs, source = effective_allow(defaults, entry, aid)
        if refs is not None and not allowed_by(refs, mid):
            out.append((aid, source))
    return out

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default=os.path.expanduser('~/.openclaw/openclaw.json'))
    ap.add_argument('--json', action='store_true', help='machine-readable output')
    ap.add_argument('--strict', action='store_true', help='exit 1 on warnings too')
    ap.add_argument('--require-model', default=None, metavar='ID',
                    help='exit 1 unless EVERY registered agent can select this exact model id')
    args = ap.parse_args()

    if not os.path.exists(args.config):
        print(f"verify-model-pins: no config at {args.config}", file=sys.stderr)
        return 2
    try:
        cfg = json.load(open(args.config))
    except Exception as e:
        print(f"verify-model-pins: unparsable config: {e}", file=sys.stderr)
        return 2

    agents = cfg.get('agents') or {}
    lst = registered_agents(cfg)
    defs = agents.get('defaults') or {}
    allow = set((defs.get('models') or {}).keys())
    provs = set(((cfg.get('models') or {}).get('providers') or {}).keys())

    fatal, warn = [], []

    def inspect(label, model):
        for mid in refs_of(model):
            p = provider_of(mid)
            if p is None:
                warn.append((label, mid, 'malformed id (no provider prefix)'))
                continue
            if p not in provs:
                # the fatal class: unregistered provider. 'ollama' additionally
                # resolves to the implicit LOCAL daemon, which is worse than a
                # clean failure because the error message blames authentication.
                extra = ' -> falls through to IMPLICIT LOCAL daemon 127.0.0.1:11434' if p == 'ollama' else ''
                fatal.append((label, mid, f'provider "{p}" NOT registered on this box{extra}'))
            elif mid not in allow:
                warn.append((label, mid, 'not in agents.defaults.models allowlist'))

    no_fallback, all_ollama = [], []

    for i, (aid, a) in enumerate(lst):
        label = f'agents[{i}]:{aid}'
        m = a.get('model')
        if m is None:
            continue
        inspect(label, m)
        if isinstance(m, str):
            no_fallback.append(label)
        elif isinstance(m, dict):
            chain = refs_of(m)
            if len(chain) <= 1:
                no_fallback.append(label)
            elif chain and all(provider_of(x) in OLLAMA_FAMILY for x in chain):
                all_ollama.append(label)

    # A missing heartbeat block is skipped, never an error: OpenClaw 2026.11.5+
    # retired it (doctor --fix moves the monitor into an automation job).
    for key, blk in (('agents.defaults.model', defs.get('model')),
                     ('agents.defaults.subagents.model', (defs.get('subagents') or {}).get('model')),
                     ('agents.defaults.heartbeat.model', (defs.get('heartbeat') or {}).get('model'))):
        if blk:
            inspect(key, blk)

    shared_models = list((defs.get('models') or {}).keys())
    shadowed_all = []
    for mid in shared_models:
        shadowed_all += [(a, mid, src) for a, src in unreachable_for(defs, lst, mid)]
    unreachable = []
    if args.require_model:
        unreachable = unreachable_for(defs, lst, args.require_model)
        if args.require_model not in shared_models:
            # absent from the shared catalog entirely: same order, same answer
            unreachable = unreachable or [('<shared allow-list>', 'agents.defaults.models')]

    if args.json:
        print(json.dumps({
            'config': args.config, 'agents': len(lst),
            'providers': sorted(provs), 'allowlist_size': len(allow),
            'fatal': [{'where': w, 'model': m, 'why': y} for w, m, y in fatal],
            'warnings': [{'where': w, 'model': m, 'why': y} for w, m, y in warn],
            'no_fallback_chain': no_fallback, 'all_ollama_chain': all_ollama,
            'shadowed_shared': [{'agent': a, 'model': m, 'allow_source': s} for a, m, s in shadowed_all],
            'required_model': args.require_model,
            'required_model_unreachable': [{'agent': a, 'allow_source': s} for a, s in unreachable],
        }, indent=2))
    else:
        print(f"verify-model-pins: {len(lst)} agents | providers={sorted(provs)} | allowlist={len(allow)}")
        if fatal:
            print(f"\nFATAL — these pins cannot resolve and WILL kill the agent at launch ({len(fatal)}):")
            for w, m, y in fatal:
                print(f"  ✗ {w}\n      {m}\n      {y}")
        if no_fallback:
            print(f"\nN31 — no fallback chain, single point of failure ({len(no_fallback)}):")
            for w in no_fallback[:40]:
                print(f"  ! {w}")
            if len(no_fallback) > 40:
                print(f"  … and {len(no_fallback) - 40} more")
        if all_ollama:
            print(f"\nALL-OLLAMA chain — an account-level cap takes these down together ({len(all_ollama)}):")
            for w in all_ollama[:20]:
                print(f"  ! {w}")
        if shadowed_all:
            print(f"\nSHADOWED shared models — on agents.defaults.models, unselectable by the agent ({len(shadowed_all)}):")
            for a, m, s in shadowed_all[:40]:
                print(f"  - {a}: {m}  (excluded by {s})")
            if len(shadowed_all) > 40:
                print(f"  … and {len(shadowed_all) - 40} more")
        if unreachable:
            print(f"\nREQUIRED MODEL UNREACHABLE — {args.require_model} ({len(unreachable)}):")
            for a, s in unreachable:
                print(f"  ✗ {a}  (excluded by {s})")
        if warn:
            print(f"\nWARNINGS ({len(warn)}):")
            for w, m, y in warn[:40]:
                print(f"  - {w}: {m} — {y}")
        if not (fatal or warn or no_fallback or all_ollama or shadowed_all or unreachable):
            print("\n✓ clean — every pin resolves, every agent has a fallback chain.")

    if fatal or unreachable:
        return 1
    if args.strict and (warn or no_fallback or all_ollama or shadowed_all):
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())

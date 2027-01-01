#!/usr/bin/env python3
# oc-schema-migrate.py — v1.0.0
#
# The `agents.list` -> `agents.entries` schema transform, plus the detector and
# the losslessness verifier that guard it. Pure, offline, stdlib-only, and it
# NEVER writes the file it is pointed at: `apply` writes to a separate output
# path and the caller performs the swap. That split exists so the shell driver
# (scripts/oc-atomic-upgrade.sh) can do the swap THROUGH the original inode and
# keep the config's owner/group/mode, which a root-run cron would otherwise
# destroy.
#
# ─── WHY THIS FILE EXISTS AT ALL ─────────────────────────────────────────────
#
# `openclaw doctor --fix` CANNOT perform this migration. Measured, not assumed:
# on 12 boxes the config's SHA-256 was byte-identical before and after a
# `doctor --fix` run, and `openclaw config schema` on 2026.7.1 / 2026.7.1-2
# reports the `agents` properties as exactly ["defaults","list"] — there is no
# `entries` for it to migrate to. It also has a measured SIDE EFFECT: on one box
# it silently rewrote `agents.defaults.models` pins. Any code that calls
# `doctor --fix` expecting a schema migration is calling a tool that does not do
# this job, and is risking model pins for nothing.
#
# ─── THE FOUR FACTS THAT FORCE THIS SHAPE ────────────────────────────────────
#
# 1. `additionalProperties: false` is set on `agents` in BOTH the old and the
#    new schema. So `entries` is INVALID on the old build and `list` is INVALID
#    on the new one. There is no config that is valid on both. A migration is
#    therefore never "safe to do early" — it is only ever safe to do in the same
#    window as the binary change.
#
# 2. The deployed runtime has no `entries` reader. agent-scope-config-BxAUeF6t.js
#    (identical on 2026.7.1 and 2026.7.1-2) contains only
#        listAgentEntries(cfg) { const list = cfg.agents?.list; ... }
#    A full-bundle scan of 4,597 files found ZERO real reads of `agents.entries`
#    against a control of 105 files referencing `agents.list`. Writing `entries`
#    onto a box still running that build enumerates ZERO agents: a silent, total
#    outage — strictly worse than the loud crash-loop it was meant to avoid.
#    The beta bundle (agent-scope-config-BxKPUdGc.js) DOES read both, but that
#    tolerance exists only AFTER the binary is installed.
#
# 3. A live process rewrites openclaw.json roughly once per minute,
#    byte-identically — observed while only `stat`/`sha256sum` were running.
#    Inference (labelled as such, not measured): it serializes the gateway's
#    in-memory model, which only knows `agents.list`. A hand-written `entries`
#    would therefore be normalized straight back out within about a minute. Any
#    migration performed while the gateway is UP will be silently reverted.
#
# 4. The runtime re-injects the id: it reads an entry and spreads `{...entry, id}`
#    using the DICT KEY as the id. Confirmed against a live box already on the
#    new shape: its `entries` is a dict whose entry objects carry NO `id` field.
#    That is why `apply` drops `id` from the body — leaving it in would be
#    harmless but off-shape, and `verify` asserts the exact round-trip.
#
# ─── THE TRANSFORM ───────────────────────────────────────────────────────────
#
#     agents.list: [ {id: "main", ...rest}, {id: "x", ...rest} ]
#       becomes
#     agents.entries: { "main": {...rest}, "x": {...rest} }
#
# `id` moves INTO the key and is REMOVED from the body; `agents.list` is
# deleted. Nothing else in the file is touched. A hand-performed conversion of
# exactly this shape was proven lossless on a live box: 177 agents before, 177
# after, sets identical.
#
# ─── WHAT THIS REFUSES TO DO ─────────────────────────────────────────────────
#
# Anything it cannot prove. A non-dict entry, a missing/blank/non-string `id`, a
# duplicate `id`, or a config already carrying BOTH keys all produce
# UNDETERMINED and exit 3. Guessing any of those would trade a loud crash-loop
# for silent agent loss, which is the exact failure mode this whole family of
# gates exists to prevent.
#
# ─── SUBCOMMANDS ─────────────────────────────────────────────────────────────
#
#   detect <config>
#       Print a one-line JSON verdict. Read-only.
#       exit 0  = CLEAN     (NEW_ENTRIES, or no `agents` block at all)
#       exit 10 = LEGACY    (`agents.list` present — needs migration)
#       exit 3  = UNDETERMINED (unreadable, unparseable, or ambiguous)
#
#   apply <config> <out>
#       Write the migrated config to <out>. <config> is never modified.
#       exit 0 = written, 3 = refused (reason on stderr), 1 = write failed.
#
#   verify <before> <after>
#       Prove the migration was lossless. exit 0 = proven, 1 = FAILED
#       (every failed assertion printed), 3 = could not be checked.
#
#   workspace <config>
#       Print the workspace this config resolves to, under the DUAL-SHAPE
#       precedence (entries.main -> list[id=main] -> defaults). Empty if none.
#       Always exit 0 — an absent workspace is a legitimate answer.
#
#   schema-keys <schema.json>
#       Read the output of `openclaw config schema` and print which keys the
#       INSTALLED BINARY actually accepts under `agents`, one per line. This is
#       the question the whole procedure turns on: the transform is only correct
#       against a build that reads `entries`, and the only authority on that is
#       the binary itself. exit 0 = answered, 3 = could not be determined (which
#       the caller MUST treat as "do not migrate", never as "migrate anyway").
#
#   plugin-attribute <doctor-output> <config>
#       Read the output of a bounded `openclaw doctor` and name the ONE plugin whose
#       module failed to load (ERR_MODULE_NOT_FOUND from a plugin export). Prints
#       "<plugin-id><TAB><failing import>". Evidence is a PATH COMPONENT of the failing
#       frame (extensions/<id>, @openclaw/<id>, openclaw-<id>) or "plugin <id>" in the
#       same error block, matched against the ids in `plugins.entries` that are not
#       already disabled - never a bare word, never an id the config does not carry.
#       exit 0 = attributed, 3 = no load error, or none/several candidates (prints why;
#       the caller must NOT disable anything on 3).
#
#   plugin-disable <config> <id> <out>
#       Write <config> to <out> with ONLY `plugins.entries.<id>.enabled` set to false.
#       The allow list, the entry's `config` and every other key are untouched, and an
#       entry that does not exist is never invented. Prints "was=<true|false|unset>".
#       exit 0 = written, 3 = refused, 1 = write failed.
#
#   workspace-moves <state-db> [<doctor-output>]
#       Read-only. Lists every workspace whose saved OpenClaw records
#       (state/openclaw.sqlite, table workspace_path_aliases) still belong to a
#       path that now resolves somewhere else, and says whether each one is a
#       plain folder move that `openclaw doctor --fix --force` may rebind. A move
#       is READY only when ALL of these hold:
#         - the old path is now a symlink (the folder moved and a link was left);
#         - the saved records belong to that link's own location (nothing else);
#         - the link resolves to an existing directory;
#         - no saved record already belongs to that directory;
#         - no other moved workspace resolves to the same directory.
#       Only workspaces of agents listed in <root>/openclaw.json (entries /
#       list `workspace` paths) are counted: doctor only rebinds those. Any
#       other saved alias is printed as "RETIRED <alias> -> <target>" and is
#       never pending or blocked (a box whose only findings are retired has
#       repointed=0 and needs no rebind or gateway stop).
#       With <doctor-output>, the doctor must have refused ONLY on the
#       workspace-state check (every other failing check is "blocked by" it),
#       or the answer is 3. Prints one RETIRED, MOVE or BLOCKED line per finding
#       and a last line "WORKSPACE_MOVES repointed=N ready=N blocked=N".
#       exit 0 = nothing blocked, 1 = at least one move blocked (named),
#       3 = undetermined (unreadable database, or a doctor refusal that is not
#       only the workspace-state check).
#
# ─── PYTHON COMPAT ───────────────────────────────────────────────────────────
# %-formatting and no f-strings throughout, matching the inline detectors
# already embedded in update-skills.sh / setup-weekly-update.sh, so this file
# runs on the oldest python3 any box in the fleet carries.

import json
import os
import re
import sys

SCHEMA_KEY_LEGACY = 'list'
SCHEMA_KEY_NEW = 'entries'

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2
EXIT_UNDETERMINED = 3
EXIT_LEGACY = 10


class Undetermined(Exception):
    """The instrument could not reach a verdict. NEVER collapses into a pass."""
    pass


def _load(path):
    try:
        with open(path, encoding='utf-8') as fh:
            return json.load(fh)
    except IOError as e:
        raise Undetermined('cannot read %s: %s' % (path, e))
    except ValueError as e:
        raise Undetermined('cannot parse %s as JSON: %s' % (path, e))
    except Exception as e:  # pragma: no cover - defensive
        raise Undetermined('cannot load %s: %s' % (path, e))


def _agents_block(cfg, path):
    if not isinstance(cfg, dict):
        raise Undetermined('%s does not contain a JSON object at the top level' % path)
    agents = cfg.get('agents')
    if agents is None:
        return None
    if not isinstance(agents, dict):
        raise Undetermined(
            '`agents` in %s is a %s, not an object — cannot determine the schema shape'
            % (path, type(agents).__name__))
    return agents


def _sniff_indent(path):
    """Match the file's existing indentation so a migration is a minimal diff.

    Falls back to 2, which is what every config observed in the fleet uses.
    Never fails: formatting is cosmetic and must not be able to block a
    migration.
    """
    try:
        with open(path, encoding='utf-8') as fh:
            for line in fh:
                stripped = line.lstrip(' ')
                if stripped != line and stripped.strip():
                    return len(line) - len(stripped)
    except Exception:
        pass
    return 2


def _ids_from_list(lst, path):
    """Extract the id of every legacy entry, refusing anything ambiguous."""
    if not isinstance(lst, list):
        raise Undetermined(
            '`agents.%s` in %s is a %s, not an array — this is not the legacy shape'
            % (SCHEMA_KEY_LEGACY, path, type(lst).__name__))
    ids = []
    seen = {}
    for idx, entry in enumerate(lst):
        if not isinstance(entry, dict):
            raise Undetermined(
                '`agents.%s[%d]` in %s is a %s, not an object — refusing to guess an id for it'
                % (SCHEMA_KEY_LEGACY, idx, path, type(entry).__name__))
        aid = entry.get('id')
        if not isinstance(aid, str) or not aid.strip():
            raise Undetermined(
                '`agents.%s[%d]` in %s has no usable string `id` (got %r) — the id becomes the '
                'dict KEY in the new shape, so an entry without one cannot be migrated without '
                'inventing a name for it' % (SCHEMA_KEY_LEGACY, idx, path, aid))
        if aid in seen:
            raise Undetermined(
                '`agents.%s` in %s declares id %r at BOTH index %d and index %d. The new shape is '
                'a dict keyed by id, so migrating would silently DROP one of them.'
                % (SCHEMA_KEY_LEGACY, path, aid, seen[aid], idx))
        seen[aid] = idx
        ids.append(aid)
    return ids


def resolve_workspace(cfg):
    """Resolve the workspace under DUAL-SHAPE precedence.

    Mirrors oc_resolve_workspace_announced() in update-skills.sh, which reads the
    main agent's own workspace BEFORE agents.defaults.workspace. The new-shape
    read is first so that this function returns the SAME answer either side of a
    migration — which is exactly the invariant the atomic upgrade asserts.

    That invariance is load-bearing, not cosmetic: the resolved workspace is
    CANON_DIR, the symlink TARGET for the box's shared AGENTS.md / TOOLS.md /
    USER.md. A migration that moved it would trade a loud outage for a silent
    one.

    Returns (path, source). path is '' when nothing is declared.
    """
    if not isinstance(cfg, dict):
        return ('', 'none')
    agents = cfg.get('agents')
    if not isinstance(agents, dict):
        return ('', 'none')

    entries = agents.get(SCHEMA_KEY_NEW)
    if isinstance(entries, dict):
        main = entries.get('main')
        if isinstance(main, dict) and main.get('workspace'):
            return (os.path.expanduser(main['workspace']), 'agents.entries.main.workspace')

    legacy = agents.get(SCHEMA_KEY_LEGACY)
    if isinstance(legacy, list):
        for entry in legacy:
            if isinstance(entry, dict) and entry.get('id') == 'main' and entry.get('workspace'):
                return (os.path.expanduser(entry['workspace']),
                        'agents.list[id=main].workspace')

    defaults = agents.get('defaults')
    if isinstance(defaults, dict) and defaults.get('workspace'):
        return (os.path.expanduser(defaults['workspace']), 'agents.defaults.workspace')

    return ('', 'none')


def detect(path):
    """Return (verdict, payload_dict). Raises Undetermined; never guesses."""
    cfg = _load(path)
    agents = _agents_block(cfg, path)
    ws, ws_src = resolve_workspace(cfg)

    payload = {
        'config': path,
        'workspace': ws,
        'workspace_source': ws_src,
        'agent_count': 0,
        'ids': [],
    }

    if agents is None:
        payload['verdict'] = 'NO_AGENTS'
        payload['detail'] = 'no `agents` block at all — neither schema key can be present'
        return payload

    has_legacy = SCHEMA_KEY_LEGACY in agents
    has_new = SCHEMA_KEY_NEW in agents

    if has_legacy and has_new:
        raise Undetermined(
            '%s carries BOTH `agents.%s` and `agents.%s`. `additionalProperties: false` is set on '
            '`agents` in both schema versions, so this config is INVALID ON EVERY BUILD. Refusing '
            'to pick a winner — a human has to decide which one is real.'
            % (path, SCHEMA_KEY_LEGACY, SCHEMA_KEY_NEW))

    if has_new:
        entries = agents[SCHEMA_KEY_NEW]
        if not isinstance(entries, dict):
            raise Undetermined(
                '`agents.%s` in %s is a %s, not an object — that is not the new shape either'
                % (SCHEMA_KEY_NEW, path, type(entries).__name__))
        payload['verdict'] = 'NEW_ENTRIES'
        payload['agent_count'] = len(entries)
        payload['ids'] = sorted(entries.keys())
        payload['detail'] = 'already on the new `agents.%s` shape (%d agent(s))' % (
            SCHEMA_KEY_NEW, len(entries))
        return payload

    if has_legacy:
        ids = _ids_from_list(agents[SCHEMA_KEY_LEGACY], path)
        payload['verdict'] = 'LEGACY_LIST'
        payload['agent_count'] = len(ids)
        payload['ids'] = sorted(ids)
        payload['detail'] = (
            'legacy `agents.%s` array present (%d agent(s)) — the 2026.7.2-beta line rejects this '
            'key with `agents: Unrecognized key: "list"` and exits 78 (EX_CONFIG) ~0.4s after start'
            % (SCHEMA_KEY_LEGACY, len(ids)))
        return payload

    payload['verdict'] = 'NO_AGENTS'
    payload['detail'] = (
        '`agents` block present (%d key(s)) but carries NEITHER `%s` NOR `%s` — no agents are '
        'declared here at all' % (len(agents), SCHEMA_KEY_LEGACY, SCHEMA_KEY_NEW))
    return payload


def transform(cfg, path):
    """Return the migrated config. Pure: `cfg` is not modified.

    Key ORDER is preserved and `entries` is written exactly where `list` was, so
    the migration reads as a one-key rename in a diff rather than a reshuffle.
    """
    agents = _agents_block(cfg, path)
    if agents is None or SCHEMA_KEY_LEGACY not in agents:
        raise Undetermined(
            '%s has no `agents.%s` to migrate — refusing to write a config that was not asked for'
            % (path, SCHEMA_KEY_LEGACY))
    if SCHEMA_KEY_NEW in agents:
        raise Undetermined(
            '%s carries BOTH schema keys — refusing to migrate (see detect)' % path)

    legacy = agents[SCHEMA_KEY_LEGACY]
    ids = _ids_from_list(legacy, path)

    entries = {}
    for entry, aid in zip(legacy, ids):
        body = dict(entry)
        # The id becomes the dict KEY. The runtime re-injects it as
        # `{...entry, id}` from that key, so keeping it in the body would be
        # redundant — and a live box already on the new shape carries no `id`
        # inside its entry objects.
        body.pop('id', None)
        entries[aid] = body

    new_agents = {}
    for key, value in agents.items():
        if key == SCHEMA_KEY_LEGACY:
            new_agents[SCHEMA_KEY_NEW] = entries
        else:
            new_agents[key] = value

    new_cfg = {}
    for key, value in cfg.items():
        new_cfg[key] = new_agents if key == 'agents' else value
    return new_cfg


def verify(before_path, after_path):
    """Prove the migration was lossless. Returns a list of failures (empty = proven)."""
    before = _load(before_path)
    after = _load(after_path)
    b_agents = _agents_block(before, before_path)
    a_agents = _agents_block(after, after_path)
    failures = []

    if b_agents is None or SCHEMA_KEY_LEGACY not in b_agents:
        raise Undetermined(
            'the BEFORE config %s has no `agents.%s` — there is no migration to verify'
            % (before_path, SCHEMA_KEY_LEGACY))
    if a_agents is None:
        failures.append('AFTER config %s has no `agents` block at all' % after_path)
        return failures

    # 1. the legacy key is gone
    if SCHEMA_KEY_LEGACY in a_agents:
        failures.append(
            'AFTER config STILL carries `agents.%s` — the migration did not happen'
            % SCHEMA_KEY_LEGACY)

    # 2. the new key exists and is a dict
    entries = a_agents.get(SCHEMA_KEY_NEW)
    if not isinstance(entries, dict):
        failures.append(
            'AFTER config `agents.%s` is %s, not an object'
            % (SCHEMA_KEY_NEW, type(entries).__name__ if entries is not None else 'absent'))
        return failures

    legacy = b_agents[SCHEMA_KEY_LEGACY]
    try:
        b_ids = _ids_from_list(legacy, before_path)
    except Undetermined as e:
        failures.append('BEFORE config could not be enumerated: %s' % e)
        return failures

    # 3. COUNT is identical
    if len(entries) != len(b_ids):
        failures.append(
            'AGENT COUNT CHANGED: %d before, %d after — %d agent(s) would be lost'
            % (len(b_ids), len(entries), len(b_ids) - len(entries)))

    # 4. the KEY SET equals the ID SET exactly (both directions, named)
    b_set = set(b_ids)
    a_set = set(entries.keys())
    missing = sorted(b_set - a_set)
    extra = sorted(a_set - b_set)
    if missing:
        failures.append(
            'AGENTS LOST: %d id(s) present before and MISSING after: %s'
            % (len(missing), ', '.join(missing)))
    if extra:
        failures.append(
            'AGENTS INVENTED: %d key(s) after that were not ids before: %s'
            % (len(extra), ', '.join(extra)))

    # 5. every entry round-trips EXACTLY through the runtime's own `{...entry, id}`
    for entry, aid in zip(legacy, b_ids):
        if aid not in entries:
            continue
        rebuilt = dict(entries[aid])
        rebuilt['id'] = aid
        if rebuilt != entry:
            b_keys = set(entry.keys())
            a_keys = set(rebuilt.keys())
            lost = sorted(b_keys - a_keys)
            gained = sorted(a_keys - b_keys)
            changed = sorted(
                k for k in (b_keys & a_keys) if entry.get(k) != rebuilt.get(k))
            failures.append(
                'AGENT %r DID NOT ROUND-TRIP: lost=%s gained=%s changed=%s'
                % (aid, lost or 'none', gained or 'none', changed or 'none'))

    # 6. every OTHER key inside `agents` is untouched
    for key in set(b_agents.keys()) | set(a_agents.keys()):
        if key in (SCHEMA_KEY_LEGACY, SCHEMA_KEY_NEW):
            continue
        if key not in b_agents:
            failures.append('`agents.%s` was ADDED by the migration' % key)
        elif key not in a_agents:
            failures.append('`agents.%s` was REMOVED by the migration' % key)
        elif b_agents[key] != a_agents[key]:
            failures.append(
                '`agents.%s` was MODIFIED by the migration — the transform must only touch the '
                'schema key' % key)

    # 7. every OTHER top-level key is untouched
    for key in set(before.keys()) | set(after.keys()):
        if key == 'agents':
            continue
        if key not in before:
            failures.append('top-level key `%s` was ADDED by the migration' % key)
        elif key not in after:
            failures.append('top-level key `%s` was REMOVED by the migration' % key)
        elif before[key] != after[key]:
            failures.append(
                'top-level key `%s` was MODIFIED by the migration — the transform must only touch '
                '`agents`' % key)

    # 8. the resolved workspace did not move
    ws_b, src_b = resolve_workspace(before)
    ws_a, src_a = resolve_workspace(after)
    if ws_b != ws_a:
        failures.append(
            'RESOLVED WORKSPACE MOVED: %r (from %s) -> %r (from %s). That path is CANON_DIR, the '
            'symlink target for this box\'s shared AGENTS.md/TOOLS.md/USER.md — accepting this '
            'would trade a loud crash-loop for a silent one.'
            % (ws_b or '<none>', src_b, ws_a or '<none>', src_a))

    return failures


def _resolve_ref(doc, node, depth=0):
    """Follow a local `$ref` (#/a/b/c) one or more hops. Returns node or None."""
    while isinstance(node, dict) and '$ref' in node and depth < 16:
        ref = node.get('$ref')
        if not isinstance(ref, str) or not ref.startswith('#/'):
            return None
        cur = doc
        for part in ref[2:].split('/'):
            part = part.replace('~1', '/').replace('~0', '~')
            if not isinstance(cur, dict) or part not in cur:
                return None
            cur = cur[part]
        node = cur
        depth += 1
    return node


def _find_agents_props(doc):
    """Find the property names the schema allows under `agents`.

    Tries the obvious location first, then walks the whole document for any
    mapping whose key is `agents` and whose (possibly $ref'd) value declares
    `properties`. Deliberately conservative: it returns None rather than a
    guess, because the caller uses this to decide whether to REWRITE a live
    config, and a wrong answer there is a silent total outage.
    """
    direct = None
    if isinstance(doc, dict):
        props = doc.get('properties')
        if isinstance(props, dict) and 'agents' in props:
            direct = _resolve_ref(doc, props['agents'])
    if isinstance(direct, dict) and isinstance(direct.get('properties'), dict):
        return sorted(direct['properties'].keys())

    stack = [doc]
    seen = 0
    while stack and seen < 20000:
        node = stack.pop()
        seen += 1
        if isinstance(node, dict):
            for key, value in node.items():
                if key == 'agents':
                    resolved = _resolve_ref(doc, value)
                    if isinstance(resolved, dict) and isinstance(resolved.get('properties'), dict):
                        return sorted(resolved['properties'].keys())
                if isinstance(value, (dict, list)):
                    stack.append(value)
        elif isinstance(node, list):
            for value in node:
                if isinstance(value, (dict, list)):
                    stack.append(value)
    return None


# ─── skills.workshop.autonomous.mode (OpenClaw 2026.10.5) ────────────────────
# 2026.10.5 retired Skill Workshop proposals: `autonomous.mode` accepts only
# "off" | "auto" (2026.10.1-2026.10.4 also accept "propose"), and
# `skills.workshop` is additionalProperties:false, so a config still holding
# "propose" (or approvalPolicy / maxPending) is REJECTED and EVERY openclaw CLI
# command exits 1. The vendor's own `openclaw doctor --fix` maps propose -> "off"
# and drops approvalPolicy / maxPending (docs/gateway/doctor/config-migrations.md);
# this is the same map, driven by the installed binary's schema so older builds
# that still accept "propose" are left exactly as they are. "off" is also the
# only value that keeps the burn-guard intent (no background learning review).
WORKSHOP_MODE_MAP = {'propose': 'off'}
WORKSHOP_RETIRED_KEYS = ('approvalPolicy', 'maxPending')


def _walk_props(doc, path):
    node = doc
    for part in path:
        node = _resolve_ref(doc, node)
        props = node.get('properties') if isinstance(node, dict) else None
        if not isinstance(props, dict) or part not in props:
            return None
        node = props[part]
    return _resolve_ref(doc, node)


def _workshop_schema(doc):
    """(allowed_modes, workshop_property_names), or None when this build has no
    skills.workshop.autonomous.mode at all. Raises Undetermined if the key exists
    but its allowed values cannot be read."""
    mode = _walk_props(doc, ('skills', 'workshop', 'autonomous', 'mode'))
    if mode is None:
        return None
    allowed = set()
    stack = [mode]
    while stack:
        node = _resolve_ref(doc, stack.pop())
        if not isinstance(node, dict):
            continue
        if isinstance(node.get('const'), str):
            allowed.add(node['const'])
        allowed.update(v for v in (node.get('enum') or []) if isinstance(v, str))
        stack.extend((node.get('anyOf') or []) + (node.get('oneOf') or []))
    if not allowed:
        raise Undetermined('skills.workshop.autonomous.mode exists in the schema but lists no allowed values')
    ws = _walk_props(doc, ('skills', 'workshop'))
    return allowed, set((ws or {}).get('properties') or {})


def workshop_target(allowed):
    """The value the burn guard should write: "propose" where the build still
    accepts it (the proven behaviour on 2026.10.1-2026.10.4), else "off"."""
    for want in ('propose', 'off'):
        if want in allowed:
            return want
    raise Undetermined('build accepts neither "propose" nor "off"')


def workshop_transform(cfg, allowed, props):
    """Mutate cfg in place; return the list of changes made (empty = valid already)."""
    skills = cfg.get('skills')
    ws = skills.get('workshop') if isinstance(skills, dict) else None
    if not isinstance(ws, dict):
        return []
    changes = []
    auto = ws.get('autonomous')
    mode = auto.get('mode') if isinstance(auto, dict) else None
    if mode is not None and mode not in allowed:
        new = WORKSHOP_MODE_MAP.get(mode) if isinstance(mode, str) else None
        if new not in allowed:
            raise Undetermined('skills.workshop.autonomous.mode holds a value this build rejects '
                               'and no migration is known for it - refusing to guess')
        auto['mode'] = new
        changes.append('skills.workshop.autonomous.mode "%s" -> "%s"' % (mode, new))
    for key in WORKSHOP_RETIRED_KEYS:
        if key in ws and key not in props:
            del ws[key]
            changes.append('removed retired skills.workshop.%s' % key)
    return changes


# ─── PLUGIN QUARANTINE (#24) ─────────────────────────────────────────────────
_LOAD_ERR = re.compile(r'ERR_MODULE_NOT_FOUND|ERR_PACKAGE_PATH_NOT_EXPORTED|Cannot find (?:module|package) ')
_SDK_IMPORT = re.compile(r'(openclaw/plugin-sdk/[A-Za-z0-9_./-]+)')
_MISSING_IMPORT = re.compile(r"Cannot find (?:module|package) '([^']{1,200})'")


def _plugin_entries(cfg):
    plugins = cfg.get('plugins') if isinstance(cfg, dict) else None
    entries = plugins.get('entries') if isinstance(plugins, dict) else None
    return entries if isinstance(entries, dict) else {}


def _block_names_plugin(block, pid):
    """True when the error block ties the failure to plugin <pid> by a path component."""
    for tok in re.findall(r"[^\s'\"()<>,;]+", block):
        parts = tok.replace('\\', '/').split('/')
        for i in range(1, len(parts)):
            if parts[i] == pid and parts[i - 1] in ('extensions', '@openclaw', 'plugins'):
                return True
        if ('openclaw-' + pid) in parts or (pid + '-plugin') in parts:
            return True
    return re.search(r'plugins?[ :"\'`\[]+' + re.escape(pid) + r'(?![A-Za-z0-9_-])', block) is not None


def attribute_plugin(text, cfg):
    """(plugin id, failing import) for the single enabled plugin entry the load error names."""
    lines = text.splitlines()
    hits = [i for i, ln in enumerate(lines) if _LOAD_ERR.search(ln)]
    if not hits:
        raise Undetermined('no module-load error in the doctor output')
    ids = [k for k, v in _plugin_entries(cfg).items()
           if isinstance(k, str) and isinstance(v, dict) and v.get('enabled') is not False]
    count = {}
    imports = {}
    for i in hits:
        block = '\n'.join(lines[max(0, i - 2):i + 4])
        m = _SDK_IMPORT.search(block) or _MISSING_IMPORT.search(block)
        imp = re.sub(r'[^A-Za-z0-9_./@:-]', '?', m.group(1))[:200] if m else '(import not shown)'
        for pid in ids:
            if _block_names_plugin(block, pid):
                count[pid] = count.get(pid, 0) + 1
                imports.setdefault(pid, imp)
    if not count:
        raise Undetermined('a module-load error appears but names no enabled plugin entry of this config')
    best = max(count.values())
    top = sorted(k for k, v in count.items() if v == best)
    if len(top) != 1:
        raise Undetermined('the module-load errors name several plugins equally (%s) - not attributable'
                           % ', '.join(re.sub(r'[^A-Za-z0-9_.@/-]', '?', t) for t in top))
    return top[0], imports[top[0]]


def plugin_disable(cfg, pid):
    """Set plugins.entries.<pid>.enabled = false and nothing else; returns the previous value."""
    entry = _plugin_entries(cfg).get(pid)
    if not isinstance(entry, dict):
        raise Undetermined('plugins.entries has no entry for that plugin - nothing to disable, and an entry is never invented')
    was = entry.get('enabled', 'unset')
    entry['enabled'] = False
    return {True: 'true', False: 'false'}.get(was, 'unset') if isinstance(was, (bool, str)) else 'other'


# ─── WORKSPACE MOVES (v1.5.0 of oc-atomic-upgrade.sh) ────────────────────────
# OpenClaw keys a workspace's saved setup records by the resolved (symlink-free)
# path it had when it was set up. The ten-department migration moved department
# folders to departments/<group>/<name> and left a symlink at the old path, so the
# records stayed under the old path while the path now resolves to the new folder.
# OpenClaw 2026.12.x doctor then refuses ("Failing check workspace-state"), and the
# only non-interactive way to let it transfer the records is `doctor --fix --force`.
# This check decides whether every such finding is a plain folder move first.
_FAILING_CHECK = re.compile(r'^\W*Failing check ([A-Za-z0-9_.-]+) \(([A-Za-z0-9_-]+)\)(.*)$')


def _ws_norm(p):
    import unicodedata
    return unicodedata.normalize('NFC', os.path.normpath(p))


def _ws_link_location(p):
    """The resolved spelling of the link ITSELF (its parent resolved, its own name kept)."""
    return _ws_norm(os.path.join(os.path.realpath(os.path.dirname(p)), os.path.basename(p)))


def workspace_refusal_only(text):
    """True when the doctor's failing checks are workspace-state and checks blocked by it, nothing else."""
    seen_ws = False
    for line in text.splitlines():
        m = _FAILING_CHECK.match(line.strip())
        if not m:
            continue
        name, kind, rest = m.group(1), m.group(2), m.group(3)
        if name == 'workspace-state':
            seen_ws = True
            continue
        if kind == 'blocked-by-prior-refusal' and '"workspace-state"' in rest:
            continue
        return False
    return seen_ws


def _configured_workspaces(db_path):
    """Real paths of the workspaces of agents listed in this box's openclaw.json.

    Empty when the config cannot be found or declares no agent workspace: then
    nothing can be called retired and every saved record is judged as before."""
    cfg = os.environ.get('OC_OPENCLAW_CONFIG', '').strip() or os.environ.get('OPENCLAW_CONFIG_PATH', '').strip()
    if not cfg:
        cand = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(db_path))), 'openclaw.json')
        if os.path.isfile(cand):
            cfg = cand
    if not cfg or not os.path.isfile(cfg):
        return set()
    try:
        with open(cfg, encoding='utf-8') as fh:
            data = json.load(fh)
    except (IOError, ValueError):
        return set()
    agents = data.get('agents') if isinstance(data, dict) else None
    if not isinstance(agents, dict):
        return set()
    items = []
    entries = agents.get('entries')
    if isinstance(entries, dict):
        items += list(entries.values())
    lst = agents.get('list')
    if isinstance(lst, list):
        items += lst
    base = os.path.dirname(os.path.abspath(cfg))
    out = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        ws = item.get('workspace')
        if not isinstance(ws, str) or not ws.strip():
            continue
        w = os.path.expanduser(ws.strip())
        if not os.path.isabs(w):
            w = os.path.join(base, w)
        try:
            out.add(_ws_norm(os.path.realpath(w)))
        except (OSError, ValueError):
            continue
    return out


def workspace_moves(db_path):
    """(moves, retired): moves is [(alias, target, None | blocked reason)] for every saved
    alias that no longer resolves to its records; retired is [(alias, target)] for saved
    aliases that are not the workspace of any agent listed in openclaw.json (OpenClaw's
    doctor rebinds only configured agents' workspaces, so these are never pending)."""
    import sqlite3
    if not os.path.isfile(db_path):
        raise Undetermined('no state database at %s' % db_path)
    try:
        try:
            from urllib.parse import quote
        except ImportError:
            from urllib import quote
        con = sqlite3.connect('file:%s?mode=ro' % quote(os.path.abspath(db_path)), uri=True)
        try:
            rows = con.execute('select alias_path, workspace_path from workspace_path_aliases').fetchall()
            owned = set(r[0] for r in con.execute(
                'select workspace_path from workspace_setup_state where workspace_path is not null').fetchall())
        finally:
            con.close()
    except sqlite3.Error as e:
        raise Undetermined('cannot read workspace records from %s: %s' % (db_path, e))
    owned |= set(r[1] for r in rows)
    configured = _configured_workspaces(db_path)
    found = []
    retired = []
    for alias, stored in rows:
        if not alias or not stored or not os.path.exists(alias):
            continue                       # a path that is gone is not a repoint (doctor skips it too)
        target = _ws_norm(os.path.realpath(alias))
        if target == stored:
            continue
        if configured and target not in configured:
            retired.append((alias, target))
            continue
        found.append((alias, stored, target))
    targets = {}
    for _a, _s, t in found:
        targets[t] = targets.get(t, 0) + 1
    out = []
    for alias, stored, target in found:
        why = None
        if not os.path.islink(alias):
            why = 'the old path is not a symlink, so this is not a folder move that left a link behind'
        elif _ws_link_location(alias) != stored:
            why = 'its saved records belong to %s, not to the link itself' % stored
        elif not os.path.isdir(target):
            why = 'the link does not resolve to an existing directory'
        elif target in owned:
            why = 'saved records already belong to the destination %s; nothing may be merged' % target
        elif targets[target] > 1:
            why = 'more than one moved workspace resolves to %s' % target
        out.append((alias, target, why))
    return out, retired


def _usage(stream=sys.stderr):
    stream.write(
        'Usage:\n'
        '  oc-schema-migrate.py detect    <config>          # 0=clean 10=legacy 3=undetermined\n'
        '  oc-schema-migrate.py apply     <config> <out>    # 0=written 3=refused 1=write failed\n'
        '  oc-schema-migrate.py verify    <before> <after>  # 0=proven 1=FAILED 3=uncheckable\n'
        '  oc-schema-migrate.py workspace <config>          # prints the resolved workspace\n'
        '  oc-schema-migrate.py schema-keys <schema.json>   # 0=answered 3=undeterminable\n'
        '  oc-schema-migrate.py workshop-target  <schema.json>                # prints propose|off (nothing if the build has no such key)\n'
        '  oc-schema-migrate.py workshop-migrate <schema.json> <config> <out> # 0=ok (out written ONLY if changed) 3=refused\n'
        '  oc-schema-migrate.py plugin-attribute <doctor-output> <config>     # 0=prints <id><TAB><import> 3=not attributable\n'
        '  oc-schema-migrate.py plugin-disable   <config> <id> <out>          # 0=written (only plugins.entries.<id>.enabled) 3=refused\n'
        '  oc-schema-migrate.py workspace-moves  <state-db> [<doctor-output>] # 0=nothing blocked 1=a move blocked 3=undetermined\n')


def main(argv):
    if len(argv) < 2:
        _usage()
        return EXIT_USAGE
    cmd = argv[1]

    if cmd == 'detect':
        if len(argv) != 3:
            _usage()
            return EXIT_USAGE
        try:
            payload = detect(argv[2])
        except Undetermined as e:
            print(json.dumps({'verdict': 'UNDETERMINED', 'detail': str(e), 'config': argv[2]},
                             sort_keys=True))
            return EXIT_UNDETERMINED
        print(json.dumps(payload, sort_keys=True))
        return EXIT_LEGACY if payload['verdict'] == 'LEGACY_LIST' else EXIT_OK

    if cmd == 'apply':
        if len(argv) != 4:
            _usage()
            return EXIT_USAGE
        src, out = argv[2], argv[3]
        try:
            cfg = _load(src)
            new_cfg = transform(cfg, src)
        except Undetermined as e:
            sys.stderr.write('REFUSED: %s\n' % e)
            return EXIT_UNDETERMINED
        indent = _sniff_indent(src)
        try:
            with open(out, 'w', encoding='utf-8') as fh:
                json.dump(new_cfg, fh, indent=indent, ensure_ascii=False)
                fh.write('\n')
        except Exception as e:
            sys.stderr.write('WRITE FAILED: could not write %s: %s\n' % (out, e))
            return EXIT_FAIL
        agents = new_cfg.get('agents') or {}
        sys.stderr.write('migrated %d agent(s) from `agents.%s` to `agents.%s` -> %s\n' % (
            len(agents.get(SCHEMA_KEY_NEW) or {}), SCHEMA_KEY_LEGACY, SCHEMA_KEY_NEW, out))
        return EXIT_OK

    if cmd == 'verify':
        if len(argv) != 4:
            _usage()
            return EXIT_USAGE
        try:
            failures = verify(argv[2], argv[3])
        except Undetermined as e:
            sys.stderr.write('UNDETERMINED: %s\n' % e)
            return EXIT_UNDETERMINED
        if failures:
            sys.stderr.write('MIGRATION VERIFICATION FAILED (%d):\n' % len(failures))
            for f in failures:
                sys.stderr.write('  - %s\n' % f)
            return EXIT_FAIL
        print('VERIFIED: migration is lossless')
        return EXIT_OK

    if cmd == 'workspace':
        if len(argv) != 3:
            _usage()
            return EXIT_USAGE
        try:
            cfg = _load(argv[2])
        except Undetermined:
            # An unreadable config has no resolvable workspace, and this
            # subcommand's contract is "print the answer or print nothing".
            # The CALLER's detect/verify step is what fails closed on
            # unreadability — duplicating that here would just make the
            # workspace probe a second, redundant failure path.
            return EXIT_OK
        ws, _src = resolve_workspace(cfg)
        sys.stdout.write(ws)
        return EXIT_OK

    if cmd == 'schema-keys':
        if len(argv) != 3:
            _usage()
            return EXIT_USAGE
        try:
            doc = _load(argv[2])
        except Undetermined as e:
            sys.stderr.write('UNDETERMINED: %s\n' % e)
            return EXIT_UNDETERMINED
        keys = _find_agents_props(doc)
        if keys is None:
            sys.stderr.write(
                'UNDETERMINED: could not locate the `agents` property set in %s. Refusing to guess '
                'which schema this binary speaks — the caller must NOT migrate on an unanswered '
                'schema probe.\n' % argv[2])
            return EXIT_UNDETERMINED
        for key in keys:
            print(key)
        return EXIT_OK

    if cmd in ('workshop-target', 'workshop-migrate'):
        if len(argv) != (3 if cmd == 'workshop-target' else 5):
            _usage()
            return EXIT_USAGE
        try:
            found = _workshop_schema(_load(argv[2]))
            if found is None:
                if cmd == 'workshop-migrate':
                    print('n/a: this build has no skills.workshop.autonomous.mode')
                return EXIT_OK
            allowed, props = found
            if cmd == 'workshop-target':
                print(workshop_target(allowed))
                return EXIT_OK
            cfg = _load(argv[3])
            changes = workshop_transform(cfg, allowed, props)
        except Undetermined as e:
            sys.stderr.write('REFUSED: %s\n' % e)
            return EXIT_UNDETERMINED
        if not changes:
            print('unchanged')
            return EXIT_OK
        try:
            with open(argv[4], 'w', encoding='utf-8') as fh:
                json.dump(cfg, fh, indent=_sniff_indent(argv[3]), ensure_ascii=False)
                fh.write('\n')
        except Exception as e:
            sys.stderr.write('WRITE FAILED: could not write %s: %s\n' % (argv[4], e))
            return EXIT_FAIL
        print('migrated: ' + '; '.join(changes))
        return EXIT_OK

    if cmd == 'plugin-attribute':
        if len(argv) != 4:
            _usage()
            return EXIT_USAGE
        try:
            with open(argv[2], encoding='utf-8', errors='replace') as fh:
                text = fh.read()
            pid, imp = attribute_plugin(text, _load(argv[3]))
        except (IOError, Undetermined) as e:
            print('NONE: %s' % e)
            return EXIT_UNDETERMINED
        print('%s\t%s' % (pid, imp))
        return EXIT_OK

    if cmd == 'plugin-disable':
        if len(argv) != 5:
            _usage()
            return EXIT_USAGE
        try:
            cfg = _load(argv[2])
            was = plugin_disable(cfg, argv[3])
        except Undetermined as e:
            sys.stderr.write('REFUSED: %s\n' % e)
            return EXIT_UNDETERMINED
        try:
            with open(argv[4], 'w', encoding='utf-8') as fh:
                json.dump(cfg, fh, indent=_sniff_indent(argv[2]), ensure_ascii=False)
                fh.write('\n')
        except Exception as e:
            sys.stderr.write('WRITE FAILED: could not write %s: %s\n' % (argv[4], e))
            return EXIT_FAIL
        print('was=%s' % was)
        return EXIT_OK

    if cmd == 'workspace-moves':
        if len(argv) not in (3, 4):
            _usage()
            return EXIT_USAGE
        if len(argv) == 4:
            try:
                with open(argv[3], encoding='utf-8', errors='replace') as fh:
                    text = fh.read()
            except IOError as e:
                print('UNDETERMINED: cannot read the doctor output: %s' % e)
                return EXIT_UNDETERMINED
            if not workspace_refusal_only(text):
                print('UNDETERMINED: doctor did not refuse on the workspace-state check alone; --force is not used for anything else')
                return EXIT_UNDETERMINED
        try:
            moves, retired = workspace_moves(argv[2])
        except Undetermined as e:
            print('UNDETERMINED: %s' % e)
            return EXIT_UNDETERMINED
        for alias, target in retired:
            print('RETIRED %s -> %s: not a workspace of any agent in openclaw.json' % (alias, target))
        blocked = 0
        for alias, target, why in moves:
            if why is None:
                print('MOVE %s -> %s' % (alias, target))
            else:
                blocked += 1
                print('BLOCKED %s -> %s: %s' % (alias, target, why))
        print('WORKSPACE_MOVES repointed=%d ready=%d blocked=%d' % (len(moves), len(moves) - blocked, blocked))
        return EXIT_FAIL if blocked else EXIT_OK

    _usage()
    return EXIT_USAGE


if __name__ == '__main__':
    sys.exit(main(sys.argv))

#!/usr/bin/env python3
"""ensure-reasoning.py -- reasoning-level guard (G1/G2).

Every model entry the gateway reads must carry reasoning ON, all five
thinking levels (low, medium, high, xhigh, max) and its REAL context
window. Nothing here invents a window: a missing window is restored only
from provider metadata found on the box itself -- the box config's own
sibling entries first, then an optional --metadata catalog. A window that
cannot be sourced is reported UNRESOLVED and the entry is left alone;
the --check gate then FAILs naming it. 128000 is never written.

Surfaces checked:
  * <root>/openclaw.json  models.providers.<p>.models[]  (MERGE only:
    existing entries preserved, missing fields added)
  * per-agent catalog providers.<p>.models[]  (shape {"providers": {...}};
    also the bare providers map if present). Catalog path resolves per
    entry: <entry agentDir>/models.json when agents.entries[].agentDir
    is set for that agent (agent/ subdir fallback), else
    <root>/agents/<id>/models.json (then <root>/agents/<id>/agent/models.json).
    openclaw.json entries stay merge-preserved; per-agent catalogs are
    REGENERATED from the surviving global providers in run() step 2
    below (this module's run() merges catalogs only as the fallback when
    the regenerator is not deployed beside it) -- either way the
    global provider/id set is exact, and merge-preserve applies only
    within surviving entries.
Catalog completeness: each per-agent file gains every provider its agent
chain (primary + fallbacks, else agents.defaults chain) names, copied
from the config provider block. models.mode=replace mitigates the
gateway read today; the catalogs must still carry the chain (order file).

Merge semantics: existing entry fields are preserved verbatim (unknown
fields included). Missing reasoning/levels/compat are ADDED; a partial
levels list is UNIONED to the five. Existing contextWindow/maxTokens are
never overwritten. Files with zero changes are never rewritten, so a
second run is byte-identical and logs 0 fixes.

Embedding / Codex-runtime providers (google, openai in the box config)
are skipped, matching check-reasoning-levels.py.

Usage:
  ensure-reasoning.py [--root DIR] [--metadata FILE] [--check] [--dry-run]
                      [--json] [config.json]
Exit: 0 clean / fixed / dry-run done, 1 gaps remain (check or unresolved), 2 usage/IO.
Stdlib only. Never prints secret values.
"""
from __future__ import annotations
import argparse, copy, json, os, stat, sys
from pathlib import Path

LEVELS = ["low", "medium", "high", "xhigh", "max"]
OLLAMA_LEVELS = ["low", "medium", "high", "max"]
SKIP_PROVIDERS = {"google", "openai"}


def _want_levels(provider):
    # Ollama plugin hard-codes low/medium/high/max (no xhigh); config
    # cannot change it, so ollama entries require only those four and
    # ensure never writes xhigh there. All other providers: all five.
    return OLLAMA_LEVELS if str(provider) == "ollama" else LEVELS


def _levels_of(entry):
    compat = entry.get("compat") if isinstance(entry, dict) else None
    if isinstance(compat, dict):
        raw = compat.get("supportedReasoningEfforts")
        if isinstance(raw, list):
            return [str(x) for x in raw]
        if isinstance(raw, dict):
            return [str(x) for x in raw.keys()]
    return []


def missing_of(entry, provider=None):
    if not isinstance(entry, dict):
        return ["entry"]
    miss = []
    if entry.get("reasoning") is not True:
        miss.append("reasoning")
    if not set(_want_levels(provider)) <= set(_levels_of(entry)):
        miss.append("levels")
    if not entry.get("contextWindow"):
        miss.append("contextWindow")
    return miss


def _metadata_index(doc):
    """{provider: {id: entry}} from an optional metadata catalog doc.

    Accepts {"providers": {p: {"models": [...]}}} (config shape) or a
    bare {p: {"models": [...]}} map. Values are copied, never mutated.
    """
    out = {}
    if not isinstance(doc, dict):
        return out
    provs = doc.get("providers") if isinstance(doc.get("providers"), dict) else doc
    if not isinstance(provs, dict):
        return out
    for pn, pv in provs.items():
        if not isinstance(pv, dict):
            continue
        rows = {}
        for m in pv.get("models") or []:
            if isinstance(m, dict) and m.get("id"):
                rows[str(m["id"])] = m
        if rows:
            out[str(pn)] = rows
    return out


def _sibling_window(providers, provider, model_id):
    """contextWindow for model_id from the same provider block, else from a
    provider whose entry id ends with /<model_id> or equals it. None if the
    box config itself carries no such metadata."""
    want = str(model_id)
    pv = providers.get(provider) if isinstance(providers, dict) else None
    rows = (pv or {}).get("models") or [] if isinstance(pv, dict) else []
    for m in rows:
        if isinstance(m, dict) and str(m.get("id")) == want and m.get("contextWindow"):
            return m["contextWindow"]
    for pn, pv2 in (providers or {}).items():
        for m in (pv2 or {}).get("models") or [] if isinstance(pv2, dict) else []:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or "")
            if m.get("contextWindow") and (mid == want or mid.endswith("/" + want)):
                return m["contextWindow"]
    return None


def merge_entry(entry, providers, metadata, provider):
    """Restore missing reasoning/levels/window in place. Returns list of
    field names restored. Existing fields (known or unknown) untouched."""
    fixed = []
    meta_entry = ((metadata.get(provider) or {}).get(str(entry.get("id"))) if isinstance(entry, dict) else None)
    if entry.get("reasoning") is not True:
        entry["reasoning"] = True
        fixed.append("reasoning")
    have = _levels_of(entry)
    want = _want_levels(provider)
    if not set(want) <= set(have):
        compat = entry.get("compat")
        if not isinstance(compat, dict):
            compat = entry["compat"] = {}
        merged = list(have)
        for lv in want:
            if lv not in merged:
                merged.append(lv)
        compat["supportedReasoningEfforts"] = merged
        if compat.get("supportsReasoningEffort") is not True:
            compat["supportsReasoningEffort"] = True
        fixed.append("levels")
    if not entry.get("contextWindow"):
        win = None
        if isinstance(meta_entry, dict):
            win = meta_entry.get("contextWindow")
        if not win:
            win = _sibling_window(providers, provider, entry.get("id"))
        if win:
            entry["contextWindow"] = win
            fixed.append("contextWindow")
    return fixed


def _entries_of(cfg):
    """{agent_id: entry} from agents.entries (map or list) + agents.list."""
    agents = cfg.get("agents") if isinstance(cfg, dict) else None
    agents = agents if isinstance(agents, dict) else {}
    out = {}
    ent = agents.get("entries")
    if isinstance(ent, dict):
        for k, v in ent.items():
            out[str(k)] = v if isinstance(v, dict) else {}
    elif isinstance(ent, list):
        for v in ent:
            if isinstance(v, dict) and v.get("id"):
                out[str(v["id"])] = v
    lst = agents.get("list")
    if isinstance(lst, list):
        for v in lst:
            if isinstance(v, dict) and v.get("id"):
                out.setdefault(str(v["id"]), v)
    return out


def catalog_path_for(root, cfg, agent_id):
    """Runtime catalog for one agent: <agentDir>/models.json when the
    entry sets agentDir (agent/ subdir fallback; relative resolves under
    root), else agents/<id>/models.json, then agents/<id>/agent/models.json.
    None when no catalog file exists."""
    root = Path(root)
    entry = _entries_of(cfg).get(str(agent_id)) or {}
    ad = entry.get("agentDir") if isinstance(entry, dict) else None
    if ad:
        base = Path(os.path.expanduser(str(ad)))
        if not base.is_absolute():
            base = root / base
        for cand in (base / "models.json", base / "agent" / "models.json"):
            if cand.is_file():
                return cand
        return None
    for cand in (root / "agents" / str(agent_id) / "models.json",
                 root / "agents" / str(agent_id) / "agent" / "models.json"):
        if cand.is_file():
            return cand
    return None


def _catalog_agents(root, cfg):
    """[(agent_id, None|Path)] for every directory under agents/ plus every
    configured entry, so an agentDir catalog is never missed because its
    folder name differs from the agent id (or lives outside agents/)."""
    root = Path(root)
    ids = dict.fromkeys(_entries_of(cfg))
    adir = root / "agents"
    if adir.is_dir():
        for p in sorted(adir.iterdir()):
            if p.is_dir():
                ids.setdefault(p.name, None)
    return [(aid, catalog_path_for(root, cfg, aid)) for aid in sorted(ids)]


def _provider_block(cfg_or_doc):
    if isinstance(cfg_or_doc, dict):
        models = cfg_or_doc.get("models") if isinstance(cfg_or_doc.get("models"), dict) else None
        if models and isinstance(models.get("providers"), dict):
            return models["providers"]
        if isinstance(cfg_or_doc.get("providers"), dict):
            return cfg_or_doc["providers"]
    return {}


def _chain_providers(cfg, agent_id):
    """Providers named by this agent's configured chain (own model entry
    wins, else agents.defaults). Returns ordered provider names."""
    agents = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    refs = []

    def take(model):
        if isinstance(model, str):
            refs.append(model)
        elif isinstance(model, dict):
            if model.get("primary"):
                refs.append(str(model["primary"]))
            for f in model.get("fallbacks") or []:
                refs.append(str(f))

    entries = {}
    if isinstance(agents.get("entries"), dict):
        entries = agents["entries"]
    entry = entries.get(agent_id) if isinstance(entries, dict) else None
    if isinstance(entry, dict) and entry.get("model") is not None:
        take(entry["model"])
    else:
        defaults = agents.get("defaults") if isinstance(agents.get("defaults"), dict) else {}
        take(defaults.get("model") if isinstance(defaults, dict) else None)
    out = []
    for r in refs:
        p = r.split("/", 1)[0] if "/" in r else ""
        if p and p not in out:
            out.append(p)
    return out


def ensure_doc(providers, metadata, skip=SKIP_PROVIDERS):
    """Run merge_entry over providers.<p>.models[]. Returns (fixes, gaps).
    fixes: ["provider/id: fields...", ...]; gaps: unresolved model ids.
    Missing fields are computed BEFORE the merge mutates the entry, so a
    --check over raw files names every stripped field (levels included);
    a field restored by the merge with a sourced window is not a gap."""
    fixes, gaps = [], []
    for pn, pv in (providers or {}).items():
        if pn in skip or not isinstance(pv, dict):
            continue
        for m in pv.get("models") or []:
            if not isinstance(m, dict) or not m.get("id"):
                continue
            fixed = merge_entry(m, providers, metadata, pn)
            if fixed:
                fixes.append("%s/%s: +%s" % (pn, m["id"], ",".join(fixed)))
            miss = missing_of(m, pn)
            if miss:
                gaps.append("%s/%s missing %s" % (pn, m["id"], ",".join(miss)))
            # else: restored in this pass (or already complete); raw-file
            # --check gaps come from raw_gaps_of(), not from here.
    return fixes, gaps


def raw_gaps_of(providers, metadata, skip=SKIP_PROVIDERS):
    """Gaps on the entries as-is, without merging: what --check reports."""
    gaps = []
    for pn, pv in (providers or {}).items():
        if pn in skip or not isinstance(pv, dict):
            continue
        for m in pv.get("models") or []:
            if not isinstance(m, dict) or not m.get("id"):
                continue
            miss = missing_of(m, pn)
            if miss:
                gaps.append("%s/%s missing %s" % (pn, m["id"], ",".join(miss)))
    return gaps


def _load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _dump(doc):
    return (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _capture_stat(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode))

def _restore_stat(path, cap):
    if not cap:
        return
    uid, gid, mode = cap
    try:
        os.chown(path, uid, gid)
    except OSError:
        pass
    try:
        os.chmod(path, mode)
    except OSError:
        pass

def _write_if_changed(path, doc):
    data = _dump(doc)
    try:
        if Path(path).read_bytes() == data:
            return False
    except OSError:
        pass
    _cap = _capture_stat(path)
    Path(path).write_bytes(data)
    _restore_stat(path, _cap)
    return True


def run(root, metadata_path=None, check=False, dry_run=False):
    root = Path(os.path.expanduser(str(root)))
    config = root / "openclaw.json"
    if not config.is_file():
        print("ensure-reasoning: no openclaw.json under %s" % root, file=sys.stderr)
        return 2, [], []
    try:
        cfg = _load(config)
    except (OSError, ValueError) as e:
        print("ensure-reasoning: openclaw.json unread (%s)" % type(e).__name__, file=sys.stderr)
        return 2, [], []
    metadata = {}
    if metadata_path:
        try:
            metadata = _metadata_index(_load(os.path.expanduser(str(metadata_path))))
        except (OSError, ValueError) as e:
            print("ensure-reasoning: metadata unread (%s)" % type(e).__name__, file=sys.stderr)
            return 2, [], []
    providers = _provider_block(cfg)
    # Metadata index falls back to the box config itself so sibling
    # windows resolve even without an external catalog file.
    # External metadata wins over a same-id config row for the window
    # source; config rows without a window must not clobber catalog rows.
    merged_meta = _metadata_index({"providers": providers})
    for pn, rows in metadata.items():
        merged_meta.setdefault(pn, {}).update(rows)
    all_fixes, all_gaps = [], []
    # -- Step 1 (MERGE, openclaw.json only): entries preserved verbatim,
    # missing reasoning/levels/window added in place. Written here, before
    # regen reads the config, so regenerated catalogs inherit the restored
    # fields (and a window sourced from --metadata lands everywhere).
    work = copy.deepcopy(cfg)
    fixes, gaps = ensure_doc(_provider_block(work), merged_meta)
    all_fixes += ["openclaw.json %s" % f for f in fixes]
    all_gaps += ["openclaw.json %s" % g for g in gaps]
    if check:
        # --check never writes; gaps from the merged copy above would hide
        # missing fields. Recompute openclaw gaps on the raw file, and
        # catalog gaps raw in step 2 --check below.
        raw_cfg_gaps = raw_gaps_of(providers, merged_meta)
        raw_gaps = ["openclaw.json %s" % g for g in raw_cfg_gaps]
    if not check and not dry_run and _dump(work) != _dump(cfg):
        _write_if_changed(config, work)
        cfg = work
        providers = _provider_block(cfg)
    # -- Step 2 (REGEN, per-agent catalogs): exact global provider/id set.
    # Sibling ensure-reasoning-levels.py when deployed beside this file;
    # in-process merge + chain-completeness fallback otherwise (older
    # bundles) -- still agentDir-resolved, never merge-only on the
    # shipping path. --check delegates with --check (no writes).
    regen = Path(__file__).resolve().parent / "ensure-reasoning-levels.py"
    catalog_agents = _catalog_agents(root, cfg)
    if regen.is_file():
        import subprocess as _sp
        if dry_run:
            _args = [sys.executable, "-I", str(regen), "--config", str(config),
                     "--agents-root", str(root / "agents"), "--check"]
        else:
            _args = [sys.executable, "-I", str(regen), "--config", str(config),
                     "--agents-root", str(root / "agents")]
            if check:
                _args.append("--check")
        _r = _sp.run(_args, capture_output=True, text=True)
        _stale_paths = []
        for _ln in (_r.stdout + _r.stderr).splitlines():
            if _ln.startswith("STALE  ") or _ln.startswith("fixed  "):
                stuck = _ln.split(None, 1)[1] if len(_ln.split(None, 1)) > 1 else _ln
                _stale_paths.append(stuck)
                all_fixes.append("catalog regenerated: %s" % stuck)
        if _r.returncode == 2:
            return 2, all_fixes, all_gaps
        if check and _r.returncode != 0:
            # Raw catalog gaps through the same agentDir resolution. A
            # stale catalog is itself a gap even when its surviving
            # entries are field-complete (exact-set regen differs).
            cfg_providers = _provider_block(cfg)
            for aid, cat in catalog_agents:
                if cat is None:
                    continue
                where = "%s (%s)" % (aid, cat)
                try:
                    d = _load(cat)
                except (OSError, ValueError):
                    raw_gaps.append("%s unread" % where)
                    continue
                gg = raw_gaps_of(_provider_block(d), merged_meta)
                raw_gaps += ["%s %s" % (where, g) for g in gg]
                present = set(_provider_block(d).keys())
                for pn in _chain_providers(cfg, aid):
                    if pn not in SKIP_PROVIDERS and pn not in present and isinstance((cfg_providers.get(pn) or {}), dict):
                        raw_gaps.append("%s catalog missing provider %s" % (where, pn))
            for _spth in _stale_paths:
                raw_gaps.append("catalog stale (exact-set regeneration differs): %s" % _spth)
            all_gaps = raw_gaps
        elif check:
            all_gaps = raw_gaps
    else:
        # Fallback: merge + chain-provider completeness per catalog.
        cfg_providers = _provider_block(work if (check or dry_run) else cfg)
        for aid, cat in catalog_agents:
            if cat is None:
                continue
            where = "%s" % cat
            try:
                doc = _load(cat)
            except (OSError, ValueError):
                all_gaps.append("%s unread" % where)
                continue
            if not isinstance(doc, dict):
                continue
            workdoc = copy.deepcopy(doc)
            wprovs = _provider_block(workdoc)
            # Ensure the {"providers": ...} wrapper exists for writes.
            wrapped = "providers" in workdoc and isinstance(workdoc.get("providers"), dict)
            if not wrapped:
                workdoc = {"providers": wprovs}
            f2, g2 = ensure_doc(wprovs, merged_meta)
            all_fixes += ["%s %s" % (where, f) for f in f2]
            if check:
                raw_gaps += ["%s %s" % (where, g) for g in raw_gaps_of(_provider_block(doc), merged_meta)]
                present = set(wprovs.keys())
                for pn in _chain_providers(cfg, aid):
                    if pn not in SKIP_PROVIDERS and pn not in present and isinstance((providers.get(pn) or {}), dict):
                        raw_gaps.append("%s catalog missing provider %s" % (where, pn))
            else:
                all_gaps += ["%s %s" % (where, g) for g in g2]
            for pn in _chain_providers(work, aid):
                if pn in SKIP_PROVIDERS or pn in wprovs:
                    continue
                src = cfg_providers.get(pn)
                if not isinstance(src, dict):
                    continue
                block = copy.deepcopy(src)
                if isinstance(block.get("models"), list):
                    kept = []
                    for m in block["models"]:
                        if not isinstance(m, dict):
                            continue
                        merge_entry(m, cfg_providers, merged_meta, pn)
                        kept.append(m)
                    block["models"] = kept
                wprovs[pn] = block
                all_fixes.append("%s catalog provider %s added" % (where, pn))
            if check or dry_run:
                continue
            if _dump(workdoc) != _dump(doc):
                _write_if_changed(cat, workdoc)
        if check:
            all_gaps = raw_gaps
    # dry-run reports step-1 fixes only; step 2 --check above names the
    # stale catalogs as would-regenerate (no writes, gaps not enforced).
    if dry_run:
        return 0, all_fixes, []
    return (1 if all_gaps else 0), all_fixes, all_gaps


def main(argv=None):
    p = argparse.ArgumentParser(description="Reasoning-level guard: restore reasoning, five levels, real context window")
    p.add_argument("--root", default=None, help="box root holding openclaw.json (default: ~/.openclaw or /data/.openclaw)")
    p.add_argument("--metadata", default=None, help="provider metadata catalog JSON (config shape)")
    p.add_argument("--check", action="store_true", help="report gaps only, never write")
    p.add_argument("--dry-run", action="store_true", help="report fixes that would be made, never write")
    p.add_argument("--json", action="store_true")
    p.add_argument("config", nargs="?", help="openclaw.json path (root is its parent)")
    a = p.parse_args(argv)
    root = a.root
    if a.config:
        root = str(Path(os.path.expanduser(a.config)).resolve().parent)
    if not root:
        root = "/data/.openclaw" if Path("/data/.openclaw/openclaw.json").is_file() else os.path.expanduser("~/.openclaw")
    rc, fixes, gaps = run(root, a.metadata, check=a.check, dry_run=a.dry_run)
    if a.json:
        print(json.dumps({"tool": "ensure-reasoning", "rc": rc, "fixes": fixes, "gaps": gaps}, indent=2, sort_keys=True))
    else:
        for f in fixes:
            print("FIX %s" % f)
        for g in gaps:
            print("GAP %s" % g)
        if rc == 0:
            print("ENSURE-REASONING: OK (%d fixes)" % len(fixes))
        elif rc == 1 and not a.check and not a.dry_run:
            print("ENSURE-REASONING: GAPS REMAIN (%d) -- see GAP lines" % len(gaps))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())

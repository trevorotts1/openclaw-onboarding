#!/usr/bin/env python3
"""ensure_persona_contexts.py -- write and verify MC_PERSONA_COMPANY_CONTEXTS_JSON.

Command Center (v7.4.0+) needs this key in its persisted service env
(<app>/.env.local). Without it every new task has no persona and sticks on the
triad gate ("Missing: persona"). Only a fresh interview launch ever wrote it, so
boxes provisioned earlier never had it. Every update/roll runs this.

  ensure_persona_contexts.py [--app DIR] [--oc-root DIR] [--check]

Rules: keyed by each company_id in use (workspaces table, else MC_COMPANY_ID);
validity is the Command Center's own rule (personaCompanyContext): a company
config with no id fields, or whose id fields ALL equal the key, is valid; one
whose id fields name a different company is not. A config therefore serves ONE
company id: this script never adds an id to a config, and a second id that maps
to the same company folder is reported, never "fixed" by adding it. The config's
slug is the context slug; an existing VALID entry is never overwritten; nothing
is guessed (no discovery by newest folder); the file is rewritten atomically
(0600) and re-read to verify. Never prints env values.

Exit: 0 present-valid or written, 3 missing/undetermined (the roll check fails
loudly), 4 no Command Center .env.local on this box (not applicable).

N6: the personas step also puts the canonical company-config.json where the
persona picker (persona-selector-v2.py load_company_config(), reading
detect_platform.get_openclaw_paths()["company_config"]) reads it. When that
file is absent and exactly one distinct valid config exists in the known
company-config locations on this box, a copy is placed there atomically and
said so. Two or more different valid configs: refused, naming them (never
guess). An existing canonical file is never overwritten.
"""
import argparse, json, os, sqlite3, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from service_env import read_env, encode_assignment  # noqa: E402

KEY = "MC_PERSONA_COMPANY_CONTEXTS_JSON"
CONFIG_NAME = "company-config.json"
CONFIG_MAX_BYTES = 1 << 20


def _cfg_ids(cfg):
    return [cfg[k] for k in ("company_id", "companyId", "id") if isinstance(cfg.get(k), str) and cfg[k].strip()]


def _cfg_ok(cfg, cid):
    """The Command Center's rule: every id the config carries must equal cid (an id-less config is bound by the context map)."""
    return all(i == cid for i in _cfg_ids(cfg))


def _cfg_slug(cfg, root):
    for k in ("companySlug", "company_slug", "slug"):
        if isinstance(cfg.get(k), str) and cfg[k].strip():
            return cfg[k].strip()
    return root.name


def _valid(ctx, cid):
    try:
        root, conf = Path(ctx["companyRoot"]), Path(ctx["companyConfig"])
        if not (root.is_absolute() and conf.is_absolute() and Path(ctx["personaCatalog"]).is_absolute()):
            return False
        if not (root.is_dir() and conf.is_file() and Path(ctx["personaCatalog"]).is_file()):
            return False
        cfg = json.loads(conf.read_text())
        return bool(ctx.get("companySlug")) and _cfg_ok(cfg, cid)
    except (KeyError, OSError, ValueError, TypeError, AttributeError):
        return False


def _company_ids(app, env):
    db = Path(env.get("DATABASE_PATH") or "mission-control.db")
    db = db if db.is_absolute() else app / db
    ids = []
    if db.is_file():
        try:
            con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
            cols = [r[1] for r in con.execute("PRAGMA table_info(workspaces)")]
            if "company_id" in cols:
                where = " WHERE archived_at IS NULL" if "archived_at" in cols else ""
                ids = [r[0] for r in con.execute("SELECT DISTINCT company_id FROM workspaces" + where) if r[0]]
            con.close()
        except sqlite3.Error:
            pass
    if not ids and env.get("MC_COMPANY_ID"):
        ids = [env["MC_COMPANY_ID"]]
    return sorted(set(ids))


def _same_as_platform_root(oc_root):
    """True when oc_root IS the platform root detect_platform resolves.

    The picker's path is trusted only when it belongs to the root this run was
    handed: a synthetic or sandbox oc_root must resolve nothing of a live box.
    """
    try:
        oc = Path(oc_root).resolve()
    except OSError:
        return False
    for cand in (Path("/data/.openclaw"), Path.home() / ".openclaw", Path.home() / "clawd"):
        try:
            if cand.exists() and cand.resolve() == oc:
                return True
        except OSError:
            pass
    return False


def _picker_company_config(oc_root):
    """(canonical company-config.json path, picker paths) or None.

    persona-selector-v2.py load_company_config() reads
    detect_platform.get_openclaw_paths()["company_config"] -- the single path
    authority. None when that fails or names a different box root.
    """
    if not _same_as_platform_root(oc_root):
        return None
    try:
        from detect_platform import get_openclaw_paths
        paths = get_openclaw_paths()
        if Path(paths["root"]).resolve() != Path(oc_root).resolve():
            return None
        return Path(paths["company_config"]), paths
    except (Exception, SystemExit):
        return None


def _config_candidates(oc_root, env, paths):
    """Known ZHC company-config.json copy locations on this box.

    Never the Command Center's own config/company-config.json: that file is a
    different schema (its template companyName is "Your Company").
    """
    ws_list = [Path(oc_root) / "workspace"]
    if env.get("OPENCLAW_WORKSPACE_PATH"):
        p = Path(env["OPENCLAW_WORKSPACE_PATH"])
        if p != ws_list[0]:
            ws_list.append(p)
    out = []
    for ws in ws_list:
        out.extend([ws / CONFIG_NAME, ws / "data" / CONFIG_NAME])
    roots = []
    for raw in ((paths.get("master_files") if paths else None),
                os.environ.get("MASTER_FILES_DIR") or None):
        if raw:
            roots.append(Path(raw) / "zero-human-company")
    parent = Path(oc_root).resolve().parent
    roots.extend([
        parent / "openclaw-master-files" / "zero-human-company",
        parent / "Downloads" / "openclaw-master-files" / "zero-human-company",
        Path(oc_root) / "openclaw-master-files" / "zero-human-company",
        parent / "clawd" / "zero-human-company",
    ] + [ws / "zero-human-company" for ws in ws_list])
    for root in roots:
        try:
            if root.is_dir():
                for child in sorted(root.iterdir()):
                    if child.is_dir() and not child.is_symlink():
                        out.append(child / CONFIG_NAME)
        except OSError:
            continue
    if paths and paths.get("company_dir"):
        out.append(Path(paths["company_dir"]) / CONFIG_NAME)
    seen, cands = set(), []
    for p in out:
        key = os.path.normpath(str(p))
        if key not in seen:
            seen.add(key)
            cands.append(p)
    return cands


def _read_valid_config(path):
    """The parsed config object, or None when path is not a readable JSON object."""
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > CONFIG_MAX_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data else None


def place_company_config(oc_root, env):
    """N6: make the persona picker's canonical company-config.json exist.

    (ok, note). Read-only when the canonical file exists (never overwritten).
    When absent: exactly ONE distinct valid config in the known locations of
    this box -> copy it to the canonical path atomically and say so; two or
    more different valid configs -> (False, refusal naming them), never guess;
    none -> (True, ""). Only ever runs on the live platform root.
    """
    resolved = _picker_company_config(oc_root)
    if not resolved:
        return True, ""
    canonical, paths = resolved
    try:
        if canonical.exists() or canonical.is_symlink():
            return True, ""
    except OSError:
        return True, ""
    found = {}
    for cand in _config_candidates(oc_root, env, paths):
        if os.path.normpath(str(cand)) == os.path.normpath(str(canonical)):
            continue
        data = _read_valid_config(cand)
        if data is None:
            continue
        found.setdefault(json.dumps(data, sort_keys=True), cand)
    if not found:
        return True, ""
    if len(found) > 1:
        names = sorted(str(cand) for cand in found.values())
        return False, ("company config absent at %s; refusing: %d different valid configs exist on this box: %s"
                       % (canonical, len(names), ", ".join(names)))
    src = next(iter(found.values()))
    tmp = None
    try:
        canonical.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(canonical.parent), prefix=".company-config-")
        with os.fdopen(fd, "wb") as h:
            h.write(src.read_bytes())
            h.flush()
            os.fsync(h.fileno())
        os.chmod(tmp, 0o644)
        if canonical.exists() or canonical.is_symlink():
            os.unlink(tmp)
            return True, ""  # appeared while copying: never overwrite
        os.replace(tmp, canonical)
    except OSError as exc:
        if tmp and os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return False, ("company config absent at %s and placing the copy from %s failed: %s"
                       % (canonical, src, exc))
    return True, "placed canonical company-config copy at %s from %s" % (canonical, src)


def run(app, oc_root, check_only=False):
    envf = app / ".env.local"
    if not envf.is_file():
        return 4, "no .env.local at %s (no Command Center service env)" % app
    env = read_env(envf)
    try:
        contexts = json.loads(env.get(KEY) or "{}")
        if not isinstance(contexts, dict):
            contexts = {}
    except ValueError:
        contexts = {}
    ids = _company_ids(app, env)
    if not ids:
        return 3, "cannot tell which company_id is in use (no workspaces rows, no MC_COMPANY_ID)"
    placed = ""
    if not check_only:
        ok, note = place_company_config(oc_root, env)
        if not ok:
            return 3, note
        placed = note
    todo = [i for i in ids if not _valid(contexts.get(i) or {}, i)]
    if not todo:
        return 0, "present-valid for %d company id(s)%s" % (len(ids), ("; " + placed) if placed else "")
    if check_only:
        return 3, "MISSING/invalid for company id(s): %s" % ", ".join(todo)

    ws = Path(env.get("OPENCLAW_WORKSPACE_PATH") or oc_root / "workspace")
    root = env.get("ZERO_HUMAN_COMPANY_DIR")
    if root:
        root = Path(root)
    else:
        # H10: a box whose company root IS the workspace (company-config.json
        # at the workspace root, no zero-human-company/<slug> folder) read as
        # "0 candidates" forever. Accept exactly that one unambiguous shape;
        # anything else still refuses (never guess a folder).
        found = [p for p in (ws / "zero-human-company").glob("*") if p.is_dir()] if (ws / "zero-human-company").is_dir() else []
        if len(found) == 1:
            root = found[0]
        elif not found and (ws / "company-config.json").is_file():
            root = ws
        else:
            return 3, "company root undetermined (set ZERO_HUMAN_COMPANY_DIR): %d candidates" % len(found)
    root = root.resolve()
    conf = root / "company-config.json"
    catalog = oc_root / "workspace/data/coaching-personas/persona-categories.json"
    if not conf.is_file():
        return 3, "company config not found: %s" % conf
    if not catalog.is_file():
        return 3, "persona catalog not found: %s" % catalog
    try:
        cfg = json.loads(conf.read_text())
    except ValueError:
        return 3, "company config is not valid JSON: %s" % conf
    slug = _cfg_slug(cfg, root)
    wrote = [i for i in todo if _cfg_ok(cfg, i)]
    bad = [i for i in todo if i not in wrote]
    refused = ("company config %s names a different company than id(s) %s -- nothing written for them "
               "(never add a second id to a config; give each company its own company folder and config)" % (conf, ", ".join(bad)))
    if not wrote:
        return 3, refused
    for cid in wrote:
        contexts[cid] = {"companyRoot": str(root), "companyConfig": str(conf),
                         "companySlug": slug, "personaCatalog": str(catalog.resolve())}
    lines = [l for l in envf.read_text().split("\n") if l.split("=", 1)[0].strip() != KEY]
    while lines and not lines[-1].strip():
        lines.pop()
    lines.append(encode_assignment(KEY, json.dumps(contexts, separators=(",", ":"))))
    fd, tmp = tempfile.mkstemp(dir=str(app), prefix=".persona-ctx-")
    with os.fdopen(fd, "w", encoding="utf-8") as h:
        h.write("\n".join(lines) + "\n"); h.flush(); os.fsync(h.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, envf)
    after = json.loads(read_env(envf)[KEY])
    if not all(_valid(after.get(i) or {}, i) for i in wrote):
        return 3, "wrote but verification FAILED"
    done = "written for %d company id(s); verified (restart Command Center to load it)" % len(wrote)
    if placed:
        done += "; " + placed
    return (3, done + "; " + refused) if bad else (0, done)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--app")
    ap.add_argument("--oc-root")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    oc = Path(a.oc_root or os.environ.get("OPENCLAW_ROOT") or Path.home() / ".openclaw")
    app = Path(a.app or os.environ.get("CC_APP_DIR") or Path.home() / "projects/command-center")
    try:
        rc, msg = run(app, oc, a.check)
    except Exception as e:  # never raise into an update
        rc, msg = 3, "error: %s" % type(e).__name__
    print("persona-contexts: " + msg)
    return rc


if __name__ == "__main__":
    sys.exit(main())

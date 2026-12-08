#!/usr/bin/env python3
"""departments_tree.py -- the ONE rule for "which departments tree does this box use".

The library health gate (library-gate-check.sh) and the placeholder repair
(23-ai-workforce-blueprint/scripts/repair/repair-placeholder-sops.py, which the updater front
door runs with NO arguments) both import this file. Before it existed the gate read
<workspace>/departments while the repair defaulted to detect_platform's company_dir/departments,
so on the operator Mac Mini and on Monique Tucker's box the repair fixed one tree and the gate
checked another. A checker that does not measure the tree the repairer maintains cannot audit
the repair.

Rule (unchanged from what the gate always did):
  1. workspace  = the given workspace, else <root>/workspace, where <root> is $OPENCLAW_ROOT,
                  else /data/.openclaw when that folder exists, else ~/.openclaw.
  2. state file = $WORKFORCE_BUILD_STATE_FILE, else <workspace>/.workforce-build-state.json.
  3. tree       = <companyRoot>/departments when the state file names an absolute companyRoot
                  that has a departments folder, else <workspace>/departments.

Standard library only; importing it has no side effects; resolving writes nothing.
"""
import json
import os
from pathlib import Path

__all__ = ["openclaw_root", "resolve"]


def openclaw_root(env=None, home=None):
    env = os.environ if env is None else env
    forced = (env.get("OPENCLAW_ROOT") or "").strip()
    if forced:
        return Path(forced)
    if Path("/data/.openclaw").is_dir():
        return Path("/data/.openclaw")
    return (Path(home) if home else Path.home()) / ".openclaw"


def resolve(workspace=None, departments_dir=None, env=None, home=None):
    """dict(root, workspace, state_file, company_root, departments_dir, source).

    `departments_dir` (an explicit operator choice) wins; `source` says which rule decided:
    'explicit', 'companyRoot' or 'workspace'. The returned departments_dir may not exist."""
    env = os.environ if env is None else env
    root = openclaw_root(env, home)
    ws = Path(workspace) if workspace else root / "workspace"
    state_file = (env.get("WORKFORCE_BUILD_STATE_FILE") or "").strip() or str(ws / ".workforce-build-state.json")
    company_root = None
    try:
        company_root = json.loads(Path(state_file).read_text(encoding="utf-8")).get("companyRoot")
    except (OSError, ValueError, AttributeError):
        pass
    if departments_dir:
        dd, source = Path(departments_dir), "explicit"
    elif isinstance(company_root, str) and os.path.isabs(company_root) and (Path(company_root) / "departments").is_dir():
        dd, source = Path(company_root) / "departments", "companyRoot"
    else:
        dd, source = ws / "departments", "workspace"
    return {"root": root, "workspace": ws, "state_file": Path(state_file),
            "company_root": company_root, "departments_dir": dd, "source": source}


if __name__ == "__main__":
    print(resolve()["departments_dir"])

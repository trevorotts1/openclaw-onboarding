#!/usr/bin/env python3
"""check-cc-token-parity.py — ORDER F13: ONE token between the agents and the Command Center.

WHY THIS EXISTS
---------------
Decision 10 (Dec 6) and the Dec 8 audit (P5#27) found the operator box carrying
TWO different MC_API_TOKEN values: the agent-side stores agreed on one, and the
live Command Center's own env carried another. Result today, measured on the
operator Mac: the agent-side value returns 200 from the live Command Center and
the Command Center's own .env.local value returns 401. Departments do not
converge; every agent write-back is rejected by the app that was supposed to
accept it.

WHAT THIS CHECKS
----------------
Every store that can carry MC_API_TOKEN on a box is read, hashed, and compared
by HASH ONLY. The value never enters this process's argv, output or exit text.
It answers one question: do all SET stores agree on one value?

  exit 0  every SET store carries the same value (or <2 stores are SET — nothing
          to disagree with; stated, never assumed a pass)
  exit 1  two or more distinct values found -> the exact store LABELS that
          disagree are printed (labels only, never a hash prefix of a secret)
  exit 2  the check could not run (no stores found at all)

SOURCES (agent side, in the order the agents themselves resolve them)
  ~/.openclaw/secrets/.env            (Mac)
  ~/.openclaw/secrets/secrets.env
  ~/.openclaw/.env
  ~/clawd/secrets/.env
  ~/.openclaw/service-env/*.env       (gateway service env)
  ~/projects/command-center/.env.local  (Command Center side)
  ~/projects/mission-control/.env.local (Command Center side)
  live process env MC_API_TOKEN       (the env the app was actually started with)

READ-ONLY. Never writes a store, never repairs a value. The Command Center's
.env.local is the source: run-full-install.sh realigns the agent-side copies to
it. Never change .env.local to match the agents. This tool only proves a split
exists and names the stores.

USAGE
  python3 scripts/check-cc-token-parity.py            # this box
  python3 scripts/check-cc-token-parity.py --json     # machine shape
  ... --oc-root <dir> --cc-env <file>                 # non-default locations
  python3 scripts/check-cc-token-parity.py --self-test # prove both directions
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

ENV_KEY = "MC_API_TOKEN"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _read_env_line(path: Path) -> str | None:
    """The last MC_API_TOKEN= line's value in an env file, or None."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    value = None
    for line in lines:
        s = line.strip()
        if s.startswith("export "):
            s = s[7:].lstrip()
        if s.startswith(ENV_KEY + "="):
            v = s.split("=", 1)[1].split(" #")[0].strip().strip("'\"")
            if v:
                value = v
    return value


def stores_for(home: Path, live_env: dict[str, str] | None = None,
               oc_root: Path | None = None, cc_env: Path | None = None) -> dict[str, str]:
    """Labelled stores that carry MC_API_TOKEN on this box -> raw value.

    Values are held only in memory to hash them; nothing here writes or prints.
    """
    home = Path(home)
    oc_root = Path(oc_root) if oc_root else home / ".openclaw"
    candidates: list[tuple[str, Path]] = [
        ("agent:secrets/.env", oc_root / "secrets" / ".env"),
        ("agent:secrets/secrets.env", oc_root / "secrets" / "secrets.env"),
        ("agent:.openclaw/.env", oc_root / ".env"),
        ("agent:clawd/secrets/.env", home / "clawd" / "secrets" / ".env"),
        ("cc:mission-control/.env.local", home / "projects" / "mission-control" / ".env.local"),
        ("cc:command-center/.env.local", home / "projects" / "command-center" / ".env.local"),
    ]
    if cc_env and Path(cc_env).resolve() not in {p.resolve() for _, p in candidates}:
        candidates.append(("cc:dashboard/.env.local", Path(cc_env)))
    svc = oc_root / "service-env"
    if svc.is_dir():
        for p in sorted(svc.glob("*.env")):
            candidates.append((f"agent:service-env/{p.name}", p))

    out: dict[str, str] = {}
    for label, path in candidates:
        v = _read_env_line(path)
        if v:
            out[label] = v
    env = live_env if live_env is not None else dict(os.environ)
    live = env.get(ENV_KEY, "")
    if live:
        out["live-process-env"] = live
    return out


def distil(values: dict[str, str]) -> dict:
    """Hash each store's value; group stores by hash. Never returns a value."""
    by_hash: dict[str, list[str]] = {}
    for label, value in values.items():
        by_hash.setdefault(_hash(value), []).append(label)
    groups = sorted(
        ({"stores": sorted(labels)} for labels in by_hash.values()),
        key=lambda g: g["stores"][0],
    )
    return {
        "set_stores": sorted(values.keys()),
        "distinct_values": len(by_hash),
        "groups": groups,
    }


def verdict(info: dict) -> tuple[int, str]:
    n = info["distinct_values"]
    if not info["set_stores"]:
        return 2, "MC_API_TOKEN is set in NO store this check reads"
    if n == 1:
        return 0, (f"OK: {len(info['set_stores'])} store(s) SET, "
                   f"one MC_API_TOKEN value everywhere")
    lines = [f"SPLIT: {n} distinct MC_API_TOKEN values across {len(info['set_stores'])} SET stores:"]
    for i, g in enumerate(info["groups"], 1):
        lines.append(f"  value {i}: {', '.join(g['stores'])}")
    lines.append("The Command Center's .env.local (the cc:* store) is the source: realign the "
                 "agent-side stores to it (run-full-install.sh does). Never change .env.local "
                 "to match the agents. This check proves the split, never fixes it.")
    return 1, "\n".join(lines)


def main(argv: list[str]) -> int:
    as_json = "--json" in argv
    option = lambda name: argv[argv.index(name) + 1] if name in argv else None
    info = distil(stores_for(Path.home(), oc_root=option("--oc-root"), cc_env=option("--cc-env")))
    code, message = verdict(info)
    if as_json:
        print(json.dumps({"exit": code, **info, "message": message}, indent=2))
    else:
        print(message)
    return code


def self_test() -> int:
    """Two directions on a hermetic HOME: agreeing stores pass, a split fails."""
    import tempfile

    failures: list[str] = []

    def write(p: Path, value: str) -> None:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"{ENV_KEY}={value}\n", encoding="utf-8")

    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        write(home / ".openclaw" / "secrets" / ".env", "same-value-abc")
        write(home / "clawd" / "secrets" / ".env", "same-value-abc")
        write(home / "projects" / "mission-control" / ".env.local", "same-value-abc")
        code, _ = verdict(distil(stores_for(home, live_env={})))
        if code != 0:
            failures.append(f"DIRECTION 1 (all stores agree) exit {code}, want 0")
        else:
            print("  ok direction 1 — three agreeing stores pass (exit 0)")

        write(home / "projects" / "mission-control" / ".env.local", "different-value-xyz")
        info = distil(stores_for(home, live_env={}))
        code, msg = verdict(info)
        if code != 1 or info["distinct_values"] != 2:
            failures.append(f"DIRECTION 2 (split) exit {code} distinct={info['distinct_values']}, want 1/2")
        elif "same-value-abc" in msg or "different-value-xyz" in msg:
            failures.append("DIRECTION 2 leaked a credential VALUE into output")
        else:
            print(f"  ok direction 2 — split fails (exit 1) and prints labels only: {msg.splitlines()[0]}")

    if failures:
        print("\nSELF-TEST FAILED")
        for f in failures:
            print(f"  x {f}")
        return 1
    print("\nSELF-TEST PASSED (2 directions)")
    return 0


if __name__ == "__main__":
    sys.exit(self_test() if "--self-test" in sys.argv[1:] else main(sys.argv[1:]))

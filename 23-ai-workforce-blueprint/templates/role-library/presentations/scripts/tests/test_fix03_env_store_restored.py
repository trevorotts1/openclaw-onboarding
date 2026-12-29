"""Fix 3 (PRES-035 regression) — the poller loads the env store.

The regression: `load_env_store()` was defined in presentation-intake-poll.sh
but called nowhere, so PRESENTATION_NOTIFY_CMD stayed empty in the poller's
process env and every --resume was refused with AF-NOTIFY-UNCONFIGURED (plus
OPENROUTER_API_KEY missing for everything the tick spawned).

The fix: the poller calls `load_env_store || true` after log() is defined and
before RUNS_ROOT=.

This test is hermetic: HOME is redirected into tmp_path and OPENCLAW_SECRETS
points at a scratch store inside that HOME's .openclaw root, so no leg can read this box's real secrets. The
process env carries PRESENTATION_NOTIFY_CMD="" (the empty plist value); the
scratch store carries the sentinel. It proves, with the REAL code:
  poller:   the shipped script calls the loader at top level between log()
            and RUNS_ROOT=; the verbatim-extracted loader writes [env-store]
            lines to the log and resolves the sentinel over the empty value,
            with no AF-NOTIFY-UNCONFIGURED anywhere.
No engine is spawned, no network is touched, no value is ever printed.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent
POLL_SCRIPT = _SCRIPTS_DIR / "presentation-intake-poll.sh"

#: Fake transport command no real store would carry. Only presence/length
#: are ever asserted; the value itself is never printed.
NOTIFY_VALUE = "/scratch/presentations/bin/notify --json"

_LOADER_RE = re.compile(r"^load_env_store\(\) \{\n(?P<body>.*?)^\}\n", re.S | re.M)


def _extract_loader(src: str) -> str:
    m = _LOADER_RE.search(src)
    assert m, "load_env_store() not found in presentation-intake-poll.sh"
    return "load_env_store() {\n" + m.group("body") + "}\n"


@pytest.fixture()
def store(tmp_path: Path) -> Path:
    # Inside the hermetic HOME's client root: oc_paths.secrets_env_candidates
    # refuses an OPENCLAW_SECRETS that escapes the client install/workspace.
    path = tmp_path / "home" / ".openclaw" / "secrets" / ".env"
    path.parent.mkdir(parents=True)
    path.write_text(
        "# scratch store\n"
        f"PRESENTATION_NOTIFY_CMD={NOTIFY_VALUE}\n"
        "OPENROUTER_API_KEY=<redacted>\n",
        encoding="utf-8",
    )
    path.chmod(0o600)
    return path


def _hermetic_env(tmp_path: Path, store: Path) -> dict:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(tmp_path / "home"),
        "OPENCLAW_SECRETS": str(store),
        # The empty plist value: launchd hands the job a blank variable.
        "PRESENTATION_NOTIFY_CMD": "",
    }


def test_env_store_restored_poller(tmp_path, store):
    poll_src = POLL_SCRIPT.read_text()

    # ---- static: poller wires the call between log() and RUNS_ROOT= ----
    log_line = next(
        i for i, l in enumerate(poll_src.splitlines()) if l.startswith("log()")
    )
    runs_line = next(
        i for i, l in enumerate(poll_src.splitlines()) if l.startswith("RUNS_ROOT=")
    )
    call_lines = [
        i
        for i, l in enumerate(poll_src.splitlines())
        if l.strip() == "load_env_store || true"
    ]
    assert call_lines, "no top-level 'load_env_store || true' in the poll script"
    assert any(log_line < i < runs_line for i in call_lines), (
        "the loader call must sit after log() is defined and before RUNS_ROOT="
    )

    # ---- dynamic: the REAL loader resolves the sentinel over the empty value ----
    log_file = tmp_path / "poll.log"
    harness = "\n".join(
        [
            "set -uo pipefail",
            "PROG=presentation-intake-poll.sh",
            f'LOG_FILE="{log_file}"',
            'log() { echo "[$PROG] $*" >> "$LOG_FILE"; }',
            f'SCRIPTS_DIR="{_SCRIPTS_DIR}"',
            _extract_loader(poll_src),
            "load_env_store || true",
            '_v="${PRESENTATION_NOTIFY_CMD:-}"',
            'printf "RESOLVED=%s LEN=%s\\n" "${_v:+yes}" "${#_v}"',
            "",
        ]
    )
    res = subprocess.run(
        ["bash", "-c", harness],
        cwd=str(_SCRIPTS_DIR),
        env=_hermetic_env(tmp_path, store),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "RESOLVED=yes" in res.stdout, (
        "loader did not resolve PRESENTATION_NOTIFY_CMD from the store:\n"
        + res.stdout
        + res.stderr
    )
    assert f"LEN={len(NOTIFY_VALUE)}" in res.stdout, res.stdout + res.stderr
    log_text = log_file.read_text()
    assert "[env-store]" in log_text, f"log shows no [env-store] lines:\n{log_text}"
    assert "AF-NOTIFY-UNCONFIGURED" not in log_text, log_text
    assert "AF-NOTIFY-UNCONFIGURED" not in res.stdout + res.stderr

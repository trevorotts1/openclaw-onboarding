#!/usr/bin/env python3
"""SessionStart handler (PRES-051): bounded local-only readiness.

Reads stdin event JSON, resolves the selected session's explicit runtime
context, returns version/readiness and a pending-run summary. With no run bound
it prints nothing and adds nothing to the model's context: one line in its own
log, exit 0, never a default operator identity. Never installs
dependencies, launches paid work, restarts a gateway, or merges code merely
because Claude starts. Reattachment to an already authorized job validates
lease/current revision before claiming any worker.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sp_hook_common import (  # noqa: E402
    HOOK_VERSION,
    REENTRY_BUDGET,
    digest_file,
    emit_additional_context,
    engine_entry,
    engine_scripts_dir,
    eprint,
    log_local,
    read_engine_status,
    read_lease_holder,
    read_stdin_event,
    resolve_context,
    utcnow,
    validate_event,
)


def main() -> int:
    event, err = read_stdin_event()
    bad = err or validate_event(event, "SessionStart")
    # An unusable event can still be bound through the environment; cwd "." never raises.
    bound, why = resolve_context({"cwd": ".", **(event or {})})
    hook_digest = digest_file(Path(__file__).resolve())
    session = str((event or {}).get("session_id", "?"))[:64]

    if bound is None:
        # Logged under __pycache__ because git, the 999 bundle digest and the 999 sync all
        # leave that folder out: a log anywhere else in the skill makes it look changed.
        # shortcut: never rotated (one short line per start); add a cap if it ever matters.
        log_local(
            Path(__file__).resolve().parent / "__pycache__",
            "sp-session-start.jsonl",
            {
                "at": utcnow(),
                "session": session,
                "bound": False,
                "reason": (bad or why)[:200],
                "hook_digest": hook_digest,
            },
        )
        return 0

    if bad is not None:
        msg = f"[sp-hooks] SessionStart input not usable ({bad}); no readiness claimed."
        emit_additional_context(msg)
        eprint(msg)
        return 0

    scripts = engine_scripts_dir()
    entry = engine_entry(scripts) if scripts is not None else None
    run_dir = Path(bound["run_dir"])
    state, serr = read_engine_status(entry, run_dir) if entry else (None, "NO_ENGINE")
    lease = read_lease_holder(run_dir)
    log_local(
        run_dir,
        "sp-session-start.jsonl",
        {
            "at": utcnow(),
            "session": session,
            "company": bound["company_id"],
            "presentation": bound["presentation_id"],
            "hook_digest": hook_digest,
            "status_ok": state is not None,
        },
    )
    if state is None:
        msg = (
            f"[sp-hooks v{HOOK_VERSION}] SessionStart: bound "
            f"{bound['company_id']}/{bound['presentation_id']} but {serr}; "
            f"lease: {lease}. Stopped before claiming anything. "
            f"{resolve_context.__doc__.splitlines()[0] if False else ''}"
            "Re-run the canonical door from the bound run dir to reattach."
        )
        emit_additional_context(msg)
        eprint(msg)
        return 0

    terminal = state.get("terminal") or "in progress"
    phases = state.get("phases") or []
    done = sum(1 for p in phases if p.get("status") == "done")
    msg = (
        f"[sp-hooks v{HOOK_VERSION}] SessionStart READY: "
        f"{bound['company_id']}/{bound['presentation_id']}/{state.get('job_id')} "
        f"terminal={terminal} phases={done}/{len(phases)} lease=[{lease}] "
        f"(source={bound['source']}). Reattachment validates lease + revision "
        f"{str(state.get('manifest_sha256'))[:12]} before any worker is claimed; "
        f"Stop budget {REENTRY_BUDGET} armed. Enforcement stays in engine transactions."
    )
    emit_additional_context(msg)
    eprint(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())

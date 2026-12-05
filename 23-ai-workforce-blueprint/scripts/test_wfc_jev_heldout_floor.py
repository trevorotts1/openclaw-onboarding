#!/usr/bin/env python3
"""test_wfc_jev_heldout_floor.py -- JEV-3501 (Fable D-01, Onboarding half).

The 500-request held-out set, run against the engine alone with the Command
Center's 90% bar. D-01 says the six-team word-list change must not make
today's numbers worse. Today's numbers, measured on pin fb93103a through the
real wire and the real Command Center jevCatalog:

  right team (an acceptable pick, strict)   137 / 500 = 27.4%
  wrong picks (a team the request does not belong to)   18

Floors: wrong picks <= 18 and right-team >= 27.4%. A regression on either is
a failure. The set is never tuned on; it is a floor, not a target.

Fixture: 23-ai-workforce-blueprint/scripts/fixtures/eval-route500.fixture.json
(a verbatim copy of the Command Center's scripts/eval-route500.fixture.json,
plus `_cc_jev_catalog`: the Command Center's live jevCatalog at the pin, the
catalog the product actually hands the engine). Synthetic text, no client data.

Scoring mirrors the Command Center's script:
  * every case goes through the real wire (`decision-engine.py --evaluate`
    with `departments` = the Command Center jevCatalog in request shape), so
    the intent gate, the catalog fold and the exclusion set are the product's;
  * a pick is the engine's department when action is "route", fallback is
    false AND confidence >= the 90% bar; otherwise the request goes to
    General Task;
  * strict/right = the pick is the labeled department or an acceptable
    alternate (score.ts `strict`);
  * wrong = a department pick that is neither the label, an alternate, nor
    General Task.

Run:
  HOME=$(mktemp -d) python3 23-ai-workforce-blueprint/scripts/test_wfc_jev_heldout_floor.py
Exit 0 on pass, 1 on fail.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
BRIDGE = REPO / "shared-utils" / "decision-engine.py"
FIXTURE = HERE / "fixtures" / "eval-route500.fixture.json"

BAR = 0.90
FLOOR_WRONG = 18
FLOOR_RIGHT_PCT = 27.4

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if not cond:
        FAILS.append(f"{name}{': ' + detail if detail else ''}")


def wire_route(message: str, catalog: list[dict], task_id: str) -> dict:
    """One real engine evaluation: same JSON the Command Center sends."""
    request = {
        "schemaVersion": "1.1.0",
        "configRevision": "jev3501-heldout",
        "taskId": task_id,
        "taskDescription": message,
        "departments": catalog,
    }
    result = subprocess.run(
        [sys.executable, str(BRIDGE), "--evaluate"],
        input=json.dumps(request),
        capture_output=True,
        text=True,
        timeout=60,
        cwd=str(Path("/tmp")),
    )
    if result.returncode != 0:
        raise RuntimeError(f"engine rc={result.returncode}: {result.stderr.strip()}")
    return json.loads(result.stdout)["route"]


def main() -> int:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    cases = fixture["cases"]
    catalog = fixture["_cc_jev_catalog"]

    check("the set holds 500 requests", len(cases) == 500, str(len(cases)))

    right = 0
    wrong: list[tuple[str, str, str, str]] = []
    for c in cases:
        route = wire_route(c["m"], catalog, c["id"])
        if (
            route.get("action") == "route"
            and not route.get("fallback")
            and (route.get("confidence") or 0.0) >= BAR
            and route.get("department")
        ):
            got = route["department"]
        else:
            got = "general-task"
        acceptable = {c["d"], *(c.get("alt") or [])}
        if got in acceptable:
            right += 1
        elif got != "general-task":
            wrong.append((c["id"], c["d"], got, c["m"]))

    n = len(cases)
    right_pct = right / n * 100 if n else 0.0
    print(f"route500: n={n} right-team={right} ({right_pct:.1f}%) wrong-picks={len(wrong)}")
    for w in wrong:
        print(f"  wrong {w[0]}: want {w[1]} got {w[2]}  {w[3]!r}")

    check(
        f"wrong picks <= {FLOOR_WRONG}",
        len(wrong) <= FLOOR_WRONG,
        f"{len(wrong)}",
    )
    check(
        f"right-team >= {FLOOR_RIGHT_PCT}%",
        right_pct >= FLOOR_RIGHT_PCT,
        f"{right_pct:.1f}%",
    )

    print(f"floor: wrong<={FLOOR_WRONG} right>={FLOOR_RIGHT_PCT}%")
    if FAILS:
        for line in FAILS:
            print(f"FAIL {line}")
        return 1
    print(f"PASS: wrong picks {len(wrong)} <= {FLOOR_WRONG}; right-team {right_pct:.1f}% >= {FLOOR_RIGHT_PCT}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""test_wfc_jev_thirty_teams.py -- JEV-3501 (Fable D-01, Onboarding half).

The 30-team labeled set: the standard floor (24 mandatory departments) plus
the six universal-primary vertical teams (podcast, presentations,
account-management, engineering, scheduling-dispatch, logistics-fulfillment).
Six of the thirty used to be invisible to the engine's word list, so any
request naming one fell to whichever team shared a noun -- "Plan and outline
next week's podcast episode" landed on Audio at confidence 1.00.

Fixture: tests/fixtures/jev-thirty-teams.json (synthetic, no client data).
  catalog[]   slug, name, blurb, keywords -- the 30 teams in wire shape.
  cases[]     >= 10 per new team, labeled owner `d`, genuine `alt` readings.
  lookalikes  pairs that read alike; `never` must not be a confident pick.

Gates (engine and keyword pickers only; no embeddings, no model):
  * engine   -- zero confident wrong picks on cases[]
  * keyword  -- zero confident wrong picks on cases[]
  * both     -- no lookalike `never` picked with confidence
  * the D-01 case: "Plan and outline next week's podcast episode" with BOTH
    Audio and Podcast in the catalog is never a confident Audio.

The keyword picker is the Command Center's real scorer (src/lib/routing/
department-router.ts keywordScore): each catalog keyword found in the text
counts 1, each meaningful department-name token found as a whole word counts
2, and a raw score of 2 is the confidence bar. Ties are not confident.

Run:
  HOME=$(mktemp -d) python3 23-ai-workforce-blueprint/scripts/test_wfc_jev_thirty_teams.py
Exit 0 on pass, 1 on fail. Run against fb93103a it FAILS (podcast -> Audio,
confidence 1.00; the six teams have no word list there).
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
BRIDGE = REPO / "shared-utils" / "decision-engine.py"
FIXTURE = REPO / "tests" / "fixtures" / "jev-thirty-teams.json"

ENGINE_BAR = 0.90            # Command Center JEV_MIN_CONFIDENCE
KEYWORD_MIN_SCORE = 2        # Command Center KEYWORD_MIN_SCORE
KEYWORD_NAME_TOKEN_BONUS = 2
NAME_TOKEN_STOPWORDS = frozenset(
    "production management team department dept and or the of general task".split()
)
PODCAST_CASE = "Plan and outline next week's podcast episode"

FAILS: list[str] = []
CASES = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global CASES
    CASES += 1
    if not cond:
        FAILS.append(f"{name}{': ' + detail if detail else ''}")


def load_bridge():
    spec = importlib.util.spec_from_file_location("jev3501_bridge_under_test", BRIDGE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def engine_pick(bridge, message: str, catalog: list[dict]) -> str | None:
    """The engine's confident department, or None when it is not sure."""
    dept, conf, fallback = bridge._resolve_route_department(message, None, catalog)
    if fallback or conf < ENGINE_BAR or dept == "general-task":
        return None
    return dept


def keyword_score(text: str, keywords: list[str], dept_name: str) -> int:
    low = text.lower()
    hits = sum(1 for kw in keywords if kw.lower() in low)
    name_tokens = [
        tok
        for tok in re.split(r"[^a-z0-9]+", dept_name.lower())
        if len(tok) >= 3 and tok not in NAME_TOKEN_STOPWORDS
    ]
    words = {w for w in re.split(r"[^a-z0-9]+", low) if w}
    return hits + KEYWORD_NAME_TOKEN_BONUS * sum(1 for tok in name_tokens if tok in words)


def keyword_pick(message: str, catalog: list[dict]) -> str | None:
    """Command Center keyword picker port: confident at KEYWORD_MIN_SCORE, a tie is not confident."""
    rows = sorted(
        (
            (keyword_score(message, e.get("keywords") or [], e["name"]), e["slug"])
            for e in catalog
        ),
        key=lambda r: (-r[0], r[1]),
    )
    if not rows or rows[0][0] < KEYWORD_MIN_SCORE:
        return None
    if len(rows) > 1 and rows[1][0] == rows[0][0]:
        return None
    return rows[0][1]


def main() -> int:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    catalog_entries = fixture["catalog"]
    cases = fixture["cases"]
    lookalikes = fixture["lookalikes"]

    engine_catalog = [
        {"slug": e["slug"], "text": e["name"], "blurb": e.get("blurb", "")}
        for e in catalog_entries
    ]
    bridge = load_bridge()

    # --- fixture shape -----------------------------------------------------
    check("fixture has 30 teams", len(catalog_entries) == 30, str(len(catalog_entries)))
    new_teams = [
        s
        for s in (
            "podcast",
            "presentations",
            "account-management",
            "engineering",
            "scheduling-dispatch",
            "logistics-fulfillment",
        )
        if any(e["slug"] == s for e in catalog_entries)
    ]
    check("all six new teams are in the catalog", len(new_teams) == 6, str(new_teams))
    for slug in new_teams:
        n = sum(1 for c in cases if c["d"] == slug)
        check(f"{slug} has >= 10 requests", n >= 10, str(n))
    check("at least 20 look-alike pairs", len(lookalikes) >= 20, str(len(lookalikes)))
    for c in cases:
        for slug in [c["d"], *c["alt"]]:
            check(
                f"{c['id']} uses a real catalog slug",
                any(e["slug"] == slug for e in catalog_entries),
                slug,
            )

    # --- engine gates ------------------------------------------------------
    engine_wrong = []
    for c in cases:
        got = engine_pick(bridge, c["m"], engine_catalog)
        if got is not None and got != c["d"] and got not in c["alt"]:
            engine_wrong.append((c["id"], c["d"], got, c["m"]))
    check("engine: zero confident wrong picks", not engine_wrong, str(engine_wrong))

    # --- keyword gates -----------------------------------------------------
    keyword_wrong = []
    for c in cases:
        got = keyword_pick(c["m"], catalog_entries)
        if got is not None and got != c["d"] and got not in c["alt"]:
            keyword_wrong.append((c["id"], c["d"], got, c["m"]))
    check("keyword: zero confident wrong picks", not keyword_wrong, str(keyword_wrong))

    # --- look-alike gates --------------------------------------------------
    for pair in lookalikes:
        e = engine_pick(bridge, pair["m"], engine_catalog)
        check(
            f"{pair['id']} engine is never a confident {pair['never']}",
            e != pair["never"],
            f"got {e} for {pair['m']!r}",
        )
        k = keyword_pick(pair["m"], catalog_entries)
        check(
            f"{pair['id']} keyword is never a confident {pair['never']}",
            k != pair["never"],
            f"got {k} for {pair['m']!r}",
        )

    # --- the named D-01 case ----------------------------------------------
    both = [e for e in catalog_entries if e["slug"] in ("audio", "podcast")]
    both_engine = [
        {"slug": e["slug"], "text": e["name"], "blurb": e.get("blurb", "")} for e in both
    ]
    got = engine_pick(bridge, PODCAST_CASE, both_engine)
    check(
        "the D-01 podcast case is never a confident Audio",
        got != "audio",
        f"got {got!r} with Audio and Podcast both listed",
    )

    print(
        f"thirty-teams: {len(cases)} cases, {len(lookalikes)} look-alike pairs, "
        f"{len(catalog_entries)} teams"
    )
    print(f"checks={CASES} failures={len(FAILS)}")
    for line in FAILS:
        print(f"FAIL {line}")
    if FAILS:
        return 1
    print("PASS: engine and keyword pickers make zero confident wrong picks")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""What to do when a rule fails. Rules repair; they never stop a run (spec R23).

    rules = load()
    step = next_step(rules, "AF-OBI-2", "copy/slide-014")

rules.json files every rule as built-in, repair or ask. A step names one unit only:

    {"step": "rebuild", "unit": u}                   built-in: code makes the piece again
    {"step": "rewrite", "unit": u, "problem": text}  repair: one targeted rewrite of that piece
    {"step": "ask", "unit": u, "decision": {...}}    ask: open this one decision
    {"step": "ladder", "unit": u}                    the one rebuild or rewrite did not fix it

The rule id is for the log. Only problem, question and back_on_track are for the person.
"""
import json
from pathlib import Path

RULES_FILE = Path(__file__).with_name("rules.json")
WORDS = {
    "built-in": ("reason",),
    "repair": ("reason", "problem"),
    "ask": ("reason", "problem", "to_do", "decision"),
}
BACK_ON_TRACK = "Everything else keeps going. This piece starts again as soon as you answer."
# A checker can report a rule that is newer than the list. That must not stop a run either.
UNLISTED = {"group": "repair", "problem": "This piece did not pass its check."}


def load(path=RULES_FILE):
    """{rule id: row}. A run passes the path of its own pinned copy. ValueError if the list is broken."""
    rules = {}
    for row in json.loads(Path(path).read_text(encoding="utf-8"))["rules"]:
        rule_id = row.get("id")
        if not rule_id or rule_id in rules:
            raise ValueError(f"{rule_id} is blank or is in the rule list twice")
        if row.get("group") not in WORDS:
            raise ValueError(f"{rule_id} has no known group: {row.get('group')!r}")
        missing = [k for k in WORDS[row["group"]] if not str(row.get(k) or "").strip()]
        if missing:
            raise ValueError(f"{rule_id} is missing {', '.join(missing)}")
        rules[rule_id] = row
    return rules


def next_step(rules, rule_id, unit, tries=0):
    """The one thing to do now that this rule failed on this unit.

    tries: how many times this unit was already rebuilt or rewritten for a failed rule.
    """
    row = rules.get(rule_id, UNLISTED)
    if row["group"] == "ask":
        return {"step": "ask", "unit": unit, "decision": {
            "id": row["decision"],
            "unit": unit,
            "question": f"{row['problem']} {row['to_do']}",
            "back_on_track": BACK_ON_TRACK,
            "blocks": [unit],
        }}
    if tries:
        return {"step": "ladder", "unit": unit}
    if row["group"] == "built-in":
        return {"step": "rebuild", "unit": unit}
    return {"step": "rewrite", "unit": unit, "problem": row["problem"]}

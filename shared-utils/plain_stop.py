#!/usr/bin/env python3
"""PLAIN_STOP_MESSAGE_V1 -- the four-part stop message every skill gives a client.

Owner order 2026-12-06: when a rule or a problem stops the work, the client is told in
fifth-grade words, never in a reason code or a raw error line. Four parts:

  1. what happened;
  2. why it matters (whose side it is on, work saved, money spent or not);
  3. one or two other choices, each with the exact reply;
  4. "Best next step:" with the exact reply or button -- always last, so the message
     always ends with something the client can do. "Nothing for you to do." when the
     agent fixes it alone.

Checker limits (same as the every-channel builder): sentences of 15 words or fewer;
reading grade 6 or lower (Flesch-Kincaid); never a reason code, file path, web request
or command; never the words SOP, gateway, runtime, schema, migration, token, dispatch,
lease, sovereign, triad, persona, QC, PATCH, npm, backlog.

Skills keep a table of one row per stop code (see
57-social-media-in-a-box/references/client-messages.md); ``load_table`` reads it and
``message_for`` renders one row. Codes stay in logs, receipts and --json output.

  python3 shared-utils/plain_stop.py check "Here is what happened: ..."
  python3 shared-utils/plain_stop.py table 57-social-media-in-a-box/references/client-messages.md
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence

MAX_WORDS_PER_SENTENCE = 15
MAX_GRADE = 6.0
BEST = "Best next step:"
NOTHING = "Nothing for you to do."

# Words a client never needs. Case-insensitive, whole word.
BANNED_WORDS = ("SOP", "gateway", "runtime", "schema", "migration", "token", "dispatch",
                "lease", "sovereign", "triad", "persona", "QC", "PATCH", "npm", "backlog")

_CODE = re.compile(r"\bAF-[A-Z0-9]+(?:-[A-Z0-9]+)*\b")
_PATH = re.compile(r"(?:^|\s)(?:\S*/\S+|\S+\.(?:py|json|md|sh|ts|js|html|txt|pdf|png|csv|ya?ml))\b")
_WEB = re.compile(r"(?i)\bhttps?://|\bwww\.|\b(?:GET|POST|PUT|DELETE)\s+/")
_CMD = re.compile(r"`|\$\s|\bpython3?\b|\bgit\s+\w|\bcurl\b|\bbash\b|\bsudo\b")
_SENTENCE = re.compile(r"[^.!?]+[.!?]?")


def syllables(word: str) -> int:
    """Vowel groups, with a silent final e. Close enough for a grade ceiling."""
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 0
    groups = re.findall(r"[aeiouy]+", w)
    n = len(groups)
    if w.endswith("e") and not w.endswith(("le", "ee")) and n > 1:
        n -= 1
    return max(n, 1)


def sentences(text: str) -> List[str]:
    return [s.strip() for s in _SENTENCE.findall(text) if re.search(r"[A-Za-z]", s)]


def grade(text: str) -> float:
    """Flesch-Kincaid grade level. 0.0 when there is nothing to measure."""
    sents = sentences(text)
    words = re.findall(r"[A-Za-z']+", text)
    if not sents or not words:
        return 0.0
    syl = sum(syllables(w) for w in words)
    return round(0.39 * (len(words) / len(sents))
                 + 11.8 * (syl / len(words)) - 15.59, 2)


def check(text: str) -> List[str]:
    """Every way this message breaks PLAIN_STOP_MESSAGE_V1. Empty list = it passes."""
    problems: List[str] = []
    body = text or ""
    if not body.strip():
        return ["message is empty"]
    for s in sentences(body):
        n = len(re.findall(r"[A-Za-z']+", s))
        if n > MAX_WORDS_PER_SENTENCE:
            problems.append("sentence has %d words (max %d): %s"
                            % (n, MAX_WORDS_PER_SENTENCE, s[:60]))
    g = grade(body)
    if g > MAX_GRADE:
        problems.append("reading grade %.1f is above %.1f" % (g, MAX_GRADE))
    for pattern, what in ((_CODE, "reason code"), (_PATH, "file path"),
                          (_WEB, "web request"), (_CMD, "command")):
        hit = pattern.search(body)
        if hit:
            problems.append("contains a %s: %r" % (what, hit.group(0)))
    low = body.lower()
    for word in BANNED_WORDS:
        if re.search(r"\b%s\b" % re.escape(word.lower()), low):
            problems.append("uses the banned word %r" % word)
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    if not lines:
        return problems + ["message is empty"]
    last = lines[-1]
    # Any trailing reply line counts: each one is something the client can do.
    if not last.startswith((BEST, "Or you can:", NOTHING)):
        problems.append("does not end with something the client can do (%r)" % last[:60])
    return problems


def format_stop(what_happened: str, why: str, best_next_step: str = "",
                other_choices: Sequence[str] = (), nothing_needed: bool = False) -> str:
    """The four-part message in the AGENTS.md order: what happened, why it matters,
    Best next step, then one or two other choices. Every trailing line is a reply the
    client can give, so the message always ends with something they can do."""
    lines = ["Here is what happened: %s" % what_happened.rstrip(),
             "Why it matters: %s" % why.rstrip()]
    step = best_next_step.strip()
    if step:
        lines.append("%s %s" % (BEST, step))
    for choice in other_choices:
        if choice.strip():
            lines.append("Or you can: %s" % choice.strip())
    if nothing_needed or not step and not other_choices:
        lines.append(NOTHING)
    return "\n".join(lines)


def load_table(path: str) -> Dict[str, Dict[str, str]]:
    """Read a client-message markdown table: code | class | what | why | step | choices.

    ``class`` is ``client`` (they can act) or ``agent`` (the agent fixes it and asks
    nothing). Blank cells are allowed; ``choices`` separates with ``;;``. The catch-all
    row ``AF-SM-*`` (a family prefix plus ``*``) is kept as a code, so a new code
    inherits its family's row until it gets its own.
    """
    rows: Dict[str, Dict[str, str]] = {}
    header: Optional[List[str]] = None
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if header is None:
            if cells and cells[0].lower() == "code":
                header = [c.lower().replace(" ", "_") for c in cells]
            continue
        if all(set(c) <= set("-: ") for c in cells):
            continue
        row = dict(zip(header, cells))
        code = row.get("code", "")
        if code.startswith("AF-"):
            rows[code] = row
    return rows


def row_for(code: str, table: Mapping[str, Mapping[str, str]]) -> Mapping[str, str]:
    """The code's own row, else its family's catch-all (AF-SM-X-Y -> AF-SM-*)."""
    if code in table:
        return table[code]
    parts = code.split("-")
    for n in range(len(parts), 1, -1):
        family = "%s-*" % "-".join(parts[:n])
        if family in table:
            return table[family]
    return table.get("AF-*") or {}


def _fill(text: str, facts: Mapping[str, object]) -> str:
    """The row text with {facts} filled; "" when a placeholder it needs is missing."""
    names = re.findall(r"\{(\w+)\}", text)
    if any(facts.get(n) in (None, "") for n in names):
        return ""
    return re.sub(r"\{(\w+)\}", lambda m: str(facts[m.group(1)]), text)


def message_for(code: str, table: Mapping[str, Mapping[str, str]],
                facts: Optional[Mapping[str, object]] = None,
                detail: str = "") -> str:
    """One table row as a four-part message. An unknown code gets the generic ones.

    ``detail`` is the raw failure sentence the gate recorded. It never reaches the
    client: it is kept in the log line beside this message, so the agent can act on it.
    """
    facts = dict(facts or {})
    row = row_for(code, table)

    def say(key: str) -> str:
        return _fill(str(row.get(key) or ""), facts)

    what = say("what_happened") or "I had to stop for a moment before going further."
    why = say("why_it_matters") or "I stop and fix it, so nothing half-done goes out."
    if (row.get("class") or "").lower() == "agent":
        return format_stop(what, why, nothing_needed=True)
    step = say("best_next_step")
    choices = [c.strip() for c in say("other_choices").split(";;") if c.strip()]
    return format_stop(what, why, step, choices, nothing_needed=not step)


def _main(argv: List[str]) -> int:
    if len(argv) < 3 or argv[1] not in ("check", "table"):
        print(__doc__.splitlines()[0])
        return 2
    if argv[1] == "check":
        problems = check(" ".join(argv[2:]))
        for p in problems:
            print("- %s" % p)
        return 0 if not problems else 1
    bad = 0
    for code, row in load_table(argv[2]).items():
        problems = check(message_for(code, {code: row}))
        print("%-34s %s" % (code, "PASS" if not problems else "; ".join(problems)))
        bad += bool(problems)
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))

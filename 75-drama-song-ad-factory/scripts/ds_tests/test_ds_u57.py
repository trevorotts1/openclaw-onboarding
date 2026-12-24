"""U57: the report on today's chat card gives a verdict and the proof for each round 1 bug.

Reads the committed report only. It does not run the card again: U17 and U18
change the card, and the report stays a record of the day it was measured.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u57.py
"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import re
from pathlib import Path

import pytest

REPORT = Path(__file__).resolve().parents[2] / "references" / "build-notes" / "U57-chat-card-on-main.md"
BUGS = ("a reply needs hidden values", '"recommended" is refused', "the count changes")
#: a quoted command with at least one line of real output under it
COMMAND = re.compile(r"^```console\n\$ \S.*\n(?!\$ |```).+", re.M)


def section(text, bug):
    """The part of the report about one bug, from its heading to the next one."""
    found = re.search(r"^## Bug \d: %s\n.*?(?=^## |\Z)" % re.escape(bug), text, re.M | re.S)
    return found.group(0) if found else ""


def problems(text):
    out = []
    for bug in BUGS:
        part = section(text, bug)
        if not part:
            out.append("%s: not in the report" % bug)
            continue
        verdicts = re.findall(r"^Verdict: (.*)$", part, re.M)
        if len(verdicts) != 1 or verdicts[0] not in ("still there", "gone"):
            out.append("%s: verdict %r" % (bug, verdicts))
        if not COMMAND.search(part):
            out.append("%s: no command with its output" % bug)
    return out


def test_u57_a1_every_bug_has_a_verdict_and_the_command_that_showed_it():
    assert problems(REPORT.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("bug", BUGS)
def test_a_report_with_one_bug_spoiled_fails(bug):
    text = REPORT.read_text(encoding="utf-8")
    part = section(text, bug)
    for spoiled, why in (
            ("", "not in the report"),
            (re.sub(r"^Verdict: .*$", "Verdict: mostly gone", part, flags=re.M), "verdict"),
            (re.sub(r"^Verdict: .*\n", "", part, flags=re.M), "verdict"),
            (re.sub(r"^```console\n.*?^```\n", "", part, flags=re.M | re.S), "no command"),
            (re.sub(r"^(?!\$ |```|## |Verdict: ).+\n", "", part, flags=re.M), "no command")):
        found = problems(text.replace(part, spoiled))
        assert len(found) == 1 and found[0].startswith("%s: %s" % (bug, why)), found

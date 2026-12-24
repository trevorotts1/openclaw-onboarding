#!/usr/bin/env python3
"""U02b, rule R-POP-5: no client reads "Option 1", "Option 2" or "Option 3" on Skill 75's page.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u02b.py

Standard library only. No network, no key, no home folder, no paid call.
A clean install is the skill newly copied from the branch under test into an
empty scratch folder.

Client-facing here is the skill page `SKILL.md`: the page the agent reads and
quotes to the client, and the one client-facing file this unit owns. The words
are matched the way a reader sees them: "Option 2", "option-2", "Option **3**",
"Options 1 / 2 / 3", and across a line break. File names such as
`option3_runner.py` have no gap before the number, so they do not match.

shortcut: scans SKILL.md only. Add the skill's other client-facing documents
when the units that own them retire their numbered-choice wording.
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
import pathlib
import re
import shutil
import sys

import pytest

SKILL = pathlib.Path(__file__).resolve().parents[2]
PAGE = "SKILL.md"
# "Option 1", "option-2", "Option **3**", "Options 1 / 2 / 3", and wording split over two lines.
WORDS = re.compile(r"\boptions?[\s*#._-]+[123]\b", re.IGNORECASE)


@pytest.fixture(scope="module")
def clean_install(tmp_path_factory):
    """The skill freshly copied from the branch under test, in an empty scratch folder."""
    skill = tmp_path_factory.mktemp("u02b-clean-install") / "75-drama-song-ad-factory"
    shutil.copytree(SKILL, skill,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".*_cache", ".DS_Store"))
    return skill


def scan(page):
    """Every client-facing hit in the copied skill page, as "SKILL.md:line: words"."""
    text = page.read_text(encoding="utf-8")
    return ["%s:%d: %s" % (PAGE, 1 + text.count("\n", 0, m.start()), " ".join(m.group().split()))
            for m in WORDS.finditer(text)]


def new_hits(page, planted):
    """Hits that appear when `planted` text is added to the end of the copied page."""
    original = page.read_text(encoding="utf-8")
    before = scan(page)
    page.write_text(original + planted, encoding="utf-8")
    try:
        return [hit for hit in scan(page) if hit not in before]
    finally:
        page.write_text(original, encoding="utf-8")


def test_skill_page_names_no_numbered_option(clean_install):
    hits = scan(clean_install / PAGE)
    assert hits == [], "a client can still read:\n  " + "\n  ".join(hits)


@pytest.mark.parametrize("planted", [
    "\nOption 1 waits for the client.\n",
    "\nOption 2 starts the order by itself.\n",
    "\nPick **Option-3** and the crew runs.\n",
    "\nThe option\n2 watcher stays off.\n",
    "\nOptions 1 / 2 / 3 are retired.\n",
])
def test_planted_wording_turns_the_scan_red(clean_install, planted):
    assert len(new_hits(clean_install / PAGE, planted)) == 1


@pytest.mark.parametrize("planted", [
    "\n`option3_runner.py` is a file name, not a choice.\n",
    "\nAn option per saved character, or option 10, or options are plain.\n",
    "\nOptional choices leave the rest alone.\n",
])
def test_text_that_is_not_a_numbered_option_is_left_alone(clean_install, planted):
    assert new_hits(clean_install / PAGE, planted) == []


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))

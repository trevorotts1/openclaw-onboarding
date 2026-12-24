#!/usr/bin/env python3
"""U02b, rule R-POP-5: no client reads "Option 1", "Option 2" or "Option 3" on Skill 75's page.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u02b.py

Standard library only. No network, no key, no home folder, no paid call.
A clean install is the skill newly copied from the branch under test into an
empty scratch folder.

Client-facing surfaces scanned here (each in the clean copy): the skill page
`SKILL.md`, the client guide, the engine's client messages, the mini app's
questions file and the mini-app check that mirrors the Agnes text, plus the
intake cards as they are really built by `intake_card` (every question's
block and live step, and the Agnes studio screen). Texts only an agent, an
operator or a test reads (docstrings, comments, argparse help, admin pages,
internal references, history and fixtures) are not scanned. The words are
matched the way a reader sees them: "Option 2", "option-2", "Option **3**",
"Options 1 / 2 / 3", and across a line break. File names such as
`option3_runner.py` have no gap before the number, so they do not match.
Answering by typing a number is unchanged; only the numbered name is gone.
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
#: Every client-read text file in the skill (relative to the skill folder).
SURFACES = [
    "SKILL.md",
    "references/CLIENT-GUIDE.md",
    "references/client-messages.json",
    "references/client-messages.md",
    "mini-app/ui/questions.json",
    "mini-app/ui/checks/plain-questions-check.mjs",
]
# "Option 1", "option-2", "Option **3**", "Options 1 / 2 / 3", and wording split over two lines.
WORDS = re.compile(r"\boptions?[\s*#._-]+[123]\b", re.IGNORECASE)


@pytest.fixture(scope="module")
def clean_install(tmp_path_factory):
    """The skill freshly copied from the branch under test, in an empty scratch folder."""
    skill = tmp_path_factory.mktemp("u02b-clean-install") / "75-drama-song-ad-factory"
    shutil.copytree(SKILL, skill,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".*_cache", ".DS_Store"))
    return skill


def scan_text(text, label):
    """Every hit in `text`, as "label:line: words"."""
    return ["%s:%d: %s" % (label, 1 + text.count("\n", 0, m.start()), " ".join(m.group().split()))
            for m in WORDS.finditer(text)]


def scan(page):
    """Every client-facing hit in one copied file, labelled by its skill-relative path."""
    return scan_text(page.read_text(encoding="utf-8"), page.name if page.name == PAGE else str(page))


def scan_surface(clean, rel):
    return scan_text((clean / rel).read_text(encoding="utf-8"), rel)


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


@pytest.mark.parametrize("rel", SURFACES)
def test_every_client_surface_names_no_numbered_option(clean_install, rel):
    hits = scan_surface(clean_install, rel)
    assert hits == [], "a client can still read in %s:\n  %s" % (rel, "\n  ".join(hits))


@pytest.mark.parametrize("rel", SURFACES)
def test_planted_wording_turns_each_surface_red(clean_install, rel):
    page = clean_install / rel
    assert len(new_hits(page, "\nOption 2 waits for the client.\n")) == 1


@pytest.fixture(scope="module")
def built_card(clean_install):
    """The intake_card module as copied into the clean install, really built."""
    core = str(clean_install / "scripts" / "core")
    sys.path.insert(0, core)
    try:
        from choice_card.intake_card import intake_card as ic
        yield ic
    finally:
        sys.path.remove(core)


def rendered_cards(ic):
    """Every question as the client meets it: card block, live step, Agnes screen."""
    texts = []
    for q in ic.QUESTIONS:
        texts += [ic._block(1, 1, q), ic._question_step(1, 1, q)]
    varies = {"id": "x", "label": "X", "why": "Why it matters.",
              "ask": "Which way?", "options": [("Alpha", None), ("Beta choice", None)],
              "recommended": 1, "reason": "it fits best."}
    texts.append(ic._question_step(1, 1, varies))
    screen = ic._studio_screen(ic._agnes_q("unknown"), [])
    texts.append("\n".join(screen.get("supplementary_explanation") or []))
    return "\n".join(texts)


def test_built_cards_name_no_numbered_option(built_card):
    text = rendered_cards(built_card)
    hits = scan_text(text, "built-cards")
    assert hits == [], "a client can still read in a built card:\n  " + "\n  ".join(hits)
    assert "I recommend Beta choice because it fits best." in text
    assert "I recommend the first choice because" in text


def test_planted_wording_turns_built_cards_red(built_card):
    text = rendered_cards(built_card) + "\nOption 2 waits for the client.\n"
    assert len(scan_text(text, "built-cards")) == 1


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

"""U2 static document guard: the client's word is final, approvals carry their
item in the chat, and client-path docs never make Trevor or a web page the gate.

Reads the skill's own documents as text. No network, no run folder.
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
import os
import re

import pytest

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = ("SKILL.md", "INSTRUCTIONS.md", "QC.md", "references/stage-runbook.md",
        "references/client-messages.md", "references/CLIENT-GUIDE.md")


def read(rel):
    with open(os.path.join(SKILL, rel), encoding="utf-8") as fh:
        return fh.read()


@pytest.mark.parametrize("rel", DOCS)
def test_no_approve_on_the_studio_page_wording(rel):
    bad = re.findall(
        r"[^\n]*\bapprov\w*\b[^\n.]{0,30}\b(?:on|at|in|from|through|via)\s+the\s+studio page[^\n]*",
        read(rel), flags=re.I)
    # a sentence that SAYS the page is optional is the rule, not a defect
    bad = [b for b in bad if not re.search(r"optional|never|not need|no need", b, re.I)]
    assert not bad, bad


@pytest.mark.parametrize("rel", DOCS)
def test_no_trevor_gate_in_client_path_docs(rel):
    text = read(rel)
    for pat in (r"until Trevor", r"Trevor approves", r"Trevor-signed", r"wait(?:s|ing)? for Trevor",
                r"Trevor signs", r"only Trevor"):
        assert not re.search(pat, text, re.I), (rel, pat)


@pytest.mark.parametrize("rel", DOCS)
def test_no_keep_one_never_writes_a_pass_wording(rel):
    text = read(rel)
    assert not re.search(r"keep_one[^\n.]{0,60}never writes? a PASS", text, re.I), rel
    assert not re.search(r"keep_one` is recorded but never", text, re.I), rel
    assert "FOR-LISTENING" not in text, rel


@pytest.mark.parametrize("rel", ("SKILL.md", "INSTRUCTIONS.md"))
def test_client_word_is_final_and_media_rules_are_stated(rel):
    text = read(rel)
    assert "The client's word is final" in text
    assert "MEDIA IN THE CHAT" in text
    for needle in ("images", "tap", "attached", "Command Center", "studio page", "file path"):
        assert needle in text, (rel, needle)


def test_client_messages_state_the_media_rule_and_the_new_rows():
    text = read("references/client-messages.md")
    assert "MEDIA IN THE CHAT" in text and "The client's word is final" in text
    for code in ("SCRIPT_NOT_APPROVED", "LOCAL_MODEL_LOAD_REFUSED", "ACCEPTANCE_RECORD_MISSING",
                 "MANUAL_RELABEL", "SCRIPT_PDF_NOT_APPROVED", "studio-publish-failed",
                 "HEARTBEAT_STALLED", "HEARTBEAT_EXPIRED"):
        assert "| `%s` |" % code in text, code


def test_qc_has_the_never_overridden_line():
    assert "A recorded client approval was never refused or overridden" in read("QC.md")


def test_client_guide_carries_no_maintainer_words():
    text = read("references/CLIENT-GUIDE.md")
    for word in ("CLIENT_WORDING_DRIFT", "check_guide_wording", "client_wording", "mode file"):
        assert word not in text, word
    assert "Each look is described the same way everywhere" in text
    assert os.path.isfile(os.path.join(SKILL, "scripts", "core", "style_defaults", "README.md"))


def test_the_stage_3_stop_rule_sentences_are_separate():
    for rel in ("SKILL.md", "INSTRUCTIONS.md"):
        assert "traps the client Never" not in read(rel), rel


def test_version_files_agree():
    ver = read("skill-version.txt").strip()
    front = re.search(r"^version:\s*(\S+)", read("SKILL.md"), re.M).group(1)
    assert ver == front, (ver, front)
    # this release is v2.9.211; later releases keep its entry below theirs
    assert tuple(int(n) for n in ver.lstrip("v").split(".")) >= (2, 9, 211), ver
    assert "## v2.9.211" in read("CHANGELOG.md")
    assert "## " + ver in read("CHANGELOG.md")


# The guard must not carry the names it guards against, so it keeps only the
# SHA-256 of each forbidden phrase (lowercase, letters and digits, single
# spaces) and tests every one-to-three word window of the rules against them.
_FORBIDDEN_NAME_HASHES = frozenset((
    "4ccbb8172248c35a47fe4a2e4999760879bf7498464c25865cdea15bf95bcebe",
    "c92ab4c8c13605ba87387878b01d99020f98fa74643a3f194bf4517f991eaa95",
    "0569639396f96493125b531d6d004e927898963d81f2e0f04e7c6c8d6cf1ae47",
))


def _names_found(text, hashes=None):
    import hashlib
    hashes = _FORBIDDEN_NAME_HASHES if hashes is None else hashes
    words = re.sub(r"[^a-z0-9]+", " ", text.lower()).split()
    hits = []
    for n in (1, 2, 3):
        for i in range(len(words) - n + 1):
            phrase = " ".join(words[i:i + n])
            if hashlib.sha256(phrase.encode()).hexdigest() in hashes:
                hits.append(i)
    return hits


def test_the_name_guard_itself_works():
    import hashlib
    made_up = "quartz meadow harbor"             # a phrase that names nobody
    control = frozenset((hashlib.sha256(made_up.encode()).hexdigest(),))
    assert _names_found("a run for Quartz-Meadow  Harbor today", control)
    assert not _names_found("a run for a client today", control)
    assert not _names_found("a run for a client today")


def test_no_client_is_named_in_the_rules():
    for rel in DOCS + ("CHANGELOG.md",):
        text = read(rel)
        if rel == "CHANGELOG.md":
            # older releases (before this one) predate the rule; only this
            # release's entry is held to it
            start = text.index("## v2.9.211")
            nxt = text.find("\n## v", start + 5)
            text = text[start:nxt if nxt > 0 else len(text)]
        assert not _names_found(text), rel


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))

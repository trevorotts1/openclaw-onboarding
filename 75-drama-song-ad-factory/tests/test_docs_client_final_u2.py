"""U2 static document guard: the client's word is final, approvals carry their
item in the chat, and client-path docs never make Trevor or a web page the gate.

Reads the skill's own documents as text. No network, no run folder.
"""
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


def test_version_files_agree():
    ver = read("skill-version.txt").strip()
    front = re.search(r"^version:\s*(\S+)", read("SKILL.md"), re.M).group(1)
    assert ver == front == "v2.9.210", (ver, front)
    assert "## v2.9.210" in read("CHANGELOG.md")


def test_no_client_is_named_in_the_rules():
    for rel in ("SKILL.md", "INSTRUCTIONS.md", "references/client-messages.md"):
        assert "Voyage To Virtue" not in read(rel), rel

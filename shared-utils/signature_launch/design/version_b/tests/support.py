"""TEST-ONLY support for the Version B tests: the D13 fixture, the builder and F01 contracts."""
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION_B = HERE.parent
DESIGN = VERSION_B.parent
REPO = HERE.parents[4]
ENGINE = REPO / "86-ultimate-funnel-ai"
SCRIPT = REPO / "71-blackceo-signature-page" / "scripts" / "build_version_b.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


d13 = load("d15_d13_fixture", DESIGN / "tests" / "test_assemble.py")
vb = load("sl_version_b_under_test", VERSION_B / "version_b.py")
cli = load("sl_build_version_b_script", SCRIPT)

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))
from ufa.core.contracts import contract_tests, records  # noqa: E402

FONT_FAMILIES = {"display": "Fraunces", "body": "Public Sans", "accent": "DM Sans"}
FONT_FALLBACKS = {  # D13FU3: each role's fall-back stack, as the font map schema records it
    "display": ["Fraunces", "Georgia", "Times New Roman", "serif"],
    "body": ["Public Sans", "Verdana", "sans-serif"],
    "accent": ["DM Sans", "Trebuchet MS", "sans-serif"],
}
FONT_MAP = {
    "fonts": dict(FONT_FAMILIES),
    "families": {role: {"family": name, "fallback_stack": list(FONT_FALLBACKS[role]), "css2_request":
                        "https://fonts.googleapis.com/css2?family=%s&display=swap" % name.replace(" ", "+")}
                 for role, name in FONT_FAMILIES.items()},
}


class Fixture(d13.Fixture):
    """The D13 run fixture, plus this suite's own run font map (D13FU2-A5)."""

    def build(self):
        super().build()
        self.write("font-action-plan/font-map.json", FONT_MAP)


REASON = "The second angle speaks to time, not money."
NUMBER = "registration"
APPROVED_B0 = [
    "A steadier way to plan your week.",
    "Bring one calendar, leave with one plan.",
    "That is why the steady week works.",
    "A plan you can keep, one day at a time.",
    "Save your place for the steady week.",
]
B0_CHANGES = {
    "copy": {
        "1": {"headline": APPROVED_B0[0], "support": [APPROVED_B0[1]]},
        "5": {"headline": APPROVED_B0[2], "body": [APPROVED_B0[3]]},
    },
    "form_headline": APPROVED_B0[4],
}
B4_LABEL = "Start my steady week now."
B3_CLAIM = "A calmer way to plan the week."
PROOF = {"testimonials": [
    {"quote": "I kept my Fridays.", "attribution": "Test Person", "source_ref": "proof/test-1.txt"},
    {"quote": "Nobody can back this one up.", "attribution": "Nobody"}]}


def request(idea, **extra):
    return {"idea": idea, "reason": REASON, "number_to_move": NUMBER, **extra}


def idea_request(idea, fixture=None):
    """One valid TEST-ONLY request for each idea B0 to B8."""
    if idea == "B0":
        return request("B0", approved_copy=list(APPROVED_B0), changes=B0_CHANGES)
    if idea == "B1":
        return request("B1", hero_block="hero-bright-photo")
    if idea == "B2":
        return request("B2", picture_approval_id="approval-1", picture="IMG-002")
    if idea == "B3":
        return request("B3", approved_copy=[B3_CLAIM], claim=B3_CLAIM)
    if idea == "B4":
        return request("B4", approved_copy=[B4_LABEL], button_label=B4_LABEL)
    if idea == "B5":
        return request("B5", offer_lines=["One last invitation to own your week."])
    if idea == "B6":
        return request("B6")
    if idea == "B7":
        return request("B7")
    if idea == "B8":
        return request("B8", proof_allowed=True, proof=PROOF)
    raise LookupError(idea)


def look_receipt(**changes):
    return contract_tests.shape("look_receipt", **changes)


def measured(**changes):
    base = {"tool": "validate_design.py", "passed": True, "failures": [], "not_measured": None, "warnings": []}
    base.update(changes)
    return base


def checks(a_measured=None, a_look=None, b_measured=None, b_look=None):
    return {"a": {"measured": a_measured if a_measured is not None else measured(),
                  "look": a_look if a_look is not None else look_receipt()},
            "b": {"measured": b_measured if b_measured is not None else measured(),
                  "look": b_look if b_look is not None else look_receipt()}}


def snapshot(root):
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(Path(root).rglob("*")) if path.is_file()}


def add_picture_entry(fixture, picture_id="IMG-900"):
    """Append one approved TEST-ONLY image-map entry to the run's map and return it."""
    path = fixture.root / "image-map-upload" / "image-map.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    entry = fixture.entry(picture_id, "1", "photo")
    doc["images"].append(entry)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return entry


class Case:
    """A mixin giving each test its own scratch root and a fresh D13 fixture."""

    def scratch(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)

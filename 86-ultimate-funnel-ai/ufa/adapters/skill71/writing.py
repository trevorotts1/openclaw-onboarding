"""What a page needs from its owner before Skill 71 can write it.

The questions are Skill 71's own intake questions (shared-utils/client_intake/question-bank.json) under its own names, with the
checkout page's two, the owner's promise, the founder's name and the logo's colors and picture, which its page builder and page check use beside them. They are kept here because they
are asked where Skill 71 itself is not installed, and worded for an answer that comes in one message. Only a fact the owner
confirmed answers one of them, and a question with no answer is asked: nothing is made up.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

# the fewest and the most pictures of the owner's that a layout shows, by copy form and the owner's look; tests/PAGEWRITER holds these equal to the ten
# layouts. The page gets a layout with room for what was sent (desk.py), so only fewer than the fewest hold it back; the most is advice
PICTURES = {"standard": {"A": (9, 10), "B": (12, 13), "C": (12, 13)}, "long-form": {"A": (9, 13), "B": (12, 15), "C": (12, 15)}}
# Skill 71's own design library: the art direction and the layouts its page will get (shared-utils beside this skill; it is in the app's pack too)
DESIGN = Path(__file__).resolve().parents[3].parent / "shared-utils" / "signature_launch" / "design"
_DESIGN = None
FEWEST_PICTURES = 9  # the look marks a page down that shows one picture twice, and no layout has fewer places; tests/PAGEWRITER holds this equal too
FEWEST_DELIVERABLES = 5  # Section 7 of both copy specs lists 5 to 10 of them; tests/PAGEWRITER holds this equal to theirs

QUESTIONS = (
    ("business_name", "What is your business or brand name, exactly as it should appear on your pages?"),
    ("offer_name", "What is the exact name of your offer, as it should be written on the page?"),
    ("offer_description", "In a sentence or two, what are you offering, and who is it for?"),
    ("audience", "Who is this for? Describe the person who needs it most."),
    ("offer_transformation", "What will be different for someone after they use it?"),
    ("pains", "What are the three biggest problems it solves for them? Short phrases are fine, with a ; between them."),
    ("deliverables", f"What does the buyer actually get? List at least {FEWEST_DELIVERABLES} separate things, with a ; between them."),
    ("funnel_shape", "Will buyers choose one offer, a few packages, or levels that build on each other?"),
    ("logo_colors", "What are the colors of your logo? Send two at least, as color codes, like #1A2B3C and #FFFFFF."),
    ("design_style", "Which look do you want for your pages: A Block, B Circle, or C Hybrid?"),
)
SALES_QUESTIONS = (
    ("price", "What is the price? Give one amount, like $97. A $ alone means US dollars."),
    ("checkout_url", "What is the web address of the checkout page where people pay?"),
    ("checkout_price", "What price does that checkout page show?"),
)
# A sign-up page's popup says what happens with the email and phone its form asks for, and how what the owner offers
# arrives. Only the owner can tell that: it is asked before the words are written, and the popup says only what was told.
FORM_QUESTIONS = (
    ("form_reassurance", "When someone fills in your sign-up form, what should the form tell them: what you do with the email and phone they "
                         "give, and how they get what they asked for? Write one plain sentence in your own words."),
)
OPTIONAL_QUESTIONS = (
    ("promise", "What do you promise people, in one sentence? It stands on the page in your own words, so save it word for word."),
    # personas/rules.py plans one page for each of these groups; asked only later, it cost the owner one more card and the agent four commands
    ("audience_profile", "Which groups of people is this for? Name one or more, each in a few words, with commas between them, like "
                         "first-time authors, busy coaches. Each group can get a page of its own."),
    ("brand_colors", "What are your brand colors? Send color codes like #1A2B3C, or color names."),
    ("logo_picture", "What is the address of your logo picture (PNG or JPG) in your Convert & Flow media library? It goes at the top of the page."),
    ("fonts", "Which fonts does your brand use? Name one for headlines and one for text, or say none yet and I choose them for you."),
    ("founder_story", "Share any founder context you want the page to use. This one is optional."),
    ("founder_name", "What is the founder's name, as it should stand under the letter on your page? Say none, and the letter is signed with your business name."),
    ("voice", "How do you talk? Give me 2 or 3 words, or paste a paragraph you wrote that sounds like you."),
    ("proof", "Do you have real results, stories or kind words from buyers that we may use? Paste them, or say none yet."),
    ("form_fields", "Which of these should your sign-up form ask for: first name, last name, email, phone? With no answer it asks for all four."),
)
FORM_FIELDS = {"first_name": "first name", "last_name": "last name", "email": "email address", "phone": "phone number"}
FIELD_WORDS = ((r"first(?: names?)?", ("first_name",)), (r"(?:last|family)(?: names?)?|surnames?", ("last_name",)), (r"(?:full )?names?", ("first_name", "last_name")),
               (r"e-?mails?(?: address(?:es)?)?", ("email",)), (r"(?:(?:tele|cell |mobile )?phone|mobile|cell)(?: numbers?)?", ("phone",)))
# How an owner says there is no proof, in small letters without marks: the question's own "none yet" and the intake's NONE_WORDS.
NO_PROOF = ("none yet", "none", "no", "n a", "not applicable", "nothing")
# the same fact under the name the workforce interview gives it (campaign/intake/intake.py INTERVIEW_FACTS); a client who gave the
# colors of the brand is not asked for the logo's, and the logo's colors are the page's when no other brand colors were given
OTHER_NAMES = {"audience": ("audience_profile",), "brand_colors": ("brand_colour", "logo_colors"), "logo_colors": ("brand_colors", "brand_colour"),
               "voice": ("tone_of_writing",)}
OPTIONAL_ANSWERS = frozenset(name for name, _ in OPTIONAL_QUESTIONS)
# needed answers of the page and the offer; terms and start_date are not here: their own questions say "say none"
REQUIRED_ANSWERS = frozenset(name for name, _ in QUESTIONS + SALES_QUESTIONS) | {"page_pictures", "offer_name", "primary_action", "quality_outcome"}


def clears(name, value):
    """True when the owner's word takes an optional answer out: "none", for an optional question only."""
    return name in OPTIONAL_ANSWERS and isinstance(value, str) and value.strip(" .!").casefold() == "none"


def refuses_clear(name, value):
    """True when the owner said "none" to a required question: it stays required and is not taken out."""
    return name in REQUIRED_ANSWERS and isinstance(value, str) and value.strip(" .!").casefold() == "none"


def _look_of(known):
    """The owner's look as A, B or C, from their own answer; None when no look is recorded yet."""
    said = (known.get("design_style") or "").strip().lower()
    found = re.match(r"\(?([abc])\b", said) or re.search(r"\b(block|circle|hybrid)\b", said)
    return found and {"block": "A", "circle": "B", "hybrid": "C"}.get(found[1], found[1].upper())


def _design():
    """Skill 71's own design library (art directions and layouts), loaded by path; None when it is not beside this skill."""
    global _DESIGN
    if _DESIGN is None:
        path = DESIGN / "assemble.py"
        if not path.is_file():
            _DESIGN = False
        else:
            try:
                spec = importlib.util.spec_from_file_location("ufa_writing_design", path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                _DESIGN = module
            except (OSError, ImportError, ValueError):
                _DESIGN = False
    return _DESIGN or None


def _picked_places(known, look, form):
    """(fewest, most) of the layouts that suit the owner's look and the art direction their answers pick; None when
    the look or the form is not known yet or the design library is not on this machine."""
    design = _design() if look and form in PICTURES else None
    if design is None:
        return None
    try:
        direction = design.art_direction.choose(
            {}, {"design_style": look, "answers": {name: {"value": value, "status": "provided"} for name, value in known.items()}})[0]
        layouts = [one for one in design.recipes.load()["layouts"]
                   if look in one["suits_styles"] and direction["id"] in one["art_directions"]]
    except (KeyError, TypeError, ValueError):
        return None
    counts = []
    for layout in layouts:
        places = 0
        for row in layout["forms"][form]:
            slots = design.GROUPS[design.GROUP_OF[row["block"]]].BLOCKS[row["block"]]["pictures"]
            places += sum(3 if rule.get("per_entry") else 1 for rule in slots.values()
                          if rule["treatment"] != "band-light-field" and (rule["required"] or rule["treatment"] == row.get("treatment")))
        counts.append(places)
    return (min(counts), max(counts)) if counts else None


def picture_places(known, form):
    """(the fewest pictures any layout this page can get shows, the most), of both copy forms while the page's kind is not known (`form` None).
    The fewest is raised to what the layouts of the art direction the owner's answers pick need, when that is more."""
    look = _look_of(known)
    counts = [count for one in ([form] if form else PICTURES) for name, count in PICTURES[one].items() if look in (None, name)]
    fewest, most = min(fewest for fewest, _ in counts), max(most for _, most in counts)
    picked = _picked_places(known, look, form or "long-form")  # no page kind chosen yet is the sign-up page, whose copy is long-form (skill71_kind)
    return (max(fewest, picked[0]) if picked else fewest), most


def picture_question(form, known={}):
    fewest, most = picture_places(known, form)
    return ("page_pictures", f"Send the addresses of your own pictures from your Convert & Flow media library, {fewest} different ones at least "
                             f"and {most} at most, one on each line, each followed by a few words that say what it shows, and the words that stand in it, if any, in quotes. The page shows "
                             "each picture once and some layouts have more places than others, so send as many different ones as you can: you, your "
                             "place, what people get and people using it, not stock pictures. The page cuts the edges of a picture, so words in it stand in its middle. "
                             "The look refuses a page whose pictures hold writing too small to read on a phone: send pictures whose writing reads on a phone, or pictures "
                             "without writing. "
                             f"Send all of them in one answer: fewer than {FEWEST_PICTURES} sent later are added, {FEWEST_PICTURES} or more take the place of the earlier ones.")


def with_kept_pictures(offer_body, sent):
    """(the picture lines to keep, what becomes of the ones sent before). Fewer than a page needs are a part of the owner's
    list, so they join it; a whole list takes its place."""
    def by_address(lines):
        return {found.group(0): line for line in re.split(r"\n+|(?<=\S)\s+(?=https?://)", lines) for found in [re.search(r"https?://\S+", line)] if found}

    before, now = by_address(answers(offer_body).get("page_pictures") or ""), by_address(sent)
    left = [address for address in before if address not in now]
    if not now or not left:
        return sent, ""
    if len(now) < FEWEST_PICTURES:
        return "\n".join({**before, **now}.values()), f"added to the {len(before)} sent before"
    return sent, f"in place of {len(left)} sent before"


def answers(offer_body):
    """{question name: the owner's confirmed answer} from the stored offer."""
    said = {}
    for fact in (offer_body or {}).get("facts") or []:
        if fact.get("state") == "confirmed" and str(fact.get("value") or "").strip():  # a brand has one fact for each of its colours
            said[fact["name"]] = ", ".join([*filter(None, [said.get(fact["name"])]), fact["value"].strip()])
    asked = [name for name, _ in QUESTIONS + SALES_QUESTIONS + FORM_QUESTIONS + OPTIONAL_QUESTIONS] + ["page_pictures"]
    found = {name: next((said[one] for one in (name, *OTHER_NAMES.get(name, ())) if one in said), None) for name in asked}
    return {name: value for name, value in found.items() if value}


def _too_few(known, form):
    """{question name: what the owner is told before it} for a list that is too short: the writer may add nothing to it."""
    things = [one for one in re.split(r"\n|;|,(?=\s)", known.get("deliverables") or "") if one.strip(" -*•")]  # as Skill 71 parts them
    shown = set(re.findall(r"https?://\S+", known.get("page_pictures") or ""))
    places = picture_places(known, form)[0]
    return {name: told for name, told, count, fewest in (
        ("deliverables", f"You named {len(things)} so far, and the page needs {FEWEST_DELIVERABLES}. ", len(things), FEWEST_DELIVERABLES),
        ("page_pictures", f"This page needs {places} different pictures at least, because it shows none twice, and you sent {len(shown)}. Send "
                          f"{places - len(shown)} more. ", len(shown), places)) if 0 < count < fewest}


def form_fields(said):
    """The fields the sign-up form asks for, in its own order: the ones the owner named, or all four when nothing was said."""
    left, asked = (said or "").casefold().replace("_", " "), set()
    for words, names in FIELD_WORDS:
        left, found = re.subn(rf"\b(?:{words})\b", " ", left)
        asked.update(names if found else ())
    if said and (set(re.findall(r"\w+", left)) - {"and", "only", "just", "a", "an", "the", "their", "your"} or "email" not in asked):
        raise ValueError("The sign-up form can ask for a first name, a last name, an email address and a phone number, and always needs the email "
                         "address. Name only what it should ask for, like: first name, email.")
    return [name for name in FORM_FIELDS if name in asked or not said]


def named(fields):
    """The fields of a form as a list for its owner; the ones an account made itself go by their own names."""
    return ", ".join(FORM_FIELDS.get(one, one.replace("_", " ")) for one in fields)


def in_words(fields):
    return " and ".join(filter(None, (named(fields[:-1]), named(fields[-1:]))))


def consent_line(fields):
    """What the form says under its heading when the owner chose its fields: only the ways to reach the visitor that it asks for."""
    return f"By sending this form you agree that we may contact you by email{' and phone' if 'phone' in fields else ''}."


def missing(known, page_kind, form):
    """The questions the owner still has to answer. With no kind chosen yet (`page_kind` None) a sales page's own are named as such."""
    wanted = QUESTIONS + (SALES_QUESTIONS if page_kind == "sales" else ()) + (FORM_QUESTIONS if page_kind == "opt_in" else ()) + (
        picture_question(page_kind and form, known),)
    few = _too_few(known, page_kind and form)
    left = [{"name": name, "question": few.get(name, "") + text} for name, text in wanted if name not in known or name in few]
    if not left:
        return []
    if page_kind is None:
        left += [{"name": name, "question": text, "only_when": "this page sells something"} for name, text in SALES_QUESTIONS if name not in known]
    return left + [{"name": name, "question": text, "optional": True} for name, text in OPTIONAL_QUESTIONS
                   if name not in known and (name, page_kind) != ("form_fields", "sales")]

"""What a page needs from its owner before Skill 71 can write it.

The questions are Skill 71's own intake questions (shared-utils/client_intake/question-bank.json) under its own names, kept here
because they are asked where Skill 71 itself is not installed, and worded for an answer that comes in one message. Only a fact the owner confirmed answers one of them, and a
question with no answer is asked: nothing is made up.
"""
from __future__ import annotations

# most pictures one layout shows, by copy form; tests/PAGEWRITER holds these equal to the ten layouts
PICTURES = {"standard": 14, "long-form": 17}
FEWEST_PICTURES = 4  # the writer may show one picture in more than one place

QUESTIONS = (
    ("business_name", "What is your business or brand name, exactly as it should appear on your pages?"),
    ("offer_name", "What is the exact name of your offer, as it should be written on the page?"),
    ("offer_description", "In a sentence or two, what are you offering, and who is it for?"),
    ("audience", "Who is this for? Describe the person who needs it most."),
    ("offer_transformation", "What will be different for someone after they use it?"),
    ("pains", "What are the three biggest problems it solves for them? Short phrases are fine, with a ; between them."),
    ("deliverables", "What does the buyer actually get? List each thing, with a ; between them."),
    ("funnel_shape", "Will buyers choose one offer, a few packages, or levels that build on each other?"),
    ("design_style", "Which look do you want for your pages: A Block, B Circle, or C Hybrid?"),
)
SALES_QUESTIONS = (
    ("price", "What is the price? Give one amount, like $97."),
    ("checkout_url", "What is the web address of the checkout page where people pay?"),
    ("checkout_price", "What price does that checkout page show?"),
)
OPTIONAL_QUESTIONS = (
    ("brand_colors", "What are your brand colors? Send color codes like #1A2B3C, or color names."),
    ("founder_story", "Share any founder context you want the page to use. This one is optional."),
    ("voice", "How do you talk? Give me 2 or 3 words, or paste a paragraph you wrote that sounds like you."),
    ("proof", "Do you have real results, stories or kind words from buyers that we may use? Paste them, or say none yet."),
)
# the same fact under the name the workforce interview gives it (campaign/intake/intake.py INTERVIEW_FACTS)
OTHER_NAMES = {"audience": "audience_profile", "brand_colors": "brand_colour", "voice": "tone_of_writing"}


def picture_question(form):
    return ("page_pictures", f"Send the addresses of your own pictures from your Convert & Flow media library, {FEWEST_PICTURES} at least and "
                             f"{PICTURES[form]} at most, one on each line, each followed by a few words that say what it shows.")


def answers(offer_body):
    """{question name: the owner's confirmed answer} from the stored offer."""
    said = {fact["name"]: fact["value"].strip() for fact in (offer_body or {}).get("facts") or []
            if fact.get("state") == "confirmed" and str(fact.get("value") or "").strip()}
    asked = [name for name, _ in QUESTIONS + SALES_QUESTIONS + OPTIONAL_QUESTIONS] + ["page_pictures"]
    return {name: said.get(name) or said[OTHER_NAMES[name]] for name in asked
            if said.get(name) or said.get(OTHER_NAMES.get(name))}


def missing(known, page_kind, form):
    """The questions the owner still has to answer. With no kind chosen yet (`page_kind` None) a sales page's own are named as such."""
    wanted = QUESTIONS + (SALES_QUESTIONS if page_kind == "sales" else ()) + (picture_question(form),)
    left = [{"name": name, "question": text} for name, text in wanted if name not in known]
    if not left:
        return []
    if page_kind is None:
        left += [{"name": name, "question": text, "only_when": "this page sells something"} for name, text in SALES_QUESTIONS if name not in known]
    return left + [{"name": name, "question": text, "optional": True} for name, text in OPTIONAL_QUESTIONS if name not in known]

"""The writing desk: what stands between the engine and Skill 71's own scripts while a page is written.

    desk.py answers <Skill 71 folder> <run folder>          writing/facts.json -> intake/answers.json, writing/attestation.json
    desk.py brief   <Skill 71 folder> <run folder>          the owner's pictures -> image map, a light copy of each heavy one into
                                                            the same library; writing/copy.md, writing/font-action-plan.md
    desk.py version_b <Skill 71 folder> <run folder> <idea> <reason> [words]   what Version B may change -> writing/version-b.md
    desk.py own_words <Skill 71 folder> <run folder> <file> <idea> <words>   the owner's own new words, in Version B's words file
    desk.py hold    <Skill 71 folder> <run folder> <file>   the last two words of version B's accepted words stay on one line
    desk.py primary <Skill 71 folder> <run folder>          the page's first button is named its main one in the copy manifest, the pale
                                                            pattern its place, and the body typeface's width goes into the font map
    desk.py look    <Skill 71 folder> <run folder> <turn>   what a refused look asks of the writer, or of the owner -> writing/look-repair.json
    desk.py check   <Skill 71 folder> <run folder> <stage>  Skill 71's own checks of the stage, and one trial build of the page

The adapter and the page worker run this as a child process, because it loads Skill 71's own modules; it writes no word of a
page. Exit 0: done. Exit 1: refused, one plain line for each reason.
"""
import hashlib
import html
import http.client
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

try:
    from . import writing
except ImportError:  # run as a child process, this file's own folder is where Python looks
    import writing

HOSTED = re.compile(r"(?:storage\.googleapis\.com/msgsndr|assets\.cdn\.filesafe\.space)/([A-Za-z0-9_-]+)/media/([A-Za-z0-9_.-]+)")
# The form the library gives an owner now. It names no account, so the account's own library is asked whose file it is.
LIBRARY = re.compile(r"files\.leadconnectorhq\.com/file/([A-Za-z0-9]+)/([^\s/?#]+)")
LIBRARY_LIST = "https://services.leadconnectorhq.com/medias/files"
MOST_BYTES = 25_000_000
WRITING = "writing"
SMALL_TEXTS, SHORT_TEXT = f"{WRITING}/small-texts.md", 60  # what the reviewer reads line by line, and how many letters a short text has at most
SHORT_TEXTS_RULE = Path(__file__).resolve().parents[4] / "71-blackceo-signature-page" / "references" / "short-texts-rule.md"  # one copy of the short texts rule, shared with Skill 71's own copy review
CRITERIA = "Criteria the review must score: "  # the page worker reads the names behind these words (funnel-studio engine/host/pageworker/worker.py)
NO_WORDS = ("page_pictures", "checkout_price", "brand_colors", "logo_colors", "logo_picture", "fonts", "form_fields")  # answers that no sentence of the page is made from
PLACEHOLDER_CAPTIONS = frozenset({"image", "photo", "picture", "img", "screenshot", "stock photo", "stock image", "plant styling inspiration"})  # words that say nothing of what a picture shows
PHONE_BODY_PX = 18
# how wide a paragraph can be on a phone of 390 pixels: inside a caption, and on any card (blocks/story/story.css, blocks/offer/offer.css)
PHONE_WIDTH, PHONE_WIDTHS = 308, {"pain-photo-caption": 278}
FEWEST_LETTERS, MOST_LETTERS, LONG_TEXT = 30, 45, 135  # the page check's own on a phone: letters on a line at least and at most, and how long a text is before the least counts
FORM_PAGE = "https://api.leadconnectorhq.com/widget/form/"  # a form of Convert & Flow as every visitor gets it, no sign-in
# That address refuses the name of Python itself (403, error code 1010). The name of ufa/campaign/intake/website.py, which a child process cannot load.
OUR_NAME = "UltimateFunnelBot/1.0 (plain HTTPS request; no browser)"
# "name, email and phone" and "phone number", but not a page's own words about a phone
ASKS_PHONE = re.compile(r"\b(?:name|e-?mail)\b(?:[\s,&]|\b(?:and|or|your|an?|the|first|last|name|e-?mail|address)\b)*\bphone\b(?=\W*$|\s*[.,;:!?)]|\s+(?:and|or|so|number)\b)"
                        r"|\bphone numbers?\b", re.I)
# What a founder letter's claims that code can compare surely against the owner's own story: a length of time, a clock
# time, a weekday or month, and how often. A thought or a feeling the reviewer marks against the owner's own words.
FIRST_PERSON = re.compile(r"\b(?:I|I'm|I've|I'd|I'll|me|my|mine|myself|we|we're|we've|we'd|we'll|us|our|ours|ourselves)\b", re.I)
TIME_SPAN = re.compile(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|"
                       r"eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)[\s-]+(?:[A-Za-z]+[\s-]+)?"
                       r"(years?|months?|weeks?|days?|hours?|minutes?|seconds?|times?)\b", re.I)
CLOCK_TIME = re.compile(r"\b(?:at|by|around|until|till)\s+(?:\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)?|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b", re.I)
WEEKDAY_OR_MONTH = re.compile(r"\b(?:Mondays?|Tuesdays?|Wednesdays?|Thursdays?|Fridays?|Saturdays?|Sundays?|January|February|March|April|June|July|August|September|October|November|December)\b")
EVERY_TIME = re.compile(r"\bevery\s+(?:day|morning|evening|night|week|weekend|month|year|time|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b", re.I)
# a sentence that says what was not so cannot tell a time the owner gave; "no" is left out so "no phone" does not hide a told span
NEGATED = re.compile(r"\b(?:never|not|none|nothing|nobody|nowhere|neither|nor|cannot|without)\b|\b(?:didnt|doesnt|dont|isnt|wasnt|werent|arent|hasnt|havent|hadnt|wouldnt|shouldnt|couldnt|wont|cant)\b|\b\w+['’]t\b", re.I)
NUMBER_WORDS = {**{word: str(number) for number, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())},
    **{word: str(number) for number, word in zip(range(30, 100, 10), "thirty forty fifty sixty seventy eighty ninety".split())}}
TIME_UNITS = {"years": "year", "months": "month", "weeks": "week", "days": "day", "hours": "hour", "minutes": "minute", "seconds": "second", "times": "time"}
SPAN_SECONDS = {"second": 1, "minute": 60, "hour": 3600}  # a length of time compares as its seconds; longer units only as themselves


def plain_words(text):
    """The words of a text with small numbers as digits and time units singular, so 'nine years' and '9-year' compare.
    A length of time becomes one token: one word may stand between its number and unit ('six long years' is six years),
    and seconds, minutes and hours compare in seconds ('two minutes' is '120 seconds')."""
    words = [TIME_UNITS.get(word, word) for word in (NUMBER_WORDS.get(one, one) for one in re.findall(r"[a-z0-9]+", str(text).casefold()))]
    units, out, at = set(TIME_UNITS.values()), [], 0
    while at < len(words):
        end = at + 1 if at + 1 < len(words) and words[at].isdigit() and words[at + 1] in units else None
        if end is None and at + 2 < len(words) and words[at].isdigit() and not words[at + 1].isdigit() and words[at + 2] in units:
            end = at + 2
        if end is not None:
            number, unit = int(words[at]), words[end]
            out.append(("span", number * SPAN_SECONDS[unit], "second") if unit in SPAN_SECONDS else ("span", number, unit))
            at = end + 1
        else:
            out.append(words[at])
            at += 1
    return out


def says_phrase(phrase, owner):
    """True when the words of `phrase` stand together, in order, in a sentence of the owner's own words that does not negate them."""
    want = plain_words(phrase)
    if not want:
        return True
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", str(owner)):
        have = plain_words(sentence)
        if not NEGATED.search(sentence) and any(have[at:at + len(want)] == want for at in range(len(have) - len(want) + 1)):
            return True
    return False


def owner_claim_faults(letter, founder_story):
    """What code can compare surely between the founder letter and the owner's own story: a first-person claim when no
    story was given at all, or a length of time, clock time, weekday, month or 'every ...' the owner never told."""
    said, text = " ".join(str(founder_story or "").split()), " ".join(letter)
    if not said:
        line = next((one.strip() for one in re.split(r"(?<=[.!?])\s+", text) if FIRST_PERSON.search(one)), "")
        return ([f"the owner gave no founder story, so the letter makes no first-person claim: {line[:120]!r}. "
                 "Write it only from what the owner said"] if line else [])
    return [f"the letter says {one!r}, and the owner never told that: {said!r} is the owner's own story. Leave it out, or ask the owner"
            for one in (match.group(0) for pattern in (TIME_SPAN, CLOCK_TIME, WEEKDAY_OR_MONTH, EVERY_TIME) for match in pattern.finditer(text))
            if not says_phrase(one, said)]
ROUND, ROUND_WIDTHS = ("mask-circle", "mask-pill", "mask-arch"), (144, 240, 480, 640)  # how wide a round picture stands on a page, in pixels
# where the page's own large words stand on the picture; hero-type-led's caption holds the small line over the headline only, on a plate of its own
OVER_PICTURE, SMALL_WORDS_ONLY = ("overlay-light", "overlay-dark-scrim", "band-over-texture", "caption-over-photo"), ("hero-type-led",)
# what an order for a picture says when words stand in it: quoted words, or a thing that is there to be read
LETTERING = re.compile(r"[\"\u201c\u201d]|\b(?:words?|letter(?:s|ing)|text|titles?|covers?|logos?|posters?|banners?|signs?|signboards?|labels?|slogans?|headlines?|quotes?"
                       r"|screenshots?|certificates?|flyers?|brochures?|says|written|handwritten|printed)\b", re.I)
APART = 64  # of 255 in red, green or blue: how far a button's color must be from the page behind it
INK = 7  # to 1: the button's own color is the color of the words too only when it is as dark as ink, or a red logo gives red paragraphs
# how many letters the last two words of a line may have together to stay on one line at every place of the phone page: a large headline, the letter's first words, any other text
HEAD_PAIR, LETTER_PAIR, TEXT_PAIR = 12, 16, 20
BUTTON = 24  # and how long a button's words may be there: in the narrowest card a longer one drops its last word to a second line
# What the writer can do about each line of the look (references/visual-standard.json); the lines that are not here are the layout's own.
LOOK_ASKS = {
    "pictures": "Each picture shows what the words beside it say. Give the place another picture, or say in its words what the picture shows.",
    "polish": "No headline leaves one word alone on a line of the phone: make it shorter, or let it end with two short words.",
    "not_a_template": "At least three places hold a detail only this business has: a name, a thing, a moment the owner told. No sentence that any other page could hold.",
    "promise_in_five_seconds": "The first headline and the line under it say what people get, who it is for and why it matters to them.",
    "first_button": "The first button names what the visitor gets, never only Submit, Learn more or Join.",
    "path_down": "The last sentence of each section makes the reader want the next one, most of all in the long sections that have no button.",
    "offer_clear": "Section 7 says all of the offer in one place: each thing by its plain name first, then what it does for the reader.",
    "doubts_answered": "Write the line under every button new. Each is one finished sentence that answers another doubt the reader has at that place, with one of the owner's facts.",
    "form_short_safe": "The sign-up popup's heading and its one line (copy/copy-manifest.json parts.popup, word for word in copy/public-copy.md) tell the reader what happens with the email and phone the form asks for and how what they asked for arrives, in a visitor's words and only from what the owner told.",
    "phone_design": "Shorter headlines and paragraphs of at most two or three short sentences.",
    "ad_match": "The first section holds the ad's promise word for word.",
    "one_action": "Nothing on the page asks for another step, names another offer or gives another address.",
}
_CUT = " Where the words stand inside a picture (too small, or cut at its edge), give that place another picture."
FAIL_ASKS = {  # the automatic fails that words or another picture can end
    "garbled_word": "Write the words it means again, spelled right." + _CUT,
    "private_labels_showing": "Write the words it means again, with no note for the team.",
    "unreadable_text": "Make the page's own words that it means shorter and plainer." + _CUT,
}
# a typeface set that only stands in while the words are tried, before the font stage has chosen the page's own
TRIAL_FONTS = {"display": "Playfair Display", "body": "Source Sans 3", "accent": "Jost"}
# what the font map says of itself on every page: never the writer's to choose
FONT_MAP = {"artifact": "font-map", "stage": "font-action-plan", "fonts_source": "derived",
            "font_reviewer": "the visual-mockup stage's independent bible reviewer"}


class Stop(Exception):
    """One reason, or a list of them, said plainly."""

    def __init__(self, *lines):
        super().__init__("; ".join(lines))
        self.lines = lines


class SameAddress(urllib.request.HTTPRedirectHandler):
    """The account's key goes to the address it is for: an answer that sends it on to another is refused."""

    def redirect_request(self, *_):
        return None


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def own_name(item, field):
    """What a visitor reads at a field of a form: its own label, else the name it is sent under."""
    said = [*re.findall(r"<label\b[^>]*>(.*?)</label>", item, re.S),
            *(value for kind in ("aria-label", "placeholder", "name") for value in re.findall(rf"\s{kind}=\"([^\"]+)\"", field))]
    plain = (" ".join(html.unescape(re.sub(r"<[^>]+>", " ", one)).split()).strip(" *") for one in said)
    return next(filter(None, plain), "a field without a name")


def form_asks(page):
    """The names of what a form of Convert & Flow asks a visitor for, read from its public page: a hidden item is marked d-none, and a box
    to agree to something is no question."""
    asked = set()
    for item in re.split(r"(?=<div id=\"el_)", page)[1:]:
        if re.search(r"\bd-none\b", re.split(r"<(?:input|select|textarea)\b", item)[0]):
            continue
        shown = re.findall(r"<(?:input|select|textarea)\b(?![^>]*\btype=\"hidden\")[^>]*>", item)
        known = {name for one in shown for name in re.findall(r"\bdata-q=\"([^\"]+)\"", one)}
        # A file to send, for one, has no data-q: what the visitor reads there is its name.
        asked.update(known or {own_name(item, one) for one in shown})
    asked -= {"terms_and_conditions"}
    return asked - {"full_name"} | ({"first_name", "last_name"} if "full_name" in asked else set())


def form_name(page):
    """The name the owner gave a form, or None. Its public page holds it in one list of values, where every thing says at which places its own stand."""
    held = re.search(r"<script\b[^>]*\bid=\"__NUXT_DATA__\"[^>]*>(.*?)</script>", page, re.S)
    try:
        values = json.loads(held[1])
        return " ".join(values[next(one["name"] for one in values if isinstance(one, dict) and {"form", "locationId", "name"} <= one.keys())].split()) or None
    except (TypeError, ValueError, StopIteration, IndexError, AttributeError):
        return None


def in_words(text):
    """The words of a text without its marks and markers: how a sentence is compared between files that write it differently."""
    return " ".join(re.findall(r"[^\W_]+", re.sub(r"\]\([^)\s]*\)", "] ", text).casefold()))


def held_together(value, most=TEXT_PAIR):
    """The last two words of every text in `value` with a space that does not break, where the two are short enough for the narrowest place."""
    if isinstance(value, dict):
        return {name: held_together(one, HEAD_PAIR if name in ("headline", "title", "claim", "form_headline") else most) for name, one in value.items()}
    if isinstance(value, list):
        return [held_together(one, most) for one in value]
    if not isinstance(value, str):
        return value
    words = " ".join(value.split()).split(" ")
    return " ".join(words[:-2] + ["\u00a0".join(words[-2:])]) if len(words) > 2 and len("".join(words[-2:])) < most else " ".join(words)


class Desk:
    def __init__(self, skill, run_dir):
        self.skill, self.run = Path(skill).resolve(), Path(run_dir).resolve()
        self.shared = self.skill.parent / "shared-utils"
        for folder in (self.shared, self.shared / "signature_launch", self.shared / "signature_launch" / "design", self.skill / "scripts"):
            sys.path.insert(0, str(folder))
        self.facts = read(self.run / WRITING / "facts.json")
        self.files = {}  # the owner's pictures by their id, once pictures() has read them
        said = self.facts.get("answers") or {}
        for name in ("proof", "promise", "founder_name"):
            if in_words(said.get(name) or "") in writing.NO_PROOF:
                said.pop(name)  # "none yet" is no proof and no name: from here on it is a question the owner left open

    # ---- the owner's stored answers become Skill 71's intake --------------------------------------------------------
    def answers(self):
        from client_intake import engine as intake

        said, sales = dict(self.facts["answers"]), self.facts["page_kind"] == "sales"
        # Every value here is one the owner confirmed word for word, so the intake's proof of it is the kept fact itself.
        intake.TRANSCRIPT_LOOKUP = lambda ref: {"role": "client", "text": "yes" if ref == "owner:yes" else said.get(ref.partition(":")[2])}
        doc = intake.new_doc("page", run_id=self.facts["run_id"], page_kind=self.facts["page_kind"])
        bank = {q["id"] for q in intake.load_bank()["questions"]}
        stopped = []
        for name, value in said.items():
            if name not in bank or name == "brand_colors" or (name == "price" and not sales) or (name == "fonts" and re.match(r"(no|none|not)\b", value, re.I)):
                continue
            kept = intake.record(doc, name, value, source_message_ref=f"fact:{name}")
            if kept.get("action") == "confirm_price":
                kept = intake.record(doc, "price", "yes", source_message_ref="owner:yes")
            if not kept.get("ok"):
                stopped.append(f"The answer to {name.replace('_', ' ')} cannot be used yet: {kept.get('message') or intake.question(name)['text']}")
        if sales:
            price, asked = intake._parse_money(said["price"])
            shown, asked_too = intake._parse_money(said["checkout_price"])
            if not price or not shown:
                raise Stop(*stopped, asked or asked_too)
            if price != shown:
                raise Stop(f"You said the price is {said['price']}, but that the checkout page shows {said['checkout_price']}. They must be the same.")
            if not re.match(r"https://[^\s/]+\.[^\s]+$", said["checkout_url"]):
                raise Stop("The address of the checkout page must be one full address that starts with https://.")
            import assemble

            if assemble.cp.is_test_address(said["checkout_url"]):
                raise Stop("The address of the checkout page is a test address (example.com or the like), not a real checkout page. "
                           "Use the real address of your checkout page.")
            amount = price["amount_minor"] / 100
            amount = int(amount) if amount == int(amount) else amount
            write(self.run / WRITING / "attestation.json", {"url": said["checkout_url"], "attested_by": "the owner", "product": said["offer_name"],
                                                            "price": {"amount": amount, "currency": price["currency"]}})
        self.logo_colours()
        kept = self.brand_colours(intake, doc)
        if kept:
            stopped.append(kept)
        fonts = (intake.get(doc, "fonts") or {}).get("value") or {}
        for family in sorted({fonts["display"], fonts["body"]}) if fonts.get("mode") == "given" else ():
            try:
                urllib.request.urlopen("https://fonts.googleapis.com/css2?family=" + urllib.parse.quote_plus(family), timeout=60).close()
            except OSError as why:
                stopped.append(f"I could not get your font {family} from Google Fonts ({type(why).__name__}), and a page can only use one from there. "
                               "Name another, or say none yet and I choose the fonts for you.")
        if stopped:
            raise Stop(*stopped)
        intake.finalize(doc)
        if not sales:
            self.form_fields()
        doc["pictures_short"] = self.pictures_short()
        (self.run / "intake").mkdir(exist_ok=True)
        intake.save(doc, self.run / "intake" / "answers.json")

    def chosen(self):
        """The fields the owner wants the form to ask for, or all four when nothing was said."""
        try:
            return writing.form_fields(self.facts["answers"].get("form_fields"))
        except ValueError as why:
            raise Stop(str(why)) from None

    def asked(self):
        """The fields the page's form asks for: the ones read from the account's own form, or what the owner chose while there is none."""
        kept = self.run / "launch" / "popup-config.json"
        held = read(kept) if self.facts.get("form_id") and kept.is_file() else {}
        return held.get("asks") or held.get("fields") or self.chosen()

    def form_fields(self):
        """What the page says of its form. The account's own form opens over the page's, so it is always read before a word is written, and what it
        asks for is what the words name. When the owner chose the fields, that form must ask for the same."""
        fields, chosen, asks = self.chosen(), bool(self.facts["answers"].get("form_fields")), None
        if self.facts.get("form_id"):
            asks = self.form_read(fields, chosen)
            fields = [one for one in asks if one in writing.FORM_FIELDS]  # the page's own form has these four and no other
        write(self.run / "launch" / "popup-config.json", {
            "fields": fields, **({"asks": asks} if asks and asks != fields else {}),
            **({"consent": writing.consent_line(fields)} if chosen or set(fields) != {*writing.FORM_FIELDS} else {})})

    def form_read(self, fields, chosen):
        """The names of what the account's own form asks for, in the order the page's words use; stops when that cannot be known or used."""
        page, told = "", "it sent another page"
        address = FORM_PAGE + urllib.parse.quote(self.facts["form_id"], safe="")
        try:
            with urllib.request.urlopen(urllib.request.Request(address, headers={"User-Agent": OUR_NAME}), timeout=60) as answer:
                page = answer.read(MOST_BYTES).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as why:
            if why.code in (400, 404):
                raise Stop(f"The sign-up form you named is not in Convert & Flow: its page answers {why.code}. Name a form that is in your account, "
                           "then ask for this page again.") from None
            told = f"it answered {why.code}"
        except (OSError, http.client.HTTPException):
            told = "no full answer came"
        if "form-builder--" not in page:  # stands in the page of every form, an empty one too
            raise Stop(f"Convert & Flow did not show me the sign-up form you named ({told}), so I cannot tell what it asks for. Open {address} in your "
                       "browser. If you see the form there, ask for this page again in a few minutes. If you do not, name another form.")
        shown, name = form_asks(page), form_name(page)
        form = f'sign-up form "{name}"' if name else "sign-up form"  # the number of a form says nothing to its owner
        if not shown and not re.search(r"<(?:input|select|textarea)\b", page):
            raise Stop(f"Your {form} has no fields yet, so nobody can fill it in. Add {writing.in_words(fields)} to it in Convert & Flow "
                       "and save it, or name another form. Then ask for this page again.")
        asks = [one for one in (*writing.FORM_FIELDS, *sorted(shown - {*writing.FORM_FIELDS})) if one in shown]
        if chosen and shown != set(fields):
            raise Stop(f"You said the sign-up form asks for {writing.in_words(fields)}, but your {form} asks for "
                       f"{writing.named(asks) or 'nothing I can read'}. Change that form, name another one, or say which of these the form may ask for.")
        if "email" not in shown:  # the page's own form cannot be made without it
            raise Stop(f"Your {form} asks for {writing.named(asks) or 'nothing I can read'}, and it has to ask for an email address too. Add one "
                       "to it in Convert & Flow and save it, or name another form. Then ask for this page again.")
        return asks

    # ---- the layout this page gets, and the owner's pictures ------------------------------------------------------------
    def logo_colours(self):
        """The darkest and the lightest colour of the client's logo, the two the brand file holds: only what the client gave."""
        from client_intake import palette_help

        said = self.facts["answers"].get("logo_colors") or ""
        given = sorted(palette_help.parse_colors(said)["colors"], key=palette_help.luminance)
        if not given:
            raise Stop("I need the colors of your logo before this page can be made"
                       + (f", and I could not read any from this: {said[:80]}. " if said else ". ") + "Send them as color codes, like #1A2B3C and #FFFFFF.")
        return {"black": given[0], "white": given[-1]}

    def brand_colours(self, intake, doc):
        """The client's colors in the places the page has for them, kept in the intake; what is wrong with the answer, when it cannot be used.

        The brand file calls the place of the buttons, tiles and rules `primary`; `secondary` and `accent` only hold what is left of the
        client's colors, and the page's builder paints with neither, so a client without one gets none."""
        from client_intake import palette_help

        said = self.facts["answers"]
        logo, told = said["logo_colors"], said.get("brand_colors") or ""
        if not told or re.match(r"(no|none|not|same)\b", told, re.I):
            told = logo
        kept = intake.record(doc, "brand_colors", told, source_message_ref="fact:brand_colors")
        if not kept.get("ok"):
            return f"The answer to brand colors cannot be used yet: {kept.get('message') or intake.question('brand_colors')['text']}"
        brand, chosen = palette_help.parse_colors(told), None
        given = brand["colors"]
        for given in (given, [*given, *(one for one in palette_help.parse_colors(logo)["colors"] if one not in given)]):
            chosen = len(given) > 1 and self.places(given, brand["roles"])
            if chosen:
                break
        else:
            again = f"What is one more color of your logo? Send it together with the ones I have, like {given[0]} and #1A2B3C."
            if len(given) == 1:
                raise Stop(f"I have only one color of yours, {given[0]}, and this page needs two at least. White or black counts when it is "
                           f"in your logo. {again}")
            raise Stop(f"None of your colors ({', '.join(given)}) can be seen as a button on the page. {again}")
        intake._set(doc, "brand_colors", given, "provided", "client")
        for role, colour in chosen.items():
            own = colour in given
            intake._set(doc, f"brand_{role}", [colour] if role == "background" else colour, "provided" if own else "suggested",
                        "client" if own else "contrast rule", None if own else "None of the client's own colors can be read there.")

    @staticmethod
    def places(given, roles):
        """{primary, text, background}: the client's own colors wherever they can be read; for the words and the page behind them black or
        white where none can. None when no color of theirs can be a button."""
        import assemble

        tokens, black, white = assemble.tokens, "#000000", "#FFFFFF"
        contrast, need = tokens.contrast, tokens._load_spec()["contrast"]["body"]
        rgb = lambda one: [int(one[n:n + 2], 16) for n in (1, 3, 5)]  # noqa: E731
        apart = lambda one, other: max(abs(a - b) for a, b in zip(rgb(one), rgb(other))) >= APART  # noqa: E731
        pale = sorted((one for one in given if not apart(one, white)), key=tokens._luminance, reverse=True)
        for mains in [one for one in (roles.get("primary"),) if one], given:
            for page in [*roles.get("background", [])[:1], *pale[:1], white]:
                words = sorted(given, key=lambda one: contrast(one, page), reverse=True)
                for text in [*filter(None, [roles.get("text")]), *words, black, white]:
                    if contrast(text, page) < need:
                        continue
                    for main in sorted(mains, key=lambda one: one in (text, page)):  # a color with no other place yet goes first
                        if main == text != roles.get("text") and contrast(text, page) < INK:
                            continue
                        if apart(main, page) and max(contrast(main, text), contrast(main, page)) >= need:
                            return {"primary": main, "text": text, "background": page}
        return None

    def brand(self):
        """The run's own brand file says what Skill 71 asks it to say of a page made only from the owner's photos."""
        import assemble

        intake = read(self.run / "intake.json")
        brand = read(self.run / intake["brand_file"])
        brand["logo_only_colors"] = self.logo_colours()
        limits = brand.setdefault("layout_thresholds", {})
        limits["card_grid_allowlist"] = sorted({*(limits.get("card_grid_allowlist") or ()), *assemble.CARD_GRID_ALLOWLIST})
        write(self.run / intake["brand_file"], brand)

    def pictures_short(self):
        """{layout: how many pictures more it shows than the owner sent}; Skill 71 chooses the page's layout from those that lack the fewest."""
        import assemble

        sent = len(set(re.findall(r"https?://\S+", self.facts["answers"].get("page_pictures") or "")))
        places = {one["id"]: self.picture_places(self.rows(assemble, one, self.facts["form"])) for one in assemble.recipes.load()["layouts"]}
        return {name: count - sent for name, count in places.items() if count > sent}

    def layout(self):
        import assemble

        intake = read(self.run / "intake.json")
        brand, merged = read(self.run / intake["brand_file"]), {**read(self.run / intake["answers_file"]), **intake}
        direction = assemble.art_direction.choose(brand, merged)[0]
        chosen = assemble.recipes.choose(brand, merged, direction, merged.get("last_layout"))[0]
        return assemble, intake, chosen, self.rows(assemble, chosen, intake["copy_version"])

    @staticmethod
    def rows(assemble, layout, form):
        rows = []
        for row in layout["forms"][form]:
            spec = assemble.GROUPS[assemble.GROUP_OF[row["block"]]].BLOCKS[row["block"]]
            shown = {name: rule for name, rule in spec["pictures"].items() if rule["required"] or rule["treatment"] == row.get("treatment")}
            # The pale pattern of a light field is drawn by the page's builder: nobody is asked for a picture of it.
            drawn = [name for name, rule in shown.items() if rule["treatment"] == "band-light-field"]
            rows.append({"section": row["section"], "block": row["block"], "drawing": spec["drawing"], "copy": spec["copy"],
                         "pictures": {name: rule for name, rule in shown.items() if name not in drawn}, "drawn": drawn})
        return rows

    def own_picture(self, given):
        """The picture's address with this account's id in it, or None when the file is not in the account's own library."""
        account, hosted, listed = self.facts["location_id"], HOSTED.search(given), LIBRARY.search(given)
        if not hosted and listed:
            hosted = HOSTED.fullmatch(f"storage.googleapis.com/msgsndr/{self.library_path(*listed.groups())}")
        return f"https://storage.googleapis.com/msgsndr/{account}/media/{hosted.group(2)}" if hosted and hosted.group(1) == account else None

    def library_path(self, file_id, name):
        """Where the account's own library keeps this file (`<account>/media/<file>`), or None when it does not hold it."""
        # A search by name also looks in the library's folders. The address spells a name in its own way, so its longest whole word is asked for.
        word = max(re.findall(r"[^\W_]+", urllib.parse.unquote(name).rpartition(".")[0] or name), key=len, default="")
        return self.in_library(word, lambda one: one.get("_id") == file_id)

    def key(self):
        key = os.environ.get("GOHIGHLEVEL_API_KEY", "").strip()
        if not key:
            raise Stop("I cannot look in your media library, because the key of your Convert & Flow account is not here. Link Convert & Flow again.")
        return key

    def in_library(self, word, wanted):
        """Where the account's own library keeps the first file found under this word that is `wanted`, or None."""
        key, account, offset, more = self.key(), self.facts["location_id"], 0, True
        while more:
            asked = urllib.parse.urlencode({"altType": "location", "altId": account, "type": "file", "limit": 1000, "offset": offset, "query": word})
            try:
                with urllib.request.build_opener(SameAddress).open(urllib.request.Request(f"{LIBRARY_LIST}?{asked}", headers={
                        "Authorization": f"Bearer {key}", "Version": "2021-07-28", "Accept": "application/json", "User-Agent": "Mozilla/5.0"}),
                        timeout=60) as answer:
                    files = json.load(answer)["files"]
            except (OSError, ValueError, KeyError) as why:
                raise Stop(f"Your Convert & Flow media library could not be read ({type(why).__name__}), so I cannot tell whether your pictures "
                           "are in it. Ask for this page again.") from None
            for one in files:
                if wanted(one) and one.get("altId") == account and one.get("bucketName") == "msgsndr" and not one.get("deleted"):
                    return one.get("path")
            offset, more = offset + len(files), len(files) == 1000
        return None

    def light_copy(self, data):
        """The address of a copy of this picture that is light enough for any place of a page, kept in the account's own library.
        It is named after the picture, so the next page finds it there."""
        import web_images
        from PIL import Image, ImageOps

        name, account = f"light-{hashlib.sha256(data).hexdigest()[:24]}", self.facts["location_id"]
        kept = self.in_library(name.partition("-")[2], lambda one: str(one.get("name")).startswith(name))
        if kept:
            return self.own_picture(f"https://storage.googleapis.com/msgsndr/{kept}")
        with Image.open(io.BytesIO(data)) as opened:
            picture = ImageOps.exif_transpose(opened)  # a phone keeps which way is up beside the picture
            picture = picture.convert("RGBA" if picture.mode in ("RGBA", "LA", "PA") or "transparency" in picture.info else "RGB")
        form = web_images.SMALL if web_images.can_write_small() else "PNG" if picture.mode == "RGBA" else "JPEG"
        width = web_images.wanted_size({}, "desktop", picture.size)[0]
        copy = web_images.fit(picture, (0, 0, *picture.size), width, [form], web_images.LIMITS["other"], None, "light")[form]
        sys.path.insert(0, str(self.skill.parent / "06-ghl-install-pages" / "tools"))
        import ghl_media

        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / f"{name}.{web_images.EXTENSION[form]}"
            file.write_bytes(copy)
            body, content = ghl_media._multipart_encode({"locationId": account, "name": file.name, "hosted": "false"}, "file", str(file))
        with urllib.request.build_opener(SameAddress).open(urllib.request.Request(
                f"{LIBRARY_LIST.rpartition('/')[0]}/upload-file", data=body, method="POST", headers={
                    "Authorization": f"Bearer {self.key()}", "Version": "2021-07-28", "Content-Type": content, "User-Agent": "Mozilla/5.0"}),
                timeout=120) as answer:
            return self.own_picture(json.load(answer)["url"])

    @staticmethod
    def opened(address, called):
        from PIL import Image

        try:
            with urllib.request.urlopen(address, timeout=60) as answer:
                data = answer.read(MOST_BYTES + 1)
            return data, Image.open(io.BytesIO(data)).size
        except (OSError, ValueError, Image.DecompressionBombError) as why:
            raise Stop(f"{called} could not be opened in your media library: {type(why).__name__}.") from None

    @staticmethod
    def picture_places(rows):
        """How many pictures this page shows."""
        return sum(3 if rule.get("per_entry") else 1 for row in rows for rule in row["pictures"].values())

    def pictures(self, places=0):
        import web_images

        found, stopped = [], []
        for line in re.split(r"\n+|(?<=\S)\s+(?=https?://)", self.facts["answers"]["page_pictures"].strip()):
            address = re.search(r"https?://\S+", line)
            if not address:
                continue
            words = re.sub(r"\s+", " ", line.replace(address.group(0), " ")).strip(" -:|,;")
            own = self.own_picture(address.group(0))
            if not own:
                stopped.append(f"This picture is not in your own Convert & Flow media library: {address.group(0)[:120]}")
            elif not words:
                stopped.append(f"Say in a few words what this picture shows: {address.group(0)[:120]}")
            else:
                found.append((own, words[:200]))
        if stopped:
            raise Stop(*stopped)
        seen = {}
        for address, words in found:
            key = re.sub(r"\s+", " ", words).strip().casefold()
            if key in seen and seen[key] != address:
                raise Stop("Two different pictures are captioned the same: %r. Say in a few words what each picture really shows." % key)
            seen.setdefault(key, address)
            if key in PLACEHOLDER_CAPTIONS or re.search(r"\b\w+\.(?:jpe?g|png|webp|gif)\b", words, re.I) or not any(one.isalpha() for one in words):
                raise Stop("Say in a few words what this picture really shows, not a file name or a placeholder: %r" % words[:60])
        sent, wanted = len({address for address, _ in found}), max(places, self.facts["fewest_pictures"])
        if sent < wanted:
            raise Stop(f"This page has {wanted} places for a picture and shows none twice, and you sent {sent} different ones. Send {wanted - sent} more "
                       "from your Convert & Flow media library, each with a few words that say what it shows.")
        logo = self.facts["answers"].get("logo_picture")
        if logo:
            own = self.own_picture(logo)
            if not own:
                raise Stop(f"Your logo is not in your own Convert & Flow media library: {logo[:120]}")
            found.append((own, f"{self.facts['answers']['business_name']} logo"))
        entries = []
        for number, (address, words) in enumerate(found, 1):
            called = f"Picture {number} ({words[:60]})"
            data, (width, height) = self.opened(address, called)
            if len(data) > MOST_BYTES:
                raise Stop(f"{called} is too big for a page. Use one under 25 megabytes.")
            if len(data) > web_images.LIMITS["other"]:  # the page's own check allows no more, except at the top of the page
                try:
                    address, why = self.light_copy(data), "it is not in your library yet"
                except (OSError, ValueError, KeyError, web_images.Refusal) as stop:
                    address, why = None, f"{type(stop).__name__}: {stop}".partition(";")[0][:120]
                if not address:
                    raise Stop(f"{called} is {len(data) // 1000:,} KB, too heavy for a page, and I could not put a lighter copy in your media library "
                               f"({why}). Ask for this page again, or use a picture under {web_images.LIMITS['other'] // 1000} KB.")
                data, (width, height) = self.opened(address, called)
            self.files[f"IMG-{number:03d}"] = data
            entries.append({"id": f"IMG-{number:03d}", "alt_text": words, "ghl_media_url": address,
                            "sha256": hashlib.sha256(data).hexdigest(), "width": width, "height": height})
        logos = [{**entries.pop(), "id": "LOGO-1"}] if logo else []
        if logo:
            self.files.popitem()
        write(self.run / "image-map-upload" / "image-map.json", {"images": entries, "brand_assets": logos})
        return entries

    def empty_when_round(self, assemble, intake, chosen, rows):
        """{"<section> <slot>": the ids of the pictures that a round place would show as nothing}, by the page check's own test: the middle of
        such a picture is as light, or as dark, as the page behind it. A place that most pictures would fail names none: the page check decides."""
        from PIL import Image, ImageDraw, ImageOps

        places = [(row, slot, rule) for row in rows for slot, rule in row["pictures"].items() if rule.get("treatment") in ROUND]
        if not places:
            return {}
        colours = assemble.tokens.resolve_tokens(read(self.run / intake["brand_file"]))["colors"]
        grounds = {row["section"]: row.get("ground") for row in chosen["forms"][intake["copy_version"]]}
        behind = {row["section"]: assemble.composition._hex_rgb(colours.get(grounds[row["section"]])) for row, _slot, _rule in places}

        def shows(picture, ground, shape, width):
            size = (width, width if shape == "circle" else max(24, round(width * picture.height / picture.width)))
            page, cut = Image.new("RGBA", size, ground), Image.new("L", size, 0)
            round_corners = (True, True, shape != "arch", shape != "arch")
            ImageDraw.Draw(cut).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), min(size) // 2, fill=255, corners=round_corners)
            page.paste(Image.alpha_composite(page, ImageOps.fit(picture, size)), mask=cut)
            return assemble.composition.corner_test(page.convert("RGB"), ground, shape)[0]

        empty = {}
        for name, data in self.files.items():
            with Image.open(io.BytesIO(data)) as opened:
                picture = ImageOps.exif_transpose(opened).convert("RGBA")
            picture.thumbnail((1600, 1600))
            for row, slot, rule in places:
                ground = behind[row["section"]]
                if ground and not all(shows(picture, ground, rule["treatment"].partition("-")[2], width) for width in ROUND_WIDTHS):
                    empty.setdefault(f"{row['section']} {slot}", []).append(name)
        round_ones = sum(3 if rule.get("per_entry") else 1 for _row, _slot, rule in places)
        return {place: names for place, names in empty.items() if len(self.files) - len(names) >= round_ones}

    def behind_words(self, rows, images):
        """{"<section> <slot>": the ids of the pictures that hold words of their own}, for each place where the page's large words stand on the
        picture: two texts in one place, and neither is read. The picture's own order says it. As for a round place, none are named when too
        few others are left."""
        offer = in_words((self.facts.get("answers") or {}).get("offer_name") or "")
        held = [one["id"] for one in images if LETTERING.search(one.get("alt_text") or "")
                or (offer and f" {offer} " in f" {in_words(one.get('alt_text') or '')} ")]
        slots = [(row, slot, rule) for row in rows for slot, rule in row["pictures"].items()]
        places = [f"{row['section']} {slot}" for row, slot, rule in slots if rule.get("treatment") in OVER_PICTURE and row["block"] not in SMALL_WORDS_ONLY]
        round_ones = sum(3 if rule.get("per_entry") else 1 for _row, _slot, rule in slots if rule.get("treatment") in ROUND)
        return dict.fromkeys(places, held) if held and len(images) - len(held) >= len(places) + round_ones else {}

    # ---- the brief the writer and the reviewer both read ----------------------------------------------------------------
    def brief(self):
        self.brand()
        (self.run / SMALL_TEXTS).unlink(missing_ok=True)  # another page's: all pages of a campaign share this folder
        assemble, intake, chosen, rows = self.layout()
        pictures, form = self.pictures(self.picture_places(rows)), intake["copy_version"]
        empty = self.empty_when_round(assemble, intake, chosen, rows)
        write(self.run / WRITING / "empty-when-round.json", empty)
        references = self.skill / "references"
        spec = read(references / "copy-specs" / f"{form}-v6.json")
        settled, handoff = self.settled(assemble, intake, rows)
        sales, link = handoff == "external_link", settled["cta_destination"]
        temperature, offer = intake.get("traffic_temperature"), self.facts["answers"]["offer_name"]
        buttons = spec["cta_map"]["required_in_sections"]
        said = {name: value for name, value in self.facts["answers"].items() if name not in NO_WORDS}
        limits = [{"section": s["id"], "name": s["framework_name"], "job": s.get("job"),
                   "limits": [{k: v for k, v in one.items() if k in ("kind", "min", "max", "unit", "scope")} for one in s.get("limits", [])]}
                  for s in spec["sections"]]
        manifest = {
            **settled, "title": "<the page's title for a browser tab>",
            "ctas": [{"section": one, "label": "<the button's words>", "handoff_type": handoff} for one in buttons],
            "copy": {"<section>": {"<block>": "<words, as the layout below asks for them>"}},
            "pictures": {row["section"]: {slot: ["<picture id>"] * 3 if rule.get("per_entry") else "<picture id>"
                                          for slot, rule in row["pictures"].items()} for row in rows if row["pictures"]},
            "parts": {"closing": {"headline": "<one last invitation>"}, "footer": {"name": said["business_name"]},
                      **({} if sales else {"popup": {"heading": "<the sign-up popup's heading>",
                                                     "line": "<one whole sentence about the email, phone and how what they asked for arrives>"}})}}
        write(self.run / WRITING / "copy.md", "\n\n".join([
            "# This page",
            f"One {'sales page' if sales else 'sign-up page'} in the {form} form. Visitors arrive {temperature}. "
            + (f"It repeats the ad's own promise word for word: {self.facts['ad_promise']}" if self.facts.get("ad_promise") else ""),
            "## What the owner said (the only facts there are)",
            json.dumps(said, indent=2, ensure_ascii=False),
            *([f"The owner's promise stands on the page word for word, whole and in one text, in the first section where it fits: \"{said['promise']}\" It is the "
               "owner's own sentence, so the reviewer finds no fault with its wording."] if said.get("promise") else []),
            "Claim nothing the owner did not say: no thought, habit, feeling, result, number, guarantee, deadline, quote, name, day or event. "
            + ("" if said.get("proof") else "No proof was given, so the page shows none. ")
            + (f"The letter in section 12 speaks in the first person and is signed with the founder's own name, {said['founder_name']}, and no other. "
               if said.get("founder_name") else "The owner gave no name of the founder: the letter is signed with the business's name, and no name, title or "
               "story is made up for anybody. ")
            + ("" if said.get("founder_story") else "No founder story was given, so the letter speaks only from the answers above and invents no scene. ")
            + "What the owner did not give is left out, and no line says so: never write `[MISSING INPUT ...]`, 'not supplied' or any other "
            "stand-in in a file, whatever a guide below says.",
            *([] if sales else ["The sign-up popup has a heading and one line of its own: they stand in `parts.popup` of copy/copy-manifest.json and word for word "
               "in copy/public-copy.md. The heading names what the reader gets; the line says in one whole sentence, from what the owner said and nothing "
               "else, what happens with the email and phone the form asks for and how what they asked for arrives (the owner's answer is under "
               "`form_reassurance` above). Where the owner told nothing of it, the line leaves it out."]),
            "## The sections, their work and their limits",
            json.dumps(limits, indent=1, ensure_ascii=False),
            "## copy/internal-manuscript.md",
            "Every section in the order above, each under its own heading `## Section <id>: <name>`. "
            f"Sections {', '.join(buttons)}, and no other, each end with one button: `**[CTA BUTTON: <words>]**` and under it "
            "`[CTA MICROCOPY: <one short line>]`. Section 12 is the founder's letter, its six parts under `### Part <n>: <label>`: "
            + "; ".join(f"{part['n']} {part['label']}" for part in spec["founder_letter"]["parts"])
            + f". The first section and part 5 of the letter name the offer exactly: {offer}. "
            f"Parts 1 and 6 of the letter are shown large: every paragraph of them stays under {LONG_TEXT} characters. The line under a button has at most "
            f"{MOST_LETTERS} characters with its spaces: say a smaller thing in it rather than leave words out. Count the words and characters before you answer.",
            self.graded(sales),
            self.finished(sales),
            self.criteria(form),
            "The manuscript, the public copy and the manifest hold the same sentences, word for word, and as many steps and items: what one has, all have. "
            "Only the closing headline, the sign-up popup's heading and line, and the footer's name are not in the manuscript.",
            "## copy/public-copy.md",
            "The same public words without a section heading, a part heading, a CTA marker or any note. One text on each paragraph, in page order: "
            "an item's title and its text are two paragraphs, never `<title>: <text>` on one line. "
            f"every line the copy manifest uses stands here word for word. Each button is `[<its words>]({link})` on its own line, its short line under it. "
            "A numbered step is `1. <text>`, and its `number` in the manifest is then `1.`. The closing headline, the sign-up popup's heading and line (on a "
            "sign-up page) and the footer's name stand at the end, in that order."
            + (f" One whole sentence outside section 1 names {offer}." if temperature in ("warm", "hot") else ""),
            "## copy/copy-manifest.json",
            "Exactly these keys, every <...> filled in. Every sentence in `copy` and `parts` is a whole sentence of copy/public-copy.md. "
            "A section with a `cta` block gets no words for it here: the button's words stand once, in `ctas`.",
            json.dumps(manifest, indent=1, ensure_ascii=False),
            f"## The layout ({chosen['id']})",
            "What each section can show. kind text is one string; paragraphs is a list of strings; items is a list of objects with these fields, "
            "at least `min` and at most `max` of them. Every section with items also gets a headline that says what the list is. A section given no headline shows its first paragraph as one, so that paragraph stays "
            f"under {LONG_TEXT} characters. A picture slot marked per_entry takes one picture for each item: give exactly three such items.",
            json.dumps([{**{k: v for k, v in row.items() if k != "drawn"}, "copy": {k: v for k, v in row["copy"].items() if v["kind"] != "button"}}
                        for row in rows], indent=1, ensure_ascii=False),
            "## The owner's pictures",
            "Choose for each slot the picture whose words fit it, and write the words beside it so that the picture shows what they say. No picture "
            "stands on the page twice. Never use one of a person who is not the founder as the founder's portrait when another is given. A slot's name says only where it "
            "is: when none of these pictures shows the founder, a slot named portrait takes another one that fits the words beside it, and that is no fault.",
            "\n".join(f"- {one['id']}: {one['alt_text']} ({one['width']} x {one['height']})" for one in pictures)
            + "".join(f"\n- Section {place.replace(' ', ', slot ')} is round and never takes {', '.join(names)}: the middle of the picture has the color of the "
                      "page, so the place would look empty." for place, names in empty.items())
            + "".join(f"\n- Section {place.replace(' ', ', slot ')} has the page's own words on the picture and never takes {', '.join(names)}: words stand in that "
                      "picture already." for place, names in self.behind_words(rows, pictures).items())
            + "\n- Where words stand on the picture, choose the one with the least to read in it: a person, a place or a thing, before a page, a list or a screen.",
            "## Read", f"- {SMALL_TEXTS}\n" + "\n".join(f"- references/{name}" for name in (
                "BlackCEO-Page-Brand-Law.md", f"copy-specs/{form}-v6.json", f"copy-specs/{form}-emotional-quality.md",
                f"BlackCEO-Signature-Landing-Page-{'Standard' if form == 'standard' else 'Long-Form'}-v6.md"))]) + "\n")
        brand = read(self.run / intake["brand_file"])
        write(self.run / WRITING / "font-action-plan.md", "\n\n".join([
            "# The page's three typefaces, and what each button does",
            "The client's brand names " + (json.dumps(brand["fonts"]) if "CLIENT_MUST_SUPPLY" not in brand["fonts"].values() else
                                           "no fonts, so choose three from Google Fonts that fit this client and these words. "
                                           "The lines are set to fit the body family you choose; one with very wide letters is refused") + ".",
            "Never use: " + ", ".join(brand.get("banned_fonts") or []) + ".",
            "## font-action-plan/font-map.json", json.dumps({
                **FONT_MAP, "fonts": {role: f"<the {role} family>" for role in TRIAL_FONTS},
                "font_rationale": "<why each of the three fits this page's words and readers>",
                "families": {role: {"family": f"<the {role} family>", "role": role, "provider": "Google Fonts",
                                    "css2_request": "https://fonts.googleapis.com/css2?family=<Family+Name>:wght@<weights>&display=swap",
                                    "fallback_stack": [f"<the {role} family>", "Georgia", "serif"]} for role in TRIAL_FONTS}}, indent=1),
            "## font-action-plan/action-plan.md",
            f"One row for each button of the page (sections {', '.join(buttons)}): its words and where it leads, which is {link} for all of them.",
            "## Read", "- copy/public-copy.md\n- references/BlackCEO-Page-Brand-Law.md"]) + "\n")

    def settled(self, assemble, intake, rows):
        """What the intake and the page's plan decide in the copy manifest, and the kind of its buttons: never the writer's to choose."""
        import validate_handoff

        route, target = validate_handoff.handoff_route(intake), assemble.cp.main_action(intake)["target"]
        sales = route["action"] != validate_handoff.FORM_ROUTE
        if not target:
            raise Stop("This page needs its form first: make the form, then build the page with that form's id." if not sales
                       else "This page needs its checkout page's address first.")
        return {"copy_version": intake["copy_version"], "page_version": intake["copy_version"], "offer_name": self.facts["answers"]["offer_name"],
                "cta_destination": target if sales else "#" + assemble.POPUP_PREFIX,
                "sections": [row["section"] for row in rows]}, route["primary_handoff_type"]

    def settle(self, stage):
        """After every draft: what is not the writer's to choose is set again, so a rewrite of the words can never lose the page over it."""
        import stage_gate

        copy = self.run / "copy"
        place = copy / "copy-manifest.json" if stage == "copy" else self.run / "font-action-plan" / "font-map.json"
        try:
            held = read(place)
        except (OSError, ValueError):
            return  # the checks say what is wrong with the file
        if not isinstance(held, dict):
            return
        if stage != "copy":
            return write(place, {**held, **FONT_MAP})
        assemble, intake, _chosen, rows = self.layout()
        settled, handoff = self.settled(assemble, intake, rows)
        held.update(settled)
        buttons = [one for one in (held["ctas"] if isinstance(held.get("ctas"), list) else []) if isinstance(one, dict)]
        for one in buttons:
            one.pop("destination", None)  # an address of its own would stand before the page's one
            one.pop("primary", None)  # still there from the page before; the copy check then asks for a form's button (see primary)
            one["handoff_type"] = handoff
        if isinstance(held.get("parts"), dict) and isinstance(held["parts"].get("footer"), dict):
            held["parts"]["footer"]["name"] = self.facts["answers"]["business_name"]
        write(place, held)
        public, labels = copy / "public-copy.md", {stage_gate._norm_label(one.get("label")) for one in buttons}
        if public.is_file():
            write(public, stage_gate.MD_LINK_RE.sub(
                lambda link: f"[{link[1]}]({settled['cta_destination']})" if stage_gate._norm_label(link[1]) in labels else link[0],
                public.read_text(encoding="utf-8")))

    def graded(self, sales):
        """What the look scores in the finished page and only the writer can give it: every line of the visual standard that words decide."""
        return "\n".join([
            "## What the finished page is graded on",
            "An independent reviewer scores pictures of the finished page. These points come from the words, so they are written now, only with what the owner said:",
            "- First screen: from the headline and the line under it alone, a stranger says in five seconds what they get, who it is for and why it matters to them.",
            "- Button words name what the visitor gets, in their own voice. Never Submit, Learn more, Click here or a bare Join.",
            "- The line under each button (its CTA MICROCOPY, ten words at most) answers the doubt a reader has at that very place, and no two of these lines are the same or say "
            "the same. Take a different fact of the owner's for each: how long it takes, what is kept afterwards, what happens if they miss it, what they need "
            "to know before, what the thing includes" + (", the price, what the visitor does next. The layout by itself shows the last button and its line "
                                                          "again at the end of the page, where no price stands: leave the price out of that one, and write "
                                                          "it in the files once, under its button, never a second time." if sales else
                                                          f", that the form asks only for {writing.in_words(self.asked())}.")
            + " A line that only repeats the button, like 'Join the live class.', answers nothing. No promise the owner did not give: no refund, no "
            "'secure', no 'no spam'.",
            "- The next step looks short and safe: " + ("the visitor pays on the checkout page, so the lines under the first and the last button each say in a "
                                                         "visitor's own words what they get when they do, like 'Pay next, and your place is yours.'" if sales else
                                                         f"the visitor only leaves {writing.in_words(self.asked())} next, so their sign-up popup has a heading and "
                                                         "one line of its own (copy-manifest.json parts.popup): in a visitor's own words what is asked of them there, "
                                                         "what happens with the email and phone they give and how what they asked for arrives, only from what the owner "
                                                         "told. The lines under the first and the last button each settle another doubt of the reader there, and no line "
                                                         "of the page names another. Nothing further about what follows: the owner was not asked.")
            + (" Never is our checkout page or the next page all that a line under a button says, like 'You pay on the next page.' or 'Your next step is the "
               "checkout page.': the reader wants to know what they get." if sales else " Never is the next page all that a line under a button says."),
            "- The steps of section 11 stand in the order in which they happen, from the button to the last day: nothing that comes later in time stands before "
            "what comes earlier, and what a visitor does only if they missed something stands right after it. Each step names one thing the visitor does "
            "there; a step that only says what is included is not a step.",
            "- The offer is unmistakable in section 7: each thing by its plain name first, then what it does for the reader, short enough to take in at a glance.",
            "- Every section makes the next one wanted. The sections with no button (6 to 9, the steps and the letter) are where the pull goes slack: keep their "
            "texts short and end each with a sentence that leads on.",
            "- It could be no other company's page: at least three places hold a detail only this owner has, like a name, a thing or a moment from the answers. "
            "No sentence that any other page could hold.",
            f"- On the phone no word stands alone on a line: a headline has at most nine words, and its last two words have at most {HEAD_PAIR} letters "
            "together. A button's words have at most " + str(BUTTON) + " letters with their spaces. Paragraphs have two or three short sentences.",
            "- One step runs the whole page: no other offer, link, address or invitation beside it.",
            "- Every word is spelled right, and no word meant for the team (a section's number, a slot's name, a note in brackets) is on the page."])

    @staticmethod
    def finished(sales):
        """The rule for every word that the writer holds before and the reviewer after; the page's plan refuses the plainest breaks of it itself.
        The short texts rule is one file under Skill 71's references, read here and by Skill 71's own copy review."""
        return "\n".join([
            "## Finished words",
            "The writer writes by these rules, and the reviewer refuses words that break one:",
            "- Every word speaks to the visitor. What the owner says about the page itself, how it is built or how it works (that it has no form, what a button "
            "opens, its layout, pictures, colors or length), is an order to you and never copy. Never "
            + ("'No form; opens the checkout page.' or 'Opens the checkout page.'" if sales else "'Opens a short form.' or 'The button opens a form.'")
            + " under a button: what stands there is true and is for the visitor.",
            "",
            SHORT_TEXTS_RULE.read_text(encoding="utf-8").strip()])

    def criteria(self, form):
        """The copy guide's own checks, each by a name the page worker holds the reviewer to: left to choose, it judged one try on what it left out of the next."""
        checks = read(self.skill / "references" / "copy-specs" / f"{form}-v6.json")["emotional_quality_criteria"]["criteria"]
        rows = [(re.sub(r"\W+", "_", one["name"].casefold()),
                 one["must_be_visible"] + (". Only what the owner told: where the owner gave no private admission, decision or comeback, none is written, "
                                            "and this is scored on what the owner did give" if one["name"] == "Founder vulnerability and rise" else ""))
                for one in checks]
        rows.append(("section_writing_tests", "Every section passes its own observable writing test; the note names the weakest section and quotes it"))
        founder = (self.facts.get("answers") or {}).get("founder_name")
        offer = (self.facts.get("answers") or {}).get("offer_name")
        rows += [
            ("steps_in_order", "The steps of section 11 stand in the order in which they happen, and each names something the visitor does; one step that stands "
             "before what comes earlier in time, or that only says what is included, makes it 5 at most, and the note quotes it"),
            ("line_under_button", "Each line under a button says what the visitor gets or settles a doubt about it; one line whose whole message is "
             + ("our checkout page or " if self.facts.get("page_kind") == "sales" else "") + "the next page makes it 5 at most, and the note quotes it"),
            ("letter_signature", (f"The letter speaks in the first person and is signed with the founder's own name, {founder}" if founder else
                                  "The owner gave no name of the founder, so the letter is signed with the business's name, which is no fault")
             + "; a name, title or story that the owner did not give makes it 5 at most"),
            ("owner_words", "Every first-person claim, habit, feeling and promise in the copy, the founder letter above all, is marked against the owner's own "
             "words in 'What the owner said (the only facts there are)': the note lists each one beside the owner's words that say it, and names any the owner "
             "never told. One the owner never told makes it 5 at most, and the note quotes it; where the owner told nothing, the copy leaves it out"),
            ("promises_agree", "Every promise on the page is compared with what the owner said they offer (in 'What the owner said (the only facts there are)') "
             "and with the page's other sentences: a sentence that contradicts another sentence of the page, a promise that makes what the owner gives everyone "
             "conditional, or a promise bigger than the owner's offer makes it 5 at most, and the note quotes the two sentences or the promise and the "
             "owner's words"),
            ("time_promises", "Every time or duration the page promises (how long a step takes, how long anything lasts) comes from what the owner said and "
             "stands with the thing it promises: a line under a button answers the doubt of the button above it, never another. A time promise the owner never "
             "told, or a line under a button about a different thing than its button, makes it 5 at most, and the note quotes it"),
            ("picture_captions_true_and_fit", "For each picture on the page, a reviewer who can see it answers two questions: Are the words beside it true of "
             "the picture? Does the picture fit this offer" + (f" ({offer})" if offer else "") + "? One picture whose words are not true of it, or which does not "
             "fit the offer, makes it 5 at most, and the note identifies the picture and quotes its words")]
        return "\n".join([
            "## What the review of the words scores", "The reviewer scores every one of these by exactly this name, and may add others. Where the owner gave nothing "
            "for a point, as with no founder story, it is scored on what the owner did give.",
            *(f"- {name}: {what}." for name, what in rows), CRITERIA + ", ".join([*(name for name, _ in rows), "finished_words"])])

    def small_texts(self):
        """The short texts of the page in a list of their own, for the reviewer: between long ones they are read over."""
        import assemble

        held, lines = read(self.run / "copy" / "copy-manifest.json"), []

        def short(where, value):
            if isinstance(value, dict):
                for name, one in value.items():
                    short(f"{where}, {name}", one)
            elif isinstance(value, list):
                for one in value:
                    short(where, one)
            elif isinstance(value, str) and re.search(r"[^\W\d_]", value) and len(value) <= SHORT_TEXT:
                lines.append(f"- {where}: {value}")

        for button in assemble.cp.build_plan(self.run)["buttons"]:
            lines += [f"- section {button['section']}, button: {button['label']}", f"- section {button['section']}, line under the button: {button['reassurance']}"]
        for section, blocks in held["copy"].items():
            short(f"section {section}", blocks)
        short("end of the page", held.get("parts"))
        write(self.run / SMALL_TEXTS, "# The short texts a visitor reads on this page\n\n" + "\n".join(lines) + "\n")

    @staticmethod
    def together(run):
        """The last two words of every text stay on one line, so that no word of the page stands alone. A pair too long for the narrowest place is
        left as it is: held together, it would run off the phone's screen."""
        held = read(run / "copy" / "copy-manifest.json")
        for name, blocks in (held.get("copy") or {}).items():
            held["copy"][name] = held_together(blocks)
            if isinstance(blocks, dict) and not blocks.get("headline"):  # its first paragraph is shown as one
                first = next((one for one, words in blocks.items() if isinstance(words, list) and words and isinstance(words[0], str)), None)
                if first:
                    held["copy"][name][first][0] = held_together(blocks[first][0], LETTER_PAIR if "signature" in blocks else HEAD_PAIR)
        if isinstance((held.get("parts") or {}).get("closing"), dict):
            held["parts"]["closing"] = held_together(held["parts"]["closing"])
        write(run / "copy" / "copy-manifest.json", held)

    def look(self, turn):
        """What a refused look asks for next: `defects` for the writer, or `owner`, the one sentence that says what only the owner can give."""
        folder = self.run / "private" / "visual-check" / "responsive-html"
        rounds = [read(path) for path in sorted(folder.glob("round-*.json"))]
        last = [one for one in rounds[-1].get("failing_lines") or [] if isinstance(one, dict)]
        failing, notes = list(dict.fromkeys(one["line"] for one in last)), {}
        for one in (*last, *(rounds[0].get("failing_lines") or [])):
            if one["line"] in failing and one.get("reason") not in notes.setdefault(one["line"], []):
                notes[one["line"]].append(one["reason"])
        manifest = read(self.run / "copy" / "copy-manifest.json")
        given = {one["id"]: one["alt_text"] for one in read(self.run / "image-map-upload" / "image-map.json")["images"]}
        shown = self.shown(manifest)
        spare = [one for one in given if one not in shown]
        asks, owner = [], ""
        for line in failing:
            if line not in LOOK_ASKS:
                continue
            more = ""
            if line == "pictures":
                if spare:
                    more = " In copy/copy-manifest.json put one of these, which the page does not show yet, in the place of a picture the reviewer names: " \
                           + "; ".join(f"{one} ({given[one]})" for one in spare) + "."
                elif int(turn) or len(set(shown)) < len(shown):
                    owner = (f"The page is not offered, because its pictures do not pass the look and all {len(given)} you sent are on it already. Send other "
                             "pictures from your media library that show you, your place, or people with what they get, each with a few words that say what it shows.")
                else:
                    more = " Every picture is on the page already, so let two of them change places, or change the words beside the one that is named."
            if line == "polish":
                long = [text for text in self.headlines(manifest) if len("".join(text.split()[-2:])) >= HEAD_PAIR]
                more = "".join(f" This one ends with long words: '{text}'" for text in long)
            asks.append(f"- {' / '.join(notes[line])} -> {LOOK_ASKS[line]}{more}")
        fails = list(dict.fromkeys(str(one.get("fail") if isinstance(one, dict) else one) for one in rounds[-1].get("automatic_fails") or []))
        where = [one.partition(": ")[2] for path in sorted((self.run / "private" / "reviews" / "responsive-html").glob("visual-check-*.review.json"))
                 for one in read(path).get("specific_defects") or [] if str(one).startswith("automatic fail: ")]
        for fail in fails:
            if fail in FAIL_ASKS:
                asks.append(f"- {' / '.join(dict.fromkeys(one for one in where if one.startswith(f'{fail}: '))) or fail} -> {FAIL_ASKS[fail]}")
        write(self.run / WRITING / "look-repair.json", {"owner": owner, "defects": "" if owner else " ".join(["The finished page was looked at and sent back.",
              "Change the words (and the picture ids) that these points name, in every file that holds them, and keep all others:"]) * bool(asks)
              + "".join("\n" + " ".join(one.split()) for one in ([] if owner else asks))})

    @staticmethod
    def shown(manifest):
        """The ids of the owner's pictures the page shows, one for each place."""
        slots = [one for section in (manifest.get("pictures") or {}).values() for one in section.values()]
        return [one for slot in slots for one in (slot if isinstance(slot, list) else [slot]) if str(one).startswith("IMG-")]

    @staticmethod
    def headlines(manifest):
        every = [*(manifest.get("copy") or {}).values(), (manifest.get("parts") or {}).get("closing") or {}]
        return [one["headline"] for one in every if isinstance(one, dict) and isinstance(one.get("headline"), str)]

    @staticmethod
    def wording(value):
        """Every text inside a manifest block, in order."""
        if isinstance(value, dict):
            return [text for one in value.values() for text in Desk.wording(one)]
        if isinstance(value, list):
            return [text for one in value for text in Desk.wording(one)]
        return [value.replace(" ", " ")] if isinstance(value, str) and value.strip() else []

    def face(self):
        """The width of the page's own body typeface, measured on the page's own words and written into the font map, where the
        builder sets the length of the lines by it; and every text a phone would break into lines too short for it."""
        from PIL import ImageFont

        place = self.run / "font-action-plan" / "font-map.json"
        font_map = read(place)
        try:
            body = font_map["families"]["body"]
            if not body["css2_request"].startswith("https://fonts.googleapis.com/css2?"):
                raise ValueError
            with urllib.request.urlopen(body["css2_request"], timeout=60) as answer:
                files = re.findall(r"font-weight:\s*(\d+).*?url\((https://fonts\.gstatic\.com/[^)\s]+)\)", answer.read(MOST_BYTES).decode("utf-8"), re.S)
            file = dict(files).get("400") or files[0][1]  # the paragraphs' own weight, where each has its own file
            with urllib.request.urlopen(file, timeout=60) as answer:
                face = ImageFont.truetype(io.BytesIO(answer.read(MOST_BYTES)), 1000)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as why:
            raise Stop("font-action-plan/font-map.json: the body family's css2_request brings no typeface from Google Fonts "
                       f"({type(why).__name__}), so its lines cannot be measured") from None
        _assemble, _intake, _chosen, rows = self.layout()
        copy, texts = read(self.run / "copy" / "copy-manifest.json")["copy"], []
        for row in rows:
            for name, rule in row["copy"].items():
                words = copy.get(row["section"], {}).get(name) or []
                texts += [(row, text) for text in ([one["text"] for one in words if one.get("text")] if rule["kind"] == "items" else
                                                   words if rule["kind"] == "paragraphs" else ())]
        every = " ".join(text for _row, text in texts)
        if not every:
            return []
        body["zero_em"], body["average_em"] = round(face.getlength("0") / 1000, 4), round(face.getlength(every) / len(every) / 1000, 4)
        write(place, font_map)
        stopped = []
        for row, text in texts:
            lines, most = [""], PHONE_WIDTHS.get(row["block"], PHONE_WIDTH) / PHONE_BODY_PX * 1000
            for word in text.split():
                longer = f"{lines[-1]} {word}".strip()
                lines[-1:] = [longer] if face.getlength(longer) <= most else [lines[-1], word]
            usual = sum(map(len, lines[:-1])) / max(1, len(lines) - 1)
            if len(text) >= LONG_TEXT and usual < FEWEST_LETTERS:
                stopped.append(f"font-action-plan/font-map.json: the letters of the body family {body.get('family')} are too wide for section "
                               f"{row['section']} on a phone: {usual:.0f} on a line, and {FEWEST_LETTERS} is the fewest. Choose a narrower one")
        return stopped[:1]

    @staticmethod
    def primary(run):
        """Skill 71 disagrees with itself about a page that sells: its copy check takes only a button to a form as the main one, and
        its page builder wants the one to the checkout page. Both accept a main button that is named between the two."""
        held = read(run / "copy" / "copy-manifest.json")
        for number, one in enumerate(held["ctas"]):
            one.pop("primary", None)
            if not number:
                one["primary"] = True
        write(run / "copy" / "copy-manifest.json", held)

    def finish(self):
        """What the page's builder is told that no writer has to know."""
        self.primary(self.run)
        self.draw(self.run)
        self.together(self.run)
        self.face()

    def draw(self, run):
        """The pale patterns this page's layout shows, named in the copy manifest for the builder to draw."""
        assemble, _intake, _chosen, rows = self.layout()
        held = read(run / "copy" / "copy-manifest.json")
        for row in rows:
            for slot in row["drawn"]:
                held.setdefault("pictures", {}).setdefault(row["section"], {})[slot] = assemble.DRAWN_FIELD
        write(run / "copy" / "copy-manifest.json", held)

    def version_b(self, idea, reason, own=None):
        """What Version B may change for this idea, beside the words version A has there (version_b.py's own rule)."""
        from version_b import version_b as builder

        assemble, intake, chosen, rows = self.layout()
        manifest, form = read(self.run / "copy" / "copy-manifest.json"), intake["copy_version"]
        hero = rows[0]["section"]
        if idea == "B0":
            blocks = {row["section"]: {name for name, rule in row["copy"].items() if rule["kind"] in builder.TEXT_KINDS} for row in rows}
            now = {"copy": {one: {name: value for name, value in manifest["copy"].get(one, {}).items() if name in blocks[one]}
                            for one in (hero, builder._statement_section(chosen, form)) if one},
                   "form_headline": manifest["parts"]["closing"]["headline"]}
        elif idea == "B3":
            now = {"claim": manifest["copy"][hero]["headline"]}
        else:
            now = {"button_label": next(one["label"] for one in manifest["ctas"] if one.get("primary"))}
        said = {name: value for name, value in self.facts["answers"].items() if name not in NO_WORDS}
        write(self.run / WRITING / "version-b.md", "\n\n".join([
            f"# Version B of this page: {builder.IDEAS[idea]['name']}", f"Version B changes {builder.IDEAS[idea]['changes']}, and nothing else. Why: {reason}",
            "## What the owner said (the only facts there are)", json.dumps(said, indent=1, ensure_ascii=False),
            "Claim nothing the owner did not say. New words are finished English and speak to the visitor, never about how the page is built or works.",
            *([f"The owner chose these words and said yes to them: \"{own}\". They stand {'as the headline of the hero' if idea == 'B0' else 'there'} "
               "exactly so."] if own else []), "## Version A's words in the places that change", json.dumps(now, indent=1, ensure_ascii=False).replace("\u00a0", " "),
            "Write new words for every place, as one JSON object with exactly these keys and shapes, each about as long as the words it replaces. "
            "A second angle says the same offer another way; it is never the same line with a word changed."
            + (" The new promise stands once, in the hero's headline. The statement and the form_headline each say another thing in other words: the form's "
               "headline asks for the one step to take now. The reviewer refuses two of these that say the same sentence twice." if idea == "B0" else "")]) + "\n")

    def own_words(self, words, idea, own):
        """The owner's own new words in their one place, whatever was written there."""
        path = self.run / words
        if idea == "B0":
            held = read(path)
            held["copy"][self.layout()[3][0]["section"]]["headline"] = own
        else:
            held = {"claim" if idea == "B3" else "button_label": own}
        write(path, held)

    def hold(self, words):
        """Version B's accepted words, with no word left alone on a line either; a button is found by its label, so that stays as it was written."""
        said = read(self.run / words)
        write(self.run / words, {name: one if name == "button_label" else held_together({name: one})[name] for name, one in said.items()})

    # ---- Skill 71's own checks, before the stage is asked to close ---------------------------------------------------------
    def check(self, stage):
        import stage_gate

        self.settle(stage)
        copy, stopped = self.run / "copy", []
        intake = read(self.run / "intake.json")
        if stage == "copy":
            for argv in (["validate_copy_structure.py", self.run, "--spec", f"references/copy-specs/{intake['copy_version']}-v6.json"],
                         ["validate_public_copy.py", copy / "public-copy.md"]):
                done = subprocess.run([sys.executable, str(self.skill / "scripts" / argv[0]), *map(str, argv[1:])], cwd=self.skill,
                                      capture_output=True, text=True, timeout=120)
                if done.returncode:
                    said = [line.strip() for line in (done.stdout + "\n" + done.stderr).splitlines() if line.strip()]
                    stopped += [line for line in said if "FAIL" in line.upper()] or said[-3:]
            try:
                stopped += self.told_apart()
            except (ValueError, KeyError, TypeError, AttributeError, OSError) as why:  # a slip of the writer's is told to the writer, or the build ends here
                stopped.append(f"copy/copy-manifest.json cannot be compared with the other files of the words: {why}")
            stopped.append(stage_gate.copy_handoff_failure(copy / "copy-manifest.json", copy / "public-copy.md", copy / "internal-manuscript.md"))
        else:
            stopped.append(stage_gate.run_builtin("gate:brand_fonts", [
                "--font-map", str(self.run / "font-action-plan" / "font-map.json"), "--brand", str(self.run / intake["brand_file"])], self.run))
            stopped += self.face()
        stopped = [line for line in stopped if line]
        stopped += self.trial(stage)
        if stopped:
            raise Stop(*stopped)
        if stage == "copy":
            self.small_texts()

    def told_apart(self):
        """Every sentence that one of the three files of the words has and another does not: a page is built from one, reviewed from another."""
        import validate_copy_structure

        names = [f"copy/{one}" for one in ("copy-manifest.json", "public-copy.md", "internal-manuscript.md")]
        if not all((self.run / name).is_file() for name in names):
            return []  # the checks beside this one say so
        held, (public, private) = read(self.run / names[0]), ((self.run / name).read_text(encoding="utf-8") for name in names[1:])
        units, lines, shown = validate_copy_structure.parse_manuscript(private)[0], [], []
        within = {name: f" {in_words(re.sub(r'<!--.*?-->', ' ', text, flags=re.S))} " for name, text in ((names[1], public), (names[2], private))}

        def missing(where, value, files):
            if isinstance(value, (dict, list)):
                for one in value.values() if isinstance(value, dict) else value:
                    missing(where, one, files)
            elif isinstance(value, str) and re.search(r"[^\W\d_]", value):
                shown.append(value)
                gone = [name for name in files if f" {in_words(value)} " not in within[name]]
                if gone:
                    lines.append(f"{where} says '{' '.join(value.split())}', and {' and '.join(gone)} {'do' if len(gone) > 1 else 'does'} not: "
                                 "the same sentence stands word for word in every file")

        for section, blocks in (held.get("copy") or {}).items():
            missing(f"{names[0]}, section {section},", blocks, names[1:])
        promised = (self.facts.get("answers") or {}).get("promise")
        if promised and not any(f" {in_words(promised)} " in f" {in_words(one)} " for one in shown):
            lines.append(f"{names[0]} does not hold the owner's promise. It stands on the page word for word, whole and in one text, in all three files: '{promised}'")
        parts = held.get("parts") or {}
        missing(f"{names[0]}, the closing headline,", (parts.get("closing") or {}).get("headline"), names[1:2])
        if isinstance(parts, dict) and isinstance(parts.get("popup"), dict):
            missing(f"{names[0]}, the popup,", parts["popup"], names[1:2])
        for unit in units:
            if unit.kind != "row" and f" {in_words(unit.text)} " not in within[names[1]]:  # a table's cells stand apart in the public words
                for one in re.split(r"(?<=[.!?])\s+", unit.text):
                    missing(f"{names[2]}, section {unit.section},", one, names[1:2])
        return lines

    def trial(self, stage):
        """What stops the page from being put together from these words, tried in a folder of its own."""
        assemble, _intake, chosen, rows = self.layout()
        with tempfile.TemporaryDirectory(prefix="ufa-desk-") as kept:
            copy = Path(kept) / "run"
            # Where nothing else may be written, Python keeps its temporary folder in the run folder itself: never copied into itself.
            shutil.copytree(self.run, copy, ignore=shutil.ignore_patterns("private", "commands", "render", "*.png", "ufa-desk-*"))
            if stage == "copy":
                write(copy / "font-action-plan" / "font-map.json", {"fonts": TRIAL_FONTS, "families": {
                    role: {"family": name, "css2_request": f"https://fonts.googleapis.com/css2?family={name.replace(' ', '+')}&display=swap"}
                    for role, name in TRIAL_FONTS.items()}})
            try:
                self.primary(copy)
                self.draw(copy)
                self.together(copy)
                held = read(copy / "copy" / "copy-manifest.json")
                pictures, long = held["pictures"], []
                for row in rows:
                    words, first = held["copy"].get(row["section"], {}), next((n for n, rule in row["copy"].items() if rule["kind"] == "paragraphs"), None)
                    if assemble.GROUP_OF[row["block"]] == "story" and not words.get("headline") and len((words.get(first) or [""])[0]) >= LONG_TEXT:
                        long.append(f"copy/copy-manifest.json: section {row['section']} has no headline, so its first paragraph is shown as one, and "
                                    f"it is too long for that: give the section a headline, or a first paragraph under {LONG_TEXT} characters")
                    if "headline" in row["copy"] and any(rule["kind"] == "items" for rule in row["copy"].values()) and not (words.get("headline") or words.get("intro")):
                        long.append(f"copy/copy-manifest.json: section {row['section']} shows a list and nothing above it says what it is: give the section a "
                                    "headline, in every file, within its limit of words")
                    large = [text for part in ("message", "close") for text in words.get(part) or []] if "signature" in row["copy"] else []
                    long += [f"copy/copy-manifest.json: the letter shows this paragraph large, and on a phone it is too long for that, so make it shorter "
                             f"or two paragraphs, each under {LONG_TEXT} characters: '{text[:60]}...'" for text in large if len(text) >= LONG_TEXT]
                    if "signature" in row["copy"]:
                        founder = (self.facts.get("answers") or {}).get("founder_name")
                        signed = self.wording(words.get("signature"))
                        if founder:
                            if f" {in_words(founder)} " not in f" {in_words(' '.join(signed))} ":
                                long.append(f"the letter is not signed with the founder's own name. End it with {founder}, in every file")
                        elif signed:  # no founder's name told: the letter is signed with the business's name, and no other
                            business = (self.facts.get("answers") or {}).get("business_name")
                            last = in_words(signed[-1].splitlines()[-1]) if signed[-1].splitlines() else ""
                            named = in_words(business or "")
                            if not named or not (last == named or last.endswith(" " + named)):
                                long.append("the letter is not signed with the business's name. End it with "
                                            f"{business or 'the business name the owner gave'}, in every file")
                manuscript = copy / "copy" / "internal-manuscript.md"
                headlines = [one for one in self.headlines(held) if isinstance(one, str)]
                parts = held.get("parts") if isinstance(held.get("parts"), dict) else {}
                popup = parts.get("popup") if isinstance(parts.get("popup"), dict) else None
                if popup and isinstance(popup.get("heading"), str):
                    headlines.append(popup["heading"])
                steps = [item["text"] for blocks in (held.get("copy") or {}).values() if isinstance(blocks, dict)
                         for value in blocks.values() if isinstance(value, list) for item in value
                         if isinstance(item, dict) and "number" in item and isinstance(item.get("text"), str)]
                if manuscript.is_file():  # told together with the rest, for the writer has only a few tries
                    import validate_copy_structure
                    text = manuscript.read_text(encoding="utf-8")
                    steps += [unit.text for unit in validate_copy_structure.parse_manuscript(text)[0] if unit.kind == "step"]
                    try:
                        assemble.cp.refuse_unfit_small_print(re.findall(r"\[CTA MICROCOPY:\s*(.*?)\]", text))
                    except assemble.cp.PlanError as why:
                        long.append(f"{why}. Change it in every file that holds it")
                for what, lines in (("the headline", headlines), ("the step line", steps)):
                    try:
                        assemble.cp.refuse_half_sentences(lines, what)
                    except assemble.cp.PlanError as why:
                        long.append(f"{why}. Change it in every file that holds it")
                if self.facts.get("page_kind") == "opt_in" and not (
                        popup and all(isinstance(popup.get(name), str) and popup.get(name).strip() for name in ("heading", "line"))):
                    long.append("copy/copy-manifest.json: parts.popup needs the popup's heading and its one line telling the reader what happens with the "
                                "email and phone the form asks for and how what they asked for arrives, only from what the owner said")
                letter = [one for row in rows if "signature" in (row.get("copy") or {})
                          for one in self.wording((held.get("copy") or {}).get(row["section"]))]
                if letter:
                    for fault in owner_claim_faults(letter, (self.facts.get("answers") or {}).get("founder_story")):
                        long.append(f"copy/copy-manifest.json: {fault}. Change it in every file that holds it")
                if long:
                    return long
                empty = [f"section {row['section']} slot {slot}" for row in rows for slot in row["pictures"]
                         if not (pictures.get(row["section"]) or {}).get(slot)]
                if empty:
                    return ["copy/copy-manifest.json names no picture for " + ", ".join(empty)]
                shown, given = self.shown(held), [one["id"] for one in read(copy / "image-map-upload" / "image-map.json")["images"]]
                twice = sorted({one for one in shown if shown.count(one) > 1})
                spare = [one for one in given if one not in shown]
                if twice and spare:
                    return [f"copy/copy-manifest.json shows {', '.join(twice)} in more than one place: a picture stands on the page once. "
                            f"Not used yet: {', '.join(spare)}"]
                kept = self.run / WRITING / "empty-when-round.json"
                images = read(copy / "image-map-upload" / "image-map.json")["images"]
                for why, places in ((("is round", "would look empty there, for its middle has the color of the page"), read(kept) if kept.is_file() else {}),
                                    (("has the page's own words on the picture", "holds words already, so neither could be read"), self.behind_words(rows, images))):
                    for place, names in places.items():
                        section, slot = place.split(" ", 1)
                        there = self.shown({"pictures": {section: {slot: (pictures.get(section) or {}).get(slot)}}})
                        if set(there) & set(names):
                            return [f"copy/copy-manifest.json: section {section}, slot {slot} {why[0]}, and {', '.join(sorted(set(there) & set(names)))} "
                                    f"{why[1]}. Let it change places with one of these: {', '.join(one for one in given if one not in names)}"]
                public = copy / "copy" / "public-copy.md"
                if stage == "copy" and public.is_file() and self.facts["page_kind"] != "sales" and "phone" not in self.asked():
                    line = next((one for one in public.read_text(encoding="utf-8").splitlines() if ASKS_PHONE.search(one)), None)
                    if line and not ASKS_PHONE.search(" ".join(self.facts["answers"].values())):
                        return [f"the form asks only for {writing.in_words(self.asked())}, so no sentence may say that it asks for a phone number. "
                                f"Change this one in every file that holds it: '{line.strip()[:120]}'"]
                plan = assemble.cp.build_plan(copy)
                if plan["needs"]:
                    return [f"the page's plan still needs: {need}" for need in plan["needs"]]
                under = {}
                for button in plan["buttons"]:
                    under.setdefault(" ".join(re.findall(r"\w+", str(button["reassurance"]).casefold())), []).append(button["section"])
                same = [f"sections {', '.join(where)}" for where in under.values() if len(where) > 1]
                if stage == "copy" and same:
                    return [f"copy/internal-manuscript.md: the line under the button is missing or the same in {'; '.join(same)}: each "
                            "[CTA MICROCOPY: ...] answers another doubt of the reader, with another fact of the owner's"]
                wide = [f"'{button['reassurance']}' ({len(button['reassurance'])})" for button in plan["buttons"]
                        if len(button["reassurance"] or "") > MOST_LETTERS]
                tall = [f"'{button['label']}' ({len(button['label'])})" for button in plan["buttons"] if len(button["label"]) > BUTTON]
                if stage == "copy" and tall:
                    return [f"the words of a button have at most {BUTTON} letters with their spaces, or a phone shows the last one alone: {'; '.join(tall)}. "
                            "Change them in every file that holds them"]
                if stage == "copy" and wide:
                    return [f"copy/internal-manuscript.md: the line under a button has at most {MOST_LETTERS} characters: {'; '.join(wide)}"]
                write(copy / assemble.cp.PLAN_FILE, plan)
                assemble.assemble(copy)
            except (assemble.cp.PlanError, ValueError, KeyError, TypeError, AttributeError, OSError) as why:
                return [f"the page cannot be put together from this: {why}"]
        return []


def main(what, skill, run_dir, *rest):
    try:
        desk = Desk(skill, run_dir)
        {"answers": desk.answers, "brief": desk.brief, "primary": desk.finish, "version_b": desk.version_b, "own_words": desk.own_words, "hold": desk.hold, "look": desk.look, "check": desk.check}[what](*rest)
    except Stop as stop:
        for line in stop.lines:
            print(" ".join(str(line).split()))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))

"""F62: the ad match brief that F22 hands to Skill 71, and a page matched to an ad or a reference page.

`build_brief` turns one ad - a Creative record (F12, F14) or an ad the owner supplies - into the frozen
`ad_match_brief` shape (ufa/core/contracts/schemas/shapes.json), repeating the ad's own words word for word:

* promise: the creative's `overlay` (the exact words on the ad picture) or the supplied ad's `promise`.
* offer: the creative's `approved_text` (the ad's body words) or the supplied ad's `offer`.
* terms: the ad's own terms when they equal the approved offer terms (F06 `offer.terms`); otherwise the
  approved offer terms verbatim; null when neither names any. A Creative record holds no terms field, and
  terms the approved offer does not hold never reach the brief.
* offer_style: a promo code, a deadline or a countdown, found in the approved terms only.
* colours: the ad's colours that are inside the client's confirmed brand colours (F06 offer facts).
* image: the ad's media-library picture reference (F14), or null.
* destination_kind / destination_reason: chosen by the written intent rule (`choose_destination`), shown to
  the owner through host.message_owner, and overrulable with `overrule`.
* section_order: the order and kind of sections of a reference page or the client's own page, as F06's
  `offer.scan_page` action reports them. Nothing else of another company's page is kept.
* source: the ad's record id ("creative:<id>", "supplied_ad" or "ad_account") and the address of any page
  scanned.

A missing field is asked for in `needs` and no brief is made; nothing is invented. On the way out the brief
is kept as `ad-match.json` in the run's workspace folder through host.keep_file: Skill 71's intake reads it
as its `ad_match` (D08's conversion_plan.py reads `promise`), and D11's look packet gathers it for line 17.

Reading a live ad account is a capability F02 reports in an `access_report` (operation `ads.read_delivery`
marked available); without it, or without a reader, the supplied ad is used and the result says so. This
module never calls an ad platform and never fetches a page itself: F06 scans pages for it.

For an address on the client's own confirmed site (F06), the facts F06 scanned and the owner confirmed are
returned in `confirmed_facts` with their source addresses, and facts F06 marked unconfirmed, old or not
found are left out and listed in `left_out`. A page on any other site gives the order and kind of its
sections only.
"""
from __future__ import annotations

import hashlib
import json
import re

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal

MODULE = "admatch"
SCAN_ACTION = "offer.scan_page"
AD_READ_OPERATION = "ads.read_delivery"
BRIEF_FILE = "ad-match.json"

_ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
HEX_IN_TEXT = re.compile(r"#[0-9a-fA-F]{6}(?![0-9a-fA-F])")
SECTION_KIND = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")

# ---- the written intent rule (F62-A3) ---------------------------------------------------------------
# Intent (what the ad asks of the person) -> the kind of destination and why.
DESTINATION_KINDS = ("checkout", "offer_page", "lead_form", "returning_offer")
INTENT_RULE = {
    "ready_to_buy": ("checkout", "The ad asks for the purchase now, so it goes to the checkout step."),
    "one_product": ("offer_page", "The ad is about one product, so it goes to that offer's page."),
    "interested": ("lead_form", "The ad speaks to people who are interested but not ready, so it goes to a lead form."),
    "returning": ("returning_offer", "The ad speaks to a returning visitor with the approved offer's special terms."),
}
INTENT_ALIASES = {
    "ready_to_buy": "ready_to_buy", "ready to buy": "ready_to_buy", "ready-to-buy": "ready_to_buy",
    "one_product": "one_product", "one product": "one_product", "one-product": "one_product",
    "interested": "interested", "interested but not ready": "interested", "interested-but-not-ready": "interested",
    "returning": "returning", "returning visitor": "returning", "returning-visitor": "returning",
}
DESTINATION_WORDS = {"checkout": "the checkout step", "offer_page": "that offer's page", "lead_form": "a lead form",
                     "returning_offer": "the approved offer's special terms"}
GOAL_BUY = re.compile(r"(?i)\b(?:buy|purchase|purchases|sale|sales|checkout|order|orders)\b")

# ---- offer style, found in the approved offer terms only (F62-A2) -------------------------------------
_MONTHS = (r"(?:January|February|March|April|May|June|July|August|September|October|November|December|"
           r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)")
_WEEKDAY = r"(?:(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+)?"
_DATE = (r"(?:" + _WEEKDAY + r"\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTHS + r"\.?,?\s*\d{2,4}"
         r"|" + _WEEKDAY + _MONTHS + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s*\d{0,4}"
         r"|\d{4}-\d{2}-\d{2}"
         r"|\d{1,2}/\d{1,2}(?:/\d{2,4})?"
         r"|(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b)")
CODE_RE = re.compile(r"(?i)\b(?:promo\s+code|coupon\s+code|discount\s+code|promo|coupon|voucher|code|use|enter|apply)"
                     r"(?:\s+(?:is|named))?\s*[:=#-]?\s*(?P<q>[\"'`]?)(?P<code>[A-Za-z0-9][A-Za-z0-9_-]{2,23})(?P=q)")
DEADLINE_RE = re.compile(r"(?i)\b(?:by|before|until|till|through|ends?|ending|deadline(?:\s+is)?|"
                         r"expires?(?:\s+on)?|expiry|closes?(?:\s+on)?|closing|last\s+day(?:\s+to\s+\w+)?)\b"
                         r"[^.!?\n]{0,40}?(?P<when>" + _DATE + r")")
COUNTDOWN_RE = re.compile(r"(?i)\b(?P<when>countdown(?:\s+(?:timer|clock|of\s+[^.,!?\n]{1,40}))?|"
                          r"ends?\s+in\s+\d+\s*(?:hours?|hrs?|minutes?|mins?|days?|weeks?)|"
                          r"only\s+\d+\s*(?:hours?|hrs?|days?)\s+(?:left|remaining))\b")

# ---- the client's own confirmed site (F62-A6) ---------------------------------------------------------
SITE_FACT_NAMES = ("website", "site", "site_address", "website_url", "site_url", "domain")
BRAND_COLOUR_NAMES = ("brand_colour", "brand_color", "brand_colours", "brand_colors")


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _word(value):
    """The value verbatim when it holds words; None when it is missing or blank."""
    return value if isinstance(value, str) and value.strip() else None


def _spaced(text):
    return " ".join(str(text).split())


def _one_line(text):
    return _spaced(text)[:300]


def _digest(parts):
    return hashlib.sha256(records.canonical(parts).encode("utf-8")).hexdigest()


def _outcome(*, brief=None, file=None, source=None, ad_source=None, ad_account=None, destination=None,
             offer_style=None, confirmed_facts=(), left_out=(), section_order=(), reference=None,
             intent=None, needs=(), notes=()):
    return {"brief": brief, "file": file, "source": source, "ad_source": ad_source, "ad_account": ad_account,
            "destination": destination, "offer_style": offer_style, "confirmed_facts": list(confirmed_facts),
            "left_out": list(left_out), "section_order": list(section_order), "reference": reference,
            "intent": intent, "needs": list(needs), "notes": list(notes)}


# ---- offer style ----------------------------------------------------------------------------------------
def offer_style(terms):
    """The offer style the approved terms hold: {kind, value}, or None. The earliest one in the terms wins;
    a promo code needs a code that is quoted, carries a digit or is written in capitals, so a word such as
    'code for' is never read as a code."""
    if not isinstance(terms, str) or not terms.strip():
        return None
    found = []
    pos = 0
    while True:
        match = CODE_RE.search(terms, pos)
        if match is None:
            break
        code, quoted = match.group("code"), bool(match.group("q"))
        if quoted or any(ch.isdigit() for ch in code) or any(ch.isupper() for ch in code):
            found.append((match.start(), 0, "promo_code", code))
            break
        pos = match.start() + 1
    match = DEADLINE_RE.search(terms)
    if match:
        found.append((match.start(), 1, "deadline", match.group("when").strip()))
    match = COUNTDOWN_RE.search(terms)
    if match:
        found.append((match.start(), 2, "countdown", match.group("when").strip()))
    if not found:
        return None
    _, _, kind, value = min(found, key=lambda row: (row[0], row[1]))
    return {"kind": kind, "value": value}


# ---- the destination rule -------------------------------------------------------------------------------
def _resolve_intent(intent, goal):
    """(intent key, where it came from). An unnamed ad asks for interest, not a purchase."""
    if intent is not None:
        key = INTENT_ALIASES.get(str(intent).strip().casefold())
        if key is None:
            raise Refusal(f"the ad's intent {intent!r} is not one of ready to buy, one product, interested, returning")
        return key, "named"
    if isinstance(goal, str) and GOAL_BUY.search(goal):
        return "ready_to_buy", "the ad's goal"
    return "interested", "the rule's default"


def choose_destination(intent, approved_terms, overrule=None):
    """The written intent rule: (kind, reason, rule kind, rule reason, chosen by 'rule' or 'owner').

    ready to buy -> checkout; one product -> that offer's page; interested but not ready -> a lead form;
    a returning visitor -> the approved offer's special terms, only when the approved offer holds terms.
    The owner may overrule the kind with `overrule`; the result then names both the chosen kind and the
    rule's own kind and reason.
    """
    if intent not in INTENT_RULE:
        raise Refusal(f"the ad's intent {intent!r} is not one of ready to buy, one product, interested, returning")
    kind, reason = INTENT_RULE[intent]
    if kind == "returning_offer" and not approved_terms:
        kind, reason = ("offer_page",
                        "The ad speaks to a returning visitor, but the approved offer holds no special terms, "
                        "so the visitor gets that offer's page.")
    rule_kind, rule_reason = kind, reason
    if overrule is None:
        return rule_kind, rule_reason, rule_kind, rule_reason, "rule"
    if not isinstance(overrule, str) or overrule not in DESTINATION_KINDS:
        raise Refusal(f"the owner's destination {overrule!r} is not one of {', '.join(DESTINATION_KINDS)}")
    if overrule == "returning_offer" and not approved_terms:
        raise Refusal("the owner asked for the returning offer, but the approved offer holds no special terms")
    return overrule, f"The owner chose {overrule} instead of {rule_kind}.", rule_kind, rule_reason, "owner"


def _destination_message(kind, reason):
    return _one_line(f"The page will go to {DESTINATION_WORDS[kind]}. {reason} Tell me if you want a different kind.")


# ---- the client's own confirmed site --------------------------------------------------------------------
def _host_of(value, *, allow_bare=False):
    """The host of an http(s) address (or a bare domain when `allow_bare`), without a leading www."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if "://" in text:
        scheme, _, rest = text.partition("://")
        if scheme.lower() not in ("http", "https"):
            return None
        host = rest.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    elif allow_bare and "/" not in text and "@" not in text and " " not in text:
        host = text
    else:
        return None
    host = host.rsplit("@", 1)[-1]
    if host.startswith("["):
        return None
    host = host.split(":", 1)[0].rstrip(".").lower()
    if not host or "." not in host:
        return None
    return host[4:] if host.startswith("www.") else host


def _same_site(host, site):
    return host == site or host.endswith("." + site)


def _confirmed_sites(offer):
    hosts = []
    for fact in offer.get("facts") or []:
        if fact.get("state") != "confirmed":
            continue
        found = [_host_of(fact.get("source"))]
        if fact.get("name") in SITE_FACT_NAMES:
            found.append(_host_of(fact.get("value"), allow_bare=True))
        for host in found:
            if host and host not in hosts:
                hosts.append(host)
    return hosts


def is_own_site(address, offer):
    """True only for an address on the client's own confirmed site: a confirmed F06 fact came from there."""
    host = _host_of(address)
    if not host:
        return False
    return any(_same_site(host, site) for site in _confirmed_sites(offer))


def brand_colours(offer):
    """The client's confirmed brand colours (lowercase hex), from F06's confirmed offer facts."""
    found = set()
    for fact in offer.get("facts") or []:
        if fact.get("state") != "confirmed" or fact.get("name") not in BRAND_COLOUR_NAMES:
            continue
        for match in HEX_IN_TEXT.findall(fact.get("value") or ""):
            found.add(match.lower())
    return found


# ---- reading the sources --------------------------------------------------------------------------------
def _read_offer(intake, client_id, run_id):
    """(the stored offer record, None) or (None, why the offer cannot be used yet)."""
    try:
        found = intake.offer(client_id, run_id)
    except Refusal as exc:
        return None, f"the confirmed offer cannot be read: {exc}"
    if found is None:
        return None, "the offer is not confirmed yet: confirm the offer with intake first"
    try:
        records.check("stored_record", found)
    except records.ContractError as exc:
        return None, f"the offer record is not readable: {exc}"
    if found["client_id"] != client_id:
        raise Refusal("the offer read belongs to another client")
    if found["kind"] != "offer" or found["run_id"] not in (run_id, None):
        return None, "intake holds no offer for this campaign"
    if not found["body"].get("confirmed"):
        return None, "the offer is not confirmed yet: confirm the offer with intake first"
    return found, None


def _ad_from_creative(creative):
    needs = []
    promise, offer = _word(creative.get("overlay")), _word(creative.get("approved_text"))
    if promise is None:
        needs.append("the creative record names no overlay: ask the owner for the ad's promise, word for word")
    if offer is None:
        needs.append("the creative record names no approved text: ask the owner for the ad's offer, word for word")
    return {"promise": promise, "offer": offer, "terms": None, "image": creative.get("image"),
            "colours": [], "intent": None, "link": None, "goal": creative.get("goal")}, needs


def _ad_from_supplied(supplied):
    if not isinstance(supplied, dict):
        raise Refusal("the supplied ad is not an object")
    needs = []
    promise, offer = _word(supplied.get("promise")), _word(supplied.get("offer"))
    if promise is None:
        needs.append("the ad's promise is missing: ask the owner for it, word for word")
    if offer is None:
        needs.append("the ad's offer is missing: ask the owner for it, word for word")
    terms = supplied.get("terms")
    if terms is not None and not isinstance(terms, str):
        raise Refusal("the ad's terms must be words or null")
    if isinstance(terms, str) and not terms.strip():
        terms = None
    text = supplied.get("text")
    if text is not None and not isinstance(text, str):
        raise Refusal("the ad's text must be words")
    if isinstance(text, str) and text.strip():
        for name, value in (("promise", promise), ("offer", offer), ("terms", terms)):
            if value is not None and _spaced(value) not in _spaced(text):
                needs.append(f"the ad's {name} does not stand word for word in the ad text supplied: "
                             f"ask the owner for the ad's own {name}")
    colours = supplied.get("colours")
    if colours is not None and (not isinstance(colours, list)
                                or any(not isinstance(c, str) or not HEX.fullmatch(c) for c in colours)):
        raise Refusal("the ad's colours must be hex colours such as #112233")
    link = supplied.get("link")
    if link is not None and not isinstance(link, str):
        raise Refusal("the ad's link must be an https address")
    if isinstance(link, str) and not link.strip():
        link = None
    return {"promise": promise, "offer": offer, "terms": terms, "image": supplied.get("image"),
            "colours": list(colours or []), "intent": supplied.get("intent"), "link": link,
            "goal": supplied.get("goal")}, needs


def _load_creative(client_id, run_id, creative, creative_id, store):
    if creative is not None:
        record = records.check("creative", creative)
    else:
        if store is None:
            raise Refusal("looking a creative record up by its id needs the store")
        record = store.get(client_id, "creative", creative_id)
        if record is None:
            return None
        records.check("creative", record)
    if record["client_id"] != client_id:
        raise Refusal("the creative record belongs to another client")
    if record["run_id"] != run_id:
        raise Refusal("the creative record belongs to another campaign")
    return record


def _checked_image(image):
    if image is None:
        return None
    schema, file = validate.resolve("common.json#/$defs/picture_ref", "common.json")
    problems = validate.problems(image, schema, file, "image")
    if problems:
        raise Refusal("the ad's image is not a media-library picture reference: " + "; ".join(map(str, problems)))
    return image


def _checked_address(address):
    schema, file = validate.resolve("common.json#/$defs/https_url", "common.json")
    if not isinstance(address, str) or validate.problems(address, schema, file, "address"):
        raise Refusal("the page address is not an https address")
    return address


def _ad_account_read_proven(access, client_id, binding_id):
    """(proven, why): F02's access report marks reading the ad account available."""
    if access is None:
        return False, "no access report is connected, so reading the ad account is not proven"
    try:
        report = access.report(client_id, binding_id)
    except Refusal as exc:
        return False, f"the access report is unavailable: {exc}"
    if report is None:
        return False, "the access report knows no way to read the ad account"
    try:
        records.check_shape("access_report", report)
    except records.ContractError:
        return False, "the access report could not be read"
    for row in report["operations"]:
        if row["operation"] == AD_READ_OPERATION and row["state"] == "available":
            return True, "the access report marks reading the ad account as available"
    return False, "the access report shows no proven way to read the ad account"


def _choose_ad(client_id, run_id, *, creative, creative_id, supplied_ad, store, ad_account_reader, account_proven):
    """(ad dict, ad_source, source_token, notes, needs)."""
    notes, needs = [], []
    if creative is not None or creative_id is not None:
        record = _load_creative(client_id, run_id, creative, creative_id, store)
        if record is None:
            needs.append(f"no creative record {creative_id!r} is stored for this campaign and client: "
                         "ask the owner for the ad")
            return None, "creative", None, notes, needs
        ad, found = _ad_from_creative(record)
        return ad, "creative", f"creative:{record['creative_id']}", notes, found
    if ad_account_reader is not None and account_proven:
        try:
            raw = ad_account_reader(client_id, run_id)
        except Refusal as exc:
            needs.append(f"the ad account could not be read: {exc}; ask the owner for the ad")
            return None, "ad_account", None, notes, needs
        if not isinstance(raw, dict):
            needs.append("the ad account returned no ad: ask the owner for the ad, word for word")
            return None, "ad_account", None, notes, needs
        ad, found = _ad_from_supplied(raw)
        return ad, "ad_account", "ad_account", notes, found
    if supplied_ad is not None:
        ad, found = _ad_from_supplied(supplied_ad)
        return ad, "supplied_ad", "supplied_ad", notes, found
    if ad_account_reader is not None:
        needs.append("no proven way to read the ad account and no ad was supplied: "
                     "ask the owner for the ad as text, image or link")
    else:
        needs.append("no ad was given: ask the owner for the ad as text, image or link")
    return None, None, None, notes, needs


def _scan_page(intake, client_id, offer_record, run_id, binding_id, address, own_site):
    """F06's page scan through its `offer.scan_page` action: (details or None, refused line or None)."""
    key = _digest([client_id, run_id, SCAN_ACTION, address, own_site])[:24]
    command = records.new(
        "command", client_id=client_id, workspace_id=offer_record["workspace_id"],
        location_id=offer_record["location_id"], run_id=run_id, command_id=f"adm-scan-{key}",
        request_key=f"adm-scan-{key}", source_channel="schedule", principal={"kind": "engine", "id": "admatch"},
        binding_id=binding_id, action=SCAN_ACTION, target={"kind": "offer", "id": run_id}, expected_revision=0,
        inputs={"address": address, "own_site": own_site}, approval_refs=[])
    try:
        answer = records.check("result", intake.handle(command))
    except Refusal as exc:
        return None, f"the page could not be scanned: {exc}"
    if answer["state"] != "done":
        return None, answer.get("message") or "the page scan did not answer"
    details = answer.get("details") or {}
    return details, details.get("refused")


def _clean_sections(items, notes):
    """Only kinds of sections: a short lowercase kind token, never words, code or markup from a page."""
    kept = []
    for item in items or []:
        kind = item.strip().lower() if isinstance(item, str) else ""
        if SECTION_KIND.fullmatch(kind):
            kept.append(kind)
        else:
            notes.append("a section from the scanned page was dropped because it is not a kind of section")
    return kept


# ---- the brief ------------------------------------------------------------------------------------------
def build_brief(client_id, run_id, *, intake, binding_id, host=None, store=None, access=None,
                creative=None, creative_id=None, supplied_ad=None, reference_address=None,
                intent=None, overrule=None, ad_account_reader=None):
    """Build the checked `ad_match_brief` for one ad and return it with what was kept, left out and asked.

    `intake`, `store`, `access` and `host` are F01's stand-ins or real modules; `ad_account_reader`, when the
    access report marks reading the ad account available, is a callable (client_id, run_id) -> ad words.
    Returns the result dict of `_outcome`: `brief` is the checked shape or None when `needs` asks for
    something. Raises Refusal for an invalid input or a conflicting cross-client record.
    """
    client_id = _named(client_id)
    for name, value in (("run_id", run_id), ("binding_id", binding_id)):
        if not isinstance(value, str) or not _ID.fullmatch(value):
            raise Refusal(f"{name} is not an id")
    needs, notes, left_out = [], [], []

    offer_record, why = _read_offer(intake, client_id, run_id)
    if offer_record is None:
        return _outcome(needs=[why])
    offer = offer_record["body"]

    proven, proof_line = _ad_account_read_proven(access, client_id, binding_id)
    ad, ad_source, source_token, ad_notes, ad_needs = _choose_ad(
        client_id, run_id, creative=creative, creative_id=creative_id, supplied_ad=supplied_ad, store=store,
        ad_account_reader=ad_account_reader, account_proven=proven)
    notes += ad_notes
    needs += ad_needs
    used = {"creative": "the campaign's own creative record", "supplied_ad": "the supplied ad",
            "ad_account": "the ad account"}.get(ad_source, "the supplied ad")
    if ad_source == "ad_account":
        ad_account = {"proven": True, "read": True, "line": "The ad account was read for this ad."}
    elif proven and ad_account_reader is not None and ad_source != "creative":
        ad_account = {"proven": True, "read": False,
                      "line": f"{proof_line}, but it gave no ad; {used} is used."}
    elif proven and ad_account_reader is None and ad_source != "creative":
        ad_account = {"proven": True, "read": False,
                      "line": f"{proof_line}, but no ad account reader is built here; {used} is used."}
    else:
        ad_account = {"proven": proven, "read": False, "line": f"{proof_line}; {used} is used."}
    if ad is None:
        return _outcome(source=None, ad_source=ad_source, ad_account=ad_account, needs=needs, notes=notes)

    promise, offer_word = ad["promise"], ad["offer"]
    approved_terms = offer.get("terms") if isinstance(offer.get("terms"), str) and offer["terms"].strip() else None
    ad_terms = ad["terms"]
    terms = None
    if ad_terms is not None:
        if approved_terms is None:
            needs.append("the ad states terms and the approved offer holds none: "
                         "ask the owner to confirm the offer terms first")
        elif _spaced(ad_terms) != _spaced(approved_terms):
            needs.append("the ad's terms differ from the approved offer terms: ask the owner which terms are approved")
        else:
            terms = ad_terms
    else:
        terms = approved_terms
    style = offer_style(terms) if terms is not None else None
    ad_style = offer_style(" ".join(part for part in (promise, offer_word, ad_terms) if part))
    if ad_style is not None and ad_style != style:
        needs.append("the ad names an offer style (a promo code, deadline or countdown) the approved offer "
                     "terms do not hold: ask the owner to approve those terms first")

    image = _checked_image(ad["image"]) if ad.get("image") is not None else None
    brand = brand_colours(offer)
    colours, outside = [], []
    for colour in ad["colours"]:
        (colours if colour.lower() in brand else outside).append(colour)
    for colour in outside:
        left_out.append({"kind": "colour", "value": colour,
                         "why": "not one of the client's confirmed brand colours"})
    if ad["colours"] and not brand:
        notes.append("the client has no confirmed brand colour, so no ad colour was kept")

    intent_key, intent_from = _resolve_intent(intent if intent is not None else ad.get("intent"), ad.get("goal"))
    kind, reason, rule_kind, rule_reason, chosen_by = choose_destination(intent_key, approved_terms, overrule)
    destination = {"kind": kind, "reason": reason, "chosen_by": chosen_by, "rule_kind": rule_kind,
                   "rule_reason": rule_reason, "intent": intent_key, "intent_from": intent_from}

    address = reference_address if reference_address is not None else ad.get("link")
    reference, section_order, confirmed_facts = None, [], []
    if address is not None:
        address = _checked_address(address)
        own = is_own_site(address, offer)
        details, refused = _scan_page(intake, client_id, offer_record, run_id, binding_id, address, own)
        if details is not None:
            section_order = _clean_sections(details.get("section_order"), notes)
            facts = details.get("facts") or []
            if own:
                for fact in facts:
                    if fact["state"] == "confirmed":
                        confirmed_facts.append({"name": fact["name"], "value": fact["value"],
                                                "source": fact["source"], "state": "confirmed"})
                    else:
                        why_left = {"unconfirmed": "not confirmed by the owner yet",
                                    "old": "marked old by intake",
                                    "not_found": "not found on the page"}.get(fact["state"], "not confirmed")
                        left_out.append({"kind": "fact", "name": fact["name"], "value": fact["value"],
                                         "source": fact["source"], "state": fact["state"], "why": why_left})
                if confirmed_facts:
                    notes.append(f"{len(confirmed_facts)} confirmed fact(s) of the client's own page were reused "
                                 "with their source address")
            elif facts:
                notes.append("facts from another company's page were not kept: only the order and kind of its "
                             "sections is kept")
        reference = {"address": address, "own_site": own, "section_order": list(section_order), "refused": refused}
        if refused:
            notes.append(f"the page scan refused: {refused}")

    source_parts = [part for part in (source_token, address) if part]
    source = "; ".join(source_parts) if source_parts else None
    if promise is None or offer_word is None or needs:
        return _outcome(source=source, ad_source=ad_source, ad_account=ad_account, destination=destination,
                        offer_style=style, confirmed_facts=confirmed_facts, left_out=left_out,
                        section_order=section_order, reference=reference, intent=intent_key, needs=needs,
                        notes=notes)
    brief = records.check_shape("ad_match_brief", {
        "promise": promise, "offer": offer_word, "terms": terms, "offer_style": style, "colours": colours,
        "image": image, "destination_kind": kind, "destination_reason": _one_line(reason),
        "section_order": section_order, "source": source})
    file = None
    if host is not None:
        content = (json.dumps(brief, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
        file = host.keep_file(client_id, run_id, BRIEF_FILE, content)
        if host.fetch_file(client_id, run_id, file) != content:
            raise NotAvailable("the stored ad-match.json did not read back as it was written")
        shown = host.message_owner(client_id, _destination_message(kind, reason),
                                   message_key="adm-dest-" + _digest([client_id, run_id, kind, reason])[:16])
        notes.append(f"the destination choice was shown to the owner ({shown['state']})")
    return _outcome(brief=brief, file=file, source=source, ad_source=ad_source, ad_account=ad_account,
                    destination=destination, offer_style=style, confirmed_facts=confirmed_facts,
                    left_out=left_out, section_order=section_order, reference=reference, intent=intent_key,
                    needs=needs, notes=notes)

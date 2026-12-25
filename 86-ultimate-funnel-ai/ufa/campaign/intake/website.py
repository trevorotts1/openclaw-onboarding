"""Read a business's own website with plain web requests and no browser script (F06-A4).

The home page and a small fixed number of pages it links to on the same site are fetched by one
plain HTTPS request each, inside a short time limit, after the site's robots file allows the page.
Only what the page itself states is kept: a colour or a logo the page does not give is recorded
"not found", never guessed. Every fact carries the address it came from and stays unconfirmed
until the owner confirms or corrects it. A page on another company's site gives only the order and
kinds of its sections; no text, image, logo, colour or code of that company is kept.

Tests pass a `fetch(url)` of saved pages, so nothing here touches the network in a test.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urldefrag, urljoin, urlsplit
from urllib.request import Request, urlopen

from . import rules

AGENT = "UltimateFunnelBot"
MAX_PAGES = 4          # the home page and up to three pages it links to on the same site
MAX_BYTES = 400_000    # the most of one page that is read
TIME_LIMIT = 10        # seconds, for the whole scan
REQUEST_TIMEOUT = 5    # seconds, for one request
HEX = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

SECTION_WORDS = (
    (("hero", "banner", "masthead"), "hero"),
    (("nav", "menu", "navigation"), "nav"),
    (("benefit", "benefits", "feature", "features"), "benefits"),
    (("story", "about"), "story"),
    (("offer", "offers", "pricing", "plan", "plans", "package", "packages", "product", "products"), "offer"),
    (("proof", "testimonial", "testimonials", "review", "reviews", "result", "results"), "proof"),
    (("faq", "faqs", "question", "questions"), "faq"),
    (("form", "forms", "signup", "sign-up", "sign up", "opt-in", "optin", "register"), "form"),
    (("close", "cta"), "close"),
    (("footer",), "footer"),
)
TAG_KINDS = {"header": "hero", "nav": "nav", "footer": "footer", "form": "form"}


@dataclass(frozen=True)
class Answer:
    """What one plain web request came back with. No answer yet: raise `FetchFailed`."""
    status: int
    content_type: str
    text: str


class FetchFailed(Exception):
    """The plain request failed: a refused connection, a timeout, a redirect loop or no answer."""


class TimeLimit(Exception):
    """The scan used up its short time limit."""


class _Within:
    """The one allowance of time for a whole scan; each request gets what is left of it."""

    def __init__(self, seconds, now):
        self.seconds, self.now, self.started = seconds, now, None

    def left(self):
        if self.started is None:
            self.started = self.now()
        return self.seconds - (self.now() - self.started).total_seconds()

    def check(self):
        if self.left() <= 0:
            raise TimeLimit("the page took longer than the time limit")


def _now_utc():
    return datetime.now(timezone.utc)


def default_fetch(url, timeout=REQUEST_TIMEOUT):
    """One plain HTTPS request, no browser and no script run. Returns an Answer; no answer raises FetchFailed."""
    request = Request(url, headers={"User-Agent": f"{AGENT}/1.0 (plain HTTPS request; no browser)", "Accept": "text/html"})
    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310 - the caller checks the https scheme
            body = response.read(MAX_BYTES + 1)
            charset = response.headers.get_content_charset() or "utf-8"
            return Answer(response.status, response.headers.get_content_type(), body[:MAX_BYTES].decode(charset, "replace"))
    except HTTPError as exc:
        return Answer(exc.code, exc.headers.get_content_type() if exc.headers else "", "")
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        raise FetchFailed(str(exc)) from None


def bot_check(headers):
    """Whether Cloudflare answered with its own "are you a person" page in place of the site's: it marks that answer itself.
    Nobody goes round such a check: the page behind it stays unread, be it there or not."""
    return bool(headers) and headers.get("cf-mitigated") == "challenge"


# ---- robots.txt ------------------------------------------------------------------------------------
def robots_allows(text, path, agent=AGENT):
    """Whether the site's robots file allows `path` for `agent`. Longest matching rule wins; a tie allows.

    The group naming `agent` is used when the file has one, else the `*` group. No rule means allowed.
    """
    groups, agents, rules_ = [], [], []
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, value = (part.strip() for part in line.split(":", 1))
        field = field.lower()
        if field == "user-agent":
            if rules_:
                groups.append((agents, rules_))
                agents, rules_ = [], []
            agents.append(value.lower())
        elif field in ("allow", "disallow") and agents:
            rules_.append((field == "allow", value))
    if agents:
        groups.append((agents, rules_))
    mine = [group for names, group in groups if agent.lower() in names]
    chosen = mine if mine else [group for names, group in groups if "*" in names]
    best, allowed = -1, True
    for is_allow, prefix in [rule for group in chosen for rule in group]:
        if prefix and path.startswith(prefix):
            if len(prefix) > best or (len(prefix) == best and is_allow):
                best, allowed = len(prefix), is_allow
    return allowed


# ---- one page, read with the standard HTML parser ---------------------------------------------------
def _squash(text):
    return " ".join(text.split())


class _Page(HTMLParser):
    """One saved page read into plain lists. Never runs a script; text inside scripts is not page text."""

    SKIP = {"script", "style", "noscript", "template", "svg"}
    HEADINGS = {"h1", "h2", "h3", "h4"}
    SECTIONS = {"header", "nav", "section", "article", "footer", "aside", "form"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip, self.in_style, self._style, self._json, self._heading = 0, False, [], None, None
        self.styles, self.style_blocks, self.images, self.metas = [], [], [], []
        self.json_ld, self.headings, self.sections, self._visible = [], [], [], []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        attrs = {k.lower(): (v or "") for k, v in attrs}
        tag = tag.lower()
        if tag in ("style", "script"):
            self.skip += 1
            if tag == "style":
                self.in_style, self._style = True, []
            elif attrs.get("type", "").lower() == "application/ld+json":
                self._json = []
            return
        if tag in self.SKIP:
            self.skip += 1
            return
        if self.skip:
            return
        if "style" in attrs:
            self.styles.append(attrs["style"])
        if tag == "img":
            self.images.append(attrs)
        elif tag == "meta":
            self.metas.append(attrs)
        elif tag in self.HEADINGS:
            self._heading = []
        elif tag in self.SECTIONS:
            if self.depth == 0:
                self.sections.append([tag, attrs, None])
            self.depth += 1

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("style", "script"):
            if self.skip:
                self.skip -= 1
            if tag == "style" and self.in_style:
                self.style_blocks.append("".join(self._style))
                self.in_style, self._style = False, []
            elif tag == "script" and self._json is not None:
                text = "".join(self._json).strip()
                if text:
                    self.json_ld.append(text)
                self._json = None
            return
        if tag in self.SKIP:
            if self.skip:
                self.skip -= 1
            return
        if self.skip:
            return
        if tag in self.SECTIONS and self.depth:
            self.depth -= 1
        if tag in self.HEADINGS and self._heading is not None:
            heading = _squash("".join(self._heading))
            if heading:
                self.headings.append(heading)
                for section in reversed(self.sections):
                    if section[2] is None:
                        section[2] = heading
                        break
            self._heading = None

    def handle_data(self, data):
        if self.skip:
            if self.in_style:
                self._style.append(data)
            elif self._json is not None:
                self._json.append(data)
            return
        self._visible.append(data)
        if self._heading is not None:
            self._heading.append(data)

    def close(self):
        super().close()
        self.text = _squash(" ".join(self._visible))


def _colours_from(text):
    """Only colours the page declares as its brand's: a brand/primary/accent/theme custom property."""
    found = []
    for match in re.finditer(r"--[A-Za-z0-9_-]*(?:brand|primary|accent|theme)[A-Za-z0-9_-]*\s*:\s*(#[0-9a-fA-F]{3,6})", text):
        found.append(match.group(1))
    return [_expand(c) for c in found if HEX.match(c)]


def _expand(colour):
    return colour.lower() if len(colour) == 7 else "#" + "".join(c * 2 for c in colour[1:]).lower()


def _kind_of(tag, attrs, heading):
    """A section's kind from its own markers only: class, id, data-section, a heading, or its tag."""
    words = " ".join([attrs.get("class", ""), attrs.get("id", ""), attrs.get("data-section", "")]).lower()
    for names, kind in SECTION_WORDS:
        if any(re.search(r"(?<![a-z])" + re.escape(name) + r"(?![a-z])", words) for name in names):
            return kind
    for names, kind in SECTION_WORDS:
        if heading and any(re.search(r"(?<![a-z])" + re.escape(name) + r"(?![a-z])", heading.lower()) for name in names):
            return kind
    return TAG_KINDS.get(tag, "section")


def section_order(page):
    """The kinds of the page's sections in page order. No text of the page is kept."""
    order = [_kind_of(tag, attrs, heading or "") for tag, attrs, heading in page.sections]
    return order or [_kind_of("section", {}, h) for h in page.headings[:4]]


def _json_ld_products(page):
    names = []
    for text in page.json_ld:
        try:
            found = json.loads(text)
        except ValueError:
            continue
        items = found if isinstance(found, list) else found.get("@graph", [found]) if isinstance(found, dict) else []
        for item in items:
            if not isinstance(item, dict):
                continue
            kind = item.get("@type")
            kinds = kind if isinstance(kind, list) else [kind]
            if any(k in ("Product", "Offer", "Service", "Course") for k in kinds):
                name = item.get("name") or (item.get("itemOffered") or {}).get("name")
                if isinstance(name, str) and name.strip():
                    names.append(_squash(name))
    return names


def read_tone(text):
    """A plain first reading of the writing's tone from how it is written. Always shown to the owner to confirm."""
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    words = re.findall(r"[A-Za-z']+", text)
    if not sentences or not words:
        return None
    average = len(words) / len(sentences)
    second = len(re.findall(r"(?i)\b(you|your|yours)\b", text))
    contractions = len(re.findall(r"(?i)\b\w+'(?:t|ll|re|ve|m|d)\b", text))
    exclaims = text.count("!")
    if average <= 16 and second >= 2 and (contractions or exclaims):
        return "conversational"
    if average >= 10 and second == 0 and not contractions and not exclaims:
        return "formal"
    if exclaims >= 2 and second:
        return "enthusiastic"
    if second >= 2:
        return "direct"
    return "plain"


def read_page(url, html, *, own_site):
    """Facts and section order read from one page. Facts are unconfirmed, each with `url` as its source.

    Never guesses: a logo or brand colour the page does not state is a `not_found` fact, with `url`
    as the place it was looked for. `own_site` false keeps only the section order.
    """
    page = _Page()
    page.feed(html)
    page.close()
    order = section_order(page)
    if not own_site:
        return [], order
    facts = []
    logo = None
    for img in page.images:
        words = " ".join([img.get("src", ""), img.get("class", ""), img.get("id", ""), img.get("alt", "")]).lower()
        if "logo" in words and img.get("src"):
            logo = urljoin(url, img["src"])
            break
    facts.append(rules.make_fact("logo", logo, url, "unconfirmed") if logo else rules.not_found("logo", url))

    colours = []
    for meta in page.metas:
        if meta.get("name", "").lower() == "theme-color" and HEX.match(meta.get("content", "").strip()):
            colours.append(_expand(meta["content"].strip()))
    for style in page.styles + page.style_blocks:
        colours += _colours_from(style)
    seen = []
    for colour in colours:
        if colour not in seen:
            seen.append(colour)
    facts += [rules.make_fact("brand_colour", c, url, "unconfirmed") for c in seen] or [rules.not_found("brand_colour", url)]

    tone = read_tone(page.text)
    facts.append(rules.make_fact("tone_of_writing", tone, url, "unconfirmed") if tone else rules.not_found("tone_of_writing", url))

    products = []
    offered = [heading for tag, attrs, heading in page.sections if heading and _kind_of(tag, attrs, heading) in ("offer", "benefits")]
    for name in _json_ld_products(page) + offered:
        if name not in products and len(products) < 12:
            products.append(name)
    facts += [rules.make_fact("product_or_offer", name, url, "unconfirmed") for name in products] or [rules.not_found("product_or_offer", url)]
    return facts, order


# ---- the scan ---------------------------------------------------------------------------------------
def _read(url, own_site, fetch, clock):
    """One page read inside the time limit, robots first. A dict: ok, facts, order, refused, html."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return {"ok": False, "facts": [], "order": [], "refused": "Only an https page can be read.", "html": ""}
    try:
        clock.check()
        robots = fetch(f"https://{parts.netloc}/robots.txt")
        if robots.status in (401, 403):
            return {"ok": False, "facts": [], "order": [], "refused": "The site's robots file does not allow this page to be read.", "html": ""}
        if robots.status >= 500:
            return {"ok": False, "facts": [], "order": [], "refused": "The site's robots file could not be read, so nothing was read.", "html": ""}
        if 200 <= robots.status < 300 and not robots_allows(robots.text, parts.path or "/"):
            return {"ok": False, "facts": [], "order": [], "refused": "The site's robots file does not allow this page to be read.", "html": ""}
        clock.check()
        answer = fetch(url)
    except TimeLimit:
        return {"ok": False, "facts": [], "order": [], "refused": "The page did not answer within the time limit, so nothing was read.", "html": ""}
    except FetchFailed:
        return {"ok": False, "facts": [], "order": [], "refused": "The page could not be reached, so nothing was read.", "html": ""}
    if answer.status != 200:
        return {"ok": False, "facts": [], "order": [], "refused": f"The page answered {answer.status}, so nothing was read.", "html": ""}
    if "html" not in (answer.content_type or "").lower():
        return {"ok": False, "facts": [], "order": [], "refused": "The address is not an HTML page, so nothing was read.", "html": ""}
    facts, order = read_page(url, answer.text, own_site=own_site)
    return {"ok": True, "facts": facts, "order": order, "refused": None, "html": answer.text}


def scan_page(address, own_site, fetch, *, now=_now_utc, time_limit=TIME_LIMIT):
    """Read one page, with robots respected and one short time limit.

    Returns {"facts", "section_order", "refused", "visited"}: `refused` is None or one plain line,
    and facts and section_order are empty when nothing was read.
    """
    read = _read(address, own_site, fetch, _Within(time_limit, now))
    return {"facts": read["facts"], "section_order": read["order"], "refused": read["refused"],
            "visited": [address] if read["ok"] else []}


def _links(html, base, host):
    """Same-site page links on `base`'s host, in page order, without fragments or repeats."""
    found = []
    for href in re.findall(r"(?i)<a\b[^>]*\bhref\s*=\s*[\"']([^\"']+)[\"']", html):
        link = urldefrag(urljoin(base, href))[0]
        parts = urlsplit(link)
        if parts.scheme in ("http", "https") and parts.hostname == host and link not in found and link != urldefrag(base)[0]:
            found.append(link)
    return found


def scan_site(address, fetch, *, now=_now_utc, time_limit=TIME_LIMIT, max_pages=MAX_PAGES):
    """The home page and up to `max_pages - 1` pages it links to on the same site.

    Each page is checked against robots and read once, in page order, inside one time limit. A page
    that fails or is refused is reported, never filled in; the pages already read are kept.
    """
    clock = _Within(time_limit, now)
    home = _read(address, True, fetch, clock)
    if not home["ok"]:
        return {"facts": [], "section_order": [], "refused": home["refused"],
                "pages": [{"address": address, "read": False, "why": home["refused"]}]}
    pages = [{"address": address, "read": True, "why": None}]
    facts = list(home["facts"])
    host = urlsplit(address).hostname
    for link in _links(home["html"], address, host)[:max(0, max_pages - 1)]:
        if clock.left() <= 0:
            pages.append({"address": link, "read": False, "why": rules.line("the time limit was reached before this page was read")})
            break
        one = _read(link, True, fetch, clock)
        if not one["ok"]:
            pages.append({"address": link, "read": False, "why": one["refused"]})
            continue
        facts = rules.merge_facts(facts, one["facts"])
        pages.append({"address": link, "read": True, "why": None})
    refused = next((p["why"] for p in pages if not p["read"]), None)
    return {"facts": facts, "section_order": home["order"], "refused": refused, "pages": pages}

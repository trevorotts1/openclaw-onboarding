"""TEST-ONLY: the browser Skill 71's own checkers open, played on a machine that has none.

It reads the page's words, buttons and pictures from the file it is sent to, and answers the rest (sizes, colours, gaps)
as a page with nothing wrong in its drawing. What the page says and does is therefore judged by the real checkers.
"""
import io
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

from PIL import Image

BLOCKS = set("address article aside blockquote br dd div dl dt fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6 header hr li main ol p section ul".split())
VOID = set("area base br col embed hr img input link meta source track wbr".split())
SILENT = set("head script style template noscript svg title textarea select".split())


class TimeoutError(Exception):  # noqa: A001 - the name the real module gives it
    pass


class Seen(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.open, self.words, self.pictures, self.items = [], [], [], []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = {name: value or "" for name, value in attrs}
        hidden = tag in SILENT or "hidden" in attrs or "display:none" in attrs.get("style", "").replace(" ", "")
        above = self.open[-1] if self.open else {"hidden": False, "marks": set(), "items": []}
        marks = above["marks"] | {f"{name}={attrs[name]}" for name in ("data-brand", "data-slot", "data-block") if name in attrs}
        here = {"tag": tag, "hidden": hidden or above["hidden"], "marks": marks, "items": list(above["items"])}
        if tag in BLOCKS:
            self.words.append("\n")
        if not here["hidden"]:
            if tag == "img":
                self.pictures.append({"src": attrs.get("src", ""), "slot": attrs.get("data-image-slot"), "founder": "data-slot=founder" in marks,
                                      "logo": "data-brand=logo" in marks, "complete": True, "visible": True, "width": 1440})
            if re.fullmatch("h[1-6]|a|button|input", tag) or "data-block" in attrs:
                here["items"].append({"tag": tag, "action": tag in ("a", "button", "input"), "block": attrs.get("data-block"), "text": attrs.get("value", ""),
                                      "stays": "data-block=sticky-phone-button" in marks})
                self.items.append(here["items"][-1])
        if tag not in VOID:
            self.open.append(here)

    def handle_endtag(self, tag):
        if tag in BLOCKS:
            self.words.append("\n")
        at = next((n for n in range(len(self.open) - 1, -1, -1) if self.open[n]["tag"] == tag), None)
        if at is not None:
            del self.open[at:]

    def handle_data(self, data):
        if self.open and not self.open[-1]["hidden"]:
            self.words.append(data)
            for item in self.open[-1]["items"]:
                item["text"] += data


def box(top, height=60):
    return {"left": 20, "top": top, "right": 370, "bottom": top + height}


class Page:
    def __init__(self, viewport):
        self.size, self.context = viewport, None

    def goto(self, url, **_):
        self.html = Path(unquote(urlsplit(url).path)).read_text(encoding="utf-8")

    def set_viewport_size(self, size):
        self.size = size

    def evaluate(self, script, _given=None):
        name = next((key for module in list(sys.modules.values()) for key, value in vars(module).items()
                     if key.endswith("_JS") and value is script), None)
        return getattr(self, name.lower())() if name else None

    def eager_js(self):
        return None
    scroll_js = eager_js

    def _nothing(self):
        return []
    colors_js = placeholder_js = mobile_text_js = mobile_buttons_js = composition_js = _nothing

    def fonts_js(self):
        return {"bad": [], "unavailable": []}

    def logo_js(self):
        return {"found": True, "visible": True}

    def images_js(self):
        return {"imgs": Seen(self.html).pictures, "slots": []}

    def founder_js(self):
        return {"present": False}

    def overflow_js(self):
        return {"scrollWidth": self.size["width"], "innerWidth": self.size["width"], "clipped": []}
    wrap_js = overflow_js

    def innertext_js(self):
        return re.sub(r"[ \t]*\n\s*", "\n", re.sub(r"[ \t]+", " ", "".join(Seen(self.html).words)))

    def layout_js(self):
        return {"sections": [], "siblingGroups": [], "ctas": [], "contentImages": []}

    def lab_js(self):
        return {"load_seconds": 1.0, "page_jump": 0.0}

    def phone_js(self):
        """One thing under the other: the headline and the first button are among the first, so they stand on the first screen."""
        return [{**item, **box(20 * n, 15), "look": "gold"} for n, item in enumerate(Seen(self.html).items)]

    def measure_js(self):
        button = {"name": "a.sl-cta", "box": box(300), "stays": False, "prose": False, "button": True, "focus": ["outline: 3px solid gold"]}
        return {"width": self.size["width"], "height": self.size["height"], "page_height": 844, "texts": [], "gaps": [], "pictures": [], "blocks": [],
                "targets": [button], "headline": box(90), "hidden_controls": 0, "embeds": 0}

    def screenshot(self, clip=None, **_):
        size = clip or {"width": self.size["width"], "height": self.size["height"]}
        out = io.BytesIO()
        Image.new("RGB", (int(size["width"]), int(size["height"])), "white").save(out, "PNG")
        return out.getvalue()

    def _quiet(self, *_, **__):
        return None
    wait_for_function = add_style_tag = emulate_media = _quiet


class Picture:
    """The client's media library: the bytes D13's fixture gave each address."""
    ok, status = True, 200

    def __init__(self, url):
        name = url.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        copy = re.fullmatch(r"(IMG-\d+)-(\w+)", name)
        self._bytes = f"copy:{copy[1]}:{copy[2]}:{url.rsplit('.', 1)[-1]}".encode() if copy else b"approved:logo" if name == "logo" else f"approved:{name}".encode()

    def body(self):
        return self._bytes


class Context:
    def __init__(self, viewport):
        self.pages, self.request = [Page(viewport)], self
        self.pages[0].context = self

    def get(self, url, **_):
        return Picture(url)

    def new_cdp_session(self, _page):
        return self

    def send(self, *_):
        return None
    close = send


class sync_playwright:  # noqa: N801 - the name the real module gives it
    def __enter__(self):
        self.chromium = self
        return self

    def __exit__(self, *_):
        return False

    def launch_persistent_context(self, _folder, viewport=None, **_):
        return Context(viewport)

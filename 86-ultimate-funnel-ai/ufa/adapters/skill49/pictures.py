"""Picture one step page as Skill 71's look pictures a page it built. look.py runs this as a child process.

    pictures.py <Skill 71's scripts folder> <look folder> <page.html>

The screens and the way the shared popup form is opened are visual_check.py's own (render, open_form_page); nothing
about them is repeated here. Leaves render/full-390/390.png and render/full-1440/1440.png in the look folder and, for
a page with that form, form-390 and form-1440. A page whose own stylesheet is missing is not pictured: render_page.py
notices only an image that is. Exit 0: every picture was made. Exit 1: one was not, and why.
"""
import contextlib
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

# open_form_page answers None for a page with no popup form and for a form it cannot open: this tells them apart.
POPUP_FORM = re.compile(rb"<\w[^>]*\bsl-popup-overlay\b")


class Links(HTMLParser):
    """The first <base href> of a page and the stylesheets it links to."""
    base, sheets = "", ()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        href = (attrs.get("href") or "").strip()
        if tag == "base":
            self.base = self.base or href
        elif tag == "link" and href and "stylesheet" in (attrs.get("rel") or "").lower().split():
            self.sheets += (href,)


def missing_stylesheets(page):
    """The page's own stylesheets that are not there. An outside address (https) is not looked at.
    shortcut: <link> only, as render_page.py looks at <img> only; add @import when a step page uses it."""
    links = Links()
    links.feed(page.read_text(encoding="utf-8", errors="replace"))
    folder, missing = urljoin(page.resolve().as_uri(), links.base), []
    for href in links.sheets:
        place = urlsplit(urljoin(folder, href))
        if place.scheme == "file" and not place.netloc and not Path(unquote(place.path)).is_file():
            missing.append(href)
    return missing


def main(scripts, look_dir, page):
    sys.path.insert(0, scripts)
    import visual_check
    look_dir, page = Path(look_dir), Path(page)
    with contextlib.redirect_stderr(sys.stdout):  # where render_page.py says why
        try:
            missing = missing_stylesheets(page)
            if missing:
                raise visual_check.Refusal("the page's own stylesheet is missing: " + ", ".join(missing))
            visual_check.render(look_dir, "full", page)
            if POPUP_FORM.search(page.read_bytes()):
                opened = visual_check.open_form_page(look_dir, page)
                if opened is None:
                    raise visual_check.Refusal("the popup form of this page could not be opened")
                visual_check.render(look_dir, "form", opened)
        except visual_check.Refusal as exc:
            print(f"FAIL: {exc}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))

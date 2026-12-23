"""Picture one step page as Skill 71's look pictures a page it built. look.py runs this as a child process.

    pictures.py <Skill 71's scripts folder> <look folder> <page.html>

The screens and the way the shared popup form is opened are visual_check.py's own (render, open_form_page); nothing
about them is repeated here. Leaves render/full-390/390.png and render/full-1440/1440.png in the look folder and, for
a page with that form, form-390 and form-1440. Exit 0: every picture was made. Exit 1: one was not, and why.
"""
import contextlib
import re
import sys
from pathlib import Path

# open_form_page answers None for a page with no popup form and for a form it cannot open: this tells them apart.
POPUP_FORM = re.compile(rb"<\w[^>]*\bsl-popup-overlay\b")


def main(scripts, look_dir, page):
    sys.path.insert(0, scripts)
    import visual_check
    look_dir, page = Path(look_dir), Path(page)
    with contextlib.redirect_stderr(sys.stdout):  # where render_page.py says why
        try:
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

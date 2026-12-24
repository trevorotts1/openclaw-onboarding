"""Picture one page the way Skill 71's look pictures a page it built. The adapter runs this as a child process.

    pictures.py <Skill 71's scripts folder> <folder> <page.html>

Writes <folder>/render/full-390/390.png and full-1440/1440.png and, when the page carries the shared popup form, the
open form as form-390 and form-1440. Exit 0: every picture was made. Exit 1: one could not be made, and why.
"""
import sys
from pathlib import Path


def main(scripts, folder, page):
    sys.path.insert(0, scripts)
    import visual_check
    folder, page = Path(folder), Path(page)
    try:
        visual_check.render(folder, "full", page)
        form = visual_check.open_form_page(folder, page)
        if form:
            visual_check.render(folder, "form", form)
    except visual_check.Refusal as exc:
        print(f"FAIL: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))

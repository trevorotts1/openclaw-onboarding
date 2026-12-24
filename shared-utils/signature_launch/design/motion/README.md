# Motion kit

**Component:** `motion` · **Owner:** S71 · **Used by:** design system 2 (`design_system: 2`) only. A design system 1 page never carries it.

Sections fade and rise a little as they enter the screen, the stay-on-screen phone button appears after the first screen, and buttons and links have a hover look and a keyboard-focus look.

**Words are visible first.** A rule that hides something needs the class `sl-motion-wait`, and only the running script puts that class on an element. If the script never runs, nothing on the page is hidden. Never write that class into a page's HTML.

## Files

- `motion.css`: the stylesheet. Colors, spaces, durations and easings are the variables of `tokens.page_css()` with the foundation on.
- `motion.js`: the script, under 2 KB, with no library and nothing loaded from anywhere.
- `tests/`: the tests, with a small stand-in page for the script.

## Putting it on a page

Both files go into the page as they are:

```html
<style>/* motion.css, after page_css() and the section styles */</style>
<script data-sl-motion="soft">/* motion.js */</script>
```

| Mark in the page | Meaning |
|---|---|
| `data-sl-motion` on the kit's own script | The level: the `motion` value of the art direction (`none`, `soft`, `lively`). Missing or unknown means `none`. |
| `data-section` | A section. A section inside a section moves with the outer one. |
| `data-block="sticky-phone-button"` | The stay-on-screen phone button. |
| `data-appears="from_start"` on that button | The conversion plan wants it there from the start (`sticky_button.appears`), so it is never held back. |

| Level | Sections | Phone button | Buttons on hover |
|---|---|---|---|
| `none` | still | appears after the first screen, without a fade | change at once |
| `soft` | fade and rise 16 px | fades in after the first screen | ease in |
| `lively` | fade and rise 32 px | fades in after the first screen | ease in and lift 2 px |

## When it starts

Once, on the first of these: Convert and Flow's `hydrationDone` event, sent from the document or the window, or the page's `load` event. `load` is used and not `DOMContentLoaded`, because `DOMContentLoaded` comes before the page builder has finished with the page. If the page is already loaded when the script runs, it starts right away. A second event, or a second copy of the kit, does nothing.

A section that is on the screen at the start is never hidden. A section further away waits unseen, comes in once and stays.

## Less motion

Every transition and every move sits inside `prefers-reduced-motion: no-preference`. A visitor who asked for less motion gets none: sections are simply there, and the phone button still appears after the first screen, without a fade.

A tool that takes a picture of a page should ask for reduced motion too. Otherwise a section can be caught halfway through its fade.

## Failure behavior

Everything that can fail leaves the page visible: no script, no start event, no level, an unknown level, or a browser without `IntersectionObserver`.

## Tests

From the repository root:

```bash
python3 -m unittest discover -s shared-utils/signature_launch/design/motion -p "test_*.py" -v
```

They read the stylesheet rule by rule, run the real script in Node on the stand-in page (`tests/page_stub.js`), and put a page with the kit through Skill 6's `classify_page_from_html` and `lint_ghl_fragment`. They open no browser.

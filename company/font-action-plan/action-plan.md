# Font Action Plan — Steady Week Studio

Three Google Fonts carry the whole page: **Fraunces** for display, **EB Garamond** for body,
**Karla** for accent. None of the three is on the banned list (no Inter, Arial,
Helvetica, Helvetica Neue, Roboto, Open Sans, system-ui, -apple-system,
BlinkMacSystemFont, Segoe UI, and no sans-serif-only stack). Each family is loaded
from Google Fonts with one `css2` request and `display=swap`, with a named-font
fallback stack behind it.

## Typefaces

| Role | Family | Weights loaded | css2 request | Fallback stack |
| --- | --- | --- | --- | --- |
| Display | Fraunces | 600, 700 | `https://fonts.googleapis.com/css2?family=Fraunces:wght@600;700&display=swap` | Fraunces, Georgia, serif |
| Body | EB Garamond | 400, 500, 600 | `https://fonts.googleapis.com/css2?family=EB+Garamond:wght@400;500;600&display=swap` | EB Garamond, Georgia, serif |
| Accent | Karla | 500, 700 | `https://fonts.googleapis.com/css2?family=Karla:wght@500;700&display=swap` | Karla, Verdana, sans-serif |

- **Fraunces (display):** headlines and section titles. Warm, editorial, hand-set
  confidence that can hold a full sentence without shouting.
- **EB Garamond (body):** paragraphs, the story sections, the founder's letter, and
  list copy. A narrow, bookish old-style serif with open counters, so section 2's
  lines still fit at least 30 characters on a phone and stay comfortable for a
  tired reader.
- **Karla (accent):** buttons, eyebrows, small labels, and form field labels.
  Friendly grotesque that keeps action words plain and human against the serifs.

## Buttons

Every button on the page is an in-page anchor to `#sl-interest`. There are no
off-page button links and no secondary destinations.

| # | Section | Button words | Leads to |
| --- | --- | --- | --- |
| 1 | 1 — Hero | Get My Steady Week | #sl-interest |
| 2 | 2A | Show Me How the Week Works | #sl-interest |
| 3 | 4A | Stop Work Without Guilt | #sl-interest |
| 4 | 5 | Start My Steady Week | #sl-interest |
| 5 | 7 | Get My Steady Week | #sl-interest |
| 6 | 9 | Yes — Give Me a Steady Week | #sl-interest |
| 7 | 11 — Closing | Get My Steady Week | #sl-interest |

## Button styling

- Button text is set in **Karla 700** (uppercase eyebrow labels in Karla 500–700),
  never in the body or display serif.
- Buttons sit at or above the body text size; letter-spacing stays at or below
  0.02em so the words stay readable for a tired reader on a phone.
- No button uses a banned family or a system-UI stack, including inside form
  controls or placeholder text.

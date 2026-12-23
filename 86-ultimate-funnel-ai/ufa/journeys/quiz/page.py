"""F63 quiz page: one fixed template filled with the owner's words, the client's tokens and section styles.

The quiz lives inside the client's Convert & Flow account. Its code is one HTML fragment: the shared
style first, one section per question screen, one section per result screen (every approved audience
tag and the default), the plain answer table beside it, and the small fixed adding-up script after
the screens it reads. Both the saved page (a full document for the look-only look) and the
paste-ready fragment Skill 6 cuts into code blocks come from one build and are byte-stable.

No outside script, no outside host and no form: contact details are asked once, in the form step on
the page the person lands on (F27), and the result link carries only aud=<tag>&pick=1 (F21 rule 7).
"""
from __future__ import annotations

import hashlib
import html
import importlib.util
import sys
from pathlib import Path

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import Refusal

from . import rules

QUIZ_CSS = """/* F63 quiz screens. Every value is a client token from the shared design system. */
.ufa-quiz-screen[hidden] { display: none; }
.ufa-quiz-options { display: grid; gap: var(--sl-space-3); }
.ufa-quiz-question { margin: 0; }
.ufa-quiz-option { width: 100%; text-align: center; }
.ufa-quiz-skip {
  min-height: calc(var(--sl-space-8) + var(--sl-space-2));
  padding: var(--sl-space-3) var(--sl-space-5);
  border: 0;
  background: transparent;
  color: var(--sl-color-on-ground-light);
  font-family: var(--sl-font-body);
  font-size: var(--sl-text-body);
  line-height: var(--sl-leading-body);
  text-decoration: underline;
  cursor: pointer;
}
.ufa-quiz-option:focus-visible,
.ufa-quiz-skip:focus-visible,
.ufa-quiz-result-link:focus-visible {
  outline: var(--sl-space-1) solid var(--sl-color-accent);
  outline-offset: var(--sl-space-1);
}
"""

QUIZ_SCRIPT = """(function () {
  "use strict";
  function readData() {
    if (typeof globalThis.__UFA_QUIZ_DATA__ !== "undefined") { return globalThis.__UFA_QUIZ_DATA__; }
    var node = document.getElementById("ufa-quiz-data");
    return node ? JSON.parse(node.textContent) : null;
  }
  var DATA = readData();
  if (!DATA) { return; }
  function resolve(answers) {
    var totals = {}, i, j, q, a, opt, count;
    answers = answers || [];
    for (i = 0; i < DATA.questions.length; i++) {
      q = DATA.questions[i];
      a = answers[i];
      if (a === undefined || a === null) {
        if (q.required) { return DATA.default_key; }
        continue;
      }
      opt = null;
      for (j = 0; j < q.options.length; j++) {
        if (q.options[j].id === a) { opt = q.options[j]; break; }
      }
      if (!opt) { return DATA.default_key; }
      totals[opt.tag] = (totals[opt.tag] || 0) + 1;
    }
    var best = 0, winners = [];
    for (i = 0; i < DATA.order.length; i++) {
      count = totals[DATA.order[i]] || 0;
      if (count > best) { best = count; winners = [DATA.order[i]]; }
      else if (count === best && count > 0) { winners.push(DATA.order[i]); }
    }
    return winners.length === 1 ? winners[0] : DATA.default_key;
  }
  function linkFor(key) { return DATA.links[key] || DATA.links[DATA.default_key]; }
  globalThis.UFAQuiz = { table: DATA, resolve: resolve, linkFor: linkFor };
  if (typeof document === "undefined") { return; }
  var answers = [], screens = document.querySelectorAll("[data-screen]"), n;
  for (n = 0; n < DATA.questions.length; n++) { answers.push(null); }
  function show(name) {
    for (var i = 0; i < screens.length; i++) {
      screens[i].hidden = screens[i].getAttribute("data-screen") !== name;
    }
  }
  function finish() {
    var key = resolve(answers);
    var href = linkFor(key);
    var links = document.querySelectorAll("[data-result-link]");
    for (var i = 0; i < links.length; i++) {
      if (links[i].getAttribute("data-result-link") === key) { links[i].setAttribute("href", href); }
    }
    var target = document.querySelector('[data-screen="result-' + key + '"]');
    for (var j = 0; j < screens.length; j++) { screens[j].hidden = screens[j] !== target; }
    if (typeof window !== "undefined" && window.location) { window.location.assign(href); }
  }
  function answer(qid, optionId) {
    var index = -1, i;
    for (i = 0; i < DATA.questions.length; i++) {
      if (DATA.questions[i].id === qid) { index = i; }
    }
    if (index < 0) { return; }
    answers[index] = optionId;
    if (index + 1 < DATA.questions.length) { show(DATA.questions[index + 1].id); }
    else { finish(); }
  }
  var buttons = document.querySelectorAll("[data-option]");
  for (n = 0; n < buttons.length; n++) {
    buttons[n].addEventListener("click", function (event) {
      var el = event.currentTarget;
      answer(el.getAttribute("data-question"), el.getAttribute("data-option"));
    });
  }
  var skips = document.querySelectorAll("[data-skip]");
  for (n = 0; n < skips.length; n++) {
    skips[n].addEventListener("click", function (event) {
      answer(event.currentTarget.getAttribute("data-skip"), null);
    });
  }
})();"""


def _escape(text):
    return html.escape(str(text), quote=True)


def _design_root(design_root=None):
    if design_root is not None:
        return Path(design_root)
    # 86-ultimate-funnel-ai/ufa/journeys/quiz/page.py -> repository root
    return Path(__file__).resolve().parents[4] / "shared-utils" / "signature_launch" / "design"


def _tokens_module(design_root):
    path = Path(design_root) / "tokens" / "tokens.py"
    if not path.is_file():
        raise Refusal(f"the shared design tokens are not on this machine ({path.name} is missing)")
    name = "ufa_quiz_design_tokens_" + hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:12]
    module = sys.modules.get(name)
    if module is None:
        spec = importlib.util.spec_from_file_location(name, str(path))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module


def _opening_css(design_root):
    path = Path(design_root) / "blocks" / "opening" / "opening.css"
    if not path.is_file():
        raise Refusal(f"the shared section styles are not on this machine ({path.name} is missing)")
    return path.read_text(encoding="utf-8")


def _question_screen(number, total, question, first, title, intro):
    hidden = "" if first else " hidden"
    lines = [
        f'<section class="sl-opening sl-opening-type ufa-quiz-screen" data-block="quiz-question" '
        f'data-section="{_escape(question["id"])}" data-screen="{_escape(question["id"])}" '
        f'data-ground="ground_light"{hidden}>',
        '  <div class="sl-opening-inner sl-opening-hero">',
        '    <div class="sl-opening-words">',
        f'      <p class="sl-opening-eyebrow">Question {number} of {total}</p>',
    ]
    if first:
        lines.append(f'      <h1 class="sl-opening-headline">{_escape(title)}</h1>')
        if intro:
            lines.append(f'      <p class="sl-opening-support">{_escape(intro)}</p>')
    lines.append(f'      <h2 class="sl-opening-support ufa-quiz-question">{_escape(question["question"])}</h2>')
    lines.append('      <div class="ufa-quiz-options">')
    for option in question["options"]:
        lines.append(
            '        <button type="button" class="sl-cta sl-opening-button ufa-quiz-option" '
            f'data-question="{_escape(question["id"])}" data-option="{_escape(option["id"])}">'
            f'{_escape(option["label"])}</button>')
    if not question["required"]:
        lines.append('        <button type="button" class="ufa-quiz-skip" '
                     f'data-skip="{_escape(question["id"])}">{_escape(rules.OPTIONAL_SKIP_LABEL)}</button>')
    lines += ["      </div>", "    </div>", "  </div>", "</section>"]
    return "\n".join(lines)


def _result_screen(key, name, link):
    default = key == rules.DEFAULT_KEY
    eyebrow = f"Result: {key}"
    heading = rules.line("Start here" if default else name)
    support = rules.line("Continue to the main page." if default else f"Continue to the page for {name}.")
    return "\n".join([
        f'<section class="sl-opening sl-opening-type ufa-quiz-screen" data-block="quiz-result" '
        f'data-section="result-{_escape(key)}" data-screen="result-{_escape(key)}" '
        f'data-result="{_escape(key)}" data-ground="ground_dark" hidden>',
        '  <div class="sl-opening-inner sl-opening-hero">',
        '    <div class="sl-opening-words">',
        f'      <p class="sl-opening-eyebrow">{_escape(eyebrow)}</p>',
        f'      <h2 class="sl-opening-headline">{_escape(heading)}</h2>',
        f'      <p class="sl-opening-support">{_escape(support)}</p>',
        f'      <a class="sl-cta sl-opening-button ufa-quiz-result-link" data-result-link="{_escape(key)}" '
        f'href="{_escape(link)}">{_escape(rules.RESULT_BUTTON)}</a>',
        "    </div>",
        "  </div>",
        "</section>",
    ])


def build_page(brand, table, questions, links_info, title, intro=None, *, design_root=None):
    """Render the quiz page from the client's brand and the checked answer table.

    Returns the saved page HTML, the paste-ready fragment, the token CSS and the design record body.
    Raises Refusal when the brand cannot be resolved into tokens or the shared styles are missing.
    """
    root = _design_root(design_root)
    tokens = _tokens_module(root)
    try:
        resolution = tokens.resolve_tokens(brand, foundation=True)
    except (TypeError, ValueError) as exc:
        raise Refusal(f"the client's brand cannot be resolved into tokens: {exc}") from None
    token_css = tokens.page_css(resolution)
    style = token_css + "\n" + _opening_css(root) + "\n" + QUIZ_CSS
    screens = []
    total = len(questions)
    for number, question in enumerate(questions, 1):
        screens.append(_question_screen(number, total, question, number == 1, title, intro))
    for row in links_info["audiences"]:
        screens.append(_result_screen(row["tag"], row["name"], row["link"]))
    screens.append(_result_screen(rules.DEFAULT_KEY, "Start here", links_info["links"][rules.DEFAULT_KEY]))
    data_json = records.canonical(table).replace("</", "<\\/")
    table_script = f'<script type="application/json" id="ufa-quiz-data">{data_json}</script>'
    logic_script = f"<script>\n{QUIZ_SCRIPT}\n</script>"
    paste_ready = "<style>\n" + style + "\n</style>\n" + "\n".join(screens) + "\n" + table_script + "\n" + logic_script + "\n"
    page_html = (
        "<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{_escape(title)}</title>\n</head>\n<body>\n{paste_ready}</body>\n</html>\n")
    design_record = {
        "layout": "single-question-card", "direction": "client-tokens",
        "token_version": str(resolution.get("token_version") or "1.0.0"),
        "sections": ["opening-question", "opening-result"],
        "page_key": rules.QUIZ_PAGE_KEY, "result_screens": [*links_info["order"], rules.DEFAULT_KEY],
        "style_sources": ["tokens.page_css", "blocks/opening/opening.css", "quiz"],
    }
    return {"html": page_html, "paste_ready": paste_ready, "token_css": token_css,
            "style": style, "design_record": design_record,
            "token_version": design_record["token_version"]}

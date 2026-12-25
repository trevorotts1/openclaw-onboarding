"""The pages lane (U18): sales, checkout and VSL copy, page designs and page HTML.

Three lanes, one file. Each asked page lane gets three units:
  page_copy/<role>   -> copy/page-<role>.json       bulk writer writes the page words
  page_design/<role> -> renders/page-<role>.png     design through the one shared KIE counter
  page/<role>        -> pages/<role>.html           HTML from the existing builders

The copy unit needs plan/outline and plan/offer, so the first page-copy unit starts as
soon as the offer and outline exist, while the deck is still being written (R31, AT31).
The design and page units need only the copy and design before them.

The simple builders and a page with no checkout (screen inventory, Part 3, the
UNDETERMINED row U18 confirms): the answer is NO. sales_checkout_builder treats the
sales page and the checkout page as one pair (the WANT_SALES_CHECKOUT gate covers both,
its build always writes both HTML files, its sales CTA routes to the checkout page, and
its only two page roles are sales and checkout). So there is no simple page with no
checkout, and no "page with your link" is offered for book-a-call or sign-up goals.

No model id, provider limit or price lives in this file: the prompt builders, the KIE
helper (which reads the catalog) and the shared counter are used as they are.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

try:
    from runner.unit_api import Failed, Unit, UnitFailed
    from runner.ledger import read_lines
except ImportError:  # loaded as a bare file with the scripts folder on the path
    from unit_api import Failed, Unit, UnitFailed
    from ledger import read_lines

_SCRIPTS = Path(__file__).resolve().parents[2]
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import checkout_form_builder as cfb  # noqa: E402
import page_brief  # noqa: E402
import sales_checkout_builder as scb  # noqa: E402
import vsl_builder as vb  # noqa: E402

PAGE_ROLES = tuple(page_brief.PAGE_TYPES)  # ("sales", "checkout", "vsl")
LANE_FOR_ROLE = {role: "%s_page" % role for role in PAGE_ROLES}
ROLE_LABEL = {"sales": "sales page", "checkout": "checkout page", "vsl": "video sales letter page"}

# The exact strings each page renders; anything else would not reach the HTML.
PAGE_COPY_FIELDS = {
    "sales": ("headline", "subhead", "proof", "cta"),
    "checkout": ("headline", "subhead", "order_line", "reassurance", "cta"),
    "vsl": ("headline", "subhead", "cta"),
}
FIELD_HELP = {
    "sales": {
        "headline": "the big promise as a short headline",
        "subhead": "one line saying who it is for and what the offer is",
        "proof": "one short line of proof or result from the facts given",
        "cta": "the words on the button",
    },
    "checkout": {
        "headline": "the short heading at the top of the order page",
        "subhead": "the offer name",
        "order_line": "what the buyer is ordering and its price",
        "reassurance": "one short line that makes paying feel safe",
        "cta": "the words on the order button",
    },
    "vsl": {
        "headline": "the short headline above the video",
        "subhead": "one line saying who the video is for and what it gives them",
        "cta": "the words on the button under the video",
    },
}

SHARED_COPY = (
    "You write the words for one web page in a presentation funnel. Write in plain English a "
    "fifth grader can follow. Use only the facts and the speaker's answers you are given. "
    "Do not invent a price, a guarantee, a number or a result. Answer with one JSON object "
    "only: no notes before it or after it."
)

_PLACEHOLDER = re.compile(r"\[[^\]]*\]|\{[^}]*\}|\bTBD\b|\bTODO\b|insert here", re.IGNORECASE)


# --------------------------------------------------------------------------------------------------
# the lane
# --------------------------------------------------------------------------------------------------

_HANDOFF_FAILED_WORDS = ("I could not get your Signature page brief ready. "
                         "Your simple pages are still being made.")


def _hand_off_signature(run_dir) -> None:
    """Hand the Signature brief over once, as part of the first page-copy unit (which already
    needs plan/outline and plan/offer). Never raises: a failed hand-off is saved in plain
    words in pages/signature-brief.json for the delivery receipt to tell, or not told at all
    when Signature was only the recommended default and the person never picked that kind."""
    payload = None
    try:
        result = page_brief.hand_off_signature_pages(run_dir)
        payload = {"status": result["status"], "written": result["written"],
                   "briefs": result["briefs"], "notes": []}
    except Exception:  # noqa: BLE001 -- a failed hand-off never fails the page copy
        try:
            explicit = page_brief.signature_pages_choice(run_dir).get("explicit", True)
        except Exception:  # noqa: BLE001 -- an unreadable choice keeps the old plain telling
            explicit = True
        payload = ({"status": "failed", "written": [], "briefs": [], "notes": [_HANDOFF_FAILED_WORDS]}
                   if explicit else
                   {"status": "simple_pages", "written": [], "briefs": [], "notes": []})
    try:
        try:
            from runner.run_folder import save as _save_file
        except ImportError:  # loaded as a bare file with the scripts folder on the path
            from run_folder import save as _save_file  # type: ignore
        _save_file(Path(run_dir), "pages/signature-brief.json",
                   json.dumps(payload, indent=1, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 -- the copy still goes on; delivery simply says nothing about a brief
        pass


def units(run_dir, asked):
    """The page lanes this run asks for, three units each. Asked at the start (no AFTER)."""
    wanted = {str(lane) for lane in (asked or ())}
    first_role = next((role for role in PAGE_ROLES if LANE_FOR_ROLE[role] in wanted), None)
    out: List[Unit] = []
    for role in PAGE_ROLES:
        lane = LANE_FOR_ROLE[role]
        if lane not in wanted:
            continue
        copy_name = "page_copy/%s" % role
        design_name = "page_design/%s" % role
        page_name = "page/%s" % role
        out.append(Unit(copy_name, lane, "bulk", "copy/page-%s.json" % role,
                        _copy_work(role, hand_off=(role == first_role)),
                        needs=("plan/outline", "plan/offer")))
        out.append(Unit(design_name, lane, "picture", "renders/page-%s.png" % role,
                        _design_work(role), needs=(copy_name,)))
        out.append(Unit(page_name, lane, "local", "pages/%s.html" % role,
                        _page_work(role), needs=(copy_name, design_name)))
    return out


def _copy_work(role, hand_off=False):
    def work(given):
        if hand_off:
            _hand_off_signature(given.run_dir)
        return write_copy(given, role)
    return work


def _design_work(role):
    def work(given):
        return write_design(given, role)
    return work


def _page_work(role):
    def work(given):
        return write_page(given, role)
    return work


# --------------------------------------------------------------------------------------------------
# copy
# --------------------------------------------------------------------------------------------------

def write_copy(given, role):
    """Bulk writer: the page's words as JSON, checked and saved as copy/page-<role>.json."""
    facts = run_facts(given.run_dir)
    if not facts["offer_name"]:
        _fail("I do not have the offer name for the page yet. I will try again.")
    if given.writer is None:
        _fail("The writing service is not ready for the page copy. I will try again.")
    answer = given.writer.write(SHARED_COPY, _copy_task(role, facts, given.last_reason))
    text = getattr(answer, "text", "") or ""
    try:
        data = _parse_json_object(text)
    except (TypeError, ValueError) as exc:
        _fail("The page copy came back in a shape I could not read. I will try again.",
              detail="%s: %s" % (type(exc).__name__, text[:160]))
    fields = _copy_fields(role, data)
    out = {"page": role}
    out.update(fields)
    return given.save(json.dumps(out, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def _copy_task(role, facts, last_reason):
    lines = ["Write the copy for the %s of this presentation." % ROLE_LABEL[role]]
    for label, key in (("Talk title", "title"), ("Topic", "topic"), ("Audience", "audience"),
                       ("Goal", "goal"), ("Offer name", "offer_name"), ("Offer price", "price"),
                       ("Offer promise", "promise"), ("What the buyer gets", "what_you_get"),
                       ("Proof", "proof"), ("Guarantee", "guarantee"),
                       ("Main line", "hook"), ("How the talk closes", "close"),
                       ("Primary objection", "objection")):
        value = facts.get(key)
        if value:
            lines.append("%s: %s" % (label, _text(value, 1200)))
    lines.append("Copy fields for this page (each one a short string):")
    for key in PAGE_COPY_FIELDS[role]:
        lines.append('  "%s": %s' % (key, FIELD_HELP[role][key]))
    keys = ", ".join('"%s"' % key for key in PAGE_COPY_FIELDS[role])
    lines.append("Answer JSON keys: %s. Do not use square brackets, braces or angle brackets." % keys)
    if last_reason:
        lines.append("The last try did not work: %s Fix that in this answer." % last_reason)
    return "\n".join(lines)


def _copy_fields(role, data):
    """The page's required fields, trimmed; a missing or unusable field fails plainly."""
    fields: Dict[str, str] = {}
    problems: List[str] = []
    for key in PAGE_COPY_FIELDS[role]:
        value = data.get(key) if isinstance(data, Mapping) else None
        if not isinstance(value, str) or not value.strip():
            problems.append("%s is missing" % key)
            continue
        text = " ".join(value.split())
        if "<" in text or ">" in text:
            problems.append("%s carries an angle bracket" % key)
            continue
        if _PLACEHOLDER.search(text):
            problems.append("%s still has a blank to fill in" % key)
            continue
        fields[key] = text
    if problems:
        _fail("The page copy came back in a shape I could not use. I will try again.",
              detail="; ".join(problems))
    return fields


# --------------------------------------------------------------------------------------------------
# design picture (through the one shared KIE counter)
# --------------------------------------------------------------------------------------------------

def write_design(given, role):
    """Build the page design prompt with the existing builder, then one KIE job."""
    facts = run_facts(given.run_dir)
    copy = _read_json(_input(given, "page_copy/%s" % role,
                             given.run_dir / "copy" / ("page-%s.json" % role)))
    fields = _copy_fields(role, copy)
    design_fields = {"headline": fields["headline"], "subhead": fields["subhead"],
                     "cta": fields["cta"]}
    page_id = "page-%s-hero" % role
    try:
        if role == "vsl":
            prompt = vb.build_design_prompt(brand=facts["brand"], client_name=facts["client_name"],
                                             fields=design_fields)
            vb.assert_content_in_prompt(page_id, design_fields, prompt)
            vb._assert_prompt_band(prompt, page_id)
            aspect, resolution = vb.ASPECT_RATIO, vb.RESOLUTION
        else:
            prompt = scb.build_design_prompt(
                page_role=role, brand=facts["brand"], client_name=facts["client_name"],
                fields=design_fields, page_index=1 if role == "sales" else 2, page_count_total=2)
            scb.assert_content_in_prompt(page_id, design_fields, prompt)
            scb._assert_prompt_band(prompt, page_id)
            aspect, resolution = scb.ASPECT_RATIO, scb.RESOLUTION
    except Exception as exc:  # noqa: BLE001 -- the content / band gate refused the prompt
        _fail("The page picture request did not pass its check. I will fix it and try again.",
              detail="%s: %s" % (type(exc).__name__, str(exc)[:400]))
    entry = {"slide": "page-%s" % role, "prompt": prompt, "mode": "t2i",
             "aspect_ratio": aspect, "resolution": resolution}
    return _run_design_job(given, entry)


def _design_price(given) -> float:
    """List credits for one page picture: the run's maker pin, else the pictures lane's reader."""
    try:
        pin = json.loads((Path(given.run_dir) / "plan" / "picture_model.json").read_text(encoding="utf-8"))
        price = float(((pin.get("first") or {}).get("price") or {}).get("credits") or 0.0)
        if price > 0:
            return price
    except Exception:  # noqa: BLE001 -- a missing pin falls through to the live reader
        pass
    try:
        from runner.lanes.pictures import price_reader
        return float(price_reader(given.run_dir, "slide")().get("credits") or 0.0)
    except Exception:  # noqa: BLE001 -- no price read: the guard simply sees no list price
        return 0.0


def _design_cost(given, told, price) -> float:
    """Credits since this unit's last done/failed line, as in pictures._cost."""
    starts = 0
    for line in read_lines(Path(given.run_dir) / "ledger.jsonl"):
        if line.get("unit") == given.unit.name:
            if line["event"] in ("done", "failed"):
                starts = 0
            elif line["event"] in ("submitted", "resent", "possible_double_pay"):
                starts += 1
    return sum(told) + max(0, starts - len(told)) * price


def _run_design_job(given, entry):
    """Pay once: write the intent, submit, save the task id, look until the picture lands."""
    told: List[float] = []      # credits the service itself told us
    price: List[Optional[float]] = [None]

    def cost() -> float:
        if price[0] is None:
            price[0] = _design_price(given)
        return _design_cost(given, told, price[0])

    try:
        api_key = _kie_key()
        if not api_key:
            _fail("I do not have a picture key yet, so I cannot make the page picture. I will try again.")
        ids = list(given.task_ids)
        if not ids:
            if given.open_tag:
                # The shared KIE API cannot find a task again by our tag: send it once more.
                given.send("possible_double_pay", tag=given.open_tag)
            ids.append(_start_job(given, "submitted", entry, api_key))
        ready: Dict[str, str] = {}
        while True:
            for task_id in ids:
                url = ready.get(task_id)
                if url is None:
                    status = _look(task_id, api_key)
                    if not status or str(status.get("state", "")).lower() != "success":
                        continue
                    if status.get("credits") is not None:
                        told.append(float(status["credits"]))
                    url = status.get("result_url")
                    if not url:
                        _fail("The page picture came back empty. I will try that picture again.")
                    ready[task_id] = url
                return given.save(_fetch_picture(given, url, api_key), credits=cost())
            if given.overdue():
                ids.append(_start_job(given, "resent", entry, api_key))
            _wait()
    except UnitFailed as stop:
        if stop.failed.hold:    # still the same try: its cost is counted when it ends
            raise
        raise UnitFailed(replace(stop.failed, credits=cost()))


def _start_job(given, event, entry, api_key):
    """Take a turn at the shared KIE counter, write `submitting`, submit, then write the task id."""
    try:
        kg = _kie_module()
    except Exception as exc:  # noqa: BLE001 -- no KIE helper, no paid call
        _fail("The picture service is not ready to take new jobs. I will try again.",
              detail="%s: %s" % (type(exc).__name__, str(exc)[:300]))
    try:
        lease = _acquire_kie_turn(api_key)
    except Exception as exc:  # noqa: BLE001 -- counter not usable: no KIE job was sent
        _fail("The picture service is not ready to take new jobs. I will try again.",
              detail="%s: %s" % (type(exc).__name__, str(exc)[:300]))
    tag = None
    try:
        tag = given.new_tag()
        given.send("submitting", tag=tag)
        try:
            task_id = kg._submit_slide(entry, api_key)
        except kg.RateLimited as exc:
            _report_kie_answer(429, api_key)
            raise UnitFailed(Failed(
                "The picture service is busy right now. I am slowing down and will try again.",
                detail=str(exc)[:300], tag=tag, hold="kie"))
        except kg.CreditsOut as exc:
            _report_kie_answer(402, api_key)
            raise UnitFailed(Failed(
                "You are out of picture credits for the page pictures. Add credits, then I will try again.",
                detail=str(exc)[:300], tag=tag, ask="credits_out"))
        except kg.AuthError as exc:
            _report_kie_answer(401, api_key)
            raise UnitFailed(Failed(
                "Your picture key did not work. It may be old or typed wrong. Get a fresh key, then I will try again.",
                detail=str(exc)[:300], tag=tag, ask="key_refused"))
        except OSError as exc:
            # Unsure whether KIE took it: leave the tag open so the next try writes possible_double_pay.
            raise UnitFailed(Failed(
                "The picture service could not be reached. I will try again shortly.",
                detail="%s: %s" % (type(exc).__name__, str(exc)[:300]), hold="kie"))
        except Exception as exc:  # noqa: BLE001
            raise UnitFailed(Failed(
                "The picture service would not take the page picture request. I will try again.",
                detail="%s: %s" % (type(exc).__name__, str(exc)[:300])))
        _report_kie_answer(200, api_key)
        given.send(event, tag=tag, task_id=task_id)
        return task_id
    finally:
        try:
            _release_kie_turn(lease)
        except Exception:  # noqa: BLE001 -- a release wobble must not fail a start already written down
            pass


def _look(task_id, api_key):
    """One free status check. None means still working; a terminal failure fails the try."""
    kg = _kie_module()
    try:
        return kg.poll_task_once(task_id, api_key)
    except kg.RateLimited:
        _report_kie_answer(429, api_key)
        return None  # status checks are free; look again on the next pass
    except kg.CreditsOut as exc:
        _report_kie_answer(402, api_key)
        _fail("You are out of picture credits for the page pictures. Add credits, then I will try again.",
              detail=str(exc)[:300], ask="credits_out")
    except kg.AuthError as exc:
        _report_kie_answer(401, api_key)
        _fail("Your picture key did not work. It may be old or typed wrong. Get a fresh key, then I will try again.",
              detail=str(exc)[:300], ask="key_refused")
    except OSError:
        return None  # a network wobble on a status check is not a failed picture
    except Exception as exc:  # noqa: BLE001 -- terminal provider failure or a server wobble
        text = "%s: %s" % (type(exc).__name__, str(exc)[:300])
        if any(mark in str(exc) for mark in ("terminal state", "resultJson", "resultUrls")):
            _fail("The page picture came back broken. I will try that picture again.", detail=text)
        return None  # a server wobble on a status check: look again


def _fetch_picture(given, url, api_key):
    """Download the finished picture into a new part beside the unit's file, retrying a little."""
    kg = _kie_module()
    last = ""
    for _ in range(3):
        given.alive()
        part = given.new_part()
        try:
            kg._download(url, part, api_key)
        except Exception as exc:  # noqa: BLE001 -- network or disk wobble: try again
            last = "%s: %s" % (type(exc).__name__, str(exc)[:300])
            _unlink(part)
            _wait()
            continue
        if not _is_png(part):
            _unlink(part)
            _fail("The page picture that came back was not a usable picture. I will try that picture again.")
        return part
    _fail("The page picture was ready but I could not save it. I will try again.", detail=last)


def _kie_key():
    return os.environ.get("KIE_API_KEY", "").strip().strip("'\"")


def _kie_module():
    import kie_generate
    return kie_generate


def _acquire_kie_turn(api_key):
    """One turn from the one shared KIE counter, ordered as a page design inside this department."""
    from presentation_job import governor
    return governor.acquire("kie", n=1, poll=False, kind="page_design", key=api_key)


def _release_kie_turn(lease):
    from presentation_job import governor
    governor.release(lease)


def _report_kie_answer(code, api_key):
    try:
        from presentation_job import governor
        governor.kie_answer(code, key=api_key)
    except Exception:  # noqa: BLE001 -- telemetry must never stop a picture
        pass


def _wait():
    import kie_generate
    time.sleep(kie_generate.POLL_INTERVAL_S)


def _is_png(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(4) == b"\x89PNG"
    except OSError:
        return False


# --------------------------------------------------------------------------------------------------
# page HTML (with the existing builders)
# --------------------------------------------------------------------------------------------------

def run_made_page(out) -> bool:
    """True when the page at `out` is this run's own simple page.

    Only the simple builders' stamp proves it (ZHC-SC- in sales_checkout_builder.py,
    ZHC-VSL- in vsl_builder.py); no finished Signature page builder in Skills 71, 79
    or 82 stamps it. A ledger done line proves nothing either way: the runner writes
    one when a kept Signature page is saved, so trusting it turns that kept page into
    the run's own simple page on every later making and in the delivery words.
    """
    try:
        text = Path(out).read_bytes().decode("utf-8", "replace")
    except OSError:
        return False
    return "ZHC-SC-" in text or "ZHC-VSL-" in text


def write_page(given, role):
    """Assemble pages/<role>.html with the existing builder, then check words and buttons."""
    # A finished Signature page already at this output path (with its brief handed
    # over) is kept only when this run did not make it itself; it still gets the
    # button and link audit, and a failure there is told to the person as-is.
    skill = {page: name for name, page in page_brief.SIGNATURE_SKILL_PAGES.items()}.get(role)
    out = Path(given.run_dir) / ("pages/%s.html" % role)
    if skill and out.is_file():
        try:
            picked = page_brief.signature_pages_choice(given.run_dir).get("picked")
        except Exception:  # noqa: BLE001 -- an unreadable choice builds the simple page as today
            picked = None
        brief = Path(given.run_dir) / "working" / "skills" / skill / "page-brief.json"
        if picked == "signature" and brief.is_file() and not run_made_page(out):
            page_bytes = out.read_bytes()
            html = page_bytes.decode("utf-8", "replace")
            audit_role = "checkout" if role == "checkout" else "sales"
            audit = cfb.audit_cta_hrefs(html, page_role=audit_role)
            if audit:
                _fail("The finished page already here did not pass its button check. "
                      "I kept it as it is.", detail="; ".join(audit)[:300], ask="unit_fix")
            return given.save(page_bytes)
    facts = run_facts(given.run_dir)
    copy = _read_json(_input(given, "page_copy/%s" % role,
                             given.run_dir / "copy" / ("page-%s.json" % role)))
    fields = _copy_fields(role, copy)
    design = _input(given, "page_design/%s" % role,
                    given.run_dir / "renders" / ("page-%s.png" % role))
    if not Path(design).is_file() or not _is_png(design):
        _fail("The page picture is missing or broken. I will try that picture again.")
    hero_src = "../renders/page-%s.png" % role
    approved, blocker = cfb.resolve_approved_url(facts["brief"], deck_slug=facts["deck_slug"],
                                                 company=facts["company"])
    if blocker is not None:
        _fail("The checkout link you gave does not match this presentation. I will check it and try again.",
              detail=str(blocker.get("detail") or blocker.get("code") or "")[:300])
    html_fields = dict(fields)
    if approved:
        html_fields["cta_href"] = approved
    try:
        if role == "vsl":
            html = _build_vsl_html(given.run_dir, facts, fields, hero_src, approved)
        else:
            html = scb.build_page_html(
                page_role=role, brand=facts["brand"], client_name=facts["client_name"],
                fields=html_fields, hero_image_src=hero_src, marker="ZHC-SC-%s" % facts["deck_slug"],
                deck_slug=facts["deck_slug"])
    except Exception as exc:  # noqa: BLE001 -- a builder refused the page
        _fail("I could not put the page together. I will try again.",
              detail="%s: %s" % (type(exc).__name__, str(exc)[:400]))
    checker = vb if role == "vsl" else scb
    missing = checker._html_content_strings_present(html, fields)
    if missing:
        _fail("The page words did not all make it onto the page. I will try again.",
              detail="missing: %s" % (missing[:3],))
    audit_role = "checkout" if role == "checkout" else "sales"
    audit = cfb.audit_cta_hrefs(html, page_role=audit_role)
    if audit:
        _fail("The page button does not lead anywhere real. I will fix it and try again.",
              detail="; ".join(audit)[:300])
    return given.save(html)


def _build_vsl_html(run_dir, facts, fields, hero_src, approved):
    deck_slug, brand, client_name = facts["deck_slug"], facts["brand"], facts["client_name"]
    video_path = vb.resolve_video_artifact(run_dir, deck_slug)
    video_url, _warning = vb.resolve_video_ghl_url(run_dir, deck_slug)
    if video_url:
        video_src, video_hosted = video_url, True
    else:
        video_src, video_hosted = video_path.name, False
    gate_ts = vb.resolve_gate_timestamp(run_dir)
    html = vb.build_vsl_html(
        brand=brand, client_name=cfb.escape_attr(client_name), fields=fields,
        hero_image_src=hero_src, video_src=video_src, video_hosted=video_hosted,
        gate_seconds=gate_ts["seconds"], deck_slug=deck_slug, marker="ZHC-VSL-%s" % deck_slug)
    # vsl_builder's button href is "#"; give the page the verified checkout route instead.
    href = approved or cfb.resolve_cta_href(page_role="sales", deck_slug=deck_slug)
    old = '<a class="cta-button" href="#">'
    new = '<a class="cta-button" href="%s">' % cfb.escape_attr(href)
    if old not in html:
        raise RuntimeError("the video page builder did not give the button it used to")
    return html.replace(old, new, 1)


# --------------------------------------------------------------------------------------------------
# the run's facts
# --------------------------------------------------------------------------------------------------

def run_facts(run_dir):
    """Everything the page builders need, read from the run's pinned plan folder only."""
    root = Path(run_dir)
    run = _read_json(root / "RUN.json")
    intake = _read_json(root / "plan" / "intake.json")
    outline = _read_json(root / "plan" / "outline.json")
    offer_doc = _read_json(root / "plan" / "offer.json")
    offer = offer_doc.get("offer") if isinstance(offer_doc.get("offer"), Mapping) else {}
    sp = _read_json(root / "plan" / "sp_intake.json")
    answers = sp.get("answers") if isinstance(sp.get("answers"), Mapping) else {}
    brief_in = intake.get("deck_brief") if isinstance(intake.get("deck_brief"), Mapping) else {}
    arc = outline.get("arc") if isinstance(outline.get("arc"), Mapping) else {}
    hooks = outline.get("hook_package") if isinstance(outline.get("hook_package"), Mapping) else {}

    def pick(keys, sources):
        for src in sources:
            if isinstance(src, Mapping):
                for key in keys:
                    value = src.get(key)
                    if value not in (None, "", [], {}):
                        return value
        return None

    def pick_offer(keys):
        for src in (offer, offer_doc, brief_in, intake, answers):
            if isinstance(src, Mapping):
                for key in keys:
                    value = src.get(key)
                    if value not in (None, "", [], {}):
                        return value
        return None

    title = _text(pick(("title",), [run, offer_doc, outline, intake])) or "Your presentation"
    topic = _text(pick(("topic", "topic_answer", "subject"), [intake, answers]))
    if not topic:
        topic = _text(answers.get("q1"))
    audience = _text(pick(("audience", "who_for"), [intake, brief_in, answers]))
    if not audience:
        audience = _text(answers.get("q3"))
    goal = _text(pick(("goal", "objective", "cta_action"), [intake, brief_in]))
    offer_name = _text(offer.get("name")) or _text(pick_offer(
        ("offer_name", "offer_title", "offer_product", "OFFER_NAME", "q7")))
    price = _text(offer.get("price")) or _text(pick_offer(("final_price", "price", "FINAL_PRICE")))
    promise = _text(offer.get("promise")) or _text(pick_offer(
        ("transformation_promise", "promise", "TRANSFORMATION_PROMISE")))
    if not promise:
        promise = _text(arc.get("promise"))
    guarantee = _text(offer.get("guarantee")) or _text(pick_offer(("guarantee",)))
    close_line = _text(offer.get("close")) or _text(pick_offer(("close",)))
    what_you_get = _string_list(offer.get("what_you_get") or offer.get("stack"))
    if not what_you_get:
        what_you_get = _string_list(pick_offer(("what_buyer_gets", "stack", "OFFER_STACK")))
    proof = _string_list(offer.get("proof"))
    if not proof:
        proof = _string_list(pick_offer(("proof_assets", "PROOF_ASSETS")))
    objection = _text(pick_offer(("primary_objection", "PRIMARY_OBJECTION", "objection")))
    hook = _text(hooks.get("central_hook")) or _text(pick_offer(("HOOK_SEED", "hook_seed"))) or promise
    cta_action = _text(pick_offer(("CTA_ACTION",))) or _text(offer_doc.get("call_to_action"))
    brand_primary = _text(pick_offer(("BRAND_PRIMARY", "brand_primary", "brand_color_primary")))
    company = _text(pick(("company", "business_name", "client_name", "COMPANY"),
                         [intake, brief_in])) or offer_name
    slug_raw = _text(intake.get("deck_slug")) or _text(run.get("run")) or root.name
    deck_slug = re.sub(r"[^a-z0-9]+", "-", slug_raw.lower()).strip("-") or "presentation"

    def build_brief():
        b = dict(brief_in)
        defaults = {
            "OFFER_NAME": offer_name, "FINAL_PRICE": price, "TRANSFORMATION_PROMISE": promise,
            "AUDIENCE": audience, "CTA_ACTION": cta_action, "HOOK_SEED": hook,
            "PROOF_ASSETS": "; ".join(proof), "PRIMARY_OBJECTION": objection,
            "BRAND_PRIMARY": brand_primary, "OFFER_STACK": "; ".join(what_you_get),
        }
        for key, value in defaults.items():
            if value and b.get(key) in (None, "", []):
                b[key] = value
        return b

    def build_view(b):
        v = dict(intake)
        v["deck_brief"] = b
        v["deck_slug"] = deck_slug
        v["company"] = company
        return v

    brief = build_brief()
    view = build_view(brief)
    # page_brief's offer seam (checkout_form_builder.resolve_offer) fills any copy fact still missing.
    try:
        offer_block, _blocker = page_brief._offer_block(view, "sales", {"checkout_form_builder": cfb})
    except Exception:  # noqa: BLE001 -- the seam is a fallback; never lose the facts already read
        offer_block = None
    if isinstance(offer_block, Mapping):
        offer_name = offer_name or _text(offer_block.get("name"))
        price = price or _text(offer_block.get("price_display"))
        promise = promise or _text(offer_block.get("transformation_promise"))
        cta_action = cta_action or _text(offer_block.get("cta_action"))
        hook = hook or _text(offer_block.get("hook_seed"))
        objection = objection or _text(offer_block.get("primary_objection"))
        audience = audience or _text(offer_block.get("audience"))
        if not what_you_get:
            what_you_get = _string_list(offer_block.get("stack"))
        if not proof:
            proof = _string_list(offer_block.get("proof_assets"))
        brief = build_brief()
        view = build_view(brief)
    brand = scb.resolve_brand(root, view)
    client_name = scb.resolve_client_name(root, view)
    return {
        "title": title, "topic": topic, "audience": audience, "goal": goal,
        "offer_name": offer_name, "price": price, "promise": promise,
        "what_you_get": "; ".join(what_you_get), "proof": "; ".join(proof),
        "guarantee": guarantee, "close": close_line, "objection": objection, "hook": hook,
        "cta_action": cta_action, "company": company, "deck_slug": deck_slug,
        "client_name": client_name, "brand": brand, "brief": brief, "view": view,
    }


# --------------------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------------------

def _fail(reason: str, detail: str = "", ask: Optional[str] = None):
    raise UnitFailed(Failed(reason, detail=detail, ask=ask))


def _input(given, need, fallback):
    inputs = getattr(given, "inputs", None) or {}
    path = inputs.get(need)
    return Path(path) if path else Path(fallback)


def _read_json(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _unlink(path):
    try:
        Path(path).unlink()
    except OSError:
        pass


def _text(value: Any, limit: int = 2000) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        text = "; ".join(part for part in (_text(item, limit) for item in value) if part)
    elif isinstance(value, Mapping):
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    else:
        text = str(value).strip()
    return text[:limit]


def _string_list(value: Any) -> List[str]:
    if isinstance(value, str):
        parts = [part.strip(" -*\t") for part in re.split(r"[\n;]+", value)]
        return [part for part in parts if part]
    if isinstance(value, (list, tuple)):
        return [text for text in (_text(item, 500) for item in value) if text]
    return []


def _parse_json_object(text: str) -> Dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object found")
    data = json.loads(raw[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("the answer was not a JSON object")
    return data

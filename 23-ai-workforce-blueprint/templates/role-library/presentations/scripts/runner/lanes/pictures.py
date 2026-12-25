"""The pictures lane (U14): one paid picture for every slide, each its own unit.

    picture_model/deck -> plan/picture_model.json   the picture maker's ids, limits and price, read once per run
    picture/slide-014  -> renders/slide-014.png    needs prompt/slide-014 and picture_model/deck

The request, the start, the look and the download are build_deck's own; this file runs them one slide at a
time under the runner:

  * every start takes a turn at the one KIE counter every skill on this computer shares;
  * our tag is on disk before the start and KIE's task id the moment it comes back, so a restart asks about
    the paid task instead of paying again;
  * first look after 5 seconds, then every 5 seconds;
  * a picture silent for 10 minutes is started one more time and the first of the two to finish is used;
  * rung 3 uses the other picture maker.

The person picks the maker on the plan screen (`sunburst`, `flare` or `banana`). Ids, limits and prices come
from Skill 74's live list at the start of the run; none is typed here.

Look samples (the interview makes them) use the same code through `look_units(run_dir)`: one unit for each
`prompts/look-*.txt`.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
import time
import urllib.error
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

_SCRIPTS = Path(__file__).resolve().parents[2]
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import build_deck as bd  # noqa: E402
import prompt_gate  # noqa: E402  (imported here so a missing size check stops the lane before anything is paid for)
from presentation_job import governor  # noqa: E402
from runner.ladder import HOLD_WAIT_SECONDS, silence_limit  # noqa: E402
from runner.lanes import extras, prompts  # noqa: E402
from runner.ledger import LEDGER_FILE, read_lines  # noqa: E402
from runner.unit_api import Failed, Unit, UnitFailed  # noqa: E402

AFTER = ("plan/outline",)

QUALITY = {"slide": "high", "look_sample": "medium"}   # keys are the KIE counter's own names for the two kinds
OTHER_MAKER = {"sunburst": "flare", "flare": "sunburst", "banana": "sunburst"}
PHOTO_FIELDS = ("input_urls", "image_input", "image_urls")
MOST_STARTS = 2        # the first start and the one re-send
RENDERS_PER_PASS = 3   # 2 fixes on the same maker, then 1 on the other


# --------------------------------------------------------------------------------------------------
# the lane
# --------------------------------------------------------------------------------------------------

def units(run_dir, asked):
    """The picture units of the deck; the same list every time for the same plan."""
    if "deck" not in {str(lane) for lane in (asked or ())}:
        return []
    numbers = prompts._slide_numbers(prompts._read_json(Path(run_dir) / "plan" / "outline.json"))
    if numbers is None:
        raise RuntimeError("the plan outline is not ready yet, so the picture list cannot be built")
    out = [Unit("picture_model/deck", "deck", "local", "plan/picture_model.json", _pin_work("slide"))]
    for number in numbers:
        out.append(Unit("picture/slide-%03d" % number, "deck", "picture", "renders/slide-%03d.png" % number,
                        _slide_work(number), needs=("prompt/slide-%03d" % number, "picture_model/deck")))
    return out


def look_units(run_dir):
    """The look samples of the interview: one unit for each prompts/look-*.txt, always on the default maker.

    The pin file is `model` = the first maker's text-to-image id, which is what `prompts.chosen_model` reads, so the
    prompt lane builds each prompt to the band of the maker this run really uses."""
    out = [Unit("picture_model/look", "plan", "local", "plan/picture_ids_look.json", _pin_work("look_sample"))]
    for path in sorted((Path(run_dir) / "prompts").glob("look-*.txt")):
        out.append(Unit("look_sample/%s" % path.stem, "plan", "picture", "renders/%s.png" % path.stem,
                        _look_work(path.name), needs=("picture_model/look",)))
    return out


def _pin_work(kind):
    def work(given):
        if kind == "slide":
            _web_links(_intake_answer(given.run_dir, "IMAGE_LINKS"))    # a bad link is asked about once, not per slide
        return given.save(json.dumps(choose_makers(given.run_dir, kind), indent=1) + "\n")
    return work


def _slide_work(number):
    def work(given):
        text = given.inputs["prompt/slide-%03d" % number].read_text(encoding="utf-8")
        return _draw(given, "slide", given.inputs["picture_model/deck"], text, _photos(given.run_dir, number))
    return work


def _look_work(name):
    def work(given):
        text = (given.run_dir / "prompts" / name).read_text(encoding="utf-8")
        return _draw(given, "look_sample", given.inputs["picture_model/look"], text, [])
    return work


# --------------------------------------------------------------------------------------------------
# which picture maker: ids, limits and price, read through Skill 74
# --------------------------------------------------------------------------------------------------

def choose_makers(run_dir, kind="slide") -> Dict[str, Any]:
    """The run's picture maker (`first`), the one rung 3 uses (`second`), and a plain `note` when the pick is gone."""
    skill = _skill_74()
    adapter = skill.Adapter()
    models, live = _model_list(adapter)
    pin = bd._resolve_image_models()
    usual = next((word for word in OTHER_MAKER if word in pin[0]), "sunburst")

    def maker(word, like):
        pair = pin if word == usual and all(model in models for model in pin) else _pair(skill, models, word, like)
        return _about(skill, adapter, live, word, pair, kind) if all(pair) else None

    picked, note = _picked(run_dir).lower() if kind == "slide" else "", ""
    name = next((word for word in OTHER_MAKER if word in picked), None)
    first = maker(name, picked if skill.version_of(picked) else pin[0]) if name else None
    if first is None:
        if picked:
            note = "The picture maker you picked is not on offer today, so I am using the usual one."
        name, first = usual, maker(usual, pin[0])
    if first is None:
        _fail("I could not read the list of picture makers. I will read it again.")
    # `model` is what the prompt lane reads (`prompts.chosen_model`) to build each prompt to this maker's band.
    return {"model": first["text_to_image"], "first": first, "second": maker(OTHER_MAKER[name], pin[0]), "note": note}


def price_reader(run_dir, kind="slide"):
    """For `money.read_picture_price`: today's price of one picture from the maker this run would use."""
    def read():
        price = choose_makers(run_dir, kind)["first"]["price"]
        if price is None:
            raise LookupError("no price per picture is published for this picture maker today")
        return price
    return read


def _skill_74():
    path = bd.KPE.find_adapter()
    if not path:
        _fail("The picture tools on this computer are not finished. Update the skills, then I will try again.")
    spec = importlib.util.spec_from_file_location("skill_74_for_pictures", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _model_list(adapter) -> Tuple[Dict[str, Any], bool]:
    """({model id: its task types}, read live). The list Skill 74 ships with is used when KIE cannot be read."""
    shipped = {model: entry.get("taskType") or [] for model, entry in adapter.registry()[1].items()}
    try:
        live = {row["model"]: row.get("taskType") or shipped.get(row["model"]) or []
                for row in adapter.catalog()[0] if row.get("model")}
    except Exception:  # noqa: BLE001 -- no key yet, or KIE cannot be reached: the run still starts
        live = {}
    return (live, True) if live else (shipped, False)


def _picked(run_dir) -> str:
    """The pick saved for this run (a plan-screen word or an exact id); empty when nobody picked."""
    # shortcut: a run saved on the usual maker looks the same as no pick, so the interview's answer is used then;
    # tell the two apart here once the plan screen can change a pick after the interview.
    value = prompts.chosen_model(run_dir)
    if value != bd.MODEL_T2I:
        return value
    return str(_intake_answer(run_dir, "picture_model") or "")


def _pair(skill, models, word, like) -> Tuple[Optional[str], Optional[str]]:
    """This maker's (text-to-image, image-to-image) ids: the generation of `like`, else the newest on the list."""
    rows = sorted(m for m in models if word in m and skill.variant_of(m) in (None, word))
    newest = max((skill.version_of(m) or [] for m in rows), default=[])
    same = [m for m in rows if skill.version_of(m) == skill.version_of(like)]
    rows = same or [m for m in rows if (skill.version_of(m) or []) == newest]
    return tuple(next((m for m in rows if task in models[m]), None) for task in ("Text to Image", "Image to Image"))


def _about(skill, adapter, live, name, pair, kind) -> Optional[Dict[str, Any]]:
    """What one maker's request needs, from its live form; None when it cannot make this picture."""
    asks, takes = (_form(skill, adapter, live, model) for model in pair)
    photo_field = next((field for field in PHOTO_FIELDS if field in takes), None)
    longest = bd.KPE.check(pair[0], "")["max"]
    if not (photo_field and longest):
        return None
    try:
        price = _price(skill, adapter, pair[0], kind)
    except Exception:  # noqa: BLE001 -- a price that cannot be read never stops a picture; KIE's own count is used
        price = None
    return {"name": name, "text_to_image": pair[0], "image_to_image": pair[1], "photo_field": photo_field,
            "most_photos": takes[photo_field].get("maxItems") or bd.MAX_SLIDE_REFERENCE_URLS,
            "quality": QUALITY[kind] if "quality" in asks else None,
            # The deck builder and the size check read PNG, so ask for it when it is not what the maker sends anyway.
            "output_format": "png" if (asks.get("output_format") or {}).get("default", "png") != "png" else None,
            "longest_prompt": longest, "price": price}


def _form(skill, adapter, live, model) -> Mapping[str, Any]:
    if live:
        try:
            path, _, body = skill.pick_submit(adapter.schema(model)[0])
            return skill.flatten_input(adapter.input_schema(path, body))[0]
        except Exception:  # noqa: BLE001 -- the shipped copy of the same form is used instead
            pass
    return (adapter.reg_entry(model) or {}).get("input_fields") or {}


def _price(skill, adapter, model, kind) -> Dict[str, float]:
    """One picture at our size and quality: KIE's live text when it is per picture, else its published table."""
    table = skill.load_price_evidence()
    said = adapter.cmd_price(model).get("data") or {}
    credits = None
    if str(said.get("price_source")).startswith("catalog") and said.get("unit") in skill.PICTURE_PRICE_UNITS:
        for amount, sizes in re.findall(r"([\d.]+)\s*credits?\s*(?:\([^)]*\))?\s*for\s*([\dK/ ]+)",
                                        said.get("pricing_desc") or ""):
            if credits is None and bd.RESOLUTION in sizes.replace(" ", "").split("/"):
                credits = amount
        if credits is None and said.get("credits_min") == said.get("credits_max"):
            credits = said.get("credits_min")      # one flat price for every size
    if credits is None:
        credits = (skill.reference_table(table, model) or {})[QUALITY[kind]][bd.RESOLUTION]
    return {"credits": float(credits), "usd_per_credit": float(table["usd_per_credit"])}


# --------------------------------------------------------------------------------------------------
# the photos and the logo that go with a slide
# --------------------------------------------------------------------------------------------------

def _photos(run_dir, number) -> List[str]:
    """The logo, then the slide's own photos, then the person's photos when the person is in the picture."""
    root = Path(run_dir)
    slide = prompts._outline_slide(prompts._read_json(root / "plan" / "outline.json"), number)
    copy_doc = prompts._read_json(root / "copy" / ("slide-%03d.json" % number))
    links = [extras._logo_url(root)] + _web_links(slide.get("reference_urls") or copy_doc.get("reference_urls"))
    if str(_intake_answer(root, "people_in_pictures") or "").startswith("me") \
            and prompts._cast_for(root, number, copy_doc, slide):
        links += _web_links(_intake_answer(root, "IMAGE_LINKS"))
    return list(dict.fromkeys(link for link in links if link))


def _web_links(value) -> List[str]:
    if isinstance(value, str):
        value = value.split()
    links = [link.get("url") if isinstance(link, Mapping) else link for link in value or ()]
    try:
        return bd._slide_reference_urls({"reference_urls": [link for link in links if link]})
    except ValueError as exc:
        _fail("One of the photo links cannot be used. Send me links that start with https, then try again.",
              detail=str(exc)[:300])


def _intake_answer(run_dir, key):
    """One interview answer. The interview files it at the top of the intake or in one of its two sections."""
    intake = prompts._read_json(Path(run_dir) / "plan" / "intake.json")
    for part in (intake, intake.get("intake"), intake.get("deck_brief")):
        if isinstance(part, Mapping) and part.get(key):
            return part[key]
    return None


# --------------------------------------------------------------------------------------------------
# one picture: pay once, look until it lands
# --------------------------------------------------------------------------------------------------

def _draw(given, kind, makers_file, text, photos):
    if not given.task_ids and (given.answer or {}).get("state") == "picked_for_you":
        # The timer answered, and that is never a yes to spend more.
        _fail("I have no picture for this slide yet, and making more costs money. I will make one when you say so.",
              ask="picture_fix")
    lines = read_lines(given.run_dir / LEDGER_FILE)
    sent_back = [line for line in lines if line["event"] == "failed" and line.get("redo") == given.unit.name]
    makers = json.loads(Path(makers_file).read_text(encoding="utf-8"))
    # A check that sends the picture back starts it on rung 1 again, so the turn of the other maker is counted here.
    last_of_pass = bool(sent_back) and len(sent_back) % RENDERS_PER_PASS == 0
    maker = (makers["second"] if (given.rung >= 3) != last_of_pass else None) or makers["first"]
    body = bd.picture_payload(
        _final_prompt(given, text, sent_back, maker["longest_prompt"]), photos[:maker["most_photos"]],
        models=(maker["text_to_image"], maker["image_to_image"]), refs_field=maker["photo_field"],
        quality=maker["quality"], output_format=maker["output_format"])
    again = kind if kind != "slide" else "rerender"
    turn = again if sent_back or given.last_reason else kind
    told: List[float] = []      # credits KIE says a finished task used

    def cost():
        return _cost(given, told, (maker["price"] or {}).get("credits", 0.0))

    try:
        return given.save(_wait_for_picture(given, body, turn, again, told), credits=cost())
    except UnitFailed as stop:
        if stop.failed.hold:    # still the same try: its cost is counted when it ends
            raise
        raise UnitFailed(replace(stop.failed, credits=cost()))


def _wait_for_picture(given, body, turn, again, told) -> Path:
    """Start the picture unless its task is already paid for, then look every few seconds until one lands."""
    key = _kie_key()
    ids, starts, open_tag = list(given.task_ids), len(given.task_ids), given.open_tag
    if not ids:
        ids, starts = [_start(given, "submitted", body, key, turn, open_tag)], 1
        open_tag = None
        time.sleep(bd.BATCH_POLL_INTERVAL_S)
    quiet_since = time.monotonic()
    while True:
        gap = bd.BATCH_POLL_INTERVAL_S
        for task_id in list(ids):
            try:
                seen = bd.poll_task_once(task_id, key)
                if seen["state"] != "success":
                    continue
                part = _fetch(given, seen["result_url"], key)
            except (bd.KieTaskFailed, prompt_gate.PromptGateError) as exc:     # no picture, or not 16:9 at our size
                ids.remove(task_id)
                used = exc.credits if isinstance(exc, bd.KieTaskFailed) else seen.get("credits")
                told += [float(used)] if used is not None else []
            except (bd.RateLimited, bd.AuthError):
                gap = bd.POLL_429_SLOW_S    # look more slowly; the task is paid for, so keep its id
            except Exception:  # noqa: BLE001 -- a look or a download that did not get through: look again
                pass
            else:
                told += [float(seen["credits"])] if seen.get("credits") is not None else []
                return part
        if not ids:
            _fail("The picture service could not finish this picture. I will ask for it again.")
        if given.overdue() and starts < MOST_STARTS:
            ids.append(_start(given, "resent", body, key, again, open_tag))
            starts, open_tag, quiet_since = starts + 1, None, time.monotonic()
        elif given.rung >= 3 and starts >= MOST_STARTS \
                and time.monotonic() - quiet_since >= silence_limit("picture") - 2 * gap:
            # The runner's own limit would start this rung again, and pay again, with nobody asked.
            _fail("The picture service took this picture and never sent it back. I will ask for it once more "
                  "when you say so.")
        time.sleep(gap)


def _start(given, event, body, key, turn, open_tag) -> str:
    """One paid start: a turn at the shared counter, our tag on disk, the start, KIE's task id on disk."""
    if open_tag:
        given.send("possible_double_pay", tag=open_tag)     # KIE cannot look a task up by our tag
    front = False

    def waiting(seconds):
        given.alive()
        time.sleep(seconds)

    while True:
        # Tag and submitting line before the turn: the counter stamps its slot when the
        # turn is taken, so no disk write sits between that stamp and the POST.
        tag = given.new_tag()
        given.send("submitting", tag=tag, model=body["model"])
        try:
            lease = governor.acquire("kie", kind=turn, front=front, key=key, sleep=waiting)
        except Exception as exc:  # noqa: BLE001 -- no count, no start
            _fail("The picture line on this computer is not ready, so I sent nothing. I will try again.",
                  detail=str(exc)[:300], wait_seconds=HOLD_WAIT_SECONDS, tag=tag)
        try:
            try:
                task_id = bd.create_task(body, key)
            except bd.RateLimited:      # not started: back to the front of the line, however often it happens
                given.send("provider_slow_down", provider="kie", tag=tag)
                front = True
                continue
            except bd.CreditsOut as exc:
                _fail("Your picture credits have run out. Add credits, then pick Try again.",
                      detail=str(exc)[:300], tag=tag, ask="credits_out")
            except bd.AuthError as exc:
                _fail("Your picture key did not work. It may be old or typed wrong. Add a fresh key, then pick "
                      "Try again.", detail=str(exc)[:300], tag=tag, ask="key_refused")
            except Exception as exc:  # noqa: BLE001
                _not_started(exc, tag, first_time=not open_tag)
            given.send(event, tag=tag, task_id=task_id, model=body["model"])
            return task_id
        finally:
            governor.release(lease)


def _not_started(exc, tag, first_time):
    """End a try whose start gave no task id. The tag is closed only when KIE surely holds no task for it."""
    refused = bd.start_was_refused(exc)
    answered = isinstance(exc, bd.KieStartError) or isinstance(exc.__cause__, urllib.error.HTTPError)
    if refused and answered:
        _fail("The picture service would not take this picture. I will ask again.", detail=str(exc)[:300], tag=tag)
    if refused or (first_time and isinstance(exc, OSError)):
        # Not reached at all, or no answer: a wait, no rung. A start with no answer may have been paid for, so only
        # the first one waits for free; the next uses a rung, and the ladder ends at the person.
        _fail("I cannot reach the picture service. I will try again in a minute.", detail=str(exc)[:300],
              tag=tag if refused else None, hold="kie")
    _fail("The picture service is having trouble. I will ask again in a minute.", detail=str(exc)[:300],
          wait_seconds=HOLD_WAIT_SECONDS)


def _fetch(given, url, key) -> Path:
    """Save the finished picture beside the unit's file and check its shape and size."""
    part = given.new_part()
    try:
        bd.download_image(url, part, key)
        prompt_gate.verify_aspect_ratio(part)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return part


def _final_prompt(given, text, sent_back, longest) -> str:
    """The slide's prompt, plus what to put right, never past the maker's limit."""
    text = bd._ensure_english_pin(text.strip())
    if len(text) > longest:
        _fail("The picture request for this slide came out too long to send. I will write it again.",
              detail="%d characters, the limit is %d" % (len(text), longest))
    typed = str((given.answer or {}).get("answer") or "")
    choices = (given.answer or {}).get("choices") or ()
    buttons = ("try again", "use this one", "use this version", "tell me what to change",
               "let me tell you what to change", "let me change the words on this slide",
               "continue", "continue after top-up")
    if (typed.strip().lower() in buttons or not choices
            or any(typed in (choice.get("key"), choice.get("label")) for choice in choices)):
        typed = ""      # a tap, not words of their own
    for lead, note in (("PUT THIS RIGHT", sent_back[-1].get("reason") if sent_back else ""), ("ALSO ASKED FOR", typed)):
        note = "\n\n%s: %s" % (lead, " ".join(str(note).split())) if note else ""
        # shortcut: a note that does not fit is cut at the limit; shorten the scene instead if checks keep losing theirs.
        text += note[:longest - len(text)]
    return text


def _cost(given, told, price) -> float:
    """Credits since this unit's last line with a cost: what KIE told us, and the list price for every other start."""
    starts = 0
    for line in read_lines(given.run_dir / LEDGER_FILE):
        if line.get("unit") == given.unit.name:
            if line["event"] in ("done", "failed"):
                starts = 0
            elif line["event"] in ("submitted", "resent", "possible_double_pay"):
                starts += 1
    return sum(told) + max(0, starts - len(told)) * price


def _kie_key() -> str:
    try:
        return bd.load_api_key()
    except SystemExit:
        _fail("I do not have a picture key yet. Add one, then pick Try again.", ask="key_refused")


def _fail(reason: str, **fields: Any):
    raise UnitFailed(Failed(reason, **fields))

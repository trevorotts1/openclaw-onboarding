"""video_generic.py - the video road that is driven by the model list alone (R-VID-9): the client's own
plan, and the other video makers the card has under "Which tools?".

What a maker is asked for comes from its entry in 67-kie-video/models.json: how long a clip may be, which
sizes there are, how many pictures it takes and whether it takes a sound. So a new maker is a new entry,
and no new code. HappyWan and MiniMax H3 have roads of their own; no Kling id is ever offered or sent.

What this part puts on a clip that is ready, when its words, pictures and sound are there:
    request     {"model", "input"}. pauses.py asks the client before anything over the limit, or with no
                known price, is sent; sender.py sends it and ladder.py makes it again when it fails.
    length_s    the seconds that were asked for, for the plain look at the clip (eyes.py)
    lip_sync    "sound": the maker hears the voice of the piece and moves the mouths to it (R-LIP-1).
                "close-ups": it takes no sound, so OmniHuman makes every line that is marked close-up, as
                on the cheaper road (R-LIP-5). lipsync.py reads this.
A maker that may not be used, such as an own plan with a hole in its entry, gets nothing: the clip says
why in `error`, and goes on by itself once the entry is whole.

For the card and the plan screen, before there is a run:
    own_plan(profile)              the entry of the client's own plan when it may be offered, else None.
                                   questionnaire.py takes bool() of it as profile["own_plan_ready"]
    order_facts(choice, profile)   what a pick under "Which tools?" puts in the order
    plan_line(choice, profile)     the one line that says the own plan is slower, and why
What the order may hold: video_model, resolution, and shape ("16:9" is wide, everything else is tall; with
"both" the clip says which, as planner.py names it).

shortcut: the one sender knows one door, KIE. An own plan at an address of its own (`create_endpoint` of
the Agnes entry) needs a door in sender.py before its entry is completed and the choice shows.
"""
from __future__ import annotations

import os
import re
from types import SimpleNamespace

from . import clips, cut_plan, ladder, planner, reference_planner, story, timings

OWN = "own-plan"                                           # the id of the choice in questions.json
NAMES = ("canonical_model_id", "display_name", "family", "aliases", "model_enum")


# ── what the entry says ─────────────────────────────────────────────────────

def problem(row):
    """Why this road sends nothing to the maker of this entry, or None."""
    from choice_card.intake_card import questionnaire      # R-REG-4: what an own-plan entry must hold
    if row is None:
        return "the model list does not know this video maker"
    if "kling" in str([row.get(name) for name in NAMES] + [_family(row)]).lower():
        return "no Kling model is sent"
    holes = questionnaire.own_plan_problems(row) if row.get("own_plan") else []
    holes += [fact for fact, there in (("longest_clip", _lengths(row)[0]), ("sizes", row.get("resolutions")))
              if not there and fact not in holes]
    return "its entry in the model list does not hold: %s" % ", ".join(holes) if holes else None


def _family(row):
    """The card's line of a maker that KIE has under one id for its whole family, as Veo is; else {}."""
    from choice_card.video_models import video_models
    cid = row.get("canonical_model_id")
    return next((m for m in video_models.MODELS if cid and m.get("kie_tier") == cid), {})


def _lengths(row):
    """(the seconds the entry names, smallest first; may a clip be anything between them?). "4-15s (or -1
    auto)" and [4, 15] are every second from 4 to 15; "4, 6, 8s" and "5s or 10s" only these."""
    said = re.sub(r"\(.*?\)", "", str(row.get("duration_window_seconds") or ""))
    return (sorted(int(float(n)) for n in re.findall(r"\d+(?:\.\d+)?", said)),
            bool(re.search(r"\d\s*[-–]\s*\d|^\[[^,]*,[^,]*\]$", said)))


def _seconds(row, needed):
    """The shortest clip this maker makes that is long enough; the join cuts it to length."""
    known, between = _lengths(row)
    if not known:
        return needed
    if between:
        return min(max(needed, known[0]), known[-1])
    return next((n for n in known if n >= needed), known[-1])


def _size(order, row):
    """This maker's own word for the size the client picked, else for the usual one of the quality card.
    When it does not make that size: the biggest one below it, else its smallest."""
    def lines(word):
        found = re.search(r"(\d+)([PK])", str(word).upper())
        return int(found[1]) * (540 if found[2] == "K" else 1) if found else 0      # 4K is 2160 lines

    wanted = order.get("resolution") or next(size for size in (
        reference_planner._quality(SimpleNamespace(order=pick)).get("resolution") for pick in (order, {})) if size)
    sizes = {lines(word): word.split()[0] for word in row["resolutions"]}           # "720p (base)"
    return sizes[max((n for n in sizes if n <= lines(wanted)), default=min(sizes))]


# ── the card and the plan screen (R-VID-9, R-REG-4, T04-23) ─────────────────

def _makers():
    """The video makers under "Which tools?", from the one questions file."""
    from choice_card.intake_card import questionnaire
    quality = next(q for q in questionnaire.load_questions()["questions"] if q["id"] == "quality")
    return {choice["id"]: choice["text"] for choice in quality["which_tools"]["video_maker"]["choices"]}


def own_plan(profile=None, env=None):
    """The entry of the client's own plan, only where a plan is set up on this computer and its entry is
    complete. Set up is what the profile says (`own_plan_ready`), else that the plan's key is here."""
    from agnes_access import agnes_access                  # the one place that looks for that key
    from choice_card.intake_card import questionnaire
    profile = dict({"models_list": ladder.LISTS["video"]}, **(profile or {}))
    env = os.environ if env is None else env

    def set_up(row):
        if "own_plan_ready" in profile:
            return profile["own_plan_ready"]
        name = row.get("auth_env")
        return agnes_access.key_present(env) if name in agnes_access.ENV_NAMES else env.get(name or "")

    return next((row for row in (questionnaire._load_list(profile) or {}).get("models") or ()
                 if row.get("own_plan") is True and not problem(row) and set_up(row)), None)


def order_facts(choice, profile=None, env=None):
    """What this pick under "Which tools?" puts in the order, or None when it is not one of this road or
    may not be used. The other makers are found by the name the card has for them."""
    from choice_card.video_models import video_models
    if choice == OWN:
        row = own_plan(profile, env)
    else:
        card = next((m for m in video_models.MODELS if m["name"] == _makers().get(choice)), {})
        row = ladder._row(ladder._catalogs(), "video", card.get("kie_tier") or card.get("kie_model"))
    if problem(row):
        return None
    return {"quality": OWN, "video_model": row["canonical_model_id"], "longest_clip_s": _lengths(row)[0][-1],
            "resolution": _size({}, row)}                  # so the price of the pictures card can be found


def plan_line(choice, profile=None, env=None):
    """The one line for the plan screen: this road is slower, and why. In the words of the card, with the
    clip length of the entry. None for every other pick, and where the own plan is not offered."""
    row = own_plan(profile, env) if choice == OWN else None
    return row and re.sub(r"\d+(?=-second)", str(_lengths(row)[0][-1]), _makers()[OWN])


# ── the request of a piece ──────────────────────────────────────────────────

def _request(run, clip, model, row):
    """The request of this piece, or None while reference_planner.py is not done with its pictures."""
    prompt, given = reference_planner._prompt(run, clip), clip.get("reference_pictures")
    if given is None or not all(picture.get("file") for picture in given):
        return None
    number = int(re.search(r"\d+", prompt["id"])[0])
    piece = timings._json(run.items[cut_plan.CUTS]["file"])["pieces"][number - 1]
    asks = {"prompt": story._item_text(prompt), "duration": _seconds(row, piece["ask_s"]),
            "resolution": _size(run.order, row),
            "aspect_ratio": "16:9" if run.order.get("shape") == "16:9" or planner.wide(clip) else "9:16"}
    files = [{"file": picture["file"]} for picture in given]
    heard = clips.facts(run, prompt)["sound"]              # what its prompt says Audio1 is
    if heard:
        sound = next((run.items.get(w) for w in clip.get("waits_for") or ()
                      if w.startswith(cut_plan.SOUND_PIECE)), None)
        if sound is None:
            return None
        asks["reference_audio_urls"] = [{"file": sound["voice_file" if heard == clips.VOICE else "file"]}]
    family = _family(row).get("kie_model")
    if family:                                             # the maker goes inside, and small letters
        return {"model": family, "input": dict(
            asks, model=model, resolution=asks["resolution"].lower(), **(
                {"image_urls": files, "generation_type": "REFERENCE_2_VIDEO"} if files else {
                    "generation_type": "TEXT_2_VIDEO"}))}
    return {"model": model, "input": dict(asks, **({"reference_image_urls": files} if files else {}))}


def _asked(clip):
    return ((clip.get("request") or {}).get("input") or {}).get("duration")


def _prepare(run, clip, model, row):
    """Put the request on a clip that has none, or mend the length of one: a piece that the ladder cut in
    two may be shorter than what this maker makes.
    shortcut: ladder.py halves the length that was asked for, so halves of a mended clip are planned too
    long for the join. It takes a second or third round of nothing but failures to get there."""
    request, why = clip.get("request"), problem(row)
    if why:
        if clip.get("error") != why:
            run.note(clip["id"], error=why)
        return
    if request:
        request = dict(request, input=dict(request["input"], duration=_seconds(row, _asked(clip))))
    else:
        request = _request(run, clip, model, row)
    if request:
        run.note(clip["id"], request=request, length_s=request["input"]["duration"], error=None,
                 lip_sync="sound" if row.get("max_reference_audios") else "close-ups")


# ── the engine's turn ───────────────────────────────────────────────────────

def work(run):
    """The engine's turn (ledger.py): every piece that is ready gets its request in the same turn, so they
    all go at the same time. Everything here is quick."""
    items = list(run.items.values())
    made = {i["id"] for i in items if i["kind"] == "clip"}
    bare = [i for i in items if i["id"] in made and i["status"] == "ready" and (
        not i.get("request") or _asked(i) not in (None, i.get("length_s")))]
    again = [i for i in items if i.get("rewrite_for") in made and i["status"] == "todo"]
    model = reference_planner.video_model(run) if bare or again else None
    if not model or ladder._road(run, {"request": {"model": model}}) != OWN:
        return False
    row = ladder._row(ladder._catalogs(), "video", model)
    for clip in bare:
        _prepare(run, clip, model, row)
    longest = (row or {}).get("vendor_hard_cap_chars")
    for text in again if longest else ():                  # the ladder's new words fit this maker too
        most = int(clips.SHARE * longest)
        if text["max_chars"] > most:
            run.note(text["id"], max_chars=most)
    return False

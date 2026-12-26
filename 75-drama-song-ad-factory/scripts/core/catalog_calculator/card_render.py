"""card_render — the one-click choice card with real dollar figures (B4).

Every dollar figure on the card comes from Skill 74 ``price`` through the
price extension (``catalog_calculator.extensions``), the single price
authority (plan 5.4, choice-card-spec section 4). This module never computes
a rate: it renders rows, and the row prices come from the priced envelope the
extension returns. When any live rate cannot be read the card says "Price
unavailable" and refuses to approve — paid work never starts on a partial
price (choice-card-spec 4.3-4.4, fail closed).

The rows are ``INSTRUCTIONS.md`` lines 213-221, in order: Length, Shape,
Style, Music, Voice, Clips, Video model. The total line carries the measured
planning allowance (``budget_contingency``) the same way the paid extension
does.

``price_fn`` is the Skill 74 ``price`` adapter (or any callable that answers
the same JSON for ``(model, units)``). With no ``price_fn`` the card renders
unpriced: rows only, "Price unavailable" total, approval blocked.

Stdlib only. No network: the price callable is injected.
"""
import os
import sys

_CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _CORE not in sys.path:
    sys.path.insert(0, _CORE)
import budget_contingency as BC      # the one planning-allowance policy

try:  # package import (core.catalog_calculator)
    from .extensions import price_card_ext
    from .extensions import base_bridge
    from . import agnes_price
except ImportError:  # script import from inside this directory
    from extensions import price_card_ext                 # type: ignore
    from extensions import base_bridge                    # type: ignore
    import agnes_price                                   # type: ignore

try:
    from choice_card.looks import looks as LOOKS
    from choice_card.video_models import video_models as VM
    from music_styles import music_styles as MS
    from clip_cutdown import clips_for
except ImportError:
    _CORE_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _CORE_HERE not in sys.path:
        sys.path.insert(0, _CORE_HERE)
    from choice_card.looks import looks as LOOKS          # type: ignore
    from choice_card.video_models import video_models as VM  # type: ignore
    from music_styles import music_styles as MS           # type: ignore
    from clip_cutdown import clips_for                    # type: ignore

UNIT_NAME = "catalog-calculator.card-render"

#: The card rows, in INSTRUCTIONS.md 213-221 order.
CARD_ROWS = ("Length", "Shape", "Style", "Music", "Voice", "Clips",
             "Video model")

#: Skill 74 model ids behind each row's priced work (fixture + D5 default).
DEFAULT_VIDEO_MODEL = "hailuo/02-image-to-video-standard"   # Hailuo 02 Standard at 768P (D5)
DEFAULT_IMAGE_MODEL = "google/imagen4-fast"         # one keyframe per shot
DEFAULT_MUSIC_MODEL = "ai-music-api/generate"       # one Suno generation

#: Length row -> seconds, for pricing and shot maths.
LENGTH_SECONDS = {
    "60 seconds": 60,
    "90 seconds": 90,
    "2 minutes": 120,        # F15 menu; also keeps the unpriced storyboard
                             # line honest: 2 minutes -> 24 pictures
    "3 minutes": 180,
    "5 minutes": 300,
    "10-minute long version": 600,
}

#: Length row -> offered clip line (INSTRUCTIONS.md row 6). Which lengths get
#: clips comes from core/clip_cutdown (the code that cuts them), so the card
#: can never promise a clip the pipeline does not make. Cutting is free, so the
#: price of the ad already includes the clips.
_NO_CLIPS = "not offered (60/90-second lengths only)"
_WITH_CLIPS = "automatic 60-second and 90-second clips (included in the price)"
CLIPS_OFFER = {k: (_WITH_CLIPS if clips_for(v) else _NO_CLIPS)
               for k, v in LENGTH_SECONDS.items()}

RETAKE_RATE = float(BC.RATE)  # public alias; the rate lives in budget_contingency


def _cents(value):
    return int(round(float(value) * 100))


def default_choice(card, model=None):
    """The D5/D24 default choice for one ad, from a card's five fields.
    ``model`` is the client's video model table entry (default: H3).

    Batch cards choose the five fields once; this turns them into the
    calculator's ``choice`` + shipped fixtures, so a card renders with real
    prices without any operator path or catalog sync state.
    """
    label = str(card.get("length") or "60 seconds")
    try:    # the intake option text ("3 minutes + 60s and 90s clips") is not a LENGTH_SECONDS key
        length = LENGTH_SECONDS.get(label) or VM.length_seconds(label)
    except ValueError:
        length = 60
    shape = str(card.get("shape") or "9:16")
    shapes = ("9:16", "16:9") if shape == "both" else (shape if shape in
                                                       ("9:16", "16:9") else "9:16",)
    return {
        "length_seconds": length,
        "shapes": list(shapes),
        "model": (model or VM.chosen())["kie_model"],
        "music_model": DEFAULT_MUSIC_MODEL,
        "image_model": DEFAULT_IMAGE_MODEL,
        "main_characters": card.get("main_characters") or 1,
    }


def price_envelope(card, price_fn, state_store=None, run_id=None, catalog=None):
    """THE price: the question, the final card and batch all call this.

    The client's model comes from card["video_model"] (option number) or the run
    state lock; the video line is priced at the resolution the factory renders,
    everything else (pictures, song, lip-sync) through ``price_fn``.
    Returns (envelope, model_entry).
    """
    m = VM.chosen(state_store, run_id, card.get("video_model"))
    env = price_card_ext(default_choice(card, m), VM.catalog_for(m, catalog or _load_shipped_catalog()),
                         VM.rated_price_fn(m, price_fn))
    return env, m


def quote(n, length_label, agnes=False, price_fn=None):
    """Question price for option n at the chosen length: the card's own total
    with its measured planning allowance, in dollars (None if the card cannot
    price it).

    ``agnes=True`` quotes an Agnes card (SPEC A9): its only money lines are the
    song and the lip-sync close-ups, so it needs a Skill 74 ``price_fn`` —
    with none there is no total at all, never a made-up number."""
    if not agnes:
        env, _m = price_envelope({"length": length_label, "video_model": n}, None)
        card = env.get("card") if env.get("state") == "ok" else None
        return card["spending_limit_usd"] if card else None
    if price_fn is None:
        return None
    env = agnes_price.envelope({"length": length_label, "agnes": "yes"}, price_fn)
    card = env.get("card") if env.get("state") == "ok" else None
    return card["spending_limit_usd"] if card else None


def _row_values(card, model=None):
    """The seven INSTRUCTIONS.md row values in card order."""
    shape = str(card.get("shape") or "9:16")
    voice = str(card.get("voice") or "all-suno")
    voice_label = {"all-suno": "All Suno", "velvet-voiceover":
                   "Velvet Voiceover"}.get(voice, voice)
    return {
        "Length": str(card.get("length") or "60 seconds"),
        "Shape": shape,
        "Style": _style_label(card.get("style")),
        "Music": _music_label(card.get("music")),
        "Voice": voice_label,
        "Clips": CLIPS_OFFER.get(str(card.get("length") or "60 seconds"),
                                 "automatic 60-second and 90-second clips"),
        "Video model": VM.row_label(model or VM.chosen(None, None, card.get("video_model"))),
    }


def _style_label(style_id):
    try:
        return LOOKS.LOOK_LABELS.get(style_id, style_id or "Lifelike 3D")
    except Exception:
        return str(style_id or "Lifelike 3D")


def _music_label(music_id):
    try:
        return MS.style(music_id).get("label", music_id or "Soul Ballad")
    except Exception:
        return str(music_id or "Soul Ballad")


def render(card, price_fn, state_store=None, run_id=None):
    """The one-click card in plain text, dollar figures included.

    ``card`` is any card dict with the five once-chosen fields (batch make_card
    or the intake card). ``price_fn`` is the Skill 74 ``price`` adapter
    ``(model, units) -> JSON``; None means render unpriced.

    FU-U11: when the card carries a book plan (``book_plan``), the Book shots
    APPROVAL BLOCK is appended -- approvals and notices, never a new choice.

    SPEC A9: a card that says ``agnes == "yes"`` is priced by
    ``agnes_price.envelope`` -- song and lip-sync only -- and its video and
    picture lines read "included in your Agnes plan" with no figure, plus the
    one Agnes video-time line. Every other card renders exactly as before.

    Returns (text, priced_ok). The card always renders every row; a card
    whose price cannot be read says "Price unavailable" on the total and is
    safe to show, and approval must stay blocked (fail closed, 4.4).
    """
    model = VM.chosen(state_store, run_id, card.get("video_model"))
    values = _row_values(card, model)
    lines = []
    priced_ok = False
    total = None
    envelope = None
    song_extra = None
    agnes = card.get("agnes") == "yes"

    if price_fn is not None:
        # The shipped catalog is data in the repo, never an operator path.
        try:
            if agnes:
                envelope = agnes_price.envelope(card, price_fn)
            else:
                envelope, _m = price_envelope(card, price_fn, state_store, run_id)
            ok_card = envelope.get("card") if envelope.get("state") == "ok" else None
            if ok_card:
                priced_ok = True
                total = ok_card["price_usd"]
                if card.get("song_choices"):      # SONG APPROVAL = Yes: 2 extra song generations
                    song_extra = 2 * float(_row_dollars(ok_card)["Music"])
                    total += song_extra
                row_dollars = _row_dollars(ok_card)
            else:
                row_dollars = None
        except Exception:
            priced_ok = False
            row_dollars = None
    else:
        row_dollars = None

    for row in CARD_ROWS:
        if agnes and row in agnes_price.INCLUDED_ROWS:
            figure = "included in your Agnes plan"    # no figure on an Agnes line
        else:
            figure = "$%.2f" % row_dollars[row] if (row_dollars and row in row_dollars) else ""
        lines.append("  %-12s %s%s" % (row + ":", values[row],
                                       ("   " + figure) if figure else ""))

    if agnes:
        n, _why = agnes_price.video_seconds(card)
        if n is not None:
            lines.append("  %-12s %s" % ("Agnes video time:",
                                         "about %d of your %d seconds today"
                                         % (n, agnes_price.DAILY_VIDEO_S)))
        pics, _why = agnes_price.image_count(card)
        if pics is not None:
            lines.append("  %-12s %d (a start and an end picture for each of %d clips)"
                         % ("Agnes pictures:", pics[0], pics[1]))

    if card.get("song_choices"):
        lines.append("  %-12s 3 labelled versions to choose from (2 extra songs%s), nothing else starts until you pick"
                     % ("Song picks:", (", added $%.2f, included in the total" % song_extra)
                        if priced_ok and song_extra is not None else ", price unavailable"))
    plan = ((envelope or {}).get("card") or {}).get("image_plan") if priced_ok else None
    if plan:
        lines.append("  %-12s %d character reference pictures + %d shot pictures "
                     "(added $%.2f for the reference pictures, included in the total)"
                     % ("Images:", plan["reference_images"], plan["keyframe_images"],
                        plan["reference_set_usd"]))
    _append_storyboard_line(lines, envelope if priced_ok else None, card)
    if priced_ok and total is not None:
        extra = song_extra or 0.0           # the two extra songs carry the allowance too
        retake = ok_card["retake_allowance_usd"] + BC.contingency(extra)
        lines.append("")
        lines.append("  %-12s $%.2f + $%.2f retake allowance (%s) = $%.2f"
                     % ("Total:", total, retake, BC.label(),
                        ok_card["spending_limit_usd"] + BC.envelope(extra)))
    else:
        lines.append("")
        lines.append("  %-12s Price unavailable -- media generation pricing is "
                     "not readable, nothing starts" % "Total:")
        reasons = [str(r) for r in ((envelope or {}).get("reasons") or [])]
        if reasons:
            lines.append("  (%s)" % "; ".join(reasons[:4]))
    lines += _book_block(card)
    return "\n".join(lines), priced_ok


def _book_block(card):
    """FU-U11: the Book shots approval block lines, or [] for a non-book card.

    Imported lazily so a card render never depends on the book module being
    present (and a non-book card never pays for it).
    """
    plan = (card or {}).get("book_plan")
    if not plan:
        return []
    try:
        from book_shot import book_shot as BS
    except ImportError:
        return ["", "Book shots: the book plan is present but the book module "
                    "could not be loaded, so its rows cannot be shown."]
    notes = list((card or {}).get("card_notes") or [])
    return [""] + BS.plan_card_block(plan, notes)


def _append_storyboard_line(lines, envelope, card):
    """DEL-15 (choice-card-spec 3.12): state the storyboard picture count.

    The count is calculator arithmetic, not a price, so it renders whether or
    not Skill 74 answered: the priced envelope when available, otherwise the
    same shipped calculator the extension bridges to. No rate is printed next
    to the count - every price still comes from Skill 74 (section 4).
    """
    priced = ((envelope or {}).get("card") or {})
    pictures = priced.get("storyboard_pictures")
    cap = priced.get("storyboard_picture_cap")
    shots = priced.get("shots_per_shape")
    if pictures is None:
        try:
            calc = base_bridge.load_calculator(base_bridge.find_calculator())
            seconds = LENGTH_SECONDS.get(str(card.get("length") or "60 seconds"), 60)
            pictures = calc.shot_count(seconds)
            cap = calc.storyboard_cap()
        except Exception:
            return  # a missing calculator already fails the card closed
    if not pictures:
        return
    if shots:
        tail = "separate from the %s video shots above" % shots
    else:
        tail = "separate from the video shot count"
    lines.append("  %-12s %s storyboard pictures (cap %s from configuration; %s)"
                 % ("Storyboard:", pictures, cap if cap is not None else "?", tail))


def _load_shipped_catalog():
    """The repository fixtures catalog (data in the repo, no operator path)."""
    import json
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, "extensions", "fixtures", "catalog.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _row_dollars(priced_card):
    """Row -> USD, from the priced envelope's line items.

    Row prices: Length and Shape are realized by the video line (the video
    job is length x shapes), Style by the keyframe/image line, Music by the
    one Suno generation. Voice and Clips are free rows (cutting is free).
    """
    by_component = {}
    for li in priced_card.get("line_items") or []:
        component = li.get("component") or "video"
        by_component[component] = float(li.get("usd") or 0.0)
    video = by_component.get("video", 0.0)
    image = by_component.get("image", 0.0)
    music = by_component.get("music", 0.0)
    lip_sync = by_component.get("lip_sync", 0.0)
    return {
        "Length": video,
        "Shape": image,       # keyframes are per shot per shape
        "Style": image + lip_sync,
        "Music": music,
        "Voice": music,       # All Suno: the song IS the voice
        "Clips": 0.0,         # cutting is free (no new AI media)
        "Video model": video,
    }


def price_fn_default(adapter_path=None):
    """Skill 74 ``price`` adapter for an installed 74-kie-live-adapter.

    None adapter path -> the one found by the video router's own search
    order. Returns None when no adapter exists on this machine; callers then
    render "Price unavailable" (fail closed), never a made-up number.
    """
    import json
    import subprocess as _sp
    script = _find_adapter(adapter_path)
    if script is None:
        return None

    def run(model, units):
        argv = [sys.executable, script, "price", "--model", model, "--units", str(units)]
        if str(model).startswith("ai-music-api/"):
            # our song never uses Max Mode (suno-v6.json max_mode false; song.py refuses others):
            # quote the plain request (12 credits), not the Max Mode tier
            argv.append("--no-max-mode")
        proc = _sp.run(argv, capture_output=True, text=True, timeout=60)
        try:
            resp = json.loads(proc.stdout)
        except ValueError:
            resp = {"state": "fail", "error": {
                "code": "bad_response",
                "msg": "skill74 printed no JSON (rc=%s)" % proc.returncode}}
        # The live adapter answers state success/fail; the calculator's
        # contract (unit V2-W0-U2) says ok/fail. Translate here, never in
        # the copied calculator, so its own suite keeps its semantics.
        if isinstance(resp, dict) and resp.get("state") == "success":
            resp = dict(resp, state="ok")
        return resp
    return run


def _find_adapter(explicit=None):
    """Absolute path of kie_live_adapter.py, or None."""
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    env = os.environ.get("DSAF_SKILL74_ADAPTER")
    if env and os.path.isfile(env):
        return env
    here = os.path.dirname(os.path.abspath(__file__))
    root = here
    for _ in range(6):  # catalog_calculator -> core -> 75 -> onboarding root
        probe = os.path.join(root, "74-kie-live-adapter", "scripts",
                             "kie_live_adapter.py")
        if os.path.isfile(probe):
            return probe
        parent = os.path.dirname(root)
        if parent == root:
            break
        root = parent
    return None
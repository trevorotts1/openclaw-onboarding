#!/usr/bin/env python3
"""agnes_plan: fixed 10-second Agnes segments and the prompts for them.

SPEC A5 (decided): the Agnes path does not ask for one clip per shot. It cuts
the delivered timeline D into ``ceil(D / 10)`` fixed windows of ``seconds
"10"``, the last one trimmed to D, behind a hard 5-minute cap. SPEC A7 gives
the lip-sync close-up prompt. Trial A measured the prompt structure that works
(RESEARCH.md test A): character bible, style bible, framing, setting, a
second-by-second nine-channel direction, physics, continuity, the text ban,
palette, expression library, self-check.

Pure functions, stdlib only: no file, no network, no key, no spend. The
5,000-20,000 character band belongs to the door (``agnes_dispatch``), which is
why ``video_prompt`` hands back the count instead of judging it.

Run: python3 -m pytest -q scripts/core/agnes_plan
"""
from __future__ import annotations

import math
import os
import sys

_CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _CORE not in sys.path:
    sys.path.insert(0, _CORE)
import budget_contingency as BC         # the one planning-allowance policy

TOOL_NAME = "agnes_plan"
TOOL_VERSION = "0.1.0"

#: One Agnes clip is exactly ``seconds "10"`` (SPEC A5.1; the door refuses any
#: other value locally).
SEGMENT_S = 10

#: Trevor 2026-12-01 (binding): every image-to-video clip uses TWO approved
#: pictures, a START picture (``first_frame``) and an END picture
#: (``last_frame``). 10 clips = 20 pictures; a 90 s ad = 9 clips = 18 pictures.
FRAMES_PER_CLIP = 2

#: The end picture is the moment this far before the window closes.
END_STEP_S = 0.5

#: The Agnes 5-minute cap (SPEC A5.1, Trevor 2026-10-13): 5 min = 300 s of
#: clips + the planning allowance = 450 s, which still fits the 500-second
#: day with room for a redo. The same number anchors the quota ledger
#: (agnes_quota); this module stays pure and does not import it.
AGNES_MAX_DELIVERED_S = 298

#: SPEC A5.3, restated under v3.0 section 8: need = clips x 10 x (1 + RATE).
ALLOWANCE = float(BC.multiplier())

#: SPEC A6: every still and every video prompt carries this block.
NO_TEXT_BLOCK = ("No words, letters, numbers, logos or signage anywhere in "
                 "the image.")

#: The nine channels of the trial A second-by-second direction (RESEARCH, test
#: A: body, head, face, arms, legs, hair/clothing, props, camera, light).
CHANNELS = ("body", "head", "face", "arms", "legs", "hair/clothing", "props",
            "camera", "light")


class PlanError(ValueError):
    """An input the planner cannot use. Fail loud, carry a code and a reason."""

    def __init__(self, code, message):
        super().__init__("%s: %s" % (code, message))
        self.code = code


def _bad(why):
    return PlanError("AGNES_PLAN_INPUT", why)


def _length(delivered_s):
    """The delivered length in seconds, behind the 5-minute Agnes cap."""
    if isinstance(delivered_s, bool) or not isinstance(delivered_s, (int, float)):
        raise _bad("delivered length must be seconds, got %r" % (delivered_s,))
    if delivered_s <= 0:
        raise _bad("delivered length must be over 0 s, got %r" % (delivered_s,))
    if delivered_s > AGNES_MAX_DELIVERED_S:
        raise PlanError("AGNES_LENGTH_CAP",
                        "Agnes is capped at 5 minutes: %s s delivered is over "
                        "%s s (SPEC A5.1, Trevor 2026-10-13); 7- and 10-minute "
                        "episodes are KIE-only"
                        % (delivered_s, AGNES_MAX_DELIVERED_S))
    return float(delivered_s)


def segments(delivered_s):
    """The fixed windows: ``ceil(D/10)`` of them, last one trimmed to D.

    Returns ``[{"index": 1, "start_s": 0.0, "end_s": 10.0}, ...]``; ``index``
    is 1-based so a caller can say "segment 3". Raises
    ``PlanError("AGNES_LENGTH_CAP")`` past the 5-minute cap.
    """
    d = _length(delivered_s)
    n = int(math.ceil(d / SEGMENT_S))
    return [{"index": i,
             "start_s": float((i - 1) * SEGMENT_S),
             "end_s": min(float(i * SEGMENT_S), d)}
            for i in range(1, n + 1)]


def lipsync_cutaways(segments, lipsync_windows):
    """Map each KIE close-up window onto the Agnes segment it covers.

    A window is ``{"start_s": 23.0, "end_s": 27.5}`` or
    ``{"start_s": 23.0, "duration_s": 4.5}``. The Agnes clip still covers its
    full 10 s and the cutaway is laid over it inside its own window, so a
    cutaway never needs a second Agnes clip (SPEC A5.1). Returns
    ``[{"start_s", "end_s", "segment_index"}]`` in the order given.
    """
    if not segments:
        raise _bad("no segments to map a lip-sync window onto")
    out = []
    for w in lipsync_windows:
        if not isinstance(w, dict) or "start_s" not in w:
            raise _bad("a lip-sync window needs start_s, got %r" % (w,))
        try:
            start = float(w["start_s"])
            end = float(w["end_s"]) if "end_s" in w else start + float(w["duration_s"])
        except (KeyError, TypeError, ValueError):
            raise _bad("a lip-sync window needs end_s or duration_s, got %r"
                       % (w,)) from None
        if math.isnan(start) or math.isnan(end) or end < start:
            raise _bad("a lip-sync window runs backwards or is not a number: %r"
                       % (w,))
        last = segments[-1]
        if start < segments[0]["start_s"] or start > last["end_s"]:
            raise _bad("lip-sync window starts at %s s, outside the %s-%s s "
                       "delivered timeline" % (start, segments[0]["start_s"],
                                               last["end_s"]))
        hit = last
        for s in segments:
            if start < s["end_s"]:
                hit = s
                break
        out.append({"start_s": start, "end_s": end,
                    "segment_index": hit["index"]})
    return out


def need(segments, shapes, frames_per_clip=FRAMES_PER_CLIP):
    """What one run costs the Agnes day: ``{"video_seconds", "images",
    "allowance_seconds"}`` (SPEC A5.2/A5.3: clips x 10 x shapes, plus the
    planning allowance from ``budget_contingency``).

    ``images`` counts a start AND an end picture per clip per shape
    (``frames_per_clip``, default 2): 9 clips = 18 pictures, 10 clips = 20.

    ``segments`` is the list from ``segments()`` (a bare clip count is
    accepted too); ``shapes`` is the list of looks the run makes, one clip and
    two stills (start and end) per shape per segment.
    """
    if isinstance(segments, bool) or not isinstance(segments, (int, float, list, tuple)):
        raise _bad("need() takes the windows from segments() or a clip count, "
                   "got %r" % (type(segments).__name__,))
    clips = int(segments) if isinstance(segments, (int, float)) else len(segments)
    if clips < 0:
        raise _bad("a run cannot have a negative clip count")
    try:
        per_shape = len(shapes)
    except TypeError:
        raise _bad("shapes must be the list of looks, got %r"
                   % (type(shapes).__name__,)) from None
    video_seconds = clips * SEGMENT_S * per_shape
    return {"video_seconds": video_seconds,
            "images": clips * per_shape * int(frames_per_clip),
            "allowance_seconds": round(video_seconds * ALLOWANCE)}


def _beats(blueprint):
    """The blueprint's story beats, ordered (SPEC C1)."""
    beats = blueprint.get("story_beats") if isinstance(blueprint, dict) else None
    if not isinstance(beats, list) or not beats:
        raise _bad("blueprint needs a non-empty story_beats[] (SPEC C1: "
                   "creative/blueprint.json)")
    return sorted(beats, key=lambda b: b.get("start_s") or 0.0)


def _beat_at(beats, t):
    """The beat covering absolute second t; a gap falls to the nearest started beat."""
    for b in beats:
        if (b.get("start_s") or 0.0) <= t < (b.get("end_s") or 0.0):
            return b
    before = [b for b in beats if (b.get("start_s") or 0.0) <= t]
    return before[-1] if before else beats[0]


def _second_row(segment, k, beat):
    """One second of the trial A nine-channel direction."""
    a = segment["start_s"] + k
    b = min(a + 1.0, segment["end_s"])
    body = (beat.get("change") or beat.get("development") or "").strip()
    if not body:
        body = "carry the beat this second belongs to"
    emotion = (beat.get("intended_emotion") or "").strip() or "neutral"
    return (
        "second %d (%.1f-%.1fs) [%s] | body: %s | head: chin level, eyes "
        "leading the body | face: %s | arms: follow the body, hands empty "
        "unless the beat names a prop | legs: planted, weight moving only "
        "where the body moves | hair/clothing: unchanged from the approved "
        "still | props: only the props this beat names | camera: one locked "
        "portrait 9:16 shot, no cut inside the second | light: the setting's "
        "own light, constant across the second"
        % (k + 1, a, b, beat.get("story_beat_id") or "unknown", body, emotion)
    )


def _expressions(beats, segment):
    """The emotions this segment's beats ask for (the expression library)."""
    names = []
    for b in beats:
        if ((b.get("end_s") or 0.0) <= segment["start_s"]
                or (b.get("start_s") or 0.0) >= segment["end_s"]):
            continue
        e = (b.get("intended_emotion") or "").strip()
        if e and e not in names:
            names.append(e)
    return "neutral baseline, then " + ", ".join(names) if names else "neutral baseline"


def video_prompt(segment, blueprint, bibles):
    """The Agnes video prompt for one segment, and its character count.

    ``segment`` is a window from ``segments()``; ``blueprint`` is
    ``creative/blueprint.json`` as SPEC C1; ``bibles`` is
    ``{"character": <character bible text>, "style": <style bible text>}`` for
    the approved look. Returns ``(prompt, len(prompt))`` -- the 5,000-20,000
    character band is the door's judgement, not this module's.
    """
    for key in ("character", "style"):
        text = bibles.get(key) if isinstance(bibles, dict) else None
        if not isinstance(text, str) or not text.strip():
            raise _bad("bibles needs a non-empty %r section" % (key,))
    for key in ("index", "start_s", "end_s"):
        if key not in segment:
            raise _bad("segment needs %r; pass a window from segments()" % key,)
    beats = _beats(blueprint)

    span = segment["end_s"] - segment["start_s"]
    seconds = max(1, int(math.ceil(span - 1e-9)))
    rows = [_second_row(segment, k, _beat_at(beats, segment["start_s"] + k))
            for k in range(seconds)]

    sections = [
        ("AGNES VIDEO PROMPT - 10-second segment %d (%.1f-%.1f s), one "
         "continuous shot, seconds \"10\", keyframe mode, first_frame is the "
         "approved START still and last_frame is the approved END still for "
         "this window"
         % (segment["index"], segment["start_s"], segment["end_s"])),
        "CHARACTER BIBLE\n" + bibles["character"].strip(),
        "STYLE BIBLE\n" + bibles["style"].strip(),
        "FRAMING\n"
        "Portrait 9:16, one continuous shot for the whole 10 seconds, the "
        "storyboard card's own framing, head fully inside the frame, the face "
        "visible whenever the beat turns on an expression, nothing important "
        "in the caption safe zones.",
        "SETTING\n"
        "The approved storyboard setting for this window: same room, same "
        "furniture placement, same time of day and same weather as the still; "
        "no new objects and no background change inside the segment.",
        "SECOND-BY-SECOND DIRECTION (9 channels each)\n" + "\n".join(rows),
        "PHYSICS\n"
        "Motion is solid and continuous: gravity, contact and weight are real "
        "- feet push off the floor, hands meet objects, cloth and hair follow "
        "the movement with a natural lag. No floating, no teleporting, no limb "
        "stretch, no passing through furniture, no impossible holds, no speed "
        "ramps and no slow motion.",
        "CONTINUITY\n"
        "The character keeps the same face, build, hair and wardrobe as the "
        "approved stills in every frame; the opening frame matches first_frame "
        "exactly and motion continues out of it, and the closing frame lands "
        "on last_frame exactly; props stay where they were "
        "put; no re-staging, no costume or lighting change, no cut.",
        "TEXT BAN\n" + NO_TEXT_BLOCK,
        "PALETTE\n"
        "Only the colours of the approved style bible and the still: same "
        "hues, same values, no colour drift between seconds, no new colours, "
        "no filter change.",
        "EXPRESSION LIBRARY\n" + _expressions(beats, segment),
        "SELF-CHECK BEFORE FINISHING\n"
        "The face matches the approved reference in every frame; all nine "
        "channels above are obeyed in every second; no words anywhere; no "
        "extra limbs and no warped hands; no wardrobe or background change; "
        "the last frame matches last_frame.",
    ]
    prompt = "\n\n".join(sections)
    return prompt, len(prompt)


def still_plan(segment, blueprint):
    """The two pictures one clip needs: ``{"start": facts, "end": facts}``.

    The start picture is the story beat at the window's first second; the end
    picture is the beat a small step before the window closes. Each row is
    plain facts (time, beat id, what changes, the intended emotion) that
    ``still_prompts`` feeds through the prompt templates.
    """
    for key in ("index", "start_s", "end_s"):
        if key not in segment:
            raise _bad("segment needs %r; pass a window from segments()" % key)
    beats = _beats(blueprint)
    t_start = float(segment["start_s"])
    t_end = max(t_start, float(segment["end_s"]) - END_STEP_S)
    out = {}
    for role, t in (("start", t_start), ("end", t_end)):
        beat = _beat_at(beats, t)
        out[role] = {
            "role": role, "segment": segment["index"], "t_s": round(t, 3),
            "story_beat_id": beat.get("story_beat_id") or "unknown",
            "action": (beat.get("change") or beat.get("development")
                       or "carry the beat this moment belongs to").strip(),
            "emotion": (beat.get("intended_emotion") or "").strip() or "neutral",
        }
    return out


def still_prompts(segment, blueprint, lock, world=None, text_entry=None,
                  root=None):
    """Both picture prompts for one clip, from the prompt templates.

    Returns ``{"start": {prompt, chars, stamp}, "end": {...}}``. Each shot
    part is built by ``keyframes.picture_prompt.build_picture_prompt`` and
    assembled by ``prompt_templates.prompt_builder.assemble`` with the locked
    role sentence, so both land inside the manifest ``picture_prompt_band``
    with no padding and no hand-written text. A thin spec refuses by name
    (``PICTURE_PROMPT_BELOW_FLOOR``); this never fills it.
    """
    from keyframes import picture_prompt as PP
    from prompt_templates import prompt_builder as PB
    plan = still_plan(segment, blueprint)
    out = {}
    for role in ("start", "end"):
        f = plan[role]
        part = ("Clip %d, %s picture, at %.1f s of the story, beat %s. What "
                "this moment shows: %s. Intended emotion: %s."
                % (f["segment"], role, f["t_s"], f["story_beat_id"],
                   f["action"], f["emotion"]))
        shot = {"shot_id": "seg-%d-%s" % (f["segment"], role),
                "picture_part": part,
                "location_id": segment.get("location_id"),
                "crowd_state": segment.get("crowd_state"),
                "time_of_day": segment.get("time_of_day")}
        shot_part = PP.build_picture_prompt(shot, text_entry=text_entry,
                                            world=world)
        built = PB.assemble({"shot_part": shot_part, "frames_per_clip": 2,
                             "thin_fields": ["action", "framing", "camera",
                                             "light"]},
                            lock, frame_role=role, root=root)
        built["role"] = role
        out[role] = built
    return out


def closeup_prompt(character):
    """The Agnes Image prompt that makes a lip-sync close-up (SPEC A7).

    Front-facing or at most three-quarter head-and-shoulders, face large in
    frame, soft even light, nothing over the mouth, neutral, lips gently
    closed or slightly parted, no teeth showing, no words. The picture used
    for a lip-sync shot is never smiling (Trevor 2026-10-13, both paths).

    This is the Agnes still prompt: it MAKES the close-up the lip-sync picture
    gate then measures (``lip_sync/lip_gate/image_gate.closeup_prompt`` is the
    same rule set as a check on the picture, plus SPEC A6's no-words block,
    which is why the wording lives here and is not imported).
    """
    if not isinstance(character, str) or not character.strip():
        raise _bad("character description is required")
    parts = [
        character.strip().rstrip("."),
        "head-and-shoulders close-up, front-facing or at most a slight "
        "three-quarter turn, never profile, no steep up or down angle",
        "the face fills a large share of the frame, head centred, eyes to lens",
        "soft even light across the whole face, no shadow across the mouth",
        "nothing over the mouth: no hand, no microphone, no hair across the "
        "face, no hat brim, no scarf",
        "neutral expression, lips gently closed or slightly parted, no teeth "
        "showing, never a smiling picture for a lip-sync shot",
        "sharp focus on the eyes and lips, plain background separated from "
        "the head",
    ]
    return ". ".join(p.rstrip(".") for p in parts) + ". " + NO_TEXT_BLOCK


def write_still_files(run_dir, segment_index, total_clips=None, delivered_s=None,
                      root=None):
    """Write one clip's two picture jobs: prompt text and request, per role.

    Reads the run's own ``creative/blueprint.json`` and ``control/look-lock.json``
    (plus ``world/world-bible.json`` and ``storyboard/text-record.json`` when
    present), builds both prompts through ``still_prompts`` (the prompt
    templates, in band, never hand-written) and writes, for each role in
    ``start`` and ``end``::

        generation/segments/segment-N-ROLE.prompt.txt
        generation/segments/segment-N-ROLE-req.json

    Those are the two files the ``agnes-keyframes`` row reads. A thin spec
    refuses by name and writes nothing. Returns ``{"role": {"prompt", "request",
    "chars"}}``.
    """
    import json
    base = os.path.abspath(str(run_dir))

    def _read(rel):
        try:
            with open(os.path.join(base, rel), encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None

    if delivered_s is None:
        if total_clips is None:
            raise _bad("write_still_files needs total_clips or delivered_s")
        delivered_s = int(total_clips) * SEGMENT_S
    windows = segments(delivered_s)
    idx = int(segment_index)
    if idx < 1 or idx > len(windows):
        raise _bad("segment %r is outside 1..%d" % (segment_index, len(windows)))
    blueprint = _read("creative/blueprint.json")
    lock = _read("control/look-lock.json")
    if not isinstance(blueprint, dict):
        raise PlanError("BLUEPRINT_MISSING", "creative/blueprint.json is not on this run")
    if not isinstance(lock, dict):
        raise PlanError("LOOK_LOCK_MISSING", "control/look-lock.json is not on this run")
    built = still_prompts(windows[idx - 1], blueprint, lock,
                          world=_read("world/world-bible.json"),
                          text_entry=_read("storyboard/text-record.json"),
                          root=root)
    receipt = _read("control/card-receipt.json") or {}
    seg_dir = os.path.join(base, "generation", "segments")
    os.makedirs(seg_dir, exist_ok=True)
    out = {}
    for role in ("start", "end"):
        row = built[role]
        prompt_path = os.path.join(seg_dir, "segment-%d-%s.prompt.txt" % (idx, role))
        req_path = os.path.join(seg_dir, "segment-%d-%s-req.json" % (idx, role))
        with open(prompt_path, "w", encoding="utf-8") as fh:
            fh.write(row["prompt"])
        request = {"segment": idx, "frame_role": role, "chars": row.get("chars"),
                   "prompt_stamp": row.get("stamp"), "card_receipt": receipt}
        with open(req_path, "w", encoding="utf-8") as fh:
            json.dump(request, fh, indent=2, sort_keys=True)
        out[role] = {"prompt": prompt_path, "request": req_path,
                     "chars": row.get("chars")}
    return out


def main(argv=None):
    """``still-files``: write both picture jobs for one segment (no spend)."""
    import argparse
    import json
    ap = argparse.ArgumentParser(prog="agnes_plan")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sf = sub.add_parser("still-files", help="Write the start and end picture "
                        "prompt and request files for one segment.")
    sf.add_argument("--run-dir", required=True)
    sf.add_argument("--segment", type=int, required=True)
    sf.add_argument("--clips", type=int, default=None)
    sf.add_argument("--delivered-s", type=float, default=None)
    a = ap.parse_args(argv)
    try:
        out = write_still_files(a.run_dir, a.segment, total_clips=a.clips,
                                delivered_s=a.delivered_s)
    except PlanError as exc:
        json.dump({"outcome": "rejected", "reason_code": getattr(exc, "code", "AGNES_PLAN"),
                   "detail": str(exc)}, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 2
    except Exception as exc:                          # noqa: BLE001
        code = getattr(exc, "code", None) or "AGNES_STILL_FILES_FAILED"
        json.dump({"outcome": "rejected", "reason_code": code, "detail": str(exc)},
                  sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 2
    json.dump({"outcome": "ok", "files": out}, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

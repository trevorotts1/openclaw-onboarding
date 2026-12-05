#!/usr/bin/env python3
"""I3: the planner lists a reference set per main character + one keyframe per
shot, and the cost estimate includes them. Mocked Skill 74, $0.
Run: python3 scripts/core/catalog_calculator/test_image_plan_i3.py"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "extensions"))
try:                                   # pytest imports the catalog_calculator PACKAGE,
    from catalog_calculator import catalog_calculator as C   # noqa: E402
except ImportError:                    # script run gets the module file
    import catalog_calculator as C                       # noqa: E402
import _fixtures as F                                # noqa: E402

SUN = "gpt-image-2-6/sunburst"


def card(**kw):
    env = C.price_card(F.choice(image=SUN, **kw), F.load_catalog(), F.FakeSkill74())
    assert env["state"] == "ok", env
    return env["card"]


def test_image_plan_i3():
    c = card()                              # 60 s, one shape, default 1 main character
    p = c["image_plan"]
    shots = c["shots_per_shape"]            # 60 s / 15 s max shot = 4
    assert shots == 4 and p["image_model"] == SUN
    # Trevor 2026-12-01: the default video model takes an end frame, so every
    # clip needs a START and an END keyframe: 2 per shot.
    assert p["frames_per_clip"] == 2, (c["model_id"], p)
    assert p["reference_images"] == 7 and p["keyframe_images"] == shots * 2, p
    views = {r["view"] for r in p["reference_set"]}
    assert views == {"front", "three-quarter", "side", "neutral", "sad-tired",
                     "happy-relieved", "lipsync-closeup"}, views
    assert [k["shot"] for k in p["keyframes"]] == [1, 1, 2, 2, 3, 3, 4, 4]
    img = [li for li in c["line_items"] if li["component"] == "image"][0]
    assert img["units"] == 15 and img["credits"] == 90.0, img      # 15 images x 6 credits
    assert p["reference_set_usd"] == C.credits_to_usd(42.0)        # the added cost
    # two characters, both shapes: 14 refs + 4 keyframes x 2 shapes
    c2 = card(shapes=("9:16", "16:9"))
    c2 = C.price_card(F.choice(image=SUN, shapes=("9:16", "16:9")) | {"main_characters": ["Ana", "Ben"]},
                      F.load_catalog(), F.FakeSkill74())["card"]
    assert c2["image_plan"]["total_images"] == 14 + 16
    assert c2["price_usd"] > c["price_usd"]                        # cost went up
    # bad character count fails closed
    bad = C.price_card(F.choice(image=SUN) | {"main_characters": 0}, F.load_catalog(), F.FakeSkill74())
    assert bad["state"] == "error" and not bad["start_paid"], bad
    # the choice card shows the added cost
    import card_render as R                                          # noqa: E402
    text, ok = R.render({"length": "60 seconds"}, F.FakeSkill74())
    assert ok and "Images:" in text and "reference pictures" in text, text
    print("ALL CHECKS PASS")

def test_keyframes_are_two_per_clip_for_a_model_that_takes_an_end_frame():
    # Trevor 2026-12-01: 2 pictures per clip when the model takes an end frame
    p = C.image_plan(4, ("9:16",), ["Ana"], SUN, frames_per_clip=2)
    assert p["keyframe_images"] == 8 and p["frames_per_clip"] == 2, p
    assert [k["frame"] for k in p["keyframes"][:4]] == ["start", "end", "start", "end"]
    two_shapes = C.image_plan(4, ("9:16", "16:9"), ["Ana"], SUN, frames_per_clip=2)
    assert two_shapes["keyframe_images"] == 16
    # a start-only model keeps one picture per clip and says why
    one = C.image_plan(4, ("9:16",), ["Ana"], SUN, frames_per_clip=1,
                       end_frame_reason="END_FRAME_UNSUPPORTED:happyhorse-1-1/image-to-video")
    assert one["keyframe_images"] == 4 and one["frames_per_clip"] == 1
    assert one["end_frame_reason"].startswith("END_FRAME_UNSUPPORTED")


if __name__ == "__main__":
    test_image_plan_i3()

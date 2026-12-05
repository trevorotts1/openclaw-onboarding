"""Capability table test (Trevor 2026-12-01): which models take a start AND an
end picture, as the shot router and the video router read them."""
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
sys.path.insert(0, os.path.dirname(HERE))

from shot_router import capabilities as CAP  # noqa: E402
from shot_router import chains, routes
from shot_router.shot_router import route_run
from video_router import video_router as VR  # noqa: E402

TWO = ("minimax-h3/image-to-video", "bytedance/seedance-2-5", "bytedance/seedance-2-mini", "wan/3-0-video",
       "wan/3-0-video-prime", "wan/2-7-image-to-video", "kling-3.0/video",
       "kling/v2-5-turbo-image-to-video-pro", "pixverse-v6/transition")
ONE = ("happyhorse-1-1/image-to-video",)


#: Control fields as the corrected Skill 67 catalog and the live registry carry
#: them (inline, so this test needs no sibling skill on disk).
FIELDS = {
    "happyhorse-1-1/image-to-video": ["image_urls"],
    "bytedance/seedance-2-5": ["generate_audio", "first_frame_url", "last_frame_url"],
    "bytedance/seedance-2-mini": ["generate_audio", "first_frame_url", "last_frame_url"],
    "wan/3-0-video": ["audio", "first_frame_url", "last_frame_url"],
    "wan/3-0-video-prime": ["audio", "first_frame_url", "last_frame_url"],
    "wan/2-7-image-to-video": ["first_frame", "last_frame", "negative_prompt"],
    "kling-3.0/video": ["sound", "first_frame", "last_frame"],
    "kling/v2-5-turbo-image-to-video-pro": ["image_url", "tail_image_url"],
    "pixverse-v6/transition": ["first_frame_image_url", "last_frame_image_url"],
    "minimax-h3/image-to-video": ["first_frame_url", "last_frame_url"],
}


def _entry(model_id):
    return {"canonical_model_id": model_id, "control_fields": FIELDS[model_id],
            "tasks": ["image-to-video"], "max_reference_images": None}


def test_models_that_take_two_pictures_are_read_as_start_plus_end():
    for model in TWO:
        cap = CAP.model_capability(_entry(model))
        assert cap["start_plus_end_in_one_request"] is True, model
        assert cap["frames_per_clip"] == 2, model


def test_a_start_only_model_is_named_with_its_reason():
    for model in ONE:
        cap = CAP.model_capability(_entry(model))
        assert cap["start_plus_end_in_one_request"] is False, model
        assert cap["frames_per_clip"] == 1
        assert cap["end_frame_reason"].startswith("END_FRAME_UNSUPPORTED:" + model)


def test_hailuo_and_kling_25_end_fields_count_as_a_last_frame():
    assert {"end_image_url", "tail_image_url"} <= CAP.LAST_FRAME_FIELDS
    assert {"end_image_url", "tail_image_url"} <= VR.LAST_FRAME_FIELDS
    assert {"image_url"} <= CAP.FIRST_FRAME_FIELDS
    for fields in (["image_url", "end_image_url"], ["image_url", "tail_image_url"]):
        model = {"control_fields": fields, "tasks": ["image-to-video"]}
        ok, und, _why = VR._capability("first_last_frame", model, {})
        assert ok and not und, fields


def test_h3_default_anchors_and_reference_routes_stay_distinct():
    two = {"shot_id": "single-last", "start": 0, "end": 5}
    plan = routes.build_shot_routes([two])
    row = chains.plan_chains(plan["shots"], [two])[0]
    assert row["two_picture_mode"] == "single_request"
    assert row["end_from"] == "own_end_keyframe"
    assert not chains.chain_report([row])["chained_shots"]
    cli = route_run({"shots": [two]})["shot_routes"]["shots"][0]
    assert cli["route"] == "TWO_PICTURE"
    assert [p["purpose"] for p in cli["pictures"]] == ["start keyframe", "end keyframe"]
    for count in (2, 9):
        group = dict(two, has_group=True, reference_ids=list(range(1, count + 1)))
        ref = routes.route_shot(group)
        assert ref["model"] == "minimax-h3/reference-to-video"
        assert ref["reference_image_count"] == count
        assert ref["pictures"][0]["refs"] == group["reference_ids"]
        assert not ref.get("two_picture_mode")
        resolved = ["https://example.invalid/variation-%d.png" % i for i in range(count)]
        explicit = dict(two, model="minimax-h3/reference-to-video", reference_image_urls=resolved)
        assert routes.route_shot(explicit)["reference_image_urls"] == resolved
        explicit_cli = route_run({"shots": [explicit]})["shot_routes"]["shots"][0]
        assert explicit_cli["route"] == "NINE_PICTURE"
        assert explicit_cli["reference_image_urls"] == resolved


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))

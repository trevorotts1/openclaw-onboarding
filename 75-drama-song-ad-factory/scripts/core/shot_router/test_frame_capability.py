"""Capability table test (Trevor 2026-12-01): which models take a start AND an
end picture, as the shot router and the video router read them."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from shot_router import capabilities as CAP  # noqa: E402
from video_router import video_router as VR  # noqa: E402

TWO = ("bytedance/seedance-2-5", "bytedance/seedance-2-mini", "wan/3-0-video",
       "wan/3-0-video-prime", "wan/2-7-image-to-video", "kling-3.0/video",
       "kling/v2-5-turbo-image-to-video-pro", "pixverse-v6/transition")
ONE = ("minimax-h3/image-to-video",)


#: Control fields as the corrected Skill 67 catalog and the live registry carry
#: them (inline, so this test needs no sibling skill on disk).
FIELDS = {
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


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))

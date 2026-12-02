"""frame_support tests: one table test over which models take two pictures."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import frame_support as FS  # noqa: E402

TAKE_BOTH = {
    "agnes-video-2.5-flash": ("first_frame", "last_frame"),
    "bytedance/seedance-2-5": ("first_frame_url", "last_frame_url"),
    "bytedance/seedance-2-mini": ("first_frame_url", "last_frame_url"),
    "veo-3-1": ("image_urls[0]", "image_urls[1]"),
    "wan/2-7-image-to-video": ("first_frame_url", "last_frame_url"),
    "wan/3-0-video": ("first_frame_url", "last_frame_url"),
    "wan/3-0-video-prime": ("first_frame_url", "last_frame_url"),
    "kling-3.0/video": ("image_urls[0]", "image_urls[1]"),
    "kling/v2-5-turbo-image-to-video-pro": ("image_url", "tail_image_url"),
    "pixverse-v6/transition": ("first_frame_image_url", "last_frame_image_url"),
    "hailuo/02-image-to-video-standard": ("image_url", "end_image_url"),
    "hailuo/02-image-to-video-pro": ("image_url", "end_image_url"),
    "google/gemini-omni-flash-1-1": ("first_frame_url", "last_frame_url"),
}
START_ONLY = ("minimax-h3/image-to-video", "happyhorse-1-1/image-to-video",
              "happyhorse/image-to-video", "runway",
              "hailuo/2-3-image-to-video-pro", "omnihuman-2-0")
UNDETERMINED = ("kling-3.0-omni/image-to-video", "pixverse-v6/image-to-video",
                "gemini-omni-video", "some/new-model")


def test_models_that_take_two_pictures():
    for model, (s, e) in TAKE_BOTH.items():
        assert FS.frames_per_clip(model) == (2, None), model
        assert FS.start_field(model) == s and FS.end_field(model) == e, model


def test_start_only_models_are_named_plainly():
    for model in START_ONLY:
        n, reason = FS.frames_per_clip(model)
        assert n == 1, model
        assert reason.startswith(FS.END_FRAME_UNSUPPORTED + ":" + model), reason
        assert FS.end_field(model) is None


def test_conflicting_or_unknown_models_are_not_guessed():
    for model in UNDETERMINED:
        n, reason = FS.frames_per_clip(model)
        assert n == 1 and reason.startswith(FS.END_FRAME_UNDETERMINED), model


def test_a_catalog_that_publishes_both_fields_settles_an_unknown_model():
    entry = {"id": "some/new-model",
             "input_fields": {"first_frame_url": {}, "last_frame_url": {}}}
    assert FS.frames_per_clip("some/new-model", entry) == (2, None)


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))

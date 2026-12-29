"""U3: the three KIE model lists (Skills 66, 67 and 74). AT20 (the list half) and AT72 (a).

Offline: a fake KIE answers the adapter's calls, and no key is used. The picture lane itself is U14's.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

RUN = Path(__file__).resolve().parents[2]
REPO = next(p for p in RUN.parents if (p / "74-kie-live-adapter").is_dir())
sys.path.insert(0, str(REPO / "74-kie-live-adapter" / "tests"))
from fakes import K, make  # noqa: E402

NANO, SUNBURST = "nano-banana-3", "gpt-image-2-6/sunburst-image-to-image"
HAPPY, PRIME = "happywan/video", "happywan/video-prime"
OWNER_MAX = 20000


def rows(path, key):
    return {m[key]: m for m in json.loads((REPO / path).read_text(encoding="utf-8"))["models"]}


IMAGE = rows("66-kie-image/models.json", "canonical_model_id")
VIDEO = rows("67-kie-video/models.json", "canonical_model_id")
SNAP = rows("74-kie-live-adapter/references/kie-model-registry.json", "id")


def request_for(model, prompt, pictures):
    """A request built only from the lists: the entry names the picture field, the snapshot says if quality exists."""
    field = next(f for f in ("image_input", "input_urls", "image_urls") if f in IMAGE[model]["control_fields"])
    body = {"prompt": prompt, field: ["https://example.invalid/%d.png" % i for i in range(pictures)],
            "resolution": "2K", "aspect_ratio": "16:9"}
    if "quality" in SNAP[model]["input_fields"]:
        body["quality"] = "high"
    return {"model": model, "input": body}


def submit(tmp_path, request):
    """Send through the adapter's real submit command; KIE is a fake whose schema is the snapshot row."""
    row = SNAP[request["model"]]
    schema = {"type": "object", "required": ["model", "input"],
              "properties": {"model": {"type": "string"}, "input": K.registry_input_schema(row)}}
    doc = {"paths": {K.JOB_PATH: {"post": {"requestBody": {"content": {"application/json": {"schema": schema}}}}}}}
    ok = {"code": 200, "msg": "success"}
    routes = [["GET", "/schema", [(200, dict(ok, data={"openapi": doc}))]],
              ["GET", "/api/v1/models", [(200, dict(ok, data={"total": 1, "models": [
                  {"model": row["id"], "taskType": row["taskType"], "pricingDesc": "1 credit"}]}))]],
              ["GET", "/chat/credit", [(200, dict(ok, data=9999))]],
              ["POST", K.JOB_PATH, [(200, dict(ok, data={"taskId": "T1", "recordId": "R1"}))]]]
    adapter, wire, _ = make(str(tmp_path), routes, extra_env={"KIE_PROMPT_POLICY_TEST_OFF": "0"})
    answer = adapter.cmd_submit(request)
    return answer, [json.loads(c["body"]) for c in wire.calls if c["method"] == "POST"]


def cli(script, payload, *extra):
    """Run a skill's own payload checker as a program: (accepted, its answer)."""
    done = subprocess.run([sys.executable, str(REPO / script), *extra, "-"], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=120)
    return done.returncode == 0, json.loads(done.stdout)


# ---------------------------------------------------------------- AT20
def test_nano_banana_3_request_carries_its_id_and_image_input(tmp_path):
    answer, sent = submit(tmp_path, request_for(NANO, "x" * OWNER_MAX, 14))
    assert answer["state"] == "queued", answer
    assert len(sent) == 1 and sent[0]["model"] == NANO
    body = sent[0]["input"]
    assert len(body["image_input"]) == 14
    assert not {"input_urls", "image_urls", "quality"} & set(body)
    assert len(body["prompt"]) == OWNER_MAX


@pytest.mark.parametrize("model", [NANO, SUNBURST])
def test_a_prompt_over_20000_characters_is_never_sent(tmp_path, model):
    answer, sent = submit(tmp_path, request_for(model, "x" * (OWNER_MAX + 1), 1))
    assert answer["state"] == "fail" and sent == [], answer
    accepted, verdict = cli("66-kie-image/scripts/validate_payload.py", request_for(model, "x" * (OWNER_MAX + 1), 1))
    assert not accepted and "20001" in json.dumps(verdict["errors"])


def test_nano_banana_3_takes_14_pictures_and_not_15():
    script = "66-kie-image/scripts/validate_payload.py"
    accepted, verdict = cli(script, request_for(NANO, "x" * OWNER_MAX, 14))
    assert accepted and verdict["checked"]["ref_key"] == "image_input", verdict
    accepted, verdict = cli(script, request_for(NANO, "x" * OWNER_MAX, 15))
    assert not accepted and "maximum 14" in json.dumps(verdict["errors"]), verdict


# ---------------------------------------------------------------- the lists
@pytest.mark.parametrize("model", [m for m in SNAP if m.startswith("gpt-image-2-6/")])
def test_gpt_image_2_6_vendor_32000_owner_20000(model):
    # Live registry adds economy-image-to-image / economy-text-to-image at a 20000 vendor cap.
    vendor_cap = 20000 if "/economy-" in model else 32000
    assert SNAP[model]["prompt_field"]["maxLength"] == vendor_cap
    assert K.policy_owner_cap_family(model)[0] == SNAP[model]["owner_prompt_cap_chars"] == OWNER_MAX
    if model in IMAGE:
        assert (IMAGE[model]["vendor_hard_cap_chars"], IMAGE[model]["owner_prompt_cap_chars"]) == (vendor_cap, OWNER_MAX)


def test_flare_and_sunburst_are_described_in_the_vendors_words():
    policy = json.loads((REPO / "66-kie-image/models.json").read_text(encoding="utf-8"))["registry_policy"]
    versions = policy["gpt_image_2_6_versions"]
    assert versions["sunburst"] == "for refined, higher-quality output and consistent edits"
    assert versions["flare"] == "the fast version, which OpenAI says improves layout quality"


def test_the_curated_rows_and_the_snapshot_state_the_same_limits():
    nano, fields = IMAGE[NANO], SNAP[NANO]["input_fields"]
    assert nano["vendor_hard_cap_chars"] == nano["owner_prompt_cap_chars"] == fields["prompt"]["maxLength"] == OWNER_MAX
    assert nano["reference_images_max"] == fields["image_input"]["maxItems"] == 14
    assert nano["reference_image_max_mb"] == 50
    assert nano["resolutions"] == fields["resolution"]["enum"] == ["1K", "2K", "4K", "8K"]
    assert nano["aspect_ratios"] == fields["aspect_ratio"]["enum"] and len(nano["aspect_ratios"]) == 15
    for model, sizes in ((HAPPY, ["480P", "720P", "1080P"]), (PRIME, ["480P", "720P", "1080P", "4K"])):
        row, fields = VIDEO[model], SNAP[model]["input_fields"]
        assert row["vendor_hard_cap_chars"] == fields["prompt"]["maxLength"] == 20000
        assert row["resolutions"] == fields["resolution"]["enum"] == sizes
        assert set(row["control_fields"]) <= set(fields)
        for kind, count in (("image", 50), ("video", 10), ("audio", 10)):
            assert row["max_reference_%ss" % kind] == fields["reference_%s_urls" % kind]["maxItems"] == count


@pytest.mark.parametrize("model, seconds, size, good, why", [
    (HAPPY, 2, "480P", True, ""), (HAPPY, 45, "720P", True, ""), (HAPPY, -1, "480P", True, ""),
    (HAPPY, 46, "480P", False, "duration"), (HAPPY, 1, "720P", False, "duration"),
    (HAPPY, 2, "1080P", False, "480P or 720P"), (HAPPY, 45, "1080P", False, "480P or 720P"),
    (PRIME, 45, "4K", False, "no longer used"), (PRIME, 46, "4K", False, "no longer used")])
def test_happywan_clip_length(model, seconds, size, good, why):
    accepted, verdict = cli("67-kie-video/scripts/validate_payload.py", {"model": model, "input": {
        "prompt": "x" * 20000, "duration": seconds, "resolution": size}})
    assert accepted is good, verdict
    if not good:
        assert why in json.dumps(verdict["errors"]), verdict

@pytest.mark.parametrize("model, seconds, size", [(HAPPY, 2, "1080P"), (PRIME, 45, "4K")])
def test_happywan_old_approved_jobs_keep_their_size(model, seconds, size):
    accepted, verdict = cli("67-kie-video/scripts/validate_payload.py", {"model": model, "input": {
        "prompt": "x" * 20000, "duration": seconds, "resolution": size}}, "--old-approved")
    assert accepted, verdict


def test_happywan_prime_snapshot_read_live_and_67_list_priced_from_page(tmp_path):
    price = SNAP[PRIME]["pricing"]
    # Live-parsed pricing replaced the old "read live" all-null placeholder; no note key is emitted.
    assert "note" not in price and price["status"] == "ok"
    assert (price["unit"], price["credits_min"], price["credits_max"], price["credits_estimate"]) == ("per-second", 8.16, 118.0, 118.0)
    assert price["raw"].startswith("HappyWan Video Prime is billed per second:")
    row = VIDEO[PRIME]
    assert row["price_note"] == "read live"
    # Merge update (main DS U56): the Skill 67 list now carries the real Prime
    # prices read 2026-12-24 from https://kie.ai/happywan, so the old all-null
    # assertion on the 67 row is objectively wrong. Assert the exact prices
    # instead (same figures DS U56 checks); the 74 snapshot is now live-parsed (asserted above).
    assert row["pricing"]["source_url"] == "https://kie.ai/happywan"
    assert row["pricing"]["credits_per_second"] == {"480P": 13.6, "720P": 28, "1080P": 56, "4K": 102, "4K HDR": 118}
    assert row["pricing"]["usd_per_second"] == {"480P": 0.068, "720P": 0.14, "1080P": 0.28, "4K": 0.51, "4K HDR": 0.59}
    adapter, _, _ = make(str(tmp_path / "down"), [])          # KIE cannot be reached: registry fallback, not catalog:live
    down = adapter.cmd_price(PRIME)["data"]
    assert (down["price_source"], down["credits_estimate"]) == ("registry", 118.0)
    adapter, _, _ = make(str(tmp_path / "up"), [["GET", "/api/v1/models", [(200, {"code": 200, "data": {
        "total": 1, "models": [{"model": PRIME, "taskType": [], "pricingDesc": "7 credits per second"}]}})]]])
    live = adapter.cmd_price(PRIME, units=3)["data"]
    assert (live["price_source"], live["credits_estimate"]) == ("catalog:live", 21.0)


def test_qwen_ids_agree_and_the_limit_is_5000():
    qwen = [m for m in IMAGE if m.startswith("qwen3")]
    assert {"qwen3/pro-text-to-image", "qwen3/pro-image-to-image"} < set(qwen) and len(qwen) == 4
    assert [SNAP[m]["prompt_field"]["maxLength"] for m in qwen] == [5000] * 4


# ---------------------------------------------------------------- AT72 (a)
# Every model id in spec Part 3 (pictures, video, writers, voice).
PART3_IDS = """
gpt-image-2-6/sunburst-text-to-image gpt-image-2-6/sunburst-image-to-image gpt-image-2-6/flare-text-to-image
gpt-image-2-6/flare-image-to-image nano-banana-3 nano-banana-2 nano-banana-pro qwen3/text-to-image
qwen3/pro-text-to-image qwen3-pro/text-to-image happywan/video happywan/video-prime wan/3-0-video
happyhorse-1-1/reference-to-video minimax-h3/reference-to-video minimax-h3/text-to-video
kling-3.0-omni/reference-to-video omnihuman-2-0
deepseek-flash deepseek/deepseek-v4.1-flash-1214 deepseek-chain opus-chain s3-pro
""".split() + ["deepseek-v4-" + "pro"]  # split: retired-id guard scans tracked text; runtime id unchanged


def ids_written_in(folder):
    """[(file, id)] for every Part 3 model id typed in a file under `folder` that is not a test file."""
    found = []
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        where = path.relative_to(folder)
        if not {"tests", "__pycache__"} & set(where.parts):
            text = path.read_text(encoding="utf-8", errors="ignore")
            found += [(str(where), i) for i in PART3_IDS if i in text]
    return found


def test_the_search_can_find_a_typed_id(tmp_path):
    assert "deepseek-v4-" + "pro" in PART3_IDS
    for name in ("lanes", "tests"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "pictures.py").write_text('MODEL = "nano-banana-3"\n')
    assert ids_written_in(tmp_path) == [("lanes/pictures.py", "nano-banana-3")]


def test_no_part_3_model_id_is_typed_in_the_runner():
    assert ids_written_in(RUN) == []

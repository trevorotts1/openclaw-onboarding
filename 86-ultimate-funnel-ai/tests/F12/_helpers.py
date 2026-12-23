"""F12 test fixtures: a made-up Skill 48 run after F11's PICK-10 binding, and the real adapter over it.

The receipt shapes follow Skill 48's SOP-FBAD-03..06 and F11's ad_selection.py / selection.py
(`working/s1-selection.json`, `ads/ad-set.json`, `ads/s1-selection.json`).
"""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from pathlib import Path

from ufa.adapters.skill48 import creative_records
from ufa.core.contracts import contract_tests, stand_ins

ROOT = Path(__file__).resolve().parents[3]  # the repository root, where 48-facebook-ad-generator lives
SKILL48 = ROOT / "48-facebook-ad-generator"
PICKS = [68, 3, 61, 7, 12, 18, 22, 31, 40, 55]  # a real non-sorted PICK-10
PROMPT_SECTIONS = list(creative_records.PROMPT_BUILD_ORDER)
SHAPES = list(creative_records.HEADLINE_SHAPES_LOCKED)
CLIENT, RUN, AD_SET, JOB = "client-a", "run-a", "ads-1", "fbad-good-001"
GOAL = "Registrations"
AUDIENCE = "Solo owners who want to outline a book."
AUDIENCE_PROFILE = "working/inputs/audience.md"


def overlay_line(number):
    return f"guest spotlight line number {number}"


def record_id(run_id, pick):
    """F12's Creative record id for one selected overlay: the campaign scopes F11's creative-<pick>."""
    return f"{run_id}:creative-{pick}"


def overlays_text(count=70):
    return "# 70 overlays (fixture)\n" + "\n".join(
        f"{n}. {overlay_line(n)}" for n in range(1, count + 1)) + "\n"


def body_text(position, pick):
    return (f"“Your café” ☕ — here is the next step for overlay {pick}.\n\n"
            f"Second paragraph of ad {position}: the full body words with three calls to action.")


def headline_text(position, pick):
    return f"How to make overlay {pick} work (ad {position})"


def prompt_text(position, pick):
    return (f"Prompt {position} for overlay {pick}: subject, composition, typography, color-grading, "
            f"lighting, quality, facial-intelligence, brand-style-block. Baked words: "
            f"{overlay_line(pick)}.")


def run_data(picks=None, *, overlay_count=70, ad_set_id=AD_SET, job_id=JOB, goal=GOAL,
             promise_ids=None, chosen_ids=None, audience_text=AUDIENCE, audience_profile=AUDIENCE_PROFILE):
    picks = list(PICKS if picks is None else picks)
    promise_ids = list(["promise-1"] if promise_ids is None else promise_ids)
    lines = {n: overlay_line(n) for n in range(1, overlay_count + 1)}
    overlays = overlays_text(overlay_count)
    s1_receipt = {"overlay_count": overlay_count,
                  "word_counts": [len(lines[n].split()) for n in range(1, overlay_count + 1)],
                  "top_line_present": True, "on_mission": True, "audience_wording_preserved": True}
    overlays_sha = hashlib.sha256(overlays.encode("utf-8")).hexdigest()
    s1_sha = hashlib.sha256(json.dumps(s1_receipt, indent=2).encode("utf-8")).hexdigest()
    selected_ids = [f"creative-{pick}" for pick in picks]
    selected_overlays = [{"creative_id": f"creative-{pick}", "overlay_index": pick, "overlay": lines[pick]}
                         for pick in picks]
    chosen_ids = list(selected_ids if chosen_ids is None else chosen_ids)
    by_id = {row["creative_id"]: row for row in selected_overlays}
    human_reply = "PICK: " + ",".join(str(pick) for pick in picks)
    job = {"brief_complete": True, "job_id": job_id, "show_name": "A Real Show",
           "audience_profile_ref": audience_profile, "money_ceiling_usd": 5.0,
           "estimated_cost_usd": 0.65, "cost_estimate_approved": True, "owner": "Owner Name"}
    pick10 = {"selection": picks, "overlay_count": overlay_count, "selected_ids": selected_ids,
              "selected_overlays": selected_overlays, "overlays_sha256": overlays_sha,
              "s1_receipt_sha256": s1_sha, "revision": 1, "source": "owner_pick10",
              "human_reply": human_reply, "picked_at": "2026-12-22T14:30:00Z",
              "ad_set_id": ad_set_id, "ad_set_revision": 1}
    ideas = [{"creative_id": f"creative-{n}", "overlay_index": n, "overlay": lines[n],
              "fit": f"Fits {promise_ids[0] if promise_ids else 'the offer'}: next in the overlay order.",
              "score": 0} for n in range(1, overlay_count + 1)]
    ad_set = {"ad_set_id": ad_set_id, "promise_ids": promise_ids, "goal": goal,
              "overlays_sha256": overlays_sha, "s1_receipt_sha256": s1_sha,
              "overlay_count": overlay_count, "playbook_path": "author_class", "ideas": ideas,
              "revision": 1, "made_at": "2026-12-22T14:30:00Z"}
    choice = {"ad_set_id": ad_set_id, "creative_ids": chosen_ids,
              "selected_overlays": [dict(by_id[cid]) for cid in chosen_ids],
              "selection_revision": 1, "ad_set_revision": 1, "overlays_sha256": overlays_sha,
              "s1_receipt_sha256": s1_sha,
              "human_reply_sha256": hashlib.sha256(human_reply.encode("utf-8")).hexdigest(),
              "source": "owner_pick10", "picked_at": "2026-12-22T14:30:00Z"}
    return {
        "job": job, "overlays_text": overlays, "s1_receipt": s1_receipt, "pick10": pick10,
        "ad_set": ad_set, "choice": choice,
        "bodies": {"body_count": len(picks), "bodies": [
            {"hook_chars": 110, "cta_count": 3, "emoji_count": 3, "text": body_text(i + 1, pick)}
            for i, pick in enumerate(picks)]},
        "headlines": {"headline_count": len(picks), "headlines": [
            {"shape": SHAPES[i % 4], "text": headline_text(i + 1, pick)} for i, pick in enumerate(picks)]},
        "briefs": {"prompt_count": len(picks), "prompts": [
            {"char_count": 19200, "model": "gpt-image-2-6/sunburst-text-to-image",
             "sections": list(PROMPT_SECTIONS), "styleblock_ok": True, "baked_text_present": True,
             "text": prompt_text(i + 1, pick)} for i, pick in enumerate(picks)]},
        "audience_text": audience_text, "audience_profile": audience_profile,
    }


def write_run(host, data, *, client_id=CLIENT, run_id=RUN):
    files = {
        "working/job-manifest.json": data["job"],
        "working/s1-selection.json": data["pick10"],
        "working/checkpoints/s1-receipt.json": data["s1_receipt"],
        "working/checkpoints/s2-receipt.json": data["bodies"],
        "working/checkpoints/s3-receipt.json": data["headlines"],
        "working/checkpoints/s4-receipt.json": data["briefs"],
        "ads/ad-set.json": data["ad_set"],
        "ads/s1-selection.json": data["choice"],
    }
    for path, value in files.items():
        host.keep_file(client_id, run_id, path, json.dumps(value, indent=2, ensure_ascii=False).encode("utf-8"))
    host.keep_file(client_id, run_id, "working/s1-overlays.md", data["overlays_text"].encode("utf-8"))
    if data.get("audience_text") is not None:
        host.keep_file(client_id, run_id, data["audience_profile"], data["audience_text"].encode("utf-8"))


def refusing_child(argv, environment, folder, input_text, timeout_seconds):
    return {"exit_code": 3, "output": f"AF-FBAD-REFUSED: stand-in refusal from {argv[-1]}.",
            "error_output": "", "timed_out": False}


def no_answer_child(argv, environment, folder, input_text, timeout_seconds):
    return {"exit_code": -1, "output": "", "error_output": "", "timed_out": True}


def harness(test, data=None, *, skills=True, child=None, client_id=CLIENT, run_id=RUN):
    """(module, host, store, now, data) over a fresh scratch folder holding one made-up run."""
    folder = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, folder, ignore_errors=True)
    host = stand_ins.OpenClawHostStandIn(folder, skills={48: str(SKILL48)} if skills else {}, child=child)
    now = stand_ins.Clock()
    store = stand_ins.StoreStandIn(host=host, now=now)
    data = run_data() if data is None else data
    write_run(host, data, client_id=client_id, run_id=run_id)
    return creative_records.Skill48Creative(host, store, now), host, store, now, data


def contract_module(test, world):
    if world == "works":
        return harness(test)[0]
    if world == "refuses":
        return harness(test, child=refusing_child)[0]
    if world == "no_answer":
        return harness(test, child=no_answer_child)[0]
    raise AssertionError(f"unknown world {world!r}")


def ask(**changes):
    return contract_tests.command("ads.write", **changes)

"""F15 fixtures: a made-up Skill 48 run whose ten ads carry stable ids, real copy,
targeting, hosted-media proof and (when approved) a signed PUBLISH approval.

The run folder is also a valid F12 input, so Skill 48's real Creative adapter stores the
canonical records the handoff comparison is checked against.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # the repository root, where 48-facebook-ad-generator lives
SKILL48 = ROOT / "48-facebook-ad-generator"
SCRIPTS = SKILL48 / "scripts"
ENGINE = Path(__file__).resolve().parents[2]  # 86-ultimate-funnel-ai
for _entry in (str(ENGINE), str(SCRIPTS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import ad_build_check as abc  # noqa: E402
import build_ad_text_doc as btd  # noqa: E402
import build_plai_brief as bpb  # noqa: E402
from ufa.adapters.skill48 import creative_records  # noqa: E402
from ufa.core.contracts import contract_tests, stand_ins  # noqa: E402

CLIENT, RUN, LOCATION, PROMISE = "client-a", "fbad-good-001", "loc", "promise-1"
GOAL, OBJECTIVE, CAMPAIGN = "Registrations", "OUTCOME_LEADS", "A Real Show — guest recruit"
DESTINATION = "https://example-show.com/apply"
AD_SET = "ads-1"
PICKS = [68, 3, 61, 7, 12, 18, 22, 31, 40, 55]
SHAPES = list(creative_records.HEADLINE_SHAPES_LOCKED)
SECTIONS = list(creative_records.PROMPT_BUILD_ORDER)
DEFAULT_DELIVERED_ORDER = [3, 7, 0, 9, 2, 5, 1, 8, 4, 6]


def overlay_line(number):
    return f"guest spotlight line number {number}"


def body_text(position, pick):
    return (f"“Your café” ☕ — here is the next step for overlay {pick}.\n\n"
            f"Second paragraph of ad {position}: the full body words with three calls to action.")


def headline_text(position, pick):
    return f"Plan overlay {pick} with confidence {position}"


def prompt_text(position, pick):
    return (f"Prompt {position} for overlay {pick}: subject, composition, typography, color-grading, "
            f"lighting, quality, facial-intelligence, brand-style-block. Baked words: "
            f"{overlay_line(pick)}.")


def image_sha(pick):
    return hashlib.sha256(f"image-{pick}".encode("utf-8")).hexdigest()


def _json_bytes(value):
    return json.dumps(value, indent=2, ensure_ascii=False).encode("utf-8")


def run_data(*, picks=None, chosen_ids=None, objective=OBJECTIVE, placements=None,
             goal=GOAL, delivered_order=None, location=LOCATION):
    picks = list(PICKS if picks is None else picks)
    placements = list(["facebook_feed", "instagram_feed"] if placements is None else placements)
    lines = {n: overlay_line(n) for n in range(1, 71)}
    overlays_text = "# 70 overlays (fixture)\n" + "\n".join(
        f"{n}. {lines[n]}" for n in range(1, 71)) + "\n"
    s1_receipt = {"overlay_count": 70,
                  "word_counts": [len(lines[n].split()) for n in range(1, 71)],
                  "top_line_present": True, "on_mission": True, "audience_wording_preserved": True}
    overlays_sha = hashlib.sha256(overlays_text.encode("utf-8")).hexdigest()
    s1_sha = hashlib.sha256(_json_bytes(s1_receipt)).hexdigest()
    selected_ids = [f"creative-{pick}" for pick in picks]
    selected_overlays = [{"creative_id": f"creative-{pick}", "overlay_index": pick, "overlay": lines[pick]}
                         for pick in picks]
    chosen = list(selected_ids if chosen_ids is None else chosen_ids)
    by_id = {row["creative_id"]: row for row in selected_overlays}
    human_reply = "PICK: " + ",".join(str(pick) for pick in picks)
    job = {"brief_complete": True, "job_id": RUN, "show_name": "A Real Show",
           "client_id": CLIENT, "location_id": location, "promise_id": PROMISE, "goal": goal,
           "audience_profile_ref": "working/inputs/audience.md",
           "money_ceiling_usd": 5.0, "estimated_cost_usd": 0.65, "cost_estimate_approved": True,
           "owner": "Owner Name"}
    pick10 = {"selection": picks, "overlay_count": 70, "selected_ids": selected_ids,
              "selected_overlays": selected_overlays, "overlays_sha256": overlays_sha,
              "s1_receipt_sha256": s1_sha, "revision": 1, "source": "owner_pick10",
              "human_reply": human_reply, "picked_at": "2026-12-22T14:30:00Z",
              "ad_set_id": AD_SET, "ad_set_revision": 1}
    ideas = [{"creative_id": f"creative-{n}", "overlay_index": n, "overlay": lines[n],
              "fit": f"Fits {PROMISE}: next in the overlay order.", "score": 0}
             for n in range(1, 71)]
    ad_set = {"ad_set_id": AD_SET, "promise_ids": [PROMISE], "goal": goal,
              "overlays_sha256": overlays_sha, "s1_receipt_sha256": s1_sha,
              "overlay_count": 70, "playbook_path": "author_class", "ideas": ideas,
              "revision": 1, "made_at": "2026-12-22T14:30:00Z"}
    choice = {"ad_set_id": AD_SET, "creative_ids": chosen,
              "selected_overlays": [copy.deepcopy(by_id[cid]) for cid in chosen if cid in by_id],
              "selection_revision": 1, "ad_set_revision": 1, "overlays_sha256": overlays_sha,
              "s1_receipt_sha256": s1_sha,
              "human_reply_sha256": hashlib.sha256(human_reply.encode("utf-8")).hexdigest(),
              "source": "owner_pick10", "picked_at": "2026-12-22T14:30:00Z"}
    bodies = {"body_count": 10, "bodies": [
        {"hook_chars": 110, "cta_count": 3, "emoji_count": 3, "text": body_text(i + 1, pick)}
        for i, pick in enumerate(picks)]}
    headlines = {"headline_count": 10, "headlines": [
        {"shape": SHAPES[i % 4], "text": headline_text(i + 1, pick)} for i, pick in enumerate(picks)]}
    prompts = {"prompt_count": 10, "prompts": [
        {"char_count": 19200, "model": "gpt-image-2-6/sunburst-text-to-image",
         "sections": list(SECTIONS), "styleblock_ok": True, "baked_text_present": True,
         "text": prompt_text(i + 1, pick)} for i, pick in enumerate(picks)]}
    images = {"image_count": 10, "images": [
        {"kie_task_id": f"a27542cb60343417e562afc2be65da{i:02d}", "width": 1500, "height": 1500,
         "model": "gpt-image-2-6/sunburst-text-to-image", "would_cross": False,
         "sha256": image_sha(pick)} for i, pick in enumerate(picks)]}
    group = {"name": "Core fans",
             "explanation": "People who already follow this kind of show — warmest tier.",
             "layer1": [{"name": "Podcasts", "resolved": True, "meta_id": "6003020834693"}],
             "layer2": [{"name": "Audiobooks", "resolved": True, "meta_id": "6003123299417"}],
             "layer3": [{"name": "Self improvement", "flagged_unverified": True}]}
    groups = []
    for name in ("Core fans", "Warm listeners", "Book writers"):
        row = copy.deepcopy(group)
        row["name"] = name
        groups.append(row)
    targeting = {"groups": groups}
    delivered_rows = []
    for i, pick in enumerate(picks):
        delivered_rows.append({
            "idx": i, "image_url": f"https://storage.googleapis.com/msgsndr/{location}/ad-{pick}.png",
            "http_status": 200, "file_id": f"media-{pick}", "sha256": image_sha(pick),
        })
    # The hosted entries are written in a rotated file order on purpose: idx keeps the pairing.
    order = list(DEFAULT_DELIVERED_ORDER if delivered_order is None else delivered_order)
    delivered = [delivered_rows[i] if isinstance(i, int) and 0 <= i < 10 else i for i in order]
    s7 = {"counts": {"selection": 10, "bodies": 10, "headlines": 10, "prompts": 10, "images": 10},
          "delivered": delivered, "campaign_id": RUN,
          "client_id": CLIENT, "location_id": location, "promise_id": PROMISE,
          "goal": goal, "objective": objective, "placements": placements,
          "destination_url": DESTINATION, "destination_ref": "apply-step",
          "usage_rights_ref": "usage-rights-1", "campaign_name": CAMPAIGN}
    return {
        "files": {
            "working/job-manifest.json": job,
            "working/inputs/audience.md": "Solo owners who want to outline a book.\n",
            "working/s1-overlays.md": overlays_text,
            "working/checkpoints/s1-receipt.json": s1_receipt,
            "working/s1-selection.json": pick10,
            "working/checkpoints/s2-receipt.json": bodies,
            "working/checkpoints/s3-receipt.json": headlines,
            "working/checkpoints/s4-receipt.json": prompts,
            "working/checkpoints/s5-image-receipt.json": images,
            "working/checkpoints/s6-targeting.json": targeting,
            "working/checkpoints/s6-targeting-brief.md": "# targeting brief (fixture)\n",
            "working/checkpoints/s7-deliver-receipt.json": s7,
            "ads/ad-set.json": ad_set,
            "ads/s1-selection.json": choice,
        },
        "picks": picks,
    }


class Run:
    def __init__(self, rd: Path, host, store, creatives: dict, data: dict):
        self.rd, self.host, self.store, self.creatives, self.data = rd, host, store, creatives, data

    def path(self, rel):
        return self.rd / rel

    def load(self, rel):
        return json.loads(self.path(rel).read_text())

    def write(self, rel, value):
        target = self.path(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(value, (dict, list)):
            target.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
        elif isinstance(value, bytes):
            target.write_bytes(value)
        else:
            target.write_text(str(value), encoding="utf-8")

    def build(self):
        doc = btd.build(self.rd)
        brief = bpb.build(self.rd, CAMPAIGN)
        return brief, doc

    def approve(self, **changes):
        handoff = abc.compose_handoff(self.rd)
        receipt = {
            "approved_by": "Owner Name",
            "approval_received_at": "2026-12-22T14:30:00Z",
            "owner_confirmed": True,
            abc.APPROVAL_CONTENT_FIELD: abc.handoff_content_digest(
                handoff["records"], handoff["groups"], handoff["context"]),
        }
        receipt.update(changes)
        self.write("working/checkpoints/approval-receipt.json", receipt)
        return receipt

    def ready(self):
        brief, doc = self.build()
        approval = self.approve()
        return brief, doc, approval


def make_run(test, **data_changes):
    """A fresh scratch run with F12's stored Creative records and the later receipts."""
    folder = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, folder, ignore_errors=True)
    host = stand_ins.OpenClawHostStandIn(folder, skills={})
    clock = stand_ins.Clock()
    store = stand_ins.StoreStandIn(host=host, now=clock)
    data = run_data(**data_changes)
    for rel, value in data["files"].items():
        raw = value if isinstance(value, bytes) else _json_bytes(value) if isinstance(value, (dict, list)) \
            else str(value).encode("utf-8")
        host.keep_file(CLIENT, RUN, rel, raw)
    rd = Path(host.run_folder(CLIENT, RUN))
    command = contract_tests.command("ads.write", client_id=CLIENT, run_id=RUN, location_id=LOCATION)
    command["inputs"] = {"ad_set_id": AD_SET}
    module = creative_records.Skill48Creative(host, store, clock)
    result = module.handle(command)
    if result.get("state") != "done":
        raise AssertionError(f"F12 fixture did not store Creative records: {result.get('message')}")
    creatives = {record["creative_id"]: record for record in store.find(CLIENT, "creative", run_id=RUN)}
    return Run(rd, host, store, creatives, data)


def make_ready(test, **data_changes):
    run = make_run(test, **data_changes)
    run.ready()
    return run

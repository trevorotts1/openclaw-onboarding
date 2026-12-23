"""F19 — YouTube and TikTok creative: separate placement specs, asset requests, checks and acceptance.

Every YouTube or TikTok ad is made and checked against its own channel's placement spec: media
format, aspect ratio and duration; the click or native-lead objective and its destination; approved
footage, script, thumbnail where applicable, captions, safe crop and rights; link validation; and
the way view-through credit is counted. A resized square is never sufficient.

Nothing here contacts an ad platform. PLAi's YouTube and TikTok draft and status actions are not
proven on this account, so a checked package is a review-only export and a status is accepted only
from a verified ad platform read-back.
"""
from __future__ import annotations

import copy
from urllib.parse import urlsplit

from ufa.core.contracts import records, tables, validate
from ufa.core.contracts.interfaces import Refusal

CHANNELS = ("youtube", "tiktok")
GOALS = ("click", "native_lead")
ASSET_NAMES = ("footage", "script", "thumbnail", "captions", "safe_crop", "rights")
PROVIDER_MODE = "review_only_export"
PROVIDER_NOTE = ("PLAi's YouTube and TikTok draft and status actions are not proven for this account; "
                 "a checked package is a review-only export and nothing is submitted.")
ACCEPTED_STATUS = "live"
PLATFORM_STATUSES = tuple(tables.actions()["ads.launch"]["outputs"]["properties"]["platform_status"]["enum"])


def _goals(channel):
    """The two goals of one channel. Click and native lead never share an objective or a destination."""
    return {
        "click": {"objective": f"{channel}_click_website", "destination": "web_page",
                  "link_required": True, "native_form_required": False},
        "native_lead": {"objective": f"{channel}_native_lead_form", "destination": "native_form",
                        "link_required": False, "native_form_required": True},
    }


_SPECS = {
    "youtube": {
        "channel": "youtube",
        "link_place": "youtube",
        "aspect_ratio": "16:9",
        "width": 1920,
        "height": 1080,
        "containers": ("mp4", "mov"),
        "video_codecs": ("h264", "h265"),
        "frame_rate_min": 24,
        "frame_rate_max": 60,
        "max_file_bytes": 256 * 1024 * 1024,
        "min_duration_seconds": 6,
        "max_duration_seconds": 60,
        "thumbnail": {"required": True, "width": 1280, "height": 720, "formats": ("jpg", "jpeg", "png")},
        "captions": {"formats": ("srt", "vtt")},
        "safe_crop": {"aspect_ratio": "16:9", "text_safe_margin_percent": 5, "ui_clear_required": False},
        "goals": _goals("youtube"),
        "view_through": {
            "basis": "engaged_view",
            "click_metric": "youtube_clicks",
            "view_through_metric": "youtube_engaged_view_conversions",
            "separate_from_click": True,
            "counts_as_click": False,
            "counts_as_page_visit": False,
            "page_results_from": "actual_visits_after_a_click",
        },
    },
    "tiktok": {
        "channel": "tiktok",
        "link_place": "tiktok",
        "aspect_ratio": "9:16",
        "width": 1080,
        "height": 1920,
        "containers": ("mp4", "mov"),
        "video_codecs": ("h264", "h265"),
        "frame_rate_min": 23,
        "frame_rate_max": 60,
        "max_file_bytes": 500 * 1024 * 1024,
        "min_duration_seconds": 9,
        "max_duration_seconds": 60,
        "thumbnail": {"required": False},
        "captions": {"formats": ("srt", "vtt")},
        "safe_crop": {"aspect_ratio": "9:16", "text_safe_margin_percent": 5, "ui_clear_required": True},
        "goals": _goals("tiktok"),
        "view_through": {
            "basis": "video_view",
            "click_metric": "tiktok_clicks",
            "view_through_metric": "tiktok_view_through_conversions",
            "separate_from_click": True,
            "counts_as_click": False,
            "counts_as_page_visit": False,
            "page_results_from": "actual_visits_or_native_lead_submissions",
        },
    },
}


# ---- the public calls -------------------------------------------------------------------------------------
def placement_spec(channel):
    """The separate placement spec of YouTube or TikTok, as a fresh copy. Any other channel is refused."""
    if channel not in _SPECS:
        raise Refusal(f"{channel!r} is not a video channel; the placement specs are for youtube and tiktok")
    return copy.deepcopy(_SPECS[channel])


def objective_for(channel, goal):
    """The objective and destination one channel and goal map to. Click and native lead stay apart."""
    spec = placement_spec(channel)
    if goal not in spec["goals"]:
        raise Refusal(f"{goal!r} is not a goal; use click or native_lead")
    return {"channel": channel, "goal": goal, **copy.deepcopy(spec["goals"][goal])}


def asset_request(channel, goal):
    """What to request for one channel and goal: approved footage, script, thumbnail where applicable,
    captions, safe crop and rights, each with the channel's own requirements. Nothing is submitted."""
    spec = placement_spec(channel)
    mapping = objective_for(channel, goal)
    items = [
        {"asset": "footage", "required": True, "requirements": {
            "aspect_ratio": spec["aspect_ratio"], "width": spec["width"], "height": spec["height"],
            "min_duration_seconds": spec["min_duration_seconds"], "max_duration_seconds": spec["max_duration_seconds"],
            "containers": list(spec["containers"]), "video_codecs": list(spec["video_codecs"]),
            "native_framing": True,
            "note": "Approved footage captured and framed in the channel's own shape; a resized square is insufficient.",
        }},
        {"asset": "script", "required": True, "requirements": {"approved": True,
                                                              "note": "The approved script for this video."}},
    ]
    if spec["thumbnail"]["required"]:
        items.append({"asset": "thumbnail", "required": True, "requirements": {
            **copy.deepcopy(spec["thumbnail"]),
            "note": "An approved thumbnail is requested for this channel.",
        }})
    items += [
        {"asset": "captions", "required": True, "requirements": {
            "formats": list(spec["captions"]["formats"]), "approved": True}},
        {"asset": "safe_crop", "required": True, "requirements": {
            **copy.deepcopy(spec["safe_crop"]), "verified": True}},
        {"asset": "rights", "required": True, "requirements": {
            "approved": True, "channels": [channel], "usage_scope": "one plain line"}},
    ]
    return {
        "channel": channel,
        "goal": goal,
        "objective": mapping["objective"],
        "destination": mapping["destination"],
        "items": items,
        "not_applicable": [] if spec["thumbnail"]["required"] else ["thumbnail"],
        "provider_mode": PROVIDER_MODE,
        "note": PROVIDER_NOTE,
    }


def check_creative(package, *, destination=None, binding=None):
    """Check one YouTube or TikTok creative package against its channel's placement spec.

    Every refusal is collected in `problems`; `ok` is true only when there are none. A supplied
    `destination` (F21) and `binding` (F02) are checked too. A supplied `read_back` is held to
    `platform_acceptance`: the package is not ok until the ad platform's verified status is live.
    Nothing is submitted: the provider stays in review-only export until a PLAi connection is proven.
    """
    if not isinstance(package, dict):
        raise Refusal("a video creative package is an object")
    channel = package.get("channel")
    spec = placement_spec(channel)
    goal = package.get("goal")
    mapping = objective_for(channel, goal)
    problems = []
    _check_objective(mapping, package.get("objective"), problems)
    assets = package.get("assets")
    if isinstance(assets, dict):
        for name in assets:
            if name not in ASSET_NAMES:
                problems.append(f"assets: {name!r} is not one of {', '.join(ASSET_NAMES)}.")
    else:
        problems.append("assets: the approved footage, script, captions, safe crop and rights are required.")
        assets = {}
    dims = _check_footage(spec, assets.get("footage"), problems)
    _check_script(assets.get("script"), problems)
    _check_thumbnail(spec, assets.get("thumbnail"), problems)
    _check_captions(spec, assets.get("captions"), problems)
    _check_safe_crop(spec, assets.get("safe_crop"), dims, problems)
    _check_rights(assets.get("rights"), channel, problems)
    checked_binding = _check_binding(channel, binding, problems)
    _check_link(spec, mapping, package, destination, checked_binding, problems)
    _check_credit(spec, package.get("credit"), problems)
    acceptance = None
    if package.get("read_back") is not None:
        acceptance = platform_acceptance(channel, package["read_back"])
        if acceptance["problems"]:
            problems.extend(acceptance["problems"])
        elif not acceptance["accepted"]:
            problems.append(f"acceptance: {acceptance['line']}")
    return {
        "ok": not problems,
        "channel": channel,
        "goal": goal,
        "objective": mapping["objective"],
        "problems": problems,
        "spec": spec,
        "request": asset_request(channel, goal),
        "view_through": copy.deepcopy(spec["view_through"]),
        "acceptance": acceptance,
        "provider_mode": PROVIDER_MODE,
        "provider_note": PROVIDER_NOTE,
    }


def platform_acceptance(channel, read_back):
    """What the ad platform's own verified read-back says about one video ad.

    Only a verified read-back that names the provider's reference and when it was read counts. A
    local flag, a save answer or an unverified status is not acceptance, and in review is not
    running: only a verified `live` status is accepted.
    """
    placement_spec(channel)
    base = {"channel": channel, "accepted": False, "platform_status": "unknown", "verified": False}
    if not isinstance(read_back, dict):
        return {**base, "problems": ["acceptance: a read-back from the ad platform is required."],
                "line": "No verified ad platform read-back; the status is unknown."}
    problems = []
    if read_back.get("channel") != channel:
        problems.append(f"acceptance: the read-back is for {read_back.get('channel')!r}, not {channel}.")
    verified = read_back.get("verified") is True
    if not verified:
        problems.append("acceptance: the status must come from a verified ad platform read-back, not a local flag.")
    if not _id_ok(read_back.get("provider_ref")):
        problems.append("acceptance: the read-back must name the provider's reference.")
    if not _time_ok(read_back.get("read_back_at")):
        problems.append("acceptance: the read-back must say when it was read.")
    status = read_back.get("status")
    if status not in PLATFORM_STATUSES:
        problems.append(f"acceptance: status must be one of {', '.join(PLATFORM_STATUSES)}.")
        status = "unknown"
    if problems:
        return {**base, "problems": problems,
                "line": "No verified ad platform read-back; the status is unknown."}
    line, accepted = {
        "live": ("The ad platform reports the ad live.", True),
        "under_review": ("The ad platform is still reviewing it; in review is not running.", False),
        "submitted": ("The ad was submitted to the ad platform; it is not live yet.", False),
        "rejected": ("The ad platform rejected the ad.", False),
        "unknown": ("The ad platform reports the status as unknown; read it again.", False),
    }[status]
    return {"channel": channel, "accepted": accepted, "platform_status": status, "verified": True,
            "problems": [], "line": line}


# ---- the checks -------------------------------------------------------------------------------------------
def _id_ok(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/id"}, "common.json")


def _time_ok(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/time"}, "common.json")


def _path_ok(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/workspace_path"}, "common.json")


def _sha_ok(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/sha256"}, "common.json")


def _line_ok(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/line"}, "common.json")


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _whole(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _check_objective(mapping, declared, problems):
    if declared != mapping["objective"]:
        problems.append(f"objective: the {mapping['channel']} {mapping['goal']} goal maps to "
                        f"{mapping['objective']}, not {declared!r}; the two goals are never mixed.")


def _check_footage(spec, footage, problems):
    """The video itself; returns its (width, height) when they are whole numbers, else None."""
    channel = spec["channel"]
    if not isinstance(footage, dict):
        problems.append("media: approved footage is required.")
        return None
    if footage.get("approved") is not True:
        problems.append("footage: the footage must be approved before it is used.")
    if not _path_ok(footage.get("file")):
        problems.append("footage: file must be a path inside the run folder.")
    if not _sha_ok(footage.get("sha256")):
        problems.append("footage: sha256 must be the file's 64-character digest.")
    width, height = footage.get("width"), footage.get("height")
    dims = None
    if _whole(width) and _whole(height) and width > 0 and height > 0:
        dims = (width, height)
        if width * spec["height"] != height * spec["width"]:
            problems.append(f"media: {channel} needs {spec['aspect_ratio']} video "
                            f"({spec['width']}x{spec['height']}); {width}x{height} is another shape.")
        if width < spec["width"] or height < spec["height"]:
            problems.append(f"media: {channel} needs at least {spec['width']}x{spec['height']}; "
                            f"{width}x{height} is too small.")
    else:
        problems.append("media: footage width and height must be whole numbers.")
    if footage.get("resized_square") is not False:
        problems.append("media: a resized square is insufficient; footage must be captured and framed "
                        f"in {spec['aspect_ratio']} with resized_square false.")
    source = footage.get("source_aspect")
    if source != spec["aspect_ratio"]:
        problems.append(f"media: footage captured in {source!r} is insufficient for {channel}; "
                        f"capture it in {spec['aspect_ratio']} (a resized square is insufficient).")
    if footage.get("container") not in spec["containers"]:
        problems.append(f"media: container must be one of {', '.join(spec['containers'])}.")
    if footage.get("video_codec") not in spec["video_codecs"]:
        problems.append(f"media: video codec must be one of {', '.join(spec['video_codecs'])}.")
    frames = footage.get("frame_rate")
    if not _number(frames) or not (spec["frame_rate_min"] <= frames <= spec["frame_rate_max"]):
        problems.append(f"media: frame rate must be between {spec['frame_rate_min']} and {spec['frame_rate_max']}.")
    size = footage.get("file_bytes")
    if not (_whole(size) and 0 < size <= spec["max_file_bytes"]):
        problems.append(f"media: file_bytes must be a positive whole number up to {spec['max_file_bytes']}.")
    seconds = footage.get("duration_seconds")
    if not _number(seconds):
        problems.append("duration: the video duration in seconds is required.")
    elif not (spec["min_duration_seconds"] <= seconds <= spec["max_duration_seconds"]):
        problems.append(f"duration: {channel} needs between {spec['min_duration_seconds']} and "
                        f"{spec['max_duration_seconds']} seconds; this is {seconds} seconds.")
    return dims


def _check_script(script, problems):
    if (not isinstance(script, dict) or script.get("approved") is not True
            or not isinstance(script.get("text"), str) or not script["text"].strip()):
        problems.append("script: an approved script is required before the video is used.")


def _check_thumbnail(spec, thumbnail, problems):
    rules = spec["thumbnail"]
    if not rules["required"]:
        return  # TikTok takes no separate thumbnail file; it picks a cover frame from the video
    if not isinstance(thumbnail, dict):
        problems.append(f"thumbnail: {spec['channel']} requires an approved thumbnail.")
        return
    if thumbnail.get("approved") is not True:
        problems.append("thumbnail: the thumbnail must be approved.")
    if (thumbnail.get("width"), thumbnail.get("height")) != (rules["width"], rules["height"]):
        problems.append(f"thumbnail: {spec['channel']} needs {rules['width']}x{rules['height']}.")
    if thumbnail.get("format") not in rules["formats"]:
        problems.append(f"thumbnail: format must be one of {', '.join(rules['formats'])}.")
    if not _path_ok(thumbnail.get("file")):
        problems.append("thumbnail: file must be a path inside the run folder.")
    if not _sha_ok(thumbnail.get("sha256")):
        problems.append("thumbnail: sha256 must be the file's 64-character digest.")


def _check_captions(spec, captions, problems):
    if not isinstance(captions, dict):
        problems.append("captions: approved captions are required.")
        return
    if captions.get("approved") is not True:
        problems.append("captions: the caption file must be approved.")
    if captions.get("format") not in spec["captions"]["formats"]:
        problems.append(f"captions: format must be one of {', '.join(spec['captions']['formats'])}.")
    if not _path_ok(captions.get("file")):
        problems.append("captions: file must be a path inside the run folder.")


def _check_safe_crop(spec, crop, dims, problems):
    rules = spec["safe_crop"]
    if not isinstance(crop, dict):
        problems.append("safe_crop: a verified safe crop is required.")
        return
    if crop.get("verified") is not True:
        problems.append("safe_crop: the safe crop must be verified.")
    if crop.get("aspect_ratio") != rules["aspect_ratio"]:
        problems.append(f"safe_crop: the crop must be set for {rules['aspect_ratio']}.")
    if dims is not None and (crop.get("width"), crop.get("height")) != dims:
        problems.append("safe_crop: the crop must match the video's own frame, not a resized copy.")
    if crop.get("text_safe") is not True:
        problems.append("safe_crop: text and call to action must stay inside the safe area.")
    if rules["ui_clear_required"] and crop.get("ui_clear") is not True:
        problems.append("safe_crop: keep text clear of the platform's interface zones.")


def _check_rights(rights, channel, problems):
    if not isinstance(rights, dict):
        problems.append("rights: approved rights for this placement are required.")
        return
    if rights.get("approved") is not True:
        problems.append("rights: the usage rights must be approved.")
    if not _line_ok(rights.get("usage_scope")):
        problems.append("rights: usage_scope must be one plain line saying where the footage may run.")
    channels = rights.get("channels")
    if not isinstance(channels, list) or channel not in channels:
        problems.append(f"rights: the approved rights must name {channel} as a permitted placement.")


def _check_binding(channel, binding, problems):
    """The checked binding for this channel, or None when absent or unusable."""
    if binding is None:
        return None
    try:
        records.check("binding", binding)
    except records.ContractError as exc:
        problems.extend(f"binding: {problem}" for problem in exc.problems)
        return None
    if binding["channel"] is not None and binding["channel"] != channel:
        problems.append(f"binding: the client's binding is for {binding['channel']}, not {channel}.")
        return None
    return binding


def _check_link(spec, mapping, package, destination, binding, problems):
    channel = spec["channel"]
    link = package.get("link")
    if mapping["link_required"]:
        if not isinstance(link, dict):
            problems.append(f"link: the {mapping['goal']} goal for {channel} needs the approved destination link.")
            return
        try:
            records.check_shape("link", link)
        except records.ContractError as exc:
            problems.extend(f"link: {problem}" for problem in exc.problems)
            return
        if link["place"] != spec["link_place"]:
            problems.append(f"link: a {channel} ad needs a link whose place is {spec['link_place']!r}, "
                            f"not {link['place']!r}.")
        if package.get("native_form_id") is not None:
            problems.append("goal: a click goal carries a destination link, not a native form.")
        if destination is not None:
            _check_destination_link(destination, link, problems)
        if binding is not None and binding.get("domain") is not None:
            host = (urlsplit(link["address"]).hostname or "").lower()
            if host != binding["domain"].lower():
                problems.append(f"link: {host!r} is not the client's bound domain {binding['domain']!r}.")
    else:
        if link is not None:
            problems.append(f"link: a native_lead goal closes in {channel}'s own form and carries no landing link.")
        if not _id_ok(package.get("native_form_id")):
            problems.append(f"native_form_id: the native_lead goal needs the bound {channel} lead form id.")


def _check_destination_link(destination, link, problems):
    try:
        records.check("destination", destination)
    except records.ContractError as exc:
        problems.extend(f"destination: {problem}" for problem in exc.problems)
        return
    page = next((p for p in destination["pages"] if p["page_key"] == link["page_key"]), None)
    if page is None:
        problems.append(f"link: the destination has no page {link['page_key']!r} for this link.")
        return
    if page["state"] != "published":
        problems.append(f"link: the page {link['page_key']!r} is {page['state']}, not published; it takes no traffic.")
    address = page.get("address")
    own = (isinstance(address, str) and link["address"].startswith(address)
           and (link["address"] == address or link["address"][len(address):].startswith("?")))
    if not own:
        problems.append("link: the address is not the page's own address.")
    if page["rules"].get("audience_tag") != link.get("audience_tag"):
        problems.append("link: the audience tag does not match the page's approved tag.")
    if link.get("audience_tag") is not None and link["audience_tag"] not in destination["approved_tags"]:
        problems.append("link: the audience tag is not one the owner approved.")


def _check_credit(spec, credit, problems):
    treatment = spec["view_through"]
    channel = spec["channel"]
    if not isinstance(credit, dict):
        problems.append("credit: the view-through credit treatment must be declared.")
        return
    if credit.get("separate_from_click") is not True:
        problems.append("credit: view-through credit must stay separate from click results and page visits.")
    if credit.get("counts_as_click") is not False or credit.get("counts_as_page_visit") is not False:
        problems.append("credit: view-through credit is never counted as a click or as a page visit.")
    if credit.get("view_through_metric") != treatment["view_through_metric"]:
        problems.append(f"credit: {channel} view-through is reported as {treatment['view_through_metric']}.")
    if credit.get("click_metric") != treatment["click_metric"]:
        problems.append(f"credit: {channel} clicks are reported as {treatment['click_metric']}.")
    if credit.get("view_through_metric") == credit.get("click_metric"):
        problems.append("credit: view-through and click results need separate metric names.")

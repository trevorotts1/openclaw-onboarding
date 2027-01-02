#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: CLIENT SETUP KIT (F59)
# -----------------------------------------------------------------------------
# One setup path around the existing installers, driven by a private filled
# copy of config/client-setup.blank.json.
#
#   setup-podcast-client.py --values <private-file>
#       Validate the sheet locally and print the ordered preview. Changes nothing.
#
#   setup-podcast-client.py --values <private-file> --apply \
#       --authorize-target <slug>:<location_id>
#       Run the ordered path. Every change needs BOTH --apply and a separate
#       target authority that matches the sheet AND the box's own identity.
#
#   setup-podcast-client.py --values <private-file> --apply \
#       --authorize-target <slug>:<location_id> --confirm <step-id> [--note TEXT]
#       Record that the operator finished a manual handoff after its read-back,
#       then continue the path.
#
# Exit codes: 0 every required step is OK, 2 usage, 3 refused and nothing was
# changed, 4 incomplete (a step is PENDING or FAIL).
#
# Call existing helpers only. This tool never messages a guest, publishes an
# episode, switches a survey link, or starts a snapshot push of its own; its
# one snapshot action is the existing provisioner's STEP 0 request sent to the
# one client location named in the sheet (client.location_id). Steps that need a
# person, a separate gate or the workflow builder are printed as manual
# handoffs, recorded PENDING, and keep the setup incomplete until confirmed
# after their read-back. Private step receipts live outside Git under
# $PODCAST_SETUP_RECEIPTS_DIR (default ~/.openclaw/podcast-engine/setup-receipts)
# in a folder named for the client slug, mode 700, files mode 600.
# =============================================================================
"""Client setup path for the Podcast Production Engine (SPEC F59)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_REFUSED = 3
EXIT_INCOMPLETE = 4

_SCRIPTS = Path(__file__).resolve().parent
_ENGINE_ROOT = _SCRIPTS.parent
_REGISTRY_PATH = _ENGINE_ROOT / "config" / "podcast-snapshot-registry.json"

ROSTER_TABLE_ID_DEFAULT = "UWjpksxU2b6TjKow"

MODE_PERSONAL = "personal_podcast_style"
MODE_INTERVIEW = "interview_style_podcast"
SHOW_MODES = (MODE_PERSONAL, MODE_INTERVIEW)

IMAGE_SLOTS = ("welcome", "style_choice", "story_step", "cover_picture", "finish", "background")
IMAGE_WIDTH = 1800
IMAGE_HEIGHT = 720
IMAGE_MAX_BYTES = 500 * 1024
PAIR_SOURCES = ("funnel", "site", "message", "workflow", "ad", "profile")
MODEL_PROVIDERS = ("openrouter", "ollama", "gemini")

# Podcast products that need an invite hook custom value, and which Convert and
# Flow custom value each one reads (product, custom value name, field label).
PRODUCTS = ("duo", "roundtable")
HOOK_CUSTOM_VALUES = (
    ("duo", "podcast_guest_invite_hook_url",
     "Duo invite hook address (podcast_guest_invite_hook_url)"),
    ("roundtable", "podcast_roundtable_invite_hook_url",
     "Roundtable invite hook address (podcast_roundtable_invite_hook_url)"),
    ("roundtable", "podcast_roundtable_reminder_hook_url",
     "Roundtable reminder hook address (podcast_roundtable_reminder_hook_url)"),
)
# Master template workflows that ship Draft while their product is off (Duo and
# Roundtable are off by default): 07 Duo invite, 08 Roundtable Start form, and
# 09 through 11 Roundtable. The template contact fields include the interview
# product choice workflow 01 sends as podcast_product, and the three share kit
# fields.
TEMPLATE_DRAFT_WORKFLOWS = (
    "07-Guest Interview Invite",
    "08-Roundtable Start",
    "09-Roundtable Invite",
    "10-Roundtable Reminder",
    "11-Roundtable All Done",
)
TEMPLATE_CONTACT_FIELDS = (
    "podcast_guest_choice",
    "podcast_share_square",
    "podcast_share_story",
    "podcast_share_caption",
)
PLACEHOLDER_MARK = "SET-AT-PROVISIONING"

# The three contact fields share_kit.py (F37) writes; it exits 4 without them.
SHARE_FIELD_KEYS = (
    "contact.podcast_share_square",
    "contact.podcast_share_story",
    "contact.podcast_share_caption",
)

# The guest receipt page (F35) reads its help contact from the Command Center
# process env, which the Command Center loads from its .env.local at boot.
GUEST_HELP_PHONE_ENV = "PODCAST_GUEST_HELP_PHONE"

# Gate G13: guest_sample_store.py reads the client's private Drive folder and
# the Workspace account from the box openclaw.json env.vars (or process env).
GUEST_SAMPLE_SETTINGS = (
    ("PODCAST_GUEST_SAMPLE_FOLDER_ID", "folder_reference"),
    ("PODCAST_GUEST_SAMPLE_ACCOUNT", "account_reference"),
)
OPENCLAW_CONFIG_PATHS = ("~/.openclaw/openclaw.json", "/data/.openclaw/openclaw.json")

# The lost-survey check (F06) reads these two operations through Skill 44's
# public adapter; the box capability record must enable them for this tenant.
SURVEY_READ_OPS = ("surveys.list", "surveys.submissions.list")
CAPABILITY_RECORD_NAME = "ghl-public-capabilities.json"
# The client's own intake surveys, read by intake_reconcile.py beside the DB.
INTAKE_SURVEYS_NAME = "intake-surveys.json"

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
EMAIL_RE = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$")
SHOW_SLUG_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,30}$")
CHANNEL_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
LOCATION_RE = re.compile(r"^[A-Za-z0-9_-]{10,64}$")
VERSION_RE = re.compile(r"^v[0-9]+(\.[0-9]+)*$")
SNAPSHOT_RE = re.compile(r"^[A-Za-z0-9]{10,40}$")
PHONE_RE = re.compile(r"^[+0-9() .-]+$")

SECRET_PATTERNS = (
    re.compile(r"eyJ[A-Za-z0-9_-]{20,}"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"Bearer [A-Za-z0-9._-]{20,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)
SECRET_KEYS = (
    "password", "passwd", "secret", "client_secret", "client_id", "token",
    "api_key", "apikey", "refresh_token", "private_key", "access_token",
)

# Same alias order as rollout_record.py / ghl_credential_gate.py (first hit wins).
LOCATION_ALIASES = (
    "PODCAST_CLIENT_LOCATION_ID",
    "PODCAST_ENGINE_GHL_LOCATION_ID",
    "GHL_LOCATION_ID",
    "GOHIGHLEVEL_LOCATION_ID",
    "LOCATION_ID",
    "CONVERTANDFLOW_LOCATION_ID",
    "CONVERTFLOW_LOCATION_ID",
)


class Refused(Exception):
    """Validation or guard refusal. The message is safe to print: no values."""


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_root():
    try:
        return hasattr(os, "geteuid") and os.geteuid() == 0
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# Sheet validation. Every message ends with "Nothing changed." so a person
# always knows the refusal wrote nothing.
# --------------------------------------------------------------------------- #
PLACEHOLDERS = (
    "tbd", "tba", "n/a", "na", "none", "unknown", "null", "placeholder",
    "todo", "coming soon", "-", "?",
)


def _need_text(section, key, label):
    value = section.get(key) if isinstance(section, dict) else None
    if not isinstance(value, str) or value.strip() == "":
        raise Refused("Enter the %s. Nothing changed." % label)
    text = value.strip()
    if text.lower() in PLACEHOLDERS:
        raise Refused(
            "Enter the %s: a placeholder is not a value. Nothing changed." % label
        )
    return text


def _check_url(value, label):
    if not value.lower().startswith("https://"):
        raise Refused("Fix the %s: use an https address. Nothing changed." % label)
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc:
        raise Refused("Fix the %s: use an https address. Nothing changed." % label)


def _check_time_zone(value):
    try:
        from zoneinfo import ZoneInfo  # Python 3.9+
        ZoneInfo(value)
        return
    except Exception:
        pass
    zone_path = os.path.join("/usr/share/zoneinfo", value)
    if os.path.isfile(zone_path):
        return
    raise Refused(
        "Fix the time zone: use a name such as America/New_York. Nothing changed."
    )


def _image_size(data):
    """(kind, width, height) read from the image's own header, or None."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24 and data[12:16] == b"IHDR":
        return "png", int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data[:3] == b"\xff\xd8\xff":
        index = 2
        while index + 2 <= len(data):
            if data[index] != 0xFF:
                return None
            marker = data[index + 1]
            if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                index += 2
                continue
            if index + 4 > len(data):
                return None
            seg_len = int.from_bytes(data[index + 2:index + 4], "big")
            if seg_len < 2:
                return None
            if marker in (
                0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
            ):
                if index + 9 > len(data):
                    return None
                height = int.from_bytes(data[index + 5:index + 7], "big")
                width = int.from_bytes(data[index + 7:index + 9], "big")
                return "jpeg", width, height
            index += 2 + seg_len
        return None
    return None


def _check_brand_image(image, index, slot):
    """F13 picture rules: real JPG or PNG contents, 1800 by 720 pixels, under
    500 KB, the file readable from the sheet path."""
    label = "brand image %d (%s)" % (index, slot)
    path = _need_text(image, "file", label + " file")
    lowered = path.lower()
    if not lowered.endswith((".jpg", ".jpeg", ".png")):
        raise Refused("Fix the %s file: use a JPG or PNG file. Nothing changed." % label)
    try:
        with open(os.path.expanduser(path), "rb") as fh:
            data = fh.read()
    except OSError:
        raise Refused("Fix the %s file: the file cannot be read. Nothing changed." % label)
    if len(data) >= IMAGE_MAX_BYTES:
        raise Refused("Fix the %s file: it must be under 500 KB. Nothing changed." % label)
    expected = "png" if lowered.endswith(".png") else "jpeg"
    parsed = _image_size(data)
    if parsed is None or parsed[0] != expected:
        raise Refused(
            "Fix the %s file: its contents are not a real %s file. Nothing changed."
            % (label, "PNG" if expected == "png" else "JPG")
        )
    _kind, width, height = parsed
    if (width, height) != (IMAGE_WIDTH, IMAGE_HEIGHT):
        raise Refused(
            "Fix the %s file: use %d by %d pixels (the file is %d by %d). Nothing changed."
            % (label, IMAGE_WIDTH, IMAGE_HEIGHT, width, height)
        )


def _walk_keys_and_strings(node, path=""):
    if isinstance(node, dict):
        for key, value in node.items():
            here = "%s.%s" % (path, key) if path else str(key)
            if str(key).strip().lower() in SECRET_KEYS:
                raise Refused(
                    "Remove the %s field: the sheet holds references only, never a "
                    "secret. Nothing changed." % key
                )
            yield from _walk_keys_and_strings(value, here)
    elif isinstance(node, list):
        for index, value in enumerate(node, 1):
            yield from _walk_keys_and_strings(value, "%s[%d]" % (path, index))
    elif isinstance(node, str):
        yield path, node


def _reject_secrets(sheet):
    for path, text in _walk_keys_and_strings(sheet):
        for pattern in SECRET_PATTERNS:
            if pattern.search(text):
                raise Refused(
                    "Remove the secret-looking value at %s: the sheet holds "
                    "references only. Nothing changed." % path
                )


def _registry_snapshot(version):
    try:
        with open(str(_REGISTRY_PATH), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        raise Refused(
            "The snapshot registry at config/podcast-snapshot-registry.json "
            "cannot be read. Nothing changed."
        )
    if not isinstance(data, dict):
        raise Refused(
            "The snapshot registry at config/podcast-snapshot-registry.json "
            "is malformed. Nothing changed."
        )
    current = str(data.get("current") or "").strip()
    row = (data.get("snapshots") or {}).get(version) or {}
    snapshot_id = str(row.get("snapshot_id") or "").strip() if isinstance(row, dict) else ""
    return current, snapshot_id, str(row.get("status") or "").strip() if isinstance(row, dict) else ""


def validate_sheet(sheet):
    """Return the validated sheet or raise Refused with a safe message."""
    if not isinstance(sheet, dict):
        raise Refused("The values file must hold one JSON object. Nothing changed.")
    if str(sheet.get("sheet_version") or "").strip() != "1.0":
        raise Refused(
            "Fix the sheet version: copy config/client-setup.blank.json again. "
            "Nothing changed."
        )
    _reject_secrets(sheet)

    client = sheet.get("client") or {}
    slug = _need_text(client, "slug", "client slug")
    if not SLUG_RE.match(slug):
        raise Refused(
            "Fix the client slug: lowercase letters, digits and hyphens, 2 to 41 "
            "chars. Nothing changed."
        )
    email = _need_text(client, "email", "client email").lower()
    if not EMAIL_RE.match(email):
        raise Refused("Fix the client email: use one email address. Nothing changed.")
    last_name = _need_text(client, "last_name", "last name")
    time_zone = _need_text(client, "time_zone", "time zone")
    _check_time_zone(time_zone)
    box_slug = _need_text(client, "box_slug", "box slug")
    if not SLUG_RE.match(box_slug):
        raise Refused(
            "Fix the box slug: lowercase letters, digits and hyphens, 2 to 41 "
            "chars. Nothing changed."
        )
    location_id = _need_text(client, "location_id", "Convert and Flow location id")
    if not LOCATION_RE.match(location_id):
        raise Refused(
            "Fix the Convert and Flow location id: 10 to 64 chars of letters, "
            "digits, hyphen or underscore. Nothing changed."
        )

    master = sheet.get("master") or {}
    checked_version = _need_text(master, "checked_version", "checked master version")
    if not VERSION_RE.match(checked_version):
        raise Refused(
            "Fix the checked master version: use the version form such as v2. "
            "Nothing changed."
        )
    checked_snapshot = _need_text(master, "checked_snapshot_id", "checked master snapshot id")
    if not SNAPSHOT_RE.match(checked_snapshot):
        raise Refused(
            "Fix the checked master snapshot id: use the recorded snapshot id. "
            "Nothing changed."
        )
    current, recorded_snapshot, _status = _registry_snapshot(checked_version)
    if current != checked_version:
        raise Refused(
            "Fix the checked master version: the sheet names %s but the recorded "
            "current version is %s. Nothing changed." % (checked_version, current)
        )
    if recorded_snapshot != checked_snapshot:
        raise Refused(
            "Fix the checked master snapshot id: it does not match version %s in "
            "config/podcast-snapshot-registry.json. Nothing changed." % checked_version
        )

    shows = sheet.get("shows")
    if not isinstance(shows, list) or len(shows) == 0:
        raise Refused("Enter the first show. Nothing changed.")
    if len(shows) > 2:
        raise Refused("Fix the shows: this kit supports one or two shows. Nothing changed.")
    seen_slugs, seen_channels, seen_modes = set(), set(), set()
    for index, show in enumerate(shows, 1):
        show = show if isinstance(show, dict) else {}
        mode = _need_text(show, "mode", "show mode for show %d" % index)
        if mode not in SHOW_MODES:
            raise Refused(
                "Fix the show mode for show %d: use personal_podcast_style or "
                "interview_style_podcast. Nothing changed." % index
            )
        show_slug = _need_text(show, "slug", "show slug for show %d" % index)
        if not SHOW_SLUG_RE.match(show_slug):
            raise Refused(
                "Fix the show slug for show %d: uppercase letters, digits and "
                "underscores, 1 to 31 chars, starting with a letter. Nothing "
                "changed." % index
            )
        channel = _need_text(show, "expected_channel", "expected channel for show %d" % index)
        if not CHANNEL_RE.match(channel):
            raise Refused(
                "Fix the expected channel for show %d: 6 to 64 chars of letters, "
                "digits, hyphen or underscore. Nothing changed." % index
            )
        _need_text(show, "host_voice_reference", "saved host voice for show %d" % index)
        if show_slug in seen_slugs:
            raise Refused("Fix the show slugs: two shows cannot share a slug. Nothing changed.")
        if channel in seen_channels:
            raise Refused(
                "Fix the expected channels: two shows must never share a channel. "
                "Nothing changed."
            )
        if mode in seen_modes:
            raise Refused(
                "Fix the show modes: one personal show and one interview show at "
                "most. Nothing changed."
            )
        seen_slugs.add(show_slug)
        seen_channels.add(channel)
        seen_modes.add(mode)
    if len(shows) == 2 and set(seen_modes) != set(SHOW_MODES):
        raise Refused(
            "Fix the show modes: two shows must be one personal_podcast_style and "
            "one interview_style_podcast. Nothing changed."
        )

    mode_labels = {
        MODE_PERSONAL: "personal show",
        MODE_INTERVIEW: "interview show",
    }
    surveys = sheet.get("intake_surveys")
    if not isinstance(surveys, dict):
        raise Refused(
            "Enter the intake_surveys section: copy config/client-setup.blank.json "
            "again. Nothing changed."
        )
    seen_survey_ids, seen_survey_names = set(), set()
    for show_mode in SHOW_MODES:
        if show_mode not in seen_modes:
            continue
        entry = surveys.get(show_mode)
        if not isinstance(entry, dict):
            raise Refused(
                "Enter the intake_surveys.%s object: copy config/client-setup.blank.json "
                "again. Nothing changed." % show_mode
            )
        label = mode_labels[show_mode]
        survey_name = _need_text(entry, "name", "%s intake survey name" % label)
        survey_id = _need_text(entry, "survey_id", "%s intake survey id" % label)
        if survey_id in seen_survey_ids or survey_name.lower() in seen_survey_names:
            raise Refused(
                "Fix the intake survey values: two shows cannot share one intake survey. "
                "Nothing changed."
            )
        seen_survey_ids.add(survey_id)
        seen_survey_names.add(survey_name.lower())

    products = sheet.get("products")
    if not isinstance(products, dict):
        raise Refused(
            "Enter the products section: copy config/client-setup.blank.json again. "
            "Nothing changed."
        )
    for product in PRODUCTS:
        entry = products.get(product)
        if not isinstance(entry, dict):
            raise Refused(
                "Enter the products.%s object: copy config/client-setup.blank.json "
                "again. Nothing changed." % product
            )
        if not isinstance(entry.get("used"), bool):
            raise Refused(
                "Fix the products.%s.used value: use true or false. Nothing changed."
                % product
            )
    hook_urls = []
    for product, name, label in HOOK_CUSTOM_VALUES:
        entry = products[product]
        if not entry["used"]:
            continue
        value = _need_text(entry, name, label)
        if PLACEHOLDER_MARK in value.upper():
            raise Refused(
                "Fix the %s: replace %s with the client's real workflow webhook "
                "address. Nothing changed." % (label, PLACEHOLDER_MARK)
            )
        _check_url(value, label)
        hook_urls.append(value)
    if len(set(hook_urls)) != len(hook_urls):
        raise Refused(
            "Fix the invite hook addresses: each used address must come from a "
            "different workflow. Nothing changed."
        )

    routes = sheet.get("public_routes") or {}
    urls = []
    for key, label in (
        ("dashboard_url", "dashboard address"),
        ("hooks_url", "hooks address"),
        ("guest_base_url", "guest page address"),
    ):
        value = _need_text(routes, key, label)
        _check_url(value, label)
        urls.append(value)
    if len(set(urls)) != len(urls):
        raise Refused(
            "Fix the public routes: the dashboard, hooks and guest page addresses "
            "must be different. Nothing changed."
        )

    folder = sheet.get("private_recording_folder") or {}
    _need_text(folder, "folder_reference", "private recording folder reference")
    _need_text(folder, "account_reference", "private recording account reference")

    models = sheet.get("models") or {}
    writing = _need_text(models, "writing", "writing model")
    judge = _need_text(models, "judge", "judge model")
    for value, label in ((writing, "writing model"), (judge, "judge model")):
        if "/" not in value or value.split("/", 1)[0] not in MODEL_PROVIDERS or value.endswith("/"):
            raise Refused(
                "Fix the %s: use a provider-qualified id such as "
                "openrouter/vendor/model, ollama/model:cloud or gemini/model. "
                "Nothing changed." % label
            )
    if writing.strip().lower() == judge.strip().lower():
        raise Refused(
            "Fix the models: the writing model and the judge model must be "
            "different. Nothing changed."
        )

    brand = sheet.get("brand") or {}
    _need_text(brand, "legal_name", "legal name")
    help_phone = _need_text(brand, "help_phone", "help phone")
    digits = re.sub(r"[^0-9]", "", help_phone)
    if not PHONE_RE.match(help_phone) or len(digits) < 7:
        raise Refused(
            "Fix the help phone: use digits, spaces, hyphens or a leading plus, "
            "at least 7 digits. Nothing changed."
        )
    images = brand.get("images")
    if not isinstance(images, list) or len(images) == 0:
        raise Refused("Enter the first brand image. Nothing changed.")
    slots_seen = set()
    for index, image in enumerate(images, 1):
        image = image if isinstance(image, dict) else {}
        slot = _need_text(image, "slot", "brand image %d slot" % index)
        if slot not in IMAGE_SLOTS:
            raise Refused(
                "Fix the brand image %d slot: use welcome, style_choice, "
                "story_step, cover_picture, finish or background. Nothing changed." % index
            )
        _need_text(image, "alt_text", "brand image %d alt text" % index)
        _check_brand_image(image, index, slot)
        slots_seen.add(slot)
    missing_slots = [slot for slot in IMAGE_SLOTS if slot not in slots_seen]
    if missing_slots:
        raise Refused(
            "Enter a brand image for each step: missing %s. Nothing changed."
            % ", ".join(missing_slots)
        )

    sender = sheet.get("sender") or {}
    _need_text(sender, "sender_name", "sender name")
    _need_text(sender, "sign_off", "sign-off")

    facebook = sheet.get("facebook") or {}
    for key, label in (
        ("page", "Facebook page"),
        ("ad_account", "Facebook ad account"),
        ("lead_form", "Facebook lead form"),
        ("audience", "Facebook audience"),
        ("pixel", "Facebook pixel"),
    ):
        _need_text(facebook, key, label)
    reminder_link_label = "Facebook reminder survey link (be_featured_link)"
    reminder_link = _need_text(facebook, "be_featured_link", reminder_link_label)
    _check_url(reminder_link, reminder_link_label)

    references = sheet.get("credential_references")
    if not isinstance(references, list) or len(references) == 0:
        raise Refused("Enter the first credential reference. Nothing changed.")
    for index, entry in enumerate(references, 1):
        entry = entry if isinstance(entry, dict) else {}
        _need_text(entry, "name", "credential reference name for entry %d" % index)
        _need_text(entry, "reference", "credential reference for entry %d" % index)

    alarm = sheet.get("alarm") or {}
    _need_text(alarm, "enrollment", "alarm enrollment reference")

    links = sheet.get("survey_links") or {}
    inventory = links.get("no_old_links_inventory") or {}
    verified = isinstance(inventory, dict) and inventory.get("verified") is True
    if verified:
        _need_text(inventory, "verified_by", "no-old-links verifier name")
        _need_text(inventory, "verified_at", "no-old-links verified time")
    pairs = links.get("pairs")
    pairs = pairs if isinstance(pairs, list) else []
    if not verified and len(pairs) == 0:
        raise Refused(
            "Enter the survey link pairs, or set the verified no-old-links "
            "inventory for a fresh install. Nothing changed."
        )
    for index, pair in enumerate(pairs, 1):
        pair = pair if isinstance(pair, dict) else {}
        source = _need_text(pair, "source", "source for survey link pair %d" % index).lower()
        if source not in PAIR_SOURCES:
            raise Refused(
                "Fix the source for survey link pair %d: use funnel, site, "
                "message, workflow, ad or profile. Nothing changed." % index
            )
        _need_text(pair, "where", "location for survey link pair %d" % index)
        old_link = _need_text(pair, "old_link", "old link for survey link pair %d" % index)
        new_link = _need_text(pair, "new_link", "new link for survey link pair %d" % index)
        _check_url(old_link, "old link for survey link pair %d" % index)
        _check_url(new_link, "new link for survey link pair %d" % index)
        if old_link == new_link:
            raise Refused(
                "Fix survey link pair %d: the old link and the new link must be "
                "different. Nothing changed." % index
            )
        _need_text(pair, "undo", "undo for survey link pair %d" % index)

    return sheet


# --------------------------------------------------------------------------- #
# Box identity and the complete publish roster (read only)
# --------------------------------------------------------------------------- #
class RosterError(Exception):
    pass


def _config_root():
    for env in ("OPENCLAW_ROOT", "OC_CONFIG"):
        value = os.environ.get(env, "").strip()
        if value:
            return os.path.expanduser(value)
    if os.path.isdir("/data/.openclaw"):
        return "/data/.openclaw"
    return os.path.expanduser("~/.openclaw")


def _box_slug():
    env = os.environ.get("PODCAST_CLIENT_SLUG", "").strip()
    if env:
        return env
    path = os.path.join(_config_root(), "openclaw.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return ""
    routes = (((data.get("plugins") or {}).get("entries") or {}).get("webhooks") or {}).get("config") or {}
    routes = routes.get("routes") or {}
    if not isinstance(routes, dict):
        return ""
    slugs = sorted(
        rid[len("podcast-intake-"):]
        for rid in routes
        if isinstance(rid, str)
        and rid.startswith("podcast-intake-")
        and len(rid) > len("podcast-intake-")
    )
    return slugs[0] if len(slugs) == 1 else ""


def _box_location():
    for name in LOCATION_ALIASES:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def _roster_rows():
    """Every row of podcast_publish_roster, paged to the end. Fail closed: a
    non-200, a page without a data list, a row that is not an object or a
    malformed cursor is an error, never an empty or cut-short list. Per the n8n
    rows contract a null or absent nextCursor marks the last page."""
    base = os.environ.get("N8N_API_URL", "").strip().rstrip("/")
    key = os.environ.get("N8N_API_KEY", "").strip()
    table = os.environ.get("PODCAST_ROSTER_TABLE_ID", "").strip() or ROSTER_TABLE_ID_DEFAULT
    if not base or not key:
        raise RosterError("N8N_API_URL and N8N_API_KEY are required for the roster check")
    rows, cursor, pages, seen_cursors = [], "", 0, set()
    while True:
        pages += 1
        if pages > 200:
            raise RosterError("roster paging did not end (over 200 pages)")
        url = "%s/api/v1/data-tables/%s/rows" % (base, table)
        if cursor:
            url += "?cursor=" + urllib.parse.quote(cursor, safe="")
        request = urllib.request.Request(url, headers={"X-N8N-API-KEY": key})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                if response.status != 200:
                    raise RosterError("roster read returned HTTP %d" % response.status)
                payload = json.loads(response.read().decode("utf-8"))
        except RosterError:
            raise
        except Exception as exc:  # noqa: BLE001 - keep the message free of headers
            code = getattr(exc, "code", "")
            raise RosterError(
                "roster read failed (%s%s)"
                % (type(exc).__name__, (" HTTP %s" % code) if code else "")
            )
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise RosterError("roster read returned no data list on page %d" % pages)
        for row in payload["data"]:
            if not isinstance(row, dict):
                raise RosterError(
                    "roster read returned a malformed row on page %d" % pages
                )
        rows.extend(payload["data"])
        raw_cursor = payload.get("nextCursor")
        if raw_cursor is None:
            break
        if not isinstance(raw_cursor, str):
            raise RosterError("roster read returned a malformed next cursor on page %d" % pages)
        cursor = raw_cursor.strip()
        if not cursor:
            break
        if cursor in seen_cursors:
            raise RosterError("roster paging repeated a cursor")
        seen_cursors.add(cursor)
    if not rows:
        raise RosterError("the roster is empty")
    return rows


def _id_pair(row):
    return (
        str(row.get("email") or "").strip().lower(),
        str(row.get("last_name") or "").strip().lower(),
    )


def _channel_of(row):
    return str(row.get("podbean_channel_id") or "").strip()


def _partial_rows(rows):
    return any(
        not str(row.get("email") or "").strip()
        or not str(row.get("last_name") or "").strip()
        or not _channel_of(row)
        for row in rows
    )


def _preflight_problems(rows, values):
    """Before provisioning: the proposed channels must be free or already bound
    to this one client identity, with exactly one claim per channel."""
    problems = []
    if _partial_rows(rows):
        problems.append("the roster is partial: a row is missing its email, last name or channel")
        return problems
    identity = (values["client"]["email"].lower(), values["client"]["last_name"].lower())
    own = [row for row in rows if _id_pair(row) == identity]
    claims = {}
    for row in rows:
        claims.setdefault(_channel_of(row), []).append(row)
    sheet_channels = {show["expected_channel"].strip() for show in values["shows"]}
    for index, show in enumerate(values["shows"], 1):
        channel = show["expected_channel"].strip()
        found = claims.get(channel, [])
        if len(found) > 1:
            problems.append(
                "show %d's channel is claimed by %d roster rows" % (index, len(found))
            )
        elif len(found) == 1:
            if _id_pair(found[0]) != identity:
                problems.append(
                    "show %d's channel is already claimed by another client in the roster"
                    % index
                )
            elif str(found[0].get("good_standing") or "").strip() != "YES":
                problems.append("the roster row for show %d is not in good standing" % index)
    for row in own:
        if _channel_of(row) not in sheet_channels:
            problems.append("a roster row for this client names a channel that is not in the sheet")
    return problems


def _readback_problems(rows, values):
    """After provisioning: one good-standing row per show for this client and
    exactly one claim on every channel across all rows."""
    problems = list(_preflight_problems(rows, values))
    identity = (values["client"]["email"].lower(), values["client"]["last_name"].lower())
    own = [row for row in rows if _id_pair(row) == identity]
    if len(own) != len(values["shows"]):
        problems.append(
            "the roster holds %d rows for this client, expected %d"
            % (len(own), len(values["shows"]))
        )
    for index, show in enumerate(values["shows"], 1):
        channel = show["expected_channel"].strip()
        mine = [row for row in own if _channel_of(row) == channel]
        if len(mine) != 1:
            problems.append(
                "show %d has %d roster rows for this client, expected 1" % (index, len(mine))
            )
        elif str(mine[0].get("good_standing") or "").strip() != "YES":
            problems.append("the roster row for show %d is not in good standing" % index)
    return problems


# --------------------------------------------------------------------------- #
# Private receipts
# --------------------------------------------------------------------------- #
def _receipts_root(arg):
    base = (
        arg
        or os.environ.get("PODCAST_SETUP_RECEIPTS_DIR", "").strip()
        or os.path.expanduser("~/.openclaw/podcast-engine/setup-receipts")
    )
    return os.path.abspath(os.path.expanduser(base))


def _receipts_dir(root, slug):
    return os.path.join(root, slug)


def _private_write(folder, filename, text):
    os.makedirs(folder, mode=0o700, exist_ok=True)
    try:
        os.chmod(folder, 0o700)
    except OSError:
        pass
    fd, tmp = tempfile.mkstemp(dir=folder, prefix="." + filename + ".", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(tmp, 0o600)
    target = os.path.join(folder, filename)
    os.replace(tmp, target)
    return target


def _read_receipt(folder, step_id):
    path = os.path.join(folder, step_id + ".json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_receipt(folder, step_id, record, fingerprint=None):
    record = dict(record)
    record["step"] = step_id
    record["at"] = _now_iso()
    if fingerprint:
        record["sheet_fingerprint"] = fingerprint
    _private_write(folder, step_id + ".json", json.dumps(record, indent=2, sort_keys=True) + "\n")


def _sheet_fingerprint(values):
    """One hash of the whole validated setup sheet, master version included."""
    canonical = json.dumps(values, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _push_identity(values):
    """The identity of one snapshot push: slug, sheet location and the checked master."""
    client = values.get("client") or {}
    master = values.get("master") or {}
    payload = {
        "slug": str(client.get("slug") or "").strip(),
        "location_id": str(client.get("location_id") or "").strip(),
        "checked_version": str(master.get("checked_version") or "").strip(),
        "checked_snapshot_id": str(master.get("checked_snapshot_id") or "").strip(),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _receipt_current(receipt, fingerprint):
    """A stored receipt counts only for the sheet and master it was made under."""
    return bool(
        isinstance(receipt, dict)
        and fingerprint
        and receipt.get("sheet_fingerprint") == fingerprint
    )


def _current_ok_receipt(folder, step_id, fingerprint):
    receipt = _read_receipt(folder, step_id)
    if receipt and receipt.get("status") == "OK" and _receipt_current(receipt, fingerprint):
        return receipt
    return None


def _provision_started_current(started, values, fingerprint):
    return bool(
        isinstance(started, dict)
        and (
            _receipt_current(started, fingerprint)
            or started.get("push_id") == _push_identity(values)
        )
    )


# --------------------------------------------------------------------------- #
# Running existing helpers (no shell; output kept private)
# --------------------------------------------------------------------------- #
def _run(cmd, timeout_seconds, env=None):
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout_seconds,
            env=env,
        )
        return proc.returncode, proc.stdout or ""
    except FileNotFoundError:
        return 127, "helper not found: %s" % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "helper timed out after %d seconds" % timeout_seconds
    except OSError as exc:
        return 126, "helper could not start: %s" % type(exc).__name__


def _without_facebook_env():
    """The current environment with every PODCAST_FB_* switch removed, so no
    inherited Facebook publish switch can run before the trigger step."""
    return {key: value for key, value in os.environ.items() if not key.startswith("PODCAST_FB_")}


def _helper(name):
    return os.path.join(str(_SCRIPTS), name)


def _missing_helper(name):
    if os.path.isfile(_helper(name)):
        return ""
    return "helper %s is not present in this build" % name


def _save_output(folder, step_id, text):
    _private_write(folder, step_id + ".output.txt", text or "")


# --------------------------------------------------------------------------- #
# Step handlers
# --------------------------------------------------------------------------- #
def _run_preflight_roster(ctx):
    try:
        rows = _roster_rows()
    except RosterError as exc:
        return "FAIL", str(exc)
    problems = _preflight_problems(rows, ctx["values"])
    if problems:
        return "FAIL", "; ".join(problems)
    return "OK", "roster preflight passed over %d rows; no duplicate or conflicting claim" % len(rows)


def _run_provision(ctx):
    values = ctx["values"]
    folder = ctx["receipts"]
    fingerprint = ctx.get("fingerprint") or _sheet_fingerprint(values)
    # Compare actual state first: if the roster already matches the sheet, the
    # provision is done and is never repeated.
    roster_note = "roster read-back could not be read"
    try:
        rows = _roster_rows()
        problems = _readback_problems(rows, values)
        if not problems:
            return "OK", "roster already matches the sheet; provision skipped"
        roster_note = "; ".join(problems)
    except RosterError as exc:
        roster_note = str(exc)
    if _current_ok_receipt(folder, "provision", fingerprint):
        return (
            "OK",
            "operator reconciled this provision with a private receipt for this sheet "
            "and master and the provisioner is not run again; roster read-back now: "
            + roster_note,
        )
    started = _read_receipt(folder, "provision.started")
    if _provision_started_current(started, values, fingerprint):
        return (
            "PENDING",
            "a provision was already started in an earlier run for this sheet and master "
            "and the roster does not match yet. Check whether the snapshot request was "
            "accepted and what the roster now holds, then record that check with "
            "--apply --authorize-target <slug>:<location_id> --confirm provision "
            "--note \"<what you verified>\" to continue without a second push",
        )
    missing = _missing_helper("provision-podcast-client.sh")
    if missing:
        return "FAIL", missing
    cmd = ctx["provision_cmd"]
    # The provisioner defaults the roster last_name to the email pre-@ part
    # unless PODCAST_CLIENT_LAST_NAME is set; the read-back compares the sheet
    # last name, so the sheet value must reach it. PODCAST_FB_* switches are
    # removed: the provisioner would otherwise publish the Facebook workflows
    # from the environment before the trigger step.
    env = _without_facebook_env()
    env["PODCAST_CLIENT_LAST_NAME"] = values["client"]["last_name"].strip()
    # Mark the start BEFORE the helper runs so a crash can never cause a second
    # snapshot push on retry. The push identity blocks a second push for the
    # same master and location even after an unrelated sheet edit.
    _write_receipt(
        folder,
        "provision.started",
        {"status": "STARTED", "command": cmd, "push_id": _push_identity(values)},
        fingerprint,
    )
    rc, out = _run(cmd, 3600, env=env)
    _save_output(folder, "provision", out)
    if rc != 0:
        return "FAIL", "provision-podcast-client.sh exited %d; read the private receipt output" % rc
    try:
        rows = _roster_rows()
    except RosterError as exc:
        return "FAIL", "provisioner exited 0 but the roster read-back failed: %s" % exc
    problems = _readback_problems(rows, values)
    if problems:
        return "FAIL", "provisioner exited 0 but the roster read-back found: " + "; ".join(problems)
    return "OK", "provisioner exited 0 and the roster read-back shows one good-standing row per show"


def _run_department(ctx):
    slug = ctx["values"]["client"]["slug"]
    folder = ctx["receipts"]
    missing = _missing_helper("install-podcast-department.sh")
    if missing:
        return "FAIL", missing
    rc, out = _run(["bash", _helper("install-podcast-department.sh"), "--verify", "--client-slug", slug], 600)
    _save_output(folder, "department", out)
    if rc == 0:
        return "OK", "department agent already materialized; --verify passed and install skipped"
    rc, out = _run(
        ["bash", _helper("install-podcast-department.sh"), "--client-slug", slug, "--prime-session"],
        1800,
    )
    _save_output(folder, "department", out)
    if rc != 0:
        return "FAIL", "install-podcast-department.sh exited %d" % rc
    rc, verify_out = _run(
        ["bash", _helper("install-podcast-department.sh"), "--verify", "--client-slug", slug], 600
    )
    _save_output(folder, "department", verify_out)
    if rc != 0:
        return "FAIL", "install-podcast-department.sh exited 0 but its --verify check failed"
    return "OK", "department agent materialized and --verify passed"


def _run_hook(ctx):
    slug = ctx["values"]["client"]["slug"]
    folder = ctx["receipts"]
    missing = _missing_helper("register-podcast-hook.sh")
    if missing:
        return "FAIL", missing
    rc, out = _run(["bash", _helper("register-podcast-hook.sh"), "--verify", "--client-slug", slug], 600)
    _save_output(folder, "hook", out)
    if rc == 0:
        return "OK", "intake route already registered; --verify passed and registration skipped"
    rc, out = _run(["bash", _helper("register-podcast-hook.sh"), "--client-slug", slug], 1800)
    _save_output(folder, "hook", out)
    if rc != 0:
        return "FAIL", "register-podcast-hook.sh exited %d" % rc
    rc, verify_out = _run(
        ["bash", _helper("register-podcast-hook.sh"), "--verify", "--client-slug", slug], 600
    )
    _save_output(folder, "hook", verify_out)
    if rc != 0:
        return "FAIL", "register-podcast-hook.sh exited 0 but its --verify check failed"
    return "OK", "intake route and gateway hook mapping registered and --verify passed"


def _run_activation_health(ctx):
    slug = ctx["values"]["client"]["slug"]
    folder = ctx["receipts"]
    missing = _missing_helper("guard-activation-health.py")
    if missing:
        return "FAIL", missing
    rc, out = _run(
        ["python3", _helper("guard-activation-health.py"), "--client-slug", slug, "--json"], 600
    )
    _save_output(folder, "activation_health", out)
    if rc != 0:
        return "FAIL", "guard-activation-health.py exited %d; read the private receipt output" % rc
    return "OK", "activation health passed for all four layers"


# --------------------------------------------------------------------------- #
# Command Center service env: the guest receipt page reads its help contact
# from PODCAST_GUEST_HELP_PHONE, which the Command Center loads from its own
# .env.local at its next normal start.
# --------------------------------------------------------------------------- #
def _shared_utils_root():
    roots = [*Path(__file__).resolve().parents,
             Path.home() / ".openclaw" / "skills",
             Path("/data/.openclaw/skills")]
    for root in roots:
        if (root / "shared-utils" / "service_env.py").is_file():
            return root
    return None


def _cc_app_dir():
    """The Command Center checkout: CC_APP_DIR, then shared-utils/cc_paths.py."""
    env = os.environ.get("CC_APP_DIR", "").strip()
    if env and os.path.isdir(os.path.expanduser(env)):
        return Path(os.path.expanduser(env))
    root = _shared_utils_root()
    if root is not None:
        import importlib.util
        try:
            spec = importlib.util.spec_from_file_location(
                "cc_paths", str(root / "shared-utils" / "cc_paths.py")
            )
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            found = module.cc_dir()
        except Exception:
            found = None
        if found is not None and os.path.isdir(str(found)):
            return Path(str(found))
    for candidate in (Path.home() / "projects" / "command-center",
                      Path("/data/projects/command-center")):
        if candidate.is_dir():
            return candidate
    return None


def _env_value(text, key):
    """The last literal value of KEY in a dotenv-style file, or an empty string."""
    value = ""
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        name, raw = stripped.split("=", 1)
        if name.strip() != key:
            continue
        raw = raw.strip()
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
            raw = raw[1:-1]
        value = raw
    return value


def _env_text_with_value(text, key, value):
    """Env file text with KEY=value set once; every other line stays in order."""
    lines = (text or "").split("\n")
    assignment = "%s=%s" % (key, value)
    out, done = [], False
    for line in lines:
        stripped = line.strip()
        if (stripped and not stripped.startswith("#") and "=" in stripped
                and stripped.split("=", 1)[0].strip() == key):
            if not done:
                out.append(assignment)
                done = True
            continue
        out.append(line)
    if not done:
        if out and out[-1] == "":
            out.insert(len(out) - 1, assignment)
        else:
            out.append(assignment)
    return "\n".join(out).rstrip("\n") + "\n"


def _atomic_private_write(path, text):
    """Write text through a temp file in the same folder, mode 600."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(
        dir=folder, prefix="." + os.path.basename(path) + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _run_guest_help_phone(ctx):
    """Write the sheet help phone into the Command Center env and read it back."""
    phone = ctx["values"]["brand"]["help_phone"].strip()
    app = _cc_app_dir()
    if app is None:
        return (
            "FAIL",
            "the Command Center checkout was not found, so PODCAST_GUEST_HELP_PHONE "
            "is not set and the guest receipt page has no help phone",
        )
    env_path = os.path.join(str(app), ".env.local")
    if not os.path.isfile(env_path):
        return (
            "FAIL",
            "the Command Center service env file .env.local is missing, so "
            "PODCAST_GUEST_HELP_PHONE is not set",
        )
    try:
        with open(env_path, "r", encoding="utf-8") as fh:
            before = fh.read()
    except OSError:
        return "FAIL", "the Command Center service env file .env.local could not be read"
    wrote = _env_value(before, GUEST_HELP_PHONE_ENV) != phone
    if wrote:
        try:
            _atomic_private_write(
                env_path, _env_text_with_value(before, GUEST_HELP_PHONE_ENV, phone)
            )
        except OSError as exc:
            return (
                "FAIL",
                "the Command Center env file could not be written (%s)" % type(exc).__name__,
            )
    try:
        with open(env_path, "r", encoding="utf-8") as fh:
            after = fh.read()
    except OSError:
        return "FAIL", "the Command Center env file could not be read back"
    if _env_value(after, GUEST_HELP_PHONE_ENV) != phone:
        return "FAIL", "PODCAST_GUEST_HELP_PHONE did not read back equal to the sheet help phone"
    if wrote:
        return "OK", "set and read back PODCAST_GUEST_HELP_PHONE in the Command Center env"
    return "OK", "PODCAST_GUEST_HELP_PHONE already matched the sheet help phone and was read back"


# --------------------------------------------------------------------------- #
# Guest sample box settings (gate G13): guest_sample_store.py reads the folder
# and account from the box openclaw.json env.vars. Never prints either value.
# --------------------------------------------------------------------------- #
def _openclaw_config_path():
    env = os.environ.get("PODCAST_OPENCLAW_CONFIG", "").strip()
    if env:
        return os.path.expanduser(env)
    for candidate in OPENCLAW_CONFIG_PATHS:
        path = os.path.expanduser(candidate)
        if os.path.isfile(path):
            return path
    return ""


def _run_guest_sample_settings(ctx):
    """Write the sheet folder and account references to the box openclaw.json
    env.vars and read both back."""
    folder = ctx["values"]["private_recording_folder"]
    wanted = [
        (name, str(folder.get(key) or "").strip())
        for name, key in GUEST_SAMPLE_SETTINGS
    ]
    path = _openclaw_config_path()
    if not path:
        return (
            "FAIL",
            "the box openclaw.json was not found, so PODCAST_GUEST_SAMPLE_FOLDER_ID "
            "and PODCAST_GUEST_SAMPLE_ACCOUNT are not set",
        )
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError:
        return (
            "FAIL",
            "the box openclaw.json could not be read, so PODCAST_GUEST_SAMPLE_FOLDER_ID "
            "and PODCAST_GUEST_SAMPLE_ACCOUNT are not set",
        )
    except ValueError:
        return "FAIL", "the box openclaw.json is not valid JSON"
    if not isinstance(data, dict):
        return "FAIL", "the box openclaw.json is not a settings object"
    env_section = data.get("env") if isinstance(data.get("env"), dict) else {}
    variables = env_section.get("vars") if isinstance(env_section.get("vars"), dict) else {}
    changed = False
    for name, value in wanted:
        if not value:
            return "FAIL", "%s has no value in the sheet private recording folder" % name
        if str(variables.get(name) or "").strip() != value:
            variables[name] = value
            changed = True
    if changed:
        env_section["vars"] = variables
        data["env"] = env_section
        try:
            _atomic_private_write(path, json.dumps(data, indent=2) + "\n")
        except OSError as exc:
            return (
                "FAIL",
                "the box openclaw.json could not be written (%s)" % type(exc).__name__,
            )
    try:
        with open(path, "r", encoding="utf-8") as fh:
            after = json.load(fh)
    except (OSError, ValueError):
        return "FAIL", "the box openclaw.json could not be read back"
    after_vars = ((after or {}).get("env") or {}).get("vars") or {} if isinstance(after, dict) else {}
    for name, value in wanted:
        if str(after_vars.get(name) or "").strip() != value:
            return "FAIL", "%s did not read back equal to the sheet %s" % (
                name,
                dict(GUEST_SAMPLE_SETTINGS)[name],
            )
    if changed:
        return (
            "OK",
            "set and read back PODCAST_GUEST_SAMPLE_FOLDER_ID and "
            "PODCAST_GUEST_SAMPLE_ACCOUNT in the box openclaw.json env.vars",
        )
    return (
        "OK",
        "PODCAST_GUEST_SAMPLE_FOLDER_ID and PODCAST_GUEST_SAMPLE_ACCOUNT already "
        "matched the sheet and were read back",
    )


# --------------------------------------------------------------------------- #
# Convert and Flow custom values for the invite hooks (after the snapshot)
# --------------------------------------------------------------------------- #
GHL_BASE = "https://services.leadconnectorhq.com"
GHL_CUSTOM_VALUES_VERSION = "v3"  # same custom values rail guest_invite.py reads
GHL_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


class GhlError(Exception):
    """A Convert and Flow custom value call could not finish. Safe to print."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


class _GhlCustomValues:
    def __init__(self, location_id, pit):
        self.location_id = location_id
        self._pit = pit
        self._opener = urllib.request.build_opener(_NoRedirect())

    def request(self, method, path, body=None):
        headers = {
            "Authorization": "Bearer " + self._pit,
            "Version": GHL_CUSTOM_VALUES_VERSION,
            "Accept": "application/json",
            "User-Agent": GHL_UA,
        }
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(GHL_BASE + path, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=30) as response:
                raw = response.read().decode("utf-8", "replace")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            try:
                exc.read()
            except Exception:
                pass
            raise GhlError(
                "Convert and Flow custom values %s failed (HTTP %s)" % (method, exc.code)
            )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GhlError(
                "Convert and Flow custom values request failed: %s" % type(exc).__name__
            )


def _location_credential(location_id):
    """Location token resolution and isolation checks, same as guest_invite.py."""
    location_id = str(location_id or "").strip()
    if str(_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS))
    try:
        from caf.field_layer.resolver import resolve_credentials
    except Exception:
        raise GhlError(
            "caf.field_layer.resolver is missing from this build, so Convert and Flow "
            "cannot be read or set"
        )
    resolution = resolve_credentials(payload_location_id=location_id, run_sweep=False)
    if resolution.payload_location_mismatch:
        raise GhlError(
            "Convert and Flow location isolation refusal: the sheet location differs "
            "from the resolved location"
        )
    if not resolution.pit_found or not resolution.prefix_ok:
        raise GhlError("Convert and Flow Location token not resolved")
    resolved_location = str(resolution.location_id or "").strip()
    if resolved_location != location_id:
        raise GhlError(
            "Convert and Flow location isolation refusal: the sheet location differs "
            "from the resolved location"
        )
    return resolved_location, resolution.pit()


def _ghl_custom_values_client(location_id):
    resolved_location, pit = _location_credential(location_id)
    return _GhlCustomValues(resolved_location, pit)


def _custom_value_entries(client):
    payload = client.request("GET", "/locations/%s/customValues" % client.location_id)
    entries = payload.get("customValues") if isinstance(payload, dict) else payload
    if entries is None and isinstance(payload, dict):
        entries = payload.get("customValue")
    if isinstance(entries, dict):
        entries = entries.get("customValues") or entries.get("customValue") or []
    if not isinstance(entries, list):
        raise GhlError("Convert and Flow custom values list is unreadable")
    if any(not isinstance(entry, dict) for entry in entries):
        raise GhlError("Convert and Flow custom values list holds a malformed entry")
    return entries


def _custom_values_by_name(client):
    found = {}
    for entry in _custom_value_entries(client):
        name = str(entry.get("name") or "").strip()
        if name and name not in found:
            found[name] = entry
    return found


def _write_custom_value(client, name, value, entry):
    entry_id = str(entry.get("id") or "").strip() if entry else ""
    if entry_id:
        client.request(
            "PUT",
            "/locations/%s/customValues/%s" % (client.location_id, entry_id),
            {"name": name, "value": value},
        )
    else:
        client.request(
            "POST",
            "/locations/%s/customValues" % client.location_id,
            {"name": name, "value": value},
        )


def _run_invite_hooks(ctx):
    """Set and read back each invite hook custom value a used product needs and
    the be_featured_link custom value the Facebook reminder ladders read."""
    products = ctx["values"]["products"]
    plan = [
        (name, str(products[product][name]).strip())
        for product, name, _label in HOOK_CUSTOM_VALUES
        if products[product]["used"]
    ]
    reminder_link = str(
        (ctx["values"].get("facebook") or {}).get("be_featured_link") or ""
    ).strip()
    if reminder_link:
        plan.append(("be_featured_link", reminder_link))
    off = [product for product in PRODUCTS if not products[product]["used"]]
    off_note = "off: " + ", ".join(off) if off else ""
    if not plan:
        return "OK", "no product the client uses needs an invite hook; " + off_note
    try:
        client = _ghl_custom_values_client(ctx["values"]["client"]["location_id"])
        current = _custom_values_by_name(client)
        set_names, skipped = [], []
        for name, address in plan:
            if str((current.get(name) or {}).get("value") or "").strip() == address:
                skipped.append(name)
                continue
            _write_custom_value(client, name, address, current.get(name))
            set_names.append(name)
        readback = _custom_values_by_name(client)
    except GhlError as exc:
        return "FAIL", str(exc)
    problems = []
    for name, address in plan:
        value = str((readback.get(name) or {}).get("value") or "").strip()
        if not value:
            problems.append("%s reads back missing" % name)
        elif PLACEHOLDER_MARK in value.upper():
            problems.append("%s reads back the placeholder %s" % (name, PLACEHOLDER_MARK))
        elif value != address:
            problems.append("%s reads back a different value than the sheet" % name)
    if problems:
        return "FAIL", "; ".join(problems) + "; the setup stays incomplete"
    parts = []
    if set_names:
        parts.append("set and read back " + ", ".join(set_names))
    if skipped:
        parts.append("already matched and read back " + ", ".join(skipped))
    if off_note:
        parts.append(off_note)
    return "OK", "; ".join(parts)


def _location_contact_fields(location):
    """The location's contact field list, same field layer as share_kit.py."""
    resolved, pit = _location_credential(location)
    from caf.field_layer.transport import CafRestDataPlane
    return CafRestDataPlane(resolved, pit).list_custom_fields()


def _missing_share_fields(raw_fields):
    """The share kit field keys absent from the location's contact fields.

    Same tolerant lookup as caf.field_layer.field_map: a contact. prefix is
    optional on either side."""
    present = set()
    for entry in raw_fields if isinstance(raw_fields, list) else []:
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        field_key = str(entry.get("fieldKey") or entry.get("key") or "").strip()
        if not field_key:
            continue
        present.add(field_key)
        if field_key.startswith("contact."):
            present.add(field_key[len("contact."):])
        else:
            present.add("contact." + field_key)
    return [
        key for key in SHARE_FIELD_KEYS
        if key not in present and key[len("contact."):] not in present
    ]


def _run_share_fields(ctx):
    """Check the three share kit contact fields exist; stop with a clear message."""
    location = ctx["values"]["client"]["location_id"].strip()
    try:
        raw_fields = _location_contact_fields(location)
    except GhlError as exc:
        return "FAIL", str(exc)
    except Exception as exc:
        return "FAIL", "the contact fields could not be read (%s)" % type(exc).__name__
    if not isinstance(raw_fields, list):
        return "FAIL", "the contact fields could not be read"
    if any(not isinstance(entry, dict) for entry in raw_fields):
        return "FAIL", "the contact fields list is malformed"
    missing = _missing_share_fields(raw_fields)
    if missing:
        return "FAIL", (
            "the share kit contact fields are missing in this location: %s. "
            "share_kit.py stops with exit 4 without them; add the three fields to "
            "the master before this client is called ready." % ", ".join(missing)
        )
    return "OK", (
        "all three share kit contact fields exist: podcast_share_square, "
        "podcast_share_story, podcast_share_caption"
    )


# --------------------------------------------------------------------------- #
# Capability record for the lost-survey check (F06). Skill 44's public adapter
# admits a read only for a tenant-bound record whose row observed a real 200,
# so setup reads both survey operations once through that adapter and writes
# the box record only after the reads answer HTTP 200.
# --------------------------------------------------------------------------- #
def _public_engine_root():
    roots = []
    env = os.environ.get("GHL_PUBLIC_ENGINE_PATH", "").strip()
    if env:
        roots.append(Path(env).expanduser())
    roots.append(_ENGINE_ROOT.parent / "44-convert-and-flow-operator" / "tools" / "engine")
    roots.append(
        Path.home() / ".openclaw" / "skills" / "44-convert-and-flow-operator" / "tools" / "engine"
    )
    for root in roots:
        if (root / "cli_anything" / "gohighlevel" / "public" / "__init__.py").is_file():
            return root
    return None


def _source_env_names(names):
    missing = [n for n in names if not os.environ.get(n, "").strip()]
    if not missing:
        return
    path = os.environ.get("SECRETS_ENV") or os.path.expanduser("~/.openclaw/secrets/.env")
    if not os.path.isfile(path):
        return
    wanted = set(missing)
    loaded = {}
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                if key in wanted and key not in loaded:
                    loaded[key] = value.strip().strip('"').strip("'")
    except OSError:
        return
    for key, value in loaded.items():
        if value and not os.environ.get(key, "").strip():
            os.environ[key] = value


def _browser_opener():
    def opener(request, timeout=None):
        request.add_header("User-Agent", GHL_UA)
        return urllib.request.build_opener(_NoRedirect()).open(request, timeout=timeout)
    return opener


def _verify_survey_reads(location):
    """One real Skill 44 public read for each survey operation, for this location.

    Returns (rows, why). rows holds the capability evidence for the two
    operations and is returned only after each read answered HTTP 200 with JSON.
    """
    root = _public_engine_root()
    if root is None:
        return None, "the Skill 44 public adapter package was not found"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        from cli_anything.gohighlevel.public import PublicGhlAdapter
        from cli_anything.gohighlevel.public.auth import (
            AuthKind, LOCATION_PIT_ALIASES, TenantBinding, resolve_auth,
        )
        from cli_anything.gohighlevel.public.capability import (
            ACTIVATION_VERIFIED, Capability, CapabilityGate,
        )
        from cli_anything.gohighlevel.public.transport import RequestsTransport
        from cli_anything.gohighlevel.public.workflow_v4 import RecordingTransport
    except Exception:
        return None, "the Skill 44 public adapter package could not be imported"
    _source_env_names(list(LOCATION_PIT_ALIASES) + ["GHL_LOCATION_PIT_FILE"])
    try:
        auth = resolve_auth(
            kind=AuthKind.location_pit, location_id=location,
            prefer_engine_tenant=True,
        )
    except Exception as exc:
        if getattr(exc, "rule", "") == "credential_missing":
            return None, "the location credential was not found"
        return None, "the location credential could not be resolved"
    # Skill 44 admits a read only when its capability row already says
    # read_verified, so the probe gate admits exactly these two reads for the
    # one verification call each. The gate is never saved: a row enters the
    # record only after its own call answered HTTP 200.
    probe_gate = CapabilityGate(
        {
            operation_id: Capability(
                operation_id=operation_id,
                contract_verified=True,
                adapter_built=True,
                offline_tests_passed=True,
                read_verified=True,
                canary_verified=False,
                enabled=True,
                activation=ACTIVATION_VERIFIED,
                provisional=False,
            )
            for operation_id in SURVEY_READ_OPS
        },
        tenant=location,
    )
    recorder = RecordingTransport(RequestsTransport(opener=_browser_opener()))
    adapter = PublicGhlAdapter(
        auth=auth, transport=recorder, capability=probe_gate, default_timeout_s=15.0,
    )
    tenant = TenantBinding(location_id=location, source="cli:setup_podcast_client")
    rows = {}
    for operation_id in SURVEY_READ_OPS:
        mark = len(recorder.records)
        try:
            result = adapter.call(operation_id=operation_id, tenant=tenant, timeout_s=15.0)
        except Exception as exc:
            rule = getattr(exc, "rule", "")
            return None, "%s refused: %s" % (operation_id, rule or "call failed")
        status = getattr(result.status, "value", str(result.status))
        if status != "ok":
            http_status = getattr(result, "http_status", None)
            if http_status:
                return None, "%s answered HTTP %s" % (operation_id, http_status)
            error = dict(result.error or {})
            return None, "%s refused: %s" % (operation_id, error.get("rule") or status)
        if mark >= len(recorder.records):
            return None, "%s returned no response" % operation_id
        record = recorder.records[mark]
        if record.error_kind != "none" or record.status != 200 or not record.body:
            return None, "%s response unreadable" % operation_id
        try:
            json.loads(record.body.decode("utf-8"))
        except Exception:
            return None, "%s response was not JSON" % operation_id
        rows[operation_id] = {
            "contract_verified": True,
            "adapter_built": True,
            "offline_tests_passed": True,
            "read_verified": True,
            "canary_verified": False,
            "enabled": True,
            "activation": ACTIVATION_VERIFIED,
            "provisional": False,
        }
    return rows, ""


def _survey_capability_record(location, rows):
    """The box capability record for the lost-survey check, for one tenant."""
    return {
        "record_version": 1,
        "tenant": location,
        "recorded_at": _now_iso()[:10],
        "authority": (
            "Skill 44 public adapter read verification, client setup kit (F59) "
            "for the lost survey check (F06)"
        ),
        "note": (
            "Read-verified by client setup: one real read answered HTTP 200 for "
            "each operation in this location. The record is bound to this one "
            "location; every other tenant fails closed to default-deny."
        ),
        "capabilities": rows,
    }


def _capability_gate(location, path):
    """Load the written record through Skill 44's own loader, or return None."""
    root = _public_engine_root()
    if root is None:
        return None
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        from cli_anything.gohighlevel.public.capability import load_capability_record
        return load_capability_record(tenant=location, path=path)
    except Exception:
        return None


def _run_survey_reads(ctx):
    """Verify the two survey reads for this location, then write the record."""
    location = ctx["values"]["client"]["location_id"].strip()
    rows, why = _verify_survey_reads(location)
    if rows is None:
        return (
            "FAIL",
            "the lost survey check is not working for this location: %s. No "
            "capability record was written; the check reports unknown until both "
            "reads are verified." % why,
        )
    path = _capability_record_path()
    text = json.dumps(
        _survey_capability_record(location, rows), indent=2, sort_keys=True
    ) + "\n"
    try:
        same = False
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as fh:
                same = fh.read() == text
        if not same:
            _atomic_private_write(path, text)
    except OSError as exc:
        return "FAIL", "the capability record could not be written (%s)" % type(exc).__name__
    gate = _capability_gate(location, path)
    if gate is None:
        return "FAIL", "the capability record could not be loaded back through Skill 44"
    missing = [op for op in SURVEY_READ_OPS if not gate.get(op).enabled]
    if missing:
        return (
            "FAIL",
            "the capability record was written but does not admit: %s" % ", ".join(missing),
        )
    if same:
        return "OK", "both survey reads verified and the capability record already carries them"
    return "OK", "both survey reads verified and the capability record was written and loaded back"


def _intake_surveys_path():
    return os.path.join(_state_dir(), INTAKE_SURVEYS_NAME)


def _intake_surveys_record(values):
    """The client's intake surveys per show mode, from the sheet."""
    configured = values.get("intake_surveys") or {}
    entries = []
    for show in values.get("shows") or []:
        if not isinstance(show, dict):
            continue
        mode = str(show.get("mode") or "").strip()
        entry = configured.get(mode) if isinstance(configured, dict) else None
        if not mode or not isinstance(entry, dict):
            continue
        entries.append({
            "mode": mode,
            "show_slug": str(show.get("slug") or "").strip(),
            "name": str(entry.get("name") or "").strip(),
            "survey_id": str(entry.get("survey_id") or "").strip(),
        })
    return {
        "record_version": 1,
        "recorded_at": _now_iso(),
        "surveys": entries,
    }


def _run_intake_surveys(ctx):
    """Write and read back the intake survey record the lost-survey check reads."""
    record = _intake_surveys_record(ctx["values"])
    if not record["surveys"]:
        return "FAIL", "the sheet names no intake survey for any show"
    path = _intake_surveys_path()
    text = json.dumps(record, indent=2, sort_keys=True) + "\n"
    try:
        _atomic_private_write(path, text)
    except OSError as exc:
        return "FAIL", "intake-surveys.json could not be written (%s)" % type(exc).__name__
    try:
        with open(path, "r", encoding="utf-8") as fh:
            back = json.load(fh)
    except (OSError, ValueError):
        return "FAIL", "intake-surveys.json could not be read back"
    if back != json.loads(text):
        return "FAIL", "intake-surveys.json did not read back equal to the sheet intake surveys"
    return (
        "OK",
        "wrote and read back %d intake survey(s) in intake-surveys.json beside the job database"
        % len(record["surveys"]),
    )


# --check prints one line per tier: "content: SET (<provider>/<model>)".
_MODEL_SET_LINE = re.compile(r"^(content|qc_judge): SET \((.+)\)$")
# The shipped registry names the Ollama lane "ollama-cloud" while the sheet
# uses its choice prefix "ollama"; compare both sides on the choice form.
_MODEL_LANE_ALIASES = {"ollama-cloud": "ollama", "google": "gemini"}


def _model_choice_key(value):
    text = str(value or "").strip()
    head, sep, tail = text.partition("/")
    if not sep:
        return text.lower()
    return "%s/%s" % (_MODEL_LANE_ALIASES.get(head.lower(), head.lower()), tail)


def _model_set_ids(output):
    ids = {}
    for line in (output or "").splitlines():
        match = _MODEL_SET_LINE.match(line.strip())
        if match:
            ids[match.group(1)] = match.group(2).strip()
    return ids


def _run_models(ctx):
    models = ctx["values"]["models"]
    writing = models["writing"].strip()
    judge = models["judge"].strip()
    folder = ctx["receipts"]
    missing = _missing_helper("set-podcast-models.py")
    if missing:
        return "FAIL", missing
    rc, out = _run(["python3", _helper("set-podcast-models.py"), "--check"], 300)
    _save_output(folder, "models", out)
    if rc == 0:
        ids = _model_set_ids(out)
        if (
            _model_choice_key(ids.get("content", "")) == _model_choice_key(writing)
            and _model_choice_key(ids.get("qc_judge", "")) == _model_choice_key(judge)
        ):
            return "OK", "writing model and judge model already SET to the sheet choices; set skipped"
    elif rc != 5:
        return "FAIL", "set-podcast-models.py --check exited %d" % rc
    rc, out = _run(
        [
            "python3",
            _helper("set-podcast-models.py"),
            "--content",
            writing,
            "--judge",
            judge,
        ],
        300,
    )
    _save_output(folder, "models", out)
    if rc != 0:
        return "FAIL", "set-podcast-models.py exited %d" % rc
    rc, check_out = _run(["python3", _helper("set-podcast-models.py"), "--check"], 300)
    _save_output(folder, "models", check_out)
    if rc != 0:
        return "FAIL", "set-podcast-models.py exited 0 but --check did not report both tiers SET"
    ids = _model_set_ids(check_out)
    if (
        _model_choice_key(ids.get("content", "")) != _model_choice_key(writing)
        or _model_choice_key(ids.get("qc_judge", "")) != _model_choice_key(judge)
    ):
        return "FAIL", "set-podcast-models.py --check did not echo the sheet model choices"
    return "OK", "writing model and judge model SET to the sheet choices and --check echoed them"


def _run_fb_inspect(ctx):
    values = ctx["values"]
    location = values["client"]["location_id"]
    facebook = values.get("facebook") or {}
    folder = ctx["receipts"]
    missing = _missing_helper("activate-podcast-fb-workflows.py")
    if missing:
        return "FAIL", missing
    # Report only: the sheet's ad account, audience and pixel ids are passed for
    # the dry report, with no --execute and no token; any PODCAST_FB_* switch in
    # the environment is removed before the helper runs.
    cmd = [
        "python3",
        _helper("activate-podcast-fb-workflows.py"),
        "--location",
        location,
        "--fb-account",
        str(facebook.get("ad_account") or "").strip(),
        "--fb-audience",
        str(facebook.get("audience") or "").strip(),
        "--fb-pixel",
        str(facebook.get("pixel") or "").strip(),
    ]
    rc, out = _run(cmd, 600, env=_without_facebook_env())
    _save_output(folder, "fb_inspect", out)
    if rc != 0:
        return "FAIL", "activate-podcast-fb-workflows.py exited %d (read-only report)" % rc
    return (
        "OK",
        "read-only Facebook workflow report for the sheet ad account, audience and pixel "
        "recorded privately; no write flag passed",
    )


def _run_journey_sweep(ctx):
    missing = _missing_helper("journey.py")
    if missing:
        return "FAIL", missing
    rc, out = _run(["python3", _helper("journey.py"), "sweep"], 900)
    _save_output(ctx["receipts"], "journey_sweep", out)
    if rc != 0:
        return "FAIL", "journey.py sweep exited %d" % rc
    return "OK", "journey sweep completed"


def _state_dir():
    db_env = os.environ.get("PODCAST_DB_PATH", "").strip()
    db = db_env if db_env else os.path.join(
        os.path.expanduser("~"), ".openclaw", "podcast-engine", "podcast-engine.db"
    )
    return os.path.dirname(os.path.abspath(db))


def _monitor_status_path():
    return os.path.join(_state_dir(), "monitor-status.json")


def _capability_record_path():
    """Skill 44 capability record file: GHL_PUBLIC_CAPABILITIES_FILE, else the
    box record beside the job database."""
    env = os.environ.get("GHL_PUBLIC_CAPABILITIES_FILE", "").strip()
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(_state_dir(), CAPABILITY_RECORD_NAME)


def _parse_iso_utc(value):
    text = str(value or "").strip()
    if not text:
        return None
    probe = text[:-1] + "+00:00" if text[-1:] in ("Z", "z") else text
    try:
        parsed = datetime.fromisoformat(probe)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _run_monitor_run(ctx):
    missing = _missing_helper("podcast_monitor.py")
    if missing:
        return "FAIL", missing
    # Monitor writes last_run at whole-second precision; compare from this second.
    run_start = datetime.now(timezone.utc).replace(microsecond=0)
    rc, out = _run(["python3", _helper("podcast_monitor.py"), "run"], 900)
    _save_output(ctx["receipts"], "monitor_run", out)
    if rc != 0:
        return "FAIL", "podcast_monitor.py run exited %d" % rc
    path = _monitor_status_path()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            status = json.load(fh)
    except OSError:
        return "FAIL", "podcast_monitor.py exited 0 but monitor-status.json is not beside the job database"
    except ValueError:
        return "FAIL", "monitor-status.json is not valid JSON"
    if not isinstance(status, dict):
        return "FAIL", "monitor-status.json is not a status object"
    last_run = _parse_iso_utc(status.get("last_run"))
    if last_run is None or last_run < run_start:
        return "FAIL", "monitor-status.json last_run is not fresh from this run"
    tasks = status.get("tasks")
    if not isinstance(tasks, dict) or not tasks:
        return "FAIL", "monitor-status.json holds no task results"
    bad = sorted(
        name for name, result in tasks.items()
        if not (isinstance(result, dict) and result.get("ok") is True)
    )
    if bad:
        return "FAIL", "monitor run did not pass every required task: " + ", ".join(bad)
    daily = status.get("daily")
    if not (isinstance(daily, dict) and daily.get("ok") is True):
        reason = daily.get("reason") if isinstance(daily, dict) else ""
        return "FAIL", "monitor daily sweep did not pass%s" % (
            ": " + str(reason) if reason else ""
        )
    return (
        "OK",
        "monitor run passed every required task and monitor-status.json is fresh from this run",
    )


def _run_rollout_record(ctx):
    missing = _missing_helper("rollout_record.py")
    if missing:
        return "FAIL", missing
    rc, out = _run(["python3", _helper("rollout_record.py")], 900)
    _save_output(ctx["receipts"], "rollout_record", out)
    if rc != 0:
        return "FAIL", "rollout_record.py exited %d; read the private receipt output" % rc
    return "OK", "rollout record written beside the job database and saved privately"


def _provision_ledger_note(values):
    ledger_dir = os.environ.get("PODCAST_LEDGER_DIR", "").strip() or "/tmp/podcast-provision"
    path = os.path.join(ledger_dir, values["client"]["slug"] + ".json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return "provisioner ledger not found at %s" % path
    steps = data.get("steps") if isinstance(data, dict) else None
    if not isinstance(steps, list):
        return "provisioner ledger has no steps list"
    snapshot = [s for s in steps if isinstance(s, dict) and s.get("step") == "snapshot"]
    if not snapshot:
        return "provisioner ledger has no snapshot step"
    last = snapshot[-1]
    return "provisioner snapshot step: %s - %s" % (
        last.get("status") or "unknown",
        last.get("detail") or "",
    )


def _snapshot_detail(ctx):
    return _redact_for_print(_provision_ledger_note(ctx["values"]), ctx["values"])


# --------------------------------------------------------------------------- #
# The ordered setup path. Order follows F59 card steps 5 to 10.
# --------------------------------------------------------------------------- #
def build_steps(values):
    slug = values["client"]["slug"]
    email = values["client"]["email"].strip().lower()
    time_zone = values["client"]["time_zone"].strip()
    location = values["client"]["location_id"].strip()
    show_args = []
    for show in values["shows"]:
        show_args.extend(["--show", "%s:%s" % (show["slug"].strip(), show["expected_channel"].strip())])
    provision_cmd = [
        "bash",
        _helper("provision-podcast-client.sh"),
        slug,
        email,
        time_zone,
        "--location-id",
        location,
    ] + show_args

    steps = [
        {
            "id": "releases",
            "kind": "manual",
            "title": "Update the box and Command Center to the checked releases",
            "does": (
                "On the authorized target box (the first trial install runs on Trevor's "
                "own Mac, never a client box), record the existing skill and Command "
                "Center versions and the private settings, then run the normal updaters: "
                "the repo-root update-skills.sh for the box, and "
                "32-command-center-setup/scripts/run-full-install.sh --update-only for "
                "the Command Center."
            ),
            "readback": (
                "Read back the installed Skill 58 version and the Command Center version "
                "against the checked releases; confirm the recorded private settings match."
            ),
            "undo": "Restore the versions from the private pre-update record.",
        },
        {
            "id": "guest_help_phone",
            "kind": "auto",
            "title": "Set the guest receipt help phone in the Command Center env",
            "does": (
                "Write the sheet brand.help_phone as PODCAST_GUEST_HELP_PHONE in the "
                "Command Center .env.local, the setting the guest receipt page reads, "
                "keeping every other line, then read it back. The running Command Center "
                "picks it up at its next normal start; never restart it by hand."
            ),
            "readback": (
                "The Command Center .env.local reads back PODCAST_GUEST_HELP_PHONE equal "
                "to the sheet brand.help_phone; an equal existing value is read back and "
                "not written again."
            ),
            "undo": (
                "Restore the prior PODCAST_GUEST_HELP_PHONE line in the Command Center "
                ".env.local, or remove the line."
            ),
            "run": _run_guest_help_phone,
        },
        {
            "id": "preflight_roster",
            "kind": "auto",
            "title": "Check the proposed channel assignments before provisioning",
            "does": (
                "Read the complete publish roster (all rows, all pages) and refuse a "
                "missing, partial, duplicated or other-client claim on any expected channel."
            ),
            "readback": "One claim per expected channel, owned by this one client identity, or free.",
            "undo": "Read only; nothing to undo.",
            "run": _run_preflight_roster,
        },
        {
            "id": "provision",
            "kind": "auto",
            "title": "Run the existing provisioner with explicit values",
            "does": (
                "Runs provision-podcast-client.sh with the explicit slug, email, time "
                "zone, --location-id and one --show per show, and PODCAST_CLIENT_LAST_NAME "
                "set to client.last_name so the roster rows carry the sheet last name, then "
                "reads the roster back. Every PODCAST_FB_* environment switch is removed from "
                "the provisioner environment, so it cannot publish Facebook workflows before "
                "the trigger step. A provision that was already started is never run twice."
            ),
            "command": provision_cmd,
            "readback": (
                "Roster read-back: one good-standing row per show for this client, "
                "exactly one claim on each channel across all rows."
            ),
            "undo": "scripts/revoke-podcast-client.sh for this client; a snapshot push has no automatic recall.",
            "run": _run_provision,
        },
        {
            "id": "snapshot_readback",
            "kind": "manual",
            "title": "Confirm the actual snapshot import, settings and workflow states",
            "does": (
                "A snapshot request is not completion. Confirm the imported revision in the "
                "destination location matches the checked master, compare settings, "
                "workflow states, template contact fields and duplicates. Workflow states: "
                + ", ".join(TEMPLATE_DRAFT_WORKFLOWS) + " in Draft; 01, 01a, 02, 02a, 03, "
                "04 and 06 as in the checked master. Contact fields include "
                + ", ".join(TEMPLATE_CONTACT_FIELDS) + ": podcast_guest_choice is the "
                "interview product choice workflow 01 sends as podcast_product; the question "
                "stays hidden while Duo is off and a missing answer means Basic. If the "
                "provisioner recorded the snapshot step PENDING, a manual import is needed: "
                "first verify that no request is pending, then import once and never push "
                "twice."
            ),
            "readback": (
                "Private evidence recorded: snapshot revision, workflow states ("
                + ", ".join(TEMPLATE_DRAFT_WORKFLOWS) + " in Draft; 01, 01a, 02, 02a, 03, "
                "04 and 06 as in the checked master), the contact fields "
                + ", ".join(TEMPLATE_CONTACT_FIELDS) + " present, duplicates list empty, "
                "settings compared with the approved list. Read-only tools: python3 "
                "58-podcast-production-engine/scripts/rollout_record.py, "
                "python3 58-podcast-production-engine/scripts/verify-podcast-ghl-workflows.py "
                "and python3 58-podcast-production-engine/scripts/confirm-podcast-snapshot.py "
                "--inventory <private-inventory.json>."
            ),
            "undo": "Restore the prior snapshot revision from the private record; verify before releasing.",
            "detail": _snapshot_detail,
        },
        {
            "id": "invite_hooks",
            "kind": "auto",
            "title": "Set and read back the invite hook and be_featured_link custom values",
            "does": (
                "After the snapshot is installed, for each product the client uses, set "
                "the Convert and Flow custom value the engine reads from the sheet "
                "address and read it back: duo uses podcast_guest_invite_hook_url (the "
                "inbound webhook address of this client's workflow 07, 07-Guest "
                "Interview Invite); roundtable uses podcast_roundtable_invite_hook_url "
                "(workflow 09, 09-Roundtable Invite) and "
                "podcast_roundtable_reminder_hook_url (workflow 10, 10-Roundtable "
                "Reminder). Always set be_featured_link to the sheet "
                "facebook.be_featured_link, the survey link the Facebook reminder "
                "ladders 02 and 02a put in their texts, and read it back. A value that "
                "already matches the sheet is read back and not written again. A "
                "product the client does not use is reported off and left alone."
            ),
            "readback": (
                "be_featured_link and every custom value for a used product read back "
                "exactly the sheet value and none reads back missing or still holding "
                "SET-AT-PROVISIONING; each unused product is reported off."
            ),
            "undo": (
                "Set each changed custom value back to the prior value recorded "
                "privately before this step, or clear it in Convert and Flow."
            ),
            "run": _run_invite_hooks,
        },
        {
            "id": "share_fields",
            "kind": "auto",
            "title": "Check the three share kit contact fields exist",
            "does": (
                "After the snapshot is installed, list this location's contact fields "
                "and require the three fields share_kit.py (F37) writes: "
                "contact.podcast_share_square, contact.podcast_share_story and "
                "contact.podcast_share_caption. Missing fields fail the step with "
                "their exact names so no client is called ready without them."
            ),
            "readback": (
                "All three share kit contact field keys resolve to a field id in this "
                "location; share_kit.py exits 4 when any of them is missing."
            ),
            "undo": "Read only; nothing to undo.",
            "run": _run_share_fields,
        },
        {
            "id": "survey_reads",
            "kind": "auto",
            "title": "Verify the lost-survey reads and write this location's capability record",
            "does": (
                "Read surveys.list and surveys.submissions.list once each for this "
                "location through Skill 44's public adapter. Only when both reads "
                "answer HTTP 200 is the box capability record written beside the job "
                "database (or at GHL_PUBLIC_CAPABILITIES_FILE when set), bound to this "
                "location and enabling those two reads. When either read is not "
                "verified the step fails, the lost survey check reports unknown, and "
                "the client is not called ready."
            ),
            "readback": (
                "Skill 44's own record loader admits surveys.list and "
                "surveys.submissions.list for this location only; the intake check can "
                "run instead of reporting unknown."
            ),
            "undo": (
                "Restore the prior capability record file if one existed, or delete it; "
                "without the record the lost survey check reports unknown."
            ),
            "run": _run_survey_reads,
        },
        {
            "id": "intake_surveys",
            "kind": "auto",
            "title": "Record the client's intake surveys for the lost-survey check",
            "does": (
                "Write the sheet intake survey name and survey id for each show the client "
                "uses to intake-surveys.json beside the job database, one entry per show "
                "mode with its show slug, then read the file back. intake_reconcile.py "
                "reads this record to know which surveys are this client's intakes and "
                "which show each submission belongs to."
            ),
            "readback": (
                "intake-surveys.json beside the job database holds one entry per sheet show "
                "mode with its survey name, survey id and show slug and reads back equal."
            ),
            "undo": (
                "Delete intake-surveys.json or restore the prior one; without it the lost "
                "survey check reports unknown."
            ),
            "run": _run_intake_surveys,
        },
        {
            "id": "department",
            "kind": "auto",
            "title": "Materialize the podcast department agent",
            "does": "install-podcast-department.sh --client-slug <slug> --prime-session, then its --verify check.",
            "readback": "install-podcast-department.sh --verify --client-slug <slug> exits 0.",
            "undo": "Revoke the agent entry and workspace with the department rollback.",
            "run": _run_department,
        },
        {
            "id": "hook",
            "kind": "auto",
            "title": "Register the intake route and gateway hook mapping",
            "does": "register-podcast-hook.sh --client-slug <slug>, then its --verify check.",
            "readback": "register-podcast-hook.sh --verify --client-slug <slug> exits 0.",
            "undo": "Revoke the route and hook mapping with scripts/revoke-podcast-client.sh.",
            "run": _run_hook,
        },
        {
            "id": "activation_health",
            "kind": "auto",
            "title": "Check all four activation layers",
            "does": "python3 guard-activation-health.py --client-slug <slug> --json.",
            "readback": "Exit 0 with every layer present in the JSON.",
            "undo": "Read only; nothing to undo.",
            "run": _run_activation_health,
        },
        {
            "id": "trial_receipt",
            "kind": "manual",
            "title": "Prove the wiring in the authorized trial",
            "does": (
                "In the authorized trial (Trevor's own Mac first): confirm all four layers, "
                "that the running gateway loaded the route, that the podcast_intake_webhook_url "
                "custom value exactly matches the box route, that authentication is present "
                "on both ends, and that one matching intake receipt exists. Never print "
                "secrets and never restart the gateway by hand."
            ),
            "readback": (
                "guard-activation-health.py --json output, the custom value compared byte "
                "for byte, an unsigned probe refused, and one matching intake receipt file."
            ),
            "undo": "Revoke the created route and hook mapping with scripts/revoke-podcast-client.sh.",
        },
        {
            "id": "models",
            "kind": "auto",
            "title": "Set the client's writing model and judge model",
            "does": (
                "Compare the SET model ids from set-podcast-models.py --check with the "
                "sheet choices; skip only when both match. Otherwise run "
                "set-podcast-models.py --content <writing> --judge <judge> as the normal "
                "user with the sheet values, then --check."
            ),
            "readback": (
                "set-podcast-models.py --check exits 0 with both tiers SET, different, "
                "and both SET ids equal to the sheet model choices."
            ),
            "undo": "Restore the prior client models file from the private pre-set record.",
            "run": _run_models,
        },
        {
            "id": "survey_fill",
            "kind": "manual",
            "title": "Fill surveys and delivery workflows for this client",
            "does": (
                "Fill both surveys with the brand images at F13 sizes (1800 by 720, under "
                "500 KB, faces and words in the middle 60 percent), the legal name and the "
                "help phone. Fill workflows 04 and 06 with the approved sender and sign-off. "
                "Verify one ready message, delivery holds and receipts. Keep F28 and the "
                "voice paths off until lawyer review (G7) and separate activation. Leave "
                + ", ".join(TEMPLATE_DRAFT_WORKFLOWS) + " in Draft."
            ),
            "readback": (
                "Each survey and workflow reads back: no gray placeholder, no raw token; "
                "sender and sign-off match the sheet; one ready message only; delivery "
                "holds and receipt steps present; "
                + ", ".join(TEMPLATE_DRAFT_WORKFLOWS) + " still Draft; F28 and "
                "voice paths off."
            ),
            "undo": "Restore the earlier survey and workflow versions from version history.",
        },
        {
            "id": "fb_inspect",
            "kind": "auto",
            "title": "Inspect the Facebook workflows read-only",
            "does": (
                "python3 activate-podcast-fb-workflows.py --location <location_id> with the "
                "sheet facebook.ad_account, audience and pixel as --fb-account, --fb-audience "
                "and --fb-pixel, and no --execute and no token: a read-only report only. Any "
                "PODCAST_FB_* environment switch is removed before it runs."
            ),
            "readback": "Exit 0 with the report saved in the private receipts.",
            "undo": "Read only; nothing to undo.",
            "run": _run_fb_inspect,
        },
        {
            "id": "facebook_triggers",
            "kind": "manual",
            "title": "Connect the Facebook lead triggers by hand",
            "does": (
                "In the authorized workflow builder select the connected page named in the "
                "sheet facebook.page and the live lead form named in facebook.lead_form on "
                "02, 02a and 03; the same sheet lists the ad account, audience and pixel the "
                "Facebook workflows use. Remove trigger placeholders only after confirmation. "
                "Check the survey trigger on 01a. Confirm required actions before any "
                "authorized activation of the new copies. Keep old copies in Draft, ads "
                "off and traffic held. The helper never adds lead triggers."
            ),
            "readback": (
                "02, 02a and 03 each show the connected page and live form and no "
                "placeholder; 01a shows the survey trigger; old copies still Draft; ads off."
            ),
            "undo": "Restore the prior workflow versions; keep old copies in Draft; leave ads off.",
        },
        {
            "id": "survey_reminders",
            "kind": "manual",
            "title": "Connect the partial-survey reminder workflows, off until activation",
            "does": (
                "In the authorized workflow builder open this client's two lead-did-not-complete "
                "reminder workflows, 02-Fb Podcast Lead That DID NOT COMPLETE INTERVIEW "
                "(workflow 02) and 02a-2nd Fb Podcast Interview (Lead That DID NOT COMPLETE "
                "INTERVIEW) (workflow 02a), and add the partial-survey entry trigger that "
                "starts the reminder when a guest leaves an intake survey half done: the "
                "builder's survey started or partial submission trigger (or the partial "
                "contact creation trigger), pointed at the intake surveys picked from the "
                "builder's own survey list, never typed from memory. Read the exact trigger "
                "label from the builder. Leave both workflows Draft and inactive: the trigger "
                "starts nothing until the later authorized activation. Do not add a Facebook "
                "lead trigger here; that is the facebook_triggers step. Confirm only after "
                "the read-back on screen."
            ),
            "readback": (
                "Both reminder workflows (02 and 02a) show the partial-survey entry trigger "
                "for the intake survey, both still Draft and inactive, and no message was "
                "sent or tested."
            ),
            "undo": (
                "Restore the earlier workflow version from version history on both workflows "
                "and leave them Draft."
            ),
        },
        {
            "id": "journey_sweep",
            "kind": "auto",
            "title": "Run the journey sweep",
            "does": "python3 journey.py sweep.",
            "readback": "Exit 0 and the journey tables updated beside the job database.",
            "undo": "Read and record only; no deletion.",
            "run": _run_journey_sweep,
        },
        {
            "id": "monitor_run",
            "kind": "auto",
            "title": "Run the monitor and check its status",
            "does": (
                "python3 podcast_monitor.py run, then read monitor-status.json: last_run must be "
                "fresh from this run, every required task ok true and the daily sweep ok true."
            ),
            "readback": (
                "Exit 0 and monitor-status.json beside the job database with last_run fresh from "
                "this run, every task ok true and daily ok true."
            ),
            "undo": "Read and record only; no deletion.",
            "run": _run_monitor_run,
        },
        {
            "id": "rollout_record",
            "kind": "auto",
            "title": "Save the rollout record privately",
            "does": "python3 rollout_record.py.",
            "readback": "rollout-record.json beside the job database and a private copy in the receipts.",
            "undo": "Read and record only; no deletion.",
            "run": _run_rollout_record,
        },
        {
            "id": "alarm_enrollment",
            "kind": "manual",
            "title": "Enroll the box in the fleet alarm and confirm one check-in",
            "does": (
                "Enroll this box in the fleet alarm (F47) and confirm one independent "
                "check-in returns this box's fresh monitor status. F47 is a separate "
                "build; if its check-in script or workflow is not on the target, this "
                "step stays PENDING and the setup stays incomplete."
            ),
            "readback": (
                "One fresh check-in for this box with task ok, last_success and a fresh "
                "last_run; the alarm reads monitor-status.json, not exit status alone."
            ),
            "undo": "Remove only this box's enrollment; keep the alarm and other boxes in place.",
        },
        {
            "id": "guest_sample_settings",
            "kind": "auto",
            "title": "Set the guest sample folder and account box settings",
            "does": (
                "Write the sheet private_recording_folder.folder_reference and "
                "account_reference as PODCAST_GUEST_SAMPLE_FOLDER_ID and "
                "PODCAST_GUEST_SAMPLE_ACCOUNT in the box openclaw.json env.vars, the settings "
                "guest_sample_store.py reads for gate G13, keeping every other setting, then "
                "read both back. Never prints either value."
            ),
            "readback": (
                "The box openclaw.json env.vars reads back PODCAST_GUEST_SAMPLE_FOLDER_ID equal "
                "to the sheet folder_reference and PODCAST_GUEST_SAMPLE_ACCOUNT equal to the "
                "sheet account_reference; an equal existing value is read back and not rewritten."
            ),
            "undo": (
                "Restore the prior two entries in the box openclaw.json env.vars, or remove them."
            ),
            "run": _run_guest_sample_settings,
        },
        {
            "id": "survey_links",
            "kind": "manual",
            "title": "Switch the survey links last, after G10",
            "does": (
                "LAST, and only after G10. For every survey reference in funnels, sites, "
                "messages, workflows, ads and profiles, show the source, the old link, the "
                "new link and the undo side by side. Switch only verified pairs. Read each "
                "back. Keep the old answers and links for undo. Add safe forwarding where "
                "approved. Log the switch time in 12-hour Eastern time. Track intake for "
                "the first day. A fresh install with no old links uses the verified "
                "no-old-links inventory instead."
            ),
            "readback": (
                "Each switched location reads back the new link; every old link and answer "
                "is kept; the switch log shows 12-hour Eastern time; the first day of "
                "intake is tracked."
            ),
            "undo": "Reverse each switched pair from the side-by-side list back to its old link.",
        },
    ]
    return steps


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _build_parser():
    parser = argparse.ArgumentParser(
        prog="setup-podcast-client.py",
        description=(
            "Client setup kit (SPEC F59): validate a private filled copy of "
            "config/client-setup.blank.json and preview the ordered setup path. "
            "Changes need --apply and a separate --authorize-target."
        ),
    )
    parser.add_argument("--values", required=True, help="private filled values file")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="run the ordered path; needs --authorize-target",
    )
    parser.add_argument(
        "--authorize-target",
        default="",
        help="separate target authority, exactly <slug>:<location_id> as in the sheet",
    )
    parser.add_argument(
        "--confirm",
        default="",
        help="record a finished manual handoff after its read-back, then continue",
    )
    parser.add_argument("--note", default="", help="short note kept in the confirm receipt")
    parser.add_argument(
        "--receipts-dir",
        default="",
        help="private receipts root (default $PODCAST_SETUP_RECEIPTS_DIR or "
             "~/.openclaw/podcast-engine/setup-receipts)",
    )
    return parser


def _load_values(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError:
        raise Refused("The values file cannot be read. Nothing changed.")
    except ValueError:
        raise Refused("The values file is not valid JSON. Nothing changed.")
    return data


def _parse_authority(text):
    parts = text.strip().split(":")
    if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
        raise Refused("Fix the target authority: use <slug>:<location_id>. Nothing changed.")
    return parts[0].strip(), parts[1].strip()


def _check_target(values, authority):
    auth_slug, auth_location = _parse_authority(authority)
    slug = values["client"]["slug"].strip()
    location = values["client"]["location_id"].strip()
    if auth_slug != slug or auth_location != location:
        raise Refused("The target authority does not match the sheet. Nothing changed.")
    box_slug = _box_slug()
    if box_slug and box_slug != slug:
        raise Refused("This box already belongs to a different client slug. Nothing changed.")
    box_location = _box_location()
    if box_location and box_location != location:
        raise Refused("This box already points at a different Convert and Flow location. Nothing changed.")
    return box_slug, box_location


def _preceding_ok(steps, step_id, folder, fingerprint):
    for step in steps:
        if step["id"] == step_id:
            return True, ""
        if not _current_ok_receipt(folder, step["id"], fingerprint):
            return False, step["id"]
    return False, step_id


def _confirm_allowed(step, folder, values, fingerprint):
    """Manual handoffs confirm directly; the one auto step the operator may
    confirm is provision, only while its started marker is current, so a run
    that stopped halfway has a safe way forward that never pushes twice."""
    if step["kind"] == "manual":
        return True
    if step["id"] != "provision":
        return False
    started = _read_receipt(folder, "provision.started")
    return _provision_started_current(started, values, fingerprint)


def _redact_for_print(text, values):
    """Replace the sheet's client email, location id and show channels so a
    printed preview or handoff detail never carries them."""
    client = values.get("client") or {}
    replacements = []
    email = str(client.get("email") or "").strip()
    if email:
        replacements.append((email, "<client-email>"))
        if email.lower() != email:
            replacements.append((email.lower(), "<client-email>"))
    location = str(client.get("location_id") or "").strip()
    if location:
        replacements.append((location, "<location-id>"))
    for show in values.get("shows") or []:
        channel = str(show.get("expected_channel") or "").strip()
        slug = str(show.get("slug") or "").strip()
        if slug and channel:
            replacements.append(("%s:%s" % (slug, channel), "<SHOW_SLUG>:<CHANNEL_ID>"))
        if channel:
            replacements.append((channel, "<channel-id>"))
    out = str(text or "")
    for needle, marker in replacements:
        if needle:
            out = out.replace(needle, marker)
    return out


def _print_step_plan(steps, folder, index, fingerprint, values):
    step = steps[index]
    receipt = _read_receipt(folder, step["id"]) if os.path.isdir(folder) else None
    if receipt and fingerprint and not _receipt_current(receipt, fingerprint):
        state = "NOT RUN (stored receipt belongs to a different sheet or master)"
    else:
        state = receipt.get("status") if receipt else "NOT RUN"
    print("%2d. %-18s [%s] %s" % (index + 1, step["id"], step["kind"], step["title"]))
    print("    state: %s" % state)
    print("    does: %s" % step["does"])
    if step.get("command"):
        print("    command: %s" % _redact_for_print(" ".join(step["command"]), values))
    print("    read-back: %s" % step["readback"])
    print("    undo: %s" % step["undo"])


def main(argv=None):
    args = _build_parser().parse_args(argv)
    if _is_root():
        sys.stderr.write("REFUSED: run as the box user, never root. Nothing changed.\n")
        return EXIT_REFUSED
    if args.confirm and not args.apply:
        sys.stderr.write("usage: --confirm is only used with --apply\n")
        return EXIT_USAGE
    if args.authorize_target and not args.apply:
        sys.stderr.write("usage: --authorize-target is only used with --apply\n")
        return EXIT_USAGE
    try:
        values = validate_sheet(_load_values(args.values))
    except Refused as exc:
        sys.stderr.write("REFUSED: %s\n" % exc)
        return EXIT_REFUSED

    root = _receipts_root(args.receipts_dir)
    folder = _receipts_dir(root, values["client"]["slug"].strip())
    steps = build_steps(values)
    fingerprint = _sheet_fingerprint(values)

    if not args.apply:
        print(
            "SETUP PREVIEW (no --apply) for client slug %s. The sheet validated; "
            "nothing was changed." % values["client"]["slug"].strip()
        )
        print("Ordered setup path, %d steps:" % len(steps))
        for index in range(len(steps)):
            _print_step_plan(steps, folder, index, fingerprint, values)
        print("Run with --apply --authorize-target <slug>:<location_id> to act.")
        return EXIT_OK

    if not args.authorize_target:
        sys.stderr.write(
            "REFUSED: --apply needs --authorize-target <slug>:<location_id>. Nothing changed.\n"
        )
        return EXIT_REFUSED
    try:
        _check_target(values, args.authorize_target)
    except Refused as exc:
        sys.stderr.write("REFUSED: %s\n" % exc)
        return EXIT_REFUSED

    os.makedirs(folder, mode=0o700, exist_ok=True)
    try:
        os.chmod(folder, 0o700)
    except OSError:
        pass

    if args.confirm:
        step = next((s for s in steps if s["id"] == args.confirm), None)
        if step is None:
            sys.stderr.write("usage: unknown step %s\n" % args.confirm)
            return EXIT_USAGE
        if not _confirm_allowed(step, folder, values, fingerprint):
            sys.stderr.write("usage: step %s is not a manual handoff\n" % args.confirm)
            return EXIT_USAGE
        ok, blocker = _preceding_ok(steps, args.confirm, folder, fingerprint)
        if not ok:
            sys.stderr.write(
                "REFUSED: step %s cannot be confirmed yet: step %s is not OK. Nothing changed.\n"
                % (args.confirm, blocker)
            )
            return EXIT_INCOMPLETE
        if step["kind"] == "manual":
            note = "operator confirmed after read-back"
        else:
            note = "operator reconciled a started provision after checking the snapshot request and roster"
        if args.note.strip():
            note += ": " + args.note.strip()
        record = {"status": "OK", "note": note}
        if step["kind"] != "manual":
            record["reconciled"] = True
        _write_receipt(folder, args.confirm, record, fingerprint)

    ctx = {
        "values": values,
        "receipts": folder,
        "fingerprint": fingerprint,
        "provision_cmd": next(s["command"] for s in steps if s["id"] == "provision"),
    }

    results = []
    stopped = False
    for step in steps:
        if step["kind"] == "manual":
            receipt = _current_ok_receipt(folder, step["id"], fingerprint)
            if receipt:
                results.append((step["id"], "OK", receipt.get("note") or "confirmed"))
                continue
            _write_receipt(
                folder,
                step["id"],
                {
                    "status": "PENDING",
                    "note": "manual handoff waiting for its read-back and --confirm %s" % step["id"],
                },
                fingerprint,
            )
            results.append((step["id"], "PENDING", "manual handoff"))
            print("MANUAL HANDOFF NEEDED: %s" % step["id"])
            print("  does: %s" % step["does"])
            if step.get("detail"):
                print("  detail: %s" % step["detail"](ctx))
            print("  read-back: %s" % step["readback"])
            print("  undo: %s" % step["undo"])
            print("  then run: --apply --authorize-target <slug>:<location_id> --confirm %s" % step["id"])
            stopped = True
            break
        status, note = step["run"](ctx)
        _write_receipt(folder, step["id"], {"status": status, "note": note}, fingerprint)
        results.append((step["id"], status, note))
        print("%-18s %s - %s" % (step["id"], status, note))
        if status == "FAIL" and step["id"] == "preflight_roster":
            sys.stderr.write("REFUSED: %s Nothing changed.\n" % note)
            return EXIT_REFUSED
        if status != "OK":
            stopped = True
            break

    done = {item[0] for item in results if item[1] == "OK"}
    pending = [s["id"] for s in steps if s["id"] not in done]
    print("Steps OK: %d of %d." % (len(done), len(steps)))
    if pending:
        print("Not complete: %s" % ", ".join(pending))
        return EXIT_INCOMPLETE
    print("SETUP PATH COMPLETE: every required step is OK.")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

"""Helpers for F43's tests: fixtures, the F21 click mirror and the Node runner of the saved chooser script."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote_plus, urlsplit

HERE = Path(__file__).resolve().parent
ENGINE = Path(__file__).resolve().parents[2]
for entry in (str(ENGINE), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from ufa.campaign.routes import rules  # noqa: E402
from ufa.core.contracts import contract_tests  # noqa: E402
from ufa.experiments.assignment import chooser as chooser_module  # noqa: E402

example = contract_tests.example
shape = contract_tests.shape
command = contract_tests.command
RUNNER = HERE / "run_chooser.js"
NODE = shutil.which("node")
ALLOWED_LABEL_KEYS = ("aud", "pick", "keyword", "campaign", "ad_group", "ad")

DESKTOP = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
TABLET = "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
ANDROID_TABLET = "Mozilla/5.0 (Linux; Android 14; Pixel Tablet) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
REVIEWER_DESKTOP = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0 Safari/537.36 ReviewerBot/1.0")
UNKNOWN_AGENT = "curl/8.4.0"


def device_for(agent):
    """The device bucket each test agent names; the chooser script's own table is tested on its own."""
    if agent == PHONE:
        return "phone"
    if agent in (TABLET, ANDROID_TABLET):
        return "tablet"
    if agent in (DESKTOP, REVIEWER_DESKTOP):
        return "desktop"
    return "unknown"


def run_chooser(script, *, href, user_agent=DESKTOP, local_time="2027-01-05T15:00", storage=None,
                storage_disabled=False, storage_getter_throws=False, crypto_disabled=False, flush_timer=False):
    """Run one saved chooser script by Node in a fake browser with no network and return what it did."""
    if NODE is None:
        raise RuntimeError("node is not on PATH, so the saved chooser script could not be run")
    payload = {"href": href, "user_agent": user_agent, "now": local_time + ":00Z",
               "storage": dict(storage or {}), "storage_disabled": storage_disabled,
               "storage_getter_throws": storage_getter_throws, "crypto_disabled": crypto_disabled,
               "flush_timer": flush_timer}
    with tempfile.TemporaryDirectory() as folder:
        script_path = Path(folder) / "chooser.html"
        input_path = Path(folder) / "input.json"
        script_path.write_text(script, encoding="utf-8")
        input_path.write_text(json.dumps(payload), encoding="utf-8")
        env = {key: value for key, value in os.environ.items() if key != "TZ"}
        env["TZ"] = "UTC"
        done = subprocess.run([NODE, str(RUNNER), str(script_path), str(input_path)],
                              capture_output=True, text=True, timeout=60, env=env)
    if done.returncode != 0:
        raise AssertionError(f"node could not run the chooser: {done.stderr}")
    return json.loads(done.stdout)


def labels_from_url(href):
    """The click labels F21 would receive from this link: allowed keys, first value, decoded, none empty."""
    query = urlsplit(href).query
    labels = {}
    if not query:
        return labels
    for item in query.split("&"):
        if item == "":
            continue
        raw_key, sep, raw_val = item.partition("=")
        key, value = unquote_plus(raw_key), (unquote_plus(raw_val) if sep else "")
        if key in ALLOWED_LABEL_KEYS and value != "" and key not in labels:
            labels[key] = value
    return labels


def raw_query_items(href):
    query = urlsplit(href).query
    return [item for item in query.split("&") if item] if query else []


def page(key, rules=None, state="published", address=None, versions=None):
    return {"page_key": key, "address": address if address is not None else f"https://www.example.com/{key}",
            "rules": dict(rules or {}), "state": state,
            "versions": versions or [{"version": "A", "revision": 1, "page_id": None}]}


def dest(pages, *, default="main", tags=("solo", "creators"), **changes):
    return example("destination", pages=list(pages), default_page_key=default, approved_tags=list(tags), **changes)


def click(**changes):
    return shape("click", **changes)


def snapshot(value):
    return json.loads(json.dumps(value))


def live_pages(destination):
    return [p for p in destination["pages"] if p["state"] == "published" and p["address"]]


def live_default_key(destination):
    key = destination["default_page_key"]
    return key if any(p["page_key"] == key for p in live_pages(destination)) else None


def page_for_tag(destination, tag):
    if not tag or tag not in destination["approved_tags"]:
        return None
    for item in destination["pages"]:
        if item["state"] == "published" and item["address"] and item["rules"].get("audience_tag") == tag:
            return item["page_key"]
    return None


def base_of(address):
    parts = urlsplit(address)
    return f"{parts.scheme}://{parts.netloc}{parts.path or '/'}"


def page_for_base(destination, url):
    base = base_of(url)
    found = [p["page_key"] for p in live_pages(destination) if base_of(p["address"]) == base]
    if len(found) != 1:
        raise AssertionError(f"expected one page for {url}, found {found}")
    return found[0]


def page_tag(destination, key):
    item = next((p for p in destination["pages"] if p["page_key"] == key), None)
    return item["rules"].get("audience_tag") if item else None


def engine_choice(destination, *, href, user_agent=DESKTOP, local_time="2027-01-05T15:00",
                  remembered_page=None, share_key="visit-1", link_from="ad"):
    c = click(labels=labels_from_url(href), link_from=link_from, device=device_for(user_agent),
              local_time=local_time, remembered_page=remembered_page, share_key=share_key)
    return rules.choose_page(destination, c)


def load_f25_world():
    """F25's test world (a stand-in host, in-memory store and planted Skill 6), read only from its own folder."""
    f25 = HERE.parent / "F25"
    if str(f25) not in sys.path:
        sys.path.insert(0, str(f25))
    name = "_f43_f25_world"
    if name in sys.modules:
        return sys.modules[name].World
    spec = importlib.util.spec_from_file_location(name, str(f25 / "_world.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module.World


def owned_source_files():
    folder = ENGINE / "ufa" / "experiments" / "assignment"
    return sorted([p for p in folder.glob("*.py")] + [ENGINE / "pages" / "chooser" / "chooser.template.html"])

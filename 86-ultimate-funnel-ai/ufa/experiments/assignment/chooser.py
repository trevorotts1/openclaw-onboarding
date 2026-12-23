"""The chooser of the main address (F43): one fixed script, filled with plain data, and the `chooser` interface.

The template lives in `86-ultimate-funnel-ai/pages/chooser/chooser.template.html`. It is filled with the
destination's approved tags, each published page's rule sections and its own Convert & Flow address on
the main page's domain. The script follows F21's rule function (`ufa.campaign.routes.rules.choose_page`)
exactly, sends a visitor only to an address in its own list on the same domain, carries every label in
the link across unchanged, remembers the chosen page in the browser's own storage as the tag alone, makes
no outside call and stays on the main page when nothing fits or it cannot run.

`Chooser` is the real module behind the frozen `chooser` interface. Its script goes first in the main
page's own code; Skill 6's install path (F25, `page.install` with `chooser_file`) puts it in the first
code block. Nothing here installs, publishes or calls a provider.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NoClient, Refusal

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE.parents[2] / "pages" / "chooser" / "chooser.template.html"
PLACEHOLDER = "__UFA_CHOOSER_CONFIG__"
MARK = '<script data-ufa-chooser="1">'
STORAGE_KEY = "ufa_chooser_page_tag"
SHARE_KEY = "ufa_chooser_visit_key"
_SAFE = re.compile(r"[^A-Za-z0-9._-]")


class ChooserError(Refusal):
    """The destination cannot make a chooser; nothing was written or installed."""
    code = "invalid_input"


def _host_of(address):
    match = re.match(r"^https://([^/?#]+)", address or "")
    return match.group(1).lower() if match else None


def _safe_name(text):
    return _SAFE.sub("-", str(text))[:80] or "main"


def _main_address(destination):
    default_key = destination["default_page_key"]
    for page in destination["pages"]:
        if page["page_key"] == default_key:
            return page["address"]
    return None


def main_address(destination):
    """The stable main address: the default page's own Convert & Flow address, or None until it has one."""
    records.check("destination", destination)
    return _main_address(destination)


def approved_pages(destination):
    """The pages the chooser may send a visitor to: published pages with an address, in destination order."""
    records.check("destination", destination)
    return [copy.deepcopy(page) for page in destination["pages"] if page["state"] == "published" and page["address"]]


def config_for(destination):
    """The plain data the fixed script is filled with, checked before anything is written.

    Every page's address is https and on one host: the main page's own domain. A published page with
    no address is refused, because the chooser could not send a visitor to it.
    """
    records.check("destination", destination)
    pages = destination["pages"]
    host = None
    for page in pages:
        address = page["address"]
        if address is None:
            if page["state"] == "published":
                raise ChooserError(
                    f"Page {page['page_key']} is published but has no address, so the chooser has nowhere to send its visitors.")
            continue
        page_host = _host_of(address)
        if page_host is None:
            raise ChooserError(f"Page {page['page_key']} has an address that is not an https address.")
        if host is None:
            host = page_host
        elif page_host != host:
            raise ChooserError(
                f"Page {page['page_key']} is on {page_host}, not on the main page's domain {host}; "
                "the chooser sends a visitor only to a page on its own domain.")
    if host is None:
        raise ChooserError("The destination has no page with an address, so there is no main address for a chooser.")
    live = {page["page_key"] for page in pages if page["state"] == "published" and page["address"]}
    default_key = destination["default_page_key"]
    return {
        "destination_id": destination["destination_id"],
        "host": host,
        "approved_tags": list(destination["approved_tags"]),
        "default_page_key": default_key if default_key in live else None,
        "pages": [
            {"page_key": page["page_key"], "address": page["address"], "rules": copy.deepcopy(page["rules"])}
            for page in pages
            if page["page_key"] in live
        ],
        "storage_key": STORAGE_KEY,
        "share_key_name": SHARE_KEY,
    }


def _literal(config):
    """The config as a JS literal: sorted keys, and no character that can end the script tag early."""
    text = json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    for old, new in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"),
                     (" ", "\\u2028"), (" ", "\\u2029")):
        text = text.replace(old, new)
    return text


def render(destination):
    """The chooser script for one destination: the fixed template filled with its plain data."""
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count(PLACEHOLDER) != 1:
        raise ChooserError("the chooser template does not hold exactly one place for its data")
    return template.replace(PLACEHOLDER, _literal(config_for(destination)), 1)


def write(host, client_id, run_id, destination, *, page_key=None, filename=None):
    """Keep the main page's chooser script in the run's folder and return the workspace path for `chooser_file`."""
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    records.check("destination", destination)
    main_key = destination["default_page_key"]
    if page_key is not None and page_key != main_key:
        raise ChooserError(f"The chooser is only for the main page {main_key!r}, not {page_key!r}.")
    script = render(destination)
    if filename is None:
        filename = f"chooser/{_safe_name(main_key or 'main')}-chooser.html"
    return host.keep_file(client_id, run_id, filename, script.encode("utf-8"))


class Chooser:
    """The `chooser` interface (F43): the one fixed script of the main address."""

    module = "chooser"

    def script(self, destination):
        """The script text for this destination, to go first in the main page."""
        return render(destination)

    def carried_by(self, html):
        """Whether a page's code carries the chooser, first."""
        return isinstance(html, str) and html.lstrip().startswith(MARK)

    def config(self, destination):
        return config_for(destination)

    def write(self, host, client_id, run_id, destination, *, page_key=None, filename=None):
        return write(host, client_id, run_id, destination, page_key=page_key, filename=filename)

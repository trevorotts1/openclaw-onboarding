"""The pictures of a page this engine placed and did not make (F80-A5).

The address the destination holds is opened as a visitor would open it, with Skill 6's own browser and no sign-in.
Nothing is sent or changed. The pictures get a record of their own, never a page_revision: that would say the engine
made the page. A page that does not open is named in the Result with its reason; it never makes the command fail.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from ufa.core.contracts import records
from .bridge import Skill6CallError, clip
from .guards import safe_name

KIND = "placed_picture"  # record_id: <run>:<page key>; body: page_key, address, taken_at, pictures
# A Preview link starts on the first three hosts and is sent on to the last one (06-ghl-install-pages/SKILL.md).
CONVERT_AND_FLOW = tuple(f"https://{host}{path}" for path in ("/preview/", "/v2/preview/") for host in (
    "app.convertandflow.com", "link.convertandflow.com", "app.gohighlevel.com", "sites.leadconnectorhq.com"))
NOT_OURS = "its address is not on the company's own page domain or a Convert & Flow page address"


def places(domain):
    """What a page's address may start with: the company's own stored domain, with and without www, or Convert & Flow's pages."""
    bare = (domain or "").lower().removeprefix("www.")
    return [*((f"https://{bare}/", f"https://www.{bare}/") if bare else ()), *CONVERT_AND_FLOW]


def take(skill06, command, at):
    store = skill06.store
    try:
        ctx = skill06._context(command)
    except Skill6CallError as exc:
        return records.result_for(command, exc.state, clip(exc.message), at, failure_code=exc.failure_code,
                                  retry=exc.retry, recovery_action=clip(exc.recovery))
    destination = store.get(ctx.client_id, "destination", command["inputs"]["destination_id"])
    if not destination or destination["run_id"] != ctx.run_id:
        return records.result_for(command, "refused", "There is no such destination in this campaign.", at,
                                  failure_code="missing_prerequisite", recovery_action="Save the destination first.")
    allowed = places(store.get(ctx.client_id, "binding", command["binding_id"])["domain"])
    taken, not_opened = [], []
    for page in destination["pages"]:
        key, address = page["page_key"], page["address"]
        made = any(store.get(ctx.client_id, "page_revision", f"{ctx.run_id}:{key}:{v['version']}") for v in page["versions"])
        if made or not address:
            continue
        parts = urlsplit(address)
        opens = parts._replace(netloc=parts.netloc.lower(), path=parts.path or "/").geturl()
        try:
            if not opens.startswith(tuple(allowed)):
                raise Skill6CallError("refused", NOT_OURS)
            taken.append(_keep(skill06, ctx, command, key, address, opens, allowed))
        except Skill6CallError as exc:
            not_opened.append({"page_key": key, "reason": clip(exc.message)})
    said = [f"Pictures taken: {', '.join(page['page_key'] for page in taken) or 'none'}."]
    said += [f"Not opened: {', '.join(page['page_key'] for page in not_opened)}."] if not_opened else []
    return records.result_for(command, "done", clip(" ".join(said)), at, details={"taken": taken, "not_opened": not_opened})


def _keep(skill06, ctx, command, key, address, opens, allowed):
    record_id = f"{ctx.run_id}:{key}"
    before = skill06.store.get(ctx.client_id, KIND, record_id)
    revision = before["revision"] + 1 if before else 1
    with tempfile.TemporaryDirectory(dir=ctx.run_folder) as folder:
        shots = skill06.bridge.visit(ctx.client_id, ctx.run_id, opens, allowed, folder)
        pictures = [{"view": view, "file": skill06.host.keep_file(
            ctx.client_id, ctx.run_id, f"placed/{safe_name(key)}-r{revision}-{width}.png", Path(shots[view]).read_bytes())}
            for view, width in (("phone", 390), ("desktop", 1440))]
    body = {"page_key": key, "address": address, "taken_at": records.time_text(skill06.now()), "pictures": pictures}
    skill06._record(ctx, command, KIND, record_id, revision, body)
    return body

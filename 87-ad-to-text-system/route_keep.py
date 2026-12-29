"""Renew one campaign's route entry, only while Command Center still has that campaign live.

The receiver drops an entry 23 hours after it is stamped. Run this every hour, on the box that runs
Command Center and the receiver (see SERVICES.md):

  python3 -B route_keep.py RECEIVER_SETTINGS.json COMMAND_CENTER_DB CAMPAIGN_ID

Exit 0 renewed. Exit 1 not renewed and nothing written: disabled, not-live or changed.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time

from ghl_ingress import live_routes
from isolation import private, scope
from provider_feed import parse, private_file, require

HOLD = 23 * 3600
SPACE = re.compile(r"[ \t\r\n]*")


def live(board, campaign, revision):
    """The rows Command Center needs before it lets a text be claimed. Pause and stop clear `live` at once."""
    who = scope(os.environ)
    uri = Path(board).resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        row = db.execute("""SELECT r.id,r.job,r.bindings FROM ats_campaign c JOIN ats_run r
            ON c.live=r.id AND r.campaign=c.id AND r.status IN ('Published','Verified')
            WHERE c.id=? AND c.company=? AND c.location=? AND c.workspace=?""",
                         (campaign, who["companyId"], who["locationId"], who["workspaceId"])).fetchone()
        if not row:
            return False
        run, job, bindings = row[0], json.loads(row[1]), json.loads(row[2])
        # Same name as gateKey(run, 'deployment-open') in Command Center's jobs.ts.
        cycle = job.get("command") == "install" and job.get("adoptionCycle")
        gate = "gate:" + (bindings.get("transferId") or "") + (":" + cycle if cycle else "") + ":deployment-open"
        opened = db.execute("SELECT 1 FROM ats_events WHERE runId=? AND eventId=?", (run, gate)).fetchone()
        return job.get("revision") == revision and opened is not None


def members(text, at):
    """(key or index, start, end) of each value in the object or array opening at text[at]. Text is valid JSON."""
    decode = json.JSONDecoder().raw_decode
    keyed, index = text[at] == "{", 0
    at = SPACE.match(text, at + 1).end()
    while text[at] not in "]}":
        key = index
        if keyed:
            key, at = decode(text, at)
            at = SPACE.match(text, SPACE.match(text, at).end() + 1).end()  # past the colon
        end = decode(text, at)[1]
        yield key, at, end
        at = SPACE.match(text, end).end()
        if text[at] == ",":
            at = SPACE.match(text, at + 1).end()
        index += 1


def stamped(text, index, values):
    """The same file text with only these values of campaigns[index] replaced."""
    top = {key: start for key, start, _ in members(text, SPACE.match(text).end())}
    entry = list(members(text, top["campaigns"]))[index][1]
    spans = {key: (start, end) for key, start, end in members(text, entry)}
    for key in sorted(values, key=lambda name: spans[name][0], reverse=True):
        start, end = spans[key]
        text = text[:start] + str(values[key]) + text[end:]
    return text


def renew(board, campaign):
    path = private(os.environ["AD_TO_TEXT_GHL_ROUTES"])
    before = path.read_bytes()
    text = before.decode("utf-8")
    entries = [(i, r) for i, r in enumerate(parse(text)["campaigns"]) if r.get("campaignId") == campaign]
    require(len(entries) == 1)
    index, entry = entries[0]
    if entry["enabled"] is not True:
        return "disabled"
    if not live(board, campaign, entry["revision"]):
        return "not-live"
    now = int(time.time())
    after = stamped(text, index, {"observedAt": now, "expiresAt": now + HOLD}).encode("utf-8")
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".route-")  # mode 0600
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(after)
            out.flush()
            os.fsync(out.fileno())
        # The receiver's own check, before it sees the file: one bad entry stops every route.
        os.environ["AD_TO_TEXT_GHL_ROUTES"] = temp
        try:
            require(any(r["campaignId"] == campaign for r in live_routes()))
        finally:
            os.environ["AD_TO_TEXT_GHL_ROUTES"] = str(path)
        # shortcut: a hand edit between this read and the replace is lost; share a lock if the file gets
        # a second automatic writer.
        if path.read_bytes() != before:
            return "changed"
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)
    return "renewed"


def main(argv):
    if len(argv) != 3:
        raise SystemExit(__doc__)
    settings, board, campaign = argv
    os.environ.update(private_file(settings))
    result = renew(board, campaign)
    print("route-keep:", result)
    return 0 if result == "renewed" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""F116 - moving a company's campaigns between the box and the app.

One move file carries every campaign of one company with a digest: the F64
`move-file` shape (version 1, from, to, company_id, exported_at, campaigns and
the lowercase SHA-256 hex of the canonical JSON without `digest`).

A move runs in three steps, so two writers never meet:

    1. `export_move` on the source side checks that no campaign has an active
       job, locks every campaign with a `moving` stamp carrying the file's
       digest and exported_at, and returns the one move file.
    2. `import_move` on the destination checks the file, stores the campaigns
       unchanged and stamps them `moved` to the destination, all in one
       transaction. From that commit the destination is the one authority.
    3. `finish_move` on the source stamps them `moved` to the destination.

A cut after step 1 leaves the source locked and the only holder of the
campaigns; a cut after step 2 leaves the destination the one side that may
write. Running the same three steps again finishes the move, and the reverse
move is the same three steps with the sides swapped. A move that is still
`moving` on both sides may be cancelled with `cancel_move` while the other
side has not imported it.

The app cannot reach the box, so the move back is asked for by the box: it takes
the app's file, which locks nothing, and `hand_over` gives the campaigns up in one
transaction. Until that commits the app writes as before; the box writes only after it.

A side that a campaign left still reads it but refuses every write through
this module with the plain reason, for example: "This campaign moved to the
app. The box no longer writes it." The dispatcher and the scheduler take the
same guard as `move=Move(store, side=...)` so no other engine writer can write
a campaign that has left.
"""
from __future__ import annotations

import copy
import hashlib
from datetime import datetime, timezone

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NoClient, Refusal

SIDES = ("box", "app")
VERSION = 1
STAMP_KIND = "campaign_move"
COMPANY_MARK = "company:all-campaigns"  # the stamp that also stops a new campaign on the side the company left
STAMP_KEYS = ("state", "from", "to", "digest", "exported_at", "at")
ACTIVE_JOB_STATES = ("queued", "running", "waiting")
MOVE_KEYS = ("version", "from", "to", "company_id", "exported_at", "campaigns", "digest")


def _utcnow():
    return datetime.now(timezone.utc)


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _keeps(ref, value):
    return not validate.problems(value, {"$ref": ref}, "common.json")


def _side_words(side):
    return "the app" if side == "app" else "the box"


def _here_words(side):
    return "The app" if side == "app" else "The box"


def move_digest(move_file):
    """Lowercase SHA-256 hex of the canonical JSON of the move file without its digest."""
    payload = {key: move_file[key] for key in MOVE_KEYS if key != "digest"}
    return hashlib.sha256(records.canonical(payload).encode("utf-8")).hexdigest()


def check_move_file(move_file):
    """The checked copy of one F64 move file, or Refusal with the plain reason."""
    if not isinstance(move_file, dict):
        raise Refusal("A move file is an object.")
    missing = [key for key in MOVE_KEYS if key not in move_file]
    extra = sorted(key for key in move_file if key not in MOVE_KEYS)
    if missing or extra:
        parts = []
        if missing:
            parts.append("missing " + ", ".join(missing))
        if extra:
            parts.append("unknown " + ", ".join(extra))
        raise Refusal("A move file has the wrong fields: " + "; ".join(parts) + ".")
    if isinstance(move_file["version"], bool) or move_file["version"] != VERSION:
        raise Refusal("A move file is version 1.")
    start, end = move_file["from"], move_file["to"]
    if start not in SIDES or end not in SIDES or start == end:
        raise Refusal("A move file names the two different sides: box and app.")
    if not _keeps("#/$defs/id", move_file["company_id"]):
        raise Refusal("A move file names one company id.")
    if not _keeps("#/$defs/time", move_file["exported_at"]):
        raise Refusal("exported_at is UTC time YYYY-MM-DDTHH:MM:SSZ.")
    if not isinstance(move_file["campaigns"], list):
        raise Refusal("campaigns is a list of campaign records.")
    seen = set()
    for entry in move_file["campaigns"]:
        try:
            campaign = records.check("campaign", entry)
        except records.ContractError as exc:
            raise Refusal(f"A campaign in the move file does not keep its contract: {exc}") from None
        if campaign["client_id"] != move_file["company_id"]:
            raise Refusal("Every campaign in a move file belongs to the file's company.")
        if campaign["run_id"] in seen:
            raise Refusal(f"The move file names campaign {campaign['run_id']} twice.")
        seen.add(campaign["run_id"])
    if not _keeps("#/$defs/sha256", move_file["digest"]):
        raise Refusal("A move file's digest is a lowercase SHA-256 hex digest.")
    if move_digest(move_file) != move_file["digest"]:
        raise Refusal("The move file's digest does not match its records; it was changed on the way.")
    return copy.deepcopy(move_file)


def _stamp_valid(body):
    return (isinstance(body, dict) and set(body) == set(STAMP_KEYS)
            and body["state"] in ("moving", "moved") and body["from"] in SIDES and body["to"] in SIDES
            and _keeps("#/$defs/sha256", body["digest"]) and _keeps("#/$defs/time", body["exported_at"])
            and _keeps("#/$defs/time", body["at"]))


class Move:
    """One side's move engine (F116). `side` is box or app; `now` returns the present UTC time."""

    SIDES = SIDES
    STAMP_KIND = STAMP_KIND

    def __init__(self, store, *, side, now=None):
        if side not in SIDES:
            raise Refusal(f"A side is the box or the app, not {side!r}.")
        self.store, self.side, self.now = store, side, now or _utcnow

    # ---- reads ----------------------------------------------------------------------------------------
    def _at(self):
        return records.time_text(self.now())

    def _stamp_record(self, client_id, run_id):
        return self.store.get(client_id, STAMP_KIND, run_id)

    def stamp(self, client_id, run_id):
        """The move stamp of one campaign as plain fields, or None."""
        _named(client_id)
        record = self._stamp_record(client_id, run_id)
        return copy.deepcopy(record["body"]) if record else None

    def get_campaign(self, client_id, run_id):
        """Read a campaign. The side a campaign left may read it and never writes it."""
        _named(client_id)
        return self.store.get(client_id, "campaign", run_id)

    def campaigns(self, client_id):
        """Every campaign of the company, one per run, in run_id order."""
        _named(client_id)
        return sorted(self.store.find(client_id, "campaign"), key=lambda item: item["run_id"])

    def require_writable(self, client_id, run_id):
        """Refuse a write with the plain reason when this side no longer writes the campaign."""
        _named(client_id)
        record = self._stamp_record(client_id, run_id) or self._stamp_record(client_id, COMPANY_MARK)
        if record is None:
            return
        body = record["body"]
        if not _stamp_valid(body):
            raise Refusal(f"This campaign's move stamp is not readable. The {self.side} no longer writes it.")
        if body["state"] == "moved" and body["to"] == self.side:
            return
        verb = "moved to" if body["state"] == "moved" else "is moving to"
        raise Refusal(f"This campaign {verb} {_side_words(body['to'])}. {_here_words(self.side)} no longer writes it.")

    def is_writable(self, client_id, run_id):
        """True only when this side holds the campaign and may write it."""
        _named(client_id)
        if self.get_campaign(client_id, run_id) is None:
            return False
        try:
            self.require_writable(client_id, run_id)
        except Refusal:
            return False
        return True

    # ---- guarded writes: the side a campaign left refuses every one ----------------------------------
    def save_campaign(self, campaign):
        checked = records.check("campaign", campaign)
        self.require_writable(checked["client_id"], checked["run_id"])
        return self.store.put("campaign", checked)

    def add_job(self, job):
        checked = records.check("job", job)
        self.require_writable(checked["client_id"], checked["run_id"])
        return self.store.add_job(checked)

    def stop_jobs(self, client_id, run_id, *, doer=None):
        _named(client_id)
        self.require_writable(client_id, run_id)
        return self.store.stop_jobs(client_id, run_id, doer=doer)

    def begin_command(self, command):
        checked = records.check("command", command)
        self.require_writable(checked["client_id"], checked["run_id"])
        return self.store.begin_command(checked)

    def emit(self, event):
        records.check(records.event_kind(event), event)
        self.require_writable(event["client_id"], event["run_id"])
        return self.store.emit(event)

    # ---- move file and stamps -------------------------------------------------------------------------
    def _build_file(self, client_id, to, campaigns, exported_at):
        move_file = {"version": VERSION, "from": self.side, "to": to, "company_id": client_id,
                     "exported_at": exported_at, "campaigns": copy.deepcopy(campaigns)}
        move_file["digest"] = move_digest(move_file)
        return check_move_file(move_file)

    def _stamp_body(self, state, from_side, to_side, digest, exported_at, at):
        return {"state": state, "from": from_side, "to": to_side, "digest": digest,
                "exported_at": exported_at, "at": at}

    def _put_stamp(self, campaign, body, prior):
        record = records.new("stored_record", **{key: campaign[key] for key in records.SCOPE},
                             kind=STAMP_KIND, record_id=campaign["run_id"],
                             revision=(prior["revision"] + 1 if prior else 1), body=body)
        return self.store.put(STAMP_KIND, record)

    def mark_company(self, state, move_file, to=None):
        """Stamp the whole company: a campaign with no stamp of its own, or not made yet, follows this one."""
        client_id = move_file["company_id"]
        prior = self._stamp_record(client_id, COMPANY_MARK)
        body = self._stamp_body(state, move_file["from"], to or move_file["to"], move_file["digest"],
                                move_file["exported_at"], self._at())
        self.store.put(STAMP_KIND, records.new(
            "stored_record", client_id=client_id, workspace_id=client_id, location_id="not-connected", run_id=None,
            kind=STAMP_KIND, record_id=COMPANY_MARK, revision=(prior["revision"] + 1 if prior else 1), body=body))

    def _read_stamp(self, client_id, run_id):
        record = self._stamp_record(client_id, run_id)
        if record is None:
            return None, None
        body = record["body"]
        if not _stamp_valid(body):
            raise Refusal(f"The move stamp of campaign {run_id} is not readable.")
        return record, body

    def _busy_jobs(self, client_id, campaigns):
        for campaign in campaigns:
            for job in self.store.jobs(client_id, campaign["run_id"]):
                if job["state"] in ACTIVE_JOB_STATES:
                    return campaign["run_id"], job
        return None

    def _lock_source(self, client_id, to, move_file, campaigns):
        """Write the moving stamps; the caller holds the one transaction."""
        exported_at, digest = move_file["exported_at"], move_file["digest"]
        for campaign in campaigns:
            record = self.store.get(client_id, STAMP_KIND, campaign["run_id"])
            body = record["body"] if record else None
            if (body and body.get("state") == "moving" and body.get("from") == self.side
                    and body.get("to") == to and body.get("digest") == digest
                    and body.get("exported_at") == exported_at):
                continue
            new_body = self._stamp_body("moving", self.side, to, digest, exported_at, self._at())
            self._put_stamp(campaign, new_body, record)

    # ---- the three steps ------------------------------------------------------------------------------
    def export_move(self, client_id, to):
        """Lock this side's campaigns and return the one move file for the other side."""
        _named(client_id)
        if to not in SIDES or to == self.side:
            raise Refusal("A campaign moves to the other side, box or app.")
        with self.store.transaction(client_id):
            campaigns = self.campaigns(client_id)
            bodies = [self._read_stamp(client_id, campaign["run_id"])[1] for campaign in campaigns]
            for campaign, body in zip(campaigns, bodies):
                if body is None:
                    continue
                if body["state"] == "moving" and (body["from"] != self.side or body["to"] != to):
                    raise Refusal(f"Campaign {campaign['run_id']} is already moving from {_side_words(body['from'])} "
                                  f"to {_side_words(body['to'])}. Finish that move first.")
                if body["state"] == "moved" and body["to"] != self.side and body["to"] != to:
                    raise Refusal(f"Campaign {campaign['run_id']} moved to {_side_words(body['to'])}; "
                                  "this side cannot move it.")
            moving = [body for body in bodies if body and body["state"] == "moving"]
            if moving:
                exported = {body["exported_at"] for body in moving}
                digests = {body["digest"] for body in moving}
                if len(exported) != 1 or len(digests) != 1:
                    raise Refusal("The move stamps of these campaigns disagree. Nothing was changed.")
                exported_at, stored_digest = next(iter(exported)), next(iter(digests))
                move_file = self._build_file(client_id, to, campaigns, exported_at)
                if move_file["digest"] != stored_digest:
                    raise Refusal("The campaigns changed while the move was in progress. Nothing was changed; "
                                  "run the move again.")
                self._lock_source(client_id, to, move_file, campaigns)
                return move_file
            completed = bool(campaigns) and all(body and body["state"] == "moved" and body["to"] == to
                                                for body in bodies)
            if completed:
                exported = {body["exported_at"] for body in bodies}
                digests = {body["digest"] for body in bodies}
                if len(exported) != 1 or len(digests) != 1:
                    raise Refusal("The move stamps of these campaigns disagree. Nothing was changed.")
                exported_at, stored_digest = next(iter(exported)), next(iter(digests))
                move_file = self._build_file(client_id, to, campaigns, exported_at)
                if move_file["digest"] != stored_digest:
                    raise Refusal(f"These campaigns moved to {_side_words(to)}. "
                                  f"{_here_words(self.side)} no longer writes them.")
                return move_file
            busy = self._busy_jobs(client_id, campaigns)
            if busy is not None:
                run_id, job = busy
                raise Refusal(f"Campaign {run_id} has a job running ({job['job_id']}, {job['state']}). "
                              "Wait for the job to end or stop it before moving.")
            move_file = self._build_file(client_id, to, campaigns, self._at())
            self._lock_source(client_id, to, move_file, campaigns)
            return move_file

    def cancel_move(self, client_id, to, other_imported=None):
        """Release this side's `moving` stamps when the other side has not imported the move.

        `other_imported(client_id, run_ids, digest)` is the caller-supplied function that gives the other
        side's answer: True when it has already imported this move. Every campaign must carry a `moving`
        stamp from this side to `to`; a stamp already `moved` to another side refuses the cancel. After a
        cancel this side writes again and a fresh export starts a new move.
        """
        _named(client_id)
        if to not in SIDES or to == self.side:
            raise Refusal("A campaign moves to the other side, box or app.")
        if not callable(other_imported):
            raise Refusal("Cancelling a move needs the other side's answer first.")
        with self.store.transaction(client_id):
            campaigns = self.campaigns(client_id)
            if not campaigns:
                raise Refusal("There is no campaign to cancel a move for.")
            stamps = []
            for campaign in campaigns:
                record, body = self._read_stamp(client_id, campaign["run_id"])
                if record is None:
                    raise Refusal(f"Campaign {campaign['run_id']} is not moving.")
                if body["state"] == "moved" and body["to"] != self.side:
                    raise Refusal(f"Campaign {campaign['run_id']} moved to {_side_words(body['to'])}; "
                                  "its move cannot be cancelled.")
                if body["state"] != "moving" or body["from"] != self.side or body["to"] != to:
                    raise Refusal(f"Campaign {campaign['run_id']} is not moving from {_side_words(self.side)} "
                                  f"to {_side_words(to)}; there is nothing to cancel.")
                stamps.append((campaign, record, body))
            digests = {body["digest"] for _, _, body in stamps}
            exported = {body["exported_at"] for _, _, body in stamps}
            if len(digests) != 1 or len(exported) != 1:
                raise Refusal("The move stamps of these campaigns disagree. Nothing was changed.")
            digest = next(iter(digests))
            run_ids = [campaign["run_id"] for campaign in campaigns]
            if other_imported(client_id, run_ids, digest):
                raise Refusal(f"{_here_words(to)} already imported this move. Finish it there; "
                              f"the {self.side} cannot cancel it.")
            at = self._at()
            for campaign, record, body in stamps:
                new_body = self._stamp_body("moved", body["from"], self.side, body["digest"], body["exported_at"], at)
                self._put_stamp(campaign, new_body, record)
        return {"state": "cancelled", "from": self.side, "to": to, "company_id": client_id, "digest": digest,
                "run_ids": run_ids, "cancelled": len(stamps),
                "message": f"Cancelled the move of {len(stamps)} campaign(s) to the {to}; "
                           f"the {self.side} writes them again."}

    def _store_campaign(self, client_id, campaign):
        """Store a carried campaign unchanged, filling F04's missing earlier revisions when it has none."""
        current = self.store.get(client_id, "campaign", campaign["run_id"])
        start = current["revision"] if current else 0
        if start > campaign["revision"]:
            raise Refusal(f"The {self.side} has campaign {campaign['run_id']} at revision {start}; "
                          "nothing was overwritten.")
        # shortcut: F04 numbers revisions from 1 with no gaps; earlier missing revisions carry the same
        # fields so the latest record stays exact. Replace when a move file carries full campaign history.
        for number in range(start + 1, campaign["revision"]):
            self.store.put("campaign", dict(campaign, revision=number))
        self.store.put("campaign", campaign)

    def _check_import_stamp(self, client_id, campaign):
        record, body = self._read_stamp(client_id, campaign["run_id"])
        if record is None:
            return
        if body["state"] == "moving":
            raise Refusal(f"Campaign {campaign['run_id']} is already moving. Finish that move first.")
        if body["to"] == self.side:
            existing = self.store.get(client_id, "campaign", campaign["run_id"])
            if existing is not None and existing != campaign:
                raise Refusal(f"The {self.side} already has campaign {campaign['run_id']} with other content; "
                              "nothing was overwritten.")

    def import_move(self, move_file):
        """Store one move file's campaigns unchanged and stamp them moved to this side, in one transaction."""
        move_file = check_move_file(move_file)
        client_id = _named(move_file["company_id"])
        if move_file["to"] != self.side:
            raise Refusal(f"This move goes from {_side_words(move_file['from'])} to {_side_words(move_file['to'])}; "
                          f"the {self.side} cannot import it.")
        campaigns = move_file["campaigns"]
        for campaign in campaigns:
            self._check_import_stamp(client_id, campaign)
        at = self._at()
        imported = already = 0
        with self.store.transaction(client_id):
            for campaign in campaigns:
                self._store_campaign(client_id, campaign)
                record = self.store.get(client_id, STAMP_KIND, campaign["run_id"])
                body = record["body"] if record else None
                if (body and body.get("state") == "moved" and body.get("from") == move_file["from"]
                        and body.get("to") == self.side and body.get("digest") == move_file["digest"]
                        and body.get("exported_at") == move_file["exported_at"]):
                    already += 1
                    continue
                new_body = self._stamp_body("moved", move_file["from"], self.side, move_file["digest"],
                                            move_file["exported_at"], at)
                self._put_stamp(campaign, new_body, record)
                imported += 1
            if (imported or not campaigns) and self._stamp_record(client_id, COMPANY_MARK):  # the company came back
                self.mark_company("moved", move_file)
        return {"state": "done", "from": move_file["from"], "to": self.side, "company_id": client_id,
                "digest": move_file["digest"], "run_ids": [campaign["run_id"] for campaign in campaigns],
                "imported": imported, "already": already, "moved_to": self.side,
                "message": f"Imported {len(campaigns)} campaign(s) to the {self.side}; {already} were already there."}

    def hand_over(self, move_file):
        """Give up the campaigns of a file the other side holds: in one transaction this side stops writing them.

        Refused, with nothing changed, when a campaign has changed or was started since the file was made, or
        has a job running. A company already handed over answers done again."""
        move_file = check_move_file(move_file)
        client_id, to = _named(move_file["company_id"]), move_file["to"]
        if move_file["from"] != self.side:
            raise Refusal(f"This move starts on {_side_words(move_file['from'])}; the {self.side} cannot hand it over.")
        with self.store.transaction(client_id):
            campaigns = self.campaigns(client_id)
            if campaigns != sorted(move_file["campaigns"], key=lambda item: item["run_id"]):
                raise Refusal("The campaigns changed since the move file was made. Nothing was changed; run the move again.")
            mark = self.stamp(client_id, COMPANY_MARK)
            if not (mark and mark["state"] == "moved" and mark["to"] == to):
                busy = self._busy_jobs(client_id, campaigns)
                if busy is not None:
                    raise Refusal(f"Campaign {busy[0]} has a job running ({busy[1]['job_id']}, {busy[1]['state']}). "
                                  "Wait for the job to end or stop it before moving.")
                self._lock_source(client_id, to, move_file, campaigns)
                self.finish_move(move_file)
                self.mark_company("moved", move_file)

    def finish_move(self, move_file):
        """Stamp the source's campaigns moved to the destination after the import committed."""
        move_file = check_move_file(move_file)
        client_id = _named(move_file["company_id"])
        if move_file["from"] != self.side:
            raise Refusal(f"This move started on the {move_file['from']}; the {self.side} cannot finish it.")
        campaigns = move_file["campaigns"]
        at = self._at()
        finished = already = 0
        with self.store.transaction(client_id):
            for campaign in campaigns:
                record, body = self._read_stamp(client_id, campaign["run_id"])
                if record is None:
                    raise Refusal(f"This move was not started on the {self.side}: "
                                  f"campaign {campaign['run_id']} has no move stamp.")
                if (body["from"] != move_file["from"] or body["to"] != move_file["to"]
                        or body["digest"] != move_file["digest"]
                        or body["exported_at"] != move_file["exported_at"]):
                    raise Refusal(f"The move stamp of campaign {campaign['run_id']} is for another move.")
                if body["state"] == "moved":
                    already += 1
                    continue
                new_body = self._stamp_body("moved", self.side, move_file["to"], move_file["digest"],
                                            move_file["exported_at"], at)
                self._put_stamp(campaign, new_body, record)
                finished += 1
        return {"state": "done", "from": self.side, "to": move_file["to"], "company_id": client_id,
                "digest": move_file["digest"], "run_ids": [campaign["run_id"] for campaign in campaigns],
                "finished": finished, "already": already, "moved_to": self.side,
                "message": f"Finished the move of {len(campaigns)} campaign(s) to the {move_file['to']}."}

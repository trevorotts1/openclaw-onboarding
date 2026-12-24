"""F26 — Skill 44 automation handoff: the `skill44` module of actions.json.

It links Skill 71's `handoff/automation-handoff.json` (and Skill 6's `routing/skill44-handoff.json`)
to Skill 44 for a campaign and records the receipt. Every call to Skill 44's `caf` command line and
to Skill 50's entry goes through the host interface (F01); every write or switch-on checks the
owner's authority (F03) again at the moment it acts; every start of P5 asks the full-funnel gate
(F08); every record carries the client's id and is checked by `records`.

The six actions of `skill44` in the frozen actions.json: records.read, records.write,
follow_up.write, follow_up.draft, follow_up.turn_on, follow_up.restore.

Failure path: a refusal or failure is a checked Result (`records.result_for`) with its
`failure_code` and `recovery_action`; a child that never answers is `unknown`; a Command that
breaks its contract raises `records.ContractError` before anything is done.
"""
from __future__ import annotations

import json
import os
from typing import Any, Optional

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NotAuthorized, NotAvailable, Refusal

from . import handoff
from .caf import (ChildOutcome, Caf, READ_SETTINGS, WORKFLOW_SETTINGS, WRITE_SETTINGS,
                  contact_record, rows_of, safe_line, visible_words)
from .wiring import WiringMixin

MODULE = "skill44"
P5_STEP = "P5"

LEGAL_ACTIONS = ("records.read", "records.write", "follow_up.write", "follow_up.draft",
                 "follow_up.turn_on", "follow_up.restore")
APPROVAL_KINDS = {"records.write": "automation_write", "follow_up.draft": "automation_write",
                  "follow_up.turn_on": "publish", "follow_up.restore": "automation_write"}
CONTACT_FIELDS = {"email": ("--email", "email"), "phone": ("--phone", "phone"),
                  "first_name": ("--first-name", "firstName"), "last_name": ("--last-name", "lastName"),
                  "company": ("--company", "companyName")}
DEFAULT_READ_LIMIT = 20


def _limit(value: Any, default: int = DEFAULT_READ_LIMIT) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return min(value, 100)
    return default


def _total_of(data: Any) -> Optional[int]:
    if isinstance(data, dict):
        for key in ("total", "count"):
            if isinstance(data.get(key), int) and not isinstance(data.get(key), bool):
                return data[key]
        meta = data.get("meta")
        if isinstance(meta, dict) and isinstance(meta.get("total"), int):
            return meta["total"]
    return None


class Skill44Adapter(WiringMixin):
    """The `skill44` module (interfaces.Module): handle(command) -> checked Result."""

    module = MODULE

    def __init__(self, *, host: Any, store: Any, authority: Any, work_orders: Any,
                 full_funnel_gate: Any, now: Any, timeout_seconds: int = 600):
        self.host, self.store, self.authority = host, store, authority
        self.work_orders, self.full_funnel_gate, self.now = work_orders, full_funnel_gate, now
        self.caf = Caf(host, timeout_seconds=timeout_seconds)

    # ---- one door: every action ----------------------------------------------------------------
    def handle(self, command: dict) -> dict:
        records.check("command", command)  # ContractError before anything is begun or carried out
        action = command["action"]
        if action not in LEGAL_ACTIONS:
            return self._refused(command, "This is not something Skill 44 can do.",
                                 failure_code="unsupported", recovery_action="Ask for it in another way.")
        return getattr(self, "_" + action.replace(".", "_"))(command)

    def _at(self) -> str:
        return records.time_text(self.now())

    # ---- checked Result helpers ------------------------------------------------------------------
    def _refused(self, command, message, *, failure_code="invalid_input", retry="never",
                 recovery_action=None, details=None, **more):
        return records.result_for(command, "refused", safe_line(message) or "Refused.", self._at(),
                                  failure_code=failure_code, retry=retry,
                                  recovery_action=safe_line(recovery_action) if recovery_action else None,
                                  details=details or {}, **more)

    def _failed(self, command, message, *, failure_code="provider_refused", retry="never",
                recovery_action=None, details=None, **more):
        return records.result_for(command, "failed", safe_line(message) or "Skill 44 failed.", self._at(),
                                  failure_code=failure_code, retry=retry,
                                  recovery_action=safe_line(recovery_action) or "Read what Skill 44 says and fix it.",
                                  details=details or {}, **more)

    def _unknown(self, command, what, *, details=None):
        return records.result_for(
            command, "unknown",
            safe_line(f"Skill 44 did not answer while {what}; the outcome is not known."), self._at(),
            details=details or {})

    def _done(self, command, message, details, *, object_refs, evidence=None, observed_version=None):
        return records.result_for(command, "done", safe_line(message) or "Done.", self._at(),
                                  details=details, object_refs=list(object_refs), evidence=evidence,
                                  observed_version=observed_version)

    def _child_failed(self, command, outcome: ChildOutcome, what: str, *, code: Optional[str] = None):
        if outcome.timed_out:
            return self._unknown(command, what)
        message = outcome.error or f"Skill 44 answered with an error while {what}."
        if outcome.unavailable:
            return self._failed(command, f"Skill 44 cannot run here while {what}: {message}",
                                failure_code="unavailable",
                                recovery_action="Install the named skill and its named settings on this machine, then try again.")
        return self._failed(command, message, failure_code=code or "provider_refused",
                            recovery_action=f"Read what Skill 44 says and fix the named problem before {what} again.")

    # ---- authority, gate, host files ---------------------------------------------------------------
    @staticmethod
    def _object_ref(command: dict) -> dict:
        return {"kind": command["target"]["kind"], "id": command["target"]["id"]}

    def _not_authorized(self, command, why, *, mismatch=None, retry="after_owner", recovery=None):
        return self._refused(
            command, why or "No owner's yes covers this action now.", failure_code="not_authorized", retry=retry,
            recovery_action=recovery or "Ask the owner for a yes covering this follow-up, then send the request again.",
            details={"gate_mismatch": [mismatch]} if mismatch else None)

    def _grant(self, command: dict, kind: Optional[str] = None, *, needs: str = ""):
        """The owner's yes for this action. `needs` says why Skill 44 wants a further one, of `kind`."""
        kind = kind or APPROVAL_KINDS.get(command["action"])
        if kind is None:
            return None, None
        try:
            return records.check_shape("grant", self.authority.check(
                command, kind, self._object_ref(command))), None
        except NotAuthorized as exc:
            why = str(exc)
        except NotAvailable as exc:
            return None, self._not_read(command, exc)
        except Refusal as exc:
            why = f"Authority refused this action: {getattr(exc, 'code', 'not_authorized')}."
        if not needs:
            return None, self._not_authorized(command, why)
        return None, self._not_authorized(
            command, f"{needs} {why}", mismatch="kind",
            recovery=f"Ask the owner for a {kind} yes to {command['action']} for the same thing as well, then send "
                     "the request again naming both.")

    def _not_read(self, command, why):
        """The yes could not be read: that is not a missing yes, and the owner is not asked again."""
        return self._refused(command, str(why), failure_code="unavailable", retry="same_request",
                             recovery_action="Send the request again in a few minutes.")

    def _gate_yes(self, command: dict, grant: dict):
        """The yes as Skill 44's gate will compare it, read again now. The engine keeps Command Center's
        request id; the gate knows only the minted one, which the approvals part gives."""
        read = getattr(getattr(self.authority, "approvals", None), "read_for_write_gate", None)
        if read is None:
            return None, self._not_authorized(command, "The approval cannot be read as Skill 44's gate reads it.")
        try:
            return read(command["client_id"], command["run_id"], grant["approval_id"]), None
        except NotAvailable as exc:
            return None, self._not_read(command, exc)
        except Refusal as exc:
            return None, self._not_authorized(command, str(exc))

    def _p5_gate(self, command: dict):
        try:
            answer = self.full_funnel_gate.may_start(command["client_id"], command["run_id"], P5_STEP)
        except Exception:  # noqa: BLE001 — a gate that cannot answer refuses, nothing starts
            answer = None
        if answer is None:
            return None, self._refused(
                command, "This run is not known to the full-funnel gate, so P5 does not start.",
                failure_code="missing_prerequisite", retry="after_owner",
                recovery_action="Register the campaign with the full-funnel gate, then ask again.")
        try:
            answer = records.check_shape("gate_answer", answer)
        except records.ContractError:
            return None, self._refused(
                command, "The full-funnel gate answered in a form this module cannot read.",
                failure_code="missing_prerequisite", retry="after_owner",
                recovery_action="Fix the full-funnel gate's answer, then ask again.")
        if answer["allowed"] is not True:
            missing = "; ".join(answer["missing"]) or "a required stage is not complete"
            return answer, self._refused(
                command, f"P5 cannot start: {missing}", failure_code="missing_prerequisite",
                retry="after_owner", recovery_action=f"Complete the missing stage(s) first: {missing}",
                details={"missing": list(answer["missing"])})
        return answer, None

    def _fetch(self, client_id: str, run_id: str, path: str) -> bytes:
        try:
            return self.host.fetch_file(client_id, run_id, path)
        except NotAvailable:
            parts = str(path).split("/")
            if len(parts) >= 3 and parts[0] == "runs":
                return self.host.fetch_file(client_id, run_id, "/".join(parts[2:]))
            raise

    def _keep_json(self, client_id: str, run_id: str, rel_path: str, value: Any) -> str:
        data = (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
        return self.host.keep_file(client_id, run_id, rel_path, data)

    def _write_env(self, command: dict, gate_yes: dict, *, draft_only: bool = True) -> dict:
        return {
            "CAF_APPROVAL_ID": gate_yes["approval_id"],
            "CAF_WRITE_ACTION": gate_yes["action"],
            "CAF_OBJECT_KEY": gate_yes["object_key"],
            "CAF_PLAN_SHA256": gate_yes["plan_sha256"],
            "CAF_DRAFT_ONLY": "true" if draft_only else "false",
            "CAF_DATA_DIR": os.path.join(self.host.run_folder(command["client_id"], command["run_id"]), ".caf"),
        }

    # ---- records.read ------------------------------------------------------------------------------
    def _records_read(self, command: dict) -> dict:
        inputs = command["inputs"]
        what, filt = inputs["what"], inputs.get("filter")
        if not isinstance(filt, dict):
            return self._refused(command, "The filter must be an object.", failure_code="invalid_input",
                                 recovery_action="Send a filter object.")
        client, run = command["client_id"], command["run_id"]

        def only(allowed):
            bad = sorted(set(filt) - set(allowed))
            if bad:
                return self._refused(command, f"The {what} filter does not accept {', '.join(bad)}.",
                                     failure_code="invalid_input",
                                     recovery_action="Send only the filter fields this read understands.")
            return None

        limit = None
        if what == "contacts":
            bad = only({"contact_id", "limit", "query"})
            if bad:
                return bad
            if filt.get("contact_id"):
                args = ["contacts", "get", str(filt["contact_id"])]
            else:
                limit = _limit(filt.get("limit"))
                args = ["contacts", "list", "--limit", str(limit)]
                if filt.get("query"):
                    args += ["--query", str(filt["query"])]
        elif what == "custom_fields":
            bad = only(())
            if bad:
                return bad
            args = ["locations", "custom-fields"]
        elif what == "tags":
            bad = only(())
            if bad:
                return bad
            args = ["locations", "tags"]
        elif what == "forms":
            bad = only({"limit"})
            if bad:
                return bad
            limit = _limit(filt.get("limit"))
            args = ["forms", "list", "--limit", str(limit)]
        elif what == "form_submissions":
            bad = only({"form_id", "limit", "page"})
            if bad:
                return bad
            if not filt.get("form_id"):
                return self._refused(command, "form_submissions needs filter.form_id.",
                                     failure_code="invalid_input",
                                     recovery_action="Name the form to read submissions for.")
            limit = _limit(filt.get("limit"))
            page = filt["page"] if isinstance(filt.get("page"), int) and not isinstance(filt.get("page"), bool) else 1
            args = ["forms", "submissions", str(filt["form_id"]), "--limit", str(limit), "--page", str(page)]
        elif what == "workflows":
            bad = only(())
            if bad:
                return bad
            args = ["workflows", "list"]
        elif what == "workflow":
            bad = only({"workflow_id"})
            if bad:
                return bad
            if not filt.get("workflow_id"):
                return self._refused(command, "workflow needs filter.workflow_id.", failure_code="invalid_input",
                                     recovery_action="Name the workflow to read.")
            args = ["workflows", "get", "--workflow-id", str(filt["workflow_id"])]
        else:
            return self._refused(command, f"{what!r} is not something Skill 44 reads.", failure_code="invalid_input",
                                 recovery_action="Ask for contacts, custom_fields, tags, forms, form_submissions, workflows or workflow.")

        run_folder = self.host.run_folder(client, run)
        settings = WORKFLOW_SETTINGS if what == "workflow" else READ_SETTINGS
        outcome = self.caf.run_caf(args, settings=settings,
                                   environment={"CAF_DATA_DIR": os.path.join(run_folder, ".caf")},
                                   folder=run_folder)
        if outcome.timed_out or not outcome.ok:
            return self._child_failed(command, outcome, f"reading {what}")
        rows = rows_of(outcome.data, what)
        complete = True
        if limit is not None and len(rows) >= limit:
            total = _total_of(outcome.data)
            complete = bool(total is not None and total <= len(rows))
        return self._done(command, f"Read {len(rows)} row(s) of {what}.",
                          {"rows": rows, "read_at": self._at(), "complete": complete}, object_refs=[])

    # ---- records.write -----------------------------------------------------------------------------
    def _records_write(self, command: dict) -> dict:
        grant, refused = self._grant(command)
        if refused:
            return refused
        inputs = command["inputs"]
        what, values = inputs["what"], inputs.get("values")
        if not isinstance(values, dict):
            return self._refused(command, "values must be an object.", failure_code="invalid_input",
                                 recovery_action="Send the values to write.")
        client, run = command["client_id"], command["run_id"]
        run_folder = self.host.run_folder(client, run)
        gate_yes, refused = self._gate_yes(command, grant)
        if refused:
            return refused
        env = self._write_env(command, gate_yes)
        if what == "custom_field":
            name = values.get("name")
            if not isinstance(name, str) or not name.strip():
                return self._refused(command, "custom_field needs values.name.", failure_code="invalid_input",
                                     recovery_action="Name the custom field.")
            args = ["custom-fields", "create", "--name", name.strip(),
                    "--data-type", str(values.get("data_type") or "TEXT")]
            for key, flag in (("object_key", "--object-key"), ("placeholder", "--placeholder"),
                              ("parent_id", "--parent-id")):
                if values.get(key):
                    args += [flag, str(values[key])]
            if isinstance(values.get("options"), list):
                for option in values["options"]:
                    args += ["--option", str(option)]
            outcome = self.caf.run_caf(args, settings=WRITE_SETTINGS, environment=env, folder=run_folder)
            if outcome.timed_out or not outcome.ok:
                return self._child_failed(command, outcome, "creating the custom field")
            data = outcome.data if isinstance(outcome.data, dict) else {}
            field_id = data.get("id")
            if not field_id or data.get("verified") is not True:
                return self._failed(command, "The custom field write was not read back as verified.",
                                    failure_code="check_failed",
                                    recovery_action="Read the fields back with caf locations custom-fields before any retry.")
            return self._done(command, "The custom field was created and read back.",
                              {"objects": [{"kind": "field", "id": str(field_id)}], "read_back": True},
                              object_refs=[{"kind": "field", "id": str(field_id)}])
        if what == "contact_tag":
            contact_id, tags = values.get("contact_id"), values.get("tags")
            if not isinstance(contact_id, str) or not contact_id.strip():
                return self._refused(command, "contact_tag needs values.contact_id.", failure_code="invalid_input",
                                     recovery_action="Name the contact to tag.")
            if not isinstance(tags, list) or not tags or not all(isinstance(t, str) and t.strip() for t in tags):
                return self._refused(command, "contact_tag needs values.tags as a non-empty list of names.",
                                     failure_code="invalid_input", recovery_action="Name the tags to add.")
            tags = [t.strip() for t in tags]
            outcome = self.caf.run_caf(["contacts", "add-tag", contact_id, *tags], settings=WRITE_SETTINGS,
                                       environment=env, folder=run_folder)
            if outcome.timed_out or not outcome.ok:
                return self._child_failed(command, outcome, "adding the tag")
            back = self.caf.run_caf(["contacts", "get", contact_id], settings=WRITE_SETTINGS,
                                    environment=env, folder=run_folder)
            if back.timed_out:
                return self._unknown(command, "reading the tagged contact back")
            if not back.ok:
                return self._child_failed(command, back, "reading the tagged contact back")
            seen = contact_record(back.data)
            present = seen.get("tags") if isinstance(seen.get("tags"), list) else []
            if not all(tag in present for tag in tags):
                return self._failed(command, "The tag write was not observed on the contact.",
                                    failure_code="check_failed",
                                    recovery_action="Read the contact with caf contacts get before any retry.")
            return self._done(command, "The tags were added and read back on the contact.",
                              {"objects": [{"kind": "contact_record", "id": contact_id}], "read_back": True},
                              object_refs=[{"kind": "contact_record", "id": contact_id}])
        if what == "contact_field":
            contact_id = values.get("contact_id")
            if not isinstance(contact_id, str) or not contact_id.strip():
                return self._refused(command, "contact_field needs values.contact_id.", failure_code="invalid_input",
                                     recovery_action="Name the contact to change.")
            fields = values.get("fields") if isinstance(values.get("fields"), dict) else {
                k: v for k, v in values.items() if k != "contact_id"}
            bad = sorted(set(fields) - set(CONTACT_FIELDS))
            if bad:
                return self._refused(command, f"contact_field does not accept {', '.join(bad)}.",
                                     failure_code="invalid_input",
                                     recovery_action="Send only email, phone, first_name, last_name or company.")
            if not fields:
                return self._refused(command, "contact_field needs at least one field.", failure_code="invalid_input",
                                     recovery_action="Send the field(s) to change.")
            args = ["contacts", "update", contact_id]
            for key, value in fields.items():
                args += [CONTACT_FIELDS[key][0], str(value)]
            outcome = self.caf.run_caf(args, settings=WRITE_SETTINGS, environment=env, folder=run_folder)
            if outcome.timed_out or not outcome.ok:
                return self._child_failed(command, outcome, "changing the contact field")
            back = self.caf.run_caf(["contacts", "get", contact_id], settings=WRITE_SETTINGS,
                                    environment=env, folder=run_folder)
            if back.timed_out:
                return self._unknown(command, "reading the changed contact back")
            if not back.ok:
                return self._child_failed(command, back, "reading the changed contact back")
            seen = contact_record(back.data)
            wrong = [key for key, value in fields.items() if str(seen.get(CONTACT_FIELDS[key][1])) != str(value)]
            if wrong:
                return self._failed(command, f"The contact field(s) {', '.join(wrong)} were not observed on read-back.",
                                    failure_code="check_failed",
                                    recovery_action="Read the contact with caf contacts get before any retry.")
            return self._done(command, "The contact field(s) were changed and read back.",
                              {"objects": [{"kind": "contact_record", "id": contact_id}], "read_back": True},
                              object_refs=[{"kind": "contact_record", "id": contact_id}])
        return self._refused(command, f"{what!r} is not something Skill 44 writes.", failure_code="invalid_input",
                             recovery_action="Ask for custom_field, contact_tag or contact_field.")

    # ---- follow_up.write: Skill 50's approved emails, as a draft in the run folder ---------------
    def _follow_up_write(self, command: dict) -> dict:
        client, run, inputs = command["client_id"], command["run_id"], command["inputs"]
        campaign = self.store.get(client, "campaign", run)
        if campaign is None:
            return self._refused(command, "No campaign record is stored for this run.",
                                 failure_code="missing_prerequisite", retry="after_owner",
                                 recovery_action="Store the campaign before writing its follow-up emails.")
        if campaign.get("offer_revision") != inputs["offer_revision"]:
            return self._refused(
                command, f"The campaign uses offer revision {campaign.get('offer_revision')}, "
                         f"not {inputs['offer_revision']}.",
                failure_code="stale_revision", retry="after_fresh_diff",
                recovery_action="Read the campaign's current offer revision and send the request again.")
        run_folder = self.host.run_folder(client, run)
        email_dir = os.path.join(run_folder, "email")
        try:
            os.makedirs(os.path.join(email_dir, "working"), exist_ok=True)
        except OSError as exc:
            return self._failed(command, f"The run's email folder could not be made ({type(exc).__name__}).",
                                failure_code="unavailable",
                                recovery_action="Check this run's working folder on the machine.")
        outcome = self.caf.run_email_engine(email_dir, folder=run_folder)
        if outcome.timed_out or not outcome.ok:
            return self._child_failed(command, outcome, "writing the follow-up emails")
        try:
            raw = self.host.fetch_file(client, run, "email/working/copy/emails.json")
        except NotAvailable:
            return self._failed(command, "Skill 50 passed its gates but wrote no approved emails file.",
                                failure_code="check_failed",
                                recovery_action="Run Skill 50's email engine for this run and check working/copy/emails.json.")
        doc, problem = handoff.parse_json_bytes(raw)
        items = doc.get("emails") if isinstance(doc, dict) else None
        if problem or not isinstance(items, list):
            return self._failed(command, f"Skill 50's approved emails file {problem or 'carries no emails list'}.",
                                failure_code="check_failed",
                                recovery_action="Check Skill 50's approved emails before retrying.")
        wanted = int(inputs["emails"])
        if len(items) != wanted:
            return self._failed(command, f"Skill 50 wrote {len(items)} approved email(s); the command asks for {wanted}.",
                                failure_code="check_failed",
                                recovery_action="Ask P2e for the approved sequence of the stated length.")
        out = []
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                return self._failed(command, f"Approved email {i + 1} is not an object.", failure_code="check_failed",
                                    recovery_action="Check Skill 50's approved emails before retrying.")
            subjects = item.get("subjects")
            subject = subjects[0] if isinstance(subjects, list) and subjects else item.get("subject")
            body = item.get("body") if isinstance(item.get("body"), str) else item.get("html")
            if not isinstance(subject, str) or not subject.strip() or "\n" in subject or len(subject) > 300:
                return self._failed(command, f"Approved email {i + 1} has no subject that is one plain line.",
                                    failure_code="check_failed",
                                    recovery_action="Ask P2e for the approved email with its subject.")
            if not isinstance(body, str) or not visible_words(body):
                return self._failed(command, f"Approved email {i + 1} has no words a reader would see.",
                                    failure_code="check_failed",
                                    recovery_action="Ask P2e for the approved email with its body.")
            kept = self.host.keep_file(client, run, f"emails/followup-{i + 1}.html", body.encode("utf-8"))
            out.append({"subject": subject.strip(), "body_file": kept})
        return self._done(command, "The follow-up emails were written as a draft; nothing was sent.",
                          {"emails": out}, object_refs=[])

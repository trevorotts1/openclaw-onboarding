"""F42 — Native page split (the `split` module).

Convert & Flow's own split test between the two stored versions of one audience
page, reached only through F25's Skill 6 adapter (`skill06`):

* `split.start` — checks the owner's traffic approval, a connected domain (F02)
  and both stored revisions (F39), checks the chooser on both versions when the
  main page itself is tested (F43), makes version B inactive through
  `funnels.split_variant`, installs revision B's code on version B's own page id
  block by block by name through F25's `page.install`, verifies the block plan,
  asks the owner's approval again and starts the even 50/50 split.
* `split.read_numbers` — reads each version's visits and sign-ups through
  `funnels.split_stats`, or uses numbers given by the owner (stored with their
  date), or reports "not counted" with the by-hand steps.  A missing count is
  never zero.
* `split.finish` — stops the running split and keeps one named version.

Reading and finishing go to Skill 6 only when the capture of this very split lies in
the run folder (`capture_folder`, written there by Skill 6's own
`ghl_split_finish_capture_checklist.sh bind`); until then each returns the by-hand
steps.  Skill 6 checks that capture itself and refuses a made-up or unreviewed one.

`proven_live` stays false and every Result says "not yet proven live" until an
owner proof record (`split_live_proof`) is stored.  A recipe run alone is never
functional proof.
"""
from __future__ import annotations

import copy
import hashlib
import re
from pathlib import Path
from urllib.parse import urlsplit

from ufa.adapters.skill06.bridge import Skill6CallError
from ufa.core.contracts import records, tables
from ufa.core.contracts.interfaces import NoClient, NotAuthorized, NotAvailable

LINE = 300
PROVEN_PHRASE = "not yet proven live"
STORED_KIND = "split_run"
FINISH_KIND = "split_finish"
NUMBERS_KIND = "split_numbers"
PROOF_KIND = "split_live_proof"
DRAFT_KIND = "split_draft"          # version B's page id, kept as soon as Skill 6 has made it
CAPTURE_NAME = "split-finish-capture.json"  # the name Skill 6 gives it
STEP_KIND = "funnel_step"           # F25 keeps it: {"step_id", "page_name"} of one page's own funnel step
INSTALLED_KIND = "skill06_current"  # F25's record of what is installed on a page
APP_ORIGIN = "https://app.gohighlevel.com"
SEO_FIELDS = ("title", "description", "keywords", "author", "canonical")
RETRIES = ("never", "same_request", "after_fresh_diff", "after_reconcile", "after_owner")
ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
MAX_BLOCK_BYTES = 256 * 1024
SETUP_STEP = ("A new funnel starts without a domain. Connect a domain in Convert & Flow: Settings > Domains > Add domain, "
              "choose it under the funnel's Settings, Domain, Save, then run split.start again.")


def _find_step(place):
    return f"Open Convert & Flow, open Funnels, and open the funnel that holds {place}."


def read_by_hand(place, page_ids):
    return [_find_step(place),
            f"Open the funnel's Stats tab and read the visits and sign-ups shown for version A (page id {page_ids['A']}) "
            f"and for version B (page id {page_ids['B']}).",
            "Send both lines to the agent with today's date; they are kept as given by the owner."]


def finish_by_hand(place, page_ids, keep):
    return [_find_step(place),
            f"Open that page's step. To end its split test and keep version {keep} (page id {page_ids[keep]}), hold the pointer on the picture "
            f"on the {'CONTROL' if keep == 'A' else 'VARIATION'} card and press 'Declare this as Winner'.",
            f"Convert & Flow asks once more and calls it deleting. If you press OK, version {'B' if keep == 'A' else 'A'}'s page leaves this step at once. Press Cancel to keep both.",
            "After OK that page stands under 'Archived pages' on the step with a Restore button; nobody has tried that button, so do not count on it. Your agent holds a stored copy of both versions.",
            f"Reload the step, press Edit on the page that is left, and check that its address holds the page id {page_ids[keep]}.",
            "Send the result to the agent with today's date; the agent itself has changed nothing."]


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _line(text):
    return " ".join(str(text).split())[:LINE]


def _clip(value):
    return value[:128]


def _is_id(value):
    return isinstance(value, str) and bool(ID.fullmatch(value))


def page_entry(destination, page_key):
    return next((page for page in (destination or {}).get("pages", []) if page.get("page_key") == page_key), None)


def stored_body(store, command, kind, record_id):
    record = store.get(command["client_id"], kind, record_id)
    return (record.get("body") or {}) if isinstance(record, dict) else {}


def step_facts(store, command, exp, destination):
    """What Skill 6 needs to open this page's own step, read from the store: (facts, names of what is missing)."""
    page_key = exp["route"]["page_key"]
    installed = stored_body(store, command, INSTALLED_KIND, f"{command['run_id']}:{page_key}:A")
    step = stored_body(store, command, STEP_KIND, f"{command['run_id']}:{page_key}")
    page = page_entry(destination, page_key) or {}
    facts = {"funnel_id": installed.get("funnel_id"), "funnel_name": installed.get("funnel_name"),
             "step_id": step.get("step_id"), "page_name": step.get("page_name"), "step_url": page.get("address")}
    missing = sorted(name for name, value in facts.items() if not isinstance(value, str) or not value.strip())
    facts["start_url"] = (f"{APP_ORIGIN}/v2/location/{command['location_id']}/funnels-websites/funnels/"
                          f"{facts['funnel_id']}/steps/{facts['step_id']}/overview")
    return facts, missing


def capture_folder(experiment_id):
    """Where in the run folder the capture of this one split belongs. Skill 6 takes a capture for its own split only."""
    return "split/" + re.sub(r"[^A-Za-z0-9_.-]", "-", experiment_id)


def capture_file(host, client_id, run_id, experiment_id):
    """The workspace path of the capture that lets Skill 6 stop this split and read its numbers, or None."""
    path = f"{capture_folder(experiment_id)}/{CAPTURE_NAME}"
    try:
        host.fetch_file(client_id, run_id, path)
    except NotAvailable:
        return None
    folder = Path(host.run_folder(client_id, run_id))
    return (folder.relative_to(folder.parents[2]) / path).as_posix()


class Split:
    """The engine's native page split adapter (interface `split`, built by F42)."""

    module = "split"
    ACTIONS = ("split.start", "split.read_numbers", "split.finish")

    def __init__(self, store, host, now, *, authority, access, skill06, chooser):
        self.store, self.host, self.now = store, host, now
        self.authority, self.access, self.skill06, self.chooser = authority, access, skill06, chooser

    # ---- the one door for every action ---------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        action = command["action"]
        entry = tables.actions().get(action)
        if not entry or entry["module"] != self.module or action not in self.ACTIONS:
            return self._answer(command, "refused", "This is not something this part can do.", proven_live=False,
                                failure_code="unsupported", recovery_action="Ask for it in another way.")
        handler = {"split.start": self._start, "split.read_numbers": self._read_numbers, "split.finish": self._finish}[action]
        return handler(command)

    # ---- answers --------------------------------------------------------------------------------
    def _at(self):
        return records.time_text(self.now())

    def _proven_live(self, client_id, run_id):
        found = self.store.find(_named(client_id), PROOF_KIND, run_id=run_id) or []
        return any(isinstance(row, dict) and isinstance(row.get("body"), dict) and row["body"].get("proven") is True
                   for row in found)

    def _answer(self, command, state, message, *, proven_live, **more):
        text, proof = _line(message), " " + PROVEN_PHRASE + "."
        if not proven_live and PROVEN_PHRASE not in text:
            text = text[:LINE - len(proof)].rstrip() + proof
        return records.result_for(command, state, text, self._at(), **more)

    def _not_authorized(self, command, proven_live, reason, message="This needs the owner's current yes for traffic routing."):
        if isinstance(reason, NotAvailable):  # the yes could not be read: that is not a missing yes
            return self._answer(command, "refused", str(reason), proven_live=proven_live, failure_code="unavailable",
                                retry="same_request", recovery_action="Send the request again in a few minutes.")
        return self._answer(command, "refused", message, proven_live=proven_live, failure_code="not_authorized",
                            retry="after_owner", recovery_action=_line("Ask the owner for a traffic_routing yes: " + reason))

    def _setup_refusal(self, command, proven_live, step):
        step = _line(step or SETUP_STEP) or SETUP_STEP
        return self._answer(command, "refused", "The split needs a connected domain first.", proven_live=proven_live,
                            failure_code="missing_prerequisite", retry="after_owner", recovery_action=step,
                            details={"setup_steps": [step]})

    def _funnel_domain_refusal(self, command, facts, proven_live):
        """None when the funnel that holds this page has a domain of its own; else the Result that stops the split.
        A read that cannot tell is never a yes."""
        try:
            funnel = self.skill06.bridge.funnel(command["client_id"], command["run_id"], command["location_id"],
                                                funnel_id=facts["funnel_id"])
        except Skill6CallError as exc:
            state = exc.state if exc.state in ("refused", "failed", "unknown") else "failed"
            return self._answer(command, state, f"Reading this funnel's domain through Skill 6: {exc.message}", proven_live=proven_live,
                                failure_code=exc.failure_code or ("unknown_outcome" if state == "unknown" else "unavailable"),
                                retry=exc.retry if exc.retry in RETRIES else "never", recovery_action=exc.recovery)
        domain = funnel.get("domain") if isinstance(funnel, dict) else None
        if not isinstance(domain, bool):
            return self._answer(command, "failed", "Skill 6 did not say whether the funnel that holds this page has a domain, so the split was not started.",
                                proven_live=proven_live, failure_code="check_failed", retry="after_reconcile",
                                recovery_action="Read this funnel in Convert & Flow, then send split.start again.")
        return self._setup_refusal(command, proven_live, SETUP_STEP) if domain is False else None

    def _stale(self, command, proven_live, exp):
        return self._answer(command, "refused", "The test has changed since this request was prepared.", proven_live=proven_live,
                            failure_code="stale_revision", retry="after_fresh_diff",
                            recovery_action="Read the test again before asking for the split.",
                            prior_version=command.get("expected_revision"), observed_version=exp["revision"])

    # ---- reads ----------------------------------------------------------------------------------
    def _load_experiment(self, command, experiment_id):
        if command["target"] != {"kind": "experiment", "id": experiment_id} or not _is_id(experiment_id):
            return None
        exp = self.store.get(command["client_id"], "experiment", experiment_id)
        if (not isinstance(exp, dict) or exp.get("run_id") != command["run_id"]
                or exp.get("location_id") != command["location_id"]
                or exp.get("client_id") != command["client_id"]):
            return None
        return exp

    def _grant(self, command, exp):
        object_ref = {"kind": "experiment", "id": exp["experiment_id"], "revision": exp["revision"]}
        try:
            return self.authority.check(command, "traffic_routing", object_ref), None
        except NotAuthorized as exc:
            return None, _line(str(exc)) or "no current approval"
        except NotAvailable as exc:
            return None, exc

    def _destination(self, command, exp):
        destination_id = (exp.get("route") or {}).get("destination_id")
        if not _is_id(destination_id):
            return None
        destination = self.store.get(command["client_id"], "destination", destination_id)
        if (not isinstance(destination, dict) or destination.get("run_id") != command["run_id"]
                or destination.get("client_id") != command["client_id"]):
            return None
        return destination

    def _page_ids(self, command, exp, destination):
        """(A, B) page ids known for this page, from the destination's stored versions."""
        page = page_entry(destination, exp["route"]["page_key"])
        if page is None:
            return None, None
        found = {v["version"]: v.get("page_id") for v in page.get("versions", [])}
        return found.get("A"), found.get("B")

    def _no_step(self, command, proven_live, missing):
        return self._answer(command, "refused", "This page's own funnel step is not fully known, so nothing was changed.",
                            proven_live=proven_live, failure_code="missing_prerequisite", retry="after_reconcile",
                            recovery_action="Install version A through Skill 6 and store what is missing: " + ", ".join(missing) + ".")

    def _place(self, exp, destination):
        page = page_entry(destination, exp["route"]["page_key"]) or {}
        return f"the page '{exp['route']['page_key']}'" + (f" ({page['address']})" if page.get("address") else "")

    def _stored_revision(self, command, exp, which):
        part = exp.get(which) or {}
        version, revision = part.get("version"), part.get("revision")
        if version not in ("A", "B") or type(revision) is not int or revision < 1:
            return None
        record_id = f"{command['run_id']}:{exp['route']['page_key']}:{version}"
        record = self.store.get(command["client_id"], "page_revision", record_id, revision=revision)
        if not isinstance(record, dict):
            return None
        body = record.get("body") or {}
        if body.get("page_key") != exp["route"]["page_key"] or body.get("version") != version:
            return None
        if not isinstance(body.get("html_file"), str):
            return None
        return body

    def _html(self, command, body):
        try:
            return self.host.fetch_file(command["client_id"], command["run_id"], body["html_file"])
        except (NotAvailable, KeyError, OSError):
            return None

    def _is_main_page(self, exp, destination):
        page_key = exp["route"]["page_key"]
        if destination.get("pages"):
            return destination.get("default_page_key") == page_key
        target = destination.get("target") or {}
        return target.get("kind") == "page" and target.get("ref") == page_key

    # ---- children -------------------------------------------------------------------------------
    def _child(self, command, tag, action, inputs, *, target, expected_revision, approval_refs):
        slug = hashlib.sha256(f"{command['command_id']}:{tag}".encode()).hexdigest()[:8]
        child = {
            "schema_version": records.SCHEMA_VERSION,
            "client_id": command["client_id"], "workspace_id": command["workspace_id"],
            "location_id": command["location_id"], "run_id": command["run_id"],
            "command_id": _clip(f"{command['command_id']}:{tag}"),
            "request_key": _clip(f"{command['request_key']}:{tag}"),
            "source_channel": command["source_channel"],
            "principal": copy.deepcopy(command["principal"]),
            "binding_id": command["binding_id"],
            "action": action, "target": target,
            "expected_revision": expected_revision,
            "inputs": inputs,
            "approval_refs": list(approval_refs),
        }
        return records.check("command", child)

    def _split_step(self, command, exp, tag, operation, operation_inputs, approval_refs):
        return self._child(command, tag, "convert_flow.split_step",
                           {"operation": operation, "operation_inputs": operation_inputs},
                           target={"kind": "experiment", "id": exp["experiment_id"]},
                           expected_revision=exp["revision"], approval_refs=approval_refs)

    def _call(self, child):
        return records.check("result", self.skill06.handle(child))

    def _failed_child(self, command, result, proven_live, what, by_hand=()):
        state = result["state"]
        if state == "done":
            return None
        by_hand = [_line(s) for s in by_hand]
        if state == "unknown":
            return self._answer(command, "unknown", f"{what}: {result['message']}", proven_live=proven_live,
                                recovery_action=result.get("recovery_action") or "Read Convert & Flow before anything is sent again.")
        if state in ("refused", "failed"):
            retry = result.get("retry") if result.get("retry") in RETRIES else "never"
            return self._answer(command, state, f"{what}: {result['message']}", proven_live=proven_live,
                                failure_code=result.get("failure_code") or "provider_refused", retry=retry,
                                recovery_action=result.get("recovery_action") or "Read what Convert & Flow says, then retry.",
                                details={"child_state": state, "by_hand": by_hand})
        return self._answer(command, "failed", f"{what}: {result['message']}", proven_live=proven_live,
                            failure_code="check_failed",
                            recovery_action=result.get("recovery_action") or "Check the split in Convert & Flow before retrying.",
                            details={"child_state": state, "by_hand": by_hand})

    def _record(self, command, kind, record_id, body, revision=1):
        return records.new("stored_record", client_id=command["client_id"], workspace_id=command["workspace_id"],
                           location_id=command["location_id"], run_id=command["run_id"], kind=kind,
                           record_id=record_id, revision=revision, body=body)

    def _by_hand(self, command, proven_live, what, by_hand):
        steps = [_line(s) for s in by_hand]
        return self._answer(command, "refused", f"{what} needs the by-hand step until its capture is approved.", proven_live=proven_live,
                            failure_code="missing_prerequisite", retry="after_owner",
                            recovery_action=_line(" ".join(steps)), details={"by_hand": steps})

    # ---- split.start ----------------------------------------------------------------------------
    def _start(self, command):
        proven_live = self._proven_live(command["client_id"], command["run_id"])
        experiment_id = command["inputs"]["experiment_id"]
        exp = self._load_experiment(command, experiment_id)
        if exp is None:
            return self._answer(command, "refused", "This test is not known for this campaign.", proven_live=proven_live,
                                failure_code="missing_prerequisite", retry="after_fresh_diff",
                                recovery_action="Register the test for this campaign first.")
        if command.get("expected_revision") not in (0, exp["revision"]):
            return self._stale(command, proven_live, exp)
        grant, reason = self._grant(command, exp)
        if grant is None:
            return self._not_authorized(command, proven_live, reason)
        if exp.get("state") not in ("planned", "collecting"):
            return self._answer(command, "refused", f"This test cannot start from the state {exp.get('state')}.", proven_live=proven_live,
                                failure_code="conflict", retry="after_fresh_diff",
                                recovery_action="Read the test's present state before asking for a split.")
        report = self.access.report(command["client_id"], command["binding_id"]) if self.access is not None else None
        domain = (report or {}).get("domain") or {}
        if domain.get("connected") != "yes":
            return self._setup_refusal(command, proven_live, domain.get("next_step"))
        destination = self._destination(command, exp)
        if destination is None:
            return self._answer(command, "refused", "The destination for this page is not known.", proven_live=proven_live,
                                failure_code="missing_prerequisite", retry="after_fresh_diff",
                                recovery_action="Store the destination for this campaign first.")
        baseline = self._stored_revision(command, exp, "baseline")
        challenger = self._stored_revision(command, exp, "challenger")
        if baseline is None or challenger is None:
            return self._answer(command, "refused", "Both stored page revisions are required before a split can start.", proven_live=proven_live,
                                failure_code="missing_prerequisite", retry="after_owner",
                                recovery_action="Store both versions of the page, then run split.start again.")
        html_a, html_b = self._html(command, baseline), self._html(command, challenger)
        if html_a is None or html_b is None:
            return self._answer(command, "refused", "A stored revision's HTML file is missing from the run folder.", proven_live=proven_live,
                                failure_code="missing_prerequisite", retry="after_reconcile",
                                recovery_action="Restore the stored revision's HTML file before starting the split.")
        if self._is_main_page(exp, destination):
            try:
                text_a, text_b = html_a.decode("utf-8"), html_b.decode("utf-8")
            except UnicodeDecodeError:
                text_a = text_b = None
            if text_a is None or text_b is None or not (self.chooser.carried_by(text_a) and self.chooser.carried_by(text_b)):
                return self._answer(command, "refused", "Both versions of the main page must carry the chooser.", proven_live=proven_live,
                                    failure_code="check_failed", retry="after_fresh_diff",
                                    recovery_action="Install the chooser first in both stored revisions, then run split.start again.")
        page_key = exp["route"]["page_key"]
        control_page_id, _ = self._page_ids(command, exp, destination)
        run_id = f"{command['run_id']}:{experiment_id}"
        stored_run = self.store.get(command["client_id"], STORED_KIND, run_id)
        if exp.get("state") == "collecting" and isinstance(stored_run, dict):
            body = stored_run.get("body") or {}
            page_ids = body.get("page_ids") or {}
            if (body.get("allocation") != "even" or body.get("control_traffic") != 50
                    or body.get("variant_traffic") != 50):
                return self._answer(command, "refused", "The stored split allocation is not the approved even split.", proven_live=proven_live,
                                    failure_code="conflict", retry="after_fresh_diff",
                                    recovery_action="Reconcile the split allocation before another start; prior allocation is kept.")
            if (not _is_id(page_ids.get("A")) or not _is_id(page_ids.get("B")) or page_ids.get("A") == page_ids.get("B")):
                return self._answer(command, "refused", "The stored split page ids are incomplete.", proven_live=proven_live,
                                    failure_code="check_failed", retry="after_reconcile",
                                    recovery_action="Read the split in Convert & Flow and reconcile its page ids.")
            return self._answer(command, "done", "The split is already running on this page.", proven_live=proven_live,
                                details={"experiment_id": experiment_id, "page_ids": {"A": page_ids["A"], "B": page_ids["B"]},
                                         "proven_live": proven_live, "by_hand": []},
                                object_refs=[{"kind": "experiment", "id": experiment_id, "revision": exp["revision"]}],
                                prior_version=exp["revision"], observed_version=exp["revision"])
        if not _is_id(control_page_id):
            return self._answer(command, "refused", "The page's version A page id is missing from the destination.", proven_live=proven_live,
                                failure_code="missing_prerequisite", retry="after_fresh_diff",
                                recovery_action="Install version A first and store its page id, then run split.start again.")
        facts, missing = step_facts(self.store, command, exp, destination)
        seo = stored_body(self.store, command, INSTALLED_KIND, f"{command['run_id']}:{page_key}:A").get("seo") or {}
        missing += [f"seo {name}" for name in SEO_FIELDS if not seo.get(name)]
        if missing:
            return self._no_step(command, proven_live, missing)
        refused = self._funnel_domain_refusal(command, facts, proven_live)
        if refused:
            return refused
        approval_refs = command["approval_refs"]
        # 1. make version B inactive through skill06's funnels.split_variant; one made earlier is used again
        draft = stored_body(self.store, command, DRAFT_KIND, run_id)
        variant_page_id = draft.get("variant_page_id") if draft.get("control_page_id") == control_page_id else None
        if variant_page_id is None:
            created = self._call(self._split_step(command, exp, "create-b", "funnels.split_variant", {
                **facts, "control_page_id": control_page_id, "expected_variant_id": None, "allow_creation": True,
                "expected_control_traffic": 100, "control_traffic": 100,
                "expected_active": False, "active": False, "traffic_change_authorized": False,
            }, approval_refs))
            failed = self._failed_child(command, created, proven_live, "Creating version B through Skill 6")
            if failed:
                return failed
            if created["details"].get("by_hand"):
                return self._by_hand(command, proven_live, "Creating version B", created["details"]["by_hand"])
            variant_page_id = self._variant_id(created["details"].get("objects"), control_page_id)
            if variant_page_id is None:
                return self._answer(command, "failed", "Skill 6 did not return one distinct version B page id.", proven_live=proven_live,
                                    failure_code="check_failed", retry="after_reconcile",
                                    recovery_action="Read the step overview in Convert & Flow and reconcile version B's page id.")
            earlier = self.store.get(command["client_id"], DRAFT_KIND, run_id)
            draft = {"control_page_id": control_page_id, "variant_page_id": variant_page_id,
                     "receipt": created["details"].get("receipt")}
            self.store.put(DRAFT_KIND, self._record(command, DRAFT_KIND, run_id, draft, (earlier or {}).get("revision", 0) + 1))
        # 2. install revision B on version B's own page id, block by block by name, through F25
        install_child = self._child(command, "install-b", "page.install", {
            "page_key": page_key, "version": "B", "revision": exp["challenger"]["revision"],
            "funnel_id": facts["funnel_id"], "funnel_name": facts["funnel_name"], "page_id": variant_page_id,
            "page_name": facts["page_name"], "path": urlsplit(facts["step_url"]).path or "/",
            "seo": {name: seo[name] for name in SEO_FIELDS}, "chooser_file": None,
        }, target={"kind": "page", "id": f"{command['run_id']}:{page_key}:B"},
            expected_revision=exp["challenger"]["revision"], approval_refs=approval_refs)
        installed = self._call(install_child)
        failed = self._failed_child(command, installed, proven_live, "Installing revision B on version B's page")
        if failed:
            return failed
        install = installed["details"]
        problem = self._block_problem(install.get("blocks"), install.get("page_id"), variant_page_id)
        if problem:
            return self._answer(command, "failed", problem, proven_live=proven_live, failure_code="check_failed",
                                retry="after_fresh_diff",
                                recovery_action="Fix the block plan through F25; the split is not started and sends version B no visitors.")
        # 3. the owner's yes again, then start the even split
        second_grant, second_reason = self._grant(command, exp)
        if second_grant is None:
            return self._not_authorized(command, proven_live, second_reason,
                                        "Version B is installed and the split sends it no visitors; the owner's yes is needed again before traffic starts.")
        activate_child = self._split_step(command, exp, "start-split", "funnels.split_variant", {
            **facts, "control_page_id": control_page_id,
            "expected_variant_id": variant_page_id, "allow_creation": False,
            "expected_control_traffic": 100, "control_traffic": 50,
            "expected_active": False, "active": True, "traffic_change_authorized": True,
        }, approval_refs)
        activated = self._call(activate_child)
        failed = self._failed_child(command, activated, proven_live, "Starting the even split")
        if failed:
            return failed
        if activated["details"].get("by_hand"):
            return self._by_hand(command, proven_live, "Starting the even split", activated["details"]["by_hand"])
        # 4. record the assignment proof and configuration, and mark the test collecting
        body = {
            "experiment_id": experiment_id, "page_key": page_key,
            "page_ids": {"A": control_page_id, "B": variant_page_id},
            "allocation": "even", "control_traffic": 50, "variant_traffic": 50,
            "route": copy.deepcopy(exp["route"]), "started_at": self._at(), "source": "convert_and_flow",
            "approval_id": second_grant["approval_id"],
            "proof": {
                "variant_receipt": draft.get("receipt"), "split_receipt": activated["details"].get("receipt"),
                "blocks": [{"name": block["name"], "place": block["place"], "bytes": block["bytes"],
                            "sha256": block["sha256"]}
                           for block in install["blocks"]],
            },
        }
        with self.store.transaction(command["client_id"]):
            updated = copy.deepcopy(exp)
            updated.update(revision=exp["revision"] + 1, state="collecting",
                           old_route=control_page_id, new_route=variant_page_id)
            self.store.put("experiment", updated)
            self.store.put(STORED_KIND, self._record(command, STORED_KIND, run_id, body, (stored_run or {}).get("revision", 0) + 1))
        return self._answer(command, "done", "Version B is installed and the even 50/50 split is running.", proven_live=proven_live,
                            details={"experiment_id": experiment_id,
                                     "page_ids": {"A": control_page_id, "B": variant_page_id},
                                     "proven_live": proven_live, "by_hand": []},
                            object_refs=[{"kind": "experiment", "id": experiment_id, "revision": updated["revision"]}],
                            prior_version=exp["revision"], observed_version=updated["revision"])

    def _variant_id(self, objects, control_page_id):
        if not isinstance(objects, list):
            return None
        others = set()
        for row in objects:
            if isinstance(row, dict) and row.get("kind") == "page" and _is_id(row.get("id")) and row["id"] != control_page_id:
                others.add(row["id"])
        return next(iter(others)) if len(others) == 1 else None

    def _block_problem(self, blocks, installed_page_id, variant_page_id):
        if installed_page_id != variant_page_id:
            return "Skill 6 installed version B's blocks on a different page id than version B's own page."
        if not isinstance(blocks, list) or not blocks:
            return "Skill 6 returned no installed block for revision B."
        names = []
        for place, block in enumerate(blocks, 1):
            if not isinstance(block, dict):
                return "Skill 6 returned an unreadable block receipt for revision B."
            name, got_place, size = block.get("name"), block.get("place"), block.get("bytes")
            digest, receipt = block.get("sha256"), block.get("receipt")
            if not _is_id(name) or name in names:
                return "Version B's block names are missing or repeated."
            if type(got_place) is not int or got_place != place:
                return "Version B's blocks are not installed in plan order."
            if type(size) is not int or not 1 <= size <= MAX_BLOCK_BYTES:
                return "A version B block is empty or over 256 KB; the split is not started and sends version B no visitors."
            if not isinstance(digest, str) or not SHA256.fullmatch(digest) or not isinstance(receipt, str) or not receipt:
                return "A version B block receipt or digest is missing."
            names.append(name)
        return None

    # ---- split.read_numbers -----------------------------------------------------------------------
    def _clean_numbers(self, values):
        if not isinstance(values, list):
            return None
        chosen = {}
        for item in values:
            if not isinstance(item, dict):
                return None
            version = item.get("version")
            if version not in ("A", "B") or version in chosen:
                return None
            try:
                records.check_shape("test_numbers", {"version": version, "visits": item.get("visits"),
                                                      "sign_ups": item.get("sign_ups")})
            except records.ContractError:
                return None
            chosen[version] = {"version": version, "visits": item["visits"], "sign_ups": item["sign_ups"]}
        if set(chosen) != {"A", "B"}:
            return None
        return [chosen["A"], chosen["B"]]

    def owner_given_numbers(self, client_id, run_id, experiment_id, numbers, *, given_at):
        """Store the two lines the owner read in Convert & Flow, labelled with the date given."""
        _named(client_id)
        cleaned = self._clean_numbers(numbers)
        if cleaned is None:
            raise records.ContractError("test_numbers", [("numbers", "wrong_type", "needs one line for A and one for B")])
        if not isinstance(given_at, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", given_at):
            raise records.ContractError("split_numbers", [("given_at", "bad_form", "needs a UTC time")])
        # The accounts come from the stored test itself; an unknown test is refused, never given a default account.
        exp = self.store.get(client_id, "experiment", experiment_id)
        if not isinstance(exp, dict) or exp["run_id"] != run_id:
            raise NotAvailable("this test is not known for this campaign, so its numbers cannot be kept")
        record_id = f"{run_id}:{experiment_id}"
        old = self.store.get(client_id, NUMBERS_KIND, record_id)
        revision = (old["revision"] + 1) if isinstance(old, dict) else 1
        record = records.new("stored_record", client_id=client_id, workspace_id=exp["workspace_id"],
                             location_id=exp["location_id"], run_id=run_id, kind=NUMBERS_KIND,
                             record_id=record_id, revision=revision,
                             body={"experiment_id": experiment_id, "numbers": cleaned, "source": "given_by_owner",
                                   "given_at": given_at, "given_by": "owner"})
        return self.store.put(NUMBERS_KIND, record)

    def _owner_numbers(self, command, experiment_id):
        row = self.store.get(command["client_id"], NUMBERS_KIND, f"{command['run_id']}:{experiment_id}")
        if row is None:
            return None
        body = row.get("body")
        if (not isinstance(body, dict) or body.get("experiment_id") != experiment_id
                or body.get("source") != "given_by_owner"):
            return ("bad", None, None)
        numbers = self._clean_numbers(body.get("numbers"))
        given_at = body.get("given_at")
        if numbers is None or not isinstance(given_at, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", given_at):
            return ("bad", None, None)
        return ("ok", numbers, given_at)

    def _read_numbers(self, command):
        proven_live = self._proven_live(command["client_id"], command["run_id"])
        experiment_id = command["inputs"]["experiment_id"]
        exp = self._load_experiment(command, experiment_id)
        if exp is None:
            return self._answer(command, "refused", "This test is not known for this campaign.", proven_live=proven_live,
                                failure_code="missing_prerequisite", retry="after_fresh_diff",
                                recovery_action="Register the test for this campaign first.")
        if command.get("expected_revision") not in (0, exp["revision"]):
            return self._stale(command, proven_live, exp)
        destination = self._destination(command, exp)
        known_a, known_b = self._page_ids(command, exp, destination) if destination is not None else (None, None)
        stored_run = self.store.get(command["client_id"], STORED_KIND, f"{command['run_id']}:{experiment_id}")
        page_ids = ((stored_run or {}).get("body") or {}).get("page_ids") or {}
        control_page_id = page_ids.get("A") if _is_id(page_ids.get("A")) else known_a
        variant_page_id = page_ids.get("B") if _is_id(page_ids.get("B")) else known_b
        if not _is_id(control_page_id) or not _is_id(variant_page_id) or control_page_id == variant_page_id:
            return self._answer(command, "refused", "This test's split page ids are not known yet.", proven_live=proven_live,
                                failure_code="missing_prerequisite", retry="after_owner",
                                recovery_action="Start the split first, or read the two numbers by hand and send them with today's date.")
        details, by_hand = {}, read_by_hand(self._place(exp, destination), {"A": control_page_id, "B": variant_page_id})
        capture = capture_file(self.host, command["client_id"], command["run_id"], experiment_id)
        facts, missing = step_facts(self.store, command, exp, destination)
        if capture and not missing:
            read = self._call(self._child(command, "read-numbers", "convert_flow.split_read", {
                "operation": "funnels.split_stats",
                "operation_inputs": {**facts, "control_page_id": control_page_id, "variant_page_id": variant_page_id,
                                     "capture_file": capture},
            }, target={"kind": "experiment", "id": experiment_id}, expected_revision=exp["revision"], approval_refs=[]))
            failed = self._failed_child(command, read, proven_live, "Reading Convert & Flow's split numbers", by_hand)
            if failed:
                return failed
            details = read["details"]
            by_hand = details["by_hand"]
        numbers = self._clean_numbers(details.get("numbers"))
        if not by_hand and numbers is not None:
            return self._answer(command, "done", "Read what Convert & Flow counted for each version.", proven_live=proven_live,
                                details={"experiment_id": experiment_id, "numbers": numbers, "source": "convert_and_flow",
                                         "read_at": self._at(), "by_hand": []},
                                object_refs=[{"kind": "experiment", "id": experiment_id, "revision": exp["revision"]}])
        if not by_hand and details.get("numbers") is not None and numbers is None:
            return self._answer(command, "failed", "Skill 6 returned unreadable split numbers.", proven_live=proven_live,
                                failure_code="check_failed", retry="after_reconcile",
                                recovery_action="Read the Stats tab in Convert & Flow again and reconcile the numbers.")
        owned = self._owner_numbers(command, experiment_id)
        if owned is not None and owned[0] == "ok":
            _, owned_numbers, given_at = owned
            return self._answer(command, "done", "Using the numbers given by the owner, labelled with the date given.", proven_live=proven_live,
                                details={"experiment_id": experiment_id, "numbers": owned_numbers, "source": "given_by_owner",
                                         "read_at": given_at, "by_hand": []},
                                object_refs=[{"kind": "experiment", "id": experiment_id, "revision": exp["revision"]}])
        if owned is not None and owned[0] == "bad":
            return self._answer(command, "failed", "The stored owner-given numbers are unreadable.", proven_live=proven_live,
                                failure_code="check_failed", retry="after_fresh_diff",
                                recovery_action="Have the owner send the two lines again with the date.")
        return self._answer(command, "done", "Convert & Flow's split numbers were not counted; the by-hand step is given.",
                            proven_live=proven_live,
                            details={"experiment_id": experiment_id,
                                     "numbers": [{"version": "A", "visits": None, "sign_ups": None},
                                                 {"version": "B", "visits": None, "sign_ups": None}],
                                     "source": "not_counted", "read_at": self._at(), "by_hand": [_line(s) for s in by_hand]},
                            object_refs=[{"kind": "experiment", "id": experiment_id, "revision": exp["revision"]}])

    # ---- split.finish -----------------------------------------------------------------------------
    def _finish(self, command):
        proven_live = self._proven_live(command["client_id"], command["run_id"])
        experiment_id = command["inputs"]["experiment_id"]
        keep = command["inputs"]["keep"]
        exp = self._load_experiment(command, experiment_id)
        if exp is None:
            return self._answer(command, "refused", "This test is not known for this campaign.", proven_live=proven_live,
                                failure_code="missing_prerequisite", retry="after_fresh_diff",
                                recovery_action="Register the test for this campaign first.")
        if command.get("expected_revision") not in (0, exp["revision"]):
            return self._stale(command, proven_live, exp)
        grant, reason = self._grant(command, exp)
        if grant is None:
            return self._not_authorized(command, proven_live, reason)
        record_id = f"{command['run_id']}:{experiment_id}"
        earlier = self.store.get(command["client_id"], FINISH_KIND, record_id)
        if isinstance(earlier, dict):
            kept_before = (earlier.get("body") or {}).get("kept")
            if kept_before == keep:
                return self._answer(command, "done", "The split is already stopped and this version is kept.", proven_live=proven_live,
                                    details={"experiment_id": experiment_id, "kept": keep, "stopped": True, "by_hand": []},
                                    object_refs=[{"kind": "experiment", "id": experiment_id, "revision": exp["revision"]}])
            return self._answer(command, "refused", f"This test was already finished keeping version {kept_before}.", proven_live=proven_live,
                                failure_code="conflict", retry="after_fresh_diff",
                                recovery_action="Use the stored kept version, or restore the other version through F46 with a fresh yes.")
        if exp.get("state") != "collecting":
            return self._answer(command, "refused", f"Only a running test can be stopped; this test is {exp.get('state')}.", proven_live=proven_live,
                                failure_code="conflict", retry="after_fresh_diff",
                                recovery_action="Read the test's present state before stopping the split.")
        destination = self._destination(command, exp)
        baseline = self._stored_revision(command, exp, "baseline")
        challenger = self._stored_revision(command, exp, "challenger")
        loser_name = "challenger" if keep == "A" else "baseline"
        loser = challenger if keep == "A" else baseline
        loser_body = loser
        if loser_body is None:
            return self._answer(command, "refused", "The version being replaced has no stored copy, so stopping would destroy it.", proven_live=proven_live,
                                failure_code="missing_prerequisite", retry="after_owner",
                                recovery_action="Store the other version first: it has no stored copy to put back. Nothing was changed.")
        loser_bytes = self._html(command, loser_body)
        if loser_bytes is None:
            return self._answer(command, "refused", "The version being replaced has no stored HTML file, so stopping would destroy it.", proven_live=proven_live,
                                failure_code="missing_prerequisite", retry="after_owner",
                                recovery_action="Restore the stored HTML of the other version first: it has no stored copy to put back. Nothing was changed.")
        if baseline is None or challenger is None:
            return self._answer(command, "refused", "Both stored page revisions are required before this split can be stopped.", proven_live=proven_live,
                                failure_code="missing_prerequisite", retry="after_owner",
                                recovery_action="Store both versions of the page first; nothing was changed.")
        page_key = exp["route"]["page_key"]
        known_a, known_b = self._page_ids(command, exp, destination) if destination is not None else (None, None)
        stored_run = self.store.get(command["client_id"], STORED_KIND, record_id)
        page_ids = ((stored_run or {}).get("body") or {}).get("page_ids") or {}
        control_page_id = page_ids.get("A") if _is_id(page_ids.get("A")) else known_a
        variant_page_id = page_ids.get("B") if _is_id(page_ids.get("B")) else known_b
        if not _is_id(control_page_id) or not _is_id(variant_page_id) or control_page_id == variant_page_id:
            return self._answer(command, "refused", "This test's split page ids are not known yet.", proven_live=proven_live,
                                failure_code="missing_prerequisite", retry="after_reconcile",
                                recovery_action="Read the split in Convert & Flow and reconcile its page ids first.")
        page_ids = {"A": control_page_id, "B": variant_page_id}
        kept_page_id = page_ids[keep]
        loser_sha = hashlib.sha256(loser_bytes).hexdigest()
        by_hand = finish_by_hand(self._place(exp, destination), page_ids, keep)
        capture = capture_file(self.host, command["client_id"], command["run_id"], experiment_id)
        if capture:
            facts, missing = step_facts(self.store, command, exp, destination)
            if missing:
                return self._no_step(command, proven_live, missing)
            stopped = self._call(self._split_step(command, exp, "finish-split", "funnels.split_finish", {
                **facts, "control_page_id": control_page_id, "variant_page_id": variant_page_id,
                "keep": keep, "loser_stored_sha256": loser_sha, "capture_file": capture,
            }, command["approval_refs"]))
            failed = self._failed_child(command, stopped, proven_live, "Stopping the split and keeping version " + keep, by_hand)
            if failed:
                return failed
            by_hand = stopped["details"]["by_hand"]
            pages = [row["id"] for row in stopped["details"]["objects"] if row["kind"] == "page"]
            if not by_hand and kept_page_id not in pages:
                return self._answer(command, "failed", "Skill 6 did not confirm the kept page id after stopping the split.", proven_live=proven_live,
                                    failure_code="check_failed", retry="after_reconcile",
                                    recovery_action="Read the step overview in Convert & Flow and reconcile the kept page id.")
        if by_hand:
            return self._answer(command, "done", "Stopping the split and keeping a version need the by-hand step.", proven_live=proven_live,
                                details={"experiment_id": experiment_id, "kept": keep, "stopped": False,
                                         "by_hand": [_line(s) for s in by_hand]},
                                object_refs=[{"kind": "experiment", "id": experiment_id, "revision": exp["revision"]}])
        with self.store.transaction(command["client_id"]):
            updated = copy.deepcopy(exp)
            updated.update(revision=exp["revision"] + 1, state="closed_to_analysis")
            self.store.put("experiment", updated)
            self.store.put(FINISH_KIND, self._record(command, FINISH_KIND, record_id, {
                "experiment_id": experiment_id, "kept": keep, "stopped": True, "stopped_at": self._at(),
                "page_id": kept_page_id, "loser_stored_sha256": loser_sha}))
        return self._answer(command, "done", "The split is stopped and the kept version is the page.", proven_live=proven_live,
                            details={"experiment_id": experiment_id, "kept": keep, "stopped": True, "by_hand": []},
                            object_refs=[{"kind": "experiment", "id": experiment_id, "revision": updated["revision"]}],
                            prior_version=exp["revision"], observed_version=updated["revision"])

"""Promise routing (F21): the `Routes` module of the frozen interface, and the `destination.save` action.

It is the one writer of the Destination record. Every read names its client; a blank client raises NoClient.
`handle` never raises for a refusal, a failure or an unknown outcome: the Result says so. A Command whose
inputs break its action raises records.ContractError from the check, as the frozen interface says.
"""
from __future__ import annotations

from datetime import datetime, timezone

from ...core.contracts import records, tables
from ...core.contracts.interfaces import NoClient, StaleRevision
from . import rules

SAVE = "destination.save"
REPAIR = "Send the destination with approved rule sections and one version letter for each version."


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _plain(text):
    """One plain line for a Result message: no line breaks, at most 300 characters."""
    return " ".join(str(text).split())[:300]


class Routes:
    """Which page answers which click (F21). The store is F04's Records interface (`ufa.core.contracts.interfaces`)."""
    module = "routes"

    def __init__(self, store, *, now=None):
        self.store = store
        self.now = now or (lambda: datetime.now(timezone.utc))

    # ---- the frozen interface -----------------------------------------------------------------------------
    def resolve(self, client_id, run_id, labels):
        """A `resolved_source` shape from the labels on a link. Labels that disagree or are not known give
        the approved default, marked so (or `unknown` when the owner has approved no default)."""
        _named(client_id)
        return rules.resolve_source(self.store.find(client_id, "destination", run_id=run_id), labels)

    def choose_page(self, destination, click):
        """A `page_choice` shape. A pure function: the same click always gets the same page."""
        return rules.choose_page(destination, click)

    def page_versions(self, destination, page_key, test):
        """A `page_versions` shape: which versions take this page's visitors while `test`, the page's own
        Experiment or None, runs. No other page's visitors are ever split."""
        return rules.page_versions(destination, page_key, test)

    def links(self, client_id, run_id):
        """The link list: `link` shapes, each to that page's own address. None when there is none."""
        _named(client_id)
        found = [link for destination in self.store.find(client_id, "destination", run_id=run_id)
                 for link in rules.links_for(destination)]
        return found or None

    # ---- the one action -----------------------------------------------------------------------------------
    def handle(self, command):
        """The checked Result of one checked Command."""
        records.check("command", command)
        at = records.time_text(self.now())
        action = tables.actions().get(command["action"])
        if action is None or action["module"] != self.module or command["action"] != SAVE:
            return records.result_for(command, "refused", "This is not something this part can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        return self._save(command, at)

    def _refused(self, command, at, message):
        return records.result_for(command, "refused", _plain(message), at, failure_code="invalid_input",
                                  recovery_action=REPAIR)

    def _stale(self, command, at, message, prior=None, observed=None):
        return records.result_for(command, "refused", _plain(message), at, failure_code="stale_revision",
                                  retry="after_fresh_diff", recovery_action="Look at the present version first.",
                                  prior_version=prior, observed_version=observed)

    def _new_id(self, command):
        """(destination_id, problem): a new destination takes the id its command names as the target."""
        asked, target = command["inputs"]["destination_id"], command["target"]
        if asked is None:
            if target["kind"] != "destination":
                return None, "A new destination is named by the command's target, whose kind must be destination."
            return target["id"], None
        if target["kind"] != "destination" or target["id"] != asked:
            return None, "The command's target and destination_id must name the same destination."
        return asked, None

    def _input_problems(self, inputs):
        problems, seen = [], set()
        for page in inputs["pages"]:
            key = page["page_key"]
            if key in seen:
                problems.append(f"pages names the page {key} twice.")
            seen.add(key)
            problems.extend(f"Page {key}: {problem}" for problem in rules.rule_problems(page["rules"]))
            letters = [version["version"] for version in page["versions"]]
            if len(set(letters)) != len(letters):
                problems.append(f"Page {key} has two versions both called {letters[0]}; a page has one version A "
                                "and at most one version B.")
            if letters != ["A"] and letters != ["A", "B"]:
                problems.append(f"Page {key} lists its versions as {', '.join(letters)}; a page starts at version A "
                                "and may add version B.")
            tag = page["rules"].get("audience_tag") if isinstance(page["rules"], dict) else None
            if tag is not None and tag not in inputs["approved_tags"]:
                problems.append(f"Page {key}: the tag {tag} is not one the owner approved for this campaign.")
        return problems

    def _save(self, command, at):
        inputs, scope = command["inputs"], {key: command[key] for key in records.SCOPE}
        destination_id, problem = self._new_id(command)
        if problem:
            return self._refused(command, at, problem)
        problems = self._input_problems(inputs)
        if problems:
            return self._refused(command, at, " ".join(problems))
        try:
            with self.store.transaction(scope["client_id"]):
                existing = self.store.get(scope["client_id"], "destination", destination_id)
                if existing is not None and existing["run_id"] != scope["run_id"]:
                    return self._refused(command, at, f"The destination {destination_id} belongs to another campaign.")
                current = existing["revision"] if existing else 0
                if command["expected_revision"] != current:
                    return self._stale(command, at, "It has changed since you last saw it.",
                                       command["expected_revision"], current)
                revision = current + 1
                record = {
                    "schema_version": records.SCHEMA_VERSION, **scope,
                    "destination_id": destination_id, "revision": revision,
                    "promise_id": inputs["promise_id"], "target": inputs["target"],
                    "link_version": revision, "source_precision": rules.destination_precision(inputs["pages"]),
                    "approved_default": {"target": inputs["target"], "approval_id": inputs["default_approval_id"]},
                    "approved_tags": list(inputs["approved_tags"]), "default_page_key": inputs["default_page_key"],
                    "pages": inputs["pages"],
                }
                records.check("destination", record)
                saved = self.store.put("destination", record)
        except records.ContractError as exc:
            return self._refused(command, at, str(exc))
        except StaleRevision as exc:
            return self._stale(command, at, str(exc) or "It has changed since you last saw it.")
        links = rules.links_for(saved)
        return records.result_for(
            command, "done", f"Saved destination {destination_id} at revision {saved['revision']} with "
                             f"{rules.plural(len(links), 'link')}.", at,
            details={"destination_id": destination_id, "revision": saved["revision"], "links": links},
            object_refs=[{"kind": "destination", "id": destination_id, "revision": saved["revision"]}],
            prior_version=existing["revision"] if existing else None, observed_version=saved["revision"])

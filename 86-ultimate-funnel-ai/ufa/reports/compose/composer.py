"""The weekly and monthly report composer (F48): one Report for a client's campaigns in a fixed period.

A stored report is a snapshot and is never changed: asking again returns it as it is. One taken before
the period's late records could arrive is followed, once they have, by a labelled correction that
names it. When a source is stale or missing, or a total is not known, the recommendation is withheld
and the explanation takes its place, in `action` and in the owner's message.
"""
from __future__ import annotations

import hashlib
import html
from datetime import datetime, timedelta, timezone

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NoClient, Refusal

from . import figures as figlib
from . import periods

CHANNELS = ("email", "telegram", "chat", "command_center")
WITHHELD = "Recommendation withheld: "
MESSAGE_KIND = "report_message"  # the stored record of what one scheduled period's message says
DETAIL_ONLY = ("cohort_verified_outcomes", "unattributed_outcomes")  # in the detail view, not in the short note


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _checked_id(value, where):
    schema, file = validate.resolve("common.json#/$defs/id", "common.json")
    found = validate.problems(value, schema, file, where)
    if found:
        raise Refusal("; ".join(str(problem) for problem in found))
    return value


def _sentence(text):
    text = figlib.clean(text)
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else text + "."


def _merge_freshness(rows):
    """One freshness row per source: the worst state and the latest last-good time."""
    rank, order, merged = {"fresh": 0, "stale": 1, "missing": 2}, [], {}
    for row in rows:
        name = row["source"]
        if name not in merged:
            merged[name] = dict(row)
            order.append(name)
        elif rank[row["state"]] > rank[merged[name]["state"]]:
            merged[name]["state"] = row["state"]
        times = [moment for moment in (merged[name]["last_good_at"], row["last_good_at"]) if moment]
        merged[name]["last_good_at"] = max(times) if times else None
    return [records.check_shape("freshness", merged[name]) for name in order]


class ReportComposer:
    """Builds Report records (F48) from the metrics, reconciliation and recommendation interfaces."""

    def __init__(self, store, metrics, reconciliation, recommendations, host, *, now=None,
                 binding=None, access=None, binding_id=None, timezone=None, currency=None,
                 recipient_ref="owner-1", channel="email", event_delay_allowance_hours=6,
                 attribution_rule_version="1.0", location_id=None, move=None):
        if access is not None and binding_id is None:
            raise Refusal("an access module is read by binding_id, never by name")
        if channel not in CHANNELS:
            raise Refusal(f"the report channel must be one of {', '.join(CHANNELS)}")
        if isinstance(event_delay_allowance_hours, bool) or not isinstance(event_delay_allowance_hours, int) \
                or event_delay_allowance_hours < 0:
            raise Refusal("the event delay allowance is whole hours, nought or more")
        self.store, self.metrics, self.reconciliation, self.recommendations, self.host = \
            store, metrics, reconciliation, recommendations, host
        self._now, self._move = now or (lambda: datetime.now(timezone.utc)), move
        self._binding, self._access, self._binding_id = binding, access, binding_id
        self._timezone, self._currency, self._location_id = timezone, currency, location_id
        self._recipient_ref = _checked_id(recipient_ref, "recipient_ref")
        self._channel = channel
        self._allowance = event_delay_allowance_hours
        self._attribution = figlib.clean(attribution_rule_version, 40) or "1.0"

    # ---- sources of facts -----------------------------------------------------------------------
    def _binding_for(self, client_id):
        binding = self._access.binding(client_id, self._binding_id) if self._access is not None else self._binding
        if binding is not None and binding.get("client_id") not in (None, client_id):
            return None
        return binding

    def _writable(self, client_id, run_id):
        """A report leaves out a campaign that has left this side: its file and records are writes (F116-A2)."""
        return self._move is None or self._move.is_writable(client_id, run_id)

    def _campaigns(self, client_id, binding):
        found = [record for record in self.store.find(client_id, "campaign")
                 if record.get("client_id") == client_id and self._writable(client_id, record["run_id"])]
        wanted = binding["location_id"] if binding is not None else self._location_id
        if wanted is not None:
            found = [record for record in found if record["location_id"] == wanted]
        elif len({record["location_id"] for record in found}) > 1:
            raise Refusal("this client has campaigns in more than one location; name the one to report on")
        if len({record["workspace_id"] for record in found}) > 1:
            raise Refusal("this client's campaigns are in more than one workspace")
        runs, seen = [], set()
        for record in found:
            if record["run_id"] not in seen:
                seen.add(record["run_id"])
                runs.append(record)
        return runs

    def _profile(self, client_id, binding, campaigns):
        if binding is not None:
            timezone_name, currency = binding["timezone"], binding["currency"]
            workspace_id, location_id = binding["workspace_id"], binding["location_id"]
        else:
            timezone_name = self._timezone or "UTC"
            currency = self._currency
            workspace_id, location_id = campaigns[0]["workspace_id"], campaigns[0]["location_id"]
        periods.local_zone(timezone_name)
        if currency is not None and not binding:
            schema, file = validate.resolve("common.json#/$defs/currency", "common.json")
            found = validate.problems(currency, schema, file, "currency")
            if found:
                raise Refusal("; ".join(str(problem) for problem in found))
        return {"workspace_id": workspace_id, "location_id": location_id, "timezone": timezone_name,
                "currency": currency, "recipient_ref": self._recipient_ref, "channel": self._channel}

    def _recommendation(self, client_id, runs):
        for run_id in runs:
            if not self._writable(client_id, run_id):
                continue  # asking for the next change stores it
            record = self.recommendations.next_change(client_id, run_id)
            if record is None:
                continue
            records.check("stored_record", record)
            if record["kind"] != "recommendation" or record["client_id"] != client_id:
                raise Refusal("a recommendation must be a stored_record of kind recommendation for this client")
            if record["run_id"] != run_id:
                continue
            return records.check_shape("recommendation", record["body"])
        return None

    def _figures(self, client_id, runs, period):
        return figlib.derive(figlib.combine(
            [figure for run_id in runs for figure in self.metrics.figures(client_id, run_id, period) or ()]))

    def _stored(self, client_id, location_id, period):
        """The snapshot in force for a period: the one no correction names."""
        found = [r for r in self.store.find(client_id, "report") if r["period"] == period and r["location_id"] == location_id
                 and (r["recipient_ref"], r["channel"]) == (self._recipient_ref, self._channel)]
        corrected = {r["corrects_report_id"] for r in found}
        return next((r for r in found if r["report_id"] not in corrected), None)

    def _settled(self, report):
        """Whether it was taken after its period's late records had their time to arrive."""
        return periods.parse_time(report["cutoff"]) >= periods.parse_time(report["period"]["end"]) + timedelta(hours=self._allowance)

    # ---- one report -----------------------------------------------------------------------------
    def _build(self, client_id, period, *, corrects_report_id=None):
        _named(client_id)
        start, end = periods.checked_period(period)
        normal_period = {"start": period["start"], "end": period["end"]}
        binding = self._binding_for(client_id)
        if binding is None and (self._access is not None or self._binding is not None):
            return None
        campaigns = self._campaigns(client_id, binding)
        if not campaigns:
            return None
        runs = [campaign["run_id"] for campaign in campaigns]
        profile = self._profile(client_id, binding, campaigns)
        timezone_name = profile["timezone"]

        if corrects_report_id is not None:
            _checked_id(corrects_report_id, "corrects_report_id")
            prior = self.store.get(client_id, "report", corrects_report_id)
            if prior is None or prior["location_id"] != profile["location_id"]:
                raise Refusal("a correction must name a report already stored for this client and location")
            if prior["period"] != normal_period:
                raise Refusal("a correction must name a report for the same period")

        now = periods.as_utc(self._now())
        allowance_end = end + timedelta(hours=self._allowance)
        location_id = profile["location_id"]
        if corrects_report_id is None:
            in_force = self._stored(client_id, location_id, normal_period)
            if in_force is not None and now >= allowance_end and not self._settled(in_force):
                corrects_report_id = in_force["report_id"]  # it was taken while records could still arrive
            elif in_force is not None:
                return self._told(client_id, in_force, profile)
        seed = "|".join([client_id, location_id, self._recipient_ref, self._channel, normal_period["start"],
                         normal_period["end"], timezone_name, corrects_report_id or ""])
        report_id = "report-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24]
        existing = self.store.get(client_id, "report", report_id)
        if existing is not None:
            return self._told(client_id, existing, profile)

        metrics = self._figures(client_id, runs, normal_period)
        diagnostics, freshness_rows = [], []
        for run_id in runs:
            result = records.check_shape("reconciliation", self.reconciliation.reconcile(client_id, run_id, normal_period))
            diagnostics.append({"run_id": run_id, **result})
            for source in result["sources"]:
                freshness_rows.append(records.check_shape("freshness", {
                    "source": source["name"], "last_good_at": source["read_at"] if source["state"] != "missing" else None,
                    "state": source["state"]}))
        freshness = _merge_freshness(freshness_rows)
        if not freshness:
            freshness = [records.check_shape("freshness", {"source": "no_source", "last_good_at": None, "state": "missing"})]

        missing = []
        for figure in metrics:
            if figure["value"] is None and not figlib.cannot_divide(figure):
                missing.append(figlib.clean(f"{figlib.label(figure['name'])}: {figlib.why_not(figure)}"))
        for result in diagnostics:
            for gap in result["gaps"]:
                if figlib.clean(gap) not in missing:
                    missing.append(figlib.clean(gap))
        if not metrics:
            missing.append("no figures reported for this period")
        if freshness[0]["source"] == "no_source":
            missing.append("no source reported: not counted")
        if now < allowance_end:
            missing.append(figlib.clean(
                f"records may still arrive: the event delay allowance ends {records.time_text(allowance_end)}"))
        missing = list(dict.fromkeys(missing))

        reasons = []
        for row in freshness:
            if row["state"] == "stale":
                reasons.append(f"source {row['source']} is stale")
            elif row["state"] == "missing" and row["source"] != "no_source":
                reasons.append(f"source {row['source']} is missing")
        for result in diagnostics:
            if not result["trusted"]:
                reasons.append(f"the reconciliation for {result['run_id']} is not trusted")
        reasons.extend(missing)
        seen = set()
        reasons = [reason for reason in reasons if not (reason in seen or seen.add(reason))]

        recommendation = self._recommendation(client_id, runs)
        if reasons:
            action = figlib.clean(WITHHELD + "; ".join(reasons))
        elif recommendation is not None:
            action = figlib.clean(recommendation["action"])
        else:
            action = None

        delivery_key = f"{report_id}:{self._recipient_ref}"
        if len(delivery_key) > 128:
            delivery_key = "report-" + hashlib.sha256(delivery_key.encode("utf-8")).hexdigest()[:32]
        fields = {
            "client_id": client_id, "workspace_id": profile["workspace_id"], "location_id": location_id,
            "report_id": report_id, "revision": 1, "run_ids": runs, "period": normal_period,
            "cutoff": records.time_text(now), "timezone": timezone_name, "metrics": metrics, "freshness": freshness,
            "missing_counts": missing, "action": action, "recipient_ref": self._recipient_ref,
            "channel": self._channel, "delivery_key": delivery_key, "provider_status": "not_sent",
            "corrects_report_id": corrects_report_id,
        }
        told = self._told(client_id, self._report(fields, f"reports/{report_id}.html"), profile)
        content = self._render_detail(fields, {**told, "diagnostics": diagnostics, "next_run": periods.next_monday_run(now, timezone_name)})
        kept = self.host.keep_file(client_id, runs[0], f"reports/{report_id}.html", content.encode("utf-8"))
        return {**told, "report": self.store.put("report", self._report(fields, kept))}

    def _told(self, client_id, report, profile):
        """A report with its comparison and its sentences, both read from stored reports where there are any."""
        before = periods.previous_comparison(report["period"], report["timezone"])
        snapshot = self._stored(client_id, report["location_id"], before)
        figures = snapshot["metrics"] if snapshot and self._settled(snapshot) else self._figures(client_id, report["run_ids"], before)
        currency = profile["currency"] or next((f["currency"] for f in report["metrics"] if f["currency"]), None)
        previous, comparisons, sentences = {figure["name"]: figure for figure in figures}, {}, []
        for figure in report["metrics"]:
            compared = comparisons[figure["name"]] = figlib.comparison_text(figure, previous.get(figure["name"]), currency)
            if figure["name"] not in DETAIL_ONLY:
                sentences.append(_sentence(", ".join(part for part in (figlib.figure_line(figure, currency), compared) if part)))
        recommendation = self._recommendation(client_id, report["run_ids"])
        if recommendation is not None and figlib.clean(recommendation["action"]) != report["action"]:
            recommendation = None  # withheld, or no longer the one this report gave
        if report["action"] is None:
            sentences.append("There is no recommendation yet.")
        elif report["action"].startswith(WITHHELD):
            sentences.append(_sentence(report["action"]))
        else:
            sentences.append(_sentence(f"I recommend: {report['action']}"))
            if recommendation is not None:
                sentences.append(_sentence(recommendation["reason"]))
        return {"report": report, "comparison_period": before, "previous": previous, "comparisons": comparisons,
                "sentences": sentences, "recommendation": recommendation, "currency": currency}

    def _report(self, fields, text_file):
        return records.new("report", **fields, text_file=text_file)

    def compose(self, client_id, period, *, corrects_report_id=None):
        """The one Report for all of a client's campaigns in one fixed period (F48), or None when none."""
        built = self._build(client_id, period, corrects_report_id=corrects_report_id)
        return None if built is None else built["report"]

    # ---- detail view, written to the workspace as the report's text_file -------------------------
    def _render_detail(self, fields, extras):
        esc = html.escape
        report = fields
        first, last = periods.local_range(report["period"], report["timezone"])
        title = "Correction to the report" if report["corrects_report_id"] else "Report"
        parts = [
            "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">",
            f"<title>{esc(title)}</title></head><body>",
            f"<h1>{esc(title)}</h1>",
            f"<p>Client: {esc(report['client_id'])}. Report: {esc(report['report_id'])} (revision {report['revision']}).</p>",
        ]
        if report["corrects_report_id"]:
            parts.append(f"<p>Correction to report {esc(report['corrects_report_id'])}.</p>")
        parts.append(
            f"<p>Period: {esc(report['period']['start'])} to {esc(report['period']['end'])} UTC "
            f"({first.isoformat()} to {last.isoformat()}, {esc(report['timezone'])}). Start included, end excluded.</p>")
        parts.append(
            f"<p>Comparison period: {esc(extras['comparison_period']['start'])} to "
            f"{esc(extras['comparison_period']['end'])} UTC.</p>")
        parts.append(
            f"<p>Cutoff: {esc(report['cutoff'])}. Event delay allowance: {self._allowance} hours. "
            f"Attribution rule version: {esc(self._attribution)}.</p>")
        parts.append(f"<p>Campaigns: {esc(', '.join(report['run_ids']))}.</p>")

        parts.append("<h2>What the numbers say</h2><table><tr><th>Metric</th><th>This period</th><th>Count</th>"
                     "<th>Denominator</th><th>Currency</th><th>Source</th><th>Note</th><th>Period before</th><th>Change</th></tr>")
        for figure in report["metrics"]:
            before = extras["previous"].get(figure["name"])
            before_text = figlib.value_text(before, extras["currency"]) if before and before.get("value") is not None else "no baseline"
            change = extras["comparisons"].get(figure["name"]) or ""
            cells = [figlib.label(figure["name"]), figlib.value_text(figure, extras["currency"]) or (figure.get("note") or "not counted"),
                     figure.get("count"), figure.get("denominator"), figure.get("currency"), figure.get("source"),
                     figure.get("note"), before_text, change]
            parts.append("<tr>" + "".join(f"<td>{esc('' if cell is None else str(cell))}</td>" for cell in cells) + "</tr>")
        parts.append("</table>")

        parts.append("<h2>Source freshness and records</h2><table><tr><th>Campaign</th><th>Source</th><th>State</th>"
                     "<th>Last read or last good</th><th>Total</th><th>Spend</th><th>Given by owner</th></tr>")
        for result in extras["diagnostics"]:
            for source in result["sources"]:
                spend = source.get("spend")
                spend_text = "" if spend is None else f"{spend['amount_minor']} {spend['currency']} minor units"
                cells = [result["run_id"], source["name"], source["state"], source.get("read_at"),
                         source.get("total"), spend_text, source.get("given_by_owner")]
                parts.append("<tr>" + "".join(f"<td>{esc('' if cell is None else str(cell))}</td>" for cell in cells) + "</tr>")
        parts.append("</table>")
        parts.append("<p>Sources this report relies on: " + esc(", ".join(
            f"{row['source']} {row['state']}" for row in report["freshness"])) + ".</p>")
        for result in extras["diagnostics"]:
            parts.append(
                f"<p>Campaign {esc(result['run_id'])} reconciliation: trusted {'yes' if result['trusted'] else 'no'}; "
                f"unmatched {len(result['unmatched'])}; gaps {esc('; '.join(result['gaps']) or 'none')}; "
                f"corrections {esc('; '.join(result['corrections']) or 'none')}.</p>")

        parts.append("<h2>Missing counts</h2>")
        if report["missing_counts"]:
            parts.append("<ul>" + "".join(f"<li>{esc(line)}</li>" for line in report["missing_counts"]) + "</ul>")
        else:
            parts.append("<p>None.</p>")

        parts.append("<h2>Recommendation</h2>")
        if report["action"]:
            parts.append(f"<p>{esc(report['action'])}</p>")
        else:
            parts.append("<p>There is no recommendation yet.</p>")
        if extras["recommendation"]:
            body = extras["recommendation"]
            parts.append(f"<p>Reason: {esc(body['reason'])} Affected group: {esc(body['affected_group'])}.</p>")

        parts.append(
            f"<p>Delivery: recipient {esc(report['recipient_ref'])} by {esc(report['channel'])}, key "
            f"{esc(report['delivery_key'])}; status {esc(report['provider_status'])} (preview; not sent yet).</p>")
        parts.append(
            f"<p>Next scheduled run: {esc(extras['next_run'])} (Monday 9 am {esc(report['timezone'])}).</p>")
        parts.append("</body></html>")
        return "\n".join(parts)

    # ---- the scheduled Monday owner message ------------------------------------------------------
    def _message_text(self, parts, windows):
        blocks = []
        for title, built in parts:
            first, last = periods.local_range(built["report"]["period"], windows["timezone"])
            blocks.append(f"{title} ({first.isoformat()} to {last.isoformat()}, {windows['timezone']}): "
                          + " ".join(built["sentences"]))
        notes = []
        if windows["overlap"]:
            first, last = periods.local_range(windows["overlap"], windows["timezone"])
            notes.append(f"The week overlaps the month on {first.isoformat()} to {last.isoformat()} (local dates); "
                         "results from those days are in both summaries, so the two are not to be added together.")
        notes.append("Detailed view: " + ", ".join(built["report"]["text_file"] for _, built in parts) + ".")
        notes.append(f"Next summary: {windows['next_scheduled_for']} (Monday 9 am {windows['timezone']}).")
        return "\n\n".join([*blocks, *notes])

    def scheduled_summary(self, client_id, *, as_of=None):
        """Send the Monday 9 am note once for its scheduled period; first Monday adds the month in one message."""
        _named(client_id)
        at = periods.as_utc(self._now() if as_of is None else as_of)
        binding = self._binding_for(client_id)
        if binding is None and (self._access is not None or self._binding is not None):
            return None
        timezone_name = binding["timezone"] if binding is not None else (self._timezone or "UTC")
        windows = periods.scheduled_windows(at, timezone_name)
        if not windows["due"]:
            return {"sent": False, "due": False, "kind": windows["kind"], "scheduled_for": windows["scheduled_for"],
                    "next_scheduled_for": windows["next_scheduled_for"], "message_key": None, "message": None,
                    "reports": [], "answer": None, "overlap": windows["overlap"]}
        key = periods.message_key(client_id, f"monday:{windows['monday']}")
        said = self.store.get(client_id, MESSAGE_KIND, key)
        if said is None:
            wanted = [("Last week", windows["weekly"])] + ([("Last month", windows["monthly"])] if windows["first_monday"] else [])
            parts = [(title, self._build(client_id, period)) for title, period in wanted]
            if any(built is None for _, built in parts):
                return None
            first = parts[0][1]["report"]
            # Kept before it is said, so a run that breaks off says the same words again, under the same key.
            said = self.store.put(MESSAGE_KIND, records.new(
                "stored_record", client_id=client_id, workspace_id=first["workspace_id"], location_id=first["location_id"],
                run_id=None, kind=MESSAGE_KIND, record_id=key, revision=1,
                body={"text": self._message_text(parts, windows), "report_ids": [built["report"]["report_id"] for _, built in parts],
                      "answer": None}))
        answer = said["body"]["answer"]
        if answer is None or answer["state"] != "sent":  # the host says one key once, so asking again is safe
            answer = self.host.message_owner(client_id, said["body"]["text"], message_key=key)
            if answer != said["body"]["answer"]:
                said = self.store.put(MESSAGE_KIND, {**said, "revision": said["revision"] + 1, "body": {**said["body"], "answer": answer}})
        return {"sent": answer["state"] == "sent", "due": True, "kind": windows["kind"], "scheduled_for": windows["scheduled_for"],
                "next_scheduled_for": windows["next_scheduled_for"], "message_key": key, "message": said["body"]["text"],
                "reports": [self.store.get(client_id, "report", report_id) for report_id in said["body"]["report_ids"]],
                "answer": answer, "overlap": windows["overlap"]}

"""Graphics production (F13): one cost reservation and one submit path in front of Skills 45, 66 and 74.

`picture.make` carries out the ordered render:
  1. the Creative (F12) is read for this client's campaign; the owner's `paid_asset_budget` yes
     is checked again for this creative revision and this cost limit (F03);
  2. the picture brief (stored record kind `picture_brief`, written by the prompt-author stage
     from Skill 45's direction) gives the authored prompt, band, exact on-image words, placements
     and style-reference flag. Without a brief a Skill 45 direction scaffold is built from the
     Creative's own words and is never padded: if it is too thin the band check refuses it;
  3. the requested size must fit every named placement (square feed render is 1:1; story/reel 9:16);
  4. the unique job key is sha256 over client, creative, creative revision, exact prompt, width and
     height. An existing job for that key is never reserved or submitted again: with a task id its
     answer comes back as it is; without one the outcome is unknown and must be reconciled;
  5. Skill 66 chooses the model; Skill 74 prompt-budget gives the prompt maximum and band; the
     adapter refuses an unknown maximum, a prompt outside the model's 80-100 percent band, or a
     band that has no compatible interval with the older 3,500-18,000 requirement; Skill 45
     `diu_validator.py prompt-band` independently checks the same prompt on the same model;
  6. Skill 74 price gives the estimate; it must fit inside the approved cost limit;
  7. the cost limit is reserved once under the job key (store record kind `picture_job`, one writer
     per job through a lease), then Skill 74 submit is called once in active mode. A queued task
     id is saved; a refusal is told; an order with no answer is `unknown` and is never resent.

`picture.collect` resumes polling one saved task through Skill 74 wait (never submit), saves the
file through Skill 74 save once and verifies the exact ordered width x height and placement.
"""
from __future__ import annotations

import copy
import hashlib
import os

from ufa.core.contracts import interfaces, records
from ufa.adapters.graphics import billing, render

MODULE = "graphics"
JOBS_KIND = "picture_job"
BRIEF_KIND = "picture_brief"
BANDS = ("text_bearing_long", "visual_long", "medium", "short_draft")
OLD_PROMPT_MIN, OLD_PROMPT_MAX = 3500, 18000   # the older graphics helpers' requirement
DEFAULT_PLACEMENTS = ("facebook_feed",)
DEFAULT_MODEL_REQUEST = "a Facebook feed ad creative with baked text"
POLL_SECONDS = 30
LEASE_SECONDS = 300
SUBMIT_TIMEOUT = 300
PROMPT_TIMEOUT = 120

NEGATIVE_BLOCK = (
    "NEGATIVE BLOCK - DO NOT: do not render garbled, misspelled or invented text; render this exact "
    "string, letter-for-letter, correctly spelled. Do not redraw, recolor or restyle any logo, monogram "
    "or tagline lockup. Do not produce anatomical artifacts such as a fused hand, extra limb or malformed "
    "fingers. Do not let a busy, cluttered background compete behind any text zone. Do not leave a "
    "placeholder or bracketed token visible. Do not default to a mono-cast skin tone or lighten deep "
    "skin. Do not add a watermark, emoji, clipart or a system default font. Do not drift off-brand or "
    "off-palette."
)


def _line(text):
    """One plain line for a Result or a record, never a newline."""
    return " ".join(str(text).split())[:300]


def _prompt_text(creative, copy):
    """A Skill 45 direction scaffold built from the Creative's own words. Real specification only:
    nothing is repeated or stretched to reach a character count."""
    words = "; ".join(f'"{line}"' for line in copy)
    return "\n".join([
        "ASSET: ad creative | BAND: text_bearing_long",
        f"SUBJECT + SCENE: {creative['approved_text']}",
        f"HEADLINE: {creative['headline']}",
        f"EXACT ON-IMAGE WORDS: {words} (render this exact string, letter-for-letter, correctly spelled)",
        f"GOAL: {creative['goal']}",
        f"AUDIENCE: {creative['audience']}",
        f"USAGE: {creative['usage_scope']}",
        "COMPOSITION GRID: one clear focal subject with generous negative space and safe margins on every "
        "edge for the square feed crop.",
        "LIGHTING + COLOUR: natural key light, restrained palette, clean contrast behind the text zone.",
        "STYLE BLOCK: brand hex colours only, no generic stock look and no default platform typography.",
        NEGATIVE_BLOCK,
    ]).strip()


def job_key_for(client_id, creative_id, revision, prompt, width, height):
    """The unique job key: client, creative, exact prompt, size and revision."""
    payload = {"client_id": client_id, "creative_id": creative_id, "creative_revision": revision,
               "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
               "width": width, "height": height}
    return hashlib.sha256(records.canonical(payload).encode("utf-8")).hexdigest()


def _brief_problems(body):
    problems = []
    if not isinstance(body.get("creative_id"), str) or not body["creative_id"]:
        problems.append("creative_id")
    if isinstance(body.get("creative_revision"), bool) or not isinstance(body.get("creative_revision"), int):
        problems.append("creative_revision")
    if body.get("band") not in BANDS:
        problems.append("band")
    if not isinstance(body.get("prompt"), str) or not body["prompt"].strip():
        problems.append("prompt")
    copy = body.get("copy")
    if not isinstance(copy, list) or not copy or not all(isinstance(x, str) and x.strip() for x in copy):
        problems.append("copy")
    placements = body.get("placements")
    if not isinstance(placements, list) or not placements or not all(isinstance(x, str) and x for x in placements):
        problems.append("placements")
    if "style_ref" in body and not isinstance(body["style_ref"], bool):
        problems.append("style_ref")
    if "model_request" in body and (not isinstance(body["model_request"], str) or not body["model_request"].strip()):
        problems.append("model_request")
    return problems


def prompt_limit_problem(envelope, prompt):
    """None when the prompt sits in a verified, compatible band for the selected model."""
    data = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
    max_chars = data.get("max")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars <= 0 or data.get("max_known") is False:
        return "the model's prompt maximum is unknown; refusing to send a prompt with no verified maximum"
    chars = len(prompt)
    reported = data.get("chars")
    if isinstance(reported, int) and reported != chars:
        return f"the prompt limit check counted {reported} characters, not the {chars} it was given"
    floor = -(-max_chars * 80 // 100)
    compatible_low, compatible_high = max(OLD_PROMPT_MIN, floor), min(OLD_PROMPT_MAX, max_chars)
    if compatible_low > compatible_high:
        return (f"no compatible prompt band: the model's 80-100 percent band is {floor}-{max_chars} chars "
                f"and the older requirement is {OLD_PROMPT_MIN}-{OLD_PROMPT_MAX} chars")
    if chars < floor:
        return (f"prompt is {chars} chars, below the {floor}-char floor (80 percent of {max_chars}); "
                "add genuine specification, never padding")
    if chars > max_chars:
        return f"prompt is {chars} chars, above the {max_chars}-char maximum; cut {chars - max_chars} chars"
    status = data.get("status")
    if status in ("UNKNOWN_MAX", "BELOW_FLOOR", "ABOVE_MAX", "NO_PROMPT_FIELD", "POLICY_UNAVAILABLE", "ABOVE_TARGET"):
        return f"the prompt limit check answers {status}"
    if envelope.get("state") == "fail":
        return "the prompt limit check refused the prompt: " + (billing.error_line(envelope) or "no reason given")
    if status not in ("PASS", "BELOW_TARGET", "VERBATIM_EXEMPT", "CEILING_ONLY", "TRIM", "OK"):
        return f"the prompt limit check answers {status!r}"
    return None


def price_plan(envelope, cost_limit, rate):
    """(problem, estimated money for one render). The estimate must fit inside the approved limit."""
    data = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
    required = data.get("preflight_required")
    if isinstance(required, bool) or not isinstance(required, (int, float)) or required < 0:
        required = data.get("credits_estimate")
    if isinstance(required, bool) or not isinstance(required, (int, float)) or required < 0:
        return "the render price could not be determined", None
    if cost_limit.get("currency") != "USD":
        return "the cost limit must be in USD to compare against KIE credits", None
    if rate is None:
        return "the KIE credit rate is unavailable, so the cost limit cannot be checked", None
    estimate = billing.money_from_credits(required, rate)
    if estimate is None:
        return "the estimated render cost could not be turned into money", None
    if estimate["amount_minor"] > cost_limit["amount_minor"]:
        return (f"the estimated render cost is {estimate['amount_minor']} minor {estimate['currency']}, above "
                f"the approved cost limit of {cost_limit['amount_minor']}"), None
    return None, estimate


def _first_problem(text):
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    for line in lines:
        if "FATAL" in line or "AF-" in line or "FAIL" in line:
            return _line(line)
    return _line(lines[-1]) if lines else ""


class Graphics:
    """The `graphics` module (F01 `Module`): `picture.make` and `picture.collect`."""

    module = MODULE

    def __init__(self, *, host, store, authority, now):
        self.host, self.store, self.authority, self.now = host, store, authority, now

    def handle(self, command):
        records.check("command", command)
        at = records.time_text(self.now())
        if command["action"] == "picture.make":
            return self._make(command, at)
        if command["action"] == "picture.collect":
            return self._collect(command, at)
        return records.result_for(command, "refused", "This is not something this part can do.", at,
                                  failure_code="unsupported", recovery_action="Ask for it in another way.")

    # ---- small result makers -------------------------------------------------------------------
    def _creative_ref(self, creative):
        return {"kind": "creative", "id": creative["creative_id"], "revision": creative["revision"]}

    def _done(self, command, at, details, message, creative, *, evidence=None):
        return records.result_for(command, "done", _line(message), at, details=details,
                                  object_refs=[self._creative_ref(creative)],
                                  observed_version=creative["revision"], prior_version=creative["revision"],
                                  evidence=evidence)

    def _refused(self, command, at, code, message, *, retry="never", recovery_action=None, object_refs=None):
        return records.result_for(command, "refused", _line(message), at, failure_code=code, retry=retry,
                                  recovery_action=_line(recovery_action or "Correct the request and send it again."),
                                  object_refs=object_refs or [])

    def _failed(self, command, at, code, message, *, recovery_action, retry="never", object_refs=None, evidence=None):
        return records.result_for(command, "failed", _line(message), at, failure_code=code, retry=retry,
                                  recovery_action=_line(recovery_action), object_refs=object_refs or [],
                                  evidence=evidence)

    def _grant(self, command, at, object_ref, cost_limit):
        """The owner's paid-asset budget yes for this exact creative revision and amount, or the refusal."""
        try:
            return self.authority.check(command, "paid_asset_budget", object_ref,
                                        amount=copy.deepcopy(cost_limit)), None
        except interfaces.Refusal as exc:
            return None, self._refused(command, at, getattr(exc, "code", "not_authorized"),
                                       f"Paid render not authorized: {exc}", retry="after_owner",
                                       recovery_action="Ask the owner for a paid-asset budget approval covering this creative and amount.")

    # ---- store helpers ---------------------------------------------------------------------------
    def _save_job(self, job, body):
        nxt = dict(job)
        nxt["revision"] = job["revision"] + 1
        nxt["body"] = copy.deepcopy(body)
        return self.store.put(JOBS_KIND, nxt)

    def _write_receipt(self, client_id, run_id, job_key, record):
        rel = f"pictures/{job_key}/job.json"
        content = records.encode("stored_record", record).encode("utf-8")
        return self.host.keep_file(client_id, run_id, rel, content)

    def _brief(self, client_id, run_id, creative):
        """(brief body or None, refusal tuple or None) for this creative's exact revision."""
        mine = [r for r in self.store.find(client_id, BRIEF_KIND, run_id=run_id)
                if isinstance(r.get("body"), dict) and r["body"].get("creative_id") == creative["creative_id"]]
        exact = [r for r in mine if r["body"].get("creative_revision") == creative["revision"]]
        if len(exact) > 1:
            return None, ("conflict", "There is more than one picture brief for this creative revision.",
                          "never", "Remove the duplicate brief before ordering.")
        if not exact and mine:
            return None, ("stale_revision", "The picture brief is for another revision of this creative.",
                          "after_fresh_diff", "Read the creative and the picture brief again.")
        if not exact:
            return None, None
        body = exact[0]["body"]
        problems = _brief_problems(body)
        if problems:
            return None, ("invalid_input", "The picture brief is malformed: " + ", ".join(problems),
                          "never", "Correct the picture brief before ordering.")
        return body, None

    # ---- picture.make -------------------------------------------------------------------------------
    def _make(self, command, at):
        inputs, client, run = command["inputs"], command["client_id"], command["run_id"]
        creative_id = inputs["creative_id"]
        width, height, cost_limit = inputs["width"], inputs["height"], copy.deepcopy(inputs["cost_limit"])
        target = command["target"]
        if target.get("kind") != "creative" or target.get("id") != creative_id:
            return self._refused(command, at, "invalid_input", "picture.make targets the creative it orders a picture for.")
        creative = self.store.get(client, "creative", creative_id)
        if creative is None:
            return self._refused(command, at, "missing_prerequisite", "The creative record for this picture is not in the store.",
                                 recovery_action="Build the creative record first.")
        if (creative.get("workspace_id"), creative.get("location_id"), creative.get("run_id")) != (
                command["workspace_id"], command["location_id"], run):
            return self._refused(command, at, "missing_prerequisite",
                                 "The creative belongs to another workspace, location or campaign.",
                                 recovery_action="Order the picture for the creative's own campaign.")
        object_ref = self._creative_ref(creative)
        grant, refusal = self._grant(command, at, object_ref, cost_limit)
        if refusal:
            return refusal

        brief, refusal = self._brief(client, run, creative)
        if refusal:
            code, message, retry, recovery = refusal
            return self._refused(command, at, code, message, retry=retry, recovery_action=recovery)
        if brief is None:
            copy_list = [creative["overlay"]]
            prompt = _prompt_text(creative, copy_list)
            band, placements, style_ref = "text_bearing_long", list(DEFAULT_PLACEMENTS), False
            model_request = DEFAULT_MODEL_REQUEST
        else:
            copy_list = [str(x).strip() for x in brief["copy"]]
            prompt = brief["prompt"].strip()
            band, placements = brief["band"], list(brief["placements"])
            style_ref = bool(brief.get("style_ref", False))
            model_request = (brief.get("model_request") or DEFAULT_MODEL_REQUEST).strip()
        fit = render.placements_problem(placements, width, height)
        if fit is not None:
            return self._refused(command, at, "invalid_input", fit,
                                 recovery_action="Order the size that fits each placement; a render is never stretched into another placement.")

        job_key = job_key_for(client, creative_id, creative["revision"], prompt, width, height)
        existing = self.store.get(client, JOBS_KIND, job_key)
        if existing is not None:
            return self._already(command, at, existing, creative)
        folder = self.host.run_folder(client, run)

        # Skill 66 chooses the model; nothing here overrides it.
        try:
            model_id, _selection = billing.select_model(self.host, model_request, folder)
        except billing.SkillError as exc:
            return self._failed(command, at, "unavailable" if exc.code in ("skill_missing", "no_answer") else "check_failed",
                                f"No model was selected: {exc}",
                                recovery_action="Check the model selector and the request; nothing was reserved or sent.")
        # Skill 74 prompt limits on the exact prompt.
        try:
            limit_envelope = billing.prompt_limits(self.host, model_id, prompt, folder)
        except billing.SkillError as exc:
            return self._failed(command, at, "unavailable" if exc.code in ("skill_missing", "no_answer") else "check_failed",
                                f"The prompt limit check gave no answer: {exc}",
                                recovery_action="Check Skill 74 and this box's settings; nothing was reserved or sent.")
        problem = prompt_limit_problem(limit_envelope, prompt)
        if problem:
            return self._failed(command, at, "check_failed", problem,
                                recovery_action="Fix the prompt or choose a model with a compatible, verified prompt band; nothing was reserved or sent.")
        # Skill 45's independent prompt check on the same prompt and model.
        rel_prompt = f"pictures/{job_key}/prompt.txt"
        self.host.keep_file(client, run, rel_prompt, prompt.encode("utf-8"))
        args = ["prompt-band", "--band", band, "--prompt-file", rel_prompt, "--model", model_id]
        for line in copy_list:
            args += ["--copy", line]
        if style_ref:
            args.append("--style-ref")
        try:
            checked = billing.run_skill(self.host, billing.SKILL45, "scripts/diu_validator.py", args,
                                        folder=folder, timeout=PROMPT_TIMEOUT)
        except billing.SkillError as exc:
            return self._failed(command, at, "unavailable", f"Skill 45 is not available: {exc}",
                                recovery_action="Install or repair Skill 45; nothing was reserved or sent.")
        checked = checked if isinstance(checked, dict) else {}
        if checked.get("timed_out") or checked.get("exit_code") != 0:
            detail = _first_problem(checked.get("error_output")) or _first_problem(checked.get("output"))
            return self._failed(command, at, "check_failed",
                                "The independent prompt check failed" + (": " + detail if detail else "."),
                                recovery_action="Re-author the prompt until Skill 45's band check passes; nothing was reserved or sent.")
        # Skill 74 price: the estimate must fit the approved cost limit.
        try:
            price_envelope = billing.render_price(self.host, model_id, folder)
        except billing.SkillError as exc:
            return self._failed(command, at, "unavailable" if exc.code in ("skill_missing", "no_answer") else "check_failed",
                                f"The render price could not be read: {exc}",
                                recovery_action="Check Skill 74 and the price; nothing was reserved or sent.")
        problem, estimate = price_plan(price_envelope, cost_limit, billing.usd_per_credit(self.host))
        if problem:
            return self._failed(command, at, "check_failed", problem,
                                recovery_action="Raise the approved cost limit or change the order; nothing was reserved or sent.")
        # The owner's yes is asked again at the moment of the reserve and submit (F03).
        grant, refusal = self._grant(command, at, object_ref, cost_limit)
        if refusal:
            return refusal

        lease = self.store.take_lease(client, f"picture:{job_key[:40]}", command["command_id"], LEASE_SECONDS)
        if lease is None:
            race = self.store.get(client, JOBS_KIND, job_key)
            if race is not None:
                return self._already(command, at, race, creative)
            return self._refused(command, at, "conflict", "Another operator is ordering this exact render right now.",
                                 retry="after_reconcile",
                                 recovery_action="Wait for that order to finish and read its job before anything else.")
        try:
            body = {
                "job_key": job_key, "creative_id": creative_id, "creative_revision": creative["revision"],
                "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(), "prompt_chars": len(prompt),
                "prompt_max": limit_envelope["data"]["max"], "band": band, "copy": copy_list,
                "usage_scope": creative["usage_scope"],
                "placements": placements, "width": width, "height": height, "model_id": model_id,
                "estimated_cost": estimate, "reserved_cost_limit": cost_limit,
                "grant_id": grant["grant_id"], "approval_id": grant["approval_id"],
                "state": "reserved", "task_id": None, "provider_id": None,
                "file": None, "sha256": None, "cost": None, "credits_consumed": None, "created_at": at,
            }
            with self.store.transaction(client, lease=lease):
                race = self.store.get(client, JOBS_KIND, job_key)
                if race is not None:
                    return self._already(command, at, race, creative)
                job = records.new("stored_record", client_id=client, workspace_id=command["workspace_id"],
                                  location_id=command["location_id"], run_id=run, kind=JOBS_KIND,
                                  record_id=job_key, revision=1, body=body)
                self.store.put(JOBS_KIND, job)
            request = {"model": model_id, "input": {"prompt": prompt,
                                                    "aspect_ratio": render.placement_aspect(placements),
                                                    "resolution": render.resolution_for(width, height)}}
            rel_request = f"pictures/{job_key}/request.json"
            self.host.keep_file(client, run, rel_request, records.canonical(request).encode("utf-8"))
            submitted = billing.submit_once(self.host, rel_request, folder, timeout=SUBMIT_TIMEOUT)
            return self._after_submit(command, at, job, body, submitted, creative, client, run, job_key)
        except interfaces.LostLease:
            return self._refused(command, at, "conflict", "Another holder took over this order; nothing more was written.",
                                 retry="after_reconcile", recovery_action="Read the picture job before anything is sent.")
        finally:
            self.store.give_back(lease)

    def _after_submit(self, command, at, job, body, submitted, creative, client, run, job_key):
        outcome = submitted["outcome"]
        if outcome == "queued":
            body.update(state="submitted", task_id=submitted["task_id"], provider_id=submitted["task_id"],
                        submitted_at=at)
            if isinstance(submitted.get("model_id"), str) and submitted["model_id"]:
                body["model_id"] = submitted["model_id"]
            saved = self._save_job(job, body)
            receipt = self._write_receipt(client, run, job_key, saved)
            return self._done(command, at, {"task_id": body["task_id"], "ready": False, "file": None,
                                            "sha256": None, "cost": None},
                              "The picture was ordered once; its task id is saved and picture.collect resumes polling.",
                              creative, evidence=receipt)
        if outcome == "failed":
            body.update(state="failed", failure="the provider refused the order: " + submitted.get("message", ""),
                        failure_code="provider_refused",
                        failure_recovery="Read what the provider says; a new render needs a changed request and a new approval.")
            saved = self._save_job(job, body)
            receipt = self._write_receipt(client, run, job_key, saved)
            return self._failed(command, at, "provider_refused",
                                "The provider refused the picture order: " + submitted.get("message", "no reason given"),
                                recovery_action="Read what the provider says; this order is never resent as it stands.",
                                object_refs=[self._creative_ref(creative)], evidence=receipt)
        if outcome == "skipped":
            body.update(state="failed", failure="the adapter skipped the order: " + submitted.get("message", ""),
                        failure_code="unavailable",
                        failure_recovery="Turn the KIE adapter on (active mode) and check its settings.")
            saved = self._save_job(job, body)
            receipt = self._write_receipt(client, run, job_key, saved)
            return self._failed(command, at, "unavailable",
                                "Nothing was sent: " + submitted.get("message", "the adapter skipped the order"),
                                recovery_action="Turn the KIE adapter on (active mode) and check its settings; nothing was sent.",
                                object_refs=[self._creative_ref(creative)], evidence=receipt)
        # Sent and no answer: unknown. Never resent, never hidden.
        body.update(state="submitting_uncertain", task_id=None, submitted_at=at)
        saved = self._save_job(job, body)
        receipt = self._write_receipt(client, run, job_key, saved)
        return records.result_for(command, "unknown",
                                  "The picture order was sent and no answer came back; its outcome is unknown.",
                                  at, recovery_action="Read the provider before anything is sent again; this render is never sent a second time.",
                                  object_refs=[self._creative_ref(creative)], evidence=receipt)

    def _already(self, command, at, record, creative):
        body = record["body"]
        if body.get("state") == "failed":
            receipt = self._write_receipt(command["client_id"], command["run_id"], body["job_key"], record)
            return self._failed(command, at, body.get("failure_code") or "provider_refused",
                                body.get("failure") or "This exact render failed earlier.",
                                recovery_action=body.get("failure_recovery") or "Inspect the job; this order is never resent as it stands.",
                                object_refs=[self._creative_ref(creative)], evidence=receipt)
        if body.get("task_id"):
            details = {"task_id": body["task_id"], "ready": body.get("state") == "ready",
                       "file": body.get("file"), "sha256": body.get("sha256"), "cost": body.get("cost")}
            receipt = self._write_receipt(command["client_id"], command["run_id"], body["job_key"], record)
            return self._done(command, at, details, "This exact render was already ordered; it was not ordered again.",
                              creative, evidence=receipt)
        return records.result_for(command, "unknown",
                                  "A render for this exact request was already begun and no task id is stored.",
                                  at, recovery_action="Read the provider and reconcile before anything is sent again; never send this render twice.",
                                  object_refs=[self._creative_ref(creative)])

    # ---- picture.collect ----------------------------------------------------------------------------
    def _collect(self, command, at):
        client, run, task_id = command["client_id"], command["run_id"], command["inputs"]["task_id"]
        found = [r for r in self.store.find(client, JOBS_KIND, run_id=run)
                 if isinstance(r.get("body"), dict) and r["body"].get("task_id") == task_id]
        if not found:
            return self._refused(command, at, "missing_prerequisite",
                                 "There is no ordered picture with this task id for this client and campaign.",
                                 recovery_action="Order the picture with picture.make first, or check the task id.")
        if len(found) > 1:
            return self._refused(command, at, "conflict", "More than one picture job names this task id.",
                                 recovery_action="Check the picture jobs for this campaign; refusing to guess.")
        job = found[0]
        body = copy.deepcopy(job["body"])
        target = command["target"]
        if (job.get("location_id"), job.get("workspace_id")) != (command["location_id"], command["workspace_id"]):
            return self._refused(command, at, "missing_prerequisite", "This picture belongs to another workspace or location.",
                                 recovery_action="Collect the picture for its own campaign.")
        if target.get("kind") != "creative" or target.get("id") != body.get("creative_id"):
            return self._refused(command, at, "invalid_input", "picture.collect targets the creative this task belongs to.")
        creative = self.store.get(client, "creative", body["creative_id"])
        if creative is None:
            return self._refused(command, at, "missing_prerequisite", "The creative record for this picture is not in the store.",
                                 recovery_action="Build the creative record first.")
        job_key = body.get("job_key") or job["record_id"]
        if body.get("state") == "ready":
            receipt = self._write_receipt(client, run, job_key, job)
            return self._done(command, at, {"task_id": task_id, "ready": True, "file": body["file"],
                                            "sha256": body["sha256"], "cost": body["cost"]},
                              "The picture is already saved; nothing was ordered or downloaded again.", creative, evidence=receipt)
        if body.get("state") == "failed":
            receipt = self._write_receipt(client, run, job_key, job)
            return self._failed(command, at, body.get("failure_code") or "provider_refused",
                                body.get("failure") or "This picture order failed earlier.",
                                recovery_action=body.get("failure_recovery") or "Inspect the job; this order is never resent as it stands.",
                                object_refs=[self._creative_ref(creative)], evidence=receipt)
        if body.get("state") != "submitted":
            return records.result_for(command, "unknown",
                                      "This picture order has no task status to read; its outcome is unknown.", at,
                                      recovery_action="Read the provider before anything is sent again.",
                                      object_refs=[self._creative_ref(creative)])
        lease = self.store.take_lease(client, f"picture-collect:{job_key[:32]}", command["command_id"], LEASE_SECONDS)
        if lease is None:
            return self._refused(command, at, "conflict", "Another worker is collecting this picture right now.",
                                 retry="after_reconcile", recovery_action="Check the picture job again shortly.")
        try:
            folder = self.host.run_folder(client, run)
            envelope = billing.wait_once(self.host, task_id, folder, POLL_SECONDS)
            receipt_now = self._write_receipt(client, run, job_key, job)
            if envelope is None:
                return records.result_for(command, "unknown",
                                          "No status answer came back for this picture; read the provider before anything else.",
                                          at, recovery_action="Read the provider's task status; never order this picture again.",
                                          object_refs=[self._creative_ref(creative)], evidence=receipt_now)
            state = envelope.get("state")
            if state == "fail":
                body.update(state="failed", failure="the provider reported the picture failed: " + (billing.error_line(envelope) or "no reason"),
                            failure_code="provider_refused",
                            failure_recovery="Read what the provider says; a new render needs a changed request and a new approval.")
                saved = self._save_job(job, body)
                receipt = self._write_receipt(client, run, job_key, saved)
                return self._failed(command, at, "provider_refused", body["failure"],
                                    recovery_action=body["failure_recovery"],
                                    object_refs=[self._creative_ref(creative)], evidence=receipt)
            if state != "success":
                body.update(last_seen_at=at, state="submitted")
                saved = self._save_job(job, body)
                receipt = self._write_receipt(client, run, job_key, saved)
                return self._done(command, at, {"task_id": task_id, "ready": False, "file": None, "sha256": None, "cost": None},
                                  "The picture is still rendering; call picture.collect again.", creative, evidence=receipt)
            saved = billing.save_file(self.host, task_id, f"pictures/{job_key}", folder)
            if saved is None:
                return records.result_for(command, "unknown",
                                          "The picture finished but its file could not be saved; the file is not known yet.",
                                          at, recovery_action="Call picture.collect again to fetch the saved file; never order the picture again.",
                                          object_refs=[self._creative_ref(creative)], evidence=receipt_now)
            if saved.get("state") == "fail":
                return self._failed(command, at, "unavailable",
                                    "The picture finished but its file could not be saved: "
                                    + (billing.error_line(saved) or "no reason given"),
                                    retry="same_request",
                                    recovery_action="Call picture.collect again to fetch the saved file; never order the picture again.",
                                    object_refs=[self._creative_ref(creative)], evidence=receipt_now)
            paths = saved.get("saved_paths")
            if not isinstance(paths, list) or not paths or not isinstance(paths[0], str):
                return self._failed(command, at, "check_failed", "The provider reported success but saved no picture file.",
                                    recovery_action="Inspect the provider task; never order this picture again.",
                                    object_refs=[self._creative_ref(creative)], evidence=receipt_now)
            rel = _relative_saved(paths[0], folder)
            if rel is None:
                return self._failed(command, at, "check_failed", "The saved picture is not inside this campaign's run folder.",
                                    recovery_action="Inspect the provider task; never order this picture again.",
                                    object_refs=[self._creative_ref(creative)], evidence=receipt_now)
            try:
                content = self.host.fetch_file(client, run, rel)
            except (interfaces.NotAvailable, interfaces.Refusal) as exc:
                return self._failed(command, at, "unavailable", f"The saved picture file could not be read: {exc}",
                                    recovery_action="Call picture.collect again to fetch the saved file; never order the picture again.",
                                    object_refs=[self._creative_ref(creative)], evidence=receipt_now)
            sha = hashlib.sha256(content).hexdigest()
            problem = render.render_problem(content, body["width"], body["height"], body["placements"])
            if problem:
                body.update(state="failed", failure="the saved render is not the ordered picture: " + problem,
                            failure_code="check_failed",
                            failure_recovery="Inspect the provider result; a new render needs a changed request and a new approval.")
                saved_job = self._save_job(job, body)
                receipt = self._write_receipt(client, run, job_key, saved_job)
                return self._failed(command, at, "check_failed", body["failure"],
                                    recovery_action=body["failure_recovery"],
                                    object_refs=[self._creative_ref(creative)], evidence=receipt)
            kept = self.host.keep_file(client, run, rel, content)
            credits = saved.get("credits_consumed")
            if isinstance(credits, bool) or not isinstance(credits, (int, float)):
                credits = envelope.get("credits_consumed") if isinstance(envelope, dict) else None
            if isinstance(credits, bool) or not isinstance(credits, (int, float)):
                credits = None
            cost = billing.money_from_credits(credits, billing.usd_per_credit(self.host))
            body.update(state="ready", file=kept, sha256=sha, cost=cost, credits_consumed=credits, completed_at=at)
            saved_job = self._save_job(job, body)
            receipt = self._write_receipt(client, run, job_key, saved_job)
            return self._done(command, at, {"task_id": task_id, "ready": True, "file": kept, "sha256": sha, "cost": cost},
                              "The picture is saved and is the ordered render for its placements.", creative, evidence=receipt)
        except interfaces.LostLease:
            return self._refused(command, at, "conflict", "Another holder took over this collection; nothing more was written.",
                                 retry="after_reconcile", recovery_action="Read the picture job again.")
        finally:
            self.store.give_back(lease)


def _relative_saved(saved_path, folder):
    """The path inside the run folder for a path Skill 74 saved there, or None when it is outside."""
    if not isinstance(saved_path, str) or not saved_path:
        return None
    real_folder = os.path.realpath(folder)
    candidate = saved_path if os.path.isabs(saved_path) else os.path.join(real_folder, saved_path)
    real = os.path.realpath(candidate)
    try:
        rel = os.path.relpath(real, real_folder)
    except ValueError:
        return None
    if rel == "." or rel.startswith("..") or os.path.isabs(rel):
        return None
    return rel.replace(os.sep, "/")

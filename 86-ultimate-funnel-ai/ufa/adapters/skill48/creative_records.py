"""F12 - Skill 48's primary text, headline and art brief as Creative records.

Skill 48 writes the copy; this adapter never writes or regenerates a word. It reads the
receipts the Skill 48 producers already wrote in the campaign's run folder:

    working/job-manifest.json             job_id and the audience profile reference
    working/s1-overlays.md                numbered overlay lines (the exact on-image words)
    working/checkpoints/s1-receipt.json   the attested overlay count and word counts
    working/checkpoints/s2-receipt.json   bodies[].text (Skill 48 v2.0.17+) plus hook/CTA/emoji counts
    working/checkpoints/s3-receipt.json   headlines[].text plus the locked shape
    working/checkpoints/s4-receipt.json   prompts[] - the ten art briefs

and F11's binding of the owner's PICK-10 picks:

    working/s1-selection.json             the human PICK-10 receipt (selection, selected_ids,
                                          selected_overlays, revision and the S1 hashes)
    ads/ad-set.json                       F11's offered ad set: goal, promise_ids, ideas
                                          ({creative_id: "creative-<overlay number>"})
    ads/s1-selection.json                 F11's owner choice: creative_ids, selected_overlays,
                                          selection_revision, ad_set_revision and the hashes

One Creative record is stored per chosen overlay; its creative_id is
"<run_id>:creative-<overlay number>", so one selected overlay keeps one stable Creative id
within the campaign and two campaigns of one client never share a Creative record. One
art_brief stored record keeps that overlay's S4 brief and its metadata. A changed body,
headline or overlay makes the next revision of the same id. Skill 48's own hook, CTA,
emoji, headline-shape, selection and prompt checks run through host.run_child when Skill
48 is on the machine; the same locked rules apply here when it is not. An ad set that
names more than one promise is refused: a Creative record holds one promise_id, and a
promise is never guessed.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

from ufa.core.contracts import records, validate

MODULE = "skill48_creative"
ACTION = "ads.write"

# The locked Skill 48 quantities (ad_build_check.py / AD-PIPELINE-MANIFEST.json).
SELECTION_COUNT_LOCKED = 10
OVERLAY_WORD_MIN = 3
OVERLAY_WORD_MAX = 19
BODY_HOOK_MAX_CHARS = 125
BODY_CTA_COUNT = 3
BODY_EMOJI_MIN = 1
BODY_EMOJI_MAX = 12
HEADLINE_SHAPES_LOCKED = ("how-to", "question", "number-list", "direct-promise")
PROMPT_BUILD_ORDER = ("subject", "composition", "typography", "color-grading", "lighting",
                      "quality", "facial-intelligence", "brand-style-block")

# The Skill 48 receipt checks this adapter asks its own scripts/ad_build_check.py to run.
SKILL48_CHECKS = ("_chk_selection_count", "_chk_selection_subset", "_chk_body_hook", "_chk_body_cta",
                  "_chk_body_emoji", "_chk_headline_shape", "_chk_prompt_order", "_chk_prompt_styleblock")

FILES = {
    "job": "working/job-manifest.json",
    "overlays": "working/s1-overlays.md",
    "s1_receipt": "working/checkpoints/s1-receipt.json",
    "pick10": "working/s1-selection.json",
    "bodies": "working/checkpoints/s2-receipt.json",
    "headlines": "working/checkpoints/s3-receipt.json",
    "briefs": "working/checkpoints/s4-receipt.json",
    "ad_set": "ads/ad-set.json",
    "choice": "ads/s1-selection.json",
}
USAGE_SCOPE = "This client's own ads and pages"

# Fields of a Creative that F12 owns; a change to any of them makes the next revision.
COPY_FIELDS = ("job_id", "promise_id", "approved_text", "headline", "overlay", "usage_scope",
               "goal", "audience", "destination_ids")

_PLACEHOLDER = re.compile(r"^(?:body|headline|prompt|overlay|brief|creative|text|copy)\s*(?:no\.?|number|#)?\s*[-:#]?\s*\d+\.?$",
                          re.IGNORECASE)
_NUMBERED_LINE = re.compile(r"^(\d+)[.)]\s+(.*)$")
_ID_SCHEMA = validate.load("common.json")["$defs"]["id"]
_LINE_SCHEMA = validate.load("common.json")["$defs"]["line"]


class _Refused(Exception):
    """A refusal the Result tells in plain words; nothing has been written."""

    def __init__(self, message, *, state="refused", failure_code="missing_prerequisite",
                 retry="same_request", recovery_action=None):
        self.message = _line(message)
        self.state = state
        self.failure_code = failure_code
        self.retry = retry
        self.recovery_action = _line(recovery_action or "Fix what the message names and send the same request again.")
        super().__init__(self.message)


class _NoAnswer(Exception):
    """Skill 48 was sent the check and no answer came back: never done, never retried blindly."""


def _line(text):
    return " ".join(str(text).split())[:300]


def _valid(value, schema):
    return isinstance(value, str) and not validate.problems(value, schema, "common.json")


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def _real_words(value, what):
    """The actual words, never a count, a number or a fallback label such as 'body 1'."""
    if not isinstance(value, str) or not value.strip():
        raise _Refused(f"{what} carries no words; a count or a label never stands in for the copy",
                       state="failed", failure_code="check_failed")
    text = value.strip()
    if _PLACEHOLDER.match(text) or not any(ch.isalpha() for ch in text):
        raise _Refused(f"{what} is a placeholder ({_line(text)!r}), not the approved words",
                       state="failed", failure_code="check_failed")


def _read_bytes(host, client_id, run_id, path):
    try:
        raw = host.fetch_file(client_id, run_id, path)
    except Exception as exc:  # NotAvailable, or an I/O failure from a host
        raise _Refused(f"Skill 48's {path} is not in this run ({_line(str(exc))})",
                       failure_code="missing_prerequisite") from None
    if not isinstance(raw, bytes):
        raise _Refused(f"Skill 48's {path} did not come back as bytes", state="failed", failure_code="check_failed")
    return raw


def _parse_json(raw, path):
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise _Refused(f"{path} is not readable JSON ({_line(str(exc))})",
                       state="failed", failure_code="check_failed") from None
    if not isinstance(value, dict):
        raise _Refused(f"{path} must be a JSON object", state="failed", failure_code="check_failed")
    return value


def _read_json(host, client_id, run_id, path):
    return _parse_json(_read_bytes(host, client_id, run_id, path), path)


def parse_overlays(text):
    """{overlay number: exact overlay words} from working/s1-overlays.md, the way Skill 48 measures it."""
    overlays = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or set(line) <= {"-", "*", "_", "="}:
            continue
        match = _NUMBERED_LINE.match(line)
        if not match:
            raise _Refused(f"working/s1-overlays.md carries an unnumbered line ({_line(line)!r}); "
                           "every overlay must be numbered", state="failed", failure_code="check_failed")
        number = int(match.group(1))
        words = re.sub(r"^[-*]\s+", "", match.group(2)).strip()
        if number in overlays:
            raise _Refused(f"working/s1-overlays.md numbers overlay {number} twice",
                           state="failed", failure_code="check_failed")
        if not words:
            raise _Refused(f"overlay {number} carries no words", state="failed", failure_code="check_failed")
        overlays[number] = words
    if not overlays:
        raise _Refused("working/s1-overlays.md carries no numbered overlays",
                       state="failed", failure_code="check_failed")
    return overlays


def _overlay_rows(overlays, count):
    if len(overlays) != count:
        raise _Refused(f"the S1 receipt says overlay_count {count} but working/s1-overlays.md "
                       f"carries {len(overlays)} numbered overlay line(s): a count never stands in for the lines",
                       state="failed", failure_code="check_failed")
    for number in sorted(overlays):
        words = overlays[number]
        _real_words(words, f"overlay {number}")
        word_count = len(words.split())
        if word_count < OVERLAY_WORD_MIN or word_count > OVERLAY_WORD_MAX:
            raise _Refused(f"overlay {number} has {word_count} words, outside the locked "
                           f"{OVERLAY_WORD_MIN}..{OVERLAY_WORD_MAX}", state="failed", failure_code="check_failed")


def _pick10(receipt, count, overlays, overlays_sha, s1_sha, ad_set_id, ad_set_revision):
    """The owner's current PICK-10 receipt, bound to the current overlays and ad set."""
    picks = receipt.get("selection")
    if not isinstance(picks, list) or not all(_is_int(p) for p in picks):
        raise _Refused("working/s1-selection.json carries no selection[] list of overlay numbers; "
                       "the owner's PICK-10 receipt is missing", failure_code="missing_prerequisite")
    if len(set(picks)) != SELECTION_COUNT_LOCKED or len(picks) != SELECTION_COUNT_LOCKED:
        raise _Refused(f"the PICK-10 receipt holds {len(set(picks))} distinct pick(s), not the locked "
                       f"{SELECTION_COUNT_LOCKED}", state="failed", failure_code="check_failed")
    bad = [pick for pick in picks if pick < 1 or pick > count]
    if bad:
        raise _Refused(f"PICK-10 pick(s) {bad} fall outside the overlays 1..{count}",
                       state="failed", failure_code="check_failed")
    revision = receipt.get("revision")
    if not _is_int(revision) or revision < 1:
        raise _Refused("working/s1-selection.json carries no selection revision", failure_code="stale_revision",
                       retry="after_fresh_diff")
    if receipt.get("selected_ids") != [f"creative-{pick}" for pick in picks]:
        raise _Refused("the PICK-10 receipt's selected_ids are not bound to its picks",
                       failure_code="stale_revision", retry="after_fresh_diff")
    expected = [{"creative_id": f"creative-{pick}", "overlay_index": pick, "overlay": overlays[pick]}
                for pick in picks]
    if receipt.get("selected_overlays") != expected:
        raise _Refused("the selected overlay words changed after the owner picked; the PICK-10 approval is stale",
                       failure_code="stale_revision", retry="after_fresh_diff")
    if (receipt.get("overlays_sha256"), receipt.get("s1_receipt_sha256")) != (overlays_sha, s1_sha):
        raise _Refused("the S1 overlays or receipt changed after the owner picked; the PICK-10 approval is stale",
                       failure_code="stale_revision", retry="after_fresh_diff")
    if receipt.get("ad_set_id") not in (None, ad_set_id) or receipt.get("ad_set_revision") not in (None, ad_set_revision):
        raise _Refused("the owner's PICK-10 approval is bound to another ad set or revision",
                       failure_code="stale_revision", retry="after_fresh_diff")
    return picks, revision


def _ad_set(ad_set, ad_set_id, count, overlays, overlays_sha, s1_sha):
    """F11's offered ad set: one promise, the goal and the offered idea for every selected overlay."""
    if ad_set.get("ad_set_id") != ad_set_id:
        raise _Refused(f"ads/ad-set.json belongs to ad set {ad_set.get('ad_set_id')!r}, not {ad_set_id!r}",
                       failure_code="conflict", retry="after_fresh_diff")
    revision = ad_set.get("revision")
    if not _is_int(revision) or revision < 1:
        raise _Refused("ads/ad-set.json carries no offered revision", failure_code="missing_prerequisite")
    if (ad_set.get("overlays_sha256"), ad_set.get("s1_receipt_sha256")) != (overlays_sha, s1_sha):
        raise _Refused("the ad set was offered for other S1 overlays; offer the ideas again",
                       failure_code="stale_revision", retry="after_fresh_diff")
    if ad_set.get("overlay_count") != count:
        raise _Refused(f"ads/ad-set.json says overlay_count {ad_set.get('overlay_count')!r}, not {count}",
                       state="failed", failure_code="check_failed")
    goal = ad_set.get("goal")
    if not _valid(goal, _LINE_SCHEMA):
        raise _Refused("ads/ad-set.json names no goal for the creative records", failure_code="missing_prerequisite")
    promise_ids = ad_set.get("promise_ids")
    if not isinstance(promise_ids, list) or not promise_ids or not all(_valid(p, _ID_SCHEMA) for p in promise_ids):
        raise _Refused("ads/ad-set.json names no valid promise_ids; a promise is never invented",
                       failure_code="missing_prerequisite")
    distinct = list(dict.fromkeys(promise_ids))
    if len(distinct) != 1:
        raise _Refused(f"ads/ad-set.json names {len(distinct)} promises; a Creative holds one promise_id, "
                       "so split the ad set by promise", failure_code="missing_prerequisite")
    ideas = ad_set.get("ideas")
    if not isinstance(ideas, list):
        raise _Refused("ads/ad-set.json carries no ideas[] list", state="failed", failure_code="check_failed")
    by_id = {}
    for idea in ideas:
        if isinstance(idea, dict) and _valid(idea.get("creative_id"), _ID_SCHEMA):
            by_id[idea["creative_id"]] = idea
    return {"goal": goal, "promise_id": distinct[0], "revision": revision, "ideas": by_id}


def _choice(choice, ad_set_id, ad_set, pick10, picks, selection_revision, overlays, overlays_sha, s1_sha):
    """F11's owner choice: the chosen creative ids and their placement in the PICK-10 selection."""
    if choice.get("ad_set_id") != ad_set_id:
        raise _Refused(f"ads/s1-selection.json belongs to ad set {choice.get('ad_set_id')!r}, not {ad_set_id!r}",
                       failure_code="conflict", retry="after_fresh_diff")
    if choice.get("selection_revision") != selection_revision:
        raise _Refused("the owner's choice was bound to another PICK-10 revision; choose the ads again",
                       failure_code="stale_revision", retry="after_fresh_diff")
    if choice.get("ad_set_revision") != ad_set["revision"]:
        raise _Refused("the offered ad set changed after the owner chose; offer and choose again",
                       failure_code="stale_revision", retry="after_fresh_diff")
    if (choice.get("overlays_sha256"), choice.get("s1_receipt_sha256")) != (overlays_sha, s1_sha):
        raise _Refused("the S1 overlays changed after the owner chose; choose the ads again",
                       failure_code="stale_revision", retry="after_fresh_diff")
    creative_ids = choice.get("creative_ids")
    if not isinstance(creative_ids, list) or not creative_ids or len(creative_ids) > SELECTION_COUNT_LOCKED:
        raise _Refused("ads/s1-selection.json names no chosen creative_ids for the owner's picks",
                       failure_code="missing_prerequisite")
    if len(set(creative_ids)) != len(creative_ids) or not all(_valid(cid, _ID_SCHEMA) for cid in creative_ids):
        raise _Refused("ads/s1-selection.json repeats a creative id or names an invalid one",
                       state="failed", failure_code="check_failed")
    owner_ten = {row["creative_id"]: row for row in pick10["selected_overlays"]}
    offered = ad_set["ideas"]
    chosen_rows = []
    for cid in creative_ids:
        chosen = owner_ten.get(cid)
        if chosen is None:
            raise _Refused(f"creative id {cid!r} is not one of the owner's ten PICK-10 picks",
                           failure_code="stale_revision", retry="after_fresh_diff")
        idea = offered.get(cid)
        if idea is None or idea.get("overlay_index") != chosen["overlay_index"] \
                or idea.get("overlay") != overlays[chosen["overlay_index"]]:
            raise _Refused(f"creative id {cid!r} is not the offered idea for overlay {chosen['overlay_index']}",
                           failure_code="stale_revision", retry="after_fresh_diff")
        chosen_rows.append({"creative_id": cid, "overlay_index": chosen["overlay_index"],
                            "overlay": overlays[chosen["overlay_index"]],
                            "position": picks.index(chosen["overlay_index"])})
    claimed = choice.get("selected_overlays")
    expected = [{"creative_id": row["creative_id"], "overlay_index": row["overlay_index"], "overlay": row["overlay"]}
                for row in chosen_rows]
    if claimed != expected:
        raise _Refused("ads/s1-selection.json selected_overlays do not match the owner's picks and the overlays",
                       failure_code="stale_revision", retry="after_fresh_diff")
    return chosen_rows


def _bodies(receipt):
    bodies = receipt.get("bodies")
    if receipt.get("body_count") is not None and receipt.get("body_count") != SELECTION_COUNT_LOCKED:
        raise _Refused(f"s2-receipt.json body_count is {receipt.get('body_count')!r}, not "
                       f"{SELECTION_COUNT_LOCKED}", state="failed", failure_code="check_failed")
    if not isinstance(bodies, list) or len(bodies) != SELECTION_COUNT_LOCKED:
        found = len(bodies) if isinstance(bodies, list) else 0
        raise _Refused(f"s2-receipt.json must hold {SELECTION_COUNT_LOCKED} bodies[], found {found}: "
                       "counts never stand in for the ten full bodies", state="failed", failure_code="check_failed")
    for i, body in enumerate(bodies, 1):
        if not isinstance(body, dict):
            raise _Refused(f"s2-receipt.json body {i} is not an object", state="failed", failure_code="check_failed")
        _real_words(body.get("text"), f"s2-receipt.json body {i}")
    return bodies


def _headlines(receipt):
    headlines = receipt.get("headlines")
    if receipt.get("headline_count") is not None and receipt.get("headline_count") != SELECTION_COUNT_LOCKED:
        raise _Refused(f"s3-receipt.json headline_count is {receipt.get('headline_count')!r}, not "
                       f"{SELECTION_COUNT_LOCKED}", state="failed", failure_code="check_failed")
    if not isinstance(headlines, list) or len(headlines) != SELECTION_COUNT_LOCKED:
        found = len(headlines) if isinstance(headlines, list) else 0
        raise _Refused(f"s3-receipt.json must hold {SELECTION_COUNT_LOCKED} headlines[], found {found}: "
                       "counts never stand in for the ten headlines", state="failed", failure_code="check_failed")
    for i, headline in enumerate(headlines, 1):
        if not isinstance(headline, dict):
            raise _Refused(f"s3-receipt.json headline {i} is not an object",
                           state="failed", failure_code="check_failed")
        _real_words(headline.get("text"), f"s3-receipt.json headline {i}")
    return headlines


def _prompts(receipt):
    prompts = receipt.get("prompts")
    if receipt.get("prompt_count") is not None and receipt.get("prompt_count") != SELECTION_COUNT_LOCKED:
        raise _Refused(f"s4-receipt.json prompt_count is {receipt.get('prompt_count')!r}, not "
                       f"{SELECTION_COUNT_LOCKED}", state="failed", failure_code="check_failed")
    if not isinstance(prompts, list) or len(prompts) != SELECTION_COUNT_LOCKED:
        found = len(prompts) if isinstance(prompts, list) else 0
        raise _Refused(f"s4-receipt.json must hold {SELECTION_COUNT_LOCKED} prompts[] (the art briefs), "
                       f"found {found}", state="failed", failure_code="check_failed")
    for i, prompt in enumerate(prompts, 1):
        if not isinstance(prompt, dict):
            raise _Refused(f"s4-receipt.json prompt {i} is not an object",
                           state="failed", failure_code="check_failed")
        if "text" in prompt:
            _real_words(prompt.get("text"), f"s4-receipt.json prompt {i}")
    return prompts


def _apply_locked_rules(bodies, headlines, prompts):
    """The same hook, CTA, emoji, shape and prompt rules Skill 48 applies, for a machine without Skill 48."""
    for i, body in enumerate(bodies, 1):
        hook = body.get("hook_chars")
        if not _is_int(hook) or hook <= 0 or hook > BODY_HOOK_MAX_CHARS:
            raise _Refused(f"s2-receipt.json body {i} hook_chars is {hook!r}; a hook is 1..{BODY_HOOK_MAX_CHARS} characters",
                           state="failed", failure_code="check_failed")
        if body.get("cta_count") != BODY_CTA_COUNT:
            raise _Refused(f"s2-receipt.json body {i} carries {body.get('cta_count')!r} calls-to-action, "
                           f"not {BODY_CTA_COUNT}", state="failed", failure_code="check_failed")
        emoji = body.get("emoji_count")
        if not _is_int(emoji) or emoji < BODY_EMOJI_MIN or emoji > BODY_EMOJI_MAX:
            raise _Refused(f"s2-receipt.json body {i} emoji_count is {emoji!r}, outside "
                           f"{BODY_EMOJI_MIN}..{BODY_EMOJI_MAX}", state="failed", failure_code="check_failed")
    for i, headline in enumerate(headlines, 1):
        shape = headline.get("shape")
        if shape not in HEADLINE_SHAPES_LOCKED:
            raise _Refused(f"s3-receipt.json headline {i} uses shape {shape!r}, outside the locked "
                           f"{list(HEADLINE_SHAPES_LOCKED)}", state="failed", failure_code="check_failed")
    for i, prompt in enumerate(prompts, 1):
        if list(prompt.get("sections") or []) != list(PROMPT_BUILD_ORDER):
            raise _Refused(f"s4-receipt.json prompt {i} does not follow the locked build order "
                           f"{list(PROMPT_BUILD_ORDER)}", state="failed", failure_code="check_failed")
        if prompt.get("styleblock_ok") is not True or prompt.get("baked_text_present") is not True:
            raise _Refused(f"s4-receipt.json prompt {i} lacks the brand style-block or the exact baked-in words",
                           state="failed", failure_code="check_failed")


def _run_skill48_checks(host, client_id, run_id):
    """Run Skill 48's own ad_build_check.py checks on the receipts; nothing is judged by a copy."""
    skill = host.skill_folder(48)
    if not skill:
        return False
    checker = Path(skill) / "scripts" / "ad_build_check.py"
    if not checker.is_file():
        raise _Refused(f"Skill 48's checker script is not at {checker}",
                       state="failed", failure_code="unavailable", retry="never",
                       recovery_action="Install or update Skill 48, then send the same request.")
    run_dir = host.run_folder(client_id, run_id)
    for name in SKILL48_CHECKS:
        answer = host.run_child([sys.executable, str(checker), run_dir, name], folder=run_dir,
                                environment={"PYTHONDONTWRITEBYTECODE": "1"}, timeout_seconds=120)
        if answer.get("timed_out"):
            raise _NoAnswer(f"Skill 48's {name} did not answer")
        code = answer.get("exit_code")
        if code == 0:
            continue
        detail = _line(answer.get("output") or answer.get("error_output") or "no output")
        if code == 3:  # ad_build_check.py's exit for a receipt check that refused
            raise _Refused(f"Skill 48's {name} refused the receipts: {detail}",
                           state="failed", failure_code="check_failed",
                           recovery_action="Repair the Skill 48 receipt the check names, then send the same request.")
        raise _Refused(f"Skill 48's {name} could not run (exit {code!r}): {detail}",
                       state="failed", failure_code="unavailable", retry="same_request",
                       recovery_action="Install or update Skill 48 and its shared-utils, then send the same request.")
    return True


def _audience(host, client_id, run_id, job, ad_set):
    """One plain audience line: the profile's first line when it is in the run, else its reference."""
    for value in (ad_set.get("audience"), job.get("audience")):
        if _valid(value, _LINE_SCHEMA):
            return value
    reference = job.get("audience_profile_ref")
    if isinstance(reference, str) and reference:
        try:
            profile = host.fetch_file(client_id, run_id, reference).decode("utf-8", "replace")
        except Exception:
            profile = ""
        for raw in profile.splitlines():
            line = re.sub(r"^[#*\-\s]+", "", raw).strip()
            if line and _valid(_line(line), _LINE_SCHEMA):
                return _line(line)
        if _valid(reference, _LINE_SCHEMA):
            return reference
    show = job.get("show_name")
    if _valid(show, _LINE_SCHEMA):
        return show
    raise _Refused("no audience line: working/job-manifest.json names no audience_profile_ref whose "
                   "profile holds one line", failure_code="missing_prerequisite")


class Skill48Creative:
    """The `skill48_creative` module: `ads.write` turns Skill 48's receipts into Creative records."""

    module = MODULE

    def __init__(self, host, store, now):
        self.host, self.store, self.now = host, store, now

    def handle(self, command):
        asked = records.check("command", command)
        at = records.time_text(self.now())
        if asked["action"] != ACTION:
            return records.result_for(asked, "refused", "This is not something Skill 48's creative records do.",
                                      at, failure_code="unsupported", recovery_action="Ask for it in another way.")
        try:
            return self._write(asked, at)
        except _NoAnswer as exc:
            return records.result_for(asked, "unknown", str(exc), at,
                                      recovery_action="Read the Skill 48 run folder before sending this request again.")
        except _Refused as exc:
            return records.result_for(asked, exc.state, exc.message, at, failure_code=exc.failure_code,
                                      retry=exc.retry, recovery_action=exc.recovery_action)
        except records.ContractError as exc:
            return records.result_for(asked, "refused", _line(f"The Skill 48 receipts gave an invalid record: {exc}"),
                                      at, failure_code="invalid_input", retry="same_request",
                                      recovery_action="Fix the named field in the Skill 48 receipts and send the same request.")

    def _write(self, command, at):
        client_id, run_id = command["client_id"], command["run_id"]
        ad_set_id = command["inputs"]["ad_set_id"]

        job = _read_json(self.host, client_id, run_id, FILES["job"])
        job_id = job.get("job_id")
        if not _valid(job_id, _ID_SCHEMA):
            raise _Refused("working/job-manifest.json names no job_id for the creative records",
                           failure_code="missing_prerequisite")

        overlays_raw = _read_bytes(self.host, client_id, run_id, FILES["overlays"])
        s1_raw = _read_bytes(self.host, client_id, run_id, FILES["s1_receipt"])
        overlays_sha, s1_sha = _sha256(overlays_raw), _sha256(s1_raw)
        overlays = parse_overlays(overlays_raw.decode("utf-8", "replace"))
        s1_receipt = _parse_json(s1_raw, FILES["s1_receipt"])
        count = s1_receipt.get("overlay_count")
        if not _is_int(count) or count <= 0:
            raise _Refused("working/checkpoints/s1-receipt.json carries no positive integer overlay_count",
                           state="failed", failure_code="check_failed")
        _overlay_rows(overlays, count)

        ad_set_raw = _read_json(self.host, client_id, run_id, FILES["ad_set"])
        offered = _ad_set(ad_set_raw, ad_set_id, count, overlays, overlays_sha, s1_sha)
        pick10_raw = _read_json(self.host, client_id, run_id, FILES["pick10"])
        picks, selection_revision = _pick10(pick10_raw, count, overlays, overlays_sha, s1_sha,
                                            ad_set_id, offered["revision"])
        for pick in picks:
            idea = offered["ideas"].get(f"creative-{pick}")
            if idea is None or idea.get("overlay_index") != pick or idea.get("overlay") != overlays[pick]:
                raise _Refused(f"ads/ad-set.json has no offered idea for pick {pick}",
                               failure_code="stale_revision", retry="after_fresh_diff")
        choice_raw = _read_json(self.host, client_id, run_id, FILES["choice"])
        rows = _choice(choice_raw, ad_set_id, offered, pick10_raw, picks, selection_revision,
                       overlays, overlays_sha, s1_sha)

        bodies = _bodies(_read_json(self.host, client_id, run_id, FILES["bodies"]))
        headlines = _headlines(_read_json(self.host, client_id, run_id, FILES["headlines"]))
        prompts = _prompts(_read_json(self.host, client_id, run_id, FILES["briefs"]))

        # Existing hook, CTA and shape (and selection/prompt) checks: Skill 48's own when present.
        if not _run_skill48_checks(self.host, client_id, run_id):
            _apply_locked_rules(bodies, headlines, prompts)

        audience = _audience(self.host, client_id, run_id, job, ad_set_raw)
        scope = {key: command[key] for key in records.SCOPE}
        plans = []
        for row in rows:
            selected_id, overlay_index, position = row["creative_id"], row["overlay_index"], row["position"]
            cid = f"{run_id}:{selected_id}"
            candidate = {
                "schema_version": records.SCHEMA_VERSION, **scope,
                "creative_id": cid, "revision": 1, "job_id": job_id, "promise_id": offered["promise_id"],
                "approved_text": bodies[position]["text"], "headline": headlines[position]["text"],
                "overlay": row["overlay"], "image": None, "usage_scope": USAGE_SCOPE,
                "goal": offered["goal"], "audience": audience, "destination_ids": [], "compatible_with": [],
            }
            current = self.store.get(client_id, "creative", cid)
            if current is None:
                candidate["revision"] = 1
                changed, creative = True, candidate
            elif all(current.get(field) == candidate.get(field) for field in COPY_FIELDS):
                changed, creative = False, current
            else:
                candidate["revision"] = current["revision"] + 1
                changed, creative = True, candidate
            records.check("creative", creative)

            brief_body = {"creative_id": cid, "selection_creative_id": selected_id,
                          "overlay_index": overlay_index, "job_id": job_id,
                          "promise_id": offered["promise_id"], "promise_ids": list(ad_set_raw["promise_ids"]),
                          "overlay": row["overlay"], **prompts[position]}
            self._stable_id(client_id, run_id, job_id, cid, selected_id, overlay_index)
            old_brief = self.store.get(client_id, "art_brief", cid)
            if old_brief is None or old_brief.get("body") != brief_body:
                brief_rev = 1 if old_brief is None else old_brief["revision"] + 1
                brief = records.new("stored_record", **scope, kind="art_brief", record_id=cid,
                                    revision=brief_rev, body=brief_body)
            else:
                brief = None
            plans.append((creative, changed, brief))

        ids = [creative["creative_id"] for creative, _, _ in plans]
        with self.store.transaction(client_id):
            for creative, changed, brief in plans:
                if changed:
                    self.store.put("creative", creative)
                if brief is not None:
                    self.store.put("art_brief", brief)
        refs = [{"kind": "creative", "id": creative["creative_id"], "revision": creative["revision"]}
                for creative, _, _ in plans]
        return records.result_for(command, "done",
                                  f"Stored {len(ids)} Creative records from the Skill 48 receipts for ad set {ad_set_id}.",
                                  at, details={"ad_set_id": ad_set_id, "creative_ids": ids}, object_refs=refs)

    def _stable_id(self, client_id, run_id, job_id, cid, selected_id, overlay_index):
        """One stable creative id per selected overlay: never reuse it for another overlay."""
        existing = self.store.get(client_id, "art_brief", cid)
        if existing is not None and (existing["body"].get("selection_creative_id") != selected_id
                                     or existing["body"].get("overlay_index") != overlay_index):
            raise _Refused(f"creative id {cid!r} already belongs to overlay "
                           f"{existing['body'].get('overlay_index')!r}, not {overlay_index}",
                           failure_code="conflict", retry="after_fresh_diff")
        for brief in self.store.find(client_id, "art_brief", run_id=run_id):
            body = brief["body"]
            if body.get("job_id") == job_id and body.get("overlay_index") == overlay_index \
                    and brief["record_id"] != cid:
                raise _Refused(f"overlay {overlay_index} already has creative id {brief['record_id']!r}; "
                               "a selected overlay keeps one stable creative id",
                               failure_code="conflict", retry="after_fresh_diff")

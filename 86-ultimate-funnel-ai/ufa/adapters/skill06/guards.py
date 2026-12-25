"""Small shared helpers of the Skill 6 adapter: names, statuses, Skill 6's classifier and its answers."""
from __future__ import annotations

import hashlib
import importlib.util
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from ufa.core.contracts import validate
from .bridge import Skill6CallError, clip

APP_ORIGIN = "https://app.gohighlevel.com"
LIFTED_BYTES = 10 ** 12  # the whole page is classified with Skill 6's size limit lifted
SUCCESS = ("EDITOR_STEPS_COMPLETE", "ALREADY_EXECUTED")
FORM_OPS = ("forms.create", "forms.configure", "forms.submission", "forms.settings", "forms.style")
SURVEY_QUIZ_OPS = ("surveys.create", "surveys.configure", "quizzes.create", "quizzes.configure")
SPLIT_OPS = ("funnels.split_variant", "funnels.split_finish")
SPLIT_READ_OPS = ("funnels.split_stats",)
INSTALL_KIND = "skill06_install"
CURRENT_KIND = "skill06_current"
UNFINISHED_KIND = "skill06_unfinished"  # the blocks an install left on its page when the read-back or the look then failed
PUBLISH_KIND = "skill06_publish"
STEP_KIND = "funnel_step"  # body: {"step_id", "page_name"} of one page's own funnel step, read by F42 and F45


def safe_name(text):
    return re.sub(r"[^A-Za-z0-9._-]", "-", str(text))[:80] or "run"


def utcnow():
    return datetime.now(timezone.utc)


def id_ok(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/id"}, "common.json")


def require_id(value, what):
    if not id_ok(value):
        raise Skill6CallError("failed", clip(f"Skill 6 returned {what} that is not a storable id."),
                              failure_code="check_failed", retry="after_reconcile",
                              recovery="Inspect what Skill 6 created and reconcile it before trying again.")
    return value


def https_ok(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/https_url"}, "common.json")


def time_ok(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/time"}, "common.json")


def steps_of(result):
    inner = result.get("result") if isinstance(result.get("result"), dict) else result
    found = inner.get("results") if isinstance(inner, dict) else None
    return found if isinstance(found, list) else []


def inner_status(result):
    inner = result.get("result")
    return inner.get("status") if isinstance(inner, dict) else None


def read_back_split(operation, result):
    """Skill 6 ends every split job as NEEDS_VERIFICATION, because only the owner's proof run can prove a split (F42-A2).
    The job itself is finished when each step was saved, opened again and read back."""
    steps = steps_of(result)
    return (operation in SPLIT_OPS + SPLIT_READ_OPS and result.get("status") == "NEEDS_VERIFICATION" and bool(steps)
            and all((step.get("result") or {}).get("independent_readback") == "VERIFIED" for step in steps))


def recipe_error(operation, result, prefix=""):
    status = str(result.get("status") or "NO_STATUS")
    reason = str(result.get("reason") or result.get("instruction") or "")
    detail = status + (f": {reason}" if reason else "")
    if status in ("STOP_AUTH", "STOP_AUTH_CONTEXT"):
        return Skill6CallError("refused", clip(f"{prefix}Skill 6 stopped at the account check ({detail})."),
                               failure_code="not_authorized", retry="after_owner",
                               recovery="Confirm the same-session account and location in Skill 6 before trying again.")
    if status.startswith("STOP_INVALID") or status in ("STOP_UNKNOWN_OPERATION", "STOP_UNSUPPORTED_INTEGRATION_MODE",
            "STOP_INTEGRATION_MODE_REQUIRED", "STOP_FRESH_ACTIVATION_REQUIRED", "STOP_UNSUPPORTED_CALENDAR_API"):
        return Skill6CallError("refused", clip(f"{prefix}Skill 6 refused the inputs ({detail})."),
                               failure_code="invalid_input", retry="never",
                               recovery="Correct the inputs Skill 6 refused and send them again.")
    if status in ("NEEDS_VERIFICATION", "ALREADY_EXECUTED"):
        return Skill6CallError("failed", clip(f"{prefix}Skill 6 left the change waiting for verification ({detail})."),
                               failure_code="check_failed", retry="after_reconcile",
                               recovery="Read the page back through Skill 6 and reconcile before trying again.")
    if result.get("error_type") == "PreviewNotOpened":
        return Skill6CallError("failed", clip(prefix + reason), failure_code="check_failed", retry="after_owner",
                               recovery="In Convert & Flow, the agency's link address must point to brand.ludicrous.cloud, as its "
                                        "own guide for link addresses asks. Then ask for the page again.")
    return Skill6CallError("failed", clip(f"{prefix}Skill 6 stopped before finishing ({detail})."),
                           failure_code="provider_refused", retry="after_reconcile",
                           recovery="Read what Skill 6 recorded, fix the reason it gave and try again.")


def take_out(signal):
    name = signal.get("name", "")
    detail = str(signal.get("detail") or "").split(": ", 1)[-1]
    if name == "external_js_framework":
        return f"the outside script framework ({detail or 'a framework was found'})"
    if name == "multiple_third_party_js_libs":
        return f"the outside script libraries ({detail or 'more than one was found'})"
    if name == "interactive_app_behavior":
        return f"the app-like script behaviour ({detail or 'client-side behaviour was found'})"
    if name == "explicit_complexity_advanced":
        return "the advanced-page marking"
    if name == "css_important_storm":
        return "the storm of !important styles"
    if name == "css_global_selectors":
        return "the global html, body or * selectors"
    if name == "css_font_face_blocks":
        return "the embedded font files"
    if name == "payload_exceeds_max_direct_bytes":
        return f"the oversized code ({detail})"
    return name.replace("_", " ") or "what Skill 6 named"


def public_at_once(path, domain=True):
    """The one sentence an owner says yes to before a page goes into a funnel that has a domain, or gets one with the first click of a
    publish yes already given. Clear of any address: only its id is known."""
    return (("This funnel already has a domain, so Convert & Flow can show this page to everyone at once, before anybody presses Publish: " if domain else
             "You already gave a publish yes in this funnel, and its clicks choose the funnel's domain. From then on Convert & Flow can show this "
             "page to everyone, before anybody presses Publish for it: ")
            + f"at that domain, under {path}, and search engines may list it.")


def seen_there(address, page_key, version):
    """What only the owner can say of a page whose address answers every program with a bot check."""
    return f"I opened {address} in a private browser window and saw version {version} of {page_key} there, the same as its preview."


def ask_what_the_owner_saw(kind, action, thing):
    return (f"That address shows a bot check, so only the owner can look. Once the owner sees it there, use approval.ask: kind {kind}, action {action}, "
            f"{thing}, details.plan as the plan. Then send {action} with that yes.")


class Ctx:
    def __init__(self, client_id, run_id, run_folder, location_name):
        self.client_id, self.run_id, self.run_folder, self.location_name = client_id, run_id, run_folder, location_name


def classify_with_skill6(host, code, max_direct_bytes):
    """Ask Skill 6's own classifier (`ghl_method.classify_page_from_html`) about `code`."""
    folder = host.skill_folder(6)
    if not folder:
        raise Skill6CallError("failed", "Skill 6 is not on this machine.", failure_code="unavailable", retry="never",
                              recovery="Install Skill 6 on this machine and try again.")
    path = Path(folder) / "tools" / "ghl_method.py"
    if not path.is_file():
        raise Skill6CallError("failed", "Skill 6's page classifier is missing on this machine.", failure_code="unavailable",
                              retry="never", recovery="Install Skill 6 on this machine and try again.")
    name = "ufa_skill6_ghl_method_" + hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:12]
    module = sys.modules.get(name)
    if module is None:
        spec = importlib.util.spec_from_file_location(name, str(path))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    try:
        decision = module.classify_page_from_html(code, max_direct_bytes=max_direct_bytes)
    except Exception as exc:  # noqa: BLE001 - Skill 6's classifier refused the input
        raise Skill6CallError("failed", clip("Skill 6's classifier stopped: " + str(exc)), failure_code="check_failed",
                              retry="never", recovery="Simplify the page code so Skill 6's classifier can read it.") from None
    method = decision.method.value if hasattr(decision.method, "value") else str(decision.method)
    return {"method": method, "score": decision.score, "signals": [dict(s) for s in decision.signals], "reason": decision.reason}


def check_direct(host, code, label, max_direct_bytes):
    decision = classify_with_skill6(host, code, max_direct_bytes)
    if decision["method"] == "direct":
        return decision
    phrases = [take_out(sig) for sig in decision["signals"]] or [clip(decision["reason"], 140)]
    take = "; ".join(dict.fromkeys(phrases))
    raise Skill6CallError("refused", clip(f"{label}Skill 6's classifier did not answer direct, so nothing is installed. Take out: {take}."),
                          failure_code="check_failed", retry="never", recovery=clip(f"Take out of the page: {take}.", 300))


def seo_payload(seo, visible):
    # Skill 6 asks this too, but only once the page exists: said first, a wrong list leaves no empty page in the account.
    words = {word.casefold() for word in seo["keywords"]}
    if len(words) < 3 or any(word not in visible.casefold() for word in words):
        raise Skill6CallError("refused", "The page needs three different search keywords, each written out in its own visible words.",
                              failure_code="invalid_input", retry="never",
                              recovery="Send at least three keywords that can be read on the page.")
    if len(seo["title"]) > 70 or len(seo["description"]) > 155:
        raise Skill6CallError("refused", "The page's search title is at most 70 characters and its search description at most 155.",
                              failure_code="invalid_input", retry="never", recovery="Send a shorter search title or description.")
    hostname = urlsplit(seo["canonical"]).hostname or ""
    return {"title": seo["title"], "description": seo["description"], "keywords": list(seo["keywords"]),
            "author": seo["author"], "canonical": seo["canonical"], "canonical_host": hostname,
            "page_copy": visible, "author_source": "the owner's approved page copy",
            "keyword_source": "the owner's approved keywords"}


def objects_from_result(result):
    found = []

    def add(kind, value):
        if id_ok(value) and (kind, value) not in found:
            found.append((kind, value))
    for step in steps_of(result):
        inner = step.get("result") if isinstance(step.get("result"), dict) else {}
        for key, kind in (("funnel_id", "funnel"), ("page_id", "page"), ("form_id", "form"), ("workflow_id", "workflow"),
                          ("experiment_id", "experiment"), ("control_page_id", "page"), ("variant_page_id", "page"),
                          ("kept_page_id", "page")):
            if isinstance(inner.get(key), str):
                add(kind, inner[key])
        for key, kind, pattern in (("form_url", "form", r"/form-builder-v2/([A-Za-z0-9_-]+)"),
                                   ("editor_url", "page", r"/page-builder/([A-Za-z0-9_-]+)"),
                                   ("container_url", "funnel", r"/funnels-websites/(?:funnels|websites)/([A-Za-z0-9_-]+)")):
            value = inner.get(key)
            if isinstance(value, str):
                match = re.search(pattern, value)
                if match:
                    add(kind, match.group(1))
    return [{"kind": kind, "id": value} for kind, value in found]


def by_hand(result):
    lines = result.get("by_hand") if isinstance(result.get("by_hand"), list) else []
    for step in steps_of(result):
        inner = step.get("result") if isinstance(step.get("result"), dict) else {}
        if isinstance(inner.get("by_hand"), list):
            lines = inner["by_hand"]
    return [clip(line) for line in lines if isinstance(line, str) and line.strip()]

#!/usr/bin/env python3
"""Child helper for F14: one independent vision review of one external picture.

Run by `library.py` through `Host.run_child`; the host names the reviewer model connection and
gives only its own key setting to this child. Only the `openai_chat` wire format is proven for a
vision read here, so another format is refused rather than guessed. The answer is the review
record itself; the helper never invents a score or a verdict and never prints a key.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
import uuid

SYSTEM = (
    "You are the independent vision reviewer for external advertising and page pictures. Score the "
    "picture against its brief from 0 to 10 and apply the automatic-fail battery first: any automatic "
    "fail means the picture fails whatever its score. Automatic fails: AF-G1 garbled or misspelled "
    "baked text; AF-G2 logo mutated or invented; AF-G3 key text illegible on a phone; AF-G4 anatomy "
    "error; AF-G5 visible placeholder or bracket token; AF-G6 brand palette drift; AF-G7 demographic, "
    "skin-tone or hair fidelity failure; AF-G8 missing provenance. A score alone never approves a "
    "picture. Return JSON only, with keys: pass (true only when average >= 8.5, triggered_autofails is "
    "empty, and the overlay words match the expected overlay exactly when one is given), average "
    "(number), triggered_autofails (array of AF-G codes), overlay_seen (the exact overlay words read "
    "from the picture, or an empty string), scores (object of category to number), notes (array)."
)


def fail(code, message):
    print(json.dumps({"error_code": code, "error": str(message)[:240]}))
    return 1


def strip_json(text):
    text = str(text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except ValueError:
        return None


def _safe_http():
    """shared-utils/safe_http.py: a key never follows a redirect. A box whose shared-utils is older gets the same in short."""
    import importlib.util, os, pathlib, types
    roots = [*pathlib.Path(globals().get("__file__") or "/").resolve().parents,
             pathlib.Path(os.path.expanduser("~/.openclaw/skills")), pathlib.Path("/data/.openclaw/skills")]
    for helper in (r / "shared-utils" / "safe_http.py" for r in roots):
        if helper.is_file():
            spec = importlib.util.spec_from_file_location("safe_http", helper)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

    class Refuse(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    def open_keyed(request, *args, context=None, **kwargs):
        https = urllib.request.HTTPSHandler(context=context)
        return urllib.request.build_opener(Refuse, https).open(request, *args, **kwargs)

    def open_download(request, *args, **kwargs):
        for name in set(request.headers) - {"User-agent", "Accept", "Range"}:
            request.add_unredirected_header(name, request.headers.pop(name))
        return urllib.request.urlopen(request, *args, **kwargs)
    return types.SimpleNamespace(open_keyed=open_keyed, open_download=open_download)

_open_keyed = _safe_http().open_keyed

def call_reviewer(address, model, key, payload, timeout=180):
    url = address.rstrip("/") + "/chat/completions"
    request = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST")
    request.add_header("Content-Type", "application/json")
    if key:
        request.add_header("Authorization", f"Bearer {key}")
    try:
        response = _open_keyed(request, timeout=timeout)
        raw = response.read()
        data = json.loads(raw.decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        return None, f"the reviewer answered HTTP {exc.code}"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return None, f"the reviewer could not be reached: {type(exc).__name__}"
    try:
        content = data["choices"][0]["message"]["content"]
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    except (KeyError, IndexError, TypeError):
        return None, "the reviewer answered without a message"
    return content, None


def main():
    try:
        request = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return fail("invalid_input", "the review request is not JSON")
    if not isinstance(request, dict) or request.get("operation") != "review":
        return fail("invalid_input", "this helper only reviews pictures")
    if request.get("wire_format") != "openai_chat":
        return fail("unavailable", "only the openai_chat wire format is proven for a vision review")
    address, model = str(request.get("address") or ""), str(request.get("model") or "")
    if not address.startswith(("http://", "https://")) or not model:
        return fail("invalid_input", "the reviewer address and model are required")
    key_env = request.get("key_env")
    key = os.environ.get(str(key_env), "") if key_env else ""
    if key_env and not key:
        return fail("missing_setting", str(key_env))
    try:
        image = base64.b64decode(str(request.get("image_b64") or ""), validate=True)
    except ValueError:
        return fail("invalid_input", "the picture bytes are not valid base64")
    expected = request.get("expected_overlay")
    overlay_note = (
        f"Expected overlay words, exactly: {expected!r}. Report them in overlay_seen and mark AF-G1 if "
        "they are misspelled or missing." if expected is not None else
        "No expected overlay was supplied. Report every visible word in overlay_seen and mark AF-G1 on "
        "any garbled or misspelled text."
    )
    prompt = (
        f"Placement: {request.get('placement') or 'unspecified'}\n"
        f"Usage rights: {request.get('usage_rights') or 'unspecified'}\n{overlay_note}\n"
        "Look at the attached picture and return the JSON review."
    )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:{request.get('mime') or 'image/png'};base64,{base64.b64encode(image).decode('ascii')}"}},
            ]},
        ],
    }
    content, error = call_reviewer(address, model, key, payload)
    if error:
        return fail("review_unavailable", error)
    review = strip_json(content)
    if not isinstance(review, dict):
        return fail("review_unavailable", "the reviewer did not return a JSON review")
    if (not isinstance(review.get("pass"), bool)
            or isinstance(review.get("average"), bool) or not isinstance(review.get("average"), (int, float))
            or not isinstance(review.get("triggered_autofails"), list)
            or not isinstance(review.get("overlay_seen"), str)):
        return fail("review_unavailable", "the reviewer did not return the required review fields")
    session = f"session-{uuid.uuid4().hex[:16]}"
    author_model, author_session = request.get("author_model"), request.get("author_session")
    independent = (not author_model or model != author_model) and (not author_session or session != author_session)
    print(json.dumps({
        "review_id": f"review-{uuid.uuid4().hex[:16]}",
        "reviewer_session": session,
        "reviewer_model": model,
        "author_model": author_model,
        "author_session": author_session,
        "independent_review": bool(independent),
        "reviewed_sha256": request.get("sha256"),
        "pass": review["pass"],
        "average": review["average"],
        "triggered_autofails": [str(item) for item in review["triggered_autofails"]],
        "overlay_seen": review["overlay_seen"],
        "scores": review.get("scores") if isinstance(review.get("scores"), dict) else {},
        "notes": review.get("notes") if isinstance(review.get("notes"), list) else [],
    }))
    return 0


if __name__ == "__main__":
    try:
        code = main()
    except Exception as exc:  # noqa: BLE001 - always answer with JSON, never a traceback or a key
        code = fail("review_unavailable", f"the review helper failed: {type(exc).__name__}")
    sys.exit(code)

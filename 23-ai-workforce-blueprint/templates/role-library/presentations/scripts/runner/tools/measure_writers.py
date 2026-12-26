#!/usr/bin/env python3
"""Measure what nine small writing calls really do, with thinking on (work unit U2).

Three calls to DeepSeek Direct, three to OpenRouter, three to the local router: one each at
low, high and max. It costs a few cents, runs on the operator box only, and is meant to run once.

    python3 measure_writers.py --box-id            print this computer's id, for the settings file
    python3 measure_writers.py --settings FILE     send every call that has no row yet

Model names, limits and prices come from the providers' own lists and from the settings file
(its shape: tests/U2/settings.example.json). Keys come from the environment.

A call gets its row BEFORE it is sent, so a crash or a second start never pays for it twice.
To send one again on purpose, a person takes its row out of the results file first.
Exit: 0 all nine rows are complete, 1 some are not, 2 nothing was sent.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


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

RUN = Path(__file__).resolve().parents[1]
PACK = RUN / "tests" / "fixtures" / "u2-sample-pack.txt"
RESULTS = RUN / "results" / "u2-writer-measure.json"
REFUSAL = "Proof runs only on the operator box."
LEVELS = ("low", "high", "max")
NAMES = {"deepseek": "DeepSeek Direct", "openrouter": "OpenRouter", "router": "the local router"}
# What kind of model was measured, in plain words. The saved file never carries a model id (R61).
MODEL_KINDS = {
    "deepseek": "the fast DeepSeek writer model",
    "openrouter": "the fast DeepSeek writer model through OpenRouter",
    "router": "the fast writer model through the local router",
}
MAX_SAFE_NOTE = ("OpenRouter's one max call did return the whole answer under a quarter of the "
                 "room, bulk writing still stays at high, and only the owner's word changes that.")
KEYS = {"deepseek": "DEEPSEEK_API_KEY", "openrouter": "OPENROUTER_API_KEY",
        "router": "NINEROUTER_API_KEY"}
# The exact "thinking on" fields of each provider (spec R10). No other form may leave this file.
THINKING = {
    "deepseek": lambda level: {"thinking": {"type": "enabled"}, "reasoning_effort": level},
    "openrouter": lambda level: {"reasoning": {"effort": level}},
}
THINKING_KEYS = ("thinking", "reasoning_effort", "reasoning", "include_reasoning", "think")


class Stop(Exception):
    """Nothing was sent. The text is the plain line the person reads."""


class TurnedDown(Exception):
    """The provider said no before it did any work, so this call cost nothing."""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def box_id() -> str:
    """A fingerprint of this Mac's hardware id. "" anywhere else: the operator box is a Mac."""
    try:
        out = subprocess.run(["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
                             capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    found = re.search(r'"IOPlatformUUID" = "([^"]+)"', out)
    return hashlib.sha256(found.group(1).encode()).hexdigest()[:24] if found else ""


def read_settings(path: str | None) -> dict:
    try:
        settings = json.loads(Path(path or "").read_text(encoding="utf-8"))
        return settings if isinstance(settings, dict) else {}
    except (OSError, ValueError):
        return {}


def thinking_is_on(body: dict) -> bool:
    sent = {k: v for k, v in body.items() if k in THINKING_KEYS}
    return any(sent == fields(level) for fields in THINKING.values() for level in LEVELS)


def open_url(provider: str, settings: dict, path: str, body: dict | None = None):
    headers = {"Content-Type": "application/json"}
    key = os.environ.get(KEYS[provider], "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return _open_keyed(urllib.request.Request(
        settings["providers"][provider]["base_url"].rstrip("/") + path, headers=headers,
        data=None if body is None else json.dumps(body).encode()),
        timeout=settings["silence_limit_seconds"])


def read_list(provider: str, settings: dict) -> dict:
    """The provider's live model list, as {model id: entry}, in the provider's own order."""
    try:
        with open_url(provider, settings, "/models") as reply:
            entries = json.loads(reply.read()).get("data") or []
        return {entry["id"]: entry for entry in entries if entry.get("id")}
    except (OSError, ValueError, AttributeError, TypeError, http.client.HTTPException) as exc:
        raise Stop(f"I could not read the list of models from {NAMES[provider]}. I sent nothing. "
                   "Check its key and that it is running, then start this again.") from exc


def pick_model(provider: str, settings: dict, models: dict) -> str:
    start = settings["providers"][provider]["model_starts_with"]
    # An id with ":" is a variant (a free one, for example) with other limits.
    found = [m for m in models if m == start] or [m for m in models
                                                 if m.startswith(start) and ":" not in m]
    if not found:
        raise Stop(f"{NAMES[provider]} no longer lists the writer named in the settings file. "
                   "I sent nothing. Put today's name in the settings file and start this again.")
    return found[0]


def largest_output(entry: dict | None) -> int | None:
    entry = entry or {}
    return (entry.get("max_output_tokens") or entry.get("max_completion_tokens")
            or (entry.get("top_provider") or {}).get("max_completion_tokens"))


def price_of(provider: str, settings: dict, when: datetime | None = None) -> dict:
    """Dollars per million tokens. With no time given: the dearest hour."""
    p = settings["providers"][provider]
    if "provider_rule" in p:
        ceiling = p["provider_rule"]["max_price"]
        return {"in": ceiling["prompt"], "cached_in": ceiling["prompt"], "out": ceiling["completion"]}
    p = settings["providers"][p.get("behind", provider)]
    peak = when is None or (when.weekday() < 5 and any(
        start <= when.hour < end for start, end in p["peak_utc_hours"]))
    prices = p["price_usd_per_million"]
    return (prices["off_peak"], prices["peak"])[peak]    # both are read, so a gap shows up early


def dollars(price: dict, tokens_in: float, tokens_out: float, cached: float = 0) -> float:
    return ((tokens_in - cached) * price["in"] + cached * price["cached_in"]
            + tokens_out * price["out"]) / 1e6


def cost_of(provider: str, settings: dict, usage: dict, when: datetime) -> float | None:
    """What one call cost: the provider's own figure when it gives one, else tokens times price."""
    if "provider_rule" in settings["providers"][provider]:
        cost = usage.get("cost")
        return round(cost, 6) if cost is not None else None
    if usage.get("prompt_tokens") is None or usage.get("completion_tokens") is None:
        return None
    cached = (usage.get("prompt_cache_hit_tokens")
              or (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
    return round(dollars(price_of(provider, settings, when), usage["prompt_tokens"],
                         usage["completion_tokens"], cached), 6)


def build_body(provider: str, level: str, model: str, pack: str, settings: dict) -> dict:
    p = settings["providers"][provider]
    body = {"model": model, "messages": [{"role": "user", "content": pack}],
            "max_tokens": settings["output_room_tokens"], "stream": True,
            "stream_options": {"include_usage": True},
            **THINKING[p.get("behind", provider)](level)}
    if "provider_rule" in p:
        body["provider"] = p["provider_rule"]
    return body


def send(provider: str, body: dict, settings: dict) -> dict:
    """Send one streaming call and time it. The only place in this file that can spend money."""
    if not thinking_is_on(body):
        raise ValueError("a call without thinking on is never sent")
    first_piece = first_word = finish = note = None
    thinking, answer, usage = False, [], {}
    began = heard = time.monotonic()
    try:
        with open_url(provider, settings, "/chat/completions", body) as reply:
            for line in reply:
                if time.monotonic() - heard > settings["silence_limit_seconds"]:
                    raise TimeoutError            # "still here" lines are not a sign of life
                if not line.startswith(b"data:") or line[5:].strip() == b"[DONE]":
                    continue
                chunk = json.loads(line[5:])
                usage = chunk.get("usage") or usage
                if chunk.get("error"):
                    note = "The provider stopped in the middle with an error."
                choice = (chunk.get("choices") or [{}])[0]
                finish = choice.get("finish_reason") or finish
                delta = choice.get("delta") or {}
                thought = (delta.get("reasoning_content") or delta.get("reasoning_details")
                           or delta.get("reasoning"))
                words = delta.get("content") or ""
                if thought or words:
                    heard = time.monotonic()
                    if first_piece is None:
                        first_piece = round(heard - began, 3)
                    if words.strip() and first_word is None:
                        first_word = round(heard - began, 3)
                thinking = thinking or bool(thought)
                answer.append(words)
    except urllib.error.HTTPError as exc:
        if exc.code < 500 or exc.code == 503:
            # Only a "bad request" reply says anything useful; the others can echo part of the key.
            why = exc.read(300).decode("utf-8", "replace") if exc.code == 400 else ""
            why = why.replace(os.environ.get(KEYS[provider]) or "\0", "(key)")
            raise TurnedDown(f"HTTP {exc.code} {why}".strip()) from exc
        note = f"The provider failed after it took the call (HTTP {exc.code})."
    except urllib.error.URLError as exc:      # the request never reached the provider whole
        raise TurnedDown(type(exc.reason).__name__) from exc
    except (OSError, ValueError, AttributeError, TypeError, http.client.HTTPException) as exc:
        note = f"The answer stopped before its end ({type(exc).__name__})."
    text = "".join(answer)
    return {
        "seconds_to_first_piece": first_piece,
        "thinking_streamed": thinking,
        "seconds_to_first_answer_word": first_word,
        "total_seconds": round(time.monotonic() - began, 3),
        "thinking_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
        "answer_characters": len(text),
        "whole_answer": finish == "stop" and bool(text.strip()) and note is None,
        "finish_reason": finish,
        "tokens_in": usage.get("prompt_tokens"),
        "tokens_out": usage.get("completion_tokens"),
        "note": note,
        "usage": usage,
    }


def model_kind(provider: str) -> str:
    return MODEL_KINDS.get(provider, "the fast writer model")


def fix_saved(results: dict) -> bool:
    """Stand the two fixed values in every saved file. True when anything moved.

    `max_safe_for_bulk` stays false: one good max call never raises the bulk level by itself.
    Saved rows carry the kind of model in plain words, never a model id.
    """
    changed = False
    if results.get("max_safe_for_bulk") is not False:
        results["max_safe_for_bulk"] = False
        changed = True
    if results.get("max_safe_for_bulk_note") != MAX_SAFE_NOTE:
        results["max_safe_for_bulk_note"] = MAX_SAFE_NOTE
        changed = True
    for row in results.get("rows") or []:
        if not isinstance(row, dict):
            continue
        kind = model_kind(str(row.get("provider") or ""))
        old = row.get("model")
        if old != kind:
            row["model"] = kind
            changed = True
        request = row.get("request")
        if isinstance(request, dict) and "model" in request and request["model"] != kind:
            request["model"] = kind
            changed = True
        if isinstance(old, str) and old and isinstance(row.get("note"), str) and old in row["note"]:
            row["note"] = row["note"].replace(old, kind)
            changed = True
    return changed


def save(results: dict) -> None:
    """Written beside, then renamed, so a crash never leaves half a file."""
    beside = RESULTS.with_suffix(".tmp")
    with open(beside, "w", encoding="utf-8") as out:
        json.dump(results, out, indent=1)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    os.replace(beside, RESULTS)


def measure(settings: dict) -> int:
    if RESULTS.exists():
        try:
            results = json.loads(RESULTS.read_text(encoding="utf-8"))
            have = {(row["provider"], row["level"]) for row in results["rows"]}
        except (ValueError, KeyError, TypeError) as exc:
            raise Stop("I could not read the numbers saved last time, so I cannot tell what is "
                       "already paid for. I sent nothing. Put the saved file right first.") from exc
    else:
        results, have = {"rows": []}, set()
    if fix_saved(results):
        RESULTS.parent.mkdir(parents=True, exist_ok=True)
        save(results)
    todo = [(p, level) for p in NAMES for level in LEVELS if (p, level) not in have]
    if todo:
        pack = PACK.read_text(encoding="utf-8")
        for provider in ("deepseek", "openrouter"):
            if not os.environ.get(KEYS[provider], "").strip():
                raise Stop(f"There is no key for {NAMES[provider]} here. I sent nothing. "
                           "Load the keys, then start this again.")
        lists = {p: read_list(p, settings) for p in NAMES}
        models = {p: pick_model(p, settings, lists[p]) for p in NAMES}

        tokens_in, room = len(pack) / 4, settings["output_room_tokens"]
        guess = sum(dollars(price_of(p, settings, datetime.now(timezone.utc)), tokens_in,
                            settings["guess_output_tokens"][level]) for p, level in todo)
        most = sum(dollars(price_of(p, settings), tokens_in, room) for p, _ in todo)
        print(f"I am about to send {len(todo)} small writing calls. Thinking is on in every one.")
        print(f"My cost guess is ${guess:.2f}. The most it could cost is ${most:.2f}.", flush=True)
        if most > settings["money_limit_usd"]:
            raise Stop(f"That could pass the limit of ${settings['money_limit_usd']:.2f} in the "
                       "settings file. I sent nothing. Raise the limit there if that is fine.")
        results.setdefault("cost_guesses", []).append(
            {"printed_at": now(), "calls": len(todo), "guess_usd": round(guess, 4),
             "most_usd": round(most, 4)})

    for provider, level in todo:
        behind = settings["providers"][provider].get("behind", provider)
        body = build_body(provider, level, models[provider], pack, settings)
        from_list = provider
        largest = largest_output(lists[provider].get(models[provider]))
        if largest is None and behind != provider:    # the router's list may leave it out
            from_list = behind
            largest = largest_output(lists[behind].get(models[provider].split("/", 1)[-1]))
        began = datetime.now(timezone.utc)
        kind = model_kind(provider)
        saved_request = {k: v for k, v in body.items() if k != "messages"}
        if "model" in saved_request:
            saved_request["model"] = kind
        row = {"provider": provider, "level": level, "model": kind, "state": "sent",
               "sent_at": now(), "largest_output_tokens": largest,
               "largest_output_from": largest and f"{from_list} list",
               "request": saved_request}
        results["rows"].append(row)
        save(results)
        try:
            row.update(send(provider, body, settings))
        except TurnedDown as exc:
            results["rows"].remove(row)
            results.setdefault("turned_down", []).append(
                {"provider": provider, "level": level, "at": now(), "why": str(exc)})
            print(f"{NAMES[provider]}, {level}: turned down. It cost nothing.", flush=True)
        else:
            row["cost_usd"] = cost_of(provider, settings, row.pop("usage"), began)
            row["state"] = "done"
            print(f"{NAMES[provider]}, {level}: " + (
                f"the whole answer came back in {row['total_seconds']:.0f} seconds."
                if row["whole_answer"] else "the answer did not come back whole. I wrote that down."),
                flush=True)
        save(results)

    done = [row for row in results["rows"] if row.get("state") == "done"]
    if len(done) == len(NAMES) * len(LEVELS):
        print("All nine calls are done and their numbers are saved.")
        return 0
    if len(results["rows"]) > len(done):
        print("A call was cut off when this stopped last time. It may have cost money, so I did "
              "not send it again. A person can take its row out to have it sent once more.")
    if len(results["rows"]) < len(NAMES) * len(LEVELS):
        print("Some calls were turned down. Fix the cause and start this again. "
              "Only the missing ones will be sent.")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--settings", help="the settings file that names the operator box")
    parser.add_argument("--box-id", action="store_true", help="print this computer's id and stop")
    args = parser.parse_args(argv)
    mine = box_id()
    if args.box_id:
        print(mine or "This computer has no id I can read, so it cannot be the operator box.")
        return 0
    settings = read_settings(args.settings)
    if not mine or mine != settings.get("operator_box_id"):
        print(REFUSAL)
        return 2
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    folder = os.open(RESULTS.parent, os.O_RDONLY)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return measure(settings)
    except BlockingIOError:
        print("This is already running in another window. I sent nothing. Let that one finish.")
    except KeyError as exc:
        print(f"The settings file is missing the line {exc}. I sent nothing. "
              "Add it (the example file shows how), then start this again.")
    except Stop as exc:
        print(exc)
    finally:
        os.close(folder)
    return 2


if __name__ == "__main__":
    sys.exit(main())

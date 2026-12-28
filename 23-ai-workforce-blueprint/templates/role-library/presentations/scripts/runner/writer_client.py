"""The writer client: one interface for every writing, planning and checking unit.

Spec 02 R9, R10, R14, R24, R49, R61 and the lane contract RUN/CONTRACT.md.

A lane unit sees ONE call:

    answer = given.writer.write(shared, own, pictures=())
    answer.text

The runner hands `given.writer` by asking the writers object for `writer_for(unit, rung)`
(runner.py: `_writer_for`). `WriterClient` is that writers object:

    client = WriterClient(box=Box(...), live_models=...)      # or detect_box() / from_box()
    client.writer_for(unit, rung)            # bulk / next / strong / checker for this box and rung
    client.room(in_flight)                   # width now (R9), for Runner(provider_limit=client)
    client.picks()                           # model ids picked at run start (for the plan screen)

The writer client owns:
  * the 02 R49 table as code: bulk writer, next writer (rung 3), strong writer (rung 4) and
    checker for each kind of box, in the owner's order (P7: DeepSeek Direct first, OpenRouter
    second); the local router in claude-nine; Ollama Cloud only in Saver or when it is the only
    writer set up; no writer key opens the `slow_provider` decision, never refuses to start;
  * the exact "thinking on" fields per provider (02 R10): every request carries its provider's
    thinking-on field and never thinking disabled / effort none / think false;
  * streaming with the stall watch (02 R14): 30 s to the first streamed piece, 20 s between
    pieces; a provider recorded as not streaming its thinking waits the unit's silence limit;
  * thinking always on, level per unit kind, the output room from providers.yaml, and the
    empty-answer guard: thinking_used_all_room, one level lower, thinking still on (02 R10);
  * the ramp and the brake (02 R9): start at the saved width or 100, double after 50 clean
    answers, halve on 429/402 caused by calls in flight, climb back 10 percent per 20 clean
    answers, Standard mode cap, and one shared in-flight counter per provider account on the box
    next to the KIE counter;
  * every OpenRouter call carries the provider rule and price ceiling from providers.yaml.

No model id, provider limit or price is typed in this file (R61): writer ids come from the live
model list, writer limits, starting values and the OpenRouter ceiling from JOB/providers.yaml.
"""
from __future__ import annotations

import base64
import contextlib
import fcntl
import hashlib
import json
import mimetypes
import os
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .unit_api import Answer, Failed, UnitFailed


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

HERE = Path(__file__).resolve().parent
DEFAULT_PROVIDERS = HERE.parent / "presentation_job" / "providers.yaml"

# The plan-screen line and receipt line for the one named exception (02 R24, R49): a box with a
# DeepSeek key and nothing else can only check its writing with the same model family.
DEEPSEEK_ONLY_EXCEPTION_LINE = "Add an OpenRouter key so a different model can check the work."

SLOW_PROVIDER_QUESTION = ("This will be slow with your current setup. Add a DeepSeek key (best) "
                          "or an OpenRouter key, or keep going?")
NO_WRITER_REASON = ("I do not have a key yet for a writing service. Add a DeepSeek key (best) "
                    "or an OpenRouter key, or keep going.")

# Provider names (not model ids: the ids always come from the live list).
DEEPSEEK = "deepseek"
OPENROUTER = "openrouter"
OLLAMA = "ollama"
ROUTER = "router"

# The thinking levels each provider family accepts, lowest to highest (02 R10, 05 4b).
LEVELS = {
    "deepseek": ("low", "high", "max"),
    "openrouter": ("low", "high", "max"),
    "ollama": ("low", "medium", "high"),
}


# --------------------------------------------------------------------------------------------------
# settings and providers.yaml
# --------------------------------------------------------------------------------------------------

def _strip_inline_comment(body: str) -> str:
    """Drop a YAML trailing comment outside quotes (a '#' at start or after whitespace)."""
    quote = ""
    i = 0
    while i < len(body):
        ch = body[i]
        if quote:
            if quote == '"' and ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or body[i - 1] in " \t"):
            return body[:i].rstrip()
        i += 1
    return body


def _yaml_subset(text: str) -> dict:
    """The block-mapping subset providers.yaml uses (2-space indents), no third-party dependency."""
    root: dict = {}
    stack: List[Tuple[int, dict]] = [(-1, root)]
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip() or line.strip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        body = _strip_inline_comment(line.strip())
        if ":" not in body:
            continue
        key, _, rest = body.partition(":")
        key, rest = key.strip(), rest.strip()
        while stack and indent <= stack[-1][0]:
            stack.pop()
        if not stack:
            stack.append((-1, root))
        parent = stack[-1][1]
        if rest == "":
            child: dict = {}
            parent[key] = child
            stack.append((indent, child))
        else:
            parent[key] = _scalar(rest)
    return root


def _scalar(tok: str) -> Any:
    tok = tok.strip()
    low = tok.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("null", "~", ""):
        return None
    if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in "'\"":
        return tok[1:-1]
    try:
        return int(tok)
    except ValueError:
        pass
    try:
        return float(tok)
    except ValueError:
        return tok


def load_providers(path: Optional[Path] = None) -> dict:
    """providers.yaml parsed. PyYAML when present, else the tiny block-mapping reader above."""
    p = Path(path) if path is not None else DEFAULT_PROVIDERS
    text = p.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore
        data = yaml.safe_load(text)
        if isinstance(data, dict):
            return data
    except Exception:  # noqa: BLE001 -- no PyYAML on a client box: the subset reader is enough
        pass
    return _yaml_subset(text)


class WriterConfigError(RuntimeError):
    """providers.yaml is missing a value the writer client needs."""


@dataclass(frozen=True)
class WriterSettings:
    """The writer's starting values. Every number is read from providers.yaml: none is typed here."""
    output_room_tokens: int
    stall_first_seconds: float
    stall_between_seconds: float
    start_width: int
    ramp_clean_answers: int
    brake_cut: float
    brake_wait_seconds: float
    grow_back: float
    grow_every_clean_answers: int
    standard_cap: int
    unreachable_wait_seconds: float
    u2_results: str
    silence_seconds: Mapping[str, float] = field(default_factory=dict)

    @classmethod
    def from_providers(cls, providers: Mapping[str, Any]) -> "WriterSettings":
        block = providers.get("writer") if isinstance(providers, Mapping) else None
        if not isinstance(block, Mapping):
            raise WriterConfigError("providers.yaml has no writer settings block")
        ints = ("output_room_tokens", "start_width", "ramp_clean_answers",
                "grow_every_clean_answers", "standard_cap")
        floats = ("stall_first_seconds", "stall_between_seconds", "brake_cut",
                  "brake_wait_seconds", "grow_back", "unreachable_wait_seconds")
        missing = [name for name in (*ints, *floats, "u2_results")
                   if name not in block or block.get(name) is None]
        if missing:
            raise WriterConfigError("providers.yaml writer is missing " + ", ".join(missing))
        raw_silence = block.get("silence_seconds") if isinstance(block.get("silence_seconds"), Mapping) else {}
        silence = {str(k): float(v) for k, v in raw_silence.items()}
        return cls(
            output_room_tokens=int(block["output_room_tokens"]),
            stall_first_seconds=float(block["stall_first_seconds"]),
            stall_between_seconds=float(block["stall_between_seconds"]),
            start_width=int(block["start_width"]),
            ramp_clean_answers=int(block["ramp_clean_answers"]),
            brake_cut=float(block["brake_cut"]),
            brake_wait_seconds=float(block["brake_wait_seconds"]),
            grow_back=float(block["grow_back"]),
            grow_every_clean_answers=int(block["grow_every_clean_answers"]),
            standard_cap=int(block["standard_cap"]),
            unreachable_wait_seconds=float(block["unreachable_wait_seconds"]),
            u2_results=str(block["u2_results"]),
            silence_seconds=silence,
        )


# --------------------------------------------------------------------------------------------------
# the box and what it has (02 R49)
# --------------------------------------------------------------------------------------------------

@dataclass
class Box:
    """What this computer has set up for writing. Never carries a real key into logs or results."""
    kind: str = "openclaw"                     # openclaw | claude-code | claude-nine
    deepseek_key: str = ""
    openrouter_key: str = ""
    ollama_key: str = ""
    deepseek_base: str = "https://api.deepseek.com/v1"
    openrouter_base: str = "https://openrouter.ai/api/v1"
    ollama_base: str = "https://ollama.com"
    router_base: str = ""
    router_token: str = ""                     # not read from anywhere by default; U2 confirms if needed
    ollama_model: str = ""                     # the model the box is already set to use (Saver)
    ollama_plan_limit: Optional[int] = None    # from the resource profile when present
    openclaw_default_model: str = ""


def _literal_key(value: Any) -> str:
    """An apiKey value that can really be sent. Placeholders and env names are not keys."""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or text.startswith("$") or text.startswith("env:") or "${" in text:
        return ""
    low = text.lower()
    if low in ("null", "none", "true", "false") or "placeholder" in low or "your_" in low:
        return ""
    return text


def _provider_entries(providers: Any) -> List[Mapping[str, Any]]:
    if isinstance(providers, Mapping):
        out = []
        for name, body in providers.items():
            if isinstance(body, Mapping):
                out.append({"name": name, **body})
        return out
    if isinstance(providers, list):
        return [dict(item) for item in providers if isinstance(item, Mapping)]
    return []


def _entry_key(entry: Mapping[str, Any]) -> str:
    return _literal_key(entry.get("apiKey") or entry.get("api_key") or entry.get("key"))


def _strip_provider_prefix(model: str) -> str:
    text = (model or "").strip()
    for prefix in ("ollama/", "openrouter/", "deepseek/"):
        if text.startswith(prefix):
            return text[len(prefix):]
    return text


def _default_openclaw_path(env: Mapping[str, str]) -> Path:
    root = env.get("OPENCLAW_ROOT")
    base = Path(root) if root else Path.home() / ".openclaw"
    return base / "openclaw.json"


def _claude_nine_settings(path: Optional[Path]) -> Dict[str, str]:
    p = Path(path) if path is not None else Path.home() / ".claude-nine" / "settings.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: Dict[str, str] = {}
    if isinstance(data, Mapping):
        env_block = data.get("env") if isinstance(data.get("env"), Mapping) else {}
        base = env_block.get("ANTHROPIC_BASE_URL") or data.get("ANTHROPIC_BASE_URL")
        if isinstance(base, str) and base.strip():
            out["ANTHROPIC_BASE_URL"] = base.strip().rstrip("/")
    return out


def _normalise_ollama_base(url: str) -> str:
    base = url.strip().rstrip("/")
    if base.endswith("/api"):
        base = base[:-4] + "/v1"
    return base


def detect_box(*, host: Optional[str] = None, env: Optional[Mapping[str, str]] = None,
               openclaw_path: Optional[Path] = None,
               claude_settings_path: Optional[Path] = None) -> Box:
    """Find the writer keys and addresses the box already has, without printing any value.

    OpenClaw: openclaw.json models.providers.<name> (02 R49). claude-nine: the router address
    only; no key is read at all. Plain Claude Code: the key location is UNDETERMINED (U28
    confirms); until then environment keys are honoured, same as the matching OpenClaw row.
    """
    environ = dict(os.environ if env is None else env)
    router_base = environ.get("ANTHROPIC_BASE_URL", "").strip()
    loopback = urllib.parse.urlsplit(router_base).hostname in ("127.0.0.1", "localhost", "::1")
    is_claude_nine = (host == "claude-nine" or environ.get("PRESENTATION_HOST") == "claude-nine"
                      or (bool(router_base) and loopback))
    if is_claude_nine:
        base = router_base or _claude_nine_settings(claude_settings_path).get("ANTHROPIC_BASE_URL", "")
        if base:
            return Box(kind="claude-nine", router_base=base.rstrip("/"))

    path = Path(openclaw_path) if openclaw_path is not None else _default_openclaw_path(environ)
    box = Box(kind="claude-code" if host == "claude-code" else "openclaw")
    doc: Mapping[str, Any] = {}
    try:
        if path.is_file():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, Mapping):
                doc = loaded
    except (OSError, ValueError):
        doc = {}
    models = doc.get("models") if isinstance(doc.get("models"), Mapping) else {}
    for entry in _provider_entries(models.get("providers")):
        name = str(entry.get("name") or entry.get("id") or "").lower()
        entry_base = str(entry.get("baseUrl") or entry.get("base_url") or "").strip().rstrip("/")
        hay = f"{name} {entry_base}".lower()
        if "deepseek" in hay and not box.deepseek_key:
            box.deepseek_key = _entry_key(entry)
            if entry_base:
                box.deepseek_base = entry_base
        elif "openrouter" in hay and not box.openrouter_key:
            box.openrouter_key = _entry_key(entry)
            if entry_base:
                box.openrouter_base = entry_base
        elif "ollama" in hay and not box.ollama_key:
            box.ollama_key = _entry_key(entry)
            if entry_base:
                box.ollama_base = entry_base
    agents = doc.get("agents") if isinstance(doc.get("agents"), Mapping) else {}
    default_model = (agents.get("defaults") or {}).get("model") if isinstance(agents, Mapping) else None
    if isinstance(default_model, str) and default_model.strip():
        box.openclaw_default_model = default_model.strip()
        if "ollama" in default_model.lower():
            box.ollama_model = _strip_provider_prefix(default_model)

    # Plain Claude Code / env-only boxes: same as the matching OpenClaw row. Never a value printed.
    box.deepseek_key = box.deepseek_key or _literal_key(environ.get("DEEPSEEK_API_KEY"))
    box.openrouter_key = box.openrouter_key or _literal_key(environ.get("OPENROUTER_API_KEY"))
    box.ollama_key = box.ollama_key or _literal_key(
        environ.get("OLLAMA_CLOUD_API_KEY") or environ.get("OLLAMA_API_KEY"))
    if environ.get("DEEPSEEK_BASE_URL"):
        box.deepseek_base = str(environ["DEEPSEEK_BASE_URL"]).rstrip("/")
    if environ.get("OPENROUTER_BASE_URL"):
        box.openrouter_base = str(environ["OPENROUTER_BASE_URL"]).rstrip("/")
    if environ.get("OLLAMA_CLOUD_URL"):
        box.ollama_base = _normalise_ollama_base(str(environ["OLLAMA_CLOUD_URL"]))
    if not box.ollama_model:
        box.ollama_model = _strip_provider_prefix(str(environ.get("OLLAMA_CLOUD_MODEL") or ""))
    return box


WRITER_MODES = ("ultra", "standard", "saver")


def writer_mode(recorded: Any) -> str:
    """Map the person's recorded mode to a writer mode, in this one place.

    The run records the choice as Ultra, Standard or Saver (spec 04 lines
    126/139; Presentation-Dept.spec.md lines 199, 768-778). No recorded choice
    gets the spec's recommended default: ultra. Anything else is refused in
    plain words, never turned into ultra. Economy maps to saver: the plan
    screen's word Saver is saved as the value economy.
    """
    if recorded is None:
        return "ultra"
    want = str(recorded).strip().lower()
    if not want:
        return "ultra"
    if want == "economy":
        return "saver"
    if want in WRITER_MODES:
        return want
    raise ValueError(f"I do not know a mode called {str(recorded).strip()!r}. "
                     "The choices are Ultra, Standard and Saver.")


def box_row(box: Box, mode: str = "ultra") -> str:
    """Which row of the 02 R49 table this box is."""
    if mode == "saver":
        return "ollama-only" if (box.ollama_key or box.ollama_model or box.kind == "claude-nine") else "none"
    if box.kind == "claude-nine":
        return "claude-nine" if box.router_base else "none"
    if box.deepseek_key and box.openrouter_key:
        return "both"
    if box.deepseek_key:
        return "deepseek-only"
    if box.openrouter_key:
        return "openrouter-only"
    if box.ollama_key:
        return "ollama-only"
    return "none"


# --------------------------------------------------------------------------------------------------
# model families and picks from the live list (never a model id typed into code)
# --------------------------------------------------------------------------------------------------

def family_of(model_id: str) -> str:
    """The model family a checker must differ from (02 R24): a family, not just a different id."""
    low = (model_id or "").strip().lower()
    if any(word in low for word in ("claude", "opus", "sonnet", "haiku")):
        return "claude"
    if "gemini" in low or low.startswith("gemma"):
        return "gemini"
    if "gpt" in low or "chatgpt" in low or low.startswith(("o1", "o3", "o4")):
        return "openai"
    if "deepseek" in low or low.startswith("ds/") or low.startswith("ds-"):
        return "deepseek"
    if "qwen" in low:
        return "qwen"
    if "llama" in low or "meta" in low:
        return "meta"
    if "mistral" in low or "mixtral" in low:
        return "mistral"
    return low.replace("/", "-").split("-")[0] if low else ""


def _entries(models: Any) -> List[Dict[str, Any]]:
    """Live model list -> [{'id': ...}]. Accepts strings, dicts, {'data': [...]} and {'models': [...]}."""
    if isinstance(models, Mapping):
        models = models.get("data") or models.get("models") or models.get("ids") or []
    out: List[Dict[str, Any]] = []
    for item in models or ():
        if isinstance(item, str) and item.strip():
            out.append({"id": item.strip()})
        elif isinstance(item, Mapping):
            raw = item.get("id") or item.get("name") or item.get("model") or item.get("tag")
            if isinstance(raw, str) and raw.strip():
                out.append(dict(item, id=raw.strip()))
    return out


def _ids(entries: Iterable[Mapping[str, Any]]) -> List[str]:
    return [str(e["id"]) for e in entries]


def _is_free(model_id: str) -> bool:
    # 05 4a: OpenRouter free models are never used for a swarm.
    return model_id.strip().lower().endswith(":free")


def _paid(ids: Sequence[str]) -> List[str]:
    return [mid for mid in ids if not _is_free(mid)]


def _deepseek_flash(ids: Sequence[str]) -> Optional[str]:
    for mid in ids:
        if "flash" in mid.lower():
            return mid
    for mid in ids:
        if "pro" not in mid.lower():
            return mid
    return ids[0] if ids else None


def _deepseek_pro(ids: Sequence[str], flash: Optional[str] = None) -> Optional[str]:
    for mid in ids:
        if "pro" in mid.lower():
            return mid
    for mid in ids:
        if mid != flash:
            return mid
    return flash


def _or_flash(ids: Sequence[str]) -> Optional[str]:
    """The OpenRouter flash pick: the flash id of the same family DeepSeek serves."""
    pool = _paid(ids)
    for mid in pool:
        low = mid.lower()
        if "deepseek" in low and "flash" in low:
            return mid
    for mid in pool:
        if "flash" in mid.lower():
            return mid
    return None


def _matches_gemini_flash(low: str) -> bool:
    return "gemini" in low and "flash" in low


def _matches_gpt_mini(low: str) -> bool:
    return "gpt" in low and "mini" in low


def _matches_claude_haiku(low: str) -> bool:
    return "claude" in low and "haiku" in low


def _matches_claude_sonnet(low: str) -> bool:
    return "claude" in low and "sonnet" in low


def _matches_gpt_family(low: str) -> bool:
    return "gpt" in low


def _matches_gemini_pro(low: str) -> bool:
    return "gemini" in low and "pro" in low


DIFFERENT_FAMILY_ORDER = (
    ("gemini flash", _matches_gemini_flash),
    ("gpt mini", _matches_gpt_mini),
    ("claude haiku", _matches_claude_haiku),
)
STRONG_ORDER = (
    ("claude sonnet", _matches_claude_sonnet),
    ("gpt", _matches_gpt_family),
    ("gemini pro", _matches_gemini_pro),
)


def _or_strong(ids: Sequence[str]) -> Optional[str]:
    pool = _paid(ids)
    for _, pred in STRONG_ORDER:
        for mid in pool:
            if pred(mid.lower()):
                return mid
    for mid in pool:
        if family_of(mid) in ("claude", "openai", "gemini"):
            return mid
    return pool[0] if pool else None


def _or_different(ids: Sequence[str], avoid_families: Iterable[str]) -> Optional[str]:
    avoid = {f for f in avoid_families if f}
    pool = _paid(ids)
    for _, pred in DIFFERENT_FAMILY_ORDER:
        for mid in pool:
            if pred(mid.lower()) and family_of(mid) not in avoid:
                return mid
    for mid in pool:
        if family_of(mid) not in avoid:
            return mid
    return None


def _router_ds_flash(ids: Sequence[str]) -> Optional[str]:
    """Router id for the DeepSeek Direct flash model: a `ds/` id first (R49)."""
    for mid in ids:
        low = mid.lower()
        if low.startswith("ds/") and "flash" in low:
            return mid
    for mid in ids:
        if mid.lower().startswith("ds/"):
            return mid
    for mid in ids:
        low = mid.lower()
        if "deepseek" in low and "flash" in low:
            return mid
    for mid in ids:
        if "deepseek" in mid.lower():
            return mid
    return None


def _router_or_flash(ids: Sequence[str]) -> Optional[str]:
    """Router second writer (R49): an OpenRouter DeepSeek flash id, else empty."""
    pool = [mid for mid in _paid(ids) if not mid.lower().startswith("ds/")]
    for mid in pool:
        low = mid.lower()
        if low.startswith(OPENROUTER + "/") and "deepseek" in low and "flash" in low:
            return mid
    for mid in pool:
        low = mid.lower()
        if low.startswith(DEEPSEEK + "/") and "flash" in low:
            return mid
    return None


def _router_strong(ids: Sequence[str]) -> Optional[str]:
    """Router strong writer (R49): the router's strong chain id if listed, else a Claude model."""
    for mid in ids:
        low = mid.lower()
        if "opus" in low and "chain" in low:
            return mid
    for mid in ids:
        low = mid.lower()
        if "claude" in low and ("opus" in low or "sonnet" in low):
            return mid
    for mid in ids:
        if "claude" in mid.lower():
            return mid
    return None


def _router_different(ids: Sequence[str], avoid_families: Iterable[str]) -> Optional[str]:
    return _or_different(ids, avoid_families)


def _ollama_size(entry: Mapping[str, Any]) -> Optional[float]:
    for key in ("parameter_count", "parameters", "params", "size", "size_bytes", "size_b"):
        value = entry.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return float(value)
    return None


def _ollama_largest(entries: Sequence[Mapping[str, Any]], bulk: Optional[str]) -> Optional[str]:
    sized = [(e["id"], _ollama_size(e)) for e in entries]
    sized = [(mid, size) for mid, size in sized if size is not None]
    if sized:
        return max(sized, key=lambda pair: pair[1])[0]
    ids = _ids(entries)
    for token in ("pro", "large", "max", "big"):
        for mid in ids:
            if token in mid.lower():
                return mid
    for mid in ids:
        if mid != bulk:
            return mid
    return bulk or (ids[0] if ids else None)


def _ollama_family_pick(ids: Sequence[str], avoid_families: Iterable[str]) -> Optional[str]:
    avoid = {f for f in avoid_families if f}
    for _, pred in DIFFERENT_FAMILY_ORDER:
        for mid in ids:
            if pred(mid.lower()) and family_of(mid) not in avoid:
                return mid
    for mid in ids:
        if family_of(mid) not in avoid:
            return mid
    for mid in ids:
        return mid
    return None


@dataclass(frozen=True)
class Pick:
    """One chosen writer: where it lives and how it is called."""
    role: str                    # bulk | next | strong | checker
    provider: str                # deepseek | openrouter | ollama | router
    model: str
    thinking_kind: str           # deepseek | openrouter | ollama  (which thinking-on fields to send)
    limit_key: str               # deepseek.flash | deepseek.pro | openrouter | ollama | router
    family: str = ""
    base_url: str = ""


# --------------------------------------------------------------------------------------------------
# shared in-flight counter, next to the KIE counter (02 R9, R3)
# --------------------------------------------------------------------------------------------------

def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return True


def _key_tag(key: str) -> str:
    text = (key or "").strip()
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12] if text else "nokey"


def default_counter_root() -> Path:
    """Next to the KIE counter. DSAF_GOVERNOR_DIR moves both; PRESENTATION_WRITER_DIR moves only this."""
    override = os.environ.get("PRESENTATION_WRITER_DIR")
    if override:
        return Path(override)
    base = os.environ.get("DSAF_GOVERNOR_DIR")
    root = Path(base) if base else Path.home() / ".cache" / "drama-song-ad-factory"
    return root / "writer-inflight"


class SharedInflight:
    """One small counter file per provider account on the box, shared by every runner.

    Files in <counter_root>/<bucket>-<account tag>/:
        inflight.json   {"slots": [{"id": ..., "pid": ..., "t": ...}]}
        width.json      {"saved_width": N}   the highest clean width for this account on this box
        bucket.lock     held (flock) while either file is read or written
    The key itself is never written: the folder carries the first 12 letters of its hash only.
    """

    def __init__(self, root: Optional[Path], bucket: str, account: str = "") -> None:
        self.dir = Path(root or default_counter_root()) / f"{bucket}-{_key_tag(account)}"
        self.slots_file = self.dir / "inflight.json"
        self.width_file = self.dir / "width.json"

    @contextlib.contextmanager
    def _locked(self):
        # shortcut: no Windows (no fcntl there, same as the shared picture counter)
        self.dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.dir / "bucket.lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _read_slots(self) -> List[Dict[str, Any]]:
        try:
            data = json.loads(self.slots_file.read_text(encoding="utf-8"))
            rows = data.get("slots") if isinstance(data, Mapping) else []
        except (OSError, ValueError):
            return []
        live = []
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, Mapping) and isinstance(row.get("id"), str):
                pid = row.get("pid")
                if isinstance(pid, int) and _alive(pid):
                    live.append(dict(row))
        return live

    @staticmethod
    def _write(path: Path, value: Any) -> None:
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
        tmp.write_text(json.dumps(value), encoding="utf-8")
        os.replace(tmp, path)

    def count(self) -> int:
        with self._locked():
            return len(self._read_slots())

    def slot(self, limit: Optional[int], *, sleep: Callable[[float], None] = time.sleep,
             clock: Callable[[], float] = time.time) -> "_Slot":
        """Hold one in-flight slot. With a published limit, waits until a slot is free."""
        return _Slot(self, limit, sleep=sleep, clock=clock)

    def _release(self, slot_id: str) -> None:
        try:
            with self._locked():
                slots = [s for s in self._read_slots() if s.get("id") != slot_id]
                self._write(self.slots_file, {"slots": slots})
        except OSError:
            pass  # a stale slot is pruned by the next reader when its process is gone

    def saved_width(self) -> int:
        try:
            with self._locked():
                data = json.loads(self.width_file.read_text(encoding="utf-8"))
            value = data.get("saved_width")
            return int(value) if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0
        except (OSError, ValueError, TypeError, AttributeError):
            return 0

    def save_width(self, width: int) -> None:
        try:
            with self._locked():
                self._write(self.width_file, {"saved_width": int(width)})
        except OSError:
            pass  # only the next run's head start is lost


class _Slot:
    def __init__(self, shared: SharedInflight, limit: Optional[int],
                 sleep: Callable[[float], None], clock: Callable[[], float]) -> None:
        self._shared, self._limit, self._sleep, self._clock = shared, limit, sleep, clock
        self._id: Optional[str] = None

    def __enter__(self) -> "_Slot":
        me = {"id": uuid.uuid4().hex, "pid": os.getpid(), "t": self._clock()}
        while True:
            with self._shared._locked():
                slots = self._shared._read_slots()
                if self._limit is None or len(slots) < int(self._limit):
                    slots.append(me)
                    self._shared._write(self._shared.slots_file, {"slots": slots})
                    self._id = me["id"]
                    return self
            self._sleep(0.02)

    def __exit__(self, *exc: Any) -> None:
        if self._id:
            self._shared._release(self._id)
            self._id = None


# --------------------------------------------------------------------------------------------------
# the ramp and the brake (02 R9)
# --------------------------------------------------------------------------------------------------

class ProviderWidth:
    """The width this run may have in flight on one provider account, and its ramp and brake.

    Published limit: that number from the first second (no slow start); Standard caps it at 100.
    No published limit: start at the last width that ran clean on this box for this provider, or
    100 on a box never seen; after 50 clean answers in a row, double (never past the Standard cap).
    On a 429 (or 402 caused by calls in flight): halve the width, then add 10 percent every 20
    clean answers. The highest clean width is saved for the next run.
    """

    def __init__(self, published_limit: Optional[int], settings: WriterSettings, mode: str,
                 saved_width: int = 0, save: Optional[Callable[[int], None]] = None) -> None:
        self.settings = settings
        self.published = published_limit
        self.mode = mode
        self.cap = settings.standard_cap if mode == "standard" else None
        self._save_cb = save
        base = published_limit if published_limit is not None else (saved_width or settings.start_width)
        self.highest_clean = int(saved_width or 0)
        self.width = self._clamp(base)
        self.braking = False
        self.restore_to: Optional[int] = None
        self.clean_streak = 0
        self.brake_clean = 0

    def _clamp(self, value: int) -> int:
        value = max(1, int(value))
        if self.published is not None:
            value = min(value, int(self.published))
        if self.cap is not None:
            value = min(value, int(self.cap))
        return max(1, value)

    def room(self, in_flight: int) -> int:
        """How many more this run may start right now."""
        return max(0, self.width - max(0, int(in_flight)))

    def clean(self) -> None:
        """One clean answer came back."""
        if self.width > self.highest_clean:
            self.highest_clean = self.width
            if self._save_cb is not None:
                self._save_cb(self.highest_clean)
        if self.braking:
            self.brake_clean += 1
            if self.brake_clean >= self.settings.grow_every_clean_answers:
                self.brake_clean = 0
                grown = max(self.width + 1, int(self.width * self.settings.grow_back))
                target = self.restore_to if self.restore_to is not None else grown
                self.width = self._clamp(min(grown, target))
                if self.width >= target:
                    self.braking = False
                    self.restore_to = None
                    self.clean_streak = 0
            return
        if self.published is not None:
            return  # a published number has no slow start and no ramp
        self.clean_streak += 1
        if self.clean_streak >= self.settings.ramp_clean_answers:
            self.clean_streak = 0
            self.width = self._clamp(self.width * 2)

    def not_clean(self) -> None:
        """A failed answer that was not a slow-down breaks the clean streak."""
        self.clean_streak = 0

    def brake(self) -> float:
        """A 429 or a 402 caused by calls in flight: halve the width now; return the wait."""
        before = self.width
        self.width = self._clamp(max(1, int(before * self.settings.brake_cut)))
        if before > 1 and self.width >= before:
            self.width = self._clamp(before - 1)
        self.restore_to = max(before, self.restore_to or before)
        self.braking = True
        self.clean_streak = 0
        self.brake_clean = 0
        return self.settings.brake_wait_seconds


# --------------------------------------------------------------------------------------------------
# streaming
# --------------------------------------------------------------------------------------------------

_END = object()


class ProviderStatus(Exception):
    """A provider answered with an HTTP status that is not 200."""
    def __init__(self, code: int, retry_after: Optional[float] = None, detail: str = "") -> None:
        super().__init__(f"HTTP {code}")
        self.code = int(code)
        self.retry_after = retry_after
        self.detail = detail


class ProviderUnreachable(Exception):
    """The provider could not be reached at all: a wait, not a failed unit (02 R3)."""


class StreamStalled(Exception):
    """No streamed piece within the stall watch: cancel and climb the ladder (02 R14)."""
    def __init__(self, waited: float, first_limit: float, between_limit: float, saw_piece: bool) -> None:
        super().__init__("stall")
        self.waited = waited
        self.first_limit = first_limit
        self.between_limit = between_limit
        self.saw_piece = saw_piece


class Stream:
    """What a transport returns. read(timeout) -> next chunk dict, None on timeout, or _END."""
    def read(self, timeout: float) -> Any:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - interface
        pass


class HttpStream(Stream):
    """One real streaming response. The socket timeout is the remaining stall budget."""

    def __init__(self, response: Any) -> None:
        self._resp = response

    def _set_timeout(self, timeout: float) -> None:
        try:
            self._resp.fp.raw._sock.settimeout(max(0.001, float(timeout)))
        except Exception:  # noqa: BLE001 -- a different stream object still gets its initial timeout
            pass

    def read(self, timeout: float) -> Any:
        self._set_timeout(timeout)
        try:
            while True:
                raw = self._resp.readline()
                if not raw:
                    return _END
                line = raw.strip()
                if not line:
                    continue
                if line.startswith(b"data:"):
                    payload = line[5:].strip()
                elif line.startswith(b"event:") or line.startswith(b":"):
                    continue
                else:
                    payload = line
                if payload in (b"[DONE]", b"done"):
                    return _END
                try:
                    return json.loads(payload)
                except ValueError:
                    continue
        except (socket.timeout, TimeoutError):
            return None
        except OSError as exc:
            if "timed out" in str(exc).lower():
                return None
            raise ProviderUnreachable(str(exc)[:200]) from exc

    def close(self) -> None:
        try:
            self._resp.close()
        except Exception:  # noqa: BLE001
            pass


def _retry_after(headers: Any) -> Optional[float]:
    if headers is None:
        return None
    try:
        raw = headers.get("Retry-After") if hasattr(headers, "get") else None
    except Exception:  # noqa: BLE001
        return None
    if raw is None:
        return None
    text = str(raw).strip()
    try:
        value = float(text)
        return value if value >= 0 else None
    except ValueError:
        return None  # the HTTP-date form is not parsed: the default wait stands


class HttpTransport:
    """POST one JSON request and stream the answer back. No key is ever logged."""

    def __init__(self, timeout: Optional[float] = None) -> None:
        self.connect_timeout = timeout

    def open(self, request: Mapping[str, Any], timeout: Optional[float] = None) -> Stream:
        url = str(request["url"])
        body = json.dumps(request.get("body") or {}).encode("utf-8")
        headers = dict(request.get("headers") or {})
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        wait = self.connect_timeout if self.connect_timeout is not None else timeout
        try:
            response = _open_keyed(req, timeout=wait)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read()[:300].decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                pass
            raise ProviderStatus(exc.code, _retry_after(getattr(exc, "headers", None)), detail) from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise ProviderUnreachable(str(exc)[:200]) from exc
        return HttpStream(response)


def _flatten_details(value: Any) -> str:
    if isinstance(value, str):
        return value
    out: List[str] = []
    if isinstance(value, Mapping):
        for key in ("text", "summary", "content", "reasoning"):
            item = value.get(key)
            if isinstance(item, str) and item:
                out.append(item)
            elif isinstance(item, (Mapping, list)):
                out.append(_flatten_details(item))
        return "".join(out)
    if isinstance(value, (list, tuple)):
        for item in value:
            out.append(_flatten_details(item))
    return "".join(out)


def _parse_chunk(obj: Any) -> Tuple[str, str, Optional[str], Dict[str, Any]]:
    """(thinking piece, answer piece, finish reason, usage) from one streamed chunk."""
    thoughts: List[str] = []
    texts: List[str] = []
    finish: Optional[str] = None
    usage: Dict[str, Any] = {}
    if not isinstance(obj, Mapping):
        return "", "", None, usage
    if isinstance(obj.get("usage"), Mapping):
        usage.update(obj["usage"])
    msg = obj.get("message")
    if isinstance(msg, Mapping):
        if isinstance(msg.get("thinking"), str) and msg["thinking"]:
            thoughts.append(msg["thinking"])
        if isinstance(msg.get("content"), str) and msg["content"]:
            texts.append(msg["content"])
    if obj.get("done") is True or obj.get("done_reason"):
        finish = str(obj.get("done_reason") or "stop")
    choices = obj.get("choices")
    if isinstance(choices, list):
        for choice in choices:
            if not isinstance(choice, Mapping):
                continue
            piece = choice.get("delta")
            if not isinstance(piece, Mapping):
                piece = choice.get("message")
            if isinstance(piece, Mapping):
                for key in ("reasoning_content", "reasoning"):
                    val = piece.get(key)
                    if isinstance(val, str) and val:
                        thoughts.append(val)
                if piece.get("reasoning_details"):
                    details = _flatten_details(piece["reasoning_details"])
                    if details:
                        thoughts.append(details)
                content = piece.get("content")
                if isinstance(content, str) and content:
                    texts.append(content)
                elif isinstance(content, list):
                    for part in content:
                        if isinstance(part, Mapping) and isinstance(part.get("text"), str):
                            texts.append(part["text"])
            reason = choice.get("finish_reason")
            if isinstance(reason, str) and reason:
                finish = reason
    if isinstance(obj.get("thinking"), str) and obj["thinking"] and not thoughts:
        thoughts.append(obj["thinking"])
    if isinstance(obj.get("response"), str) and obj["response"] and not texts:
        texts.append(obj["response"])
    return "".join(thoughts), "".join(texts), finish, usage


@dataclass
class StreamResult:
    text: str
    thinking_seen: bool
    finish_reason: Optional[str]
    thinking_chars: int = 0
    usage: Dict[str, Any] = field(default_factory=dict)
    tag: str = ""


def _usage_number(usage: Mapping[str, Any], *keys: str) -> float:
    for key in keys:
        value = usage.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return float(value)
    return 0.0


def usage_dollars(usage: Any, providers: Mapping[str, Any]) -> float:
    """What one writer call cost: the provider's own cost when it gives one, else the tokens
    priced at the OpenRouter ceiling in providers.yaml (the same ceiling the cost guess uses)."""
    if not isinstance(usage, Mapping):
        return 0.0
    cost = usage.get("cost")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > 0:
        return round(float(cost), 6)
    block = providers.get(OPENROUTER) if isinstance(providers, Mapping) else None
    if not isinstance(block, Mapping):
        return 0.0
    try:
        prompt = float(block.get("max_price_prompt") or 0.0)
        completion = float(block.get("max_price_completion") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    tokens_in = _usage_number(usage, "prompt_tokens", "input_tokens", "prompt_eval_count")
    tokens_out = _usage_number(usage, "completion_tokens", "output_tokens", "eval_count")
    return round((tokens_in * prompt + tokens_out * completion) / 1_000_000, 6)


def pump_stream(stream: Stream, *, first_limit: float, between_limit: float,
                clock: Callable[[], float], sleep: Callable[[float], None]) -> StreamResult:
    """Read a stream to its end under the stall watch (02 R14).

    Thinking pieces and answer words both count as signs of life. Nothing at all in the first
    `first_limit` seconds, or nothing new for `between_limit` seconds in the middle, raises
    StreamStalled after closing the stream. A still-streaming call is never cancelled.
    """
    opened = last = clock()
    saw_piece = False
    thoughts: List[str] = []
    texts: List[str] = []
    finish: Optional[str] = None
    usage: Dict[str, Any] = {}
    try:
        while True:
            limit = between_limit if saw_piece else first_limit
            remaining = (last + limit) - clock()
            if remaining <= 0:
                raise StreamStalled(clock() - opened, first_limit, between_limit, saw_piece)
            chunk = stream.read(remaining)
            if chunk is None:
                if clock() + 1e-9 >= last + limit:
                    raise StreamStalled(clock() - opened, first_limit, between_limit, saw_piece)
                continue
            if chunk is _END:
                break
            thought, text, reason, use = _parse_chunk(chunk)
            if thought:
                thoughts.append(thought)
            if text:
                texts.append(text)
            if thought or text:
                saw_piece = True
                last = clock()
            if reason:
                finish = reason
            if use:
                usage.update(use)
    except BaseException:
        stream.close()
        raise
    stream.close()
    thinking = "".join(thoughts)
    return StreamResult("".join(texts), bool(thinking), finish, len(thinking), usage)


# --------------------------------------------------------------------------------------------------
# U2 results: when max is safe for bulk writing (02 R10, AT10)
# --------------------------------------------------------------------------------------------------

def _norm_provider(value: Any) -> str:
    low = str(value or "").strip().lower()
    if "deepseek" in low:
        return DEEPSEEK
    if "openrouter" in low:
        return OPENROUTER
    if "ollama" in low:
        return OLLAMA
    if "router" in low or "nine" in low or "local" in low:
        return ROUTER
    return low


def u2_max_safe(u2_results_path: Optional[Path], provider: str, settings: WriterSettings) -> bool:
    """True only when the U2 results file shows max returned the whole answer and used under a
    quarter of the output room for this provider (02 R10). Missing or unreadable is False."""
    try:
        path = Path(u2_results_path) if u2_results_path is not None else (HERE / settings.u2_results)
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False
    want = _norm_provider(provider)
    if isinstance(data, Mapping):
        for key in ("max_safe", "max_safe_for_bulk"):
            flag = data.get(key)
            if isinstance(flag, bool):
                return flag
        per = data.get("providers") if isinstance(data.get("providers"), Mapping) else {}
        entry = per.get(provider) or per.get(want)
        if isinstance(entry, Mapping):
            for key in ("max_safe", "max_safe_for_bulk"):
                if isinstance(entry.get(key), bool):
                    return entry[key]
        rows = data.get("rows") or data.get("results") or data.get("measurements") or []
    elif isinstance(data, list):
        rows = data
    else:
        return False
    saw_max = False
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, Mapping):
            continue
        if _norm_provider(row.get("provider")) != want:
            continue
        if str(row.get("level") or "").strip().lower() != "max":
            continue
        saw_max = True
        whole = None
        for key in ("whole_answer", "whole_answer_came_back", "returned_whole_answer", "complete"):
            if key in row:
                whole = row[key]
                break
        if whole is not True:
            return False
        tokens = None
        for key in ("thinking_tokens", "reasoning_tokens"):
            value = row.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                tokens = float(value)
                break
        room = None
        for key in ("output_room", "output_room_tokens", "max_tokens"):
            value = row.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                room = float(value)
                break
        room = room if room is not None else float(settings.output_room_tokens)
        if tokens is None or tokens * 4 >= room:
            return False
    return saw_max


# --------------------------------------------------------------------------------------------------
# the writer client
# --------------------------------------------------------------------------------------------------

class _LiveModelsUnavailable(Exception):
    def __init__(self, provider: str, detail: str = "") -> None:
        super().__init__(detail or provider)
        self.provider = provider
        self.detail = detail


class _SyntheticUnit:
    """A bare WriterClient.write() call: the bulk writer's first try, no ledger unit."""
    lane = None
    name = None
    kind = "bulk"
    needs: Tuple[str, ...] = ()


class WriterClient:
    """One interface for every writer; picks the box's bulk, next, strong and checker models."""

    def __init__(self, *, box: Optional[Box] = None, transport: Any = None,
                 live_models: Optional[Mapping[str, Any]] = None,
                 live_fetcher: Optional[Callable[[str], Any]] = None,
                 providers_path: Optional[Path] = None, providers: Optional[Mapping[str, Any]] = None,
                 mode: str = "ultra", clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, counter_dir: Optional[Path] = None,
                 sink: Optional[Callable[..., Any]] = None,
                 u2_results_path: Optional[Path] = None,
                 provider_limits: Optional[Mapping[str, Optional[int]]] = None,
                 money: Optional[Any] = None) -> None:
        self.box = box if box is not None else detect_box()
        self.mode = writer_mode(mode)
        self.transport = transport if transport is not None else HttpTransport()
        self.providers_path = Path(providers_path) if providers_path is not None else DEFAULT_PROVIDERS
        self.providers = dict(providers) if isinstance(providers, Mapping) else load_providers(self.providers_path)
        self.settings = WriterSettings.from_providers(self.providers)
        self._live_models = live_models
        self._live_fetcher = live_fetcher
        self._models_cache: Dict[str, List[Dict[str, Any]]] = {}
        self.clock, self.sleep = clock, sleep
        self.counter_dir = counter_dir
        self.sink = sink
        self.money = money  # the run's MoneyGuard; the runner sets it, and each paid call records its dollars there
        self._u2_path = u2_results_path
        self._provider_limits = dict(provider_limits) if provider_limits else {}
        self._lock = threading.Lock()
        self._active_cond = threading.Condition(self._lock)
        self.events: List[Dict[str, Any]] = []
        self.warnings: List[str] = []
        self._picks: Optional[Dict[str, Pick]] = None
        self._picker_error: Optional[str] = None
        self._managers: Dict[str, ProviderWidth] = {}
        self._levels: Dict[Tuple[str, str, str], str] = {}
        self._sent_tags = set()  # tags this process already wrote intent for (R5 crash gap)
        self._active = 0

    @classmethod
    def from_box(cls, box: Optional[Box] = None, **kwargs: Any) -> "WriterClient":
        return cls(box=box, **kwargs)

    @classmethod
    def detect(cls, **kwargs: Any) -> "WriterClient":
        return cls(box=detect_box(), **kwargs)

    # --- what the runner and the front doors call -----------------------------------------

    def writer_for(self, unit: Any, rung: int = 1) -> "BoundWriter":
        """Runner._writer_for calls this. Never raises here; a write() call reports the trouble."""
        return BoundWriter(self, unit, int(rung or 1))

    def write(self, shared: str, own: str, pictures: Sequence[Path] = ()) -> Answer:
        """The one-interface call for a bare client: bulk writer, first rung."""
        return BoundWriter(self, _SyntheticUnit(), 1).write(shared, own, pictures=pictures)

    def room(self, in_flight: int) -> int:
        """Width now for the bulk writer (R9), small enough for Runner(provider_limit=client)."""
        try:
            pick = self.picks().get("bulk")
        except _LiveModelsUnavailable:
            return max(0, int(self.settings.start_width) - max(0, int(in_flight)))
        if pick is None:
            return max(0, int(self.settings.start_width) - max(0, int(in_flight)))
        manager = self._manager_for(pick)
        room = manager.room(in_flight)
        published = self._published_limit(pick)
        if published is not None:
            shared_room = published - self._shared_for(pick).count()
            room = min(room, max(0, shared_room))
        return room

    def picks(self) -> Dict[str, Pick]:
        """The bulk, next, strong and checker picks for this box, from the live model list."""
        if self._picks is not None:
            return dict(self._picks)
        if self._picker_error:
            raise _LiveModelsUnavailable("box", self._picker_error)
        try:
            self._picks = self._resolve_picks()
        except _LiveModelsUnavailable as exc:
            self._picker_error = exc.detail or str(exc)
            raise
        return dict(self._picks)

    def checker_exception(self) -> Optional[Dict[str, Any]]:
        """The named exception receipt line when the only writer key is DeepSeek (02 R24)."""
        if box_row(self.box, self.mode) != "deepseek-only":
            return None
        try:
            picks = self.picks()
        except _LiveModelsUnavailable:
            return None
        checker, bulk = picks.get("checker"), picks.get("bulk")
        if checker is None:
            return None
        return {
            "same_family": family_of(checker.model) == family_of(bulk.model) if bulk else True,
            "writer_model": bulk.model if bulk else "",
            "checker_model": checker.model,
            "receipt_line": DEEPSEEK_ONLY_EXCEPTION_LINE,
        }

    def slow_provider_decision(self, *, run: str = "", opened_at: Optional[str] = None) -> Dict[str, Any]:
        """The 04 Part 4 `slow_provider` question, for a front door that opens it at run start."""
        if opened_at is None:
            from .ledger import now as ledger_now
            opened_at = ledger_now().isoformat(timespec="seconds")
        return {
            "id": "slow_provider", "unit": None, "run": run, "state": "open", "opened_at": opened_at,
            "question": SLOW_PROVIDER_QUESTION,
            "choices": [
                {"key": "A", "label": "Keep going", "recommended": True},
                {"key": "B", "label": "Add a DeepSeek key (best)"},
                {"key": "C", "label": "Add an OpenRouter key"},
            ],
            "recommended": "A", "auto_pick_after_seconds": 900, "person_only": False,
            "allow_typed_answer": True, "blocks": [], "answer": None,
            "answered_at": None, "answered_by": None, "answered_from": None,
        }

    # --- model picking (02 R49 table) -----------------------------------------------------

    def _models(self, provider: str) -> List[Dict[str, Any]]:
        if provider in self._models_cache:
            return self._models_cache[provider]
        raw: Any = None
        if callable(self._live_fetcher):
            try:
                raw = self._live_fetcher(provider)
            except Exception as exc:  # noqa: BLE001
                raise _LiveModelsUnavailable(provider, f"{provider}: {exc}") from exc
        elif isinstance(self._live_models, Mapping):
            raw = self._live_models.get(provider)
        elif callable(self._live_models):
            try:
                raw = self._live_models(provider)
            except Exception as exc:  # noqa: BLE001
                raise _LiveModelsUnavailable(provider, f"{provider}: {exc}") from exc
        if raw is None:
            raw = self._fetch_live(provider)
        entries = _entries(raw)
        self._models_cache[provider] = entries
        return entries

    def _fetch_live(self, provider: str) -> Any:
        """Read the live model list once (R61). Tests always inject live_models; fakes only."""
        url, headers = self._models_url(provider)
        if not url:
            raise _LiveModelsUnavailable(provider, f"no address for {provider}")
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with _open_keyed(req, timeout=self.settings.unreachable_wait_seconds) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise _LiveModelsUnavailable(provider, f"could not read the live list: {exc}") from exc

    def _models_url(self, provider: str) -> Tuple[str, Dict[str, str]]:
        box = self.box
        if provider == DEEPSEEK and box.deepseek_key:
            return f"{box.deepseek_base.rstrip('/')}/models", {"Authorization": f"Bearer {box.deepseek_key}"}
        if provider == OPENROUTER and box.openrouter_key:
            return f"{box.openrouter_base.rstrip('/')}/models", {
                "Authorization": f"Bearer {box.openrouter_key}"}
        if provider == ROUTER and (box.router_base or box.kind == "claude-nine"):
            return f"{box.router_base.rstrip('/')}/models", {}
        if provider == OLLAMA and (box.ollama_key or box.ollama_model or self.mode == "saver"):
            return f"{box.ollama_base.rstrip('/')}/api/tags", {}
        return "", {}

    def _resolve_picks(self) -> Dict[str, Pick]:
        row = box_row(self.box, self.mode)
        if row == "none":
            return {}
        box = self.box
        if row == "claude-nine":
            router_ids = _ids(self._models(ROUTER))
            if not router_ids:
                raise _LiveModelsUnavailable(ROUTER, "the local router listed no models")
            bulk_id = _router_ds_flash(router_ids)
            if not bulk_id:
                raise _LiveModelsUnavailable(ROUTER, "the local router listed no DeepSeek flash id")
            next_id = _router_or_flash(router_ids) or _router_ds_flash(router_ids)
            strong_id = _router_strong(router_ids) or bulk_id
            avoid = {family_of(bulk_id), family_of(strong_id), family_of(next_id or "")}
            checker_id = _router_different(router_ids, avoid) or _router_different(router_ids, {family_of(bulk_id)})
            if not checker_id:
                checker_id = _router_different(router_ids, ()) or bulk_id
            return {
                "bulk": self._make_pick("bulk", ROUTER, bulk_id),
                "next": self._make_pick("next", ROUTER, next_id),
                "strong": self._make_pick("strong", ROUTER, strong_id),
                "checker": self._make_pick("checker", ROUTER, checker_id),
            }
        if row == "deepseek-only":
            ids = _ids(self._models(DEEPSEEK))
            if not ids:
                raise _LiveModelsUnavailable(DEEPSEEK, "the DeepSeek list had no models")
            flash = _deepseek_flash(ids)
            pro = _deepseek_pro(ids, flash)
            return {
                "bulk": self._make_pick("bulk", DEEPSEEK, flash),
                "next": self._make_pick("next", DEEPSEEK, pro),
                "strong": self._make_pick("strong", DEEPSEEK, pro),
                "checker": self._make_pick("checker", DEEPSEEK, pro),
            }
        if row == "ollama-only":
            return self._ollama_picks()
        if row == "both":
            deep = _ids(self._models(DEEPSEEK))
            if not deep:
                raise _LiveModelsUnavailable(DEEPSEEK, "the DeepSeek list had no models")
            or_ids = _paid(_ids(self._models(OPENROUTER)))
            if not or_ids:
                raise _LiveModelsUnavailable(OPENROUTER, "the OpenRouter list had no paid models")
            flash = _deepseek_flash(deep)
            pro = _deepseek_pro(deep, flash)
            bulk = self._make_pick("bulk", DEEPSEEK, flash)
            next_pick = self._make_pick("next", OPENROUTER, _or_flash(or_ids))
            strong = self._make_pick("strong", DEEPSEEK, pro)
            avoid = {family_of(bulk.model), family_of(strong.model), family_of(next_pick.model)}
            checker_id = _or_different(or_ids, avoid) or _or_different(or_ids, {family_of(bulk.model)})
            if not checker_id:
                raise _LiveModelsUnavailable(OPENROUTER, "no OpenRouter model from another family")
            checker = self._make_pick("checker", OPENROUTER, checker_id)
            return {"bulk": bulk, "next": next_pick, "strong": strong, "checker": checker}
        # OpenRouter only.
        or_ids = _paid(_ids(self._models(OPENROUTER)))
        if not or_ids:
            raise _LiveModelsUnavailable(OPENROUTER, "the OpenRouter list had no paid models")
        flash_id = _or_flash(or_ids)
        if not flash_id:
            raise _LiveModelsUnavailable(OPENROUTER, "no OpenRouter flash model on the live list")
        bulk = self._make_pick("bulk", OPENROUTER, flash_id)
        next_id = _or_different(or_ids, {family_of(flash_id)}) or _or_strong(or_ids) or flash_id
        next_pick = self._make_pick("next", OPENROUTER, next_id)
        strong_id = _or_strong(or_ids) or flash_id
        strong = self._make_pick("strong", OPENROUTER, strong_id)
        avoid = {family_of(bulk.model), family_of(strong.model), family_of(next_pick.model)}
        checker_id = (_or_different(or_ids, avoid)
                      or _or_different(or_ids, {family_of(bulk.model), family_of(strong.model)})
                      or _or_different(or_ids, {family_of(bulk.model)}))
        if not checker_id:
            raise _LiveModelsUnavailable(OPENROUTER, "no OpenRouter model from another family")
        checker = self._make_pick("checker", OPENROUTER, checker_id)
        return {"bulk": bulk, "next": next_pick, "strong": strong, "checker": checker}

    def _ollama_picks(self) -> Dict[str, Pick]:
        box = self.box
        entries = self._models(OLLAMA) if (box.ollama_key or box.ollama_model or self.mode == "saver") else []
        ids = _ids(entries)
        bulk_id = box.ollama_model.strip() or (ids[0] if ids else "")
        if not bulk_id:
            raise _LiveModelsUnavailable(OLLAMA, "no Ollama Cloud model is set on this box")
        if bulk_id not in ids and ids:
            ids = [bulk_id] + ids
        bulk_family = family_of(bulk_id)
        strong_id = _ollama_largest(entries, bulk_id) or bulk_id
        next_id = _ollama_family_pick(ids, {bulk_family}) or next((i for i in ids if i != bulk_id), bulk_id)
        avoid = {bulk_family, family_of(strong_id), family_of(next_id)}
        checker_id = _ollama_family_pick(ids, avoid) or _ollama_family_pick(ids, {bulk_family}) or bulk_id
        return {
            "bulk": self._make_pick("bulk", OLLAMA, bulk_id),
            "next": self._make_pick("next", OLLAMA, next_id),
            "strong": self._make_pick("strong", OLLAMA, strong_id),
            "checker": self._make_pick("checker", OLLAMA, checker_id),
        }

    def _make_pick(self, role: str, provider: str, model: str) -> Pick:
        if not model:
            raise _LiveModelsUnavailable(provider, f"no {role} model was picked")
        if provider == DEEPSEEK:
            if role == "strong" or (role in ("next", "checker") and "pro" in model.lower()
                                    and "flash" not in model.lower()):
                limit_key = "deepseek.pro"
            else:
                limit_key = "deepseek.flash"
            thinking_kind = "deepseek"
        elif provider == OPENROUTER:
            limit_key, thinking_kind = "openrouter", "openrouter"
        elif provider == OLLAMA:
            limit_key, thinking_kind = "ollama", "ollama"
        else:
            limit_key = "router"
            thinking_kind = _router_thinking_kind(model)
        return Pick(role=role, provider=provider, model=model, thinking_kind=thinking_kind,
                    limit_key=limit_key, family=family_of(model), base_url=self._base_for(provider))

    def _base_for(self, provider: str) -> str:
        if provider == DEEPSEEK:
            return self.box.deepseek_base.rstrip("/")
        if provider == OPENROUTER:
            return self.box.openrouter_base.rstrip("/")
        if provider == OLLAMA:
            return self.box.ollama_base.rstrip("/")
        return self.box.router_base.rstrip("/")

    def pick(self, unit: Any, rung: int) -> Optional[Pick]:
        """The writer for one unit at one rung: bulk / next (3) / strong (4) / checker."""
        if box_row(self.box, self.mode) == "none":
            return None
        picks = self.picks()
        kind = getattr(unit, "kind", "bulk")
        if kind == "strong":
            return picks.get("strong")
        if kind == "check":
            return picks.get("checker")
        if rung >= 4:
            return picks.get("strong")
        if rung == 3:
            return picks.get("next")
        if kind == "bulk":
            return picks.get("bulk")
        return None

    # --- width manager and shared counter --------------------------------------------------

    def _account_for(self, pick: Pick) -> str:
        if pick.provider == DEEPSEEK:
            return self.box.deepseek_key
        if pick.provider == OPENROUTER:
            return self.box.openrouter_key
        if pick.provider == OLLAMA:
            return self.box.ollama_key
        return pick.base_url or self.box.router_base

    def _published_limit(self, pick: Pick) -> Optional[int]:
        if pick.limit_key in self._provider_limits:
            value = self._provider_limits[pick.limit_key]
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                return int(value)
            return None
        block = self.providers.get(pick.provider)
        block = block if isinstance(block, Mapping) else {}
        if pick.limit_key == "deepseek.flash":
            value = block.get("max_inflight")
        elif pick.limit_key == "deepseek.pro":
            pro = block.get("pro") if isinstance(block.get("pro"), Mapping) else {}
            value = pro.get("max_inflight", block.get("max_inflight"))
        elif pick.limit_key == "ollama":
            value = self.box.ollama_plan_limit if self.box.ollama_plan_limit else block.get("max_inflight")
        else:
            value = None  # OpenRouter and the local router publish no number: the ramp finds it
        if isinstance(value, (int, float)) and not isinstance(value, bool) and int(value) > 0:
            return int(value)
        return None

    def _manager_for(self, pick: Pick) -> ProviderWidth:
        limit = self._published_limit(pick)
        account = self._account_for(pick)
        bucket = pick.limit_key.replace(".", "-")
        shared = SharedInflight(self.counter_dir, bucket, account)
        key = f"{bucket}|{_key_tag(account)}|{limit}|{self.mode}"
        with self._lock:
            manager = self._managers.get(key)
            if manager is None:
                manager = ProviderWidth(limit, self.settings, self.mode,
                                        saved_width=shared.saved_width(), save=shared.save_width)
                self._managers[key] = manager
            return manager

    def _shared_for(self, pick: Pick) -> SharedInflight:
        return SharedInflight(self.counter_dir, pick.limit_key.replace(".", "-"), self._account_for(pick))

    def _wait_for_run_room(self, manager: ProviderWidth) -> None:
        """Wait for this run's own width when the caller did not wire Runner(provider_limit=client)."""
        while True:
            with self._active_cond:
                if manager.room(self._active) > 0:
                    self._active += 1
                    return
            self.sleep(0.01)

    def _leave_run_room(self) -> None:
        with self._active_cond:
            self._active = max(0, self._active - 1)
            self._active_cond.notify_all()

    # --- events ---------------------------------------------------------------------------

    def _emit(self, event: str, unit: Any, rung: int, **fields: Any) -> None:
        lane = getattr(unit, "lane", None)
        name = getattr(unit, "name", None)
        record = {"event": event, "lane": lane, "unit": name, "rung": rung, **fields}
        with self._lock:
            self.events.append(record)
        if self.sink is not None:
            written = self.sink(event, lane, name, rung=rung, **fields)
            if hasattr(written, "result"):
                written.result()

    def _count_crash_gap(self, unit: Any, rung: int) -> None:
        """R5/R6 crash gap, counted once per crash.

        A writer call in flight at a hard kill leaves `submitting` with an open
        tag and no answer. The writer sends no task id and offers no lookup by
        tag, so the restarted run sends that one call again: the R5 exception
        (at most one extra per crash), counted here as `possible_double_pay`
        before the repeat. Tags this process already sent are normal retries
        (the thinking guard) and are not counted again. With no ledger sink
        there is nothing to count into and behaviour is unchanged.
        """
        ledger = getattr(self.sink, "__self__", None)
        units = getattr(ledger, "units", None)
        name = getattr(unit, "name", None)
        if not isinstance(units, dict) or not name:
            return
        rec = units.get(name)
        tag = rec.get("tag") if isinstance(rec, dict) else None
        if not tag:
            return
        with self._lock:
            if tag in self._sent_tags:
                return
            self._sent_tags.add(tag)
        try:
            self._emit("possible_double_pay", unit, rung, tag=tag)
        except Exception:  # noqa: BLE001 -- counting must never block the counted call itself
            pass

    # --- request building and the one call ------------------------------------------------

    def start_level(self, unit: Any, pick: Pick) -> str:
        kind = getattr(unit, "kind", "bulk")
        if kind == "check":
            return "low"
        if kind == "strong":
            return "high"
        if pick.thinking_kind in ("deepseek", "openrouter"):
            if u2_max_safe(self._u2_path, pick.provider, self.settings):
                return "max"
        return "high"

    def _level_for(self, unit: Any, pick: Pick) -> str:
        key = (getattr(unit, "name", "?"), pick.provider, pick.model)
        with self._lock:
            current = self._levels.get(key)
            if current is None:
                current = self.start_level(unit, pick)
                self._levels[key] = current
            return current

    def _lower_level(self, unit: Any, pick: Pick, level: str) -> Optional[str]:
        levels = LEVELS[pick.thinking_kind]
        if level not in levels:
            return None
        index = levels.index(level)
        if index <= 0:
            return None
        lower = levels[index - 1]
        key = (getattr(unit, "name", "?"), pick.provider, pick.model)
        with self._lock:
            self._levels[key] = lower
        return lower

    def _openrouter_provider_block(self) -> Dict[str, Any]:
        block = self.providers.get(OPENROUTER)
        if not isinstance(block, Mapping):
            raise WriterConfigError("providers.yaml has no openrouter block")
        sort = block.get("provider_sort")
        prompt = block.get("max_price_prompt")
        completion = block.get("max_price_completion")
        if not sort or prompt is None or completion is None:
            raise WriterConfigError("providers.yaml openrouter needs provider_sort and both price ceilings")
        return {"sort": str(sort), "max_price": {"prompt": prompt, "completion": completion}}

    def build_request(self, pick: Pick, shared: str, own: str, pictures: Sequence[Path],
                      level: str) -> Dict[str, Any]:
        """One request: exact thinking-on fields per provider (02 R10), room, stream, model."""
        messages = self._messages(shared, own, pictures, pick)
        room = int(self.settings.output_room_tokens)
        body: Dict[str, Any] = {
            "model": pick.model,
            "messages": messages,
            "stream": True,
            "max_tokens": room,
        }
        if pick.thinking_kind != "ollama":
            body["stream_options"] = {"include_usage": True}  # the last chunk then carries the token count
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        key = ""
        if pick.thinking_kind == "deepseek":
            body["thinking"] = {"type": "enabled"}
            body["reasoning_effort"] = level
        elif pick.thinking_kind == "openrouter":
            body["reasoning"] = {"effort": level}
            body["provider"] = self._openrouter_provider_block()
        elif pick.thinking_kind == "ollama":
            body["think"] = level
            body["options"] = {"num_predict": room}
        if pick.provider == DEEPSEEK:
            url = f"{pick.base_url}/chat/completions"
            key = self.box.deepseek_key
        elif pick.provider == OPENROUTER:
            url = f"{pick.base_url}/chat/completions"
            key = self.box.openrouter_key
        elif pick.provider == OLLAMA:
            url = f"{pick.base_url}/api/chat"
            key = self.box.ollama_key
        else:
            url = f"{pick.base_url}/chat/completions"
            key = self.box.router_token  # claude-nine: no key is read at all; empty unless U2 says otherwise
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return {"url": url, "headers": headers, "body": body}

    def _messages(self, shared: str, own: str, pictures: Sequence[Path], pick: Pick) -> List[Dict[str, Any]]:
        messages: List[Dict[str, Any]] = []
        if shared:
            messages.append({"role": "system", "content": shared})
        images = []
        for picture in pictures or ():
            path = Path(picture)
            data = base64.b64encode(path.read_bytes()).decode("ascii")
            mime = mimetypes.guess_type(str(path))[0] or "image/png"
            images.append((mime, data))
        if not images:
            messages.append({"role": "user", "content": own})
        elif pick.thinking_kind == "ollama":
            messages.append({"role": "user", "content": own, "images": [data for _, data in images]})
        else:
            parts: List[Dict[str, Any]] = [{"type": "text", "text": own}]
            for mime, data in images:
                parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}})
            messages.append({"role": "user", "content": parts})
        return messages

    def _limits_for_stall(self, unit: Any, pick: Pick) -> Tuple[float, float]:
        """(first limit, between limit) for the stall watch (02 R14)."""
        first = float(self.settings.stall_first_seconds)
        between = float(self.settings.stall_between_seconds)
        # A provider recorded as not streaming its thinking waits the unit's silence limit for the
        # first answer word instead of the 30 second watch (02 R14).
        if not self._provider_streams_thinking(pick):
            first = self._silence_limit(getattr(unit, "kind", "bulk"))
        return first, between

    def _silence_limit(self, kind: str) -> float:
        """The unit's silence limit (02 R16): U7's ladder when present, else the same values from
        providers.yaml (the U8 tests run before U7 is folded in)."""
        try:
            from .ladder import silence_limit
            return float(silence_limit(kind))
        except Exception:  # noqa: BLE001
            table = self.settings.silence_seconds
            if kind in table:
                return float(table[kind])
            if "bulk" in table:
                return float(table["bulk"])
            raise WriterConfigError("providers.yaml writer.silence_seconds is missing") from None

    def _provider_streams_thinking(self, pick: Pick) -> bool:
        """U2 records whether each provider streams its thinking. Unknown means yes (R10 table)."""
        path = self._u2_path if self._u2_path is not None else (HERE / self.settings.u2_results)
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return True
        rows = data
        if isinstance(data, Mapping):
            rows = data.get("rows") or data.get("results") or data.get("measurements") or []
        want = _norm_provider(pick.provider)
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, Mapping) or _norm_provider(row.get("provider")) != want:
                continue
            for key in ("thinking_streamed", "streams_thinking", "thinking_streams"):
                if key in row and isinstance(row[key], bool):
                    return row[key]
        if isinstance(data, Mapping):
            per = data.get("providers") if isinstance(data.get("providers"), Mapping) else {}
            entry = per.get(pick.provider) or per.get(want)
            if isinstance(entry, Mapping):
                for key in ("thinking_streamed", "streams_thinking", "thinking_streams"):
                    if key in entry and isinstance(entry[key], bool):
                        return entry[key]
        return True

    def _call_once(self, unit: Any, rung: int, pick: Pick, shared: str, own: str,
                   pictures: Sequence[Path], level: str) -> StreamResult:
        """One paid call: write intent first, stream under the stall watch, record the outcome."""
        manager = self._manager_for(pick)
        self._wait_for_run_room(manager)
        shared_counter = self._shared_for(pick)
        published = self._published_limit(pick)
        tag = uuid.uuid4().hex
        try:
            with shared_counter.slot(published, sleep=self.sleep, clock=time.time):
                self._count_crash_gap(unit, rung)
                self._emit("submitting", unit, rung, tag=tag, model=pick.model)
                with self._lock:
                    self._sent_tags.add(tag)
                request = self.build_request(pick, shared, own, pictures, level)
                first_limit, between_limit = self._limits_for_stall(unit, pick)
                try:
                    stream = self.transport.open(request, timeout=first_limit)
                except ProviderStatus as status:
                    self._on_status(unit, rung, pick, manager, tag, status)
                except ProviderUnreachable as exc:
                    manager.not_clean()
                    raise UnitFailed(Failed(
                        "The writing service could not be reached. I will try again shortly.",
                        detail=str(exc), hold=pick.provider, tag=tag,
                        wait_seconds=self.settings.unreachable_wait_seconds)) from exc
                try:
                    result = pump_stream(stream, first_limit=first_limit, between_limit=between_limit,
                                         clock=self.clock, sleep=self.sleep)
                    result.tag = tag
                    dollars = usage_dollars(result.usage, self.providers)
                    if dollars > 0 and self.money is not None:
                        self.money.record(dollars=dollars)
                except StreamStalled as stall:
                    manager.not_clean()
                    where = "in the middle" if stall.saw_piece else "at the start"
                    raise UnitFailed(Failed(
                        "The writing service stopped answering " + where + " of a piece. I will try it again.",
                        detail=f"stall after {stall.waited:.1f}s; first limit {stall.first_limit}s; "
                               f"between limit {stall.between_limit}s; saw piece {stall.saw_piece}",
                        tag=tag)) from stall
                except ProviderStatus as status:
                    self._on_status(unit, rung, pick, manager, tag, status)
                except ProviderUnreachable as exc:
                    manager.not_clean()
                    raise UnitFailed(Failed(
                        "The writing service could not be reached. I will try again shortly.",
                        detail=str(exc), hold=pick.provider, tag=tag,
                        wait_seconds=self.settings.unreachable_wait_seconds)) from exc
                return result
        finally:
            self._leave_run_room()

    def _on_status(self, unit: Any, rung: int, pick: Pick, manager: ProviderWidth, tag: str,
                   status: ProviderStatus) -> None:
        """429 / 402 brake and wait; 401 / 403 key question; anything else an ordinary failure."""
        if status.code in (429, 402):
            wait = manager.brake()
            if status.retry_after is not None:
                wait = max(float(status.retry_after), wait)
            raise UnitFailed(Failed(
                "The writing service is busy right now. I am slowing down and will try again.",
                detail=f"HTTP {status.code}: {status.detail[:200]}", hold=pick.provider, tag=tag,
                wait_seconds=wait))
        manager.not_clean()
        if status.code in (401, 403):
            raise UnitFailed(Failed(
                "The key for your writing service did not work.",
                detail=f"HTTP {status.code}: {status.detail[:200]}", tag=tag, ask="key_refused"))
        raise UnitFailed(Failed(
            "The writing service gave an answer it could not use. I will try it again.",
            detail=f"HTTP {status.code}: {status.detail[:200]}", tag=tag))

    def _write_pick(self, unit: Any, rung: int, pick: Optional[Pick], shared: str, own: str,
                    pictures: Sequence[Path]) -> Answer:
        if pick is None:
            raise UnitFailed(Failed(NO_WRITER_REASON, ask="slow_provider"))
        level = self._level_for(unit, pick)
        while True:
            result = self._call_once(unit, rung, pick, shared, own, pictures, level)
            text = result.text
            truncated = result.finish_reason == "length"
            manager = self._manager_for(pick)
            if text.strip() and not truncated:
                manager.clean()
                return Answer(text)
            manager.not_clean()
            # The empty-answer guard (02 R10): thinking used all the room, or words were cut off.
            self._emit("thinking_used_all_room", unit, rung, level=level)
            lower = self._lower_level(unit, pick, level)
            if lower is None:
                detail = (f"level={level} finish={result.finish_reason} "
                          f"thinking_chars={result.thinking_chars} text_chars={len(text)}")
                raise UnitFailed(Failed(
                    "The writing service thought for so long that it had no room left to write.",
                    detail=detail, tag=result.tag or None))
            level = lower


class BoundWriter:
    """The `given.writer` for one unit at one rung. One interface: write(shared, own, pictures=())."""

    def __init__(self, client: WriterClient, unit: Any, rung: int) -> None:
        self.client, self.unit, self.rung = client, unit, rung

    def write(self, shared: str, own: str, pictures: Sequence[Path] = ()) -> Answer:
        try:
            pick = self.client.pick(self.unit, self.rung)
        except _LiveModelsUnavailable as exc:
            reason = "I could not read the list of writing models this service offers. I will try again."
            raise UnitFailed(Failed(reason, detail=str(exc), hold=exc.provider or "writer",
                                    wait_seconds=self.client.settings.unreachable_wait_seconds)) from exc
        except WriterConfigError as exc:
            raise UnitFailed(Failed("The writing service is not set up right.", detail=str(exc))) from exc
        return self.client._write_pick(self.unit, self.rung, pick, shared, own, pictures)


def _router_thinking_kind(model: str) -> str:
    """The thinking fields for the provider behind a router model (02 R10, local router row)."""
    low = (model or "").strip().lower()
    if low.startswith("ds/") or ("/" not in low and "deepseek" in low):
        return "deepseek"
    return "openrouter"


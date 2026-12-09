#!/usr/bin/env python3
"""
embedding_health.py — PRD Addendum B item B.6 (P1)
=====================================================
Per-box embedding-provider health check, covering ALL THREE embedding consumers:

  Index 1 — OpenClaw memory search
             (memory.search, or agents.defaults.memorySearch on older OpenClaw;
              ~/.openclaw/memory/*.sqlite meta stamp)
  Index 2 — Persona gemini-index
             (gemini-embedding-2 @3072; ~/.openclaw/gemini-index/ stamp)
  Index 3 — CC SOP embeddings
             (mission-control.db; sqlite stamp in the Command Center DB)

For EACH index three legs are checked:
  (a) Embedding-CAPABLE provider configured + key present + one cheap smoke embed.
      Ollama Cloud is NEVER embedding-capable (hard rule — no exceptions).
  (b) The index's stamped provider/model/dim matches the currently configured
      provider.  Mismatch -> FLAG RE-INDEX (not a pass).
  (c) The configured generative provider is NEVER assumed to embed.

LOCAL OLLAMA MODE (explicit per-box opt-in, free): a persona index whose rows
are stamped provider='ollama' (embedding_engine.py --reembed-local), or a CC
SOP store carrying the `sop_embeddings_local_provider` marker (the CC's
SOP_EMBEDDING_PROVIDER=ollama backfill), is checked against its OWN contract:
leg-a smoke-embeds against the LOOPBACK Ollama (OLLAMA_EMBED_URL, default
http://127.0.0.1:11434) with the stamped model and dims. Ollama Cloud still
never embeds: a non-loopback URL fails leg-a/leg-c.

Failures are LOUD and name both the index and the specific failed leg.

Also verifies that the memorySearch fallback config (PRD item 2.6) is present
(memory.search.fallback -- agents.defaults.memorySearch.fallback on older
OpenClaw -- exists and is non-empty).

This module is designed to run:
  - Inline, called from fleet_refresh_runner.py (step_embedding_health)
  - Standalone:  python3 embedding_health.py [--json] [--openclaw-root <path>]

Output (JSON) schema:
  {
    "overall": "pass" | "fail" | "warn",
    "indexes": {
      "memory_search":   <IndexResult>,
      "persona_gemini":  <IndexResult>,
      "cc_sop":          <IndexResult>
    },
    "memory_fallback_ok":  bool,
    "memory_fallback_val": str | null,
    "errors":  [str, ...],
    "warnings":[str, ...],
    "notes":   [str, ...]
  }

  IndexResult:
  {
    "name":                           str,
    "leg_a_provider_capable":         bool,
    "leg_a_smoke":                    bool | null,   # null = provider not capable (smoke not attempted)
    "leg_b_stamp_match":              bool | null,   # null = no stamp on disk (not yet indexed)
    "leg_b_detail":                   str,
    "leg_c_generative_not_embedding": bool,
    "pass":                           bool,
    "needs_reindex":                  bool,
    "errors":                         [str],
    "warnings":                       [str]
  }

PRD Addendum B.6 — ships in v11.16.0
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Optional

# ── Colour helpers ─────────────────────────────────────────────────────────────
RED    = "\033[0;31m"
YELLOW = "\033[1;33m"
GREEN  = "\033[0;32m"
CYAN   = "\033[0;36m"
NC     = "\033[0m"


def _err(msg: str)  -> None: print(f"{RED}[embedding-health] FAIL  {msg}{NC}", file=sys.stderr)
def _warn(msg: str) -> None: print(f"{YELLOW}[embedding-health] WARN  {msg}{NC}", file=sys.stderr)
def _info(msg: str) -> None: print(f"{CYAN}[embedding-health] INFO  {msg}{NC}", file=sys.stderr)
def _ok(msg: str)   -> None: print(f"{GREEN}[embedding-health] PASS  {msg}{NC}", file=sys.stderr)


# ── Hard rule: providers that are NEVER embedding-capable ──────────────────────
# Ollama Cloud serves ONLY generative models.  Any box configured to use Ollama
# Cloud as its embedding provider is BROKEN.  This list is authoritative and is
# checked in leg (a) and leg (c) for every index.
NEVER_EMBEDDING_PROVIDERS = frozenset([
    "ollama",         # when baseUrl == https://ollama.com (cloud mode)
    "ollama:cloud",
    "ollama_cloud",
])

# Providers that CAN embed (canonical set known at release time)
EMBEDDING_CAPABLE_PROVIDERS = frozenset([
    "google",
    "gemini",
    "openai",
    "openrouter",   # only for text-embedding-3-small via OpenRouter
    "azure",
    "cohere",
    "voyageai",
    "voyage",
])

# Canonical embedding model for the persona gemini-index (PRD 1.8)
GEMINI_EMBED_MODEL = "gemini-embedding-2"
GEMINI_EMBED_DIMS  = 3072

# OpenAI / OpenRouter fallback for memory search
OPENAI_EMBED_MODEL = "text-embedding-3-small"
OPENAI_EMBED_DIMS  = 1536


# ─────────────────────────────────────────────────────────────────────────────
# Provider resolution helpers
# ─────────────────────────────────────────────────────────────────────────────

def _is_ollama_cloud(openclaw_json: dict) -> bool:
    """Return True if the Ollama provider baseUrl points to ollama.com (Cloud)."""
    try:
        base_url = (
            openclaw_json
            .get("models", {})
            .get("providers", {})
            .get("ollama", {})
            .get("baseUrl", "")
            or ""
        )
        return "ollama.com" in base_url.lower()
    except Exception:
        return False


def _memory_search_cfg(openclaw_json: dict) -> dict:
    """The memory-search block. Current OpenClaw keeps it at top-level
    memory.search; older releases at agents.defaults.memorySearch. Reading only
    the old key failed Index 1 on every current box ("no memorySearch.provider
    configured") while memory search was configured and on."""
    try:
        cur = (openclaw_json.get("memory") or {}).get("search")
        if isinstance(cur, dict) and cur:
            return cur
        return ((openclaw_json.get("agents") or {}).get("defaults") or {}).get("memorySearch") or {}
    except AttributeError:
        return {}


def _memory_search_is_ollama_cloud(provider: str, openclaw_json: dict) -> bool:
    """Ollama Cloud as the MEMORY-SEARCH provider. An ollama memory search with
    its own remote.baseUrl embeds there: a local Ollama (127.0.0.1:11434) is not
    Cloud, even when the chat provider models.providers.ollama is ollama.com.
    Judging it by the chat provider failed every box on local embeddings."""
    if (provider or "").lower().strip() == "ollama":
        remote = (_memory_search_cfg(openclaw_json).get("remote") or {})
        base = str(remote.get("baseUrl") or "").strip() if isinstance(remote, dict) else ""
        if base:
            return "ollama.com" in base.lower()
    return _provider_is_ollama_cloud(provider, openclaw_json)


def _resolve_memory_search_provider(openclaw_json: dict) -> Optional[str]:
    """Return the memory-search provider (memory.search / agents.defaults.memorySearch)."""
    return _memory_search_cfg(openclaw_json).get("provider")


def _resolve_memory_search_fallback(openclaw_json: dict) -> Optional[str]:
    """Return the memory-search fallback (PRD 2.6)."""
    return _memory_search_cfg(openclaw_json).get("fallback")


def _openclaw_env_vars(openclaw_json: Optional[dict]) -> dict:
    """
    Return the box's OWN openclaw.json env.vars map (env.vars).

    Bug-fix (v11.18.1): on gateway boxes the embedding key is wired into
    openclaw.json `env.vars` (and may not be exported into this Python process's
    OS env). NO CO-MINGLING: this reads env.vars ONLY from the openclaw_json
    already parsed for THIS box — it never borrows another box's key or hits
    another gateway.
    """
    if not isinstance(openclaw_json, dict):
        return {}
    env = openclaw_json.get("env", {})
    if not isinstance(env, dict):
        return {}
    vars_ = env.get("vars", {})
    return vars_ if isinstance(vars_, dict) else {}


def _load_gateway_env_file() -> dict:
    """
    Load the Mac OpenClaw launchd gateway env snapshot file.

    On Mac clients the gateway is managed by launchd and its env vars are
    loaded from a static snapshot file that is NOT inherited by subprocess
    environments (per the openclaw-mac-gateway-env-and-slack memory pattern):

        ~/.openclaw/service-env/ai.openclaw.gateway.env

    Returns an empty dict if the file is absent or unparseable.
    This is checked as a third source in _get_api_key (after os.environ and
    openclaw_json["env"]["vars"]) so Mac clients find their embedding keys
    without any co-mingling.
    """
    candidates = [
        Path.home() / ".openclaw" / "service-env" / "ai.openclaw.gateway.env",
        Path("/data/.openclaw/service-env/ai.openclaw.gateway.env"),
    ]
    for candidate in candidates:
        if not candidate.is_file():
            continue
        result: dict = {}
        try:
            for line in candidate.read_text(errors="replace").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[7:]
                if "=" in line:
                    k, _, v = line.partition("=")
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if k:
                        result[k] = v
        except Exception:
            continue
        return result
    return {}


# Module-level lazy cache for gateway env file (loaded once per process)
_GATEWAY_ENV_CACHE: Optional[dict] = None


def _get_gateway_env_file() -> dict:
    """Return cached gateway env file contents (loaded once per process)."""
    global _GATEWAY_ENV_CACHE
    if _GATEWAY_ENV_CACHE is None:
        _GATEWAY_ENV_CACHE = _load_gateway_env_file()
    return _GATEWAY_ENV_CACHE


def _get_api_key(env_key: str, openclaw_json: Optional[dict] = None) -> Optional[str]:
    """Resolve an API key from multiple sources.  Returns None if absent/empty.

    Search order (first non-empty value wins):
      1. os.environ — VPS Docker / CI / shell-injected envs.
      2. openclaw_json["env"]["vars"] — keys wired via `openclaw config set env.vars.X`
         (present in the parsed openclaw.json; not always in OS env on gateway boxes).
      3. Mac gateway env file (~/.openclaw/service-env/ai.openclaw.gateway.env) —
         the launchd static snapshot; never inherited by subprocess envs on Mac
         (per openclaw-mac-gateway-env-and-slack pattern).

    NO CO-MINGLING: sources 2 and 3 are box-local only; they are never read
    from another box's files.
    """
    val = os.environ.get(env_key, "").strip()
    if val:
        return val
    env_vars = _openclaw_env_vars(openclaw_json)
    raw = env_vars.get(env_key, "")
    val = str(raw).strip() if raw is not None else ""
    if val:
        return val
    # Mac launchd gateway env file (third source)
    gw_env = _get_gateway_env_file()
    val = gw_env.get(env_key, "").strip()
    return val if val else None


def _provider_is_ollama_cloud(provider: str, openclaw_json: dict) -> bool:
    """Return True if this provider string resolves to Ollama Cloud."""
    if not provider:
        return False
    p = provider.lower().strip()
    if p in NEVER_EMBEDDING_PROVIDERS:
        return True
    if p == "ollama" and _is_ollama_cloud(openclaw_json):
        return True
    return False


# ─────────────────────────────────────────────────────────────────────────────
# Smoke embed helpers — one cheap call per provider
# ─────────────────────────────────────────────────────────────────────────────

def _smoke_embed_google(api_key: str) -> tuple[bool, str]:
    """Smoke embed via Google Generative AI (gemini-embedding-2 @3072)."""
    try:
        import urllib.request
        import urllib.error
        payload = json.dumps({
            "model": f"models/{GEMINI_EMBED_MODEL}",
            "content": {"parts": [{"text": "embedding health smoke test"}]},
            "taskType": "RETRIEVAL_QUERY",
            "outputDimensionality": GEMINI_EMBED_DIMS,
        }).encode()
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{GEMINI_EMBED_MODEL}:embedContent?key={api_key}"
        )
        req = urllib.request.Request(
            url, data=payload, method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read())
            vals = body.get("embedding", {}).get("values", [])
            if len(vals) == GEMINI_EMBED_DIMS:
                return True, f"gemini-embedding-2 smoke OK: {len(vals)}-dim vector"
            return False, f"gemini-embedding-2 smoke: unexpected dim count {len(vals)}"
    except Exception as exc:
        return False, f"gemini-embedding-2 smoke FAILED: {exc.__class__.__name__}: {exc}"


def _smoke_embed_openai(api_key: str) -> tuple[bool, str]:
    """Smoke embed via OpenAI text-embedding-3-small."""
    try:
        import urllib.request
        payload = json.dumps({
            "model": OPENAI_EMBED_MODEL,
            "input": "embedding health smoke test",
        }).encode()
        req = urllib.request.Request(
            "https://api.openai.com/v1/embeddings",
            data=payload, method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read())
            vals = body.get("data", [{}])[0].get("embedding", [])
            if len(vals) == OPENAI_EMBED_DIMS:
                return True, f"text-embedding-3-small smoke OK: {len(vals)}-dim vector"
            return False, f"text-embedding-3-small smoke: unexpected dim count {len(vals)}"
    except Exception as exc:
        return False, f"text-embedding-3-small smoke FAILED: {exc.__class__.__name__}: {exc}"


def _smoke_embed_openrouter(api_key: str) -> tuple[bool, str]:
    """Smoke embed via OpenRouter (text-embedding-3-small @1536)."""
    try:
        import urllib.request
        payload = json.dumps({
            "model": "openai/text-embedding-3-small",
            "input": "embedding health smoke test",
        }).encode()
        req = urllib.request.Request(
            "https://openrouter.ai/api/v1/embeddings",
            data=payload, method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read())
            vals = body.get("data", [{}])[0].get("embedding", [])
            if len(vals) == OPENAI_EMBED_DIMS:
                return True, f"openrouter/text-embedding-3-small smoke OK: {len(vals)}-dim vector"
            return False, f"openrouter/text-embedding-3-small smoke: unexpected dim count {len(vals)}"
    except Exception as exc:
        return False, f"openrouter/text-embedding-3-small smoke FAILED: {exc.__class__.__name__}: {exc}"


def _attempt_smoke_embed(provider: str, openclaw_json: dict) -> tuple[bool, str]:
    """Dispatch a smoke embed call to the given provider."""
    p = (provider or "").lower().strip()

    # Hard rule: never attempt smoke on Ollama Cloud
    if _provider_is_ollama_cloud(p, openclaw_json):
        return False, "Ollama Cloud CANNOT embed — hard rule B.6 (no exceptions)"

    if p in ("google", "gemini"):
        key = _get_api_key("GOOGLE_API_KEY", openclaw_json) or _get_api_key("GEMINI_API_KEY", openclaw_json)
        if not key:
            return False, "GOOGLE_API_KEY / GEMINI_API_KEY not set"
        return _smoke_embed_google(key)

    if p == "openai":
        key = _get_api_key("OPENAI_API_KEY", openclaw_json)
        if not key:
            return False, "OPENAI_API_KEY not set"
        return _smoke_embed_openai(key)

    if p == "openrouter":
        key = _get_api_key("OPENROUTER_API_KEY", openclaw_json)
        if not key:
            return False, "OPENROUTER_API_KEY not set"
        return _smoke_embed_openrouter(key)

    return False, f"Provider '{provider}' not supported for smoke embed in this check"


def _smoke_embed_ollama_local(url: str, model: str, dims: int) -> tuple[bool, str]:
    """Smoke embed via a local Ollama server (local opt-in mode only)."""
    try:
        import urllib.request
        req = urllib.request.Request(
            f"{url}/api/embed",
            data=json.dumps({"model": model, "input": "embedding health smoke test"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            vals = json.loads(resp.read())["embeddings"][0]
        if len(vals) == int(dims):
            return True, f"local ollama/{model} smoke OK: {len(vals)}-dim vector"
        return False, f"local ollama/{model} smoke: {len(vals)}-dim vector, expected {dims}"
    except Exception as exc:
        return False, f"local ollama/{model} smoke FAILED: {exc.__class__.__name__}: {exc}"


def _apply_local_smoke(res: dict, lbl: str, model: str, dims: int) -> None:
    """Legs a+c for a store in local Ollama mode: only a LOOPBACK Ollama counts."""
    from urllib.parse import urlparse
    url = os.environ.get("OLLAMA_EMBED_URL", "http://127.0.0.1:11434").rstrip("/")
    if (urlparse(url).hostname or "") not in ("127.0.0.1", "localhost", "::1"):
        res["leg_c_generative_not_embedding"] = False
        msg = (f"{lbl} leg-a FAIL: local-mode Ollama URL {url} is not loopback — "
               f"Ollama Cloud CANNOT embed (hard rule B.6)")
        res["errors"].append(msg)
        _err(msg)
        return
    res["leg_a_provider_capable"] = True
    ok, detail = _smoke_embed_ollama_local(url, model, dims)
    res["leg_a_smoke"] = ok
    if ok:
        _ok(f"{lbl} leg-a smoke: {detail}")
    else:
        msg = f"{lbl} leg-a FAIL smoke: {detail}"
        res["errors"].append(msg)
        _err(msg)


# Skill 76 local embedder: memory.search on a LOOPBACK Ollama. Checked by
# metadata only (no model load); the real embed runs only with EMBED_HEALTH_SMOKE=1.
LOCAL_EMBED_MODEL = "embeddinggemma-2:740m"
LOCAL_EMBED_NUM_CTX = 8192
LOCAL_EMBED_DIMS = 768


def _memory_search_loopback_ollama_url(openclaw_json: dict) -> Optional[str]:
    """remote.baseUrl when memory search is provider ollama on 127.0.0.1/localhost/::1."""
    from urllib.parse import urlparse
    cfg = _memory_search_cfg(openclaw_json)
    if str(cfg.get("provider") or "").lower().strip() != "ollama":
        return None
    remote = cfg.get("remote") if isinstance(cfg.get("remote"), dict) else {}
    url = str(remote.get("baseUrl") or "").strip().rstrip("/")
    return url if (urlparse(url).hostname or "") in ("127.0.0.1", "localhost", "::1") else None


def _local_ollama_metadata_check(url: str, model: str) -> tuple[bool, str]:
    """/api/tags lists the model; /api/show reports the embedding capability and
    num_ctx 8192. Metadata endpoints only: nothing is loaded."""
    import re
    import urllib.request
    try:
        with urllib.request.urlopen(f"{url}/api/tags", timeout=10) as resp:
            names = {m.get("name") for m in json.loads(resp.read()).get("models", [])}
        if model not in names:
            return False, f"local ollama: {model} is not pulled ({url}/api/tags)"
        req = urllib.request.Request(
            f"{url}/api/show",
            data=json.dumps({"model": model}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            show = json.loads(resp.read())
    except Exception as exc:
        return False, f"local ollama metadata FAILED: {exc.__class__.__name__}: {exc}"
    if "embedding" not in (show.get("capabilities") or []):
        return False, f"local ollama: {model} has no 'embedding' capability"
    ctx = re.findall(r"^num_ctx\s+(\d+)\s*$", show.get("parameters") or "", re.M)
    if ctx != [str(LOCAL_EMBED_NUM_CTX)]:
        return False, f"local ollama: {model} num_ctx pin is {ctx or 'missing'}, expected {LOCAL_EMBED_NUM_CTX}"
    return True, f"local ollama/{model} metadata OK: pulled, embedding-capable, num_ctx {LOCAL_EMBED_NUM_CTX} (no load)"


# ─────────────────────────────────────────────────────────────────────────────
# Index stamp readers
# ─────────────────────────────────────────────────────────────────────────────

def _read_memory_stamp(openclaw_root: Path) -> Optional[dict]:
    """
    Read the embedded-provider meta stamp from the OpenClaw memory SQLite index.
    Checks <openclaw_root>/memory/*.sqlite for a meta/embedding_meta/settings table.
    Returns {provider, model, dim} or None if no stamp exists.
    """
    memory_dir = openclaw_root / "memory"
    if not memory_dir.is_dir():
        return None

    for sqlite_file in sorted(memory_dir.glob("*.sqlite")):
        try:
            con = sqlite3.connect(str(sqlite_file), timeout=5)
            cur = con.cursor()

            # Attempt 1: canonical meta table key/value
            try:
                cur.execute(
                    "SELECT key, value FROM meta "
                    "WHERE key IN ('provider','model','dim')"
                )
                rows = cur.fetchall()
                if rows:
                    stamp = {k: v for k, v in rows}
                    if "provider" in stamp or "model" in stamp:
                        con.close()
                        return stamp
            except sqlite3.OperationalError:
                pass

            # Attempt 2: embedding_meta (provider/model/dim columns)
            try:
                cur.execute(
                    "SELECT provider, model, dim FROM embedding_meta LIMIT 1"
                )
                row = cur.fetchone()
                if row:
                    con.close()
                    return {"provider": row[0], "model": row[1], "dim": str(row[2])}
            except sqlite3.OperationalError:
                pass

            # Attempt 3: settings table with embedding_* keys
            try:
                cur.execute(
                    "SELECT key, value FROM settings "
                    "WHERE key IN ('embedding_provider','embedding_model','embedding_dim')"
                )
                rows = cur.fetchall()
                if rows:
                    mapping = {k.replace("embedding_", ""): v for k, v in rows}
                    con.close()
                    return mapping
            except sqlite3.OperationalError:
                pass

            con.close()
        except Exception:
            continue

    return None


# DEC 8 WS14-a (audit row 8): the persona leg used to read only the index STAMP,
# so an index holding 88 of 105 personas still reported `overall: pass`. These
# helpers count which personas are actually IN the index against the keys of
# persona-categories.json; any gap makes leg-b fail and names the missing ids.
PERSONA_CATEGORIES_RELATIVE_CANDIDATES = (
    ("workspace", "data", "coaching-personas", "persona-categories.json"),
    ("workspace", "coaching-personas", "persona-categories.json"),
)

def _read_persona_categories_keys(openclaw_root: Path) -> list[str]:
    """Return the persona slugs (keys of .personas) persona-categories.json declares
    for THIS box, or [] when no copy is readable. Resolution mirrors
    shared-utils/resolve_persona_categories_path.py; PERSONA_CATEGORIES overrides.
    Deliberately box-local only: the repository's shipped seed is not this box's
    declaration, so it is never used as the denominator."""
    candidates: list[Path] = []
    env_override = os.environ.get("PERSONA_CATEGORIES", "").strip()
    if env_override:
        candidates.append(Path(env_override))
    for parts in PERSONA_CATEGORIES_RELATIVE_CANDIDATES:
        candidates.append(openclaw_root.joinpath(*parts))
    for path in candidates:
        try:
            if not path.is_file():
                continue
            data = json.loads(path.read_text())
            personas = data.get("personas") if isinstance(data, dict) else None
            if isinstance(personas, dict) and personas:
                return sorted(personas.keys())
        except Exception:
            continue
    return []

def _persona_index_db_candidates(openclaw_root: Path) -> list[Path]:
    """The persona index files embedding_engine.search() reads, in order."""
    return [
        openclaw_root / "workspace" / "data" / "coaching-personas" / "gemini-index.sqlite",
        Path("/data/.openclaw/workspace/data/coaching-personas/gemini-index.sqlite"),
    ]

def _persona_ids_in_index(db: Path) -> Optional[set[str]]:
    """Distinct persona slugs present in one index DB, or None when it cannot be read.

    Two id shapes share the table: section rows carry persona_id (= folder slug,
    gemini-section-indexer.py) and legacy chunk rows carry only file_path
    (.../coaching-personas/personas/<slug>/persona-blueprint.md). A persona is
    covered when it is found by either, never by count of rows. Opened mode=ro:
    a health check never writes (WAL sidecars included) on a client box."""
    from urllib.parse import quote
    try:
        con = sqlite3.connect(f"file:{quote(str(db))}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error:
        return None
    try:
        cur = con.cursor()
        cols = {r[1] for r in cur.execute("PRAGMA table_info(embeddings)")}
        found: set[str] = set()
        if "persona_id" in cols:
            for (pid,) in cur.execute(
                "SELECT DISTINCT persona_id FROM embeddings "
                "WHERE persona_id IS NOT NULL AND persona_id != ''"
            ):
                found.add(str(pid))
        for (fp,) in cur.execute(
            "SELECT DISTINCT file_path FROM embeddings "
            "WHERE file_path LIKE '%coaching-personas/personas/%' AND file_path IS NOT NULL"
        ):
            try:
                name = Path(str(fp)).parent.name
            except Exception:
                continue
            if name and name != "personas":
                found.add(name)
        return found
    except sqlite3.Error:
        return None
    finally:
        con.close()

def _persona_coverage(openclaw_root: Path) -> Optional[dict]:
    """persona_coverage for THIS box: {have, want, missing, source}.

    Returns None when the question cannot be answered honestly (no readable
    persona-categories.json, or no readable index) — callers must then leave the
    verdict exactly as the legacy legs left it, never turn a silence into a pass."""
    want_ids = _read_persona_categories_keys(openclaw_root)
    if not want_ids:
        return None
    for db in _persona_index_db_candidates(openclaw_root):
        if not db.is_file():
            continue
        have_ids = _persona_ids_in_index(db)
        if have_ids is None:
            continue
        missing = sorted(set(want_ids) - have_ids)
        return {
            "have": len(set(want_ids) & have_ids),
            "want": len(want_ids),
            "missing": missing,
            "indexed_distinct": len(have_ids),
            "source": str(db),
        }
    return None


def _read_gemini_index_stamp(openclaw_root: Path) -> Optional[dict]:
    """
    Read the persona embedding index's provider/model/dim stamp.

    EMBED-8: the AUTHORITATIVE source is the embeddings table of the actual
    runtime DB (workspace/data/coaching-personas/gemini-index.sqlite — the
    file embedding_engine.search() reads and provision-persona-index.sh
    installs). The old stamp-file search probed gemini-index/ directories
    that never exist on modern installs, so leg-b was a silent no-op for the
    persona index. The stamp-file search is kept as a legacy fallback.
    Returns {provider, model, dim} or None. Adds "fake_or_wrong_dim_rows"
    when any row's vector blob disagrees with its stamped dim (fake-vector
    detection).
    """
    db_candidates = [
        openclaw_root / "workspace" / "data" / "coaching-personas" / "gemini-index.sqlite",
        Path("/data/.openclaw/workspace/data/coaching-personas/gemini-index.sqlite"),
    ]
    for db in db_candidates:
        if not db.is_file():
            continue
        try:
            con = sqlite3.connect(str(db), timeout=10)
            cur = con.cursor()
            cols = {r[1] for r in cur.execute("PRAGMA table_info(embeddings)")}
            if not {"provider", "model", "dim"} <= cols:
                con.close()
                continue
            rows = cur.execute(
                "SELECT DISTINCT provider, model, dim FROM embeddings "
                "WHERE provider IS NOT NULL AND provider != '' "
                "AND provider != 'unknown'"
            ).fetchall()
            bad = cur.execute(
                "SELECT COUNT(*) FROM embeddings "
                "WHERE dim IS NOT NULL AND length(vector) != dim * 4"
            ).fetchone()[0]
            con.close()
            if len(rows) == 1:
                prov, mdl, dim = rows[0]
                stamp = {"provider": prov, "model": mdl, "dim": dim,
                         "source": str(db)}
                if bad:
                    stamp["fake_or_wrong_dim_rows"] = int(bad)
                return stamp
            if rows:
                return {"provider": "mixed", "model": "mixed", "dim": 0,
                        "source": str(db),
                        "distinct": [list(r) for r in rows]}
        except Exception:
            continue

    # Legacy fallback: stamp files in gemini-index/ dirs (old installs only).
    search_dirs = [
        openclaw_root / "gemini-index",
        openclaw_root / "workspace" / "gemini-index",
        openclaw_root.parent / "clawd" / "gemini-index",
        openclaw_root.parent.parent / "clawd" / "gemini-index",
    ]
    stamp_filenames = [
        "meta.json",
        "stamp.json",
        "index-meta.json",
        "embedding-meta.json",
    ]

    for d in search_dirs:
        for fname in stamp_filenames:
            p = d / fname
            if p.is_file():
                try:
                    data = json.loads(p.read_text())
                    if isinstance(data, dict) and ("provider" in data or "model" in data):
                        return data
                except Exception:
                    continue

    return None


def _cc_sop_db_candidates(
    cc_dir: Optional[Path],
    db_path_override: Optional[str] = None,
    openclaw_json: Optional[dict] = None,
) -> list[Path]:
    """Shared candidate-path resolver for the CC mission-control.db, used by
    BOTH _read_cc_sop_stamp (legacy stamp-table lookup) and
    _read_cc_sop_row_counts (P4-03 — real row-count reconciliation) so the two
    surfaces can never disagree about WHICH FILE they are inspecting.

    Bug-fix (v11.18.1): DATABASE_PATH may be wired into the box's own
    openclaw.json env.vars rather than this process's OS env, so we consult
    env.vars as a fallback (OS env still wins). NO CO-MINGLING: env.vars are
    read only from the openclaw_json already passed in for THIS box.
    """
    candidates: list[Path] = []
    env_db = os.environ.get("DATABASE_PATH", "").strip()
    if not env_db:
        env_db = str(_openclaw_env_vars(openclaw_json).get("DATABASE_PATH", "") or "").strip()
    if env_db:
        candidates.insert(0, Path(env_db))
    if db_path_override:
        candidates.append(Path(db_path_override))
    if cc_dir and cc_dir.exists():
        candidates += [
            cc_dir / "mission-control.db",
            cc_dir / "data" / "mission-control.db",
            cc_dir / "db" / "mission-control.db",
            cc_dir / "prisma" / "dev.db",
        ]
    return candidates


def _read_cc_sop_row_counts(
    cc_dir: Optional[Path],
    db_path_override: Optional[str] = None,
    openclaw_json: Optional[dict] = None,
    active_model: Optional[str] = None,
) -> Optional[dict]:
    """P4-03 reconciliation — read REAL row counts from the CC SOP database.

    Root cause this fixes: CC's own migrations (migration 057) never create an
    `embedding_meta` / `meta` / `settings` stamp table — _read_cc_sop_stamp()
    ALWAYS returns None on a real CC box, which made leg_b_stamp_match ALWAYS
    None regardless of how many (or how few) sop_embeddings rows existed. The
    heartbeat probe (32-command-center-setup/scripts/heartbeat-embedding-probe.py)
    correctly gates on the REAL row counts of `sops` and `sop_embeddings` —
    this function reads the SAME ground truth so the two health surfaces can
    never disagree about the same box state again.

    Returns None only when NO candidate DB file exists on disk (box not yet
    provisioned — informational, not a failure). Once a DB file exists, this
    ALWAYS returns real counts (defaulting missing tables to 0 rows) so the
    caller can distinguish "nothing to embed yet" (sops_total==0) from
    "SOP content loaded but embeddings never ran" (sops_total>0, count==0) —
    the exact dark-but-reported-pass gap this closes.
    """
    for db_file in _cc_sop_db_candidates(cc_dir, db_path_override, openclaw_json):
        if not db_file.is_file():
            continue
        try:
            con = sqlite3.connect(str(db_file), timeout=5)
            cur = con.cursor()

            def _count(table: str, where: str = "", params: tuple = ()) -> int:
                exists = cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
                ).fetchone()
                if not exists:
                    return 0
                sql = f"SELECT COUNT(*) FROM {table}"
                if where:
                    sql += f" WHERE {where}"
                return cur.execute(sql, params).fetchone()[0]

            sops_total = _count("sops")
            sop_embeddings_count = _count("sop_embeddings")
            active_model_count = (
                _count("sop_embeddings", "embedding_model = ?", (active_model,))
                if active_model
                else sop_embeddings_count
            )
            con.close()
            return {
                "db_file": str(db_file),
                "sops_total": sops_total,
                "sop_embeddings_count": sop_embeddings_count,
                "active_model_count": active_model_count,
            }
        except sqlite3.Error:
            continue
    return None


def _read_cc_local_marker(cc_dir: Optional[Path], openclaw_json: Optional[dict] = None) -> Optional[tuple]:
    """(provider, model, dims) from the CC's sop_embeddings_local_provider marker, else None."""
    for db_file in _cc_sop_db_candidates(cc_dir, None, openclaw_json):
        if not db_file.is_file():
            continue
        try:
            con = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=5)
            try:
                return con.execute(
                    "SELECT provider, model, dims FROM sop_embeddings_local_provider WHERE id=1"
                ).fetchone()
            finally:
                con.close()
        except sqlite3.Error:
            return None
    return None


def _read_cc_sop_stamp(
    cc_dir: Path,
    db_path_override: Optional[str] = None,
    openclaw_json: Optional[dict] = None,
) -> Optional[dict]:
    """
    Read the embedding stamp from the Command Center SOP database (mission-control.db).
    Returns {provider, model, dim} or None.

    NOTE (P4-03): CC's own migrations never create an embedding_meta / meta /
    settings stamp table, so this ALWAYS returns None on a real box — it is
    kept for forward-compat with any future stamp-table writer, but
    check_cc_sop_index's PRIMARY leg-b signal is now _read_cc_sop_row_counts()
    (real row counts), not this function. See that docstring for the root
    cause this reconciliation fixes.
    """
    candidates = _cc_sop_db_candidates(cc_dir, db_path_override, openclaw_json)

    for db_file in candidates:
        if not db_file.is_file():
            continue
        try:
            con = sqlite3.connect(str(db_file), timeout=5)
            cur = con.cursor()

            # Attempt 1: embedding_meta table
            try:
                cur.execute(
                    "SELECT provider, model, dim FROM embedding_meta LIMIT 1"
                )
                row = cur.fetchone()
                if row:
                    con.close()
                    return {"provider": row[0], "model": row[1], "dim": str(row[2])}
            except sqlite3.OperationalError:
                pass

            # Attempt 2: meta key/value
            try:
                cur.execute(
                    "SELECT key, value FROM meta "
                    "WHERE key IN ('embedding_provider','embedding_model','embedding_dim')"
                )
                rows = cur.fetchall()
                if rows:
                    mapping = {k.replace("embedding_", ""): v for k, v in rows}
                    con.close()
                    return mapping
            except sqlite3.OperationalError:
                pass

            # Attempt 3: settings / system_settings / config
            for tbl in ("system_settings", "settings", "config"):
                try:
                    cur.execute(
                        f"SELECT key, value FROM {tbl} "
                        f"WHERE key LIKE 'embedding_%' LIMIT 10"
                    )
                    rows = cur.fetchall()
                    if rows:
                        mapping = {k.replace("embedding_", ""): v for k, v in rows}
                        con.close()
                        return mapping
                except sqlite3.OperationalError:
                    continue

            con.close()
        except Exception:
            continue

    return None


# ─────────────────────────────────────────────────────────────────────────────
# Per-index health check functions
# ─────────────────────────────────────────────────────────────────────────────

def _make_index_result(name: str) -> dict:
    return {
        "name":                           name,
        "leg_a_provider_capable":         False,
        "leg_a_smoke":                    None,
        "leg_b_stamp_match":              None,
        "leg_b_detail":                   "no stamp on disk (index not yet built)",
        "leg_c_generative_not_embedding": True,
        "pass":                           False,
        "needs_reindex":                  False,
        "errors":                         [],
        "warnings":                       [],
    }


def check_memory_search_index(
    openclaw_root: Path,
    openclaw_json: dict,
    generative_provider: Optional[str],
) -> dict:
    """Check Index 1: OpenClaw memory search (memory.search / agents.defaults.memorySearch)."""
    res = _make_index_result("memory_search (memory.search)")
    LBL = "Index 1 (memory_search)"

    mem_provider = _resolve_memory_search_provider(openclaw_json)
    local_url = _memory_search_loopback_ollama_url(openclaw_json)

    # ── Leg (a) ────────────────────────────────────────────────────────────────
    if not mem_provider:
        msg = f"{LBL} leg-a FAIL: no memory.search.provider configured in openclaw.json"
        res["errors"].append(msg)
        _err(msg)
    elif local_url:
        res["leg_a_provider_capable"] = True
        _ok(f"{LBL} leg-a provider: local Ollama at {local_url} (Skill 76 local embedder)")
    elif _memory_search_is_ollama_cloud(mem_provider, openclaw_json):
        msg = (
            f"{LBL} leg-a FAIL: memorySearch.provider='{mem_provider}' is Ollama Cloud — "
            f"NEVER embedding-capable (hard rule B.6). "
            f"Set a real embedding provider (google / openai / openrouter)."
        )
        res["errors"].append(msg)
        _err(msg)
    elif mem_provider.lower() not in EMBEDDING_CAPABLE_PROVIDERS:
        msg = (
            f"{LBL} leg-a WARN: memorySearch.provider='{mem_provider}' is not in the "
            f"known-capable set. Smoke embed may fail."
        )
        res["warnings"].append(msg)
        _warn(msg)
    else:
        res["leg_a_provider_capable"] = True
        _ok(f"{LBL} leg-a provider: '{mem_provider}' is embedding-capable")

    if local_url:
        local_model = str(_memory_search_cfg(openclaw_json).get("model") or LOCAL_EMBED_MODEL)
        smoke_ok, smoke_detail = _local_ollama_metadata_check(local_url, local_model)
        if smoke_ok and os.environ.get("EMBED_HEALTH_SMOKE") == "1":
            smoke_ok, smoke_detail = _smoke_embed_ollama_local(local_url, local_model, LOCAL_EMBED_DIMS)
        res["leg_a_smoke"] = smoke_ok
        if smoke_ok:
            _ok(f"{LBL} leg-a: {smoke_detail}")
        else:
            msg = f"{LBL} leg-a FAIL: {smoke_detail}"
            res["errors"].append(msg)
            _err(msg)
    elif res["leg_a_provider_capable"]:
        smoke_ok, smoke_detail = _attempt_smoke_embed(mem_provider, openclaw_json)
        res["leg_a_smoke"] = smoke_ok
        if smoke_ok:
            _ok(f"{LBL} leg-a smoke: {smoke_detail}")
        else:
            msg = f"{LBL} leg-a FAIL smoke: {smoke_detail}"
            res["errors"].append(msg)
            _err(msg)

    # ── Leg (b) ────────────────────────────────────────────────────────────────
    stamp = _read_memory_stamp(openclaw_root)
    if stamp is None:
        res["leg_b_stamp_match"] = None
        res["leg_b_detail"] = "no memory stamp on disk (index not yet built — OK on fresh box)"
        _info(f"{LBL} leg-b: no stamp (not yet indexed)")
    else:
        stamped_provider = (stamp.get("provider") or "").lower().strip()
        current_provider = (mem_provider or "").lower().strip()
        match = bool(stamped_provider and current_provider and stamped_provider == current_provider)
        res["leg_b_stamp_match"] = match
        res["leg_b_detail"] = (
            f"stamped provider='{stamped_provider}' model='{stamp.get('model')}' "
            f"dim='{stamp.get('dim')}' | configured='{current_provider}'"
        )
        if match:
            _ok(f"{LBL} leg-b stamp: {res['leg_b_detail']}")
        else:
            res["needs_reindex"] = True
            msg = (
                f"{LBL} leg-b FLAG RE-INDEX: stamped provider '{stamped_provider}' "
                f"!= configured '{current_provider}'. "
                f"Re-index memory with the current provider."
            )
            res["errors"].append(msg)
            _err(msg)

    # ── Leg (c) ────────────────────────────────────────────────────────────────
    if generative_provider and _provider_is_ollama_cloud(generative_provider, openclaw_json):
        # Same provider NAME is not the same endpoint: an ollama memory search
        # with a local remote.baseUrl does not embed on Ollama Cloud.
        if mem_provider == generative_provider and _memory_search_is_ollama_cloud(mem_provider, openclaw_json):
            msg = (
                f"{LBL} leg-c FAIL: generative provider '{generative_provider}' is "
                f"Ollama Cloud and is configured as the embedding provider — HARD VIOLATION."
            )
            res["errors"].append(msg)
            res["leg_c_generative_not_embedding"] = False
            _err(msg)
        else:
            _ok(f"{LBL} leg-c: generative ({generative_provider}) != embedding ({mem_provider}) — correct")
    else:
        _ok(f"{LBL} leg-c: generative provider not used as embedding provider")

    # ── Overall ────────────────────────────────────────────────────────────────
    res["pass"] = (
        res["leg_a_provider_capable"]
        and res["leg_a_smoke"] is True
        and res["leg_b_stamp_match"] is not False
        and res["leg_c_generative_not_embedding"]
        and not res["needs_reindex"]
    )
    return res


def _apply_persona_coverage(res: dict, openclaw_root: Path, lbl: str) -> None:
    """Leg (b) coverage: every persona declared in persona-categories.json must be
    IN the index (WS14-a). A gap is `persona_coverage: <have>/<want>` with the
    missing ids named, sets needs_reindex, and makes the index's verdict not pass."""
    cov = _persona_coverage(openclaw_root)
    if cov is None:
        res["persona_coverage"] = None
        return
    res["persona_coverage"] = f"{cov['have']}/{cov['want']}"
    res["persona_coverage_detail"] = cov
    if cov["missing"]:
        res["needs_reindex"] = True
        res["persona_coverage_ok"] = False
        shown = ", ".join(cov["missing"][:25])
        if len(cov["missing"]) > 25:
            shown += f", and {len(cov['missing']) - 25} more"
        msg = (
            f"{lbl} leg-b persona_coverage: {cov['have']}/{cov['want']} — "
            f"{len(cov['missing'])} persona(s) declared in persona-categories.json have "
            f"no vector in {cov['source']}: {shown}"
        )
        res["errors"].append(msg)
        _err(msg)
    else:
        res["persona_coverage_ok"] = True
        _ok(f"{lbl} leg-b persona_coverage: {cov['have']}/{cov['want']} — every declared persona is indexed")


def check_persona_gemini_index(
    openclaw_root: Path,
    openclaw_json: dict,
    generative_provider: Optional[str],
) -> dict:
    """Check Index 2: Persona gemini-index (gemini-embedding-2 @3072)."""
    res = _make_index_result(f"persona_gemini ({GEMINI_EMBED_MODEL} @{GEMINI_EMBED_DIMS})")
    LBL = "Index 2 (persona_gemini)"

    # ── Local Ollama mode (explicit opt-in: every row stamped provider='ollama') ──
    stamp = _read_gemini_index_stamp(openclaw_root)
    if stamp and (stamp.get("provider") or "").lower() == "ollama":
        model, dim = stamp.get("model") or "", int(stamp.get("dim") or 0)
        res["name"] = f"persona_gemini (local ollama {model} @{dim})"
        _apply_local_smoke(res, LBL, model, dim)
        fake_rows = int(stamp.get("fake_or_wrong_dim_rows", 0) or 0)
        res["leg_b_stamp_match"] = fake_rows == 0 and bool(model) and dim > 0
        res["leg_b_detail"] = f"local mode: stamped=ollama/{model}/{dim} fake_or_wrong_dim_rows={fake_rows}"
        if res["leg_b_stamp_match"]:
            _ok(f"{LBL} leg-b stamp: {res['leg_b_detail']}")
        else:
            res["needs_reindex"] = True
            msg = f"{LBL} leg-b FLAG RE-INDEX: {res['leg_b_detail']} — re-run embedding_engine.py --reembed-local"
            res["errors"].append(msg)
            _err(msg)
        # Gemini fallback for persona selection while Ollama is down: names only,
        # informational (never changes pass/fail; the local leg is the contract).
        fb_present = any(
            (d / "gemini-fallback-index.sqlite").is_file() for d in (
                openclaw_root / "workspace" / "data" / "coaching-personas",
                Path("/data/.openclaw/workspace/data/coaching-personas")))
        fb_key = bool(_get_api_key("GOOGLE_API_KEY", openclaw_json)
                      or _get_api_key("GEMINI_API_KEY", openclaw_json))
        res["gemini_fallback_copy_present"] = fb_present
        res["gemini_fallback_key_present"] = fb_key
        _info(f"{LBL} gemini-fallback: copy gemini-fallback-index.sqlite "
              f"{'present' if fb_present else 'ABSENT'}; own Google key "
              f"{'present' if fb_key else 'ABSENT'} -> persona selection with "
              f"Ollama down uses {'Gemini' if fb_present and fb_key else 'keyword'}")
        # DEC 8 WS14-a: a stamp is not coverage — 88 of 105 personas is not a pass.
        _apply_persona_coverage(res, openclaw_root, LBL)
        res["pass"] = (res["leg_a_provider_capable"] and res["leg_a_smoke"] is True
                       and res["leg_b_stamp_match"] and res["leg_c_generative_not_embedding"]
                       and not res["needs_reindex"])
        return res

    google_key = _get_api_key("GOOGLE_API_KEY", openclaw_json) or _get_api_key("GEMINI_API_KEY", openclaw_json)

    # ── Leg (a) ────────────────────────────────────────────────────────────────
    if not google_key:
        msg = (
            f"{LBL} leg-a FAIL: GOOGLE_API_KEY / GEMINI_API_KEY not set. "
            f"The persona gemini-index requires Google embedding "
            f"({GEMINI_EMBED_MODEL} @{GEMINI_EMBED_DIMS})."
        )
        res["errors"].append(msg)
        _err(msg)
    else:
        res["leg_a_provider_capable"] = True
        _ok(f"{LBL} leg-a: GOOGLE_API_KEY present, provider=google")
        smoke_ok, smoke_detail = _smoke_embed_google(google_key)
        res["leg_a_smoke"] = smoke_ok
        if smoke_ok:
            _ok(f"{LBL} leg-a smoke: {smoke_detail}")
        else:
            msg = f"{LBL} leg-a FAIL smoke: {smoke_detail}"
            res["errors"].append(msg)
            _err(msg)

    # ── Leg (b) ────────────────────────────────────────────────────────────────
    stamp = _read_gemini_index_stamp(openclaw_root)
    if stamp is None:
        res["leg_b_stamp_match"] = None
        res["leg_b_detail"] = "no gemini-index stamp on disk (index not yet built)"
        _info(f"{LBL} leg-b: no stamp (not yet indexed)")
    else:
        stamped_model    = (stamp.get("model") or "").lower().strip()
        stamped_dim      = str(stamp.get("dim", "") or "").strip()
        stamped_provider = (stamp.get("provider") or "").lower().strip()

        provider_mismatch = stamped_provider not in ("", "google", "gemini")
        model_ok = GEMINI_EMBED_MODEL.lower() in stamped_model if stamped_model else False
        dim_ok   = stamped_dim == str(GEMINI_EMBED_DIMS) if stamped_dim else True
        fake_rows = int(stamp.get("fake_or_wrong_dim_rows", 0) or 0)

        if fake_rows:
            # EMBED-8: rows whose vector blob length disagrees with their
            # stamped dim can only be fake/corrupt vectors. FLAG loudly.
            res["needs_reindex"] = True
            res["leg_b_stamp_match"] = False
            msg = (
                f"{LBL} leg-b FLAG RE-INDEX: {fake_rows} row(s) in the persona "
                f"index carry vectors whose byte-length disagrees with their "
                f"stamped dim — fake or corrupt vectors. Re-embed the "
                f"offending personas (gemini-indexer --verify for details)."
            )
            res["errors"].append(msg)
            res["leg_b_detail"] = f"fake_or_wrong_dim_rows={fake_rows}"
            _err(msg)
        elif provider_mismatch:
            res["needs_reindex"] = True
            res["leg_b_stamp_match"] = False
            msg = (
                f"{LBL} leg-b FLAG RE-INDEX: index is stamped with provider "
                f"'{stamped_provider}' but must use google/{GEMINI_EMBED_MODEL}. "
                f"Re-index with GOOGLE_API_KEY set."
            )
            res["errors"].append(msg)
            res["leg_b_detail"] = (
                f"stamped={stamped_provider}/{stamped_model}/{stamped_dim} "
                f"expected=google/{GEMINI_EMBED_MODEL}/{GEMINI_EMBED_DIMS}"
            )
            _err(msg)
        elif not model_ok or not dim_ok:
            res["needs_reindex"] = True
            res["leg_b_stamp_match"] = False
            msg = (
                f"{LBL} leg-b FLAG RE-INDEX: model or dim mismatch. "
                f"stamped model='{stamped_model}' dim='{stamped_dim}' "
                f"expected='{GEMINI_EMBED_MODEL}' dim='{GEMINI_EMBED_DIMS}'."
            )
            res["errors"].append(msg)
            res["leg_b_detail"] = (
                f"model_ok={model_ok} dim_ok={dim_ok} "
                f"stamped={stamped_model}/{stamped_dim}"
            )
            _err(msg)
        else:
            res["leg_b_stamp_match"] = True
            res["leg_b_detail"] = (
                f"stamped model='{stamped_model}' dim='{stamped_dim}' "
                f"matches {GEMINI_EMBED_MODEL}@{GEMINI_EMBED_DIMS}"
            )
            _ok(f"{LBL} leg-b stamp: {res['leg_b_detail']}")

    # ── Leg (c) ────────────────────────────────────────────────────────────────
    if generative_provider and _provider_is_ollama_cloud(generative_provider, openclaw_json):
        _info(
            f"{LBL} leg-c: generative=Ollama Cloud. "
            f"Confirming persona index uses a separate Google embedding call."
        )
        if stamp and (stamp.get("provider") or "").lower() in NEVER_EMBEDDING_PROVIDERS:
            res["leg_c_generative_not_embedding"] = False
            msg = (
                f"{LBL} leg-c FAIL: index stamped with Ollama provider — "
                f"Ollama Cloud CANNOT embed. Re-index with Google."
            )
            res["errors"].append(msg)
            _err(msg)
        else:
            _ok(f"{LBL} leg-c: no Ollama stamp on gemini-index — correct")
    else:
        _ok(f"{LBL} leg-c: generative provider not confused with embedding provider")

    # ── Leg (b) coverage: every declared persona must be in the index (WS14-a) ──
    _apply_persona_coverage(res, openclaw_root, LBL)

    # ── Overall ────────────────────────────────────────────────────────────────
    res["pass"] = (
        res["leg_a_provider_capable"]
        and res["leg_a_smoke"] is True
        and res["leg_b_stamp_match"] is not False
        and res["leg_c_generative_not_embedding"]
        and not res["needs_reindex"]
    )
    return res


def _canonical_sop_count(explicit: Optional[int] = None) -> Optional[int]:
    """Canonical `sops` population a fully-ingested box must hold.

    Read from the ONE committed pin, shared-utils/sop-library/
    SOP-LIBRARY-MANIFEST.json, so this health surface, ingest-sop-library.sh
    and update-skills.sh Step U6c can never disagree about the target.
    Returns None when the manifest is absent/unreadable -- in which case the
    coverage leg below reports UNKNOWN and does NOT invent a verdict.
    """
    if explicit is not None:
        return explicit
    try:
        mf = Path(__file__).resolve().parent / "sop-library" / "SOP-LIBRARY-MANIFEST.json"
        with open(mf) as fh:
            v = json.load(fh).get("canonical_sop_count")
        return int(v) if v else None
    except Exception:
        return None


def check_cc_sop_index(
    cc_dir: Path,
    openclaw_json: dict,
    generative_provider: Optional[str],
    expected_sop_count: Optional[int] = None,
) -> dict:
    """Check Index 3: CC SOP embeddings (mission-control.db).

    `expected_sop_count` overrides the manifest pin for the leg-d COVERAGE
    check. Pass it explicitly from tests that are exercising a different leg
    on a deliberately small fixture, so leg-d does not editorialise about a
    fixture size that is not what the test is about.
    """
    res = _make_index_result("cc_sop (mission-control.db)")
    LBL = "Index 3 (cc_sop)"

    google_key    = _get_api_key("GOOGLE_API_KEY", openclaw_json) or _get_api_key("GEMINI_API_KEY", openclaw_json)
    openai_key    = _get_api_key("OPENAI_API_KEY", openclaw_json)
    openrouter_key = _get_api_key("OPENROUTER_API_KEY", openclaw_json)

    capable_provider: Optional[str] = None
    local = _read_cc_local_marker(cc_dir, openclaw_json)
    if local:
        capable_provider = "ollama"  # explicit local opt-in beats any key present
    elif google_key:
        capable_provider = "google"
    elif openai_key:
        capable_provider = "openai"
    elif openrouter_key:
        capable_provider = "openrouter"

    # ── Leg (a) ────────────────────────────────────────────────────────────────
    if local:
        res["name"] = f"cc_sop (mission-control.db, local ollama {local[1]} @{local[2]})"
        _apply_local_smoke(res, LBL, local[1], local[2])
    elif not capable_provider:
        msg = (
            f"{LBL} leg-a FAIL: no embedding-capable key present. "
            f"Need GOOGLE_API_KEY/GEMINI_API_KEY, OPENAI_API_KEY, or OPENROUTER_API_KEY. "
            f"CC SOP embeddings will not work."
        )
        res["errors"].append(msg)
        _err(msg)
    else:
        res["leg_a_provider_capable"] = True
        _ok(f"{LBL} leg-a: capable provider='{capable_provider}' (key present)")
        smoke_ok, smoke_detail = _attempt_smoke_embed(capable_provider, openclaw_json)
        res["leg_a_smoke"] = smoke_ok
        if smoke_ok:
            _ok(f"{LBL} leg-a smoke: {smoke_detail}")
        else:
            msg = f"{LBL} leg-a FAIL smoke: {smoke_detail}"
            res["errors"].append(msg)
            _err(msg)

    # ── Leg (b) ────────────────────────────────────────────────────────────────
    stamp = _read_cc_sop_stamp(cc_dir, openclaw_json=openclaw_json)
    if stamp is None:
        res["leg_b_stamp_match"] = None
        res["leg_b_detail"] = "no CC SOP stamp on disk (DB not found or index not yet built)"
        _info(f"{LBL} leg-b: no stamp")
    else:
        stamped_provider = (stamp.get("provider") or "").lower().strip()
        stamped_model    = (stamp.get("model") or "").lower().strip()

        if stamped_provider in NEVER_EMBEDDING_PROVIDERS or (
            stamped_provider == "ollama" and _is_ollama_cloud(openclaw_json)
        ):
            res["needs_reindex"] = True
            res["leg_b_stamp_match"] = False
            msg = (
                f"{LBL} leg-b FLAG RE-INDEX: CC SOP index stamped with "
                f"'{stamped_provider}' — Ollama Cloud CANNOT embed. "
                f"Re-index with Google / OpenAI."
            )
            res["errors"].append(msg)
            res["leg_b_detail"] = f"stamped={stamped_provider}/{stamped_model}"
            _err(msg)
        elif capable_provider and stamped_provider and stamped_provider != capable_provider:
            res["needs_reindex"] = True
            res["leg_b_stamp_match"] = False
            msg = (
                f"{LBL} leg-b FLAG RE-INDEX: stamped provider='{stamped_provider}' "
                f"!= current capable provider='{capable_provider}'. "
                f"Re-index required."
            )
            res["errors"].append(msg)
            res["leg_b_detail"] = (
                f"stamped={stamped_provider}/{stamped_model} "
                f"vs current capable={capable_provider}"
            )
            _err(msg)
        else:
            res["leg_b_stamp_match"] = True
            res["leg_b_detail"] = (
                f"stamped={stamped_provider}/{stamped_model} (consistent with current capable provider)"
            )
            _ok(f"{LBL} leg-b stamp: {res['leg_b_detail']}")

    # ── Leg (b) RECONCILIATION (P4-03) ───────────────────────────────────────
    # Root cause: CC's migrations never create the embedding_meta/meta/settings
    # stamp table _read_cc_sop_stamp() looks for, so `stamp` above is ALWAYS
    # None on a real box — leg_b_stamp_match stayed None regardless of row
    # counts, and the overall `pass` gate (`leg_b_stamp_match is not False`)
    # treated None as a PASS. A brand-new box with a valid key and ZERO
    # embedded SOPs showed `pass` here while
    # 32-command-center-setup/scripts/heartbeat-embedding-probe.py correctly
    # screamed `dark` from the SAME box state — the exact two-surfaces-
    # disagree bug this closes. This block reads the REAL row counts (the
    # heartbeat probe's own ground truth) and OVERRIDES leg_b_stamp_match to
    # False whenever the box has SOP content loaded (`sops_total>0`) but zero
    # rows on the currently-capable provider's model — it never loosens an
    # already-False verdict from the stamp check above, only tightens a
    # None/True verdict the stamp check could not see.
    active_model_hint = None
    if capable_provider == "google":
        active_model_hint = GEMINI_EMBED_MODEL
    elif capable_provider == "openai":
        active_model_hint = OPENAI_EMBED_MODEL
    elif local:
        active_model_hint = local[1]
    counts = _read_cc_sop_row_counts(cc_dir, openclaw_json=openclaw_json, active_model=active_model_hint)
    if counts is not None:
        sops_total = counts["sops_total"]
        emb_total = counts["sop_embeddings_count"]
        active_count = counts["active_model_count"]
        if sops_total > 0 and emb_total == 0:
            res["needs_reindex"] = True
            res["leg_b_stamp_match"] = False
            msg = (
                f"{LBL} leg-b FAIL (row-count reconciliation): {sops_total} SOP(s) loaded in "
                f"`sops` but sop_embeddings is EMPTY (0 rows) — embeddings never ran. "
                f"This box previously reported a false PASS here (no stamp table to detect it); "
                f"the heartbeat probe's row-count gate agrees this is dark. Run the SOP-embeddings "
                f"provisioning step (P4-03 step 2) or the backfill for client-specific SOPs (step 3)."
            )
            res["errors"].append(msg)
            res["leg_b_detail"] = f"sops_total={sops_total} sop_embeddings_count=0 (db={counts['db_file']})"
            _err(msg)
        elif sops_total > 0 and emb_total > 0 and active_model_hint and active_count == 0:
            res["needs_reindex"] = True
            res["leg_b_stamp_match"] = False
            msg = (
                f"{LBL} leg-b FAIL (row-count reconciliation): {emb_total} sop_embeddings row(s) exist "
                f"but ZERO match the currently-capable model '{active_model_hint}' — semantic routing is "
                f"blind for the active provider even though rows are present. Re-index required."
            )
            res["errors"].append(msg)
            res["leg_b_detail"] = (
                f"sops_total={sops_total} sop_embeddings_count={emb_total} "
                f"active_model_count=0 (db={counts['db_file']})"
            )
            _err(msg)
        elif res["leg_b_stamp_match"] is None:
            # No legacy stamp AND no dark condition proven by row counts —
            # e.g. a fresh box with sops_total==0 (nothing to embed yet), or
            # rows present and covering the active model. Report informational
            # detail from the real counts instead of the uninformative
            # "no stamp on disk" default, but do NOT force a pass/fail verdict
            # the row counts don't support (sops_total==0 is legitimately "not
            # yet provisioned", not a failure).
            res["leg_b_detail"] = (
                f"row-count reconciliation: sops_total={sops_total} "
                f"sop_embeddings_count={emb_total} active_model_count={active_count} "
                f"(db={counts['db_file']}) — no dark condition detected"
            )
            _info(f"{LBL} leg-b (row-count): {res['leg_b_detail']}")

    # ── Leg (c) ────────────────────────────────────────────────────────────────
    if generative_provider and _provider_is_ollama_cloud(generative_provider, openclaw_json):
        if stamp and (stamp.get("provider") or "").lower() in NEVER_EMBEDDING_PROVIDERS:
            res["leg_c_generative_not_embedding"] = False
            msg = (
                f"{LBL} leg-c FAIL: CC SOP index is stamped with Ollama provider — "
                f"Ollama Cloud CANNOT embed. Re-index with Google / OpenAI."
            )
            res["errors"].append(msg)
            _err(msg)
        else:
            _ok(f"{LBL} leg-c: no Ollama stamp found on CC SOP index")
    else:
        _ok(f"{LBL} leg-c: generative provider not confused with embedding provider")

    # ── Leg (d): SOP CORPUS COVERAGE ──────────────────────────────────────────
    # THE BLIND SPOT THIS CLOSES. Every leg above checks INTERNAL CONSISTENCY --
    # "do the embeddings match the rows?" -- and a box whose `sops` table holds
    # nothing but the CC boot-seed demo fixture is perfectly self-consistent. So
    # a box carrying 24 rows where the canonical library is 2555 reported
    # `overall: pass` while its semantic SOP search covered 0.9% of the corpus.
    # That false-green is precisely what let the never-wired-into-the-updater
    # SOP ingestion survive unnoticed. Consistency is not coverage: this leg
    # compares the table against the canonical population it is SUPPOSED to hold.
    res["leg_d_sop_coverage"] = None
    res["leg_d_detail"] = "not evaluated"
    expected = _canonical_sop_count(expected_sop_count)
    if counts is None:
        res["leg_d_detail"] = "no CC SOP database on this box — coverage not applicable"
    elif expected is None:
        res["leg_d_detail"] = (
            "SOP-LIBRARY-MANIFEST.json unreadable — canonical population unknown, "
            "coverage NOT evaluated (no verdict invented)"
        )
        _info(f"{LBL} leg-d: {res['leg_d_detail']}")
    elif counts["sops_total"] == 0:
        # Genuinely not provisioned yet. Unchanged semantics from leg-b: a fresh
        # box with nothing loaded is not a failure.
        res["leg_d_detail"] = (
            f"sops_total=0 — box not provisioned yet (canonical {expected}); not a coverage failure"
        )
        _info(f"{LBL} leg-d: {res['leg_d_detail']}")
    elif counts["sops_total"] < expected:
        res["leg_d_sop_coverage"] = False
        pct = 100.0 * counts["sops_total"] / expected
        fixture = (
            " This is DEMO-FIXTURE-SIZED: consistent with a table holding only the CC "
            "autoSeedStarterSOPs boot seed, i.e. the SOP library was NEVER ingested here."
            if counts["sops_total"] <= 60
            else ""
        )
        msg = (
            f"{LBL} leg-d FAIL (SOP corpus coverage): the `sops` table holds "
            f"{counts['sops_total']} row(s) but the canonical SOP V2 library is {expected} — "
            f"semantic SOP search covers only {pct:.1f}% of the corpus.{fixture} "
            f"Every other leg here checks embeddings-vs-rows consistency and therefore CANNOT "
            f"see this: an under-populated table is self-consistent and used to report "
            f"`overall: pass`. Remedy: run a fleet update (update-skills.sh Step U6c ingests "
            f"the library and FAILS LOUD if it cannot), or run "
            f"32-command-center-setup/scripts/ingest-sop-library.sh <client-slug> directly. "
            f"NOTE: ingestion loads CONTENT ONLY and costs nothing — embedding the ingested "
            f"rows is a SEPARATE, explicit operator action billed to the CLIENT's own key."
        )
        res["errors"].append(msg)
        res["leg_d_detail"] = (
            f"sops_total={counts['sops_total']} canonical={expected} coverage={pct:.1f}% "
            f"(db={counts['db_file']})"
        )
        _err(msg)
    else:
        res["leg_d_sop_coverage"] = True
        res["leg_d_detail"] = (
            f"sops_total={counts['sops_total']} >= canonical {expected} — SOP corpus fully populated"
        )
        _ok(f"{LBL} leg-d: {res['leg_d_detail']}")

    # ── Overall ────────────────────────────────────────────────────────────────
    res["pass"] = (
        res["leg_a_provider_capable"]
        and res["leg_a_smoke"] is True
        and res["leg_b_stamp_match"] is not False
        and res["leg_c_generative_not_embedding"]
        and res["leg_d_sop_coverage"] is not False
        and not res["needs_reindex"]
    )
    return res


# ─────────────────────────────────────────────────────────────────────────────
# Top-level orchestrator
# ─────────────────────────────────────────────────────────────────────────────

def run_embedding_health(
    openclaw_root: Path,
    openclaw_json: dict,
    cc_dir: Optional[Path],
) -> dict:
    """
    Run the full B.6 embedding-health check for all three indexes.
    Called by fleet_refresh_runner.step_embedding_health() and standalone CLI.
    Returns the canonical result dict.
    """
    _info("=" * 60)
    _info("B.6 Embedding-Health Check — all three indexes, three legs each")
    _info("=" * 60)

    # Resolve the generative provider for leg-c checks
    generative_raw = (
        openclaw_json
        .get("agents", {})
        .get("defaults", {})
        .get("model", {})
    )
    if isinstance(generative_raw, dict):
        generative_provider: Optional[str] = generative_raw.get("primary", "")
    else:
        generative_provider = str(generative_raw) if generative_raw else ""

    if isinstance(generative_provider, str) and "/" in generative_provider:
        generative_provider = generative_provider.split("/")[0]

    if _is_ollama_cloud(openclaw_json):
        _warn(
            "OLLAMA CLOUD BOX DETECTED: this box's Ollama baseUrl is https://ollama.com. "
            "Ollama Cloud serves generative models ONLY — it CANNOT embed. "
            "All three indexes require a separate embedding key (Google / OpenAI / OpenRouter)."
        )

    # ── Index 1: memory search ─────────────────────────────────────────────────
    _info("--- Index 1: OpenClaw memory search ---")
    mem_result = check_memory_search_index(openclaw_root, openclaw_json, generative_provider)

    # ── Index 2: persona gemini-index ─────────────────────────────────────────
    _info("--- Index 2: Persona gemini-index ---")
    gemini_result = check_persona_gemini_index(openclaw_root, openclaw_json, generative_provider)

    # ── Index 3: CC SOP embeddings ─────────────────────────────────────────────
    _info("--- Index 3: CC SOP embeddings ---")
    cc_sop_result = check_cc_sop_index(
        cc_dir if cc_dir is not None else Path("/nonexistent"),
        openclaw_json,
        generative_provider,
    )

    # ── PRD 2.6: memorySearch fallback ────────────────────────────────────────
    _info("--- PRD 2.6 memorySearch fallback check ---")
    fallback_val = _resolve_memory_search_fallback(openclaw_json)
    fallback_ok  = bool(fallback_val and str(fallback_val).strip())
    if fallback_ok:
        _ok(f"memorySearch fallback present: '{fallback_val}'")
    else:
        _warn(
            "memorySearch fallback (PRD 2.6) is missing or empty. "
            "Set memory.search.fallback in openclaw.json "
            "(e.g. 'openai' or 'google')."
        )

    # ── Aggregate ──────────────────────────────────────────────────────────────
    all_errors   = mem_result["errors"] + gemini_result["errors"] + cc_sop_result["errors"]
    all_warnings = mem_result["warnings"] + gemini_result["warnings"] + cc_sop_result["warnings"]

    if not fallback_ok:
        all_warnings.append(
            "memorySearch fallback (PRD 2.6) missing or empty — "
            "set memory.search.fallback in openclaw.json"
        )

    needs_reindex_any = (
        mem_result["needs_reindex"]
        or gemini_result["needs_reindex"]
        or cc_sop_result["needs_reindex"]
    )
    all_pass = mem_result["pass"] and gemini_result["pass"] and cc_sop_result["pass"]

    if all_pass and fallback_ok and not needs_reindex_any:
        overall = "pass"
        _ok("B.6 overall: PASS — all three indexes healthy, fallback configured")
    elif all_errors:
        overall = "fail"
        _err(f"B.6 overall: FAIL — {len(all_errors)} error(s) across {sum(1 for r in [mem_result, gemini_result, cc_sop_result] if r['errors'])} index(es)")
        for e in all_errors:
            _err(f"  {e}")
    else:
        overall = "warn"
        _warn(f"B.6 overall: WARN — {len(all_warnings)} warning(s), no hard failures")

    return {
        "overall":             overall,
        "indexes": {
            "memory_search":   mem_result,
            "persona_gemini":  gemini_result,
            "cc_sop":          cc_sop_result,
        },
        "memory_fallback_ok":  fallback_ok,
        "memory_fallback_val": fallback_val,
        "errors":              all_errors,
        "warnings":            all_warnings,
        "notes": [
            "Ollama Cloud (ollama.com) NEVER serves embeddings — hard rule B.6.",
            "leg_b_stamp_match=null means the index has not been built yet "
            "(acceptable on a fresh box — build the index to get a stamp).",
            "needs_reindex=true means the index was built with a different provider; "
            "the existing vectors are stale and MUST be rebuilt.",
            "PRD 2.6: memory.search.fallback must be set to a "
            "non-empty string (e.g. 'openai' or 'google').",
            "N32: a model-provider change is NOT complete until embedding-health passes on this box.",
        ],
    }


def load_openclaw_json(openclaw_root: Path) -> dict:
    """Load openclaw.json from the openclaw root. Returns {} on failure."""
    for candidate in [
        openclaw_root / "openclaw.json",
        openclaw_root.parent / "openclaw.json",
    ]:
        if candidate.is_file():
            try:
                return json.loads(candidate.read_text())
            except Exception:
                pass
    return {}


# ─────────────────────────────────────────────────────────────────────────────
# CLI entry point — standalone use and fixture tests
# ─────────────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "embedding_health.py — PRD B.6 per-box embedding health check.\n"
            "Checks all three embedding indexes (memory, persona, CC SOP) "
            "across three legs each (provider capable + smoke + stamp match)."
        )
    )
    parser.add_argument(
        "--openclaw-root", default="",
        help="Path to .openclaw root dir (auto-detected from /data/.openclaw or ~/.openclaw if omitted)",
    )
    parser.add_argument(
        "--cc-dir", default="",
        help="Path to Command Center install dir (auto-detected if omitted)",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Print result JSON to stdout in addition to diagnostic logs on stderr",
    )
    args = parser.parse_args()

    # Resolve openclaw root
    if args.openclaw_root:
        openclaw_root = Path(args.openclaw_root).resolve()
    else:
        candidates = [Path("/data/.openclaw"), Path.home() / ".openclaw"]
        openclaw_root = next((c for c in candidates if c.is_dir()), candidates[-1])

    openclaw_json = load_openclaw_json(openclaw_root)

    # Resolve CC dir
    cc_dir: Optional[Path] = Path(args.cc_dir).resolve() if args.cc_dir else None
    if cc_dir is None:
        for cand in [
            Path("/data/projects/command-center"),
            Path.home() / "projects" / "command-center",
        ]:
            if cand.is_dir():
                cc_dir = cand
                break

    result = run_embedding_health(openclaw_root, openclaw_json, cc_dir)

    if args.json:
        print(json.dumps(result, indent=2))

    sys.exit(0 if result["overall"] != "fail" else 1)


if __name__ == "__main__":
    main()

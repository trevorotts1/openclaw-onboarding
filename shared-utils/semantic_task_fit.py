"""
semantic_task_fit.py — Layer 5 (Task Fit) scoring for persona-selector.

Replaces the v10.7.0 text-length heuristic (`0.7 + min(len(task_text)/1000, 0.2)`)
with real semantic similarity between the task description and the persona's
blueprint, using the Gemini Embedding 2 index built by Skill 22.

The 2026-05-20 v2.0 audit (Phase 16 PM1 / Phase 17 IT3) flagged the
text-length fallback as a critical gap — short tasks scored 0.75, long
tasks scored 0.95, regardless of whether the persona had anything to do
with the task. This module fixes that.

Three-step resolution chain:
  1. Gemini Embedding 2 semantic similarity (best — requires
     gemini-index.sqlite populated + GOOGLE_API_KEY available). On a LOCAL-mode
     box (index re-embedded with `embedding_engine.py --reembed-local`, rows
     stamped provider='ollama') the task is embedded with the box's own Ollama
     model instead. If that Ollama is DOWN, the task is embedded with Gemini on
     the box's OWN key and scored against the separate Gemini fallback copy
     (gemini-fallback-index.sqlite, provisioned by Skill 76) — never against the
     local rows; no key / no copy / any Gemini failure -> keyword (step 2).
  2. Keyword overlap between task and persona name/id/tags (fallback when
     no embedding infra — better than text length, not as good as semantic)
  3. Neutral 0.6 (last resort when neither works) — explicit so the score
     surfaces "we had no signal" rather than masquerading as confident

Module-level task-embedding cache: same task scored against N personas
embeds the task ONCE.
"""
import os
import re
import sqlite3
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path

# F2.4: LRU-bounded module-level task-embedding cache. Same task scored against N
# personas embeds the task ONCE (the whole point of G13 — shared with
# semantic_persona_ids()). Left unbounded it grew one entry per unique task text
# for the process lifetime: harmless for the CLI (process-per-selection) but a
# slow leak if this module is ever imported into a long-lived server. Bound it to
# _TASK_EMBED_CACHE_MAX most-recently-used entries (default 256, override via
# SEMANTIC_TASK_FIT_CACHE_MAX). Access goes through _task_cache_get/_task_cache_put
# so both read sites stay MRU-ordered and eviction is O(1) from the oldest end.
_TASK_EMBED_CACHE_MAX = max(1, int(os.environ.get("SEMANTIC_TASK_FIT_CACHE_MAX", "256")))
_TASK_EMBED_CACHE: "OrderedDict[tuple, object]" = OrderedDict()

# D-07 (persona-selector funnel timings): how many embed CALLS this process has
# made. Incremented where a vector is actually requested (a cache hit does not
# count), reset by the selector at the start of each selection.
EMBED_STATS = {"embed_calls": 0}


def reset_embed_stats() -> None:
    with _TASK_EMBED_LOCK:
        EMBED_STATS["embed_calls"] = 0
_GENAI_AVAILABLE = None  # tri-state: None=unknown, True=imported, False=failed

# EMBED-FAIL-CACHE: process-local latch. True once an embed call has failed
# for a reason that will not resolve itself by simply retrying within this
# process (quota/billing exhaustion, auth rejection). semantic_task_fit() is
# called ONCE PER CANDIDATE PERSONA in the same selection loop (8-15 calls
# for one selection) — the task-embedding cache above only ever records a
# SUCCESS, so a quota/billing failure on candidate #1 was previously
# re-attempted, identically, on every remaining candidate: one wasted API
# call amplified into 8-15. This flag is checked before every subsequent
# _embed_text() call so the FIRST such failure short-circuits the rest of
# the loop straight to the existing keyword-overlap fallback.
#
# Process-local by design (no on-disk state): the selector is a short-lived
# spawned process, so there is nothing to persist and nothing to expire —
# the next invocation starts with a clean flag. A genuinely transient
# failure (network blip, 500, timeout) does NOT set this, since those can
# clear between one candidate and the next; see _is_permanent_embedding_failure().
_EMBEDDING_UNAVAILABLE = False
_EMBEDDING_UNAVAILABLE_REASON = ""

# LOCAL-MODE FALLBACK latches (process-local, like the one above; the next
# process retries local Ollama first). _LOCAL_DOWN: this process's Ollama embed
# failed, so the rest of the selection goes to the Gemini fallback copy instead
# of re-hitting a dead Ollama per candidate. _GEMINI_FB_DOWN: that Gemini
# attempt failed too (any error/timeout), so the rest goes to keyword.
# A long-lived process must not stay on PAID Gemini after Ollama recovers: once
# _LOCAL_RETRY_SECS have passed since the failure, the next embed re-probes local
# (and clears the Gemini latch); a still-dead Ollama just re-latches.
_LOCAL_RETRY_SECS = float(os.environ.get("SEMANTIC_TASK_FIT_LOCAL_RETRY_SECS", "60"))
_LOCAL_DOWN_AT = 0.0
_LOCAL_DOWN = False
_LOCAL_DOWN_MSG = ""   # printed ONCE, with the fallback outcome, by _embed_task_in_space
_GEMINI_FB_DOWN = False


def _is_permanent_embedding_failure(exc: Exception) -> bool:
    """
    Classify an embed-call exception as permanent-ish (latch embeddings off
    for the rest of this process) vs genuinely transient (worth retrying on
    the very next call).

    Permanent-ish:
      - credential/auth rejection (401/403/API key/permission/unauthenticated)
        — delegates to embedding_engine.is_credential_error() so query-time
        (here) and index-time credential failures are classified from ONE
        place, per that function's own contract.
      - quota / billing exhaustion (429, RESOURCE_EXHAUSTED, "prepayment
        credits are depleted") — a billing wall does not clear itself
        mid-process; every remaining candidate in this selection would hit
        the identical doomed call.

    Transient (must NOT latch):
      - network blips, 5xx, generic timeouts. These can clear between one
        candidate and the next, so permanently disabling embeddings for the
        rest of the process on one blip would be its own regression.
    """
    try:
        import sys as _sys, os as _os
        _su = _os.path.dirname(__file__)
        if _su not in _sys.path:
            _sys.path.insert(0, _su)
        from embedding_engine import is_credential_error
        if is_credential_error(exc):
            return True
    except Exception:
        pass
    msg = str(exc).lower()
    return ("429" in msg or "quota" in msg or "resource_exhausted" in msg
            or "prepayment" in msg or "credits are depleted" in msg
            or "insufficient_quota" in msg)


def _task_cache_get(key):
    """MRU read: return the cached vector for `key` (or None), marking it recent."""
    val = _TASK_EMBED_CACHE.get(key)
    if val is not None:
        _TASK_EMBED_CACHE.move_to_end(key)
    return val


def _task_cache_put(key, val):
    """MRU write with LRU eviction: insert/refresh `key`, drop oldest past the cap."""
    _TASK_EMBED_CACHE[key] = val
    _TASK_EMBED_CACHE.move_to_end(key)
    while len(_TASK_EMBED_CACHE) > _TASK_EMBED_CACHE_MAX:
        _TASK_EMBED_CACHE.popitem(last=False)


# CONCURRENCY. persona-selector-v2.score_personas() scores the finalists on a
# ThreadPoolExecutor, and every one of those threads asks for the embedding of
# the SAME task text. Unlocked, they all miss the cache at once and each fires
# its own Gemini embed call -- N paid API calls where the G13 contract says
# exactly ONE per selection -- and the unsynchronised OrderedDict could also
# have _task_cache_get's move_to_end() race an eviction's popitem() into a
# KeyError. One lock closes both: the first thread embeds, the rest block and
# then read its result out of the cache.
# CEILING: ONE global lock, so two DIFFERENT task texts would serialise their
# embeds. A selection only ever has one, so the ceiling is unreachable here;
# key it per cache_key if a caller ever embeds several texts concurrently.
_TASK_EMBED_LOCK = threading.Lock()


def _task_embed(task_text: str, api_key: str, local_model: str = None, timeout_ms: int = None):
    """The task's embedding, computed at most ONCE per process. Thread-safe.

    Sole entry point to _TASK_EMBED_CACHE for both semantic_task_fit() and
    semantic_persona_ids(), so the shared-embedding contract holds whether the
    callers are sequential or concurrent. Returns None when the embed fails
    (callers fall through to keyword overlap, unchanged). `local_model` set =
    local-mode box: embed with that Ollama model (own cache key), never Gemini.
    """
    key = ("task", task_text) if not local_model else ("task", task_text, "ollama", local_model)
    with _TASK_EMBED_LOCK:
        vec = _task_cache_get(key)
        if vec is None:
            # D-07: a real embed CALL, not a cache hit. Counted under the same
            # non-reentrant lock _count_embed would take, so inline.
            EMBED_STATS["embed_calls"] = EMBED_STATS.get("embed_calls", 0) + 1
            vec = (_embed_text_local(task_text, local_model) if local_model
                   else _embed_text(task_text, api_key, timeout_ms))
            if vec is not None:
                _task_cache_put(key, vec)
        return vec

# G13: number of persona blueprint chunks to AVERAGE into the persona's
# representative vector (was LIMIT 1 — whichever chunk sqlite returned first).
# Averaging a handful of chunks gives a stable, whole-blueprint centroid so the
# Layer-5 cosine reflects the persona as a whole, not one arbitrary fragment.
# Bounded so a huge blueprint can't pull unbounded rows per persona.
_PERSONA_TOPK_CHUNKS = max(1, int(os.environ.get("SEMANTIC_TASK_FIT_TOPK", "8")))


def _try_import_genai():
    global _GENAI_AVAILABLE
    if _GENAI_AVAILABLE is not None:
        return _GENAI_AVAILABLE
    try:
        from google import genai  # noqa: F401
        from google.genai import types  # noqa: F401
        import numpy as np  # noqa: F401
        _GENAI_AVAILABLE = True
    except ImportError:
        _GENAI_AVAILABLE = False
    return _GENAI_AVAILABLE


def _gemini_index_path(paths: dict) -> Path:
    """Return the path to the Gemini index DB. Skill 22 writes it here."""
    workspace = paths.get("workspace")
    if workspace:
        candidate = Path(workspace) / "data" / "coaching-personas" / "gemini-index.sqlite"
        if candidate.exists():
            return candidate
    return paths.get("gemini_index", Path(""))

# ── REP-032 / A32: stale-index gate ───────────────────────────────────────────
# The identity gate (decision_engine/retrieval/cache_identity.py) can only see
# what an index DECLARES. An index built from an older persona set, read after
# the set moved on, declares the identical space and used to be scored as if
# current (probe case 6b). The freshness check below compares the index's own
# build stamp against the live persona set; a stale index yields the truthful
# lexical fallback instead of a silent semantic answer. Fail-open: no stamp,
# unreadable stamp or absent module all keep the previous behaviour.
try:
    import importlib.util as _ilu_r032

    def _load_retrieval_guard():
        _ret = Path(__file__).resolve().parent / "decision_engine" / "retrieval"
        _f = _ret / "guarded_retrieval.py"
        if not _f.is_file():
            return None
        _spec = _ilu_r032.spec_from_file_location("rep032_guarded_retrieval", _f)
        _mod = _ilu_r032.module_from_spec(_spec)
        sys.modules["rep032_guarded_retrieval"] = _mod
        _spec.loader.exec_module(_mod)
        return _mod

    _GUARDED_RETRIEVAL = _load_retrieval_guard()
except Exception:  # pragma: no cover — additive guard, never blocks selection
    _GUARDED_RETRIEVAL = None

def _persona_index_dir(paths: dict):
    """Directory holding the index DB and the box's persona-set stamps."""
    workspace = paths.get("workspace")
    if workspace:
        return Path(workspace) / "data" / "coaching-personas"
    db = paths.get("gemini_index")
    return Path(db).parent if db else None

def _index_servable(paths: dict) -> "tuple[bool, str]":
    """(servable, reason) for the persona index under ``paths``.

    False only when the index build stamp disagrees with the live persona set;
    absent module/stamp/error all return True with a note, never a refusal.
    """
    if _GUARDED_RETRIEVAL is None:
        return True, "freshness guard module absent"
    d = _persona_index_dir(paths)
    if d is None:
        return True, "no index dir resolvable"
    v = _GUARDED_RETRIEVAL.check_index_freshness(d, d / "persona-categories.json")
    return (v.servable, v.reason)


def _get_google_api_key(paths: dict) -> str:
    """Resolve GOOGLE_API_KEY from env, openclaw.json, or secrets/.env."""
    key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")
    if key:
        return key
    secrets_path = (paths.get("secrets", Path("")) / ".env") if paths.get("secrets") else None
    if secrets_path and secrets_path.exists():
        try:
            for line in secrets_path.read_text(encoding="utf-8").splitlines():
                if line.startswith("GOOGLE_API_KEY=") or line.startswith("GEMINI_API_KEY="):
                    return line.split("=", 1)[1].strip('"\' ')
        except OSError:
            pass
    # openclaw.json env block
    for ocj in [Path.home() / ".openclaw" / "openclaw.json",
                Path("/data/.openclaw/openclaw.json")]:
        if ocj.exists():
            try:
                import json
                data = json.loads(ocj.read_text(encoding="utf-8"))
                env = data.get("env", {})
                for k in ("GOOGLE_API_KEY", "GEMINI_API_KEY"):
                    if env.get(k):
                        return env[k]
            except (OSError, ValueError):
                continue
    return ""


def _embed_text(text: str, api_key: str, timeout_ms: int = None):
    """Embed text via Gemini Embedding 2 (GA). Returns numpy array or None.

    Imports GEMINI_MODEL and GEMINI_OUTPUT_DIM from the canonical
    shared-utils/embedding_engine.py so the model slug is never duplicated.
    Any future GA model bump in embedding_engine.py propagates here automatically.
    """
    try:
        from google import genai
        from google.genai import types
        import numpy as np
        import sys as _sys, os as _os
        _su = _os.path.dirname(__file__)
        if _su not in _sys.path:
            _sys.path.insert(0, _su)
        from embedding_engine import GEMINI_MODEL as _GEMINI_MODEL
        from embedding_engine import GEMINI_OUTPUT_DIM as _OUT_DIM
        # client_args: the key never follows a redirect (shared-utils/README.md, safe_http.py)
        client = genai.Client(
            api_key=api_key,
            http_options={"timeout": timeout_ms or None, "client_args": {"follow_redirects": False}})
        response = client.models.embed_content(
            model=_GEMINI_MODEL,
            contents=text,
            config=types.EmbedContentConfig(
                task_type="RETRIEVAL_QUERY",
                output_dimensionality=_OUT_DIM),
        )
        return np.array(response.embeddings[0].values, dtype="float32")
    except Exception as e:
        print(f"[semantic_task_fit] embed failed: {e}", file=sys.stderr)
        if _is_permanent_embedding_failure(e):
            global _EMBEDDING_UNAVAILABLE, _EMBEDDING_UNAVAILABLE_REASON
            _EMBEDDING_UNAVAILABLE = True
            _EMBEDDING_UNAVAILABLE_REASON = str(e)[:200]
            print(
                "[semantic_task_fit] embedding marked UNAVAILABLE for the rest of "
                "this process (quota/billing/auth exhaustion) — remaining "
                "candidates in this selection fall back to keyword overlap.",
                file=sys.stderr,
            )
        return None


def _engine():
    """shared-utils/embedding_engine (the one owner of the local Ollama helper)."""
    _su = os.path.dirname(__file__)
    if _su not in sys.path:
        sys.path.insert(0, _su)
    import embedding_engine
    return embedding_engine


def _latch_unavailable(reason: str, message: str) -> None:
    global _EMBEDDING_UNAVAILABLE, _EMBEDDING_UNAVAILABLE_REASON
    _EMBEDDING_UNAVAILABLE = True
    _EMBEDDING_UNAVAILABLE_REASON = reason[:200]
    print(message, file=sys.stderr)


# LOCAL MODE (explicit per-box opt-in). A box is local when its persona index
# was re-embedded with `embedding_engine.py --reembed-local`, which stamps every
# row provider='ollama'. That is the SAME detection search() uses
# (get_db_index_provider); a Gemini box never carries such rows, so it never
# enters the local path. Cached per (path, mtime) so the 8-15 candidate calls of
# one selection read the index stamp once.
# ponytail: mtime of the main DB file only; a WAL-only write is seen after the
# next checkpoint (a re-embed ends with a verify that reads the DB).
_LOCAL_MODE_CACHE: dict = {}


def _local_index_model(db_path):
    """The persona index's ollama model when the box is in local mode.

    Returns the stamped model (index entirely on one ollama model), '' when the
    index is local but mixed (partial --reembed-local: keyword, exactly like
    search()), or None when the index is not local (Gemini path, unchanged).
    """
    p = str(db_path)
    if not p or not os.path.isfile(p):
        return None
    try:
        ck = (p, os.stat(p).st_mtime_ns)
        if ck in _LOCAL_MODE_CACHE:
            return _LOCAL_MODE_CACHE[ck]
        info = _engine().get_db_index_provider(p)
        if info is not None:
            out = info[1] if info[0] == "ollama" else None
        else:
            conn = sqlite3.connect(p, timeout=10.0)
            try:
                hit = conn.execute(
                    "SELECT 1 FROM embeddings WHERE provider = 'ollama' LIMIT 1").fetchone()
            finally:
                conn.close()
            out = "" if hit else None
        _LOCAL_MODE_CACHE[ck] = out
        return out
    except Exception:
        return None


def _local_ready(local_model: str) -> bool:
    """May this local-mode box embed now? '' (mixed index) latches keyword once."""
    if _EMBEDDING_UNAVAILABLE:
        return False
    if not local_model:
        _latch_unavailable(
            "mixed-model local index",
            "[semantic_task_fit] local persona index is mixed-model (partial "
            "--reembed-local) — using keyword overlap; finish "
            "`embedding_engine.py --reembed-local`.")
        return False
    return True


def _embed_text_local(text: str, model: str):
    """Embed a task (query) with the box's local Ollama via embedding_engine's
    _ollama_embed (embeddinggemma query prefix, EMBED-3 dim gate). Any failure
    latches _LOCAL_DOWN for the rest of the process with ONE log line; the
    caller (_embed_task_in_space) then tries the Gemini fallback copy."""
    global _LOCAL_DOWN, _LOCAL_DOWN_MSG, _LOCAL_DOWN_AT
    try:
        ee = _engine()
        return ee._ollama_embed(ee.OLLAMA_EMBED_URL, model, text, kind="query")
    except Exception as e:
        try:
            url = _engine().OLLAMA_EMBED_URL
        except Exception:
            url = "?"
        _LOCAL_DOWN = True
        _LOCAL_DOWN_AT = time.monotonic()
        _LOCAL_DOWN_MSG = (f"[semantic_task_fit] local Ollama embed failed ({e}) — "
                           f"is Ollama running with {model} at {url}?")
        return None


def _gemini_fallback_index(db_path):
    """The box's Gemini fallback copy next to the live index, or None unless it
    is a servable single-model (gemini, GEMINI_MODEL) index."""
    try:
        ee = _engine()
        fb = Path(ee.gemini_fallback_index_path(str(db_path)))
        if fb.is_file() and ee.get_db_index_provider(str(fb)) == ("gemini", ee.GEMINI_MODEL):
            return fb
    except Exception:
        pass
    return None


def _embed_task_in_space(task_text, paths, db_path, local_model, api_key):
    """Embed the task in the vector space of the index it will be compared with.

    Returns (task_vec, db_path, local_model); task_vec None -> caller uses
    keyword. Local mode: Ollama against the live local index; once Ollama has
    failed in this process, Gemini (the box's OWN key) against the Gemini
    fallback copy. A Gemini vector is never compared with local rows, nor a
    local vector with the fallback copy: the returned db_path/local_model always
    match the vector. Gemini box (local_model None): unchanged.
    """
    global _GEMINI_FB_DOWN, _LOCAL_DOWN_MSG, _LOCAL_DOWN
    if not local_model:
        return _task_embed(task_text, api_key, None), db_path, None
    if _LOCAL_DOWN and time.monotonic() - _LOCAL_DOWN_AT >= _LOCAL_RETRY_SECS:
        _LOCAL_DOWN = _GEMINI_FB_DOWN = False  # cooldown over: re-probe free local Ollama
    if not _LOCAL_DOWN:
        vec = _task_embed(task_text, None, local_model)
        if vec is not None or not _LOCAL_DOWN:
            return vec, db_path, local_model
    # Ollama is down -> Gemini fallback copy on the box's own key. ONE log line
    # for the whole process says what happens next.
    fb = _gemini_fallback_index(db_path)
    key = _get_google_api_key(paths) or _engine().fallback_google_key()  # fallback path only
    ready = fb and key and _try_import_genai() and not (_GEMINI_FB_DOWN or _EMBEDDING_UNAVAILABLE)
    if _LOCAL_DOWN_MSG:
        print(_LOCAL_DOWN_MSG + (
            " Using Gemini on this box's own key against the Gemini fallback "
            "copy for the rest of this process." if ready else
            " No usable Gemini fallback (copy, own Google key or SDK missing) "
            "— keyword overlap for the rest of this process."), file=sys.stderr)
        _LOCAL_DOWN_MSG = ""
    if not ready:
        _GEMINI_FB_DOWN = True
        return None, db_path, local_model
    vec = _task_embed(task_text, key, None, timeout_ms=30000)  # a hung Gemini must not stall selection
    if vec is None:
        _GEMINI_FB_DOWN = True
        print("[semantic_task_fit] Gemini fallback embed failed — keyword overlap "
              "for the rest of this process.", file=sys.stderr)
        return None, db_path, local_model
    return vec, fb, None


def _cosine(v1, v2) -> float:
    """Cosine similarity. Returns float in [-1, 1]."""
    try:
        import numpy as np
        n1 = np.linalg.norm(v1)
        n2 = np.linalg.norm(v2)
        if n1 == 0 or n2 == 0:
            return 0.0
        return float(np.dot(v1, v2) / (n1 * n2))
    except ImportError:
        return 0.0


def _vector_usable(vec) -> "tuple[bool, str]":
    """A32: is a stored persona vector real? Returns ``(ok, reason)``.

    The dimension guard elsewhere only compares SHAPES, so a NaN row and a
    zero-norm row both sailed through and produced a score labelled
    ``gemini_embedding`` with ``cos=nan`` / ``cos=0.000`` — a result that
    claimed a path which could not have produced a real answer. Reject them
    here and let the caller fall back truthfully. Accepts numpy arrays and
    plain sequences (numpy scalars are not instances of ``float``).
    """
    import math
    try:
        vals = [float(v) for v in vec]
    except (TypeError, ValueError):
        return False, "vector is not numeric"
    if not vals:
        return False, "vector is empty"
    norm_sq = 0.0
    for i, f in enumerate(vals):
        if not math.isfinite(f):
            return False, f"vector[{i}] is non-finite ({f!r}; corrupt row)"
        norm_sq += f * f
    if norm_sq == 0.0:
        return False, "zero-norm vector (no direction; cosine undefined)"
    return True, "ok"

def _current_gemini_model() -> str:
    """Model authority = shared-utils/embedding_engine.GEMINI_MODEL."""
    try:
        import sys as _sys, os as _os
        _su = _os.path.dirname(__file__)
        if _su not in _sys.path:
            _sys.path.insert(0, _su)
        from embedding_engine import GEMINI_MODEL as _M
        return _M
    except Exception:
        return "gemini-embedding-2"


def _provider_filter_sql(cur, local_model: str = None) -> str:
    """
    EMBED-7: exclude rows whose provider/model metadata is DEFINITELY not the
    current gemini model (e.g. provider='fake' plumbing rows, retired preview
    slugs, openai rows) from the selector's cosine pool. search() in
    embedding_engine already refuses these; this closes the same hole on the
    in-process selector path, which previously cosine-scored ANY row that
    happened to match the query dimension. Legacy rows with NULL/'' provider
    are still allowed (pre-PRD-1.8 indexes carry no metadata); the dimension
    guard remains the backstop for those.
    Returns '' when the index has no provider/model columns.
    """
    try:
        cur.execute("PRAGMA table_info(embeddings)")
        cols = {r[1] for r in cur.fetchall()}
    except sqlite3.Error:
        return ""
    if not {"provider", "model"} <= cols:
        return ""
    if local_model:
        # Local mode: only rows on the index's own ollama model (never cross-model).
        lm = local_model.replace("'", "''")
        return f" AND provider = 'ollama' AND model = '{lm}'"
    model = _current_gemini_model().replace("'", "''")
    return (" AND (provider IS NULL OR provider = '' "
            f"OR (provider = 'gemini' AND model = '{model}'))")


def _persona_embedding_from_index(persona_id: str, db_path: Path, top_k: int = None,
                                  local_model: str = None):
    """Pull the persona's representative embedding from gemini-index.sqlite.

    G13 fix: AVERAGE up to `top_k` chunk vectors for the persona instead of the
    old `LIMIT 1` (which returned whichever single chunk sqlite happened to order
    first — usually the cover/intro, not the methodology). The mean of the first
    `top_k` chunks (ordered by chunk_index for determinism) is a stable centroid
    of the whole blueprint, so the Layer-5 cosine reflects the persona overall.

    Robust to ragged/mixed-dimension legacy rows: keeps only the vectors whose
    dimension matches the modal dimension so np.mean never raises. Returns the
    averaged float32 vector, or None when the persona has no usable rows.
    """
    if not db_path.exists():
        return None
    if top_k is None:
        top_k = _PERSONA_TOPK_CHUNKS
    try:
        import numpy as np
        conn = sqlite3.connect(str(db_path), timeout=10.0)
        cur = conn.cursor()
        # The indexer keys by file_path; persona blueprint files include persona_id.
        # Order by chunk_index so the averaged set is deterministic across calls.
        cur.execute(
            "SELECT vector FROM embeddings WHERE file_path LIKE ? "
            + _provider_filter_sql(cur, local_model) +
            " ORDER BY chunk_index ASC LIMIT ?",
            (f"%{persona_id}%", int(top_k)),
        )
        rows = cur.fetchall()
        conn.close()
        if not rows:
            return None
        vecs = []
        for r in rows:
            if not r or r[0] is None:
                continue
            try:
                vecs.append(np.frombuffer(r[0], dtype="float32"))
            except Exception:
                continue
        if not vecs:
            return None
        # Guard against mixed-dim rows (e.g. legacy openai 1536 next to gemini
        # 3072): keep only the modal dimension before averaging.
        from collections import Counter
        modal_dim = Counter(v.shape[0] for v in vecs).most_common(1)[0][0]
        vecs = [v for v in vecs if v.shape[0] == modal_dim]
        if not vecs:
            return None
        if len(vecs) == 1:
            return vecs[0]
        return np.mean(np.stack(vecs), axis=0).astype("float32")
    except sqlite3.Error:
        return None


def _keyword_overlap_score(persona_id: str, task_text: str, persona_summary: str = "") -> float:
    """
    Fallback: keyword overlap between task text and persona name/id/blueprint.
    Returns 0.5–0.85 based on overlap density. Always strictly better than
    "no signal" because we're at least looking at content correlation.
    """
    stop = {"the", "and", "of", "or", "a", "an", "to", "in", "on", "for",
            "is", "are", "be", "with", "by", "as", "at", "from", "this", "that"}
    persona_tokens = set(
        t for t in re.split(r"[\W_]+", persona_id.lower() + " " + persona_summary.lower())
        if t and t not in stop and len(t) >= 3
    )
    task_tokens = set(
        t for t in re.split(r"[\W_]+", task_text.lower())
        if t and t not in stop and len(t) >= 3
    )
    if not persona_tokens or not task_tokens:
        return 0.6
    overlap = len(persona_tokens & task_tokens)
    # Density: overlap relative to the smaller of the two token sets
    denom = max(1, min(len(persona_tokens), len(task_tokens)))
    density = overlap / denom
    # Map density (typically 0.0-0.4) into [0.55, 0.85]
    score = 0.55 + min(density * 0.75, 0.30)
    return round(score, 4)


def semantic_task_fit(
    persona_id: str,
    task_text: str,
    paths: dict,
    persona_summary: str = "",
) -> dict:
    """
    Score how well `persona_id` fits `task_text`. Returns:
        {
          "score":  float in [0.0, 1.0],
          "method": "gemini_embedding" | "ollama_embedding" | "keyword_overlap"
                    | "neutral_fallback",
          "detail": str describing why this method was chosen
        }

    Order of attempts:
      1. Gemini embedding similarity (best) — skipped when the index is STALE
         (REP-032/A32), so a stale index never yields a semantic answer. A
         local-mode box uses its local Ollama model here ("ollama_embedding").
      2. Keyword overlap with persona id + blueprint summary
      3. Neutral 0.6
    """
    # Step 1: try Gemini semantic embedding (skipped once _EMBEDDING_UNAVAILABLE
    # has latched — see the EMBED-FAIL-CACHE block near the top of this module)
    db_path = _gemini_index_path(paths)
    local_model = _local_index_model(db_path)
    if local_model is not None:
        use_embed, api_key = _local_ready(local_model), None
    else:
        use_embed = _try_import_genai() and not _EMBEDDING_UNAVAILABLE
        api_key = _get_google_api_key(paths) if use_embed else None
    if use_embed:
        _servable, _fresh_reason = _index_servable(paths)
        if not _servable:
            # REP-032/A32 (case 6b): a stale index is not served as current.
            print(
                f"[semantic_task_fit] index STALE — {_fresh_reason}; "
                "using keyword overlap (run the persona-index rebuild to restore "
                "semantic scoring).",
                file=sys.stderr,
            )
        elif (local_model or api_key) and db_path.exists():
            task_vec, db_path, local_model = _embed_task_in_space(
                task_text, paths, db_path, local_model, api_key)
            if task_vec is not None:
                persona_vec = _persona_embedding_from_index(
                    persona_id, db_path, local_model=local_model)
                if persona_vec is not None:
                    _v_ok, _v_reason = _vector_usable(persona_vec)
                    if not _v_ok:
                        # A32: a corrupt/zero-norm stored row must not be scored
                        # as a semantic result. Fall through to keyword overlap.
                        print(
                            f"[semantic_task_fit] persona {persona_id!r} vector "
                            f"rejected: {_v_reason}; using keyword overlap.",
                            file=sys.stderr,
                        )
                        persona_vec = None
                if persona_vec is not None:
                    cos = _cosine(task_vec, persona_vec)
                    # Cosine is [-1, 1]; map to [0, 1] via (cos + 1) / 2,
                    # then clamp to [0.2, 0.98] so it never hits hard 0 or 1
                    raw = (cos + 1.0) / 2.0
                    score = max(0.2, min(0.98, raw))
                    if local_model:
                        return {
                            "score":  round(score, 4),
                            "method": "ollama_embedding",
                            "detail": f"cos={cos:.3f}, db={db_path.name}, model={local_model}",
                        }
                    return {
                        "score":  round(score, 4),
                        "method": "gemini_embedding",
                        "detail": f"cos={cos:.3f}, db={db_path.name}",
                    }

    # Step 2: keyword overlap fallback
    overlap_score = _keyword_overlap_score(persona_id, task_text, persona_summary)
    if overlap_score != 0.6:  # 0.6 means tokens were empty — escalate to step 3
        return {
            "score":  overlap_score,
            "method": "keyword_overlap",
            "detail": "no embedding infra; using token overlap between task and persona",
        }

    # Step 3: neutral fallback
    return {
        "score":  0.6,
        "method": "neutral_fallback",
        "detail": "no embedding infra and no token overlap signal available",
    }


def semantic_persona_ids(task_text: str, paths: dict, top_k: int = 10) -> "list | None":
    """Programmatic Stage-C retrieval (G13 / PRD item 1.8).

    Return an ordered list of the `top_k` persona IDs most semantically similar
    to `task_text`, computed ENTIRELY IN-PROCESS so the task is embedded ONCE and
    that embedding is SHARED with semantic_task_fit() (Layer 5) via the
    module-level `_TASK_EMBED_CACHE`. This is the whole point of G13: the prior
    selector embedded the task twice per selection — once inside the
    gemini-search.py subprocess (Stage C) and again here in-process (Layer 5).
    Routing Stage C through this function collapses that to a single embed.

    Persona score = MAX cosine over that persona's chunk vectors (standard
    retrieval semantics — a task that strongly matches any one chunk surfaces
    the persona). Returns None — never an empty list — when embedding infra is
    unavailable, so the caller falls back to the subprocess / keyword path
    (never-to-zero).
    """
    local_model = _local_index_model(_gemini_index_path(paths))
    if local_model is not None:
        if not _local_ready(local_model):
            return None
    elif not _try_import_genai() or _EMBEDDING_UNAVAILABLE:
        return None
    _servable, _fresh_reason = _index_servable(paths)
    if not _servable:
        # REP-032/A32 (case 6b): never rank candidates from a stale index.
        print(
            f"[semantic_task_fit] index STALE — {_fresh_reason}; "
            "skipping in-process semantic retrieval.",
            file=sys.stderr,
        )
        return None
    api_key = None if local_model else _get_google_api_key(paths)
    db_path = _gemini_index_path(paths)
    if not (local_model or api_key) or not db_path.exists():
        return None

    # Shared task embedding — SAME cache entry semantic_task_fit() uses.
    task_vec, db_path, local_model = _embed_task_in_space(
        task_text, paths, db_path, local_model, api_key)
    if task_vec is None:
        return None

    try:
        import numpy as np
        tnorm = np.linalg.norm(task_vec)
        if tnorm == 0:
            return None
        conn = sqlite3.connect(str(db_path), timeout=10.0)
        cur = conn.cursor()
        cur.execute(
            "SELECT file_path, vector FROM embeddings "
            "WHERE file_path LIKE '%coaching-personas/personas/%'"
            + _provider_filter_sql(cur, local_model)
        )
        rows = cur.fetchall()
        conn.close()
    except sqlite3.Error:
        return None

    best: dict = {}  # persona_id -> max cosine over its chunks
    for file_path, blob in rows:
        if not file_path or blob is None:
            continue
        try:
            vec = np.frombuffer(blob, dtype="float32")
        except Exception:
            continue
        if vec.shape[0] != task_vec.shape[0]:
            continue  # skip ragged / mixed-provider rows (never cross-dim cosine)
        # persona id == parent folder name (matches embedding_engine.get_persona_name)
        pid = os.path.basename(os.path.dirname(file_path))
        if not pid or pid == "personas":
            continue
        if not np.isfinite(vec).all():
            continue  # A32: a corrupt row never ranks (its cosine is NaN)
        n = np.linalg.norm(vec)
        if n == 0:
            continue
        cos = float(np.dot(task_vec, vec) / (tnorm * n))
        if pid not in best or cos > best[pid]:
            best[pid] = cos

    if not best:
        return None
    ranked = sorted(best.items(), key=lambda kv: kv[1], reverse=True)
    return [pid for pid, _ in ranked[: max(1, int(top_k))]]


def clear_cache():
    """Reset the module-level task-embedding cache. Useful for tests."""
    _TASK_EMBED_CACHE.clear()
    _LOCAL_MODE_CACHE.clear()
    global _LOCAL_DOWN, _GEMINI_FB_DOWN, _LOCAL_DOWN_MSG
    _LOCAL_DOWN = _GEMINI_FB_DOWN = False
    _LOCAL_DOWN_MSG = ""


if __name__ == "__main__":
    # Smoke test
    import argparse, json
    parser = argparse.ArgumentParser(description="Smoke-test Layer 5 semantic scoring")
    parser.add_argument("--persona", required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--summary", default="")
    args = parser.parse_args()

    sys.path.insert(0, str(Path(__file__).parent))
    try:
        from detect_platform import get_openclaw_paths
        paths = get_openclaw_paths()
    except Exception:
        paths = {"workspace": Path.home() / "clawd", "secrets": Path.home() / ".openclaw" / "secrets"}

    result = semantic_task_fit(args.persona, args.task, paths, args.summary)
    print(json.dumps(result, indent=2))

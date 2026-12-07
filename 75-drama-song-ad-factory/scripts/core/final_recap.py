#!/usr/bin/env python3
"""final_recap.py: Gate 4 -- ONE final scene/music/cost recap + production Go.

v3.0 B7/B8. The video paid stage held on a model lock, the picture gate and the
onscreen gate, but nothing bound it to the approved soundtrack, the scene list,
the duration or the spend, so a run could be paid for with no final recap and no
operator Go. This is that ONE hold, and it cannot be opened by a flag:

  * the recap is ONE content-addressed file, ``control/final-recap.json``. Its
    ``measured`` block is READ from the run -- shot list, picked song and the
    digest of the picked file itself, the locked video model, the duration and
    the spend ledger's own projection -- never from caller-supplied strings;
  * ``recap_digest`` is the sha256 over the document minus that key, so an
    edited recap fails its own digest and refuses the stage;
  * the Go is ``control/production-go.json`` = {decision: "GO", operator,
    at_utc, recap_digest}. It records who, when and WHICH recap was approved;
    a Go naming any other digest unlocks nothing;
  * every missing measurement or malformed field is a typed REFUSAL that names
    what could not be measured. Nothing here writes a PASS for what it did not
    measure. stdlib only, read-only against the run.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import client_yes  # noqa: E402  (DEC6 F6: the one reader of a plain yes)

SCHEMA = "blackceo.final-recap/v1"
GO_SCHEMA = "blackceo.production-go/v1"
RECAP_FILE = os.path.join("control", "final-recap.json")
GO_FILE = os.path.join("control", "production-go.json")

#: the typed refusals the video paid stage reads.
RECAP_MISSING = "FINAL_RECAP_MISSING"
RECAP_INCOMPLETE = "FINAL_RECAP_INCOMPLETE"
RECAP_UNMEASURABLE = "FINAL_RECAP_UNMEASURABLE"
RECAP_DIGEST_MISMATCH = "FINAL_RECAP_DIGEST_MISMATCH"
RECAP_STALE = "FINAL_RECAP_STALE"
GO_MISSING = "PRODUCTION_GO_MISSING"
GO_INVALID = "PRODUCTION_GO_INVALID"
GO_NO_ASK = "PRODUCTION_GO_NO_RECAP_ASK"
GO_NO_ORIGIN = "PRODUCTION_GO_NO_CLIENT_CHAT"
GO_DIGEST_MISMATCH = "PRODUCTION_GO_DIGEST_MISMATCH"
BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
BROKEN = "FINAL_RECAP_BROKEN"

_ISO_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")

#: every measured field and the sub-keys the recap must carry for each.
_REQUIRED = {
    "scenes": ("count", "shot_ids", "duration_s"),
    "soundtrack": ("pick", "label", "sha256"),
    "model": ("video_model",),
    "spend": ("actual_cost", "committed_cost", "unknown_or_reserved_cost",
              "estimated_cost", "remaining_budget", "cost_projection", "currency"),
}


class RecapError(Exception):
    def __init__(self, code, detail):
        super().__init__("%s: %s" % (code, detail))
        self.code = code
        self.detail = detail


# -- reading the run ------------------------------------------------------

def _read(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(path, doc):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _ro(db_path):
    return sqlite3.connect("file:%s?mode=ro" % db_path, uri=True, timeout=10)


def recap_path(run_dir):
    return os.path.join(run_dir, RECAP_FILE)


def go_path(run_dir):
    return os.path.join(run_dir, GO_FILE)


def recap_digest(doc):
    """sha256 over the document itself minus ``recap_digest``."""
    body = {k: v for k, v in (doc or {}).items() if k != "recap_digest"}
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


def _scene_rows(run_dir):
    """The storyboard's shot list, or None when it carries no usable scenes."""
    doc = _read(os.path.join(run_dir, "storyboard", "shot-list.json"))
    shots = doc.get("shots") if isinstance(doc, dict) else doc
    if not isinstance(shots, list) or not shots:
        return None
    rows = []
    for s in shots:
        if not isinstance(s, dict):
            return None
        if not isinstance(s.get("shot_id"), str) or not s["shot_id"].strip():
            return None
        if not (_num(s.get("song_start")) and _num(s.get("song_end"))
                and s["song_start"] < s["song_end"]):
            return None
        rows.append(s)
    rows.sort(key=lambda s: (float(s["song_start"]), float(s["song_end"])))
    return rows


def _selected_soundtrack(run_dir):
    """The client's pick, verified against the picked FILE's own digest."""
    pick = _read(os.path.join(run_dir, "song-choices", "pick.json"))
    if not isinstance(pick, dict):
        return None
    claimed = str(pick.get("sha256") or "").strip().lower()
    if not _HEX64.match(claimed):
        return None
    try:
        with open(os.path.join(run_dir, "music", "picked-song.mp3"), "rb") as f:
            got = hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None
    if got != claimed:          # the picked file changed under the recorded pick
        return None
    if not isinstance(pick.get("pick"), int) or isinstance(pick.get("pick"), bool):
        return None
    return {"pick": pick["pick"], "label": str(pick.get("label") or ""),
            "sha256": got}


def _run_ids(db_path, table):
    """Every run id a store holds (state store: ``stages``; ledger: ``runs``);
    [] when it cannot be read."""
    if not os.path.isfile(db_path):
        return []
    try:
        con = _ro(db_path)
        try:
            return [r[0] for r in con.execute(
                "SELECT DISTINCT run_id FROM %s" % table)]
        finally:
            con.close()
    except sqlite3.Error:
        return []


def _resolve_run_id(ids, run_dir):
    """The same resolution `factory.next` uses: exactly one id answers for the
    store, else the run dir's own name. None = the store cannot say."""
    if len(ids) == 1:
        return ids[0]
    base = os.path.basename(os.path.abspath(run_dir)) or "run"
    return base if base in ids else None


def _locked_model(run_dir, run_id):
    db = os.path.join(run_dir, "control", "state.sqlite3")
    if not run_id or not os.path.isfile(db):
        return None
    core = os.path.dirname(os.path.abspath(__file__))
    if core not in sys.path:
        sys.path.insert(0, core)
    try:
        from kie_dispatch import model_lock as ML  # noqa: PLC0415
    except Exception:                                # noqa: BLE001
        return None
    return ML.read_locked_model(db, run_id)


def _spend(run_dir, run_id):
    """The ledger's own projection: what is spent, reserved, estimated and
    left. Read-only; None when the ledger cannot answer for this run."""
    db = os.path.join(run_dir, "spend.sqlite3")
    if not os.path.isfile(db):
        return None
    try:
        import spend_ledger as sl  # noqa: PLC0415
    except Exception:                                # noqa: BLE001
        return None
    ids = _run_ids(db, "runs")
    rid = run_id if run_id in ids else _resolve_run_id(ids, run_dir)
    if rid is None:
        return None
    got = sl.summary(db, rid)
    if got.get("outcome") != "ok":
        return None
    ev = got.get("evidence") or {}
    out = {k: ev.get(k) for k in
           ("actual_cost", "committed_cost", "unknown_or_reserved_cost",
            "estimated_cost", "remaining_budget", "currency")}
    if not all(out[k] is not None for k in
               ("actual_cost", "committed_cost", "unknown_or_reserved_cost",
                "estimated_cost", "remaining_budget")):
        return None
    out["cost_projection"] = (int(out["actual_cost"]) + int(out["committed_cost"])
                              + int(out["unknown_or_reserved_cost"])
                              + int(out["estimated_cost"]))
    out["generation_calls"] = (ev.get("counts") or {}).get("number_of_generation_calls")
    out["retry_cost"] = ev.get("retry_cost")
    return out


def _limit_minor(run_dir):
    """The spending limit the client confirmed on the card, in minor units, or
    None when they set none. Read from the run's own saved card answers ("Your
    spending limit"); never from a caller-supplied number."""
    for rel in ("card-answers.json", os.path.join("control", "card-answers.json")):
        doc = _read(os.path.join(str(run_dir), rel))
        rows = doc.get("answers") if isinstance(doc, dict) else doc
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict) or row.get("id") != "spend":
                continue
            v = row.get("value")
            if v is None:
                v = row.get("text")
            v = str(v or "").replace("$", "").replace(",", "").strip()
            try:
                cents = int(round(float(v) * 100))
            except ValueError:
                return None
            return cents if cents > 0 else None
    return None


def _projection(run_dir):
    """The projected video cost in minor units, or None. The card's own price
    for the video stage first (the number the client was shown), else the
    spend ledger's projection measured into the recap."""
    try:
        fp = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "intake_preflight")
        if fp not in sys.path:
            sys.path.insert(0, fp)
        import factory as _f                   # noqa: PLC0415
        got = _f.price_for_stage(str(run_dir), "video-generation")
        if _num(got) and got > 0:
            return int(got)
    except Exception:                          # noqa: BLE001 - the ledger may answer
        pass
    doc = read_recap(run_dir) or {}
    v = ((doc.get("measured") or {}).get("spend") or {}).get("cost_projection")
    return int(v) if _num(v) else None


def _within_limit(run_dir):
    """(ok, projection, limit). True only when the projected video cost and the
    card's spending limit are BOTH known and the cost fits; no limit and no
    projection are never "inside" (DEC6 F5)."""
    projection = _projection(run_dir)
    limit = _limit_minor(run_dir)
    return (projection is not None and limit is not None and projection <= limit,
            projection, limit)


def _moved(was, now, run_dir):
    """Measured fields that no longer describe the run. Spend that moved but
    still fits the limit the client confirmed on the card is NOT a change: the
    song and the pictures are the same and the cost is still allowed (DEC6 F5).
    With no limit, any spend movement stays a change."""
    moved = [k for k in sorted(set(now) | set(was))
             if _canonical(now.get(k)) != _canonical(was.get(k))]
    if "spend" in moved:
        # The NEW projection decides: spend that moved and still fits the limit
        # the client confirmed on the card is not a change to what they approved.
        proj = (now.get("spend") or {}).get("cost_projection")
        limit = _limit_minor(run_dir)
        if _num(proj) and limit is not None and int(proj) <= limit:
            moved.remove("spend")
    return moved


def measure(run_dir):
    """(measured, missing). ``missing`` names every field that could not be
    measured from the run itself; nothing is defaulted or invented."""
    run_dir = str(run_dir)
    run_id = _resolve_run_id(
        _run_ids(os.path.join(run_dir, "control", "state.sqlite3"), "stages"),
        run_dir)
    measured, missing = {}, []

    rows = _scene_rows(run_dir)
    if rows is None:
        missing.append("scenes (storyboard/shot-list.json holds no usable shots)")
    else:
        measured["scenes"] = {
            "count": len(rows),
            "shot_ids": [s["shot_id"] for s in rows],
            "duration_s": round(max(float(s["song_end"]) for s in rows), 3)}
        measured["duration_s"] = measured["scenes"]["duration_s"]

    track = _selected_soundtrack(run_dir)
    if track is None:
        missing.append("soundtrack (song-choices/pick.json or music/picked-song.mp3 "
                       "is absent or no longer matches its recorded digest)")
    else:
        measured["soundtrack"] = track

    model = _locked_model(run_dir, run_id)
    if not model:
        missing.append("model (no locked video model in the run's state store)")
    else:
        measured["model"] = {"video_model": str(model)}

    spend = _spend(run_dir, run_id)
    if spend is None:
        missing.append("spend (spend.sqlite3 cannot answer for this run)")
    else:
        measured["spend"] = spend

    method = _read(os.path.join(run_dir, "control", "method.json"))
    chosen = method.get("chosen_length_s") if isinstance(method, dict) else None
    if isinstance(chosen, int) and not isinstance(chosen, bool):
        measured["chosen_length_s"] = chosen
    return measured, missing


def build(run_dir):
    """Measure the run and write the ONE recap. Raises RecapError when any
    measurement is missing -- a partial recap is never written."""
    run_dir = str(run_dir)
    measured, missing = measure(run_dir)
    if missing:
        raise RecapError(RECAP_UNMEASURABLE,
                         "the final recap cannot be built; nothing was written. "
                         "Missing measurements: " + "; ".join(missing))
    import datetime as _dt
    doc = {"schema": SCHEMA,
           "run_id": os.path.basename(os.path.abspath(run_dir)) or "run",
           "generated_at_utc": _dt.datetime.now(_dt.timezone.utc).strftime(
               "%Y-%m-%dT%H:%M:%SZ"),
           "measured": measured}
    doc["recap_digest"] = recap_digest(doc)
    _write(recap_path(run_dir), doc)
    return doc


# -- validating, Go, and the hold -----------------------------------------

def _recap_problems(doc):
    if not isinstance(doc, dict):
        return ["the recap is not a JSON object"]
    out = []
    if doc.get("schema") != SCHEMA:
        out.append("schema is %r, not %r" % (doc.get("schema"), SCHEMA))
    m = doc.get("measured")
    if not isinstance(m, dict):
        return out + ["measured is %s, not a mapping" % type(m).__name__]
    for field, keys in _REQUIRED.items():
        block = m.get(field)
        if not isinstance(block, dict):
            out.append("measured.%s is missing" % field)
            continue
        for k in keys:
            v = block.get(k)
            if v is None or (isinstance(v, str) and not v.strip()) \
                    or (isinstance(v, (list, dict)) and not v):
                out.append("measured.%s.%s is missing" % (field, k))
    sc = m.get("scenes")
    if isinstance(sc, dict) and isinstance(sc.get("count"), int) and sc["count"] < 1:
        out.append("measured.scenes.count is %r; a recap with no scenes is not a recap"
                   % sc.get("count"))
    dig = doc.get("recap_digest")
    if not isinstance(dig, str) or not _HEX64.match(dig):
        out.append("digest recap_digest is not a lowercase sha256")
    elif dig != recap_digest(doc):
        out.append("digest recap_digest does not match the recap's own contents "
                   "(it was changed after it was built)")
    return out


def go_problems(go):
    """[] = admissible. Never returns an operator or digest it did not verify."""
    if not isinstance(go, dict):
        return ["the Go is not a JSON object"]
    out = []
    if go.get("schema") != GO_SCHEMA:
        out.append("schema is %r, not %r" % (go.get("schema"), GO_SCHEMA))
    if str(go.get("decision") or "").strip().upper() != "GO":
        out.append("decision is %r, not GO" % (go.get("decision"),))
    who = go.get("operator")
    if not isinstance(who, str) or len(who.strip()) < 2:
        out.append("operator must name WHO is going; %r is not a person" % (who,))
    when = go.get("at_utc")
    if not isinstance(when, str) or not _ISO_Z.match(when.strip()):
        out.append("at_utc must be an ISO 8601 UTC stamp like 2026-10-22T12:00:00Z")
    dig = go.get("recap_digest")
    if not isinstance(dig, str) or not _HEX64.match(dig.strip().lower()):
        out.append("recap_digest must be the lowercase sha256 of the recap approved")
    return out


def read_recap(run_dir):
    return _read(recap_path(run_dir))


def read_go(run_dir):
    return _read(go_path(run_dir))


def record_go(run_dir, go):
    """Validate and record the operator Go against the CURRENT recap digest.
    Raises RecapError on anything it cannot verify; writes nothing then."""
    run_dir = str(run_dir)
    doc = read_recap(run_dir)
    if doc is None:
        raise RecapError(RECAP_MISSING, "no %s to approve; build it first"
                         % RECAP_FILE)
    probs = _recap_problems(doc)
    if probs:
        raise RecapError(RECAP_INCOMPLETE, "; ".join(probs))
    gprobs = go_problems(go)
    if gprobs:
        raise RecapError(GO_INVALID, "; ".join(gprobs))
    claimed = go["recap_digest"].strip().lower()
    if claimed != doc["recap_digest"]:
        raise RecapError(GO_DIGEST_MISMATCH,
                         "the Go approves %s but the recap on disk is %s; re-read "
                         "the recap and approve the digest you were actually shown"
                         % (claimed[:12], doc["recap_digest"][:12]))
    import datetime as _dt
    out = dict(go, decision="GO", operator=go["operator"].strip(),
               at_utc=go["at_utc"].strip(), recap_digest=claimed,
               recorded_at_utc=_dt.datetime.now(_dt.timezone.utc).strftime(
                   "%Y-%m-%dT%H:%M:%SZ"))
    _write(go_path(run_dir), out)
    return out


def _refuse(code, detail):
    return {"reason_code": code, "detail": detail,
            "next_action": _NEXT.get(code, ""),
            "causal_chain": [{"stage": "final_recap", "reason_code": code,
                              "detail": detail}]}


_NEXT = {
    RECAP_MISSING: "Build the ONE final recap (`factory.py final-recap --run-dir <dir>`); "
                   "it reads the scenes, soundtrack, model, duration and spend off the run.",
    RECAP_INCOMPLETE: "The recap is partial or was edited after it was built. Rebuild it "
                      "from the run, then have the operator approve THAT digest.",
    RECAP_UNMEASURABLE: "A measurement is missing (named in the detail). Produce it, then "
                        "rebuild the recap -- nothing was invented to fill the gap.",
    RECAP_DIGEST_MISMATCH: "The recap's contents changed after it was built. Rebuild it and "
                           "take a fresh Go; an edited recap is never approved.",
    RECAP_STALE: "The run changed after the recap was built, so that Go approves numbers that "
                 "no longer describe it. Rebuild the recap and take a fresh Go.",
    GO_MISSING: "Show the operator the recap, then record their Go: "
                "`factory.py production-go --run-dir <dir> --go <path>` with "
                "{decision: GO, operator, at_utc, recap_digest}.",
    GO_INVALID: "The Go names no operator, no timestamp or no recap digest. A Go is a "
                "person, a time and the exact digest they approved.",
    GO_DIGEST_MISMATCH: "That Go approves a different recap. Re-show the current recap and "
                        "record a Go for its digest.",
    BUDGET_EXCEEDED: "The projected video cost is over the spending limit on the "
                     "card, or the card holds no limit. Raise the limit (or record one), "
                     "then run `next` again; the video waits for you until then.",
    BROKEN: "The final-recap gate failed unexpectedly; it stays CLOSED. Inspect the run's "
            "control/final-recap.json and production-go.json.",
}


def hold(run_dir):
    """None when the video paid stage may run; else the typed refusal.

    ONE implementation, read by `factory.py next` where the video paid stage
    is handed out -- not re-derived at a second site."""
    run_dir = str(run_dir)
    try:
        if not os.path.exists(recap_path(run_dir)):
            return _refuse(RECAP_MISSING,
                           "no %s: the video stage is a paid boundary and needs ONE "
                           "final scene/music/cost recap before any video spend"
                           % RECAP_FILE)
        doc = read_recap(run_dir)
        probs = _recap_problems(doc)
        if probs:
            code = (RECAP_DIGEST_MISMATCH
                    if any(p.startswith("digest ") for p in probs)
                    else RECAP_INCOMPLETE)
            return _refuse(code, "; ".join(probs))
        # The Go approves what the operator was SHOWN. Re-measure the run now:
        # a recap whose measured values no longer describe it is stale, and a
        # Go bound to a stale digest approves numbers that are already wrong.
        now, missing = measure(run_dir)
        if missing:
            return _refuse(RECAP_UNMEASURABLE,
                           "the recap can no longer be re-measured: "
                           + "; ".join(missing))
        was = doc["measured"]
        moved = _moved(was, now, run_dir)
        if moved:
            return _refuse(RECAP_STALE,
                           "the run changed after the recap was built (%s); the "
                           "recap's digest %s no longer describes it"
                           % (", ".join(moved), doc["recap_digest"][:12]))
        gpath = go_path(run_dir)
        if not os.path.exists(gpath):
            return _refuse(GO_MISSING,
                           "the recap is complete (digest %s) but no %s records the "
                           "operator's Go" % (doc["recap_digest"][:12], GO_FILE))
        go = read_go(run_dir)
        gprobs = go_problems(go)
        if gprobs:
            return _refuse(GO_INVALID, "; ".join(gprobs))
        claimed = go["recap_digest"].strip().lower()
        if claimed != doc["recap_digest"]:
            return _refuse(GO_DIGEST_MISMATCH,
                           "the Go approves recap %s; the recap on disk is %s"
                           % (claimed[:12], doc["recap_digest"][:12]))
        return None
    except Exception as exc:            # noqa: BLE001 - a broken gate never opens
        return _refuse(BROKEN, repr(exc)[:200])


def cli_build(run_dir):
    """`factory.py final-recap`: build and print the measured recap."""
    doc = build(run_dir)
    return {"outcome": "ok", "path": recap_path(str(run_dir)), "recap": doc}


def cli_go(run_dir, go_doc):
    """`factory.py production-go`: record the operator's Go."""
    out = record_go(run_dir, go_doc)
    return {"outcome": "ok", "path": go_path(str(run_dir)), "go": out}


# -- the client's own chat: show the recap with its media, take "go" there ---

#: Money safety: a go opens paid video spend, so the reply must be the
#: client's plain yes, read by the one shared reader (``client_yes.is_yes``,
#: DEC6 F6): a yes word or a thumbs-up, no question mark, no change word.
#: "thanks", a question and "ok but make it shorter" are never a go.
def is_go_reply(reply):
    """True when the whole reply is the client's plain yes ("go", "yes
    please", "looks good", "ok", "perfect", a thumbs-up). Thanks, "i love it"
    as a thank-you, a question or a change request are never a go."""
    return client_yes.is_yes(reply)


def _money_words(cents, currency):
    try:
        v = int(cents) / 100.0
    except (TypeError, ValueError):
        return "a small amount"
    sym = "$" if str(currency or "USD").upper() in ("USD", "US", "") else ""
    return "about %s%.2f" % (sym, v) if v >= 0.005 else "nothing more"


def client_text(doc):
    """The recap in the client's words: what will be made, with what song, and
    what it costs. No digest, no file name, no field name."""
    m = (doc or {}).get("measured") or {}
    sc, sp = m.get("scenes") or {}, m.get("spend") or {}
    track = m.get("soundtrack") or {}
    secs = int(round(float(sc.get("duration_s") or 0)))
    left = _money_words(max(0, int(sp.get("estimated_cost") or 0)), sp.get("currency"))
    return ("This is the last check before I make your video. It has %d scenes and runs "
            "about %d seconds. Your song is version %s (attached). The pictures are on "
            "the attached sheet. Making the video will cost %s more. Say go and I will "
            "start, or tell me what to change."
            % (int(sc.get("count") or 0), secs, track.get("pick", ""), left))


def ask_line(run_dir):
    """The ONE line the storyboard ask carries (DEC6 F5): the picked song and
    what making the video will cost. '' when the run cannot say either, so the
    ask never shows a made-up number."""
    pick = _selected_soundtrack(run_dir)
    projection = _projection(run_dir)
    bits = []
    if pick:
        bits.append("your song is version %s" % pick.get("pick"))
    if projection is not None:
        bits.append("making the video will cost %s more"
                    % _money_words(projection, "USD"))
    return (" and ".join(bits).capitalize() + ".") if bits else ""


def _recap_media(run_dir):
    """The picked song and the storyboard sheet (or the first stills)."""
    media = []
    song = os.path.join(run_dir, "music", "picked-song.mp3")
    if os.path.isfile(song):
        media.append(song)
    sb = os.path.join(run_dir, "storyboard")
    imgs = []
    for root in (sb, os.path.join(sb, "sheets"), os.path.join(sb, "contact-sheets")):
        try:
            for n in sorted(os.listdir(root)):
                if n.lower().endswith((".png", ".jpg", ".jpeg", ".webp")) and \
                        any(w in n.lower() for w in ("sheet", "contact", "grid")):
                    imgs.append(os.path.join(root, n))
        except OSError:
            pass
    if not imgs:
        stills = _read(os.path.join(sb, "stills.json"), {}) or {}
        for v in list(stills.values())[:6]:
            p = v if os.path.isabs(str(v)) else os.path.join(run_dir, str(v))
            if os.path.isfile(p):
                imgs.append(p)
    return media + imgs[:6]


def send_recap(run_dir, target=None, runner=None):
    """Send the final recap to the client's own chat with the picked song and
    the storyboard sheet attached (A7). Builds the recap first when it is not
    on disk. Raises approval_send.ApprovalSendError (nothing sent) when there
    is no chat or nothing to attach."""
    run_dir = str(run_dir)
    import approval_send as _AS                                # noqa: PLC0415
    doc = read_recap(run_dir) or build(run_dir)
    return _AS.send_approval_request(run_dir, "recap", client_text(doc),
                                     media=_recap_media(run_dir),
                                     target=target, runner=runner)


#: DEC6 F5: the client's GO to the pictures, stored once. It IS their consent
#: to make the video, so the production go needs no SECOND ask.
SB_GO_FILE = os.path.join("control", "storyboard-go.json")


def record_storyboard_go(run_dir, who, words=None):
    """Store the client's GO to the pictures; None when there is nobody to
    attribute it to (never a made-up operator)."""
    op = str(who or "").strip()
    if len(op) < 2:
        return None
    import datetime as _dt
    doc = {"schema": "blackceo.storyboard-go/v1", "decision": "GO", "operator": op,
           "at_utc": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "client_words": str(words or "")[:200]}
    _write(os.path.join(str(run_dir), SB_GO_FILE), doc)
    return doc


def read_storyboard_go(run_dir):
    """The recorded GO to the pictures, or None (only a GO by a person is one)."""
    doc = _read(os.path.join(str(run_dir), SB_GO_FILE))
    if not isinstance(doc, dict) or \
            str(doc.get("decision") or "").strip().upper() != "GO" or \
            len(str(doc.get("operator") or "").strip()) < 2:
        return None
    return doc


def auto_go(run_dir, storyboard_off=False):
    """Record the production go with NO fresh client answer (DEC6 F5).

    Two consents open the video: the client's GO to the pictures, or storyboard
    approval OFF (they asked to just make it). Either way the go is recorded
    only when the projected video cost is inside the spending limit on the
    confirmed card. -> (go, stop, notice): a go and the ONE line they hear; or
    the BUDGET_EXCEEDED stop when the cost is over the limit or no limit was
    set; or (None, None, None) when there is no consent to act on (the ordinary
    final-recap stop then speaks for itself)."""
    run_dir = str(run_dir)
    sb = read_storyboard_go(run_dir)
    if sb is None and not storyboard_off:
        return None, None, None
    ok, projection, limit = _within_limit(run_dir)
    if projection is not None and not ok:
        return None, _refuse(
            BUDGET_EXCEEDED,
            "the video will cost %s and the limit on the card is %s, so it waits "
            "for you" % (_money_words(projection, "USD"),
                         _money_words(limit, "USD") if limit is not None
                         else "not set")), None
    doc = read_recap(run_dir)
    if doc is None:
        return None, None, None              # hold reports the missing recap itself
    probs = _recap_problems(doc)
    if probs:
        raise RecapError(RECAP_INCOMPLETE, "; ".join(probs))
    op = str((sb or {}).get("operator") or "").strip()
    if not op:
        try:
            import approval_send as _AS                        # noqa: PLC0415
            op = _AS.origin_id(run_dir)
        except Exception:                                      # noqa: BLE001
            op = ""
    if len(op) < 2:
        raise RecapError(GO_NO_ORIGIN,
                         "no client chat is recorded for this run, so the go has "
                         "no one to come from. Record the client's chat first.")
    import datetime as _dt
    got = record_go(run_dir, {
        "schema": GO_SCHEMA, "decision": "GO", "operator": op,
        "at_utc": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "recap_digest": doc["recap_digest"],
        "client_words": str((sb or {}).get("client_words") or "")[:200]})
    line = ask_line(run_dir)
    note = "Making your video now."
    return got, None, (note + " " + line) if line else note


def hold_auto(run_dir, storyboard_off=False):
    """hold(), plus the automatic production go (DEC6 F5). Returns
    (refusal_or_None, notice_or_None): a notice means the go was recorded and
    the video may run, so the client hears one line instead of a stop."""
    r = hold(run_dir)
    if r is not None and r.get("reason_code") != GO_MISSING:
        return r, None
    try:
        got, stop, notice = auto_go(run_dir, storyboard_off=storyboard_off)
    except RecapError as exc:
        if exc.code == GO_NO_ORIGIN:
            return r, None                    # no chat recorded: the normal stop speaks
        raise
    if stop:
        return stop, None
    if got:
        return hold(run_dir), notice
    return r, None


def record_chat_go(run_dir, reply, who=None):
    """The client's "go" in chat records the production Go: operator is the
    client's origin chat id, the digest is the recap they were just shown. A
    reply that is not a go records nothing and returns None."""
    run_dir = str(run_dir)
    if not is_go_reply(reply):
        return None
    doc = read_recap(run_dir)
    if doc is None:
        raise RecapError(RECAP_MISSING, "no %s to approve; build it first" % RECAP_FILE)
    import approval_send as _AS                                # noqa: PLC0415
    import datetime as _dt
    if not _AS.open_asks(run_dir, kind="recap"):
        raise RecapError(
            GO_NO_ASK, "the recap was never sent to the client's chat, so a reply "
            "cannot be their go. Send the recap first (`factory.py final-recap`).")
    op = str(who or "").strip() or _AS.origin_id(run_dir)
    if not op:
        raise RecapError(
            GO_NO_ORIGIN, "no client chat is recorded for this run, so the go has "
            "no one to come from. Record the client's chat first.")
    return record_go(run_dir, {
        "schema": GO_SCHEMA, "decision": "GO", "operator": op,
        "at_utc": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "recap_digest": doc["recap_digest"], "client_words": str(reply)[:200]})

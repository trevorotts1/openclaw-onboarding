#!/usr/bin/env python3
"""prompt_builder.py — the picture Prompt Builder (N-77, plan section 3H).

WHY THIS EXISTS
    Picture prompts were hand-written at about 4,000 characters and refused at
    dispatch for being under the provider floor (19,000 characters; the
    provider caps at 20,000). That cost a whole rewrite round. Code now
    assembles every picture prompt: the fixed lock blocks are copied whole and
    only the shot's own part is written by the section writer. The builder
    checks length, banned words, recorded strings and reference pictures
    before anything is dispatched, stamps the prompt, and NEVER pads.

WHAT IT ASSEMBLES (plan 3H.1)
    look, identity, place, wardrobe, expression, text rules and negatives come
    from the run's look lock and the character/location records. The shot's own
    part (action, framing, camera, light) is the ONLY text a writer supplies.

WHAT IT CHECKS (plan 3H.2)
    1. Length between the provider floor and cap. Under the floor REFUSES and
       names the thin shot fields; it never adds filler or repeats a block.
    2. Banned words for the look, only in the shot's own part (the locked block
       may contain its own words, e.g. "soft pores").
    3. Every recorded string from the text record, in quotes.
    4. Every reference picture the Shot Router listed, fingerprinted.
    5. The stamp: the lock version and each block's sha256.

REFUSAL CODES
    PICTURE_PROMPT_BELOW_FLOOR, PICTURE_PROMPT_ABOVE_CAP, STYLE_WORD_BANNED,
    PICTURE_TEXT_MISSING, PICTURE_REFERENCE_MISSING, FRAME_ROLE_MISSING.

FRAME ROLES (Trevor 2026-12-01)
    Every image-to-video clip has a START picture and an END picture. The
    role sentence for each comes from the manifest's ``frame_roles`` block and
    is appended after the shot's own part; the stamp records ``frame_role``.
    A shot marked ``frames_per_clip == 2`` with no ``frame_role`` is refused
    (FRAME_ROLE_MISSING).

Stdlib only. No network, no spend.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
for _p in (CORE, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import prompt_templates as PT  # noqa: E402

#: The fixed blocks, in assembly order. A block the lock does not carry is
#: skipped, never invented.
FIXED_BLOCK_ORDER = ("look", "identity", "place", "wardrobe", "expression",
                     "text_rules", "negatives")

#: The picture model whose band governs when the manifest carries no
#: ``picture_prompt_band`` is the one the run targets: the model the look lock
#: records, else the storyboard step's model in the dispatcher's own table. The
#: numbers come from the shared enforcer (rule 12), never from a constant here.


#: Trevor 2026-12-01 (binding): Agnes stills use the Agnes Image house band
#: (min / target / max) from 63-agnes-image/models.json for the model the
#: Agnes door sends; the manifest picture_prompt_band stays for KIE / GPT-Image.
AGNES_IMAGE = "agnes-image"
PICTURE_BAND_UNRESOLVED = "PICTURE_BAND_UNRESOLVED"
PICTURE_PROMPT_PADDED = "PICTURE_PROMPT_PADDED"


def _agnes_skill_dir(start=None):
    """63-agnes-image next to this skill, under onboarding/, or in the 999-setup
    installer layout (installer-registration/helpers/), or None."""
    for anc in Path(start or __file__).resolve().parents:
        for cand in (anc, anc / "onboarding",
                     anc / "installer-registration" / "helpers"):
            if (cand / "63-agnes-image" / "models.json").is_file():
                return cand / "63-agnes-image"
    return None


def agnes_image_band():
    """``(floor, target, cap, source)`` of the Agnes Image house band.

    Read from 63-agnes-image/models.json for ``agnes_dispatch.IMAGE_MODEL`` (the
    model the Agnes door actually sends). No literal: an unreadable file or a
    missing entry refuses ``PICTURE_BAND_UNRESOLVED``.
    """
    from agnes_dispatch import agnes_dispatch as AD
    skill = _agnes_skill_dir()
    if skill is None:
        raise PT.PromptTemplateError(PICTURE_BAND_UNRESOLVED,
                                     "63-agnes-image/models.json is not installed next to this skill")
    path = skill / "models.json"
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PT.PromptTemplateError(PICTURE_BAND_UNRESOLVED, "%s (%s)" % (path, exc))
    if isinstance(rows, dict):
        rows = rows.get("models") or rows.get("entries") or []
    for m in rows:
        if isinstance(m, dict) and m.get("canonical_model_id") == AD.IMAGE_MODEL:
            band = tuple(m.get(k) for k in ("house_prompt_min_chars", "house_prompt_target_chars",
                                            "house_prompt_max_chars"))
            if all(isinstance(v, int) and not isinstance(v, bool) for v in band) \
                    and band[0] <= band[1] <= band[2]:
                return band + ("%s#%s" % (path, AD.IMAGE_MODEL),)
            raise PT.PromptTemplateError(PICTURE_BAND_UNRESOLVED,
                                         "%s entry %s has no usable house band %r"
                                         % (path, AD.IMAGE_MODEL, band))
    raise PT.PromptTemplateError(PICTURE_BAND_UNRESOLVED,
                                 "%s has no entry for %s" % (path, AD.IMAGE_MODEL))


def _padded(text):
    """Skill 63's own filler test (repeated 8-word grams over 8%)."""
    skill = _agnes_skill_dir()
    if skill is None:
        raise PT.PromptTemplateError(PICTURE_BAND_UNRESOLVED, "63-agnes-image is not installed")
    sys.path.insert(0, str(skill / "scripts"))
    try:
        import launch_prompt_policy as LPP
    finally:
        sys.path.remove(str(skill / "scripts"))
    return LPP._padding_detected(text)


def _step_picture_model():
    """The model the governed dispatcher runs the storyboard picture step on.

    dispatch_gates.STEP_MODEL is the one table the dispatcher refuses against
    (WRONG_CALL_FOR_STEP), so a storyboard prompt is held to the band of the
    model it will actually be sent to. None when the table cannot be read.
    """
    core = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if core not in sys.path:
        sys.path.insert(0, core)
    try:
        from kie_dispatch import dispatch_gates
        return dispatch_gates.STEP_MODEL.get("storyboard_picture")
    except Exception:  # noqa: BLE001 - unreadable table: the caller fails closed
        return None


def _picture_model(*records):
    """The picture model one prompt targets: the model the run recorded on the
    prompt (or its look lock) when it names one, else the storyboard step's model."""
    for rec in records:
        if isinstance(rec, dict):
            for key in ("image_model", "model"):
                if isinstance(rec.get(key), str) and rec[key].strip():
                    return rec[key].strip()
    return _step_picture_model()


def _load_enforcer():
    """Find shared-utils/kie_prompt_enforcer.py (repo checkout or installed skills tree)."""
    from pathlib import Path
    envd = os.environ.get("OPENCLAW_SKILLS_DIR")
    dirs = [p / "shared-utils" for p in Path(__file__).resolve().parents]
    if envd:
        dirs.append(Path(envd) / "shared-utils")
    dirs += [Path.home() / ".openclaw" / "skills" / "shared-utils",
             Path("/data/.openclaw/skills/shared-utils")]
    for d in dirs:
        if (d / "kie_prompt_enforcer.py").is_file():
            if str(d) not in sys.path:
                sys.path.insert(0, str(d))
            import kie_prompt_enforcer
            return kie_prompt_enforcer
    return None


def _band(floor=None, cap=None, root=None, lock=None, provider=None):
    """``(floor, cap, target, source)``: explicit args, then the provider's own
    house band (Agnes Image), then the manifest, then the shared enforcer."""
    if provider == AGNES_IMAGE and floor is None and cap is None:
        lo, target, hi, src = agnes_image_band()
        return lo, hi, target, src
    if provider not in (None, AGNES_IMAGE):
        raise PT.PromptTemplateError(PICTURE_BAND_UNRESOLVED,
                                     "no picture band is known for provider %r" % (provider,))
    lo, hi = floor, cap
    from_enforcer = False
    if lo is None or hi is None:
        try:
            b = (PT.load("manifest", root=root).get("picture_prompt_band") or {})
        except PT.PromptTemplateError:
            b = {}
        lo = b.get("floor") if lo is None else lo
        hi = b.get("cap") if hi is None else hi
    if lo is None or hi is None:
        KPE = _load_enforcer()
        model = _picture_model(lock)
        got = KPE.budget_for(model) if KPE is not None and model else None
        if not got:
            raise PT.PromptTemplateError(
                "PICTURE_BAND_UNKNOWN",
                "no picture band: the manifest has none and the shared prompt "
                "enforcer could not answer for %s; refusing to guess" % (model or "an unrecorded model"))
        lo = got["target_min"] if lo is None else lo
        hi = got["max"] if hi is None else hi
        from_enforcer = True
    # Name the real source: a band that came (even in part) from
    # KPE.budget_for is the shared enforcer's, not the manifest's.
    src = ("shared prompt enforcer (KPE.budget_for)" if from_enforcer
           else "manifest picture_prompt_band")
    return int(lo), int(hi), None, src


def _blocks(lock):
    """The fixed block texts from a run look lock, in FIXED_BLOCK_ORDER."""
    src = dict(lock.get("blocks") or {})
    for k in FIXED_BLOCK_ORDER:
        if k not in src and isinstance(lock.get(k), str):
            src[k] = lock[k]
    return [(k, src[k]) for k in FIXED_BLOCK_ORDER if src.get(k)]


def _sha(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _banned(lock, mode=None):
    words = lock.get("banned_words")
    if not words and isinstance(mode, dict):
        words = mode.get("banned_words")
    return [str(w).strip() for w in (words or []) if str(w).strip()]


FRAME_ROLES = ("start", "end")


def _role_sentence(role, root=None):
    try:
        roles = PT.load("manifest", root=root).get("frame_roles") or {}
    except PT.PromptTemplateError:
        roles = {}
    text = roles.get(role)
    if not isinstance(text, str) or not text.strip():
        raise PT.PromptTemplateError(
            "FRAME_ROLE_MISSING",
            "the manifest carries no frame_roles.%s sentence" % role)
    return text.strip()


def assemble(shot, lock, mode=None, floor=None, cap=None, root=None,
             frame_role=None, provider=None):
    """Assemble one picture prompt. Returns {prompt, chars, stamp}.

    ``frame_role`` is ``"start"`` or ``"end"`` for a clip's two pictures; the
    locked role sentence is appended after the shot's own part. ``provider``
    ``"agnes-image"`` sizes against the Agnes Image house band (63-agnes-image
    models.json) and refuses repeated filler; None keeps the manifest band.

    Raises ``PT.PromptTemplateError`` with one of the refusal codes above.
    Nothing is ever padded: a short prompt is refused, not filled.
    """
    lo, hi, target, band_source = _band(floor, cap, root, lock, provider)
    if frame_role is None and shot.get("frames_per_clip") == 2:
        raise PT.PromptTemplateError(
            "FRAME_ROLE_MISSING",
            "this clip takes a start and an end picture; say which one "
            "(frame_role 'start' or 'end')")
    if frame_role is not None and frame_role not in FRAME_ROLES:
        raise PT.PromptTemplateError(
            "FRAME_ROLE_MISSING",
            "frame_role must be 'start' or 'end', got %r" % (frame_role,))
    role_text = _role_sentence(frame_role, root) if frame_role else ""
    blocks = _blocks(lock)
    if not blocks:
        raise PT.PromptTemplateError(
            "PROMPT_LOCK_EMPTY",
            "the look lock carries no fixed blocks; nothing may be pasted by hand")
    shot_part = str(shot.get("shot_part") or "").strip()
    if not shot_part:
        raise PT.PromptTemplateError(
            "PICTURE_PROMPT_BELOW_FLOOR",
            "%d < %d and the shot's own part is empty; the writer must supply "
            "the action, framing, camera and light" % (0, lo))

    prompt = "\n\n".join("%s: %s" % (k.replace("_", " ").title(), v)
                         for k, v in blocks)
    prompt = prompt + "\n\nShot: " + shot_part
    if role_text:
        prompt = prompt + "\n\nFrame role: " + role_text

    # 2. Banned words, in the shot's own part only (the locked block may hold
    #    its own words by design).
    low_shot = shot_part.lower()
    for w in _banned(lock, mode):
        if w.lower() in low_shot:
            raise PT.PromptTemplateError(
                "STYLE_WORD_BANNED",
                "%r is not this look's word; it may appear only inside the "
                "locked block" % w)

    # 3. Every recorded string, in quotes.
    for entry in shot.get("text_on_screen") or []:
        for line in (entry.get("lines") if isinstance(entry, dict) else []) or []:
            s = str(line).strip()
            if s and '"%s"' % s not in prompt:
                raise PT.PromptTemplateError(
                    "PICTURE_TEXT_MISSING",
                    "the text record's %r must appear in the prompt in quotes" % s)

    # 4. Every reference picture, by fingerprint in the lock.
    known = set(str(x) for x in (lock.get("fingerprints") or [])
                if isinstance(x, str))
    for ref in shot.get("reference_pictures") or []:
        fp = ref.get("sha256") if isinstance(ref, dict) else None
        if not fp or str(fp) not in known:
            raise PT.PromptTemplateError(
                "PICTURE_REFERENCE_MISSING",
                "reference %r is not in the lock file"
                % (ref.get("path") if isinstance(ref, dict) else ref))

    # 1. Length. Over the cap trims the shot's own part (background first,
    #    action last); a locked block is never trimmed.
    prompt, shot_part = _fit_cap(shot, blocks, shot_part, hi, role_text)
    n = len(prompt)
    if n < lo:
        thin = shot.get("thin_fields") or []
        raise PT.PromptTemplateError(
            "PICTURE_PROMPT_BELOW_FLOOR",
            "%d < %d; the spec is thin in: %s. Supply those facts; never pad."
            % (n, lo, ", ".join(thin) if thin else "(fields not named)"))
    if n > hi:
        raise PT.PromptTemplateError(
            "PICTURE_PROMPT_ABOVE_CAP",
            "%d > %d after trimming the shot's own part" % (n, hi))
    if provider == AGNES_IMAGE and _padded(prompt):
        raise PT.PromptTemplateError(
            PICTURE_PROMPT_PADDED,
            "the prompt repeats filler (Skill 63 padding test); never pad")

    # N-34: the stamp's shape matches prompt_templates.style_stamp (a single
    # block_sha256), so the dispatcher reads one shape on both prompt paths.
    # The picture lock's look block is the stamped block; the per-block hashes
    # ride along for the builder's own accounting.
    version = lock.get("version") or lock.get("lock_version")
    block_sha = {k: _sha(v) for k, v in blocks}
    look_block = dict(blocks).get("look") or ""
    stamp = {"lock_version": version,
             "block_sha256": _sha(look_block) if look_block else "",
             "block_sha256_by_block": block_sha,
             "prompt_sha256": _sha(prompt)}
    if frame_role:
        stamp["frame_role"] = frame_role
    stamp["band"] = {"provider": provider, "floor": lo, "target": target, "cap": hi,
                     "source": band_source}
    return {"prompt": prompt, "chars": n, "stamp": stamp}


def _fit_cap(shot, blocks, shot_part, cap, role_text=""):
    """Trim the shot's own part, background detail first and action last."""
    fixed = "\n\n".join("%s: %s" % (k.replace("_", " ").title(), v)
                        for k, v in blocks)
    optional = [str(x).strip() for x in (shot.get("trim_order") or [])
                if str(x).strip()]
    cur = shot_part
    tail = ("\n\nFrame role: " + role_text) if role_text else ""
    prompt = fixed + "\n\nShot: " + cur + tail
    for piece in optional:            # caller order: background detail first
        if len(prompt) <= cap:
            break
        if piece and piece in cur:
            cur = cur.replace(piece, "", 1).strip()
            cur = " ".join(cur.split())
            prompt = fixed + "\n\nShot: " + cur + tail
    return prompt, cur


def build(shot, lock, mode=None, root=None, frame_role=None, provider=None):
    """Convenience wrapper: the result, or the refusal dict (never raised).

    Mirrors make_h3_request.build's ``(value, refusal)`` shape so a caller can
    branch without try/except.
    """
    try:
        return assemble(shot, lock, mode=mode, root=root,
                        frame_role=frame_role, provider=provider), None
    except PT.PromptTemplateError as exc:
        return None, {"reason_code": getattr(exc, "code", "PICTURE_PROMPT"),
                      "detail": str(exc)}


if __name__ == "__main__":
    # One runnable check: a padded prompt refuses, a full one stamps clean.
    lock = {"version": 3,
            "blocks": {"look": "clearly animated 3D, soft light",
                       "identity": "same face as the reference pictures"},
            "fingerprints": ["abc123"],
            "banned_words": ["photoreal"]}
    thin = {"shot_part": "She turns toward the window.",
            "thin_fields": ["composition", "lens_light"]}
    out, refusal = build(thin, lock)
    assert out is None and refusal["reason_code"] == "PICTURE_PROMPT_BELOW_FLOOR", refusal
    full = {"shot_part": "She turns toward the window. " + "The kitchen is still. " * 900,
            "reference_pictures": [{"path": "key.png", "sha256": "abc123"}],
            "text_on_screen": [{"object": "diploma", "lines": ["Bachelor of Science"]}]}
    full["shot_part"] += 'The diploma reads exactly "Bachelor of Science".'
    res, refusal = build(full, lock)
    assert refusal is None and res["chars"] >= 19000, (refusal, res and res["chars"])
    assert res["stamp"]["lock_version"] == 3 and "look" in res["stamp"]["block_sha256_by_block"]
    bad = dict(full, shot_part=full["shot_part"] + " a photoreal frame")
    _, refusal = build(bad, lock)
    assert refusal and refusal["reason_code"] == "STYLE_WORD_BANNED", refusal
    print("prompt_builder self-check: OK")

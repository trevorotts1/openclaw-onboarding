#!/usr/bin/env python3
"""restore-dept-tools-md.py - undo OpenClaw doctor's TOOLS.md -> AGENTS.md merge
in DEPARTMENT agent workspaces, so each department agent gets its own TOOLS.md
back and its AGENTS.md goes back to the box's template.

WHY
---
OpenClaw 2026.11+ `openclaw doctor --fix` runs a "TOOLS.md migration" on every
registered agent workspace whose TOOLS.md is a plain file: it archives the
file to <state-dir>/backups/tools-md-migration/<agentId>-<sha256>.md, inserts
its whole text into AGENTS.md under `### Local notes (migrated from TOOLS.md)`
and (usually) deletes TOOLS.md. In the Zero-Human-Workforce file model every
department's AGENTS.md and TOOLS.md are byte copies of the box's canonical
files (update-skills.sh link_shared_core_files), so the merge pastes the
~30 KB shared TOOLS.md into every department AGENTS.md: measured on the
operator Mac mini 2026-12-06, department AGENTS.md went 137 KB -> 168 KB, and a
department that had been merged on an earlier doctor run as well carried two
copies. On a Docker client box TOOLS.md was deleted outright in 10 folders.

WHAT THIS DOES (per DEPARTMENT workspace; every other agent is left alone)
---------------------------------------------------------------------------
 1. Loads the doctor archive. A backup is trusted only when the sha256 in its
    file name equals the sha256 of its content, and only for an agent id that
    is registered to that workspace (the doctor names the file after the
    workspace's agent id).
 2. Finds that backup's text in AGENTS.md exactly where and how the doctor
    inserted it: right after the `### Local notes (migrated from TOOLS.md)`
    heading, with the doctor's own spacing. Text that is not found there is
    never touched. Repeated doctor runs are undone one by one.
 3. TOOLS.md: restored as the workspace's own file from the newest verified
    merged copy (exact bytes, AGENTS.md's mode and owner) when it is missing.
    A TOOLS.md that is already there and identical is left as is. One that is
    there and DIFFERENT is kept, and only when every line of the merged text is
    already in it or in the canonical TOOLS.md; otherwise the workspace is a
    CONFLICT and nothing in it is written.
 4. AGENTS.md: rebuilt as a byte copy of the box's canonical AGENTS.md (the
    template update-skills.sh link_shared_core_files copies into every
    department) when everything left after step 2 is template text (every
    blank-line block is in the canonical file, as is or after the doctor's own
    legacy-wording rewrite). When something else is left, AGENTS.md is
    written back WITHOUT the doctor's insertions only (exactly what it was
    before doctor) and reported as `template-drift`; the roll's
    link_shared_core_files step, which runs after this one, decides those
    blocks under its own rulebook.
 5. Every write is atomic (same-folder temp file + rename) and read back by
    sha256. TOOLS.md is written before AGENTS.md, so a failure never leaves
    the notes only in the archive.

NEVER TOUCHED: the canonical (main) workspace and its AGENTS.md, <oc-root>/
workspace itself, any agent that is not a department (not under a
`departments` folder and not a `dept-*` id), nested workflow micro-agents,
symlinked AGENTS.md/TOOLS.md, IDENTITY/SOUL/USER/MEMORY, the archive itself
(read only), openclaw.json, models, credentials, channels. No gateway restart.

Idempotent: a second run finds the AGENTS.md already at the template (or
already without insertions) and TOOLS.md present, and writes nothing.

MODES
  --check      (default) report only, write nothing. rc 0 nothing to do, 1 work pending.
  --apply      do it. rc 0 done (or nothing to do).
  --inventory  per department workspace: AGENTS.md/TOOLS.md size + sha256,
               heading count, verified doctor merges. Writes nothing. rc 0.
  rc 3 = at least one workspace was a conflict or a write failed (others done).
  rc 2 = cannot run (no config, unreadable config, no canonical AGENTS.md).

Stdlib only; Python 3.8+. Mac, Docker VPS and Contabo alike.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from typing import Dict, List, Optional, Tuple

HEADING = "### Local notes (migrated from TOOLS.md)"
BACKUP_RE = re.compile(r"^(?P<agent>.+)-(?P<sha>[0-9a-f]{64})\.md$")
MAX_BACKUP_BYTES = 8 * 1024 * 1024
MAX_UNDO = 64

# OpenClaw src/commands/doctor-tools-md-migration.ts LEGACY_AGENTS_TOOLS_GUIDANCE_REWRITES
# (2026.11.3 / 2026.12.3). Used only to recognise the doctor's rewritten
# wording as template text; this script never writes it.
LEGACY_REWRITES = [
    ("Skills provide your tools. When you need one, check its `SKILL.md`. Keep local notes "
     "(camera names, SSH details, voice preferences) in `TOOLS.md`.",
     "Skills define how tools work. Keep environment-specific local notes in this section."),
    ("- Keep environment-specific notes in `TOOLS.md` (notes for skills).",
     "- Keep environment-specific notes in this file's `## Tools` section."),
    ("- Keep environment-specific notes in `TOOLS.md` (Notes for Skills).",
     "- Keep environment-specific notes in this file's `## Tools` section."),
    ("- You learn a lesson -> update `AGENTS.md`, `TOOLS.md`, or the relevant skill.",
     "- You learn a lesson -> update `AGENTS.md` or the relevant skill."),
    ("- When you learn a lesson → update AGENTS.md, TOOLS.md, or the relevant skill",
     "- When you learn a lesson → update AGENTS.md or the relevant skill"),
    ("Skills 提供你的工具。当你需要某个工具时，"
     "查看它的 `SKILL.md`。在 `TOOLS.md` 中保存本地笔记"
     "（摄像头名称、SSH 详情、语音偏好等）。",
     "Skills 定义工具的使用方式。请将环境特定的"
     "本地笔记保存在本节中。"),
]

_LINE_RE = re.compile(r"[^\n\r  ]*(?:\n|\Z)")
_FENCE_OPEN = re.compile(r"^\s*(`{3,}|~{3,})")
_FENCE_CLOSE = re.compile(r"^\s*(`{3,}|~{3,})\s*$")
_HEAD = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


# --------------------------------------------------------------------------
# Doctor behaviour, ported (only to RECOGNISE what doctor wrote)
# --------------------------------------------------------------------------
def _spacing(text: str) -> str:
    """appendWithSpacing's separator after `text`."""
    if text.endswith("\n\n"):
        return ""
    if text.endswith("\n"):
        return "\n"
    return "\n\n"


def _find_tools_section(text: str) -> Optional[Tuple[int, int]]:
    pos = 0
    heading_end = 0
    fence = None
    for line in _LINE_RE.findall(text):
        if line == "":
            continue
        bare = line[:-1] if line.endswith("\n") else line
        m_open = _FENCE_OPEN.match(bare)
        m_close = _FENCE_CLOSE.match(bare)
        if m_open and fence is None:
            fence = (m_open.group(1)[0], len(m_open.group(1)))
        elif m_close and fence is not None and m_close.group(1)[0] == fence[0] \
                and len(m_close.group(1)) >= fence[1]:
            fence = None
        elif fence is None:
            m = _HEAD.match(bare)
            if m:
                level = len(m.group(1))
                if heading_end > 0 and level <= 2:
                    return heading_end, pos
                if level == 2 and m.group(2).strip().lower() == "tools":
                    heading_end = pos + len(line)
        pos += len(line)
    return (heading_end, len(text)) if heading_end > 0 else None


def doctor_rewrite(text: str) -> str:
    """rewriteLegacyAgentsToolsGuidance + ensureLocalNotesHeading."""
    out = text
    for old, new in LEGACY_REWRITES:
        out = out.replace(old, new)
    if out == text:
        return text
    sec = _find_tools_section(out)
    if not sec:
        return out
    if re.search(r"^###\s+Local notes(?:\s|$)", out[sec[0]:sec[1]], re.I | re.M):
        return out
    return out[:sec[0]] + "\n### Local notes\n" + out[sec[0]:]


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: str) -> str:
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return ""


def read_text(path: str) -> Optional[str]:
    try:
        with open(path, "rb") as fh:
            data = fh.read()
        return data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def blocks(text: str) -> List[str]:
    out, cur = [], []
    for line in text.splitlines():
        if line.strip() == "":
            if cur:
                out.append("\n".join(cur).strip())
                cur = []
        else:
            cur.append(line)
    if cur:
        out.append("\n".join(cur).strip())
    return [b for b in out if b]


def sanitize_agent_id(agent_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", agent_id)


def atomic_write(path: str, text: str, mode: int, owner: Optional[Tuple[int, int]]) -> bool:
    tmp = "%s.tmp-restore-tools-%d" % (path, os.getpid())
    data = text.encode("utf-8")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        if owner is not None and os.geteuid() == 0:
            os.chown(tmp, owner[0], owner[1])
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False
    return sha256_file(path) == hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------
# box resolution
# --------------------------------------------------------------------------
def resolve_oc_root(arg: Optional[str]) -> str:
    if arg:
        return os.path.abspath(os.path.expanduser(arg))
    # K1: honour the given box root (env pin) before any live fallback, so
    # a copy run never reads/writes the real home's config.
    for key in ("OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG"):
        pinned = os.environ.get(key, "").strip()
        if pinned:
            return os.path.abspath(os.path.expanduser(pinned))
    if os.path.isfile("/data/.openclaw/openclaw.json"):
        return "/data/.openclaw"
    return os.path.expanduser("~/.openclaw")


def agent_workspaces(cfg: dict) -> List[Tuple[str, str]]:
    """[(agent id, workspace path)] from agents.entries{} and agents.list[]."""
    agents = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    out = []
    ent = agents.get("entries")
    if isinstance(ent, dict):
        for aid, body in ent.items():
            if isinstance(body, dict) and isinstance(body.get("workspace"), str) and body["workspace"].strip():
                out.append((str(aid), body["workspace"].strip()))
    lst = agents.get("list")
    if isinstance(lst, list):
        for body in lst:
            if isinstance(body, dict) and isinstance(body.get("id"), str) \
                    and isinstance(body.get("workspace"), str) and body["workspace"].strip():
                out.append((body["id"], body["workspace"].strip()))
    return out


def _given_pin() -> str:
    for key in ("OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG"):
        v = os.environ.get(key, "").strip()
        if v:
            return os.path.abspath(os.path.expanduser(v))
    return ""


def _bound_home(root: str) -> str:
    r = os.path.normpath(root)
    return os.path.dirname(r) if os.path.basename(r) == ".openclaw" else r


def retarget_workspace(path: str, root: str) -> Optional[str]:
    """K3: retarget a config workspace under the given root, or None.

    A copied openclaw.json names the LIVE clawd; under a pin whose bound home
    differs from the process HOME that path must never be read/written.
    Candidates mirror platform/common.sh oc_retarget_workspace: existing
    <root>/<base>, <bound>/<base>, <root>/workspace,
    <bound>/.openclaw/workspace — an AGENTS.md-bearing dir wins. Returns the
    path unchanged when it is already inside the bound root, or when the
    bound home IS the process home (a live run, pin == home spelling)."""
    pin = _given_pin()
    if not pin:
        return path
    root = root or pin
    bound = _bound_home(pin)
    p = os.path.normpath(os.path.expanduser(path))
    rp, rroot, rbound = os.path.realpath(p), os.path.realpath(root), os.path.realpath(bound)
    if rp == rroot or rp.startswith(rroot + os.sep):
        return path
    home = os.path.realpath(os.path.expanduser("~"))
    if rp == rbound or rp.startswith(rbound + os.sep):
        if rbound == home:
            return path
    base = os.path.basename(p)
    cands = [os.path.join(root, base), os.path.join(bound, base),
             os.path.join(root, "workspace"),
             os.path.join(bound, ".openclaw", "workspace")]
    # Suffix preservation: a department workspace inside the live clawd
    # (…/clawd/departments/marketing) maps segment-wise onto the copy
    # (…/A/clawd/departments/marketing), not by basename alone.
    parts = [seg for seg in p.split(os.sep) if seg]
    for i in range(len(parts)):
        tail = os.path.join(*parts[i:]) if i < len(parts) else ""
        if not tail:
            continue
        for pre in (root, bound):
            cand = os.path.join(pre, tail)
            if cand not in cands and os.path.isdir(cand):
                cands.append(cand)
            cand2 = os.path.join(pre, "clawd", tail)
            if cand2 not in cands and os.path.isdir(cand2):
                cands.append(cand2)
    best, best_score = None, -1
    for cand in cands:
        if not os.path.isdir(cand):
            continue
        score = 1 if os.path.isfile(os.path.join(cand, "AGENTS.md")) else 0
        if score > best_score:
            best, best_score = cand, score
    if best is None:
        return None
    print("  [tools-md-restore] pinned workspace retarget: %s -> %s (box root pin %s; bound home %s differs from HOME %s)"
          % (p, best, pin, bound, home), file=sys.stderr)
    return best


def resolve_canon(cfg: dict, oc_root: str, arg: Optional[str]) -> str:
    """Same order as update-skills.sh oc_resolve_workspace_announced."""
    if arg:
        # K3: an explicit --canon-dir outside the bound root retargets too;
        # the updater passes its already-retargeted resolver value, so this
        # is a no-op there and guards direct CLI use.
        got = retarget_workspace(os.path.expanduser(arg), oc_root)
        return got if got is not None else os.path.expanduser(arg)
    agents = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    ent = agents.get("entries") if isinstance(agents.get("entries"), dict) else {}
    main = ent.get("main")
    raw = None
    if isinstance(main, dict) and isinstance(main.get("workspace"), str) and main["workspace"].strip():
        raw = main["workspace"].strip()
    else:
        for body in agents.get("list") or []:
            if isinstance(body, dict) and body.get("id") == "main" and isinstance(body.get("workspace"), str) \
                    and body["workspace"].strip():
                raw = body["workspace"].strip()
                break
        if raw is None:
            dfl = agents.get("defaults") if isinstance(agents.get("defaults"), dict) else {}
            if isinstance(dfl.get("workspace"), str) and dfl["workspace"].strip():
                raw = dfl["workspace"].strip()
    if raw is None:
        return os.path.join(oc_root, "workspace")
    got = retarget_workspace(os.path.expanduser(raw), oc_root)
    if got is None:
        print("  [tools-md-restore] pinned canonical workspace %s is outside bound home %s with no copy equivalent under %s -- REFUSING to follow it (K3 pin containment); nothing done"
              % (raw, _bound_home(_given_pin() or oc_root), oc_root), file=sys.stderr)
        return os.path.expanduser(raw)  # caller fails closed on missing AGENTS.md only when retarget missing; see main guard
    return got


def is_department(real: str, ids: List[str]) -> bool:
    if "/workflows/" in real and "/agents/" in real.split("/workflows/", 1)[1]:
        return False
    parts = real.split(os.sep)
    return "departments" in parts or any(i.startswith("dept-") for i in ids)


def load_backups(backup_dir: str) -> Dict[str, List[dict]]:
    """sanitized agent id -> [{content, path, mtime}], content sha-verified."""
    out: Dict[str, List[dict]] = {}
    try:
        names = sorted(os.listdir(backup_dir))
    except OSError:
        return out
    for name in names:
        m = BACKUP_RE.match(name)
        if not m:
            continue
        p = os.path.join(backup_dir, name)
        try:
            st = os.lstat(p)
        except OSError:
            continue
        if not os.path.isfile(p) or os.path.islink(p) or st.st_size > MAX_BACKUP_BYTES:
            continue
        text = read_text(p)
        if text is None or sha256_text(text) != m.group("sha"):
            continue  # name/content mismatch: never trusted
        if not text.strip():
            continue
        out.setdefault(m.group("agent"), []).append({"content": text, "path": p, "mtime": st.st_mtime})
    return out


# --------------------------------------------------------------------------
# the undo
# --------------------------------------------------------------------------
def _unseparate(before: str, at_eof: bool) -> str:
    """Undo appendWithSpacing's separator in front of a doctor-created block.
    Doctor wrote e + _spacing(e) + block; e ends a line. Mid-file e normally
    ends with a blank line (no separator added); at end of file e normally
    ends with one newline (one added). Off by at most one blank line, never
    text: everything is still compared against the template afterwards."""
    if at_eof and before.endswith("\n\n"):
        return before[:-1]
    return before


def strip_once(text: str, candidates: List[dict]) -> Optional[Tuple[str, dict]]:
    """Remove ONE doctor insertion, newest first. Candidates are tried newest
    first, so of two equal-looking archive copies the newer one is used.

    Doctor inserts the TOOLS.md text right after the FIRST heading when the
    heading already exists (heading + "\n\n" + text + spacing), otherwise it
    creates heading + "\n\n" + text at the end of the `## Tools` section, or
    appends "## Tools\n\n" + that at the end of the file. A heading whose
    own line ending is gone after the text is removed was created by that
    insertion, so it goes too."""
    start = 0
    while True:
        i = text.find(HEADING, start)
        if i < 0:
            return None
        head_end = i + len(HEADING)
        before, after = text[:i], text[head_end:]
        for c in candidates:
            t = c["content"]
            ins = "\n\n" + t + _spacing(t)
            if after.startswith(ins) and len(after) > len(ins):
                rest = after[len(ins):]
            elif after == "\n\n" + t:
                rest = ""
            else:
                continue
            if rest.startswith("\n"):
                return before + HEADING + rest, c          # heading existed before
            if rest == "" and before.endswith("## Tools\n\n") \
                    and _find_tools_section(before[:-len("## Tools\n\n")]) is None:
                before = before[:-len("## Tools\n\n")]  # doctor appended the section too
            return _unseparate(before, rest == "") + rest, c
        start = head_end


def is_template(residue: str, canon_variants: List[str]) -> Tuple[bool, List[str]]:
    if residue in canon_variants:
        return True, []
    allowed = {HEADING, "## Tools", "### Local notes"}
    extra = []
    for b in blocks(residue):
        if b in allowed or any(b in v for v in canon_variants):
            continue
        extra.append(b)
    return not extra, extra


def covered(text: str, pools: List[str]) -> bool:
    return all(any(b in p for p in pools) for b in blocks(text))


def plan_workspace(ws: dict, canon_agents: str, canon_variants: List[str], canon_tools: str,
                   backups: Dict[str, List[dict]]) -> dict:
    real = ws["real"]
    res = {"workspace": real, "agents": ws["ids"], "status": "clean", "agents_md": "untouched",
           "tools_md": "untouched", "merges_undone": 0, "detail": ""}
    apath = os.path.join(real, "AGENTS.md")
    if os.path.islink(apath) or not os.path.isfile(apath):
        res.update(status="skip", detail="AGENTS.md missing or not a plain file")
        return res
    text = read_text(apath)
    if text is None:
        res.update(status="skip", detail="AGENTS.md unreadable or not UTF-8")
        return res
    if HEADING not in text:
        return res
    cands = []
    for aid in ws["ids"]:
        cands.extend(backups.get(sanitize_agent_id(aid), []))
    cands.sort(key=lambda c: (-c["mtime"], -len(c["content"])))
    if not cands:
        res.update(status="clean", detail="heading present, no archived TOOLS.md for this agent")
        return res
    residue, undone = text, []
    for _ in range(MAX_UNDO):
        hit = strip_once(residue, cands)
        if not hit:
            break
        residue = hit[0]
        undone.append(hit[1])
    if not undone:
        res.update(detail="heading present, no verified doctor insertion (template text)")
        return res
    res["merges_undone"] = len(undone)
    res["backups_used"] = sorted({os.path.basename(c["path"]) for c in undone})
    newest = max(undone, key=lambda c: c["mtime"])
    res["tools_source"] = newest["path"]

    # AGENTS.md target
    template_ok, extra = is_template(residue, canon_variants)
    if template_ok:
        target = canon_agents
        res["agents_md_basis"] = "canonical"
    else:
        target = residue
        res["agents_md_basis"] = "pre-doctor"
        res["template_drift_blocks"] = len(extra)

    # TOOLS.md decision
    tpath = os.path.join(real, "TOOLS.md")
    tools_write = None
    if os.path.lexists(tpath):
        cur = read_text(tpath) if os.path.isfile(tpath) else None
        if cur is not None and cur == newest["content"]:
            res["tools_md"] = "present-identical"
        elif cur is not None and all(covered(c["content"], [cur, canon_tools]) for c in undone):
            res["tools_md"] = "present-kept"
        else:
            res.update(status="conflict", agents_md="untouched", tools_md="untouched",
                       detail="TOOLS.md exists and does not hold the merged notes; nothing written")
            return res
    else:
        tools_write = newest["content"]
        res["tools_md"] = "restore"
    older = [c for c in undone if c is not newest and not covered(c["content"], [newest["content"], canon_tools])]
    if older:
        res["older_merges_kept_in_archive_only"] = sorted({c["path"] for c in older})

    res["agents_md"] = "rewrite" if target != text else "unchanged"
    res["status"] = "pending" if (tools_write is not None or target != text) else "already"
    res["_target"] = target
    res["_tools"] = tools_write
    res["_agents_path"] = apath
    res["_tools_path"] = tpath
    return res


def apply_plan(res: dict) -> None:
    apath, tpath = res["_agents_path"], res["_tools_path"]
    st = os.stat(apath)
    owner = (st.st_uid, st.st_gid)
    mode = st.st_mode & 0o7777
    if res["_tools"] is not None:
        if os.path.lexists(tpath) or not atomic_write(tpath, res["_tools"], mode, owner):
            res.update(status="failed", detail="TOOLS.md restore failed; AGENTS.md not touched")
            return
        res["tools_md"] = "restored"
    if res["agents_md"] == "rewrite":
        if not atomic_write(apath, res["_target"], mode, owner):
            res.update(status="failed", detail="AGENTS.md write failed (TOOLS.md %s)" % res["tools_md"])
            return
        res["agents_md"] = "rebuilt-from-canonical" if res["agents_md_basis"] == "canonical" \
            else "doctor-insertions-removed"
    res["status"] = "done"


def inventory_row(ws: dict, backups: Dict[str, List[dict]], canon_sha: str) -> dict:
    real = ws["real"]
    row = {"workspace": real, "agents": ws["ids"]}
    for f in ("AGENTS.md", "TOOLS.md"):
        p = os.path.join(real, f)
        if os.path.isfile(p):
            row[f] = {"bytes": os.path.getsize(p), "sha256": sha256_file(p), "symlink": os.path.islink(p)}
        else:
            row[f] = None
    text = read_text(os.path.join(real, "AGENTS.md")) or ""
    row["migrated_headings"] = text.count(HEADING)
    cands = []
    for aid in ws["ids"]:
        cands.extend(backups.get(sanitize_agent_id(aid), []))
    cands.sort(key=lambda c: (-c["mtime"], -len(c["content"])))
    n, residue = 0, text
    while cands and n < MAX_UNDO:
        hit = strip_once(residue, cands)
        if not hit:
            break
        residue, n = hit[0], n + 1
    row["verified_doctor_merges"] = n
    row["agents_md_is_canonical"] = bool(row["AGENTS.md"]) and row["AGENTS.md"]["sha256"] == canon_sha
    return row


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true")
    g.add_argument("--apply", action="store_true")
    g.add_argument("--inventory", action="store_true")
    ap.add_argument("--oc-root")
    ap.add_argument("--config")
    ap.add_argument("--canon-dir")
    ap.add_argument("--backup-dir")
    ap.add_argument("--json", action="store_true", help="print one JSON document instead of lines")
    a = ap.parse_args(argv)

    oc_root = resolve_oc_root(a.oc_root)
    cfg_path = a.config or os.path.join(oc_root, "openclaw.json")
    try:
        with open(cfg_path, encoding="utf-8") as fh:
            cfg = json.load(fh)
        if not isinstance(cfg, dict):
            raise ValueError("not an object")
    except (OSError, ValueError) as exc:
        print("restore-dept-tools-md: cannot read %s (%s); nothing done" % (cfg_path, exc), file=sys.stderr)
        return 2
    state_dir = os.environ.get("OPENCLAW_STATE_DIR") or oc_root
    backup_dir = a.backup_dir or os.path.join(state_dir, "backups", "tools-md-migration")
    canon_dir = resolve_canon(cfg, oc_root, a.canon_dir)
    # K3 fail-closed: under a pin, a canon that retarget_workspace could not
    # place under the bound root must refuse, never fall through to live.
    if _given_pin():
        _canon_checked = retarget_workspace(canon_dir, oc_root)
        if _canon_checked is None:
            print("restore-dept-tools-md: pinned canonical workspace %s has no copy equivalent under %s; nothing done (K3 pin containment, fail-closed)" % (canon_dir, oc_root), file=sys.stderr)
            return 2
        canon_dir = _canon_checked
    canon_real = os.path.realpath(canon_dir)
    canon_agents = read_text(os.path.join(canon_real, "AGENTS.md"))
    if not a.inventory and not (canon_agents and canon_agents.strip()):
        print("restore-dept-tools-md: canonical AGENTS.md at %s is missing, empty or unreadable; "
              "nothing done (fail-closed)" % canon_real, file=sys.stderr)
        return 2
    canon_agents = canon_agents or ""
    canon_tools = read_text(os.path.join(canon_real, "TOOLS.md")) or ""
    canon_variants = [canon_agents, doctor_rewrite(canon_agents)]

    never = {canon_real, os.path.realpath(os.path.join(oc_root, "workspace"))}
    by_real: Dict[str, List[str]] = {}
    for aid, wsp in agent_workspaces(cfg):
        p = os.path.expanduser(wsp)
        if not os.path.isabs(p):
            p = os.path.join(oc_root, p)
        # K3: an absolute registered workspace outside the bound root retargets
        # to its copy equivalent (relative paths are already under oc_root);
        # no equivalent means the entry is skipped loudly, never written.
        if _given_pin():
            _checked = retarget_workspace(p, oc_root)
            if _checked is None:
                print("  [tools-md-restore] pinned workspace for agent %s has no copy equivalent under %s: %s -- skipped (K3 pin containment)" % (aid, oc_root, p), file=sys.stderr)
                continue
            p = _checked
        if not os.path.isdir(p):
            continue
        by_real.setdefault(os.path.realpath(p), []).append(aid)
    main_real = {r for r, ids in by_real.items() if "main" in ids}
    workspaces, skipped_non_dept = [], []
    for real in sorted(by_real):
        ids = by_real[real]
        if real in never or real in main_real:
            continue
        if not is_department(real, ids):
            skipped_non_dept.append(real)
            continue
        workspaces.append({"real": real, "ids": ids})

    backups = load_backups(backup_dir)
    if a.inventory:
        canon_sha = sha256_file(os.path.join(canon_real, "AGENTS.md"))
        rows = [inventory_row(w, backups, canon_sha) for w in workspaces]
        doc = {"oc_root": oc_root, "canon": canon_real, "backup_dir": backup_dir,
               "canonical_agents_sha256": sha256_file(os.path.join(canon_real, "AGENTS.md")),
               "canonical_tools_sha256": sha256_file(os.path.join(canon_real, "TOOLS.md")),
               "department_workspaces": rows, "non_department_not_touched": skipped_non_dept}
        print(json.dumps(doc, indent=1, sort_keys=True))
        return 0

    results = []
    for w in workspaces:
        r = plan_workspace(w, canon_agents, canon_variants, canon_tools, backups)
        if a.apply and r["status"] == "pending":
            apply_plan(r)
        results.append(r)

    counts: Dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    public = [{k: v for k, v in r.items() if not k.startswith("_")} for r in results]
    if a.json:
        print(json.dumps({"mode": "apply" if a.apply else "check", "canon": canon_real,
                          "backup_dir": backup_dir, "counts": counts, "workspaces": public,
                          "non_department_not_touched": skipped_non_dept}, indent=1, sort_keys=True))
    else:
        for r in public:
            if r["status"] in ("clean", "already"):
                continue
            print("  [tools-md-restore] %-8s %s agents_md=%s tools_md=%s merges=%d%s" % (
                r["status"], r["workspace"], r["agents_md"], r["tools_md"], r["merges_undone"],
                (" (" + r["detail"] + ")") if r.get("detail") else ""))
        print("  [tools-md-restore] %s: department workspaces=%d %s; non-department agents not touched=%d" % (
            "apply" if a.apply else "check", len(results),
            " ".join("%s=%d" % kv for kv in sorted(counts.items())) or "none", len(skipped_non_dept)))
    if counts.get("conflict") or counts.get("failed"):
        return 3
    if not a.apply and counts.get("pending"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

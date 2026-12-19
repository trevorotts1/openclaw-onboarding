#!/usr/bin/env python3
"""Role playbooks and how-to.md files shipped in this repo may never be placeholders.

Why this exists: the library gate (scripts/health/library-gate-check.sh) fails a whole
box update when any role playbook or role how-to.md is empty, thin (under 3072 bytes) or
still carries installer placeholder text, or when a role folder has no how-to.md at all.
On the operator box a library template that was 230 bytes under the floor could never be
filled into a role, and 12 playbooks failed the gate on every box that rolled.

This guard judges the SAME rule on what the repo ships, so the problem is caught at the
pull request instead of on every client box:

  1. every role listed in role-library/_index.json exists, is at least 3072 bytes and
     carries no placeholder signature in its first 600 bytes;
  2. every committed how-to.md (not a symbolic link) meets the same two tests;
  3. every committed role folder (holds IDENTITY.md and an SOP/ folder) holds a how-to.md,
     except a roles--from-<old-department> folder: that is a CONTAINER of flat role
     documents (like roles/), so each role document inside it (every .md that is not one
     of the old department's scaffold files) must meet the same two tests instead.
     The gate treats the folder that way, and the repair never moves it.

The signature list and the two thresholds are copied from library-gate-check.sh and are
cross-checked against it below, so this guard can never drift looser than the gate.

Run: python3 tests/unit/role-library-howto-completeness.test.py
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "scripts" / "health" / "library-gate-check.sh"
INDEX = ROOT / "23-ai-workforce-blueprint" / "templates" / "role-library" / "_index.json"
MIN_BYTES = 3072
HEAD = 600
SIG = re.compile(
    r"PENDING\W{0,4}FILL FROM LIBRARY"
    r"|how-to\.md \(stub\)"
    r"|to be personalized based on research"
    r"|\[\s*step\s+\d+\s*[-–—]\s*to be personalized"
    r"|\[ROUTED\W{1,6}WORK HANDLED BY GENERAL-TASK\]",
    re.IGNORECASE)


ROLES_FROM = re.compile(r"^roles--from-.+", re.IGNORECASE)
SCAFFOLD = {"AGENTS.md", "TOOLS.md", "USER.md", "IDENTITY.md", "SOUL.md", "MEMORY.md", "HEARTBEAT.md",
            "DREAMS.md", "ROSTER.md", "how-to.md"}


def why_bad(path):
    """Reason the file is not a real playbook, or None."""
    try:
        size = path.stat().st_size
        head = path.read_bytes()[:HEAD].decode("utf-8", "ignore")
    except OSError:
        return "unreadable"
    if size == 0 or not head.strip():
        return "empty"
    if SIG.search(head):
        return "placeholder text"
    if size < MIN_BYTES:
        return "thin (%d bytes, floor %d)" % (size, MIN_BYTES)
    return None


def tracked():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def problems_for_repo():
    found = []
    # 1. the role library index
    index = json.loads(INDEX.read_text(encoding="utf-8"))
    roles = index.get("roles") or []
    if not roles:
        return ["role-library/_index.json lists no roles: the guard has nothing to check"]
    for role in roles:
        rel = role.get("path", "")
        path = INDEX.parent.parent.parent / rel
        if not path.is_file():
            found.append("%s: listed in _index.json but missing" % rel)
            continue
        reason = why_bad(path)
        if reason:
            found.append("%s: %s" % (rel, reason))
    files = tracked()
    # 2. every committed how-to.md
    for rel in files:
        if rel.rsplit("/", 1)[-1] != "how-to.md":
            continue
        path = ROOT / rel
        if path.is_symlink() or not path.is_file():
            continue
        reason = why_bad(path)
        if reason:
            found.append("%s: %s" % (rel, reason))
    # 3. every committed role folder has a how-to.md
    sop_dirs = {rel.rsplit("/SOP/", 1)[0] for rel in files if "/SOP/" in rel}
    for rel in files:
        if rel.endswith("/IDENTITY.md"):
            folder = rel[: -len("/IDENTITY.md")]
            if ROLES_FROM.match(folder.rsplit("/", 1)[-1]):
                continue  # a container of role documents: judged in check 4
            if folder in sop_dirs and not (ROOT / folder / "how-to.md").exists():
                found.append("%s: role folder has no how-to.md" % folder)
    # 4. every role document inside a committed roles--from-* container
    for rel in files:
        parts = rel.split("/")
        if len(parts) < 2 or not ROLES_FROM.match(parts[-2]) or not rel.endswith(".md"):
            continue
        if parts[-1] in SCAFFOLD or "/SOP/" in rel:
            continue
        path = ROOT / rel
        if path.is_symlink() or not path.is_file():
            continue
        reason = why_bad(path)
        if reason:
            found.append("%s: role document in a roles--from-* container: %s" % (rel, reason))
    return sorted(set(found))


def main():
    failures = []

    # Control 1: this guard's thresholds equal the gate's, or it could drift looser.
    gate = GATE.read_text(encoding="utf-8")
    if "MIN_BYTES = %d" % MIN_BYTES not in gate or "HEAD = %d" % HEAD not in gate:
        failures.append("library-gate-check.sh thresholds changed; update MIN_BYTES/HEAD here")
    for needle in ("PENDING\\W{0,4}FILL FROM LIBRARY", "how-to\\.md \\(stub\\)",
                   "to be personalized based on research", "\\[\\s*step\\s+\\d+", "ROUTED\\W{1,6}WORK HANDLED BY GENERAL-TASK"):
        if needle not in gate:
            failures.append("library-gate-check.sh no longer carries signature %r" % needle)

    # Control 2: the judge discriminates (a known-bad and a known-good sample).
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        bad_stub = Path(t) / "a.md"
        bad_stub.write_text("# X how-to.md  [PENDING - FILL FROM LIBRARY]\n" + "x\n" * 3000)
        bad_thin = Path(t) / "b.md"
        bad_thin.write_text("# Real heading\n" + "a real line of procedure.\n" * 20)
        good = Path(t) / "c.md"
        good.write_text("# Real playbook\n" + "a real line of procedure.\n" * 200)
        if why_bad(bad_stub) != "placeholder text" or not (why_bad(bad_thin) or "").startswith("thin") \
                or why_bad(good) is not None:
            failures.append("the judge does not tell a placeholder, a thin file and a real playbook apart")

    # Control 3: the real gate, run on a fixture, treats a roles--from-* folder as a container of
    # role documents: a real document passes, a thin one is named, and no how-to.md is demanded.
    # The fixture department is billing-finance (shipped) rather than alpha:
    # an unmapped top-level name is a client's own department (F2), so its thin
    # files warn instead of failing.
    with tempfile.TemporaryDirectory() as t:
        dd = Path(t) / "departments"
        (dd / "billing-finance" / "00-director-of-billing-finance").mkdir(parents=True)
        (dd / "billing-finance" / "00-director-of-billing-finance" / "how-to.md").write_text("# Director\n" + "a real line of procedure.\n" * 200)
        box = dd / "billing-finance" / "roles--from-old"
        (box / "SOP").mkdir(parents=True)
        (box / "IDENTITY.md").write_text("# Identity\n")
        (box / "01-old-head.md").write_text("# Old head\n" + "a real line of procedure.\n" * 200)

        def run_gate():
            r = subprocess.run(["bash", str(GATE), "--departments-dir", str(dd), "--workspace", t],
                               capture_output=True, text=True, timeout=120)
            return next((l for l in r.stdout.splitlines() if "placeholder-files" in l), r.stdout + r.stderr)

        if "placeholder-files: PASS" not in run_gate():
            failures.append("the gate rejects a roles--from-* container of real role documents")
        (box / "02-thin.md").write_text("too short\n")
        verdict = run_gate()
        if "placeholder-files: FAIL" not in verdict:
            failures.append("the gate does not check the role documents inside a roles--from-* container")

    # Control 4 (QC round 2): a how-to.md inside a roles--from-* container is checked for placeholder
    # text like roles/*.md; devils-advocate/ and intake/ need no how-to.md but their content is still
    # scored; an old department's director document in a container never satisfies the director check.
    with tempfile.TemporaryDirectory() as t:
        dd = Path(t) / "departments"
        real = "# Real playbook\n" + "a real line of procedure.\n" * 200
        # billing-finance is shipped: an unmapped name (alpha) would now warn
        # under F2 instead of failing, which is not what this control tests.
        alpha = dd / "billing-finance"
        (alpha / "00-director-of-billing-finance").mkdir(parents=True)
        (alpha / "00-director-of-billing-finance" / "how-to.md").write_text(real)
        box = alpha / "roles--from-old"
        (box / "SOP").mkdir(parents=True)
        (box / "IDENTITY.md").write_text("# Identity\n")
        (box / "01-old-head.md").write_text(real)
        da = alpha / "devils-advocate"
        da.mkdir()
        (da / "IDENTITY.md").write_text("# Identity\n")
        (da / "SOP.md").write_text(real)
        intake = alpha / "intake"
        intake.mkdir()
        (intake / "IDENTITY.md").write_text("# Identity\n")

        def gate_lines():
            r = subprocess.run(["bash", str(GATE), "--departments-dir", str(dd), "--workspace", t],
                               capture_output=True, text=True, timeout=120)
            return "\n".join(l for l in r.stdout.splitlines() if "placeholder-files" in l or "directors" in l or l.startswith("    -"))

        out = gate_lines()
        if "placeholder-files: PASS" not in out or "directors: PASS" not in out:
            failures.append("the gate demands a how-to.md in devils-advocate/, intake/ or a container: " + out)
        (box / "how-to.md").write_text("# Old how-to\n[Step 1 - to be personalized based on research]\n" + "x\n" * 10)
        out = gate_lines()
        # round 3 F4: a placeholder-text stub warns (never a blocker) but is still named
        if "placeholder-files-custom: WARN" not in out or "roles--from-old/how-to.md (placeholder text)" not in out:
            failures.append("the gate does not check a how-to.md inside a roles--from-* container: " + out)
        (box / "how-to.md").unlink()
        (da / "SOP.md").write_text("too short\n")
        out = gate_lines()
        if "devils-advocate/SOP.md (thin" not in out:
            failures.append("the gate does not score devils-advocate/SOP.md for the size floor: " + out)
        (da / "SOP.md").write_text(real)
        (intake / "how-to.md").write_text("# Intake how-to.md  [PENDING - FILL FROM LIBRARY]\n" + "x\n" * 10)
        out = gate_lines()
        if "intake/how-to.md (placeholder text)" not in out:
            failures.append("the gate does not flag a placeholder how-to.md inside intake/: " + out)
        (intake / "how-to.md").unlink()
        # director check: a department whose only "director" is a document inside an old container
        # (sales is shipped: an unmapped top-level name would warn under F2, not fail)
        beta = dd / "sales"
        (beta / "01-analyst").mkdir(parents=True)
        (beta / "01-analyst" / "how-to.md").write_text(real)
        (beta / "roles--from-old" ).mkdir()
        (beta / "roles--from-old" / "01-director-of-old-things.md").write_text(real)
        out = gate_lines()
        if "directors: FAIL" not in out or "sales" not in out:
            failures.append("an old department's director document inside a container satisfied the director check: " + out)

    # Control 5 (QC round 2): the gate and the no-argument repair resolve the SAME departments tree.
    with tempfile.TemporaryDirectory() as t:
        root = Path(t) / "oc"
        company = Path(t) / "co"
        (root / "workspace" / "departments" / "alpha" / "01-role").mkdir(parents=True)
        (company / "departments" / "alpha" / "01-role").mkdir(parents=True)
        (root / "workspace" / "departments" / "alpha" / "01-role" / "how-to.md").write_text(
            "# Role how-to.md  [PENDING - FILL FROM LIBRARY]\n")
        env = dict(os.environ, OPENCLAW_ROOT=str(root), HOME=t, PYTHONDONTWRITEBYTECODE="1")
        script = ROOT / "23-ai-workforce-blueprint" / "scripts" / "repair" / "repair-placeholder-sops.py"
        r = subprocess.run([sys.executable, str(script), "--dry-run"], capture_output=True, text=True, env=env, timeout=120)
        want = str(root / "workspace" / "departments")
        if "departments tree: %s (gate rule" % want not in r.stdout:
            failures.append("the no-argument repair does not work on the tree the gate checks: " + (r.stdout + r.stderr)[-400:])

    # The real check.
    failures.extend(problems_for_repo())

    if failures:
        print("FAIL: %d problem(s)" % len(failures), file=sys.stderr)
        for f in failures[:80]:
            print("  - " + f, file=sys.stderr)
        return 1
    print("PASS: every role playbook and how-to.md in the repo is real, at least %d bytes, and every role folder has one" % MIN_BYTES)
    return 0


if __name__ == "__main__":
    sys.exit(main())

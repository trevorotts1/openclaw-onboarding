"""Z15 · the ONE scripts-dir / helper decision.

Guards the shared resolver (presentation-resolve-scripts.sh) and the thin
callers that now defer to it: the canonical door, Skill 51 bin/presentation, the
schedule lib and deck-intake-driver.py.

Why this exists (ZH-015): a grouped company had a working engine on disk and was
still told to install it again, because four callers each carried their own
existence check and only one of them knew every accepted home. The resolver is
now the single decision. These tests pin the ORDER, the conflict rule, the
containment rule and the partial-engine refusal — the four things a future
"small fix" to any one caller is most likely to re-break.

Run: python3 -m pytest tests/test_z15_one_resolver.py -q
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent
RESOLVER = _SCRIPTS_DIR / "presentation-resolve-scripts.sh"
ENTRY = _SCRIPTS_DIR / "presentation-canonical-entry.sh"

_ENGINE = ("build_deck.py", "run_signature_deck.py")


def _make_engine(d: Path) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    for name in _ENGINE:
        (d / name).write_text("# stub\n")
    (d / "presentation-notify.py").write_text("# stub\n")
    (d / "presentation_job").mkdir(exist_ok=True)
    return d


def _resolve(tmp_path: Path, *, root: Path | None = None, scripts_dir: str | None = None,
             extra_env: dict | None = None) -> subprocess.CompletedProcess:
    """Source the resolver in a clean shell and print its verdict. The shell is
    bash (the resolver is bash 3.2 compatible and must stay so)."""
    root = root or (tmp_path / "root")
    env = {
        "HOME": str(tmp_path),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "OPENCLAW_ROOT": str(root),
        "TMPDIR": str(tmp_path),
    }
    if scripts_dir is not None:
        env["SCRIPTS_DIR"] = scripts_dir
    env.update(extra_env or {})
    script = (
        f'. "{RESOLVER}"\n'
        'presentation_resolve_scripts_dir\n'
        'echo "RC=$?"\n'
        'echo "REASON=$PRESENTATION_SCRIPTS_REASON"\n'
    )
    return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=60)


def _resolved(result: subprocess.CompletedProcess) -> str:
    for line in result.stdout.splitlines():
        if line.startswith(("RC=", "REASON=")):
            continue
        if line.strip():
            return line.strip()
    return ""


def _rc(result: subprocess.CompletedProcess) -> int:
    m = re.search(r"^RC=(\d+)$", result.stdout, re.M)
    assert m, f"no RC in stdout: {result.stdout!r} stderr: {result.stderr!r}"
    return int(m.group(1))


# ---------------------------------------------------------------------------
# B2 — order, explicit input, legacy capitalization
# ---------------------------------------------------------------------------

def test_explicit_valid_scripts_dir_is_honoured_and_avoids_the_old_exit_61(tmp_path):
    """Z15.1: a valid explicit dir resolves on its own. Under the old gate this
    exact case exited 61 ("department not materialized") because the wrapper
    only ever tested one hard-coded path and never looked at --scripts-dir."""
    root = tmp_path / "root"
    (root / "workspace").mkdir(parents=True)
    stated = _make_engine(tmp_path / "stated-engine")
    result = _resolve(tmp_path, root=root, scripts_dir=str(stated))
    assert _rc(result) == 0, result.stderr
    assert Path(_resolved(result)).resolve() == stated.resolve()


def test_explicit_dir_wins_over_a_materialized_department(tmp_path):
    """A stated dir is a decision, not a preference — even when a full engine
    also sits at the materialized department."""
    root = tmp_path / "root"
    _make_engine(root / "workspace" / "departments" / "Presentations" / "scripts")
    stated = _make_engine(tmp_path / "stated-engine")
    result = _resolve(tmp_path, root=root, scripts_dir=str(stated))
    assert _rc(result) == 0, result.stderr
    assert Path(_resolved(result)).resolve() == stated.resolve()


def test_stated_dir_that_is_empty_fails_closed_without_falling_through(tmp_path):
    """A wrong stated dir must NOT silently build from another copy."""
    root = tmp_path / "root"
    _make_engine(root / "workspace" / "departments" / "Presentations" / "scripts")
    empty = tmp_path / "empty"
    empty.mkdir()
    result = _resolve(tmp_path, root=root, scripts_dir=str(empty))
    assert _rc(result) == 3, result.stdout + result.stderr
    assert "PRESENTATION_SCRIPTS_INVALID" in result.stderr


def test_entries_only_registry_resolves(tmp_path):
    """Z15.1: the 2026.9 registry shape (agents.entries) — the one the old
    hard-coded path never consulted."""
    root = tmp_path / "root"
    ws = _make_engine(tmp_path / "dept-ws" / "departments" / "Presentations" / "scripts").parents[2]
    (root).mkdir(parents=True, exist_ok=True)
    (root / "openclaw.json").write_text(
        '{"agents": {"entries": {"dept-presentations": {"workspace": "%s"}}}}' % ws
    )
    result = _resolve(tmp_path, root=root)
    assert _rc(result) == 0, result.stderr
    assert "Presentations" in _resolved(result)


def test_list_only_registry_resolves(tmp_path):
    """Z15.1: the legacy agents.list[] shape."""
    root = tmp_path / "root"
    ws = _make_engine(tmp_path / "dept-ws" / "departments" / "Presentations" / "scripts").parents[2]
    root.mkdir(parents=True, exist_ok=True)
    (root / "openclaw.json").write_text(
        '{"agents": {"list": [{"id": "dept-presentations", "workspace": "%s"}]}}' % ws
    )
    result = _resolve(tmp_path, root=root)
    assert _rc(result) == 0, result.stderr
    assert "Presentations" in _resolved(result)


def _same_dir(a: Path, b: Path) -> bool:
    """Directory identity, not string equality: APFS/HFS are case-insensitive,
    so 'Presentations' and 'presentations' are the same directory there."""
    sa, sb = os.stat(a), os.stat(b)
    return (sa.st_dev, sa.st_ino) == (sb.st_dev, sb.st_ino)


def test_legacy_lowercase_department_resolves(tmp_path):
    """Z15.1: the lowercase `departments/presentations` layout some boxes
    materialized before the name was fixed, accepted as a documented
    compatibility path."""
    root = tmp_path / "root"
    lower = _make_engine(root / "workspace" / "departments" / "presentations" / "scripts")
    result = _resolve(tmp_path, root=root)
    assert _rc(result) == 0, result.stderr
    assert _same_dir(Path(_resolved(result)), lower)


def test_creative_media_group_home_resolves_when_nothing_else_exists(tmp_path):
    """Z15.1: the mapped creative-media group home — the grouped-company layout
    that had a working engine and was still told to install it."""
    root = tmp_path / "root"
    group = _make_engine(
        root / "skills" / "23-ai-workforce-blueprint" / "department-groups" / "creative-media"
        / "23-ai-workforce-blueprint" / "templates" / "role-library" / "presentations" / "scripts"
    )
    result = _resolve(tmp_path, root=root)
    assert _rc(result) == 0, result.stderr
    assert Path(_resolved(result)).resolve() == group.resolve()


# ---------------------------------------------------------------------------
# B2 — the refusals that must happen BEFORE launch
# ---------------------------------------------------------------------------

def test_two_registered_engines_are_a_conflict(tmp_path):
    """Z15.2: competing authoritative roots. Two registered agents each carrying
    a full engine is not a preference order — it is an unresolved conflict."""
    root = tmp_path / "root"
    a = _make_engine(tmp_path / "ws-a" / "departments" / "Presentations" / "scripts").parents[2]
    b = _make_engine(tmp_path / "ws-b" / "departments" / "Presentations" / "scripts").parents[2]
    root.mkdir(parents=True, exist_ok=True)
    (root / "openclaw.json").write_text(
        '{"agents": {"entries": {"dept-presentations": {"workspace": "%s"}},'
        ' "list": [{"id": "main", "workspace": "%s"}]}}' % (a, b)
    )
    result = _resolve(tmp_path, root=root)
    assert _rc(result) == 2, result.stdout + result.stderr
    assert "PRESENTATION_SCRIPTS_CONFLICT" in result.stderr


def test_partial_engine_fails_before_launch(tmp_path):
    """Z15.2: a directory holding one half of the engine pair is a PARTIAL
    engine, never a near-miss to skip past."""
    root = tmp_path / "root"
    partial = root / "workspace" / "departments" / "Presentations" / "scripts"
    partial.mkdir(parents=True)
    (partial / "build_deck.py").write_text("# stub\n")
    (partial / "presentation-notify.py").write_text("# stub\n")
    result = _resolve(tmp_path, root=root)
    assert _rc(result) == 1, result.stdout + result.stderr
    assert "PRESENTATION_SCRIPTS_PARTIAL" in result.stderr
    assert "run_signature_deck.py" in result.stderr


def test_symlink_out_of_root_is_refused(tmp_path):
    """Z15.2: out-of-root link. A symlinked engine pointing at another
    installation is never permission to borrow it."""
    root = tmp_path / "root"
    outside = _make_engine(tmp_path / "outside-engine")
    dept = root / "workspace" / "departments" / "Presentations"
    dept.mkdir(parents=True)
    (dept / "scripts").symlink_to(outside)
    result = _resolve(tmp_path, root=root, scripts_dir=str(dept / "scripts"))
    assert _rc(result) == 4, result.stdout + result.stderr
    assert "PRESENTATION_SCRIPTS_OUT_OF_ROOT" in result.stderr


def test_nothing_anywhere_names_every_relative_location_tried(tmp_path):
    """Z15.2: a bare "not found" is not allowed — the reason lists what it
    tried, in relative form (never another box's absolute path)."""
    root = tmp_path / "root"
    (root / "workspace").mkdir(parents=True)
    result = _resolve(tmp_path, root=root)
    assert _rc(result) == 1, result.stdout + result.stderr
    reason = result.stdout.split("REASON=", 1)[-1]
    assert "tried:" in reason, result.stdout
    assert "departments/Presentations/scripts" in reason
    assert "departments/presentations/scripts" in reason
    assert str(tmp_path) not in reason, "a refusal must not echo another box's absolute path"


# ---------------------------------------------------------------------------
# B3 — helper resolution from the same package / declared sibling source
# ---------------------------------------------------------------------------

def test_helper_resolves_from_the_same_package_first(tmp_path):
    root = tmp_path / "root"
    scripts = _make_engine(root / "workspace" / "departments" / "Presentations" / "scripts")
    (scripts / "prove_sp_intake.py").write_text("# stub\n")
    script = (
        f'. "{RESOLVER}"\n'
        f'presentation_resolve_helper prove_sp_intake "{scripts}"\n'
        'echo "RC=$?"\n'
    )
    env = {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "OPENCLAW_ROOT": str(root), "TMPDIR": str(tmp_path)}
    result = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=60)
    assert _resolved(result) == str(scripts / "prove_sp_intake.py"), result.stderr


def test_helper_resolves_from_sibling_development_layout(tmp_path):
    """The repo checkout: 23-ai-workforce-blueprint/ and 51-signature-presentation/
    are SIBLINGS at the repo root, more than two levels above the driver."""
    root = tmp_path / "root"
    scripts = _make_engine(
        root / "onboarding" / "23-ai-workforce-blueprint" / "templates"
        / "role-library" / "presentations" / "scripts"
    )
    sibling = root / "onboarding" / "51-signature-presentation" / "scripts"
    sibling.mkdir(parents=True)
    (sibling / "prove_sp_intake.py").write_text("# stub\n")
    script = (
        f'. "{RESOLVER}"\n'
        f'presentation_resolve_helper prove_sp_intake "{scripts}"\n'
        'echo "RC=$?"\n'
    )
    env = {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "OPENCLAW_ROOT": str(root), "TMPDIR": str(tmp_path)}
    result = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=60)
    assert _resolved(result) == str(sibling / "prove_sp_intake.py"), result.stderr


def test_helper_never_searches_an_unbound_home_directory(tmp_path):
    """Z15.2: the old driver appended Path.home()/.openclaw/skills blindly.
    A bound root elsewhere must not reach into the home installation."""
    root = tmp_path / "root"
    scripts = _make_engine(root / "workspace" / "departments" / "Presentations" / "scripts")
    home_skills = tmp_path / ".openclaw" / "skills" / "51-signature-presentation" / "scripts"
    home_skills.mkdir(parents=True)
    (home_skills / "prove_sp_intake.py").write_text("# another installation\n")
    script = (
        f'. "{RESOLVER}"\n'
        f'presentation_resolve_helper prove_sp_intake "{scripts}"\n'
        'echo "RC=$?"\n'
        'echo "REASON=$PRESENTATION_HELPER_REASON"\n'
    )
    env = {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "OPENCLAW_ROOT": str(root), "TMPDIR": str(tmp_path)}
    result = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=60)
    assert "RC=1" in result.stdout, result.stdout + result.stderr
    assert str(home_skills / "prove_sp_intake.py") not in _resolved(result)


# ---------------------------------------------------------------------------
# B1 — the callers are thin (one decision, no divergent existence checks)
# ---------------------------------------------------------------------------

def test_door_defers_to_the_shared_resolver():
    """Static: the canonical door must not re-implement the candidate list. It
    may name the default (for its refusal text) but never do its own probing."""
    src = ENTRY.read_text(encoding="utf-8", errors="replace")
    assert "presentation_resolve_scripts_dir" in src
    assert "presentation-resolve-scripts.sh" in src


def test_skill51_wrapper_consults_the_resolver_not_one_hard_coded_path():
    """The old wrapper tested ONE path regardless of --scripts-dir, which is how
    a working engine produced exit 61."""
    wrapper = _SCRIPTS_DIR.parents[4] / "51-signature-presentation" / "bin" / "presentation"
    if not wrapper.is_file():
        pytest.skip("Skill 51 wrapper not in this checkout layout")
    src = wrapper.read_text(encoding="utf-8", errors="replace")
    assert "presentation_resolve_scripts_dir" in src
    # The single-path gate that caused ZH-015 must be gone.
    assert 'if [ ! -f "$DEPT_SCRIPTS/build_deck.py" ]' not in src


def test_stated_group_home_is_allowed_but_a_plain_template_copy_is_not(tmp_path):
    """Z15.1: the exit-61 case. A stated creative-media GROUP home must be
    accepted (it is the only copy an installed group can run from); the
    bare skills-TEMPLATE copy is still refused by name when stated."""
    src = ENTRY.read_text(encoding="utf-8", errors="replace")
    # Anchor on the guard's own case arm, not the first SCRIPTS_DIR_STATED
    # mention (that is the resolution block, which has no case/esac).
    marker = "        */department-groups/creative-media/*/templates/role-library/presentations/scripts)"
    assert marker in src, "template guard not found in the door"
    start = src.rindex('if [ -n "${SCRIPTS_DIR_STATED:-}" ]', 0, src.index(marker))
    end = src.index("\nfi\n", src.index(marker)) + len("\nfi\n")
    block = src[start:end]
    assert "case " in block and "esac" in block, "template guard not found in the door"
    harness = tmp_path / "guard.sh"
    harness.write_text('die() { echo REFUSED; exit 9; }\n' + block)

    def verdict(path: str) -> str:
        env = {"SCRIPTS_DIR": path, "SCRIPTS_DIR_STATED": "1",
               "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        r = subprocess.run(["bash", str(harness)], env=env, capture_output=True, text=True, timeout=60)
        # A harness that does not PARSE exits 2 and prints nothing useful: that
        # must never be scored as ALLOWED (a guard that silently stops running
        # reads exactly like a guard that passes).
        assert r.returncode in (0, 9), (
            f"the extracted guard did not run cleanly (rc={r.returncode}): {r.stderr}")
        return "REFUSED" if r.returncode == 9 else "ALLOWED"

    group = ("/x/23-ai-workforce-blueprint/department-groups/creative-media/"
             "23-ai-workforce-blueprint/templates/role-library/presentations/scripts")
    plain = "/x/skills/23-ai-workforce-blueprint/templates/role-library/presentations/scripts"
    dept = "/x/workspace/departments/Presentations/scripts"
    assert verdict(group) == "ALLOWED"
    assert verdict(plain) == "REFUSED"
    assert verdict(dept) == "ALLOWED"


def test_intake_driver_uses_one_helper_search():
    """B3: the signer and the prover used two DIFFERENT candidate lists, so they
    could run different copies of the same helper."""
    driver = _SCRIPTS_DIR / "deck-intake-driver.py"
    src = driver.read_text(encoding="utf-8", errors="replace")
    assert "_skill51_helper_candidates" in src
    # Both helper consumers go through the one search.
    assert src.count("_skill51_helper_candidates(") >= 2
    assert "def _bound_roots(" in src


def _schedule_lib_call(tmp_path: Path, root: Path, *, scripts_dir: str | None = None,
                       workspace_stub: str = 'echo "should-not-be-called"; return 1') -> subprocess.CompletedProcess:
    """Source the schedule lib in a clean shell and call the resolver adapter."""
    repo_root = _SCRIPTS_DIR.parents[4]
    sched = repo_root / "lib-presentation-schedules.sh"
    assert sched.is_file(), f"schedule lib not found at {sched}"
    script = (
        f'_SCRIPT_DIR="{repo_root}"\n'
        'warn() { echo "WARN: $*" >&2; }\n'
        f'_fix61_selected_workspace() {{ {workspace_stub}; }}\n'
        f'. "{sched}"\n'
        '_fix61_resolve_scripts_src; echo "RC=$?"\n'
    )
    env = {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "OPENCLAW_ROOT": str(root), "TMPDIR": str(tmp_path)}
    if scripts_dir is not None:
        # install.sh:4929 shape: a shell variable (not exported env) named
        # SCRIPTS_DIR holding the engine-less Gemini helpers dir. A bare
        # assignment in the script reproduces that visibility exactly.
        script = f'SCRIPTS_DIR="{scripts_dir}"\n' + script
    return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=60)


def test_schedule_lib_refuses_legacy_fallback_on_resolver_partial(tmp_path):
    """D-Z15-3: one registered workspace partial -> resolver rc1 PARTIAL.
    The lib must refuse (RC=1), never fall through to the legacy checkout."""
    root = tmp_path / "root"
    ws = tmp_path / "ws-partial"
    partial = ws / "departments" / "Presentations" / "scripts"
    partial.mkdir(parents=True)
    (partial / "build_deck.py").write_text("# stub\n")
    (partial / "presentation-notify.py").write_text("# stub\n")
    root.mkdir(parents=True, exist_ok=True)
    (root / "openclaw.json").write_text(
        '{"agents": {"entries": {"dept-presentations": {"workspace": "%s"}}}}' % ws
    )
    result = _schedule_lib_call(tmp_path, root)
    assert "RC=1" in result.stdout, result.stdout + result.stderr
    assert "partial engine" in result.stderr, result.stdout + result.stderr
    assert "should-not-be-called" not in result.stdout + result.stderr


def test_schedule_lib_ignores_installer_scripts_dir_on_conflict(tmp_path):
    """D-Z15-4: installer env (SCRIPTS_DIR=engine-less dir, set at
    install.sh:4929 and still live at the :5848 resolution) must not make
    the resolver return rc3 and skip conflict detection. Expect rc2 refusal."""
    root = tmp_path / "root"
    a = _make_engine(tmp_path / "ws-a" / "departments" / "Presentations" / "scripts").parents[2]
    b = _make_engine(tmp_path / "ws-b" / "departments" / "Presentations" / "scripts").parents[2]
    root.mkdir(parents=True, exist_ok=True)
    (root / "openclaw.json").write_text(
        '{"agents": {"entries": {"dept-presentations": {"workspace": "%s"}},'
        ' "list": [{"id": "main", "workspace": "%s"}]}}' % (a, b)
    )
    gemini_dir = tmp_path / "oc-scripts"
    gemini_dir.mkdir(parents=True)
    (gemini_dir / "gemini-indexer.py").write_text("# stub\n")
    result = _schedule_lib_call(tmp_path, root, scripts_dir=str(gemini_dir))
    assert "RC=1" in result.stdout, result.stdout + result.stderr
    assert "conflicting authoritative roots" in result.stderr, result.stdout + result.stderr


def test_schedule_lib_refuses_legacy_fallback_on_resolver_conflict(tmp_path):
    """D-Z15-1 closure: two registered engines -> resolver rc2. The schedule
    lib must return 1 and warn with the reason, never silently pick the
    legacy repo-checkout scripts dir."""
    root = tmp_path / "root"
    a = _make_engine(tmp_path / "ws-a" / "departments" / "Presentations" / "scripts").parents[2]
    b = _make_engine(tmp_path / "ws-b" / "departments" / "Presentations" / "scripts").parents[2]
    root.mkdir(parents=True, exist_ok=True)
    (root / "openclaw.json").write_text(
        '{"agents": {"entries": {"dept-presentations": {"workspace": "%s"}},'
        ' "list": [{"id": "main", "workspace": "%s"}]}}' % (a, b)
    )
    repo_root = _SCRIPTS_DIR.parents[4]
    # _SCRIPT_DIR inside lib-presentation-schedules.sh points at the scripts
    # dir's repo; here it must resolve to this checkout so _lib is found.
    sched = repo_root / "lib-presentation-schedules.sh"
    assert sched.is_file(), f"schedule lib not found at {sched}"
    script = (
        f'_SCRIPT_DIR="{repo_root}"\n'
        'warn() { echo "WARN: $*" >&2; }\n'
        '_fix61_selected_workspace() { echo "should-not-be-called"; return 1; }\n'
        f'. "{sched}"\n'
        '_fix61_resolve_scripts_src; echo "RC=$?"\n'
    )
    env = {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "OPENCLAW_ROOT": str(root), "TMPDIR": str(tmp_path)}
    result = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=60)
    assert "RC=1" in result.stdout, result.stdout + result.stderr
    assert "presentation-resolve-scripts" not in result.stdout, result.stdout
    assert "conflicting authoritative roots" in result.stderr, result.stdout + result.stderr

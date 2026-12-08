#!/usr/bin/env python3
"""CORE-06: the parity guard learns the core-v1 roster.

THE DEFECT THIS PINS (spec Dec 8, Part 2 defect 5): after consolidation the
Command Center board still carries every specialty as its own `workspaces`
row, but only one agent per department is registered. The guard demanded an
agent per specialty, so a CORRECTLY CONSOLIDATED box failed the very gate
(`run-full-install.sh` Phase 6e2) that is supposed to prove it is wired --
"PASS: 48/48" was the last thing an unconverted box printed, and a converted
one could never print it at all.

THE RULE (spec Part 3, WS3 change 1): when the build state says
``rosterModel == "core-v1"``, a row passes when its OWN agent is registered
OR its department head (``dept-<workspaces.department_group>``; ``general``
resolves to ``dept-general-task``) is. A custom row (empty or unknown group)
still needs its own agent. With no marker, behaviour is unchanged -- proven
byte-for-byte by (g3).

Cases:
  g1  converted fixture: 48 specialty rows, only the 11 heads registered
      -> PASS, and both counts are reported separately. On `main` the same
      fixture fails 37 or more rows (no converted-box handling at all).
  g2  same fixture with ONE head missing -> FAIL and name that department.
  g3  unconverted fixture -> exactly today's behaviour: its own agent is
      still required per row, and no core-v1 key appears in the JSON.

Run ONLY this file:  python3 -B test_guard_department_runtime_parity_core.py
Nothing is written outside a throwaway temp dir.
"""
import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "guard-department-runtime-parity.py"

def _guard_module():
    """The guard as a module -- imported lazily so this file RUNS on main.

    On main the guard has no core-v1 helpers; a top-level import would abort
    the whole file with AttributeError and hide the real result. Imported here,
    g1 fails on its own assertions (main fails 47 of the 48 fixture rows) and
    g3 still proves today's behaviour is intact.
    """
    import importlib.util as _ilu
    spec = _ilu.spec_from_file_location("guard_dept_parity_core", SCRIPT)
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

EX_OK = 0
EX_MISMATCH = 1

# The shipped head ids, straight from the committed table (never a second copy).
GROUPS = json.loads((HERE.parent.parent / "23-ai-workforce-blueprint"
                     / "department-groups.json").read_text(encoding="utf-8"))
DEPARTMENTS = GROUPS["departments"]
HEAD_IDS = [str(row.get("agent") or "dept-%s" % dept) for dept, row in DEPARTMENTS.items()]

# 48 specialty rows: the first 48 shipped identity names, deterministically.
SPECIALTY_NAMES = sorted({
    name
    for row in DEPARTMENTS.values()
    for key in ("specialties", "industry", "library_only", "compatibility")
    for name in (row.get(key) or ())
})[:48]

GENERAL_HEAD = "dept-general-task"


# --------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------
def _make_db(path, rows):
    """rows: list of (slug, name, department_group or None)."""
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT, slug TEXT UNIQUE,
            description TEXT, icon TEXT, company_id TEXT, user_md TEXT,
            sort_order INTEGER DEFAULT 1000, head_agent_id TEXT,
            department_group TEXT, archived_at TEXT, archived_reason TEXT,
            created_at TEXT, updated_at TEXT);
        CREATE TABLE agents (id TEXT PRIMARY KEY, workspace_id TEXT DEFAULT 'default',
            name TEXT, role TEXT, is_master INTEGER DEFAULT 0);
    """)
    for i, (slug, name, group) in enumerate(rows):
        conn.execute(
            "INSERT INTO workspaces (id, name, slug, department_group, sort_order,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (slug, name, slug, group, 1000 + i, "2026-12-08T00:00:00Z", "2026-12-08T00:00:00Z"),
        )
    conn.commit()
    conn.close()


def _write_config(path, agent_ids):
    path.write_text(json.dumps({"agents": {"list": [{"id": a} for a in agent_ids]}}))


def _write_state(path, marker):
    state = {"interviewComplete": True, "company": {"agentNames": {}},
             "canonicalReconciliation": {"decisions": {}}, "departments": []}
    if marker:
        state["rosterModel"] = marker
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state))


def _specialty_rows():
    out = []
    for name in SPECIALTY_NAMES:
        dept = next(d for d, row in DEPARTMENTS.items()
                    if any(name in (row.get(k) or ())
                           for k in ("specialties", "industry", "library_only", "compatibility")))
        out.append((name, name.replace("-", " ").title(), dept))
    return out


def _run(db, config, *extra):
    return subprocess.run([sys.executable, "-B", str(SCRIPT), "--db", str(db),
                           "--config", str(config), *extra],
                          capture_output=True, text=True)


# --------------------------------------------------------------------------
# g1 -- a converted box PASSES, and both counts are reported
# --------------------------------------------------------------------------
def test_g1_converted_48_specialty_rows_11_heads_passes():
    assert len(SPECIALTY_NAMES) == 48, f"fixture drifted: {len(SPECIALTY_NAMES)} specialty names"
    rows = _specialty_rows()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        db = tmp / "mission-control.db"
        _make_db(db, rows)
        config = tmp / "openclaw.json"
        _write_config(config, HEAD_IDS)          # ONLY the 11 heads are registered
        _write_state(tmp / "workspace" / ".workforce-build-state.json", "core-v1")

        res = _run(db, config, "--json")
        out = res.stdout + res.stderr
        payload = json.loads(res.stdout)
        assert res.returncode == EX_OK, (
            f"a converted box must PASS; this guard failed "
            f"{len(payload.get('mismatches') or [])} of {payload.get('checked')} rows\n{out}")
        assert payload["checked"] == 48, payload
        assert payload["mismatches"] == [], payload
        assert payload.get("roster_model") == "core-v1", payload
        # 'general-task' IS its department head's own id, so it matches through
        # the ordinary own-agent path; the other 47 pass through their head.
        assert payload.get("by_own_agent") == 1, payload
        assert payload.get("by_department_head") == 47, payload
        # 'general' resolves through the shipped table, not a guessed dept-general.
        assert payload["department_head_matches"], payload

        guard = _guard_module()
        # The state file is found from the CONFIG directory even when neither
        # platform default exists (that is how Phase 6e2 and the update pass
        # a --config without a --state). A resolver that returns a DIRECTORY
        # here would silently fall back to the platform default and turn the
        # marker off on a real box: name the file, not the folder.
        found = guard.read_build_state(None, str(config))
        assert found.get("rosterModel") == "core-v1", (
            f"read_build_state did not find {tmp / 'workspace' / '.workforce-build-state.json'} "
            f"from --config; got {sorted(found)[:6]}")
        assert guard.read_build_state(str(tmp / "workspace" / ".workforce-build-state.json"),
                                      None).get("rosterModel") == "core-v1"
        head_map = guard.load_core_head_map()
        assert guard.head_agent_for_group("general", head_map) == GENERAL_HEAD, head_map
        assert guard.head_agent_for_group("General", head_map) == GENERAL_HEAD, head_map
        assert guard.head_agent_for_group("Marketing & Growth", head_map) == \
            DEPARTMENTS["marketing-growth"]["agent"], head_map
        assert guard.head_agent_for_group("my-own-team", head_map) is None, head_map
        assert guard.head_agent_for_group("", head_map) is None, head_map

        text = _run(db, config)
        assert text.returncode == EX_OK, text.stdout + text.stderr
        assert "48/48" in text.stdout, text.stdout
        assert "1 by own agent, 47 by department head" in text.stdout, text.stdout


# --------------------------------------------------------------------------
# g2 -- one head missing: FAIL, and name the department
# --------------------------------------------------------------------------
def test_g2_one_missing_head_fails_and_names_the_department():
    rows = _specialty_rows()
    missing_dept = "marketing-growth"
    missing_head = DEPARTMENTS[missing_dept]["agent"]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        db = tmp / "mission-control.db"
        _make_db(db, rows)
        config = tmp / "openclaw.json"
        _write_config(config, [a for a in HEAD_IDS if a != missing_head])
        _write_state(tmp / "workspace" / ".workforce-build-state.json", "core-v1")

        res = _run(db, config)
        out = res.stdout + res.stderr
        assert res.returncode == EX_MISMATCH, f"missing head must FAIL\n{out}"
        assert missing_dept in out, f"the failed department was not named:\n{out}"
        payload = json.loads(_run(db, config, "--json").stdout)
        failed_groups = {m.get("department_group") for m in payload["mismatches"]}
        assert failed_groups == {missing_dept}, payload
        lost = len([r for r in rows if r[2] == missing_dept])
        assert lost >= 1, rows
        # 48 rows: 1 matches by own agent ('general-task'), the other 47 by head.
        assert payload["by_department_head"] == 47 - lost, payload
        assert payload["by_own_agent"] == 1, payload


# --------------------------------------------------------------------------
# g3 -- no marker: EXACTLY today's behaviour
# --------------------------------------------------------------------------
def test_g3_unconverted_box_needs_its_own_agent_and_reports_no_core_counts():
    rows = _specialty_rows()[:12]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        db = tmp / "mission-control.db"
        _make_db(db, rows)
        config = tmp / "openclaw.json"
        # Every row has its OWN agent: today's contract.
        _write_config(config, ["dept-%s" % slug for slug, _n, _g in rows])
        # A state file WITHOUT the marker: the core-v1 path must stay off.
        _write_state(tmp / "workspace" / ".workforce-build-state.json", None)

        res = _run(db, config, "--json")
        payload = json.loads(res.stdout)
        assert res.returncode == EX_OK, res.stdout + res.stderr
        assert payload["checked"] == 12 and payload["mismatches"] == [], payload
        for key in ("roster_model", "by_own_agent", "by_department_head",
                    "department_head_matches"):
            assert key not in payload, f"core-v1 key {key} leaked into an unconverted run: {payload}"

        # And the control: without its own agent the row STILL fails, exactly as
        # today -- the marker is the only thing that may relax the gate.
        _write_config(config, ["dept-%s" % slug for slug, _n, _g in rows[:-1]])
        res = _run(db, config, "--json")
        payload = json.loads(res.stdout)
        assert res.returncode == EX_MISMATCH, res.stdout + res.stderr
        assert [m["slug"] for m in payload["mismatches"]] == [rows[-1][0]], payload
        assert "department_group" not in payload["mismatches"][0], payload


def _main():
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS: {name}")
            except AssertionError as e:
                failures += 1
                print(f"FAIL: {name}: {e}", file=sys.stderr)
            except Exception as e:  # noqa: BLE001
                failures += 1
                print(f"ERROR: {name}: {e}", file=sys.stderr)
    if failures:
        print(f"\n{failures} test(s) failed ({failures} of 3)", file=sys.stderr)
        sys.exit(1)
    print("\nall core-v1 parity-guard tests passed")


if __name__ == "__main__":
    _main()

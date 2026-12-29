"""PRES-050 regression: typed standalone CLI + repaired Skill51 wrapper.

Why this exists: bin/presentation (Skill 51) required an OpenClaw secrets
FILE even when the caller exported client credentials (exit 60), rebuilt
argv through a pipe-delimited string with unquoted re-split (spaces split,
literal pipes split, $HOME expanded), and the outbox transport guessed the
run dir from cwd (cross-client misdelivery). The new typed surface is
51-signature-presentation/bin/presentation-cli (verbs init/doctor/start/
status/resume/cancel/verify/export, stdlib only).

Legs (all hermetic: HOME redirected to tmp_path, scratch secrets/engines;
no network except loopback CC probes the tests themselves open; no real
secrets read or printed):

  1. STATIC — the pipe-delimited rebuild (`_newargs|`, `tr '|' ' '`,
     unquoted `$(...)` exec) is ABSENT from bin/presentation; the shell
     array (`_newargv+=(...)` + `"${_newargv[@]}"`) is present.
  2. DYNAMIC argv — repaired wrapper against a stub door preserves spaces,
     Unicode, literal pipes and dollar signs byte-identical.
  3. EXPORTED CREDS — exported PRESENTATION_CREDENTIAL_PROFILE passes the
     wrapper gate with NO secrets file on disk (old code: exit 60).
  4. OUTBOX — queue without PRESENTATION_RUN_DIR refuses (exit 4) and
     writes nothing to cwd; two runs cannot read each other's rows.
  5. CLI verbs — init/doctor/start/status/cancel/verify/export round-trip
     with hostile argv (pipes/dollars/unicode/spaces); wrong company
     refused (64) with no secret values in output; stated-but-wrong
     --scripts-dir refused (62); --cc-required against a dead port
     blocks start (63); local-only success is explicitly local.
  6. CONNECTED proof — a loopback fixture CC answering /api/health with a
     live status is PROVEN (doctor 0); a listener returning 401 is NOT
     proof (doctor nonzero). Liveness is authenticated identity, never a
     listening port.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[6] / "51-signature-presentation"
WRAPPER = SKILL_DIR / "bin" / "presentation"
OUTBOX = SKILL_DIR / "bin" / "presentation-outbox-queue"
CLI = SKILL_DIR / "bin" / "presentation-cli"
SCRIPTS_DIR = Path(__file__).resolve().parent.parent  # .../presentations/scripts

SENTINEL = "sk-pres050-SENTINEL-MUST-NEVER-BE-PRINTED-0123456789"

BASE_ENV_KEYS = ("OPENCLAW_SECRETS", "OPENCLAW_ROOT", "OC_ROOT",
                 "OPENCLAW_WORKSPACE", "SCRIPTS_DIR", "PYTHONPATH",
                 "COMMAND_CENTER_URL", "MISSION_CONTROL_URL",
                 "CC_API_TOKEN", "MC_API_TOKEN", "WEBHOOK_SECRET",
                 "CC_WEBHOOK_SECRET")


def _clean_env(**overrides: str) -> dict:
    env = dict(os.environ)
    for key in BASE_ENV_KEYS:
        env.pop(key, None)
    env["PATH"] = os.pathsep.join(
        p for p in env.get("PATH", "").split(os.pathsep) if p) or "/usr/bin:/bin"
    env.update(overrides)
    return env


def _stub_dept(root: Path) -> Path:
    """Materialize a stub department (stub door records argv as JSON)."""
    dept = root / ".openclaw" / "workspace" / "departments" / "Presentations" / "scripts"
    dept.mkdir(parents=True, exist_ok=True)
    for name in ("build_deck.py", "run_signature_deck.py"):
        (dept / name).write_text("# stub\n", encoding="utf-8")
    door = dept / "presentation-canonical-entry.sh"
    door.write_text(
        "#!/usr/bin/env bash\n"
        'python3 -c "import sys,json; print(json.dumps(sys.argv[1:]))" "$@"\n',
        encoding="utf-8")
    door.chmod(0o755)
    return dept


def _copy_engine_scripts(dest: Path) -> None:
    """Copy the REAL builder (runner, presentation_job + sentinels) so the CLI's
    worker-ack probe runs real code, not a stub."""
    for name in ("runner", "presentation_job", "build_deck.py",
                 "run_signature_deck.py", "presentation-canonical-entry.sh"):
        src = SCRIPTS_DIR / name
        dst = dest / name
        if src.is_dir():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst, symlinks=True)
        elif src.is_file():
            shutil.copy2(src, dst)


# ---------------------------------------------------------------------------
# 1. STATIC — pipe rebuild gone, shell array present.
# ---------------------------------------------------------------------------

def test_wrapper_has_no_pipe_delimited_argv_rebuild():
    src = WRAPPER.read_text(encoding="utf-8", errors="replace")
    assert "_newargs|" not in src and '|$_a' not in src, \
        "pipe-delimited argv rebuild is back in bin/presentation"
    assert "tr '|' ' '" not in src, \
        "pipe-to-space argv re-split is back in bin/presentation"
    assert "_newargv+=(" in src and '"${_newargv[@]}"' in src, \
        "shell-array argv exec missing from bin/presentation"


def test_wrapper_honors_exported_credentials_without_secrets_file():
    src = WRAPPER.read_text(encoding="utf-8", errors="replace")
    assert "PRESENTATION_CREDENTIAL_PROFILE" in src, \
        "wrapper must accept an explicitly exported credential profile"
    assert "OPENCLAW_SECRETS" in src, \
        "wrapper must honor the OPENCLAW_SECRETS explicit pin"


def test_outbox_has_no_cwd_guessing():
    src = OUTBOX.read_text(encoding="utf-8", errors="replace")
    assert 'os.getcwd()' not in src, \
        "cwd guessing is back in presentation-outbox-queue"
    assert "PRESENTATION_RUN_DIR" in src


# ---------------------------------------------------------------------------
# 2. DYNAMIC argv through the repaired wrapper.
# ---------------------------------------------------------------------------

def test_wrapper_preserves_hostile_argv(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    _stub_dept(home)
    env = _clean_env(HOME=str(home), OPENCLAW_PLATFORM="mac",
                     PRESENTATION_NOTIFY_CMD="true",
                     PRESENTATION_CREDENTIAL_PROFILE="acme-test")
    rundir = str(tmp_path / "run dir ünïcodé")
    argv = ["--run-dir", rundir, "--slides", "a|b $HOME", "--out", "o.pptx"]
    proc = subprocess.run(["bash", str(WRAPPER)] + argv, capture_output=True,
                          text=True, env=env, cwd=str(tmp_path), timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert json.loads(proc.stdout.strip()) == argv


def test_wrapper_normalizes_run_dir_equals_form(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    _stub_dept(home)
    env = _clean_env(HOME=str(home), OPENCLAW_PLATFORM="mac",
                     PRESENTATION_NOTIFY_CMD="true",
                     PRESENTATION_CREDENTIAL_PROFILE="acme-test")
    rundir = str(tmp_path / "r")
    proc = subprocess.run(
        ["bash", str(WRAPPER), "--run-dir=" + rundir, "--slides", "x"],
        capture_output=True, text=True, env=env, cwd=str(tmp_path),
        timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert json.loads(proc.stdout.strip()) == ["--run-dir", rundir, "--slides", "x"]


# ---------------------------------------------------------------------------
# 3. Exported credentials pass the wrapper gate with no secrets file.
# ---------------------------------------------------------------------------

def test_wrapper_exported_credentials_need_no_secrets_file(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    _stub_dept(home)
    assert not (home / ".openclaw" / "secrets" / ".env").exists()
    env = _clean_env(HOME=str(home), OPENCLAW_PLATFORM="mac",
                     PRESENTATION_NOTIFY_CMD="true",
                     PRESENTATION_CREDENTIAL_PROFILE="acme-test")
    proc = subprocess.run(
        ["bash", str(WRAPPER), "--run-dir", str(tmp_path / "r"),
         "--slides", "s", "--out", "o"],
        capture_output=True, text=True, env=env, cwd=str(tmp_path),
        timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert "no secrets env found" not in proc.stderr


# ---------------------------------------------------------------------------
# 4. Outbox: refusal without RUN_DIR; tenant isolation with it.
# ---------------------------------------------------------------------------

def test_outbox_refuses_without_run_dir_and_writes_nothing(tmp_path):
    env = _clean_env()
    env.pop("PRESENTATION_RUN_DIR", None)
    proc = subprocess.run(
        [sys.executable, str(OUTBOX)], input='{"chat_id":"1","kind":"x","m":"hi"}',
        capture_output=True, text=True, env=env, cwd=str(tmp_path),
        timeout=60)
    assert proc.returncode == 4, proc.stderr
    assert not (tmp_path / "working" / "outbox.jsonl").exists()


def test_outbox_runs_are_isolated(tmp_path):
    run_a = tmp_path / "runA"
    run_b = tmp_path / "runB"
    for run in (run_a, run_b):
        (run / "working").mkdir(parents=True)
    for tag, run in (("runA", run_a), ("runB", run_b)):
        env = _clean_env(PRESENTATION_RUN_DIR=str(run))
        proc = subprocess.run(
            [sys.executable, str(OUTBOX)],
            input=json.dumps({"chat_id": tag, "kind": "progress",
                              "message": "m-" + tag}),
            capture_output=True, text=True, env=env, cwd=str(tmp_path),
            timeout=60)
        assert proc.returncode == 0, proc.stderr
    text_a = (run_a / "working" / "outbox.jsonl").read_text(encoding="utf-8")
    text_b = (run_b / "working" / "outbox.jsonl").read_text(encoding="utf-8")
    assert "runB" not in text_a and "runA" not in text_b


# ---------------------------------------------------------------------------
# 5. CLI verbs incl. hostile argv, wrong-client, scripts-dir, CC gates.
# ---------------------------------------------------------------------------

COMPANY = "acme pipe|co $HOME ünï"
PRESENT = "deck | $X ünï"


def _ws_with_engine(tmp_path: Path) -> Path:
    ws = tmp_path / ("ws**| $HOME ünï")
    dept = ws / "departments" / "Presentations" / "scripts"
    dept.mkdir(parents=True, exist_ok=True)
    _copy_engine_scripts(dept)
    return ws


def _cli_base(ws: Path, features: str | None = None) -> list:
    base = [sys.executable, str(CLI), "--workspace", str(ws),
            "--company-id", COMPANY, "--presentation-id", PRESENT,
            "--credential-profile", "p|p $X"]
    if features is not None:
        base += ["--features", features]
    return base


def _run_cli(args: list, env: dict, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, env=env,
                          cwd=str(cwd), timeout=180)


def test_cli_full_lifecycle_with_hostile_argv(tmp_path):
    ws = _ws_with_engine(tmp_path)
    env = _clean_env(PRESENTATION_NOTIFY_CMD="true",
                     PRESENTATION_CREDENTIAL_PROFILE="p|p $X")
    base = _cli_base(ws)
    assert _run_cli(base + ["init"], env, tmp_path).returncode == 0
    proc = _run_cli(base + ["doctor"], env, tmp_path)
    assert proc.returncode == 0, proc.stdout[-2000:]
    assert json.loads(proc.stdout)["credentials"]["secrets_file_required"] is False
    proc = _run_cli(base + ["start"], env, tmp_path)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-1000:]
    started = json.loads(proc.stdout)
    assert started["result"] == "accepted"
    assert started["mode"] == "standalone-local"
    run_id = started["run_id"]
    proc = _run_cli(base + ["status", "--run-id", run_id], env, tmp_path)
    assert proc.returncode == 0, proc.stdout[-2000:]
    local = json.loads(proc.stdout)["local"]
    assert local["company_id"] == COMPANY
    assert local["presentation_id"] == PRESENT
    proc = _run_cli(base + ["export", "--run-id", run_id], env, tmp_path)
    assert proc.returncode == 0, proc.stdout[-2000:]
    assert "not delivery" in proc.stdout
    proc = _run_cli(base + ["cancel", "--run-id", run_id,
                            "--reason", "test done"], env, tmp_path)
    assert proc.returncode == 0, proc.stdout[-1000:]
    proc = _run_cli(base + ["resume", "--run-id", run_id], env, tmp_path)
    assert proc.returncode != 0, "cancelled run must refuse resume"
    assert "cancellation wins" in proc.stdout


@pytest.mark.parametrize(("setting", "old_state", "new_state", "extra", "expected", "rc"), [
    ("old", False, True, True, "old", 0),
    ("new", True, False, True, "old", 0),
    ("new", True, True, True, "old", 0),
    ("new", False, False, False, "old", 0),
    ("new", False, True, False, "new", 0),
    (None, False, True, False, "new", 0),  # switch stored on disk, not exported
    ("new", False, True, True, "neither", 2),  # old-only arguments are not dropped
])
def test_cli_resume_keeps_builder_ownership(tmp_path, setting, old_state, new_state, extra, expected, rc):
    ws = tmp_path / "workspace with spaces"
    scripts = ws / "departments" / "Presentations" / "scripts"
    runner = scripts / "runner"
    runner.mkdir(parents=True)
    for name in ("build_deck.py", "run_signature_deck.py"):
        (scripts / name).touch()
    record = """import json, sys
from pathlib import Path
if '--run-dir' in sys.argv:
    run = Path(sys.argv[sys.argv.index('--run-dir') + 1])
    (run / '{}.json').write_text(json.dumps(sys.argv[1:]))
"""
    (scripts / "presentation_job.py").write_text(record.format("old"))
    (runner / "runner.py").write_text(record.format("new"))
    shutil.copy2(SCRIPTS_DIR / "runner" / "engine_switch.py", runner)
    pkg = scripts / "presentation_job"
    pkg.mkdir()
    for name in ("__init__.py", "env_store.py", "oc_paths.py"):
        shutil.copy2(SCRIPTS_DIR / "presentation_job" / name, pkg)
    home = tmp_path / "home"
    store = home / ".openclaw" / "secrets" / ".env"
    store.parent.mkdir(parents=True)
    store.write_text("PRESENTATION_ENGINE=new\n")
    env = {"HOME": str(home), "PATH": os.environ["PATH"], "OPENCLAW_PLATFORM": "mac",
           "PRESENTATION_NOTIFY_CMD": "true", "PYTHONDONTWRITEBYTECODE": "1"}
    if setting is not None:
        env["PRESENTATION_ENGINE"] = setting
    base = _cli_base(ws)
    start = _run_cli(base + ["start"], env, tmp_path)
    assert start.returncode == 0, start.stdout + start.stderr
    started = json.loads(start.stdout)
    run = Path(started["run_dir"])
    if old_state:
        (run / "state.json").write_text('{"job_id": "pj_fixture"}')
    if new_state:
        (run / "RUN.json").write_text('{"run": "fixture", "state": "working"}')
    extra_args = ["--", "--phase", "phase with spaces"] if extra else []
    result = _run_cli(base + ["resume", "--run-id", started["run_id"], *extra_args], env, tmp_path)
    assert result.returncode == rc, result.stdout + result.stderr
    written = sorted(p.stem for p in run.glob("*.json") if p.stem in ("old", "new"))
    assert written == ([] if expected == "neither" else [expected])
    if expected != "neither":
        forwarded = ["--run-dir", str(run)]
        if expected == "old":
            forwarded = ["--resume", *forwarded, *extra_args[1:]]
        assert json.loads((run / f"{expected}.json").read_text()) == forwarded
    if rc == 0:
        assert json.loads(result.stdout)["revision"] == 2
    else:
        assert "cannot be passed to the new builder" in result.stderr


@pytest.mark.parametrize("files, rc, words", [
    (("state.json",), 1, "it must be started again as a new deck"),
    (("RUN.json",), 0, ""),
    ((), 1, "Nothing was started"),
], ids=["older deck", "new run", "no finished interview"])
def test_cli_resume_where_the_old_engine_is_gone(tmp_path, files, rc, words):
    ws = _ws_with_engine(tmp_path)
    runner = ws / "departments" / "Presentations" / "scripts" / "runner" / "runner.py"
    env = _clean_env(PRESENTATION_NOTIFY_CMD="true", PRESENTATION_CREDENTIAL_PROFILE="p|p $X",
                     PRESENTATION_ENGINE="new", HOME=str(tmp_path / "home"))
    base = _cli_base(ws)
    start = _run_cli(base + ["start"], env, tmp_path)
    assert start.returncode == 0, start.stdout + start.stderr
    started = json.loads(start.stdout)
    run = Path(started["run_dir"])
    runner.write_text("import pathlib, sys\n"
                      "pathlib.Path(sys.argv[2], 'new.json').write_text('{}')\n")
    for name in files:
        (run / name).write_text("{}")
    result = _run_cli(base + ["resume", "--run-id", started["run_id"]], env, tmp_path)
    assert result.returncode == rc, result.stdout + result.stderr
    assert words in result.stderr
    assert (run / "new.json").is_file() is (rc == 0)


def test_cli_optional_delivery_does_not_block_unrelated_production(tmp_path):
    """QC-PRES-050 check 2, second half: GHL declined (default features)
    starts fine with no GHL creds; GHL selected without creds refuses (60);
    --allow-missing-feature-creds records the decline and proceeds."""
    ws = _ws_with_engine(tmp_path)
    env = _clean_env(PRESENTATION_NOTIFY_CMD="true",
                     PRESENTATION_CREDENTIAL_PROFILE="t")
    assert "GHL_API_KEY" not in env and "GHL_LOCATION_ID" not in env
    base = [sys.executable, str(CLI), "--workspace", str(ws),
            "--company-id", "c", "--presentation-id", "p",
            "--credential-profile", "t"]
    assert _run_cli(base + ["init"], env, tmp_path).returncode == 0
    proc = _run_cli(base + ["start"], env, tmp_path)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-1000:]
    assert json.loads(proc.stdout)["result"] == "accepted"
    ghl = [sys.executable, str(CLI), "--workspace", str(ws),
           "--company-id", "c", "--presentation-id", "p",
           "--credential-profile", "t", "--features", "notify,ghl"]
    proc = _run_cli(ghl + ["start"], env, tmp_path)
    assert proc.returncode == 60, proc.stdout
    assert "GHL_API_KEY" in proc.stdout
    proc = _run_cli(ghl + ["start", "--allow-missing-feature-creds"],
                    env, tmp_path)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-1000:]


def test_cli_wrong_client_refused_without_secret_values(tmp_path):
    ws = _ws_with_engine(tmp_path)
    env = _clean_env(PRESENTATION_NOTIFY_CMD="true",
                     PRESENTATION_CREDENTIAL_PROFILE="acme-test",
                     GHL_API_KEY=SENTINEL, OPENROUTER_API_KEY=SENTINEL)
    base = [sys.executable, str(CLI), "--workspace", str(ws),
            "--company-id", "acme", "--presentation-id", "deck1",
            "--credential-profile", "acme-test"]
    assert _run_cli(base + ["init"], env, tmp_path).returncode == 0
    evil = [sys.executable, str(CLI), "--workspace", str(ws),
            "--company-id", "EVIL-CORP", "--presentation-id", "deck1",
            "--credential-profile", "acme-test"]
    proc = _run_cli(evil + ["status", "--run-id", "run_nope"], env, tmp_path)
    assert proc.returncode == 64, proc.stdout
    assert SENTINEL not in proc.stdout and SENTINEL not in proc.stderr


def test_cli_stated_but_wrong_scripts_dir_refused(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    env = _clean_env(PRESENTATION_NOTIFY_CMD="true",
                     PRESENTATION_CREDENTIAL_PROFILE="acme-test")
    base = [sys.executable, str(CLI), "--workspace", str(ws),
            "--company-id", "acme", "--presentation-id", "deck1",
            "--credential-profile", "acme-test",
            "--scripts-dir", str(tmp_path / "definitely-not-a-dept")]
    proc = _run_cli(base + ["doctor"], env, tmp_path)
    assert proc.returncode == 62, proc.stdout
    assert json.loads(proc.stdout)["scripts_dir"]["stated_but_wrong"] is True


def test_cli_connected_mode_blocked_on_dead_cc(tmp_path):
    ws = _ws_with_engine(tmp_path)
    env = _clean_env(PRESENTATION_NOTIFY_CMD="true",
                     PRESENTATION_CREDENTIAL_PROFILE="acme-test")
    base = [sys.executable, str(CLI), "--workspace", str(ws),
            "--company-id", "acme", "--presentation-id", "deck1",
            "--credential-profile", "acme-test"]
    assert _run_cli(base + ["init"], env, tmp_path).returncode == 0
    proc = _run_cli(base + ["start", "--cc-url", "http://127.0.0.1:9",
                            "--cc-required"], env, tmp_path)
    assert proc.returncode == 63, proc.stdout
    assert "blocked" in proc.stdout


# ---------------------------------------------------------------------------
# 6. CONNECTED proof: live health proves; anonymous 401 does not.
# ---------------------------------------------------------------------------

class _HealthOK(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/api/health":
            body = json.dumps({"status": "ok",
                               "migrations": {"pending": 0}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *a: object) -> None:
        pass


class _Health401(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(401)
        self.end_headers()

    def log_message(self, *a: object) -> None:
        pass


def _serve(handler: type[BaseHTTPRequestHandler]) -> tuple[HTTPServer, int]:
    server = HTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def test_cli_connected_proof_live_health_vs_anonymous_401(tmp_path):
    ws = _ws_with_engine(tmp_path)
    env = _clean_env(PRESENTATION_NOTIFY_CMD="true",
                     PRESENTATION_CREDENTIAL_PROFILE="acme-test")
    base = [sys.executable, str(CLI), "--workspace", str(ws),
            "--company-id", "acme", "--presentation-id", "deck1",
            "--credential-profile", "acme-test"]
    assert _run_cli(base + ["init"], env, tmp_path).returncode == 0
    live, live_port = _serve(_HealthOK)
    try:
        proc = _run_cli(base + ["doctor", "--cc-url",
                                "http://127.0.0.1:%d" % live_port,
                                "--cc-required"], env, tmp_path)
        assert proc.returncode == 0, (proc.stdout + proc.stderr)[-2000:]
        assert json.loads(proc.stdout)["cc"]["proven"] is True
    finally:
        live.shutdown()
        live.server_close()
    dead, dead_port = _serve(_Health401)
    try:
        proc = _run_cli(base + ["doctor", "--cc-url",
                                "http://127.0.0.1:%d" % dead_port,
                                "--cc-required"], env, tmp_path)
        assert proc.returncode != 0, proc.stdout
        assert json.loads(proc.stdout)["cc"]["proven"] is False
    finally:
        dead.shutdown()

# ---------------------------------------------------------------------------
# 7. CLI verbs — status --run-dir reads one run folder with no workspace.
# ---------------------------------------------------------------------------

def test_cli_status_run_dir_reads_the_run_folder(tmp_path):
    run_dir = tmp_path / "a run folder"
    run_dir.mkdir()
    (run_dir / "RUN.json").write_text(json.dumps({"run": "r1", "state": "working"}), encoding="utf-8")
    (run_dir / "units.json").write_text(json.dumps({"units": {
        "copy/intro": {"lane": "copy", "state": "done"},
        "picture/slide-001": {"lane": "picture", "state": "waiting"}}}), encoding="utf-8")
    (run_dir / "decisions.jsonl").write_text(
        json.dumps({"id": "picture_fix", "unit": "picture/slide-001", "state": "open",
                    "question": "Slide 1 needs a picture.",
                    "choices": [{"key": "A", "label": "Use it"}], "recommended": "A"}) + "\n" +
        json.dumps({"id": "build_it", "unit": None, "state": "answered", "question": "Build?",
                    "choices": []}) + "\n", encoding="utf-8")
    (run_dir / "errors.log").write_text(json.dumps({
        "t": "2026-12-29T13:04:00-05:00", "code": "E01",
        "message": "The picture service is slow."}) + "\n", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    env = _clean_env(HOME=str(home))
    proc = _run_cli([sys.executable, str(CLI), "status", "--run-dir", str(run_dir)], env, tmp_path)
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-2000:]
    doc = json.loads(proc.stdout)
    assert doc["state"] == "working"
    assert doc["running"] is False
    assert doc["progress"] == "Building now. Copy 1/1, Pictures 0/1."
    assert [q["id"] for q in doc["questions"]] == ["picture_fix"]
    assert doc["newest_error"] == {"t": "2026-12-29T13:04:00-05:00",
                                   "message": "The picture service is slow."}
    missing = _run_cli([sys.executable, str(CLI), "status", "--run-dir",
                        str(tmp_path / "not a run")], env, tmp_path)
    assert missing.returncode == 2, missing.stdout

def test_cli_status_run_dir_is_write_free_and_reports_a_held_lock(tmp_path):
    import fcntl
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "RUN.json").write_text(json.dumps({"run": "r1", "state": "working"}), encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    env = _clean_env(HOME=str(home))
    proc = _run_cli([sys.executable, str(CLI), "status", "--run-dir", str(run_dir)], env, tmp_path)
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-2000:]
    assert json.loads(proc.stdout)["running"] is False
    assert not (run_dir / "runner.lock").exists(), "status created runner.lock"
    lock = run_dir / "runner.lock"
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        proc = _run_cli([sys.executable, str(CLI), "status", "--run-dir", str(run_dir)], env, tmp_path)
        assert proc.returncode == 0, (proc.stdout + proc.stderr)[-2000:]
        assert json.loads(proc.stdout)["running"] is True
    finally:
        os.close(fd)

def test_cli_status_run_dir_reads_past_a_corrupt_last_error_and_keys_null_unit(tmp_path):
    run_dir = tmp_path / "run2"
    run_dir.mkdir()
    (run_dir / "RUN.json").write_text(json.dumps({"run": "r2", "state": "asking"}), encoding="utf-8")
    (run_dir / "decisions.jsonl").write_text(json.dumps({
        "id": "build_it", "unit": None, "state": "open", "question": "Build it?",
        "choices": []}) + "\n", encoding="utf-8")
    (run_dir / "errors.log").write_text(
        json.dumps({"t": "t1", "message": "First error."}) + "\n{not json\n", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    env = _clean_env(HOME=str(home))
    proc = _run_cli([sys.executable, str(CLI), "status", "--run-dir", str(run_dir)], env, tmp_path)
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-2000:]
    doc = json.loads(proc.stdout)
    assert doc["newest_error"] == {"t": "t1", "message": "First error."}
    assert doc["questions"][0]["unit"] == "run"

def test_skill_md_names_no_removed_presentation_job_command():
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert "presentation_job.py" not in text

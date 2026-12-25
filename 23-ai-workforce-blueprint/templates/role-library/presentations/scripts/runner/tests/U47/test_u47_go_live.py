"""U47: run the Node go-live suite from pytest and pin the go-live config.

The real checks live in test_u47_go_live.mjs (worker, page and fake Wrangler).
"""
import pathlib
import subprocess
import tomllib

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[7]
WRANGLER = (
    ROOT
    / "23-ai-workforce-blueprint/department-groups/creative-media/23-ai-workforce-blueprint"
    "/templates/role-library/presentations/intake/interview-app/deployed-r2/wrangler.toml"
)


def test_u47_node_suite_passes():
    proc = subprocess.run(
        ["node", "--test", str(HERE / "test_u47_go_live.mjs")],
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "pass 4" in proc.stdout and "fail 0" in proc.stdout, proc.stdout


def test_u47_pages_and_deployed_copy_are_byte_identical():
    # GitHub sweeps runner/tests test_*.py: this pins the copy the sweep
    # reaches, so a ./public deploy or a roll-back asset serves the same
    # dual-set page as pages/index.html.
    app = WRANGLER.parent.parent
    assert (app / "pages/index.html").read_bytes() == (
        app / "deployed-r2/public/index.html").read_bytes()


def test_u47_go_live_config_one_command_each_way():
    text = WRANGLER.read_text(encoding="utf-8")
    cfg = tomllib.loads(text)
    assert cfg["assets"]["directory"] == "../pages"
    assert cfg["assets"]["binding"] == "ASSETS"
    assert cfg["vars"]["INTAKE_NEW_SESSION_SET"] == "old", "safe default until the owner's go"
    assert cfg["preview_urls"] is True
    assert "wrangler deploy --var INTAKE_NEW_SESSION_SET:new" in text
    assert "wrangler deploy --var INTAKE_NEW_SESSION_SET:old" in text
    assert "wrangler rollback" in text

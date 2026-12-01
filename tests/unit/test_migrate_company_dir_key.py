"""migrate-existing-workforce.sh and reconcile-legacy-tree.py must resolve the
company from keys get_openclaw_paths() really returns (company_dir), not keys
that never existed (active_zhc_company / zhc_company_root)."""
import os, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SK = ROOT / "23-ai-workforce-blueprint"
sys.path.insert(0, str(SK / "lib"))
os.environ.setdefault("OPENCLAW_PLATFORM", "mac")
from detect_platform import get_openclaw_paths  # noqa: E402


def test_detect_platform_exposes_company_dir():
    paths = get_openclaw_paths()
    assert "company_dir" in paths and "workspace" in paths
    assert "active_zhc_company" not in paths and "zhc_company_root" not in paths


def test_migrate_script_reads_company_dir():
    s = (SK / "scripts" / "migrate-existing-workforce.sh").read_text()
    assert 'paths.get("company_dir")' in s
    assert "active_zhc_company" not in s


def test_reconcile_prefers_company_dir_and_skips_not_fatal():
    s = (SK / "scripts" / "reconcile-legacy-tree.py").read_text()
    assert re.search(r'paths\.get\("company_dir"\)', s)
    assert "[reconcile] FATAL: no target departments dir" not in s

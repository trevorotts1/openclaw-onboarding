"""What the two timed scripts do for the new runner's runs (a folder with RUN.json and no state.json).

    python -m runner.scheduled twins --scan-root <folder>   presentation-watchdog.sh: start the twin
                                                            again when a restart of the computer took it
    python -m runner.scheduled board --scan-root <folder>   board-reconcile-sweep.sh: move the card of a
                                                            finished run to done

The scan roots are the ones presentation_job/scan_roots.py works out for every timed pass.
Exit 0, or 11 when a run folder failed (the number the board sweep has always used for that).
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from . import watchdog

SCRIPTS = Path(__file__).resolve().parents[1]
EXIT_HAD_FAILURES = 11


def run_folders(roots: Iterable[Path], depth: int) -> List[Path]:
    """New runs 1 to depth levels below each root. A folder named "_something" is a shelf: left alone."""
    found = {}
    for root in roots:
        for level in range(1, depth + 1):
            for file in sorted(Path(root).glob("*/" * level + "RUN.json")):
                run_dir = file.parent
                shelved = any(part.startswith("_") for part in run_dir.relative_to(root).parts)
                if not shelved and not (run_dir / "state.json").exists():
                    found[run_dir.resolve()] = None
    return list(found)


def keep_twin(run_dir: Path) -> str:
    """runner.pid is written once a runner has held the run, so an unfinished interview is never started here."""
    if not (run_dir / watchdog.RUNNER_PID_FILE).is_file():
        return "not started yet"
    return "twin " + watchdog.ensure_once(run_dir)["action"]


def close_card(run_dir: Path, max_age_hours: float) -> str:
    import cc_board

    if time.time() - (run_dir / "RUN.json").stat().st_mtime > max_age_hours * 3600:
        return "too old to check"
    if not cc_board.ledger_says_done(run_dir):
        return "not finished"
    if cc_board.board_config() is None or not cc_board._read_manifest(run_dir).get("cc_task_id"):
        return "finished, no card to move"
    if not cc_board.sync_card(run_dir):
        raise RuntimeError("the board did not take the finished card; it is tried again next time")
    return "card is done"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Timed passes for the new presentation runner")
    parser.add_argument("job", choices=("twins", "board"))
    parser.add_argument("--scan-root", type=Path, required=True)
    parser.add_argument("--roots-config", type=Path, default=None)
    parser.add_argument("--scan-depth", type=int, default=3)
    parser.add_argument("--max-age-hours", type=float, default=72)
    args = parser.parse_args(argv)
    from presentation_job.scan_roots import default_config_path, format_roots_report, ok_roots, resolve_scan_roots

    roots = resolve_scan_roots(primary=args.scan_root, config_path=args.roots_config or default_config_path(SCRIPTS))
    print(format_roots_report(roots, f"new runner {args.job}"), flush=True)
    folders, failed = run_folders([root.path for root in ok_roots(roots)], args.scan_depth), 0
    for run_dir in folders:
        try:
            said = keep_twin(run_dir) if args.job == "twins" else close_card(run_dir, args.max_age_hours)
        except Exception as exc:  # noqa: BLE001 -- one bad folder never hides the others
            failed += 1
            said = f"FAILED: {exc}"
        print(f"new runner {args.job}: {run_dir}: {said}", flush=True)
    print(f"new runner {args.job}: {len(folders)} run(s) checked, {failed} failed", flush=True)
    return EXIT_HAD_FAILURES if failed else 0


if __name__ == "__main__":
    sys.exit(main())

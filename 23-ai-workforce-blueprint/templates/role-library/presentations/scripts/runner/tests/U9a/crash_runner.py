"""A fake runner that crashes at start until its last attempt, which makes one piece of progress."""
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]
from runner import watchdog  # noqa: E402
from runner.decisions import Decisions  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402


def main(run_dir, counter_path, progress_on):
    run_dir, counter = Path(run_dir), Path(counter_path)
    attempt = int(counter.read_text()) + 1 if counter.exists() else 1
    counter.write_text(str(attempt))
    with open(run_dir / "attempts.log", "a") as fh:
        fh.write(f"{attempt} {time.time()}\n")
    if attempt < progress_on:
        sys.exit(1)
    with RunFolder(run_dir) as folder:
        watchdog.write_runner_pid(folder.path)
        folder.resume([("deck", "copy/slide-001")])
        folder.update(state="working")
        book = Decisions(run_dir, folder.ledger, pick_for_me=False)
        book.tick()
        folder.write("copy/slide-001.json", "the words")
        folder.ledger.send("started", "deck", "copy/slide-001").result()
        folder.ledger.send("done", "deck", "copy/slide-001", file="copy/slide-001.json").result()
        folder.tick()
        book.tick()
        folder.update(state="done")


if __name__ == "__main__":
    arguments = sys.argv[1:]
    main(arguments[arguments.index("--run-dir") + 1],
         arguments[arguments.index("--counter") + 1],
         int(arguments[arguments.index("--progress-on") + 1]))

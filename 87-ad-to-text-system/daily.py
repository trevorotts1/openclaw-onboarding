"""One supervised overlap reader per installation, with isolated per-scope retry receipts."""
import fcntl
import time

from crm.journal import digest, write_json
from provider_feed import DAY, private_file, purge_pages, retention, scopes, state_dir
from reconcile import reconcile, source_module


def run_due(root, source, scope):
    receipt = root / ("sync-" + digest(scope) + ".json")
    latest = private_file(receipt) if receipt.exists() else {}
    if latest.get("next", 0) > time.time():
        return
    now = int(time.time())
    try:
        state = reconcile(source, scope)
        result = {"state": state}
    except Exception as error:
        result = {"state": "blocked", "issue": type(error).__name__}
    delay = DAY if result["state"] == "ok" else 1800
    write_json(receipt, {**result, "observed": now, "next": now + delay})


def main():
    root = state_dir()
    retention()
    source = source_module()
    with (root / "backfill.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            if root != state_dir():
                raise RuntimeError("State directory changed")
            for scope in scopes():
                run_due(root, source, scope)
            purge_pages()
            time.sleep(300)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("Private backfill unavailable. Check the scope file and state volume.") from None

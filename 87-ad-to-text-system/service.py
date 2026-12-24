"""Confine each supervised entry to its own private JSON environment file."""
import json
import os
from pathlib import Path
import sys
from isolation import check_lane, private

os.umask(0o077)
path=Path(sys.argv[1])
lane,entry=sys.argv[2:4]
expected={"writer":"worker.py","visits":"relay.py","backfill":"daily.py","receiver":"receiver.py"}
if expected.get(lane)!=entry or sys.argv[4:]!=(["serve"] if lane=="writer" else []):
    raise SystemExit("Unknown service entry")
env=json.loads(private(path).read_text())
check_lane(lane,env)
env["PYTHONDONTWRITEBYTECODE"]="1"
env.setdefault("PATH","/usr/local/bin:/usr/bin:/bin")
os.execve(sys.executable,[sys.executable,"-B",str(Path(__file__).resolve().parent/entry),*sys.argv[4:]],env)

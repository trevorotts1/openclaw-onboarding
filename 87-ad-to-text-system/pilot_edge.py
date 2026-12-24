"""Prepare one disabled pilot visitor route without loading any service credential."""
import argparse
import fcntl
import os
from pathlib import Path
import sys

from isolation import private
from owner_binding import require
from pilot_scope import checked_edge
from provision import save


def generate(owner, destination, observation):
    folder = private(owner, True)
    board = private(folder/"isolated-owner", True)
    private(destination.parent, True)
    require(destination.name not in ("",".",".."))
    with private(board/"service-paths.json").open("rb") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        output, fragment, settings = checked_edge(folder,observation)
        destination.mkdir(mode=0o700,exist_ok=False)
        private(destination, True)
        with (destination/"ingress.yaml.disabled").open("x",encoding="ascii") as stream:
            stream.write(fragment)
        save(destination/"visit-settings.disabled.json",settings)
        save(destination/"visitor-edge.json",output)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("owner",type=Path)
    parser.add_argument("destination",type=Path)
    parser.add_argument("--observation",type=Path,required=True)
    args = parser.parse_args()
    try:
        generate(args.owner,args.destination,args.observation)
        print("Disabled visitor edge prepared. No services, DNS, credentials or active routes changed.")
    except Exception as exc:
        sys.exit("Visitor staging stopped. Reconcile the local evidence. " + type(exc).__name__)

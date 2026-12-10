#!/usr/bin/env bash
# R16 (Trevor, December 8 2026): every workflow visible; every run recorded.
# Fails when the run recorder or its checks stop holding: a launch whose inputs are
# not saved must be refused, and a runs file with a missing args_file, a duplicate run
# id, an entry with no run id, or a run named in a log but absent from the register
# must be reported BROKEN.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
python3 -I tests/unit/test_run_record.py

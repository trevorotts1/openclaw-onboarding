#!/usr/bin/env bash
# Transcripts to the drive (order R23): the every-30-minutes copy of Claude session transcripts and
# the cron that runs it. The test builds fixture source/dest trees and runs the copy, the refusals and
# the cron registration hermetically.
set -euo pipefail
cd "$GITHUB_WORKSPACE"
bash -n scripts/transcripts-to-drive.sh
python3 -m py_compile scripts/transcripts-to-drive.py
python3 -I tests/unit/transcripts-to-drive.test.py
echo "transcripts-to-drive: PASS"

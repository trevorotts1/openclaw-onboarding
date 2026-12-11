#!/usr/bin/env bash
# Folded guard: the three things the December 7 home-folder wipe left lost or reverted stay
# rebuilt (order Q11). Runs the Q11 test, which proves each rebuilt candidate behaves and, on
# main, fails because the candidates are absent. If the candidates are deleted, the order is
# back to "two scheduled jobs still fail; one watchdog setting is still reverted".
set -e
cd "${GITHUB_WORKSPACE:-.}"
python3 -I tests/unit/dec8-q11-lost-work.test.py

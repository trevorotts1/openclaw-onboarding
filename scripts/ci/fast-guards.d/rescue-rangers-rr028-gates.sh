#!/usr/bin/env bash
# Folded from .github/workflows/rescue-rangers-rr028-gates.yml (job rescue-rangers-rr028-gates). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: rescue-rangers-rr028-gates
( # step: Shell syntax gates
echo "--- step: "'Shell syntax gates'
set -e
fg_step='Shell syntax gates'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards rescue-rangers-rr028-gates: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash -n shared-utils/rr-readiness.sh
sh -n shared-utils/rr-readiness.sh
bash -n 65-rescue-receiver/wire.sh
bash -n 65-rescue-receiver/rr-readiness.sh
sh -n 65-rescue-receiver/rr-readiness.sh
bash -n 65-rescue-receiver/rr-intake-auth-check.sh
sh -n 65-rescue-receiver/rr-intake-auth-check.sh
command -v dash >/dev/null || sudo apt-get install -y dash
dash -n 65-rescue-receiver/rr-intake-auth-check.sh
bash -n 65-rescue-receiver/tests/test_intake_auth_check.sh
python3 -c "import ast; ast.parse(open('65-rescue-receiver/tests/stub-intake.py').read())"
bash -n tests/rescue/RR-028/lib-readiness-harness.sh
bash -n tests/rescue/RR-028/test_readiness_states.sh
bash -n tests/rescue/RR-028/test_safe_probe.sh
bash -n tests/rescue/RR-028/test_wire_install_vs_ready.sh
)
( # step: Readiness state machine, readback and digest keying
echo "--- step: "'Readiness state machine, readback and digest keying'
set -e
fg_step='Readiness state machine, readback and digest keying'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards rescue-rangers-rr028-gates: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash tests/rescue/RR-028/test_readiness_states.sh
)
( # step: Safe test claim / receipt / intended runtime / credential argv
echo "--- step: "'Safe test claim / receipt / intended runtime / credential argv'
set -e
fg_step='Safe test claim / receipt / intended runtime / credential argv'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards rescue-rangers-rr028-gates: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash tests/rescue/RR-028/test_safe_probe.sh
)
( # step: Installer-vs-ready, duplicate/field reconciliation, version independence
echo "--- step: "'Installer-vs-ready, duplicate/field reconciliation, version independence'
set -e
fg_step='Installer-vs-ready, duplicate/field reconciliation, version independence'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards rescue-rangers-rr028-gates: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash tests/rescue/RR-028/test_wire_install_vs_ready.sh
)
( # step: Unreadable cron list adds nothing (RRX-018 case 2, real wire.sh, live recorder)
echo "--- step: "'Unreadable cron list adds nothing (RRX-018 case 2, real wire.sh, live recorder)'
set -e
fg_step='Unreadable cron list adds nothing (RRX-018 case 2, real wire.sh, live recorder)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards rescue-rangers-rr028-gates: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash -n tests/rescue/RRX-WIRE/test_wire_unreadable_cron_list.sh
bash tests/rescue/RRX-WIRE/test_wire_unreadable_cron_list.sh
)
( # step: Escalation INTAKE auth self-check (4 classifications + credential route + runs under dash)
echo "--- step: "'Escalation INTAKE auth self-check (4 classifications + credential route + runs under dash)'
set -e
fg_step='Escalation INTAKE auth self-check (4 classifications + credential route + runs under dash)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards rescue-rangers-rr028-gates: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash 65-rescue-receiver/tests/test_intake_auth_check.sh
)
( # step: RR-027 credential gates (this change consumes the shared parser)
echo "--- step: "'RR-027 credential gates (this change consumes the shared parser)'
set -e
fg_step='RR-027 credential gates (this change consumes the shared parser)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards rescue-rangers-rr028-gates: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash tests/unit/rr027-rescue-env.test.sh
sh tests/unit/rr027-rescue-env.test.sh
)

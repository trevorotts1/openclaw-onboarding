# fast-guards.d

Every non-required CI check lives in ONE runner, `scripts/ci/fast_guards.py`, as a test inside a named suite. Five parallel
jobs (the `JOBS` table in the runner, run by `.github/workflows/fast-guards.yml`) run the suites.

**The rule: a new protection is a new test file added to an existing suite. No new suite, job or workflow file without
Trevor's approval.**

To add a test:

1. Put the test script (`<name>.sh`) in this folder, one script per test. Copy the shape of
   `installer-contracts-guard--credential-store.sh`.
2. Register it as its own `fast-guards.d/<name>.json` file (do not append to `../fast-guards.json`): `name`, `was`,
   `script`, `python311`, `suite` (one of the suites in `JOBS`), and `events` (`pull_request` and `push`, each with
   `branches` and `paths`; `paths: null` runs on every change).
3. The test runs only when one of its `paths` changes, when its own script or its registration changes, or when the
   runner or `fast-guards.yml` changes; the daily run on main runs every test.

`fast_guards.py` `load()` fails hard on a duplicate name, on a suite that is not in `JOBS`, and on any `.sh` in this
folder that no entry references. `python3 scripts/ci/fast_guards.py --list pull_request < changed-files.txt` shows what a
change selects.

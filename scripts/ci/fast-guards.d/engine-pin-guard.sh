#!/usr/bin/env bash
# engine-pin-guard: every skill's ENGINE-PIN.sha256 must equal the hash its own tool computes NOW.
#
# Why: the updater re-stamps a pin on the box (verify.sh stamp-pin, update-skills.sh X11 gate tail), which
# rewrites a file that is part of the skill's content hash. If the pin committed to main is stale, the
# box copy differs from the source tree and the updater's A2.5 early content-gate stops the whole install
# (observed on skill 59: ENGINE-MANIFEST.json skill_version was bumped in lockstep, the pin was not restamped).
#
# Method: for each skill that ships `verify.sh stamp-pin` (the very command the updater runs), copy the
# skill to a scratch dir, run stamp-pin there, and require the pin to be byte-identical to the committed one.
# Skills with no stamp-pin (50, 55) are recomputed with the exact file list their entry script hashes.
# Any ENGINE-PIN.sha256 found in a skill this guard does not know about FAILS (add it here).
# Fix a failure with:  bash <skill>/verify.sh stamp-pin
set -euo pipefail
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
sha() { if command -v sha256sum >/dev/null 2>&1; then sha256sum | awk '{print $1}'; else shasum -a 256 | awk '{print $1}'; fi; }
fail=0
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
known=" 50-email-engine 53-book-writer 54-anthology-writer 55-product-bio 57-social-media-in-a-box 59-anthology-engine "

for pin in [0-9]*/ENGINE-PIN.sha256; do
  s="${pin%%/*}"
  case "$known" in *" $s "*) ;; *) echo "FAIL: $pin exists but engine-pin-guard has no recipe for $s"; fail=1;; esac
done

for s in 53-book-writer 54-anthology-writer 57-social-media-in-a-box 59-anthology-engine; do
  rm -rf "$WORK/$s"; cp -R "$s" "$WORK/$s"
  if ! bash "$WORK/$s/verify.sh" stamp-pin >"$WORK/$s.log" 2>&1; then
    echo "FAIL: $s stamp-pin could not run:"; cat "$WORK/$s.log"; fail=1; continue
  fi
  if cmp -s "$s/ENGINE-PIN.sha256" "$WORK/$s/ENGINE-PIN.sha256"; then
    echo "OK: $s pin matches ($(tail -1 "$s/ENGINE-PIN.sha256"))"
  else
    echo "FAIL: $s ENGINE-PIN.sha256 is stale. committed: $(tail -1 "$s/ENGINE-PIN.sha256")  computed: $(tail -1 "$WORK/$s/ENGINE-PIN.sha256")"
    echo "      fix: bash $s/verify.sh stamp-pin   (then commit the pin)"; fail=1
  fi
done

chk() { # chk <skill> <computed>
  local pinned; pinned="$(tr -d ' \t\n' < "$1/ENGINE-PIN.sha256")"
  if [ "$pinned" = "$2" ]; then echo "OK: $1 pin matches ($pinned)"
  else echo "FAIL: $1 ENGINE-PIN.sha256 is stale. committed: $pinned  computed: $2"; fail=1; fi
}
chk 50-email-engine "$(cd 50-email-engine && cat tools/prove-email.py run_email_engine.py EMAIL-MANIFEST.json tools/launch_profiles.py tools/persona_canonical.py profiles/launch-email-families.json schema/email.schema.json intake/email-intake-questions.json | sha)"
chk 55-product-bio "$(cd 55-product-bio && cat run_product_bio.py scripts/_pb_common.py scripts/prove_pb_intake.py scripts/prove_pb_fidelity.py scripts/prove_pb_wordcount.py scripts/prove_pb_sections.py scripts/prove_pb_html.py scripts/prove_pb_authenticity.py PRODUCT-BIO-MANIFEST.json scripts/mc_board.py | sha)"

[ "$fail" -eq 0 ] || { echo "::error::engine-pin-guard: one or more ENGINE-PIN.sha256 files are stale (see FAIL lines)"; exit 1; }
echo "engine-pin-guard: all pins current"

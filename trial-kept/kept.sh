set -x
cd "$GITHUB_WORKSPACE"; RUN=trial-kept/run; S71=71-blackceo-signature-page; export PYTHONPATH="$PWD/trial-kept/site" SKILL71_BROWSER= ; bad=0
python3 86-ultimate-funnel-ai/ufa/adapters/skill71/desk.py check "$S71" "$RUN" copy || bad=1
python3 86-ultimate-funnel-ai/ufa/adapters/skill71/desk.py primary "$S71" "$RUN" || bad=1
python3 shared-utils/signature_launch/design/conversion/conversion_plan.py "$RUN" || bad=1
python3 $S71/scripts/assemble_page.py "$RUN" || bad=1
python3 $S71/scripts/validate_page.py $RUN/responsive-html/index.html --brand $RUN/brand/client-brand.json --mode page --run-dir $RUN > /tmp/vp 2>&1; r=$?; tail -40 /tmp/vp; echo "VALIDATE_PAGE $r"; [ $r = 0 ] || bad=1
python3 $S71/scripts/validate_design.py $RUN > /tmp/vd 2>&1; r=$?; tail -20 /tmp/vd; echo "VALIDATE_DESIGN $r"; [ $r = 0 ] || bad=1
python3 shared-utils/signature_launch/design/conversion/conversion_check.py $RUN > /tmp/cc 2>&1; r=$?; tail -20 /tmp/cc; echo "CONVERSION_CHECK $r"; [ $r = 0 ] || bad=1
python3 86-ultimate-funnel-ai/ufa/adapters/skill71/pictures.py "$PWD/$S71/scripts" "$PWD/trial-kept/shots" "$PWD/$RUN/responsive-html/index.html" || bad=1
exit $bad

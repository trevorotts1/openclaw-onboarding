#!/bin/bash
# new-engine.sh [onboarding branch or full commit]    both runs on that engine; without a word: branch OPUS-REAL-RUN-FIX
# It makes new side folders beside the old ones, runs both scripts' small tests, and only then points both runs at them
# (openclaw-now, nine-now). It starts no run, asks nobody, and changes nothing outside this folder and its two source clones.
set -euo pipefail
G="$(cd "$(dirname "$0")" && pwd)"; ONB="$G/../OWNBOX-ENGINE"; NINE="$G/../OWNBOX-ENGINE-999"; UFA=.claude/skills/ultimate-funnel-ai/standalone
export PYTHONDONTWRITEBYTECODE=1
git -C "$ONB" fetch -q origin "${1:-OPUS-REAL-RUN-FIX}"; git -C "$ONB" checkout -q --detach FETCH_HEAD; AT="$(git -C "$ONB" rev-parse HEAD)"; NEW="${AT:0:8}"
OC="$G/openclaw-side-$NEW"; NI="$G/nine-side-$NEW"
finish() { rm -rf "$OC.part" "$NI.part"; }; trap finish EXIT; finish

if [ ! -d "$OC" ]; then  # the four skills the run needs, and links to the owner's own settings and keys: no copies of those
  mkdir -p "$OC.part/skills" "$OC.part/secrets"
  git -C "$ONB" archive HEAD 86-ultimate-funnel-ai 71-blackceo-signature-page 06-ghl-install-pages shared-utils | tar -x -C "$OC.part/skills"
  ln -s "$HOME/.openclaw/openclaw.json" "$OC.part/openclaw.json"; ln -s "$HOME/.openclaw/secrets/.env" "$OC.part/secrets/.env"
  echo "$AT" > "$OC.part/from-main.txt"; mv "$OC.part" "$OC"
fi
if [ ! -d "$NI" ]; then  # 999 main with that engine and its page skills, by 999's own tools
  git -C "$NINE" fetch -q origin main; git -C "$NINE" reset -q --hard; git -C "$NINE" clean -qfd; git -C "$NINE" checkout -q --detach origin/main
  python3 "$ONB/scripts/sync_launch_family_to_999.py" --onboarding "$ONB" --nine "$NINE" | tail -3
  # the sync only seeds some files; a copy 999 never changed follows here (without ghl_media.py every picture upload is refused, 403)
  WAS="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["engine"]["commit"])' "$NINE/$UFA/pack-manifest.json")"
  python3 -I "$G/behind.py" "$ONB" "$NINE" "$WAS" | sed -n 's/^BEHIND \(.*\)  <-  \([^,]*\).*/\1|\2/p' | while IFS='|' read -r mine theirs; do
    case "$mine" in .claude/skills/ghl-install-pages/*|.claude/skills/convert-and-flow-operator/*|.claude/skills/blackceo-signature-page/*|.claude/skills/48-facebook-ad-generator/*|shared-utils/*)
      cp "$ONB/$theirs" "$NINE/$mine"; echo "follows: $mine";; esac
  done
  cp "$ONB/71-blackceo-signature-page/VERSION" "$ONB/71-blackceo-signature-page/skill-version.txt" "$NINE/.claude/skills/blackceo-signature-page/"
  python3 "$NINE/$UFA/pack.py" engine --from "$ONB/86-ultimate-funnel-ai" --commit "$AT"
  python3 "$NINE/$UFA/pack.py" check
  python3 - "$NINE/$UFA" "$NI.part/skills" <<'PY'
import sys; sys.path.insert(0, sys.argv[1])
from pathlib import Path
import pack  # its own copying, without its `caf` step, which looks at this Mac's own commands
for name, path in {**pack.OWN, **pack.NEEDS}.items():
    if name != "caf":
        assert pack.place(pack.ROOT / path, Path(sys.argv[2]) / name) == "copied", name
PY
  echo "$AT" > "$NI.part/from-main.txt"; git -C "$NINE" rev-parse HEAD > "$NI.part/from-999-main.txt"; mv "$NI.part" "$NI"
fi
cmp "$OC/skills/06-ghl-install-pages/tools/ghl_media.py" "$NI/skills/ghl-install-pages/tools/ghl_media.py"
OPENCLAW_ROOT="$OC" python3 "$G/ownbox-openclaw-run.py" --check
OWNBOX_SKILLS="$NI/skills" python3 "$G/ownbox-claude-nine-run.py" --check
ln -sfn "$(basename "$OC")" "$G/openclaw-now"; ln -sfn "$(basename "$NI")" "$G/nine-now"
echo "READY: both runs use onboarding $AT, Skill 86 $(cat "$OC/skills/86-ultimate-funnel-ai/skill-version.txt"). Next: bash $G/rehearse.sh"

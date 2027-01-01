#!/usr/bin/env bash
# tests/unit/skill70-pointer-keeps-block-heading.test.sh
#
# Finding 2b: the skill 36 QC sixth check ("MEMORY.md has GHL MCP install
# record", grep -qE 'GHL MCP Setup|skill 36|ghl-community-mcp') must keep
# passing after the slimming step moves blocks out of MEMORY.md. The check is
# NOT relaxed; instead the pointer left behind starts with the moved block's
# heading, word for word.
#
# Proves:
#   A. the roll slimming step (scripts/bootstrap-pointerize.py sweep) on a
#      MEMORY.md carrying the skill 36 install record leaves a pointer whose
#      text still satisfies the sixth check, pointer line 1 is the block
#      heading verbatim, and the reference file holds the REF zone
#   B. the skill 70 one-line pointer standard (playbook section 3 and
#      INSTRUCTIONS.md rule 1) requires the moved block's heading verbatim as
#      the pointer's WHAT, and the playbook template opens with it
#   C. control: a pointer that rewords the heading does NOT satisfy the sixth
#      check, while the heading-first pointer does (the check is not trivially
#      satisfied by any pointer; the caption fixture holds)
#   D. compact-bootstrap (the mechanical compaction engine) on the same record
#      without BEGIN/END markers classifies the section cold and stamps a
#      pointer whose line 1 is the heading verbatim, so the sixth check passes
# Exit 0 = all proven. Exit 1 = a case failed, 2 = tooling missing.

set -u
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/../.." && pwd)"
POINTERIZE="$REPO_ROOT/scripts/bootstrap-pointerize.py"
SK36_CU="$REPO_ROOT/36-ghl-mcp-setup/CORE_UPDATES.md"
S70="$REPO_ROOT/70-lean-core-file-system"
CHECK_RE='GHL MCP Setup|skill 36|ghl-community-mcp'
PASS=0; FAIL=0
ok(){ PASS=$((PASS+1)); echo "  ok   $*"; }
bad(){ FAIL=$((FAIL+1)); echo "  FAIL $*"; }

echo "skill70-pointer-keeps-block-heading battery"
command -v python3 >/dev/null 2>&1 || { echo "FATAL: python3 required"; exit 2; }
for f in "$POINTERIZE" "$SK36_CU" "$S70/lean-core-file-system-full.md" "$S70/INSTRUCTIONS.md"; do
  [ -f "$f" ] || { echo "FATAL: missing $f"; exit 2; }
done

WORK="$(mktemp -d 2>/dev/null || mktemp -d -t skill70pointerheading)"
trap 'rm -rf "$WORK"' EXIT

# --- the skill 36 MEMORY.md install record, verbatim from its CORE_UPDATES.md ---
python3 - "$SK36_CU" "$WORK/record.txt" <<'PY'
import sys
lines = open(sys.argv[1], encoding="utf-8").read().splitlines()
start = next(i for i, l in enumerate(lines) if l.startswith("## MEMORY.md"))
i0 = next(i for i in range(start, len(lines)) if lines[i].strip().startswith("```"))
i1 = next(i for i in range(i0 + 1, len(lines)) if lines[i].strip().startswith("```"))
open(sys.argv[2], "w", encoding="utf-8").write("\n".join(lines[i0 + 1:i1]).strip("\n") + "\n")
PY
[ -s "$WORK/record.txt" ] || { echo "FAIL: could not extract skill 36 MEMORY record"; exit 1; }
HEADING="$(head -1 "$WORK/record.txt")"   # "## GHL MCP Setup — Installed [DATE]"

# --- Case A: the roll slimming step keeps the sixth check green ---
mkdir -p "$WORK/a/ws" "$WORK/a/mf/bootstrap-references"
{
  printf '\n<!-- BEGIN skill:36-ghl-mcp-setup:memory -->\n'
  cat "$WORK/record.txt"
  printf '<!-- END skill:36-ghl-mcp-setup:memory -->\n\n## Owner notes\nsome note\n'
} > "$WORK/a/ws/MEMORY.md"
if grep -qE "$CHECK_RE" "$WORK/a/ws/MEMORY.md"; then
  ok "control: fixture MEMORY.md matches the sixth check before slimming"
else
  bad "control: fixture MEMORY.md does not match the sixth check before slimming"
fi

python3 "$POINTERIZE" sweep --bootstrap "$WORK/a/ws/MEMORY.md" \
  --ref-file "$WORK/a/mf/bootstrap-references/MEMORY.md" >/dev/null 2>&1
if grep -qE "$CHECK_RE" "$WORK/a/ws/MEMORY.md"; then
  ok "pointerize sweep: workspace MEMORY.md still matches the sixth check"
else
  bad "pointerize sweep: sixth check no longer matches workspace MEMORY.md"
fi
got="$(awk '/BEGIN skill:36-ghl-mcp-setup:memory/{getline; print; exit}' "$WORK/a/ws/MEMORY.md")"
if [ "$got" = "$HEADING" ]; then
  ok "pointerize sweep: pointer line 1 is the block heading verbatim"
else
  bad "pointerize sweep: pointer line 1 is '$got', expected '$HEADING'"
fi
if grep -qF '<!-- BEGIN REF skill:36-ghl-mcp-setup:memory -->' "$WORK/a/mf/bootstrap-references/MEMORY.md" 2>/dev/null; then
  ok "reference file carries the REF zone for the moved record"
else
  bad "reference file carries no REF zone for the moved record"
fi

# --- Case B: the one-line pointer standard names the moved heading verbatim ---
for f in "$S70/lean-core-file-system-full.md" "$S70/INSTRUCTIONS.md"; do
  if grep -qF "moved block's heading" "$f"; then
    ok "$(basename "$f") states the moved block's heading pointer rule"
  else
    bad "$(basename "$f") lacks the moved block's heading pointer rule"
  fi
done
if grep -qF '<moved block'"'"'s heading, verbatim>' "$S70/lean-core-file-system-full.md"; then
  ok "playbook template opens with the moved block's heading, verbatim"
else
  bad "playbook template does not open with the moved block's heading, verbatim"
fi

# --- Case C: control - rewording the heading breaks the sixth check ---
mkdir -p "$WORK/c"
printf '## GHL setup record\nGHL MCP access: the install record lives at %s/playbooks/ghl-mcp-setup.md. Read it whenever the user mentions MCP.\n' "$WORK" > "$WORK/c/renamed.md"
if grep -qE "$CHECK_RE" "$WORK/c/renamed.md"; then
  bad "control: a reworded pointer still matched the sixth check (check too loose)"
else
  ok "control: a reworded pointer does not match the sixth check"
fi
pl_main="$(printf '%s' "$HEADING" | sed 's/^## //')"
printf '%s: the install record lives at %s/playbooks/ghl-mcp-setup.md. Read it whenever the user mentions GHL MCP.\n' "$pl_main" "$WORK" > "$WORK/c/heading-first.md"
if grep -qE "$CHECK_RE" "$WORK/c/heading-first.md"; then
  ok "heading-first one-line pointer matches the sixth check"
else
  bad "heading-first one-line pointer does not match the sixth check"
fi

# --- Case D: compact-bootstrap (the other slimming engine) keeps the heading ---
mkdir -p "$WORK/d"
{ cat "$WORK/record.txt"; printf '\n## Owner notes\nsome note\n'; } > "$WORK/d/MEMORY.md"
out="$(python3 - "$REPO_ROOT/scripts/compact-bootstrap.py" "$WORK/d/MEMORY.md" <<'PY' 2>&1
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("compact_bootstrap", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
text = Path(sys.argv[2]).read_text(encoding="utf-8")
sections, spans, covered, _top = mod.parse(text)
mod.classify(sections, spans, covered, {})
sec = [s for s in sections if s.heading.startswith("GHL MCP Setup")][0]
ptr = mod.pointer_block(sec, Path("/fixture/References 4 Bootstrap/ghl.md"), mod.slug(sec.heading), mod.derive_triggers(sec))
print("KIND=" + sec.kind)
print("LINE1=" + ptr.splitlines()[0])
print("HASCHECK=" + ("yes" if any(t in ptr for t in ("GHL MCP Setup", "skill 36", "ghl-community-mcp")) else "no"))
PY
)"
if printf '%s\n' "$out" | grep -qx 'KIND=cold' \
   && printf '%s\n' "$out" | grep -qxF "LINE1=$HEADING" \
   && printf '%s\n' "$out" | grep -qx 'HASCHECK=yes'; then
  ok "compact-bootstrap: unmanaged section classified cold, pointer line 1 is the heading verbatim, sixth check matches"
else
  bad "compact-bootstrap pointer lost the heading: $(printf '%s' "$out" | tr '\n' ' ')"
fi

echo "skill70-pointer-keeps-block-heading battery: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]

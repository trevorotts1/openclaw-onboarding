╔══════════════════════════════════════════════════════════════╗
  MANDATORY TYP CHECK - READ THIS BEFORE ANYTHING ELSE
DO NOT SKIP. DO NOT PROCEED UNTIL THIS CHECK IS COMPLETE.

STEP 1: CHECK IF YOU HAVE BEEN TAUGHT THE TEACH YOURSELF PROTOCOL (TYP)

Before you read, learn, or execute ANY instruction in this document, you must
verify that you have already been taught the Teach Yourself Protocol (TYP).

HOW TO CHECK:
- Look in your AGENTS.md, TOOLS.md, or MEMORY.md for any mention of:
  "Teach Yourself Protocol" or "TYP"
- Look in your session context for prior TYP training
- Look for a tab called "Teach Yourself Protocol" in this same document

IF YOU HAVE BEEN TAUGHT TYP:
Proceed to the instructions below. Follow the TYP file storage structure.

IF YOU HAVE NOT BEEN TAUGHT TYP:
STOP IMMEDIATELY. Do not read further. Do not attempt to learn or execute
anything in this document. Stop and report to the user:

  "Teach Yourself Protocol (TYP) is not installed yet. This skill cannot
   be safely installed without TYP. Navigate to 01-teach-yourself-protocol/
   in the onboarding package and complete that installation first.
   Without TYP, core .md files will be bloated and tokens wasted."

DO NOT PROCEED PAST THIS POINT WITHOUT TYP CONFIRMED.

CONFLICT RULE (applies to all skill installs):
If this skill's SKILL.md, CORE_UPDATES.md, or any other file in this skill
folder conflicts with TYP regarding WHICH core .md files to update or WHAT
content to add, always follow this skill's files. The skill takes precedence
over TYP on core file update decisions. TYP governs the storage method (lean
summaries + file paths). The skill governs the content and which files it
touches. When in doubt: skill docs win.

TYP FILE STORAGE INSTRUCTIONS (only read this if TYP confirmed)

WHEN LEARNING THIS DOCUMENT, FOLLOW THIS STRUCTURE:

1. SAVE FULL DOCUMENTATION TO MASTER FILES FOLDER
   Find the OpenClaw master files folder in ~/Downloads/. It may be named:
   - OpenClaw Master Files
   - OpenClaw Master Documents
   - OpenClaw Documents
   - openclaw-master-files
   - openclaw master files
   - OpenClaw Files
   - openclaw-documents
   - Any variation of "openclaw" + "master" or "files" or "documents"
   Search case-insensitively. One word or two words. Plural or singular.
   If no folder is found, create: ~/Downloads/OpenClaw Master Files/

   Save this full document content as a .md file in that folder.

2. DO NOT DUMP FULL CONTENT INTO CORE .MD FILES
   AGENTS.md, TOOLS.md, and MEMORY.md must stay lean.
   Only add a brief summary and a file path reference to where the full
   documentation lives. Never paste thousands of lines into core files.

3. USE THE LABELED SECTIONS BELOW TO KNOW WHAT GOES WHERE
   Look for sections marked:
   [ADD TO AGENTS.md]
   [ADD TO TOOLS.md]
   [ADD TO MEMORY.md]
   Only add what is labeled. Nothing else goes into core files.

---

# INSTALL.md - Book-to-Persona Skill

> **N24 — Use the teach-yourself-protocol (Skill 01):** Before any action in this skill, the installing sub-agent MUST read every file under skills/01-teach-yourself-protocol/ and follow its procedural read-order. No shortcuts.


## STEP 0 - TYP PREREQUISITE CHECK (Do This Before Anything Else)

**Before installing this skill, the agent must have already learned Skill 01: Teach Yourself Protocol.**

Check now:
```
Search AGENTS.md and MEMORY.md for: "Teach Yourself Protocol" or "TYP"
```

**If TYP IS found in your core files:** Proceed to Step 1.

**If TYP is NOT found:** Stop. Skill 01 - Teach Yourself Protocol must be installed first. Navigate to 01-teach-yourself-protocol/ in the onboarding package and complete that installation. Return here after TYP is confirmed installed.

Do NOT proceed with this installation until TYP is confirmed installed.

---

## Step 1 - Activate TYP on This Skill Folder (Teach Yourself Protocol)

Run the Teach Yourself Protocol on this skill folder now. Read every .md file in this order:

1. SKILL.md (already read if you are here)
2. PIPELINE.md
3. CHECKLIST.md
4. GOOD-AND-BAD-EXAMPLES.md
5. PERSONA-ROUTER.md
6. GEMINI-RETRIEVAL-GUIDE.md
7. CORE_UPDATES.md
8. INSTALL.md (this file - you are reading it now)

**Track read status internally. After each file, log it as read and proceed to the next.**
**Do not proceed to Step 2 until all 8 files are confirmed read.**
After all reads: log "TYP complete for book-to-persona skill. Proceeding with installation."

---

## Step 1b - Copy Skill to OpenClaw Skills Folder

Copy this entire skill folder into the standard OpenClaw skills directory so the agent can reference it at runtime.

Run:
```bash
mkdir -p ~/.openclaw/skills/22-book-to-persona-coaching-leadership-system
cp -r /tmp/openclaw-onboarding/22-book-to-persona-coaching-leadership-system/* ~/.openclaw/skills/22-book-to-persona-coaching-leadership-system/
```

**Note:** If the onboarding package was extracted to a different location, replace `/tmp/openclaw-onboarding/22-book-to-persona-coaching-leadership-system/` with the actual path to this skill folder.

Verify:
```bash
ls ~/.openclaw/skills/22-book-to-persona-coaching-leadership-system/
```

**Expected output:** SKILL.md, INSTALL.md, PIPELINE.md, CHECKLIST.md, CORE_UPDATES.md, GOOD-AND-BAD-EXAMPLES.md, PERSONA-ROUTER.md, GEMINI-RETRIEVAL-GUIDE.md, personas/, pipeline/, agent-prompts/ all present.

If any files are missing, re-run the copy command above.

---

## Step 2 - Check Dependencies (REQUIRED - DO NOT SKIP)

This step must complete successfully before proceeding. The pipeline will fail if any dependency is missing.

### Step 2a - Install All Python Packages

Skill 22 runs its Python in its own environment, `~/.openclaw/.venv-skill22` (VPS: `/data/.openclaw/.venv-skill22`). It is built on the box's ONE canonical interpreter through the ONE-PYTHON resolver and is rebuilt by the updater whenever `python3` moves, so it keeps working across python upgrades.

**Run these TWO commands to install all required packages:**
```bash
bash ~/.openclaw/skills/shared-utils/oc-python.sh skill-venv ~/.openclaw/.venv-skill22
~/.openclaw/.venv-skill22/bin/python -m pip install --quiet google-genai numpy pdfplumber pypdf ebooklib aiohttp beautifulsoup4 mobi lxml
```

Never run `pip3 install ... --break-system-packages` or a bare `pip3 install`: the box's AGENTS.md rules forbid that shortcut, and packages installed outside the Skill 22 environment are not visible to its interpreter.

**What each package does:**
- `google-genai` + `numpy`: Gemini Engine vector search
- `pdfplumber`: Primary PDF text extraction
- `pypdf`: Fallback PDF reader
- `ebooklib`: EPUB text extraction
- `aiohttp`: Async HTTP client for pipeline
- `beautifulsoup4`: HTML parsing for MOBI files
- `mobi`: Direct MOBI file extraction
- `lxml`: XML parsing (required by ebooklib internally)

### Step 2b - Verify Each Package Individually

**Run this verification script against the Skill 22 interpreter. Each line should print "PASS":**
```bash
S22_PY=~/.openclaw/.venv-skill22/bin/python; [ -x "$S22_PY" ] || S22_PY=python3
echo "Testing google.genai..."; "$S22_PY" -c "import google.genai; print('PASS')" 2>&1 | grep -q "PASS" && echo "  google.genai: PASS" || echo "  google.genai: FAIL"
echo "Testing numpy..."; "$S22_PY" -c "import numpy; print('PASS')" 2>&1 | grep -q "PASS" && echo "  numpy: PASS" || echo "  numpy: FAIL"
echo "Testing pdfplumber..."; "$S22_PY" -c "import pdfplumber; print('PASS')" 2>&1 | grep -q "PASS" && echo "  pdfplumber: PASS" || echo "  pdfplumber: FAIL"
echo "Testing pypdf..."; "$S22_PY" -c "import pypdf; print('PASS')" 2>&1 | grep -q "PASS" && echo "  pypdf: PASS" || echo "  pypdf: FAIL"
echo "Testing ebooklib..."; "$S22_PY" -c "import ebooklib; print('PASS')" 2>&1 | grep -q "PASS" && echo "  ebooklib: PASS" || echo "  ebooklib: FAIL"
echo "Testing aiohttp..."; "$S22_PY" -c "import aiohttp; print('PASS')" 2>&1 | grep -q "PASS" && echo "  aiohttp: PASS" || echo "  aiohttp: FAIL"
echo "Testing bs4..."; "$S22_PY" -c "import bs4; print('PASS')" 2>&1 | grep -q "PASS" && echo "  beautifulsoup4: PASS" || echo "  beautifulsoup4: FAIL"
echo "Testing mobi..."; "$S22_PY" -c "import mobi; print('PASS')" 2>&1 | grep -q "PASS" && echo "  mobi: PASS" || echo "  mobi: FAIL"
echo "Testing lxml..."; "$S22_PY" -c "import lxml; print('PASS')" 2>&1 | grep -q "PASS" && echo "  lxml: PASS" || echo "  lxml: FAIL"
```

**If any show FAIL:** Re-run the Step 2a install commands and check for error messages. The QC script names the interpreter it probed and every package missing from it.

### Step 2c - Install Calibre (ebook-convert)

Calibre is required for Kindle format conversion (MOBI, AZW, AZW3, KFX).

**For Mac (Homebrew):**
```bash
brew install --cask calibre
```

**For Linux/VPS (apt-get):**
```bash
sudo apt-get update
sudo apt-get install calibre
```

**Verify installation:**
```bash
ebook-convert --version
```

Expected output should show version info (e.g., "ebook-convert (calibre 6.x)"). DRM-free files only.

### Step 2d - Verify GOOGLE_API_KEY

**Check your API key is set (presence-only — never prints the value):**
```bash
grep -q "GOOGLE_API_KEY" ~/.openclaw/secrets/.env && echo "GOOGLE_API_KEY: SET" || echo "GOOGLE_API_KEY: NOT-SET"
```

**If missing:** Add your Gemini API key to `~/.openclaw/secrets/.env`:
```
GOOGLE_API_KEY=your_key_here
```

**Graceful degradation if GOOGLE_API_KEY is missing or expired:**
- The Gemini indexer will not run (embedding search unavailable)
- The system falls back to `PERSONA-ROUTER.md` keyword matching (still works for all registered personas)
- Do NOT use `sys.exit(1)` in scripts when the key is missing -- log a warning and continue with keyword routing

### Step 2e - Dependency Check Complete Gate

**Before proceeding, confirm ALL checks passed:**

Run this final verification:
```bash
python3 << 'EOF'
import sys
errors = []

try:
    import google.genai
except ImportError as e:
    errors.append("google.genai: " + str(e))

try:
    import numpy
except ImportError as e:
    errors.append("numpy: " + str(e))

try:
    import pdfplumber
except ImportError as e:
    errors.append("pdfplumber: " + str(e))

try:
    import pypdf
except ImportError as e:
    errors.append("pypdf: " + str(e))

try:
    import ebooklib
except ImportError as e:
    errors.append("ebooklib: " + str(e))

try:
    import aiohttp
except ImportError as e:
    errors.append("aiohttp: " + str(e))

try:
    import bs4
except ImportError as e:
    errors.append("beautifulsoup4: " + str(e))

try:
    import mobi
except ImportError as e:
    errors.append("mobi: " + str(e))

try:
    import lxml
except ImportError as e:
    errors.append("lxml: " + str(e))

try:
    import subprocess
    result = subprocess.run(["ebook-convert", "--version"], capture_output=True, text=True)
    if result.returncode != 0:
        errors.append("Calibre (ebook-convert) not found")
except FileNotFoundError:
    errors.append("Calibre (ebook-convert) not found")

if errors:
    print("DEPENDENCY CHECK FAILED")
    print("The following dependencies are missing:")
    for err in errors:
        print(f"  - {err}")
    print("\nSTOP: Install missing dependencies before continuing.")
    sys.exit(1)
else:
    print("DEPENDENCY CHECK PASSED")
    print("All Python packages and Calibre are installed correctly.")
    sys.exit(0)
EOF
```

**STOP if you see "DEPENDENCY CHECK FAILED"** - Fix the listed issues before proceeding to Step 3.

**If you see "DEPENDENCY CHECK PASSED" - Continue to Step 3.**

---

## Step 3 - Locate or Create Master Files Folder

The skill stores all output in a "master files" folder. It looks for one before creating anything.

**Search order (check these locations in this order):**

```bash
# Run this to find existing master files folder
find ~/Downloads -maxdepth 2 -type d -iname "*openclaw*master*" -o \
  -type d -iname "*master*file*" -o \
  -type d -iname "*openclawmaster*" 2>/dev/null | head -5
```

**If a folder is found:** Use that exact folder. Do NOT rename it. Do NOT create a new one.

**If no folder is found:** Create the standard one:
```bash
mkdir -p ~/Downloads/openclaw-master-files/coaching-personas/books
mkdir -p ~/Downloads/openclaw-master-files/coaching-personas/text
mkdir -p ~/.openclaw/workspace/data/coaching-personas/personas
```

**Record the detected path** - you will use it for all file operations in this session.

---

## Step 4 - Verify Model Access

This skill requires three model connections. Check each one:


### Google Gemini (Required for Multimodal Embeddings)
Check for `GOOGLE_API_KEY` or `GEMINI_API_KEY` across all known env file locations:
```bash
_find_key "GOOGLE_API_KEY" || _find_key "GEMINI_API_KEY"
```
If missing, you MUST add your Google API key to `~/.openclaw/secrets/.env`. The multimodal embedding engine will crash without it.

### Phase 1 - Large-context model (client's choice, or client's configured default)

Phase 1 needs a large-context model for book extraction. No model is prescribed by name: ask the client which model they want to use, or use the client's configured default model (`agents.defaults.model` in their `openclaw.json`). The pipeline resolves the model at run time via `shared-utils/select_model.py`. Recommendation: a large-context model on a subscription-billed route where available, because extraction passes whole books at once and subscription billing keeps per-book cost flat.

Which provider keys are needed depends on the route of the client's chosen or configured default model. Check which are present:
```bash
_find_key() {
  local key_name="$1"
  for env_file in \
    "$HOME/.openclaw/secrets/.env" \
    "$HOME/.openclaw/.env" \
    "$HOME/.config/openclaw/.env"; do
    if [ -f "$env_file" ]; then
      val=$(grep "^${key_name}=" "$env_file" 2>/dev/null | cut -d= -f2- | tr -d '"')
      if [ -n "$val" ]; then
        echo "Found $key_name in $env_file"
        return 0
      fi
    fi
  done
  echo "$key_name not found in any env file"
  return 1
}

echo "Provider key availability (the resolved model's route decides which one is required):"
_find_key "OLLAMA_API_KEY" && echo "  ✓ Ollama Cloud route available"
_find_key "OPENROUTER_API_KEY" && echo "  ✓ OpenRouter route available"
# Codex OAuth checked in Step 4 above
```

The key for the resolved model's route must be present. If the client has neither chosen a model nor configured a default, ask them which model to use before proceeding.

### Phase 2 - Heavy reasoning model (same resolution as Phase 1)
Phase 2 uses the same `select_model.py --purpose-tier heavy` resolution: the client's choice, or the client's configured default model. **Do not configure Phase 2 to call a provider directly** - the selector handles resolution automatically.

### OAuth GPT route (only when the resolved model uses it)
If the client's chosen or configured default model routes via OpenClaw OAuth (an OAuth GPT model), check the token:
```bash
cat ~/.openclaw/agents/main/agent/auth-profiles.json | python3 -c "
import json,sys,datetime
d=json.load(sys.stdin)
p=d.get('profiles',{}).get('openai-codex:default',{})
exp=p.get('expires',0)
if exp:
    dt=datetime.datetime.fromtimestamp(exp/1000)
    print(f'Codex OAuth expires: {dt.strftime(\"%B %d, %Y\")}')
else:
    print('Codex OAuth: NOT FOUND - reconnect via OpenClaw CLI')
"
```

If Codex OAuth is not found or expired: reconnect via OpenClaw settings using your ChatGPT subscription.

---

## Step 5 - Install Gemini Vector Index (coaching-personas) — DOWNLOAD PREBUILT (DEFAULT)

> **DEFAULT PATH: download the prebuilt index.** This avoids re-embedding the full section-tagged index (~1,411 section rows across the published persona set — see `shared-utils/prebuilt-index/INDEX-MANIFEST.json` for exact current counts) and saves your Gemini API credits.
> Only fall back to local embedding (Step 5-FALLBACK) if the download fails or you are adding new books that are not in the prebuilt set.

### Step 5-A: Detect install path (Mac vs VPS)

```bash
if [ -d "/data/.openclaw" ]; then
  COACHING_DB_DIR="/data/.openclaw/workspace/data/coaching-personas"
else
  COACHING_DB_DIR="$HOME/.openclaw/workspace/data/coaching-personas"
fi
echo "Index install path: $COACHING_DB_DIR"
mkdir -p "$COACHING_DB_DIR"
```

### Step 5-B: Download prebuilt index from GitHub Release

```bash
# Single source of truth: shared-utils/prebuilt-index/INDEX-MANIFEST.json on the
# default branch. We read asset_url + sha256 from the manifest so this never
# drifts when a newer prebuilt index is released. If the manifest can't be
# fetched (offline box), fall back to the pinned current-release values below.
MANIFEST_URL="https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/main/shared-utils/prebuilt-index/INDEX-MANIFEST.json"
MANIFEST_JSON="$(curl -fsSL "$MANIFEST_URL" 2>/dev/null)"
ASSET_URL="$(printf '%s' "$MANIFEST_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["asset_url"])' 2>/dev/null)"
EXPECTED_SHA256="$(printf '%s' "$MANIFEST_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["sha256"])' 2>/dev/null)"
EXPECTED_CHUNKS="$(printf '%s' "$MANIFEST_JSON" | python3 -c 'import json,sys; print(int(json.load(sys.stdin).get("chunk_count",0) or 0))' 2>/dev/null)"
if [ -z "$ASSET_URL" ] || [ -z "$EXPECTED_SHA256" ]; then
  echo "Manifest unavailable — using pinned current-release values (v2.3.0)"
  ASSET_URL="https://github.com/trevorotts1/openclaw-onboarding/releases/download/prebuilt-index-v2.3.0/gemini-index.sqlite.gz"
  EXPECTED_SHA256="6cc5f9a1b649aab64cd7d4dc2fde1d9df72b2ee244607cf1e7567358a5fa3cdf"
fi
# Export the expected section-row count so the Step 5-E verifier can check it
# without re-fetching the manifest. Blank when the manifest was unreachable.
export EXPECTED_CHUNKS
echo "Index asset:     $ASSET_URL"
echo "Expected sha256: $EXPECTED_SHA256"
GZ_PATH="/tmp/gemini-index.sqlite.gz"

echo "Downloading prebuilt persona index (~90 MB; count from INDEX-MANIFEST.json)..."
curl -L --retry 3 --retry-delay 5 --fail \
  -H "Accept: application/octet-stream" \
  "$ASSET_URL" -o "$GZ_PATH"

if [ $? -ne 0 ]; then
  echo "DOWNLOAD FAILED — fall back to Step 5-FALLBACK (local embedding)"
  exit 1
fi
echo "Download complete."
```

### Step 5-C: Verify SHA256 (HARD FAIL if mismatch — do NOT install a corrupt index)

```bash
ACTUAL_SHA256="$(shasum -a 256 "$GZ_PATH" | awk '{print $1}')"
if [ "$ACTUAL_SHA256" != "$EXPECTED_SHA256" ]; then
  echo "SHA256 MISMATCH — ABORTING"
  echo "  Expected: $EXPECTED_SHA256"
  echo "  Got:      $ACTUAL_SHA256"
  echo "The downloaded file is corrupt. Delete /tmp/gemini-index.sqlite.gz and retry."
  exit 1
fi
echo "SHA256 verified: OK"
```

### Step 5-D: Decompress and install

```bash
echo "Decompressing..."
gunzip -c "$GZ_PATH" > "$COACHING_DB_DIR/gemini-index.sqlite"

if [ $? -ne 0 ]; then
  echo "GUNZIP FAILED — file may be corrupt. Retry download."
  exit 1
fi

DB_SIZE=$(du -sh "$COACHING_DB_DIR/gemini-index.sqlite" | awk '{print $1}')
echo "Index installed at: $COACHING_DB_DIR/gemini-index.sqlite ($DB_SIZE)"
rm -f "$GZ_PATH"
```

### Step 5-E: Verify the installed index is usable

```bash
python3 - <<'EOF'
import sqlite3, os, sys

coaching_db_dir = os.environ.get("COACHING_DB_DIR") or \
    ("/data/.openclaw/workspace/data/coaching-personas" if os.path.isdir("/data/.openclaw")
     else os.path.expanduser("~/.openclaw/workspace/data/coaching-personas"))
db_path = os.path.join(coaching_db_dir, "gemini-index.sqlite")

if not os.path.exists(db_path):
    print(f"FAIL: {db_path} not found")
    sys.exit(1)

conn = sqlite3.connect(db_path)
try:
    row = conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()
    chunk_count = row[0]
    print(f"Index verified: {chunk_count} rows in embeddings table")
    # The current asset is SECTION-TAGGED (one row per '## Section N', ~14 rows
    # per persona → ~1,411 rows for the published persona set), NOT the old per-paragraph index
    # (~7,615 rows). Prefer the manifest's exact chunk_count (exported by Step 5-B);
    # fall back to a conservative floor that still catches an empty/truncated DB.
    # The SHA256 hard gate in Step 5-C already guarantees the bytes match the
    # manifest, so this is a secondary sanity check.
    try:
        expected = int(os.environ.get("EXPECTED_CHUNKS") or 0)
    except ValueError:
        expected = 0
    floor = 500  # section-tagged asset is well above this even partially
    if expected > 0 and chunk_count != expected:
        print(f"FAIL: expected {expected} rows (from INDEX-MANIFEST.json), got {chunk_count}.")
        print("      The index does not match the current manifest. Delete the DB")
        print("      and re-run the download.")
        sys.exit(1)
    elif chunk_count < floor:
        print(f"FAIL: only {chunk_count} rows (< {floor}) — the index looks empty or")
        print("      truncated. Delete the DB and re-run the download.")
        sys.exit(1)
    else:
        print("PASS: prebuilt persona index ready for use")
except Exception as e:
    print(f"FAIL: could not query embeddings table: {e}")
    sys.exit(1)
finally:
    conn.close()
EOF
```

**Expected output:** `PASS: prebuilt persona index ready for use` with ~1,411 section rows (see INDEX-MANIFEST.json for the exact current count).

---

## Step 5-FALLBACK — Local Embedding (Only if Download Fails or Adding New Books)

Use this path ONLY when:
- The GitHub Release download above failed and cannot be retried
- You are adding client-specific books not in the prebuilt set (incremental indexing)

**Note:** This consumes Gemini API credits (one embedding call per section row). With ~1,411 section rows the full rebuild costs well under ~$0.60 at GA pricing (the older per-paragraph index was ~7,615 rows / ~$0.60–$1.20).

**Run the indexer after Step 5b-Deploy is complete:**
```bash
python3 ~/.openclaw/scripts/gemini-indexer.py --collection coaching-personas
```

Skill 23 will also call this indexer again to add workforce files on top of the personas. That incremental run is cheap (only new chunks are embedded).

**To add a new book to an existing prebuilt index (incremental — does NOT re-embed existing chunks):**
```bash
python3 ~/.openclaw/scripts/gemini-indexer.py --collection coaching-personas --incremental
```

**Verify persona search works:**
```bash
python3 ~/.openclaw/scripts/gemini-search.py "negotiation"
```

---

## Step 5b - Deploy Search Scripts to Agent Workspace

The Gemini search and indexer scripts must be in `~/.openclaw/workspace/scripts/` for agents to find them at runtime. Copy them from the skill folder now:

```bash
mkdir -p ~/.openclaw/workspace/scripts
cp ~/.openclaw/skills/22-book-to-persona-coaching-leadership-system/pipeline/gemini-search.py ~/.openclaw/scripts/gemini-search.py
cp ~/.openclaw/skills/22-book-to-persona-coaching-leadership-system/pipeline/gemini-indexer.py ~/.openclaw/scripts/gemini-indexer.py
chmod +x ~/.openclaw/scripts/gemini-search.py ~/.openclaw/scripts/gemini-indexer.py
```

Verify both files are deployed:
```bash
ls ~/.openclaw/scripts/gemini-*.py
```

**Expected output:** Both `gemini-search.py` and `gemini-indexer.py` listed.

If either file is missing, re-run the copy commands above. Without these files in `~/.openclaw/workspace/scripts/`, agents cannot search or re-index personas.

---

## Step 5a - SKILL 23 DEPENDENCY CHECK (MANDATORY)

**Skill 23 (AI Workforce Blueprint) requires Skill 22 to be fully installed first.**

**Pre-flight check for Skill 23:**
Before allowing Skill 23 to run, verify this Skill 22 installation is complete:

```bash
# Check if Gemini Vector Database "coaching-personas" exists
if python3 ~/.openclaw/scripts/gemini-indexer.py --status 2>/dev/null | grep -q "indexed"; then
  echo "✅ Skill 22 verified: coaching-personas collection exists"
  echo "Skill 23 may proceed"
else
  echo "❌ Skill 22 NOT complete: coaching-personas collection missing"
  echo "STOP: Install Skill 22 (Book-to-Persona) first before running Skill 23"
  exit 1
fi
```

**This check MUST pass before Skill 23 can run.**

---

## Step 6 - Set Up Weekly Auto-Update (Agent Handles This)

Run this command now - the agent executes it autonomously (`scripts/setup-weekly-update.sh`
is the cron INSTALLER; there is no `--setup-cron` flag on any updater — do not invoke
`scripts/update-skills.sh`, which is a retired, loud-failing shim, not the updater):

```bash
mkdir -p ~/.openclaw/skills/scripts
SETUP_SCRIPT=""
for candidate in \
  "/tmp/openclaw-onboarding/scripts/setup-weekly-update.sh" \
  "$HOME/.openclaw/skills/scripts/setup-weekly-update.sh"; do
  if [ -f "$candidate" ]; then
    SETUP_SCRIPT="$candidate"
    break
  fi
done
if [ -n "$SETUP_SCRIPT" ]; then
  cp "$SETUP_SCRIPT" ~/.openclaw/skills/scripts/setup-weekly-update.sh
  chmod +x ~/.openclaw/skills/scripts/setup-weekly-update.sh
  bash ~/.openclaw/skills/scripts/setup-weekly-update.sh
else
  echo "Setup script not found in onboarding package. Skip and note in completion report."
fi
```

**What this does:** Installs a cron job that runs every Sunday at 3:00 AM. It curls the
LATEST repo-root `update-skills.sh` from GitHub (never a stale local copy, never
`scripts/update-skills.sh`), which verifies installed content (not just the version
stamp), applies drift, and writes a silent UPDATE PENDING flag to AGENTS.md for the
agent's next session — no gateway restart, no client-facing auto-notify.

**Verify it was installed:**
```bash
crontab -l | grep update-restart-if-needed
```
Should show: `0 3 * * 0 $HOME/.openclaw/skills/.update-restart-if-needed`

**Prebuilt index and fleet-refresh:** When a new prebuilt index release is published, the shared manifest at `shared-utils/prebuilt-index/INDEX-MANIFEST.json` in this repo will be updated with a new `asset_url` and `sha256`. After `update-skills.sh` runs and pulls a new version of this skill, re-run Steps 5-A through 5-E to refresh the local index. You do NOT need to re-embed — just download the new `.gz` from the updated `asset_url` in the manifest. The manifest's `release_tag` field always points to the canonical latest prebuilt release.

---

## Step 7 - Update Core Files

See `CORE_UPDATES.md` for exactly what to add to which files.
The updates are concise - a summary paragraph plus a reference path. No bulk content is added to core files.

---

## Step 8 - Pipeline Execution Test

After all infrastructure is set up, verify the pipeline is operational by running a dry test.

### 8a - Verify text extraction works

Pick any PDF in the books folder (or use a small test PDF) and confirm pdfplumber can extract text:

```bash
python3 -c "
import pdfplumber, os, glob

books_dir = os.path.expanduser('~/Downloads/openclaw-master-files/coaching-personas/books')
pdfs = glob.glob(os.path.join(books_dir, '*.pdf'))
if not pdfs:
    print('NO PDFs found in books/ folder. Add a book PDF to test.')
else:
    pdf_path = pdfs[0]
    with pdfplumber.open(pdf_path) as pdf:
        text = ''
        for page in pdf.pages[:5]:
            t = page.extract_text()
            if t:
                text += t
    print(f'Extracted {len(text)} chars from first 5 pages of {os.path.basename(pdf_path)}')
    if len(text) > 100:
        print('Text extraction: PASS')
    else:
        print('Text extraction: FAIL - check PDF is not image-only or DRM-protected')
"
```

If no PDFs exist yet, skip this sub-step - extraction will be tested on the first real book run.

### 8b - Verify model connectivity (the client's chosen or configured default model)

The pipeline resolves its model via `shared-utils/select_model.py`: the client's choice, or the client's configured default model. No model is prescribed by name, so verify the model the client actually resolved. First read it from the client's configuration (if the client named a specific model for this skill, set `MODEL_ID` to that model instead):

```bash
MODEL_ID="$(python3 -c "
import json,os
cfg=json.load(open(os.path.expanduser('~/.openclaw/openclaw.json')))
m=cfg.get('agents',{}).get('defaults',{}).get('model')
print(m.get('primary','') if isinstance(m,dict) else (m or ''))
")"
echo "Resolved model: ${MODEL_ID:-NONE CONFIGURED}"
```

If `MODEL_ID` is empty, STOP: ask the client which model to use, or have them set `agents.defaults.model` in `openclaw.json`, then re-run this step. Do not substitute a model of your own choosing.

**If the resolved model routes via Ollama Cloud (ID starts with `ollama/`):**
```bash
OLLAMA_KEY="$(grep OLLAMA_API_KEY ~/.openclaw/secrets/.env 2>/dev/null | cut -d= -f2 || python3 -c "import json; print(json.load(open('${HOME}/.openclaw/openclaw.json')).get('models',{}).get('providers',{}).get('ollama',{}).get('apiKey',''))")"
BARE_MODEL="${MODEL_ID#ollama/}"
curl -s https://ollama.com/api/chat \
  -H "Authorization: Bearer $OLLAMA_KEY" \
  -H "Content-Type: application/json" \
  -d "{\"model\":\"$BARE_MODEL\",\"messages\":[{\"role\":\"user\",\"content\":\"Reply with only: CONNECTED\"}],\"stream\":false}" \
  | python3 -c "import json,sys; r=json.load(sys.stdin); print('Ollama Cloud (resolved model):', r.get('message',{}).get('content','FAILED'))"
```

**If the resolved model routes via OpenRouter (ID starts with `openrouter/`):**
```bash
BARE_MODEL="${MODEL_ID#openrouter/}"
curl -s https://openrouter.ai/api/v1/chat/completions \
  -H "Authorization: Bearer $(grep OPENROUTER_API_KEY ~/.openclaw/secrets/.env | cut -d= -f2)" \
  -H "Content-Type: application/json" \
  -d "{\"model\":\"$BARE_MODEL\",\"messages\":[{\"role\":\"user\",\"content\":\"Reply with only: CONNECTED\"}],\"max_tokens\":10}" \
  | python3 -c "import json,sys; r=json.load(sys.stdin); print('OpenRouter (resolved model):', r.get('choices',[{}])[0].get('message',{}).get('content','FAILED'))"
```

**If the resolved model routes via OAuth GPT (ID starts with `codex/` or `openai-codex/`):** the connectivity test is confirming the OAuth token is valid and not expired (Step 4 check above).

**Expected:** the resolved model replies CONNECTED (or, for the OAuth route, shows a future expiration date).

### 8c - Verify Phase 2 model connectivity (same resolution as Phase 1)

Phase 2 uses the same model resolution as Phase 1: the client's choice, or the client's configured default model. Use the 8b test above against the Phase 2 resolution.
If it fails, verify the API key for the resolved model's route is correct.

### 8d - Verify Phase 3 model connectivity (same resolution as Phase 1)

Phase 3 uses the same model resolution as Phase 1. If the resolved model routes via OpenClaw OAuth, the connectivity test is confirming the token is valid and not expired (already done in Step 4). For other routes, use the 8b test.

If the resolved Phase 3 model fails mid-run, the pipeline re-resolves via `select_model.py` with the failed model excluded. Fallback triggers: API error, rate limit (429), HTTP timeout (60 min for Phase 3 as of v9.5.2, 30 min for Phases 1/2), or output under 5,000 characters.

### 8e - Verify output directory structure

```bash
MASTER_DIR=~/Downloads/openclaw-master-files/coaching-personas
echo "Checking output directories..."
for dir in books text personas; do
  if [ -d "$MASTER_DIR/$dir" ]; then
    echo "  $dir/ EXISTS ($(ls "$MASTER_DIR/$dir" 2>/dev/null | wc -l | tr -d ' ') items)"
  else
    echo "  $dir/ MISSING - creating now"
    mkdir -p "$MASTER_DIR/$dir"
  fi
done
echo "Output structure: READY"
```

### 8f - Confirm pipeline is operational

After 8a-8e pass, the pipeline is ready. To process a book, the agent runs:

```
Run Book Intelligence Pipeline on: [book title or path to PDF]
```

This triggers the full sequence:
1. **Text extraction** - pdfplumber extracts to `text/[book-slug].txt`
2. **Phase 1 (resolved via `select_model.py --purpose-tier heavy`)** - The client's choice, or the client's configured default model. Spawns sub-agent with extraction prompt + book text. Output: `personas/[author]-[book-slug]/extraction-notes.md`
3. **Phase 2 (same resolution as Phase 1)** - Spawns sub-agent with analysis prompt + extraction notes. Output: `personas/[author]-[book-slug]/analysis-notes.md`
4. **Phase 3 (same resolution as Phase 1)** - Spawns sub-agent with synthesis prompt + extraction + analysis notes. Output: `personas/[author]-[book-slug]/persona-blueprint.md`. On failure, the selector re-resolves with the failed model excluded.
5. **Gemini Engine indexing** - Runs `python3 ~/.openclaw/scripts/gemini-indexer.py` to make the new persona searchable.

**Verify each phase completed** by checking:
- File exists at the expected path
- File is not empty and exceeds minimum character thresholds (extraction: 5,000+, analysis: 3,000+, blueprint: 10,000+)
- `pipeline-status.json` in the master files folder shows `COMPLETE` for each phase

**Output files land in:**
```
~/.openclaw/workspace/data/coaching-personas/personas/[author]-[book-slug]/
  ├── extraction-notes.md     (Phase 1 output)
  ├── analysis-notes.md       (Phase 2 output)
  └── persona-blueprint.md    (Phase 3 output - the deployable persona)
```

---

## Step 8g - Full Pipeline Verification Test

Run one book through the complete 3-phase pipeline to verify the entire system works end-to-end:

1. Pick any PDF from the books/ folder (or use a provided sample book)
2. Run the orchestrator with the Skill 22 interpreter (the venv from Step 2a; plain `python3` when that venv is absent):
```bash
~/.openclaw/.venv-skill22/bin/python ~/.openclaw/skills/22-book-to-persona-coaching-leadership-system/pipeline/orchestrator.py --single [book-slug]
```
Replace `[book-slug]` with the filename slug of the book (e.g., `clear-atomic-habits` for a book by James Clear on Atomic Habits).

3. Verify all three output files were created:
```bash
PERSONA_DIR=~/.openclaw/workspace/data/coaching-personas/personas/[book-slug]
echo "Checking pipeline output..."
for file in extraction-notes.md analysis-notes.md persona-blueprint.md; do
  if [ -f "$PERSONA_DIR/$file" ]; then
    chars=$(wc -c < "$PERSONA_DIR/$file" | tr -d ' ')
    echo "  $file: EXISTS ($chars characters)"
  else
    echo "  $file: MISSING - pipeline failed at this phase"
  fi
done
```

4. Check extraction-notes.md is at least 5,000 characters
5. Check persona-blueprint.md has all 14 sections present:
```bash
grep -c "^## Section" "$PERSONA_DIR/persona-blueprint.md"
```
Expected output: 14. If fewer, the synthesis phase did not complete fully.

If any check fails, the pipeline is not working. Review the error output from orchestrator.py and fix before proceeding.

If no PDF books are available yet, this step can be deferred until the first book is added. Mark it as PENDING in your checklist and run it on the first real book.

---

---

## 🔴 GATEWAY RESTART PROTOCOL - NEVER TRIGGER AUTONOMOUSLY

**During this installation, you may encounter instructions to restart the OpenClaw gateway.**

**YOU ARE FORBIDDEN from triggering gateway restarts yourself.**

### Correct Process
When a gateway restart is needed:
1. **STOP** - Do NOT execute the restart command
2. **NOTIFY** the user: "This installation requires an OpenClaw gateway restart to complete."
3. **INSTRUCT**: "Type `/restart` in Telegram to trigger it"
4. **WAIT** for user action - do NOT proceed until confirmed

### Forbidden Actions
- Do NOT run `openclaw gateway restart` without explicit user permission
- Do NOT say "I'll restart the gateway now" without asking first
- Do NOT assume the user wants the restart

---

## Step 9 - Confirm Ready

Run through this checklist:
- [ ] All 8 skill .md files read (TYP complete)
- [ ] Gemini Engine installed and returning version
- [ ] pdfplumber installed
- [ ] ebooklib installed
- [ ] Calibre ebook-convert available
- [ ] Master files folder located or created
- [ ] API key for the resolved model's route confirmed (for example `OLLAMA_API_KEY` or `models.providers.ollama.apiKey` in openclaw.json for an Ollama Cloud model, `OPENROUTER_API_KEY` for an OpenRouter model)
- [ ] If additional configured models could serve as runtime fallbacks, their route keys are confirmed too
- [ ] Resolved model connectivity verified in Step 8b (and Codex OAuth token confirmed if the resolved model uses the OAuth route)
- [ ] Gemini Vector Database coaching-personas installed — prebuilt asset downloaded + SHA256 verified (Step 5), OR local embedding fallback completed
- [ ] Gemini Engine test query returns results
- [ ] Core files updated per CORE_UPDATES.md (Step 7)
- [ ] Pipeline execution test passed (Step 8)

When all boxes are checked: log "Book-to-Persona skill fully installed. Gemini Vector Database active. Pre-built personas ready (run: python3 ~/.openclaw/scripts/gemini-indexer.py --status to see count). Pipeline verified operational. Ready to process new books or query personas."

---

## 🚀 ACTIVATION (REQUIRED - DO NOT SKIP)

**Reading files is NOT activation. You must EXECUTE the activation steps.**

Teach Yourself means READ. Activate means EXECUTE.

### Prerequisites
- [ ] Skill 01 (Teach Yourself Protocol) installed
- [ ] Python 3.8+ available
- [ ] GOOGLE_API_KEY in ~/.openclaw/secrets/.env

### Teach Yourself (COMPLETE BEFORE ACTIVATION)
1. Read SKILL.md
2. Read PIPELINE.md
3. Read CHECKLIST.md
4. Read GOOD-AND-BAD-EXAMPLES.md
5. Read PERSONA-ROUTER.md
6. Read GEMINI-RETRIEVAL-GUIDE.md
7. Read CORE_UPDATES.md
8. Read INSTALL.md (this file)

### ACTIVATION Steps

#### Step 1: COPY Gemini scripts to workspace
```bash
mkdir -p ~/.openclaw/workspace/scripts
cp ~/.openclaw/skills/22-book-to-persona-coaching-leadership-system/pipeline/gemini-*.py ~/.openclaw/workspace/scripts/
chmod +x ~/.openclaw/scripts/gemini-*.py
```

#### Step 2: INSTALL Python dependencies
```bash
bash ~/.openclaw/skills/shared-utils/oc-python.sh skill-venv ~/.openclaw/.venv-skill22
~/.openclaw/.venv-skill22/bin/python -m pip install --quiet google-genai numpy pdfplumber pypdf ebooklib aiohttp beautifulsoup4 mobi lxml
```

#### Step 3: INSTALL prebuilt index (download — no Gemini credits consumed)

This is the DEFAULT path. Run Steps 5-A through 5-E from the Step 5 section above.
One-liner for copy-paste (Mac):
```bash
COACHING_DB_DIR="$HOME/.openclaw/workspace/data/coaching-personas"
mkdir -p "$COACHING_DB_DIR"
MANIFEST_URL="https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/main/shared-utils/prebuilt-index/INDEX-MANIFEST.json"
MJSON="$(curl -fsSL "$MANIFEST_URL" 2>/dev/null)"
ASSET_URL="$(printf '%s' "$MJSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["asset_url"])' 2>/dev/null)"
EXPECTED_SHA="$(printf '%s' "$MJSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["sha256"])' 2>/dev/null)"
[ -z "$ASSET_URL" ] && ASSET_URL="https://github.com/trevorotts1/openclaw-onboarding/releases/download/prebuilt-index-v2.3.0/gemini-index.sqlite.gz"
[ -z "$EXPECTED_SHA" ] && EXPECTED_SHA="6cc5f9a1b649aab64cd7d4dc2fde1d9df72b2ee244607cf1e7567358a5fa3cdf"
GZ=/tmp/gemini-index.sqlite.gz
curl -L --retry 3 --fail "$ASSET_URL" -o "$GZ" && \
ACTUAL=$(shasum -a 256 "$GZ" | awk '{print $1}') && \
{ [ "$ACTUAL" = "$EXPECTED_SHA" ] && echo "SHA256 OK" || { echo "SHA256 MISMATCH — aborting"; exit 1; }; } && \
gunzip -c "$GZ" > "$COACHING_DB_DIR/gemini-index.sqlite" && \
rm -f "$GZ" && \
echo "Index installed at $COACHING_DB_DIR/gemini-index.sqlite"
```

VPS path — replace `$HOME/.openclaw` with `/data/.openclaw`:
```bash
COACHING_DB_DIR="/data/.openclaw/workspace/data/coaching-personas"
mkdir -p "$COACHING_DB_DIR"
MANIFEST_URL="https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/main/shared-utils/prebuilt-index/INDEX-MANIFEST.json"
MJSON="$(curl -fsSL "$MANIFEST_URL" 2>/dev/null)"
ASSET_URL="$(printf '%s' "$MJSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["asset_url"])' 2>/dev/null)"
EXPECTED_SHA="$(printf '%s' "$MJSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["sha256"])' 2>/dev/null)"
[ -z "$ASSET_URL" ] && ASSET_URL="https://github.com/trevorotts1/openclaw-onboarding/releases/download/prebuilt-index-v2.3.0/gemini-index.sqlite.gz"
[ -z "$EXPECTED_SHA" ] && EXPECTED_SHA="6cc5f9a1b649aab64cd7d4dc2fde1d9df72b2ee244607cf1e7567358a5fa3cdf"
GZ=/tmp/gemini-index.sqlite.gz
curl -L --retry 3 --fail "$ASSET_URL" -o "$GZ" && \
ACTUAL=$(sha256sum "$GZ" | awk '{print $1}') && \
{ [ "$ACTUAL" = "$EXPECTED_SHA" ] && echo "SHA256 OK" || { echo "SHA256 MISMATCH — aborting"; exit 1; }; } && \
gunzip -c "$GZ" > "$COACHING_DB_DIR/gemini-index.sqlite" && \
rm -f "$GZ" && \
echo "Index installed at $COACHING_DB_DIR/gemini-index.sqlite"
```

> **Fallback only:** If the download fails, run `python3 ~/.openclaw/scripts/gemini-indexer.py --collection coaching-personas` to build locally (consumes Gemini API credits).

#### Step 4: VERIFY index status
```bash
python3 ~/.openclaw/scripts/gemini-indexer.py --status
```
Expected: Shows "coaching-personas" collection with the published persona set (~1,411 section rows; see INDEX-MANIFEST.json for exact current counts).

#### Step 5: APPLY CORE_UPDATES.md
Add entries from CORE_UPDATES.md to:
- AGENTS.md (persona selection protocol)
- TOOLS.md (Gemini Engine reference)
- MEMORY.md (persona query logging)

#### Step 6: RUN QC checks
Execute ALL checks in QC.md:
- Verify Python packages installed
- Test Gemini indexer returns status
- Test persona search returns results
- Verify 40 pre-built personas indexed

#### Step 7: CONFIRM to client
Send confirmation:
- ✅ 40 pre-built personas indexed and searchable
- ✅ Gemini Engine active for persona retrieval
- ✅ Pipeline ready to process new books
- ⚠️ Any pending items (missing API keys, etc.)

**ACTIVATION IS COMPLETE when all steps are done.**
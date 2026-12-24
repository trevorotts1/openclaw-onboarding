"""F114: the engine pack builder.

A1  Built twice from one commit, the two archives have the same digest.
A2  Every file a skill's entry point imports is in the archive: each entry point's --help or self-check
    runs from the unpacked archive in an empty home folder.
    Every repository file the packed code names by path is in the archive too: a file loaded by path fails
    without a word when it is missing (test_a2_every_repository_file_...). A shared helper loaded by its name
    without ".py" counts the same, and the KIE adapter takes a slot from the unpacked archive.
A3  The archive holds no secret, no client name and no absolute path that starts with a home folder.
A4  No file of Skill 6, 44 or 71 differs from the repository's copy at that commit.

Standard library only, no network, no browser. Manifest: 86-ultimate-funnel-ai/pack/manifest.json.
"""
from __future__ import annotations

import ast
import fnmatch
import hashlib
import importlib.util
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / "86-ultimate-funnel-ai"
BUILD_SCRIPT = SKILL / "scripts" / "build_pack.py"
MANIFEST_PATH = SKILL / "pack" / "manifest.json"
ROSTER_HASHES = ROOT / "scripts" / "ci" / "fast-guards.d" / "no-client-names-guard.hashes"
SKILL_PREFIXES = ("06-ghl-install-pages/", "44-convert-and-flow-operator/", "71-blackceo-signature-page/")
BINARY_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz",
                   ".woff", ".woff2", ".ttf", ".mp3", ".mp4", ".skill")
STDLIB = set(sys.stdlib_module_names) | {"__future__"}

# Public or placeholder values that are not secrets:
# - the Convert & Flow public web API key that Skill 6/44 use to mint a browser session (public client config);
# - the AWS documentation example key named in shared-utils/secret_helper.py;
# - the made-up key in the engine's F31 snapshot test.
PUBLIC_VALUES = (
    "AIzaSyB_w3vX" + "msI7WeQtrIOkjR6xTRVN5uOieiE",
    "AKIAIOSFODNN" + "7EXAMPLE",
    "sk-abcdefghijklmnop" + "qrstuvwxyz",
)

SECRET_PATTERNS = (
    ("private key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("AWS access key id", re.compile(r"(?<![A-Z0-9])AKIA[0-9A-Z]{16}(?![A-Z0-9])")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b")),
    ("provider secret key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("Stripe key", re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
)
# The row: no absolute path that starts with a home folder, the Mac's, Linux's or root's.
HOME_PATH = re.compile(r"(?<![A-Za-z0-9_.-])/(?:Users|Volumes|home|root)/[A-Za-z0-9._<>-]+")
# Packages that are installed, never packed. Any other import with no file in the archive is a gap.
INSTALLED = {"PIL", "click", "cv2", "docx", "jsonschema", "numpy", "playwright", "prompt_toolkit", "pypdf",
             "requests", "setuptools"}
WORD = re.compile(r"[A-Za-z0-9]+")


# ---------------------------------------------------------------------------
# archive helpers
# ---------------------------------------------------------------------------

def git_head(repo: Path) -> str:
    try:
        out = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                             capture_output=True, text=True, check=True)
        return out.stdout.strip() or "test-commit"
    except (OSError, subprocess.CalledProcessError):
        return "test-commit"


def run_build(out: Path, commit: str, cwd: Path) -> dict:
    proc = subprocess.run(
        [sys.executable, "-I", str(BUILD_SCRIPT), "--repo-root", str(ROOT), "--out", str(out), "--commit", commit],
        cwd=str(cwd), capture_output=True, text=True, timeout=1800)
    if proc.returncode != 0:
        raise AssertionError(f"build_pack failed (exit {proc.returncode}): {proc.stderr[-2000:]}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_member_name(name: str) -> bool:
    if not name or name.startswith("/") or "\\" in name or "\x00" in name:
        return False
    return ".." not in name.split("/") and name != "."


def archive_text_members(tar_path: Path):
    """Yield (member, text) for regular text files; binary members are skipped by suffix or NUL."""
    with tarfile.open(tar_path, "r:gz") as tar:
        for member in tar:
            if not member.isfile() or member.name.lower().endswith(BINARY_SUFFIXES):
                continue
            fh = tar.extractfile(member)
            data = fh.read() if fh else b""
            if b"\x00" in data[:4096]:
                continue
            yield member, data.decode("utf-8", errors="ignore")


def archive_members(tar_path: Path) -> dict[str, tarfile.TarInfo]:
    with tarfile.open(tar_path, "r:gz") as tar:
        return {m.name: m for m in tar.getmembers() if m.isfile()}


# ---------------------------------------------------------------------------
# A3 scanners
# ---------------------------------------------------------------------------

def secret_hits(text: str) -> list[tuple[int, str]]:
    """(line, category) for secret-shaped values outside the documented public/placeholder values."""
    for value in PUBLIC_VALUES:
        text = text.replace(value, "")
    hits = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for category, rx in SECRET_PATTERNS:
            if rx.search(line):
                hits.append((lineno, category))
    return hits


class ClientNameScanner:
    """Hash-based search for roster client names, reusing the repository guard's hash list.

    The guard's list holds sha256 hashes of full names, separator compounds, box slugs/hostnames
    (phrases), non-dictionary first names (tokens_ci) and first names inside identifiers
    (tokens_ident). Dictionary-word title-case tokens are skipped: over a whole corpus they hit
    common English words in titles and prose. A distinctive first name that is part of a two-word
    proper name is left to the phrase set, so a cited public figure in Skill 71's reference
    notes is not mistaken for a client; a standalone first name, a full name or a slug fails.
    """

    def __init__(self, hashes: dict):
        self.phrases = set(hashes.get("phrases") or ())
        self.tokens_ci = set(hashes.get("tokens_ci") or ())
        self.tokens_ident = set(hashes.get("tokens_ident") or ())
        self._cache: dict[str, str] = {}

    def _sha(self, word: str) -> str:
        value = self._cache.get(word)
        if value is None:
            value = hashlib.sha256(word.lower().encode("utf-8")).hexdigest()
            self._cache[word] = value
        return value

    def hits(self, text: str) -> list[tuple[int, str]]:
        out = []
        for lineno, line in enumerate(text.splitlines(), 1):
            found = set()
            words = [(m.group(0), m.start(), m.end()) for m in WORD.finditer(line)]
            for index, (word, start, end) in enumerate(words):
                lower = word.lower()
                hashed = self._sha(lower)
                embedded = (start > 0 and line[start - 1] in "_-") or (end < len(line) and line[end] in "_-")
                if hashed in self.tokens_ident and embedded:
                    found.add("name in identifier")
                if hashed in self.tokens_ci:
                    title_neighbour = False
                    for other in (index - 1, index + 1):
                        if 0 <= other < len(words):
                            ow, os_, oe = words[other]
                            between = line[oe:start] if other < index else line[end:os_]
                            if ow[:1].isupper() and between == " ":
                                title_neighbour = True
                    if not title_neighbour:
                        found.add("first name")
            # Full names and compounds: runs of title-case words.
            i = 0
            while i < len(words):
                if words[i][0][:1].isupper():
                    j = i + 1
                    while (j < len(words) and j - i < 6 and words[j][0][:1].isupper()
                           and line[words[j - 1][2]:words[j][1]] == " "):
                        j += 1
                    seq = [words[k][0].lower() for k in range(i, j)]
                    for a in range(len(seq)):
                        for b in range(a + 2, min(len(seq), a + 6) + 1):
                            for sep in (" ", "-", "_", "", "."):
                                if self._sha(sep.join(seq[a:b])) in self.phrases:
                                    found.add("full name or slug")
                    i = j
                else:
                    i += 1
            # Slugs, hostnames and compound identifiers: words joined only by - _ .
            i = 0
            while i < len(words):
                j = i
                seps = []
                while j + 1 < len(words) and line[words[j][2]:words[j + 1][1]] in ("-", "_", "."):
                    seps.append(line[words[j][2]:words[j + 1][1]])
                    j += 1
                if j > i:
                    seq = [words[k][0].lower() for k in range(i, j + 1)]
                    for a in range(len(seq)):
                        for b in range(a + 2, min(len(seq), a + 6) + 1):
                            joined = "".join(seq[k] + (seps[k] if k < len(seq) - 1 else "")
                                             for k in range(a, b))
                            if self._sha(joined) in self.phrases:
                                found.add("full name or slug")
                            for sep in ("-", "_", "."):
                                if self._sha(sep.join(seq[a:b])) in self.phrases:
                                    found.add("full name or slug")
                i = j + 1
            if found:
                out.append((lineno, ", ".join(sorted(found))))
        return out


def load_roster_hashes() -> dict:
    data = json.loads(ROSTER_HASHES.read_text(encoding="utf-8"))
    return {k: set(data.get(k) or ()) for k in ("phrases", "tokens_ci", "tokens_ident", "tokens_title")}


def operator_path_hits(text: str) -> list[str]:
    """Home-folder and external-volume paths in text."""
    return HOME_PATH.findall(text)


# ---------------------------------------------------------------------------
# A2 static import closure (works over archive member names)
# ---------------------------------------------------------------------------

def module_imports(source: str) -> list[tuple[str, int, list[str]]]:
    """(module, relative level, imported names) for every import in the file, those inside functions too."""
    found: list[tuple[str, int, list[str]]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.extend((alias.name, 0, []) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.append((node.module or "", node.level, [a.name for a in node.names]))
    return found


def entry_import_closure(entry_path: str, sources: dict[str, str], member_names: set[str], dirs: set[str]) -> tuple[set[str], list[str]]:
    """Files reachable from one entry script's imports, plus the modules the archive has no file for."""
    resolved: set[str] = set()
    missing: list[str] = []

    def resolve(module: str, level: int, current: str):
        parts = [p for p in module.split(".") if p] if module else []
        bases = []
        if level:
            base = posixpath.dirname(current)
            for _ in range(level - 1):
                base = posixpath.dirname(base)
            bases.append(base)
        else:
            base = posixpath.dirname(current)
            while True:
                bases.append(base)
                if base in ("", "."):
                    break
                parent = posixpath.dirname(base)
                if parent == base:
                    break
                base = parent
            bases.extend(["shared-utils", ""])
        for base in bases:
            prefix = posixpath.join(base, *parts) if base else posixpath.join(*parts)
            for candidate in (prefix + ".py", posixpath.join(prefix, "__init__.py")):
                if candidate in member_names:
                    return candidate
            if prefix.rstrip("/") + "/" in dirs:
                return prefix  # namespace package: imported names resolve as submodules
        if not level and parts:  # a script that puts another folder of the archive on its path first
            tails = ("/" + "/".join(parts) + ".py", "/" + "/".join(parts) + "/__init__.py")
            return min((name for name in member_names if name.endswith(tails)), default=None)
        return None

    stack = [entry_path]
    seen: set[str] = set()
    while stack:
        current = stack.pop()
        if current in seen or current not in sources:
            continue
        seen.add(current)
        for module, level, names in module_imports(sources[current]):
            top = module.split(".")[0] if module else ""
            if level == 0 and (not top or top in STDLIB or top in INSTALLED):
                continue
            target = resolve(module, level, current)
            if target in member_names:
                resolved.add(target)
                stack.append(target)
                for name in names:
                    sub = resolve(module + "." + name if module else name, level, current)
                    if sub in member_names:
                        resolved.add(sub)
                        stack.append(sub)
            elif target is not None and target + "/" in dirs:
                for name in names:
                    sub = resolve(module + "." + name if module else name, level, current)
                    if sub in member_names:
                        resolved.add(sub)
                        stack.append(sub)
            else:
                missing.append(module or ".")
    return resolved, sorted(set(missing))


# ---------------------------------------------------------------------------
# A2 files named by path (no import statement names them)
# ---------------------------------------------------------------------------

NAMED_FILE = re.compile(r"^[\w.@/-]*[\w-]+\.(?:py|sh|json|md|ya?ml|txt|html|css|js|mjs|toml|csv)$")
SHELL_WORD = re.compile(r"[\w.@/-]*[\w-]+\.(?:py|sh)\b")
CODE_SUFFIXES = (".py", ".sh")
BY_NAME = re.compile(r"""\+\s*["']\.py["']""")  # a file name put together as name + ".py"
PATH_CALLS = {"join", "joinpath", "Path", "PurePath", "PurePosixPath"}
# Folders of stored runs. A run's own output (copy/public-copy.md) also ends the path of a run somebody stored in
# the repository, so a data file is never matched by its end inside one of these.
STORED_RUNS = re.compile(r"(?:^|/)(?:tests?|fixtures|examples?|evidence|working)/")

# Repository files the packed code names that stay out of the archive ON PURPOSE, each with its reason. No other
# missing file is accepted, and a line here that no longer names a missing file fails the test.
LEFT_OUT = {
    # The pack holds no skill's own tests (the manifest's exclude lists). Only a skill's QC script names them.
    "06-ghl-install-pages/tests/test_*.py": "Skill 6's tests, run by qc-ghl-install-pages.sh in the repository",
    "71-blackceo-signature-page/tests/*.py": "Skill 71's tests, run by a full verify.sh; --capabilities runs none",
    "44-convert-and-flow-operator/tools/engine/tests/test_*.py":
        "Skill 44's tests, listed as sources in Skill 6's checkpoint.py and opened by nothing there",
    "48-facebook-ad-generator/scripts/test_ad_preflight.py":
        "a test file; ad_sync_check.py compares it in the repository, and no engine test runs ad_sync_check.py",
    "44-convert-and-flow-operator/tests/test_*.py": "Skill 44's tests, run by qc-convert-and-flow.sh in the repository",
    "lib-shared.sh": "sourced by qc-ghl-install-pages.sh, Skill 6's QC of the repository; no entry point runs it",
    "scripts/guard-ghl-*.sh": "run by qc-ghl-install-pages.sh, Skill 6's QC of the repository, as above",
    # Named as words, never opened.
    "05-ghl-setup/INSTRUCTIONS.md": "where a fact was read, in a capability table; no code opens it",
    "29-ghl-convert-and-flow/references/*.md": "where a fact was read, in a capability table; no code opens it",
    "36-ghl-mcp-setup/ghl-mcp-setup-full.md": "where a fact was read, in a capability table; no code opens it",
    "49-signature-funnel/run_signature_funnel.py": "the name given to a made-up module in a self-check",
    "49-signature-funnel/scripts/prove_sf_*.py": "phase labels in prove_sf_cert.py's table; it opens none of them",
    "23-ai-workforce-blueprint/scripts/resume-workforce-build.sh": "named in a message to a box's operator",
    "scripts/unpark-build.sh": "named in a message to a box's operator",
    "scripts/ensure-pipeline-crons.sh": "named in a message to a box's operator",
    "scripts/weekly-full-update.sh": "named in the description of a box's update cron, which runs from that box",
    # Skill 44's and Skill 71's own QC of an installed box or of the repository; no entry point runs them.
    "38-conversational-ai-system/scripts/*.sh":
        "Skill 44's QC scripts look for Skill 38 and say FAIL WF-19 in words when it is absent; the engine never "
        "asks for --conversational",
    "docs/tools/check_lattice_citation.py": "qc-convert-and-flow.sh prints SKIP when the repository tool is absent",
    "scripts/check-skill71-parity.py": "preflight_installed.py asks whether it sits in the repository: absent is "
                                       "the true answer in the pack",
    # Whole other skills. The specification packs the engine and Skills 6, 44 and 71; the engine runs these as
    # children from the folder the host gives for that skill and answers NotAvailable when the skill is absent.
    "49-signature-funnel/scripts/*_wrapper.py": "Skill 49's entry scripts, named by the stand-in child in tests/F23",
    "49-signature-funnel/scripts/landing_bridge.py": "Skill 49's entry script, named by the stand-in in tests/F23",
    "49-signature-funnel/scripts/translate_thank_you_result.py": "Skill 49's entry script, as above",
    "50-email-engine/email-engine-entry.sh": "Skill 50's entry script, run from the host's folder for Skill 50",
    "56-sales-page-assets/sales-page-assets-entry.sh": "Skill 56's entry script, named by the stand-in in tests/F23",
    "23-ai-workforce-blueprint/scripts/send-dashboard-link.sh":
        "Skill 23's script, run from the host's folder for Skill 23. It sources platform/common.sh, which names three "
        "home folders (row A3). Engine tests F09 and F60 look for the repository's copy and cannot pass from the pack",
    "83-black-friday-launcher/launcher_core/cli.py":
        "Skill 83 whole: launcher_intake.py hands its command to Skill 83's own program, and prints 'Skill 83 not "
        "found' and exits 2 when it is absent",
    # Skill 6's check of a client's own server. Its self-test's made-up paths start with a home folder (row A3) and
    # are left as they are; the pack has no server to provision, and browser_manager.sh passes over a missing file.
    "06-ghl-install-pages/tools/ghl_vps_provision_check.py":
        "Skill 6's provisioning check of a client's server; browser_manager.sh skips it when the file is absent",
}


def named_paths(name: str, source: str) -> list[str]:
    """Every path text one packed file holds.

    Python: each string, and the fixed end of a path put together from strings (a / "b" / "c.py",
    os.path.join(a, "b", "c.py"), Path(a, "b", "c.py")). Shell: each word that ends in .py or .sh outside a comment.
    """
    if not name.endswith(".py"):
        return [m.group(0) for line in source.splitlines() if not line.lstrip().startswith("#")
                for m in SHELL_WORD.finditer(re.sub(r"\$\{?\w+\}?", " ", line))]  # "$ROOT/a/b.sh" names a/b.sh

    def text(node):
        return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None

    def operands(node):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return operands(node.left) + operands(node.right)
        return [node]

    tree, joined, found = ast.parse(source), set(), []
    for node in ast.walk(tree):
        parts = []
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            parts = operands(node)
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in PATH_CALLS:
            parts = list(node.args)
        tail = []
        for part in reversed(parts):
            if text(part) is None:
                break
            tail.insert(0, text(part))
            joined.add(id(part))
        if tail:
            found.append("/".join(tail))
    found.extend(text(n) for n in ast.walk(tree) if text(n) is not None and id(n) not in joined)
    return found


def path_ends(files) -> dict[str, set[str]]:
    """Each file under every end of its path: a/b/c.py under a/b/c.py and b/c.py, and under c.py when it is code.
    A data file in a folder of stored runs is left out."""
    ends: dict[str, set[str]] = {}
    for path in files:
        parts = path.split("/")
        if path.endswith(CODE_SUFFIXES):
            ends.setdefault(parts[-1], set()).add(path)
        if path.endswith(CODE_SUFFIXES) or not STORED_RUNS.search(path):
            for i in range(len(parts) - 1):
                ends.setdefault("/".join(parts[i:]), set()).add(path)
    return ends


def files_named_but_not_packed(name: str, source: str, repo_files: set, repo_ends: dict, packed: set) -> set[str]:
    """Repository files this packed file names by path that the archive does not hold.

    Also the modules a Python file imports that sit in its own folder, a folder above it or shared-utils: a helper
    loaded by path is as lost when its own import has no file.

    A path of two parts or more is tried from the file's own folder and from every folder above it; a bare file name
    in the file's own folder. A path found neither way has its folder worked out at run time
    (skill_folder / "scripts" / "x.py"): if it has two parts or more, or is a code file, it is matched by its end
    against the whole repository, and counts as packed when the archive holds any file with that end.
    """
    missing: set[str] = set()
    for raw in named_paths(name, source):
        rel = "/".join(p for p in raw.replace("\\", "/").split("/") if p not in ("", ".", ".."))
        if not NAMED_FILE.match(rel):
            continue
        folders = [posixpath.dirname(name)]
        while "/" in rel and folders[-1]:
            folders.append(posixpath.dirname(folders[-1]))
        hits = {posixpath.join(folder, rel) for folder in folders} & repo_files
        if not hits and not any(p.endswith("/" + rel) for p in packed):
            hits = repo_ends.get(rel, set())
        missing |= hits - packed
    if name.endswith(".py"):  # and the modules it imports from its own folder, a folder above it, or shared-utils
        here = posixpath.dirname(name)
        for module, level, names in module_imports(source):
            parts = [p for p in module.split(".") if p]
            if not level and (not parts or parts[0] in STDLIB or parts[0] in INSTALLED):
                continue
            bases = [here]
            for _ in range(max(level - 1, 0)):
                bases = [posixpath.dirname(bases[0])]
            while not level and bases[-1]:
                bases.append(posixpath.dirname(bases[-1]))
            bases += [] if level else ["shared-utils"]
            stems = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)] + ["/".join(parts + [n]) for n in names]
            for base in bases:
                for stem in stems:  # a folder with __init__.py is the module when a file of the same name sits beside it
                    found = [f for f in (posixpath.join(base, stem, "__init__.py"), posixpath.join(base, stem + ".py"))
                             if f in repo_files]
                    missing |= set(found[:1]) - packed
        if BY_NAME.search(source):  # loader("helper") that opens helper.py: the file is named without its ending
            for node in ast.walk(ast.parse(source)):
                for arg in node.args if isinstance(node, ast.Call) else ():
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.isidentifier():
                        missing |= {f for f in (posixpath.join(here, arg.value + ".py"), f"shared-utils/{arg.value}.py")
                                    if f in repo_files} - packed
    return missing


def repository_files() -> tuple[set[str], set[str]]:
    """(every file of the repository at this commit, those of them that are links), from git; the folder without it."""
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-s", "-z"], capture_output=True, text=True, check=True)
        rows = [row.split("\t", 1) for row in out.stdout.split("\0") if row]
        return {path for _, path in rows}, {path for meta, path in rows if meta.startswith("120000")}
    except (OSError, subprocess.CalledProcessError):
        files, links = set(), set()
        for folder, folders, names in os.walk(ROOT):
            folders[:] = [f for f in folders if f not in (".git", "node_modules", "__pycache__")]
            for file_name in names:
                rel = (Path(folder) / file_name).relative_to(ROOT).as_posix()
                files.add(rel)
                if (Path(folder) / file_name).is_symlink():
                    links.add(rel)
        return files, links


# ---------------------------------------------------------------------------
# tests
# ---------------------------------------------------------------------------

class PackBuilderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="f114-pack-"))
        cls.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        cls.commit = git_head(ROOT)
        cls.out_a = cls.tmp / "out-a"
        cls.out_b = cls.tmp / "out-b"
        cls.cwd_b = cls.tmp / "cwd-b"
        cls.cwd_b.mkdir(parents=True, exist_ok=True)
        cls.result_a = run_build(cls.out_a, cls.commit, cls.tmp)
        time.sleep(1.1)
        cls.result_b = run_build(cls.out_b, cls.commit, cls.cwd_b)
        cls.archive_a = Path(cls.result_a["archive"])
        cls.archive_b = Path(cls.result_b["archive"])
        cls.version = cls.archive_a.name[len("ultimate-funnel-pack-"):-len(".tar.gz")]
        cls.list_a = cls.out_a / cls.manifest["file_list_file"].format(version=cls.version)
        cls.list_b = cls.out_b / cls.manifest["file_list_file"].format(version=cls.version)
        cls.digest_a = cls.out_a / cls.manifest["archive_digest_file"].format(version=cls.version)
        cls.digest_b = cls.out_b / cls.manifest["archive_digest_file"].format(version=cls.version)
        cls.sidecar = json.loads(cls.list_a.read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # -- F114-A1 -----------------------------------------------------------
    def test_a1_built_twice_from_one_commit_has_one_digest(self):
        self.assertEqual(self.result_a["archive_sha256"], self.result_b["archive_sha256"])
        self.assertEqual(sha256_file(self.archive_a), sha256_file(self.archive_b))
        self.assertEqual(self.digest_a.read_bytes(), self.digest_b.read_bytes())
        self.assertEqual(self.list_a.read_bytes(), self.list_b.read_bytes())
        line = self.digest_a.read_text(encoding="utf-8").strip()
        self.assertEqual(line, f"{self.result_a['archive_sha256']}  {self.archive_a.name}")
        self.assertEqual(self.result_b["archive_sha256"], self.sidecar["archive_sha256"])
        self.assertEqual(self.sidecar["source_commit"], self.commit)
        self.assertEqual(self.sidecar["version"], (SKILL / "skill-version.txt").read_text(encoding="utf-8").strip())
        self.assertEqual(self.sidecar["archive"], self.archive_a.name)

        members = archive_members(self.archive_a)
        names = sorted(members)
        self.assertEqual(names, sorted(self.sidecar["files"][i]["path"] for i in range(len(self.sidecar["files"]))))
        self.assertIn("pack-manifest.json", members)
        for name in names:
            self.assertTrue(safe_member_name(name), f"unsafe archive member name: {name!r}")
        listed = {row["path"]: row for row in self.sidecar["files"]}
        self.assertEqual(listed["pack-manifest.json"]["sha256"], self._member_sha(self.archive_a, "pack-manifest.json"))
        with tarfile.open(self.archive_a, "r:gz") as tar:
            inner = json.loads(tar.extractfile("pack-manifest.json").read())
        self.assertEqual(inner["source_commit"], self.commit)
        self.assertEqual(inner["version"], self.sidecar["version"])
        self.assertEqual([row["path"] for row in inner["files"]],
                         sorted(path for path in names if path != "pack-manifest.json"))
        self.assertNotIn("pack-manifest.json", {row["path"] for row in inner["files"]})

    def _member_sha(self, tar_path: Path, name: str) -> str:
        with tarfile.open(tar_path, "r:gz") as tar:
            return sha256_bytes(tar.extractfile(name).read())

    # -- F114-A2 -----------------------------------------------------------
    def test_a2_entry_points_run_from_unpacked_archive_in_empty_home(self):
        member_info = archive_members(self.archive_a)
        member_names = set(member_info)
        dirs = {""}
        for name in member_names:
            parent = posixpath.dirname(name)
            while parent and parent not in dirs:
                dirs.add(parent)
                parent = posixpath.dirname(parent)
        sources = {}
        with tarfile.open(self.archive_a, "r:gz") as tar:
            for member in tar:
                if member.isfile() and member.name.endswith((".py", ".sh")):
                    data = tar.extractfile(member).read()
                    if b"\x00" not in data[:4096]:
                        sources[member.name] = data.decode("utf-8", errors="ignore")
        entry_points = self.manifest["entry_points"]
        self.assertTrue({ep["skill"] for ep in entry_points} >=
                        {"06-ghl-install-pages", "44-convert-and-flow-operator", "71-blackceo-signature-page"})
        needed_by_entry = []
        needed_all: set[str] = set()
        for ep in entry_points:
            cwd = ep["cwd"]
            argv = list(ep["argv"])
            script = next((t for t in argv if isinstance(t, str) and t.endswith((".py", ".sh"))), None)
            self.assertIsNotNone(script, f"entry point has no script: {ep}")
            entry_rel = f"{cwd}/{script}"
            self.assertIn(entry_rel, member_names, f"entry point missing from archive: {entry_rel}")
            needed = {entry_rel}
            for extra in ep.get("support") or []:
                self.assertIn(extra, member_names, f"entry point support file missing from archive: {extra}")
                needed.add(extra)
            if script.endswith(".py"):
                closure, missing = entry_import_closure(entry_rel, sources, member_names, dirs)
                self.assertEqual(missing, [], f"{entry_rel} imports modules missing from the archive: {missing}")
                self.assertTrue(closure <= member_names)
                needed |= closure
            needed_by_entry.append((ep, entry_rel, needed))
            needed_all |= needed
        for name in sorted(sources):
            if name.startswith(SKILL_PREFIXES) and name.endswith(".py") and "__main__" in sources[name]:
                _, missing = entry_import_closure(name, sources, member_names, dirs)
                self.assertEqual(missing, [], f"{name} imports modules missing from the archive: {missing}")
        needed_bytes: dict[str, bytes] = {}
        with tarfile.open(self.archive_a, "r:gz") as tar:
            for member in tar:
                if member.isfile() and member.name in needed_all:
                    needed_bytes[member.name] = tar.extractfile(member).read()

        unpacked = self.tmp / "unpacked"
        if unpacked.exists():
            shutil.rmtree(unpacked)
        unpacked.mkdir(parents=True)
        empty_home = self.tmp / "empty-home"
        empty_home.mkdir(exist_ok=True)
        tmpdir = self.tmp / "entry-tmp"
        tmpdir.mkdir(exist_ok=True)
        for rel, data in needed_bytes.items():
            dest = unpacked / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            if member_info[rel].mode & 0o111:
                dest.chmod(0o755)

        for ep, entry_rel, _ in needed_by_entry:
            cwd = ep["cwd"]
            argv = list(ep["argv"])
            script = next(t for t in argv if isinstance(t, str) and t.endswith((".py", ".sh")))
            run_argv = []
            for token in argv:
                if token == "python3":
                    run_argv.append(sys.executable)
                elif token == "bash":
                    run_argv.append(shutil.which("bash") or "/bin/bash")
                else:
                    run_argv.append(token)
            env = {
                "HOME": str(empty_home),
                "TMPDIR": str(tmpdir),
                "PATH": os.path.dirname(sys.executable) + ":/usr/bin:/bin:/usr/sbin:/sbin",
                "LANG": "C.UTF-8",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            proc = subprocess.run(run_argv, cwd=str(unpacked / cwd), env=env, capture_output=True,
                                  text=True, timeout=120)
            output = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, f"{entry_rel} exited {proc.returncode} from the unpacked archive: {output[-1500:]}")
            self.assertNotIn("not found", output, f"{entry_rel} ran without a file it needs: {output[-1500:]}")
            if script.endswith(".py") and "--help" in argv:
                self.assertIn("usage:", output.lower(), f"{entry_rel} --help printed no usage")
            if script.endswith(".sh"):
                self.assertIn("CAP ", output, f"{entry_rel} self-check printed no capabilities")

        # Its --help stops before Skill 82 is loaded, so it is also asked to refuse a map it can only judge after that.
        proc = subprocess.run([sys.executable, "-c", "import thank_you_host as t; t.host({}, {}, 'out')"], env=env, text=True,
                              cwd=str(unpacked / "44-convert-and-flow-operator/tools/siglaunch"), capture_output=True, timeout=120)
        self.assertIn("HostRefused: map: expected the fulfillment-map envelope", proc.stderr)

    def test_a2_files_loaded_by_path_from_neighbour_skills_load_from_the_unpacked_archive(self):
        """No import statement names them and --help stops before them, so Skill 71's own loaders are called."""
        unpacked, home = self.tmp / "whole", self.tmp / "whole-home"
        home.mkdir()
        with tarfile.open(self.archive_a, "r:gz") as tar:
            tar.extractall(unpacked)
        for ask in ("import stage_executor as s; s._kie74_receipt().delegation_receipt._cert_module().load_operator_key",
                    "import stage_gate as s; s._kie74_receipt_module().binding_problems",
                    "import no_pitch_scan as s; assert s.default_scanner().is_file()",
                    "import run_page_role_stages as s; assert s.resolve_model('kie')",
                    "import stage_executor as s; assert 'models.json' in s.prompt_budget('gpt-image-2-6')['source']"):
            with self.subTest(ask):
                proc = subprocess.run([sys.executable, "-c", ask], cwd=str(unpacked / "71-blackceo-signature-page/scripts"),
                                      env={"HOME": str(home), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"},
                                      capture_output=True, text=True, timeout=120)
                self.assertEqual(proc.returncode, 0, proc.stderr[-800:])
        # Skill 23's persona selector and task splitter, which persona_blend.py loads by path and Skill 6's persona
        # ladder passes over without a word when they are missing.
        proc = subprocess.run([sys.executable, "-c", "import persona_blend as b; assert b._selector().__file__.endswith("
                               "'persona-selector-v2.py'); assert b._decompose().__file__.endswith('decompose-task.py')"],
                              cwd=str(unpacked / "23-ai-workforce-blueprint/scripts"), capture_output=True, text=True,
                              env={"HOME": str(home), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr[-800:])
        # Skill 74's adapter loads the shared KIE counter by name and refuses every new job without it, and the
        # counter refuses without Skill 75's pace file. One slot is taken for a made-up key; nothing is sent.
        ask = ("import os, kie_live_adapter as k; a = k.Adapter(env=dict(os.environ, KIE_API_KEY='made-up')); a._take_slot(); "
               "c = k._shared_module('kie_counter'); assert c.pace()[0] >= 1; "
               "assert c.counter_file(dict(os.environ, KIE_API_KEY='made-up')).is_file()")
        proc = subprocess.run([sys.executable, "-c", ask], cwd=str(unpacked / "74-kie-live-adapter/scripts"), capture_output=True,
                              text=True, timeout=120, env={"HOME": str(home), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1",
                                                           "DSAF_GOVERNOR_DIR": str(self.tmp / "kie-counter")})
        self.assertEqual(proc.returncode, 0, proc.stderr[-800:])
        # These two pass over a missing helper without a word, so the helper itself is asked for.
        for folder, module in (("06-ghl-install-pages/tools", "cc_board"),
                               ("44-convert-and-flow-operator/tools/engine/cli_anything/gohighlevel/utils", "safety_gate")):
            with self.subTest(module):
                ask = (f"import {module} as m; m._cc_host_header('http://127.0.0.1:1'); "
                       "assert m._cc_host_header._fn.__name__ == 'host_header_for', m._cc_host_header._fn")
                proc = subprocess.run([sys.executable, "-c", ask], cwd=str(unpacked / folder), capture_output=True, text=True,
                                      env={"HOME": str(home), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}, timeout=120)
                self.assertEqual(proc.returncode, 0, proc.stderr[-800:])

    def test_a2_every_repository_file_the_packed_code_names_by_path_is_in_the_archive(self):
        """The whole kind, not one file: a file loaded by path is often tried, not found and passed over in silence."""
        packed = set(archive_members(self.archive_a))
        repo_files, links = repository_files()
        repo_ends = path_ends(repo_files - links)  # a link repeats a real file under a second path
        self.assertGreater(len(repo_files), len(packed), "the repository's own file list could not be read")
        named: dict[str, set[str]] = {}
        with tarfile.open(self.archive_a, "r:gz") as tar:
            for member in tar:
                if member.isfile() and member.name.endswith(CODE_SUFFIXES):
                    source = tar.extractfile(member).read().decode("utf-8", errors="ignore")
                    for target in files_named_but_not_packed(member.name, source, repo_files, repo_ends, packed):
                        named.setdefault(target, set()).add(member.name)
        allowed = {target for target in named if any(fnmatch.fnmatchcase(target, rule) for rule in LEFT_OUT)}
        gaps = [f"{target}  <- {', '.join(sorted(named[target])[:3])}" for target in sorted(set(named) - allowed)]
        self.assertEqual(gaps, [], "packed code names repository files the archive does not hold:\n" + "\n".join(gaps))
        stale = [rule for rule in LEFT_OUT if not any(fnmatch.fnmatchcase(target, rule) for target in named)]
        self.assertEqual(stale, [], "LEFT_OUT lines that name no missing file any more")

    def test_a2_a_file_named_by_path_and_missing_from_the_archive_is_found_each_way_it_can_be_named(self):
        repo = {"a/tools/run.py", "a/tools/near.json", "shared/helper.py", "shared/data.json", "b/scripts/far.py",
                "b/structure/table.json", "c/tool.sh", "a/tools/kept.py", "b/scripts/kept.py", "z/README.md"}
        ends = path_ends(repo)

        def missing(source, packed=("a/tools/run.py",), name="a/tools/run.py"):
            return files_named_but_not_packed(name, source, repo, ends, set(packed))

        silent = ("def header():\n    for root in roots:\n        helper = root / 'shared' / 'helper.py'\n"
                  "        if helper.is_file():\n            return load(helper)\n    return {}\n")
        self.assertEqual(missing(silent), {"shared/helper.py"})                                # tried, then passed over
        self.assertEqual(missing("p = os.path.join(REPO, 'shared', 'data.json')"), {"shared/data.json"})
        self.assertEqual(missing("p = Path(HERE, 'near.json')"), {"a/tools/near.json"})        # beside the file
        self.assertEqual(missing("p = folder_of(49) / 'scripts' / 'far.py'"), {"b/scripts/far.py"})  # folder at run time
        self.assertEqual(missing("p = folder_of(49) / 'structure' / 'table.json'"), {"b/structure/table.json"})
        self.assertEqual(missing("run(['bash', folder + '/' + 'tool.sh'])\nNAME = 'tool.sh'"), {"c/tool.sh"})
        self.assertEqual(missing('bash "$ROOT/c/tool.sh"\n# python3 shared/helper.py\n', name="a/run.sh"), {"c/tool.sh"})
        self.assertEqual(missing("p = HERE / 'kept.py'", packed=("a/tools/run.py", "a/tools/kept.py")), set())
        self.assertEqual(missing("p = HERE / 'README.md'\nq = out / 'routing' / 'receipt.json'"), set())
        self.assertEqual(missing("import near_mod\nfrom . import beside\nimport json, PIL",
                                 packed=()), set())
        with_modules = repo | {"a/tools/near_mod.py", "a/tools/beside.py", "shared-utils/common_mod.py", "a/pkg/__init__.py", "a/pkg/sub.py"}
        self.assertEqual(files_named_but_not_packed("a/tools/run.py", "import near_mod, common_mod\nfrom . import beside\n"
                                                    "def go():\n    from pkg import sub\n", with_modules, ends, set()),
                         {"a/tools/near_mod.py", "a/tools/beside.py", "shared-utils/common_mod.py", "a/pkg/__init__.py", "a/pkg/sub.py"})
        by_name = "def shared(name):\n    return load(os.path.join(FOLDER, name + '.py'))\nshared('common_mod')\n"
        self.assertEqual(files_named_but_not_packed("a/tools/run.py", by_name, with_modules, ends, set()),
                         {"shared-utils/common_mod.py"})                                       # named without its ending
        self.assertEqual(files_named_but_not_packed("a/tools/run.py", "shared('common_mod')", with_modules, ends, set()), set())
        stored = path_ends(repo | {"b/tests/fixtures/run/copy/words.md"})
        self.assertEqual(files_named_but_not_packed("a/x.py", "p = run / 'copy' / 'words.md'", repo, stored, set()), set())

    def test_a2_a_link_is_packed_only_when_it_leads_to_a_file_of_this_repository(self):
        spec = importlib.util.spec_from_file_location("f114_build_pack", BUILD_SCRIPT)
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        repo = (self.tmp / "link-repo").resolve()
        (repo / "a").mkdir(parents=True)
        (repo / "a" / "real.txt").write_text("words", encoding="utf-8")
        (repo / "inside.txt").symlink_to("a/real.txt")
        (self.tmp / "outside.txt").write_text("not ours", encoding="utf-8")
        (repo / "outside.txt").symlink_to(self.tmp / "outside.txt")
        (repo / "a" / "inner-link.txt").symlink_to("real.txt")
        packed = builder.collect(repo, {"entries": [{"paths": ["inside.txt"]}]})
        self.assertEqual(packed["inside.txt"].read_text(encoding="utf-8"), "words")
        for refused in ("outside.txt", "a"):  # a link out of the repository; a link met inside a packed folder
            with self.subTest(refused), self.assertRaises(builder.PackError):
                builder.collect(repo, {"entries": [{"paths": [refused]}]})

    def test_a2_an_import_inside_a_function_with_no_file_in_the_archive_is_named(self):
        sources = {"a/run.py": "import json, PIL\ndef go():\n    import helper\n", "b/helper.py": "def go():\n    import gone\n"}
        names, dirs = set(sources), {"", "a", "b"}
        self.assertEqual(entry_import_closure("a/run.py", sources, names, dirs), ({"b/helper.py"}, ["gone"]))

    # -- F114-A3 -----------------------------------------------------------
    def test_a3_archive_holds_no_secret_client_name_or_home_path(self):
        scanner = ClientNameScanner(load_roster_hashes())
        problems = []
        for name, member in archive_members(self.archive_a).items():
            path_problems = operator_path_hits(name)
            if path_problems:
                problems.append(f"{name}: path shape {sorted(set(path_problems))}")
            name_hits = scanner.hits(name)
            if name_hits:
                problems.append(f"{name}: name in member name ({name_hits[0][1]})")
        for member, text in archive_text_members(self.archive_a):
            for lineno, category in secret_hits(text):
                problems.append(f"{member.name}:{lineno}: secret shape ({category})")
            for lineno, category in scanner.hits(text):
                problems.append(f"{member.name}:{lineno}: client name shape ({category})")
            for value in operator_path_hits(text):
                problems.append(f"{member.name}: absolute home/volume path {value}")
        self.assertEqual(problems, [], "archive cleanliness failures:\n" + "\n".join(problems[:40]))

    def test_a3_no_packed_file_names_a_home_folder(self):
        found = {member.name for member, text in archive_text_members(self.archive_a) if operator_path_hits(text)}
        self.assertEqual(found, set())

    def test_a3_positive_controls_catch_planted_values(self):
        self.assertTrue(secret_hits("x = '" + "ghp_" + "A" * 36 + "'"))
        self.assertTrue(secret_hits("key " + "AKIA" + "ABCDEFGHIJKLMNOP"))
        self.assertTrue(secret_hits("-----BEGIN " + "RSA PRIVATE KEY-----"))
        self.assertTrue(secret_hits("sk_" + "live" + "_" + "x" * 24))
        self.assertEqual(secret_hits(" ".join(PUBLIC_VALUES)), [])
        fake = ClientNameScanner({
            "phrases": {hashlib.sha256(b"zephyr quillfeather").hexdigest(),
                        hashlib.sha256(b"zephyr-quillfeather").hexdigest()},
            "tokens_ci": {hashlib.sha256(b"zephyr").hexdigest()},
            "tokens_ident": {hashlib.sha256(b"zephyr").hexdigest()},
        })
        self.assertTrue(fake.hits("Owner: Zephyr Quillfeather"))
        self.assertTrue(fake.hits("slug zephyr-quillfeather-works"))
        self.assertTrue(fake.hits("def test_zephyr_shape():"))
        self.assertTrue(fake.hits("Zephyr wrote this alone"))
        self.assertEqual(fake.hits("a public figure named Zephyr Q. Example"), [])
        self.assertTrue(operator_path_hits("/" + "Users/someone/work/file.txt"))
        self.assertTrue(operator_path_hits("/" + "Volumes/disk/file.txt"))
        self.assertTrue(operator_path_hits("/" + "home/alice/file.txt"))
        self.assertEqual(operator_path_hits("/" + "home/node/.openclaw"), ["/" + "home/node"])
        self.assertTrue(operator_path_hits("/" + "root/work/file.txt"))
        self.assertTrue(operator_path_hits("/" + "root/.openclaw/config"))
        self.assertEqual(operator_path_hits("/" + "data/.openclaw/config"), [])

    # -- F114-A4 -----------------------------------------------------------
    def test_a4_skill_files_in_archive_equal_repository_copy(self):
        included = {skill: 0 for skill in SKILL_PREFIXES}
        mismatches = []
        with tarfile.open(self.archive_a, "r:gz") as tar:
            for member in tar:
                if not member.isfile():
                    continue
                prefix = next((p for p in SKILL_PREFIXES if member.name.startswith(p)), None)
                if prefix is None:
                    continue
                included[prefix] += 1
                repo_file = ROOT / member.name
                if not repo_file.is_file():
                    mismatches.append(f"{member.name}: not in repository")
                    continue
                data = tar.extractfile(member).read()
                if data != repo_file.read_bytes():
                    mismatches.append(f"{member.name}: archived bytes differ from repository copy")
                expected_mode = 0o755 if repo_file.stat().st_mode & 0o111 else 0o644
                if (member.mode & 0o777) != expected_mode:
                    mismatches.append(f"{member.name}: archived mode differs from repository copy")
        self.assertEqual(mismatches, [], "skill file mismatches:\n" + "\n".join(mismatches[:40]))
        for prefix, count in included.items():
            self.assertGreater(count, 0, f"archive holds no files of {prefix.rstrip('/')}")
        # The comparison is against the committed copy when git history is available.
        try:
            status = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--", *[p.rstrip("/") for p in SKILL_PREFIXES]],
                                    capture_output=True, text=True, check=True)
        except (OSError, subprocess.CalledProcessError):
            return
        self.assertEqual(status.stdout.strip(), "", "skill folders have uncommitted changes; A4 compares against the commit")


class PublishWorkflowTests(unittest.TestCase):
    def test_the_publish_job_names_its_repository_because_it_has_no_checkout(self):
        publish = (ROOT / ".github/workflows/ufa-pack.yml").read_text(encoding="utf-8").split("\n  publish:\n")[1]
        self.assertTrue("actions/checkout" in publish or "GH_REPO: ${{ github.repository }}" in publish)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Added-line guard: no roster client name or 9-10 digit Telegram id in a PR diff.

The fleet roster never lives in this repository.  scripts/ci/fast-guards.d/
no-client-names-guard.hashes holds only lowercase SHA-256 hashes of the roster
name forms (full names and separator compounds, box slugs/host aliases, first
names, last names) plus SHA-256 hashes of a small Telegram-id allowlist
(telegram_id_allowlist; hashed so scrub-operator-chat-id stays green).
When a line is checked, candidate words / n-grams from the added line are
hashed the same way and looked up; the matched value is never printed.

Tiers (so ordinary prose is not flooded):
  phrases       any case, any join ("-", "_", "", ".", " ") of up to 6 words:
                full names, slugs, hostnames.
  tokens_ci     first names that are not dictionary words: any case, standalone
                or inside an identifier.
  tokens_title  dictionary-word first names and all last names: Title-case
                only, and skipped when a neighbour Title-case word sits one
                space away (another person's multi-word proper name), unless
                the bigram itself is a roster phrase.
  tokens_ident  first names embedded in a lowercase _/- identifier (a test name
                such as xxx_<first>_yyy), ordinary words excluded.

9-10 digit Telegram ids: numeric literals not in the allowlist fail.  Unix
seconds / SUP-id values (1.5e9..2.0e9) and numbers directly after "SUP-" are
skipped; epoch test constants therefore do not need allowlist entries.

Range: FG_BASE_SHA / FG_HEAD_SHA from the fast-guards runner (PR base/head or
push before/after).  Without them the guard diffs origin/main...HEAD, then
HEAD~1..HEAD.  --selftest runs a hermetic check with synthetic hashes.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_HASHES = HERE / "fast-guards.d" / "no-client-names-guard.hashes"
WORD_RE = re.compile(r"[A-Za-z0-9]+")
NUM_RE = re.compile(r"(?<![0-9A-Za-z_])[0-9]{9,10}(?![0-9A-Za-z_])")
JOINS = (" ", "-", "_", "", ".")
MAX_NGRAM = 6
EPOCH_LO, EPOCH_HI = 1500000000, 1999999999


def sha(text):
    return hashlib.sha256(text.lower().encode("utf-8")).hexdigest()


def load_hashes(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    sets = {k: set(data.get(k) or ()) for k in ("phrases", "tokens_title", "tokens_ci", "tokens_ident")}
    # telegram_id_allowlist entries are stored as SHA-256 hashes; tolerate a
    # legacy plaintext entry by hashing it at load (never stored plaintext).
    allow = {str(v) if len(str(v)) == 64 else sha(str(v))
             for v in (data.get("telegram_id_allowlist") or ())}
    return sets, allow


def scan_line(line, hashes, allow):
    """Return the list of hit categories for one added line (never the value)."""
    hits = []
    for m in NUM_RE.finditer(line):
        value = m.group(0)
        if sha(value) in allow:
            continue
        if EPOCH_LO <= int(value) <= EPOCH_HI:
            continue
        if re.search(r"SUP[-_ ]?$", line[:m.start()], re.I):
            continue
        hits.append("9-10 digit id")
    words = [(m.group(0), m.start(), m.end()) for m in WORD_RE.finditer(line)]
    low = [w.lower() for w, _, _ in words]
    for i in range(len(words)):
        for n in range(2, min(MAX_NGRAM, len(words) - i) + 1):
            seq = low[i:i + n]
            if any(sha(sep.join(seq)) in hashes["phrases"] for sep in JOINS):
                hits.append("roster name/slug")
    for idx, (word, start, end) in enumerate(words):
        h = sha(word.lower())
        title = word[:1].isupper()
        part_of_other_name = False
        if title:
            for jdx in (idx - 1, idx + 1):
                if 0 <= jdx < len(words):
                    other, ostart, oend = words[jdx]
                    between = line[oend:start] if jdx < idx else line[end:ostart]
                    if other[:1].isupper() and between == " ":
                        part_of_other_name = True
        if h in hashes["tokens_ci"] and not part_of_other_name:
            hits.append("roster name token")
            continue
        if h in hashes["tokens_title"] and title and not part_of_other_name:
            hits.append("roster name token")
            continue
        embedded = (start > 0 and line[start - 1] in "_-") or (end < len(line) and line[end] in "_-")
        if h in hashes["tokens_ident"] and embedded:
            hits.append("roster name in identifier")
    return hits


def added_lines(base, head):
    """Yield (path, line_number, text) for added lines in base...head."""
    cmd = ["git", "diff", "--unified=0", "--no-color", "--no-ext-diff", "--diff-filter=ACMR",
           "%s...%s" % (base, head)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        proc = subprocess.run(cmd[:4] + [base, head], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError("git diff failed: %s" % (proc.stderr.strip()[-300:] or proc.returncode))
    path, lineno = None, 0
    for raw in proc.stdout.splitlines():
        if raw.startswith("+++ b/"):
            path = raw[6:]
            yield path, 0, path  # the added/renamed path itself
        elif raw.startswith("@@ "):
            m = re.search(r"\+(\d+)", raw)
            lineno = int(m.group(1)) if m else 0
        elif raw.startswith("+") and not raw.startswith("+++") and path:
            yield path, lineno, raw[1:]
            lineno += 1


def check_diff(base, head, hashes, allow):
    found = []
    for path, lineno, text in added_lines(base, head):
        hits = scan_line(text, hashes, allow)
        if hits:
            found.append((path, lineno, sorted(set(hits))))
    return found


def fallback_range():
    r = subprocess.run(["git", "merge-base", "origin/main", "HEAD"], capture_output=True, text=True)
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip(), "HEAD"
    r = subprocess.run(["git", "rev-parse", "HEAD~1"], capture_output=True, text=True)
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip(), "HEAD"
    return "", ""


def selftest():
    """Hermetic proof: synthetic hashes only; no real roster name appears here."""
    fake_phrase = "zephyr quillfeather"
    fake_word = "zephyr"
    hashes = {
        "phrases": {sha(fake_phrase)},
        "tokens_title": {sha(fake_word)},
        "tokens_ci": {sha("xylophone")},
        "tokens_ident": {sha(fake_word)},
    }
    allow_plain = "100000001"
    allow = {sha(allow_plain)}
    fake_id = str(765_432_198)
    epoch = str(1_797_900_000)
    sup = "SUP-" + "179" + "6395796"
    checks = [
        ("full name", "# " + fake_phrase.title(), True),
        ("title-case first name", "# " + fake_word.title() + " shape", True),
        ("identifier segment", "test_" + fake_word + "_shape", True),
        ("non-dictionary token", "prefix xylophone suffix", True),
        ("9-10 digit id", "chat " + fake_id, True),
        ("allowlisted id", "chat " + allow_plain, False),
        ("epoch-like value", "ts " + epoch, False),
        ("SUP id", "ticket " + sup, False),
        ("other proper name", "Garr Quillfeather wrote a book", False),
        ("clean line", "a client box and a kept front-door agent", False),
    ]
    for name, line, want in checks:
        got = bool(scan_line(line, hashes, allow))
        if got != want:
            print("SELFTEST FAIL: %s (want %s, got %s)" % (name, want, got), file=sys.stderr)
            return 1
    # end-to-end: a real temporary git repo with an added line in a diff range
    with tempfile.TemporaryDirectory(prefix="ncng-") as td:
        def git(*a):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                  cwd=td, capture_output=True, text=True, check=True)
        git("init", "-q")
        Path(td, "notes.txt").write_text("clean base\n", encoding="utf-8")
        git("add", "notes.txt")
        git("commit", "-qm", "base")
        base = git("rev-parse", "HEAD").stdout.strip()
        Path(td, "notes.txt").write_text("clean base\n# " + fake_phrase.title() + "\n", encoding="utf-8")
        git("commit", "-qam", "add")
        head = git("rev-parse", "HEAD").stdout.strip()
        old = os.getcwd()
        os.chdir(td)
        try:
            found = check_diff(base, head, hashes, allow)
        finally:
            os.chdir(old)
        if not any(p == "notes.txt" for p, _, _ in found):
            print("SELFTEST FAIL: end-to-end diff did not flag the planted line", file=sys.stderr)
            return 1
    print("no_client_names_guard selftest: PASS")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--hashes", default=os.environ.get("NO_CLIENT_NAMES_HASHES", str(DEFAULT_HASHES)))
    ap.add_argument("--base", default=os.environ.get("FG_BASE_SHA", ""))
    ap.add_argument("--head", default=os.environ.get("FG_HEAD_SHA", ""))
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    hashes, allow = load_hashes(args.hashes)
    base, head = args.base, args.head
    if not base or not head:
        fb_base, fb_head = fallback_range()
        base, head = base or fb_base, head or fb_head
    if not base or not head:
        print("no-client-names-guard: no diff range available; nothing to check")
        return 0
    try:
        found = check_diff(base, head, hashes, allow)
    except RuntimeError as exc:
        print("no-client-names-guard: FAIL: %s" % exc, file=sys.stderr)
        return 1
    for path, lineno, cats in found:
        print("%s:%d  %s" % (path, lineno, ", ".join(cats)))
    if found:
        print("no-client-names-guard: FAIL: %d added line(s) carry a roster client name or a 9-10 digit id"
              % len(found), file=sys.stderr)
        return 1
    print("no-client-names-guard: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""SOP zero-loss gate (workforce consolidation, row P-02; master section 5.4).

         --repo-root  a checkout to verify (onboarding, cc or 999)
         [--baseline DIR]  default: <repo-root>/23-ai-workforce-blueprint/
                           department-groups/_baseline
         [--before/--map/--changes FILE]  override the baseline files directly
                           (all three together)
         [--local-no-baseline]  exit 0 with SKIP instead of FAIL when a
                           baseline file is missing (local sandboxes only)

The frozen control files (SOP-INVENTORY-BEFORE.jsonl, SOP-MAP.csv,
SOP-CHANGES.csv, DUPLICATE-GROUPS-43.csv) are COMMITTED under
``department-groups/_baseline/`` as ``<name>.gz`` (F-11, I-10). The gate reads
that folder by default, so the check runs on GitHub with no repository
variable. A missing baseline is FAIL: an unarmed gate must never look green.
Only ``--local-no-baseline`` turns it into an explicit SKIP.

The exit code is the verdict: 0 = no loss (or an allowed SKIP), 1 = loss, or a
baseline or checkout file that is missing or cannot be read, 2 = usage error (a
bad argument, or a ``--repo-root`` that is none of the three checkouts).

Using the same inventory walk as sop_inventory.py, for every BEFORE file of the
repository the checkout belongs to it proves:

  * the file exists AFTER at the map's ``path_after``, or its removal is listed
    in the change list (below);
  * its bytes are unchanged, or the changed bytes are listed in the change list
    with that row's ledger id and the exact old/new hashes;
  * every BEFORE ``### SOP`` section (heading plus body hash) still exists AFTER,
    apart from a restamped generated block inside it (below);
  * AFTER file count is not below BEFORE;
  * the map has no empty ``home_department`` and no ``action`` other than
    ``keep`` or ``move``. A move is the department move Trevor ordered on
    December 8 (orders 1 and 3); every other word (a deletion, a rename, an
    unknown word) is still a loss.

The change list is the UNION of the frozen ``SOP-CHANGES.csv`` (``.gz``) and every
plain-text fragment in the ``SOP-CHANGES.d/`` folders beside it and in the
checkout's own ``_baseline``, each read in sorted filename order (SOP-CHANGES-D).
Each PR appends its own ``<unit>.csv`` fragment and never edits the binary
baseline, so two PRs that change different files no longer conflict at batch
merge (#4023, #4033). A fragment only ADDS listed changes; the frozen rows are
always read, so a lost byte still fails unless the union names it.
Rows identical in every column across sources collapse to one, never double-counted.

Deletion is forbidden by every order, Dec 3 to Dec 8; the physical department
move is not (Trevor overruled the December 3 plan's "no SOP moved", "no
re-embedding", "no agent removed" on December 8, status row B15). A ``move``
row is therefore not a loss; the row's file must still exist AFTER at its
``path_after`` with every section, which is what proves nothing was lost.
The one exception is an ordered removal (a client-branded file that must never
ship, CATALOG-BRAND-REMOVAL-20261213): it is accepted only when a change row
names the file, or the SHA-256 of its path, with the exact old hash, ``DELETED``
as the new hash and a ledger id.

A generated block is not SOP prose. It is a marker-guarded block stamped by a
generator (``SKILLS_YOU_OPERATE_V1``, ``DEPT_SKILLS_V1``,
``CRAFT_INTENT_TRIGGERS_V1``). When one stands inside a ``### SOP`` section's
body, as the first does at the end of ``facebook-instagram-ad-run-producer.md``,
a restamp changes that body hash with no SOP text touched. A BEFORE section that
does not match by exact body hash is therefore tried against two more proofs, in
this order:

  1. Added rows, no git needed. From the AFTER body of the same heading, one
     and then two whole table rows are taken out of its generated blocks, and
     the rest is hashed. If that equals the frozen ``body_sha256``, the prose
     and every old row are byte for byte the same and only generated rows were
     added. SHA-256 equality is the proof, so nothing else is trusted. Never
     more than two rows.
  2. Reworded rows, from git history. The body with those generated blocks
     removed on BOTH sides is byte-identical. The BEFORE text is read back from
     the consolidation start pin and trusted only when its SHA-256 equals the
     baseline record's (the proof ``sop_no_lost_lines.py`` makes).

If neither proof holds, the section counts as lost (fail closed). The second
cannot hold when the pin or blob is unavailable, as in an unpacked archive,
which has no ``.git``; there only the first can save a restamped section.

Only the repository matched by
``--repo-root`` is compared, so one gate run verifies one checkout.

Python 3 standard library only. Never edits a file of the target.
"""

import argparse
import collections
import csv
import gzip
import hashlib
import importlib.util
import itertools
import json
import os
import re
import subprocess
import sys

BASELINE_DIR = os.path.join("23-ai-workforce-blueprint", "department-groups", "_baseline")
BASELINE_FILES = {
    "before": "SOP-INVENTORY-BEFORE.jsonl",
    "map": "SOP-MAP.csv",
    "changes": "SOP-CHANGES.csv",
}
# Per-PR change fragments (SOP-CHANGES-D). The frozen .gz is the baseline and is
# never edited again, so two PRs that both change bytes used to conflict at batch
# merge on one binary file (#4023, #4033). Each PR now appends its own plain-text
# fragment here, named after its unit; the gate UNIONS the baseline with every
# fragment. A fragment can only ADD a listed change, never remove one, so the
# union is never looser than the frozen baseline alone.
CHANGES_FRAGMENTS_DIR = "SOP-CHANGES.d"

# The one map-column word list. ``keep`` is "stays where it is"; ``move`` is the
# physical department move Trevor ordered on December 8 (orders 1 and 3), which
# overruled the December 3 plan's "no SOP moved" (status row B15). A deletion, a
# rename or an unknown word is still a loss. This is the single place the rule
# lives so a future action word cannot be half-added in somebody's branch.
ALLOWED_ACTIONS = frozenset({"keep", "move"})

# Consolidation start pin, the same one sop_no_lost_lines.py reads BEFORE text
# from (WFC_START_PIN overrides). BEFORE bytes are used only after their SHA-256
# matches the frozen baseline record.
START_PIN = (os.environ.get("WFC_START_PIN", "").strip()
             or "1fdaa68d041a60f8f70a622094ab4a7921d4cfbf")
GENERATED_BLOCKS = (b"SKILLS_YOU_OPERATE_V1", b"DEPT_SKILLS_V1",
                    b"CRAFT_INTENT_TRIGGERS_V1")
_GENERATED_BLOCK_RE = re.compile(
    rb"<!-- (" + rb"|".join(GENERATED_BLOCKS) + rb") -->.*?<!-- END \1 -->[ \t]*\r?\n?",
    re.DOTALL,
)
_TABLE_ROW_RE = re.compile(rb"^\| .*\n", re.MULTILINE)
MAX_ADDED_ROWS = 2


def open_baseline(path):
    """Open a baseline file as text, transparently through gzip.

    The frozen copies ship gzipped (<name>.gz) because the three CSVs/JSONL
    total 3.0 MB. A plain ``<name>`` beside it wins, so a caller overriding
    the folder with uncompressed files needs no extra flag.
    """
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", newline="")
    return open(path, "r", encoding="utf-8", newline="")


def resolve_baseline(repo_root, args):
    """Return (paths dict or None, missing reason).

    Explicit --before/--map/--changes win; otherwise the committed
    ``_baseline`` folder under the checkout. A file is looked for plain first,
    then with ``.gz``.
    """
    if args.before or args.map or args.changes:
        missing = [name for name, value in
                   (("--before", args.before), ("--map", args.map), ("--changes", args.changes))
                   if not value]
        if missing:
            return None, "explicit baseline is incomplete: %s not given" % ", ".join(missing)
        given = {"before": args.before, "map": args.map, "changes": args.changes}
        absent = [p for p in given.values() if not os.path.isfile(p)]
        if absent:
            return None, "not found: %s" % ", ".join(absent)
        return given, None

    folder = args.baseline or os.path.join(repo_root, BASELINE_DIR)
    found = {}
    for key, name in BASELINE_FILES.items():
        for candidate in (os.path.join(folder, name), os.path.join(folder, name + ".gz")):
            if os.path.isfile(candidate):
                found[key] = candidate
                break
    missing = [BASELINE_FILES[key] for key in BASELINE_FILES if key not in found]
    if missing:
        return None, "baseline folder %s lacks %s" % (folder, ", ".join(missing))
    return found, None


def load_inventory_module():
    """Import the sibling sop_inventory.py so both share one walk and one hash rule."""
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, "sop_inventory.py")
    spec = importlib.util.spec_from_file_location("sop_inventory_for_zero_loss", path)
    if spec is None or spec.loader is None:
        raise SystemExit("error: cannot load %s" % path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _section_bodies(data, mod):
    """[(heading, body bytes)] with the exact split sop_inventory.sections uses."""
    out = []
    for m in mod.HEADING.finditer(data):
        start = m.end()
        if data[start:start + 2] == b"\r\n":
            start += 2
        elif data[start:start + 1] == b"\n":
            start += 1
        nxt = mod.BOUNDARY.search(data, start)
        end = nxt.start() if nxt else len(data)
        heading = data[m.start():m.end()].decode("utf-8", "replace").rstrip("\r")
        out.append((heading, data[start:end]))
    return out


def _generated_block_free_sha(body):
    """SHA-256 of a section body with marker-guarded generated blocks removed."""
    return hashlib.sha256(_GENERATED_BLOCK_RE.sub(b"", body)).hexdigest()


def _only_rows_added(body, digest):
    """True when body minus 1..MAX_ADDED_ROWS generated table rows has this SHA-256."""
    rows = [row.span() for block in _GENERATED_BLOCK_RE.finditer(body)
            for row in _TABLE_ROW_RE.finditer(body, *block.span())]
    for count in range(1, MAX_ADDED_ROWS + 1):
        for dropped in itertools.combinations(rows, count):
            rest, pos = hashlib.sha256(), 0
            for start, end in dropped:
                rest.update(body[pos:start])
                pos = end
            rest.update(body[pos:])
            if rest.hexdigest() == digest:
                return True
    return False


def _before_bytes(root, rec):
    """BEFORE file text read back from the start pin, authenticated by its sha.

    The guard-mutation test runs on a ``git archive`` export with no ``.git``,
    so when the root has no pin, try the workspace and the current directory
    (the checkout the test runs in); the sha check still authenticates any bytes.
    """
    path = rec["path"]
    if "\n" in path:
        return None
    for repo in (root, os.environ.get("GITHUB_WORKSPACE"), os.getcwd()):
        if not repo:
            continue
        try:
            proc = subprocess.run(
                ["git", "-C", repo, "cat-file", "-p", "%s:%s" % (START_PIN, path)],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            return None
        data = proc.stdout
        if proc.returncode == 0 and hashlib.sha256(data).hexdigest() == rec["sha256"]:
            return data
    return None


def _after_section_state(root, path_after, nxt, mod):
    """[[heading, raw sha, generated-block-free sha, used, body]] for one AFTER file."""
    try:
        with open(os.path.join(root, path_after), "rb") as fh:
            data = fh.read()
    except OSError:
        data = None
    if data is not None and hashlib.sha256(data).hexdigest() == nxt["sha256"]:
        return [[h, hashlib.sha256(body).hexdigest(),
                 _generated_block_free_sha(body), False, body]
                for h, body in _section_bodies(data, mod)]
    # Unreadable AFTER bytes: exact matches only; both other proofs fail closed.
    return [[s.get("heading"), s.get("body_sha256"), None, False, b""]
            for s in nxt["sections"]]


def _before_section_state(root, rec, mod):
    """{(heading, raw sha): generated-block-free sha} from authenticated pin text."""
    data = _before_bytes(root, rec)
    if data is None:
        return None
    return {(h, hashlib.sha256(body).hexdigest()): _generated_block_free_sha(body)
            for h, body in _section_bodies(data, mod)}


def _take_section(state, heading, digest, index):
    for row in state:
        if not row[3] and row[0] == heading and row[index] == digest:
            row[3] = True
            return True
    return False


def _take_section_with_added_rows(state, heading, digest):
    for row in state:
        if not row[3] and row[0] == heading and _only_rows_added(row[4], digest):
            row[3] = True
            return True
    return False


def detect_repository(root):
    # 999 is checked first: it carries a vendored 23-ai-workforce-blueprint copy.
    if os.path.isdir(os.path.join(root, ".claude", "skills", "signature-presentation")):
        return "999"
    if os.path.isfile(os.path.join(root, "src", "lib", "sops-seed.ts")):
        return "cc"
    if os.path.isdir(os.path.join(root, "23-ai-workforce-blueprint")):
        return "onboarding"
    return None


def read_before(path):
    records = []
    with open_baseline(path) as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError as exc:
                raise SystemExit("error: %s line %d is not JSON: %s" % (path, lineno, exc))
            for key in ("repository", "path", "sha256"):
                if key not in rec:
                    raise SystemExit("error: %s line %d lacks %r" % (path, lineno, key))
            rec.setdefault("sections", [])
            rec.setdefault("starter_record_slugs", [])
            records.append(rec)
    return records


def read_map(path):
    with open_baseline(path) as fh:
        rows = list(csv.DictReader(fh))
    return [r for r in rows if any(v not in (None, "") for v in r.values())]


def read_changes(path):
    if not os.path.isfile(path):
        return []
    with open_baseline(path) as fh:
        return [r for r in csv.DictReader(fh) if any(v not in (None, "") for v in r.values())]


def _fragment_fingerprint(row):
    """Identity of one change row, for collapsing identical rows across sources.

    Two fragments (or a fragment and the .gz) may legitimately carry the same
    row; counting it twice would be silent double counting. Anything differing in
    any column stays a distinct row and is judged separately, so nothing is
    loosened by the collapse.
    """
    return tuple(sorted((k, (v or "").strip()) for k, v in row.items()))


def read_changes_union(changes_path, fragments_dirs=()):
    """Frozen SOP-CHANGES rows UNION every SOP-CHANGES.d/<unit>.csv fragment.

    The frozen ``.gz`` baseline is read exactly as before. Each fragment in each
    ``SOP-CHANGES.d`` folder is read in sorted filename order with the same
    header and the same non-empty-row rule, and identical rows (same values in
    every column) collapse to one. Returned rows are the .gz rows first, then the
    fragments' new rows, so a caller that walks the list in order sees the
    frozen baseline unchanged. A folder reached twice (the default sibling and
    the checkout's committed one) is read once.

    A fragment only ever ADDS a listed change. A row that the .gz carries cannot
    be un-listed by a fragment, so this union is never looser than the .gz alone:
    a lost byte still fails unless some row in the union names it.
    """
    rows = read_changes(changes_path)
    expected_header = None
    if os.path.isfile(changes_path):
        with open_baseline(changes_path) as fh:
            expected_header = csv.DictReader(fh).fieldnames
    seen = set(_fragment_fingerprint(r) for r in rows)
    walked = set()
    for fragments_dir in fragments_dirs:
        if not fragments_dir or not os.path.isdir(fragments_dir):
            continue
        real = os.path.realpath(fragments_dir)
        if real in walked:
            continue
        walked.add(real)
        for name in sorted(os.listdir(fragments_dir)):
            if not name.endswith(".csv"):
                continue
            path = os.path.join(fragments_dir, name)
            if not os.path.isfile(path):
                continue
            # A fragment with a different header would contribute rows the gate can
            # never match, which reads as "listed" while changing nothing. Fail loudly.
            with open_baseline(path) as fh:
                header = csv.DictReader(fh).fieldnames
            if expected_header and header != expected_header:
                raise SystemExit("error: %s header %r is not the SOP-CHANGES header %r"
                                 % (path, header, expected_header))
            for row in read_changes(path):
                fp = _fragment_fingerprint(row)
                if fp in seen:
                    continue
                seen.add(fp)
                rows.append(row)
    return rows


def map_repository(row):
    key = (row.get("key") or "").strip()
    if ":" in key:
        return key.split(":", 1)[0]
    # A bare key (leaf field) belongs to the row's file; read the prefix from path_before.
    path_before = (row.get("path_before") or "").strip()
    if path_before.startswith("src/lib/sops-seed.ts"):
        return "cc"
    if path_before.startswith(".claude/skills/") or "/universal-sops/" in path_before:
        return "999"
    return "onboarding"


def after_records(mod, repo, root):
    out = []
    for relscope in mod.SCOPES[repo]:
        for fp in mod.iter_files(root, relscope):
            out.append(mod.build_record(repo, root, fp))
    out.sort(key=lambda r: r["path"])
    return out


def main(argv):
    ap = argparse.ArgumentParser(description="SOP zero-loss gate (exit code is the verdict).")
    ap.add_argument("--repo-root", required=True, help="checkout to verify")
    ap.add_argument("--baseline", help="folder holding the frozen control files "
                    "(default: <repo-root>/%s; each file may be plain or .gz)" % BASELINE_DIR)
    ap.add_argument("--before", help="override: SOP-INVENTORY-BEFORE.jsonl")
    ap.add_argument("--map", help="override: SOP-MAP.csv")
    ap.add_argument("--changes", help="override: SOP-CHANGES.csv")
    ap.add_argument("--local-no-baseline", action="store_true",
                    help="exit 0 with SKIP instead of FAIL when no baseline is present; "
                         "for a local sandbox only, never for GitHub")
    args = ap.parse_args(argv)

    if not os.path.isdir(args.repo_root):
        print("error: --repo-root not a directory: %s" % args.repo_root, file=sys.stderr)
        return 2

    base, missing_reason = resolve_baseline(args.repo_root, args)
    if base is None:
        if args.local_no_baseline:
            print("sop_zero_loss: SKIP (%s); --local-no-baseline given" % missing_reason)
            print("RESULT SKIP")
            return 0
        print("LOSS BASELINE %s; a missing baseline is a failure on GitHub "
              "(--local-no-baseline skips only a local sandbox)" % missing_reason)
        print("sop_zero_loss: RESULT FAIL losses=1")
        print("RESULT FAIL")
        return 1

    repo = detect_repository(args.repo_root)
    if repo is None:
        print("error: cannot tell the repository of %s (expected 23-ai-workforce-blueprint/,"
              " src/lib/sops-seed.ts, or .claude/skills/signature-presentation/)"
              % args.repo_root, file=sys.stderr)
        return 2

    before_all = read_before(base["before"])
    map_rows = read_map(base["map"])
    # SOP-CHANGES-D: the change list is the frozen .gz UNION the per-PR fragments.
    # Two folders are read, both beside a SOP-CHANGES.csv so an explicit --changes
    # override keeps working: the sibling of the changes file (a WFC_CONTROL_DIR
    # copy can carry fragments too) and the checkout's own committed _baseline,
    # which is where a PR appends its <unit>.csv fragment. A duplicate folder is
    # walked once, so a checkout whose --changes IS the committed baseline reads
    # its fragments exactly once.
    fragments_dirs = [
        os.path.join(os.path.dirname(os.path.abspath(base["changes"])), CHANGES_FRAGMENTS_DIR),
        os.path.join(os.path.abspath(args.repo_root), BASELINE_DIR, CHANGES_FRAGMENTS_DIR),
    ]
    change_rows = read_changes_union(base["changes"], fragments_dirs)
    mod = load_inventory_module()

    losses = []

    # Map sanity: a home for every row, no deletion/rename, and no duplicate key.
    # ``move`` is legal since the December 8 order that overruled the December 3
    # plan's "no SOP moved" (status row B15). Anything else is still a loss.
    seen_keys = collections.Counter()
    for row in map_rows:
        key = (row.get("key") or "").strip()
        seen_keys[key] += 1
        if not (row.get("home_department") or "").strip():
            losses.append("EMPTY_HOME map row %r has no home_department" % key)
        action = (row.get("action") or "").strip()
        if action not in ALLOWED_ACTIONS:
            losses.append("ACTION %r is %r; deletions and renames are forbidden, "
                          "the department move is allowed (allowed: %s)"
                          % (key, action, ", ".join(sorted(ALLOWED_ACTIONS))))
    for key, count in seen_keys.items():
        if key and count > 1:
            losses.append("DUPLICATE_KEY map key %r appears %d times" % (key, count))

    map_by_path = {}
    map_by_slug = {}
    slug_paths = set()
    for row in map_rows:
        if map_repository(row) != repo:
            continue
        key = (row.get("key") or "").strip()
        path_before = (row.get("path_before") or "").strip()
        if ":" in key:
            map_by_path[path_before] = row
        else:
            map_by_slug[key] = row
            slug_paths.add(path_before)

    changes_by_path = {}
    for row in change_rows:
        path = (row.get("path") or row.get("key") or "").strip()
        changes_by_path.setdefault(path, []).append(row)
        # ponytail: hash-keyed deletion rows (path = "sha256:<sha256 of path>")
        # for a removed client-branded file whose literal path must not ship.
        # Ceiling: keyed by old_sha256 + path hash; upgrade: restore literal row.
        if path.startswith("sha256:"):
            changes_by_path.setdefault(path[7:], []).append(row)

    after = after_records(mod, repo, args.repo_root)
    after_by_path = {r["path"]: r for r in after}
    before = [r for r in before_all if r["repository"] == repo]

    if len(after) < len(before):
        losses.append("COUNT AFTER %d files is below BEFORE %d for %s"
                      % (len(after), len(before), repo))

    checked_files = 0
    checked_sections = 0
    generated_block_sections = 0
    for rec in before:
        path = rec["path"]
        row = map_by_path.get(path)
        if row is None and path in slug_paths:
            # CC starter records: the one file is mapped by its slug rows.
            row = {"path_after": path}
        if row is None:
            losses.append("UNMAPPED %s:%s has no file row in the map" % (repo, path))
            continue
        path_after = (row.get("path_after") or "").strip() or path
        nxt = after_by_path.get(path_after)
        if nxt is None:
            # A listed deletion is not a loss: a SOP-CHANGES row naming this
            # exact path_after with the BEFORE content hash as old_sha256,
            # new_sha256=DELETED and a ledger id records an ordered removal
            # (e.g. a client-branded file that must never ship). The hash
            # match means only the recorded bytes may vanish; anything else
            # still fails as MISSING below.
            _ph_after = hashlib.sha256(path_after.encode("utf-8")).hexdigest()
            _ph = hashlib.sha256(path.encode("utf-8")).hexdigest()
            listed_deletion = [c for c in changes_by_path.get(path_after, []) + changes_by_path.get(_ph_after, [])
                               if (c.get("old_sha256") or "").strip() == rec["sha256"]
                               and (c.get("new_sha256") or "").strip() == "DELETED"
                               and (c.get("ledger_row") or "").strip()]
            if not listed_deletion:
                listed_deletion = [c for c in changes_by_path.get(path, []) + changes_by_path.get(_ph, [])
                                   if (c.get("old_sha256") or "").strip() == rec["sha256"]
                                   and (c.get("new_sha256") or "").strip() == "DELETED"
                                   and (c.get("ledger_row") or "").strip()]
            if listed_deletion:
                continue
            losses.append("MISSING %s: BEFORE file %s is gone AFTER (looked at %s)"
                          % (repo, path, path_after))
            continue
        checked_files += 1

        if nxt["sha256"] != rec["sha256"]:
            listed = [c for c in changes_by_path.get(path_after, [])
                      if (c.get("old_sha256") or "").strip() == rec["sha256"]
                      and (c.get("new_sha256") or "").strip() == nxt["sha256"]
                      and (c.get("ledger_row") or "").strip()]
            if not listed:
                losses.append("BYTES %s:%s changed (old %s new %s) and is not listed in "
                              "SOP-CHANGES.csv with its old/new hashes and ledger row"
                              % (repo, path_after, rec["sha256"], nxt["sha256"]))

        after_state = _after_section_state(args.repo_root, path_after, nxt, mod)
        before_state = False
        for sec in rec["sections"]:
            heading = sec.get("heading")
            raw = sec.get("body_sha256")
            checked_sections += 1
            if _take_section(after_state, heading, raw, 1):
                continue
            if _take_section_with_added_rows(after_state, heading, raw):
                generated_block_sections += 1
                continue
            if before_state is False:
                before_state = _before_section_state(args.repo_root, rec, mod)
            norm = before_state.get((heading, raw)) if before_state else None
            if norm is not None and _take_section(after_state, heading, norm, 2):
                generated_block_sections += 1
                continue
            losses.append("SECTION %s:%s lost section %r (body %s)"
                          % (repo, path_after, heading, raw))

        # CC starter records live inside one TS file and are keyed by slug in the map.
        for slug in rec.get("starter_record_slugs", []):
            if slug not in nxt.get("starter_record_slugs", []):
                losses.append("SLUG %s: starter record %r is gone from %s"
                              % (repo, slug, path_after))

    for slug, row in sorted(map_by_slug.items()):
        path_after = (row.get("path_after") or "").strip() or (row.get("path_before") or "").strip()
        nxt = after_by_path.get(path_after)
        if nxt is None:
            losses.append("MISSING %s: mapped record %r file %s is gone AFTER"
                          % (repo, slug, path_after))
        elif slug not in nxt.get("starter_record_slugs", []):
            losses.append("SLUG %s: mapped starter record %r is gone from %s"
                          % (repo, slug, path_after))

    print("sop_zero_loss: repo=%s root=%s before_files=%d after_files=%d "
          "files_checked=%d sections_checked=%d losses=%d"
          % (repo, os.path.abspath(args.repo_root), len(before), len(after),
             checked_files, checked_sections, len(losses)))
    for line in losses:
        print("LOSS " + line)
    if generated_block_sections:
        print("sop_zero_loss: %d generated-block-only section(s) matched "
              "(SOP prose unchanged)" % generated_block_sections)
    if losses:
        print("RESULT FAIL")
        return 1
    print("RESULT PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

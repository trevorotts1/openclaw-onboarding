#!/usr/bin/env node
// Council of Wise Elders: bundle verifier.
// Recomputes the tree hash and compares it with manifest.json, checks
// the SKILL.md frontmatter name against the portable skill name, and
// checks that no state files live inside the folder.
// Usage: node verify-bundles.mjs [--root <skill-folder>] [--distribution]
// Default: source package including its archive. --distribution explicitly checks
// an extracted package without certifying the original source archive.
// Exit 0 on agreement, 1 on any drift.\n// Generated runtime/dist and runtime/node_modules are excluded from source integrity.

import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, readdirSync, renameSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { checkArchiveContract } from "./archive-contract.mjs";
import { checkEntryPoint, ENTRY_PATH } from "./entry-point-gate.mjs";
import { manifestEntries, treeAggregate } from "./manifest-tree.mjs";

const args = process.argv.slice(2);
const distribution = args.includes("--distribution");
const rootIdx = args.indexOf("--root");
const root = rootIdx >= 0
  ? resolve(args[rootIdx + 1])
  : resolve(dirname(fileURLToPath(import.meta.url)), "..");

let failures = 0;
const pass = (m) => console.log(`PASS ${m}`);
const fail = (m) => { failures += 1; console.log(`FAIL ${m}`); };

const manifestPath = join(root, "manifest.json");
if (!existsSync(manifestPath)) {
  console.log("FAIL manifest.json missing: run scripts/build-bundles.mjs");
  process.exit(1);
}
const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));

const skillMd = readFileSync(join(root, "SKILL.md"), "utf8");
const fmName = skillMd.match(/^---\n[\s\S]*?^name:\s*(\S+)\s*$/m)?.[1];
if (fmName === manifest.skill && fmName === "council-of-wise-elders") {
  pass("frontmatter name matches the portable skill name");
} else {
  fail(`frontmatter name ${fmName ?? "(missing)"} != manifest skill ${manifest.skill}`);
}

const tree = treeAggregate(root);
const current = new Map(tree.entries.map((f) => [f.path, f.sha256]));
const listed = new Map(manifest.files.map((f) => [f.path, f.sha256]));
for (const [path, hash] of listed) {
  if (!current.has(path)) fail(`missing file: ${path}`);
  else if (current.get(path) !== hash) fail(`hash drift: ${path}`);
}
for (const path of current.keys()) {
  if (!listed.has(path)) fail(`unlisted file: ${path}`);
}
const aggregate = tree.aggregate;
if (aggregate === manifest.aggregate_sha256) {
  pass(`aggregate tree hash matches (${manifest.file_count} files)`);
} else {
  fail(`aggregate drift: computed ${aggregate}, manifest ${manifest.aggregate_sha256}`);
}

const stateHits = [...current.keys()].filter((rel) =>
  /\.(sqlite3?|db)$/i.test(rel) || /^(state|sessions|data)\//.test(rel));
if (stateHits.length === 0) pass("no state files inside the skill folder");
else fail(`state files present: ${stateHits.join(", ")}`);

const archiveErrors = checkArchiveContract(root, manifest, distribution);
for (const error of archiveErrors) fail(error);
if (archiveErrors.length === 0) pass(distribution
  ? "explicit extracted distribution has no self-nested archive"
  : "source archive SHA-256 matches the source manifest");

// --- entry point (installer truth): the actual executable, hash + load ---
// A package is never 'ready' from SKILL.md or source presence: the entry
// point must exist, match the recorded build byte for byte, and load.
// A missing, stale or broken build fails visibly with an actionable error.
//
// An installed or git-checkout copy of the skill never carries runtime/dist
// (generated, gitignored, kept out of the tree hash), so there the built
// executable is read from the shipped council-of-wise-elders.skill archive,
// whose SHA-256 was just verified above, and gated byte for byte against the
// recorded build and loaded. A folder that has no dist AND no verified archive
// still fails visibly.
function entryFromArchive() {
  if (distribution || existsSync(join(root, ENTRY_PATH)) || archiveErrors.length > 0) return null;
  const archive = join(root, manifest.archive.file);
  const prefix = `${manifest.skill}/runtime/dist/`;
  // The CLI reads sibling files (migrations, chamber assets) when it loads, so
  // the whole built dist/ tree is extracted, not just the entry file.
  const py = "import sys,os,zipfile\n" +
    "z=zipfile.ZipFile(sys.argv[1]);pre=sys.argv[2];out=sys.argv[3];n=0\n" +
    "for m in z.namelist():\n" +
    "  if not m.startswith(pre) or m.endswith('/'): continue\n" +
    "  rel=m[len(pre):]\n" +
    "  if rel.startswith('/') or '..' in rel.split('/'): sys.exit(3)\n" +
    "  d=os.path.join(out,'runtime','dist',rel);os.makedirs(os.path.dirname(d),exist_ok=True)\n" +
    "  open(d,'wb').write(z.read(m));n+=1\n" +
    "sys.exit(0 if n else 4)";
  const tmp = mkdtempSync(join(tmpdir(), "cwe-entry-"));
  try {
    try {
      execFileSync("python3", ["-I", "-c", py, archive, prefix, tmp], { stdio: ["ignore", "pipe", "pipe"] });
    } catch (e) {
      if (!(e && e.code === "ENOENT")) return null;
      try { execFileSync("unzip", ["-q", "-o", archive, `${prefix}*`, "-d", tmp], { stdio: ["ignore", "pipe", "pipe"] }); } catch { return null; }
      try { renameSync(join(tmp, manifest.skill, "runtime"), join(tmp, "runtime")); } catch { return null; }
    }
    return checkEntryPoint(tmp, manifest);
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
}
const archived = entryFromArchive();
const gate = archived ?? checkEntryPoint(root, manifest);
if (gate.ok && archived) {
  pass(`entry point verified from the shipped archive: ${gate.entry.path} sha256 ${gate.entry.sha256} (hash + load)`);
} else if (gate.ok) {
  pass(`entry point verified: ${gate.entry.path} sha256 ${gate.entry.sha256} (hash + load)`);
} else {
  for (const problem of gate.problems) fail(problem);
}

console.log(failures === 0 ? "VERIFY: PASS" : `VERIFY: FAIL (${failures})`);
process.exit(failures === 0 ? 0 : 1);

#!/usr/bin/env node
// Council of Wise Elders: converge the copy the agent resolver selects with the
// tree this update ships.
//
// scripts/selected-tree-gate.mjs verifies what the runtime resolver selects and
// REFUSES a stale one — correctly, because an unverifiable archive or drifting
// tree is not a distribution artifact. But nothing in the roll ever WROTE that
// copy: update-skills.sh maintains only $OPENCLAW_ROOT/skills, and the
// resolver-selected folder (~/.agents/skills/..., ~/.claude/skills/...) is
// owned by whatever created it. So a copy whose version carriers were updated
// while its .skill archive stayed behind can only ever fail the gate, and the
// box could only reach readiness by a human rsync (measured on
// rescue-eddie-otts: version 1.0.80 everywhere, archive 33e4063d from the
// previous release).
//
// This is the missing install step, not a relaxation: wire.sh converges the
// selected copy from the shipped tree and then runs the SAME gate again. The
// gate is unchanged and still rejects a genuinely stale or modified payload.
//
// Three shapes, decided by the selected copy's own manifest and the shipped
// release archive:
//   * plain copy (no canonical_aggregate_sha256): the copy is meant to BE the
//     shipped tree, so every file of the shipped tree is mirrored over it,
//     manifest.json included. Files the copy alone carries are LEFT IN PLACE.
//   * distribution copy of THIS release (its canonical aggregate matches the
//     shipped manifest): it differs from the canonical tree BY DESIGN (the 999
//     packaging scrubs private scopes), so only the release archive is
//     replaced — the one artifact a distribution may never keep from a
//     previous release. Its own manifest and DISTRIBUTION-RECONCILIATION.json
//     are preserved.
//   * distribution copy of an OLDER release (aggregate mismatch, measured on
//     the operator Mac: selected 1.0.80 vs shipped 1.0.91): re-vendored from
//     the shipped release archive, which IS the distribution copy of the new
//     release (build-bundles.mjs strips it and records the exact contract in
//     manifest.distribution). Every archive member is hash-checked against
//     that contract before a byte is written; the member manifest is then
//     restamped here (canonical aggregate + reconciliation record) the way
//     vendor-council-bundle.mjs stamps a vendored copy, and the result must
//     pass the SAME gate. The copy's own extras are left in place and
//     reported (the gate then refuses it, loudly, instead of a silent pass).
//
// Nothing is ever deleted, no symlink is followed or written through, no copy
// is created where none exists, and the shipped tree itself is never touched
// (a selected path that IS the shipped tree is a no-op). Owner data the copy
// alone carries is reported, never removed.
//
// Usage: node scripts/selected-tree-refresh.mjs --source DIR --selected DIR
//        (exit 0 converged-or-nothing-to-do, 1 refused/failed, 2 usage)

import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import {
  chmodSync, copyFileSync, existsSync, lstatSync, mkdirSync, readFileSync,
  readdirSync, realpathSync, renameSync, rmSync, statSync, writeFileSync,
} from "node:fs";
import { dirname, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { HASH_METHOD, treeAggregate } from "./manifest-tree.mjs";

export const SKILL_NAME = "council-of-wise-elders";
const ARCHIVE = `${SKILL_NAME}.skill`;
const RECONCILIATION = "DISTRIBUTION-RECONCILIATION.json";
const MAX_NAMED_EXTRAS = 5;

const readJson = (file) => {
  try {
    return JSON.parse(readFileSync(file, "utf8"));
  } catch {
    return null;
  }
};

const sha256File = (file) => createHash("sha256").update(readFileSync(file)).digest("hex");

const safeReal = (p) => {
  try {
    return realpathSync(p);
  } catch {
    return resolve(p);
  }
};

/** A council skill copy: SKILL.md + manifest.json (the gate's own signature). */
function isSkillFolder(dir) {
  return existsSync(join(dir, "SKILL.md")) && existsSync(join(dir, "manifest.json"));
}

/**
 * Every regular file of a tree, relative, with the same exclusions
 * scripts/manifest-tree.mjs applies: node_modules, .git and __pycache__ are
 * never skill content, and a root-level .wired-<version> sentinel is roll
 * bookkeeping. A symlink is never followed — a copied tree ships regular files.
 */
export function listTreeFiles(dir, rel = "", out = [], links = []) {
  let entries;
  try {
    entries = readdirSync(join(dir, rel), { withFileTypes: true });
  } catch {
    return out;
  }
  for (const e of entries.sort((a, b) => a.name.localeCompare(b.name))) {
    const r = rel ? `${rel}/${e.name}` : e.name;
    if (e.name === ".git" || e.name === "__pycache__" || e.name === "node_modules") continue;
    if (!rel && /^\.wired-/.test(e.name)) continue;
    if (e.isSymbolicLink()) {
      links.push(r);
      continue;
    }
    if (e.isDirectory()) listTreeFiles(dir, r, out, links);
    else if (e.isFile()) out.push(r);
  }
  return out;
}

function treeLinks(dir) {
  const links = [];
  listTreeFiles(dir, "", [], links);
  return links;
}

/** True when `dir` or any ancestor is a git work tree (never rewrite a checkout). */
function insideGitWorkTree(dir) {
  let probe = safeReal(dir);
  for (;;) {
    if (existsSync(join(probe, ".git"))) return probe;
    const up = dirname(probe);
    if (up === probe) return null;
    probe = up;
  }
}

/** Write one file atomically, with the source's mode; replaces a link, never a dir. */
function overwrite(srcFile, dstRoot, rel) {
  const dst = join(dstRoot, rel);
  mkdirSync(dirname(dst), { recursive: true });
  let existing = null;
  try {
    existing = lstatSync(dst);
  } catch {
    existing = null;
  }
  if (existing && existing.isDirectory()) {
    throw new Error("a directory sits where the shipped tree has a file");
  }
  const tmp = `${dst}.selected-tree-refresh-${process.pid}`;
  try {
    copyFileSync(srcFile, tmp);
    chmodSync(tmp, statSync(srcFile).mode & 0o777);
    renameSync(tmp, dst);
  } catch (error) {
    try { rmSync(tmp, { force: true }); } catch { /* best effort */ }
    throw error;
  }
}

function sameBytes(a, b) {
  try {
    if (!lstatSync(b).isFile()) return false;
    return statSync(a).size === statSync(b).size && sha256File(a) === sha256File(b);
  } catch {
    return false;
  }
}

/**
 * Read one member of a .skill (zip) archive WITHOUT trusting whatever `unzip`
 * is first on PATH — the same rule scripts/selected-tree-gate.mjs applies
 * (python3 stdlib zipfile everywhere, real unzip only as the fallback for a
 * host with no python3).
 */
const PY_ZIP_LIST = "import sys,zipfile\nprint('\\n'.join(zipfile.ZipFile(sys.argv[1]).namelist()))";
const PY_ZIP_READ = "import sys,zipfile\nsys.stdout.buffer.write(zipfile.ZipFile(sys.argv[1]).read(sys.argv[2]))";
function archiveMembers(archive) {
  try {
    return execFileSync("python3", ["-I", "-c", PY_ZIP_LIST, archive], { encoding: "utf8", maxBuffer: 64 * 1024 * 1024, stdio: ["ignore", "pipe", "pipe"] })
      .split("\n").map((s) => s.trim()).filter(Boolean);
  } catch (e) {
    if (!(e && e.code === "ENOENT")) throw e;
  }
  return execFileSync("unzip", ["-Z1", archive], { encoding: "utf8", maxBuffer: 64 * 1024 * 1024 })
    .split("\n").map((s) => s.trim()).filter(Boolean);
}
function archiveMemberBytes(archive, member) {
  try {
    return execFileSync("python3", ["-I", "-c", PY_ZIP_READ, archive, member], { maxBuffer: 64 * 1024 * 1024, stdio: ["ignore", "pipe", "pipe"] });
  } catch (e) {
    if (!(e && e.code === "ENOENT")) throw e;
  }
  return execFileSync("unzip", ["-p", archive, member], { maxBuffer: 64 * 1024 * 1024 });
}

/**
 * Upgrade a distribution copy vendored from an OLDER release by re-vendoring
 * it from the shipped release archive. The witness is the shipped manifest's
 * distribution contract ({kinds, files, runtime_dist, added_paths}), never
 * the archive's own claims: every member must hash to the contract entry the
 * contract records for its path, the member set must be exactly the contract
 * plus its inner manifest, and no member may escape the selected tree. Only
 * then are members written (atomically, regular files only, symlinks in the
 * selected copy never written through). The member manifest is restamped with
 * the canonical identity and a reconciliation record is written, exactly as
 * a vendored distribution presents itself; scripts/selected-tree-gate.mjs
 * stays the judge. Files the copy alone carries are left in place and named
 * in result.extras (the gate refuses an undeclared extra, loudly).
 */
function revendorDistribution(result, { sourceManifest, sourceDir, selectedDir, selectedManifest }) {
  result.mode = "distribution-revendor";
  const contract = sourceManifest.distribution;
  const refuse = (reason) => {
    result.status = "skipped";
    result.reason = reason;
    return result;
  };
  if (!contract || typeof contract !== "object" || Array.isArray(contract)) {
    return refuse(`the shipped tree records no distribution contract (manifest.distribution), so an older selected distribution cannot be re-vendored from it`);
  }
  const entryOk = (f) => f && typeof f.path === "string" && typeof f.sha256 === "string" && /^[0-9a-f]{64}$/.test(f.sha256);
  if (!Array.isArray(contract.files) || !contract.files.length || !contract.files.every(entryOk)) {
    return refuse(`the shipped distribution contract records no valid per-file map (distribution.files), so the release archive cannot be proven`);
  }
  if (!Array.isArray(contract.runtime_dist) || !contract.runtime_dist.length || !contract.runtime_dist.every(entryOk)) {
    return refuse(`the shipped distribution contract records no valid built-runtime map (distribution.runtime_dist), so the release archive cannot be proven`);
  }
  const addedPaths = Array.isArray(contract.added_paths) ? contract.added_paths.filter((p) => typeof p === "string") : [];
  if (addedPaths.some((p) => p.includes("..") || p.startsWith("/") || p.includes("\\"))) {
    return refuse(`the shipped distribution contract declares an unsafe added path (${addedPaths.join(", ")}), so the release archive cannot be proven`);
  }
  const expected = new Map();
  for (const f of [...contract.files, ...contract.runtime_dist]) {
    if (expected.has(f.path)) return refuse(`the shipped distribution contract records ${f.path} twice, so the release archive cannot be proven`);
    expected.set(f.path, f.sha256);
  }
  const srcArchive = join(sourceDir, ARCHIVE);
  if (!existsSync(srcArchive)) return refuse(`the shipped tree carries no ${ARCHIVE}, so an older selected distribution cannot be re-vendored from it`);
  let members;
  try {
    members = archiveMembers(srcArchive);
  } catch (error) {
    return refuse(`the shipped ${ARCHIVE} cannot be listed (${String(error?.message ?? error).split("\n")[0]}), so an older selected distribution cannot be re-vendored from it`);
  }
  const rootPrefix = `${SKILL_NAME}/`;
  const relOf = (name) => (name.startsWith(rootPrefix) ? name.slice(rootPrefix.length) : null);
  const rels = [];
  for (const name of members) {
    const rel = relOf(name);
    if (rel === null || !rel || rel.startsWith("/") || rel.split("/").includes("..") || rel.includes("\\") || name.endsWith("/")) {
      return refuse(`the shipped ${ARCHIVE} carries the member ${name}, which is outside the ${SKILL_NAME}/ root or unsafe to write, so nothing was converged`);
    }
    rels.push(rel);
  }
  const want = new Set([...expected.keys(), "manifest.json"]);
  const have = new Set(rels);
  const missing = [...want].filter((p) => !have.has(p));
  const unrecorded = rels.filter((p) => !want.has(p));
  if (missing.length || unrecorded.length) {
    return refuse(
      `the shipped ${ARCHIVE} is not the distribution its manifest records ` +
      `(missing: ${missing.slice(0, 3).join(", ") || "none"}; unrecorded: ${unrecorded.slice(0, 3).join(", ") || "none"}), so nothing was converged`,
    );
  }
  // Prove every byte before writing any byte.
  const bytes = new Map();
  for (const rel of rels) {
    let data;
    try {
      data = archiveMemberBytes(srcArchive, `${rootPrefix}${rel}`);
    } catch (error) {
      return refuse(`the shipped ${ARCHIVE} member ${rel} cannot be read (${String(error?.message ?? error).split("\n")[0]}), so nothing was converged`);
    }
    bytes.set(rel, data);
    if (rel === "manifest.json") continue;
    const got = createHash("sha256").update(data).digest("hex");
    if (got !== expected.get(rel)) {
      return refuse(`the shipped ${ARCHIVE} member ${rel} hashes to ${got} but the shipped distribution contract records ${expected.get(rel)}, so nothing was converged`);
    }
  }
  let innerManifest;
  try {
    innerManifest = JSON.parse(bytes.get("manifest.json").toString("utf8"));
  } catch {
    return refuse(`the shipped ${ARCHIVE} carries no readable inner manifest.json, so an older selected distribution cannot be re-vendored from it`);
  }
  if (!innerManifest || typeof innerManifest !== "object" || innerManifest.skill_version !== sourceManifest.skill_version) {
    return refuse(`the shipped ${ARCHIVE} inner manifest records skill_version ${innerManifest?.skill_version ?? "(none)"} but the shipped tree records ${sourceManifest.skill_version}, so nothing was converged`);
  }
  // A symlinked directory inside the selected copy would carry a write
  // outside it: refuse before any byte lands. (A symlink AT a member path is
  // safe: the atomic rename replaces the link itself.)
  for (const rel of rels) {
    const parts = rel.split("/");
    for (let i = 1; i < parts.length; i += 1) {
      const ancestor = join(selectedDir, ...parts.slice(0, i));
      try {
        if (lstatSync(ancestor).isSymbolicLink()) {
          return refuse(`the selected copy carries ${parts.slice(0, i).join("/")} as a symlink, so writing ${rel} would leave the selected tree: nothing was converged`);
        }
      } catch { /* ancestor does not exist yet */ }
    }
  }

  // Proven: write every member, then stamp the distribution identity.
  const written = [];
  try {
    for (const rel of rels) {
      const dst = join(selectedDir, rel);
      mkdirSync(dirname(dst), { recursive: true });
      const existing = (() => { try { return lstatSync(dst); } catch { return null; } })();
      if (existing && existing.isDirectory()) throw new Error(`a directory sits where the shipped distribution has the file ${rel}`);
      // Archive members ship as regular files with default mode; preserve an
      // existing executable bit on the entry point the gate loads.
      const tmp = `${dst}.selected-tree-refresh-${process.pid}`;
      try {
        writeFileSync(tmp, bytes.get(rel));
        const mode = existing && (existing.mode & 0o111) ? 0o755 : 0o644;
        chmodSync(tmp, mode);
        renameSync(tmp, dst);
      } catch (error) {
        try { rmSync(tmp, { force: true }); } catch { /* best effort */ }
        throw error;
      }
      written.push(rel);
    }
  } catch (error) {
    result.problems.push(`${ARCHIVE}: ${String(error?.message ?? error).split("\n")[0]}`);
    result.written.push(...written);
    result.status = "partial";
    return result;
  }
  result.written.push(...written);

  // The selected copy also carries the release archive as a sibling file;
  // vendor the shipped archive itself so the copy's archive identity is the
  // new release's, exactly as a vendored distribution presents it.
  try {
    overwrite(srcArchive, selectedDir, ARCHIVE);
    if (!result.written.includes(ARCHIVE)) result.written.push(ARCHIVE);
  } catch (error) {
    result.problems.push(`${ARCHIVE}: ${String(error?.message ?? error).split("\n")[0]}`);
    result.status = "partial";
    return result;
  }

  const canonicalAggregate = sourceManifest.aggregate_sha256;
  try {
    // The record must name every file whose content actually moved, file by
    // file: the gate refuses a kind-level declaration that names no files
    // (and refuses a file named that did not change). The canonical-vs-
    // distribution content diffs are computed from the shipped manifest's own
    // per-file maps — the canonical digests against the distribution contract
    // digests for this release — never guessed.
    const canonicalByPath = new Map(
      (Array.isArray(sourceManifest.files) ? sourceManifest.files : [])
        .filter((f) => f && typeof f.path === "string")
        .map((f) => [f.path, f.sha256]),
    );
    const contentDiffs = [...contract.files]
      .filter((f) => canonicalByPath.has(f.path) && canonicalByPath.get(f.path) !== f.sha256)
      .map((f) => ({
        kind: "sentences_scrubbed",
        file: f.path,
        canonical_sha256: canonicalByPath.get(f.path),
        distribution_sha256: f.sha256,
      }))
      .sort((a, b) => (a.file < b.file ? -1 : 1));
    // The reconciliation record is written FIRST, then the manifest is
    // restamped over the finished tree: the record is a file of the tree, so
    // stamping before writing it would record an aggregate the tree does not
    // have, and the gate's recomputation would refuse its own stamp.
    const record = {
      artifact: "council-of-wise-elders 999 distribution reconciliation",
      generated_by: "scripts/selected-tree-refresh.mjs (re-vendored from the shipped release archive by wire.sh)",
      canonical_source: {
        repository: "trevorotts1/openclaw-onboarding",
        skill_folder: "77-council-of-wise-elders",
        source_commit: typeof sourceManifest.source_commit === "string" ? sourceManifest.source_commit : null,
        canonical_aggregate_sha256: canonicalAggregate,
        canonical_file_count: sourceManifest.file_count,
        skill_version: sourceManifest.skill_version,
      },
      intentional_distribution_differences: [
        ...contentDiffs,
        { kind: "generated_archive_not_vendored", file: ARCHIVE, archive_sha256: result.archiveExpected, rule: "The canonical tree's generated distributable archive is a sibling artifact of the same tree; the vendored folder is itself the distribution of this release." },
        ...addedPaths.map((p) => ({ kind: "file_added", file: p })),
        { kind: "manifest_regenerated", file: "manifest.json", rule: "Regenerated over the distribution tree with the canonical hash method; the canonical aggregate it derives from is recorded above and inside manifest.json." },
      ],
    };
    writeFileSync(join(selectedDir, RECONCILIATION), `${JSON.stringify(record, null, 2)}\n`);
    if (!result.written.includes(RECONCILIATION)) result.written.push(RECONCILIATION);
    // The manifest covers the reconciliation record, so it is stamped last,
    // over the finished tree (manifest.json itself is excluded from the
    // aggregate by the canonical hash method).
    const { entries, aggregate } = treeAggregate(selectedDir);
    const stamped = {
      ...innerManifest,
      hash_method: HASH_METHOD,
      canonical_aggregate_sha256: canonicalAggregate,
      canonical_file_count: sourceManifest.file_count,
      aggregate_sha256: aggregate,
      file_count: entries.length,
      files: entries,
    };
    writeFileSync(join(selectedDir, "manifest.json"), `${JSON.stringify(stamped, null, 2)}\n`);
    if (!result.written.includes("manifest.json")) result.written.push("manifest.json");
  } catch (error) {
    result.problems.push(`manifest.json: ${String(error?.message ?? error).split("\n")[0]}`);
    result.status = "partial";
    return result;
  }
  const dstArchive = join(selectedDir, ARCHIVE);
  if (existsSync(dstArchive)) result.archive = sha256File(dstArchive);
  if (result.archiveExpected && result.archive !== result.archiveExpected) {
    result.problems.push(`${ARCHIVE}: the selected copy carries ${result.archive ?? "(none)"} but the shipped manifest records ${result.archiveExpected}`);
  }
  const shipped = new Set([...expected.keys(), "manifest.json", ARCHIVE, ...addedPaths]);
  // ponytail: extras stay in place and the gate refuses them; deleting owner
  // data to force a pass is the one move this step must never make.
  for (const rel of listTreeFiles(selectedDir)) {
    if (!shipped.has(rel)) result.extras.push(rel);
  }
  result.links = treeLinks(selectedDir);
  result.status = result.problems.length ? "partial" : "refreshed";
  result.reason =
    `re-vendored an older-release distribution from the shipped ${ARCHIVE} ` +
    `(${written.length} member file(s) proven against the shipped distribution contract, manifest restamped to canonical aggregate ${canonicalAggregate})`;
  return result;
}

/**
 * Converge `selectedDir` onto the release `sourceDir`. Returns
 *   {status, mode, selected, source, written, unchanged, extras, links,
 *    archive, archiveExpected, problems, reason}
 * status: same | already-current | refreshed | partial | skipped
 */
export function refreshSelectedTree({ sourceDir, selectedDir } = {}) {
  const result = {
    status: "skipped",
    mode: null,
    selected: selectedDir ?? null,
    source: sourceDir ?? null,
    written: [],
    unchanged: 0,
    extras: [],
    links: [],
    archive: null,
    archiveExpected: null,
    problems: [],
    reason: null,
  };
  const skip = (reason) => {
    result.status = "skipped";
    result.reason = reason;
    return result;
  };

  if (!sourceDir || !selectedDir) return skip("both --source (the shipped tree) and --selected (the resolver-selected copy) are required");
  if (!isSkillFolder(sourceDir)) return skip(`the shipped tree ${sourceDir} is not a ${SKILL_NAME} folder (SKILL.md + manifest.json)`);
  if (!existsSync(selectedDir)) return skip(`the selected copy ${selectedDir} does not exist: a refresh converges an existing copy and never creates one`);
  // A link is reported as a link before anything else: it is never followed and
  // never written through, whether or not its target looks like a skill folder.
  let lst = null;
  try {
    lst = lstatSync(selectedDir);
  } catch {
    lst = null;
  }
  if (lst && lst.isSymbolicLink()) {
    return skip(
      `the selected copy is a symlink to ${safeReal(selectedDir)}: a refresh never writes through a link it did not create ` +
      `(point the agent at the shipped tree, or replace the link deliberately)`,
    );
  }
  if (!isSkillFolder(selectedDir)) return skip(`the selected path ${selectedDir} is not a ${SKILL_NAME} folder (SKILL.md + manifest.json): it is not a copy this step may rewrite`);

  const sourceManifest = readJson(join(sourceDir, "manifest.json"));
  if (!sourceManifest) return skip(`the shipped tree ${sourceDir} has no readable manifest.json`);
  const expectedArchive = sourceManifest.archive?.sha256 ?? null;
  result.archiveExpected = expectedArchive;

  const sourceReal = safeReal(sourceDir);
  const selectedReal = safeReal(selectedDir);
  if (sourceReal === selectedReal) {
    result.status = "same";
    result.reason = "the selected copy IS the shipped tree: nothing to converge";
    return result;
  }
  const gitRoot = insideGitWorkTree(selectedDir);
  if (gitRoot) return skip(`the selected copy sits inside the git work tree ${gitRoot}: a refresh never rewrites a checkout`);

  const selectedManifest = readJson(join(selectedDir, "manifest.json"));
  const distribution = Boolean(selectedManifest && typeof selectedManifest.canonical_aggregate_sha256 === "string");
  result.mode = distribution ? "distribution-archive" : "mirror";

  if (distribution) {
    // A distribution differs from the canonical tree by design; its own
    // manifest and reconciliation record are the owner's and stay untouched.
    // The release ARCHIVE is the artifact it may never keep from a previous
    // release — that is exactly the file a partial sync leaves behind.
    const srcArchive = join(sourceDir, ARCHIVE);
    const dstArchive = join(selectedDir, ARCHIVE);
    if (!expectedArchive || !existsSync(srcArchive)) {
      return skip(`the shipped tree records no ${ARCHIVE} (manifest.archive.sha256), so the selected copy's archive cannot be converged`);
    }
    // Only the packaging OF THIS RELEASE may be converged by replacing one
    // file: a distribution of an older release would be given an archive that
    // belongs to another tree, which is a worse lie than the stale one it
    // already carries. An older release is instead re-vendored whole from the
    // shipped release archive, every member proven against the shipped
    // distribution contract first (measured on the operator Mac, Dec 10:
    // selected 1.0.80 vs shipped 1.0.91 failed every roll until re-vendored).
    const expectedAggregate = typeof sourceManifest.aggregate_sha256 === "string" ? sourceManifest.aggregate_sha256 : null;
    if (!expectedAggregate) return skip(`the shipped tree's manifest records no canonical aggregate to compare the distribution against`);
    if (selectedManifest.canonical_aggregate_sha256 !== expectedAggregate) {
      return revendorDistribution(result, { sourceManifest, sourceDir, selectedDir, selectedManifest });
    }
    if (existsSync(dstArchive) && sha256File(dstArchive) === expectedArchive) {
      result.archive = expectedArchive;
      result.status = "already-current";
      result.reason = "the selected distribution already carries the release archive";
      return result;
    }
    try {
      overwrite(srcArchive, selectedDir, ARCHIVE);
    } catch (error) {
      result.problems.push(`${ARCHIVE}: ${String(error?.message ?? error).split("\n")[0]}`);
      result.status = "partial";
      return result;
    }
    const got = sha256File(dstArchive);
    result.archive = got;
    if (got !== expectedArchive) {
      result.problems.push(`${ARCHIVE}: copied ${got} but the shipped manifest records ${expectedArchive}`);
      result.status = "partial";
      return result;
    }
    result.written.push(ARCHIVE);
    result.status = "refreshed";
    return result;
  }

  // Plain copy: it is meant to BE the shipped tree. Mirror every file the
  // shipped tree carries (manifest.json and the release archive included).
  for (const rel of listTreeFiles(sourceDir)) {
    const src = join(sourceDir, rel);
    const dst = join(selectedDir, rel);
    if (sameBytes(src, dst)) {
      result.unchanged += 1;
      continue;
    }
    try {
      overwrite(src, selectedDir, rel);
      result.written.push(rel);
    } catch (error) {
      result.problems.push(`${rel}: ${String(error?.message ?? error).split("\n")[0]}`);
    }
  }
  const mirrored = new Set(listTreeFiles(sourceDir));
  for (const rel of listTreeFiles(selectedDir)) {
    if (!mirrored.has(rel)) result.extras.push(rel);
  }
  result.links = treeLinks(selectedDir);
  const archivePath = join(selectedDir, ARCHIVE);
  if (existsSync(archivePath)) result.archive = sha256File(archivePath);
  if (expectedArchive && result.archive !== expectedArchive) {
    result.problems.push(`${ARCHIVE}: the selected copy carries ${result.archive ?? "(none)"} but the shipped manifest records ${expectedArchive}`);
  }
  result.status = result.problems.length ? "partial" : result.written.length ? "refreshed" : "already-current";
  if (!result.reason) {
    result.reason = result.written.length
      ? `mirrored ${result.written.length} file(s) of the shipped tree over the selected copy`
      : "the selected copy already matches the shipped tree";
  }
  return result;
}

/** One line per refresh, for wire.sh and a reader of the roll log. */
export function refreshLine(result) {
  const bits = [
    `SELECTED-TREE-REFRESH: ${result.status.toUpperCase()}`,
    `mode=${result.mode ?? "none"}`,
    `selected=${result.selected ?? "<none>"}`,
    `written=${result.written.length}`,
    `archive=${result.archive ?? "none"}`,
  ];
  if (result.archiveExpected && result.archiveExpected !== result.archive) bits.push(`expected=${result.archiveExpected}`);
  if (result.reason) bits.push(`- ${result.reason}`);
  return bits.join(" ");
}

if (process.argv[1] && import.meta.url === pathToFileURL(safeReal(process.argv[1])).href) {
  const argv = process.argv.slice(2);
  const opt = (name) => {
    const i = argv.indexOf(name);
    return i >= 0 ? argv[i + 1] : undefined;
  };
  const unknown = argv.filter((a) => a.startsWith("--") && !["--source", "--selected"].includes(a));
  const source = opt("--source");
  const selected = opt("--selected");
  if (unknown.length || !source || !selected) {
    console.error("usage: node scripts/selected-tree-refresh.mjs --source DIR --selected DIR");
    process.exit(2);
  }
  const result = refreshSelectedTree({ sourceDir: resolve(source), selectedDir: resolve(selected) });
  console.log(refreshLine(result));
  for (const p of result.problems) console.log(`  ✗ ERROR: ${p}`);
  if (result.extras.length) {
    const named = result.extras.slice(0, MAX_NAMED_EXTRAS).join(", ");
    console.log(
      `  ⚠️  extras: the selected copy alone carries ${result.extras.length} file(s) (${named}` +
      `${result.extras.length > MAX_NAMED_EXTRAS ? ", ..." : ""}); they are left in place, never deleted`,
    );
  }
  if (result.links.length) {
    console.log(`  ⚠️  links: the selected copy carries ${result.links.length} symlink(s) (${result.links.slice(0, MAX_NAMED_EXTRAS).join(", ")}); no link is followed or written through`);
  }
  const ok = ["same", "already-current", "refreshed"].includes(result.status);
  process.exit(ok ? 0 : 1);
}

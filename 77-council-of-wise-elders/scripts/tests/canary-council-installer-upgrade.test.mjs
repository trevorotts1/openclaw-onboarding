// CANARY C9 proof: an older-release resolver-selected distribution copy
// (measured on the operator Mac, Dec 10 2026: selected ~/.agents/skills copy
// at 1.0.80, shipped tree at 1.0.91) is upgraded by re-vendoring it from the
// shipped release archive, and the SAME selected-tree gate then passes.
// The gate is unchanged; the refresh proves every archive member against
// the shipped distribution contract before writing a byte.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { deflateRawSync } from "node:zlib";
import {
  cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync,
  rmSync, statSync, writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { checkSelectedTree } from "../selected-tree-gate.mjs";
import { refreshSelectedTree } from "../selected-tree-refresh.mjs";
import { ENTRY_PATH } from "../entry-point-gate.mjs";
import { DISTRIBUTION_KINDS, HASH_METHOD, manifestEntries, treeAggregate } from "../manifest-tree.mjs";

const SCRIPTS = join(dirname(fileURLToPath(import.meta.url)), "..");
const GOOD_ENTRY = "#!/usr/bin/env node\nif (process.argv.includes('--help')) process.exit(0);\nprocess.exit(2);\n";
const CONTRACT =
  "4b. Convene with `blackceo-council convene --brief FILE`. Convening is the approval: " +
  "the client chose the model and pays for it, so there is no grant to resolve and no approval step " +
  "to run or wait for. Do not improvise a parallel council.";

const sha = (buf) => createHash("sha256").update(buf).digest("hex");

function fixtureHome(t) {
  const home = mkdtempSync(join(tmpdir(), "cwe-c9-"));
  t.after(() => rmSync(home, { recursive: true, force: true }));
  return home;
}

/** A council skill copy: all version carriers, SKILL.md, manifest, advisors, packaged entry. */
function makeCopy(dir, version) {
  mkdirSync(join(dir, "advisors"), { recursive: true });
  mkdirSync(join(dir, "runtime", "dist"), { recursive: true });
  writeFileSync(join(dir, "version"), `${version}\n`);
  writeFileSync(join(dir, "skill-version.txt"), `v${version}\n`);
  writeFileSync(join(dir, "SKILL.md"), `---\nname: council-of-wise-elders\nversion: ${version}\n---\n\n${CONTRACT}\n`);
  writeFileSync(join(dir, "advisors", "pack.json"), '{"items":[1,2,3]}\n');
  writeFileSync(join(dir, ENTRY_PATH), GOOD_ENTRY);
  const manifest = {
    skill_version: version,
    runtime_entry: {
      path: ENTRY_PATH,
      sha256: sha(Buffer.from(GOOD_ENTRY)),
      bytes: Buffer.byteLength(GOOD_ENTRY),
    },
  };
  writeFileSync(join(dir, "manifest.json"), JSON.stringify(manifest, null, 2));
  return dir;
}

/** Rewrite manifest.json so it records the tree exactly as it is now. */
function restamp(dir, extra = {}) {
  const manifest = JSON.parse(readFileSync(join(dir, "manifest.json"), "utf8"));
  if (!("distribution" in extra)) delete manifest.distribution;
  Object.assign(manifest, extra, { hash_method: extra.hash_method ?? HASH_METHOD });
  const { entries, aggregate } = treeAggregate(dir);
  Object.assign(manifest, { file_count: entries.length, aggregate_sha256: aggregate, files: entries });
  writeFileSync(join(dir, "manifest.json"), JSON.stringify(manifest, null, 2));
  return manifest;
}

// Deterministic zip writer mirroring scripts/build-bundles.mjs (sorted
// entries, fixed 1980-01-01 timestamps, deflate). Duplicated here because
// build-bundles.mjs is a runnable script that executes on import.
function crc32(buf) {
  let crc = 0xffffffff;
  for (let n = 0; n < buf.length; n += 1) {
    crc ^= buf[n];
    for (let k = 0; k < 8; k += 1) crc = crc & 1 ? 0xedb88320 ^ (crc >>> 1) : crc >>> 1;
  }
  return (crc ^ 0xffffffff) >>> 0;
}
function buildZip(entries) {
  const chunks = [];
  const central = [];
  let offset = 0;
  const DOS_DATE_1980_01_01 = (0 << 9) | (1 << 5) | 1;
  for (const entry of entries) {
    const nameBuf = Buffer.from(entry.name, "utf8");
    const compressed = deflateRawSync(entry.data, { level: 9 });
    const crc = crc32(entry.data);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(0x0800, 6);
    local.writeUInt16LE(8, 8);
    local.writeUInt16LE(0, 10);
    local.writeUInt16LE(DOS_DATE_1980_01_01, 12);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(compressed.length, 18);
    local.writeUInt32LE(entry.data.length, 22);
    local.writeUInt16LE(nameBuf.length, 26);
    local.writeUInt16LE(0, 28);
    chunks.push(local, nameBuf, compressed);
    const cen = Buffer.alloc(46);
    cen.writeUInt32LE(0x02014b50, 0);
    cen.writeUInt16LE(20, 4);
    cen.writeUInt16LE(20, 6);
    cen.writeUInt16LE(0x0800, 8);
    cen.writeUInt16LE(8, 10);
    cen.writeUInt16LE(0, 12);
    cen.writeUInt16LE(DOS_DATE_1980_01_01, 14);
    cen.writeUInt32LE(crc, 16);
    cen.writeUInt32LE(compressed.length, 20);
    cen.writeUInt32LE(entry.data.length, 24);
    cen.writeUInt16LE(nameBuf.length, 28);
    cen.writeUInt32LE((0o100644 << 16) >>> 0, 38);
    cen.writeUInt32LE(offset, 42);
    central.push(Buffer.concat([cen, nameBuf]));
    offset += local.length + nameBuf.length + compressed.length;
  }
  const centralBuf = Buffer.concat(central);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(entries.length, 8);
  end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(centralBuf.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...chunks, centralBuf, end]);
}

function stageEntries(stage, tamper = null) {
  const entries = [];
  const walkLocal = (dir, rel = "") => {
    for (const name of readdirSync(dir).sort()) {
      const p = join(dir, name);
      const r = rel ? `${rel}/${name}` : name;
      if (statSync(p).isDirectory()) walkLocal(p, r);
      else {
        entries.push({ name: `council-of-wise-elders/${r}`, data: tamper && r === tamper.path ? tamper.data : readFileSync(p) });
      }
    }
  };
  walkLocal(stage);
  entries.sort((a, b) => (a.name < b.name ? -1 : 1));
  return entries;
}

/**
 * The Dec 10 fleet shape, minimized: a canonical tree at the SHIPPED version
 * whose manifest records the release archive plus the distribution contract,
 * the release archive holding the distribution copy of that tree, and an
 * older-release distribution sitting where the agent resolver points.
 */
function canaryFixture(t) {
  const home = fixtureHome(t);
  const canonical = makeCopy(join(home, "wired", "council-of-wise-elders"), "1.0.91");

  const stage = join(home, "stage", "council-of-wise-elders");
  cpSync(canonical, stage, { recursive: true });
  restamp(stage, { archive: { file: "council-of-wise-elders.skill", status: "extracted_distribution" } });
  const zip = buildZip(stageEntries(stage));
  writeFileSync(join(canonical, "council-of-wise-elders.skill"), zip);
  const archiveSha = sha(zip);

  const witness = {
    kinds: [...DISTRIBUTION_KINDS],
    files: manifestEntries(stage),
    runtime_dist: manifestEntries(stage, { includeRuntimeDist: true }).filter((f) => f.path.startsWith("runtime/dist/")),
    added_paths: ["DISTRIBUTION-RECONCILIATION.json"],
  };
  const canonicalManifest = restamp(canonical, {
    archive: { file: "council-of-wise-elders.skill", sha256: archiveSha },
    distribution: witness,
  });

  const dist = join(home, ".agents", "skills", "council-of-wise-elders");
  const old = makeCopy(dist, "1.0.80");
  writeFileSync(join(old, "council-of-wise-elders.skill"), "PK\u0003\u0004 the 1.0.80 release archive\n");
  writeFileSync(
    join(old, "DISTRIBUTION-RECONCILIATION.json"),
    JSON.stringify(
      {
        artifact: "council-of-wise-elders 999 distribution reconciliation",
        canonical_source: {
          canonical_aggregate_sha256: "0a02f1b26c96fc6d3d5f3f2979df09ece247e610e34b4fdb3cfab307ef17fc02",
          canonical_file_count: 864,
          skill_version: "1.0.80",
        },
        intentional_distribution_differences: [
          { kind: "file_added", file: "DISTRIBUTION-RECONCILIATION.json" },
          { kind: "manifest_regenerated", file: "manifest.json" },
          { kind: "generated_archive_not_vendored", file: "council-of-wise-elders.skill", archive_sha256: sha("PK\u0003\u0004 the 1.0.80 release archive\n") },
        ],
      },
      null,
      2,
    ),
  );
  restamp(old, {
    canonical_aggregate_sha256: "0a02f1b26c96fc6d3d5f3f2979df09ece247e610e34b4fdb3cfab307ef17fc02",
    canonical_file_count: 864,
  });
  return { home, canonical, dist, stage, canonicalManifest, archiveSha };
}

function gate(home, canonical, dist) {
  return checkSelectedTree({ home, skillDir: canonical, agentSelected: dist, agentSource: "canary C9 test", load: false });
}

/**
 * The real fleet shape, which the minimized fixture hid: the canonical tree
 * GENUINELY differs from its distribution on the scrubbed Brunson pack files
 * (build-bundles.mjs strips private_scope items and scrubbed sentences into
 * the staging copy, so the release archive's members differ from canonical
 * on exactly those files). The re-vendored record must declare each scrubbed
 * file by name, or the gate refuses the copy the refresh just wrote.
 */
function scrubbedCanaryFixture(t) {
  const home = fixtureHome(t);
  const canonical = makeCopy(join(home, "wired", "council-of-wise-elders"), "1.0.91");
  // The canonical Brunson pack carries a private_scope item; the distribution
  // staging copy drops it (the real-world scrub build-bundles.mjs performs).
  mkdirSync(join(canonical, "advisors", "russell-brunson"), { recursive: true });
  writeFileSync(
    join(canonical, "advisors", "russell-brunson", "frameworks.json"),
    JSON.stringify({ items: [{ id: "pub-1", scope: "public" }, { id: "priv-1", scope: "private_scope" }] }) + "\n",
  );
  writeFileSync(
    join(canonical, "advisors", "russell-brunson", "decision-rules.json"),
    JSON.stringify({ items: [{ id: "pub-2", note: "See item priv-1 for the private rule." }] }) + "\n",
  );

  const stage = join(home, "stage", "council-of-wise-elders");
  cpSync(canonical, stage, { recursive: true });
  writeFileSync(
    join(stage, "advisors", "russell-brunson", "frameworks.json"),
    JSON.stringify({ items: [{ id: "pub-1", scope: "public" }] }) + "\n",
  );
  writeFileSync(
    join(stage, "advisors", "russell-brunson", "decision-rules.json"),
    JSON.stringify({ items: [{ id: "pub-2", note: "See the private rule." }] }) + "\n",
  );
  restamp(stage, { archive: { file: "council-of-wise-elders.skill", status: "extracted_distribution" } });
  const zip = buildZip(stageEntries(stage));
  writeFileSync(join(canonical, "council-of-wise-elders.skill"), zip);
  const archiveSha = sha(zip);

  const witness = {
    kinds: [...DISTRIBUTION_KINDS],
    files: manifestEntries(stage),
    runtime_dist: manifestEntries(stage, { includeRuntimeDist: true }).filter((f) => f.path.startsWith("runtime/dist/")),
    added_paths: ["DISTRIBUTION-RECONCILIATION.json"],
  };
  const canonicalManifest = restamp(canonical, {
    archive: { file: "council-of-wise-elders.skill", sha256: archiveSha },
    distribution: witness,
  });

  const dist = join(home, ".agents", "skills", "council-of-wise-elders");
  const old = makeCopy(dist, "1.0.80");
  writeFileSync(join(old, "council-of-wise-elders.skill"), "PK\u0003\u0004 the 1.0.80 release archive\n");
  writeFileSync(
    join(old, "DISTRIBUTION-RECONCILIATION.json"),
    JSON.stringify(
      {
        artifact: "council-of-wise-elders 999 distribution reconciliation",
        canonical_source: {
          canonical_aggregate_sha256: "0a02f1b26c96fc6d3d5f3f2979df09ece247e610e34b4fdb3cfab307ef17fc02",
          canonical_file_count: 864,
          skill_version: "1.0.80",
        },
        intentional_distribution_differences: [
          { kind: "file_added", file: "DISTRIBUTION-RECONCILIATION.json" },
          { kind: "manifest_regenerated", file: "manifest.json" },
          { kind: "generated_archive_not_vendored", file: "council-of-wise-elders.skill", archive_sha256: sha("PK\u0003\u0004 the 1.0.80 release archive\n") },
        ],
      },
      null,
      2,
    ),
  );
  restamp(old, {
    canonical_aggregate_sha256: "0a02f1b26c96fc6d3d5f3f2979df09ece247e610e34b4fdb3cfab307ef17fc02",
    canonical_file_count: 864,
  });
  return { home, canonical, dist, canonicalManifest, archiveSha };
}

test("(canary C9) a scrubbed distribution is re-vendored with file-by-file declarations and the SAME gate then passes", (t) => {
  const { home, canonical, dist, canonicalManifest, archiveSha } = scrubbedCanaryFixture(t);
  const before = gate(home, canonical, dist);
  assert.equal(before.ok, false, "the gate must refuse the stale selected copy before the upgrade");

  const refresh = refreshSelectedTree({ sourceDir: canonical, selectedDir: dist });
  assert.equal(refresh.status, "refreshed", `${refresh.reason ?? ""} ${refresh.problems.join(" | ")}`);
  assert.equal(refresh.mode, "distribution-revendor");
  assert.equal(refresh.archive, archiveSha, "the selected copy carries the shipped release archive");

  // The scrubbed files are declared by name, in the exact sets the canonical
  // and distribution maps differ on — nothing unnamed, nothing unchanged.
  const record = JSON.parse(readFileSync(join(dist, "DISTRIBUTION-RECONCILIATION.json"), "utf8"));
  const named = new Set();
  for (const d of record.intentional_distribution_differences) {
    if (d.file) named.add(d.file);
    for (const i of d.items ?? []) named.add(i.file);
    for (const i of d.fields ?? []) named.add(i.file);
  }
  const canonicalByPath = new Map(canonicalManifest.files.map((f) => [f.path, f.sha256]));
  const expectedDiffs = canonicalManifest.distribution.files
    .filter((f) => canonicalByPath.get(f.path) !== f.sha256)
    .map((f) => f.path)
    .sort();
  assert.deepEqual(expectedDiffs, [
    "advisors/russell-brunson/decision-rules.json",
    "advisors/russell-brunson/frameworks.json",
  ]);
  for (const p of expectedDiffs) {
    assert.ok(named.has(p), `the record must name the scrubbed file ${p}`);
  }

  assert.equal(readFileSync(join(dist, "version"), "utf8").trim(), "1.0.91");
  const distManifest = JSON.parse(readFileSync(join(dist, "manifest.json"), "utf8"));
  assert.equal(distManifest.canonical_aggregate_sha256, canonicalManifest.aggregate_sha256);

  const after = gate(home, canonical, dist);
  assert.equal(after.ok, true, after.problems.join(" | "));
  assert.match(after.warnings.join("\n"), /SAME RELEASE: distribution .* is the 999 packaging of canonical aggregate/);

  const again = refreshSelectedTree({ sourceDir: canonical, selectedDir: dist });
  assert.equal(again.status, "already-current", again.reason ?? "");
});

test("(canary C9) an older selected distribution is upgraded and the SAME gate then passes", (t) => {
  const { home, canonical, dist, canonicalManifest, archiveSha } = canaryFixture(t);
  const before = gate(home, canonical, dist);
  assert.equal(before.ok, false, "the gate must refuse the stale selected copy before the upgrade");
  assert.match(before.problems.join("\n"), /at version 1\.0\.80 while this update ships 1\.0\.91/);

  const refresh = refreshSelectedTree({ sourceDir: canonical, selectedDir: dist });
  assert.equal(refresh.status, "refreshed", `${refresh.reason ?? ""} ${refresh.problems.join(" | ")}`);
  assert.equal(refresh.mode, "distribution-revendor");
  assert.ok(refresh.written.includes("SKILL.md"), "the shipped tree files are written");
  assert.ok(refresh.written.includes("DISTRIBUTION-RECONCILIATION.json"), "the reconciliation record is written");
  assert.equal(refresh.archive, archiveSha, "the selected copy carries the shipped release archive");

  assert.equal(readFileSync(join(dist, "version"), "utf8").trim(), "1.0.91");
  assert.equal(readFileSync(join(dist, "skill-version.txt"), "utf8").trim(), "v1.0.91");
  const distManifest = JSON.parse(readFileSync(join(dist, "manifest.json"), "utf8"));
  assert.equal(distManifest.skill_version, "1.0.91");
  assert.equal(distManifest.canonical_aggregate_sha256, canonicalManifest.aggregate_sha256);

  const after = gate(home, canonical, dist);
  assert.equal(after.ok, true, after.problems.join(" | "));
  assert.match(after.warnings.join("\n"), /SAME RELEASE: distribution .* is the 999 packaging of canonical aggregate/);

  const again = refreshSelectedTree({ sourceDir: canonical, selectedDir: dist });
  assert.equal(again.status, "already-current", again.reason ?? "");
});

test("(canary C9) a tampered shipped archive is refused before any byte is written", (t) => {
  const { canonical, dist, stage } = canaryFixture(t);
  writeFileSync(
    join(canonical, "council-of-wise-elders.skill"),
    buildZip(stageEntries(stage, { path: "advisors/pack.json", data: Buffer.from('{"items":[9,9,9]}\n') })),
  );
  const versionBefore = readFileSync(join(dist, "version"), "utf8");
  const refresh = refreshSelectedTree({ sourceDir: canonical, selectedDir: dist });
  assert.equal(refresh.status, "skipped");
  assert.match(refresh.reason, /hashes to .* but the shipped distribution contract records/);
  assert.deepEqual(refresh.written, []);
  assert.equal(readFileSync(join(dist, "version"), "utf8"), versionBefore, "nothing was converged");
});

test("(canary C9) an owner file the copy alone carries is left in place and reported", (t) => {
  const { canonical, dist } = canaryFixture(t);
  writeFileSync(join(dist, "OPERATOR-NOTES.md"), "owner data\n");
  const refresh = refreshSelectedTree({ sourceDir: canonical, selectedDir: dist });
  assert.equal(refresh.status, "refreshed", refresh.problems.join(" | "));
  assert.deepEqual(refresh.extras, ["OPERATOR-NOTES.md"], "the extra is reported, never deleted");
  assert.equal(readFileSync(join(dist, "OPERATOR-NOTES.md"), "utf8"), "owner data\n");
});

test("(cli) the refresh script exits 0 and prints the re-vendor line for an older copy", (t) => {
  const { canonical, dist } = canaryFixture(t);
  const run = spawnSync(process.execPath, [join(SCRIPTS, "selected-tree-refresh.mjs"), "--source", canonical, "--selected", dist], { encoding: "utf8" });
  assert.equal(run.status, 0, run.stderr);
  assert.match(run.stdout, /SELECTED-TREE-REFRESH: REFRESHED mode=distribution-revendor/);
  assert.match(run.stdout, /re-vendored an older-release distribution/);
  assert.ok(existsSync(join(dist, "manifest.json")));
});

#!/usr/bin/env node
// =============================================================================
// PRES-006 — generate the UI question set from the ONE canonical contract.
// =============================================================================
// The hosted UI (pages/index.html) embeds its QUESTIONS array between
// /*__QUESTIONS__*/[ ... ]; pages/questions.json is the same list as JSON (the
// box mints sessions from it, and the chat and terminal interviews read it).
// Both are GENERATED here from QUESTION_SET in schema/intake_contract.js.
// schema/intake_fields.json is the projection the Python side reads: the old
// 28-question contract (schema/intake_fields.js, still used by sessions that
// started on it), the new fields, the required rules and the field map.
//
// DISJOINT-OWNERSHIP NOTE: deployed-r2/public/index.html is deliberately NOT
// regenerated here. As of the FIX-PLAN Item 13/14 reconciliation it is the
// deployed copy of pages/index.html (byte-identical; the U47 runner test
// and test_one_question_intake.py pin the identity), so it carries the same
// generated block this tool splices into pages/index.html. Sync it by copying the
// regenerated pages/index.html, never by editing it in place.
//
// Usage:
//   node tools/gen_ui_questions.mjs --check     # exit 1 when generated != on disk
//   node tools/gen_ui_questions.mjs             # rewrite the UI + the JSON

import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const app = dirname(here);

const { INTAKE_CONTRACT } = await import("../schema/intake_fields.js");
const { QUESTION_SET, NEW_SET_REQUIRED, FIELD_MAP, answerRows, canonicalPathFor } =
  await import("../schema/intake_contract.js");

const PAGES_HTML = join(app, "pages", "index.html");
const QUESTIONS_JSON = join(app, "pages", "questions.json");
const CONTRACT_JSON = join(app, "schema", "intake_fields.json");

// One question per line: JSON is a valid array literal.
function renderQuestionsLiteral(questions) {
  return questions.map((q) => "      " + JSON.stringify(q)).join(",\n");
}

// The generated block replaces the array literal ONLY — page structure,
// styling, and submission plumbing are untouched.
const BLOCK_START = "/*__QUESTIONS__*/[";
const BLOCK_END_MATCH = /^\s{4}\];$/m;

function spliceQuestions(html, block) {
  const start = html.indexOf(BLOCK_START);
  if (start === -1) throw new Error("/*__QUESTIONS__*/[ marker not found");
  const afterStart = start + BLOCK_START.length;
  // Find the closing "];" of the array literal: first line that is exactly "    ];"
  const tail = html.slice(afterStart);
  const endMatch = tail.match(BLOCK_END_MATCH);
  if (!endMatch) throw new Error("closing ]; of the QUESTIONS array not found");
  const end = afterStart + endMatch.index;
  return html.slice(0, afterStart) + "\n" + block + "\n" + html.slice(end);
}

// ---- JSON projection -------------------------------------------------------

function buildJsonProjection() {
  return {
    $schema: "https://openclaw.ai/schemas/intake-section/v1",
    section: "deck-intake-mini",
    version: "3.0.0",
    question_set: "standard",
    source: "GENERATED from interview-app/schema/intake_contract.js QUESTION_SET by tools/gen_ui_questions.mjs — edit the contract, not this file. pages/index.html carries the same list.",
    contract_version: INTAKE_CONTRACT.version,
    description:
      "The interview questions for the mini app, chat and the terminal: 12 for a simple deck, 16 for a selling deck, 19 or 20 for a Signature talk. Rows with no mark are the counted questions; 'with' is a box on that question's screen, 'screen: plan' is a line of the plan screen, 'hidden' is filled by the page. 'recommended' is the answer shown already picked; the first matching 'recommended_when' rule wins over it.",
    questions: QUESTION_SET,
  };
}

// ---- contract JSON projection (Python-side pinning) ------------------------

function buildContractProjection() {
  const c = INTAKE_CONTRACT;
  const oldIds = new Set(c.fields.map((f) => f.id));
  return {
    contract: c.contract,
    version: c.version,
    description: c.description,
    required_fields: c.required_fields,
    new_set_required: NEW_SET_REQUIRED,
    field_map: FIELD_MAP,
    migration: c.migration,
    fields: [...c.fields.map((f) => ({
      id: f.id,
      question_set: QUESTION_SET.some((q) => q.id === f.id) ? "both" : "old",
      old_prompt: f.question.prompt,
      canonical_path: f.canonical_path,
      section: f.section,
      kind: f.kind,
      required: f.required,
      block_gate: f.block_gate,
      allowed_values: f.allowed_values || null,
      legacy_aliases: f.legacy_aliases || [],
    })), ...answerRows().filter((q) => !oldIds.has(q.id)).map((q) => ({
      id: q.id,
      question_set: "new",
      canonical_path: canonicalPathFor(q),
      section: canonicalPathFor(q).startsWith("intake.json.") ? "intake_root" : canonicalPathFor(q).split(".")[0],
      kind: q.kind,
      required: q.required,
      block_gate: q.required,
      allowed_values: q.allowed_values || null,
      legacy_aliases: [],
    }))],
  };
}

// ---- main ------------------------------------------------------------------

function main() {
  const checkOnly = process.argv.includes("--check");
  const projection = buildJsonProjection();
  const block = renderQuestionsLiteral(projection.questions);
  const newText = JSON.stringify(projection, null, 2) + "\n";
  const contractText = JSON.stringify(buildContractProjection(), null, 2) + "\n";

  let failed = false;

  for (const [label, path] of [["pages/index.html", PAGES_HTML]]) {
    const html = readFileSync(path, "utf-8");
    const generated = spliceQuestions(html, block);
    if (checkOnly) {
      if (generated !== html) {
        console.error(`[gen-ui] DRIFT: ${label} does not match the contract output (run tools/gen_ui_questions.mjs to regenerate)`);
        failed = true;
      } else {
        console.log(`[gen-ui] OK: ${label} matches the contract`);
      }
    } else {
      writeFileSync(path, generated, "utf-8");
      console.log(`[gen-ui] wrote ${label} (${projection.questions.length} questions)`);
    }
  }

  const jsonNow = readFileSync(QUESTIONS_JSON, "utf-8");
  if (checkOnly) {
    if (jsonNow !== newText) {
      console.error("[gen-ui] DRIFT: pages/questions.json does not match the contract output");
      failed = true;
    } else {
      console.log("[gen-ui] OK: pages/questions.json matches the contract");
    }
  } else {
    writeFileSync(QUESTIONS_JSON, newText, "utf-8");
    console.log(`[gen-ui] wrote pages/questions.json (${projection.questions.length} questions)`);
  }

  // The JSON projection the Python tests read (stdlib json only — they cannot
  // import an ES module). Regenerated in the same pass so it cannot drift.
  let contractNow = "";
  try { contractNow = readFileSync(CONTRACT_JSON, "utf-8"); } catch { /* first run */ }
  if (checkOnly) {
    if (contractNow !== contractText) {
      console.error("[gen-ui] DRIFT: schema/intake_fields.json does not match the contract");
      failed = true;
    } else {
      console.log("[gen-ui] OK: schema/intake_fields.json matches the contract");
    }
  } else {
    writeFileSync(CONTRACT_JSON, contractText, "utf-8");
    console.log("[gen-ui] wrote schema/intake_fields.json (contract projection)");
  }

  if (failed) process.exit(1);
}

main();

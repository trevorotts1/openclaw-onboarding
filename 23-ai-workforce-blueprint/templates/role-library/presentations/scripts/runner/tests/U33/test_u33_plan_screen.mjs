// U33 (AT35 a, c): the real mini app plan screen with the real question file, driven offline.
// Readiness flags come from U33's page_brief.signature_ready_flags; no network, no paid call.
import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import {
  ROOT, QUESTIONS_JSON, bootPage, loadWorker, until, findIn, findAllIn, hasClass,
} from "../U22/page_harness.mjs";

const { R2Shim, WorkerHarness, worker } = await loadWorker();
const SCRIPTS = path.join(
  ROOT, "23-ai-workforce-blueprint/templates/role-library/presentations/scripts");

function readyFlags(repoRoot) {
  const py = [
    "import json,sys",
    "sys.path.insert(0, " + JSON.stringify(SCRIPTS) + ")",
    "import page_brief",
    "print(json.dumps(page_brief.signature_ready_flags(repo_root=" + JSON.stringify(repoRoot) + ")))",
  ].join("\n");
  return JSON.parse(execFileSync("python3", ["-I", "-c", py], { encoding: "utf8" }));
}

function helperDefaults(ready) {
  return {
    on_file: {
      audience: "busy people who want a steady routine",
      offer_name: "The Quiet Habit Course",
      final_price: "shown at checkout",
      offer_stack: "Daily lessons, a checklist",
      brand_primary: "navy and gold",
    },
    drafts: {
      pain_points: "1. No routine\n2. Too many plans\n3. Guilt about rest",
      teaching_steps: "1. Pick one cue\n2. Keep it small\n3. Check each week",
      title: ["The Quiet Habit", "A Steady Routine", "Small Cue, Big Change"],
      named_methodology: ["The Quiet Method", "The Small Cue Plan", "The Steady Routine"],
    },
    ready,
    look: {
      samples: [{ key: "a", label: "Warm ivory" }, { key: "b", label: "Bold crimson" }, { key: "c", label: "Clean gold" }],
      price_line: "These samples use about 3 of your picture credits.",
    },
    plan: { cost_guess: "about 42 dollars" },
    decisions: [],
  };
}

async function mint(h, runId) {
  const res = await h.handle("POST", "/api/sessions", {
    token: "admin-tok",
    body: {
      run_id: runId, box_id: "box1", questions_payload: QUESTIONS_JSON,
      company_id: "acme", installation_id: "install-test", presentation_id: "presentation-test",
    },
  });
  assert.equal(res.status, 201, JSON.stringify(res.body));
  return res.body;
}

async function bootSelling(helpers, runId) {
  const env = { STORE: new R2Shim(), INTAKE_ADMIN_TOKEN: "admin-tok" };
  const h = new WorkerHarness(worker, env);
  const minted = await mint(h, runId);
  return { h, minted, p: bootPage({ token: minted.token, h, helpers }) };
}

async function walkToPlan(p, steps) {
  for (let i = 0; i < 60; i++) {
    await until(() => p.isPlan() || p.promptEl(), "a screen");
    if (p.isPlan()) return;
    const q = p.curQ();
    assert.ok(q, "unrecognized prompt: " + (p.promptEl() && p.promptEl().innerHTML));
    const s = steps[q.id] || {};
    if (s.pick) {
      const b = p.optBtn(s.pick);
      assert.ok(b, "option '" + s.pick + "' not on " + q.id + ": " + p.txt().slice(0, 400));
      b.click();
    }
    if (s.type !== undefined) p.typeInto(s.type);
    const btn = p.primaryBtn();
    assert.ok(btn, "no primary button on " + q.id);
    assert.equal(btn.disabled, false, "primary disabled on " + q.id + ": " + p.txt().slice(0, 400));
    btn.click();
    await until(() => p.curQ() !== q || p.isPlan() || findIn(p.stage, (e) => hasClass(e, "err")),
      "advance past " + q.id);
  }
  throw new Error("the selling walk did not reach the plan screen");
}

function pagesRow(p) {
  return findIn(p.stage, (e) => hasClass(e, "plan-row") && e.textContent.trim().startsWith("Pages:"));
}

test("AT35(a) before the hand-off is live the plan screen shows only Simple pages", async () => {
  const before = mkdtempSync(path.join(tmpdir(), "u33-before-live-"));
  try {
    const ready = readyFlags(before);
    assert.deepEqual(ready, []);
    const { p } = await bootSelling(helperDefaults(ready), "u33-before-live");
    // Pages are asked on this run (deliverables tick a page) without the selling goal.
    await walkToPlan(p, {
      topic: { type: "A small habit that stays" },
      presentation_type: { pick: "A brand-new talk" },
      goal: { pick: "Just learn" },
      deliverables: { pick: "Sales page and checkout page" },
    });
    const row = pagesRow(p);
    assert.ok(row, "Pages row on the plan screen: " + p.txt().slice(0, 600));
    assert.match(row.textContent, /Simple pages/);
    assert.doesNotMatch(row.textContent, /Signature pages/);
    assert.equal(p.txt().includes("Signature pages"), false);

    row.click();
    await until(() => p.txt().includes("What kind of pages do you want?"), "Pages editor");
    assert.deepEqual(p.optBtns().map((b) => b.textContent), ["Simple pages"]);
    assert.equal(p.txt().includes("Signature pages"), false);
  } finally {
    rmSync(before, { recursive: true, force: true });
  }
});

test("AT35(a) selling run before the hand-off is live does not recommend Signature pages", async () => {
  const { p } = await bootSelling(helperDefaults([]), "u33-selling-before-live");
  await walkToPlan(p, {
    topic: { type: "A small habit that stays" },
    presentation_type: { pick: "A brand-new talk" },
    goal: { pick: "Buy my offer" },
    time_to_result: { type: "about 2 weeks" },  // M8: offer with no stated time
  });
  const row = pagesRow(p);
  assert.ok(row, "Pages row on the plan screen: " + p.txt().slice(0, 600));
  assert.match(row.textContent, /Simple pages/);
  assert.doesNotMatch(row.textContent, /Signature pages/);
  assert.equal(p.txt().includes("Signature pages"), false);
  row.click();
  await until(() => p.txt().includes("What kind of pages do you want?"), "Pages editor");
  assert.deepEqual(p.optBtns().map((b) => b.textContent), ["Simple pages"]);
});

test("AT35(c) after the hand-off is live a selling run shows Signature pages picked and Simple pages one tap away", async () => {
  const ready = readyFlags(ROOT);
  assert.deepEqual(ready, ["signature_pages"]);
  const { p } = await bootSelling(helperDefaults(ready), "u33-live-selling");
  await walkToPlan(p, {
    topic: { type: "A small habit that stays" },
    presentation_type: { pick: "A brand-new talk" },
    goal: { pick: "Buy my offer" },
    time_to_result: { type: "about 2 weeks" },  // M8: offer with no stated time
  });
  let row = pagesRow(p);
  assert.ok(row, "Pages row on the plan screen: " + p.txt().slice(0, 600));
  assert.match(row.textContent, /Signature pages \(stronger, a little longer\)/);
  const tags = findAllIn(row, (e) => hasClass(e, "rec-tag")).map((e) => e.textContent.trim());
  assert.deepEqual(tags, ["Recommended"]);

  row.click();
  await until(() => p.txt().includes("What kind of pages do you want?"), "Pages editor");
  assert.deepEqual(p.optBtns().map((b) => b.textContent),
    ["Simple pages", "Signature pages (stronger, a little longer)"]);

  p.optBtn("Simple pages").click();
  const save = findIn(p.stage, (e) => e.tagName === "BUTTON" && e.textContent.trim() === "Save");
  assert.ok(save, "Save button on the Pages editor");
  save.click();
  await until(() => p.isPlan() && pagesRow(p) && /Simple pages/.test(pagesRow(p).textContent),
    "plan screen with Simple pages");
  row = pagesRow(p);
  assert.match(row.textContent, /Simple pages/);
  assert.doesNotMatch(row.textContent, /Signature pages/);
});

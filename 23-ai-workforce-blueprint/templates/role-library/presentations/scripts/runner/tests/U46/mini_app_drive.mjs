// U46 test helper: drive the real mini app page against the real worker with
// one scripted answer plan, then hand back the worker's assembled intake
// record for those answers.
//   node mini_app_drive.mjs <plan.json> <out.json>
import { readFileSync, writeFileSync } from "node:fs";
import {
  QUESTIONS_JSON, bootPage, loadWorker, until, findIn, hasClass,
} from "../U22/page_harness.mjs";

const { R2Shim, WorkerHarness, worker } = await loadWorker();
const plan = JSON.parse(readFileSync(process.argv[2], "utf8"));
const outPath = process.argv[3];

const env = { STORE: new R2Shim(), INTAKE_ADMIN_TOKEN: "admin-tok" };
const h = new WorkerHarness(worker, env);
const mint = await h.handle("POST", "/api/sessions", {
  token: "admin-tok",
  body: {
    run_id: "run-u46-test", box_id: "box-u46",
    company_id: "company-u46", installation_id: "install-u46",
    presentation_id: "presentation-u46",
    questions_payload: QUESTIONS_JSON,
  },
});
if (mint.status !== 201) throw new Error("mint failed: " + JSON.stringify(mint.body));
const p = bootPage({ token: mint.body.token, h, helpers: null });

const promptEl = () => findIn(p.stage, (e) => e.tagName === "H1" && hasClass(e, "prompt"));
for (let i = 0; i < 100; i++) {
  await until(() => p.isPlan() || p.sandbox.document.getElementById("sessionStatus") || promptEl(), "a screen");
  if (p.isPlan() || p.sandbox.document.getElementById("sessionStatus")) break;
  const q = p.curQ();
  if (!q) throw new Error("unrecognized prompt: " + promptEl().innerHTML);
  const act = plan[q.id] || {};
  if (act.pick) {
    for (const pick of [].concat(act.pick)) {
      const b = p.optBtn(pick);
      if (!b) throw new Error("option '" + pick + "' not on " + q.id + ": " + p.txt().slice(0, 300));
      b.click();
    }
  }
  if (act.box !== undefined) {
    const inp = findIn(p.stage, (e) => e.tagName === "INPUT" && e.getAttribute("type") === "text");
    if (!inp) throw new Error("no box input on " + q.id + ": " + p.txt().slice(0, 300));
    inp.value = act.box; inp.oninput();
  }
  if (act.type !== undefined) p.typeInto(act.type);
  const btn = p.primaryBtn();
  if (!btn) throw new Error("no primary button on " + q.id);
  if (btn.disabled) throw new Error("primary disabled on " + q.id + ": " + p.txt().slice(0, 300));
  btn.click();
  await until(() => p.curQ() !== q || p.isPlan()
    || p.sandbox.document.getElementById("sessionStatus")
    || findIn(p.stage, (e) => hasClass(e, "err")), "advance past " + q.id);
  const err = findIn(p.stage, (e) => hasClass(e, "err"));
  if (err) throw new Error("page error at " + q.id + ": " + err.textContent);
}
if (!p.isPlan()) throw new Error("did not reach the plan screen");
/* A plan-screen answer the plan names (the title, the method name for an
   offer deck): open its line, type, and save, exactly as a person would. */
if (plan.title && plan.title.type !== undefined) {
  const titleRow = findIn(p.stage, (e) => hasClass(e, "plan-row") && e.textContent.includes("Title:"));
  if (!titleRow || titleRow.getAttribute("role") !== "button") throw new Error("title line is not tappable on the plan: " + p.txt().slice(0, 300));
  titleRow.click();
  await until(() => promptEl() && promptEl().innerHTML.includes("title of your talk"), "title editor");
  p.typeInto(plan.title.type);
  findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary")).click();
  await until(() => p.isPlan(), "plan again");
}
if (plan.named_methodology && plan.named_methodology.type !== undefined) {
  const nameRow = findIn(p.stage, (e) => hasClass(e, "plan-row") && e.textContent.includes("What you teach:"));
  if (!nameRow || nameRow.getAttribute("role") !== "button") throw new Error("method name line is not tappable on the plan: " + p.txt().slice(0, 300));
  nameRow.click();
  await until(() => promptEl() && promptEl().innerHTML.includes("call the way you teach"), "name editor");
  p.typeInto(plan.named_methodology.type);
  findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary")).click();
  await until(() => p.isPlan(), "plan again");
}
const go = findIn(p.stage, (e) => e.tagName === "BUTTON" && hasClass(e, "primary")
  && e.textContent.includes("BUILD IT"));
if (!go) throw new Error("no BUILD IT button: " + p.txt().slice(0, 300));
go.click();
await until(() => p.sandbox.document.getElementById("sessionStatus"), "completion screen");

const qs = new URLSearchParams({
  id: mint.body.intake_session_id,
  company_id: mint.body.company_id,
  installation_id: mint.body.installation_id,
  presentation_id: mint.body.presentation_id,
  run_id: mint.body.run_id,
});
const res = await h.handle("GET", "/api/intake?" + qs.toString(), { token: "admin-tok" });
if (res.status !== 200) throw new Error("intake fetch failed: " + JSON.stringify(res.body));
writeFileSync(outPath, JSON.stringify({
  intake: res.body.intake,
  session: {
    intake_session_id: mint.body.intake_session_id,
    company_id: mint.body.company_id,
    installation_id: mint.body.installation_id,
    presentation_id: mint.body.presentation_id,
    run_id: mint.body.run_id,
  },
}, null, 2), "utf8");

// Presentation intake mini-app — Cloudflare Worker (API + UI via Static Assets).
//
// Single-Worker deployment. It serves the branded UI (Static Assets from
// ./public) for non-/api paths AND the API (/api/*, /healthz). Storage is
// R2-backed (env.STORE) — D1 was never provisionable with the available API
// token's scopes (FABLE-TRUTH §3), so this R2 build is what runs in production.
//
// PRES-024 RECONCILIATION (this revision): the session store keeps the R2
// layout (one JSON object per grant under sessions/<token>.json) but separates
// the two roles the pre-PRES-024 code collapsed:
//
//   identity — a stable session_id carried on every grant object of the same
//     intake; answers live in one session-scoped stream object
//     answers/<session_id>.json, NOT per token, so a renewal keeps every prior
//     answer with no migration;
//   grant    — token + expires_at, renewable and revocable. Renewal mints a
//     new token bound to the SAME session_id / company / presentation run,
//     revokes the previous token (its object flips status='renewed' and the
//     token lands in revoked_tokens/), preserves questions schema + answers +
//     revision, and resumes at the exact first unmet active question. Expiry
//     of a token never erases the session's data.
//
// Endpoints:
//   GET  /healthz                                 -> liveness
//   POST /api/sessions                            -> mint a run session   (box auth)
//   GET  /api/sessions/:token                     -> payload + progress    (capability)
//   POST /api/sessions/:token/answers             -> record ONE answer   (capability)
//   GET  /api/sessions/:token/answers?since=      -> poll new answers    (capability)
//   POST /api/sessions/:token/complete            -> mark complete + enqueue the
//                                                    completion outbox     (capability)
//   GET  /api/sessions/:token/outbox              -> outbox status        (capability)
//   POST /api/intake                              -> store finished intake JSON (box auth)
//   GET  /api/intake?id=<session>                 -> fetch stored intake (box auth;
//                                                    the fetch IS the worker-accepted
//                                                    signal for the outbox)
//   GET  /api/intake/list?cursor=&limit=          -> paginated pending index (box auth)
//   POST /api/dept-start                          -> trigger presentation dept (box auth)
//   GET  /d/<token>                               -> the decision page  (U25; link = capability)
//   POST /d/<token>                               -> one form-post answer (first answer wins)
//   POST /api/decisions                           -> publish a decision shape + pictures (box auth)
//   GET  /api/decisions/<token>                   -> the box reads the answer back (box auth)
//   POST /api/decisions/<token>/answer            -> the same answer as JSON
//   POST /api/progress                            -> push the run's bars for the progress page (box auth)
//   GET  /s/<token>                               -> interview page; after Submit, the progress page
//   GET  /api/sessions/<token>/progress           -> the progress page's live refresh (JSON)
//   POST /api/sessions/<token>/helpers            -> the box shows on-file answers, ready flags,
//                                                    drafts and the cost guess on the open interview (U45; box auth)
//   GET  /api/sessions/<token>/helpers            -> the interview page reads them (capability)
//   POST /api/sessions/<token>/look               -> the box saves the look state and landed sample names (U24; box auth)
//   GET  /api/sessions/<token>/look               -> the look screen's live read (U24; capability, examples when the box is away)
//   POST /api/sessions/<token>/look/more          -> "Show me 3 more", at most twice (U24; capability)
//   GET  /api/sessions/<token>/look/state         -> the box reads how many sets the person asked for (U24; box auth)
//   POST /api/sessions/<token>/look/picture       -> the box uploads one finished sample picture (U24; box auth)
//   GET  /api/sessions/<token>/look/picture       -> the look screen reads one sample picture (U24; capability)
//
// PRES-005: the hosted UI is the canonical capability-token session UI. It
// never mints identity client-side, never POSTs /api/intake itself, and never
// sees the admin token. Completion assembles the validated intake SERVER-SIDE
// from the answers the server already validated (ordering + value shape at
// POST /answers time) into a durable completion outbox (outboxes/<token>.json,
// status queued) plus the intakes/<session>.json record the box bridge
// discovers via /api/intake/list. When the bridge fetches the intake, the
// outbox flips to worker_accepted — the only "accepted" the UI may show. A
// download from the UI is a backup labeled NOT SUBMITTED; download/deferred
// never renders as started/success.
//
// PRES-023 (session authority): mint/answer/complete are serialized through
// src/authority.js — per-session records with monotonic revisions written
// under R2 conditional writes (etag CAS), an idempotency key on answers and
// completes, a per-run active-session pointer (one open session per run), a
// completion outbox written by the same CAS winner that flips the status, and
// a paginated scoped pending-submission index (cursor + claim/lease + ack,
// bounded parallel metadata — no shared mutable queue JSON, no full-history
// rescan, no serial fetch of every object).
//
// Bindings: STORE (R2 bucket). Secret: INTAKE_ADMIN_TOKEN (box auth),
// INTAKE_BOX_TOKENS (PD-086: optional JSON map installation id -> SHA-256 of a
// per-installation token; such a token is scoped to its own installation and
// may not mint, renew, list or fetch for another tenant),
// COMMAND_CENTER_URL (CC board base URL), CC_HANDOFF_SECRET (PRES-007: scoped
// server-only HMAC over the ingest handoff body — no INTAKE_ADMIN_TOKEN
// fallback), CC_DEPT_START_TOKEN (optional bearer; no admin-token fallback).

import { singleQuestionPayload } from "../../schema/intake_fields.js";
import {
  randomToken, randomSessionId, sixDigitCode, nowSeconds, expiryFrom, isValidTokenShape,
  isValidSessionIdShape,
  validateQuestionsPayload, checkAnswerOrder, validateAnswerValue,
  answersSince, progress, jsonResponse, errorResponse, isQuestionActive,
  firstUnmetQuestionId,
  DEFAULT_TTL_DAYS,
} from "./lib.js";
import {
  opaqueIdError, mintRunId, mintIntakeSessionId, questionSchemaFingerprint,
} from "./tenant.js";
import {
  sessionKey, intakeIndexKey,
  newSessionRecord, loadSession, claimRunActiveSlot,
  idempotentOnce, answersValueMap, answersIdList,
  loadAnswersRecord, applyAnswerCAS, emptyAnswersRecord,
  appendOutboxEvent,
  indexIntakeRow, listPendingIntakes, claimIndexRow, ackIndexRow,
  casUpdate,
} from "./authority.js";
// U25: the one error message file (U40). The path climbs out of this linked
// tree (PRES/ paths are links into department-groups/creative-media/) back to
// the real scripts/runner/messages.json, so the pages show the same words.
import MESSAGE_FILE from "../../../../../../../../../../templates/role-library/presentations/scripts/runner/messages.json" with { type: "json" };
// U47 (R58): the new question set, used for a new session once the go-live
// switch INTAKE_NEW_SESSION_SET is "new". Sessions already saved keep the
// questions_json they were saved with, so an old-set session finishes on it.
import NEW_SESSION_QUESTIONS from "../../pages/questions.json" with { type: "json" };

const SESSION_PREFIX = "sessions/";
const INTAKE_PREFIX = "intakes/";
const RUN_PREFIX = "runs/";
const OUTBOX_PREFIX = "outboxes/";
const REVOKED_PREFIX = "revoked_tokens/";
const CORRECTIONS_PREFIX = "corrections/";
const DELIVERIES_PREFIX = "retry_deliveries/";

export default {
  async fetch(request, env, ctx) {
    try { return await route(request, env); } catch (err) { return errorResponse("internal error", 500); }
  },
};

async function route(request, env) {
  const url = new URL(request.url);
  const parts = url.pathname.split("/").filter(Boolean);
  const method = request.method.toUpperCase();
  if (method === "GET" && url.pathname === "/healthz") return jsonResponse({ status: "ok", service: "presentation-intake", ttl_days: DEFAULT_TTL_DAYS });
  // U25: the decision page (/d/<token>) and, after Submit, the progress page at
  // the same session link (/s/<token>).
  if (parts[0] === "d" && parts.length === 2 && method === "GET") return decisionPage(env, parts[1]);
  if (parts[0] === "d" && parts.length === 2 && method === "POST") return decisionAnswerForm(request, env, parts[1]);
  if (parts[0] === "s" && parts.length === 2 && method === "GET" && isValidTokenShape(parts[1])) {
    const progress = await progressPage(env, parts[1]);
    if (progress) return progress;
    const interview = await lookInterviewPage(env, request, parts[1]);
    if (interview) return interview;
  }
  // Non-API paths: delegate to the Static Assets layer (SPA fallback serves
  // index.html for / and /s/<token>).
  if (parts[0] !== "api") {
    if (method === "GET" && parts.length === 0) {
      const t = url.searchParams.get("t") || "";
      if (isValidTokenShape(t)) {
        const interview = await lookInterviewPage(env, request, t);
        if (interview) return interview;
      }
    }
    if (env.ASSETS) return env.ASSETS.fetch(request);
    return errorResponse("not found", 404);
  }
  if (parts[1] === "decisions") return routeDecisions(request, env, parts, method);
  if (parts[1] === "progress" && method === "POST") return postProgress(request, env);
  if (parts[1] === "intake" && method === "POST") return storeIntake(request, env);
  if (parts[1] === "intake" && method === "GET" && parts[2] === "list") return listIntakes(request, env);
  if (parts[1] === "intake" && method === "GET") return fetchIntake(request, env);
  if (parts[1] === "dept-start" && method === "POST") return triggerDeptStart(request, env);
  if (parts[1] === "sessions" && parts[2] === "renew" && method === "POST") return renewSession(request, env);
  if (parts[1] === "admin" && parts[2] === "retry-link" && method === "POST") return postRetryDelivery(request, env);
  if (parts[1] === "sessions") return routeSessions(request, env, parts, method, url);
  return errorResponse("not found", 404);
}

// ---- session API (same contract as the repo intake-miniapp) -----------------
// parts includes the leading "api" segment (["api","sessions",...]).

async function routeSessions(request, env, parts, method, url) {
  if (parts.length === 2 && method === "POST") return mintSession(request, env);
  const token = parts[2];
  if (!token || !isValidTokenShape(token)) return errorResponse("bad token", 400);
  if (parts.length === 3 && method === "GET") return getSession(env, token);
  if (parts.length === 4 && parts[3] === "answers" && method === "POST") return postAnswer(request, env, token);
  if (parts.length === 4 && parts[3] === "answers" && method === "GET") return pollAnswers(request, env, token);
  if (parts.length === 4 && parts[3] === "complete" && method === "POST") return completeSession(request, env, token);
  if (parts.length === 4 && parts[3] === "outbox" && method === "GET") return outboxStatus(env, token);
  if (parts.length === 4 && parts[3] === "review" && method === "GET") return reviewAnswers(request, env, token);
  if (parts.length === 4 && parts[3] === "corrections" && method === "POST") return postCorrection(request, env, token);
  if (parts.length === 4 && parts[3] === "progress" && method === "GET") return sessionProgress(env, token);
  if (parts.length === 4 && parts[3] === "helpers" && method === "POST") return postHelpers(request, env, token);
  if (parts.length === 4 && parts[3] === "helpers" && method === "GET") return getHelpers(request, env, token);
  if (parts.length === 4 && parts[3] === "look" && method === "GET") return getLookView(request, env, token);
  if (parts.length === 4 && parts[3] === "look" && method === "POST") return postLookState(request, env, token);
  if (parts.length === 5 && parts[3] === "look" && parts[4] === "state" && method === "GET") return getLookStateForBox(request, env, token);
  if (parts.length === 5 && parts[3] === "look" && parts[4] === "more" && method === "POST") return postLookMore(request, env, token);
  if (parts.length === 5 && parts[3] === "look" && parts[4] === "picture" && method === "POST") return postLookPicture(request, env, token);
  if (parts.length === 5 && parts[3] === "look" && parts[4] === "picture" && method === "GET") return getLookPicture(request, env, token, url);
  return errorResponse("not found", 404);
}

function tenantErrorResponse(errors) {
  return jsonResponse({ status: "error", error: "tenant identity invalid", details: errors }, 400);
}

/** U47 (R58): pages/questions.json when the go-live switch is "new"; null otherwise. */
function newSessionQuestions(env) {
  return env && String(env.INTAKE_NEW_SESSION_SET || "").trim().toLowerCase() === "new" ? NEW_SESSION_QUESTIONS : null;
}

/** The engine word stamped on the payload by the box builder ("old"/"new"), else null. */
function sessionEngineWord(payload) {
  return payload && typeof payload.engine === "string" && payload.engine ? payload.engine : null;
}

/** M8: on the new engine the time question is never asked, so a "new" set
 * carries no time_to_result row (the same omission the box builder makes). */
function withoutTimeResultRow(payload) {
  return { ...payload, questions: (payload.questions || []).filter((q) => q.id !== "time_to_result") };
}

/**
 * PRES-023 mint: the per-run active-session pointer is claimed under CAS
 * (create-if-not-exists semantics). Of N simultaneous mints for one run,
 * exactly one caller wins the pointer and creates a session; the losers read
 * the winner's pointer and replay its token — one active session, every
 * caller answered, deterministic. A pointer naming a dead session (expired/
 * complete/missing) is replaced by a fresh CAS winner (its session is
 * expired first), never by a read-modify-write race.
 */
async function mintSession(request, env) {
  if (!env.INTAKE_ADMIN_TOKEN && !env.INTAKE_BOX_TOKENS) return errorResponse("server not configured", 503);
  const auth = await authenticate(request, env);
  if (!auth) return errorResponse("unauthorized", 401);
  let body; try { body = await request.json(); } catch { return errorResponse("invalid JSON body", 400); }
  const mintScopeErr = boxScopeError(auth, body && body.company_id, body && body.installation_id);
  if (mintScopeErr) return errorResponse(mintScopeErr, 403);

  // PRES-009: durable tenant identity REQUIRED. The caller's run_id is
  // display-only; the storage run key is the minted opaque id. R2 run indexes
  // are keyed by the composite tenant tuple, never the human name.
  const companyErr = opaqueIdError("company_id", body.company_id);
  if (companyErr) return tenantErrorResponse([companyErr]);
  const installErr = opaqueIdError("installation_id", body.installation_id);
  if (installErr) return tenantErrorResponse([installErr]);
  const presErr = opaqueIdError("presentation_id", body.presentation_id);
  if (presErr) return tenantErrorResponse([presErr]);

  // R58 go-live switch: with INTAKE_NEW_SESSION_SET "new" every new session
  // gets pages/questions.json; while it is "old" (or unset) a new session gets
  // the caller's questions payload, exactly as the old worker did.
  // M8: a set built here from the imported questions carries the "new" word
  // (the file itself has none), and any "new" set is stored without the
  // time_to_result row, so what is stored is exactly what the page is handed.
  const imported = newSessionQuestions(env);
  let payload = imported ? { ...imported, engine: "new" } : body.questions_payload;
  if (sessionEngineWord(payload) === "new") payload = withoutTimeResultRow(payload);
  const check = validateQuestionsPayload(payload);
  if (!check.ok) return errorResponse("questions_payload invalid: " + check.error, 400);

  const created = nowSeconds();
  const companyId = body.company_id;
  const installationId = body.installation_id;
  const presentationId = body.presentation_id;

  // PRES-009: run indexes live under the tenant tuple; the DISPLAY run name
  // is the last segment (validated opaque-safe) so reuse resolves within the
  // tuple and two companies never share an index file. The minted run id is
  // per-mint and never the reuse key.
  const displayName = String(body.run_id || "").slice(0, 200) || "run";
  const schemaFp = questionSchemaFingerprint(payload);
  const runId = await sha256Hex(JSON.stringify([companyId, installationId, presentationId, displayName, schemaFp]));
  // Replay an existing live open session if the pointer names one.
  const bucket = env.STORE;
  const pointer = await bucket.get(runActivePointerKey(runId));
  if (pointer) {
    let ptr; try { ptr = JSON.parse(await pointer.text()); } catch { ptr = null; }
    if (ptr && ptr.token && Number(ptr.expires_at) > created && ptr.status === "open") {
      const ex = await loadSession(bucket, ptr.token);
      if (ex && ex.value && ex.value.status === "open" && Number(ex.value.expires_at) > created) {
        return jsonResponse({ status: "exists", token: ptr.token, capability_url: capabilityUrl(request, ptr.token), reused: true, dual_set_page: true });
      }
    }
  }

  const newToken = randomToken();
  const sessionId = randomSessionId();
  const ttlDays = Number.isFinite(body.ttl_days) ? body.ttl_days : DEFAULT_TTL_DAYS;
  const expires = expiryFrom(created, ttlDays);
  const confirmCode = body.want_confirm_code ? sixDigitCode() : null;
  const session = newSessionRecord({
    token: newToken, run_id: mintRunId(), box_id: String(body.box_id || ""), question_set: payload.question_set,
    questions_json: JSON.stringify(payload), confirm_code: confirmCode,
    created, expires,
  });

  Object.assign(session, { session_id: sessionId, recipient_chat_id: strOrNull(body.recipient_chat_id), run_slot_id: runId, company_id: companyId, installation_id: installationId, presentation_id: presentationId, display_run_id: displayName, intake_session_id: mintIntakeSessionId(), schema_fp: schemaFp });

  // Publish an immutable candidate before claiming so concurrent callers can
  // always read the winner. Unselected candidates never become active.
  const pub = await bucket.put(sessionKey(newToken), JSON.stringify(session), { onlyIf: { etagDoesNotMatch: "*" } });
  if (!pub) return errorResponse("session publication failed — retry", 503);
  const claimed = await claimRunActiveSlot(bucket, runId, newToken, expires);
  if (!claimed) return errorResponse("session slot busy — retry", 503);
  if (claimed.value && claimed.value.token !== newToken) {
    await bucket.delete(sessionKey(newToken));
    return jsonResponse({ status: "exists", token: claimed.value.token, capability_url: capabilityUrl(request, claimed.value.token), reused: true, dual_set_page: true });
  }
  await saveRunIndex(env, session.run_id, [{ token: newToken, session_id: sessionId, status: "open", expires_at: expires }]);
  // dual_set_page: the mint answer's word about the served page (R58 gate).
  // This build serves the dual-set page from ../pages (and public/ is pinned
  // byte-identical to it), which shows both question sets on either switch
  // value. The bridge hands out a link for the new set only on this word; an
  // old worker's answer lacks it, so the bridge falls back to chat instead.
  return jsonResponse({ status: "created", token: newToken, session_id: sessionId, capability_url: capabilityUrl(request, newToken), confirm_code: confirmCode, expires_at: expires, run_id: session.run_id, intake_session_id: session.intake_session_id, company_id: companyId, installation_id: installationId, presentation_id: presentationId, dual_set_page: true }, 201);
}

function runActivePointerKey(runId) {
  // Local alias so this file never hardcodes the authority's key scheme twice.
  return "runs/" + String(runId).replace(/[^A-Za-z0-9._-]/g, "") + ".active.json";
}

async function expirePreviousSession(bucket, token) {
  await casUpdate(bucket, sessionKey(token), (cur) => {
    if (!cur || cur.status !== "open") return null;
    return { ...cur, status: "expired", revision: (cur.revision || 0) + 1 };
  });
}

// ---- renew (PRES-024) ---------------------------------------------------------

/**
 * POST /api/sessions/renew (box auth) — same contract as the D1 workers: a
 * NEW expiring token bound to the SAME stable session id / company /
 * presentation run; previous tokens revoked (410 on reuse); questions schema +
 * answers + revision preserved; resumes at the exact first unmet active
 * question. Wrong company -> 403. Complete -> 409.
 */
async function renewSession(request, env) {
  if (!env.INTAKE_ADMIN_TOKEN && !env.INTAKE_BOX_TOKENS) return errorResponse("server not configured", 503);
  const auth = await authenticate(request, env);
  if (!auth) return errorResponse("unauthorized", 401);
  let body; try { body = await request.json(); } catch { return errorResponse("invalid JSON body", 400); }
  const sessionId = typeof body.session_id === "string" ? body.session_id : "";
  const runId = typeof body.run_id === "string" ? body.run_id : "";
  if (!sessionId && !runId) return errorResponse("session_id or run_id required", 400);
  if (sessionId && !isValidSessionIdShape(sessionId)) return errorResponse("bad session_id", 400);

  const latest = await latestGrantFor(env, sessionId, runId);
  if (!latest) return errorResponse("session not found", 404);
  const renewScopeErr = boxScopeError(auth, latest.company_id, latest.installation_id);
  if (renewScopeErr) return errorResponse(renewScopeErr, 403);
  const sid = latest.session_id || latest.token;
  if (runId && latest.run_id !== runId) return errorResponse("session/run mismatch", 409);
  const now = nowSeconds();

  const boundCompany = latest.company_id || "";
  const presentedCompany = strOrNull(body.company_id);
  if (boundCompany && presentedCompany !== boundCompany) {
    return errorResponse("company mismatch", 403);
  }
  if (latest.status === "complete") return errorResponse("session already complete", 409);

  const newToken = randomToken();
  const ttlDays = Number.isFinite(body.ttl_days) ? body.ttl_days : DEFAULT_TTL_DAYS;
  const expires = expiryFrom(now, ttlDays);
  const revisionAfter = (Number(latest.revision) || 0) + 1;

  // Revoke every still-open grant of this session, then write the fresh grant.
  const openGrants = await openGrantsFor(env, sid, latest);
  const revocations = [];
  for (const g of openGrants) {
    const obj = (await loadSession(env.STORE, g.token))?.value;
    if (!obj || obj.status !== "open") continue;
    obj.status = "renewed";
    await saveSession(env, obj);
    revocations.push(storePutJson(env, REVOKED_PREFIX + g.token + ".json", {
      token: g.token, session_id: sid, revoked_at: now, reason: "renewed",
    }));
  }
  await Promise.all(revocations);

  const fresh = {
    ...latest,
    token: newToken, session_id: sid, run_id: latest.run_id, box_id: latest.box_id,
    company_id: latest.company_id, recipient_chat_id: latest.recipient_chat_id,
    question_set: latest.question_set, questions_json: latest.questions_json,
    confirm_code: null, status: "open", revision: (Number(latest.revision) || 0) + 1,
    invalidated_at: null, invalidated_reason: null,
    created_at: now, expires_at: expires, completed_at: null,
  };
  await saveSession(env, fresh);
  if (fresh.run_slot_id) await casUpdate(env.STORE, runActivePointerKey(fresh.run_slot_id), cur => cur && cur.token === latest.token ? { token: newToken, expires_at: expires, status: "open" } : null);
  await refreshRunIndexFor(env, latest.run_id);

  const answeredRows = await loadAnswers(env, sid);
  const answeredIds = answeredRows.map((r) => r.question_id);
  const answeredValues = {}; for (const r of answeredRows) answeredValues[r.question_id] = r.value;
  let payload; try { payload = JSON.parse(latest.questions_json); } catch { return errorResponse("corrupt session payload", 500); }
  const resumeId = firstUnmetQuestionId(payload, answeredIds, answeredValues);
  return jsonResponse({
    status: "renewed",
    token: newToken,
    session_id: sid,
    run_id: latest.run_id,
    revision: (Number(latest.revision) || 0) + 1,
    capability_url: capabilityUrl(request, newToken),
    resume_question_id: resumeId,
    answered_count: answeredIds.length,
    expires_at: expires,
  }, 201);
}

async function getSession(env, token) {
  const row = await loadOpenSession(env, token); if (row.error) return row.error;
  const { session, payload } = row;
  const answersRec = await loadAnswersRecord(env.STORE, session.session_id || token);
  const answeredIds = answersIdList(answersRec.value);
  const answeredValues = answersValueMap(answersRec.value);
  // M8: hand the stored engine word to the page (absent stays absent, and the
  // page then behaves as old, as today); a "new" session handed out before
  // this fix may still store the time row, so drop it here too.
  const engine = sessionEngineWord(payload);
  const handed = engine === "new" ? withoutTimeResultRow(payload) : payload;
  return jsonResponse({ status: session.status, run_id: session.run_id, company_id: session.company_id, installation_id: session.installation_id, presentation_id: session.presentation_id, intake_session_id: session.intake_session_id, question_set: session.question_set, ...(engine ? { engine } : {}), questions: handed.questions, progress: progress(handed, answeredIds, answeredValues), answered: answeredIds, requires_confirm_code: !!session.confirm_code, expires_at: session.expires_at });
}

/**
 * PRES-023 answer: idempotency key + CAS. The decide() closure runs against
 * the FRESH answers record on every CAS retry, so two concurrent tabs each
 * get a deterministic verdict (accepted / rejected-with-expected) and no
 * accepted answer is lost. A replayed idempotency key returns the recorded
 * result verbatim — never re-validated against a later state.
 */
async function postAnswer(request, env, token) {
  const row = await loadOpenSession(env, token); if (row.error) return row.error;
  const { session, payload } = row;
  if (session.status === "complete") return errorResponse("session already complete", 409);
  let body; try { body = await request.json(); } catch { return errorResponse("invalid JSON body", 400); }
  if (session.confirm_code) { const supplied = String(body.confirm_code || ""); if (!timingSafeEqual(supplied, session.confirm_code)) return errorResponse("confirmation code required or incorrect", 401); }
  const questionId = body.question_id;
  const bucket = env.STORE;

  const memoKey = body.idempotency_key || body.idempotencyKey || null;
  if (memoKey) {
    // Read-only probe (null maker): never writes a placeholder — a placeholder
    // would shadow the winner's recorded result, and a replay would then fall
    // through to decide() AFTER the accepted write and wrongly return 409.
    const memo = await idempotentOnce(bucket, token, memoKey, () => null);
    if (memo && memo.replayed && memo.record) return jsonResponse(memo.record.body, memo.record.status || 200);
  }

  const decide = (record) => {
    const answeredRows = (record && record.answers) || [];
    const answeredIds = answeredRows.map((r) => r.question_id);
    const answeredValues = {}; for (const r of answeredRows) answeredValues[r.question_id] = r.value;
    const order = checkAnswerOrder(payload, answeredIds, questionId, answeredValues);
    if (!order.ok) return { accepted: false, order };
    const val = validateAnswerValue(order.question, body.value);
    if (!val.ok) return { accepted: false, val };
    const created = nowSeconds();
    const existing = answeredRows.find((r) => r.question_id === questionId);
    const nextRows = existing
      ? answeredRows.map((r) => (r.question_id === questionId ? { ...r, value: val.value, created_at: created } : r))
      : [...answeredRows, { id: answeredRows.length ? answeredRows[answeredRows.length - 1].id + 1 : 1, token, question_id: questionId, value: val.value, created_at: created }];
    const nowAnswered = answeredIds.includes(questionId) ? answeredIds : [...answeredIds, questionId];
    return {
      accepted: true,
      answers: nextRows,
      responseBody: { status: "accepted", question_id: questionId, value: val.value, revision: (record.revision || 0) + 1, progress: progress(payload, nowAnswered, answeredValues) },
    };
  };

  const res = await applyAnswerCAS(bucket, session.session_id || token, decide);
  if (!res) return errorResponse("answer conflict — retry", 503);

  if (!res.unchanged) {
    // Reconstruct the accepted body from the persisted record (revision is
    // the record's own, not a stale compute).
    const answersRec = res.value;
    const answeredRows = answersRec.answers;
    const answeredIds = answeredRows.map((r) => r.question_id);
    const answeredValues = {}; for (const r of answeredRows) answeredValues[r.question_id] = r.value;
    const acceptedBody = {
      status: "accepted", question_id: questionId,
      value: (answeredRows.find((r) => r.question_id === questionId) || {}).value,
      revision: answersRec.revision,
      progress: progress(payload, answeredIds, answeredValues),
    };
    if (memoKey) {
      await idempotentOnce(bucket, token, memoKey, () => ({ body: acceptedBody, status: 200 }));
    }
    return jsonResponse(acceptedBody);
  }

  // No write happened: replay the deterministic rejection from the fresh state.
  // res.value is null when no answers record exists yet (first-ever answer was
  // rejected) — treat that as the empty record, never a crash.
  const answersRec = res.value || emptyAnswersRecord();
  const answeredRows = (answersRec.answers) || [];
  const answeredIds = answeredRows.map((r) => r.question_id);
  const answeredValues = {}; for (const r of answeredRows) answeredValues[r.question_id] = r.value;
  const order = checkAnswerOrder(payload, answeredIds, questionId, answeredValues);
  if (!order.ok) return jsonResponse({ status: "rejected", error: order.error, expected: order.question || null }, 409);
  const val = validateAnswerValue(order.question, body.value);
  if (!val.ok) return jsonResponse({ status: "rejected", error: val.error, question_id: questionId }, 422);
  return jsonResponse({ status: "rejected", error: "conflict", question_id: questionId }, 409);
}

async function pollAnswers(request, env, token) {
  const row = await loadOpenSession(env, token, true); if (row.error) return row.error;
  const { session, payload } = row;
  // PD-106: a session minted with a confirmation code guards its reads too.
  const codeErr = confirmCodeError(request, session); if (codeErr) return codeErr;
  const sid = session.session_id || token;
  const since = Number(new URL(request.url).searchParams.get("since") || 0);
  const answersRec = await loadAnswersRecord(env.STORE, session.session_id || token);
  const rows = (answersRec.value && answersRec.value.answers) || [];
  const fresh = answersSince(rows, since);
  const answeredIds = rows.map((r) => r.question_id);
  const answeredValues = {}; for (const r of rows) answeredValues[r.question_id] = r.value;
  return jsonResponse({ status: "ok", session_id: sid, revision: session.revision, session_status: session.status, cursor: rows.length ? Number(rows[rows.length - 1].id) : since, answers: fresh.map((r) => ({ id: Number(r.id), question_id: r.question_id, value: r.value, created_at: Number(r.created_at) })), progress: progress(payload, answeredIds, answeredValues) });
}

/**
 * POST /api/sessions/:token/complete — PRES-005 transactional completion,
 * PRES-023 serialized. CAS-serialized status flip with a monotonic revision;
 * idempotent (Idempotency-Key header or body key) — re-POST returns the same
 * durable outbox (never a second intake). The durable completion outbox is
 * appended by the SAME CAS winner that flips the status, deduped by revision
 * and idempotency key, so two tabs / retries / recovery converge on exactly
 * one event and one final revision. When required answers are still missing
 * the session stays open and NOTHING is queued (409 with the missing ids) —
 * zero false start.
 */
async function completeSession(request, env, token) {
  const row = await loadOpenSession(env, token, true); if (row.error) return row.error;
  const { session, payload } = row;
  const bucket = env.STORE;
  let body = {};
  try { body = await request.json(); } catch { body = {}; }
  const memoKey = request.headers.get("idempotency-key") || body.idempotency_key || body.idempotencyKey || null;

  // Read-only probe (null maker) — never a placeholder write (see postAnswer).
  const memo = memoKey ? await idempotentOnce(bucket, token, "complete-" + memoKey, () => null) : null;
  if (memo && memo.replayed && memo.record) return jsonResponse(memo.record.body, memo.record.status || 200);

  const existingOutbox = await loadOutbox(env, token);

  // Answers snapshot for gate + progress (read-only here; answers are closed
  // after completion by the status check in postAnswer).
  const answersRec = await loadAnswersRecord(bucket, session.session_id || token);
  const answeredRows = (answersRec.value && answersRec.value.answers) || [];
  const answeredIds = answeredRows.map((r) => r.question_id);
  const answeredValues = {}; for (const r of answeredRows) answeredValues[r.question_id] = r.value;
  const prog = progress(payload, answeredIds, answeredValues);
  const requiredUnanswered = payload.questions.filter((q) => {
    if (q.required === false) return false;
    if (answeredIds.includes(q.id)) return false;
    const active = isQuestionActive(q, answeredValues);
    if (active === false) return false;
    return q.block_gate !== false;
  }).map((q) => q.id);
  if (requiredUnanswered.length) {
    return jsonResponse({ status: "blocked", missing: requiredUnanswered, progress: prog,
      outbox: { status: existingOutbox ? existingOutbox.status : "none", job_ref: existingOutbox ? existingOutbox.job_ref : "" } }, 409);
  }

  if (session.status === "complete") {
    // Already complete: replay the durable outbox — never a second intake.
    const completeBody = { status: "complete", run_id: session.run_id, revision: session.revision, progress: prog,
      outbox: outboxStatusPayload(existingOutbox || { status: "none", job_ref: "" }) };
    if (memoKey && !memo) await idempotentOnce(bucket, token, "complete-" + memoKey, () => ({ body: completeBody, status: 200 }));
    return jsonResponse(completeBody);
  }

  // The flip + outbox append happen in ONE CAS winner chain: flip the session
  // under CAS; only the winner enqueues the intake and writes the durable
  // completion outbox (the intake record is written FIRST, the outbox key
  // LAST — a torn write can only ever leave "not yet queued", never "queued
  // without an intake to fetch").
  let flipped = null;
  const flipRes = await casUpdate(bucket, sessionKey(token), (cur) => {
    if (!cur) return null;
    if (cur.status === "complete") { flipped = "already"; return null; }
    if (cur.status !== "open") return null;
    return { ...cur, status: "complete", completed_at: nowSeconds(), revision: (cur.revision || 0) + 1 };
  });
  if (!flipRes) return errorResponse("completion conflict — retry", 503);

  let revision;
  if (flipRes.unchanged && flipped === "already") {
    const cur = (await loadSession(bucket, token)).value;
    revision = cur.revision;
  } else {
    revision = flipRes.value.revision;
    // PRES-005: assemble the validated intake SERVER-SIDE from the answers
    // the server already validated. The assembly carries its own fail-closed
    // gate (assembleValidatedIntake) so an ungrounded deck type NEVER queues —
    // the caller gets action_needed instead.
    const session_id = session.intake_session_id;
    const built = assembleValidatedIntake(payload, answeredRows, session);
    let outbox;
    if (built.error) {
      outbox = {
        token, session_id, run_id: session.run_id, question_set: session.question_set,
        status: "action_needed", job_ref: "",
        file_name: "intake-sess-" + token + ".json",
        error: built.error,
        enqueued_at: nowSeconds(), fetched_at: null,
      };
    } else {
      outbox = {
        token, session_id, run_id: session.run_id, question_set: session.question_set,
        status: "queued", job_ref: "job-" + token.slice(0, 8) + "-" + nowSeconds().toString(36),
        file_name: "intake-sess-" + token + ".json",
        intake: built.intake,
        enqueued_at: nowSeconds(), fetched_at: null,
      };
      // One durable transaction (single-key R2 write): the outbox record AND the
      // intake record the box bridge discovers. The outbox key is written LAST
      // so a torn write can only ever leave "not yet queued" — never "queued"
      // without an intake to fetch.
      await storePutJson(env, intakeKey(built.intake), {
        session_token: token, session_id: outbox.session_id, intake_session_id: outbox.session_id, company_id: session.company_id, installation_id: session.installation_id, presentation_id: session.presentation_id, run_id: session.run_id, file_name: outbox.file_name,
        intake: outbox.intake, stored_at: nowSeconds(),
      });
      // PRES-023: the enqueued intake lands on the paginated pending index the
      // box bridge discovers — same row shape POST /api/intake produces.
      await indexIntakeRow(scopedIndexBucket(env.STORE, session.company_id, session.installation_id), outbox.session_id, outbox.file_name, nowSeconds());
    }
    await saveOutbox(env, outbox);
    // PRES-023: the same winner ALSO appends the revisioned completion-outbox
    // event under the CAS authority (deduped by revision + idempotency key) —
    // the cross-session event log stays one-per-revision.
    await appendOutboxEvent(bucket, token, {
      revision, token, run_id: session.run_id,
      idempotency_key: memoKey || null,
      completed_at: flipRes.value.completed_at,
      progress: prog,
      job_ref: outbox.job_ref || "",
      outbox_status: outbox.status,
    });
    // Retire the run's active-session pointer (CAS-safe): the slot is free
    // for the next mint on this run. If the pointer was already replaced by a
    // concurrent flow, leave it — that flow owns it now.
    await casUpdate(bucket, runActivePointerKey(session.run_id), (cur) => {
      if (!cur || cur.token !== token) return null;
      return { ...cur, status: "complete" };
    });
  }

  const finalOutbox = (await loadOutbox(env, token)) || existingOutbox;
  if (session.run_slot_id) await casUpdate(bucket, runActivePointerKey(session.run_slot_id), cur =>
    cur && cur.token === token ? { ...cur, status: "complete" } : null);
  const completeBody = { status: "complete", run_id: session.run_id, revision, progress: prog,
    outbox: outboxStatusPayload(finalOutbox) };
  if (memoKey && !memo) await idempotentOnce(bucket, token, "complete-" + memoKey, () => ({ body: completeBody, status: 200 }));
  return jsonResponse(completeBody);
}

// ---- PRES-005 server-side validated intake assembly -------------------------
// The intake record is built HERE from the answers the SERVER validated
// (ordering + value shape enforced at POST /answers) — never from a client
// POST. storeOn routing mirrors interview-app/pages questions + the bank's
// storeTarget so the box-side intake_writer.py / bridge consume it unchanged.

const ANSWER_STORE_TARGETS = {
  presentation_type: "pre_presentation_capture.PRESENTATION_TYPE",
  offer_name: "deck_brief.OFFER_NAME",
  named_methodology: "deck_brief.NAMED_METHODOLOGY",
  transformation_promise: "deck_brief.TRANSFORMATION_PROMISE",
  time_to_result: "deck_brief.TIME_TO_RESULT",
  audience: "deck_brief.AUDIENCE",
  cta_action: "deck_brief.CTA_ACTION",
  brand_primary: "deck_brief.BRAND_PRIMARY",
  image_links: "deck_brief.IMAGE_LINKS",
  tone: "deck_brief.TONE",
  final_price: "deck_brief.FINAL_PRICE",
  speech_speed_preference: "intake.speech_speed_preference",
  want_sales_checkout: "pre_presentation_capture.WANT_SALES_CHECKOUT",
  want_vsl_page: "pre_presentation_capture.WANT_VSL_PAGE",
  run_mode: "pre_presentation_capture.RUN_MODE",
  client_notes: "deck_brief.CLIENT_NOTES",
};

// Item 13: six pre_presentation_capture fields are DERIVED here, never
// asked. The record stamps each one's provenance (source answer or
// constant + the rule) so no consumer mistakes a synthesized value for
// something the client said. A field the client actually answered (a
// question whose storeOn routes to it) is NOT listed: it carries its own
// answer. The same map, word for word, is stamped by the hosted page
// (pages/index.html) and the box-side writer (bridge/intake_writer.py).
const DERIVED_PRE_CAPTURE_PROVENANCE = {
  REPRESENTATION_MIX: { source: "audience", rule: "Derived from the audience answer: the stated audience stands as the representation mix. No separate representation-mix question is asked." },
  AUDIENCE_COMPOSITION_NOTE: { source: "audience", rule: "Derived from the audience answer, which doubles as the audience composition note. No separate composition question is asked." },
  GROUNDED_CONTENT: { source: "offer_name", rule: "Derived from the offer name answer, the grounded content anchor. No separate grounded-content question is asked." },
  VISUAL_MIX: { source: "constant", rule: "Fixed default 'mix'. No visual-mix question is asked." },
  DARK_OK: { source: "constant", rule: "Fixed default false (light design). No dark-mode question is asked." },
  HOOK_SEED: { source: "transformation_promise", rule: "Derived from the transformation promise answer, which seeds the hook. No separate hook question is asked." },
};

function derivedFieldProvenance(pre) {
  const out = {};
  for (const k of Object.keys(DERIVED_PRE_CAPTURE_PROVENANCE)) {
    if (pre && Object.prototype.hasOwnProperty.call(pre, k)) continue;
    out[k] = DERIVED_PRE_CAPTURE_PROVENANCE[k];
  }
  return out;
}

const DECK_TYPE_BY_PRESENTATION_TYPE = {
  from_scratch: { deck_type: "webinar", creation_mode: "from_scratch", presentation_mode: "general", audience_mode: "STANDARD" },
  content_personal: { deck_type: "webinar", creation_mode: "content_personal", presentation_mode: "one-person", audience_mode: "PERSONAL" },
  content_general: { deck_type: "webinar", creation_mode: "content_general", presentation_mode: "general", audience_mode: "GENERAL" },
  signature: { deck_type: "signature_presentation", creation_mode: "from_scratch", presentation_mode: "general", audience_mode: "STANDARD" },
};

/**
 * Assemble the dept-format intake from server-validated answers. FAIL-CLOSED:
 * a presentation_type answer that is missing or unrecognized returns
 * { error } and NOTHING is queued — the same grounding rule the box-side
 * intake_writer.py enforces, applied before the record ever leaves this
 * worker. Question prompts/labels come from the session's own questions
 * payload (the server-issued identity), never invented.
 */
export function assembleValidatedIntake(payload, answeredRows, session) {
  const brief = {};
  const pre = {};
  const intakeFlat = {};
  const answers = {};
  for (const r of answeredRows) {
    const qid = r.question_id;
    const q = (payload.questions || []).find((x) => x.id === qid);
    const storeOn = (q && (q.storeOn || ANSWER_STORE_TARGETS[qid])) || ANSWER_STORE_TARGETS[qid] || ("deck_brief." + qid.toUpperCase());
    const value = r.value;
    answers[qid] = value;
    const parts = String(storeOn).split(".");
    const section = parts.length > 1 ? parts[0] : "deck_brief";
    const key = parts.length > 1 ? parts[1] : qid.toUpperCase();
    if (section === "pre_presentation_capture") pre[key] = value;
    else if (section === "intake") intakeFlat[key] = value;
    else brief[key] = value;
  }

  const ptype = answers.presentation_type;
  const mapping = DECK_TYPE_BY_PRESENTATION_TYPE[ptype];
  if (!mapping) {
    return { error: "deck type not grounded: presentation_type answer " + JSON.stringify(ptype == null ? null : String(ptype)) + " is missing or unrecognized — nothing was queued. Ask the client to complete the type question and resend." };
  }

  // PD-082a: the client's own talk length goes to the record root as a
  // NUMBER (the page used to pin 20 for everyone). Omitted when the session
  // never asked it — never fabricated. recipient_name rides at the root too
  // (empty for non-personal decks, where the question is never asked).
  const talkMinutes = Number(answers.duration_min);
  const intake = {
    interview_confirmed: true,
    ...(String(answers.duration_min == null ? "" : answers.duration_min).trim() !== ""
      && Number.isFinite(talkMinutes) ? { target_talk_minutes: talkMinutes } : {}),
    recipient_name: answers.recipient_name == null ? "" : String(answers.recipient_name),
    created_at: new Date().toISOString(),
    source: "presentation-interview-app",
    intake_session_id: session.intake_session_id,
    company_id: session.company_id, installation_id: session.installation_id, presentation_id: session.presentation_id,
    run_id: session.run_id,
    question_set: session.question_set || "standard",
    presentation_type: ptype,
    ...mapping,
    pre_presentation_capture: {
      REPRESENTATION_MIX: brief.AUDIENCE ? "100% of the stated audience" : "",
      AUDIENCE_COMPOSITION_NOTE: brief.AUDIENCE || "",
      GROUNDED_CONTENT: brief.OFFER_NAME || "",
      VISUAL_MIX: "mix",
      DARK_OK: false,
      HOOK_SEED: brief.TRANSFORMATION_PROMISE || "",
      ...pre,
    },
    derived_field_provenance: derivedFieldProvenance(pre),
    deck_brief: brief,
    intake: intakeFlat,
    answers,
  };
  return { intake };
}

/**
 * GET /api/sessions/:token/outbox — capability-gated outbox status. The UI
 * polls this to show Queued vs Worker accepted vs Action needed. Status is
 * always real server state — never a client-side claim.
 */
async function outboxStatus(env, token) {
  const row = await loadOpenSession(env, token, true); if (row.error) return row.error;
  const outbox = await loadOutbox(env, token);
  if (!outbox) return jsonResponse({ status: "none", job_ref: "" });
  return jsonResponse(outboxStatusPayload(outbox));
}

function outboxStatusPayload(outbox) {
  return { status: outbox.status, job_ref: outbox.job_ref || "", session_id: outbox.session_id,
    enqueued_at: outbox.enqueued_at || null, worker_accepted_at: outbox.worker_accepted_at || null,
    error: outbox.error || "" };
}

function outboxKey(token) { return OUTBOX_PREFIX + token + ".json"; }

async function storePutJson(env, key, obj) {
  await env.STORE.put(key, JSON.stringify(obj));
}

async function storeGetJson(env, key) {
  const obj = await env.STORE.get(key);
  if (!obj) return null;
  const text = await obj.text();
  try { return JSON.parse(text); } catch { return null; }
}

async function loadOutbox(env, token) {
  return storeGetJson(env, outboxKey(token));
}

async function saveOutbox(env, outbox) {
  await storePutJson(env, outboxKey(outbox.token), outbox);
}

/**
 * Mark the outbox worker_accepted when the box bridge fetches the intake.
 * Called from fetchIntake(); best-effort — a race just means the next fetch
 * flips it.
 */
async function markOutboxAccepted(env, sessionId) {
  try {
    const token = sessionId.replace(/^sess-/, "");
    const outbox = await loadOutbox(env, token);
    if (!outbox || outbox.status === "worker_accepted") return;
    outbox.status = "worker_accepted";
    outbox.worker_accepted_at = nowSeconds();
    await saveOutbox(env, outbox);
  } catch { /* non-fatal */ }
}

// ---- review / corrections (PRES-024) ------------------------------------------

/**
 * GET /api/sessions/:token/review — editable stored answer values keyed by
 * question id (the pre-PRES-024 getSession returned only the answered ID list,
 * which made a full review/edit UX impossible).
 */
async function reviewAnswers(request, env, token) {
  const row = await loadOpenSession(env, token, true); if (row.error) return row.error;
  const { session, payload } = row;
  const codeErr = confirmCodeError(request, session); if (codeErr) return codeErr;
  const sid = session.session_id || token;
  const answeredRows = await loadAnswers(env, sid);
  const answeredValues = {}; for (const r of answeredRows) answeredValues[r.question_id] = r.value;
  return jsonResponse({
    status: "ok",
    session_id: sid,
    revision: session.revision,
    invalidated_at: session.invalidated_at || null,
    invalidated_reason: session.invalidated_reason || null,
    answers: answeredValues,
    questions: payload.questions,
    expires_at: session.expires_at,
  });
}

/**
 * POST /api/sessions/:token/corrections — authenticated answer correction,
 * same contract as the D1 workers: already-answered questions only, +1
 * revision per correction recorded in corrections/<session>/<n>.json, and
 * downstream invalidation (invalidated_at + completed state revoked) when the
 * session was already complete.
 */
async function postCorrection(request, env, token) {
  const row = await loadOpenSession(env, token, true); if (row.error) return row.error;
  const { session, payload } = row;
  // PD-106: corrections are a read-and-write of stored answers; guard them.
  const codeErr = confirmCodeError(request, session); if (codeErr) return codeErr;
  const sid = session.session_id || token;
  let body; try { body = await request.json(); } catch { return errorResponse("invalid JSON body", 400); }
  const questionId = body.question_id;
  if (typeof questionId !== "string" || !questionId) return errorResponse("question_id required", 400);
  const q = (payload.questions || []).find((x) => x.id === questionId);
  if (!q) return errorResponse(`unknown question id '${questionId}'`, 404);
  const answeredRows = await loadAnswers(env, sid);
  const answeredValues = {}; for (const r of answeredRows) answeredValues[r.question_id] = r.value;
  if (!(questionId in answeredValues)) return errorResponse("question has no stored answer to correct", 404);
  const val = validateAnswerValue(q, body.value);
  if (!val.ok) return jsonResponse({ status: "rejected", error: val.error, question_id: questionId }, 422);

  const revisionBefore = Number(session.revision) || 0;
  const revisionAfter = revisionBefore + 1;
  const now = nowSeconds();
  const wasComplete = session.status === "complete";
  const old = answeredValues[questionId];

  const existing = answeredRows.find((r) => r.question_id === questionId);
  const nextRows = existing
    ? answeredRows.map((r) => (r.question_id === questionId ? { ...r, value: val.value, token, created_at: now } : r))
    : [...answeredRows, { id: answeredRows.length ? answeredRows[answeredRows.length - 1].id + 1 : 1, token, session_id: sid, question_id: questionId, value: val.value, created_at: now }];
  await saveAnswers(env, sid, nextRows);
  await storePutJson(env, CORRECTIONS_PREFIX + sid + "/" + revisionAfter + ".json", {
    session_id: sid, question_id: questionId,
    old_value: old == null ? null : String(old), new_value: val.value,
    revision_before: revisionBefore, revision_after: revisionAfter,
    actor: strOrNull(body.actor) || "client", corrected_at: now,
  });
  if (wasComplete) {
    session.status = "open";
    session.revision = revisionAfter;
    session.invalidated_at = now;
    session.invalidated_reason = "answer corrected after completion — downstream outputs require rebuild";
    session.completed_at = null;
  } else {
    session.revision = revisionAfter;
  }
  await saveSession(env, session);
  await refreshRunIndexFor(env, session.run_id);
  return jsonResponse({
    status: "corrected",
    question_id: questionId,
    old_value: old == null ? null : old,
    new_value: val.value,
    revision: revisionAfter,
    revision_before: revisionBefore,
    invalidated_at: wasComplete ? now : null,
    requires_rebuild: wasComplete,
  }, 200);
}

// ---- retry-link delivery record (PRES-024) -------------------------------------

/**
 * POST /api/admin/retry-link (box auth) — record that a retry link was sent.
 * FAIL-CLOSED on the bound recipient (422 when the presented chat id differs
 * from the session's bound recipient). Body:
 * { session_id | run_id, recipient_chat_id, channel?, delivered_at?, token? }
 */
async function postRetryDelivery(request, env) {
  if (!requireAdmin(request, env)) return errorResponse("unauthorized", 401);
  let body; try { body = await request.json(); } catch { return errorResponse("invalid JSON body", 400); }
  const sessionId = typeof body.session_id === "string" ? body.session_id : "";
  const runId = typeof body.run_id === "string" ? body.run_id : "";
  if (!sessionId && !runId) return errorResponse("session_id or run_id required", 400);
  const latest = await latestGrantFor(env, sessionId, runId);
  if (!latest) return errorResponse("session not found", 404);
  const bound = latest.recipient_chat_id || "";
  const presented = strOrNull(body.recipient_chat_id) || "";
  if (!presented) return errorResponse("recipient_chat_id required", 400);
  if (!bound || presented !== bound) return errorResponse("recipient does not match the session's bound recipient", 422);
  const now = nowSeconds();
  const deliveredAt = Number.isFinite(body.delivered_at) ? body.delivered_at : now;
  const recSessionId = latest.session_id || latest.token;
  await storePutJson(env, DELIVERIES_PREFIX + recSessionId + "/" + deliveredAt + ".json", {
    session_id: recSessionId, recipient_chat_id: bound,
    channel: strOrNull(body.channel) || "telegram", delivered_at: deliveredAt,
    token: strOrNull(body.token), recorded_at: now,
  });
  return jsonResponse({ status: "recorded", session_id: recSessionId, recipient_chat_id: bound, delivered_at: deliveredAt }, 201);
}

// ---- intake storage + dept-start trigger (R2-backed) ------------------------

/**
 * PRES-009: intake keys are the tenant tuple + the OPAQUE server-minted
 * intake_session_id, stored as its own R2 key segment. The old
 * strip-characters intakeKey() collapsed distinct ids ("a/b" and "ab", "x y"
 * and "xy") onto ONE storage key — cross-tenant overwrite. Invalid opaque ids
 * are rejected by the caller, never sanitized here.
 */
function intakeKey(intake) {
  return INTAKE_PREFIX + intake.company_id + "/" + intake.installation_id + "/" +
    intake.presentation_id + "/" + intake.run_id + "/" + intake.intake_session_id + ".json";
}

/** Legacy flat key (pre-tenant rows): opaque-id checked, no sanitizing. */
function legacyIntakeKey(sessionId) {
  if (!isValidTokenShapeLike(sessionId)) return null;
  return INTAKE_PREFIX + sessionId + ".json";
}

function isValidTokenShapeLike(id) {
  return typeof id === "string" && /^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$/.test(id);
}

/**
 * POST /api/intake — store the assembled intake JSON so the box bridge can
 * poll it into the run dir (R2-backed). Same contract as the D1 worker.
 * Body: { file_name, intake }.
 *
 * F21 COMPLETENESS GATE (mirrors the repo worker): an intake missing any
 * REQUIRED deck_brief field or pre_presentation_capture.PRESENTATION_TYPE is
 * rejected with 422 naming the missing fields. Before this gate the server
 * accepted `{}` and the hollow intake flowed downstream into a doomed build.
 *
 * PRES-023: storing also appends a pending-submission index row (metadata in
 * the row, one per session) so discovery paginates a scoped index instead of
 * rescanning shared mutable queue JSON.
 */
// Canonical record shape (PRES-006): the upsell flags live in
// pre_presentation_capture — ANSWER_STORE_TARGETS above, the session
// assembler, the hosted page, and the box-side contract all agree. They
// used to be listed here as deck_brief fields and read out of deck_brief,
// so a canonically shaped POST /api/intake always 422'd on two fields
// that were present, just in their canonical section.
const REQUIRED_BRIEF_FIELDS = [
  "OFFER_NAME",
  "NAMED_METHODOLOGY",
  "TRANSFORMATION_PROMISE",
  "TIME_TO_RESULT",
  "AUDIENCE",
  "CTA_ACTION",
  "TONE",
  "FINAL_PRICE",
];
const REQUIRED_PRE_CAPTURE_FIELDS = [
  "WANT_SALES_CHECKOUT",
  "WANT_VSL_PAGE",
];

function validateIntakeCompleteness(intake) {
  const brief = (intake && typeof intake.deck_brief === "object" && intake.deck_brief) || {};
  const pre = (intake && typeof intake.pre_presentation_capture === "object" && intake.pre_presentation_capture) || {};
  const missing = [];
  for (const f of REQUIRED_BRIEF_FIELDS) {
    const v = brief[f];
    if (v === undefined || v === null || (typeof v === "string" && !v.trim())) missing.push("deck_brief." + f);
  }
  for (const f of REQUIRED_PRE_CAPTURE_FIELDS) {
    const v = pre[f];
    if (v === undefined || v === null || (typeof v === "string" && !v.trim())) missing.push("pre_presentation_capture." + f);
  }
  if (!pre.PRESENTATION_TYPE || (typeof pre.PRESENTATION_TYPE === "string" && !pre.PRESENTATION_TYPE.trim())) {
    missing.push("pre_presentation_capture.PRESENTATION_TYPE");
  }
  return missing;
}

async function storeIntake(request, env) {
  const auth = await authenticate(request, env);
  if (!auth) return errorResponse("unauthorized", 401);
  let body; try { body = await request.json(); } catch { return errorResponse("invalid JSON body", 400); }
  const intake = body.intake;
  if (!intake || typeof intake !== "object") return errorResponse("intake object required", 400);
  const storeScopeErr = boxScopeError(auth, intake.company_id, intake.installation_id);
  if (storeScopeErr) return errorResponse(storeScopeErr, 403);
  const missingFields = validateIntakeCompleteness(intake);
  if (missingFields.length) {
    return jsonResponse({ status: "rejected", error: "intake incomplete — required fields missing or empty", missing: missingFields }, 422);
  }
  // PRES-009: durable tenant identity REQUIRED — opaque ids, never sanitized.
  const tenantErrors = [];
  for (const field of ["company_id", "installation_id", "presentation_id", "run_id"]) {
    const err = opaqueIdError(field, intake[field]);
    if (err) tenantErrors.push(err);
  }
  const sidErr = opaqueIdError("intake_session_id", intake.intake_session_id);
  if (sidErr) tenantErrors.push(sidErr);
  if (tenantErrors.length) {
    return jsonResponse({ status: "rejected", error: "intake tenant identity invalid — mint a session and carry its tuple", details: tenantErrors }, 400);
  }
  const created = nowSeconds();
  const record = {
    session_id: intake.intake_session_id,
    intake_session_id: intake.intake_session_id,
    file_name: String(body.file_name || "intake.json").slice(0, 200),
    company_id: intake.company_id, installation_id: intake.installation_id,
    presentation_id: intake.presentation_id, run_id: intake.run_id,
    intake, stored_at: created,
  };
  await storePutJson(env, intakeKey(record), record);
  await indexIntakeRow(scopedIndexBucket(env.STORE, intake.company_id, intake.installation_id), record.session_id, record.file_name, created);
  return jsonResponse({ status: "stored", session_id: record.session_id, file_name: record.file_name, stored_at: created, company_id: intake.company_id }, 201);
}

/**
 * GET /api/intake?id=<session> — fetch a stored intake for the box bridge.
 * This fetch is the worker-accepted signal: it flips the session's completion
 * outbox to worker_accepted (best-effort, non-fatal on miss).
 */
async function fetchIntake(request, env) {
  const auth = await authenticate(request, env);
  if (!auth) return errorResponse("unauthorized", 401);
  const params = new URL(request.url).searchParams;
  const id = params.get("id");
  if (!id) return errorResponse("id query param required", 400);
  // Scoped fetch (preferred): tuple + opaque id, exact-key read.
  const company = params.get("company_id") || "";
  const installation = params.get("installation_id") || "";
  const fetchScopeErr = boxScopeError(auth, company, installation);
  if (fetchScopeErr) return errorResponse(fetchScopeErr, 403);
  const presentation = params.get("presentation_id") || "";
  const run = params.get("run_id") || "";
  if (!opaqueIdError("company_id", company) && !opaqueIdError("installation_id", installation)
    && !opaqueIdError("presentation_id", presentation) && !opaqueIdError("run_id", run)
    && !opaqueIdError("id", id)) {
    const scoped = await storeGetJson(env, INTAKE_PREFIX + company + "/" + installation + "/" + presentation + "/" + run + "/" + id + ".json");
    if (scoped) { await markOutboxAccepted(env, scoped.session_token || id); return jsonResponse(scoped, 200); }
    return errorResponse("intake not found", 404);
  }
  // PRES-009 QC repair (F3e): the bridge knows only the opaque intake_session_id
  // plus its OWN company/installation identity. With company+installation (no
  // presentation/run) scan THAT tenant's own prefix for a record whose stored
  // intake_session_id matches — bounded to the caller's own tenant rows, never
  // a global id lookup.
  if (company && installation
    && !opaqueIdError("company_id", company) && !opaqueIdError("installation_id", installation)
    && opaqueIdError("id", id) === null) {
    const prefix = INTAKE_PREFIX + company + "/" + installation + "/";
    const listed = await env.STORE.list({ prefix });
    for (const obj of (listed && listed.objects) || []) {
      const meta = await storeGetJson(env, obj.key);
      if (!meta) continue;
      if (meta.intake_session_id === id || meta.session_id === id) {
        await markOutboxAccepted(env, meta.session_token || id);
        return jsonResponse(meta, 200);
      }
    }
    return errorResponse("intake not found", 404);
  }
  // Legacy flat-key lookup: only valid opaque ids are ever probed (no
  // sanitizing — the PRES-009 lossy-collapse path is gone). Quarantined
  // legacy rows report their state instead of leaking across tenants.
  const key = legacyIntakeKey(id);
  if (!key) return jsonResponse({ status: "error", error: "invalid id: must be an opaque id (3-64 chars, [A-Za-z0-9._-], no '/', '\\', '..')" }, 400);
  const obj = await storeGetJson(env, key);
  if (!obj) return errorResponse("intake not found", 404);
  await markOutboxAccepted(env, id);
  return jsonResponse(obj, 200);
}

/**
 * GET /api/intake/list — enumerate PENDING stored intakes for the box-side
 * intake_bridge poll cron. PRES-023: paginated scoped index with an opaque
 * cursor (never one blind list call), claim/lease support, and ack-on-process
 * so processed sessions leave the index and polls never rescan history.
 *
 * Query params:
 *   cursor  opaque continuation token from a previous page
 *   limit   page size (default/bounded by PENDING_PAGE_LIMIT)
 *   claim   "1" to claim the returned page for <owner> (lease TTL applies)
 *   owner   lease owner id (required with claim=1)
 *   ack     session id to ack (remove from the index) — done BEFORE listing
 *
 * Returns { intakes: [{ session_id, file_name, stored_at }], truncated, cursor? }.
 */
async function listIntakes(request, env) {
  const auth = await authenticate(request, env);
  if (!auth) return errorResponse("unauthorized", 401);
  const url = new URL(request.url);
  const company = url.searchParams.get("company_id") || "";
  const installation = url.searchParams.get("installation_id") || "";
  const listScopeErr = boxScopeError(auth, company, installation);
  if (listScopeErr) return errorResponse(listScopeErr, 403);
  if ((company || installation) && (opaqueIdError("company_id", company) || opaqueIdError("installation_id", installation))) return errorResponse("both valid tenant ids required", 400);
  const bucket = scopedIndexBucket(env.STORE, company, installation);
  // Ack: repeatable `ack=<session_id>&stored_at=<ts>` pairs (and a bare ack
  // without stored_at, resolved against the index). getAll — a single
  // searchParams.get would drop every ack after the first.
  const ackIds = url.searchParams.getAll("ack").filter(Boolean);
  if (ackIds.length) {
    for (const ackId of ackIds) {
      const created0 = Number(url.searchParams.get("stored_at_" + ackId) || url.searchParams.get("stored_at") || 0);
      await ackIndexRow(bucket, intakeIndexKey(created0, ackId));
      // Bare ack (stored_at unknown): resolve this id against the pending
      // index — one bounded index scan for the id's actual row key.
      if (!created0) {
        const page = await listPendingIntakes(bucket, { limit: 1000 });
        for (const it of page.intakes) {
          if (it.session_id === ackId && it.key !== intakeIndexKey(created0, ackId)) await ackIndexRow(bucket, it.key);
        }
      }
    }
  }
  const claim = url.searchParams.get("claim") === "1";
  const owner = url.searchParams.get("owner") || null;
  const limitRaw = Number(url.searchParams.get("limit") || 0);
  const cursor = url.searchParams.get("cursor") || undefined;

  const page = await listPendingIntakes(bucket, {
    cursor,
    limit: Number.isFinite(limitRaw) && limitRaw > 0 ? Math.min(limitRaw, 1000) : undefined,
  });

  if (claim && owner) {
    // Bounded parallel claims (page-sized), each a single CAS on the row.
    const results = await Promise.all(page.intakes.map(async (it) => {
      const lease = await claimIndexRow(bucket, it.key, owner);
      return lease ? { ...it, lease_expires_at: lease.expires_at, claimed: true } : { ...it, claimed: false };
    }));
    const claimed = results.filter((r) => r.claimed);
    return jsonResponse({ intakes: claimed, truncated: page.truncated, ...(page.cursor ? { cursor: page.cursor } : {}), claimed: claimed.length, skipped: results.length - claimed.length }, 200);
  }

  return jsonResponse({
    intakes: page.intakes.map(({ session_id, file_name, stored_at, key }) => ({ session_id, file_name, stored_at, key })),
    truncated: page.truncated,
    ...(page.cursor ? { cursor: page.cursor } : {}),
  }, 200);
}

/**
 * POST /api/dept-start — trigger the presentation department.
 * Body: { intake_session_id, intake, run_dir, title, description }.
 * This is the NO-SHORTCUTS door: it creates the Command Center kanban card via
 * /api/tasks/ingest (the same endpoint the box-side cc_board.ingest_deck_task
 * uses), keyed by the intake session id. The deck can then only build through
 * presentation-canonical-entry.sh's governed gates.
 */
// PRES-007 (P0, W1 WF03): the worker → CC handoff is now the SAME raw-body
// HMAC contract cc_board.py uses — x-webhook-signature:
// HMAC-SHA256(CC_HANDOFF_SECRET, exactSerializedBodyBytes) hex, verified by
// src/lib/webhook-signature.ts's verifyWebhookSignature() in CC's ingest route
// (blackceo-command-center/src/app/api/tasks/ingest/route.ts:343–385). The
// legacy path sent Authorization: Bearer only, which production CC refuses
// (401) whenever WEBHOOK_SECRET is set, so every dept-start silently failed.
//
// Contract enforced here (identical semantics to the D1 worker; the outbox is
// an R2 JSON record instead of a D1 row):
//   1. PREFLIGHT — no CC_HANDOFF_SECRET => 503 with a precise missing-credential
//      message BEFORE any network call; the delivery intent is recorded
//      nonretryable in the outbox. Server-only scoped secret, never exposed to
//      the browser bundle. The INTAKE_ADMIN_TOKEN fallback is REMOVED.
//   2. SERIALIZE-THEN-SIGN — JSON.stringify() ONCE; those exact bytes are both
//      signed and sent, byte-for-byte parity with cc_board.py's _sign().
//   3. OUTBOX — every delivery intent is durably recorded in R2 under
//      outbox/<session>.json with retryable vs nonretryable disposition.
//   4. ACK BINDING — the CC acknowledgement must contain the expected task id
//      AND match the bound dest_box scope before the outbox marks fired.
//   5. ONE HANDOFF OWNER — a fired outbox record makes every later
//      /api/dept-start for the session an idempotent ack replay (no second
//      card); a mid-flight 'firing' record hands the retry back to the caller,
//      deduped by the REMOTE ingest idempotency key.
async function triggerDeptStart(request, env) {
  if (!requireAdmin(request, env)) return errorResponse("unauthorized", 401);
  let body; try { body = await request.json(); } catch { return errorResponse("invalid JSON body", 400); }
  const intake = body.intake || {};
  const session_id = body.intake_session_id || intake.intake_session_id || "pres-" + nowSeconds();
  const brief = intake.deck_brief || {};
  const title = body.title || (brief.OFFER_NAME ? "Deck — " + brief.OFFER_NAME : "Presentation intake — " + session_id);
  const description = body.description || [
    "Intake captured by the Presentation Interview app.",
    brief.OFFER_NAME ? "Offer: " + brief.OFFER_NAME : "",
    brief.TRANSFORMATION_PROMISE ? "Promise: " + brief.TRANSFORMATION_PROMISE : "",
    brief.AUDIENCE ? "Audience: " + brief.AUDIENCE : "",
    brief.TONE ? "Tone: " + brief.TONE : "",
    brief.CTA_ACTION ? "CTA: " + brief.CTA_ACTION : "",
    brief.FINAL_PRICE ? "Price: " + brief.FINAL_PRICE : "",
    intake.intake_session_id ? "Intake session: " + intake.intake_session_id : "",
  ].filter(Boolean).join("\n");

  const cc = env.COMMAND_CENTER_URL || "";
  // PRES-009: trigger-state writes key on the intake's OWN tenant tuple when
  // it carries one; a tenantless legacy intake keeps the legacy flat key.
  const tenantRecord = (!opaqueIdError("company_id", intake.company_id)
    && !opaqueIdError("installation_id", intake.installation_id)
    && !opaqueIdError("presentation_id", intake.presentation_id)
    && !opaqueIdError("run_id", intake.run_id)
    && !opaqueIdError("intake_session_id", session_id))
    ? { company_id: intake.company_id, installation_id: intake.installation_id,
        presentation_id: intake.presentation_id, run_id: intake.run_id,
        intake_session_id: session_id }
    : null;
  const key = tenantRecord ? intakeKey(tenantRecord) : legacyIntakeKey(session_id);
  if (!cc) {
    // No CC board wired on this deployment: record the trigger intent in R2 so
    // the box-side intake_bridge picks the run up (no shortcuts — the build is
    // still gated by canonical-entry).
    if (key) {
      const stored = await storeGetJson(env, key);
      await storePutJson(env, key, Object.assign({}, stored || {}, {
        session_id, file_name: (stored && stored.file_name) || "intake.json",
        dept_trigger: "deferred",
        dept_trigger_note: "COMMAND_CENTER_URL unset — box-side cc_board.ingest_deck_task will create the card",
        updated_at: nowSeconds(),
      }));
    }
    return jsonResponse({ status: "deferred", session_id, note: "COMMAND_CENTER_URL not set; box-side ingest_deck_task will create the card on pick-up" }, 202);
  }

  // PREFLIGHT (PRES-007 step 1): the scoped handoff secret is REQUIRED — no
  // INTAKE_ADMIN_TOKEN fallback. Record NONRETRYABLE; retrying without the
  // credential can never succeed.
  const secret = (env.CC_HANDOFF_SECRET || "").trim();
  if (!secret) {
    await outboxRecord(env, session_id, "failed_nonretryable", null,
      "CC_HANDOFF_SECRET unset — worker cannot sign the /api/tasks/ingest handoff. Set the scoped HMAC secret on the worker (wrangler secret put CC_HANDOFF_SECRET) matching the destination box's WEBHOOK_SECRET. NOT retried automatically.");
    return errorResponse("dept start not configured: CC_HANDOFF_SECRET is not set on this worker. The /api/tasks/ingest endpoint requires x-webhook-signature = HMAC-SHA256(CC_HANDOFF_SECRET, rawBody); provision the scoped secret (wrangler secret put CC_HANDOFF_SECRET) and retry.", 503);
  }

  // One handoff owner: a fired outbox record short-circuits the retry.
  const prior = await outboxGet(env, session_id);
  if (prior && prior.status === "fired" && prior.dept_task_id) {
    return jsonResponse({
      status: "fired", session_id, task_id: prior.dept_task_id,
      deduped: true, deduped_by: "outbox", dest_box: prior.dest_box || null,
    }, 200);
  }
  // A crash ANYWHERE between outbox-write and ack-write leaves 'firing' (or a
  // retryable failure) behind. Re-firing is SAFE in every one of those states
  // because the payload's idempotency key below is deterministic per
  // dest|company|run|title — the REMOTE ingest dedupes a repeat onto the first
  // card. Never a local blind duplicate; never a stuck 'firing' row.

  const source_ref = body.source_ref || intake.intake_session_id || session_id;
  // PRES-009 support: the destination binding travels INSIDE the signed bytes.
  const destBox = body.box_id || intake.box_id || (prior && prior.dest_box) || "";
  const destCompany = intake.company_id || intake.company || "";
  const idemInput = `${destBox}|${destCompany}|${source_ref}|${title}`;
  const idempotency_key = "pres-handoff:" + await sha256Hex(idemInput);
  const payload = {
    title, description,
    priority: body.priority || "medium",
    source: "presentation-interview-app",
    source_ref,
    department_slug: "presentations",
    persona: "Director of Presentations",
    external_session_id: session_id,
    idempotency_key,
    dest_box: destBox || undefined,
    dest_company: destCompany || undefined,
  };

  // SERIALIZE-THEN-SIGN: stringify ONCE; sign and send those exact bytes.
  const rawBody = JSON.stringify(payload);
  const signature = await hmacSha256Hex(secret, rawBody);

  if (prior === null) await outboxRecord(env, session_id, "firing", null, null, destBox);
  try {
    const resp = await fetch(cc.replace(/\/$/, "") + "/api/tasks/ingest", {
      method: "POST",
      redirect: "manual", // a key never follows a redirect: a 3xx is not ok and is recorded as failed below
      headers: {
        "content-type": "application/json",
        ...(env.CC_DEPT_START_TOKEN ? { authorization: "Bearer " + env.CC_DEPT_START_TOKEN } : {}),
        "x-webhook-signature": signature,
      },
      body: rawBody,
    });
    const data = await resp.json().catch(() => ({}));
    // ACK BINDING: task id required AND the ack scope must match our binding.
    if (resp.ok && data.task_id) {
      const ackTaskId = String(data.task_id);
      const ackBox = data.dest_box === undefined || data.dest_box === null ? destBox : String(data.dest_box);
      const scopeOk = !destBox || !ackBox || ackBox === destBox;
      if (!scopeOk) {
        await outboxRecord(env, session_id, "failed_nonretryable", null,
          `CC ack company/box binding mismatch (sent dest_box=${destBox}, ack dest_box=${ackBox}) — card NOT bound to this run.`, destBox);
        return errorResponse("dept start refused: acknowledgement box/company binding mismatch — foreign destination", 502);
      }
      await outboxRecord(env, session_id, "fired", ackTaskId, null, destBox);
      if (key) {
        const stored = await storeGetJson(env, key);
        await storePutJson(env, key, Object.assign({}, stored || {}, {
          session_id, file_name: (stored && stored.file_name) || "intake.json",
          dept_trigger: "fired", dept_task_id: ackTaskId, updated_at: nowSeconds(),
        }));
      }
      return jsonResponse({ status: "fired", session_id, task_id: ackTaskId, deduped: !!data.deduped, dest_box: destBox || null }, 201);
    }
    const retryable = resp.status >= 500 || resp.status === 429;
    const detail = "dept start failed (HTTP " + resp.status + "): " + (data.error || data.detail || "unknown");
    await outboxRecord(env, session_id, retryable ? "failed_retryable" : "failed_nonretryable", null, detail, destBox);
    return errorResponse(detail, 502);
  } catch (err) {
    const detail = "dept start transport error: " + (err && err.message ? err.message : "network");
    await outboxRecord(env, session_id, "failed_retryable", null, detail, destBox);
    return errorResponse(detail, 502);
  }
}

// ---- handoff outbox (PRES-007, R2-backed) -----------------------------------
// Durable delivery intent per intake session at handoff-outbox/<session>.json.
// Same states and idempotency contract as the D1 worker's handoff_outbox
// table. Distinct prefix from the PRES-005 session completion outbox
// (outboxes/<token>.json) above: that one tracks session completion per
// capability token; this one tracks worker->CC delivery per intake session.

const HANDOFF_OUTBOX_PREFIX = "handoff-outbox/";
function handoffOutboxKey(sessionId) { return HANDOFF_OUTBOX_PREFIX + sessionId + ".json"; }

async function outboxGet(env, sessionId) {
  return storeGetJson(env, handoffOutboxKey(sessionId));
}

async function outboxRecord(env, sessionId, status, deptTaskId, lastError, destBox) { // PRES-007 handoff record (keyed under HANDOFF_OUTBOX_PREFIX)
  const existing = await outboxGet(env, sessionId);
  const record = Object.assign({}, existing || {}, {
    session_id: sessionId,
    status,
    dept_task_id: deptTaskId || (existing && existing.dept_task_id) || null,
    dest_box: destBox || (existing && existing.dest_box) || null,
    attempts: ((existing && existing.attempts) || 0) + 1,
    last_error: lastError !== undefined && lastError !== null ? lastError : (existing && existing.last_error) || null,
    updated_at: nowSeconds(),
  });
  try { await storePutJson(env, handoffOutboxKey(sessionId), record); } catch { /* observability, never fatal */ }
}

async function sha256Hex(text) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function hmacSha256Hex(secret, message) {
  const key = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"],
  );
  const sig = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(message));
  return [...new Uint8Array(sig)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

// ---- R2 storage helpers ----------------------------------------------------

/**
 * PRES-009: run indexes live under the composite tenant tuple. The human run
 * name is the LAST segment only — two companies reusing "summer-launch" (or
 * one company running two decks with the same name) get distinct index files.
 * The tuple segments are validated opaque ids before any key is built; a
 * traversal-shaped name can never reach storage.
 */
function tenantRunKeyPrefix(companyId, installationId, presentationId) {
  return RUN_PREFIX + companyId + "/" + installationId + "/" + presentationId + "/";
}

async function saveSession(env, session) { await storePutJson(env, sessionKey(session.token), session); }
async function loadAnswers(env, sid) { const rec = await loadAnswersRecord(env.STORE, sid); return rec.value?.answers || []; }
async function saveAnswers(env, sid, rows) { await applyAnswerCAS(env.STORE, sid, rec => ({ accepted: true, answers: rows })); }
async function loadRunIndex(env, runId) { const arr = await storeGetJson(env, "runs/" + runId + ".json"); return Array.isArray(arr) ? arr : []; }
async function saveRunIndex(env, runId, rows) { await storePutJson(env, "runs/" + runId + ".json", rows);
}

/**
 * Rebuild the run index from the session objects that reference the run —
 * PRES-024: a renewal writes a NEW grant and flips the old one, so a stale
 * cached index would keep naming a revoked token as the run's open session.
 */
async function refreshRunIndexFor(env, runId) {
  const keys = await listAllKeys(env.STORE, SESSION_PREFIX);
  const rows = [];
  for (const key of keys) {
    const s = await storeGetJson(env, key);
    if (s && s.run_id === runId) {
      rows.push({ token: s.token, session_id: s.session_id || null, status: s.status, expires_at: s.expires_at });
    }
  }
  await saveRunIndex(env, runId, rows);
}

async function openGrantsFor(env, sid, latest) {
  // The run index names this session's sibling grants; fall back to the
  // latest grant itself when the index has no session_id entries.
  const runRows = await loadRunIndex(env, latest.run_id);
  const withSid = runRows.filter((r) => r.session_id === sid);
  if (withSid.length) return withSid;
  return [{ token: latest.token, session_id: sid, status: latest.status, expires_at: latest.expires_at }];
}

async function latestGrantFor(env, sessionId, runId) {
  if (sessionId) {
    // Walk every grant object carrying this session id (revoked ones included)
    // and return the newest by created_at. PD-106: paged — a single list() call
    // sees only the first page, and a busy bucket can hold 1,200 sessions.
    const keys = await listAllKeys(env.STORE, SESSION_PREFIX);
    let latest = null;
    for (const key of keys) {
      const s = await storeGetJson(env, key);
      if (s && (s.session_id === sessionId)) {
        if (!latest || (Number(s.revision) > Number(latest.revision) || (Number(s.revision) === Number(latest.revision) && Number(s.created_at) > Number(latest.created_at)))) latest = s;
      }
    }
    return latest;
  }
  const runRows = await loadRunIndex(env, runId);
  let latest = null;
  for (const r of runRows) {
    const s = (await loadSession(env.STORE, r.token))?.value;
    if (s && (!latest || (Number(s.revision) > Number(latest.revision) || (Number(s.revision) === Number(latest.revision) && Number(s.created_at) > Number(latest.created_at))))) latest = s;
  }
  return latest;
}

async function loadOpenSession(env, token, allowComplete = false) {
  const row = await loadSession(env.STORE, token);
  if (!row || !row.value) return { error: errorResponse("session not found", 404) };
  const session = row.value;
  if (session.status === "renewed") return { error: errorResponse("session token renewed — use renewed link", 410) };
  if (Number(session.expires_at) <= nowSeconds() && session.status !== "complete") return { error: errorResponse("session expired", 410) };
  if (session.status === "expired") return { error: errorResponse("session expired", 410) };
  if (session.status === "complete" && !allowComplete) return { error: errorResponse("session already complete", 409) };
  let payload; try { payload = singleQuestionPayload(JSON.parse(session.questions_json)); } catch { return { error: errorResponse("corrupt session payload", 500) }; }
  return { session, payload };
}

function capabilityUrl(request, token) { return `${new URL(request.url).origin}/s/${token}`; }

function authorized(request, secret) {
  const auth = request.headers.get("authorization") || "";
  const bearer = auth.startsWith("Bearer ") ? auth.slice(7) : "";
  return timingSafeEqual(bearer, secret);
}

function requireAdmin(request, env) {
  const admin = env.INTAKE_ADMIN_TOKEN;
  if (!admin) return false;
  return authorized(request, admin);
}

// PD-086 — a second bearer kind: one token per installation (box). The token's
// SHA-256 is listed in the `INTAKE_BOX_TOKENS` worker secret as a JSON map
// installation id -> hex hash (or {sha256, company_id}). A box token is scoped
// to its own installation — and to a company when the entry names one — so it
// cannot list, fetch, mint or renew for another tenant. The admin token keeps
// full access. A presented token is never logged or echoed.
function boxTokenEntries(env) {
  const raw = env.INTAKE_BOX_TOKENS;
  if (!raw) return [];
  let map;
  try { map = JSON.parse(raw); } catch { return []; }
  if (!map || typeof map !== "object" || Array.isArray(map)) return [];
  return Object.entries(map).map(([installationId, v]) => (
    typeof v === "string"
      ? { installationId, hash: v, companyId: null }
      : { installationId, hash: String((v && (v.sha256 || v.hash)) || ""), companyId: (v && v.company_id) || null }
  ));
}

async function authenticate(request, env) {
  const auth = request.headers.get("authorization") || "";
  const bearer = auth.startsWith("Bearer ") ? auth.slice(7) : "";
  if (!bearer) return null;
  const admin = env.INTAKE_ADMIN_TOKEN;
  if (admin && timingSafeEqual(bearer, admin)) return { kind: "admin" };
  const entries = boxTokenEntries(env);
  if (!entries.length) return null;
  const hash = await sha256Hex(bearer);
  let found = null;
  for (const e of entries) if (timingSafeEqual(hash, e.hash)) found = e; // no early exit
  return found ? { kind: "box", installationId: found.installationId, companyId: found.companyId } : null;
}

/** null when the caller may act for this tenant; a 403 reason otherwise. */
function boxScopeError(auth, companyId, installationId) {
  if (!auth || auth.kind !== "box") return null;
  if (String(installationId || "") !== auth.installationId) return "box token not valid for this installation";
  if (auth.companyId && String(companyId || "") !== auth.companyId) return "box token not valid for this company";
  return null;
}

function timingSafeEqual(a, b) {
  const sa = String(a), sb = String(b);
  if (sa.length !== sb.length) return false;
  let diff = 0; for (let i = 0; i < sa.length; i++) diff |= sa.charCodeAt(i) ^ sb.charCodeAt(i);
  return diff === 0;
}

/**
 * PD-106: when the session was minted with a confirmation code, every read of
 * the stored answers (answers poll, review, corrections) must present it in the
 * `x-confirm-code` header. Returns an error response, or null when the call may
 * proceed. A code-less session is unchanged.
 */
function confirmCodeError(request, session) {
  if (!session || !session.confirm_code) return null;
  const supplied = request.headers.get("x-confirm-code") || "";
  if (!timingSafeEqual(supplied, session.confirm_code)) return errorResponse("confirmation code required or incorrect", 401);
  return null;
}

/**
 * PD-106: R2 list() pages at a bounded size and reports `truncated` + `cursor`.
 * A caller that reads only the first page silently ignores every object beyond
 * it — with 1,200 stored sessions the newest grant can sit on page two.
 */
async function listAllKeys(bucket, prefix) {
  const keys = [];
  let cursor;
  for (;;) {
    const page = await bucket.list(cursor ? { prefix, cursor } : { prefix });
    for (const obj of (page && page.objects) || []) keys.push(obj.key);
    if (!page || !page.truncated || !page.cursor) break;
    cursor = page.cursor;
  }
  return keys;
}

// Keep the pending index inside the same tenant boundary as its intake records.
function scopedIndexBucket(bucket, company, installation) {
  const prefix = company && installation ? `tenant-index/${company}/${installation}/` : "";
  return {
    get: (key, ...args) => bucket.get(prefix + key, ...args),
    put: (key, ...args) => bucket.put(prefix + key, ...args),
    delete: (key) => bucket.delete(prefix + key),
    list: async (opts) => {
      const page = await bucket.list({ ...opts, prefix: prefix + opts.prefix });
      return { ...page, objects: page.objects.map(o => ({ ...o, key: o.key.slice(prefix.length) })) };
    },
  };
}
function strOrNull(v) {
  if (v === undefined || v === null) return null;
  const s = String(v).trim();
  return s ? s : null;
}

// ---- U25: the decision page (/d/<token>) and the progress page (/s/<token> after Submit) -------
//
// One decision shape, everywhere (R29, 04 Part 4). A door POSTs the record
// decisions.py opened to /api/decisions with its token and expires_at; this
// worker keeps only the token's SHA-256 under decisions/<sha256>.json, renders
// /d/<token>, takes the first answer with answered_from "page", and the box
// reads it back with GET /api/decisions/<token>. A link stops working when the
// decision is answered, when it is retired (the question was opened again), or
// after its own expires_at.
//
// After Submit the session link /s/<token> is the progress page: the bars
// every door draws from units.json (same as runner/unit_api.py bars), files
// that have landed, and any open decision in the same one shape. The box
// pushes it with POST /api/progress; the page polls
// GET /api/sessions/<token>/progress. Every error a page shows is the
// three-part message from the U40 message file, rendered here exactly as
// errors.py renders it (same labels, same defaults, same variants).

const DECISION_PREFIX = "decisions/";
const PROGRESS_PREFIX = "progress/";
const DECISION_TOKEN_RE = /^[A-Za-z0-9_-]{43}$/;
const UNIT_NAME_RE = /^[a-z0-9_]+\/[a-z0-9][a-z0-9_-]*$/;
const UNIT_STATES = ["waiting", "ready", "started", "done", "asking"];
const RUN_STATES = ["asking", "working", "working_and_waiting_on_you", "done", "stopped_by_you"];
const RIGHT_NOW = {
  asking: "I am still asking you questions.",
  working: "I am building it.",
  working_and_waiting_on_you: "I am building it, and I need one answer from you.",
  done: "It is finished.",
  stopped_by_you: "You asked me to stop.",
};
// First part of a unit name -> its bar, in the same order as runner/unit_api.py BARS.
const BARS = { copy: "Copy", prompt: "Prompts", picture: "Pictures", script: "Speech", clip: "Video",
  install: "Pages", workbook: "Workbook", infographic: "Infographic", email: "Emails", motion: "Moving graphics" };
const MESSAGE_PARTS = [["what_happened", "What happened"], ["what_to_do", "What to do"],
  ["back_on_track", "Back on track"], ["next_step", "Next step"]];
const STOPPED_LINK = [
  "What happened: This link has stopped working.",
  "What to do: Open the newest link I sent you, or ask me for a new one.",
  "Back on track: Your work is saved and I keep going.",
  "Next step: Open the newest link.",
];
const PAGE_CSS = `
:root { --ink:#231F20; --muted:#6E6558; --crimson:#C8104E; --stone:#E7DFD4; --hair:#EDE6DC; }
* { box-sizing:border-box; }
body { margin:0; font-family:'Montserrat',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif; color:var(--ink); background:linear-gradient(180deg,#FCF8F4,#F7F1EA); }
main { max-width:640px; margin:0 auto; padding:16px 14px 32px; }
h1 { font-size:21px; font-weight:900; line-height:1.22; margin:6px 0 10px; }
h2 { font-size:16px; font-weight:900; line-height:1.25; margin:0 0 8px; }
.card { background:#fff; border:1px solid var(--hair); border-radius:14px; padding:14px 14px 16px; box-shadow:0 12px 40px rgba(35,31,32,0.06); margin:0 0 12px; }
.question { font-size:17px; font-weight:700; line-height:1.3; margin:0 0 12px; }
.choices { display:flex; flex-direction:column; gap:8px; margin:0 0 12px; }
.choice { display:flex; flex-direction:column; align-items:flex-start; gap:6px; width:100%; min-height:48px; padding:12px 14px; text-align:left; font:inherit; font-size:15px; color:var(--ink); background:#fff; border:1px solid var(--stone); border-radius:12px; cursor:pointer; }
.choice:hover, .choice:focus { border-color:var(--crimson); }
.thumb { max-width:100%; height:auto; border-radius:8px; display:block; }
.tag { display:inline-block; font-size:11px; font-weight:800; letter-spacing:.04em; text-transform:uppercase; color:#fff; background:var(--crimson); border-radius:999px; padding:3px 9px; }
.typed { display:flex; gap:8px; margin:0 0 8px; }
.typed input { flex:1; min-width:0; min-height:44px; padding:10px 12px; font:inherit; font-size:15px; border:1px solid var(--stone); border-radius:11px; }
.typed button, .refresh { min-height:44px; padding:10px 14px; font:inherit; font-weight:700; color:#fff; background:var(--crimson); border:0; border-radius:11px; cursor:pointer; text-decoration:none; display:inline-block; }
.answered { font-size:19px; font-weight:900; color:var(--crimson); margin:0 0 10px; }
.help { color:var(--muted); font-size:13px; line-height:1.4; margin:6px 0 0; }
.state { font-size:15px; font-weight:700; margin:0 0 10px; }
.line { font-size:14px; font-weight:700; line-height:1.6; margin:0 0 10px; }
.files { list-style:none; padding:0; margin:0; }
.files li { padding:6px 0; border-top:1px solid var(--hair); }
.files a { color:var(--crimson); font-weight:700; }
.message { background:#FFF6F0; border:1px solid var(--stone); border-left:4px solid var(--crimson); border-radius:10px; padding:10px 12px; margin:0 0 12px; }
.message p { margin:0 0 6px; font-size:14px; line-height:1.4; }
.message p:last-child { margin-bottom:0; font-weight:700; }
.refresh { margin-top:4px; }
`;

function esc(value) {
  return String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => (
    ch === "&" ? "&amp;" : ch === "<" ? "&lt;" : ch === ">" ? "&gt;" : ch === '"' ? "&quot;" : "&#39;"
  ));
}

function htmlDocument({ title, bodyAttrs = "", content, script = "" }) {
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex, nofollow">
<title>${esc(title)}</title>
<style>${PAGE_CSS}</style>
</head>
<body${bodyAttrs ? " " + bodyAttrs : ""}>
<main>
${content}
</main>
${script ? "<script>" + script + "</script>\n" : ""}</body>
</html>
`;
}

function htmlPage(documentText, status = 200) {
  return new Response(documentText, {
    status,
    headers: {
      "content-type": "text/html; charset=utf-8",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
    },
  });
}

// ---- the U40 message file, rendered with the same labels and defaults as errors.py ----

function messageEntry(codeOrKey) {
  const rows = (MESSAGE_FILE && Array.isArray(MESSAGE_FILE.messages)) ? MESSAGE_FILE.messages : [];
  const called = codeOrKey == null ? "" : String(codeOrKey).trim();
  if (called) {
    for (const row of rows) if (row.code === called || row.key === called) return row;
    for (const row of rows) if (String(row.name || "").toLowerCase() === called.toLowerCase()) return row;
  }
  return rows.find((row) => row.fallback) || null;
}

function messageFor(codeOrKey, fields, variant) {
  const entry = messageEntry(codeOrKey);
  if (!entry) return null;
  const values = {};
  if (entry.defaults && typeof entry.defaults === "object") Object.assign(values, entry.defaults);
  if (fields && typeof fields === "object") {
    for (const [key, value] of Object.entries(fields)) if (value !== null && value !== undefined) values[key] = value;
  }
  const changes = (variant && entry.variants && entry.variants[variant]) || {};
  const lines = MESSAGE_PARTS.map(([part, label]) => {
    let text = String(changes[part] !== undefined && changes[part] !== null ? changes[part] : entry[part]);
    for (const [key, value] of Object.entries(values)) text = text.split("{" + key + "}").join(String(value));
    return label + ": " + text;
  });
  return { lines, text: lines.join("\n") };
}

function messageHtml(message) {
  if (!message) return "";
  return `<div class="message" role="alert">${message.lines.map((line) => `<p>${esc(line)}</p>`).join("")}</div>`;
}

function alreadyAnsweredText(decision) {
  return `Already answered: ${decision.answer}.`;
}

function stoppedLinkResponse(status) {
  return htmlPage(htmlDocument({
    title: "Your presentation",
    content: `<h1>Your presentation</h1>\n<section class="card">${messageHtml({ lines: STOPPED_LINK })}</section>`,
  }), status);
}

// ---- decision tokens: 32 random bytes from decisions.new_token(), kept only as a hash ----

function decisionTokenOk(token) {
  if (typeof token !== "string" || !DECISION_TOKEN_RE.test(token)) return false;
  try { return atob(token.replace(/-/g, "+").replace(/_/g, "/") + "=").length === 32; } catch { return false; }
}

async function decisionKey(token) {
  return DECISION_PREFIX + (await sha256Hex(token)) + ".json";
}

function decisionShapeError(d) {
  if (!d || typeof d !== "object") return "decision object required";
  for (const key of ["id", "unit", "run", "opened_at", "question"]) {
    if (typeof d[key] !== "string" || !d[key].trim()) return "decision missing " + key;
  }
  if (!Array.isArray(d.choices) || d.choices.length < 1 || d.choices.length > 4) return "a decision has one to four choices";
  const keys = new Set();
  for (const choice of d.choices) {
    if (!choice || typeof choice.key !== "string" || !choice.key.trim()
        || typeof choice.label !== "string" || !choice.label.trim()) return "each choice needs a key and a label";
    if (keys.has(choice.key)) return "two choices share a key";
    keys.add(choice.key);
    if (choice.image !== undefined && choice.image !== null && typeof choice.image !== "string") return "a choice picture must be a path in the run folder";
  }
  if (d.recommended !== undefined && d.recommended !== null && !keys.has(d.recommended)) return "recommended is not one of the choices";
  if (d.id !== "build_it" && (d.recommended === undefined || d.recommended === null)) return "the decision needs one recommended choice";
  if (!["open", "answered", "picked_for_you"].includes(d.state)) return "decision state invalid";
  if (d.state === "open" && d.answer !== null && d.answer !== undefined) return "an open decision has no answer";
  if (d.state !== "open" && (typeof d.answer !== "string" || !d.answer.trim())) return "an answered decision needs its answer";
  if (d.blocks !== undefined && !Array.isArray(d.blocks)) return "blocks must be a list";
  return "";
}

async function loadDecisionRecord(env, token) {
  if (!decisionTokenOk(token)) return { status: "stopped" };
  const rec = await storeGetJson(env, await decisionKey(token));
  if (!rec || !rec.decision) return { status: "stopped" };
  if (rec.retired === true) return { status: "retired" };
  if (!Number.isFinite(Number(rec.expires_ms))) return { status: "stopped" };
  if (Date.now() > Number(rec.expires_ms)) return { status: "expired" };
  return { status: "ok", rec };
}

// ---- POST /api/decisions (box auth): publish one decision and its pictures ----

async function publishDecision(request, env) {
  const auth = await authenticate(request, env);
  if (!auth) return errorResponse("unauthorized", 401);
  let body; try { body = await request.json(); } catch { return errorResponse("invalid JSON body", 400); }
  if (!body || typeof body !== "object") return errorResponse("decision object required", 400);
  const token = body.token;
  if (!decisionTokenOk(token)) return errorResponse("bad decision token", 400);
  const decision = body.decision;
  const bad = decisionShapeError(decision);
  if (bad) return errorResponse(bad, 400);
  const expiresMs = Date.parse(String(body.expires_at || ""));
  if (!Number.isFinite(expiresMs)) return errorResponse("expires_at required", 400);
  const pictures = {};
  if (body.pictures !== undefined && body.pictures !== null) {
    if (typeof body.pictures !== "object" || Array.isArray(body.pictures)) return errorResponse("pictures must be an object", 400);
    const wanted = new Set((decision.choices || []).map((c) => c.image).filter((v) => typeof v === "string"));
    for (const [image, dataUrl] of Object.entries(body.pictures)) {
      if (!wanted.has(image)) return errorResponse("a picture is not named by a choice", 400);
      if (typeof dataUrl !== "string" || !dataUrl.startsWith("data:image/")) return errorResponse("a picture must be an image", 400);
      pictures[image] = dataUrl;
    }
  }
  const key = await decisionKey(token);
  let scopeErr = null;
  const stored = await casUpdate(env.STORE, key, (cur) => {
    if (cur && cur.decision) {
      // Scope is decided on the fresh record inside the CAS: a box other than
      // the publishing one (stamped from its verified token, never the body)
      // writes nothing. An unstamped record matches no box; admin is exempt,
      // exactly as in boxScopeError's neighbouring routes.
      scopeErr = boxScopeError(auth, cur.company_id, cur.installation_id);
      if (scopeErr) return null;
      if (cur.retired === true) return null;
      if (cur.decision.state !== "open") {
        // First answer wins: an answered record is never overwritten, only retired.
        if (body.retired === true && cur.retired !== true) return { ...cur, retired: true };
        return null;
      }
    } else {
      scopeErr = null;
    }
    return { decision: { ...decision }, expires_ms: expiresMs, pictures, retired: body.retired === true,
      company_id: auth.kind === "box" ? (auth.companyId || null) : null,
      installation_id: auth.kind === "box" ? auth.installationId : null,
      updated_ms: Date.now() };
  });
  if (scopeErr) return errorResponse(scopeErr, 403);
  if (!stored) return errorResponse("decision store busy — retry", 503);
  return jsonResponse({ status: "stored", id: decision.id, unit: decision.unit, state: stored.value.decision.state }, 200);
}

// ---- GET /api/decisions/<token> (box auth): the box reads the answer back ----

async function boxDecision(request, env, token) {
  const auth = await authenticate(request, env);
  if (!auth) return errorResponse("unauthorized", 401);
  if (!decisionTokenOk(token)) return errorResponse("bad decision token", 400);
  const rec = await storeGetJson(env, await decisionKey(token));
  if (!rec || !rec.decision) return errorResponse("not found", 404);
  const scopeErr = boxScopeError(auth, rec.company_id, rec.installation_id);
  if (scopeErr) return errorResponse(scopeErr, 403);
  return jsonResponse({ status: "ok", decision: rec.decision,
    expires_at: new Date(Number(rec.expires_ms)).toISOString(), retired: rec.retired === true });
}

// ---- the one decision shape, as HTML (decision page and progress page) ----

function choiceRecommended(decision, choice) {
  return choice.recommended === true || (decision.recommended !== undefined && decision.recommended !== null && choice.key === decision.recommended);
}

function renderDecisionContent(token, decision, pictures, message) {
  const parts = [];
  if (decision.state !== "open") {
    parts.push(`<p class="answered">${esc(alreadyAnsweredText(decision))}</p>`);
    parts.push(`<p class="question">${esc(decision.question)}</p>`);
    const chosen = (decision.choices || []).find((choice) => choice.key === decision.answer);
    if (chosen) parts.push(`<p class="help">${esc(chosen.label)}</p>`);
    if (decision.state === "picked_for_you") parts.push(`<p class="help">picked for you.</p>`);
    return parts.join("\n");
  }
  if (message) parts.push(messageHtml(message));
  parts.push(`<p class="question">${esc(decision.question)}</p>`);
  parts.push(`<form method="post" action="/d/${esc(token)}" class="choices">`);
  for (const choice of decision.choices || []) {
    const picture = choice.image && pictures ? pictures[choice.image] : null;
    const tag = choiceRecommended(decision, choice) ? `<span class="tag">Recommended</span>` : "";
    parts.push(`<button type="submit" class="choice" name="choice" value="${esc(choice.key)}">${picture ? `<img class="thumb" src="${esc(picture)}" alt="">` : ""}<span class="label">${esc(choice.label)}</span>${tag}</button>`);
  }
  parts.push(`</form>`);
  if (decision.allow_typed_answer) {
    parts.push(`<form method="post" action="/d/${esc(token)}" class="typed"><input type="text" name="typed" aria-label="Type your own answer" placeholder="Or type your own answer"><button type="submit" name="send" value="1">Send my answer</button></form>`);
  }
  if (decision.person_only) {
    parts.push(`<p class="help">This one waits for you.</p>`);
  } else {
    const auto = decision.auto_pick_after_seconds;
    if (auto !== undefined && auto !== null && Number.isFinite(Number(auto)) && Number(auto) > 0) {
      parts.push(`<p class="help">If you do not answer, I will pick the recommended answer for you in ${Math.round(Number(auto) / 60)} minutes.</p>`);
    }
  }
  return parts.join("\n");
}

function decisionPageHtml(token, rec, message) {
  return htmlDocument({
    title: "Your deck needs you",
    content: `<h1>Your deck needs you</h1>\n<section class="card">${renderDecisionContent(token, rec.decision, rec.pictures || {}, message || null)}</section>`,
  });
}

// ---- GET /d/<token>: the decision page (the link is the capability) ----

function goneStatus(status) {
  return status === "expired" || status === "retired" ? 410 : 404;
}

async function decisionPage(env, token) {
  try {
    const found = await loadDecisionRecord(env, token);
    if (found.status !== "ok") return stoppedLinkResponse(goneStatus(found.status));
    return htmlPage(decisionPageHtml(token, found.rec, null), 200);
  } catch {
    const message = messageFor("unexpected");
    return htmlPage(htmlDocument({
      title: "Your deck needs you",
      content: `<h1>Your deck needs you</h1>\n<section class="card">${messageHtml(message)}</section>`,
    }), 503);
  }
}

// ---- the first answer wins (CAS on the record decisions/<hash>.json) ----

async function applyDecisionAnswer(env, token, choice, typed) {
  const found = await loadDecisionRecord(env, token);
  if (found.status !== "ok") return { status: found.status };
  const decision = found.rec.decision;
  if (decision.state !== "open") return { status: "already_answered", decision };
  const raw = (typeof choice === "string" ? choice : "").trim() || (typeof typed === "string" ? typed.trim() : "");
  if (!raw) return { status: "invalid", code: "answer_not_saved" };
  const isKey = (decision.choices || []).some((c) => c.key === raw);
  if (!isKey && !decision.allow_typed_answer) return { status: "invalid", code: "answer_not_saved" };
  const key = await decisionKey(token);
  const when = new Date().toISOString();
  let res;
  try {
    res = await casUpdate(env.STORE, key, (cur) => {
      if (!cur || !cur.decision || cur.retired === true || cur.decision.state !== "open") return null;
      return { ...cur, decision: { ...cur.decision, state: "answered", answer: raw, answered_at: when,
        answered_by: "person", answered_from: "page" } };
    });
  } catch {
    return { status: "error", code: "answer_not_saved" };
  }
  if (!res) return { status: "error", code: "answer_not_saved" };
  if (res.unchanged) {
    const cur = res.value ? res.value.decision : null;
    if (cur && cur.state !== "open") return { status: "already_answered", decision: cur };
    return { status: "error", code: "answer_not_saved" };
  }
  return { status: "answered", decision: res.value.decision };
}

// ---- POST /d/<token>: a plain form post, so one tap answers with no script ----

async function decisionAnswerForm(request, env, token) {
  let choice = "", typed = "";
  try {
    const type = (request.headers.get("content-type") || "").toLowerCase();
    if (type.includes("application/json")) {
      const body = await request.json();
      choice = typeof body.choice === "string" ? body.choice : "";
      typed = typeof body.typed === "string" ? body.typed : (typeof body.answer === "string" ? body.answer : "");
    } else {
      const form = new URLSearchParams(await request.text());
      choice = form.get("choice") || "";
      typed = form.get("typed") || "";
    }
  } catch { /* falls through to the one answer not saved message */ }
  let found;
  try {
    found = await loadDecisionRecord(env, token);
  } catch {
    return htmlPage(htmlDocument({
      title: "Your deck needs you",
      content: `<h1>Your deck needs you</h1>\n<section class="card">${messageHtml(messageFor("unexpected"))}</section>`,
    }), 503);
  }
  if (found.status !== "ok") return stoppedLinkResponse(goneStatus(found.status));
  if (found.rec.decision.state !== "open") return htmlPage(decisionPageHtml(token, found.rec, null), 200);
  const out = await applyDecisionAnswer(env, token, choice, typed);
  if (out.status === "answered" || out.status === "already_answered") {
    return htmlPage(decisionPageHtml(token, { ...found.rec, decision: out.decision }, null), 200);
  }
  if (out.status === "invalid" || out.status === "error") {
    const message = messageFor(out.code || "answer_not_saved");
    return htmlPage(decisionPageHtml(token, found.rec, message), out.status === "invalid" ? 400 : 503);
  }
  return stoppedLinkResponse(goneStatus(out.status));
}

// ---- POST /api/decisions/<token>/answer: the same answer as JSON ----

async function answerDecisionApi(request, env, token) {
  let body; try { body = await request.json(); } catch { return errorResponse("invalid JSON body", 400); }
  if (!body || typeof body !== "object") return errorResponse("invalid JSON body", 400);
  const found = await loadDecisionRecord(env, token);
  if (found.status !== "ok") {
    return jsonResponse({ status: found.status, error: STOPPED_LINK.join("\n") }, goneStatus(found.status));
  }
  if (found.rec.decision.state !== "open") {
    return jsonResponse({ status: "already_answered", answer: found.rec.decision.answer,
      text: alreadyAnsweredText(found.rec.decision) }, 409);
  }
  const out = await applyDecisionAnswer(env, token, body.choice, body.typed !== undefined ? body.typed : body.answer);
  if (out.status === "answered") {
    return jsonResponse({ status: "answered", answer: out.decision.answer,
      text: alreadyAnsweredText(out.decision), decision: out.decision }, 200);
  }
  if (out.status === "already_answered") {
    return jsonResponse({ status: "already_answered", answer: out.decision.answer,
      text: alreadyAnsweredText(out.decision) }, 409);
  }
  if (out.status === "invalid" || out.status === "error") {
    const message = messageFor(out.code || "answer_not_saved");
    return jsonResponse({ status: "error", error: message ? message.text : "" }, out.status === "invalid" ? 422 : 503);
  }
  return jsonResponse({ status: out.status, error: STOPPED_LINK.join("\n") }, goneStatus(out.status));
}

async function routeDecisions(request, env, parts, method) {
  if (parts.length === 2 && method === "POST") return publishDecision(request, env);
  const token = parts[2];
  if (parts.length === 3 && method === "GET") return boxDecision(request, env, token);
  if (parts.length === 4 && parts[3] === "answer" && method === "POST") return answerDecisionApi(request, env, token);
  return errorResponse("not found", 404);
}

// ---- progress: the same numbers every door draws (R51, 03 section 7) ----

function barsFromUnits(units) {
  const total = {}, done = {};
  for (const [name, unit] of Object.entries(units || {})) {
    const label = BARS[String(name).split("/")[0]];
    if (!label) continue;
    total[label] = (total[label] || 0) + 1;
    const state = unit && typeof unit === "object" ? unit.state : unit;
    if (state === "done") done[label] = (done[label] || 0) + 1;
  }
  return Object.values(BARS).filter((label) => total[label]).map((label) => ({
    label, done: done[label] || 0, total: total[label],
  }));
}

function normalizeProgress(body) {
  const title = typeof body.title === "string" ? body.title.trim().slice(0, 200) : "";
  const run = typeof body.run === "string" ? body.run.trim().slice(0, 120) : "";
  const state = RUN_STATES.includes(body.state) ? body.state : "";
  const units = {};
  if (body.units !== undefined && body.units !== null) {
    if (typeof body.units !== "object" || Array.isArray(body.units)) return { error: "units must be an object" };
    for (const [name, unit] of Object.entries(body.units)) {
      if (!UNIT_NAME_RE.test(name)) return { error: "bad unit name" };
      const unitState = typeof unit === "string" ? unit : (unit && unit.state);
      if (!UNIT_STATES.includes(unitState)) return { error: "bad unit state" };
      units[name] = { state: unitState };
    }
  }
  const files = [];
  if (body.files !== undefined && body.files !== null) {
    if (!Array.isArray(body.files)) return { error: "files must be a list" };
    for (const file of body.files.slice(0, 100)) {
      if (!file || typeof file.what !== "string" || !file.what.trim()) return { error: "each file needs a name" };
      const item = { what: file.what.trim().slice(0, 80) };
      if (typeof file.url === "string" && /^(https?:\/\/|\/)/.test(file.url)) item.url = file.url.slice(0, 500);
      files.push(item);
    }
  }
  const decisions = [];
  if (body.decisions !== undefined && body.decisions !== null) {
    if (!Array.isArray(body.decisions)) return { error: "decisions must be a list" };
    for (const item of body.decisions.slice(0, 50)) {
      if (!item || !decisionTokenOk(item.token)) return { error: "bad decision token" };
      const bad = decisionShapeError(item.decision);
      if (bad) return { error: bad };
      decisions.push({ token: item.token, decision: item.decision });
    }
  }
  let error = null;
  if (body.error !== undefined && body.error !== null) {
    if (typeof body.error !== "object" || Array.isArray(body.error)) return { error: "bad error" };
    error = { code: typeof body.error.code === "string" ? body.error.code.slice(0, 64) : "" };
    if (typeof body.error.variant === "string") error.variant = body.error.variant.slice(0, 64);
    if (body.error.fields && typeof body.error.fields === "object" && !Array.isArray(body.error.fields)) error.fields = body.error.fields;
  }
  return { snapshot: { run, title, state, units, files, decisions, error, stored_ms: Date.now() } };
}

// ---- POST /api/progress (box auth): the box pushes the run's current numbers ----

async function postProgress(request, env) {
  const auth = await authenticate(request, env);
  if (!auth) return errorResponse("unauthorized", 401);
  let body; try { body = await request.json(); } catch { return errorResponse("invalid JSON body", 400); }
  if (!body || typeof body !== "object") return errorResponse("progress object required", 400);
  const token = body.token;
  if (!isValidTokenShape(token)) return errorResponse("bad session token", 400);
  const row = await loadSession(env.STORE, token);
  if (!row || !row.value) return errorResponse("session not found", 404);
  const { value: session } = row;
  const scopeErr = boxScopeError(auth, session.company_id, session.installation_id);
  if (scopeErr) return errorResponse(scopeErr, 403);
  const made = normalizeProgress(body);
  if (made.error) return errorResponse(made.error, 400);
  await storePutJson(env, PROGRESS_PREFIX + (await sha256Hex(token)) + ".json", made.snapshot);
  return jsonResponse({ status: "stored", run: made.snapshot.run }, 200);
}

async function loadProgressSnapshot(env, token) {
  const snap = await storeGetJson(env, PROGRESS_PREFIX + (await sha256Hex(token)) + ".json");
  return snap && typeof snap === "object" ? snap : {};
}

function progressStamp(title, state, stateLine, bars, files, decisions, error) {
  return JSON.stringify([title, state, stateLine, bars, files,
    decisions.map((item) => [item.token, item.decision.state, item.decision.answer]), error ? error.text : null]);
}

async function progressView(env, snap) {
  const s = snap && typeof snap === "object" ? snap : {};
  const title = s.title || "Your presentation";
  const state = typeof s.state === "string" ? s.state : "";
  const stateLine = RIGHT_NOW[state] || "Building now.";
  const bars = barsFromUnits(s.units || {});
  const files = Array.isArray(s.files) ? s.files : [];
  const decisions = [];
  for (const item of Array.isArray(s.decisions) ? s.decisions : []) {
    if (!item || !decisionTokenOk(item.token) || !item.decision) continue;
    // Only decisions this worker holds can be shown: the decision page and the
    // first answer live there. The box's snapshot says which ones are still
    // worth showing (an answered-elsewhere one still shows its one line).
    const rec = await storeGetJson(env, await decisionKey(item.token));
    if (!rec || !rec.decision) continue;
    if (rec.retired === true) continue;
    if (!Number.isFinite(Number(rec.expires_ms)) || Date.now() > Number(rec.expires_ms)) continue;
    const decision = rec.decision.state !== "open" ? rec.decision : item.decision;
    decisions.push({ token: item.token, decision, pictures: rec.pictures || {} });
  }
  const error = s.error ? messageFor(s.error.code, s.error.fields, s.error.variant) : null;
  const stamp = progressStamp(title, state, stateLine, bars, files, decisions, error);
  return { title, state, state_line: stateLine, bars, files, decisions, error, stamp };
}

function progressLine(view) {
  return [view.title].concat(view.bars.map((bar) => `${bar.label} ${bar.done}/${bar.total}`)).join("   ");
}

function progressPollScript(token, stamp) {
  return `(function(){var body=document.body;function stampOf(d){return JSON.stringify([d.title,d.state,d.state_line,d.bars,d.files,d.decisions.map(function(x){return [x.token,x.decision.state,x.decision.answer];}),d.error?d.error.text:null]);}setInterval(function(){fetch("/api/sessions/${token}/progress",{cache:"no-store"}).then(function(r){return r.json();}).then(function(d){if(d&&d.status==="ok"&&stampOf(d)!==body.getAttribute("data-stamp")){location.reload();}}).catch(function(){});},5000);})();`;
}

function progressDocument(token, view) {
  const parts = [];
  parts.push(`<h1 id="title">${esc(view.title)}</h1>`);
  parts.push(`<section class="card">`);
  parts.push(`<p class="state" id="state">${esc(view.state_line)}</p>`);
  if (view.bars.length) parts.push(`<p class="line" id="line">${esc(progressLine(view))}</p>`);
  if (view.error) parts.push(messageHtml(view.error));
  parts.push(`<p class="help"><a class="refresh" href="/s/${esc(token)}" id="refresh">Refresh</a></p>`);
  parts.push(`</section>`);
  if (view.files.length) {
    const rows = view.files.map((file) => `<li>${file.url ? `<a href="${esc(file.url)}">${esc(file.what)}</a>` : esc(file.what)}</li>`).join("");
    parts.push(`<section class="card"><h2>Ready now</h2><ul class="files">${rows}</ul></section>`);
  }
  if (view.decisions.length) {
    parts.push(`<h2>I need one answer from you</h2>`);
    for (const item of view.decisions) {
      parts.push(`<section class="card"><h2>Your deck needs you</h2>${renderDecisionContent(item.token, item.decision, item.pictures || {}, null)}</section>`);
    }
  }
  return htmlDocument({
    title: view.title,
    bodyAttrs: `data-stamp="${esc(view.stamp)}"`,
    content: parts.join("\n"),
    script: progressPollScript(token, view.stamp),
  });
}

// ---- GET /s/<token>: the interview link, which is the progress page after Submit ----

async function progressPage(env, token) {
  let row;
  try { row = await loadSession(env.STORE, token); } catch { row = null; }
  if (!row || !row.value || row.value.status !== "complete") return null;
  try {
    const view = await progressView(env, await loadProgressSnapshot(env, token));
    return htmlPage(progressDocument(token, view), 200);
  } catch {
    const error = messageFor("unexpected");
    const view = { title: "Your presentation", state: "", state_line: "Building now.", bars: [], files: [], decisions: [], error, stamp: "" };
    return htmlPage(progressDocument(token, view), 200);
  }
}

// ---- GET /api/sessions/<token>/progress: the page's live refresh ----

async function sessionProgress(env, token) {
  const row = await loadSession(env.STORE, token);
  if (!row || !row.value) return errorResponse("session not found", 404);
  const view = await progressView(env, await loadProgressSnapshot(env, token));
  return jsonResponse({
    status: "ok", stamp: view.stamp, title: view.title, state: view.state, state_line: view.state_line,
    bars: view.bars, files: view.files,
    decisions: view.decisions.map((item) => ({ token: item.token, decision: item.decision })),
    error: view.error,
  });
}

// ---- U45: interview helpers (04 Part 2 rules 5 and 9; Part 3 review screen) ------------------
// On-file answers, drafts and the cost guess for an interview that is still open. They are only
// SHOWN: nothing here writes an answer. A draft becomes an answer when the person taps it and the
// page posts it to /answers with the tap record. One record per session id, so a renewed link
// keeps its drafts and no other session can read them.

const HELPERS_PREFIX = "helpers/";
const HELPER_FIELDS = {
  on_file: ["audience", "offer_name", "final_price", "offer_stack", "brand_primary"],
  drafts: ["pain_points", "teaching_steps", "title", "named_methodology"],
  plan: ["cost_guess"],
  ready: ["signature_pages"],
};
const HELPER_TEXT_MAX = 4000;
const HELPER_IDEAS_MAX = 3;

const helperText = (v) => typeof v === "string" && v.trim() !== "" && v.length <= HELPER_TEXT_MAX;

/** { value } holding only known fields, or { error } naming the first bad one. */
function normalizeHelpers(body) {
  const value = {};
  for (const [part, fields] of Object.entries(body)) {
    if (!Object.hasOwn(HELPER_FIELDS, part)) return { error: "unknown helper part" };
    if (part === "ready") {
      if (!Array.isArray(fields) || fields.length > HELPER_FIELDS.ready.length) return { error: "ready must be a short list of known flags" };
      const seen = new Set();
      for (const flag of fields) {
        if (typeof flag !== "string" || !HELPER_FIELDS.ready.includes(flag) || seen.has(flag)) return { error: "unknown flag in ready" };
        seen.add(flag);
      }
      value.ready = [...fields];
      continue;
    }
    if (!fields || typeof fields !== "object" || Array.isArray(fields)) return { error: part + " must be an object" };
    value[part] = {};
    for (const [id, v] of Object.entries(fields)) {
      if (!HELPER_FIELDS[part].includes(id)) return { error: "unknown field in " + part };
      const ideas = part === "drafts" && Array.isArray(v) && v.length > 0 && v.length <= HELPER_IDEAS_MAX && v.every(helperText);
      if (!ideas && !helperText(v)) return { error: "bad text for " + id };
      value[part][id] = v;
    }
  }
  return { value };
}

/** Box auth, inside the box's own company and installation only. A part that is sent replaces that
 *  part; a part that is not sent stays, so two senders never wipe each other. */
async function postHelpers(request, env, token) {
  const auth = await authenticate(request, env);
  if (!auth) return errorResponse("unauthorized", 401);
  const row = await loadOpenSession(env, token); if (row.error) return row.error;
  const { session } = row;
  const scopeErr = boxScopeError(auth, session.company_id, session.installation_id);
  if (scopeErr) return errorResponse(scopeErr, 403);
  let body; try { body = await request.json(); } catch { return errorResponse("invalid JSON body", 400); }
  if (!body || typeof body !== "object" || Array.isArray(body)) return errorResponse("helpers object required", 400);
  const made = normalizeHelpers(body);
  if (made.error) return errorResponse(made.error, 400);
  const res = await casUpdate(env.STORE, helpersKey(session, token), (cur) => ({ ...cur, ...made.value }));
  if (!res) return errorResponse("helpers conflict — retry", 503);
  return jsonResponse({ status: "stored" });
}

/** The page's read. PD-106: a session with a confirmation code guards this read too, because
 *  on-file answers are the business's own data. */
async function getHelpers(request, env, token) {
  const row = await loadOpenSession(env, token); if (row.error) return row.error;
  const codeErr = confirmCodeError(request, row.session); if (codeErr) return codeErr;
  return jsonResponse((await storeGetJson(env, helpersKey(row.session, token))) || {});
}

function helpersKey(session, token) { return HELPERS_PREFIX + (session.session_id || token) + ".json"; }

// ---- U24: look samples on the last interview question (04 Part 3 question 12; R27) ------------
// The box makes 3 sample slides as soon as the brand answer is saved, then 3 more each time the
// person taps "Show me 3 more" — at most twice, so at most 9 pictures. This worker keeps the
// session's look record (one state object plus one small picture record per landed sample), takes
// the box's updates, and serves the look screen's live read. Pictures are stored as base64 JSON
// so the in-memory test store and R2 hold them the same way.

const LOOK_PREFIX = "looks/";
const LOOK_KEYS = ["a", "b", "c"];
const LOOK_SETS_MAX = 3;                    // 3 pictures, then "Show me 3 more" twice: 9 at most (R27)
const LOOK_PICTURE_MAX_B64 = 8 * 1024 * 1024;

function lookKey(session) { return LOOK_PREFIX + (session.session_id || session.token) + ".json"; }
function lookPictureKey(session, set, key) { return LOOK_PREFIX + (session.session_id || session.token) + "/" + set + "-" + key + ".json"; }

function exampleLookSvg(bg, accent, ink) {
  const svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360">'
    + '<rect width="640" height="360" fill="' + bg + '"/>'
    + '<rect x="48" y="62" width="96" height="8" fill="' + accent + '"/>'
    + '<rect x="48" y="88" width="440" height="30" rx="4" fill="' + ink + '"/>'
    + '<rect x="48" y="132" width="330" height="16" rx="3" fill="' + accent + '" opacity="0.85"/>'
    + '<rect x="48" y="186" width="544" height="120" rx="12" fill="' + accent + '" opacity="0.16"/>'
    + '<circle cx="566" cy="66" r="24" fill="' + accent + '"/>'
    + '</svg>';
  return "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
}

/** The 3 ready-made example looks that ship with the mini app (R27): shown when the box is
 *  offline or has no look record yet. The screen marks them "example". */
function exampleLooks() {
  return [
    { key: "a", label: "Warm Ivory", picture: exampleLookSvg("#FBF7F4", "#C9A24B", "#231F20") },
    { key: "b", label: "Bold Crimson", picture: exampleLookSvg("#FFF7F2", "#C8104E", "#231F20") },
    { key: "c", label: "Clean Gold", picture: exampleLookSvg("#FCF8F0", "#B8860B", "#1E2A32") },
  ];
}

/** { value } with only known fields, or { error } naming the first bad one. */
function normalizeLookState(body) {
  const state = body.state;
  if (!["making", "ready", "examples", "unavailable"].includes(state)) return { error: "bad look state" };
  const seconds = Number(body.seconds);
  if (!Number.isFinite(seconds) || seconds < 1 || seconds > 600) return { error: "bad seconds" };
  const value = { state, seconds: Math.round(seconds) };
  if (body.price_line !== undefined && body.price_line !== null) {
    if (typeof body.price_line !== "string" || !body.price_line.trim() || body.price_line.length > 300) return { error: "bad price line" };
    value.price_line = body.price_line.trim();
  }
  if (body.samples !== undefined && body.samples !== null) {
    if (!Array.isArray(body.samples) || body.samples.length > LOOK_SETS_MAX * LOOK_KEYS.length) return { error: "bad samples" };
    const seen = new Set();
    value.samples = [];
    for (const s of body.samples) {
      if (!s || typeof s !== "object" || Array.isArray(s)) return { error: "bad sample" };
      const set = Number(s.set);
      if (!LOOK_KEYS.includes(s.key)) return { error: "bad sample key" };
      if (!Number.isInteger(set) || set < 1 || set > LOOK_SETS_MAX) return { error: "bad sample set" };
      if (typeof s.label !== "string" || !s.label.trim() || s.label.length > 80) return { error: "bad sample label" };
      const id = set + "-" + s.key;
      if (seen.has(id)) return { error: "two samples share one key" };
      seen.add(id);
      value.samples.push({ key: s.key, set, label: s.label.trim() });
    }
  }
  return { value };
}

/** Box auth: the box saves the look state and the names of the samples that have landed. It
 *  never sets `want` or `show`: those change only when the person taps "Show me 3 more". */
async function postLookState(request, env, token) {
  const auth = await authenticate(request, env);
  if (!auth) return errorResponse("unauthorized", 401);
  const row = await loadOpenSession(env, token); if (row.error) return row.error;
  const { session } = row;
  const scopeErr = boxScopeError(auth, session.company_id, session.installation_id);
  if (scopeErr) return errorResponse(scopeErr, 403);
  let body; try { body = await request.json(); } catch { return errorResponse("invalid JSON body", 400); }
  if (!body || typeof body !== "object" || Array.isArray(body)) return errorResponse("look object required", 400);
  const made = normalizeLookState(body);
  if (made.error) return errorResponse(made.error, 400);
  const res = await casUpdate(env.STORE, lookKey(session), (cur) => {
    const base = cur && typeof cur === "object" ? cur : { want: 3, show: 1, asked: 0 };
    const next = { ...base, ...made.value };
    next.samples = made.value.samples !== undefined ? made.value.samples : (base.samples || []);
    next.want = Number(base.want) || 3;
    next.show = Number(base.show) || 1;
    next.asked = Number(base.asked) || 0;
    next.updated_ms = Date.now();
    return next;
  });
  if (!res) return errorResponse("look store busy — retry", 503);
  return jsonResponse({ status: "stored", want: res.value.want, show: res.value.show, asked: res.value.asked });
}

/** Box auth: what the box needs to know — how many sets of 3 the person has asked for. */
async function getLookStateForBox(request, env, token) {
  const auth = await authenticate(request, env);
  if (!auth) return errorResponse("unauthorized", 401);
  const row = await loadOpenSession(env, token); if (row.error) return row.error;
  const { session } = row;
  const scopeErr = boxScopeError(auth, session.company_id, session.installation_id);
  if (scopeErr) return errorResponse(scopeErr, 403);
  const rec = (await storeGetJson(env, lookKey(session))) || {};
  return jsonResponse({
    status: "ok",
    state: rec.state || "none",
    want: Number(rec.want) || 3, show: Number(rec.show) || 1, asked: Number(rec.asked) || 0,
    samples: Array.isArray(rec.samples) ? rec.samples : [],
  });
}

/** What the look screen reads: the shown set's landed samples (with picture links), or the
 *  shipped examples when there is no live look record. */
function lookView(rec, token) {
  if (!rec || rec.state === "unavailable" || rec.state === "examples") {
    return { state: "examples", examples: exampleLooks() };
  }
  const show = Number(rec.show) || 1;
  const samples = (Array.isArray(rec.samples) ? rec.samples : [])
    .filter((s) => Number(s.set) === show)
    .map((s) => ({ key: s.key, label: s.label, set: show,
      picture: "/api/sessions/" + token + "/look/picture?set=" + show + "&key=" + encodeURIComponent(s.key) }));
  return { state: rec.state || "making", seconds: Number(rec.seconds) || 30,
    price_line: rec.price_line || "", want: Number(rec.want) || 3, show, samples };
}

/** The look screen's read (capability; guarded by the confirmation code when the session has one). */
async function getLookView(request, env, token) {
  const row = await loadOpenSession(env, token); if (row.error) return row.error;
  const codeErr = confirmCodeError(request, row.session); if (codeErr) return codeErr;
  const rec = await storeGetJson(env, lookKey(row.session));
  return jsonResponse(lookView(rec, token));
}

/** "Show me 3 more": at most twice (R27). Each tap moves the screen to the next set of 3. */
async function postLookMore(request, env, token) {
  const row = await loadOpenSession(env, token); if (row.error) return row.error;
  const codeErr = confirmCodeError(request, row.session); if (codeErr) return codeErr;
  const res = await casUpdate(env.STORE, lookKey(row.session), (cur) => {
    if (!cur || typeof cur !== "object") return null;
    const asked = Number(cur.asked) || 0;
    if (asked >= LOOK_SETS_MAX - 1) return null;
    const nextAsked = asked + 1;
    return { ...cur, asked: nextAsked, want: 3 * (nextAsked + 1), show: nextAsked + 1,
      state: "making", updated_ms: Date.now() };
  });
  if (!res || res.unchanged) {
    const cur = res && res.value ? res.value : await storeGetJson(env, lookKey(row.session));
    if (!cur) return errorResponse("no look samples yet", 404);
    return errorResponse("no more samples — pick the closest one", 409);
  }
  return jsonResponse({ status: "making", want: res.value.want, show: res.value.show, asked: res.value.asked });
}

/** Box auth: one finished sample picture, base64 in JSON. */
async function postLookPicture(request, env, token) {
  const auth = await authenticate(request, env);
  if (!auth) return errorResponse("unauthorized", 401);
  const row = await loadOpenSession(env, token); if (row.error) return row.error;
  const { session } = row;
  const scopeErr = boxScopeError(auth, session.company_id, session.installation_id);
  if (scopeErr) return errorResponse(scopeErr, 403);
  let body; try { body = await request.json(); } catch { return errorResponse("invalid JSON body", 400); }
  if (!body || typeof body !== "object" || Array.isArray(body)) return errorResponse("picture object required", 400);
  const set = Number(body.set);
  if (!LOOK_KEYS.includes(body.key) || !Number.isInteger(set) || set < 1 || set > LOOK_SETS_MAX) return errorResponse("bad sample key", 400);
  if (body.content_type !== "image/png") return errorResponse("a picture must be a PNG", 400);
  if (typeof body.b64 !== "string" || !body.b64 || body.b64.length > LOOK_PICTURE_MAX_B64) return errorResponse("bad picture data", 400);
  let bytes; try { bytes = atob(body.b64); } catch { return errorResponse("a picture must be valid base64", 400); }
  if (bytes.length < 8 || bytes.slice(1, 4) !== "PNG") return errorResponse("a picture must be a PNG", 400);
  await storePutJson(env, lookPictureKey(session, set, body.key), { content_type: "image/png", b64: body.b64, uploaded_ms: Date.now() });
  return jsonResponse({ status: "stored", set, key: body.key });
}

function b64Bytes(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

/** The look screen's picture read (capability; confirmation code guarded like the other business data). */
async function getLookPicture(request, env, token, url) {
  const row = await loadOpenSession(env, token); if (row.error) return row.error;
  const codeErr = confirmCodeError(request, row.session); if (codeErr) return codeErr;
  const set = Number(url.searchParams.get("set") || 0);
  const key = url.searchParams.get("key") || "";
  if (!LOOK_KEYS.includes(key) || !Number.isInteger(set) || set < 1 || set > LOOK_SETS_MAX) return errorResponse("bad sample key", 400);
  const rec = await storeGetJson(env, lookPictureKey(row.session, set, key));
  if (!rec || typeof rec.b64 !== "string") return errorResponse("picture not found", 404);
  return new Response(b64Bytes(rec.b64), { status: 200, headers: {
    "content-type": "image/png", "cache-control": "no-store", "x-content-type-options": "nosniff" } });
}

/** The page (pages/index.html) draws the look choices as text and reads its helpers only once,
 *  at boot. This small script is added to the interview page for an open session whose question
 *  set includes the look question: it asks the worker for the live look state, draws each
 *  sample picture as it lands, keeps the waiting line and the price line, and offers "Show me
 *  3 more" at most twice. The page file itself is not changed. */
function lookClient() {
  var token = "";
  try {
    var m = /\/s\/([0-9a-f]{32})/i.exec(location.pathname || "");
    if (m) token = m[1].toLowerCase();
    if (!token) {
      var q = new URLSearchParams(location.search || "").get("t") || "";
      if (/^[0-9a-f]{32}$/i.test(q)) token = q.toLowerCase();
    }
  } catch (e) { token = ""; }
  if (!token) return;
  var rawFetch = window.fetch ? window.fetch.bind(window) : null;
  if (!rawFetch) return;
  var code = "";
  window.fetch = function (url, opts) {
    try {
      var h = opts && opts.headers;
      if (h) {
        var c = h["x-confirm-code"] || (h.get && h.get("x-confirm-code"));
        if (c) code = c;
      }
    } catch (e) {}
    return rawFetch(url, opts);
  };
  function hdrs() { var h = {}; if (code) h["x-confirm-code"] = code; return h; }
  var keys = ["a", "b", "c"];
  var state = { look: null, busy: false };
  var pics = {};
  function hasClass(e, name) { return (" " + String(e.className || "") + " ").indexOf(" " + name + " ") !== -1; }
  function make(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function empty(e) { while (e.firstChild) e.removeChild(e.firstChild); if (e.textContent) e.textContent = ""; }
  function group() {
    var stage = document.getElementById("stage");
    if (!stage || !stage.querySelectorAll) return null;
    var gs = stage.querySelectorAll('[role="radiogroup"]');
    for (var i = 0; i < gs.length; i++) if (gs[i].getAttribute("aria-label") === "Look") return gs[i];
    return null;
  }
  function picUrl(src) {
    if (!src) return "";
    if (src.indexOf("data:") === 0 || src.indexOf("blob:") === 0) return src;
    if (pics[src] === undefined) {
      pics[src] = "";
      rawFetch(src, { cache: "no-store", redirect: "error", headers: hdrs() }).then(function (r) {
        if (!r.ok) throw new Error("picture");
        return r.blob();
      }).then(function (b) {
        pics[src] = URL.createObjectURL(b);
        paint();
      }).catch(function () { pics[src] = ""; });
    }
    return pics[src];
  }
  function paint() {
    var g = group();
    if (!g) return;
    var wrap = g.parent || g;
    var look = state.look || null;
    var examples = !look || look.state === "examples" || look.state === "unavailable";
    var items = examples ? ((look && look.examples) || []) : (look.samples || []);
    var sig = JSON.stringify([examples ? "ex" : "live", look && look.state, look && look.want, look && look.show,
      look && look.price_line, look && look.seconds,
      items.map(function (s) { return [s.key, s.label, picUrl(s.picture)]; }), state.busy]);
    if (g.getAttribute("data-look-sig") === sig) return;
    g.setAttribute("data-look-sig", sig);
    var btns = [];
    for (var i = 0; i < g.children.length; i++) if (hasClass(g.children[i], "opt")) btns.push(g.children[i]);
    for (var j = 0; j < btns.length; j++) {
      var key = keys[j] || String.fromCharCode(97 + j);
      var item = null;
      for (var k = 0; k < items.length; k++) if (items[k].key === key) item = items[k];
      var b = btns[j];
      empty(b);
      var label = "Sample " + key.toUpperCase();
      if (item) label += " — " + item.label + (examples ? " (example)" : "");
      b.appendChild(make("span", "look-label", label));
      if (item) {
        var pic = picUrl(item.picture);
        if (pic) {
          var img = document.createElement("img");
          img.className = "look-pic";
          img.setAttribute("alt", (examples ? "Example look: " : "Sample look: ") + item.label);
          img.setAttribute("src", pic);
          b.appendChild(img);
        }
      }
    }
    var panel = null;
    for (var c = 0; c < wrap.children.length; c++) if (hasClass(wrap.children[c], "look-live")) panel = wrap.children[c];
    if (!panel) { panel = make("div", "look-live"); wrap.appendChild(panel); }
    empty(panel);
    if (examples) return;
    if (look.state === "making" && items.length < 3) {
      panel.appendChild(make("p", "help", "Making your 3 samples. About " + (look.seconds || 30) + " seconds."));
    }
    if (look.price_line) {
      var own = false;
      for (var p = 0; p < wrap.children.length; p++) {
        var ch = wrap.children[p];
        if (ch !== panel && ch.tagName === "P" && ch.textContent === look.price_line) own = true;
      }
      if (!own) panel.appendChild(make("p", "help", look.price_line));
    }
    var want = Number(look.want || 3);
    if (want < 9) {
      var more = make("button", "ghost look-more", "Show me 3 more");
      more.disabled = !!state.busy;
      more.onclick = function () {
        if (state.busy) return;
        state.busy = true;
        paint();
        rawFetch("/api/sessions/" + token + "/look/more", { method: "POST", redirect: "error", headers: hdrs(), body: "{}" })
          .then(function () { state.busy = false; fetchLook(); })
          .catch(function () { state.busy = false; fetchLook(); });
      };
      panel.appendChild(more);
    } else {
      panel.appendChild(make("p", "help", "Pick the closest one. You can ask for changes after the build."));
    }
  }
  function fetchLook() {
    rawFetch("/api/sessions/" + token + "/look", { cache: "no-store", redirect: "error", headers: hdrs() })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { state.look = d || null; paint(); })
      .catch(function () { paint(); });
  }
  fetchLook();
  function loop() { fetchLook(); setTimeout(loop, 700); }
  setTimeout(loop, 700);
}

async function hasLookQuestion(env, token) {
  let row;
  try { row = await loadSession(env.STORE, token); } catch { row = null; }
  if (!row || !row.value || row.value.status !== "open") return false;
  if (Number(row.value.expires_at) <= nowSeconds()) return false;
  try {
    const payload = singleQuestionPayload(JSON.parse(row.value.questions_json));
    return (payload.questions || []).some((q) => q && q.id === "look");
  } catch { return false; }
}

/** The interview page for an open session whose questions include look, with the look script.
 *  Everything else (complete -> progress page, old question set, other assets) stays as it was. */
async function lookInterviewPage(env, request, token) {
  if (!env.ASSETS) return null;
  if (!(await hasLookQuestion(env, token))) return null;
  const res = await env.ASSETS.fetch(request);
  if (!res || !res.ok) return res;
  const type = (res.headers.get("content-type") || "").toLowerCase();
  if (!type.includes("text/html")) return res;
  let html = await res.text();
  const script = "<script>(" + lookClient.toString() + ")();</script>\n";
  const at = html.toLowerCase().lastIndexOf("</body>");
  html = at >= 0 ? html.slice(0, at) + script + html.slice(at) : html + script;
  const headers = new Headers(res.headers);
  headers.delete("content-length");
  headers.set("cache-control", "no-store");
  return new Response(html, { status: res.status, headers });
}

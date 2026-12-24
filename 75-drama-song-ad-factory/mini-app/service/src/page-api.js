// ============================================================================
// page-api.js — Drama Studio service: the phone page's data routes (W1 U2)
//
// The page needs three things nothing served before this unit: its session
// (orders, draft, the real-wait line), a draft that survives closing the page,
// and the answer validation `POST /api/studio/orders` never did (index.js:265
// stored only the title). SPEC §1.3-1.4, §4, §5.
//
// ROUTES (SPEC §4) — `pageRoute` returns a Response, or null when the path is
// not one of its own, so index.js can hand the request to the next module.
//   GET  /api/studio/session  any key
//   PUT  /api/studio/draft    link or machine key
//   POST /api/studio/read-page  link or machine key (U19, page-read.js)
//
// THE AGNES HALF OF A CHECK-IN (W2-wiring-U3) — index.js dispatches pageRoute
// BEFORE its own routes, so POST /api/studio/checkin reaches this module first
// and index.js's handler still answers it untouched. `absorbAgnesCheckIn` reads
// the two fields the box adds to that body (SPEC A11 / A2), stores each one
// only when its value actually changed, and then returns null so the check-in
// itself is index.js's. A check-in carrying neither field costs nothing.
//
// ALSO EXPORTS (consumed by index.js in W2, not routes themselves):
//   validateReplies(replies, uploadIds, replyIds) — the SPEC §4 limits, one place
//   deleteDraft(objects, clientId)      — R2 has no delete, so `{}` marker
//
// ctx (the shape W2 builds after authorizeClient; the same object link.js and
// approvals-api.js receive) — pageRoute reads exactly these:
//   store, objects, auth, body, url, nowMs, ok, fail, project
//   objects — index.js's r2Store(env.DRAMA_STUDIO): { objectGet, objectPut }
//   project — index.js's project(order, nowMs) projection for each order
// ============================================================================

'use strict';

import { scopePath } from './ids.js';
import { DEFAULT_OPTION, OPTIONS, clientKeys, lastCheckIn, optionLine } from './options.js';
import { listKeys } from './support.js';
import { orderRetentionKind, withRetentionKind } from './retention.js';
import { AF_PAGE_UNREADABLE, COULD_NOT_READ_PAGE, readPage } from './page-read.js';
import { shippedPrices } from './prices.js';

export const AF_ORDER_INVALID = 'AF-DS-ORDER-INVALID';
export const AF_DRAFT_KIND = 'AF-DS-DRAFT-KIND';

/** SPEC §4 limits. */
export const MAX_REPLIES = 20;
export const MAX_REPLY_CHARS = 2000;
/** U19 — an answer with details is its first line, then ONE line of JSON (the
 *  told story or script, the character rows, the ticked items). A script does
 *  not fit in 2000 characters; every plain answer keeps the limit above. */
export const MAX_DETAILED_REPLY_CHARS = 20000;
/** U-Z11 — a question id is a short slug ("offer", "episode_length"), never a
 *  block of text a client can post at the service. */
export const MAX_REPLY_ID_CHARS = 64;
export const MAX_UPLOAD_IDS = 10;
export const MAX_SESSION_ORDERS = 20;

const DRAFT_FILE = 'draft.json';

/** SPEC A2/B1 — the remembered Agnes answer as the page reads it. A value
 *  outside this list is never stored: an unrecognised report leaves the stored
 *  answer alone instead of replacing it with garbage. */
const AGNES_REMEMBERED = ['unknown', 'yes', 'no'];
const AGNES_REMEMBERED_DEFAULT = 'unknown';
/** U51 — the one line about the client's own plan is a sentence, never a page. */
const MAX_OWN_PLAN_LINE_CHARS = 200;

/**
 * The one validator for the client's answers, used by PUT /api/studio/draft
 * here and by POST /api/studio/orders in index.js (W2). The strings travel to
 * the box unchanged — intake_card.py stays the only semantic validator; this
 * is the size/type gate that keeps a bad body from reaching storage.
 *
 * U-Z11 (S75-106) — `replyIds` is the third, optional list: the id of the
 * question each answer belongs to, in the same order as `replies`. A page older
 * than this change sends none, and its answers are read by position as before.
 * A page that sends them must send one per answer: a list that has drifted out
 * of step would put the brief on the wrong screens, so it is refused here.
 *
 * @returns {{ok:true, replies:string[], uploadIds:string[], replyIds?:string[]} |
 *           {ok:false, code:string, message:string}}
 */
export function validateReplies(replies, uploadIds, replyIds) {
  if (!Array.isArray(replies)) {
    return { ok: false, code: AF_ORDER_INVALID, message: 'replies must be the list of answers you gave.' };
  }
  if (replies.length > MAX_REPLIES) {
    return { ok: false, code: AF_ORDER_INVALID, message: `replies must hold at most ${MAX_REPLIES} answers.` };
  }
  for (const reply of replies) {
    if (typeof reply !== 'string') {
      return { ok: false, code: AF_ORDER_INVALID, message: 'every reply must be text.' };
    }
    const cap = /^[^\n]+\n\{[^\n]*\}$/.test(reply) ? MAX_DETAILED_REPLY_CHARS : MAX_REPLY_CHARS;
    if (reply.length > cap) {
      return { ok: false, code: AF_ORDER_INVALID, message: `each reply must be at most ${cap} characters.` };
    }
  }
  const ids = uploadIds === undefined || uploadIds === null ? [] : uploadIds;
  if (!Array.isArray(ids)) {
    return { ok: false, code: AF_ORDER_INVALID, message: 'upload_ids must be a list.' };
  }
  if (ids.length > MAX_UPLOAD_IDS) {
    return { ok: false, code: AF_ORDER_INVALID, message: `upload_ids must hold at most ${MAX_UPLOAD_IDS} entries.` };
  }
  for (const id of ids) {
    if (typeof id !== 'string') {
      return { ok: false, code: AF_ORDER_INVALID, message: 'every upload id must be text.' };
    }
  }
  const out = { ok: true, replies, uploadIds: ids };
  // Absent means an old page: no ids to check, and the brief reads by position.
  if (replyIds === undefined || replyIds === null) return out;
  if (!Array.isArray(replyIds) || replyIds.length !== replies.length) {
    return { ok: false, code: AF_ORDER_INVALID, message: 'Every answer travels with the question it answers.' };
  }
  for (const replyId of replyIds) {
    if (typeof replyId !== 'string' || replyId.length > MAX_REPLY_ID_CHARS) {
      return { ok: false, code: AF_ORDER_INVALID, message: 'every question id must be short text.' };
    }
  }
  out.replyIds = replyIds;
  return out;
}

/**
 * @param {Request} request
 * @param {object} ctx see the header; the caller already authorized the key.
 * @returns {Promise<Response|null>} null when the path is not this module's
 */
export async function pageRoute(request, ctx) {
  const path = ctx.url.pathname;
  if (request.method === 'GET' && path === '/api/studio/session') return sessionRoute(ctx);
  if (request.method === 'PUT' && path === '/api/studio/draft') return draftRoute(ctx);
  if (request.method === 'POST' && path === '/api/studio/read-page') return readPageRoute(ctx);
  if (request.method === 'POST' && path === '/api/studio/checkin') {
    // Read first, then null: index.js runs the whole check-in as before.
    await absorbAgnesCheckIn(ctx);
    return null;
  }
  return null;
}

/**
 * SPEC A11 / A2 — the Agnes fields the box adds to its check-in body:
 *   `agnes_remembered`  "unknown" | "yes" | "no"
 *   `agnes_progress`    the run's `control/agnes-progress.json` for one project,
 *                       either `{order_id: ...}` wrapped by the bridge or the
 *                       whole map `{<order_id>: record}`.
 *   `own_plan_ready`, `own_plan_line`   (U51, T04-23) sent only where the client's
 *                       own plan may be picked as the video maker. They ride the
 *                       remembered answer: a report without them is a no, so an
 *                       older computer, or a plan that is gone, hides the choice.
 *                       shortcut: with two computers the last report counts; keep
 *                       one per key if a client ever has the plan on only one.
 *
 * STORAGE (BUILD-PLAN W2-wiring-U3): the remembered answer rides the client's
 * own record and the progress rides the per-run status record — the order — so
 * no new key and no new per-check-in KV write exists. Each write happens only
 * when the value differs from what is stored, which is the KV-free check-in
 * rule (v2.9.44): a 2-minute check-in that reports the same answer writes
 * nothing at all. The phone may not report either field (SPEC §3).
 *
 * @returns {Promise<{stored:number}>} how many records this body changed.
 */
async function absorbAgnesCheckIn(ctx) {
  const { store, auth, body, nowMs } = ctx;
  if (!body || typeof body !== 'object') return { stored: 0 };
  const hasAnswer = typeof body.agnes_remembered === 'string';
  const hasProgress = body.agnes_progress !== undefined && body.agnes_progress !== null;
  if (!hasAnswer && !hasProgress) return { stored: 0 };
  const kind = auth.record && auth.record.kind;
  if (kind !== 'box' && kind !== 'machine') return { stored: 0 };

  const clientId = auth.client_id;
  let stored = 0;

  if (AGNES_REMEMBERED.includes(body.agnes_remembered)) {
    const record = await clientRecord(store, clientId);
    const own_plan_line = body.own_plan_ready === true ? ownPlanLine(body) : undefined;
    if (record.agnes_remembered !== body.agnes_remembered || record.own_plan_line !== own_plan_line) {
      await store.kvPut(`client:${clientId}`, JSON.stringify(withRetentionKind({ ...record, agnes_remembered: body.agnes_remembered, own_plan_line }, 'enrollment_record')));
      stored += 1;
    }
  }

  for (const [orderId, progress] of progressEntries(body.agnes_progress)) {
    const raw = await store.kvGet(`order:${clientId}:${orderId}`);
    if (!raw) continue; // An id this client does not own writes nothing.
    let order;
    try {
      order = JSON.parse(raw);
    } catch {
      continue;
    }
    if (JSON.stringify(order.agnes_progress || null) === JSON.stringify(progress)) continue;
    await store.kvPut(`order:${clientId}:${orderId}`, JSON.stringify(withRetentionKind({ ...order, agnes_progress: progress, agnes_progress_at: nowMs }, orderRetentionKind(order))));
    stored += 1;
  }
  return { stored };
}

/** R2 has no delete in the adapter, so an empty marker stands for "no draft".
 *  W2 calls this after Lock it in. The draft holds the client's intake answers,
 *  so it carries the intake_answer class even when it is only the `{}` marker. */
export async function deleteDraft(objects, clientId) {
  await objects.objectPut(scopePath(clientId, DRAFT_FILE), JSON.stringify(withRetentionKind({}, 'intake_answer')));
}

// ---------------------------------------------------------------------------
// Routes
// ---------------------------------------------------------------------------

async function sessionRoute(ctx) {
  const { store, objects, auth, nowMs, ok, project } = ctx;
  const clientId = auth.client_id;

  const orders = [];
  for (const name of await listKeys(store, `order:${clientId}:`)) {
    const raw = await store.kvGet(name);
    if (!raw) continue;
    try {
      orders.push(JSON.parse(raw));
    } catch {
      // A record this route cannot read is skipped, never guessed at.
    }
  }
  orders.sort((a, b) => (Number(b.created_at) || 0) - (Number(a.created_at) || 0));

  const record = await clientRecord(store, clientId);
  const shown = orders.slice(0, MAX_SESSION_ORDERS);
  return ok({
    client_id: clientId,
    key_kind: auth.record.kind,
    option: OPTIONS.includes(record.option) ? record.option : DEFAULT_OPTION,
    option_line: optionLine(record, nowMs, await lastCheckIn(objects, clientId), await clientKeys(store, clientId)),
    draft: await readDraft(objects, clientId),
    orders: shown.map((order) => project(order, nowMs)),
    // SPEC A11 / A2 — read straight off the two records above: this route
    // writes nothing, and it adds no read to get either value.
    agnes_remembered: AGNES_REMEMBERED.includes(record.agnes_remembered)
      ? record.agnes_remembered
      : AGNES_REMEMBERED_DEFAULT,
    // U51, T04-23 — may this client pick their own plan as the video maker?
    own_plan_ready: Boolean(ownPlanLine(record)),
    own_plan_line: ownPlanLine(record) || '',
    agnes_progress: progressByOrder(shown),
    // U19, R-PRICE-1 — the prices in the model lists, each with its link.
    prices: await shippedPrices(),
  });
}

/** U19, R-UI-2 — read the client's pasted link into questions 3, 4 and 5.
 *  shortcut: no per-client count of reads; add one if a link is ever misused,
 *  since each read can cost the operator one writing call. */
async function readPageRoute(ctx) {
  const { auth, body, env, ok, fail } = ctx;
  const kind = auth.record && auth.record.kind;
  if (kind !== 'link' && kind !== 'machine') {
    return fail(403, AF_DRAFT_KIND, 'Only a personal link or a paired computer reads a page.');
  }
  const choices = (Array.isArray(body.choices) ? body.choices : [])
    .filter((c) => typeof c === 'string' && c.length > 0 && c.length <= 80).slice(0, 10);
  const found = await readPage(body.url, choices, env || {});
  return found ? ok(found) : fail(422, AF_PAGE_UNREADABLE, COULD_NOT_READ_PAGE);
}

async function draftRoute(ctx) {
  const { store, objects, auth, body, nowMs, ok, fail } = ctx;
  const kind = auth.record && auth.record.kind;
  // SPEC §3: a box enrolls, checks in and claims; it never speaks for the
  // phone. Only the client's own two keys save the client's own answers.
  if (kind !== 'link' && kind !== 'machine') {
    return fail(403, AF_DRAFT_KIND, 'Only a personal link or a paired computer saves the draft.');
  }
  const checked = validateReplies(body.replies, body.upload_ids);
  if (!checked.ok) return fail(400, checked.code, checked.message);

  const updated_at = nowMs;
  // U-Z08 — the photos the client added ride the draft too, so a page closed
  // between an upload and Lock it in still sends the ids with the order.
  await objects.objectPut(
    scopePath(auth.client_id, DRAFT_FILE),
    // The draft is the client's intake answers: the intake_answer class.
    JSON.stringify(withRetentionKind({ replies: checked.replies, upload_ids: checked.uploadIds, updated_at }, 'intake_answer')),
  );
  return ok({ updated_at });
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

async function clientRecord(store, clientId) {
  const raw = await store.kvGet(`client:${clientId}`);
  return raw ? JSON.parse(raw) : { client_id: clientId, option: DEFAULT_OPTION, last_check_in: null };
}

/** The line about the own plan that a report or a client record holds, or
 *  undefined, which JSON leaves out of the record. */
function ownPlanLine({ own_plan_line: line }) {
  return typeof line === 'string' && line && line.length <= MAX_OWN_PLAN_LINE_CHARS ? line : undefined;
}

/** `{<order_id>: record}` for the projects this session shows. A project with
 *  no stored record is simply absent, never `null`. */
function progressByOrder(orders) {
  const out = {};
  for (const order of orders) {
    if (order && order.agnes_progress && typeof order.agnes_progress === 'object') {
      out[order.order_id] = order.agnes_progress;
    }
  }
  return out;
}

/** The check-in body's progress as the same map: one record (the bridge names
 *  the project with `order_id`) or the whole map, whichever the box sent. */
function progressEntries(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return [];
  if (typeof value.order_id === 'string' && value.order_id) return [[value.order_id, value]];
  return Object.entries(value).filter(([, record]) => record && typeof record === 'object' && !Array.isArray(record));
}

/** `{replies, updated_at}` or null — where null also covers the `{}` marker,
 *  a missing object and anything unparseable (never a throw on the phone). */
async function readDraft(objects, clientId) {
  const obj = await objects.objectGet(scopePath(clientId, DRAFT_FILE));
  if (!obj) return null;
  let draft;
  try {
    draft = JSON.parse(obj.value);
  } catch {
    return null;
  }
  if (!draft || typeof draft !== 'object' || !Array.isArray(draft.replies)) return null;
  return {
    replies: draft.replies,
    // U-Z08 — a draft written before this change has no ids; it reads as none.
    upload_ids: Array.isArray(draft.upload_ids)
      ? draft.upload_ids.filter((id) => typeof id === 'string')
      : [],
    updated_at: typeof draft.updated_at === 'number' ? draft.updated_at : null,
  };
}

// ============================================================================
// second-delivery.test.mjs — U39 repair (R-DEL-2)
//
//   node --test 75-drama-song-ad-factory/mini-app/service/test/second-delivery.test.mjs
//
// A changed video is delivered a second time. From `delivered` and from `done`
// (accepted, downloaded, or the 14-day timer) the new link replaces the old
// one and every delivery clock restarts for the new video. The same link again
// is a retry: 200, nothing written. A cancelled order stays cancelled.
// ============================================================================

import test from 'node:test';
import assert from 'node:assert/strict';

import { handle } from '../src/index.js';
import { buildKeyRecord, mintKey } from '../src/keys.js';
import { randomClientId } from '../src/ids.js';
import { DAY_MS, resolveOrderState, transition, AF_STATE_TERMINAL } from '../src/lifecycle.js';
import { get, memStore, post } from './fakes.mjs';

const DAY = DAY_MS;
const L1 = 'https://media.example/v/1.mp4';
const L2 = 'https://media.example/v/2.mp4';
const W1 = 'https://media.example/v/1-wide.mp4';
const W2 = 'https://media.example/v/2-wide.mp4';

/** Object store with delete + prefix list, as cleanup-on-finish.test.mjs. */
function memFiles() {
  const files = new Map();
  return {
    _files: files,
    objectGet: async (p) => (files.has(p) ? { value: files.get(p) } : null),
    objectPut: async (p, v) => { files.set(p, v); },
    objectDelete: async (p) => { files.delete(p); },
    objectList: async (prefix) => [...files.keys()].filter((k) => k.startsWith(prefix)),
  };
}

async function boxWithKey(store) {
  const clientId = randomClientId();
  const minted = await mintKey();
  const record = await buildKeyRecord({ clientId, kind: 'box', secret: minted.secret, nowMs: Date.now() });
  await store.kvPut(`key:${record.fingerprint}`, JSON.stringify(record));
  return { clientId, key: minted.secret };
}

/** One order, already delivered once with L1. Returns its ids and raw record. */
async function deliveredOrder() {
  const store = memStore();
  const objects = memFiles();
  const { clientId, key } = await boxWithKey(store);
  const intake = `clients/${clientId}/intake/u_1.jpg`;
  await store.kvPut(`upload:${clientId}:u_1`, JSON.stringify({ upload_id: 'u_1', object_path: intake }));
  objects._files.set(intake, 'the client photo');
  const created = await handle(post('/api/studio/orders',
    { title: 'Spring Sale', replies: ['1'], upload_ids: ['u_1'] }, key), {}, store, objects);
  assert.equal(created.status, 201);
  const orderId = (await created.json()).order.order_id;
  for (const event of ['claim', 'ready']) {
    const moved = await handle(post(`/api/studio/orders/${orderId}/state`, { event }, key), {}, store, objects);
    assert.equal(moved.status, 200, event);
  }
  const first = await handle(post(`/api/studio/orders/${orderId}/state`,
    { event: 'deliver', delivery: { url: L1, kind: 'ghl' } }, key), {}, store, objects);
  assert.equal(first.status, 200);
  assert.equal(objects._files.has(intake), false, 'first delivery cleaned the intake file');
  const raw = () => JSON.parse(store._mem.get(`order:${clientId}:${orderId}`));
  const put = (order) => store.kvPut(`order:${clientId}:${orderId}`, JSON.stringify(order));
  const deliver = (url, wideUrl) => handle(post(`/api/studio/orders/${orderId}/state`,
    { event: 'deliver', delivery: { url, kind: 'ghl', ...(wideUrl === undefined ? {} : { wide_url: wideUrl }) } }, key), {}, store, objects);
  return { store, objects, clientId, key, orderId, intake, raw, put, deliver };
}

test('lifecycle: deliver again from delivered and from done; cancelled/expired never', () => {
  const t0 = Date.UTC(2026, 9, 10, 12, 0, 0);
  const delivered = {
    state: 'delivered', delivered_at: t0 - DAY, downloaded_at: t0 - DAY, accepted_at: t0 - DAY, done_at: t0,
  };
  const again = transition(delivered, 'deliver', { nowMs: t0 });
  assert.equal(again.ok, true);
  assert.equal(again.order.state, 'delivered');
  assert.equal(again.order.delivered_at, t0, 'the delivery clock restarts');
  for (const stamp of ['downloaded_at', 'accepted_at', 'done_at']) {
    assert.equal(again.order[stamp], undefined, `${stamp} of the old video is gone`);
  }
  assert.equal(resolveOrderState(again.order, t0 + DAY).state, 'delivered',
    'the new video is not done at once, and not before its own 14 days');

  const done = { state: 'done', delivered_at: t0 - 20 * DAY, done_at: t0 - DAY };
  assert.equal(transition(done, 'deliver', { nowMs: t0 }).order.state, 'delivered');
  assert.equal(transition(done, 'cancel', { nowMs: t0 }).code, AF_STATE_TERMINAL, 'done takes no cancel');
  assert.equal(transition({ state: 'cancelled' }, 'deliver', { nowMs: t0 }).code, AF_STATE_TERMINAL);
  assert.equal(transition({ state: 'expired' }, 'deliver', { nowMs: t0 }).code, AF_STATE_TERMINAL);
});

test('second delivery after a download replaces the link and clears the download stamp', async () => {
  const s = await deliveredOrder();
  const downloaded = { ...s.raw(), delivered_at: Date.now() - DAY, downloaded_at: Date.now() - 1000 };
  await s.put(downloaded);
  const read = await handle(get(`/api/studio/orders/${s.orderId}`, s.key), {}, s.store, s.objects);
  assert.equal((await read.json()).order.state, 'done', 'downloaded reads as done before the change');

  const moved = await s.deliver(L2);
  assert.equal(moved.status, 200);
  const order = (await moved.json()).order;
  assert.equal(order.state, 'delivered');
  assert.equal(order.delivery.url, L2, 'Premiere now points at the new video');
  assert.equal(order.availability, 'available', 'the 7-day fallback counts from the new delivery');
  assert.ok(order.delivered_at > downloaded.delivered_at, 'delivered_at moved to the second delivery');
  assert.equal(s.raw().downloaded_at, undefined);
});

test('second delivery from stored done (accepted) clears acceptance and restarts timers', async () => {
  const s = await deliveredOrder();
  await s.put({ ...s.raw(), state: 'done', done_at: Date.now() - DAY, accepted_at: Date.now() - DAY });
  const moved = await s.deliver(L2);
  assert.equal(moved.status, 200);
  const order = (await moved.json()).order;
  assert.equal(order.state, 'delivered');
  assert.equal(order.delivery.url, L2);
  assert.equal(s.raw().accepted_at, undefined);
  assert.equal(s.raw().done_at, undefined);
});

test('second delivery after the 14-day timer ran out is delivered again, not done', async () => {
  const s = await deliveredOrder();
  const aged = { ...s.raw(), delivered_at: Date.now() - 15 * DAY };
  await s.put(aged);
  const read = await handle(get(`/api/studio/orders/${s.orderId}`, s.key), {}, s.store, s.objects);
  const before = (await read.json()).order;
  assert.equal(before.state, 'done');
  assert.equal(before.state_reason, 'done-timer-14d');

  const moved = await s.deliver(L2);
  assert.equal(moved.status, 200);
  const order = (await moved.json()).order;
  assert.equal(order.state, 'delivered');
  assert.equal(order.availability, 'available');
  assert.ok(order.delivered_at > aged.delivered_at + 14 * DAY, 'a fresh 14 days for the new video');
});

test('the same delivery sent twice by a retry changes nothing and is no error', async () => {
  const s = await deliveredOrder();
  const aged = { ...s.raw(), delivered_at: Date.now() - DAY };
  await s.put(aged);
  const storedBefore = s.store._mem.get(`order:${s.clientId}:${s.orderId}`);
  s.objects._files.set(s.intake, 'intake again');

  const retry = await s.deliver(L1);
  assert.equal(retry.status, 200);
  assert.equal((await retry.json()).order.delivery.url, L1);
  assert.equal(s.store._mem.get(`order:${s.clientId}:${s.orderId}`), storedBefore,
    'the stored record is untouched: no new stamps, no clock restart');
  assert.equal(s.objects._files.has(s.intake), true, 'a retry does not even re-run the cleanup');

  const changed = await s.deliver(L2);
  assert.equal(changed.status, 200, 'a different link is a changed video, not a retry');
  assert.equal(s.objects._files.has(s.intake), false, 'the changed delivery cleans up as usual');
  assert.ok(s.raw().delivered_at > aged.delivered_at);
});

test('a wide link is kept beside the tall one and read back', async () => {
  const s = await deliveredOrder();
  const moved = await s.deliver(L1, W1);
  assert.equal(moved.status, 200);
  const order = (await moved.json()).order;
  assert.equal(order.delivery.url, L1, 'the tall link stays first');
  assert.equal(order.delivery.wide_url, W1, 'the wide link is kept beside it');
  assert.equal(order.delivery.kind, 'ghl');
  assert.equal(s.raw().delivery.wide_url, W1, 'the wide link is what is stored');
  const read = await handle(get(`/api/studio/orders/${s.orderId}`, s.key), {}, s.store, s.objects);
  assert.equal((await read.json()).order.delivery.wide_url, W1, 'a later read hands the wide link back');
});

test('a wide link that is no https link refuses the whole delivery and the order does not move', async () => {
  const s = await deliveredOrder();
  const storedBefore = s.store._mem.get(`order:${s.clientId}:${s.orderId}`);
  for (const bad of ['http://media.example/v/wide.mp4', '', 42, null]) {
    const refused = await s.deliver(L2, bad);
    assert.equal(refused.status, 400, JSON.stringify(bad));
    assert.equal((await refused.clone().json()).code, 'AF-DS-DELIVERY-INVALID');
    assert.equal(s.store._mem.get(`order:${s.clientId}:${s.orderId}`), storedBefore,
      'nothing is stored for a refused delivery');
  }
});

test('the same two links again by a retry changes nothing; only the wide one changed is a fresh delivery', async () => {
  const s = await deliveredOrder();
  const first = await s.deliver(L2, W1);
  assert.equal(first.status, 200);
  const aged = { ...s.raw(), delivered_at: Date.now() - DAY };
  await s.put(aged);
  const storedBefore = s.store._mem.get(`order:${s.clientId}:${s.orderId}`);
  s.objects._files.set(s.intake, 'intake again');

  const retry = await s.deliver(L2, W1);
  assert.equal(retry.status, 200);
  assert.equal((await retry.json()).order.delivery.wide_url, W1);
  assert.equal(s.store._mem.get(`order:${s.clientId}:${s.orderId}`), storedBefore,
    'the same two links are a retry: no new stamps, no clock restart');
  assert.equal(s.objects._files.has(s.intake), true, 'a retry does not even re-run the cleanup');

  const changed = await s.deliver(L2, W2);
  assert.equal(changed.status, 200, 'only the wide link changed, so this is a fresh delivery');
  const order = (await changed.json()).order;
  assert.equal(order.delivery.url, L2);
  assert.equal(order.delivery.wide_url, W2);
  assert.ok(order.delivered_at > aged.delivered_at, 'the delivery clock restarts for the changed wide video');
  assert.equal(s.objects._files.has(s.intake), false, 'the fresh delivery cleans up as usual');
});

test('one link alone stores and answers the very same bytes as before', async () => {
  const s = await deliveredOrder();
  const oneLink = JSON.stringify({ url: L1, kind: 'ghl', retention_kind: 'ghl_media' });
  assert.equal(JSON.stringify(s.raw().delivery), oneLink, 'no wide_url key appears when none was sent');
  const read = await handle(get(`/api/studio/orders/${s.orderId}`, s.key), {}, s.store, s.objects);
  assert.equal(JSON.stringify((await read.json()).order.delivery), oneLink);

  const wide = await s.deliver(L2, W1);
  assert.equal(wide.status, 200);
  const backToOne = await s.deliver(L2);
  assert.equal(backToOne.status, 200, 'dropping the wide link is a changed delivery');
  assert.equal(JSON.stringify(s.raw().delivery),
    JSON.stringify({ url: L2, kind: 'ghl', retention_kind: 'ghl_media' }),
    'a delivery with one link again stores no wide_url');
});

test('a cancelled order stays cancelled when a second delivery is posted', async () => {
  const s = await deliveredOrder();
  await s.put({ ...s.raw(), state: 'cancelled' });
  const storedBefore = s.store._mem.get(`order:${s.clientId}:${s.orderId}`);
  const refused = await s.deliver(L2);
  assert.equal(refused.status, 409);
  assert.equal((await refused.json()).code, AF_STATE_TERMINAL);
  assert.equal(s.store._mem.get(`order:${s.clientId}:${s.orderId}`), storedBefore);
  const read = await handle(get(`/api/studio/orders/${s.orderId}`, s.key), {}, s.store, s.objects);
  assert.equal((await read.json()).order.state, 'cancelled');
});

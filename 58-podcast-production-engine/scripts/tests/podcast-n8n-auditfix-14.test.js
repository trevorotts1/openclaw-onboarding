#!/usr/bin/env node
// Behavioral checks for the Skill 58 n8n exports touched by audit fix 14.
// Runs the exported Code-node source in-process; no network. Run from the repo root:
//   node 58-podcast-production-engine/scripts/tests/podcast-n8n-auditfix-14.test.js
const fs = require('fs'); const path = require('path'); const assert = require('assert');
const dir = path.join(__dirname, '..', '..', 'config', 'n8n');
function load(f) { const w = JSON.parse(fs.readFileSync(path.join(dir, f), 'utf8')); return [w, Object.fromEntries(w.nodes.map(n => [n.name, n]))]; }

// Entry guard: a request asking for a private episode or a draft status never
// passes as a public publish.
{
  const [w, N] = load('podbean-publish.workflow.json');
  const code = N['Guard  --  Validate Required Payload Fields'].parameters.jsCode;
  const guard = (body) => new Function('$', '$input', code)(
    () => ({ first: () => ({ json: { body } }) }), { all: () => [] })[0].json;
  const base = {
    podcast_id: 'c1', audio_url: 'https://a.example/x.mp3', image_url: 'https://a.example/i.jpg',
    title: 'Episode title', description: 'A real show note. '.repeat(20),
    publish_date: '2027-01-01T00:00:00Z', client_email: 'a@b.co', client_last_name: 'Doe',
    idempotency_key: 'k1', contract_version: '2'
  };
  assert.strictEqual(guard(base).guard_ok, true);
  assert.strictEqual(guard({ ...base, type: 'private' }).guard_ok, false);
  assert.strictEqual(guard({ ...base, status: 'draft' }).guard_ok, false);
}
// Readback failure: the response claims a rollback only when the rollback call
// was confirmed; otherwise it says the episode may still be public.
{
  const [w, N] = load('podbean-publish.workflow.json');
  const expr = N['Respond  --  Publish Readback Failed'].parameters.responseBody;
  const fn = new Function('$', 'return ' + expr.replace(/^=\{\{/, '').replace(/\}\}$/, ''));
  const run = (rollback) => fn((name) => ({
    first: () => ({ json: name.startsWith('Podbean  --  Rollback')
      ? rollback
      : { episode: { id: 'E1' }, readback_errors: ['readback: logo is empty'] } })
  }));
  const unconfirmed = run({ statusCode: 500, body: {} });
  assert.strictEqual(unconfirmed.rolled_back, false);
  assert.ok(unconfirmed.detail.includes('may still be public'));
  assert.ok(!/rolled back|rollback to draft was confirmed/i.test(unconfirmed.detail));
  const timedOut = run({});
  assert.strictEqual(timedOut.rolled_back, false);
  assert.ok(timedOut.detail.includes('may still be public'));
  const confirmed = run({ statusCode: 200, body: { episode: { status: 'draft' } } });
  assert.strictEqual(confirmed.rolled_back, true);
  assert.ok(confirmed.detail.includes('confirmed'));
  const stillLive = run({ statusCode: 200, body: { episode: { status: 'publish' } } });
  assert.strictEqual(stillLive.rolled_back, false);
  assert.ok(stillLive.detail.includes('may still be public'));
  const tg = (n, b = 0) => ((w.connections[n] || {}).main || [])[b] ? w.connections[n].main[b].map(x => x.node) : [];
  assert.deepStrictEqual(tg('IF  --  Readback Passed', 1), ['Podbean  --  Rollback Unpublish Created Episode']);
  assert.ok(tg('Podbean  --  Rollback Unpublish Created Episode').includes('Respond  --  Publish Readback Failed'));
}
// Idempotent replay is refused when the request channel differs from the
// channel stored on the earlier result; a matching channel still replays.
{
  const [w, N] = load('podbean-publish.workflow.json');
  const verdictJson = (row, proposed) => new Function('$', '$input', 'Date', N['Idempotency  --  Determine Verdict'].parameters.jsCode)(
    () => ({ first: () => ({ json: { body: { idempotency_key: 'k1', podcast_id: proposed, source: 's' } } }) }),
    { all: () => row ? [{ json: row }] : [] }, Date)[0].json;
  const row = { idempotency_key: 'k1', status: 'completed', permalink_url: 'https://x.example/e/1', episode_number: 5, channel_id: 'chan-a' };
  const same = verdictJson(row, 'chan-a');
  assert.strictEqual(same.idempotency_verdict, 'replay');
  assert.strictEqual(same.stored_permalink_url, 'https://x.example/e/1');
  const different = verdictJson(row, 'chan-b');
  assert.strictEqual(different.idempotency_verdict, 'channel_mismatch');
  assert.strictEqual(different.idempotency_is_replay, false);
  assert.strictEqual(different.idempotency_is_in_flight, true);
  assert.strictEqual(different.idempotency_refusal_reason, 'channel_mismatch');
  assert.strictEqual(different.stored_permalink_url, '');
  assert.ok(N['Respond  --  Idempotency In Flight'].parameters.responseBody.includes('idempotency_refusal_reason'));
}
console.log('selftest_auditfix14: all checks passed');

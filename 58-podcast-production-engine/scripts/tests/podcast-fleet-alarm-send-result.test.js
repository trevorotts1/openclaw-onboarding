#!/usr/bin/env node
// Behavioral checks for the Skill 58 fleet alarm export: outbox send result
// (audit fix 17). Runs the exported Alerts - record send result Code-node
// source in-process; no network.
//   node 58-podcast-production-engine/scripts/tests/podcast-fleet-alarm-send-result.test.js
const fs = require('fs'); const path = require('path'); const assert = require('assert');
const w = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'config', 'n8n', 'podcast-fleet-alarm.workflow.json'), 'utf8'));
const N = Object.fromEntries(w.nodes.map(n => [n.name, n]));

function record(plan, results) {
  const $ = (name) => ({
    all: () => {
      if (name === 'Alerts - list messages to send') return plan.map(j => ({ json: j }));
      return [];
    },
  });
  const fn = new Function('$', '$input', 'Date', N['Alerts - record send result'].parameters.jsCode);
  return fn($, { all: () => results.map(j => ({ json: j })) }, Date).map(it => it.json);
}

const plan = [{ out_id: 'out-1', attempts: 0 }, { out_id: 'out-2', attempts: 2 }];

// A returned Telegram message id (direct or under result) marks the row sent.
{
  const out = record([plan[0]], [{ message_id: 42 }]);
  assert.strictEqual(out[0].status, 'sent');
  assert.strictEqual(out[0].attempts, 1);
  assert.ok(out[0].sent_at);
}
{
  const out = record([plan[0]], [{ ok: true, result: { message_id: 7 } }]);
  assert.strictEqual(out[0].status, 'sent');
}

// A reply without a message id is not proof: it stays pending for retry.
{
  const out = record([plan[0]], [{ ok: true }]);
  assert.strictEqual(out[0].status, 'pending');
  assert.strictEqual(out[0].sent_at, '');
  assert.strictEqual(out[0].attempts, 1);
}
// A missing result and an error stay pending too.
{
  const out = record([plan[0]], []);
  assert.strictEqual(out[0].status, 'pending');
}
{
  const out = record([plan[0]], [{ error: 'send failed' }]);
  assert.strictEqual(out[0].status, 'pending');
}
// Positional pairing: a failed first item never marks the second row sent.
{
  const out = record(plan, [{ error: 'timeout' }, { message_id: 55 }]);
  assert.strictEqual(out[0].out_id, 'out-1');
  assert.strictEqual(out[0].status, 'pending');
  assert.strictEqual(out[1].out_id, 'out-2');
  assert.strictEqual(out[1].status, 'sent');
  assert.strictEqual(out[1].attempts, 3);
}
console.log('selftest_fleet_alarm_send_result: all checks passed');

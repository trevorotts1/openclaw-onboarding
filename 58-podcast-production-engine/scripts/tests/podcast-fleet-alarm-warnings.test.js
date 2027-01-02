#!/usr/bin/env node
// Behavioral checks for the Skill 58 fleet alarm export: unchanged warnings and
// their outbox ids (audit fix 17). Runs the exported Alarm - evaluate Code-node
// source in-process; no network.
//   node 58-podcast-production-engine/scripts/tests/podcast-fleet-alarm-warnings.test.js
const fs = require('fs'); const path = require('path'); const assert = require('assert');
const w = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'config', 'n8n', 'podcast-fleet-alarm.workflow.json'), 'utf8'));
const N = Object.fromEntries(w.nodes.map(n => [n.name, n]));

function evaluate(reply, stateRows, outboxRows, interval) {
  const plan = [
    { kind: 'run', operator_chat_id: 'test-operator-chat', config_ok: true,
      coverage_ok: true, coverage_state: 'ok', boxes_planned: 1, interval_key: interval,
      config: { every_minutes: 5, warn_after_missed_checkins: 2, escalate_after_missed_checkins: 3 } },
    { kind: 'box', box_key: 'box-1', client_key: 'client-1', tick: 'tick-1' },
  ];
  const exec = [{ json: { exitCode: 0, stdout: JSON.stringify(reply) } }];
  const $ = (name) => ({
    all: () => {
      if (name === 'Alarm - plan box checks') return plan.map(j => ({ json: j }));
      if (name === 'Check-in - invoke fixed command') return exec;
      if (name === 'State - read per-box state') return stateRows.map(j => ({ json: j }));
      if (name === 'Outbox - read ledger') return outboxRows.map(j => ({ json: j }));
      return [];
    },
  });
  const fn = new Function('$', '$input', 'Date', N['Alarm - evaluate'].parameters.jsCode);
  return fn($, { all: () => [] }, Date).map(it => it.json);
}

function unhealthyReply(lastRun) {
  return {
    schema: 'podcast-monitor-checkin/1', status: 'unhealthy', ok: false, tick: 'tick-1',
    box_key: 'box-1', ran_monitor: false, run_note: 'interval_already_ran',
    monitor_exit: null, last_run: lastRun, fresh: true, last_good_run: '2027-01-01T11:00:00Z',
    tasks: { journey_sweep: { ok: false, last_success: '2027-01-01T11:00:00Z', reason: 'exit 1' } },
    missing_tasks: [], failed_tasks: ['journey_sweep'],
    config: { every_minutes: 5, warn_after_missed_checkins: 2, escalate_after_missed_checkins: 3 },
    pending_alerts: [], pending_alerts_total: 0, checked_at: '2027-01-01T12:00:05Z',
  };
}

function blockedReply(reason) {
  return {
    schema: 'podcast-monitor-checkin/1', status: 'blocked_model_path', ok: false,
    tick: 'tick-1', box_key: 'box-1', reason, checked_at: '2027-01-01T12:00:05Z',
  };
}

function stateOf(out) {
  return out.find(j => j.kind === 'state' && j.box_key === 'box-1');
}

function outboxOfKind(out, kind) {
  return out.filter(j => j.kind === 'outbox' && j.msg_kind === kind);
}

// Unhealthy reads: the same failing tasks with a newer last_run stay quiet.
{
  const state1 = [{ box_key: 'box-1', last_interval: '1', consecutive_misses: 0,
    alert_stage: 'none', reads_state: 'ok', recovery_pending: 'no' }];
  const run1 = evaluate(unhealthyReply('2027-01-01T12:00:00Z'), state1, [], '297000000');
  const reads1 = outboxOfKind(run1, 'reads');
  assert.strictEqual(reads1.length, 1);
  const nextState = [Object.assign({ last_interval: '1' }, stateOf(run1))];
  const sent = [Object.assign({}, reads1[0], { status: 'sent' })];
  const run2 = evaluate(unhealthyReply('2027-01-01T12:05:00Z'), nextState, sent, '297000001');
  assert.strictEqual(outboxOfKind(run2, 'reads').length, 0);
  // After a healthy recovery the same failing state warns again with a new id.
  const recovered = [Object.assign({}, stateOf(run1), { reads_state: 'ok', recovery_pending: 'no' })];
  const run3 = evaluate(unhealthyReply('2027-01-01T12:10:00Z'), recovered, sent, '297000002');
  const reads3 = outboxOfKind(run3, 'reads');
  assert.strictEqual(reads3.length, 1);
  assert.notStrictEqual(reads3[0].out_id, reads1[0].out_id);
}

// Blocked model path: the same reason is sent once, not every interval, and
// again only after a later recovery.
{
  const state1 = [{ box_key: 'box-1', last_interval: '1', consecutive_misses: 1,
    alert_stage: 'warned', last_good_reads_at: '2027-01-01T11:00:00Z',
    reads_state: 'ok', recovery_pending: 'no' }];
  const run1 = evaluate(blockedReply('route uses a model'), state1, [], '297000000');
  const blocked1 = outboxOfKind(run1, 'blocked');
  assert.strictEqual(blocked1.length, 1);
  assert.ok(blocked1[0].out_id.startsWith('blocked|box-1|'), blocked1[0].out_id);
  assert.ok(blocked1[0].out_id.endsWith('|2027-01-01T11:00:00Z'), blocked1[0].out_id);
  const nextState = [Object.assign({}, stateOf(run1))];
  const sent = [Object.assign({}, blocked1[0], { status: 'sent' })];
  const run2 = evaluate(blockedReply('route uses a model'), nextState, sent, '297000001');
  assert.strictEqual(outboxOfKind(run2, 'blocked').length, 0);
  const recoveredState = [Object.assign({}, nextState[0],
    { last_good_reads_at: '2027-01-01T12:30:00Z' })];
  const run3 = evaluate(blockedReply('route uses a model'), recoveredState, sent, '297000002');
  const blocked3 = outboxOfKind(run3, 'blocked');
  assert.strictEqual(blocked3.length, 1);
  assert.notStrictEqual(blocked3[0].out_id, blocked1[0].out_id);
}
console.log('selftest_fleet_alarm_warnings: all checks passed');

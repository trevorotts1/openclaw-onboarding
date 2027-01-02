#!/usr/bin/env node
// Behavioral checks for the Skill 58 fleet alarm export: pending alert backlog.
// Runs the exported Alarm - evaluate Code-node source in-process; no network.
//   node 58-podcast-production-engine/scripts/tests/podcast-fleet-alarm-pending.test.js
const fs = require('fs'); const path = require('path'); const assert = require('assert');
const dir = path.join(__dirname, '..', '..', 'config', 'n8n');
const w = JSON.parse(fs.readFileSync(path.join(dir, 'podcast-fleet-alarm.workflow.json'), 'utf8'));
const N = Object.fromEntries(w.nodes.map(n => [n.name, n]));

function evaluate(reply) {
  const interval = '297000000';
  const plan = [
    { kind: 'run', operator_chat_id: 'test-operator-chat', config_ok: true,
      coverage_ok: true, coverage_state: 'ok', boxes_planned: 1, interval_key: interval,
      config: { every_minutes: 5, warn_after_missed_checkins: 2, escalate_after_missed_checkins: 3 } },
    { kind: 'box', box_key: 'box-1', client_key: 'client-1', tick: 'tick-1' },
  ];
  const state = [
    { box_key: '_coverage', reads_state: 'ok' },
    { box_key: 'box-1', last_interval: '296999000', consecutive_misses: 0,
      alert_stage: 'none', reads_state: 'ok', recovery_pending: 'no' },
  ];
  const exec = [{ json: { exitCode: 0, stdout: JSON.stringify(reply) } }];
  const $ = (name) => ({
    all: () => {
      if (name === 'Alarm - plan box checks') return plan.map(j => ({ json: j }));
      if (name === 'Check-in - invoke fixed command') return exec;
      if (name === 'State - read per-box state') return state.map(j => ({ json: j }));
      if (name === 'Outbox - read ledger') return [];
      return [];
    },
  });
  const fn = new Function('$', '$input', 'Date', N['Alarm - evaluate'].parameters.jsCode);
  return fn($, { all: () => [] }, Date).map(it => it.json);
}

function reply(total, alerts) {
  return {
    schema: 'podcast-monitor-checkin/1', status: 'ok', ok: true, tick: 'tick-1', box_key: 'box-1',
    ran_monitor: false, run_note: 'interval_already_ran', monitor_exit: null,
    last_run: '2027-01-01T12:00:00Z', fresh: true, last_good_run: '2027-01-01T12:00:00Z',
    tasks: { journey_sweep: { ok: true, last_success: '2027-01-01T12:00:00Z', reason: 'ok' } },
    missing_tasks: [], failed_tasks: [],
    config: { every_minutes: 5, warn_after_missed_checkins: 2, escalate_after_missed_checkins: 3 },
    pending_alerts: alerts, pending_alerts_total: total, checked_at: '2027-01-01T12:00:05Z',
  };
}

const alert = (id, n) => ({
  id, at: '2027-01-01T11:5' + n + ':00Z', client: 'show-a', service: 'journey',
  failure_class: 'stuck_case', severity: 'status', message: 'Pending alert ' + n,
  episodes: [], owner: 'operator', affected_guests: 1, oldest_wait_minutes: n,
  escalated: false, rc_or_error: 'exit 1',
});

// More waiting than the check-in was given: the alarm names the backlog.
{
  const out = evaluate(reply(57, [alert('aaaaaaaaaaaaaaaa', '1'), alert('bbbbbbbbbbbbbbbb', '2')]));
  const relayed = out.filter(j => j.kind === 'outbox' && String(j.out_id).startsWith('relay|box-1|'));
  assert.strictEqual(relayed.length, 2);
  const backlog = out.filter(j => j.kind === 'outbox' && String(j.out_id).startsWith('relay-backlog|box-1|'));
  assert.strictEqual(backlog.length, 1);
  assert.strictEqual(backlog[0].msg_kind, 'relay_backlog');
  assert.ok(backlog[0].text.includes('57'), backlog[0].text);
  assert.ok(backlog[0].text.includes('newest 2'), backlog[0].text);
  assert.ok(backlog[0].text.includes('55 more are waiting than the alarm was given'), backlog[0].text);
}

// Nothing dropped: no backlog message.
{
  const out = evaluate(reply(2, [alert('aaaaaaaaaaaaaaaa', '1'), alert('bbbbbbbbbbbbbbbb', '2')]));
  const backlog = out.filter(j => j.kind === 'outbox' && String(j.out_id).startsWith('relay-backlog|'));
  assert.strictEqual(backlog.length, 0);
}
console.log('selftest_fleet_alarm_pending: all checks passed');

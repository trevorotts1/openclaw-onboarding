#!/usr/bin/env node
// Behavioral checks for the Skill 58 fleet alarm export: per-box wait bound and
// serial enrollment capacity (audit fix 17). Runs the exported Alarm - plan box
// checks Code-node source in-process; no network.
//   node 58-podcast-production-engine/scripts/tests/podcast-fleet-alarm-capacity.test.js
const fs = require('fs'); const path = require('path'); const assert = require('assert');
const dir = path.join(__dirname, '..', '..');
const w = JSON.parse(fs.readFileSync(path.join(dir, 'config', 'n8n', 'podcast-fleet-alarm.workflow.json'), 'utf8'));
const N = Object.fromEntries(w.nodes.map(n => [n.name, n]));

function plan(every, expected, boxCount) {
  const cfgRows = [
    { key: 'every_minutes', value: String(every) },
    { key: 'warn_after_missed_checkins', value: '2' },
    { key: 'escalate_after_missed_checkins', value: '3' },
    { key: 'expected_boxes', value: String(expected) },
    { key: 'operator_chat_id', value: 'test-operator-chat' },
  ];
  const roster = [];
  for (let i = 0; i < boxCount; i++) {
    roster.push({ box_key: 'box-' + i, client_key: 'client-' + i, transport_alias: 'alias-' + i });
  }
  const $ = (name) => ({
    all: () => {
      if (name === 'Config - read alarm settings') return cfgRows.map(j => ({ json: j }));
      if (name === 'Roster - read every page') return roster.map(j => ({ json: j }));
      if (name === 'State - read per-box state') return [];
      return [];
    },
  });
  const fn = new Function('$', '$input', 'Date', N['Alarm - plan box checks'].parameters.jsCode);
  return fn($, { all: () => [] }, Date).map(it => it.json);
}

function waitOf(box) {
  const m = /--budget-seconds (\d+)/.exec(box.command);
  assert.ok(m, box.command);
  return Number(m[1]);
}

function wrapOf(box) {
  const m = /timeout -k 2 (\d+)s ssh/.exec(box.command);
  assert.ok(m, box.command);
  return Number(m[1]);
}

// 25 boxes at 5 minutes: wait 5s, wrapper 8s, worst case 25 * 10 = 250s <= 300s.
{
  const out = plan(5, 25, 25);
  const boxes = out.filter(j => j.kind === 'box');
  const run = out.find(j => j.kind === 'run');
  assert.strictEqual(boxes.length, 25);
  assert.strictEqual(waitOf(boxes[0]), 5);
  assert.strictEqual(wrapOf(boxes[0]), 8);
  assert.ok(25 * (waitOf(boxes[0]) + 5) <= 5 * 60);
  assert.strictEqual(run.boxes_planned, 25);
  assert.strictEqual(run.coverage_ok, true, JSON.stringify(run));
}

// 27 boxes is the hard enrollment cap at 5 minutes: 27 * 10 = 270s <= 300s.
{
  const out = plan(5, 27, 27);
  const boxes = out.filter(j => j.kind === 'box');
  const run = out.find(j => j.kind === 'run');
  assert.strictEqual(boxes.length, 27);
  assert.strictEqual(waitOf(boxes[0]), 5);
  assert.ok(27 * (wrapOf(boxes[0]) + 2) <= 5 * 60);
  assert.strictEqual(run.coverage_ok, true, JSON.stringify(run));
}

// 28 boxes is over capacity: no box is checked and the roster report names it.
{
  const out = plan(5, 28, 28);
  const boxes = out.filter(j => j.kind === 'box');
  const run = out.find(j => j.kind === 'run');
  assert.strictEqual(boxes.length, 0);
  assert.strictEqual(run.boxes_planned, 0);
  assert.strictEqual(run.coverage_ok, false);
  assert.ok(String(run.coverage_state).startsWith('roster_partial:'), run.coverage_state);
  assert.ok(String(run.coverage_state).includes('over_capacity=28_of_27'), run.coverage_state);
}

// One box keeps the quarter-interval wait cap of 75 seconds.
{
  const out = plan(5, 1, 1);
  const box = out.find(j => j.kind === 'box');
  assert.strictEqual(waitOf(box), 75);
  assert.strictEqual(wrapOf(box), 78);
}

// The document states the same formula and numbers the code uses.
{
  const doc = fs.readFileSync(path.join(dir, 'FLEET-ALARM.md'), 'utf8');
  assert.ok(doc.includes('boxes * (wait_seconds + 5) <= every_minutes * 60 - 30'), 'formula');
  assert.ok(doc.includes('min(75, floor(270 / 25) - 5) = 5'), '25 box number');
  assert.ok(doc.includes('25 * (5 + 5) = 250'), '25 box worst case');
  assert.ok(doc.includes('floor((5 * 60 - 30) / (5 + 5)) = 27'), 'cap number');
  assert.ok(doc.includes('over_capacity='), 'coverage state');
}
console.log('selftest_fleet_alarm_capacity: all checks passed');

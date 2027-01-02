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
console.log('selftest_auditfix14: all checks passed');

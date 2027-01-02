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
// Readback failure: a rollback counts as confirmed only when the reply clearly
// says the episode is a draft; any other answer, including 2xx with no status,
// says the episode may still be public.
{
  const [w, N] = load('podbean-publish.workflow.json');
  const expr = N['Respond  --  Publish Readback Failed'].parameters.responseBody;
  const fn = new Function('$', 'return ' + expr.replace(/^=\{\{/, '').replace(/\}\}$/, ''));
  const markExpr = N['Idempotency  --  Mark Failed (Readback)'].parameters.columns.value.reason;
  const markFn = new Function('$', 'return ' + markExpr.replace(/^=\{\{/, '').replace(/\}\}$/, ''));
  const nodeJson = (name, rollback) => {
    if (name.startsWith('Podbean  --  Rollback')) return rollback;
    if (name.startsWith('Set Upload Keys')) return { episode_number: 3 };
    return { episode: { id: 'E1' }, readback_errors: ['readback: logo is empty'] };
  };
  const run = (rollback) => fn((name) => ({ first: () => ({ json: nodeJson(name, rollback) }) }));
  const runMark = (rollback) => JSON.parse(markFn((name) => ({ first: () => ({ json: nodeJson(name, rollback) }) })));
  for (const [label, rollback] of [
    ['http error', { statusCode: 500, body: {} }],
    ['no response', {}],
    ['2xx with no status', { statusCode: 200, body: {} }],
    ['2xx with empty episode', { statusCode: 200, body: { episode: {} } }],
    ['2xx with live status', { statusCode: 200, body: { episode: { status: 'publish' } } }]
  ]) {
    const unconfirmed = run(rollback);
    assert.strictEqual(unconfirmed.rolled_back, false, label);
    assert.ok(unconfirmed.detail.includes('may still be public'), label);
    assert.ok(!/rolled back|rollback to draft was confirmed/i.test(unconfirmed.detail), label);
    const marked = runMark(rollback);
    assert.strictEqual(marked.rolled_back, false, label + ' (mark)');
    assert.strictEqual(marked.reason, 'publish_readback_failed', label + ' (mark)');
  }
  const confirmed = run({ statusCode: 200, body: { episode: { status: 'draft' } } });
  assert.strictEqual(confirmed.rolled_back, true);
  assert.ok(confirmed.detail.includes('confirmed'));
  assert.strictEqual(runMark({ statusCode: 200, body: { episode: { status: 'draft' } } }).rolled_back, true);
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
// Readback failure is an UNKNOWN outcome: never auto-proceed, and the recorded
// episode id is looked up before any create could happen.
{
  const [w, N] = load('podbean-publish.workflow.json');
  const verdictJson = (row, proposed) => new Function('$', '$input', 'Date', N['Idempotency  --  Determine Verdict'].parameters.jsCode)(
    () => ({ first: () => ({ json: { body: { idempotency_key: 'k1', podcast_id: proposed, source: 's' } } }) }),
    { all: () => row ? [{ json: row }] : [] }, Date)[0].json;
  const unknownReason = JSON.stringify({ reason: 'publish_readback_failed', episode_id: 'E1', episode_number: 3, rolled_back: false });
  const u = verdictJson({ idempotency_key: 'k1', status: 'unknown', channel_id: 'chan-a', reason: unknownReason }, 'chan-a');
  assert.strictEqual(u.idempotency_verdict, 'unknown_lookup');
  assert.strictEqual(u.idempotency_is_unknown, true);
  assert.strictEqual(u.idempotency_is_in_flight, false);
  assert.strictEqual(u.idempotency_is_replay, false);
  assert.strictEqual(u.unknown_episode_id, 'E1');
  assert.strictEqual(u.idempotency_refusal_reason, 'publish_outcome_unknown');
  const uOther = verdictJson({ idempotency_key: 'k1', status: 'unknown', channel_id: 'chan-a', reason: unknownReason }, 'chan-b');
  assert.strictEqual(uOther.idempotency_verdict, 'channel_mismatch');
  assert.strictEqual(uOther.idempotency_is_unknown, false);
  const uNoId = verdictJson({ idempotency_key: 'k1', status: 'unknown', reason: '{"reason":"publish_readback_failed"}' }, 'chan-a');
  assert.strictEqual(uNoId.idempotency_verdict, 'in_flight');
  assert.strictEqual(uNoId.idempotency_is_unknown, false);
  assert.strictEqual(uNoId.idempotency_refusal_reason, 'publish_outcome_unknown');
  // Old readback-failed rows: the old Mark Failed (Readback) node stored
  // JSON.stringify(Object.assign({}, published, {readback_failed, ...})).slice(0, 500).
  // The publish response comes first, so a long show note cuts the marker off.
  const oldWriterReason = (published, readback) => JSON.stringify(Object.assign({}, published, readback)).slice(0, 500);
  const publishedLong = { episode: { id: 'E2', title: 'Episode title', content: 'Real show note text. '.repeat(40), status: 'publish', permalink_url: 'https://x.example/e/2' } };
  const cutReason = oldWriterReason(publishedLong, { readback_failed: true, readback_errors: ['readback: logo is empty -- cover image is NOT attached to the episode'], readback_media_url: '', readback_logo_url: '', readback_permalink_url: '', readback_description_length: 880 });
  assert.strictEqual(cutReason.length, 500);
  assert.ok(!cutReason.includes('readback_failed'));
  const legacyCut = verdictJson({ idempotency_key: 'k1', status: 'failed', reason: cutReason }, 'chan-a');
  assert.strictEqual(legacyCut.idempotency_verdict, 'unknown_lookup');
  assert.strictEqual(legacyCut.idempotency_is_unknown, true);
  assert.strictEqual(legacyCut.idempotency_refusal_reason, 'publish_outcome_unknown');
  assert.strictEqual(legacyCut.unknown_episode_id, 'E2');
  const publishedShort = { episode: { id: 'E3', title: 'Short', content: 'Short note', status: 'publish' } };
  const shortReason = oldWriterReason(publishedShort, { readback_failed: true, readback_errors: ['readback: logo is empty'] });
  assert.ok(shortReason.includes('"readback_failed":true'));
  const legacyShort = verdictJson({ idempotency_key: 'k1', status: 'failed', reason: shortReason }, 'chan-a');
  assert.strictEqual(legacyShort.idempotency_verdict, 'unknown_lookup');
  assert.strictEqual(legacyShort.unknown_episode_id, 'E3');
  // If the 500-char cut also removes the episode id, the row still never proceeds.
  const publishedIdLate = { episode: { title: 'Episode ' + 'x'.repeat(300), content: 'Real show note text. '.repeat(20), id: 'E4' } };
  const cutNoId = oldWriterReason(publishedIdLate, { readback_failed: true, readback_errors: ['readback: logo is empty'] });
  assert.strictEqual(cutNoId.length, 500);
  assert.ok(!cutNoId.includes('"id"'));
  const legacyCutNoId = verdictJson({ idempotency_key: 'k1', status: 'failed', reason: cutNoId }, 'chan-a');
  assert.strictEqual(legacyCutNoId.idempotency_verdict, 'in_flight');
  assert.strictEqual(legacyCutNoId.idempotency_refusal_reason, 'publish_outcome_unknown');
  assert.strictEqual(verdictJson({ idempotency_key: 'k1', status: 'failed', reason: '{"error":"create rejected"}' }, 'chan-a').idempotency_verdict, 'proceed');
  // Reconcile verdict after the recorded-episode lookup.
  const rvCode = N['Reconcile Unknown Episode  --  Verdict'].parameters.jsCode;
  const reconcile = (item) => new Function('$', '$input', rvCode)(
    () => ({ first: () => ({ json: { idempotency_key: 'k1', raw_channel_id: 'chan-a', raw_source: 'skill58-step15', stored_channel_id: 'chan-a', unknown_episode_id: 'E1', stored_episode_number: 3 } }) }),
    { first: () => ({ json: item }), all: () => [{ json: item }] })[0].json;
  const live = reconcile({ statusCode: 200, body: { episode: { id: 'E1', status: 'publish', permalink_url: 'https://x.example/e/1' } } });
  assert.strictEqual(live.reconcile_outcome, 'recovered');
  assert.strictEqual(live.reconcile_recovered, true);
  assert.strictEqual(live.reconcile_permalink_url, 'https://x.example/e/1');
  assert.strictEqual(live.reconcile_absent, false);
  assert.strictEqual(reconcile({ statusCode: 200, body: { episode: { id: 'E1', status: 'future', permalink_url: 'https://x.example/e/1' } } }).reconcile_recovered, true);
  const draft = reconcile({ statusCode: 200, body: { episode: { id: 'E1', status: 'draft' } } });
  assert.strictEqual(draft.reconcile_outcome, 'unknown');
  assert.strictEqual(draft.reconcile_rolled_back, true);
  assert.strictEqual(draft.reconcile_recovered, false);
  const absent = reconcile({ statusCode: 404, body: {} });
  assert.strictEqual(absent.reconcile_outcome, 'absent');
  assert.strictEqual(absent.reconcile_absent, true);
  assert.strictEqual(reconcile({ statusCode: 500, body: {} }).reconcile_absent, false);
  assert.strictEqual(reconcile({ statusCode: 200, body: {} }).reconcile_outcome, 'unknown');
  // Graph: unknown outcome routes to lookup, absent (404 only) re-enters create.
  const tg = (n, b = 0) => ((w.connections[n] || {}).main || [])[b] ? w.connections[n].main[b].map(x => x.node) : [];
  assert.deepStrictEqual(tg('IF  --  Idempotency In Flight', 1), ['IF  --  Idempotency Outcome Unknown']);
  assert.deepStrictEqual(tg('IF  --  Idempotency Outcome Unknown', 0), ['Podbean OAuth  --  Reconcile Unknown Episode']);
  assert.deepStrictEqual(tg('IF  --  Idempotency Outcome Unknown', 1), ['Idempotency  --  Upsert Row Received']);
  assert.deepStrictEqual(tg('Podbean  --  Look Up Unknown Episode'), ['Reconcile Unknown Episode  --  Verdict']);
  assert.deepStrictEqual(tg('IF  --  Unknown Episode Recovered', 0), ['Respond  --  Unknown Episode Recovered']);
  assert.deepStrictEqual(tg('IF  --  Unknown Episode Recovered', 1), ['IF  --  Unknown Episode Confirmed Absent']);
  assert.deepStrictEqual(tg('IF  --  Unknown Episode Confirmed Absent', 0), ['Idempotency  --  Upsert Row Received']);
  assert.deepStrictEqual(tg('IF  --  Unknown Episode Confirmed Absent', 1), ['Respond  --  Publish Outcome Unknown']);
  assert.strictEqual(N['Idempotency  --  Mark Failed (Readback)'].parameters.columns.value.status, 'unknown');
  assert.ok(N['Respond  --  Publish Readback Failed'].parameters.responseBody.includes("outcome: 'unknown'"));
}
// Channel guard: an incomplete roster row holds only the client and show it
// affects, and a request that names a show is checked only against the row's
// explicit show marker (written by the provisioner with the publish script's
// show_slug rule). A row without one never refuses for the show.
{
  const guardCode = fs.readFileSync(path.join(dir, 'publish-channel-guard.js'), 'utf8');
  const runGuard = (body, rows) => new Function('$', '$input', guardCode)(
    () => ({ first: () => ({ json: { body } }) }),
    { all: () => rows.map(r => ({ json: r })) })[0].json;
  // Exact note written by provision-podcast-client.sh for --show <SHOW_SLUG>:<channel>.
  const writerNote = (slug) => `provisioned by provision-podcast-client.sh show_marker=${slug}`;
  // Old rows carry the client slug in the old "--show" note text; they have no
  // explicit show marker.
  const oldWriterNote = (clientSlug) => `provisioned by provision-podcast-client.sh --show ${clientSlug}`;
  const good = { email: 'a@b.co', last_name: 'Doe', podbean_channel_id: 'C1', good_standing: 'YES', notes: writerNote('EDGE_TALK') };
  const req = { podcast_id: 'C1', client_email: 'a@b.co', client_last_name: 'Doe' };
  // Unrelated client's incomplete row does not hold this show.
  const otherPartial = { email: 'other@x.co', last_name: 'Other', podbean_channel_id: '', good_standing: 'YES', notes: '' };
  let v = runGuard({ ...req, show_slug: 'EDGE_TALK' }, [good, otherPartial]);
  assert.strictEqual(v.channel_guard_passed, true, v.channel_guard_reason_detail);
  assert.strictEqual(v.effective_channel_id, 'C1');
  assert.strictEqual(v.channel_guard_show_checked, true);
  // Older request without a show keeps working and says the show was not checked.
  v = runGuard(req, [good, otherPartial]);
  assert.strictEqual(v.channel_guard_passed, true);
  assert.strictEqual(v.channel_guard_show_checked, false);
  assert.ok(v.channel_guard_reason_detail.includes('not checked'));
  // Same client's incomplete row for another show does not hold this show.
  const sameClientOtherShow = { email: 'a@b.co', last_name: 'Doe', podbean_channel_id: '', good_standing: 'YES', notes: writerNote('PERSONAL') };
  v = runGuard({ ...req, show_slug: 'EDGE_TALK' }, [good, sameClientOtherShow]);
  assert.strictEqual(v.channel_guard_passed, true, v.channel_guard_reason_detail);
  // Same client's incomplete row with no show marker still holds this publish.
  const sameClientUnknownShow = { email: 'a@b.co', last_name: 'Doe', podbean_channel_id: '', good_standing: 'YES', notes: '' };
  v = runGuard({ ...req, show_slug: 'EDGE_TALK' }, [good, sameClientUnknownShow]);
  assert.strictEqual(v.channel_guard_verdict, 'roster_partial');
  v = runGuard(req, [good, sameClientUnknownShow]);
  assert.strictEqual(v.channel_guard_verdict, 'roster_partial');
  // An incomplete row that claims the proposed channel holds this request.
  const claimsChannel = { email: '', last_name: 'Other', podbean_channel_id: 'C1', good_standing: 'YES', notes: '' };
  v = runGuard(req, [otherPartial, claimsChannel]);
  assert.strictEqual(v.channel_guard_verdict, 'roster_partial');
  // It still refuses missing, unbound, duplicate and mismatched channels.
  assert.strictEqual(runGuard({ ...req, podcast_id: '' }, [good]).channel_guard_verdict, 'channel_missing');
  assert.strictEqual(runGuard({ ...req, podcast_id: 'C9' }, [good]).channel_guard_verdict, 'channel_unbound');
  const dup = { ...good, email: 'z@z.co', last_name: 'Zed', notes: writerNote('OTHER') };
  assert.strictEqual(runGuard(req, [good, dup]).channel_guard_verdict, 'channel_duplicate');
  const other = { email: 'z@z.co', last_name: 'Zed', podbean_channel_id: 'C1', good_standing: 'YES', notes: '' };
  assert.strictEqual(runGuard(req, [other]).channel_guard_verdict, 'channel_mismatch');
  assert.strictEqual(runGuard({ ...req, client_email: '' }, [good]).channel_guard_verdict, 'identity_missing');
  assert.strictEqual(runGuard(req, [{ ...good, good_standing: 'NO' }]).channel_guard_verdict, 'not_in_good_standing');
  // An explicit show marker for another show is refused, and the show named by
  // title (older request shape) is checked against the same marker.
  v = runGuard({ ...req, show_slug: 'PERSONAL' }, [good]);
  assert.strictEqual(v.channel_guard_verdict, 'show_mismatch');
  v = runGuard({ ...req, show_name: 'Edge Talk' }, [good]);
  assert.strictEqual(v.channel_guard_passed, true, v.channel_guard_reason_detail);
  assert.strictEqual(v.channel_guard_show_checked, true);
  v = runGuard({ ...req, show_name: 'Edge Talk' }, [{ ...good, notes: writerNote('PERSONAL') }]);
  assert.strictEqual(v.channel_guard_verdict, 'show_mismatch');
  // A row with no explicit show marker (new row without notes, or a row
  // written before this change with the old client-slug note) is never
  // refused for the show; the result says the show was not checked.
  for (const notes of ['', oldWriterNote('jane-doe'), oldWriterNote('PERSONAL')]) {
    v = runGuard({ ...req, show_slug: 'EDGE_TALK' }, [{ ...good, notes }]);
    assert.strictEqual(v.channel_guard_passed, true, v.channel_guard_reason_detail);
    assert.strictEqual(v.channel_guard_show_checked, false);
    assert.ok(v.channel_guard_reason_detail.includes('not checked'));
  }
  assert.strictEqual(runGuard(req, []).channel_guard_verdict, 'roster_unavailable');
}
// Draft cleanup: delete only an episode proven to be a draft, refuse an
// unproven one, and report a failed delete as failed.
{
  const [w, N] = load('podcast-draft-cleanup.workflow.json');
  const tg = (n, b = 0) => ((w.connections[n] || {}).main || [])[b] ? w.connections[n].main[b].map(x => x.node) : [];
  assert.deepStrictEqual(tg('Guard - Episode ID'), ['IF - Guard Passed']);
  assert.deepStrictEqual(tg('IF - Guard Passed', 0), ['Podbean OAuth - Account Token']);
  assert.deepStrictEqual(tg('IF - Guard Passed', 1), ['Respond - Guard Refused']);
  assert.deepStrictEqual(tg('Podbean OAuth - Account Token'), ['Fetch Episode - Prove Draft']);
  assert.deepStrictEqual(tg('Fetch Episode - Prove Draft'), ['Guard - Prove Draft Status']);
  assert.deepStrictEqual(tg('IF - Episode Is Draft', 0), ['Delete Episode']);
  assert.deepStrictEqual(tg('IF - Episode Is Draft', 1), ['Respond - Not A Draft']);
  assert.deepStrictEqual(tg('Delete Episode'), ['IF - Delete Succeeded']);
  assert.deepStrictEqual(tg('IF - Delete Succeeded', 0), ['Respond - Deleted']);
  assert.deepStrictEqual(tg('IF - Delete Succeeded', 1), ['Respond - Delete Failed']);
  const draftCode = N['Guard - Prove Draft Status'].parameters.jsCode;
  const prove = (item) => new Function('$', '$input', draftCode)(
    () => ({ first: () => ({ json: {} }), item: { json: { episode_id: 'E1' } } }),
    { first: () => ({ json: item }) })[0].json;
  assert.strictEqual(prove({ statusCode: 200, body: { episode: { status: 'draft' } } }).ok, true);
  const live = prove({ statusCode: 200, body: { episode: { status: 'publish' } } });
  assert.strictEqual(live.ok, false);
  assert.ok(live.reason.startsWith('not_a_draft'));
  assert.strictEqual(prove({ statusCode: 404, body: {} }).ok, false);
  assert.strictEqual(prove({ statusCode: 500, body: {} }).ok, false);
  assert.strictEqual(prove({}).ok, false);
  assert.ok(N['Respond - Delete Failed'].parameters.responseBody.includes("ok: false"));
  assert.ok(N['Respond - Delete Failed'].parameters.responseBody.includes("reason: 'delete_failed'"));
  assert.ok(N['Respond - Deleted'].parameters.responseBody.includes('deleted: true'));
  assert.strictEqual(N['Delete Episode'].parameters.url.includes("$('Podbean OAuth - Account Token')"), true);
}
// Draft test: create uses the uploadAuthorize file_key, the draft is deleted
// only after the fetched status is proven to be draft, and a failed fetch
// gives a clear answer instead of stopping without one.
{
  const [w, N] = load('podcast-draft-test.workflow.json');
  const tg = (n, b = 0) => ((w.connections[n] || {}).main || [])[b] ? w.connections[n].main[b].map(x => x.node) : [];
  const mk = N['Create Draft Episode'].parameters.bodyParameters.parameters.find(p => p.name === 'media_key');
  assert.ok(mk.value.includes("$('uploadAuthorize')"));
  assert.ok(!mk.value.includes('$json.file_key'));
  assert.deepStrictEqual(tg('Fetch Draft - Verify'), ['IF - Draft Status Is Draft']);
  assert.deepStrictEqual(tg('IF - Draft Status Is Draft', 0), ['Podbean OAuth - Delete Token']);
  assert.deepStrictEqual(tg('IF - Draft Status Is Draft', 1), ['Respond - Draft Not Verified']);
  const fetch = N['Fetch Draft - Verify'];
  assert.deepStrictEqual(fetch.parameters.options.response.response, { fullResponse: true, neverError: true });
  assert.strictEqual(fetch.onError, 'continueRegularOutput');
  assert.strictEqual(fetch.alwaysOutputData, true);
  const evalExpr = (expr, $) => new Function('$', '$json', 'return ' + expr.replace(/^=\{\{/, '').replace(/\}\}$/, ''))($, undefined);
  const condExpr = N['IF - Draft Status Is Draft'].parameters.conditions.conditions[0].leftValue;
  assert.ok(condExpr.includes("=== 'draft'"));
  const cond = (item) => new Function('$json', 'return ' + condExpr.replace(/^=\{\{/, '').replace(/\}\}$/, ''))(item);
  assert.strictEqual(cond({ statusCode: 200, body: { episode: { status: 'draft' } } }), true);
  assert.strictEqual(cond({ statusCode: 200, body: '{"episode":{"status":"draft"}}' }), true);
  assert.strictEqual(cond({ statusCode: 200, body: { episode: { status: 'publish' } } }), false);
  assert.strictEqual(cond({ statusCode: 500, body: { episode: { status: 'draft' } } }), false);
  assert.strictEqual(cond({}), false);
  const respondNodes = (fetchItem) => (name) => ({
    item: { json: name.startsWith('Fetch Draft - Verify') ? fetchItem : { episode: { id: 'E9' } } }
  });
  const nvExpr = N['Respond - Draft Not Verified'].parameters.responseBody;
  assert.ok(nvExpr.includes('ok: false'));
  const notVerified = (fetchItem) => JSON.parse(evalExpr(nvExpr, respondNodes(fetchItem)));
  const failedFetch = notVerified({ statusCode: 500, body: { error: 'boom' } });
  assert.strictEqual(failedFetch.ok, false);
  assert.strictEqual(failedFetch.reason, 'draft_check_failed_http_500');
  assert.strictEqual(failedFetch.http_code, 500);
  assert.strictEqual(failedFetch.deleted, false);
  assert.ok(failedFetch.note.includes('fetch of the created draft failed'));
  assert.strictEqual(notVerified({ statusCode: 404, body: {} }).reason, 'draft_check_failed_http_404');
  assert.strictEqual(notVerified({}).reason, 'draft_check_failed_http_none');
  const wrongStatus = notVerified({ statusCode: 200, body: { episode: { status: 'publish' } } });
  assert.strictEqual(wrongStatus.reason, 'not_a_draft');
  assert.strictEqual(wrongStatus.draft_status, 'publish');
  assert.strictEqual(notVerified({ statusCode: 200, body: {} }).reason, 'draft_status_missing');
  const dvExpr = N['Respond - Draft Verified'].parameters.responseBody;
  const draftVerified = JSON.parse(evalExpr(dvExpr, respondNodes({ statusCode: 200, body: { episode: { status: 'draft' } } })));
  assert.strictEqual(draftVerified.ok, true);
  assert.strictEqual(draftVerified.draft_status, 'draft');
}
// Merge nodes refuse an absent file_key before the payload is assembled.
{
  const [w, N] = load('podbean-publish.workflow.json');
  for (const [name, kind] of [
    ['Merge Audio Binary  --  Reattach to Presigned URL', 'audio'],
    ['Merge Image Binary  --  Reattach to Presigned URL', 'image']
  ]) {
    const code = N[name].parameters.jsCode;
    const run = (auth, bin) => new Function('$', '$input', code)(
      () => ({ first: () => ({ binary: { [kind]: bin } }) }),
      { first: () => ({ json: auth }) });
    assert.throws(() => run({ presigned_url: 'https://s3.example/x' }, { fileName: 'a' }), /file_key/);
    const ok = run({ presigned_url: 'https://s3.example/x', file_key: 'K1' }, { fileName: 'a' });
    assert.strictEqual(ok[0].json.file_key, 'K1');
  }
}
console.log('selftest_auditfix14: all checks passed');

// SKILL 58 - PODCAST PRODUCTION ENGINE :: publisher-side channel guard (F59)
// -----------------------------------------------------------------------------
// n8n Code node body for the one live publisher "Podcast: Publish Episode
// (Skill 58)" (ZpaoEQrHYtDM49y0). Closes the F12 evidence gap: it refuses a
// missing, mismatched, duplicated or partial channel BEFORE any Podbean write
// and before any side effect of a publish request.
//
// Insertion and reversal instructions: 58-podcast-production-engine/CLIENT-SETUP.md
// section 4. The node reads the complete podcast_publish_roster Data Table rows
// (every row, every page, no filter) and the webhook payload.
//
// WHAT IT ENFORCES on every publish request:
//   1. the payload podcast_id (the proposed channel) is nonblank;
//   2. the payload client_email and client_last_name are nonblank; identity is
//      ALWAYS the pair, never email alone;
//   3. the complete roster was readable: at least one row, no error items;
//   4. the roster is complete: every row has a nonblank email, last_name and
//      podbean_channel_id (one partial row rejects the whole check);
//   5. exactly ONE roster row claims the proposed channel across ALL rows,
//      across all clients and all shows (two rows on one channel refuse even
//      when both rows carry the same or different identities);
//   6. that one row belongs to the payload client (email and last name both
//      match) and is in good standing (good_standing is YES).
//
// It never falls back to the first matching row, never falls back to the raw
// payload channel and never trusts episode deduplication or setup alone.
// It writes nothing. It holds ONLY the one publish request in front of it; no
// other row, show or client is changed.
//
// Verdict fields returned on every run:
//   channel_guard_passed        true only on a pass
//   channel_guard_verdict       pass, channel_missing, identity_missing,
//                               roster_unavailable, roster_partial,
//                               channel_unbound, channel_duplicate,
//                               channel_mismatch, not_in_good_standing
//   channel_guard_reason_detail one short plain sentence
//   effective_channel_id        the one verified channel on pass, else ''
//   proposed_channel_id         the payload channel, trimmed
//   roster_rows_checked         number of complete roster rows read

const IDENTITY_PLACEHOLDERS = new Set(['', 'tbd', 'n/a', 'na', 'none', 'unknown', 'null', '-', '?', 'tba']);

function guardNorm(value) {
  const s = String(value === null || value === undefined ? '' : value)
    .trim().toLowerCase().replace(/\s+/g, ' ');
  return IDENTITY_PLACEHOLDERS.has(s) ? '' : s;
}

function evaluateChannelGuard(rows, payload) {
  const out = {
    channel_guard_passed: false,
    channel_guard_verdict: '',
    channel_guard_reason_detail: '',
    effective_channel_id: '',
    proposed_channel_id: '',
    roster_rows_checked: 0
  };
  const body = payload && payload.body ? payload.body : (payload || {});
  const proposed = String(body.podcast_id === null || body.podcast_id === undefined ? '' : body.podcast_id).trim();
  out.proposed_channel_id = proposed;
  const email = guardNorm(body.client_email);
  const lastName = guardNorm(body.client_last_name);

  // The Data Table node hands over one item per row; accept plain row objects too.
  const list = Array.isArray(rows)
    ? rows.map(function (item) { return item && item.json ? item.json : item; })
    : null;

  if (!list || list.length === 0) {
    out.channel_guard_verdict = 'roster_unavailable';
    out.channel_guard_reason_detail = 'the complete roster was not readable, so no channel can be verified';
    return out;
  }
  if (list.some(function (r) { return !r || typeof r !== 'object' || r.error; })) {
    out.channel_guard_verdict = 'roster_unavailable';
    out.channel_guard_reason_detail = 'the roster read included an error or an empty row';
    return out;
  }
  const complete = list.every(function (r) {
    return String(r.email === null || r.email === undefined ? '' : r.email).trim() !== '' &&
           String(r.last_name === null || r.last_name === undefined ? '' : r.last_name).trim() !== '' &&
           String(r.podbean_channel_id === null || r.podbean_channel_id === undefined ? '' : r.podbean_channel_id).trim() !== '';
  });
  if (!complete) {
    out.channel_guard_verdict = 'roster_partial';
    out.channel_guard_reason_detail = 'a roster row is missing its email, last name or channel, so the roster is partial';
    return out;
  }
  out.roster_rows_checked = list.length;

  if (!proposed) {
    out.channel_guard_verdict = 'channel_missing';
    out.channel_guard_reason_detail = 'the publish request carries no channel';
    return out;
  }
  if (!email || !lastName) {
    out.channel_guard_verdict = 'identity_missing';
    out.channel_guard_reason_detail = 'the publish request needs both client_email and client_last_name';
    return out;
  }

  const claims = list.filter(function (r) {
    return String(r.podbean_channel_id).trim() === proposed;
  });
  if (claims.length === 0) {
    out.channel_guard_verdict = 'channel_unbound';
    out.channel_guard_reason_detail = 'no roster row binds this channel to any client';
    return out;
  }
  if (claims.length > 1) {
    out.channel_guard_verdict = 'channel_duplicate';
    out.channel_guard_reason_detail = 'this channel is claimed by ' + claims.length + ' roster rows, so it is refused';
    return out;
  }
  const row = claims[0];
  if (guardNorm(row.email) !== email || guardNorm(row.last_name) !== lastName) {
    out.channel_guard_verdict = 'channel_mismatch';
    out.channel_guard_reason_detail = 'the one row binding this channel belongs to a different client identity';
    return out;
  }
  if (String(row.good_standing === null || row.good_standing === undefined ? '' : row.good_standing).trim() !== 'YES') {
    out.channel_guard_verdict = 'not_in_good_standing';
    out.channel_guard_reason_detail = 'this client is not in good standing';
    return out;
  }

  out.channel_guard_passed = true;
  out.channel_guard_verdict = 'pass';
  out.effective_channel_id = String(row.podbean_channel_id).trim();
  return out;
}

// n8n Code node entry point (Run Once for All Items).
const guardPayload = $('Webhook  --  Receive Podcast Payload').first().json;
const guardVerdict = evaluateChannelGuard($input.all(), guardPayload);
return [{ json: guardVerdict }];

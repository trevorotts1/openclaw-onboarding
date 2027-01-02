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
//   4. a roster row missing its email, last name or channel is held only when
//      that row affects THIS request (it claims the proposed channel, it
//      belongs to this client, or it is the show the request names). Other
//      shows and clients keep working;
//   5. exactly ONE roster row claims the proposed channel across ALL rows,
//      across all clients and all shows (two rows on one channel refuse even
//      when both rows carry the same or different identities);
//   6. that one row belongs to the payload client (email and last name both
//      match) and is in good standing (good_standing is YES);
//   7. when the request names a show (payload show_slug or show_name), that one
//      row's explicit show marker (roster notes "show_marker=<SHOW_SLUG>",
//      written by the provisioner with the publish script's show_slug rule)
//      must equal it when the row carries one. A row with no explicit show
//      marker (every row written before the marker was added) never refuses
//      for the show: the result says the show was not checked. A request that
//      names no show also says the show was not checked.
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
//                               channel_mismatch, show_mismatch,
//                               not_in_good_standing
//   channel_guard_reason_detail one short plain sentence
//   effective_channel_id        the one verified channel on pass, else ''
//   proposed_channel_id         the payload channel, trimmed
//   roster_rows_checked         number of complete roster rows read
//   channel_guard_show          the normalized show slug the request named, or ''
//   channel_guard_show_checked  true only when a named show was checked

const IDENTITY_PLACEHOLDERS = new Set(['', 'tbd', 'n/a', 'na', 'none', 'unknown', 'null', '-', '?', 'tba']);

function guardNorm(value) {
  const s = String(value === null || value === undefined ? '' : value)
    .trim().toLowerCase().replace(/\s+/g, ' ');
  return IDENTITY_PLACEHOLDERS.has(s) ? '' : s;
}

function showNorm(value) {
  const s = String(value === null || value === undefined ? '' : value)
    .trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
  return s.toUpperCase();
}

function rowField(row, key) {
  return String(row[key] === null || row[key] === undefined ? '' : row[key]).trim();
}

function rowIncomplete(row) {
  return rowField(row, 'email') === '' || rowField(row, 'last_name') === '' ||
         rowField(row, 'podbean_channel_id') === '';
}

// Explicit show marker written on the roster row at provisioning:
// "provisioned by provision-podcast-client.sh show_marker=<SHOW_SLUG>".
// Only this marker names the show; the older "--show <client-slug>" note text
// is not a show marker and reads as none.
function rowShowMarker(row) {
  const m = rowField(row, 'notes').match(/\bshow_marker\s*=\s*([^\s;]+)/);
  return m ? showNorm(m[1]) : '';
}

function evaluateChannelGuard(rows, payload) {
  const out = {
    channel_guard_passed: false,
    channel_guard_verdict: '',
    channel_guard_reason_detail: '',
    effective_channel_id: '',
    proposed_channel_id: '',
    roster_rows_checked: 0,
    channel_guard_show: '',
    channel_guard_show_checked: false
  };
  const body = payload && payload.body ? payload.body : (payload || {});
  const proposed = String(body.podcast_id === null || body.podcast_id === undefined ? '' : body.podcast_id).trim();
  out.proposed_channel_id = proposed;
  const email = guardNorm(body.client_email);
  const lastName = guardNorm(body.client_last_name);
  let namedShow = '';
  if (body.show_slug !== null && body.show_slug !== undefined && String(body.show_slug).trim() !== '') {
    namedShow = showNorm(body.show_slug);
  } else if (body.show_name !== null && body.show_name !== undefined && String(body.show_name).trim() !== '') {
    // An older style request may name the show by its title; compare on the same slug.
    namedShow = showNorm(body.show_name);
  }
  out.channel_guard_show = namedShow;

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

  // Hold an incomplete row only for the client and show it affects.
  const completeRows = list.filter(function (r) { return !rowIncomplete(r); });
  const affectedPartial = list.filter(function (r) {
    if (!rowIncomplete(r)) return false;
    const rChannel = rowField(r, 'podbean_channel_id');
    const rEmail = guardNorm(r.email);
    const rLast = guardNorm(r.last_name);
    const rShow = rowShowMarker(r);
    if (proposed && rChannel === proposed) return true;
    const sameClient = (email !== '' && rEmail === email) || (lastName !== '' && rLast === lastName);
    if (sameClient) {
      // Same client: a row that proves it belongs to another show does not
      // hold this show; a row with no show marker may be this show.
      if (namedShow && rShow && rShow !== namedShow) return false;
      return true;
    }
    return namedShow !== '' && rShow === namedShow;
  });
  if (affectedPartial.length > 0) {
    out.channel_guard_verdict = 'roster_partial';
    out.channel_guard_reason_detail = 'a roster row for this client, channel or show is missing its email, last name or channel, so this publish is held';
    return out;
  }
  out.roster_rows_checked = completeRows.length;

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

  const claims = completeRows.filter(function (r) {
    return rowField(r, 'podbean_channel_id') === proposed;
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
  if (namedShow) {
    const rowShow = rowShowMarker(row);
    if (rowShow) {
      if (rowShow !== namedShow) {
        out.channel_guard_verdict = 'show_mismatch';
        out.channel_guard_reason_detail = 'the roster row binding this channel carries a different show marker than the one named in the request';
        return out;
      }
      out.channel_guard_show_checked = true;
    } else {
      out.channel_guard_reason_detail = 'show was not checked: the roster row binding this channel carries no explicit show marker';
    }
  }
  if (String(row.good_standing === null || row.good_standing === undefined ? '' : row.good_standing).trim() !== 'YES') {
    out.channel_guard_verdict = 'not_in_good_standing';
    out.channel_guard_reason_detail = 'this client is not in good standing';
    return out;
  }

  out.channel_guard_passed = true;
  out.channel_guard_verdict = 'pass';
  out.effective_channel_id = rowField(row, 'podbean_channel_id');
  if (!namedShow) out.channel_guard_reason_detail = 'show was not checked: the request named no show';
  return out;
}

// n8n Code node entry point (Run Once for All Items).
const guardPayload = $('Webhook  --  Receive Podcast Payload').first().json;
const guardVerdict = evaluateChannelGuard($input.all(), guardPayload);
return [{ json: guardVerdict }];

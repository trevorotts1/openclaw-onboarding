// ============================================================================
// prices.js — the price table the page's price line is built from (U19)
//
// R-PRICE-1: every price comes from the model list with the link it came from.
// A row without a number above zero, or without its link, is NOT a price: it
// is null here, and the page names it as left out ("plus pictures"). No price
// is ever written in code.
//
// Sources, read only: the lists of Skills 66, 67 and 68, and
// references/quality-modes.json, which says which model and size each quality
// choice runs at. A list that cannot be loaded leaves its prices missing; it
// never stops a session.
// ============================================================================

'use strict';

/** The picture maker the card recommends (R-UI, "Which tools?"). */
const PICTURE_MODELS = ['gpt-image-2-6/sunburst-image-to-image', 'gpt-image-2-6/sunburst-text-to-image'];
const SONG_MODEL = 'suno-generate';
const TIMING_MODEL = 'ai-music-api/timeStamped-lyrics';
const SPLIT_MODEL = 'ai-music-api/separate-vocals';

/** `{usd, source_url}` for a real price with its link, else null. */
function price(usd, link) {
  const real = typeof usd === 'number' && Number.isFinite(usd) && usd > 0;
  return real && typeof link === 'string' && /^https?:\/\/\S+$/.test(link.trim())
    ? { usd, source_url: link.trim() } : null;
}

const pricingOf = (rows, id) =>
  ((rows || []).find((row) => row && row.canonical_model_id === id) || {}).pricing || {};

/**
 * @param {{video?:object, picture?:object, audio?:object, modes?:object}} lists
 *   the four files, parsed; a missing one is simply unpriced.
 */
export function priceTable({ video, picture, audio, modes } = {}) {
  const perSecond = (id, size) => {
    const p = pricingOf(video && video.models, id);
    return price((p.usd_per_second || {})[size], p.source_url);
  };
  const quality = {};
  for (const mode of (modes && modes.modes) || []) {
    quality[mode.id] = { second: perSecond(mode.video_model, mode.resolution), takes: mode.takes_per_piece || 1, size: mode.resolution, test: null };
    if (mode.quick_test) quality[mode.id].test = perSecond(mode.quick_test.model, mode.quick_test.size);
  }
  // R-VID-6: Ultra is in the table only when the list holds its price, at the
  // first size of the card's own order that has one.
  const ultra = modes && modes.ultra;
  for (const size of (ultra && ultra.shown_when_priced && ultra.shown_when_priced.sizes_in_order) || []) {
    const second = perSecond(ultra.video_model, size);
    if (!second) continue;
    quality[ultra.id] = { second, takes: ultra.takes_per_piece || 1, size, test: ultra.quick_test ? perSecond(ultra.quick_test.model, ultra.quick_test.size) : null };
    break;
  }

  const songRow = ((audio && audio.entries) || []).find((row) => row && row.canonical_model_id === SONG_MODEL) || {};
  const song = price((songRow.pricing || {}).usd, (songRow.pricing || {}).source_url);
  const timing = pricingOf(audio && audio.entries, TIMING_MODEL);
  const split = pricingOf(audio && audio.entries, SPLIT_MODEL);
  return {
    quality,
    picture: PICTURE_MODELS.map((id) => pricingOf(picture && picture.models, id))
      .map((p) => price(p.usd_per_image, p.source_url)).find(Boolean) || null,
    song: song && songRow.takes_per_request > 0 ? { ...song, takes_per_request: songRow.takes_per_request } : null,
    timing: price(timing.usd, timing.source_url),
    split: price(((split.by_type || {}).separate_vocal || {}).usd, split.source_url),
  };
}

// Loaded on first use, one try per list: a list missing from a bundle is a
// missing price, never a Worker that does not start. The import options stay a
// literal in each call; a bundler follows the file only then.
let shipped = null;

export function shippedPrices() {
  shipped ||= (async () => {
    const lists = {};
    try { lists.video = (await import('../../../../67-kie-video/models.json', { with: { type: 'json' } })).default; } catch { /* unpriced */ }
    try { lists.picture = (await import('../../../../66-kie-image/models.json', { with: { type: 'json' } })).default; } catch { /* unpriced */ }
    try { lists.audio = (await import('../../../../68-kie-audio/models.json', { with: { type: 'json' } })).default; } catch { /* unpriced */ }
    try { lists.modes = (await import('../../../references/quality-modes.json', { with: { type: 'json' } })).default; } catch { /* unpriced */ }
    return priceTable(lists);
  })();
  return shipped;
}

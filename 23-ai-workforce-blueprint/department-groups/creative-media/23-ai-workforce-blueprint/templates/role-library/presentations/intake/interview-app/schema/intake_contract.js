// =============================================================================
// PRES-006 — schema-driven intake completeness gate + version-aware migration.
// =============================================================================
// The PRES-006-owned Worker (worker/src/index.js) imports THIS module. It
// reads the one canonical field-path contract (intake_fields.js) and derives
// everything: the required set, the false-vs-missing distinction, and the
// legacy migration. The hand-copied REQUIRED_BRIEF_FIELDS array that used to
// live in the worker (and to drift) is gone — this is its only replacement.
// (deployed-r2/src/index.js is PRES-005-owned since the disjoint-ownership
// repair and keeps its own pres005 completeness gate.)
//
// Pure functions only — unit-testable with `node --test` offline, no
// Cloudflare runtime, no network.

import { INTAKE_CONTRACT } from "./intake_fields.js";

const CONTRACT = INTAKE_CONTRACT;

/** "deck_brief.OFFER_NAME" -> ["deck_brief", "OFFER_NAME"]. The section named
 *  "intake.json" is stored under the record key "intake". */
export function splitPath(path) {
  if (path.startsWith("intake.json.")) return ["intake", path.slice("intake.json.".length)];
  const i = path.indexOf(".");
  if (i === -1) return [path, ""];
  return [path.slice(0, i), path.slice(i + 1)];
}

/** The section object a canonical path names, created empty when absent.
 *  Returns null when the path is malformed. */
export function sectionFor(intake, path, create = false) {
  const [section, rest] = splitPath(path);
  if (!section || !rest) return null;
  let obj = intake[section];
  if (!obj || typeof obj !== "object") {
    if (!create) return null;
    obj = {};
    intake[section] = obj;
  }
  return obj;
}

/** Read one canonical path WITHOUT creating anything. Returns undefined when
 *  absent. Only the two-level paths this contract defines are supported. */
export function readPath(intake, path) {
  if (!intake || typeof intake !== "object") return undefined;
  const [section, rest] = splitPath(path);
  const obj = intake[section];
  if (!obj || typeof obj !== "object") return undefined;
  const [key, sub] = splitPath(rest);
  if (sub) {
    const inner = obj[key];
    if (!inner || typeof inner !== "object") return undefined;
    return inner[sub];
  }
  return obj[key];
}

/** Write one canonical path, creating its section when absent. */
export function writePath(intake, path, value) {
  const obj = sectionFor(intake, path, true);
  if (!obj) return false;
  const [section, rest] = splitPath(path);
  const [key, sub] = splitPath(rest);
  if (sub) {
    let inner = obj[key];
    if (!inner || typeof inner !== "object") {
      inner = {};
      obj[key] = inner;
    }
    inner[sub] = value;
    return true;
  }
  obj[key] = value;
  return true;
}

// ---------------------------------------------------------------------------
// MISSING vs ANSWERED — the false/no distinction
// ---------------------------------------------------------------------------

/** A field is PRESENT when it holds a real answer. The strings "false" and
 *  "no" (and boolean false) are REAL ANSWERS — a decline recorded by the
 *  client — and never count as missing. undefined / null / blank-string /
 *  empty-array are missing. */
export function isPresent(value) {
  if (value === undefined || value === null) return false;
  if (typeof value === "string") return value.trim().length > 0;
  if (Array.isArray(value)) return true; // an array (even empty for optional image_links) is an answer record
  return true; // numbers, booleans, objects
}

/**
 * The canonical completeness check. Returns { ok, missing: [canonical paths],
 * contract_version }. Distinguishes "answered no/false" from "never asked /
 * never answered" — only the latter is missing.
 */
export function validateIntakeCompleteness(intake) {
  const missing = [];
  for (const path of requiredFieldsFor(intake)) {
    if (!isPresent(readPath(intake, path))) missing.push(path);
  }
  return { ok: missing.length === 0, missing, contract_version: CONTRACT.version };
}

// ---------------------------------------------------------------------------
// Version-aware legacy migration
// ---------------------------------------------------------------------------

function normalizeBooleanish(value, table) {
  if (typeof value !== "string") return value;
  const norm = value.trim().toLowerCase();
  if (Object.prototype.hasOwnProperty.call(table, norm)) return table[norm];
  return value;
}

function sameValue(a, b, table) {
  if (a === undefined || b === undefined) return false;
  const na = typeof a === "string" ? normalizeBooleanish(a, table).trim().toLowerCase() : a;
  const nb = typeof b === "string" ? normalizeBooleanish(b, table).trim().toLowerCase() : b;
  return String(na).toLowerCase() === String(nb).toLowerCase();
}

/**
 * Migrate a legacy (version 1 / no schema_version) intake record forward to
 * the current contract, IN PLACE. Returns
 *   { ok: true,  migrated: [paths], intake }            — migrated (or already current)
 *   { ok: false, conflicts: [{path, canonical_value, legacy_path, legacy_value}], note }
 *                                                       — contradiction: REFUSED
 *
 * Contradiction rule: when a legacy alias holds a DIFFERENT answer than the
 * canonical path already carries, the record is refused with the migration
 * explanation naming both values — never silently chosen. Equal values
 * (after booleanish normalization "true"/"false" -> "yes"/"no") are folded.
 */
export function migrateIntake(intake) {
  if (!intake || typeof intake !== "object") {
    return { ok: false, conflicts: [], note: "migration refused: intake is not an object" };
  }
  const version = intake.schema_version;
  if (version === CONTRACT.version) {
    return { ok: true, migrated: [], intake };
  }
  if (version !== undefined && version !== null) {
    const v = Number(version);
    if (Number.isFinite(v) && v > CONTRACT.version) {
      return {
        ok: false,
        conflicts: [],
        note: `migration refused: record declares schema_version ${v}, newer than this build's contract version ${CONTRACT.version} — refusing to downgrade`,
      };
    }
  }

  const table = CONTRACT.migration.boolean_normalization;
  const migrated = [];
  const conflicts = [];

  for (const field of CONTRACT.fields) {
    const canonical = field.canonical_path;
    const aliases = field.legacy_aliases || [];
    if (!aliases.length) continue;
    const canonValue = readPath(intake, canonical);
    for (const alias of aliases) {
      const legacyValue = readPath(intake, alias);
      if (legacyValue === undefined || legacyValue === null) continue;
      if (typeof legacyValue === "string" && !legacyValue.trim()) continue;
      if (!isPresent(canonValue)) {
        // Move the legacy answer home (booleanish-normalized for flag fields).
        let moved = legacyValue;
        if (typeof moved === "boolean") moved = moved ? "yes" : "no";
        else moved = normalizeBooleanish(moved, table);
        writePath(intake, canonical, moved);
        migrated.push(`${alias} -> ${canonical}`);
        deleteSectionKey(intake, alias);
      } else if (!sameValue(canonValue, legacyValue, table)) {
        conflicts.push({
          path: canonical,
          canonical_value: canonValue,
          legacy_path: alias,
          legacy_value: legacyValue,
        });
      } else {
        // Same answer in both places: drop the redundant legacy copy.
        deleteSectionKey(intake, alias);
        migrated.push(`${alias} (redundant, matches ${canonical})`);
      }
    }
  }

  if (conflicts.length) {
    const details = conflicts
      .map((c) => `${c.legacy_path}=${JSON.stringify(c.legacy_value)} vs ${c.path}=${JSON.stringify(c.canonical_value)}`)
      .join("; ");
    return {
      ok: false,
      conflicts,
      note:
        `migration refused: contradictory legacy values cannot be migrated ` +
        `(contract v${CONTRACT.version}) — ${details}. Both locations were read; ` +
        `they disagree, so neither was chosen. Resolve the record and re-submit.`,
    };
  }

  intake.schema_version = CONTRACT.version;
  return { ok: true, migrated, intake };
}

/** Delete one alias key ("deck_brief.WANT_SALES_CHECKOUT" or a flat
 *  "WANT_SALES_CHECKOUT") without disturbing anything else. */
function deleteSectionKey(intake, alias) {
  const [section, rest] = splitPath(alias);
  if (!rest) {
    delete intake[section];
    return;
  }
  const obj = intake[section];
  if (obj && typeof obj === "object") delete obj[rest];
}

/** Convenience used by the Workers' POST /api/intake: validate + migrate in
 *  one pass, so a legacy record is either migrated and accepted or refused
 *  with the migration note — never half-migrated into storage. */
export function validateAndMigrate(intake) {
  const mig = migrateIntake(intake);
  if (!mig.ok) return mig;
  const check = validateIntakeCompleteness(intake);
  if (!check.ok) {
    return {
      ok: false,
      missing: check.missing,
      note: "intake incomplete — required fields missing or empty (contract v" + CONTRACT.version + ")",
    };
  }
  return { ok: true, migrated: mig.migrated, missing: [], intake };
}

// ---------------------------------------------------------------------------
// THE NEW QUESTION SET (12 to 20 questions; screen inventory Part 3)
// ---------------------------------------------------------------------------
// intake_fields.js stays the contract of the old 28-question set: the live
// worker imports it and a session started on the old set finishes on it.
// tools/gen_ui_questions.mjs generates the page and pages/questions.json from
// QUESTION_SET below.
//
// Row marks: no mark = one counted question. with = a box on that question's
// screen. hidden = the page fills it, nobody reads it. screen "plan" = one
// line of the plan screen. A conditional_on is one condition ({id, equals|in|
// truthy}), or {any: [condition, ...]} when one of several is enough (the
// material box below); every reader of conditional_on reads both shapes the
// same way. needs_offer carries "buy my offer OR a Signature talk" for
// questions 13-15.

const SIGNATURE = { id: "presentation_type", equals: "signature" };
const OFFER = { id: "needs_offer", equals: "yes" };
const ON_FILE = { from: "on_file" };
const DRAFT = { from: "draft" };
const SIGNATURE_OFFER_NOTE = "A Signature talk always ends with your offer, so I need three quick answers about it.";

/** How one answer was given: {origin, value, shown, asked_at, at} (plus
 *  ideas for title and the method name). It is proof, not an answer; Skill
 *  51's prover reads it for a Signature talk. */
function tapRow(id, order, extra = {}) {
  return {
    id: `${id}_tap`, order, kind: "text", with: id, hidden: true, required: true,
    prompt: "When and how this answer was given", storeOn: `intake.${id}_tap`, ...extra,
  };
}

function wantRow(id, order, tick) {
  return {
    id, order, kind: "enum", with: "deliverables", hidden: true, required: true,
    prompt: "Ticked on the list", allowed_values: ["yes", "no"], from_tick: tick,
    storeOn: `pre_presentation_capture.${id.toUpperCase()}`,
  };
}

export const QUESTION_SET = [
  {
    id: "presentation_type", order: 1, kind: "enum", required: true,
    label: "Kind of talk", prompt: "What kind of presentation do you need?",
    storeOn: "pre_presentation_capture.PRESENTATION_TYPE",
    allowed_values: ["from_scratch", "content_personal", "content_general", "signature"],
    value_labels: {
      from_scratch: "A brand-new talk",
      content_personal: "From something I already have, for one person",
      content_general: "From something I already have, for a room",
      signature: "My Signature talk (100+ slides)",
    },
    recommended: "from_scratch",
    recommended_when: [{ on_file: "offer_name", value: "signature" }],
    why: "This decides the shape of everything else.",
  },
  {
    id: "recipient_name", order: 1.1, kind: "text", short: true, required: true, with: "presentation_type",
    label: "Who is it for?", prompt: "Who is it for?",
    storeOn: "pre_presentation_capture.RECIPIENT_NAME",
    conditional_on: { id: "presentation_type", equals: "content_personal" },
  },
  {
    id: "topic", order: 2, kind: "text", required: true,
    label: "Topic", prompt: "What is it about? Tell me like you would tell a friend.",
    storeOn: "intake.topic",
    no_recommendation: "Only you know your topic, so I show two examples.",
    examples: [
      "How busy moms can cook a week of dinners in two hours.",
      "Why small shops lose good workers, and three ways to keep them.",
    ],
  },
  {
    id: "audience", order: 3, kind: "text", required: true,
    label: "Audience", prompt: "Who will be in the room?",
    storeOn: "deck_brief.AUDIENCE", recommended: ON_FILE,
    why: "I write to the people who will be listening.",
  },
  {
    id: "goal", order: 4, kind: "enum", required: true,
    label: "Goal", prompt: "When it ends, what should people do?",
    storeOn: "intake.goal",
    allowed_values: ["buy_offer", "book_call", "sign_up", "just_learn", "something_else"],
    value_labels: {
      buy_offer: "Buy my offer", book_call: "Book a call", sign_up: "Sign up",
      just_learn: "Just learn", something_else: "Something else",
    },
    recommended: "book_call",
    recommended_when: [{ on_file: "offer_name", value: "buy_offer" }],
    why: "The whole talk leads up to this one step.",
  },
  {
    // The saved call to action is the button picked, plus the link or the words.
    id: "cta_action", order: 4.1, kind: "text", short: true, required: true, with: "goal",
    label: "What people do next", prompt: "Paste the link.",
    storeOn: "deck_brief.CTA_ACTION", required_box: true,
    box_prompts: { book_call: "Paste the link.", sign_up: "Paste the link.", something_else: "Tell me what." },
  },
  {
    id: "needs_offer", order: 4.2, kind: "enum", required: true, with: "goal", hidden: true,
    prompt: "Offer questions are asked", allowed_values: ["yes", "no"],
    storeOn: "intake.needs_offer",
  },
  {
    id: "tone", order: 5, kind: "multi", max_picks: 2, joiner: " + ", required: true,
    label: "Feel", prompt: "How should it feel?",
    storeOn: "deck_brief.TONE",
    allowed_values: ["Inspirational", "Tough Love", "Challenger", "Teacher", "Storyteller", "High-Energy", "Calm Premium"],
    recommended: "Teacher + Storyteller",
    help: "You may pick 2.",
    why: "People remember a lesson best when it comes with a story.",
  },
  {
    id: "duration_min", order: 6, kind: "integer", required: true,
    label: "Length", prompt: "How long will you talk?",
    storeOn: "deck_brief.DURATION_MIN",
    allowed_values: ["10", "20", "45", "60", "90"],
    value_labels: { 10: "10 minutes", 20: "20 minutes", 45: "45 minutes", 60: "60 minutes", 90: "90 minutes" },
    value_help: {
      10: "10 to 15 slides", 20: "20 to 28 slides", 45: "45 to 60 slides",
      60: "60 to 80 slides", 90: "100 or more slides",
    },
    recommended: "45",
    recommended_when: [{ id: "presentation_type", equals: "signature", value: "90" }],
    why: "This sets how many slides I make.",
  },
  {
    id: "source_kind", order: 7, kind: "enum", required: true,
    label: "Build from", prompt: "Do you have something I should build from?",
    storeOn: "intake.source_kind",
    allowed_values: ["upload_file", "paste_link", "talk_it_out", "start_fresh"],
    value_labels: {
      upload_file: "Upload a file", paste_link: "Paste a link",
      talk_it_out: "Talk it out", start_fresh: "No, start fresh",
    },
    recommended: "start_fresh",
    recommended_when: [{ id: "presentation_type", in: ["content_personal", "content_general"], value: "upload_file" }],
    why: "Your own words and facts make the talk stronger.",
  },
  {
    id: "extracted_substance", order: 7.1, kind: "text", required: true, with: "source_kind",
    label: "Your material", prompt: "Paste the link.",
    storeOn: "pre_presentation_capture.EXTRACTED_SUBSTANCE",
    // The person's own material: asked whenever they build from something
    // (upload / paste / talk it out) for EVERY kind of deck, and also for a
    // content deck that starts fresh (build_deck needs the material there).
    // Never asked for a non-content deck that starts fresh.
    conditional_on: { any: [
      { id: "source_kind", in: ["upload_file", "paste_link", "talk_it_out"] },
      { id: "presentation_type", in: ["content_personal", "content_general"] },
    ] },
    // shortcut: no upload route exists yet, so a file comes as a link or in chat; the upload button is U23's.
    box_prompts: {
      upload_file: "Paste a link to your file. Or send the file to your assistant in chat, and type its name here.",
      paste_link: "Paste the link.",
      talk_it_out: "Tell me the main things you want to say.",
      start_fresh: "Tell me the main things you want to say.",
    },
  },
  {
    id: "people_in_pictures", order: 8, kind: "enum", required: true,
    label: "People in pictures", prompt: "Who should be in the pictures?",
    storeOn: "intake.people_in_pictures",
    allowed_values: ["me", "audience", "me_and_audience", "no_people"],
    value_labels: {
      me: "Me (add 1 to 3 photos)", audience: "People who look like my audience",
      me_and_audience: "Me and people like my audience", no_people: "No people, just design",
    },
    recommended: "me_and_audience",
    why: "People trust a talk when they can see you and see themselves.",
  },
  {
    id: "image_links", order: 8.1, kind: "image_links", max_links: 3, required: false, with: "people_in_pictures",
    label: "Your photos", prompt: "Paste links to 1 to 3 photos of you.",
    storeOn: "deck_brief.IMAGE_LINKS",
    conditional_on: { id: "people_in_pictures", in: ["me", "me_and_audience"] },
  },
  {
    id: "people_who", order: 8.2, kind: "enum", required: true, with: "people_in_pictures",
    label: "Who are they?", prompt: "Who are they?",
    storeOn: "intake.people_who",
    conditional_on: { id: "people_in_pictures", in: ["audience", "me_and_audience"] },
    allowed_values: ["mostly_women", "mostly_men", "even_mix", "match_audience"],
    value_labels: {
      mostly_women: "Mostly women", mostly_men: "Mostly men", even_mix: "An even mix",
      match_audience: "Match the audience I described",
    },
    recommended: "match_audience",
    why: "The pictures should look like the people in the room.",
  },
  {
    id: "brand_primary", order: 9, kind: "logo", required: false,
    label: "Logo and colors", prompt: "Your logo and colors",
    storeOn: "deck_brief.BRAND_PRIMARY", logo_on_slides: "deck_brief.LOGO_ON_SLIDES",
    recommended: "none", recommended_label: "No logo, pick colors for me.",
    recommended_when: [{ on_file: "brand_primary", value: "on_file" }],
    why: "Every slide uses the same look.",
  },
  {
    id: "deliverables", order: 10, kind: "multi", joiner: ", ", required: true,
    label: "Building", prompt: "What do you want built with it?",
    storeOn: "intake.deliverables",
    allowed_values: ["script", "voice", "workbook", "infographic", "video", "sales_checkout", "vsl_page", "emails", "motion"],
    value_labels: {
      script: "Speaker script and teleprompter", voice: "Voice recording of the talk",
      workbook: "Workbook", infographic: "One-page infographic",
      video: "Video of the talk (also your video sales letter)",
      sales_checkout: "Sales page and checkout page", vsl_page: "Video sales letter page",
      emails: "Follow-up emails", motion: "Moving graphics on 2 slides",
    },
    ticks_too: { video: "voice" },
    recommended: "script, workbook",
    recommended_when: [{ id: "goal", equals: "buy_offer", value: "script, voice, workbook, video, sales_checkout, vsl_page" }],
    why: "These fit what you want people to do.",
  },
  wantRow("want_sales_checkout", 10.1, "sales_checkout"),
  wantRow("want_vsl_page", 10.2, "vsl_page"),
  wantRow("want_email_sequences", 10.3, "emails"),
  wantRow("want_motion_graphics", 10.4, "motion"),
  {
    id: "client_notes", order: 11, kind: "text", required: true,
    label: "Anything else", prompt: "Anything else I should know?",
    storeOn: "deck_brief.CLIENT_NOTES",
    quick: { value: "no", label: "No, go." },
    recommended: "no", why: "I have what I need to start.",
  },
  tapRow("client_notes", 11.1),
  {
    id: "offer_name", order: 13, kind: "text", short: true, required: true,
    label: "Offer", prompt: "What is the offer called?", signature_note: SIGNATURE_OFFER_NOTE,
    storeOn: "deck_brief.OFFER_NAME", conditional_on: OFFER,
    recommended: ON_FILE, why: "I use your exact name for it. I never make one up.",
  },
  tapRow("offer_name", 13.1),
  {
    id: "final_price", order: 14, kind: "text", short: true, number: true, required: true,
    label: "Price", prompt: "What does it cost?", signature_note: SIGNATURE_OFFER_NOTE,
    storeOn: "deck_brief.FINAL_PRICE", conditional_on: OFFER,
    recommended: ON_FILE, why: "The price on the slides and the pages must match.",
  },
  {
    id: "payment_plan", order: 14.1, kind: "text", short: true, required: false, with: "final_price", switch: "Payment plan",
    label: "Payment plan", prompt: "What is the payment plan?",
    storeOn: "deck_brief.PAYMENT_PLAN", conditional_on: OFFER,
  },
  {
    id: "vip_tier", order: 14.2, kind: "text", short: true, required: false, with: "final_price", switch: "VIP level",
    label: "VIP level", prompt: "What is the VIP level?",
    storeOn: "deck_brief.VIP_TIER", conditional_on: OFFER,
  },
  tapRow("final_price", 14.3),
  {
    id: "offer_stack", order: 15, kind: "text", required: true,
    label: "What the buyer gets", prompt: "What does the buyer get? List it.", signature_note: SIGNATURE_OFFER_NOTE,
    storeOn: "deck_brief.OFFER_STACK", conditional_on: OFFER,
    recommended: ON_FILE, why: "People buy when they can see all they get.",
  },
  tapRow("offer_stack", 15.1),
  {
    // M8 (2026-12-24): asked only for a deck with an offer, only while today's
    // engine (switch old) makes the decks, and only when no time was stated in
    // the offer list. Page and chat enforce that rule in code; the row stays
    // required:false so no door blocks on it outside that rule.
    id: "time_to_result", order: 15.2, kind: "text", short: true, required: false,
    label: "How soon the result comes", prompt: "How soon does your buyer see the result?",
    help: "A rough time is fine.",
    storeOn: "deck_brief.TIME_TO_RESULT", conditional_on: OFFER,
    no_recommendation: "Only you know how soon the result comes, so I show two examples.",
    examples: ["about 2 weeks", "in 8 weeks"], why: "The deck states how long the result takes.",
  },
  {
    id: "proof", order: 16, kind: "text", required: true,
    label: "Proof", prompt: "What proof do you have? Wins, numbers, kind words.",
    storeOn: "deck_brief.PROOF_ASSETS", conditional_on: { id: "goal", equals: "buy_offer" },
    quick: { value: "None yet. Use my story instead.", label: "None yet. Use my story instead." },
    recommended: "None yet. Use my story instead.", why: "A true story is proof too.",
  },
  {
    id: "pain_points", order: 17, kind: "text", required: true,
    label: "What keeps them up", prompt: "What keeps your audience up at night? Give me 3.",
    storeOn: "intake.pain_points", conditional_on: SIGNATURE,
    recommended: DRAFT, accept_label: "Yes, use these", why: "I drafted these from what you told me.",
  },
  tapRow("pain_points", 17.1),
  {
    id: "story", order: 18, kind: "text", required: true,
    label: "Your story", prompt: "Tell me your story, short version: the low point, the turn, and where you are now.",
    storeOn: "intake.story", conditional_on: SIGNATURE,
    no_recommendation: "This is your own story, so I cannot guess it. I show two examples.",
    examples: [
      "I was broke and scared. A friend showed me one simple plan. Now I run a team of ten.",
      "I froze on stage. I learned to breathe and slow down. Now I speak every month.",
    ],
  },
  tapRow("story", 18.1),
  {
    id: "teaching_steps", order: 19, kind: "text", required: true,
    label: "What you teach", prompt: "What are the 3 to 7 steps or secrets you teach?",
    storeOn: "intake.teaching_steps", conditional_on: SIGNATURE,
    recommended: DRAFT, accept_label: "Yes, use these", why: "I drafted these from what you gave me.",
  },
  tapRow("teaching_steps", 19.1),
  {
    id: "signature_frame", order: 20, kind: "enum", required: true,
    label: "Style of talk", prompt: "Pick the style of talk.",
    storeOn: "intake.signature_frame", conditional_on: SIGNATURE,
    allowed_values: ["original", "rulebook", "vault", "quest"],
    value_labels: { original: "The Original", rulebook: "The Rulebook", vault: "The Vault", quest: "The Quest" },
    value_help: {
      original: "Your story, your steps, your offer.",
      rulebook: "You teach the rules that win.",
      vault: "You open one secret at a time.",
      quest: "You lead the room on a journey.",
    },
    recommended: "original", why: "It works for almost every talk.",
  },
  {
    id: "look", order: 21, kind: "look", required: true,
    label: "Look", prompt: "Pick your look.",
    storeOn: "intake.look", allowed_values: ["a", "b", "c"],
    value_labels: { a: "Sample A", b: "Sample B", c: "Sample C" },
    recommended: "a", why: "Sample A is the closest to your brand.",
  },

  // --- the plan screen ------------------------------------------------------
  {
    id: "title", order: 30, kind: "text", short: true, required: false, screen: "plan", ideas: true,
    label: "Title", prompt: "What is the title of your talk?",
    storeOn: "intake.title", recommended: DRAFT, why: "I like the first one best.",
    accept_label: "Use my title. I do not need other ideas.",
  },
  tapRow("title", 30.1, { screen: "plan" }),
  {
    id: "picture_model", order: 31, kind: "enum", required: true, screen: "plan",
    label: "Pictures by", prompt: "Who should make your pictures?",
    storeOn: "intake.picture_model", allowed_values: ["sunburst", "flare", "banana"],
    value_labels: { sunburst: "GPT Image 2.6 Sunburst", flare: "Flare", banana: "Nano Banana 3" },
    value_help: {
      sunburst: "Best all-round. Cleanest look.",
      flare: "The fast one. Strong poster-style layouts.",
      banana: "Google's newest. Best when you give it many photos of yourself or your product (up to 14).",
    },
    recommended: "sunburst", why: "Best all-round. Cleanest look.",
  },
  {
    id: "run_mode", order: 32, kind: "enum", required: true, screen: "plan",
    label: "Speed", prompt: "How fast should I build it?",
    storeOn: "pre_presentation_capture.RUN_MODE", allowed_values: ["ultra", "standard", "economy"],
    value_labels: { ultra: "Ultra", standard: "Standard", economy: "Saver" },
    value_help: {
      ultra: "As many writers at once as your computer can safely run. Fastest.",
      standard: "Up to 100 writers at once. Leaves room for your other AI helpers.",
      economy: "Uses the plan you already pay for. 3 writers at a time. Much slower.",
    },
    recommended: "ultra",
    recommended_when: [{ ready: "slow_writer_only", value: "economy" }],
    slow_writer_line: "Add a DeepSeek key (best) or an OpenRouter key to go much faster.",
    why: "Fastest, and still safe for your computer.",
  },
  {
    id: "pages_kind", order: 33, kind: "enum", required: true, screen: "plan",
    label: "Pages", prompt: "What kind of pages do you want?",
    storeOn: "intake.pages_kind", allowed_values: ["simple", "signature"],
    ask_if: { question_id: "deliverables", contains_any: ["sales_checkout", "vsl_page"] },
    value_labels: { simple: "Simple pages", signature: "Signature pages (stronger, a little longer)" },
    needs_ready: { signature: "signature_pages" },
    recommended: "simple",
    recommended_when: [{ ready: "signature_pages", id: "goal", equals: "buy_offer", value: "signature" }],
    why: "These are ready first.",
  },
  {
    id: "voice", order: 34, kind: "enum", required: true, screen: "plan",
    label: "Voice", prompt: "Whose voice should I use?",
    storeOn: "intake.voice", allowed_values: ["studio", "own"],
    ask_if: { question_id: "deliverables", contains: "voice" },
    value_labels: { studio: "A studio voice", own: "My own voice" },
    needs_ready: { own: "own_voice" },
    recommended: "studio",
    recommended_when: [{ ready: "own_voice", value: "own" }],
    why: "It is ready to use now.",
  },
  {
    id: "speech_speed_preference", order: 35, kind: "enum", required: true, screen: "plan",
    label: "Pace", prompt: "How fast should the voice talk?",
    storeOn: "intake.json", key: "speech_speed_preference",
    ask_if: { question_id: "deliverables", contains: "voice" },
    allowed_values: ["default", "medium", "fast"],
    value_labels: { default: "Normal", medium: "A little faster", fast: "Fast" },
    recommended: "default", why: "Easy to follow.",
  },
  {
    // after_seconds, note and person_only are the owner's rule for every door.
    id: "pick_for_me", order: 36, kind: "enum", required: true, screen: "plan",
    label: "If I need you and you do not answer in 15 minutes",
    prompt: "If I need you and you do not answer in 15 minutes, should I pick the recommended answer for you?",
    storeOn: "intake.pick_for_me", allowed_values: ["yes", "no"],
    value_labels: { yes: "Pick the recommended answer for me", no: "Wait for me" },
    recommended: "yes", why: "Your build keeps moving. I never spend more money or publish a page this way.",
    after_seconds: 900, note: "picked for you.",
    person_only: ["build_it", "credits_out", "key_refused", "key_cap", "over_budget", "stop", "test_decks_go"],
  },
  {
    id: "transformation_promise", order: 37, kind: "text", required: false, screen: "plan",
    label: "The promise", prompt: "What will change for the people who listen?",
    storeOn: "deck_brief.TRANSFORMATION_PROMISE", recommended: DRAFT, why: "I drafted this from what you told me.",
    accept_label: "Yes, use this",
  },
  {
    id: "named_methodology", order: 38, kind: "text", short: true, required: false, screen: "plan", ideas: true,
    label: "Name of what you teach", prompt: "What do you call the way you teach this?",
    storeOn: "deck_brief.NAMED_METHODOLOGY", recommended: DRAFT, why: "I like the first one best.",
    accept_label: "Use this name. I do not need other ideas.", none_label: "It has no name. Go on without one.",
  },
  tapRow("named_methodology", 38.1, { screen: "plan" }),
  {
    // Answers to decisions shown on the plan screen, the timer's picks included.
    id: "plan_decisions", order: 39, kind: "text", required: false, screen: "plan", hidden: true,
    prompt: "Answers given on the plan screen", storeOn: "intake.plan_decisions",
  },
];

/** Rows that keep an answer in the record (tap rows are proof, not answers). */
export function answerRows() {
  return QUESTION_SET.filter((q) => !q.id.endsWith("_tap"));
}

/** "intake.goal" and {storeOn:"intake.json", key} -> the canonical path. */
export function canonicalPathFor(q) {
  if (q.storeOn === "intake.json") return "intake.json." + q.key;
  return q.storeOn.replace(/^intake\./, "intake.json.");
}

/** What a new-set record must hold. For a deck with an offer the method name
 *  is required again (a name, or the person's own no-name words); the time to
 *  result is required only while today's engine makes the decks and no time
 *  was stated, enforced box-side in intake_writer.validate_intake_completeness. */
export const NEW_SET_REQUIRED = {
  always: [
    "pre_presentation_capture.PRESENTATION_TYPE",
    "intake.json.topic",
    "deck_brief.AUDIENCE",
    "intake.json.goal",
    "deck_brief.CTA_ACTION",
    "deck_brief.TONE",
    "deck_brief.DURATION_MIN",
    "intake.json.deliverables",
    "pre_presentation_capture.WANT_SALES_CHECKOUT",
    "pre_presentation_capture.WANT_VSL_PAGE",
    "pre_presentation_capture.WANT_EMAIL_SEQUENCES",
    "pre_presentation_capture.WANT_MOTION_GRAPHICS",
  ],
  offer: ["deck_brief.OFFER_NAME", "deck_brief.FINAL_PRICE", "deck_brief.OFFER_STACK", "deck_brief.NAMED_METHODOLOGY"],
  signature: [
    "intake.json.title", "intake.json.pain_points", "intake.json.story",
    "intake.json.teaching_steps", "intake.json.signature_frame",
  ],
};

/** The required list for this record: the old set's own list, or the new
 *  set's rules for this person's path. A new-set goal is one of the buttons;
 *  the old chat interview kept a goal as free text. */
export function requiredFieldsFor(intake) {
  const goal = readPath(intake, "intake.json.goal");
  const goals = QUESTION_SET.find((q) => q.id === "goal").allowed_values;
  if (!goals.includes(goal)) return CONTRACT.required_fields;
  const signature = readPath(intake, "pre_presentation_capture.PRESENTATION_TYPE") === "signature";
  // The material box (the extracted_substance row's own condition): required
  // whenever the person builds from something, and for a content deck even
  // when they start fresh. Mirrored box-side in intake_writer.py.
  const materialOwed = ["upload_file", "paste_link", "talk_it_out"]
    .includes(readPath(intake, "intake.json.source_kind"))
    || ["content_personal", "content_general"]
      .includes(readPath(intake, "pre_presentation_capture.PRESENTATION_TYPE"));
  return [
    ...NEW_SET_REQUIRED.always,
    ...(goal === "buy_offer" || signature ? NEW_SET_REQUIRED.offer : []),
    ...(signature ? NEW_SET_REQUIRED.signature : []),
    ...(materialOwed ? ["pre_presentation_capture.EXTRACTED_SUBSTANCE"] : []),
  ];
}

/** Where each of the old set's 28 questions went (screen inventory Part 7). */
export const FIELD_MAP = [
  { id: "presentation_type", status: "kept", now: "Question 1." },
  { id: "duration_min", status: "kept", now: "Question 6." },
  { id: "recipient_name", status: "kept", now: "The box \"Who is it for?\" on question 1." },
  { id: "extracted_substance", status: "merged", now: "The box on question 7." },
  { id: "offer_name", status: "kept", now: "Question 13." },
  { id: "named_methodology", status: "derived", now: "A line on the plan screen. Required for a deck with an offer: a name, or the no-name choice in the person's own words." },
  { id: "transformation_promise", status: "derived", now: "The promise line on the plan screen. No longer required." },
  { id: "time_to_result", status: "kept", now: "Question 15.5, asked only for a deck with an offer while today's engine makes the decks and no time was stated in question 15." },
  { id: "audience", status: "kept", now: "Question 3." },
  { id: "cta_action", status: "kept", now: "Question 4: the button picked, plus the link or the typed words." },
  { id: "brand_primary", status: "kept", now: "Question 9." },
  { id: "image_links", status: "kept", now: "The photos on question 8." },
  { id: "tone", status: "kept", now: "Question 5." },
  { id: "final_price", status: "kept", now: "Question 14." },
  { id: "speech_speed_preference", status: "kept", now: "The pace on the plan screen." },
  { id: "want_sales_checkout", status: "kept", now: "A tick on question 10." },
  { id: "sales_checkout_declined_reason", status: "dropped", now: "A no is saved as no (owner decision D4)." },
  { id: "want_vsl_page", status: "kept", now: "A tick on question 10." },
  { id: "vsl_page_declined_reason", status: "dropped", now: "A no is saved as no (owner decision D4)." },
  { id: "want_email_sequences", status: "kept", now: "A tick on question 10." },
  { id: "email_sequences_declined_reason", status: "dropped", now: "A no is saved as no (owner decision D4)." },
  { id: "want_motion_graphics", status: "kept", now: "A tick on question 10." },
  { id: "motion_graphics_declined_reason", status: "dropped", now: "A no is saved as no (owner decision D4)." },
  { id: "run_mode", status: "kept", now: "The speed line on the plan screen." },
  { id: "ollama_plan", status: "not_asked", now: "Read from the box." },
  { id: "deepseek_variant", status: "not_asked", now: "Read from the box." },
  { id: "openrouter_model", status: "not_asked", now: "Picked by the system from the live list." },
  { id: "client_notes", status: "kept", now: "Question 11." },
];

/**
 * Kie Slide Submitter -- webhook-primary, poll-fallback, crash-safe
 *
 * Implements the DESIGN.md section 7 + 8 submit-and-wait loop:
 *   1. For each slide: generate perTaskSecret + random submitId, write registry row
 *   2. POST createTask with callBackUrl pointing at the central Worker
 *   3. Record returned taskId into registry; write taskId->submitId index
 *   4. Submit ALL slides first (respecting 20-per-10-seconds rate limit), THEN wait
 *   5. Wait by polling local done-markers (cheap, local disk, not Kie's query budget)
 *   6. Fallback: if done-marker not found within timeout, poll Kie recordInfo once,
 *      then backoff, then mark failed-timeout at ceiling
 *   7. Crash-safe resume: on restart, skip slides already in registry with a taskId
 *
 * Rate limits observed (source: https://docs.kie.ai/, verified 2026-06-14):
 *   Creation: 20 requests per 10 seconds per account
 *   Status query: 10 requests per second per taskId (kie-common-rules.md rule 3)
 *
 * Usage:
 *   const submitter = new KieSlideSubmitter({
 *     clientSlug, kieApiKey, kvWorkerUrl, workspaceDir,
 *     callbackHmacKey,  -- shared with Worker (KIE_CALLBACK_HMAC_KEY)
 *     kvReadToken       -- shared with Worker (KVREAD_TOKEN)
 *   });
 *   const results = await submitter.submitDeck(slides, { model, callbackThreshold });
 *
 * callBackUrl format (security-hardened, 2026-06-14):
 *   /cb?c=<clientSlug>&j=<submitId>&s=<callbackValidator>&h=<perTaskSecretHmac>
 *
 *   submitId          -- 128-bit random hex (fix A); never deckId_slideId
 *   callbackValidator -- HMAC-SHA256(clientSlug + ":" + submitId, callbackHmacKey) (fix D)
 *   perTaskSecretHmac -- HMAC-SHA256(perTaskSecret, callbackHmacKey) (fix C)
 *
 * Neither the raw perTaskSecret nor any other secret appears in the URL (fixes C + D).
 */

const fs     = require('fs');
const path   = require('path');
const crypto = require('crypto');
const os = require('os');
const { spawnSync } = require('child_process');
const { KieKvPoller } = require('./box-kv-poller');
const { resolveDataRoot, ensureDirs } = require('./data-root');

const KIE_CREATE_TASK_URL = 'https://api.kie.ai/api/v1/jobs/createTask';
// The relay Worker base URL is per-deployment. Read it from KIE_KV_BASE_URL (set per box in the
// box .env; see DEPLOY.md) or pass opts.kvWorkerUrl. The placeholder default carries no operator
// zone -- an unconfigured box fails loudly on DNS rather than silently hitting someone else's relay.
const CALLBACK_WORKER_URL = process.env.KIE_KV_BASE_URL || 'https://kie-callback.<your-cf-zone>';

// 20 requests per 10 seconds per account -- source: https://docs.kie.ai/ (verified 2026-06-14)
const RATE_LIMIT_MAX    = 20;
const RATE_LIMIT_WINDOW = 10000; // ms

// Callback mode threshold: use webhook+KV for decks with more slides than this;
// use efficient batch polling (Candidate C from DESIGN.md) for smaller decks.
const DEFAULT_CALLBACK_THRESHOLD = 5;

// MODEL TIMEOUTS -- primary model is GPT Image 2.6 Sunburst (operator ruling 2026-09-09,
// supersedes GPT Image 2 as the default). GPT Image 2.6 serves every ratio natively
// (rule 11, kie-common-rules.md: no ratio requires the legacy route). GPT Image 2
// (legacy) is RETAINED but nothing dispatches to it by necessity; its timeout keys
// stay live below. nano-banana-pro is FALLBACK-ONLY.
// Per-model callback timeout defaults (ms) before falling back to Kie poll
const MODEL_TIMEOUTS = {
  'gpt-image-2-6/sunburst-text-to-image':  300000,  // 5 minutes (default model for all client presentations)
  'gpt-image-2-6/sunburst-image-to-image': 300000,  // 5 minutes (default model with reference images)
  // LEGACY -- retained; not dispatched by necessity (rule 11: 2.6 serves 3:1, 1:3, 9:21 natively).
  'gpt-image-2-text-to-image':  300000,  // 5 minutes (legacy, retained; no ratio requires it)
  'gpt-image-2-image-to-image': 300000,  // 5 minutes (legacy with reference images, retained)
  // FALLBACK-ONLY: nano-banana-pro fires only on hard API failure of the primary. Never use as primary.
  'nano-banana-pro': 120000,  // 2 minutes (fast model -- FALLBACK-ONLY)
  'default':         180000   // 3 minutes fallback
};

// ---------------------------------------------------------------------------
// SHARED IMAGE-PROMPT GATE PARITY (canonical gate: prompt_gate.py)
// ---------------------------------------------------------------------------
// This relay used to POST any `slide.prompt` to the paid kie.ai API with ZERO quality
// checks. It is SHARED across skills — Skill 47 (movie frames), Skill 59 (Anthology book
// covers), and the video roles all submit through it — so the PRESENTATIONS-specific
// rule 12 prompt-length band + English/Latin pin + gpt-image-2-6 mode-pin are OPT-IN via
// KIE_PROMPT_GATE=presentations (mirrors prompt_gate.presentations_gate_enabled). Forcing
// the deck band / English-only pin on a movie frame or a portrait book cover would break
// those skills, so by DEFAULT this relay enforces only the universal-safe floor
// (dead-endpoint + empty-prompt refusal). Skill 74 judges the model's rule 12 band.
// Both i2i routes are valid image-to-image dispatch targets: the default
// GPT Image 2.6 Sunburst i2i route, and the retained legacy GPT Image 2 i2i
// route (rule 11: 2.6 serves 3:1, 1:3, 9:21 natively; the legacy route is
// retained but nothing dispatches to it by necessity).
const GATE_MODEL_I2I        = 'gpt-image-2-6/sunburst-image-to-image';
const GATE_MODEL_I2I_LEGACY = 'gpt-image-2-image-to-image';
const GATE_MODELS_I2I       = new Set([GATE_MODEL_I2I, GATE_MODEL_I2I_LEGACY]);
const DEAD_ENDPOINT_FRAGMENT = '/api/v1/image/gpt-image';
const ENGLISH_PIN =
  'All text rendered in the image MUST be in English, Latin alphabet ONLY. ' +
  'NO Chinese/CJK or non-Latin characters anywhere. Render the copy spelled ' +
  'correctly, letter-for-letter. No garbled, misspelled, or invented text.';

function _normWs(s) { return String(s).replace(/\s+/g, ' ').trim().toLowerCase(); }

// True iff the PRESENTATIONS full gate is opted into (KIE_PROMPT_GATE=presentations|full|1|on|true).
function _presentationsGateEnabled() {
  const v = String(process.env.KIE_PROMPT_GATE || '').trim().toLowerCase();
  return v === 'presentations' || v === 'full' || v === '1' || v === 'on' || v === 'true';
}

function checkPromptBand(prompt, model, id) {
  const roots = [path.resolve(__dirname, '..'), process.env.OPENCLAW_SKILLS_DIR,
    path.join(os.homedir(), '.openclaw', 'skills'), '/data/.openclaw/skills'].filter(Boolean);
  const adapter = process.env.KIE_LIVE_ADAPTER_PATH ?? roots.flatMap(root =>
    ['74-kie-live-adapter', 'kie-live-adapter'].map(name => path.join(root, name, 'scripts', 'kie_live_adapter.py'))
  ).find(p => fs.existsSync(p));
  let result;
  if (adapter) {
    const run = spawnSync('python3', [adapter, 'prompt-budget', '--model', model, '--check', '--prompt-file', '-', '--json'], {
      input: prompt, encoding: 'utf8', timeout: 90000,
      env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' },
    });
    try { result = JSON.parse(run.stdout); } catch (_) { /* no usable budget */ }
  }
  const status = result?.data?.status;
  if (result?.state === 'validated' && ['PASS', 'BELOW_TARGET'].includes(status)) return;
  if (status === 'BELOW_FLOOR') throw new Error(`slide ${id}: AF-P1: ${result.error?.msg || 'prompt below model floor'}`);
  if (status === 'ABOVE_MAX') throw new Error(`slide ${id}: AF-P2: ${result.error?.msg || 'prompt above model maximum'}`);
  throw new Error(`slide ${id}: Skill 74 prompt band unavailable for ${model}; no image submitted`);
}

/**
 * Gate one slide's prompt before it reaches the paid kie.ai createTask call. Throws on any
 * violation (the caller's try/catch marks the slide failed and it is never submitted).
 * Universal-safe checks (dead-endpoint + empty-prompt refusal) ALWAYS run. The presentations
 * length + mode + pin invariants run only when KIE_PROMPT_GATE=presentations, so shared
 * callers (movie / Anthology / video) are unaffected by default.
 * Returns the prompt (with the English/Latin pin appended when the presentations gate is on).
 */
function gateSlidePrompt(slide, model) {
  const raw      = String(slide.prompt || '');
  const stripped = raw.trim();
  const id       = slide.slideId;

  // Universal-safe floor — applies to EVERY caller regardless of skill.
  if (stripped.includes(DEAD_ENDPOINT_FRAGMENT)) {
    throw new Error(`slide ${id}: dead endpoint fragment '${DEAD_ENDPOINT_FRAGMENT}' present in prompt body — refusing`);
  }
  if (!stripped) {
    throw new Error(`slide ${id}: empty / whitespace-only prompt — nothing to render; refusing to submit to the paid API`);
  }

  if (!_presentationsGateEnabled()) {
    return raw;  // shared callers: universal-safe only, behavior unchanged
  }

  // Mode consistency: reference images present => model MUST be image-to-image, or the
  // references are ignored and the model invents its own logo/portrait.
  if (slide.inputImages?.length && !GATE_MODELS_I2I.has(model)) {
    throw new Error(`slide ${id}: inputImages present but model is '${model}'; a reference-bearing render MUST use '${GATE_MODEL_I2I}' (or the retained legacy '${GATE_MODEL_I2I_LEGACY}') (image-to-image).`);
  }
  // A logo-bearing slide with no reference image invents a NEW mark each render.
  if (slide.logoBearing && !(slide.inputImages?.length)) {
    throw new Error(`slide ${id}: logo-bearing slide with empty inputImages — a text-to-image call invents a NEW mark each render (logo-mutation defect). Pass the real logo via inputImages and use '${GATE_MODEL_I2I}'.`);
  }
  const final = _normWs(raw).includes(_normWs(ENGLISH_PIN)) ? raw : raw.replace(/\s+$/, '') + '\n\n' + ENGLISH_PIN;
  checkPromptBand(raw, model, id);
  if (final !== raw) checkPromptBand(final, model, id);
  return final;
}


/**
 * Skill 74 normalized task metadata -> {taskId, modelId, callbackUrl, state}. Reads the adapter's result
 * JSON (task_id, model_id, state, data.callback_url) or the flat {task_id, model_id, callback_url}.
 */
function normalizeAdapterTask(r) {
  const o = (r && typeof r === 'object') ? r : {};
  const d = (o.data && typeof o.data === 'object') ? o.data : {};
  return {
    taskId:      typeof o.task_id === 'string' && o.task_id ? o.task_id : null,
    modelId:     typeof o.model_id === 'string' && o.model_id ? o.model_id : null,
    callbackUrl: o.callback_url || d.callback_url || null,
    state:       o.state || null
  };
}

class KieSlideSubmitter {
  /**
   * @param {object} opts
   * @param {string} opts.clientSlug       -- client identifier (no spaces/special chars)
   * @param {string} opts.kieApiKey        -- Kie API key (Bearer token)
   * @param {string} opts.kvWorkerUrl      -- Worker base URL
   * @param {string} [opts.workspaceDir]   -- DEPRECATED, kept for callers: it no
   *                                          longer decides where paid-job state
   *                                          lives. Skill 46 used to write its
   *                                          registry/index/done under whatever
   *                                          directory a caller passed, so a run
   *                                          folder inside a replaceable skill tree
   *                                          lost the evidence a resubmit is decided
   *                                          on (F21 item 11).
   * @param {string} [opts.dataRoot]       -- explicit durable-root pin. Default: the
   *                                          ONE resolver,
   *                                          shared-utils/durable-data-root.sh,
   *                                          which Skill 74 executes too, so both
   *                                          modules see the same root.
   * @param {string} [opts.callbackHmacKey] -- this client's PER-CLIENT derived callback key
   *                                          (fix F): HMAC-SHA256(clientSlug, fleet master).
   *                                          The Worker re-derives the same value from its
   *                                          master + the c= slug. Required for callback mode
   *                                          only (large decks); omit for small decks (fix 33).
   * @param {string} [opts.kvReadToken]     -- this client's PER-CLIENT derived /kv-read bearer
   *                                          token (fix F). Required for callback mode only.
   */
  constructor(opts) {
    this.clientSlug      = opts.clientSlug;
    this.kieApiKey       = opts.kieApiKey;
    this.kvWorkerUrl     = opts.kvWorkerUrl || CALLBACK_WORKER_URL;
    this.workspaceDir    = opts.workspaceDir;
    // Fix 33: the per-client callback key + /kv-read token are ONLY needed on the
    // callback (large-deck) path. They are validated lazily in submitDeck() once the
    // deck size decides useCallbacks -- a small deck needs neither Worker secret.
    this.callbackHmacKey = opts.callbackHmacKey || '';
    this.kvReadToken     = opts.kvReadToken || '';

    // F21 item 11: resolve the durable root ONCE, here, and hand the SAME layout to
    // every poller this submitter builds. Two computations are how one job ends up
    // with two answers about where it lives.
    this.layout       = resolveDataRoot({ scope: this.clientSlug, dataRoot: opts.dataRoot });
    ensureDirs(this.layout, ['registry', 'index', 'done']);
    this.registryDir  = this.layout.registry;
    this.indexDir     = this.layout.index;
    this.doneDir      = this.layout.done;

    // Poller is created lazily in submitDeck() with callbacksEnabled set from deck size.
    this.poller = null;

    // Token bucket for rate limiting (20 per 10s)
    this._bucket = { tokens: RATE_LIMIT_MAX, lastRefill: Date.now() };
  }

  /**
   * Submit a deck of slides to Kie and wait for all results.
   *
   * @param {Array<{slideId, prompt, model, targetPath, deckId, inputImages}>} slides
   * @param {object} [opts]
   * @param {string} [opts.model]               -- override model for all slides
   * @param {number} [opts.callbackThreshold]   -- slide count above which callbacks are used
   * @param {number} [opts.timeoutMs]           -- per-slide callback timeout (ms)
   * @returns {Promise<Array<{slideId, status, resultUrls, localPath, code}>>}
   */
  async submitDeck(slides, opts = {}) {
    const threshold = opts.callbackThreshold ?? DEFAULT_CALLBACK_THRESHOLD;
    const useCallbacks = slides.length > threshold;

    console.log(`[kie-submit] deck of ${slides.length} slides; callbacks=${useCallbacks} (threshold=${threshold})`);

    // Fix 33: only the callback (large-deck) path needs the Worker secrets. Validate
    // them here, after the deck size decides useCallbacks, instead of in the constructor.
    if (useCallbacks) {
      if (!this.callbackHmacKey) {
        throw new Error('[kie-submit] callbackHmacKey is required for callback mode (KIE_CALLBACK_HMAC_KEY)');
      }
      if (!this.kvReadToken) {
        throw new Error('[kie-submit] kvReadToken is required for callback mode (KVREAD_TOKEN)');
      }
      // F21 ITEM 10 -- ONE PAID TRANSPORT PER MODE. Skill 07/74 own the paid submit
      // (catalogue, schema validation, preflight, price, one submit per request). This
      // function's own createTask POST is the LEGACY direct-submit; keeping it as a
      // second callback-mode transport means two code paths can mint two identities for
      // one job. Callback mode therefore goes through
      //   prepareCallback -> kie_live_adapter.py submit --callback-url -> adoptAdapterTask
      // and the small deck (callbacks OFF, below the threshold) keeps its documented
      // direct-poll exemption with no callback deployment of any kind.
      const allowLegacy = opts.allowLegacyDirectSubmit === true
        || String(process.env.KIE_ALLOW_LEGACY_DIRECT_CALLBACK || '') === '1';
      if (!allowLegacy) {
        throw new Error(
          '[kie-submit] callback mode must submit through Skill 74, not a direct createTask: use ' +
          'prepareCallback() -> kie_live_adapter.py submit --callback-url <that URL> -> adoptAdapterTask(). ' +
          'A deck at or below the callback threshold still uses submitDeck() unchanged. ' +
          'Set opts.allowLegacyDirectSubmit (or KIE_ALLOW_LEGACY_DIRECT_CALLBACK=1) only to replay a ' +
          'legacy deck deliberately.');
      }
    }

    // Build the poller lazily with the right mode. When callbacks are disabled the poller
    // skips the KV phase entirely and polls Kie recordInfo directly (fix 33) -- no secret.
    this.poller = new KieKvPoller({
      clientSlug:       this.clientSlug,
      kvWorkerUrl:      this.kvWorkerUrl,
      layout:           this.layout,        // F21 item 11: the SAME resolved root, never a second one
      kvReadToken:      this.kvReadToken,   // Fix B/F: per-client bearer token (callback path only)
      callbacksEnabled: useCallbacks        // Fix 33: false => direct Kie recordInfo poll
    });

    // --- Phase 1: Resume-safe registry load; skip already-submitted slides ---
    // Fix A: submitId is now a 128-bit random hex. Registry files are keyed by that random ID.
    // To resume, scan the registry directory for a file whose deckId+slideId label matches.
    const registryByLabel = this._loadRegistryByLabel();

    const pending   = [];
    const submitted = []; // slides with existing taskId (crash-resume)

    for (const slide of slides) {
      const label    = `${slide.deckId}_${slide.slideId}`; // human-readable label, NOT the KV key
      const existing = registryByLabel[label] || null;

      if (existing?.taskId) {
        const submitId = existing.submitId;
        // Already submitted; check if done
        const done = this._readDoneMarker(existing.taskId);
        if (done) {
          submitted.push({ ...slide, submitId, taskId: existing.taskId, done });
        } else {
          // Was submitted but not done -- re-enter the wait queue
          pending.push({ ...slide, submitId, taskId: existing.taskId,
                         perTaskSecret: existing.perTaskSecret, existing: true });
        }
      } else {
        // New slide: generate a 128-bit random submitId (fix A)
        const submitId = crypto.randomBytes(16).toString('hex');
        pending.push({ ...slide, submitId, taskId: null, existing: false });
      }
    }

    console.log(`[kie-submit] resume: ${submitted.length} already done, ${pending.length} to process`);

    // --- Phase 2: Submit new tasks (rate-limited, 20 per 10s) ---
    const toWait = [...pending.filter(s => s.existing)]; // already submitted, not done

    for (const slide of pending.filter(s => !s.existing)) {
      await this._throttle();

      const model    = slide.model || opts.model || 'gpt-image-2-6/sunburst-text-to-image';
      const submitId = slide.submitId; // already a 128-bit random hex (fix A)

      // Fix 33: the per-task secret + callback URL only exist on the callback path.
      // A small deck (useCallbacks=false) never sends a callBackUrl, so it needs neither.
      let perTaskSecret = null;
      let callBackUrl   = null;
      if (useCallbacks) {
        ({ perTaskSecret, callBackUrl } = this._makeCallback(submitId));
      }

      // Write registry BEFORE submitting (crash-safe: write first, then submit).
      // Store deckId + slideId as human-readable label fields alongside the random submitId.
      const regRow = {
        submitId,                              // Fix A: 128-bit random hex, not deckId_slideId
        label:        `${slide.deckId}_${slide.slideId}`, // human-readable label for resume scan
        clientSlug:   this.clientSlug,
        deckId:       slide.deckId,
        slideId:      slide.slideId,
        model,
        targetPath:   slide.targetPath,
        perTaskSecret,                         // stays on box in local registry only (null for small decks)
        callBackUrl,                           // null when callbacks are disabled (fix 33)
        submittedAt:  new Date().toISOString(),
        status:       'submitting',
        taskId:       null,
        fallbackPolledAt: null
      };
      this._writeRegistry(submitId, regRow);

      try {
        // SHARED-GATE PARITY: enforce the rule 12 char band + model/reference
        // mode-consistency and append the mandatory English/Latin pin BEFORE the paid
        // createTask. A violation throws here and the slide is marked failed (never
        // submitted ungated). See gateSlidePrompt / prompt_gate.py.
        const gatedPrompt = gateSlidePrompt(slide, model);
        const body = {
          model,
          input: {
            prompt:       gatedPrompt,
            aspect_ratio: slide.aspect_ratio || '16:9',
            resolution:   slide.resolution   || '2K',
            output_format: 'png'
          }
        };
        if (slide.inputImages?.length) {
          body.input.image_input = slide.inputImages;
        }
        if (useCallbacks) {
          body.callBackUrl = regRow.callBackUrl;
        }

        const res      = await this._kiePost(KIE_CREATE_TASK_URL, body);
        const json     = await res.json();

        if (json.code !== 200 || !json.data?.taskId) {
          console.error(`[kie-submit] createTask failed for slide ${slide.slideId}:`, json);
          regRow.status = 'failed-submit';
          this._writeRegistry(submitId, regRow);
          submitted.push({ ...slide, submitId, taskId: null, done: { status: 'failed', resultUrls: [], code: json.code } });
          continue;
        }

        const taskId = json.data.taskId;
        regRow.taskId = taskId;
        regRow.status = 'submitted';
        this._writeRegistry(submitId, regRow);

        // Write taskId -> submitId index
        this._writeIndex(taskId, submitId);

        toWait.push({ ...slide, submitId, taskId, perTaskSecret });
        console.log(`[kie-submit] slide ${slide.slideId} submitted: taskId=${taskId} callback=${!!useCallbacks}`);
      } catch (err) {
        console.error(`[kie-submit] createTask error for slide ${slide.slideId}:`, err.message);
        regRow.status = 'error-submit';
        this._writeRegistry(submitId, regRow);
        submitted.push({ ...slide, submitId, taskId: null, done: { status: 'failed', resultUrls: [], code: 0 } });
      }
    }

    // --- Phase 3: Wait for all tasks in parallel ---
    if (toWait.length === 0) {
      console.log('[kie-submit] no tasks to wait for');
    }

    const waitResults = await Promise.all(toWait.map(async slide => {
      const timeoutMs = opts.timeoutMs || MODEL_TIMEOUTS[slide.model] || MODEL_TIMEOUTS.default;
      const done = await this.poller.waitForTask(
        slide.submitId,
        slide.taskId,
        slide.perTaskSecret,
        { timeoutMs, kieApiKey: this.kieApiKey }
      );

      // Fresh wait: always re-download, because this task just completed and the
      // result URLs are the authoritative bytes for it.
      const { status, localPath } = await this._resolveSlideOutcome(
        done, slide.targetPath, slide.slideId, { alwaysDownload: true });

      // Update registry with the reconciled final status
      const reg = this._readRegistry(slide.submitId) || {};
      reg.status = status;
      reg.fallbackPolledAt = done.fallbackPolledAt || reg.fallbackPolledAt;
      this._writeRegistry(slide.submitId, reg);

      return { slideId: slide.slideId, submitId: slide.submitId, taskId: slide.taskId,
               status, resultUrls: done.resultUrls, localPath, code: done.code };
    }));

    // Merge already-resolved (RESUMED) slides. T0-58: this branch used to assign
    // `localPath: s.targetPath` from the INTENDED path and never re-enter the
    // download path, so a resumed run -- precisely the case where the previous run
    // was interrupted and the file may be absent -- asserted a local path for a
    // file that was not there. Both branches now resolve through the SAME helper:
    // the local path comes from an existence test, and a 'done' marker whose file
    // is missing re-enters the download path before any status is reported.
    const alreadyDone = await Promise.all(submitted.map(async s => {
      const { status, localPath } = await this._resolveSlideOutcome(
        s.done, s.targetPath, s.slideId, { alwaysDownload: false });
      return {
        slideId: s.slideId, submitId: s.submitId, taskId: s.taskId,
        status,
        resultUrls: s.done.resultUrls || [],
        localPath, code: s.done.code
      };
    }));

    const allResults = [...alreadyDone, ...waitResults];

    const failed  = allResults.filter(r => r.status !== 'done').length;
    const success = allResults.filter(r => r.status === 'done').length;
    console.log(`[kie-submit] deck complete: ${success} done, ${failed} failed/timeout`);

    return allResults;
  }

  /**
   * Build one task's callback: a fresh per-task secret and the signed /cb URL (fixes C + D).
   * Shared by submitDeck and the Skill 74 route (prepareCallback), so both mint the same URL shape.
   *   s= HMAC-SHA256(clientSlug:submitId, callbackHmacKey); h= HMAC-SHA256(perTaskSecret, callbackHmacKey).
   * Nothing secret is in the URL. callbackHmacKey is the PER-CLIENT derived key (fix F).
   */
  _makeCallback(submitId) {
    const perTaskSecret = crypto.randomBytes(32).toString('hex');
    const callbackValidator = crypto.createHmac('sha256', this.callbackHmacKey)
      .update(`${this.clientSlug}:${submitId}`).digest('hex');
    const perTaskSecretHmac = crypto.createHmac('sha256', this.callbackHmacKey)
      .update(perTaskSecret).digest('hex');
    const callBackUrl = `${this.kvWorkerUrl}/cb?c=${encodeURIComponent(this.clientSlug)}` +
      `&j=${encodeURIComponent(submitId)}&s=${callbackValidator}&h=${perTaskSecretHmac}`;
    return { perTaskSecret, callBackUrl };
  }

  /**
   * PRODUCTION ROUTE VIA SKILL 74, step 1. Mint the callback for one slide, write the registry row
   * (write-before-submit, crash-safe), and return the URL to hand to
   *   kie_live_adapter.py submit --request req.json --callback-url <callBackUrl> --mode active
   * Requires callbackHmacKey and kvReadToken (callback mode).
   *
   * F21 ITEM 10 -- REUSE THE EXISTING JOB IDENTITY. This used to mint a fresh 128-bit
   * `submitId` on every call, so a retry after a crash, a timeout or an uncertain submit
   * produced a SECOND job identity for the same slide -- a second paid job, with the first
   * one's provider task still running and its evidence no longer addressable from the slide.
   * One logical job (client + deck + slide + model) now has one identity, resolved by
   * scanning the durable registry:
   *
   *   row exists, has a taskId          -> state 'accepted'  (reused; resubmit false)
   *   row exists, no taskId             -> state 'uncertain' (reused; resubmit false) --
   *                                        a taskId:null row is an UNRESOLVED submission, not
   *                                        proof that submitting again is free or safe
   *   row exists for a DIFFERENT model  -> the inputs changed, so this is a different job:
   *                                        the old row is marked 'superseded' and a new
   *                                        identity is minted
   *   no row                            -> state 'new' (resubmit true)
   *
   * `callBackUrl` is returned unchanged for a reused identity: that exact URL carries the
   * `j=` submitId Skill 74 echoes back, so `adoptAdapterTask` can prove the two sides are
   * talking about the same job.
   *
   * @returns {{submitId, callBackUrl, taskId, state, reused, resubmit, model, label}}
   */
  prepareCallback({ deckId, slideId, targetPath, model }) {
    if (!this.callbackHmacKey || !this.kvReadToken) {
      throw new Error('[kie-submit] callbackHmacKey and kvReadToken are required for the Skill 74 route');
    }
    const label = `${deckId}_${slideId}`;
    const existing = this._loadRegistryByLabel()[label] || null;

    if (existing && existing.clientSlug === this.clientSlug) {
      const sameModel = !existing.model || !model || String(existing.model) === String(model);
      if (sameModel && existing.submitId && existing.callBackUrl) {
        return {
          submitId:     existing.submitId,
          callBackUrl:  existing.callBackUrl,
          taskId:       existing.taskId || null,
          state:        existing.taskId ? 'accepted' : 'uncertain',
          reused:       true,
          resubmit:     false,           // the identity is held; reconcile it, never re-mint it
          model:        existing.model || model || null,
          label,
        };
      }
      if (!sameModel) {
        // Different inputs = a different job. Retire the old row by name instead of
        // letting two identities claim one label on the next resume scan.
        existing.status = 'superseded';
        existing.supersededBy = null;
        existing.supersededReason = `model changed ${existing.model || '(none)'} -> ${model}`;
        existing.supersededAt = new Date().toISOString();
        this._writeRegistry(existing.submitId, existing);
      }
    }

    const submitId = crypto.randomBytes(16).toString('hex');
    const { perTaskSecret, callBackUrl } = this._makeCallback(submitId);
    this._writeRegistry(submitId, {
      submitId, label, clientSlug: this.clientSlug, deckId, slideId,
      model: model || null, targetPath, perTaskSecret, callBackUrl,
      submittedAt: new Date().toISOString(), status: 'submitting', taskId: null,
      fallbackPolledAt: null, via: 'skill-74'
    });
    return { submitId, callBackUrl, taskId: null, state: 'new', reused: false,
             resubmit: true, model: model || null, label };
  }

  /**
   * PRODUCTION ROUTE VIA SKILL 74, step 2. Accept Skill 74's normalized submit result and wait for it.
   * Input: the JSON Skill 74 printed ({task_id, model_id, state, data.callback_url}) or the flat
   * {task_id, model_id, callback_url}. The callback URL must be one prepareCallback minted on this box
   * (its j= submitId must have a registry row whose stored URL matches exactly), so a foreign or
   * tampered result is refused rather than polled. A skipped or failed submit (no task_id) is returned
   * as failed with no wait. Reconciles through the same download/QC rule as submitDeck.
   * @returns {Promise<{slideId, submitId, taskId, status, resultUrls, localPath, code}>}
   */
  async adoptAdapterTask(adapterResult, opts = {}) {
    const t = normalizeAdapterTask(adapterResult);
    let submitId = null;
    try { submitId = new URL(t.callbackUrl).searchParams.get('j'); } catch (_) { /* bad URL handled below */ }
    const reg = submitId ? this._readRegistry(submitId) : null;
    if (!reg || reg.callBackUrl !== t.callbackUrl || reg.clientSlug !== this.clientSlug) {
      throw new Error('[kie-submit] adapter result callback_url does not match a prepared callback on this box; refusing');
    }

    // F21 ITEM 10 -- THE JOB IDENTITY MUST BE IDENTICAL ACROSS THE CALLBACK.
    // `submitId` is the local identity (the callback URL's j=); the registry row is the
    // evidence of it; `t.taskId` is what Skill 74 says the provider issued. A result that
    // would REBIND an already-recorded task is a different job answering for this one --
    // exactly how an older attempt, or a second submit, overwrites the current artifact.
    const recordedTaskId = reg.taskId || null;
    if (recordedTaskId && t.taskId && String(t.taskId) !== String(recordedTaskId)) {
      throw new Error(
        `[kie-submit] adapter task_id ${t.taskId} is not the job identity recorded for ` +
        `submitId ${submitId} (recorded ${recordedTaskId}); refusing to rebind a paid job`);
    }
    if (recordedTaskId && !t.taskId) {
      // A submit that came back with no task id for a job that already has one is an
      // unresolved answer, not a failed job: keep the recorded identity and say so.
      reg.status = reg.status === 'done' ? reg.status : 'uncertain';
      reg.uncertainReason = 'adapter returned no task_id for a job that already had one';
      reg.uncertainAt = new Date().toISOString();
      this._writeRegistry(submitId, reg);
      return { slideId: reg.slideId, submitId, taskId: recordedTaskId, status: 'failed',
               resultUrls: [], localPath: null, code: 'identity-missing' };
    }

    const fail = (code) => ({ slideId: reg.slideId, submitId, taskId: t.taskId || recordedTaskId,
                              status: 'failed', resultUrls: [], localPath: null, code });
    if (!t.taskId || t.state === 'skipped' || t.state === 'fail') {
      reg.status = 'failed-submit';
      this._writeRegistry(submitId, reg);
      return fail(0);
    }
    reg.taskId = t.taskId;
    reg.model = t.modelId || reg.model;
    reg.status = 'submitted';
    this._writeRegistry(submitId, reg);
    this._writeIndex(t.taskId, submitId);
    if (!this.poller) {
      this.poller = new KieKvPoller({ clientSlug: this.clientSlug, kvWorkerUrl: this.kvWorkerUrl,
        layout: this.layout, kvReadToken: this.kvReadToken, callbacksEnabled: true });
    }
    const timeoutMs = opts.timeoutMs || MODEL_TIMEOUTS[reg.model] || MODEL_TIMEOUTS.default;
    const done = await this.poller.waitForTask(submitId, t.taskId, reg.perTaskSecret,
      { timeoutMs, kieApiKey: this.kieApiKey });
    const { status, localPath } = await this._resolveSlideOutcome(done, reg.targetPath, reg.slideId, { alwaysDownload: true });
    reg.status = status;
    reg.fallbackPolledAt = done.fallbackPolledAt || reg.fallbackPolledAt;
    this._writeRegistry(submitId, reg);
    return { slideId: reg.slideId, submitId, taskId: t.taskId, status, resultUrls: done.resultUrls, localPath, code: done.code };
  }

  /**
   * THE SINGLE "is this slide really done?" RULE (fix 35 + ONB-46-001).
   *
   * 'done' means a real rendered file on disk. A status of 'done' with no downloadable
   * file -- download failed, or a provider "success" that yielded zero allowlisted URLs,
   * including a marker written by a pre-ONB-46-001 poller and still durable on this box --
   * is a FAILURE. Both the fresh-wait path and the resume/already-resolved path reconcile
   * through here, so the two branches of this one rule cannot diverge.
   *
   * @returns {'done'|'failed'|string} the reconciled status (never silently upgraded)
   */
  _reconcileDoneStatus(status, localPath, slideId) {
    if (status === 'done' && !(localPath && fs.existsSync(localPath))) {
      console.warn(`[kie-submit] slide ${slideId}: status 'done' but no file on disk -- marking failed`);
      return 'failed';
    }
    return status;
  }

  /**
   * THE SINGLE "what actually happened to this slide?" RULE (T0-58).
   *
   * Wraps _reconcileDoneStatus with the two things the resume path used to skip:
   *
   *   1. RECOVERY. A 'done' marker carrying result URLs whose file is not on disk
   *      re-enters the DOWNLOAD path instead of being reported complete. A resumed
   *      run is exactly the case where the file may be absent -- the previous run
   *      was interrupted -- and it was the branch that skipped the check.
   *   2. HONEST PATH. localPath is derived from an EXISTENCE TEST, never asserted
   *      from the intended target path. A slide that produced no file reports
   *      localPath: null, so no consumer can read an intent as an artifact.
   *
   * `alwaysDownload` distinguishes the two callers without changing either one's
   * meaning: the fresh-wait path just completed a paid task and re-downloads
   * unconditionally (unchanged behaviour); the resume path downloads only what is
   * missing, so a complete deck costs no extra fetches.
   *
   * A 'done' marker with NO result URLs has nothing to recover from -- that is the
   * pre-ONB-46-001 durable-marker case -- and reconciles to 'failed'.
   *
   * @returns {Promise<{status: string, localPath: string|null}>}
   */
  async _resolveSlideOutcome(done, targetPath, slideId, opts = {}) {
    const marker = done || {};
    const urls   = marker.resultUrls || [];
    let status   = marker.status;
    let localPath = targetPath || null;

    const alreadyOnDisk = !!(targetPath && fs.existsSync(targetPath));
    const needsFetch = status === 'done' && urls.length > 0 && !!targetPath
      && (opts.alwaysDownload === true || !alreadyOnDisk);

    if (needsFetch) {
      if (!alreadyOnDisk && opts.alwaysDownload !== true) {
        console.warn(`[kie-submit] slide ${slideId}: resumed marker says 'done' but ` +
                     `${targetPath} is absent -- re-entering the download path`);
      }
      localPath = await this._downloadFirst(urls, targetPath);
    }

    status = this._reconcileDoneStatus(status, localPath, slideId);

    // Never hand back a path to a file that is not there.
    if (!(localPath && fs.existsSync(localPath))) localPath = null;

    return { status, localPath };
  }

  // --- Rate limiter (token bucket, 20 per 10s) ---
  async _throttle() {
    const now     = Date.now();
    const elapsed = now - this._bucket.lastRefill;
    if (elapsed >= RATE_LIMIT_WINDOW) {
      this._bucket.tokens    = RATE_LIMIT_MAX;
      this._bucket.lastRefill = now;
    }
    if (this._bucket.tokens > 0) {
      this._bucket.tokens--;
      return;
    }
    // Wait for the remainder of the window then retry
    const wait = RATE_LIMIT_WINDOW - elapsed + 50;
    console.log(`[kie-submit] rate limit reached; waiting ${wait}ms`);
    await new Promise(res => setTimeout(res, wait));
    this._bucket.tokens    = RATE_LIMIT_MAX - 1;
    this._bucket.lastRefill = Date.now();
  }

  // --- Kie API POST helper ---
  async _kiePost(url, body) {
    return fetch(url, {
      method:  'POST',
      headers: {
        'Authorization': `Bearer ${this.kieApiKey}`,
        'Content-Type':  'application/json'
      },
      body: JSON.stringify(body),
      redirect: 'error'
    });
  }

  // --- Download first valid result URL to targetPath ---
  async _downloadFirst(urls, targetPath) {
    for (const url of urls) {
      try {
        const res = await fetch(url);
        if (!res.ok) continue;
        const buf = Buffer.from(await res.arrayBuffer());
        if (buf.length === 0) continue; // an empty 200 body is not a saved output
        fs.mkdirSync(path.dirname(targetPath), { recursive: true });
        fs.writeFileSync(targetPath, buf);
        console.log(`[kie-submit] downloaded to ${targetPath}`);
        return targetPath;
      } catch (err) {
        console.warn(`[kie-submit] download failed for ${url}:`, err.message);
      }
    }
    return targetPath; // return path even if download failed; caller checks file existence
  }

  // --- Registry helpers ---

  /**
   * Scan the registry directory and build an index keyed by human-readable label
   * (deckId_slideId). Used for crash-safe resume now that submitId is random (fix A).
   * Returns: { [label]: registryRow, ... }
   *
   * Fix 37(i): a crash BETWEEN the createTask POST and its response can leave two rows
   * for one label -- an orphan with taskId=null (looks un-submitted) and, if Kie did
   * accept it, a paid task with no local taskId. Choosing the orphan would RE-SUBMIT and
   * pay twice. So per label we pick the winner deterministically: prefer the row that
   * already has a taskId; among ties (or all-null) prefer the newest submittedAt. Every
   * other row for that label is marked status 'superseded' on disk so it is never
   * re-submitted and the double-charge is contained.
   */
  _loadRegistryByLabel() {
    const groups = {}; // label -> [{ row, file }]
    let files;
    try {
      files = fs.readdirSync(this.registryDir);
    } catch (_) {
      return {};
    }
    for (const f of files) {
      if (!f.endsWith('.json')) continue;
      try {
        const row = JSON.parse(fs.readFileSync(path.join(this.registryDir, f), 'utf8'));
        // Support both new-style (row.label) and legacy (deckId_slideId filename-based) rows
        const label = row.label || (row.deckId && row.slideId ? `${row.deckId}_${row.slideId}` : null);
        if (!label) continue;
        (groups[label] ||= []).push({ row, file: f });
      } catch (_) {
        // Corrupt or partial file; skip
      }
    }

    const result = {};
    for (const [label, entries] of Object.entries(groups)) {
      // Deterministic winner: taskId present beats taskId absent; then newest submittedAt.
      const ranked = entries.slice().sort((a, b) => {
        const at = a.row.taskId ? 1 : 0;
        const bt = b.row.taskId ? 1 : 0;
        if (at !== bt) return bt - at;                       // taskId-present first
        const as = Date.parse(a.row.submittedAt || '') || 0;
        const bs = Date.parse(b.row.submittedAt || '') || 0;
        return bs - as;                                      // newest submittedAt first
      });
      const winner = ranked[0];
      result[label] = winner.row;

      // Mark every non-winning duplicate as superseded so it is never re-submitted (fix 37i).
      for (const loser of ranked.slice(1)) {
        if (loser.row.status === 'superseded') continue;
        loser.row.status = 'superseded';
        loser.row.supersededBy = winner.row.submitId || null;
        try {
          const p = path.join(this.registryDir, loser.file);
          const tmp = `${p}.${process.pid}.${crypto.randomBytes(4).toString('hex')}.tmp`;
          fs.writeFileSync(tmp, JSON.stringify(loser.row, null, 2));
          fs.renameSync(tmp, p);
          console.warn(`[kie-submit] resume: superseded duplicate registry row ${loser.file} for label ${label}`);
        } catch (_) { /* best-effort; skip on write failure */ }
      }
    }
    return result;
  }

  _readRegistry(submitId) {
    const p = path.join(this.registryDir, `${submitId}.json`);
    try { return JSON.parse(fs.readFileSync(p, 'utf8')); } catch (_) { return null; }
  }

  _writeRegistry(submitId, data) {
    // Atomic replace (temp + rename): a concurrent reader -- a resume scan, another
    // slide's waiter -- must never see a half-written registry row, and a crash
    // between submit and status update must not leave a truncated one.
    const p = path.join(this.registryDir, `${submitId}.json`);
    const tmp = `${p}.${process.pid}.${crypto.randomBytes(4).toString('hex')}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(data, null, 2));
    fs.renameSync(tmp, p);
  }

  _writeIndex(taskId, submitId) {
    const p = path.join(this.indexDir, `${taskId}.json`);
    const tmp = `${p}.${process.pid}.${crypto.randomBytes(4).toString('hex')}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify({ taskId, submitId }));
    fs.renameSync(tmp, p);
  }

  _readDoneMarker(taskId) {
    const p = path.join(this.doneDir, `${taskId}.json`);
    try { return JSON.parse(fs.readFileSync(p, 'utf8')); } catch (_) { return null; }
  }
}

module.exports = { KieSlideSubmitter, normalizeAdapterTask, gateSlidePrompt };

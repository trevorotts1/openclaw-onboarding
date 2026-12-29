---
name: cinematic-web-funnel-engine
description: Builds conversion-focused cinematic websites, landing pages, squeeze pages, sales pages, and multi-step funnels with complete copy, AI-generated scroll-controlled scenes, frame-matched video transitions, responsive Next.js delivery, Vercel deployment, and GoHighLevel/Convert and Flow integrations. Use when a client asks for an animated website, immersive landing page, cinematic funnel, scroll-story page, premium interactive web experience, or a funnel that combines conversion content with AI-generated motion.
version: v2.1.16
---

# Cinematic and Web Funnel Engine (Skill 62)

A governed production engine that turns the open-sourced "Scroll World" scroll-cinematic
website technique into a productized, client-facing capability: intake, content-methodology
delegation, bounded paid media generation on the client's own Kie.ai key, deterministic
phase gates, real-browser QC, Vercel deployment, and GoHighLevel (Convert and Flow)
conversion integration. Not a demo and not a video-background generator — a complete,
conversion-capable website/funnel builder whose visual story happens to be AI-generated and
scroll-controlled.

> The full binding contract lives in `MASTERDOC.md` and the source specification
> `CINEMATIC-AND-WEB-FUNNEL-ENGINE-SPEC.md` in the engine authoring-docs package.
> Where this file and the spec differ, the spec wins.

## Build status (this unit)

This is the **skeleton unit**: skill identity, machine-readable phase manifest, and the
fail-closed front door + orchestrator shell exist and are fully functional. The phase
gate scripts (provers), provider adapters, schemas, Next.js template, and tests are
separate, later build units (see `CWFE-MANIFEST.json` → `build_status` and the cinematic
checklist). Running the front door today correctly and honestly refuses to certify any
run, because no phase gate scripts exist yet — that is fail-closed behavior working as
designed, not a bug.

## What this skill owns / produces

- `MASTERDOC.md` — canonical architecture reference (ADRs, phase spine, gates, scope).
- `CWFE-MANIFEST.json` — the P0-P16 phase spine (`produces_artifact`, `gate`, `py_symbol`)
  and the `AF-CWFE-*` autofail codes (trigger / enforced_by / py_symbol), mirroring the
  `AF-FUN-*` pattern in `49-signature-funnel/FUNNEL-MANIFEST.json`.
- `cinematic-web-funnel-entry.sh` — the canonical fail-closed front door (ADR-6). Nothing
  may drive the orchestrator, call a provider, touch GHL, or mint a certificate except
  through this shell.
- `run_cinematic_web_funnel.py` — the no-skip, manifest-driven orchestrator state machine.
  Refuses to run without a valid front-door nonce (`AF-CWFE-FRONT-DOOR`); emits a signed
  `PROCESS-CERTIFICATE.json` only when every phase gate in the manifest passes.
- `INSTALL.md` — install/update contract for the onboarding installer.
- `INSTRUCTIONS.md` — operator/agent runbook for driving a project through the engine.
- `QC.md` — the engine-build QC contract (separate from generated-website QC).
- `CHANGELOG.md` — version history, starting at `1.0.0`.

## Ownership (binding, wired in a later unit)

**Primary department:** Web Development. **Primary role:** resolves to the best existing
live role after a role-library census (`funnel-builder-specialist` preferred, verified live
on Skill 49). **Supporting departments:** Marketing, Video, Graphics, CRM. This skill does
not duplicate the Signature Funnel (Skill 49) or Sales-Page-Assets (Skill 56) sacred copy
systems — it consumes their locked content manifests (ADR-10). The
`23-ai-workforce-blueprint/skill-department-map.json` entry, role-guide stamping, and the
`06-ghl-install-pages/funnel-engines/registry.json` third-engine registration are a later
work unit, not this skeleton.

## Delegation seams (never forked here)

- Image/video generation → Kie.ai on the client's own `KIE_API_KEY`, through Skill 74
  (`74-kie-live-adapter`, the one fleet KIE transport). `providers/kie.py` is not a Kie
  client any more: it calls Skill 74 per call in `active` mode for validate, prompt-budget,
  upload, createTask, wait, save and price, and keeps only this skill's policy (model
  registry, tiers, the Veo 3.1 Lite wire shape, the retired-model refusal). Each run logs
  `path=skill74`; if Skill 74 is not installed the call refuses with a clear error
  (`path=missing`) — Skill 62 keeps no Kie client of its own. Models and prices are read
  from Skill 74's one list (`74-kie-live-adapter/references/kie-model-registry.json`);
  `providers/model-registry.json` keeps only Skill 62's tiers and fallback pins.
  Prompts: owner rule 12 applies (95 to 100 percent of the model maximum, never under 80 percent, a HARD REJECT below the floor via Skill 74 prompt-budget); the generators build their prompts from the templates plus `providers/prompt_depth.py` direction so real runs meet it; the length is carried by each scene's own `production_direction` (written by the planner), not by house rules. Video: every tier uses Veo 3.1 Lite
  (`kie-veo3-lite`: createTask model `veo-3-1`, input model `veo3_lite`; 4, 6 or 8 s; 16:9 or 9:16;
  first/last frame pinning). Price authority is the live catalog
  (`python3 74-kie-live-adapter/scripts/kie_live_adapter.py price --model veo-3-1`); the registry holds
  dated fallback constants only. Retired model ids are refused and nothing is sent.
- GHL media/build/workflows → `06-ghl-install-pages` / `44-convert-and-flow-operator`
  (Skill 6 is the one GHL delivery rail).
- Vercel deployment → `08-vercel-setup`.
- GitHub → `10-github-setup`.
- Signature Funnel copy → `49-signature-funnel`. Direct-response copy → `56-sales-page-assets`.

## Client sovereignty

Client-owned credentials only. Never Anthropic model IDs in client runtime paths. No
secret values in code, logs, receipts, or artifacts — presence recorded by name only.

# Integration policy

## Trust states for the vendor package and for any discovered model

| State | Meaning | What is allowed |
|---|---|---|
| PINNED | An operator or department pinned this model (for example the fleet image pin). | Used exactly as pinned. The adapter passes it through and never overrides it. |
| APPROVED | Reviewed by a human; fingerprint recorded in vendor-approval.json. | Probe compares against it. |
| DISCOVERED | Seen in the live catalog, not reviewed. | Listed by `discover`. Never auto-routed. A human or a department manifest must choose it. |
| BLOCKED | A human refused it. | Never used. |
| UNKNOWN-DRIFT | The live catalog, a schema, or the vendor package changed since the last receipt or approval. | Treated as unreviewed. Static skills 66, 67, 68 keep working; the drift receipt is the work item. |

A model or schema moves from DISCOVERED or UNKNOWN-DRIFT to a decision only through a person. The adapter records, it does not decide.

## Ownership boundaries

- Skills 66, 67, 68 own model choice, prompt rules and visual QC. Skill 74 owns mechanics: discover, validate, upload, submit, poll, save.
- Skill 07 owns the account and credential setup. Skill 46 owns callback relay.
- The caller owns fallback. The adapter never picks a different model.
- AGENTS.md fleet pins are not edited by this skill.
- The Presentations department keeps its own canonical render path. Skill 74 is never placed in or imported from a deck run directory.
- KIE is not registered in provider_adapters.py (chat only).
- The vendor package (kie-models, kie-chat-agents) is instruction text. It is never a runtime dependency and never installed on client boxes. Only vendor_skill_probe.sh installs it, into a throwaway HOME, on a probe box.
- KIE as a chat provider for coding agents (`kie-chat-agents`, `ANTHROPIC_BASE_URL=https://api.kie.ai/anthropic`) is out of scope. Skill 74 never writes settings files (proved by tests/test_no_chat_agent_mutation.py). This skill stays the one paid door for KIE media calls; chat billing is not this skill's business.

## Catalog availability and retirement rule (K2)

A model's `availability` in the live catalog is `listed` (in the latest good read), `unconfirmed_absent` (missing from one good read; still kept and still listed by `discover`), or `retired` (missing from more than one good read). A failed read, HTTP/body 429, 5xx, a missing or unsynced schema (`openapi: null`), an empty list, a short list (under 4/5 of the last good count when that count is 5 or more) or a broken list (non-list, malformed rows, duplicate ids; error code `broken_list`) **never** means a model is retired: those keep the last good saved copy with its age. Removal is confirmed only by `RETIRE_AFTER_GOOD_READS = 2` consecutive good reads; a model that reappears in a good read is listed again. Never treat the saved copy as live availability: `catalog` reports `source` (`live`, `cache`, `last-good`) and `stale`.

## Price authority and staleness (K3)

Skill 74 `price` / `quote` / `preflight` is the one price authority. An exact request (quality, length/seconds, size, quantity, input/output length, characters, tokens, audio, video input) gets the highest safe cost from the model's catalog price text, else a refusal. Unknown unit or tier, missing price, an incomplete request, or a saved copy older than its age limit (catalog 6 h TTL; registry 30 days) is **no paid request**: the command fails with a plain reason and preflight stops before reading the balance. Never guess a price, never fall back to a default price, never treat a USD-only or per-megapixel text as a credit price. The 1.30x preflight, the per-task/per-run caps and the spend ledger (Skill 75) are unchanged; the reference per-picture estimate for the GPT Image default (X-97/N43) is unchanged.

## Request checks and missing spec (K4)

Request validation reads only the K2 catalog record of the chosen model (`record_input_schema`), whose spec is KIE's live schema (cached by `schema`, else the registry row): required inputs, allowed values, type (including `format: uri` as a URL), range, length, nested objects, oneOf branches and `additionalProperties: false` exactly as the spec states them. Validation runs before any paid request and refuses with a plain reason and no request when a check fails.

The adapter never invents a field or a rule. A model with no readable live spec (and no spec in its registry row) fails `schema_not_synced` naming the missing spec; a field the spec gives no rule for, a payload field not declared on an open object, or a length stated only in a field description is named in `data.spec_gaps` and `warnings` and accepted without a rule (a described length is not turned into a hard `maxLength`; prompt-budget owns it). Proven overrides stay in their own layer: an owner-declared prompt cap outranks the live `maxLength` at the paid boundary (`_prompt_gate`), the owner band and ceiling-only rules are unchanged, and word-for-word verbatim fields have no floor and are never rewritten. Special endpoints stay special: the catalog's `endpoint.path` and `envelope` decide the body shape and route (`sync` bodies carry `model` inside), never forced onto `createTask`.

## Rollout

Ship in shadow. An operator may set active on one box after live_smoke.sh passes. Fleet-wide active is a separate decision.

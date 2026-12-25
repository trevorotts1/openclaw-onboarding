# Ad to Text private guide library

This library prepares the 11 interview clips and the two alternative destination clips from the same revision-2 scripts as Command Center. The book clip uses `destination`, qualification uses `qualify`, and both sales goals use `sale`. The page already includes all 13 written guides.

## Offline package construction

- `guide_pipeline.py text-pack OUTPUT` writes all thirteen exact UTF-8 transcripts and a versioned text-only manifest to a new directory. The app can render the same words from its embedded copy.
- `guide_pipeline.py prepare CLIP APPROVAL MAPPING SOURCE OUTPUT` prepares a private, portable HappyWan request envelope and an input-derived job key. Keep the output restricted because it contains reference URLs. The outer envelope contains `jobKey` and `request`. Supply the inner request to the approved adapter.
- `guide_pipeline.py assemble MEDIA REVIEW_RECORD OUTPUT` assembles all thirteen approved clips into a new versioned directory. Each has a measured WebVTT, transcript, MP4, poster and manifest record.
- `guide_pipeline.py asset LIBRARY CLIP EXTENSION` resolves one approved asset after checking its metadata, approved script revision, size and digest. In a private media route, use equivalent validation before returning bytes. Authorize the user before lookup and rely on an immutable, permission-controlled media root. Serve `guideBase` only for an approved prepared version. Keep user-facing text available if the library, a clip or its permission is unavailable. Standard content types are `video/mp4`, `image/jpeg`, `text/vtt; charset=utf-8` and `text/plain; charset=utf-8`.

All arguments that name files belong in approved private storage. During engineering, source `portable.sh` and keep files under the portable root.

## Protected guide staging

Verify the intended media account independently using the approved business and a fresh location read. Keep the exact `locationId` and `locationName` as the only two fields in an owner-only JSON file in a private directory. Set `ATS_GUIDE_EXPECTED_ACCOUNT_FILE` to its absolute path under the private portable root. Keep it separate from the input account file and media receipt. The staging script requires all three records to agree.

Set `MEDIA` to the private production directory and `GUIDES` to the installed guides directory. Use a new output directory for each assembly. Run the following commands after sourcing `portable.sh` and setting the private paths.

```sh
python3 -B "$GUIDES/check_stage_pre_release_offline.py"
python3 -B "$GUIDES/stage_pre_release.py" "$MEDIA" "$ACCOUNT_FILE" "$MEDIA/pre-release"
```

## Reviewing the 480p pre-release

The private assembly is at `$MEDIA/pre-release`. Set `ATS_GUIDE_MEDIA_ROOT` to the absolute private media root under the portable project if it is not `private/guide-media`. It contains the 13 uploaded-video originals, matching posters, draft English WebVTT and exact r2 transcripts. `pre-release.json` ties the copied assets to the protected Convert and Flow Go High Level receipt and the saved provider jobs. `review.json` carries each reconciled task ID and the recorded presenter revision. Its independent-review fields and distribution authority await the reviewer and owner. The assembly has a pre-release schema and cannot pass the approved-manifest reader.

In the final QC phase, open `$MEDIA/pre-release/review.html` locally. The page plays the staged MP4 with its poster and English cues and displays the exact transcript. The independent reviewer can seek by cue, correct cue times, record evidence and explicitly approve each guide or request changes. Save the review JSON to the private portable directory. Resume the saved JSON from the same pre-release to continue later. The owner’s separate distribution authorization reference is required before approved assembly. The generation authorization in `pre-release.json` describes prior production.

The candidate Ed25519 signing keypair is in the owner-only `$MEDIA/signing` directory. The public fingerprint record is `public-fingerprint.txt` and describes the SHA-256 of the DER SubjectPublicKeyInfo. The release owner must confirm the fingerprint independently and pin `public.pem` before authorized signing. Keep `private.pem` on protected offline storage.

From the portable root, with `portable.sh` sourced, the existing assembly and publisher can take the same video bytes all the way through to registration. Set `ATS_CENTRAL_ROOT` to the absolute path of the paired central app inside the portable project if it is not at `worktrees/cc/central`. Apply the database schema and grants in that app’s `docs/media.md` before registration. `$REVIEWED` is the completed private review record, `$LIBRARY` a new private directory, `$SIGNING_KEY` the approved owner-only Ed25519 key file, and `$SIGNING_RECEIPT` a new private file. Supply the independently recorded `ATS_MEDIA_MANIFEST_SHA256` and `ATS_MEDIA_PUBLIC_KEY` to the signing and registration commands. The review step must record the exact hash of the resulting approved `manifest.json`. The assembler requires the saved pre-release hash, independent reviewer, recorded decisions, original task IDs, and exact cut and poster hashes. The approved manifest binds the staged inventory by digest. Keep the original Convert and Flow Go High Level receipt byte-for-byte, including its folder, key ID and file references.

```sh
. ./portable.sh
python3 -B "$GUIDES/guide_pipeline.py" assemble "$MEDIA/pre-release" "$REVIEWED" "$LIBRARY"
python3 -B "$GUIDES/guide_ghl_release.py" sign "$LIBRARY" "$SIGNING_RECEIPT" "$SIGNING_KEY"
```

After the separate registration decision, set `ATS_GHL_MEDIA_LOCATION_ID` to the verified media library location and use the provisioning `DATABASE_URL` with the optional `ATS_DATABASE_CA`. The registration command reads the existing protected receipt and owner-only media key directly and passes both signing pins from the receipt to the publisher. It updates the private PostgreSQL catalog and stores the approved sidecars in the same transaction. The encrypted objects already exist in Convert and Flow Go High Level.

```sh
python3 -B "$GUIDES/guide_ghl_release.py" register "$LIBRARY" "$SIGNING_RECEIPT" \
  "$MEDIA/ghl/protected.json" "$MEDIA/ghl/media.key"
```

For the dedicated Neon pilot, the owner URL may instead stay in the private file used for database setup. Use the independently confirmed direct host and database from that setup. This command uses the central client’s verified TLS configuration. It writes the four deployment pins only after a successful registration. Choose a new path for the pin file on each attempt. Keep all inputs and outputs under the private portable directory.

```sh
python3 -B "$GUIDES/guide_ghl_release.py" register "$LIBRARY" "$SIGNING_RECEIPT" \
  "$MEDIA/ghl/protected.json" "$MEDIA/ghl/media.key" \
  --neon-owner-file "$PRIVATE_ADMIN_URL_FILE" --direct-host "$EXPECTED_DIRECT_HOST" \
  --database "$EXPECTED_DATABASE" --pins-file "$MEDIA/signing/registered-pins.json"
```

The pins file contains only `ATS_MEDIA_MANIFEST_SHA256`, `ATS_MEDIA_PUBLIC_KEY`, `ATS_MEDIA_INDEX_SHA256` and `ATS_MEDIA_SIGNATURE`. Keep the provisioning login, signing key and Convert and Flow Go High Level receipt off Vercel. Only the restricted database login goes to the preview. The installation’s `guideSha256` must equal the saved manifest pin.

An exact retry reuses the catalog entry. Apply the signed pins and media configuration to the authorized runtime during the separate deployment phase. The app continues to offer the exact written scripts when the video release is unavailable.

## Owner-side readiness and registration handoff

The independent reviewer opens the rendered `review.html` locally and records an explicit decision for each of the 13 clips (all six checks, an evidence reference, cue timing and the reviewer reference). The page never sets a check or a decision by itself, never defaults the owner distribution authorization reference, clears an approval when its evidence is edited, and exports the completed record as JSON. Save it to a new path in the private portable directory; do not edit the staged `review.json` in place. `render_review.py` refuses to render unless the staged pre-release, 39 media files, captions, transcripts and the pending review baseline validate.

Before every handoff step, run the read-only owner readiness helper. It validates evidence but never creates a review decision, an approval, a distribution reference or a signature:

```sh
python3 -B "$GUIDES/guide_readiness.py" "$MEDIA/pre-release" \
  --review "$REVIEWED" --library "$LIBRARY" \
  --signing-receipt "$SIGNING_RECEIPT" \
  --public-key-file "$MEDIA/signing/public.pem" \
  --fingerprint-file "$MEDIA/signing/public-fingerprint.txt" \
  --protected-receipt "$MEDIA/ghl/protected.json" \
  --media-key-file "$MEDIA/ghl/media.key" \
  --pins-file "$MEDIA/signing/registered-pins.json"
```

Omit the optional paths that do not exist yet. The JSON report has a `state` (`awaiting-review`, `changes-requested`, `awaiting-owner-authorization`, `ready-to-assemble`, `ready-to-sign`, `ready-to-register`, `registered` or `blocked`), per-check results, clip counts, the outstanding human decisions and the exact next operator command. Exit code 0 means no supplied evidence failed validation (a human decision may still be outstanding); exit code 1 means the evidence is blocked. The helper never prints a media key, protected URL, provider task ID or reviewer name. `--report FILE` saves the report to a new private file; `--handoff FILE` writes an `ats.guide-registration-handoff.v1` file once the signature has been verified (digests, counts and private path references only). `registered` is reported only after the protected upload receipt validated and the media location matched (`locationIdMatched: true`); pins alone leave the state at `ready-to-register` with the outstanding item. Whenever `--protected-receipt` is supplied, the verified media location (`--location-id` or `ATS_GHL_MEDIA_LOCATION_ID`) and the owner-only `--media-key-file` are both mandatory for the receipt location and key-ID binding checks. Omitting either makes the check fail closed: state `blocked`, exit 1, with the failed `protected-receipt` detail; it is not reported as `ready-to-register`.

The completed review record must be a fresh decision over this pre-release: `state: approved`, `reviewerRef` (the independent reviewer or review-evidence identifier), the owner's separate `authorizationRef`, `preReleaseSha256` and all thirteen clip entries with `state: approved`, the six `checks: true`, `reviewRef`, `decidedAt`, reconciled `taskId`, duration, script/media digests and measured `cues`. `guide_pipeline.py assemble` now also verifies that the pending baseline inside the pre-release was not altered and that each review entry still matches its staged cut; a `changes-requested` or `rejected` decision refuses assembly rather than being treated as approval. `reviewerRef` and `authorizationRef` must be real references: values such as `pending`, `todo`, `tbd`, `none`, `n/a`, `null` or `unset` are refused (case-insensitive, trimmed), and the review page refuses a placeholder reviewer reference on export.

Once the signed receipt exists, the same evidence can be confirmed with the non-mutating central verifier (no database connection, no upload, no configuration change):

```sh
python3 -B "$GUIDES/guide_ghl_release.py" verify "$LIBRARY" "$SIGNING_RECEIPT" \
  "$MEDIA/ghl/protected.json" "$MEDIA/ghl/media.key"
```

Set `ATS_MEDIA_MANIFEST_SHA256` and `ATS_MEDIA_PUBLIC_KEY` as for `sign`, and the verified `ATS_GHL_MEDIA_LOCATION_ID` as for `register`; the signing receipt supplies the other two pins. `verify` does not use a database URL. It calls `publish-media.ts verify`, which reconstructs and checks the signed index, checks every existing protected upload digest and the key-ID binding, then prints a redacted `ats.guide-verify.v1` JSON summary. Nothing is uploaded and no upload credential is required: the same 13 encrypted guides already in the library owner's Convert and Flow Go High Level location are reused. Re-signing a new manifest (for example after a corrected review reference) does not require uploading them again while the `mp4`, `jpg`, `vtt` and `txt` bytes are unchanged. The registration command repeats these checks inside its database transaction.

## HappyWan production handoff

Use Skill 67 for creative policy and Skill 74 for approved provider discovery and execution. The offline mapping pins `happywan/video` and the reference branch. The mapping record contains `profile: ad-to-text.guide.happywan.v1`, `model: happywan/video`, `mode: reference`, `schemaDigest`, `promptField`, `imageArrayField`, optional `audioArrayField`, and the pinned vendor-supported `settings` object. Populate this record from the approved schema. Include the actual resolution, duration, and aspect ratio settings the provider accepts. The approval record pins `model`, `referenceMode: single-presenter`, `clipId`, `scriptSha256`, `language`, `presenterRevision`, `authorizationRef`, `sourceApprovalRef`, `renderSettingsDigest`, `plannedSeconds` and `maxCredits`. Voice use also requires `voiceAuthorizationRef` and `voiceRevision`. The source record carries the approved `imageUrl` and optional `audioUrl`. The packet's event photo is a layout reference.

Keep Skill 74 in shadow for development. After the final phase and separate production authorization, use Skill 74 to validate exact model/schema compatibility and estimate maximum credits. The authorized operator records the owner-approved library cap and reserves an intent with `task_ledger.py LEDGER reserve JOB_KEY LIBRARY AUTHORIZATION CREDITS CAP` immediately before submitting a new, approved task. Only an intent returning `authorizedToSubmit: true` is eligible for its initial submission. Record the adapter response with `task_ledger.py LEDGER receipt JOB_KEY RESPONSE`, then use the persisted task ID for polling and immediate result recovery. When the initial result is uncertain and the ID is missing, reconcile with operator/provider records before any further spend. A reserved key is deliberately ineligible for a second submission. An adapter receipt records status and provider ID only. Use locally pinned copies of results and never publish expiring provider URLs.

## Independent review input

The review file contains `version`, `language`, `presenterRevision`, `authorizationRef`, and a `clips` mapping by script ID. Each approved clip entry contains `state: approved`, `model: happywan/video`, matching `authorizationRef`, `reviewRef`, `taskId`, `scriptSha256`, `durationMs`, `mediaSha256` with `mp4` and `jpg`, and measured `cues` containing `startMs`, `endMs`, and `text`. The `checks` object records true for `identity`, `spokenMeaning`, `timing`, `framing`, `captions`, and `rights` after independent media review. Captions use the exact words of the approved script with measured timing. Post-roll and natural pauses are permitted. Keep the full review and generation records private. The approved distribution manifest carries only the metadata needed to resolve verified files.

## Pending inputs

Production requires an approved single-presenter reference, explicit voice rights if used, the pinned provider reference schema and pricing, an authorized account and budget, the finished recordings, measured caption cues, independent review receipts, and controlled guide hosting. No MP4, poster, measured caption file or completed production manifest is present in this source directory. No generation or validation was run during authoring.

## Authorized production runner

The separate operator command is `python3 -B guides/produce.py CLIP PRIVATE_PACKET`. Keep it disabled during construction. The app and campaign worker never trigger it. Each invocation handles one per-library task. Set AD_TO_TEXT_GUIDE_ACTIVE to 1 only under separate production authority after the provider path is approved. Use a dedicated private mode 0700 directory for AD_TO_TEXT_GUIDE_STATE, an approved durable OPENCLAW_DATA_ROOT and a private temporary directory. Supply the installed Skill 74 path if necessary, a trusted local ffmpeg and an AD_TO_TEXT_GUIDE_ACCOUNT reference mapped by the operator to that adapter's authorized account. Store the SHA-256 of the complete owner-approved packet as AD_TO_TEXT_GUIDE_PACKET_SHA256 independently in the service environment.

The private JSON packet contains a grant and clips. The grant binds approved=true, version, authorizationRef, presenterRevision, language en, accountRef, integer capCredits and expiresAt in Unix seconds. Each of the thirteen clips is keyed by script ID and has approval, mapping and source from the preparation contract above.

- Set mapping.durationField to the exact field for seconds in settings. Pin schemaDigest to happywan.digest of the approved Skill 74 schema response data object. Registry fallback is insufficient. If the reference mode cannot handle the approved duration, retain the transcript and leave production on hold.
- Approval also pins sourceDigest, mappingDigest and requestDigest using happywan.digest over the corresponding exact objects, including the inner prepared request. Set billableSeconds to the total chargeable seconds including input time where applicable. Set resultHost to the approved download host. Any optional cameraDirection is part of the approved request. It must leave the actual spoken script intact.
- The runner reserves the full approved clip maximum against the shared library ceiling. Credits are separate from campaign ad budgets. Unknown pricing, incompatible prompts or an expired grant block new work. Preserve the database, holds, private inputs and returned task IDs. Recover a missing task ID from independent provider evidence via task_ledger.py receipt. Never delete a reservation or change the library name to retry an uncertain purchase.
- The media-VERSION directory receives unreviewed video and poster files. Recovered records include digests and task ID. Independent reviewers supply measured cues and review records for assemble. A saved file does not grant distribution approval.

### Fixed resolution quotes

For HappyWan reference jobs with just a portrait and optional narration, the adapter quotes the highest tier. The runner reads all three published rates from that quote and requires a match in credits and dollars before using a fixed lower tier. A 720P second reserves 20 credits and a 480P second reserves 10. Each requires 130% balance coverage at dispatch. The library cap remains binding. A change of resolution requires new operator authority. No automatic downgrade, video input, open-ended duration or automatic resubmission is allowed on this path.

### Edited guides

A 480P presenter opening may use a whole-sentence prefix of the exact script. Bind shotType to presenter-opening, openingText to that prefix and finalSeconds to the length of the complete guide. Reserve the opening duration only. Keep the provider take separately. Continue the complete original narration over the instructional graphic through the full 15–45 second guide. Review and checksum the assembled final edit, including its poster and measured cues, before distribution. Never package a short opening on its own. Each opening uses the same library budget and reservation rules as a full take.

# Review packet: DONE-D  repo=onb  pr=4113  head=9ed0a1de049abf5e9314dcfbe8cf3174c7dd5dbd

## The change
```
.../scripts/interview-launch.py                    |  58 +++--
 37-zhc-closeout/INSTRUCTIONS.md                    |  20 +-
 37-zhc-closeout/SKILL.md                           |  34 ++-
 .../scripts/generate-celebration-video.sh          | 228 +++++++++++-----
 .../scripts/test-celebration-video-minimax-h3.sh   | 264 +++++++++++++++++++
 37-zhc-closeout/skill-version.txt                  |   2 +-
 37-zhc-closeout/templates/minimax-h3-prompt.txt    |  34 +++
 75-drama-song-ad-factory/CHANGELOG.md              |   4 +
 75-drama-song-ad-factory/SKILL.md                  |   2 +-
 .../core/character_bible/character_approval.py     |  97 ++++++-
 .../core/choice_card/intake_card/intake_card.py    |  59 +++--
 .../intake_card/test_dec6_F8_ai_setup_not_asked.py | 113 ++++++++
 .../choice_card/intake_card/test_purpose_agnes.py  |   6 +-
 .../choice_card/video_models/test_video_models.py  |  56 ++--
 .../intake_preflight/test_init_handoff_contract.py |  20 +-
 .../test_preflight_capability_derivation.py        |  45 +++-
 .../scripts/core/test_dec6_F7_checkpoint_follow.py | 219 ++++++++++++++++
 75-drama-song-ad-factory/skill-version.txt         |   2 +-
 77-council-of-wise-elders/SKILL.md                 |   2 +-
 .../scripts/ensure-cc-access.sh                    | 113 +++++++-
 .../scripts/tests/ensure-cc-access-bypass.test.sh  | 125 +++++++++
 77-council-of-wise-elders/skill-version.txt        |   2 +-
 AGENTS.md                                          |  12 +-
 CHANGELOG.md                                       |   4 +
 shared-utils/agents-doctrine-blocks.sh             |  56 +++-
 .../cc_owner_questions/cc_owner_questions.py       | 205 ++++++++++++---
 shared-utils/ensure_cc_tenant_env.py               |   7 +-
 shared-utils/owner_approval/test_cc_reply_door.py  | 290 +++++++++++++++++++++
 tests/unit/ensure-cc-tenant-env.test.py            |   3 +-
 tests/unit/interview-launch.test.py                |  29 ++-
 tests/unit/test_link_g_interview_launch.py         | 118 +++++++++
 31 files changed, 1994 insertions(+), 235 deletions(-)
```

## Files
- 32-command-center-setup/scripts/interview-launch.py
- 37-zhc-closeout/INSTRUCTIONS.md
- 37-zhc-closeout/SKILL.md
- 37-zhc-closeout/scripts/generate-celebration-video.sh
- 37-zhc-closeout/scripts/test-celebration-video-minimax-h3.sh
- 37-zhc-closeout/skill-version.txt
- 37-zhc-closeout/templates/minimax-h3-prompt.txt
- 75-drama-song-ad-factory/CHANGELOG.md
- 75-drama-song-ad-factory/SKILL.md
- 75-drama-song-ad-factory/scripts/core/character_bible/character_approval.py
- 75-drama-song-ad-factory/scripts/core/choice_card/intake_card/intake_card.py
- 75-drama-song-ad-factory/scripts/core/choice_card/intake_card/test_dec6_F8_ai_setup_not_asked.py
- 75-drama-song-ad-factory/scripts/core/choice_card/intake_card/test_purpose_agnes.py
- 75-drama-song-ad-factory/scripts/core/choice_card/video_models/test_video_models.py
- 75-drama-song-ad-factory/scripts/core/intake_preflight/test_init_handoff_contract.py
- 75-drama-song-ad-factory/scripts/core/intake_preflight/test_preflight_capability_derivation.py
- 75-drama-song-ad-factory/scripts/core/test_dec6_F7_checkpoint_follow.py
- 75-drama-song-ad-factory/skill-version.txt
- 77-council-of-wise-elders/SKILL.md
- 77-council-of-wise-elders/scripts/ensure-cc-access.sh
- 77-council-of-wise-elders/scripts/tests/ensure-cc-access-bypass.test.sh
- 77-council-of-wise-elders/skill-version.txt
- AGENTS.md
- CHANGELOG.md
- shared-utils/agents-doctrine-blocks.sh
- shared-utils/cc_owner_questions/cc_owner_questions.py
- shared-utils/ensure_cc_tenant_env.py
- shared-utils/owner_approval/test_cc_reply_door.py
- tests/unit/ensure-cc-tenant-env.test.py
- tests/unit/interview-launch.test.py
- tests/unit/test_link_g_interview_launch.py

## Mechanical checks
- forbidden file touched: no
- model/provider/credential/budget write: no
- version files in the diff: 37-zhc-closeout/SKILL.md, 37-zhc-closeout/skill-version.txt, 75-drama-song-ad-factory/SKILL.md, 75-drama-song-ad-factory/skill-version.txt, 77-council-of-wise-elders/SKILL.md, 77-council-of-wise-elders/skill-version.txt
- head is the head that landed: yes (merge commit 9da4e4cc8f6b is an ancestor of origin/main)

## The tests this unit names
- 37-zhc-closeout/scripts/test-celebration-video-minimax-h3.sh
- 75-drama-song-ad-factory/scripts/core/choice_card/intake_card/test_dec6_F8_ai_setup_not_asked.py
- 75-drama-song-ad-factory/scripts/core/choice_card/intake_card/test_purpose_agnes.py
- 75-drama-song-ad-factory/scripts/core/choice_card/video_models/test_video_models.py
- 75-drama-song-ad-factory/scripts/core/intake_preflight/test_init_handoff_contract.py
- 75-drama-song-ad-factory/scripts/core/intake_preflight/test_preflight_capability_derivation.py
- 75-drama-song-ad-factory/scripts/core/test_dec6_F7_checkpoint_follow.py
- 77-council-of-wise-elders/scripts/tests/ensure-cc-access-bypass.test.sh
- shared-utils/owner_approval/test_cc_reply_door.py
- tests/unit/ensure-cc-tenant-env.test.py
- tests/unit/interview-launch.test.py
- tests/unit/test_link_g_interview_launch.py

## Diff (unified)
```diff
diff --git a/32-command-center-setup/scripts/interview-launch.py b/32-command-center-setup/scripts/interview-launch.py
index f3d418c31..a9af76f1e 100644
--- a/32-command-center-setup/scripts/interview-launch.py
+++ b/32-command-center-setup/scripts/interview-launch.py
@@ -77,7 +77,12 @@ def initialize(path, slug, name, email, env):
         else:
             raise ValueError('contactEmail conflict; refusing overwrite of a confirmed owner address')
         if env.get('OPENCLAW_OWNER_NAME', '').strip(): s.setdefault('ownerName', env['OPENCLAW_OWNER_NAME'].strip())
-        s.setdefault('interviewComplete', False)
+        # DONE-4: never write an explicit false onto a state that already shows a
+        # finished client. A completion receipt or a recorded buildCompletedAt is
+        # that proof; the absent flag stays absent rather than re-judging them.
+        if (s.get('interviewComplete') is not True and not s.get('buildCompletedAt')
+                and not (Path(path).parent/'company-discovery/interview-completion-receipt.json').is_file()):
+            s.setdefault('interviewComplete', False)
         s.setdefault('buildId', str(uuid.uuid4()))
         s.setdefault('launchBootstrap', {'version':1, 'createdAt':now(), 'status':'identity-allocated'})
         # A requested hostname is not proof that DNS/tunnel exists. The strict
@@ -227,10 +232,10 @@ def provision(path, app, root, env):
             if host in registry:
                 if any(registry[host].get(k) != v for k,v in registration.items()): raise ValueError('public host is registered to a different identity')
             else:
-                # Record the Access subject now when the confirmed owner email is known; issuer and audience exist only
-                # in the live Cloudflare Access login, which register-access reads. A placeholder is never a sign-in identity.
-                email = str(s.get('contactEmail') or '').strip().lower()
-                registry[host] = {**registration, **({'subjects': [email]} if re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email) and not email.startswith('pending+') else {})}
+                # LINK-G: no email list. Cloudflare's list is the only list; the
+                # Command Center accepts any verified token for this host, so a
+                # second copy here could only drift and lock the owner out.
+                registry[host] = dict(registration)
             values['MC_TENANT_REGISTRY_JSON'] = json.dumps(registry,separators=(',',':'))
             preserve('MC_TENANT_PUBLIC_URL', origin)
         replace_env(app, target, {k:v for k,v in values.items() if original_values.get(k)!=v or k.endswith('_JSON')})
@@ -254,22 +259,29 @@ def replace_env(app, target, updates):
 
 
 def access_login(origin):
-    """One unauthenticated, non-following request: (status, Location) of the public interview page."""
+    """One unauthenticated, non-following request: (status, Location) of the public root.
+
+    The root, not /interview: the interview page is the client's bypass path
+    (LINK-A), so a bypass application there answers 200 with no login to read.
+    The root always sits behind the Access application, so it still proves the
+    login exists."""
     import urllib.request, urllib.error
     class NoRedirect(urllib.request.HTTPRedirectHandler):
         def redirect_request(self,*args,**kwargs): return None
     # Cloudflare answers the stock Python-urllib agent with 403 before Access runs.
-    request=urllib.request.Request(origin+'/interview',headers={'User-Agent':'openclaw-onboarding/interview-launch'})
+    request=urllib.request.Request(origin+'/',headers={'User-Agent':'openclaw-onboarding/interview-launch'})
     try:
         with urllib.request.build_opener(NoRedirect()).open(request,timeout=15) as response: return response.status, None
     except urllib.error.HTTPError as exc: return exc.code, exc.headers.get('Location')
 
 
 def register_access(path, app, fetch=None):
-    """Fill the public host's Cloudflare Access issuer/audience from its live login redirect and,
-    when no subject is registered, the owner's contact email. Without all three the Command Center
-    refuses every interview sign-in (409 access_identity_unregistered). Present values are kept;
-    a conflicting one is refused, never replaced. Returns True only when the registry changed."""
+    """Fill the public host's Cloudflare Access issuer/audience from its live login redirect.
+    Issuer and audience are the only requirements: the owner's email list is Cloudflare's,
+    never a second copy here, and a placeholder contact address never blocks the interview.
+    Present values are kept; a conflicting one is refused, never replaced. A reachable host
+    with no Access login records dashboardLogin: pending-operator and succeeds (the dashboard
+    link still works on the box); a registry rewrite returns True, a no-op False."""
     s = read(path); target = app / '.env.local'
     with lock(target):
         values = env_read(target)
@@ -283,26 +295,30 @@ def register_access(path, app, fetch=None):
         ident = {k: reg.get(k) for k in ('kind','tenantId','companyId','installationId')}
         hosts = [host] + [h for h in ('localhost','127.0.0.1','[::1]') if h != host and isinstance(registry.get(h), dict)
                           and all(registry[h].get(k) == v for k, v in ident.items())]
-        if all(registry[h].get('issuer') and registry[h].get('audience') and registry[h].get('subjects') for h in hosts): return False
-        subjects = reg.get('subjects') or []
-        if not isinstance(subjects, list): raise ValueError('registered Access subjects must be a list')
-        if not subjects:
-            email = str(s.get('contactEmail') or '').strip().lower()
-            if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email) or email.startswith('pending+'):
-                raise ValueError('owner contactEmail in '+str(path)+' is missing or a placeholder; set the owner\'s real sign-in email')
-            subjects = [email]
+        if all(registry[h].get('issuer') and registry[h].get('audience') for h in hosts): return False
         status, location = (fetch or access_login)(origin)
         login = urlsplit(location or '')
         kid = dict(parse_qsl(login.query)).get('kid', '')
         if (status not in (302, 303, 307) or login.scheme != 'https'
                 or not re.fullmatch(r'[a-z0-9-]+\.cloudflareaccess\.com', login.netloc)
                 or login.path != '/cdn-cgi/access/login/'+host or not re.fullmatch(r'(?:[0-9a-f]{32}){1,2}', kid)):
-            raise ValueError(origin+'/interview is not behind a Cloudflare Access login (HTTP '+str(status)+'); create the Access app first')
+            if status in (301, 302, 303, 307, 308):
+                # A redirect that is not THIS host's Access login is ambiguous
+                # (a captive portal, a wrong app, a downgrade): refuse rather
+                # than record a login the operator would wrongly trust.
+                raise ValueError(origin+'/ did not answer with this host\'s Cloudflare Access login (HTTP '+str(status)+', '+(login.hostname or 'no host')+')')
+            # No login at all (200 / 403 / anything else): record it for the
+            # operator and succeed. The interview link is the client's key and
+            # does not sign in through Cloudflare, so an absent login blocks
+            # nobody's interview — it only means the dashboard has no Access
+            # step yet, which the operator must know.
+            update(path, lambda current: current.update(dashboardLogin='pending-operator'))
+            return False
         derived = {'issuer': 'https://'+login.netloc, 'audience': kid}
         for h in hosts:
             for k, v in derived.items():
                 if registry[h].get(k) and registry[h][k] != v: raise ValueError('registered Access '+k+' for '+h+' conflicts with the live login; refusing replacement')
-            registry[h] = {**registry[h], **derived, 'subjects': registry[h].get('subjects') or subjects}
+            registry[h] = {**registry[h], **derived}
         replace_env(app, target, {'MC_TENANT_REGISTRY_JSON': json.dumps(registry, separators=(',',':'))})
     return True
 
diff --git a/37-zhc-closeout/INSTRUCTIONS.md b/37-zhc-closeout/INSTRUCTIONS.md
index b11b82fd8..c05afa509 100644
--- a/37-zhc-closeout/INSTRUCTIONS.md
+++ b/37-zhc-closeout/INSTRUCTIONS.md
@@ -153,19 +153,21 @@ Stylized flow diagram. Less text-heavy than Step 2, so AI image gen is still app
 
 **Model selection (read this carefully):**
 
-- **Default for THIS skill (Skill 37 celebration):** `gemini-omni-video` via KIE.ai. Endpoint: `POST /api/v1/jobs/createTask` + `GET /api/v1/jobs/recordInfo`. Reason: Gemini Omni accepts an image reference (we hand it the just-rendered workforce-chart PNG via `image_urls`), so brand colors and the CEO agent name carry through into the video.
-- **Fallback (and the general-purpose default elsewhere in OpenClaw):** `veo3_fast` (or `veo3`) via KIE.ai. Endpoint: `POST /api/v1/veo/generate` + `GET /api/v1/veo/record-info`. Veo 3.1 cannot accept image guidance, which is why it is the fallback here even though it is the project-wide default everywhere else.
+- **Default for THIS skill (Skill 37 celebration), in order:** `minimax-h3/reference-to-video`, then `minimax-h3/text-to-video`, then `gemini-omni-video`. All three go through `POST /api/v1/jobs/createTask` + `GET /api/v1/jobs/recordInfo`. The reference route takes up to 9 pictures, so the just-rendered workforce-chart PNG and the client logo still carry brand colour and the agent name into the film. With no reference picture that can be made public, the first attempt is the text route instead, because the reference route requires at least one picture.
+- **Previous default, kept as the last backstop:** `gemini-omni-video`.
+- **General-purpose default elsewhere in OpenClaw:** `veo3_fast` (or `veo3`). Endpoint: `POST /api/v1/veo/generate` + `GET /api/v1/veo/record-info`.
 
-Override via env `ZHC_CELEBRATION_VIDEO_MODEL` (default `gemini-omni-video`; also accepts `veo3` / `veo3_fast`).
+Override via env `ZHC_CELEBRATION_VIDEO_MODEL` (default `minimax-h3/reference-to-video`; also accepts `minimax-h3/text-to-video`, `gemini-omni-video`, `veo3`, `veo3_fast`). When it is set, attempts 1 and 2 use exactly that model and attempt 3 falls back to `veo3_fast`.
 
 1. If `celebrationVideoUrl` already set AND `celebrationVideoLocalPath` exists on disk, skip.
-2. Fill `templates/veo-prompt.txt` with `{{COMPANY_NAME}}`, `{{OWNER_NAME}}`, `{{AGENT_NAME}}`, `{{INDUSTRY}}`.
+2. Fill the template with `{{COMPANY_NAME}}`, `{{OWNER_NAME}}`, `{{AGENT_NAME}}`, `{{INDUSTRY}}`: `templates/minimax-h3-prompt.txt` for the H3 routes, `templates/veo-prompt.txt` for the Gemini and Veo routes. The H3 prompt is about 6,650 characters because Skill 74's adapter refuses any H3 submit below the 5,000-character owner floor; do not shrink it.
 3. Invoke `scripts/generate-celebration-video.sh`. The script:
-   - Picks the model based on `ZHC_CELEBRATION_VIDEO_MODEL` (default `gemini-omni-video`).
-   - Snaps `ZHC_VIDEO_DURATION` to a valid value for the chosen model (Gemini Omni: 4-8, default 8; Veo: 4/6/8, default 8).
-   - If using `gemini-omni-video` AND `infographic1Url` is a real public URL (not `file://`), passes it as `input.image_urls[0]` so brand carries through.
+   - Picks the model from the order above (`ZHC_CELEBRATION_VIDEO_MODEL` overrides it).
+   - Snaps `ZHC_VIDEO_DURATION` to a valid value for the chosen model (H3: whole number 4-15, default 8; Gemini Omni: 4/6/8/10, default 8, sent as a string; Veo: 4/6/8, default 8).
+   - H3 requests send `reference_image_urls` (org chart, then logo), `aspect_ratio` `16:9`, a whole-number `duration`, and `resolution` `768P`.
+   - When `ZHC_CELEBRATION_AUDIO_URL` names one short clip (15 seconds or less), its public URL is passed through `reference_audio_urls`. H3 has no native sound of its own (decision 4), so without a clip the film is silent.
    - Submits the job, polls the appropriate endpoint until success.
-   - On attempt 3, if primary was `gemini-omni-video`, falls back to `veo3_fast`.
+   - On attempt 2 uses `minimax-h3/text-to-video`; on attempt 3 uses `gemini-omni-video` (or `veo3_fast` when the model was overridden).
 4. **Always downloads the MP4 bytes to disk** at `$OC_ROOT/workspace/.zhc-celebration-video.mp4` via `curl -fL --max-time 180`, verifies size > 0, and (if `file` is on PATH) sniff-checks for `ISO Media`. Writes both `celebrationVideoUrl` (remote) and `celebrationVideoLocalPath` (local) to state.
 5. The Telegram step ALWAYS prefers the local path and uploads bytes via `openclaw message send --media`, which produces an inline `sendVideo` upload rather than a download-card-style link preview.
 
@@ -315,7 +317,7 @@ Skill 37 adds these top-level fields to `.workforce-build-state.json`:
   "infographic2Url": "https://tempfile.kie.ai/...",
   "celebrationVideoUrl": "https://tempfile.kie.ai/...",
   "celebrationVideoLocalPath": "/data/.openclaw/workspace/.zhc-celebration-video.mp4",
-  "celebrationVideoModel": "gemini-omni-video",
+  "celebrationVideoModel": "minimax-h3/reference-to-video",
   "notionRootPageUrl": "https://www.notion.so/...",
 
   "closeoutDeliverables": {
diff --git a/37-zhc-closeout/SKILL.md b/37-zhc-closeout/SKILL.md
index 47fa61d0b..8d25be066 100644
--- a/37-zhc-closeout/SKILL.md
+++ b/37-zhc-closeout/SKILL.md
@@ -1,6 +1,6 @@
 ---
 name: zhc-closeout
-version: "v13.2.23"
+version: "v13.2.24"
 description: Delivers the full ZeroHumanWorkforce closeout experience — KIE.ai infographics, Veo celebration video, 9-section Notion page tree, 7-message Telegram sequence, Command Center fire, and n8n wire-up. Every deliverable must pass the 8.5 quality gate before delivery.
 ---
 
@@ -84,7 +84,7 @@ By the end of Skill 37 execution, the client has received **all of the following
 | 1 | "🎉 Your zero-human company is built!" + summary stats | Composed from state file |
 | 2 | Workforce Structure infographic (Telegram sendPhoto) | HTML + Playwright Chromium screenshot (local, deterministic text) |
 | 3 | How Work Flows infographic (Telegram sendPhoto) | KIE.AI GPT Image 2.6 sunburst (`gpt-image-2-6/sunburst-text-to-image`; fallback `nano-banana-2`) |
-| 4 | 4–8 sec celebration video (Telegram sendVideo, bytes uploaded) | KIE.AI Gemini Omni Video (fallback: Veo 3.1) |
+| 4 | 8 sec celebration video (Telegram sendVideo, bytes uploaded) | KIE.AI MiniMax H3 reference-to-video (fallbacks: H3 text-to-video, then Gemini Omni) |
 | 5 | "Your full Notion closeout doc → [link]" | Notion API |
 | 6 | "Your BlackCEO Command Center → [URL]" | Skill 32 output |
 
@@ -157,7 +157,7 @@ Same reason Skill 23's build-resume layer is a separate component:
 |------|-------|-------------|-----|
 | Infographic #1 | Local HTML + Playwright Chromium (no model call) | $0 | 0 retries needed (deterministic) |
 | Infographic #2 | `gpt-image-2-6/sunburst-text-to-image` (fallback `nano-banana-2`) | price: see price authority below | 3 retries |
-| Celebration video | `gemini-omni-video` (fallback `veo3_fast`) | price: see price authority below | 3 retries (with model fallback) |
+| Celebration video | `minimax-h3/reference-to-video` (fallbacks `minimax-h3/text-to-video`, then `gemini-omni-video`) | price: see price authority below | 3 retries (with model fallback) |
 | Notion pages | Notion API (free per workspace) | $0 | 3 retries per page |
 | Telegram sends | openclaw message send | $0 | 3 retries per send |
 
@@ -173,18 +173,27 @@ Every KIE call this skill makes (image job, video job, reference upload and re-h
 
 **Default video model across OpenClaw:** Veo 3.1 via KIE.ai (model slug `veo3` or `veo3_fast`). Any video gen elsewhere in the codebase should default to Veo 3.1.
 
-**For Skill 37 (ZHC closeout) celebration video specifically:** Gemini Omni Video via KIE.ai (model slug `gemini-omni-video`). Reason: Gemini Omni accepts an image reference (we pass the just-rendered workforce-chart PNG), so the company's brand color, monogram, and CEO agent name carry through into the video. Veo 3.1 cannot accept image guidance.
+**For Skill 37 (ZHC closeout) celebration video specifically:** MiniMax H3 via KIE.ai, in this order:
 
-Override via env var `ZHC_CELEBRATION_VIDEO_MODEL`:
+1. `minimax-h3/reference-to-video` — up to 9 reference pictures, so the just-rendered workforce-chart PNG and the client logo still carry brand colour and the agent name into the film. When no reference picture can be made public, the first attempt is `minimax-h3/text-to-video` instead, because the reference route requires at least one picture.
+2. `minimax-h3/text-to-video` — same family, prompt only.
+3. `gemini-omni-video` — the previous default, kept as the last backstop.
+
+The H3 routes use their own prompt file, `templates/minimax-h3-prompt.txt` (about 6,650 characters): H3 has an owner band of floor 5,000, target 5,000–6,800, hard maximum 7,000 characters, and Skill 74's adapter refuses any paid submit below the floor. The 2,011-character `templates/veo-prompt.txt` therefore stays with the Gemini and Veo routes.
+
+Three field rules that a name-only switch breaks, all handled in the script: H3 takes `duration` as a whole number (Gemini Omni requires a string), H3 takes `resolution` `768P` or `2K` (we send `768P`), and `aspect_ratio` is `16:9`.
+
+**Sound (decision 4).** The registry records no native audio for the H3 text and image routes and "audio input driving" for the reference route, so the film is silent unless a clip is supplied. Set `ZHC_CELEBRATION_AUDIO_URL` to one short celebration clip (15 seconds or less, public URL or on-disk path); it is uploaded like the images and passed through `reference_audio_urls`. An over-long or unusable clip is dropped with a warning rather than failing the video.
+
+Override via env var `ZHC_CELEBRATION_VIDEO_MODEL`. When it is set, attempts 1 and 2 use exactly that model and attempt 3 falls back to `veo3_fast` — the pre-DEC6 behaviour, unchanged:
 
 ```bash
-ZHC_CELEBRATION_VIDEO_MODEL=gemini-omni-video   # default (this skill)
-ZHC_CELEBRATION_VIDEO_MODEL=veo3_fast           # general-purpose fallback
-ZHC_CELEBRATION_VIDEO_MODEL=veo3                # higher-quality Veo
+ZHC_CELEBRATION_VIDEO_MODEL=minimax-h3/reference-to-video  # default (this skill)
+ZHC_CELEBRATION_VIDEO_MODEL=gemini-omni-video              # previous default
+ZHC_CELEBRATION_VIDEO_MODEL=veo3_fast                      # general-purpose fallback
+ZHC_CELEBRATION_VIDEO_MODEL=veo3                           # higher-quality Veo
 ```
 
-The script also auto-falls-back from `gemini-omni-video` to `veo3_fast` on its third attempt if the Gemini Omni endpoint is unavailable on the KIE account.
-
 ## Workforce-Structure Infographic: HTML, not AI image gen
 
 **Infographic #1** is rendered locally via HTML + CSS + a headless Chromium screenshot (Playwright). It is NOT a diffusion-model call.
@@ -207,14 +216,15 @@ The renderer lives in `templates/workforce-org-chart/`. See its README for detai
 | `scripts/run-closeout.sh` | Top-level orchestrator |
 | `scripts/lib-kie74.sh` | The one KIE path: thin wrappers over Skill 74's CLI (image job, upload, re-host, run) used by the three generators |
 | `scripts/generate-infographics.sh` | Infographic #1 local render; Infographic #2 KIE.AI call (sunburst first, `nano-banana-2` fallback) |
-| `scripts/generate-celebration-video.sh` | KIE.AI celebration video (primary `gemini-omni-video`; fallback `veo3_fast`/`veo3`) |
+| `scripts/generate-celebration-video.sh` | KIE.AI celebration video (primary `minimax-h3/reference-to-video`; fallbacks `minimax-h3/text-to-video`, then `gemini-omni-video`) |
 | `scripts/create-notion-closeout.sh` | Notion API page-tree creation |
 | `scripts/send-telegram-celebration.sh` | 7-message Telegram delivery |
 | `scripts/send-operator-summary.sh` | Success-path operator Telegram summary with LINKS to every delivered artifact (via OpenClaw gateway; opt-in `env.vars.OPERATOR_ESCALATION_CHAT_ID`, back-compat `ZHC_OPERATOR_CHAT_ID` — NO hardcoded default; skips send when unset). Idempotent. |
 | `scripts/upload-ghl-media.sh` | Conditional GHL media-library upload of the closeout media (Version 2021-07-28, LOCATION PIT only). Skips gracefully if GHL/Convert-and-Flow + a working PIT are absent. |
 | `templates/infographic-1-prompt.md` | Structure infographic prompt template |
 | `templates/infographic-2-prompt.md` | Workflow infographic prompt template |
-| `templates/veo-prompt.txt` | Veo video prompt template |
+| `templates/veo-prompt.txt` | Gemini Omni / Veo video prompt template (about 2,000 characters) |
+| `templates/minimax-h3-prompt.txt` | MiniMax H3 video prompt template (about 6,650 characters, inside the H3 5,000–6,800 band) |
 | `templates/notion-page-tree.json` | 9-section page-tree template |
 
 ## Prerequisites
diff --git a/37-zhc-closeout/scripts/generate-celebration-video.sh b/37-zhc-closeout/scripts/generate-celebration-video.sh
index 6c95e3cc9..ab512794c 100755
--- a/37-zhc-closeout/scripts/generate-celebration-video.sh
+++ b/37-zhc-closeout/scripts/generate-celebration-video.sh
@@ -1,31 +1,33 @@
 #!/usr/bin/env bash
 # generate-celebration-video.sh - ZHC celebration video, with local MP4 download.
 #
-# Model strategy (v10.14.3 / v10.15.3, codified from live fleet closeout
-# lessons, 2026-05-26):
-#
-#   DEFAULT for Skill 37 celebration: Gemini Omni Video via KIE.ai
-#     (model slug: gemini-omni-video). Reason: Gemini Omni accepts image
-#     references (we can hand it the just-rendered workforce-chart PNG so
-#     brand colors and CEO agent name carry through into the video).
-#
-#   FALLBACK: Veo 3.1 via KIE.ai (model slug: veo3 or veo3_fast).
-#     Veo 3.1 / veo3_fast is the GENERAL-PURPOSE default video model
-#     elsewhere in OpenClaw - it just isn't ideal for *this* celebration
-#     use case because Veo3 cannot accept an image guidance reference.
+# Model strategy (DEC6 FIN-C, 2026-12-06): MiniMax H3 first.
+#   1. minimax-h3/reference-to-video  default; up to 9 pictures, so the workforce-chart PNG
+#      and the client logo still carry through.
+#   2. minimax-h3/text-to-video       prompt only; also the FIRST attempt when no reference
+#      picture could be made public (the reference route requires at least one).
+#   3. gemini-omni-video              the previous default, kept as the last backstop.
+# Three things a name-only switch breaks, all handled below: Gemini Omni needs duration as a
+# STRING and H3 a whole NUMBER; H3's prompt floor is 5,000 characters (Skill 74 refuses a
+# shorter paid submit), so the H3 routes use templates/minimax-h3-prompt.txt; and a supplied
+# short celebration clip (<=15s) goes through reference_audio_urls (decision 4).
+#   OVERRIDE: ZHC_CELEBRATION_VIDEO_MODEL keeps the old order: that model twice, then veo3_fast.
 #
 # KIE transport: every call (upload, createTask, poll, download) is Skill 74's CLI via lib-kie74.sh; Skill 74
 # submits to the path each model's schema declares. If Skill 74 is not installed this script stops with a clear
 # error. The veo3 / veo3_fast fallback therefore needs a model whose schema Skill 74 can read.
 #
 # Env overrides:
-#   ZHC_CELEBRATION_VIDEO_MODEL  default: gemini-omni-video
-#                                accepts:  gemini-omni-video | veo3 | veo3_fast
-#   ZHC_VIDEO_DURATION           default: 8 (Gemini Omni and Veo)
-#                                Gemini Omni typically supports 4-8s.
-#                                Veo3 supports 4, 6, or 8s.
+#   ZHC_CELEBRATION_VIDEO_MODEL  default: minimax-h3/reference-to-video
+#                                accepts:  minimax-h3/reference-to-video | minimax-h3/text-to-video
+#                                          | gemini-omni-video | veo3 | veo3_fast
+#   ZHC_VIDEO_DURATION           default: 8 (H3, Gemini Omni and Veo)
+#                                H3: whole number 4-15. Gemini Omni: 4/6/8/10 (sent as a string).
+#                                Veo3: 4, 6 or 8.
 #   ZHC_CELEBRATION_VIDEO_ASPECT default: 16:9. Accepts 16:9 or 9:16.
-#                                (KIE Gemini Omni only supports those two.)
+#   ZHC_CELEBRATION_AUDIO_URL    default: empty. One optional clip of 15s or less, public or
+#                                on disk, sent as reference_audio_urls. A real render came back
+#                                with sound on its own (2026-12-06), so this is an override.
 #   ZHC_VIDEO_POLL_TIMEOUT_SEC   default: 1800 (was 900 in v10.X.3).
 #                                Veo3 jobs commonly take 5-20 min; 900s
 #                                aborted before completion on a prior run.
@@ -76,7 +78,9 @@ fi
 STATE_FILE="${ZHC_STATE_FILE:-$OC_ROOT/workspace/.workforce-build-state.json}"
 LOG_FILE="${ZHC_LOG_FILE:-$OC_ROOT/workspace/.zhc-closeout.log}"
 SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
+# Gemini Omni / Veo share the original prompt; the H3 routes need their own (5,000-char floor).
 TEMPLATE="$SKILL_DIR/templates/veo-prompt.txt"
+TEMPLATE_H3="$SKILL_DIR/templates/minimax-h3-prompt.txt"
 STEP_LABEL="celebration-video"
 # SK1-15: isolate the rendered video per client. run-closeout.sh's lock is
 # per-slug so different clients run concurrently; a fixed .zhc-celebration-video.mp4
@@ -267,6 +271,29 @@ if [[ ! -f "$TEMPLATE" ]]; then
   exit 1
 fi
 
+# Optional celebration audio (decision 4): one clip of 15s or less, made public like the
+# images and passed as reference_audio_urls. Unusable -> dropped with a warning, never fatal.
+CELEBRATION_AUDIO_URL=""
+if [[ -n "${ZHC_CELEBRATION_AUDIO_URL:-}" && "${ZHC_CELEBRATION_AUDIO_URL}" != "null" ]]; then
+  _asrc="$(_local_to_disk "$ZHC_CELEBRATION_AUDIO_URL")"
+  _alen=""
+  if [[ -f "$_asrc" ]] && command -v ffprobe >/dev/null 2>&1; then
+    _alen=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$_asrc" 2>/dev/null || true)
+  fi
+  if [[ -n "$_alen" ]] && awk -v d="$_alen" 'BEGIN{exit !(d>15)}'; then
+    log "WARN" "celebration audio is ${_alen}s (limit 15s); dropping it"
+  elif _pub=$(ensure_public_url "$ZHC_CELEBRATION_AUDIO_URL"); then
+    CELEBRATION_AUDIO_URL="$_pub"; log "INFO" "celebration audio -> public URL: $_pub"
+  else
+    log "WARN" "celebration audio could not be made public; dropping it"
+  fi
+fi
+# The H3 routes need their own prompt; the Gemini one is refused below the 5,000-char floor.
+if [[ ! -f "$TEMPLATE_H3" ]]; then
+  log "ERROR" "H3 video prompt template missing: $TEMPLATE_H3"
+  exit 1
+fi
+
 # BU-76: values are substituted literally, never through sed. A company name with
 # `&` or `|` used to corrupt the prompt: sed treats `&` as the matched text in the
 # replacement, and `|` ended the `s|..|..|g` delimiter early. _literal_replace is
@@ -279,50 +306,92 @@ _literal_replace() {  # <haystack> <needle> <replacement> -> stdout (literal)
   done
   printf '%s' "$out$rest"
 }
-PROMPT="$(cat "$TEMPLATE")"
-PROMPT="$(_literal_replace "$PROMPT" '{{COMPANY_NAME}}' "$COMPANY_NAME")"
-PROMPT="$(_literal_replace "$PROMPT" '{{OWNER_NAME}}'   "$OWNER_NAME")"
-PROMPT="$(_literal_replace "$PROMPT" '{{AGENT_NAME}}'   "$AGENT_NAME")"
-PROMPT="$(_literal_replace "$PROMPT" '{{INDUSTRY}}'     "$INDUSTRY")"
-
-MODEL="${ZHC_CELEBRATION_VIDEO_MODEL:-${ZHC_VIDEO_MODEL:-gemini-omni-video}}"
-
-# Snap duration to a model-valid value.
-DURATION_INPUT="${ZHC_VIDEO_DURATION:-}"
-case "$MODEL" in
-  gemini-omni-video)
-    # Gemini Omni Video accepts 4-8 (passed as a string per docs).
-    # PRD step 4: default changed from 4 to 8 to meet the 8s floor requirement.
-    case "$DURATION_INPUT" in
-      4|5|6|7|8) DURATION="$DURATION_INPUT" ;;
-      "")        DURATION="8" ;;
-      *)
-        log "WARN" "ZHC_VIDEO_DURATION='$DURATION_INPUT' is out of Gemini Omni range (4-8); falling back to 8"
-        DURATION="8"
-        ;;
-    esac
-    ;;
-  veo3|veo3_fast)
-    case "$DURATION_INPUT" in
-      4|6|8) DURATION="$DURATION_INPUT" ;;
-      "")    DURATION="8" ;;
-      *)
-        log "WARN" "ZHC_VIDEO_DURATION='$DURATION_INPUT' is not a Veo duration (4/6/8); falling back to 8"
-        DURATION="8"
-        ;;
-    esac
-    ;;
-  *)
-    log "WARN" "unrecognized ZHC_CELEBRATION_VIDEO_MODEL=$MODEL; falling back to gemini-omni-video"
-    MODEL="gemini-omni-video"
-    DURATION="4"
-    ;;
-esac
+build_prompt() {
+  local p; p="$(cat "$1")"
+  p="$(_literal_replace "$p" '{{COMPANY_NAME}}' "$COMPANY_NAME")"
+  p="$(_literal_replace "$p" '{{OWNER_NAME}}'   "$OWNER_NAME")"
+  p="$(_literal_replace "$p" '{{AGENT_NAME}}'   "$AGENT_NAME")"
+  p="$(_literal_replace "$p" '{{INDUSTRY}}'     "$INDUSTRY")"
+  printf '%s' "$p"
+}
+PROMPT="$(build_prompt "$TEMPLATE")"
+PROMPT_H3="$(build_prompt "$TEMPLATE_H3")"
+
+MODEL="${ZHC_CELEBRATION_VIDEO_MODEL:-${ZHC_VIDEO_MODEL:-minimax-h3/reference-to-video}}"
+# An operator override keeps the old attempt order: that model twice, then veo3_fast.
+OVERRODE=0
+[[ -n "${ZHC_CELEBRATION_VIDEO_MODEL:-}${ZHC_VIDEO_MODEL:-}" ]] && OVERRODE=1
+
+# Snap duration to a model-valid value for the model about to run.
+snap_duration() {
+  local m="$1" i="${ZHC_VIDEO_DURATION:-}"
+  if [[ "$m" == minimax-h3/* ]]; then
+    if [[ "$i" =~ ^[0-9]+$ ]] && (( i >= 4 && i <= 15 )); then DURATION="$i"; else
+      DURATION="8"; [[ -n "$i" ]] && log "WARN" "ZHC_VIDEO_DURATION='$i' is not a whole number in the H3 range (4-15); using 8"
+    fi
+  elif [[ "$m" == "gemini-omni-video" ]]; then
+    case "$i" in 4|6|8|10) DURATION="$i" ;; "") DURATION="8" ;;
+      *) DURATION="8"; log "WARN" "ZHC_VIDEO_DURATION='$i' is not a Gemini Omni duration (4/6/8/10); using 8" ;; esac
+  else
+    case "$i" in 4|6|8) DURATION="$i" ;; "") DURATION="8" ;;
+      *) DURATION="8"; log "WARN" "ZHC_VIDEO_DURATION='$i' is not a Veo duration (4/6/8); using 8" ;; esac
+  fi
+}
+
+# The reference route needs at least one public picture; with none, attempt 1 is the text route.
+H3_PRIMARY="minimax-h3/reference-to-video"
+if [[ -z "$INFOGRAPHIC1_URL" && -z "$LOGO_URL" ]]; then
+  H3_PRIMARY="minimax-h3/text-to-video"
+  log "INFO" "no public reference image: first H3 attempt is $H3_PRIMARY"
+fi
+(( OVERRODE == 0 )) && MODEL="$H3_PRIMARY"
+snap_duration "$MODEL"
+PRIMARY_MODEL="$MODEL"
 
 # ----------------------------------------------------------------------
 # Request: Gemini Omni Video (default) or Veo 3.x (general-purpose fallback). Skill 74 runs it:
 # validate against the model's live schema, submit to the path that schema declares, poll, save.
 # ----------------------------------------------------------------------
+# _ref_ok <url>: only a model-reachable http(s) URL is ever sent as a reference.
+_ref_ok() { [[ "$1" == https://* || "$1" == http://* ]]; }
+
+# _aspect16x9: 16:9 or 9:16 (validated); the H3 enum also carries "adaptive", unused here.
+_aspect16x9() {
+  local a="${ZHC_CELEBRATION_VIDEO_ASPECT:-16:9}"
+  case "$a" in 16:9|9:16) printf '%s' "$a" ;;
+    *) log "WARN" "ZHC_CELEBRATION_VIDEO_ASPECT='$a' not in [16:9, 9:16]; using 16:9"; printf '16:9' ;; esac
+}
+
+# build_request_h3 <reference-to-video|text-to-video>: the two H3 input shapes.
+# reference carries reference_image_urls (org chart, then logo) and an optional audio clip;
+# text is the prompt trio. Both send duration as a NUMBER and resolution 768P.
+build_request_h3() {
+  local route="$1" aspect imgs="[]" input_obj
+  aspect="$(_aspect16x9)"
+  PROMPT="$PROMPT_H3"
+  if [[ "$route" == "reference-to-video" ]]; then
+    _ref_ok "$INFOGRAPHIC1_URL" && imgs=$(jq -n --arg i "$INFOGRAPHIC1_URL" '[$i]')
+    _ref_ok "$LOGO_URL" && imgs=$(printf '%s' "$imgs" | jq --arg l "$LOGO_URL" '. + [$l]')
+    if [[ $(printf '%s' "$imgs" | jq 'length') -eq 0 ]]; then
+      log "WARN" "submit: reference route needs a public picture and none is available"
+      return 1
+    fi
+    if _ref_ok "$CELEBRATION_AUDIO_URL"; then
+      input_obj=$(jq -n --arg prompt "$PROMPT" --argjson imgs "$imgs" --argjson auds "$(jq -n --arg a "$CELEBRATION_AUDIO_URL" '[$a]')" \
+        --argjson dur "$DURATION" --arg aspect "$aspect" \
+        '{prompt: $prompt, reference_image_urls: $imgs, reference_audio_urls: $auds,
+          aspect_ratio: $aspect, duration: $dur, resolution: "768P"}')
+    else
+      input_obj=$(jq -n --arg prompt "$PROMPT" --argjson imgs "$imgs" --argjson dur "$DURATION" --arg aspect "$aspect" \
+        '{prompt: $prompt, reference_image_urls: $imgs, aspect_ratio: $aspect, duration: $dur, resolution: "768P"}')
+    fi
+  else
+    input_obj=$(jq -n --arg prompt "$PROMPT" --argjson dur "$DURATION" --arg aspect "$aspect" \
+      '{prompt: $prompt, aspect_ratio: $aspect, duration: $dur, resolution: "768P"}')
+  fi
+  jq -n --arg model "minimax-h3/$route" --argjson input "$input_obj" '{model: $model, input: $input}'
+}
+
 build_request_gemini_omni() {
   # v10.X.4: KIE rejects requests without aspect_ratio with 422 "Aspect ratio
   # only supports [16:9, 9:16]". Always inject one. Env override is validated
@@ -351,7 +420,7 @@ build_request_gemini_omni() {
   # preferred; a plain-http public URL is still model-reachable, so we keep it
   # but warn.)
   local img_urls_arr="[]"
-  _ref_ok() { [[ "$1" == https://* || "$1" == http://* ]]; }
+  PROMPT="$(build_prompt "$TEMPLATE")"
   if _ref_ok "$INFOGRAPHIC1_URL"; then
     [[ "$INFOGRAPHIC1_URL" == http://* ]] && log "WARN" "submit: infographic reference is plain http (https preferred): $INFOGRAPHIC1_URL"
     img_urls_arr=$(jq -n --arg img "$INFOGRAPHIC1_URL" '[$img]')
@@ -382,6 +451,7 @@ build_request_gemini_omni() {
 }
 
 build_request_veo() {
+  PROMPT="$(build_prompt "$TEMPLATE")"
   jq -n \
     --arg model "$MODEL" \
     --arg prompt "$PROMPT" \
@@ -412,10 +482,23 @@ run_video_job() {
 }
 
 # ----------------------------------------------------------------------
-# Retry loop with model fallback. Attempts 1+2 use the configured primary;
-# if both fail, attempt 3 falls back to veo3_fast (unless already Veo).
+# Retry loop. Default order: H3 reference (or text), H3 text, Gemini Omni.
+# Override order: the named model twice, then veo3_fast.
 # ----------------------------------------------------------------------
-PRIMARY_MODEL="$MODEL"
+# next_model <attempt>: pick this attempt's model.
+next_model() {
+  local a="$1"
+  if (( OVERRODE == 1 )); then
+    (( a == 3 )) && { MODEL="veo3_fast"; log "INFO" "attempt $a: falling back to $MODEL"; }
+    return 0
+  fi
+  case "$a" in
+    1) MODEL="$H3_PRIMARY" ;;
+    2) MODEL="minimax-h3/text-to-video" ;;
+    3) MODEL="gemini-omni-video" ;;
+  esac
+  log "INFO" "attempt $a: using $MODEL"
+}
 # Inter-attempt backoff base (seconds): sleep grows as BASE**attempt. Overridable
 # so the test harness can run with no real waits; production keeps 4 (4s,16s,64s).
 ZHC_VIDEO_RETRY_BACKOFF_BASE="${ZHC_VIDEO_RETRY_BACKOFF_BASE:-4}"
@@ -424,24 +507,27 @@ result_url=""
 SAVED_MP4=""
 while (( attempt < 3 )); do
   attempt=$((attempt + 1))
-  if (( attempt == 3 )) && [[ "$MODEL" == "gemini-omni-video" ]]; then
-    MODEL="veo3_fast"
-    DURATION="8"
-    log "INFO" "attempt $attempt: falling back to $MODEL (general-purpose video default)"
-  fi
+  next_model "$attempt"
+  snap_duration "$MODEL"
 
   log "INFO" "attempt $attempt/3: submitting video job model=$MODEL duration=${DURATION}s (Skill 74)"
   REQ_FILE="$(mktemp "${TMPDIR:-/tmp}/zhc-video-req.XXXXXX")"
   case "$MODEL" in
-    gemini-omni-video) build_request_gemini_omni > "$REQ_FILE" ;;
-    veo3|veo3_fast)    build_request_veo > "$REQ_FILE" ;;
+    minimax-h3/reference-to-video) build_request_h3 reference-to-video > "$REQ_FILE" || { rm -f "$REQ_FILE"; REQ_FILE=""; } ;;
+    minimax-h3/text-to-video)      build_request_h3 text-to-video      > "$REQ_FILE" ;;
+    gemini-omni-video)             build_request_gemini_omni           > "$REQ_FILE" ;;
+    veo3|veo3_fast)                build_request_veo                   > "$REQ_FILE" ;;
   esac
-  run_video_job "$REQ_FILE"; job_rc=$?
-  rm -f "$REQ_FILE"
+  if [[ -z "$REQ_FILE" ]]; then
+    job_rc=1
+  else
+    run_video_job "$REQ_FILE"; job_rc=$?
+    rm -f "$REQ_FILE"
+  fi
   if (( job_rc == 0 )); then
     result_url=$(printf '%s' "$JOB_JSON" | jq -r '.result_urls[0] // empty' 2>/dev/null)
     SAVED_MP4=$(printf '%s' "$JOB_JSON" | jq -r '.saved_paths[0] // empty' 2>/dev/null)
-  elif (( job_rc == 2 )) && [[ "$MODEL" == "gemini-omni-video" ]]; then
+  elif (( job_rc == 2 )); then
     # rc=2 -> transient "image fetch failed": the model couldn't pull a reference. Re-host the ORIGINAL
     # references to brand-new public KIE URLs so the next submit hands the model fresh, fetchable URLs.
     log "WARN" "attempt $attempt: image-fetch transient; re-hosting references to fresh public URLs before re-submit"
diff --git a/37-zhc-closeout/scripts/test-celebration-video-minimax-h3.sh b/37-zhc-closeout/scripts/test-celebration-video-minimax-h3.sh
new file mode 100755
index 000000000..99457fa19
--- /dev/null
+++ b/37-zhc-closeout/scripts/test-celebration-video-minimax-h3.sh
@@ -0,0 +1,264 @@
+#!/usr/bin/env bash
+# test-celebration-video-minimax-h3.sh
+#
+# DEC6 FIN-C proof (offline, no credits spent, no network):
+#  1. Each model request the script builds matches the KIE registry's field NAMES and TYPES
+#     for that model (74-kie-live-adapter/references/kie-model-registry.json).
+#  2. The H3 prompt passes the adapter's own length rule (kie_live_adapter.py prompt-budget,
+#     which is policy_band at :611-626 applied by cmd_prompt_budget).
+#  3. The attempt order is H3 reference -> H3 text -> Gemini Omni, and an operator override
+#     keeps the old order.
+#
+# Every request is captured by a local mock of the KIE transport, reached through the
+# adapter's localhost-only test hooks. Nothing here touches kie.ai.
+#
+# EXIT 0 = all PASS, 1 = any FAIL.
+
+set -uo pipefail
+
+REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
+TARGET="$REPO/37-zhc-closeout/scripts/generate-celebration-video.sh"
+ADAPTER="$REPO/74-kie-live-adapter/scripts/kie_live_adapter.py"
+REGISTRY="$REPO/74-kie-live-adapter/references/kie-model-registry.json"
+POLICY_ROOT="$REPO"          # _policy_rows() reads 67-kie-video/models.json from here
+
+PASS=0; FAIL=0
+pass() { PASS=$((PASS+1)); printf 'PASS %s\n' "$1"; }
+fail() { FAIL=$((FAIL+1)); printf 'FAIL %s\n' "$1"; }
+
+WORK="$(mktemp -d "${TMPDIR:-/tmp}/fin-c-h3.XXXXXX")"
+trap 'kill "${MOCK_PID:-}" 2>/dev/null; rm -rf "$WORK"' EXIT
+export KIE_LIVE_MIN_SPACING=0 KIE_LIVE_POLL_INITIAL=0.1
+export KIE_POLICY_ROOT="$POLICY_ROOT"
+
+: > "$WORK/requests.jsonl"     # every createTask body
+MODE_FILE="$WORK/mode"; echo success > "$MODE_FILE"
+PORT=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()')
+
+cat > "$WORK/mock.py" <<'PY'
+import json, os, sys
+from http.server import BaseHTTPRequestHandler, HTTPServer
+WORK = os.environ["WORK"]; REQ = os.path.join(WORK, "requests.jsonl")
+SCHEMA = json.load(open(os.environ["REGISTRY"]))
+SCHEMAS = {m["id"]: m for m in SCHEMA["models"]}
+def openapi_for(model):
+    e = SCHEMAS.get(model) or {}
+    props = dict(e.get("input_fields") or {})
+    req = list(e.get("required") or [])
+    inp = {"type": "object", "required": req, "properties": props}
+    if e.get("branches"):
+        inp["oneOf"] = [{"type": "object", "required": b.get("required") or [],
+                         "properties": b.get("fields") or {}} for b in e["branches"]]
+    return {"paths": {"/api/v1/jobs/createTask": {"post": {"requestBody": {"content": {
+        "application/json": {"schema": {"type": "object", "properties": {"model": {"type": "string"},
+                                                                        "input": inp}}}}}}}}}
+class H(BaseHTTPRequestHandler):
+    def log_message(self, *a): pass
+    def _j(self, code, obj):
+        b = json.dumps(obj).encode()
+        self.send_response(code); self.send_header("Content-Type", "application/json")
+        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
+    def _b(self):
+        n = int(self.headers.get("Content-Length", 0) or 0)
+        try: return json.loads(self.rfile.read(n) or b"{}")
+        except Exception: return {}
+    def do_POST(self):
+        p = self.path.split("?")[0]; b = self._b()
+        if p == "/api/file-base64-upload":
+            fn = b.get("fileName", "ref.png")
+            return self._j(200, {"success": True, "code": 200, "data": {
+                "downloadUrl": "http://%s/hosted/%s" % (self.headers["Host"], fn)}})
+        if p == "/api/file-url-upload":
+            fn = b.get("fileName", "ref.png")
+            return self._j(200, {"success": True, "code": 200, "data": {
+                "downloadUrl": "http://%s/hosted/%s" % (self.headers["Host"], fn)}})
+        if p == "/api/v1/jobs/createTask":
+            with open(REQ, "a") as f: f.write(json.dumps(b) + "\n")
+            return self._j(200, {"code": 200, "data": {"taskId": "task-%d" % (1 + sum(1 for _ in open(REQ)))}})
+        return self._j(404, {"error": "no route"})
+    def do_GET(self):
+        p = self.path.split("?")[0]
+        if p.startswith("/api/v1/models/") and p.endswith("/schema"):
+            model = p[len("/api/v1/models/"):-len("/schema")]
+            return self._j(200, {"code": 200, "data": {"model": model, "openapi": openapi_for(model)}})
+        q = dict(kv.split("=", 1) for kv in self.path.split("?", 1)[1].split("&")) if "?" in self.path else {}
+        if p == "/api/v1/jobs/recordInfo":
+            mode = open(os.path.join(WORK, "mode")).read().strip()
+            if mode == "hard-fail":
+                return self._j(200, {"code": 200, "data": {"state": "fail", "failMsg": "content policy violation"}})
+            return self._j(200, {"code": 200, "data": {"state": "success", "resultJson": json.dumps(
+                {"resultUrls": ["http://%s/out/video.mp4" % self.headers["Host"]]})}})
+        if p.startswith("/out/"):
+            d = b"\x00\x00\x00\x18ftypmp42" + b"FAKEMP4" * 4
+            self.send_response(200); self.send_header("Content-Type", "video/mp4")
+            self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d); return
+        if p.startswith("/hosted/"):
+            self.send_response(200); self.send_header("Content-Length", "3"); self.end_headers()
+            self.wfile.write(b"png"); return
+        return self._j(404, {"error": "no route"})
+HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
+PY
+WORK="$WORK" PORT="$PORT" REGISTRY="$REGISTRY" python3 "$WORK/mock.py" &
+MOCK_PID=$!
+BASE="http://127.0.0.1:$PORT"
+for _ in $(seq 1 50); do curl -s "$BASE/api/v1/jobs/recordInfo?taskId=x" >/dev/null 2>&1 && break; sleep 0.1; done
+
+# ---- fixture box ---------------------------------------------------------
+BOX="$WORK/box"; mkdir -p "$BOX/.openclaw/workspace"
+STATE="$BOX/.openclaw/workspace/.workforce-build-state.json"
+LOG="$BOX/.openclaw/workspace/.zhc-closeout.log"
+ORG="$BOX/.openclaw/workspace/.zhc-inf1-output.png"
+printf '\x89PNG\r\n\x1a\nFAKEPNGDATA' > "$ORG"
+AUDIO="$BOX/.openclaw/workspace/celebration.wav"
+# 5 s of silence at 8 kHz mono, a real WAV so ffprobe can read a duration.
+ffmpeg -v error -f lavfi -i anullsrc=r=8000:cl=mono -t 5 -y "$AUDIO" >/dev/null 2>&1 || printf 'RIFF' > "$AUDIO"
+
+write_state() {  # <mode: refs|norefs|override>
+  case "$1" in
+    refs)     jq -n --arg i1 "file://$ORG" --arg l "$ORG" \
+                '{companyName:"Acme Fixture",ownerName:"Pat Fixture",agentName:"Robo Fixture",
+                  industry:"fixtures",infographic1Url:$i1,infographic1LocalPath:$i1,logoUrl:$l}' > "$STATE" ;;
+    norefs)   jq -n '{companyName:"Acme Fixture",ownerName:"Pat Fixture",agentName:"Robo Fixture",
+                      industry:"fixtures",infographic1Url:"",infographic1LocalPath:"",logoUrl:""}' > "$STATE" ;;
+    override) jq -n --arg i1 "file://$ORG" \
+                '{companyName:"Acme Fixture",ownerName:"Pat Fixture",agentName:"Robo Fixture",
+                  industry:"fixtures",infographic1Url:$i1,infographic1LocalPath:$i1,logoUrl:""}' > "$STATE" ;;
+  esac
+}
+
+run_script() {  # <extra env...>
+  : > "$WORK/requests.jsonl"; rm -f "$BOX/.openclaw/workspace/"*.mp4
+  env HOME="$BOX" ZHC_STATE_FILE="$STATE" ZHC_LOG_FILE="$LOG" \
+      KIE_API_KEY="fixture-key-0000000000000000" KIE_API_BASE="$BASE" KIE_UPLOAD_BASE="$BASE" \
+      ZHC_VIDEO_POLL_TIMEOUT_SEC=30 ZHC_VIDEO_RETRY_BACKOFF_BASE=0 \
+      KIE_LIVE_CACHE_DIR="$WORK/cache" KIE_LIVE_RECEIPT_DIR="$WORK/receipts" \
+      "$@" timeout 180 bash "$TARGET" > "$WORK/run.out" 2>&1
+  echo $?
+}
+
+# ---- 1. requests match the registry: names and types ---------------------
+# Compares each captured body's input against the registry row for that model:
+#  - every field the body sends must exist in the row's input_fields
+#  - the JSON type must equal the declared type ("integer" is int and not bool)
+#  - enum fields must hold a declared member
+check_requests_against_registry() {
+  python3 - "$REGISTRY" "$WORK/requests.jsonl" <<'PY'
+import json, sys
+reg, reqf = sys.argv[1], sys.argv[2]
+rows = {m["id"]: m for m in json.load(open(reg))["models"]}
+TYPE = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}
+bad = 0; seen = []
+for line in open(reqf):
+    if not line.strip():
+        continue
+    b = json.loads(line); model = b.get("model"); inp = b.get("input") or {}
+    seen.append(model)
+    row = rows.get(model)
+    if not row:
+        print("FAIL %s: not a registry model" % model); bad += 1; continue
+    fields = row.get("input_fields") or {}
+    for k, v in inp.items():
+        if k not in fields:
+            print("FAIL %s: field %r is not declared (declared: %s)" % (model, k, sorted(fields))); bad += 1; continue
+        want = fields[k].get("type")
+        if want:
+            exp = TYPE[want]
+            ok = isinstance(v, exp) and not (want == "integer" and isinstance(v, bool))
+            if not ok:
+                print("FAIL %s: field %r is %s, registry says %s" % (model, k, type(v).__name__, want)); bad += 1
+        if "enum" in fields[k] and v not in fields[k]["enum"]:
+            print("FAIL %s: field %r value %r not in enum %s" % (model, k, v, fields[k]["enum"])); bad += 1
+    for r in row.get("required") or []:
+        if r not in inp:
+            print("FAIL %s: required field %r missing" % (model, r)); bad += 1
+print("SEEN %s" % ",".join(seen))
+sys.exit(1 if bad else 0)
+PY
+}
+
+echo "=== 1. default ladder: H3 reference -> requests match the registry ==="
+write_state refs
+rc=$(run_script ZHC_CELEBRATION_AUDIO_URL="$AUDIO")
+[[ "$rc" == "0" ]] && pass "default run exits 0" || { fail "default run exited $rc"; tail -6 "$WORK/run.out"; }
+first_model=$(head -1 "$WORK/requests.jsonl" | jq -r '.model // empty')
+[[ "$first_model" == "minimax-h3/reference-to-video" ]] && pass "first request is minimax-h3/reference-to-video" \
+  || fail "first request model was '$first_model'"
+if check_requests_against_registry > "$WORK/reg.out" 2>&1; then pass "every request field name and type matches the registry"
+else fail "a request field did not match the registry"; cat "$WORK/reg.out"; fi
+# The reference request must carry the pictures in order (org chart, then logo) and an audio URL.
+jq -e '.input.reference_image_urls | length == 2' "$WORK/requests.jsonl" >/dev/null 2>&1 \
+  && pass "reference_image_urls carries both pictures (org chart, then logo)" \
+  || fail "reference_image_urls did not carry two pictures: $(head -1 "$WORK/requests.jsonl" | jq -c '.input.reference_image_urls')"
+jq -e '.input.reference_audio_urls | length == 1' "$WORK/requests.jsonl" >/dev/null 2>&1 \
+  && pass "reference_audio_urls carries the supplied celebration clip" \
+  || fail "reference_audio_urls missing"
+jq -e '.input.aspect_ratio == "16:9" and .input.resolution == "768P"' "$WORK/requests.jsonl" >/dev/null 2>&1 \
+  && pass "aspect_ratio 16:9 and resolution 768P" || fail "aspect/resolution wrong"
+jq -e '.input.duration | type == "number"' "$WORK/requests.jsonl" >/dev/null 2>&1 \
+  && pass "duration is a whole number, not a string" || fail "duration is not numeric"
+
+echo "=== 2. no public picture: first attempt is the H3 text route ==="
+write_state norefs
+rc=$(run_script)
+[[ "$rc" == "0" ]] && pass "no-reference run exits 0" || { fail "no-reference run exited $rc"; tail -6 "$WORK/run.out"; }
+first_model=$(head -1 "$WORK/requests.jsonl" | jq -r '.model // empty')
+[[ "$first_model" == "minimax-h3/text-to-video" ]] && pass "first request is minimax-h3/text-to-video" \
+  || fail "first request model was '$first_model'"
+if check_requests_against_registry > "$WORK/reg2.out" 2>&1; then pass "text route fields match the registry"
+else fail "text route fields did not match"; cat "$WORK/reg2.out"; fi
+
+echo "=== 3. operator override keeps the old order (2x named model, then veo3_fast) ==="
+# Overriding to an H3 route must skip the reference route even when pictures exist,
+# and the ladder must still end on veo3_fast: with every job failing, the script walks
+# all three attempts (override, override, veo3_fast) and the log names the third.
+write_state override
+: > "$LOG"
+echo hard-fail > "$MODE_FILE"
+rc=$(run_script ZHC_CELEBRATION_VIDEO_MODEL=minimax-h3/text-to-video)
+echo success > "$MODE_FILE"
+[[ "$rc" != "0" ]] && pass "override run with every job failing exits non-zero (soft-fail kept)" \
+  || fail "override run exited 0 despite every job failing"
+first_model=$(head -1 "$WORK/requests.jsonl" | jq -r '.model // empty')
+[[ "$first_model" == "minimax-h3/text-to-video" ]] && pass "override is honoured on attempt 1 (reference route skipped)" \
+  || fail "override ignored: '$first_model'"
+grep -q 'attempt 3: falling back to veo3_fast' "$LOG" \
+  && pass "override keeps veo3_fast as the last attempt" \
+  || fail "override no longer falls back to veo3_fast: $(grep -c 'attempt' "$LOG") attempt lines"
+# Field TYPES per builder: the H3 builder passes a JSON number, the Gemini builder a JSON string
+# (Gemini Omni's schema enum is ["4","6","8","10"], and KIE answers 4xx to a number).
+h3_builder=$(sed -n '/^build_request_h3()/,/^}/p' "$TARGET")
+gem_builder=$(sed -n '/^build_request_gemini_omni()/,/^}/p' "$TARGET")
+printf '%s' "$h3_builder" | grep -q -- '--argjson dur' \
+  && pass "H3 builder passes duration as a number (--argjson)" \
+  || fail "H3 builder no longer passes duration as a number"
+printf '%s' "$gem_builder" | grep -q -- '--arg dur' \
+  && pass "Gemini builder still passes duration as a string (--arg)" \
+  || fail "Gemini builder no longer passes duration as a string"
+
+echo "=== 4. prompt passes the adapter's own length rule ==="
+for m in minimax-h3/reference-to-video minimax-h3/text-to-video; do
+  out=$(KIE_POLICY_ROOT="$POLICY_ROOT" timeout 90 python3 "$ADAPTER" prompt-budget \
+        --model "$m" --check --prompt-file "$REPO/37-zhc-closeout/templates/minimax-h3-prompt.txt" \
+        --mode active --json 2>/dev/null)
+  st=$(printf '%s' "$out" | jq -r '.data.status // empty')
+  ex=$(printf '%s' "$out" | jq -r '.data.exit_code // empty')
+  [[ "$st" == "PASS" && "$ex" == "0" ]] && pass "adapter prompt-budget PASS for $m" \
+    || fail "adapter prompt-budget '$st' (exit $ex) for $m: $(printf '%s' "$out" | jq -r '.error.msg // empty')"
+done
+chars=$(KIE_POLICY_ROOT="$POLICY_ROOT" python3 -c "
+import sys; sys.path.insert(0,'$REPO/shared-utils'); import prompt_policy as p
+print(p.count_text(open('$REPO/37-zhc-closeout/templates/minimax-h3-prompt.txt').read()))")
+if [[ "$chars" -ge 5600 && "$chars" -le 6800 ]]; then pass "prompt is $chars chars (inside 5,600-6,800)"
+else fail "prompt is $chars chars, outside 5,600-6,800"; fi
+
+# The OLD prompt is the control: it must still fail the H3 rule, or the check proves nothing.
+out=$(KIE_POLICY_ROOT="$POLICY_ROOT" timeout 90 python3 "$ADAPTER" prompt-budget \
+      --model minimax-h3/reference-to-video --check --prompt-file "$REPO/37-zhc-closeout/templates/veo-prompt.txt" \
+      --mode active --json 2>/dev/null)
+st=$(printf '%s' "$out" | jq -r '.data.status // empty')
+[[ "$st" == "BELOW_FLOOR" ]] && pass "control: the old 2,011-char prompt is still refused (BELOW_FLOOR)" \
+  || fail "control failed: old prompt returned '$st', expected BELOW_FLOOR"
+
+echo
+echo "PASS=$PASS FAIL=$FAIL"
+[[ "$FAIL" -eq 0 ]] && { echo "ALL TESTS PASSED"; exit 0; } || { echo "SOME TESTS FAILED"; exit 1; }
diff --git a/37-zhc-closeout/skill-version.txt b/37-zhc-closeout/skill-version.txt
index 370aabeef..e9258bca3 100644
--- a/37-zhc-closeout/skill-version.txt
+++ b/37-zhc-closeout/skill-version.txt
@@ -1 +1 @@
-v13.2.23
+v13.2.24
diff --git a/37-zhc-closeout/templates/minimax-h3-prompt.txt b/37-zhc-closeout/templates/minimax-h3-prompt.txt
new file mode 100644
index 000000000..9eba95b84
--- /dev/null
+++ b/37-zhc-closeout/templates/minimax-h3-prompt.txt
@@ -0,0 +1,34 @@
+An eight-second cinematic celebration film for "{{COMPANY_NAME}}", an {{INDUSTRY}} business, marking the launch of their zero-human AI workforce led by their own agent, {{AGENT_NAME}}, and delivered to {{OWNER_NAME}} as the closing beat of a completed build.
+
+PURPOSE AND TONE
+This is not a generic corporate bumper. It is the last thing {{OWNER_NAME}} sees after a company was built for them, so it must feel like a handmade gift rather than an advertisement. The tone is quiet, confident, expensive and personal: the calm of a room after a job well done, not the noise of a launch party. Every choice below serves that register. Treat the film as a single continuous camera move through one believable space, with deliberate restraint at every step.
+
+VISUAL TREATMENT
+Premium corporate aesthetic, closer to an Apple keynote film or a Bloomberg brand spot than to stock footage. Photoreal, cinematic, shot on a fast prime lens at a shallow depth of field, with gentle anamorphic bloom on highlights and a fine, natural film grain. Camera work stays smooth and motivated: one slow, deliberate dolly-in with a barely perceptible lateral drift, no handheld shake, no whip pans, no jump cuts, no snap zooms, no speed ramps. Light-on-dark colour grade throughout: deep, clean blacks, warm gold and amber highlights, soft champagne skin tones on the light, and a restrained cool blue in the shadows for depth. No neon, no saturated magenta, no teal-and-orange cliché, no lens flares heavier than a faint bloom. Keep the frame uncluttered: at most one subject of attention at any moment, generous negative space, and a horizon line held steady.
+
+SETTING
+Open inside a quiet, elegant interior at dawn: a long dark-stone table, a tall window with soft pre-dawn light, a warm pool of practical light from a single low lamp, and a deep, out-of-focus background. The space should read as tasteful and real, not as a render: subtle dust in the light beam, a faint reflection on the table surface, believable materials. Nothing branded, nothing readable on screen except the two lines of type named below.
+
+NARRATIVE ARC (zero to eight seconds, timed to the frame)
+Zero to two seconds: the film opens already inside the room, close on the surface of the table, the camera beginning its slow push. Golden light rakes across the stone. The mood is calm, purposeful and victorious. No people, no motion in frame except the light and a slow drift of airborne dust.
+Two to five seconds: the camera continues its single move and, above the table, a workforce comes online as abstract light. Departmental nodes ignite one at a time in a soft hierarchical formation, growing from a single root into an elegant branching tree of warm gold points and hairline connecting filaments. Each ignition lands on its own beat; the tree fills gradually, never all at once. Beneath and behind it, a fine particle field of dim points drifts and slowly dissolves. There are no human figures, no robots, no faces and no hands: only composed data-art that reads as organised capability.
+Five to seven seconds: the tree settles and the camera eases to its final framing. A single line of type fades in with a slow, even dissolve, in a clean premium sans-serif, in warm white: "Your zero-human workforce. Built for {{OWNER_NAME}}." The type holds steady, perfectly centred, with comfortable margins.
+Seven to eight seconds: the tree dims to embers and the closing mark arrives: if a client logo was supplied as an image reference, composite that logo, centred and clean, on a dark background, at a modest size with generous breathing room around it. If no logo was supplied, end instead on the company name "{{COMPANY_NAME}}" set in the same premium sans-serif. Hold for a beat, then a gentle fade to black. The film ends fully black, with no lingering frame.
+
+LOGO AND BRAND HANDLING
+Any logo supplied in the image references belongs to the client, {{COMPANY_NAME}}. Use that exact artwork, unmodified: do not redraw it, do not recolour it, do not place it on a busy background, do not stretch or crop it, and never substitute any other wordmark or any agency mark. Composite it only in the closing frame, centred and clean. The org-chart reference image is guidance for composition and brand colour only; its structure may inform the tree of nodes, but no text from it should appear in the film.
+
+TYPOGRAPHY
+One typeface family only: a modern premium sans-serif with true geometric forms and generous letter spacing. Two lines maximum in the entire film, as named in the arc. No all-caps shouting, no drop shadows, no outlines, no gradients on the letterforms, no motion on the text beyond a slow even opacity dissolve.
+
+AUDIO
+A single restrained orchestral bed: warm low strings and a gentle sustained pad, a soft low percussion pulse that enters around the two-second mark, and one subtle whoosh or swell as the tree completes at about five seconds, resolving into a calm, wide chord and a soft tail that ends with the picture. Think a quiet Hans Zimmer interlude rather than a climax. Mix is warm and close, no distortion, no EDM beat, no stock-library cheerfulness. No voiceover, no lyrics, no spoken word, no sound effects other than the single transition swell. The audio must be present and audible from the first frame, must rise slightly through the node ignition, and must finish softly with the fade to black rather than cutting off abruptly.
+
+WHAT TO AVOID
+Stock-footage office scenes, handshakes, whiteboards and lanyards; cartoonish or humanoid robots; artificial-intelligence tropes such as binary code rain, glowing robot eyes, brain outlines, circuit-board patterns or humanoid silhouettes; crowds of people; text-heavy frames; busy multi-element compositions; hard cuts; spinning logos; generic upbeat corporate music; anything that looks like a cheap web banner, a template, a slideshow or a video-game cutscene; visible watermarks; garbled or misspelled lettering; any wordmark that is not the client's supplied logo.
+
+DELIVERABLE
+A finished, polished eight-second film in sixteen-by-nine landscape, suitable for a phone preview and a web player. The picture must be sharp on the type, clean in the blacks, free of banding, and free of flicker. The first frame should already be beautiful, since it will be seen as a still thumbnail, and the last frame should be pure black.
+
+TARGET
+{{OWNER_NAME}} should feel they have just received something premium, deliberate and serious, made specifically for their company and their name: not a gimmick, not a template, and not an advert. If a viewer cannot tell how the film was made, it is right. If they can see the machinery, it is wrong.
diff --git a/75-drama-song-ad-factory/CHANGELOG.md b/75-drama-song-ad-factory/CHANGELOG.md
index 350a0d8b1..207ab3f43 100644
--- a/75-drama-song-ad-factory/CHANGELOG.md
+++ b/75-drama-song-ad-factory/CHANGELOG.md
@@ -4,6 +4,10 @@ All notable changes to this skill are documented here. The version of
 record is `skill-version.txt` (kept in agreement with the `SKILL.md`
 frontmatter `version:` field).
 
+## v2.9.225 - 2026-12-07 - the unsupported-architecture preflight test derives the host architecture
+
+- `scripts/core/intake_preflight/test_preflight_capability_derivation.py`, check `incompatibility named precisely`: it looked for the raw `platform.machine()` string in the message, but the preflight names the host by its canonical architecture (`aarch64` -> `arm64`, `amd64`/`x64` -> `x86_64`). On Linux arm64 (Docker on Apple silicon) the message says `linux/arm64` and the test looked for `aarch64`, so it failed on a correct message; it only passed on hosts whose raw name is already canonical (macOS, Linux x86_64). The test now derives the host architecture itself, supports only a real architecture that is guaranteed not to be this host's for its negative case, and requires `<platform>/<arch>` in the message plus a new check that the message names the supported set (`supported: <platforms> x <arch>`). No production code changed. Proof: passes with `machine()` forced to `arm64`, `x86_64`, `aarch64` and `amd64`; the old check fails on `aarch64` and `amd64`; dropping the architecture or the supported set from the message makes the new checks fail.
+
 ## v2.9.224 - 2026-12-06 - one reader for the client's plain yes; a constituent-held song no longer blocks the run (DEC6 F6, F4)
 
 - `scripts/core/client_yes.py` (DEC6 F6): the ONE reader of the client's plain yes, used by every Skill 75 gate that asks the client to approve something (script and lyrics, character bible, storyboard, final recap). A yes word or thumbs-up with no question mark and no change word is a yes; "ok but make it shorter" and "approve, change the ending" are edit requests; "not yet" / "no" / "wait" / "he said approve it" decide nothing; "no changes" and "as is" stay yes. Each gate keeps its own context screens. Tests: `scripts/core/test_dec6_F6_client_yes.py` (6 tests, 42 replies at all four gates, empty-HOME green) plus the two forced test re-buckets whose old never-a-go lists asserted the words the card reverses.
diff --git a/75-drama-song-ad-factory/SKILL.md b/75-drama-song-ad-factory/SKILL.md
index b3100f567..6c240c625 100644
--- a/75-drama-song-ad-factory/SKILL.md
+++ b/75-drama-song-ad-factory/SKILL.md
@@ -1,7 +1,7 @@
 ---
 name: drama-song-ad-factory
 description: End-to-end drama-song advertisement factory on OpenClaw: a sung direct-response story (twelve-beat drama song) carried through intake, preflight, storyboard, shot planning, KIE music/lyric/vocal generation (Suno via Skill 68's createTask contract), timed film assembly (FFmpeg), independent music/timing/QC gates, Command Center ad-campaigns delivery, delivery variants and retake management. Standard-library Python control layer with transactional state, spend ledger with recorded ceilings, bounded worker leases and fail-closed recovery. Same canonical methodology and control CLI as the Claude-Nine / Claude Code distribution (999-setup .claude/skills/drama-song-ad-factory) — one skill folder per runtime, shared core, shared exit codes, no bypass of a failed shared guard. Use when asked to produce a drama song ad or song-driven video ad, or to run intake, preflight, resume or QC gates for an existing drama-song campaign run. Not for motion graphics (use motion-video-plus), plain AI video generation (use 67-kie-video), or landing pages (use blackceo-signature-page).
-version: v2.9.224
+version: v2.9.227
 priority: MEDIUM
 ---
 # Drama Song Ad Factory (Skill 75)
diff --git a/75-drama-song-ad-factory/scripts/core/character_bible/character_approval.py b/75-drama-song-ad-factory/scripts/core/character_bible/character_approval.py
index acf46f4a6..d14751219 100644
--- a/75-drama-song-ad-factory/scripts/core/character_bible/character_approval.py
+++ b/75-drama-song-ad-factory/scripts/core/character_bible/character_approval.py
@@ -437,6 +437,49 @@ def card_text(entry, index, total, revision):
 INSTRUCTION = ('Say "approve" if they look right, or tell me what to change '
                'and I will send new pictures.')
 
+#: DEC6 F7: the same pictures, sent as a NOTICE when the client did not ask to
+#: approve them (CHECKPOINTS option 2 or 3). Nothing is held; a change asked
+#: for here is still a revision request and is applied the usual way.
+NOTICE = ('These are the character pictures I am using. Tell me if you want '
+          'changes and I will send new pictures.')
+
+#: The SCRIPT APPROVAL card question (script_approval.QUESTION_ID). CHECKPOINTS
+#: (S75-006) is not recorded itself; its expansion is, and the pair of saved
+#: answers IS the checkpoint: 1 = storyboard Yes + script Yes, 2 = storyboard
+#: Yes + script No, 3 = both No.
+_SCRIPT_QUESTION = "script"
+
+def wants_approval(run_dir):
+    """Did this client ask to approve the character pictures?
+
+    Mirrors ``storyboard_director.approval_runner.wants_approval``, which reads
+    the client's own card answer and never a default. The two saved answers
+    name the checkpoint (see ``_SCRIPT_QUESTION``); only "Everything" asked to
+    see every artifact, so only that choice holds the pictures. A missing,
+    corrupt or unreadable answer HOLDS: an approval the client asked for is
+    never skipped on an unknown.
+    """
+    try:
+        try:
+            from storyboard_director import approval_runner as _AR
+        except ImportError:
+            from scripts.core.storyboard_director import approval_runner as _AR
+        if not _AR.wants_approval(run_dir):
+            return False                 # storyboard No: checkpoint 2 or 3
+    except Exception:  # noqa: BLE001 - an unreadable answer is never permission
+        return True
+    try:
+        try:
+            from script_approval import card_answers as _CA
+        except ImportError:
+            from scripts.core.script_approval import card_answers as _CA
+        st = _CA.load(run_dir)
+        if st.get("state") != _CA.OK:
+            return True
+        return _CA.decision(st, _SCRIPT_QUESTION)["state"] == _CA.YES
+    except Exception:  # noqa: BLE001 - an unreadable answer is never permission
+        return True
+
 
 def chat_sink(run_dir, target=None, channel=None, sender=None):
     """The conversation sink for ``present``: each character card goes out as
@@ -525,7 +568,7 @@ def _presentation_state(run_dir):
     return rec if isinstance(rec, dict) else None
 
 
-def _save_presentation(run_dir, doc, cards, attachments, envelope, sent):
+def _save_presentation(run_dir, doc, cards, attachments, envelope, sent, notice=False):
     """The versioned presentation record. The version is CONTENT-versioned:
     it bumps only when the presented bytes (card text + image hashes) change,
     so unchanged character images keep one presentation and one approval."""
@@ -543,12 +586,12 @@ def _save_presentation(run_dir, doc, cards, attachments, envelope, sent):
                             for a in attachments},
            "message_sha256": [sha256_text(c["text"]) for c in cards],
            "origin": origin_of(run_dir), "envelope_sha256": (envelope or {}).get("sha256"),
-           "sent": bool(sent), "at": time.time()}
+           "sent": bool(sent), "notice": bool(notice), "at": time.time()}
     _write_json(os.path.join(run_dir, PRESENTATION_NAME), rec)
     return rec
 
 
-def present(run_dir, send=None, run_id=""):
+def present(run_dir, send=None, run_id="", notice=False):
     """Present every character card with its actual reference pictures in the
     ORIGINATING conversation.
 
@@ -558,6 +601,11 @@ def present(run_dir, send=None, run_id=""):
     envelope is built and queued in the durable outbox FIRST (prepared/queued
     are not sent), then delivered. Returns
     {"outcome", "messages", "attachments", "envelope", "presentation"}.
+
+    ``notice=True`` (DEC6 F7): the client chose not to approve character
+    pictures, so the same cards go out as a notice -- the instruction becomes
+    "tell me if you want changes" and the approval state recorded is not
+    pending. No hold follows.
     """
     doc = load_bible(run_dir)
     if doc is None:
@@ -565,6 +613,12 @@ def present(run_dir, send=None, run_id=""):
     # the pictures first: a missing picture refuses by name (IMAGE_MISSING),
     # never as a placeholder and never as a bare path
     cards, attachments = presentation_pieces(doc)
+    if notice:
+        last = cards[-1]["text"]
+        if last.endswith(INSTRUCTION):
+            cards[-1]["text"] = last[:-len(INSTRUCTION)] + NOTICE
+        else:
+            cards[-1]["text"] = last + "\n\n" + NOTICE
     r = ready(run_dir)
     if not r["ready"]:
         raise ApprovalError("INPUTS_NOT_STABLE", "; ".join(r["missing"]))
@@ -577,8 +631,9 @@ def present(run_dir, send=None, run_id=""):
             origin.get("tenant_id", ""), "character-bible", ARTIFACT_KIND,
             doc.get("revision") or 1, origin,
             text="\n\n".join(c["text"] for c in cards),
-            attachments=attachments, approval_state=PENDING,
-            allowed_actions=("approve", "revise"))
+            attachments=attachments,
+            approval_state="not-required" if notice else PENDING,
+            allowed_actions=("revise",) if notice else ("approve", "revise"))
         DO.Outbox(run_dir).enqueue(envelope)
     sent = False
     if send is not None:
@@ -598,7 +653,8 @@ def present(run_dir, send=None, run_id=""):
                              receipt={"ok": True, "via": "direct-chat-send"})
             except Exception:  # noqa: BLE001 - bookkeeping never hides a delivered send
                 pass
-    rec = _save_presentation(run_dir, doc, cards, attachments, envelope, sent)
+    rec = _save_presentation(run_dir, doc, cards, attachments, envelope, sent,
+                             notice=notice)
     return {"outcome": "waiting", "reason": "character-cards-presented",
             "messages": [c["text"] for c in cards],
             "attachments": [(a.get("caption"), a["path"]) for a in attachments],
@@ -648,7 +704,8 @@ def _pending_approvals(run_dir):
     pending = []
     pres = _presentation_state(run_dir)
     rec = approval_record(run_dir)
-    if pres is not None and not (rec and rec.get("status") == APPROVED):
+    if (pres is not None and not (rec and rec.get("status") == APPROVED)
+            and wants_approval(run_dir)):
         pending.append("character-bible")
     for name, key in (("creative/script-approval.json", "script"),
                       ("song-choices/state.json", "song"),
@@ -771,6 +828,10 @@ def check(run_dir, need=LOCK_IMAGE, bible=None):
         return None                      # no character work: nothing to gate
     rec = approval_record(run_dir)
     if not rec or rec.get("status") != APPROVED:
+        if not wants_approval(run_dir):
+            # DEC6 F7: the client chose not to approve character pictures
+            # (CHECKPOINTS option 2 or 3), so there is no approval to wait for.
+            return None
         return {"reason_code": REASON_REQUIRED,
                 "detail": "the character bible is not approved yet; locked "
                           "character references may not feed dependent work"}
@@ -930,8 +991,21 @@ def run_stage(run_dir, send=None, reply=None, apply_edit=None):
     if reply is None:
         pres = _presentation_state(run_dir)
         if pres is not None and pres.get("sent"):
+            if pres.get("notice") and not wants_approval(run_dir):
+                # DEC6 F7: a notice never holds. The cards went out once; the
+                # run continues exactly as the storyboard does on a No.
+                return {"outcome": "go", "reason": "character-approval-not-asked",
+                        "messages": []}
             return {"outcome": "waiting", "reason": "awaiting-client-reply",
                     "messages": []}
+        if not wants_approval(run_dir):
+            # DEC6 F7: checkpoint 2 or 3. Send the pictures as a notice and
+            # continue; the client can still ask for changes from the message.
+            p = present(run_dir, send=send, notice=True)
+            return {"outcome": "go", "reason": "character-approval-not-asked",
+                    "messages": p.get("messages", []),
+                    "attachments": p.get("attachments", []),
+                    "presentation": p.get("presentation")}
         p = present(run_dir, send=send)
         return {"outcome": "waiting", "reason": p.get("reason"),
                 "messages": p.get("messages", []),
@@ -958,7 +1032,14 @@ def run_stage(run_dir, send=None, reply=None, apply_edit=None):
             return {"outcome": "blocked",
                     "problems": ["the revision produced no characters"]}
         save_bible(run_dir, new)
-        p = present(run_dir, send=send)
+        hold = wants_approval(run_dir)
+        p = present(run_dir, send=send, notice=not hold)
+        if not hold:
+            # DEC6 F7: still no hold -- the revision went out as a fresh notice.
+            return {"outcome": "go", "reason": "revised-and-noticed",
+                    "messages": p.get("messages", []),
+                    "attachments": p.get("attachments", []),
+                    "presentation": p.get("presentation")}
         return {"outcome": "waiting", "reason": "revised-and-presented",
                 "messages": p.get("messages", []),
                 "attachments": p.get("attachments", []),
diff --git a/75-drama-song-ad-factory/scripts/core/choice_card/intake_card/intake_card.py b/75-drama-song-ad-factory/scripts/core/choice_card/intake_card/intake_card.py
index 3232912a8..4ba39a179 100644
--- a/75-drama-song-ad-factory/scripts/core/choice_card/intake_card/intake_card.py
+++ b/75-drama-song-ad-factory/scripts/core/choice_card/intake_card/intake_card.py
@@ -972,6 +972,25 @@ def _ai_setup_remembered(client_dir):
         return None
 
 
+def _registry_setup():
+    """The pair the registry recommends, applied when this box has none saved
+    (DEC6 F8, gate A2: the client is never asked which AI setup to use).
+
+    None when ``ai_models`` cannot be read, so the recap falls back to the
+    screen's own first option instead of inventing a pair."""
+    try:
+        from choice_card.intake_card import ai_models as AM
+    except ImportError:
+        _loud("warn", "AI_SETUP_UNAVAILABLE",
+              "ai_models could not be imported; no default AI setup applies.")
+        return None
+    try:
+        return AM.recommended()
+    except (KeyError, ValueError, AttributeError) as e:
+        _loud("warn", "AI_SETUP_UNREADABLE", str(e))
+        return None
+
+
 def _default_row(q, purpose_n=None, client_dir=None):
     """The default a recap line shows for a defaulted screen: {"n", "text", ...}."""
     if q["id"] == "model":
@@ -984,11 +1003,15 @@ def _default_row(q, purpose_n=None, client_dir=None):
         return {"n": 1, "text": q.get("default_text", "none yet - send them any time"),
                 "id": q["id"]}
     if q["id"] == "models":
-        saved = _ai_setup_remembered(client_dir)
-        if saved:
-            return {"n": 1, "value": dict(saved), "id": q["id"],
-                    "text": "%s builds, %s checks" % (_plain_label(saved["build"]),
-                                                      _plain_label(saved["check"]))}
+        #: DEC6 F8 (gate A2): the client is never asked which AI setup to use.
+        #: This box's saved pair wins; with none saved the registry's own
+        #: recommended pair applies silently, so the recap line carries the
+        #: pair the run will really bind, not an option label.
+        pair = _ai_setup_remembered(client_dir) or _registry_setup()
+        if pair:
+            return {"n": 1, "value": dict(pair), "id": q["id"],
+                    "text": "%s builds, %s checks" % (_plain_label(pair["build"]),
+                                                      _plain_label(pair["check"]))}
         return {"n": 1, "text": q["options"][0][0], "id": q["id"]}
     return {"n": 1, "text": q.get("default_text", ""), "id": q["id"]}
 
@@ -1060,13 +1083,18 @@ def _shaped(qs, answers, client_dir=None):
     MODELS and the rest keep the order they already had; AGNES sits after VIDEO
     STYLE unless the client already said no, and only while the chosen length is
     one Agnes can make. The screen that is not asked one by one -- the video
-    model, the shape, the photos and a saved AI setup -- rides at the END,
-    marked ``defaulted``, so the recap can number it and the client can change
-    it. The conditional ids are stripped before the rebuild, so shaping twice
-    on the same answers gives the same list.
+    model, the AI setup, the shape and the photos -- rides at the END, marked
+    ``defaulted``, so the recap can number it and the client can change it.
+    DEC6 F8 (gate A2): the AI setup is never asked at all; the registry's pair
+    applies silently. The conditional ids are stripped before the rebuild, so
+    shaping twice on the same answers gives the same list.
     """
-    base = [q for q in qs if q["id"] not in _CONDITIONAL_IDS and not q.get("defaulted")]
-    tail = [q for q in qs if q.get("defaulted")]
+    base = [q for q in qs if q["id"] not in _CONDITIONAL_IDS
+            and not q.get("defaulted") and q["id"] != "models"]
+    #: DEC6 F8 (gate A2): AI MODELS is a recap line on EVERY card this flow
+    #: shapes -- a saved pair, or the registry's pair, applied silently.
+    tail = [dict(q, defaulted=True) if q["id"] == "models" else q
+            for q in qs if q.get("defaulted") or q["id"] == "models"]
     out, pos = [], {}
 
     def place(q):
@@ -1091,8 +1119,9 @@ def _shaped(qs, answers, client_dir=None):
                 place(q)
             continue
         if qid == "models":
-            if _ai_setup_remembered(client_dir) is None:
-                place(q)
+            #: DEC6 F8 (gate A2): the client is never asked which AI setup to
+            #: use. The registry's pair applies silently and the screen rides
+            #: on the recap as a default line (see the tail below).
             continue
         if qid == "length":
             #: EPISODE LENGTH for a campaign is the LENGTH question in its own
@@ -1128,8 +1157,8 @@ def _shaped(qs, answers, client_dir=None):
             if purpose_n in _SHAPE_PURPOSES:
                 place(q)
         elif q["id"] == "models":
-            if _ai_setup_remembered(client_dir) is not None:
-                place(q)
+            #: DEC6 F8 (gate A2): a recap line on every shaped card.
+            place(q)
         else:
             place(q)
     return out
diff --git a/75-drama-song-ad-factory/scripts/core/choice_card/intake_card/test_dec6_F8_ai_setup_not_asked.py b/75-drama-song-ad-factory/scripts/core/choice_card/intake_card/test_dec6_F8_ai_setup_not_asked.py
new file mode 100644
index 000000000..d6472c018
--- /dev/null
+++ b/75-drama-song-ad-factory/scripts/core/choice_card/intake_card/test_dec6_F8_ai_setup_not_asked.py
@@ -0,0 +1,113 @@
+#!/usr/bin/env python3
+"""DEC6 F8 (gate A2): the client is never asked which AI setup to use.
+
+On a box with no saved model pair the card walk asks one fewer question, the
+registry's recommended pair applies silently, and the recap shows the line.
+
+Run: python3 -m pytest -q test_dec6_F8_ai_setup_not_asked.py
+"""
+# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
+import importlib.util as _s75u, os as _s75o
+_s75p = _s75o.path.abspath(__file__)
+while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
+    _s75p = _s75o.path.dirname(_s75p)
+_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
+if _s75o.path.isfile(_s75f):
+    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
+    _s75m = _s75u.module_from_spec(_s75s)
+    _s75s.loader.exec_module(_s75m)
+    _s75m.ensure_armed()
+del _s75u, _s75o
+# --- end s75 test isolation ---
+import contextlib
+import io
+import os
+import sys
+import tempfile
+
+HERE = os.path.dirname(os.path.abspath(__file__))
+sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
+from choice_card.intake_card import intake_card as IC  # noqa: E402
+from choice_card.intake_card import ai_models as AM    # noqa: E402
+
+ASK = "Which AI setup should work on your video?"
+
+#: One reply per ASKED screen of the purpose-flow card, in ask order. The OFFER
+#: reply carries the web address, so the address screen is never asked -- the
+#: same shape a real client reply has (S75-006 step 2).
+REPLIES = ["1", "My course, https://example.com/course", "Women 35-55",
+           "Tasha, a 40-year-old braider, in a denim apron",
+           "1", "recommended", "1", "1", "1", "$25"]
+
+
+def _empty_box():
+    """A client folder with no saved AI setup: a fresh fixture box."""
+    return os.path.join(tempfile.mkdtemp(prefix="dec6-f8-"), "client")
+
+
+def _walk(client_dir):
+    """Every message the client sees while walking the purpose-flow card.
+
+    The purpose-flow card is the one a NEW run is asked with; it is shaped
+    from the answers so far, which is why each turn re-shapes the list."""
+    replies = REPLIES
+    return [IC.conversation(replies[:i], purpose_flow=True,
+                            client_dir=client_dir)["message"]
+            for i in range(len(replies) + 1)]
+
+
+def test_no_saved_pair_never_asks_the_ai_setup_question():
+    box = _empty_box()
+    assert IC._ai_setup_remembered(box) is None, "fixture box must have no saved pair"
+    assert AM.remembered_setup(box) is None
+    asked = [m for m in _walk(box) if ASK in m]
+    assert asked == [], asked
+
+
+def test_one_fewer_question_than_the_same_walk_with_the_screen_restored():
+    """The count proof: the AI setup screen is off the ask list, and only it."""
+    box = _empty_box()
+    with_screen = IC._shaped(IC.QUESTIONS, [], box)
+    restored = [dict(q, defaulted=False) if q["id"] == "models" else q
+                for q in with_screen]
+    assert len(IC.askable(restored)) == len(IC.askable(with_screen)) + 1
+
+
+def test_the_recap_carries_the_line_with_the_registry_pair():
+    box = _empty_box()
+    recap = IC.conversation(REPLIES, purpose_flow=True,
+                            client_dir=box)["message"]
+    assert "AI setup: " in recap, recap
+    rec = AM.recommended()
+    assert ("AI setup: %s builds, %s checks" %
+            (IC._plain_label(rec["build"]), IC._plain_label(rec["check"]))) in recap, recap
+
+
+def test_the_silent_default_records_the_pair_the_run_will_bind():
+    """Nothing for the client to answer: the default IS a real, checked pair."""
+    box = _empty_box()
+    st = IC.conversation(REPLIES, purpose_flow=True, client_dir=box)
+    qs = IC._shaped(IC.QUESTIONS, st["answers"], box)
+    rec_qs, rec_ans = IC._record_lists(st["answers"], qs, box, {})
+    row = dict(zip((q["id"] for q in rec_qs), rec_ans))["models"]
+    assert row.get("value") == AM.recommended(), row
+    assert AM.check_result(row["value"]["build"], row["value"]["check"])["ok"]
+
+
+def test_a_saved_pair_still_wins_and_is_still_never_asked():
+    box = _empty_box()
+    os.makedirs(box, exist_ok=True)
+    saved = AM.recommended()
+    AM.remember_setup(box, saved)
+    assert IC._ai_setup_remembered(box) == saved
+    assert [m for m in _walk(box) if ASK in m] == []
+    recap = IC.conversation(REPLIES, purpose_flow=True,
+                            client_dir=box)["message"]
+    assert "AI setup: " in recap, recap
+
+
+def test_the_frozen_legacy_card_keeps_every_screen_it_was_asked_with():
+    """A resumed run is replayed as it was; F8 never migrates it."""
+    assert "models" in [q["id"] for q in IC.LEGACY_QUESTIONS]
+    assert not any(q["id"] == "models" and q.get("defaulted")
+                   for q in IC.LEGACY_QUESTIONS)
diff --git a/75-drama-song-ad-factory/scripts/core/choice_card/intake_card/test_purpose_agnes.py b/75-drama-song-ad-factory/scripts/core/choice_card/intake_card/test_purpose_agnes.py
index 2b2cb8314..16946c461 100644
--- a/75-drama-song-ad-factory/scripts/core/choice_card/intake_card/test_purpose_agnes.py
+++ b/75-drama-song-ad-factory/scripts/core/choice_card/intake_card/test_purpose_agnes.py
@@ -161,11 +161,15 @@ def test_purpose_is_first_and_carries_its_own_wording():
 
 def test_each_purpose_gets_the_right_follow_up_and_the_right_lengths():
     # choice 1: EPISODE LENGTH is the length question, in LENGTH's own slot
+    # DEC6 F8: AI MODELS no longer sits in the asked list (it rides the recap as
+    # a defaulted line), so the asked neighbour LENGTH's own slot points to is
+    # MUSIC -- the screen that follows it where LENGTH used to be.
     camp, _ = _plan(purpose=1)
     ids = _ids(camp)
     assert ids[0] == "purpose"
     assert "episode_length" in ids and "length" not in ids
-    assert ids.index("episode_length") == ids.index("models") + 1
+    assert ids.index("episode_length") == ids.index("music") - 1
+    assert ids.index("models") > ids.index("spend")   # AI MODELS: a recap line, not an asked screen
     assert _labels(camp, "episode_length") == [
         "60 seconds", "90 seconds", "2 minutes", "3 minutes", "5 minutes"]
     assert "shape" in ids
diff --git a/75-drama-song-ad-factory/scripts/core/choice_card/video_models/test_video_models.py b/75-drama-song-ad-factory/scripts/core/choice_card/video_models/test_video_models.py
index d26b5d337..4b2a5d487 100644
--- a/75-drama-song-ad-factory/scripts/core/choice_card/video_models/test_video_models.py
+++ b/75-drama-song-ad-factory/scripts/core/choice_card/video_models/test_video_models.py
@@ -41,8 +41,32 @@ NAMES = ["MiniMax H3", "Seedance 2.5", "Seedance 2.0 Mini", "Google Veo 3.1"]
 #: line, opened only by replying its number. The client folder below answers
 #: AGNES "no" and remembers this computer's AI setup, so neither extra screen is
 #: asked. Both line numbers come off the card, never from a count.
-LENGTH_N = [q["id"] for q in IC.QUESTIONS].index("length") + 1
-MODEL_N = [q["id"] for q in IC.QUESTIONS].index("model") + 1
+#: DEC6 F8 (gate A2): the AI setup is never asked and rides the recap as the
+#: default line right above VIDEO MODEL, so the recap number is read off the
+#: card the campaign just rendered, in its own order.
+
+def _recap_n(recap, marker):
+    """A recap line's number, found by its label on the rendered card."""
+    return next(int(l.split(".", 1)[0]) for l in recap.split("\n")
+                if l.split(".", 1)[0].strip().isdigit() and marker in l)
+
+
+def _campaign(length_reply):
+    """One reply per screen the card asks, in card order (S75-006)."""
+    return ["1", "My course, https://example.com/course", "Women 35-55",
+            "Tasha, 40, locs", length_reply, "1", "1", "1", "$25"]
+
+
+def _model_n(length_reply):
+    """VIDEO MODEL's recap line number on the card of this campaign."""
+    return _recap_n(IC.conversation(_campaign(length_reply), client_dir=CLIENT,
+                                    purpose_flow=True)["message"], "Video model:")
+
+
+def _length_n(length_reply):
+    """EPISODE LENGTH's recap line number on the card of this campaign."""
+    return _recap_n(IC.conversation(_campaign(length_reply), client_dir=CLIENT,
+                                    purpose_flow=True)["message"], "Episode length")
 
 
 def _client_dir():
@@ -56,15 +80,9 @@ def _client_dir():
 CLIENT = _client_dir()
 
 
-def _campaign(length_reply):
-    """One reply per screen the card asks, in card order (S75-006)."""
-    return ["1", "My course, https://example.com/course", "Women 35-55",
-            "Tasha, 40, locs", length_reply, "1", "1", "1", "$25"]
-
-
 def _model_turn(length_reply):
     """The VIDEO MODEL question, opened from its recap line, priced for that length."""
-    return IC.conversation(_campaign(length_reply) + [str(MODEL_N)],
+    return IC.conversation(_campaign(length_reply) + [str(_model_n(length_reply))],
                            client_dir=CLIENT, purpose_flow=True)["message"]
 
 
@@ -151,26 +169,28 @@ def test_question_price_equals_card_with_real_skill_74_registry_prices():
 
 def test_recap_line_is_plain_and_priced():
     """S75-006 / U-GEN425: the recap names the model and its exact price, in plain words."""
-    msg = IC.conversation(_campaign(_length_reply(180)) + [str(MODEL_N), "2"],
+    n = _model_n(_length_reply(180))
+    msg = IC.conversation(_campaign(_length_reply(180)) + [str(n), "2"],
                           client_dir=CLIENT, purpose_flow=True)["message"]
-    recap = [l for l in msg.split("\n") if l.startswith("%d. Video model: " % MODEL_N)]
+    recap = [l for l in msg.split("\n") if l.startswith("%d. Video model: " % n)]
     assert len(recap) == 1, msg
     cents = _expect(*EXPECT["Seedance 2.5"], 180)
     price = "%d.%02d" % (cents // 100, cents % 100)
     #: the WHOLE line, not a prefix of it: a price that merely starts with the
     #: right digits ("$85.715") must fail as surely as a plain line does.
-    expected = "%d. Video model: Seedance 2.5 - about $%s" % (MODEL_N, price)
+    expected = "%d. Video model: Seedance 2.5 - about $%s" % (n, price)
     assert recap[0] == expected, recap[0]
     assert _question_price(_length_reply(180), "Seedance 2.5") == price
 
 
 def test_changing_length_keeps_the_model_and_moves_the_length():
     # the full card at 60 s with Seedance 2.5, then change LENGTH to 3 minutes
+    n, length_n = _model_n(_length_reply(60)), _length_n(_length_reply(60))
     msg = IC.conversation(_campaign(_length_reply(60))
-                          + [str(MODEL_N), "2", str(LENGTH_N), _length_reply(180)],
+                          + [str(n), "2", str(length_n), _length_reply(180)],
                           client_dir=CLIENT, purpose_flow=True)["message"]
-    assert ("%d. Video model: Seedance 2.5" % MODEL_N) in msg, msg
-    assert ("%d. Episode length: 3 minutes" % LENGTH_N) in msg, msg
+    assert ("%d. Video model: Seedance 2.5" % n) in msg, msg
+    assert ("%d. Episode length: 3 minutes" % length_n) in msg, msg
 
 
 # ---- payload tests: lock -> dispatch -> the request Skill 74 would submit ----
@@ -218,7 +238,7 @@ def _dispatch_choice(n, first_frame=None):
     tmp = tempfile.mkdtemp(prefix="vm-")
     state, ledger = os.path.join(tmp, "state.db"), os.path.join(tmp, "spend.db")
     L.init_run(ledger, "run-vm", 10000)
-    IC.conversation(_campaign(_length_reply(60)) + [str(MODEL_N), str(n)], client_dir=CLIENT,
+    IC.conversation(_campaign(_length_reply(60)) + [str(_model_n(_length_reply(60))), str(n)], client_dir=CLIENT,
                     purpose_flow=True, state_store=state, run_id="run-vm")   # the client answers; run state is written
     shot_s = 6 if n == 1 else 8   # H3/Seedance take any whole second; Veo only 4, 6 or 8
     start = (first_frame or "https://example.invalid/start.png") if n == 1 else first_frame
@@ -308,7 +328,7 @@ def test_client_pick_reaches_card_row_and_dispatch_payload_for_every_model():
         assert env["outcome"] == "ok" and sub["model"] == kie and sub["input"]["resolution"] == res, (n, env, sub)
         tmp = tempfile.mkdtemp(prefix="vm-")
         state = os.path.join(tmp, "state.db")
-        IC.conversation(_campaign(_length_reply(60)) + [str(MODEL_N), str(n)], client_dir=CLIENT,
+        IC.conversation(_campaign(_length_reply(60)) + [str(_model_n(_length_reply(60))), str(n)], client_dir=CLIENT,
                         purpose_flow=True, state_store=state, run_id="r")
         text, _ok = CR.render({"length": "60 seconds"}, _fake74, state_store=state, run_id="r")   # no card field: run state decides
         assert "Video model: %s" % row in " ".join(text.split()), text
@@ -317,7 +337,7 @@ def test_client_pick_reaches_card_row_and_dispatch_payload_for_every_model():
 def test_dispatch_stamps_the_chosen_resolution_over_a_wrong_one():
     tmp = tempfile.mkdtemp(prefix="vm-")
     state = os.path.join(tmp, "state.db")
-    IC.conversation(_campaign(_length_reply(60)) + [str(MODEL_N), "2"], client_dir=CLIENT,
+    IC.conversation(_campaign(_length_reply(60)) + [str(_model_n(_length_reply(60))), "2"], client_dir=CLIENT,
                     purpose_flow=True, state_store=state, run_id="r")
     req = {"model": "bytedance/seedance-2-5", "input": {"prompt": "x", "duration": 8, "resolution": "1080p"}}
     assert VM.apply_locked_choice(req, ML.read_locked_model(state, "r"))["input"]["resolution"] == "720p"
diff --git a/75-drama-song-ad-factory/scripts/core/intake_preflight/test_init_handoff_contract.py b/75-drama-song-ad-factory/scripts/core/intake_preflight/test_init_handoff_contract.py
index 3554c5ad1..1e9ee9658 100644
--- a/75-drama-song-ad-factory/scripts/core/intake_preflight/test_init_handoff_contract.py
+++ b/75-drama-song-ad-factory/scripts/core/intake_preflight/test_init_handoff_contract.py
@@ -52,13 +52,14 @@ class InitHandoffContract(unittest.TestCase):
         code, state = self.card("--purpose-flow", "--runtime", "claude-nine")
         self.assertEqual(code, 0, state)
         self.assertEqual(state["question_id"], "purpose")
+        #: DEC6 F8 (gate A2): the AI setup screen is never asked, so the walk
+        #: carries no "models" reply -- the registry's pair applies silently.
         facts = {"purpose": "A video for social media",
                  "where": "Facebook or Instagram - paid ad.",
                  "offer": "A fixture offer", "link": "https://example.com/fixture",
                  "audience": "successful women 45–60 tired of waking up alone",
                  "character": "Christine, a lawyer alone at the New Year's Eve ball drop",
-                 "photos": "Generate the photos", "spend": "$25",
-                 "models": "deepseek-chain builds, opus-chain checks"}
+                 "photos": "Generate the photos", "spend": "$25"}
         for _ in range(40):
             qid = state["question_id"]
             if qid == "recap":
@@ -117,8 +118,13 @@ class InitHandoffContract(unittest.TestCase):
         self.assertEqual({row[2] for row in rows}, {"NOT_STARTED"})
         self.assertEqual({row[0] for row in rows}, {confirmed["run_id"]})
         bindings = json.loads((self.run / "model-bindings.json").read_text())
-        self.assertEqual(bindings["bindings"]["build"]["model_id"], "deepseek-chain")
-        self.assertEqual(bindings["bindings"]["check"]["model_id"], "opus-chain")
+        #: DEC6 F8 (gate A2): the AI setup is never asked; with nothing saved the
+        #: registry's recommended pair applies silently, and that is the pair
+        #: this contract must prove the run binds.
+        self.assertEqual(bindings["bindings"]["build"]["model_id"],
+                         models.recommended()["build"])
+        self.assertEqual(bindings["bindings"]["check"]["model_id"],
+                         models.recommended()["check"])
         self.assertEqual(bindings["attempts"], [])
         from choice_card.intake_card import intake_session as consumer_session
         with mock.patch.object(consumer_session, "ensure_handoff", wraps=consumer_session.ensure_handoff) as handoff:
@@ -129,12 +135,14 @@ class InitHandoffContract(unittest.TestCase):
         self.assertTrue(nxt["data"]["command"])
         dispatch = nxt["data"]["ai_role_bindings"]
         self.assertEqual(dispatch["execution"], "admitted_not_called")
-        for role, alias in (("build", "deepseek-chain"), ("check", "opus-chain"), ("repair", "opus-chain")):
+        for role, alias in (("build", models.recommended()["build"]),
+                            ("check", models.recommended()["check"]),
+                            ("repair", models.recommended()["check"])):
             row = dispatch["roles"][role]
             self.assertEqual(row["call_id"], alias)
             self.assertTrue(row["admission"]["ok"])
         self.assertEqual(dispatch["roles"]["repair"]["binding_role"], "check")
-        self.assertEqual(nxt["data"]["llm_dispatch"]["call_id"], "deepseek-chain")
+        self.assertEqual(nxt["data"]["llm_dispatch"]["call_id"], models.recommended()["build"])
         self.assertEqual(nxt["data"]["llm_dispatch"]["execution"], "admitted_not_called")
         self.assertEqual(json.loads((self.run / "model-bindings.json").read_text())["attempts"], [])
         _, resumed = self.card()
diff --git a/75-drama-song-ad-factory/scripts/core/intake_preflight/test_preflight_capability_derivation.py b/75-drama-song-ad-factory/scripts/core/intake_preflight/test_preflight_capability_derivation.py
index 140276b93..ed3f61ee9 100644
--- a/75-drama-song-ad-factory/scripts/core/intake_preflight/test_preflight_capability_derivation.py
+++ b/75-drama-song-ad-factory/scripts/core/intake_preflight/test_preflight_capability_derivation.py
@@ -107,6 +107,26 @@ def _no_stores(monkey=True):
     return orig
 
 
+# platform.machine() -> the architecture name the preflight reports. Written
+# out here on purpose (not read from preflight.py) so the test derives the
+# host architecture on its own. macOS says "arm64" or "x86_64"; Linux says
+# "aarch64" on arm64 (Docker on Apple silicon) or "x86_64"; some hosts say
+# "amd64" / "x64".
+_HOST_ARCH_NAMES = {"x86_64": "x86_64", "amd64": "x86_64", "x64": "x86_64",
+                    "arm64": "arm64", "aarch64": "arm64"}
+
+
+def _host_arch():
+    """-> (raw platform.machine(), the canonical name for this host)."""
+    raw = P._platform.machine()
+    return raw, _HOST_ARCH_NAMES.get(raw, raw)
+
+
+def _foreign_arch(host_arch):
+    """A real architecture name that is guaranteed NOT to be this host's."""
+    return "x86_64" if host_arch == "arm64" else "arm64"
+
+
 def test_empty_lists_derive_real_checks_and_never_pass():
     """The D05 counterexample: empty tool/module/credential lists on a media
     production derive real checks and fail or repair -- never preflight-pass."""
@@ -521,16 +541,31 @@ def test_unsupported_python_or_arch_names_incompatibility_no_loop():
                                        ["ffmpeg", "ffprobe"])
         real_archs, real_min = P.SUPPORTED_ARCHS, P.MIN_PYTHON
         try:
-            P.SUPPORTED_ARCHS = ("no-such-arch-w07u1",)
+            # Support only a real architecture this host is not, whatever the
+            # host is (x86_64 or arm64, Linux or macOS).
+            raw_arch, host_arch = _host_arch()
+            foreign_arch = _foreign_arch(host_arch)
+            P.SUPPORTED_ARCHS = (foreign_arch,)
             r = P.check(_payload(env=dict(ENV_OK)))
             check("unsupported arch -> platform-unsupported",
                   r.get("reason_code") == "platform-unsupported",
                   "%s/%s" % (r.get("outcome"), r.get("reason_code")))
+            # The message names this host as <platform>/<arch>. Linux arm64
+            # reports machine() "aarch64" and the preflight names it "arm64",
+            # so the expected text is derived, never the raw machine() string.
+            host_named = "%s/%s" % (sys.platform, host_arch)
+            plan_text = json.dumps(r.get("repair_plan"), default=str)
             check("incompatibility named precisely",
-                  P._platform.machine() in (r.get("next_action") or "")
-                  or P._platform.machine() in json.dumps(r.get("repair_plan"),
-                                                         default=str),
-                  repr(r.get("next_action")))
+                  host_named in (r.get("next_action") or "")
+                  or host_named in plan_text,
+                  "want %r (machine() %r) in %r" % (
+                      host_named, raw_arch, r.get("next_action")))
+            supported_named = "supported: %s x %s" % (
+                ",".join(P.SUPPORTED_PLATFORMS), foreign_arch)
+            check("incompatibility names the supported architecture",
+                  supported_named in (r.get("next_action") or "")
+                  or supported_named in plan_text,
+                  "want %r in %r" % (supported_named, r.get("next_action")))
             calls = []
             rep = P.repair(_payload(env=dict(ENV_OK)),
                            runner=lambda argv: calls.append(argv) or
diff --git a/75-drama-song-ad-factory/scripts/core/test_dec6_F7_checkpoint_follow.py b/75-drama-song-ad-factory/scripts/core/test_dec6_F7_checkpoint_follow.py
new file mode 100644
index 000000000..909909be3
--- /dev/null
+++ b/75-drama-song-ad-factory/scripts/core/test_dec6_F7_checkpoint_follow.py
@@ -0,0 +1,219 @@
+"""DEC6 F7: character pictures follow the client's checkpoint choice.
+
+The client's CHECKPOINTS answer (S75-006) decides whether the character
+pictures are an approval or a notice:
+
+  * checkpoint 1 "Everything"        -> the run HOLDS until the client approves
+  * checkpoint 2 "Just storyboard"   -> the pictures go out as a notice
+  * checkpoint 3 "Nothing"           -> the pictures go out as a notice
+  * no recorded answer at all        -> the run HOLDS (an unknown is never
+                                        permission, same as before this unit)
+
+CHECKPOINTS is not itself written to the run; the intake card expands it into
+the three approval answers (`intake_card._record_lists`), so the fixture writes
+those two saved answers the same way the card does.
+
+Run: python3 -I test_dec6_F7_checkpoint_follow.py   (also under pytest)
+"""
+# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
+import importlib.util as _s75u, os as _s75o
+_s75p = _s75o.path.abspath(__file__)
+while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
+    _s75p = _s75o.path.dirname(_s75p)
+_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
+if _s75o.path.isfile(_s75f):
+    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
+    _s75m = _s75u.module_from_spec(_s75s)
+    _s75s.loader.exec_module(_s75m)
+    _s75m.ensure_armed()
+del _s75u, _s75o
+# --- end s75 test isolation ---
+import json
+import os
+import shutil
+import struct
+import sys
+import tempfile
+import unittest
+import zlib
+
+HERE = os.path.dirname(os.path.abspath(__file__))
+CORE = os.path.dirname(HERE)
+for _p in (CORE, HERE):
+    if _p not in sys.path:
+        sys.path.insert(0, _p)
+
+from character_bible import character_approval as CA        # noqa: E402
+from choice_card.intake_card import delivery_outbox as DO   # noqa: E402
+from script_approval import card_answers as CAD             # noqa: E402
+from storyboard_director import approval_runner as AR       # noqa: E402
+
+
+def _png(path, w=24, h=32, rgb=(120, 90, 60)):
+    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
+
+    def chunk(kind, data):
+        return (struct.pack(">I", len(data)) + kind + data
+                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
+
+    with open(path, "wb") as fh:
+        fh.write(b"\x89PNG\r\n\x1a\n"
+                 + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
+                 + chunk(b"IDAT", zlib.compress(raw))
+                 + chunk(b"IEND", b""))
+    return path
+
+
+def _entries(img_dir):
+    """Generic fixture cast. Never a client name."""
+    def four(stem, color):
+        return {view: _png(os.path.join(img_dir, "%s-%s.png" % (stem, view)),
+                           rgb=color)
+                for view in ("close-up", "side-profile", "three-quarter",
+                             "full-standing")}
+    return [
+        {"name": "Sample Actor", "role": "protagonist",
+         "background": "Grew up by the harbor and ran the family stall.",
+         "appearance": "Short dark hair, a wide grin, work boots.",
+         "voice_notes": "Low, even, warm. Sings the verses plainly.",
+         "images": four("actor", (120, 90, 60))},
+    ]
+
+
+def _write_checkpoint(run_dir, storyboard_yes, script_yes):
+    """Write the two saved card answers CHECKPOINTS expands into -- exactly
+    what intake_card._record_lists -> record_card_answer / card_answers.write
+    put on the run when the recap is confirmed."""
+    AR.record_card_answer(str(run_dir),
+                          [{"id": "storyboard", "n": 1 if storyboard_yes else 2}],
+                          [{"id": "storyboard"}])
+    CAD.write(str(run_dir),
+              [{"id": "script", "n": 1 if script_yes else 2, "text": ""}],
+              [{"id": "script"}])
+
+
+class CheckpointChoice(unittest.TestCase):
+    def setUp(self):
+        self.t = tempfile.mkdtemp(prefix="dec6f7-")
+        self.run = os.path.join(self.t, "run-1")
+        self.imgs = os.path.join(self.t, "imgs")
+        os.makedirs(self.run)
+        os.makedirs(self.imgs)
+        DO.save_origin(self.run, DO.origin_record(
+            tenant_id="tenant-1", account_id="bot-1", channel="chat",
+            conversation_id="conv-1", thread_id=""))
+        CA.save_bible(self.run, CA.bible_from_entries(_entries(self.imgs)))
+        self.sent = []
+
+    def tearDown(self):
+        shutil.rmtree(self.t, ignore_errors=True)
+
+    def _send(self, message, images):
+        self.sent.append((message, list(images)))
+
+    # -- checkpoint 1: Everything holds ------------------------------------
+    def test_checkpoint_1_still_holds_until_approved(self):
+        _write_checkpoint(self.run, storyboard_yes=True, script_yes=True)
+        self.assertTrue(CA.wants_approval(self.run))
+        self.assertIsNone(CA.approval_record(self.run))
+        first = CA.run_stage(self.run, send=self._send)
+        self.assertEqual(first["outcome"], "waiting")
+        self.assertTrue(self.sent)
+        self.assertIn('Say "approve"', self.sent[-1][0])
+        again = CA.run_stage(self.run, send=self._send)   # resume: never re-send
+        self.assertEqual(again["outcome"], "waiting")
+        self.assertEqual(len(self.sent), 1)
+        # downstream work stays blocked until the client approves
+        self.assertIsNotNone(CA.check(self.run, need=CA.LOCK_IMAGE))
+        self.assertEqual(CA.approve(self.run, "approve",
+                                    approved_by="client-1")["status"], CA.APPROVED)
+        self.assertIsNone(CA.check(self.run, need=CA.LOCK_IMAGE))
+        self.assertEqual(CA.run_stage(self.run, send=self._send)["outcome"], "go")
+
+    # -- checkpoint 3: Nothing does not hold -------------------------------
+    def test_checkpoint_3_sends_a_notice_and_continues(self):
+        _write_checkpoint(self.run, storyboard_yes=False, script_yes=False)
+        self.assertFalse(CA.wants_approval(self.run))
+        stage = CA.run_stage(self.run, send=self._send)
+        self.assertEqual(stage["outcome"], "go")
+        self.assertEqual(stage["reason"], "character-approval-not-asked")
+        self.assertEqual(len(self.sent), 1)
+        text = self.sent[0][0]
+        self.assertIn("Tell me if you want changes", text)
+        self.assertNotIn('Say "approve"', text)
+        self.assertTrue(self.sent[0][1])                  # the pictures did go
+        # a resume is a go too, and never re-sends
+        again = CA.run_stage(self.run, send=self._send)
+        self.assertEqual(again["outcome"], "go")
+        self.assertEqual(len(self.sent), 1)
+        # dependent work is not blocked by an approval nobody asked for
+        self.assertIsNone(CA.check(self.run, need=None))
+        self.assertIsNone(CA.check(self.run, need=CA.LOCK_IMAGE))
+        refs = CA.locked_references(self.run, need=CA.LOCK_IMAGE)
+        self.assertEqual(refs[0]["name"], "Sample Actor")
+
+    # -- checkpoint 2: Just the storyboard does not hold -------------------
+    def test_checkpoint_2_sends_a_notice_and_continues(self):
+        _write_checkpoint(self.run, storyboard_yes=True, script_yes=False)
+        self.assertFalse(CA.wants_approval(self.run))
+        stage = CA.run_stage(self.run, send=self._send)
+        self.assertEqual(stage["outcome"], "go")
+        self.assertEqual(len(self.sent), 1)
+        self.assertIn("Tell me if you want changes", self.sent[0][0])
+
+    # -- an unknown answer holds, exactly as before ------------------------
+    def test_no_recorded_answer_still_holds(self):
+        self.assertFalse(os.path.exists(os.path.join(self.run, CAD.ANSWERS)))
+        self.assertTrue(CA.wants_approval(self.run))
+        stage = CA.run_stage(self.run, send=self._send)
+        self.assertEqual(stage["outcome"], "waiting")
+
+    def test_corrupt_answer_holds(self):
+        with open(os.path.join(self.run, CAD.ANSWERS), "w", encoding="utf-8") as f:
+            f.write("{ not json")
+        self.assertTrue(CA.wants_approval(self.run))
+        self.assertEqual(CA.run_stage(self.run, send=self._send)["outcome"], "waiting")
+
+    # -- a change asked for on a notice is still a revision request --------
+    def test_a_requested_change_on_a_notice_is_applied_and_noticed(self):
+        _write_checkpoint(self.run, storyboard_yes=False, script_yes=False)
+        CA.run_stage(self.run, send=self._send)           # the notice
+        seen = {}
+
+        def apply_edit(edit, doc):
+            seen["edit"] = edit
+            new = json.loads(json.dumps(doc))
+            new["characters"][0]["appearance"] = "Taller, same grin."
+            return new
+
+        stage = CA.run_stage(self.run, send=self._send,
+                             reply="make him taller", apply_edit=apply_edit)
+        self.assertEqual(stage["outcome"], "go")
+        self.assertEqual(stage["reason"], "revised-and-noticed")
+        self.assertEqual(seen["edit"], "make him taller")
+        self.assertIn("Taller, same grin.",
+                      CA.load_bible(self.run)["characters"][0]["appearance"])
+        self.assertIn("Tell me if you want changes", self.sent[-1][0])
+
+    # -- a held run never lists the bible as pending beside another --------
+    def test_no_pending_item_when_the_client_never_asked(self):
+        _write_checkpoint(self.run, storyboard_yes=False, script_yes=False)
+        CA.run_stage(self.run, send=self._send)
+        self.assertEqual(CA._pending_approvals(self.run), [])
+
+    # -- the presentation record says which kind it was --------------------
+    def test_presentation_records_the_notice(self):
+        _write_checkpoint(self.run, storyboard_yes=False, script_yes=False)
+        CA.run_stage(self.run, send=self._send)
+        pres = CA._presentation_state(self.run)
+        self.assertTrue(pres["notice"])
+        self.assertTrue(pres["sent"])
+
+    def test_presentation_records_a_hold(self):
+        _write_checkpoint(self.run, storyboard_yes=True, script_yes=True)
+        CA.run_stage(self.run, send=self._send)
+        self.assertFalse(CA._presentation_state(self.run)["notice"])
+
+
+if __name__ == "__main__":
+    unittest.main(verbosity=2)
diff --git a/75-drama-song-ad-factory/skill-version.txt b/75-drama-song-ad-factory/skill-version.txt
index 33d21ea7b..8a8565df7 100644
--- a/75-drama-song-ad-factory/skill-version.txt
+++ b/75-drama-song-ad-factory/skill-version.txt
@@ -1 +1 @@
-v2.9.224
+v2.9.227
diff --git a/77-council-of-wise-elders/SKILL.md b/77-council-of-wise-elders/SKILL.md
index 74c367475..c73238c09 100644
--- a/77-council-of-wise-elders/SKILL.md
+++ b/77-council-of-wise-elders/SKILL.md
@@ -1,5 +1,5 @@
 ---
-version: 1.0.86
+version: 1.0.87
 name: council-of-wise-elders
 description: Convene a source-grounded Council of Wise Elders for business or
   personal decisions, test alternatives, explain disagreements, produce one
diff --git a/77-council-of-wise-elders/scripts/ensure-cc-access.sh b/77-council-of-wise-elders/scripts/ensure-cc-access.sh
index 1f0d45fe4..c2658257e 100755
--- a/77-council-of-wise-elders/scripts/ensure-cc-access.sh
+++ b/77-council-of-wise-elders/scripts/ensure-cc-access.sh
@@ -78,6 +78,18 @@ fi
 # allow policy that admits everyone, or an allow policy that is a reusable (shared)
 # policy; non_identity, bypass and deny policies are never touched.
 #
+# BYPASS (LINK-B). Cloudflare's login covers the whole address, so it also stops a client
+# at the interview page, which the Command Center itself lets through (the ticket is the
+# key). For every proven Command Center host this script also makes ONE more Access
+# application on the same address, scoped to the interview paths only
+# (/interview, /onboarding, /owner-login, /api/interview, /api/auth, /_next, each with a
+# trailing wildcard so the page's own files are covered too) with a "bypass, everyone"
+# policy, so those paths never ask for a login. The dashboard keeps its whole-address
+# login. Found by address and path; created only when missing; an existing application
+# that covers the path without a bypass policy is DRIFT and is never edited. Failures
+# here are reported on their own CC_BYPASS line and make the run exit 1; they never stop
+# the email reconcile. Same dry-run default as everything else.
+#
 # MODES. Dry-run (GET only) is the default; --apply is the only way a write leaves
 # this script. Dry-run prints what --apply would create or add (counts only).
 #
@@ -100,7 +112,10 @@ fi
 #   counted in the summary line and listed only in --json)
 #   STATUS = CREATED | RECONCILED | PLANNED (dry-run) | ALREADY_PRESENT | NEEDS_EMAIL |
 #            DRIFT | FAILED | SKIPPED | SKIPPED_ORPHAN
-#   then the summary line, then one GoHighLevel counts line ("ghl: ...").
+#   one line per proven Command Center host for the interview-path bypass:
+#   CC_BYPASS: <host> <CREATED | PLANNED | ALREADY_PRESENT | DRIFT | FAILED> [detail]
+#   then the summary line, then one GoHighLevel counts line ("ghl: ...") and one
+#   "bypass: ..." counts line.
 # RECEIPTS in the state dir: cc-access-last-run.json (replaced) and
 #   cc-access-runs.log (append-only, one line per run).
 # EXIT: 0 unless a host is FAILED (1); 2 usage; 3 missing env/tool/operator email; 4 zone.
@@ -280,6 +295,86 @@ allow_emails() {  # POLICIES_RESPONSE -> {n, emails, other, open, target}
             target: ([$p[] | select(.reusable != true)] | sort_by(.precedence // 0) | .[0] // null)}' <<<"$1"
 }
 
+# ---- interview-path bypass app (see BYPASS, above) ----
+# Each path is secured BOTH bare and with /* because Cloudflare's own documentation says
+# host/alpha/* does NOT cover host/alpha.
+BYPASS_PATHS=(/interview /onboarding /owner-login /api/interview /api/auth /_next)
+BYP_CREATED=0; BYP_PRESENT=0; BYP_DRIFT=0; BYP_PLANNED=0; BYP_FAILED=0
+byp_say() { [ "$JSON" = "1" ] || printf '%s\n' "$*"; }
+byp_finish() {  # HOST STATUS [DETAIL]
+  local h="$1" s="$2" d="${3:-}"
+  case "$s" in
+    CREATED) BYP_CREATED=$((BYP_CREATED + 1)) ;;
+    ALREADY_PRESENT) BYP_PRESENT=$((BYP_PRESENT + 1)) ;;
+    PLANNED) BYP_PLANNED=$((BYP_PLANNED + 1)) ;;
+    DRIFT) BYP_DRIFT=$((BYP_DRIFT + 1)) ;;
+    *) BYP_FAILED=$((BYP_FAILED + 1)); ANY_BAD=1 ;;
+  esac
+  byp_say "CC_BYPASS: $h $s${d:+ $d}"
+}
+byp_uris() {  # HOST -> JSON array of public destination URIs (bare + /*)
+  local h="$1" p
+  for p in ${BYPASS_PATHS[@]+"${BYPASS_PATHS[@]}"}; do printf '%s%s\n%s%s/*\n' "$h" "$p" "$h" "$p"; done | jq -R . | jq -sc .
+}
+# Every app that already secures any of these paths, matched by its primary domain, its
+# (deprecated) self_hosted_domains, its public destination URIs, or a public destination's
+# path_pattern override - by address AND path. Returns [{app, n}] with n = how many of the
+# URIs that app covers.
+byp_covers() {  # URIS_JSON HOST -> [{app, n}]
+  jq -c --arg h "$2" --argjson u "$1" '
+    [ .[] | . as $a
+      | ([ ($a.domain // empty) | strings ] + [ ($a.self_hosted_domains // [])[]? | strings ]
+         + [ ($a.destinations // [])[]? | select(.type == "public") | (.uri // empty) | strings ]
+         + [ ($a.destinations // [])[]? | ((.overrides // [])[]? | (.path_pattern // empty) | strings)
+             | (if startswith("/") then $h + . else . end) ]) as $has
+      | ([$u[] | select(. as $x | ($has | index($x)) != null)] | length) as $n
+      | select($n > 0)
+      | {app:$a, n:$n} ]'
+}
+byp_has_bypass() {  # POLICIES_RESPONSE -> true when a bypass, everyone policy is present
+  jq -r '[.result[]? | select(.decision == "bypass") | select([.include[]? | select(has("everyone"))] | length > 0)] | length > 0' <<<"$1" 2>/dev/null
+}
+ensure_bypass() {  # HOST SLUG - one bypass app per host, created only when missing
+  local h="$1" slug="$2" uris cov app aid pol i total covered=0 r nid back body
+  uris="$(byp_uris "$h")"; total="$(jq 'length' <<<"$uris")"
+  cov="$(byp_covers "$uris" "$h" <<<"$APPS")"
+  for i in $(jq -r 'to_entries[] | .key' <<<"$cov"); do
+    app="$(jq -c --argjson i "$i" '.[$i].app' <<<"$cov")"; aid="$(jq -r '.id' <<<"$app")"
+    pol="$(cf GET "/accounts/${ACCT}/access/apps/${aid}/policies")"
+    [ "$(ok_of "$pol")" = "true" ] || { byp_finish "$h" FAILED "could not read the interview-path app policies: $(err_of "$pol")"; return; }
+    if [ "$(byp_has_bypass "$pol")" = "true" ] && [ "$(jq -r --argjson i "$i" '.[$i].n' <<<"$cov")" = "$total" ]; then
+      byp_finish "$h" ALREADY_PRESENT; return
+    fi
+    covered=1
+  done
+  # An application already holds these paths but does not bypass them (or holds only some
+  # of them). Never create a second application over the same paths, never edit this one:
+  # Cloudflare would then have two apps on one address and the precedence is not ours.
+  if [ "$covered" = 1 ]; then
+    byp_finish "$h" DRIFT "an existing Access application already secures interview paths but is not a complete bypass; not modified, add it in the Access dashboard"
+    return
+  fi
+  # domain is the primary hostname+path; destinations carry every path. The whole-address
+  # login app keeps its bare-host domain, so the two never match each other.
+  body="$(jq -cn --arg n "Interview bypass - $slug" --arg d "$(jq -r '.[0]' <<<"$uris")" --argjson u "$uris" '
+    {name:$n, domain:$d, type:"self_hosted",
+     destinations:($u | map({type:"public", uri:.})),
+     policies:[{name:"Interview paths bypass", decision:"bypass", precedence:1, include:[{everyone:{}}]}]}')"
+  if [ "$APPLY" != "1" ]; then
+    byp_finish "$h" PLANNED "dry-run: would create the interview-path bypass app for $(jq 'length' <<<"$uris") path(s); pass --apply"
+    return
+  fi
+  r="$(cf POST "/accounts/${ACCT}/access/apps" "$body")"
+  [ "$(ok_of "$r")" = "true" ] || { byp_finish "$h" FAILED "bypass app create failed: $(err_of "$r")"; return; }
+  nid="$(jq -r '.result.id // empty' <<<"$r")"
+  back="$(cf GET "/accounts/${ACCT}/access/apps/${nid}/policies")"
+  if [ "$(ok_of "$back")" = "true" ] && [ "$(byp_has_bypass "$back")" = "true" ]; then
+    byp_finish "$h" CREATED "interview-path bypass app created for $(jq 'length' <<<"$uris") path(s)"
+  else
+    byp_finish "$h" FAILED "bypass app created ($nid) but its read-back has no bypass-everyone policy; check it in the Access dashboard"
+  fi
+}
+
 declare -A CFG      # tunnel id -> configuration response (several hosts can share a tunnel)
 IDPS=""; IDPS_OK=   # allowed_idps JSON array + 0/1 result, resolved once and only when an app must be created
 
@@ -374,6 +469,10 @@ ensure_host() {
   fi
 
   local app info="" present="[]"; app="$(app_for "$h")"
+  # Interview paths never ask for a login (BYPASS, above). Runs for every proven Command
+  # Center host, whether or not its login app exists yet, so a client whose email is not
+  # on the list can still open the interview with the ticket.
+  ensure_bypass "$h" "$slug"
   if [ -n "$app" ]; then
     local aid pol
     aid="$(jq -r '.id' <<<"$app")"
@@ -455,25 +554,29 @@ say "ensure-cc-access: zone=$ZONE_NAME ($ZONE_ID) hosts=${#HOSTS[@]} mode=$MODE"
 for h in ${HOSTS[@]+"${HOSTS[@]}"}; do ensure_ho
```

## Reviewer's verdict
PASS / FAIL, tests named, blocking only for (a) client work lost or overwritten, (b) a box left broken, (c) a false green.

## What this executor did not do
It did not run the unit's tests (they need the unit's own fixtures and, for some, the repository's full deps); the reviewer runs them. It did not judge code quality.

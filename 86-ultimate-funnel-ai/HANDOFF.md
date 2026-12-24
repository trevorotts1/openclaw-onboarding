# HANDOFF: Ultimate Funnel AI (Skill 86), the engine and its wiring

**For the phase two builders and for Trevor.** Written 23 December 2026 as F60's handoff. It says how the engine is put together, the eight connection points the app plugs into with the row that proves each, the foundations the app is built on, where every feature stands (head and digest from the build ledger), what is still waiting on a live proof, the order the batch merge goes in, and the order Trevor reviews it in.

Nothing here is live. The engine runs offline on this Mac and on Linux; no client account, provider, browser, credential or message was touched by the build or its tests.

## How the engine is put together

One package, `ufa/`, namespace packages, standard library only. One place builds it: `ufa/campaign/composition/`.

    from ufa.campaign.composition import compose, dispatcher_for, scheduler
    engine = compose()                 # the OpenClaw box; compose(host) for any machine, e.g. the claude-nine host (F57)
    engine.dispatcher.submit(command)  # chat, claude-nine and a queued Command Center action all end here
    engine.scheduler.tick(client_id)   # the checks on a clock (F50)

- `dispatcher_for(client_id)` is what the pending-commands script (F09, `ufa/campaign/commands/pending.py`) runs; `scheduler()` is what the tick script (F50, `ufa/operations/scheduler/tick.py`) runs. Both ask this module, so nothing names the wiring twice.
- The agent's command line on the OpenClaw box is the run script, `ufa/campaign/commands/run.py`: `python3 -m ufa.campaign.commands.run --client <id> --run <id> --action <name> --inputs-file <json> [--target-file <json>] [--approval <id>]` submits one action through the same dispatcher and prints the Result as one JSON line (exit 0 done or waiting, 3 refused, 4 failed); its other three words are `connect`, `prove` and `count` (under "Unresolved live dependencies" below).
- `Engine(host, *, now, store=None, plai=None, plai_browser=None, page_fetch=None, page_read=None, report_channel=None, tracking_reader=None, conversation_rules=None, local_only=False, approvals=None, dispatcher_class=None, access=None)`. Everything only a machine or an account can give is handed in; left out it stays switched off. A machine that works alone brings its own yes (`approvals`), dispatcher class (`dispatcher_class`) and account reader (`access`), made on the `store` it hands in. Modules: `engine.py`; the joins between features, `joins.py`; the look receipt a passing `page.check` keeps on the page, `looks.py`; the one ads door for F16 and F18, `search_ads.py`; the commands that belong to no single feature, `own_actions.py`.
- **Putting it together starts nothing.** No job, schedule, message, provider call, child process or event: `tests/F60/test_composition.py` (`test_a3_putting_the_engine_together_runs_nothing`). The jobs of a schedule stay inactive until an owner configures one and starts the F09/F50 scripts. Nothing is merged, published or certified by this handoff.
- The composition's own commands (all in `own_actions.py`, in the one dispatcher, same door for every channel): `campaign.start`, `offer.answer`, `audiences.propose`, `audiences.decide`, `ads.match_page`, `ads.plan_search`, `pages.plan`, `pages.check_set`, `chooser.build`, `quiz.build`, `quiz.install`, `quiz.publish`, `test.give_numbers` (the owner's two lines of the Stats tab), `test.decide`, `page.unlock`, `page.picture` (the pictures of a placed page nobody made here), `follow_up.review`, `full_funnel.mark`. `offer.answer` is the owner's answer to F06's one question (with a value, `intake.answer`; without one, `intake.confirm`). `offer.answer`, `audiences.decide`, `ads.choose`, `recipe.keep` and `test.give_numbers` are the owner's alone: sent by an agent they ask for an F53 yes (kind `plan_build`, the exact words in `plan`) and answer `waiting_on_owner`; sent again with that approval id they run once, with the giver kept as an `owner_word` record (`on_the_owners_word` in `ufa/campaign/commands/own_actions.py`; `tests/F60/test_owner_door.py`).
- Seams the composition adds without changing a released module: (1) `page.check` that passed with the look keeps the passing receipt as the next revision of that page (`looks.py`); the destination is moved to it through F21's own `destination.save`. (2) `Search` drafts go through F16's `Plai` (so the `plai_draft` record F16 launches from exists) with F18's `route_request("ads.draft")` around the same connection; a Search launch is checked by F18 first (`ready_for_launch`) and the same command goes to `Plai.handle(command)`. (3) Outcomes: `OutcomeLedger(store)` on the engine's own store, so its lines outlive the process; `Counting` writes one ledger line per sign-up, payment, booking and attendance in the same transaction as the journey intake, reached by `count` (`ufa/campaign/commands/count.py`) and by the daily import; `Sources` builds F37's `Reconciler(now=now, store=store)` with the sources the campaign really uses (Convert & Flow is registered as not connected until a live reader exists, so the report says `convert_and_flow: not connected` and gives it no total; `test.decide` alone hands in the count of its own split, which was read from Convert & Flow or given by the owner; payments once it holds one; Meta when the binding channel is Meta; more through `register_source`); the clock is `DailyImport`, a `Scheduler` whose daily import first counts the records the host hands over with `convert_and_flow_records(client_id, run_id, period)`; `AudienceMetrics` adds one figure per audience page; `Reports` gives F48 the composer for the client's binding; `Learning` loads the shared learning ledger from the workspace folder. (4) `DecisionCalculator(now=now, started_at_of=engine.started_at_of)` reads `split_run` `body.started_at` (as F42's `split.py` writes it). (5) `Suppression(..., store=store)` and `History(..., skill71=...)`, `Skill06(..., skill71=...)`, `Finish`/`Recovery` with the page read handed in.

## The eight connection points

Each lives in the feature that owns it, works in phase one with no app, and is tested in phase one. F60 proves the whole set together (row F60-A4; `tests/F60/test_doors.py`, `test_a4_both_ways_one_record_one_chain_one_approval_per_decision`).

| # | Connection point | Where it lives | Its row | What uses it in phase one | Proved at this base by |
| --- | --- | --- | --- | --- | --- |
| 1 | One campaign record that every door reads and writes: chat, the command line and a Command Center action | F04, F01 | F04-A3, F01-A5 | Chat and the command line already share it | F04 tests; F60-A4 and F60-A6 through `engine.dispatcher` |
| 2 | Step events and result-card events, sent on the events route that already exists | F01, F22, F09, F39, F04, F52 | F01-A5, F22-A3, F09-A7, F39-A3, F04-A4, F52-A5 | The Activity list in the campaign view, and the agent's progress lines in chat | F01/F04/F09/F22/F39/F52 tests; F60-A6 cards built from the stored step events |
| 3 | Commands that run without a chat: Command Center queues a command, the engine runs it with no model call, the outcome comes back as an event | F52, F09, F04 | F52-A6, F09-A4, F04-A4 | The mode switch in the campaign view | F09/F52 tests; F60-A4 and F60-A6 run a queued action through `run_pending` |
| 4 | One no-model command that changes words on a page revision | F39 | F39-A3 | "Change the headline to exactly these words", said in chat | F39 tests; F60-A4 `page.change_text` and F60-A6 queued `page.change_text`/`page.undo` |
| 5 | An approval is one record wherever the yes is given | F53 | F53-A6 | Yes in chat or yes in Command Center | F53 tests; F60-A4 one `approval_request`, one inbox request, one minted approval for one decision |
| 6 | The two ways to work, stored on the campaign, with a safe hand-over | F01, F09, F52, F54 | F01-A5, F09-A5, F52-A5, F54-A5 | "Let me drive" in chat | F09/F52 tests; F60-A4 switches do_it_for_me -> drive_it_myself -> do_it_for_me and keeps one record |
| 7 | "Let me drive" is understood, and the answer is honest when there is no app | F07, F09, F02, F57 | F07-A5, F09-A6, F02-A4, F57-A3 | The agent says: "The app is not turned on for you yet. I can do it here." | F07/F09/F02 tests; F60-A4 `campaign.open_workspace` with no app; F57's standalone host is merged in the 999 repository at `8b7f6711`, not part of the onboarding package |
| 8 | One small file that says where "open my campaign" leads and what the menu entry is called | F52 (`src/lib/funnel-surfaces.ts`), read by F54 | F52-A5, F54-A5 | The menu entry and the Open button of the campaign view | Command Center tests (F52, F54); the engine side is F09's `open_workspace` answer |

## Foundations for the cloud app

Beside the eight connection points, the engine already carries these so phase two adds files and reopens none of phase one's. They change no record the eight describe.

| Foundation | Where it lives | Its row | In this tree |
| --- | --- | --- | --- |
| A host interface that answers everything which depends on where the engine runs: who does the model work, where the skills are, the settings a child process needs, the store's database connection, the working folder and its files, how a Skill 71 worker starts, how the owner is messaged, where events are sent. The OpenClaw box and the claude-nine machine sit behind it, and nothing else in the engine names a box's folders | F01, F02 (the box), F57 (claude-nine), proven by F60 | F01-A9, F02-A6, F57-A9, F60-A7 | `ufa/core/contracts/interfaces.py`; `ufa/adapters/access/host.py`; `tests/F60/test_composition.py` (both stand-in hosts give the same campaign; only `host.py` names a home, OpenClaw folder or settings file) |
| Every stored record carries the client's id, and no read or write runs without it | F01, F04 | F04-A7 | `ufa/core/store/` |
| One store, written so the same code and the same tests can run on a second database; it gets its connection from the host | F04 | F04-A5, F04-A8, F04-A9 | `ufa/core/store/`; `Engine` builds `Store(host=host, ...)` |
| Events leave through the place the host names | F04 | F04-A4 | `Store.deliver` -> `host.send_event` |
| The model route comes back as a connection: an address, a wire format and the name of a key | F05 | F05-A3 | `ufa/adapters/models/` (`ModelRoutes(host, local_only=...)` in `engine.py`) |
| Every step of a "do it for me" run is a job in the store that any runner can claim once | K06, F04, F08, F09 | K06-A3, F04-A6, F08-A5, F09-A10 | `ufa/campaign/workorders/`; `engine.dispatcher.run_due` |
| One function stores an event and moves the cards, whoever brings the event | F52 | F52-A10 | Command Center; the engine only emits step and card events |
| The engine asks for a yes, and reads it, through one adapter | F53 | F53-A8 | `ufa/adapters/approvals/` (`Approvals(host, store, now=now)`) |
| The paired engine is found by an address, never by a path on the machine | F56 | F56-A4 | 999 repository |
| One pack definition, a manifest with digests, that more than one installer can read | F57 | F57-A6 | 999 repository (F57 merged at `8b7f6711`) |
| The no-model command list is a registry others add to | F09 | F09-A9 | `Dispatcher.no_model_commands()`; the composition registers its own with `dispatcher.register(action, schema, handler)` |
| One optional origin field on a command and on step and card events | F01, F51 | F01-A8, F51-A5 | `origin` in the contracts; `tests/F60/test_doors.py` reads the door of each card from it |
| A run's registration may say which side holds it (`box` in phase one) | F51 | F51-A6 | Command Center |
| The accepted command names are one list file, and the menu's show rule is one value | F52, F54 | F52-A9, F54-A7 | Command Center |
| Pictures are named in a Result by media-library reference | F01, F14 | F01-A8, F14-A3 | `ufa/core/contracts/schemas/result.json` |

## Every feature, its review revision and its digest

From the build ledger (`ledger.json` in the control folder; 91 units, all 91 MERGED). Every record, event, command and Result of the engine carries `schema_version` "1.0" (F01's frozen contracts: `ufa/core/contracts/schemas/*.json`, `actions.json`, `examples.json`); a unit that touches a contract does so only through that schema version. The head is the immutable review revision that was accepted; the digest is the first field of `git diff -U0 base head | git patch-id --stable`.

MERGED in this table means folded into the build branch `ufa/build`. Nothing is on a main branch yet.

| Unit | Title | Repository | State | Accepted head | Digest |
| --- | --- | --- | --- | --- | --- |
| D01 | Design foundation tokens | onboarding | MERGED | db85150898823c6e9289836191a3012a078393bd | 8040b187b19233ac593e493db4a71529c1f50b39 |
| D02 | Art direction profiles | onboarding | MERGED | db78d5ce4cea7bd99901fed22a6ede1878e5e674 | d54783f6fe3274ec8318ef2fee446a852dc85e20 |
| D03 | Section library: opening | onboarding | MERGED | ac2f466a2d1744d2d3a5bd0726e91a52bcc371cd | 13b3ef516fa3c4772857983fa8000d78f87af65e |
| D04 | Section library: story | onboarding | MERGED | 0dbfe82cb8d0848c2c774f25b578e0913fc2eb3a | 83b071682411f2316c40ec30e9a9727858c5ba21 |
| D05 | Section library: offer | onboarding | MERGED | e3f9a0d7a7ed5ed3ba0056cac3ce9f9c88884ceb | c698758811d195dbb1dce9f4637e6ce13f5ae64a |
| D06 | Section library: close | onboarding | MERGED | e349bbde7f5b4eafd7bb2a83a1d7865cc0333861 | 5351887086c776093cd870b7f5f56ab19c362b6d |
| D07 | Layouts and the chooser | onboarding | MERGED | a5aeb3a431b1d4c685c844d3f66f1f02bbf07f45 | 2ff102a13fc317bba51f4d190d2deb6e00dfb688 |
| D08 | Conversion structure | onboarding | MERGED | 0d0c90ceaee9ae405ad43ba0a027d2f6fd3d1d8e | 63133d770758342dce6817a550cc9b5cbeb73db3 |
| D09 | Motion kit | onboarding | MERGED | d87dea0dfae838b61729d75dd6d6e6667c3e0854 | 365b958ea108588e545ef95b67ef4f003c65bf76 |
| D10 | Web pictures | onboarding | MERGED | f90435a3ce9ab7dd5e5420c2af2d22122812e69c | ff0d9d0e5fe4b19a475fdbac9910f1bb51f7a19b |
| D11 | The written standard, the sight test and the scoring packet | onboarding | MERGED | 80ad516c21b9e9d80b80694bc40922b3df86798a | af727b7c97c4c1c98ac51e6bac9209e318a30c20 |
| D12 | Measured design checks | onboarding | MERGED | cadbfd92d717f25af0dbfe866e726594d1dbf8a5 | b5ca1ecb56774768c511702bb00ce605b10f1116 |
| D13 | Page assembler | onboarding | MERGED | aba81e7bec91a91864cf2a9bc5cc4d1b9110af40 | 68561f42dc88ffdcf6663fb60832d56070f095ff |
| D14 | Layout named in the picture prompts | onboarding | MERGED | df3bfe6849375661a107db2d54e89cc75158dc64 | 745a0efb65cb7b2004b5df23e7e82da4bb8c5c55 |
| D15 | Version B and the learning ledger | onboarding | MERGED | 550d17e9da0be511116b671f80473eaa6be706e0 | 8cd2b2adb31bef42578660fac4947a6882fa634f |
| D16 | Repair loop and Skill 71 wiring | onboarding | MERGED | d0f719b6ac843bbf01ecc6781ab0163e9e9b6daa | 6bc82e8ce000ed0b94767ca53990ac34679f9ec7 |
| D17 | The 999 copy of Skill 71 brought level | 999 | MERGED | 8262ed6b0b291932b53b55222e1ec2e82fe965ba | bb819a52a132d6fe1dc1b53b39221027d330da71 |
| D18 | Command Center: Skill 71 stage list repair and the look on the run panel | command-center | MERGED | 83dac630c36b40ee1177f8ca01938af1f8051a7a | a978d600079e109a2517f4415603e5509b14a274 |
| D19 | Blind comparison kit | onboarding | MERGED | 261025627071662634bf36e834194f3a19e10265 | 48aaf13663d1178dc91184db1cbffb181f61dacd |
| F01 | Campaign contract and ownership | onboarding | MERGED | 5c20eedce8fa7296bd82a1a03fa5ad014f20a5dd | bd5769f19c591142168b9c70ccb8922daef92ef9 |
| F02 | Client binding and capability report | onboarding | MERGED | 0b00686a52ef00c1665b7be330ae0b27f1de5084 | 4d5af64d57083fdfde2d12cc422f1437037f3931 |
| F03 | Authority and interruption | onboarding | MERGED | b3dbf030aee376794d979fc057763612b8cf6373 | 04a7d53333567b75e8f0a5f12c81107eac0ff94b |
| F04 | Durable commands and receipts | onboarding | MERGED | 049b4c678ec56c4d06cd73e55edce67a61041790 | f78274b4c8c6459074677dc047b93fdc2a7f428f |
| F05 | Model routes and local-only mode | onboarding | MERGED | 7dee8c95284265cb1ab1a67f808a4ad0477e3eb7 | 583bc84ccb280a6d6293616d5bc1c51daf8474d1 |
| F06 | Offer and audience intake | onboarding | MERGED | 55a8e2748fc00133320c800158d3740fad86d429 | 9d06d8a3c29b9daaa01374d3b5e6d8add6db82fc |
| F07 | Skill 86 and intent routing | onboarding | MERGED | fa2f011e2206579cabddabda36c5843e705fafe0 | e94286a31c1408f0cdf8858c02e0f1941c87635d |
| F08 | Full-funnel coordination | onboarding | MERGED | 2cd2e095f010ceced7e0dbfe6a859c6902a67479 | 2f29ff16d2a27a6b7b5219316a2789ab1cd89f82 |
| F09 | Shared interaction and recall | onboarding | MERGED | 27ac19434ca254e9899b4824d0eb7f06ad8db44e | 0fcc2bf0ae3c5703fb987158e08fef8111e536fb |
| F10 | Industry and goal rules | onboarding | MERGED | 7da065eb65fffd12010e7d96c7f946293367909f | cce66b3238628220b8e65b3e706d2094998518d8 |
| F11 | Meta concept selection | onboarding | MERGED | c67cbca55fb5580e21eddb52bebc4d3fd7e4d2a7 | 975a7d489f994fbbc2a9861a72d8b357b484e7d9 |
| F12 | Primary text, headline and visual brief | onboarding | MERGED | 8defba1943b1605886a21a10212356489f594753 | 73841addd89692b16bd985e2691fd9ffa138d9a8 |
| F13 | Graphics production | onboarding | MERGED | 1fcc35ded32477e986c1655feff5309361e96f50 | ea8b46acb69733f51debd147595e957167dc2c42 |
| F14 | Quality and media library | onboarding | MERGED | 153c02ba356078099ba8501dcb6a33aa1db5ca1f | 73d24c8027927d201ab216ae02caa50f1975340b |
| F15 | Repair the PLAi transfer | onboarding | MERGED | ff81b73e814892246388e40f5c64f821b3ca3bb1 | d6adec606a4d77d2bb7d51018138239dbb8d98d3 |
| F16 | PLAi draft, read-back and launch | onboarding | MERGED | d4a7a8e714fb72eae51580b1492ec6d4dc9ef3fd | 76abcf05085e6890cb32e0b2dda34e3beb71385e |
| F17 | Dynamic combinations and ad tests | onboarding | MERGED | 3fa7b4160325ccc407b12e7c26d09bbabd58d500 | 4a1ab3f691b683f8e55e32364fc9e62c61c759b7 |
| F18 | Google Search campaigns | onboarding | MERGED | 8d07798e83a0cb846211a1b9f7b2eb9e9359ab4f | 319e3b38e76a69ad74f88d016550381c5cd25c2b |
| F19 | YouTube and TikTok creative | onboarding | MERGED | 13f49086872b9ce29404799d396acf672e4ca9c0 | 3a9068d0b11ca58deb11a5dd82be284a838b0636 |
| F20 | Retargeting and exclusions | onboarding | MERGED | eaf2387eba538adea7b2e95390bd7b14e8517946 | 966025f275d4463e8630489d0ce06c3f74121d88 |
| F21 | Promise routing and unknown sources | onboarding | MERGED | 4ad9308382e22ee7f3e1310e46027aa07aa6e508 | 2f97f312701393b6fae6de9ffcb08c7951a526a0 |
| F22 | Single landing page | onboarding | MERGED | 1503039f9bd779597114aa07adbc0fbd269a84b8 | f06128ed296aa31f008f0994a1b7d2ee30222ec2 |
| F23 | Multi-step page set | onboarding | MERGED | bb4b79d67661bee71b568f14ef2ac166fd507749 | 90b91d4f652b58de8a7b307fab3e1f5f3bef324e |
| F24 | Field and form prerequisites | onboarding | MERGED | c089051a251f3444dd1fadcdadf472ee70f4d40d | 35c07ceca0c0dcdad1c0117048eac617ed5bec0a |
| F25 | Skill 6 page installation | onboarding | MERGED | 9369fc843770f250e9d887f25d0f10e74acae1f0 | 4f654c7703780dcce991304f43a8f44b31b107b0 |
| F26 | Skill 44 automation handoff | onboarding | MERGED | 06ff8ad39ced71170c24aad80bdc3ee2b468f34d | 914d9c38ff6a605a88492d315d88ac334fa447ce |
| F27 | Web and native forms | onboarding | MERGED | 753e8bab8cee9558b5c87b2e16de3a052c9f1c00 | 3cb7eb3bb969c2cbb0ee0cbcacf7d3aaa5eea663 |
| F28 | Conversation entry | onboarding | MERGED | 0748b34bfb9d80bedbd8bbdb5be0c2b7507736ab | 1495993b64a169267d062ca1c56c61f2706596ce |
| F29 | Registration, appointment and attendance | onboarding | MERGED | b00be714d062744346f5ca4df99ae7047acaebb2 | bbc7a29b05dc3544a1192713aade9ca7dc9fec95 |
| F30 | Payment, suppression and return path | onboarding | MERGED | e390637106cdf6bf0184e6cf7a50ab186224c929 | 3d005808af39d8c1c8fc5a0c064806f3ca27507a |
| F31 | Snapshot specification | onboarding | MERGED | bd044737f5d3f46170368a16b5b116bf58bef77d | 156463b848730cd0b57f13a87f12eb65c3d08520 |
| F32 | Snapshot binding and upgrade | onboarding | MERGED | 74eb508d5a1312b172c33f6c93ca9d8e85cfd356 | 410116a6903b15e0c511522b8f8196f94ac6d13c |
| F33 | Google Tag Manager kit | onboarding | MERGED | 6f7b34ae6730480375a5bc8f8fbed25cec76f5e1 | 8c53d8f8a908f7858f97ab4891fccc29966a0c39 |
| F34 | Meta Pixel and Conversions API | onboarding | MERGED | 9646f4ab423f9911ca6b7775d02a5a7b7d88f41c | 9d5fb0c8ab99081b7ea7f98f40a34d56f168300b |
| F35 | Google, YouTube and TikTok tracking | onboarding | MERGED | 5b7f4ff971a12042014c4ed731575247da55b3ec | 3130b1b329aa39f0e8494dc28da9c53d30e8bc23 |
| F36 | Outcome ledger and identity | onboarding | MERGED | 17de9cd39bd220baadcfb1258872824af00dc321 | 64d13de8a11cda2aef6b3e5c2c2264c6649bbaa9 |
| F37 | Daily reconciliation | onboarding | MERGED | 8a03fee063e2abd1e2ba19c211893b19ad18e719 | 3071bf1985860f23aee36dd50315a59bc8acef93 |
| F38 | Business metrics | onboarding | MERGED | 4b0df71fb4ff1030d6b8b43fbc5e2cd3b36c8b64 | c2c664a1d8db2d8814aa9002726654687fe94566 |
| F39 | Versioned changes and undo points | onboarding | MERGED | 4bfb91078f3c4adb3968e4cc7575681116a99a17 | 8e17b292b5a69627c0f14a6c5e5aa2532d16b035 |
| F40 | Experiment registration | onboarding | MERGED | 73bb989b08e5e28f5231619c6253327f98a98aba | 56b0824f53419b8fd6497ba7404f58da496db3df |
| F41 | Next best change | onboarding | MERGED | 546b91c000a73df0b764240c9747fac7d9866400 | 0199ae0a9250adba42fd0b1b8eb13ff251466d11 |
| F42 | Native page split | onboarding | MERGED | ec54c57cff5e349b2c353d12c6b6a38c09749681 | 4e8de58360d3d243479baf57796fe20ef6170bae |
| F43 | Stable address and follow-up alternatives | onboarding | MERGED | c3f385aaf7bc7212f8a223917d9b34e50c4e0d21 | eccceb011520fe291ee6dd343d85f74a4c2d0b06 |
| F44 | Decision calculation | onboarding | MERGED | 6848285d2488e20c75c58e046950dff414294833 | 0929e603adbb713bd0c9a57590e7e60824d7c4b7 |
| F45 | Finish, promote and verify | onboarding | MERGED | e915b02d0ed3252dbae623861229250c12a4f071 | eb70a90a5498b5c13531803552d59dac08e83f89 |
| F46 | Recovery and incident handling | onboarding | MERGED | a7e2eeb9b1ff2c5cc07758754c4374be0259e654 | ceb08533b7ca0eba8b151a27b55b83d89fd02d27 |
| F47 | Recommendation and owner experience | onboarding | MERGED | 8fd888092f9d813063e79cc82ddb6959bbf8d3e6 | 237a6ac7d7b160e2f2873f7411a4ff5c6b21b0f0 |
| F48 | Weekly and monthly report | onboarding | MERGED | 8930bb76013a52e555403a339b7e214835f208f0 | 7ea9f7e6b4a218fa42ae94cdc68e7165d8883e12 |
| F49 | Client delivery and corrections | onboarding | MERGED | fbfe4cc755a8842cb05ec753c1799677dfa2371b | 336531aca6c479b7fd287c7c1acfc5d8be7d24bc |
| F50 | Campaign scheduling | onboarding | MERGED | 4a88e59ee20b264da4ee1ce769beea5d95603a72 | 987d336e34e05df6d7f32c415f03d8a1c8b84a77 |
| F51 | Command Center data model | command-center | MERGED | 22837522b0e57129ea0fab8dc0d9ba9b62769687 | 8dd8f1fea004937ec3f618f5cf325c6b032f9be1 |
| F52 | Command Center routes | command-center | MERGED | 8129de05d6cb284cb43ac9e72bb6cdc633fecb4f | a46db979b08d1267ffcec963b594eb986eee5519 |
| F54 | Campaign view | command-center | MERGED | 83032cf9ef366a54b6e8933bf3c585f0cdd7f5d2 | c0948849162766539df0b4fe7ed2d70f63464682 |
| F55 | Board linking and delivery status | command-center | MERGED | 2ec2c3d99d2bcb111bd49835f35ac6ecb6256940 | b3f62ce3f67b796c3412211e9c7ea9d7147c702d |
| F56 | 999 paired adapter | 999 | MERGED | 9c43fd402ccb1d42f056f788e45536f6aedfe70f | eb4cdd72ee38447c2f863212d4ee15c0cc407318 |
| F57 | 999 standalone adapter | 999 | MERGED | 8b7f67114e4d073bba9ae3839b15710b26411fe1 | ef1b0965ece5712fecc10c24537e79db3d52d998 |
| F58 | 999 installation and parity | 999 | MERGED | b89227ac6ed0089dcd83dbcdcb2a0e01fc6314e7 | 44572477825fbebaf525be7343203a42a5c07316 |
| F59 | Seven operating procedures and onboarding release | onboarding | MERGED | b22cb7d31001140a6815d5f361a55f960210f1ce | 1e87ac03450d2eaa559fc5d8b403a04af744093d |
| F60 | Full source integration and owner handoff | onboarding | MERGED | d462365fa45eafc0e92cc3c0cfdbde91b3486bbc | 32b90c148afeb4fd8ffe3cfda387196c5068bb07 |
| F61 | Audience set and page plan | onboarding | MERGED | f30db81de559b33113637850d193e32465addb0c | 094264ecf228aa752515ff884c3e231b99e3faa4 |
| F62 | Page matched to an ad or a reference page | onboarding | MERGED | 1b4c6b7729215ee1fa58adcf8b5dbeb0f3f5a8b6 | 23dc9855d957b8aace9c5f1a96702c3366cc4268 |
| F63 | Quiz that picks the page | onboarding | MERGED | 1c936f5266aecae56afe6c1ddb5cc28175135dcb | e91b05b612e340b1393afee94f7bae02fd2a59b9 |
| K01 | Campaign cards on the board | command-center | MERGED | c5b9f4e66ce615b45d6236733967981a2ed389df | a604ce045dd4c1f3ffa211df6e93eafa30af5b05 |
| K02 | A card opens the campaign | command-center | MERGED | dae287c70724a8cbe9aa1b9a9b186f2fe54fa6c5 | 1327d51bbbe8d3c80c2c3eff04126e278d77cb97 |
| K03 | Stage reporter in the engine | onboarding | MERGED | ad3517181e2a13c2e1cc23c4e32b8f3c236330cf | d1b32a072865d7b9dcfc997e95123a4ca1219370 |
| K04 | Tuck the ad-run and page-build cards inside | command-center | MERGED | 411e4832bd599de7657dbe09a9ebdf8b6f6c3f2f | c5c0127e35e8d066098696baa3b5609f22f5f786 |
| K06 | Work orders and the job queue | onboarding | MERGED | 218df0a6682089ff86d6a5cec5d882052d49905c | d775e65867f8e506b9f21ad0ceeffbff8b333fb9 |
| N01 | The caf command installed with 999 | 999 | MERGED | 46b110553267edaed104284da281523ffc5b42fa | 5279f291f7a2fe0375d6c96f6e4777d194df3b14 |
| N02 | Approvals and "show my campaign" for claude-nine by itself | 999 | MERGED | cf325a38c72a8c62af63938324f3386b2e11fe08 | 5128c81577980095e8ecbc37c151529961970772 |
| N03 | Scheduled checks on the person's yes | 999 | MERGED | af9cea6f820b165377e69939c5ec01c5e8cb9fdc | 6e35d6229fdf1832e0dc0aca270d3a94621e44d9 |
| F53a | Approval bridge (Command Center part) | command-center | MERGED | a48ab4ea0988b521779cf3cecc2cd5aa15593531 | 7ed155a49ce87326b9d5c76765ebeccb444bca7b |
| F53b | Approval bridge (onboarding part) | onboarding | MERGED | 70b5970a2e51c56c0b647bcc17283d7fe20ea969 | 5dc992a1f74e47a3341c4dea49771698d43a98ec |

### Rows added for F60 on 23 December 2026

| Row | State | Where it is proven |
| --- | --- | --- |
| F60-A1 Read each feature from input through adapters and failure returns | read: each `handle` (input Command -> module -> host child or store -> checked Result with failure_code, retry and recovery); every action has a live handler | `tests/F60/test_composition.py` (A1/A2/A3); cross-reference below |
| F60-A2 No dead handlers, unused placeholders, hidden grant, missing dependency or unreviewed change | pass | `tests/F60/test_composition.py::test_a2_every_action_has_one_live_handler_and_the_composition_is_only_glue`; only F60's owned paths changed |
| F60-A3 No execution, merge, publishing or certification in this stage | pass | same file, `test_a3_putting_the_engine_together_runs_nothing`; this handoff is the only merge preparation |
| F60-A4 Both ways, one record, all three doors, no app | pass | `tests/F60/test_doors.py::test_a4_both_ways_one_record_one_chain_one_approval_per_decision` |
| F60-A5 The whole promise, once (the example walk) | pass | `tests/F60/test_example_walk.py::test_the_whole_promise_once` |
| F60-A6 Three doors, one set of cards, gateway stopped | pass | `tests/F60/test_doors.py::test_a6_three_doors_one_set_of_cards_and_the_board_moves_with_the_gateway_down` |
| F60-A7 No adapter outside the host; both stand-ins give the same campaign | pass | `tests/F60/test_composition.py::test_a7_both_stand_in_hosts_give_the_same_campaign` and `test_a7_outside_the_openclaw_host_nothing_names_a_home_openclaw_folder_or_settings_file` |
| F60-A8 Every page ends with a passing look receipt and a Version B record; a page without one stops the walk by name; this file lists the foundations | pass | `tests/F60/test_example_walk.py::test_a_page_without_a_passing_look_or_without_version_b_stops_the_walk_by_name`; `looks.py` keeps the receipt F22's check gave on the page the question block changed (F22 marks it `needs_look`) |
| F60-W1 `Suppression(store=store)`; an opt-out survives a new object | pass | `tests/F60/test_joins.py::test_w1_an_opt_out_survives_a_new_suppression_object` |
| F60-W2 `Reconciler(now=now, store=store)`; a late correction reaches the owner | pass | `tests/F60/test_joins.py::test_w2_a_late_correction_is_seen_through_the_store` |
| F60-W3 `DecisionCalculator(now=..., started_at_of=...)` reading the real `split_run` | pass | `tests/F60/test_joins.py::test_w3_and_j3_the_decision_reads_the_start_the_real_split_wrote` |
| F60-W4 The Search draft kept where F16 looks, and one launch | pass | `tests/F60/test_ads_join.py::test_w4_and_j2_the_search_draft_and_its_one_launch` |
| F60-J1 Join F02 -> F42 (domain read) | pass | `tests/F60/test_joins.py::test_j1_the_real_domain_read_lets_a_split_start_or_refuses_with_the_set_up_step`: through `Engine`, F02's real `Access` domain reader (Skill 6's funnel list, host child played by a stand-in) and F42's real `split.start`; a connected domain lets the split begin, no domain, no funnel, an absent field, an unreadable answer or a deleted funnel's domain refuses with `CONNECT_DOMAIN_STEP` |
| F60-J2 Join F16 -> F18 (Search launch) | pass | `tests/F60/test_ads_join.py::test_w4_and_j2_the_search_draft_and_its_one_launch` and `test_j2_an_unknown_answer_is_never_sent_twice` |
| F60-J3 Join F44 -> F42 (start time) | pass | `tests/F60/test_joins.py::test_w3_and_j3_the_decision_reads_the_start_the_real_split_wrote` |
| F60FU2 The run script alone, from an account to a counted sale | pass | `tests/F60/test_real_entry.py::test_a_client_is_walked_from_an_account_to_a_counted_sale_by_the_run_script_alone`: `connect`, `campaign.start`, `page.build`, `page.install` and `count` (the same payment twice), each typed as a process of its own on a scratch OpenClaw box, with Skill 71's real `write_intake.py` and `assemble_page.py`. Played: the Convert & Flow account, the browser, and Skill 71's three measured checks and its look |

## Questions for a person, and rules the composition cannot decide

- **Two yeses for follow-up** (F26FU4): before `follow_up.draft`, ask for an `automation_write` yes and a `plan_build` yes on the workflow target (`{"kind": "workflow", "id": "<run>:<page_key>"}`), the second carrying `plan_answers = {"publish": "DRAFT", "reentry": "ONCE"|"ALLOW-MULTIPLE"}` matching `inputs.re_entry`; before `follow_up.turn_on`, ask for a `publish` yes and an `automation_write` yes on the same target. The dispatcher asks none of these by itself; whoever drives follow-up asks twice.
- **A step's own next step** (`Engine._next_step`, do_it_for_me only): `ads.choose` hands over `ads.write` (agent, marketing); `picture.make` that is not ready hands over `picture.collect` (agent, graphics). Every other next step is the owner's or an agent's call; nothing is invented.
- **No released module marks a destination page `published`** after `page.publish`: the walk of F60-A5 records the owner's yes by `destination.save` with the page's installed page id and state `published` (F21's own writer). A later candidate step is to let F45/F12 do that after the publish read-back.
- **Look after a page change**: F22's `page.add_question` and any F22 change set `needs_look` true and store no receipt. The composition keeps the receipt the next passing `page.check` (with look) returns, as the next page revision (`looks.py`), and moves the destination to it. A page with no passing look or a group's page with no Version B stops `pages.check_set` by name.

## Unresolved live dependencies

- **Where a split's own capture goes.** Skill 6 stops a split and reads its numbers only with a capture made on that same split and signed by a second person. `06-ghl-install-pages/tools/ghl_split_finish_capture_checklist.sh bind <evidence-dir> ...` writes it; the evidence dir is `split/<experiment id>` in the run folder, with every character other than a letter, a digit, `.`, `_` or `-` written as `-`. With no capture there, `split.finish` and `finish.promote` give the owner the by-hand steps.

These need a machine or an account that the offline build does not have; the engine refuses or switches off until one is handed in, and never pretends. The first three are the ones that stopped a real client from using the engine from start to finish; each says whether it is wired now (with the command) or still open.

1. **A command an agent can run** (the run script, `ufa/campaign/commands/run.py`): **wired**. `python3 -m ufa.campaign.commands.run --client <id> --run <id> --action <name> --inputs-file <json> [--target-file <json>] [--approval <id>]` builds `ufa.campaign.composition.compose()`, makes the Command with `campaign/commands/doors.py` `command_for` (door `chat`), calls `engine.dispatcher.submit` and prints the Result as one JSON line (exit 0 for done or waiting, 3 for refused, 4 for failed); an action that needs no campaign yet (`campaign.start`) works without `--run`. No model call, no network of its own.
2. **Connecting the client's one account** (`ufa/campaign/commands/connect.py`): **wired**. Run `python3 -m ufa.campaign.commands.run connect --client <id> --location <id> --domain <host>` to store the client's one Binding (optional `--location-name`, `--timezone`, `--currency`, `--workspace-id`, `--brand-id`, `--binding-id`, `--identity-ref`, and for ads `--ad-workspace-id`, `--ad-account-id`, `--channel`, `--page-id`, `--dataset-id`; a second account is refused), then run `python3 -m ufa.campaign.commands.run prove --client <id>` to run F02's own probe reader (Skill 6's capability probe). It keeps a proof with `Access.remember_proof` only when the reader's answer for an operation carries the owner's own recorded proof time (`last_proof_at`). A browser route alone is never a proof: `prove` lists it as `route_found` and stores nothing for it. `campaign.start` names the connect command when no account is connected.
3. **Real sign-ups, payments, bookings and attendance reaching the counts**: **wired**, while a live Convert & Flow reader is still open. `python3 -m ufa.campaign.commands.run count --client <id> --run <id> --kind sign_up|payment|booking|attendance --file <json>` counts each record once through `Counting` by the record's own id (a repeat is counted once); the daily import (`DailyImport` in the composition) counts what the host hands over with `convert_and_flow_records(client_id, run_id, period)` once per record's own id before it reconciles, and says so when the host hands over nothing. **Still open:** a live Convert & Flow reader. Until one exists the Convert & Flow source is registered as not connected: the daily reconciliation report says `convert_and_flow: not connected` in its gaps and gives it no total, so its `trusted` stays false (a test's decision checks its own split's count instead); the engine's own ledger is never read back as Convert & Flow's answer.
4. **Page read for Finish (F45) and Recovery (F46)** (F45FU2): the host interface has no page read at this base (`fetch_file` reads run files; `OpenClawHost._http` is Command Center's JSON call). `Engine(page_read=<callable(address) -> {ok, status, seconds, body, error, address}>)` hands it in; with none, F45 and F46 fall back to the module's own plain urllib read (`_http_get`), and in the offline build the page does not answer. Needs a host method from F02/F57 or an added interface question through the orchestrator.
5. **PLAi connection** (F16/F18): `Engine(plai=<proven connection>)` and `plai_browser=`. Without one, drafts are review-only export and `ads.launch` is switched off; F02's default probe does not yet prove any `ads.*` operation (it maps Skill 6 only), so a Search launch stays refused until a capability proof exists. A Search draft or launch is checked against a binding with `channel: "google_search"`, `permitted_operations` including the ads actions, a Google `ad_account_id` and a fresh capability report; a launch also needs the owner's `paid_launch` yes for the exact ad set and budget.
6. **Report channel** (F49): `Engine(report_channel=...)`; with none, `UnavailableChannel` reports that nothing was sent.
7. **Tracking reader** (F46) and Google/TikTok claim readings: `Engine(tracking_reader=...)`; with none, F46's tracking check reads the engine's own outcome ledger (a live assignment or outcome line is an arrival; an exposure line is a tracking event), never a live channel's reading. F35's channel readings are added only through `Sources.register_source`; no reader for a live channel is wired at this base.
8. **Conversation rules** (F28): `Engine(conversation_rules=...)`.
9. **Skill 6 live proofs** (What-Ultimate-Funnel-Does.md, "Eight things nobody has proven yet"): publishing by program, starting a split, stopping and keeping the winner, reading each version's numbers, a tag Convert & Flow makes, the hidden version-mark field surviving the hand-on, the look really being better, the split really lifting sign-ups, and a multi-block page on a real phone and computer. F42's results say "not yet proven live" until an owner proof is stored (`split_live_proof`).
10. **F57 standalone host** (claude-nine by itself): F57 is merged in the 999 repository (head `8b7f67114e4d073bba9ae3839b15710b26411fe1`), not part of the onboarding package. `compose()` on this repository with no host uses `OpenClawHost`. The claude-nine stand-in already passes every F60 test (`tests/F60/test_composition.py`, F60-A7).

## Batch manifest (deterministic) and Trevor's manual review order

**One batch merge per repository, in the order Command Center, then onboarding, then 999** (Trevor, 22 December 2026). Every unit of the ledger, in unit-id order within its repository:

- **Command Center**: D18, F51, F52, F54, F55, K01, K02, K04, F53a
- **onboarding**: D01, D02, D03, D04, D05, D06, D07, D08, D09, D10, D11, D12, D13, D14, D15, D16, D19, F01, F02, F03, F04, F05, F06, F07, F08, F09, F10, F11, F12, F13, F14, F15, F16, F17, F18, F19, F20, F21, F22, F23, F24, F25, F26, F27, F28, F29, F30, F31, F32, F33, F34, F35, F36, F37, F38, F39, F40, F41, F42, F43, F44, F45, F46, F47, F48, F49, F50, F59, F60, F61, F62, F63, K03, K06, F53b
- **999**: D17, F56, F57, F58, N01, N02, N03

The integrator writes every version marker, count, generated block, index and hash list; no lane did. Before the merge, each repository's GitHub checks must be green at the exact head; the merge is Trevor's word only.

**Trevor's manual review order** (the order of work and testing; the five releases of SuperFunnel-REA.md section 9 remain the walkthrough order):

1. Run F60's own suite offline and read its log: from `86-ultimate-funnel-ai`, `python3 -m unittest discover -s tests/F60 -p 'test_*.py'` prints the count: 24 tests at commit `26bf8fa4` (`test_example_walk.py` first: it walks the whole example from one sentence to the weekly report).
2. Read this file's "Eight connection points" and "Foundations" tables beside the feature table; check the heads against `ledger.json`.
3. Walk the five stages in stage order (1 contracts and Command Center run view; 2 creative, CRM, pages per audience and reporting; 3 testing; 4 full funnels and journeys; 5 standalone 999 and the SOPs), each feature's own tests from its report.
4. Read F42's "not yet proven live" wording and the list in "Eight things nobody has proven yet" (What-Ultimate-Funnel-Does.md). Those live proofs are Trevor's, on the approved test location; nothing here certifies them.
5. Review in this order the items that can only be checked by a person: the two-yes follow-up rules; the Search draft's binding and cap proofs; the page read F45/F46 needs.
6. Only then the one batch merge per repository, in the order above, on Trevor's word.

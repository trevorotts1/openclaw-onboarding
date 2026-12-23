# STUDIO — the app's commands, wired into the engine

**F92: engine integration for the app.** This file lists every app command, its input, its refusals and the
no-model list it stands on. The composition lives in `ufa/studio/composition/`; it wires F67 to F72 and F106
behind F66's registry, on the real store and the real handlers. No app command makes a model call. Nothing
here reaches a live account, starts a sandbox, merges, publishes or installs anything.

## How the app's commands are wired

```python
from ufa.studio.composition import compose, dispatcher_for, parse_header_line, origin_from_header

engine = compose(host)                 # real Store, Dispatcher, Approvals, Authority, Access, Skill71, Media
result = engine.dispatcher.submit(command)   # chat, the command line and a queued action all end here
dispatcher_for(client_id)              # F09's pending-commands script takes this as `compose`
```

- `compose(host)` builds the real `Engine` of F60's composition (`ufa.campaign.composition`) when it is
  folded in, and attaches the studio modules to its dispatcher. Until F60 is folded, `StudioEngine` builds
  the same real store, dispatcher, approvals, authority, access, Skill 71 adapter, media library, F39
  history and F66 registry, and mirrors phase one's `campaign.start` command. Putting it together starts
  nothing: no job, schedule, message, child process, browser or provider call.
- Registered handlers: `Blocks` (F67), `PageStyler` (F68), `PageHistory` (F69), `FunnelMap` (F70),
  `DashboardTiles` (F71), `QuizView` (F72) and `DesignImport` (106), plus F39 `History` (`page.change_text`,
  `page.undo`) and F09's own actions (`campaign.stop` and the rest).
- **No-model lists.** `tables.no_model_actions()` stays phase one's five (`campaign.set_mode`,
  `page.change_text`, `page.undo`, `approval.ask`, `approval.act`). Every one of the 26 app commands below is
  registered with `no_model=True` in `Dispatcher.no_model_commands()`. `campaign.stop` is phase one's own
  action registered without the flag, so `StudioEngine` adds it to `Dispatcher.no_model_commands()`; its
  input schema also accepts the contract's `run_id`. F09's pending-commands script accepts an action only
  when it is on `Dispatcher.no_model_commands()`.
- **Origin.** Every command takes an optional `origin` (`{"door": "app", "ref": "studio:<chat id>"}`). The
  dispatcher copies it onto every step and card event of that command; without an origin no event carries
  one. With an origin a stop also emits one `stopped` card and a Result naming pictures emits picture cards
  (F66).
- **Header line.** The app puts one fixed first line in front of every turn (F64 contract section 1):

  ```
  origin=<origin tag> | campaign=<run id or no campaign yet> | mode=<working mode> | Use Skill 86 for this campaign.
  ```

  `parse_header_line(line)` gives `{origin_tag, campaign_run_id, working_mode, fixed_words}` back and raises
  `ValueError` for any other line; `render_header_line` builds one; `origin_from_header` gives the command's
  `origin`. When `campaign_run_id` is `null`, the agent starts the campaign with phase one's own commands
  (`campaign.start`) before the app's work, passing the same origin.
- **The pack.** `pack/manifest.json` (F114) takes the whole `86-ultimate-funnel-ai/ufa` folder, so the
  composition travels in the pack; the integrator adds `tests/F92` to the manifest at fold-in, as the swarm
  document says for every new engine piece.

## The app commands

Every command below is a no-model command: input is checked against its schema (a broken shape raises
`ContractError` before a Result), an unknown action is refused with `unsupported`, a stale target with
`stale_revision`, and a repeated request key returns the first Result. Each row names the no-model list:
`Dispatcher.no_model_commands()` through F66's studio registry, except `campaign.stop`.

| Command | Piece | Input | Refusals and limits | No-model list |
| --- | --- | --- | --- | --- |
| `campaign.stop` | F66 | `run_id` (F09 reads `command.run_id`) | Refuses `unavailable` with no authority; cancels what has not started and sets aside an unanswered write; never hides an already-finished result; with an origin emits one `stopped` card | `Dispatcher.no_model_commands()` (F09 own action; added by the studio composition) |
| `page.block_map` | F67 | `page`, `revision` | Refuses `stale_revision` when the revision is not current; `missing_prerequisite` when the page, revision or stored HTML is not there; `invalid_input` for a wrong target, id or shape; emits one `block_map` card; changes nothing | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `page.move_section_up` | F67 | `page`, `revision`, `block_id` | Refuses `stale_revision`; `invalid_input` for a non-section or the first section; `missing_prerequisite` missing HTML; writes one revision, undo point and card, checked by Skill 71 | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `page.move_section_down` | F67 | `page`, `revision`, `block_id` | Refuses as move up; the last section cannot move down | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `page.copy_section` | F67 | `page`, `revision`, `block_id` | Refuses as above; only a top-level section can be copied; new element ids are made unique | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `page.hide_section` | F67 | `page`, `revision`, `block_id` | Only a section or a picture; `invalid_input` when already hidden; stale revision and missing HTML refused | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `page.show_section` | F67 | `page`, `revision`, `block_id` | Only a section or a picture; `invalid_input` when already shown; stale revision and missing HTML refused | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `page.delete_section` | F67 | `page`, `revision`, `block_id` | Refuses a section holding the page's only form or only way forward; only a top-level section; stale revision and missing HTML refused | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `page.set_style` | F68 | `page`, `revision`, `block_id`, `property`, `value` | Refuses `invalid_input` for a property or value outside the fixed list, a picture property on text (or the reverse), corner outside 0–48, opacity outside 10–100, a colour outside the page palette and brand colours, markup/script/style in a value, or a bad link; `stale_revision`; `missing_prerequisite`; a failed page check is kept as a blocked draft | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `page.swap_picture` | F68 | `page`, `revision`, `block_id`, `media_ref` | Refuses `invalid_input` for a non-picture block or bad id; `missing_prerequisite` when the media library has no such picture; `check_failed` for an incomplete library item; keeps the size box and alt text | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `page.history` | F69 | `page` | Refuses `missing_prerequisite` when the page or its time and maker are not stored; `invalid_input` for another campaign's page id; read only; emits one `history_list` card | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `page.versions` | F69 | `page` | Refuses `missing_prerequisite` when no version is stored; read only; gives each version one tag and whether it is live; emits one `versions_list` card | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `page.undo_revision` | F69 | `page`, `revision`, `block_id` (`"page"`) | Refuses `stale_revision`; `invalid_input` when there is nothing to undo; `missing_prerequisite` when the target revision is gone; writes a new revision and never deletes | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `page.redo_revision` | F69 | `page`, `revision`, `block_id` (`"page"`) | Refuses as undo; `invalid_input` when there is nothing to redo; a new change after an undo ends the redo line | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `page.restore_revision` | F69 | `page`, `revision`, `block_id` (`"page"`), `target_revision` | Refuses `invalid_input` when the target is not a revision of this page; `missing_prerequisite`; `stale_revision`; writes a new revision equal to the chosen one | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `map.read` | F70 | `target`: `target_kind` (`quiz`, `page_set`, `campaign`), `target_id` | Refuses `invalid_input` for an unknown kind or a target of another campaign; `missing_prerequisite` when the quiz, page set or destination is not stored; stores nothing except its `map` card (and `links` card for a campaign with an origin) | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `tile.data` | F71 | `measure`, `grouping`, `period` (`days` 1/7/30 or a date range), `filters` (`campaign_id`, `source`, `ad_network`) | Out-of-catalogue input is refused at input checking (`invalid_input`); an empty or stale ledger is `done` with `no_data_reason`; every number carries its source and reconciliation time; `not counted` is never zero | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `tile.request` | F71 | `title`, `measure`, `grouping`, `period`, `filters` | `invalid_input` naming the available measures, groupings, filters and periods when anything is outside the catalogue; stores nothing on refusal; emits one `tile_request` card | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `quiz.step_pages` | F72 | `page`, `revision` | Refuses `invalid_input` for another campaign's quiz; `missing_prerequisite` without a stored draft, page or style shell; `stale_revision`/`conflict` when the saved page moved on; writes preview files and one `quiz_steps` card | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `quiz.change_text` | F72 | `page`, `revision`, `block_id`, `offset`, `old_words`, `new_words` | `invalid_input` for wrong words, offset, markup or a non-word block; `stale_revision`; `conflict` for an ambiguous block id; protected-trait and path checks refuse; writes new quiz/page revisions with an undo point and one card | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `quiz.add_step` | F72 | `page`, `revision`, `block_id` | `missing_prerequisite` when the neighbour step or its answers are missing; path checks refuse an unmapped answer; the new step carries placeholder words marked "to be written" and cannot be offered for publishing | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `quiz.remove_step` | F72 | `page`, `revision`, `block_id` | `invalid_input` for the last remaining step; every path is re-checked and a refusal writes nothing; stale revision refused | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `quiz.move_step_up` | F72 | `page`, `revision`, `block_id` | `invalid_input` for the first step; every path re-checked; stale revision refused | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `quiz.move_step_down` | F72 | `page`, `revision`, `block_id` | `invalid_input` for the last step; every path re-checked; stale revision refused | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `design.import` | F106 | `link` (an https Figma link to one frame or one file) | `missing_prerequisite` "not linked" with no call when no token; `invalid_input` for any other link; `provider_refused` rate limit with "try again at"; `not_authorized`, `missing_prerequisite`, `check_failed`, media refusal or `unknown_outcome`; at most 3 Figma API calls; one design reference and, with an origin, one `design` card | `Dispatcher.no_model_commands()` (F66 studio registry) |
| `design.link_state` | F106 | none | Refuses any other input shape; `done` with "linked" or "not linked" only; makes no call and stores nothing | `Dispatcher.no_model_commands()` (F66 studio registry) |

## Reading a turn from the app

`INSTRUCTIONS.md` section 7 and `EXAMPLES.md` example 8 teach the agent the same rule the parser checks:
read the header line, pass its `origin` on every command, and start the campaign with phase one's own
commands when the header says `no campaign yet`. A section is written only when the owner asks. The header
line is never stored with the owner's words and never drawn on a screen.

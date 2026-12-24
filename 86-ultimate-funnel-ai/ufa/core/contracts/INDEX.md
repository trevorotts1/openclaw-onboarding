# The frozen contracts: where everything is

Every feature of the engine builds against this folder and nothing else of F01. It is locked once F01
is accepted. A later feature may ask the orchestrator to add an optional field or a missing interface;
nothing here is removed, renamed or given another meaning without Trevor.

Import from the skill folder (`86-ultimate-funnel-ai/`):

```python
from ufa.core.contracts import records, tables, interfaces    # the engine
from ufa.core.contracts import stand_ins, contract_tests      # tests only
```

## The files

| File | What it holds |
| --- | --- |
| `__init__.py` | Makes this folder a package. |
| `records.py` | The one door for a record: `check`, `encode` (before a write), `decode` (after a read), `new`, `result_for`, `check_shape`, `default_account_flags`, `payload_digest`, `time_text`. |
| `validate.py` | Reads the schema files. Standard library only. |
| `tables.py` | Reads the tables: `steps`, `actions`, `approved_as`, `no_model_actions`, `skill_for`, `examples`. |
| `interfaces.py` | Every calling interface, the refusals a module may raise, and the eight questions the host answers. |
| `stand_ins.py` | A stand-in for every interface. |
| `contract_tests.py` | The tests the stand-in and the real module both pass. |
| `actions.json` | Every action a Command may name, with its module, the yes it needs, its inputs, outputs and one example. |
| `steps.json` | The fixed list of step names, each in plain words. |
| `which-skill.json` | Which skill does which job, with its entry point. |
| `examples.json` | One valid example of every contract, event and shape. Another repository may copy one as a fixture. |
| `schemas/assignment_outcome.json` | Assignment and outcome. One line of the outcome ledger. The four record types are kept apart and nothing already written is changed. |
| `schemas/binding.json` | Binding. Which accounts belong to one client. It holds no secret value. |
| `schemas/campaign.json` | Campaign. One campaign record that every door reads and writes. The three states are separate facts: a finished build can have no live ad. |
| `schemas/card_event.json` | Card event. Something made for the owner to look at. It carries only what the engine already holds. |
| `schemas/command.json` | Command. One request, the same whichever door it came through. |
| `schemas/common.json` | The small shared parts of every contract, event and shape. |
| `schemas/creative.json` | Creative. One ad in its real words. A count or a placeholder never stands in for them. |
| `schemas/decision.json` | Decision. What the calculation says about one test (F44 writes it, the learning ledger of D15 reads it). Words alone never decide. |
| `schemas/destination.json` | Destination. Where one ad promise leads, and for a set of audience pages which page fits which click. |
| `schemas/experiment.json` | Experiment. One test between the two stored versions of one page, fixed before the first visitor. |
| `schemas/job.json` | Job. One due step in the store's queue. Any runner may claim it; it is done once. |
| `schemas/named_event.json` | Any other named event. The envelope of every event that is not a step or a card: run (registers the campaign with the view, and tells it of a new revision), mode, routing, alert, recommendation, numbers, check_in. |
| `schemas/release.json` | Release. One change to what visitors get, with what was there before. |
| `schemas/report.json` | Report. One client's report for one fixed period. Sent is not read. |
| `schemas/result.json` | Result (also called Receipt). What came of one Command. Receipt and Result are the same object. |
| `schemas/shapes.json` | What the interfaces hand to each other. None of these is an eleventh contract. |
| `schemas/step_event.json` | Step event. One step of a campaign. The five board fields (stage, stage_state, approval_id, result_ref, origin) are optional. |
| `schemas/stored_record.json` | Stored record. Anything else a feature keeps in the one store, always with the client's id. The body of a kind named in shapes.json is checked against it. |

## The ten contracts

A record is a plain dict. An unknown schema version, a missing identity field, an account left to a
default and a secret value are all refused, on the way in and on the way out.

| Name | Schema | Its id field | Written |
| --- | --- | --- | --- |
| `campaign` | `schemas/campaign.json` | `run_id` | once per revision |
| `destination` | `schemas/destination.json` | `destination_id` | once per revision |
| `release` | `schemas/release.json` | `release_id` | once per revision |
| `binding` | `schemas/binding.json` | `binding_id` | once per revision |
| `command` | `schemas/command.json` | `command_id` | once |
| `result` | `schemas/result.json` | `command_id` | once |
| `creative` | `schemas/creative.json` | `creative_id` | once per revision |
| `assignment_outcome` | `schemas/assignment_outcome.json` | `record_id` | once |
| `experiment` | `schemas/experiment.json` | `experiment_id` | once per revision |
| `report` | `schemas/report.json` | `report_id` | once per revision |

"Receipt" and "Result" are the same object: `result`.

## The events, and the other stored records

| Name | Schema | Its id field | Written |
| --- | --- | --- | --- |
| `step_event` | `schemas/step_event.json` | `event_id` | once |
| `card_event` | `schemas/card_event.json` | `event_id` | once |
| `named_event` | `schemas/named_event.json` | `event_id` | once |
| `decision` | `schemas/decision.json` | `decision_id` | once |
| `job` | `schemas/job.json` | `job_id` | once |
| `stored_record` | `schemas/stored_record.json` | `record_id` | once per revision |

* A step event may carry five board fields: `stage`, `stage_state`, `approval_id`, `result_ref`, `origin`. The
  store's one emitter gets the first two from the stage reporter (K03); no other feature works them out.
* `named_event` is every event that is not a step or a card: `run`, `mode`, `routing`, `alert`,
  `recommendation`, `numbers`, `check_in`, and any later one.
* `stored_record` is for whatever else a feature keeps: `store.put("page_plan", record)`. Four kinds are shared
  by several features and have a fixed body: `page_revision`, `offer`, `recommendation`, `alert`.
* A step with `on_board` false in `steps.json` (a running test, a report, one instruction) has no stage and makes
  no card. Every other step has exactly one stage.

## The shapes the interfaces hand to each other

All in `schemas/shapes.json`; check one with `records.check_shape(name, value)`.

| Name | What it is |
| --- | --- |
| `ad_match_brief` | What a page must repeat from the ad (F62 writes it, Skill 71 reads it as its ad_match file). |
| `design_record` | What the page was made from (D13's design-record.json); file and sha256 name Skill 71's own file. |
| `look_receipt` | How the look went (D11's result file). blocked: three rounds failed. |
| `version_b_record` | The one idea version B tests (D15's version-b.json). |
| `page_revision` | The body of a stored record of the kind page_revision. record_id is '<run_id>:<page_key>:<version>'. |
| `offer` | The body of a stored record of the kind offer (F06). The record's revision is the campaign's offer_revision. |
| `recommendation` | The body of a stored record of the kind recommendation (F41). |
| `alert` | The body of a stored record of the kind alert (F46). |
| `fact` | Fields: `name`, `value`, `source`, `state`. |
| `figure` | One number with what it was divided by and where it came from. |
| `freshness` | Fields: `source`, `last_good_at`, `state`. |
| `model_connection` | How to reach the model for one role. |
| `child_result` | What a child process answered. Every setting value it was given is blanked out. |
| `worker` | Fields: `session_id`, `state`, `line`. |
| `owner_message` | Fields: `message_key`, `state`, `line`. |
| `event_answer` | Fields: `state`, `line`. |
| `lease` | Fields: `client_id`, `name`, `holder`, `epoch`, `until`. |
| `delivery` | Fields: `sent`, `left`, `last_answer`. |
| `access_report` | What this client's accounts allow today, operation by operation (F02). |
| `run_view` | What Command Center's read route returns for one run (F52), read through F02. |
| `approval_request` | Fields: `kind`, `action`, `object`, `plan` (one line, up to 2500 characters), `audience`, `amount`, `expires_at`, `undo`; optional `plan_answers`: `publish` is `DRAFT`, `reentry` is `ONCE` or `ALLOW-MULTIPLE`. |
| `approval_kind` | One of: `plan_build`, `paid_asset_budget`, `publish`, `automation_write`, `traffic_routing`, `paid_launch`, `report_delivery`. |
| `approval` | One request and, once the owner has answered, its one decision. |
| `publish_gate` | Where Skill 6's publish gate finds the copied decision. |
| `grant` | A yes that holds for this action at this moment (F03). |
| `interruption` | Fields: `stopped_jobs`, `to_reconcile`. |
| `playbook_rules` | Fields: `path`, `primary_record`, `quality_event`, `restricted_category`, `needs_review`. |
| `gate_answer` | Fields: `allowed`, `missing`. |
| `click` | One click as F21's rules see it. No personal detail. |
| `page_choice` | Fields: `page_key`, `source_precision`, `reason`. |
| `resolved_source` | Fields: `promise_id`, `destination_id`, `source_precision`, `link_version`. |
| `page_versions` | Only a published page takes traffic, and only a running test sends any of it to version B. |
| `link` | Fields: `page_key`, `audience_tag`, `place`, `address`. |
| `outcome_counts` | Fields: `assigned`, `by_kind`, `unattributed`, `mature_by_kind`. |
| `reconciliation` | Fields: `period`, `sources`, `gaps`, `unmatched`, `corrections`, `trusted`. |
| `source_reading` | Fields: `read_at`, `total`, `spend`, `ids`, `given_by_owner`. |
| `combination` | Fields: `headline_from`, `text_from`, `picture_from`. |
| `suppression` | Fields: `excluded`, `reason`. |
| `tracking_tags` | Fields: `tags`. |
| `tick_summary` | Fields: `ran`, `missed`, `next_due_at`. |
| `work_order` | Fields: `posted`, `card_ref`, `job_id`, `reason`. |
| `test_numbers` | Fields: `version`, `visits`, `sign_ups`. |

## Every interface, its stand-in and its contract test

The interface is in `interfaces.py`, the stand-in in `stand_ins.py`, the test in `contract_tests.py`. A test class
without a name of its own in that file is `CONTRACT_TESTS["<interface>"]`.

| Interface | Protocol | Built by | Stand-in | Contract test |
| --- | --- | --- | --- | --- |
| `host` | `Host` | F02 and F57 | `OpenClawHostStandIn`, `ClaudeNineHostStandIn` | `HostContract` |
| `store_connector` | `StoreConnector` | F04 | `StoreConnectorStandIn` | `StoreConnectorContract` |
| `records` | `Records` | F04 | `StoreStandIn` | `RecordsContract` |
| `command_log` | `CommandLog` | F04 | `StoreStandIn` | `CommandLogContract` |
| `emitter` | `Emitter` | F04 | `StoreStandIn` | `EmitterContract` |
| `job_queue` | `JobQueue` | F04 | `StoreStandIn` | `JobQueueContract` |
| `leases` | `Leases` | F04 | `StoreStandIn` | `LeasesContract` |
| `authority` | `Authority` | F03 | `AuthorityStandIn` | `AuthorityContract` |
| `approvals` | `Approvals` | F53 | `ApprovalsStandIn` | `ApprovalsContract` |
| `access` | `Access` | F02 | `ModuleStandIn("access")` | `AccessContract` |
| `models` | `Models` | F05 | `ModelsStandIn` | `ModelsContract` |
| `intake` | `Intake` | F06 | `ModuleStandIn("intake")` | `IntakeContract` |
| `playbooks` | `Playbooks` | F10 | `ModuleStandIn("playbooks")` | `PlaybooksContract` |
| `stage_reporter` | `StageReporter` | K03 | `StageReporterStandIn` | `StageReporterContract` |
| `work_orders` | `WorkOrders` | K06 | `WorkOrdersStandIn` | `WorkOrdersContract` |
| `dispatcher` | `Dispatcher` | F09 | `DispatcherStandIn` | `DispatcherContract` |
| `full_funnel_gate` | `FullFunnelGate` | F08 | `ModuleStandIn("full_funnel_gate")` | `FullFunnelGateContract` |
| `routes` | `Routes` | F21 | `RoutesStandIn` | `RoutesContract` |
| `history` | `History` | F39 | `ModuleStandIn("history")` | `HistoryContract` |
| `chooser` | `Chooser` | F43 | `ChooserStandIn` | `ChooserContract` |
| `tracking_plan` | `TrackingPlan` | F33 | `ModuleStandIn("tracking_plan")` | `TrackingPlanContract` |
| `creative_mix` | `CreativeMix` | F17 | `ModuleStandIn("creative_mix")` | `CreativeMixContract` |
| `suppression` | `Suppression` | F20 | `ModuleStandIn("suppression")` | `SuppressionContract` |
| `outcomes` | `Outcomes` | F36 | `OutcomesStandIn` | `OutcomesContract` |
| `reconciliation` | `Reconciliation` | F37 | `ReconciliationStandIn` | `ReconciliationContract` |
| `metrics` | `Metrics` | F38 | `ModuleStandIn("metrics")` | `MetricsContract` |
| `experiments` | `Experiments` | F40 | `ModuleStandIn("experiments")` | `ExperimentsContract` |
| `decisions` | `Decisions` | F44 | `DecisionsStandIn` | `DecisionsContract` |
| `learning_ledger` | `LearningLedger` | D15 | `LearningLedgerStandIn` | `LearningLedgerContract` |
| `recommendations` | `Recommendations` | F41 | `ModuleStandIn("recommendations")` | `RecommendationsContract` |
| `recovery` | `Recovery` | F46 | `ModuleStandIn("recovery")` | `RecoveryContract` |
| `reports` | `Reports` | F48 | `ModuleStandIn("reports")` | `ReportsContract` |
| `scheduler` | `Scheduler` | F50 | `ModuleStandIn("scheduler")` | `SchedulerContract` |
| `skill71` | `Module` | F22 | `ModuleStandIn("skill71")` | `Skill71Contract` |
| `skill06` | `Module` | F25 | `ModuleStandIn("skill06")` | `Skill06Contract` |
| `skill44` | `Module` | F26 | `ModuleStandIn("skill44")` | `Skill44Contract` |
| `skill48_selection` | `Module` | F11 | `ModuleStandIn("skill48_selection")` | `Skill48SelectionContract` |
| `skill48_creative` | `Module` | F12 | `ModuleStandIn("skill48_creative")` | `Skill48CreativeContract` |
| `skill49` | `Module` | F23 | `ModuleStandIn("skill49")` | `Skill49Contract` |
| `skill38` | `Module` | F28 | `ModuleStandIn("skill38")` | `Skill38Contract` |
| `graphics` | `Module` | F13 | `ModuleStandIn("graphics")` | `GraphicsContract` |
| `media` | `Module` | F14 | `ModuleStandIn("media")` | `MediaContract` |
| `plai` | `Module` | F16 | `ModuleStandIn("plai")` | `PlaiContract` |
| `forms` | `Module` | F24 | `ModuleStandIn("forms")` | `FormsContract` |
| `form_builder` | `Module` | F27 | `ModuleStandIn("form_builder")` | `FormBuilderContract` |
| `full_funnel` | `Module` | F08 | `ModuleStandIn("full_funnel")` | `FullFunnelContract` |
| `split` | `Module` | F42 | `ModuleStandIn("split")` | `SplitContract` |
| `report_delivery` | `Module` | F49 | `ModuleStandIn("report_delivery")` | `ReportDeliveryContract` |

The store of F04 is one object behind five interfaces: `Store` in `interfaces.py`, `StoreStandIn`, and
`StoreContract`, which runs all five tests at once.

**When you build the real module**, prove it with the same test:

```python
class TestSkill71(contract_tests.CONTRACT_TESTS["skill71"], unittest.TestCase):
    def make(self, world):        # "works", "refuses" or "no_answer"
        ...
```

**When you use another feature's module**, take its stand-in:

```python
history = stand_ins.ModuleStandIn("history")                                # answers with the frozen examples
skill71 = stand_ins.ModuleStandIn("skill71", world="no_answer")             # or refuses
approvals = stand_ins.ApprovalsStandIn(); approvals.owner_decides("client-a", "approval-1", "approved")
```

## The host: eight questions

`Host` in `interfaces.py`. Two stand-ins, `OpenClawHostStandIn` and `ClaudeNineHostStandIn`; the real ones are F02 and F57.

| Question | Method |
| --- | --- |
| who does the model work | `model_connection` |
| where each outside skill's folder is | `skill_folder` |
| the named settings a child process needs | `run_child` |
| the store's database connection | `store_connection` |
| the run's working folder and its files by path | `run_folder`, `keep_file`, `fetch_file` |
| how a Skill 71 worker session is started | `start_skill71_worker` |
| how the owner is messaged | `message_owner` |
| where a finished event is sent | `send_event` |

## Every action a Command may name

A yes in the third column is asked for again at the moment of action (`authority.check`). Three small steps go ahead on
the yes of the larger action they belong to (`covered_by`): `page.publish` in `page.restore`, `convert_flow.split_step`
in `split.start` and `split.finish`, and `records.write` in `form.prerequisites`. A later feature adds an action with
`dispatcher.register`, never by editing `actions.json`; its commands are checked against the input schema given there.

| Action | Module | The yes it needs | Runs with no model | Built by |
| --- | --- | --- | --- | --- |
| `campaign.set_mode` | `dispatcher` | none | yes | F09 |
| `page.change_text` | `history` | none | yes | F39 |
| `page.undo` | `history` | none | yes | F39 |
| `approval.ask` | `approvals` | none | yes | F53 |
| `approval.act` | `dispatcher` | none | yes | F09 |
| `campaign.open_workspace` | `dispatcher` | none | no | F09 |
| `offer.read_profile` | `intake` | none | no | F06 |
| `offer.scan_page` | `intake` | none | no | F06 |
| `page.build` | `skill71` | none | no | F22 |
| `page.build_version_b` | `skill71` | none | no | F22 |
| `page.change_by_asking` | `skill71` | none | no | F22 |
| `page.add_question` | `skill71` | none | no | F22 |
| `page.check` | `skill71` | none | no | F22 |
| `page.install` | `skill06` | none | no | F25 |
| `page.publish` | `skill06` | `publish` | no | F25 |
| `page.put_back` | `skill06` | none | no | F25 |
| `convert_flow.form_step` | `skill06` | none | no | F25 |
| `convert_flow.split_step` | `skill06` | `traffic_routing` | no | F25 |
| `convert_flow.split_read` | `skill06` | none | no | F25 |
| `records.read` | `skill44` | none | no | F26 |
| `records.write` | `skill44` | `automation_write` | no | F26 |
| `follow_up.write` | `skill44` | none | no | F26 |
| `follow_up.draft` | `skill44` | `automation_write` | no | F26 |
| `follow_up.turn_on` | `skill44` | `publish` | no | F26 |
| `follow_up.restore` | `skill44` | `automation_write` | no | F26 |
| `form.prerequisites` | `forms` | `automation_write` | no | F24 |
| `destination.save` | `routes` | none | no | F21 |
| `form.build` | `form_builder` | none | no | F27 |
| `ads.propose` | `skill48_selection` | none | no | F11 |
| `ads.choose` | `skill48_selection` | none | no | F11 |
| `ads.write` | `skill48_creative` | none | no | F12 |
| `picture.make` | `graphics` | `paid_asset_budget` | no | F13 |
| `picture.collect` | `graphics` | none | no | F13 |
| `picture.store` | `media` | none | no | F14 |
| `ads.draft` | `plai` | none | no | F16 |
| `ads.launch` | `plai` | `paid_launch` | no | F16 |
| `ads.read_delivery` | `plai` | none | no | F16 |
| `page_set.build` | `skill49` | none | no | F23 |
| `conversation.assign` | `skill38` | none | no | F28 |
| `full_funnel.start` | `full_funnel` | none | no | F08 |
| `test.register` | `experiments` | none | no | F40 |
| `split.start` | `split` | `traffic_routing` | no | F42 |
| `split.read_numbers` | `split` | none | no | F42 |
| `split.finish` | `split` | `traffic_routing` | no | F42 |
| `page.restore` | `recovery` | `publish` | no | F46 |
| `report.send` | `report_delivery` | `report_delivery` | no | F49 |

## Where the tests of this folder are

`tests/F01/test_records.py` (contracts and events), `tests/F01/test_stand_ins.py` (every stand-in against its contract
test) and `tests/F01/test_tables.py` (the tables and this index). `tests/F01/records-1.0.json` holds records exactly as
version 1.0 first stored them. From the skill folder: `python3 -m unittest discover -s tests/F01 -p 'test_*.py'`.

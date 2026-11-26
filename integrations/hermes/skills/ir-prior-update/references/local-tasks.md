# Local Tasks

Use the deployed client on the same host. Set `IR_PROJECT` to the actual project root. [Skill entry point and operating rules](../SKILL.md)

```bash
IR_CLIENT="$IR_PROJECT/scripts/agent_update.py"
/usr/bin/python3 -B "$IR_CLIENT" ping
/usr/bin/python3 -B "$IR_CLIENT" plan --species ath
/usr/bin/python3 -B "$IR_CLIENT" start --species ath --max-samples 1 --request-id ath-example-001
/usr/bin/python3 -B "$IR_CLIENT" status --task-id ath-example-001 --tail 2048
/usr/bin/python3 -B "$IR_CLIENT" resume --task-id ath-example-001 --request-id ath-example-001-retry1
```

Choose the command that matches the request. Start or resume within the authorized scope and budget using actual request IDs. The initial `request-id` becomes the `task-id`. The scientific `batch-id` identifies an update cycle.

## Explicit publication

Use `plan --publish-only` to preview the publication scope. After the user explicitly requests publication, check that the `ping` response lists `manual-publication-v1` in `capabilities`. Publication uses the complete frozen group of compatible evidence and skips per-sample processing. The sample budget is 0. Select the group with `--species` and omit accession filters. Replace the example request ID before submitting.

```bash
/usr/bin/python3 -B "$IR_CLIENT" start --species ath --publish-only --request-id ath-publication-001
```

## Find the original task

If you have only the scientific `batch-id`, find its `task-id` in verified receipts under `$IR_PROJECT/state/agent/tasks/records/` before querying status. Read the scope and attempts for the recorded task type.

## Idempotency and limits

Choose and record a stable `request-id` for each new `start`, `deliver`, or `resume` request. If a reply is lost, query status or resubmit with the same ID and parameters. A different ID may start new work. Each resume request has its own ID and replaying that ID runs it only once.

Scientific tasks accept repeatable `--species` and `--accession` selectors, plus `--skip-discovery`, `--discovery-source`, `--download-backend`, `--download-timeout`, `--download-retries`, `--discovery-limit`, and `--max-samples`. The API accepts 1–10 sample attempts per execution. The default download timeout is 900 seconds. Each task permits up to four authorized executions. Use the project's maintenance entry points for custom paths, scientific settings, project-scoped discovery, standalone historical cycle recovery, and forced publication. See `--help` for the task client's exact options.

A scientific resume grants the original per-execution budget again. `total_attempt_budget` records the authorized maximum. Use actual attempts to check the user's cumulative limit. Stop recovery and explain the limit if it cannot be met. Successfully completed tasks replay their frozen results. Process deferred samples through a new authorized update.

## Retry delivery only

Check that the `ping` response lists `delivery-v1` in `capabilities`. Reuse the source task's fixed plan when it is available.

```bash
/usr/bin/python3 -B "$IR_CLIENT" deliver --source-task ath-example-001 --target website --request-id ath-delivery-001
/usr/bin/python3 -B "$IR_CLIENT" status --task-id ath-delivery-001
/usr/bin/python3 -B "$IR_CLIENT" resume --task-id ath-delivery-001 --request-id ath-delivery-001-retry1
```

Use `--target resources` for resources. Pass `--target` twice to select both targets. Choose either `--source-task` or `--species`. If the original plan is absent or superseded, explicitly select the current formal release.

```bash
/usr/bin/python3 -B "$IR_CLIENT" deliver --species ath --target website --request-id ath-current-delivery-001
```

Delivery has a sample budget of 0 and permits up to four authorized executions. It preserves the original scientific receipt and the fixed release selection. If the task returns `DELIVERY_ONLY_REPAIR_REQUIRED`, retry delivery independently.

## Read task results

1. `ok` reports whether the interface call succeeded. Check the task outcome separately.
2. `execution.state` reports whether the execution is queued, running, unknown, or stopped. `execution.outcome` records its terminal result. `phase` is a compatibility field.
3. `result.kind` identifies the result type. An `update_result` contains scientific `summary` and `groups` fields. Check `science_outcome` separately from any delivery failure. A `delivery_result` contains the `job_id` and target outcomes.
4. `result.delivery` and `errors` describe resource delivery, website delivery, and failures. When `result_replayed=true`, the counts belong to the original execution. Keep unknown historical fields as `null`. A `retryable` result still requires authorization to execute again.

Tasks normally continue after Hermes exits or the API restarts. A server reboot terminates computation. After a reboot, query the original task before resuming. Resolve unknown execution states before starting new work. If the user asks to stop a task, use the owner-side procedure because the API has no stop operation. [Stop the requested execution](operations.md#stop-the-requested-execution)

Use a separate verified mechanism for scheduled notifications. [Progress reports](progress-reports.md)

The full contracts are in the project documents `docs/local-task-interface.md`, `docs/task-result-contract.md`, and `docs/delivery-recovery.md`.

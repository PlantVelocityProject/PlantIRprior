---
name: ir-prior-update
description: Use when a user requests PlantIRagent IR prior previews, long-read sample discovery, evidence updates, task status or recovery, formal publication, IR Viewer archiving, or resource and website delivery.
metadata:
  hermes:
    tags: [plantiragent, ir-prior, bioinformatics, automation]
---

# PlantIRagent IR Prior Updates

[中文版](references/zh/skill.md)

Use the task client, scientific entry points, and receipts supplied by the PlantIRagent deployment. Set `IR_PROJECT` to the project root. Before calling the task interface, use `ping` to check that the reported `project` and `owner` match the deployment configuration. The official `run_*.sh` entry points use the project's designated SIF image. [Local task commands](references/local-tasks.md)

The species codes are `ath` (Arabidopsis), `gmx` (soybean), `osa` (rice), `sly` (tomato), and `zma` (maize).

## Choose the entry point

| Request | Entry point | Scope |
| --- | --- | --- |
| Offline preview | `agent_update.py plan` | Plan from the existing sample catalog |
| Online discovery preview | `run_discovery.sh --dry-run` | Search remote archives and save a review batch. Applying the batch and downloading reads are separate steps. |
| Background update | `agent_update.py start` | Discover samples and accumulate per-sample evidence |
| Formal publication | `agent_update.py start --publish-only` | Aggregate, validate, publish, and deliver existing evidence with zero sample attempts |
| Progress check | `agent_update.py status` | Read execution status and receipts using the original `task-id` |
| Scientific task recovery | `agent_update.py resume` | Resume with the original scope and settings within the authorized budget |
| Resource or website delivery repair | `agent_update.py deliver` | Reuse fixed published versions with zero sample attempts |
| Stop a task | Follow the procedure for the original unit or process | Stop only the specified execution and report after confirming it has exited |

Use the existing project scripts for standalone discovery, historical cycle recovery, and authorized maintenance. Check the original task's scope and status before choosing an operation. [Operations and recovery](references/operations.md)

## Sample scope and task recovery

- Determine species and accession scope from the request or verified metadata. For project-scoped computation, obtain a verified, nonempty accession set and pass each accession with `--accession`. The `--project` option applies only to discovery.
- Run updates serially. The default is 10 sample attempts per execution across the selected species. The task interface accepts 1–10 attempts. The direct update entry point accepts `--max-samples 0` for an unlimited run. Discovery enrichment has a separate budget of 100 runs by default. Before resuming, check actual attempts against the user's cumulative limit.
- Record the `request-id`, `task-id`, scientific batch ID, scope, and receipts. If a reply is lost, query the original task. To resubmit the same request, reuse its ID and parameters. Resolve an unknown execution state before starting new work.
- Determine evidence readiness through the shared checks for file contents, compatibility with the current scientific request, and admission of the full group. Use the original admission records for historical evidence and preserve unknown parameters. Completed tasks replay their frozen result. Later updates process deferred samples.
- Use the registered scientific settings for ordinary updates. Database initialization, forced publication, sample withdrawal, and manual cleanup belong to separate maintenance operations. Run full `--verify-evidence` when the user explicitly requests it. Use status and receipts for routine queries.

## Scientific publication and website delivery

Retrieve metadata from the original archive. SRR maps to NCBI, ERR to ENA, DRR to DDBJ, and CRR to NGDC. Keep unreported fields unknown and leave ambiguous protocols pending verification. Use verified FASTQ mirrors when appropriate and verified `RemotePaths` for CRR downloads.

**Publish only when the user explicitly requests publication.** Flag each species, reference, and annotation group for review when it reaches 50 new valid samples. An explicit request can authorize publication below 50. Count canonical accessions relative to the latest successful release and retain their identity across retries and recalculations. Ordinary updates accumulate evidence and report `waiting` or `checkpoint_reached`. Use the corresponding entry points for formal aggregation, publication recovery, and website delivery.

Use `start --publish-only` for explicit publication. Select the scope with `--species` and aggregate and validate the complete frozen group of compatible evidence. This uses zero sample attempts. Use the publication entry point to recover a pending scientific release. Check the PlantVelo resource and website outcomes separately in the receipt after scientific publication succeeds.

- **Sample archiving and cleanup.** The unified update verifies the per-sample IR Viewer archive before cleaning up its managed BAM and BAI. An archive failure reports `CLEANUP_FAILED` and retains the BAM and BAI. Resolve the issue in the receipt, then resume the original scientific task.
- **Website merge and delivery repair.** Website delivery merges the per-sample archives for the formal release cohort, builds per-gene Viewer JSON, and then switches Browse. The page summary and SVG use the formal metrics from that release. Track structure, support, and coverage come from the archives. Browse keeps serving the previous release if the merge fails. Resolve the issue in the receipt, then retry website delivery under the original plan. [IR Viewer archiving and delivery](references/operations.md#ir-viewer-archiving-and-delivery)

## Progress reporting and troubleshooting

- Query the original task and report from verified execution state, receipts, and relevant log excerpts. If counts or completion estimates are unavailable, report the confirmed stage and outcome. Treat waiting for manual publication as a normal state.
- For authorized long-running tasks, report at the requested interval or every 15 minutes by default. Report completion, confirmed failures, or required user action promptly. Stop periodic reporting when the execution ends. Verify scheduling and the destination before arranging reports. [Progress reports](references/progress-reports.md)
- For launch or access failures, check the service identity, resolved paths, and permissions. For connection, TLS, or download timeout failures, compare the host and container request routes. Preserve locks, receipts, and partial downloads. Verify proxy and container settings against the deployment configuration. [Recovery options](references/operations.md#choose-a-recovery-action)

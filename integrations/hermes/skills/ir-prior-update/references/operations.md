# Operations and Recovery

Set `IR_PROJECT` to the project root specified by the deployment before using these examples. Run maintenance operations within the scope authorized by the user. [Background task commands and IDs](local-tasks.md)

## Scope and budget

| Option | What it controls |
| --- | --- |
| `species` | Selected reference groups. Use all five codes when the request covers all species. |
| `project` | Discovery scope only. |
| `accession` | Discovery and per-sample processing. Aggregation uses the complete reference group. |
| `max-samples` | Total sample attempts per execution across selected species, including cleanup recovery. |
| `discovery-limit` | Number of runs to enrich with metadata. Candidate counts and computation budgets are tracked separately. |

For project-scoped computation, obtain a verified accession set from the original archive or a verified catalog and pass each selected accession. Proceed only with a nonempty, verified set.

An API resume reuses the saved settings. For standalone recovery of a historical cycle, read `cycles.request` and supply the original selectors, budget, reference, and scientific settings along with its actual `--batch-id`. Omitting the ID after the catalog changes can create a new cycle. Respect cumulative budgets and task identity when recovering an execution.

## Standalone previews and reviewed discovery

Choose the example that matches the request. The online preview writes a review batch. The offline update preview reads existing metadata and plans the update.

```bash
# Plan from local metadata without contacting archives or writing scientific state
bash "$IR_PROJECT/scripts/run_update.sh" --species ath --dry-run --json

# Search online and save a review batch
bash "$IR_PROJECT/scripts/run_discovery.sh" --species ath --batch-id ath-review-001 --dry-run --json

# Apply the reviewed batch offline using its original selectors
bash "$IR_PROJECT/scripts/run_discovery.sh" --species ath --batch-id ath-review-001 --offline --apply --json

# Preview publication for one reference group
bash "$IR_PROJECT/scripts/run_aggregation.sh" --species ath --dry-run --json
```

Standalone discovery uses `--source`. The unified update uses `--discovery-source`. Both route requests to the original archive. The launcher can create runtime caches during previews and requires access to the relevant directories.

## Evidence and status

| Project-relative source | What it records |
| --- | --- |
| Receipts and process records under `state/agent/tasks/` | Execution identity, activity, exit code, and verified results |
| `cycles` in `state/updates.sqlite3` | Original request, frozen inputs, and historical cycle checkpoints |
| `state/updates/<batch_id>/samples.snapshot.tsv` | Complete frozen sample catalog for the selected groups |
| `logs/update/<batch_id>/` | Per-sample stage and aggregation diagnostics |
| `storage/evidence/<species>/<reference>/<annotation>/` | Candidate TSVs, run reports, registration, and admission |
| `storage/aggregates/<species>/<reference>/<annotation>/aggregate.sqlite3` | Applied contributions and published membership |
| `releases/<species>/<reference>/<annotation>/current.json` | Current formal scientific release |
| `plantvelo/data/priors.json` and `website/data/releases/index.js` | Resource versions and the committed website index |

Use file counts for inventory and shared evidence checks for readiness. Comparing the sample catalog to the TSV inventory can identify candidates with missing files. Existing evidence may be incompatible, damaged, or awaiting recovery. Aggregate membership may lag registration and may include active samples removed from the current catalog.

Shared checks verify contents, compatibility with the current request, and admission of the full group. Unregistered samples can enter the normal workflow within budget. Treat a missing registered source as invalid evidence and preserve its record for authorized recovery. Native evidence is bound to the reference, protocol, five scientific parameters, and software identity. Accept only existing, explicitly audited software migrations. Historical evidence uses formal admission and preserves unknown parameters. Recover a frozen pending publication before interpreting a replacement. Complete any `publishing` journal before aggregating the group.

Use verified receipts and group plans for routine progress checks. An aggregation dry run plans from registration records. Include the time of the check and attribute old receipts to their original execution. Open SQLite with `mode=ro` and use existing databases without initializing `UpdateState`. Use a later verified success receipt if an older `failure.json` still exists.

Run full evidence verification when the user requests it.

```bash
bash "$IR_PROJECT/scripts/run_update.sh" --species ath --dry-run --verify-evidence --json
```

This check bypasses cached successes and can take time on large tables. It leaves application state intact. Use it for full verification and record a cancelled check as cancelled.

## Choose a recovery action

| Observed state | Action |
| --- | --- |
| Execution active or unknown | Query the original task and resolve its state before starting new work. |
| Recoverable scientific interruption | Confirm the execution has stopped, check scope and remaining authorization, and resume the original task. |
| Scientific publication succeeded and delivery failed | Use independent `deliver` and preserve the original `partial` receipt. |
| Evidence publication or cleanup pending | Follow the existing journals and verify the pending stage. |
| Hash, reference, parameter, or admission conflict | Report the specific conflict and preserve the artifacts for authorized maintenance. |
| Cycle complete | Replay the frozen receipt. Use a separate authorized request for later work. |

The backend already retries. Within the existing authorization and remaining budget, attempt one additional recovery for the same cause per interaction. Report the issue if it persists. Preserve state and locks. Check whether the lock is held before attributing a conflict to it.

The download backend, methods, timeout, and retry count can change while the frozen scientific request stays fixed. Continue an incomplete `ena-https` attempt with that backend so it can reuse partial files. Use a supported backend for CRR. Diagnose connection errors using the actual deployment and request route, keeping scientific settings fixed.

## Retry delivery only

Use `deliver --source-task` to reuse the frozen job and its published scientific artifacts for the selected resource or website targets. The sample budget is 0. The website target covers the global snapshot across the species versions in the plan. [Delivery commands](local-tasks.md#retry-delivery-only)

For authorized maintenance, invoke the coordinator directly with an existing job.

```bash
bash "$IR_PROJECT/scripts/run_delivery.sh" --job-id ACTUAL_JOB_ID --target website --json
```

Replace `ACTUAL_JOB_ID` with the value from the verified receipt. If the plan is missing or superseded, explicitly select the current formal release for the relevant species. Use low-level resource and website tools for maintenance. Delivery can reuse already published scientific artifacts after changes to the scientific configuration.

### IR Viewer archiving and delivery

The unified update passes `--ir-viewer-dir` to evidence extraction. It verifies and registers the Viewer archive before cleaning up the corresponding BAM and BAI. Pass the same option to enable this check during standalone evidence extraction. If the unified update reports `CLEANUP_FAILED` after an archive failure, it retains the BAM and BAI. Preserve the valid TSV and existing archive artifacts. Check the accession's evidence log, resolve the recorded cause, and resume the original scientific task within its authorized scope to finish cleanup.

Under `storage/ir-viewer-export/<species>/<reference>/<annotation>/`, `manifest.json` records the shared intron catalog `introns.tsv.gz` and the completed sample files `samples/<accession>.jsonl.gz` and `samples/<accession>.run.json`. Before authorized historical BAM cleanup, verify the archive receipt and checksum for each accession. Check the manifest's `files` entries for coverage even if the archive job reports `complete`.

Website delivery reuses verified Viewer JSON for the same release when available. To build it, compare the sample archives with the formal release cohort in `provenance.json` and verify the intron catalog, reference annotation, and archive checksums. If a receipt records the evidence version, check it against the formal release. Delivery writes per-gene JSON under `website/data/ir-evidence/<species>/<reference>/<annotation>/<release>/` and registers the files before switching Browse. The page and SVG summaries use formal metrics for the same release and `intron_uid`. Track support and coverage come from the per-sample archives.

If the receipt shows successful scientific publication and failed website delivery, check the reported accession or path against the frozen cohort. Missing, damaged, or mismatched archives prevent the Browse switch. A held archive directory lock also prevents delivery when a merge is required. Once the inputs are repaired and the lock is released, retry the website target for the original job. Report any separate archive recovery from its own receipt.

For authorized historical archive recovery, restore a matching archive from backup or rerun `scripts/export_ir_sample_tracks.py` with the original indexed BAMs for the affected species. Verify the recovered sample receipts against the frozen release cohort before retrying delivery.

## Stop the requested execution

Stop only an execution identified in the user's request.

- For an API task, query its `task-id` and obtain the actual unit from its receipt. Run `systemctl --user stop "$IR_UNIT"`, confirm the unit has stopped, and query the original task again.
- For a direct command or full verification, use the original tool or process handle. If the handle is unavailable, verify the PID, command line, and launch identity before sending SIGTERM to the identified execution. Confirm it exits.
- Preserve partial files, evidence, logs, and locks. Record the actual status and exit code from the receipt when available. Leave old cycle records intact.
- Keep cancelled or stopped work halted until the user authorizes another execution.

## Interpret counts and outcomes

`summary` describes one invocation.

| Field | Meaning and legacy alias |
| --- | --- |
| `attempted` | Samples that entered a stage chain, including cleanup recovery. The legacy alias is `processed_samples`. |
| `ready_before` | Valid evidence with all recovery and cleanup complete. The legacy alias is `ready_samples`. |
| `succeeded`, `failed`, `interrupted` | Outcomes of attempts in this invocation. |
| `deferred` | Samples deferred by the invocation budget. The legacy alias is `deferred_samples`. |
| `unvisited` | Samples left unprocessed, including those blocked by evidence issues before an attempt. |

Keep unknown historical values as `null`. When `result_replayed=true`, attribute the counts to the original invocation. Use per-species receipts for species counts and actual attempts for work performed. `total_attempt_budget` records the authorized upper bound.

For a group in `waiting`, report `new_samples` against `threshold`. After publication, use `pending_new_samples` when available. If it is unavailable, report it as unknown or query the same group. A `complete` result may still include deferred samples. `published` confirms scientific publication. Read the resource and website delivery outcomes separately and preserve valid scientific outputs if a later stage fails.

## Authorized maintenance

Follow the project documentation for evidence rebuilds, initial baselines, forced publication, replacements, withdrawals, and catalog edits. Keep legacy evidence labels, admission rules, thresholds, and sample membership as recorded during ordinary updates. Verify raw-signal submissions using file-type evidence from the original archive. Removing a catalog row leaves its existing contribution in place, and discovery can add the sample again.

Project documentation includes `docs/update-workflow.md`, `docs/task-result-contract.md`, `docs/delivery-recovery.md`, `docs/evidence-admission.md`, `docs/sample-discovery.md`, `docs/aggregation-tool.md`, and `docs/intermediate-cleanup.md`.

Use 50 new valid samples as a review checkpoint. Ordinary updates accumulate evidence. Use an explicitly requested `start --publish-only` to publish and deliver with zero sample attempts, including when recovering a pending scientific publication.

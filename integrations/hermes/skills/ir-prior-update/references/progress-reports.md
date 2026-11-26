# Progress Reports

## Schedule and destination

For an authorized long-running task, use a reliable available background trigger and report at the interval requested by the user. The default is every 15 minutes. Send a brief report even when progress is unchanged. Report confirmed failures, completion, or a required user decision promptly, and count that message as the latest report.

Use the original conversation or another destination explicitly selected by the user. Verify that the destination is associated with the task. If the destination or reliable scheduling cannot be verified, explain the limitation. Scheduling and message delivery require capabilities available in the current deployment. Keep scheduler deployment separate from ordinary updates.

Keep the original task and latest attempt, the verified destination, the last successful report time or event, and whether the final report was sent. Reuse the existing association. After reconnecting, query the original task and send one current update. Use the task interface for status and an existing scheduler for notifications.

## Read current status

Read the original task status and the latest relevant checkpoints. Consult a limited log tail if more context is needed. Use read-only queries for progress. [Find the original task](local-tasks.md#find-the-original-task)

- Treat a live process as evidence of activity. If a long stage has produced no new logs, report the last verified stage and whether progress can be confirmed.
- Use confirmed counts from the same invocation. Count successes separately from attempts and omit unknown counts, percentages, and completion times. Use the original invocation's counts only once when a receipt is replayed. Use evidence checks to determine readiness.
- Check scientific processing, publication, and resource or website delivery separately. Use the task outcome to interpret a successful status query.
- Combine counts only when they have the same basis and cover distinct work. Evaluate the review checkpoint independently for each reference group.

Use the defined meanings of counts and receipts when interpreting a result. [Counts and outcomes](operations.md#interpret-counts-and-outcomes)

## Message format

Write three to four short lines in the user's language. Give the overall activity, the latest verified progress, and the next step or required user action. Add the local query time when helpful. Name a species when a confirmed issue affects it. Describe the impact and whether other work can continue when the evidence supports it.

Keep software and release versions, checksums, task and batch IDs, internal paths, and stack traces in the detailed record. Provide them when requested or needed for a concrete recovery action. Retain task IDs and evidence and log references in those records.

Use these examples only when their details match the verified outcome.

**Progress confirmed**

> The update is running and is mainly processing alignments.\
> This run has completed six samples and is processing the next ones.\
> No action is needed from you at this stage.

**Progress unavailable**

> The last confirmed stage was data download.\
> There has been no verified progress in the past 15 minutes.\
> The task has yet to report completion or failure.

**Species-specific issue**

> One soybean sample failed to download. Completed results are available.\
> The task is still processing other samples.\
> No action is needed from you at this stage.

**Execution finished**

> This run finished and completed eight samples.\
> The new prior was delivered to the resource and website targets.\
> Periodic reports for this run have ended.

Report the publication and delivery outcomes from the receipt. An `up_to_date` outcome can refer to an existing release. Waiting for manual publication is normal. Deferred samples may remain after the execution ends, so report the completed scope from the receipt. If user action is needed, request the specific action.

## End reporting

When the original execution stops, completes, or is cancelled, send one final report that reflects the actual outcome. Stop the reporting trigger and retain the last report marker. Handle deferred work through a later authorized execution. An authorized resume can reactivate reporting for its new attempt. A replay uses the notification record from the original attempt.

If the user cancels only reporting, stop notifications and leave the scientific task running. When the user cancels the task or full verification, stop the identified execution and then end its reports. Report the cancellation and keep the execution halted. If the execution state is unknown, report that uncertainty and continue observing the original task. [Stop the requested execution](operations.md#stop-the-requested-execution)

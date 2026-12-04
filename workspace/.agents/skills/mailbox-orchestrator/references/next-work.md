# Assign the next task after accepting completion

The active coordinator records the user's goal when it accepts it, and revises the scope when the user changes it. List approved issue keys and local task UUIDs in priority order. Include the work that is finishing as well as the remaining work. Keep an existing goal's identity when amending its scope. A new goal starts at activation time. Review any pre-activation handoffs explicitly when adopting this workflow for an objective already in progress. The user, the accepted intake and project evidence determine this list. A worker registration, a Story name seen elsewhere, or a status report cannot establish a goal. At intake and on every amendment, dispatch in the same turn every scope entry that is dependency-eligible and whose phase is already authorized (step 3) to a free worker with `dispatch_task.py dispatch`; do not wait for the first accepted completion. The delivery protocol's rule that implementation waits for the reconciled baseline stays.

Run these commands from the mailbox with its actual endpoint and identifiers. For example, a goal can include the issue being completed and a second issue whose remaining work needs investigation.

```sh
scripts=.agents/skills/mailbox-orchestrator/scripts
python3 "$scripts/next_work.py" --root "$PWD" goal --endpoint "$orchestrator" --id "$goal" --scope "issue:$finishing_issue" "issue:$next_issue"
python3 "$scripts/next_work.py" --root "$PWD" inspect --endpoint "$orchestrator"
```

1. Review the worker's integrated evidence, task closure and lock release. Set `delivery_stage` to `complete` in the task's delivery record when you accept its post-merge verification; `accept` refuses a completion whose recorded stage is not complete. Prepare the coordinator's accepted completion decision using the existing delivery protocol, including task, request, decision UUID, timestamp, verdict and exact coordinator/worker binding. Pipe that reviewed JSON into the following command or use `--decision-file next-work/prepared/<decision-id>.json`. This records acceptance and dispatches eligible work before returning. The result names the acceptance record, the allocation decision and the dispatch receipt when applicable.

   ```sh
   python3 "$scripts/next_work.py" --root "$PWD" accept --endpoint "$orchestrator" --decision-file - < "$reviewed_decision"
   ```

   If the same turn records a lock release or an issue closure after acceptance, run the reconciliation command again before yielding. Use it also when acceptance was already published or processing resumes after interruption. Pass the **completed** task's UUID. It uses the same selection and publication logic.

   ```sh
   python3 "$scripts/next_work.py" --root "$PWD" dispatch --endpoint "$orchestrator" --completion "$completed_task"
   ```

2. Inspect the returned reason and dispatch result. Relay only the exact published inbox path to the addressed worker through the existing host procedure. Check for a worker acknowledgment. Reconcile a partial or unconfirmed delivery using the same completion ID. A dependency check or an allocation decision alone does not authorize execution.
3. Select work according to the recorded remainder. For investigation, reconcile existing work and prepare G1. For verification, check the integrated result and report the evidence. An existing implementation task requires its accepted baseline and G1 decision for the same plan, worker and integration branch. Newly created tasks are limited to investigation/G1 or integrated verification. Apply the worker's project loop, G1/G2, branch synchronization, ownership and quota rules. A prep or verification assignment cannot authorize implementation, merge, or an external write.
4. If nothing can be assigned, consult the reason in `inspect` and the status tick. A blocked scope entry can include `scope_ref` and the unmet prerequisite node IDs. A held or busy endpoint can be reported before candidate selection. Respect holds and recorded blockers. If no authorized goal exists after restart, recover its scope from the user's instruction and accepted intake before setting it. On completion or withdrawal of the goal, use `next_work.py --root "$PWD" clear --endpoint "$orchestrator"`. On pause, stop or status-only use the existing durable wake-control procedure.
5. A 15-minute reminder names the accepted completion, free endpoint and scoped candidate. The coordinator inspects the current records and runs the same dispatch command. The tick can notify the coordinator; only the coordinator selects and dispatches. An acknowledgment of the reminder records that the turn started. Confirm assignment from the bound dispatch receipt and inbox publication.

## Receiving the assignment

Run `dispatch_task.py --root "$PWD" validate --message "$message_path" --worker-id "$worker_endpoint"` on the exact addressed inbox message before claiming it, as described for the [worker](dependency-gate.md#worker). For a next-work dispatch, read `next-work/assignments/<message-id>.json`. `next_work.py` writes this record under the message ID with the task, project and worker that `validate` binds for the message; match its coordinator and active goal to the current scope. Recheck controls, original task scope and project gates. Perform only the selected phase. If the scope changed or records conflict, ask the coordinator to reconcile the assignment. Never validate an archived dispatch as new work.

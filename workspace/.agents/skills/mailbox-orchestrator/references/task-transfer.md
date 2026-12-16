# Transfer a task to another harness

Use this procedure when the user explicitly asks the orchestrator to transfer one task, for example:

> Transfer task <task UUID> to <claude|codex|copilot> with model <model ID> and reasoning effort <level>.

Claude Code (`claude`), Codex (`codex`), and GitHub Copilot (`copilot`) can each be the source or destination. Resolve the specific task UUID and exact requested destination harness, model and effort.

## Reconcile at command entry

Keep handoff evidence in the existing orchestrator-owned `deliveries/<task UUID>.json` record. Its `harness_transfers` map is keyed by handoff UUID. Each entry records `task_id`, `source_endpoint`, `destination_harness`, `model`, `reasoning_effort`, and `phase`. Add verified stop and checkpoint evidence, launch reservation and observed pane, `destination_endpoint`, and `message_id` as they become known. Preserve previously bound message IDs when a fresh dispatch supersedes a stale request. The recorded phase is a checkpoint. Derive the next action from the underlying records if a side effect completed before the phase update.

Before resolving a new source, checking for a different harness, probing, retiring or launching any worker, read the task and its delivery evidence, the active and archived orphan, the source registration or its archive, the lock owner and succession, any pending takeover intent, and the bound request and receipt in the inbox or archive. Match by task UUID and the recorded handoff identity. Check the original source and requested configuration against the evidence. Treat disagreement, missing evidence for a side effect, or overlapping handoffs as a hold. Never start another handoff to work around an uncertain one.

- If a matching handoff is already complete and the current task and lock confirm its destination, report the existing result. A repeated command does not start execution.
- If the destination already owns the lock or has a pending takeover intent, resume with that same verified endpoint and the recorded request. If the task already names the successor, reconcile or archive the processed request without rerunning execution. Otherwise continue at **Deliver and take over**, using the same outstanding message or a fresh gated request to that successor if the original became stale. The fact that the lock now names the requested harness is evidence of progress.
- If launch was reserved or recorded but ownership has not changed, use its recorded tmux identity to locate the original pane and verify and reuse its endpoint. If the pane or endpoint cannot be accounted for, hold the handoff. If the pane is confirmed never to have been created, resume the reserved launch.
- If a matching orphan and archived source registration confirm retirement, use the previously recorded stop evidence and continue from the first incomplete step. Do not PING or retire that endpoint again. If retirement is incomplete or conflicting, hold for reconciliation.
- If an existing handoff has no retirement evidence and the original source registration and lock still agree, resume the checkpoint and stop procedure for that source.
- If no matching handoff exists, the current verified owner is the source. Require a different destination harness and confirm the installed CLI supports the requested model and effort together. A missing, unsupported or unverifiable setting blocks transfer. Before any side effects, persist a new handoff UUID in the task's delivery evidence with the task, source, requested configuration and current phase. Keep earlier handoff identities and use a new UUID only for a new handoff.

## Checkpoint and verify the source stopped

1. Use the source bound to this handoff. Preserve task UUID, project, branch, worktree, dirty files, base and integration binding, completed gate decisions and verification evidence. Suspend additional assignments for this task and the outgoing endpoint while reconciling; an explicit user hold, quota stop or actual task blocker still applies.
2. If the owner responds, ask for a checkpoint of changes, running commands, completed steps and remaining work through a coordination-only message. Wait for it to persist the checkpoint, stop editing, and stop its execution processes. Keep the task lock in place.
3. If the owner fails the bounded PING, verify it has stopped using the identified pane and agent/process state. Check its delegated or background execution processes as well. If the original process can be safely stopped under the existing verified stop procedure, confirm the stop before proceeding. No reply, a stale timestamp or a retired registration alone cannot demonstrate that execution stopped. If stop cannot be verified, hold the transfer.
4. Before retirement, recheck under the coordinator's assignment control that the stopped endpoint owns no other unfinished task and has no pending unrelated requests. If another task or request would be affected, hold this transfer until separately reconciled. Persist the verified stop and checkpoint evidence in the handoff before running `reconcile_sessions.py retire`. Confirm it archived the old registration and old requests and published the orphan for the intended task. Do not clear the lock, fabricate a checkpoint or take ownership as orchestrator.

## Launch and verify the destination

Use the installed `copilot-mailbox/start` launcher from this mailbox, with individual arguments:

```text
copilot-mailbox/start worker <project> --worker-number <unused-number> --harness <harness> --model <model-id> --reasoning-effort <effort>
```

Before launch, persist a reservation tied to the handoff UUID with the tmux socket, a unique window name and unused project worker number. Verify the name is unused and use it to identify the pane on recovery. Launch in that tmux window separate from the fixed team roster. Pass an argument vector without interpolating user values into shell code. Use a fresh project worker number, reserve the new worker for this transfer until the dispatch is reconciled, and record the actual pane ID and launch identity once observed. Verify the provider process and its arguments in that pane, then correlate a registration reply from that exact session with the worker endpoint, host, project and working directory. Keep only the relevant nonsecret launch settings and endpoint binding in evidence. A project match, newest registration or matching title alone cannot identify the destination. If the configuration or correlation cannot be confirmed, withhold dispatch.

## Deliver and take over

1. Use the reconciled handoff and its bound endpoint. Reuse its message UUID only for retry of the same outstanding request. If an interrupted takeover already recorded a successor and its receipt became stale, reconcile the stale request and publish a fresh gated dispatch to that same successor for recovery. Before publishing, record the confirmed endpoint and request UUID in the handoff evidence. Keep historical G1/G2 decisions. If a project loop binds an approval to the former worker or another scope, obtain the applicable decision for the destination through that loop before releasing that phase. Publish a fresh `dispatch_task.py dispatch` to the verified endpoint with that request UUID. Notify it with the path/UUID of the successful message and the recorded handoff reference.
2. The destination validates the addressed dispatch and follows `takeover_required: true` in the validation result. It inspects the actual worktree and runs `reconcile_sessions.py takeover --task <task UUID> --to <own endpoint> --message <exact inbox path> --evidence <inspected state>`. Takeover validates the exact gate receipt before claiming and serializes the owner update. It preserves the previous owner and handoff evidence in lock succession. It cannot grant work from an old or archived assignment. Refusal leaves execution on hold for the coordinator to reconcile.
3. When takeover returns `execution_authorized: true`, the destination updates its task ownership and continues the recorded project loop phase with the original worktree and history. Apply the project's integration synchronization and gated delivery rules. Archive the processed request only after reconciling the task record. Once the task JSON changes, the old receipt cannot authorize a fresh continuation. A matching already-recorded takeover returns `execution_authorized: false`; reconcile the archived request without restarting work. Any later resume needs its own gated dispatch.

Record completion only after the task, ownership lock and processed request agree, then report the resulting owner, settings and checkpoint or the fixed reason it could not be transferred. Keep raw tool errors and credentials out of user-visible output.

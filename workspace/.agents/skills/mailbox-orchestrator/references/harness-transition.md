# Switch the orchestrator and watcher

Run the transition only on the user's explicit instruction. Obtain the harness, exact model ID and reasoning effort for both roles. Run the command from the current orchestrator pane in the launcher-managed team:

```sh
team transition \
  --orchestrator-harness "$coordinator_provider" \
  --orchestrator-model "$coordinator_model" \
  --orchestrator-effort "$coordinator_effort" \
  --watcher-harness "$observer_provider" \
  --watcher-model "$observer_model" \
  --watcher-effort "$observer_effort"
```

The harness values are `claude`, `codex` and `copilot`. Use the selections explicitly authorized by the user. The launcher checks both configurations before recording and starting the switch. Give the user the operation ID so they can check progress in another terminal. Keep coordination idle after the operation is accepted.

The launcher prints a tmux attach command for an isolated interactive provider check. If the provider asks for trust or tool approval, run the printed command from a separate terminal outside tmux within two minutes. Review the provider prompt in that pane and respond there. The launcher leaves approval to the operator. During the check, the existing team remains active. A timeout ends the check without starting the switch. Rerun the original transition command to get a new check pane and attach command.

The detached controller pauses coordinator actions, stops the old orchestrator and watcher panes, and verifies the replacements. The worker panes, assignments, task locks and independent incident detector continue. The new orchestrator uses the existing mailbox endpoint for the goal, inbox and replies. The watcher writes its reports in the replacement tmux pane.

The launcher identifies the source registration by matching the native session in the current orchestrator pane. Historical registrations remain in the mailbox. The check refuses an unverified or ambiguous match.

`team transition-status` shows the recorded phase. `held` means the replacement roles have yet to activate. To continue an interrupted operation on the same host, use `team transition-resume <operation-id>`. Reuse the recorded ID and keep the tmux team running. `committed` means the replacements have taken over. `stopping` records an explicit full team stop. If that stop is interrupted, the same resume command verifies that the old team has exited and archives the completed operation. To select a mailbox explicitly, place `--mailbox <path>` before the command.

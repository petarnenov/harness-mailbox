"""Regression tests for the coordinator's durable transition fence."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

SCRIPTS = (Path(__file__).resolve().parents[1] / "workspace/.agents/skills"
           / "mailbox-orchestrator/scripts")
FENCE = runpy.run_path(str(SCRIPTS / "coordinator_action.py"))
OPERATION = "3b8c2f64-c2dc-4467-9316-a7122a741ef3"
STABLE = "3b8c2f64-c2dc-4467-9316-a7122a741ef4"
NATIVE = "3b8c2f64-c2dc-4467-9316-a7122a741ef5"


class CoordinatorFenceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.journal = self.root / FENCE["JOURNAL"]

    def write_journal(self, phase):
        self.journal.write_text(json.dumps({
            "id": OPERATION, "phase": phase, "coordinator_endpoint": STABLE,
            "coordinator_native_id": NATIVE,
        }))
        self.journal.chmod(0o600)

    def test_missing_journal_allows_legacy_and_nested_action_reuses_descriptor(self):
        self.assertIsNone(FENCE["active_identity"](self.root))
        with FENCE["action"](self.root, STABLE) as outer:
            with FENCE["action"](self.root, STABLE) as inner:
                self.assertEqual(inner, outer)
            self.assertEqual(FENCE["subprocess_options"](self.root)["pass_fds"], (outer,))
        self.assertEqual(FENCE["subprocess_options"](self.root), {})

    def test_held_journal_blocks_legacy_and_both_coordinator_identities(self):
        self.write_journal("held")
        for endpoint in (None, STABLE, NATIVE):
            with self.subTest(endpoint=endpoint):
                with self.assertRaisesRegex(FENCE["Held"], FENCE["HELD"]):
                    with FENCE["action"](self.root, endpoint):
                        self.fail("Mutation entered while held")

    def test_committed_journal_preserves_stable_endpoint_and_refuses_native_endpoint(self):
        self.write_journal("committed")
        self.assertEqual(FENCE["active_identity"](self.root), (STABLE, NATIVE, OPERATION))
        FENCE["check"](self.root, STABLE)
        with self.assertRaises(FENCE["Held"]):
            FENCE["check"](self.root, NATIVE)

    def test_malformed_private_journal_fails_closed_with_fixed_message(self):
        self.journal.write_text("{private/raw/error")
        self.journal.chmod(0o600)
        with self.assertRaises(FENCE["Held"]) as error:
            FENCE["active_identity"](self.root)
        self.assertEqual(str(error.exception), FENCE["HELD"])

    def test_symlink_journal_is_refused_even_when_target_is_valid(self):
        self.write_journal("committed")
        target = self.root / "other.json"
        self.journal.rename(target)
        self.journal.symlink_to(target)
        with self.assertRaises(FENCE["Held"]):
            FENCE["check"](self.root)

    def test_inherited_dispatch_lock_uses_the_same_open_description(self):
        script = """
import os, pathlib, runpy, sys
fence = runpy.run_path(sys.argv[1])
with fence["action"](pathlib.Path(sys.argv[2]), inherit=True) as fd:
    print(fd == int(os.environ[fence["INHERITED_FD"]]))
"""
        with FENCE["action"](self.root):
            result = subprocess.run(
                [sys.executable, "-c", script, str(SCRIPTS / "coordinator_action.py"), str(self.root)],
                check=True, capture_output=True, text=True, timeout=5,
                **FENCE["subprocess_options"](self.root),
            )
        self.assertEqual(result.stdout.strip(), "True")

    def test_symlinked_mailbox_root_is_refused(self):
        actual = self.root / "actual"
        actual.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(actual, target_is_directory=True)
        with self.assertRaises(FENCE["Held"]):
            with FENCE["lock"](alias):
                self.fail("Symlink accepted")

    def test_failed_directory_flock_refuses_mutation(self):
        with patch.object(FENCE["fcntl"], "flock", side_effect=OSError("internal lock error")):
            with self.assertRaisesRegex(FENCE["Held"], FENCE["HELD"]):
                with FENCE["action"](self.root):
                    self.fail("Unlocked mutation accepted")

    def test_direct_gate_does_not_publish_any_dispatch_record_while_held(self):
        gate = runpy.run_path(str(SCRIPTS.parents[4] / "dispatch_gate.py"))
        self.write_journal("held")
        result = gate["dispatch"](self.root, self.root / "tasks" / "unused.json", STABLE)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reasons"], ["Coordinator actions are unavailable during harness transition"])
        self.assertFalse((self.root / "dispatch-gates").exists())
        self.assertFalse((self.root / "inbox").exists())


class CoordinatorActivationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        module_path = sys.path[:]
        try:
            sys.path.insert(0, str(SCRIPTS))
            __import__("jira_sync")
            self.api = runpy.run_path(str(SCRIPTS / "coordinator_transition.py"))
        finally:
            sys.path[:] = module_path
        (self.root / "projects.json").write_text("{}")
        self.source = self.root / "sessions" / "coordinator.json"
        self.source.parent.mkdir()
        self.previous = {"role": "orchestrator", "session_id": STABLE,
                         "working_directory": str(self.root), "host": "Claude Code"}
        self.source.write_text(json.dumps(self.previous))
        self.operation = {
            "id": OPERATION, "coordinator_endpoint": STABLE, "coordinator_native_id": NATIVE,
            "coordinator_host": "codex", "coordinator_prior_hold": "paused",
            "coordinator_source_registration": "sessions/coordinator.json",
            "coordinator_source_record": self.previous,
        }

    def runner_ready(self, endpoint):
        import fcntl
        runner = self.api["runner"]
        handle = (self.root / runner.RUNNER_LOCK).open("w+b")
        self.addCleanup(handle.close)
        fcntl.flock(handle, fcntl.LOCK_EX)
        runner.write_state(handle.fileno(), {"pid": os.getpid(), "endpoint": endpoint,
                                             "transition_id": OPERATION})

    def test_activation_replays_without_replacing_the_history_or_stable_hold(self):
        self.runner_ready(STABLE)
        self.api["activate"](self.root, self.operation)
        history = self.root / ".copilot-mailbox-transition" / OPERATION / "coordinator-registration.json"
        before = history.stat().st_ino
        replacement = json.loads(self.source.read_text())
        self.api["activate"](self.root, self.operation)
        self.assertEqual(json.loads(history.read_text()), self.previous)
        self.assertEqual(history.stat().st_ino, before)
        self.assertEqual(json.loads(self.source.read_text()), replacement)
        self.assertEqual(replacement["session_id"], NATIVE)
        self.assertEqual(replacement["agent_id"], STABLE)
        self.assertEqual(replacement["transition_id"], OPERATION)
        self.assertEqual(self.api["work_wake"].control_state(self.root, STABLE), "paused")

    def test_differently_bound_runner_cannot_replace_the_registration(self):
        self.runner_ready(NATIVE)
        with self.assertRaises(self.api["coordinator_action"].Held):
            self.api["activate"](self.root, self.operation)
        self.assertEqual(json.loads(self.source.read_text()), self.previous)

    def test_checkpoint_retains_the_registered_endpoint_and_hold(self):
        self.api["work_wake"].store_control(self.root, STABLE, "paused", "2026-12-16T11:45:00Z")
        goal = {"id": OPERATION}
        with patch.object(self.api["next_work"], "read_goal", return_value=goal) as read_goal:
            result = self.api["checkpoint"](self.root, lambda harness: STABLE if harness == "claude" else None)
        read_goal.assert_called_once_with(self.root, STABLE)
        self.assertEqual(result, {
            "coordinator_endpoint": STABLE,
            "coordinator_prior_hold": "paused",
            "coordinator_source_registration": "sessions/coordinator.json",
            "coordinator_source_record": self.previous,
            "coordinator_goal": goal,
        })

    def test_checkpoint_refuses_duplicate_registration_files(self):
        duplicate = self.source.with_name("duplicate.json")
        duplicate.write_bytes(self.source.read_bytes())
        with self.assertRaises(self.api["coordinator_action"].Held):
            self.api["checkpoint"](self.root, lambda _harness: STABLE)

    def test_checkpoint_preserves_eleven_other_registrations_when_the_pane_matches_one(self):
        for index in range(11):
            stale = f"3b8c2f64-c2dc-4467-9316-{index:012x}"
            self.source.with_name(f"earlier-{index}.json").write_text(
                json.dumps({**self.previous, "session_id": stale, "status": "working"}))
        before = {path: path.read_bytes() for path in self.source.parent.glob("*.json")}
        source_session = Mock(return_value=STABLE)
        checkpoint = self.api["checkpoint"](self.root, source_session)
        self.assertEqual(checkpoint["coordinator_endpoint"], STABLE)
        self.assertEqual(checkpoint["coordinator_source_record"], self.previous)
        self.assertEqual({path: path.read_bytes() for path in self.source.parent.glob("*.json")}, before)
        source_session.assert_called_once_with("claude")

    def test_checkpoint_refuses_without_a_proven_registration(self):
        with self.assertRaises(self.api["coordinator_action"].Held):
            self.api["checkpoint"](self.root, lambda _harness: NATIVE)

    def test_prepare_and_stop_use_stable_endpoint_and_transition_id(self):
        runner = self.api["runner"]
        with patch.object(runner, "command_start", return_value={"state": "started"}) as start:
            self.assertEqual(self.api["prepare_runner"](self.root, self.operation), {"state": "started"})
        root, options, status_round, _ = start.call_args.args
        self.assertEqual(root, self.root)
        self.assertEqual(vars(options), {"endpoint": STABLE, "transition_id": OPERATION})
        self.assertIs(status_round, self.api["status_round"])
        self.assertEqual(self.api["stop_runner"](self.root, self.operation), {"state": "not_running"})

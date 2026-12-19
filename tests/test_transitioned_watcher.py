"""Contract tests for the transitioned factory watcher and native identity proof."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

WORKSPACE = Path(__file__).resolve().parents[1] / "workspace"
PLUGIN = WORKSPACE / "copilot-mailbox"
SCRIPTS = WORKSPACE / ".agents/skills/mailbox-orchestrator/scripts"
with patch.object(sys, "path", [str(PLUGIN), str(SCRIPTS), *sys.path]):
    import transitioned_watcher as watcher
    import transition_identity as identity
    import watch_factory as factory

NATIVE = "3b8c2f64-c2dc-4467-9316-a7122a741ef5"
NOW = datetime(2026, 12, 16, 11, 45, tzinfo=timezone.utc)
SETTINGS = {"harness": "claude", "model": "claude-model", "effort": "high"}


class WatcherTransitionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def test_all_provider_modes_pin_the_requested_model_and_effort(self):
        for harness, flag, effort in (
            ("claude", "--print", "high"),
            ("codex", "read-only", 'model_reasoning_effort="high"'),
            ("copilot", "--deny-tool=read,write,shell", "high"),
        ):
            with self.subTest(harness=harness):
                arguments = watcher.provider_command(harness, "example-model", "high")
                self.assertEqual(arguments[0], harness)
                self.assertEqual(arguments[arguments.index("--model") + 1], "example-model")
                self.assertIn(flag, arguments)
                self.assertIn(effort, arguments)

    def test_reporting_uses_native_defaults_when_no_model_or_effort_is_selected(self):
        for harness in ("codex", "copilot"):
            with self.subTest(harness=harness):
                arguments = watcher.provider_command(harness, None, None)
                self.assertEqual(arguments[0], harness)
                self.assertNotIn("--model", arguments)
                self.assertNotIn("--effort", arguments)
                self.assertFalse(any("model_reasoning_effort=" in argument for argument in arguments))

    def test_transition_probe_still_requires_a_model_and_effort(self):
        for model, effort in ((None, "high"), ("example-model", None)):
            with self.subTest(model=model, effort=effort), patch.object(watcher, "run_command") as run:
                with self.assertRaisesRegex(watcher.WatcherError, watcher.UNSUPPORTED):
                    watcher.probe("codex", model, effort)
                run.assert_not_called()

    def test_provider_raw_error_is_replaced_with_fixed_refusal(self):
        with patch.object(watcher, "run_command", side_effect=OSError("secret provider error")):
            with self.assertRaises(watcher.WatcherError) as error:
                watcher.probe(**SETTINGS)
        self.assertEqual(str(error.exception), watcher.UNSUPPORTED)

    def test_provider_exec_passes_data_on_stdin_without_mailbox_root(self):
        with patch.dict(os.environ, {"HARNESS_MAILBOX_ROOT": str(self.root)}):
            output = watcher.run_command([
                sys.executable, "-c",
                "import os,sys; print(os.environ.get('HARNESS_MAILBOX_ROOT'), sys.stdin.read())",
            ], data="summary-data", timeout=5)
        self.assertEqual(output, "None summary-data")

    def test_provider_exec_refuses_terminal_control_output(self):
        with self.assertRaises(watcher.WatcherError):
            watcher.run_command([sys.executable, "-c", "print(chr(27) + 'private')"], timeout=5)

    def test_unknown_legacy_history_explicit_and_slot_only_invoked_once(self):
        with patch.object(watcher, "detector_health", return_value={"state": "unknown"}), \
                patch.object(watcher, "invoke", return_value="Неизвестно") as invoke, \
                redirect_stdout(StringIO()) as rendered:
            watcher.report_slot(self.root, SETTINGS, factory, NOW)
            watcher.report_slot(self.root, SETTINGS, factory, NOW)
        invoke.assert_called_once()
        self.assertIn('"unconfirmed": true', invoke.call_args.args[-1])
        self.assertIn("Неизвестно", rendered.getvalue())

    def test_published_report_recovers_when_cursor_write_is_interrupted(self):
        with patch.object(watcher, "detector_health", return_value={"state": "unknown"}), \
                patch.object(watcher, "invoke", return_value="Неизвестно") as invoke, \
                redirect_stdout(StringIO()) as rendered:
            with patch.object(watcher, "write_cursor", side_effect=OSError("interrupted")):
                with self.assertRaises(OSError):
                    watcher.report_slot(self.root, SETTINGS, factory, NOW)
            watcher.report_slot(self.root, SETTINGS, factory, NOW)
        invoke.assert_called_once()
        self.assertIn(watcher.publication_id("2026-12-16T11:45:00Z"), rendered.getvalue())

    def test_claude_hook_proof_requires_expected_native_id_and_correct_pane_pid(self):
        proof = self.root / "proof.json"
        identity.claude_hook({
            "HARNESS_MAILBOX_TRANSITION_PROOF": str(proof),
            "HARNESS_MAILBOX_ROOT": str(self.root),
            "HARNESS_MAILBOX_TRANSITION_PID": str(os.getpid()),
        }, StringIO(json.dumps({
            "cwd": str(self.root), "session_id": NATIVE, "hook_event_name": "SessionStart",
        })))
        self.assertEqual(identity.native_id(self.root, "claude", os.getpid(), NATIVE, proof), NATIVE)
        self.assertIsNone(identity.native_id(self.root, "claude", os.getpid(), "wrong", proof))
        self.assertIsNone(identity.native_id(self.root, "claude", os.getppid(), NATIVE, proof))
        proof.chmod(0o644)
        self.assertIsNone(identity.native_id(self.root, "claude", os.getpid(), NATIVE, proof))

    def test_claude_hook_cli_reports_fixed_error_for_an_invalid_start_event(self):
        proof = self.root / "proof.json"
        with patch.dict(os.environ, {
            "HARNESS_MAILBOX_TRANSITION_PROOF": str(proof),
            "HARNESS_MAILBOX_ROOT": str(self.root),
            "HARNESS_MAILBOX_TRANSITION_PID": str(os.getpid()),
        }), patch.object(sys, "stdin", StringIO(json.dumps({
            "cwd": str(self.root), "session_id": NATIVE, "hook_event_name": "SessionEnd",
        }))), self.assertRaises(SystemExit) as error:
            runpy.run_path(str(PLUGIN / "transition_identity.py"), run_name="__main__")
        self.assertEqual(error.exception.code, "Could not verify the replacement Claude Code session.")
        self.assertFalse(proof.exists())

    def test_backlog_batches_resume_from_the_durable_event_key_without_loss(self):
        previous = NOW - timedelta(minutes=15)
        since = factory.format_slot(previous)
        watcher.write_cursor(self.root, factory, {"slot": since, "watermark": since})
        events = [{"id": f"{number:08x}-0000-4000-8000-000000000000", "event": "opened",
                   "slot": factory.format_slot(NOW), "detector": "test", "since": since}
                  for number in range(watcher.MAX_EVENTS + 2)]
        with patch.object(watcher, "detector_health", return_value={"state": "fresh"}), \
                patch.object(factory, "newest_watch_run", return_value=(NOW, {})), \
                patch.object(watcher, "incident_entries", return_value=list(reversed(events))), \
                patch.object(watcher, "invoke", return_value="Доклад") as invoke, \
                redirect_stdout(StringIO()):
            watcher.report_slot(self.root, SETTINGS, factory, NOW)
            cursor = factory.read_record(self.root, watcher.state_path(self.root, watcher.CURSOR))
            self.assertEqual(cursor["after_event"], watcher.event_key(events[watcher.MAX_EVENTS - 1]))
            self.assertEqual(cursor["watermark"], since)
            watcher.report_slot(self.root, SETTINGS, factory, NOW + timedelta(minutes=15))
        payloads = [json.loads(call.args[-1].split("JSON monitoring data follows:\n")[-1])
                    for call in invoke.call_args_list]
        self.assertEqual([len(payload["events"]) for payload in payloads], [watcher.MAX_EVENTS, 2])
        self.assertEqual([event for payload in payloads for event in payload["events"]], events)
        cursor = factory.read_record(self.root, watcher.state_path(self.root, watcher.CURSOR))
        self.assertNotIn("after_event", cursor)
        self.assertEqual(cursor["watermark"], factory.format_slot(NOW))

    def test_legacy_claude_source_requires_pid_cwd_and_tmux_pane_match(self):
        profile = self.root / "claude-config"
        registrations = profile / "sessions"
        registrations.mkdir(parents=True)
        pid = os.getpid()
        record = {"pid": pid, "cwd": str(self.root), "kind": "interactive",
                  "tmux": "team:%12", "sessionId": NATIVE}
        metadata = registrations / f"{pid}.json"
        metadata.write_text(json.dumps(record))
        with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(profile)}):
            self.assertEqual(identity.source_id(self.root, "claude", pid, pane="%12"), NATIVE)
            self.assertIsNone(identity.source_id(self.root, "claude", pid, pane="%13"))
            metadata.write_text(json.dumps({**record, "tmux": "team:@0.%12"}))
            self.assertEqual(identity.source_id(self.root, "claude", pid, pane="%12"), NATIVE)
            self.assertIsNone(identity.source_id(self.root, "claude", pid, pane="%2"))
            metadata.write_text(json.dumps({**record, "cwd": str(profile)}))
            self.assertIsNone(identity.source_id(self.root, "claude", pid, pane="%12"))

    def test_legacy_copilot_source_requires_exactly_one_open_session_in_mailbox_cwd(self):
        profile = self.root / "copilot-config"
        store = profile / "session-state"
        other = "3b8c2f64-c2dc-4467-9316-a7122a741ef6"
        records = {str(store / NATIVE / "session.db"), str(store / NATIVE / "events.jsonl")}
        with patch.dict(os.environ, {"COPILOT_HOME": str(profile)}), \
                patch.object(identity, "open_paths") as opened:
            opened.return_value = records
            self.assertIsNone(identity.source_id(self.root, "copilot", os.getpid()))
            opened.return_value = {*records, str(self.root)}
            self.assertEqual(identity.source_id(self.root, "copilot", os.getpid()), NATIVE)
            opened.return_value.add(str(store / other / "events.jsonl"))
            self.assertIsNone(identity.source_id(self.root, "copilot", os.getpid()))

    def test_probe_verifies_installed_catalog_and_exact_canary_response(self):
        for supported, reply, succeeds in (
            (["high"], "MAILBOX-" + NATIVE.replace("-", ""), True),
            (["low"], "MAILBOX-" + NATIVE.replace("-", ""), False),
            (["high"], "unexpected provider text", False),
        ):
            with self.subTest(supported=supported, reply=reply), \
                    patch.object(watcher, "run_command", return_value="fixture version"), \
                    patch.object(watcher, "models", return_value={SETTINGS["model"]: supported}), \
                    patch.object(watcher.uuid, "uuid4", return_value=watcher.uuid.UUID(NATIVE)), \
                    patch.object(watcher, "invoke", return_value=reply) as invoke:
                if succeeds:
                    self.assertEqual(watcher.probe(**SETTINGS), "fixture version")
                    invoke.assert_called_once()
                else:
                    with self.assertRaisesRegex(watcher.WatcherError, watcher.UNSUPPORTED):
                        watcher.probe(**SETTINGS)
                    if "high" not in supported:
                        invoke.assert_not_called()

    def test_legacy_checkpoint_is_written_once_and_refuses_invalid_input(self):
        slot = factory.format_slot(NOW)
        with self.assertRaises(watcher.WatcherError):
            watcher.save_checkpoint(self.root, factory, slot, ["invalid"], [])
        watcher.save_checkpoint(self.root, factory, slot, [NATIVE], [])
        with self.assertRaises(watcher.WatcherError):
            watcher.save_checkpoint(self.root, factory, slot, [], [NATIVE])
        record = factory.read_record(self.root, watcher.state_path(self.root, watcher.LEGACY))
        self.assertEqual(record, {"slot": slot, "opened": [NATIVE], "resolved": []})

    def test_legacy_checkpoint_request_writes_prompt_to_verified_pane(self):
        def run_tmux(arguments, **_kwargs):
            if arguments[-1] == "Enter":
                watcher.save_checkpoint(self.root, factory, factory.format_slot(NOW), [], [])
            return subprocess.CompletedProcess(arguments, 0, "0\n", "")
        with patch.object(watcher, "detector_module", return_value=factory), \
                patch.object(watcher, "tmux_client", return_value=["tmux", "-S", "fixture"]), \
                patch.object(watcher.subprocess, "run", side_effect=run_tmux) as invoked:
            watcher.checkpoint_request(self.root, "%7", "fixture")
            watcher.checkpoint_request(self.root, "%7", "fixture")
        commands = [call.args[0] for call in invoked.call_args_list if "send-keys" in call.args[0]]
        self.assertEqual(len(commands), 2)
        self.assertEqual(commands[0][:7], ["tmux", "-S", "fixture", "send-keys", "-t", "%7", "-l"])
        self.assertEqual(commands[1][-1], "Enter")

    def test_checkpoint_skips_the_reporting_watcher_pane(self):
        def run_tmux(arguments, **_kwargs):
            self.assertEqual(arguments[:7], ["tmux", "-S", "fixture", "display-message", "-p", "-t", "%7"])
            self.assertIn("@mailbox_reporting_watcher_pid", arguments[-1])
            return subprocess.CompletedProcess(arguments, 0, "1\n", "")

        with patch.object(watcher, "detector_module", return_value=factory), \
                patch.object(watcher, "tmux_client", return_value=["tmux", "-S", "fixture"]), \
                patch.object(watcher.subprocess, "run", side_effect=run_tmux) as invoked:
            watcher.checkpoint_request(self.root, "%7", "fixture")
        invoked.assert_called_once()

    def test_detector_health_restarts_only_when_stale_or_stopped_and_preserves_unknown(self):
        for running, age, status, starts in (
            (True, 0, "unknown", False), (False, 0, "ok", True), (True, 45, "unknown", True),
        ):
            with self.subTest(running=running, age=age, status=status):
                newest = (NOW - timedelta(minutes=age), {"status": status})
                with patch.object(factory, "newest_watch_run", return_value=newest), \
                        patch.object(factory, "watcher_fields", return_value={"running": running}), \
                        patch.object(factory, "command_start") as start:
                    report = watcher.detector_health(self.root, factory, NOW)
                self.assertEqual(start.called, starts)
                self.assertEqual(report, {"stale": age > 30, "was_running": running,
                                          "unknown": status == "unknown"})

    def test_provider_timeout_stops_the_process(self):
        with patch.object(watcher, "stop_provider", wraps=watcher.stop_provider) as stop:
            with self.assertRaises(subprocess.TimeoutExpired):
                watcher.run_command([sys.executable, "-c", "import time; time.sleep(10)"], timeout=0.1)
        stop.assert_called_once()
        self.assertIsNotNone(stop.call_args.args[0].returncode)

    def test_standby_reports_fixed_error_and_retries_the_next_slot(self):
        later = NOW + timedelta(minutes=15)
        with patch.object(watcher, "detector_module", return_value=factory), \
                patch.object(watcher.signal, "signal"), \
                patch.object(watcher, "datetime") as clock, \
                patch.object(watcher, "report_slot", side_effect=[OSError("internal provider error"), None]) as report, \
                patch.object(watcher.time, "sleep", side_effect=[None, SystemExit]), \
                redirect_stdout(StringIO()) as rendered:
            clock.now.side_effect = [NOW, NOW, later, later]
            with self.assertRaises(SystemExit):
                watcher.standby(self.root, SETTINGS)
        self.assertEqual([call.args[-1] for call in report.call_args_list], [NOW, later])
        self.assertEqual(rendered.getvalue().strip(), watcher.FAILED)

    def test_first_detector_run_published_late_in_the_initial_slot_is_reported_next_slot(self):
        slot = factory.format_slot(NOW)
        with patch.object(watcher, "detector_health", return_value={"state": "unknown"}), \
                patch.object(watcher, "invoke", return_value="Доклад") as invoke, \
                redirect_stdout(StringIO()):
            watcher.report_slot(self.root, SETTINGS, factory, NOW)
            cursor = factory.read_record(self.root, watcher.state_path(self.root, watcher.CURSOR))
            self.assertEqual(cursor["watermark"], factory.format_slot(NOW - timedelta(minutes=15)))
            self.assertTrue(factory.publish_record(self.root, (factory.INCIDENT_FOLDER, NATIVE), "opened.json", {
                "type": "incident_opened", "id": NATIVE, "detector": "task_orphaned",
                "subject": "fixture task", "first_seen": slot, "anomaly_since": slot,
            }))
            self.assertTrue(factory.publish_record(self.root, (factory.WATCH_RUN_FOLDER,), factory.watch_run_name(NOW), {
                "type": "watch_run", "slot": slot, "status": "ok", "opened": [NATIVE], "resolved": [],
            }))
            watcher.report_slot(self.root, SETTINGS, factory, NOW + timedelta(minutes=15))
        last = json.loads(invoke.call_args.args[-1].split("JSON monitoring data follows:\n")[-1])
        self.assertEqual(last["events"], [{
            "id": NATIVE, "detector": "task_orphaned", "event": "opened", "since": slot, "slot": slot,
        }])

    def test_codex_proof_selects_a_unique_main_thread_owned_by_the_pane(self):
        from contextlib import nullcontext
        folder = self.root / "launch-runtime"
        folder.mkdir(mode=0o700)
        launch = folder / "launch-aaaabbbb"
        launch.mkdir(mode=0o700)
        pane_pid = os.getpid()
        marker = launch / "pane.pid"
        marker.write_text(str(pane_pid))
        marker.chmod(0o600)
        client = Mock()
        other = "3b8c2f64-c2dc-4467-9316-a7122a741ef7"
        client.call.return_value = {"data": [NATIVE, "invalid", other]}
        with patch.object(identity.codex_wake, "runtime_directory", return_value=folder), \
                patch.object(identity.codex_wake, "bound_socket", return_value=launch / "app.sock"), \
                patch.object(identity.codex_wake, "connect", return_value=nullcontext(client)) as connect, \
                patch.object(identity.codex_wake, "main_status", side_effect=["active", None, "idle", "active"]):
            self.assertEqual(identity.native_id(self.root, "codex", pane_pid), NATIVE)
            self.assertIsNone(identity.native_id(self.root, "codex", pane_pid))
            client.call.return_value = {"data": {"thread": NATIVE}}
            self.assertIsNone(identity.native_id(self.root, "codex", pane_pid))
            connect.reset_mock()
            marker.write_text(str(pane_pid + 1))
            self.assertIsNone(identity.native_id(self.root, "codex", pane_pid))
            connect.assert_not_called()

    def test_codex_proof_matches_the_calling_thread_with_other_main_threads_loaded(self):
        from contextlib import nullcontext
        directory = self.root / "launch-runtime"
        directory.mkdir(mode=0o700)
        launch = directory / "launch-aaaabbbb"
        launch.mkdir(mode=0o700)
        pid = os.getpid()
        marker = launch / "pane.pid"
        marker.write_text(str(pid))
        marker.chmod(0o600)
        other = "3b8c2f64-c2dc-4467-9316-a7122a741ef7"
        absent = "3b8c2f64-c2dc-4467-9316-a7122a741ef8"
        client = Mock()
        client.call.return_value = {"data": [other, NATIVE]}
        with patch.object(identity.codex_wake, "runtime_directory", return_value=directory), \
                patch.object(identity.codex_wake, "bound_socket", return_value=launch / "app.sock"), \
                patch.object(identity.codex_wake, "connect", return_value=nullcontext(client)), \
                patch.object(identity.codex_wake, "main_status", return_value="active") as status:
            self.assertEqual(identity.native_id(self.root, "codex", pid, expected_codex_id=NATIVE), NATIVE)
            self.assertIsNone(identity.native_id(self.root, "codex", pid, expected_codex_id=absent))
            status.assert_called_once_with(client, NATIVE, str(self.root))

    def test_legacy_codex_socket_must_be_opened_by_a_child_of_the_pane(self):
        from contextlib import nullcontext
        launch = self.root / "launch-aaaabbbb"
        launch.mkdir(mode=0o700)
        endpoint = launch / "app.sock"
        pane_pid = os.getpid()
        client = Mock()
        client.call.return_value = {"data": [NATIVE]}
        with patch.object(identity.codex_wake, "runtime_directory", return_value=self.root), \
                patch.object(identity.codex_wake, "bound_socket", return_value=endpoint), \
                patch.object(identity.codex_wake, "connect", return_value=nullcontext(client)), \
                patch.object(identity.codex_wake, "main_status", return_value="idle"), \
                patch.object(identity.subprocess, "run") as process:
            process.side_effect = [
                subprocess.CompletedProcess([], 0, stdout=f"123 {pane_pid}\n"),
                subprocess.CompletedProcess([], 0, stdout=f"p123\nn{endpoint}\n"),
            ]
            self.assertEqual(identity.source_id(self.root, "codex", pane_pid), NATIVE)
            process.reset_mock()
            process.side_effect = [subprocess.CompletedProcess([], 0, stdout=f"123 {pane_pid + 1}\n")]
            self.assertIsNone(identity.source_id(self.root, "codex", pane_pid))
            process.assert_called_once()

    def test_checkpoint_cli_handles_valid_and_invalid_arguments(self):
        import contextlib
        stderr = StringIO()
        with patch.object(watcher, "detector_module", return_value=factory), contextlib.redirect_stderr(stderr):
            self.assertEqual(watcher.main(["--root", str(self.root), "checkpoint", "--slot",
                                           factory.format_slot(NOW)]), 0)
            self.assertEqual(watcher.main(["--root", str(self.root), "checkpoint", "--slot", "private"]), 1)
        self.assertEqual(stderr.getvalue(), "The watcher checkpoint could not be saved.\n")

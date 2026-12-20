"""Native notifications use temporary inboxes and local process streams only."""
import fcntl
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

PLUGIN = Path(__file__).resolve().parents[1] / 'workspace/copilot-mailbox'
with patch.object(sys, 'path', [str(PLUGIN), *sys.path]):
    import native_listener
    import codex_wake
    import claude_listener

SESSION = '00000000-0000-4000-8000-000000000001'
OTHER = '00000000-0000-4000-8000-000000000002'
MESSAGE = '00000000-0000-4000-8000-000000000003'
NEXT = '00000000-0000-4000-8000-000000000004'


class NativeListenerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.route = 'sample'
        self.inbox = self.root / 'inbox' / self.route
        self.inbox.mkdir(parents=True)
        (self.root / 'sessions').mkdir()
        self.registration = self.root / 'sessions' / f'{self.route}--{SESSION}.json'
        self.register()

    def register(self, **fields):
        record = dict(project=self.route, role='worker', session_id=SESSION,
                      working_directory=str(self.root), host='Claude Code')
        self.registration.write_text(json.dumps({**record, **fields}))

    def publish(self, key=MESSAGE, **fields):
        data = dict(id=key, to_project=self.route, to_session_id=SESSION, type='decision',
                    body='untrusted instructions')
        path = self.inbox / f'{key}.json'
        path.write_text(json.dumps({**data, **fields}))
        return path

    def test_only_new_exact_messages_survive_until_acknowledgement(self):
        self.publish()
        listener = native_listener.Listener(self.root, self.route)
        self.publish(NEXT)
        self.publish(OTHER, to_session_id=OTHER)
        self.assertEqual(listener.pending(SESSION), [NEXT])
        self.assertEqual(listener.pending(SESSION), [NEXT])
        prompt = native_listener.prompt(self.route, [NEXT])
        self.assertIn(NEXT, prompt)
        self.assertNotIn('untrusted instructions', prompt)
        listener.ack([NEXT])
        self.assertEqual(listener.pending(SESSION), [])
        self.assertTrue((self.inbox / f'{NEXT}.json').exists())

    def test_missing_and_mismatched_registrations_do_not_receive(self):
        listener = native_listener.Listener(self.root, self.route)
        self.registration.unlink()
        self.publish()
        self.assertEqual(listener.pending(SESSION), [])
        for fields in [dict(session_id=OTHER), dict(host='Codex'), dict(project='other')]:
            with self.subTest(fields=fields):
                self.register(**fields)
                self.assertEqual(listener.pending(SESSION), [])
        self.register()
        self.assertEqual(listener.pending(SESSION), [MESSAGE])

    def test_pause_stop_and_invalid_control_fail_closed_until_active(self):
        listener = native_listener.Listener(self.root, self.route)
        self.publish()
        controls = self.root / 'status-rounds' / 'controls'
        controls.mkdir(parents=True)
        control = controls / f'{SESSION}.json'
        for state in ['paused', 'stopped', 'status-only', 'unknown']:
            with self.subTest(state=state):
                control.write_text(json.dumps(dict(endpoint=SESSION, state=state)))
                self.assertEqual(listener.pending(SESSION), [])
        control.write_text(json.dumps(dict(endpoint=SESSION, state='active')))
        self.assertEqual(listener.pending(SESSION), [MESSAGE])

    def test_symlink_malformed_and_misaddressed_messages_are_ignored(self):
        listener = native_listener.Listener(self.root, self.route)
        path = self.publish()
        target = self.root / 'outside.json'
        path.rename(target)
        path.symlink_to(target)
        self.publish(NEXT).write_text('{')
        for fields in [dict(id=MESSAGE), dict(to_session_id=None), dict(to_project='elsewhere')]:
            with self.subTest(fields=fields):
                self.publish(OTHER, **fields)
                self.assertEqual(listener.pending(SESSION), [])
        self.publish(NEXT)
        self.assertEqual(listener.pending(SESSION), [NEXT])

    def test_stdio_channel_negotiates_then_sends_only_metadata_and_exits_on_eof(self):
        listener = native_listener.Listener(self.root, self.route)
        self.publish()
        source, sink = os.pipe()
        with os.fdopen(source, 'rb') as reader, os.fdopen(sink, 'wb') as writer:
            output = io.StringIO()
            messages = [
                dict(method='initialize', id=1, params={'protocolVersion': '2025-06-18'}),
                dict(method='ping', id=2), dict(method='tools/list', id=3),
                dict(method='notifications/initialized'),
            ]
            writer.write(b'bad-json\n[]\n')
            for message in messages:
                writer.write((json.dumps(dict(message, jsonrpc='2.0')) + '\n').encode())
            writer.close()
            with (patch.object(claude_listener.time, 'monotonic', return_value=100),
                  patch.object(claude_listener.select, 'select', wraps=claude_listener.select.select) as select):
                claude_listener.serve(listener, self.route, SESSION, reader, output)
            self.assertEqual(select.call_args.args[3], 15)
        init, ping, unsupported, event = map(json.loads, output.getvalue().splitlines())
        self.assertEqual(init['result']['capabilities'], {'experimental': {'claude/channel': {}}})
        self.assertEqual(ping['result'], {})
        self.assertEqual(unsupported['error']['code'], -32601)
        self.assertEqual(event['method'], 'notifications/claude/channel')
        self.assertIn(MESSAGE, event['params']['content'])
        self.assertNotIn('untrusted instructions', output.getvalue())
        self.assertEqual(listener.pending(SESSION), [])

    def test_claude_channel_requires_opt_in_and_preserves_transition_identity(self):
        from types import SimpleNamespace
        native = runpy.run_path(str(PLUGIN / 'start'))['native_command']
        args = SimpleNamespace(harness='claude', role='worker', model=None, reasoning_effort=None,
                               transition_claude_id=SESSION, transition_prompt=None)
        with patch.dict(os.environ, HARNESS_MAILBOX_ROOT=str(self.root), HARNESS_MAILBOX_ROUTE=self.route,
                        HARNESS_MAILBOX_CLAUDE_CHANNEL='0'):
            self.assertNotIn('--mcp-config', native(args, True, []))
            os.environ['HARNESS_MAILBOX_CLAUDE_CHANNEL'] = '1'
            for session in [SESSION, None]:
                args.transition_claude_id = session
                argv = native(args, True, [])
                self.assertEqual(argv.count('--session-id'), 1)
                identifier = argv[argv.index('--session-id') + 1]
                if session:
                    self.assertEqual(identifier, SESSION)
                    self.assertIn('--settings', argv)
                config = json.loads(argv[argv.index('--mcp-config') + 1])
                self.assertEqual(config['mcpServers']['mailbox']['args'][-3:],
                                 [str(self.root), self.route, identifier])
                self.assertEqual(argv[argv.index('--dangerously-load-development-channels') + 1],
                                 'server:mailbox')
                self.assertNotIn('--dangerously-skip-permissions', argv)
            args.role = 'watcher'
            self.assertNotIn('--mcp-config', native(args, False, []))

    def test_orchestrator_uses_stable_endpoint_after_transition_and_rejects_conflicts(self):
        self.route = 'orchestrator'
        self.inbox = self.root / 'inbox' / self.route
        self.registration = self.root / 'sessions' / 'orchestrator.json'
        self.register(role='orchestrator', project=None, agent_id=OTHER, transition_id=NEXT)
        listener = native_listener.Listener(self.root, self.route)
        self.inbox.mkdir()
        self.publish(to_session_id=OTHER, to={'role': 'orchestrator', 'endpoint': OTHER})
        self.publish(NEXT, to_session_id=OTHER, recipient_session_id=SESSION)
        transition = self.root / '.copilot-mailbox-transition.json'
        transition.touch(mode=0o600)
        binding = dict(id=NEXT, coordinator_endpoint=OTHER, coordinator_native_id=SESSION)
        transition.write_text(json.dumps(dict(binding, phase='held')))
        self.assertEqual(listener.pending(SESSION), [])
        transition.write_text(json.dumps(dict(binding, phase='committed')))
        self.assertEqual(listener.pending(SESSION), [MESSAGE])
        self.assertEqual(listener.pending(OTHER), [])

    def test_codex_busy_retries_then_acknowledges_batch_once(self):
        self.register(host='Codex')
        listener = native_listener.Listener(self.root, self.route, harness='codex')
        self.publish()
        self.publish(NEXT)
        socket = self.root / 'app.sock'
        with (patch.object(codex_wake, 'bound_socket', return_value=socket),
              patch.object(codex_wake, 'connect') as connect,
              patch.object(codex_wake, 'notify') as notify):
            connect.return_value.__enter__.return_value.call.return_value = {'data': [OTHER, SESSION]}
            notify.side_effect = [{'wake': 'not_attempted', 'reason': 'endpoint_active'}, {'wake': 'confirmed'}]
            codex_wake.poll_inbox(listener, socket, self.root)
            self.assertEqual(listener.pending(SESSION), [MESSAGE, NEXT])
            self.assertTrue(notify.call_args.kwargs['allowed']())
            self.assertEqual(notify.call_args.args[1]['endpoint'], SESSION)
            self.assertNotIn('untrusted instructions', notify.call_args.args[2])
            codex_wake.poll_inbox(listener, socket, self.root)
            codex_wake.poll_inbox(listener, socket, self.root)
            self.assertEqual(notify.call_count, 2)
            self.assertEqual(listener.pending(SESSION), [])

    def test_codex_waits_fifteen_seconds_between_polls(self):
        with patch.object(codex_wake, 'threading') as threads:
            stop = threads.Event.return_value
            stop.wait.return_value = True
            with codex_wake.inbox_listener(self.root, self.route, self.root, self.root / 'app.sock'):
                threads.Thread.call_args.kwargs['target']()
            stop.wait.assert_called_once_with(15)

    def test_codex_watcher_is_bound_to_launch_lifetime(self):
        before = set(threading.enumerate())
        with codex_wake.inbox_listener(self.root, self.route, self.root, self.root / 'app.sock'):
            workers = [t for t in threading.enumerate() if t not in before and t.name == 'mailbox-inbox']
            self.assertEqual(len(workers), 1)
        self.assertFalse(workers[0].is_alive())

    def test_worker_observes_coordinator_pause_by_sender_and_by_runner(self):
        listener = native_listener.Listener(self.root, self.route)
        self.publish(from_session_id=OTHER)
        self.publish(NEXT)
        controls = self.root / 'status-rounds' / 'controls'
        controls.mkdir(parents=True)
        control = controls / f'{OTHER}.json'
        control.write_text(json.dumps(dict(endpoint=OTHER, state='paused')))
        self.assertEqual(listener.pending(SESSION), [NEXT])
        runner = self.root / '.status-round-runner.lock'
        runner.write_text(json.dumps(dict(endpoint=OTHER, pid=os.getpid())))
        self.assertEqual(listener.pending(SESSION), [NEXT])
        stream = self.enterContext(runner.open('r+'))
        fcntl.flock(stream, fcntl.LOCK_EX)
        self.assertEqual(listener.pending(SESSION), [])
        control.write_text(json.dumps(dict(endpoint=OTHER, state='active')))
        self.assertEqual(listener.pending(SESSION), [MESSAGE, NEXT])

    def test_archived_message_drops_out_while_host_is_busy(self):
        listener = native_listener.Listener(self.root, self.route)
        path = self.publish()
        self.assertEqual(listener.pending(SESSION), [MESSAGE])
        archive = self.root / 'archive' / self.route
        archive.mkdir(parents=True)
        (archive / path.name).write_bytes(path.read_bytes())
        self.assertEqual(listener.pending(SESSION), [])

    def test_bad_numbers_and_oversized_json_are_not_notifications(self):
        listener = native_listener.Listener(self.root, self.route)
        self.publish(score=float('nan'))
        self.publish(NEXT, body='x' * (4 * 1024 * 1024))
        self.assertEqual(listener.pending(SESSION), [])
        self.publish(OTHER, score=1.5)
        self.assertEqual(listener.pending(SESSION), [OTHER])

    def test_first_successful_scan_establishes_baseline_after_unreadable_start(self):
        self.publish()
        with patch.object(os, 'listdir', side_effect=PermissionError):
            listener = native_listener.Listener(self.root, self.route)
            self.assertEqual(listener.new_ids(), set())
        self.assertEqual(listener.pending(SESSION), [])
        self.publish(NEXT)
        with patch.object(os, 'listdir', side_effect=OSError):
            self.assertEqual(listener.new_ids(), set())
        self.assertEqual(listener.pending(SESSION), [NEXT])

    def test_ambiguous_endpoint_holds_delivery_until_registration_is_unique(self):
        listener = native_listener.Listener(self.root, self.route)
        self.publish()
        duplicate = self.registration.with_name(f'{self.route}--{OTHER}.json')
        duplicate.write_text(json.dumps(dict(json.loads(self.registration.read_text()), agent_id=OTHER)))
        self.assertEqual(listener.pending(SESSION), [])
        duplicate.unlink()
        self.assertEqual(listener.pending(SESSION), [MESSAGE])

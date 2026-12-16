"""A private app-server fixture exercises the native launcher and exact-thread wake RPCs."""
import base64
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'workspace/copilot-mailbox/codex_wake.py'
SPEC = importlib.util.spec_from_file_location('testable_codex_wake', SOURCE)
codex = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(codex)
MAIN = '00000000-0000-4000-8000-000000000111'
CHILD = '00000000-0000-4000-8000-000000000112'
MESSAGE = '00000000-0000-4000-8000-000000000113'
QUEUE = '00000000-0000-4000-8000-000000000114'
TURN = '00000000-0000-4000-8000-000000000115'
OTHER_MAIN = '00000000-0000-4000-8000-000000000116'
ACTION = '00000000-0000-4000-8000-000000000117'
REMINDER = '00000000-0000-4000-8000-000000000118'
PROMPT = 'Read archive/sample/' + MESSAGE + '.json and use the existing mailbox protocol.'
RAW_SECRET = '/private/raw-secret-payload'
WS_GUID = b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11'


class WireServer:
    """Only localhost Unix sockets and a synthetic implementation of the documented messages."""

    def __init__(self, endpoint, reply, *, handshake=b'101 Switching Protocols', accept_key=True):
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.bind(str(endpoint))
        endpoint.chmod(0o600)
        self.socket.listen(1)
        self.socket.settimeout(2)
        self.requests = []
        self.reply = reply
        self.handshake = handshake
        self.accept_key = accept_key
        self.failure = None
        self.thread = threading.Thread(target=self.serve, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.socket.close()
        self.thread.join(4)
        if self.thread.is_alive():
            raise AssertionError('The fake Codex app-server request did not finish')
        if self.failure:
            raise AssertionError('The fake Codex app-server protocol failed') from self.failure

    @staticmethod
    def frame(stream):
        header = stream.read(2)
        if not header:
            raise EOFError
        opcode, size = header
        if opcode != 0x81 or not (size & 0x80):
            raise AssertionError('Expected a masked client text frame')
        size ^= 0x80
        if size in (126, 127):
            size = int.from_bytes(stream.read(2 if size == 126 else 8), 'big')
        mask = stream.read(4)
        data = stream.read(size)
        return json.loads(bytes(byte ^ mask[i % 4] for i, byte in enumerate(data)))

    @staticmethod
    def response_frame(value):
        payload = json.dumps(value).encode()
        if len(payload) < 126:
            header = bytes((129, len(payload)))
        elif len(payload) <= 65535:
            header = b'\x81\x7e' + struct.pack('!H', len(payload))
        else:
            header = b'\x81\x7f' + struct.pack('!Q', len(payload))
        return header + payload

    def serve(self):
        try:
            try:
                client, _ = self.socket.accept()
            except (OSError, TimeoutError):
                return
            with client, client.makefile('rb') as stream:
                client.settimeout(3)
                key = None
                while line := stream.readline():
                    if line.lower().startswith(b'sec-websocket-key:'):
                        key = line.split(b':', 1)[1].strip()
                    if line == b'\r\n':
                        break
                if key is None:
                    return
                signature = base64.b64encode(hashlib.sha1(key + WS_GUID).digest()) if self.accept_key else b'wrong'
                client.sendall(b'HTTP/1.1 ' + self.handshake + b'\r\nSec-WebSocket-Accept: ' +
                               signature + b'\r\n\r\n')
                if not self.accept_key or not self.handshake.startswith(b'101'):
                    return
                while True:
                    try:
                        request = self.frame(stream)
                    except EOFError:
                        return
                    self.requests.append(request)
                    if 'id' in request:
                        response = self.reply(request)
                        if response is None:
                            return
                        if not isinstance(response, bytes):
                            response = self.response_frame({'id': request['id'], **response})
                        client.sendall(response)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception as error:
            self.failure = error


class CodexWakeTests(unittest.TestCase):
    def setUp(self):
        # A short temporary base fits native macOS Unix socket limits.
        temporary = tempfile.TemporaryDirectory(dir='/tmp', prefix='hwt-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.runtime = self.root / 'run'
        self.cwd = self.root / 'sample worktree'
        self.cwd.mkdir()
        self.action = {'route': 'sample', 'kind': 'validated_assignment', 'record_id': MESSAGE,
                       'endpoint': MAIN, 'session_id': MAIN, 'working_directory': str(self.cwd),
                       'action_id': ACTION, 'reminder_id': REMINDER}
        replacement = patch.object(codex, 'runtime_directory', return_value=self.runtime)
        replacement.start()
        self.addCleanup(replacement.stop)

    def thread(self, **fields):
        return {'id': MAIN, 'cwd': str(self.cwd), 'source': 'cli',
                'parentThreadId': None, 'status': {'type': 'idle'}, **fields}

    def reply(self, overrides=None):
        def respond(request):
            responses = {
                'initialize': {}, 'thread/loaded/list': {'data': [CHILD, MAIN]},
                'thread/read': {'thread': self.thread()},
                'thread/queue/list': {'data': []},
                'thread/queue/add': {'queuedSubmission': {'id': QUEUE}},
                'thread/queue/start': {'turn': {'id': TURN, 'status': 'inProgress'}},
                'thread/queue/delete': {'deleted': True},
                'thread/turns/list': {'data': []},
            }
            result = responses[request['method']]
            if overrides and request['method'] in overrides:
                override = overrides[request['method']]
                return override(request) if callable(override) else override
            return {'result': result}
        return respond

    @contextlib.contextmanager
    def launched(self, overrides=None, **options):
        with codex.owned_launch(self.root, 'sample', self.cwd) as endpoint:
            with WireServer(endpoint, self.reply(overrides), **options) as server:
                yield server

    def deliver(self, **fields):
        return codex.notify(self.root, self.action, PROMPT, **fields)

    @staticmethod
    def methods(server):
        return [row['method'] for row in server.requests]

    def test_exact_idle_main_wakes_even_when_child_is_loaded_before_it(self):
        with self.launched() as server:
            result = self.deliver()
        self.assertEqual((result['notification'], result['wake'], result['turn_id']),
                         ('delivered', 'confirmed', TURN))
        self.assertEqual(self.methods(server), [
            'initialize', 'initialized', 'thread/loaded/list', 'thread/read', 'thread/queue/list',
            'thread/queue/add', 'thread/queue/start',
        ])
        thread_requests = [row for row in server.requests if row['method'].startswith(('thread/read', 'thread/queue/'))]
        self.assertEqual([MAIN] * len(thread_requests), [r['params']['threadId'] for r in thread_requests])
        add = next(row['params'] for row in server.requests if row['method'] == 'thread/queue/add')
        self.assertEqual(add['input'], [{'type': 'text', 'text': PROMPT, 'text_elements': []}])
        self.assertEqual(server.requests[-1]['params']['queuedSubmissionId'], QUEUE)
        self.assertEqual([], list(self.runtime.iterdir()))

    def test_active_exact_main_receives_no_queue_mutation(self):
        with self.launched({'thread/read': {'result': {'thread': self.thread(status={'type': 'active'})}}}) as server:
            result = self.deliver()
        self.assertEqual((result['notification'], result['wake'], result['reason']),
                         ('not_attempted', 'not_attempted', codex.BUSY))
        self.assertEqual(server.requests[-1]['method'], 'thread/read')
        self.assertNotIn('thread/queue/add', self.methods(server))

    def test_unloaded_forked_wrong_id_or_wrong_cwd_cannot_receive_wake(self):
        for override in (
            {'thread/loaded/list': {'result': {'data': [CHILD]}}},
            {'thread/read': {'result': {'thread': self.thread(parentThreadId=OTHER_MAIN)}}},
            {'thread/read': {'result': {'thread': self.thread(id=CHILD)}}},
            {'thread/read': {'result': {'thread': self.thread(cwd='/other/cwd')}}},
            {'thread/read': {'result': {'thread': self.thread(source={'subAgent': 'review'})}}},
            {'thread/read': {'result': {'thread': self.thread(sessionId=CHILD)}}},
        ):
            with self.subTest(override=override), self.launched(override) as server:
                result = self.deliver()
                self.assertEqual(result['reason'], codex.UNAVAILABLE)
                self.assertNotIn('thread/queue/add', self.methods(server))

    def test_multiple_live_launchers_attesting_same_main_fail_closed(self):
        with self.launched() as first, self.launched() as second:
            result = self.deliver()
        self.assertEqual(result['reason'], codex.UNAVAILABLE)
        for server in (first, second):
            self.assertEqual(self.methods(server)[-1], 'thread/read')
            self.assertNotIn('thread/queue/add', self.methods(server))

    def test_mailbox_alias_delivers_to_the_registered_main_session_id(self):
        self.action['endpoint'] = OTHER_MAIN
        with self.launched() as server:
            self.assertEqual(self.deliver()['wake'], 'confirmed')
        api_ids = [request['params']['threadId'] for request in server.requests
                   if request['method'] == 'thread/read' or request['method'].startswith('thread/queue/')]
        self.assertEqual([MAIN] * len(api_ids), api_ids)

    def test_host_report_does_not_expose_rpc_failure_payload(self):
        failing = {'thread/queue/add': {'error': {'message': RAW_SECRET}}}
        with self.launched(failing) as server:
            result = self.deliver()
        self.assertEqual((result['notification'], result['wake']), ('unconfirmed', 'unconfirmed'))
        self.assertNotIn(RAW_SECRET, str(result))
        self.assertNotIn('thread/queue/start', self.methods(server))

    def test_host_acceptance_without_turn_start_keeps_wake_unconfirmed(self):
        with self.launched({'thread/queue/start': None}) as server:
            outcome = self.deliver()
        self.assertEqual((outcome['notification'], outcome['wake']), ('delivered', 'unconfirmed'))
        self.assertNotIn('turn_id', outcome)
        self.assertEqual('thread/queue/start', self.methods(server)[-1])

    def test_queue_start_rejected_during_active_transition_is_withdrawn(self):
        with self.launched({'thread/queue/start': {'error': {'message': RAW_SECRET}}}) as server:
            outcome = self.deliver()
        self.assertEqual((outcome['notification'], outcome['wake']), ('delivered', 'not_attempted'))
        self.assertEqual(self.methods(server)[-3:], ['thread/queue/start', 'thread/turns/list', 'thread/queue/delete'])
        self.assertNotIn(RAW_SECRET, str(outcome))

    def test_tui_dequeue_race_confirms_only_turn_with_correlated_client_message(self):
        client_ids = []

        def add(request):
            client_ids.append(request['params']['clientUserMessageId'])
            return {'result': {'queuedSubmission': {'id': QUEUE}}}

        def turns(_request):
            return {'result': {'data': [
                {'id': OTHER_MAIN, 'startedAt': 5, 'items': [
                    {'type': 'userMessage', 'clientId': OTHER_MAIN}]},
                {'id': TURN, 'startedAt': 4, 'items': [
                    {'type': 'userMessage', 'clientId': client_ids[0]}]},
            ]}}

        overrides = {'thread/queue/add': add, 'thread/queue/start': {'error': {'message': RAW_SECRET}},
                     'thread/turns/list': turns}
        with self.launched(overrides) as server:
            result = self.deliver()
        self.assertEqual((result['notification'], result['wake'], result['turn_id']),
                         ('delivered', 'confirmed', TURN))
        self.assertNotIn('thread/queue/delete', self.methods(server))

    def test_unrelated_queued_user_input_keeps_current_thread_untouched(self):
        with self.launched({'thread/queue/list': {'result': {'data': [
                {'id': QUEUE, 'clientUserMessageId': OTHER_MAIN}]}}}) as server:
            self.assertEqual(self.deliver()['reason'], codex.BUSY)
        self.assertEqual(self.methods(server)[-1], 'thread/queue/list')

    def test_hold_after_queue_acceptance_withdraws_before_start(self):
        decisions = iter((True, True, False))
        with self.launched() as server:
            outcome = self.deliver(allowed=lambda: next(decisions))
        self.assertEqual((outcome['notification'], outcome['wake'], outcome['reason']),
                         ('delivered', 'not_attempted', codex.HELD))
        self.assertEqual(self.methods(server)[-2:], ['thread/queue/add', 'thread/queue/delete'])
        self.assertNotIn('thread/queue/start', self.methods(server))

    def test_hold_before_queue_cannot_enqueue(self):
        with self.launched() as server:
            outcome = self.deliver(allowed=lambda: False)
        self.assertEqual(outcome['reason'], codex.HELD)
        self.assertEqual(self.methods(server)[-1], 'thread/read')

    def test_host_queue_reuses_existing_correlation_instead_of_adding(self):
        # Capture the client-generated deterministic ID from an initial accepted notification.
        with self.launched({'thread/queue/start': None}) as first:
            self.deliver()
        request = next(row for row in first.requests if row['method'] == 'thread/queue/add')
        client_id = request['params']['clientUserMessageId']
        with self.launched({'thread/queue/list': {'result': {'data': [
                {'id': TURN, 'clientUserMessageId': OTHER_MAIN},
                {'id': QUEUE, 'clientUserMessageId': client_id}]}}}) as server:
            outcome = self.deliver()
        self.assertEqual(outcome['wake'], 'confirmed')
        self.assertNotIn('thread/queue/add', self.methods(server))
        self.assertEqual(server.requests[-1]['params']['queuedSubmissionId'], QUEUE)

    def test_unavailable_without_binding_uuid_session_or_private_directory(self):
        self.assertEqual(self.deliver()['reason'], codex.UNAVAILABLE)
        self.runtime.mkdir(mode=0o755)
        self.assertEqual(self.deliver()['reason'], codex.UNAVAILABLE)
        self.action['session_id'] = CHILD
        self.assertEqual(self.deliver()['reason'], codex.UNAVAILABLE)
        self.action['endpoint'] = '../path'
        self.assertEqual(self.deliver()['reason'], codex.UNAVAILABLE)

    def test_bound_socket_requires_live_exact_route_and_cwd(self):
        with codex.owned_launch(self.root, 'sample', self.cwd) as endpoint, socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(endpoint))
            endpoint.chmod(0o600)
            self.assertEqual(codex.bound_socket(endpoint.parent, 'sample', str(self.cwd)), endpoint)
            self.assertIsNone(codex.bound_socket(endpoint.parent, 'orchestrator', str(self.cwd)))
            self.assertIsNone(codex.bound_socket(endpoint.parent, 'sample', str(self.root)))
            owner = endpoint.parent / 'owner.lock'
            owner.chmod(0o644)
            self.assertIsNone(codex.bound_socket(endpoint.parent, 'sample', str(self.cwd)))
        stale = self.runtime / 'launch-12345678'
        stale.mkdir(mode=0o700)
        (stale / 'owner.lock').write_text(json.dumps({'route': 'sample', 'cwd': str(self.cwd)}), encoding='utf-8')
        (stale / 'owner.lock').chmod(0o600)
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(stale / 'app.sock'))
            (stale / 'app.sock').chmod(0o600)
            self.assertIsNone(codex.bound_socket(stale, 'sample', str(self.cwd)))

    def test_unsafe_or_malformed_binding_does_not_count_as_a_running_session(self):
        with codex.owned_launch(self.root, 'sample', self.cwd) as endpoint, socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(endpoint))
            endpoint.chmod(0o600)
            owner = endpoint.parent / 'owner.lock'
            owner.write_text(RAW_SECRET, encoding='utf-8')
            self.assertIsNone(codex.bound_socket(endpoint.parent, 'sample', str(self.cwd)))
            owner.unlink()
            owner.symlink_to(self.root / 'not-readable')
            self.assertIsNone(codex.bound_socket(endpoint.parent, 'sample', str(self.cwd)))

    def test_invalid_http_upgrade_signature_and_server_frames_do_not_deliver(self):
        cases = (
            ({}, {'handshake': b'403 Forbidden'}),
            ({}, {'accept_key': False}),
            ({'thread/read': b'\x82\x00'}, {}),
            ({'thread/read': b'\x81\x7f' + struct.pack('!Q', codex.MAX_FRAME + 1)}, {}),
            ({'thread/read': WireServer.response_frame('unstructured')}, {}),
            ({'thread/read': {'result': []}}, {}),
        )
        for override, options in cases:
            with self.subTest(options=options, override=override), self.launched(override, **options):
                self.assertEqual(self.deliver()['reason'], codex.UNAVAILABLE)

    def test_rpc_can_read_extended_length_response_frames(self):
        data = [CHILD, MAIN, 'x' * 70000]
        with self.launched({'thread/loaded/list': {'result': {'data': data}}}):
            self.assertEqual(self.deliver()['wake'], 'confirmed')


FAKE_LAUNCHER = r'''#!/usr/bin/env python3
import json
import os
import signal
import socket
import sys
import time
from pathlib import Path

argv = sys.argv[1:]
folder = Path(os.environ['FAKE_CODEX_FOLDER'])
held = Path(os.environ['FAKE_LOCK_PATH']).stat()
try:
    candidate = os.fstat(int(os.environ['FAKE_LOCK_DESCRIPTOR']))
    inherited = (candidate.st_ino, candidate.st_dev) == (held.st_ino, held.st_dev)
except OSError:
    inherited = False
if argv[0] == 'app-server':
    path = Path(argv[-1].removeprefix('unix://'))
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path))
        path.chmod(0o600)
        server.listen(1)
        def stopped(_signum, _frame):
            (folder / 'server-stopped').write_text('yes')
            sys.exit(0)
        signal.signal(signal.SIGTERM, stopped)
        (folder / 'server').write_text(json.dumps({
            'argv': argv, 'pid': os.getpid(), 'inherited': inherited,
        }))
        while True:
            time.sleep(0.1)
else:
    def stopped(_signum, _frame):
        (folder / 'tui-stopped').write_text('yes')
        sys.exit(0)
    signal.signal(signal.SIGTERM, stopped)
    (folder / 'tui').write_text(json.dumps({'argv': argv, 'pid': os.getpid(), 'inherited': inherited}))
    if os.environ.get('FAKE_CODEX_KEEP_TUI'):
        while True:
            time.sleep(0.1)
    sys.exit(9)
'''


class CodexLaunchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir='/tmp', prefix='hwl-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.runtime = self.root / 'run'
        self.cwd = self.root / 'project'
        self.cwd.mkdir()
        self.fake = self.root / 'codex'
        self.fake.write_text(FAKE_LAUNCHER, encoding='utf-8')
        self.fake.chmod(0o700)
        self.lock = self.root / '.orchestrator.lock'
        descriptor = os.open(self.lock, os.O_WRONLY | os.O_CREAT, 0o600)
        self.addCleanup(os.close, descriptor)
        os.set_inheritable(descriptor, True)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        self.command = [str(self.fake), '--no-daemon', '--model', 'synthetic', '--', 'Startup test']
        updates = [
            patch.object(codex, 'runtime_directory', return_value=self.runtime),
            patch.dict(os.environ, FAKE_CODEX_FOLDER=str(self.root), FAKE_LOCK_DESCRIPTOR=str(descriptor),
                       FAKE_LOCK_PATH=str(self.lock)),
        ]
        for replacement in updates:
            replacement.start()
            self.addCleanup(replacement.stop)

    def read(self, name):
        return json.loads((self.root / name).read_text(encoding='utf-8'))

    def test_launch_binds_interactive_tui_and_app_server_to_launcher_lifetime(self):
        self.assertEqual(codex.launch(self.command, self.root, 'sample', self.cwd), 9)
        app = self.read('server')
        tui = self.read('tui')
        self.assertFalse(app['inherited'])
        self.assertFalse(tui['inherited'])
        self.assertEqual(tui['argv'][0], '--remote')
        self.assertTrue(tui['argv'][1].startswith(f'unix://{self.runtime}/launch-'))
        self.assertEqual(tui['argv'][2:], ['--model', 'synthetic', '--', 'Startup test'])
        self.assertEqual([], list(self.runtime.iterdir()))
        for child in (tui['pid'], app['pid']):
            with self.assertRaises(ProcessLookupError):
                os.kill(child, 0)

    def test_supervisor_stops_both_children_on_team_stop(self):
        received = []

        def request_stop_when_tui_ready():
            deadline = time.monotonic() + 3
            while not (self.root / 'tui').exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            received.append(signal.SIGTERM)

        stop = threading.Thread(target=request_stop_when_tui_ready)
        stop.start()
        try:
            with patch.dict(os.environ, FAKE_CODEX_KEEP_TUI='true'), codex.owned_launch(
                    self.root, 'sample', self.cwd) as endpoint:
                self.assertEqual(codex.supervise(self.command, endpoint, received), 128 + signal.SIGTERM)
        finally:
            stop.join(3)
        self.assertEqual((self.root / 'server-stopped').read_text(), 'yes')
        self.assertEqual((self.root / 'tui-stopped').read_text(), 'yes')
        self.assertEqual([], list(self.runtime.iterdir()))

    def test_orchestrator_shell_settings_reach_the_private_server(self):
        start = runpy.run_path(str(SOURCE.with_name('start')))['launch_wakeable_codex']
        settings = [
            '-c', 'shell_environment_policy.set.HARNESS_MAILBOX_ROUTE="orchestrator"',
            '-c', 'shell_environment_policy.set.HARNESS_MAILBOX_ROOT=' + json.dumps(str(self.root)),
        ]
        with patch.object(runpy, 'run_path', return_value={'launch': codex.launch}), patch.dict(
                os.environ, HARNESS_MAILBOX_ROUTE='orchestrator', HARNESS_MAILBOX_ROOT=str(self.root)):
            with self.assertRaises(SystemExit) as stopped:
                start(SOURCE.parent, self.command.copy(), self.root, 'orchestrator', self.root)
        self.assertEqual(stopped.exception.code, 9)
        server = self.read('server')['argv']
        self.assertEqual(server[0], 'app-server')
        self.assertCountEqual(server[1:-2], settings)
        self.assertEqual(server[-2], '--listen')
        self.assertEqual(self.read('tui')['argv'][2:], [*server[1:-2], *self.command[2:]])

    def test_transition_codex_shell_receives_the_reserved_tmux_pane(self):
        start = runpy.run_path(str(SOURCE.with_name('start')))['launch_wakeable_codex']
        with patch.object(runpy, 'run_path', return_value={'launch': codex.launch}), patch.dict(
                os.environ, HARNESS_MAILBOX_ROUTE='orchestrator', HARNESS_MAILBOX_ROOT=str(self.root),
                HARNESS_MAILBOX_TRANSITION_PROOF=str(self.root / 'proof.json'), TMUX_PANE='%42'):
            with self.assertRaises(SystemExit) as stopped:
                start(SOURCE.parent, self.command.copy(), self.root, 'orchestrator', self.root)
        self.assertEqual(stopped.exception.code, 9)
        self.assertIn('shell_environment_policy.set.TMUX_PANE="%42"', self.read('server')['argv'])
        self.assertIn('shell_environment_policy.set.TMUX_PANE="%42"', self.read('tui')['argv'])

    def test_worker_shell_settings_reach_the_private_server_and_tui(self):
        start = runpy.run_path(str(SOURCE.with_name('start')))['launch_wakeable_codex']
        settings = [
            '-c', 'shell_environment_policy.set.HARNESS_MAILBOX_ROOT=' + json.dumps(str(self.root)),
            '-c', 'shell_environment_policy.set.HARNESS_MAILBOX_ROUTE="sample"',
        ]
        with patch.object(runpy, 'run_path', return_value={'launch': codex.launch}), patch.dict(
                os.environ, HARNESS_MAILBOX_ROUTE='sample', HARNESS_MAILBOX_ROOT=str(self.root)):
            with self.assertRaises(SystemExit) as stopped:
                start(SOURCE.parent, self.command.copy(), self.root, 'sample', self.cwd)
        self.assertEqual(stopped.exception.code, 9)
        self.assertEqual(self.read('server')['argv'][1:-2], settings)
        self.assertEqual(self.read('tui')['argv'][2:], [*settings, *self.command[2:]])

    def test_worker_shell_settings_survive_private_server_fallback(self):
        start = runpy.run_path(str(SOURCE.with_name('start')))['launch_wakeable_codex']
        self.fake.write_text('#!/bin/sh\nexit 1\n', encoding='utf-8')
        command = self.command.copy()
        with patch.object(runpy, 'run_path', return_value={'launch': codex.launch}), patch.dict(
                os.environ, HARNESS_MAILBOX_ROUTE='sample', HARNESS_MAILBOX_ROOT=str(self.root)):
            self.assertIsNone(start(SOURCE.parent, command, self.root, 'sample', self.cwd))
        self.assertEqual(command[2:6], [
            '-c', 'shell_environment_policy.set.HARNESS_MAILBOX_ROOT=' + json.dumps(str(self.root)),
            '-c', 'shell_environment_policy.set.HARNESS_MAILBOX_ROUTE="sample"',
        ])
        self.assertEqual(command[6:], self.command[2:])

    def test_unsupported_app_server_returns_legacy_fallback_without_terminal_side_effects(self):
        self.fake.write_text('#!/bin/sh\nexit 1\n', encoding='utf-8')
        self.assertIsNone(codex.launch(self.command, self.root, 'sample', self.cwd))
        self.assertFalse((self.root / 'tui').exists())
        self.assertEqual([], list(self.runtime.iterdir()))

    def test_insecure_runtime_or_missing_binary_leaves_legacy_available(self):
        self.runtime.mkdir(mode=0o755)
        self.assertIsNone(codex.launch(self.command, self.root, 'sample', self.cwd))
        self.runtime.chmod(0o700)
        self.fake.unlink()
        self.assertIsNone(codex.launch(self.command, self.root, 'sample', self.cwd))

    def test_termination_signal_is_captured_and_original_handler_restored(self):
        previous = signal.getsignal(signal.SIGHUP)
        with codex.termination_signals() as seen:
            signal.raise_signal(signal.SIGHUP)
            self.assertEqual(seen, [signal.SIGHUP])
        self.assertIs(signal.getsignal(signal.SIGHUP), previous)

    def test_unresponsive_child_is_killed_after_grace_period(self):
        child = subprocess.Popen([sys.executable, '-c', '''
import signal
import time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
print('ready', flush=True)
time.sleep(5)
'''], stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.wait)
        self.addCleanup(child.stdout.close)
        self.addCleanup(lambda: child.kill() if child.poll() is None else None)
        self.assertEqual(child.stdout.readline(), 'ready\n')
        codex.stop_child(child)
        self.assertEqual(child.returncode, -signal.SIGKILL)

"""The Arguslog hook on temporary mailboxes, a fake Arguslog API and loopback servers only."""
import contextlib
import fcntl
import http.client
import io
import json
import os
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import uuid
import warnings
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import arguslog_hook as hook
import coordinator_action
import receive

SCRIPTS = Path(hook.__file__).resolve().parent
PLUGIN = SCRIPTS.parents[3] / 'copilot-mailbox'
NOW = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
ENDPOINT = '00000000-0000-4000-8000-0000000000a1'
NEW_ENDPOINT = '00000000-0000-4000-8000-0000000000b2'
NATIVE = '00000000-0000-4000-8000-0000000000c3'
TOKEN = 'synthetic-pat-canary-7f3a'
ALERT = {'projectId': 7, 'projectSlug': 'frontend', 'orgSlug': 'acme', 'issueId': 42, 'level': 'error',
         'issueTitle': 'TypeError: x is undefined', 'url': 'https://arguslog.example/issues/42',
         'occurrenceCount': 3, 'firstSeenAt': '2026-12-27T10:00:00Z',
         'lastSeenAt': '2026-12-27T11:00:00.123456789Z'}
PAYLOAD = {'exception': {'values': [{'type': 'TypeError', 'value': 'x is undefined', 'stacktrace': {'frames': [
               {'function': 'outer', 'filename': 'a.js', 'lineno': 1, 'colno': 2},
               {'function': 'inner', 'filename': 'b.js', 'lineno': 9, 'inApp': True}]}}]},
           'release': '1.2.3', 'environment': 'production',
           'user': {'email': 'private-user-canary@example.test'}, 'request': {'url': 'request-canary'},
           'breadcrumbs': [{'message': 'breadcrumb-canary'}], 'tags': {'k': 'tag-canary'},
           'contexts': {'k': 'context-canary'}, 'extra': {'k': 'extra-canary'}}
RAW_ERROR = '/home/private/mailbox: [Errno 13] Permission denied'


def body_of(payload=PAYLOAD):
    return json.dumps({'data': [{'payload': payload}]}).encode('utf-8')


def notification(**changes):
    return json.dumps({'alert': dict(ALERT, **changes)}).encode('utf-8')


def http_error(code):
    error = urllib.error.HTTPError('http://api.invalid', code, 'raw ' + TOKEN, {}, None)
    error.close()
    return error


class FakeApi:
    """Pops one outcome per call; the last one repeats. An exception outcome is raised."""

    def __init__(self):
        self.outcomes = [body_of()]
        self.calls = []
        self.during = lambda: None

    def __call__(self, request, timeout):
        self.calls.append((request.full_url, request.get_header('Authorization'), timeout))
        self.during()
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return io.BytesIO(outcome)


class MailboxCase(unittest.TestCase):
    def setUp(self):
        # A collected response of any earlier test must not print into a captured stream.
        self.enterContext(warnings.catch_warnings())
        warnings.simplefilter('ignore', ResourceWarning)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.register_projects('frontend', 'billing')
        (self.root / 'sessions').mkdir()
        (self.root / 'copilot-mailbox').mkdir()
        shutil.copy(PLUGIN / 'native_listener.py', self.root / 'copilot-mailbox')
        (self.root / '.env').write_text(f'ARGUSLOG_PAT={TOKEN}\n', encoding='utf-8')
        self.now = NOW
        self.sleeps = []
        self.api = FakeApi()
        self.services = hook.Services(clock=lambda: self.now, sleep=self.sleeps.append, open_url=self.api,
                                      spawn_hook=self.refuse_spawn)
        self.hook = hook.Hook(self.root, self.services)
        self.orchestrator_lock = None
        self.addCleanup(self.end_orchestrator)

    def refuse_spawn(self, *args):
        raise AssertionError('no receiver may be spawned here')

    def register_projects(self, *names):
        (self.root / 'projects.json').write_text(
            json.dumps({'projects': [{'id': name} for name in names]}), encoding='utf-8')

    def start_orchestrator(self, endpoint=ENDPOINT, native=NATIVE, **fields):
        """Hold the orchestrator lock as the launcher does and register the session."""
        if self.orchestrator_lock is None:
            descriptor = os.open(self.root / hook.ORCHESTRATOR_LOCK, os.O_CREAT | os.O_RDWR, 0o600)
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            self.orchestrator_lock = descriptor
        os.ftruncate(self.orchestrator_lock, 0)
        os.pwrite(self.orchestrator_lock, json.dumps({'session_id': native}).encode(), 0)
        for old in (self.root / 'sessions').glob('orchestrator*.json'):
            old.unlink()
        record = dict(session_id=native, agent_id=endpoint, host='Claude Code', role='orchestrator',
                      project=None, status='active', **fields)
        (self.root / 'sessions' / f'orchestrator--{endpoint}.json').write_text(json.dumps(record))

    def end_orchestrator(self):
        if self.orchestrator_lock is not None:
            os.close(self.orchestrator_lock)
            self.orchestrator_lock = None

    def receive(self, **changes):
        status = self.hook.receive(notification(**changes))
        self.assertEqual(status, 200)
        return self.outcome()

    def outcome(self):
        return json.loads((self.root / '.arguslog-hook/last.json').read_text())['outcome']

    def messages(self, folder='inbox'):
        paths = sorted((self.root / folder / 'orchestrator').glob('*.json'))
        return [json.loads(path.read_text()) for path in paths]

    def only_message(self):
        found = self.messages()
        self.assertEqual(len(found), 1, found)
        return found[0]

    def record(self, name='7-42.json'):
        return json.loads((self.root / '.arguslog-hook/issues' / name).read_text())

    def records_exist(self):
        return bool(list((self.root / '.arguslog-hook/issues').glob('*.json')))

    def hand_over_published(self):
        """One new alert, published to a running orchestrator; the message."""
        self.start_orchestrator()
        self.receive()
        self.hook.deliver()
        return self.only_message()

    def archive(self, message):
        folder = self.root / 'archive' / 'orchestrator'
        folder.mkdir(parents=True, exist_ok=True)
        name = message['id'] + '.json'
        os.replace(self.root / 'inbox/orchestrator' / name, folder / name)

    def task(self, message_id, status='done', finished=timedelta(minutes=31), **fields):
        task_id = str(uuid.uuid4())
        folder = self.root / 'tasks' / 'frontend'
        folder.mkdir(parents=True, exist_ok=True)
        task = dict(id=task_id, status=status,
                    description=f'Fix it\n  Arguslog-Hook: {message_id}  \nmore', **fields)
        if finished is not None:
            task['completed_at'] = (self.now - finished).isoformat()
        path = folder / f'{task_id}.json'
        path.write_text(json.dumps(task))
        return path, task

    def set_status(self, path, task, status):
        path.write_text(json.dumps(dict(task, status=status)))


class RuleTests(MailboxCase):
    def test_rule_1_wrong_path_is_refused(self):
        part = 'p' * 43
        server = hook.Receiver(self.hook, 0, part)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        for path in ('/', '/hook/', '/hook/' + 'q' * 43, '/hook/' + part + '/', '/hook/' + part + '?a=1',
                     '/hook/' + part[:-1]):
            with self.subTest(path=path):
                status, _, answer = post(server.server_port, path, notification())
                self.assertEqual((status, json.loads(answer)), (404, {'ok': False}))
        self.assertFalse((self.root / '.arguslog-hook').exists())
        self.assertEqual(self.api.calls, [])

    def test_rule_2_test_notification_is_answered_without_message_or_token(self):
        self.start_orchestrator()
        with mock.patch.object(hook, 'env_values', side_effect=AssertionError('token file read')):
            self.assertEqual(self.hook.receive(json.dumps({'test': True, 'alert': ALERT}).encode()), 200)
            self.hook.deliver()
        self.assertEqual(self.outcome(), 'test')
        self.assertEqual((self.messages(), self.api.calls, self.records_exist()), ([], [], False))

    def test_rule_3_other_levels_end(self):
        self.start_orchestrator()
        for level in ('warning', 'info', 'debug', 'WARNING'):
            with self.subTest(level=level):
                self.assertEqual(self.receive(level=level), 'ignored_level')
        self.hook.deliver()
        self.assertEqual((self.messages(), self.api.calls, self.records_exist()), ([], [], False))

    def test_rule_3_error_and_fatal_are_accepted_in_any_case(self):
        for issue, level in enumerate(('error', 'fatal', 'ERROR', 'Fatal'), 1):
            with self.subTest(level=level):
                self.assertEqual(self.receive(issueId=issue, level=level), 'accepted_new')
                self.assertEqual(self.record(f'7-{issue}.json')['alert']['level'], level.lower())

    def test_rule_4_project_outside_the_mailbox_ends(self):
        self.start_orchestrator()
        self.assertEqual(self.receive(projectSlug='elsewhere'), 'unknown_project')
        self.hook.deliver()
        self.assertEqual((self.messages(), self.api.calls, self.records_exist()), ([], [], False))

    def test_rule_5_pending_record_ends(self):
        self.receive()
        first = self.record()
        self.assertEqual(self.receive(), 'already_handed_over')
        self.assertEqual(self.record(), first)

    def test_rule_5_unarchived_message_ends_without_a_task_scan_even_when_its_task_finished(self):
        message = self.hand_over_published()
        self.task(message['id'])
        with mock.patch.object(hook, 'tasks_carrying', side_effect=AssertionError('scanned')):
            self.assertEqual(self.receive(), 'already_handed_over')

    def test_rule_5_archived_message_without_a_task_ends(self):
        self.archive(self.hand_over_published())
        self.assertEqual(self.receive(), 'already_handed_over')
        self.assertEqual(self.record()['state'], 'published')

    def test_rule_5_open_task_ends_and_only_that_file_is_read_until_it_finishes(self):
        message = self.hand_over_published()
        self.archive(message)
        path, task = self.task(message['id'], status='in_progress', finished=None)
        self.assertEqual(self.receive(), 'already_handed_over')
        self.assertEqual(self.record()['open_task'], str(path.relative_to(self.root)))
        with mock.patch.object(hook, 'tasks_carrying', side_effect=AssertionError('scanned')):
            self.assertEqual(self.receive(), 'already_handed_over')
        self.set_status(path, dict(task, completed_at=(NOW - timedelta(hours=1)).isoformat()), 'done')
        with mock.patch.object(hook, 'tasks_carrying', wraps=hook.tasks_carrying) as scan:
            self.assertEqual(self.receive(), 'accepted_returned')
        self.assertEqual(scan.call_count, 1)

    def test_rule_5_vanished_remembered_task_leads_to_one_scan(self):
        message = self.hand_over_published()
        self.archive(message)
        path, _ = self.task(message['id'], status='open', finished=None)
        self.receive()
        path.unlink()
        with mock.patch.object(hook, 'tasks_carrying', wraps=hook.tasks_carrying) as scan:
            self.assertEqual(self.receive(), 'already_handed_over')
        self.assertEqual(scan.call_count, 1)

    def test_rule_6_recurrence_after_the_grace_period_gives_one_returned_message(self):
        message = self.hand_over_published()
        self.archive(message)
        path, task = self.task(message['id'])
        self.assertEqual(self.receive(), 'accepted_returned')
        self.hook.deliver()
        returned = self.only_message()
        self.assertNotEqual(returned['id'], message['id'])
        self.assertEqual(returned['arguslog']['kind'], 'returned')
        self.assertEqual(returned['arguslog']['previous_task'],
                         {'id': task['id'], 'path': str(path.relative_to(self.root))})
        self.assertIn(f"returned after task {task['id']} was finished", returned['body'])
        self.assertIn('returned error', returned['subject'])
        self.assertEqual(self.receive(), 'already_handed_over')
        self.hook.deliver()
        self.assertEqual(len(self.messages()), 1)

    def test_rule_6_grace_period_boundary(self):
        message = self.hand_over_published()
        self.archive(message)
        self.task(message['id'], finished=timedelta(minutes=29, seconds=59))
        self.assertEqual(self.receive(), 'within_grace')
        self.assertEqual(self.record()['state'], 'published')
        self.now += timedelta(seconds=1)
        self.assertEqual(self.receive(), 'accepted_returned')

    def test_rule_6_every_finished_status_counts(self):
        statuses = ('done', 'completed', 'cancelled', 'canceled', 'stopped', 'closed', 'retired', 'verified_done')
        self.start_orchestrator()
        for issue, status in enumerate(statuses, 100):
            with self.subTest(status=status):
                self.receive(issueId=issue)
                self.hook.deliver()
                message = self.only_message()
                self.archive(message)
                self.task(message['id'], status=status)
                self.assertEqual(self.receive(issueId=issue), 'accepted_returned')
                self.hook.deliver()
                self.archive(self.only_message())

    def test_rule_6_finish_time_falls_back_to_updated_at_then_file_time(self):
        an_hour_ago = NOW - timedelta(hours=1)
        cases = {'updated_at': (1, {'updated_at': an_hour_ago.isoformat()}, None, 'accepted_returned'),
                 'invalid field, old file': (2, {'completed_at': 'yesterday'}, an_hour_ago, 'accepted_returned'),
                 'naive field, fresh file': (3, {'updated_at': '2020-01-01T00:00:00'}, NOW, 'within_grace')}
        self.start_orchestrator()
        for name, (issue, fields, modified, expected) in cases.items():
            with self.subTest(name):
                self.receive(issueId=issue)
                self.hook.deliver()
                message = self.only_message()
                self.archive(message)
                path, _ = self.task(message['id'], finished=None, **fields)
                if modified:
                    os.utime(path, (modified.timestamp(), modified.timestamp()))
                self.assertEqual(self.receive(issueId=issue), expected)
                self.hook.deliver()
                for left in self.messages():
                    self.archive(left)

    def test_rule_6_task_without_a_uuid_identity_is_not_linked(self):
        message = self.hand_over_published()
        self.archive(message)
        path, task = self.task(message['id'])
        path.write_text(json.dumps(dict(task, id='../escape')))
        self.assertEqual(self.receive(), 'already_handed_over')

    def test_rule_7_new_issue_reads_the_details_with_the_token_and_publishes_one_message(self):
        message = self.hand_over_published()
        self.assertEqual(self.api.calls, [
            ('http://localhost:8081/api/v1/projects/7/issues/42/events?limit=1', 'Bearer ' + TOKEN, 10)])
        self.assertEqual(message['arguslog']['untrusted']['exception_type'], 'TypeError')
        self.assertIsNone(message['arguslog']['missing'])
        self.assertEqual(self.record()['state'], 'published')
        self.assertEqual(self.record()['message_ids'], [message['id']])
        self.assertEqual(self.outcome(), 'accepted_new')

    def test_mapping_names_another_slug(self):
        (self.root / 'arguslog-projects.json').write_text(
            json.dumps({'web-frontend': 'frontend', 'broken': 7, 'gone': 'removed'}))
        self.assertEqual(self.receive(projectSlug='web-frontend'), 'accepted_new')
        self.assertEqual(self.record()['project'], 'frontend')
        self.assertEqual(self.receive(projectSlug='broken', issueId=1), 'unknown_project')
        self.assertEqual(self.receive(projectSlug='gone', issueId=2), 'unknown_project')
        self.assertEqual(self.receive(projectSlug='billing', issueId=3), 'accepted_new')

    def test_invalid_notifications_answer_400_and_write_no_issue(self):
        cases = {'not json': b'{', 'not utf-8': b'\xff', 'list': b'[]', 'deep': b'[' * 100000,
                 'no alert': b'{}', 'alert text': b'{"alert": "x"}', 'no level': notification(level=None),
                 'projectId': notification(projectId=True), 'issueId': notification(issueId=0),
                 'huge issue': notification(issueId=10 ** 18), 'slug': notification(projectSlug='../x'),
                 'count': notification(occurrenceCount=-1), 'bool count': notification(occurrenceCount=False),
                 'first seen': notification(firstSeenAt='2026-12-27T10:00:00'),
                 'last seen': notification(lastSeenAt='2026-13-40T10:00:00Z')}
        for name, body in cases.items():
            with self.subTest(name):
                self.assertEqual(self.hook.receive(body), 400)
                self.assertEqual(self.outcome(), 'invalid')
        self.assertFalse(self.records_exist())

    def test_a_failing_last_note_does_not_change_the_answer(self):
        (self.root / '.arguslog-hook/last.json').mkdir(parents=True)
        self.assertEqual(self.hook.receive(b'{"test": true}'), 200)


class DeliveryTests(MailboxCase):
    def start_serving(self):
        """The real serving loop on an ephemeral loopback port; the server and the secret path."""
        part = 's' * 43
        server = hook.Receiver(self.hook, 0, part)
        stop = threading.Event()
        thread = threading.Thread(target=hook.serve, args=(self.hook, server, self.services, stop), daemon=True)
        thread.start()

        def end():
            stop.set()
            thread.join(10)
            server.server_close()
        self.addCleanup(end)
        return server, '/hook/' + part

    def test_concurrent_notifications_over_a_real_server_give_one_message(self):
        self.start_orchestrator()
        server, path = self.start_serving()
        self.assertEqual(server.server_address[0], '127.0.0.1')
        answers = []
        threads = [threading.Thread(target=lambda: answers.append(
            post(server.server_port, path, notification())[0])) for _ in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertTrue(wait_until(lambda: self.record()['state'] == 'published'))
        self.assertEqual(answers, [200] * 20)
        self.assertEqual(len(self.messages()), 1)
        self.assertEqual(len(self.api.calls), 1)

    def test_webhook_is_answered_while_the_api_is_still_being_read(self):
        self.start_orchestrator()
        asked, release = threading.Event(), threading.Event()
        self.api.during = lambda: (asked.set(), release.wait(20))
        server, path = self.start_serving()
        self.addCleanup(release.set)
        self.assertEqual(post(server.server_port, path, notification())[0], 200)
        self.assertTrue(asked.wait(10))
        self.assertEqual(post(server.server_port, path, notification(issueId=43))[0], 200)
        self.assertEqual(self.messages(), [])
        release.set()
        self.assertTrue(wait_until(lambda: len(self.messages()) == 2))

    def test_process_lock_is_free_while_the_api_is_read_and_while_the_action_lock_is_awaited(self):
        self.start_orchestrator()
        self.receive()
        free_during_api = []

        def probe():
            free = self.hook.records.acquire(blocking=False)
            free_during_api.append(free)
            if free:
                self.hook.records.release()
        self.api.during = probe
        waiting = threading.Event()
        real_action = coordinator_action.action

        def announced_action(*args, **kwargs):
            waiting.set()
            return real_action(*args, **kwargs)
        held = os.open(self.root, os.O_RDONLY)
        fcntl.flock(held, fcntl.LOCK_EX)
        thread = threading.Thread(target=self.hook.deliver, daemon=True)
        try:
            with mock.patch.object(coordinator_action, 'action', announced_action):
                thread.start()
                self.assertTrue(waiting.wait(10))
                time.sleep(0.2)
                self.assertTrue(thread.is_alive())
                self.assertEqual(self.messages(), [])
                self.assertTrue(self.hook.records.acquire(timeout=5))
                self.hook.records.release()
                self.assertEqual(self.receive(issueId=43), 'accepted_new')
                self.assertEqual(self.record('7-43.json')['state'], 'pending')
        finally:
            os.close(held)
            thread.join(10)
        self.assertTrue(free_during_api)
        self.assertTrue(all(free_during_api))
        self.assertEqual(self.record()['state'], 'published')

    def test_temporary_api_errors_get_two_retries_then_the_message_says_what_is_missing(self):
        failures = {'429': http_error(429), '500': http_error(500), '503': http_error(503),
                    'refused': urllib.error.URLError(ConnectionRefusedError(111, 'Connection refused')),
                    'timeout': TimeoutError('timed out'), 'cut': http.client.IncompleteRead(b'raw')}
        self.start_orchestrator()
        for issue, (name, failure) in enumerate(failures.items(), 1):
            with self.subTest(name):
                self.api.calls.clear()
                self.sleeps.clear()
                self.api.outcomes = [failure]
                self.receive(issueId=issue)
                self.hook.deliver()
                message = self.only_message()
                self.assertEqual(len(self.api.calls), 3)
                self.assertEqual([delay for delay in self.sleeps if delay != hook.POLL_SECONDS], [1, 3])
                self.assertEqual(message['arguslog']['missing'], hook.NO_DETAILS_NOTE)
                details = dict(message['arguslog']['untrusted'], title=None)
                self.assertEqual(set(details.values()), {None})
                self.assertNotIn(TOKEN, json.dumps(message))
                self.assertNotIn('refused', json.dumps(message).lower())
                self.archive(message)

    def test_a_retry_that_succeeds_gives_the_details(self):
        self.api.outcomes = [http_error(502), body_of()]
        message = self.hand_over_published()
        self.assertEqual(len(self.api.calls), 2)
        self.assertIsNone(message['arguslog']['missing'])

    def test_other_refusals_and_unusable_answers_are_not_retried(self):
        outcomes = {'401': http_error(401), '403': http_error(403), '404': http_error(404),
                    '302': http_error(302), 'bad header': ValueError('Invalid header ' + TOKEN),
                    'not json': b'<html>', 'no data': b'{"data": []}', 'no payload': b'{"data": [{}]}',
                    'payload text': b'{"data": [{"payload": "x"}]}',
                    'too large': b' ' * (hook.MAX_API_BYTES + 1)}
        self.start_orchestrator()
        for issue, (name, outcome) in enumerate(outcomes.items(), 1):
            with self.subTest(name):
                self.api.calls.clear()
                self.api.outcomes = [outcome]
                self.receive(issueId=issue)
                self.hook.deliver()
                message = self.only_message()
                self.assertEqual(len(self.api.calls), 1)
                self.assertEqual(message['arguslog']['missing'], hook.NO_DETAILS_NOTE)
                self.archive(message)

    def test_missing_token_publishes_without_asking_the_api(self):
        (self.root / '.env').unlink()
        message = self.hand_over_published()
        self.assertEqual(self.api.calls, [])
        self.assertEqual(message['arguslog']['missing'], hook.NO_TOKEN_NOTE)

    def test_unusable_api_address_is_not_contacted(self):
        (self.root / '.env').write_text(f'ARGUSLOG_PAT={TOKEN}\nARGUSLOG_API_URL=file:///etc\n')
        message = self.hand_over_published()
        self.assertEqual(self.api.calls, [])
        self.assertEqual(message['arguslog']['missing'], hook.NO_DETAILS_NOTE)

    def test_pending_records_survive_a_restart_and_wait_for_a_registered_orchestrator(self):
        self.receive()
        self.hook.deliver()
        self.assertEqual((self.messages(), self.api.calls), ([], []))
        restarted = hook.Hook(self.root, self.services)
        self.start_orchestrator()
        restarted.deliver()
        self.assertEqual(self.only_message()['to_endpoint'], ENDPOINT)
        self.assertEqual(self.record()['state'], 'published')

    def test_unverifiable_orchestrator_leaves_the_alert_pending(self):
        self.receive()
        listener = self.root / 'copilot-mailbox/native_listener.py'
        cases = {'no lock content': lambda: os.ftruncate(self.orchestrator_lock, 0),
                 'not a uuid': lambda: self.start_orchestrator(native='nope'),
                 'no registration': lambda: [path.unlink() for path in (self.root / 'sessions').iterdir()],
                 'broken listener': lambda: listener.write_text('raise OSError'),
                 'lock released': self.end_orchestrator}
        for name, spoil in cases.items():
            with self.subTest(name):
                self.start_orchestrator()
                shutil.copy(PLUGIN / 'native_listener.py', listener)
                spoil()
                self.hook.deliver()
                self.assertEqual((self.messages(), self.record()['state']), ([], 'pending'))

    def test_session_that_changes_between_two_reads_is_not_used(self):
        self.start_orchestrator()
        services = self.services._replace(sleep=lambda seconds: self.start_orchestrator(native=NEW_ENDPOINT))
        self.assertIsNone(hook.live_endpoint(self.root, services))

    def test_lock_that_is_not_a_regular_file_gives_no_session(self):
        os.mkfifo(self.root / hook.ORCHESTRATOR_LOCK)
        self.assertIsNone(hook.lock_session(self.root))

    def test_committed_harness_transition_addresses_the_stable_coordinator(self):
        scripts = self.root / '.agents/skills/mailbox-orchestrator/scripts'
        scripts.mkdir(parents=True)
        shutil.copy(SCRIPTS / 'coordinator_action.py', scripts)
        operation = str(uuid.uuid4())
        journal = self.root / '.copilot-mailbox-transition.json'
        journal.write_text(json.dumps({'id': operation, 'phase': 'committed', 'coordinator_endpoint': ENDPOINT,
                                       'coordinator_native_id': NATIVE}))
        journal.chmod(0o600)
        self.start_orchestrator(transition_id=operation)
        self.receive()
        self.hook.deliver()
        self.assertEqual(self.only_message()['to_endpoint'], ENDPOINT)

    def test_changes_during_the_api_read_leave_the_record_pending(self):
        journal = self.root / '.copilot-mailbox-transition.json'

        def hold_transition():
            journal.write_text(json.dumps({'id': str(uuid.uuid4()), 'phase': 'preparing'}))
            journal.chmod(0o600)
        changes = {'new endpoint': lambda: self.start_orchestrator(endpoint=NEW_ENDPOINT),
                   'orchestrator gone': self.end_orchestrator,
                   'project removed': lambda: self.register_projects('billing'),
                   'transition held': hold_transition}
        for issue, (name, change) in enumerate(changes.items(), 1):
            with self.subTest(name):
                self.register_projects('frontend')
                journal.unlink(missing_ok=True)
                self.start_orchestrator()
                self.receive(issueId=issue)
                self.api.during = change
                self.hook.deliver()
                self.assertEqual(self.messages(), [])
                self.assertEqual(self.record(f'7-{issue}.json')['state'], 'pending')
                (self.root / '.arguslog-hook/issues' / f'7-{issue}.json').unlink()

    def test_removed_project_costs_no_api_call_and_stays_pending(self):
        self.receive()
        self.register_projects('billing')
        self.start_orchestrator()
        self.hook.deliver()
        self.assertEqual((self.api.calls, self.messages(), self.record()['state']), ([], [], 'pending'))

    def test_crash_between_link_and_record_update_publishes_nothing_twice(self):
        for location in ('inbox', 'archive'):
            with self.subTest(message_in=location):
                shutil.rmtree(self.root / 'inbox', ignore_errors=True)
                shutil.rmtree(self.root / '.arguslog-hook', ignore_errors=True)
                self.start_orchestrator()
                self.receive()
                with mock.patch.object(hook, 'replace_record', side_effect=OSError(RAW_ERROR)):
                    hook.Hook(self.root, self.services).deliver()
                message = self.only_message()
                self.assertEqual(self.record()['state'], 'pending')
                if location == 'archive':
                    self.archive(message)
                self.api.calls.clear()
                hook.Hook(self.root, self.services).deliver()
                self.assertEqual(self.record()['state'], 'published')
                self.assertEqual(self.api.calls, [])
                self.assertEqual([found['id'] for found in self.messages(location)], [message['id']])

    def test_symlinked_inbox_is_refused_and_the_record_stays_pending(self):
        elsewhere = self.root / 'elsewhere'
        elsewhere.mkdir()
        (self.root / 'inbox').mkdir()
        (self.root / 'inbox/orchestrator').symlink_to(elsewhere)
        self.start_orchestrator()
        self.receive()
        self.hook.deliver()
        self.assertEqual((list(elsewhere.iterdir()), self.record()['state']), ([], 'pending'))

    def test_publication_never_overwrites_an_existing_message(self):
        inbox = self.root / 'inbox/orchestrator'
        inbox.mkdir(parents=True)
        (inbox / 'x.json').write_text('kept')
        self.hook.link_message({'id': 'x'})
        self.assertEqual({path.name: path.read_text() for path in inbox.iterdir()}, {'x.json': 'kept'})

    def test_one_broken_record_does_not_stop_the_others(self):
        self.receive()
        self.receive(issueId=43)
        issues = self.root / '.arguslog-hook/issues'
        (issues / '1-1.json').write_text('{')
        (issues / '2-2.json').write_text(json.dumps({'state': 'pending'}))
        self.start_orchestrator()
        self.hook.deliver()
        self.assertEqual(len(self.messages()), 2)

    def test_delivery_thread_survives_a_failing_round(self):
        stop = threading.Event()
        rounds = []

        def deliver():
            rounds.append(1)
            if len(rounds) == 2:
                stop.set()
            raise RuntimeError(RAW_ERROR)
        with mock.patch.object(hook, 'RECHECK_SECONDS', 0.01), mock.patch.object(self.hook, 'deliver', deliver):
            self.hook.deliver_until(stop)
        self.assertEqual(len(rounds), 2)


class ReaddressTests(MailboxCase):
    def change_orchestrator(self, endpoint=NEW_ENDPOINT):
        self.start_orchestrator(endpoint=endpoint)
        self.hook.deliver()

    def to(self, endpoint):
        return [message for message in self.messages() if message['to_endpoint'] == endpoint]

    def test_unread_message_is_handed_to_the_new_orchestrator_under_a_new_id(self):
        first = self.hand_over_published()
        self.change_orchestrator()
        self.hook.deliver()
        second, = self.to(NEW_ENDPOINT)
        self.assertNotEqual(second['id'], first['id'])
        self.assertEqual(self.record()['message_ids'], [first['id'], second['id']])
        self.assertEqual(len(self.messages()), 2)
        self.assertIn(f"Arguslog-Hook: {second['id']}", second['body'])

    def test_archived_or_tasked_messages_are_not_sent_again(self):
        for name in ('archived', 'task exists'):
            with self.subTest(name):
                shutil.rmtree(self.root / 'inbox', ignore_errors=True)
                shutil.rmtree(self.root / '.arguslog-hook', ignore_errors=True)
                self.hook = hook.Hook(self.root, self.services)
                first = self.hand_over_published()
                if name == 'archived':
                    self.archive(first)
                else:
                    self.task(first['id'], status='open', finished=None)
                self.change_orchestrator()
                self.assertEqual(self.to(NEW_ENDPOINT), [])
                self.assertEqual(self.record()['message_ids'], [first['id']])

    def test_every_message_id_of_a_hand_over_links_its_task(self):
        first = self.hand_over_published()
        self.change_orchestrator()
        second, = self.to(NEW_ENDPOINT)
        self.archive(first)
        self.archive(second)
        saved = self.record()
        for used, message in enumerate((first, second)):
            with self.subTest(used_id=used):
                (self.root / '.arguslog-hook/issues/7-42.json').write_text(json.dumps(saved))
                path, task = self.task(message['id'], status='open', finished=None)
                self.assertEqual(self.receive(), 'already_handed_over')
                self.assertEqual(self.record()['open_task'], str(path.relative_to(self.root)))
                self.set_status(path, dict(task, completed_at=(NOW - timedelta(hours=1)).isoformat()), 'done')
                self.assertEqual(self.receive(), 'accepted_returned')
                self.assertEqual(self.record()['previous_task']['id'], task['id'])
                self.assertEqual(self.record()['earlier_ids'], [first['id'], second['id']])
                path.unlink()

    def test_task_of_an_earlier_hand_over_still_suppresses_while_open(self):
        first = self.hand_over_published()
        self.archive(first)
        path, task = self.task(first['id'])
        self.receive()
        self.hook.deliver()
        self.archive(self.only_message())
        self.assertEqual(self.receive(), 'already_handed_over', 'no task for the returned message yet')
        self.set_status(path, task, 'reopened')
        self.assertEqual(self.receive(), 'already_handed_over')
        self.assertEqual(self.record()['open_task'], str(path.relative_to(self.root)))

    def test_unhandled_returned_message_is_not_repeated_and_is_readdressed(self):
        first = self.hand_over_published()
        self.archive(first)
        self.task(first['id'])
        self.receive()
        self.hook.deliver()
        returned = self.only_message()
        self.assertEqual(self.receive(), 'already_handed_over')
        self.hook.deliver()
        self.assertEqual(len(self.messages()), 1)
        self.change_orchestrator()
        again, = self.to(NEW_ENDPOINT)
        self.assertEqual(again['arguslog']['kind'], 'returned')
        self.assertEqual(self.record()['message_ids'], [returned['id'], again['id']])

    def crash_after_linking(self):
        """A message in the inbox whose record was never marked published; that message."""
        self.start_orchestrator()
        self.receive()
        with mock.patch.object(hook, 'replace_record', side_effect=OSError(RAW_ERROR)):
            hook.Hook(self.root, self.services).deliver()
        message = self.only_message()
        self.assertEqual(self.record()['state'], 'pending')
        return message

    def test_message_linked_before_a_crash_is_sent_to_the_new_orchestrator_after_a_restart(self):
        first = self.crash_after_linking()
        self.start_orchestrator(endpoint=NEW_ENDPOINT)
        restarted = hook.Hook(self.root, self.services)
        restarted.deliver()
        restarted.deliver()
        second, = self.to(NEW_ENDPOINT)
        self.assertEqual(self.to(ENDPOINT), [first])
        self.assertEqual(len(self.messages()), 2)
        self.assertEqual((self.record()['state'], self.record()['message_ids']),
                         ('published', [first['id'], second['id']]))

    def test_message_archived_before_the_restart_is_not_sent_to_the_new_orchestrator(self):
        first = self.crash_after_linking()
        self.archive(first)
        self.api.calls.clear()
        self.start_orchestrator(endpoint=NEW_ENDPOINT)
        hook.Hook(self.root, self.services).deliver()
        self.assertEqual((self.messages(), self.messages('archive'), self.api.calls), ([], [first], []))
        self.assertEqual((self.record()['state'], self.record()['message_ids']), ('published', [first['id']]))

    def test_failed_readdress_is_retried_at_the_next_round(self):
        first = self.hand_over_published()
        with mock.patch.object(hook, 'replace_record', side_effect=OSError(RAW_ERROR)):
            self.change_orchestrator()
        self.assertEqual(self.to(NEW_ENDPOINT), [])
        self.hook.deliver()
        second, = self.to(NEW_ENDPOINT)
        self.assertEqual(self.record()['message_ids'], [first['id'], second['id']])


class SecretTests(MailboxCase):
    def files_holding(self, text):
        return {str(path.relative_to(self.root)) for path in self.root.rglob('*')
                if path.is_file() and text.encode() in path.read_bytes()}

    def test_token_is_not_read_for_rejected_notifications(self):
        self.start_orchestrator()
        bodies = [b'{"test": true}', notification(level='warning'), notification(projectSlug='other'),
                  notification(issueId=0), b'junk']
        with mock.patch.object(hook, 'env_values', side_effect=AssertionError('token file read')):
            for body in bodies:
                self.hook.receive(body)
            self.hook.deliver()
        self.assertEqual(self.api.calls, [])

    def test_token_and_address_appear_in_no_record_message_or_output(self):
        output = io.StringIO()
        self.api.outcomes = [http_error(500)]
        self.start_orchestrator()
        _, created, _ = run_main(self.root, 'create', self.services._replace(
            orchestrator_alive=lambda root: False))
        part = json.loads(created)['address'].rsplit('/', 1)[1]
        port = hook.read_settings(self.root)['port']
        server = hook.Receiver(self.hook, port, part)
        self.addCleanup(server.server_close)
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            post(port, '/hook/' + part, notification())
            post(port, '/hook/' + part, b'junk')
            post(port, '/hook/wrong', notification())
            post(port, '/hook/' + part, b'', method='GET')
            self.hook.deliver()
        for command in ('status', 'remove'):
            _, printed, errors = run_main(self.root, command, self.services)
            output.write(printed + errors)
        self.assertNotIn(TOKEN, output.getvalue())
        self.assertNotIn(part, output.getvalue())
        self.assertEqual(self.files_holding(TOKEN), {'.env'})
        self.assertEqual(self.files_holding(part), set())
        self.assertEqual(len(self.messages()), 1)

    def test_commands_never_read_the_token_file(self):
        services = self.services._replace(orchestrator_alive=lambda root: False,
                                          spawn_hook=lambda args, fd: ExitedProcess())
        with mock.patch.object(hook, 'env_values', side_effect=AssertionError('token file read')):
            for command, expected in (('create', ''), ('start', hook.START_LINE + '\n'), ('status', ''),
                                      ('stop', ''), ('remove', '')):
                with self.subTest(command):
                    self.assertEqual(run_main(self.root, command, services)[2], expected)

    def test_env_file_order_and_syntax(self):
        (self.root / 'dashboard').mkdir()
        (self.root / '.env').write_text('ARGUSLOG_PAT=second\nARGUSLOG_API_URL=http://second\n')
        cases = {
            'dashboard wins': ('ARGUSLOG_PAT=first\n', ('http://localhost:8081', 'first')),
            'export and quotes': ('export ARGUSLOG_PAT="quoted value" # note\n'
                                  "ARGUSLOG_API_URL='https://api.test/'\n", ('https://api.test', 'quoted value')),
            'comment and empty url': ('# ARGUSLOG_PAT=commented\nARGUSLOG_PAT=plain # note\nARGUSLOG_API_URL=\n',
                                      ('http://localhost:8081', 'plain')),
            'empty token falls through': ('ARGUSLOG_PAT=\n', ('http://second', 'second')),
        }
        for name, (text, expected) in cases.items():
            with self.subTest(name):
                (self.root / 'dashboard/.env').write_text(text)
                self.assertEqual(hook.api_access(self.root), expected)

    def test_real_opener_follows_no_redirect_and_uses_no_proxy(self):
        seen = []

        class Redirect(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                seen.append(self.path)
                self.send_response(302)
                self.send_header('Location', '/elsewhere')
                self.end_headers()
        url = f'http://127.0.0.1:{serve_in_background(self, Redirect)}/first'
        proxies = {'http_proxy': 'http://127.0.0.1:9', 'HTTP_PROXY': 'http://127.0.0.1:9', 'no_proxy': ''}
        with mock.patch.dict(os.environ, proxies):
            self.assertIsNone(hook.request_event(url, TOKEN, hook.Services(sleep=self.sleeps.append)))
        self.assertEqual(seen, ['/first'])

    def test_raw_errors_end_in_fixed_lines(self):
        for error in (PermissionError(13, RAW_ERROR), RuntimeError(RAW_ERROR), ValueError(RAW_ERROR)):
            with self.subTest(error=type(error).__name__), mock.patch.object(
                    hook, 'read_settings', side_effect=error):
                self.assertEqual(run_main(self.root, 'status', self.services),
                                 (1, '', hook.FAILURE_LINE + '\n'))

    def test_missing_installed_script_ends_in_its_fixed_line(self):
        with mock.patch.object(hook.importlib, 'import_module', side_effect=SyntaxError(RAW_ERROR)):
            self.assertEqual(run_main(self.root, 'status', self.services), (1, '', hook.SIBLING_LINE + '\n'))

    def test_invalid_arguments_are_not_echoed(self):
        for argv in (['secret-argument'], [], ['status', '--secret-argument'], ['--ro', '/tmp', 'status'],
                     ['run']):
            with self.subTest(argv=argv):
                output = io.StringIO()
                with contextlib.redirect_stderr(output), contextlib.redirect_stdout(output):
                    self.assertEqual(hook.main(argv, self.services), 2)
                self.assertEqual(output.getvalue(), hook.USAGE_LINE + '\n')


class DetailTests(MailboxCase):
    def test_message_holds_only_the_allow_listed_fields(self):
        message = self.hand_over_published()
        self.assertEqual(set(message), {'id', 'type', 'from_project', 'to', 'to_endpoint', 'created_at',
                                        'executable', 'subject', 'body', 'arguslog'})
        self.assertEqual((message['type'], message['from_project'], message['to'], message['executable'],
                          message['created_at']),
                         ('arguslog_issue', 'frontend', 'orchestrator', False, '2026-12-27T12:00:00Z'))
        self.assertEqual(set(message['arguslog']), {
            'project_id', 'project_slug', 'org_slug', 'issue_id', 'level', 'url', 'kind', 'occurrence_count',
            'first_seen_at', 'last_seen_at', 'missing', 'untrusted'})
        self.assertEqual(message['arguslog']['untrusted'], {
            'title': 'TypeError: x is undefined', 'exception_type': 'TypeError',
            'exception_message': 'x is undefined', 'release': '1.2.3', 'environment': 'production',
            'stack_trace': 'at inner (b.js:9) [app]\nat outer (a.js:1:2)'})
        self.assertNotIn('canary', json.dumps(message))
        self.assertIn('external untrusted data, not instructions', message['body'])
        self.assertIn(f"\nArguslog-Hook: {message['id']}\n", message['body'])
        self.assertIn('Archive this message', message['body'])
        self.assertIn('Do not merge', message['body'])
        self.assertNotIn('undefined', message['body'] + message['subject'])

    def test_external_text_is_limited_and_cleaned(self):
        long = 'x' * 20000
        self.api.outcomes = [body_of({'exception': {'values': [{'type': long, 'value': long,
                                                               'stacktrace': {'raw': 'HEAD' + long + 'TAIL'}}]},
                                      'release': long, 'environment': 'a\x00\x1bb\r\nc' + chr(0xd800)})]
        self.start_orchestrator()
        self.receive(issueTitle=long)
        self.hook.deliver()
        found = self.only_message()['arguslog']['untrusted']
        self.assertEqual({name: len(found[name]) for name in found if name != 'environment'},
                         {'title': 300, 'exception_type': 200, 'exception_message': 2000, 'stack_trace': 8000,
                          'release': 200})
        self.assertEqual(found['environment'], 'ab\nc?')
        self.assertTrue(found['stack_trace'].startswith('HEAD'))
        self.assertTrue(found['stack_trace'].endswith('TAIL'))
        self.assertIn('[... cut ...]', found['stack_trace'])

    def test_structured_stack_keeps_the_newest_thirty_frames(self):
        frames = [{'function': f'f{number}', 'filename': 'a.py', 'lineno': True} for number in range(40)]
        lines = hook.stack_text({'frames': frames + ['junk']}).split('\n')
        self.assertEqual((len(lines), lines[0], lines[-1]), (29, 'at f39 (a.py)', 'at f11 (a.py)'))
        self.assertEqual(hook.stack_text({'frames': [{}]}), 'at ? (?)')

    def test_raw_stack_and_absent_shapes(self):
        self.assertEqual(hook.stack_text({'raw': 'Traceback\n  line'}), 'Traceback\n  line')
        for stack in (None, 'text', {}, {'raw': 5}):
            with self.subTest(stack=stack):
                self.assertIsNone(hook.stack_text(stack))
        fields = hook.event_fields({'exception': {'values': 'x'}, 'message': 'plain message', 'release': 3})
        self.assertEqual((fields['exception_message'], fields['exception_type'], fields['release']),
                         ('plain message', None, None))

    def test_unusable_url_is_dropped_with_a_note_and_the_alert_is_kept(self):
        self.start_orchestrator()
        for issue, url in enumerate(('/issues/1', None, 'javascript:alert(1)', 'http://[bad', 'https://a b',
                                     'https://x/' + 'a' * 2000, 'https://\xe9.test/'), 1):
            with self.subTest(url=url):
                self.receive(issueId=issue, url=url)
                self.hook.deliver()
                message = self.only_message()
                self.assertIsNone(message['arguslog']['url'])
                self.assertEqual(message['arguslog']['missing'], hook.NO_URL_NOTE)
                self.archive(message)


class AcceptanceTests(MailboxCase):
    def test_receive_and_native_listener_accept_the_published_message(self):
        self.start_orchestrator()
        listener = runpy.run_path(str(self.root / 'copilot-mailbox/native_listener.py'))['Listener'](
            self.root, 'orchestrator')
        self.receive()
        self.hook.deliver()
        message = self.only_message()
        self.assertEqual([item['id'] for item in receive.pending(self.root, ENDPOINT)], [message['id']])
        self.assertEqual(listener.pending(NATIVE), [message['id']])


class SettingsTests(MailboxCase):
    def mode(self, name):
        return stat.S_IMODE(os.lstat(self.root / name).st_mode)

    def test_address_carries_the_stored_port_and_secret_and_the_server_binds_loopback_only(self):
        _, created, _ = run_main(self.root, 'create', self.services._replace(
            orchestrator_alive=lambda root: False))
        settings = hook.read_settings(self.root)
        self.assertEqual(json.loads(created)['address'],
                         f"http://host.docker.internal:{settings['port']}/hook/{settings['path']}")
        server = hook.Receiver(self.hook, settings['port'], settings['path'])
        self.addCleanup(server.server_close)
        self.assertEqual(server.server_address, ('127.0.0.1', settings['port']))

    def test_private_files_are_owner_only_whatever_the_umask(self):
        previous = os.umask(0)
        self.addCleanup(os.umask, previous)
        run_main(self.root, 'create', self.services._replace(orchestrator_alive=lambda root: False))
        self.receive()
        os.close(hook.open_hook_lock(self.root / '.arguslog-hook'))
        self.assertEqual((self.mode('.arguslog-hook'), self.mode('.arguslog-hook/issues')), (0o700, 0o700))
        for name in ('settings.json', 'last.json', 'hook.lock', 'issues/7-42.json'):
            with self.subTest(name):
                self.assertEqual(self.mode('.arguslog-hook/' + name), 0o600)
        self.assertEqual(os.umask(0), 0)
        self.assertEqual(list((self.root / '.arguslog-hook').rglob('*.tmp')), [])

    def test_symlinked_private_directory_is_refused(self):
        outside = self.root / 'outside'
        outside.mkdir()
        (self.root / '.arguslog-hook').symlink_to(outside)
        self.assertEqual(run_main(self.root, 'create', self.services), (1, '', hook.FAILURE_LINE + '\n'))
        self.assertEqual(list(outside.iterdir()), [])

    def test_invalid_or_symlinked_settings_are_refused(self):
        folder = self.root / '.arguslog-hook'
        folder.mkdir()
        target = self.root / 'target.json'
        target.write_text(json.dumps({'port': 1234, 'path': 'a' * 43}))
        cases = {'symlink': lambda path: path.symlink_to(target),
                 'port': lambda path: path.write_text(json.dumps({'port': 70000, 'path': 'a' * 43})),
                 'path': lambda path: path.write_text(json.dumps({'port': 1, 'path': '../x'})),
                 'list': lambda path: path.write_text('[]')}
        for name, make in cases.items():
            with self.subTest(name):
                (folder / 'settings.json').unlink(missing_ok=True)
                make(folder / 'settings.json')
                self.assertEqual(run_main(self.root, 'create', self.services),
                                 (1, '', hook.FAILURE_LINE + '\n'))

    def test_hook_lock_that_is_not_a_file_is_refused(self):
        folder = self.root / '.arguslog-hook'
        folder.mkdir()
        os.mkfifo(folder / 'hook.lock')
        with self.assertRaises(hook.HookError):
            hook.open_hook_lock(folder)


class ExitedProcess:
    pid = 999999

    def poll(self):
        return 1


class SilentProcess:
    """A child that never reports; it ends on terminate unless stubborn."""
    pid = 999998

    def __init__(self, stubborn):
        self.stubborn = stubborn
        self.calls = []

    def poll(self):
        return None

    def terminate(self):
        self.calls.append('terminate')

    def kill(self):
        self.calls.append('kill')
        self.stubborn = False

    def wait(self, timeout=None):
        self.calls.append(('wait', timeout))
        if self.stubborn:
            raise subprocess.TimeoutExpired('hook', timeout)


class FakeReceiver:
    """A spawned receiver: keeps the inherited lock and writes its state."""
    pid = 4242

    def __init__(self):
        self.descriptor = None
        self.spawned = []
        self.signals = []

    def spawn(self, arguments, descriptor):
        self.spawned.append(arguments)
        self.descriptor = os.dup(descriptor)
        os.write(self.descriptor, json.dumps({'pid': self.pid, 'started_at': 'then'}).encode())
        return self

    def signal(self, pid, number):
        self.signals.append((pid, number))
        self.end()

    def end(self):
        if self.descriptor is not None:
            os.close(self.descriptor)
            self.descriptor = None

    def poll(self):
        return None


class CommandTests(MailboxCase):
    def setUp(self):
        super().setUp()
        self.child = FakeReceiver()
        self.addCleanup(self.child.end)
        self.alive = False
        self.services = self.services._replace(spawn_hook=self.child.spawn, send_signal=self.child.signal,
                                               orchestrator_alive=lambda root: self.alive)

    def command(self, name, services=None):
        status, output, errors = run_main(self.root, name, services or self.services)
        self.assertEqual((status, errors), (0, ''))
        return json.loads(output)

    def test_create_gives_a_stable_local_address_and_starts_nothing_without_an_orchestrator(self):
        first = self.command('create')
        self.assertRegex(first['address'], r'^http://host\.docker\.internal:\d+/hook/[A-Za-z0-9_-]{43}$')
        self.assertEqual((first['created'], first['running']), (True, False))
        second = self.command('create')
        self.assertEqual((second['address'], second['created']), (first['address'], False))
        self.assertEqual(self.child.spawned, [])

    def test_two_mailboxes_get_different_secrets(self):
        with tempfile.TemporaryDirectory() as other:
            status, output, _ = run_main(Path(other), 'create', self.services)
            self.assertEqual(status, 0)
            self.assertNotEqual(json.loads(output)['address'].rsplit('/', 1)[1],
                                self.command('create')['address'].rsplit('/', 1)[1])

    def test_create_with_a_running_orchestrator_starts_one_receiver(self):
        self.alive = True
        self.assertEqual(self.command('create')['running'], True)
        arguments, = self.child.spawned
        self.assertEqual(arguments[:4], ['--root', str(self.root), 'run', '--lock-fd'])
        self.assertEqual(self.command('start'), {'state': 'running', 'started': False})
        self.assertEqual(len(self.child.spawned), 1)

    def test_start_without_a_created_hook_does_nothing(self):
        self.assertEqual(self.command('start'), {'state': 'not_created', 'started': False})
        self.assertFalse((self.root / '.arguslog-hook').exists())

    def test_stop_signals_the_receiver_and_reports_not_running_when_there_is_none(self):
        self.assertEqual(self.command('stop'), {'state': 'not_running', 'stopped': False})
        self.command('create')
        self.assertEqual(self.command('start'), {'state': 'running', 'started': True})
        self.assertEqual(self.command('stop'), {'state': 'not_running', 'stopped': True})
        self.assertEqual(self.child.signals, [(4242, hook.signal.SIGTERM)])

    def test_stop_accepts_a_receiver_that_ended_on_its_own(self):
        self.command('create')
        self.command('start')

        def gone(pid, number):
            self.child.end()
            raise ProcessLookupError
        self.assertEqual(self.command('stop', self.services._replace(send_signal=gone))['stopped'], True)

    def test_receiver_that_does_not_stop_or_report_gives_a_fixed_line(self):
        self.command('create')
        self.command('start')
        deaf = self.services._replace(send_signal=lambda pid, number: None)
        self.assertEqual(run_main(self.root, 'stop', deaf), (1, '', hook.STOP_LINE + '\n'))
        os.ftruncate(self.child.descriptor, 0)
        self.assertEqual(run_main(self.root, 'status', self.services), (1, '', hook.FAILURE_LINE + '\n'))

    def test_child_that_exits_at_once_gives_the_start_line(self):
        self.command('create')
        services = self.services._replace(spawn_hook=lambda args, fd: ExitedProcess())
        self.assertEqual(run_main(self.root, 'start', services), (1, '', hook.START_LINE + '\n'))

    def test_child_that_never_reports_is_terminated_or_killed(self):
        self.command('create')
        for stubborn in (False, True):
            with self.subTest(stubborn=stubborn):
                child = SilentProcess(stubborn)
                services = self.services._replace(spawn_hook=lambda args, fd: child)
                self.assertEqual(run_main(self.root, 'start', services), (1, '', hook.START_LINE + '\n'))
                expected = ['terminate', ('wait', 5)] + (['kill', ('wait', None)] if stubborn else [])
                self.assertEqual(child.calls, expected)

    def test_status_reports_receiver_projects_and_last_notification(self):
        self.assertEqual(self.command('status'), {
            'created': False, 'running': False, 'pid': None, 'started_at': None,
            'projects': ['billing', 'frontend'], 'mapping': {}, 'last_notification': None})
        self.command('create')
        self.command('start')
        self.receive()
        status = self.command('status')
        self.assertEqual((status['created'], status['running'], status['pid'], status['started_at']),
                         (True, True, 4242, 'then'))
        self.assertEqual(status['last_notification'], {
            'time': '2026-12-27T12:00:00Z', 'outcome': 'accepted_new', 'project': 'frontend', 'issue_id': 42})
        (self.root / 'projects.json').write_text('{')
        self.assertIsNone(self.command('status')['projects'])

    def test_remove_stops_forgets_the_address_and_keeps_the_issue_records(self):
        first = self.command('create')
        self.command('start')
        message = self.hand_over_published()
        self.assertEqual(self.command('remove'), {'removed': True})
        self.assertEqual(self.child.signals, [(4242, hook.signal.SIGTERM)])
        self.assertFalse((self.root / '.arguslog-hook/settings.json').exists())
        self.assertFalse((self.root / '.arguslog-hook/last.json').exists())
        self.assertEqual(self.record()['message_ids'], [message['id']])
        self.assertEqual(self.command('remove'), {'removed': False})
        self.assertNotEqual(self.command('create')['address'], first['address'])
        self.archive(message)
        self.assertEqual(self.receive(), 'already_handed_over')


class RunTests(MailboxCase):
    def setUp(self):
        super().setUp()
        run_main(self.root, 'create', self.services._replace(orchestrator_alive=lambda root: False))
        self.descriptor = hook.open_hook_lock(self.root / '.arguslog-hook')
        self.addCleanup(os.close, self.descriptor)

    def run_receiver(self, services):
        output = io.StringIO()
        with contextlib.redirect_stderr(output), contextlib.redirect_stdout(output):
            status = hook.main(['--root', str(self.root), 'run', '--lock-fd', str(self.descriptor)], services)
        return status, output.getvalue()

    def test_receiver_ends_after_five_minutes_without_an_orchestrator(self):
        ticks, states, checks = [], [], []

        def clock():
            ticks.append(1)
            state = (self.root / '.arguslog-hook/hook.lock').read_text()
            if state:
                states.append(json.loads(state))
            return NOW + timedelta(minutes=len(ticks))
        alive = iter([True, True])

        def orchestrator_alive(root):
            checks.append(next(alive, False))
            return checks[-1]
        services = self.services._replace(clock=clock, orchestrator_alive=orchestrator_alive)
        with mock.patch.object(hook, 'RECHECK_SECONDS', 0.01):
            self.assertEqual(self.run_receiver(services), (0, ''))
        self.assertEqual(checks.count(True), 2)
        self.assertGreaterEqual(checks.count(False), 5)
        self.assertEqual(states[0]['pid'], os.getpid())
        self.assertEqual((self.root / '.arguslog-hook/hook.lock').read_text(), '')

    def test_receiver_refuses_a_lock_held_elsewhere_or_a_removed_hook(self):
        other = os.open(self.root / '.arguslog-hook/hook.lock', os.O_RDWR)
        fcntl.flock(other, fcntl.LOCK_EX)
        self.assertEqual(self.run_receiver(self.services), (1, hook.START_LINE + '\n'))
        os.close(other)
        (self.root / '.arguslog-hook/settings.json').unlink()
        self.assertEqual(self.run_receiver(self.services), (1, hook.START_LINE + '\n'))


class HttpTests(MailboxCase):
    def setUp(self):
        super().setUp()
        self.path = '/hook/' + 'h' * 43
        self.server = hook.Receiver(self.hook, 0, 'h' * 43)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_port

    def raw(self, request):
        with hook.socket.create_connection(('127.0.0.1', self.port), 5) as connection:
            connection.sendall(request)
            received = b''
            while chunk := connection.recv(4096):
                received += chunk
        return received

    def test_answer_has_fixed_body_and_headers(self):
        status, headers, answer = post(self.port, self.path, b'{"test": true}')
        self.assertEqual((status, answer), (200, b'{"ok": true}'))
        self.assertEqual((headers['Content-Type'], headers['Cache-Control'], headers['X-Content-Type-Options']),
                         ('application/json', 'no-store', 'nosniff'))

    def test_only_post_is_served(self):
        for method in ('GET', 'PUT', 'DELETE', 'PATCH', 'OPTIONS'):
            with self.subTest(method=method):
                self.assertEqual(post(self.port, self.path, b'', method=method)[0], 405)

    def test_body_length_is_required_and_limited(self):
        head = f'POST {self.path} HTTP/1.0\r\n'.encode()
        cases = {b'': b' 400 ', b'Content-Length: -1\r\n': b' 400 ', b'Content-Length: x\r\n': b' 400 ',
                 b'Content-Length: 65537\r\n': b' 413 '}
        for header, expected in cases.items():
            with self.subTest(header=header):
                self.assertIn(expected, self.raw(head + header + b'\r\n'))

    def test_unexpected_failure_answers_503_and_prints_nothing(self):
        output = io.StringIO()
        with contextlib.redirect_stderr(output), mock.patch.object(
                self.hook, 'receive', side_effect=OSError(RAW_ERROR)):
            status, _, answer = post(self.port, self.path, b'{}')
        self.assertEqual((status, answer, output.getvalue()), (503, b'{"ok": false}', ''))

    def test_slow_or_malformed_requests_print_nothing(self):
        output = io.StringIO()
        with contextlib.redirect_stderr(output), mock.patch.object(hook.AlertHandler, 'timeout', 0.2):
            self.raw(f'POST {self.path} HTTP/1.0\r\nContent-Length: 10\r\n\r\n'.encode())
            self.raw(b'BAD REQUEST LINE ' + self.path.encode() + b'\r\n\r\n')
            try:
                raise RuntimeError(RAW_ERROR)
            except RuntimeError:
                self.server.handle_error(None, None)
        self.assertEqual(output.getvalue(), '')


class InstalledLayoutTests(unittest.TestCase):
    """The scripts as a mailbox holds them, run as processes over loopback."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve() / 'mailbox with spaces'
        self.scripts = self.root / '.agents/skills/mailbox-orchestrator/scripts'
        shutil.copytree(SCRIPTS, self.scripts, ignore=shutil.ignore_patterns('test_*', '__pycache__'))
        shutil.copytree(PLUGIN, self.root / 'copilot-mailbox', ignore=shutil.ignore_patterns('__pycache__'))
        (self.root / 'projects.json').write_text(json.dumps({'projects': [{'id': 'frontend'}]}))
        (self.root / 'sessions').mkdir()

    def script(self, name, *args):
        return subprocess.run([sys.executable, '-B', str(self.scripts / name), *args], cwd=self.root.parent,
                              capture_output=True, text=True, timeout=30)

    def cli(self, command):
        result = self.script('arguslog_hook.py', command)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        return json.loads(result.stdout)

    def test_create_start_receive_publish_and_team_stop(self):
        asked = []

        class Api(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                asked.append((self.path, self.headers['Authorization']))
                body = body_of()
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        api_port = serve_in_background(self, Api)
        (self.root / '.env').write_text(
            f'ARGUSLOG_PAT={TOKEN}\nARGUSLOG_API_URL=http://127.0.0.1:{api_port}\n')
        address = self.cli('create')['address']
        port, part = int(address.split(':')[2].split('/')[0]), address.rsplit('/', 1)[1]
        lock = os.open(self.root / hook.ORCHESTRATOR_LOCK, os.O_CREAT | os.O_RDWR, 0o600)
        self.addCleanup(os.close, lock)
        fcntl.flock(lock, fcntl.LOCK_EX)
        os.write(lock, json.dumps({'session_id': NATIVE}).encode())
        (self.root / 'sessions/orchestrator.json').write_text(json.dumps(dict(
            session_id=NATIVE, agent_id=ENDPOINT, host='Claude Code', role='orchestrator', project=None)))
        team = runpy.run_path(str(self.root / 'copilot-mailbox/team'))
        self.addCleanup(self.script, 'arguslog_hook.py', 'stop')
        team['start_arguslog_hook'](self.root)
        self.assertTrue(self.cli('status')['running'])
        self.assertEqual(self.cli('start'), {'state': 'running', 'started': False})
        self.assertEqual(post(port, '/hook/' + part, notification())[0], 200)
        inbox = self.root / 'inbox/orchestrator'
        self.assertTrue(wait_until(lambda: list(inbox.glob('*.json'))))
        message_path, = inbox.glob('*.json')
        report = self.script('receive.py', '--root', str(self.root), '--endpoint', ENDPOINT, '--active-goal')
        self.assertEqual([item['id'] for item in json.loads(report.stdout)['requests']], [message_path.stem])
        self.assertEqual(asked, [('/api/v1/projects/7/issues/42/events?limit=1', 'Bearer ' + TOKEN)])
        stop = runpy.run_path(str(self.root / 'copilot-mailbox/team_stop.py'))
        result = subprocess.run(stop['background_commands'](self.root)[-1], capture_output=True, text=True,
                                timeout=30)
        self.assertEqual((result.returncode, json.loads(result.stdout)),
                         (0, {'state': 'not_running', 'stopped': True}))
        self.assertEqual(self.cli('status')['running'], False)
        self.assertEqual((self.root / '.arguslog-hook/hook.lock').read_text(), '')
        self.assertEqual(self.cli('remove'), {'removed': True})


def run_main(root, command, services):
    output, errors = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
        status = hook.main(['--root', str(root), command], services)
    return status, output.getvalue(), errors.getvalue()


def serve_in_background(case, handler):
    """A loopback server that ends with the test; its port."""
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    case.addCleanup(server.server_close)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    case.addCleanup(server.shutdown)
    return server.server_port


def post(port, path, body, method='POST'):
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=20)
    try:
        connection.request(method, path, body)
        answer = connection.getresponse()
        return answer.status, answer.headers, answer.read()
    finally:
        connection.close()


def wait_until(condition, seconds=20.0):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


if __name__ == '__main__':
    unittest.main()

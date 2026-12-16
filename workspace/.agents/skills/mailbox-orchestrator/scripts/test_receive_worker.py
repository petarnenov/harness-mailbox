"""Regression tests for the worker inbox fallback used during a transfer."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

import receive_worker


class ReceiveWorkerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.endpoint = str(uuid.uuid4())
        self.put('projects.json', {'projects': [{'id': 'project'}]})
        self.registration = {'role': 'worker', 'project': 'project', 'session_id': self.endpoint}
        self.put('sessions/project-worker.json', self.registration)

    def put(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        return path

    def request(self, endpoint=None, **extra):
        name = str(uuid.uuid4())
        relative = f'inbox/project/{name}.json'
        self.put(relative, {
            'id': name, 'type': 'execution_request', 'intended_endpoint': endpoint or self.endpoint,
            **extra,
        })
        return relative

    def cli(self, wait='0', *options):
        output, error = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            result = receive_worker.main(['--root', str(self.root), '--project', 'project',
                                          '--session', self.endpoint, '--wait', wait, *options])
        return result, output.getvalue(), error.getvalue()

    def test_idle_worker_notified_of_later_exact_dispatch_without_a_wake(self):
        self.request(str(uuid.uuid4()))
        self.request(to_endpoint=str(uuid.uuid4()))
        archived = self.request()
        archived_id = Path(archived).stem
        self.put(f'archive/project/{archived_id}.json', {'id': archived_id})
        seen = Path(self.request()).stem
        delivered = []

        def receive_new_dispatch(_delay):
            grant = str(uuid.uuid4())
            relative = f'inbox/project/{grant}.json'
            self.put(relative, {
                'id': grant, 'type': 'test_slot_grant', 'to_project': 'project',
                'to_session_id': self.endpoint, 'in_reply_to': str(uuid.uuid4()),
            })
            delivered.append(relative)

        with patch.object(receive_worker.time, 'sleep', side_effect=receive_new_dispatch) as sleep:
            status, output, error = self.cli('60', '--seen', seen)
        self.assertEqual((status, error), (0, ''))
        self.assertEqual(json.loads(output), {'pending': delivered})
        self.assertEqual(len(delivered), 1)
        sleep.assert_called_once_with(2)

    def test_duplicate_worker_binding_is_refused_with_fixed_error(self):
        self.put('sessions/project-duplicate.json', self.registration)
        self.request()
        self.assertEqual(self.cli(), (1, '', 'receive_worker: could not read the registered worker inbox\n'))

    def test_wait_stops_on_deadline_with_only_seen_messages(self):
        seen = Path(self.request()).stem
        with patch.object(receive_worker.time, 'monotonic', side_effect=[100, 100, 101]), \
                patch.object(receive_worker.time, 'sleep') as sleep:
            status, output, error = self.cli('1', '--seen', seen)
        self.assertEqual((status, error), (0, ''))
        self.assertEqual(json.loads(output), {'pending': []})
        sleep.assert_called_once_with(1)

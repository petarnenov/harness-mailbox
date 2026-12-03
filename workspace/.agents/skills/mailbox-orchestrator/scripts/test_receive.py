import argparse
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import receive

ORCHESTRATOR = '00000000-0000-4000-8000-000000000011'
INCIDENT = '00000000-0000-4000-8000-000000000091'
OTHER_INCIDENT = '00000000-0000-4000-8000-000000000092'
REQUEST = '00000000-0000-4000-8000-000000000041'
RAW_TEXT = "Permission denied: '/private/data/token-from-failed-read'"


class IncidentFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def put(self, name, record):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding='utf-8')
        return path

    def opened(self, incident_id=INCIDENT, **fields):
        record = {'id': incident_id, 'type': 'incident_opened', 'detector': 'gate_request_waiting',
                  'subject': 'task/request', 'first_seen': '2026-11-29T20:00:00Z', **fields}
        record = {key: value for key, value in record.items() if value is not ...}
        return self.put(f'incidents/{incident_id}/opened.json', record)

    def expected(self, incident_id=INCIDENT):
        return {'id': incident_id, 'path': f'incidents/{incident_id}/opened.json',
                'detector': 'gate_request_waiting', 'subject': 'task/request',
                'first_seen': '2026-11-29T20:00:00Z', 'step': 'review_incident'}

    def inbox_request(self):
        self.put('projects.json', {'projects': [{'id': 'sample'}]})
        return self.put(f'inbox/orchestrator/{REQUEST}.json', {
            'id': REQUEST, 'type': 'g1_request', 'created_at': '2026-11-29T20:41:50Z',
            'from_project': 'sample', 'to': 'orchestrator'})

    def run_receive(self, active_goal):
        args = argparse.Namespace(root=self.root, active_goal=active_goal, endpoint=ORCHESTRATOR,
                                  wait=0, wake_confirmed=False)
        return receive.receive(args)


class OpenIncidentTests(IncidentFixture):
    def test_valid_open_incident_is_listed_with_exact_shape(self):
        self.opened()
        self.assertEqual([self.expected()], receive.open_incidents(self.root))

    def test_incidents_are_listed_in_name_order(self):
        self.opened(OTHER_INCIDENT)
        self.opened(INCIDENT)
        self.assertEqual([INCIDENT, OTHER_INCIDENT], [item['id'] for item in receive.open_incidents(self.root)])

    def test_resolved_incident_is_skipped(self):
        self.opened()
        self.put(f'incidents/{INCIDENT}/resolved.json', {'id': INCIDENT, 'type': 'incident_resolved'})
        self.assertEqual([], receive.open_incidents(self.root))

    def test_dangling_resolved_symlink_still_counts_as_resolved(self):
        self.opened()
        (self.root / f'incidents/{INCIDENT}/resolved.json').symlink_to(self.root / 'missing.json')
        self.assertEqual([], receive.open_incidents(self.root))

    def test_record_that_is_not_a_valid_opened_incident_is_skipped(self):
        cases = {
            'wrong type': dict(type='incident_resolved'),
            'id mismatch': dict(id=OTHER_INCIDENT),
            'missing detector': dict(detector=...),
            'missing subject': dict(subject=...),
            'missing first_seen': dict(first_seen=...),
            'non-string detector': dict(detector=7),
            'null subject': dict(subject=None),
        }
        for label, fields in cases.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as directory:
                self.root = Path(directory).resolve()
                self.opened(**fields)
                self.assertEqual([], receive.open_incidents(self.root))

    def test_opened_json_that_is_not_an_object_is_skipped(self):
        for text in ('[]', '"text"', 'not json', ''):
            with self.subTest(text), tempfile.TemporaryDirectory() as directory:
                self.root = Path(directory).resolve()
                path = self.root / f'incidents/{INCIDENT}/opened.json'
                path.parent.mkdir(parents=True)
                path.write_text(text, encoding='utf-8')
                self.assertEqual([], receive.open_incidents(self.root))

    def test_directory_with_a_non_uuid_name_is_skipped(self):
        for name in ('not-a-uuid', 'AAAAAAAA-BBBB-4CCC-8DDD-EEEEEEEEEEEE', INCIDENT + '-x'):
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                self.root = Path(directory).resolve()
                self.opened(name)
                self.assertEqual([], receive.open_incidents(self.root))

    def test_symlinked_incident_directory_is_skipped(self):
        real = self.root / 'elsewhere'
        real.mkdir()
        (real / 'opened.json').write_text(json.dumps({
            'id': INCIDENT, 'type': 'incident_opened', 'detector': 'd', 'subject': 's',
            'first_seen': '2026-11-29T20:00:00Z'}), encoding='utf-8')
        (self.root / 'incidents').mkdir()
        (self.root / 'incidents' / INCIDENT).symlink_to(real, target_is_directory=True)
        self.assertEqual([], receive.open_incidents(self.root))

    def test_symlinked_opened_json_is_skipped(self):
        target = self.put('elsewhere.json', {
            'id': INCIDENT, 'type': 'incident_opened', 'detector': 'd', 'subject': 's',
            'first_seen': '2026-11-29T20:00:00Z'})
        folder = self.root / 'incidents' / INCIDENT
        folder.mkdir(parents=True)
        (folder / 'opened.json').symlink_to(target)
        self.assertEqual([], receive.open_incidents(self.root))

    def test_missing_opened_json_is_skipped(self):
        (self.root / 'incidents' / INCIDENT).mkdir(parents=True)
        self.assertEqual([], receive.open_incidents(self.root))

    def test_plain_file_named_like_an_incident_is_skipped(self):
        self.put(f'incidents/{INCIDENT}', {'id': INCIDENT})
        self.assertEqual([], receive.open_incidents(self.root))

    def test_absent_incidents_folder_yields_none(self):
        self.assertEqual([], receive.open_incidents(self.root))

    def test_incidents_folder_that_is_a_file_yields_none(self):
        self.put('incidents', {})
        self.assertEqual([], receive.open_incidents(self.root))

    def test_symlinked_incidents_folder_yields_none_even_with_a_valid_incident_inside(self):
        real = self.root / 'real-incidents'
        (real / INCIDENT).mkdir(parents=True)
        (real / INCIDENT / 'opened.json').write_text(json.dumps({
            'id': INCIDENT, 'type': 'incident_opened', 'detector': 'd', 'subject': 's',
            'first_seen': '2026-11-29T20:00:00Z'}), encoding='utf-8')
        (self.root / 'incidents').symlink_to(real, target_is_directory=True)
        self.assertEqual([], receive.open_incidents(self.root))

    def test_symlink_loop_in_the_root_path_yields_none(self):
        loop = self.root / 'loop'
        loop.symlink_to(loop)
        self.assertEqual([], receive.open_incidents(loop))

    def test_read_failure_yields_none_without_leaking_raw_text(self):
        self.opened()
        for error in (OSError(RAW_TEXT), RuntimeError(RAW_TEXT), ValueError(RAW_TEXT)):
            with self.subTest(type(error).__name__), mock.patch.object(Path, 'iterdir', side_effect=error):
                result = receive.open_incidents(self.root)
                self.assertEqual([], result)
                self.assertNotIn(RAW_TEXT, json.dumps(result))

    def test_listing_writes_nothing(self):
        self.opened()
        before = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        receive.open_incidents(self.root)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
        self.assertEqual([], [p for p in self.root.rglob('*') if p.name.endswith('.tmp')])


class ReceiveIncidentTests(IncidentFixture):
    def test_incidents_listed_with_active_goal_beside_valid_inbox_request_without_changing_state(self):
        self.inbox_request()
        self.opened()
        result = self.run_receive(active_goal=True)
        self.assertEqual(('pending', [self.expected()]), (result['state'], result['incidents']))
        self.assertEqual([REQUEST], [item['id'] for item in result['requests']])

    def test_incidents_listed_without_active_goal_and_state_stays_idle(self):
        self.inbox_request()
        self.opened()
        result = self.run_receive(active_goal=False)
        self.assertEqual(('idle', [], [self.expected()]), (result['state'], result['requests'], result['incidents']))

    def test_open_incident_alone_does_not_make_the_state_pending(self):
        self.put('projects.json', {'projects': [{'id': 'sample'}]})
        (self.root / 'inbox/orchestrator').mkdir(parents=True)
        self.opened()
        result = self.run_receive(active_goal=True)
        self.assertEqual(('wait', [], [self.expected()]), (result['state'], result['requests'], result['incidents']))

    def test_incidents_key_is_an_empty_list_when_the_folder_is_absent_beside_a_valid_request(self):
        self.inbox_request()
        for active_goal in (True, False):
            with self.subTest(active_goal=active_goal):
                self.assertEqual([], self.run_receive(active_goal)['incidents'])
        self.assertEqual([REQUEST], [item['id'] for item in self.run_receive(True)['requests']])

    def test_incidents_key_is_empty_when_the_folder_is_a_symlink_beside_a_valid_request(self):
        self.inbox_request()
        real = self.root / 'real-incidents'
        real.mkdir()
        (self.root / 'incidents').symlink_to(real, target_is_directory=True)
        result = self.run_receive(True)
        self.assertEqual(([], [REQUEST]), (result['incidents'], [item['id'] for item in result['requests']]))

    def test_raw_read_failure_text_never_reaches_the_receive_output(self):
        self.inbox_request()
        self.opened()
        with mock.patch.object(receive, 'open_incident', side_effect=OSError(RAW_TEXT)):
            result = self.run_receive(True)
        self.assertEqual([], result['incidents'])
        self.assertNotIn(RAW_TEXT, json.dumps(result))


if __name__ == '__main__':
    unittest.main()

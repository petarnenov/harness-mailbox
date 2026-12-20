import ast
import json
import os
import tempfile
import threading
import unittest
import uuid
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

import governance
import server

CSP = "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'"
GATE_SOURCE = Path(__file__).resolve().parent.parent / 'dispatch_gate.py'
TASK_UUID = '7c1d2e3f-4a5b-4c6d-8e7f-0a1b2c3d4e5f'
SECRETS = ('SENTINEL_RATIONALE', 'SENTINEL_CONDITION', 'SENTINEL_EVIDENCE', 'SENTINEL_BINDING', 'SENTINEL_SUFFIX',
           'SENTINEL_INPUT_ERROR', 'SENTINEL_ENDPOINT')


def new_id():
    return str(uuid.uuid4())


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def put(self, relative, obj, mtime=None):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(obj if isinstance(obj, str) else json.dumps(obj))
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def decision(self, folder, record, name=None, mtime=None):
        return self.put(f'decisions/{folder}/{name or new_id()}.json', record, mtime)

    def gate(self, folder, record, name=None, mtime=None):
        return self.put(f'dispatch-gates/{folder}/{name or new_id()}.json', record, mtime)

    def build(self, mode='live'):
        return governance.build_governance(self.root, mode, server.read_json)


class DecisionProjectionTests(Fixture):
    def test_decision_item_projects_the_contract_fields(self):
        decision_id = new_id()
        self.decision('T-1', {'id': decision_id, 'decision_type': 'G1_Approval', 'verdict': 'Accepted',
                              'decided_at': '2026-11-01T12:00:00+02:00', 'task_id': 'T-9'}, name=decision_id)
        item = self.build()['decisions']['items'][0]
        self.assertEqual({'id': decision_id, 'task': 'T-9', 'folder': 'T-1', 'kind': 'g1_approval', 'verdict': 'accepted',
                          'verdict_label': 'accepted', 'decided_by': 'orchestrator', 'decided_at': '2026-11-01T10:00:00Z',
                          'path': f'decisions/T-1/{decision_id}.json'}, item)

    def test_issue_key_folder_without_task_id_uses_the_folder_as_task(self):
        record_id = new_id()
        self.decision('GEO-123', {'verdict': 'blocked', 'decided_at': '2026-11-01T10:00:00Z'}, name=record_id)
        item = self.build()['decisions']['items'][0]
        self.assertEqual(('GEO-123', 'GEO-123', record_id, 'blocked'), (item['task'], item['folder'], item['id'], item['verdict']))

    def test_unsafe_task_id_falls_back_to_the_folder(self):
        self.decision('T-1', {'verdict': 'accepted', 'task_id': 'has space/../x'})
        self.assertEqual('T-1', self.build()['decisions']['items'][0]['task'])

    def test_verdict_categories_counts_and_labels(self):
        for verdict in ('accepted', 'changes_requested', 'blocked', 'merged', 'ACCEPTED', 'not a label!'):
            self.decision('T-1', {'verdict': verdict})
        self.decision('T-1', {'decision': 'blocked'})
        self.decision('T-1', {'decided_by': 'x'})
        decisions = self.build()['decisions']
        self.assertEqual({'accepted': 2, 'changes_requested': 1, 'blocked': 2, 'other': 3}, decisions['counts'])
        self.assertEqual(8, decisions['total'])
        labels = {item['verdict_label'] for item in decisions['items'] if item['verdict'] == 'other'}
        self.assertEqual({'merged', None}, labels)

    def test_verdict_key_wins_over_decision_key_and_a_non_string_verdict_falls_back_to_decision(self):
        self.decision('T-1', {'verdict': 'accepted', 'decision': 'blocked'})
        self.decision('T-1', {'verdict': 7, 'decision': 'blocked'})
        self.assertEqual({'accepted': 1, 'changes_requested': 0, 'blocked': 1, 'other': 0}, self.build()['decisions']['counts'])

    def test_kind_is_the_first_valid_of_decision_type_gate_type(self):
        cases = ({'decision_type': 'a_b'}, {'gate': 'g1'}, {'type': 'plain'}, {'decision_type': 'Bad Kind', 'gate': 'g2'},
                 {'decision_type': 5, 'type': 'x' * 41}, {})
        expected = ['a_b', 'g1', 'plain', 'g2', None, None]
        for case, kind in zip(cases, expected):
            with self.subTest(case=case):
                self.assertEqual(kind, governance.decision_kind(case))

    def test_decided_by_is_user_only_for_the_two_documented_markers(self):
        for record, expected in (({'decided_by': 'user'}, 'user'), ({'type': 'user_decision'}, 'user'),
                                 ({'decided_by': 'orchestrator'}, 'orchestrator'), ({'decided_by': 'User'}, 'orchestrator'),
                                 ({'type': 'g1'}, 'orchestrator'), ({}, 'orchestrator')):
            with self.subTest(record=record):
                self.assertEqual(expected, governance.decision_item(self.root, self.root / 'decisions/T/x.json', record)['decided_by'])

    def test_non_canonical_id_and_stem_give_null_id(self):
        self.decision('T-1', {'id': 'not-a-uuid', 'verdict': 'accepted'}, name='plain-stem')
        self.assertIsNone(self.build()['decisions']['items'][0]['id'])


class TimestampTests(Fixture):
    def decided_at(self, record):
        self.decision('T-1', record)
        return self.build()['decisions']['items'][0]['decided_at']

    def test_overflowing_offset_timestamp_is_null(self):
        self.assertIsNone(self.decided_at({'decided_at': '0001-01-01T00:00:00+14:00'}))

    def test_naive_timestamp_is_null(self):
        self.assertIsNone(self.decided_at({'decided_at': '2026-11-01T10:00:00'}))

    def test_non_string_and_garbage_timestamps_are_null(self):
        for value in (12, None, 'yesterday', ['2026-11-01T10:00:00Z']):
            with self.subTest(value=value):
                self.assertIsNone(governance.stamp({'decided_at': value}, 'decided_at'))

    def test_unreadable_decided_at_falls_back_to_created_at(self):
        self.assertEqual('2026-11-02T03:04:05Z', self.decided_at({'decided_at': 'bad', 'created_at': '2026-11-02T03:04:05Z'}))

    def test_naive_decided_at_falls_back_to_created_at(self):
        self.assertEqual('2026-11-02T03:04:05Z', self.decided_at({'decided_at': '2026-11-01T10:00:00', 'created_at': '2026-11-02T03:04:05+00:00'}))

    def test_valid_decided_at_wins_over_created_at_and_drops_microseconds(self):
        self.assertEqual('2026-11-01T10:00:00Z', self.decided_at({'decided_at': '2026-11-01T10:00:00.987Z', 'created_at': '2026-12-01T00:00:00Z'}))

    def test_generated_at_uses_the_injected_clock_in_utc(self):
        from datetime import datetime, timedelta, timezone
        moment = datetime(2026, 12, 2, 12, 30, 15, 999, tzinfo=timezone(timedelta(hours=2)))
        payload = governance.build_governance(self.root, 'live', server.read_json, now=moment)
        self.assertEqual('2026-12-02T10:30:15Z', payload['generated_at'])
        self.assertEqual({'generated_at', 'mode', 'warnings', 'decisions', 'dispatch_audit'}, set(payload))
        self.assertEqual('live', payload['mode'])


class OrderingTests(Fixture):
    def test_decisions_are_newest_first_undated_last_and_ties_by_path(self):
        self.decision('T-1', {'verdict': 'accepted', 'decided_at': '2026-11-01T00:00:00Z'}, name='b-same')
        self.decision('T-1', {'verdict': 'accepted', 'decided_at': '2026-11-01T00:00:00Z'}, name='a-same')
        self.decision('T-1', {'verdict': 'accepted', 'decided_at': '2026-12-01T00:00:00Z'}, name='newest')
        self.decision('T-1', {'verdict': 'accepted'}, name='z-undated')
        self.decision('T-1', {'verdict': 'accepted'}, name='y-undated')
        paths = [item['path'] for item in self.build()['decisions']['items']]
        self.assertEqual([f'decisions/T-1/{name}.json' for name in ('newest', 'a-same', 'b-same', 'y-undated', 'z-undated')], paths)

    def test_items_are_capped_but_counts_cover_every_record(self):
        with patch.object(governance, 'ITEM_CAP', 2):
            for day in range(1, 5):
                self.decision('T-1', {'verdict': 'accepted', 'decided_at': f'2026-11-0{day}T00:00:00Z'})
            decisions = self.build()['decisions']
        self.assertEqual((4, 2), (decisions['total'], len(decisions['items'])))
        self.assertEqual(['2026-11-04T00:00:00Z', '2026-11-03T00:00:00Z'], [item['decided_at'] for item in decisions['items']])


class DispatchAuditTests(Fixture):
    def test_item_projection_and_fixed_reason_labels(self):
        record_id = new_id()
        self.gate('T-1', {'operation': 'validate', 'allowed': False, 'project': 'atlas', 'task_id': 'T-1',
                          'created_at': '2026-11-01T10:00:00Z',
                          'reasons': ['Unmet prerequisite: SENTINEL_SUFFIX', 'Unmet prerequisite: other', 7, 'Something else', 'Missing input file: x']},
                  name=record_id)
        item = self.build()['dispatch_audit']['items'][0]
        self.assertEqual({'id': record_id, 'task_id': 'T-1', 'project': 'atlas', 'operation': 'validate', 'allowed': False,
                          'created_at': '2026-11-01T10:00:00Z', 'reasons': ['Unmet prerequisite', 'Other gate reason', 'Missing input file'],
                          'path': f'dispatch-gates/T-1/{record_id}.json'}, item)

    def test_unknown_operation_is_other_and_bad_project_is_null(self):
        self.gate('T-1', {'operation': 'publish', 'allowed': True, 'project': 'bad project!'})
        item = self.build()['dispatch_audit']['items'][0]
        self.assertEqual(('other', None), (item['operation'], item['project']))

    def test_reasons_that_are_not_a_list_give_no_labels(self):
        self.assertEqual([], governance.reason_labels('Unmet prerequisite: x'))
        self.assertEqual([], governance.reason_labels(None))

    def test_per_project_and_per_task_counts(self):
        rows = (('T-1', 'atlas', True, '2026-11-01T10:00:00Z'), ('T-1', 'atlas', False, '2026-11-03T10:00:00Z'),
                ('T-2', 'atlas', False, '2026-11-02T10:00:00Z'), ('T-3', 'beta', True, '2026-11-04T10:00:00Z'),
                ('T-4', None, False, None))
        for task, project, allowed, created in rows:
            record = {'operation': 'dispatch', 'allowed': allowed, 'reasons': [] if allowed else ['Unmet prerequisite: A-1']}
            if project:
                record['project'] = project
            if created:
                record['created_at'] = created
            self.gate(task, record)
        audit = self.build()['dispatch_audit']
        self.assertEqual({'allowed': 2, 'denied': 3}, audit['counts'])
        self.assertEqual([{'project': 'atlas', 'allowed': 1, 'denied': 2}, {'project': 'beta', 'allowed': 1, 'denied': 0},
                          {'project': None, 'allowed': 0, 'denied': 1}], audit['by_project'])
        self.assertEqual([{'reason': 'Unmet prerequisite', 'count': 3}], audit['denial_reasons'])
        self.assertEqual(4, audit['by_task_total'])
        self.assertEqual([{'task_id': 'T-3', 'project': 'beta', 'allowed': 1, 'denied': 0, 'last_at': '2026-11-04T10:00:00Z'},
                          {'task_id': 'T-1', 'project': 'atlas', 'allowed': 1, 'denied': 1, 'last_at': '2026-11-03T10:00:00Z'},
                          {'task_id': 'T-2', 'project': 'atlas', 'allowed': 0, 'denied': 1, 'last_at': '2026-11-02T10:00:00Z'},
                          {'task_id': 'T-4', 'project': None, 'allowed': 0, 'denied': 1, 'last_at': None}], audit['by_task'])

    def test_denial_reasons_sort_by_count_then_label_and_ignore_allowed_records(self):
        self.gate('T-1', {'allowed': False, 'reasons': ['Target missing from dashboard graph', 'Unmet prerequisite: a']})
        self.gate('T-1', {'allowed': False, 'reasons': ['Unmet prerequisite: b']})
        self.gate('T-1', {'allowed': False, 'reasons': ['Target missing from dashboard graph']})
        self.gate('T-1', {'allowed': False, 'reasons': ['Unmet prerequisite: c', 'Other thing']})
        self.gate('T-1', {'allowed': True, 'reasons': ['Other thing']})
        reasons = self.build()['dispatch_audit']['denial_reasons']
        self.assertEqual([('Unmet prerequisite', 3), ('Target missing from dashboard graph', 2), ('Other gate reason', 1)],
                         [(entry['reason'], entry['count']) for entry in reasons])

    def test_items_are_newest_first_undated_last_and_ties_by_path(self):
        for name, created in (('b', '2026-11-01T00:00:00Z'), ('a', '2026-11-01T00:00:00Z'), ('c', '2026-12-01T00:00:00Z'), ('z', None), ('y', None)):
            self.gate('T-1', {'allowed': True, **({'created_at': created} if created else {})}, name=name)
        self.assertEqual(['c', 'a', 'b', 'y', 'z'], [item['path'].split('/')[-1][:-5] for item in self.build()['dispatch_audit']['items']])

    def test_by_task_is_capped_but_total_counts_every_task(self):
        with patch.object(governance, 'ITEM_CAP', 2):
            for task in ('T-1', 'T-2', 'T-3'):
                self.gate(task, {'allowed': True, 'created_at': '2026-11-01T00:00:00Z'})
            audit = self.build()['dispatch_audit']
        self.assertEqual((3, 2, 2), (audit['by_task_total'], len(audit['by_task']), len(audit['items'])))

    def test_empty_audit_has_zero_counts(self):
        self.assertEqual({'counts': {'allowed': 0, 'denied': 0}, 'partial': False, 'by_project': [], 'denial_reasons': [],
                          'by_task': [], 'by_task_total': 0, 'items': []}, self.build()['dispatch_audit'])


class GuardedReadTests(Fixture):
    def test_missing_folders_give_empty_lists_without_warnings(self):
        payload = self.build()
        self.assertEqual(([], 0, []), (payload['decisions']['items'], payload['decisions']['total'], payload['warnings']))

    def test_symlinked_record_file_is_rejected_with_a_warning(self):
        outside = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False)
        self.addCleanup(os.unlink, outside.name)
        outside.write(json.dumps({'verdict': 'accepted'}))
        outside.close()
        folder = self.root / 'decisions' / 'T-1'
        folder.mkdir(parents=True)
        (folder / 'link.json').symlink_to(outside.name)
        payload = self.build()
        self.assertEqual(0, payload['decisions']['total'])
        self.assertEqual(['decisions/T-1/link.json: symlink/outside data root'], payload['warnings'])

    def test_symlinked_task_folder_is_not_followed(self):
        real = self.root / 'elsewhere'
        real.mkdir()
        (real / f'{new_id()}.json').write_text(json.dumps({'verdict': 'accepted'}))
        (self.root / 'decisions').mkdir()
        (self.root / 'decisions' / 'linked').symlink_to(real, target_is_directory=True)
        payload = self.build()
        self.assertEqual(0, payload['decisions']['total'])
        self.assertEqual(['decisions/linked: symlinked directory not followed'], payload['warnings'])

    def test_symlinked_root_folder_is_not_followed(self):
        real = self.root / 'elsewhere'
        (real / 'T-1').mkdir(parents=True)
        (real / 'T-1' / f'{new_id()}.json').write_text(json.dumps({'allowed': True}))
        (self.root / 'dispatch-gates').symlink_to(real, target_is_directory=True)
        payload = self.build()
        self.assertEqual(0, payload['dispatch_audit']['counts']['allowed'])
        self.assertEqual(['dispatch-gates: symlinked directory not followed'], payload['warnings'])

    def test_oversized_record_becomes_a_warning(self):
        path = self.decision('T-1', '{}', name='big')
        path.write_text('{"verdict": "accepted", "pad": "' + 'x' * 4_000_001 + '"}')
        payload = self.build()
        self.assertEqual((0, ['decisions/T-1/big.json: exceeds 4 MB limit']), (payload['decisions']['total'], payload['warnings']))

    def test_non_finite_numbers_become_a_warning(self):
        for literal, warning in (('NaN', 'NaN'), ('Infinity', 'Infinity'), ('-Infinity', '-Infinity')):
            with self.subTest(literal=literal):
                self.setUp()
                self.decision('T-1', '{"verdict": "accepted", "n": ' + literal + '}', name='bad')
                payload = self.build()
                self.assertEqual((0, [f'decisions/T-1/bad.json: Non-finite JSON number: {warning}']), (payload['decisions']['total'], payload['warnings']))

    def test_invalid_json_becomes_a_warning(self):
        self.gate('T-1', '{broken', name='bad')
        self.assertEqual(['dispatch-gates/T-1/bad.json: invalid JSON'], self.build()['warnings'])

    def test_non_object_json_becomes_one_warning(self):
        self.decision('T-1', '[1, 2]', name='arr')
        self.gate('T-1', '"text"', name='str')
        payload = self.build()
        self.assertEqual(['decisions/T-1/arr.json: record is not a JSON object', 'dispatch-gates/T-1/str.json: record is not a JSON object'],
                         payload['warnings'])

    def test_non_boolean_allowed_flag_skips_the_record_with_a_warning(self):
        for flag in ('true', 1, None, 'yes'):
            with self.subTest(flag=flag):
                self.setUp()
                self.gate('T-1', {'allowed': flag}, name='flag')
                payload = self.build()
                self.assertEqual(0, len(payload['dispatch_audit']['items']))
                self.assertEqual(['dispatch-gates/T-1/flag.json: allowed flag is not a boolean; skipped'], payload['warnings'])

    def test_missing_allowed_flag_is_skipped_too(self):
        self.gate('T-1', {'operation': 'dispatch'}, name='none')
        self.assertEqual(0, self.build()['dispatch_audit']['by_task_total'])

    def test_unsupported_names_are_counted_in_one_warning_without_the_name(self):
        self.decision('T-1', {'verdict': 'accepted'}, name='bad name')
        self.decision('bad$folder', {'verdict': 'accepted'})
        self.put('decisions/T-1/.hidden.json', {'verdict': 'accepted'})
        self.decision('T-1', {'verdict': 'accepted'})
        self.gate('bad folder', {'allowed': True})
        payload = self.build()
        self.assertEqual(1, payload['decisions']['total'])
        self.assertEqual(['decisions: 3 entries with unsupported names skipped', 'dispatch-gates: 1 entries with unsupported names skipped'],
                         payload['warnings'])
        text = json.dumps(payload)
        for leaked in ('bad name', 'bad$folder', '.hidden', 'bad folder'):
            self.assertNotIn(leaked, text)

    def test_directories_named_like_records_are_never_read(self):
        (self.root / 'decisions' / 'T-1' / 'dir.json').mkdir(parents=True)
        self.assertEqual((0, []), (self.build()['decisions']['total'], self.build()['warnings']))

    def test_files_directly_in_the_root_folder_are_ignored(self):
        self.put('decisions/stray.json', {'verdict': 'accepted'})
        self.assertEqual((0, []), (self.build()['decisions']['total'], self.build()['warnings']))


class ReadCapTests(Fixture):
    def test_files_past_the_cap_are_never_opened_and_the_result_is_partial(self):
        for age in range(5):
            self.decision('T-1', {'verdict': 'accepted'}, name=f'rec-{age}', mtime=1_700_000_000 + age)
        opened = []

        def recording_read(root, path, warnings):
            opened.append(path.name)
            return server.read_json(root, path, warnings)

        with patch.object(governance, 'READ_CAP', 2):
            payload = governance.build_governance(self.root, 'live', recording_read)
        self.assertEqual(['rec-4.json', 'rec-3.json'], opened)
        self.assertEqual((2, True), (payload['decisions']['total'], payload['decisions']['partial']))
        self.assertEqual(['decisions: more than 2 records; counts cover the newest 2'], payload['warnings'])
        self.assertFalse(payload['dispatch_audit']['partial'])

    def test_exactly_the_cap_is_not_partial(self):
        for age in range(2):
            self.gate('T-1', {'allowed': True}, mtime=1_700_000_000 + age)
        with patch.object(governance, 'READ_CAP', 2):
            payload = self.build()
        self.assertEqual((False, []), (payload['dispatch_audit']['partial'], payload['warnings']))

    def test_cap_applies_to_the_audit_folder_with_its_own_warning(self):
        for age in range(3):
            self.gate('T-1', {'allowed': True}, mtime=1_700_000_000 + age)
        with patch.object(governance, 'READ_CAP', 1):
            payload = self.build()
        self.assertEqual((True, 1), (payload['dispatch_audit']['partial'], payload['dispatch_audit']['counts']['allowed']))
        self.assertEqual(['dispatch-gates: more than 1 records; counts cover the newest 1'], payload['warnings'])

    def test_vanished_file_between_listing_and_reading_is_skipped_quietly(self):
        path = self.decision('T-1', {'verdict': 'accepted'})
        with patch.object(governance, 'candidate_paths', return_value=[path]):
            path.unlink()
            payload = self.build()
        self.assertEqual((0, []), (payload['decisions']['total'], payload['warnings']))

    def test_unreadable_modification_time_sorts_last(self):
        self.assertEqual(float('-inf'), governance.modified_time(self.root / 'absent.json'))


class SentinelTests(Fixture):
    def test_free_text_never_enters_the_payload(self):
        self.decision('T-1', {'verdict': 'accepted', 'rationale': 'SENTINEL_RATIONALE', 'conditions': ['SENTINEL_CONDITION'],
                              'evidence': {'note': 'SENTINEL_EVIDENCE'}, 'binding': {'sha': 'SENTINEL_BINDING'},
                              'decided_at': '2026-11-01T00:00:00Z'})
        self.gate('T-1', {'allowed': False, 'operation': 'dispatch', 'project': 'atlas', 'created_at': '2026-11-01T00:00:00Z',
                          'reasons': ['Unmet prerequisite: SENTINEL_SUFFIX', 'Receipt binding mismatch: SENTINEL_SUFFIX'],
                          'input_error': 'SENTINEL_INPUT_ERROR', 'endpoint': 'SENTINEL_ENDPOINT', 'binding': 'SENTINEL_BINDING',
                          'evidence': 'SENTINEL_EVIDENCE'})
        text = json.dumps(self.build())
        for secret in SECRETS:
            with self.subTest(secret=secret):
                self.assertNotIn(secret, text)
        self.assertIn('Unmet prerequisite', text)


class ReadOnlyTests(Fixture):
    def snapshot(self):
        return {str(path.relative_to(self.root)): (path.read_bytes(), path.stat().st_mtime_ns)
                for path in sorted(self.root.rglob('*')) if path.is_file()}

    def test_building_the_projection_leaves_the_tree_byte_identical(self):
        self.decision('T-1', {'verdict': 'accepted'})
        self.gate('T-1', {'allowed': False, 'reasons': ['x']})
        self.gate('T-1', '[]', name='bad')
        before = self.snapshot()
        self.build()
        self.assertEqual(before, self.snapshot())
        self.assertEqual(sorted(before), sorted(str(p.relative_to(self.root)) for p in self.root.rglob('*') if p.is_file()))


class ReasonTableTests(unittest.TestCase):
    # The strings _reason returns itself, listed explicitly because its returns are not literals passed to a recorder.
    REASON_FUNCTION_STRINGS = ('Mailbox file could not be read or written', 'Mailbox record structure is malformed')

    @staticmethod
    def leftmost_text(node):
        while isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            node = node.left
        return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None

    @classmethod
    def list_operands(cls, node):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return cls.list_operands(node.left) + cls.list_operands(node.right)
        return [node]

    @staticmethod
    def is_reasons_target(node):
        if isinstance(node, ast.Name):
            return node.id == 'reasons'
        return (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == 'result'
                and isinstance(node.slice, ast.Constant) and node.slice.value == 'reasons')

    @classmethod
    def written_reasons(cls):
        tree = ast.parse(GATE_SOURCE.read_text())
        found = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Name) and func.id == 'GateRefusal' and node.args:
                found.append(cls.leftmost_text(node.args[0]))
            elif isinstance(func, ast.Attribute) and func.attr == 'append' and cls.is_reasons_target(func.value) and node.args:
                found.append(cls.leftmost_text(node.args[0]))
            for keyword in node.keywords:
                if keyword.arg != 'reasons':
                    continue
                for operand in cls.list_operands(keyword.value):
                    if isinstance(operand, ast.List):
                        found.extend(cls.leftmost_text(element) for element in operand.elts)
        return [text for text in found if text is not None]

    def test_the_walk_finds_the_reason_families_it_must_cover(self):
        written = self.written_reasons()
        self.assertGreater(len(written), 60)
        for expected in ('Unmet prerequisite: ', 'Receipt binding mismatch: ', 'Audit publication failed: ', 'Issue prerequisite inputs are unavailable',
                         'Mailbox root must be an existing non-symlink directory', 'Task dispatch is already being serialized'):
            self.assertIn(expected, written)

    def test_every_reason_the_gate_writes_has_a_fixed_label(self):
        for text in (*self.written_reasons(), *self.REASON_FUNCTION_STRINGS):
            with self.subTest(reason=text):
                self.assertNotEqual(governance.OTHER_REASON, governance.reason_label(text))

    def test_every_table_prefix_is_written_by_the_gate(self):
        calendar_source = GATE_SOURCE.parent / (
            'workspace/.agents/skills/mailbox-orchestrator/scripts/working_time.py')
        source = GATE_SOURCE.read_text() + calendar_source.read_text()
        for prefix, _ in governance.REASON_LABELS:
            with self.subTest(prefix=prefix):
                self.assertIn(prefix.rstrip(': ').rstrip(), source)

    def test_variable_suffix_never_survives_the_label(self):
        for text in ('Unmet prerequisite: SENTINEL_SUFFIX', 'Missing input file: SENTINEL_SUFFIX', 'Duplicate JSON key in tasks/x.json: SENTINEL_SUFFIX',
                     'Malformed depends_on declaration: SENTINEL_SUFFIX', 'Malformed task ownership issue_keys: SENTINEL_SUFFIX',
                     'Audit publication failed: SENTINEL_SUFFIX'):
            with self.subTest(reason=text):
                self.assertNotIn('SENTINEL_SUFFIX', governance.reason_label(text))

    def test_family_labels(self):
        for text, label in (('Duplicate JSON key in a.json: k', 'Duplicate JSON key'),
                            ('Malformed depends_on declaration: p', 'Malformed declaration'),
                            ('Malformed task ownership issue_key: p', 'Malformed task ownership'),
                            ('Malformed issue parent.key: p', 'Malformed issue parent'),
                            ('Malformed scope record: p', 'Malformed scope record'),
                            ('Malformed project registry entry: expected an object', 'Malformed project registry'),
                            ('Task has an outstanding fresh execution envelope: p', 'Task has an outstanding fresh execution envelope'),
                            ('Authoritative graph warning: w', 'Authoritative graph warning'),
                            ('Duplicate task identity', 'Duplicate task identity'),
                            ('Duplicate task identity in authoritative inputs: x', 'Duplicate task identity in authoritative inputs')):
            with self.subTest(reason=text):
                self.assertEqual(label, governance.reason_label(text))

    def test_the_two_stale_receipt_reasons_stay_distinct(self):
        first = governance.reason_label('Dispatch receipt is stale: authoritative input fingerprint changed')
        second = governance.reason_label('Dispatch receipt is stale: worker registration changed')
        self.assertNotEqual(first, second)
        self.assertNotEqual(governance.OTHER_REASON, first)

    def test_near_misses_fall_back_to_the_generic_label(self):
        for text in ('unmet prerequisite: x', ' Unmet prerequisite: x', 'Unmet prerequisite', 'Unmet prerequisites: x',
                     'Dispatch receipt is stale: something new', 'Receipt binding mismatch', 'Missing input file',
                     'Duplicate JSON key', 'Audit publication failed', 'Mailbox file could not be read', '', 'free text'):
            with self.subTest(reason=text):
                self.assertEqual(governance.OTHER_REASON, governance.reason_label(text))


class DemoModeTests(unittest.TestCase):
    def test_demo_records_project_to_exact_values(self):
        payload = governance.build_governance(server.mode_root('demo'), 'demo', server.read_json)
        self.assertEqual([], payload['warnings'])
        self.assertEqual('demo', payload['mode'])
        self.assertEqual({'counts': {'accepted': 0, 'changes_requested': 0, 'blocked': 0, 'other': 2}, 'total': 2, 'partial': False,
                          'items': [{'id': 'e82b6d1c-37a4-4c59-9f0e-5b2a8c4d1e73', 'task': TASK_UUID, 'folder': 'atlas', 'kind': 'g1_revision',
                                     'verdict': 'other', 'verdict_label': 'approved_with_changes', 'decided_by': 'orchestrator',
                                     'decided_at': '2026-11-13T08:30:00Z', 'path': 'decisions/atlas/e82b6d1c-37a4-4c59-9f0e-5b2a8c4d1e73.json'},
                                    {'id': 'a41e5c7b-92d3-4f60-8b1a-6c0e3d7f2a95', 'task': TASK_UUID, 'folder': 'atlas', 'kind': 'g1_approval',
                                     'verdict': 'other', 'verdict_label': 'approved', 'decided_by': 'orchestrator',
                                     'decided_at': '2026-11-12T10:00:00Z', 'path': 'decisions/atlas/a41e5c7b-92d3-4f60-8b1a-6c0e3d7f2a95.json'}]},
                         payload['decisions'])
        gates = f'dispatch-gates/{TASK_UUID}'
        self.assertEqual({'counts': {'allowed': 2, 'denied': 0}, 'partial': False,
                          'by_project': [{'project': None, 'allowed': 2, 'denied': 0}], 'denial_reasons': [],
                          'by_task': [{'task_id': TASK_UUID, 'project': None, 'allowed': 2, 'denied': 0, 'last_at': '2026-11-12T10:06:00Z'}],
                          'by_task_total': 1,
                          'items': [{'id': 'd08f4c6a-7b31-4e92-a5c8-2e9b1d7f3a64', 'task_id': TASK_UUID, 'project': None, 'operation': 'validate',
                                     'allowed': True, 'created_at': '2026-11-12T10:06:00Z', 'reasons': [],
                                     'path': f'{gates}/d08f4c6a-7b31-4e92-a5c8-2e9b1d7f3a64.json'},
                                    {'id': '5e2a7b9d-1c84-4f36-9d0a-8b6c3e1f7a52', 'task_id': TASK_UUID, 'project': None, 'operation': 'dispatch',
                                     'allowed': True, 'created_at': '2026-11-12T10:04:00Z', 'reasons': [],
                                     'path': f'{gates}/5e2a7b9d-1c84-4f36-9d0a-8b6c3e1f7a52.json'}]},
                         payload['dispatch_audit'])


class GovernanceRouteTests(Fixture):
    def setUp(self):
        super().setUp()
        patcher = patch.dict(os.environ, {'MAILBOX_ROOT': self.temp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        quiet = patch.object(server.Handler, 'log_message')
        quiet.start()
        self.addCleanup(quiet.stop)
        httpd = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.port = httpd.server_port

        def stop():
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)
        self.addCleanup(stop)

    def request(self, method, path):
        conn = HTTPConnection('127.0.0.1', self.port)
        self.addCleanup(conn.close)
        conn.request(method, path)
        response = conn.getresponse()
        return response, response.read()

    def assert_security_headers(self, response):
        self.assertEqual(CSP, response.getheader('Content-Security-Policy'))
        self.assertEqual('nosniff', response.getheader('X-Content-Type-Options'))
        self.assertEqual('no-store', response.getheader('Cache-Control'))

    def test_get_returns_the_live_projection_with_security_headers(self):
        self.decision('T-1', {'verdict': 'accepted', 'decided_at': '2026-11-01T00:00:00Z'})
        response, body = self.request('GET', '/api/governance')
        self.assertEqual(200, response.status)
        self.assertTrue(response.getheader('Content-Type').startswith('application/json'))
        self.assert_security_headers(response)
        payload = json.loads(body)
        self.assertEqual(('live', 1), (payload['mode'], payload['decisions']['total']))

    def test_explicit_live_and_demo_modes_are_served(self):
        self.assertEqual('live', json.loads(self.request('GET', '/api/governance?mode=live')[1])['mode'])
        demo = json.loads(self.request('GET', '/api/governance?mode=demo')[1])
        self.assertEqual(('demo', 2, 2), (demo['mode'], demo['decisions']['total'], demo['dispatch_audit']['counts']['allowed']))

    def test_unknown_mode_is_a_400_invalid_request(self):
        response, body = self.request('GET', '/api/governance?mode=bogus')
        self.assertEqual(400, response.status)
        self.assertEqual('invalid_request', json.loads(body)['error']['code'])
        self.assert_security_headers(response)

    def test_mutating_methods_are_405_read_only_with_the_same_headers(self):
        for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            with self.subTest(method=method):
                response, body = self.request(method, '/api/governance')
                self.assertEqual(405, response.status)
                self.assertEqual({'error': {'code': 'read_only', 'message': 'This dashboard is read-only'}}, json.loads(body))
                self.assert_security_headers(response)

    def test_unexpected_failure_gives_the_fixed_500_body_without_the_error_text(self):
        with patch.object(governance, 'build_governance', side_effect=RuntimeError('SENTINEL_BOOM /secret/path')):
            response, body = self.request('GET', '/api/governance')
        self.assertEqual(500, response.status)
        self.assertEqual({'error': {'code': 'internal_error', 'message': 'Governance data could not be read'}}, json.loads(body))
        self.assertNotIn(b'SENTINEL_BOOM', body)
        self.assert_security_headers(response)

    def test_malformed_record_gives_a_warning_not_a_500(self):
        self.decision('T-1', '{broken', name='bad')
        response, body = self.request('GET', '/api/governance')
        self.assertEqual(200, response.status)
        self.assertEqual(['decisions/T-1/bad.json: invalid JSON'], json.loads(body)['warnings'])

    def test_governance_script_is_served_as_javascript_with_security_headers(self):
        response, body = self.request('GET', '/governance.js')
        self.assertEqual(200, response.status)
        self.assertEqual('text/javascript; charset=utf-8', response.getheader('Content-Type'))
        self.assert_security_headers(response)
        self.assertEqual((Path(server.ROOT) / 'static' / 'governance.js').read_bytes(), body)


if __name__ == '__main__':
    unittest.main()

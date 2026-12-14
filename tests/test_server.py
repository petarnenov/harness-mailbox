import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

import server


MODEL = {'low': 1, 'likely': 2, 'high': 4, 'review_multiplier': 1.5}
HUGE = 1e308
HUGE_RANGE = {'low': HUGE, 'likely': HUGE, 'high': HUGE}
SMALL_RANGE = {'low': 1, 'likely': 2, 'high': 3}
SMALL_RANGE_FLOATS = {'low': 1.0, 'likely': 2.0, 'high': 3.0}
OVERFLOW_WARNING = 'Estimate or measured-hour totals exceed the supported number range; the affected totals are unavailable'
CSP = "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'"
UNPARSABLE_REQUESTS = ('malformed request line', 'unsupported protocol version')
MODEL_RANGE_MESSAGE = 'Model requires 0 ≤ low ≤ likely ≤ high ≤ 1000 and 1 ≤ review multiplier ≤ 1000'


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        for name in ('projects', 'epics', 'tasks'):
            (self.root / name).mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def put(self, relative, obj):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj))
        return path

    def epic(self, folder, keys, complete, issues=None, **extra):
        self.put(f'epics/{folder}/scope.json', {'epic_key': folder, 'issue_keys': keys,
                                                  'enumeration_complete': complete, **extra})
        if issues is not None:
            self.put(f'epics/{folder}/issues.json', issues)


class DashboardBuildTests(Fixture):
    def test_discovers_dynamic_projects_and_preserves_orphan_aggregate_and_task_data(self):
        self.put('projects.json', {'projects': [{'id': 'registered', 'name': 'Registered'}]})
        self.put('projects/aggregate.json', {'id': 'aggregate-orphan', 'statistics': {'total_issues': 7},
                                               'generated_at': '2026-11-01T00:00:00Z'})
        self.put('tasks/task-orphan/T-1.json', {'id': 'T-1', 'title': 'Local only'})
        self.epic('E', [], True, [])
        data = server.build_dashboard(self.root, MODEL)
        projects = {p['id']: p for p in data['projects']}
        self.assertEqual({'registered', 'aggregate-orphan', 'task-orphan'}, set(projects))
        self.assertTrue(projects['registered']['registered'])
        self.assertFalse(projects['aggregate-orphan']['registered'])
        self.assertEqual(['T-1'], projects['task-orphan']['task_ids'])
        self.assertEqual({'total_issues': 7}, data['reported_statistics'][0]['values']['statistics'])

    def test_scope_completeness_missing_records_and_empty_scope_are_unknown(self):
        self.epic('complete-empty', [], True, [])
        self.epic('incomplete', ['A-1'], False, [{'key': 'A-1'}])
        self.epic('missing', ['B-1'], True, [])
        data = server.build_dashboard(self.root, MODEL)
        self.assertIsNone(data['totals']['percent'])
        self.assertEqual(2, data['totals']['known_issues'])  # Missing declared issue remains visible as a placeholder.
        self.assertFalse(next(e for e in data['epics'] if e['key'] == 'missing')['scope_complete'])
        self.assertIn('missing issue records', ' '.join(data['warnings']))

    def test_complete_scope_progress_is_based_on_verified_issues_only(self):
        self.epic('E', ['A-1'], True, [{'key': 'A-1', 'local_status': 'verified_done',
                                        'verification': 'passed', 'evidence': ['url']}])
        data = server.build_dashboard(self.root, MODEL)
        self.assertEqual(100, data['totals']['percent'])
        self.assertTrue(data['issues'][0]['verified'])

    def test_issue_exposes_verification_time_for_the_completed_filter(self):
        self.epic('E', ['A-1'], True, [{'key': 'A-1', 'local_status': 'verified_done', 'evidence': ['url'],
                                        'verification': {'status': 'passed', 'verified_at': '2026-11-20T18:00:00Z'}}])
        self.assertEqual('2026-11-20T18:00:00Z', server.build_dashboard(self.root, MODEL)['issues'][0]['verified_at'])

    def test_verification_requires_all_linked_tasks_done_and_evidenced(self):
        self.put('tasks/p/T1.json', {'id': 'T1', 'status': 'done', 'evidence': ['proof']})
        self.put('tasks/p/T2.json', {'id': 'T2', 'status': 'done'})
        self.epic('E', ['A-1'], True, [{'key': 'A-1', 'projects': ['p'], 'task_ids': ['T1', 'T2'],
                                        'local_status': 'verified_done', 'verification_outcome': 'verified',
                                        'acceptance_criterion_evidence': ['proof']}])
        issue = server.build_dashboard(self.root, MODEL)['issues'][0]
        self.assertFalse(issue['verified'])
        self.assertEqual('awaiting_verification', issue['local_status'])

    def test_verification_accepts_a_cancelled_task_only_with_evidence(self):
        self.put('tasks/p/T1.json', {'id': 'T1', 'status': 'done', 'evidence': ['proof']})
        self.put('tasks/p/T2.json', {'id': 'T2', 'status': 'cancelled'})
        issue_record = {'key': 'A-1', 'projects': ['p'], 'task_ids': ['T1', 'T2'], 'local_status': 'verified_done',
                        'verification': {'status': 'passed'}, 'evidence': ['proof']}
        self.epic('E', ['A-1'], True, [issue_record])
        self.assertEqual('awaiting_verification', server.build_dashboard(self.root, MODEL)['issues'][0]['local_status'])
        self.put('tasks/p/T2.json', {'id': 'T2', 'status': 'cancelled', 'evidence': ['superseded by T1']})
        issue = server.build_dashboard(self.root, MODEL)['issues'][0]
        self.assertTrue(issue['verified'])
        self.assertEqual('verified_done', issue['local_status'])

    def test_duplicate_cross_project_issue_dedupes_and_allocates_estimate_equally(self):
        self.epic('E1', ['SHARED-1'], True, [{'key': 'SHARED-1', 'projects': ['a'], 'depends_on': ['EXT-1'],
                                              'codex_estimate_hours': {'low': 2, 'likely': 4, 'high': 6}}])
        self.epic('E2', ['SHARED-1'], True, [{'key': 'SHARED-1', 'projects': ['b'], 'depends_on': ['EXT-2'],
                                              'codex_estimate_hours': {'low': 2, 'likely': 4, 'high': 6}}])
        data = server.build_dashboard(self.root, MODEL)
        self.assertEqual(1, len(data['issues']))
        issue = data['issues'][0]
        self.assertEqual(['E1', 'E2'], issue['epic_keys'])
        self.assertEqual(['a', 'b'], issue['projects'])
        self.assertEqual({'low': 2.0, 'likely': 4.0, 'high': 6.0}, data['totals']['estimate'])
        self.assertEqual({'low': 1.0, 'likely': 2.0, 'high': 3.0}, next(p for p in data['projects'] if p['id'] == 'a')['allocated_estimate'])
        self.assertEqual(2, len(data['dependencies']))
        self.assertTrue(all(edge['unresolved'] for edge in data['dependencies']))

    def test_conflicting_snapshots_are_not_verified_or_measured(self):
        self.epic('E1', ['A-1'], True, [{'key': 'A-1', 'local_status': 'verified_done', 'verification': 'passed',
                                        'evidence': ['x'], 'actual_machine_hours': 3}])
        self.epic('E2', ['A-1'], True, [{'key': 'A-1', 'local_status': 'blocked', 'actual_machine_hours': 5}])
        data = server.build_dashboard(self.root, MODEL)
        issue = data['issues'][0]
        self.assertTrue(issue['conflict'])
        self.assertFalse(issue['verified'])
        self.assertIsNone(issue['actual_machine_hours'])
        self.assertIsNone(data['totals']['actual_machine_hours'])

    def test_agent_estimate_hours_is_read_and_preferred_over_the_original_codex_field(self):
        self.epic('E', ['A-1', 'A-2'], True, [
            {'key': 'A-1', 'agent_estimate_hours': {'low': 3, 'likely': 4, 'high': 5}},
            {'key': 'A-2', 'agent_estimate_hours': {'low': 1, 'likely': 2, 'high': 3},
             'codex_estimate_hours': {'low': 7, 'likely': 8, 'high': 9}}])
        data = server.build_dashboard(self.root, MODEL)
        self.assertEqual({'low': 4.0, 'likely': 6.0, 'high': 8.0}, data['totals']['estimate'])
        self.assertEqual(2, data['totals']['explicit_estimates'])

    def test_issue_exposes_its_original_estimate_and_the_hours_worked_so_far(self):
        self.epic('E', ['A-1', 'A-2'], True, [{'key': 'A-1', 'estimate': {'value': 8, 'unit': 'hours'}},
                                              {'key': 'A-2', 'estimate': {'value': 3, 'unit': 'days'}}])
        self.put('jira-sync/worked-so-far.json', {'measured_at': '2026-11-22T14:00:00+00:00',
                                                  'worked_seconds': {'A-1': 5400, 'A-2': 'unknown'}})
        data = server.build_dashboard(self.root, MODEL)
        issues = {i['key']: (i['original_estimate_hours'], i['worked_hours']) for i in data['issues']}
        self.assertEqual({'A-1': (8, 1.5), 'A-2': (None, None)}, issues)
        self.assertEqual('2026-11-22T14:00:00+00:00', data['worked_measured_at'])

    def test_worked_hours_are_unknown_without_a_measurement(self):
        self.epic('E', ['A-1'], True, [{'key': 'A-1'}])
        data = server.build_dashboard(self.root, MODEL)
        self.assertIsNone(data['issues'][0]['worked_hours'])
        self.assertIsNone(data['worked_measured_at'])

    def test_model_estimates_explicit_override_actual_null_and_partial_actuals(self):
        self.epic('E', ['A-1', 'A-2'], True, [
            {'key': 'A-1', 'codex_estimate_hours': {'low': 3, 'likely': 4, 'high': 5}, 'actual_machine_hours': 2.5},
            {'key': 'A-2'}])
        data = server.build_dashboard(self.root, MODEL)
        self.assertEqual({'low': 4.5, 'likely': 7.0, 'high': 11.0}, data['totals']['estimate'])
        self.assertEqual(2.5, data['totals']['actual_machine_hours'])
        self.assertEqual(1, data['totals']['measured_issues'])
        self.assertEqual(1, data['totals']['explicit_estimates'])

    def test_malformed_files_are_isolated_and_symlink_escape_rejected(self):
        (self.root / 'projects' / 'bad.json').write_text('{broken')
        outside = Path(self.temp.name).parent / 'outside-dashboard.json'
        outside.write_text(json.dumps({'id': 'leaked'}))
        try:
            (self.root / 'projects' / 'linked.json').symlink_to(outside)
            self.epic('E', [], True, [])
            data = server.build_dashboard(self.root, MODEL)
            self.assertTrue(any('bad.json' in w for w in data['warnings']))
            self.assertTrue(any('linked.json' in w for w in data['warnings']))
            self.assertNotIn('leaked', [p['id'] for p in data['projects']])
        finally:
            outside.unlink(missing_ok=True)

    def test_path_traversal_file_is_not_read(self):
        outside = self.root.parent / 'escape.json'
        outside.write_text('{"projects": [{"id": "escaped"}]}')
        try:
            result = server.read_json(self.root, self.root / '..' / 'escape.json', [])
            self.assertIsNone(result)
        finally:
            outside.unlink(missing_ok=True)

    def test_malformed_record_shapes_are_skipped_with_warning(self):
        self.put('projects/invalid.json', {'id': None, 'name': {'unexpected': 'object'}})
        self.epic('E', [], True, [None, {'key': ['not', 'a', 'key']}, {'key': 'GOOD-1'}])
        data = server.build_dashboard(self.root, MODEL)
        self.assertNotIn(None, [p['id'] for p in data['projects']])
        self.assertEqual(['GOOD-1'], [i['key'] for i in data['issues']])
        self.assertTrue(any('invalid keys ignored' in warning for warning in data['warnings']))

    def test_task_delivery_stage_comes_from_its_delivery_record(self):
        self.put('tasks/p/T1.json', {'id': 'T1', 'status': 'in_progress'})
        self.put('tasks/p/T2.json', {'id': 'T2', 'status': 'pending'})
        self.put('tasks/p/T3.json', {'id': 'T3', 'status': 'pending'})
        self.put('deliveries/T1.json', {'task_id': 'T1', 'delivery_stage': 'implementation'})
        self.put('deliveries/T3.json', {'task_id': 'T3', 'delivery_stage': 'shipping'})
        data = server.build_dashboard(self.root, MODEL)
        stages = {t['id']: t['delivery_stage'] for t in data['tasks']}
        self.assertEqual({'T1': 'implementation', 'T2': 'unknown', 'T3': 'unknown'}, stages)
        self.assertIn('deliveries/T3.json: unsupported or missing delivery_stage', data['delivery_warnings'])
        self.assertNotIn('deliveries/T3.json: unsupported or missing delivery_stage', data['warnings'])

    def test_external_dependencies_and_task_dependencies_are_retained(self):
        self.put('tasks/p/T1.json', {'id': 'T1', 'status': 'pending', 'depends_on': ['T0']})
        self.epic('E', ['A-1'], True, [{'key': 'A-1', 'projects': ['p']}],
                  external_dependencies=['OUTSIDE-1'])
        data = server.build_dashboard(self.root, MODEL)
        self.assertEqual([{'key': 'OUTSIDE-1', 'epic': 'E'}], data['external_dependencies'])
        self.assertEqual([{'from': 'T0', 'to': 'T1', 'kind': 'task_dependency', 'unresolved': True}],
                         data['task_dependencies'])

    def test_issue_snapshots_accept_list_wrapped_and_keyed_formats(self):
        self.epic('E1', ['A-1'], True, [{'key': 'A-1'}])
        self.put('epics/E2/scope.json', {'epic_key': 'E2', 'issue_keys': ['B-1'], 'enumeration_complete': True})
        self.put('epics/E2/issues.json', {'issues': [{'issue_key': 'B-1'}]})
        self.put('epics/E3/scope.json', {'epic_key': 'E3', 'issue_keys': ['C-1'], 'enumeration_complete': True})
        self.put('epics/E3/issues.json', {'issues': {'C-1': {'title': 'Keyed record'}}})
        data = server.build_dashboard(self.root, MODEL)
        self.assertEqual({'A-1', 'B-1', 'C-1'}, {issue['key'] for issue in data['issues']})
        self.assertEqual('Keyed record', next(i for i in data['issues'] if i['key'] == 'C-1')['title'])

    def test_project_statistics_estimate_actual_and_nested_project_metrics(self):
        self.put('projects/p.json', {'id': 'p', 'codex_estimate_hours': {'low': 2, 'likely': 3, 'high': 5},
                                     'actual_machine_hours': 1.25})
        self.epic('E', [], True, [])
        self.put('epics/E/progress.json', {'per_project': {'aggregate-only': {'metrics': {'total_issues': 4},
                                                                              'codex_estimate_hours': {'low': 4, 'likely': 6, 'high': 8},
                                                                              'actual_machine_hours': 2}}})
        data = server.build_dashboard(self.root, MODEL)
        projects = {p['id']: p for p in data['projects']}
        self.assertEqual({'low': 2, 'likely': 3, 'high': 5}, projects['p']['reported_estimate'])
        self.assertEqual(1.25, projects['p']['reported_actual_machine_hours'])
        self.assertEqual({'low': 4, 'likely': 6, 'high': 8}, projects['aggregate-only']['reported_estimate'])
        self.assertEqual(2, projects['aggregate-only']['reported_actual_machine_hours'])
        self.assertTrue(any(row['project'] == 'aggregate-only' for row in data['reported_statistics']))

    def test_invalid_estimate_ranges_and_actual_values_are_unknown(self):
        self.epic('E', ['A-1', 'A-2', 'A-3', 'A-4'], True, [
            {'key': 'A-1', 'codex_estimate_hours': {'low': -1, 'likely': 2, 'high': 3}, 'actual_machine_hours': -3},
            {'key': 'A-2', 'codex_estimate_hours': {'low': 3, 'likely': 2, 'high': 1}, 'actual_machine_hours': True},
            {'key': 'A-3', 'codex_estimate_hours': {'low': 1, 'likely': '2', 'high': 4}},
            {'key': 'A-4', 'codex_estimate_hours': {'low': 1, 'likely': True, 'high': 4}}])
        data = server.build_dashboard(self.root, MODEL)
        self.assertEqual(['A-1', 'A-2', 'A-3', 'A-4'], [issue['key'] for issue in data['issues']])
        self.assertEqual([], [w for w in data['warnings'] if w.startswith('epics/') or 'issue' in w])
        self.assertTrue(all(issue['estimate'] is None for issue in data['issues']))
        self.assertTrue(all(issue['actual_machine_hours'] is None for issue in data['issues']))
        self.assertEqual(0, data['totals']['explicit_estimates'])

    def test_malformed_issue_record_prevents_false_complete_progress(self):
        self.put('epics/E/scope.json', {'epic_key': 'E', 'enumeration_complete': True})
        self.put('epics/E/issues.json', [{'key': 'A-1', 'local_status': 'verified_done',
                                         'verification': 'passed', 'evidence': ['proof']}, None])
        data = server.build_dashboard(self.root, MODEL)
        self.assertEqual(1, data['totals']['known_issues'])
        self.assertIsNone(data['totals']['percent'])
        self.assertFalse(data['epics'][0]['scope_complete'])

    def test_missing_or_unreadable_issue_snapshot_means_scope_is_incomplete(self):
        self.put('epics/missing/scope.json', {'epic_key': 'missing', 'enumeration_complete': True})
        self.put('epics/bad/scope.json', {'epic_key': 'bad', 'enumeration_complete': True})
        (self.root / 'epics' / 'bad' / 'issues.json').write_text('{truncated')
        data = server.build_dashboard(self.root, MODEL)
        self.assertTrue(all(not e['scope_complete'] for e in data['epics']))
        self.assertIsNone(data['totals']['percent'])
        self.assertTrue(any('issue snapshot; scope incomplete' in w for w in data['warnings']))

    def test_duplicate_project_membership_does_not_underallocate_issue_estimate(self):
        self.epic('E', ['A-1'], True, [{'key': 'A-1', 'projects': ['a', 'a'],
                                        'codex_estimate_hours': {'low': 2, 'likely': 4, 'high': 6}}])
        data = server.build_dashboard(self.root, MODEL)
        issue = data['issues'][0]
        project = next(p for p in data['projects'] if p['id'] == 'a')
        self.assertEqual(['a'], issue['projects'])
        self.assertEqual({'low': 2.0, 'likely': 4.0, 'high': 6.0}, project['allocated_estimate'])


class GuardedReadWarningTests(Fixture):
    def setUp(self):
        super().setUp()
        self.put('projects.json', {'projects': []})

    def test_read_failures_become_relative_warnings_with_code_written_reasons(self):
        projects = self.root / 'projects'
        (projects / 'truncated.json').write_text('{broken')
        (projects / 'binary.json').write_bytes(b'\xff\xfe{"id": 1}')
        (projects / 'unreadable.json').mkdir()
        (projects / 'huge.json').write_text(' ' * 4_000_001)
        literals = ('NaN', 'Infinity', '-Infinity', '1e400', '-1e400', '1E400')
        for index, literal in enumerate(literals):
            (projects / f'number{index}.json').write_text('{"statistics": {"total_issues": %s}}' % literal)
        expected = {'truncated': 'invalid JSON', 'binary': 'invalid JSON', 'unreadable': 'unreadable file',
                    'huge': 'exceeds 4 MB limit'}
        expected.update({f'number{index}': f'Non-finite JSON number: {literal}' for index, literal in enumerate(literals)})
        warnings = server.build_dashboard(self.root, MODEL)['warnings']
        for name, reason in expected.items():
            with self.subTest(name):
                self.assertIn(f'projects/{name}.json: {reason}', warnings)
        self.assertEqual(len(expected), len(warnings))
        self.assertNotIn(str(self.root), ' '.join(warnings))

    def test_symlinked_and_outside_root_files_are_rejected_with_the_fixed_reason(self):
        with tempfile.TemporaryDirectory() as outside_dir:
            outside = Path(outside_dir) / 'outside.json'
            outside.write_text(json.dumps({'id': 'leaked'}))
            (self.root / 'projects' / 'linked.json').symlink_to(outside)
            outside_warnings = []
            self.assertIsNone(server.read_json(self.root, outside, outside_warnings))
            self.assertEqual(['outside.json: symlink/outside data root'], outside_warnings)
            data = server.build_dashboard(self.root, MODEL)
        self.assertIn('projects/linked.json: symlink/outside data root', data['warnings'])
        self.assertNotIn('leaked', [project['id'] for project in data['projects']])

    def test_integer_literal_that_overflows_a_float_is_a_non_finite_warning(self):
        literal = '1' + '0' * 400
        (self.root / 'epics' / 'E').mkdir()
        (self.root / 'epics' / 'E' / 'scope.json').write_text('{"epic_key": "E", "enumeration_complete": true}')
        (self.root / 'epics' / 'E' / 'issues.json').write_text('[{"key": "A-1", "actual_machine_hours": %s}]' % literal)
        data = server.build_dashboard(self.root, MODEL)
        self.assertIn(f'epics/E/issues.json: Non-finite JSON number: {literal}', data['warnings'])
        self.assertEqual(['E'], [epic['key'] for epic in data['epics']])
        self.assertFalse(data['epics'][0]['scope_complete'])

    def test_overflowing_integer_in_worked_seconds_is_a_delivery_warning(self):
        literal = '1' + '0' * 400
        (self.root / 'jira-sync').mkdir()
        (self.root / 'jira-sync' / 'worked-so-far.json').write_text('{"worked_seconds": {"A-1": %s}}' % literal)
        data = server.build_dashboard(self.root, MODEL)
        self.assertIn(f'jira-sync/worked-so-far.json: Non-finite JSON number: {literal}', data['delivery_warnings'])
        self.assertEqual([], [w for w in data['warnings'] if w.startswith('jira-sync/')])

    def test_read_json_reports_the_reason_for_the_path_relative_to_the_root(self):
        warnings = []
        (self.root / 'broken.json').write_text('[1,')
        self.assertIsNone(server.read_json(self.root, self.root / 'broken.json', warnings))
        self.assertIsNone(server.read_json(self.root, self.root / 'absent.json', warnings))
        self.assertEqual(['broken.json: invalid JSON', 'absent.json: unreadable file'], warnings)

    def test_well_formed_mailbox_produces_no_warning(self):
        self.put('projects.json', {'projects': [{'id': 'p', 'name': 'P'}]})
        self.put('projects/p.json', {'id': 'p', 'statistics': {'total_issues': 1}})
        self.put('tasks/p/T1.json', {'id': 'T1', 'status': 'done', 'evidence': ['proof'], 'issue_key': 'A-1',
                                     'epic_key': 'E', 'title': 'Task'})
        self.put('deliveries/T1.json', {'task_id': 'T1', 'delivery_stage': 'implementation'})
        self.put('jira-sync/worked-so-far.json', {'measured_at': '2026-11-22T14:00:00+00:00', 'worked_seconds': {'A-1': 3600}})
        self.epic('E', ['A-1'], True, [{'key': 'A-1', 'projects': ['p'], 'local_status': 'verified_done',
                                        'verification': 'passed', 'evidence': ['proof'], 'task_ids': ['T1']}])
        data = server.build_dashboard(self.root, MODEL)
        self.assertEqual([], data['warnings'])
        self.assertEqual([], data['delivery_warnings'])
        self.assertTrue(data['issues'][0]['verified'])


class ProcessDataWarningTests(Fixture):
    def test_delivery_record_read_failures_are_delivery_warnings_only(self):
        self.put('tasks/p/T1.json', {'id': 'T1'})
        self.put('tasks/p/T2.json', {'id': 'T2'})
        (self.root / 'deliveries').mkdir()
        (self.root / 'deliveries' / 'T1.json').write_text('{broken')
        self.put('deliveries/T2.json', {'delivery_stage': 'shipping'})
        data = server.build_dashboard(self.root, MODEL)
        self.assertIn('deliveries/T1.json: invalid JSON', data['delivery_warnings'])
        self.assertIn('deliveries/T1.json: unsupported or missing delivery_stage', data['delivery_warnings'])
        self.assertIn('deliveries/T2.json: unsupported or missing delivery_stage', data['delivery_warnings'])
        self.assertEqual([], [w for w in data['warnings'] if w.startswith('deliveries/')])

    def test_symlinked_delivery_record_is_a_delivery_warning(self):
        self.put('tasks/p/T1.json', {'id': 'T1'})
        with tempfile.TemporaryDirectory() as outside_dir:
            outside = Path(outside_dir) / 'T1.json'
            outside.write_text(json.dumps({'delivery_stage': 'implementation'}))
            (self.root / 'deliveries').mkdir()
            (self.root / 'deliveries' / 'T1.json').symlink_to(outside)
            data = server.build_dashboard(self.root, MODEL)
        self.assertIn('deliveries/T1.json: symlink/outside data root', data['delivery_warnings'])
        self.assertEqual([], [w for w in data['warnings'] if w.startswith('deliveries/')])
        self.assertEqual('unknown', data['tasks'][0]['delivery_stage'])

    def test_unreadable_worked_so_far_snapshot_is_a_delivery_warning_only(self):
        (self.root / 'jira-sync').mkdir()
        (self.root / 'jira-sync' / 'worked-so-far.json').write_text('{"worked_seconds": {"A-1": NaN}}')
        data = server.build_dashboard(self.root, MODEL)
        self.assertIn('jira-sync/worked-so-far.json: Non-finite JSON number: NaN', data['delivery_warnings'])
        self.assertEqual([], [w for w in data['warnings'] if w.startswith('jira-sync/')])

    def test_authoritative_record_read_failures_stay_in_warnings(self):
        (self.root / 'projects' / 'bad.json').write_text('{broken')
        data = server.build_dashboard(self.root, MODEL)
        self.assertIn('projects/bad.json: invalid JSON', data['warnings'])
        self.assertNotIn('projects/bad.json: invalid JSON', data['delivery_warnings'])


class MalformedFieldTests(Fixture):
    def setUp(self):
        super().setUp()
        self.put('projects.json', {'projects': []})

    def task(self, name='T1', **fields):
        self.put(f'tasks/p/{name}.json', {'id': name, **fields})

    def test_task_issue_key_that_is_a_string_or_list_of_strings_still_links_issues(self):
        self.epic('E', ['A-1', 'A-2'], True, [{'key': 'A-1'}, {'key': 'A-2'}])
        self.task('T1', issue_key='A-1')
        self.task('T2', issue_key=['A-1', 'A-2'])
        data = server.build_dashboard(self.root, MODEL)
        tasks = {t['id']: t for t in data['tasks']}
        issues = {i['key']: i for i in data['issues']}
        self.assertEqual(['A-1'], tasks['T1']['issue_keys'])
        self.assertEqual(['A-1', 'A-2'], tasks['T2']['issue_keys'])
        self.assertEqual(['T1', 'T2'], issues['A-1']['task_ids'])
        self.assertEqual(['T2'], issues['A-2']['task_ids'])
        self.assertEqual([], [w for w in data['warnings'] if 'invalid' in w])

    def test_invalid_issue_key_is_ignored_with_a_warning_and_projected_as_null(self):
        self.epic('E', [], True, [])
        for value in (5, True, {'a': 1}):
            with self.subTest(value=value):
                self.task(issue_key=value)
                data = server.build_dashboard(self.root, MODEL)
                self.assertIn('tasks/p/T1.json: invalid issue_key ignored', data['warnings'])
                self.assertIsNone(data['tasks'][0]['issue_key'])

    def test_invalid_epic_key_is_ignored_with_a_warning_and_projected_as_null(self):
        self.epic('E', [], True, [])
        for value in (5, True, ['E'], {'a': 1}):
            with self.subTest(value=value):
                self.task(epic_key=value)
                data = server.build_dashboard(self.root, MODEL)
                self.assertIn('tasks/p/T1.json: invalid epic_key ignored', data['warnings'])
                self.assertIsNone(data['tasks'][0]['epic_key'])

    def test_absent_or_null_keys_and_string_keys_raise_no_key_warning(self):
        self.epic('E', [], True, [])
        self.task('T1')
        self.task('T2', issue_key=None, epic_key=None)
        self.task('T3', epic_key='E')
        data = server.build_dashboard(self.root, MODEL)
        self.assertEqual([], [w for w in data['warnings'] if 'ignored' in w])
        self.assertEqual('E', next(t for t in data['tasks'] if t['id'] == 'T3')['epic_key'])

    def test_non_string_task_status_is_unknown_with_a_warning_even_when_linked_to_an_issue(self):
        self.epic('E', ['A-1'], True, [{'key': 'A-1'}])
        for value in (['done'], 5, None, {'a': 1}):
            with self.subTest(value=value):
                self.task(status=value, issue_key='A-1')
                data = server.build_dashboard(self.root, MODEL)
                self.assertIn('tasks/p/T1.json: invalid task status ignored', data['warnings'])
                self.assertEqual('unknown', data['tasks'][0]['status'])
                self.assertEqual({'unknown': 1}, data['issues'][0]['task_execution']['counts'])
                self.assertFalse(data['tasks'][0]['evidenced'])

    def test_unrecognised_string_status_stays_verbatim_without_a_warning(self):
        self.task(status='weird')
        data = server.build_dashboard(self.root, MODEL)
        self.assertEqual('weird', data['tasks'][0]['status'])
        self.assertEqual([], data['warnings'])

    def test_empty_project_id_in_an_issue_is_dropped_with_the_existing_warning(self):
        self.epic('E', ['A-1'], True, [{'key': 'A-1', 'projects': ['', 'p']}])
        data = server.build_dashboard(self.root, MODEL)
        self.assertIn('Invalid project identifier ignored', data['warnings'])
        self.assertEqual(['p'], data['issues'][0]['projects'])
        self.assertEqual(['p'], [project['id'] for project in data['projects']])

    def test_non_object_scope_is_reported_and_leaves_the_epic_incomplete(self):
        for scope in ([], None, 'text', 5):
            with self.subTest(scope=scope):
                self.put('epics/E/scope.json', scope)
                self.put('epics/E/issues.json', [])
                data = server.build_dashboard(self.root, MODEL)
                self.assertIn('epics/E/scope.json: scope is not a JSON object', data['warnings'])
                self.assertEqual(['E'], [e['key'] for e in data['epics']])
                self.assertFalse(data['epics'][0]['scope_complete'])
                self.assertIsNone(data['totals']['percent'])

    def test_unreadable_scope_gives_only_its_read_warning_and_stays_incomplete(self):
        scope = self.root / 'epics' / 'E' / 'scope.json'
        scope.parent.mkdir(parents=True)
        self.put('epics/E/issues.json', [])
        with tempfile.TemporaryDirectory() as outside_dir:
            target = Path(outside_dir) / 'scope.json'
            target.write_text('{"epic_key": "E"}')
            cases = {'symlink': ('symlink/outside data root', lambda: scope.symlink_to(target)),
                     'over 4 MB': ('exceeds 4 MB limit', lambda: scope.write_text(' ' * 4_000_001)),
                     'invalid JSON': ('invalid JSON', lambda: scope.write_text('{broken'))}
            for name, (reason, create) in cases.items():
                with self.subTest(name):
                    scope.unlink(missing_ok=True)
                    create()
                    data = server.build_dashboard(self.root, MODEL)
                    self.assertIn(f'epics/E/scope.json: {reason}', data['warnings'])
                    self.assertNotIn('epics/E/scope.json: scope is not a JSON object', data['warnings'])
                    self.assertFalse(data['epics'][0]['scope_complete'])

    def test_task_issue_key_list_without_a_resolved_issue_is_projected_unmapped_or_unresolved(self):
        self.epic('E', [], True, [])
        self.task('T1', issue_key=[])
        self.task('T2', issue_key=['X-9'])
        data = server.build_dashboard(self.root, MODEL)
        tasks = {t['id']: t for t in data['tasks']}
        self.assertEqual('unmapped', tasks['T1']['mapping_kind'])
        self.assertEqual('unresolved', tasks['T2']['mapping_kind'])
        self.assertIn('T2: unresolved issue mapping X-9', data['warnings'])

    def test_object_scope_raises_no_scope_warning(self):
        self.epic('E', [], True, [])
        self.assertEqual([], server.build_dashboard(self.root, MODEL)['warnings'])


class HandlerTests(Fixture):
    def setUp(self):
        super().setUp()
        quiet_log = patch.object(server.Handler, 'log_message')
        quiet_log.start()
        self.addCleanup(quiet_log.stop)
        self.httpd =server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.conn = HTTPConnection('127.0.0.1', self.httpd.server_port)

    def tearDown(self):
        self.conn.close()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        super().tearDown()

    def get(self, path):
        self.conn.request('GET', path)
        response = self.conn.getresponse()
        return response.status, response.read(), response.getheaders()

    def test_health_and_static_allowlist_carry_security_headers(self):
        with patch.object(server, 'ROOT', self.root):
            (self.root / 'static').mkdir()
            (self.root / 'static' / 'index.html').write_text('hello')
            status, body, headers = self.get('/healthz')
            self.assertEqual(200, status)
            self.assertEqual({'status': 'ok'}, json.loads(body))
            self.assertIn(('X-Content-Type-Options', 'nosniff'), headers)
            self.assertIn(('Content-Security-Policy', CSP), headers)
            self.assertEqual((200, b'hello'), self.get('/')[0:2])
            self.assertEqual(404, self.get('/../server.py')[0])

    def test_path_outside_the_static_allowlist_is_a_not_found_response_that_is_not_cached(self):
        with patch.object(server, 'ROOT', self.root):
            status, body, headers = self.get('/missing-file.js')
        self.assertEqual(404, status)
        self.assertEqual({'error': {'code': 'not_found', 'message': 'Not found'}}, json.loads(body))
        self.assertIn(('Cache-Control', 'no-store'), headers)
        self.assertIn(('X-Content-Type-Options', 'nosniff'), headers)

    def test_overflowing_integer_literal_in_a_record_is_served_with_a_warning(self):
        literal = '1' + '0' * 400
        (self.root / 'epics' / 'E').mkdir()
        (self.root / 'epics' / 'E' / 'scope.json').write_text('{"epic_key": "E"}')
        (self.root / 'epics' / 'E' / 'issues.json').write_text('[{"key": "A-1", "actual_machine_hours": %s}]' % literal)
        with patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root)}):
            status, body, _ = self.get('/api/dashboard')
        self.assertEqual(200, status)
        self.assertIn(f'epics/E/issues.json: Non-finite JSON number: {literal}', json.loads(body)['warnings'])

    def test_dashboard_answers_200_when_a_status_round_tick_has_invalid_missing_entries(self):
        self.put('sessions/s-1.json', {'session_id': 's-1', 'project': 'p', 'role': 'worker'})
        self.put('tasks/p/T1.json', {'id': 'T1', 'status': 'in_progress', 'owner_session_id': 's-1'})
        self.put('status-rounds/bad-tick.json', {'type': 'status_round_tick', 'collect': {
            'slot': '2026-12-01T12:00:00Z', 'missing': [{'project': ['p'], 'session_id': 's-1'}]}})
        with patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root)}):
            status, body, _ = self.get('/api/dashboard')
        data = json.loads(body)
        self.assertEqual(200, status)
        self.assertIn('status-rounds/bad-tick.json: invalid missing entries', data['warnings'])
        self.assertIsNone(data['tasks'][0]['orphan_risk'])

    def test_api_validation_and_modes(self):
        self.epic('E', [], True, [])
        with patch.object(server, 'ROOT', self.root), patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root)}):
            status, body, _ = self.get('/api/dashboard?low=3&likely=2')
            self.assertEqual(400, status)
            self.assertEqual('invalid_request', json.loads(body)['error']['code'])
            self.assertEqual(400, self.get('/api/dashboard?mode=wat')[0])
            status, body, _ = self.get('/api/dashboard?mode=live')
            self.assertEqual(200, status)
            self.assertEqual('live', json.loads(body)['mode'])

    def test_mutation_methods_are_rejected(self):
        for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            self.conn.request(method, '/api/dashboard')
            response = self.conn.getresponse()
            body = json.loads(response.read())
            self.assertEqual(405, response.status)
            self.assertEqual('read_only', body['error']['code'])

    def test_requests_never_create_or_change_a_file_under_the_data_root(self):
        self.epic('E', ['A-1'], True, [{'key': 'A-1'}])
        self.put('tasks/p/T1.json', {'id': 'T1'})
        before = self.tree_state()
        with patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root)}):
            self.get('/api/dashboard')
            self.get('/healthz')
            for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
                self.conn.request(method, '/api/dashboard', body=b'{"x": 1}')
                self.conn.getresponse().read()
        self.assertEqual(before, self.tree_state())

    def test_unparsable_or_out_of_range_model_values_are_the_model_range_error(self):
        with patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root)}):
            for query in ('low=abc', 'likely=x', 'high=1e999', 'low=nan', 'review_multiplier=0.5', 'low=3&likely=2'):
                with self.subTest(query=query):
                    status, body, _ = self.get('/api/dashboard?' + query)
                    self.assertEqual(400, status)
                    self.assertEqual({'error': {'code': 'invalid_request', 'message': MODEL_RANGE_MESSAGE}}, json.loads(body))

    def served_dashboard(self):
        with patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root)}):
            status, body, _ = self.get('/api/dashboard')
        self.assertEqual(200, status)
        return json.loads(body)

    def huge_issue(self, key, **extra):
        return {'key': key, 'agent_estimate_hours': HUGE_RANGE, **extra}

    def verified_huge_issue(self, key, **extra):
        return self.huge_issue(key, local_status='verified_done', verification='passed', evidence=['x'], **extra)

    def assertOverflowWarningOnce(self, data):
        self.assertEqual([OVERFLOW_WARNING], [w for w in data['delivery_warnings'] if w == OVERFLOW_WARNING])
        self.assertNotIn(OVERFLOW_WARNING, data['warnings'])

    def assertNoOverflowWarning(self, data):
        self.assertNotIn(OVERFLOW_WARNING, data['delivery_warnings'])
        self.assertNotIn(OVERFLOW_WARNING, data['warnings'])

    def test_estimates_summing_beyond_the_float_range_are_served_as_null_with_one_delivery_warning(self):
        self.epic('E', ['A-1', 'A-2'], True, [self.huge_issue('A-1'), self.huge_issue('A-2')])
        data = self.served_dashboard()
        self.assertIsNone(data['totals']['estimate'])
        self.assertOverflowWarningOnce(data)

    def test_measured_hours_summing_beyond_the_float_range_leave_the_estimates_as_numbers(self):
        self.epic('E', ['A-1', 'A-2'], True, [
            {'key': 'A-1', 'agent_estimate_hours': SMALL_RANGE, 'actual_machine_hours': HUGE},
            {'key': 'A-2', 'agent_estimate_hours': SMALL_RANGE, 'actual_machine_hours': HUGE}])
        data = self.served_dashboard()
        totals = data['totals']
        self.assertIsNone(totals['actual_machine_hours'])
        self.assertEqual(2, totals['measured_issues'])
        self.assertEqual({'low': 2.0, 'likely': 4.0, 'high': 6.0}, totals['estimate'])
        self.assertEqual({'low': 2.0, 'likely': 4.0, 'high': 6.0}, totals['remaining_estimate'])
        self.assertOverflowWarningOnce(data)

    def test_overflowing_estimate_is_null_while_the_remaining_estimate_stays_finite(self):
        self.epic('E', ['A-1', 'A-2', 'A-3'], True, [
            self.verified_huge_issue('A-1'), self.verified_huge_issue('A-2'),
            {'key': 'A-3', 'agent_estimate_hours': SMALL_RANGE}])
        data = self.served_dashboard()
        self.assertIsNone(data['totals']['estimate'])
        self.assertEqual(SMALL_RANGE_FLOATS, data['totals']['remaining_estimate'])
        self.assertOverflowWarningOnce(data)

    def test_project_progress_estimate_is_null_while_its_allocated_estimate_stays_finite(self):
        self.epic('E', ['A-1', 'A-2'], True, [self.huge_issue('A-1', projects=['a', 'b']),
                                              self.huge_issue('A-2', projects=['a', 'b'])])
        data = self.served_dashboard()
        project = next(p for p in data['projects'] if p['id'] == 'a')
        self.assertIsNone(project['progress']['estimate'])
        self.assertEqual(HUGE_RANGE, project['allocated_estimate'])
        self.assertOverflowWarningOnce(data)

    def test_project_allocation_beyond_the_float_range_is_null(self):
        self.epic('E', ['A-1', 'A-2'], True, [self.huge_issue('A-1', projects=['a']), self.huge_issue('A-2', projects=['a'])])
        self.epic('F', ['B-1'], True, [{'key': 'B-1', 'agent_estimate_hours': SMALL_RANGE, 'projects': ['b']}])
        data = self.served_dashboard()
        projects = {p['id']: p for p in data['projects']}
        self.assertIsNone(projects['a']['allocated_estimate'])
        self.assertEqual(SMALL_RANGE_FLOATS, projects['b']['allocated_estimate'])
        self.assertOverflowWarningOnce(data)

    def test_a_range_is_null_as_a_whole_when_only_one_of_its_keys_overflows(self):
        high_only = {'low': 1, 'likely': 2, 'high': HUGE}
        self.epic('E', ['A-1', 'A-2'], True, [{'key': 'A-1', 'agent_estimate_hours': high_only},
                                              {'key': 'A-2', 'agent_estimate_hours': high_only}])
        data = self.served_dashboard()
        self.assertIsNone(data['totals']['estimate'])
        self.assertIsNone(data['totals']['remaining_estimate'])
        self.assertOverflowWarningOnce(data)

    def test_epic_progress_nulls_only_the_epic_whose_sums_overflow(self):
        self.epic('E1', ['A-1', 'A-2'], True, [self.huge_issue('A-1'), self.huge_issue('A-2')])
        self.epic('E2', ['B-1'], True, [{'key': 'B-1', 'agent_estimate_hours': SMALL_RANGE, 'actual_machine_hours': 1}])
        data = self.served_dashboard()
        epics = {e['key']: e['progress'] for e in data['epics']}
        self.assertIsNone(epics['E1']['estimate'])
        self.assertIsNone(epics['E1']['remaining_estimate'])
        self.assertEqual(SMALL_RANGE_FLOATS, epics['E2']['estimate'])
        self.assertEqual(1.0, epics['E2']['actual_machine_hours'])
        self.assertOverflowWarningOnce(data)

    def test_the_warning_appears_once_when_totals_epics_and_projects_all_overflow(self):
        self.epic('E1', ['A-1', 'A-2'], True, [self.huge_issue('A-1', projects=['a'], actual_machine_hours=HUGE),
                                               self.huge_issue('A-2', projects=['a'], actual_machine_hours=HUGE)])
        self.epic('E2', ['B-1', 'B-2'], True, [self.huge_issue('B-1', projects=['b']), self.huge_issue('B-2', projects=['b'])])
        self.assertOverflowWarningOnce(self.served_dashboard())

    def test_counts_beside_null_totals_are_unchanged(self):
        self.epic('E', ['A-1', 'A-2'], True, [self.verified_huge_issue('A-1', actual_machine_hours=HUGE),
                                              self.huge_issue('A-2', actual_machine_hours=HUGE)])
        totals = self.served_dashboard()['totals']
        self.assertEqual(2, totals['known_issues'])
        self.assertEqual(1, totals['verified_issues'])
        self.assertEqual(2, totals['explicit_estimates'])
        self.assertEqual(2, totals['measured_issues'])
        self.assertEqual('Complete enumerated issue scope', totals['estimate_basis'])
        self.assertEqual(50.0, totals['percent'])
        self.assertEqual({'verified_done': 1, 'pending': 1}, totals['status_counts'])

    def test_whole_number_measured_hours_summing_beyond_the_float_range_are_served_as_null(self):
        whole_number_hours = 10 ** 308
        self.epic('E', ['A-1', 'A-2'], True, [{'key': 'A-1', 'actual_machine_hours': whole_number_hours},
                                              {'key': 'A-2', 'actual_machine_hours': whole_number_hours}])
        self.assertIn('1' + '0' * 308, (self.root / 'epics' / 'E' / 'issues.json').read_text())
        data = self.served_dashboard()
        self.assertIsNone(data['totals']['actual_machine_hours'])
        self.assertEqual(2, data['totals']['measured_issues'])
        self.assertOverflowWarningOnce(data)

    def test_decimal_measured_hours_beside_overflowing_whole_numbers_are_null_in_any_order(self):
        hours = [10 ** 308, 10 ** 308, 1.5]
        for decimal_position in range(len(hours)):
            arrangement = hours[:]
            arrangement.insert(decimal_position, arrangement.pop())
            with self.subTest(decimal_position=decimal_position):
                keys = [f'A-{n}' for n in range(len(arrangement))]
                self.epic('E', keys, True, [{'key': key, 'actual_machine_hours': value}
                                            for key, value in zip(keys, arrangement)])
                data = self.served_dashboard()
                self.assertIsNone(data['totals']['actual_machine_hours'])
                self.assertEqual(3, data['totals']['measured_issues'])
                self.assertOverflowWarningOnce(data)

    def test_whole_number_and_decimal_measured_hours_still_sum_to_their_finite_total(self):
        self.epic('E', ['A-1', 'A-2'], True, [{'key': 'A-1', 'actual_machine_hours': 3},
                                              {'key': 'A-2', 'actual_machine_hours': 1.5}])
        data = self.served_dashboard()
        self.assertEqual(4.5, data['totals']['actual_machine_hours'])
        self.assertNoOverflowWarning(data)

    def test_small_whole_number_measured_hours_are_summed_without_the_overflow_warning(self):
        self.epic('E', ['A-1', 'A-2'], True, [{'key': 'A-1', 'actual_machine_hours': 3},
                                              {'key': 'A-2', 'actual_machine_hours': 5}])
        data = self.served_dashboard()
        self.assertEqual(8, data['totals']['actual_machine_hours'])
        self.assertNoOverflowWarning(data)

    def test_finite_sums_are_served_unchanged_without_the_overflow_warning(self):
        self.epic('E', ['A-1', 'A-2'], True, [
            {'key': 'A-1', 'agent_estimate_hours': SMALL_RANGE, 'actual_machine_hours': 1.5},
            {'key': 'A-2', 'agent_estimate_hours': SMALL_RANGE, 'actual_machine_hours': 2}])
        data = self.served_dashboard()
        self.assertEqual({'low': 2.0, 'likely': 4.0, 'high': 6.0}, data['totals']['estimate'])
        self.assertEqual(3.5, data['totals']['actual_machine_hours'])
        self.assertNoOverflowWarning(data)

    def test_empty_selection_and_missing_measurement_are_null_without_the_overflow_warning(self):
        self.epic('E', [], True, [])
        self.epic('F', ['A-1'], True, [{'key': 'A-1', 'agent_estimate_hours': SMALL_RANGE}])
        data = self.served_dashboard()
        empty = next(e for e in data['epics'] if e['key'] == 'E')['progress']
        self.assertIsNone(empty['estimate'])
        self.assertIsNone(empty['actual_machine_hours'])
        self.assertIsNone(data['totals']['actual_machine_hours'])
        self.assertNoOverflowWarning(data)

    def test_no_issues_at_all_gives_null_totals_without_the_overflow_warning(self):
        data = self.served_dashboard()
        self.assertIsNone(data['totals']['estimate'])
        self.assertIsNone(data['totals']['actual_machine_hours'])
        self.assertNoOverflowWarning(data)

    def test_unknown_mode_is_an_invalid_request(self):
        status, body, _ = self.get('/api/dashboard?mode=wat')
        self.assertEqual(400, status)
        self.assertEqual({'error': {'code': 'invalid_request', 'message': 'Unknown mode'}}, json.loads(body))

    def test_unexpected_projection_failure_is_a_generic_server_error_without_detail(self):
        for failure in (ValueError('secret /data/epics detail'), TypeError('unhashable secret'), KeyError('secret')):
            with self.subTest(failure=type(failure).__name__), \
                    patch.object(server, 'build_dashboard', side_effect=failure):
                status, body, headers = self.get('/api/dashboard')
                self.assertEqual(500, status)
                self.assertEqual({'error': {'code': 'internal_error', 'message': 'Dashboard data could not be read'}}, json.loads(body))
                self.assertNotIn(b'secret', body)
                self.assertIn(('Cache-Control', 'no-store'), headers)

    def test_overflowing_number_literal_in_a_record_is_a_warning_not_a_failed_snapshot(self):
        (self.root / 'projects' / 'big.json').write_text('{"statistics": {"total_issues": 1e400}}')
        with patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root)}):
            status, body, _ = self.get('/api/dashboard')
        self.assertEqual(200, status)
        self.assertIn('projects/big.json: Non-finite JSON number: 1e400', json.loads(body)['warnings'])

    def test_library_generated_errors_use_the_structured_body_and_security_headers(self):
        cases = {
            'HEAD': (b'HEAD / HTTP/1.1\r\nHost: x\r\n\r\n', 501, 'unsupported_method', 'Unsupported method'),
            'OPTIONS': (b'OPTIONS / HTTP/1.1\r\nHost: x\r\n\r\n', 501, 'unsupported_method', 'Unsupported method'),
            'malformed request line': (b'GARBAGE\r\n\r\n', 400, 'bad_request', 'Bad request'),
            'over-long request line': (b'GET /' + b'a' * 70000 + b' HTTP/1.1\r\n\r\n', 414, 'bad_request', 'Bad request'),
            'over-long header line': (b'GET / HTTP/1.1\r\nX: ' + b'a' * 70000 + b'\r\n\r\n', 431, 'bad_request', 'Bad request'),
            'unsupported protocol version': (b'GET / HTTP/9.9\r\n\r\n', 505, 'internal_error', 'Request failed'),
        }
        for name, (request, status, code, message) in cases.items():
            with self.subTest(name):
                if name in UNPARSABLE_REQUESTS and sys.version_info < (3, 13):
                    self.skipTest('http.server before 3.13 (verified on 3.11) answers an unparsable request as HTTP/0.9, with no status line or headers; the pinned image runs 3.13')
                response = self.raw_exchange(request)
                self.assertEqual(status, response['status'])
                self.assertEqual('application/json; charset=utf-8', response['headers']['content-type'])
                self.assertEqual('no-store', response['headers']['cache-control'])
                self.assertEqual('nosniff', response['headers']['x-content-type-options'])
                self.assertEqual(CSP, response['headers']['content-security-policy'])
                if request.startswith(b'HEAD'):
                    self.assertEqual(b'', response['body'])
                else:
                    self.assertEqual({'error': {'code': code, 'message': message}}, json.loads(response['body']))
                    self.assertEqual(len(response['body']), int(response['headers']['content-length']))

    def tree_state(self):
        return {str(path.relative_to(self.root)): (path.stat().st_mtime_ns, path.stat().st_size) if path.is_file() else None
                for path in sorted(self.root.rglob('*'))}

    def raw_exchange(self, request):
        with socket.create_connection(('127.0.0.1', self.httpd.server_port), timeout=5) as connection:
            connection.sendall(request)
            received = b''
            while chunk := connection.recv(65536):
                received += chunk
        head, _, body = received.partition(b'\r\n\r\n')
        status_line, *header_lines = head.decode('latin-1').split('\r\n')
        headers = {name.lower(): value.strip() for name, _, value in (line.partition(':') for line in header_lines)}
        return {'status': int(status_line.split()[1]), 'headers': headers, 'body': body}


class ContextApiTests(Fixture):
    RAW_FAILURE = "[Errno 13] Permission denied: '/data/decisions/T1/g1.json'"
    NODE_MESSAGE = 'Query parameter node must be task:<id> or issue:<key>'

    def setUp(self):
        super().setUp()
        quiet_log = patch.object(server.Handler, 'log_message')
        quiet_log.start()
        self.addCleanup(quiet_log.stop)
        self.httpd = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.conn = HTTPConnection('127.0.0.1', self.httpd.server_port)
        environment = patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root)})
        environment.start()
        self.addCleanup(environment.stop)
        self.put('tasks/p/T1.json', {'id': 'T1', 'project': 'p', 'status': 'in_progress', 'depends_on': ['GHOST']})
        self.put('decisions/T1/g1.json', {'decision_type': 'g1', 'verdict': 'approved', 'rationale': 'Scope accepted'})

    def tearDown(self):
        self.conn.close()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        super().tearDown()

    def get(self, path):
        self.conn.request('GET', path)
        response = self.conn.getresponse()
        return response.status, response.read(), dict(response.getheaders())

    def tree_state(self):
        return {str(path.relative_to(self.root)): path.read_bytes() for path in sorted(self.root.rglob('*')) if path.is_file()}

    def test_a_known_node_is_served_with_its_pack_the_mode_and_the_security_headers(self):
        status, body, headers = self.get('/api/context?node=task:T1')
        pack = json.loads(body)
        self.assertEqual(200, status)
        self.assertEqual(('live', 'task:T1'), (pack['mode'], pack['node']['id']))
        self.assertEqual(['decision:T1/g1'], [decision['id'] for decision in pack['decisions']])
        self.assertEqual('application/json; charset=utf-8', headers['Content-Type'])
        self.assertEqual('no-store', headers['Cache-Control'])
        self.assertEqual('nosniff', headers['X-Content-Type-Options'])
        self.assertEqual(CSP, headers['Content-Security-Policy'])

    def test_a_graph_placeholder_is_served_with_its_unresolved_status(self):
        status, body, _ = self.get('/api/context?node=task:GHOST')
        self.assertEqual((200, 'unresolved'), (status, json.loads(body)['node']['status']))

    def test_an_unknown_node_is_not_found_with_the_frozen_body(self):
        status, body, _ = self.get('/api/context?node=task:nothing')
        self.assertEqual((404, {'error': {'code': 'not_found', 'message': 'Context node not found'}}), (status, json.loads(body)))

    def test_a_missing_repeated_or_malformed_node_is_an_invalid_request_with_the_frozen_message(self):
        cases = ('/api/context', '/api/context?node=', '/api/context?node=task:T1&node=task:T1', '/api/context?node=T1',
                 '/api/context?node=epic:E', '/api/context?node=task:', '/api/context?node=task:-x', '/api/context?node=task:a/b',
                 '/api/context?node=task:' + 'a' * 129, '/api/context?node=task:T1%0A')
        for path in cases:
            with self.subTest(path=path):
                status, body, _ = self.get(path)
                self.assertEqual((400, {'error': {'code': 'invalid_request', 'message': self.NODE_MESSAGE}}), (status, json.loads(body)))

    def test_a_node_of_the_longest_allowed_identifier_is_accepted(self):
        self.assertEqual(404, self.get('/api/context?node=issue:' + 'a' * 128)[0])

    def test_an_unknown_mode_is_rejected_with_the_message_of_the_dashboard_route(self):
        status, body, _ = self.get('/api/context?node=task:T1&mode=wat')
        _, dashboard_body, _ = self.get('/api/dashboard?mode=wat')
        self.assertEqual(400, status)
        self.assertEqual(json.loads(dashboard_body)['error'], json.loads(body)['error'])

    def test_demo_mode_reads_the_demo_directory_and_not_the_mailbox_root(self):
        demo = Path(self.temp.name) / 'checkout'
        (demo / 'demo' / 'tasks' / 'p').mkdir(parents=True)
        (demo / 'demo' / 'tasks' / 'p' / 'D1.json').write_text(json.dumps({'id': 'D1', 'project': 'p'}))
        with patch.object(server, 'ROOT', demo):
            demo_status, demo_body, _ = self.get('/api/context?node=task:D1&mode=demo')
            live_status, _, _ = self.get('/api/context?node=task:D1&mode=live')
        self.assertEqual((200, 'demo', 404), (demo_status, json.loads(demo_body)['mode'], live_status))

    def test_mutating_methods_are_rejected_as_read_only(self):
        for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            with self.subTest(method=method):
                self.conn.request(method, '/api/context?node=task:T1', body=b'{"x": 1}')
                response = self.conn.getresponse()
                self.assertEqual((405, 'read_only'), (response.status, json.loads(response.read())['error']['code']))

    def test_requests_leave_the_mailbox_tree_byte_identical(self):
        before = self.tree_state()
        for path in ('/api/context?node=task:T1', '/api/context?node=task:nothing', '/api/context?node=bad'):
            self.get(path)
        self.conn.request('POST', '/api/context?node=task:T1', body=b'{}')
        self.conn.getresponse().read()
        self.assertEqual(before, self.tree_state())

    def test_an_unexpected_failure_is_the_fixed_message_without_the_raw_text(self):
        with patch.object(server, 'read_json', side_effect=OSError(self.RAW_FAILURE)):
            status, body, _ = self.get('/api/context?node=task:T1')
        self.assertEqual((500, {'error': {'code': 'internal_error', 'message': 'Context data could not be read'}}), (status, json.loads(body)))
        for raw in ('Permission denied', '/data/decisions', 'Errno', 'Traceback'):
            self.assertNotIn(raw, body.decode())

    def test_a_failure_while_building_the_pack_is_the_fixed_message_without_the_raw_text(self):
        failure = RuntimeError('Traceback (most recent call last): File "/data/server.py", line 1')
        with patch.object(server, 'context_for', side_effect=failure):
            status, body, _ = self.get('/api/context?node=task:T1')
        self.assertEqual((500, 'Context data could not be read'), (status, json.loads(body)['error']['message']))
        self.assertNotIn('Traceback', body.decode())
        self.assertNotIn('/data/server.py', body.decode())

    def test_a_pack_that_cannot_be_serialised_without_non_finite_numbers_is_the_fixed_failure(self):
        with patch.object(server, 'context_for', return_value={'bad': float('nan')}):
            status, body, _ = self.get('/api/context?node=task:T1')
        self.assertEqual((500, 'internal_error'), (status, json.loads(body)['error']['code']))


class ContextCompositionTests(Fixture):
    def test_context_for_returns_the_pack_of_a_known_node_and_none_for_an_unknown_one(self):
        self.put('tasks/p/T1.json', {'id': 'T1', 'project': 'p'})
        self.assertEqual('task:T1', server.context_for(self.root, 'task:T1')['node']['id'])
        self.assertIsNone(server.context_for(self.root, 'task:nothing'))

    def test_parse_node_returns_the_single_valid_value_and_refuses_anything_else(self):
        self.assertEqual('issue:A-1', server.parse_node({'node': ['issue:A-1']}))
        for query in ({}, {'node': []}, {'node': ['task:a', 'task:b']}, {'node': ['nope']}, {'node': ['task:a b']}):
            with self.subTest(query=query):
                with self.assertRaises(server.InvalidRequest) as refusal:
                    server.parse_node(query)
                self.assertEqual('Query parameter node must be task:<id> or issue:<key>', str(refusal.exception))

    def test_mode_root_is_the_demo_directory_for_demo_and_the_mailbox_root_otherwise(self):
        with patch.dict(os.environ, {'MAILBOX_ROOT': '/mailbox'}), patch.object(server, 'ROOT', Path('/checkout')):
            self.assertEqual((Path('/checkout/demo'), Path('/mailbox')), (server.mode_root('demo'), server.mode_root('live')))
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(Path('/data'), server.mode_root('live'))

    def test_importing_server_does_not_import_the_context_graph(self):
        checkout = Path(server.__file__).resolve().parent
        probe = 'import sys, server, dispatch_gate; sys.exit(1 if "context_graph" in sys.modules else 0)'
        result = subprocess.run([sys.executable, '-B', '-c', probe], cwd=checkout, capture_output=True, text=True)
        self.assertEqual((0, ''), (result.returncode, result.stderr))

    def test_the_dashboard_is_the_same_with_and_without_the_records_only_the_context_graph_reads(self):
        self.put('tasks/p/T1.json', {'id': 'T1', 'project': 'p', 'owner_session_id': 's-1', 'g1_decision': 'decisions/T1/g1.json'})
        without = server.build_dashboard(self.root)
        self.put('decisions/T1/g1.json', {'verdict': 'approved'})
        self.put('outbox/p/m.json', {'id': 'm', 'type': 'review_request', 'task_id': 'T1'})
        self.put('reports/p/r.json', {'task_id': 'T1'})
        self.put('dispatch-gates/T1/rc.json', {'task_id': 'T1', 'operation': 'dispatch', 'allowed': True})
        self.put('sessions/s-1.json', {'session_id': 's-1'})
        with_records = server.build_dashboard(self.root)
        without.pop('generated_at'), with_records.pop('generated_at')
        self.assertEqual(without, with_records)


import re  # noqa: E402
from datetime import datetime  # noqa: E402  imported here so the lines of the existing tests keep their numbers

import delivery_process  # noqa: E402

try:
    from factory_fixture import CANCELLED, COMPLETE, write_mailbox  # noqa: E402
except ModuleNotFoundError:  # run as tests.test_server from the repository root
    from tests.factory_fixture import CANCELLED, COMPLETE, write_mailbox  # noqa: E402


class FactoryApiTests(Fixture):
    FACTORY_KEYS = {'generated_at', 'mode', 'warnings', 'stations', 'lanes', 'boxes', 'events'}
    LANE_KEYS = {'session_id', 'project', 'session_name', 'agent_id', 'registered_status', 'last_seen_at', 'last_status', 'incidents', 'unresponsive'}
    BOX_KEYS = {'task_id', 'title', 'project', 'session_id', 'stage', 'issue_keys'}
    EVENT_KEYS = {'id', 'at', 'task_id', 'kind', 'stage', 'gate'}
    RAW_FAILURE = ('Traceback (most recent call last):\n  File "/app/factory_floor.py", line 88, in build_factory\n'
                   "PermissionError: [Errno 13] Permission denied: '/data/deliveries/T-STATION-1.json'")
    RAW_FRAGMENTS = ('Traceback', '/app/factory_floor.py', '/data/deliveries', 'Permission denied', 'PermissionError', 'Errno')
    FIXED_FAILURE = {'error': {'code': 'internal_error', 'message': 'Factory data could not be read'}}

    def setUp(self):
        super().setUp()
        quiet_log = patch.object(server.Handler, 'log_message')
        quiet_log.start()
        self.addCleanup(quiet_log.stop)
        self.httpd = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.conn = HTTPConnection('127.0.0.1', self.httpd.server_port)
        environment = patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root)})
        environment.start()
        self.addCleanup(environment.stop)
        write_mailbox(self.root)

    def tearDown(self):
        self.conn.close()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        super().tearDown()

    def get(self, path):
        self.conn.request('GET', path)
        response = self.conn.getresponse()
        return response.status, response.read(), dict(response.getheaders())

    def tree_state(self):
        return {str(path.relative_to(self.root)): (path.stat().st_mtime_ns, path.read_bytes() if path.is_file() else None)
                for path in sorted(self.root.rglob('*'))}

    def assert_security_headers(self, headers, content_type):
        self.assertEqual(content_type, headers['Content-Type'])
        self.assertEqual('no-store', headers['Cache-Control'])
        self.assertEqual('nosniff', headers['X-Content-Type-Options'])
        self.assertEqual(CSP, headers['Content-Security-Policy'])

    def test_the_route_answers_the_frozen_shape_with_the_security_headers(self):
        status, body, headers = self.get('/api/factory')
        payload = json.loads(body)
        self.assertEqual(200, status)
        self.assert_security_headers(headers, 'application/json; charset=utf-8')
        self.assertEqual(self.FACTORY_KEYS, set(payload))
        self.assertEqual('live', payload['mode'])
        self.assertIsNotNone(datetime.fromisoformat(payload['generated_at']).utcoffset())
        self.assertEqual(['investigating', 'implementation', 'review', 'verification'], payload['stations'])
        self.assertEqual([], payload['warnings'])
        self.assertEqual(['sess-alpha', 'sess-beta'], [lane['session_id'] for lane in payload['lanes']])
        for name, keys in (('lanes', self.LANE_KEYS), ('boxes', self.BOX_KEYS), ('events', self.EVENT_KEYS)):
            self.assertTrue(payload[name])
            for item in payload[name]:
                self.assertEqual(keys, set(item))

    def test_the_boxes_list_no_cancelled_task_that_never_completed(self):
        payload = json.loads(self.get('/api/factory')[1])
        box_ids = [box['task_id'] for box in payload['boxes']]
        self.assertNotIn(CANCELLED, box_ids)
        self.assertNotIn(CANCELLED, [event['task_id'] for event in payload['events']])
        self.assertIn(COMPLETE, box_ids)

    def test_demo_mode_reads_the_demo_directory_and_answers_mode_demo(self):
        checkout = Path(self.temp.name) / 'checkout'
        (checkout / 'demo' / 'sessions').mkdir(parents=True)
        (checkout / 'demo' / 'sessions' / 'w.json').write_text(json.dumps({'session_id': 'demo-session', 'project': 'demo-project', 'role': 'worker'}))
        with patch.object(server, 'ROOT', checkout):
            demo_status, demo_body, _ = self.get('/api/factory?mode=demo')
            live_status, live_body, _ = self.get('/api/factory?mode=live')
        demo, live = json.loads(demo_body), json.loads(live_body)
        self.assertEqual((200, 'demo', ['demo-session'], [], []), (demo_status, demo['mode'], [lane['session_id'] for lane in demo['lanes']],
                                                                 demo['boxes'], demo['events']))
        self.assertEqual((200, 'live', ['sess-alpha', 'sess-beta']), (live_status, live['mode'], [lane['session_id'] for lane in live['lanes']]))

    def test_an_invalid_mode_is_rejected_with_the_message_of_the_dashboard_route(self):
        status, body, headers = self.get('/api/factory?mode=wat')
        _, dashboard_body, _ = self.get('/api/dashboard?mode=wat')
        self.assertEqual(400, status)
        self.assertEqual({'error': {'code': 'invalid_request', 'message': 'Unknown mode'}}, json.loads(body))
        self.assertEqual(json.loads(dashboard_body), json.loads(body))
        self.assert_security_headers(headers, 'application/json; charset=utf-8')

    def test_factory_route_rejects_mutating_methods(self):
        for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            with self.subTest(method=method):
                self.conn.request(method, '/api/factory', body=b'{"x": 1}')
                response = self.conn.getresponse()
                body = json.loads(response.read())
                self.assertEqual((405, {'error': {'code': 'read_only', 'message': 'This dashboard is read-only'}}), (response.status, body))
                self.assert_security_headers(dict(response.getheaders()), 'application/json; charset=utf-8')

    def test_factory_route_leaves_the_mailbox_tree_unchanged(self):
        before = self.tree_state()
        self.assertEqual(200, self.get('/api/factory')[0])
        self.assertEqual(400, self.get('/api/factory?mode=wat')[0])
        self.conn.request('POST', '/api/factory', body=b'{}')
        self.conn.getresponse().read()
        self.assertEqual(before, self.tree_state())


    def put_worker_incident(self, number, detector='worker_unresponsive', subject='proj-alpha/sess-alpha', **changes):
        incident_id = incident_uuid(number)
        self.put(f'incidents/{incident_id}/opened.json', incident_record(incident_id, detector=detector, subject=subject, **changes))
        return incident_id

    def lane_incidents(self):
        lanes = json.loads(self.get('/api/factory')[1])['lanes']
        return {lane['session_id']: lane['incidents'] for lane in lanes}

    def test_lanes_without_incident_records_carry_an_empty_list(self):
        self.assertEqual({'sess-alpha': [], 'sess-beta': []}, self.lane_incidents())

    def test_open_worker_incidents_are_listed_on_the_lane_with_the_exact_subject(self):
        unresponsive = self.put_worker_incident(1, first_seen='2026-12-01T10:00:00Z')
        blocked = self.put_worker_incident(2, detector='worker_blocked', first_seen='2026-12-01T11:00:00Z')
        other_lane = self.put_worker_incident(3, subject='proj-beta/sess-beta')
        self.assertEqual({'sess-alpha': [blocked, unresponsive], 'sess-beta': [other_lane]}, self.lane_incidents())

    def test_near_miss_subjects_and_other_detectors_never_mark_a_lane(self):
        near_misses = {'other project': 'proj-beta/sess-alpha', 'other session': 'proj-alpha/sess-gamma', 'session only': 'sess-alpha',
                       'trailing space': 'proj-alpha/sess-alpha ', 'prefix': 'proj-alpha/sess-alph', 'suffix': 'proj-alpha/sess-alpha2',
                       'upper case': 'PROJ-ALPHA/sess-alpha', 'reversed': 'sess-alpha/proj-alpha'}
        for number, subject in enumerate(near_misses.values(), start=1):
            self.put_worker_incident(number, subject=subject)
        for number, detector in enumerate(('task_orphaned', 'dispatch_refused', 'status_runner_stale', 'dashboard_unreachable'), start=50):
            self.put_worker_incident(number, detector=detector)
        self.assertEqual({'sess-alpha': [], 'sess-beta': []}, self.lane_incidents())

    def test_resolved_incidents_do_not_mark_a_lane(self):
        incident_id = incident_uuid(1)
        self.put(f'incidents/{incident_id}/opened.json', incident_record(incident_id))
        self.put(f'incidents/{incident_id}/resolved.json', resolved_record(incident_id))
        self.assertEqual({'sess-alpha': [], 'sess-beta': []}, self.lane_incidents())

    def test_the_factory_route_with_incidents_stays_read_only(self):
        self.put_worker_incident(1)
        (self.root / 'incidents' / '.lock').write_text('')
        before = self.tree_state()
        self.assertEqual(200, self.get('/api/factory')[0])
        for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            with self.subTest(method=method):
                self.conn.request(method, '/api/factory', body=b'{}')
                response = self.conn.getresponse()
                response.read()
                self.assertEqual(405, response.status)
        self.assertEqual(before, self.tree_state())

    def test_the_dashboard_route_serves_the_incident_lists(self):
        incident_id = self.put_worker_incident(1)
        body = json.loads(self.get('/api/dashboard')[1])
        self.assertEqual([incident_id], [item['id'] for item in body['factory_health']['incidents']['open']])

    def test_the_served_page_holds_both_incident_panels_inside_the_health_view(self):
        status, body, _ = self.get('/')
        page = body.decode()
        health_view = page[page.index('id="view-health"'):]
        health_view = health_view[:health_view.index('</section>\n<section id="view-')] if '</section>\n<section id="view-' in health_view else health_view
        self.assertEqual(200, status)
        for panel in ('id="health-incidents-active"', 'id="health-incidents-resolved"'):
            with self.subTest(panel):
                self.assertEqual(1, page.count(panel))
                self.assertIn(panel, health_view)
        self.assertEqual({'Active incidents', 'Resolved — temporary problems'},
                         {text for text in ('Active incidents', 'Resolved — temporary problems') if f'<h2>{text}</h2>' in health_view})

    def test_factory_failure_answers_the_fixed_message_without_the_exception_text(self):
        failures = {'the projection raises': patch.object(server, 'factory_for', side_effect=RuntimeError(self.RAW_FAILURE)),
                    'a guarded read raises': patch.object(server, 'read_json', side_effect=OSError(self.RAW_FAILURE))}
        for name, failure in failures.items():
            with self.subTest(name), failure:
                status, body, headers = self.get('/api/factory')
                self.assertEqual((500, self.FIXED_FAILURE), (status, json.loads(body)))
                self.assert_security_headers(headers, 'application/json; charset=utf-8')
                for raw in self.RAW_FRAGMENTS:
                    self.assertNotIn(raw, body.decode() + str(headers))

    def test_a_projection_that_cannot_be_serialised_without_non_finite_numbers_answers_the_fixed_message(self):
        with patch.object(server, 'factory_for', return_value={'bad': float('nan')}):
            status, body, _ = self.get('/api/factory')
        self.assertEqual((500, self.FIXED_FAILURE), (status, json.loads(body)))

    UNITY_ROUTES = {'/unity/Build/unity.loader.js': 'text/javascript; charset=utf-8',
                    '/unity/Build/unity.framework.js': 'text/javascript; charset=utf-8',
                    '/unity/Build/unity.wasm': 'application/wasm',
                    '/unity/Build/unity.data': 'application/octet-stream'}

    def checkout_with_unity_build(self):
        checkout = Path(self.temp.name) / 'checkout'
        (checkout / 'static' / 'unity' / 'Build').mkdir(parents=True)
        contents = {}
        for path in self.UNITY_ROUTES:
            contents[path] = b'\x00asm\xff' + path.encode()
            (checkout / 'static' / path.lstrip('/')).write_bytes(contents[path])
        return checkout, contents

    def test_unity_build_routes_and_mime(self):
        checkout, contents = self.checkout_with_unity_build()
        self.assertEqual(set(self.UNITY_ROUTES), set(server.UNITY_BUILD_FILES))
        with patch.object(server, 'ROOT', checkout):
            for path, mime in self.UNITY_ROUTES.items():
                with self.subTest(path):
                    status, body, headers = self.get(path)
                    self.assertEqual((200, contents[path]), (status, body))
                    self.assert_security_headers(headers, mime)

    def test_csp_adds_only_wasm_unsafe_eval(self):
        old = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'"
        self.assertEqual(old.replace("script-src 'self';", "script-src 'self' 'wasm-unsafe-eval';"), CSP)
        self.assertEqual("default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'", CSP)
        self.assertEqual(CSP, self.get('/healthz')[2]['Content-Security-Policy'])
        self.assertEqual(CSP, self.get('/api/factory?mode=wat')[2]['Content-Security-Policy'])

    def test_unity_routes_reject_mutating_methods_and_write_nothing(self):
        checkout, contents = self.checkout_with_unity_build()
        with patch.object(server, 'ROOT', checkout):
            for path in self.UNITY_ROUTES:
                for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
                    with self.subTest(path=path, method=method):
                        self.conn.request(method, path, body=b'overwrite')
                        response = self.conn.getresponse()
                        body = json.loads(response.read())
                        self.assertEqual((405, 'read_only'), (response.status, body['error']['code']))
            for path, content in contents.items():
                self.assertEqual(content, (checkout / 'static' / path.lstrip('/')).read_bytes())

    def test_other_unity_paths_and_traversal_are_not_found(self):
        checkout, _ = self.checkout_with_unity_build()
        (checkout / 'static' / 'unity' / 'index.html').write_text('template')
        (checkout / 'server.py').write_text('secret')
        with patch.object(server, 'ROOT', checkout):
            for path in ('/unity/Build/../../server.py', '/unity/Build/%2e%2e/%2e%2e/server.py', '/unity/index.html',
                         '/unity/Build/', '/unity/Build/unity.loader.js.map', '/unity/StreamingAssets/x', '/unity/TemplateData/style.css',
                         '/factory.js', '/vendor/pixi-8.23.0.min.js', '/vendor/gsap-3.15.1.min.js', '/vendor/VENDOR.md'):
                with self.subTest(path):
                    status, body, headers = self.get(path)
                    self.assertEqual((404, {'error': {'code': 'not_found', 'message': 'Not found'}}), (status, json.loads(body)))
                    self.assert_security_headers(headers, 'application/json; charset=utf-8')

    def test_the_factory_host_script_is_served_as_javascript_with_the_security_headers(self):
        checkout = Path(self.temp.name) / 'checkout'
        (checkout / 'static').mkdir(parents=True)
        (checkout / 'static' / 'factory3d.js').write_text('// factory3d')
        with patch.object(server, 'ROOT', checkout):
            status, body, headers = self.get('/factory3d.js')
        self.assertEqual((200, b'// factory3d'), (status, body))
        self.assert_security_headers(headers, 'text/javascript; charset=utf-8')

    def test_index_lists_eight_tabs_and_the_factory_panel(self):
        status, body, headers = self.get('/')
        page = body.decode('utf-8')
        self.assertEqual(200, status)
        self.assert_security_headers(headers, 'text/html; charset=utf-8')
        tab_ids = [chunk.split('"')[0] for chunk in page.split('<a id="tab-')[1:]]
        self.assertEqual(['overview', 'dependencies', 'tasks', 'estimates', 'sources', 'factory', 'health', 'governance'], tab_ids)
        self.assertIn('<section id="view-factory" class="page-view" role="tabpanel" aria-labelledby="tab-factory"', page)
        overview_panel = page[page.index('<section id="view-overview"'):page.index('<section id="view-dependencies"')]
        self.assertEqual(1, overview_panel.count('id="factory-health-banner"'))
        self.assertEqual(1, page.count('id="factory-health-banner"'))
        self.assertIn('<section id="view-health" class="page-view" role="tabpanel" aria-labelledby="tab-health"', page)
        health_panel = page[page.index('<section id="view-health"'):]
        self.assertEqual(1, health_panel.count('id="health-heartbeats"'))
        self.assertEqual(1, page.count('id="health-heartbeats"'))
        for element_id in ('factory-pause', 'factory-speed', 'factory-replay', 'factory-call-secretary', 'factory-kick-worker', 'factory-sound', 'factory-status', 'factory-stage', 'factory-content'):
            with self.subTest(element_id):
                self.assertEqual(1, page.count('id="' + element_id + '"'))
        for button_id in ('factory-pause', 'factory-call-secretary', 'factory-kick-worker', 'factory-sound'):
            with self.subTest(button_id):
                button = re.search(r'<button[^>]*id="' + button_id + r'"[^>]*>', page).group(0)
                self.assertRegex(button, r'\sdisabled(\s|>|=)')
        self.assertRegex(page, r'<select[^>]*id="factory-replay"[^>]*>\s*<option value="">Current state</option>')
        self.assertNotIn('factory-tooltip', page)
        self.assertLess(page.index('<script src="/factory3d.js"></script>'), page.index('<script src="/app.js"></script>'))


class FactoryCompositionTests(unittest.TestCase):
    def test_the_closed_statuses_are_one_definition_shared_by_the_server_and_the_delivery_process(self):
        self.assertIs(delivery_process.CLOSED_TASK_STATUSES, server.CLOSED_TASK_STATUSES)
        self.assertEqual(('done', 'cancelled'), server.CLOSED_TASK_STATUSES)

    def test_the_terminal_statuses_are_one_definition_shared_by_the_server_and_the_delivery_process(self):
        self.assertIs(delivery_process.TERMINAL_TASK_STATUSES, server.TERMINAL_OWNED_STATUSES)
        self.assertEqual(frozenset({'done', 'completed', 'cancelled', 'canceled', 'stopped', 'closed', 'retired', 'verified_done'}),
                         delivery_process.TERMINAL_TASK_STATUSES)

    def test_importing_server_does_not_import_the_factory_floor(self):
        checkout = Path(server.__file__).resolve().parent
        probe = 'import sys, server, dispatch_gate; sys.exit(1 if "factory_floor" in sys.modules else 0)'
        result = subprocess.run([sys.executable, '-B', '-c', probe], cwd=checkout, capture_output=True, text=True)
        self.assertEqual((0, ''), (result.returncode, result.stderr))


class OrphanRiskFixture(Fixture):
    NOW = datetime(2026, 12, 1, 12, 7, 33, tzinfo=timezone.utc)
    CURRENT = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

    def setUp(self):
        super().setUp()
        clock = patch.object(server, 'utc_now', return_value=self.NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.tick_count = 0

    @staticmethod
    def slot(steps_back):
        moment = OrphanRiskFixture.CURRENT - timedelta(minutes=15 * steps_back)
        return moment.strftime('%Y-%m-%dT%H:%M:00Z')

    def worker(self, session_id='s-1', agent_id='a-1', project='p', role='worker'):
        self.put(f'sessions/{session_id}.json', {'session_id': session_id, 'agent_id': agent_id, 'project': project, 'role': role})

    def task(self, task_id='T1', project='p', status='in_progress', **extra):
        self.put(f'tasks/{project}/{task_id}.json', {'id': task_id, 'status': status, **extra})

    def lock(self, owner, task_id='T1', project='p'):
        self.put(f'tasks/{project}/{task_id}.lock/owner.json', {'owner_session_id': owner})

    def tick(self, slot, missing=(('p', 's-1'),), name=None):
        self.tick_count += 1
        collect = {'slot': slot, 'missing': [{'project': p, 'session_id': s} for p, s in missing]}
        self.put(f'status-rounds/{name or f"{slot}-{self.tick_count:03d}"}.json', {'type': 'status_round_tick', 'collect': collect})

    def missed_ticks(self, count, first_back=0, **kwargs):
        for step in range(first_back, first_back + count):
            self.tick(self.slot(step), **kwargs)

    def risks(self):
        data = server.build_dashboard(self.root, MODEL)
        return {t['id']: t['orphan_risk'] for t in data['tasks']}, data['warnings']

    def risk(self, task_id='T1'):
        return self.risks()[0][task_id]

    def owned_unresponsive_task(self, **task_extra):
        self.worker()
        self.task(owner_session_id='s-1', **task_extra)

    def assert_no_raw_error_text(self, warnings):
        for warning in warnings:
            self.assertNotIn('Traceback', warning)
            self.assertNotIn('Errno', warning)

    def root_reset(self):
        for child in sorted(self.root.rglob('*'), reverse=True):
            child.rmdir() if child.is_dir() and not child.is_symlink() else child.unlink()
        for name in ('projects', 'epics', 'tasks'):
            (self.root / name).mkdir(exist_ok=True)
        self.tick_count = 0


class OrphanRiskTests(OrphanRiskFixture):
    def test_readable_orphan_object_flags_the_task_as_orphaned(self):
        self.task()
        self.put('orphans/T1.json', {'task_id': 'T1'})
        self.assertEqual({'reason': 'orphaned'}, self.risk())

    def test_orphaned_wins_over_a_terminal_status(self):
        self.task(status='done')
        self.put('orphans/T1.json', {'task_id': 'T1'})
        self.assertEqual({'reason': 'orphaned'}, self.risk())

    def test_unreadable_orphan_record_warns_with_label_and_fixed_reason_and_sets_no_flag(self):
        self.task()
        (self.root / 'orphans').mkdir()
        (self.root / 'orphans' / 'T1.json').write_text('{broken')
        risks, warnings = self.risks()
        self.assertIsNone(risks['T1'])
        self.assertIn('orphans/T1.json: invalid JSON', warnings)
        self.assert_no_raw_error_text(warnings)

    def test_symlinked_orphan_record_is_rejected_by_the_guarded_read(self):
        self.task()
        (self.root / 'orphans').mkdir()
        outside = self.put('outside.json', {'task_id': 'T1'})
        (self.root / 'orphans' / 'T1.json').symlink_to(outside)
        risks, warnings = self.risks()
        self.assertIsNone(risks['T1'])
        self.assertIn('orphans/T1.json: symlink/outside data root', warnings)

    def test_non_object_orphan_record_sets_no_flag(self):
        self.task()
        self.put('orphans/T1.json', ['T1'])
        self.assertIsNone(self.risk())

    def test_missing_orphan_record_sets_no_flag(self):
        self.task()
        self.assertIsNone(self.risk())

    def test_rule_m_three_missed_rounds_is_not_flagged(self):
        self.owned_unresponsive_task()
        self.missed_ticks(3)
        self.assertIsNone(self.risk())

    def test_rule_m_four_missed_rounds_is_flagged_with_the_count(self):
        self.owned_unresponsive_task()
        self.missed_ticks(4)
        self.assertEqual({'reason': 'owner_unresponsive', 'missed_rounds': 4}, self.risk())

    def test_rule_m_count_is_capped_at_96_and_reads_at_most_97_tick_files(self):
        self.owned_unresponsive_task()
        self.missed_ticks(100)
        self.assertEqual({'reason': 'owner_unresponsive', 'missed_rounds': 96}, self.risk())

    def test_only_the_newest_97_tick_files_are_read(self):
        self.owned_unresponsive_task()
        self.missed_ticks(97)
        self.missed_ticks(3, first_back=97)
        reads = []
        original = server.read_json
        with patch.object(server, 'read_json', side_effect=lambda root, path, warnings: reads.append(path.parent.name) or original(root, path, warnings)):
            self.risk()
        self.assertEqual(97, reads.count('status-rounds'))

    def test_tick_files_are_read_newest_file_name_first(self):
        self.owned_unresponsive_task()
        self.missed_ticks(97)
        self.tick(self.slot(0), name='0000-oldest-name')
        self.assertEqual(96, self.risk()['missed_rounds'])

    def test_gap_slot_ends_the_count(self):
        self.owned_unresponsive_task()
        self.missed_ticks(2)
        self.missed_ticks(5, first_back=3)
        self.assertIsNone(self.risk())

    def test_slot_held_by_two_tick_records_ends_the_count(self):
        self.owned_unresponsive_task()
        self.missed_ticks(4)
        self.tick(self.slot(2))
        self.assertIsNone(self.risk())

    def test_null_collect_tick_leaves_a_gap_that_ends_the_count(self):
        self.owned_unresponsive_task()
        self.missed_ticks(2)
        self.put('status-rounds/null-collect.json', {'type': 'status_round_tick', 'collect': None})
        self.missed_ticks(4, first_back=3)
        self.assertIsNone(self.risk())

    def test_collect_without_a_missing_list_ends_the_count(self):
        self.owned_unresponsive_task()
        self.missed_ticks(2)
        self.put('status-rounds/no-list.json', {'type': 'status_round_tick', 'collect': {'slot': self.slot(2), 'missing': None}})
        self.missed_ticks(4, first_back=3)
        self.assertIsNone(self.risk())

    def bad_tick(self, missing):
        self.put('status-rounds/bad-tick.json', {'type': 'status_round_tick', 'collect': {'slot': self.slot(0), 'missing': missing}})

    def test_invalid_missing_entries_next_to_a_valid_entry_warn_and_the_count_continues(self):
        invalid_entries = {'list project': {'project': ['p'], 'session_id': 's-1'},
                           'list session_id': {'project': 'p', 'session_id': ['s-1']},
                           'non-object entry': 'p/s-1'}
        for label, entry in invalid_entries.items():
            with self.subTest(entry=label):
                self.root_reset()
                self.owned_unresponsive_task()
                self.missed_ticks(5, first_back=1)
                self.bad_tick([{'project': 'p', 'session_id': 's-1'}, entry])
                risks, warnings = self.risks()
                self.assertEqual({'reason': 'owner_unresponsive', 'missed_rounds': 6}, risks['T1'])
                self.assertIn('status-rounds/bad-tick.json: invalid missing entries', warnings)
                self.assert_no_raw_error_text(warnings)

    def test_missing_that_is_not_a_list_warns_and_ends_the_count_at_that_slot(self):
        self.owned_unresponsive_task()
        self.missed_ticks(5, first_back=1)
        self.bad_tick('p/s-1')
        risks, warnings = self.risks()
        self.assertIsNone(risks['T1'])
        self.assertIn('status-rounds/bad-tick.json: invalid missing entries', warnings)
        self.assert_no_raw_error_text(warnings)

    def test_misaligned_slot_is_not_indexed(self):
        self.owned_unresponsive_task()
        self.missed_ticks(3)
        self.tick('2026-12-01T11:07:00Z')
        self.assertIsNone(self.risk())

    def test_non_tick_and_non_object_status_round_files_are_ignored(self):
        self.owned_unresponsive_task()
        self.missed_ticks(4)
        self.put('status-rounds/other.json', {'type': 'something_else', 'collect': {'slot': self.slot(0), 'missing': []}})
        self.put('status-rounds/list.json', [1])
        (self.root / 'status-rounds' / 'notes.txt').write_text('x')
        self.assertEqual(4, self.risk()['missed_rounds'])

    def test_worker_with_no_missing_entry_in_the_newest_slot_has_zero_missed_rounds(self):
        self.owned_unresponsive_task()
        self.tick(self.slot(0), missing=())
        self.missed_ticks(4, first_back=1)
        self.assertIsNone(self.risk())

    def test_stale_newest_slot_beyond_thirty_minutes_is_not_flagged(self):
        self.owned_unresponsive_task()
        self.missed_ticks(4, first_back=3)
        self.assertIsNone(self.risk())

    def test_newest_slot_exactly_thirty_minutes_old_is_flagged(self):
        self.owned_unresponsive_task()
        self.missed_ticks(4, first_back=2)
        self.assertEqual({'reason': 'owner_unresponsive', 'missed_rounds': 4}, self.risk())

    def test_no_tick_records_means_no_flag(self):
        self.owned_unresponsive_task()
        self.assertIsNone(self.risk())

    def test_unreadable_status_round_directory_warns_with_fixed_reason(self):
        self.owned_unresponsive_task()
        (self.root / 'status-rounds').write_text('not a directory')
        risks, warnings = self.risks()
        self.assertIsNone(risks['T1'])
        self.assertIn('status-rounds: unreadable directory', warnings)
        self.assert_no_raw_error_text(warnings)

    def test_unreadable_tick_record_warns_and_never_fails_the_dashboard(self):
        self.owned_unresponsive_task()
        self.missed_ticks(4)
        (self.root / 'status-rounds' / '9999-broken.json').write_text('{')
        risks, warnings = self.risks()
        self.assertEqual(4, risks['T1']['missed_rounds'])
        self.assertIn('status-rounds/9999-broken.json: invalid JSON', warnings)

    def test_lock_owner_is_the_owner(self):
        self.worker()
        self.task()
        self.lock('s-1')
        self.missed_ticks(4)
        self.assertEqual(4, self.risk()['missed_rounds'])

    def test_lockless_owner_session_id_is_the_owner(self):
        self.worker()
        self.task(owner_session_id='s-1')
        self.missed_ticks(4)
        self.assertEqual(4, self.risk()['missed_rounds'])

    def test_lockless_owner_is_the_owner(self):
        self.worker()
        self.task(owner='s-1')
        self.missed_ticks(4)
        self.assertEqual(4, self.risk()['missed_rounds'])

    def test_lock_owner_wins_over_the_task_record_owner(self):
        self.worker()
        self.worker(session_id='s-2', agent_id='a-2')
        self.task(owner_session_id='s-1')
        self.lock('s-2')
        self.missed_ticks(4)
        self.assertIsNone(self.risk())

    def test_lock_owner_wins_even_when_the_task_record_owner_is_the_unresponsive_worker(self):
        self.worker()
        self.task(owner_session_id='s-2')
        self.lock('s-1')
        self.missed_ticks(4)
        self.assertEqual(4, self.risk()['missed_rounds'])

    def test_lock_without_owner_file_has_no_owner(self):
        self.worker()
        self.task(owner_session_id='s-1')
        (self.root / 'tasks' / 'p' / 'T1.lock').mkdir()
        self.missed_ticks(4)
        self.assertIsNone(self.risk())

    def test_unreadable_owner_file_warns_with_fixed_reason_and_sets_no_flag(self):
        self.worker()
        self.task(owner_session_id='s-1')
        (self.root / 'tasks' / 'p' / 'T1.lock').mkdir()
        (self.root / 'tasks' / 'p' / 'T1.lock' / 'owner.json').write_text('{')
        self.missed_ticks(4)
        risks, warnings = self.risks()
        self.assertIsNone(risks['T1'])
        self.assertIn('tasks/p/T1.lock/owner.json: invalid JSON', warnings)
        self.assert_no_raw_error_text(warnings)

    def test_owner_file_without_a_session_id_has_no_owner(self):
        self.worker()
        self.task(owner_session_id='s-1')
        self.put('tasks/p/T1.lock/owner.json', {'owner_session_id': 5})
        self.missed_ticks(4)
        self.assertIsNone(self.risk())

    def test_symlinked_lock_warns_and_sets_no_flag(self):
        self.worker()
        self.task(owner_session_id='s-1')
        real = self.root / 'real-lock'
        real.mkdir()
        (real / 'owner.json').write_text(json.dumps({'owner_session_id': 's-1'}))
        (self.root / 'tasks' / 'p' / 'T1.lock').symlink_to(real, target_is_directory=True)
        self.missed_ticks(4)
        risks, warnings = self.risks()
        self.assertIsNone(risks['T1'])
        self.assertIn('tasks/p/T1.lock: symlink/outside data root', warnings)
        self.assert_no_raw_error_text(warnings)

    def test_registration_is_matched_by_session_id(self):
        self.worker(session_id='s-1', agent_id='a-1')
        self.task(owner_session_id='s-1')
        self.missed_ticks(4)
        self.assertEqual(4, self.risk()['missed_rounds'])

    def test_registration_is_matched_by_agent_id(self):
        self.worker(session_id='s-1', agent_id='a-1')
        self.task(owner='a-1')
        self.missed_ticks(4)
        self.assertEqual(4, self.risk()['missed_rounds'])

    def test_registration_with_agent_id_only_uses_the_agent_id_as_endpoint(self):
        self.put('sessions/a.json', {'agent_id': 'a-9', 'project': 'p', 'role': 'worker'})
        self.task(owner='a-9')
        self.missed_ticks(4, missing=(('p', 'a-9'),))
        self.assertEqual(4, self.risk()['missed_rounds'])

    def test_owner_without_a_current_worker_registration_is_not_flagged(self):
        self.task(owner_session_id='s-unknown')
        self.missed_ticks(4)
        self.assertIsNone(self.risk())

    def test_task_without_an_owner_is_not_flagged(self):
        self.worker()
        self.task()
        self.missed_ticks(4)
        self.assertIsNone(self.risk())

    def test_non_worker_and_malformed_registrations_never_match(self):
        self.worker(role='orchestrator')
        self.put('sessions/list.json', ['x'])
        self.put('sessions/no-project.json', {'session_id': 's-2', 'role': 'worker'})
        self.put('sessions/no-ids.json', {'project': 'p', 'role': 'worker'})
        self.task(owner_session_id='s-1')
        self.missed_ticks(4)
        self.assertIsNone(self.risk())

    def test_a_missing_entry_for_another_project_does_not_count(self):
        self.owned_unresponsive_task()
        self.missed_ticks(4, missing=(('other', 's-1'),))
        self.assertIsNone(self.risk())

    def test_terminal_task_without_orphan_record_is_not_flagged(self):
        for status in sorted(server.TERMINAL_OWNED_STATUSES):
            with self.subTest(status=status):
                self.root_reset()
                self.owned_unresponsive_task(status=status)
                self.missed_ticks(4)
                self.assertIsNone(self.risk())

    def test_task_id_that_is_not_a_bare_file_stem_gets_null(self):
        self.worker()
        self.put('tasks/p/file.json', {'id': 'a/b', 'status': 'in_progress', 'owner_session_id': 's-1'})
        self.put('tasks/p/dots.json', {'id': '..', 'status': 'in_progress', 'owner_session_id': 's-1'})
        self.missed_ticks(4)
        risks, _ = self.risks()
        self.assertEqual({'a/b': None, '..': None}, risks)

    def test_every_task_carries_an_orphan_risk_key(self):
        self.task('T1')
        self.task('T2', project='q')
        data = server.build_dashboard(self.root, MODEL)
        self.assertEqual([None, None], [t['orphan_risk'] for t in data['tasks']])

    def test_existing_task_fields_are_unchanged(self):
        self.task(title='Title', owner='o', owner_session_id='s-1', depends_on=['T0'])
        task = server.build_dashboard(self.root, MODEL)['tasks'][0]
        self.assertEqual(('T1', 'p', 'Title', 'in_progress', 'tasks/p/T1.json', ['T0'], 'o', 's-1'),
                         tuple(task[k] for k in ('id', 'project', 'title', 'status', 'source', 'depends_on', 'owner', 'owner_session_id')))

    def test_building_the_dashboard_leaves_the_mailbox_tree_byte_identical(self):
        self.owned_unresponsive_task()
        self.lock('s-1')
        self.put('orphans/T1.json', {'task_id': 'T1'})
        self.missed_ticks(5)
        (self.root / 'orphans' / 'bad.json').write_text('{')
        snapshot = lambda: {str(p.relative_to(self.root)): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                            for p in sorted(self.root.rglob('*'))}
        before = snapshot()
        server.build_dashboard(self.root, MODEL)
        self.assertEqual(before, snapshot())



class FactoryHealthTests(OrphanRiskFixture):
    def health(self):
        return server.build_dashboard(self.root, MODEL)['factory_health']

    def watch_run(self, slot, name):
        self.put(f'watch-runs/{name}.json', {'slot': slot})

    def test_watcher_reports_the_newest_slot_among_more_than_the_read_limit_of_slot_named_runs(self):
        for steps_back in range(120):
            slot = self.slot(steps_back)
            self.watch_run(slot, datetime.strptime(slot, '%Y-%m-%dT%H:%M:00Z').strftime('%Y%m%dT%H%M00Z'))
        self.assertEqual({'state': 'fresh', 'newest_slot': self.slot(0)}, self.health()['watcher'])

    def serve(self):
        quiet_log = patch.object(server.Handler, 'log_message')
        quiet_log.start()
        self.addCleanup(quiet_log.stop)
        httpd = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        conn = HTTPConnection('127.0.0.1', httpd.server_port)

        def stop():
            conn.close()
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)
        self.addCleanup(stop)
        return conn

    def test_health_is_absent_for_both_heartbeats_without_records(self):
        self.assertEqual({'status_runner': {'state': 'absent', 'newest_slot': None}, 'watcher': {'state': 'absent', 'newest_slot': None},
                          'unresponsive_workers': [], 'orphaned_tasks': [], 'incidents': {'open': [], 'resolved': []},
                          'telemetry': {'state': 'absent', 'window': None, 'sessions': []}}, self.health())

    def test_status_runner_is_fresh_with_the_newest_slot_formatted(self):
        self.tick(self.slot(1))
        self.tick(self.slot(0))
        self.assertEqual({'state': 'fresh', 'newest_slot': '2026-12-01T12:00:00Z'}, self.health()['status_runner'])

    def test_status_runner_is_stale_with_the_newest_slot_when_old(self):
        self.tick(self.slot(3))
        self.assertEqual({'state': 'stale', 'newest_slot': '2026-12-01T11:15:00Z'}, self.health()['status_runner'])

    def test_watcher_is_fresh_with_the_newest_slot_formatted(self):
        self.watch_run(self.slot(1), 'a')
        self.watch_run(self.slot(0), 'b')
        self.assertEqual({'state': 'fresh', 'newest_slot': '2026-12-01T12:00:00Z'}, self.health()['watcher'])

    def test_watcher_is_stale_with_the_newest_slot_when_old(self):
        self.watch_run(self.slot(3), 'a')
        self.assertEqual({'state': 'stale', 'newest_slot': '2026-12-01T11:15:00Z'}, self.health()['watcher'])

    def test_missing_watch_runs_directory_is_absent_without_a_warning(self):
        data = server.build_dashboard(self.root, MODEL)
        self.assertEqual({'state': 'absent', 'newest_slot': None}, data['factory_health']['watcher'])
        self.assertEqual([], [warning for warning in data['warnings'] if 'watch-runs' in warning])

    def test_freshness_boundary_is_exactly_thirty_minutes_for_both_heartbeats(self):
        for steps_back, state in ((2, 'fresh'), (3, 'stale')):
            with self.subTest(steps_back=steps_back):
                self.root_reset()
                self.tick(self.slot(steps_back))
                self.watch_run(self.slot(steps_back), 'w')
                health = self.health()
                self.assertEqual((state, state), (health['status_runner']['state'], health['watcher']['state']))

    def test_freshness_window_follows_fresh_tick_window_for_both_heartbeats(self):
        self.tick(self.slot(3))
        self.watch_run(self.slot(3), 'w')
        with patch.object(server, 'FRESH_TICK_WINDOW', timedelta(minutes=45)):
            health = self.health()
        self.assertEqual(('fresh', 'fresh'), (health['status_runner']['state'], health['watcher']['state']))
        self.root_reset()
        self.tick(self.slot(2))
        self.watch_run(self.slot(2), 'w')
        with patch.object(server, 'FRESH_TICK_WINDOW', timedelta(minutes=15)):
            health = self.health()
        self.assertEqual(('stale', 'stale'), (health['status_runner']['state'], health['watcher']['state']))

    def test_ticks_are_fresh_is_unchanged(self):
        for steps_back, expected in ((2, True), (3, False)):
            with self.subTest(steps_back=steps_back):
                self.root_reset()
                self.tick(self.slot(steps_back))
                self.assertEqual(expected, server.OrphanRiskReader(self.root, []).ticks_are_fresh())
        self.root_reset()
        self.assertFalse(server.OrphanRiskReader(self.root, []).ticks_are_fresh())

    def test_watch_run_records_that_are_not_objects_or_have_bad_slots_are_ignored(self):
        self.put('watch-runs/list.json', ['x'])
        self.put('watch-runs/no-slot.json', {'other': 1})
        self.put('watch-runs/number.json', {'slot': 5})
        self.put('watch-runs/misaligned.json', {'slot': '2026-12-01T12:07:00Z'})
        self.put('watch-runs/text.json', {'slot': 'nonsense'})
        self.assertEqual({'state': 'absent', 'newest_slot': None}, self.health()['watcher'])
        self.watch_run(self.slot(1), 'good')
        self.assertEqual({'state': 'fresh', 'newest_slot': '2026-12-01T11:45:00Z'}, self.health()['watcher'])

    def test_symlinked_watch_run_record_warns_with_the_fixed_reason(self):
        (self.root / 'watch-runs').mkdir()
        outside = self.put('outside.json', {'slot': self.slot(0)})
        (self.root / 'watch-runs' / 'link.json').symlink_to(outside)
        data = server.build_dashboard(self.root, MODEL)
        self.assertEqual('absent', data['factory_health']['watcher']['state'])
        self.assertIn('watch-runs/link.json: symlink/outside data root', data['warnings'])
        self.assert_no_raw_error_text(data['warnings'])

    def test_oversized_watch_run_record_warns_and_is_ignored(self):
        (self.root / 'watch-runs').mkdir()
        with open(self.root / 'watch-runs' / 'big.json', 'w') as handle:
            handle.write('{"slot": "' + self.slot(0) + '", "pad": "' + 'x' * (4 * 1024 * 1024) + '"}')
        data = server.build_dashboard(self.root, MODEL)
        self.assertEqual('absent', data['factory_health']['watcher']['state'])
        self.assertTrue(any(w.startswith('watch-runs/big.json: ') for w in data['warnings']))
        self.assert_no_raw_error_text(data['warnings'])

    def test_unreadable_watch_run_record_warns_with_the_fixed_reason(self):
        (self.root / 'watch-runs').mkdir()
        (self.root / 'watch-runs' / 'broken.json').write_text('{')
        data = server.build_dashboard(self.root, MODEL)
        self.assertIn('watch-runs/broken.json: invalid JSON', data['warnings'])
        self.assert_no_raw_error_text(data['warnings'])

    def test_worker_at_three_missed_rounds_is_not_listed_and_at_four_is_listed_with_the_count(self):
        self.worker()
        self.missed_ticks(3)
        self.assertEqual([], self.health()['unresponsive_workers'])
        self.root_reset()
        self.worker()
        self.missed_ticks(4)
        self.assertEqual([{'project': 'p', 'session_id': 's-1', 'missed_rounds': 4}], self.health()['unresponsive_workers'])

    def test_unresponsive_threshold_follows_missed_rounds_threshold(self):
        self.worker()
        self.missed_ticks(2)
        with patch.object(server, 'MISSED_ROUNDS_THRESHOLD', 2):
            self.assertEqual([{'project': 'p', 'session_id': 's-1', 'missed_rounds': 2}], self.health()['unresponsive_workers'])
        with patch.object(server, 'MISSED_ROUNDS_THRESHOLD', 3):
            self.assertEqual([], self.health()['unresponsive_workers'])

    def test_unresponsive_workers_are_empty_when_the_runner_is_stale_or_absent(self):
        self.worker()
        self.missed_ticks(4, first_back=3)
        health = self.health()
        self.assertEqual(('stale', []), (health['status_runner']['state'], health['unresponsive_workers']))
        self.root_reset()
        self.worker()
        self.assertEqual(('absent', []), (self.health()['status_runner']['state'], self.health()['unresponsive_workers']))

    def test_worker_endpoint_falls_back_to_the_agent_id(self):
        self.put('sessions/a.json', {'agent_id': 'agent-9', 'project': 'p', 'role': 'worker'})
        self.missed_ticks(4, missing=(('p', 'agent-9'),))
        self.assertEqual([{'project': 'p', 'session_id': 'agent-9', 'missed_rounds': 4}], self.health()['unresponsive_workers'])

    def test_unresponsive_workers_are_sorted_by_project_then_session_id(self):
        for session_id, project in (('s-b', 'q'), ('s-z', 'p'), ('s-a', 'p')):
            self.worker(session_id=session_id, agent_id=session_id + '-agent', project=project)
        self.missed_ticks(4, missing=(('q', 's-b'), ('p', 's-z'), ('p', 's-a')))
        self.assertEqual([('p', 's-a'), ('p', 's-z'), ('q', 's-b')],
                         [(w['project'], w['session_id']) for w in self.health()['unresponsive_workers']])

    def test_orphaned_tasks_list_only_the_orphaned_reason_sorted_by_project_then_task_id(self):
        self.task('T2', project='q')
        self.task('T9', project='p')
        self.task('T1', project='p')
        self.task('T5', project='p')
        for task_id in ('T2', 'T9', 'T1'):
            self.put(f'orphans/{task_id}.json', {'task_id': task_id})
        self.worker()
        self.task('T5', project='p', owner_session_id='s-1')
        self.missed_ticks(4)
        self.assertEqual({'reason': 'owner_unresponsive', 'missed_rounds': 4}, self.risk('T5'))
        self.assertEqual([{'task_id': 'T1', 'project': 'p'}, {'task_id': 'T9', 'project': 'p'}, {'task_id': 'T2', 'project': 'q'}],
                         self.health()['orphaned_tasks'])

    def test_demo_mode_dashboard_has_factory_health(self):
        data = server.build_dashboard(self.root, MODEL, mode='demo')
        self.assertEqual({'status_runner', 'watcher', 'unresponsive_workers', 'orphaned_tasks', 'incidents', 'telemetry'}, set(data['factory_health']))
        self.assertEqual({'open': [], 'resolved': []}, data['factory_health']['incidents'])

    def test_dashboard_endpoint_serves_factory_health_in_live_and_demo_modes(self):
        conn = self.serve()
        demo = self.root / 'checkout'
        (demo / 'demo').mkdir(parents=True)
        for mode in ('live', 'demo'):
            with self.subTest(mode=mode), patch.object(server, 'ROOT', demo), patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root)}):
                conn.request('GET', f'/api/dashboard?mode={mode}')
                response = conn.getresponse()
                body = json.loads(response.read())
                self.assertEqual((200, 'absent'), (response.status, body['factory_health']['status_runner']['state']))

    def test_mutating_methods_on_the_dashboard_stay_read_only(self):
        conn = self.serve()
        for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            with self.subTest(method=method):
                conn.request(method, '/api/dashboard', body=b'{"x": 1}')
                response = conn.getresponse()
                self.assertEqual((405, 'read_only'), (response.status, json.loads(response.read())['error']['code']))

    def test_building_the_dashboard_leaves_the_mailbox_tree_unchanged(self):
        self.worker()
        self.missed_ticks(4)
        self.watch_run(self.slot(0), 'w')
        before = sorted((str(p), p.read_bytes()) for p in self.root.rglob('*') if p.is_file())
        self.health()
        self.assertEqual(before, sorted((str(p), p.read_bytes()) for p in self.root.rglob('*') if p.is_file()))


def incident_uuid(number):
    return str(uuid.UUID(int=0xabcdef0000 + number))


def incident_record(incident_id, **changes):
    record = {'id': incident_id, 'type': 'incident_opened', 'detector': 'worker_unresponsive', 'subject': 'proj-alpha/sess-alpha',
              'first_seen': '2026-12-01T10:15:00Z', 'anomaly_since': '2026-12-01T10:00:00Z', 'cause': 'Synthetic cause',
              'evidence': ['sessions/alpha.json'], 'recorded_at': '2026-12-01T10:15:05Z'}
    return {**record, **changes}


def resolved_record(incident_id, **changes):
    record = incident_record(incident_id, type='incident_resolved', last_seen='2026-12-01T10:30:00Z',
                             resolved_at='2026-12-01T11:00:00Z', duration_minutes=60)
    return {**record, **changes}


class IncidentFixture(Fixture):
    def setUp(self):
        super().setUp()
        self.put('projects.json', {'projects': []})

    def put_incident(self, number, opened=None, resolved=None):
        incident_id = incident_uuid(number)
        if opened is not False:
            self.put(f'incidents/{incident_id}/opened.json', incident_record(incident_id, **(opened or {})))
        if resolved is not None:
            self.put(f'incidents/{incident_id}/resolved.json', resolved_record(incident_id, **resolved))
        return incident_id

    def read_incidents(self):
        data = server.build_dashboard(self.root, MODEL)
        return data['factory_health']['incidents'], data['warnings']


class IncidentReaderTests(IncidentFixture):
    def test_a_missing_incidents_folder_gives_empty_lists_and_no_warning(self):
        self.assertEqual(({'open': [], 'resolved': []}, []), self.read_incidents())

    def test_the_lock_file_is_ignored_without_a_warning(self):
        (self.root / 'incidents').mkdir()
        (self.root / 'incidents' / '.lock').write_text('')
        self.assertEqual(({'open': [], 'resolved': []}, []), self.read_incidents())

    def test_an_incident_folder_without_records_is_skipped_silently(self):
        (self.root / 'incidents' / incident_uuid(1)).mkdir(parents=True)
        self.assertEqual(({'open': [], 'resolved': []}, []), self.read_incidents())

    def test_open_and_resolved_incidents_are_split_with_every_contract_field(self):
        open_id = self.put_incident(1)
        resolved_id = self.put_incident(2, resolved={})
        incidents, warnings = self.read_incidents()
        self.assertEqual([], warnings)
        self.assertEqual([{'id': open_id, 'detector': 'worker_unresponsive', 'subject': 'proj-alpha/sess-alpha', 'cause': 'Synthetic cause',
                           'evidence': ['sessions/alpha.json'], 'first_seen': '2026-12-01T10:15:00Z',
                           'anomaly_since': '2026-12-01T10:00:00Z'}], incidents['open'])
        self.assertEqual([{'id': resolved_id, 'detector': 'worker_unresponsive', 'subject': 'proj-alpha/sess-alpha', 'cause': 'Synthetic cause',
                           'evidence': ['sessions/alpha.json'], 'first_seen': '2026-12-01T10:15:00Z',
                           'anomaly_since': '2026-12-01T10:00:00Z', 'last_seen': '2026-12-01T10:30:00Z',
                           'resolved_at': '2026-12-01T11:00:00Z', 'duration_minutes': 60}], incidents['resolved'])

    def test_open_incidents_are_sorted_by_first_seen_newest_first_then_id(self):
        older = self.put_incident(1, opened={'first_seen': '2026-12-01T09:00:00Z'})
        newest = self.put_incident(2, opened={'first_seen': '2026-12-01T12:00:00Z'})
        tie_low = self.put_incident(3, opened={'first_seen': '2026-12-01T10:00:00Z'})
        tie_high = self.put_incident(4, opened={'first_seen': '2026-12-01T10:00:00Z'})
        self.assertEqual([newest, tie_high, tie_low, older], [item['id'] for item in self.read_incidents()[0]['open']])

    def test_resolved_incidents_are_sorted_by_resolved_at_newest_first(self):
        ids = {minute: self.put_incident(minute + 1, resolved={'resolved_at': f'2026-12-01T11:{minute:02d}:00Z'}) for minute in (0, 45, 15, 30)}
        self.assertEqual([ids[45], ids[30], ids[15], ids[0]], [item['id'] for item in self.read_incidents()[0]['resolved']])

    def test_only_the_newest_fifty_resolved_incidents_are_listed(self):
        ids = []
        for number in range(53):
            stamp = f'2026-12-{1 + number // 24:02d}T{number % 24:02d}:00:00Z'
            ids.append(self.put_incident(number + 1, resolved={'resolved_at': stamp}))
        listed = [item['id'] for item in self.read_incidents()[0]['resolved']]
        self.assertEqual(50, len(listed))
        self.assertEqual(ids[:2:-1], listed)

    def test_the_cap_does_not_hide_open_incidents(self):
        for number in range(52):
            self.put_incident(number + 1, resolved={})
        open_id = self.put_incident(100)
        incidents, _ = self.read_incidents()
        self.assertEqual(([open_id], 50), ([item['id'] for item in incidents['open']], len(incidents['resolved'])))

    def test_invalid_opened_records_are_skipped_with_one_fixed_warning(self):
        invalid = {'wrong id': {'id': incident_uuid(99)}, 'wrong type': {'type': 'incident_resolved'},
                   'missing slot': {'first_seen': None}, 'misaligned slot': {'anomaly_since': '2026-12-01T10:07:00Z'},
                   'non-string slot': {'first_seen': 5}, 'evidence not a list': {'evidence': 'sessions/a.json'},
                   'non-string evidence': {'evidence': ['ok', 7]}, 'non-string detector': {'detector': 3},
                   'non-string subject': {'subject': None}, 'non-string cause': {'cause': ['x']}}
        for label, changes in invalid.items():
            with self.subTest(label):
                self.root_reset()
                incident_id = self.put_incident(1, opened=changes)
                incidents, warnings = self.read_incidents()
                self.assertEqual({'open': [], 'resolved': []}, incidents)
                self.assertEqual([f'incidents/{incident_id}/opened.json: invalid incident record'], warnings)

    def test_invalid_resolved_records_are_skipped_and_the_incident_is_not_reported_at_all(self):
        invalid = {'wrong id': {'id': incident_uuid(99)}, 'wrong type': {'type': 'incident_opened'},
                   'negative duration': {'duration_minutes': -1}, 'boolean duration': {'duration_minutes': True},
                   'float duration': {'duration_minutes': 1.5}, 'string duration': {'duration_minutes': '60'},
                   'missing duration': {'duration_minutes': None}, 'bad last_seen': {'last_seen': '2026-12-01T10:31:00Z'},
                   'bad resolved_at': {'resolved_at': 'yesterday'}, 'non-string evidence': {'evidence': [None]}}
        for label, changes in invalid.items():
            with self.subTest(label):
                self.root_reset()
                incident_id = self.put_incident(1, resolved=changes)
                incidents, warnings = self.read_incidents()
                self.assertEqual({'open': [], 'resolved': []}, incidents)
                self.assertEqual([f'incidents/{incident_id}/resolved.json: invalid incident record'], warnings)

    def test_zero_duration_is_accepted(self):
        self.put_incident(1, resolved={'duration_minutes': 0})
        self.assertEqual(0, self.read_incidents()[0]['resolved'][0]['duration_minutes'])

    def put_writer_shaped_incident(self, number, **resolved_changes):
        incident_id = self.put_incident(number, opened={'cause': 'Opened cause', 'evidence': ['sessions/opened.json']})
        record = {key: value for key, value in resolved_record(incident_id).items() if key not in ('cause', 'evidence')}
        self.put(f'incidents/{incident_id}/resolved.json', {**record, **resolved_changes})
        return incident_id

    def test_a_resolved_record_with_exactly_the_writer_fields_takes_cause_and_evidence_from_opened(self):
        incident_id = self.put_writer_shaped_incident(1)
        resolved_keys = set(json.loads((self.root / 'incidents' / incident_id / 'resolved.json').read_text()))
        self.assertEqual({'id', 'type', 'detector', 'subject', 'first_seen', 'anomaly_since', 'last_seen', 'resolved_at',
                          'duration_minutes', 'recorded_at'}, resolved_keys)
        incidents, warnings = self.read_incidents()
        self.assertEqual([], warnings)
        self.assertEqual([], incidents['open'])
        self.assertEqual([{'id': incident_id, 'detector': 'worker_unresponsive', 'subject': 'proj-alpha/sess-alpha',
                           'cause': 'Opened cause', 'evidence': ['sessions/opened.json'], 'first_seen': '2026-12-01T10:15:00Z',
                           'anomaly_since': '2026-12-01T10:00:00Z', 'last_seen': '2026-12-01T10:30:00Z',
                           'resolved_at': '2026-12-01T11:00:00Z', 'duration_minutes': 60}], incidents['resolved'])

    def test_a_resolved_record_without_cause_keeps_its_own_evidence_and_takes_cause_from_opened(self):
        self.put_writer_shaped_incident(1, evidence=['sessions/resolved.json'])
        incidents, warnings = self.read_incidents()
        self.assertEqual([], warnings)
        self.assertEqual([('Opened cause', ['sessions/resolved.json'])],
                         [(item['cause'], item['evidence']) for item in incidents['resolved']])

    def test_a_resolved_record_without_evidence_keeps_its_own_cause_and_takes_evidence_from_opened(self):
        self.put_writer_shaped_incident(1, cause='Resolved cause')
        incidents, warnings = self.read_incidents()
        self.assertEqual([], warnings)
        self.assertEqual([('Resolved cause', ['sessions/opened.json'])],
                         [(item['cause'], item['evidence']) for item in incidents['resolved']])

    def test_invalid_present_cause_or_evidence_in_a_writer_shaped_resolved_record_hides_the_incident(self):
        invalid = {'non-string cause': {'cause': ['x']}, 'null cause': {'cause': None}, 'null evidence': {'evidence': None}}
        for label, changes in invalid.items():
            with self.subTest(label):
                self.root_reset()
                incident_id = self.put_writer_shaped_incident(1, **changes)
                incidents, warnings = self.read_incidents()
                self.assertEqual({'open': [], 'resolved': []}, incidents)
                self.assertEqual([f'incidents/{incident_id}/resolved.json: invalid incident record'], warnings)

    def test_folders_not_named_by_a_canonical_uuid_are_skipped_with_a_fixed_warning(self):
        upper = incident_uuid(5).upper()
        for name in ('not-a-uuid', upper, incident_uuid(5).replace('-', '')):
            self.put(f'incidents/{name}/opened.json', incident_record(name))
        incidents, warnings = self.read_incidents()
        self.assertEqual({'open': [], 'resolved': []}, incidents)
        self.assertEqual(sorted(f'incidents/{name}: not an incident directory' for name in ('not-a-uuid', upper, incident_uuid(5).replace('-', ''))),
                         sorted(warnings))

    def test_a_symlinked_incident_folder_is_skipped_with_the_fixed_warning(self):
        real = self.put_incident(1)
        elsewhere = Path(self.temp.name + '-external')
        self.addCleanup(lambda: shutil.rmtree(elsewhere, ignore_errors=True))
        elsewhere.mkdir()
        link_id = incident_uuid(2)
        (elsewhere / 'opened.json').write_text(json.dumps(incident_record(link_id)))
        (self.root / 'incidents' / link_id).symlink_to(elsewhere, target_is_directory=True)
        incidents, warnings = self.read_incidents()
        self.assertEqual([real], [item['id'] for item in incidents['open']])
        self.assertEqual([f'incidents/{link_id}: not an incident directory'], warnings)

    def test_a_file_named_like_an_incident_is_skipped_with_the_fixed_warning(self):
        name = incident_uuid(3)
        self.put(f'incidents/{name}', incident_record(name))
        self.assertEqual(({'open': [], 'resolved': []}, [f'incidents/{name}: not an incident directory']), self.read_incidents())

    def test_resolved_without_opened_warns_and_is_skipped(self):
        incident_id = self.put_incident(1, opened=False, resolved={})
        self.assertEqual(({'open': [], 'resolved': []}, [f'incidents/{incident_id}: resolved incident without an opened record']),
                         self.read_incidents())

    def test_an_unreadable_incidents_folder_warns_without_raw_text(self):
        (self.root / 'incidents').write_text('not a folder')
        self.assertEqual(({'open': [], 'resolved': []}, ['incidents: unreadable directory']), self.read_incidents())

    def test_a_symlinked_opened_record_is_skipped_with_a_warning_and_its_text_never_leaks(self):
        incident_id = incident_uuid(1)
        outside = Path(self.temp.name + '-secret.json')
        self.addCleanup(lambda: outside.unlink(missing_ok=True))
        outside.write_text(json.dumps(incident_record(incident_id, cause='LEAKED-SECRET')))
        (self.root / 'incidents' / incident_id).mkdir(parents=True)
        (self.root / 'incidents' / incident_id / 'opened.json').symlink_to(outside)
        incidents, warnings = self.read_incidents()
        self.assertEqual({'open': [], 'resolved': []}, incidents)
        self.assertEqual([f'incidents/{incident_id}/opened.json: symlink/outside data root',
                          f'incidents/{incident_id}/opened.json: invalid incident record'], warnings)
        self.assertNotIn('LEAKED-SECRET', json.dumps(warnings))

    def test_an_oversized_opened_record_is_skipped_with_a_warning_without_its_text(self):
        incident_id = incident_uuid(1)
        folder = self.root / 'incidents' / incident_id
        folder.mkdir(parents=True)
        (folder / 'opened.json').write_text('{"cause": "' + 'BIGTEXT' * 600_000 + '"}')
        incidents, warnings = self.read_incidents()
        self.assertEqual({'open': [], 'resolved': []}, incidents)
        self.assertEqual([f'incidents/{incident_id}/opened.json: exceeds 4 MB limit',
                          f'incidents/{incident_id}/opened.json: invalid incident record'], warnings)
        self.assertNotIn('BIGTEXT', json.dumps(warnings))

    def test_wrong_typed_and_malformed_json_records_are_skipped_with_warnings(self):
        for label, text in (('array', '[1, 2]'), ('string', '"x"'), ('broken', '{'), ('non-finite', '{"duration_minutes": NaN}')):
            with self.subTest(label):
                self.root_reset()
                incident_id = incident_uuid(1)
                self.put(f'incidents/{incident_id}/placeholder.json', {})
                (self.root / 'incidents' / incident_id / 'opened.json').write_text(text)
                incidents, warnings = self.read_incidents()
                self.assertEqual({'open': [], 'resolved': []}, incidents)
                self.assertEqual(f'incidents/{incident_id}/opened.json: invalid incident record', warnings[-1])

    def test_one_bad_incident_does_not_hide_the_valid_ones(self):
        good = self.put_incident(1)
        self.put_incident(2, opened={'type': 'nope'})
        incidents, warnings = self.read_incidents()
        self.assertEqual(([good], 1), ([item['id'] for item in incidents['open']], len(warnings)))

    def test_reading_incidents_leaves_the_mailbox_tree_byte_identical(self):
        self.put_incident(1)
        self.put_incident(2, resolved={})
        (self.root / 'incidents' / '.lock').write_text('')
        self.put('incidents/bad/opened.json', {})
        snapshot = lambda: {str(p.relative_to(self.root)): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                            for p in sorted(self.root.rglob('*'))}
        before = snapshot()
        self.read_incidents()
        self.assertEqual(before, snapshot())

    def root_reset(self):
        shutil.rmtree(self.root / 'incidents', ignore_errors=True)


class IncidentIdentityTests(unittest.TestCase):
    def test_is_canonical_uuid_accepts_only_the_lowercase_hyphenated_form(self):
        self.assertTrue(server.is_canonical_uuid(incident_uuid(7)))
        for value in (incident_uuid(7).upper(), incident_uuid(7).replace('-', ''), 'nope', '', None, 7, f'{{{incident_uuid(7)}}}'):
            with self.subTest(value=value):
                self.assertFalse(server.is_canonical_uuid(value))


class SlotHelperTests(unittest.TestCase):
    def test_floor_to_slot_rounds_down_to_the_quarter_hour(self):
        moment = datetime(2026, 12, 1, 12, 44, 59, 999, tzinfo=timezone.utc)
        self.assertEqual(datetime(2026, 12, 1, 12, 30, tzinfo=timezone.utc), server.floor_to_slot(moment))

    def test_parse_slot_accepts_only_aligned_utc_slot_strings(self):
        self.assertEqual(datetime(2026, 12, 1, 12, 15, tzinfo=timezone.utc), server.parse_slot('2026-12-01T12:15:00Z'))
        for bad in ('2026-12-01T12:07:00Z', '2026-12-01T12:15:30Z', '2026-12-01 12:15:00', 'nonsense', None, 5):
            with self.subTest(value=bad):
                self.assertIsNone(server.parse_slot(bad))

    def test_utc_now_returns_an_aware_utc_moment(self):
        self.assertEqual(timezone.utc, server.utc_now().tzinfo)


RAW_FAILURE = 'PermissionError: [Errno 13] /srv/mailbox-secret/tasks/p/T-1.json token=ghp_REALISTICLEAK'
REQUEST_ID_PATTERN = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')
ROUTE_LABELS = {'healthz', 'readyz', 'dashboard', 'context', 'factory', 'governance', 'mailboxes',
                'metrics', 'static', 'not_found', 'invalid'}


class ObservabilityTests(Fixture):
    def setUp(self):
        super().setUp()
        self.httpd = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.httpd.server_port
        self.addCleanup(self.stop_server)
        env = patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root)})
        env.start()
        self.addCleanup(env.stop)

    def stop_server(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)

    def request(self, method, path, body=None):
        conn = HTTPConnection('127.0.0.1', self.port)
        try:
            conn.request(method, path, body=body)
            response = conn.getresponse()
            return response.status, response.read(), dict(response.getheaders())
        finally:
            conn.close()

    def raw(self, data):
        with socket.create_connection(('127.0.0.1', self.port), timeout=5) as sock:
            sock.sendall(data)
            chunks = []
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
        return b''.join(chunks)

    def metric_value(self, name, **labels):
        _, body, _ = self.request('GET', '/metrics')
        wanted = name + '{' + ','.join(f'{k}="{v}"' for k, v in labels.items()) + '}'
        for line in body.decode().splitlines():
            if line.startswith(wanted + ' '):
                return float(line.rsplit(' ', 1)[1])
        return 0.0

    def request_lines(self, logs):
        records = [json.loads(line.getMessage()) for line in logs.records]
        return [r for r in records if r.get('event') == 'request']


class DashboardMailboxTests(ObservabilityTests):
    ROUTES = ('/api/dashboard', '/api/context?node=task:SHARED', '/api/factory', '/api/governance')
    DEFAULT = {'id': 'default', 'name': 'Default mailbox'}
    INVALID = {'error': {'code': 'invalid_request', 'message': 'Unknown mailbox'}}

    def setUp(self):
        super().setUp()
        self.library = self.root / 'managed-mailboxes'
        self.library.mkdir()
        environment = patch.dict(os.environ, {'DASHBOARD_MAILBOX_LIBRARY': str(self.library)})
        environment.start()
        self.addCleanup(environment.stop)

    def scenario(self, scope, project):
        prefix = f'{scope}/' if scope else ''
        self.put(prefix + 'projects.json', {'projects': [{'id': project, 'name': f'{project} project'}]})
        self.put(prefix + f'tasks/{project}/SHARED.json',
                 {'id': 'SHARED', 'project': project, 'title': f'{project} shared task'})
        self.put(prefix + 'sessions/worker.json', {'session_id': f'{project}-session', 'project': project, 'role': 'worker'})
        self.put(prefix + 'decisions/SHARED/g1.json', {'id': str(uuid.uuid5(uuid.NAMESPACE_URL, project)), 'task_id': 'SHARED',
                                                     'decision_type': 'g1', 'verdict': 'accepted'})

    def get_json(self, path, status=200):
        code, body, headers = self.request('GET', path)
        self.assertEqual(status, code, body)
        self.assertEqual(CSP, headers['Content-Security-Policy'])
        self.assertEqual('no-store', headers['Cache-Control'])
        self.assertEqual('nosniff', headers['X-Content-Type-Options'])
        return json.loads(body)

    def assert_projected_routes(self, query, project):
        dashboard, context, factory, governance = [
            self.get_json(path + ('&' if '?' in path else '?') + query) for path in self.ROUTES
        ]
        self.assertEqual([project], [record['id'] for record in dashboard['projects']])
        self.assertEqual(f'{project} shared task', context['node']['label'])
        self.assertEqual([f'{project}-session'], [record['session_id'] for record in factory['lanes']])
        self.assertEqual([str(uuid.uuid5(uuid.NAMESPACE_URL, project))],
                         [record['id'] for record in governance['decisions']['items']])

    def test_catalog_lists_only_readable_managed_children_in_name_order(self):
        self.put('managed-mailboxes/zeta/projects.json', {'projects': []})
        self.put('managed-mailboxes/Alpha/projects.json', [])
        self.put('managed-mailboxes/default/projects.json', {'alpha': {'name': 'Alpha'}})
        self.put('managed-mailboxes/bad name/projects.json', [])
        self.put('managed-mailboxes/broken/projects.json', {'projects': None})
        self.put('managed-mailboxes/broken-json/projects.json', [])
        (self.library / 'broken-json/projects.json').write_text('invalid private content')
        (self.library / 'no-registry').mkdir()
        self.put('outside/projects.json', [])
        (self.library / 'alias').symlink_to(self.root / 'outside', target_is_directory=True)
        (self.library / 'linked-registry').mkdir()
        (self.library / 'linked-registry/projects.json').symlink_to(self.root / 'outside/projects.json')
        self.put('managed-mailboxes/nested/child/projects.json', [])
        expected = [self.DEFAULT, *({'id': f'managed:{name}', 'name': name}
                                    for name in ('Alpha', 'default', 'zeta'))]
        self.assertEqual({'mailboxes': expected}, self.get_json('/api/mailboxes'))
        for unavailable in ('alias', 'linked-registry', 'nested', 'broken'):
            with self.subTest(unavailable=unavailable):
                self.assertEqual(self.INVALID,
                                 self.get_json(f'/api/dashboard?mailbox=managed:{unavailable}', 400))

    def test_catalog_keeps_the_default_when_library_is_unavailable(self):
        with patch.dict(os.environ, {'DASHBOARD_MAILBOX_LIBRARY': str(self.root / 'missing')}):
            self.assertEqual({'mailboxes': [self.DEFAULT]}, self.get_json('/api/mailboxes'))
        os.environ.pop('DASHBOARD_MAILBOX_LIBRARY')
        self.assertEqual({'mailboxes': [self.DEFAULT]}, self.get_json('/api/mailboxes'))

    def test_all_live_projections_follow_the_selected_mailbox_without_writing(self):
        self.scenario('', 'primary')
        self.scenario('managed-mailboxes/bravo', 'secondary')
        before = {path: (path.stat().st_mtime_ns, path.read_bytes())
                  for path in self.root.rglob('*') if path.is_file()}
        for query, project in (('', 'primary'), ('mailbox=default', 'primary'), ('mailbox=managed:bravo', 'secondary')):
            with self.subTest(query=query):
                self.assert_projected_routes(query, project)
        for path in ('/api/mailboxes', *(route + ('&' if '?' in route else '?') + 'mailbox=managed:bravo'
                                       for route in self.ROUTES)):
            for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
                with self.subTest(path=path, method=method):
                    status, body, _ = self.request(method, path)
                    self.assertEqual((405, {'error': {'code': 'read_only', 'message': 'This dashboard is read-only'}}),
                                     (status, json.loads(body)))
        self.assertEqual(before, {path: (path.stat().st_mtime_ns, path.read_bytes())
                                  for path in self.root.rglob('*') if path.is_file()})

    def test_all_projections_reject_invalid_mailbox_queries_with_a_fixed_body(self):
        self.scenario('managed-mailboxes/bravo', 'secondary')
        for path in self.ROUTES:
            separator = '&' if '?' in path else '?'
            for query in ('mailbox=missing', 'mailbox=', 'mailbox', 'mailbox=default&mailbox=',
                          'mailbox=managed%3A..%2Foutside', 'mailbox=managed%3Abravo%0A',
                          'mailbox=default&mailbox=managed:bravo', 'mode=demo&mailbox=managed:bravo'):
                with self.subTest(path=path, query=query):
                    self.assertEqual(self.INVALID, self.get_json(path + separator + query, 400))

    def test_demo_reads_only_the_bundled_root_with_default_selection(self):
        self.scenario('', 'primary')
        self.scenario('managed-mailboxes/bravo', 'secondary')
        self.scenario('fixture-checkout/demo', 'sample')
        with patch.object(server, 'ROOT', self.root / 'fixture-checkout'):
            for suffix in ('?mode=demo', '?mode=demo&mailbox=default'):
                payload = self.get_json('/api/dashboard' + suffix)
                self.assertEqual(('demo', ['sample']), (payload['mode'], [record['id'] for record in payload['projects']]))

    def test_isolated_reader_supplies_each_managed_projection_without_owning_default_mode(self):
        self.scenario('', 'primary')
        self.scenario('managed-mailboxes/bravo', 'secondary')
        socket_path = self.root / 'reader.sock'
        with (patch.dict(os.environ, {'DASHBOARD_MANAGED_READER': '1'}),
              patch.object(server, 'READER_SOCKET', socket_path),
              server.ManagedReaderServer(str(socket_path)) as reader):
            worker = threading.Thread(target=reader.serve_forever, daemon=True)
            worker.start()
            try:
                self.assertEqual({'mailboxes': [self.DEFAULT, {'id': 'managed:bravo', 'name': 'bravo'}]},
                                 self.get_json('/api/mailboxes'))
                self.assert_projected_routes('mailbox=managed:bravo', 'secondary')
                self.assert_projected_routes('mailbox=default', 'primary')
                for method, path, expected in (
                    ('GET', '/metrics', 404), ('GET', '/app.js', 404),
                    ('GET', '/api/dashboard', 400), ('GET', '/api/dashboard?mailbox=default', 400),
                    ('GET', '/api/dashboard?mode=demo&mailbox=managed:bravo', 400),
                    ('GET', '/api/dashboard?mailbox=managed:missing', 400),
                    ('POST', '/api/dashboard?mailbox=managed:bravo', 405),
                ):
                    with self.subTest(method=method, path=path):
                        conn = server.UnixHTTPConnection(str(socket_path))
                        try:
                            conn.request(method, path)
                            response = conn.getresponse()
                            self.assertEqual(expected, response.status)
                            body = json.loads(response.read())
                            if expected == 400:
                                self.assertEqual(self.INVALID, body)
                        finally:
                            conn.close()
            finally:
                reader.shutdown()
                worker.join(timeout=2)

    def test_unavailable_reader_preserves_default_and_demo_with_fixed_managed_errors(self):
        self.scenario('', 'primary')
        self.scenario('managed-mailboxes/bravo', 'secondary')
        self.scenario('fixture-checkout/demo', 'sample')
        with (patch.dict(os.environ, {'DASHBOARD_MANAGED_READER': '1'}),
              patch.object(server, 'READER_SOCKET', self.root / 'missing.sock'),
              patch.object(server, 'ROOT', self.root / 'fixture-checkout')):
            self.assertEqual({'mailboxes': [self.DEFAULT]}, self.get_json('/api/mailboxes'))
            self.assert_projected_routes('mailbox=default', 'primary')
            demo = self.get_json('/api/dashboard?mode=demo')
            self.assertEqual(['sample'], [record['id'] for record in demo['projects']])
            unavailable = {'error': {'code': 'mailbox_unavailable', 'message': 'Managed mailbox reader is unavailable'}}
            self.assertEqual(unavailable, self.get_json('/api/dashboard?mailbox=managed:bravo', 503))
            self.assertEqual(self.INVALID, self.get_json('/api/dashboard?mailbox=../bravo', 400))

    def test_public_catalog_filters_reader_rows_and_uses_labels_derived_from_ids(self):
        catalog = {'mailboxes': [
            {'id': 'managed:bravo', 'name': '/private/path'},
            {'id': 'managed:bravo', 'name': 'duplicate'},
            {'id': 'managed:Alpha'}, {'id': 'default'}, {'id': 'managed:../path'}, {'id': 42}, [],
        ]}
        with (patch.dict(os.environ, {'DASHBOARD_MANAGED_READER': '1'}),
              patch.object(server, 'UnixHTTPConnection') as connection):
            reply = connection.return_value.getresponse.return_value
            reply.status = 200
            reply.headers.get_content_type.return_value = 'application/json'
            reply.length = 0
            for body in (b'not-json', b'[]', b'{"mailboxes": "secret"}'):
                with self.subTest(body=body):
                    reply.read.return_value = body
                    self.assertEqual({'mailboxes': [self.DEFAULT]}, self.get_json('/api/mailboxes'))
            reply.read.return_value = json.dumps(catalog).encode()
            self.assertEqual({'mailboxes': [self.DEFAULT, {'id': 'managed:Alpha', 'name': 'Alpha'},
                                            {'id': 'managed:bravo', 'name': 'bravo'}]},
                             self.get_json('/api/mailboxes'))

    def test_reader_replaces_only_a_stale_socket_and_leaves_existing_files_and_listeners(self):
        path = self.root / 'reader.sock'
        path.write_text('existing fixture')
        with self.assertRaises(OSError):
            server.ManagedReaderServer(path)
        self.assertEqual('existing fixture', path.read_text())
        path.unlink()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
            stale.bind(str(path))
        self.assertTrue(path.is_socket())
        with server.ManagedReaderServer(path):
            self.assertEqual(0o666, path.stat().st_mode & 0o777)
            with self.assertRaises(OSError):
                server.ManagedReaderServer(path)
            self.assertTrue(path.is_socket())
        self.assertFalse(path.exists())

    def test_reader_sigterm_cleans_up_its_socket(self):
        path = self.root / 'reader.sock'
        command = [sys.executable, '-B', '-c',
                   'import sys; from pathlib import Path; import server; '
                   'server.READER_SOCKET = Path(sys.argv[1]); sys.exit(server.main())', str(path)]
        env = dict(os.environ, DASHBOARD_READER_ONLY='1')
        with subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as reader:
            try:
                deadline = time.monotonic() + 5
                while reader.poll() is None and time.monotonic() < deadline:
                    conn = server.UnixHTTPConnection(path)
                    try:
                        conn.request('GET', '/api/mailboxes')
                        response = conn.getresponse()
                        self.assertEqual(200, response.status)
                        response.read()
                    except (FileNotFoundError, ConnectionRefusedError):
                        time.sleep(0.01)
                    else:
                        break
                    finally:
                        conn.close()
                else:
                    self.fail('managed reader never started listening')
                reader.terminate()
                _, stderr = reader.communicate(timeout=5)
                self.assertEqual(0, reader.returncode, stderr)
                self.assertFalse(path.exists())
            finally:
                if reader.poll() is None:
                    reader.kill()


class RequestIdTests(ObservabilityTests):
    def test_every_response_carries_a_distinct_uuid4_request_id(self):
        cases = [('GET', '/healthz', 200), ('GET', '/nowhere', 404), ('POST', '/api/dashboard', 405),
                 ('HEAD', '/healthz', 501), ('GET', '/api/dashboard?mode=wat', 400)]
        ids = []
        for method, path, expected in cases:
            with self.subTest(method=method, path=path):
                status, _, headers = self.request(method, path)
                self.assertEqual(expected, status)
                self.assertRegex(headers['X-Request-Id'], REQUEST_ID_PATTERN)
                ids.append(headers['X-Request-Id'])
        self.assertEqual(len(cases), len(set(ids)))

    def test_request_id_in_the_response_header_matches_the_request_log_line(self):
        with self.assertLogs('dashboard', level='INFO') as logs:
            _, _, headers = self.request('GET', '/healthz')
        self.assertEqual([headers['X-Request-Id']], [r['request_id'] for r in self.request_lines(logs)])

    def test_unparsable_request_line_is_logged_with_a_request_id_and_leaks_no_parser_text(self):
        with self.assertLogs('dashboard', level='INFO') as logs:
            answer = self.raw(b'garbage\r\n\r\n')
        self.assertNotIn(b'Traceback', answer)
        self.assertNotIn(b'Bad request syntax', answer)
        self.assertEqual(1, len(self.request_lines(logs)))
        self.assertRegex(self.request_lines(logs)[0]['request_id'], REQUEST_ID_PATTERN)


class RejectedRequestTests(ObservabilityTests):
    def test_request_rejected_while_parsing_headers_answers_the_fixed_text_with_a_request_id(self):
        head, _, body = self.raw(b'GET /x HTTP/1.1\r\n' + b'X-H: 1\r\n' * 101).partition(b'\r\n\r\n')
        lines = head.decode().split('\r\n')
        headers = dict(line.split(': ', 1) for line in lines[1:])
        self.assertEqual('431', lines[0].split()[1])
        self.assertRegex(headers['X-Request-Id'], REQUEST_ID_PATTERN)
        self.assertEqual({'error': {'code': 'bad_request', 'message': 'Bad request'}}, json.loads(body))
        self.assertNotIn(b'Too many headers', body)


class MalformedTargetTests(ObservabilityTests):
    def answer_to(self, request_line):
        head, _, body = self.raw(request_line + b'\r\nConnection: close\r\n\r\n').partition(b'\r\n\r\n')
        lines = head.decode().split('\r\n')
        return int(lines[0].split()[1]), json.loads(body), dict(line.split(': ', 1) for line in lines[1:])

    def test_mutating_method_with_an_unparsable_target_is_405_with_a_request_id(self):
        status, body, headers = self.answer_to(b'POST http://[ HTTP/1.1')
        self.assertEqual(405, status)
        self.assertEqual('read_only', body['error']['code'])
        self.assertRegex(headers['X-Request-Id'], REQUEST_ID_PATTERN)

    def test_unsupported_method_with_an_unparsable_target_is_501_with_a_request_id(self):
        status, body, headers = self.answer_to(b'FOO http://[ HTTP/1.1')
        self.assertEqual(501, status)
        self.assertEqual({'error': {'code': 'unsupported_method', 'message': 'Unsupported method'}}, body)
        self.assertRegex(headers['X-Request-Id'], REQUEST_ID_PATTERN)

    def test_unparsable_target_is_logged_with_a_null_path(self):
        with self.assertLogs('dashboard', level='INFO') as logs:
            self.answer_to(b'POST http://[ HTTP/1.1')
            self.answer_to(b'FOO http://[ HTTP/1.1')
        self.assertEqual([('POST', None, 405), ('FOO', None, 501)],
                         [(r['method'], r['path'], r['status']) for r in self.request_lines(logs)])

    def test_unparsable_target_is_counted_under_the_invalid_route(self):
        before = {s: self.metric_value('dashboard_requests_total', route='invalid', status=s) for s in ('405', '501')}
        self.answer_to(b'POST http://[ HTTP/1.1')
        self.answer_to(b'FOO http://[ HTTP/1.1')
        for status in ('405', '501'):
            with self.subTest(status=status):
                self.assertEqual(before[status] + 1, self.metric_value('dashboard_requests_total', route='invalid', status=status))


class RequestLogTests(ObservabilityTests):
    def test_request_line_has_exactly_the_documented_fields_and_no_query(self):
        with self.assertLogs('dashboard', level='INFO') as logs:
            self.request('GET', '/healthz?token=SECRETVALUE&x=1')
        self.assertEqual(['INFO'], [r.levelname for r in logs.records])
        line = json.loads(logs.records[0].getMessage())
        self.assertEqual({'level', 'event', 'method', 'path', 'status', 'duration_ms', 'request_id'}, set(line))
        self.assertEqual(('info', 'request', 'GET', '/healthz', 200), (line['level'], line['event'], line['method'], line['path'], line['status']))
        self.assertIsInstance(line['duration_ms'], (int, float))
        self.assertGreaterEqual(line['duration_ms'], 0)
        self.assertNotIn('SECRETVALUE', logs.output[0])
        self.assertNotIn('?', logs.output[0])

    def test_request_line_records_the_status_of_error_and_rejected_requests(self):
        with self.assertLogs('dashboard', level='INFO') as logs:
            self.request('GET', '/nowhere')
            self.request('DELETE', '/api/dashboard')
        self.assertEqual([('GET', '/nowhere', 404), ('DELETE', '/api/dashboard', 405)],
                         [(r['method'], r['path'], r['status']) for r in self.request_lines(logs)])

    def test_rejected_request_is_logged_as_a_warning_http_error_with_the_request_id(self):
        with self.assertLogs('dashboard', level='INFO') as logs:
            _, _, headers = self.request('HEAD', '/healthz')
        errors = [r for r in logs.records if json.loads(r.getMessage())['event'] == 'http_error']
        self.assertEqual(1, len(errors))
        self.assertEqual('WARNING', errors[0].levelname)
        line = json.loads(errors[0].getMessage())
        self.assertEqual({'level': 'warning', 'event': 'http_error', 'message': line['message'], 'request_id': headers['X-Request-Id']}, line)

    def test_log_message_routes_to_the_dashboard_logger_as_json_with_the_request_id(self):
        handler = server.Handler.__new__(server.Handler)
        handler.request_id = 'rid-1'
        with self.assertLogs('dashboard', level='INFO') as logs:
            handler.log_message('%s went %s', 'thing', 'wrong')
        self.assertEqual({'level': 'info', 'event': 'http_message', 'message': 'thing went wrong', 'request_id': 'rid-1'},
                         json.loads(logs.records[0].getMessage()))

    def test_unparsable_request_line_logs_a_null_path_and_counts_as_invalid(self):
        before = self.metric_value('dashboard_requests_total', route='invalid', status='400')
        with self.assertLogs('dashboard', level='INFO') as logs:
            self.raw(b'garbage\r\n\r\n')
        self.assertEqual([(None, 400)], [(r['path'], r['status']) for r in self.request_lines(logs)])
        self.assertEqual(before + 1, self.metric_value('dashboard_requests_total', route='invalid', status='400'))


class ProjectionFailureTests(ObservabilityTests):
    ENDPOINTS = (('/api/dashboard', 'dashboard_payload', 'Dashboard data could not be read'),
                 ('/api/context?node=x', 'context_payload', 'Context data could not be read'),
                 ('/api/factory', 'factory_payload', 'Factory data could not be read'),
                 ('/api/governance', 'governance_payload', 'Governance data could not be read'))

    def test_failed_projection_logs_the_traceback_and_answers_only_the_fixed_text(self):
        for path, method, message in self.ENDPOINTS:
            with self.subTest(path=path), patch.object(server.Handler, method, side_effect=PermissionError(RAW_FAILURE)):
                with self.assertLogs('dashboard', level='ERROR') as logs:
                    status, body, headers = self.request('GET', path)
                self.assertEqual(500, status)
                self.assertEqual({'error': {'code': 'internal_error', 'message': message}}, json.loads(body))
                self.assertNotIn(b'Errno', body)
                self.assertNotIn(b'ghp_', body)
                self.assertNotIn(b'mailbox-secret', body)
                self.assertNotIn(RAW_FAILURE.encode(), b''.join(f'{k}{v}'.encode() for k, v in headers.items()))
                self.assertEqual(1, len(logs.records))
                record = logs.records[0]
                self.assertIsNotNone(record.exc_info)
                self.assertIs(PermissionError, record.exc_info[0])
                line = json.loads(record.getMessage())
                self.assertEqual({'level': 'error', 'event': 'projection_failed', 'projection': path.split('?')[0].rsplit('/', 1)[1],
                                  'request_id': headers['X-Request-Id']}, line)

    def test_raw_failure_text_is_not_part_of_the_request_log_line(self):
        with patch.object(server.Handler, 'dashboard_payload', side_effect=PermissionError(RAW_FAILURE)):
            with self.assertLogs('dashboard', level='INFO') as logs:
                self.request('GET', '/api/dashboard')
        request_line = next(r.getMessage() for r in logs.records if '"event": "request"' in r.getMessage())
        self.assertNotIn('ghp_', request_line)
        self.assertEqual(500, json.loads(request_line)['status'])

    def test_invalid_request_is_a_400_and_logs_no_traceback(self):
        with self.assertLogs('dashboard', level='INFO') as logs:
            status, _, _ = self.request('GET', '/api/dashboard?mode=wat')
        self.assertEqual(400, status)
        self.assertFalse([r for r in logs.records if r.levelname == 'ERROR'])


class ReadinessTests(ObservabilityTests):
    def test_ready_when_the_live_root_is_a_readable_directory(self):
        status, body, headers = self.request('GET', '/readyz')
        self.assertEqual((200, {'status': 'ready'}), (status, json.loads(body)))
        self.assertEqual('no-store', headers['Cache-Control'])
        self.assertEqual('nosniff', headers['X-Content-Type-Options'])
        self.assertEqual(CSP, headers['Content-Security-Policy'])
        self.assertEqual('application/json; charset=utf-8', headers['Content-Type'])

    def test_not_ready_when_the_live_root_is_missing(self):
        with patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root / 'absent')}):
            status, body, _ = self.request('GET', '/readyz')
        self.assertEqual((503, {'status': 'not_ready'}), (status, json.loads(body)))

    def test_not_ready_when_the_live_root_is_a_file(self):
        plain = self.root / 'plain.txt'
        plain.write_text('x')
        with patch.dict(os.environ, {'MAILBOX_ROOT': str(plain)}):
            status, body, _ = self.request('GET', '/readyz')
        self.assertEqual((503, {'status': 'not_ready'}), (status, json.loads(body)))

    @unittest.skipIf(hasattr(os, 'geteuid') and os.geteuid() == 0, 'root ignores directory permissions')
    def test_not_ready_when_the_live_root_is_unreadable(self):
        locked = self.root / 'locked'
        locked.mkdir()
        locked.chmod(0)
        try:
            with patch.dict(os.environ, {'MAILBOX_ROOT': str(locked)}):
                status, body, _ = self.request('GET', '/readyz')
        finally:
            locked.chmod(0o700)
        self.assertEqual((503, {'status': 'not_ready'}), (status, json.loads(body)))

    def test_not_ready_answers_carry_no_filesystem_detail(self):
        with patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root / 'absent')}):
            _, body, _ = self.request('GET', '/readyz')
        self.assertNotIn(str(self.root).encode(), body)

    def test_is_ready_treats_an_os_error_or_embedded_nul_as_not_ready(self):
        for failure in (OSError('boom'), ValueError('embedded null byte')):
            with self.subTest(failure=failure):
                broken = unittest.mock.Mock()
                broken.is_dir.side_effect = failure
                self.assertFalse(server.is_ready(broken))

    def test_mode_query_does_not_redirect_readiness_to_the_demo_root(self):
        with patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root / 'absent')}):
            status, _, _ = self.request('GET', '/readyz?mode=demo')
        self.assertEqual(503, status)

    def test_healthz_stays_ok_when_the_root_is_missing(self):
        with patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root / 'absent')}):
            status, body, _ = self.request('GET', '/healthz')
        self.assertEqual((200, {'status': 'ok'}), (status, json.loads(body)))

    def test_mutating_methods_on_readyz_and_metrics_are_rejected_with_405(self):
        for path in ('/readyz', '/metrics'):
            for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
                with self.subTest(path=path, method=method):
                    status, body, _ = self.request(method, path, body=b'{}')
                    self.assertEqual(405, status)
                    self.assertEqual('read_only', json.loads(body)['error']['code'])

    def test_readiness_and_metrics_requests_leave_the_mailbox_tree_unchanged(self):
        self.put('tasks/p/T1.json', {'id': 'T1'})
        before = sorted((str(p), p.stat().st_mtime_ns) for p in self.root.rglob('*'))
        self.request('GET', '/readyz')
        self.request('GET', '/metrics')
        self.assertEqual(before, sorted((str(p), p.stat().st_mtime_ns) for p in self.root.rglob('*')))


class MetricsTests(ObservabilityTests):
    def test_metrics_answer_uses_the_prometheus_text_content_type_and_security_headers(self):
        status, body, headers = self.request('GET', '/metrics')
        self.assertEqual(200, status)
        self.assertEqual('text/plain; version=0.0.4; charset=utf-8', headers['Content-Type'])
        self.assertEqual('no-store', headers['Cache-Control'])
        text = body.decode()
        for name, kind in (('dashboard_requests_total', 'counter'), ('dashboard_request_duration_seconds', 'summary')):
            self.assertIn(f'# TYPE {name} {kind}', text)
            self.assertIn(f'# HELP {name} ', text)

    def test_each_route_family_is_counted_under_its_closed_label(self):
        requests = [('/healthz', 'healthz', 200), ('/readyz', 'readyz', 200), ('/api/dashboard', 'dashboard', 200),
                    ('/api/context', 'context', 400), ('/api/factory', 'factory', 200), ('/api/governance', 'governance', 200),
                    ('/api/mailboxes', 'mailboxes', 200), ('/missing', 'not_found', 404)]
        before = {(r, s): self.metric_value('dashboard_requests_total', route=r, status=str(s)) for _, r, s in requests}
        for path, _, _ in requests:
            self.request('GET', path)
        for _, route, status in requests:
            with self.subTest(route=route):
                self.assertEqual(before[(route, status)] + 1, self.metric_value('dashboard_requests_total', route=route, status=str(status)))

    def test_static_files_are_counted_as_static_and_metrics_counts_itself(self):
        with patch.object(server, 'ROOT', self.root):
            (self.root / 'static').mkdir()
            (self.root / 'static' / 'app.js').write_text('x')
            static_before = self.metric_value('dashboard_requests_total', route='static', status='200')
            self.request('GET', '/app.js')
        self.assertEqual(static_before + 1, self.metric_value('dashboard_requests_total', route='static', status='200'))
        first = self.metric_value('dashboard_requests_total', route='metrics', status='200')
        self.assertEqual(first + 1, self.metric_value('dashboard_requests_total', route='metrics', status='200'))

    def test_query_text_never_becomes_a_label_value(self):
        self.request('GET', '/x?secret=TOPSECRET')
        self.request('GET', '/healthz?token=TOPSECRET')
        _, body, _ = self.request('GET', '/metrics')
        self.assertNotIn(b'TOPSECRET', body)
        self.assertNotIn(b'secret', body)
        self.assertGreaterEqual(self.metric_value('dashboard_requests_total', route='not_found', status='404'), 1)

    def test_every_label_in_the_exposition_belongs_to_the_closed_route_set(self):
        for path in ('/healthz', '/a/b/c', '/api/unknown', '/unity/Build/other.js', '/metrics/extra'):
            self.request('GET', path)
        self.raw(b'garbage\r\n\r\n')
        _, body, _ = self.request('GET', '/metrics')
        found = set(re.findall(r'route="([^"]*)"', body.decode()))
        self.assertTrue(found)
        self.assertLessEqual(found, ROUTE_LABELS)
        self.assertIn('invalid', found)

    def test_rejected_methods_are_labelled_by_path_with_their_numeric_status(self):
        post_before = self.metric_value('dashboard_requests_total', route='dashboard', status='405')
        head_before = self.metric_value('dashboard_requests_total', route='healthz', status='501')
        self.request('POST', '/api/dashboard')
        self.request('HEAD', '/healthz')
        self.assertEqual(post_before + 1, self.metric_value('dashboard_requests_total', route='dashboard', status='405'))
        self.assertEqual(head_before + 1, self.metric_value('dashboard_requests_total', route='healthz', status='501'))

    def test_failed_projection_is_counted_as_a_500_for_its_route(self):
        before = self.metric_value('dashboard_requests_total', route='factory', status='500')
        with patch.object(server.Handler, 'factory_payload', side_effect=OSError(RAW_FAILURE)), self.assertLogs('dashboard', level='ERROR'):
            self.request('GET', '/api/factory')
        self.assertEqual(before + 1, self.metric_value('dashboard_requests_total', route='factory', status='500'))

    def test_duration_sum_and_count_follow_the_request_count(self):
        count_before = self.metric_value('dashboard_request_duration_seconds_count', route='healthz')
        sum_before = self.metric_value('dashboard_request_duration_seconds_sum', route='healthz')
        for _ in range(3):
            self.request('GET', '/healthz')
        self.assertEqual(count_before + 3, self.metric_value('dashboard_request_duration_seconds_count', route='healthz'))
        self.assertGreater(self.metric_value('dashboard_request_duration_seconds_sum', route='healthz'), sum_before)

    def test_concurrent_requests_are_all_counted_exactly_once(self):
        total, workers = 40, 8
        before = self.metric_value('dashboard_requests_total', route='healthz', status='200')
        count_before = self.metric_value('dashboard_request_duration_seconds_count', route='healthz')
        barrier = threading.Barrier(workers)
        failures = []

        def hammer():
            barrier.wait()
            for _ in range(total // workers):
                if self.request('GET', '/healthz')[0] != 200:
                    failures.append(1)

        threads = [threading.Thread(target=hammer) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertEqual([], failures)
        self.assertEqual(before + total, self.metric_value('dashboard_requests_total', route='healthz', status='200'))
        self.assertEqual(count_before + total, self.metric_value('dashboard_request_duration_seconds_count', route='healthz'))


class RouteLabelTests(unittest.TestCase):
    def test_route_label_maps_paths_to_the_closed_set(self):
        cases = {None: 'invalid', '/healthz': 'healthz', '/readyz?x=1': 'readyz', '/metrics': 'metrics', '/api/dashboard?mode=demo': 'dashboard',
                 '/api/context': 'context', '/api/factory': 'factory', '/api/governance': 'governance', '/': 'static', '/app.js': 'static',
                 '/unity/Build/unity.wasm': 'static', '/x?secret': 'not_found', '/api/dashboard/': 'not_found', '': 'not_found'}
        for path, label in cases.items():
            with self.subTest(path=path):
                self.assertEqual(label, server.route_label(path))

    def test_request_path_drops_the_query_and_is_none_without_a_usable_target(self):
        cases = {None: None, 'http://[': None, '/healthz?token=SECRETVALUE': '/healthz', '/api/dashboard': '/api/dashboard', '': ''}
        for target, path in cases.items():
            with self.subTest(target=target):
                self.assertEqual(path, server.request_path(target))

    def test_route_label_of_a_malformed_target_is_invalid(self):
        self.assertEqual('invalid', server.route_label('http://['))

    def test_static_files_constant_lists_the_allow_listed_assets_and_unity_build_files(self):
        self.assertEqual({'/', '/app.js', '/theme.js', '/style.css', '/factory3d.js', '/governance.js'} | set(server.UNITY_BUILD_FILES),
                         set(server.STATIC_FILES))

    def test_request_metrics_render_is_deterministic_and_sorted(self):
        metrics = server.RequestMetrics()
        metrics.record('static', 200, 0.5)
        metrics.record('dashboard', 500, 0.25)
        metrics.record('dashboard', 500, 0.25)
        lines = metrics.render().decode().splitlines()
        self.assertEqual('dashboard_requests_total{route="dashboard",status="500"} 2', lines[2])
        self.assertEqual('dashboard_requests_total{route="static",status="200"} 1', lines[3])
        self.assertIn('dashboard_request_duration_seconds_sum{route="dashboard"} 0.500000', lines)
        self.assertIn('dashboard_request_duration_seconds_count{route="dashboard"} 2', lines)
        self.assertTrue(metrics.render().endswith(b'\n'))

if __name__ == '__main__':
    unittest.main()

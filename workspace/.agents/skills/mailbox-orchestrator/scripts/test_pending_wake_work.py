"""Regression fixtures for addressed mailbox work and its existing authority."""
import importlib
import json
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import status_round

ORCHESTRATOR = '00000000-0000-4000-8000-000000000011'
OTHER_ORCHESTRATOR = '00000000-0000-4000-8000-000000000012'
WORKER = '00000000-0000-4000-8000-000000000021'
OTHER_WORKER = '00000000-0000-4000-8000-000000000022'
TASK = '00000000-0000-4000-8000-000000000031'
PREREQUISITE = '00000000-0000-4000-8000-000000000032'
MESSAGE = '00000000-0000-4000-8000-000000000041'
REPORT = '00000000-0000-4000-8000-000000000042'
DECISION = '00000000-0000-4000-8000-000000000051'
OUTBOUND = '00000000-0000-4000-8000-000000000061'
REQUEST = '00000000-0000-4000-8000-000000000071'
OTHER_REQUEST = '00000000-0000-4000-8000-000000000072'
ISSUE = 'GEO-38500'
ROUTE = 'sample'
TASK_PATH = f'tasks/{ROUTE}/{TASK}.json'
DECISION_PATH = f'decisions/{TASK}/{DECISION}.json'
PENDING = f'jira-sync/pending/{REQUEST}.json'
MOMENT = '2026-11-29T20:41:50.627035+00:00'
INCIDENT = '00000000-0000-4000-8000-000000000091'
OTHER_INCIDENT = '00000000-0000-4000-8000-000000000092'


class WakeFixture:
    def __init__(self, root):
        self.root = root
        self.project = root / 'project'
        self.project.mkdir()
        self.loop = self.project / 'SKILL.md'
        self.loop.write_text('Synthetic project loop', encoding='utf-8')
        self.put('projects.json', {'projects': [{
            'id': ROUTE, 'working_directory': str(self.project), 'repository_path': str(self.project)}]})
        for folder in ('inbox', 'outbox', 'archive'):
            for route in ('orchestrator', ROUTE):
                (root / folder / route).mkdir(parents=True)
        self.registration('orchestrator', ORCHESTRATOR)
        self.registration('worker', WORKER)
        self.put('epics/TEST-1/scope.json', {'epic_key': 'TEST-1', 'enumeration_complete': True,
                                            'issue_keys': [ISSUE]})
        self.put('epics/TEST-1/issues.json', [{'key': ISSUE, 'projects': [ROUTE]}])
        self.task()

    def put(self, name, record):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding='utf-8')
        return path

    def read(self, name):
        return json.loads((self.root / name).read_text(encoding='utf-8'))

    def update(self, name, **fields):
        self.put(name, {**self.read(name), **fields})

    def registration(self, role, endpoint, **fields):
        cwd = self.root if role == 'orchestrator' else self.project
        project = None if role == 'orchestrator' else ROUTE
        return self.put(f'sessions/{role}--{endpoint}.json', {
            'role': role, 'project': project, 'session_id': endpoint, 'working_directory': str(cwd),
            'host': 'Codex', 'transport': 'codex_tui', 'status': 'registered', **fields})

    def task(self, task_id=TASK, **fields):
        return self.put(f'tasks/{ROUTE}/{task_id}.json', {
            'id': task_id, 'project': ROUTE, 'title': 'Synthetic scoped task', 'issue_key': ISSUE,
            'status': 'pending', 'depends_on': [], 'blockers': [], 'owner_session_id': None,
            'required_loop_skill': 'fixture.loop', 'required_loop_path': str(self.loop), **fields})

    def delivery(self, **fields):
        return self.put(f'deliveries/{TASK}.json', {
            'task_id': TASK, 'project': ROUTE, 'issue_key': ISSUE, 'delivery_stage': 'verification',
            'worker_endpoint': WORKER, 'orchestrator_session_id': ORCHESTRATOR, **fields})

    def decision(self, **fields):
        return self.put(DECISION_PATH, {
            'id': DECISION, 'task_id': TASK, 'project': ROUTE, 'type': 'post_merge_decision',
            'created_at': MOMENT, 'decision': 'accepted', 'from_session_id': ORCHESTRATOR,
            'worker_session_id': WORKER, 'request_id': REPORT, 'outbound_message_id': OUTBOUND,
            'next_action': 'Worker verification complete. Orchestrator owns administrative synchronization.',
            **fields})

    def jira(self, issue=ISSUE, **fields):
        return self.put(PENDING, {
            'id': REQUEST, 'issue': issue, 'event': 'verified', 'target_status': 'Closed',
            'assign_current_user': False, 'ref': DECISION_PATH, 'queued_at': MOMENT, **fields})

    def coordinator_inbox(self, **fields):
        return self.put(f'inbox/orchestrator/{REPORT}.json', {
            'id': REPORT, 'type': 'g1_request', 'task_id': TASK, 'created_at': MOMENT,
            'from_project': ROUTE, 'from_session_id': WORKER, 'to': 'orchestrator',
            'to_session_id': ORCHESTRATOR, **fields})

    def incident(self, incident_id=INCIDENT, **fields):
        return self.put(f'incidents/{incident_id}/opened.json', {
            'id': incident_id, 'type': 'incident_opened', 'detector': 'gate_request_waiting',
            'subject': 'task/request', 'first_seen': '2026-11-29T20:00:00Z', **fields})

    def worker_inbox(self, **fields):
        return self.put(f'inbox/{ROUTE}/{OUTBOUND}.json', {
            'id': OUTBOUND, 'type': 'g1_decision', 'task_id': TASK, 'created_at': MOMENT,
            'from': 'orchestrator', 'from_session_id': ORCHESTRATOR, 'to_project': ROUTE,
            'to_session_id': WORKER, 'executable': False, **fields})

    def dispatch(self, validate=False, archive=False, message_id=MESSAGE):
        import dispatch_gate
        with patch.object(dispatch_gate, 'datetime', wraps=datetime) as clock:
            clock.now.return_value = datetime.fromisoformat('2026-11-29T20:42:00+00:00')
            result = dispatch_gate.dispatch(self.root, TASK_PATH, WORKER, message_id=message_id)
            if not result['allowed']:
                raise AssertionError(result)
            path = self.root / result['message_path']
            validation = None
            if validate:
                validation = dispatch_gate.validate(self.root, result['message_path'], WORKER)
                if not validation['allowed']:
                    raise AssertionError(validation)
        if archive:
            path = path.rename(self.root / 'archive' / ROUTE / path.name)
        return path.relative_to(self.root).as_posix(), result, validation

    def snapshot(self):
        return {p.relative_to(self.root): p.read_bytes()
                for p in self.root.rglob('*.json') if p.is_file() and not p.is_symlink()}

    def close_request(self):
        self.put(f'jira-sync/done/{REQUEST}.json', {
            **self.read(PENDING), 'outcome': 'applied', 'completed_at': '2026-11-29T21:09:45Z'})


class PendingWorkTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.box = WakeFixture(Path(temporary.name).resolve())
        self.root = self.box.root

    def discover(self, endpoint=ORCHESTRATOR):
        pending = importlib.import_module('pending_wake_work')
        return pending.pending_work(self.root, endpoint, status_round)

    def by_kind(self, kind, endpoint=ORCHESTRATOR):
        return [row for row in self.discover(endpoint) if row['kind'] == kind]

    def assert_exact_action(self, row, endpoint, route, record_id, record_path):
        self.assertEqual((row['endpoint'], row['route'], row['record_id'], row['record_path']),
                         (endpoint, route, record_id, record_path))

    def test_open_incident_yields_one_exact_orchestrator_action_alongside_inbox_request(self):
        self.box.coordinator_inbox()
        self.box.incident()
        before = self.box.snapshot()
        [row] = self.by_kind('incident')
        self.assertEqual(row, dict(
            route='orchestrator', endpoint=ORCHESTRATOR, kind='incident', step='review_incident',
            record_id=INCIDENT, record_path=f'incidents/{INCIDENT}/opened.json', task_id=None, issue_key=None,
            action_key=f'incident:{INCIDENT}', host='Codex', session_id=ORCHESTRATOR,
            working_directory=str(self.root)))
        self.assertEqual(1, len(self.by_kind('orchestrator_request')))
        self.assertEqual(before, self.box.snapshot())

    def test_each_open_incident_gets_its_own_action_and_resolved_ones_none(self):
        self.box.incident()
        self.box.incident(OTHER_INCIDENT)
        self.assertEqual({f'incident:{INCIDENT}', f'incident:{OTHER_INCIDENT}'},
                         {row['action_key'] for row in self.by_kind('incident')})
        self.box.put(f'incidents/{INCIDENT}/resolved.json', {'id': INCIDENT, 'type': 'incident_resolved'})
        self.assertEqual([f'incident:{OTHER_INCIDENT}'], [row['action_key'] for row in self.by_kind('incident')])

    def test_incident_actions_go_only_to_a_registered_coordinator(self):
        self.box.incident()
        self.assertEqual([], self.by_kind('incident', WORKER))
        self.assertEqual([], self.by_kind('incident', OTHER_ORCHESTRATOR))

    def test_gate_loadable_reports_whether_the_dispatch_gate_imports(self):
        pending = importlib.import_module('pending_wake_work')
        work = pending.PendingWork(self.root, ORCHESTRATOR, status_round)
        self.assertIs(work.gate_loadable(), True)
        with patch.object(pending, 'gate_api', return_value=None):
            unloadable = pending.PendingWork(self.root, ORCHESTRATOR, status_round)
            self.assertIs(unloadable.gate_loadable(), False)

    def test_closure_resolves_legacy_decision_owner_with_empty_inbox_and_finished_task(self):
        self.box.registration('orchestrator', OTHER_ORCHESTRATOR)
        self.box.task(status='done')
        self.box.delivery(delivery_stage='complete')
        self.box.decision()
        self.box.jira()
        before = self.box.snapshot()
        rows = self.discover()
        self.assertEqual(len(rows), 1, rows)
        row = rows[0]
        self.assert_exact_action(row, ORCHESTRATOR, 'orchestrator', REQUEST, PENDING)
        self.assertEqual((row['kind'], row['jira_event'], row['issue_key'], row['task_id']),
                         ('jira_sync', 'verified', ISSUE, TASK))
        self.assertEqual([], self.discover(OTHER_ORCHESTRATOR))
        self.assertEqual([], list((self.root / 'inbox/orchestrator').iterdir()))
        self.assertEqual(before, self.box.snapshot())

    def test_conflicting_closure_ownership_fails_closed_for_both_coordinators(self):
        self.box.registration('orchestrator', OTHER_ORCHESTRATOR)
        self.box.decision()
        self.box.delivery(orchestrator_session_id=OTHER_ORCHESTRATOR)
        self.box.jira()
        self.assertEqual([], self.by_kind('jira_sync'))
        self.assertEqual([], self.by_kind('jira_sync', OTHER_ORCHESTRATOR))

    def test_completion_matches_the_queue_uuid_not_the_issue_only(self):
        self.box.decision()
        self.box.delivery()
        self.box.jira()
        self.box.put(f'jira-sync/done/{OTHER_REQUEST}.json', {
            **self.box.read(PENDING), 'id': OTHER_REQUEST, 'outcome': 'applied',
            'completed_at': '2026-11-29T21:02:30Z'})
        self.assertEqual([REQUEST], [item['record_id'] for item in self.by_kind('jira_sync')])
        self.box.close_request()
        self.assertEqual([], self.by_kind('jira_sync'))

    def test_unowned_legacy_queue_requires_unique_registered_coordinator(self):
        self.box.jira(ref='')
        self.assertEqual([REQUEST], [item['record_id'] for item in self.by_kind('jira_sync')])
        self.box.registration('orchestrator', OTHER_ORCHESTRATOR)
        self.assertEqual([], self.by_kind('jira_sync'))
        self.assertEqual([], self.by_kind('jira_sync', OTHER_ORCHESTRATOR))

    def test_archive_without_validation_remains_unscheduled(self):
        self.box.dispatch(archive=True)
        self.assertEqual([], self.discover())

    def test_validated_archived_assignment_uses_original_record_without_new_authority(self):
        self.box.registration('worker', OTHER_WORKER)
        path, gate, validation = self.box.dispatch(validate=True, archive=True)
        before = self.box.snapshot()
        [row] = self.discover()
        self.assert_exact_action(row, WORKER, ROUTE, MESSAGE, path)
        self.assertEqual((row['kind'], row['task_id'], row['issue_key']),
                         ('validated_assignment', TASK, ISSUE))
        self.assertEqual('validate', validation['operation'])
        self.assertEqual('dispatch', gate['operation'])
        self.assertFalse((self.root / gate['message_path']).exists())
        self.assertEqual(before, self.box.snapshot())

    def test_archived_validation_must_bind_the_original_message_and_endpoint(self):
        _, _, validation = self.box.dispatch(validate=True, archive=True)
        for mismatch in [{'message_id': REPORT}, {'endpoint': OTHER_WORKER}, {'allowed': False}]:
            with self.subTest(mismatch=mismatch):
                self.box.put(validation['audit_path'], {**validation, **mismatch})
                self.assertEqual([], self.discover())

    def test_tampered_archived_envelope_is_not_considered_validated(self):
        path, _, _ = self.box.dispatch(validate=True, archive=True)
        self.box.update(path, body='Synthetic tampered authority')
        self.assertEqual([], self.discover())

    def test_ready_execution_inbox_names_only_exact_worker_and_gate_record(self):
        self.box.registration('worker', OTHER_WORKER)
        path, _, _ = self.box.dispatch()
        [row] = self.discover()
        self.assert_exact_action(row, WORKER, ROUTE, MESSAGE, path)
        self.assertEqual('execution_request', row['kind'])

    def test_changed_dependency_after_archive_does_not_restore_execution(self):
        self.box.dispatch(validate=True, archive=True)
        self.box.task(PREREQUISITE, issue_key=None)
        self.box.update(TASK_PATH, depends_on=[PREREQUISITE])
        self.assertEqual([], self.discover())

    def test_eligible_but_changed_unclaimed_archived_task_needs_fresh_dispatch(self):
        from dispatch_gate import evaluate
        self.box.dispatch(validate=True, archive=True)
        self.box.update(TASK_PATH, description='Amended scope after validation.')
        current = evaluate(self.root, TASK_PATH)
        self.assertTrue(current['allowed'], current)
        self.assertEqual([], self.discover())

    def test_only_complete_claim_can_reconcile_stale_archived_assignment(self):
        archive, _, validation = self.box.dispatch(validate=True, archive=True)
        self.box.update(TASK_PATH, description='Amended scope after validation.')
        claim = {
            'owner_session_id': WORKER, 'status': 'in_progress', 'execution_message_id': MESSAGE,
            'validation_receipt': validation['audit_path'], 'claimed_at': '2026-11-29T20:42:10Z',
        }
        for mismatch in ({'owner_session_id': OTHER_WORKER}, {'execution_message_id': REPORT},
                         {'validation_receipt': 'dispatch-gates/example/unknown.json'},
                         {'claimed_at': '2026-11-29T20:41:50Z'}, {'claimed_at': None}):
            with self.subTest(mismatch=mismatch):
                self.box.update(TASK_PATH, **{**claim, **mismatch})
                self.assertEqual([], self.discover())
        self.box.update(TASK_PATH, **claim)
        before = self.box.snapshot()
        [row] = self.discover()
        self.assert_exact_action(row, WORKER, ROUTE, MESSAGE, archive)
        self.assertEqual((row['kind'], row['step'], row.get('requires_fresh_dispatch')),
                         ('validated_assignment', 'reconcile_archived_claim', True))
        self.assertEqual(before, self.box.snapshot())

    def test_task_claim_for_exact_message_and_execution_start_stops_archive_reminder(self):
        _, _, validation = self.box.dispatch(validate=True, archive=True)
        self.box.update(TASK_PATH, owner_session_id=WORKER, status='in_progress',
                        claimed_at='2026-11-29T20:42:10Z', started_at='2026-11-29T20:42:10Z',
                        execution_message_id=MESSAGE, validation_receipt=validation['audit_path'])
        self.assertEqual([], self.discover())

    def test_claim_without_execution_start_is_still_pending(self):
        _, _, validation = self.box.dispatch(validate=True, archive=True)
        self.box.update(TASK_PATH, owner_session_id=WORKER, status='in_progress',
                        claimed_at='2026-11-29T20:42:10Z', execution_message_id=MESSAGE,
                        validation_receipt=validation['audit_path'])
        self.assertEqual([MESSAGE], [row['record_id'] for row in self.by_kind('validated_assignment')])

    def test_only_exact_worker_progress_suppresses_validated_assignment(self):
        self.box.dispatch(validate=True, archive=True)
        path = f'outbox/{ROUTE}/{REPORT}.json'
        progress = {'id': REPORT, 'type': 'progress_report', 'created_at': '2026-11-29T20:43:00Z',
                    'task_id': TASK, 'from_project': ROUTE, 'from_session_id': WORKER, 'in_reply_to': MESSAGE}
        for unrelated in ({'from_session_id': OTHER_WORKER}, {'task_id': PREREQUISITE},
                          {'in_reply_to': OTHER_REQUEST}, {'type': 'status_report'}):
            with self.subTest(unrelated=unrelated):
                self.box.put(path, {**progress, **unrelated})
                self.assertEqual([MESSAGE], [row['record_id'] for row in self.by_kind('validated_assignment')])
        self.box.put(path, progress)
        self.assertEqual([], self.by_kind('validated_assignment'))

    def test_registration_status_requests_and_informational_replies_stay_quiet(self):
        self.box.registration('worker', OTHER_WORKER)
        status_round.request_round(self.root, ORCHESTRATOR,
                                   status_round.parse_aware('2026-11-29T20:45:00Z'))
        self.box.coordinator_inbox(type='status_report', status='idle', task_ids=[])
        self.assertEqual([], self.discover())

    def test_coordinator_inbox_routes_action_to_its_exact_registered_endpoint(self):
        self.box.registration('orchestrator', OTHER_ORCHESTRATOR)
        path = self.box.coordinator_inbox()
        [row] = self.by_kind('orchestrator_request')
        self.assert_exact_action(row, ORCHESTRATOR, 'orchestrator', REPORT,
                                 path.relative_to(self.root).as_posix())
        self.assertEqual([], self.by_kind('orchestrator_request', OTHER_ORCHESTRATOR))

    def test_role_only_reply_inherits_owner_of_original_request_with_two_coordinators(self):
        self.box.registration('orchestrator', OTHER_ORCHESTRATOR)
        self.box.worker_inbox(type='evidence_request', from_session_id=OTHER_ORCHESTRATOR)
        self.box.coordinator_inbox(type='post_merge_report', to_session_id=None, in_reply_to=OUTBOUND)
        self.assertEqual([], self.by_kind('orchestrator_request'))
        [row] = self.by_kind('orchestrator_request', OTHER_ORCHESTRATOR)
        self.assertEqual((row['endpoint'], row['record_id']), (OTHER_ORCHESTRATOR, REPORT))

    def test_status_report_requires_a_concrete_blocker_question_to_wake_coordinator(self):
        status_request = status_round.request_id('2026-11-29T20:30:00Z', ROUTE, WORKER)
        status_round.request_round(self.root, ORCHESTRATOR, datetime.fromisoformat('2026-11-29T20:30:00+00:00'))
        self.box.coordinator_inbox(type='status_report', status='blocked', task_ids=[TASK],
                                   in_reply_to=status_request)
        self.assertEqual([], self.discover())
        self.box.coordinator_inbox(type='status_report', status='blocked', task_ids=[TASK],
                                   in_reply_to=status_request, blocker={
                                       'question': 'Who owns the fixture dependency?',
                                       'context': 'Fixture ownership unrecorded.'})
        [row] = self.discover()
        self.assertEqual((row['kind'], row['step'], row['record_id']),
                         ('orchestrator_request', 'decide_blocker', REPORT))

    def test_worker_decision_inbox_routes_only_to_intended_session(self):
        self.box.registration('worker', OTHER_WORKER)
        path = self.box.worker_inbox()
        [row] = self.by_kind('worker_decision')
        self.assert_exact_action(row, WORKER, ROUTE, OUTBOUND, path.relative_to(self.root).as_posix())

    def test_accepted_decision_and_pending_request_are_one_logical_action(self):
        self.box.delivery(delivery_stage='ready')
        self.box.coordinator_inbox()
        [request] = self.by_kind('orchestrator_request')
        self.box.decision(type='g1_decision', next_action={'kind': 'dispatch', 'state': 'pending'})
        rows = self.discover()
        [decision] = [row for row in rows if row['route'] == 'orchestrator']
        self.assertEqual('orchestrator_decision', decision['kind'])
        self.assertEqual(request['action_key'], decision['action_key'])
        self.assert_exact_action(decision, ORCHESTRATOR, 'orchestrator', DECISION, DECISION_PATH)

    def test_gate_or_blocker_decision_with_unperformed_dispatch_can_wake_after_archive(self):
        self.box.delivery(delivery_stage='ready')
        for kind in ('g1_decision', 'g2_decision', 'blocker_resolution'):
            with self.subTest(kind=kind):
                self.box.decision(type=kind, next_action={'kind': 'dispatch', 'state': 'pending'})
                self.assertEqual([DECISION], [row['record_id'] for row in self.by_kind('orchestrator_decision')])

    def test_existing_dispatch_after_accepted_g1_is_the_effect_and_suppresses_coordinator_wake(self):
        self.box.delivery(delivery_stage='ready')
        self.box.decision(type='g1_decision', next_action='Gated resume under the accepted plan.')
        self.assertEqual([DECISION], [row['record_id'] for row in self.by_kind('orchestrator_decision')])
        self.box.dispatch()
        self.assertEqual([], self.by_kind('orchestrator_decision'))
        self.assertEqual([MESSAGE], [row['record_id'] for row in self.by_kind('execution_request')])

    def test_stale_present_dispatch_does_not_complete_accepted_g1_action(self):
        self.box.delivery(delivery_stage='ready')
        self.box.decision(type='g1_decision', next_action={'kind': 'dispatch', 'state': 'pending'})
        self.box.dispatch()
        self.assertEqual([], self.by_kind('orchestrator_decision'))
        self.box.update(TASK_PATH, description='Revised scoped task requires another dispatch.')
        self.assertEqual([DECISION], [row['record_id'] for row in self.by_kind('orchestrator_decision')])
        self.assertEqual([], self.by_kind('execution_request'))

    def test_unvalidated_archived_dispatch_does_not_complete_accepted_g1_action(self):
        self.box.delivery(delivery_stage='ready')
        self.box.decision(type='g1_decision', next_action={'kind': 'dispatch', 'state': 'pending'})
        self.box.dispatch(archive=True)
        self.assertEqual([DECISION], [row['record_id'] for row in self.by_kind('orchestrator_decision')])

    def test_accepted_g1_dispatch_effect_requires_named_message_when_bound(self):
        self.box.delivery(delivery_stage='ready')
        self.box.decision(type='g1_decision', next_action={
            'kind': 'dispatch', 'state': 'pending', 'message_id': OTHER_REQUEST})
        self.box.dispatch()
        self.assertEqual([DECISION], [row['record_id'] for row in self.by_kind('orchestrator_decision')])
        self.box.decision(type='g1_decision', next_action={
            'kind': 'dispatch', 'state': 'pending', 'message_id': MESSAGE})
        self.assertEqual([], self.by_kind('orchestrator_decision'))

    def test_accepted_reply_decision_does_not_wake_after_correlated_outbound_message_archived(self):
        self.box.delivery(delivery_stage='ready')
        self.box.decision(type='g1_decision', next_action='Send the worker the accepted decision.')
        self.assertEqual([DECISION], [row['record_id'] for row in self.by_kind('orchestrator_decision')])
        unrelated = self.box.worker_inbox(in_reply_to=OTHER_REQUEST)
        self.assertEqual([DECISION], [row['record_id'] for row in self.by_kind('orchestrator_decision')])
        self.box.worker_inbox(in_reply_to=REPORT).rename(self.root / 'archive' / ROUTE / unrelated.name)
        self.assertEqual([], self.by_kind('orchestrator_decision'))

    def test_structured_g2_merge_effect_matches_the_decision_binding(self):
        self.box.delivery(delivery_stage='review', g2_decision=OTHER_REQUEST, merge_sha='1' * 40)
        self.box.decision(type='g2_decision', next_action={'kind': 'merge', 'state': 'pending'})
        self.assertEqual([DECISION], [row['record_id'] for row in self.by_kind('orchestrator_decision')])
        self.box.delivery(delivery_stage='verification', g2_decision=DECISION_PATH, merge_sha='2' * 40)
        self.assertEqual([], self.by_kind('orchestrator_decision'))

    def test_published_gate_reply_does_not_complete_later_legacy_gated_resume(self):
        self.box.delivery(delivery_stage='ready')
        self.box.decision(type='g1_decision', next_action='Send the approved G1 reply, then gated resume in the worker.')
        self.box.worker_inbox(in_reply_to=REPORT)
        self.assertEqual([DECISION], [row['record_id'] for row in self.by_kind('orchestrator_decision')])
        self.box.decision(type='g1_decision', next_action='Send the reply, then do not gated resume.')
        self.assertEqual([], self.by_kind('orchestrator_decision'))

    def test_published_gate_reply_does_not_complete_legacy_g2_merge(self):
        self.box.delivery(delivery_stage='review')
        self.box.decision(type='g2_decision',
                          next_action='Send the approved G2 reply, then the orchestrator reviews and merges the PR.')
        self.box.worker_inbox(type='g2_decision', in_reply_to=REPORT)
        self.assertEqual([DECISION], [row['record_id'] for row in self.by_kind('orchestrator_decision')])
        self.box.delivery(delivery_stage='verification', g2_decision=DECISION_PATH, merge_sha='2' * 40)
        self.assertEqual([], self.by_kind('orchestrator_decision'))

    def test_worker_opening_pr_does_not_create_a_coordinator_merge_action(self):
        self.box.delivery(delivery_stage='review')
        self.box.decision(type='g2_decision',
                          next_action='Send the approved G2 reply so the worker can open a PR for merge review.')
        self.box.worker_inbox(type='g2_decision', in_reply_to=REPORT)
        self.assertEqual([], self.by_kind('orchestrator_decision'))

    def test_completed_structured_action_and_human_owned_action_are_quiet(self):
        self.box.delivery(delivery_stage='review')
        for step in ({'kind': 'merge', 'state': 'working'},
                     {'kind': 'merge', 'state': 'pending', 'owner': 'human'},
                     'Requires user approval before integration.'):
            with self.subTest(step=step):
                self.box.decision(type='g2_decision', next_action=step)
                self.assertEqual([], self.discover())

    def test_unregistered_or_held_coordinator_cannot_activate_cycle_work(self):
        self.box.dispatch()
        self.assertEqual([], self.discover(OTHER_ORCHESTRATOR))
        self.box.registration('orchestrator', ORCHESTRATOR, status='paused')
        self.assertEqual([], self.discover())

    def test_paused_worker_and_explicit_stop_task_do_not_wake(self):
        self.box.dispatch(archive=True, validate=True)
        self.box.registration('worker', WORKER, status='paused')
        self.assertEqual([], self.discover())
        self.box.registration('worker', WORKER)
        self.box.update(TASK_PATH, status='stopped')
        self.assertEqual([], self.discover())

    def test_completed_post_merge_effect_does_not_wake_again_when_queue_is_done(self):
        self.box.task(status='done')
        self.box.delivery(delivery_stage='complete')
        self.box.decision()
        self.assertEqual([DECISION], [row['record_id'] for row in self.by_kind('orchestrator_decision')])
        self.box.jira()
        self.box.close_request()
        self.assertEqual([], self.discover())

    def test_human_approval_holds_decision_even_with_concrete_followup(self):
        self.box.delivery()
        self.box.decision(next_action={'kind': 'merge', 'state': 'pending', 'waiting_for': 'human'},
                          verdict='approved_awaiting_user_merge')
        self.assertEqual([], self.discover())

    def test_unsafe_decision_ref_and_malformed_records_do_not_stop_valid_projection(self):
        self.box.registration('orchestrator', OTHER_ORCHESTRATOR)
        self.box.jira(ref='../secret.json')
        forged = self.box.put('invalid.json', {'id': DECISION, 'task_id': TASK, 'from_session_id': ORCHESTRATOR})
        decision = self.root / DECISION_PATH
        decision.parent.mkdir(parents=True)
        decision.symlink_to(forged)
        self.box.coordinator_inbox()
        self.box.put(f'jira-sync/pending/{OTHER_REQUEST}.json', {'id': OTHER_REQUEST, 'issue': []})
        before = self.box.snapshot()
        self.assertEqual([REPORT], [row['record_id'] for row in self.discover()])
        self.assertEqual(before, self.box.snapshot())

    def test_dispatch_gate_unavailable_does_not_turn_an_archive_into_authority(self):
        self.box.dispatch(validate=True, archive=True)
        projection = importlib.import_module('pending_wake_work')
        with patch.object(projection, 'gate_api', return_value=None):
            self.assertEqual([], self.discover())

    def test_jira_delivery_reference_must_match_issue_and_exact_owner(self):
        self.box.registration('orchestrator', OTHER_ORCHESTRATOR)
        self.box.delivery()
        delivery_reference = f'deliveries/{TASK}.json'
        self.box.jira(ref=delivery_reference)
        self.assertEqual([REQUEST], [row['record_id'] for row in self.by_kind('jira_sync')])
        self.box.delivery(issue_key='TEST-99')
        self.assertEqual([], self.by_kind('jira_sync'))

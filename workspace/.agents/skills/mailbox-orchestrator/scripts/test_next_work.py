"""Scoped next-work reconciliation on a synthetic mailbox with two worker endpoints."""
import contextlib
import importlib
import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import status_round
import status_round_runner as runner
import work_wake
from test_pending_wake_work import (DECISION_PATH, ISSUE, MOMENT, ORCHESTRATOR, OTHER_WORKER,
                                    REPORT, ROUTE, TASK, WORKER, WakeFixture)
from test_work_wake import FIRST, SECOND, THIRD, CONFIRMED, UNCONFIRMED

GOAL = '00000000-0000-4000-8000-000000000100'
READY = '00000000-0000-4000-8000-000000000101'
BUSY = '00000000-0000-4000-8000-000000000102'
EXTRA = '00000000-0000-4000-8000-000000000103'
READY_ISSUE = 'TEST-200'
BUSY_ISSUE = 'TEST-201'
GOAL_TIME = FIRST - timedelta(hours=1)
SCRIPTS = Path(__file__).resolve().parent
REPO = next(path for path in SCRIPTS.parents if (path / 'dispatch_gate.py').is_file())
INSTALL = REPO / 'scripts/prepare-team.sh'
INSTALLED = Path('.agents/skills/mailbox-orchestrator/scripts')


def evidence(label, value):
    if os.environ.get('SHOW_NEXT_WORK_PROOF') == '1':
        print(json.dumps({'scenario': label, 'evidence': value}, sort_keys=True))


class NextWorkCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.box = WakeFixture(self.root)
        self.next = importlib.import_module('next_work')
        self.clock_scripts = self.root / 'test-clock'
        self.clock_scripts.mkdir()
        (self.clock_scripts / 'sitecustomize.py').write_text('''import datetime
import os

class Fixed(datetime.datetime):
    @classmethod
    def now(cls, tz=None):
        at = cls.fromisoformat(os.environ['TEST_MAILBOX_CLOCK'])
        return at.astimezone(tz) if tz else at.astimezone().replace(tzinfo=None)

datetime.datetime = Fixed
''')
        self.box.registration('worker', OTHER_WORKER)
        loop = self.box.project / '.agents/skills/fixture.loop/SKILL.md'
        loop.parent.mkdir(parents=True)
        self.box.loop.rename(loop)
        self.box.loop = loop
        self.box.task(TASK, owner_session_id=WORKER, status='in_progress')
        self.box.task(READY, issue_key=READY_ISSUE, task_kind='baseline_g1')
        self.box.task(BUSY, issue_key=BUSY_ISSUE, status='in_progress', owner_session_id=OTHER_WORKER)
        self.box.put(f'tasks/{ROUTE}/{BUSY}.lock/owner.json', {'owner_session_id': OTHER_WORKER})
        self.issues([
            {'key': ISSUE, 'projects': [ROUTE], 'task_ids': [TASK]},
            {'key': READY_ISSUE, 'projects': [ROUTE], 'local_status': 'pending', 'task_ids': [READY]},
            {'key': BUSY_ISSUE, 'projects': [ROUTE], 'task_ids': [BUSY]},
        ])

    def issues(self, records):
        self.box.put('epics/TEST-1/scope.json', {
            'epic_key': 'TEST-1', 'enumeration_complete': True,
            'issue_keys': [issue['key'] for issue in records]})
        self.box.put('epics/TEST-1/issues.json', records)

    def activate(self, *scope):
        scope = list(scope or ['task:' + TASK, 'task:' + READY])
        self.next.set_goal(self.root, ORCHESTRATOR, GOAL, scope, now=GOAL_TIME)

    def complete(self, *, publish=True):
        self.box.task(TASK, status='done', owner_session_id=WORKER, evidence=['synthetic merge and proof'])
        self.box.delivery(delivery_stage='complete')
        decision = self.box.decision()
        if not publish:
            prepared = self.root / 'next-work/prepared' / decision.name
            prepared.parent.mkdir(parents=True, exist_ok=True)
            decision.rename(prepared)
        path = self.box.coordinator_inbox(type='post_merge_report', evidence=['synthetic proof'])
        if publish:
            path.rename(self.root / 'archive/orchestrator' / path.name)
        else:
            return prepared.relative_to(self.root).as_posix()

    def ready(self):
        self.activate()
        self.complete()

    def inspect(self):
        return self.next.inspect_next(self.root, ORCHESTRATOR)

    def dispatch(self):
        return self.next.dispatch_next(self.root, ORCHESTRATOR, TASK)

    def envelopes(self):
        return [record for path in self.root.glob('inbox/*/*.json')
                if (record := self.box.read(path))['type'] == 'execution_request']

    def assert_eligible(self, expected=READY, kind='baseline_g1'):
        result = self.inspect()
        self.assertEqual([(row['completed_task_id'], row['worker_endpoint'], row['task_id'], row['work_kind'])
                          for row in result['opportunities']], [(TASK, WORKER, expected, kind)], result)
        return result['opportunities'][0]

    def assert_blocked(self, detail):
        result = self.inspect()
        self.assertEqual(result['opportunities'], [], result)
        self.assertIn(detail, json.dumps([result['reason'], result['blocked']]).lower())
        dispatched = self.dispatch()
        self.assertNotEqual(dispatched.get('reason'), 'dispatched')
        return result

    def installed_cli(self, name, *args, allowed_exit=(0,), at=FIRST):
        command = [sys.executable, '-B', str(self.root / INSTALLED / name), '--root', str(self.root), *args]
        clock_env = {**os.environ, 'PYTHONPATH': str(self.clock_scripts), 'TEST_MAILBOX_CLOCK': at.isoformat()}
        run = subprocess.run(command, env=clock_env, capture_output=True, text=True, timeout=30, check=False)
        self.assertIn(run.returncode, allowed_exit, (run.stdout, run.stderr))
        return json.loads(run.stdout)

    def install(self):
        subprocess.run(['sh', str(INSTALL), str(self.root)], capture_output=True, text=True,
                       timeout=30, check=True)

    def checked_dispatch(self, result, task=READY, *, at=FIRST):
        self.assertEqual(result['reason'], 'dispatched', result)
        [message] = self.envelopes()
        self.assertEqual((message['task_id'], message['intended_endpoint']), (task, WORKER))
        self.assertEqual(result['message_path'], f'inbox/{ROUTE}/{message["id"]}.json')
        receipt = self.box.read(message['receipt_path'])
        self.assertEqual((receipt['allowed'], receipt['operation'], receipt['message_id'], receipt['endpoint']),
                         (True, 'dispatch', message['id'], WORKER))
        self.assertTrue(self.box.read(result['decision_path']))
        self.assertEqual(self.box.read(f'tasks/{ROUTE}/{BUSY}.json')['owner_session_id'], OTHER_WORKER)
        self.assertEqual(self.box.read(f'tasks/{ROUTE}/{BUSY}.lock/owner.json'), {'owner_session_id': OTHER_WORKER})
        validation = self.installed_cli('dispatch_task.py', 'validate', '--message', result['message_path'],
                                        '--worker-id', WORKER, at=at + timedelta(seconds=2))
        self.assertTrue(validation['allowed'], validation)
        self.assertEqual(validation['operation'], 'validate')
        self.assertEqual(validation['fingerprint'], receipt['fingerprint'])
        self.assertEqual(validation['task_id'], receipt['task_id'])
        return {'assignment': result, 'decision': self.box.read(result['decision_path']),
                'receipt': receipt, 'worker_validation': validation}


class NextWorkSelectionTests(NextWorkCase):
    def test_acceptance_assigns_exactly_one_task_then_recipient_validates(self):
        self.install()
        self.activate()
        owner = self.box.put(f'tasks/{ROUTE}/{TASK}.lock/owner.json', {'owner_session_id': WORKER})
        locks_before = sorted(lock.parent.name for lock in self.root.glob('tasks/*/*.lock/owner.json'))
        self.assertEqual(self.box.read(owner)['owner_session_id'], WORKER)
        prepared = self.complete(publish=False)
        owner.unlink()
        owner.parent.rmdir()
        self.assertEqual(self.inspect()['opportunities'], [])
        command = ['accept', '--endpoint', ORCHESTRATOR, '--decision-file', prepared]
        accepted = self.installed_cli('next_work.py', *command)
        self.assertEqual(self.box.read(accepted['acceptance_path']), self.box.read(prepared))
        proof = self.checked_dispatch(accepted)
        replayed = self.installed_cli('next_work.py', *command)
        self.assertEqual(replayed['reason'], 'already_dispatched')
        self.assertEqual(replayed['message_path'], accepted['message_path'])
        self.assertEqual(len(self.envelopes()), 1)
        locks_after = sorted(lock.parent.name for lock in self.root.glob('tasks/*/*.lock/owner.json'))
        self.assertEqual((len(locks_before), locks_after), (2, [BUSY + '.lock']))
        other = self.box.read(f'tasks/{ROUTE}/{BUSY}.json')
        self.assertEqual((other['owner_session_id'], other['status']), (OTHER_WORKER, 'in_progress'))
        evidence('immediate_completion', {'locks_before': locks_before, 'locks_after': locks_after,
                                         'uninterrupted_task': other, 'execution_envelopes': len(self.envelopes()),
                                         'command': ['next_work.py', *command], 'exit_code': 0, **proof})

    def test_partial_acceptance_retry_publishes_once_and_preserves_original_decision(self):
        self.install()
        self.activate()
        prepared_path = self.complete(publish=False)
        review = self.box.read(prepared_path)
        with patch('subprocess.run', side_effect=OSError('temporary synthetic gate failure')):
            result = self.next.accept_next(self.root, ORCHESTRATOR, review, now=FIRST)
        self.assertEqual(result['reason'], 'invalid_allocation_state')
        self.assertEqual(self.box.read(DECISION_PATH), review)
        [intent] = list((self.root / 'next-work/assignments').glob('*.json'))
        self.assertFalse(self.envelopes())
        original = intent.read_bytes()
        result = self.next.accept_next(self.root, ORCHESTRATOR, review, now=SECOND)
        self.checked_dispatch(result)
        self.assertEqual(intent.read_bytes(), original)
        self.assertEqual(self.next.accept_next(self.root, ORCHESTRATOR, dict(review, rationale='changed'))['reason'],
                         'acceptance_conflict')

    def test_unconfirmed_or_held_completion_cannot_publish_acceptance(self):
        self.activate()
        prepared = self.complete(publish=False)
        review = self.box.read(prepared)
        for changed in ({'from_session_id': OTHER_WORKER}, {'decision': 'returned'}, {'worker_session_id': OTHER_WORKER},
                        {'request_id': EXTRA}, {'created_at': 'invalid'}):
            with self.subTest(changed=changed):
                result = self.next.accept_next(self.root, ORCHESTRATOR, dict(review, **changed))
                self.assertEqual(result['reason'], 'acceptance_unconfirmed', result)
                self.assertFalse((self.root / DECISION_PATH).exists())
        work_wake.store_control(self.root, ORCHESTRATOR, 'paused', MOMENT)
        self.assertEqual(self.next.accept_next(self.root, ORCHESTRATOR, review)['reason'], 'coordinator_unavailable')
        self.assertFalse((self.root / DECISION_PATH).exists())
        self.assertFalse(self.envelopes())

    def test_integration_verified_phase_and_criterion_evidence_release_worker(self):
        self.ready()
        self.box.task(TASK, status='done', delivery_phase='integration_verified', owner_session_id=WORKER,
                      acceptance_criterion_evidence={'AC1': ['synthetic test passed']})
        self.box.delivery(delivery_stage='verification', delivery_phase='integration_verified')
        self.assert_eligible()

    def test_inspection_at_completion_is_read_only(self):
        self.ready()
        before = self.box.snapshot()
        self.assert_eligible()
        self.assertEqual(self.box.snapshot(), before)

    def test_two_competing_dispatches_share_one_assignment_and_one_envelope(self):
        self.install()
        self.ready()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.installed_cli(
                'next_work.py', 'dispatch', '--endpoint', ORCHESTRATOR, '--completion', TASK), range(2)))
        committed = [result for result in results if result['reason'] == 'dispatched']
        self.assertEqual(len(committed), 1, results)
        self.checked_dispatch(committed[0])

    def test_no_active_goal_leaves_released_worker_unassigned(self):
        self.complete()
        result = self.assert_blocked('goal')
        self.assertEqual(result['reason'], 'no_active_goal')
        self.assertEqual(self.envelopes(), [])
        evidence('no_active_goal', result)

    def test_all_three_control_states_on_either_endpoint_prevent_assignment(self):
        self.ready()
        for endpoint in (WORKER, ORCHESTRATOR):
            for hold in ('paused', 'stopped', 'status-only'):
                with self.subTest(endpoint=endpoint, hold=hold):
                    work_wake.store_control(self.root, endpoint, hold, MOMENT)
                    result = self.inspect()
                    self.assertEqual(result['opportunities'], [], result)
                    self.assertNotEqual(self.dispatch().get('reason'), 'dispatched')
                    self.assertEqual(self.envelopes(), [])
                    evidence(hold, result)
                    work_wake.store_control(self.root, endpoint, 'active', MOMENT)
        self.assert_eligible()

    def test_release_lock_must_really_be_gone(self):
        self.ready()
        lock = self.root / 'tasks' / ROUTE / (TASK + '.lock')
        lock.mkdir()
        evidence('release_lock', self.assert_blocked('lock'))
        self.assertEqual(self.envelopes(), [])
        lock.rmdir()
        self.assert_eligible()

    def test_unmet_dependency_cannot_be_dispatched(self):
        self.ready()
        self.box.update(f'tasks/{ROUTE}/{READY}.json', depends_on=[BUSY])
        result = self.inspect()
        self.assertFalse(result['opportunities'], result)
        [blocked] = result['blocked']
        self.assertEqual((blocked['scope_ref'], blocked['unmet_prerequisites']), ('task:' + READY, ['task:' + BUSY]))
        self.assertNotEqual(self.dispatch().get('reason'), 'dispatched')
        self.assertEqual(self.envelopes(), [])
        evidence('unmet_dependency', result)

    def test_implementation_needs_current_g1_for_this_worker_plan_and_branch(self):
        self.install()
        self.ready()
        self.box.update(f'tasks/{ROUTE}/{READY}.json', task_kind='implementation', plan_revision='p1')
        approval_path = f'decisions/{READY}/{EXTRA}.json'
        delivery_path = f'deliveries/{READY}.json'
        self.box.put(delivery_path, {'task_id': READY, 'project': ROUTE, 'delivery_phase': 'baseline_accepted',
                                     'baseline_report': 'synthetic proof', 'plan_revision': 'p1',
                                     'integration_branch': 'main', 'g1_decision_id': EXTRA})
        self.assertEqual(self.inspect()['reason'], 'g1_approval_required')
        approval = {'id': EXTRA, 'task_id': READY, 'project': ROUTE, 'type': 'g1_decision',
                    'decision': 'approved', 'created_at': MOMENT, 'plan_revision': 'p1',
                    'integration_branch': 'main', 'worker_session_id': WORKER, 'from_session_id': ORCHESTRATOR}
        for changed in ({'decision': 'returned'}, {'plan_revision': 'p2'}, {'integration_branch': 'other'},
                        {'worker_session_id': OTHER_WORKER}, {'from_session_id': OTHER_WORKER}):
            with self.subTest(changed=changed):
                self.box.put(approval_path, {**approval, **changed})
                self.assertEqual(self.inspect()['reason'], 'g1_approval_required')
        self.box.put(approval_path, approval)
        self.box.update(delivery_path, delivery_phase='g2_pending')
        self.assertEqual(self.inspect()['reason'], 'gate_pending')
        self.box.update(delivery_path, delivery_phase='baseline_accepted')
        self.assert_eligible(READY, 'implementation')
        result = self.dispatch()
        self.checked_dispatch(result)
        self.assertIn('G2', self.box.read(result['decision_path'])['scope_limit'])

    def unlinked_ready_stage_task(self, stage_on, stage='ready', field='delivery_stage', **task_fields):
        # No task_kind and no issue link in either direction; only the given stage field is recorded.
        self.ready()
        self.issues([{'key': ISSUE, 'projects': [ROUTE], 'task_ids': [TASK]},
                     {'key': READY_ISSUE, 'projects': [ROUTE], 'local_status': 'pending', 'task_ids': []},
                     {'key': BUSY_ISSUE, 'projects': [ROUTE], 'task_ids': [BUSY]}])
        staged = {field: stage}
        self.box.task(READY, issue_key=None, plan_revision='p1',
                      **(staged if stage_on == 'task' else {}), **task_fields)
        self.box.put(f'deliveries/{READY}.json', {
            'task_id': READY, 'project': ROUTE, 'plan_revision': 'p1', 'integration_branch': 'main',
            'baseline_report': 'synthetic proof', 'g1_decision_id': EXTRA,
            **(staged if stage_on == 'delivery' else {})})
        approval = self.root / f'decisions/{READY}/{EXTRA}.json'
        approval.unlink(missing_ok=True)
        return approval

    def approve_g1(self, approval):
        self.box.put(approval.relative_to(self.root).as_posix(), {
            'id': EXTRA, 'task_id': READY, 'project': ROUTE, 'type': 'g1_decision', 'decision': 'approved',
            'created_at': MOMENT, 'plan_revision': 'p1', 'integration_branch': 'main',
            'worker_session_id': WORKER, 'from_session_id': ORCHESTRATOR})

    def test_ready_stage_without_task_kind_or_issue_link_needs_g1_then_is_implementation(self):
        recorded = (('task', 'ready', 'delivery_stage'), ('delivery', 'ready', 'delivery_stage'),
                    ('delivery', 'baseline_accepted', 'delivery_phase'))
        for stage_on, stage, field in recorded:
            with self.subTest(stage_on=stage_on, stage=stage, field=field):
                approval = self.unlinked_ready_stage_task(stage_on, stage, field)
                self.assertEqual(self.inspect()['reason'], 'g1_approval_required')
                self.assertEqual(self.envelopes(), [])
                self.approve_g1(approval)
                self.assert_eligible(READY, 'implementation')

    def test_ready_stage_keeps_baseline_review_and_verification_classification(self):
        self.ready()
        cases = (('baseline_g1', 'ready', 'baseline_g1', None),
                 ('review', 'review', None, 'gate_pending'),
                 ('verification', 'ready', 'verification', None))
        for name, stage, task_kind, reason in cases:
            with self.subTest(case=name):
                self.box.task(READY, issue_key=READY_ISSUE, task_kind=task_kind, delivery_stage=stage)
                if reason:
                    self.assertEqual(self.inspect()['reason'], reason)
                else:
                    self.assert_eligible(READY, task_kind)

    def test_ready_stage_with_approved_g1_and_unfinished_dependency_publishes_nothing(self):
        self.approve_g1(self.unlinked_ready_stage_task('task', depends_on=[BUSY]))
        result = self.inspect()
        self.assertFalse(result['opportunities'], result)
        [blocked] = result['blocked']
        self.assertEqual((blocked['scope_ref'], blocked['unmet_prerequisites']), ('task:' + READY, ['task:' + BUSY]))
        self.assertNotEqual(self.dispatch().get('reason'), 'dispatched')
        self.assertEqual(self.envelopes(), [])

    def test_existing_outstanding_dispatch_occupies_released_endpoint(self):
        self.ready()
        import dispatch_gate
        self.box.task(EXTRA, task_kind='baseline_g1', issue_key=READY_ISSUE)
        previous = dispatch_gate.dispatch(self.root, f'tasks/{ROUTE}/{EXTRA}.json', WORKER)
        self.assertTrue(previous['allowed'], previous)
        result = self.inspect()
        self.assertFalse(result['opportunities'], result)
        self.assertNotEqual(self.dispatch().get('reason'), 'dispatched')
        self.assertEqual([message['task_id'] for message in self.envelopes()], [EXTRA])
        evidence('pending_execution', result)

    def test_worker_claim_on_different_task_blocks_even_if_candidate_is_ready(self):
        self.ready()
        self.box.task(EXTRA, owner_session_id=WORKER, status='in_progress', issue_key=BUSY_ISSUE)
        self.assertFalse(self.inspect()['opportunities'])
        self.assertNotEqual(self.dispatch().get('reason'), 'dispatched')
        self.assertEqual(self.envelopes(), [])

    def test_another_goals_task_is_never_selected(self):
        self.activate('task:' + TASK, 'task:' + BUSY)
        self.complete()
        self.assertFalse(self.inspect()['opportunities'])
        self.assertNotEqual(self.dispatch().get('reason'), 'dispatched')
        self.assertEqual(self.envelopes(), [])

    def test_candidate_order_follows_the_goal_and_skips_a_blocked_higher_priority_task(self):
        separate_issue = 'TEST-202'
        self.issues([*self.box.read('epics/TEST-1/issues.json'),
                     {'key': separate_issue, 'projects': [ROUTE], 'local_status': 'pending', 'task_ids': [EXTRA]}])
        self.box.task(EXTRA, task_kind='baseline_g1', issue_key=separate_issue)
        self.activate('task:' + EXTRA, 'task:' + READY, 'task:' + TASK)
        self.complete()
        self.assert_eligible(EXTRA)
        self.box.update(f'tasks/{ROUTE}/{EXTRA}.json', depends_on=[BUSY])
        self.assert_eligible(READY)

    def test_foreign_project_task_is_not_matched_to_a_free_worker(self):
        foreign = self.box.project.parent / 'foreign'
        foreign.mkdir()
        registry = self.box.read('projects.json')
        registry['projects'].append({'id': 'foreign', 'working_directory': str(foreign),
                                     'repository_path': str(foreign)})
        self.box.put('projects.json', registry)
        original = self.root / 'tasks' / ROUTE / (READY + '.json')
        data = self.box.read(original)
        original.unlink()
        self.box.put(f'tasks/foreign/{READY}.json', {**data, 'project': 'foreign'})
        self.ready()
        result = self.inspect()
        self.assertFalse(result['opportunities'], result)
        self.assertEqual(self.dispatch().get('reason'), 'project_mismatch')
        self.assertEqual(self.envelopes(), [])
        evidence('foreign_project', result)

    def test_worker_report_without_coordinator_acceptance_grants_no_followup(self):
        self.ready()
        (self.root / DECISION_PATH).unlink()
        self.assertFalse(self.inspect()['opportunities'])
        self.assertNotEqual(self.dispatch().get('reason'), 'dispatched')
        self.assertEqual(self.envelopes(), [])

    def test_existing_reservation_prevents_unrelated_work_and_can_match_its_own_candidate(self):
        self.box.task(EXTRA, task_kind='baseline_g1', issue_key=READY_ISSUE, owner_session_id=WORKER)
        self.ready()
        self.assertEqual(self.inspect()['reason'], 'worker_reserved')
        self.activate('task:' + READY, 'task:' + EXTRA, 'task:' + TASK)
        self.assert_eligible(EXTRA)

    def test_conflicting_sibling_issue_bindings_are_denied_but_one_story_and_its_child_are_allowed(self):
        records = self.box.read('epics/TEST-1/issues.json')
        parent = {'key': 'TEST-900', 'projects': [ROUTE], 'issue_type': 'Story', 'task_ids': [READY]}
        self.issues([parent, *records])
        self.ready()
        self.assertEqual(self.inspect()['reason'], 'ambiguous_scope')
        records[1].update(parent_key=parent['key'], issue_type='Sub-task')
        self.issues([parent, *records])
        self.assertEqual(self.assert_eligible()['issue_key'], READY_ISSUE)

    def test_issue_scope_can_start_from_a_snapshot_link_and_never_repeats_the_accepted_task(self):
        self.box.update(f'tasks/{ROUTE}/{TASK}.json', issue_key=None)
        self.activate('issue:' + ISSUE, 'task:' + READY)
        self.complete()
        self.box.update(f'tasks/{ROUTE}/{TASK}.json', issue_key=None)
        self.assert_eligible()
        self.activate('issue:' + ISSUE)
        self.assertEqual(self.inspect()['reason'], 'completion_already_accepted')

    def test_task_phase_change_or_unknown_typed_work_stays_unassigned(self):
        self.ready()
        task_path = f'tasks/{ROUTE}/{READY}.json'
        self.box.update(task_path, task_kind='unrecognized-fixture')
        self.assertEqual(self.inspect()['reason'], 'unrecognized_task_kind')
        self.box.update(task_path, task_kind='baseline_g1')
        issues = self.box.read('epics/TEST-1/issues.json')
        issues[1]['local_status'] = 'awaiting_verification'
        self.issues(issues)
        self.assertEqual(self.inspect()['reason'], 'remainder_changed')

    def test_explicit_issue_hold_remains_visible_without_creating_a_local_task(self):
        self.issue_only('blocked')
        self.assertEqual(self.inspect()['reason'], 'issue_blocked')
        self.assertFalse(self.envelopes())

    def test_candidate_lock_and_orphan_lock_with_unresolved_owner_each_block_eligibility(self):
        self.ready()
        for ident in (READY, EXTRA):
            with self.subTest(task=ident):
                lock = self.root / 'tasks' / ROUTE / (ident + '.lock')
                lock.mkdir()
                self.assertEqual(self.inspect()['reason'], 'active_lock')
                self.assertNotEqual(self.dispatch()['reason'], 'dispatched')
                lock.rmdir()
        self.assert_eligible()

    def test_goal_scoped_issue_respects_completed_phases_and_ambiguous_project_loops(self):
        self.issue_only('pending')
        other_loop = self.box.loop.parents[1] / 'other.loop/SKILL.md'
        other_loop.parent.mkdir()
        other_loop.write_text('Synthetic second loop')
        self.assertEqual(self.inspect()['reason'], 'project_loop_unresolved')
        other_loop.unlink()
        self.box.task(EXTRA, issue_key=READY_ISSUE, task_kind='baseline_g1', status='done', evidence=['prior G1'])
        self.assertEqual(self.inspect()['reason'], 'bounded_phase_already_completed')
        self.assertFalse(self.envelopes())

    def test_archived_validated_assignment_prevents_another_assignment_before_claim(self):
        self.ready()
        import dispatch_gate
        self.box.task(EXTRA, task_kind='baseline_g1', issue_key=READY_ISSUE)
        sent = dispatch_gate.dispatch(self.root, f'tasks/{ROUTE}/{EXTRA}.json', WORKER)
        self.assertTrue(sent['allowed'], sent)
        validated = dispatch_gate.validate(self.root, sent['message_path'], WORKER)
        self.assertTrue(validated['allowed'], validated)
        message = self.root / sent['message_path']
        message.rename(self.root / 'archive' / ROUTE / message.name)
        self.assertFalse(self.inspect()['opportunities'])
        self.assertNotEqual(self.dispatch().get('reason'), 'dispatched')
        self.assertEqual(self.envelopes(), [])

    def issue_only(self, status):
        (self.root / 'tasks' / ROUTE / (READY + '.json')).unlink()
        self.issues([
            {'key': ISSUE, 'projects': [ROUTE], 'task_ids': [TASK]},
            {'key': READY_ISSUE, 'projects': [ROUTE], 'local_status': status, 'evidence': ['merge abc'],
             'acceptance_criteria': ['A synthetic result is present']},
            {'key': BUSY_ISSUE, 'projects': [ROUTE], 'task_ids': [BUSY]},
        ])
        self.activate('task:' + TASK, 'issue:' + READY_ISSUE)
        self.complete()

    def generated_task(self, expected_kind):
        self.install()
        before = set(self.root.glob('tasks/*/*.json'))
        result = self.inspect()
        [candidate] = result['opportunities']
        self.assertEqual(candidate['work_kind'], expected_kind)
        self.assertEqual(set(self.root.glob('tasks/*/*.json')), before)
        dispatched = self.installed_cli('next_work.py', 'dispatch', '--endpoint', ORCHESTRATOR,
                                        '--completion', TASK, at=FIRST)
        proof = self.checked_dispatch(dispatched, task=candidate['task_id'])
        [created] = set(self.root.glob('tasks/*/*.json')) - before
        task = self.box.read(created)
        self.assertEqual(task['issue_key'], READY_ISSUE)
        self.assertEqual(task['project'], ROUTE)
        self.assertIn('merge abc', task['prior_evidence'])
        self.assertIn('A synthetic result is present', task['acceptance_criteria'])
        self.assertEqual(task['required_loop_skill'], 'fixture.loop')
        self.assertEqual(self.dispatch()['reason'], 'already_dispatched')
        self.assertEqual(set(self.root.glob('tasks/*/*.json')) - before, {created})
        evidence(expected_kind, {'task': task, **proof})
        return task

    def test_in_scope_issue_without_task_creates_only_a_baseline_and_g1_assignment(self):
        self.issue_only('pending')
        task = self.generated_task('baseline_g1')
        self.assertIn('G1', json.dumps(task))
        self.assertIn('baseline', json.dumps(task).lower())

    def test_integrated_issue_awaiting_verification_gets_only_verification(self):
        self.issue_only('awaiting_verification')
        task = self.generated_task('verification')
        self.assertIn('verif', (task['title'] + task['description']).lower())

    def test_generated_task_keeps_string_criteria_and_prior_evidence(self):
        self.issue_only('pending')
        records = self.box.read('epics/TEST-1/issues.json')
        records[1]['acceptance_criteria'] = 'A synthetic baseline includes existing behavior'
        self.issues(records)
        result = self.dispatch()
        self.assertEqual(result['reason'], 'dispatched', result)
        task = self.box.read(f"tasks/{ROUTE}/{result['task_id']}.json")
        self.assertEqual(task['acceptance_criteria'], [result['scope_limit'], records[1]['acceptance_criteria']])
        self.assertIn('merge abc', task['prior_evidence'])
        self.assertEqual(len(self.envelopes()), 1)

    def test_same_issue_can_advance_from_accepted_baseline_to_explicit_verification(self):
        self.activate('issue:' + ISSUE)
        self.complete()
        self.box.update(f'tasks/{ROUTE}/{TASK}.json', task_kind='baseline_g1')
        issue = {'key': ISSUE, 'projects': [ROUTE], 'task_ids': [TASK]}
        for status, prior in [('pending', []), ('awaiting_verification', [])]:
            self.issues([dict(issue, local_status=status, evidence=prior)])
            self.assertFalse(self.inspect()['opportunities'])
        self.issues([dict(issue, local_status='awaiting_verification', evidence=['integrated revision abc'])])
        result = self.dispatch()
        self.assertEqual((result['reason'], result.get('work_kind')), ('dispatched', 'verification'), result)
        self.assertNotEqual(result['task_id'], TASK)
        task = self.box.read(f"tasks/{ROUTE}/{result['task_id']}.json")
        self.assertIn('integrated revision abc', task['prior_evidence'])
        self.assertEqual(self.dispatch()['reason'], 'already_dispatched')
        self.assertEqual(len(self.envelopes()), 1)

    def test_held_issue_with_unmet_dependency_gets_no_generated_execution(self):
        self.issue_only('pending')
        records = self.box.read('epics/TEST-1/issues.json')
        records[1]['depends_on'] = [BUSY_ISSUE]
        self.issues(records)
        blocked = self.inspect()
        self.assertFalse(blocked['opportunities'])
        [row] = blocked['blocked']
        self.assertEqual((row['scope_ref'], row['unmet_prerequisites']), ('issue:' + READY_ISSUE, ['issue:' + BUSY_ISSUE]))
        self.assertNotEqual(self.dispatch().get('reason'), 'dispatched')
        self.assertEqual(self.envelopes(), [])


class NextWorkLifecycleTests(NextWorkCase):
    def cli(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = self.next.main(['--root', str(self.root), *args])
        return code, stdout.getvalue(), stderr.getvalue()

    def test_goal_amendment_keeps_activation_time_and_clearing_withdraws_it(self):
        self.ready()
        amendment = self.next.set_goal(self.root, ORCHESTRATOR, GOAL,
                                       ['task:' + READY, 'task:' + TASK], now=FIRST)
        self.assertEqual(amendment['activated_at'], GOAL_TIME.isoformat())
        self.assert_eligible()
        code, stdout, stderr = self.cli('clear', '--endpoint', ORCHESTRATOR)
        self.assertEqual((code, stderr, json.loads(stdout)['reason']), (0, '', 'no_active_goal'))
        for args in [('inspect', '--endpoint', ORCHESTRATOR),
                     ('dispatch', '--endpoint', ORCHESTRATOR, '--completion', TASK)]:
            self.assertEqual(json.loads(self.cli(*args)[1])['reason'], 'no_active_goal')

    def test_goal_cli_accepts_canonical_scope_and_refuses_bad_bindings_with_a_fixed_message(self):
        code, stdout, stderr = self.cli('goal', '--endpoint', ORCHESTRATOR, '--id', GOAL,
                                        '--scope', 'task:' + TASK, 'issue:' + READY_ISSUE)
        self.assertEqual((code, stderr, json.loads(stdout)['scope']), (0, '', ['task:' + TASK, 'issue:' + READY_ISSUE]))
        for args in [('goal', '--endpoint', WORKER, '--id', GOAL, '--scope', 'task:' + TASK),
                     ('goal', '--endpoint', ORCHESTRATOR, '--id', GOAL, '--scope', 'issue:/private/token'),
                     ('goal', '--endpoint', ORCHESTRATOR, '--id', GOAL, '--scope', 'task:' + TASK, 'task:' + TASK),
                     ('clear', '--endpoint', '../private/token'), ('unknown-private-command',)]:
            with self.subTest(args=args):
                code, stdout, stderr = self.cli(*args)
                self.assertEqual((code, stdout, stderr.strip()),
                                 (1, '', 'next_work: invalid arguments or unreadable allocation records'))

    def test_prepared_files_are_read_from_the_private_decision_folder_and_match_the_filename(self):
        self.activate()
        prepared = self.complete(publish=False)
        invalid_file = self.box.put('next-work/prepared/' + EXTRA + '.json', self.box.read(prepared))
        for name in (str(self.root / prepared), '../private/token', str(invalid_file.relative_to(self.root))):
            with self.subTest(name=name):
                code, text, error = self.cli('accept', '--endpoint', ORCHESTRATOR, '--decision-file', name)
                self.assertEqual((code, text, error.strip()),
                                 (1, '', 'next_work: invalid arguments or unreadable allocation records'))
        code, output, _ = self.cli('accept', '--endpoint', ORCHESTRATOR, '--decision-file', prepared)
        self.assertEqual((code, json.loads(output)['reason']), (0, 'dispatched'))

    def test_malformed_goal_scope_is_reported_without_repeating_its_content(self):
        self.ready()
        with patch.object(self.next, 'read_goal', side_effect=OSError('/synthetic-private/location')):
            self.assertEqual(self.inspect(), {'reason': 'invalid_allocation_state', 'opportunities': [], 'blocked': []})
            self.assertEqual(self.dispatch(), {'reason': 'invalid_allocation_state', 'opportunities': [], 'blocked': []})
        self.assertEqual(self.envelopes(), [])

    def test_stdin_acceptance_rejects_invalid_or_oversized_json_before_publication(self):
        self.activate()
        prepared = self.complete(publish=False)
        command = ('accept', '--endpoint', ORCHESTRATOR, '--decision-file', '-')
        for invalid in (b'{"private":', b' ' * (4 * 1024 * 1024 + 1)):
            with patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(invalid))):
                code, output, err = self.cli(*command)
            self.assertEqual((code, output, err.strip()),
                             (1, '', 'next_work: invalid arguments or unreadable allocation records'))
            self.assertFalse((self.root / DECISION_PATH).exists())
        with patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO((self.root / prepared).read_bytes()))):
            code, output, _ = self.cli(*command)
        self.assertEqual((code, json.loads(output)['reason']), (0, 'dispatched'))
        self.assertEqual(len(self.envelopes()), 1)

    def test_gate_denial_and_wrong_endpoint_ack_preserve_intent_without_execution(self):
        self.ready()
        for output, expected in [(subprocess.CompletedProcess([], 1, b''), 'dependency_gate_denied'),
                                 (subprocess.CompletedProcess([], 0, json.dumps(
                                     {'allowed': True, 'task_id': READY, 'endpoint': OTHER_WORKER})),
                                  'invalid_allocation_state')]:
            with patch('subprocess.run', return_value=output):
                self.assertEqual(self.dispatch()['reason'], expected)
            self.assertEqual(len(list(self.root.glob('next-work/assignments/*.json'))), 1)
            self.assertFalse(self.envelopes())

    def test_resume_after_gate_transport_error_reuses_original_published_decision(self):
        self.install()
        self.ready()
        with patch('subprocess.run', side_effect=OSError('/synthetic-private/location')):
            first = self.dispatch()
        self.assertEqual(first.get('reason'), 'invalid_allocation_state', first)
        self.assertEqual(self.envelopes(), [])
        decisions = list((self.root / 'next-work/assignments').glob('*.json'))
        self.assertEqual(len(decisions), 1)
        before = decisions[0].read_bytes()
        resumed = self.installed_cli('next_work.py', 'dispatch', '--endpoint', ORCHESTRATOR,
                                     '--completion', TASK)
        self.checked_dispatch(resumed)
        self.assertEqual(decisions[0].read_bytes(), before)

    def retry_after_second_review(self, decision):
        self.ready()
        with patch('subprocess.run', side_effect=OSError('gate temporarily unavailable')):
            self.assertEqual(self.dispatch()['reason'], 'invalid_allocation_state')
        [intent] = self.root.glob('next-work/assignments/*.json')
        original = intent.read_bytes()
        repeated = dict(self.box.read(DECISION_PATH), id=EXTRA, decision=decision, created_at=SECOND.isoformat())
        self.box.put(f'decisions/{TASK}/{EXTRA}.json', repeated)
        retried = self.dispatch()
        self.assertEqual(intent.read_bytes(), original)
        return retried

    def test_new_decision_accepting_same_report_can_resume_original_intent(self):
        result = self.retry_after_second_review('accepted')
        self.assertEqual(result['reason'], 'dispatched', result)
        self.assertEqual(self.dispatch()['reason'], 'already_dispatched')
        self.assertEqual(len(self.envelopes()), 1)

    def test_new_decision_returning_same_report_prevents_publication(self):
        result = self.retry_after_second_review('returned')
        self.assertNotIn(result['reason'], ('dispatched', 'already_dispatched'))
        self.assertFalse(self.envelopes())

    def test_new_dependency_after_dispatch_requires_reconciliation(self):
        self.ready()
        result = self.dispatch()
        self.assertEqual(result['reason'], 'dispatched')
        original = (self.root / result['message_path']).read_bytes()
        self.box.update(f'tasks/{ROUTE}/{READY}.json', depends_on=[BUSY])
        self.assertEqual(self.dispatch()['reason'], 'dispatch_needs_reconciliation')
        self.assertEqual((self.root / result['message_path']).read_bytes(), original)
        self.assertEqual(len(self.envelopes()), 1)

    def test_only_the_accepted_worker_report_can_release_the_endpoint(self):
        self.ready()
        self.box.update(f'archive/orchestrator/{REPORT}.json', from_session_id=OTHER_WORKER)
        self.assertEqual(self.inspect()['reason'], 'no_accepted_completion')
        self.assertEqual(self.dispatch()['reason'], 'no_accepted_completion')
        self.assertFalse(self.envelopes())

    def test_replacing_goal_fences_previous_completion_and_unavailable_coordinator(self):
        self.ready()
        self.next.set_goal(self.root, ORCHESTRATOR, EXTRA, ['task:' + TASK, 'task:' + READY], now=SECOND)
        self.assertEqual(self.inspect()['reason'], 'no_accepted_completion')
        self.box.registration('orchestrator', ORCHESTRATOR, status='quota_hold')
        self.assertEqual(self.inspect()['reason'], 'coordinator_unavailable')
        self.assertFalse(self.envelopes())


class NextWorkRecoveryTests(NextWorkCase):
    def tick(self, at, outcome):
        prompts = []

        def host(root, action, prompt, *, allowed):
            self.assertEqual(root, self.root)
            self.assertTrue(allowed())
            prompts.append(prompt)
            return outcome

        self.assertTrue(runner.run_tick(self.root, ORCHESTRATOR, at, status_round, notify=host))
        report = self.box.read('status-rounds/' + at.strftime(runner.TICK_NAME_FORMAT))
        return report, prompts

    def test_interruption_remains_visible_until_real_assignment_even_after_ack(self):
        self.install()
        self.ready()
        first, prompts = self.tick(FIRST, UNCONFIRMED)
        [row] = [r for r in first['wake'] if r['kind'] == 'next_work']
        self.assertEqual((row['route'], row['endpoint'], row['worker_endpoint'], row['task_id']),
                         ('orchestrator', ORCHESTRATOR, WORKER, READY))
        self.assertEqual((row['wake'], row['notification'], row['reason']),
                         ('unconfirmed', 'unconfirmed', 'recipient_unavailable'))
        self.assertTrue(any(WORKER in text and READY in text for text in prompts))
        self.assertEqual(self.envelopes(), [])
        marker = self.box.read(f'status-rounds/wake/orchestrator/{row["id"]}.json')
        self.assertIs(marker['executable'], False)
        second, _ = self.tick(SECOND, CONFIRMED)
        [retry] = [r for r in second['wake'] if r['kind'] == 'next_work']
        self.assertEqual((retry['action_id'], retry['wake']), (row['action_id'], 'confirmed'))
        self.assertNotEqual(row['id'], retry['id'])
        self.installed_cli('status_round_runner.py', 'wake-ack', '--route', 'orchestrator',
                           '--endpoint', ORCHESTRATOR, '--id', retry['id'], at=SECOND)
        third, _ = self.tick(THIRD, CONFIRMED)
        [after_ack] = [r for r in third['wake'] if r['kind'] == 'next_work']
        self.assertEqual(after_ack['action_id'], row['action_id'])
        dispatched = self.installed_cli('next_work.py', 'dispatch', '--endpoint', ORCHESTRATOR,
                                        '--completion', TASK, at=THIRD)
        proof = self.checked_dispatch(dispatched, at=THIRD)
        fourth, _ = self.tick(THIRD + timedelta(minutes=15), CONFIRMED)
        self.assertFalse([r for r in fourth.get('wake', []) if r['kind'] == 'next_work'])
        self.assertEqual(len(self.envelopes()), 1)
        evidence('interrupted_after_acceptance', {'reminder': marker, 'first_host_outcome': row,
                 'next_slot': retry, 'slot_after_ack': after_ack, **proof})

    def test_tick_and_completion_reconciliation_converge_on_one_assignment(self):
        self.install()
        self.ready()
        with ThreadPoolExecutor(max_workers=2) as pool:
            dispatch = pool.submit(self.installed_cli, 'next_work.py', 'dispatch',
                                   '--endpoint', ORCHESTRATOR, '--completion', TASK)
            tick = pool.submit(runner.run_tick, self.root, ORCHESTRATOR, FIRST, status_round,
                               notify=lambda *args, **kwargs: CONFIRMED)
            self.assertTrue(tick.result())
            self.checked_dispatch(dispatch.result())
        self.assertEqual(self.dispatch()['reason'], 'already_dispatched')
        self.assertEqual(len(self.envelopes()), 1)

    def test_tick_records_no_active_goal_reason_without_waking_for_work(self):
        self.complete()
        report, _ = self.tick(FIRST, CONFIRMED)
        self.assertEqual(report['next_work']['reason'], 'no_active_goal')
        self.assertFalse([r for r in report.get('wake', []) if r['kind'] == 'next_work'])

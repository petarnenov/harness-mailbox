"""The status runner delivers only concrete, still-eligible work in each UTC slot."""
import contextlib
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import status_round
import status_round_runner as runner
import pending_wake_work
import work_wake
from test_pending_wake_work import (DECISION, DECISION_PATH, INCIDENT, ISSUE, MESSAGE, ORCHESTRATOR,
                                    OTHER_ORCHESTRATOR, OTHER_WORKER, PENDING, PREREQUISITE, REPORT, REQUEST,
                                    ROUTE, TASK, WORKER, WakeFixture)
from test_status_round import install_layout

FIRST = datetime(2026, 11, 29, 20, 45, tzinfo=timezone.utc)
SECOND = datetime(2026, 11, 29, 21, 0, tzinfo=timezone.utc)
THIRD = datetime(2026, 11, 29, 21, 15, tzinfo=timezone.utc)
TURN_ID = '00000000-0000-4000-8000-000000000081'
UNCONFIRMED = {'notification': 'unconfirmed', 'wake': 'unconfirmed', 'reason': 'recipient_unavailable'}
CONFIRMED = {'notification': 'delivered', 'wake': 'confirmed', 'turn_id': TURN_ID}


class WorkWakeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.box = WakeFixture(self.root)

    def tick(self, at=FIRST, *, notify=None, endpoint=ORCHESTRATOR):
        if notify is None:
            return runner.run_tick(self.root, endpoint, at, status_round)
        return runner.run_tick(self.root, endpoint, at, status_round, notify=notify)

    def report(self, at=FIRST):
        name = status_round.floor_to_slot(at).strftime(runner.TICK_NAME_FORMAT)
        return self.box.read(f'{runner.TICK_DIRECTORY}/{name}')

    def wake_rows(self, at=FIRST):
        return self.report(at).get('wake', [])

    def cli(self, *args, at=FIRST):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = runner.main(['--root', str(self.root), *args], runner.Services(clock=lambda: at))
        return code, stdout.getvalue(), stderr.getvalue()

    def cli_json(self, *args, at=FIRST):
        code, stdout, stderr = self.cli(*args, at=at)
        self.assertEqual((code, stderr), (0, ''))
        return json.loads(stdout)

    def valid_archived(self):
        path, _, _ = self.box.dispatch(validate=True, archive=True)
        return path

    def queue_verified_closure(self):
        self.box.registration('orchestrator', OTHER_ORCHESTRATOR)
        self.box.task(status='done')
        self.box.delivery(delivery_stage='complete')
        self.box.decision()
        self.box.jira()

    def test_wake_round_publishes_an_incident_reminder_with_the_exact_incident_path(self):
        self.box.incident()
        notify = Mock(return_value=CONFIRMED)
        self.assertTrue(self.tick(notify=notify))
        [row] = self.wake_rows()
        incident_path = f'incidents/{INCIDENT}/opened.json'
        self.assertEqual((row['kind'], row['route'], row['endpoint'], row['record_id'],
                          row['record_path'], row['task_id'], row['issue_key'], row['publication']),
                         ('incident', 'orchestrator', ORCHESTRATOR, INCIDENT,
                          incident_path, None, None, 'published'))
        self.assertEqual(row['summary'], 'Review the open factory incident')
        marker = self.box.read(f'status-rounds/wake/orchestrator/{row["id"]}.json')
        self.assertEqual((marker['record_path'], marker['record_id'], marker['kind'], marker['executable']),
                         (incident_path, INCIDENT, 'incident', False))
        self.assertEqual(notify.call_count, 1)
        self.assertIn(incident_path, notify.call_args.args[2])

    def test_many_codex_queue_checks_select_the_full_round_only_once(self):
        ids = [f'00000000-0000-4000-8000-{index:012d}' for index in range(100, 185)]
        for ident in ids:
            self.box.incident(ident)
        checks = []

        def notify(root, action, prompt, *, allowed):
            checks.append([allowed(), allowed(), allowed()])
            return CONFIRMED

        with patch.object(pending_wake_work, 'pending_work', wraps=pending_wake_work.pending_work) as select:
            self.assertTrue(self.tick(notify=notify))
        self.assertEqual(checks, [[True, True, True]] * len(ids))
        self.assertCountEqual([(row['record_id'], row['notification'], row['wake']) for row in self.wake_rows()],
                              [(ident, 'delivered', 'confirmed') for ident in ids])
        self.assertEqual(select.call_count, 1)

    def test_recheck_refuses_a_g1_request_replaced_with_g2_at_the_same_path(self):
        self.box.coordinator_inbox()
        checks = []

        def notify(root, action, prompt, *, allowed):
            checks.append(allowed())
            self.box.update(action['record_path'], type='g2_request')
            checks.append(allowed())
            return CONFIRMED if checks[-1] else work_wake.outcome(reason='action_held')

        self.assertTrue(self.tick(notify=notify))
        self.assertEqual(checks, [True, False])
        [row] = self.wake_rows()
        self.assertEqual((row['notification'], row['wake']), ('not_attempted', 'not_attempted'))

    def test_recheck_copilot_denies_a_published_reminder_after_a_change_of_step(self):
        self.box.registration('orchestrator', ORCHESTRATOR, host='GitHub Copilot', transport='mailbox_files')
        for at, original, replacement in ((FIRST, 'g1_request', 'g2_request'),
                                          (SECOND, 'gate_request', 'resume_request')):
            with self.subTest(original=original):
                self.box.coordinator_inbox(type=original)
                self.assertTrue(self.tick(at, notify=Mock(return_value=UNCONFIRMED)))
                [row] = self.wake_rows(at)
                args = ('wake-check', '--route', 'orchestrator', '--endpoint', ORCHESTRATOR, '--id', row['id'])
                self.assertEqual(self.cli_json(*args, at=at), {'pending': True})
                self.box.update(row['record_path'], type=replacement)
                self.assertEqual(self.cli_json(*args, at=at), {'pending': False})

    def test_recheck_skips_unrelated_tasks_deliveries_and_decisions(self):
        request = self.box.coordinator_inbox()
        unrelated = {
            self.box.task(PREREQUISITE),
            self.box.put(f'deliveries/{PREREQUISITE}.json', {'task_id': PREREQUISITE}),
            self.box.put(f'decisions/{PREREQUISITE}/{DECISION}.json', {'id': DECISION, 'task_id': PREREQUISITE}),
        }
        reads = set()

        def notify(root, action, prompt, *, allowed):
            with patch.object(status_round.receive, 'envelope', wraps=status_round.receive.envelope) as read:
                pending = allowed()
                reads.update(call.args[0] for call in read.call_args_list)
            return CONFIRMED if pending else work_wake.outcome(reason='action_held')

        self.assertTrue(self.tick(notify=notify))
        self.assertIn(request, reads)
        self.assertEqual(reads & unrelated, set())
        [row] = self.wake_rows()
        self.assertEqual(row['notification'], 'delivered')

    def test_codex_queue_refuses_a_replaced_session_at_the_same_agent_endpoint(self):
        self.box.registration('orchestrator', ORCHESTRATOR, agent_id=ORCHESTRATOR)
        self.box.incident()
        checks = []

        def notify(root, action, prompt, *, allowed):
            checks.append(allowed())
            self.box.update(f'sessions/orchestrator--{ORCHESTRATOR}.json', session_id=OTHER_ORCHESTRATOR)
            checks.append(allowed())
            return CONFIRMED if checks[-1] else work_wake.outcome(reason='action_held')

        self.assertTrue(self.tick(notify=notify))
        self.assertEqual(checks, [True, False])
        [row] = self.wake_rows()
        self.assertEqual((row['notification'], row['wake']), ('not_attempted', 'not_attempted'))

    def test_each_host_rechecks_the_published_source_without_reselecting_the_round(self):
        original = runner.publish_record

        def publish_and_remove(folder, name, record):
            published = original(folder, name, record)
            if record.get('type') == 'work_wake' and record['record_id'] == MESSAGE:
                (self.root / record['record_path']).unlink()
            return published

        cases = ((FIRST, 'Claude Code', 'no_verified_host_channel'),
                 (SECOND, 'Codex', None),
                 (THIRD, 'GitHub Copilot', 'copilot_listener_has_not_confirmed'))
        self.box.coordinator_inbox()
        request = self.box.read(f'inbox/orchestrator/{REPORT}.json')
        for at, host, reason in cases:
            with self.subTest(host=host), patch.object(runner, 'publish_record', side_effect=publish_and_remove), \
                    patch.object(pending_wake_work, 'pending_work', wraps=pending_wake_work.pending_work) as select:
                self.box.registration('orchestrator', ORCHESTRATOR, host=host)
                self.box.put(f'inbox/orchestrator/{MESSAGE}.json', {**request, 'id': MESSAGE})
                notify = Mock(return_value=CONFIRMED)
                self.assertTrue(self.tick(at, notify=notify))
                rows = {row['record_id']: row for row in self.wake_rows(at)}
                valid, missing = rows[REPORT], rows[MESSAGE]
                self.assertEqual((missing['notification'], missing['wake'], missing['reason']),
                                 ('not_attempted', 'not_attempted', 'action_changed_or_held'))
                if host == 'Codex':
                    notify.assert_called_once()
                    self.assertEqual(notify.call_args.args[1]['record_id'], REPORT)
                    self.assertEqual((valid['notification'], valid['wake'], valid['turn_id']),
                                     ('delivered', 'confirmed', TURN_ID))
                else:
                    notify.assert_not_called()
                    self.assertEqual((valid['notification'], valid['wake'], valid['reason']),
                                     ('unconfirmed', 'unconfirmed', reason))
                if host == 'GitHub Copilot':
                    for row, expected in ((valid, True), (valid, True), (missing, False)):
                        result = self.cli_json('wake-check', '--route', 'orchestrator', '--endpoint',
                                               ORCHESTRATOR, '--id', row['id'], at=at)
                        self.assertEqual(result, {'pending': expected})
                self.assertEqual(select.call_count, 1)

    def test_unacknowledged_incident_is_reminded_again_in_the_next_slot(self):
        self.box.incident()
        notify = Mock(return_value=UNCONFIRMED)
        self.assertTrue(self.tick(notify=notify))
        self.assertTrue(self.tick(SECOND, notify=notify))
        self.assertEqual([INCIDENT], [row['record_id'] for row in self.wake_rows(SECOND)])
        self.assertEqual(notify.call_count, 2)

    def test_acknowledged_incident_stops_repeating_but_another_incident_still_wakes(self):
        self.box.incident()
        notify = Mock(return_value=CONFIRMED)
        self.assertTrue(self.tick(notify=notify))
        [row] = self.wake_rows()
        ack = ('wake-ack', '--route', 'orchestrator', '--endpoint', ORCHESTRATOR, '--id', row['id'])
        self.assertEqual(self.cli_json(*ack)['state'], 'acknowledged')
        self.assertTrue(self.tick(SECOND, notify=notify))
        self.assertEqual([], self.wake_rows(SECOND))
        self.assertEqual(notify.call_count, 1)
        other = '00000000-0000-4000-8000-000000000092'
        self.box.incident(other)
        self.assertTrue(self.tick(THIRD, notify=notify))
        self.assertEqual([other], [item['record_id'] for item in self.wake_rows(THIRD)])

    def test_resolved_incident_is_not_reminded(self):
        self.box.incident()
        self.box.put(f'incidents/{INCIDENT}/resolved.json', {'id': INCIDENT, 'type': 'incident_resolved'})
        self.assertTrue(self.tick(notify=Mock(return_value=CONFIRMED)))
        self.assertEqual([], self.wake_rows())

    def test_incident_reminder_with_a_tampered_path_is_refused_when_read(self):
        self.box.incident()
        self.assertTrue(self.tick(notify=Mock(return_value=CONFIRMED)))
        [row] = self.wake_rows()
        read = lambda: work_wake.read_reminder(self.root, 'orchestrator', ORCHESTRATOR, row['id'])
        self.assertEqual(read()['record_path'], f'incidents/{INCIDENT}/opened.json')
        for path in (f'incidents/{INCIDENT}/resolved.json', f'inbox/orchestrator/{INCIDENT}.json',
                     'incidents/%s/opened.json' % ORCHESTRATOR, f'../incidents/{INCIDENT}/opened.json', 7):
            with self.subTest(path=path):
                self.box.update(f'status-rounds/wake/orchestrator/{row["id"]}.json', record_path=path)
                with self.assertRaises(ValueError):
                    read()

    def test_dispatch_gate_load_failure_is_recorded_each_tick_with_fixed_text_only(self):
        raw = "Permission denied: '/private/data/token-from-failed-gate'"
        self.queue_verified_closure()
        notify = Mock(return_value=UNCONFIRMED)
        entry = {'step': 'dispatch_gate', 'reason': 'dispatch gate could not be loaded'}
        with patch.object(pending_wake_work, 'gate_directory', side_effect=OSError(raw)):
            self.assertTrue(self.tick(notify=notify))
            self.assertTrue(self.tick(SECOND, notify=notify))
        for moment in (FIRST, SECOND):
            report = self.report(moment)
            self.assertEqual([entry], [e for e in report['errors'] if e['step'] == 'dispatch_gate'])
            self.assertNotIn(raw, json.dumps(report))
        self.assertTrue(self.tick(THIRD, notify=notify))
        self.assertEqual([], [e for e in self.report(THIRD)['errors'] if e['step'] == 'dispatch_gate'])

    def test_first_slot_after_2241_points_to_exact_jira_request_even_without_inbox(self):
        self.queue_verified_closure()
        self.assertTrue(self.tick())
        rows = self.wake_rows()
        self.assertEqual([REQUEST], [row['record_id'] for row in rows],
                         'the 22:45 local slot should report the queued close request')
        [row] = rows
        self.assertEqual((row['route'], row['endpoint'], row['issue_key'], row['task_id'], row['record_path']),
                         ('orchestrator', ORCHESTRATOR, ISSUE, TASK, PENDING))
        self.assertEqual(row['publication'], 'published')
        self.assertEqual(list((self.root / 'inbox/orchestrator').iterdir()), [])
        self.assertTrue(self.report()['request']['published'])

    def test_validated_archived_assignment_is_visible_at_first_idle_worker_tick(self):
        path = self.valid_archived()
        self.assertTrue(self.tick())
        rows = self.wake_rows()
        self.assertEqual([MESSAGE], [row['record_id'] for row in rows],
                         'an archived assignment with a successful validation is still waiting to start')
        [row] = rows
        self.assertEqual((row['endpoint'], row['route'], row['record_path'], row['task_id'], row['kind']),
                         (WORKER, ROUTE, path, TASK, 'validated_assignment'))
        self.assertTrue((self.root / path).is_file())

    def test_repeat_slot_neither_notifies_nor_rewrites_then_next_slot_retries_if_pending(self):
        self.queue_verified_closure()
        notify = Mock(return_value=UNCONFIRMED)
        self.assertTrue(self.tick(notify=notify))
        [first] = self.wake_rows()
        before = self.box.snapshot()
        self.assertFalse(self.tick(notify=notify))
        self.assertEqual(notify.call_count, 1)
        self.assertEqual(self.box.snapshot(), before)
        self.assertTrue(self.tick(SECOND, notify=notify))
        [second] = self.wake_rows(SECOND)
        self.assertEqual(notify.call_count, 2)
        self.assertEqual((second['action_id'], second['record_id']), (first['action_id'], REQUEST))
        self.assertNotEqual(second['id'], first['id'])
        self.box.close_request()
        self.assertTrue(self.tick(THIRD, notify=notify))
        self.assertEqual([], self.wake_rows(THIRD))
        self.assertEqual(notify.call_count, 2)

    def test_paused_after_publication_prevents_send_and_same_slot_replay(self):
        self.valid_archived()
        notify = Mock(return_value=CONFIRMED)
        original = runner.publish_record

        def publish_and_pause(folder, name, record):
            published = original(folder, name, record)
            if record.get('type') == 'work_wake':
                self.cli_json('wake-control', '--endpoint', WORKER, '--state', 'paused')
            return published

        with patch.object(runner, 'publish_record', side_effect=publish_and_pause):
            self.assertTrue(self.tick(notify=notify))
        [row] = self.wake_rows()
        self.assertEqual((row['publication'], row['notification'], row['wake'], row['reason']),
                         ('published', 'not_attempted', 'not_attempted', 'action_changed_or_held'))
        notify.assert_not_called()
        self.cli_json('wake-control', '--endpoint', WORKER, '--state', 'active')
        self.assertFalse(self.tick(notify=notify))
        notify.assert_not_called()
        self.assertTrue(self.tick(SECOND, notify=notify))
        notify.assert_called_once()

    def test_paused_stopped_and_status_only_coordinator_keeps_status_collection(self):
        self.valid_archived()
        notify = Mock(return_value=CONFIRMED)
        for at, state in ((FIRST, 'paused'), (SECOND, 'stopped'), (THIRD, 'status-only')):
            with self.subTest(state=state):
                self.cli_json('wake-control', '--endpoint', ORCHESTRATOR, '--state', state, at=at)
                self.assertTrue(self.tick(at, notify=notify))
                self.assertTrue(self.report(at)['request']['published'])
                self.assertEqual(['not_published'], [row['publication'] for row in self.wake_rows(at)])
                self.assertEqual('action_changed_or_held', self.wake_rows(at)[0]['reason'])
        notify.assert_not_called()
        status = self.cli_json('status', at=THIRD)
        self.assertTrue(status['current_slot_recorded'])

    def test_active_worker_transport_leaves_session_to_continue(self):
        self.valid_archived()
        notify = Mock(return_value={
            'notification': 'not_attempted', 'wake': 'not_attempted', 'reason': 'recipient_busy'})
        self.assertTrue(self.tick(notify=notify))
        [row] = self.wake_rows()
        self.assertEqual((row['endpoint'], row['notification'], row['wake'], row['reason']),
                         (WORKER, 'not_attempted', 'not_attempted', 'recipient_busy'))
        notify.assert_called_once()
        self.assertEqual(notify.call_args.args[1]['record_id'], MESSAGE)

    def test_interrupted_after_publication_does_not_replay_host_attempt_in_same_slot(self):
        self.valid_archived()
        notify = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.tick(notify=notify)
        self.assertFalse((self.root / 'status-rounds' / FIRST.strftime(runner.TICK_NAME_FORMAT)).exists())
        self.assertEqual(len(list((self.root / 'status-rounds/wake' / ROUTE).glob('*.json'))), 1)
        self.assertTrue(self.tick(notify=notify))
        [row] = self.wake_rows()
        self.assertEqual((row['publication'], row['wake']), ('existing', 'unconfirmed'))
        notify.assert_called_once()

    def test_processing_ack_matches_exact_action_and_suppresses_it_in_next_slot(self):
        path = self.valid_archived()
        notify = Mock(return_value=CONFIRMED)
        self.assertTrue(self.tick(notify=notify))
        [row] = self.wake_rows()
        self.assertEqual((row['publication'], row['notification'], row['wake'], row['turn_id']),
                         ('published', 'delivered', 'confirmed', TURN_ID))
        original_prompt = notify.call_args.args[2]
        for detail in (path, MESSAGE, TASK, row['id']):
            self.assertIn(detail, original_prompt)
        marker = self.box.read(f'status-rounds/wake/{ROUTE}/{row["id"]}.json')
        self.assertIs(marker['executable'], False)
        self.assertNotEqual(self.cli('wake-ack', '--route', ROUTE, '--endpoint', OTHER_WORKER,
                                     '--id', row['id'])[0], 0)
        args = ('wake-ack', '--route', ROUTE, '--endpoint', WORKER, '--id', row['id'])
        self.assertEqual(self.cli_json(*args)['state'], 'acknowledged')
        self.assertEqual(self.cli_json(*args)['state'], 'already_acknowledged')
        progress = self.box.read(f'status-rounds/wake-progress/{WORKER}/{row["progress_id"]}.json')
        self.assertEqual((progress['id'], progress['reminder_id']), (row['progress_id'], row['id']))
        status = self.cli_json('status')['last_tick']['wake'][0]
        self.assertEqual(status['acknowledged_at'], '2026-11-29T20:45:00Z')
        self.queue_verified_closure()
        self.assertTrue(self.tick(SECOND, notify=notify))
        self.assertEqual([REQUEST], [item['record_id'] for item in self.wake_rows(SECOND)])

    def test_acknowledged_g1_review_does_not_suppress_new_decision_action(self):
        self.box.coordinator_inbox()
        notify = Mock(return_value=CONFIRMED)
        self.assertTrue(self.tick(notify=notify))
        [review] = self.wake_rows()
        self.assertEqual((review['kind'], review['record_id']), ('orchestrator_request', REPORT))
        self.cli_json('wake-ack', '--route', 'orchestrator', '--endpoint', ORCHESTRATOR, '--id', review['id'])
        self.box.decision(type='g1_decision', next_action={'kind': 'dispatch', 'state': 'pending'})
        self.assertTrue(self.tick(SECOND, notify=notify))
        [decision] = self.wake_rows(SECOND)
        self.assertEqual((decision['kind'], decision['record_id'], decision['record_path']),
                         ('orchestrator_decision', DECISION, DECISION_PATH))
        self.assertEqual(decision['action_id'], review['action_id'])
        self.assertNotEqual(decision['progress_id'], review['progress_id'])
        self.assertEqual(notify.call_count, 2)

    def test_review_and_decision_aliases_do_not_send_twice_after_interrupted_same_slot(self):
        self.box.coordinator_inbox()
        notify = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.tick(notify=notify)
        claims = self.root / 'status-rounds/wake/orchestrator'
        [first_claim] = sorted(claims.glob('*.json'))
        self.box.decision(type='g1_decision', next_action={'kind': 'dispatch', 'state': 'pending'})
        self.assertTrue(self.tick(notify=notify))
        [row] = self.wake_rows()
        self.assertEqual((row['publication'], row['id']), ('existing', first_claim.stem))
        persisted = json.loads(first_claim.read_text(encoding='utf-8'))
        self.assertEqual((row['record_id'], row['record_path'], row['progress_id']),
                         (persisted['record_id'], persisted['record_path'], persisted['progress_id']))
        self.assertEqual([first_claim], sorted(claims.glob('*.json')))
        notify.assert_called_once()

    def test_wake_check_is_read_only_and_denies_pause_and_exact_completed_jira(self):
        self.queue_verified_closure()
        self.box.registration('orchestrator', ORCHESTRATOR, host='GitHub Copilot', transport='mailbox_files')
        self.assertTrue(self.tick(notify=Mock(return_value=UNCONFIRMED)))
        [row] = self.wake_rows()
        args = ('wake-check', '--route', 'orchestrator', '--endpoint', ORCHESTRATOR, '--id', row['id'])
        before = self.box.snapshot()
        self.assertEqual(self.cli_json(*args), {'pending': True})
        self.assertEqual(self.cli_json(*args, at=SECOND), {'pending': False})
        self.assertEqual(self.box.snapshot(), before)
        self.cli_json('wake-control', '--endpoint', ORCHESTRATOR, '--state', 'paused')
        self.assertEqual(self.cli_json(*args), {'pending': False})
        self.cli_json('wake-control', '--endpoint', ORCHESTRATOR, '--state', 'active')
        self.assertEqual(self.cli_json(*args), {'pending': True})
        self.box.close_request()
        before = self.box.snapshot()
        self.assertEqual(self.cli_json(*args), {'pending': False})
        self.assertEqual(self.box.snapshot(), before)

    def test_wake_check_denies_review_after_existing_authority_changes_to_decision(self):
        self.box.registration('orchestrator', ORCHESTRATOR, host='GitHub Copilot', transport='mailbox_files')
        self.box.coordinator_inbox()
        self.assertTrue(self.tick(notify=Mock(return_value=UNCONFIRMED)))
        [review] = self.wake_rows()
        args = ('wake-check', '--route', 'orchestrator', '--endpoint', ORCHESTRATOR, '--id', review['id'])
        self.assertEqual(self.cli_json(*args), {'pending': True})
        self.box.decision(type='g1_decision', next_action={'kind': 'dispatch', 'state': 'pending'})
        self.assertEqual(self.cli_json(*args), {'pending': False})

    def test_wake_check_denies_only_after_bound_acknowledgment(self):
        self.box.registration('worker', WORKER, host='GitHub Copilot', transport='mailbox_files')
        self.valid_archived()
        self.assertTrue(self.tick(notify=Mock(return_value=UNCONFIRMED)))
        [row] = self.wake_rows()
        addressed = ('--route', ROUTE, '--endpoint', WORKER, '--id', row['id'])
        self.assertEqual(self.cli_json('wake-check', *addressed), {'pending': True})
        self.cli_json('wake-ack', *addressed)
        self.assertEqual(self.cli_json('wake-check', *addressed), {'pending': False})

    def test_wake_check_refuses_mismatched_endpoint_and_cannot_notify_through_wrong_host(self):
        self.valid_archived()
        self.assertTrue(self.tick(notify=Mock(return_value=UNCONFIRMED)))
        [row] = self.wake_rows()
        wrapper = ('wake-check', '--route', ROUTE, '--id', row['id'], '--endpoint')
        self.assertEqual(self.cli_json(*wrapper, WORKER), {'pending': False})
        code, out, err = self.cli(*wrapper, OTHER_WORKER)
        self.assertEqual((code, out, err), (1, '', runner.WAKE_LINE + '\n'))

    def test_malformed_progress_does_not_confirm_processing_or_block_next_slot(self):
        self.valid_archived()
        notify = Mock(return_value=UNCONFIRMED)
        self.assertTrue(self.tick(notify=notify))
        [row] = self.wake_rows()
        progress_path = f'status-rounds/wake-progress/{WORKER}/{row["progress_id"]}.json'
        cases = (
            (FIRST, SECOND, {'reminder_id': row['id'], 'recorded_at': 'invalid time'}),
            (SECOND, THIRD, {'reminder_id': TURN_ID, 'recorded_at': '2026-11-29T21:00:00Z'}),
        )
        for at, next_slot, evidence in cases:
            with self.subTest(evidence=evidence):
                self.box.put(progress_path, {'id': row['progress_id'], 'endpoint': WORKER,
                                             'route': ROUTE, 'state': 'processing', **evidence})
                status = self.cli_json('status', at=at)['last_tick']['wake'][0]
                self.assertNotIn('acknowledged_at', status)
                self.assertEqual(status['wake'], 'unconfirmed')
                self.assertTrue(self.tick(next_slot, notify=notify))
                self.assertEqual([MESSAGE], [item['record_id'] for item in self.wake_rows(next_slot)])
        self.assertEqual(notify.call_count, 3)

    def test_missing_endpoint_records_address_and_fixed_reason_even_on_raw_exception(self):
        self.queue_verified_closure()
        raw = "Permission denied: '/private/data/token-from-failed-host'"
        notify = Mock(side_effect=OSError(raw))
        self.assertTrue(self.tick(notify=notify))
        [row] = self.wake_rows()
        self.assertEqual((row['endpoint'], row['record_id'], row['record_path'], row['publication'],
                          row['notification'], row['wake'], row['reason']),
                         (ORCHESTRATOR, REQUEST, PENDING, 'published',
                          'unconfirmed', 'unconfirmed', 'host_channel_unavailable'))
        serialized = json.dumps(self.cli_json('status'))
        self.assertNotIn(raw, serialized)
        self.assertNotIn(str(self.root), serialized)
        self.assertNotIn('Traceback', serialized)

    def test_copilot_acceptance_and_session_ack_are_separately_reported(self):
        self.box.registration('worker', WORKER, host='GitHub Copilot', transport='mailbox_files')
        self.valid_archived()
        notify = Mock(return_value=CONFIRMED)
        self.assertTrue(self.tick(notify=notify))
        notify.assert_not_called()
        [row] = self.wake_rows()
        self.assertEqual((row['publication'], row['notification'], row['wake']),
                         ('published', 'unconfirmed', 'unconfirmed'))
        receipt = f'status-rounds/wake-receipts/{ROUTE}/{row["id"]}.json'
        self.box.put(receipt, {'id': row['id'], 'endpoint': OTHER_WORKER})
        status = self.cli_json('status')['last_tick']['wake'][0]
        self.assertEqual(status['notification'], 'unconfirmed')
        self.box.put(receipt, {'id': row['id'], 'endpoint': WORKER})
        status = self.cli_json('status')['last_tick']['wake'][0]
        self.assertEqual((status['notification'], status['wake']), ('delivered', 'unconfirmed'))
        self.cli_json('wake-ack', '--route', ROUTE, '--endpoint', WORKER, '--id', row['id'])
        status = self.cli_json('status')['last_tick']['wake'][0]
        self.assertEqual((status['notification'], status['wake']), ('delivered', 'confirmed'))

    def test_installed_runner_still_collects_status_when_wake_module_cannot_import(self):
        scripts = install_layout(self.root)
        module = scripts / 'work_wake.py'
        for broken in (False, True):
            with self.subTest(broken=broken):
                module.unlink(missing_ok=True)
                if broken:
                    module.write_text("raise RuntimeError('/private/secret-wake-setup')\n", encoding='utf-8')
                plain = """
from datetime import datetime
from pathlib import Path
import status_round, status_round_runner
status_round_runner.run_tick(Path('.').resolve(), __import__('sys').argv[1],
                             datetime.fromisoformat(__import__('sys').argv[2]), status_round)
"""
                moment = SECOND if broken else FIRST
                result = subprocess.run([sys.executable, '-B', '-c', plain, ORCHESTRATOR, moment.isoformat()],
                                        cwd=self.root, env={'PYTHONPATH': str(scripts)},
                                        capture_output=True, text=True, timeout=15, check=False)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, '', ''))
                report = self.report(moment)
                self.assertTrue(report['request']['published'])
                self.assertFalse(self.wake_rows(moment))
                self.assertFalse((self.root / 'status-rounds/wake').exists())
                self.assertNotIn('/private/secret-wake-setup', json.dumps(report))
        self.assertIsNotNone(self.report(SECOND)['collect'])


class RecordPathTests(unittest.TestCase):
    INCIDENT_PATH = f'incidents/{INCIDENT}/opened.json'

    def action(self, **fields):
        return {'route': 'orchestrator', 'endpoint': ORCHESTRATOR, 'kind': 'incident', 'record_id': INCIDENT,
                'record_path': self.INCIDENT_PATH, 'action_key': f'incident:{INCIDENT}', **fields}

    def test_incident_accepts_only_its_own_opened_json_path(self):
        self.assertTrue(work_wake.valid_record_path('incident', INCIDENT, self.INCIDENT_PATH))
        for path in (f'incidents/{INCIDENT}/resolved.json', f'incidents/{REPORT}/opened.json',
                     f'inbox/orchestrator/{INCIDENT}.json', f'incidents/{INCIDENT}/opened.json/',
                     f'/incidents/{INCIDENT}/opened.json', f'../incidents/{INCIDENT}/opened.json'):
            with self.subTest(path=path):
                self.assertFalse(work_wake.valid_record_path('incident', INCIDENT, path))

    def test_other_kinds_reject_the_incident_path(self):
        for kind in ('orchestrator_request', 'jira_sync', 'validated_assignment', 'next_work', None):
            with self.subTest(kind=kind):
                self.assertFalse(work_wake.valid_record_path(kind, INCIDENT, self.INCIDENT_PATH))

    def test_other_kinds_still_require_a_uuid_filename_matching_the_record_id(self):
        good = f'inbox/orchestrator/{REPORT}.json'
        self.assertTrue(work_wake.valid_record_path('orchestrator_request', REPORT, good))
        for path in ('inbox/orchestrator/not-a-uuid.json', 'inbox/orchestrator/opened.json',
                     f'inbox/orchestrator/{INCIDENT}.json'):
            with self.subTest(path=path):
                self.assertFalse(work_wake.valid_record_path('orchestrator_request', REPORT, path))

    def test_safe_action_accepts_the_incident_action_and_rejects_tampered_paths(self):
        self.assertTrue(work_wake.safe_action(self.action()))
        self.assertFalse(work_wake.safe_action(self.action(record_path=f'incidents/{INCIDENT}/resolved.json')))
        self.assertFalse(work_wake.safe_action(self.action(record_path=None)))
        self.assertFalse(work_wake.safe_action(self.action(kind='orchestrator_request')))

    def test_incident_is_a_known_action_and_review_incident_a_known_step(self):
        self.assertIn('incident', work_wake.ACTIONS)
        self.assertIn('review_incident', work_wake.STEPS)
        self.assertIn(work_wake.ACTIONS['incident'], work_wake.SUMMARIES)
        self.assertIn(work_wake.STEPS['review_incident'], work_wake.SUMMARIES)

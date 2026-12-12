import json
import shutil
import tempfile
import unittest
from pathlib import Path

import delivery_process
import server
from factory_floor import build_factory, with_open_incidents

try:
    import factory_fixture as fixture
except ModuleNotFoundError:  # run as tests.test_factory_floor from the repository root
    from tests import factory_fixture as fixture

ALPHA, BETA, GHOST_SESSION = fixture.ALPHA, fixture.BETA, fixture.GHOST_SESSION
stamp = fixture.stamp
MALFORMED = 'malformed factory event'
EVERY_FIXTURE_TASK = sorted([*fixture.STATION_TASKS.values(), fixture.REFUSED_G1, fixture.REFUSED_G2, fixture.RETURNED, fixture.COMPLETE])


class FactoryCase(unittest.TestCase):
    """A temporary mailbox holding the two worker lanes; `full_mailbox` adds the fixture's tasks and reports."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        fixture.put_sessions(self.root)

    def full_mailbox(self):
        fixture.put_tasks(self.root)
        fixture.put_status_reports(self.root)

    def put(self, relative, record):
        return fixture.put(self.root, relative, record)

    def task(self, task_id, stages_at, decisions=None, owner=ALPHA, project='proj-alpha', status='in_progress'):
        fixture.put_task(self.root, project, task_id, owner, stages_at, decisions, status)

    def owned_task_record(self, task_id, owner=ALPHA):
        self.put(f'tasks/proj-alpha/{task_id}.json', {'id': task_id, 'project': 'proj-alpha', 'owner_session_id': owner})

    def payload(self):
        return build_factory(server.build_dashboard(self.root), self.root, server.read_json, 'live')

    def events_of(self, task_id):
        return [event for event in self.payload()['events'] if event['task_id'] == task_id]

    def steps_of(self, task_id):
        return [(event['kind'], event['stage']) for event in self.events_of(task_id)]

    def lane(self, session_id):
        return next(lane for lane in self.payload()['lanes'] if lane['session_id'] == session_id)


class LaneTests(FactoryCase):
    def test_one_lane_per_worker_session_record(self):
        lanes = self.payload()['lanes']
        self.assertEqual([(ALPHA, 'proj-alpha'), (BETA, 'proj-beta')], [(lane['session_id'], lane['project']) for lane in lanes])
        self.assertEqual({'session_id': ALPHA, 'project': 'proj-alpha', 'session_name': 'alpha-worker', 'registered_status': 'active',
                          'last_seen_at': stamp(200), 'last_status': None, 'incidents': [], 'unresponsive': False, 'agent_id': ''}, lanes[0])

    def test_orchestrator_records_and_records_without_session_id_or_project_give_no_lane(self):
        records = {'no-id': {'role': 'worker', 'project': 'proj-alpha'},
                   'empty-id': {'role': 'worker', 'session_id': '', 'project': 'proj-alpha'},
                   'number-id': {'role': 'worker', 'session_id': 7, 'project': 'proj-alpha'},
                   'no-project': {'role': 'worker', 'session_id': 'sess-x'},
                   'empty-project': {'role': 'worker', 'session_id': 'sess-x', 'project': ''},
                   'no-role': {'session_id': 'sess-x', 'project': 'proj-alpha'},
                   'other-role': {'role': 'orchestrator', 'session_id': 'sess-x', 'project': 'proj-alpha'}}
        for name, record in records.items():
            with self.subTest(name):
                path = self.put(f'sessions/{name}.json', record)
                self.assertEqual([ALPHA, BETA], [lane['session_id'] for lane in self.payload()['lanes']])
                path.unlink()

    def test_two_records_of_one_session_give_one_lane(self):
        self.put('sessions/a-first.json', {'session_id': ALPHA, 'project': 'proj-zeta', 'role': 'worker', 'session_name': 'first'})
        lanes = self.payload()['lanes']
        self.assertEqual([BETA, ALPHA], [lane['session_id'] for lane in lanes])
        self.assertEqual(('proj-zeta', 'first'), (lanes[1]['project'], lanes[1]['session_name']))

    def test_lanes_are_sorted_by_project_then_session_id(self):
        for session_id, project in (('sess-zzz', 'proj-alpha'), ('sess-aaa', 'proj-beta')):
            self.put(f'sessions/{session_id}.json', {'session_id': session_id, 'project': project, 'role': 'worker'})
        self.assertEqual([ALPHA, 'sess-zzz', 'sess-aaa', BETA], [lane['session_id'] for lane in self.payload()['lanes']])

    def test_session_values_that_are_not_text_are_null(self):
        self.put('sessions/odd.json', {'session_id': 'sess-odd', 'project': 'proj-alpha', 'role': 'worker', 'session_name': 5,
                                       'status': ['active'], 'last_seen_at': 1.5})
        self.assertEqual({'session_id': 'sess-odd', 'project': 'proj-alpha', 'session_name': None, 'registered_status': None,
                          'last_seen_at': None, 'last_status': None, 'incidents': [], 'unresponsive': False, 'agent_id': ''}, self.lane('sess-odd'))

    def test_stations_are_the_four_delivery_stages_in_order(self):
        self.assertEqual(['investigating', 'implementation', 'review', 'verification'], self.payload()['stations'])

    def test_a_removed_session_record_removes_its_lane_and_its_boxes(self):
        self.full_mailbox()
        before = self.payload()
        self.assertEqual({ALPHA, BETA}, {box['session_id'] for box in before['boxes']})
        (self.root / 'sessions' / 'beta-worker.json').unlink()
        after = self.payload()
        box_ids = {box['task_id'] for box in after['boxes']}
        self.assertEqual([ALPHA], [lane['session_id'] for lane in after['lanes']])
        self.assertEqual({ALPHA}, {box['session_id'] for box in after['boxes']})
        self.assertTrue({event['task_id'] for event in after['events']} <= box_ids)
        self.assertNotIn(fixture.COMPLETE, box_ids)

    def test_a_task_owned_by_a_session_without_a_record_has_no_box(self):
        self.full_mailbox()
        payload = self.payload()
        self.assertNotIn(GHOST_SESSION, [lane['session_id'] for lane in payload['lanes']])
        self.assertNotIn(fixture.GHOST, [box['task_id'] for box in payload['boxes']])
        self.assertNotIn(fixture.GHOST, [event['task_id'] for event in payload['events']])

    def test_every_station_has_a_box_and_boxes_are_sorted_by_task_id(self):
        self.full_mailbox()
        boxes = self.payload()['boxes']
        self.assertEqual(EVERY_FIXTURE_TASK, [box['task_id'] for box in boxes])
        review_box = next(box for box in boxes if box['task_id'] == fixture.STATION_TASKS['review'])
        self.assertEqual({'task_id': 'T-STATION-3', 'title': 'Title of T-STATION-3', 'project': 'proj-beta', 'session_id': BETA,
                          'stage': 'review', 'issue_keys': []}, review_box)

    def test_a_box_rides_the_lane_of_its_owner_whatever_the_task_project(self):
        self.task('T-1', [('investigating', 1)], project='proj-beta')
        self.assertEqual([{'task_id': 'T-1', 'title': 'Title of T-1', 'project': 'proj-beta', 'session_id': ALPHA,
                           'stage': 'investigating', 'issue_keys': []}], self.payload()['boxes'])

    def test_a_box_carries_the_sorted_ticket_keys_its_task_names_even_unresolved(self):
        self.put('tasks/proj-alpha/T-1.json', {'id': 'T-1', 'project': 'proj-alpha', 'owner_session_id': ALPHA,
                                               'issue_key': 'QA-9', 'issue_keys': ['QA-3', 'QA-9', 'QA-1']})
        self.put('deliveries/T-1.json', {'task_id': 'T-1', 'delivery_stage': 'investigating', 'history': fixture.history(('investigating', 1))})
        self.assertEqual([['QA-1', 'QA-3', 'QA-9']], [box['issue_keys'] for box in self.payload()['boxes']])

    def test_a_box_of_a_task_without_ticket_keys_has_an_empty_list(self):
        self.task('T-1', [('investigating', 1)])
        self.assertEqual([[]], [box['issue_keys'] for box in self.payload()['boxes']])

    def test_box_stage_is_the_delivery_stage_of_the_dashboard(self):
        self.task('T-1', [('investigating', 1)])
        self.put('deliveries/T-1.json', {'delivery_stage': 'verification', 'history': fixture.history(('investigating', 1))})
        self.assertEqual(['verification'], [box['stage'] for box in self.payload()['boxes']])

    def test_task_with_an_unsafe_identifier_has_no_box(self):
        for task_id in ('bad id', '.hidden'):
            with self.subTest(task_id):
                self.put('tasks/proj-alpha/unsafe.json', {'id': task_id, 'project': 'proj-alpha', 'owner_session_id': ALPHA})
                self.put(f'deliveries/{task_id}.json', {'delivery_stage': 'investigating', 'history': fixture.history(('investigating', 1))})
                payload = self.payload()
                self.assertEqual(([], []), (payload['boxes'], payload['warnings']))



def open_incident(incident_id, detector, subject):
    return {'id': incident_id, 'detector': detector, 'subject': subject}


class LaneIncidentTests(FactoryCase):
    ALPHA_SUBJECT = f'proj-alpha/{ALPHA}'

    def payload_with(self, open_incidents):
        return build_factory(server.build_dashboard(self.root), self.root, server.read_json, 'live', open_incidents)

    def lane_incidents(self, open_incidents):
        return {lane['session_id']: lane['incidents'] for lane in self.payload_with(open_incidents)['lanes']}

    def test_build_factory_without_open_incidents_gives_every_lane_an_empty_list(self):
        self.assertEqual({ALPHA: [], BETA: []}, {lane['session_id']: lane['incidents'] for lane in self.payload()['lanes']})

    def test_worker_incidents_with_the_exact_subject_are_listed_in_the_given_order(self):
        incidents = [open_incident('i-1', 'worker_unresponsive', self.ALPHA_SUBJECT), open_incident('i-2', 'worker_blocked', self.ALPHA_SUBJECT),
                     open_incident('i-3', 'worker_blocked', f'proj-beta/{BETA}')]
        self.assertEqual({ALPHA: ['i-1', 'i-2'], BETA: ['i-3']}, self.lane_incidents(incidents))

    def test_near_miss_subjects_and_other_detectors_are_excluded(self):
        subjects = [f'proj-alpha/{ALPHA} ', f'proj-beta/{ALPHA}', f'proj-alpha/{ALPHA}x', ALPHA, f'{ALPHA}/proj-alpha', f'PROJ-ALPHA/{ALPHA}']
        incidents = [open_incident(f'near-{number}', 'worker_blocked', subject) for number, subject in enumerate(subjects)]
        incidents += [open_incident(f'other-{detector}', detector, self.ALPHA_SUBJECT)
                      for detector in ('task_orphaned', 'dispatch_refused', 'status_runner_stale', 'dashboard_unreachable')]
        self.assertEqual({ALPHA: [], BETA: []}, self.lane_incidents(incidents))

    def test_with_open_incidents_keeps_the_lane_fields_and_does_not_change_its_input(self):
        lanes = [{'session_id': 's', 'project': 'p', 'agent_id': '', 'last_status': None}]
        result = with_open_incidents(lanes, [open_incident('i-1', 'worker_unresponsive', 'p/s')])
        self.assertEqual([{'session_id': 's', 'project': 'p', 'agent_id': '', 'last_status': None, 'incidents': ['i-1'],
                          'unresponsive': True}], result)
        self.assertEqual([{'session_id': 's', 'project': 'p', 'agent_id': '', 'last_status': None}], lanes)

    def test_an_incident_subject_with_the_agent_id_of_the_session_record_matches_its_lane(self):
        self.put('sessions/alpha-worker.json', {'session_id': ALPHA, 'project': 'proj-alpha', 'role': 'worker', 'agent_id': 'agent-alpha'})
        self.assertEqual('agent-alpha', self.lane(ALPHA)['agent_id'])
        incidents = [open_incident('by-agent', 'worker_blocked', 'proj-alpha/agent-alpha'),
                     open_incident('by-session', 'worker_unresponsive', self.ALPHA_SUBJECT),
                     open_incident('other-project', 'worker_blocked', 'proj-beta/agent-alpha'),
                     open_incident('near-miss', 'worker_blocked', 'proj-alpha/agent-alpha '),
                     open_incident('other-detector', 'task_orphaned', 'proj-alpha/agent-alpha')]
        self.assertEqual({ALPHA: ['by-agent', 'by-session'], BETA: []}, self.lane_incidents(incidents))
        self.assertEqual({ALPHA: True, BETA: False}, self.lane_flags(incidents))

    def test_an_agent_unresponsive_incident_marks_the_lane_of_that_agent_id(self):
        self.put('sessions/alpha-worker.json', {'session_id': ALPHA, 'project': 'proj-alpha', 'role': 'worker', 'agent_id': 'agent-alpha'})
        self.assertEqual({ALPHA: True, BETA: False}, self.lane_flags([open_incident('i-1', 'worker_unresponsive', 'proj-alpha/agent-alpha')]))

    def test_lanes_without_a_text_agent_id_carry_an_empty_one_and_match_no_empty_subject(self):
        self.put('sessions/alpha-worker.json', {'session_id': ALPHA, 'project': 'proj-alpha', 'role': 'worker', 'agent_id': 7})
        self.assertEqual(['', ''], [lane['agent_id'] for lane in self.payload()['lanes']])
        self.assertEqual({ALPHA: [], BETA: []}, self.lane_incidents([open_incident('i-1', 'worker_blocked', 'proj-alpha/')]))

    def lane_flags(self, open_incidents):
        return {lane['session_id']: lane['unresponsive'] for lane in self.payload_with(open_incidents)['lanes']}

    def test_an_open_worker_unresponsive_incident_marks_only_its_lane_unresponsive_and_stays_listed(self):
        incidents = [open_incident('i-1', 'worker_unresponsive', self.ALPHA_SUBJECT)]
        self.assertEqual({ALPHA: True, BETA: False}, self.lane_flags(incidents))
        self.assertEqual({ALPHA: ['i-1'], BETA: []}, self.lane_incidents(incidents))

    def test_a_worker_blocked_incident_alone_does_not_mark_the_lane_unresponsive(self):
        incidents = [open_incident('i-1', 'worker_blocked', self.ALPHA_SUBJECT)]
        self.assertEqual({ALPHA: False, BETA: False}, self.lane_flags(incidents))
        self.assertEqual({ALPHA: ['i-1'], BETA: []}, self.lane_incidents(incidents))

    def test_unresponsive_and_blocked_incidents_together_mark_the_lane_unresponsive(self):
        incidents = [open_incident('i-1', 'worker_blocked', self.ALPHA_SUBJECT), open_incident('i-2', 'worker_unresponsive', self.ALPHA_SUBJECT)]
        self.assertEqual({ALPHA: True, BETA: False}, self.lane_flags(incidents))
        self.assertEqual({ALPHA: ['i-1', 'i-2'], BETA: []}, self.lane_incidents(incidents))

    def test_unresponsive_incidents_with_a_near_miss_subject_do_not_mark_the_lane(self):
        subjects = [f'proj-alpha/{ALPHA} ', f'proj-beta/{ALPHA}', f'proj-alpha/{ALPHA}x', ALPHA, f'{ALPHA}/proj-alpha', f'PROJ-ALPHA/{ALPHA}']
        for subject in subjects:
            with self.subTest(subject):
                self.assertEqual({ALPHA: False, BETA: False}, self.lane_flags([open_incident('i-1', 'worker_unresponsive', subject)]))

    def test_unresponsive_is_a_boolean_on_every_lane_without_incidents(self):
        for flags in (self.lane_flags([]), {lane['session_id']: lane['unresponsive'] for lane in self.payload()['lanes']}):
            self.assertEqual({ALPHA: False, BETA: False}, flags)
            self.assertTrue(all(type(flag) is bool for flag in flags.values()))

    def test_unresponsive_is_a_json_boolean_on_a_flagged_lane(self):
        lane = self.payload_with([open_incident('i-1', 'worker_unresponsive', self.ALPHA_SUBJECT)])['lanes'][0]
        self.assertIn('"unresponsive": true', json.dumps(lane))

    def test_incidents_do_not_change_boxes_or_events(self):
        self.full_mailbox()
        plain = self.payload()
        marked = self.payload_with([open_incident('i-1', 'worker_unresponsive', self.ALPHA_SUBJECT)])
        self.assertEqual((plain['boxes'], plain['events'], plain['warnings']), (marked['boxes'], marked['events'], marked['warnings']))


class ClosedTaskTests(FactoryCase):
    AT_STATION = [('investigating', 1), ('implementation', 2)]
    COMPLETED = [('investigating', 1), ('implementation', 2), ('review', 3), ('verification', 4), ('complete', 5)]

    def box_ids(self):
        return [box['task_id'] for box in self.payload()['boxes']]

    def test_a_cancelled_task_without_a_complete_entry_has_no_box_and_no_events(self):
        self.task('T-1', self.AT_STATION, status='cancelled')
        self.assertEqual(([], []), (self.box_ids(), self.events_of('T-1')))

    def test_a_done_task_without_a_complete_entry_has_no_box_and_no_events(self):
        self.task('T-1', self.AT_STATION, status='done')
        self.assertEqual(([], []), (self.box_ids(), self.events_of('T-1')))

    def test_a_closed_task_that_reached_complete_keeps_its_box_and_its_exit(self):
        for status in ('done', 'cancelled'):
            with self.subTest(status):
                self.task('T-1', self.COMPLETED, status=status)
                self.assertEqual(['T-1'], self.box_ids())
                self.assertEqual(('exit', 'verification'), self.steps_of('T-1')[-1])

    def test_an_open_task_at_a_station_keeps_its_box(self):
        for status in ('in_progress', 'pending', 'blocked', 'awaiting_verification', 'deferred'):
            with self.subTest(status):
                self.task('T-1', self.AT_STATION, status=status)
                self.assertEqual(['T-1'], self.box_ids())
                self.assertEqual([('enter', 'investigating'), ('move', 'implementation')], self.steps_of('T-1'))

    def test_a_stopped_or_verified_done_task_without_a_complete_entry_has_no_box_and_no_events(self):
        for status in ('stopped', 'verified_done', 'completed', 'canceled', 'closed', 'retired'):
            with self.subTest(status):
                self.task('T-1', self.AT_STATION, status=status)
                self.assertEqual(([], []), (self.box_ids(), self.events_of('T-1')))

    def test_the_cancelled_fixture_task_has_no_box_and_leaves_the_other_boxes_in_place(self):
        self.full_mailbox()
        self.assertNotIn(fixture.CANCELLED, self.box_ids())
        self.assertEqual([], self.events_of(fixture.CANCELLED))
        self.assertEqual(EVERY_FIXTURE_TASK, self.box_ids())


class EventTests(FactoryCase):
    def test_first_station_entry_is_an_enter_event(self):
        self.task('T-1', [('investigating', 1)])
        self.assertEqual([{'id': 'T-1/stage/investigating', 'at': stamp(1), 'task_id': 'T-1', 'kind': 'enter',
                           'stage': 'investigating', 'gate': None}], self.events_of('T-1'))

    def test_a_first_entry_at_a_later_station_is_still_the_enter_event(self):
        self.task('T-1', [('review', 1), ('verification', 2)])
        self.assertEqual([('enter', 'review'), ('move', 'verification')], self.steps_of('T-1'))

    def test_later_station_entries_are_move_events_in_order(self):
        self.task('T-1', [('investigating', 1), ('implementation', 2), ('review', 3), ('verification', 4)])
        self.task('T-2', [('investigating', 1), ('verification', 5)])
        self.assertEqual([('enter', 'investigating'), ('move', 'implementation'), ('move', 'review'), ('move', 'verification')],
                         self.steps_of('T-1'))
        self.assertEqual([('enter', 'investigating'), ('move', 'verification')], self.steps_of('T-2'))
        self.assertEqual(['T-1/stage/implementation', 'T-1/stage/review'], [event['id'] for event in self.events_of('T-1')[1:3]])

    def test_history_is_read_in_time_order_whatever_its_array_order(self):
        self.task('T-1', [('implementation', 5), ('investigating', 1)])
        self.assertEqual([('enter', 'investigating'), ('move', 'implementation')], self.steps_of('T-1'))

    def test_repeated_and_earlier_stages_move_nothing(self):
        self.task('T-1', [('investigating', 1), ('implementation', 2), ('implementation', 3), ('investigating', 4),
                          ('review', 5), ('implementation', 6), ('ready', 7), ('unknown', 8)])
        self.assertEqual([('enter', 'investigating'), ('move', 'implementation'), ('move', 'review')], self.steps_of('T-1'))

    def test_task_without_station_stage_has_no_box(self):
        for stage in ('uninvestigated', 'ready', 'deferred', 'unknown'):
            self.task(f'T-{stage}', [(stage, 1)])
        payload = self.payload()
        self.assertEqual(([], []), (payload['boxes'], payload['events']))

    def test_complete_after_enter_is_an_exit_event(self):
        self.task('T-1', [('investigating', 1), ('implementation', 2), ('review', 3), ('verification', 4), ('complete', 5)])
        self.task('T-2', [('investigating', 1), ('complete', 2)])
        self.assertEqual({'id': 'T-1/exit', 'at': stamp(5), 'task_id': 'T-1', 'kind': 'exit', 'stage': 'verification', 'gate': None},
                         self.events_of('T-1')[-1])
        self.assertEqual([('enter', 'investigating'), ('exit', 'investigating')], self.steps_of('T-2'))

    def test_complete_without_enter_gives_no_event(self):
        self.task('T-1', [('complete', 1)])
        self.task('T-2', [('ready', 1), ('complete', 2)])
        payload = self.payload()
        self.assertEqual(([], []), (payload['boxes'], payload['events']))

    def test_nothing_is_emitted_after_exit(self):
        self.task('T-1', [('investigating', 1), ('complete', 2), ('implementation', 3), ('complete', 4)])
        self.assertEqual([('enter', 'investigating'), ('exit', 'investigating')], self.steps_of('T-1'))

    def test_gate_is_set_on_refuse_events_only(self):
        self.full_mailbox()
        gates = {event['kind']: set() for event in self.payload()['events']}
        for event in self.payload()['events']:
            gates[event['kind']].add(event['gate'])
        self.assertEqual({'enter': {None}, 'move': {None}, 'exit': {None}, 'refuse': {'g1', 'g2', 'report'}}, gates)

    def test_events_are_ordered_by_time_then_task_then_source(self):
        self.task('T-B', [('investigating', 1)])
        self.task('T-A', [('investigating', 1)])
        self.task('T-C', [('investigating', 0)])
        self.task('T-D', [('investigating', 1), ('implementation', 1)])
        self.task('T-E', [('investigating', 2), ('implementation', 6)],
                  {'b-late': {'verdict': 'changes_requested', 'decided_at': stamp(6)}, 'a-late': {'verdict': 'changes_requested', 'decided_at': stamp(6)}})
        order = [(event['task_id'], event['kind'], event['id'].rsplit('/', 1)[-1]) for event in self.payload()['events']]
        self.assertEqual([('T-C', 'enter', 'investigating'), ('T-A', 'enter', 'investigating'), ('T-B', 'enter', 'investigating'),
                          ('T-D', 'enter', 'investigating'), ('T-D', 'move', 'implementation'), ('T-E', 'enter', 'investigating'),
                          ('T-E', 'move', 'implementation'), ('T-E', 'refuse', 'a-late'), ('T-E', 'refuse', 'b-late')], order)

    def test_events_of_the_fixture_are_in_time_order_with_unique_stable_ids(self):
        self.full_mailbox()
        events = self.payload()['events']
        self.assertEqual(sorted(event['at'] for event in events), [event['at'] for event in events])
        ids = [event['id'] for event in events]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids, [event['id'] for event in self.payload()['events']])


class RefusalTests(FactoryCase):
    def refusals(self, task_id):
        return {event['id']: (event['stage'], event['gate']) for event in self.events_of(task_id) if event['kind'] == 'refuse'}

    def test_refusal_verdicts_on_g1_g2_and_other_types_give_refuse_events_with_their_gate(self):
        self.task('T-R', [('investigating', 10), ('implementation', 20), ('review', 30), ('verification', 40)], {
            'g1-changes': {'decision_type': 'g1', 'verdict': 'changes_requested', 'decided_at': stamp(11)},
            'g1-review-blocked': {'decision_type': 'g1_review', 'verdict': 'blocked', 'decided_at': stamp(12)},
            'intake-blocked': {'decision_type': 'intake_and_g1', 'verdict': 'blocked', 'decided_at': stamp(13)},
            'g2-changes': {'decision_type': 'g2', 'verdict': 'changes_requested', 'decided_at': stamp(21)},
            'g2-final-blocked': {'type': 'g2_final', 'result': 'blocked', 'decided_at': stamp(31)},
            'report-changes': {'decision_type': 'report_review', 'verdict': 'changes_requested', 'decided_at': stamp(41)},
            'untyped': {'decision': 'changes_requested', 'decided_at': stamp(42)}})
        self.assertEqual({'T-R/refuse/g1-changes': ('investigating', 'g1'), 'T-R/refuse/g1-review-blocked': ('investigating', 'g1'),
                          'T-R/refuse/intake-blocked': ('investigating', 'g1'),
                          'T-R/refuse/g2-changes': ('implementation', 'g2'), 'T-R/refuse/g2-final-blocked': ('review', 'g2'),
                          'T-R/refuse/report-changes': ('verification', 'report'), 'T-R/refuse/untyped': ('verification', 'report')},
                         self.refusals('T-R'))

    def test_verdict_and_decision_kind_are_read_case_insensitively(self):
        self.task('T-R', [('investigating', 10), ('implementation', 20)], {
            'g2-upper': {'decision_type': 'G2', 'verdict': 'CHANGES_REQUESTED', 'decided_at': stamp(21)},
            'g1-blocked-upper': {'type': 'G1_Review', 'result': 'Blocked', 'decided_at': stamp(22)},
            'intake-upper': {'decision_type': 'INTAKE_AND_G1', 'decision': 'BLOCKED', 'decided_at': stamp(23)},
            'report-upper': {'decision_type': 'Post_Merge', 'verdict': 'Changes_Requested', 'decided_at': stamp(24)}})
        self.assertEqual({'T-R/refuse/g2-upper': ('implementation', 'g2'), 'T-R/refuse/g1-blocked-upper': ('implementation', 'g1'),
                          'T-R/refuse/intake-upper': ('implementation', 'g1'), 'T-R/refuse/report-upper': ('implementation', 'report')},
                         self.refusals('T-R'))

    def test_blocked_is_a_refusal_only_on_a_g1_or_g2_decision(self):
        self.task('T-R', [('investigating', 10)], {
            'untyped': {'verdict': 'blocked', 'decided_at': stamp(11)},
            'escalation': {'decision_type': 'escalation', 'verdict': 'blocked', 'decided_at': stamp(12)},
            'report-review': {'decision_type': 'report_review', 'verdict': 'blocked', 'decided_at': stamp(13)},
            'near-miss-kind': {'decision_type': 'xg1', 'verdict': 'blocked', 'decided_at': stamp(14)},
            'g1': {'decision_type': 'g1', 'verdict': 'blocked', 'decided_at': stamp(15)},
            'g2': {'decision_type': 'g2', 'verdict': 'blocked', 'decided_at': stamp(16)}})
        self.assertEqual({'T-R/refuse/g1': ('investigating', 'g1'), 'T-R/refuse/g2': ('investigating', 'g2')}, self.refusals('T-R'))

    def test_stale_verdicts_are_not_refusals_on_a_record_with_history_and_on_one_without(self):
        stale = ('returned', 'rejected', 'evidence_accepted_criteria_failed', 'REJECTED', 'amend', 'AMEND')
        decisions = {f'stale-{index}': {'decision_type': kind, 'verdict': verdict, 'decided_at': stamp(11)}
                     for index, verdict in enumerate(stale) for kind in ('g1', 'g2', 'report_review')}
        self.task('T-R', [('investigating', 10)], decisions)
        self.assertEqual({}, self.refusals('T-R'))
        self.put('deliveries/T-R.json', {'delivery_stage': 'investigating', 'updated_at': stamp(10)})
        self.assertEqual({}, self.refusals('T-R'))

    def test_the_fixture_refusals_name_their_gate_and_station(self):
        self.full_mailbox()
        self.assertEqual({'T-REFUSED-G1/refuse/g1': ('investigating', 'g1')}, self.refusals(fixture.REFUSED_G1))
        self.assertEqual({'T-REFUSED-G2/refuse/g2': ('review', 'g2')}, self.refusals(fixture.REFUSED_G2))
        self.assertEqual({'T-RETURNED/refuse/report-review': ('implementation', 'report')}, self.refusals(fixture.RETURNED))

    def test_verdict_is_read_before_decision_and_result_and_the_type_field_before_type(self):
        self.task('T-R', [('investigating', 10)], {
            'verdict-wins': {'decision_type': 'g2', 'verdict': 'approved', 'result': 'changes_requested', 'decision': 'changes_requested', 'decided_at': stamp(11)},
            'decision-before-result': {'decision': 'approved', 'result': 'changes_requested', 'decided_at': stamp(12)},
            'decision-refuses': {'decision': 'changes_requested', 'result': 'approved', 'decided_at': stamp(14)},
            'decision-type-wins': {'decision_type': 'g1', 'type': 'g2', 'verdict': 'changes_requested', 'decided_at': stamp(13)}})
        self.assertEqual({'T-R/refuse/decision-type-wins': ('investigating', 'g1'), 'T-R/refuse/decision-refuses': ('investigating', 'report')},
                         self.refusals('T-R'))

    def test_accepted_merged_and_free_text_verdicts_are_not_refusals(self):
        self.task('T-R', [('investigating', 10)])
        verdicts = ('approved', 'accepted', 'merged', 'requested', 'REJECTED', 'rejected ', 'changes requested', 'changes_requested ', 'please send it back', 5, None)
        for index, verdict in enumerate(verdicts):
            with self.subTest(verdict=verdict):
                path = self.put(f'decisions/T-R/case-{index}.json', {'decision_type': 'g2', 'verdict': verdict, 'decided_at': 'not a time'})
                payload = self.payload()
                self.assertEqual(({}, []), (self.refusals('T-R'), payload['warnings']))
                path.unlink()

    def test_supersedes_and_repeated_requests_are_not_refusals(self):
        self.task('T-R', [('investigating', 10), ('implementation', 20)], {
            'request-1': {'decision_type': 'g2_request', 'supersedes': 'request-0', 'decided_at': stamp(21)},
            'request-1-again': {'decision_type': 'g2_request', 'supersedes': 'request-0', 'decided_at': stamp(22)},
            'names-a-refusal': {'decision_type': 'g2_request', 'supersedes': 'changes_requested', 'decided_at': stamp(23)},
            'approval': {'decision_type': 'g2', 'verdict': 'approved', 'rationale': 'rejected earlier, changes_requested', 'decided_at': stamp(24)}})
        self.assertEqual({}, self.refusals('T-R'))

    def test_refusal_before_enter_or_after_exit_is_left_out(self):
        decided = {'before-enter': stamp(9), 'at-enter': stamp(10), 'inside': stamp(15), 'last-second': '2026-11-20T09:29:59Z',
                   'at-exit': stamp(30), 'after-exit': stamp(31)}
        self.task('T-R', [('investigating', 10), ('implementation', 20), ('complete', 30)],
                  {name: {'verdict': 'changes_requested', 'decided_at': moment} for name, moment in decided.items()})
        self.assertEqual({'T-R/refuse/at-enter': ('investigating', 'report'), 'T-R/refuse/inside': ('investigating', 'report'),
                          'T-R/refuse/last-second': ('implementation', 'report')}, self.refusals('T-R'))

    def test_a_refusal_after_the_latest_entry_of_a_task_still_in_flight_is_kept(self):
        self.task('T-R', [('investigating', 10)], {'late': {'verdict': 'changes_requested', 'decided_at': stamp(300)}})
        self.assertEqual({'T-R/refuse/late': ('investigating', 'report')}, self.refusals('T-R'))

    def test_refusal_time_is_compared_as_a_moment_not_as_text(self):
        self.task('T-R', [('investigating', 10)], {
            'before-in-text-after': {'verdict': 'changes_requested', 'decided_at': '2026-11-20T11:09:30+02:00'},
            'after-in-text-before': {'verdict': 'changes_requested', 'decided_at': '2026-11-20T11:11:00+02:00'}})
        self.assertEqual({'T-R/refuse/after-in-text-before': ('investigating', 'report')}, self.refusals('T-R'))

    def test_refuse_keeps_the_station_and_has_a_stable_id(self):
        self.task('T-R', [('investigating', 10), ('implementation', 20), ('review', 30)], {
            'g2.final': {'decision_type': 'g2', 'verdict': 'changes_requested', 'decided_at': stamp(25)},
            'g2-last': {'decision_type': 'g2', 'verdict': 'changes_requested', 'decided_at': stamp(35)}})
        steps = [(event['kind'], event['stage']) for event in self.events_of('T-R')]
        self.assertEqual([('enter', 'investigating'), ('move', 'implementation'), ('refuse', 'implementation'),
                          ('move', 'review'), ('refuse', 'review')], steps)
        refuse = self.events_of('T-R')[2]
        self.assertEqual(('T-R/refuse/g2.final', stamp(25)), (refuse['id'], refuse['at']))
        self.assertEqual([event['id'] for event in self.events_of('T-R')], [event['id'] for event in self.events_of('T-R')])


class StatusTests(FactoryCase):
    STATUS_BOXES = ('inbox/orchestrator', 'archive/orchestrator', 'outbox/proj-alpha')

    def report(self, box, name, status, created_at, **fields):
        self.put(f'{box}/{name}.json', {'id': name, 'type': 'status_report', 'from_session_id': ALPHA, 'status': status,
                                         'created_at': created_at, **fields})

    def test_the_fixture_gives_the_newest_report_to_its_own_lane_only(self):
        self.full_mailbox()
        self.assertEqual({'status': 'working', 'at': stamp(190)}, self.lane(ALPHA)['last_status'])
        self.assertIsNone(self.lane(BETA)['last_status'])

    def test_last_status_is_the_newest_status_report_of_the_session_across_inbox_archive_and_outbox(self):
        for newest_box in self.STATUS_BOXES:
            with self.subTest(newest_box=newest_box):
                for box in ('inbox', 'archive', 'outbox'):
                    shutil.rmtree(self.root / box, ignore_errors=True)
                older = [box for box in self.STATUS_BOXES if box != newest_box]
                self.report(newest_box, 'report-newest', 'waiting', stamp(300))
                self.report(older[0], 'report-older', 'idle', stamp(10))
                self.report(older[1], 'report-oldest', 'working', stamp(20))
                self.assertEqual({'status': 'waiting', 'at': stamp(300)}, self.lane(ALPHA)['last_status'])

    def test_newest_is_decided_by_the_moment_not_by_the_text(self):
        self.report('inbox/orchestrator', 'earlier-in-text-later', 'idle', '2026-11-20T11:00:00+02:00')
        self.report('inbox/orchestrator', 'later-in-text-earlier', 'working', '2026-11-20T09:30:00Z')
        self.assertEqual({'status': 'working', 'at': '2026-11-20T09:30:00Z'}, self.lane(ALPHA)['last_status'])

    def test_status_outside_the_protocol_values_is_null(self):
        self.report('archive/orchestrator', 'older-valid', 'idle', stamp(10))
        for status in ('on_fire', '', 'WORKING', 5, None):
            with self.subTest(status=status):
                path = self.put('inbox/orchestrator/newest.json', {'type': 'status_report', 'from_session_id': ALPHA,
                                                                    'created_at': stamp(20), 'status': status})
                self.assertIsNone(self.lane(ALPHA)['last_status'])
                path.unlink()
        for status in ('working', 'idle', 'waiting', 'blocked'):
            with self.subTest(status=status):
                path = self.put('inbox/orchestrator/newest.json', {'type': 'status_report', 'from_session_id': ALPHA,
                                                                    'created_at': stamp(20), 'status': status})
                self.assertEqual({'status': status, 'at': stamp(20)}, self.lane(ALPHA)['last_status'])
                path.unlink()

    def test_report_of_another_session_is_not_used(self):
        self.put('inbox/orchestrator/beta.json', {'type': 'status_report', 'from_session_id': BETA, 'created_at': stamp(30), 'status': 'blocked'})
        self.assertEqual(({'status': 'blocked', 'at': stamp(30)}, None), (self.lane(BETA)['last_status'], self.lane(ALPHA)['last_status']))

    def test_messages_that_are_not_valid_status_reports_of_the_session_are_ignored(self):
        self.report('inbox/orchestrator', 'valid', 'idle', stamp(5))
        newer = {'other-type': {'type': 'status_request', 'from_session_id': ALPHA, 'status': 'working', 'created_at': stamp(50)},
                 'invalid-time': {'type': 'status_report', 'from_session_id': ALPHA, 'status': 'working', 'created_at': 'now'},
                 'naive-time': {'type': 'status_report', 'from_session_id': ALPHA, 'status': 'working', 'created_at': '2026-11-20T10:00:00'},
                 'missing-time': {'type': 'status_report', 'from_session_id': ALPHA, 'status': 'working'},
                 'missing-sender': {'type': 'status_report', 'status': 'working', 'created_at': stamp(50)},
                 'unknown-sender': {'type': 'status_report', 'from_session_id': 'sess-unknown', 'status': 'working', 'created_at': stamp(50)}}
        for name, message in newer.items():
            with self.subTest(name):
                path = self.put(f'inbox/orchestrator/{name}.json', message)
                self.assertEqual({'status': 'idle', 'at': stamp(5)}, self.lane(ALPHA)['last_status'])
                path.unlink()


class ReportedBlockedTests(FactoryCase):
    def setUp(self):
        super().setUp()
        self.task('T-A', [('investigating', 1)])
        self.task('T-B', [('investigating', 2)])
        self.task('T-BETA', [('investigating', 3)], owner=BETA, project='proj-beta')

    def report(self, name, status='blocked', minute=10, session=ALPHA, **fields):
        record = {'id': name, 'type': 'status_report', 'from_session_id': session, 'status': status, 'created_at': stamp(minute), **fields}
        self.put(f'inbox/orchestrator/{name}.json', {key: value for key, value in record.items() if value is not None})

    def marked(self):
        return sorted(box['task_id'] for box in self.payload()['boxes'] if 'reported_blocked' in box)

    def test_a_blocked_report_naming_a_task_marks_only_that_box_with_a_json_true(self):
        self.report('blocked-a', task_id='T-A')
        boxes = {box['task_id']: box for box in self.payload()['boxes']}
        self.assertIs(True, boxes['T-A']['reported_blocked'])
        self.assertEqual(['T-A'], self.marked())
        self.assertIn('"reported_blocked": true', json.dumps(boxes['T-A']))

    def test_a_blocked_report_naming_a_task_without_a_box_on_the_lane_marks_nothing(self):
        self.report('blocked-other', task_id='T-OTHER')
        self.assertEqual([], self.marked())

    def test_a_blocked_report_without_a_task_id_marks_every_box_of_its_lane_only(self):
        for name, fields in (('absent', {}), ('empty', {'task_id': ''})):
            with self.subTest(name):
                self.report('blocked-lane', **fields)
                self.assertEqual(['T-A', 'T-B'], self.marked())

    def test_a_blocked_report_of_the_other_lane_marks_only_that_lane(self):
        self.report('blocked-beta', session=BETA)
        self.assertEqual(['T-BETA'], self.marked())

    def test_a_newest_report_that_is_not_blocked_marks_nothing_even_when_an_older_one_was(self):
        self.report('older-blocked', minute=10, task_id='T-A')
        for status in ('working', 'idle', 'waiting', 'unknown'):
            with self.subTest(status):
                self.report('newer', status=status, minute=11)
                self.assertEqual([], self.marked())

    def test_a_newer_blocked_report_marks_the_box_again_after_an_older_working_one(self):
        self.report('older-working', status='working', minute=10)
        self.report('newer-blocked', minute=11, task_id='T-B')
        self.assertEqual(['T-B'], self.marked())

    def test_distinct_reports_tied_at_the_newest_moment_mark_nothing(self):
        self.report('blocked-one', task_id='T-A')
        self.report('blocked-two', task_id='T-A')
        self.assertEqual([], self.marked())

    def test_a_box_without_a_blocked_report_carries_no_reported_blocked_key(self):
        self.assertEqual([False] * 3, ['reported_blocked' in box for box in self.payload()['boxes']])


class ResolvedBlockTests(FactoryCase):
    TASK = 'T-REFRESH'
    REPORT_ID = 'report-blocked'
    STAGES = [('investigating', 1), ('implementation', 5)]

    def setUp(self):
        super().setUp()
        self.task(self.TASK, self.STAGES)
        self.report()

    def report(self, name=REPORT_ID, **fields):
        record = {'id': name, 'type': 'status_report', 'from_session_id': ALPHA, 'task_id': self.TASK, 'status': 'blocked',
                  'created_at': stamp(10), **fields}
        self.put(f'archive/orchestrator/{name}.json', {key: value for key, value in record.items() if value is not None})

    def answer(self, name='answer', task_id=None, **fields):
        record = {'request_id': self.REPORT_ID, 'verdict': 'accepted', 'decided_at': stamp(11), **fields}
        return self.put(f'decisions/{task_id or self.TASK}/{name}.json', {key: value for key, value in record.items() if value is not None})

    def assert_resolved_boxes(self, *expected):
        boxes = {box['task_id']: box for box in self.payload()['boxes']}
        self.assertIn(self.TASK, boxes)
        self.assertEqual(set(expected), {task_id for task_id, box in boxes.items() if 'block_resolved' in box})
        for task_id in expected:
            self.assertIs(boxes[task_id]['block_resolved'], True)

    def test_an_accepted_answer_after_the_report_clears_only_the_reported_box_and_keeps_the_worker_report(self):
        self.task('T-SIBLING', self.STAGES)
        self.assert_resolved_boxes()
        self.answer()

        self.assert_resolved_boxes(self.TASK)
        self.assertEqual({'status': 'blocked', 'at': stamp(10)}, self.lane(ALPHA)['last_status'])
        self.assertTrue(next(box for box in self.payload()['boxes'] if box['task_id'] == self.TASK)['reported_blocked'])

    def test_without_an_answer_the_box_stays_blocked(self):
        self.assert_resolved_boxes()

    def test_an_answer_that_is_not_accepted_leaves_the_box_blocked(self):
        for verdict in ('changes_requested', 'blocked', 'rejected', 'refresh_required', 'accept', '', 5):
            with self.subTest(verdict=verdict):
                self.answer(verdict=verdict)
                self.assert_resolved_boxes()

    def test_the_verdict_is_read_from_verdict_decision_or_result_in_any_case(self):
        for fields in ({'verdict': 'ACCEPTED'}, {'verdict': None, 'decision': 'Accepted'}, {'verdict': None, 'result': 'accepted'}):
            with self.subTest(fields=fields):
                self.answer(**fields)
                self.assert_resolved_boxes(self.TASK)
                self.answer(verdict='changes_requested', decision='accepted', result='accepted')
                self.assert_resolved_boxes()

    def test_the_answer_must_come_strictly_after_the_report_by_decided_at_else_created_at(self):
        for name, fields, expected in (
            ('before', {'decided_at': stamp(9)}, ()), ('at the report moment', {'decided_at': stamp(10)}, ()),
            ('after', {'decided_at': stamp(11)}, (self.TASK,)),
            ('created_at fallback', {'decided_at': None, 'created_at': stamp(11)}, (self.TASK,)),
            ('created_at fallback before', {'decided_at': None, 'created_at': stamp(9)}, ()),
            ('invalid decided_at falls back', {'decided_at': 'yesterday', 'created_at': stamp(11)}, (self.TASK,)),
            ('decided_at wins over created_at', {'decided_at': stamp(9), 'created_at': stamp(11)}, ()),
            ('no time', {'decided_at': None}, ()), ('invalid time', {'decided_at': 'tomorrow'}, ()),
            ('naive time', {'decided_at': '2026-11-20T09:15:00'}, ())):
            with self.subTest(name):
                self.answer(**fields)
                self.assert_resolved_boxes(*expected)

    def test_the_answer_must_carry_the_request_id_of_the_report(self):
        for request_id in ('other-report', '', None, 5):
            with self.subTest(request_id=request_id):
                self.answer(request_id=request_id)
                self.assert_resolved_boxes()

    def test_an_answer_in_the_directory_of_another_task_does_not_clear_the_box(self):
        self.task('T-SIBLING', self.STAGES)
        self.answer(task_id='T-SIBLING')
        self.assert_resolved_boxes()

    def test_the_answer_is_not_filtered_by_project_or_worker_session(self):
        self.answer(project='proj-beta', worker_session_id=BETA)
        self.assert_resolved_boxes(self.TASK)

    def test_only_the_latest_answers_count_and_all_of_them_must_accept(self):
        self.answer('first', verdict='changes_requested', decided_at=stamp(11))
        self.assert_resolved_boxes()
        self.answer('second', decided_at=stamp(12))
        self.assert_resolved_boxes(self.TASK)
        self.answer('third', verdict='changes_requested', decided_at=stamp(13))
        self.assert_resolved_boxes()
        self.answer('fourth', decided_at=stamp(13))
        self.assert_resolved_boxes()
        self.answer('third', decided_at=stamp(13))
        self.assert_resolved_boxes(self.TASK)

    def test_an_answer_with_an_invalid_time_among_the_answers_leaves_the_box_blocked(self):
        self.answer('valid')
        self.answer('broken', decided_at='tomorrow')
        self.assert_resolved_boxes()

    def test_a_task_recorded_as_blocked_keeps_its_padlock(self):
        self.task(self.TASK, self.STAGES, status='blocked')
        self.answer()
        self.assert_resolved_boxes()

    def test_a_new_blocked_report_cannot_be_cleared_by_the_answer_to_the_previous_one(self):
        self.answer()
        self.report('new-blocker', created_at=stamp(13))
        self.assert_resolved_boxes()
        self.assertEqual({'status': 'blocked', 'at': stamp(13)}, self.lane(ALPHA)['last_status'])
        self.answer('new-answer', request_id='new-blocker', decided_at=stamp(14))
        self.assert_resolved_boxes(self.TASK)

    def test_a_report_that_cannot_be_answered_never_clears_the_box(self):
        self.answer('to-original')
        for name, fields in (('without-id', {'id': ''}), ('other-task', {'task_id': 'T-OTHER'}),
                             ('without-task', {'task_id': None}), ('working', {'status': 'working'})):
            with self.subTest(name):
                self.report(name, created_at=stamp(12), **fields)
                self.answer(f'to-{name}', request_id=name, decided_at=stamp(13))
                self.assert_resolved_boxes()
                self.put(f'archive/orchestrator/{name}.json', {'type': 'note'})

    def test_distinct_reports_at_the_latest_instant_make_the_blocker_ambiguous(self):
        self.answer()
        self.report('report-copy', id=self.REPORT_ID)
        self.assert_resolved_boxes(self.TASK)

        self.report('report-other', created_at='2026-11-20T11:10:00+02:00')
        self.assert_resolved_boxes()


class DerivedTransitionTests(FactoryCase):
    """A delivery record without history: the protocol gate mapping gives the box's events."""

    def delivery(self, task_id='T-D', **fields):
        self.owned_task_record(task_id)
        self.put(f'deliveries/{task_id}.json', fields)

    def decide(self, name, kind, verdict, minute=None, **fields):
        record = {'decision_type': kind, 'verdict': verdict, **fields}
        if minute is not None:
            record['decided_at'] = stamp(minute)
        self.put(f'decisions/T-D/{name}.json', record)

    def moves(self):
        return [(event['kind'], event['stage'], event['at']) for event in self.events_of('T-D') if event['kind'] != 'refuse']

    def box_ids(self):
        return [box['task_id'] for box in self.payload()['boxes']]

    def test_dispatch_g1_g2_merge_and_post_merge_give_enter_three_moves_and_the_exit(self):
        self.delivery(dispatched_at=stamp(1), merged_at=stamp(7), delivery_stage='complete', updated_at=stamp(9))
        self.decide('g1', 'g1', 'accepted', 3)
        self.decide('g2', 'g2', 'approved', 5)
        self.decide('post-merge', 'post_merge', 'accepted', 8)
        self.assertEqual([('enter', 'investigating', stamp(1)), ('move', 'implementation', stamp(3)), ('move', 'review', stamp(5)),
                          ('move', 'verification', stamp(7)), ('exit', 'verification', stamp(8))], self.moves())
        self.assertEqual((['T-D'], []), (self.box_ids(), self.payload()['warnings']))

    def test_every_g1_kind_with_an_accepted_verdict_moves_the_box_to_implementation(self):
        for field, kind in (('decision_type', 'g1'), ('decision_type', 'G1'), ('decision_type', 'g1_review'), ('type', 'g1'),
                            ('decision_type', 'intake_and_g1'), ('decision_type', 'INTAKE_AND_G1')):
            for verdict in ('accepted', 'ACCEPTED'):
                with self.subTest(field=field, kind=kind, verdict=verdict):
                    self.delivery(dispatched_at=stamp(1), delivery_stage='investigating', updated_at=stamp(1))
                    self.put('decisions/T-D/g1.json', {field: kind, 'verdict': verdict, 'decided_at': stamp(3)})
                    self.assertEqual([('enter', 'investigating', stamp(1)), ('move', 'implementation', stamp(3))], self.moves())

    def test_a_g1_decision_that_is_not_accepted_or_a_near_miss_kind_moves_nothing(self):
        self.delivery(dispatched_at=stamp(1), delivery_stage='investigating', updated_at=stamp(1))
        for kind, verdict in (('g1', 'changes_requested'), ('g1', 'blocked'), ('g1', 'rejected'), ('g1', ''), ('xg1', 'accepted'),
                              ('g3', 'accepted'), ('intake', 'accepted'), ('intake_and_g1x', 'accepted'), ('', 'accepted')):
            with self.subTest(kind=kind, verdict=verdict):
                self.decide('g1', kind, verdict, 3)
                self.assertEqual([('enter', 'investigating', stamp(1))], self.moves())

    def test_any_recorded_g2_moves_the_box_to_review_whatever_its_verdict(self):
        self.delivery(dispatched_at=stamp(1), delivery_stage='investigating', updated_at=stamp(1))
        for kind in ('g2', 'G2', 'g2_final'):
            for verdict in ('approved', 'accepted', 'changes_requested', 'blocked', 'anything'):
                with self.subTest(kind=kind, verdict=verdict):
                    self.decide('g2', kind, verdict, 4)
                    self.assertEqual([('enter', 'investigating', stamp(1)), ('move', 'review', stamp(4))], self.moves())

    def test_merged_at_moves_the_box_to_verification_and_an_invalid_one_is_ignored(self):
        unreadable = ['deliveries/T-D.json: malformed factory event']
        for merged_at, expected, warnings in ((stamp(6), [('enter', 'investigating', stamp(1)), ('move', 'verification', stamp(6))], []),
                                              ('yesterday', [('enter', 'investigating', stamp(1))], unreadable),
                                              (5, [('enter', 'investigating', stamp(1))], unreadable),
                                              (None, [('enter', 'investigating', stamp(1))], [])):
            with self.subTest(merged_at=merged_at):
                self.delivery(dispatched_at=stamp(1), merged_at=merged_at, delivery_stage='investigating', updated_at=stamp(1))
                self.assertEqual((expected, warnings), (self.moves(), self.payload()['warnings']))

    def test_a_merge_decision_with_a_merged_verdict_moves_the_box_to_verification_before_the_anchor(self):
        for kind, verdict in (('pr_merge', 'merged'), ('merge', 'merged'), ('PR_MERGE', 'MERGED'), ('Merge', 'Merged')):
            with self.subTest(kind=kind, verdict=verdict):
                self.delivery(dispatched_at=stamp(1), delivery_stage='review', updated_at=stamp(9))
                self.decide('merge', kind, verdict, 6)
                self.assertEqual([('enter', 'investigating', stamp(1)), ('move', 'verification', stamp(6))], self.moves())

    def test_a_merge_decision_without_a_merged_verdict_or_of_another_kind_moves_nothing(self):
        for kind, verdict in (('pr_merge', 'declined'), ('merge', 'accepted'), ('pr_merge', ''), ('pr_merged', 'merged'), ('pr', 'merged')):
            with self.subTest(kind=kind, verdict=verdict):
                self.delivery(dispatched_at=stamp(1), delivery_stage='review', updated_at=stamp(9))
                self.decide('merge', kind, verdict, 6)
                self.assertEqual([('enter', 'investigating', stamp(1)), ('move', 'review', stamp(9))], self.moves())

    def test_an_accepted_post_merge_kind_exits_the_box_from_its_station(self):
        for kind in ('post_merge', 'postmerge', 'post_merge_verification', 'post_merge_acceptance', 'completion_accepted', 'POST_MERGE'):
            with self.subTest(kind=kind):
                self.delivery(dispatched_at=stamp(1), merged_at=stamp(2), delivery_stage='verification', updated_at=stamp(2))
                self.decide('post-merge', kind, 'ACCEPTED', 3)
                self.assertEqual([('enter', 'investigating', stamp(1)), ('move', 'verification', stamp(2)), ('exit', 'verification', stamp(3))],
                                 self.moves())

    def test_a_post_merge_decision_that_is_not_accepted_or_of_another_kind_does_not_exit(self):
        for kind, verdict in (('post_merge', 'declined'), ('post_merge', 'changes_requested'), ('completion_accepted', ''),
                              ('post_merge_x', 'accepted'), ('merge_accepted', 'accepted')):
            with self.subTest(kind=kind, verdict=verdict):
                self.delivery(dispatched_at=stamp(1), merged_at=stamp(2), delivery_stage='verification', updated_at=stamp(2))
                self.decide('post-merge', kind, verdict, 3)
                self.assertEqual([('enter', 'investigating', stamp(1)), ('move', 'verification', stamp(2))], self.moves())

    def test_the_delivery_stage_alone_gives_one_enter_at_its_station(self):
        self.delivery(delivery_stage='review', updated_at=stamp(4))
        self.assertEqual([('enter', 'review', stamp(4))], self.moves())

    def test_decision_time_is_decided_at_else_created_at(self):
        self.delivery(dispatched_at=stamp(1), delivery_stage='investigating', updated_at=stamp(1))
        for name, fields, expected in (
            ('created_at only', {'created_at': stamp(3)}, [('enter', 'investigating', stamp(1)), ('move', 'implementation', stamp(3))]),
            ('decided_at wins', {'decided_at': stamp(4), 'created_at': stamp(2)},
             [('enter', 'investigating', stamp(1)), ('move', 'implementation', stamp(4))]),
            ('invalid decided_at falls back', {'decided_at': 'yesterday', 'created_at': stamp(3)},
             [('enter', 'investigating', stamp(1)), ('move', 'implementation', stamp(3))]),
            ('no time', {}, [('enter', 'investigating', stamp(1))])):
            with self.subTest(name):
                self.put('decisions/T-D/g1.json', {'decision_type': 'g1', 'verdict': 'accepted', **fields})
                self.assertEqual(expected, self.moves())
                self.assertEqual(['decisions/T-D/g1.json: malformed factory event'] if name == 'no time' else [], self.payload()['warnings'])

    def test_present_but_invalid_dispatched_at_and_merged_at_give_one_warning_for_the_delivery(self):
        self.delivery(dispatched_at='yesterday', merged_at=5, delivery_stage='review', updated_at=stamp(4))
        payload = self.payload()
        self.assertEqual(['deliveries/T-D.json: malformed factory event'], payload['warnings'])
        self.assertEqual([('enter', 'review', stamp(4))], self.moves())

    def test_a_single_invalid_dispatched_at_or_merged_at_gives_one_warning_and_absent_fields_none(self):
        for fields, warnings in (({'dispatched_at': 'yesterday'}, 1), ({'merged_at': '2026-11-20T09:05:00'}, 1), ({}, 0),
                                 ({'dispatched_at': None, 'merged_at': None}, 0)):
            with self.subTest(fields=fields):
                self.delivery(delivery_stage='review', updated_at=stamp(4), **fields)
                self.assertEqual(['deliveries/T-D.json: malformed factory event'] * warnings, self.payload()['warnings'])

    def test_a_stage_decision_without_a_readable_time_gives_one_warning_on_its_own_path(self):
        cases = (('g1', 'accepted'), ('intake_and_g1', 'accepted'), ('g2', 'approved'), ('g2', 'changes_requested'), ('g2', 'blocked'),
                 ('pr_merge', 'merged'), ('merge', 'merged'), ('post_merge', 'accepted'), ('completion_accepted', 'accepted'))
        for kind, verdict in cases:
            for name, times in (('absent', {}), ('invalid', {'decided_at': 'tomorrow', 'created_at': 5})):
                with self.subTest(kind=kind, verdict=verdict, times=name):
                    self.delivery(dispatched_at=stamp(1), delivery_stage='investigating', updated_at=stamp(1))
                    self.put('decisions/T-D/case.json', {'decision_type': kind, 'verdict': verdict, **times})
                    self.assertEqual(['decisions/T-D/case.json: malformed factory event'], self.payload()['warnings'])

    def test_a_refusal_without_a_readable_time_gives_exactly_one_warning(self):
        for kind, verdict in (('g1', 'blocked'), ('report_review', 'changes_requested')):
            with self.subTest(kind=kind):
                self.delivery(dispatched_at=stamp(1), delivery_stage='investigating', updated_at=stamp(1))
                self.put('decisions/T-D/case.json', {'decision_type': kind, 'verdict': verdict})
                self.assertEqual(['decisions/T-D/case.json: malformed factory event'], self.payload()['warnings'])

    def test_a_decision_that_evidences_no_stage_without_a_time_gives_no_warning(self):
        cases = (('g1', 'amend'), ('g1', 'AMEND'), ('escalation', 'blocked'), ('g1', 'changes_requested_x'), ('note', 'accepted'),
                 ('pr_merge', 'declined'), ('post_merge', 'declined'))
        for kind, verdict in cases:
            with self.subTest(kind=kind, verdict=verdict):
                self.delivery(dispatched_at=stamp(1), delivery_stage='investigating', updated_at=stamp(1))
                self.put('decisions/T-D/case.json', {'decision_type': kind, 'verdict': verdict})
                self.assertEqual([], self.payload()['warnings'])

    def test_the_anchor_without_updated_at_or_created_at_takes_the_latest_other_derived_moment(self):
        self.delivery(delivery_stage='review', dispatched_at=stamp(1))
        self.decide('g1', 'g1', 'accepted', 2)
        self.assertEqual([('enter', 'investigating', stamp(1)), ('move', 'implementation', stamp(2)), ('move', 'review', stamp(2))], self.moves())
        self.assertEqual([], self.payload()['warnings'])

    def test_an_implementation_anchor_ignores_a_g2_that_ranks_above_it_and_keeps_the_refusal_at_implementation(self):
        self.delivery(delivery_stage='implementation', dispatched_at=stamp(1), updated_at=stamp(2))
        self.decide('review', 'report_review', 'changes_requested', 3)
        self.decide('g2', 'g2', 'accepted', 4)
        self.assertEqual([('enter', 'investigating', stamp(1)), ('move', 'implementation', stamp(2)), ('move', 'review', stamp(4))], self.moves())
        self.assertEqual([('implementation', 'report')], [(e['stage'], e['gate']) for e in self.events_of('T-D') if e['kind'] == 'refuse'])

    def test_an_implementation_anchor_keeps_its_own_time_against_an_equal_rank_g1_decided_later(self):
        self.delivery(delivery_stage='implementation', dispatched_at=stamp(1), updated_at=stamp(2))
        self.decide('g1', 'g1', 'accepted', 5)
        self.assertEqual([('enter', 'investigating', stamp(1)), ('move', 'implementation', stamp(2))], self.moves())

    def test_an_investigating_anchor_updated_before_a_later_g1_still_enters_before_it_moves_to_implementation(self):
        self.delivery(delivery_stage='investigating', updated_at=stamp(0))
        self.decide('g1', 'g1_request', 'accepted', 19)
        self.assertEqual([('enter', 'investigating', stamp(0)), ('move', 'implementation', stamp(19))], self.moves())

    def test_an_investigating_anchor_without_its_own_time_takes_the_g1_moment_for_both_steps_without_a_warning(self):
        self.delivery(delivery_stage='investigating')
        self.decide('g1', 'g1', 'accepted', 2)
        self.assertEqual([('enter', 'investigating', stamp(2)), ('move', 'implementation', stamp(2))], self.moves())
        self.assertEqual([], self.payload()['warnings'])

    def test_a_complete_delivery_without_history_exits_at_the_dispatch_when_created_at_precedes_it(self):
        self.delivery(delivery_stage='complete', created_at='2026-01-01T00:00:00Z', dispatched_at='2026-01-02T00:00:00Z')
        self.assertEqual([('enter', 'investigating', '2026-01-02T00:00:00Z'), ('exit', 'investigating', '2026-01-02T00:00:00Z')], self.moves())

    def test_a_station_anchor_never_precedes_the_dispatch_when_created_at_is_earlier(self):
        self.delivery(delivery_stage='implementation', created_at='2026-01-01T00:00:00Z', dispatched_at='2026-01-02T00:00:00Z')
        self.assertEqual([('enter', 'investigating', '2026-01-02T00:00:00Z'), ('move', 'implementation', '2026-01-02T00:00:00Z')], self.moves())

    def test_an_anchor_updated_later_than_every_other_moment_keeps_its_own_time(self):
        self.delivery(delivery_stage='implementation', created_at='2026-01-01T00:00:00Z', dispatched_at='2026-01-02T00:00:00Z',
                      updated_at='2026-01-05T00:00:00Z')
        self.assertEqual([('enter', 'investigating', '2026-01-02T00:00:00Z'), ('move', 'implementation', '2026-01-05T00:00:00Z')], self.moves())

    def test_a_decision_that_evidences_no_stage_does_not_time_the_anchor(self):
        self.delivery(delivery_stage='implementation', dispatched_at=stamp(1))
        self.decide('note', 'note', 'accepted', 50)
        self.assertEqual([('enter', 'investigating', stamp(1)), ('move', 'implementation', stamp(1))], self.moves())

    def test_moments_tied_with_the_anchor_are_ordered_by_station(self):
        self.delivery(delivery_stage='investigating', updated_at=stamp(2))
        self.decide('g1', 'g1', 'accepted', 2)
        self.assertEqual([('enter', 'investigating', stamp(2)), ('move', 'implementation', stamp(2))], self.moves())

    def test_a_stage_going_back_in_time_never_moves_the_box_back(self):
        self.delivery(dispatched_at=stamp(1), delivery_stage='investigating', updated_at=stamp(9))
        self.decide('g2', 'g2', 'approved', 4)
        self.decide('g1', 'g1', 'accepted', 6)
        self.assertEqual([('enter', 'investigating', stamp(1)), ('move', 'review', stamp(4))], self.moves())

    def test_a_record_with_history_keeps_its_stage_events_whatever_the_derived_evidence(self):
        self.owned_task_record('T-D')
        self.put('deliveries/T-D.json', {'history': fixture.history(('investigating', 2)), 'dispatched_at': stamp(0), 'merged_at': stamp(5),
                                         'delivery_stage': 'complete', 'updated_at': stamp(9)})
        self.decide('g1', 'g1', 'accepted', 3)
        self.decide('g2', 'g2', 'approved', 4)
        self.decide('post-merge', 'post_merge', 'accepted', 6)
        self.assertEqual([('enter', 'investigating', stamp(2))], self.moves())

    def test_the_legacy_dispatched_stage_is_investigating(self):
        self.delivery(delivery_stage='dispatched', updated_at=stamp(2))
        self.assertEqual([('enter', 'investigating', stamp(2))], self.moves())

    def test_the_legacy_verified_stages_exit_a_box_that_reached_a_station(self):
        for stage in ('complete', 'verified', 'integration_verified', 'completed'):
            with self.subTest(stage=stage):
                self.delivery(dispatched_at=stamp(1), delivery_stage=stage, updated_at=stamp(5))
                self.assertEqual([('enter', 'investigating', stamp(1)), ('exit', 'investigating', stamp(5))], self.moves())
                self.assertEqual(['T-D'], self.box_ids())

    def test_a_complete_stage_without_a_reached_station_puts_no_box_on_the_floor(self):
        for stage in ('complete', 'verified', 'integration_verified', 'completed'):
            with self.subTest(stage=stage):
                self.delivery(delivery_stage=stage, updated_at=stamp(5))
                payload = self.payload()
                self.assertEqual(([], [], []), (payload['boxes'], payload['events'], payload['warnings']))

    def test_uninvestigated_and_ready_put_no_box_on_the_floor_whatever_else_the_record_says(self):
        for stage in ('uninvestigated', 'ready'):
            with self.subTest(stage=stage):
                self.delivery(delivery_stage=stage, dispatched_at=stamp(1), merged_at=stamp(3), updated_at=stamp(5))
                self.decide('g1', 'g1', 'accepted', 2)
                payload = self.payload()
                self.assertEqual(([], [], []), (payload['boxes'], payload['events'], payload['warnings']))

    def test_every_terminal_task_status_without_an_exit_has_no_box_and_no_events(self):
        for status in sorted(delivery_process.TERMINAL_TASK_STATUSES):
            with self.subTest(status=status):
                self.put('tasks/proj-alpha/T-D.json', {'id': 'T-D', 'project': 'proj-alpha', 'owner_session_id': ALPHA, 'status': status})
                self.put('deliveries/T-D.json', {'delivery_stage': 'implementation', 'dispatched_at': stamp(1), 'updated_at': stamp(5)})
                payload = self.payload()
                self.assertEqual(([], [], []), (payload['boxes'], payload['events'], payload['warnings']))

    def test_every_terminal_task_status_that_reached_an_exit_keeps_its_box_for_replay(self):
        for status in sorted(delivery_process.TERMINAL_TASK_STATUSES):
            with self.subTest(status=status):
                self.put('tasks/proj-alpha/T-D.json', {'id': 'T-D', 'project': 'proj-alpha', 'owner_session_id': ALPHA, 'status': status})
                self.put('deliveries/T-D.json', {'delivery_stage': 'verified', 'dispatched_at': stamp(1), 'updated_at': stamp(5)})
                self.assertEqual(['T-D'], self.box_ids())
                self.assertEqual(('exit', 'investigating', stamp(5)), self.moves()[-1])

    def test_a_status_outside_the_terminal_set_keeps_the_box(self):
        for status in ('in_progress', 'blocked', 'archived'):
            with self.subTest(status=status):
                self.put('tasks/proj-alpha/T-D.json', {'id': 'T-D', 'project': 'proj-alpha', 'owner_session_id': ALPHA, 'status': status})
                self.put('deliveries/T-D.json', {'delivery_stage': 'implementation', 'dispatched_at': stamp(1), 'updated_at': stamp(5)})
                self.assertEqual(['T-D'], self.box_ids())

    def test_a_refusal_before_the_anchor_is_kept_when_the_derived_standing_is_earlier(self):
        self.delivery(dispatched_at=stamp(1), delivery_stage='review', updated_at=stamp(10))
        self.put('decisions/T-D/back.json', {'verdict': 'changes_requested', 'decided_at': stamp(3)})
        self.assertEqual([('enter', 'investigating'), ('refuse', 'investigating'), ('move', 'review')], self.steps_of('T-D'))

    def test_a_refusal_before_the_first_derived_moment_is_left_out(self):
        self.delivery(dispatched_at=stamp(1), delivery_stage='review', updated_at=stamp(10))
        self.put('decisions/T-D/early.json', {'verdict': 'changes_requested', 'decided_at': stamp(0)})
        self.assertEqual([('enter', 'investigating'), ('move', 'review')], self.steps_of('T-D'))


class GuardedReadTests(FactoryCase):
    def setUp(self):
        super().setUp()
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        self.outside = Path(outside.name)

    def put_outside(self, relative, record):
        """A JSON file outside the mailbox root, and a symlink at `relative` below the root that points to it."""
        target = self.outside / relative.replace('/', '_')
        target.write_text(json.dumps(record))
        link = self.root / relative
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target)

    def test_symlinked_oversized_and_invalid_records_become_warnings_and_are_skipped(self):
        valid_history = {'delivery_stage': 'investigating', 'history': fixture.history(('investigating', 1))}
        for task_id in ('T-LINK', 'T-HUGE', 'T-BROKEN', 'T-LIST'):
            self.owned_task_record(task_id)
        self.put_outside('deliveries/T-LINK.json', valid_history)
        self.put('deliveries/T-HUGE.json', ' ' * 4_000_001)
        self.put('deliveries/T-BROKEN.json', '{broken')
        self.put('deliveries/T-LIST.json', '[1]')
        self.task('T-DEC', [('investigating', 1)], {'good': {'decision_type': 'g2', 'verdict': 'changes_requested', 'decided_at': stamp(2)},
                                                      'huge': ' ' * 4_000_001, 'broken': '{broken', 'list': '[1]'})
        self.put_outside('decisions/T-DEC/linked.json', {'verdict': 'rejected', 'decided_at': stamp(3)})
        self.task('T-DIRLINK', [('investigating', 1)])
        (self.root / 'decisions').mkdir(exist_ok=True)
        (self.root / 'decisions' / 'T-DIRLINK').symlink_to(self.outside, target_is_directory=True)
        self.put_outside('sessions/linked.json', {'session_id': 'sess-leak', 'project': 'proj-alpha', 'role': 'worker'})
        self.put_outside('inbox/orchestrator/linked.json', {'type': 'status_report', 'from_session_id': ALPHA,
                                                             'created_at': stamp(300), 'status': 'blocked'})
        payload = self.payload()
        self.assertCountEqual([
            'deliveries/T-LINK.json: symlink/outside data root', 'deliveries/T-HUGE.json: exceeds 4 MB limit',
            'deliveries/T-BROKEN.json: invalid JSON', 'deliveries/T-LIST.json: record is not a JSON object',
            'decisions/T-DEC/linked.json: symlink/outside data root', 'decisions/T-DEC/huge.json: exceeds 4 MB limit',
            'decisions/T-DEC/broken.json: invalid JSON', 'decisions/T-DEC/list.json: record is not a JSON object',
            'decisions/T-DIRLINK: symlinked directory not followed', 'sessions/linked.json: symlink/outside data root',
            'inbox/orchestrator/linked.json: symlink/outside data root'], payload['warnings'])
        self.assertNotIn(str(self.root), ' '.join(payload['warnings']))
        self.assertEqual(['T-DEC', 'T-DIRLINK'], [box['task_id'] for box in payload['boxes']])
        self.assertEqual(['T-DEC/refuse/good'], [event['id'] for event in payload['events'] if event['kind'] == 'refuse'])
        self.assertEqual([ALPHA, BETA], [lane['session_id'] for lane in payload['lanes']])
        self.assertIsNone(self.lane(ALPHA)['last_status'])

    def test_non_finite_number_in_a_delivery_record_is_a_warning(self):
        self.owned_task_record('T-NUM')
        for literal in ('NaN', 'Infinity', '-Infinity', '1e400'):
            with self.subTest(literal):
                self.put('deliveries/T-NUM.json', '{"delivery_stage": "investigating", "weight": %s, "history": [{"stage": "investigating", "at": "%s"}]}'
                         % (literal, stamp(1)))
                payload = self.payload()
                self.assertEqual([f'deliveries/T-NUM.json: Non-finite JSON number: {literal}'], payload['warnings'])
                self.assertEqual(([], []), (payload['boxes'], payload['events']))

    def test_non_finite_number_in_a_decision_record_is_a_warning_and_keeps_the_other_events(self):
        self.task('T-NUM', [('investigating', 1)], {'inf': '{"verdict": "rejected", "decided_at": "%s", "weight": Infinity}' % stamp(2)})
        payload = self.payload()
        self.assertEqual(['decisions/T-NUM/inf.json: Non-finite JSON number: Infinity'], payload['warnings'])
        self.assertEqual([('enter', 'investigating')], [(event['kind'], event['stage']) for event in payload['events']])

    def test_malformed_event_time_is_one_warning_per_record(self):
        self.owned_task_record('T-M')
        self.put('deliveries/T-M.json', {'delivery_stage': 'review', 'history': [
            {'stage': 'investigating', 'at': stamp(1)}, {'stage': 'implementation', 'at': 'yesterday'}, 'not an object',
            {'stage': 'complete'}, {'stage': 'ready', 'at': 5}, {'stage': 'review', 'at': '2026-11-20T09:03:00'},
            {'stage': 'review', 'at': stamp(4)}]})
        payload = self.payload()
        self.assertEqual([f'deliveries/T-M.json: {MALFORMED}'], payload['warnings'])
        self.assertEqual(['T-M/stage/investigating', 'T-M/stage/review'], [event['id'] for event in payload['events']])

    def test_malformed_refusal_time_is_one_warning_per_refusal_record_and_other_decisions_stay_silent(self):
        self.task('T-D', [('investigating', 1), ('implementation', 2)], {
            'bad-time': {'decision_type': 'g2', 'verdict': 'changes_requested', 'decided_at': 'tomorrow'},
            'no-time': {'verdict': 'changes_requested'},
            'naive-time': {'decision_type': 'g1', 'verdict': 'blocked', 'decided_at': '2026-11-20T09:05:00'},
            'number-time': {'verdict': 'changes_requested', 'decided_at': 5},
            'stale-bad-time': {'verdict': 'rejected', 'decided_at': 'tomorrow'},
            'approval': {'verdict': 'approved', 'decided_at': 'tomorrow'},
            'no-verdict': {'decided_at': 'tomorrow'}})
        payload = self.payload()
        self.assertCountEqual([f'decisions/T-D/{name}.json: {MALFORMED}' for name in ('bad-time', 'no-time', 'naive-time', 'number-time')],
                              payload['warnings'])
        self.assertEqual([('enter', 'investigating'), ('move', 'implementation')], [(event['kind'], event['stage']) for event in payload['events']])

    def test_history_that_is_present_but_not_a_list_gives_one_warning_and_no_box(self):
        self.owned_task_record('T-H')
        for history in ('oops', {'at': 1}, 5, 0, ''):
            with self.subTest(history=history):
                self.put('deliveries/T-H.json', {'delivery_stage': 'review', 'history': history})
                payload = self.payload()
                self.assertEqual(([], [f'deliveries/T-H.json: {MALFORMED}']), (payload['boxes'], payload['warnings']))

    def put_historyless(self, task_id='T-H', **fields):
        self.owned_task_record(task_id)
        self.put(f'deliveries/{task_id}.json', fields)

    def test_a_record_without_history_at_a_station_gets_a_box_and_one_enter_event_at_its_updated_at(self):
        for stage in fixture.STAGE_ORDER:
            for history in ({}, {'history': None}):
                with self.subTest(stage=stage, history=history):
                    self.put_historyless(delivery_stage=stage, updated_at=stamp(7), created_at=stamp(1), **history)
                    payload = self.payload()
                    self.assertEqual([('T-H', stage)], [(box['task_id'], box['stage']) for box in payload['boxes']])
                    self.assertEqual([], payload['warnings'])
                    self.assertEqual([{'id': f'T-H/stage/{stage}', 'task_id': 'T-H', 'kind': 'enter', 'stage': stage, 'gate': None,
                                       'at': stamp(7)}], payload['events'])

    def test_a_record_without_history_falls_back_to_created_at_when_updated_at_is_missing_or_invalid(self):
        for name, fields in (('missing', {}), ('not text', {'updated_at': 5}), ('naive', {'updated_at': '2026-11-20T09:05:00'}),
                             ('garbage', {'updated_at': 'yesterday'}), ('null', {'updated_at': None})):
            with self.subTest(name):
                self.put_historyless(delivery_stage='review', created_at=stamp(3), **fields)
                payload = self.payload()
                self.assertEqual(([('enter', 'review', stamp(3))], []),
                                 ([(e['kind'], e['stage'], e['at']) for e in payload['events']], payload['warnings']))
                self.assertEqual(['T-H'], [box['task_id'] for box in payload['boxes']])

    def test_a_record_without_history_normalises_a_non_utc_offset_to_utc(self):
        self.put_historyless(delivery_stage='implementation', updated_at='2026-11-20T11:30:00+02:00')
        self.assertEqual(['2026-11-20T09:30:00Z'], [event['at'] for event in self.payload()['events']])

    def test_a_record_without_history_reads_delivery_stage_only_not_process_stage(self):
        self.put_historyless(process_stage='review', updated_at=stamp(2))
        payload = self.payload()
        self.assertEqual(([], [], []), (payload['boxes'], payload['events'], payload['warnings']))

    def test_a_record_without_history_at_a_non_station_stage_gives_no_box_no_event_and_no_warning_whatever_its_times(self):
        for stage in ('uninvestigated', 'ready', None, 'other', 5):
            for times in ({'updated_at': stamp(2)}, {}, {'updated_at': 'yesterday', 'created_at': 5}):
                with self.subTest(stage=stage, times=times):
                    fields = dict(times) if stage is None else {'delivery_stage': stage, **times}
                    self.put_historyless(**fields)
                    payload = self.payload()
                    self.assertEqual(([], [], []), (payload['boxes'], payload['events'], payload['warnings']))

    def test_a_record_without_history_at_a_station_or_complete_and_without_any_valid_moment_gives_no_box_and_one_warning(self):
        for stage in ('verification', 'complete', 'dispatched', 'verified'):
            for name, times in (('no times', {}), ('both invalid', {'updated_at': 'yesterday', 'created_at': '2026-11-20T09:05:00'}),
                                ('not text', {'updated_at': 5, 'created_at': ['x']}), ('null', {'updated_at': None, 'created_at': None})):
                with self.subTest(stage=stage, times=name):
                    self.put_historyless(delivery_stage=stage, **times)
                    payload = self.payload()
                    self.assertEqual(([], [], ['deliveries/T-H.json: malformed factory event']),
                                     (payload['boxes'], payload['events'], payload['warnings']))

    def test_a_refusal_decided_after_the_enter_moment_of_a_record_without_history_is_a_refuse_event_at_its_station(self):
        self.put_historyless(delivery_stage='implementation', updated_at=stamp(5))
        self.put('decisions/T-H/review.json', {'decision_type': 'report_review', 'verdict': 'changes_requested', 'decided_at': stamp(6)})
        self.assertEqual([('T-H/stage/implementation', 'enter', 'implementation', None), ('T-H/refuse/review', 'refuse', 'implementation', 'report')],
                         [(e['id'], e['kind'], e['stage'], e['gate']) for e in self.events_of('T-H')])

    def test_a_refusal_decided_before_the_enter_moment_of_a_record_without_history_is_left_out(self):
        self.put_historyless(delivery_stage='implementation', updated_at=stamp(5))
        self.put('decisions/T-H/review.json', {'decision_type': 'report_review', 'verdict': 'changes_requested', 'decided_at': stamp(4)})
        self.assertEqual([('enter', 'implementation')], self.steps_of('T-H'))

    def test_a_done_or_cancelled_task_with_a_record_without_history_at_a_station_gets_no_box_no_event_and_no_warning(self):
        for status in ('done', 'cancelled'):
            with self.subTest(status=status):
                self.put('tasks/proj-alpha/T-H.json', {'id': 'T-H', 'project': 'proj-alpha', 'owner_session_id': ALPHA, 'status': status})
                self.put('deliveries/T-H.json', {'delivery_stage': 'review', 'updated_at': stamp(5)})
                payload = self.payload()
                self.assertEqual(([], [], []), (payload['boxes'], payload['events'], payload['warnings']))

    def test_a_history_list_wins_over_delivery_stage_and_updated_at_of_the_record(self):
        self.owned_task_record('T-H')
        self.put('deliveries/T-H.json', {'delivery_stage': 'review', 'updated_at': stamp(9), 'created_at': stamp(8),
                                         'history': [{'stage': 'investigating', 'at': stamp(1)}, {'stage': 'review', 'at': stamp(2)}]})
        self.assertEqual([('T-H/stage/investigating', stamp(1)), ('T-H/stage/review', stamp(2))],
                         [(event['id'], event['at']) for event in self.events_of('T-H')])

    def test_an_empty_history_list_gives_no_event_even_when_the_record_has_a_station_and_times(self):
        self.owned_task_record('T-H')
        self.put('deliveries/T-H.json', {'delivery_stage': 'review', 'updated_at': stamp(9), 'history': []})
        self.assertEqual([], self.events_of('T-H'))

    def test_a_record_without_history_and_without_a_task_gives_no_box(self):
        self.put('deliveries/T-NONE.json', {'delivery_stage': 'review', 'updated_at': stamp(2)})
        payload = self.payload()
        self.assertEqual(([], []), (payload['boxes'], payload['events']))

    def test_a_history_that_is_not_a_list_leaves_the_other_tasks_projected(self):
        self.task('T-GOOD', [('investigating', 1)])
        self.owned_task_record('T-H')
        self.put('deliveries/T-H.json', {'delivery_stage': 'review', 'history': 'oops'})
        payload = self.payload()
        self.assertEqual(['T-GOOD'], [box['task_id'] for box in payload['boxes']])
        self.assertEqual([f'deliveries/T-H.json: {MALFORMED}'], payload['warnings'])

    def test_task_owners_that_are_a_list_or_an_object_give_no_box_and_the_valid_task_stays(self):
        self.task('T-VALID', [('investigating', 1), ('implementation', 2)])
        self.task('T-LIST', [('investigating', 3)], owner=[ALPHA])
        self.task('T-OBJECT', [('investigating', 4)], owner={'session_id': ALPHA})
        payload = self.payload()
        self.assertEqual(['T-VALID'], [box['task_id'] for box in payload['boxes']])
        self.assertEqual({'T-VALID'}, {event['task_id'] for event in payload['events']})
        self.assertEqual([], payload['warnings'])
        self.assertEqual(['proj-alpha', 'proj-beta'], [lane['project'] for lane in payload['lanes']])

    def test_status_reports_whose_sender_is_a_list_or_an_object_are_not_used_and_the_valid_report_stays(self):
        self.put('inbox/orchestrator/valid.json', {'type': 'status_report', 'from_session_id': ALPHA, 'status': 'idle', 'created_at': stamp(10)})
        for name, sender in (('list', [ALPHA]), ('object', {'session_id': ALPHA})):
            self.put(f'inbox/orchestrator/{name}.json', {'type': 'status_report', 'from_session_id': sender, 'status': 'blocked', 'created_at': stamp(50)})
        payload = self.payload()
        self.assertEqual({'status': 'idle', 'at': stamp(10)}, self.lane(ALPHA)['last_status'])
        self.assertIsNone(self.lane(BETA)['last_status'])
        self.assertEqual([], payload['warnings'])

    def test_warnings_are_the_factory_projections_own_and_unowned_tasks_are_not_read(self):
        self.full_mailbox()
        self.put('projects/broken.json', '{broken')
        self.put('deliveries/T-GHOST.json', '{broken')
        self.assertIn('projects/broken.json: invalid JSON', server.build_dashboard(self.root)['warnings'])
        self.assertEqual([], self.payload()['warnings'])
        self.assertNotIn(fixture.GHOST, [box['task_id'] for box in self.payload()['boxes']])


class DuplicateTaskTests(FactoryCase):
    DUPLICATE = 'duplicate task identity'

    def duplicate(self, alpha_owner, beta_owner):
        for project, owner in (('proj-alpha', alpha_owner), ('proj-beta', beta_owner)):
            self.put(f'tasks/{project}/T-DUP.json', {'id': 'T-DUP', 'project': project, 'title': 'Twice', 'owner_session_id': owner})
        self.put('deliveries/T-DUP.json', '{broken')
        self.put('decisions/T-DUP/g1.json', '{broken')
        self.task('T-OK', [('investigating', 1), ('implementation', 2)])

    def assert_only_the_other_task_is_projected(self, payload):
        self.assertEqual(['T-OK'], [box['task_id'] for box in payload['boxes']])
        ids = [event['id'] for event in payload['events']]
        self.assertEqual(['T-OK/stage/investigating', 'T-OK/stage/implementation'], ids)
        self.assertEqual(len(ids), len(set(ids)))

    def test_a_duplicate_owned_by_one_lane_in_both_records_warns_once_per_record_and_has_no_box(self):
        self.duplicate(ALPHA, ALPHA)
        payload = self.payload()
        self.assertCountEqual([f'tasks/proj-alpha/T-DUP.json: {self.DUPLICATE}', f'tasks/proj-beta/T-DUP.json: {self.DUPLICATE}'],
                              payload['warnings'])
        self.assert_only_the_other_task_is_projected(payload)

    def test_a_duplicate_whose_records_have_different_lane_owners_warns_for_both_and_has_no_box(self):
        self.duplicate(ALPHA, BETA)
        payload = self.payload()
        self.assertCountEqual([f'tasks/proj-alpha/T-DUP.json: {self.DUPLICATE}', f'tasks/proj-beta/T-DUP.json: {self.DUPLICATE}'],
                              payload['warnings'])
        self.assert_only_the_other_task_is_projected(payload)

    def test_a_duplicate_whose_records_are_owned_by_no_lane_gives_no_factory_warning(self):
        self.duplicate(GHOST_SESSION, 'sess-other')
        payload = self.payload()
        self.assertEqual([], payload['warnings'])
        self.assert_only_the_other_task_is_projected(payload)

    def test_a_duplicate_with_one_record_owned_by_a_lane_warns_for_that_record_only(self):
        self.duplicate(ALPHA, GHOST_SESSION)
        payload = self.payload()
        self.assertEqual([f'tasks/proj-alpha/T-DUP.json: {self.DUPLICATE}'], payload['warnings'])
        self.assert_only_the_other_task_is_projected(payload)


class UtcTimeTests(FactoryCase):
    def test_event_times_are_written_in_utc_with_the_z_suffix_and_keep_fractional_seconds(self):
        self.owned_task_record('T-U')
        self.put('deliveries/T-U.json', {'history': [
            {'stage': 'investigating', 'at': '2026-11-20T12:10:00Z'},
            {'stage': 'implementation', 'at': '2026-11-20T14:20:00.250+02:00'},
            {'stage': 'complete', 'at': '2026-11-20T15:40:00+03:00'}]})
        self.put('decisions/T-U/g1.json', {'decision_type': 'g1', 'verdict': 'blocked', 'decided_at': '2026-11-20T14:30:00+02:00'})
        self.assertEqual([('enter', '2026-11-20T12:10:00Z'), ('move', '2026-11-20T12:20:00.250000Z'),
                          ('refuse', '2026-11-20T12:30:00Z'), ('exit', '2026-11-20T12:40:00Z')],
                         [(event['kind'], event['at']) for event in self.payload()['events']])

    def test_last_status_time_is_written_in_utc_with_the_z_suffix(self):
        self.put('inbox/orchestrator/offset.json', {'type': 'status_report', 'from_session_id': ALPHA, 'status': 'waiting',
                                                     'created_at': '2026-11-20T14:50:00+02:00'})
        self.assertEqual({'status': 'waiting', 'at': '2026-11-20T12:50:00Z'}, self.lane(ALPHA)['last_status'])

    def test_last_status_time_keeps_fractional_seconds(self):
        self.put('inbox/orchestrator/fraction.json', {'type': 'status_report', 'from_session_id': ALPHA, 'status': 'working',
                                                       'created_at': '2026-11-20T14:51:00.125+02:00'})
        self.assertEqual({'status': 'working', 'at': '2026-11-20T12:51:00.125000Z'}, self.lane(ALPHA)['last_status'])

    def test_ordering_follows_the_moment_not_the_offset_text(self):
        self.owned_task_record('T-O')
        self.put('deliveries/T-O.json', {'history': [
            {'stage': 'investigating', 'at': '2026-11-20T12:00:00Z'},
            {'stage': 'implementation', 'at': '2026-11-20T13:30:00+02:00'},
            {'stage': 'review', 'at': '2026-11-20T11:45:00Z'}]})
        self.assertEqual([('enter', 'implementation'), ('move', 'review')], self.steps_of('T-O'))
        self.assertEqual(['2026-11-20T11:30:00Z', '2026-11-20T11:45:00Z'], [event['at'] for event in self.events_of('T-O')])


class UnrepresentableTimeTests(FactoryCase):
    UNREPRESENTABLE = ('0001-01-01T00:00:00+01:00', '9999-12-31T23:30:00-01:00')

    def other_task_and_lane_stay(self, payload):
        self.assertIn('T-OTHER', [box['task_id'] for box in payload['boxes']])
        self.assertEqual([('enter', 'investigating'), ('move', 'implementation')],
                         [(event['kind'], event['stage']) for event in payload['events'] if event['task_id'] == 'T-OTHER'])
        self.assertEqual([ALPHA, BETA], [lane['session_id'] for lane in payload['lanes']])

    def test_a_history_time_utc_cannot_express_leaves_the_entry_out_with_one_warning(self):
        for value in self.UNREPRESENTABLE:
            with self.subTest(value=value):
                self.task('T-OTHER', [('investigating', 1), ('implementation', 2)], owner=BETA, project='proj-beta')
                self.owned_task_record('T-H')
                self.put('deliveries/T-H.json', {'history': [
                    {'stage': 'investigating', 'at': stamp(1)}, {'stage': 'implementation', 'at': value}, {'stage': 'review', 'at': stamp(3)}]})
                payload = self.payload()
                self.assertEqual([f'deliveries/T-H.json: {MALFORMED}'], payload['warnings'])
                self.assertEqual([('enter', 'investigating'), ('move', 'review')],
                                 [(event['kind'], event['stage']) for event in payload['events'] if event['task_id'] == 'T-H'])
                self.other_task_and_lane_stay(payload)

    def test_a_refusal_time_utc_cannot_express_gives_no_refuse_event_and_one_warning(self):
        for value in self.UNREPRESENTABLE:
            with self.subTest(value=value):
                self.task('T-OTHER', [('investigating', 1), ('implementation', 2)], owner=BETA, project='proj-beta')
                self.task('T-R', [('investigating', 1), ('implementation', 2)],
                          {'bad': {'decision_type': 'g1', 'verdict': 'blocked', 'decided_at': value}})
                payload = self.payload()
                self.assertEqual([f'decisions/T-R/bad.json: {MALFORMED}'], payload['warnings'])
                self.assertEqual([('enter', 'investigating'), ('move', 'implementation')],
                                 [(event['kind'], event['stage']) for event in payload['events'] if event['task_id'] == 'T-R'])
                self.other_task_and_lane_stay(payload)

    def test_a_status_report_time_utc_cannot_express_is_not_used_and_gives_no_warning(self):
        self.put('inbox/orchestrator/older.json', {'type': 'status_report', 'from_session_id': ALPHA, 'status': 'idle', 'created_at': stamp(10)})
        for value in self.UNREPRESENTABLE:
            with self.subTest(value=value):
                path = self.put('inbox/orchestrator/broken.json', {'type': 'status_report', 'from_session_id': ALPHA, 'status': 'blocked', 'created_at': value})
                payload = self.payload()
                self.assertEqual({'status': 'idle', 'at': stamp(10)}, self.lane(ALPHA)['last_status'])
                self.assertEqual([], payload['warnings'])
                self.assertEqual([ALPHA, BETA], [lane['session_id'] for lane in payload['lanes']])
                path.unlink()

    def test_a_status_report_time_utc_cannot_express_leaves_no_last_status_when_it_is_the_only_report(self):
        for value in self.UNREPRESENTABLE:
            with self.subTest(value=value):
                path = self.put('inbox/orchestrator/broken.json', {'type': 'status_report', 'from_session_id': ALPHA, 'status': 'blocked', 'created_at': value})
                self.assertIsNone(self.lane(ALPHA)['last_status'])
                self.assertEqual([], self.payload()['warnings'])
                path.unlink()


if __name__ == '__main__':
    unittest.main()

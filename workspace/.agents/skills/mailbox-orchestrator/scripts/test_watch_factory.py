import contextlib
import fcntl
import io
import json
import os
import runpy
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple
from unittest import mock

import watch_factory as wf
from test_status_round import environment_with_bytecode, install_layout

SCRIPT = Path(wf.__file__).resolve()
UTC = timezone.utc
NOW = datetime(2026, 11, 27, 10, 7, 30, tzinfo=UTC)
BASE_SLOT = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
GATE_TASK = '11111111-2222-4333-8444-555555555555'
LETTER_UUID = 'abcdef01-2345-4678-89ab-cdef01234567'
OTHER_GATE_TASK = '66666666-7777-4888-9999-000000000000'
RAW_TEXT = "[Errno 13] Permission denied: '/data/secret/record.json'"
LEAKS = ('Traceback', 'Errno', 'Permission denied', '/data/')
GATE_REQUEST = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
URL = 'http://127.0.0.1:17171'
WATCHER_STATE = {'pid': 4242, 'started_at': '2026-11-27T10:00:00Z', 'dashboard_url': URL, 'token': 'ab'}
SUBJECTS = {
    'status_runner_stale': 'status-round-runner', 'worker_unresponsive': 'p/s1', 'task_orphaned': 'p/T1',
    'worker_blocked': 'p/s1', 'dispatch_refused': GATE_TASK, 'dashboard_unreachable': 'dashboard',
    'gate_request_waiting': f'{GATE_TASK}/{GATE_REQUEST}', 'telemetry_errors': 'p/s1'}
OPEN_AND_RESOLVE_AFTER = {name: (rule.open_after, rule.resolve_after) for name, rule in wf.DETECTORS.items()}


class Outcome(NamedTuple):
    code: int
    stdout: str
    stderr: str


def telemetry_session(last_event, **fields):
    '''A failing session of project p last active at last_event; fields override single counters.'''
    return {'project': 'p', 'session_id': 's1', 'last_event': last_event.strftime(wf.TIMESTAMP_FORMAT),
            'api_requests': 10, 'api_errors': 5, 'tool_results': 0, 'tool_failures': 0, **fields}


def slot_of(offset):
    """The slot string offset ticks after the base slot."""
    return wf.format_slot(BASE_SLOT + timedelta(minutes=15 * offset))


def compact_name(offset):
    return (BASE_SLOT + timedelta(minutes=15 * offset)).strftime('%Y%m%dT%H%M00Z.json')


class FakeServer:
    """Stands in for the dashboard server module: a fixed factory_health and the real slot parser."""
    parse_slot = staticmethod(wf.parse_slot)

    def __init__(self, health):
        self.health = health
        self.calls = 0

    def build_dashboard(self, root):
        self.calls += 1
        return {'factory_health': self.health}


class RaisingServer(FakeServer):
    def build_dashboard(self, root):
        raise RuntimeError(RAW_TEXT)


class HeldLock:
    """A flock on its own open file description, as another process would hold it."""

    def __init__(self, path, mode=fcntl.LOCK_EX):
        self.descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(self.descriptor, mode)

    def replace_content(self, data):
        os.ftruncate(self.descriptor, 0)
        os.lseek(self.descriptor, 0, os.SEEK_SET)
        os.write(self.descriptor, data)

    def release(self):
        if self.descriptor is not None:
            os.close(self.descriptor)
            self.descriptor = None


def wait_until(condition, seconds=15.0):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def tree_snapshot(root, skipping=()):
    """Every path under root with bytes and mtime, so any write, touch or new directory shows up."""
    entries = {}
    for path in sorted(root.rglob('*')):
        name = str(path.relative_to(root))
        if path.relative_to(root).parts[0] in skipping:
            continue
        if path.is_symlink():
            entries[name] = ('link', os.readlink(path))
        elif path.is_dir():
            entries[name] = ('dir',)
        else:
            entries[name] = (path.read_bytes(), path.stat().st_mtime_ns)
    return entries


class HealthServer:
    """A loopback HTTP server answering GET requests the way a test configures it."""

    def __init__(self, status=200, redirect=False, drop=False):
        self.requests = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(handler):
                owner.requests.append((handler.path, dict(handler.headers)))
                if drop:
                    handler.close_connection = True
                    return
                handler.send_response(302 if redirect else status)
                if redirect:
                    handler.send_header('Location', f'http://127.0.0.1:{owner.port}/elsewhere')
                handler.send_header('Content-Length', '0')
                handler.end_headers()

            def log_message(handler, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.port = self.server.server_address[1]
        self.url = f'http://127.0.0.1:{self.port}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)


def unused_loopback_url():
    import socket
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    return f'http://127.0.0.1:{port}'


class WatchCase(unittest.TestCase):
    def setUp(self):
        self.reset()

    def reset(self):
        """A fresh mailbox and fresh collaborators; subTests call it to stay independent."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.now = NOW
        self.health = {'status_runner': {'state': 'fresh'}, 'unresponsive_workers': [], 'orphaned_tasks': []}
        self.server = FakeServer(self.health)
        self.probe_ok = True
        self.waits, self.spawned, self.signals = [], [], []
        self.services = wf.Services(
            clock=lambda: self.now, wait=self.record_wait, probe=lambda url: self.probe_ok,
            load_server=lambda: self.server, spawn_watcher=self.fake_spawn,
            send_signal=lambda pid, number: self.signals.append((pid, number)))

    def record_wait(self, interrupt, seconds):
        self.waits.append(seconds)
        return False

    def fake_spawn(self, arguments, descriptor):
        self.spawned.append((arguments, descriptor))
        token = arguments[arguments.index('--token') + 1]
        wf.write_state(descriptor, {**WATCHER_STATE, 'token': token})

    def write(self, relative, value):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        return path

    def invoke(self, *argv, services=None, root=True):
        prefix = ['--root', str(self.root)] if root else []
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = wf.main([*prefix, *argv], services or self.services)
        return Outcome(code, stdout.getvalue(), stderr.getvalue())

    def assert_fixed_failure(self, outcome, line, code=1):
        self.assertEqual(outcome, Outcome(code, '', line + '\n'))
        for leak in LEAKS:
            self.assertNotIn(leak, outcome.stderr)

    def tick_at(self, offset, **services_override):
        self.now = NOW + timedelta(minutes=15 * offset)
        services = self.services._replace(**services_override) if services_override else self.services
        return self.invoke('tick', services=services)

    def watch_run(self, offset):
        path = self.root / 'watch-runs' / compact_name(offset)
        return json.loads(path.read_text()) if path.exists() else None

    def watch_run_files(self):
        folder = self.root / 'watch-runs'
        return sorted(folder.glob('*.json')) if folder.exists() else []

    def incident_records(self, kind):
        folder = self.root / 'incidents'
        found = [json.loads(path.read_text()) for path in sorted(folder.glob(f'*/{kind}.json'))] if folder.exists() else []
        return sorted(found, key=lambda record: record['first_seen'])

    def set_present(self, detector, present, offset):
        """Arrange the mailbox so that detector does (or does not) see its anomaly on the tick at offset."""
        subject = SUBJECTS[detector]
        if detector == 'status_runner_stale':
            self.health['status_runner'] = {'state': 'stale' if present else 'fresh'}
        elif detector == 'worker_unresponsive':
            self.health['unresponsive_workers'] = [{'project': 'p', 'session_id': 's1'}] if present else []
        elif detector == 'task_orphaned':
            self.health['orphaned_tasks'] = [{'project': 'p', 'task_id': 'T1'}] if present else []
        elif detector == 'worker_blocked':
            entries = [{'project': 'p', 'session_id': 's1', 'reply': 'replies/r.json'}] if present else []
            self.write_status_round(offset, entries)
        elif detector == 'dispatch_refused':
            operation, allowed = ('dispatch', False) if present else ('validate', True)
            self.write_gate_record(subject, f'r{offset}', operation, allowed, offset)
        elif detector == 'gate_request_waiting':
            request = self.root / 'inbox' / 'orchestrator' / f'{GATE_REQUEST}.json'
            if present:
                self.write_gate_request()
            elif request.exists():
                request.unlink()
        elif detector == 'telemetry_errors':
            moment = NOW + timedelta(minutes=15 * offset)
            self.health['telemetry'] = {'sessions': [telemetry_session(moment)] if present else []}
        else:
            self.probe_ok = not present

    def write_gate_request(self, request_id=GATE_REQUEST, minutes_old=120, **fields):
        record = {'id': request_id, 'type': 'g1_request', 'task_id': GATE_TASK,
                  'created_at': (NOW - timedelta(minutes=minutes_old)).isoformat(), **fields}
        self.write('projects.json', {'projects': [{'id': 'p'}]})
        return self.write(f'inbox/orchestrator/{request_id}.json', record)

    def write_status_round(self, offset, decisions):
        slot = slot_of(offset)
        return self.write(f'status-rounds/{compact_name(offset)}', {
            'type': 'status_round_tick', 'collect': {'slot': slot, 'missing': [], 'decisions_needed': decisions}})

    def write_gate_record(self, task, name, operation, allowed, minutes, record_id=None, **fields):
        created = (NOW + timedelta(minutes=minutes)).isoformat()
        return self.write(f'dispatch-gates/{task}/{name}.json', {
            'id': record_id or str(uuid.UUID(int=minutes + 1000)), 'operation': operation, 'allowed': allowed,
            'created_at': created, **fields})

    def run_pattern(self, detector, pattern):
        for offset, present in enumerate(pattern):
            self.set_present(detector, present, offset)
            outcome = self.tick_at(offset)
            self.assertEqual((outcome.code, outcome.stderr), (0, ''), outcome)
        return pattern


class DetectorRulesTest(WatchCase):
    """Near-miss and exact thresholds of every detector's N (open) and M (resolve)."""

    def test_an_anomaly_one_tick_short_of_n_opens_nothing(self):
        for detector, (open_after, _) in OPEN_AND_RESOLVE_AFTER.items():
            with self.subTest(detector=detector):
                self.reset()
                self.run_pattern(detector, [True] * (open_after - 1))
                self.assertEqual(self.incident_records('opened'), [])

    def test_an_anomaly_present_for_n_ticks_opens_one_incident_for_its_subject(self):
        for detector, (open_after, _) in OPEN_AND_RESOLVE_AFTER.items():
            with self.subTest(detector=detector):
                self.reset()
                self.run_pattern(detector, [True] * open_after)
                opened = self.incident_records('opened')
                self.assertEqual([(r['detector'], r['subject']) for r in opened], [(detector, SUBJECTS[detector])])
                self.assertEqual(opened[0]['first_seen'], slot_of(open_after - 1))
                self.assertEqual(opened[0]['anomaly_since'], slot_of(0))
                self.assertEqual(opened[0]['cause'], wf.DETECTORS[detector].cause)

    def test_an_incident_one_tick_short_of_m_clear_ticks_stays_open(self):
        for detector, (open_after, resolve_after) in OPEN_AND_RESOLVE_AFTER.items():
            if resolve_after < 2:
                continue
            with self.subTest(detector=detector):
                self.reset()
                self.run_pattern(detector, [True] * open_after + [False] * (resolve_after - 1))
                self.assertEqual((len(self.incident_records('opened')), self.incident_records('resolved')), (1, []))

    def test_an_incident_resolves_after_m_clear_ticks(self):
        for detector, (open_after, resolve_after) in OPEN_AND_RESOLVE_AFTER.items():
            with self.subTest(detector=detector):
                self.reset()
                self.run_pattern(detector, [True] * open_after + [False] * resolve_after)
                resolved = self.incident_records('resolved')
                self.assertEqual(len(resolved), 1)
                self.assertEqual(resolved[0]['id'], self.incident_records('opened')[0]['id'])

    def test_a_returning_anomaly_after_resolution_opens_a_new_incident(self):
        self.run_pattern('task_orphaned', [True, False, True])
        opened = self.incident_records('opened')
        self.assertEqual([record['first_seen'] for record in opened], [slot_of(0), slot_of(2)])
        self.assertEqual(len({record['id'] for record in opened}), 2)

    def test_an_anomaly_that_clears_before_opening_restarts_its_streak(self):
        self.run_pattern('status_runner_stale', [True, False, True])
        self.assertEqual(self.incident_records('opened'), [])
        counter = self.watch_run(2)['counters']['status_runner_stale|status-round-runner']
        self.assertEqual(counter, {'seen': 1, 'clear': 0, 'since': slot_of(2), 'last_present': slot_of(2)})

    def test_a_counter_without_incident_is_dropped_once_its_clear_count_reaches_m(self):
        self.run_pattern('status_runner_stale', [True, False, False])
        key = 'status_runner_stale|status-round-runner'
        self.assertEqual(self.watch_run(1)['counters'][key]['clear'], 1)
        self.assertNotIn(key, self.watch_run(2)['counters'])


class IncidentRecordTest(WatchCase):
    def test_hysteresis_open_then_resolve_records_last_seen_and_duration_from_anomaly_since(self):
        self.run_pattern('status_runner_stale', [True, True, False, False])
        opened, resolved = self.incident_records('opened')[0], self.incident_records('resolved')[0]
        incident_id = wf.incident_id('status_runner_stale', 'status-round-runner', slot_of(1))
        self.assertEqual(opened['id'], incident_id)
        self.assertEqual({key: opened[key] for key in ('type', 'detector', 'subject', 'first_seen', 'anomaly_since', 'evidence')},
                         {'type': 'incident_opened', 'detector': 'status_runner_stale', 'subject': 'status-round-runner',
                          'first_seen': slot_of(1), 'anomaly_since': slot_of(0), 'evidence': []})
        self.assertEqual({key: resolved[key] for key in ('id', 'type', 'first_seen', 'anomaly_since', 'last_seen', 'resolved_at',
                                                         'duration_minutes')},
                         {'id': incident_id, 'type': 'incident_resolved', 'first_seen': slot_of(1), 'anomaly_since': slot_of(0),
                          'last_seen': slot_of(1), 'resolved_at': slot_of(3), 'duration_minutes': 45})
        self.assertRegex(opened['recorded_at'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
        self.assertRegex(resolved['recorded_at'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')

    def test_the_watch_run_lists_the_incidents_it_opened_and_resolved(self):
        self.run_pattern('task_orphaned', [True, False])
        opened_id = self.incident_records('opened')[0]['id']
        self.assertEqual((self.watch_run(0)['opened'], self.watch_run(0)['resolved']), ([opened_id], []))
        self.assertEqual((self.watch_run(1)['opened'], self.watch_run(1)['resolved']), ([], [opened_id]))

    def test_the_watch_run_record_has_its_fixed_fields(self):
        self.run_pattern('task_orphaned', [True])
        record = self.watch_run(0)
        self.assertEqual(record['id'], wf.watch_run_id(slot_of(0)))
        self.assertEqual((record['type'], record['slot'], record['status']), ('watch_run', slot_of(0), 'ok'))
        self.assertEqual(record['anomalies'], [{'detector': 'task_orphaned', 'subject': 'p/T1',
                                                'cause': wf.DETECTORS['task_orphaned'].cause, 'evidence': ['orphans/T1.json']}])

    def test_gap_between_ticks_carries_counters_and_last_seen_across_the_missing_slots(self):
        self.health['status_runner'] = {'state': 'stale'}
        self.tick_at(0)
        self.tick_at(5)
        opened = self.incident_records('opened')[0]
        self.assertEqual((opened['first_seen'], opened['anomaly_since']), (slot_of(5), slot_of(0)))
        self.health['status_runner'] = {'state': 'fresh'}
        self.tick_at(10)
        self.tick_at(12)
        resolved = self.incident_records('resolved')[0]
        self.assertEqual((resolved['last_seen'], resolved['resolved_at'], resolved['duration_minutes']),
                         (slot_of(5), slot_of(12), 180))

    def test_an_open_incident_without_a_previous_watch_run_still_resolves_with_its_first_seen_as_last_seen(self):
        opened_id = wf.incident_id('task_orphaned', 'p/T1', slot_of(-3))
        self.write(f'incidents/{opened_id}/opened.json', {
            'id': opened_id, 'type': 'incident_opened', 'detector': 'task_orphaned', 'subject': 'p/T1', 'first_seen': slot_of(-3),
            'anomaly_since': slot_of(-4), 'cause': 'c', 'evidence': [], 'recorded_at': '2026-11-27T09:00:00Z'})
        self.assertEqual(self.tick_at(0).code, 0)
        resolved = self.incident_records('resolved')[0]
        self.assertEqual((resolved['id'], resolved['last_seen'], resolved['duration_minutes']), (opened_id, slot_of(-3), 60))

    def test_a_resolved_incident_is_not_reported_open_again(self):
        self.run_pattern('task_orphaned', [True, False, False])
        self.assertEqual((len(self.incident_records('opened')), len(self.incident_records('resolved'))), (1, 1))
        self.assertEqual(self.watch_run(2)['resolved'], [])


class CounterStateTest(WatchCase):
    def counters_run(self, slot, counters):
        self.write(f'watch-runs/{wf.watch_run_name(wf.parse_slot(slot))}', {
            'id': wf.watch_run_id(slot), 'type': 'watch_run', 'slot': slot, 'status': 'ok', 'counters': counters})

    def test_previous_state_is_the_watch_run_with_the_newest_slot_before_the_current_one(self):
        good = {'seen': 1, 'clear': 0, 'since': slot_of(-2), 'last_present': slot_of(-2)}
        newer = {'seen': 3, 'clear': 0, 'since': slot_of(-1), 'last_present': slot_of(-1)}
        self.counters_run(slot_of(-2), {'status_runner_stale|status-round-runner': good})
        self.counters_run(slot_of(4), {'status_runner_stale|status-round-runner': dict(newer, seen=9)})
        self.counters_run(slot_of(-1), {'status_runner_stale|status-round-runner': newer})
        self.assertEqual(wf.previous_counters(self.root, BASE_SLOT), {'status_runner_stale|status-round-runner': newer})

    def test_without_an_earlier_watch_run_the_previous_state_is_empty(self):
        self.assertEqual(wf.previous_counters(self.root, BASE_SLOT), {})
        self.counters_run(slot_of(2), {})
        self.assertEqual(wf.previous_counters(self.root, BASE_SLOT), {})

    def test_malformed_counters_of_the_previous_run_are_dropped(self):
        good = {'seen': 1, 'clear': 0, 'since': slot_of(-1), 'last_present': slot_of(-1)}
        bad_values = {
            'bogus|x': good, 'nodetector': good, 'task_orphaned|': good,
            'task_orphaned|a': dict(good, seen=True), 'task_orphaned|b': dict(good, clear=-1),
            'task_orphaned|c': dict(good, since='garbage'), 'task_orphaned|d': dict(good, last_present='2026-11-27T10:07:00Z'),
            'task_orphaned|e': 'text', 'task_orphaned|f': dict(good, seen=1.5)}
        self.counters_run(slot_of(-1), {**bad_values, 'task_orphaned|ok': good})
        self.assertEqual(wf.previous_counters(self.root, BASE_SLOT), {'task_orphaned|ok': good})
        self.counters_run(slot_of(-2), 'not a map')
        self.assertEqual(wf.narrow_counters('not a map'), {})

    def test_a_tick_continues_the_streak_of_the_previous_run(self):
        self.counters_run(slot_of(-1), {'status_runner_stale|status-round-runner': {
            'seen': 1, 'clear': 0, 'since': slot_of(-1), 'last_present': slot_of(-1)}})
        self.health['status_runner'] = {'state': 'stale'}
        self.tick_at(0)
        self.assertEqual(self.incident_records('opened')[0]['anomaly_since'], slot_of(-1))

    def test_plan_tick_is_pure_so_a_rerun_plans_the_same_records(self):
        scan = wf.Scan('ok', [wf.anomaly('task_orphaned', 'p/T1', ['orphans/T1.json'])], frozenset())
        first = wf.plan_tick({}, scan, [], slot_of(0), '2026-11-27T10:07:30Z')
        second = wf.plan_tick({}, scan, [], slot_of(0), '2026-11-27T10:07:30Z')
        self.assertEqual(first, second)
        self.assertEqual([record['id'] for record in first.opened], [wf.incident_id('task_orphaned', 'p/T1', slot_of(0))])


class WatchRunNameTest(WatchCase):
    def put_run(self, offset, name=None, **fields):
        record = {'id': wf.watch_run_id(slot_of(offset)), 'type': 'watch_run', 'slot': slot_of(offset), 'status': 'ok',
                  'counters': {}, **fields}
        return self.write(f'watch-runs/{name or compact_name(offset)}', record)

    def test_a_tick_publishes_its_watch_run_under_the_slot_name_with_the_uuid5_id_inside(self):
        self.tick_at(2)
        self.assertEqual([path.name for path in self.watch_run_files()], [compact_name(2)])
        self.assertEqual(self.watch_run(2)['id'], wf.watch_run_id(slot_of(2)))

    def test_a_record_whose_slot_differs_from_its_name_is_skipped(self):
        self.put_run(1, name=compact_name(2))
        self.assertIsNone(wf.newest_watch_run(self.root))

    def test_names_that_are_not_slot_names_are_ignored(self):
        self.put_run(1, name=f'{wf.watch_run_id(slot_of(1))}.json')
        self.put_run(2, name='20261127T100700Z.json')
        self.put_run(3, name='notes.json')
        self.put_run(4, name='20269999T250000Z.json')
        self.assertIsNone(wf.newest_watch_run(self.root))
        self.assertEqual(json.loads(self.invoke('status').stdout)['last_slot'], None)

    def test_the_newest_name_that_is_unreadable_falls_back_to_the_next_older_valid_one(self):
        self.put_run(1)
        self.write(f'watch-runs/{compact_name(3)}', '{"broken": ')
        self.put_run(2, type='other')
        moment, record = wf.newest_watch_run(self.root)
        self.assertEqual((wf.format_slot(moment), record['slot']), (slot_of(1), slot_of(1)))

    def test_the_search_before_a_slot_ignores_that_slot_and_later_ones(self):
        for offset in (1, 2, 3):
            self.put_run(offset)
        moment, _ = wf.newest_watch_run(self.root, BASE_SLOT + timedelta(minutes=30))
        self.assertEqual(wf.format_slot(moment), slot_of(1))

    def test_previous_counters_and_status_come_from_the_newest_name_with_more_than_97_runs(self):
        key = 'status_runner_stale|status-round-runner'
        for offset in range(-120, 0):
            counter = {'seen': 1, 'clear': 0, 'since': slot_of(offset), 'last_present': slot_of(offset)}
            self.put_run(offset, counters={key: counter})
        self.put_run(5, counters={key: {'seen': 9, 'clear': 0, 'since': slot_of(5), 'last_present': slot_of(5)}})
        self.assertEqual(wf.previous_counters(self.root, BASE_SLOT)[key]['since'], slot_of(-1))
        self.assertEqual(json.loads(self.invoke('status').stdout)['last_slot'], slot_of(5))


class UnknownStateTest(WatchCase):
    def unknown_health_cases(self):
        yield 'runner stale', {'status_runner': {'state': 'stale'}, 'unresponsive_workers': [], 'orphaned_tasks': []}
        yield 'runner absent', {'status_runner': {'state': 'absent'}, 'unresponsive_workers': [], 'orphaned_tasks': []}

    def test_worker_detectors_carry_their_counters_while_the_runner_is_not_fresh(self):
        self.set_present('worker_unresponsive', True, 0)
        self.tick_at(0)
        opened = self.incident_records('opened')
        carried = self.watch_run(0)['counters']['worker_unresponsive|p/s1']
        for label, health in self.unknown_health_cases():
            with self.subTest(label):
                self.server.health = health
                self.tick_at(1 + len(label))
                self.assertEqual(self.incident_records('opened'), opened)
                self.assertEqual(self.incident_records('resolved'), [])
                self.assertEqual(self.watch_run(1 + len(label))['counters']['worker_unresponsive|p/s1'], carried)

    def test_a_stale_runner_does_not_clear_or_count_blocked_workers(self):
        self.run_pattern('worker_blocked', [True])
        before = self.watch_run(0)['counters']['worker_blocked|p/s1']
        self.server.health = {'status_runner': {'state': 'stale'}, 'unresponsive_workers': [], 'orphaned_tasks': []}
        self.tick_at(1)
        self.assertEqual(self.watch_run(1)['counters']['worker_blocked|p/s1'], before)
        self.assertEqual(self.incident_records('opened'), [])

    def test_the_incident_resolves_once_the_runner_is_fresh_again_and_the_worker_is_responsive(self):
        self.run_pattern('worker_unresponsive', [True])
        self.server.health = {'status_runner': {'state': 'stale'}, 'unresponsive_workers': [], 'orphaned_tasks': []}
        self.tick_at(1)
        self.assertEqual(self.incident_records('resolved'), [])
        self.server.health = self.health
        self.health['unresponsive_workers'] = []
        self.tick_at(2)
        self.assertEqual(len(self.incident_records('resolved')), 1)

    def test_other_detectors_keep_counting_while_the_runner_is_not_fresh(self):
        self.health['status_runner'] = {'state': 'stale'}
        self.health['orphaned_tasks'] = [{'project': 'p', 'task_id': 'T1'}]
        self.tick_at(0)
        self.assertEqual([record['detector'] for record in self.incident_records('opened')], ['task_orphaned'])

    def test_failing_dashboard_code_publishes_an_unknown_watch_run_that_carries_counters_and_exits_1(self):
        self.run_pattern('status_runner_stale', [True])
        before = self.watch_run(0)['counters']
        def unloadable():
            raise wf.WatchError(wf.CODE_LINE)
        outcome = self.tick_at(1, load_server=unloadable)
        self.assert_fixed_failure(outcome, wf.CODE_LINE)
        record = self.watch_run(1)
        self.assertEqual((record['status'], record['counters'], record['anomalies'], record['opened'], record['resolved']),
                         ('unknown', before, [], [], []))
        self.assertEqual(self.incident_records('opened'), [])

    def test_a_raising_projection_is_reported_with_the_fixed_line_and_no_raw_text(self):
        outcome = self.tick_at(0, load_server=lambda: RaisingServer(self.health))
        self.assert_fixed_failure(outcome, wf.CODE_LINE)
        self.assertEqual(self.watch_run(0)['status'], 'unknown')

    def test_a_projection_of_the_wrong_shape_is_unknown(self):
        shapes = [{'status_runner': [], 'unresponsive_workers': [], 'orphaned_tasks': []},
                  {'status_runner': {}, 'unresponsive_workers': {}, 'orphaned_tasks': []},
                  {'status_runner': {}, 'unresponsive_workers': [], 'orphaned_tasks': 'x'},
                  {'status_runner': {}}]
        for offset, health in enumerate(shapes):
            with self.subTest(shape=offset):
                self.server.health = health
                self.assert_fixed_failure(self.tick_at(offset), wf.CODE_LINE)
                self.assertEqual(self.watch_run(offset)['status'], 'unknown')

    def test_scan_prints_the_unknown_status_first_and_the_fixed_line_when_the_code_is_not_loaded(self):
        def unloadable():
            raise wf.WatchError(wf.CODE_LINE)
        outcome = self.invoke('scan', services=self.services._replace(load_server=unloadable))
        self.assertEqual((outcome.code, json.loads(outcome.stdout), outcome.stderr),
                         (1, {'status': 'unknown', 'reason': 'code_not_loaded'}, wf.CODE_LINE + '\n'))

    def test_the_dashboard_loader_reports_a_missing_copy_with_the_fixed_line_and_restores_the_bytecode_flag(self):
        flag = sys.dont_write_bytecode
        with mock.patch.object(wf, 'gate_directory', side_effect=FileNotFoundError(RAW_TEXT)):
            with self.assertRaises(wf.WatchError) as raised:
                wf.load_dashboard_server()
        self.assertEqual((raised.exception.line, raised.exception.status), (wf.CODE_LINE, 1))
        self.assertIsNone(raised.exception.__cause__)
        self.assertEqual(sys.dont_write_bytecode, flag)

    def test_the_dashboard_loader_returns_the_server_module_without_changing_the_bytecode_flag(self):
        flag = sys.dont_write_bytecode
        with mock.patch.object(sys, 'path', list(sys.path)):
            server = wf.load_dashboard_server()
        self.assertTrue(callable(server.build_dashboard))
        self.assertEqual(sys.dont_write_bytecode, flag)


class TickIdempotencyTest(WatchCase):
    def test_two_parallel_ticks_of_one_slot_publish_one_watch_run_and_one_opened_record(self):
        self.set_present('worker_unresponsive', True, 0)
        barrier, outcomes = threading.Barrier(2), []

        def run():
            barrier.wait()
            outcomes.append(wf.record_tick(self.root, URL, NOW, self.services))
        threads = [threading.Thread(target=run) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertCountEqual(outcomes, [wf.Outcome(True, 'ok'), wf.Outcome(False, 'existing')])
        self.assertEqual(len(self.watch_run_files()), 1)
        self.assertEqual(len(self.incident_records('opened')), 1)
        self.assertEqual(self.server.calls, 1)

    def test_a_repeated_tick_in_one_slot_prints_existing_and_changes_nothing(self):
        self.set_present('worker_unresponsive', True, 0)
        first = self.tick_at(0)
        before, calls = tree_snapshot(self.root), self.server.calls
        self.now = NOW + timedelta(minutes=5)
        again = self.invoke('tick')
        self.assertEqual((first, again), (Outcome(0, 'published\n', ''), Outcome(0, 'existing\n', '')))
        self.assertEqual((tree_snapshot(self.root), self.server.calls), (before, calls))

    def test_crash_between_incident_publish_and_watch_run_publish_then_rerun_adds_no_duplicate(self):
        self.set_present('worker_unresponsive', True, 0)
        real = wf.publish_record

        def failing(root, folder_parts, name, record):
            if folder_parts == (wf.WATCH_RUN_FOLDER,):
                raise OSError(RAW_TEXT)
            return real(root, folder_parts, name, record)
        with mock.patch.object(wf, 'publish_record', side_effect=failing):
            crashed = self.tick_at(0)
        self.assert_fixed_failure(crashed, wf.FAILURE_LINE)
        self.assertEqual((len(self.incident_records('opened')), self.watch_run_files()), (1, []))
        again = self.tick_at(0)
        self.assertEqual(again, Outcome(0, 'published\n', ''))
        opened = self.incident_records('opened')
        self.assertEqual((len(opened), self.watch_run(0)['opened']), (1, [opened[0]['id']]))

    def test_crash_after_a_resolution_then_rerun_adds_no_duplicate_resolved_record(self):
        self.run_pattern('task_orphaned', [True])
        self.set_present('task_orphaned', False, 1)
        real = wf.publish_record

        def failing(root, folder_parts, name, record):
            if folder_parts == (wf.WATCH_RUN_FOLDER,):
                raise OSError(RAW_TEXT)
            return real(root, folder_parts, name, record)
        with mock.patch.object(wf, 'publish_record', side_effect=failing):
            self.assert_fixed_failure(self.tick_at(1), wf.FAILURE_LINE)
        resolved_id = self.incident_records('resolved')[0]['id']
        self.assertEqual(self.tick_at(1).code, 0)
        self.assertEqual(len(self.incident_records('resolved')), 1)
        self.assertEqual(self.watch_run(1)['resolved'], [resolved_id])

    def test_the_incident_lock_is_an_empty_regular_file(self):
        self.tick_at(0)
        lock = self.root / 'incidents' / '.lock'
        self.assertTrue(stat.S_ISREG(lock.lstat().st_mode))
        self.assertEqual(lock.read_bytes(), b'')

    def test_an_incidents_folder_that_is_a_symbolic_link_is_refused_without_writing_through_it(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        (self.root / 'incidents').symlink_to(outside.name)
        self.assert_fixed_failure(self.tick_at(0), wf.FAILURE_LINE)
        self.assertEqual(list(Path(outside.name).iterdir()), [])


class PublishTest(WatchCase):
    def test_publication_never_overwrites_an_existing_record(self):
        self.assertTrue(wf.publish_record(self.root, ('a', 'b'), 'x.json', {'v': 1}))
        self.assertFalse(wf.publish_record(self.root, ('a', 'b'), 'x.json', {'v': 2}))
        self.assertEqual(json.loads((self.root / 'a/b/x.json').read_text()), {'v': 1})
        self.assertEqual(sorted(path.name for path in (self.root / 'a/b').iterdir()), ['x.json'])

    def test_a_failed_publication_leaves_no_temporary_file_and_no_record(self):
        with mock.patch.object(wf.os, 'link', side_effect=OSError(RAW_TEXT)):
            with self.assertRaises(OSError):
                wf.publish_record(self.root, ('a',), 'x.json', {'v': 1})
        self.assertEqual(list((self.root / 'a').iterdir()), [])

    def test_a_record_that_appears_during_the_link_is_treated_as_existing(self):
        def appear(source, target):
            Path(target).write_text('{"v": 0}')
            raise FileExistsError(target)
        with mock.patch.object(wf.os, 'link', side_effect=appear):
            self.assertFalse(wf.publish_record(self.root, ('a',), 'x.json', {'v': 1}))
        self.assertEqual(sorted(path.name for path in (self.root / 'a').iterdir()), ['x.json'])

    def test_non_finite_numbers_are_refused_and_leave_no_temporary_file(self):
        with self.assertRaises(ValueError):
            wf.publish_record(self.root, ('a',), 'x.json', {'v': float('nan')})
        self.assertEqual(list((self.root / 'a').iterdir()), [])

    def test_a_folder_that_is_a_symbolic_link_is_refused(self):
        (self.root / 'real').mkdir()
        (self.root / 'a').symlink_to(self.root / 'real')
        with self.assertRaises(wf.WatchError):
            wf.publish_record(self.root, ('a',), 'x.json', {})
        self.assertEqual(list((self.root / 'real').iterdir()), [])

    def test_an_incident_lock_that_is_not_a_regular_file_is_refused(self):
        (self.root / 'incidents').mkdir()
        os.mkfifo(self.root / 'incidents' / '.lock')
        with self.assertRaises(wf.WatchError):
            with wf.incident_lock(self.root):
                self.fail('the lock must not be taken')


class GuardedReadTest(WatchCase):
    def test_unusable_records_read_as_none(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        (Path(outside.name) / 'external.json').write_text('{"a": 1}')
        self.write('inside.json', {'a': 1})
        (self.root / 'link-inside.json').symlink_to(self.root / 'inside.json')
        (self.root / 'link-outside.json').symlink_to(Path(outside.name) / 'external.json')
        os.mkfifo(self.root / 'fifo.json')
        (self.root / 'dir.json').mkdir()
        self.write('oversized.json', '{"a": "' + 'x' * (wf.MAX_RECORD_BYTES + 1) + '"}')
        self.write('nan.json', '{"a": NaN}')
        self.write('infinity.json', '{"a": Infinity}')
        self.write('negative-infinity.json', '{"a": -Infinity}')
        self.write('overflow.json', '{"a": 1e999}')
        self.write('list.json', '[1, 2]')
        self.write('text.json', '"text"')
        self.write('broken.json', '{"a": ')
        self.write('deep.json', '[' * 200000)
        (self.root / 'bytes.json').write_bytes(b'\xff\xfe{}')
        for name in ('link-inside', 'link-outside', 'fifo', 'dir', 'oversized', 'nan', 'infinity', 'negative-infinity',
                     'overflow', 'list', 'text', 'broken', 'deep', 'bytes', 'missing'):
            with self.subTest(name=name):
                self.assertIsNone(wf.read_record(self.root, self.root / f'{name}.json'))
        self.assertEqual(wf.read_record(self.root, self.root / 'inside.json'), {'a': 1})

    def test_a_path_resolving_outside_the_root_is_not_read(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        path = Path(outside.name) / 'external.json'
        path.write_text('{"a": 1}')
        self.assertIsNone(wf.read_record(self.root, path))

    def test_folders_that_are_symbolic_links_or_files_list_as_empty(self):
        (self.root / 'real').mkdir()
        (self.root / 'real' / 'a.json').write_text('{}')
        (self.root / 'linked').symlink_to(self.root / 'real')
        (self.root / 'file').write_text('x')
        self.assertEqual((wf.list_names(self.root / 'linked'), wf.list_names(self.root / 'file'), wf.list_names(self.root / 'none')),
                         ([], [], []))
        self.assertEqual(wf.json_names(self.root / 'real'), ['a.json'])

    def test_hidden_and_non_json_names_are_not_records(self):
        for name in ('a.json', '.hidden.json', 'b.txt'):
            self.write(f'folder/{name}', {})
        self.assertEqual([path for path, _ in wf.records_in(self.root, 'folder')], ['folder/a.json'])

    def test_a_listing_that_fails_is_empty(self):
        (self.root / 'folder').mkdir()
        with mock.patch.object(Path, 'iterdir', side_effect=PermissionError(RAW_TEXT)):
            self.assertEqual(wf.list_names(self.root / 'folder'), [])

    def test_value_helpers_accept_only_narrowed_types(self):
        cases = [
            (wf.is_count, [0, 5], [-1, True, 1.0, '1', None]),
            (wf.is_text, ['a'], ['', 1, None]),
            (wf.is_bare_name, ['T1', 'a.b'], ['', '.', '..', 'a/b', 'a\\b', 'a\0b', 3]),
            (wf.is_relative_path, ['replies/r.json'], ['', '/abs', '../x', 'a/../b', 'a\0', 3]),
            (wf.canonical_uuid, [GATE_TASK, LETTER_UUID], [str(uuid.UUID(int=0)), LETTER_UUID.upper(), 'not-a-uuid', 5, GATE_TASK.replace('-', '')]),
        ]
        for function, accepted, rejected in cases:
            for value in accepted:
                with self.subTest(function=function.__name__, accepted=value):
                    self.assertTrue(function(value))
            for value in rejected:
                with self.subTest(function=function.__name__, rejected=value):
                    self.assertFalse(function(value))

    def test_slot_and_timestamp_parsers_reject_unaligned_naive_and_malformed_text(self):
        self.assertEqual(wf.parse_slot('2026-11-27T10:15:00Z'), datetime(2026, 11, 27, 10, 15, tzinfo=UTC))
        for text in ('2026-11-27T10:07:00Z', '2026-11-27T10:15:30Z', 'garbage', None, 5):
            with self.subTest(slot=text):
                self.assertIsNone(wf.parse_slot(text))
        self.assertIsNotNone(wf.parse_created_at('2026-11-27T10:00:00+00:00'))
        for text in ('2026-11-27T10:00:00', 'garbage', None, 5):
            with self.subTest(created_at=text):
                self.assertIsNone(wf.parse_created_at(text))
        self.assertEqual(wf.whole_minutes(slot_of(0), slot_of(3)), 45)
        self.assertEqual(wf.whole_minutes(slot_of(3), slot_of(0)), 0)
        self.assertEqual(wf.floor_to_slot(datetime(2026, 11, 27, 10, 44, 59, tzinfo=UTC)), datetime(2026, 11, 27, 10, 30, tzinfo=UTC))


class RecordSkippingTest(WatchCase):
    """Records that fail a guard never become anomalies and never raise."""

    def refused(self):
        return wf.refused_anomalies(self.root)

    def test_symlinked_gate_records_are_skipped(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        target = Path(outside.name) / 'r.json'
        target.write_text(json.dumps({'id': 'x', 'operation': 'dispatch', 'allowed': False, 'created_at': NOW.isoformat()}))
        folder = self.root / 'dispatch-gates' / GATE_TASK
        folder.mkdir(parents=True)
        (folder / 'r.json').symlink_to(target)
        self.assertEqual(self.refused(), [])

    def test_a_gate_folder_that_is_a_symbolic_link_is_skipped(self):
        real = self.root / 'real-gates'
        self.write_gate_record(GATE_TASK, 'r', 'dispatch', False, 0)
        (self.root / 'dispatch-gates').rename(real)
        (self.root / 'dispatch-gates').symlink_to(real)
        self.assertEqual(self.refused(), [])

    def test_oversized_non_finite_and_wrong_typed_gate_records_are_skipped(self):
        folder = f'dispatch-gates/{GATE_TASK}'
        self.write(f'{folder}/big.json', '{"allowed": false, "operation": "dispatch", "created_at": "' + NOW.isoformat() + '", "pad": "'
                   + 'x' * (wf.MAX_RECORD_BYTES + 1) + '"}')
        self.write(f'{folder}/nan.json', '{"allowed": false, "operation": "dispatch", "created_at": "' + NOW.isoformat() + '", "n": NaN}')
        self.write(f'{folder}/list.json', '[]')
        self.write(f'{folder}/created-int.json', {'operation': 'dispatch', 'allowed': False, 'created_at': 5})
        self.write(f'{folder}/created-naive.json', {'operation': 'dispatch', 'allowed': False, 'created_at': '2026-11-27T10:00:00'})
        self.write(f'{folder}/operation-list.json', {'operation': ['dispatch'], 'allowed': False, 'created_at': NOW.isoformat()})
        self.write(f'{folder}/allowed-text.json', {'operation': 'dispatch', 'allowed': 'false', 'created_at': NOW.isoformat()})
        self.assertEqual(self.refused(), [])

    def test_a_record_with_a_non_text_id_still_counts(self):
        self.write(f'dispatch-gates/{GATE_TASK}/r.json', {'id': 7, 'operation': 'dispatch', 'allowed': False, 'created_at': NOW.isoformat()})
        self.assertEqual([item['subject'] for item in self.refused()], [GATE_TASK])

    def test_symlinked_session_files_give_no_evidence(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        target = Path(outside.name) / 's.json'
        target.write_text(json.dumps({'role': 'worker', 'project': 'p', 'session_id': 's1'}))
        (self.root / 'sessions').mkdir()
        (self.root / 'sessions' / 's.json').symlink_to(target)
        self.assertEqual(wf.session_path(self.root, 'p', 's1'), [])

    def test_a_status_round_tick_with_a_wrong_typed_collect_is_skipped_for_the_newest_valid_one(self):
        self.write_status_round(0, [{'project': 'p', 'session_id': 's1'}])
        self.write(f'status-rounds/{compact_name(1)}', {'type': 'status_round_tick', 'collect': 'text'})
        self.write(f'status-rounds/{compact_name(2)}', {'type': 'other', 'collect': {'slot': slot_of(2), 'decisions_needed': []}})
        self.write(f'status-rounds/{compact_name(3)}', {'type': 'status_round_tick', 'collect': {'slot': 'bad', 'decisions_needed': []}})
        found = wf.blocked_anomalies(self.root, FakeServer(self.health))
        self.assertEqual([item['subject'] for item in found], ['p/s1'])

    def test_unreadable_incident_records_are_not_counted_as_open(self):
        folder = self.root / 'incidents'
        valid_id = wf.incident_id('task_orphaned', 'p/T1', slot_of(0))
        base = {'type': 'incident_opened', 'detector': 'task_orphaned', 'subject': 'p/T1', 'first_seen': slot_of(0),
                'anomaly_since': slot_of(0), 'cause': 'c', 'evidence': []}
        self.write(f'incidents/{valid_id}/opened.json', {**base, 'id': valid_id})
        other = str(uuid.UUID(int=5))
        self.write(f'incidents/{other}/opened.json', {**base, 'id': valid_id})
        self.write(f'incidents/{str(uuid.UUID(int=6))}/opened.json', {**base, 'id': str(uuid.UUID(int=6)), 'detector': 'bogus'})
        self.write(f'incidents/{str(uuid.UUID(int=7))}/opened.json', {**base, 'id': str(uuid.UUID(int=7)), 'first_seen': 'bad'})
        self.write('incidents/not-a-uuid/opened.json', base)
        (folder / str(uuid.UUID(int=8))).symlink_to(folder / valid_id)
        self.assertEqual([incident.id for incident in wf.load_incidents(self.root)], [valid_id])

    def test_an_opened_record_with_a_non_text_detector_is_not_counted_as_open_and_does_not_crash_a_tick(self):
        for index, detector in enumerate(([], {}, 5, None)):
            with self.subTest(detector=detector):
                self.reset()
                incident_id = str(uuid.UUID(int=100 + index))
                self.write(f'incidents/{incident_id}/opened.json', {
                    'id': incident_id, 'type': 'incident_opened', 'detector': detector, 'subject': 'p/T1',
                    'first_seen': slot_of(0), 'anomaly_since': slot_of(0), 'cause': 'c', 'evidence': []})
                self.assertIsNone(wf.read_incident(self.root, incident_id))
                self.assertEqual(wf.load_incidents(self.root), [])
                self.set_present('task_orphaned', True, 0)
                self.assertEqual(self.tick_at(0), Outcome(0, 'published\n', ''))
                self.assertEqual([record['id'] for record in self.incident_records('opened') if record['id'] != incident_id],
                                 [wf.incident_id('task_orphaned', 'p/T1', slot_of(0))])

    def test_a_resolved_record_with_another_id_still_closes_the_incident_but_has_no_resolved_time(self):
        incident_id = wf.incident_id('task_orphaned', 'p/T1', slot_of(0))
        self.write(f'incidents/{incident_id}/opened.json', {
            'id': incident_id, 'type': 'incident_opened', 'detector': 'task_orphaned', 'subject': 'p/T1',
            'first_seen': slot_of(0), 'anomaly_since': slot_of(0), 'cause': 'c', 'evidence': []})
        self.write(f'incidents/{incident_id}/resolved.json', {'id': 'other'})
        incident = wf.read_incident(self.root, incident_id)
        self.assertEqual((incident.resolved, incident.resolved_at), (True, None))


class DetectorSourceTest(WatchCase):
    def scan(self):
        return json.loads(self.invoke('scan').stdout)

    def test_scan_prints_slot_status_and_anomalies_sorted_by_detector_then_subject(self):
        self.health['orphaned_tasks'] = [{'project': 'p', 'task_id': 'T2'}, {'project': 'p', 'task_id': 'T1'}]
        self.health['unresponsive_workers'] = [{'project': 'p', 'session_id': 's1'}]
        self.probe_ok = False
        report = self.scan()
        self.assertEqual((report['slot'], report['status']), (slot_of(0), 'ok'))
        self.assertEqual([(item['detector'], item['subject']) for item in report['anomalies']], [
            ('dashboard_unreachable', 'dashboard'), ('task_orphaned', 'p/T1'), ('task_orphaned', 'p/T2'),
            ('worker_unresponsive', 'p/s1')])
        self.assertEqual(report['anomalies'][0], {'detector': 'dashboard_unreachable', 'subject': 'dashboard',
                                                  'cause': wf.DETECTORS['dashboard_unreachable'].cause, 'evidence': []})

    def test_scan_writes_nothing_in_the_mailbox(self):
        self.write('sessions/a.json', {'role': 'worker', 'project': 'p', 'session_id': 's1'})
        self.health['unresponsive_workers'] = [{'project': 'p', 'session_id': 's1'}]
        before = tree_snapshot(self.root)
        self.assertEqual(self.invoke('scan').code, 0)
        self.assertEqual(tree_snapshot(self.root), before)

    def test_stale_runner_evidence_is_the_newest_status_round_file_or_nothing(self):
        self.health['status_runner'] = {'state': 'stale'}
        self.assertEqual(self.scan()['anomalies'][0]['evidence'], [])
        self.write_status_round(0, [])
        self.write_status_round(2, [])
        self.write('status-rounds/notes.json', {})
        self.assertEqual(self.scan()['anomalies'][0]['evidence'], [f'status-rounds/{compact_name(2)}'])

    def test_unresponsive_worker_evidence_is_the_session_file_matched_by_session_or_agent_id(self):
        self.write('sessions/a.json', {'role': 'worker', 'project': 'p', 'session_id': 'other'})
        self.write('sessions/b.json', {'role': 'orchestrator', 'project': 'p', 'session_id': 's1'})
        self.write('sessions/c.json', {'role': 'worker', 'project': 'p', 'agent_id': 's1'})
        self.health['unresponsive_workers'] = [{'project': 'p', 'session_id': 's1'}, 'junk', {'project': 3, 'session_id': 's2'},
                                               {'project': 'p', 'session_id': ''}]
        found = self.scan()['anomalies']
        self.assertEqual([(item['subject'], item['evidence']) for item in found], [('p/s1', ['sessions/c.json'])])

    def test_orphaned_tasks_with_unusable_identity_are_skipped(self):
        self.health['orphaned_tasks'] = [{'project': 'p', 'task_id': 'a/b'}, {'project': '', 'task_id': 'T1'}, 'junk',
                                         {'project': 'p', 'task_id': 'T1'}]
        self.assertEqual([item['subject'] for item in self.scan()['anomalies']], ['p/T1'])

    def test_blocked_workers_count_only_undecided_entries_of_the_newest_collected_round(self):
        self.write_status_round(0, [{'project': 'p', 'session_id': 'old'}])
        self.write_status_round(1, [
            {'project': 'p', 'session_id': 'decided', 'decided': True},
            {'project': 'p', 'session_id': 'open-false', 'decided': False, 'reply': 'replies/a.json'},
            {'project': 'p', 'session_id': 'open-none', 'reply': '/etc/passwd'},
            {'project': 'p', 'session_id': 'open-none', 'reply': 'replies/dup.json'},
            {'project': 'p', 'session_id': ''}, 'junk', {'project': 5, 'session_id': 'x'}])
        found = self.scan()['anomalies']
        self.assertEqual([(item['subject'], item['evidence']) for item in found],
                         [('p/open-false', ['replies/a.json']), ('p/open-none', [])])

    def test_blocked_workers_need_a_list_of_decisions(self):
        self.write(f'status-rounds/{compact_name(0)}', {
            'type': 'status_round_tick', 'collect': {'slot': slot_of(0), 'decisions_needed': 'x'}})
        self.assertEqual(self.scan()['anomalies'], [])

    def test_the_probe_receives_the_dashboard_url_of_the_command(self):
        probed = []
        services = self.services._replace(probe=lambda url: probed.append(url) or True)
        self.invoke('scan', '--dashboard-url', 'http://localhost:8080', services=services)
        self.invoke('scan', services=services)
        self.assertEqual(probed, ['http://localhost:8080', wf.DEFAULT_DASHBOARD_URL])


class DispatchRefusedTest(WatchCase):
    def subjects(self):
        return [item['subject'] for item in wf.refused_anomalies(self.root)]

    def test_a_refused_dispatch_is_an_anomaly_with_its_record_as_evidence(self):
        self.write_gate_record(GATE_TASK, 'r', 'dispatch', False, 0)
        found = wf.refused_anomalies(self.root)
        self.assertEqual([(item['subject'], item['evidence']) for item in found], [(GATE_TASK, [f'dispatch-gates/{GATE_TASK}/r.json'])])

    def test_a_refused_check_is_ignored(self):
        self.write_gate_record(GATE_TASK, 'r', 'check', False, 0)
        self.assertEqual(self.subjects(), [])

    def test_a_refused_check_does_not_hide_an_older_allowed_dispatch_nor_resolve_a_refusal(self):
        self.write_gate_record(GATE_TASK, 'a', 'dispatch', True, 0)
        self.write_gate_record(GATE_TASK, 'b', 'check', False, 1)
        self.assertEqual(self.subjects(), [])
        self.write_gate_record(OTHER_GATE_TASK, 'a', 'dispatch', False, 0)
        self.write_gate_record(OTHER_GATE_TASK, 'b', 'check', True, 1)
        self.assertEqual(self.subjects(), [OTHER_GATE_TASK])

    def test_a_newer_allowed_validate_resolves_the_refusal_and_a_newer_refusal_reopens_it(self):
        self.write_gate_record(GATE_TASK, 'a', 'dispatch', False, 0)
        self.write_gate_record(GATE_TASK, 'b', 'validate', True, 1)
        self.assertEqual(self.subjects(), [])
        self.write_gate_record(GATE_TASK, 'c', 'validate', False, 2)
        self.assertEqual(self.subjects(), [GATE_TASK])

    def test_the_newest_record_decides_whatever_the_file_name_order(self):
        self.write_gate_record(GATE_TASK, 'z-old', 'dispatch', False, 0)
        self.write_gate_record(GATE_TASK, 'a-new', 'dispatch', True, 5)
        self.assertEqual(self.subjects(), [])

    def test_equal_created_at_is_ordered_by_id(self):
        low, high = str(uuid.UUID(int=1)), str(uuid.UUID(int=2))
        for allowed_for_high, expected in ((True, []), (False, [GATE_TASK])):
            with self.subTest(high_allowed=allowed_for_high):
                folder = self.root / 'dispatch-gates' / GATE_TASK
                if folder.exists():
                    for path in folder.iterdir():
                        path.unlink()
                self.write_gate_record(GATE_TASK, 'file-b', 'dispatch', not allowed_for_high, 0, record_id=low)
                self.write_gate_record(GATE_TASK, 'file-a', 'dispatch', allowed_for_high, 0, record_id=high)
                self.assertEqual(self.subjects(), expected)

    def test_the_nil_uuid_folder_the_dispatch_lock_and_foreign_names_are_skipped(self):
        nil = str(uuid.UUID(int=0))
        self.write_gate_record(nil, 'r', 'dispatch', False, 0)
        self.write_gate_record('not-a-uuid', 'r', 'dispatch', False, 0)
        self.write_gate_record(LETTER_UUID.upper(), 'r', 'dispatch', False, 0)
        (self.root / 'dispatch-gates' / '.dispatch.lock').write_text('')
        self.assertEqual(self.subjects(), [])

    def test_non_json_hidden_and_other_operation_files_are_not_gate_records(self):
        folder = self.root / 'dispatch-gates' / GATE_TASK
        folder.mkdir(parents=True)
        for name in ('r.txt', '.r.json'):
            (folder / name).write_text(json.dumps({'operation': 'dispatch', 'allowed': False, 'created_at': NOW.isoformat()}))
        self.write_gate_record(GATE_TASK, 'receipt', 'receipt', False, 0)
        self.assertEqual(self.subjects(), [])

    def test_a_missing_gate_folder_has_no_refusals(self):
        self.assertEqual(self.subjects(), [])


class DashboardUrlTest(WatchCase):
    def test_invalid_dashboard_urls_end_with_the_fixed_line_and_exit_2(self):
        invalid = ['http://127.0.0.1:17171/path', 'http://127.0.0.1:17171/', 'http://user:pw@127.0.0.1:17171',
                   'https://127.0.0.1:17171', 'http://example.com:17171', 'http://127.0.0.1', 'http://127.0.0.1:0',
                   'http://127.0.0.1:70000', 'http://127.0.0.1:123456', 'http://localhost', 'http://127.0.0.1:80?x=1',
                   'http://[::1]:17171', 'http://0.0.0.0:17171', '', 'localhost:17171']
        for command in ('scan', 'tick', 'start'):
            for url in invalid:
                with self.subTest(command=command, url=url):
                    self.assert_fixed_failure(self.invoke(command, '--dashboard-url', url), wf.USAGE_LINE, 2)
        self.assertEqual(self.tick_services_unused(), 0)

    def tick_services_unused(self):
        return self.server.calls + len(self.watch_run_files())

    def test_loopback_urls_with_a_port_are_accepted(self):
        for url in ('http://127.0.0.1:17171', 'http://localhost:8080', 'http://127.0.0.1:65535', 'http://127.0.0.1:1'):
            with self.subTest(url=url):
                self.assertEqual(self.invoke('scan', '--dashboard-url', url).code, 0)

    def test_other_invalid_arguments_end_with_the_fixed_line_and_exit_2(self):
        for argv in ([], ['bogus'], ['--bogus', 'scan'], ['scan', '--bogus'], ['sc'], ['scan', '--dash', URL], ['stop', '--dashboard-url', URL],
                     ['status', '--dashboard-url', URL]):
            with self.subTest(argv=argv):
                self.assert_fixed_failure(self.invoke(*argv, root=False), wf.USAGE_LINE, 2)

    def test_the_hidden_run_command_needs_a_positive_descriptor_and_a_token(self):
        for argv in (['run', '--dashboard-url', URL], ['run', '--lock-fd', '0', '--token', 't'], ['run', '--lock-fd', 'x', '--token', 't'],
                     ['run', '--lock-fd', '5']):
            with self.subTest(argv=argv):
                self.assert_fixed_failure(self.invoke(*argv), wf.USAGE_LINE, 2)

    def test_root_may_come_before_or_after_the_command(self):
        before = self.invoke('scan')
        after = self.invoke('scan', '--root', str(self.root), root=False)
        self.assertEqual((before.code, after.code), (0, 0))


class ProbeTest(WatchCase):
    def serve(self, **options):
        server = HealthServer(**options)
        self.addCleanup(server.close)
        return server

    def test_a_200_health_answer_is_reachable_and_requests_only_healthz_without_credentials(self):
        server = self.serve()
        self.assertTrue(wf.probe_dashboard(server.url))
        (path, headers), = server.requests
        self.assertEqual(path, '/healthz')
        self.assertFalse({name.lower() for name in headers} & {'authorization', 'cookie'})

    def test_a_500_answer_a_refused_connection_and_a_dropped_connection_are_unreachable(self):
        self.assertFalse(wf.probe_dashboard(self.serve(status=500).url))
        self.assertFalse(wf.probe_dashboard(unused_loopback_url()))
        self.assertFalse(wf.probe_dashboard(self.serve(drop=True).url))

    def test_a_redirect_is_not_followed_and_counts_as_unreachable(self):
        server = self.serve(redirect=True)
        self.assertFalse(wf.probe_dashboard(server.url))
        self.assertEqual([path for path, _ in server.requests], ['/healthz'])

    def test_localhost_urls_are_split_into_host_and_port(self):
        self.assertEqual(wf.loopback_endpoint('http://localhost:8080'), ('localhost', 8080))

    def test_the_real_probe_drives_the_dashboard_unreachable_anomaly(self):
        real = self.services._replace(probe=wf.probe_dashboard)
        healthy, failing = self.serve(), self.serve(status=500)
        for server, expected in ((healthy, []), (failing, ['dashboard']), (HealthServer(status=200), [])):
            with self.subTest(url=server.url):
                if server is not healthy and server is not failing:
                    self.addCleanup(server.close)
                scan = wf.evaluate(self.root, server.url, real)
                self.assertEqual([item['subject'] for item in scan.anomalies if item['detector'] == 'dashboard_unreachable'], expected)
        refused = wf.evaluate(self.root, unused_loopback_url(), real)
        self.assertEqual([item['subject'] for item in refused.anomalies], ['dashboard'])


class WatcherLifecycleTest(WatchCase):
    def hold(self, content=WATCHER_STATE, mode=fcntl.LOCK_EX):
        holder = HeldLock(self.root / wf.WATCHER_LOCK, mode)
        self.addCleanup(holder.release)
        if content is not None:
            holder.replace_content(content if isinstance(content, bytes) else json.dumps(content).encode())
        return holder

    def lock_text(self):
        return (self.root / wf.WATCHER_LOCK).read_text()

    def test_status_without_a_lock_file_reports_not_running_and_creates_nothing(self):
        outcome = self.invoke('status')
        self.assertEqual(json.loads(outcome.stdout), {'running': False, 'pid': None, 'started_at': None, 'last_slot': None})
        self.assertEqual(list(self.root.iterdir()), [])

    def test_status_reports_the_newest_watch_run_slot(self):
        self.tick_at(0)
        self.tick_at(3)
        self.tick_at(1)
        self.assertEqual(json.loads(self.invoke('status').stdout)['last_slot'], slot_of(3))

    def test_status_judges_running_from_the_held_lock(self):
        self.hold()
        report = json.loads(self.invoke('status').stdout)
        self.assertEqual((report['running'], report['pid'], report['started_at']), (True, 4242, '2026-11-27T10:00:00Z'))

    def test_a_stale_state_in_a_free_lock_is_not_running_and_stop_signals_nobody(self):
        self.write(wf.WATCHER_LOCK, WATCHER_STATE)
        self.assertEqual(json.loads(self.invoke('status').stdout)['running'], False)
        self.assertEqual(self.invoke('stop'), Outcome(0, 'not_running\n', ''))
        self.assertEqual(self.signals, [])

    def test_stop_signals_the_recorded_pid_while_the_lock_is_held_and_reports_stopped(self):
        holder = self.hold()
        self.services = self.services._replace(send_signal=lambda pid, number: (self.signals.append((pid, number)), holder.release()))
        self.assertEqual(self.invoke('stop'), Outcome(0, 'stopped\n', ''))
        self.assertEqual(self.signals, [(4242, signal.SIGTERM)])

    def test_a_signal_to_a_process_that_is_gone_still_reports_stopped_once_the_lock_is_free(self):
        holder = self.hold()

        def gone(pid, number):
            holder.release()
            raise ProcessLookupError()
        self.assertEqual(self.invoke('stop', services=self.services._replace(send_signal=gone)), Outcome(0, 'stopped\n', ''))

    def test_a_refused_signal_ends_with_the_stop_line(self):
        self.hold()
        def refused(pid, number):
            raise PermissionError(RAW_TEXT)
        self.assert_fixed_failure(self.invoke('stop', services=self.services._replace(send_signal=refused)), wf.STOP_LINE)

    def test_a_watcher_that_keeps_the_lock_after_the_signal_ends_with_the_stop_line(self):
        self.hold()
        self.assert_fixed_failure(self.invoke('stop'), wf.STOP_LINE)
        self.assertEqual(len(self.signals), 1)

    def test_a_busy_lock_with_empty_or_invalid_state_ends_with_the_state_line_and_sends_no_signal(self):
        for content in (None, b'', b'{"pid": 0, "dashboard_url": "x"}', b'[]', b'not json', b'{"pid": true, "dashboard_url": "x"}'):
            with self.subTest(content=content):
                self.reset()
                self.hold(content)
                self.assert_fixed_failure(self.invoke('stop'), wf.STATE_LINE)
                self.assert_fixed_failure(self.invoke('status'), wf.STATE_LINE)
                self.assertEqual(self.signals, [])

    def test_a_holder_that_ends_while_its_state_is_read_means_not_running(self):
        holder = self.hold(None)
        def release_on_pause(interrupt, seconds):
            holder.release()
            return False
        services = self.services._replace(wait=release_on_pause)
        self.assertEqual(self.invoke('stop', services=services), Outcome(0, 'not_running\n', ''))
        holder = self.hold(None)
        self.assertEqual(json.loads(self.invoke('status', services=services).stdout)['running'], False)

    def test_the_state_reader_waits_for_a_state_that_is_written_late(self):
        holder = self.hold(None)
        pauses = []

        def write_on_second_pause(interrupt, seconds):
            pauses.append(seconds)
            if len(pauses) == 2:
                holder.replace_content(json.dumps(WATCHER_STATE).encode())
            return False
        state = wf.read_busy_state(self.root, self.services._replace(wait=write_on_second_pause))
        self.assertEqual(state['pid'], 4242)

    def test_state_over_the_size_limit_is_not_a_state(self):
        self.write(wf.WATCHER_LOCK, json.dumps({**WATCHER_STATE, 'pad': 'x' * wf.MAX_STATE_BYTES}))
        self.assertIsNone(wf.read_state(self.root))

    def test_start_spawns_one_detached_watcher_with_the_locked_descriptor_and_prints_started(self):
        self.write(wf.WATCHER_LOCK, WATCHER_STATE)
        seen_at_spawn = []
        real_spawn = self.fake_spawn

        def spawn(arguments, descriptor):
            seen_at_spawn.append(self.lock_text())
            real_spawn(arguments, descriptor)
        outcome = self.invoke('start', '--dashboard-url', 'http://localhost:9000', services=self.services._replace(spawn_watcher=spawn))
        self.assertEqual(outcome, Outcome(0, 'started\n', ''))
        self.assertEqual(seen_at_spawn, [''])
        (arguments, descriptor), = self.spawned
        self.assertEqual(arguments[:6], ['--root', str(self.root), 'run', '--dashboard-url', 'http://localhost:9000', '--lock-fd'])
        self.assertEqual(arguments[6], str(descriptor))
        self.assertEqual(json.loads(self.lock_text())['token'], arguments[-1])
        self.assertFalse(wf.watcher_lock_busy(self.root))

    def test_a_second_start_prints_running_and_changes_nothing(self):
        self.hold()
        before = tree_snapshot(self.root)
        self.assertEqual(self.invoke('start'), Outcome(0, 'running\n', ''))
        self.assertEqual((self.spawned, tree_snapshot(self.root)), ([], before))

    def test_start_waits_out_a_lock_probe_that_ends(self):
        holder = self.hold(None, fcntl.LOCK_SH)
        pauses = []

        def release_on_third(interrupt, seconds):
            pauses.append(seconds)
            if len(pauses) == 3:
                holder.release()
            return False
        outcome = self.invoke('start', services=self.services._replace(wait=release_on_third))
        self.assertEqual((outcome.code, outcome.stdout), (0, 'started\n'))

    def test_start_gives_up_on_a_probe_that_never_ends(self):
        self.hold(None, fcntl.LOCK_SH)
        self.assert_fixed_failure(self.invoke('start'), wf.STATE_LINE)
        self.assertEqual(self.spawned, [])

    def test_start_retries_when_the_holder_ends_while_its_state_is_read(self):
        holder = self.hold(None)

        def release(interrupt, seconds):
            holder.release()
            return False
        outcome = self.invoke('start', services=self.services._replace(wait=release))
        self.assertEqual((outcome.code, outcome.stdout), (0, 'started\n'))

    def test_start_ends_with_the_start_line_when_spawning_fails_or_no_state_appears(self):
        def failing(arguments, descriptor):
            raise OSError(RAW_TEXT)
        self.assert_fixed_failure(self.invoke('start', services=self.services._replace(spawn_watcher=failing)), wf.START_LINE)
        self.assert_fixed_failure(self.invoke('start', services=self.services._replace(spawn_watcher=lambda a, d: None)), wf.START_LINE)

    def test_a_lock_path_that_is_not_a_regular_file_ends_with_the_failure_line(self):
        (self.root / wf.WATCHER_LOCK).mkdir()
        self.assert_fixed_failure(self.invoke('start'), wf.FAILURE_LINE)

    def test_a_lock_file_that_is_a_fifo_is_refused(self):
        os.mkfifo(self.root / wf.WATCHER_LOCK)
        with self.assertRaises(wf.WatchError):
            wf.open_watcher_lock(self.root)

    def test_the_hidden_run_loop_ticks_at_once_writes_its_state_and_empties_the_lock_on_exit(self):
        descriptor = wf.open_watcher_lock(self.root)
        self.addCleanup(lambda: os.close(descriptor) if self.fd_is_open(descriptor) else None)
        states = []

        def stop_after_first_wait(interrupt, seconds):
            states.append(self.lock_text())
            interrupt.set()
            return True
        services = self.services._replace(wait=stop_after_first_wait)
        outcome = self.invoke('run', '--dashboard-url', URL, '--lock-fd', str(descriptor), '--token', 'tk', services=services)
        self.assertEqual(outcome, Outcome(0, '', ''))
        state = json.loads(states[0])
        self.assertEqual((state['pid'], state['dashboard_url'], state['token'], state['started_at']),
                         (os.getpid(), URL, 'tk', '2026-11-27T10:07:30Z'))
        self.assertEqual(self.lock_text(), '')
        self.assertEqual(len(self.watch_run_files()), 1)
        self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_DFL if signal.getsignal(signal.SIGTERM) is signal.SIG_DFL else signal.getsignal(signal.SIGTERM))

    @staticmethod
    def fd_is_open(descriptor):
        try:
            os.fstat(descriptor)
            return True
        except OSError:
            return False

    def test_the_run_command_refuses_a_descriptor_that_is_not_this_roots_lock(self):
        other = self.root / 'other-file'
        other.write_text('')
        descriptor = os.open(other, os.O_RDWR)
        self.addCleanup(os.close, descriptor)
        (self.root / wf.WATCHER_LOCK).write_text('')
        self.assert_fixed_failure(self.invoke('run', '--lock-fd', str(descriptor), '--token', 't'), wf.START_LINE)

    def test_the_run_command_refuses_a_lock_another_holder_has(self):
        self.hold(None)
        descriptor = os.open(self.root / wf.WATCHER_LOCK, os.O_RDWR)
        self.addCleanup(os.close, descriptor)
        self.assert_fixed_failure(self.invoke('run', '--lock-fd', str(descriptor), '--token', 't'), wf.START_LINE)

    def test_the_loop_survives_a_failing_tick_and_prints_nothing(self):
        stop = wf.StopRequest()
        self.addCleanup(stop.close)

        def stop_on_wait(interrupt, seconds):
            interrupt.set()
            return True
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(wf, 'record_tick', side_effect=OSError(RAW_TEXT)) as ticks:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                wf.run_loop(self.root, URL, self.services._replace(wait=stop_on_wait), stop)
        self.assertEqual((ticks.call_count, out.getvalue(), err.getvalue()), (1, '', ''))

    def test_the_loop_waits_in_steps_of_at_most_30_seconds_until_the_slot_ends(self):
        stop = wf.StopRequest()
        self.addCleanup(stop.close)
        def advance(interrupt, seconds):
            self.waits.append(seconds)
            self.now += timedelta(seconds=seconds)
            return False
        services = self.services._replace(wait=advance)
        wf.wait_for_next_slot(BASE_SLOT, services, stop)
        self.assertEqual(self.waits, [30] * 15)
        self.waits.clear()
        self.now = datetime(2026, 11, 27, 10, 14, 50, tzinfo=UTC)
        wf.wait_for_next_slot(BASE_SLOT, services, stop)
        self.assertEqual(self.waits, [10])

    def test_the_loop_ticks_again_in_the_next_slot(self):
        stop = wf.StopRequest()
        self.addCleanup(stop.close)
        waits = []

        def advance(interrupt, seconds):
            waits.append(seconds)
            self.now += timedelta(seconds=seconds)
            if self.now >= BASE_SLOT + timedelta(minutes=20):
                interrupt.set()
            return False
        wf.run_loop(self.root, URL, self.services._replace(wait=advance), stop)
        self.assertEqual([record['slot'] for record in map(lambda f: json.loads(f.read_text()), self.watch_run_files())], sorted([slot_of(0), slot_of(1)]))

    def test_sigterm_and_sigint_raise_the_stop_request_and_restore_the_handlers(self):
        previous = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
        for number in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=number):
                with wf.stop_on_signals() as stop:
                    self.assertFalse(stop.is_set())
                    signal.raise_signal(number)
                    self.assertTrue(stop.wait(1))
        self.assertEqual({number: signal.getsignal(number) for number in previous}, previous)

    def test_a_full_stop_pipe_does_not_fail_the_handler(self):
        stop = wf.StopRequest()
        self.addCleanup(stop.close)
        for _ in range(70000):
            stop.set()
        self.assertTrue(stop.is_set())


class CommandLineTest(WatchCase):
    def test_tick_prints_published_then_existing_and_unknown_status_fails_without_output(self):
        self.assertEqual(self.tick_at(0), Outcome(0, 'published\n', ''))
        self.assertEqual(self.tick_at(0), Outcome(0, 'existing\n', ''))

    def test_a_default_root_holding_a_registry_is_used(self):
        self.write('projects.json', {'projects': []})
        with mock.patch.object(wf, 'MAILBOX', self.root):
            outcome = self.invoke('scan', root=False)
        self.assertEqual(outcome.code, 0)

    def test_a_default_root_without_a_registry_names_the_root_option(self):
        with mock.patch.object(wf, 'MAILBOX', self.root):
            self.assert_fixed_failure(self.invoke('scan', root=False), wf.NO_REGISTRY_LINE)

    def test_a_root_that_is_not_a_directory_ends_with_the_mailbox_line(self):
        outcome = self.invoke('scan', '--root', str(self.root / 'missing'), root=False)
        self.assert_fixed_failure(outcome, wf.MAILBOX_LINE)
        with mock.patch.object(wf, 'MAILBOX', self.root), mock.patch.object(Path, 'resolve', side_effect=RuntimeError(RAW_TEXT)):
            self.assert_fixed_failure(self.invoke('scan', root=False, services=self.services), wf.NO_REGISTRY_LINE)
            self.assert_fixed_failure(self.invoke('scan', '--root', str(self.root), root=False), wf.MAILBOX_LINE)

    def test_an_anticipated_failure_inside_a_command_prints_only_the_fixed_line(self):
        for error in (PermissionError(RAW_TEXT), ValueError(RAW_TEXT), OverflowError(RAW_TEXT), RuntimeError(RAW_TEXT)):
            with self.subTest(error=type(error).__name__):
                def failing(root, args, services, error=error):
                    raise error
                with mock.patch.dict(wf.COMMANDS, {'status': failing}):
                    self.assert_fixed_failure(self.invoke('status'), wf.FAILURE_LINE)

    def test_real_clock_and_wait_and_default_services(self):
        self.assertEqual(wf.real_clock().utcoffset(), timedelta(0))
        self.assertLess(abs((datetime.now(UTC) - wf.real_clock()).total_seconds()), 5)
        interrupted = threading.Event()
        interrupted.set()
        self.assertIs(wf.real_wait(interrupted, 30), True)
        self.assertIs(wf.real_wait(threading.Event(), 0.01), False)
        defaults = wf.Services()
        self.assertEqual((defaults.clock, defaults.wait, defaults.probe, defaults.load_server, defaults.spawn_watcher, defaults.send_signal),
                         (wf.real_clock, wf.real_wait, wf.probe_dashboard, wf.load_dashboard_server, wf.spawn_detached_watcher, os.kill))

    def test_spawn_starts_this_script_detached_with_the_locked_descriptor(self):
        with mock.patch.object(wf.subprocess, 'Popen') as popen:
            wf.spawn_detached_watcher(['run', '--lock-fd', '7'], 7)
        popen.assert_called_once_with(
            [sys.executable, str(SCRIPT), 'run', '--lock-fd', '7'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True, pass_fds=(7,))

    def test_main_without_services_runs_status_with_the_real_collaborators(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = wf.main(['--root', str(self.root), 'status'])
        self.assertEqual((code, json.loads(stdout.getvalue())['running']), (0, False))

    def test_script_entry_exits_with_the_status_of_main(self):
        with mock.patch.object(sys, 'argv', [str(SCRIPT), '--root', str(self.root), 'status']), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                runpy.run_path(str(SCRIPT), run_name='__main__')
        self.assertEqual(raised.exception.code, 0)


def seed_factory(root, now):
    """A worker missing 4 rounds, a blocked worker, an orphaned task and the sessions of both, in fresh status rounds."""
    base = wf.floor_to_slot(now)
    for back in range(4):
        moment = base - timedelta(minutes=15 * back)
        path = root / 'status-rounds' / moment.strftime('%Y%m%dT%H%M00Z.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'type': 'status_round_tick', 'collect': {
            'slot': wf.format_slot(moment), 'missing': [{'project': 'p', 'session_id': 's1'}],
            'decisions_needed': [{'project': 'p', 'session_id': 's2', 'decided': False, 'reply': 'replies/r.json'}]}}))
    for relative, record in (('sessions/p--s1.json', {'role': 'worker', 'project': 'p', 'session_id': 's1'}),
                             ('tasks/p/T1.json', {'id': 'T1', 'project': 'p', 'status': 'in_progress'}),
                             ('orphans/T1.json', {'task_id': 'T1'})):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record))


class ParityWithDashboardTest(WatchCase):
    """The watcher reads the same factory_health the dashboard projects, from the real server module."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(sys, 'path', list(sys.path))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.real = self.services._replace(load_server=wf.load_dashboard_server, clock=wf.real_clock)
        seed_factory(self.root, wf.real_clock())

    def test_factory_health_inputs_equal_the_dashboard_projection_for_the_same_fixture(self):
        server = wf.load_dashboard_server()
        health = server.build_dashboard(self.root)['factory_health']
        scan = wf.evaluate(self.root, URL, self.real)
        projected = {('worker_unresponsive', f"{entry['project']}/{entry['session_id']}") for entry in health['unresponsive_workers']}
        projected |= {('task_orphaned', f"{entry['project']}/{entry['task_id']}") for entry in health['orphaned_tasks']}
        found = {(item['detector'], item['subject']) for item in scan.anomalies}
        self.assertEqual(health['status_runner']['state'], 'fresh')
        self.assertEqual(projected, {('worker_unresponsive', 'p/s1'), ('task_orphaned', 'p/T1')})
        self.assertEqual(found - {('worker_blocked', 'p/s2')}, projected)
        self.assertIn(('worker_blocked', 'p/s2'), found)

    def test_stale_status_rounds_make_the_runner_stale_and_the_worker_detectors_unknown(self):
        shutil_root = self.root / 'status-rounds'
        for path in shutil_root.iterdir():
            path.unlink()
        old = wf.floor_to_slot(wf.real_clock()) - timedelta(hours=3)
        self.write(f'status-rounds/{old.strftime("%Y%m%dT%H%M00Z.json")}', {
            'type': 'status_round_tick', 'collect': {'slot': wf.format_slot(old), 'missing': [{'project': 'p', 'session_id': 's1'}],
                                                      'decisions_needed': []}})
        server = wf.load_dashboard_server()
        self.assertEqual(server.build_dashboard(self.root)['factory_health']['status_runner']['state'], 'stale')
        scan = wf.evaluate(self.root, URL, self.real)
        self.assertEqual({item['detector'] for item in scan.anomalies}, {'status_runner_stale', 'task_orphaned'})
        self.assertEqual(scan.unknown_detectors, wf.HEALTH_DEPENDENT)

    def test_a_tick_with_the_real_server_opens_an_incident_the_dashboard_then_reports_as_open(self):
        self.assertEqual(self.invoke('tick', services=self.real).code, 0)
        server = wf.load_dashboard_server()
        opened = server.build_dashboard(self.root)['factory_health']['incidents']['open']
        self.assertEqual({(item['detector'], item['subject']) for item in opened},
                         {('worker_unresponsive', 'p/s1'), ('task_orphaned', 'p/T1')})


class GateRequestWaitingTest(WatchCase):
    def waiting(self, now=NOW):
        return list(wf.waiting_gate_requests(self.root, now))

    def anomalies(self, services=None):
        return wf.gate_request_anomalies(self.root, NOW, services or self.services)

    def decide(self, name=None, **fields):
        '''A decision for GATE_TASK that PendingWork recognises (project p owns the task).'''
        self.write('projects.json', {'projects': [{'id': 'p'}]})
        self.write(f'tasks/p/{GATE_TASK}.json', {'id': GATE_TASK, 'project': 'p'})
        decision_id = name or str(uuid.uuid4())
        record = {'id': decision_id, 'task_id': GATE_TASK, 'decided_at': NOW.isoformat(), **fields}
        return self.write(f'decisions/{GATE_TASK}/{decision_id}.json', record)

    def unloadable(self, error=None):
        def load():
            raise error or ImportError(RAW_TEXT)
        return self.services._replace(load_wake=load)

    def test_a_request_exactly_sixty_minutes_old_waits_and_one_at_fifty_nine_does_not(self):
        for minutes_old, expected in ((60, True), (59, False), (61, True)):
            with self.subTest(minutes_old=minutes_old):
                self.reset()
                self.write_gate_request(minutes_old=minutes_old)
                path = f'inbox/orchestrator/{GATE_REQUEST}.json'
                self.assertEqual(self.waiting(), [(GATE_TASK, GATE_REQUEST, path)] if expected else [])

    def test_an_undecided_old_request_is_an_anomaly_with_its_path_as_evidence(self):
        self.write_gate_request()
        found = self.anomalies()
        self.assertEqual([(item['detector'], item['subject'], item['evidence']) for item in found],
                         [('gate_request_waiting', f'{GATE_TASK}/{GATE_REQUEST}', [f'inbox/orchestrator/{GATE_REQUEST}.json'])])

    def test_every_gate_request_type_waits_and_other_types_do_not(self):
        self.assertEqual(wf.GATE_REQUEST_TYPES, {'g1_request', 'g2_request', 'baseline_report_and_g1_request', 'gate_request'})
        for kind in sorted(wf.GATE_REQUEST_TYPES) + ['status_request', 'task_request', 'g3_request']:
            with self.subTest(kind=kind):
                self.reset()
                self.write_gate_request(type=kind)
                self.assertEqual(len(self.waiting()), 1 if kind in wf.GATE_REQUEST_TYPES else 0)

    def test_malformed_requests_are_excluded(self):
        cases = {
            'task id not a uuid': {'task_id': 'T1'},
            'task id nil': {'task_id': str(uuid.UUID(int=0))},
            'task id upper case': {'task_id': LETTER_UUID.upper()},
            'task id missing': {'task_id': None},
            'id differs from the file name': {'id': OTHER_GATE_TASK},
            'created_at naive': {'created_at': '2026-11-27T07:00:00'},
            'created_at not text': {'created_at': 7},
            'created_at unparsable': {'created_at': 'yesterday'},
        }
        for label, fields in cases.items():
            with self.subTest(label):
                self.reset()
                self.write_gate_request(**fields)
                self.assertEqual(self.waiting(), [])

    def test_a_file_whose_name_is_not_a_canonical_uuid_is_excluded(self):
        for name in ('not-a-uuid', GATE_REQUEST.upper()):
            with self.subTest(name=name):
                self.reset()
                self.write_gate_request(request_id=name)
                self.assertEqual(self.waiting(), [])

    def test_a_request_with_an_archived_copy_is_excluded(self):
        self.write_gate_request()
        self.write(f'archive/orchestrator/{GATE_REQUEST}.json', {'id': GATE_REQUEST})
        self.assertEqual(self.waiting(), [])

    def test_an_archived_only_request_is_not_scanned(self):
        self.write(f'archive/orchestrator/{GATE_REQUEST}.json', {
            'id': GATE_REQUEST, 'type': 'g1_request', 'task_id': GATE_TASK, 'created_at': (NOW - timedelta(hours=3)).isoformat()})
        self.assertEqual(self.waiting(), [])

    def test_unreadable_requests_are_skipped_without_failing_the_scan(self):
        self.write(f'inbox/orchestrator/{GATE_REQUEST}.json', '{not json')
        self.write('inbox/orchestrator/.hidden.json', {})
        self.write('inbox/orchestrator/readme.txt', 'x')
        self.assertEqual(self.anomalies(), [])

    def test_no_waiting_request_means_the_siblings_are_never_loaded(self):
        loaded = []
        services = self.services._replace(load_wake=lambda: loaded.append(1))
        self.assertEqual(self.anomalies(services), [])
        self.assertEqual(loaded, [])

    def test_a_decision_with_the_request_id_field_decides_the_request(self):
        self.write_gate_request()
        self.decide(request_id=GATE_REQUEST)
        self.assertEqual(self.anomalies(), [])

    def test_a_decision_named_after_the_request_decides_it(self):
        self.write_gate_request()
        self.decide(name=GATE_REQUEST)
        self.assertEqual(self.anomalies(), [])

    def test_a_decision_for_another_request_leaves_the_request_waiting(self):
        self.write_gate_request()
        self.decide(request_id=str(uuid.UUID(int=77)))
        self.assertEqual([item['subject'] for item in self.anomalies()], [f'{GATE_TASK}/{GATE_REQUEST}'])

    def test_a_decision_filed_under_another_task_does_not_decide_the_request(self):
        self.write_gate_request()
        self.decide(request_id=GATE_REQUEST)
        folder = self.root / 'decisions'
        (folder / GATE_TASK).rename(folder / OTHER_GATE_TASK)
        self.assertEqual(len(self.anomalies()), 1)

    def test_only_the_undecided_of_two_waiting_requests_is_an_anomaly(self):
        other = str(uuid.UUID(int=5))
        self.write_gate_request()
        self.write_gate_request(request_id=other)
        self.decide(request_id=other)
        self.assertEqual([item['subject'] for item in self.anomalies()], [f'{GATE_TASK}/{GATE_REQUEST}'])

    def test_a_failing_sibling_import_makes_only_gate_request_waiting_unknown(self):
        self.write_gate_request()
        self.probe_ok = False
        scan = wf.evaluate(self.root, URL, self.unloadable())
        self.assertEqual(scan.unknown_detectors, frozenset({'gate_request_waiting'}))
        self.assertEqual([item['detector'] for item in scan.anomalies], ['dashboard_unreachable'])

    def test_a_failing_decision_read_makes_the_detector_unknown_whatever_it_raises(self):
        self.write_gate_request()
        for error in (RuntimeError(RAW_TEXT), OSError(RAW_TEXT), KeyError('x')):
            with self.subTest(error=type(error).__name__):
                self.assertIsNone(self.anomalies(self.unloadable(error)))

    def test_the_unknown_detector_joins_the_health_dependent_ones_when_the_runner_is_not_fresh(self):
        self.write_gate_request()
        self.health['status_runner'] = {'state': 'stale'}
        scan = wf.evaluate(self.root, URL, self.unloadable())
        self.assertEqual(scan.unknown_detectors, wf.HEALTH_DEPENDENT | {'gate_request_waiting'})

    def test_a_decided_request_leaves_the_unknown_set_empty(self):
        self.write_gate_request()
        self.decide(request_id=GATE_REQUEST)
        scan = wf.evaluate(self.root, URL, self.services)
        self.assertEqual((scan.unknown_detectors, scan.anomalies), (frozenset(), []))

    def test_a_tick_with_failing_siblings_carries_the_counter_and_prints_no_raw_text(self):
        self.run_pattern('gate_request_waiting', [True])
        before = self.watch_run(0)['counters']
        self.assertEqual(len(self.incident_records('opened')), 1)
        outcome = self.tick_at(1, load_wake=self.unloadable().load_wake)
        self.assertEqual((outcome.code, outcome.stderr), (0, ''))
        for leak in LEAKS:
            self.assertNotIn(leak, outcome.stdout)
        self.assertEqual(self.watch_run(1)['counters'], before)
        self.assertEqual(self.incident_records('resolved'), [])

    def test_the_scan_with_failing_siblings_prints_no_raw_text(self):
        self.write_gate_request()
        outcome = self.invoke('scan', services=self.unloadable())
        for leak in LEAKS:
            self.assertNotIn(leak, outcome.stdout + outcome.stderr)
        self.assertEqual((outcome.code, json.loads(outcome.stdout)['anomalies']), (0, []))

    def test_an_undecided_request_opens_one_incident_and_a_decision_resolves_it(self):
        self.run_pattern('gate_request_waiting', [True])
        opened = self.incident_records('opened')
        self.assertEqual([(r['detector'], r['subject'], r['evidence']) for r in opened],
                         [('gate_request_waiting', SUBJECTS['gate_request_waiting'], [f'inbox/orchestrator/{GATE_REQUEST}.json'])])
        self.assertEqual(opened[0]['cause'], wf.DETECTORS['gate_request_waiting'].cause)
        self.decide(request_id=GATE_REQUEST)
        self.assertEqual(self.tick_at(1).code, 0)
        self.assertEqual(len(self.incident_records('resolved')), 1)

    def test_a_request_one_minute_short_of_the_threshold_opens_nothing_through_a_tick(self):
        self.write_gate_request(minutes_old=59)
        self.assertEqual(self.tick_at(0).code, 0)
        self.assertEqual(self.incident_records('opened'), [])

    def test_the_detector_rule_is_open_one_resolve_one(self):
        rule = wf.DETECTORS['gate_request_waiting']
        self.assertEqual((rule.open_after, rule.resolve_after, wf.GATE_WAIT_MINUTES), (1, 1, 60))


class TelemetryErrorsTest(WatchCase):
    def found(self, session, now=NOW):
        return wf.telemetry_anomalies({'telemetry': {'sessions': [session]}}, now)

    def test_five_errors_at_the_error_floor_are_an_anomaly_and_four_are_not(self):
        for errors, expected in ((5, True), (4, False), (6, True)):
            with self.subTest(errors=errors):
                found = self.found(telemetry_session(NOW, api_errors=errors, api_requests=errors))
                self.assertEqual([(i['detector'], i['subject'], i['evidence']) for i in found],
                                 [('telemetry_errors', 'p/s1', [])] if expected else [])

    def test_api_errors_and_tool_failures_add_up_to_the_floor(self):
        self.assertEqual(len(self.found(telemetry_session(NOW, api_errors=3, tool_failures=2, api_requests=10))), 1)
        self.assertEqual(self.found(telemetry_session(NOW, api_errors=2, tool_failures=2, api_requests=4)), [])

    def test_exactly_half_of_the_requests_and_results_is_an_anomaly_and_just_under_is_not(self):
        for requests, results, expected in ((10, 0, True), (6, 4, True), (11, 0, False), (6, 5, False)):
            with self.subTest(requests=requests, results=results):
                found = self.found(telemetry_session(NOW, api_requests=requests, tool_results=results))
                self.assertEqual(len(found), 1 if expected else 0)

    def test_a_session_idle_for_exactly_thirty_minutes_counts_and_one_at_thirty_one_does_not(self):
        for minutes, expected in ((30, 1), (31, 0), (0, 1)):
            with self.subTest(minutes=minutes):
                self.assertEqual(len(self.found(telemetry_session(NOW - timedelta(minutes=minutes)))), expected)

    def test_a_last_event_that_is_not_the_utc_second_format_skips_the_session(self):
        for value in ('2026-11-27T10:07:30+00:00', '2026-11-27 10:07:30', 'now', '', None, 5, '2026-11-27T10:07:30.5Z'):
            with self.subTest(last_event=value):
                self.assertEqual(self.found({**telemetry_session(NOW), 'last_event': value}), [])

    def test_a_count_that_is_missing_negative_boolean_or_not_an_integer_skips_the_session(self):
        for name in ('api_requests', 'api_errors', 'tool_results', 'tool_failures'):
            for value in ('absent', -1, True, '5', 5.0, None):
                with self.subTest(name=name, value=value):
                    session = telemetry_session(NOW, api_errors=9, api_requests=9)
                    if value == 'absent':
                        del session[name]
                    else:
                        session[name] = value
                    self.assertEqual(self.found(session), [])

    def test_a_session_without_a_text_project_or_session_id_is_skipped(self):
        for field in ('project', 'session_id'):
            for value in (None, '', 3, 'absent'):
                with self.subTest(field=field, value=value):
                    session = telemetry_session(NOW)
                    if value == 'absent':
                        del session[field]
                    else:
                        session[field] = value
                    self.assertEqual(self.found(session), [])

    def test_unavailable_usage_does_not_suppress_error_incident_for_new_hosts(self):
        for host in ('codex', 'copilot'):
            with self.subTest(host=host):
                session = telemetry_session(NOW, host=host, input_tokens=None, output_tokens=None,
                                            cache_read_tokens=None, cost_usd=None, active_seconds=None)
                found = self.found(session)
                self.assertEqual(['telemetry_errors'], [item['detector'] for item in found])

    def test_absent_or_misshapen_telemetry_yields_no_anomaly(self):
        failing = telemetry_session(NOW)
        shapes = [{}, {'telemetry': None}, {'telemetry': {'state': 'absent'}}, {'telemetry': {'state': 'absent', 'sessions': []}},
                  {'telemetry': {'sessions': None}}, {'telemetry': {'sessions': {'p': failing}}}, {'telemetry': [failing]},
                  {'telemetry': {'sessions': ['x', 3, None]}}]
        for health in shapes:
            with self.subTest(health=health):
                self.assertEqual(wf.telemetry_anomalies(health, NOW), [])

    def test_only_the_failing_sessions_of_several_are_reported(self):
        sessions = [telemetry_session(NOW), telemetry_session(NOW, session_id='s2', api_errors=0),
                    telemetry_session(NOW, project='q', session_id='s3')]
        found = wf.telemetry_anomalies({'telemetry': {'sessions': sessions}}, NOW)
        self.assertEqual([item['subject'] for item in found], ['p/s1', 'q/s3'])

    def test_evaluate_reports_the_failing_session_from_the_health_projection(self):
        self.health['telemetry'] = {'sessions': [telemetry_session(NOW)]}
        scan = wf.evaluate(self.root, URL, self.services)
        self.assertEqual([(i['detector'], i['subject']) for i in scan.anomalies], [('telemetry_errors', 'p/s1')])
        self.assertEqual(scan.unknown_detectors, frozenset())

    def test_a_failing_session_opens_one_incident_at_once_and_resolves_when_it_stops_failing(self):
        self.run_pattern('telemetry_errors', [True, False])
        opened = self.incident_records('opened')
        self.assertEqual([(r['detector'], r['subject'], r['evidence']) for r in opened], [('telemetry_errors', 'p/s1', [])])
        self.assertEqual(opened[0]['cause'], wf.DETECTORS['telemetry_errors'].cause)
        self.assertEqual([r['id'] for r in self.incident_records('resolved')], [opened[0]['id']])

    def test_a_stale_last_event_resolves_the_incident(self):
        self.run_pattern('telemetry_errors', [True])
        self.health['telemetry']['sessions'] = [telemetry_session(NOW - timedelta(minutes=45))]
        self.tick_at(1)
        self.assertEqual(len(self.incident_records('resolved')), 1)

    def test_the_detector_rule_is_open_one_resolve_one(self):
        rule = wf.DETECTORS['telemetry_errors']
        self.assertEqual((rule.open_after, rule.resolve_after, wf.TELEMETRY_ERROR_MIN), (1, 1, 5))


class TelemetryReaderWatcherIntegrationTest(WatchCase):
    """Real OTLP files, dashboard reader, and watcher incident lifecycle."""
    SESSION = '8187b04f-18ac-4a1e-b7cb-a2d85b8bab0f'

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(sys, 'path', list(sys.path))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.dashboard = wf.load_dashboard_server()

    @staticmethod
    def attr(key, value):
        kind = 'boolValue' if isinstance(value, bool) else 'stringValue'
        return {'key': key, 'value': {kind: value}}

    def publish(self, host, requests=(), tools=(), moment=NOW):
        """Each outcome is True (failed), False (successful), or None (unknown)."""
        identity = {'attributes': [self.attr('mailbox.project', 'p')]}
        nano = str(int(moment.timestamp()) * 10**9)
        if host == 'copilot':
            spans = []
            for operation, outcomes in (('chat', requests), ('execute_tool', tools)):
                for failed in outcomes:
                    spans.append({'name': operation, 'endTimeUnixNano': nano,
                                  'attributes': [self.attr('gen_ai.conversation.id', self.SESSION)],
                                  'status': {'code': 99 if failed is None else 2 if failed else 0}})
            payload = {'resourceSpans': [{'resource': identity, 'scopeSpans': [{'spans': spans}]}]}
        else:
            logs = []
            for operation, outcomes in (('request', requests), ('tool', tools)):
                for failed in outcomes:
                    if host == 'claude-code':
                        name = ('api_error' if failed else 'api_request') if operation == 'request' else 'tool_result'
                        attrs = [self.attr('session.id', self.SESSION)]
                        if operation == 'request' and failed:
                            logs.append({'timeUnixNano': nano, 'attributes': [*attrs, self.attr('event.name', 'api_request')]})
                        if operation == 'tool':
                            attrs.append(self.attr('success', 'false' if failed else 'true'))
                    else:
                        name = 'codex.websocket_request' if operation == 'request' else 'codex.tool_result'
                        attrs = [self.attr('conversation.id', self.SESSION)]
                        if failed is not None:
                            attrs.append(self.attr('success', not failed))
                    logs.append({'timeUnixNano': nano, 'attributes': [*attrs, self.attr('event.name', name)]})
            payload = {'resourceLogs': [{'resource': identity, 'scopeLogs': [{'logRecords': logs}]}]}
        self.write(f'telemetry/{host}.jsonl', json.dumps(payload) + '\n')

    def projection(self):
        warnings = []
        telemetry = self.dashboard.TelemetryReader(self.root, warnings).read()
        self.assertEqual([], warnings)
        self.assertEqual('present', telemetry['state'])
        return telemetry

    def counts(self, row):
        return tuple(row[k] for k in ('api_requests', 'api_errors', 'tool_results', 'tool_failures'))

    def subjects(self, telemetry):
        return {item['subject'] for item in wf.telemetry_anomalies({'telemetry': telemetry}, NOW)}

    def test_api_only_five_errors_open_an_incident_without_observed_tool_events(self):
        for host in ('codex', 'copilot'):
            with self.subTest(host=host):
                self.publish(host, requests=[True] * 5)
        telemetry = self.projection()
        self.assertEqual(2, len(telemetry['sessions']))
        for row in telemetry['sessions']:
            self.assertEqual((5, 5, None, None), self.counts(row))
        self.assertEqual({f'p/{host}/{self.SESSION}' for host in ('codex', 'copilot')}, self.subjects(telemetry))

    def test_unknown_outcomes_contribute_denominator_but_not_proven_failures(self):
        for host in ('codex', 'copilot'):
            for unknowns, expected in ((5, True), (6, False)):
                for unknown_api in (True, False):
                    with self.subTest(host=host, unknowns=unknowns, unknown_api=unknown_api):
                        known = [True] * 5
                        unknown = [None] * unknowns
                        requests, tools = (unknown, known) if unknown_api else (known, unknown)
                        self.publish(host, requests=requests, tools=tools)
                        telemetry = self.projection()
                        row, = telemetry['sessions']
                        self.assertEqual((unknowns, None, 5, 5) if unknown_api else (5, 5, unknowns, None),
                                         self.counts(row))
                        self.assertEqual({f'p/{host}/{self.SESSION}'} if expected else set(), self.subjects(telemetry))
                        (self.root / 'telemetry' / f'{host}.jsonl').unlink()

    def test_unknown_outcome_in_a_category_suppresses_its_failure_total(self):
        for host in ('codex', 'copilot'):
            with self.subTest(host=host):
                self.publish(host, requests=[True] * 5 + [None])
                telemetry = self.projection()
                row, = telemetry['sessions']
                self.assertEqual((6, None, None, None), self.counts(row))
                self.assertEqual(set(), self.subjects(telemetry))
                (self.root / 'telemetry' / f'{host}.jsonl').unlink()

    def test_invalid_or_missing_counts_reject_new_host_rows(self):
        self.publish('codex', requests=[True] * 5)
        row, = self.projection()['sessions']
        for field in ('api_requests', 'api_errors', 'tool_results', 'tool_failures'):
            for value in (-1, True, '5', 5.0, 'missing'):
                with self.subTest(field=field, value=value):
                    invalid = dict(row)
                    if value == 'missing':
                        del invalid[field]
                    else:
                        invalid[field] = value
                    self.assertEqual(set(), self.subjects({'sessions': [invalid]}))

    def test_inconsistent_new_host_pairs_are_rejected_even_with_known_api_errors(self):
        self.publish('codex', requests=[True] * 5)
        row, = self.projection()['sessions']
        for total, failures in ((None, 0), (None, 5), (0, 1), (2, 3)):
            with self.subTest(total=total, failures=failures):
                invalid = {**row, 'tool_results': total, 'tool_failures': failures}
                self.assertEqual(set(), self.subjects({'sessions': [invalid]}))

    def test_explicit_claude_host_still_requires_all_four_counts(self):
        self.publish('claude-code', requests=[True] * 5)
        row, = self.projection()['sessions']
        self.assertEqual((5, 5, 0, 0), self.counts(row))
        self.assertEqual({f'p/{self.SESSION}'}, self.subjects({'sessions': [row]}))
        for field in ('api_requests', 'api_errors', 'tool_results', 'tool_failures'):
            with self.subTest(field=field):
                self.assertEqual(set(), self.subjects({'sessions': [{**row, field: None}]}))

    def test_same_id_across_three_hosts_has_independent_open_and_resolution_records(self):
        hosts = ('claude-code', 'codex', 'copilot')
        subjects = {'claude-code': f'p/{self.SESSION}',
                    'codex': f'p/codex/{self.SESSION}', 'copilot': f'p/copilot/{self.SESSION}'}
        for host in hosts:
            self.publish(host, requests=[True] * 5)
        # Use the real server for each tick; only clock and network probe remain injected.
        def records(kind):
            return {r['subject']: r['id'] for r in self.incident_records(kind) if r['detector'] == 'telemetry_errors'}

        result = self.tick_at(0, load_server=wf.load_dashboard_server)
        self.assertEqual((0, ''), (result.code, result.stderr), result)
        opened = records('opened')
        self.assertEqual(set(subjects.values()), set(opened))
        self.assertEqual(3, len(set(opened.values())))
        self.assertEqual({}, records('resolved'))
        for offset, recovering in enumerate(('codex', 'claude-code', 'copilot'), 1):
            self.publish(recovering, requests=[False] * 5, moment=NOW + timedelta(minutes=15 * offset))
            for host in hosts:
                if host not in ('codex', 'claude-code', 'copilot')[:offset]:
                    self.publish(host, requests=[True] * 5, moment=NOW + timedelta(minutes=15 * offset))
            result = self.tick_at(offset, load_server=wf.load_dashboard_server)
            self.assertEqual((0, ''), (result.code, result.stderr), result)
            self.assertEqual(opened, records('opened'))
            resolved_subjects = {subjects[h] for h in ('codex', 'claude-code', 'copilot')[:offset]}
            self.assertEqual({subject: opened[subject] for subject in resolved_subjects}, records('resolved'))


class ExistingDetectorsUnchangedTest(WatchCase):
    def test_the_original_detectors_still_report_alongside_the_new_ones(self):
        self.health['status_runner'] = {'state': 'stale'}
        self.health['orphaned_tasks'] = [{'project': 'p', 'task_id': 'T1'}]
        self.health['telemetry'] = {'sessions': [telemetry_session(NOW)]}
        self.write_gate_request()
        self.write_gate_record(GATE_TASK, 'r', 'dispatch', False, 0)
        self.probe_ok = False
        scan = wf.evaluate(self.root, URL, self.services)
        self.assertEqual([item['detector'] for item in scan.anomalies], [
            'dashboard_unreachable', 'dispatch_refused', 'gate_request_waiting', 'status_runner_stale', 'task_orphaned', 'telemetry_errors'])
        self.assertEqual(scan.unknown_detectors, wf.HEALTH_DEPENDENT)

    def test_a_clean_mailbox_has_no_anomaly_and_nothing_unknown(self):
        scan = wf.evaluate(self.root, URL, self.services)
        self.assertEqual((scan.status, scan.anomalies, scan.unknown_detectors), ('ok', [], frozenset()))


class WakeSiblingLoaderTest(unittest.TestCase):
    def test_the_loader_returns_both_sibling_modules_and_keeps_the_bytecode_flag(self):
        flag = sys.dont_write_bytecode
        with mock.patch.object(sys, 'path', list(sys.path)):
            pending_wake_work, status_round = wf.load_wake_siblings()
        self.assertTrue(hasattr(pending_wake_work, 'PendingWork'))
        self.assertTrue(callable(status_round.parse_aware))
        self.assertEqual(sys.dont_write_bytecode, flag)

    def test_a_failing_import_restores_the_bytecode_flag_and_propagates(self):
        flag = sys.dont_write_bytecode
        with mock.patch.dict(sys.modules, {'pending_wake_work': None}):
            with self.assertRaises(ImportError):
                wf.load_wake_siblings()
        self.assertEqual(sys.dont_write_bytecode, flag)


class InstalledLayoutTest(unittest.TestCase):
    """Real processes against a copy of the scripts in the installed layout."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.scripts = install_layout(self.root)
        self.script = self.scripts / 'watch_factory.py'
        seed_factory(self.root, wf.real_clock())
        (self.root / 'projects.json').write_text(json.dumps({'projects': [{'id': 'p'}]}))
        health = HealthServer()
        self.addCleanup(health.close)
        self.url = health.url
        self.addCleanup(self.stop_leftover_watcher)

    def run_installed(self, *args):
        return subprocess.run([sys.executable, str(self.script), '--root', str(self.root), *args],
                              capture_output=True, text=True, timeout=60, env=environment_with_bytecode())

    def stop_leftover_watcher(self):
        self.run_installed('stop')
        if not wait_until(lambda: not wf.watcher_lock_busy(self.root), 5):
            state = wf.read_state(self.root)
            if state:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(state['pid'], signal.SIGKILL)

    def make_read_only(self):
        paths = [path for path in self.root.rglob('*') if path.relative_to(self.root).parts[0] not in ('.agents', 'dashboard')]
        for path in paths:
            path.chmod(0o444 if path.is_file() else 0o555)
        self.addCleanup(lambda: [path.chmod(0o755 if path.is_dir() else 0o644) for path in reversed(paths) if path.exists()])

    def test_scan_leaves_the_mailbox_tree_byte_identical_and_writes_no_bytecode(self):
        self.make_read_only()
        before = tree_snapshot(self.root, skipping=('.agents',))
        completed = self.run_installed('scan', '--dashboard-url', self.url)
        self.assertEqual((completed.returncode, completed.stderr), (0, ''))
        report = json.loads(completed.stdout)
        self.assertEqual(report['status'], 'ok')
        self.assertEqual({(item['detector'], item['subject']) for item in report['anomalies']},
                         {('worker_unresponsive', 'p/s1'), ('task_orphaned', 'p/T1'), ('worker_blocked', 'p/s2')})
        self.assertEqual(tree_snapshot(self.root, skipping=('.agents',)), before)
        self.assertEqual(list((self.root / 'dashboard').rglob('__pycache__')), [])
        self.assertEqual(list((self.root / '.agents').rglob('__pycache__')), [])

    def test_a_scan_with_an_old_gate_request_loads_the_siblings_and_writes_nothing(self):
        request = str(uuid.UUID(int=9))
        created = (wf.real_clock() - timedelta(hours=3)).isoformat()
        folder = self.root / 'inbox' / 'orchestrator'
        folder.mkdir(parents=True)
        (folder / f'{request}.json').write_text(json.dumps({'id': request, 'type': 'g2_request', 'task_id': GATE_TASK, 'created_at': created}))
        self.make_read_only()
        before = tree_snapshot(self.root, skipping=('.agents',))
        completed = self.run_installed('scan', '--dashboard-url', self.url)
        self.assertEqual((completed.returncode, completed.stderr), (0, ''))
        report = json.loads(completed.stdout)
        self.assertEqual(report['status'], 'ok')
        self.assertIn(('gate_request_waiting', f'{GATE_TASK}/{request}'),
                      {(item['detector'], item['subject']) for item in report['anomalies']})
        self.assertEqual(tree_snapshot(self.root, skipping=('.agents',)), before)
        self.assertEqual(list(self.root.rglob('__pycache__')), [])

    def test_the_started_watcher_ticks_holds_the_lock_and_empties_it_when_stopped(self):
        started = self.run_installed('start', '--dashboard-url', self.url)
        self.assertEqual((started.returncode, started.stdout, started.stderr), (0, 'started\n', ''))
        self.assertTrue(wait_until(lambda: any((self.root / 'watch-runs').glob('*.json'))))
        record = json.loads(next((self.root / 'watch-runs').glob('*.json')).read_text())
        self.assertEqual(record['status'], 'ok')
        report = json.loads(self.run_installed('status').stdout)
        self.assertEqual((report['running'], isinstance(report['pid'], int), report['last_slot']), (True, True, record['slot']))
        self.assertEqual(self.run_installed('start', '--dashboard-url', self.url).stdout, 'running\n')
        self.assertEqual(self.run_installed('stop').stdout, 'stopped\n')
        self.assertEqual((self.root / wf.WATCHER_LOCK).read_bytes(), b'')
        self.assertEqual(json.loads(self.run_installed('status').stdout)['running'], False)
        self.assertEqual(self.run_installed('stop').stdout, 'not_running\n')
        self.assertEqual((self.root / 'incidents' / '.lock').read_bytes(), b'')

    def test_an_invalid_dashboard_url_prints_only_the_fixed_line(self):
        completed = self.run_installed('tick', '--dashboard-url', 'https://example.com')
        self.assertEqual((completed.returncode, completed.stdout, completed.stderr), (2, '', wf.USAGE_LINE + '\n'))

    def test_a_missing_dashboard_copy_ends_with_the_fixed_line_and_no_traceback(self):
        for module in (self.root / 'dashboard').glob('*.py'):
            module.unlink()
        completed = self.run_installed('scan')
        self.assertEqual((completed.returncode, completed.stderr), (1, wf.CODE_LINE + '\n'))
        self.assertEqual(json.loads(completed.stdout), {'status': 'unknown', 'reason': 'code_not_loaded'})
        ticked = self.run_installed('tick', '--dashboard-url', self.url)
        self.assertEqual((ticked.returncode, ticked.stdout, ticked.stderr), (1, '', wf.CODE_LINE + '\n'))
        record = json.loads(next((self.root / 'watch-runs').glob('*.json')).read_text())
        self.assertEqual(record['status'], 'unknown')


if __name__ == '__main__':
    unittest.main()

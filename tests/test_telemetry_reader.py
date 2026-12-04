"""Tests for the Claude Code telemetry reader of the dashboard (Contract C): guarded reads, aggregation and content safety."""
import json
import os
import tempfile
import threading
import unittest
import uuid
from datetime import datetime, timezone
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

import server

MODEL = {'low': 1, 'likely': 2, 'high': 4, 'review_multiplier': 1.5}
SESSION_A = '8187b04f-18ac-4a1e-b7cb-a2d85b8bab0f'
SESSION_B = 'ea1c0b7c-5368-4ef4-90dd-c097dd166fcd'
ACTIVE = 'claude-code.jsonl'
SKIPPED_LINES = 'unreadable lines skipped'
RAW_FAILURE = 'synthetic-private-failure-detail /Users/someone/secret'
EMAIL = 'person.private@example.invalid'
PROMPT = 'private prompt text that must never be shown'
BASE_NANO = 1796209043007000000


def rotated_name(index):
    return f'claude-code-2026-12-01T10-{index:02d}-00.000.jsonl'


def attribute(key, value):
    kind, content = value
    return {'key': key, 'value': {kind: content}}


def string(key, text):
    return attribute(key, ('stringValue', text))


def resource(project='probe', role='worker', worker='2', extra=()):
    labels = [string('mailbox.project', project), string('mailbox.role', role), string('mailbox.worker', worker)]
    labels = [label for label in labels if label['value']['stringValue'] is not None]
    return {'attributes': [*labels, string('service.name', 'claude-code'), *extra]}


def timestamp(seconds):
    moment = datetime.fromtimestamp(BASE_NANO // 10**9 + seconds, timezone.utc)
    return moment.strftime('%Y-%m-%dT%H:%M:%S.007Z')


def log_line(event, session=SESSION_A, seconds=0, extra=(), identity=None, stamp=True):
    attributes = [string('session.id', session), string('event.name', event), *extra]
    if stamp:
        attributes.append(string('event.timestamp', timestamp(seconds)))
    record = {'timeUnixNano': str(BASE_NANO + seconds * 10**9), 'body': {'stringValue': event}, 'attributes': attributes}
    return {'resourceLogs': [{'resource': identity if identity is not None else resource(), 'scopeLogs': [{'logRecords': [record]}]}]}


def request_line(session=SESSION_A, seconds=0, cost=0.005, tokens=(2, 168, 14725), extra=(), **kwargs):
    extra = [*extra, attribute('input_tokens', ('intValue', str(tokens[0]))), attribute('output_tokens', ('intValue', str(tokens[1]))),
             attribute('cache_read_tokens', ('intValue', str(tokens[2]))), attribute('cost_usd', ('doubleValue', cost))]
    return log_line('api_request', session, seconds, extra, **kwargs)


def tool_line(success, session=SESSION_A, seconds=0):
    return log_line('tool_result', session, seconds, [string('success', success)])


def active_line(value=1.61, session=SESSION_A, seconds=0, kind='asDouble', identity=None):
    point = {'attributes': [string('session.id', session), string('type', 'cli')], 'timeUnixNano': str(BASE_NANO + seconds * 10**9),
             kind: value}
    metric = {'name': server.TELEMETRY_ACTIVE_TIME, 'unit': 's', 'sum': {'dataPoints': [point]}}
    return {'resourceMetrics': [{'resource': identity if identity is not None else resource(), 'scopeMetrics': [{'metrics': [metric]}]}]}


def encode(lines):
    return b''.join(json.dumps(line).encode() + b'\n' for line in lines)


class TelemetryFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.folder = self.root / 'telemetry'
        self.folder.mkdir()
        self.warnings = []

    def write(self, name, content):
        data = content if isinstance(content, bytes) else encode(content)
        (self.folder / name).write_bytes(data)

    def read(self):
        return server.TelemetryReader(self.root, self.warnings).read()

    def only_session(self, result):
        self.assertEqual('present', result['state'])
        session, = result['sessions']
        return session


class TelemetryAbsentTests(TelemetryFixture):
    def test_a_missing_directory_is_absent_without_a_warning(self):
        self.folder.rmdir()
        self.assertEqual({'state': 'absent', 'window': None, 'sessions': []}, self.read())
        self.assertEqual([], self.warnings)

    def test_an_empty_directory_is_absent_without_a_warning(self):
        self.assertEqual({'state': 'absent', 'window': None, 'sessions': []}, self.read())
        self.assertEqual([], self.warnings)

    def test_files_with_other_names_are_not_telemetry_files(self):
        for name in ('notes.jsonl', 'claude-code.json', 'claude-code-2026-12-01.jsonl', 'claude-code.jsonl.bak', 'claude-code-2026-12-01T10-00-00.000.jsonl.gz'):
            self.write(name, [request_line()])
        self.assertEqual('absent', self.read()['state'])
        self.assertEqual([], self.warnings)

    def test_a_symlinked_directory_is_absent_with_the_fixed_warning(self):
        outside = Path(self.temp.name) / 'outside-target'
        outside.mkdir()
        (outside / ACTIVE).write_bytes(encode([request_line()]))
        self.folder.rmdir()
        self.folder.symlink_to(outside, target_is_directory=True)
        self.assertEqual({'state': 'absent', 'window': None, 'sessions': []}, self.read())
        self.assertEqual(['telemetry: not a directory'], self.warnings)

    def test_a_telemetry_path_that_is_a_file_is_absent_with_the_fixed_warning(self):
        self.folder.rmdir()
        self.folder.write_text('x')
        self.assertEqual('absent', self.read()['state'])
        self.assertEqual(['telemetry: not a directory'], self.warnings)

    def test_an_unreadable_directory_listing_warns_without_the_raw_error(self):
        self.write(ACTIVE, [request_line()])
        with patch.object(Path, 'iterdir', side_effect=OSError(RAW_FAILURE)):
            result = self.read()
        self.assertEqual('absent', result['state'])
        self.assertEqual(['telemetry: unreadable directory'], self.warnings)

    def test_a_filesystem_error_while_guarding_the_directory_is_refused_without_the_raw_error(self):
        with patch.object(Path, 'is_symlink', side_effect=OSError(RAW_FAILURE)):
            result = self.read()
        self.assertEqual('absent', result['state'])
        self.assertEqual(['telemetry: not a directory'], self.warnings)

    def test_demo_mode_reports_absent_telemetry(self):
        demo = self.root / 'checkout' / 'demo'
        (demo / 'tasks').mkdir(parents=True)
        data = server.build_dashboard(demo, MODEL, mode='demo')
        self.assertEqual({'state': 'absent', 'window': None, 'sessions': []}, data['factory_health']['telemetry'])


class TelemetryFileSelectionTests(TelemetryFixture):
    def test_the_active_file_and_only_the_newest_seven_rotated_files_are_read(self):
        sessions = [str(uuid.UUID(int=index + 1)) for index in range(9)]
        for index, session in enumerate(sessions):
            self.write(rotated_name(index), [request_line(session, seconds=index)])
        active_session = str(uuid.UUID(int=99))
        self.write(ACTIVE, [request_line(active_session, seconds=30)])
        result = self.read()
        self.assertEqual({active_session, *sessions[2:]}, {s['session_id'] for s in result['sessions']})
        self.assertEqual([], self.warnings)

    def test_rotated_files_are_chosen_by_name_not_by_modification_time(self):
        for index in range(9):
            self.write(rotated_name(index), [request_line(str(uuid.UUID(int=index + 1)), seconds=index)])
        os.utime(self.folder / rotated_name(0), (4_000_000_000, 4_000_000_000))
        self.assertNotIn(str(uuid.UUID(int=1)), {s['session_id'] for s in self.read()['sessions']})

    def test_a_symlinked_active_file_is_skipped_with_the_fixed_warning(self):
        target = self.root / 'outside.jsonl'
        target.write_bytes(encode([request_line()]))
        (self.folder / ACTIVE).symlink_to(target)
        self.assertEqual([], self.read()['sessions'])
        self.assertEqual(['telemetry/claude-code.jsonl: skipped'], self.warnings)

    def test_a_symlinked_rotated_file_is_skipped_with_its_own_name(self):
        target = self.root / 'outside.jsonl'
        target.write_bytes(encode([request_line()]))
        (self.folder / rotated_name(3)).symlink_to(target)
        self.read()
        self.assertEqual([f'telemetry/{rotated_name(3)}: skipped'], self.warnings)

    def test_a_directory_named_like_the_active_file_is_skipped(self):
        (self.folder / ACTIVE).mkdir()
        self.assertEqual([], self.read()['sessions'])
        self.assertEqual(['telemetry/claude-code.jsonl: skipped'], self.warnings)

    def test_a_file_over_four_megabytes_is_skipped_and_one_at_the_limit_is_read(self):
        self.write(ACTIVE, b'\n' * (server.TELEMETRY_FILE_BYTES + 1))
        self.assertEqual([], self.read()['sessions'])
        self.assertEqual(['telemetry/claude-code.jsonl: skipped'], self.warnings)
        self.warnings.clear()
        line = json.dumps(request_line()).encode()
        padded = [line + b' ' * (900_000 - len(line) - 1) + b'\n'] * 4
        padded.append(line + b' ' * (400_000 - len(line) - 1) + b'\n')
        self.write(ACTIVE, b''.join(padded))
        self.assertEqual(server.TELEMETRY_FILE_BYTES, (self.folder / ACTIVE).stat().st_size)
        self.assertEqual(5, self.only_session(self.read())['api_requests'])
        self.assertEqual([], self.warnings)

    def test_an_open_failure_skips_the_file_without_the_raw_error(self):
        self.write(ACTIVE, [request_line()])
        with patch.object(Path, 'open', side_effect=OSError(RAW_FAILURE)):
            result = self.read()
        self.assertEqual([], result['sessions'])
        self.assertEqual(['telemetry/claude-code.jsonl: skipped'], self.warnings)

    def test_a_filesystem_error_while_guarding_a_file_skips_it(self):
        self.write(ACTIVE, [request_line()])
        with patch.object(Path, 'is_file', side_effect=OSError(RAW_FAILURE)):
            self.read()
        self.assertEqual(['telemetry/claude-code.jsonl: skipped'], self.warnings)
        self.assertNotIn('synthetic', ' '.join(self.warnings))


class TelemetryBadLineTests(TelemetryFixture):
    def bad_lines(self):
        deep = b'[' * 200_000 + b']' * 200_000
        valid = request_line(seconds=5)
        return {
            'line over one MiB': b'x' * (server.TELEMETRY_LINE_BYTES + 10),
            'invalid JSON': b'{not json',
            'invalid UTF-8': b'\xff\xfe{}',
            'NaN': json.dumps(valid).replace('0.005', 'NaN').encode(),
            'Infinity': json.dumps(valid).replace('0.005', 'Infinity').encode(),
            'float overflow': json.dumps(valid).replace('0.005', '1e999').encode(),
            'not an object': b'[1, 2]',
            'no resource key': b'{"other": 1}',
            'resourceLogs not a list': b'{"resourceLogs": {}}',
            'resource not an object': b'{"resourceLogs": [{"resource": 5}]}',
            'attribute entry not an object': b'{"resourceLogs": [{"resource": {"attributes": ["x"]}}]}',
            'attribute key not a string': b'{"resourceLogs": [{"resource": {"attributes": [{"key": 1, "value": {}}]}}]}',
            'attribute value not an object': b'{"resourceLogs": [{"resource": {"attributes": [{"key": "a", "value": 3}]}}]}',
            'deep nesting': deep,
        }

    def test_each_bad_line_adds_nothing_and_warns_once_while_good_lines_still_count(self):
        for name, bad in self.bad_lines().items():
            with self.subTest(name):
                self.warnings.clear()
                self.write(ACTIVE, encode([request_line(seconds=1)]) + bad + b'\n' + bad + b'\n' + encode([request_line(seconds=2)]))
                session = self.only_session(self.read())
                self.assertEqual(2, session['api_requests'])
                self.assertEqual([f'telemetry/claude-code.jsonl: {SKIPPED_LINES}'], self.warnings)

    def test_an_oversized_line_in_a_rotated_file_without_a_final_newline_warns_once(self):
        self.write(rotated_name(1), encode([request_line()]) + b'x' * (server.TELEMETRY_LINE_BYTES * 2 + 5))
        self.assertEqual(1, self.only_session(self.read())['api_requests'])
        self.assertEqual([f'telemetry/{rotated_name(1)}: {SKIPPED_LINES}'], self.warnings)

    def test_each_file_warns_at_most_once_for_its_own_bad_lines(self):
        self.write(rotated_name(1), b'{bad\n{bad\n')
        self.write(ACTIVE, b'{bad\n')
        self.read()
        self.assertEqual([f'telemetry/{rotated_name(1)}: {SKIPPED_LINES}', f'telemetry/{ACTIVE}: {SKIPPED_LINES}'], self.warnings)

    def test_malformed_values_make_the_whole_line_unreadable(self):
        cases = {
            'cost above the bound': request_line(cost=1e16),
            'cost negative': request_line(cost=-0.5),
            'cost boolean': request_line(cost=True),
            'cost not numeric text': log_line('api_request', extra=[attribute('cost_usd', ('stringValue', 'abc'))]),
            'tokens huge text': log_line('api_request', extra=[attribute('input_tokens', ('intValue', '9' * 400))]),
            'amount attribute of an unknown kind': log_line('api_request', extra=[attribute('cost_usd', ('boolValue', True))]),
            'no usable time': log_line('api_request', stamp=False),
            'active time without a value': active_line(None),
            'active time negative': active_line(-1.0),
            'active time not a number': active_line([1]),
            'data points not a list': {'resourceMetrics': [{'scopeMetrics': [{'metrics': [{'name': server.TELEMETRY_ACTIVE_TIME,
                                                                                         'sum': {'dataPoints': 'x'}}]}]}]},
        }
        cases['no usable time']['resourceLogs'][0]['scopeLogs'][0]['logRecords'][0].pop('timeUnixNano')
        for name, line in cases.items():
            with self.subTest(name):
                self.warnings.clear()
                self.write(ACTIVE, [line])
                self.assertEqual([], self.read()['sessions'])
                self.assertEqual([f'telemetry/claude-code.jsonl: {SKIPPED_LINES}'], self.warnings)

    def test_amounts_up_to_the_bound_are_accepted(self):
        self.write(ACTIVE, [request_line(cost=1e15, tokens=(1000000000000000, 0, 0))])
        session = self.only_session(self.read())
        self.assertEqual((1e15, 10**15), (session['cost_usd'], session['input_tokens']))
        self.assertEqual([], self.warnings)


class TelemetryUnterminatedLineTests(TelemetryFixture):
    def test_the_unterminated_last_line_of_the_active_file_is_ignored_silently(self):
        partial = json.dumps(request_line(seconds=9)).encode()
        self.write(ACTIVE, encode([request_line(seconds=1)]) + partial)
        self.assertEqual(1, self.only_session(self.read())['api_requests'])
        self.assertEqual([], self.warnings)

    def test_a_half_written_fragment_at_the_end_of_the_active_file_is_silent(self):
        self.write(ACTIVE, encode([request_line()]) + b'{"resourceLogs": [{"resour')
        self.assertEqual(1, self.only_session(self.read())['api_requests'])
        self.assertEqual([], self.warnings)

    def test_the_unterminated_last_line_of_a_rotated_file_is_parsed(self):
        self.write(rotated_name(1), encode([request_line(seconds=1)]) + json.dumps(request_line(seconds=2)).encode())
        self.assertEqual(2, self.only_session(self.read())['api_requests'])
        self.assertEqual([], self.warnings)

    def test_a_truncated_last_line_of_a_rotated_file_warns_once(self):
        self.write(rotated_name(1), encode([request_line()]) + b'{"resourceLogs": [')
        self.assertEqual(1, self.only_session(self.read())['api_requests'])
        self.assertEqual([f'telemetry/{rotated_name(1)}: {SKIPPED_LINES}'], self.warnings)


class TelemetryAggregationTests(TelemetryFixture):
    def test_one_session_is_totalled_across_events_and_files_with_rounding(self):
        self.write(rotated_name(1), [request_line(seconds=10, cost=0.00004, tokens=(1, 2, 3)), log_line('api_error', seconds=11)])
        self.write(ACTIVE, [
            request_line(seconds=20, cost=0.00004, tokens=(10, 20, 30)),
            tool_line('false', seconds=21), tool_line('true', seconds=22), log_line('tool_result', seconds=23),
            log_line('api_error', seconds=24),
            active_line(1.4, seconds=25), active_line(2, seconds=26, kind='asInt'),
        ])
        session = self.only_session(self.read())
        self.assertEqual({
            'host': 'claude-code', 'session_id': SESSION_A, 'project': 'probe', 'role': 'worker', 'worker': '2', 'api_requests': 2, 'api_errors': 2,
            'tool_results': 3, 'tool_failures': 1, 'input_tokens': 11, 'output_tokens': 22, 'cache_read_tokens': 33,
            'cost_usd': 0.0001, 'active_seconds': 3, 'last_event': '2026-12-02T10:57:49Z'}, session)

    def test_cost_is_rounded_to_four_places_and_active_time_to_whole_seconds(self):
        self.write(ACTIVE, [request_line(cost=0.123449), active_line(0.5, seconds=1), active_line(0.4, seconds=2)])
        session = self.only_session(self.read())
        self.assertEqual((0.1234, 1), (session['cost_usd'], session['active_seconds']))

    def test_only_a_success_value_of_false_counts_as_a_failed_tool(self):
        self.write(ACTIVE, [tool_line(value, seconds=index) for index, value in enumerate(('false', 'true', 'False', '', 'no'))])
        session = self.only_session(self.read())
        self.assertEqual((5, 1), (session['tool_results'], session['tool_failures']))

    def test_sessions_are_separated_by_session_id(self):
        self.write(ACTIVE, [request_line(SESSION_A, 1), request_line(SESSION_B, 2), request_line(SESSION_B, 3)])
        counts = {s['session_id']: s['api_requests'] for s in self.read()['sessions']}
        self.assertEqual({SESSION_A: 1, SESSION_B: 2}, counts)

    def test_events_with_a_session_id_that_is_not_a_canonical_uuid_are_ignored(self):
        bad_ids = ['not-a-uuid', SESSION_A.upper(), SESSION_A.replace('-', ''), '{' + SESSION_A + '}', '']
        self.write(ACTIVE, [request_line(session, index) for index, session in enumerate(bad_ids)] + [active_line(5, session='x')])
        self.assertEqual({'state': 'present', 'window': None, 'sessions': []}, self.read())
        self.assertEqual([], self.warnings)

    def test_other_events_and_other_metrics_are_ignored_without_a_warning(self):
        other_metric = active_line()
        other_metric['resourceMetrics'][0]['scopeMetrics'][0]['metrics'][0]['name'] = 'claude_code.cost.usage'
        self.write(ACTIVE, [log_line('user_prompt'), log_line('assistant_response'), other_metric, {'resourceLogs': []},
                            {'resourceLogs': [{'scopeLogs': [{'logRecords': [{'attributes': None}]}]}]}])
        self.assertEqual([], self.read()['sessions'])
        self.assertEqual([], self.warnings)

    def test_labels_come_from_the_resource_and_over_one_hundred_characters_become_null(self):
        long_text = 'p' * (server.TELEMETRY_LABEL_LENGTH + 1)
        self.write(ACTIVE, [request_line(identity=resource(project=long_text, role='r' * 100, worker=None))])
        session = self.only_session(self.read())
        self.assertEqual((None, 'r' * 100, None), (session['project'], session['role'], session['worker']))

    def test_a_label_missing_from_the_first_event_is_taken_from_a_later_one(self):
        self.write(ACTIVE, [request_line(seconds=1, identity={'attributes': []}), request_line(seconds=2)])
        session = self.only_session(self.read())
        self.assertEqual(('probe', 'worker', '2'), (session['project'], session['role'], session['worker']))

    def test_a_resource_without_attributes_gives_empty_labels(self):
        self.write(ACTIVE, [request_line(identity={}), request_line(seconds=1, identity={'attributes': None})])
        session = self.only_session(self.read())
        self.assertEqual((2, None, None, None), (session['api_requests'], session['project'], session['role'], session['worker']))

    def test_event_time_prefers_event_timestamp_and_converts_offsets_to_utc(self):
        record = log_line('api_error', extra=[])
        record['resourceLogs'][0]['scopeLogs'][0]['logRecords'][0]['attributes'][2]['value']['stringValue'] = '2026-12-02T12:30:05.250+02:00'
        self.write(ACTIVE, [record])
        self.assertEqual('2026-12-02T10:30:05Z', self.only_session(self.read())['last_event'])

    def test_event_time_falls_back_to_the_nanosecond_time_when_the_timestamp_is_not_usable(self):
        for stamp in ('not a time', '2026-12-02T10:00:00', None):
            with self.subTest(stamp=stamp):
                self.warnings.clear()
                record = log_line('api_error', stamp=False)
                if stamp is not None:
                    record['resourceLogs'][0]['scopeLogs'][0]['logRecords'][0]['attributes'].append(string('event.timestamp', stamp))
                self.write(ACTIVE, [record])
                self.assertEqual('2026-12-02T10:57:23Z', self.only_session(self.read())['last_event'])

    def test_a_timestamp_that_overflows_in_utc_conversion_uses_the_nanosecond_time_or_makes_the_line_unreadable(self):
        for stamp in ('0001-01-01T00:00:00+01:00', '9999-12-31T23:59:59-01:00'):
            with self.subTest(stamp=stamp, nano='valid'):
                self.warnings.clear()
                record = log_line('api_error', extra=[], stamp=False)
                record['resourceLogs'][0]['scopeLogs'][0]['logRecords'][0]['attributes'].append(string('event.timestamp', stamp))
                self.write(ACTIVE, [record])
                self.assertEqual('2026-12-02T10:57:23Z', self.only_session(self.read())['last_event'])
                self.assertEqual([], self.warnings)
            with self.subTest(stamp=stamp, nano='missing'):
                self.warnings.clear()
                record['resourceLogs'][0]['scopeLogs'][0]['logRecords'][0].pop('timeUnixNano')
                self.write(ACTIVE, [record])
                self.assertEqual([], self.read()['sessions'])
                self.assertEqual([f'telemetry/claude-code.jsonl: {SKIPPED_LINES}'], self.warnings)

    def test_a_nanosecond_time_that_is_not_a_decimal_string_leaves_the_line_unreadable(self):
        for nano in ('12x', 1796209043007000000, '9' * 21, '-5'):
            with self.subTest(nano=nano):
                self.warnings.clear()
                record = log_line('api_error', stamp=False)
                record['resourceLogs'][0]['scopeLogs'][0]['logRecords'][0]['timeUnixNano'] = nano
                self.write(ACTIVE, [record])
                self.assertEqual([], self.read()['sessions'])
                self.assertEqual([f'telemetry/claude-code.jsonl: {SKIPPED_LINES}'], self.warnings)

    def test_sessions_are_sorted_by_last_event_descending_then_session_id_ascending(self):
        ids = [str(uuid.UUID(int=n)) for n in (3, 1, 2, 4)]
        self.write(ACTIVE, [request_line(ids[0], 10), request_line(ids[1], 10), request_line(ids[2], 30), request_line(ids[3], 20)])
        order = [s['session_id'] for s in self.read()['sessions']]
        self.assertEqual([ids[2], ids[3], ids[1], ids[0]], order)

    def test_at_most_fifty_newest_sessions_are_returned_and_the_window_covers_all_events(self):
        ids = [str(uuid.UUID(int=n + 1)) for n in range(55)]
        self.write(ACTIVE, [request_line(session, index) for index, session in enumerate(ids)])
        result = self.read()
        self.assertEqual(list(reversed(ids[5:])), [s['session_id'] for s in result['sessions']])
        self.assertEqual({'from': '2026-12-02T10:57:23Z', 'to': '2026-12-02T10:58:17Z'}, result['window'])

    def test_the_window_is_the_minimum_and_maximum_event_time_including_active_time_points(self):
        self.write(ACTIVE, [request_line(seconds=30), active_line(1, seconds=5), active_line(1, seconds=90)])
        self.assertEqual({'from': '2026-12-02T10:57:28Z', 'to': '2026-12-02T10:58:53Z'}, self.read()['window'])

    def test_files_with_only_other_events_are_present_with_a_null_window(self):
        self.write(ACTIVE, [log_line('user_prompt')])
        self.assertEqual({'state': 'present', 'window': None, 'sessions': []}, self.read())


class TelemetryContentSafetyTests(TelemetryFixture):
    def test_identity_and_content_values_never_enter_the_payload(self):
        hostile = [string('user.email', EMAIL), string('user.id', EMAIL), string('user.account_uuid', EMAIL), string('prompt', PROMPT),
                   string('prompt_text', PROMPT), string('response', PROMPT), string('tool_parameters', PROMPT), string('error', PROMPT),
                   string('model', PROMPT), string('tool_name', PROMPT)]
        logs = request_line(extra=hostile, identity=resource(extra=hostile))
        logs['resourceLogs'][0]['scopeLogs'][0]['logRecords'][0]['body'] = {'stringValue': PROMPT}
        metric = active_line(identity=resource(extra=hostile))
        metric['resourceMetrics'][0]['scopeMetrics'][0]['metrics'][0]['sum']['dataPoints'][0]['attributes'].extend(hostile)
        self.write(ACTIVE, [logs, metric, log_line('user_prompt', extra=hostile)])
        payload = json.dumps(self.read())
        for secret in (EMAIL, PROMPT, 'user.email', 'account_uuid', 'tool_parameters'):
            with self.subTest(secret):
                self.assertNotIn(secret, payload)
        self.assertNotIn(PROMPT, json.dumps(self.warnings))

    def test_a_bad_line_warning_never_carries_the_line_content(self):
        self.write(ACTIVE, f'{{"prompt": "{PROMPT}" {EMAIL}\n'.encode())
        self.read()
        self.assertEqual([f'telemetry/claude-code.jsonl: {SKIPPED_LINES}'], self.warnings)

    def test_the_session_fields_are_exactly_the_contract_keys(self):
        self.write(ACTIVE, [request_line()])
        self.assertEqual({'host', 'session_id', 'project', 'role', 'worker', 'api_requests', 'api_errors', 'tool_results', 'tool_failures',
                          'input_tokens', 'output_tokens', 'cache_read_tokens', 'cost_usd', 'active_seconds', 'last_event'},
                         set(self.only_session(self.read())))


def codex_line(event, session=SESSION_A, extra=(), identity=None):
    line = log_line(event, session, extra=extra, identity=identity)
    record = line['resourceLogs'][0]['scopeLogs'][0]['logRecords'][0]
    record['attributes'][0] = string('conversation.id', session)
    return line


def copilot_line(name, session=SESSION_A, extra=(), status=0, identity=None):
    span = {'name': name, 'endTimeUnixNano': str(BASE_NANO),
            'attributes': [string('gen_ai.conversation.id', session), *extra],
            'status': {'code': status, 'message': RAW_FAILURE}}
    return {'resourceSpans': [{'resource': resource() if identity is None else identity,
                               'scopeSpans': [{'spans': [span]}]}]}


def number(key, value):
    return attribute(key, ('intValue', str(value)))


class MultiHostTelemetryTests(TelemetryFixture):
    def test_same_session_id_is_separate_per_host_and_only_provider_requests_count(self):
        self.write(ACTIVE, [request_line()])
        self.write('codex.jsonl', [
            codex_line('codex.websocket_request', extra=[attribute('success', ('boolValue', True))]),
            codex_line('codex.api_request', extra=[attribute('success', ('boolValue', False))]),
            codex_line('codex.sse_event', extra=[string('event.kind', 'response.completed'),
                                                number('input_token_count', 20), number('output_token_count', 5),
                                                number('cached_token_count', 0)]),
            codex_line('codex.turn_cost', extra=[attribute('usage.estimated_usd', ('doubleValue', 0.25))]),
            codex_line('codex.tool_result', extra=[string('success', 'false')]),
            codex_line('codex.websocket_connect'),
            codex_line('codex.sse_event', extra=[string('event.kind', 'response.delta'), number('input_token_count', 999)]),
        ])
        self.write('copilot.jsonl', [
            copilot_line('chat', extra=[number('gen_ai.usage.input_tokens', 30), number('gen_ai.usage.output_tokens', 8),
                                        number('gen_ai.usage.cache_read.input_tokens', 4)]),
            copilot_line('chat', status=2),
            copilot_line('execute_tool', status='STATUS_CODE_ERROR'),
            copilot_line('execute_tool', extra=[number('process.exit.code', 1)]),
            copilot_line('execute_tool', extra=[number('process.exit.code', 0)]),
            copilot_line('invoke_agent', extra=[number('gen_ai.usage.input_tokens', 999)]),
        ])
        rows = self.read()['sessions']
        self.assertEqual(3, len(rows))
        self.assertEqual({SESSION_A}, {row['session_id'] for row in rows})
        by_host = {row['host']: row for row in rows}
        fields = ('api_requests', 'api_errors', 'tool_results', 'tool_failures', 'input_tokens',
                  'output_tokens', 'cache_read_tokens', 'cost_usd', 'active_seconds')
        self.assertEqual((1, 0, 0, 0, 2, 168, 14725, 0.005, 0), tuple(by_host['claude-code'][k] for k in fields))
        self.assertEqual((2, 1, 1, 1, 20, 5, 0, 0.25, None), tuple(by_host['codex'][k] for k in fields))
        self.assertEqual((2, 1, 3, 2, 30, 8, 4, None, None), tuple(by_host['copilot'][k] for k in fields))
        self.assertEqual([], self.warnings)

    def test_missing_usage_and_attribution_are_null_not_zero_or_guessed(self):
        for host, line in (
            ('codex', codex_line('codex.websocket_request', identity={})),
            ('copilot', copilot_line('chat', identity={})),
        ):
            with self.subTest(host=host):
                self.write(host + '.jsonl', [line])
        rows = self.read()['sessions']
        self.assertEqual(2, len(rows))
        for row in rows:
            self.assertEqual((None,) * 8, tuple(row[k] for k in ('project', 'role', 'worker', 'input_tokens',
                                                                'output_tokens', 'cache_read_tokens', 'cost_usd', 'active_seconds')))
            self.assertEqual(1, row['api_requests'])

    def test_codex_http_status_fallback_and_unknown_outcomes(self):
        for extra, expected in (
            ([number('http.response.status_code', 503)], 1),
            ([number('http.response.status_code', 200)], 0),
            ([], None),
            ([number('http.response.status_code', 999)], None),
        ):
            with self.subTest(extra=extra):
                self.write('codex.jsonl', [codex_line('codex.api_request', extra=extra)])
                row = self.only_session(self.read())
                self.assertEqual((1, expected, None, None),
                                 tuple(row[k] for k in ('api_requests', 'api_errors', 'tool_results', 'tool_failures')))

    def test_missing_outcome_is_not_misrepresented_as_a_known_failure_total(self):
        for events in ([codex_line('codex.websocket_request'),
                        codex_line('codex.websocket_request', extra=[string('success', 'false')])],
                       [codex_line('codex.websocket_request', extra=[string('success', 'false')]),
                        codex_line('codex.websocket_request')]):
            self.write('codex.jsonl', events)
            row = self.only_session(self.read())
            self.assertEqual((2, None), (row['api_requests'], row['api_errors']))

    def test_newest_seven_rotations_and_active_tail_are_independent_per_host(self):
        for host, event in (('claude-code', request_line()), ('codex', codex_line('codex.websocket_request')),
                            ('copilot', copilot_line('chat'))):
            for index in range(9):
                self.write(rotated_name(index).replace('claude-code', host), json.dumps(event).encode())
            self.write(host + '.jsonl', encode([event]) + json.dumps(event).encode())
        self.assertEqual({'claude-code': 8, 'codex': 8, 'copilot': 8},
                         {row['host']: row['api_requests'] for row in self.read()['sessions']})
        self.assertEqual([], self.warnings)

    def test_unknown_events_and_ids_are_ignored_and_malformed_lines_warn_per_file(self):
        self.write('codex.jsonl', encode([codex_line('codex.user_prompt'), codex_line('codex.api_request', session=''),
                                          codex_line('codex.websocket_request')]) + b'{bad\n')
        self.write('copilot.jsonl', encode([copilot_line('invoke_agent'), copilot_line('chat', session=''),
                                            copilot_line('chat')]) + b'{"resourceSpans":[null]}\n')
        self.write('unknown.jsonl', [request_line(SESSION_B)])
        self.assertEqual({'codex': 1, 'copilot': 1},
                         {row['host']: row['api_requests'] for row in self.read()['sessions']})
        self.assertEqual([f'telemetry/{host}.jsonl: {SKIPPED_LINES}' for host in ('codex', 'copilot')], self.warnings)

    def test_private_content_is_not_projected_from_new_hosts(self):
        hostile = [string('user.email', EMAIL), string('prompt', PROMPT), string('gen_ai.tool.name', RAW_FAILURE)]
        self.write('codex.jsonl', [codex_line('codex.tool_result', extra=hostile, identity=resource(extra=hostile))])
        self.write('copilot.jsonl', [copilot_line('execute_tool', extra=hostile, identity=resource(extra=hostile))])
        result = self.read()
        self.assertEqual(2, len(result['sessions']))
        self.assertTrue(all(row['tool_results'] == 1 for row in result['sessions']))
        for private in (EMAIL, PROMPT, RAW_FAILURE, 'gen_ai.tool.name'):
            self.assertNotIn(private, json.dumps(result))
        self.assertEqual([], self.warnings)


class TelemetryEndpointTests(TelemetryFixture):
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
        environment = patch.dict(os.environ, {'MAILBOX_ROOT': str(self.root)})
        environment.start()
        self.addCleanup(environment.stop)
        return conn

    def tree_state(self):
        return {str(path.relative_to(self.root)): (path.stat().st_mtime_ns, path.read_bytes() if path.is_file() else None)
                for path in sorted(self.root.rglob('*'))}

    def test_the_dashboard_endpoint_serves_the_telemetry_summary_and_leaves_the_tree_unchanged(self):
        self.write(ACTIVE, encode([request_line()]) + b'{bad\n')
        self.write(rotated_name(1), [tool_line('false')])
        before = self.tree_state()
        conn = self.serve()
        conn.request('GET', '/api/dashboard')
        response = conn.getresponse()
        body = json.loads(response.read())
        self.assertEqual(200, response.status)
        telemetry = body['factory_health']['telemetry']
        self.assertEqual(('present', 1), (telemetry['state'], len(telemetry['sessions'])))
        self.assertEqual(SESSION_A, telemetry['sessions'][0]['session_id'])
        self.assertEqual(before, self.tree_state())

    def test_corrupt_telemetry_never_turns_the_dashboard_into_a_server_error(self):
        overflow = log_line('api_error', stamp=False)
        overflow['resourceLogs'][0]['scopeLogs'][0]['logRecords'][0]['attributes'].append(string('event.timestamp', '0001-01-01T00:00:00+01:00'))
        overflow['resourceLogs'][0]['scopeLogs'][0]['logRecords'][0].pop('timeUnixNano')
        self.write(ACTIVE, b'\xff' * 100 + b'\n' + b'[' * 100_000 + b'\n' + encode([overflow]))
        conn = self.serve()
        conn.request('GET', '/api/dashboard')
        response = conn.getresponse()
        body = json.loads(response.read())
        self.assertEqual(200, response.status)
        self.assertIn(f'telemetry/claude-code.jsonl: {SKIPPED_LINES}', body['warnings'])

    def test_mutating_methods_stay_read_only_and_leave_the_telemetry_tree_byte_identical(self):
        self.write(ACTIVE, [request_line()])
        before = self.tree_state()
        conn = self.serve()
        for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            with self.subTest(method=method):
                conn.request(method, '/api/dashboard', body=b'{"x": 1}')
                response = conn.getresponse()
                self.assertEqual((405, 'read_only'), (response.status, json.loads(response.read())['error']['code']))
        self.assertEqual(before, self.tree_state())

    def test_the_served_page_holds_the_telemetry_panel_inside_the_health_view(self):
        conn = self.serve()
        conn.request('GET', '/')
        response = conn.getresponse()
        page = response.read().decode()
        health_view = page[page.index('id="view-health"'):]
        self.assertEqual(1, page.count('id="health-telemetry"'))
        self.assertEqual(1, page.count('id="health-telemetry-body"'))
        self.assertIn('id="health-telemetry"', health_view)
        self.assertIn('<h2>Agent telemetry</h2>', health_view)
        self.assertLess(health_view.index('id="health-incidents-resolved"'), health_view.index('id="health-telemetry"'))


if __name__ == '__main__':
    unittest.main()

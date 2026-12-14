"""Read-only mailbox projection. No Jira access and no writes to mailbox data."""
import json
import logging
import math
import os
import re
import signal
import socket
import stat
import sys
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import ThreadingUnixStreamServer
from urllib.parse import parse_qsl, urlencode, urlsplit

from dependency_graph import build_graph
from delivery_process import CLOSED_TASK_STATUSES, STAGES, TERMINAL_TASK_STATUSES as TERMINAL_OWNED_STATUSES, project_delivery

ROOT = Path(__file__).parent
logger = logging.getLogger('dashboard')
UNITY_BUILD_FILES = {'/unity/Build/unity.loader.js': ('unity/Build/unity.loader.js', 'text/javascript; charset=utf-8'),
                     '/unity/Build/unity.framework.js': ('unity/Build/unity.framework.js', 'text/javascript; charset=utf-8'),
                     '/unity/Build/unity.wasm': ('unity/Build/unity.wasm', 'application/wasm'),
                     '/unity/Build/unity.data': ('unity/Build/unity.data', 'application/octet-stream')}
STATUSES = ('pending', 'in_progress', 'blocked', 'awaiting_verification', 'verified_done', 'deferred')


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def records(value, field):
    """Accept documented list, wrapped list or keyed-object snapshot formats."""
    if isinstance(value, dict):
        value = value.get(field, value)
        if isinstance(value, dict):
            return [dict(v, **({'key': k} if 'key' not in v else {})) for k, v in value.items() if isinstance(v, dict)]
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def strings(value):
    if isinstance(value, str):
        return [value]
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


TEAM_ALIASES = {'be': 'BE', 'backend': 'BE', 'back-end': 'BE',
                'fe': 'FE', 'frontend': 'FE', 'front-end': 'FE',
                'qa': 'QA', 'quality assurance': 'QA'}
PROJECT_TEAMS = {'frontend': ['FE'], 'geowealth': ['BE'], 'admin-center': ['BE'],
                 'identity-service': ['BE'], 'user-context': ['BE']}


def explicit_teams(record):
    value = record.get('teams', record.get('team'))
    if not isinstance(value, (str, list)):
        return None
    return sorted({TEAM_ALIASES[v.strip().lower()] for v in strings(value)
                   if v.strip().lower() in TEAM_ALIASES})


def title_teams(record):
    title = str(record.get('title', record.get('summary', ''))).strip()
    if re.search(r'\b(?:tests?|testing|qa|quality[ -]assurance)\b', title, re.I):
        return ['QA']
    if re.match(r'^\[?(?:UI|FE|frontend|front-end)\b', title, re.I):
        return ['FE']
    if re.match(r'^\[?(?:DEV|BE|backend|back-end)\b', title, re.I):
        return ['BE']
    return None


def record_teams(record, fallback):
    explicit = explicit_teams(record)
    return explicit if explicit is not None else title_teams(record) or fallback


class UnreadableRecord(Exception):
    """A mailbox file the guarded reader refuses; the message is a code-written reason."""


def reject_non_finite(literal):
    raise UnreadableRecord('Non-finite JSON number: ' + literal)


def finite_float(literal):
    value = float(literal)
    if not math.isfinite(value):
        reject_non_finite(literal)
    return value


def finite_int(literal):
    finite_float(literal)
    return int(literal)


def load_guarded_json(root, path):
    try:
        if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink():
            raise UnreadableRecord('symlink/outside data root')
        if path.stat().st_size > 4_000_000:
            raise UnreadableRecord('exceeds 4 MB limit')
        return json.loads(path.read_text(encoding='utf-8'), parse_constant=reject_non_finite, parse_float=finite_float, parse_int=finite_int)
    except OSError:
        raise UnreadableRecord('unreadable file') from None
    except ValueError:
        raise UnreadableRecord('invalid JSON') from None


def record_label(root, path):
    try:
        return str(path.relative_to(root))
    except ValueError:
        return path.name


def read_json(root, path, warnings):
    try:
        return load_guarded_json(root, path)
    except UnreadableRecord as rejection:
        warnings.append(f'{record_label(root, path)}: {rejection}')
        return None


def task_link_fields(data, source, warnings):
    """Task issue_key, epic_key and status as projected; malformed values are reported, never raised."""
    fields = {'issue_key': data.get('issue_key'), 'epic_key': data.get('epic_key'), 'status': data.get('status', 'pending')}
    if not isinstance(fields['issue_key'], (str, list, type(None))):
        warnings.append(f'{source}: invalid issue_key ignored')
        fields['issue_key'] = None
    if not isinstance(fields['epic_key'], (str, type(None))):
        warnings.append(f'{source}: invalid epic_key ignored')
        fields['epic_key'] = None
    if not isinstance(fields['status'], str):
        warnings.append(f'{source}: invalid task status ignored')
        fields['status'] = 'unknown'
    return fields


def withhold_duplicate_task_evidence(tasks, warnings):
    """A task id found in several records has no trustworthy completion evidence, whatever the file order."""
    sources = {}
    for task in tasks:
        sources.setdefault(task['id'], []).append(task['source'])
    duplicated = {task_id for task_id, found_in in sources.items() if len(found_in) > 1}
    for task_id in sorted(duplicated):
        warnings.append(f"{task_id}: duplicate task identity in {', '.join(sorted(sources[task_id]))}; completion evidence ignored")
    for task in tasks:
        if task['id'] in duplicated:
            task['evidenced'] = False


def read_scope(root, folder, warnings):
    """The epic scope object, `{}` when the file is absent, `None` after a warning when it is not an object."""
    path = folder / 'scope.json'
    if not path.exists():
        return {}
    try:
        scope = load_guarded_json(root, path)
    except UnreadableRecord as rejection:
        warnings.append(f'{record_label(root, path)}: {rejection}')
        return None
    if isinstance(scope, dict):
        return scope
    warnings.append(f'{path.relative_to(root)}: scope is not a JSON object')
    return None


def task_delivery_stage(root, task_id, warnings):
    """Process stage of a task from its orchestrator-owned deliveries/<task-id>.json record."""
    if Path(task_id).name != task_id:
        return 'unknown'
    path = root / 'deliveries' / f'{task_id}.json'
    if not path.is_file():
        return 'unknown'
    data = read_json(root, path, warnings)
    stage = data.get('delivery_stage') if isinstance(data, dict) else None
    if stage not in STAGES:
        warnings.append(f'{path.relative_to(root)}: unsupported or missing delivery_stage')
        return 'unknown'
    return stage


def reported_estimate_hours(record):
    """`codex_estimate_hours` is the original name of the host-neutral `agent_estimate_hours`."""
    return estimate_range(record.get('agent_estimate_hours')) or estimate_range(record.get('codex_estimate_hours'))


def original_estimate_hours(record):
    """The Jira original estimate, which an import records as `estimate: {value, unit: "hours"}`."""
    estimate = record.get('estimate')
    if isinstance(estimate, dict) and estimate.get('unit') == 'hours' and number(estimate.get('value')):
        return estimate['value']
    return None


def worked_so_far(root, warnings):
    """Hours the agents worked per issue and when they were measured (`jira_sync.py worked`)."""
    path = root / 'jira-sync' / 'worked-so-far.json'
    snapshot = read_json(root, path, warnings) if path.exists() else None
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    seconds = snapshot.get('worked_seconds')
    hours = {key: round(value / 3600, 2) for key, value in seconds.items() if number(value)} if isinstance(seconds, dict) else {}
    return {'measured_at': snapshot.get('measured_at') if isinstance(snapshot.get('measured_at'), str) else None, 'hours': hours}


def estimate_range(value):
    if isinstance(value, dict) and all(number(value.get(k)) for k in ('low', 'likely', 'high')):
        if value['low'] <= value['likely'] <= value['high']:
            return {k: value[k] for k in ('low', 'likely', 'high')}
    return None


def evidence(value):
    return bool(value.get('evidence') or value.get('acceptance_criterion_evidence') or value.get('acceptance_criteria_evidence'))


def evidence_refs(record):
    """Preserve strings in structured worker evidence as well as path lists."""
    pending = [record.get(key) for key in ('evidence', 'acceptance_criterion_evidence', 'acceptance_criteria_evidence')]
    result = []
    while pending:
        value = pending.pop()
        if isinstance(value, str) and value.strip():
            result.append(value)
        elif isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return sorted(set(result))


def verification_passed(value):
    verification = value.get('verification', value.get('verification_outcome'))
    if isinstance(verification, dict):
        verification = verification.get('outcome', verification.get('status'))
    return verification in ('passed', 'verified', 'pass') and evidence(value)


OVERFLOW_WARNING = 'Estimate or measured-hour totals exceed the supported number range; the affected totals are unavailable'


def rounded_range(sums):
    """Rounded low/likely/high sums, or None when any of the three is not finite."""
    return {k: round(v, 2) for k, v in sums.items()} if all(math.isfinite(v) for v in sums.values()) else None


def within_float_range(hours):
    """Exact for integers of any size, unlike math.isfinite, which converts them to float."""
    return abs(hours) <= sys.float_info.max


def rounded_hours_total(hours):
    """Rounded sum of measured hours, or None when the sum is beyond the float range."""
    try:
        total = sum(hours)
    except OverflowError:
        # An exact integer running total beyond the float range met a decimal; every value is >= 0, so the sum is beyond the range.
        return None
    return round(total, 2) if within_float_range(total) else None


def has_overflowed_total(progress):
    return ((progress['known_issues'] > 0 and (progress['estimate'] is None or progress['remaining_estimate'] is None))
            or (progress['measured_issues'] > 0 and progress['actual_machine_hours'] is None))


def has_overflowed_allocation(project):
    return bool(project['issue_keys']) and project['allocated_estimate'] is None


def has_overflowed_totals(totals, epics, projects):
    return (has_overflowed_total(totals)
            or any(has_overflowed_total(e['progress']) for e in epics)
            or any(has_overflowed_total(p['progress']) or has_overflowed_allocation(p) for p in projects))


def metrics(issues, complete, model):
    counts = Counter(i['local_status'] for i in issues)
    total = len(issues)
    verified = sum(i['verified'] for i in issues)
    totals = {k: 0.0 for k in ('low', 'likely', 'high')}
    remaining = totals.copy()
    actuals = []
    for issue in issues:
        estimate = issue['estimate'] or {k: model[k] * model['review_multiplier'] for k in totals}
        for key in totals:
            totals[key] += estimate[key]
            if not issue['verified']:
                remaining[key] += estimate[key]
        if issue['actual_machine_hours'] is not None:
            actuals.append(issue['actual_machine_hours'])
    return {'known_issues': total, 'verified_issues': verified, 'status_counts': dict(counts),
            'scope_complete': complete, 'percent': round(100 * verified / total, 1) if complete and total else None,
            'estimate': rounded_range(totals) if total else None,
            'remaining_estimate': rounded_range(remaining) if total else None,
            'estimate_basis': 'Complete enumerated issue scope' if complete and total else 'Known issue subset only; full estimate unavailable',
            'explicit_estimates': sum(i['estimate'] is not None for i in issues),
            'actual_machine_hours': rounded_hours_total(actuals) if actuals else None, 'measured_issues': len(actuals)}


MISSED_ROUNDS_THRESHOLD = 4
MISSED_ROUNDS_CAP = 96
SLOT_FORMAT = '%Y-%m-%dT%H:%M:00Z'
SLOT_LENGTH = timedelta(minutes=15)
FRESH_TICK_WINDOW = timedelta(minutes=30)
TICK_FILE_LIMIT = MISSED_ROUNDS_CAP + 1
RESOLVED_INCIDENT_LIMIT = 50
INCIDENT_LOCK_NAME = '.lock'
INCIDENT_SLOT_FIELDS = ('first_seen', 'anomaly_since')
RESOLVED_SLOT_FIELDS = ('last_seen', 'resolved_at')


def utc_now():
    return datetime.now(timezone.utc)


def floor_to_slot(moment):
    return moment.replace(minute=moment.minute - moment.minute % 15, second=0, microsecond=0)


def parse_slot(text):
    """The UTC moment of a 15-minute aligned slot string, or None."""
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.strptime(text, SLOT_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return moment if moment == floor_to_slot(moment) else None


def is_canonical_uuid(value):
    if not isinstance(value, str):
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def incident_item(record, incident_id, record_type, slot_fields, inherited=None):
    """The validated fields of an incident record, or None when it is malformed.

    `inherited` holds the cause and evidence for a record that does not carry them itself."""
    if not isinstance(record, dict) or record.get('id') != incident_id or record.get('type') != record_type:
        return None
    if any(parse_slot(record.get(name)) is None for name in slot_fields):
        return None
    own = {name: record[name] for name in ('cause', 'evidence') if name in record}
    cause_and_evidence = {**(inherited or {}), **own}
    evidence = cause_and_evidence.get('evidence')
    if not isinstance(evidence, list) or not all(isinstance(path, str) for path in evidence):
        return None
    if not isinstance(cause_and_evidence.get('cause'), str):
        return None
    if not all(isinstance(record.get(name), str) for name in ('detector', 'subject')):
        return None
    item = {name: record[name] for name in ('id', 'detector', 'subject', *slot_fields)}
    item.update(cause_and_evidence)
    if record_type == 'incident_resolved':
        minutes = record.get('duration_minutes')
        if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes < 0:
            return None
        item['duration_minutes'] = minutes
    return item


def is_bare_file_stem(value):
    return isinstance(value, str) and value not in ('', '.', '..') and not set(value) & {'/', '\\', '\0'}


def missing_workers(collect):
    """The (project, session_id) pairs a tick's collect lists as missing, or None when it is unreadable."""
    missing = collect.get('missing') if isinstance(collect, dict) else None
    if not isinstance(missing, list):
        return None
    return {(entry['project'], entry['session_id']) for entry in missing if is_missing_entry(entry)}


def is_missing_entry(entry):
    return isinstance(entry, dict) and isinstance(entry.get('project'), str) and isinstance(entry.get('session_id'), str)


def count_missed_rounds(ticks, worker):
    """Consecutive slots, newest collected first, in which the worker is missing (rule M), capped."""
    if not ticks:
        return 0
    slot, missed = max(ticks), 0
    while missed < MISSED_ROUNDS_CAP:
        holders = ticks.get(slot)
        if holders is None or len(holders) != 1 or holders[0] is None or worker not in holders[0]:
            break
        missed += 1
        slot -= SLOT_LENGTH
    return missed


def newest_slot_is_fresh(newest_slot):
    return newest_slot >= floor_to_slot(utc_now()) - FRESH_TICK_WINDOW


def heartbeat(slots):
    """fresh, stale or absent, with the newest slot, for the slots one heartbeat source reported."""
    newest = max(slots, default=None)
    if newest is None:
        return {'state': 'absent', 'newest_slot': None}
    return {'state': 'fresh' if newest_slot_is_fresh(newest) else 'stale', 'newest_slot': newest.strftime(SLOT_FORMAT)}


def orphaned_task_entries(tasks):
    return sorted(({'task_id': task['id'], 'project': task['project']} for task in tasks if task.get('orphan_risk') == {'reason': 'orphaned'}),
                  key=lambda entry: (entry['project'], entry['task_id']))


class OrphanRiskReader:
    """Reads, lazily and once, the records that decide a task's orphan_risk."""

    def __init__(self, root, warnings):
        self.root, self.warnings = root, warnings
        self._workers = None
        self._ticks = None

    def risk(self, task):
        task_id = task['id']
        if not is_bare_file_stem(task_id):
            return None
        if self.has_orphan_record(task_id):
            return {'reason': 'orphaned'}
        if task['status'] in TERMINAL_OWNED_STATUSES:
            return None
        missed = self.owner_missed_rounds(task)
        if missed >= MISSED_ROUNDS_THRESHOLD and self.ticks_are_fresh():
            return {'reason': 'owner_unresponsive', 'missed_rounds': missed}
        return None

    def has_orphan_record(self, task_id):
        path = self.root / 'orphans' / f'{task_id}.json'
        return os.path.lexists(path) and isinstance(read_json(self.root, path, self.warnings), dict)

    def owner_ids(self, task):
        lock = self.root / Path(task['source']).with_suffix('.lock')
        if os.path.lexists(lock):
            return self.lock_owner_ids(lock)
        return [value for value in (task.get('owner_session_id'), task.get('owner')) if isinstance(value, str) and value]

    def lock_owner_ids(self, lock):
        if lock.is_symlink():
            self.warnings.append(f'{record_label(self.root, lock)}: symlink/outside data root')
            return []
        owner_file = lock / 'owner.json'
        if not os.path.lexists(owner_file):
            return []
        owner = read_json(self.root, owner_file, self.warnings)
        session_id = owner.get('owner_session_id') if isinstance(owner, dict) else None
        return [session_id] if isinstance(session_id, str) and session_id else []

    def owner_missed_rounds(self, task):
        owner_ids = set(self.owner_ids(task))
        if not owner_ids:
            return 0
        return max((count_missed_rounds(self.tick_index(), worker) for worker, ids in self.worker_registrations()
                    if owner_ids & ids), default=0)

    def ticks_are_fresh(self):
        ticks = self.tick_index()
        return bool(ticks) and newest_slot_is_fresh(max(ticks))

    def factory_health(self, tasks):
        status_runner = heartbeat(self.tick_index())
        return {'status_runner': status_runner, 'watcher': heartbeat(self.watcher_slots()),
                'unresponsive_workers': self.unresponsive_workers() if status_runner['state'] == 'fresh' else [],
                'orphaned_tasks': orphaned_task_entries(tasks), 'incidents': self.incidents(),
                'telemetry': TelemetryReader(self.root, self.warnings).read()}

    def incidents(self):
        """Open and recently resolved incidents read from incidents/<uuid>/opened.json and resolved.json."""
        folder = self.root / 'incidents'
        if not os.path.lexists(folder):
            return {'open': [], 'resolved': []}
        try:
            directories = sorted(path for path in folder.iterdir() if path.name != INCIDENT_LOCK_NAME)
        except OSError:
            self.warnings.append(f'{record_label(self.root, folder)}: unreadable directory')
            return {'open': [], 'resolved': []}
        found = [item for item in map(self.incident_in, directories) if item]
        opened = sorted((item for kind, item in found if kind == 'open'), key=lambda item: (item['first_seen'], item['id']), reverse=True)
        resolved = sorted((item for kind, item in found if kind == 'resolved'), key=lambda item: (item['resolved_at'], item['id']), reverse=True)
        return {'open': opened, 'resolved': resolved[:RESOLVED_INCIDENT_LIMIT]}

    def incident_in(self, directory):
        """('open' | 'resolved', item) for one incident directory, or None with a warning when it is unusable."""
        label = record_label(self.root, directory)
        if not is_canonical_uuid(directory.name) or directory.is_symlink() or not directory.is_dir():
            self.warnings.append(f'{label}: not an incident directory')
            return None
        opened_path, resolved_path = directory / 'opened.json', directory / 'resolved.json'
        if not os.path.lexists(opened_path):
            if os.path.lexists(resolved_path):
                self.warnings.append(f'{label}: resolved incident without an opened record')
            return None
        opened = incident_item(read_json(self.root, opened_path, self.warnings), directory.name, 'incident_opened', INCIDENT_SLOT_FIELDS)
        if opened is None:
            self.warnings.append(f'{record_label(self.root, opened_path)}: invalid incident record')
            return None
        if not os.path.lexists(resolved_path):
            return 'open', opened
        resolved = incident_item(read_json(self.root, resolved_path, self.warnings), directory.name, 'incident_resolved',
                                 (*INCIDENT_SLOT_FIELDS, *RESOLVED_SLOT_FIELDS),
                                 inherited={name: opened[name] for name in ('cause', 'evidence')})
        if resolved is None:
            self.warnings.append(f'{record_label(self.root, resolved_path)}: invalid incident record')
            return None
        return 'resolved', resolved

    def watcher_slots(self):
        slots = (parse_slot(record.get('slot')) for _, record in self.json_paths_and_records('watch-runs', TICK_FILE_LIMIT)
                 if isinstance(record, dict))
        return [slot for slot in slots if slot is not None]

    def unresponsive_workers(self):
        entries = ({'project': project, 'session_id': endpoint, 'missed_rounds': count_missed_rounds(self.tick_index(), worker)}
                   for worker, _ in self.worker_registrations() for project, endpoint in [worker])
        return sorted((entry for entry in entries if entry['missed_rounds'] >= MISSED_ROUNDS_THRESHOLD),
                      key=lambda entry: (entry['project'], entry['session_id']))

    def worker_registrations(self):
        """(project, endpoint) and the registration IDs of every current worker registration."""
        if self._workers is None:
            self._workers = [self.worker_registration(record) for record in self.json_records('sessions', None)]
            self._workers = [worker for worker in self._workers if worker]
        return self._workers

    @staticmethod
    def worker_registration(record):
        if not isinstance(record, dict) or record.get('role') != 'worker' or not isinstance(record.get('project'), str):
            return None
        ids = {value for value in (record.get('session_id'), record.get('agent_id')) if isinstance(value, str) and value}
        endpoint = record.get('session_id') or record.get('agent_id')
        return ((record['project'], endpoint), ids) if ids and isinstance(endpoint, str) else None

    def tick_index(self):
        """Tick collects by slot, read newest file first; an unreadable collect is kept as None."""
        if self._ticks is None:
            self._ticks = {}
            for path, record in self.json_paths_and_records('status-rounds', TICK_FILE_LIMIT):
                self.index_tick(path, record)
        return self._ticks

    def index_tick(self, path, record):
        collect = record.get('collect') if isinstance(record, dict) and record.get('type') == 'status_round_tick' else None
        slot = parse_slot(collect.get('slot')) if isinstance(collect, dict) else None
        if slot is not None:
            missing = missing_workers(collect)
            if missing is None or not all(is_missing_entry(entry) for entry in collect['missing']):
                self.warnings.append(f'{record_label(self.root, path)}: invalid missing entries')
            self._ticks.setdefault(slot, []).append(missing)

    def json_records(self, folder_name, newest_limit):
        return (record for _, record in self.json_paths_and_records(folder_name, newest_limit))

    def json_paths_and_records(self, folder_name, newest_limit):
        """(path, record) of root/<folder_name>/*.json: name order, or newest name first when newest_limit is set."""
        folder = self.root / folder_name
        if not os.path.lexists(folder):
            return
        try:
            paths = sorted((path for path in folder.iterdir() if path.suffix == '.json'), reverse=newest_limit is not None)
        except OSError:
            self.warnings.append(f'{record_label(self.root, folder)}: unreadable directory')
            return
        for path in paths[:newest_limit]:
            yield path, read_json(self.root, path, self.warnings)


TELEMETRY_FOLDER = 'telemetry'
TELEMETRY_ACTIVE_NAME = 'claude-code.jsonl'
TELEMETRY_ROTATED_NAME = re.compile(r'claude-code-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}\.\d{3}\.jsonl', re.ASCII)
TELEMETRY_ROTATED_LIMIT = 7
TELEMETRY_FILE_BYTES = 4_000_000
TELEMETRY_LINE_BYTES = 1_048_576
TELEMETRY_SESSION_LIMIT = 50
TELEMETRY_LABEL_LENGTH = 100
TELEMETRY_VALUE_LIMIT = 1e15
TELEMETRY_EVENTS = frozenset({'api_request', 'api_error', 'tool_result'})
TELEMETRY_ACTIVE_TIME = 'claude_code.active_time.total'
TELEMETRY_ATTRIBUTES = frozenset({'mailbox.project', 'mailbox.role', 'mailbox.worker', 'session.id', 'event.name', 'event.timestamp',
                                  'cost_usd', 'input_tokens', 'output_tokens', 'cache_read_tokens', 'success'})
TELEMETRY_TIME_FORMAT = '%Y-%m-%dT%H:%M:%SZ'
TELEMETRY_SKIPPED = 'skipped'
TELEMETRY_BAD_LINES = 'unreadable lines skipped'


def absent_telemetry():
    return {'state': 'absent', 'window': None, 'sessions': []}


class TelemetryLineError(ValueError):
    """A telemetry line whose shape is not the verified OTLP JSON shape; carries no record content."""


def telemetry_list(value):
    if value is None:
        return []
    if not isinstance(value, list):
        raise TelemetryLineError
    return value


def telemetry_object(value):
    if not isinstance(value, dict):
        raise TelemetryLineError
    return value


def telemetry_attributes(raw):
    """The wanted attributes of an OTLP key/value list, as their raw value objects."""
    found = {}
    for entry in telemetry_list(raw):
        entry = telemetry_object(entry)
        if not isinstance(entry.get('key'), str):
            raise TelemetryLineError
        value = telemetry_object(entry.get('value'))
        if entry['key'] in TELEMETRY_ATTRIBUTES:
            found[entry['key']] = value
    return found


def telemetry_text(value):
    text = value.get('stringValue') if value else None
    return text if isinstance(text, str) else None


def telemetry_label(value):
    text = telemetry_text(value)
    return text if text is not None and len(text) <= TELEMETRY_LABEL_LENGTH else None


def telemetry_amount(raw):
    """A finite number >= 0 from a number or numeric string; anything else is a malformed line."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise TelemetryLineError
    try:
        amount = float(raw)
    except (ValueError, OverflowError):
        raise TelemetryLineError from None
    if not 0 <= amount <= TELEMETRY_VALUE_LIMIT:
        raise TelemetryLineError
    return amount


def telemetry_attribute_amount(value):
    """The amount of an attribute value object, 0 when the attribute is absent."""
    if value is None:
        return 0.0
    for kind in ('intValue', 'doubleValue', 'stringValue'):
        if kind in value:
            return telemetry_amount(value[kind])
    raise TelemetryLineError


def telemetry_nano_time(raw):
    if not isinstance(raw, str) or not raw.isascii() or not raw.isdigit() or len(raw) > 20:
        return None
    try:
        return datetime.fromtimestamp(int(raw) // 1_000_000_000, timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def telemetry_iso_time(text):
    try:
        moment = datetime.fromisoformat(text)
        return moment.astimezone(timezone.utc) if moment.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


def telemetry_moment(timestamp_text, nano_text):
    """The UTC moment of event.timestamp, else of timeUnixNano; a line with neither is malformed."""
    moment = telemetry_iso_time(timestamp_text) or telemetry_nano_time(nano_text)
    if moment is None:
        raise TelemetryLineError
    return moment


def telemetry_identity(resource):
    attributes = telemetry_attributes(telemetry_object(resource).get('attributes') if resource else None)
    return {'project': telemetry_label(attributes.get('mailbox.project')), 'role': telemetry_label(attributes.get('mailbox.role')),
            'worker': telemetry_label(attributes.get('mailbox.worker'))}


def telemetry_session_id(attributes):
    session_id = telemetry_text(attributes.get('session.id'))
    return session_id if is_canonical_uuid(session_id) else None


def telemetry_log_event(identity, record):
    """One api_request, api_error or tool_result as a plain event, or None for any other record."""
    record = telemetry_object(record)
    attributes = telemetry_attributes(record.get('attributes'))
    name = telemetry_text(attributes.get('event.name'))
    session_id = telemetry_session_id(attributes)
    if name not in TELEMETRY_EVENTS or session_id is None:
        return None
    return {**identity, 'session_id': session_id, 'name': name,
            'moment': telemetry_moment(telemetry_text(attributes.get('event.timestamp')), record.get('timeUnixNano')),
            'cost_usd': telemetry_attribute_amount(attributes.get('cost_usd')),
            'input_tokens': int(telemetry_attribute_amount(attributes.get('input_tokens'))),
            'output_tokens': int(telemetry_attribute_amount(attributes.get('output_tokens'))),
            'cache_read_tokens': int(telemetry_attribute_amount(attributes.get('cache_read_tokens'))),
            'failed': telemetry_text(attributes.get('success')) == 'false'}


def telemetry_active_event(identity, point):
    point = telemetry_object(point)
    session_id = telemetry_session_id(telemetry_attributes(point.get('attributes')))
    if session_id is None:
        return None
    seconds = point['asDouble'] if 'asDouble' in point else point.get('asInt')
    return {**identity, 'session_id': session_id, 'name': 'active_time', 'moment': telemetry_moment(None, point.get('timeUnixNano')),
            'active_seconds': telemetry_amount(seconds)}


def telemetry_log_events(record):
    for resource_log in telemetry_list(record.get('resourceLogs')):
        identity = telemetry_identity(telemetry_object(resource_log).get('resource'))
        for scope in telemetry_list(resource_log.get('scopeLogs')):
            for log_record in telemetry_list(telemetry_object(scope).get('logRecords')):
                yield telemetry_log_event(identity, log_record)


def telemetry_metric_events(record):
    for resource_metric in telemetry_list(record.get('resourceMetrics')):
        identity = telemetry_identity(telemetry_object(resource_metric).get('resource'))
        for scope in telemetry_list(resource_metric.get('scopeMetrics')):
            for metric in telemetry_list(telemetry_object(scope).get('metrics')):
                if telemetry_object(metric).get('name') == TELEMETRY_ACTIVE_TIME:
                    for point in telemetry_list(telemetry_object(metric.get('sum')).get('dataPoints')):
                        yield telemetry_active_event(identity, point)


def telemetry_events(line):
    """The events of one telemetry line; raises TelemetryLineError before any event is returned when the line is malformed."""
    try:
        record = json.loads(line.decode('utf-8'), parse_constant=reject_non_finite, parse_float=finite_float, parse_int=finite_int)
    except (ValueError, RecursionError, UnreadableRecord):
        raise TelemetryLineError from None
    record = telemetry_object(record)
    if 'resourceLogs' not in record and 'resourceMetrics' not in record:
        raise TelemetryLineError
    return [event for event in (*telemetry_log_events(record), *telemetry_metric_events(record)) if event]


def telemetry_lines(handle, is_active_file):
    """The lines of an open file, at most TELEMETRY_LINE_BYTES each; an oversized line is yielded as None.

    An unterminated last line of the active file is still being written and is ignored."""
    consumed = 0
    while consumed < TELEMETRY_FILE_BYTES + TELEMETRY_LINE_BYTES:
        chunk = handle.readline(TELEMETRY_LINE_BYTES + 1)
        consumed += len(chunk)
        oversized = len(chunk) > TELEMETRY_LINE_BYTES and not chunk.endswith(b'\n')
        while oversized and chunk and not chunk.endswith(b'\n'):
            chunk = handle.readline(TELEMETRY_LINE_BYTES + 1)
            consumed += len(chunk)
        if not chunk and not oversized:
            return
        if not chunk.endswith(b'\n') and is_active_file:
            return
        yield None if oversized else chunk


class TelemetrySessions:
    """Per-session totals of telemetry events."""

    def __init__(self):
        self.by_id = {}
        self.moments = []

    def add(self, event):
        session = self.by_id.setdefault(event['session_id'], {
            'session_id': event['session_id'], 'project': None, 'role': None, 'worker': None, 'api_requests': 0, 'api_errors': 0,
            'tool_results': 0, 'tool_failures': 0, 'input_tokens': 0, 'output_tokens': 0, 'cache_read_tokens': 0, 'cost_usd': 0.0,
            'active_seconds': 0.0, 'last_event': event['moment']})
        for label in ('project', 'role', 'worker'):
            session[label] = session[label] or event[label]
        session['last_event'] = max(session['last_event'], event['moment'])
        self.moments.append(event['moment'])
        self.count(session, event)

    @staticmethod
    def count(session, event):
        name = event['name']
        if name == 'active_time':
            session['active_seconds'] += event['active_seconds']
        elif name == 'api_error':
            session['api_errors'] += 1
        elif name == 'tool_result':
            session['tool_results'] += 1
            session['tool_failures'] += event['failed']
        else:
            session['api_requests'] += 1
            for total in ('cost_usd', 'input_tokens', 'output_tokens', 'cache_read_tokens'):
                session[total] += event[total]

    def window(self):
        if not self.moments:
            return None
        return {'from': min(self.moments).strftime(TELEMETRY_TIME_FORMAT), 'to': max(self.moments).strftime(TELEMETRY_TIME_FORMAT)}

    def newest(self):
        ordered = sorted(self.by_id.values(), key=lambda session: session['session_id'])
        ordered.sort(key=lambda session: session['last_event'], reverse=True)
        return [{**session, 'cost_usd': round(session['cost_usd'], 4), 'active_seconds': round(session['active_seconds']),
                 'last_event': session['last_event'].strftime(TELEMETRY_TIME_FORMAT)} for session in ordered[:TELEMETRY_SESSION_LIMIT]]


class TelemetryReader:
    """Reads the newest Claude Code OpenTelemetry files of root/telemetry line by line. Never raises; warnings are fixed texts."""

    def __init__(self, root, warnings):
        self.root, self.warnings = root, warnings

    def read(self):
        folder = self.root / TELEMETRY_FOLDER
        if not os.path.lexists(folder):
            return absent_telemetry()
        if not self.is_guarded_directory(folder):
            self.warn(folder, 'not a directory')
            return absent_telemetry()
        paths = self.newest_files(folder)
        if not paths:
            return absent_telemetry()
        sessions = TelemetrySessions()
        for path in paths:
            self.read_file(path, sessions)
        return {'state': 'present', 'window': sessions.window(), 'sessions': sessions.newest()}

    def warn(self, path, reason):
        self.warnings.append(f'{record_label(self.root, path)}: {reason}')

    def is_guarded_directory(self, folder):
        try:
            return not folder.is_symlink() and folder.is_dir() and folder.resolve().is_relative_to(self.root.resolve())
        except (OSError, RuntimeError):
            return False

    def newest_files(self, folder):
        """The newest rotated files by name (UTC timestamps), oldest first, then the active file."""
        try:
            names = sorted(path.name for path in folder.iterdir())
        except OSError:
            self.warn(folder, 'unreadable directory')
            return []
        rotated = [name for name in names if TELEMETRY_ROTATED_NAME.fullmatch(name)][-TELEMETRY_ROTATED_LIMIT:]
        return [folder / name for name in [*rotated, *(n for n in names if n == TELEMETRY_ACTIVE_NAME)]]

    def is_guarded_file(self, path):
        try:
            return (not path.is_symlink() and path.is_file() and path.resolve().is_relative_to(self.root.resolve())
                    and path.stat().st_size <= TELEMETRY_FILE_BYTES)
        except (OSError, RuntimeError):
            return False

    def read_file(self, path, sessions):
        if not self.is_guarded_file(path):
            self.warn(path, TELEMETRY_SKIPPED)
            return
        skipped_lines = False
        try:
            with path.open('rb') as handle:
                for line in telemetry_lines(handle, path.name == TELEMETRY_ACTIVE_NAME):
                    skipped_lines |= not self.add_line(line, sessions)
        except OSError:
            self.warn(path, TELEMETRY_SKIPPED)
            return
        if skipped_lines:
            self.warn(path, TELEMETRY_BAD_LINES)

    @staticmethod
    def add_line(line, sessions):
        """True when the line was usable; a malformed line adds nothing."""
        try:
            events = telemetry_events(line) if line is not None else None
        except TelemetryLineError:
            events = None
        for event in events or ():
            sessions.add(event)
        return events is not None


def build_dashboard(root, model=None, mode='live'):
    root = Path(root)
    model = model or {'low': 0.5, 'likely': 1.5, 'high': 4.0, 'review_multiplier': 1.25}
    warnings, delivery_warnings, projects, tasks, epics, raw_issues, reported, external = [], [], {}, [], [], [], [], []

    def project(pid, name=None, registered=False):
        if not isinstance(pid, str) or not pid:
            warnings.append('Invalid project identifier ignored')
            return
        name = name if isinstance(name, str) else pid
        if pid == 'orchestrator':
            name = 'Mailbox coordination'
        entry = projects.setdefault(pid, {'id': pid, 'name': name or pid, 'registered': False, 'kind': 'coordination' if pid == 'orchestrator' else 'project',
                                         'reported_estimate': None, 'reported_actual_machine_hours': None, 'teams': PROJECT_TEAMS.get(pid, [])})
        if registered:
            entry.update(name=name or pid, registered=True)
        return entry

    def reported_stats(data, source, project_id=None, epic_key=None):
        if not isinstance(data, dict):
            return
        stats = {k: data[k] for k in ('metrics', 'statistics', 'progress', 'totals', 'counts', 'percent',
                 'total_issues', 'verified_done', 'pending', 'in_progress', 'blocked', 'awaiting_verification',
                 'completion_percentage', 'scope_complete', 'enumeration_complete', 'estimate', 'machine_hours') if k in data}
        if stats:
            reported.append({'source': source, 'project': project_id, 'epic': epic_key,
                             'updated_at': data.get('generated_at', data.get('updated_at')), 'values': stats,
                             'teams': explicit_teams(data) or []})
        for field in ('per_project', 'project_metrics', 'projects'):
            children = data.get(field)
            if isinstance(children, dict):
                for pid, child in children.items():
                    project(pid)
                    reported_stats(child, source, pid, epic_key)
            elif isinstance(children, list):
                for child in children:
                    if isinstance(child, dict) and isinstance(child.get('project', child.get('id')), str):
                        pid = child.get('project', child.get('id'))
                        project(pid)
                        reported_stats(child, source, pid, epic_key)
        if project_id and (p := project(project_id)):
            p['reported_estimate'] = reported_estimate_hours(data) or p['reported_estimate']
            actual = data.get('actual_machine_hours')
            if number(actual):
                p['reported_actual_machine_hours'] = actual

    inventory = read_json(root, root / 'projects.json', warnings)
    for item in records(inventory, 'projects'):
        entry = project(item.get('id'), item.get('name'), True)
        if entry is not None and explicit_teams(item) is not None:
            entry['teams'] = explicit_teams(item)
    for path in sorted((root / 'projects').glob('*.json')):
        data = read_json(root, path, warnings)
        if isinstance(data, dict):
            pid = data.get('id', path.stem)
            if not isinstance(pid, str) or not pid:
                warnings.append(f'{path.name}: invalid project id')
                continue
            entry = project(pid, data.get('name'))
            if explicit_teams(data) is not None:
                entry['teams'] = explicit_teams(data)
            reported_stats(data, str(path.relative_to(root)), pid)
    for path in sorted((root / 'tasks').glob('*/*.json')):
        data = read_json(root, path, warnings)
        if not isinstance(data, dict):
            continue
        pid = data.get('project', path.parent.name)
        if not isinstance(pid, str) or not pid or not isinstance(data.get('id', path.stem), str):
            warnings.append(f'{path.name}: invalid task identity')
            continue
        project(pid)
        source = str(path.relative_to(root))
        link_fields = task_link_fields(data, source, warnings)
        tasks.append({'id': data.get('id', path.stem), 'project': pid, 'title': data.get('title', path.stem),
                      'status': link_fields['status'], 'issue_key': link_fields['issue_key'],
                      'epic_key': link_fields['epic_key'], 'issue_keys': sorted(set(strings(link_fields['issue_key']) + strings(data.get('issue_keys')))),
                      'blockers': strings(data.get('blockers')), 'source': source,
                      'depends_on': strings(data.get('depends_on')),
                      'evidenced': link_fields['status'] in CLOSED_TASK_STATUSES and evidence(data),
                      'evidence': evidence_refs(data),
                      'updated_at': data.get('updated_at'),
                      'owner': data.get('owner'),
                      'owner_session_id': data.get('owner_session_id'),
                      'delivery_stage': task_delivery_stage(root, data.get('id', path.stem), delivery_warnings),
                      'teams': record_teams(data, projects[pid]['teams']),
                      '_inherit_teams': explicit_teams(data) is None and title_teams(data) is None})
    withhold_duplicate_task_evidence(tasks, warnings)
    task_map = {t['id']: t for t in tasks}
    for folder in sorted((root / 'epics').glob('*')):
        if not folder.is_dir():
            continue
        scope = read_scope(root, folder, warnings)
        scope_is_object = scope is not None
        scope = scope or {}
        key = scope.get('epic_key', scope.get('key', folder.name))
        if not isinstance(key, str):
            warnings.append(f'{folder.name}: invalid epic key')
            key = folder.name
        dependencies = scope.get('external_dependencies', [])
        if isinstance(dependencies, list):
            for dependency in dependencies:
                if isinstance(dependency, str):
                    external.append({'key': dependency, 'epic': key})
                elif isinstance(dependency, dict) and isinstance(dependency.get('key'), str):
                    external.append({**dependency, 'epic': key})
        complete = scope_is_object and scope.get('enumeration_complete', scope.get('scope_complete')) is True
        declared = strings(scope.get('issue_keys', scope.get('in_scope_issue_keys', scope.get('issues'))))
        issue_path = folder / 'issues.json'
        items = read_json(root, issue_path, warnings) if issue_path.exists() else None
        shape = items.get('issues', items) if isinstance(items, dict) else items
        if not isinstance(shape, (list, dict)) or any(not isinstance(v, dict) for v in (shape.values() if isinstance(shape, dict) else shape or [])):
            warnings.append(f'{key}: missing, unreadable or malformed issue snapshot; scope incomplete')
            complete = False
        items = records(items, 'issues')
        valid_items = [i for i in items if isinstance(i.get('key', i.get('issue_key')), str)]
        if len(valid_items) != len(items):
            warnings.append(f'{key}: issue records with invalid keys ignored')
            complete = False
        items = valid_items
        actual_keys = [i.get('key', i.get('issue_key')) for i in items]
        missing = set(declared) - set(actual_keys)
        if missing:
            warnings.append(f'{key}: missing issue records: {", ".join(sorted(missing))}')
            complete = False
        epics.append({'key': key, 'title': scope.get('title', scope.get('summary', key)),
                      'issue_type': scope.get('source_issue_type', 'Epic'),
                      'source_status': scope.get('source_status', 'Unknown'),
                      'scope_complete': complete, 'issue_keys': sorted(set(actual_keys + declared) - {None}),
                      'updated_at': scope.get('latest_sync_at', scope.get('updated_at'))})
        for item in items:
            item = dict(item)
            item['_epic'] = key
            item['_source'] = str(issue_path.relative_to(root))
            raw_issues.append(item)
        for missing_key in missing:
            raw_issues.append({'key': missing_key, '_epic': key, '_missing': True})
        progress_path = folder / 'progress.json'
        if progress_path.exists():
            reported_stats(read_json(root, progress_path, warnings), str(progress_path.relative_to(root)), epic_key=key)
    # Resolve both directions and every duplicate snapshot before verification.
    links = {}
    for item in raw_issues:
        key = item.get('key', item.get('issue_key'))
        links.setdefault(key, set()).update(strings(item.get('task_ids')) + strings(item.get('local_task_ids')))
    for task in tasks:
        for key in task['issue_keys']:
            if key in links:
                links[key].add(task['id'])
    issues = {}
    worked = worked_so_far(root, delivery_warnings)
    for item in raw_issues:
        key = item.get('key', item.get('issue_key'))
        if not isinstance(key, str):
            warnings.append('Issue without a string key ignored')
            continue
        pids = [pid for pid in sorted(set(strings(item.get('projects', item.get('affected_projects'))))) if project(pid)]
        linked = sorted(links[key])
        status = item.get('local_status', 'pending')
        if status not in STATUSES:
            status = 'pending'
        verified = status == 'verified_done' and verification_passed(item) and all(t in task_map and task_map[t]['evidenced'] for t in linked)
        if status == 'verified_done' and not verified:
            status = 'awaiting_verification'
        source_status = item.get('source_status', item.get('jira_status', 'Unknown'))
        if isinstance(source_status, dict):
            source_status = source_status.get('name', 'Unknown')
        normalized = {'key': key, 'title': item.get('title', item.get('summary', key)), 'epic_keys': [item['_epic']],
                      'issue_type': item.get('issue_type'),
                      'projects': pids, 'local_status': status, 'recorded_local_status': item.get('local_status', 'pending'),
                      'recorded_verification_reason': item.get('verification', {}).get('reason', '') if isinstance(item.get('verification'), dict) else '',
                      'sources': strings(item.get('_source')), 'updated_at': item.get('updated_at'),
                      'verified_at': item.get('verification', {}).get('verified_at') if isinstance(item.get('verification'), dict) else None,
                      'evidence': evidence_refs(item),
                      'source_status': str(source_status), 'verified': verified,
                      'dependencies': strings(item.get('depends_on', item.get('dependencies'))), 'task_ids': linked,
                      'estimate': reported_estimate_hours(item),
                      'original_estimate_hours': original_estimate_hours(item),
                      'worked_hours': worked['hours'].get(key),
                      'actual_machine_hours': item.get('actual_machine_hours') if number(item.get('actual_machine_hours')) else None,
                      'missing_record': item.get('_missing', False), 'conflict': False,
                      'teams': record_teams(item, sorted({team for pid in pids for team in projects[pid]['teams']}))}
        if key not in issues:
            issues[key] = normalized
        else:
            previous = issues[key]
            for field in ('projects', 'epic_keys', 'dependencies', 'task_ids', 'teams', 'sources', 'evidence'):
                previous[field] = sorted(set(previous[field] + normalized[field]))
            if any(previous[k] != normalized[k] for k in ('local_status', 'verified', 'estimate', 'actual_machine_hours')):
                previous.update(verified=False, local_status='awaiting_verification', conflict=True, estimate=None, actual_machine_hours=None)
                warnings.append(f'{key}: conflicting snapshots; verification and estimates require reconciliation')
    issue_list = list(issues.values())
    epic_keys = {e['key'] for e in epics}
    for issue in issue_list:
        linked = [task_map[t] for t in issue['task_ids'] if t in task_map]
        missing = [t for t in issue['task_ids'] if t not in task_map]
        unevidenced = [t['id'] for t in linked if not t['evidenced']]
        counts = dict(Counter(t['status'] for t in linked))
        issue['task_execution'] = {'total': len(issue['task_ids']), 'counts': counts,
                                   'missing': missing, 'without_completion_evidence': unevidenced}
        issue['execution_status'] = ('blocked' if counts.get('blocked') else
                                     'in_progress' if counts.get('in_progress') else
                                     'awaiting_verification' if linked and all(t['status'] in CLOSED_TASK_STATUSES for t in linked) and not missing else
                                     'pending')
        if issue['conflict']:
            reason = 'Conflicting issue snapshots require reconciliation.'
        elif issue['verified']:
            reason = 'Passing issue verification and required task evidence recorded.'
        elif missing or unevidenced:
            reason = 'Required tasks missing or without completion evidence: ' + ', '.join(missing + unevidenced)
        elif linked:
            reason = 'Task execution recorded; issue acceptance verification is not yet passed.'
        else:
            reason = 'No issue-level tasks linked; acceptance verification is not yet passed.'
        issue['verification_reason'] = reason
        if missing:
            warnings.append(f"{issue['key']}: referenced tasks missing: {', '.join(missing)}")
    for task in tasks:
        # An issue-side link is equally authoritative, including forward-only links.
        task['declared_issue_keys'] = task['issue_keys']
        task['unresolved_issue_keys'] = [key for key in task['declared_issue_keys'] if key not in issues and key not in epic_keys]
        task['issue_keys'] = sorted({i['key'] for i in issue_list if task['id'] in i['task_ids']})
        names_epic = any(isinstance(name, str) and name in epic_keys for name in (task['issue_key'], task['epic_key']))
        task['mapping_kind'] = 'issue' if task['issue_keys'] else 'epic' if names_epic else 'unmapped'
        if task['mapping_kind'] == 'epic' and not task['epic_key']:
            task['epic_key'] = task['issue_key']
        if task['unresolved_issue_keys']:
            task['mapping_kind'] = 'unresolved'
            warnings.append(f"{task['id']}: unresolved issue mapping {', '.join(task['unresolved_issue_keys'])}")
        if not task['epic_key'] and task['issue_keys']:
            memberships = sorted({e for key in task['issue_keys'] for e in issues[key]['epic_keys']})
            if len(memberships) == 1:
                task['epic_key'] = memberships[0]
        task['epic_keys'] = sorted(set(strings(task['epic_key'])) | {e for key in task['issue_keys'] for e in issues[key]['epic_keys']})
        inherit = task.pop('_inherit_teams')
        if inherit and task['issue_keys']:
            task['teams'] = sorted({team for key in task['issue_keys'] for team in issues[key]['teams']})
    complete = bool(epics) and all(e['scope_complete'] for e in epics) and not any(i['missing_record'] for i in issue_list)
    for e in epics:
        selected = [i for i in issue_list if e['key'] in i['epic_keys']]
        e['progress'] = metrics(selected, e['scope_complete'], model)
    for p in projects.values():
        selected = [i for i in issue_list if p['id'] in i['projects']]
        p['issue_keys'] = [i['key'] for i in selected]
        p['task_ids'] = [t['id'] for t in tasks if t['project'] == p['id']]
        p['progress'] = metrics(selected, complete, model)
        # Project allocation prevents double-counting multi-project work.
        allocated = {k: 0.0 for k in ('low', 'likely', 'high')}
        for i in selected:
            estimate = i['estimate'] or {k: model[k] * model['review_multiplier'] for k in allocated}
            for k in allocated:
                allocated[k] += estimate[k] / len(i['projects'])
        p['allocated_estimate'] = rounded_range(allocated) if selected else None
    dependencies = [{'from': dep, 'to': i['key'], 'kind': 'depends_on', 'unresolved': dep not in issues}
                    for i in issue_list for dep in i['dependencies']]
    graph = build_graph(root, list(projects.values()), epics, issue_list, tasks, raw_issues, external, read_json, warnings)
    project_delivery(issue_list, tasks, raw_issues, graph, delivery_warnings)
    totals = metrics(issue_list, complete, model)
    if has_overflowed_totals(totals, epics, projects.values()):
        delivery_warnings.append(OVERFLOW_WARNING)
    orphan_risks = OrphanRiskReader(root, warnings)
    for task in tasks:
        task['orphan_risk'] = orphan_risks.risk(task)
    return {'generated_at': datetime.now(timezone.utc).isoformat(), 'mode': mode, 'warnings': warnings,
            'delivery_warnings': delivery_warnings,
            'projects': sorted(projects.values(), key=lambda p: p['name']), 'epics': epics, 'issues': issue_list,
            'tasks': tasks, 'dependencies': dependencies, 'external_dependencies': external,
            'graph': graph,
            'task_dependencies': [{'from': dep, 'to': t['id'], 'kind': 'task_dependency', 'unresolved': dep not in task_map} for t in tasks for dep in t['depends_on']],
            'reported_statistics': reported, 'worked_measured_at': worked['measured_at'],
            'totals': totals, 'estimate_method': model, 'factory_health': orphan_risks.factory_health(tasks)}


MODEL_RANGE_MESSAGE = 'Model requires 0 ≤ low ≤ likely ≤ high ≤ 1000 and 1 ≤ review multiplier ≤ 1000'
MODEL_DEFAULTS = {'low': .5, 'likely': 1.5, 'high': 4, 'review_multiplier': 1.25}


class InvalidRequest(Exception):
    """A query the client got wrong; the message is a fixed text that is safe to return."""


def parse_model(query):
    try:
        model = {k: float(query.get(k, [default])[0]) for k, default in MODEL_DEFAULTS.items()}
    except ValueError:
        raise InvalidRequest(MODEL_RANGE_MESSAGE) from None
    if not all(number(v) and v <= 1000 for v in model.values()) or not model['low'] <= model['likely'] <= model['high'] or model['review_multiplier'] < 1:
        raise InvalidRequest(MODEL_RANGE_MESSAGE)
    return model


def parse_mode(query):
    mode = query.get('mode', ['live'])[0]
    if mode not in ('live', 'demo'):
        raise InvalidRequest('Unknown mode')
    return mode


NODE_PARAMETER = re.compile(r'(?:task|issue):[A-Za-z0-9][A-Za-z0-9._-]{0,127}')
NODE_MESSAGE = 'Query parameter node must be task:<id> or issue:<key>'


def parse_node(query):
    values = query.get('node', [])
    if len(values) != 1 or not NODE_PARAMETER.fullmatch(values[0]):
        raise InvalidRequest(NODE_MESSAGE)
    return values[0]


def context_for(root, node_id):
    """The context pack of a dashboard graph node, or None when the graph has no such node."""
    from context_graph import build_context_pack  # lazy: dispatch_gate imports server and must not load it
    return build_context_pack(build_dashboard(root), root, read_json, node_id)


def factory_for(root, mode):
    """The factory animation projection of the mailbox at root."""
    from factory_floor import build_factory  # lazy: dispatch_gate imports server and must not load it
    dashboard = build_dashboard(root, mode=mode)
    return build_factory(dashboard, root, read_json, mode, dashboard['factory_health']['incidents']['open'])


def governance_for(root, mode):
    """The governance projection (orchestrator decisions and dispatch gate audit) of the mailbox at root."""
    from governance import build_governance  # lazy: dispatch_gate imports server and must not load it
    return build_governance(root, mode, read_json)


def mode_root(mode):
    return ROOT / 'demo' if mode == 'demo' else Path(os.environ.get('MAILBOX_ROOT', '/data'))


MAILBOX_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')
DEFAULT_MAILBOX = 'default'
READER_SOCKET = Path('/reader-ipc/mailboxes.sock')
READER_TIMEOUT = 15
READER_MAX_BYTES = 64_000_000
READER_STATUSES = {200, 400, 404, 500, 503}
MAILBOX_CATALOG = '/api/mailboxes'
PROJECTION_ROUTES = {
    '/api/dashboard': 'reply_dashboard',
    '/api/context': 'reply_context',
    '/api/factory': 'reply_factory',
    '/api/governance': 'reply_governance',
}


def managed_mailbox_name(identifier):
    namespace, _, name = identifier.partition(':')
    return name if namespace == 'managed' and MAILBOX_NAME.fullmatch(name) else None


def managed_mailbox_roots(selected=None):
    """Discover the initialized direct children of the configured read-only library."""
    if selected is not None:
        name = managed_mailbox_name(selected)
        if name is None:
            return {}
    location = os.environ.get('DASHBOARD_MAILBOX_LIBRARY')
    if not location:
        return {}
    library = Path(location)
    try:
        if not library.is_absolute() or library.is_symlink() or not is_ready(library):
            return {}
        library = library.resolve(strict=True)
        children = sorted(library.iterdir()) if selected is None else [library / name]
    except (OSError, RuntimeError, ValueError):
        return {}
    roots = {}
    for root in children:
        if not MAILBOX_NAME.fullmatch(root.name):
            continue
        try:
            if root.is_symlink() or not is_ready(root) or root.resolve(strict=True) != root:
                continue
            registry = root / 'projects.json'
            if not registry.is_file():
                continue
            projects = load_guarded_json(root, registry)
            if isinstance(projects, dict):
                projects = projects.get('projects', projects)
            if isinstance(projects, (dict, list)):
                roots['managed:' + root.name] = root
        except (OSError, RuntimeError, UnreadableRecord, ValueError):
            continue
    return roots


def projection_query(raw_query):
    """Retain blank mailbox values so an explicit empty selection cannot use the default."""
    query = {}
    for name, value in parse_qsl(raw_query, keep_blank_values=True):
        if value or name == 'mailbox':
            query.setdefault(name, []).append(value)
    return query


def projection_root(mode, query):
    selected = query.get('mailbox', [DEFAULT_MAILBOX])
    if selected == [DEFAULT_MAILBOX]:
        return mode_root(mode)
    if mode == 'live' and len(selected) == 1:
        if root := managed_mailbox_roots(selected[0]).get(selected[0]):
            return root
    raise InvalidRequest('Unknown mailbox')


def is_managed_request(query):
    selected = query.get('mailbox', [])
    return (len(selected) == 1 and managed_mailbox_name(selected[0]) is not None
            and query.get('mode', ['live'])[0] == 'live')


class UnixHTTPConnection(HTTPConnection):
    """HTTP framing over the dedicated local socket, without resolving a network host."""

    def __init__(self, path):
        super().__init__('localhost', timeout=READER_TIMEOUT)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


def managed_reader_response(path, query):
    if path != MAILBOX_CATALOG and path not in PROJECTION_ROUTES:
        return None
    target = path + '?' + urlencode(query, doseq=True) if query else path
    connection = UnixHTTPConnection(READER_SOCKET)
    try:
        connection.request('GET', target)
        response = connection.getresponse()
        if (response.status not in READER_STATUSES
                or response.headers.get_content_type() != 'application/json'):
            return None
        payload = response.read(READER_MAX_BYTES + 1)
        if not payload or len(payload) > READER_MAX_BYTES or response.length not in (0, None):
            return None
        body = json.loads(payload, parse_constant=reject_non_finite, parse_float=finite_float, parse_int=finite_int)
        if isinstance(body, dict):
            return response.status, payload
    except (HTTPException, OSError, RecursionError, UnreadableRecord, ValueError):
        return None
    finally:
        connection.close()


def local_managed_catalog():
    return [{'id': key, 'name': root.name} for key, root in managed_mailbox_roots().items()]


def proxied_managed_catalog():
    response = managed_reader_response(MAILBOX_CATALOG, {})
    if response is None or response[0] != 200:
        return []
    try:
        body = json.loads(response[1])
    except (ValueError, RecursionError):
        return []
    rows = body.get('mailboxes') if isinstance(body, dict) else None
    if not isinstance(rows, list):
        return []
    identifiers = {row['id'] for row in rows
                   if isinstance(row, dict) and isinstance(row.get('id'), str)}
    return [{'id': key, 'name': name} for key in sorted(identifiers)
            if (name := managed_mailbox_name(key)) is not None]


def error_body(status):
    if status == 501:
        code, message = 'unsupported_method', 'Unsupported method'
    elif 400 <= status < 500:
        code, message = 'bad_request', 'Bad request'
    else:
        code, message = 'internal_error', 'Request failed'
    return {'error': {'code': code, 'message': message}}


STATIC_FILES = {'/': ('index.html', 'text/html; charset=utf-8'), '/app.js': ('app.js', 'text/javascript; charset=utf-8'), '/theme.js': ('theme.js', 'text/javascript; charset=utf-8'), '/style.css': ('style.css', 'text/css; charset=utf-8'), '/factory3d.js': ('factory3d.js', 'text/javascript; charset=utf-8'), '/governance.js': ('governance.js', 'text/javascript; charset=utf-8'), **UNITY_BUILD_FILES}
API_ROUTES = {'/healthz': 'healthz', '/readyz': 'readyz', '/metrics': 'metrics',
              '/api/dashboard': 'dashboard', '/api/context': 'context', '/api/factory': 'factory',
              '/api/governance': 'governance', MAILBOX_CATALOG: 'mailboxes'}
METRICS_CONTENT_TYPE = 'text/plain; version=0.0.4; charset=utf-8'


def request_path(target):
    """The request target without its query, or None when none was parsed or it is malformed."""
    if target is None:
        return None
    try:
        return urlsplit(target).path
    except ValueError:
        return None


def route_label(target):
    """The closed route label for a request target; 'invalid' when no usable path was parsed."""
    route_path = request_path(target)
    if route_path is None:
        return 'invalid'
    if route_path in API_ROUTES:
        return API_ROUTES[route_path]
    return 'static' if route_path in STATIC_FILES else 'not_found'


def is_ready(root):
    try:
        return root.is_dir() and os.access(root, os.R_OK | os.X_OK)
    except (OSError, ValueError):
        return False


class RequestMetrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.requests = Counter()
        self.seconds = Counter()
        self.counts = Counter()

    def record(self, route, status, seconds):
        with self.lock:
            self.requests[(route, str(status))] += 1
            self.seconds[route] += seconds
            self.counts[route] += 1

    def render(self):
        with self.lock:
            requests, seconds, counts = dict(self.requests), dict(self.seconds), dict(self.counts)
        lines = ['# HELP dashboard_requests_total Requests answered by route and status.', '# TYPE dashboard_requests_total counter']
        lines += [f'dashboard_requests_total{{route="{route}",status="{status}"}} {total}' for (route, status), total in sorted(requests.items())]
        lines += ['# HELP dashboard_request_duration_seconds Time to start answering requests by route.', '# TYPE dashboard_request_duration_seconds summary']
        for route in sorted(counts):
            lines.append(f'dashboard_request_duration_seconds_sum{{route="{route}"}} {seconds[route]:.6f}')
            lines.append(f'dashboard_request_duration_seconds_count{{route="{route}"}} {counts[route]}')
        return ('\n'.join(lines) + '\n').encode()


METRICS = RequestMetrics()


def log_json(severity, **fields):
    logger.log(severity, json.dumps(fields, allow_nan=False))


class Handler(BaseHTTPRequestHandler):
    request_id = None
    started = 0.0

    def handle_one_request(self):
        self.request_id = str(uuid.uuid4())
        self.started = time.monotonic()
        self.path = None
        super().handle_one_request()

    def log_request(self, code='-', size='-'):
        duration = time.monotonic() - self.started
        status = int(code)
        METRICS.record(route_label(self.path), status, duration)
        path = request_path(self.path)
        log_json(logging.INFO, level='info', event='request', method=self.command, path=path, status=status,
                 duration_ms=round(duration * 1000, 3), request_id=self.request_id)

    def log_error(self, format, *args):
        log_json(logging.WARNING, level='warning', event='http_error', message=format % args, request_id=self.request_id)

    def log_message(self, format, *args):
        log_json(logging.INFO, level='info', event='http_message', message=format % args, request_id=self.request_id)

    def log_projection_failure(self, name):
        logger.exception(json.dumps({'level': 'error', 'event': 'projection_failed', 'projection': name, 'request_id': self.request_id}))

    def reply(self, status, data, content_type='application/json; charset=utf-8'):
        payload = json.dumps(data, allow_nan=False).encode() if isinstance(data, (dict, list)) else data
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Request-Id', self.request_id)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'")
        if self.close_connection:
            self.send_header('Connection', 'close')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(payload)

    def send_error(self, code, message=None, explain=None):
        self.log_error('code %d, message %s', code, message)
        self.close_connection = True
        self.reply(code, error_body(int(code)))

    def dashboard_payload(self, query):
        model, mode = parse_model(query), parse_mode(query)
        return json.dumps(build_dashboard(projection_root(mode, query), model, mode), allow_nan=False).encode()

    def context_payload(self, query):
        """The serialized context pack, or None when the node is unknown."""
        mode, node_id = parse_mode(query), parse_node(query)
        pack = context_for(projection_root(mode, query), node_id)
        return None if pack is None else json.dumps({**pack, 'mode': mode}, allow_nan=False).encode()

    def factory_payload(self, query):
        mode = parse_mode(query)
        return json.dumps(factory_for(projection_root(mode, query), mode), allow_nan=False).encode()

    def governance_payload(self, query):
        mode = parse_mode(query)
        return json.dumps(governance_for(projection_root(mode, query), mode), allow_nan=False).encode()

    def reply_dashboard(self, query):
        try:
            payload = self.dashboard_payload(query)
        except InvalidRequest as invalid:
            return self.reply(400, {'error': {'code': 'invalid_request', 'message': str(invalid)}})
        except Exception:
            self.log_projection_failure('dashboard')
            return self.reply(500, {'error': {'code': 'internal_error', 'message': 'Dashboard data could not be read'}})
        return self.reply(200, payload)

    def reply_context(self, query):
        try:
            payload = self.context_payload(query)
        except InvalidRequest as invalid:
            return self.reply(400, {'error': {'code': 'invalid_request', 'message': str(invalid)}})
        except Exception:
            self.log_projection_failure('context')
            return self.reply(500, {'error': {'code': 'internal_error', 'message': 'Context data could not be read'}})
        if payload is None:
            return self.reply(404, {'error': {'code': 'not_found', 'message': 'Context node not found'}})
        return self.reply(200, payload)

    def reply_factory(self, query):
        try:
            payload = self.factory_payload(query)
        except InvalidRequest as invalid:
            return self.reply(400, {'error': {'code': 'invalid_request', 'message': str(invalid)}})
        except Exception:
            self.log_projection_failure('factory')
            return self.reply(500, {'error': {'code': 'internal_error', 'message': 'Factory data could not be read'}})
        return self.reply(200, payload)

    def reply_governance(self, query):
        try:
            payload = self.governance_payload(query)
        except InvalidRequest as invalid:
            return self.reply(400, {'error': {'code': 'invalid_request', 'message': str(invalid)}})
        except Exception:
            self.log_projection_failure('governance')
            return self.reply(500, {'error': {'code': 'internal_error', 'message': 'Governance data could not be read'}})
        return self.reply(200, payload)

    def reply_readiness(self):
        if is_ready(mode_root('live')):
            return self.reply(200, {'status': 'ready'})
        return self.reply(503, {'status': 'not_ready'})

    def reply_projection(self, path, query):
        return getattr(self, PROJECTION_ROUTES[path])(query)

    def reply_managed_projection(self, path, query):
        if response := managed_reader_response(path, query):
            return self.reply(*response)
        return self.reply(503, {'error': {'code': 'mailbox_unavailable',
                                          'message': 'Managed mailbox reader is unavailable'}})

    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.path == '/healthz':
            return self.reply(200, {'status': 'ok'})
        if parsed.path == '/readyz':
            return self.reply_readiness()
        if parsed.path == '/metrics':
            return self.reply(200, METRICS.render(), METRICS_CONTENT_TYPE)
        proxy_managed = os.environ.get('DASHBOARD_MANAGED_READER') == '1'
        if parsed.path == MAILBOX_CATALOG:
            mailboxes = [{'id': DEFAULT_MAILBOX, 'name': 'Default mailbox'}]
            mailboxes.extend(proxied_managed_catalog() if proxy_managed else local_managed_catalog())
            return self.reply(200, {'mailboxes': mailboxes})
        if parsed.path in PROJECTION_ROUTES:
            query = projection_query(parsed.query)
            if proxy_managed and is_managed_request(query):
                return self.reply_managed_projection(parsed.path, query)
            return self.reply_projection(parsed.path, query)
        if parsed.path in STATIC_FILES:
            filename, mime = STATIC_FILES[parsed.path]
            return self.reply(200, (ROOT / 'static' / filename).read_bytes(), mime)
        return self.reply(404, {'error': {'code': 'not_found', 'message': 'Not found'}})

    def reject_mutation(self):
        self.reply(405, {'error': {'code': 'read_only', 'message': 'This dashboard is read-only'}})
    do_POST = do_PUT = do_PATCH = do_DELETE = reject_mutation


class ManagedReaderHandler(Handler):
    timeout = READER_TIMEOUT

    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.path == MAILBOX_CATALOG:
            return self.reply(200, {'mailboxes': local_managed_catalog()})
        if parsed.path in PROJECTION_ROUTES:
            query = projection_query(parsed.query)
            if not is_managed_request(query):
                return self.reply(400, {'error': {'code': 'invalid_request', 'message': 'Unknown mailbox'}})
            return self.reply_projection(parsed.path, query)
        return self.reply(404, {'error': {'code': 'not_found', 'message': 'Not found'}})


def remove_stale_socket(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
        raise OSError('Unexpected managed reader socket')
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        try:
            probe.connect(str(path))
        except ConnectionRefusedError:
            current = path.lstat()
            if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                raise OSError('Managed reader socket changed') from None
            path.unlink()
            return
    raise OSError('Managed reader is already listening')


class ManagedReaderServer(ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, path):
        self.path = Path(path)
        self.socket_identity = None
        if not stat.S_ISDIR(self.path.parent.lstat().st_mode):
            raise OSError('Unexpected managed reader socket directory')
        remove_stale_socket(self.path)
        super().__init__(str(self.path), ManagedReaderHandler, bind_and_activate=False)
        try:
            self.server_bind()
            info = self.path.lstat()
            self.socket_identity = (info.st_dev, info.st_ino)
            self.path.chmod(0o666)
            self.server_activate()
        except OSError:
            self.server_close()
            raise

    def server_close(self):
        super().server_close()
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return
        if self.socket_identity == (info.st_dev, info.st_ino) and stat.S_ISSOCK(info.st_mode):
            self.path.unlink()


def main():
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    if os.environ.get('DASHBOARD_READER_ONLY') == '1':
        try:
            with ManagedReaderServer(READER_SOCKET) as reader:
                signal.signal(signal.SIGTERM, signal.default_int_handler)
                reader.serve_forever()
        except KeyboardInterrupt:
            return 0
        except OSError:
            log_json(logging.ERROR, level='error', event='managed_reader_unavailable')
            return 1
        return 0
    ThreadingHTTPServer(('0.0.0.0', int(os.environ.get('PORT', '8080'))), Handler).serve_forever()


if __name__ == '__main__':
    sys.exit(main())

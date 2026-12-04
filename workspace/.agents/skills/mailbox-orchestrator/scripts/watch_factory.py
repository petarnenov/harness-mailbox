#!/usr/bin/env python3
"""Watch the factory health of a mailbox and keep a journal of its problems, from outside the orchestrator.

Usage:
  watch_factory.py scan  [--root <DIR>] [--dashboard-url <URL>]
  watch_factory.py tick  [--root <DIR>] [--dashboard-url <URL>]
  watch_factory.py start [--root <DIR>] [--dashboard-url <URL>]
  watch_factory.py stop   [--root <DIR>]
  watch_factory.py status [--root <DIR>]

`scan` prints the anomalies of the current 15-minute UTC slot and writes nothing. `tick` scans and records the slot in
watch-runs/<id>.json; an anomaly that persists opens incidents/<id>/opened.json, and one that stays away resolves it with
incidents/<id>/resolved.json. `start` starts one detached loop that ticks at once and at every 15-minute UTC boundary. It is
bound to no orchestrator lock: it holds .watch-factory.lock for its whole life, which is also its state file (pid, start
time, dashboard URL). All freshness and missed-round rules come from the dashboard code's factory_health projection; this
script copies no threshold. The only network use is one GET /healthz to the local loopback dashboard. Every failure
prints one fixed line to standard error.
"""
import argparse
import contextlib
import fcntl
import http.client
import json
import math
import os
import re
import secrets
import select
import signal
import stat
import subprocess
import sys
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, NamedTuple

_bytecode_setting = sys.dont_write_bytecode
sys.dont_write_bytecode = True  # a scan must leave no __pycache__ behind (K04)
try:
    from mailbox_layout import REGISTRY, gate_directory, mailbox_root
finally:
    sys.dont_write_bytecode = _bytecode_setting

MAILBOX = mailbox_root(__file__)
NAMESPACE = uuid.UUID('b3a6c1e2-5d47-5f08-9a2e-71c4d8e0f6b9')
WATCHER_LOCK = '.watch-factory.lock'
INCIDENT_FOLDER = 'incidents'
INCIDENT_LOCK = '.lock'
WATCH_RUN_FOLDER = 'watch-runs'
STATUS_ROUND_FOLDER = 'status-rounds'
GATE_FOLDER = 'dispatch-gates'
SESSION_FOLDER = 'sessions'
ORPHAN_FOLDER = 'orphans'
TICK_NAME = re.compile(r'\d{8}T\d{4}00Z\.json')
WATCH_RUN_NAME_FORMAT = '%Y%m%dT%H%M00Z.json'
STATUS_ROUND_SCAN_LIMIT = 200
SLOT_FORMAT = '%Y-%m-%dT%H:%M:00Z'
TIMESTAMP_FORMAT = '%Y-%m-%dT%H:%M:%SZ'
SLOT_MINUTES = 15
WAIT_STEP_SECONDS = 30
POLL_SECONDS = 0.1
STATE_ATTEMPTS = 50
START_ATTEMPTS = 50
STOP_ATTEMPTS = 100
MAX_STATE_BYTES = 4096
MAX_RECORD_BYTES = 4_000_000
PROBE_TIMEOUT_SECONDS = 3
DEFAULT_DASHBOARD_URL = 'http://127.0.0.1:17171'
LOOPBACK_URL = re.compile(r'http://(127\.0\.0\.1|localhost):([0-9]{1,5})')
DISPATCH_OPERATIONS = ('dispatch', 'validate')
INBOX_FOLDER = 'inbox'
ARCHIVE_FOLDER = 'archive'
ORCHESTRATOR_ROUTE = 'orchestrator'
GATE_REQUEST_TYPES = frozenset({'g1_request', 'g2_request', 'baseline_report_and_g1_request', 'gate_request'})
GATE_WAIT_MINUTES = 60
TELEMETRY_ERROR_MIN = 5
TELEMETRY_WINDOW_MINUTES = 30
TELEMETRY_ERROR_RATIO = 0.5
WAKE_ENDPOINT = 'watch_factory'
NIL_UUID = str(uuid.UUID(int=0))

USAGE_LINE = 'watch_factory: invalid arguments'
CODE_LINE = 'watch_factory: the dashboard code could not be loaded'
MAILBOX_LINE = 'watch_factory: the mailbox could not be read'
NO_REGISTRY_LINE = 'watch_factory: no mailbox registry found; name the mailbox with --root'
FAILURE_LINE = 'watch_factory: a mailbox record could not be read or written'
STATE_LINE = 'watch_factory: the watcher state could not be read'
START_LINE = 'watch_factory: the watcher could not be started'
STOP_LINE = 'watch_factory: the watcher did not stop'

ANTICIPATED_FAILURES = (OSError, ValueError, OverflowError, RuntimeError)  # RuntimeError: symlink loop before 3.13

_NO_INTERRUPT = threading.Event()


class Detector(NamedTuple):
    open_after: int
    resolve_after: int
    cause: str


DETECTORS = {
    'status_runner_stale': Detector(2, 2, 'The status round runner recorded no slot within the freshness window'),
    'worker_unresponsive': Detector(1, 1, 'The worker missed at least 4 consecutive status rounds'),
    'task_orphaned': Detector(1, 1, 'The task has an orphan record and no owner'),
    'worker_blocked': Detector(2, 1, 'The worker reported blocked with a question for the orchestrator'),
    'dispatch_refused': Detector(1, 1, 'The newest dispatch gate result for the task is a refusal'),
    'dashboard_unreachable': Detector(2, 1, 'The dashboard health probe failed'),
    'gate_request_waiting': Detector(1, 1, 'A gate request has had no decision for at least 60 minutes'),
    'telemetry_errors': Detector(1, 1, 'A session recorded at least 5 errors, at least half of its requests, in the last 30 minutes'),
}
HEALTH_DEPENDENT = frozenset({'worker_unresponsive', 'worker_blocked'})


class WatchError(Exception):
    """An anticipated failure that ends the command with one fixed line; output is printed first when given."""

    def __init__(self, line, status=1, output=None):
        super().__init__(line)
        self.line, self.status, self.output = line, status, output


class RunnerGone(Exception):
    """The lock holder ended while its state was being read: the mailbox has no watcher."""


class StopRequest:
    """A stop that a signal handler can raise: no lock is taken, one byte is written to a non-blocking pipe."""

    def __init__(self):
        self._requested = False
        self._reader, self._writer = os.pipe()
        os.set_blocking(self._reader, False)
        os.set_blocking(self._writer, False)

    def set(self):
        self._requested = True
        try:
            os.write(self._writer, b'x')
        except OSError:
            pass  # the pipe is full: a stop byte is already waiting

    def is_set(self):
        return self._requested

    def wait(self, seconds):
        """Block for at most seconds; True when a stop was requested. A pending byte ends the wait at once."""
        select.select([self._reader], [], [], seconds)
        return self._requested

    def close(self):
        os.close(self._reader)
        os.close(self._writer)


class QuietParser(argparse.ArgumentParser):
    """Argument parser that never prints its own text."""

    def error(self, message):
        raise WatchError(USAGE_LINE, 2)


# Collaborators

def real_clock():
    return datetime.now(timezone.utc)


def real_wait(interrupt, seconds):
    """Block for at most seconds; True when interrupt was set."""
    return interrupt.wait(seconds)


def load_dashboard_server():
    """The server module, imported from the nearest dashboard copy above this script without writing bytecode."""
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        directory = str(gate_directory(__file__))
        if directory not in sys.path:
            sys.path.insert(0, directory)
        import context_graph  # server imports it lazily; load it here so a broken copy is reported as unloadable code
        import server
        return server
    except Exception:  # a missing or broken dashboard copy must end in the fixed line, whatever it raises
        raise WatchError(CODE_LINE) from None
    finally:
        sys.dont_write_bytecode = previous


def load_wake_siblings():
    """(pending_wake_work, status_round) imported from this script's directory without writing bytecode; raises when either fails."""
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        directory = str(Path(__file__).resolve().parent)
        if directory not in sys.path:
            sys.path.insert(0, directory)
        import pending_wake_work
        import status_round
        return pending_wake_work, status_round
    finally:
        sys.dont_write_bytecode = previous


def loopback_endpoint(url):
    """(host, port) of a validated loopback dashboard URL."""
    match = LOOPBACK_URL.fullmatch(url)
    return match.group(1), int(match.group(2))


def probe_dashboard(url):
    """True when GET /healthz answers 200; no redirect is followed and no credential is sent."""
    host, port = loopback_endpoint(url)
    connection = http.client.HTTPConnection(host, port, timeout=PROBE_TIMEOUT_SECONDS)
    try:
        connection.request('GET', '/healthz')
        return connection.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def spawn_detached_watcher(arguments, lock_descriptor):
    """Start this script in its own session with the locked descriptor inherited."""
    subprocess.Popen([sys.executable, str(Path(__file__).resolve()), *arguments],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, close_fds=True, pass_fds=(lock_descriptor,))


class Services(NamedTuple):
    """The collaborators of the watcher; tests replace them to run every path in-process."""
    clock: Callable = real_clock
    wait: Callable = real_wait
    probe: Callable = probe_dashboard
    load_server: Callable = load_dashboard_server
    load_wake: Callable = load_wake_siblings
    spawn_watcher: Callable = spawn_detached_watcher
    send_signal: Callable = os.kill


def pause(services):
    services.wait(_NO_INTERRUPT, POLL_SECONDS)


# Time and values

def floor_to_slot(moment):
    return moment.replace(minute=moment.minute - moment.minute % SLOT_MINUTES, second=0, microsecond=0)


def format_slot(moment):
    return moment.strftime(SLOT_FORMAT)


def format_timestamp(moment):
    return moment.strftime(TIMESTAMP_FORMAT)


def parse_slot(text):
    """The UTC moment of a 15-minute aligned slot string, or None."""
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.strptime(text, SLOT_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return moment if moment == floor_to_slot(moment) else None


def parse_created_at(text):
    """The timezone-aware moment of an ISO-8601 string, or None."""
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def is_text(value):
    return isinstance(value, str) and bool(value)


def is_count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def is_bare_name(value):
    return is_text(value) and value not in ('.', '..') and not set(value) & {'/', '\\', '\0'}


def is_relative_path(value):
    return is_text(value) and '\0' not in value and not value.startswith('/') and '..' not in value.split('/')


def canonical_uuid(value):
    """The value when it is a canonical, non-nil UUID string, else None."""
    if not isinstance(value, str):
        return None
    try:
        return value if str(uuid.UUID(value)) == value and value != NIL_UUID else None
    except ValueError:
        return None


def incident_id(detector, subject, first_seen):
    return str(uuid.uuid5(NAMESPACE, f'{detector}|{subject}|{first_seen}'))


def watch_run_id(slot):
    return str(uuid.uuid5(NAMESPACE, f'watch-run|{slot}'))


def watch_run_name(slot_time):
    return slot_time.strftime(WATCH_RUN_NAME_FORMAT)


def slot_of_watch_run_name(name):
    """The UTC slot a watch-run file name stands for, or None when the name is not a slot name."""
    if not TICK_NAME.fullmatch(name):
        return None
    try:
        return datetime.strptime(name, WATCH_RUN_NAME_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def counter_key(detector, subject):
    return f'{detector}|{subject}'


def split_key(key):
    detector, _, subject = key.partition('|')
    return detector, subject


# Guarded reads

def reject_constant(name):
    raise ValueError(name)


def finite_float(text):
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(text)
    return number


def read_record(root, path):
    """The JSON object at path, or None when it is a symbolic link, outside root, too large, not finite JSON or not an object."""
    try:
        if not path.resolve().is_relative_to(root):
            return None
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None
            raw = stream.read(MAX_RECORD_BYTES + 1)
        if len(raw) > MAX_RECORD_BYTES:
            return None
        record = json.loads(raw.decode('utf-8'), parse_constant=reject_constant, parse_float=finite_float)
    except (OSError, ValueError, RuntimeError, RecursionError):
        return None
    return record if isinstance(record, dict) else None


def list_names(folder):
    """The sorted entry names of a real directory, or an empty list when it cannot be listed."""
    try:
        if folder.is_symlink() or not folder.is_dir():
            return []
        return sorted(entry.name for entry in folder.iterdir())
    except (OSError, RuntimeError):
        return []


def json_names(folder):
    return [name for name in list_names(folder) if name.endswith('.json') and not name.startswith('.')]


def records_in(root, folder_name):
    """(relative path, record) of every readable *.json object directly in root/<folder_name>, in name order."""
    folder = root / folder_name
    for name in json_names(folder):
        record = read_record(root, folder / name)
        if record is not None:
            yield f'{folder_name}/{name}', record


# Atomic publication

def ensure_directory(root, *parts):
    """root/<parts>, created when missing; a symbolic link or an escaping path is refused."""
    folder = root
    for part in parts:
        folder = folder / part
        if folder.is_symlink():
            raise WatchError(FAILURE_LINE)
        folder.mkdir(exist_ok=True)
        if folder.is_symlink() or folder.resolve() != folder or not folder.is_dir():
            raise WatchError(FAILURE_LINE)
    return folder


def publish_record(root, folder_parts, name, record):
    """Link the record into place unless it exists; True when this call published it."""
    folder = ensure_directory(root, *folder_parts)
    final = folder / name
    if os.path.lexists(final):
        return False
    temporary = folder / f'.{name}.{secrets.token_hex(8)}.tmp'
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            handle.write(json.dumps(record, indent=2, ensure_ascii=False, allow_nan=False) + '\n')
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, final)
        except FileExistsError:
            return False
        return True
    finally:
        temporary.unlink(missing_ok=True)


@contextlib.contextmanager
def incident_lock(root):
    """Hold the exclusive flock of incidents/.lock, an empty file that never holds identity."""
    folder = ensure_directory(root, INCIDENT_FOLDER)
    descriptor = os.open(folder / INCIDENT_LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise WatchError(FAILURE_LINE)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


# Detectors

class Scan(NamedTuple):
    status: str
    anomalies: list
    unknown_detectors: frozenset


def anomaly(detector, subject, evidence):
    return {'detector': detector, 'subject': subject, 'cause': DETECTORS[detector].cause, 'evidence': evidence}


def newest_status_round_path(root):
    names = [name for name in list_names(root / STATUS_ROUND_FOLDER) if TICK_NAME.fullmatch(name)]
    return [f'{STATUS_ROUND_FOLDER}/{names[-1]}'] if names else []


def stale_runner_anomalies(root, health):
    state = health['status_runner'].get('state')
    return [anomaly('status_runner_stale', 'status-round-runner', newest_status_round_path(root))] if state == 'stale' else []


def session_path(root, project, endpoint):
    for path, record in records_in(root, SESSION_FOLDER):
        ids = (record.get('session_id'), record.get('agent_id'))
        if record.get('role') == 'worker' and record.get('project') == project and endpoint in ids:
            return [path]
    return []


def unresponsive_anomalies(root, health):
    found = []
    for entry in health['unresponsive_workers']:
        project, endpoint = (entry.get('project'), entry.get('session_id')) if isinstance(entry, dict) else (None, None)
        if is_text(project) and is_text(endpoint):
            found.append(anomaly('worker_unresponsive', f'{project}/{endpoint}', session_path(root, project, endpoint)))
    return found


def orphaned_anomalies(root, health):
    found = []
    for entry in health['orphaned_tasks']:
        project, task_id = (entry.get('project'), entry.get('task_id')) if isinstance(entry, dict) else (None, None)
        if is_text(project) and is_bare_name(task_id):
            found.append(anomaly('task_orphaned', f'{project}/{task_id}', [f'{ORPHAN_FOLDER}/{task_id}.json']))
    return found


def newest_collect(root, server):
    """The collect object of the newest collected status round, or None."""
    names = [name for name in list_names(root / STATUS_ROUND_FOLDER) if TICK_NAME.fullmatch(name)]
    for name in reversed(names[-STATUS_ROUND_SCAN_LIMIT:]):
        record = read_record(root, root / STATUS_ROUND_FOLDER / name)
        collect = record.get('collect') if record and record.get('type') == 'status_round_tick' else None
        if isinstance(collect, dict) and server.parse_slot(collect.get('slot')) is not None:
            return collect
    return None


def blocked_anomalies(root, server):
    collect = newest_collect(root, server)
    entries = collect.get('decisions_needed') if collect else None
    found = {}
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict) or entry.get('decided') is True:
            continue
        project, endpoint, reply = entry.get('project'), entry.get('session_id'), entry.get('reply')
        if is_text(project) and is_text(endpoint):
            found.setdefault(f'{project}/{endpoint}', [reply] if is_relative_path(reply) else [])
    return [anomaly('worker_blocked', subject, evidence) for subject, evidence in found.items()]


def newest_gate_record(root, task_id):
    """((created_at, id), path, record) of the newest dispatch or validate record of a task, or None."""
    folder = root / GATE_FOLDER / task_id
    candidates = []
    for name in json_names(folder):
        record = read_record(root, folder / name)
        moment = parse_created_at(record.get('created_at')) if record else None
        if moment is not None and record.get('operation') in DISPATCH_OPERATIONS:
            identifier = record.get('id') if isinstance(record.get('id'), str) else ''
            candidates.append(((moment, identifier), f'{GATE_FOLDER}/{task_id}/{name}', record))
    return max(candidates, key=lambda candidate: candidate[0], default=None)


def refused_anomalies(root):
    found = []
    for name in list_names(root / GATE_FOLDER):
        newest = newest_gate_record(root, name) if canonical_uuid(name) else None
        if newest and newest[2].get('allowed') is False:
            found.append(anomaly('dispatch_refused', name, [newest[1]]))
    return found


def decided_requests(root, services):
    """The (task id, request id) keys of the decisions PendingWork matches; raises when the siblings or the records fail."""
    pending_wake_work, status_round = services.load_wake()
    return set(pending_wake_work.PendingWork(root, WAKE_ENDPOINT, status_round).decisions)


def waiting_gate_requests(root, now):
    """(task id, request id, path) of each unarchived gate request at least GATE_WAIT_MINUTES old, decided or not."""
    folder = root / INBOX_FOLDER / ORCHESTRATOR_ROUTE
    for name in json_names(folder):
        request_id = canonical_uuid(name[:-len('.json')])
        record = read_record(root, folder / name) if request_id else None
        task_id = canonical_uuid(record.get('task_id')) if record else None
        created = parse_created_at(record.get('created_at')) if record else None
        if (task_id and created and record.get('id') == request_id and record.get('type') in GATE_REQUEST_TYPES
                and now - created >= timedelta(minutes=GATE_WAIT_MINUTES)
                and not os.path.lexists(root / ARCHIVE_FOLDER / ORCHESTRATOR_ROUTE / name)):
            yield task_id, request_id, f'{INBOX_FOLDER}/{ORCHESTRATOR_ROUTE}/{name}'


def gate_request_anomalies(root, now, services):
    """The gate_request_waiting anomalies, or None when the answer is unknown."""
    try:
        waiting = list(waiting_gate_requests(root, now))
        decided = decided_requests(root, services) if waiting else set()
    except Exception:  # a missing or failing sibling must only make this detector unknown, whatever it raises
        return None
    return [anomaly('gate_request_waiting', f'{task_id}/{request_id}', [path])
            for task_id, request_id, path in waiting if (task_id, request_id) not in decided]


def telemetry_moment(text):
    try:
        return datetime.strptime(text, TIMESTAMP_FORMAT).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


NEW_TELEMETRY_HOSTS = frozenset({'codex', 'copilot'})


def telemetry_counts(session):
    names = ('api_requests', 'api_errors', 'tool_results', 'tool_failures')
    if any(name not in session for name in names):
        return None
    counts = [session[name] for name in names]
    if session.get('host') not in NEW_TELEMETRY_HOSTS:
        return counts if all(is_count(count) for count in counts) else None
    # No observations contribute no denominator. Unknown outcomes contribute
    # their observed denominator but no *proven* failures, a lower bound.
    result = []
    for total, failed in zip(counts[::2], counts[1::2]):
        if total is None and failed is None:
            result.extend((0, 0))
        elif is_count(total) and (failed is None or is_count(failed) and failed <= total):
            result.extend((total, failed if failed is not None else 0))
        else:
            return None
    return result


def failing_telemetry_session(session, now):
    counts = telemetry_counts(session)
    moment = telemetry_moment(session.get('last_event'))
    if moment is None or counts is None or now - moment > timedelta(minutes=TELEMETRY_WINDOW_MINUTES):
        return False
    requests, errors, results, failures = counts
    failed = errors + failures
    return failed >= TELEMETRY_ERROR_MIN and failed >= TELEMETRY_ERROR_RATIO * (requests + results)


def telemetry_anomalies(health, now):
    telemetry = health.get('telemetry')
    sessions = telemetry.get('sessions') if isinstance(telemetry, dict) else None
    found = []
    for session in sessions if isinstance(sessions, list) else []:
        if (isinstance(session, dict) and is_text(session.get('project')) and is_text(session.get('session_id'))
                and failing_telemetry_session(session, now)):
            host = session.get('host')
            qualifier = f'{host}/' if host in NEW_TELEMETRY_HOSTS else ''
            found.append(anomaly('telemetry_errors', f"{session['project']}/{qualifier}{session['session_id']}", []))
    return found


def unreachable_anomalies(url, services):
    return [] if services.probe(url) else [anomaly('dashboard_unreachable', 'dashboard', [])]


def read_health(root, services):
    """(server, factory_health) with the shapes this script reads checked; raises WatchError(CODE_LINE) otherwise."""
    server = services.load_server()
    try:
        health = server.build_dashboard(root)['factory_health']
        if (isinstance(health['status_runner'], dict) and isinstance(health['unresponsive_workers'], list)
                and isinstance(health['orphaned_tasks'], list)):
            return server, health
    except Exception:  # the projection of the dashboard code must never surface as a traceback
        pass
    raise WatchError(CODE_LINE)


def evaluate(root, url, services):
    """The Scan of the mailbox now: anomalies, and the detectors whose answer is unknown."""
    try:
        server, health = read_health(root, services)
    except WatchError:
        return Scan('unknown', [], frozenset(DETECTORS))
    found = [*stale_runner_anomalies(root, health), *orphaned_anomalies(root, health), *refused_anomalies(root),
             *unreachable_anomalies(url, services)]
    unknown = frozenset()
    now = services.clock()
    found += telemetry_anomalies(health, now)
    gate_requests = gate_request_anomalies(root, now, services)
    if gate_requests is None:
        unknown = frozenset({'gate_request_waiting'})
    else:
        found += gate_requests
    if health['status_runner'].get('state') == 'fresh':
        found += [*unresponsive_anomalies(root, health), *blocked_anomalies(root, server)]
    else:
        unknown |= HEALTH_DEPENDENT
    distinct = {counter_key(item['detector'], item['subject']): item for item in reversed(found)}
    ordered = sorted(distinct.values(), key=lambda item: (item['detector'], item['subject']))
    return Scan('ok', ordered, unknown)


# Counters and incidents

def narrow_counters(value):
    """The counters of a watch-run record that are well formed; anything else is dropped."""
    counters = {}
    for key, counter in value.items() if isinstance(value, dict) else ():
        detector, subject = split_key(key) if isinstance(key, str) else ('', '')
        if (detector in DETECTORS and subject and isinstance(counter, dict) and is_count(counter.get('seen'))
                and is_count(counter.get('clear')) and parse_slot(counter.get('since')) is not None
                and parse_slot(counter.get('last_present')) is not None):
            counters[key] = {name: counter[name] for name in ('seen', 'clear', 'since', 'last_present')}
    return counters


def newest_watch_run(root, before=None):
    """(moment, record) of the newest readable watch-run, before the slot given; names are read newest first."""
    folder = root / WATCH_RUN_FOLDER
    named = ((slot_of_watch_run_name(name), name) for name in list_names(folder))
    slots = sorted(((moment, name) for moment, name in named if moment is not None and (before is None or moment < before)),
                   reverse=True)
    for moment, name in slots:
        record = read_record(root, folder / name)
        if record is not None and record.get('type') == 'watch_run' and parse_slot(record.get('slot')) == moment:
            return moment, record
    return None


def previous_counters(root, slot_time):
    """The counters of the watch-run with the newest slot before slot_time; empty when there is none."""
    found = newest_watch_run(root, slot_time)
    return narrow_counters(found[1].get('counters')) if found else {}


class Incident(NamedTuple):
    id: str
    detector: str
    subject: str
    first_seen: str
    anomaly_since: str
    resolved: bool
    resolved_at: object


def read_incident(root, name):
    folder = root / INCIDENT_FOLDER / name
    opened = read_record(root, folder / 'opened.json')
    valid = (opened is not None and opened.get('type') == 'incident_opened' and opened.get('id') == name
             and isinstance(opened.get('detector'), str) and opened['detector'] in DETECTORS and is_text(opened.get('subject'))
             and parse_slot(opened.get('first_seen')) is not None and parse_slot(opened.get('anomaly_since')) is not None)
    if not valid:
        return None
    resolved_path = folder / 'resolved.json'
    resolved = os.path.lexists(resolved_path)
    closing = read_record(root, resolved_path) if resolved else None
    resolved_at = closing.get('resolved_at') if closing and closing.get('id') == name else None
    return Incident(name, opened['detector'], opened['subject'], opened['first_seen'], opened['anomaly_since'],
                    resolved, resolved_at)


def load_incidents(root):
    folder = root / INCIDENT_FOLDER
    found = (read_incident(root, name) for name in list_names(folder) if canonical_uuid(name) and not (folder / name).is_symlink())
    return [incident for incident in found if incident is not None]


class Plan(NamedTuple):
    counters: dict
    opened: list
    resolved: list


def seen_again(old, slot):
    if old and old['seen'] > 0:
        return {'seen': old['seen'] + 1, 'clear': 0, 'since': old['since'], 'last_present': slot}
    return {'seen': 1, 'clear': 0, 'since': slot, 'last_present': slot}


def not_seen(old):
    return {'seen': 0, 'clear': old['clear'] + 1, 'since': old['since'], 'last_present': old['last_present']}


def advance_counters(previous, present, unknown, slot):
    """The counters after one tick: unknown detectors carry over unchanged, the others count the tick."""
    counters = {}
    for key in previous.keys() | present.keys():
        old = previous.get(key)
        if split_key(key)[0] in unknown:
            counters[key] = old
        else:
            counters[key] = seen_again(old, slot) if key in present else not_seen(old)
    return {key: counter for key, counter in counters.items() if counter}


def whole_minutes(start, end):
    return max(0, int((parse_slot(end) - parse_slot(start)).total_seconds() // 60))


def opened_record(detector, subject, slot, counter, found, recorded_at):
    return {'id': incident_id(detector, subject, slot), 'type': 'incident_opened', 'detector': detector,
            'subject': subject, 'first_seen': slot, 'anomaly_since': counter['since'], 'cause': found['cause'],
            'evidence': found['evidence'], 'recorded_at': recorded_at}


def resolved_record(incident, counter, slot, recorded_at):
    return {'id': incident.id, 'type': 'incident_resolved', 'detector': incident.detector, 'subject': incident.subject,
            'first_seen': incident.first_seen, 'anomaly_since': incident.anomaly_since,
            'last_seen': counter['last_present'], 'resolved_at': slot,
            'duration_minutes': whole_minutes(incident.anomaly_since, slot), 'recorded_at': recorded_at}


def seeded_counters(previous, open_by_key):
    """The previous counters plus a neutral counter for every open incident that has none."""
    seeded = dict(previous)
    for key, incident in open_by_key.items():
        seeded.setdefault(key, {'seen': 0, 'clear': 0, 'since': incident.anomaly_since, 'last_present': incident.first_seen})
    return seeded


def plan_tick(previous, scan, incidents, slot, recorded_at):
    """The counters and the incident records of one tick; pure, so a re-run of the same slot plans the same records."""
    present = {counter_key(item['detector'], item['subject']): item for item in scan.anomalies}
    open_by_key = {counter_key(i.detector, i.subject): i for i in sorted(incidents, key=lambda i: i.first_seen) if not i.resolved}
    closed_now = {counter_key(i.detector, i.subject): i for i in incidents if i.resolved and i.resolved_at == slot}
    counters = advance_counters(seeded_counters(previous, open_by_key), present, scan.unknown_detectors, slot)
    opened, resolved = {}, {}
    for key, counter in sorted(counters.items()):
        detector, subject = split_key(key)
        rule, existing = DETECTORS[detector], open_by_key.get(key)
        if detector in scan.unknown_detectors:
            continue
        if counter['seen'] >= rule.open_after and (existing is None or existing.first_seen == slot):
            opened[key] = opened_record(detector, subject, slot, counter, present[key], recorded_at)
        elif counter['clear'] >= rule.resolve_after and (existing or closed_now.get(key)):
            resolved[key] = resolved_record(existing or closed_now[key], counter, slot, recorded_at)
    still_open = (set(open_by_key) - set(resolved)) | set(opened)
    kept = {key: counter for key, counter in counters.items()
            if key in still_open or split_key(key)[0] in scan.unknown_detectors
            or counter['clear'] < DETECTORS[split_key(key)[0]].resolve_after}
    return Plan(kept, list(opened.values()), list(resolved.values()))


# Tick

class Outcome(NamedTuple):
    published: bool
    status: str


def watch_run_record(slot, recorded_at, scan, plan):
    return {'id': watch_run_id(slot), 'type': 'watch_run', 'slot': slot, 'recorded_at': recorded_at,
            'status': scan.status, 'anomalies': scan.anomalies, 'counters': plan.counters,
            'opened': sorted(record['id'] for record in plan.opened),
            'resolved': sorted(record['id'] for record in plan.resolved)}


def publish_incidents(root, plan):
    for record in plan.opened:
        publish_record(root, (INCIDENT_FOLDER, record['id']), 'opened.json', record)
    for record in plan.resolved:
        publish_record(root, (INCIDENT_FOLDER, record['id']), 'resolved.json', record)


def record_tick(root, url, now, services):
    """Record the slot of now once; a repeated tick in the same slot changes nothing."""
    slot_time = floor_to_slot(now)
    slot, recorded_at = format_slot(slot_time), format_timestamp(now)
    name = watch_run_name(slot_time)
    with incident_lock(root):
        if os.path.lexists(root / WATCH_RUN_FOLDER / name):
            return Outcome(False, 'existing')
        scan = evaluate(root, url, services)
        plan = plan_tick(previous_counters(root, slot_time), scan, load_incidents(root), slot, recorded_at)
        publish_incidents(root, plan)
        publish_record(root, (WATCH_RUN_FOLDER,), name, watch_run_record(slot, recorded_at, scan, plan))
    return Outcome(True, scan.status)


# Watcher lock and state file

def open_watcher_lock(root):
    descriptor = os.open(root / WATCHER_LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise WatchError(FAILURE_LINE)
    return descriptor


def watcher_lock_busy(root):
    """True while a watcher holds the lock; creates nothing."""
    try:
        descriptor = os.open(root / WATCHER_LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    with os.fdopen(descriptor, 'rb') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def valid_state(value):
    pid = value.get('pid') if isinstance(value, dict) else None
    return isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 and isinstance(value.get('dashboard_url'), str)


def read_state(root):
    """The watcher state in its file, or None while it is empty, partial or invalid."""
    try:
        descriptor = os.open(root / WATCHER_LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, 'rb') as stream:
            raw = stream.read(MAX_STATE_BYTES + 1)
        value = json.loads(raw.decode('utf-8')) if len(raw) <= MAX_STATE_BYTES else None
    except (OSError, ValueError, RecursionError):
        return None
    return value if valid_state(value) else None


def read_busy_state(root, services):
    """The state of the watcher that holds the lock once two reads one pause apart agree; at most 5 s.

    Raises RunnerGone as soon as the lock is free again."""
    previous = None
    for _ in range(STATE_ATTEMPTS):
        state = read_state(root)
        if state and state == previous:
            return state
        if not watcher_lock_busy(root):
            raise RunnerGone
        previous = state
        pause(services)
    raise WatchError(STATE_LINE)


def write_state(descriptor, state):
    """Replace the content of the locked file: truncate, write, fsync."""
    data = json.dumps(state).encode('utf-8')
    os.ftruncate(descriptor, 0)
    os.lseek(descriptor, 0, os.SEEK_SET)
    while data:
        data = data[os.write(descriptor, data):]
    os.fsync(descriptor)


# Watcher loop

def seconds_until_next_slot(now, slot_time):
    return (slot_time + timedelta(minutes=SLOT_MINUTES) - now).total_seconds()


def wait_for_next_slot(slot_time, services, stop):
    """Wait in steps against the wall clock until the slot of slot_time is over or stop is set."""
    while not stop.is_set():
        remaining = seconds_until_next_slot(services.clock(), slot_time)
        if remaining <= 0:
            return
        services.wait(stop, min(WAIT_STEP_SECONDS, remaining))


def run_loop(root, url, services, stop):
    """Tick for the current slot at once and at every boundary until stop is set."""
    while not stop.is_set():
        now = services.clock()
        try:
            record_tick(root, url, now, services)
        except Exception:  # the loop outlives any failing tick and has no output to print it to
            pass
        wait_for_next_slot(floor_to_slot(now), services, stop)


@contextlib.contextmanager
def stop_on_signals():
    """A StopRequest that SIGTERM and SIGINT raise; the previous handlers return when the block ends."""
    stop = StopRequest()

    def handler(signum, frame):
        stop.set()
    previous = {number: signal.signal(number, handler) for number in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield stop
    finally:
        for number, old in previous.items():
            signal.signal(number, old)
        stop.close()


def claim_watcher_lock(root, descriptor):
    """Refuse unless descriptor is this root's watcher lock and its exclusive lock can be taken."""
    try:
        held, named = os.fstat(descriptor), os.lstat(root / WATCHER_LOCK)
        if not stat.S_ISREG(held.st_mode) or (held.st_dev, held.st_ino) != (named.st_dev, named.st_ino):
            raise WatchError(START_LINE)
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise WatchError(START_LINE) from None


# Commands

def command_scan(root, args, services):
    scan = evaluate(root, args.dashboard_url, services)
    if scan.status != 'ok':
        raise WatchError(CODE_LINE, output=json.dumps({'status': 'unknown', 'reason': 'code_not_loaded'}))
    return json.dumps({'slot': format_slot(floor_to_slot(services.clock())), 'status': scan.status,
                       'anomalies': scan.anomalies}, indent=2, ensure_ascii=False, allow_nan=False)


def command_tick(root, args, services):
    outcome = record_tick(root, args.dashboard_url, services.clock(), services)
    if outcome.status == 'unknown':
        raise WatchError(CODE_LINE)
    return 'published' if outcome.published else 'existing'


def command_run(root, args, services):
    claim_watcher_lock(root, args.lock_fd)
    state = {'pid': os.getpid(), 'started_at': format_timestamp(services.clock()),
             'dashboard_url': args.dashboard_url, 'token': args.token}
    with stop_on_signals() as stop:
        try:
            write_state(args.lock_fd, state)
            run_loop(root, args.dashboard_url, services, stop)
        finally:
            os.ftruncate(args.lock_fd, 0)
    return None


def watcher_arguments(root, url, descriptor, token):
    return ['--root', str(root), 'run', '--dashboard-url', url, '--lock-fd', str(descriptor), '--token', token]


def await_started_state(root, token, services):
    for _ in range(START_ATTEMPTS):
        state = read_state(root)
        if state and state.get('token') == token:
            return
        pause(services)
    raise WatchError(START_LINE)


def start_watcher(root, url, descriptor, services):
    token = secrets.token_hex(16)
    try:
        services.spawn_watcher(watcher_arguments(root, url, descriptor, token), descriptor)
    except OSError:
        raise WatchError(START_LINE) from None
    await_started_state(root, token, services)
    return 'started'


def take_watcher_lock(descriptor, services):
    """True when the exclusive lock was taken, False when a watcher holds it; a mere probe is waited out."""
    for _ in range(START_ATTEMPTS):
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            pass
        try:
            fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        pause(services)
    raise WatchError(STATE_LINE)


def command_start(root, args, services):
    descriptor = open_watcher_lock(root)
    try:
        for _ in range(START_ATTEMPTS):
            if take_watcher_lock(descriptor, services):
                os.ftruncate(descriptor, 0)
                return start_watcher(root, args.dashboard_url, descriptor, services)
            try:
                read_busy_state(root, services)
                return 'running'
            except RunnerGone:
                continue
        raise WatchError(STATE_LINE)
    finally:
        os.close(descriptor)


def command_stop(root, args, services):
    if not watcher_lock_busy(root):
        return 'not_running'
    try:
        state = read_busy_state(root, services)
    except RunnerGone:
        return 'not_running'
    try:
        services.send_signal(state['pid'], signal.SIGTERM)
    except ProcessLookupError:
        pass
    except OSError:
        raise WatchError(STOP_LINE) from None
    for _ in range(STOP_ATTEMPTS):
        if not watcher_lock_busy(root):
            return 'stopped'
        pause(services)
    raise WatchError(STOP_LINE)


def watcher_fields(root, services):
    no_watcher = {'running': False, 'pid': None, 'started_at': None}
    if not watcher_lock_busy(root):
        return no_watcher
    try:
        state = read_busy_state(root, services)
    except RunnerGone:
        return no_watcher
    return {'running': True, 'pid': state['pid'], 'started_at': state.get('started_at')}


def command_status(root, args, services):
    newest = newest_watch_run(root)
    report = watcher_fields(root, services)
    report['last_slot'] = format_slot(newest[0]) if newest else None
    return json.dumps(report, indent=2, allow_nan=False)


# Command line

def dashboard_url(text):
    """The URL when it is http://127.0.0.1:<port> or http://localhost:<port>; no path, no credentials."""
    match = LOOPBACK_URL.fullmatch(text)
    if not match or not 1 <= int(match.group(2)) <= 65535:
        raise ValueError(text)
    return text


def positive_integer(text):
    number = int(text)
    if number < 1:
        raise ValueError(text)
    return number


def build_parser():
    parser = QuietParser(add_help=False, allow_abbrev=False)
    parser.add_argument('--root', type=Path)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in COMMANDS:
        command = commands.add_parser(name, add_help=False, allow_abbrev=False)
        command.add_argument('--root', type=Path, default=argparse.SUPPRESS)
        if name in ('scan', 'tick', 'start', 'run'):
            command.add_argument('--dashboard-url', type=dashboard_url, default=DEFAULT_DASHBOARD_URL)
        if name == 'run':
            command.add_argument('--lock-fd', type=positive_integer, required=True)
            command.add_argument('--token', required=True)
    return parser


COMMANDS = {'scan': command_scan, 'tick': command_tick, 'start': command_start, 'stop': command_stop,
            'status': command_status, 'run': command_run}


def resolve_root(named_root):
    if named_root is None and not (MAILBOX / REGISTRY).is_file():
        raise WatchError(NO_REGISTRY_LINE)
    try:
        root = (named_root if named_root is not None else MAILBOX).resolve()
    except (OSError, RuntimeError):
        raise WatchError(MAILBOX_LINE) from None
    if not root.is_dir():
        raise WatchError(MAILBOX_LINE)
    return root


def execute(args, services):
    root = resolve_root(args.root)
    try:
        return COMMANDS[args.command](root, args, services)
    except ANTICIPATED_FAILURES:
        raise WatchError(FAILURE_LINE) from None


def main(argv=None, services=None):
    """Run one command; returns the exit status. Failures print one fixed line on standard error."""
    try:
        args = build_parser().parse_args(argv)
        result = execute(args, services or Services())
    except WatchError as error:
        if error.output:
            print(error.output)
        print(error.line, file=sys.stderr)
        return error.status
    if result is not None:
        print(result)
    return 0


if __name__ == '__main__':
    sys.exit(main())

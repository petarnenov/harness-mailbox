"""Controller-side coordinator checkpoint, standby runner and registration cutover."""
from argparse import Namespace
from functools import cache

import coordinator_action
import issue_snapshots
import next_work
import pending_wake_work
import status_round
import status_round_runner as runner
import work_wake


def checkpoint(root, source_session):
    """Called under the action lock before the team publishes its pending journal."""
    from jira_sync import has_apply_lease
    if has_apply_lease(root):
        raise coordinator_action.Held()
    view = pending_wake_work.PendingWork(root, None, status_round)
    source_session = cache(source_session)
    hosts = {'claude': 'claude', 'claude code': 'claude', 'codex': 'codex',
             'copilot': 'copilot', 'github copilot': 'copilot'}
    matches = []
    for path, record in view.records('sessions', identity=None):
        if (record.get('role') != 'orchestrator' or record.get('status') in pending_wake_work.TERMINAL
                or record.get('working_directory') != str(root)):
            continue
        native = record.get('session_id')
        host = record.get('host')
        harness = hosts.get(host.strip().casefold()) if isinstance(host, str) else None
        if harness and coordinator_action.canonical_uuid(native) and source_session(harness) == native:
            matches.append((path, record))
    if len(matches) != 1:
        raise coordinator_action.Held()
    (path, registration), = matches
    endpoint = registration.get('agent_id') or registration['session_id']
    if not coordinator_action.canonical_uuid(endpoint) or view.registration('orchestrator', endpoint) != registration:
        raise coordinator_action.Held()
    return {'coordinator_endpoint': endpoint,
            'coordinator_prior_hold': work_wake.control_state(root, endpoint),
            'coordinator_source_registration': str(path.relative_to(root)),
            'coordinator_source_record': registration,
            'coordinator_goal': next_work.read_goal(root, endpoint)}


def stop_runner(root, operation):
    return runner.command_stop(root, Namespace(), status_round, runner.Services())


def prepare_runner(root, operation):
    args = Namespace(endpoint=operation['coordinator_endpoint'], transition_id=operation['id'])
    return runner.command_start(root, args, status_round, runner.Services())


def activate(root, operation):
    """Publish replacement registration while the action lock and pending fence still hold."""
    endpoint, native, operation_id = (
        operation['coordinator_endpoint'], operation['coordinator_native_id'], operation['id'])
    if not all(map(coordinator_action.canonical_uuid, (endpoint, native, operation_id))):
        raise coordinator_action.Held()
    services = runner.Services()
    state = runner.read_busy_state(root, services)
    if state.get('endpoint') != endpoint or state.get('transition_id') != operation_id:
        raise coordinator_action.Held()
    source_path = root / operation['coordinator_source_registration']
    sessions = root / 'sessions'
    if (source_path.parent != sessions or source_path.resolve() != source_path
            or source_path.suffix != '.json'):
        raise coordinator_action.Held()
    previous = operation['coordinator_source_record']
    directory = root / '.copilot-mailbox-transition'
    history = directory / operation_id
    for folder in (directory, history):
        if folder.resolve() != folder:
            raise coordinator_action.Held()
        folder.mkdir(exist_ok=True, mode=0o700)
        if folder.stat().st_mode & 0o077:
            raise coordinator_action.Held()
    archive = history / 'coordinator-registration.json'
    try:
        issue_snapshots.publish_new_json(archive, previous)
    except FileExistsError:
        if status_round.receive.envelope(archive) != previous:
            raise coordinator_action.Held() from None
    timestamp = runner.format_timestamp(services.clock())
    host, transport = {'claude': ('Claude Code', 'claude_sessions'), 'codex': ('Codex', 'codex_tui'),
                       'copilot': ('GitHub Copilot', 'mailbox_files')}[operation['coordinator_host']]
    current = status_round.receive.envelope(source_path)
    replacement = dict(previous, role='orchestrator', project=None, agent_id=endpoint,
                       session_id=native, host=host, transport=transport, working_directory=str(root),
                       last_seen_at=timestamp, registered_at=timestamp, status='registered',
                       transition_id=operation_id)
    if current.get('transition_id') != operation_id:
        if current != previous:
            raise coordinator_action.Held()
        issue_snapshots.replace_json(source_path, replacement)
    elif any(current.get(key) != replacement[key] for key in
             ('role', 'agent_id', 'session_id', 'host', 'working_directory')):
        raise coordinator_action.Held()
    work_wake.store_control(root, endpoint, operation['coordinator_prior_hold'], timestamp)

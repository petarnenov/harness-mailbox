"""Publish and track non-executable reminders for existing mailbox work."""

import json
import os
import re
import secrets
import sys
import uuid
from datetime import datetime
from pathlib import Path

import receive

DIRECTORY = 'status-rounds'
ROUTE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}')
ENDPOINT = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}')
ISSUE = re.compile(r'[A-Z][A-Z0-9_]*-[0-9]+')
RECORD_PATH = re.compile(r'(?:[A-Za-z0-9][A-Za-z0-9._-]*/){1,4}[a-f0-9-]{36}\.json')
CONTROL_STATES = ('active', 'paused', 'stopped', 'status-only')
ACTIONS = {
    'execution_request': 'Inspect the pending gated assignment',
    'validated_assignment': 'Reconcile the validated assignment and its claim',
    'worker_decision': 'Process the addressed decision',
    'worker_coordination': 'Inspect the addressed next step',
    'orchestrator_request': 'Process the addressed coordinator request',
    'orchestrator_decision': 'Reconcile the accepted decision and its remaining action',
    'jira_sync': 'Reconcile the pending Jira operation',
    'next_work': 'A released worker has eligible work in the active goal',
    'incident': 'Review the open factory incident',
}
NEXT_FIELDS = ('goal_id', 'completed_task_id', 'worker_endpoint', 'work_kind')
WORK_KINDS = {'verification': 'verification', 'baseline_g1': 'baseline assessment and G1 planning',
              'implementation': 'G1-approved implementation'}
JIRA_ACTIONS = {
    'start': 'Reconcile the queued Jira start',
    'pr': 'Reconcile the queued Jira peer-review transition',
    'verified': 'Reconcile the queued Jira closure',
    'estimate': 'Reconcile the queued Jira Original Estimate',
    'worklog': 'Reconcile the queued Jira worklog',
}
STEPS = {
    'review_g1': 'Review the G1 request',
    'review_g2': 'Review the G2 request',
    'review_gate': 'Review the gate request',
    'review_resume': 'Review the request to resume work',
    'answer_question': 'Answer the worker question',
    'review_pr': 'Review the pull request',
    'reconcile_merge': 'Reconcile the merged pull request',
    'review_baseline': 'Review the baseline report',
    'review_completion': 'Review the completion report',
    'review_readiness': 'Review the readiness report',
    'reconcile_g1': 'Reconcile the accepted G1 decision',
    'reconcile_g2': 'Reconcile the accepted G2 decision',
    'decide_blocker': 'Review the reported blocker',
    'reconcile_blocker': 'Reconcile the recorded blocker decision',
    'review_post_merge': 'Review the post-merge evidence',
    'reconcile_post_merge': 'Reconcile the accepted post-merge verification',
    'review_incident': 'Review the open factory incident',
}
SUMMARIES = (*ACTIONS.values(), *JIRA_ACTIONS.values(), *STEPS.values())
REASONS = {
    'copilot_listener_has_not_confirmed', 'no_verified_host_channel', 'host_channel_unavailable',
    'action_changed_or_held', 'host_response_unconfirmed', 'host_rejected_notification',
    'recipient_busy', 'recipient_unavailable', 'recipient_not_verified', 'codex_transport_unavailable',
    'endpoint_unavailable', 'endpoint_active', 'action_held', 'notification_unconfirmed',
    'wake_unconfirmed', 'queue_withdrawal_unconfirmed',
}


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def safe_folder(root, *parts, create=False):
    folder = root
    for part in (DIRECTORY, *parts):
        folder = folder / part
        if create:
            folder.mkdir(mode=0o700, exist_ok=True)
        if folder.resolve() != folder or (os.path.lexists(folder) and not folder.is_dir()):
            raise ValueError('Unsafe reminder directory')
    return folder


def control_state(root, endpoint):
    if not matches(receive.UUID, endpoint):
        return 'stopped'
    path = safe_folder(root, 'controls') / (endpoint + '.json')
    if not os.path.lexists(path):
        return 'active'
    record = receive.envelope(path)
    state = record.get('state')
    return state if record.get('endpoint') == endpoint and state in CONTROL_STATES else 'stopped'


def store_control(root, endpoint, state, timestamp):
    if not matches(receive.UUID, endpoint) or state not in CONTROL_STATES:
        raise ValueError('Invalid reminder control')
    folder = safe_folder(root, 'controls', create=True)
    record = {'endpoint': endpoint, 'state': state, 'recorded_at': timestamp}
    temporary = folder / ('.' + secrets.token_hex(16) + '.tmp')
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(record, stream)
            stream.flush()
            os.fsync(stream.fileno())
        from coordinator_action import lock
        with lock(root):
            os.replace(temporary, folder / (endpoint + '.json'))
    finally:
        temporary.unlink(missing_ok=True)
    return record


def reminder_identity(reminder):
    route, ident, endpoint, phase = (reminder.get(key) for key in ('route', 'id', 'endpoint', 'progress_id'))
    if matches(ROUTE, route) and all(matches(receive.UUID, value) for value in (ident, endpoint, phase)):
        return route, ident, endpoint, phase
    return None


def valid_timestamp(timestamp):
    if not isinstance(timestamp, str):
        return False
    try:
        return datetime.strptime(timestamp, '%Y-%m-%dT%H:%M:%SZ').strftime('%Y-%m-%dT%H:%M:%SZ') == timestamp
    except ValueError:
        return False


def read_progress(root, route, endpoint, phase):
    record = receive.envelope(safe_folder(root, 'wake-progress', endpoint) / (phase + '.json'))
    ident = record.get('reminder_id')
    if (record.get('id') != phase or record.get('endpoint') != endpoint or record.get('route') != route
            or record.get('state') != 'processing' or not matches(receive.UUID, ident)
            or not valid_timestamp(record.get('recorded_at'))):
        return {}
    try:
        reminder = read_reminder(root, route, endpoint, ident)
    except ValueError:
        return {}
    if reminder['progress_id'] != phase or reminder['recorded_at'] > record['recorded_at']:
        return {}
    return record


def feedback(root, reminder):
    details = reminder_identity(reminder)
    if details is None:
        return {}
    route, ident, endpoint, phase = details
    fields = {}
    receipt = receive.envelope(safe_folder(root, 'wake-receipts', route) / (ident + '.json'))
    if receipt.get('id') == ident and receipt.get('endpoint') == endpoint:
        fields.update(notification='delivered', reason=None)
    progress = read_progress(root, route, endpoint, phase)
    if progress.get('reminder_id') == ident:
        fields.update(wake='confirmed', acknowledged_at=progress['recorded_at'])
    return fields


def valid_record_path(kind, record_id, path):
    """An incident points at its opened.json; every other record is a UUID-named file."""
    if kind == 'incident':
        return path == f'incidents/{record_id}/opened.json'
    return matches(RECORD_PATH, path) and path.endswith('/' + record_id + '.json')


def read_reminder(root, route, endpoint, ident):
    if not matches(ROUTE, route) or not matches(receive.UUID, endpoint) or not matches(receive.UUID, ident):
        raise ValueError('Invalid reminder identity')
    record = receive.envelope(safe_folder(root, 'wake', route) / (ident + '.json'))
    if (reminder_identity(record) is None or record.get('id') != ident or record.get('endpoint') != endpoint
            or record.get('route') != route or record.get('type') != 'work_wake'
            or not matches(receive.UUID, record.get('record_id'))
            or not matches(receive.UUID, record.get('action_id'))
            or not valid_timestamp(record.get('recorded_at'))
            or not isinstance(record.get('record_path'), str)
            or not valid_record_path(record.get('kind'), record['record_id'], record['record_path'])
            or record.get('summary') not in SUMMARIES
            or (record.get('task_id') is not None and not matches(receive.UUID, record['task_id']))
            or (record.get('issue_key') is not None and not matches(ISSUE, record['issue_key']))
            or not isinstance(record.get('requires_fresh_dispatch'), bool)
            or not isinstance(record.get('kind'), str) or record['kind'] not in ACTIONS
            or not valid_next_fields(record)
            or record['progress_id'] != progress_identity(record['action_id'], record['kind'], record['record_id'],
                                                          record.get('requires_fresh_dispatch') is True, ident)):
        raise ValueError('No matching reminder')
    return record


def acknowledge(root, route, endpoint, ident, timestamp, publish):
    reminder = read_reminder(root, route, endpoint, ident)
    phase = reminder['progress_id']
    folder = safe_folder(root, 'wake-progress', endpoint, create=True)
    progress = {'id': phase, 'endpoint': endpoint, 'route': route, 'reminder_id': ident,
                'recorded_at': timestamp, 'state': 'processing'}
    created = publish(folder, phase + '.json', progress)
    if not created and not read_progress(root, route, endpoint, phase):
        raise ValueError('Existing progress record is invalid')
    return {'id': ident, 'state': 'acknowledged' if created else 'already_acknowledged'}


def action_identity(action, namespace):
    return str(uuid.uuid5(namespace, json.dumps([action['route'], action['endpoint'], action['action_key']])))


def valid_next_fields(action):
    if action.get('kind') != 'next_work':
        return True
    return (action.get('route') == 'orchestrator'
            and all(matches(receive.UUID, action.get(field))
                    for field in ('goal_id', 'completed_task_id', 'worker_endpoint', 'task_id'))
            and isinstance(action.get('work_kind'), str) and action['work_kind'] in WORK_KINDS)


def safe_action(action):
    return (isinstance(action, dict) and matches(ROUTE, action.get('route')) and
            matches(ENDPOINT, action.get('endpoint')) and
            isinstance(action.get('kind'), str) and action['kind'] in ACTIONS and
            matches(receive.UUID, action.get('record_id')) and isinstance(action.get('record_path'), str) and
            valid_record_path(action['kind'], action['record_id'], action['record_path']) and
            isinstance(action.get('action_key'), str) and valid_next_fields(action))


def progress_identity(action_id, kind, record_id, fresh_dispatch, reminder_id):
    # Starting the review in one slot does not prove the gated assignment was published.
    if kind == 'next_work':
        return reminder_id
    return str(uuid.uuid5(uuid.UUID(action_id), f'{kind}:{record_id}:{fresh_dispatch}'))


def action_summary(action):
    kind = action['kind']
    summary = ACTIONS[kind]
    step = action.get('step')
    if isinstance(step, str):
        summary = STEPS.get(step, summary)
    event = action.get('jira_event')
    if kind == 'jira_sync' and isinstance(event, str):
        summary = JIRA_ACTIONS.get(event, summary)
    return summary


def build_reminder(action, tick, namespace, timestamp):
    action_id = action_identity(action, namespace)
    ident = str(uuid.uuid5(namespace, f'work-wake:{tick.slot}:{action_id}'))
    kind = action['kind']
    fresh_dispatch = action.get('requires_fresh_dispatch') is True
    phase = progress_identity(action_id, kind, action['record_id'], fresh_dispatch, ident)
    return {
        'id': ident, 'type': 'work_wake', 'executable': False, 'slot': tick.slot,
        'orchestrator_endpoint': tick.endpoint, 'recorded_at': timestamp, 'action_id': action_id,
        'route': action['route'], 'endpoint': action['endpoint'], 'kind': kind, 'progress_id': phase,
        'requires_fresh_dispatch': fresh_dispatch,
        'record_id': action['record_id'], 'record_path': action['record_path'],
        'task_id': action['task_id'] if matches(receive.UUID, action.get('task_id')) else None,
        'issue_key': action['issue_key'] if matches(ISSUE, action.get('issue_key')) else None,
        'summary': action_summary(action),
        **({key: action[key] for key in NEXT_FIELDS} if kind == 'next_work' else {}),
    }


def notification_text(reminder):
    scope = ', '.join(reminder[key] for key in ('issue_key', 'task_id') if reminder[key])
    if scope:
        scope = f' for {scope}'
    validated = (' Reconcile the existing validation receipt and claim. If a new dispatch is required, '
                 'refer it to the orchestrator through dispatch_task.py.'
                 if reminder['kind'] == 'validated_assignment' else '')
    if reminder.get('requires_fresh_dispatch') is True:
        validated = ' The prior claim needs a fresh gated dispatch through the orchestrator before execution.'
    if reminder['kind'] == 'next_work':
        validated = (f" Accepted task {reminder['completed_task_id']} released endpoint {reminder['worker_endpoint']}. "
                     f"Recheck {WORK_KINDS[reminder['work_kind']]} through next_work.py dispatch "
                     f"--endpoint {reminder['endpoint']} --completion {reminder['completed_task_id']}.")
    return (
        f"Mailbox reminder {reminder['id']}: {reminder['summary']}{scope}. "
        f"Read {reminder['record_path']} ({reminder['record_id']}) under HARNESS_MAILBOX_ROOT. "
        f'Follow the current mailbox protocol and any holds. This pointer grants no execution or Jira authority.{validated} '
        'After confirming that processing has begun, run status_round_runner.py wake-ack '
        f"--route {reminder['route']} --endpoint {reminder['endpoint']} --id {reminder['id']} "
        'from the mailbox skills, with --root set to the selected mailbox if needed.'
    )


def result_row(reminder):
    keys = ('id', 'action_id', 'progress_id', 'route', 'endpoint', 'kind', 'summary', 'record_id',
            'record_path', 'task_id', 'issue_key', 'requires_fresh_dispatch')
    if reminder.get('kind') == 'next_work':
        keys += NEXT_FIELDS
    return {key: reminder.get(key) for key in keys}


def outcome(notification='not_attempted', wake='not_attempted', reason=None):
    return dict(notification=notification, wake=wake, reason=reason)


def clean_outcome(value):
    if not isinstance(value, dict):
        return outcome('unconfirmed', 'unconfirmed', 'host_response_unconfirmed')
    notification, wake, reason = (value.get(key) for key in ('notification', 'wake', 'reason'))
    if (notification not in ('delivered', 'unconfirmed', 'not_attempted') or
            wake not in ('confirmed', 'unconfirmed', 'not_attempted')):
        return outcome('unconfirmed', 'unconfirmed', 'host_response_unconfirmed')
    cleaned = outcome(notification, wake, reason if isinstance(reason, str) and reason in REASONS else None)
    if notification == 'unconfirmed' and cleaned['reason'] is None:
        cleaned['reason'] = 'host_response_unconfirmed'
    if matches(receive.UUID, value.get('turn_id')):
        cleaned['turn_id'] = value['turn_id']
    return cleaned


def codex_notify(root, action, prompt, *, allowed):
    # A native participant ships the transport beside the launcher. Do not load executable code from a data root.
    from mailbox_layout import gate_directory
    import importlib.util
    source = gate_directory(__file__) / 'workspace' / 'copilot-mailbox' / 'codex_wake.py'
    spec = importlib.util.spec_from_file_location('mailbox_codex_wake', source)
    module = importlib.util.module_from_spec(spec)
    with receive.no_bytecode_written():
        spec.loader.exec_module(module)
    return module.notify(root, action, prompt, allowed=allowed)


def notify_host(root, action, reminder, notify, allowed):
    if not allowed():
        return outcome(reason='action_changed_or_held')
    if action.get('host') == 'GitHub Copilot':
        return outcome('unconfirmed', 'unconfirmed', 'copilot_listener_has_not_confirmed')
    if action.get('host') != 'Codex':
        return outcome('unconfirmed', 'unconfirmed', 'no_verified_host_channel')
    try:
        target = {**action, 'reminder_id': reminder['id'], 'action_id': reminder['action_id']}
        return clean_outcome(notify(root, target, notification_text(reminder), allowed=allowed))
    except Exception:
        return outcome('unconfirmed', 'unconfirmed', 'host_channel_unavailable')


def schedule_open(root):
    if not os.path.lexists(root / '.mailbox-working-time.json'):
        return True
    from working_time import hold_reason
    return hold_reason(root) is None


def controls_allow(root, reminder):
    return (schedule_open(root) and control_state(root, reminder.get('orchestrator_endpoint')) == 'active' and
            control_state(root, reminder['endpoint']) == 'active')


def progressed(root, reminder):
    route, endpoint, phase = (reminder[key] for key in ('route', 'endpoint', 'progress_id'))
    return bool(read_progress(root, route, endpoint, phase))


def still_pending(root, reminder, status_round, select, *, host=None, original=None):
    if not controls_allow(root, reminder) or progressed(root, reminder):
        return False
    fresh = reminder.get('requires_fresh_dispatch') is True
    return any(
        safe_action(action) and action_identity(action, status_round.NAMESPACE) == reminder.get('action_id')
        and action['record_id'] == reminder.get('record_id') and action['record_path'] == reminder.get('record_path')
        and action['kind'] == reminder.get('kind') and (action.get('requires_fresh_dispatch') is True) == fresh
        and action['route'] == reminder['route'] and action['endpoint'] == reminder['endpoint']
        and all(action.get(key) == reminder.get(key) for key in ('task_id', 'issue_key'))
        and (action['kind'] != 'next_work' or all(action.get(key) == reminder.get(key) for key in NEXT_FIELDS))
        and action_summary(action) == reminder.get('summary')
        and (original is None or all(action.get(key) == original.get(key) for key in ('step', 'jira_event')))
        and (host is None or action.get('host') == host)
        and (host != 'Codex' or (
            original is not None and matches(receive.UUID, action.get('session_id'))
            and isinstance(action.get('working_directory'), str) and action['working_directory']
            and all(action[key] == original.get(key) for key in ('session_id', 'working_directory'))))
        for action in select(root, reminder, status_round)
    )


def run_round(root, tick, status_round, timestamp, publish, select, notify=codex_notify, *, actions):
    rows, seen = [], set()
    for action in actions:
        if not safe_action(action):
            continue
        reminder = build_reminder(action, tick, status_round.NAMESPACE, timestamp)
        action_id, endpoint, route, ident = (reminder[key] for key in ('action_id', 'endpoint', 'route', 'id'))
        if action_id in seen:
            continue
        seen.add(action_id)
        row = result_row(reminder)
        if not matches(receive.UUID, endpoint):
            rows.append({**row, 'publication': 'not_published',
                         **outcome('unconfirmed', 'unconfirmed', 'recipient_not_verified')})
            continue

        if not controls_allow(root, reminder):
            rows.append({**row, 'publication': 'not_published', **outcome(reason='action_changed_or_held')})
            continue
        if progressed(root, reminder):
            continue

        def allowed():
            return still_pending(root, reminder, status_round, select, host=action.get('host'), original=action)

        folder = safe_folder(root, 'wake', route, create=True)
        evidence = safe_folder(root, 'wake-outcomes', route, create=True)
        if action.get('host') == 'GitHub Copilot':
            safe_folder(root, 'wake-receipts', route, create=True)
        if publish(folder, ident + '.json', reminder):
            status = notify_host(root, action, reminder, notify, allowed)
            publish(evidence, ident + '.json', status)
            row['publication'] = 'published'
        else:
            prior = receive.envelope(evidence / (ident + '.json'))
            status = clean_outcome(prior)
            reminder = read_reminder(root, route, endpoint, ident)
            row = result_row(reminder)
            row['publication'] = 'existing'
        rows.append({**row, **status, **feedback(root, reminder)})
    return rows


def refresh_feedback(root, record):
    if isinstance(record.get('wake'), list):
        record['wake'] = [
            {**row, **feedback(root, row)} if isinstance(row, dict) and
            row.get('publication') in ('published', 'existing') else row
            for row in record['wake']
        ]
    return record

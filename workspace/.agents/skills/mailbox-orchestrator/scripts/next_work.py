#!/usr/bin/env python3
"""Inspect released capacity or dispatch one bounded assignment for an accepted completion."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

if __name__ == '__main__':
    sys.dont_write_bytecode = True
import issue_snapshots
import next_work_selection as selection
import pending_wake_work as pending
import status_round
import work_wake


class Invalid(ValueError):
    pass


def ident(value):
    if not pending.matches(pending.UUID, value):
        raise Invalid()
    return value


def scope_items(scope):
    if not isinstance(scope, list) or not scope or len(scope) != len(set(scope)):
        raise Invalid()
    for ref in scope:
        category, sep, name = ref.partition(':')
        if not sep or not ((category == 'task' and pending.matches(pending.UUID, name))
                           or (category == 'issue' and pending.matches(pending.ISSUE, name))):
            raise Invalid()
    return scope


def checked_root(root):
    root = Path(root).absolute()
    if root.resolve() != root or not root.is_dir():
        raise Invalid()
    return root


def safe_path(root, *parts):
    path = root.joinpath(*parts)
    if path.resolve() != path or not path.is_relative_to(root):
        raise Invalid()
    return path


def stamp(now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise Invalid()
    return now.astimezone(timezone.utc).isoformat()


def goal_path(root, endpoint):
    return safe_path(root, 'next-work', ident(endpoint) + '.json')


def read_goal(root, endpoint):
    path = goal_path(root, endpoint)
    if not path.exists():
        return None
    record = status_round.receive.envelope(path)
    ident(record.get('id'))
    scope_items(record['scope'])
    if (record.get('endpoint') != endpoint or not status_round.parse_aware(record.get('activated_at'))
            or record.get('state') not in ('active', 'closed')):
        raise Invalid()
    return record


def set_goal(root, endpoint, goal_id, scope, now=None):
    from coordinator_action import action
    with action(root, endpoint):
        return _set_goal(root, endpoint, goal_id, scope, now)


def _set_goal(root, endpoint, goal_id, scope, now=None):
    root = checked_root(root)
    path = goal_path(root, endpoint)
    ident(goal_id)
    scope_items(scope)
    view = pending.PendingWork(root, endpoint, status_round)
    if not view.registration('orchestrator', endpoint):
        raise Invalid()
    current = read_goal(root, endpoint)
    at = stamp(now)
    active = bool(current and current['id'] == goal_id and current['state'] == 'active')
    record = dict(id=goal_id, endpoint=endpoint, state='active', scope=scope,
                  activated_at=current['activated_at'] if active else at, updated_at=at)
    issue_snapshots.replace_json(path, record)
    return record


def clear_goal(root, endpoint):
    from coordinator_action import action
    with action(root, endpoint):
        return _clear_goal(root, endpoint)


def _clear_goal(root, endpoint):
    root = checked_root(root)
    record = read_goal(root, endpoint)
    if record:
        issue_snapshots.replace_json(goal_path(root, endpoint), dict(record, state='closed', updated_at=stamp()))
    return {'reason': 'no_active_goal'}


def summary(reason, opportunities=None, blocked=None):
    return dict(reason=reason, opportunities=opportunities or [], blocked=blocked or [])


def inspect_bound(root, endpoint, completion=None):
    goal = read_goal(root, endpoint)
    if not goal or goal['state'] != 'active':
        return None, summary('no_active_goal')
    if not work_wake.schedule_open(root):
        return None, summary('outside_working_time')
    if work_wake.control_state(root, endpoint) != 'active':
        return None, summary('orchestrator_held')
    view = pending.PendingWork(root, endpoint, status_round)
    reg = view.registration('orchestrator', endpoint)
    if not reg or selection.limited(reg):
        return None, summary('coordinator_unavailable')
    selector = selection.Selection(view, goal)
    opportunities, blocked = [], []
    for source in selector.accepted():
        if completion and source['completed_task_id'] != completion:
            continue
        row, denied = selector.choose(source)
        if row:
            opportunities.append(row)
        else:
            blocked.append(dict(source, **denied) if isinstance(denied, dict) else dict(source, reason=denied))
    return selector, summary('ready' if opportunities else blocked[0]['reason'] if blocked else
                             'no_accepted_completion', opportunities, blocked)


ERRORS = (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError, ImportError, OverflowError)


def inspect_next(root, endpoint):
    try:
        _, result = inspect_bound(checked_root(root), endpoint)
        return result
    except ERRORS:
        return summary('invalid_allocation_state')


def prepare_task(selector, row, at):
    key, project, kind = row['issue_key'], row['project'], row['work_kind']
    issue = selector.issues[key]
    registry = selector.gate._registry(selector.root)[project]
    skills = selection.new_task.discover_loop_skills(registry)
    if len(skills) != 1:
        raise Invalid()
    description = selection.BOUNDS[kind]
    task = selection.new_task.build_task(registry, description, key + ' ' + kind, skills, at)
    task.update(id=row['task_id'], source='active_goal', issue_key=key, task_kind=kind, goal_id=row['goal_id'],
                acceptance_criteria=[description])
    # Keep links to the recorded baseline/verification evidence so the worker can reuse it.
    criteria = []
    for record in selector.source_issues.get(key, []):
        items = record.get('acceptance_criteria', [])
        if isinstance(items, str):
            items = [items]
        if isinstance(items, list):
            criteria.extend(c for c in items if isinstance(c, str) and c.strip())
    task['acceptance_criteria'] = list(dict.fromkeys([description, *criteria]))
    prior = list(issue['evidence'])
    for step in issue['delivery']['trace']:
        if step['step'] == 'integrated' and step['status'] == 'evidenced':
            prior.extend(step['evidence'])
            task['integrated_revision'] = step['revision']
    task['prior_evidence'] = list(dict.fromkeys(prior))
    path = safe_path(selector.root, 'tasks', project, task['id'] + '.json')
    selection.new_task.publish_new(path, task)


def publish_dispatch(root, row, message_id):
    script = Path(__file__).with_name('dispatch_task.py')
    path = str(Path('tasks', row['project'], row['task_id'] + '.json'))
    command = [sys.executable, '-B', str(script), '--root', str(root), 'dispatch', '--task', path,
               '--worker-id', row['worker_endpoint'], '--message-id', message_id]
    from coordinator_action import subprocess_options
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
                            **subprocess_options(root))
    if result.returncode:
        return {'reason': 'dependency_gate_denied'}
    output = json.loads(result.stdout)
    if (output.get('allowed') is not True or output.get('task_id') != row['task_id']
            or output.get('endpoint') != row['worker_endpoint'] or output.get('message_id') != message_id):
        raise Invalid()
    return {'reason': 'dispatched', 'message_path': output['message_path'], 'receipt_path': output['audit_path']}


def dispatch_next(root, endpoint, completion, now=None):
    from coordinator_action import action
    try:
        with action(root, endpoint):
            return _dispatch_next(root, endpoint, completion, now)
    except ERRORS:
        return summary('invalid_allocation_state')


def _dispatch_next(root, endpoint, completion, now=None):
    """The directory lock is shared by goal edits and every coordinator allocation transaction."""
    root = checked_root(root)
    ident(completion)
    message_id = selection.assignment_id(completion)
    path = safe_path(root, 'next-work', 'assignments', message_id + '.json')
    selector, result = inspect_bound(root, endpoint, completion)
    existing = selector.assignments.get(message_id) if selector else None
    if existing and existing.get('orchestrator_endpoint') == endpoint:
        effect = selector.effect(existing)
        if effect:
            return dict(existing, decision_path=str(path.relative_to(root)), **effect)
    if not result['opportunities']:
        return result
    row = result['opportunities'][0]
    at = stamp(now)
    if not selector.view.tasks.get(row['task_id']):
        prepare_task(selector, row, at)
        selector, result = inspect_bound(root, endpoint, completion)
        if row not in result['opportunities']:
            return summary('eligibility_changed', blocked=result['blocked'])
    decision = dict(row, id=message_id, message_id=message_id, created_at=at,
                    scope_limit=selection.BOUNDS[row['work_kind']])
    if existing:
        if any(existing.get(k) != v for k, v in decision.items() if k != 'created_at'):
            return summary('decision_binding_changed')
        decision = existing
    else:
        issue_snapshots.publish_new_json(path, decision)
    # Re-read controls, ownership and pre-existing gate effects after writing the intent.
    _, refreshed = inspect_bound(root, endpoint, completion)
    if row not in refreshed['opportunities']:
        return summary('eligibility_changed', blocked=refreshed['blocked'])
    return dict(decision, decision_path=str(path.relative_to(root)), **publish_dispatch(root, row, message_id))


def accept_next(root, endpoint, decision, now=None):
    from coordinator_action import action
    try:
        with action(root, endpoint):
            return _accept_next(root, endpoint, decision, now)
    except ERRORS:
        return summary('invalid_allocation_state')


def _accept_next(root, endpoint, decision, now=None):
    """Record a coordinator-reviewed acceptance and reconcile next work in the same invocation."""
    root = checked_root(root)
    ident(endpoint)
    task_id, decision_id = ident(decision['task_id']), ident(decision['id'])
    request_id = ident(decision.get('request_id', decision_id))
    path = safe_path(root, 'decisions', task_id, decision_id + '.json')
    if (pending.agreed(pending.owner_fields(decision, legacy_sender=True)) != endpoint
            or not status_round.parse_aware(decision.get('decided_at') or decision.get('created_at'))):
        return summary('acceptance_unconfirmed')
    view = pending.PendingWork(root, endpoint, status_round)
    if (not work_wake.schedule_open(root) or not view.registration('orchestrator', endpoint)
            or work_wake.control_state(root, endpoint) != 'active'):
        return summary('coordinator_unavailable')
    selector = selection.Selection(view, None)
    source = selector.corroborate(pending.Record(path, decision), task_id, request_id)
    if not source:
        return summary('acceptance_unconfirmed')
    if path.exists():
        if selector.gate._read(root, path) != decision:
            return summary('acceptance_conflict')
    elif (task_id, request_id) in view.decisions:
        return summary('acceptance_conflict')
    else:
        issue_snapshots.publish_new_json(path, decision)
    # A restart after publication leaves the accepted source discoverable by the tick.
    return dict(dispatch_next(root, endpoint, task_id, now), acceptance_path=str(path.relative_to(root)))


def publish_decision(root, endpoint, decision):
    """Publish the exact supported coordinator decision under the action fence."""
    from coordinator_action import action
    root = checked_root(root)
    with action(root, endpoint):
        if not pending.PendingWork(root, endpoint, status_round).registration('orchestrator', endpoint):
            raise Invalid()
        task = decision.get('task_id') or decision.get('issue')
        if not pending.matches(pending.ISSUE, task):
            ident(task)
        identifier = ident(decision['id'])
        if pending.agreed(pending.owner_fields(decision, legacy_sender=True)) != endpoint:
            raise Invalid()
        path = safe_path(root, 'decisions', task, identifier + '.json')
        try:
            issue_snapshots.publish_new_json(path, decision)
        except FileExistsError:
            if status_round.receive.envelope(path) != decision:
                raise Invalid() from None
        return {'decision_path': str(path.relative_to(root))}


def read_prepared(root, source):
    if source == '-':
        raw = sys.stdin.buffer.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise Invalid()
        return json.loads(raw, parse_float=status_round.receive.finite_number, parse_constant=status_round.receive.finite_number)
    path = Path(source)
    if path.is_absolute() or len(path.parts) != 3 or path.parts[:2] != ('next-work', 'prepared'):
        raise Invalid()
    ident(path.stem)
    if path.suffix != '.json':
        raise Invalid()
    value = status_round.receive.envelope(safe_path(checked_root(root), *path.parts))
    if value.get('id') != path.stem:
        raise Invalid()
    return value


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Invalid()


def main(arguments=None):
    try:
        parser = Parser()
        parser.add_argument('--root', type=Path, required=True)
        commands = parser.add_subparsers(dest='operation', required=True)
        for name in ('goal', 'clear', 'inspect', 'dispatch', 'accept', 'decision'):
            command = commands.add_parser(name)
            command.add_argument('--endpoint', required=True)
            if name == 'goal':
                command.add_argument('--id', required=True)
                command.add_argument('--scope', nargs='+', required=True)
            elif name in ('accept', 'decision'):
                command.add_argument('--decision-file', required=True)
            elif name == 'dispatch':
                command.add_argument('--completion', required=True)
        args = parser.parse_args(arguments)
        if args.operation == 'goal':
            result = set_goal(args.root, args.endpoint, args.id, args.scope)
        elif args.operation == 'clear':
            result = clear_goal(args.root, args.endpoint)
        elif args.operation == 'accept':
            result = accept_next(args.root, args.endpoint, read_prepared(args.root, args.decision_file))
        elif args.operation == 'dispatch':
            result = dispatch_next(args.root, args.endpoint, args.completion)
        elif args.operation == 'decision':
            result = publish_decision(args.root, args.endpoint, read_prepared(args.root, args.decision_file))
        else:
            result = inspect_next(args.root, args.endpoint)
        print(json.dumps(result, allow_nan=False))
        return int(result.get('reason') == 'invalid_allocation_state')
    except ERRORS:
        print('next_work: invalid arguments or unreadable allocation records', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())

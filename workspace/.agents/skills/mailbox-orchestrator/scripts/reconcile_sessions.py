#!/usr/bin/env python3
"""Reconcile worker session registrations with reality, without losing work.

Usage:
  reconcile_sessions.py inventory
  reconcile_sessions.py retire --session <ID> --evidence <text> [--by <who>]
  reconcile_sessions.py takeover --task <TASK-ID> --to <NEW-SESSION-ID> --evidence <text>
  reconcile_sessions.py sweep [--by <who>]

`inventory` (orchestrator, at activation and resume) lists every worker registration together with the
locks it holds and the unread messages addressed to it. Liveness cannot be judged from files: probe each
listed endpoint with the host's session tools, and treat no visibility plus no reply to a bounded PING as
unreachable.

`retire` (orchestrator, for an unreachable session only) moves the registration to
archive/sessions-removed/, so the dispatch gate no longer finds it. It also archives the unread messages
addressed to it, and records every task it still locks as orphaned under orphans/. It also records
the lockless orphans: tasks of its project that have no lock and are non-terminal (not done, completed,
cancelled, canceled, stopped, closed, retired or verified_done) and whose record names the session as
owner_session_id or owner. Such an orphan has "lock": null, "owner_source": "task_record" and the matched
id as previous_owner. Orphan records are published without overwriting; a task whose orphan record exists is
listed under already_orphaned, and an unreadable task or lock record of the project under skipped. Locks are
never removed or released.

`sweep` (orchestrator, one-off or on demand) backfills sessions that were retired before lockless orphans
existed: for every worker registration under archive/sessions-removed/ whose ids appear in no current
registration it records the same orphans, with the archived session as retired_session. A second run
publishes nothing. When it records an orphan it publishes decisions/sessions/<uuid>.json of type
orphan_sweep, and it prints the result as JSON.

`takeover` (run by the new owner, never by the orchestrator) is the only way to continue an orphaned task.
It requires the old session to be retired and the new one to be registered for the same project. It
rewrites the lock's owner with a succession entry and clears the orphan record. The new owner then updates
its own task record.

The user decided on 2026-11-21 that orphaned tasks always need an explicit takeover; locks are never
auto-released.
"""
import argparse
import json
import os
import re
import secrets
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

from mailbox_layout import mailbox_root

MAILBOX = mailbox_root(__file__)
ADDRESS_FIELDS = ('to_session_id', 'intended_endpoint', 'to_endpoint')
TERMINAL = ('done', 'completed', 'cancelled', 'canceled', 'stopped', 'closed', 'retired', 'verified_done')
PROJECT_PATTERN = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')


class OwnedTask(NamedTuple):
    task_file: Path
    task: dict
    lock: Path | None
    previous_owner: dict


def now():
    return datetime.now(timezone.utc).isoformat()


def publish(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{secrets.token_hex(8)}.tmp')
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            handle.write(json.dumps(value, indent=2, ensure_ascii=False))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def publish_new(path, value):
    """Link the record into place; False, leaving the existing file unchanged, when the path is taken."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{secrets.token_hex(8)}.tmp')
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            handle.write(json.dumps(value, indent=2, ensure_ascii=False))
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            return False
        return True
    finally:
        temporary.unlink(missing_ok=True)


def read(root, path):
    """The JSON object stored at path; anything else is refused naming only the relative path."""
    try:
        record = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        record = None
    if not isinstance(record, dict):
        raise ValueError(f'Malformed or unreadable record: {path.relative_to(root)}')
    return record


def session_ids(record):
    return {value for value in (record.get('session_id'), record.get('agent_id')) if value and isinstance(value, str)}


def worker_registrations(root):
    for path in sorted((root / 'sessions').glob('*.json')):
        record = read(root, path)
        if record.get('role') == 'worker':
            yield path, record


def find_registration(root, session_id):
    matches = [(p, r) for p, r in worker_registrations(root) if session_id in session_ids(r)]
    if len(matches) != 1:
        raise ValueError(f'Expected exactly one worker registration for {session_id}, found {len(matches)}')
    return matches[0]


def locks_owned_by(root, ids):
    for owner_file in sorted((root / 'tasks').glob('*/*.lock/owner.json')):
        if read(root, owner_file).get('owner_session_id') in ids:
            yield owner_file


def messages_addressed_to(root, project, ids):
    if not project:
        return
    for path in sorted((root / 'inbox' / project).glob('*.json')):
        message = read(root, path)
        if ids & {message.get(field) for field in ADDRESS_FIELDS}:
            yield path


def candidate_worktrees(value):
    """Absolute directory paths named anywhere in a task record that are Git checkouts."""
    found = set()
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str):
            for token in item.replace(',', ' ').split():
                path = Path(token.rstrip('.;:)'))
                if path.is_absolute() and (path / '.git').exists():
                    found.add(str(path))
    return sorted(found)


def uncommitted_changes(worktree):
    try:
        result = subprocess.run(['git', '-C', worktree, 'status', '--porcelain'], capture_output=True, text=True)
    except OSError:
        raise ValueError('git could not be run to inspect the worktrees of the orphaned tasks') from None
    return None if result.returncode else len(result.stdout.splitlines())


def inventory(root):
    report = []
    for path, record in worker_registrations(root):
        ids = session_ids(record)
        report.append({
            'registration': str(path.relative_to(root)), 'project': record.get('project'),
            'session_id': record.get('session_id'), 'agent_id': record.get('agent_id'),
            'session_name': record.get('session_name'), 'host': record.get('host'),
            'last_seen_at': record.get('last_seen_at'),
            'locks': [str(p.parent.relative_to(root)) for p in locks_owned_by(root, ids)],
            'unread_messages': [str(p.relative_to(root))
                                for p in messages_addressed_to(root, record.get('project'), ids)],
            'liveness': 'probe required' if record.get('project') and ids else 'malformed registration'})
    return report


def is_valid_project(project):
    return isinstance(project, str) and bool(PROJECT_PATTERN.fullmatch(project))


def skip(skipped, root, path, reason):
    skipped.append({'record': str(path.relative_to(root)), 'reason': reason})


def lock_owned_tasks(root, ids, project, skipped):
    """Tasks whose lock names one of the ids; an unreadable record of other projects still aborts."""
    for owner_file in sorted(root.glob('tasks/*/*.lock/owner.json')):
        lock = owner_file.parent
        task_file = lock.with_suffix('.json')
        in_project = lock.parent.name == project
        unreadable = owner_file
        try:
            owner = read(root, owner_file)
            owner_id = owner.get('owner_session_id')
            if owner_id is not None and not isinstance(owner_id, str):
                raise ValueError(f'Malformed or unreadable record: {owner_file.relative_to(root)}')
            if owner_id not in ids:
                continue
            unreadable = task_file
            task = read(root, task_file) if task_file.exists() else {}
        except ValueError:
            if not in_project:
                raise
            skip(skipped, root, unreadable, 'unreadable record')
            continue
        yield OwnedTask(task_file, task, lock, owner)


def lockless_tasks(root, ids, project, skipped):
    """Non-terminal tasks without a lock whose record names one of the ids as owner."""
    if not is_valid_project(project):
        return
    for task_file in sorted((root / 'tasks' / project).glob('*.json')):
        lock = task_file.with_suffix('.lock')
        if lock.exists() or lock.is_symlink():
            continue
        try:
            task = read(root, task_file)
        except ValueError:
            skip(skipped, root, task_file, 'unreadable record')
            continue
        owners = [o for o in (task.get('owner_session_id'), task.get('owner')) if isinstance(o, str) and o in ids]
        if owners and task.get('status') not in TERMINAL:
            yield OwnedTask(task_file, task, None, {'owner_session_id': owners[0]})


def orphan_record(root, owned, retired_session, orphaned_at):
    orphan = {'task_id': owned.task_file.stem, 'project': owned.task_file.parent.name,
              'task': str(owned.task_file.relative_to(root)),
              'lock': str(owned.lock.relative_to(root)) if owned.lock else None,
              'previous_owner': owned.previous_owner, 'task_status': owned.task.get('status'),
              'orphaned_at': orphaned_at, 'retired_session': retired_session,
              'worktrees': [{'path': w, 'uncommitted_changes': uncommitted_changes(w)}
                            for w in candidate_worktrees(owned.task)],
              'resolution': 'explicit takeover by a registered worker (reconcile_sessions.py takeover)'}
    if owned.lock is None:
        orphan['owner_source'] = 'task_record'
    return orphan


def record_orphans(root, project, ids, retired_session, orphaned_at, skipped):
    """Publish an orphan record per owned task; returns the new task ids and those already orphaned."""
    owned = [*lock_owned_tasks(root, ids, project, skipped), *lockless_tasks(root, ids, project, skipped)]
    orphaned, already_orphaned = [], []
    for task in owned:
        orphan = orphan_record(root, task, retired_session, orphaned_at)
        published = publish_new(root / 'orphans' / f'{orphan["task_id"]}.json', orphan)
        (orphaned if published else already_orphaned).append(orphan['task_id'])
    return orphaned, already_orphaned


def publish_decision(root, decision):
    if not publish_new(root / 'decisions' / 'sessions' / f'{decision["id"]}.json', decision):
        raise ValueError('The decision record already exists')


def retire(root, session_id, evidence, by):
    if not evidence.strip():
        raise ValueError('Retirement needs evidence of unreachability')
    path, record = find_registration(root, session_id)
    project, retired_at = record.get('project'), now()
    if not project:
        raise ValueError(f'The registration of {session_id} names no project')
    archived = root / 'archive' / 'sessions-removed' / path.name
    if archived.exists():
        raise ValueError(f'The archive already holds {archived.relative_to(root)}')
    skipped = []
    if not is_valid_project(project):
        skip(skipped, root, path, 'invalid project name')
    orphans, already_orphaned = record_orphans(root, project, session_ids(record), session_id, retired_at, skipped)
    moved = []
    inbox = messages_addressed_to(root, project, session_ids(record)) if isinstance(project, str) else ()
    for message in inbox:
        target = root / 'archive' / project / message.name
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(message, target)
        moved.append(str(target.relative_to(root)))
    archived.parent.mkdir(parents=True, exist_ok=True)
    os.replace(path, archived)
    retirement = {'id': str(uuid.uuid4()), 'session_id': session_id, 'project': project,
                  'session_name': record.get('session_name'), 'retired_at': retired_at, 'retired_by': by,
                  'evidence': evidence, 'archived_registration': str(archived.relative_to(root)),
                  'orphaned_tasks': orphans, 'already_orphaned': already_orphaned, 'skipped': skipped,
                  'archived_messages': moved}
    publish_decision(root, retirement)
    return retirement


def archived_worker(root, path, skipped):
    """The archived worker registration when it is well formed; otherwise None, listing it as skipped."""
    try:
        record = read(root, path)
    except ValueError:
        skip(skipped, root, path, 'unreadable record')
        return None
    if record.get('role') != 'worker':
        return None
    project, agent_id = record.get('project'), record.get('agent_id')
    if not is_valid_project(project):
        skip(skipped, root, path, 'invalid project name')
        return None
    session_id = record.get('session_id')
    if not (isinstance(session_id, str) and session_id and (agent_id is None or isinstance(agent_id, str))):
        skip(skipped, root, path, 'malformed registration')
        return None
    return record


def sweep(root, by):
    moment = datetime.now(timezone.utc)
    orphaned_at, swept_at = moment.isoformat(), moment.strftime('%Y-%m-%dT%H:%M:%SZ')
    registered = set().union(*(session_ids(r) for _, r in worker_registrations(root)))
    orphaned, already_orphaned, skipped = [], [], []
    for path in sorted((root / 'archive' / 'sessions-removed').glob('*.json')):
        record = archived_worker(root, path, skipped)
        if record is None or session_ids(record) & registered:
            continue
        new, existing = record_orphans(root, record['project'], session_ids(record), record['session_id'],
                                       orphaned_at, skipped)
        orphaned += new
        already_orphaned += existing
    result = {'id': str(uuid.uuid4()), 'type': 'orphan_sweep', 'swept_at': swept_at, 'by': by,
              'orphaned_tasks': orphaned, 'already_orphaned': already_orphaned, 'skipped': skipped,
              'decision': None}
    if orphaned:
        publish_decision(root, {key: value for key, value in result.items() if key != 'decision'})
        result['decision'] = f'decisions/sessions/{result["id"]}.json'
    return result


def free_archive_path(directory, name):
    """The task-named file when free, otherwise a unique name beside it."""
    directory.mkdir(parents=True, exist_ok=True)
    candidate = directory / name
    while candidate.exists():
        candidate = directory / f'{Path(name).stem}.{secrets.token_hex(4)}{Path(name).suffix}'
    return candidate


def archive_without_overwriting(source, target):
    try:
        os.link(source, target)
    except FileExistsError:
        raise ValueError(f'The archive already holds {target.name}') from None
    source.unlink()


def is_plain_name(name):
    return isinstance(name, str) and name not in ('', '.', '..') and not set(name) & {'/', '\\', '\0'}


def require_wellformed_orphan(root, orphan_path, orphan):
    task_id, project, lock = orphan.get('task_id'), orphan.get('project'), orphan.get('lock')
    wellformed = (task_id == orphan_path.stem and isinstance(project, str) and PROJECT_PATTERN.fullmatch(project)
                  and isinstance(orphan.get('retired_session'), str)
                  and lock in (None, f'tasks/{project}/{task_id}.lock'))
    if wellformed and lock is None:
        previous = orphan.get('previous_owner')
        wellformed = isinstance(previous, dict) and isinstance(previous.get('owner_session_id'), str)
    if not wellformed:
        raise ValueError(f'Malformed or unreadable record: {orphan_path.relative_to(root)}')


def claim_new_lock(lock_dir, owner):
    """Create the lock directory without replacing anything, then publish its owner record."""
    try:
        lock_dir.mkdir()
    except FileExistsError:
        raise ValueError('The task already holds a lock; the orphan record is kept') from None
    try:
        publish(lock_dir / 'owner.json', owner)
    except OSError:
        try:
            lock_dir.rmdir()
        except OSError:
            pass
        raise ValueError('The lock owner record could not be published; the orphan record is kept') from None


def takeover(root, task_id, new_session, evidence):
    if not is_plain_name(task_id):
        raise ValueError('The task id must be a plain record name')
    orphan_path = root / 'orphans' / f'{task_id}.json'
    if not orphan_path.exists():
        raise ValueError(f'Task {task_id} is not orphaned; ask its owner, or retire an unreachable owner first')
    if not evidence.strip():
        raise ValueError('Takeover needs evidence: the inspected worktree state and what continues')
    orphan = read(root, orphan_path)
    require_wellformed_orphan(root, orphan_path, orphan)
    _, record = find_registration(root, new_session)
    if record.get('project') != orphan['project']:
        raise ValueError(f'{new_session} is registered for {record.get("project")}, not {orphan["project"]}')
    if any(orphan['retired_session'] in session_ids(r) for _, r in worker_registrations(root)):
        raise ValueError('The previous owner is registered again; coordinate with it instead of taking over')
    lockless = orphan['lock'] is None
    lock_dir = root / 'tasks' / orphan['project'] / f'{task_id}.lock' if lockless else root / orphan['lock']
    previous_file = orphan_path if lockless else lock_dir / 'owner.json'
    previous = orphan['previous_owner'] if lockless else read(root, previous_file)
    if not isinstance(previous.get('succession', []), list):
        raise ValueError(f'Malformed or unreadable record: {previous_file.relative_to(root)}')
    resolved = free_archive_path(root / 'archive' / 'orphans-resolved', orphan_path.name)
    history = previous.get('succession', []) + [{
        'from': previous.get('owner_session_id'), 'to': new_session, 'at': now(), 'evidence': evidence,
        'orphan_record': str(orphan_path.relative_to(root)), 'orphan_archive': str(resolved.relative_to(root))}]
    owner = {'owner_session_id': new_session, 'session_name': record.get('session_name'),
             'host': record.get('host'), 'claimed_at': history[-1]['at'], 'succession': history}
    if lockless:
        claim_new_lock(lock_dir, owner)
    else:
        publish(lock_dir / 'owner.json', owner)
    archive_without_overwriting(orphan_path, resolved)
    return {'task_id': task_id, 'new_owner': new_session, 'succession': history}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--root', type=Path, default=MAILBOX)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('inventory')
    retire_command = commands.add_parser('retire')
    retire_command.add_argument('--session', required=True)
    retire_command.add_argument('--evidence', required=True)
    retire_command.add_argument('--by', default='orchestrator')
    takeover_command = commands.add_parser('takeover')
    takeover_command.add_argument('--task', required=True)
    takeover_command.add_argument('--to', required=True)
    takeover_command.add_argument('--evidence', required=True)
    sweep_command = commands.add_parser('sweep')
    sweep_command.add_argument('--by', default='orchestrator')
    args = parser.parse_args(argv)
    if args.command == 'inventory':
        result = inventory(args.root)
    elif args.command == 'retire':
        result = retire(args.root, args.session, args.evidence, args.by)
    elif args.command == 'sweep':
        result = sweep(args.root, args.by)
    else:
        result = takeover(args.root, args.task, args.to, args.evidence)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return result


if __name__ == '__main__':
    try:
        main()
    except ValueError as error:
        raise SystemExit(f'reconcile_sessions: {error}')
    except OSError:
        raise SystemExit('reconcile_sessions: a mailbox record could not be read or written')

#!/usr/bin/env python3
"""Reconcile worker session registrations with reality, without losing work.

Usage:
  reconcile_sessions.py inventory
  reconcile_sessions.py retire --session <ID> --evidence <text> [--by <who>]
  reconcile_sessions.py takeover --task <TASK-ID> --to <NEW-SESSION-ID> --message <INBOX-PATH> --evidence <text>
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
It requires a fresh gated dispatch, a retired old session, and a new registration for the same project. It
rewrites the lock's owner with a succession entry and clears the orphan record. The new owner then updates
its own task record.

The user decided on 2026-11-21 that orphaned tasks always need an explicit takeover; locks are never
auto-released.
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import uuid
from contextlib import contextmanager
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


def claim_new_lock(lock_dir, staged_owner, *, recover_empty=False):
    """Install a complete owner record without writing a temporary file inside the lock."""
    if not recover_empty:
        try:
            lock_dir.mkdir()
        except FileExistsError:
            raise ValueError('The task already holds a lock; the orphan record is kept') from None
    try:
        os.link(staged_owner, lock_dir / 'owner.json')
    except OSError:
        if not recover_empty:
            try:
                lock_dir.rmdir()
            except OSError:
                pass
        raise ValueError('The lock owner record could not be published; the orphan record is kept') from None


def takeover_path(root, relative):
    path = root / relative
    if path.resolve() != path:
        raise ValueError('Takeover record path is outside the expected mailbox layout')
    return path


def takeover_message_path(root, message, project):
    refusal = 'Takeover needs an exact UUID inbox message for this project'
    path = Path(message)
    if path.is_absolute():
        try:
            path = path.relative_to(root)
        except ValueError:
            raise ValueError(refusal) from None
    if path.parts != ('inbox', project, path.name) or path.suffix != '.json':
        raise ValueError(refusal)
    try:
        if str(uuid.UUID(path.stem)) != path.stem:
            raise ValueError(refusal)
    except ValueError:
        raise ValueError(refusal) from None
    return path


def validate_takeover_message(root, message_path, task_id, project, endpoint):
    try:
        import sys

        from mailbox_layout import gate_directory

        directory = str(gate_directory(__file__))
        if directory not in sys.path:
            sys.path.insert(0, directory)
        from dispatch_gate import validate

        decision = validate(root, message_path, endpoint)
    except (ImportError, OSError, RuntimeError, TypeError, ValueError):
        raise ValueError('Takeover could not validate the dispatch message') from None
    if (decision.get('allowed') is not True or decision.get('task_id') != task_id
            or decision.get('project') != project or decision.get('endpoint') != endpoint
            or decision.get('message_path') != str(message_path)):
        raise ValueError('Takeover requires a valid dispatch addressed to this worker and task')


@contextmanager
def takeover_guard(root, task_id):
    path = takeover_path(root, Path('orphans') / f'.{task_id}.takeover.lock')
    path.parent.mkdir(exist_ok=True)
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        guard = os.fstat(descriptor)
        if not stat.S_ISREG(guard.st_mode) or guard.st_nlink != 1 or guard.st_size:
            raise ValueError('The takeover lock is occupied by an unexpected entry')
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('Another worker is taking over this task') from None
        yield
    finally:
        os.close(descriptor)


def matching_takeover(owner, endpoint, orphan):
    history = owner.get('succession')
    if not isinstance(history, list) or not history or not isinstance(history[-1], dict):
        return None
    entry = history[-1]
    if owner.get('owner_session_id') != endpoint or entry.get('to') != endpoint:
        return None
    if not isinstance(entry.get('message_path'), str):
        return None
    if orphan is not None and (entry.get('retired_session') != orphan['retired_session']
                               or entry.get('orphaned_at') != orphan.get('orphaned_at')):
        return None
    return entry


def lockless_claim_intent(root, orphan, endpoint, message_path, lock_dir):
    digest = hashlib.sha256(json.dumps(orphan, sort_keys=True).encode('utf-8')).hexdigest()
    path = takeover_path(root, Path('orphans/.takeover-intents') / f'{orphan["task_id"]}.{digest}.json')
    if path.exists():
        if read(root, path).get('endpoint') != endpoint:
            raise ValueError('Another worker holds the pending takeover')
        if lock_dir.exists() and (not lock_dir.is_dir() or any(lock_dir.iterdir())):
            raise ValueError('The task already holds a lock; the orphan record is kept')
        return digest
    if lock_dir.exists():
        raise ValueError('The task already holds a lock; the orphan record is kept')
    if not publish_new(path, {'endpoint': endpoint, 'message_path': str(message_path)}):
        raise ValueError('Another worker holds the pending takeover')
    return digest


def stage_lock_owner(root, project, task_id, digest, message_path, owner):
    directory = takeover_path(root, Path('tasks') / project / '.takeover-owners')
    directory.mkdir(mode=0o700, exist_ok=True)
    path = takeover_path(root, directory / f'{task_id}.{digest}.{message_path.stem}.json')
    if publish_new(path, owner):
        return path, owner
    staged = read(root, path)
    history = staged.get('succession')
    if (staged.get('owner_session_id') != owner['owner_session_id'] or not isinstance(history, list)
            or not history or not isinstance(history[-1], dict)
            or history[:-1] != owner['succession'][:-1]):
        raise ValueError('The staged takeover owner is malformed or mismatched')
    entry = owner['succession'][-1]
    binding = ('from', 'to', 'orphan_record', 'retired_session', 'orphaned_at', 'message_path')
    if any(history[-1].get(key) != entry[key] for key in binding):
        raise ValueError('The staged takeover owner is malformed or mismatched')
    return path, staged


def require_lockless_task_owner(root, task_path, orphan):
    task = read(root, task_path)
    owner = task.get('owner_session_id')
    if not isinstance(owner, str) or not owner:
        owner = task.get('owner')
    if owner != orphan['previous_owner']['owner_session_id'] or task.get('status') in TERMINAL:
        raise ValueError('The lockless task no longer names the recorded previous owner or is closed')


def takeover_archive_path(root, task_id, relative):
    if not isinstance(relative, str):
        raise ValueError('The takeover archive binding is malformed')
    path = Path(relative)
    if (path.parent != Path('archive/orphans-resolved') or path.suffix != '.json'
            or path.stem != task_id and not path.stem.startswith(task_id + '.')):
        raise ValueError('The takeover archive binding is malformed')
    return takeover_path(root, path)


def resume_takeover(root, task_id, project, endpoint, message_path, orphan_path, owner_path, owner, entry):
    archived = takeover_archive_path(root, task_id, entry.get('orphan_archive'))
    source = orphan_path if orphan_path.exists() else archived
    orphan = read(root, source)
    require_wellformed_orphan(root, orphan_path, orphan)
    if (orphan['project'] != project or entry.get('retired_session') != orphan['retired_session']
            or entry.get('orphaned_at') != orphan.get('orphaned_at')):
        raise ValueError('The takeover no longer matches this orphan')
    if any(orphan['retired_session'] in session_ids(r) for _, r in worker_registrations(root)):
        raise ValueError('The previous owner is registered again; coordinate with it instead of taking over')
    task_path = takeover_path(root, Path('tasks') / project / f'{task_id}.json')
    if source == archived and read(root, task_path).get('owner_session_id') == endpoint:
        if entry['message_path'] != str(message_path):
            raise ValueError('This takeover has already been reconciled')
        return False

    prior_messages = entry.get('superseded_messages', [])
    if not isinstance(prior_messages, list) or str(message_path) in prior_messages:
        raise ValueError('This takeover message was superseded')
    validate_takeover_message(root, message_path, task_id, project, endpoint)
    if orphan['lock'] is None:
        require_lockless_task_owner(root, task_path, orphan)
    if entry['message_path'] != str(message_path):
        updated_entry = {**entry, 'message_path': str(message_path),
                         'superseded_messages': [*prior_messages, entry['message_path']]}
        owner['succession'] = [*owner['succession'][:-1], updated_entry]
        publish(owner_path, owner)
    if source == orphan_path:
        if archived.exists() and archived.samefile(orphan_path):
            # The first attempt linked the archive before it could unlink the active orphan.
            orphan_path.unlink()
        else:
            archive_without_overwriting(orphan_path, archived)
    return True


def takeover(root, task_id, new_session, evidence, message):
    if not is_plain_name(task_id):
        raise ValueError('The task id must be a plain record name')
    if not evidence.strip():
        raise ValueError('Takeover needs evidence: the inspected worktree state and what continues')
    root = root.resolve()
    with takeover_guard(root, task_id):
        return take_ownership(root, task_id, new_session, evidence, message)


def take_ownership(root, task_id, new_session, evidence, message):
    orphan_path = takeover_path(root, Path('orphans') / f'{task_id}.json')
    orphan = read(root, orphan_path) if orphan_path.exists() else None
    if orphan is not None:
        require_wellformed_orphan(root, orphan_path, orphan)
    try:
        _, record = find_registration(root, new_session)
    except ValueError:
        raise ValueError('Takeover requires exactly one readable worker registration') from None
    project = record.get('project')
    if not isinstance(project, str) or not PROJECT_PATTERN.fullmatch(project):
        raise ValueError('The takeover worker has no valid project')
    if orphan is not None and project != orphan['project']:
        raise ValueError(f'The takeover worker is registered for another project, not {orphan["project"]}')
    message_path = takeover_message_path(root, message, project)
    lock_dir = takeover_path(root, Path('tasks') / project / f'{task_id}.lock')
    owner_path = takeover_path(root, lock_dir / 'owner.json')
    owner = read(root, owner_path) if owner_path.exists() else {}
    entry = matching_takeover(owner, new_session, orphan)
    if orphan is not None and entry is None and any(orphan['retired_session'] in session_ids(r)
                                  for _, r in worker_registrations(root)):
        raise ValueError('The previous owner is registered again; coordinate with it instead of taking over')
    if entry is not None:
        allowed = resume_takeover(root, task_id, project, new_session, message_path, orphan_path, owner_path, owner, entry)
        return {'task_id': task_id, 'new_owner': new_session, 'succession': owner['succession'],
                'execution_authorized': allowed}
    if orphan is None:
        raise ValueError('The task is not orphaned; ask its owner or retire an unreachable owner first')

    lockless = orphan['lock'] is None
    previous = orphan['previous_owner'] if lockless else owner
    previous_file = orphan_path if lockless else owner_path
    if not isinstance(previous.get('succession', []), list):
        raise ValueError(f'Malformed or unreadable record: {previous_file.relative_to(root)}')
    recorded_previous = orphan.get('previous_owner', {'owner_session_id': orphan['retired_session']})
    if (not isinstance(recorded_previous, dict)
            or not isinstance(recorded_previous.get('owner_session_id'), str)
            or previous.get('owner_session_id') != recorded_previous['owner_session_id']):
        raise ValueError('The recorded previous owner no longer holds the task lock')
    validate_takeover_message(root, message_path, task_id, project, new_session)
    if lockless:
        task_path = takeover_path(root, Path('tasks') / project / f'{task_id}.json')
        require_lockless_task_owner(root, task_path, orphan)
    archive_dir = takeover_path(root, Path('archive/orphans-resolved'))
    resolved = free_archive_path(archive_dir, orphan_path.name)
    history = previous.get('succession', []) + [{
        'from': previous.get('owner_session_id'), 'to': new_session, 'at': now(), 'evidence': evidence,
        'orphan_record': str(orphan_path.relative_to(root)), 'orphan_archive': str(resolved.relative_to(root)),
        'retired_session': orphan['retired_session'], 'orphaned_at': orphan.get('orphaned_at'),
        'message_path': str(message_path)}]
    owner = {'owner_session_id': new_session, 'session_name': record.get('session_name'),
             'host': record.get('host'), 'claimed_at': history[-1]['at'], 'succession': history}
    if lockless:
        digest = lockless_claim_intent(root, orphan, new_session, message_path, lock_dir)
        staged_path, owner = stage_lock_owner(root, project, task_id, digest, message_path, owner)
        # Reuse the archive destination staged by the first attempt.
        resolved = takeover_archive_path(root, task_id, owner['succession'][-1].get('orphan_archive'))
        if lock_dir.exists():
            claim_new_lock(lock_dir, staged_path, recover_empty=True)
        else:
            claim_new_lock(lock_dir, staged_path)
    else:
        publish(owner_path, owner)
    archive_without_overwriting(orphan_path, resolved)
    return {'task_id': task_id, 'new_owner': new_session, 'succession': owner['succession'],
            'execution_authorized': True}


class CommandParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, 'reconcile_sessions: invalid arguments; see --help\n')


def main(argv=None):
    parser = CommandParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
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
    takeover_command.add_argument('--message')
    sweep_command = commands.add_parser('sweep')
    sweep_command.add_argument('--by', default='orchestrator')
    args = parser.parse_args(argv)
    if args.command == 'inventory':
        result = inventory(args.root)
    else:
        from coordinator_action import action
        with action(args.root):
            result = reconcile(args)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return result


def reconcile(args):
    if args.command == 'retire':
        return retire(args.root, args.session, args.evidence, args.by)
    if args.command == 'sweep':
        return sweep(args.root, args.by)
    if args.message is None:
        raise ValueError('Takeover requires the original dispatch message via --message')
    return takeover(args.root, args.task, args.to, args.evidence, args.message)


if __name__ == '__main__':
    try:
        main()
    except ValueError as error:
        raise SystemExit(f'reconcile_sessions: {error}')
    except (OSError, RuntimeError):
        raise SystemExit('reconcile_sessions: a mailbox record could not be read or written')
